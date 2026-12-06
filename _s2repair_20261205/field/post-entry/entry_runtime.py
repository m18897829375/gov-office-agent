"""Prepare an isolated post-matrix candidate. Serving requires the explicit --serve flag."""
import argparse
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime,timezone
from pathlib import Path

HOME=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(HOME))
from runner import save,read
from design import digest

def deploy(label,expected_manifest,port,base):
    from uuid import uuid4
    project=HOME.parent
    candidate=project/'entryfix-20261206'/label
    manifest=project/'entryfix-20261206'/'qa'/({'C-entry':'C','D-entry':'D','D-debug4':'D-debug4'}[label])/'sha256.json'
    if digest(manifest)!=expected_manifest:raise ValueError('Candidate seal differs from approved SHA256')
    hashes=read(manifest)
    temp=base/(label+'-'+uuid4().hex)
    temp.mkdir(parents=True,exist_ok=False)
    repo=temp/'work/harness-v1'
    for rel,h in hashes.items():
        src=(candidate/rel).resolve()
        if not src.is_relative_to(candidate.resolve()) or digest(src)!=h:raise ValueError('Candidate source drift: '+rel)
        dst=temp/'work'/rel
        dst.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(src,dst)
        if digest(dst)!=h: raise ValueError('Candidate deployment mismatch: '+rel)
    route=read(HOME/'day-20261206-39924/live/common-route.json')
    if route['pacer']!='http://127.0.0.1:6020/v1' or digest(Path(route['exe']))!=route['exe_sha256'] or digest(Path(route['cli_container']))!=route['cli_container_sha256']:
        raise ValueError('Native DSH or resident route changed')
    home=temp/'home'
    runtime=temp/'runtime'
    keep={'PATH','PATHEXT','SYSTEMROOT','WINDIR','TEMP','TMP','USERPROFILE','APPDATA','LOCALAPPDATA','PROGRAMDATA','COMSPEC','SYSTEMDRIVE','HOMEDRIVE','HOMEPATH','MOE_A3B_API_KEY'}
    env={k:v for k,v in os.environ.items() if k.upper() in keep}
    env.update(GOV_DSH_EXE=route['exe'],GOV_DSH_CLI=route['cli'],GOV_DSH_REPO=str(repo),GOV_DSH_HOME=str(home),GOV_DSH_PROFILE_NAME='biz',GOV_SCENARIO_RUN_ROOT=str(runtime),GOV_DSH_API_BASE=f'http://127.0.0.1:{port}',PYTHONUTF8='1',PYTHONDONTWRITEBYTECODE='1')
    template=repo/'dsh/profile/cordis.patch.yml'
    raw=template.read_bytes()
    if raw.count(b'http://127.0.0.1:6017/v1')!=1:raise ValueError('Unexpected template route')
    template.write_bytes(raw.replace(b'http://127.0.0.1:6017/v1',route['pacer'].encode(),1))
    subprocess.run([sys.executable,str(repo/'dsh/setup_home.py'),'--home',str(home)],cwd=repo,env=env,check=True)
    active=home/'profiles/biz/cordis.patch.yml'
    if active.read_bytes()!=template.read_bytes():raise ValueError('Active candidate profile differs')
    argv=[sys.executable,str(repo/'scripts/web_server.py'),'--host','127.0.0.1','--port',str(port),'--engine','dsh','--dsh-home',str(home)]
    save(temp/'prepared.json',dict(version=label,approved_sealed_root=str(candidate),manifest_sha256=expected_manifest,profile_sha256=digest(active),sealed_profile_template_sha256=digest(candidate/'harness-v1/dsh/profile/cordis.patch.yml'),home=str(home),runtime=str(runtime),repo=str(repo),route=route,argv=argv,at=datetime.now(timezone.utc).isoformat()))
    return temp,argv,env

if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('label',choices=['C-entry','D-entry','D-debug4'])
    ap.add_argument('manifest_sha256')
    ap.add_argument('--port',required=True,type=int,choices=(3610,3611,3612))
    ap.add_argument('--serve',action='store_true')
    a=ap.parse_args()
    temp,argv,env=deploy(a.label,a.manifest_sha256,a.port,HOME/'post-entry/runs')
    print(temp,flush=True)
    if a.serve:sys.exit(subprocess.call(argv,cwd=read(temp/'prepared.json')['repo'],env=env))
