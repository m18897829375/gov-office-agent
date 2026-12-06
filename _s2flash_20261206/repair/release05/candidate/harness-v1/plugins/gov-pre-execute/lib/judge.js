/**
 * 纯判定内核：与 Python `YamlPolicyEngine` 的「有序首匹配 + 默认拒绝」逐字段等价。
 *
 * 只依赖 policy.rules.json（由 policy/compile_json.py 生成），不读环境、不写文件，
 * 便于 node --test 与 Python↔JS 一致性回归直接调用。
 */

import { createHash } from 'node:crypto';

/** Python fnmatch 的等价子集：`*` → `.*`，`?` → `.`，其余字符转义。 */
export function compileToolPattern(pattern) {
  let out = '^';
  for (const ch of String(pattern ?? '*')) {
    if (ch === '*') out += '.*';
    else if (ch === '?') out += '.';
    else out += ch.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  }
  return new RegExp(out + '$');
}

/** 稳定序列化：键排序、紧凑分隔符（与 Python canonical_json 一致）。 */
export function canonicalJson(value) {
  if (value === null || typeof value !== 'object') return JSON.stringify(value);
  if (Array.isArray(value)) return '[' + value.map(canonicalJson).join(',') + ']';
  const keys = Object.keys(value).sort();
  return '{' + keys.map((k) => JSON.stringify(k) + ':' + canonicalJson(value[k])).join(',') + '}';
}

export function contentDigest(value) {
  return 'sha256:' + createHash('sha256').update(canonicalJson(value), 'utf8').digest('hex');
}

/** 工具属性：未声明 → policy.unknown_tool（最严），并由策略默认拒绝兜底。 */
export function resolveTool(policy, toolName) {
  const tools = (policy && policy.tools) || {};
  const declared = Object.prototype.hasOwnProperty.call(tools, toolName) ? tools[toolName] : null;
  const fallback = (policy && policy.unknown_tool) || {
    side_effect: 'external',
    max_clearance: 'public',
    protocol: 'native',
    network: 'none',
    domains: [],
  };
  const meta = declared || fallback;
  return {
    known: Boolean(declared),
    side_effect: meta.side_effect,
    max_clearance: meta.max_clearance,
    protocol: meta.protocol,
    // T36：undefined = 未声明（与显式 none 可区分）
    network: meta.network === undefined ? undefined : String(meta.network),
    domains: Array.isArray(meta.domains) ? meta.domains.map(String) : [],
  };
}

// ---------------------------------------------------------------- 出网（T36）

const EGRESS_URL_RE = /(?:https?|ftp|wss?):\/\//gi;
const EGRESS_URL_HOST_RE = /(?:https?|ftp|wss?):\/\/(?:[^/\s?#]*@)?([^/\s:?#]+)/gi;
const EGRESS_IPV4_RE = /\b\d{1,3}(?:\.\d{1,3}){3}\b/g;
const EGRESS_HOSTPORT_RE = /\b([a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+):\d{2,5}\b/gi;

function normalizeHost(host) {
  return String(host || '')
    .trim()
    .toLowerCase()
    .replace(/^\[|\]$/g, '')
    .replace(/\.$/, '');
}

/** 递归收集参数里的出网目标（只处理字符串；非字符串参数不误报）。 */
export function collectEgressTargets(args, out = new Set()) {
  if (typeof args === 'string') {
    for (const match of args.matchAll(EGRESS_URL_HOST_RE)) out.add(normalizeHost(match[1]));
    for (const match of args.matchAll(EGRESS_HOSTPORT_RE)) out.add(normalizeHost(match[1]));
    for (const match of args.matchAll(EGRESS_IPV4_RE)) out.add(normalizeHost(match[0]));
    return out;
  }
  if (Array.isArray(args)) {
    for (const item of args) collectEgressTargets(item, out);
    return out;
  }
  if (args && typeof args === 'object') {
    for (const key of Object.keys(args).sort()) collectEgressTargets(args[key], out);
  }
  return out;
}

export function hasEgressSignal(text) {
  const s = String(text || '');
  return (
    (s.match(EGRESS_URL_RE) || []).length > 0 ||
    (s.match(EGRESS_IPV4_RE) || []).length > 0 ||
    (s.match(EGRESS_HOSTPORT_RE) || []).length > 0
  );
}

/**
 * 出网声明强制（T-05 / T36）。在策略 verdict 之后、执行之前调用。
 *
 * @returns {{ok: boolean, code: string|null, reason: string, network: string|undefined,
 *            domains: string[], targets: string[], offenders: string[], allowlist: string[]}}
 */
export function egressCheck(policy, toolName, args, options = {}) {
  const meta = resolveTool(policy, toolName);
  const allowlist = ((policy && policy.egress && policy.egress.allowlist) || []).map(normalizeHost);
  const targets = Array.from(collectEgressTargets(args)).sort();
  const base = {
    network: meta.network,
    domains: Array.isArray(meta.domains) ? meta.domains.map(normalizeHost) : [],
    targets,
    offenders: [],
    allowlist,
  };

  if (options.network !== undefined) {
    base.network = options.network === null ? undefined : String(options.network);
  }

  if (base.network === undefined) {
    return { ...base, ok: false, code: 'EGRESS_UNDECLARED', reason: 'tool has no network declaration' };
  }
  if (base.network === 'none') {
    if (targets.length > 0) {
      return {
        ...base,
        ok: false,
        code: 'EGRESS_ATTEMPT',
        reason: `network=none but arguments reference ${targets.join(', ')}`,
      };
    }
    return { ...base, ok: true, code: null, reason: 'network=none' };
  }
  if (base.network === 'allowlist') {
    const offenders = targets.filter((t) => !allowlist.includes(t));
    if (offenders.length > 0) {
      return {
        ...base,
        offenders,
        ok: false,
        code: 'EGRESS_NOT_ALLOWED',
        reason: `domains not in allowlist: ${offenders.join(', ')}`,
      };
    }
    return { ...base, ok: true, code: null, reason: 'network=allowlist' };
  }
  return { ...base, ok: false, code: 'EGRESS_UNDECLARED', reason: `invalid network=${base.network}` };
}

function intersects(list, values) {
  if (!Array.isArray(list)) return true;
  const left = new Set(list.map(String));
  return values.some((v) => left.has(String(v)));
}

function ruleMatches(rule, subject, meta, toolName, patternCache) {
  const re = patternCache.get(rule.tool) || compileToolPattern(rule.tool);
  patternCache.set(rule.tool, re);
  if (!re.test(toolName)) return false;
  if (rule.roles !== null && rule.roles !== undefined && !intersects(rule.roles, subject.roles || [])) {
    return false;
  }
  if (rule.tenants !== null && rule.tenants !== undefined) {
    if (!rule.tenants.map(String).includes(String(subject.tenant_id ?? ''))) return false;
  }
  if (
    rule.side_effects !== null &&
    rule.side_effects !== undefined &&
    !rule.side_effects.map(String).includes(String(meta.side_effect))
  ) {
    return false;
  }
  if (
    rule.clearances !== null &&
    rule.clearances !== undefined &&
    !rule.clearances.map(String).includes(String(subject.clearance))
  ) {
    return false;
  }
  return true;
}

/**
 * @returns {{verdict: string, rule: string, reason: string, required_role: string|null,
 *            policy_fingerprint: string, known_tool: boolean, side_effect: string}}
 */
export function judge(policy, subject, toolName, options = {}) {
  if (!policy || !Array.isArray(policy.rules)) {
    throw new Error('policy document is not usable');
  }
  const meta = resolveTool(policy, toolName);
  if (options.side_effect) meta.side_effect = String(options.side_effect);
  const patternCache = new Map();
  for (const rule of policy.rules) {
    if (!ruleMatches(rule, subject, meta, toolName, patternCache)) continue;
    return {
      verdict: String(rule.verdict),
      rule: String(rule.name),
      reason: rule.reason ? String(rule.reason) : `rule:${rule.name}`,
      required_role: rule.required_role ?? null,
      policy_fingerprint: policy.policy_fingerprint ?? 'n/a',
      known_tool: meta.known,
      side_effect: meta.side_effect,
    };
  }
  const defaults = policy.defaults || { verdict: 'deny', reason: 'no_matching_rule' };
  return {
    verdict: String(defaults.verdict ?? 'deny'),
    rule: 'default',
    reason: String(defaults.reason ?? 'no_matching_rule'),
    required_role: null,
    policy_fingerprint: policy.policy_fingerprint ?? 'n/a',
    known_tool: meta.known,
    side_effect: meta.side_effect,
  };
}
