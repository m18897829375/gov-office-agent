"""Read only the designated DSH notice or same-instance readiness marker; no network."""
import argparse
import json
import os
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from design import HERE

INSTANCE='gpu-env-21641'
def current_roots():
    return [p.resolve() for p in (HERE.parents[1],HERE.parents[2]/'workspace') if p.is_dir()]

def denied(text):
    return bool(re.search(r'(?:环境|配置|部署|服务|模型|引擎|GPU)\s*(?:尚未|仍未|还未|未|没有|不)(?:完成|就绪|配置|启动|通过)|(?:配置|部署|启动|健康检查)失败|not[- ]ready',text,re.I))

def positive(text):
    return bool(re.search(r'(?:配置|部署)(?:已)?完成|(?:GPU|环境|引擎|服务)(?:已)?就绪|GPU[-_ ]ENV[-_ ]READY',text,re.I)) and not denied(text)

def exact_route(text):
    return bool(re.search(r'(?<![a-z0-9])moe[-_ ]a3b(?![a-z0-9])',text,re.I)
                and re.search(r'(?<![0-9])6017(?![0-9])',text))

def signal(db,marker):
    db_ok=False
    if db.is_file():
        with closing(sqlite3.connect(db.resolve().as_uri()+'?mode=ro',uri=True)) as conn:
            db_ok=any(positive(name or '') and exact_route(name or '') for (name,) in conn.execute(
                'select title from notices where source=? and session=?',('DSH',INSTANCE)))
    inbox_ok=False
    for notice in (db.parent/'inbox').glob('*.json'):
        try:
            payload=json.loads(notice.read_text('utf-8-sig'))
        except (OSError, ValueError): continue
        if not isinstance(payload,dict) or payload.get('source')!='DSH' or payload.get('session')!=INSTANCE: continue
        title=str(payload.get('title',''))
        if str(payload.get('turn','')).isdecimal() and positive(title) and exact_route(title):
            inbox_ok=True
            break
    marker_ok=False
    if marker and marker.is_file():
        p=marker.resolve()
        if p.name!='GPU-ENV-READY.md' or not any(p.is_relative_to(root) for root in current_roots()): raise ValueError('unexpected marker path')
        s=p.read_text('utf-8-sig')
        marker_ok=bool(re.search(r'(?<!\d)21641(?!\d)',s)) and not denied(s) and exact_route(s) and bool(re.search(r'https?://[^\s/]+:6017(?:/|\b)',s,re.I))
    return dict(instance=INSTANCE,matching_notice=db_ok,matching_inbox=inbox_ok,matching_marker=marker_ok,
                dsh_ready=db_ok or marker_ok or inbox_ok,authorizes_gpu_probe=False)

if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('--marker',type=Path)
    a=ap.parse_args()
    print(json.dumps(signal(Path(os.environ['LOCALAPPDATA'])/'Codex/DshEvents/status.sqlite',a.marker or HERE.parents[1]/'GPU-ENV-READY.md')))

def idle_window(samples):
    """Judge supplied telemetry only. A collector must establish process ownership separately."""
    first=prev=None
    for sample in samples:
        now=sample['monotonic_s']
        clean=(sample.get('instance')=='21641' and sample.get('metrics_verified') is True
               and sample.get('engine_running')==0 and sample.get('engine_waiting')==0
               and sample.get('pacer_in_flight')==0 and sample.get('pacer_queue')==0
               and sample.get('foreign_work') is False and sample.get('gpu_probe_ok') is True
               and sample.get('all_gpu_compute_idle') is True)
        if prev is not None and not (0<now-prev<=10): first=None
        if not clean: first=None
        elif first is None: first=now
        prev=now
    elapsed=0 if first is None else prev-first
    return {'seconds':elapsed,'qualifies':elapsed>120}
