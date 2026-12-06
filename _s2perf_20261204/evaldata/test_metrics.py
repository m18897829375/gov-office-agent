from metrics import summarize
a=[{"request_id":str(i),"case_id":str(i)} for i in range(20)]
o=[{"request_id":str(i),"submitted_at":"2026-01-01T00:00:00+00:00","observation_end":"2026-01-01T00:04:00+00:00","qualified":i<18,"ready_at":"2026-01-01T00:03:00+00:00","evidence":"unit"} for i in range(20)]
r=summarize(a,o)
assert r["all_arrivals_p95_s"] is None and r["within_180s"]==18 and r["qualified_per_hour"]==270 and r["all_arrivals_p50_s"]==180
