/**
 * WP9 answerer probe: prove the mounted L2 answerer's two required properties
 * without touching the GPU or any permission setting.
 *
 *   mode=allow    -> a policy-allowed call is answered `allowed-once`
 *   mode=timeout  -> a hung judgement is cut at GOV_APPROVAL_TIMEOUT_MS=2000 and
 *                    answered `rejected` (fail-closed), never left hanging
 *
 * It loads the exact plugin copies mounted by the `dsh-moe-lab-ro` profile
 * (node_modules/@gov/*) and drives `approval/request` with a mock ctx, so the
 * subject under test is the same code DSH loads.
 *
 * Usage: node _wp9_a3/probe_answerer.mjs allow|timeout
 */
import path from 'node:path';
import fs from 'node:fs';
import { fileURLToPath, pathToFileURL } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const PROFILE = path.join(HERE, 'home', 'profiles', 'dsh-moe-lab-ro');
const GOV = path.join(PROFILE, 'node_modules', '@gov');
const EVID = path.join(HERE, 'evidence');
const mode = (process.argv[2] || '').toLowerCase();
if (mode !== 'allow' && mode !== 'timeout') {
  console.error('usage: node probe_answerer.mjs allow|timeout');
  process.exit(2);
}

const auditPath = path.join(EVID, `answerer-${mode}-audit.ndjson`);
if (fs.existsSync(auditPath)) fs.unlinkSync(auditPath);

process.env.GOV_APPROVAL_POLICY_JSON = path.join(HERE, 'policy', 'lab.rules.json');
process.env.GOV_APPROVAL_AUDIT_PATH = auditPath;
process.env.GOV_APPROVAL_TIMEOUT_MS = '2000';
process.env.GOV_APPROVAL_TEST_DELAY_MS = mode === 'timeout' ? '5000' : '0';
process.env.GOV_APPROVAL_HUMAN_URL = '';
process.env.GOV_APPROVAL_HUMAN_TOKEN = '';

const registry = await import(pathToFileURL(path.join(GOV, 'shared', 'lib', 'registry.js')).href);
const approval = await import(pathToFileURL(path.join(GOV, 'approval', 'lib', 'index.js')).href);

const handlers = new Map();
const ctx = { on: (event, fn) => handlers.set(event, fn) };
approval.apply(ctx);
const handler = handlers.get('approval/request');
if (!handler) throw new Error('answerer did not register an approval/request handler');

const callId = `probe-${mode}-call`;
registry.put(callId, {
  tool: 'mcp__deterministic-lab__read_doc',
  args_digest: 'sha256:probe',
  subject: { roles: ['reviewer'], clearance: 'internal', tenant_id: 't1', user_id: 'u-m2' },
  side_effect: 'none',
});

const started = Date.now();
const result = await handler({
  agent: { session: { id: `probe-${mode}-session` } },
  toolName: 'mcp__deterministic-lab__read_doc',
  callId,
  reason: 'wp9-answerer-probe',
  displayReason: 'wp9-answerer-probe',
});
const elapsedMs = Date.now() - started;

const auditRows = fs.existsSync(auditPath)
  ? fs.readFileSync(auditPath, 'utf8').split(/\r?\n/).filter(Boolean).map((line) => JSON.parse(line))
  : [];
const requestRow = auditRows.find((row) => row.call_id === callId) || null;

const expected = mode === 'allow' ? 'allowed-once' : 'rejected';
const passed =
  result === expected &&
  (mode === 'timeout'
    ? elapsedMs >= 1500 && elapsedMs <= 4000 && requestRow && requestRow.reason === 'timeout'
    : requestRow && requestRow.resolution === 'approve' && requestRow.enforcement === 'allow');

const summary = {
  label: `wp9-answerer-${mode}`,
  passed: Boolean(passed),
  mode,
  result,
  expected,
  elapsed_ms: elapsedMs,
  timeout_ms: 2000,
  test_delay_ms: mode === 'timeout' ? 5000 : 0,
  audit_path: auditPath,
  audit_row: requestRow,
  audit_rows: auditRows.length,
  plugin: 'home/profiles/dsh-moe-lab-ro/node_modules/@gov/approval (allow-mode answerer)',
};
fs.writeFileSync(path.join(EVID, `answerer-${mode}.json`), JSON.stringify(summary, null, 2), 'utf8');
console.log(JSON.stringify(summary));
process.exit(passed ? 0 : 1);
