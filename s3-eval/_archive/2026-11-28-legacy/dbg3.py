import json,sys
sys.stdout.reconfigure(encoding="utf-8")
o=[json.loads(l) for l in open("s3-eval-set-v1.jsonl",encoding="utf-8")][0]
d=o["input"]["documents"][0]
print("title:",d["title"])
print("raw:",o["input"]["raw_chars"],"-> clean:",len(d["text"]))
print("--- 清洗后前 320 字 ---")
print(d["text"][:320])
print("--- 金标 ---")
print(o["expected"]["gold_answer"][:200])
