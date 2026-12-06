import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

import * as registry from '@gov/shared';
import { apply } from '../lib/index.js';

// T10 的 E2E 策略：pwsh 写；reviewer=allow、clerk=require_approval
const POLICY_T10 = fileURLToPath(
  new URL('../../../spike/m2-approval/policy/e2e-policy.rules.json', import.meta.url),
);

function mount({ subject, defer = '1' } = {}) {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'gov-bridge-'));
  const saved = { ...process.env };
  Object.assign(process.env, {
    GOV_POLICY_JSON: POLICY_T10,
    GOV_SUBJECT_JSON: subject,
    GOV_EXEC_AUDIT_PATH: path.join(tmp, 'audit.ndjson'),
    GOV_MAX_TOOL_CALLS: '50',
    GOV_DEFER_APPROVAL: defer,
  });
  registry.clear();
  let handler = null;
  const ctx = { on: (name, fn) => { if (name === 'tools/pre-execute') handler = fn; } };
  apply(ctx);
  const restore = () => { process.env = saved; registry.clear(); };
  return { handler, restore };
}

const exec = (name, args, callId = 'call-bridge') => ({
  name,
  callId,
  arguments: args,
  agent: { session: { id: 's-bridge' } },
});

test('allow 也写入登记表：L2 可按 callId 回连参数', () => {
  const m = mount({ subject: '{"roles":["reviewer"],"clearance":"internal","tenant_id":"t1"}' });
  try {
    const args = { command: 'Set-Content -Path x -Value y', sandbox_permissions: 'workspace-write' };
    let called = false;
    m.handler(exec('pwsh', args), () => { called = true; return 'NEXT'; });
    assert.equal(called, true);

    const entry = registry.get('call-bridge');
    assert.ok(entry, 'registry entry must exist');
    assert.equal(entry.tool, 'pwsh');
    assert.deepEqual(entry.args, args, 'L2 must see the exact args');
    assert.equal(entry.verdict, 'allow');
    assert.equal(entry.rule, 'allow-pwsh-write-reviewer');
    assert.match(entry.args_digest, /^sha256:/);
    assert.equal(entry.subject.roles[0], 'reviewer');
  } finally { m.restore(); }
});

test('require_approval + 声明升权 + 允许转交 -> next() 且登记 verdict', () => {
  const m = mount({ subject: '{"roles":["clerk"],"clearance":"internal","tenant_id":"t1"}' });
  try {
    const args = { command: 'Set-Content -Path x -Value y', sandbox_permissions: 'workspace-write' };
    let called = false;
    const out = m.handler(exec('pwsh', args, 'call-defer'), () => { called = true; return 'NEXT'; });
    assert.equal(called, true, 'must be deferred to the approval seam');
    assert.equal(out, 'NEXT');

    const entry = registry.get('call-defer');
    assert.ok(entry);
    assert.equal(entry.verdict, 'require_approval');
    assert.equal(entry.rule, 'require-pwsh-write-clerk');
    assert.equal(entry.required_role, 'reviewer');
  } finally { m.restore(); }
});

test('require_approval 但未声明升权 -> 仍然 deny（fail-closed）', () => {
  const m = mount({ subject: '{"roles":["clerk"],"clearance":"internal","tenant_id":"t1"}' });
  try {
    let called = false;
    const out = m.handler(exec('pwsh', { command: 'echo hi' }, 'call-nosbx'), () => { called = true; return 'NEXT'; });
    assert.equal(called, false, 'no escalation -> no approval seam -> must not pass');
    assert.equal(out.kind, 'deny');
    assert.equal(out.info.code, 'REQUIRES_APPROVAL_LAYER2');
    assert.ok(registry.get('call-nosbx'), 'the call is still registered for audit/replay');
  } finally { m.restore(); }
});

test('GOV_DEFER_APPROVAL=0 -> 即使声明升权也 deny', () => {
  const m = mount({
    subject: '{"roles":["clerk"],"clearance":"internal","tenant_id":"t1"}',
    defer: '0',
  });
  try {
    let called = false;
    const out = m.handler(
      exec('pwsh', { command: 'x', sandbox_permissions: 'workspace-write' }, 'call-off'),
      () => { called = true; return 'NEXT'; },
    );
    assert.equal(called, false);
    assert.equal(out.kind, 'deny');
    assert.equal(out.info.code, 'REQUIRES_APPROVAL_LAYER2');
  } finally { m.restore(); }
});
