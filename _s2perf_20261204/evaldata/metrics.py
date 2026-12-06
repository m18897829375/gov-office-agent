"""Aggregate all arrivals within one predeclared cell/cohort, never pool cells."""
import argparse
import json
import math
from datetime import datetime
from pathlib import Path

def aware(value):
    instant = datetime.fromisoformat(value)
    if instant.utcoffset() is None:
        raise ValueError("Timestamp needs explicit UTC offset")
    return instant.timestamp()

def summarize(arrivals, outcomes):
    requests = {a["request_id"]: a for a in arrivals}
    observed = {o["request_id"]: o for o in outcomes}
    if len(requests) != len(arrivals) or len(observed) != len(outcomes) or requests.keys() != observed.keys():
        raise ValueError("Every arrival must match exactly one observed submission outcome")
    if not arrivals:
        raise ValueError("No observed arrivals")
    latency = []
    starts, ends = [], []
    for request_id in requests:
        item = observed[request_id]
        t0 = aware(item["submitted_at"])
        end = aware(item["observation_end"])
        if end < t0:
            raise ValueError(request_id)
        starts.append(t0)
        ends.append(end)
        elapsed = math.inf
        if item["qualified"]:
            if not item.get("evidence"):
                raise ValueError("A qualified output needs its audited evidence path")
            ready = aware(item["ready_at"])
            if not t0 <= ready <= end:
                raise ValueError(request_id + " clock order")
            elapsed = ready - t0
        latency.append(elapsed)
    latency.sort()
    def percentile(data, p):
        if not data:
            return None
        result = data[math.ceil(len(data)*p)-1]
        return result if math.isfinite(result) else None
    finite = [t for t in latency if math.isfinite(t)]
    window = max(ends)-min(starts)
    return {"n":len(latency),"unique_cases":len({a["case_id"] for a in arrivals}),
            "qualified":len(finite),"within_180s":sum(t<=180 for t in latency),
            "all_arrivals_p50_s":percentile(latency,.50),"all_arrivals_p95_s":percentile(latency,.95),
            "successful_only_p50_s":percentile(finite,.50),"successful_only_p95_s":percentile(finite,.95),
            "wall_s":window,"qualified_per_hour":len(finite)*3600/window if window>0 else None}

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("arrivals",type=Path)
    p.add_argument("outcomes",type=Path)
    args=p.parse_args()
    def load(path):
        return [json.loads(line) for line in path.read_text(encoding="utf-8-sig").splitlines() if line.strip()]
    print(json.dumps(summarize(load(args.arrivals),load(args.outcomes)),ensure_ascii=False,indent=2))
