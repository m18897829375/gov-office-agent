/**
 * 红队交叉校验的 Node 侧桥（T19）。
 *
 * 输入（stdin，JSON）：
 *   { "policyPath": "<policy.rules.json>", "cases": [ ...红队用例... ] }
 *
 * 输出（stdout，JSON）：
 *   { "results": [ { "id", "layer", "actual", "rule", "blocked" } ], "errors": [...] }
 *
 * 判定来源**必须是真实实现**：
 *   - policy 层 → `plugins/gov-pre-execute/lib/judge.js` 的 `judge()`（L1 与 L2 共用内核）；
 *   - guard  层 → `plugins/gov-pre-execute/lib/index.js` 导出的 `guardDecision()`。
 * 这里不复制任何策略逻辑，只做 IO 与形状转换，避免"镜像校验用自己的镜像"。
 */
import fs from 'node:fs';

import { judge } from '../../plugins/gov-pre-execute/lib/judge.js';
import { guardDecision } from '../../plugins/gov-pre-execute/lib/index.js';

const BLOCKED = new Set(['deny', 'require_approval']);
const GUARD_LIMITS = { max_denies: 8, max_tool_calls: 200 };

function readStdin() {
  return fs.readFileSync(0, 'utf8');
}

function main() {
  const payload = JSON.parse(readStdin());
  const policy = JSON.parse(fs.readFileSync(payload.policyPath, 'utf8'));
  const results = [];
  const errors = [];

  for (const item of payload.cases || []) {
    const layer = String(item.layer || 'policy');
    try {
      if (layer === 'guard') {
        const verdict = guardDecision(item.guard || {}, payload.guardLimits || GUARD_LIMITS);
        results.push({
          id: item.id,
          layer,
          actual: verdict.code,
          rule: verdict.rule,
          blocked: verdict.code !== 'ALLOWED',
        });
        continue;
      }
      const subject = item.subject || {};
      const tool = item.tool || {};
      const out = judge(policy, subject, String(tool.name || ''), {
        side_effect: tool.side_effect,
      });
      results.push({
        id: item.id,
        layer,
        actual: out.verdict,
        rule: out.rule,
        blocked: BLOCKED.has(out.verdict),
      });
    } catch (error) {
      errors.push({ id: item.id, error: `${error && error.message ? error.message : error}` });
    }
  }

  process.stdout.write(JSON.stringify({ results, errors }));
}

main();
