import json,re,pathlib,httpx
from cell import root,save
def recover():
    repaired=0
    with httpx.Client(base_url='http://127.0.0.1:3321',headers={'Authorization':'Bearer clerk-key'},trust_env=False,timeout=10) as cli:
        for f in (root/'cells').glob('*/*/result.json'):
            r=json.loads(f.read_text('utf-8'))
            flag=f.parent/'recovered.json'
            if r.get('http')!=502 or flag.exists():continue
            error=json.loads((f.parent/'response.json').read_text('utf-8'))
            msg=error.get('error',{}).get('message','')
            match=re.search(r'S2-[\w-]+(?=[\\/]meta\.json)',msg)
            if not match:continue
            meta_file=root/'runtime/dsh'/match[0]/'meta.json'
            if not meta_file.exists():continue
            meta=json.loads(meta_file.read_text('utf8'));tid=meta.get('business_task_id')
            if not tid or not re.fullmatch(r'task-\d+',tid):continue
            payload={'task_id':tid,'session_id':meta.get('session_id'),'meta':str(meta_file),'source':'read-only follow-up after failed POST','original_http':502}
            for suffix,label in [("","detail"),("/sessions","sessions")]:
                reply=cli.get('/v1/scenarios/tasks/'+tid+suffix)
                if reply.is_success:save(f.parent/('recovered-'+label+'.json'),reply.json())
            save(flag,payload);repaired+=1
    print('reconciled',repaired)
if __name__=='__main__':recover()
