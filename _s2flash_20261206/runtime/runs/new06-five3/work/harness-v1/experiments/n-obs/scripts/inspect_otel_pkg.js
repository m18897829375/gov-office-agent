// T25: 用 Electron 的 asar-aware fs 静态核对 DSH 遥测包是 logs 还是 traces。
// 运行：ELECTRON_RUN_AS_NODE=1 "<DeepSeek Harness.exe>" scripts\inspect_otel_pkg.js
const fs = require('fs');
const P = 'C:/Users/ASUS/AppData/Local/Programs/DeepSeek Harness/resources/app.asar/dsh/node_modules/@deepseek-ai';
const files = [
  P + '/dsh-session-telemetry-otel/lib/index.js',
  P + '/dsh-otel/lib/index.js',
  P + '/dsh-session-telemetry/lib/index.js',
];
const pats = [
  'LoggerProvider', 'TracerProvider', 'OTLPLogExporter', 'OTLPTraceExporter',
  'BatchLogRecordProcessor', 'SpanProcessor', 'startSpan', 'startActiveSpan',
  '/v1/logs', '/v1/traces', 'createEventReporter', 'createSessionLogReporter',
];
for (const f of files) {
  let t;
  try { t = fs.readFileSync(f, 'utf8'); } catch (e) { console.log('MISSING', f, e.message); continue; }
  console.log('=== ' + f.split('/@deepseek-ai/')[1] + ' (' + t.length + ' bytes) ===');
  for (const p of pats) {
    const n = (t.match(new RegExp(p, 'g')) || []).length;
    console.log('  ' + p + ' = ' + n);
  }
  const lines = t.split('\n');
  for (let i = 0; i < lines.length; i++) {
    if (/LoggerProvider|TracerProvider|OTLPLogExporter|OTLPTraceExporter|BatchLogRecordProcessor/.test(lines[i])) {
      console.log('  L' + (i + 1) + ': ' + lines[i].trim().slice(0, 180));
    }
  }
}
