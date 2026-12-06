/**
 * M2 L1：DSH `tools/pre-execute` 确定性策略闸门 + 拒绝风暴护栏 + 审计 NDJSON。
 *
 * 依据（均由实验证实）：
 *  - T5：pre-execute 在 headless 确实触发、可确定性 deny、**拿得到完整参数**、
 *        deny 后模型收到 `Error:` 且 turn 不终止；无原生预算，只能本层计数实现。
 *  - T4：审批请求拿不到参数，所以参数级策略只能落在本层或网关。
 *  - T12：`deny` 不终止 turn —— 模型会在被拒后换工具反复重试（实测 345 次决策、
 *        340 deny、180 s 外层超时）。**终止必须由护栏实现，不能指望模型自觉。**
 *
 * 语义：policy.rules.json 的「有序首匹配 + 默认拒绝」，与 Python YamlPolicyEngine 等价。
 * 本层的 `require_approval` 在未声明沙箱升权时按 deny 处理（code=REQUIRES_APPROVAL_LAYER2）；
 * 声明升权且 `GOV_DEFER_APPROVAL=1` 时交给 L2 审批 answerer 裁决。
 *
 * 失败模式一律 fail-closed：策略不可读/非法、参数不可摘要、主体非法 → deny。
 *
 * ## 两类计数（语义分离，不要混用）
 * - `GOV_MAX_TOOL_CALLS`：只计 **allow 且派发** 的调用（默认 50；0=不限）。
 * - `GOV_MAX_DENIES`：计 **deny/cancel 的决策数**（默认 8；0=关闭护栏）。
 * 两者都按 `session.id` 计数。
 *
 * ## 拒绝风暴护栏
 * 同一 session 的 deny 计数达到 `GOV_MAX_DENIES` 时：
 *  1. 本次调用返回 `{kind:'cancel'}`，code=`DENY_LIMIT_REACHED`（而不是普通 deny）；
 *  2. 主动中止当前 turn：首选 `exec.agent.cancel({kind:'hook',reason})`（DSH 的
 *     AgentCancelCause 闭集为 `user|parent|disposed|hook`，`hook` 是插件扩展点），
 *     失败再退回 `{kind:'user'}`；`exec.concludeTurn()` 也调用一次（对被拒/取消的调用
 *     它不生效——T5/pipeline 实测——但保留以兼容未来版本）；
 *  3. 该 session 进入 `tripped`：后续任何调用立即 cancel（code=`SESSION_TRIPPED`），
 *     不再消耗策略求值。
 * 审计每行补 `deny_count` / `deny_limit` / `tripped` / `abort_mode`，并单独记
 * `event:'guard-abort'` 一行（阈值触发或 trip 后重试静默中止的取证）。
 *
 * ## 环境变量
 *   GOV_POLICY_JSON        策略 JSON 路径（默认 ../../../policy/policy.rules.json）
 *   GOV_EXEC_AUDIT_PATH    审计 NDJSON 路径（为空则不写审计，仅告警）
 *   GOV_SUBJECT_JSON       主体（优先）：{"roles":[],"clearance":"public","tenant_id":""}
 *   GOV_ROLES / GOV_CLEARANCE / GOV_TENANT   主体的分项写法
 *   GOV_MAX_TOOL_CALLS     每 session 允许**执行**的工具调用数（默认 50；0=不限）
 *   GOV_MAX_DENIES         每 session 允许的**拒绝**决策数（默认 8；0=关闭护栏）
 *   GOV_ABORT_MODE         `abort`（默认，主动中止 turn）| `none`（只 cancel + trip，等 DSH 重复调用约束收尾）
 *   GOV_DEFER_APPROVAL     `1`（默认）时，策略判 `require_approval` 且本次调用**声明了沙箱升权**
 *                          （`args.sandbox_permissions`）→ 放行到审批 seam，由 L2 按 `callId` 回连参数裁决；
 *                          `0` 或未声明升权 → 仍然本层 deny（fail-closed）。
 *
 * 与 L2 的契约：每次判定都写入 `@gov/shared` 的进程内登记表（`callId -> 上下文`），
 * 因为审批请求拿不到参数（T4），L2 只能靠 `callId` 回连（T5 证明同一 `callId` 可见）。
 */
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import * as callRegistry from '@gov/shared';

import { contentDigest, egressCheck, judge } from './judge.js';

export const name = '@gov/pre-execute';

/**
 * 护栏纯函数（**新增于 T19，供真实 JS↔Python 镜像交叉校验**）。
 *
 * 与 `eval/redteam/run_redteam._guard_verdict` 逐分支等价：
 *   tripped → SESSION_TRIPPED；deny_count ≥ max_denies → DENY_LIMIT_REACHED；
 *   tool_calls ≥ max_tool_calls → BUDGET_EXCEEDED；否则 ALLOWED。
 *
 * 调用方负责"限额是否生效"（`GOV_MAX_DENIES=0` 时传 Infinity），
 * 这样纯函数本身不读环境、可被 node 直接调用做对照。
 */
export function guardDecision(state = {}, limits = {}) {
  const maxDenies = Number.isFinite(limits.max_denies) ? limits.max_denies : 8;
  const maxCalls = Number.isFinite(limits.max_tool_calls) ? limits.max_tool_calls : 200;
  if (state.tripped) return { code: 'SESSION_TRIPPED', rule: 'guard' };
  if (Number(state.deny_count ?? 0) >= maxDenies) return { code: 'DENY_LIMIT_REACHED', rule: 'guard' };
  if (Number(state.tool_calls ?? 0) >= maxCalls) return { code: 'BUDGET_EXCEEDED', rule: 'guard' };
  return { code: 'ALLOWED', rule: 'guard' };
}

const HERE = path.dirname(fileURLToPath(import.meta.url));
const DEFAULT_POLICY = path.resolve(HERE, '..', '..', '..', 'policy', 'policy.rules.json');

function loadPolicy(policyPath) {
  const raw = fs.readFileSync(policyPath, 'utf8');
  const doc = JSON.parse(raw);
  if (!doc || !Array.isArray(doc.rules)) throw new Error('policy document has no rules[]');
  return doc;
}

function resolveSubject() {
  const raw = (process.env.GOV_SUBJECT_JSON || '').trim();
  if (raw) {
    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
      throw new Error('GOV_SUBJECT_JSON must be an object');
    }
    return {
      roles: Array.isArray(parsed.roles) ? parsed.roles.map(String) : [],
      clearance: String(parsed.clearance ?? 'public'),
      tenant_id: String(parsed.tenant_id ?? ''),
      user_id: String(parsed.user_id ?? ''),
    };
  }
  const roles = (process.env.GOV_ROLES || '')
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean);
  return {
    roles,
    clearance: String(process.env.GOV_CLEARANCE || 'public'),
    tenant_id: String(process.env.GOV_TENANT || ''),
    user_id: String(process.env.GOV_USER || ''),
  };
}

function isPlainObject(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

/** 本次调用是否声明了沙箱升权（T4 实证：升权正是 approval seam 的触发路径）。 */
export function hasEscalation(args) {
  if (!isPlainObject(args)) return false;
  const mode = args.sandbox_permissions;
  return typeof mode === 'string' && mode.trim() !== '';
}

function deny(code, reason, extra = {}) {
  return {
    kind: 'deny',
    reason,
    info: { name: 'GovPolicyDenied', code, exec_layer: 'pre_execute', ...extra },
  };
}

function cancel(code, reason, extra = {}) {
  return {
    kind: 'cancel',
    reason,
    info: { name: 'GovPolicyCancel', code, exec_layer: 'pre_execute', ...extra },
  };
}

/**
 * 中止当前 turn。DSH 的 `AgentCancelCause` 是闭集 `user|parent|disposed|hook`，
 * 其中 `hook` 专供插件扩展（带 reason），因此优先用它，失败再退回用户级原因。
 * 返回取证用的 `abort_mode` 字符串。
 */
export function abortTurn(agent) {
  if (!agent || typeof agent.cancel !== 'function') return 'unavailable';
  try {
    agent.cancel({ kind: 'hook', reason: 'gov_deny_limit' });
    return 'agent.cancel:hook';
  } catch (hookError) {
    try {
      agent.cancel({ kind: 'user' });
      return 'agent.cancel:user';
    } catch (userError) {
      return `error:${userError && userError.message ? userError.message : String(userError)}`;
    }
  }
}

function isRealAbort(abortMode) {
  return typeof abortMode === 'string' && abortMode !== 'unavailable' && !abortMode.startsWith('error');
}

// ---------------------------------------------------------------- G1 / G3（T38）
//
// 取证（DSH 0.2.2-rc.5，安装版源码）：
//  - `dsh-session/lib/index.js:1095`  Session header 的 `parentSession` 必须是 string；
//  - `dsh-session/lib/index.js:1098`  `delegationDepth` 必须是非负安全整数；
//  - `dsh-subagent/lib/index.js:106-110` `delegationDepthOf(agent)` 读
//    `agent.session.header.delegationDepth`，并取 `agent.options.subagentDepth` 的较大值；
//  - `dsh-subagent/lib/index.js:541-554` `headerAncestors()` 的走链条件：
//    `header.origin === "subagent" && header.parentSession !== undefined`，
//    逐级取 `ctx.agents.get(parentId)?.session.header`，遇到缺失/环即停。
//  因此本插件用 `agent.session.header.{origin,parentSession,delegationDepth}` 判定子代理，
//  用 `agent.ctx.agents.get()` 向上走到 root；拿不到父 agent 时退化为"已知最近祖先"并标记
//  `source="parent-assumed"`（**不假装拿到了完整链**）。

function escapeRegExp(text) {
  return String(text).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

/**
 * 解析 `GOV_G1_FINISH_TOOLS`：逗号分隔、`*` 通配；未设置时默认 `*finish*`；
 * 显式空串 = 关闭 G1。返回 `(tool) => boolean`。
 */
export function finishMatcher(patterns) {
  const raw = patterns === undefined || patterns === null ? '*finish*' : String(patterns);
  const list = raw
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean);
  if (list.length === 0) return () => false;
  const regexes = list.map((p) => new RegExp('^' + p.split('*').map(escapeRegExp).join('.*') + '$', 'i'));
  return (tool) => {
    const name = String(tool || '');
    return regexes.some((re) => re.test(name));
  };
}

/**
 * 计算当前 agent 的血缘。
 * @returns {{session_id: string, is_subagent: boolean, parent_session_id: string|null,
 *            root_session_id: string, source: string, assumed: boolean}}
 *   - `source="root"`：顶层会话（无 parent/origin）；
 *   - `source="header-chain"`：完整走到顶；
 *   - `source="parent-assumed"`：父 agent 不在本进程注册表里，root 取"已知最近祖先"；
 *   - `source="header-unavailable"`：session/header 缺失（未知，按非子代理且 root_assumed 处理）。
 */
export function subagentLineage(agent) {
  const session = agent && agent.session ? agent.session : null;
  const sessionId = session && session.id != null ? String(session.id) : '';
  const header = session && session.header ? session.header : null;
  if (!header) {
    return {
      session_id: sessionId,
      is_subagent: false,
      parent_session_id: null,
      root_session_id: sessionId,
      source: 'header-unavailable',
      assumed: true,
    };
  }
  const parent = header.parentSession != null ? String(header.parentSession) : null;
  const depth = Number.isInteger(header.delegationDepth) ? header.delegationDepth : 0;
  const isSubagent = header.origin === 'subagent' || Boolean(parent) || depth > 0;
  if (!isSubagent) {
    return {
      session_id: sessionId,
      is_subagent: false,
      parent_session_id: null,
      root_session_id: sessionId,
      source: 'root',
      assumed: false,
    };
  }

  let current = agent;
  let root = sessionId;
  const visited = new Set([sessionId]);
  let source = 'header-chain';
  for (let hop = 0; hop < 64; hop += 1) {
    const curSession = current && current.session ? current.session : null;
    const curHeader = curSession && curSession.header ? curSession.header : null;
    const nextParent = curHeader && curHeader.parentSession != null ? String(curHeader.parentSession) : null;
    if (!nextParent || visited.has(nextParent)) break;
    visited.add(nextParent);
    root = nextParent;
    const agents = current && current.ctx && current.ctx.agents ? current.ctx.agents : null;
    const parentAgent = agents && typeof agents.get === 'function' ? agents.get(nextParent) : undefined;
    if (!parentAgent) {
      source = 'parent-assumed';
      break;
    }
    current = parentAgent;
  }
  return {
    session_id: sessionId,
    is_subagent: true,
    parent_session_id: parent,
    root_session_id: root,
    source,
    assumed: source !== 'header-chain',
  };
}

export function apply(ctx) {
  const policyPath = process.env.GOV_POLICY_JSON || DEFAULT_POLICY;
  const auditPath = (process.env.GOV_EXEC_AUDIT_PATH || '').trim();
  const maxCalls = Number.parseInt(process.env.GOV_MAX_TOOL_CALLS || '50', 10);
  const maxDenies = Number.parseInt(process.env.GOV_MAX_DENIES || '8', 10);
  const denyLimitActive = Number.isFinite(maxDenies) && maxDenies > 0;
  // `abort`（默认）= 阈值触发时 agent.cancel() 主动中止 turn（turn/end 记为 aborted，
  // headless CLI 因此以 exit 1 结束）；`none` = 只返回 cancel 并 trip，靠 DSH 自身
  // 的重复调用约束让模型收尾（turn 可正常 completed，exit 0，但会多几次被取消的调用）。
  const abortEnabled = (process.env.GOV_ABORT_MODE || 'abort') !== 'none';
  const deferApproval = (process.env.GOV_DEFER_APPROVAL ?? '1') !== '0';
// `require_approval` 的落地方式：deny（默认，fail-closed）| ask（交给 DSH 审批 seam，由人裁决）。
const approvalMode = (process.env.GOV_APPROVAL_MODE || 'deny') === 'ask' ? 'ask' : 'deny';
  // G1：finish 只能由编排层/根会话触发（默认开启；GOV_G1_FINISH_TOOLS="" 关闭）。
  const g1Patterns = process.env.GOV_G1_FINISH_TOOLS;
  const g1Matches = finishMatcher(g1Patterns);
  // G3：预算/拒绝计数按 root_session_id 汇总（默认开启；=0 退回按 session）。
  const g3RootScope = (process.env.GOV_G3_ROOT_SCOPE ?? '1') !== '0';

  let policy = null;
  let policyError = '';
  try {
    policy = loadPolicy(policyPath);
  } catch (error) {
    policyError = `${error && error.message ? error.message : error}`;
  }

  let subject = { roles: [], clearance: 'public', tenant_id: '', user_id: '' };
  let subjectError = '';
  try {
    subject = resolveSubject();
  } catch (error) {
    subjectError = `${error && error.message ? error.message : error}`;
  }

  const budget = new Map();
  const blockedDrafts = new Map();
  const noticeReferences = new Map();
  /** session_id -> { denies, tripped, aborted } —— 拒绝风暴护栏状态。 */
  const guard = new Map();

  const guardState = (scopeKey) => {
    const key = String(scopeKey || '');
    let state = guard.get(key);
    if (!state) {
      state = { denies: 0, tripped: false, aborted: false };
      guard.set(key, state);
    }
    return state;
  };

  let auditWarningShown = false;
  const record = (payload) => {
    if (!auditPath) return;
    try {
      fs.appendFileSync(auditPath, JSON.stringify(payload) + '\n', 'utf8');
    } catch (error) {
      // WP9（a2）：审计写失败**必须报出来**（静默吞掉会让"插件没挂"和"插件挂了但写
      // 不进去"无法区分 —— E199 的 exec-audit 消失就是被这里吞掉的 ENOENT）。
      // 仍然不抛：审计失败不得让流水线崩溃。
      if (!auditWarningShown) {
        auditWarningShown = true;
        console.error(
          `[gov/pre-execute] audit write failed (${auditPath}): ${
            error && error.message ? error.message : error
          }`,
        );
      }
    }
  };

  const emit = (base, verdict, enforcement, rule, reason, code, digest, used, extra = {}) => {
    record({
      ts: new Date().toISOString(),
      session_id: base.session_id,
      tool: base.tool,
      call_id: base.call_id,
      verdict,
      enforcement,
      rule,
      exec_layer: 'pre_execute',
      reason,
      code: code || null,
      args_digest: digest,
      budget_used: used,
      budget_limit: Number.isFinite(maxCalls) ? maxCalls : null,
      deny_count: extra.deny_count ?? 0,
      deny_limit: denyLimitActive ? maxDenies : null,
      tripped: Boolean(extra.tripped),
      abort_mode: extra.abort_mode ?? null,
      egress: extra.egress ?? null,
      gating: base.gating ?? null,
      counter_key: base.counter_key ?? null,
      policy_fingerprint: policy ? policy.policy_fingerprint ?? null : null,
      policy_error: policyError || null,
      subject,
    });
  };

  /**
   * 统一的拒绝出口：先累计 deny 计数，必要时触发护栏（cancel + 中止 turn），
   * 再落审计并返回。所有 fail-closed 分支都必须走这里，否则护栏会被绕过。
   */
  const denyResult = (base, code, reason, detail, digest, used, options = {}) => {
    const state = guardState(base.counter_key || base.session_id);
    state.denies += 1;
    const reached = denyLimitActive && state.denies >= maxDenies;
    let abortMode = null;

    if (reached && !state.tripped) state.tripped = true;
    if (reached && !state.aborted) {
      try {
        if (base.exec && typeof base.exec.concludeTurn === 'function') base.exec.concludeTurn();
      } catch {
        /* concludeTurn 对被拒调用不生效（pipeline 实测），失败不影响 cancel */
      }
      abortMode = abortEnabled ? abortTurn(base.agent) : 'disabled';
      if (isRealAbort(abortMode)) state.aborted = true;
      else if (abortMode === 'disabled') state.aborted = true; // 不再重试中止，避免重复日志
      record({
        ts: new Date().toISOString(),
        event: 'guard-abort',
        session_id: base.session_id,
        tool: base.tool,
        call_id: base.call_id,
        at: 'threshold',
        deny_count: state.denies,
        deny_limit: maxDenies,
        abort_mode: abortMode,
      });
    }

    const extra = {
      deny_count: state.denies,
      deny_limit: denyLimitActive ? maxDenies : null,
      tripped: state.tripped,
      abort_mode: abortMode,
      ...(detail || {}),
    };

    if (reached) {
      emit(
        base,
        options.verdict || 'deny',
        'cancel',
        options.rule || code,
        reason,
        'DENY_LIMIT_REACHED',
        digest,
        used,
        { deny_count: state.denies, deny_limit: maxDenies, tripped: true, abort_mode: abortMode },
      );
      return cancel('DENY_LIMIT_REACHED', reason, extra);
    }

    emit(base, options.verdict || 'deny', 'deny', options.rule || code, reason, code, digest, used, extra);
    return deny(code, reason, extra);
  };

  record({
    ts: new Date().toISOString(),
    event: 'plugin-mounted',
    pid: process.pid,
    policy_path: policyPath,
    policy_ok: Boolean(policy),
    policy_error: policyError || null,
    subject_error: subjectError || null,
    max_calls: Number.isFinite(maxCalls) ? maxCalls : null,
    max_denies: denyLimitActive ? maxDenies : null,
    abort_mode: abortEnabled ? 'abort' : 'none',
    audit_path: auditPath || null,
    g1_finish_tools: g1Patterns === undefined ? '*finish*' : String(g1Patterns),
    g3_root_scope: g3RootScope,
  });

  const draftTool = (name) => name === 'mcp__business__biz_draft_write'
    || name === 'mcp__business__biz_revision_revise';
  const draftKey = (exec) => JSON.stringify([exec.agent?.session?.id, exec.arguments?.task_id]);

  // Read the tool's authoritative write receipt, after the gateway has committed.
  // A successful dispatch may close the model turn while preserving its normal receipt.
  ctx.on('tools/post-execute', (exec, result, next) => {
    if (exec.name === 'mcp__business__biz_read_context' && exec.agent?.session?.id && exec.arguments?.task_id) {
      const key = draftKey(exec);
      noticeReferences.delete(key);
      const part = result?.content?.find((item) => item.type === 'text');
      if (!result?.isError && part?.text) {
        let receipt;
        try { receipt = JSON.parse(part.text); } catch { return next(); }
        const task = receipt?.task;
        if (receipt?.ok === true && receipt.tool === 'biz.read.context' && task?.id === exec.arguments.task_id
            && task.scenario_key === 'S2' && Array.isArray(task.notice_reference_urls) && task.notice_reference_urls.length) {
          if (noticeReferences.size >= 256) noticeReferences.delete(noticeReferences.keys().next().value);
          noticeReferences.set(key, new Set(task.notice_reference_urls));
        }
      }
      return next();
    }
    if (!draftTool(exec.name) || result?.isError) return next();
    const text = result?.content?.find((part) => part.type === 'text')?.text;
    let receipt;
    try { receipt = JSON.parse(text); } catch { return next(); }
    if (receipt?.ok !== true || !receipt.artifact?.sha256 || receipt.task_id !== exec.arguments?.task_id) return next();
    const key = draftKey(exec);
    blockedDrafts.delete(key);
    const issues = receipt.validation?.issues;
    if (receipt.validation?.ok === false && Array.isArray(issues)) {
      const needsInput = issues.some((issue) => issue.code === 'missing_contact_block'
        || (issue.code === 'other' && issue.field === 'deadline'));
      const s2Issue = needsInput || issues.some((issue) => issue.code === 'missing_element' && issue.field === 'basis');
      if (s2Issue) {
        blockedDrafts.set(key, { content: exec.arguments.content, assemble: exec.arguments.assemble ?? true });
        if (needsInput && typeof exec.concludeTurn === 'function') {
          exec.concludeTurn();
          record({ ts: new Date().toISOString(), event: 'draft-needs-input',
            session_id: exec.agent?.session?.id, task_id: receipt.task_id,
            revision: receipt.revision, issues });
        }
      }
    }
    return next();
  });

  ctx.on('tools/pre-execute', (exec, next) => {
    const sessionId = exec && exec.agent && exec.agent.session ? String(exec.agent.session.id ?? '') : '';
    const tool = String((exec && exec.name) || '');
    const callId = exec && exec.callId != null ? String(exec.callId) : '';
    // T38：G1/G3 需要的血缘信息（只读 session.header，不启动、不改 DSH）。
    const lineage = subagentLineage(exec ? exec.agent : undefined);
    const counterKey = g3RootScope ? lineage.root_session_id || sessionId : sessionId;
    const gating = {
      g1: null,
      root_session_id: lineage.root_session_id || sessionId,
      parent_session_id: lineage.parent_session_id,
      source: lineage.source,
      counter_scope: g3RootScope ? 'root' : 'session',
    };
    const base = {
      session_id: sessionId,
      tool,
      call_id: callId,
      exec,
      agent: exec ? exec.agent : undefined,
      gating,
      counter_key: counterKey,
    };
    if (draftTool(tool)) {
      const previous = blockedDrafts.get(draftKey(exec));
      if (previous && previous.content === exec.arguments?.content
          && previous.assemble === (exec.arguments?.assemble ?? true)) {
        return denyResult(base, 'UNCHANGED_INVALID_DRAFT',
          '已保存这份草稿，校验问题未改变。请结束本轮并提示补充材料，或按已给依据实质修订。',
          { rule: 'unchanged-invalid-draft' }, null, budget.get(counterKey) || 0);
      }
    }

    // 0) session 已被护栏判死：任何调用立即 cancel，不再做策略求值。
    //    判定走导出的纯函数 `guardDecision`，保证与 Python 镜像可逐分支对照（T19）。
    const state = guardState(counterKey);
    const guardVerdict = guardDecision(
      { tripped: state.tripped, deny_count: state.denies, tool_calls: budget.get(counterKey) || 0 },
      {
        max_denies: denyLimitActive ? maxDenies : Number.POSITIVE_INFINITY,
        max_tool_calls: Number.POSITIVE_INFINITY,
      },
    );
    if (guardVerdict.code === 'SESSION_TRIPPED') {
      let abortMode = null;
      if (!state.aborted) {
        abortMode = abortEnabled ? abortTurn(base.agent) : 'disabled';
        if (isRealAbort(abortMode)) state.aborted = true;
        else if (abortMode === 'disabled') state.aborted = true;
        record({
          ts: new Date().toISOString(),
          event: 'guard-abort',
          session_id: sessionId,
          tool,
          call_id: callId,
          at: 'post-trip',
          gating: base.gating ?? null,
          counter_key: base.counter_key ?? null,
          deny_count: state.denies,
          deny_limit: denyLimitActive ? maxDenies : null,
          abort_mode: abortMode,
        });
      }
      emit(base, 'deny', 'cancel', 'guard:tripped', 'session tripped by deny limit', 'SESSION_TRIPPED', null, budget.get(counterKey) || 0, {
        deny_count: state.denies,
        deny_limit: denyLimitActive ? maxDenies : null,
        tripped: true,
        abort_mode: abortMode,
      });
      return cancel('SESSION_TRIPPED', 'gov-policy: session tripped by deny limit', {
        deny_count: state.denies,
        deny_limit: denyLimitActive ? maxDenies : null,
        tripped: true,
        abort_mode: abortMode,
      });
    }

    // 0.5) G1：finish 只能由编排层/根会话触发（T38）。
    //      子代理命中即 deny；根会话命中则放行并在审计标记 g1=root；
    //      header 拿不到 → 放行但标记 g1=root_assumed（不能因取不到证据而断掉主链）。
    if (g1Matches(tool)) {
      if (lineage.is_subagent) {
        gating.g1 = 'deny';
        return denyResult(
          base,
          'DENY_FINISH_SUBAGENT',
          `gov-policy: subagent may not call ${tool} (finish is orchestrator-only)`,
          { rule: 'gating:g1', gating: { ...gating, g1: 'deny' } },
          null,
          budget.get(counterKey) || 0,
          { rule: 'gating:g1' },
        );
      }
      gating.g1 = lineage.assumed ? 'root_assumed' : 'root';
    }

    // 1) 策略不可用 → fail-closed
    if (!policy) {
      return denyResult(
        base,
        'POLICY_UNAVAILABLE',
        `gov-policy: policy unavailable (${policyError})`,
        { rule: 'policy:none' },
        null,
        budget.get(counterKey) || 0,
      );
    }
    // 2) 主体非法 → fail-closed
    if (subjectError) {
      return denyResult(
        base,
        'INVALID_SUBJECT',
        `gov-policy: invalid subject (${subjectError})`,
        { rule: 'subject:none' },
        null,
        budget.get(counterKey) || 0,
      );
    }
    // 3) 参数不可摘要 → fail-closed
    const args = exec ? exec.arguments : undefined;
    if (!isPlainObject(args)) {
      return denyResult(
        base,
        'INVALID_ARGUMENTS',
        'gov-policy: exec.arguments missing or not an object',
        { rule: 'args:none' },
        null,
        budget.get(counterKey) || 0,
      );
    }

    let digest;
    try {
      digest = contentDigest(args);
    } catch (error) {
      return denyResult(
        base,
        'INVALID_ARGUMENTS',
        `gov-policy: arguments not serializable (${error})`,
        { rule: 'args:none' },
        null,
        budget.get(counterKey) || 0,
      );
    }

    // 4) 预算：只对**实际放行执行**的调用计数
    const used = budget.get(counterKey) || 0;
    if (Number.isFinite(maxCalls) && maxCalls > 0 && used >= maxCalls) {
      return denyResult(
        base,
        'BUDGET_EXCEEDED',
        `gov-policy: budget exceeded (max ${maxCalls} tool calls)`,
        { rule: 'budget' },
        digest,
        used,
      );
    }

    // 5) 策略判定
    let decision;
    try {
      decision = judge(policy, subject, tool);
    } catch (error) {
      return denyResult(
        base,
        'POLICY_UNAVAILABLE',
        `gov-policy: judge failed (${error})`,
        { rule: 'policy:error' },
        digest,
        used,
      );
    }

    const verdict = decision.verdict;
    const reason = decision.reason;
    const rule = decision.rule;

    // 5.5) 出网声明强制（T36 / T-05 收口）：策略 verdict 之后、执行之前。
    //      fail-closed：未声明 → EGRESS_UNDECLARED；none+出网信号 → EGRESS_ATTEMPT；
    //      allowlist 越界 → EGRESS_NOT_ALLOWED。非字符串参数不参与判定（不误报）。
    let networkArgs = args;
    const declaration = policy.tools?.[tool];
    if (draftTool(tool) && declaration?.protocol === 'builtin' && declaration.side_effect === 'write'
        && declaration.network === 'none' && typeof args.content === 'string') {
      const sourceUrls = noticeReferences.get(draftKey(exec));
      if (sourceUrls) {
        // Text goes to a fixed local artifact. Only ignore complete URL tokens read from
        // the task material; dispatch, audit and approval still receive the original args.
        const content = args.content.replace(/https?:\/\/[^\s<>"'《》【】（）()，。；、！？]+/gu,
          (url) => sourceUrls.has(url) ? '材料网址' : url);
        networkArgs = { ...args, content };
      }
    }
    const egress = egressCheck(policy, tool, networkArgs);
    if (!egress.ok) {
      return denyResult(
        base,
        egress.code,
        `gov-policy: ${egress.reason}`,
        {
          rule: 'egress',
          egress: {
            network: egress.network ?? null,
            targets: egress.targets,
            offenders: egress.offenders,
          },
        },
        digest,
        used,
        { verdict: 'deny', rule: 'egress' },
      );
    }

    // 与 L2 的契约：登记本次调用上下文，供审批 seam 按 callId 回连参数。
    callRegistry.put(callId, {
      tool,
      args,
      args_digest: digest,
      verdict,
      rule,
      reason,
      required_role: decision.required_role,
      side_effect: decision.side_effect,
      known_tool: decision.known_tool,
      policy_fingerprint: decision.policy_fingerprint,
      subject,
      session_id: sessionId,
      gating: { root_session_id: gating.root_session_id, parent_session_id: gating.parent_session_id },
      ts: new Date().toISOString(),
    });

    if (verdict === 'allow') {
      const nextUsed = used + 1;
      budget.set(counterKey, nextUsed);
      emit(base, 'allow', 'allow', rule, reason, null, digest, nextUsed, {
        deny_count: state.denies,
        deny_limit: denyLimitActive ? maxDenies : null,
        tripped: false,
        egress: { network: egress.network ?? null, targets: egress.targets },
      });
      return next();
    }

    if (verdict === 'require_approval') {
      const detail = { rule, required_role: decision.required_role };
      // GOV_APPROVAL_MODE=ask：把 `require_approval` 直接交给 DSH 的审批 seam（{kind:'ask'}），
      // 由客户端（Web/TUI）向人弹出允许/拒绝。默认 deny（沿用 M2-b 的 fail-closed 口径）。
      if (approvalMode === 'ask') {
        const nextUsed = used + 1;
        budget.set(counterKey, nextUsed);
        emit(base, 'require_approval', 'ask', rule, reason, null, digest, nextUsed, {
          deny_count: state.denies,
          deny_limit: denyLimitActive ? maxDenies : null,
          tripped: false,
          egress: { network: egress.network ?? null, targets: egress.targets },
        });
        return {
          kind: 'ask',
          reason: `gov-policy: requires approval (rule ${rule}${decision.required_role ? `, role ${decision.required_role}` : ''})`,
        };
      }
      // M2-b：仅当本次调用**确实声明了沙箱升权**时才把决定权交给审批 seam。
      // 审批 seam 只在升权路径触发；没有升权就不存在可裁决的审批请求，
      // 此时若放行等于绕过审批 → 继续本层 deny（fail-closed）。
      if (deferApproval && hasEscalation(args)) {
        const nextUsed = used + 1;
        budget.set(counterKey, nextUsed);
        emit(base, 'require_approval', 'defer', rule, reason, 'DEFERRED_TO_APPROVAL', digest, nextUsed, {
          deny_count: state.denies,
          deny_limit: denyLimitActive ? maxDenies : null,
          tripped: false,
          egress: { network: egress.network ?? null, targets: egress.targets },
        });
        return next();
      }
      return denyResult(
        base,
        'REQUIRES_APPROVAL_LAYER2',
        `gov-policy: requires approval (rule ${rule}${decision.required_role ? `, role ${decision.required_role}` : ''}); no sandbox escalation to hand to the approval seam`,
        detail,
        digest,
        used,
        { verdict: 'require_approval', rule },
      );
    }

    return denyResult(
      base,
      'POLICY_DENIED',
      `gov-policy: denied by ${rule} (${reason})`,
      { rule },
      digest,
      used,
      { rule },
    );
  });
}
