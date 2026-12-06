"""Route the E235 independent verifier to the frozen old or new case file."""
import json
from pathlib import Path
import subprocess
import sys

here=Path(__file__).resolve().parent
root=here.parents[2]
work=Path(sys.argv[1])
registered=json.loads((work/"registered.json").read_bytes())
if registered["kind"]=="old":
    verifier=root/"_s2advance_20261206/field/verify.py"
    argv=[sys.executable,"-B",str(verifier),str(work)]
else:
    verifier=here.parents[1]/"runtime/verify_new.py"
    argv=[sys.executable,"-B",str(verifier),str(work),str(here.parent/"sealed/runner.json")]
subprocess.run(argv,check=True)
