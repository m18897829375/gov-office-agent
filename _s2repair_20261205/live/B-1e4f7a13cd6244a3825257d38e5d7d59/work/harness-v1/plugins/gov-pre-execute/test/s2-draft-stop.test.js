import assert from 'node:assert/strict';
import test from 'node:test';
import { apply } from '../lib/index.js';

test('invalid S2 receipt ends the turn and blocks identical rewrites within its session', () => {
  const handlers = {};
  apply({ on: (name, fn) => { handlers[name] = fn; } });
  const exec = {
    agent: { session: { id: 'a' } }, arguments: { task_id: 'task-1', content: '正文', assemble: true },
    name: 'mcp__business__biz_draft_write', concludeTurn() { this.ended = true; },
  };
  const payload = { ok: true, task_id: 'task-1', revision: 1, artifact: { sha256: 'hash' },
    validation: { ok: false, issues: [{ code: 'other', field: 'deadline' }] } };
  const result = { content: [{ type: 'text', text: JSON.stringify(payload) }] };
  handlers['tools/post-execute'](exec, result, () => {});
  assert.equal(exec.ended, true);
  const before = handlers['tools/pre-execute'];
  assert.equal(before(exec, () => ({ })).info.code, 'UNCHANGED_INVALID_DRAFT');
  const fresh = { ...exec, arguments: { ...exec.arguments, content: '删除无据日期后的正文' } };
  assert.notEqual(before(fresh, () => ({ }))?.info?.code, 'UNCHANGED_INVALID_DRAFT');
  const other = { ...exec, agent: { session: { id: 'b' } } };
  assert.notEqual(before(other, () => ({ }))?.info?.code, 'UNCHANGED_INVALID_DRAFT');
});
