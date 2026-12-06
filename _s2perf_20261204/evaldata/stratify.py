"""Stratify each cell by original material status; no pooling across configs or workloads."""
import csv
import json
from pathlib import Path
from metrics import summarize
root=Path(__file__).resolve().parent
def read(name):
    return [json.loads(line) for line in (root/name).read_text(encoding="utf-8-sig").splitlines() if line.strip()]
def main():
    cohort={row["case_id"]:row for n in ["cases-v2.jsonl","controls.jsonl","mixed.jsonl","smoke.jsonl","cache-5.jsonl","cache-20.jsonl","cachev2-5.jsonl","cachev2-20.jsonl","independent-1.jsonl","independent-2.jsonl"] for row in read(n)}
    cohort["e213-historic-input"]={"material_stratum":"E213_regression"}
    table=[]
    for path in sorted((root/"audited").glob("*.json")):
        j=json.loads(path.read_text(encoding="utf-8-sig"))
        outcomes=j["outcomes"]
        for stratum in sorted({cohort[o["case_id"]].get("material_stratum","smoke") for o in outcomes}):
            group=[o for o in outcomes if cohort[o["case_id"]].get("material_stratum","smoke")==stratum]
            for mode in ("business_revision","http_visible"):
                variants=[]
                for o in group:
                    qualified=o["qualified"] or (mode=="business_revision" and o.get("server_recovered_qualified",False))
                    variants.append({**o,"qualified":qualified,"ready_at":o.get("ready_at") if mode=="business_revision" else o.get("client_visible_at")})
                stats=summarize(group,variants)
                row={"cell":j["cell"],"stratum":stratum,"endpoint":mode,**stats}
                # Do not imply standalone throughput for an overlapping subgroup within the burst.
                del row["qualified_per_hour"]
                table.append(row)
    if table:
        with (root/"strata.csv").open("w",encoding="utf-8-sig",newline="") as f:
            writer=csv.DictWriter(f,fieldnames=table[0].keys())
            writer.writeheader();writer.writerows(table)
if __name__=="__main__":main()




