import datetime,json,re,pathlib
p=pathlib.Path(__file__).parent
root=p.parent/'runner'
snap=[]
for f in sorted(p.glob('hist-*.txt')):
    d={k:float(v) for k,v in re.findall(r'^vllm:(\w+)\{[^}]*\} ([\d.eE+\-]+)', f.read_text(encoding='utf-8-sig'),re.M)}
    if 'request_decode_time_seconds_count' in d:snap.append((f.stat().st_mtime,f.name,d))
rows=[]
for m in sorted(root.glob('*.manifest.json')):
    cell=m.name.removesuffix('.manifest.json')
    c=root/'isolated'/cell/'complete.json'
    if not c.exists():continue
    start=datetime.datetime.fromisoformat(json.loads(m.read_text(encoding='utf-8-sig'))['at']).timestamp()
    stop=c.stat().st_mtime
    if not snap or start<snap[0][0]:continue
    inside=[x for x in snap if start<=x[0]<=stop]
    if len(inside)<2:continue
    a,b=inside[0],inside[-1]
    row={'cell':cell,'first':a[1],'last':b[1]}
    for k in ('request_decode_time','request_prefill_time','time_to_first_token','request_queue_time'):
        n=int(b[2][k+'_seconds_count']-a[2][k+'_seconds_count'])
        row[k]={'n':n,'avg_s':round((b[2][k+'_seconds_sum']-a[2][k+'_seconds_sum'])/n,4) if n else None}
    rows.append(row)
(p/'phase-timing.json').write_text(json.dumps(rows,indent=2),encoding='utf-8')
for row in rows:
    if 'cache-v2' in row['cell']:print(json.dumps(row))
