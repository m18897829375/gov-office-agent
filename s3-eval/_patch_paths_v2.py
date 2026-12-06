# -*- coding: utf-8 -*-
"""Minimal path patch: point common.py at arm_e3e4_v2 (data under the arm dir)."""
import io
import os
import sys

P = "/root/autodl-tmp/evalbench/arm_e3e4_v2/common.py"
OLD = [
    'ARM_DIR = os.path.join(BASE, "arm_e3e4")',
    'DATA_DIR = os.path.join(BASE, "data")',
]
NEW = [
    'ARM_DIR = os.path.join(BASE, "arm_e3e4_v2")',
    'DATA_DIR = os.path.join(ARM_DIR, "data")',
]
src = io.open(P, encoding="utf-8").read()
for o, n in zip(OLD, NEW):
    assert src.count(o) == 1, (o, src.count(o))
    src = src.replace(o, n)
io.open(P, "w", encoding="utf-8", newline="\n").write(src)
print("patched", P)
