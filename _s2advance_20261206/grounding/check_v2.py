"""Run the archived programs with imports confined to candidate2 and outputs under v2-evidence."""
from pathlib import Path
import json,sys
out=Path(__file__).resolve().parent
dest=out/'v2-evidence'
def run(name,replacements,argv):
    path=out/name
    code=path.read_text('utf8')
    for before,after in replacements:
        assert before in code,before
        code=code.replace(before,after)
    sys.argv=argv
    exec(compile(code,str(path),'exec'),{'__file__':str(path),'__name__':'__main__'})
if sys.argv[1]=='replay':
    run('replay.py',[("else out/'candidate'","else out/'candidate2'"),("(out/name).write_text","(out/'v2-evidence'/name).write_text")],['replay.py','candidate2'])
else:
    run('archive.py',[('candidate/harness-v1','candidate2/harness-v1'),('out/"archived-regression.json"','out/"v2-evidence/archived-regression.json"')],['archive.py'])
