"""Offline replay of the legacy public descriptors and both startup probe branches."""
from pathlib import Path
import contextlib
import io
import json
import os
import sys
from unittest import mock

def test_legacy(root,output):
    from fastapi.testclient import TestClient
    import scripts.web_server as server
    os.environ["GOV_SCENARIO_RUN_ROOT"]=str(output/"legacy-state")
    app,_,_=server.build_app(engine_kind="dsh")
    with TestClient(app) as client:
        health=client.get("/v1/healthz").json()
        registry=client.get("/v1/models",headers={"Authorization":"Bearer clerk-key"}).json()
        meta=client.get("/v1/scenarios/meta",headers={"Authorization":"Bearer clerk-key"}).json()
    result=dict(public_health_model=health["model"],public_registry_active=registry["active"],
                scenario_model=meta["engine"]["model"])
    response=mock.MagicMock()
    response.__enter__.return_value.status=200
    with mock.patch.object(server.urllib.request,"urlopen",return_value=response) as opener:
        assert server.engine_health()
        target=opener.call_args.args[0]
        req=server.urllib.request.Request(target)
        result["probe"]=dict(url=target,method=req.get_method(),has_body=req.data is not None,headers=dict(req.header_items()))
    assert result["public_health_model"]==result["public_registry_active"]=="moe-a3b"
    assert result["scenario_model"]=="dsh/deepseek-flash"
    return result

def test_current(root,output):
    import scripts.web_server as server
    os.environ["FLASH_RELAY_PORT"]="1"
    os.environ["FLASH_RELAY_TOKEN"]="temporary-offline-value"
    with contextlib.redirect_stderr(io.StringIO()),mock.patch.object(server,"engine_health",side_effect=AssertionError("local model was contacted")),mock.patch.object(server,"flash_relay_health",return_value=False) as check:
        assert server.main(["--engine","dsh"])==2 and check.call_count==1
    with mock.patch.object(server,"engine_health",side_effect=AssertionError("local model was contacted")),mock.patch.object(server,"flash_relay_health",return_value=True),mock.patch.object(server,"build_app",side_effect=StopIteration) as reached:
        try: server.main(["--engine","dsh","--dsh-home",str(root.parent.parent/"home")])
        except StopIteration:pass
        assert reached.call_count==1
    return dict(unavailable_relay_exit=2,ready_relay_reaches_build=True,local_engine_probes=0,
                real_public_surfaces=json.loads((root.parent.parent/"public-model-identity.json").read_bytes())["registry"]["active"])

if __name__=="__main__":
    here=Path(__file__).resolve().parent
    name=sys.argv[1]
    work=here/"runs"/("offline02" if name=="legacy" else "offline-flashhealth02")
    root=work/"work/harness-v1"
    out=here/"relay-local-qa"
    sys.path[:0]=[str(root),str(root/"src")]
    result=(test_legacy if name=="legacy" else test_current)(root,out)
    with (out/(name+"-startup.json")).open("x",encoding="utf8") as f:json.dump(result,f,indent=2)
    print(result)
