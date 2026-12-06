"""Seal the bounded cross-process S2 admission change over release01."""
from pathlib import Path
import difflib,hashlib,json,shutil
HERE=Path(__file__).resolve().parent
BASE=HERE.parents[1]/"repair/release01"
NEW=HERE/"candidate"
KEY="harness-v1/api/store.py"
PARENT="a1df893f4c1cb4b5e8e496050df05a7132e5452dc5270e229eb94437e9e75593"
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def save(p,v):p.write_text(json.dumps(v,ensure_ascii=False,indent=2),"utf8")
def replace(text,old,new):
    assert text.count(old)==1,old
    return text.replace(old,new)
if __name__=="__main__":
    assert sha(BASE/"sha256.json")==PARENT and not NEW.exists()
    original=json.loads((BASE/"sha256.json").read_bytes())
    for k,h in original.items():
        s=BASE/"candidate"/k;d=NEW/k
        assert sha(s)==h and d.resolve().is_relative_to(NEW)
        d.parent.mkdir(exist_ok=True,parents=True);shutil.copyfile(s,d)
    path=NEW/KEY
    before=path.read_text("utf8")
    after=replace(before,'SCHEMA = """','from api.errors import ApiError\n\nS2_WRITER_QUEUE_SECONDS = 30.0\n\nSCHEMA = """')
    after=replace(after,'def kernel_file_lock(path: Path, *, wait: bool):','def kernel_file_lock(path: Path, *, wait: bool, timeout: float | None = None):')
    after=replace(after,'    with path.open("a+b") as handle:','    deadline = None if timeout is None else time.monotonic() + timeout\n    with path.open("a+b") as handle:')
    after=replace(after,'fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB)','fcntl.LOCK_EX | (0 if wait and deadline is None else fcntl.LOCK_NB)')
    after=replace(after,'                if not wait:\n','                if not wait or (deadline is not None and time.monotonic() >= deadline):\n')
    a=after.index('        conn = self._conn()',after.index('    def serialize_notice_revision(self)'))
    b=after.index('\n    @contextmanager',a)
    after=after[:a]+'''        # Wait for another cooperating S2 writer before entering SQLite's busy
        # window. The DB reservation still orders us against other API writers.
        lock = self.path.with_name(self.path.name + ".s2-write.lock")
        with kernel_file_lock(lock, wait=True, timeout=S2_WRITER_QUEUE_SECONDS) as owner:
            if not owner:
                raise ApiError("tool_timeout", "S2 写入队列等待超时，请稍后重试",
                               {"reason": "s2_writer_queue_timeout"})
            conn = self._conn()
            try:
                try:
                    conn.execute("BEGIN IMMEDIATE")
                except sqlite3.OperationalError as exc:
                    code = getattr(exc, "sqlite_errorcode", None)
                    if code is None or (code & 0xff) not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                        raise
                    raise ApiError("tool_timeout", "S2 写入数据库正在使用，请稍后重试",
                                   {"reason": "s2_writer_database_busy"}) from exc
                yield
            finally:
                conn.close()
'''+after[b:]
    path.write_text(after,"utf8")
    manifest={k:sha(NEW/k) for k in original}
    changed=[k for k in original if original[k]!=manifest[k]]
    assert changed==[KEY]
    diff="".join(difflib.unified_diff(before.splitlines(True),after.splitlines(True),"a/"+KEY,"b/"+KEY))
    (HERE/"candidate.diff").write_bytes(diff.encode())
    save(HERE/"sha256.json",manifest)
    save(HERE/"seal.json",dict(files=len(manifest),changed=changed,manifest_sha256=sha(HERE/"sha256.json"),
        parent_manifest_sha256=PARENT,patch_sha256=sha(HERE/"candidate.diff"),before=original[KEY],after=manifest[KEY]))
