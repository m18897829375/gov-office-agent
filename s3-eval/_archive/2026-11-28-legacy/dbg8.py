import json,sys
sys.stdout.reconfigure(encoding="utf-8")
for pid in ["s3-dc-0004","s3-dc-0014","s3-real-0016"]:
    t=json.load(open(f"runs/agent-s3-v1/{pid}/trajectory.json",encoding="utf-8"))
    print("="*60); print(pid,"steps",t["steps"],"checks",t["checks"],"final_len",len(t["final"]))
    for s in t["trajectory"]:
        tc=s.get("tool_calls") or []
        names=[c["name"] for c in tc]
        print(f"  step{s.get('step')} calls={names} content={(s.get('content') or '')[:60]!r}")
