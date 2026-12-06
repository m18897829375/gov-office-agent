#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""T25 / 对比实验 N：OTLP 捕获服务器（判定 DSH 原生遥测到底发什么）。

监听 127.0.0.1:4318，接收任意路径的 POST（/v1/logs、/v1/traces、/v1/metrics），
把 path / content-type / content-length / body 前 N 字节落盘，供离线分析。

用法：
    python otel_capture.py --out evidence/capture --port 4318 --timeout 120
启动后写 <out>/listening.json；收到请求写 <out>/requests.ndjson；超时退出。
"""
from __future__ import annotations

import argparse
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Handler(BaseHTTPRequestHandler):
    server_version = "t25-otel-capture/1.0"

    def log_message(self, fmt, *args):  # 静音
        return

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        rec = {
            "ts": time.time(),
            "path": self.path,
            "content_type": self.headers.get("Content-Type"),
            "content_encoding": self.headers.get("Content-Encoding"),
            "content_length": length,
            "headers": {k.lower(): v for k, v in self.headers.items()},
            "body_prefix_hex": body[:256].hex(),
            "body_prefix_utf8": body[:256].decode("utf-8", "replace"),
            "body_sha256_len": len(body),
        }
        path = self.server.out_dir
        with self.server.lock:
            with open(os.path.join(path, "requests.ndjson"), "a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            self.server.count += 1
        # OTLP/HTTP 成功响应：200 + 空 body（protobuf）或 JSON
        self.send_response(200)
        self.send_header("Content-Type", "application/x-protobuf")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):  # noqa: N802
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--port", type=int, default=4318)
    ap.add_argument("--timeout", type=int, default=120, help="秒；到点自动退出")
    args = ap.parse_args()

    os.makedirs(args.out, exist_ok=True)
    open(os.path.join(args.out, "requests.ndjson"), "w", encoding="utf-8").close()

    srv = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    srv.out_dir = args.out
    srv.count = 0
    srv.lock = threading.Lock()
    with open(os.path.join(args.out, "listening.json"), "w", encoding="utf-8") as fh:
        json.dump({"port": args.port, "pid": os.getpid(), "out": args.out}, fh)

    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    deadline = time.time() + args.timeout
    try:
        while time.time() < deadline:
            time.sleep(0.5)
    finally:
        srv.shutdown()
        with open(os.path.join(args.out, "summary.json"), "w", encoding="utf-8") as fh:
            json.dump({"requests": srv.count, "port": args.port}, fh)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
