"""Materialize a verified complete 680-file combination in a fresh output directory."""
import argparse
from pathlib import Path
import shutil
from run import HERE,ENTRY,read,save
from replay_provider import fingerprint

def build(target):
    base=HERE.parent/'grounding/candidate2'
    parent_file=HERE.parent/'grounding/v2-evidence/sha256.json'
    parent=read(parent_file)
    old=read(ENTRY/'qa/D-debug4/sha256.json')
    ui=read(HERE/'candidate2-manifest.json')
    assert set(parent)==set(old) and len(old)==680
    target.mkdir(parents=True,exist_ok=False)
    dest=target/'candidate'
    manifest={}
    for rel,h in parent.items():
        src=base/rel
        assert fingerprint(src)==h
        expected=h
        if rel in ui:
            assert expected==ui[rel]['before']
            src=HERE/'candidate2'/rel
            expected=ui[rel]['after']
        assert fingerprint(src)==expected
        path=dest/rel
        path.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(src,path)
        manifest[rel]=fingerprint(path)
        assert manifest[rel]==expected
    assert {str(p.relative_to(dest).as_posix()) for p in dest.rglob('*') if p.is_file()}==set(manifest)
    versus_parent=[k for k in manifest if manifest[k]!=parent[k]]
    versus_old=[k for k in manifest if manifest[k]!=old[k]]
    assert set(versus_parent)==set(ui) and len(versus_old)==3
    save(target/'sha256.json',manifest)
    save(target/'seal.json',dict(files=len(manifest),source=str(base),parent_manifest_sha256=fingerprint(parent_file),
         manifest_sha256=fingerprint(target/'sha256.json'),vs_grounding=versus_parent,vs_D_debug4=versus_old,
         web_only_patch=str(HERE/'layout.patch')))
    print(target/'seal.json')
if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--output',type=Path,default=HERE.parent/'delivery')
    build(p.parse_args().output)
