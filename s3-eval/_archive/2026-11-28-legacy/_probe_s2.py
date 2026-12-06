import json,re,urllib.request,sys,html
sys.stdout.reconfigure(encoding="utf-8")
UA={"User-Agent":"Mozilla/5.0"}
def get(u):
    return urllib.request.urlopen(urllib.request.Request(u,headers=UA),timeout=30).read().decode("utf-8","ignore")
api=("https://sousuo.www.gov.cn/search-gov/data?t=zhengcelibrary_gw&q=%E9%80%9A%E7%9F%A5"
     "&timetype=timeqb&sort=pubtime&sortType=1&p=1&n=5&type=gwyzcwjk")
d=json.loads(get(api))
items=d["searchVO"]["listVO"]
print("API 命中",d["searchVO"]["totalCount"],"条；取",len(items))
for it in items[:3]:
    print("-",it["title"][:40],"|",it.get("pcode"),"|",it.get("puborg"),"|",it["url"])
u=items[0]["url"]
raw=get(u)
t=re.sub(r"(?is)<(script|style).*?</\1>","",raw)
t=re.sub(r"(?i)</(p|div|li|h[1-6]|tr)>|<br\s*/?>","\n",t)
t=re.sub(r"(?s)<[^>]+>","",t); t=html.unescape(t)
lines=[l.strip() for l in t.splitlines() if l.strip()]
body="\n".join(lines)
print("\n正文页字节",len(raw),"文本",len(body),"字")
print("--- 前 400 字 ---"); print(body[:400])
