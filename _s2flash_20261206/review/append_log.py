"""Append an evidence note once and verify all earlier bytes."""
from datetime import datetime
from hashlib import sha256
from pathlib import Path
import os,re,json,sys
BASE=Path(__file__).resolve().parents[1]
LOG=BASE.parents[1]/"workspace/tasks/experiment-log.md"
def append(src):
    title,body=src.read_text("utf8").split("\n",1)
    title=title.removeprefix("# ").strip()
    proof=src.with_suffix(".append.json")
    assert not proof.exists()
    old=LOG.read_bytes()
    content=old.decode("utf-8-sig")
    assert title not in content
    number=max(map(int,re.findall(r"(?m)^### E(\d+)",content)))+1
    def link(m):
        destination=(src.parent/m[1]).resolve()
        assert destination.exists(),destination
        return "]("+os.path.relpath(destination,LOG.parent).replace(os.sep,"/")+")"
    body=re.sub(r"\]\(([^)]+)\)",link,body)
    addition=f"\n\n### E{number}：{title}（2026-12-06）\n\n"+body.strip()+"\n"
    with LOG.open("ab") as out:
        assert out.tell()==len(old)
        out.write(addition.encode());out.flush();os.fsync(out.fileno())
    final=LOG.read_bytes()
    assert final==old+addition.encode()
    proof.write_text(json.dumps(dict(experiment=f"E{number}",previous_size=len(old),
        previous_sha256=sha256(old).hexdigest(),new_sha256=sha256(final).hexdigest(),
        time=datetime.now().astimezone().isoformat()),ensure_ascii=False,indent=2),"utf8")
    print(f"E{number}",proof)
if __name__=="__main__":append(Path(sys.argv[1]).resolve())
