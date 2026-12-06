import pathlib
for p in sorted(pathlib.Path("_wp9_skip/logs").glob("*.txt")):
    b = p.read_bytes()
    print(p.name, "BOM" if b[:2] in (b"\xff\xfe", b"\xfe\xff") else "noBOM", len(b))
