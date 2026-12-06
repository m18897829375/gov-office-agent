import hashlib,json,sys
from pathlib import Path
r=Path(__file__).resolve().parent
root=r.parents[1]
v=sys.argv[1]
tree={'release04':r.parent/'release04/candidate','initial':r/'initial/candidate','pre-date':r/'pre-date-binding/candidate','final':r/'candidate'}[v]
h=tree/'harness-v1'
sys.path[:0]=[str(h),str(h/'src'),str(h/'tests')]
from test_notice_first_draft import validate
rt=root/'runtime/runs/old-verified20'
row=next(x for x in json.loads((rt/'verified-cases.json').read_bytes()) if x['case']=='field-37')
task=json.loads((rt/'cases/field-37/detail.json').read_bytes())['task']
out=[]
for p in sorted((rt/'runtime/artifacts'/row['task']).glob('*/draft.md')):
    txt=p.read_text('utf8')
    result=validate(task['input'],txt,False)['validation']
    rev=int(p.parent.name[1:])
    original=next(z for z in row['written_revisions'] if z['rev']==rev)
    if v=='release04':
        assert result['ok']==original['validation']['ok']
    out.append(dict(rev=rev,session=original['session'],original_issues=original['validation']['issues'],first_visible=rev==row['first_revision'],
                    sha256=hashlib.sha256(txt.encode()).hexdigest(),allowed=result['ok'],issues=result['issues']))
(r/(v+'-native4.json')).write_text(json.dumps(out,ensure_ascii=False,indent=2),'utf8')
assert len(out)==4
print(v,[z['allowed'] for z in out])
