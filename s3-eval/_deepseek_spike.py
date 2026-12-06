#!/usr/bin/env python
"""DeepSeek API connectivity / latency spike.

SECURITY: the API key is read ONLY from the DEEPSEEK_API_KEY environment
variable. This script never writes, echoes, or logs the key value.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request

KEY = os.environ.get("DEEPSEEK_API_KEY")
if not KEY:
    print("FATAL: DEEPSEEK_API_KEY not set in environment")
    sys.exit(2)

URL = "https://api.deepseek.com/v1/chat/completions"
MODEL = "deepseek-chat"
PAYLOAD = {
    "model": MODEL,
    "messages": [{"role": "user", "content": "回复OK两字"}],
    "temperature": 0,
}


def call(idx):
    body = json.dumps(PAYLOAD, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        URL,
        data=body,
        headers={
            "Content-Type": "application/json",
            "Authorization": "Bearer " + KEY,
        },
        method="POST",
    )
    t0 = time.time()
    status, raw, err = None, b"", None
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            status, raw = r.status, r.read()
    except urllib.error.HTTPError as e:
        status, raw = e.code, e.read()
    except Exception as e:  # network / timeout
        err = "%s: %s" % (type(e).__name__, e)
    ms = int(round((time.time() - t0) * 1000))

    content = None
    usage = None
    parsed_err = None
    if raw:
        try:
            d = json.loads(raw.decode("utf-8", "replace"))
            if isinstance(d, dict):
                ch = d.get("choices") or []
                if ch:
                    content = (ch[0].get("message") or {}).get("content")
                usage = d.get("usage")
                parsed_err = (d.get("error") or {}).get("message") if isinstance(d.get("error"), dict) else d.get("error")
        except Exception as e:
            parsed_err = "json-decode-failed: %s" % e

    print(
        "call#%d status=%s latency_ms=%d content=%r usage=%s err=%s"
        % (
            idx,
            status,
            ms,
            content,
            json.dumps(usage, ensure_ascii=False) if usage else None,
            parsed_err or err,
        )
    )
    if raw and status != 200:
        print("  raw_body=%r" % raw[:400])
    return ms, status, content


def main():
    print("target=%s model=%s" % (URL, MODEL))
    import ssl

    print("python=%s ssl=%s" % (sys.version.split()[0], ssl.OPENSSL_VERSION))
    results = []
    for i in range(1, 5):
        results.append(call(i))
    first_ok = results[0][1] == 200 and bool(results[0][2])
    print("first_call_ok=%s" % first_ok)
    if first_ok:
        lats = [r[0] for r in results[1:]]
        print(
            "calls_2to4_latency_ms=%s min=%d max=%d avg=%d"
            % (lats, min(lats), max(lats), sum(lats) // len(lats))
        )
    statuses = [r[1] for r in results]
    print("statuses=%s" % statuses)
    return 0 if first_ok else 1


if __name__ == "__main__":
    sys.exit(main())
