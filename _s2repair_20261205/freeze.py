from pathlib import Path
import os, hashlib, json, shutil, sys
root=Path.cwd()
area=root/'_s2repair_20261205'
def digest(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def inventory():
    files=[]
    for folder in ['harness-v1','agent-eval-v1']:
        for base,ds,fs in os.walk(root/folder):
            p=Path(base)
            ds[:]=[d for d in ds if not d.startswith(('_wp','.')) and d not in {'__pycache__','runs','dsh-home','evidence','results','ingest-reports','wheels','tree','wheels-linux-cp311','wheels-linux-cp312','验收','sessions','storages'}]
            for f in fs:
                q=p/f
                if f.startswith('.') or q.suffix.lower() in {'.tgz','.zip','.db','.db-shm','.db-wal','.sqlite','.sqlite3','.pyc','.log','.pem','.key','.env'}: continue
                files.append(q.relative_to(root))
    for n in ['20261123-203109-mock_perfect-verify','20261123-203032-mock_flawed-baseline']: files.append(Path('agent-eval-v1/runs')/n/'raw.jsonl')
    return sorted(files)
def write_json(p,data):
    p.parent.mkdir(parents=True,exist_ok=True)
    p.write_text(json.dumps(data,ensure_ascii=False,indent=1),encoding='utf8')
if __name__=='__main__':
    if (area/'A').exists() or (area/'B').exists(): raise FileExistsError('A/B already exist; freeze writes only once')
    paths=inventory()
    before={p.as_posix():digest(root/p) for p in paths}
    for p in paths:
        dst=area/'A'/p
        dst.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(root/p,dst)
    assert paths==inventory() and all(before[p.as_posix()]==digest(root/p)==digest(area/'A'/p) for p in paths),'concurrent change'
    write_json(area/'qa/A/sha256.json',before)
    shutil.copytree(area/'A',area/'B')
    print(len(paths),sum((root/p).stat().st_size for p in paths))
