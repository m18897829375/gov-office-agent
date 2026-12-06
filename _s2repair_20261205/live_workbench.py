"""Prepare one fresh local S2/DSH workbench. Network serving starts only with --serve."""
from pathlib import Path
import argparse, hashlib, json, os, re, shutil, subprocess, sys
from urllib.parse import urlsplit
from uuid import uuid4
from qa_versions import area, sha, stage, write

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('version', choices=list('ABCD'))
    ap.add_argument('--pacer',required=True,help='Loopback base URL ending in /v1')
    ap.add_argument('--port',required=True,type=int)
    ap.add_argument('--exe',required=True,type=Path)
    ap.add_argument('--cli',required=True,type=Path)
    ap.add_argument('--serve',action='store_true')
    args=ap.parse_args()
    url=urlsplit(args.pacer)
    if url.scheme!='http' or url.hostname not in {'127.0.0.1','localhost','::1'} or not url.port or url.path!='/v1' or url.query or url.fragment or url.username or url.password or not 0<args.port<65536 or args.port==url.port:
        raise ValueError('Expected distinct local workbench port and loopback Pacer /v1 URL')
    exe=args.exe.resolve(strict=True)
    cli=args.cli.resolve()
    cli_container=cli
    if not cli.is_file():
        cli_container=next((p for p in cli.parents if p.name=='app.asar' and p.is_file()),None)
        if not cli_container: raise ValueError('CLI file/archive missing')
    route={'pacer':args.pacer,'exe':str(exe),'exe_sha256':sha(exe),'cli':str(cli),'cli_container':str(cli_container),'cli_container_sha256':sha(cli_container)}
    live=Path(os.environ.get('S2_FIELD_LIVE_ROOT',area/'live')).resolve()
    if not live.is_relative_to(area): raise ValueError('Unexpected workbench root')
    live.mkdir(parents=True,exist_ok=True)
    config=live/'common-route.json'
    try:
        with config.open('x',encoding='utf8') as out: json.dump(route,out,ensure_ascii=False,indent=2)
    except FileExistsError:
        if json.loads(config.read_text('utf8'))!=route: raise ValueError('Common Pacer / native DSH differs from the first prepared workbench')
    experiment=live/(args.version+'-'+uuid4().hex)
    experiment.mkdir()
    work=experiment/'work'
    for rel,digest in stage(args.version).items():
        src=area/args.version/rel
        dst=work/rel
        dst.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(src,dst)
        if sha(dst)!=digest: raise ValueError('Snapshot mismatch: '+rel)
    h=work/'harness-v1'; home=experiment/'home';runtime=experiment/'runtime'
    env={k:v for k,v in os.environ.items() if k.upper() in {'PATH','PATHEXT','SYSTEMROOT','WINDIR','TEMP','TMP','USERPROFILE','APPDATA','LOCALAPPDATA','PROGRAMDATA','COMSPEC','SYSTEMDRIVE','HOMEDRIVE','HOMEPATH','MOE_A3B_API_KEY'}}
    env.update(GOV_DSH_EXE=str(exe),GOV_DSH_CLI=str(cli),GOV_DSH_REPO=str(h),GOV_DSH_HOME=str(home),GOV_DSH_PROFILE_NAME='biz',GOV_SCENARIO_RUN_ROOT=str(runtime),GOV_DSH_API_BASE=f'http://127.0.0.1:{args.port}',PYTHONUTF8='1',PYTHONDONTWRITEBYTECODE='1')
    subprocess.run([sys.executable,str(h/'dsh/setup_home.py'),'--home',str(home)],cwd=h,env=env,check=True)
    profile=home/'profiles/biz/cordis.patch.yml'
    s=profile.read_text('utf8')
    s,n=re.subn(r'(?m)^(\s*baseURL:\s*)http://127\.0\.0\.1:6017/v1\s*$',lambda m:m[1]+args.pacer,s)
    if n!=1: raise ValueError('Expected exactly one default profile model baseURL')
    # Generator initialization syncs home from its deployed template again.
    # Keep the sealed snapshot intact; this one deployment configuration varies identically across cells.
    template=h/'dsh/profile/cordis.patch.yml'
    if profile.read_bytes()!=template.read_bytes(): raise ValueError('Unexpected initial DSH template')
    before_template_sha256=sha(template)
    template.write_bytes(template.read_bytes().replace(b'http://127.0.0.1:6017/v1',args.pacer.encode(),1))
    shutil.copyfile(template,profile)
    argv=[sys.executable,str(h/'scripts/web_server.py'),'--host','127.0.0.1','--port',str(args.port),'--engine','dsh','--dsh-home',str(home)]
    write(experiment/'prepared.json',dict(version=args.version,manifest_sha256=sha(area/'qa'/args.version/'sha256.json'),route=route,repo=str(h),home=str(home),runtime=str(runtime),argv=argv,profile_sha256=sha(profile),sealed_profile_template_sha256=before_template_sha256))
    print(experiment,flush=True)
    if args.serve: return subprocess.call(argv,env=env,cwd=h)
    return 0
if __name__=='__main__': sys.exit(main())
