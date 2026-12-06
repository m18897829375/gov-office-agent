import json,re,sys
sys.stdout.reconfigure(encoding="utf-8")
P="s2-eval-set-v1.jsonl"
rows=[json.loads(l) for l in open(P,encoding="utf-8") if l.strip()]
n=0
for r in rows:
    if r.get("origin")!="local-gov-openinfo": continue
    ctx=r["input"]["context"]
    # 事由已在 query 的标题里，context 不再重复，避免与正文重合
    new=re.sub(r"^- 请示事项：[^\n]*\n", "- 请示事项：即标题所载事由，不再另述\n", ctx, flags=re.M)
    if new!=ctx:
        r["input"]["context"]=new; n+=1
open(P,"w",encoding="utf-8").write("\n".join(json.dumps(r,ensure_ascii=False) for r in rows)+"\n")
print("改写",n,"条")

def norm(s): return re.sub(r"\s+","",s or "")
def grams(s,k=8):
    s=norm(s); return {s[i:i+k] for i in range(max(0,len(s)-k+1))}
def lcs(a,b):
    a,b=norm(a),norm(b); best=0; prev=[0]*(len(b)+1)
    for i in range(1,len(a)+1):
        cur=[0]*(len(b)+1)
        for j in range(1,len(b)+1):
            if a[i-1]==b[j-1]:
                cur[j]=prev[j-1]+1; best=max(best,cur[j])
        prev=cur
    return best
res=[]
for r in rows:
    g,c=grams(r["expected"]["gold_answer"]),grams(r["input"]["context"])
    res.append((len(c&g)/len(g) if g else 0, lcs(r["input"]["context"],r["expected"]["gold_answer"]), r["id"]))
res.sort(reverse=True)
print("全量 ÷gold 最高 5:")
for o,l,i in res[:5]: print(f"  {i}  ÷gold={o:.2%}  LCS={l}")
print("超 5%:",sum(1 for o,_,_ in res if o>0.05),"/",len(res))
print("LCS>20:",sum(1 for _,l,_ in res if l>20))
