"""Run the existing affected suites against a disposable, hash-checked checkout."""
import hashlib,json,os,subprocess,sys,tempfile
from pathlib import Path
r=Path(__file__).resolve().parent
v=sys.argv[1]
src=(r.parent if v in ("C","D") else r)/v
q=(r.parent if v in ("C","D") else r)/"qa"/(v if v.startswith("D-debug") else v[0])
env={k:v for k,v in os.environ.items() if not k.startswith(("GOV_","DSH_","BIZ_","OPENAI_","DEEPSEEK_"))}
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
    root=Path(folder)
    for rel,sha in json.loads((q/"sha256.json").read_bytes()).items():
        if not rel.startswith("harness-v1/"): continue
        data=(src/rel).read_bytes()
        assert hashlib.sha256(data).hexdigest()==sha
        dest=root/rel
        dest.parent.mkdir(parents=True,exist_ok=True)
        dest.write_bytes(data)
    h=root/"harness-v1"
    env.update(PYTHONDONTWRITEBYTECODE="1",PYTHONUTF8="1",GOV_DSH_REPO=str(h),GOV_DSH_HOME=str(root/"dsh-home"))
    checks=["test_notice_first_draft.py","test_dsh_generator.py","test_business_mcp.py","test_creation_retry.py","test_s2_grounded_revision.py","test_api_scenarios.py","test_web_dsh.py","test_web_server_profile_name.py"]
    cmd=[sys.executable,"-m","pytest","-q","--disable-warnings","--tb=short","-p","no:cacheprovider",*[str(h/"tests"/c) for c in checks if (h/"tests"/c).exists()]]
    with (r/"qa"/(v+"-pytest.log")).open("w",encoding="utf8") as out:
        out.write(" ".join(cmd)+"\n");out.flush()
        code=subprocess.run(cmd,cwd=h,env=env,stdout=out,stderr=subprocess.STDOUT).returncode
    print(v,code)
    sys.exit(code)

