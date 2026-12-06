import sys,time,pathlib,json,uuid,subprocess,os,shutil,itertools
import httpx
from cell import root,run,save,now
data=root.parent/'evaldata'
def cases(n):
    rows=[json.loads(l) for l in (data/'main.jsonl').read_text(encoding='utf-8-sig').splitlines() if l.strip()]
    groups=[[r for r in rows if r['material_stratum']==s] for s in ['with_files','no_files']]
    ordered=[r for pair in itertools.zip_longest(*groups) for r in pair if r]
    return list(itertools.islice(itertools.cycle(ordered),n))
def main():
    for n in (5,20):
        label=f'baseline-direct-n{n}'
        selected=cases(n)
        save(root/(label+'.manifest.json'),[r['case_id'] for r in selected])
        run(label,selected)
if __name__=='__main__':main()
