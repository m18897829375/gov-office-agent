// grepjs.mjs <url> <pattern> — fetch url, print unique matches of pattern
const [url, pattern] = process.argv.slice(2);
if (!url || !pattern) { console.log('usage: grepjs.mjs <url> <pattern>'); process.exit(1); }
const UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120.0.0.0 Safari/537.36';
try {
  const res = await fetch(url, { headers: { 'User-Agent': UA, referer: new URL(url).origin } });
  const buf = Buffer.from(await res.arrayBuffer());
  let cs = (res.headers.get('content-type') || '').match(/charset=["']?([\w-]+)/i)?.[1] || 'utf-8';
  if (/gb2312|gbk|gb18030/i.test(cs)) cs = 'gbk';
  const h = new TextDecoder(cs).decode(buf);
  const ms = [...h.matchAll(new RegExp(pattern, 'gi'))].map(m => m[0]);
  const uniq = [...new Set(ms)];
  console.log(`${res.status} bytes=${buf.length} matches=${uniq.length}`);
  console.log(uniq.slice(0, 40).join('\n'));
} catch (e) { console.log('ERR', e.message); }
