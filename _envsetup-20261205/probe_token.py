import base64, json, os, re, pathlib, urllib.request, sys, time

def b64d(s):
    s += "=" * (-len(s) % 4)
    return base64.urlsafe_b64decode(s.encode())

def payload(tok):
    try:
        p = tok.split(".")[1]
        return json.loads(b64d(p))
    except Exception:
        return None

pat = re.compile(rb"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")
root = pathlib.Path(os.environ["LOCALAPPDATA"]) / "Microsoft/Edge/User Data"
toks = set()
for ldb in root.glob("*/Local Storage/leveldb"):
    for f in list(ldb.glob("*.ldb")) + list(ldb.glob("*.log")):
        try:
            data = f.read_bytes()
        except Exception:
            continue
        for m in pat.finditer(data):
            toks.add(m.group().decode("ascii", "ignore"))

now = time.time()
rows = []
for t in toks:
    p = payload(t)
    if not p:
        continue
    exp = p.get("exp")
    if exp and exp < now:
        continue
    keys = ",".join(sorted(p.keys())[:8])
    rows.append((t, exp, keys))
print("live candidates:", len(rows))
for t, exp, keys in rows[:12]:
    print("  exp=%s keys=%s" % (exp, keys))

def probe(tok):
    req = urllib.request.Request("https://www.autodl.com/api/v1/instance?page_index=1&page_size=50",
                                 headers={"Authorization": tok, "User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read(300).decode("utf-8", "ignore")
    except Exception as e:
        return None, str(e)

for t, exp, keys in rows:
    st, body = probe(t)
    ok = st == 200 and ("instance" in body or '"code"' in body)
    print("PROBE st=%s %s exp=%s body=%s" % (st, "OK?" if ok else "no", exp, body[:140].replace("\n", " ")))
