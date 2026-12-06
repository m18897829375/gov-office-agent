import sys,re
sys.stdout.reconfigure(encoding="utf-8")
import ay_collect as A
raw=A.get("http://www.daiyue.gov.cn/art/2026/8/17/art_267174_1121.html")
txt=A.body_text(raw)
print("正文长度",len(txt))
print(txt[:1600])
print("\n===== topics =====")
d=A.parse_meeting(raw)
for t in d["topics"]:
    print(f"[{t['no']}] {t['title'][:60]}  |  text {len(t['text'])} 字")
