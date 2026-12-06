import datetime,json,pathlib,re,subprocess,time,urllib.request
base=pathlib.Path(__file__).parent
pattern=re.compile(r'^vllm:(num_requests_running|num_requests_waiting|kv_cache_usage_perc|num_preemptions_total|prefix_cache_(?:queries|hits)_total)\{[^}]*\} (\S+)$')
def get(port,path):
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/{path}",timeout=4) as response:
        return response.read()
i=0
while not (base/'stop-monitor').exists():
    row={'utc':datetime.datetime.now(datetime.timezone.utc).isoformat()}
    try:
        ready=json.loads(get(6020,'readyz'))
        row['pacer']={k:ready.get(k) for k in ('ok','queue_depth','in_flight','effective_max_in_flight','cold_mode','drain_hold')}
    except Exception as ex: row['pacer_error']=str(ex)
    try:
        row['vllm']={m[1]:float(m[2]) for line in get(6017,'metrics').decode().splitlines() if (m:=pattern.match(line))}
    except Exception as ex: row['engine_error']=str(ex)
    if i%3==0:
        try:
            p=subprocess.run(['ssh','-i',str(pathlib.Path.home()/'.ssh/autodl_3090'),'-o','BatchMode=yes','-o','ConnectTimeout=4','-p','39924','root@connect.westd.seetacloud.com','nvidia-smi --query-gpu=temperature.gpu,utilization.gpu,memory.used --format=csv,noheader,nounits'],capture_output=True,text=True,timeout=8)
            row['gpu_temp_util_mem']=p.stdout.strip() if p.returncode==0 else f'rc={p.returncode}'
        except Exception as ex: row['gpu_error']=type(ex).__name__
    with (base/'samples.jsonl').open('a',encoding='utf-8') as f: f.write(json.dumps(row)+'\n')
    i+=1
    time.sleep(10)

