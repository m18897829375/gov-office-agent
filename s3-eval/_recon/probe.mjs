// probe.mjs — minimal recon fetcher
// usage: node probe.mjs <url> [links|text|both] [filterRegex] [maxItems] [textChars]
const [url, mode = 'both', filter = '', maxItems = '30', textChars = '2000'] = process.argv.slice(2);
if (!url) { console.log('no url'); process.exit(1); }

const UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36';

function decode(buf, ct) {
  let cs = (ct || '').match(/charset=["']?([\w-]+)/i)?.[1];
  if (!cs) {
    const head = buf.toString('latin1', 0, Math.min(3000, buf.length));
    cs = head.match(/charset=["']?([\w-]+)/i)?.[1];
  }
  cs = (cs || 'utf-8').toLowerCase();
  if (cs === 'gb2312' || cs === 'gbk' || cs === 'gb18030') cs = 'gbk';
  try { return new TextDecoder(cs).decode(buf); }
  catch { return new TextDecoder('utf-8').decode(buf); }
}

function strip(html) {
  let b = html
    .replace(/<script[\s\S]*?<\/script>/gi, ' ')
    .replace(/<style[\s\S]*?<\/style>/gi, ' ')
    .replace(/<!--[\s\S]*?-->/g, ' ')
    .replace(/<br\s*\/?>/gi, '\n')
    .replace(/<\/(p|div|li|tr|h1|h2|h3|h4|td|span|section)>/gi, '\n')
    .replace(/<[^>]+>/g, ' ')
    .replace(/&nbsp;/g, ' ').replace(/&amp;/g, '&').replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&quot;/g, '"').replace(/&#\d+;/g, ' ');
  return b.split('\n').map(s => s.replace(/[ \t\u00a0]+/g, ' ').trim()).filter(s => s.length > 1).join('\n');
}

const t0 = Date.now();
let res, buf;
try {
  res = await fetch(url, { headers: { 'User-Agent': UA, 'Accept-Language': 'zh-CN,zh;q=0.9' }, redirect: 'follow' });
  buf = Buffer.from(await res.arrayBuffer());
} catch (e) {
  console.log('FETCHERR:', e.message || e);
  process.exit(1);
}
const html = decode(buf, res.headers.get('content-type'));
console.log(`=== HTTP ${res.status} | bytes=${buf.length} | final=${res.url} | ${Date.now() - t0}ms ===`);
console.log('CT:', res.headers.get('content-type'));

if (/^image\/|^video\/|^application\/pdf/i.test(res.headers.get('content-type') || '')) {
  console.log('BINARY OK (not parsed)');
  process.exit(0);
}

const tm = html.match(/<title[^>]*>([\s\S]*?)<\/title>/i);
if (tm) console.log('TITLE:', tm[1].replace(/\s+/g, ' ').trim());

const re = /<a\b[^>]*href\s*=\s*["']?([^"'\s>]+)["']?[^>]*>([\s\S]*?)<\/a>/gi;
const seen = new Set();
const out = [];
let m;
while ((m = re.exec(html))) {
  const href = m[1];
  if (filter && !new RegExp(filter, 'i').test(href)) continue;
  const label = m[2].replace(/<[^>]+>/g, '').replace(/\s+/g, ' ').trim().slice(0, 110);
  const key = href + '|' + label;
  if (seen.has(key)) continue;
  seen.add(key);
  out.push(`[${out.length}] ${label} :: ${href}`);
  if (out.length >= Number(maxItems)) break;
}
if (mode === 'links' || mode === 'both') {
  console.log(`--- LINKS (filter=${filter || 'none'}) found=${out.length} ---`);
  console.log(out.length ? out.join('\n') : '(none)');
}
if (mode === 'text' || mode === 'both') {
  const txt = strip(html);
  const n = Number(textChars);
  console.log('--- TEXT ---');
  console.log(txt.length > n ? txt.slice(0, n) + `\n...[TRUNC total=${txt.length}]` : txt);
}
