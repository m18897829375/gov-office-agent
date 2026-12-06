import json
from pathlib import Path
run = Path(r"runs/e2e/e199-dsh/e199-dsh-01")
s = json.loads((run/"summary.json").read_text(encoding="utf-8"))
print("result", s["result"], "duration_s", s["duration_s"], "engine", s["engine"], "mock", s["mock"])
sess = s["dsh"]["sessions"]
for x in sess:
    print("SESSION", x["run_label"], x["scenario"], x["stage"], "exit", x["exit_code"], "events", x["events"], "tools", x["tool_calls"], "elapsed", x["elapsed_s"])
print("events_total", s["dsh"]["events_total"], "tool_calls_total", s["dsh"]["tool_calls_total"])
print("counts", json.dumps(s["counts"], ensure_ascii=False))
print("tasks", json.dumps({k: {"task_id": v["task_id"], "state": v["state"], "revisions": len(v.get("revisions") or [])} for k,v in s["tasks"].items()}, ensure_ascii=False))
print("assertions:")
for a in s["assertions"]:
    print(" ", a["id"], a["name"], a["ok"])
print("--- assertion 3 detail ---")
print(json.dumps(s["assertions"][2]["detail"], ensure_ascii=False)[:800])
print("--- assertion 4 detail ---")
print(json.dumps(s["assertions"][3]["detail"], ensure_ascii=False)[:600])
print("--- assertion 5 detail ---")
print(json.dumps(s["assertions"][4]["detail"], ensure_ascii=False)[:600])
