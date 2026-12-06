"""Read-only comparison of sealed A/D and the current shared source. Never applies a change."""
from pathlib import Path
import datetime,difflib,hashlib,json,shutil,subprocess
from qa_versions import area,source,stage,write
def digest(data):return hashlib.sha256(data).hexdigest() if data is not None else None
def content(p):return p.read_bytes() if p.is_file() else None
def main():
    a,d=stage('A'),stage('D')
    target=area/'qa'/'integration'/datetime.datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    target.mkdir(parents=True,exist_ok=False)
    report=[]
    for rel in sorted(set(a)|set(d)):
        if a.get(rel)==d.get(rel):continue
        base=area/'A'/rel
        fixed=area/'D'/rel
        current=source/rel
        ad,dd,cd=content(base),content(fixed),content(current)
        assert digest(ad)==a.get(rel) and digest(dd)==d.get(rel)
        row={'path':rel,'A':digest(ad),'D':digest(dd),'shared':digest(cd)}
        if cd==dd:status='already_present'
        elif cd==ad:status='current_matches_A'
        elif None in (ad,dd,cd):status='add_delete_conflict'
        else:
            local=target/'input-current'/rel
            local.parent.mkdir(parents=True,exist_ok=True)
            local.write_bytes(cd)
            res=subprocess.run(['git','merge-file','--stdout','--diff3','-L','current','-L','A','-L','D',str(local),str(base),str(fixed)],capture_output=True)
            if res.returncode==0:status='text_merge_clean_requires_semantic_review'
            elif b'<<<<<<< current' in res.stdout:status='text_conflict'
            else:status='merge_tool_error'
            out=target/'preview'/rel
            out.parent.mkdir(parents=True,exist_ok=True)
            out.write_bytes(res.stdout)
            row['preview_sha256']=digest(res.stdout)
            row['merge_exit']=res.returncode
        row['classification']=status
        row['stayed_stable']=content(current)==cd
        report.append(row)
    write(target/'comparison.json',{'A_manifest_sha256':digest((area/'qa/A/sha256.json').read_bytes()),'D_manifest_sha256':digest((area/'qa/D/sha256.json').read_bytes()),'checked_at':datetime.datetime.now().astimezone().isoformat(),'source':str(source),'rows':report})
    print(target/'comparison.json')
if __name__=='__main__': main()
