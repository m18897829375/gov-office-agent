# -*- coding: utf-8 -*-
"""rev-B 预览：用 live 已提交的结构化对象 + 修好的 assemble 重新装配。

用途：在不调引擎的前提下，估计三处修复（叙事体牵引语去重 / 首句 ghost 拦截 /
lint 改严格带）对已有 live 提交的影响——装配层能改的部分在这里完全可复现，
lint 的影响（模型是否会按更严格的带重写正文）无法离线复现，只作提示。

产物：_e197_v5/_revb_preview/<id>/{output.md, structured.json, meta.json}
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
    src = DIR / "_e197_v5" / "runs"
    out = DIR / "_e197_v5" / "_revb_preview"
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    items = A.load_items()
    n = 0
    for pid in sorted(items):
        d = src / pid
        obj_p = d / "structured.json"
        if not obj_p.exists():
            continue
        obj = json.loads(obj_p.read_text("utf-8"))
        if not obj or not (obj.get("decision") or obj.get("actions")):
            continue
        meta = json.loads((d / "meta.json").read_text("utf-8"))
        doc = items[pid]["input"]["documents"][0]
        wl = v5.build_whitelist(doc["text"])
        text, ev = v5.assemble(meta["style"], meta["kind"], obj, material=doc["text"],
                               wl_orgs=wl["orgs"], title=doc.get("title") or "")
        od = out / pid
        od.mkdir()
        (od / "output.md").write_text(text, encoding="utf-8")
        (od / "structured.json").write_text(json.dumps(obj, ensure_ascii=False, indent=2),
                                           encoding="utf-8")
        m2 = dict(meta)
        m2.update({"final_chars": len(text), "opening_rule": ev.get("opening_rule"),
                   "rev": "B-preview"})
        (od / "meta.json").write_text(json.dumps(m2, ensure_ascii=False, indent=2),
                                      encoding="utf-8")
        n += 1
    print(f"rev-B 预览 {n} 条 -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
