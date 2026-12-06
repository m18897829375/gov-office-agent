"""Prepare a one-file experimental admission change; preserve the original SQLite reservation."""
import difflib,hashlib,json
from pathlib import Path
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]/"repair/release01/candidate/harness-v1"
orig=ROOT/"api/store.py"
before=orig.read_text("utf8")
start=before.index('        conn = self._conn()',before.index('    def serialize_notice_revision(self)'))
end=before.index('\n    @contextmanager',start)
old=before[start:end]
new='''        # Queue competing S2 workers before starting SQLite's five-second busy
        # window. Keep BEGIN IMMEDIATE for ordering against existing API writers.
        with kernel_file_lock(self.path.with_suffix(".s2-write.lock"), wait=True):
            conn = self._conn()
            try:
                conn.execute("BEGIN IMMEDIATE")
                yield
            finally:
                conn.close()
'''
after=before[:start]+new+before[end:]
(HERE/"store_after.py").write_text(after,"utf8")
(HERE/"candidate.diff").write_text("".join(difflib.unified_diff(before.splitlines(True),after.splitlines(True),"a/api/store.py","b/api/store.py")),"utf8")
print(hashlib.sha256((HERE/"candidate.diff").read_bytes()).hexdigest())
