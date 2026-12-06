import json,sys,re
sys.stdout.reconfigure(encoding="utf-8")
rows=[json.loads(l) for l in open("agent-score-v2.jsonl",encoding="utf-8")]
bad=[r for r in rows if len(r["r5_ghost_orgs"])>0]
print("有编造单位条目:",len(bad),"合计",sum(len(r["r5_ghost_orgs"]) for r in bad))
for r in bad[:6]:
    print(f"  {r['id']} steps={r['steps']} checks={r['checks']} chars={r['out_chars']} ghost={len(r['r5_ghost_orgs'])}")
r=next(x for x in rows if x["id"]=="s3-dc-0012")
print("\n=== s3-dc-0012 编造样例 ===")
print("ghost orgs:", r["r5_ghost_orgs"][:12])
out=open("runs/agent-s3-v1/s3-dc-0012/output.md",encoding="utf-8").read()
print("输出前 300 字:", out[:300].replace("\n"," "))
print("\n轨迹首步:", json.load(open("runs/agent-s3-v1/s3-dc-0012/trajectory.json",encoding="utf-8"))["trajectory"][0])
