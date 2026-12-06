import re,html,urllib.request,sys
sys.stdout.reconfigure(encoding="utf-8")
UA={"User-Agent":"Mozilla/5.0"}
def get(u):
    r=urllib.request.urlopen(urllib.request.Request(u,headers=UA),timeout=30)
    return r.status,r.read().decode("utf-8","ignore")
u="http://www.heyuan.gov.cn/hyszrzyj/gkmlpt/content/0/646/post_646697.html"
try:
    st,raw=get(u)
    t=re.sub(r"(?is)<(script|style).*?</\1>","",raw)
    t=re.sub(r"(?i)</(p|div|li|h[1-6]|tr)>|<br\s*/?>","\n",t)
    t=re.sub(r"(?s)<[^>]+>","",t); t=html.unescape(t)
    lines=[l.strip() for l in t.splitlines() if l.strip()]
    body="\n".join(lines)
    print("状态",st,"文本",len(body),"字")
    q=[l for l in lines if l.startswith("问题")]
    print("问句行",len(q))
    print("--- 前 500 字 ---"); print(body[:500])
except Exception as e:
    print("ERR",repr(e))
