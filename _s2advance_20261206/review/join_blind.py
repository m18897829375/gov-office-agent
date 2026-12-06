"""Join the saved independent document judgments to frontend, revision and validation evidence."""
from pathlib import Path
import json
import csv
import sys
from collections import Counter
REVIEW=Path(__file__).resolve().parent
def read(p):return json.loads(p.read_bytes())

def collect():
    rows=[]
    for folder in [REVIEW/"live-five-blind",REVIEW/"live-twenty-blind"]:
        judgments={r["id"]:r for r in csv.DictReader((folder/"judgments.tsv").read_text(encoding="utf-8-sig").splitlines(),delimiter="\t")}
        key=read(folder/"key.json")
        assert len(judgments)==len(key)==len(set(k["id"] for k in key))
        for k in key:
            path=Path(k["path"])
            wave=path.parents[1]
            r=next(row for row in read(wave/"verified-cases.json") if row["case"]==path.name)
            j=judgments[k["id"]]
            assert j["decision"] in {"outside","supported","insufficient","uncertain","no_body"}
            known=r["body_s"] is not None
            assert known==(j["decision"]!="no_body")
            if known:assert r["sufficient"]==(j["decision"]!="insufficient")
            ready=r["ready_s"] is not None
            pending=r["same_revision_pending"]
            label=j["decision"]
            issues=r.get("issue_text") or []
            if ready and label in {"outside","insufficient"}:verdict="false_release"
            elif not ready and label=="supported" and issues:verdict="supported_with_validation_issues"
            elif not ready and label=="supported":verdict="supported_not_delivered_for_review"
            elif label=="uncertain":verdict="unresolved"
            elif not known:verdict="no_body"
            else:verdict="consistent"
            rows.append(dict(wave=wave.name,case=r["case"],blind_id=k["id"],decision=label,reason=j["reason"],
                    verdict=verdict,ready=ready,same_pending=pending,sufficient=r["sufficient"],
                    validation_issues=issues,revision=r["first_revision"],path=k["path"]))
    return rows
if __name__=="__main__":
    rows=collect()
    print(json.dumps({"rows":rows,"groups":{w:dict(Counter(r["verdict"] for r in rows if r["wave"]==w)) for w in sorted({r["wave"] for r in rows})}},ensure_ascii=False,indent=2))
