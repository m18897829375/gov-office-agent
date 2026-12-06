"""Recover observed KV prefix counter deltas without attributing other engine work to a request."""
import json
import re
from datetime import datetime
from pathlib import Path
root=Path(__file__).resolve().parent
runner=root.parent/"runner"
wanted=("prefix_cache_hits_total","prefix_cache_queries_total","generation_tokens_total","prompt_tokens_total")
def load(path):return json.loads(path.read_text(encoding="utf-8-sig"))
def values(lines):
    result={}
    for l in lines:
        for key in wanted:
            if l.startswith("vllm:"+key+"{"):
                result[key]=result.get(key,0)+float(l.split()[-1])
    return result
def main():
    records=[]
    for f in sorted(runner.glob("*.metrics.jsonl")):
        cell=f.name.removesuffix(".metrics.jsonl")
        a=root/"audited"/(cell+".json")
        if not a.is_file():continue
        al=load(a)["outcomes"]
        first=min(datetime.fromisoformat(o["submitted_at"]) for o in al)
        last=max(datetime.fromisoformat(o["observation_end"]) for o in al)
        samples=[]
        for line in f.read_text(encoding="utf-8-sig").splitlines():
            if not line:continue
            row=json.loads(line);v=values(row.get("engine",[]))
            if set(v)==set(wanted):samples.append((datetime.fromisoformat(row["at"]),v))
        if len(samples)<2:continue
        before=[e for e in samples if e[0]<=first]
        after=[e for e in samples if e[0]>=last]
        left=before[-1] if before else samples[0]
        right=after[0] if after else samples[-1]
        subset=[s for s in samples if left[0]<=s[0]<=right[0]]
        delta={k:right[1][k]-left[1][k] for k in wanted}
        reset=any(s[1][k]<prev[1][k] for s,prev in zip(subset[1:],subset[:-1]) for k in wanted)
        rate=delta["prefix_cache_hits_total"]/delta["prefix_cache_queries_total"] if delta["prefix_cache_queries_total"]>0 and not reset else None
        records.append({"cell":cell,"source":f.name,"sample_start":left[0].isoformat(),"sample_end":right[0].isoformat(),
                        "start_lag_s":(left[0]-first).total_seconds(),"end_lag_s":(right[0]-last).total_seconds(),"all_counters_monotone":not reset,
                        "counters":delta,"observed_prefix_hit_rate":rate})
    (root/"engine-counters.json").write_text(json.dumps(records,ensure_ascii=False,indent=2),encoding="utf8")
    print(len(records),"cells with two or more usable samples")
if __name__=="__main__":main()
