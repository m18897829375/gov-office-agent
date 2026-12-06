const fs = require('node:fs');
const roots = [
  'C:/Users/ASUS/AppData/Local/Programs/DeepSeek Harness/resources/app.asar/dsh/node_modules/@deepseek-ai',
  'C:/Users/ASUS/AppData/Local/Programs/DeepSeek Harness/resources/app.asar/node_modules/@deepseek-ai',
];
for (const r of roots) {
  console.log('ROOT', r);
  let names = [];
  try { names = fs.readdirSync(r); } catch (e) { console.log('  ERR', e.message); continue; }
  const hit = names.filter(n => /hook|loop|timeout|repeat|approval|permission|sandbox/.test(n));
  console.log('  total packages:', names.length);
  console.log('  relevant:', hit.join(', '));
}
