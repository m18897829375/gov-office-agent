"""Build a same-instance, all-arrivals table. Never pool timings across 21641 and 39924."""
from pathlib import Path
import json,sys,collections,statistics
from dayaudit import stats
def f(x):return "未达" if x is None else f"{x:.2f}"
def m(x):return f'{x["observed"]}，{f(x["all50"])}/{f(x["all95"])}'
def main(snapshot):
 load=lambda n:json.loads((snapshot/n).read_text(encoding="utf8"));j=load("same-day-pairs.json");rs=list(map(json.loads,(snapshot/"ledger.jsonl").read_text(encoding="utf8").splitlines()))
 hdr=["|负载与版本|提交|HTTP 201/502/504|HTTP响应|HTTP有稿|前台首屏|可编辑|前台可送审|后台可送审|180秒内前台/后台可送审|首屏r1|","|---|---:|---|---|---|---|---|---|---|---|---:|"]
 def table(groups):
  rows=hdr.copy()
  for k,x in groups:
   vals=[k,str(x["submitted"]),"/".join(str(x["http_status"].get(c,0)) for c in ["201","502","504"]),*[m(x[t]) for t in ("http","http_draft","body","editable","ready","backend")],f'{x["ready"]["within_180"]}/{x["backend"]["within_180"]}',str(x["first_r1"])]
   rows.append("|"+"|".join(vals)+"|")
  return rows
 eligible=[r for r in rs if r.get("submitted_ms") is not None and r.get("completed_wave")];cats=collections.defaultdict(list)
 for r in eligible:cats[r["cell"].rsplit("-",2)[0]].append(r)
 s=stats(eligible);main=table([(f'{k} {v}',x) for k,vs in j["four_way"].items() if k.startswith("main-") for v,x in vs.items()])
 lines=["### E{ID}：S2工作台异日换机桥接与续跑结果（2026-12-06）","",f"截至快照，当前实例完成{len(eligible)}次，按组为"+ "、".join(f"{k} {len(v)}" for k,v in sorted(cats.items()))+"。昨日E231的300次及其诊断、金丝雀沿用原档；今天的校准和桥接在冻结1080份之外。","", "同日相同输入、文种、序位、波次和到达形态完全一致的四版主比较；第二轮20路A/B/C采用新实例同题桥接，D为原清单续跑。表格中的‘份数，P50/P95’采用全部提交的最近秩，缺失排在已观察值之后，以真实浏览器提交时点为起点。HTTP响应包括错误响应；HTTP有稿需要成功响应含正文，前台正文/按钮以及后台程序通过另按原生会话回执、版本原文、磁盘与库摘要复核。",*main]
 if any(k.startswith("diagnostic") for k in j["four_way"]):
  lines.extend(["","材料诊断专题同题配对",*table([(f'{k} {v}',x) for k,vs in j["four_way"].items() if k.startswith("diagnostic") for v,x in vs.items()])])
 lines.extend(["","历史资料/合成要素及所用版本随冻结清单留存。人工修改率和审批轮数没有实际人审依据。"])
 (snapshot/"daily-draft.md").write_text("\n".join(lines)+"\n",encoding="utf8")
if __name__=="__main__":main(Path(sys.argv[1]))
