/**
 * M2 L2：DSH `approval/request` 终端 answerer。
 *
 * 依据（实验实证，不重测）：
 *  - T4：headless 下 `ctx.on('approval/request', (req, next) => outcome|next())` 可纯程序化裁决；
 *        请求只带 `agent/toolName/callId/reason/displayReason/signal`，**没有参数**；
 *        `never` 会在 dispatch 前拒绝且 answerer 不被调用；**无 answerer → unavailable fail-closed**；
 *        **seam 无内建超时，answerer 不返回会挂死整轮 → 本插件必须自带硬超时**。
 *  - T5：`tools/pre-execute` 拿得到完整参数与**同一个 callId** → L1 写入 `@gov/shared` 登记表。
 *
 * 裁决顺序（全部 fail-closed）：
 *   1) 策略不可用 → reject `policy_unavailable`
 *   2) `callId` 回连不到上下文 → reject `args_unknown`
 *   3) 回连到的工具名与请求不一致 → reject `tool_mismatch`（防 callId 误用）
 *   4) `judge`：allow → approve；deny → reject `policy_denied`；require_approval → reject `no_human_approver`
 *   5) 超过 `GOV_APPROVAL_TIMEOUT_MS`（默认 2000）→ reject `timeout`（**不挂死**）
 *
 * 环境变量：
 *   GOV_APPROVAL_POLICY_JSON   策略 JSON（默认 ../../../policy/policy.rules.json）
 *   GOV_APPROVAL_AUDIT_PATH    审计 NDJSON 路径（空则不写）
 *   GOV_APPROVAL_TIMEOUT_MS    硬超时（默认 2000；<=0 关闭，仅测试用）
 *   GOV_APPROVAL_TEST_DELAY_MS 仅测试用：人为延迟裁决以验证超时路径
 */
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import * as callRegistry from '@gov/shared';
import { decide, RESOLUTION } from './decide.js';

export const name = '@gov/approval';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const DEFAULT_POLICY = path.resolve(HERE, '..', '..', '..', 'policy', 'policy.rules.json');
const TIMEOUT = Symbol('gov.approval.timeout');

function loadPolicy(policyPath) {
  const raw = fs.readFileSync(policyPath, 'utf8');
  const doc = JSON.parse(raw);
  if (!doc || !Array.isArray(doc.rules)) throw new Error('policy document has no rules[]');
  return doc;
}

function sleep(ms) {
  // 仅测试用的故障注入延迟；unref 保证"超时后残留的延迟计时器"不会拖住进程退出。
  return new Promise((resolve) => {
    const timer = setTimeout(resolve, ms);
    if (typeof timer.unref === 'function') timer.unref();
  });
}

/** 硬超时：超时返回 TIMEOUT 哨兵，绝不无限等待；两边任一先落地即清掉计时器。 */
export function withTimeout(promise, timeoutMs) {
  if (!Number.isFinite(timeoutMs) || timeoutMs <= 0) return promise;
  let timer;
  const timeout = new Promise((resolve) => {
    timer = setTimeout(() => resolve(TIMEOUT), timeoutMs);
  });
  return Promise.race([promise, timeout]).finally(() => {
    if (timer) clearTimeout(timer);
  });
}

export function apply(ctx) {
  const policyPath =
    process.env.GOV_APPROVAL_POLICY_JSON ||
    process.env.GOV_POLICY_JSON ||
    DEFAULT_POLICY;
  const auditPath = (process.env.GOV_APPROVAL_AUDIT_PATH || '').trim();
  const timeoutMs = Number.parseInt(process.env.GOV_APPROVAL_TIMEOUT_MS || '2000', 10);
  const testDelay = Number.parseInt(process.env.GOV_APPROVAL_TEST_DELAY_MS || '0', 10);

  let policy = null;
  let policyError = '';
  try {
    policy = loadPolicy(policyPath);
  } catch (error) {
    policyError = `${error && error.message ? error.message : error}`;
  }

  const record = (payload) => {
    if (!auditPath) return;
    try {
      fs.appendFileSync(auditPath, JSON.stringify(payload) + '\n', 'utf8');
    } catch {
      /* 审计失败不得让审批路径崩溃；由 policy_error/挂载事件暴露 */
    }
  };

  record({
    ts: new Date().toISOString(),
    event: 'plugin-mounted',
    exec_layer: 'approval',
    pid: process.pid,
    policy_path: policyPath,
    policy_ok: Boolean(policy),
    policy_error: policyError || null,
    timeout_ms: Number.isFinite(timeoutMs) ? timeoutMs : null,
    audit_path: auditPath || null,
  });

  ctx.on('approval/request', async (request) => {
    const started = Date.now();
    const session =
      request && request.agent && request.agent.session ? request.agent.session : undefined;
    const sessionId = session ? String(session.id ?? '') : '';
    const callId = request && request.callId != null ? String(request.callId) : '';
    const requestedTool = String((request && request.toolName) || '');

    const entry = callRegistry.get(callId);

    let outcome;
    if (!policy) {
      outcome = decide(entry, null);
    } else {
      const work = (async () => {
        if (Number.isFinite(testDelay) && testDelay > 0) await sleep(testDelay);
        return decide(entry, policy);
      })();
      outcome = await withTimeout(work, timeoutMs);
    }

    let result;
    if (outcome === TIMEOUT) {
      result = {
        resolution: RESOLUTION.REJECT,
        reason: 'timeout',
        rule: 'timeout',
        verdict: null,
        required_role: null,
        policy_fingerprint: null,
        args_digest: entry ? entry.args_digest ?? null : null,
      };
    } else if (entry && requestedTool && String(entry.tool) !== requestedTool) {
      result = {
        resolution: RESOLUTION.REJECT,
        reason: 'tool_mismatch',
        rule: 'registry:tool_mismatch',
        verdict: null,
        required_role: null,
        policy_fingerprint: null,
        args_digest: entry.args_digest ?? null,
      };
    } else {
      result = outcome;
    }

    const latencyMs = Math.max(0, Date.now() - started);
    // 审计口径与 `audit.import_external()` 对齐：
    //  - `verdict` 必须是 allow|deny|require_approval（超时/回连失败按**生效结论** deny 记）
    //  - `enforcement` 让导入侧能生成 tool.failed（deny 时）
    const effectiveVerdict =
      result.verdict ?? (result.resolution === RESOLUTION.APPROVE ? 'allow' : 'deny');
    record({
      ts: new Date().toISOString(),
      session_id: sessionId,
      call_id: callId,
      tool: requestedTool || (entry ? String(entry.tool) : null),
      verdict: effectiveVerdict,
      enforcement: result.resolution === RESOLUTION.APPROVE ? 'allow' : 'deny',
      code: result.resolution === RESOLUTION.APPROVE ? null : result.reason,
      resolution: result.resolution,
      reason: result.reason,
      rule: result.rule,
      exec_layer: 'approval',
      latency_ms: latencyMs,
      args_digest: result.args_digest ?? null,
      policy_fingerprint: result.policy_fingerprint ?? null,
      policy_error: policyError || null,
      required_role: result.required_role ?? null,
      timeout_ms: Number.isFinite(timeoutMs) ? timeoutMs : null,
    });

    return result.resolution === RESOLUTION.APPROVE ? 'allowed-once' : 'rejected';
  });
}
