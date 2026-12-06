# -*- coding: utf-8 -*-
"""构造「合成 v5 产物」用于 live 断言代码路径的干跑（不是 live 证据）。

做法：v4 存量 output.md -> 反向解析结构化四字段 -> v5.assemble(体例, kind) 重装配，
把重装配文本写成 `<out>/<id>/output.md`，结构化对象写 `structured.json`，
meta.json 沿用 v4 的 steps/checks 并补 style/kind/opening_rule。

用途：在 GPU 就绪前先验证 assert_v5.py --live 的代码路径（A1 装配层/A2/A3/回归/判分）
不会因为实现 bug 而在真跑时报错。产物目录默认 _e197_v5/_selftest_runs。
"""
import json
import shutil
import sys
from pathlib import Path

DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(DIR))

import assert_v5 as A  # noqa: E402
import run_agent_eval_v5 as v5  # noqa: E402


def main() -> int:
    out = DIR / "_e197_v5" / "_selftest_runs"
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    items = A.load_items()
    kind_map = v5.load_kind_map()
    n = 0
    for pid, it in sorted(items.items()):
        doc = it["input"]["documents"][0]
        material, title = doc.get("text") or "", doc.get("title") or ""
        kind, _ = v5.resolve_kind(it, kind_map)
        det = v5.infer_item_style(title, material)
        style = det["style"]
        p4 = A.RUNS_V4 / pid / "output.md"
        if not p4.exists():
            continue
        parsed = A.inverse_parse(p4.read_text("utf-8").strip())
        obj = parsed["obj"]
        wl = v5.build_whitelist(material)
        text, ev = v5.assemble(style, kind, obj, material=material,
                               wl_orgs=wl["orgs"], title=title)
        d = out / pid
        d.mkdir()
        (d / "output.md").write_text(text, encoding="utf-8")
        (d / "structured.json").write_text(json.dumps(obj, ensure_ascii=False, indent=2),
                                            encoding="utf-8")
        meta_src = json.loads((A.RUNS_V4 / pid / "meta.json").read_text("utf-8"))
        meta = dict(meta_src)
        meta.update({"style": style, "style_rule": det["rule"], "kind": kind,
                     "opening_rule": ev.get("opening_rule"),
                     "synthetic": True, "final_chars": len(text)})
        (d / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2),
                                      encoding="utf-8")
        n += 1
    print(f"合成产物 {n} 条 -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
