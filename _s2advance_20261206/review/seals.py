"""Check all frozen version files against their stored seals without writing to the trees."""
from pathlib import Path
import hashlib
import json
ROOT=Path(__file__).resolve().parents[2]
OLD=ROOT/"_s2repair_20261205"
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()

def check():
    dirs=[(v,OLD/v,OLD/f"qa/{v}/sha256.json") for v in "ABCD"]
    for name,key in [("C-entry","C"),("D-entry","D")]+[(s,s) for s in ("D-debug","D-debug2","D-debug3","D-debug4")]:
        dirs.append((name,OLD/"entryfix-20261206"/name,OLD/f"entryfix-20261206/qa/{key}/sha256.json"))
    dirs.extend([
        ("grounding-v1",ROOT/"_s2advance_20261206/grounding/candidate",ROOT/"_s2advance_20261206/grounding/after.json"),
        ("grounding-v2",ROOT/"_s2advance_20261206/grounding/candidate2",ROOT/"_s2advance_20261206/grounding/v2-evidence/sha256.json"),
        ("delivery",ROOT/"_s2advance_20261206/delivery/candidate",ROOT/"_s2advance_20261206/delivery/sha256.json")
    ])
    results=[]
    for label,src,manifest in dirs:
        hashes=json.loads(manifest.read_bytes())
        mismatches=[name for name,digest in hashes.items() if not (src/name).is_file() or sha(src/name)!=digest]
        assert not mismatches,(label,mismatches)
        results.append({"label":label,"files":len(hashes),"manifest":sha(manifest),"mismatches":mismatches})
    return results
if __name__=="__main__":print(json.dumps(check(),ensure_ascii=False,indent=2))
