# -*- coding: utf-8 -*-
"""Pretty-print result rows (local helper)."""
import json
import sys

sys.stdout.reconfigure(encoding="utf-8")


def _fmt(x):
    return "None" if x is None else ("%.3f" % x)


for path in sys.argv[1:]:
    print("#" * 20, path)
    for line in open(path, encoding="utf-8"):
        r = json.loads(line)
        print(
            "%-3s %-12s %-14s r%d F=%s R=%s G=%s CP=%s %sms tok=%s"
            % (
                r["arm"],
                r["run"],
                r["id"],
                r["run_no"],
                _fmt(r.get("faithfulness_score")),
                _fmt(r.get("relevancy_score")),
                _fmt(r.get("geval_score")),
                _fmt(r.get("context_precision")),
                r.get("latency_ms"),
                r.get("tokens"),
            )
        )
        for k, v in (r.get("reasons") or {}).items():
            print("    %-20s %s" % (k, (str(v)[:260] if v is not None else None)))
        if r.get("error"):
            print("    ERROR:", r["error"][:300])
