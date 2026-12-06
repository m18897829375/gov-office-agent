"""Read-only live checks. SSH authentication stays in the local tunnel configuration."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import subprocess
import time
import httpx
import psutil

def ports():
    found = {c.laddr.port:c.pid for c in psutil.net_connections("tcp")
             if c.status == psutil.CONN_LISTEN and c.laddr.port in {6017,6020}}
    if set(found) != {6017,6020}:
        raise ValueError("missing route")
    tunnel = psutil.Process(found[6017])
    pacer = psutil.Process(found[6020])
    args = tunnel.cmdline()
    if tunnel.name().lower() != "ssh.exe" or "6017:127.0.0.1:6017" not in args:
        raise ValueError("unexpected engine tunnel")
    if "pacer" not in pacer.cmdline():
        raise ValueError("unexpected Pacer")
    target = next(x for x in args if re.fullmatch(r"[\w.-]+@[\w.-]+",x))
    port = args[args.index("-p")+1]
    ssh = ["ssh","-o","BatchMode=yes","-o","ConnectTimeout=4","-p",port]
    if "-i" in args:
        ssh += ["-i",args[args.index("-i")+1]]
    return ({"ssh_port":port,"tunnel_pid":tunnel.pid,"tunnel_started":tunnel.create_time(),
             "pacer_pid":pacer.pid,"pacer_started":pacer.create_time()},ssh+[target])

def sample():
    identity,ssh = ports()
    with httpx.Client(timeout=7,trust_env=False) as client:
        pacer = client.get("http://127.0.0.1:6020/queue/status").raise_for_status().json()
        model = client.get("http://127.0.0.1:6017/v1/models").raise_for_status().json()["data"]
        version = client.get("http://127.0.0.1:6017/version").raise_for_status().json()
        metrics = client.get("http://127.0.0.1:6017/metrics").raise_for_status().text
    counts = {}
    for name in ("num_requests_running","num_requests_waiting","request_success_total"):
        vals = re.findall(r"^vllm:"+name+r"\{[^}]+\} (\S+)",metrics,re.M)
        assert vals,name
        counts[name] = sum(map(float,vals))
    query = ("nvidia-smi --query-gpu=uuid,name,memory.total,utilization.gpu --format=csv,noheader,nounits && "
             "nvidia-smi --query-compute-apps=pid,process_name --format=csv,noheader")
    gpu = subprocess.run(ssh + [query],capture_output=True,text=True,timeout=12,check=True).stdout.strip().splitlines()
    same_config = json.loads((Path(__file__).resolve().parents[2] /
        "_s2repair_20261205/field-infra/20261206/pacer-initial.json").read_text("utf-8"))
    return {"utc":datetime.now(timezone.utc).isoformat(),**identity,
            "model":[{k:x.get(k) for k in ("id","root","max_model_len")} for x in model],
            "vllm":version,"gpu":gpu,"engine":counts,"pacer":{k:pacer[k] for k in
              ("in_flight","queue_depth","max_in_flight","effective_max_in_flight","cold_mode","config","stalled")},
            "same_pacer_config":same_config["config"]==pacer["config"] and same_config["max_in_flight"]==pacer["max_in_flight"],
            "idle": (len(gpu)==2 and gpu[1].endswith("VLLM::EngineCore") and int(gpu[0].rsplit(",",1)[1])==0 and
                counts["num_requests_running"]==counts["num_requests_waiting"]==pacer["in_flight"]==pacer["queue_depth"]==0)}

if __name__=="__main__":
    ap=argparse.ArgumentParser()
    ap.add_argument("file",type=Path)
    ap.add_argument("--samples",type=int,default=1)
    ap.add_argument("--interval",type=int,default=5)
    args=ap.parse_args()
    with args.file.open("x",encoding="utf8") as out:
        for i in range(args.samples):
            if i: time.sleep(args.interval)
            try:
                s=sample()
            except (subprocess.SubprocessError,httpx.HTTPError,OSError) as exc:
                s={"utc":datetime.now(timezone.utc).isoformat(),"idle":False,
                   "error":type(exc).__name__,"return_code":getattr(exc,"returncode",None)}
            print(json.dumps(s,ensure_ascii=False),file=out,flush=True)
            print(s["utc"],s.get("ssh_port"),s.get("gpu"),s.get("model"),s["idle"],s.get("error"),flush=True)
