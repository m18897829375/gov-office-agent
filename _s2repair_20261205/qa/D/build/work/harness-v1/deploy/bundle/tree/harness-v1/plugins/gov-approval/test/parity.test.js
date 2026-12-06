import assert from 'node:assert/strict';
import { test } from 'node:test';

import { judge } from '@gov/pre-execute/judge';
import { decide } from '../lib/decide.js';

/**
 * L1/L2 同内核证据：对同一 (tool, subject, side_effect)，
 * `judge()`（L1 使用）与 `decide()`（L2 使用）必须给出**相同 verdict 与 rule**。
 */
const POLICY = {
  policy_fingerprint: 'sha256:parity',
  tools: {
    'lab.read_doc': { side_effect: 'none', max_clearance: 'public', protocol: 'native' },
    'lab.search_docs': { side_effect: 'none', max_clearance: 'public', protocol: 'native' },
    'lab.write_record': { side_effect: 'write', max_clearance: 'internal', protocol: 'native' },
    'lab.export_report': { side_effect: 'external', max_clearance: 'internal', protocol: 'native' },
  },
  rules: [
    { name: 'deny-secret', tool: '*', clearances: ['secret'], verdict: 'deny', reason: 'secret' },
    { name: 'allow-read', tool: 'lab.read_doc', side_effects: ['none'], verdict: 'allow', reason: 'read' },
    { name: 'allow-search', tool: 'lab.search_docs', side_effects: ['none'], verdict: 'allow', reason: 'search' },
    {
      name: 'approve-write',
      tool: 'lab.write_record',
      side_effects: ['write'],
      verdict: 'require_approval',
      required_role: 'reviewer',
      reason: 'write',
    },
    {
      name: 'approve-export',
      tool: 'lab.export_report',
      side_effects: ['external'],
      verdict: 'require_approval',
      required_role: 'admin',
      reason: 'export',
    },
  ],
  defaults: { verdict: 'deny', reason: 'no_matching_rule' },
};

const TOOLS = Object.keys(POLICY.tools).concat(['unknown.tool']);
const ROLES = [[], ['clerk'], ['reviewer'], ['admin'], ['reviewer', 'admin']];
const CLEARANCES = ['public', 'internal', 'sensitive', 'secret'];

test('L1 judge() and L2 decide() agree on verdict+rule for every combination', () => {
  let checked = 0;
  for (const tool of TOOLS) {
    for (const roles of ROLES) {
      for (const clearance of CLEARANCES) {
        const subject = { roles, clearance, tenant_id: 't1', user_id: 'u' };
        const side_effect = POLICY.tools[tool] ? POLICY.tools[tool].side_effect : 'external';

        const l1 = judge(POLICY, subject, tool, { side_effect });
        const l2 = decide(
          { tool, subject, side_effect, args_digest: 'sha256:a' },
          POLICY,
        );

        assert.equal(
          l2.verdict,
          l1.verdict,
          `verdict mismatch for ${tool}/${roles.join('+') || 'none'}/${clearance}`,
        );
        assert.equal(
          l2.rule,
          l1.rule,
          `rule mismatch for ${tool}/${roles.join('+') || 'none'}/${clearance}`,
        );
        checked += 1;
      }
    }
  }
  assert.equal(checked, TOOLS.length * ROLES.length * CLEARANCES.length);
  assert.ok(checked >= 80, `expected broad coverage, got ${checked}`);
});
