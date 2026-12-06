#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tunnel-forwarder.py —— 隧道转发件的**本地替身**（不是真 ssh -R）

生产形态（`_wp4_e195/systemd/gov-tunnel.service`）：
    运维网关侧监听 127.0.0.1:18080  -- ssh -R -->  现场机 127.0.0.1:8080
    关键参数：ExitOnForwardFailure=yes / ServerAliveInterval=15 / ServerAliveCountMax=3
    故障语义：隧道进程退出 → systemd Restart=always + RestartSec=5 重连

本机为什么用替身：真隧道需要①一台运维网关的 sshd（本机 sshd 未启用、且当前会话无管理员
权限启动服务）②一组网关侧凭据。两者都没有，硬造等于伪造证据。所以本轮用**同链路的本地
TCP 转发**复现"网关侧端口 → 服务端口"这一段，能验证的只有一件事：
    **转发链断掉后，看护件能否把它拉回来，以及拉回来要多久。**
不能验证的（必须在有网关的内网做）：SSH 密钥/known_hosts、反连方向、
ServerAlive 的半开连接检测（45s 级别）、网关侧端口冲突。

用法：
    python tunnel-forwarder.py --listen-port 18081 --upstream-port 18080
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import datetime


def iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while True:
            data = await reader.read(65536)
            if not data:
                break
            writer.write(data)
            await writer.drain()
    except (ConnectionResetError, BrokenPipeError, asyncio.IncompleteReadError):
        pass
    finally:
        try:
            writer.close()
        except Exception:  # noqa: BLE001 - 关闭失败不影响主循环
            pass


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--listen-host", default="127.0.0.1")
    ap.add_argument("--listen-port", type=int, default=18081)
    ap.add_argument("--upstream-host", default="127.0.0.1")
    ap.add_argument("--upstream-port", type=int, default=18080)
    args = ap.parse_args()

    conns = {"n": 0}

    async def handle(cr: asyncio.StreamReader, cw: asyncio.StreamWriter) -> None:
        conns["n"] += 1
        n = conns["n"]
        try:
            ur, uw = await asyncio.open_connection(args.upstream_host, args.upstream_port)
        except OSError as exc:
            print(f"{iso()} TUNNEL-UPSTREAM-DOWN conn={n} err={exc}", flush=True)
            cw.close()
            return
        print(f"{iso()} TUNNEL-CONN conn={n} -> {args.upstream_host}:{args.upstream_port}", flush=True)
        await asyncio.gather(_pipe(cr, uw), _pipe(ur, cw))

    server = await asyncio.start_server(handle, args.listen_host, args.listen_port, backlog=64)
    print(
        f"{iso()} TUNNEL-LISTEN {args.listen_host}:{args.listen_port} -> "
        f"{args.upstream_host}:{args.upstream_port} pid={__import__('os').getpid()}",
        flush=True,
    )
    async with server:
        await server.serve_forever()
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(asyncio.run(main()))
    except KeyboardInterrupt:
        sys.exit(0)
