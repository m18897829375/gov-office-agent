"""Append reviewed text, keeping all prior bytes and refusing renumbering conflicts."""
import hashlib
import os
import re
import sys
from pathlib import Path
from observe import ROOT,save
log=Path.home()/"Desktop/workspace/tasks/experiment-log.md"
addition=(ROOT/"approved-log-append.md").read_bytes()
assert not addition.startswith(b"\xef\xbb\xbf")
def ids(data):
    return [int(i) for i in re.findall(rb"(?m)^#{1,6}\s+E(\d+)\b",data)]
new=ids(addition)
assert new
with log.open("r+b",buffering=0) as file:
    import msvcrt
    file.seek(0,2)
    eof=file.tell()
    msvcrt.locking(file.fileno(),msvcrt.LK_NBLCK,1)
    try:
        file.seek(0)
        original=file.read()
        assert len(original)==eof
        previous=ids(original)
        assert new==list(range(max(previous)+1,max(previous)+1+len(new)))
        suffix=b"\n" if original.endswith(b"\n") else b"\n\n"
        file.seek(0,2)
        file.write(suffix+addition)
        os.fsync(file.fileno())
        file.seek(0)
        updated=file.read()
        assert updated==original+suffix+addition
        save(ROOT/"log-append-proof.json",{"previous_bytes":len(original),"prefix_sha256":hashlib.sha256(original).hexdigest(),"prefix_unchanged":updated[:len(original)]==original,"added_ids":new,"appended_sha256":hashlib.sha256(suffix+addition).hexdigest()})
    finally:
        file.seek(eof)
        msvcrt.locking(file.fileno(),msvcrt.LK_UNLCK,1)
