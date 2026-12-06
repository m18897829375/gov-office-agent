"""Inventory all observed arrivals, including disrupted cells that have no complete last response."""
import json
from pathlib import Path
root=Path(__file__).resolve().parent
run=root.parent/"runner"
def load(p):return json.loads(p.read_text(encoding="utf-8-sig"))
def main():
    rows=[]
    for f in sorted((run/"cells").glob("*")):
        if not f.is_dir():continue
        exp=run/"isolated"/f.name
        notices=[p.name for p in exp.glob("*incident*")]
        starts=sorted(f.glob("*/started.json")); finals=list(f.glob("*/result.json"))
        if not starts and not notices:continue
        missing=sum(not s.with_name("result.json").exists() for s in starts)
        assert len(starts)==len(finals)+missing
        codes={}
        for p in finals:
            c=str(load(p).get("http"));codes[c]=codes.get(c,0)+1
        rows.append({"cell":f.name,"observed_arrivals":len(starts),"recorded_outcomes":len(finals),"missing_terminal_records":missing,"http":codes,"incident":notices})
    (root/"arrival-inventory.json").write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding="utf8")
    print([(s["cell"],s["observed_arrivals"],s["recorded_outcomes"],s["http"]) for s in rows if s["incident"]])
if __name__=="__main__":main()
