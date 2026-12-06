"""Authenticated local library HTTP routes."""

import asyncio
import logging
import sqlite3
from contextlib import suppress
from urllib.parse import quote

from fastapi import Request
from fastapi.responses import Response
from scenarios.file_library import MAX_BYTES


def attachment(name, data, mime="application/octet-stream"):
    return Response(
        data,
        media_type=mime,
        headers={
            "Content-Disposition": "attachment; filename*=UTF-8''"
            + quote(name, safe=""),
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )


def attach_library(app, principal, service, run):
    def library():
        return service().library

    @app.get("/v1/library", include_in_schema=False)
    async def listing(request: Request, query: str = "", trash: bool = False):
        return {
            "items": await run(
                library().listing, principal(request).subject, query, trash
            )
        }

    @app.post("/v1/library", include_in_schema=False)
    @app.put("/v1/library/{file_id}", include_in_schema=False)
    async def upload(
        request: Request,
        name: str,
        file_id: str = None,
        expected: int = None,
        keep: bool = False,
    ):
        actor = principal(request).subject
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > MAX_BYTES:
                from api.errors import ApiError

                raise ApiError("invalid_request", "文件超过 20 MiB")
            data.extend(chunk)
        return await run(
            library().put, actor, name, bytes(data), file_id, expected, keep
        )

    @app.get("/v1/library/{file_id}/versions/{version}", include_in_schema=False)
    async def download(request: Request, file_id: str, version: int):
        name, data = await run(
            library().read, principal(request).subject, file_id, version
        )
        return attachment(name, data)

    @app.get("/v1/library/{file_id}/versions/{version}/text", include_in_schema=False)
    async def source_text(request: Request, file_id: str, version: int):
        from scenarios.file_library import extract_reference

        name, body = await run(
            library().read, principal(request).subject, file_id, version
        )
        return {"text": await run(extract_reference, name, body)}

    @app.post("/v1/library/{file_id}/{action}", include_in_schema=False)
    async def change(request: Request, file_id: str, action: str, expected: int):
        return await run(
            library().change, principal(request).subject, file_id, action, expected
        )

    @app.post(
        "/v1/scenarios/tasks/{task_id}/library/{file_id}/adopt", include_in_schema=False
    )
    async def adopt(
        request: Request,
        task_id: str,
        file_id: str,
        expected_revision: int,
        version: int,
    ):
        return await run(
            service().adopt_file_version,
            task_id,
            principal(request).subject,
            file_id,
            expected_revision,
            version,
        )

    @app.get(
        "/v1/scenarios/tasks/{task_id}/revisions/{revision}/sources/{doc_id}",
        include_in_schema=False,
    )
    async def pinned(request: Request, task_id: str, revision: int, doc_id: str):
        actor = principal(request).subject

        def load():
            from review.state import ReviewNotFound

            saved = service().get_revision(task_id, revision, actor)
            refs = (saved.get("input_snapshot") or {}).get("references", [])
            if not any(r["doc_id"] == doc_id for r in refs):
                raise ReviewNotFound("该版本没有采用此文件")
            return library().pinned_attachment(doc_id)

        name, body = await run(load)
        return attachment(name, body)

    @app.get("/v1/scenarios/tasks/{task_id}/final.docx", include_in_schema=False)
    async def export(request: Request, task_id: str):
        actor = principal(request).subject

        def render():
            from review.state import StateConflict
            from scenarios.word_export import final_word

            task = service().get_task(task_id, actor)
            if (
                task["scenario_key"] != "S2"
                or task["state"] != "final"
                or not task["final_revision"]
            ):
                raise StateConflict("仅已定稿的 S2 公文可以下载")
            rev = service().get_revision(task_id, task["final_revision"], actor)
            title = next(
                (
                    x.strip().lstrip("# ")
                    for x in rev["content"].splitlines()
                    if x.strip()
                ),
                "公文",
            )
            return title[:100] + ".docx", final_word(
                rev["content"], rev["input_snapshot"] or task["input"]
            )

        name, content = await run(render)
        return attachment(
            name,
            content,
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )

    async def sweep():
        while True:
            await asyncio.sleep(3600)
            try:
                await asyncio.to_thread(clean)
            except (sqlite3.Error, OSError):
                logging.getLogger(__name__).exception(
                    "本地文件库清理失败，下一轮将重试"
                )

    def clean():
        library().cleanup()

    @app.on_event("startup")
    async def start_cleanup():
        app.state.library_cleanup = asyncio.create_task(sweep())

    @app.on_event("shutdown")
    async def stop_cleanup():
        task = app.state.library_cleanup
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
