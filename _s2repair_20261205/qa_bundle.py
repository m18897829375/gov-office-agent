from pathlib import Path
import json, os, shutil, subprocess, sys
from qa_versions import area,sha,stage,write
def main(v,tag):
    q=area/'qa'/v/tag
    q.mkdir(parents=True,exist_ok=False)
    work=q/'work'
    for rel,d in stage(v).items():
        dest=work/rel
        dest.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(area/v/rel,dest)
        assert sha(dest)==d,rel
    h=work/'harness-v1'
    b=h/'deploy/bundle'
    shared=area/'shared/deployment-bundle'
    for folder in ['wheels','wheels-linux-cp311','wheels-linux-cp312']:
        wheel_files=sorted((shared/folder).glob('*.whl'))
        assert wheel_files,folder
        (b/folder).mkdir()
        for w in wheel_files:
            os.link(w,b/folder/w.name)
    shutil.copytree(area/'shared/s3-eval',work/'s3-eval')
    env=dict(os.environ,PYTHONUTF8='1',PYTHONDONTWRITEBYTECODE='1',PIP_NO_INDEX='1',AGENT_EVAL_ROOT=str(work/'agent-eval-v1'),GOV_TEST_BUNDLE_ROOT=str(b))
    with (q/'build.log').open('wb') as out:
        build=subprocess.run([sys.executable,str(b/'build_bundle.py'),'--reuse-wheels'],cwd=h,env=env,stdout=out,stderr=subprocess.STDOUT)
    results={'build':build.returncode}
    if not build.returncode:
        with (q/'pytest.log').open('wb') as out:
            results['pytest']=subprocess.run([sys.executable,'-m','pytest','-q','--tb=short','-ra','-p','no:cacheprovider','--junitxml',str(q/'pytest.xml'),'tests/test_bundle_manifest.py'],cwd=h,env=env,stdout=out,stderr=subprocess.STDOUT).returncode
    write(q/'exit-codes.json',results)
    return max(results.values())
if __name__=='__main__':sys.exit(main(*sys.argv[1:]))
