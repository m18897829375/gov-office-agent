"""Freeze an isolated checkout and deploy its own biz profile, recording every runtime file."""
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path
RUN=Path(__file__).resolve().parent
ROOT=RUN.parents[2]
DST=RUN/"frozen"
SRC=ROOT/"harness-v1"
CODE=DST/"harness-v1"
manifest=RUN/"frozen-files.json"
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
if len(sys.argv)>1 and sys.argv[1]=="verify":
    rows=json.loads(manifest.read_text(encoding="utf8"))
    bad=[key for key,val in rows.items() if not (DST/key).is_file() or digest(DST/key)!=val]
    added=[p.relative_to(DST).as_posix() for p in DST.rglob("*")
           if p.is_file() and p.suffix in (".py",".js",".yml",".yaml",".rego")
           and p.relative_to(DST).as_posix() not in rows]
    print(json.dumps({"files":len(rows),"changed":bad,"added_executable_inputs":added}))
    sys.exit(bool(bad or added))
DST.mkdir(exist_ok=False)
for rel in ["AGENTS.md","docs/office-business-contract.md"]:
    dst=DST/rel;dst.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(ROOT/rel,dst)
for folder in ["api","authz","context","controlplane","dsh","mcp","obs","ops","plugins","policy","review","sandbox","scenarios","scripts","src","supply","tools","training","web"]:
    for p in (SRC/folder).rglob("*"):
        rel=p.relative_to(SRC)
        if not p.is_file() or any(i.startswith("_") and i!="__init__.py" for i in rel.parts[:-1]):continue
        if {"evidence","dsh-home","node_modules","test","tests","runs","ingest-reports","probes"} & set(rel.parts):continue
        if p.suffix.lower() not in {".py",".json",".yaml",".yml",".rego",".js",".html",".css",".ps1",".md"}:continue
        if p.name.endswith("report.json"):continue
        dst=CODE/rel;dst.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(p,dst)
proc=subprocess.run([sys.executable,str(CODE/"dsh/setup_home.py"),"--json"],cwd=CODE,capture_output=True,check=True)
(RUN/"install.json").write_bytes(proc.stdout)
# DSH normalizes its generated root stub to LF on first launch. Freeze those
# exact bytes up front; settings in the independent patch are untouched.
stub=CODE/"dsh/dsh-home/profiles/biz/cordis.yml"
stub.write_bytes(stub.read_bytes().replace(b"\r\n",b"\n"))
paths={p.relative_to(DST).as_posix():digest(p) for p in DST.rglob("*") if p.is_file() and "__pycache__" not in p.parts}
manifest.write_text(json.dumps(paths,ensure_ascii=False,indent=2),encoding="utf8")
print(len(paths))

