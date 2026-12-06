"""Optional single guided revision after the separately retained first-draft holdout result."""
import datetime as dt
import json
from pathlib import Path
import httpx
root=Path(__file__).resolve().parent
d=root/"holdout/library-01"
def read(p):return json.loads(p.read_text(encoding="utf8"))
def save(p,x):p.write_text(json.dumps(x,ensure_ascii=False,indent=2),encoding="utf8")
initial=read(d/"result.json")
if (d/"revision-request.json").exists():raise SystemExit("already attempted")
b=initial.get("body") or {}
if b.get("state")!="draft" or not b.get("task_id"):raise SystemExit("no draft eligible for a guided revision")
data=read(d/"input.json")
diagnoses=[str(x.get("message")) for x in (b.get("validation") or {}).get("issues",[])]
if not diagnoses:raise SystemExit("inspect the source and draft before further action")
msg={"instruction":"请按任务单和国家图书馆《办证须知》原文修订正文。现有问题为“"+"；".join(diagnoses)+"”。在第一段写明“依据《"+data["elements"]["basis"][0]+"》”，具体复述材料中的办理区别；保留任务单给定期限、主送与内部联络。删除其他报送、收费和时限要求。请写入实际修改的正文，核验后提交。","submit":True}
save(d/"revision-request.json",msg)
url="http://127.0.0.1:3193/v1/scenarios/tasks/"+b["task_id"]
with httpx.Client(headers={"Authorization":"Bearer clerk-key"},timeout=380) as client:
    res=client.post(url+"/messages",json=msg)
    save(d/"revision-response.json",res.json())
    end=dt.datetime.now(dt.timezone.utc)
    (d/"revision-end.txt").write_text(end.isoformat(),encoding="utf8")
    save(d/"after-revision-detail.json",client.get(url).json())
    save(d/"after-revision-sessions.json",client.get(url+"/sessions").json())
    print(res.status_code,res.json().get("state"),(end-dt.datetime.fromisoformat(initial["start"])).total_seconds())

