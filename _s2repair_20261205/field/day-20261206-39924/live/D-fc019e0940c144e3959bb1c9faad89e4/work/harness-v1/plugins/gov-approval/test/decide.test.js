import assert from 'node:assert/strict';
import { test } from 'node:test';

import { decide } from '../lib/decide.js';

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

function entryFor(tool, subject = { roles: ['clerk'], clearance: 'public', tenant_id: 't1' }) {
  return {
    tool,
    subject,
    args_digest: 'sha256:args',
    side_effect: POLICY.tools[tool] ? POLICY.tools[tool].side_effect : 'external',
  };
}

test('missing registry entry -> reject args_unknown', () => {
  const out = decide(undefined, POLICY);
  assert.equal(out.resolution, 'reject');
  assert.equal(out.reason, 'args_unknown');
  assert.equal(out.rule, 'registry:miss');
});

test('missing policy -> reject policy_unavailable', () => {
  const out = decide(entryFor('lab.read_doc'), null);
  assert.equal(out.resolution, 'reject');
  assert.equal(out.reason, 'policy_unavailable');
});

test('allow verdict -> approve with rule', () => {
  const out = decide(entryFor('lab.read_doc'), POLICY);
  assert.equal(out.resolution, 'approve');
  assert.equal(out.verdict, 'allow');
  assert.equal(out.rule, 'allow-read');
  assert.equal(out.reason, 'rule:allow-read');
});

test('deny verdict (secret clearance beats allow) -> reject policy_denied', () => {
  const out = decide(entryFor('lab.read_doc', { roles: ['clerk'], clearance: 'secret', tenant_id: 't1' }), POLICY);
  assert.equal(out.resolution, 'reject');
  assert.equal(out.verdict, 'deny');
  assert.equal(out.rule, 'deny-secret');
  assert.equal(out.reason, 'policy_denied');
});

test('require_approval -> reject no_human_approver (fail-closed)', () => {
  const out = decide(entryFor('lab.write_record', { roles: ['reviewer'], clearance: 'internal', tenant_id: 't1' }), POLICY);
  assert.equal(out.resolution, 'reject');
  assert.equal(out.verdict, 'require_approval');
  assert.equal(out.reason, 'no_human_approver');
  assert.equal(out.required_role, 'reviewer');
});

test('unknown tool falls back to defaults (deny)', () => {
  const out = decide(entryFor('totally.unknown'), POLICY);
  assert.equal(out.resolution, 'reject');
  assert.equal(out.verdict, 'deny');
  assert.equal(out.rule, 'default');
});

test('broken policy document -> reject policy_unavailable', () => {
  const out = decide(entryFor('lab.read_doc'), { rules: null });
  assert.equal(out.resolution, 'reject');
  assert.equal(out.reason, 'policy_unavailable');
});

test('judge receives entry.side_effect (write rule matches writes)', () => {
  const out = decide(
    { ...entryFor('lab.write_record'), side_effect: 'write' },
    POLICY,
  );
  assert.equal(out.rule, 'approve-write');
});
