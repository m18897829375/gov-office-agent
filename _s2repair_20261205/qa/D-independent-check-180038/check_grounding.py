from pathlib import Path
import sys,json
p=Path(__file__).resolve().parent;code=p.parents[1]/"D/harness-v1"
sys.path[:0]=[str(code/"tests"),str(code),str(code/"src")]
from test_notice_first_draft import notice,validate
rows=[]
for kind in ("通知","请示","报告"):
 for case,basis_title,txt,body,ok in [
 ("自行引用","归档办法","第三条 按索引整理。","请整理资料。",True),
 ("明确转引","交办单","请依据《归档办法》第三条规定办理。","请整理资料。",True),
 ("无据","交办单","请整理资料。","请整理资料。",False),
 ("否定","交办单","本次不得依据《归档办法》第三条办理。","请整理资料。",False),
 ("废止","归档办法","第三条 按索引整理。本办法已废止。","请整理资料。",False),
 ("体例","交办单","本文仅供体例参考。请根据《归档办法》第三条规定办理。","请整理资料。",False),
 ("无据新增巡查","归档办法","第三条 按索引整理。未安排巡查。","请开展巡查。",False),
 ("保留否定","归档办法","第三条 按索引整理。未安排巡查。","未安排巡查。",True)]:
  d=notice();d["doc_type"]=kind;d["elements"]["basis"]=["《归档办法》第三条"];d["references"]=[{"doc_id":"proof","title":basis_title,"text":txt}]
  r=validate(d,body);row={"doc_type":kind,"case":case,"expected":ok,"observed":r["validation"]["ok"],"evidence":r.get("basis_evidence"),"issues":r["validation"]["issues"]};rows.append(row)
(p/"independent-grounding.json").write_text(json.dumps(rows,indent=2,ensure_ascii=False),encoding="utf8")
print(sum(x["observed"]==x["expected"] for x in rows),"/",len(rows))
for x in rows:
 if x["observed"]!=x["expected"]: print(x)
