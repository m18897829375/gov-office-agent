import json,sys
sys.stdout.reconfigure(encoding="utf-8")
rows=[json.loads(l) for l in open("pairs.jsonl",encoding="utf-8") if l.strip()]
for pid in ["ay-2026年第四次-1","ay-2025年第十四次-1","ay-2025年第二次-1"]:
    r=next(x for x in rows if x["pair_id"]==pid)
    print("="*70)
    print(pid,"score",r["match_score"],r["meeting_date"])
    print("议题:",r["topic_title"])
    print("输入:",r["input_title"])
    print("金标:",r["gold_text"][:300].replace("\n"," "))
    print("输入正文:",r["input_text"][:300].replace("\n"," "))
