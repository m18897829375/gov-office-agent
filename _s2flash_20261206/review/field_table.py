"""Write one row for each wave and material stratum; never pool partial or repeated waves."""
from collections import Counter
import json
from pathlib import Path
import sys
from check_wave import check,distribution

BASE=Path(__file__).resolve().parents[1]
def read(p):return json.loads(p.read_bytes())
def ptime(v):return "未达" if v is None else f"{v:.2f}"
def build(index):
    lines=["| 环境/波次 | 材料 | 提交 | HTTP 失败/504 | 可读/加载/编辑 | 送审/180秒内/实际待审 | 有据且可送审 | 误放/误拦 | 可读 P50/P95 秒 | 送审 P50/P95 秒 |",
           "|---|---|---:|---|---|---|---:|---|---|---|"]
    quality={}
    for score in index.get("scores",[]):
        for row in read(BASE/score)["rows"]:
            quality[(Path(row["wave"]).resolve(),row["case"])]=row["verdict"]
    for name,rel in index["waves"]:
        wave=(BASE/rel).resolve()
        verified=read(wave/"verified-cases.json")
        actual={r["case"]:r for r in check(wave)["rows"]}
        assert len(verified)==len(actual)
        for criteria,label in [(None,"全部"),(True,"充分"),(False,"不足")]:
            rows=[r for r in verified if criteria is None or r["sufficient"]==criteria]
            if not rows:continue
            visibly=[];ready=[];q=Counter();judged=0
            for r in rows:
                a=actual[r["case"]]
                assert r["operation_bound"] and r["http_status"]==a["http"]
                for k,e in [("body","body"),("editable","editable"),("ready","ready")]:
                    if a[e] is not None:assert r[k+"_s"] is not None and abs(a[e]-r[k+"_s"])<.002
                verdict=quality.get((wave,r["case"]))
                if verdict is not None:
                    judged+=1
                    q["faithful_ready"]+=int(verdict=="可送审" and r["sufficient"] and a["ready"] is not None)
                    q["false_release"]+=int((verdict!="可送审" or not r["sufficient"]) and a["ready"] is not None)
                    q["false_block"]+=int(verdict=="可送审" and r["sufficient"] and a["body"] is not None and a["ready"] is None and bool(r["issue_text"]))
                visibly.append(a["visible_body"]);ready.append(a["ready"])
            vis=distribution(visibly);rd=distribution(ready)
            failure=sum(r["http_status"]!=201 for r in rows);timeout=sum(r["http_status"]==504 for r in rows)
            body=sum(r["body_s"] is not None for r in rows);edit=sum(r["editable_s"] is not None for r in rows)
            pending=sum(bool(r["same_revision_pending"]) for r in rows)
            fready=str(q["faithful_ready"]) if judged==len(rows) else "未单列盲评"
            errors=f"{q['false_release']}/{q['false_block']}" if judged==len(rows) else "未单列盲评"
            lines.append(f"|{name}|{label}|{len(rows)}|{failure}/{timeout}|{vis['n']}/{body}/{edit}|{rd['n']}/{rd['within180']}/{pending}|{fready}|{errors}|{ptime(vis['p50'])}/{ptime(vis['p95'])}|{ptime(rd['p50'])}/{ptime(rd['p95'])}|")
    return "\n".join(lines)
if __name__=="__main__":print(build(read(Path(sys.argv[1]))))
