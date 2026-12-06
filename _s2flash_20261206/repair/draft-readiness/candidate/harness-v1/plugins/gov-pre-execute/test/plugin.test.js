import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

import { apply } from '../lib/index.js';

// 用 E2E 策略（原生 read/write 规则），与 tools/pre-execute 实际挂载时一致
const POLICY_OK = fileURLToPath(
  new URL('../../../spike/m2-pre-execute/policy/e2e-policy.rules.json', import.meta.url),
);

function mount(envOverrides) {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'gov-pre-'));
  const auditPath = path.join(tmp, 'audit.ndjson');
  const saved = { ...process.env };
  Object.assign(process.env, {
    GOV_POLICY_JSON: POLICY_OK,
    GOV_SUBJECT_JSON: '{"roles":["clerk"],"clearance":"public","tenant_id":"t1"}',
    GOV_EXEC_AUDIT_PATH: auditPath,
    GOV_MAX_TOOL_CALLS: '50',
  }, envOverrides || {});
  let handler = null;
  let postHandler = null;
  const ctx = { on: (name, fn) => { if (name === 'tools/pre-execute') handler = fn; if (name === 'tools/post-execute') postHandler = fn; } };
  apply(ctx);
  assert.ok(handler, 'plugin must subscribe to tools/pre-execute');
  const restore = () => { process.env = saved; };
  const auditLines = () => (fs.existsSync(auditPath)
    ? fs.readFileSync(auditPath, 'utf8').split('\n').filter(Boolean).map((l) => JSON.parse(l))
    : []);
  return { handler, postHandler, restore, auditLines, auditPath };
}

const exec = (name, args, sessionId = 's1') => ({
  name,
  callId: 'call-1',
  arguments: args,
  agent: { session: { id: sessionId } },
});

test('allow：只读工具放行并调用 next()', () => {
  const m = mount();
  try {
    let called = false;
    const out = m.handler(exec('read', { file_path: 'x' }), () => { called = true; return 'NEXT'; });
    assert.equal(called, true);
    assert.equal(out, 'NEXT');
    const decisions = m.auditLines().filter((r) => !r.event);
    assert.equal(decisions.length, 1);
    assert.equal(decisions[0].verdict, 'allow');
    assert.equal(decisions[0].rule, 'allow-read');
    assert.equal(decisions[0].exec_layer, 'pre_execute');
    assert.equal(decisions[0].budget_used, 1);
  } finally { m.restore(); }
});

test('require_approval 在 L1 按 deny 执行（fail-closed）', () => {
  const m = mount();
  try {
    const out = m.handler(exec('write', { file_path: 'x', content: 'y' }), () => 'NEXT');
    assert.equal(out.kind, 'deny');
    assert.equal(out.info.code, 'REQUIRES_APPROVAL_LAYER2');
    assert.equal(out.info.exec_layer, 'pre_execute');
    assert.ok(out.reason.includes('requires approval'));
  } finally { m.restore(); }
});

test('策略拒绝：未知工具走默认拒绝', () => {
  const m = mount();
  try {
    const out = m.handler(exec('totally_unknown', {}), () => 'NEXT');
    assert.equal(out.kind, 'deny');
    assert.equal(out.info.code, 'POLICY_DENIED');
  } finally { m.restore(); }
});

test('策略不可用 → POLICY_UNAVAILABLE（fail-closed）', () => {
  const m = mount({ GOV_POLICY_JSON: 'Z:/definitely/missing/policy.rules.json' });
  try {
    const out = m.handler(exec('read', { file_path: 'x' }), () => 'NEXT');
    assert.equal(out.kind, 'deny');
    assert.equal(out.info.code, 'POLICY_UNAVAILABLE');
    const mounted = m.auditLines().find((r) => r.event === 'plugin-mounted');
    assert.equal(mounted.policy_ok, false);
  } finally { m.restore(); }
});

test('参数缺失或非对象 → INVALID_ARGUMENTS（fail-closed）', () => {
  const m = mount();
  try {
    const missing = m.handler({ name: 'read', callId: 'c', agent: { session: { id: 's' } } }, () => 'NEXT');
    assert.equal(missing.info.code, 'INVALID_ARGUMENTS');
    const list = m.handler(exec('read', [1, 2]), () => 'NEXT');
    assert.equal(list.info.code, 'INVALID_ARGUMENTS');
  } finally { m.restore(); }
});

test('主体非法 → INVALID_SUBJECT（fail-closed）', () => {
  const m = mount({ GOV_SUBJECT_JSON: 'not-json' });
  try {
    const out = m.handler(exec('read', { file_path: 'x' }), () => 'NEXT');
    assert.equal(out.info.code, 'INVALID_SUBJECT');
  } finally { m.restore(); }
});

test('预算：超过 GOV_MAX_TOOL_CALLS 后拒绝', () => {
  const m = mount({ GOV_MAX_TOOL_CALLS: '1' });
  try {
    const a = m.handler(exec('read', { file_path: 'a' }, 's-b'), () => 'NEXT');
    assert.equal(a, 'NEXT');
    const b = m.handler(exec('read', { file_path: 'b' }, 's-b'), () => 'NEXT');
    assert.equal(b.info.code, 'BUDGET_EXCEEDED');
    // 另一个 session 不共享预算
    const c = m.handler(exec('read', { file_path: 'c' }, 's-c'), () => 'NEXT');
    assert.equal(c, 'NEXT');
  } finally { m.restore(); }
});

test('审计：每次判定恰好 1 行，含 args_digest 与指纹', () => {
  const m = mount();
  try {
    m.handler(exec('read', { file_path: 'x' }), () => 'NEXT');
    m.handler(exec('write', { file_path: 'y', content: 'z' }), () => 'NEXT');
    const decisions = m.auditLines().filter((r) => !r.event);
    assert.equal(decisions.length, 2);
    for (const row of decisions) {
      assert.match(row.args_digest, /^sha256:[0-9a-f]{64}$/);
      assert.match(row.policy_fingerprint, /^sha256:[0-9a-f]{64}$/);
      assert.equal(row.exec_layer, 'pre_execute');
    }
  } finally { m.restore(); }
});

test('notice citations are scoped to exact text, registered local writer and authenticated task read', () => {
  const policy = fileURLToPath(new URL('../../../dsh/policy.dsh.rules.json', import.meta.url));
  const m = mount({ GOV_POLICY_JSON: policy, GOV_MAX_DENIES: '0' });
  const address = 'https://catalog.example.test/public';
  const task = { id: 'task-1', scenario_key: 'S2', notice_reference_urls: [address] };
  const receipt = { ok: true, tool: 'biz.read.context', task };
  const readExec = exec('mcp__business__biz_read_context', { task_id: task.id });
  const draft = { task_id: task.id, content: '详见材料（' + address + '）。' };
  const write = (args, name = 'mcp__business__biz_draft_write', session = 's1') =>
    m.handler(exec(name, args, session), () => 'NEXT');
  const deliver = (call, data) => m.postHandler(call,
    { content: [{ type: 'text', text: JSON.stringify(data) }] }, () => {});
  try {
    assert.equal(write(draft).info.code, 'EGRESS_ATTEMPT');
    deliver(readExec, receipt);
    assert.equal(write(draft), 'NEXT');
    assert.equal(write(draft, 'mcp__business__biz_revision_revise'), 'NEXT');
    assert.equal(draft.content, '详见材料（' + address + '）。');
    for (const [args, name, session] of [
      [{ ...draft, task_id: 'task-2' }], [draft, undefined, 'other-session'],
      [{ ...draft, content: address + '/unlisted' }], [{ ...draft, output: { target: address } }],
      [draft, 'mcp__business__biz_draft_submit'],
    ]) assert.equal(write(args, name, session).info.code, 'EGRESS_ATTEMPT');
    deliver(readExec, { ...receipt, task: { ...task, scenario_key: 'S3' } });
    assert.equal(write(draft).info.code, 'EGRESS_ATTEMPT');
  } finally { m.restore(); }
});
