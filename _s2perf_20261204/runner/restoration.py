import datetime,hashlib,json,pathlib,socket,httpx
from cell import root,save,now
def hashf(p):return hashlib.sha256(p.read_bytes()).hexdigest()
original=root.parents[1]/'harness-v1/dsh/dsh-home/profiles/biz/cordis.patch.yml'
with httpx.Client(trust_env=False,timeout=5) as c:
    models=c.get('http://127.0.0.1:6017/v1/models'); health=c.get('http://127.0.0.1:6017/health')
    q=c.get('http://127.0.0.1:6020/queue/status').json()
open_ports={}
for port in [3321,3322,6325]:
    with socket.socket() as s:
        s.settimeout(.5);open_ports[str(port)]=s.connect_ex(('127.0.0.1',port))==0
check=dict(at=now(),production_profile_sha256=hashf(original),reference_sha256=hashf(root/'profile.base'),engine_health=health.status_code,engine_models=[o['id'] for o in models.json()['data']],pacer_in_flight=q['in_flight'],pacer_queued=q['queue_depth'],pacer_effective=q['effective_max_in_flight'],pacer_config=q['config'],experiment_ports_open=open_ports)
save(root/'restoration.json',check)
assert check['production_profile_sha256']==check['reference_sha256'] and health.is_success and not any(open_ports.values()) and q['queue_depth']==q['in_flight']==0
print('state verified')
