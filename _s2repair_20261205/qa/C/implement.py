from pathlib import Path
root=Path(__file__).resolve().parents[2]/"C/harness-v1"
def edit(file,old,new):
 p=root/file;s=p.read_text(encoding="utf8");assert old in s,(file,old[:45]);p.write_text(s.replace(old,new,1),encoding="utf8")
edit("api/store.py","    def idempotency_get(",'''    def claim_creation(self, scope, key, digest):
        with self._conn() as conn:
            inserted = conn.execute(
                "INSERT OR IGNORE INTO api_idempotency(scope,key,body_digest,response_json,created_at) VALUES(?,?,?,?,?)",
                (scope, key, digest, '{"phase":"running"}', time.time()),
            ).rowcount
            row = conn.execute("SELECT * FROM api_idempotency WHERE scope=? AND key=?", (scope,key)).fetchone()
        return bool(inserted), dict(row)

    def record_creation(self, scope, key, task_id, status):
        with self._conn() as conn:
            conn.execute("UPDATE api_idempotency SET resource_id=COALESCE(resource_id,?), response_json=? WHERE scope=? AND key=?",
                         (task_id, json.dumps(status,ensure_ascii=False),scope,key))

    def idempotency_get(''')
edit("scenarios/dsh_generator.py",'task_id = self._open_task(key, input_data)','task_id = str((previous or {}).get("task_id") or "") or self._open_task(key, input_data)')
edit("review/service.py",'        candidates: dict[int, set[tuple[str, str]]] = {}','''        candidates = self.dsh_write_evidence(task_id, root)
        changed = 0
        for row in self._store.list_revisions(task_id):
            matches = candidates.get(row.revision, set())
            if not row.dsh_session_id and len(matches) == 1:
                digest, session = next(iter(matches))
                changed += self._store.bind_dsh_session(task_id, row.revision, digest, session)
        return changed

    @staticmethod
    def dsh_write_evidence(task_id: str, root: Path):
        from dsh.run_task import session_id_of
        from scenarios.dsh_generator import DSHGenerationError, complete_tool_results, revision_receipts
        candidates: dict[int, set[tuple[str, str]]] = {}''')
p=root/"review/service.py";s=p.read_text(encoding="utf8");a=s.index("        changed = 0",s.index("    def dsh_write_evidence"));b=s.index("    def bind_dsh_session",a);s=s[:a]+"        return candidates\n\n"+s[b:];a=s.index("        from dsh.run_task import session_id_of",s.index("    def recover_dsh_sessions"));b=s.index("        candidates =",a);p.write_text(s[:a]+s[b:],encoding="utf8")
edit("scenarios/service.py","    def create(\n",'''    def create_for_request(self, on_open, **kwargs):
        from scenarios.dsh_generator import DSHGenerator
        if kwargs["scenario_key"] != "S2" or not isinstance(self._generator, DSHGenerator):
            return self.create(**kwargs)
        opened = self.open_task(**{k: kwargs[k] for k in ("scenario_key","input_data","actor","title","sla_hours")})
        task_id = opened["task_id"]
        on_open(task_id)
        return self.create(**kwargs, initial_task_id=task_id)

    def confirmed_interrupted_draft(self, task_id, actor):
        import hashlib
        if not task_id or not self._dsh_root:
            return None
        view = self._review.get_task(task_id, actor, include_content=True)
        if view["created_by"] != actor.user_id or view["scenario_key"] != "S2" or view["current_revision"] != 1:
            return None
        head = view["head"]
        if not head or head["source"] != "generated" or not head.get("content"):
            return None
        digest = "sha256:" + hashlib.sha256(head["content"].encode()).hexdigest()
        evidence = self._review.dsh_write_evidence(task_id,self._dsh_root).get(1,set())
        if len(evidence) != 1 or digest != head["content_digest"] or digest != head["artifact_digest"]:
            return None
        receipt, session = next(iter(evidence))
        if receipt != digest or head["dsh_session_id"] not in (None,session):
            return None
        artifact = (self._dsh_root / head["artifact_path"]).resolve()
        if not artifact.is_relative_to(self._dsh_root.resolve()) or not artifact.is_file():
            return None
        if hashlib.sha256(artifact.read_bytes()).hexdigest() != digest.removeprefix("sha256:"):
            return None
        self._review.bind_dsh_session(task_id,1,digest,session,actor)
        return {"task_id":task_id, "revision":1, "state":view["state"], "content":head["content"],
                "dsh_session_id":session, "artifact_digest":digest, "generation_status":"interrupted",
                "review_id":(view.get("pending_review") or {}).get("id")}

    def create(
''')
edit("scenarios/service.py",'        sla_hours: float | None = None,\n    ) -> dict[str, Any]:','        sla_hours: float | None = None,\n        initial_task_id: str | None = None,\n    ) -> dict[str, Any]:')
edit("scenarios/service.py",'            stage="initial",\n            assemble=bool(assemble),','            stage="initial",\n            assemble=bool(assemble),\n            **({"previous":{"task_id":initial_task_id}} if initial_task_id else {}),')
p=root/"api/scenarios.py";s=p.read_text(encoding="utf8");a=s.index('        existing = state.api.idempotency_get("scenario_tasks"');b=s.index("        scenario_key =",a);s=s[:a]+s[b:];a=s.index("        result = await _run_async(\n            service.create,");b=s.index('        return JSONResponse(status_code=201, content=payload)',a)+len('        return JSONResponse(status_code=201, content=payload)');s=s[:a]+'''        actor = principal.subject
        scope = "scenario_tasks:" + content_digest([actor.tenant_id, actor.user_id])
        claimed, row = state.api.claim_creation(scope,idem_key,digest)
        if not claimed:
            if row["body_digest"] != digest:
                raise ApiError("idempotency_conflict","same Idempotency-Key with different body")
            saved = json.loads(row["response_json"])
            if saved["phase"] == "done":
                return JSONResponse(status_code=200,content=saved["payload"],headers={"Idempotent-Replay":"true"})
            if saved["phase"] == "failed":
                raise ApiError(saved["code"],saved["message"],saved.get("details"))
            raise ApiError("state_conflict","创建请求仍在处理，请使用相同请求键重试",
                           {"reason":"creation_pending","task_id":row["resource_id"]})
        task_id = None
        def on_open(value):
            nonlocal task_id
            task_id = value
            state.api.record_creation(scope,idem_key,value,{"phase":"running"})
        try:
            result = await _run_async(service.create_for_request, on_open,
                scenario_key=scenario_key, input_data=input_data, actor=actor, title=body.get("title"),
                submit=bool(body.get("submit",False)), assemble=bool(body.get("assemble",True)), sla_hours=sla_hours)
        except ApiError as exc:
            failure = {"code":exc.code,"message":exc.message,"details":exc.details}
            result = None
            if task_id and exc.code in ("tool_timeout","upstream_unavailable","state_conflict"):
                result = await _run_async(service.confirmed_interrupted_draft,task_id,actor)
            if result is None:
                state.api.record_creation(scope,idem_key,task_id,{"phase":"failed",**failure})
                raise
            result["generation_error"] = failure
        payload = {**result, "idempotent_replay":False}
        state.api.record_creation(scope,idem_key,result["task_id"],{"phase":"done","payload":payload})
        return JSONResponse(status_code=201, content=payload)'''+s[b:];s=s.replace('state.api.idempotency_get("scenario_open", idem_key)','state.api.idempotency_get(open_scope, idem_key)').replace('        existing = state.api.idempotency_get(open_scope','        open_scope = "scenario_open:" + content_digest([principal.subject.tenant_id, principal.subject.user_id])\n        existing = state.api.idempotency_get(open_scope').replace('"scenario_open", idem_key, digest','open_scope, idem_key, digest');p.write_text(s,encoding="utf8")
