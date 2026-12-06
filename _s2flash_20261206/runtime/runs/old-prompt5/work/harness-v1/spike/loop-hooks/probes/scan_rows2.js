const fs=require('node:fs');
const f='C:/Users/ASUS/AppData/Local/Programs/DeepSeek Harness/resources/app.asar/dsh/node_modules/@deepseek-ai/dsh-base/cordis.patch.yml';
const lines=fs.readFileSync(f,'utf8').split('\n');
for (let i=0;i<lines.length;i++){
  if (/^\s*- id:\s*agent-loop\s*$/.test(lines[i]) || /^\s*- id:\s*tools\s*$/.test(lines[i]) || /^\s*- id:\s*timeout-policy\s*$/.test(lines[i])) {
    console.log('--- line '+(i+1));
    console.log(lines.slice(i, i+12).join('\n'));
  }
}
