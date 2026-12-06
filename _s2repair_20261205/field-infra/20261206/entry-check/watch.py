import datetime,json,pathlib,re,subprocess,time,urllib.request
base=pathlib.Path(__file__).parent
def fetch(port,path):
    with urllib.request.urlopen(f'http://127.0.0.1:{port}/{path}',timeout=2) as r:return r.read()
idle=None
last=None
previous=None
while not (base/'stop').exists():
    start=time.monotonic()
    row={'utc':datetime.datetime.now(datetime.timezone.utc).isoformat()}
    try:
        p=json.loads(fetch(6020,'readyz'))
        row.update({k:p[k] for k in ('ok','in_flight','queue_depth','effective_max_in_flight')})
        metrics=fetch(6017,'metrics').decode()
        for k in ('num_requests_running','num_requests_waiting','request_success_total'):
            row[k]=sum(float(v) for v in re.findall(r'^vllm:'+k+r'\{[^}]+\} (\S+)',metrics,re.M))
        args=['ssh','-i',str(pathlib.Path.home()/'.ssh/autodl_3090'),'-o','BatchMode=yes','-o','ConnectTimeout=3','-p','39924','root@connect.westd.seetacloud.com','nvidia-smi --query-gpu=utilization.gpu,temperature.gpu --format=csv,noheader,nounits; nvidia-smi --query-compute-apps=pid,process_name --format=csv,noheader']
        lines=subprocess.check_output(args,timeout=4,stderr=subprocess.DEVNULL,text=True).strip().splitlines()
        row['gpu_util'],row['temp']=map(int,lines[0].split(','))
        row['gpu_processes']=lines[1:]
        clear=row['ok'] and all(row[k]==0 for k in ('in_flight','queue_depth','num_requests_running','num_requests_waiting','gpu_util')) and all('1613, VLLM::EngineCore'==x for x in lines[1:]) and previous in (None,row['request_success_total'])
        previous=row['request_success_total']
        if not clear or last is None or start-last>10:idle=None
        if clear and idle is None:idle=start
        row['idle_s']=round(start-idle,2) if idle is not None else 0
        if row['idle_s']>120 and not (base/'first-idle.json').exists():(base/'first-idle.json').write_text(json.dumps(row),encoding='utf8')
    except Exception as ex:
        row['error']=str(ex);idle=None
    last=start
    with (base/'samples.jsonl').open('a',encoding='utf8') as f:f.write(json.dumps(row)+'\n')
    time.sleep(max(0,5-(time.monotonic()-start)))

