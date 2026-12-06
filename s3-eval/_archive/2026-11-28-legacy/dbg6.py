import json,re,sys
sys.stdout.reconfigure(encoding="utf-8")
ORG = re.compile(r"[\u4e00-\u9fa5]{2,8}(?:局|委员会|办公室|中心|大队|分局|院)")
items={i["id"]:i for i in (json.loads(l) for l in open("s3-eval-set-v1.jsonl",encoding="utf-8"))}
for pid in ["s3-real-0002","s3-real-0011","s3-real-0016"]:
    it=items[pid]
    gold=it["expected"]["gold_answer"]
    out=open(f"runs/agent-s3-v1/{pid}/output.md",encoding="utf-8").read().strip()
    print("="*66); print(pid,it["difficulty"])
    print("gold orgs:",sorted(set(ORG.findall(gold))))
    print("out  orgs:",sorted(set(ORG.findall(out))))
    print("gold 首句:",gold[:120].replace("\n"," "))
    print("out  首句:",out[:120].replace("\n"," ") if out else "(空)")
