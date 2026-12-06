"""Local file library. Every operation is scoped to the authenticated owner."""
from contextlib import contextmanager, closing
from pathlib import Path
import sqlite3
import time
from uuid import uuid4

from review.state import ReviewNotFound, StateConflict

MAX_BYTES = 20 * 1024 * 1024
WEEK = 7 * 86400


class FileLibrary:
    def __init__(self, path):
        self.path = path
        with closing(sqlite3.connect(path)) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS library_files (
                    id TEXT PRIMARY KEY, tenant TEXT NOT NULL, owner TEXT NOT NULL,
                    current INTEGER NOT NULL, deleted REAL);
                CREATE TABLE IF NOT EXISTS library_versions (
                    file_id TEXT NOT NULL, version INTEGER NOT NULL, name TEXT NOT NULL,
                    body BLOB NOT NULL, visible INTEGER NOT NULL, lease REAL DEFAULT 0,
                    PRIMARY KEY(file_id,version));
            """)

    @contextmanager
    def transaction(self):
        with closing(sqlite3.connect(self.path, timeout=15)) as db:
            db.row_factory = sqlite3.Row
            with db:
                db.execute("BEGIN IMMEDIATE")
                self.collect(db)
                yield db

    @staticmethod
    def collect(db):
        now = time.time()
        db.execute("DELETE FROM library_files WHERE deleted <= ?", (now - WEEK,))
        db.execute("""DELETE FROM library_versions AS v WHERE lease <= ?
            AND (visible=0 OR NOT EXISTS (SELECT 1 FROM library_files f WHERE f.id=v.file_id))
            AND NOT EXISTS (
                SELECT 1 FROM (SELECT input_json AS data FROM review_tasks UNION ALL
                               SELECT input_snapshot FROM revisions WHERE input_snapshot IS NOT NULL) AS inputs,
                               json_each(inputs.data,'$.references') AS ref
                WHERE json_extract(ref.value,'$.doc_id')='lib-'||v.file_id||'-v'||v.version
            )""", (now,))

    @staticmethod
    def owned(db, actor, file_id):
        row = db.execute("SELECT * FROM library_files WHERE id=? AND tenant=? AND owner=?",
                         (file_id, actor.tenant_id, actor.user_id)).fetchone()
        if row is None:
            raise ReviewNotFound("文件不存在")
        return row

    def listing(self, actor, query="", trash=False):
        with self.transaction() as db:
            rows = db.execute("""SELECT f.id, f.current, f.deleted, v.name, length(v.body) AS size
                FROM library_files f JOIN library_versions v ON v.file_id=f.id AND v.version=f.current
                WHERE f.tenant=? AND f.owner=? AND (f.deleted IS NOT NULL)=? AND instr(lower(v.name),lower(?))>0
                ORDER BY v.name, f.id""", (actor.tenant_id, actor.user_id, trash, query))
            items = [dict(row) for row in rows]
            for item in items:
                item["versions"] = [dict(v) for v in db.execute("""SELECT version,name FROM library_versions
                    WHERE file_id=? AND visible=1 ORDER BY version DESC""", (item["id"],))]
            return items

    def put(self, actor, name, body, file_id=None, expected=None, keep=False):
        if not name or len(name)>180 or any(c in name for c in '/\\') or any(ord(c)<32 for c in name):
            raise ValueError("无效文件名")
        if len(body)>MAX_BYTES:
            raise ValueError("文件超过 20 MiB")
        with self.transaction() as db:
            if file_id:
                row = self.owned(db, actor, file_id)
                if row["deleted"] is not None or row["current"] != expected:
                    raise StateConflict("文件状态或当前版本已变化，请刷新")
                version = expected + 1
                if not keep:
                    db.execute("UPDATE library_versions SET visible=0 WHERE file_id=? AND version=?", (file_id,expected))
                db.execute("UPDATE library_files SET current=? WHERE id=?", (version,file_id))
            else:
                file_id = uuid4().hex
                version = 1
                db.execute("INSERT INTO library_files VALUES (?,?,?,?,NULL)", (file_id,actor.tenant_id,actor.user_id,version))
            db.execute("INSERT INTO library_versions(file_id,version,name,body,visible) VALUES(?,?,?,?,1)",
                       (file_id, version, name, body))
            self.collect(db)
            return {"id":file_id,"version":version,"name":name}

    def read(self, actor, file_id, version, lease=False):
        with self.transaction() as db:
            file = self.owned(db, actor, file_id)
            row = db.execute("SELECT name,body FROM library_versions WHERE file_id=? AND version=? AND visible=1",
                             (file_id,version)).fetchone()
            if row is None or file["deleted"] is not None:
                raise ReviewNotFound("文件版本不可用")
            if lease:
                db.execute("UPDATE library_versions SET lease=? WHERE file_id=? AND version=?",
                           (time.time()+600,file_id,version))
            return row["name"], row["body"]

    def change(self, actor, file_id, action, expected):
        with self.transaction() as db:
            row = self.owned(db, actor, file_id)
            if row["current"] != expected or (row["deleted"] is None) != (action=="trash"):
                raise StateConflict("文件状态或版本已变化")
            if action in ("trash","restore"):
                db.execute("UPDATE library_files SET deleted=? WHERE id=?",
                           (time.time() if action=="trash" else None,file_id))
            elif action=="purge":
                db.execute("DELETE FROM library_files WHERE id=?", (file_id,))
                self.collect(db)
            else:
                raise ValueError("未知文件操作")
            return {"id":file_id,"action":action}
