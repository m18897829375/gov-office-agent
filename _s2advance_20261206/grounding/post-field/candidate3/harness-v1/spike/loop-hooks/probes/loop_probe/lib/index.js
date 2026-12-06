/**
 * T5 loop/hooks spike probe.
 *
 * Records every tools-pipeline event and can interpose before dispatch:
 *   mode=allow  -> next() (pipeline default)
 *   mode=deny   -> { kind: 'deny', reason, info }   (deterministic policy denial)
 *   mode=cancel -> { kind: 'cancel' }               (canonical pre-dispatch cancellation)
 *   mode=budget -> deny once the call count exceeds LOOP_PROBE_MAX
 *
 * Every record is one JSON line in LOOP_PROBE_LOG.
 */
import fs from 'node:fs';

export const name = '@gov/loop-probe';

export function apply(ctx) {
  const logPath = process.env.LOOP_PROBE_LOG || '';
  const mode = (process.env.LOOP_PROBE_MODE || 'allow').toLowerCase();
  const max = Number.parseInt(process.env.LOOP_PROBE_MAX || '0', 10) || 0;
  const target = (process.env.LOOP_PROBE_TOOL || '').trim();
  let seq = 0;

  const record = (payload) => {
    if (!logPath) return;
    try {
      fs.appendFileSync(logPath, JSON.stringify(payload) + '\n', 'utf8');
    } catch {
      /* the probe must never break the pipeline */
    }
  };

  const json = (value) => {
    try {
      return JSON.parse(JSON.stringify(value));
    } catch {
      return String(value);
    }
  };

  record({
    ts: new Date().toISOString(),
    event: 'plugin-mounted',
    mode,
    max,
    target,
    pid: process.pid,
    cwd: process.cwd(),
  });

  ctx.on('tools/pre-execute', (exec, next) => {
    seq += 1;
    const args = json(exec.arguments);
    const agent = exec.agent;
    const session = agent && agent.session ? agent.session : undefined;

    const payload = {
      ts: new Date().toISOString(),
      event: 'tools/pre-execute',
      seq,
      name: exec.name,
      callId: exec.callId ?? null,
      rootCallId: exec.rootCallId ?? null,
      args,
      argKeys: args && typeof args === 'object' && !Array.isArray(args) ? Object.keys(args) : null,
      execKeys: Object.keys(exec),
      agentKeys: agent ? Object.keys(agent) : null,
      sessionId: session ? session.id ?? null : null,
      sessionKeys: session ? Object.keys(session) : null,
      agentModelKeys: agent && agent.model ? Object.keys(agent.model) : null,
      signalAborted: exec.signal ? exec.signal.aborted : null,
      decision: null,
    };

    if (exec.signal) {
      exec.signal.addEventListener(
        'abort',
        () => {
          record({
            ts: new Date().toISOString(),
            event: 'tool-signal-abort',
            name: exec.name,
            callId: exec.callId ?? null,
            reason: String(exec.signal.reason ?? ''),
          });
        },
        { once: true },
      );
    }

    const isTarget = !target || exec.name === target;
    let decision;
    if (mode === 'deny' && isTarget) {
      decision = {
        kind: 'deny',
        reason: 'gov-probe: denied by loop probe',
        info: { name: 'GovPolicyDenied', code: 'POLICY_DENIED' },
      };
    } else if (mode === 'budget' && isTarget && seq > max) {
      decision = {
        kind: 'deny',
        reason: `gov-probe: budget exceeded (max ${max} tool calls)`,
        info: { name: 'GovBudgetExceeded', code: 'BUDGET_EXCEEDED' },
      };
    } else if (mode === 'cancel' && isTarget) {
      decision = { kind: 'cancel' };
    }

    payload.decision = decision ?? 'next';
    record(payload);
    return decision ? decision : next();
  });

  ctx.on('tools/execute', (exec, next) => {
    record({
      ts: new Date().toISOString(),
      event: 'tools/execute',
      name: exec.name,
      callId: exec.callId ?? null,
      signalAborted: exec.signal ? exec.signal.aborted : null,
    });
    return next();
  });

  ctx.on('tools/post-execute', (exec, result, next) => {
    record({
      ts: new Date().toISOString(),
      event: 'tools/post-execute',
      name: exec.name,
      callId: exec.callId ?? null,
      isError: result ? result.isError : null,
      content: json(result ? result.content : null),
      error: json(result ? result.error : null),
    });
    return next();
  });

  ctx.on('tools/result', (exec, result) => {
    record({
      ts: new Date().toISOString(),
      event: 'tools/result',
      name: exec.name,
      callId: exec.callId ?? null,
      isError: result ? result.isError : null,
    });
  });
}