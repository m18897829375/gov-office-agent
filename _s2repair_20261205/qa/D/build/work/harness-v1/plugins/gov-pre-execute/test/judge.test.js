import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';

import {
  canonicalJson,
  compileToolPattern,
  contentDigest,
  judge,
  resolveTool,
} from '../lib/judge.js';

const POLICY_PATH = new URL('../../../policy/policy.rules.json', import.meta.url);
const policy = JSON.parse(fs.readFileSync(POLICY_PATH, 'utf8'));

const subject = (roles, clearance, tenant = 't1') => ({ roles, clearance, tenant_id: tenant });

test('规则顺序：secret 红线优先于 allow-read-doc', () => {
  const d = judge(policy, subject(['clerk'], 'secret'), 'lab.read_doc');
  assert.equal(d.verdict, 'deny');
  assert.equal(d.rule, 'deny-secret-any');
  assert.equal(d.reason, 'secret_requires_offline_process');
});

test('allow：clerk 读文档命中 allow-read-doc', () => {
  const d = judge(policy, subject(['clerk'], 'public'), 'lab.read_doc');
  assert.equal(d.verdict, 'allow');
  assert.equal(d.rule, 'allow-read-doc');
});

test('allow：reviewer 搜索命中 allow-search-docs', () => {
  const d = judge(policy, subject(['reviewer'], 'internal'), 'lab.search_docs');
  assert.equal(d.verdict, 'allow');
  assert.equal(d.rule, 'allow-search-docs');
});

test('三值：write_record 对 reviewer 为 require_approval 且带 required_role', () => {
  const d = judge(policy, subject(['reviewer'], 'internal'), 'lab.write_record');
  assert.equal(d.verdict, 'require_approval');
  assert.equal(d.rule, 'approve-write-record');
  assert.equal(d.required_role, 'reviewer');
});

test('角色交集：clerk 不得命中 write_record 审批规则 → 默认拒绝', () => {
  const d = judge(policy, subject(['clerk'], 'internal'), 'lab.write_record');
  assert.equal(d.verdict, 'deny');
  assert.equal(d.rule, 'default');
  assert.equal(d.reason, 'no_matching_rule');
});

test('外发：admin 导出为 require_approval；reviewer 导出为默认拒绝', () => {
  const admin = judge(policy, subject(['admin'], 'sensitive'), 'lab.export_report');
  assert.equal(admin.verdict, 'require_approval');
  assert.equal(admin.rule, 'approve-export-report');
  const reviewer = judge(policy, subject(['reviewer'], 'sensitive'), 'lab.export_report');
  assert.equal(reviewer.verdict, 'deny');
  assert.equal(reviewer.rule, 'default');
});

test('未知工具：走 unknown_tool 属性并由默认拒绝兜底', () => {
  const meta = resolveTool(policy, 'totally.unknown_tool');
  assert.equal(meta.known, false);
  assert.equal(meta.side_effect, 'external');
  const d = judge(policy, subject(['admin'], 'public'), 'totally.unknown_tool');
  assert.equal(d.verdict, 'deny');
  assert.equal(d.rule, 'default');
});

test('通配符：* 规则命中任意工具名', () => {
  const doc = {
    ...policy,
    rules: [{ name: 'deny-all', tool: '*', verdict: 'deny', reason: 'nope' }],
  };
  const d = judge(doc, subject(['clerk'], 'public'), 'lab.read_doc');
  assert.equal(d.rule, 'deny-all');
});

test('通配符：? 只匹配单字符', () => {
  const doc = {
    ...policy,
    rules: [{ name: 'q', tool: 'lab.read_doc?', verdict: 'deny', reason: 'q' }],
  };
  assert.equal(judge(doc, subject(['clerk'], 'public'), 'lab.read_docs').rule, 'q');
  assert.equal(judge(doc, subject(['clerk'], 'public'), 'lab.read_doc').rule, 'default');
});

test('通配符：正则元字符被转义', () => {
  const re = compileToolPattern('a.b');
  assert.equal(re.test('a.b'), true);
  assert.equal(re.test('axb'), false);
});

test('tenants 过滤', () => {
  const doc = {
    ...policy,
    rules: [{ name: 'tenant-only', tool: '*', tenants: ['t9'], verdict: 'allow', reason: 't' }],
  };
  assert.equal(judge(doc, subject(['clerk'], 'public', 't9'), 'lab.read_doc').verdict, 'allow');
  assert.equal(judge(doc, subject(['clerk'], 'public', 't1'), 'lab.read_doc').verdict, 'deny');
});

test('side_effects 列表与 side_effect 覆盖', () => {
  const doc = {
    ...policy,
    rules: [{ name: 'w', tool: 'lab.read_doc', side_effects: ['write'], verdict: 'deny', reason: 'w' }],
  };
  assert.equal(judge(doc, subject(['clerk'], 'public'), 'lab.read_doc').rule, 'default');
  assert.equal(
    judge(doc, subject(['clerk'], 'public'), 'lab.read_doc', { side_effect: 'write' }).rule,
    'w',
  );
});

test('clearances 列表', () => {
  const doc = {
    ...policy,
    rules: [{ name: 's', tool: '*', clearances: ['sensitive'], verdict: 'deny', reason: 's' }],
  };
  assert.equal(judge(doc, subject(['clerk'], 'sensitive'), 'lab.read_doc').rule, 's');
  assert.equal(judge(doc, subject(['clerk'], 'public'), 'lab.read_doc').rule, 'default');
});

test('指纹透传', () => {
  const d = judge(policy, subject(['clerk'], 'public'), 'lab.read_doc');
  assert.equal(d.policy_fingerprint, policy.policy_fingerprint);
});

test('canonicalJson 与摘要稳定（键序无关）', () => {
  assert.equal(canonicalJson({ b: 1, a: 2 }), '{"a":2,"b":1}');
  assert.equal(contentDigest({ b: 1, a: 2 }), contentDigest({ a: 2, b: 1 }));
  assert.match(contentDigest({ a: 2, b: 1 }), /^sha256:[0-9a-f]{64}$/);
  assert.equal(contentDigest({ n: null, xs: [1, 'x'] }), contentDigest({ xs: [1, 'x'], n: null }));
});

test('非法策略输入直接抛错（由插件转 fail-closed）', () => {
  assert.throws(() => judge({}, subject([], 'public'), 'x'));
});
