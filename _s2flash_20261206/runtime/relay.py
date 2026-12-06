"""Transparent loopback-only Flash stream relay with digest-only diagnostics."""
import hashlib
import json
import secrets
import time
import uuid

import httpx
from aiohttp import web

URL = "https://api.deepseek.com/v1/chat/completions"
MODEL = "deepseek-flash"


def digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


class StreamAudit:
    def __init__(self):
        self.buffer = b""
        self.models = set()
        self.calls = {}
        self.finish = []
        self.done = False
        self.unparsed = 0

    def feed(self, chunk):
        self.buffer += chunk
        while b"\n" in self.buffer:
            line, self.buffer = self.buffer.split(b"\n", 1)
            if not line.startswith(b"data:"):
                continue
            value = line[5:].strip()
            if value == b"[DONE]":
                self.done = True
                continue
            try:
                event = json.loads(value)
            except ValueError:
                self.unparsed += 1
                continue
            if event.get("model"):
                self.models.add(event["model"])
            for choice in event.get("choices", []):
                if choice.get("finish_reason"):
                    self.finish.append(choice["finish_reason"])
                for part in choice.get("delta", {}).get("tool_calls") or []:
                    key = (choice.get("index", 0), part["index"])
                    call = self.calls.setdefault(key, {"id": "", "name": "", "args": [], "fragments": []})
                    if part.get("id"):
                        call["id"] += part["id"]
                    fn = part.get("function") or {}
                    if fn.get("name"):
                        call["name"] += fn["name"]
                    argument = fn.get("arguments")
                    if argument is not None:
                        call["args"].append(argument)
                        call["fragments"].append(digest(argument))

    def summary(self):
        calls = []
        for call in self.calls.values():
            args = "".join(call["args"])
            try:
                parsed = json.loads(args)
                canonical = json.dumps(parsed, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
            except ValueError:
                canonical = None
            calls.append(dict(id_sha256=digest(call["id"]), name=call["name"], args_sha256=digest(args),
                              canonical_sha256=digest(canonical) if canonical is not None else None,
                              fragment_hashes=call["fragments"]))
        return dict(models=sorted(self.models), calls=calls, finish=self.finish, done=self.done, unparsed=self.unparsed)


async def start(root, secret):
    token = secrets.token_urlsafe(32)
    client = httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=httpx.Timeout(190, connect=20))
    async def forward(req):
        if req.headers.get("Authorization") != "Bearer " + token:
            raise web.HTTPForbidden()
        if not secret:
            raise web.HTTPServiceUnavailable(reason="Offline workbench")
        raw = await req.read()
        payload = json.loads(raw)
        if payload.get("model") != MODEL or payload.get("stream") is not True:
            raise web.HTTPBadRequest()
        forbidden = [secret, token, "clerk-key", "reviewer-key", "admin-key"]
        if any(value.encode() in raw for value in forbidden):
            with (root/"transport.jsonl").open("a",encoding="utf8") as fp:
                fp.write(json.dumps({"blocked":"credential_in_body","at":time.time()})+"\n")
            raise web.HTTPBadRequest(reason="Credential in request body")
        audit = StreamAudit()
        entry = dict(id=uuid.uuid4().hex, start=time.time(), request_model=MODEL,
                     tools=len(payload.get("tools", [])), url=URL)
        try:
            async with client.stream("POST", URL, content=raw, headers={
                "Authorization": "Bearer " + secret, "Content-Type": "application/json", "Accept-Encoding": "identity"
            }) as upstream:
                entry["status"] = upstream.status_code
                entry["upstream_request_id"] = upstream.headers.get("x-request-id")
                if upstream.status_code != 200:
                    try:
                        err = json.loads(await upstream.aread())["error"]
                        message = str(err.get("message") or "").lower()
                        entry["error_category"] = [k for k in ["reasoning_content","tool_call","arguments","unknown field","model","context length","balance","rate limit","invalid api key"] if k in message]
                        for key in ["code","type"]:
                            value=str(err.get(key) or "")
                            if value in {"invalid_request_error","invalid_api_key","insufficient_balance","invalid_request","rate_limit_exceeded","invalid_model"}:
                                entry["error_"+key]=value
                    except (ValueError, KeyError, TypeError):
                        pass
                    return web.json_response({"error": {"message": "Flash endpoint returned HTTP " + str(upstream.status_code)}}, status=upstream.status_code)
                response = web.StreamResponse(headers={"Content-Type": upstream.headers["content-type"]})
                await response.prepare(req)
                async for chunk in upstream.aiter_bytes():
                    audit.feed(chunk)
                    await response.write(chunk)
                audit.feed(b"\n")
                await response.write_eof()
                return response
        except (httpx.HTTPError, ConnectionError) as exc:
            entry["transport_error"] = type(exc).__name__
            raise web.HTTPBadGateway() from None
        finally:
            entry.update(end=time.time(), **audit.summary())
            with (root/"transport.jsonl").open("a", encoding="utf8") as fp:
                fp.write(json.dumps(entry) + "\n")
    async def route_check(req):
        if req.headers.get("Authorization") != "Bearer " + token:
            raise web.HTTPForbidden()
        return web.json_response(dict(model=MODEL, upstream=URL, probe="local-relay"))
    app = web.Application(client_max_size=4*1024*1024)
    app.router.add_get("/route-check",route_check)
    app.router.add_post("/v1/chat/completions", forward)
    server = web.AppRunner(app, access_log=None)
    await server.setup()
    site = web.TCPSite(server, "127.0.0.1", 0)
    await site.start()
    return server, client, server.addresses[0][1], token

async def serve(path):
    import asyncio
    import os
    import sys
    server, client, port, token = await start(path, os.environ.pop("DEEPSEEK_API_KEY"))
    print(json.dumps({"port": port, "token": token}), flush=True)
    try:
        await asyncio.to_thread(sys.stdin.buffer.read)
    finally:
        await server.cleanup()
        await client.aclose()


if __name__ == "__main__":
    import asyncio
    import sys
    from pathlib import Path
    asyncio.run(serve(Path(sys.argv[1])))
