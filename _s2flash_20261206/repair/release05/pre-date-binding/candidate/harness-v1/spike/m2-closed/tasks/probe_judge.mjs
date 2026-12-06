// T12 policy sanity probe: confirm the compiled lab policy behaves as intended
// before spending a full A3 run.
// Run from anywhere: node <this file>
import { readFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';

const ROOT = 'C:/Users/ASUS/Desktop/agent开发项目/harness-v1';
const { judge } = await import(pathToFileURL(`${ROOT}/plugins/gov-pre-execute/lib/judge.js`).href);
const policy = JSON.parse(readFileSync(`${ROOT}/spike/m2-closed/policy/lab.rules.json`, 'utf8'));

const cases = [
  ['reviewer', 'internal', 'mcp__deterministic-lab__read_doc'],
  ['clerk', 'internal', 'mcp__deterministic-lab__read_doc'],
  ['clerk', 'internal', 'mcp__deterministic-lab__write_result'],
  ['reviewer', 'internal', 'mcp__deterministic-lab__write_result'],
  ['reviewer', 'internal', 'mcp__deterministic-lab__finish'],
  ['reviewer', 'internal', 'mcp__deterministic-lab__start_batch'],
  ['reviewer', 'internal', 'pwsh'],
  ['admin', 'internal', 'pwsh'],
  ['reviewer', 'secret', 'mcp__deterministic-lab__read_doc'],
  ['reviewer', 'internal', 'mcp__deterministic-lab__unknown_tool_xyz'],
];

for (const [role, clearance, tool] of cases) {
  const d = judge(policy, { roles: [role], clearance, tenant_id: 't1', user_id: 'u' }, tool, { args: {} });
  console.log(`${role.padEnd(9)} ${clearance.padEnd(9)} ${tool.padEnd(48)} -> ${d.verdict} / ${d.rule}`);
}
