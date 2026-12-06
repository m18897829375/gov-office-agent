"""Run earlier suites against candidate3 only; all products stay in this directory."""
from pathlib import Path
import sys,os,tempfile,subprocess,json
out=Path(__file__).resolve().parent
g=out.parent
suite=sys.argv[1]
if suite=='routes':
    h=out/'candidate3/harness-v1'
    e={**os.environ,'PYTHONDONTWRITEBYTECODE':'1','PYTHONPATH':os.pathsep.join(map(str,[h,h/'src',h/'tests'])),'HYPOTHESIS_STORAGE_DIRECTORY':str(out/'hypothesis-cache')}
    tests=['tests/test_s2_grounded_revision.py::test_both_routes_block_and_allow_edit','tests/test_review_flow.py::test_self_review_is_denied_and_audited','tests/test_review_flow.py::test_happy_path_submit_approve_finalize','tests/test_review_flow.py::test_audit_chain_detects_tamper','tests/test_business_mcp.py::test_idempotent_replay_is_one_write_one_business_one_dedup_trajectory']
    subprocess.run([sys.executable,'-m','pytest','-p','no:cacheprovider','-q',str(g/'test_routes.py'),*tests,'--junitxml='+str(out/'routes.xml')],cwd=h,env=e,check=True)
elif suite=='gate':
    with tempfile.TemporaryDirectory(dir=out) as d:
        p=Path(d)/'gate.json'
        subprocess.run([sys.executable,str(g.parent/'review/gate_cases.py'),str(out/'candidate3'),str(p)],check=True)
        (out/'gate10.json').write_bytes(p.read_bytes())
else:
    if suite=='archived':
        p=g/'archive.py'
        code=p.read_text('utf8').replace('candidate/harness-v1','post-field/candidate3/harness-v1').replace('out/"archived-regression.json"','out/"post-field/archived-regression.json"')
    elif suite=='replay':
        p=g/'replay.py'
        code=p.read_text('utf8').replace("else out/'candidate'","else out/'post-field/candidate3'").replace('(out/name).write_text',"(out/'post-field'/name).write_text")
    elif suite=='expanded':
        p=g/'extra_v2.py'
        code=p.read_text('utf8').replace("dest=out/'v2-evidence'","dest=out/'post-field'").replace("h=out/variant/'harness-v1'","h=out/'post-field'/variant/'harness-v1'")
    sys.argv=[str(p),'candidate3']
    exec(compile(code,str(p),'exec'),{'__name__':'__main__','__file__':str(p)})
