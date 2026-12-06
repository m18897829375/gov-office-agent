const fs=require('node:fs');
const base='C:/Users/ASUS/AppData/Local/Programs/DeepSeek Harness/resources/app.asar/dsh/node_modules/@deepseek-ai';
const pkgs=['dsh-tool-fs','dsh-tool-fs-search','dsh-tool-todo','dsh-tool-pwsh','dsh-tool-web','dsh-tool-skill','dsh-tool-working-directory'];
for(const p of pkgs){
  const f=base+'/'+p+'/lib/index.js';
  let t; try{t=fs.readFileSync(f,'utf8')}catch(e){console.log(p,'ERR');continue}
  const hits=[...t.matchAll(/isConcurrencySafe/g)].length;
  const snippet=(t.match(/isConcurrencySafe[^,;]{0,120}/)||[''])[0];
  console.log(p.padEnd(30), 'occurrences='+hits, snippet.replace(/\s+/g,' ').slice(0,110));
}
