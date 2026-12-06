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
 *   4) `judge`：allow → approve；deny → reject `policy_denied`
 *      require_approval → **挂起，等人工裁决**（见下）；无人审通道时 reject `no_human_approver`
 *   5) 超过 `GOV_APPROVAL_TIMEOUT_MS`（默认 2000）→ reject `timeout`（**不挂死**）
 *
 * 人工裁决通道（E193，默认关闭；配置后 require_approval 不再一律拒绝）
 * -----------------------------------------------------------------------
 * 开启条件：`GOV_APPROVAL_HUMAN_URL`（API 基址）与 `GOV_APPROVAL_HUMAN_TOKEN`
 * （业务服务账号的 Bearer）都非空。流程：
 *
 *   POST {URL}/v1/approvals/deferred      建挂起单 → {approval_id,status:"pending"}
 *   GET  {URL}/v1/approvals/deferred/{id} 轮询（`GOV_APPROVAL_HUMAN_POLL_MS`，默认 500）
 *        → approved  → resolution=approve（DSH 侧 `allowed-once`，即"回填"后放行一次）
 *        → rejected  → reject `human_rejected`（带 reviewer）
 *        → expired / 超时 → reject `timeout`（fail-closed，不放行）
 *
 * 通道失败（HTTP 500/网络错误）→ reject `no_human_approver` + 审计
 * `approval_channel_error`，**绝不因通道故障放行**。
 *
 * 环境变量：
 *   GOV_APPROVAL_POLICY_JSON   策略 JSON（默认 ../../../policy/policy.rules.json）
 *   GOV_APPROVAL_AUDIT_PATH    审计 NDJSON 路径（空则不写）
 *   GOV_APPROVAL_TIMEOUT_MS    判定硬超时（默认 2000；<=0 关闭，仅测试用）
 *   GOV_APPROVAL_TEST_DELAY_MS 仅测试用：人为延迟裁决以验证超时路径
 *   GOV_APPROVAL_HUMAN_URL     人工裁决 API 基址（空=关闭人审通道）
 *   GOV_APPROVAL_HUMAN_TOKEN   人审 API 的 Bearer（空=关闭人审通道）
 *   GOV_APPROVAL_HUMAN_TIMEOUT_MS  人工等待上限（默认 120000）
 *   GOV_APPROVAL_HUMAN_POLL_MS     轮询间隔（默认 500）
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

function humanChannel() {
  const url = String(process.env.GOV_APPROVAL_HUMAN_URL || '')
    .trim()
    .replace(/\/+$/, '');
  const token = String(process.env.GOV_APPROVAL_HUMAN_TOKEN || '').trim();
  const timeoutMs = Number.parseInt(
    process.env.GOV_APPROVAL_HUMAN_TIMEOUT_MS || '120000',
    10,
  );
  const pollMs = Math.max(
    50,
    Number.parseInt(process.env.GOV_APPROVAL_HUMAN_POLL_MS || '500', 10),
  );
  return { url, token, timeoutMs, pollMs, enabled: Boolean(url && token) };
}

const NO_HUMAN = Object.freeze({
  resolution: RESOLUTION.REJECT,
  reason: 'no_human_approver',
});

/**
 * 挂起一次 `require_approval` 调用，等人工裁决；返回与 `decide()` 同形状的结果。
 * 任何通道故障都落到 `no_human_approver`（fail-closed，不放行）。
 */
async function awaitHumanDecision({
  entry,
  requestedTool,
  sessionId,
  callId,
  channel,
  record,
}) {
  const base = channel.url;
  const headers = {
    'Content-Type': 'application/json',
    Authorization: `Bearer ${channel.token}`,
  };
  const argsDigest = entry ? entry.args_digest ?? null : null;
  const createBody = {
    tool: requestedTool || (entry ? String(entry.tool || '') : ''),
    args_digest: argsDigest,
    rule: 'require_approval',
    required_role: 'reviewer',
    session_id: sessionId,
    call_id: callId,
    subject: (entry && entry.subject) || null,
  };

  let requestId = '';
  const started = Date.now();
  try {
    const resp = await fetch(`${base}/v1/approvals/deferred`, {
      method: 'POST',
      headers,
      body: JSON.stringify(createBody),
    });
    const body = await resp.json().catch(() => ({}));
    if (!resp.ok || !body || !body.approval_id) {
      throw new Error(`create failed: HTTP ${resp.status} ${JSON.stringify(body)}`);
    }
    requestId = String(body.approval_id);
  } catch (error) {
    record({
      ts: new Date().toISOString(),
      event: 'approval-channel-error',
      exec_layer: 'approval',
      phase: 'create',
      call_id: callId,
      tool: createBody.tool,
      error: `${error && error.message ? error.message : error}`,
    });
    return { ...NO_HUMAN, rule: 'approval:channel_unavailable', approval_request_id: null };
  }

  record({
    ts: new Date().toISOString(),
    event: 'approval-suspended',
    exec_layer: 'approval',
    approval_request_id: requestId,
    call_id: callId,
    tool: createBody.tool,
    timeout_ms: channel.timeoutMs,
  });

  const deadline = started + (Number.isFinite(channel.timeoutMs) ? channel.timeoutMs : 120000);
  let lastStatus = 'pending';
  while (Date.now() < deadline) {
    await sleep(channel.pollMs);
    try {
      const resp = await fetch(
        `${base}/v1/approvals/deferred/${encodeURIComponent(requestId)}`,
        { method: 'GET', headers },
      );
      if (!resp.ok) throw new Error(`poll HTTP ${resp.status}`);
      const body = await resp.json();
      lastStatus = String((body && body.status) || 'pending');
      if (lastStatus === 'approved') {
        return {
          resolution: RESOLUTION.APPROVE,
          reason: 'human_approved',
          rule: 'approval:human',
          verdict: 'require_approval',
          required_role: 'reviewer',
          policy_fingerprint: null,
          args_digest: argsDigest,
          approval_request_id: requestId,
          reviewer: (body && body.approver) || null,
        };
      }
      if (lastStatus === 'rejected') {
        return {
          resolution: RESOLUTION.REJECT,
          reason: 'human_rejected',
          rule: 'approval:human',
          verdict: 'require_approval',
          required_role: 'reviewer',
          policy_fingerprint: null,
          args_digest: argsDigest,
          approval_request_id: requestId,
          reviewer: (body && body.approver) || null,
        };
      }
      if (lastStatus === 'expired') break;
    } catch (error) {
      record({
        ts: new Date().toISOString(),
        event: 'approval-channel-error',
        exec_layer: 'approval',
        phase: 'poll',
        approval_request_id: requestId,
        error: `${error && error.message ? error.message : error}`,
      });
      break;
    }
  }

  record({
    ts: new Date().toISOString(),
    event: 'approval-timeout',
    exec_layer: 'approval',
    approval_request_id: requestId,
    call_id: callId,
    tool: createBody.tool,
    last_status: lastStatus,
    waited_ms: Date.now() - started,
  });
  return {
    resolution: RESOLUTION.REJECT,
    reason: 'timeout',
    rule: 'approval:human_timeout',
    verdict: 'require_approval',
    required_role: 'reviewer',
    policy_fingerprint: null,
    args_digest: argsDigest,
    approval_request_id: requestId,
    reviewer: null,
  };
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

  let auditWarningShown = false;
  const record = (payload) => {
    if (!auditPath) return;
    try {
      fs.appendFileSync(auditPath, JSON.stringify(payload) + '\n', 'utf8');
    } catch (error) {
      // WP9（a2）：审计写失败**必须报出来**（与 L1 同一口径；静默吞掉会让
      // "插件没挂" 与 "插件挂了但写不进去" 无法区分）。
      if (!auditWarningShown) {
        auditWarningShown = true;
        console.error(
          `[gov/approval] audit write failed (${auditPath}): ${
            error && error.message ? error.message : error
          }`,
        );
      }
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

    // require_approval + 人审通道已配置 → 挂起等人工裁决，再回填
    const channel = humanChannel();
    if (
      result.resolution === RESOLUTION.REJECT &&
      result.reason === 'no_human_approver' &&
      channel.enabled
    ) {
      result = await awaitHumanDecision({
        entry,
        requestedTool,
        sessionId,
        callId,
        channel,
        record,
      });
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
      approval_request_id: result.approval_request_id ?? null,
      reviewer: result.reviewer ?? null,
      human_channel: channel.enabled,
      timeout_ms: Number.isFinite(timeoutMs) ? timeoutMs : null,
    });

    return result.resolution === RESOLUTION.APPROVE ? 'allowed-once' : 'rejected';
  });
}
