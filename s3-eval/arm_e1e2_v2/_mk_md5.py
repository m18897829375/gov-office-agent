# -*- coding: utf-8 -*-
"""Emit MD5 manifest (posix paths) for the v2 upload so `md5sum -c` works on the server."""
import hashlib
import os

BASE = os.path.dirname(os.path.abspath(__file__))
lines = []
for root, dirs, files in os.walk(BASE):
    for f in files:
        p = os.path.join(root, f)
        rel = os.path.relpath(p, BASE).replace(os.sep, "/")
        if rel.startswith("md5") or rel.endswith(".py"):
            continue
        h = hashlib.md5(open(p, "rb").read()).hexdigest()
        lines.append("%s  %s" % (h, rel))
lines.sort(key=lambda x: x.split("  ", 1)[1])
with open(os.path.join(BASE, "md5-local.txt"), "w", encoding="utf-8", newline="\n") as fh:
    fh.write("\n".join(lines) + "\n")
print("%d files" % len(lines))
for l in lines:
    print(l)
