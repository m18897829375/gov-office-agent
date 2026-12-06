import json,sys,collections
sys.stdout.reconfigure(encoding="utf-8")
rows=[json.loads(l) for l in open("s3-eval-set-v1.jsonl",encoding="utf-8") if l.strip()]
print("条数",len(rows))
print("会议数",len({r["provenance"]["meeting_no"]+r["provenance"]["meeting_date"] for r in rows}))
print("难度",dict(collections.Counter(r["difficulty"] for r in rows)))
print("split",dict(collections.Counter(r["split"] for r in rows)))
print("空文本",sum(1 for r in rows if len(r["input"]["documents"][0]["text"])<200))
print("real_level",set(r["real_level"] for r in rows))
lens=[len(r["input"]["documents"][0]["text"]) for r in rows]
print("输入字数 min/med/max", min(lens), sorted(lens)[len(lens)//2], max(lens))
print("金标字数 min/med/max", min(len(r["expected"]["gold_answer"]) for r in rows),
      sorted(len(r["expected"]["gold_answer"]) for r in rows)[10],
      max(len(r["expected"]["gold_answer"]) for r in rows))
print("全部带两个URL:", all(r["provenance"]["meeting_url"] and r["provenance"]["input_url"] for r in rows))
