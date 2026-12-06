"""Snapshot server state for failed HTTP requests; never create the task again."""
import json
import re
import httpx
from pathlib import Path
from replay import CASES,BASE,save
with httpx.Client(base_url=BASE,headers={"Authorization":"Bearer clerk-key"}) as client:
    for folder in CASES.iterdir():
        result=json.loads((folder/"result.json").read_text(encoding="utf8"))
        if result["http"]==201: continue
        message=result["body"]["error"]["message"]
        meta_path=Path(re.search(r"evidence: (.+?meta.json)\)",message).group(1))
        meta=json.loads(meta_path.read_text(encoding="utf8"))
        task=meta["business_task_id"]
        fresh=client.get("/v1/scenarios/tasks/"+task).json()
        sessions=client.get("/v1/scenarios/tasks/"+task+"/sessions").json()
        record={"task":task,"initial_session":meta["session_id"],"tool_meta":str(meta_path),"http_status":result["http"],"server_view":fresh,"registered_sessions":sessions}
        save(folder/"reconciled.json",record)
        print(folder.name,task,fresh.get("state"),fresh.get("current_revision"),len(sessions.get("items",[])))
    d=CASES/"new-07"/"browser-diagnostic"
    d.mkdir(exist_ok=True)
    task="task-0007"
    save(d/"detail.json",client.get("/v1/scenarios/tasks/"+task).json())
    save(d/"sessions.json",client.get("/v1/scenarios/tasks/"+task+"/sessions").json())
    save(d/"instrumentation.json",{"case":"new-07","cohort":"extra browser diagnostic excluded from first 20","task":task,"browser_time_verified":False,"error":"Playwright Network.getResponseBody failed after the page navigated. Separate batch HTTP call overlaps this case; both tasks were retained.","screenshot":"../workbench-input.png"})

