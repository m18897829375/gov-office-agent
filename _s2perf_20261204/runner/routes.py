import contextlib,json, pathlib, threading,time,os,sys,subprocess
import httpx
from cell import root,save,now
patch=root/'home/profiles/biz/cordis.patch.yml'
reference=patch.read_bytes()
direct=b'http://127.0.0.1:6017/v1'
def set_route(port):
    value=patch.read_bytes()
    urls=[b'http://127.0.0.1:'+str(p).encode()+b'/v1' for p in [6017,6020,6325]]
    source=next(u for u in urls if value.count(u)==1)
    canonical=value.replace(source,direct)
    if (root/'profile.base').exists():
        assert canonical==(root/'profile.base').read_bytes()
    else: (root/'profile.base').write_bytes(canonical)
    tmp=patch.with_suffix('.tmp')
    tmp.write_bytes(canonical.replace(direct,b'http://127.0.0.1:'+str(port).encode()+b'/v1'))
    os.replace(tmp,patch)
@contextlib.contextmanager
def route(name,cap=12,pace=100):
    proc=None
    port=6017 if name=='direct' else 6020 if name=='adaptive' else 6325
    context=root/'pacer'/(('fresh-' if name=='fresh_adaptive' else '')+f'{cap}-{pace}')
    out=err=None
    try:
        if name in ('fixed','fresh_adaptive'):
            context.mkdir(parents=True,exist_ok=True)
            env=os.environ.copy()
            values=dict(HOST='127.0.0.1',PORT=port,ENGINE_BASE='http://127.0.0.1:6017',MAX_IN_FLIGHT=cap,COLD_MAX_IN_FLIGHT=(12 if name=='fresh_adaptive' else cap),PACE_MS=pace,DB_PATH=context/'pacer.db',LOG_FILE=context/'pacer.log')
            env.update({'PACER_'+k:str(v) for k,v in values.items()})
            assert not is_ready(port)
            out=(context/'out.log').open('ab')
            err=(context/'err.log').open('ab')
            proc=subprocess.Popen([sys.executable,'-m','pacer'],cwd=root.parents[2]/'workspace/pacer',env=env,stdout=out,stderr=err,creationflags=subprocess.CREATE_NO_WINDOW)
            for _ in range(80):
                if is_ready(port):break
                if proc.poll() is not None: raise RuntimeError('pacer process failed')
                time.sleep(.25)
            else: raise RuntimeError('pacer ready timeout')
        set_route(port)
        yield port
    finally:
        set_route(6017)
        if proc is not None:
            proc.terminate()
            proc.wait(timeout=20)
        if out:out.close()
        if err:err.close()
def is_ready(port):
    try:return httpx.get(f'http://127.0.0.1:{port}/readyz',timeout=1,trust_env=False).is_success
    except httpx.HTTPError:return False
def watch(path,port,stop):
    with httpx.Client(timeout=2,trust_env=False) as cli,path.open('w',encoding='utf8') as f:
        while not stop.is_set():
            row={'at':now()}
            try:
                metrics=cli.get('http://127.0.0.1:6017/metrics').text.splitlines()
                row['engine']=[s for s in metrics if s.startswith(('vllm:num_requests_running','vllm:num_requests_waiting','vllm:prefix_cache_hits_total','vllm:prefix_cache_queries_total','vllm:generation_tokens_total','vllm:prompt_tokens_total'))]
                if port!=6017:row['pacer']=cli.get(f'http://127.0.0.1:{port}/queue/status').json()
            except Exception as e:row['error']=str(e)
            f.write(json.dumps(row,ensure_ascii=False)+'\n');f.flush()
            stop.wait(.4)

