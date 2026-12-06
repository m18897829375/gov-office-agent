import json,statistics,datetime
from pathlib import Path
from cell import root,save
def val(row,key):
    for item in row.get('engine',[]):
        if item.startswith(key+'{'):return float(item.split()[-1])
    return None
def collect(path):
    rows=[]
    for line in path.read_text('utf8').splitlines():
        if line.strip():
            try:rows.append(json.loads(line))
            except json.JSONDecodeError:continue
    samples=[r for r in rows if r.get('engine')]
    if not samples:return {}
    ticks=[datetime.datetime.fromisoformat(r['at']).timestamp() for r in samples]
    def metric(name):
        vs=[val(r,name) for r in samples]
        return [float(v) for v in vs if v is not None]
    deltas={}
    for k in ['prefix_cache_hits_total','prefix_cache_queries_total','prompt_tokens_total','generation_tokens_total']:
        vs=metric('vllm:'+k)
        deltas[k]=vs[-1]-vs[0] if len(vs)>1 else None
    out=dict(samples=len(samples),median_poll_interval_s=statistics.median(b-a for a,b in zip(ticks,ticks[1:])) if len(ticks)>1 else None,engine_running_peak=max(metric('vllm:num_requests_running'),default=None),engine_waiting_peak=max(metric('vllm:num_requests_waiting'),default=None),deltas=deltas)
    if any('pacer' in r for r in samples):
        snapshots=[r['pacer'] for r in samples if 'pacer' in r]
        at_cap=sum(ticks[i+1]-ticks[i] for i,r in enumerate(samples[:-1]) if (q:=r.get('pacer')) and q['in_flight']>=q['effective_max_in_flight'])
        out.update(max_in_flight=max(q['in_flight'] for q in snapshots),effective_limits=sorted({q['effective_max_in_flight'] for q in snapshots}),seconds_observed_at_cap=round(at_cap,2),peak_queue=max(q['queue_depth'] for q in snapshots),cold_mode_observed=any(q['cold_mode'] for q in snapshots),drain_hold_observed=any(q['drain_hold'] for q in snapshots),max_oldest_queue_wait_s=max(q['oldest_wait_seconds'] for q in snapshots))
    cell=path.name.removesuffix('.metrics.jsonl')
    arrivals=[json.loads(f.read_text('utf8')) for f in (root/'cells'/cell).glob('*/started.json')]
    first=min((datetime.datetime.fromisoformat(a['submitted_at']).timestamp() for a in arrivals),default=None)
    def drained(stressed,valid):
        busy=[i for i,row in enumerate(samples) if valid(row) and stressed(row)]
        if not busy or first is None:return None
        empty=next((i for i in range(busy[-1]+1,len(samples)) if valid(samples[i]) and not stressed(samples[i])),None)
        return round(ticks[empty]-first,3) if empty is not None else None
    out['engine_last_observed_drain_after_arrival_s']=drained(lambda r:(val(r,'vllm:num_requests_running') or 0)+(val(r,'vllm:num_requests_waiting') or 0)>0,lambda r:val(r,'vllm:num_requests_running') is not None)
    out['pacer_last_observed_drain_after_arrival_s']=drained(lambda r:r['pacer']['queue_depth']+r['pacer']['in_flight']>0,lambda r:'pacer' in r)
    return out
if __name__=='__main__':
    for stamp in (root/'isolated').glob('*/complete.json'):
        target=stamp.with_name('scheduler-observed.json')
        source=root/(stamp.parent.name+'.metrics.jsonl')
        if source.exists():save(target,collect(source))


