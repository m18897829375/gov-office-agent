from pathlib import Path
import hashlib,json,shutil
out=Path(__file__).resolve().parent
root=out.parents[1]
exp=root/'_s2repair_20261205/entryfix-20261206'
base=exp/'D-debug4'
def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def save(name,value):(out/name).write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf8')
man=exp/'qa/D-debug4/sha256.json'
assert sha(man)=='146233e87dc810cc76a139219c661658a21e812e3a74076da0b530318248dd57'
original=json.loads(man.read_bytes())
assert all(sha(base/p)==v for p,v in original.items())
shared={p:(sha(root/p) if (root/p).is_file() else None) for p in original}
save('shared-drift.json',{p:{'sealed':v,'shared':shared[p]} for p,v in original.items() if shared[p]!=v})
dest=out/'candidate'
if not dest.exists():
    for p in original:
        dst=dest/p
        dst.parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(base/p,dst)
shutil.copy2(man,out/'before.json')
save('after.json',{p:sha(dest/p) for p in original})
