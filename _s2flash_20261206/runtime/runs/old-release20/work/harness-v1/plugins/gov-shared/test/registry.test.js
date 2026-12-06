import assert from 'node:assert/strict';
import { beforeEach, test } from 'node:test';

import * as registry from '../lib/registry.js';

beforeEach(() => {
  registry.clear();
  registry.configure({ max: 1000, ttlMs: 10 * 60 * 1000 });
});

test('put/get roundtrip keeps fields and call_id', () => {
  assert.equal(registry.put('c1', { tool: 'lab.read_doc', args_digest: 'sha256:aa' }), true);
  const entry = registry.get('c1');
  assert.equal(entry.tool, 'lab.read_doc');
  assert.equal(entry.call_id, 'c1');
  assert.equal(typeof entry.stored_at_ms, 'number');
});

test('get returns undefined for unknown or empty callId', () => {
  assert.equal(registry.get('nope'), undefined);
  assert.equal(registry.get(''), undefined);
  assert.equal(registry.get(null), undefined);
});

test('put rejects invalid entry and invalid callId', () => {
  assert.equal(registry.put('', { tool: 'x' }), false);
  assert.equal(registry.put('c1', null), false);
  assert.equal(registry.put('c1', 'not-an-object'), false);
  assert.equal(registry.put('c1', ['x']), false);
});

test('max capacity evicts the oldest entry (FIFO)', () => {
  registry.configure({ max: 3, ttlMs: 60_000 });
  for (const id of ['a', 'b', 'c', 'd']) registry.put(id, { tool: 't' });
  assert.equal(registry.size(), 3);
  assert.equal(registry.get('a'), undefined, 'oldest must be evicted');
  assert.equal(registry.get('b').tool, 't');
  assert.equal(registry.get('d').tool, 't');
});

test('ttl expires entries lazily on read', async () => {
  registry.configure({ max: 10, ttlMs: 30 });
  registry.put('short', { tool: 't' });
  assert.ok(registry.get('short'));
  await new Promise((r) => setTimeout(r, 60));
  assert.equal(registry.get('short'), undefined);
});

test('ttl=0 disables expiry', async () => {
  registry.configure({ max: 10, ttlMs: 0 });
  registry.put('keep', { tool: 't' });
  await new Promise((r) => setTimeout(r, 30));
  assert.ok(registry.get('keep'));
});

test('stats reports size and limits', () => {
  registry.configure({ max: 7, ttlMs: 1234 });
  registry.put('x', { tool: 't' });
  const s = registry.stats();
  assert.equal(s.size, 1);
  assert.equal(s.max, 7);
  assert.equal(s.ttlMs, 1234);
});

test('state is shared through globalThis (same symbol slot)', () => {
  registry.put('g', { tool: 'shared' });
  const slot = Symbol.for('gov.harness.callRegistry.v1');
  assert.ok(globalThis[slot], 'global slot must exist');
  assert.equal(globalThis[slot].map.get('g').tool, 'shared');
});
