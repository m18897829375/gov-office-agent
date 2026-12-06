const fs = require('node:fs');
const base = 'C:/Users/ASUS/AppData/Local/Programs/DeepSeek Harness/resources/app.asar/dsh/node_modules/@deepseek-ai';
const files = ['dsh-base/cordis.patch.yml', 'dsh-headless/cordis.patch.yml'];
for (const f of files) {
  console.log('==== ' + f);
  let t;
  try { t = fs.readFileSync(base + '/' + f, 'utf8'); } catch (e) { console.log('ERR', e.message); continue; }
  const lines = t.split('\n');
  let cur = null;
  for (const ln of lines) {
    const m = ln.match(/^\s*- id:\s*(\S+)/);
    if (m) { cur = m[1]; continue; }
    const n = ln.match(/^\s*name:\s*'?([^'\s]+)'?/);
    if (n && cur) {
      if (/agent-loop|tool|hook|sandbox|approval|permission|repeat|timeout|session|goal|plan/.test(cur + ' ' + n[1])) {
        console.log('  ' + cur.padEnd(38) + n[1]);
      }
      cur = null;
    }
  }
}
