from pathlib import Path
import hashlib, json
r=Path(__file__).resolve().parent
src=r.parents[1]/'runtime/runs/old-syntax20'
rows=json.loads((src/'verified-cases.json').read_bytes())
parts={}
for case in ('field-46','field-61'):
    original=next(x for x in rows if x['case']==case)
    parts[case]=dict(task=original['task'],first_visible_revision=original['first_revision'],ready=original['dom_ready'],session_evidence=[dict(stage=s['stage'],session=s['session'],write_attempts=s['write_attempts'],revision_rows=s['revision_rows'],final_reason=s['final_reason']) for s in original['session_evidence']],revisions=original['written_revisions'])
(r/'native-original.json').write_text(json.dumps(parts,ensure_ascii=False,indent=2),'utf8')
