import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { afterEach, beforeEach, test } from 'node:test';

import * as registry from '@gov/shared';
import { apply } from '../lib/index.js';

const POLICY = {
  policy_fingerprint: 'sha256:test',
  tools: {
    'lab.read_doc': { side_effect: 'none', max_clearance: 'public', protocol: 'native' },
    'lab.write_record': { side_effect: 'write', max_clearance: 'internal', protocol: 'native' },
  },
  rules: [
    { name: 'deny-secret', tool: '*', clearances: ['secret'], verdict: 'deny', reason: 'secret' },
    { name: 'allow-read', tool: 'lab.read_doc', side_effects: ['none'], verdict: 'allow', reason: 'read' },
    {
      name: 'approve-write',
      tool: 'lab.write_record',
      side_effects: ['write'],
      verdict: 'require_approval',
      required_role: 'reviewer',
      reason: 'write',
    },
  ],
  defaults: { verdict: 'deny', reason: 'no_matching_rule' },
};

const ENV_KEYS = [
  'GOV_APPROVAL_POLICY_JSON',
  'GOV_APPROVAL_AUDIT_PATH',
  'GOV_APPROVAL_TIMEOUT_MS',
  'GOV_APPROVAL_TEST_DELAY_MS',
];

let saved = {};
let workdir = '';

function makeCtx() {
  const handlers = new Map();
  return {
    ctx: {
      on(event, fn) {
        handlers.set(event, fn);
      },
    },
    handler() {
      return handlers.get('approval/request');
    },
  };
}

function setEnv(policyPath, auditPath, { timeoutMs = 2000, delayMs = 0 } = {}) {
  process.env.GOV_APPROVAL_POLICY_JSON = policyPath;
  process.env.GOV_APPROVAL_AUDIT_PATH = auditPath;
  process.env.GOV_APPROVAL_TIMEOUT_MS = String(timeoutMs);
  process.env.GOV_APPROVAL_TEST_DELAY_MS = String(delayMs);
}

function readAudit(auditPath) {
  if (!fs.existsSync(auditPath)) return [];
  return fs
    .readFileSync(auditPath, 'utf8')
    .split('\n')
    .filter(Boolean)
    .map((line) => JSON.parse(line));
}

function entry(tool, subject = { roles: ['clerk'], clearance: 'public', tenant_id: 't1' }) {
  return {
    tool,
    subject,
    args: { doc_id: 'd1' },
    args_digest: 'sha256:args',
    side_effect: POLICY.tools[tool] ? POLICY.tools[tool].side_effect : 'external',
    verdict: 'allow',
    rule: 'allow-read',
    session_id: 's1',
  };
}

beforeEach(() => {
  saved = {};
  for (const key of ENV_KEYS) saved[key] = process.env[key];
  workdir = fs.mkdtempSync(path.join(os.tmpdir(), 'gov-approval-'));
  registry.clear();
});

afterEach(() => {
  for (const key of ENV_KEYS) {
    if (saved[key] === undefined) delete process.env[key];
    else process.env[key] = saved[key];
  }
  registry.clear();
  fs.rmSync(workdir, { recursive: true, force: true });
});

function writePolicy(doc = POLICY) {
  const p = path.join(workdir, 'policy.rules.json');
  fs.writeFileSync(p, JSON.stringify(doc), 'utf8');
  return p;
}

test('approve path: allow verdict -> allowed-once + approval audit', async () => {
  const policyPath = writePolicy();
  const auditPath = path.join(workdir, 'audit.ndjson');
  setEnv(policyPath, auditPath);
  const { ctx, handler } = makeCtx();
  apply(ctx);
  registry.put('c-allow', entry('lab.read_doc'));

  const out = await handler()({ callId: 'c-allow', toolName: 'lab.read_doc', agent: { session: { id: 's1' } } });
  assert.equal(out, 'allowed-once');
  const audit = readAudit(auditPath);
  const decision = audit.find((r) => r.event !== 'plugin-mounted');
  assert.equal(decision.exec_layer, 'approval');
  assert.equal(decision.resolution, 'approve');
  assert.equal(decision.rule, 'allow-read');
  assert.equal(decision.call_id, 'c-allow');
  assert.ok(decision.latency_ms >= 0);
});

test('deny path: secret clearance -> rejected policy_denied', async () => {
  const policyPath = writePolicy();
  const auditPath = path.join(workdir, 'audit.ndjson');
  setEnv(policyPath, auditPath);
  const { ctx, handler } = makeCtx();
  apply(ctx);
  registry.put('c-deny', entry('lab.read_doc', { roles: ['clerk'], clearance: 'secret', tenant_id: 't1' }));

  const out = await handler()({ callId: 'c-deny', toolName: 'lab.read_doc' });
  assert.equal(out, 'rejected');
  const decision = readAudit(auditPath).find((r) => r.event !== 'plugin-mounted');
  assert.equal(decision.reason, 'policy_denied');
  assert.equal(decision.rule, 'deny-secret');
});

test('require_approval -> rejected no_human_approver', async () => {
  const policyPath = writePolicy();
  const auditPath = path.join(workdir, 'audit.ndjson');
  setEnv(policyPath, auditPath);
  const { ctx, handler } = makeCtx();
  apply(ctx);
  registry.put('c-write', entry('lab.write_record', { roles: ['reviewer'], clearance: 'internal', tenant_id: 't1' }));

  const out = await handler()({ callId: 'c-write', toolName: 'lab.write_record' });
  assert.equal(out, 'rejected');
  const decision = readAudit(auditPath).find((r) => r.event !== 'plugin-mounted');
  assert.equal(decision.reason, 'no_human_approver');
  assert.equal(decision.required_role, 'reviewer');
});

test('registry miss -> rejected args_unknown', async () => {
  const policyPath = writePolicy();
  const auditPath = path.join(workdir, 'audit.ndjson');
  setEnv(policyPath, auditPath);
  const { ctx, handler } = makeCtx();
  apply(ctx);

  const out = await handler()({ callId: 'unknown', toolName: 'lab.read_doc' });
  assert.equal(out, 'rejected');
  const decision = readAudit(auditPath).find((r) => r.event !== 'plugin-mounted');
  assert.equal(decision.reason, 'args_unknown');
});

test('tool mismatch -> rejected tool_mismatch (callId misuse guard)', async () => {
  const policyPath = writePolicy();
  const auditPath = path.join(workdir, 'audit.ndjson');
  setEnv(policyPath, auditPath);
  const { ctx, handler } = makeCtx();
  apply(ctx);
  registry.put('c-mis', entry('lab.read_doc'));

  const out = await handler()({ callId: 'c-mis', toolName: 'other.tool' });
  assert.equal(out, 'rejected');
  const decision = readAudit(auditPath).find((r) => r.event !== 'plugin-mounted');
  assert.equal(decision.reason, 'tool_mismatch');
});

test('policy unavailable -> rejected policy_unavailable', async () => {
  const auditPath = path.join(workdir, 'audit.ndjson');
  setEnv(path.join(workdir, 'missing.json'), auditPath);
  const { ctx, handler } = makeCtx();
  apply(ctx);
  registry.put('c-policy', entry('lab.read_doc'));

  const out = await handler()({ callId: 'c-policy', toolName: 'lab.read_doc' });
  assert.equal(out, 'rejected');
  const mounted = readAudit(auditPath).find((r) => r.event === 'plugin-mounted');
  assert.equal(mounted.policy_ok, false);
  const decision = readAudit(auditPath).find((r) => r.event !== 'plugin-mounted');
  assert.equal(decision.reason, 'policy_unavailable');
});

test('hard timeout: slow decision -> rejected timeout within bound (no hang)', async () => {
  const policyPath = writePolicy();
  const auditPath = path.join(workdir, 'audit.ndjson');
  setEnv(policyPath, auditPath, { timeoutMs: 100, delayMs: 800 });
  const { ctx, handler } = makeCtx();
  apply(ctx);
  registry.put('c-slow', entry('lab.read_doc'));

  const started = Date.now();
  const out = await handler()({ callId: 'c-slow', toolName: 'lab.read_doc' });
  const elapsed = Date.now() - started;
  assert.equal(out, 'rejected');
  assert.ok(elapsed < 600, `must not wait for the slow judge (elapsed=${elapsed}ms)`);
  const decision = readAudit(auditPath).find((r) => r.event !== 'plugin-mounted');
  assert.equal(decision.reason, 'timeout');
});

test('audit path empty does not crash the approval path', async () => {
  const policyPath = writePolicy();
  setEnv(policyPath, '');
  const { ctx, handler } = makeCtx();
  apply(ctx);
  registry.put('c-noaudit', entry('lab.read_doc'));
  const out = await handler()({ callId: 'c-noaudit', toolName: 'lab.read_doc' });
  assert.equal(out, 'allowed-once');
});

test('outcome strings are the two the seam accepts', async () => {
  const policyPath = writePolicy();
  setEnv(policyPath, '');
  const { ctx, handler } = makeCtx();
  apply(ctx);
  registry.put('c-a', entry('lab.read_doc'));
  registry.put('c-r', entry('lab.read_doc', { roles: [], clearance: 'secret', tenant_id: 't1' }));
  const approved = await handler()({ callId: 'c-a', toolName: 'lab.read_doc' });
  const rejected = await handler()({ callId: 'c-r', toolName: 'lab.read_doc' });
  assert.equal(approved, 'allowed-once');
  assert.equal(rejected, 'rejected');
});
