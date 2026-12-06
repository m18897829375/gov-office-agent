from pathlib import Path
w=Path(__file__).resolve().parents[2]/"C/harness-v1"
p=w/"scenarios/service.py";s=p.read_text(encoding="utf8");s=s.replace('        import hashlib\n        if not task_id','        import hashlib\n        from review import ReviewNotFound\n        if not task_id',1);p.write_text(s,encoding="utf8")
p=w/"api/scenarios.py";s=p.read_text(encoding="utf8")
a=s.index('        claimed, row = state.api.claim_creation');b=s.index('        return JSONResponse(status_code=201, content=payload)',a)+len('        return JSONResponse(status_code=201, content=payload)')
s=s[:a]+'''        with state.api.creation_owner(scope, idem_key) as owner:
            row = state.api.idempotency_get(scope, idem_key)
            if row and row["body_digest"] != digest:
                raise ApiError("idempotency_conflict", "same Idempotency-Key with different body")
            if not owner:
                raise ApiError("state_conflict", "创建请求仍在处理，请使用相同请求键重试",
                               {"reason": "creation_pending", "task_id": row["resource_id"] if row else None})
            if not row:
                legacy = _legacy_creation("scenario_tasks", idem_key, digest, actor)
                if legacy is not None:
                    return legacy
                state.api.idempotency_put(scope, idem_key, digest, None, {"phase": "running"})
            else:
                saved = json.loads(row["response_json"])
                if saved["phase"] == "done":
                    return _creation_replay(saved["payload"])
                if saved["phase"] == "failed":
                    raise ApiError(saved["code"], saved["message"], saved.get("details"))
                # No live worker holds this request. Recover its own task or persist a terminal failure.
                interrupted = ApiError("upstream_unavailable", "上次创建中断，请检查原任务",
                                       {"reason": "creator_worker_stopped", "task_id": row["resource_id"]})
                return await _creation_failure(scope, idem_key, row["resource_id"], actor, interrupted)

            task_id = None
            def on_open(value):
                nonlocal task_id
                task_id = value
                state.api.record_creation(scope, idem_key, value, {"phase": "running"})

            try:
                result = await _run_async(
                    service.create_for_request, on_open, scenario_key=scenario_key, input_data=input_data,
                    actor=actor, title=body.get("title"), submit=bool(body.get("submit", False)),
                    assemble=bool(body.get("assemble", True)), sla_hours=sla_hours,
                )
            except ApiError as exc:
                return await _creation_failure(scope, idem_key, task_id, actor, exc)

            payload = {**result, "idempotent_replay": False}
            state.api.record_creation(scope, idem_key, result["task_id"], {"phase": "done", "payload": payload})
            return JSONResponse(status_code=201, content=payload)'''+s[b:]
a=s.index("    # -- 任务")
s=s[:a]+'''    def _creation_replay(payload):
        return JSONResponse(status_code=200, content=payload, headers={"Idempotent-Replay": "true"})

    def _legacy_creation(scope, key, digest, actor):
        old = state.api.idempotency_get(scope, key)
        if not old or not old["resource_id"]:
            return None
        try:
            task = _service().review.get_task(old["resource_id"], actor, include_content=False)
        except (ReviewNotFound, ReviewForbidden):
            return None
        if task["tenant_id"] != actor.tenant_id or task["created_by"] != actor.user_id:
            return None
        if old["body_digest"] != digest:
            raise ApiError("idempotency_conflict", "same Idempotency-Key with different body")
        return _creation_replay(json.loads(old["response_json"]))

    async def _creation_failure(scope, key, task_id, actor, exc):
        failure = {"code": exc.code, "message": exc.message, "details": exc.details}
        state.api.record_creation(scope, key, task_id, {"phase": "failed", **failure})
        if task_id and exc.code in ("tool_timeout", "upstream_unavailable", "state_conflict"):
            draft = await _run_async(_service().confirmed_interrupted_draft, task_id, actor)
            if draft:
                payload = {**draft, "generation_error": failure, "idempotent_replay": False}
                state.api.record_creation(scope, key, task_id, {"phase": "done", "payload": payload})
                return JSONResponse(status_code=201, content=payload)
        raise exc

'''+s[a:]
a=s.index('        existing = state.api.idempotency_get(open_scope');s=s[:a]+'''        legacy = _legacy_creation("scenario_open", idem_key, digest, principal.subject)
        if legacy is not None:
            return legacy
'''+s[a:];p.write_text(s,encoding="utf8")
