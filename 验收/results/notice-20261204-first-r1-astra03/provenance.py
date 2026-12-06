"""Freeze candidate B preflight provenance before the formal batch."""
import hashlib, json
import httpx
from observe import ROOT,BASE,HEAD,read,save
h=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
meta=httpx.get(BASE+"/v1/scenarios/meta",headers=HEAD).json()["engine"]
assert meta["kind"]=="dsh" and meta["profile"]=="biz" and meta["mock"] is False and meta["ready"]
assert str(ROOT/"frozen") in meta["dsh_home"]
save(ROOT/"engine.json",meta)
assert httpx.get(BASE+"/app.js").content==(ROOT/"frozen/harness-v1/web/app.js").read_bytes()
models={}
for port in (6017,6020):
 r=httpx.get(f"http://127.0.0.1:{port}/v1/models"); r.raise_for_status();models[str(port)]=[m["id"] for m in r.json()["data"]]
a=ROOT.parent/"notice-20261204-first-r1-astra01"
hold=ROOT.parent/"s2-first-draft-20261204-holdout"/"manifest.json"
extra=ROOT.parent/"s2-first-draft-20261204-supplement-c"/"manifest.json"
assert h(hold)=="19df64a18f4d7cd1366f8804878e8e9171439d76fc81b6f2b444afb35c4669da"
assert h(extra)=="b801d397ef52b56c1791141b5420effffa476c6d601aa86443ef6651f196e1a8"
save(ROOT/"provenance.json",{"models":models,"live_web_js_sha256":h(ROOT/"frozen/harness-v1/web/app.js"),"blind_main_manifest":h(hold),"blind_supplement_manifest":h(extra),"frozen_manifest":h(ROOT/"frozen-files.json"),"browser":h(ROOT/"observe_v2.py"),"rules":h(ROOT/"预注册.md"),"profile_sha256":h(ROOT/"frozen/harness-v1/dsh/dsh-home/profiles/biz/cordis.patch.yml"),"installed_skill":h(ROOT/"frozen/harness-v1/dsh/dsh-home/skills/s2-doc-draft/SKILL.md"),"browser_nav_preflight":{"run":a.name,"task":"instrument-check","result_sha256":h(a/"instrument-check/result.json"),"code_observer_sha256":h(a/"observe_v2.py")}})
