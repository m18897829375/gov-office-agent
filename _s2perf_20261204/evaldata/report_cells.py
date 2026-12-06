"""Build one-unit-per-cell independent report; baseline hardware and route metadata stay separate."""
import csv
import json
from pathlib import Path
root=Path(__file__).resolve().parent
def main():
    rows=[]
    for path in sorted((root/"audited").glob("*.json")):
        report=json.loads(path.read_text(encoding="utf-8-sig"))
        name=report["cell"]; stats=report["metrics"]
        mf=root.parent/"runner"/(name+".manifest.json")
        meta=json.loads(mf.read_text(encoding="utf-8-sig")) if mf.exists() else {}
        if not isinstance(meta,dict):meta={"split":"public-adapter-v1"}
        out={"cell":name,"cohort":meta.get("split"),"registered_at":meta.get("at"),"first_submission":min(o["submitted_at"] for o in report["outcomes"]),"last_observed":max(o["observation_end"] for o in report["outcomes"]),"source_manifest":report["manifest"],"independent_evidence":path.relative_to(root.parent).as_posix()}
        for k,v in stats.items():
            if k in ("issues","http"):v=json.dumps(v,ensure_ascii=False)
            out[k]=v
        rows.append(out)
    if rows:
        with (root/"cell-comparison.csv").open("w",encoding="utf-8-sig",newline="") as f:
            writer=csv.DictWriter(f,fieldnames=rows[0].keys())
            writer.writeheader();writer.writerows(rows)
if __name__=="__main__":main()

