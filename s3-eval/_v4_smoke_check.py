# -*- coding: utf-8 -*-
import json, sys
sys.stdout.reconfigure(encoding="utf-8")
BASE = r"C:\Users\ASUS\Desktop\agent开发项目\s3-eval\runs\agent-s3-v4"

for item_id in ("s3-dc-0024", "s3-dc-0025", "s3-dc-0028", "s3-real-0008", "s3-dc-0007", "s3-dc-0020"):
    t = json.load(open(f"{BASE}/{item_id}/trajectory.json", encoding="utf-8"))
    print(f"===== {item_id} run_class={t['run_class']} steps={t['steps']} =====")
    for s in t["trajectory"]:
        if not isinstance(s, dict):
            continue
        tools = [c["name"] for c in s.get("tool_calls", [])]
        extra = {k: v for k, v in s.items()
                 if k not in ("content", "tool_calls", "step", "finish_reason")}
        line = f"  step={s.get('step')} finish={s.get('finish_reason')} tools={tools}"
        if extra:
            line += " " + json.dumps(extra, ensure_ascii=False)[:350]
        print(line)
    # 最终 submit 参数
    for s in reversed(t["trajectory"]):
        if not isinstance(s, dict):
            continue
        hit = False
        for c in s.get("tool_calls", []):
            if c["name"] == "submit_minutes":
                try:
                    a = json.loads(c["args"])
                    print("  FINAL owners:", a.get("owners"))
                    print("  FINAL not_stated:", a.get("not_stated"))
                except Exception:
                    print("  FINAL submit args(截断):", c["args"][:200])
                hit = True
                break
        if hit:
            break
    m = json.load(open(f"{BASE}/{item_id}/meta.json", encoding="utf-8"))
    print("  meta:", json.dumps({k: m[k] for k in
          ("final_chars", "owners_blocked", "ns_conflicts", "ns_unparseable",
           "decision_fixed", "kind", "kind_source", "warns")}, ensure_ascii=False))
