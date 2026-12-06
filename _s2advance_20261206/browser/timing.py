"""Describe measured wall-clock coexistence. Never infer the size of any slowdown."""
from datetime import datetime,timezone,timedelta
from pathlib import Path
from run import HERE,read,save
from verify import lines
ZONE=timezone(timedelta(hours=8))
def iso(t):return datetime.fromtimestamp(t,ZONE).isoformat(timespec='milliseconds')

def audit():
    local=[]
    for f in sorted((HERE/'runs').glob('*/*/prepared.json')):
        folder=f.parent
        trace=[e['ms']/1000 for p in folder.glob('*/timeline.jsonl') for e in lines(p) if isinstance(e.get('ms'),(int,float))]
        ends=[p.stat().st_mtime for p in folder.glob('*/*') if p.name in ('human-review.json','gates.json','screen.png','text-pixels.json')]
        if not trace:continue
        # Conservative process-activity window from prepared file to last browser evidence.
        local.append(dict(name='/'.join(folder.parts[-2:]),start=f.stat().st_mtime,end=max(trace+ends),browser_first=min(trace)))
    local.sort(key=lambda r:r['start'])
    live=HERE.parent/'field/live'
    windows=[]
    for p in sorted(live.glob('*/end.json')):
        data=read(p)
        overlaps=[{'run':l['name'],'seconds':round(min(l['end'],data['end'])-max(l['start'],data['start']),3)}
                  for l in local if l['end']>data['start'] and l['start']<data['end']]
        windows.append(dict(wave=p.parent.name,start=iso(data['start']),end=iso(data['end']),local_overlap=overlaps))
    seconds=[]
    for p in sorted((HERE/'second-view').glob('*/clock.json')):
        r=read(p)
        assert r['start_unix']>=r['field_complete']['at']
        seconds.append(dict(name=p.parent.name,start=iso(r['start_unix']),end=iso(r['end_unix']),after_all_live=True))
    save(HERE/'timing-overlap.json',dict(local=[{**r,'start':iso(r['start']),'end':iso(r['end']),'browser_first':iso(r['browser_first'])} for r in local],field=windows,second_views=seconds))
if __name__=='__main__':audit()
