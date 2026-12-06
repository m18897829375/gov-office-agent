# -*- coding: utf-8 -*-
"""批量抓取 + 扫描候选页面里的「具体错例」句式，输出命中上下文。

用法: python _s4_scan.py urls.txt
每行一个 URL；结果写到 _cache/s4/_scan_hits.txt
"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _s4_probe import decode, fetch  # noqa: E402
from _s4_text import to_text  # noqa: E402

PAT = re.compile(
    r"(误写为|误写成|误为|写成|表述成|表述为|错写成|错写为|错误表述为|将[^。；]{2,40}(?:写|表述))"
)
DIR = Path(__file__).resolve().parent
out_path = DIR / "_cache" / "s4" / "_scan_hits.txt"
lines = []
for url in [ln.strip() for ln in Path(sys.argv[1]).read_text("utf-8").splitlines() if ln.strip()]:
    try:
        raw, st = fetch(url)
        txt = to_text(raw)
    except Exception as exc:  # noqa: BLE001
        lines.append(f"### ERR {url} {exc!r}")
        continue
    hits = [m for m in re.finditer(r"[^。；\n]{0,120}(?:误写为|误写成|误为|写成|表述成|表述为|错误表述为)[^。；\n]{0,160}", txt)]
    lines.append(f"### {st} {len(txt)}字 {url}  hits={len(hits)}")
    for h in hits:
        lines.append("    " + h.group(0).strip())
out_path.write_text("\n".join(lines), encoding="utf-8")
print("\n".join(lines))
