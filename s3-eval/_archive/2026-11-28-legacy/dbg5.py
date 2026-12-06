import json,sys
sys.stdout.reconfigure(encoding="utf-8")
rows=[json.loads(l) for l in open("pairs-decheng.jsonl",encoding="utf-8")]
print("总",len(rows))
p=rows[0]
print("id",p["pair_id"],"materials",p["materials_in_topic"])
print("--- input 前260 ---"); print(p["input_text"][:260])
print("--- gold 前200 ---"); print(p["gold_text"][:200])
# 按 gold 去重统计
from collections import Counter
c=Counter(r["gold_text"] for r in rows)
print("\n唯一 gold",len(c),"  重复度最高",c.most_common(1)[0][1])
