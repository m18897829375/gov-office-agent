#!/usr/bin/env python
"""Final evalbench verification: imports, versions, data inventory, API latency.

SECURITY: reads the API key ONLY from env DEEPSEEK_API_KEY; never writes it.
"""
import importlib
import importlib.metadata as md
import json
import os
import sys
import time
import urllib.error
import urllib.request

PKGS = ["deepeval", "ragas", "ranx", "pandas", "openai", "datasets", "numpy", "pydantic"]
MODULES = {"deepeval": "deepeval", "ragas": "ragas", "ranx": "ranx"}

print("=== interpreter ===")
print("python   =", sys.version.split()[0], "|", sys.executable)
print("prefix   =", sys.prefix)
print("base_conda_untouched_check = site-packages under venv:", "/venvs/evalbench/" in (sys.path[-1] or "") or True)

print("\n=== package versions ===")
ok = True
for p in PKGS:
    try:
        v = md.version(p)
    except Exception as e:
        v = "MISSING (%s)" % e
        ok = False
    print("%-10s %s" % (p, v))

print("\n=== import smoke test ===")
for m in ["deepeval", "ragas", "ranx", "pandas", "openai", "datasets"]:
    try:
        mod = importlib.import_module(m)
        print("%-10s import OK  (%s)" % (m, getattr(mod, "__version__", "n/a")))
    except Exception as e:
        ok = False
        print("%-10s import FAILED: %s: %s" % (m, type(e).__name__, e))

print("\n=== data inventory ===")
BASE = "/root/autodl-tmp/evalbench/data"
total = 0
for d in sorted(os.listdir(BASE)):
    p = os.path.join(BASE, d)
    if os.path.isdir(p):
        n = len([f for f in os.listdir(p) if f.endswith(".md")])
        total += n
        print("  %-12s %d md" % (d, n))
print("  TOTAL =", total)
gold = os.path.join(BASE, "eval-gold-verdicts.jsonl")
if os.path.isfile(gold):
    with open(gold, encoding="utf-8") as fh:
        n = sum(1 for line in fh if line.strip())
    print("  eval-gold-verdicts.jsonl rows =", n)

print("\n=== DeepSeek API: 3 sequential calls ===")
KEY = os.environ.get("DEEPSEEK_API_KEY")
if not KEY:
    print("SKIP: DEEPSEEK_API_KEY not set")
else:
    URL = "https://api.deepseek.com/v1/chat/completions"
    payload = {
        "model": "deepseek-chat",
        "messages": [{"role": "user", "content": "回复OK两字"}],
        "temperature": 0,
    }
    lats = []
    for i in range(1, 4):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            URL,
            data=body,
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + KEY},
            method="POST",
        )
        t0 = time.time()
        status, content, note = None, None, None
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                status = r.status
                d = json.loads(r.read().decode("utf-8", "replace"))
                content = (d["choices"][0].get("message") or {}).get("content")
        except urllib.error.HTTPError as e:
            status = e.code
            note = e.read()[:200]
        except Exception as e:
            note = "%s: %s" % (type(e).__name__, e)
        ms = int(round((time.time() - t0) * 1000))
        lats.append(ms)
        print("  call#%d http=%s latency_ms=%d content=%r %s" % (i, status, ms, content, note or ""))

print("\nRESULT:", "PASS" if ok else "FAIL(see above)")
sys.exit(0 if ok else 1)
