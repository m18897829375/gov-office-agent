/**
 * Spike answerer: `approval/request` waterfall listener.
 *
 * Answers by PROBE_MODE:
 *   allow   -> 'allowed-once'
 *   reject  -> 'rejected'            (default)
 *   cancel  -> 'cancelled'
 *   garbage -> 'yes-please'          (rogue value; the seam must normalize to 'unavailable')
 *   next    -> next()                (delegate; with no later answerer => 'unavailable')
 *
 * Every request is appended to ANSWERER_PROBE_LOG as one JSON line.
 */
import fs from 'node:fs';

export const name = '@gov/answerer-probe';

export function apply(ctx) {
  const logPath = process.env.ANSWERER_PROBE_LOG;
  const mode = (process.env.PROBE_MODE || 'reject').toLowerCase();

  const record = (payload) => {
    if (!logPath) return;
    try {
      fs.appendFileSync(logPath, JSON.stringify(payload) + '\n', 'utf8');
    } catch {
      /* the probe must never break the approval path */
    }
  };

  record({
    ts: new Date().toISOString(),
    event: 'plugin-mounted',
    mode,
    pid: process.pid,
    cwd: process.cwd(),
  });

  ctx.on('approval/request', (request, next) => {
    const session = request && request.agent ? request.agent.session : undefined;
    const payload = {
      ts: new Date().toISOString(),
      event: 'approval/request',
      mode,
      requestKeys: request ? Object.keys(request) : null,
      toolName: request ? (request.toolName ?? null) : null,
      callId: request ? (request.callId ?? null) : null,
      reason: request ? (request.reason ?? null) : null,
      displayReason: request ? (request.displayReason ?? null) : null,
      hasSignal: Boolean(request && request.signal),
      agentKeys: request && request.agent ? Object.keys(request.agent) : null,
      sessionId: session ? (session.id ?? null) : null,
      sessionKeys: session ? Object.keys(session) : null,
      sessionCwd: session ? (session.cwd ?? null) : null,
      verdict: null,
    };

    if (mode === 'next') {
      payload.verdict = 'next()';
      record(payload);
      return next();
    }

    if (mode === 'hang') {
      // Never settle: does the seam bound an answerer that does not answer?
      payload.verdict = 'hang(never-resolves)';
      record(payload);
      return new Promise(() => {});
    }

    let outcome;
    if (mode === 'allow') outcome = 'allowed-once';
    else if (mode === 'cancel') outcome = 'cancelled';
    else if (mode === 'garbage') outcome = 'yes-please';
    else outcome = 'rejected';

    payload.verdict = outcome;
    record(payload);
    return outcome;
  });
}
