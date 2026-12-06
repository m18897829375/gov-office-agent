/**
 * 进程内 `callId -> 调用上下文` 登记表（M2 L1 写、L2 读）。
 *
 * 为什么需要它（实验实证）：
 *  - T4：`approval/request` 只带 `agent / toolName / callId / reason / displayReason / signal`，
 *        **拿不到工具参数**；所以 L2 必须靠 `callId` 回连参数才能做参数级裁决。
 *  - T5：`tools/pre-execute` 拿得到完整 `exec.arguments` 与同一个 `callId`，因此由 L1 写入。
 *
 * 共享方式：`globalThis[Symbol.for(...)]` 单例。
 *  - 两个插件由宿主在**同一进程**加载，因此共享同一份 Map；
 *  - 用 Symbol.for 而非模块级变量，插件被重复加载/热重载时仍复用同一状态；
 *  - 本文件是**唯一实现**，L1/L2 都通过 `@gov/shared` 引用，不复制逻辑。
 *
 * 上限与 TTL（防长会话泄漏）：
 *  - `max`（默认 1_000）：超过按插入顺序淘汰最旧（Map 保序，等价 FIFO/LRU-ish）；
 *  - `ttlMs`（默认 10 min）：读取时若过期即删除并返回 undefined；
 *  - 每次 `put/get` 顺带惰性清理过期项，避免需要后台计时器。
 *
 * 失败模式：任何非法入参都返回 `undefined` / 不抛错，调用方（L2）按 fail-closed 处理。
 */

const SLOT = Symbol.for('gov.harness.callRegistry.v1');

export const DEFAULT_MAX = 1000;
export const DEFAULT_TTL_MS = 10 * 60 * 1000;

function slot() {
  let s = globalThis[SLOT];
  if (!s) {
    s = { map: new Map(), max: DEFAULT_MAX, ttlMs: DEFAULT_TTL_MS };
    globalThis[SLOT] = s;
  }
  return s;
}

/** 仅测试/运维用：调整容量与 TTL（会清空现有内容，避免半旧配置混用）。 */
export function configure({ max, ttlMs } = {}) {
  const s = slot();
  if (Number.isFinite(max) && max > 0) s.max = Math.trunc(max);
  if (Number.isFinite(ttlMs) && ttlMs >= 0) s.ttlMs = Math.trunc(ttlMs);
  return { max: s.max, ttlMs: s.ttlMs };
}

export function limits() {
  const s = slot();
  return { max: s.max, ttlMs: s.ttlMs };
}

function expired(entry, now, ttlMs) {
  return ttlMs > 0 && now - entry.stored_at_ms > ttlMs;
}

/** 惰性清理：只处理过期项，O(n) 但 n <= max。 */
function sweep(now) {
  const s = slot();
  if (s.ttlMs <= 0) return;
  for (const [key, entry] of s.map) {
    if (expired(entry, now, s.ttlMs)) s.map.delete(key);
  }
}

/**
 * 登记一次工具调用的上下文。
 * @param {string} callId  DSH 的 tool call id（pre-execute 与 approval 共用同一个值）
 * @param {object} entry   至少 { tool, args_digest }；其余字段原样保存供 L2 审计
 * @returns {boolean} 是否写入成功
 */
export function put(callId, entry) {
  const id = callId == null ? '' : String(callId);
  if (!id || !entry || typeof entry !== 'object' || Array.isArray(entry)) return false;
  const s = slot();
  const now = Date.now();
  sweep(now);
  s.map.set(id, { ...entry, call_id: id, stored_at_ms: now });
  while (s.map.size > s.max) {
    const oldest = s.map.keys().next();
    if (oldest.done) break;
    s.map.delete(oldest.value);
  }
  return true;
}

/** 按 callId 取上下文；缺失或已过期返回 undefined。 */
export function get(callId) {
  const id = callId == null ? '' : String(callId);
  if (!id) return undefined;
  const s = slot();
  const entry = s.map.get(id);
  if (!entry) return undefined;
  if (expired(entry, Date.now(), s.ttlMs)) {
    s.map.delete(id);
    return undefined;
  }
  return entry;
}

export function has(callId) {
  return get(callId) !== undefined;
}

export function size() {
  sweep(Date.now());
  return slot().map.size;
}

/** 测试与“层间隔离”用：清空。 */
export function clear() {
  slot().map.clear();
}

export function stats() {
  const s = slot();
  sweep(Date.now());
  return { size: s.map.size, max: s.max, ttlMs: s.ttlMs };
}
