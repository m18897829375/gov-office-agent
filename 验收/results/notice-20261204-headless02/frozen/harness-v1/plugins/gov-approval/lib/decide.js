/**
 * L2 纯判定：把「L1 登记的调用上下文」+「同一份策略」映射成审批结果。
 *
 * 复用 `@gov/pre-execute/judge`（**同一个内核**，不复制逻辑），因此 L1 与 L2
 * 对同一次调用必然得到同一个 verdict/rule（parity 测试会断言这一点）。
 *
 * 语义（fail-closed）：
 *  - 上下文缺失（callId 没回连上）      → reject `args_unknown`
 *  - 策略不可用（文件缺失/非法）         → reject `policy_unavailable`
 *  - judge 抛错                         → reject `policy_unavailable`
 *  - verdict=allow                      → approve（`allowed-once`）
 *  - verdict=deny                       → reject `policy_denied`（带 rule）
 *  - verdict=require_approval           → reject `no_human_approver`（M2 阶段没有人工审批台）
 */

import { judge } from '@gov/pre-execute/judge';

export const RESOLUTION = Object.freeze({ APPROVE: 'approve', REJECT: 'reject' });

/**
 * @param {object|undefined} entry   L1 登记的上下文（@gov/shared）
 * @param {object|null} policy       已解析的 policy.rules.json
 * @param {object} [options]
 * @param {object} [options.subjectFallback]  entry 无 subject 时使用
 * @returns {{resolution:'approve'|'reject', reason:string, rule:string, verdict:string|null,
 *            required_role:string|null, policy_fingerprint:string|null, args_digest:string|null}}
 */
export function decide(entry, policy, options = {}) {
  if (!entry || typeof entry !== 'object') {
    return reject('args_unknown', 'registry:miss', null, null);
  }
  if (!policy || !Array.isArray(policy.rules)) {
    return reject('policy_unavailable', 'policy:none', null, entry.args_digest ?? null);
  }

  const subject = entry.subject || options.subjectFallback || {
    roles: [],
    clearance: 'public',
    tenant_id: '',
    user_id: '',
  };
  const tool = String(entry.tool ?? '');

  let decision;
  try {
    decision = judge(policy, subject, tool, { side_effect: entry.side_effect });
  } catch (error) {
    return reject(
      'policy_unavailable',
      `policy:error:${error && error.message ? error.message : error}`,
      null,
      entry.args_digest ?? null,
    );
  }

  const base = {
    verdict: decision.verdict,
    rule: decision.rule,
    required_role: decision.required_role ?? null,
    policy_fingerprint: decision.policy_fingerprint ?? null,
    args_digest: entry.args_digest ?? null,
  };

  if (decision.verdict === 'allow') {
    return { resolution: RESOLUTION.APPROVE, reason: `rule:${decision.rule}`, ...base };
  }
  if (decision.verdict === 'deny') {
    return { resolution: RESOLUTION.REJECT, reason: 'policy_denied', ...base };
  }
  // require_approval：本阶段没有人工审批台 → 一律拒绝（fail-closed）
  return { resolution: RESOLUTION.REJECT, reason: 'no_human_approver', ...base };
}

function reject(reason, rule, verdict, argsDigest) {
  return {
    resolution: RESOLUTION.REJECT,
    reason,
    rule,
    verdict,
    required_role: null,
    policy_fingerprint: null,
    args_digest: argsDigest,
  };
}
