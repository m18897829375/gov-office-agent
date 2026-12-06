# -*- coding: utf-8 -*-
"""Smoke: one E3 judge call + one E4 claim call against item #0 of the v2 set."""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C
import run_e3
import run_e4

ctxs = C.load_contexts()
rec = ctxs[0]
out = C.read_output(rec["run"], rec["id"])
print("item", rec["run"], rec["id"], "| mat_chars", len(rec["materials_text"]), "| out_chars", len(out))

client = C.get_client()
p = run_e3.build_prompt(rec, out)
r = C.call_api(client, run_e3.SYS, p, max_tokens=1600, temperature=0.0)
obj = C.parse_json(r["content"])
print("E3 err=", r["error"], "lat=", r["latency_ms"], "tok=", r["prompt_tokens"], r["completion_tokens"])
print("E3 parsed:", json.dumps(obj, ensure_ascii=False)[:400] if obj else "PARSE_FAIL " + (r["content"] or "")[:200])

claims, raw_n, shrink = C.split_claims(out)
print("claims", len(claims), "raw", raw_n, "shrink", shrink)
if claims:
    r2 = C.call_api(client, run_e4.SYS, run_e4.build_claim_prompt(rec, claims[0]), max_tokens=200, temperature=0.0)
    print("E4 err=", r2["error"], "lat=", r2["latency_ms"], "tok=", r2["prompt_tokens"], r2["completion_tokens"])
    print("E4 parsed:", (r2["content"] or "")[:300])
