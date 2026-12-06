"""Rebuild both environment tables from original clicks and locked independent judgments."""
from collections import Counter,defaultdict
from pathlib import Path
import json
from check_wave import check,distribution

ROOT=Path(__file__).resolve().parents[1]
def read(p):return json.loads(p.read_bytes())
def pair(d):
    def v(k):return "未达" if d[k] is None else f"{d[k]:.2f}"
    return v("p50")+"/"+v("p95")

def gather(label,corpus,path):
    values=[]
    grouped=defaultdict(list)
    for record in read(path)["rows"]:
        grouped[Path(record["wave"]).resolve()].append(record)
    for w,rs in grouped.items():
        checked={r["case"]:r for r in check(w)["rows"]}
        evidence={r["case"]:r for r in read(w/"verified-cases.json")}
        assert len(checked)==len(evidence)==len(rs)
        for r in rs:
            a=checked[r["case"]]; e=evidence[r["case"]]
            assert (a["body"] is None)==(r["body"] is None) and (a["ready"] is None)==(r["ready"] is None)
            assert bool(r["sufficient"])==bool(e["sufficient"])
            values.append(dict(**a,model=label,group=corpus,load=r["load"],sufficient=r["sufficient"],
                pending=e["same_revision_pending"],verdict=r["verdict"],blocked=bool(e["issue_text"]),
                interrupted=e["natural_interruption"],unknown_reason=e.get("generation_error_code"),
                source=str(w/"cases"/r["case"]/"timeline.jsonl")))
    return values

def report(groups):
    rows=[]
    for m,c,p in groups:rows.extend(gather(m,c,p))
    summary=[]
    for model,corpus,_ in groups:
        for n in (5,20):
            for suff in [None,True,False]:
                rr=[r for r in rows if r["model"]==model and r["group"]==corpus and r["load"]==n and (suff is None or r["sufficient"]==suff)]
                metric=dict(model=model,group=corpus,load=n,sufficient=suff,n=len(rr),http=dict(Counter(r["http"] for r in rr)),
                        r1=sum(r["r1"] for r in rr),pending=sum(r["pending"] for r in rr),
                        faithful=sum(r["sufficient"] and r["ready"] is not None and r["verdict"]=="可送审" for r in rr),
                        false_release=sum(r["ready"] is not None and (not r["sufficient"] or r["verdict"]!="可送审") for r in rr),
                        false_block=sum(r["ready"] is None and r["body"] is not None and r["blocked"] and r["sufficient"] and r["verdict"]=="可送审" for r in rr),
                        grounded_not_delivered=sum(r["sufficient"] and r["ready"] is None and r["body"] is not None and not r["blocked"] and r["verdict"]=="可送审" for r in rr),
                        **{k:distribution([r[k] for r in rr]) for k in ("body","visible_body","editable","ready")})
                summary.append(metric)
    return {"rows":rows,"groups":summary}

if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument("index",type=Path,help="array with model, corpus, relative score.json")
    parser.add_argument("destination",type=Path)
    args=parser.parse_args()
    result=report([(a,b,ROOT/c) for a,b,c in read(args.index)])
    args.destination.mkdir(exist_ok=False)
    (args.destination/"ledger.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),"utf8")
    tab=["# 真实工作台同题对照","",
        "保留各自全部提交。实质正文可读核对未滚动视口，同版可送审核对业务校验与送审按钮或待审单。仅成功样本分位数及逐案时间见 ledger.json。","","| 环境 | 题集·并发 | 材料 | 提交 | 首屏可读/加载/编辑 | 可送审/≤180秒/实际待审 | 有据且可送审 | 误放/误拦 | HTTP 失败/504 | 可读全分母 P50/P95 秒 | 可送审全分母 P50/P95 秒 |",
        "|---|---|---|---:|---|---|---:|---|---|---|---|"]
    for g in result["groups"]:
        suf={True:"充分",False:"不足",None:"全部"}[g["sufficient"]]
        h=g["http"];fail=g["n"]-h.get(201,0)
        tab.append(f"|{g['model']}|{g['group']}·{g['load']}|{suf}|{g['n']}|{g['visible_body']['n']}/{g['body']['n']}/{g['editable']['n']}|{g['ready']['n']}/{g['ready']['within180']}/{g['pending']}|{g['faithful']}|{g['false_release']}/{g['false_block']}|{fail}/{h.get(504,0)}|{pair(g['visible_body'])}|{pair(g['ready'])}|")
    (args.destination/"两模型对照.md").write_text("\n".join(tab)+"\n","utf8")
