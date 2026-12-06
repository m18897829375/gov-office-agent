import json, sys, collections, pathlib

tag = sys.argv[1] if len(sys.argv) > 1 else "a3-smoke-01"
root = pathlib.Path(r"C:\Users\ASUS\Desktop\agent开发项目\_envsetup-20261202-g1")
events = root / "runs" / f"{tag}.events.jsonl"
state = root / "state" / tag / "tool_state.json"
tool_log = root / "state" / tag / "tool_calls.jsonl"

ev = [json.loads(l) for l in events.read_text(encoding="utf-8").splitlines() if l.strip()]
calls = [e for e in ev if e.get("type") in ("tool_call", "tool_result")]
seq = []
for e in ev:
    if e.get("type") == "tool_call":
        name = e["tool"].replace("mcp__deterministic-lab__", "")
        seq.append(name)
finals = [e for e in ev if e.get("type") == "final"]
usage = [e["usage"] for e in ev if e.get("type") == "status" and e.get("phase") == "step_end"]
tokens = sum(u["totalTokens"] for u in usage)
res = {}
for e in ev:
    if e.get("type") == "tool_result":
        res[e["callId"]] = (e.get("status"), str(e.get("result"))[:160])
errs = [(e["tool"], res.get(e["callId"], ("?", ""))[1]) for e in ev
        if e.get("type") == "tool_call" and res.get(e["callId"], ("", ""))[0] == "error"]

print("events_total=%d  tool_calls=%d  steps=%d  sum_totalTokens=%d" % (len(ev), len(seq), len(usage), tokens))
print("sequence: %s" % " → ".join(seq))

st = json.loads(state.read_text(encoding="utf-8")) if state.exists() else {}
docs = (st.get("results") or {})
print("state_exists=%s finish_ok=%s finish_status=%s failed_docs=%s" % (
    state.exists(), st.get("finish_ok"), st.get("finish_status"), st.get("failed_docs")))
print("docs_written=%d  ids=%s" % (len(docs), sorted(docs)))
for d, v in sorted(docs.items()):
    print("   %s -> %s" % (d, json.dumps(v, ensure_ascii=False)[:160]))

ok_validate = [k for k, v in res.items() if "ok" in v[1]]
print("tool_result_errors=%d" % len(errs))
for t, r in errs:
    print("   ERR %s: %s" % (t, r))

if tool_log.exists():
    lines = [json.loads(l) for l in tool_log.read_text(encoding="utf-8").splitlines() if l.strip()]
    c = collections.Counter(x.get("tool") for x in lines)
    print("tool_log_records=%d  by_tool=%s" % (len(lines), dict(c)))

txt = finals[-1]["text"] if finals else ""
print("final_text[:300]=%s" % txt[:300].replace("\n", " "))
