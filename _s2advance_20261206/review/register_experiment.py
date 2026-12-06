"""Append the checked report once; preserve the previous bytes and record both hashes."""
from datetime import datetime
from hashlib import sha256
from pathlib import Path
import json
import os
import re

HERE=Path(__file__).resolve().parent
ROOT=HERE.parent
LOG=ROOT.parents[1]/"workspace/tasks/experiment-log.md"
REPORT=ROOT/"实验结论.md"
TITLE="S2 同稿归因、交办校验和桌面首屏的 5/20 路实测"
def digest(b):return sha256(b).hexdigest()

def append():
    original=LOG.read_bytes()
    text=original.decode("utf-8-sig")
    if TITLE in text:raise RuntimeError("Experiment is already registered")
    number=max(int(i) for i in re.findall(r"(?m)^### E(\d+)",text))+1
    # Rewrite report-relative Markdown targets for the experiment log's location.
    report=REPORT.read_text("utf8").split("\n",1)[1].strip()
    report=re.sub(r"(?m)^## ", "#### ", report)
    def link(match):
        subpath=match[1]
        source=(ROOT/subpath).resolve()
        if not source.exists():raise FileNotFoundError(source)
        return "]("+os.path.relpath(source,LOG.parent).replace(os.sep,"/")+")"
    report=re.sub(r"\]\(([^)]+)\)",link,report)
    appendix=f"\n\n### E{number}：{TITLE}（2026-12-06）\n\n"+report+"\n"
    record=HERE/"log-append.json"
    assert not record.exists()
    with LOG.open("ab+") as f:
        f.seek(0,2)
        assert f.tell()==len(original)
        f.write(appendix.encode("utf8"));f.flush();os.fsync(f.fileno())
    now=LOG.read_bytes()
    assert now[:len(original)]==original and now[len(original):]==appendix.encode("utf8")
    out={"experiment":f"E{number}","path":str(LOG),"previous_bytes":len(original),
         "previous_sha256":digest(original),"appended_bytes":len(now)-len(original),
         "append_sha256":digest(appendix.encode("utf8")),"new_sha256":digest(now),
         "time":datetime.now().astimezone().isoformat(),"previous_bytes_unchanged":True}
    record.write_text(json.dumps(out,ensure_ascii=False,indent=2),"utf8")
    print(f"E{number}",out["appended_bytes"])
if __name__=="__main__":append()
