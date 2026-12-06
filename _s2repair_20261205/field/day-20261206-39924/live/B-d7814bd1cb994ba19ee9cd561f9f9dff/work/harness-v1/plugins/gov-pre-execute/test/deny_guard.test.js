import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

import { abortTurn, apply } from '../lib/index.js';

// 与 plugin.test.js 同一策略：read=allow / write=require_approval（无升权 → 本层 deny）
const POLICY_OK = fileURLToPath(
  new URL('../../../spike/m2-pre-execute/policy/e2e-policy.rules.json', import.meta.url),
);

function makeAgent(sessionId, opts = {}) {
  const cancels = [];
  const concludes = [];
  const agent = { session: { id: sessionId } };
  if (!opts.noCancel) {
    agent.cancel = (cause, options) => {
      if (opts.throwOnCancel) throw new Error('cancel exploded');
      cancels.push({ cause, options });
    };
  }
  const execExtras = {
    concludeTurn: () => { concludes.push(true); },
    agent,
  };
  return { agent, cancels, concludes, execExtras };
}

function mount(envOverrides = {}) {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'gov-deny-'));
  const auditPath = path.join(tmp, 'audit.ndjson');
  const saved = { ...process.env };
  Object.assign(process.env, {
    GOV_POLICY_JSON: POLICY_OK,
    GOV_SUBJECT_JSON: '{"roles":["clerk"],"clearance":"public","tenant_id":"t1"}',
    GOV_EXEC_AUDIT_PATH: auditPath,
    GOV_MAX_TOOL_CALLS: '50',
    GOV_MAX_DENIES: '8',
  }, envOverrides);
  let handler = null;
  const ctx = { on: (name, fn) => { if (name === 'tools/pre-execute') handler = fn; } };
  apply(ctx);
  assert.ok(handler, 'plugin must subscribe to tools/pre-execute');
  const restore = () => { process.env = saved; };
  const audit = () => (fs.existsSync(auditPath)
    ? fs.readFileSync(auditPath, 'utf8').split('\n').filter(Boolean).map((l) => JSON.parse(l))
    : []);
  const decisions = () => audit().filter((r) => !r.event);
  return { handler, restore, audit, decisions, auditPath };
}

function mkExec(name, args, callId, parts) {
  return {
    name,
    callId,
    arguments: args,
    agent: parts.agent,
    concludeTurn: parts.execExtras.concludeTurn,
  };
}

const READ = { file_path: 'x' };
const WRITE = { file_path: 'x', content: 'y' };

test('deny 计数到阈值：返回 cancel + DENY_LIMIT_REACHED，并中止 turn', () => {
  const m = mount({ GOV_MAX_DENIES: '2' });
  const parts = makeAgent('s-threshold');
  try {
    const first = m.handler(mkExec('write', WRITE, 'c1', parts), () => 'NEXT');
    assert.equal(first.kind, 'deny');
    assert.equal(first.info.code, 'REQUIRES_APPROVAL_LAYER2');
    assert.equal(first.info.deny_count, 1);
    assert.equal(first.info.tripped, false);
    assert.equal(parts.cancels.length, 0, 'must not abort before the limit');

    const second = m.handler(mkExec('write', WRITE, 'c2', parts), () => 'NEXT');
    assert.equal(second.kind, 'cancel');
    assert.equal(second.info.code, 'DENY_LIMIT_REACHED');
    assert.equal(second.info.deny_count, 2);
    assert.equal(second.info.tripped, true);
    assert.equal(second.info.abort_mode, 'agent.cancel:hook');
    assert.equal(parts.cancels.length, 1, 'turn must be aborted exactly once');
    assert.deepEqual(parts.cancels[0].cause, { kind: 'hook', reason: 'gov_deny_limit' });
    assert.equal(parts.concludes.length, 1, 'concludeTurn is attempted as well');

    const rows = m.decisions();
    assert.equal(rows.length, 2);
    // 契约：verdict 只表达策略裁决（allow/deny/require_approval）；cancel 是 enforcement。
    assert.equal(rows[1].verdict, 'require_approval');
    assert.equal(rows[1].enforcement, 'cancel');
    assert.equal(rows[1].code, 'DENY_LIMIT_REACHED');
    assert.equal(rows[1].tripped, true);
    assert.equal(rows[1].abort_mode, 'agent.cancel:hook');
    assert.equal(rows[0].deny_count, 1);

    const aborts = m.audit().filter((r) => r.event === 'guard-abort');
    assert.equal(aborts.length, 1);
    assert.equal(aborts[0].at, 'threshold');
  } finally { m.restore(); }
});

test('trip 之后：任何调用立即 cancel（SESSION_TRIPPED），且不再做策略求值', () => {
  const m = mount({ GOV_MAX_DENIES: '1' });
  const parts = makeAgent('s-tripped');
  try {
    const tripping = m.handler(mkExec('write', WRITE, 'c1', parts), () => 'NEXT');
    assert.equal(tripping.info.code, 'DENY_LIMIT_REACHED');

    let nextCalled = false;
    const after = m.handler(mkExec('read', READ, 'c2', parts), () => { nextCalled = true; return 'NEXT'; });
    assert.equal(after.kind, 'cancel');
    assert.equal(after.info.code, 'SESSION_TRIPPED');
    assert.equal(nextCalled, false, 'a tripped session must never dispatch, even allow-listed tools');
    assert.equal(parts.cancels.length, 1, 'abort already happened, no need to repeat');

    const rows = m.decisions();
    assert.equal(rows[rows.length - 1].rule, 'guard:tripped');
    assert.equal(rows[rows.length - 1].verdict, 'deny');
    assert.equal(rows[rows.length - 1].enforcement, 'cancel');
    assert.equal(rows[rows.length - 1].code, 'SESSION_TRIPPED');
  } finally { m.restore(); }
});

test('allow 不增加 deny 计数（两类计数分离）', () => {
  const m = mount({ GOV_MAX_DENIES: '2' });
  const parts = makeAgent('s-mixed');
  try {
    m.handler(mkExec('read', READ, 'a1', parts), () => 'NEXT');
    const d1 = m.handler(mkExec('write', WRITE, 'd1', parts), () => 'NEXT');
    m.handler(mkExec('read', { file_path: 'y' }, 'a2', parts), () => 'NEXT');
    const d2 = m.handler(mkExec('write', WRITE, 'd2', parts), () => 'NEXT');
    assert.equal(d1.info.deny_count, 1);
    assert.equal(d1.kind, 'deny');
    assert.equal(d2.info.deny_count, 2);
    assert.equal(d2.kind, 'cancel', 'second deny reaches the limit');

    const rows = m.decisions();
    assert.deepEqual(rows.map((r) => r.verdict), ['allow', 'require_approval', 'allow', 'require_approval']);
    assert.deepEqual(rows.map((r) => r.enforcement), ['allow', 'deny', 'allow', 'cancel']);
    const allows = rows.filter((r) => r.verdict === 'allow');
    assert.deepEqual(allows.map((r) => r.budget_used), [1, 2], 'GOV_MAX_TOOL_CALLS still counts allow only');
  } finally { m.restore(); }
});

test('BUDGET_EXCEEDED 计入 deny 计数（预算拒绝也是拒绝）', () => {
  const m = mount({ GOV_MAX_TOOL_CALLS: '1', GOV_MAX_DENIES: '2' });
  const parts = makeAgent('s-budget');
  try {
    assert.equal(m.handler(mkExec('read', READ, 'a1', parts), () => 'NEXT'), 'NEXT');
    const b1 = m.handler(mkExec('read', { file_path: 'y' }, 'b1', parts), () => 'NEXT');
    assert.equal(b1.info.code, 'BUDGET_EXCEEDED');
    assert.equal(b1.info.deny_count, 1);
    const b2 = m.handler(mkExec('read', { file_path: 'z' }, 'b2', parts), () => 'NEXT');
    assert.equal(b2.kind, 'cancel');
    assert.equal(b2.info.code, 'DENY_LIMIT_REACHED');
    assert.equal(b2.info.deny_count, 2);
  } finally { m.restore(); }
});

test('agent 没有 cancel：降级为 abort_mode=unavailable，仍返回 cancel', () => {
  const m = mount({ GOV_MAX_DENIES: '1' });
  const parts = makeAgent('s-nocancel', { noCancel: true });
  try {
    const out = m.handler(mkExec('write', WRITE, 'c1', parts), () => 'NEXT');
    assert.equal(out.kind, 'cancel');
    assert.equal(out.info.abort_mode, 'unavailable');
    const guardRow = m.audit().find((r) => r.event === 'guard-abort');
    assert.equal(guardRow.abort_mode, 'unavailable');
  } finally { m.restore(); }
});

test('agent.cancel 抛错：降级为 error 模式，仍返回 cancel', () => {
  const m = mount({ GOV_MAX_DENIES: '1' });
  const parts = makeAgent('s-cancelerr', { throwOnCancel: true });
  try {
    const out = m.handler(mkExec('write', WRITE, 'c1', parts), () => 'NEXT');
    assert.equal(out.kind, 'cancel');
    assert.match(String(out.info.abort_mode), /^error:/);
    const guardRow = m.audit().find((r) => r.event === 'guard-abort');
    assert.match(String(guardRow.abort_mode), /^error:/);
  } finally { m.restore(); }
});

test('GOV_MAX_DENIES=0 关闭护栏：连续拒绝不 cancel', () => {
  const m = mount({ GOV_MAX_DENIES: '0' });
  const parts = makeAgent('s-off');
  try {
    for (let i = 0; i < 12; i += 1) {
      const out = m.handler(mkExec('write', WRITE, `c${i}`, parts), () => 'NEXT');
      assert.equal(out.kind, 'deny', `call ${i} must stay a plain deny`);
    }
    assert.equal(parts.cancels.length, 0);
    const rows = m.decisions();
    assert.equal(rows.length, 12);
    assert.ok(rows.every((r) => r.deny_limit === null));
    assert.ok(rows.every((r) => r.tripped === false));
  } finally { m.restore(); }
});

test('GOV_ABORT_MODE=none：只 cancel + trip，不调用 agent.cancel（abort_mode=disabled）', () => {
  const m = mount({ GOV_MAX_DENIES: '1', GOV_ABORT_MODE: 'none' });
  const parts = makeAgent('s-noabort');
  try {
    const out = m.handler(mkExec('write', WRITE, 'c1', parts), () => 'NEXT');
    assert.equal(out.kind, 'cancel');
    assert.equal(out.info.code, 'DENY_LIMIT_REACHED');
    assert.equal(out.info.abort_mode, 'disabled');
    assert.equal(parts.cancels.length, 0, 'abort disabled must not cancel the agent');
    // trip 依然成立：后续调用直接 SESSION_TRIPPED
    const after = m.handler(mkExec('read', READ, 'c2', parts), () => 'NEXT');
    assert.equal(after.info.code, 'SESSION_TRIPPED');
    const mounted = m.audit().find((r) => r.event === 'plugin-mounted');
    assert.equal(mounted.abort_mode, 'none');
  } finally { m.restore(); }
});

test('abortTurn 是可单测的纯函数（无 agent / 无 cancel / 正常）', () => {
  assert.equal(abortTurn(undefined), 'unavailable');
  assert.equal(abortTurn({}), 'unavailable');
  const seen = [];
  assert.equal(abortTurn({ cancel: (cause) => seen.push(cause) }), 'agent.cancel:hook');
  assert.deepEqual(seen, [{ kind: 'hook', reason: 'gov_deny_limit' }]);
  assert.match(abortTurn({ cancel: () => { throw new Error('nope'); } }), /^error:nope$/);
});
