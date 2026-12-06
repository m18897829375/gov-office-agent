from pathlib import Path
r=Path(__file__).resolve().parent
h=r/'candidate/harness-v1'
p=h/'api/store.py'
s=p.read_text('utf8')
a=s.index('        with (directory / name).open')
b=s.index('    def claim_s2_repair',a)
s=s[:a]+'''        with kernel_file_lock(directory / name, wait=False) as owner:
            yield owner

'''+s[b:]
a=s.index('class ApiStore:')
s=s[:a]+'''@contextmanager
def kernel_file_lock(path: Path, *, wait: bool):
    """Own a sidecar lock until the handle closes, including on process death."""
    with path.open("a+b") as handle:
        while True:
            handle.seek(0)
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
            except (BlockingIOError, PermissionError) as exc:
                if os.name != "nt" and not isinstance(exc, BlockingIOError):
                    raise
                if not wait:
                    yield False
                    return
                time.sleep(0.005)
            else:
                break
        yield True


'''+s[a:]
p.write_bytes(s.encode())
p=h/'mcp/business_server.py'
s=p.read_text('utf8').replace('import threading\n','').replace('import anyio  #','from api.store import kernel_file_lock\n\nimport anyio  #')
s=s.replace('_LINKS_LOCK = threading.Lock()','''def _links_lock(path: Path):
    return kernel_file_lock(path.with_name(path.name + ".lock"), wait=True)''')
s=s.replace('        "ts": datetime.now(timezone.utc).isoformat(),','        "ts": "",',1)
a=s.index('    with _LINKS_LOCK:')
b=s.index('    return record',a)
s=s[:a]+'''    path.parent.mkdir(parents=True, exist_ok=True)
    with _links_lock(path):
        record["ts"] = datetime.now(timezone.utc).isoformat()
        line = (json.dumps(record, ensure_ascii=False) + "\\n").encode("utf-8")
        with path.open("a+b", buffering=0) as fh:
            start = fh.seek(0, os.SEEK_END)
            if start:
                fh.seek(-1, os.SEEK_END)
                if fh.read(1) != b"\\n":
                    raise ValueError(f"Incomplete previous link row in {path}")
            try:
                if fh.write(line) != len(line):
                    raise OSError("Incomplete MCP link write")
            except OSError:
                # Roll back only this append, while other writers remain excluded.
                fh.truncate(start)
                raise
'''+s[b:]
s=s.replace('    for raw in path.read_text(encoding="utf-8").splitlines():','    with _links_lock(path):\n        lines = path.read_text(encoding="utf-8").splitlines()\n    for raw in lines:')
p.write_bytes(s.encode())
