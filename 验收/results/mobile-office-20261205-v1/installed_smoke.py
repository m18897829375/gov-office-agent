"""Start the installed web application without a model request; verify authenticated file routes."""
from contextlib import closing
import hashlib, json, os, socket, sys, tempfile, threading, time
from pathlib import Path
import httpx, uvicorn
from scripts import web_server
from api import file_library
from scenarios import word_export
out=Path(__file__).resolve().parent
target=Path(sys.prefix).parent
installed=target/"app"/"harness-v1"
for mod in (web_server,file_library,word_export):
    assert Path(mod.__file__).resolve().is_relative_to(installed)
os.environ["GOV_SCENARIO_RUN_ROOT"]=tempfile.mkdtemp(prefix="installed-smoke-",dir=out)
with closing(socket.socket()) as sock:
    sock.bind(("127.0.0.1",0));port=sock.getsockname()[1]
app,rt,_=web_server.build_app(port=port)
server=uvicorn.Server(uvicorn.Config(app,host="127.0.0.1",port=port,log_level="warning"))
thread=threading.Thread(target=server.run,daemon=True);thread.start()
try:
    for _ in range(150):
        if server.started:break
        time.sleep(.05)
    with httpx.Client(base_url=f"http://127.0.0.1:{port}") as client:
        assert "据此起草公文" in client.get("/").text
        script=client.get("/library.js");script.raise_for_status()
        assert script.content==(installed/"web/library.js").read_bytes()
        assert client.get("/v1/library").status_code==401
        auth={"Authorization":"Bearer clerk-key"}
        meta=client.get("/v1/scenarios/meta",headers=auth).json()
        assert meta["engine"]["kind"]=="dsh"
        raw="安装验证".encode("utf8")
        r=client.post("/v1/library",params={"name":"部署.text"},content=raw,headers=auth)
        r.raise_for_status()
        version=r.json()
        attachment=client.get(f"/v1/library/{version['id']}/versions/1",headers=auth)
        assert attachment.content==raw
        print(json.dumps({"installed":str(installed),"port":port,"engine":meta["engine"],"source_route":r.status_code,"attachment_sha256":hashlib.sha256(raw).hexdigest(),"no_model_requests":True},ensure_ascii=False))
finally:
    server.should_exit=True
    thread.join(5)
    rt.close()
