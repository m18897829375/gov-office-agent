import os, re, json, pathlib, sys

# Scan Edge/Chrome Local Storage leveldb for an AutoDL JWT (eyJ... . ... . ...).
cands = []
roots = [
    pathlib.Path(os.environ["LOCALAPPDATA"]) / "Microsoft/Edge/User Data",
    pathlib.Path(os.environ["LOCALAPPDATA"]) / "Google/Chrome/User Data",
]
pat = re.compile(rb"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")
for root in roots:
    if not root.exists():
        continue
    for ldb in root.glob("*/Local Storage/leveldb"):
        for f in list(ldb.glob("*.ldb")) + list(ldb.glob("*.log")):
            try:
                data = f.read_bytes()
            except Exception:
                continue
            for m in pat.finditer(data):
                tok = m.group().decode("ascii", "ignore")
                # keep only tokens that appear close to an autodl key
                start = max(0, m.start() - 200)
                ctx = data[start:m.start()].decode("latin-1", "ignore")
                cands.append((str(f), tok, "autodl" in ctx.lower() or "token" in ctx.lower()))
seen = set()
for path, tok, near in cands:
    if tok in seen:
        continue
    seen.add(tok)
    print(("NEAR " if near else "     ") + tok[:24] + "..." + tok[-12:] + "  len=" + str(len(tok)) + "  " + path)
print("total_tokens=%d" % len(seen))
