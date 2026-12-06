"""Authenticated local library HTTP routes."""
import asyncio
from contextlib import suppress
from urllib.parse import quote

from fastapi import Request
from fastapi.responses import Response
from scenarios.file_library import MAX_BYTES


def attachment(name, data, mime="application/octet-stream"):
    return Response(data, media_type=mime, headers={
        "Content-Disposition": "attachment; filename*=UTF-8''" + quote(name, safe=""),
        "X-Content-Type-Options":"nosniff", "Cache-Control":"private, no-store"})


def attach_library(app, principal, service, run):
    def library():
        return service().library

    @app.get("/v1/library", include_in_schema=False)
    async def listing(request: Request, query: str="", trash: bool=False):
        return {"items":await run(library().listing,principal(request).subject,query,trash)}

    @app.post("/v1/library", include_in_schema=False)
    @app.put("/v1/library/{file_id}", include_in_schema=False)
    async def upload(request: Request, name: str, file_id: str=None, expected: int=None, keep: bool=False):
        actor = principal(request).subject
        data = bytearray()
        async for chunk in request.stream():
            if len(data)+len(chunk)>MAX_BYTES:
                from api.errors import ApiError
                raise ApiError("invalid_request","文件超过 20 MiB")
            data.extend(chunk)
        return await run(library().put,actor,name,bytes(data),file_id,expected,keep)

    @app.get("/v1/library/{file_id}/versions/{version}", include_in_schema=False)
    async def download(request: Request, file_id: str, version: int):
        name, data = await run(library().read,principal(request).subject,file_id,version)
        return attachment(name,data)

    @app.post("/v1/library/{file_id}/{action}", include_in_schema=False)
    async def change(request: Request,file_id: str,action: str,expected: int):
        return await run(library().change,principal(request).subject,file_id,action,expected)

    async def sweep():
        while True:
            await asyncio.sleep(3600)
            await asyncio.to_thread(clean)

    def clean():
        with library().transaction():
            pass

    @app.on_event("startup")
    async def start_cleanup():
        app.state.library_cleanup = asyncio.create_task(sweep())

    @app.on_event("shutdown")
    async def stop_cleanup():
        task = app.state.library_cleanup
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
