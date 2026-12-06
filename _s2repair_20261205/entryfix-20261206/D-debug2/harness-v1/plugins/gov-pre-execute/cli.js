#!/usr/bin/env node
/**
 * 一致性回归用批量判定器：stdin 每行一个请求，stdout 每行一个结论。
 *
 * 请求：{"subject": {"roles": [], "clearance": "public", "tenant_id": ""},
 *        "tool": "lab.read_doc", "side_effect": "none"(可选覆盖)}
 * 响应：{"verdict": "...", "rule": "...", "reason": "...", "required_role": null}
 *
 * 用法：node cli.js --policy policy/policy.rules.json < cases.jsonl
 */
import fs from 'node:fs';
import readline from 'node:readline';

import { judge } from './lib/judge.js';

function parseArgs(argv) {
  const out = { policy: '' };
  for (let i = 2; i < argv.length; i += 1) {
    if (argv[i] === '--policy' && argv[i + 1]) {
      out.policy = argv[i + 1];
      i += 1;
    }
  }
  return out;
}

const args = parseArgs(process.argv);
const policyPath = args.policy || process.env.GOV_POLICY_JSON || '';
if (!policyPath || !fs.existsSync(policyPath)) {
  console.error(`policy not found: ${policyPath}`);
  process.exit(2);
}
const policy = JSON.parse(fs.readFileSync(policyPath, 'utf8'));

const rl = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });
rl.on('line', (line) => {
  if (!line.trim()) return;
  let req;
  try {
    req = JSON.parse(line);
  } catch (error) {
    process.stdout.write(JSON.stringify({ error: `bad request: ${error.message}` }) + '\n');
    return;
  }
  try {
    const subject = req.subject || {};
    const decision = judge(policy, subject, String(req.tool || ''), {
      side_effect: req.side_effect,
    });
    process.stdout.write(
      JSON.stringify({
        verdict: decision.verdict,
        rule: decision.rule,
        reason: decision.reason,
        required_role: decision.required_role,
      }) + '\n',
    );
  } catch (error) {
    process.stdout.write(JSON.stringify({ error: String(error && error.message) }) + '\n');
  }
});
