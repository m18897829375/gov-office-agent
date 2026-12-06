#!/bin/bash
# verify_model.sh - WP0 step 3 evidence: per-file name + bytes vs the ModelScope manifest,
# safetensors header parse per shard (proves each shard is a real, complete tensor file),
# and index total_size cross-check.
D=/root/autodl-tmp/models/Qwen3-30B-A3B-2507-AWQ
REPO=cyankiwi/Qwen3-30B-A3B-Instruct-2507-AWQ-4bit
/root/miniconda3/bin/python3 - "$D" "$REPO" <<'PYEOF'
import json, os, struct, sys, urllib.request

dest, repo = sys.argv[1], sys.argv[2]
url = "https://www.modelscope.cn/api/v1/models/%s/repo/files?Revision=master&Root=" % repo
man = json.load(urllib.request.urlopen(url, timeout=60))
files = {f["Path"]: int(f["Size"]) for f in (man.get("Data") or {}).get("Files") or []}

print("manifest_files=%d manifest_total=%d (%.3f GB)"
      % (len(files), sum(files.values()), sum(files.values())/1e9))
print()
print("%-42s %14s %14s %s" % ("file", "manifest", "on_disk", "verdict"))
total_disk = 0
allok = True
for name in sorted(files):
    want = files[name]
    p = os.path.join(dest, name)
    got = os.path.getsize(p) if os.path.exists(p) else -1
    ok = (got == want)
    allok &= ok
    if ok:
        total_disk += got
    print("%-42s %14d %14d %s" % (name, want, got, "OK" if ok else "MISSING/MISMATCH"))

print()
print("TOTAL on disk (matched files) = %d bytes = %.3f GB" % (total_disk, total_disk/1e9))
print()

# safetensors header parse: bytes 0..7 = u64 little-endian header length, then JSON
print("== safetensors header parse per shard ==")
for name in sorted(n for n in files if n.endswith(".safetensors")):
    p = os.path.join(dest, name)
    if not os.path.exists(p):
        print("  %-42s MISSING" % name); allok = False; continue
    with open(p, "rb") as f:
        raw = f.read(8)
        if len(raw) < 8:
            print("  %-42s SHORT header prefix" % name); allok = False; continue
        n = struct.unpack("<Q", raw)[0]
        if n <= 0 or n > 100_000_000:
            print("  %-42s BAD header length %d" % (name, n)); allok = False; continue
        hdr = f.read(n)
    try:
        meta = json.loads(hdr)
    except Exception as e:
        print("  %-42s HEADER_JSON_FAIL %s" % (name, e)); allok = False; continue
    ntensor = len([k for k in meta if k != "__metadata__"])
    dt = (meta.get("__metadata__") or {}).get("format", "?")
    print("  %-42s header=%d B tensors=%d format=%s .. OK" % (name, n, ntensor, dt))

print()
print("== index total_size ==")
idx = os.path.join(dest, "model.safetensors.index.json")
if os.path.exists(idx):
    j = json.load(open(idx))
    ts = j.get("metadata", {}).get("total_size")
    print("index total_size = %s (%.3f GB)" % (ts, (ts or 0)/1e9))
    shards = sorted(set(j.get("weight_map", {}).values()))
    print("index shards = %s" % shards)
    for s in shards:
        p = os.path.join(dest, s)
        print("  %-42s exists=%s size=%s" % (s, os.path.exists(p),
              os.path.getsize(p) if os.path.exists(p) else -1))

print()
print("OVERALL=%s" % ("PASS" if allok else "FAIL"))
PYEOF
echo
echo "== config.json quantization =="
cat "$D/config.json"
echo
echo "== du / df =="
du -sh "$D"
df -h /root/autodl-tmp
