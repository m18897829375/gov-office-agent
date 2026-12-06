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
        self.blobs = Path(path).with_name(Path(path).name + ".library-files")
        self.blobs.mkdir(exist_ok=True)
        with closing(sqlite3.connect(path)) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS library_files (
                    id TEXT PRIMARY KEY, tenant TEXT NOT NULL, owner TEXT NOT NULL,
                    current INTEGER NOT NULL, deleted REAL);
                CREATE TABLE IF NOT EXISTS library_versions (
                    file_id TEXT NOT NULL, version INTEGER NOT NULL, name TEXT NOT NULL,
                    blob TEXT NOT NULL, size INTEGER NOT NULL, visible INTEGER NOT NULL,
                    PRIMARY KEY(file_id,version));
            """)

    @contextmanager
    def transaction(self, write=True):
        with closing(sqlite3.connect(self.path, timeout=15)) as db:
            db.row_factory = sqlite3.Row
            with db:
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield db

    def cleanup(self):
        now = time.time()
        with self.transaction() as db:
            db.execute("DELETE FROM library_files WHERE deleted <= ?", (now - WEEK,))
            rows = db.execute(
                """SELECT file_id,version,blob FROM library_versions AS v WHERE (visible=0 OR NOT EXISTS (SELECT 1 FROM library_files f WHERE f.id=v.file_id))
                AND NOT EXISTS (
                    SELECT 1 FROM (SELECT input_json AS data FROM review_tasks UNION ALL
                                   SELECT input_snapshot FROM revisions WHERE input_snapshot IS NOT NULL) AS inputs,
                                   json_each(inputs.data,'$.references') AS ref
                    WHERE json_extract(ref.value,'$.doc_id')='lib-'||v.file_id||'-v'||v.version
                )"""
            ).fetchall()
            db.executemany(
                "DELETE FROM library_versions WHERE file_id=? AND version=?",
                [(row["file_id"], row["version"]) for row in rows],
            )
        for row in rows:
            (self.blobs / row["blob"]).unlink(missing_ok=True)
        # Recover staged or unlinked-after-commit files left by an interrupted process.
        with self.transaction(write=False) as db:
            live = {r[0] for r in db.execute("SELECT blob FROM library_versions")}
        for path in self.blobs.iterdir():
            if path.name not in live:
                try:
                    if path.is_file() and path.stat().st_mtime < now - 86400:
                        path.unlink(missing_ok=True)
                except FileNotFoundError:
                    continue

    @staticmethod
    def owned(db, actor, file_id):
        row = db.execute(
            "SELECT * FROM library_files WHERE id=? AND tenant=? AND owner=?",
            (file_id, actor.tenant_id, actor.user_id),
        ).fetchone()
        if row is None or (
            row["deleted"] is not None and row["deleted"] <= time.time() - WEEK
        ):
            raise ReviewNotFound("文件不存在")
        return row

    def listing(self, actor, query="", trash=False):
        with self.transaction(write=False) as db:
            rows = db.execute(
                """SELECT f.id, f.current, f.deleted, v.name, v.size
                FROM library_files f JOIN library_versions v ON v.file_id=f.id AND v.version=f.current
                WHERE f.tenant=? AND f.owner=? AND (f.deleted IS NOT NULL)=? AND (f.deleted IS NULL OR f.deleted>?) AND instr(lower(v.name),lower(?))>0
                ORDER BY v.name, f.id""",
                (actor.tenant_id, actor.user_id, trash, time.time() - WEEK, query),
            )
            items = [dict(row) for row in rows]
            for item in items:
                item["versions"] = [
                    dict(v)
                    for v in db.execute(
                        """SELECT version,name FROM library_versions
                    WHERE file_id=? AND visible=1 ORDER BY version DESC""",
                        (item["id"],),
                    )
                ]
            return items

    def put(self, actor, name, body, file_id=None, expected=None, keep=False):
        if (
            not name
            or len(name) > 180
            or any(c in name for c in "/\\")
            or any(ord(c) < 32 for c in name)
        ):
            raise ValueError("无效文件名")
        if len(body) > MAX_BYTES:
            raise ValueError("文件超过 20 MiB")
        with self.transaction() as db:
            if file_id:
                row = self.owned(db, actor, file_id)
                if row["deleted"] is not None or row["current"] != expected:
                    raise StateConflict("文件状态或当前版本已变化，请刷新")
                version = expected + 1
                if not keep:
                    db.execute(
                        "UPDATE library_versions SET visible=0 WHERE file_id=? AND version=?",
                        (file_id, expected),
                    )
                db.execute(
                    "UPDATE library_files SET current=? WHERE id=?", (version, file_id)
                )
            else:
                file_id = uuid4().hex[:24]
                version = 1
                db.execute(
                    "INSERT INTO library_files VALUES (?,?,?,?,NULL)",
                    (file_id, actor.tenant_id, actor.user_id, version),
                )
            blob = uuid4().hex
            (self.blobs / blob).write_bytes(body)
            db.execute(
                "INSERT INTO library_versions(file_id,version,name,blob,size,visible) VALUES(?,?,?,?,?,1)",
                (file_id, version, name, blob, len(body)),
            )
        if expected is not None and not keep:
            self.cleanup()
        return {"id": file_id, "version": version, "name": name}

    def read(self, actor, file_id, version):
        with self.transaction(write=False) as db:
            file = self.owned(db, actor, file_id)
            row = db.execute(
                "SELECT name,blob FROM library_versions WHERE file_id=? AND version=? AND visible=1",
                (file_id, version),
            ).fetchone()
            if row is None or file["deleted"] is not None:
                raise ReviewNotFound("文件版本不可用")
            return row["name"], (self.blobs / row["blob"]).read_bytes()

    def pinned_attachment(self, doc_id):
        with self.transaction(write=False) as db:
            row = db.execute(
                """SELECT name,blob FROM library_versions
                WHERE 'lib-'||file_id||'-v'||version=?""",
                (doc_id,),
            ).fetchone()
            if row is None:
                raise ReviewNotFound("原件不可用")
            return row["name"], (self.blobs / row["blob"]).read_bytes()

    def reference(self, actor, file_id, version):
        name, body = self.read(actor, file_id, version)
        return {
            "doc_id": f"lib-{file_id}-v{version}",
            "title": Path(name).stem or name,
            "text": extract_reference(name, body),
        }

    def change(self, actor, file_id, action, expected):
        with self.transaction() as db:
            row = self.owned(db, actor, file_id)
            if row["current"] != expected or (row["deleted"] is None) != (
                action == "trash"
            ):
                raise StateConflict("文件状态或版本已变化")
            if action in ("trash", "restore"):
                db.execute(
                    "UPDATE library_files SET deleted=? WHERE id=?",
                    (time.time() if action == "trash" else None, file_id),
                )
            elif action == "purge":
                db.execute("DELETE FROM library_files WHERE id=?", (file_id,))
            else:
                raise ValueError("未知文件操作")
        if action == "purge":
            self.cleanup()
        return {"id": file_id, "action": action}


def extract_reference(name, body):
    from io import BytesIO
    from xml.etree import ElementTree as ET
    from zipfile import ZipFile, BadZipFile

    suffix = Path(name).suffix.lower()
    if suffix in (".txt", ".text", ".md", ".markdown"):
        try:
            text = body.decode("utf-8-sig")
        except UnicodeError as exc:
            raise ValueError("文本材料须采用 UTF-8 编码") from exc
    elif suffix == ".docx":
        try:
            with ZipFile(BytesIO(body)) as archive:
                info = archive.getinfo("word/document.xml")
                if info.file_size > 12 * 1024 * 1024:
                    raise ValueError("Word 正文过大")
                xml = archive.read(info)
            if b"<!DOCTYPE" in xml.upper() or b"<!ENTITY" in xml.upper():
                raise ValueError("不支持带实体声明的 Word 正文")
            root = ET.fromstring(xml)
            ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
            paragraphs = [
                "".join(node.text or "" for node in p.iter(ns + "t"))
                for p in root.iter(ns + "p")
            ]
            text = "\n".join(paragraphs)
        except (KeyError, BadZipFile, OSError, ET.ParseError, RuntimeError) as exc:
            raise ValueError("Word 文件损坏或无法提取正文") from exc
    else:
        raise ValueError("仅 Word (.docx)、UTF-8 文本和 Markdown 可用于起草")
    if (
        not text.strip()
        or len(text) > 8000
        or any(ord(c) < 32 and c not in "\r\n\t" for c in text)
    ):
        raise ValueError("材料须有可读取正文且每篇不超过 8000 字")
    return text
