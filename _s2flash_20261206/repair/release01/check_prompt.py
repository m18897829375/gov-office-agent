import hashlib,json,subprocess,sys
from pathlib import Path
r=Path(__file__).resolve().parent
p=r.parents[1]/'runtime/prompt01'
def render(tree):
    return json.loads(subprocess.check_output([sys.executable,'-B',str(p/'check.py'),str(tree)]))
live=render(r/'candidate')
reference=render(p/'candidate')
assert live==reference
checks={k:hashlib.sha256(v.encode()).hexdigest() for k,v in live.items()}
(r/'render-checks.json').write_text(json.dumps(checks,indent=2),'utf8')
print(len(checks),'identical rendered taskbooks')
