import pathlib
for p in sorted(pathlib.Path("_wp9_skip/logs").glob("*.txt")):
    b = p.read_bytes()
    if b.startswith(b"\xff\xfe"):
        text = b.decode("utf-16")
    elif b.startswith(b"\xef\xbb\xbf"):
        text = b[3:].decode("utf-8")
    elif b.startswith(b"\xfe\xff"):
        text = b.decode("utf-16-be")
    else:
        continue
    p.write_text(text.replace("\r\n", "\n"), encoding="utf-8")
    print("normalized", p.name)
