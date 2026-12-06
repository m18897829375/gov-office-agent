// scan.mjs <url> [keywordRegex] — print script srcs and lines matching keyword
const [url, kw = 'dataproxy|columnid|startrecord|jpage|interface'] = process.argv.slice(2);
const UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120.0.0.0 Safari/537.36';
const res = await fetch(url, { headers: { 'User-Agent': UA } });
const buf = Buffer.from(await res.arrayBuffer());
let cs = (res.headers.get('content-type') || '').match(/charset=["']?([\w-]+)/i)?.[1] || 'utf-8';
if (/gb2312|gbk|gb18030/i.test(cs)) cs = 'gbk';
const h = new TextDecoder(cs).decode(buf);
console.log(`=== ${res.status} bytes=${buf.length} ===`);
const lines = h.split('\n');
const hits = lines.filter(l => new RegExp(kw, 'i').test(l)).map(l => l.trim().slice(0, 240));
console.log('HITS:', hits.length);
console.log(hits.slice(0, 10).join('\n---\n'));
const srcs = [...h.matchAll(/<script[^>]*src=["']([^"']+)["']/gi)].map(m => m[1]);
console.log('SCRIPTS:', srcs.join(' | '));
