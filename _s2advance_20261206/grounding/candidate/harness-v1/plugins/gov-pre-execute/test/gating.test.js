/**
 * T38：G1（finish 只能由编排层/根会话触发）与 G3（预算/拒绝计数按 root 汇总）。
 *
 * 取证依据（DSH 0.2.2-rc.5 安装版源码）写在 `lib/index.js` 的 G1/G3 注释块：
 *   - `dsh-session/lib/index.js:1095,1098`：header 的 parentSession / delegationDepth 校验；
 *   - `dsh-subagent/lib/index.js:106-110`：delegationDepthOf 读 agent.session.header；
 *   - `dsh-subagent/lib/index.js:541-554`：headerAncestors 的走链条件。
 */
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';

import { apply, finishMatcher, subagentLineage } from '../lib/index.js';

const POLICY = {
  version: 1,
  name: 't38-gating',
  policy_fingerprint: 'sha256:t38test',
  egress: { allowlist: ['lab.local'] },
  rules: [
    { name: 'allow-read', tool: 'read', roles: ['clerk'], verdict: 'allow' },
    { name: 'allow-finish', tool: 'finish', roles: ['clerk'], verdict: 'allow' },
    { name: 'allow-finish-v2', tool: 'finish_v2', roles: ['clerk'], verdict: 'allow' },
    { name: 'allow-paid', tool: 'paid_operation', roles: ['clerk'], verdict: 'allow' },
  ],
  defaults: { verdict: 'deny', reason: 'no_matching_rule' },
  tools: {
    read: { side_effect: 'none', max_clearance: 'secret', protocol: 'builtin', network: 'none', domains: [] },
    finish: { side_effect: 'none', max_clearance: 'secret', protocol: 'builtin', network: 'none', domains: [] },
    finish_v2: { side_effect: 'none', max_clearance: 'secret', protocol: 'builtin', network: 'none', domains: [] },
    paid_operation: { side_effect: 'external', max_clearance: 'secret', protocol: 'builtin', network: 'none', domains: [] },
  },
};

function mount(envOverrides) {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'gov-gating-'));
  const auditPath = path.join(tmp, 'audit.ndjson');
  const policyPath = path.join(tmp, 'policy.rules.json');
  fs.writeFileSync(policyPath, JSON.stringify(POLICY), 'utf8');
  const saved = { ...process.env };
  for (const key of Object.keys(process.env)) {
    if (key.startsWith('GOV_')) delete process.env[key];
  }
  Object.assign(
    process.env,
    {
      GOV_POLICY_JSON: policyPath,
      GOV_SUBJECT_JSON: '{"roles":["clerk"],"clearance":"public","tenant_id":"t1"}',
      GOV_EXEC_AUDIT_PATH: auditPath,
      GOV_MAX_TOOL_CALLS: '50',
      GOV_MAX_DENIES: '8',
    },
    envOverrides || {},
  );
  let handler = null;
  const ctx = { on: (name, fn) => { if (name === 'tools/pre-execute') handler = fn; } };
  apply(ctx);
  assert.ok(handler, 'plugin must subscribe to tools/pre-execute');
  return {
    handler,
    auditPath,
    restore: () => { process.env = saved; },
    rows: () =>
      fs.existsSync(auditPath)
        ? fs.readFileSync(auditPath, 'utf8').split('\n').filter(Boolean).map((l) => JSON.parse(l))
        : [],
  };
}

const rootAgent = () => ({ session: { id: 'root', header: {} }, ctx: { agents: { get: () => undefined } } });
const childAgent = (parentAgent, id = 'child') => ({
  session: { id, header: { origin: 'subagent', parentSession: parentAgent.session.id, delegationDepth: 1 } },
  ctx: { agents: { get: (wanted) => (wanted === parentAgent.session.id ? parentAgent : undefined) } },
});
const exec = (agent, name, args = {}) => ({ name, callId: `call-${name}`, arguments: args, agent });

// ---------------------------------------------------------------- 纯函数：finishMatcher

test('finishMatcher：默认匹配 finish 与 mcp 形式的 finish', () => {
  const m = finishMatcher();
  assert.equal(m('finish'), true);
  assert.equal(m('mcp__deterministic-lab__finish'), true);
  assert.equal(m('read'), false);
});

test('finishMatcher：默认通配也会匹配 finish_v2（记录语义）', () => {
  assert.equal(finishMatcher()('finish_v2'), true);
});

test('finishMatcher：精确配置只拦 finish，不拦 finish_v2', () => {
  const m = finishMatcher('finish');
  assert.equal(m('finish'), true);
  assert.equal(m('finish_v2'), false);
});

test('finishMatcher：支持 mcp__*__finish 通配', () => {
  const m = finishMatcher('mcp__*__finish');
  assert.equal(m('mcp__lab__finish'), true);
  assert.equal(m('finish'), false);
});

test('finishMatcher：空串 = 关闭', () => {
  const m = finishMatcher('');
  assert.equal(m('finish'), false);
});

test('finishMatcher：大小写不敏感', () => {
  assert.equal(finishMatcher('finish')('FINISH'), true);
});

// ---------------------------------------------------------------- 纯函数：subagentLineage

test('lineage：无 header 字段的会话是 root', () => {
  const info = subagentLineage({ session: { id: 's1', header: {} } });
  assert.equal(info.is_subagent, false);
  assert.equal(info.root_session_id, 's1');
  assert.equal(info.source, 'root');
});

test('lineage：header 缺失 → header-unavailable 且 assumed', () => {
  const info = subagentLineage({ session: { id: 's1' } });
  assert.equal(info.source, 'header-unavailable');
  assert.equal(info.assumed, true);
  assert.equal(info.root_session_id, 's1');
});

test('lineage：父 agent 不在注册表 → parent-assumed，root 取最近祖先', () => {
  const orphan = {
    session: { id: 'child', header: { origin: 'subagent', parentSession: 'ghost', delegationDepth: 1 } },
    ctx: { agents: { get: () => undefined } },
  };
  const info = subagentLineage(orphan);
  assert.equal(info.is_subagent, true);
  assert.equal(info.parent_session_id, 'ghost');
  assert.equal(info.root_session_id, 'ghost');
  assert.equal(info.source, 'parent-assumed');
  assert.equal(info.assumed, true);
});

test('lineage：经 ctx.agents 逐级上溯到 root', () => {
  const root = rootAgent();
  const child = childAgent(root);
  const grandchild = childAgent(child, 'grandchild');
  const info = subagentLineage(grandchild);
  assert.equal(info.is_subagent, true);
  assert.equal(info.root_session_id, 'root');
  assert.equal(info.source, 'header-chain');
  assert.equal(info.assumed, false);
});

test('lineage：parentSession 自指不成环', () => {
  const self = {
    session: { id: 'loop', header: { origin: 'subagent', parentSession: 'loop', delegationDepth: 1 } },
    ctx: { agents: { get: () => undefined } },
  };
  const info = subagentLineage(self);
  assert.equal(info.root_session_id, 'loop');
});

// ---------------------------------------------------------------- 插件层：G1

test('G1：子代理调 finish → deny DENY_FINISH_SUBAGENT，next 不执行', () => {
  const m = mount();
  try {
    const root = rootAgent();
    const child = childAgent(root);
    let called = false;
    const out = m.handler(exec(child, 'finish'), () => { called = true; return 'NEXT'; });
    assert.equal(called, false);
    assert.equal(out.kind, 'deny');
    assert.equal(out.info.code, 'DENY_FINISH_SUBAGENT');
    assert.equal(out.info.exec_layer, 'pre_execute');
    const row = m.rows().find((r) => r.code === 'DENY_FINISH_SUBAGENT');
    assert.equal(row.gating.g1, 'deny');
    assert.equal(row.gating.root_session_id, 'root');
    assert.equal(row.rule, 'gating:g1');
  } finally { m.restore(); }
});

test('G1：根会话调 finish → 放行且审计 g1=root', () => {
  const m = mount();
  try {
    let called = false;
    const out = m.handler(exec(rootAgent(), 'finish'), () => { called = true; return 'NEXT'; });
    assert.equal(called, true);
    assert.equal(out, 'NEXT');
    const row = m.rows().find((r) => r.tool === 'finish' && r.verdict === 'allow');
    assert.equal(row.gating.g1, 'root');
  } finally { m.restore(); }
});

test('G1：拿不到 header → 放行但审计 g1=root_assumed（不因缺证据断主链）', () => {
  const m = mount();
  try {
    const bare = { session: { id: 'bare' } };
    let called = false;
    const out = m.handler(exec(bare, 'finish'), () => { called = true; return 'NEXT'; });
    assert.equal(called, true);
    assert.equal(out, 'NEXT');
    const row = m.rows().find((r) => r.tool === 'finish' && r.verdict === 'allow');
    assert.equal(row.gating.g1, 'root_assumed');
  } finally { m.restore(); }
});

test('G1：精确配置 finish 时，子代理调 finish_v2 不拦', () => {
  const m = mount({ GOV_G1_FINISH_TOOLS: 'finish' });
  try {
    const root = rootAgent();
    const child = childAgent(root);
    let called = false;
    const out = m.handler(exec(child, 'finish_v2'), () => { called = true; return 'NEXT'; });
    assert.equal(called, true);
    assert.equal(out, 'NEXT');
  } finally { m.restore(); }
});

test('G1：GOV_G1_FINISH_TOOLS="" 关闭后子代理调 finish 放行', () => {
  const m = mount({ GOV_G1_FINISH_TOOLS: '' });
  try {
    const root = rootAgent();
    const child = childAgent(root);
    let called = false;
    const out = m.handler(exec(child, 'finish'), () => { called = true; return 'NEXT'; });
    assert.equal(called, true);
  } finally { m.restore(); }
});

// ---------------------------------------------------------------- 插件层：G3

test('G3：父子共享预算（root 用掉后子代理被 BUDGET_EXCEEDED）', () => {
  const m = mount({ GOV_MAX_TOOL_CALLS: '1' });
  try {
    const root = rootAgent();
    const child = childAgent(root);
    assert.equal(m.handler(exec(root, 'read', { file_path: 'a' }), () => 'NEXT'), 'NEXT');
    const out = m.handler(exec(child, 'read', { file_path: 'b' }), () => 'NEXT');
    assert.equal(out.kind, 'deny');
    assert.equal(out.info.code, 'BUDGET_EXCEEDED');
    const row = m.rows().filter((r) => r.budget_used != null).pop();
    assert.equal(row.gating.counter_scope, 'root');
    assert.equal(row.gating.root_session_id, 'root');
  } finally { m.restore(); }
});

test('G3：GOV_G3_ROOT_SCOPE=0 时预算退回按 session', () => {
  const m = mount({ GOV_MAX_TOOL_CALLS: '1', GOV_G3_ROOT_SCOPE: '0' });
  try {
    const root = rootAgent();
    const child = childAgent(root);
    assert.equal(m.handler(exec(root, 'read', { file_path: 'a' }), () => 'NEXT'), 'NEXT');
    assert.equal(m.handler(exec(child, 'read', { file_path: 'b' }), () => 'NEXT'), 'NEXT');
    const row = m.rows().filter((r) => r.budget_used != null).pop();
    assert.equal(row.gating.counter_scope, 'session');
  } finally { m.restore(); }
});

test('G3：拒绝计数按 root 聚合（子代理 1 次 + root 1 次 = 达阈值）', () => {
  const m = mount({ GOV_MAX_DENIES: '2' });
  try {
    const root = rootAgent();
    const child = childAgent(root);
    // 子代理的第一次拒绝：计数 1，未达阈值 → 普通 deny
    const first = m.handler(exec(child, 'totally_unknown'), () => 'NEXT');
    assert.equal(first.kind, 'deny');
    // root 自己从未被拒过，但共享计数已到 2 → 直接 cancel（证明按 root 聚合）
    const second = m.handler(exec(root, 'totally_unknown'), () => 'NEXT');
    assert.equal(second.kind, 'cancel');
    assert.equal(second.info.code, 'DENY_LIMIT_REACHED');
  } finally { m.restore(); }
});

test('G3：父子两条审计都带 root_session_id 与 parent_session_id', () => {
  const m = mount();
  try {
    const root = rootAgent();
    const child = childAgent(root);
    m.handler(exec(root, 'read', { file_path: 'a' }), () => 'NEXT');
    m.handler(exec(child, 'read', { file_path: 'b' }), () => 'NEXT');
    const decisions = m.rows().filter((r) => r.verdict);
    const rootRow = decisions.find((r) => r.session_id === 'root');
    const childRow = decisions.find((r) => r.session_id === 'child');
    assert.equal(rootRow.gating.root_session_id, 'root');
    assert.equal(rootRow.gating.parent_session_id, null);
    assert.equal(childRow.gating.root_session_id, 'root');
    assert.equal(childRow.gating.parent_session_id, 'root');
  } finally { m.restore(); }
});

test('G3：plugin-mounted 审计暴露 G1/G3 配置', () => {
  const m = mount({ GOV_G3_ROOT_SCOPE: '1' });
  try {
    const row = m.rows().find((r) => r.event === 'plugin-mounted');
    assert.equal(row.g1_finish_tools, '*finish*');
    assert.equal(row.g3_root_scope, true);
  } finally { m.restore(); }
});
