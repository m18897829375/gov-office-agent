from pathlib import Path
w=Path(__file__).resolve().parents[2]/"C/harness-v1"
p=w/"api/store.py";s=p.read_text(encoding="utf8").replace("import json\n","import hashlib\nimport json\nimport os\n",1)
a=s.index("    def claim_creation(");b=s.index("    def idempotency_get(",a)
s=s[:a]+'''    @contextmanager
    def creation_owner(self, scope: str, key: str):
        """A per-operation kernel lock dies with the worker. Never steal a long-running request."""
        directory = self.path.parent / "creation-locks"
        directory.mkdir(exist_ok=True)
        name = hashlib.sha256(json.dumps([scope, key]).encode()).hexdigest()
        with (directory / name).open("a+b") as handle:
            handle.seek(0)
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                yield False
                return
            except PermissionError:
                if os.name != "nt":
                    raise
                yield False
                return
            # Closing the handle releases the lock on both operating systems.
            yield True

    def record_creation(self, scope: str, key: str, task_id: str | None, status: Mapping[str, Any]) -> None:
        with self._conn() as conn:
            conn.execute(
                "UPDATE api_idempotency SET resource_id=COALESCE(resource_id,?), response_json=? "
                "WHERE scope=? AND key=?",
                (task_id, json.dumps(status, ensure_ascii=False), scope, key),
            )

    def interrupted_creation(self, task_id: str):
        with self._conn() as conn:
            row = conn.execute(
                "SELECT response_json FROM api_idempotency WHERE resource_id=? "
                "AND scope LIKE 'scenario_tasks:%' LIMIT 1", (task_id,)
            ).fetchone()
        if row:
            payload = json.loads(row[0]).get("payload") or {}
            if payload.get("generation_status") == "interrupted":
                return {"revision": payload["revision"], "code": payload["generation_error"]["code"]}
        return None

'''+s[b:];p.write_text(s,encoding="utf8")
p=w/"review/service.py";s=p.read_text(encoding="utf8").replace('def dsh_write_evidence(task_id: str, root: Path):','def dsh_write_evidence(task_id: str, root: Path, *, initial_only: bool = False):').replace('                lines = (path.parent / "events.jsonl")','''                if initial_only and (meta.get("stage") != "initial" or meta.get("target_revision") != 1):
                    continue
                lines = (path.parent / "events.jsonl")''',1);p.write_text(s,encoding="utf8")
p=w/"scenarios/service.py";s=p.read_text(encoding="utf8");a=s.index("    def confirmed_interrupted_draft");b=s.index("    def create(",a)
s=s[:a]+'''    def confirmed_interrupted_draft(self, task_id, actor):
        """Show only the current head if the original S2 generation actually wrote those bytes."""
        import hashlib
        if not task_id or not self._dsh_root:
            return None
        try:
            view = self._review.get_task(task_id, actor, include_content=True)
        except ReviewNotFound:
            return None
        if view["created_by"] != actor.user_id or view["scenario_key"] != "S2":
            return None
        head = view["head"]
        if not head or head["source"] not in ("generated", "revised") or not head.get("content"):
            return None
        revision = head["revision"]
        digest = "sha256:" + hashlib.sha256(head["content"].encode()).hexdigest()
        candidates = self._review.dsh_write_evidence(task_id, self._dsh_root, initial_only=True)
        evidence = candidates.get(revision, set())
        if len(evidence) != 1 or digest != head["content_digest"] or digest != head["artifact_digest"]:
            return None
        receipt, session = next(iter(evidence))
        if receipt != digest or head["dsh_session_id"] not in (None, session):
            return None
        artifact = (Path(self._rt.root) / head["artifact_path"]).resolve()
        if not artifact.is_relative_to(Path(self._rt.root).resolve()) or not artifact.is_file():
            return None
        if hashlib.sha256(artifact.read_bytes()).hexdigest() != digest.removeprefix("sha256:"):
            return None
        self._review.bind_dsh_session(task_id, revision, digest, session, actor)
        pending = view.get("pending_review") or {}
        review_id = pending.get("id") if pending.get("revision") == revision else None
        return {
            "task_id": task_id, "revision": revision, "state": view["state"], "content": head["content"],
            "dsh_session_id": session, "artifact_digest": digest, "generation_status": "interrupted",
            "validation": head["validation"], "allowed_actions": view["allowed_actions"], "review_id": review_id,
        }

'''+s[b:];p.write_text(s,encoding="utf8")
