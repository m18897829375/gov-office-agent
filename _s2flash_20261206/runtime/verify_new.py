"""Same E235 browser, receipt, revision and review verifier for sealed new inputs."""
import importlib.util
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
FIELD = HERE.parents[1]/"_s2advance_20261206/field"
spec=importlib.util.spec_from_file_location("e235_verifier",FIELD/"verify.py")
verifier=importlib.util.module_from_spec(spec)
spec.loader.exec_module(verifier)

if __name__=="__main__":
    work=Path(sys.argv[1]).resolve()
    materials=Path(sys.argv[2]).resolve()
    original_read=verifier.read
    registered=original_read(work/"registered.json")
    import hashlib
    assert hashlib.sha256(materials.read_bytes()).hexdigest()==registered["source"]
    def read(path):
        if path==verifier.archive/"materials-v2.json":
            offset=registered.get("offset",0)
            records=original_read(materials)[offset:offset+registered["load"]]
            assert [c["id"] for c in records]==registered["cases"]
            assert all(type(c.get("sufficient")) is bool and isinstance(c.get("stratum"),str) for c in records)
            return records
        return original_read(path)
    verifier.read=read
    verifier.run(work)
