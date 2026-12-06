from collections import Counter
from pathlib import Path
from statistics import median
import json,datetime,math
from cell import root,save
def read_json(p):return json.loads(p.read_text('utf8'))
def times(rows,kind):return [r['time'] for r in rows if r.get('type')==kind and 'time' in r]
def summarize(cell):
    manifest=read_json(root/(cell+'.manifest.json'));runtime=root/manifest['runtime']
    arrivals={}
    for file in (root/'cells'/cell).glob('*/result.json'):
        r=read_json(file);tid=r.get('task_id')
        if not tid and file.with_name('recovered.json').exists():tid=read_json(file.with_name('recovered.json')).get('task_id')
        if tid:arrivals[tid]=r
    rows=[]
    for p in runtime.glob('dsh/*/meta.json'):
        meta=read_json(p);sid=meta.get('business_task_id');arrival=arrivals.get(sid)
        transcript=p.with_name('session.v4.jsonl')
        if not transcript.exists() or not arrival:continue
        entries=[json.loads(l) for l in transcript.read_text('utf8').splitlines() if l.strip()]
        steps={r.get('data',{}).get('step'):r['time'] for r in entries if r.get('type')=='step/start'}
        assistant={r.get('data',{}).get('step'):r['time'] for r in entries if r.get('type')=='assistant/message'}
        model_ms=sum(t-steps[i] for i,t in assistant.items() if i in steps and t>=steps[i])
        calls={r['data']['callId']:r for r in entries if r.get('type')=='tool/call'}
        tool_ms=sum(r['time']-calls[r['data']['message']['toolCallId']]['time'] for r in entries if r.get('type')=='tool/result' and r['data'].get('message',{}).get('toolCallId') in calls)
        start=datetime.datetime.fromisoformat(arrival['submitted_at']).timestamp()
        first=times(entries,'step/start')
        rows.append(dict(case_id=arrival['case_id'],task_id=sid,start_to_first_step_s=round(first[0]/1000-start,3) if first else None,model_step_to_message_s=round(model_ms/1000,3),tool_roundtrip_s=round(tool_ms/1000,3),steps=len(steps),calls=dict(Counter(r['data']['name'] for r in calls.values())),post_wall_s=arrival.get('post_wall_s'),session=meta.get('session_id')))
    return rows
if __name__=='__main__':
    import sys
    for item in sorted((root/'isolated').glob('*/complete.json')):
        label=item.parent.name
        if not label.endswith(('-n5','-n20')):continue
        rows=summarize(label)
        save(item.with_name('timing-components.json'),rows)
        if rows:print(label,len(rows),{k:median(r[k] for r in rows if r[k] is not None) for k in ('steps','start_to_first_step_s','model_step_to_message_s','tool_roundtrip_s')})

