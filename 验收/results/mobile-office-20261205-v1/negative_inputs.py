"""Installed-route negative cases. No text is submitted to an inference service."""
import json,os,tempfile
from pathlib import Path
from fastapi.testclient import TestClient
from scripts.web_server import build_app
root=Path(__file__).resolve().parent
os.environ["GOV_SCENARIO_RUN_ROOT"]=tempfile.mkdtemp(dir=root,prefix="negative-inputs-")
app,rt,_=build_app(engine_kind="fixture")
fixture=Path(__import__("scenarios").__file__).parent/"e2e"/"fixtures"/"s2_demo.json"
data=json.loads(fixture.read_text(encoding="utf8"))["input"]
data.pop("references")
auth={"Authorization":"Bearer clerk-key"}
try:
    with TestClient(app) as c:
        for i,(name,raw) in enumerate([("附件.pdf",b"%PDF-1.7"),("损坏.docx",b"wrong"),("超限.txt",("甲"*8001).encode()),("空白.txt",b"   "),("无效编码.text",b"\xff")]):
            saved=c.post("/v1/library",params={"name":name},content=raw,headers=auth)
            assert saved.status_code==200,saved.text
            fid=saved.json()["id"]
            assert c.get(f"/v1/library/{fid}/versions/1",headers=auth).content==raw
            start=c.post("/v1/scenarios/tasks",headers={**auth,"Idempotency-Key":f"neg-{i}"},
                         json={"scenario":"S2","input":data,"library_files":[{"id":fid,"version":1}]})
            assert start.status_code==400,start.text
            print(name,start.status_code,start.json()["error"]["message"])
        extra=c.post("/v1/scenarios/tasks",headers={**auth,"Idempotency-Key":"count"},json={
                     "scenario":"S2","input":data,"library_files":[{"id":fid,"version":1}]*4})
        assert extra.status_code==400,extra.text
        print("四篇",extra.status_code,extra.json()["error"]["message"])
        assert c.get("/v1/scenarios/tasks",headers=auth).json()["items"]==[]
        print("created_tasks=0")
finally:
    rt.close()
