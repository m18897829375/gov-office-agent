"""Read the live frozen run without retrying any request or altering a business state."""
import json
from pathlib import Path
import httpx
root=Path(__file__).resolve().parent
def read(p):return json.loads(p.read_text(encoding="utf-8-sig"))
def save(p,data):p.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding="utf8")
rows=[]
with httpx.Client(base_url="http://127.0.0.1:3193",headers={"Authorization":"Bearer clerk-key"}) as client:
    for ev in read(root/"verified-evidence.json"):
        if ev["http"]==201:continue
        resource="/v1/scenarios/tasks/"+ev["task"]
        d=client.get(resource).json()
        folder=root/"cases"/ev["case"]
        versions=[]
        for n in range(1,d["current_revision"]+1):
            r=client.get(resource+f"/revisions/{n}").json()
            versions.append({"revision":n,"sha256":r.get("artifact_digest"),"session":r.get("dsh_session_id"),"path":r.get("artifact_path")})
        row={"case":ev["case"],"original_http":ev["http"],"task":ev["task"],"current_state":d["state"],"initial_session":ev["session"],"exit":ev["session_exit_code"],"num_versions":len(versions),"versions":versions}
        save(folder/"failed-http-server-state.json",row)
        rows.append(row)
save(root/"failed-http-server-states.json",rows)
print(len(rows),"failed HTTP,",sum(x["num_versions"]>0 for x in rows),"with persisted drafts")

