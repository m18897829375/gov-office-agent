import json,collections,datetime,math,pathlib
from cell import root
def q(x,p):return sorted(x)[math.ceil(len(x)*p)-1] if x else None
def read(p):return json.loads(p.read_text('utf8'))
def statuses(label):
    rows=[]
    utc8=datetime.timezone(datetime.timedelta(hours=8))
    manifest=root/(label+'.manifest.json')
    runtime=root/(read(manifest).get('runtime','runtime') if manifest.exists() and isinstance(read(manifest),dict) else 'runtime')
    audit=[json.loads(x) for x in (runtime/'review_audit.jsonl').read_text('utf8').splitlines()] if (runtime/'review_audit.jsonl').exists() else []
    for f in (root/'cells'/label).glob('*/result.json'):
        data=read(f)
        tid=data.get('task_id')
        duration=None
        if (f.parent/'detail.json').exists():
            detail=read(f.parent/'detail.json')
            eligible={r['revision'] for r in detail['revisions'] if r['validation'].get('ok') is True and r.get('artifact_path') and r.get('artifact_digest')}
            matches=[a for a in audit if a['kind']=='revision.created' and a['task_id']==tid and a['fields'].get('validation_ok') is True and a['fields'].get('revision') in eligible]
            if matches:
                stamp=min(datetime.datetime.fromisoformat(a['ts']).replace(tzinfo=utc8) for a in matches)
                duration=(stamp-datetime.datetime.fromisoformat(data['submitted_at'])).total_seconds()
        rows.append((tid,duration,data.get('http'),data['post_wall_s'] if 'post_wall_s' in data else data['wall_s']))
    finite=[r[1] for r in rows if r[1] is not None]
    return {'n':len(rows),'qualified':len(finite),'p50':q(finite,.5),'p95':q(finite,.95),'on_time':sum(r<=180 for r in finite),'codes':dict(collections.Counter(r[2] for r in rows))}
if __name__=='__main__':
    import sys
    for cell in sorted((root/'cells').glob(sys.argv[1] if len(sys.argv)>1 else '*')):
        if list(cell.glob('*/result.json')):print(cell.name,statuses(cell.name))


