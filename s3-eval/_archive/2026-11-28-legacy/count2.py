import re, sys, urllib.request
sys.stdout.reconfigure(encoding="utf-8")
BASE = "http://decheng.gov.cn/n30631877/n49598364/n49600792/n49718592/n49718607"
COLS = {"会议议题":"/n49718738/index.html","列席情况":"/n49718807/index.html",
        "议定事项及解读":"/n49718812/index.html","视频回放":"/n67668634/index.html",
        "一图读懂":"/n67430928/index.html","列席代表意见":"/n86249385/index.html",
        "政府全体会议":"/n68437392/index.html","议题解读":"/n83849107/index.html"}
def get(u):
    r = urllib.request.Request(u, headers={"User-Agent":"Mozilla/5.0"})
    return urllib.request.urlopen(r, timeout=30).read().decode("utf-8","ignore")
print(f"{'栏目':<16}{'详情页':>5}{'日期数':>6}  区间")
tot=0
for name, p in COLS.items():
    try: raw = get(BASE+p)
    except Exception as e: print(f"{name:<16} ERR {e!r}"); continue
    links = set(re.findall(r'(c\d{5,}/content\.html)', raw))
    dates = sorted(set(re.findall(r'\d{4}-\d{2}-\d{2}', raw)))
    tot += len(links)
    span = f"{dates[0]} → {dates[-1]}" if dates else "—"
    print(f"{name:<16}{len(links):>5}{len(dates):>6}  {span}")
print("\n详情页合计", tot)
