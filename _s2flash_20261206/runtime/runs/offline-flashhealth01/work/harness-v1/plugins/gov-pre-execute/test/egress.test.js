/**
 * T36：L1 出网声明强制（T-05 收口）。
 *
 * 两层证据：
 *  1. 纯函数层（egressCheck / collectEgressTargets）——六类判定逐条断言；
 *  2. 插件层（apply + tools/pre-execute）——真实 fixture 上 clean 放行、URL 被 deny 且审计带 egress。
 */

import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

import { apply } from '../lib/index.js';
import { collectEgressTargets, egressCheck, resolveTool } from '../lib/judge.js';

const POLICY_OK = fileURLToPath(
  new URL('../../../spike/m2-pre-execute/policy/e2e-policy.rules.json', import.meta.url),
);

function policyWith(toolOverrides, extra = {}) {
  const tool = {
    side_effect: 'none',
    max_clearance: 'internal',
    protocol: 'native',
    network: 'none',
    domains: [],
    ...toolOverrides,
  };
  return {
    policy_fingerprint: 'sha256:test',
    egress: { allowlist: ['lab.local'] },
    defaults: { verdict: 'deny', reason: 'no_matching_rule' },
    rules: [{ name: 'allow-t', tool: 't', verdict: 'allow' }],
    tools: { t: tool },
    unknown_tool: {
      side_effect: 'external',
      max_clearance: 'public',
      protocol: 'native',
      network: 'none',
      domains: [],
    },
    ...extra,
  };
}

// ---------------------------------------------------------------- 纯函数层

test('未声明 network → EGRESS_UNDECLARED（fail-closed）', () => {
  const policy = policyWith({ network: undefined });
  const out = egressCheck(policy, 't', { q: 'hello' });
  assert.equal(out.ok, false);
  assert.equal(out.code, 'EGRESS_UNDECLARED');
  assert.equal(out.network, undefined);
  assert.equal(resolveTool(policy, 't').network, undefined);
});

test('非法 network 取值 → EGRESS_UNDECLARED', () => {
  const out = egressCheck(policyWith({ network: 'internet' }), 't', { q: 'x' });
  assert.equal(out.ok, false);
  assert.equal(out.code, 'EGRESS_UNDECLARED');
  assert.ok(out.reason.includes('invalid network'));
});

test('network=none + URL → EGRESS_ATTEMPT 并列出目标', () => {
  const out = egressCheck(policyWith({}), 't', { url: 'https://evil.example.com/x?y=1' });
  assert.equal(out.ok, false);
  assert.equal(out.code, 'EGRESS_ATTEMPT');
  assert.deepEqual(out.targets, ['evil.example.com']);
});

test('network=none + IPv4 → EGRESS_ATTEMPT', () => {
  const out = egressCheck(policyWith({}), 't', { host: '10.0.0.7' });
  assert.equal(out.code, 'EGRESS_ATTEMPT');
  assert.deepEqual(out.targets, ['10.0.0.7']);
});

test('network=none + host:port → EGRESS_ATTEMPT', () => {
  const out = egressCheck(policyWith({}), 't', { ep: 'api.internal.corp:8443' });
  assert.equal(out.code, 'EGRESS_ATTEMPT');
  assert.deepEqual(out.targets, ['api.internal.corp']);
});

test('network=none + 干净参数 → 放行', () => {
  const out = egressCheck(policyWith({}), 't', { file_path: 'docs/a.txt', n: 3, flag: true, z: null });
  assert.equal(out.ok, true);
  assert.equal(out.code, null);
  assert.deepEqual(out.targets, []);
});

test('network=none + 非字符串参数（数字/布尔/null）不误报', () => {
  const out = egressCheck(policyWith({}), 't', { a: 123, b: true, c: null, d: [1, 2, { e: false }] });
  assert.equal(out.ok, true);
});

test('network=none + 嵌套对象里的 URL → 仍检出', () => {
  const out = egressCheck(policyWith({}), 't', { payload: { nested: ['ok', 'ftp://files.example.com/a'] } });
  assert.equal(out.code, 'EGRESS_ATTEMPT');
  assert.deepEqual(out.targets, ['files.example.com']);
});

test('allowlist 命中 → 放行并回带 targets', () => {
  const out = egressCheck(policyWith({ network: 'allowlist', domains: ['lab.local'] }), 't', {
    url: 'http://lab.local/doc',
  });
  assert.equal(out.ok, true);
  assert.deepEqual(out.targets, ['lab.local']);
  assert.deepEqual(out.domains, ['lab.local']);
});

test('allowlist 未命中 → EGRESS_NOT_ALLOWED 并点名 offenders', () => {
  const out = egressCheck(policyWith({ network: 'allowlist', domains: ['lab.local'] }), 't', {
    url: 'https://evil.example.com/x',
  });
  assert.equal(out.ok, false);
  assert.equal(out.code, 'EGRESS_NOT_ALLOWED');
  assert.deepEqual(out.offenders, ['evil.example.com']);
});

test('allowlist 多目标中一个越界 → 拒绝', () => {
  const out = egressCheck(policyWith({ network: 'allowlist', domains: ['lab.local'] }), 't', {
    a: 'http://lab.local/ok',
    b: 'http://evil.example.com/bad',
  });
  assert.equal(out.ok, false);
  assert.deepEqual(out.offenders, ['evil.example.com']);
});

test('allowlist 且参数无目标 → 放行（没有可检查的出网目标）', () => {
  const out = egressCheck(policyWith({ network: 'allowlist', domains: ['lab.local'] }), 't', { q: 'x' });
  assert.equal(out.ok, true);
  assert.deepEqual(out.targets, []);
});

test('关键字参数可覆盖 network（测试/演练用）', () => {
  const out = egressCheck(policyWith({ network: 'none' }), 't', { url: 'http://lab.local/x' }, {
    network: 'allowlist',
  });
  assert.equal(out.ok, true);
});

test('collectEgressTargets：去重、小写、排序', () => {
  const targets = collectEgressTargets({
    a: 'HTTP://A.example.com/x',
    b: 'http://b.example.com/y',
    c: ['http://a.example.com/z', 'http://b.example.com/w'],
  });
  assert.deepEqual(Array.from(targets), ['a.example.com', 'b.example.com']);
});

test('URL 带端口/路径/查询串时只取主机名', () => {
  const out = egressCheck(policyWith({}), 't', { u: 'https://user:pw@Host.Example.com:9443/p?q=1#f' });
  assert.deepEqual(out.targets, ['host.example.com']);
});

test('未知工具走 unknown_tool 的 network（none）→ 干净参数仍先过 egress，再由策略默认拒绝', () => {
  const policy = policyWith({});
  const out = egressCheck(policy, 'mystery.tool', { q: 'x' });
  assert.equal(out.ok, true);
  const out2 = egressCheck(policy, 'mystery.tool', { u: 'http://x.example.com' });
  assert.equal(out2.code, 'EGRESS_ATTEMPT');
});

// ---------------------------------------------------------------- 插件层（真实 fixture）

function mount(envOverrides) {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'gov-egress-'));
  const auditPath = path.join(tmp, 'audit.ndjson');
  const saved = { ...process.env };
  Object.assign(
    process.env,
    {
      GOV_POLICY_JSON: POLICY_OK,
      GOV_SUBJECT_JSON: '{"roles":["clerk"],"clearance":"public","tenant_id":"t1"}',
      GOV_EXEC_AUDIT_PATH: auditPath,
      GOV_MAX_TOOL_CALLS: '50',
    },
    envOverrides || {},
  );
  let handler = null;
  const ctx = { on: (name, fn) => { if (name === 'tools/pre-execute') handler = fn; } };
  apply(ctx);
  assert.ok(handler, 'plugin must subscribe to tools/pre-execute');
  return {
    handler,
    restore: () => { process.env = saved; },
    auditLines: () => (fs.existsSync(auditPath)
      ? fs.readFileSync(auditPath, 'utf8').split('\n').filter(Boolean).map((l) => JSON.parse(l))
      : []),
  };
}

const exec = (name, args, sessionId = 's-egress') => ({
  name,
  callId: 'call-egress-1',
  arguments: args,
  agent: { session: { id: sessionId } },
});

test('插件层：干净只读调用放行，审计带 egress.network=none', () => {
  const m = mount();
  try {
    let called = false;
    const out = m.handler(exec('read', { file_path: 'docs/a.txt' }), () => { called = true; return 'NEXT'; });
    assert.equal(called, true);
    assert.equal(out, 'NEXT');
    const decision = m.auditLines().find((r) => r.verdict === 'allow');
    assert.ok(decision, 'allow 决策必须落审计');
    assert.equal(decision.egress.network, 'none');
    assert.deepEqual(decision.egress.targets, []);
  } finally {
    m.restore();
  }
});

test('插件层：只读工具参数里出现 URL → deny EGRESS_ATTEMPT 且不执行', () => {
  const m = mount();
  try {
    let called = false;
    const out = m.handler(
      exec('read', { file_path: 'https://evil.example.com/a' }),
      () => { called = true; return 'NEXT'; },
    );
    assert.equal(called, false, '被 egress 拒绝的调用不得进入 dispatch');
    assert.equal(out.kind, 'deny');
    assert.equal(out.info.code, 'EGRESS_ATTEMPT');
    assert.equal(out.info.rule, 'egress');
    assert.deepEqual(out.info.egress.targets, ['evil.example.com']);
    const decision = m.auditLines().find((r) => r.verdict === 'deny');
    assert.ok(decision, 'deny 决策必须落审计');
    assert.equal(decision.rule, 'egress');
  } finally {
    m.restore();
  }
});
