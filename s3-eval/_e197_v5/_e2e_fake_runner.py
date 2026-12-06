# -*- coding: utf-8 -*-
"""端到端假引擎全跑（71 条）：验证 rev-B 的 runner 写盘 + assert --live 全链路。

做法：把 rev-A 已提交的结构化对象当作「模型提交」，用假 post 驱动 run_item 走完
read_material → check_draft → submit_minutes，产物写到 _e197_v5/_e2e_fake/。
输出不是质量证据（模型响应是复用的旧提交），只用于证明链路/断言代码无 bug。

用法：python _e197_v5/_e2e_fake_runner.py && python assert_v5.py --live --runs _e197_v5/_e2e_fake
"""
import json
import shutil
import sys
import time
from pathlib import Path

DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(DIR))

import assert_v5 as A  # noqa: E402
import run_agent_eval_v5 as v5  # noqa: E402

SRC = DIR / "_e197_v5" / "runs"
OUT = DIR / "_e197_v5" / "_e2e_fake"


def call(name, args):
    return {"role": "assistant", "content": "",
            "tool_calls": [{"id": f"c-{name}", "type": "function",
                            "function": {"name": name,
                                         "arguments": json.dumps(args, ensure_ascii=False)}}]}


def make_fake(obj):
    seq = [call("read_material", {}),
           call("check_draft", {"draft": json.dumps(obj, ensure_ascii=False)}),
           call("submit_minutes", obj)]
    st = {"i": 0}

    def post(payload, timeout=300, endpoint=""):
        step = seq[min(st["i"], len(seq) - 1)]
        st["i"] += 1
        return {"choices": [{"message": step, "finish_reason": "tool_calls"}]}
    return post


def main() -> int:
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)
    items = A.load_items()
    kind_map = v5.load_kind_map()
    ok = 0
    for pid in sorted(items):
        sp = SRC / pid / "structured.json"
        if not sp.exists():
            continue
        obj = json.loads(sp.read_text("utf-8"))
        if not obj or not (obj.get("decision") or obj.get("actions")):
            continue
        v5.post = make_fake(obj)
        t0 = time.time()
        res = v5.run_item(items[pid], kind_map, max_steps=6)
        d = OUT / pid
        d.mkdir()
        (d / "output.md").write_text(res["final"], encoding="utf-8")
        (d / "structured.json").write_text(
            json.dumps(res.get("submitted_obj") or {}, ensure_ascii=False, indent=2),
            encoding="utf-8")
        (d / "meta.json").write_text(json.dumps({
            "id": pid, "steps": res["steps"], "checks": res["checks"],
            "final_chars": len(res["final"]), "run_class": res["run_class"],
            "kind": res["kind"], "style": res["style"], "style_rule": res["style_rule"],
            "opening_rule": res["opening_rule"], "length_band": res["length_band"],
            "declaration_policy": res["declaration_policy"], "force_delivered": res["force_delivered"],
            "degraded": res["degraded"], "elapsed_s": round(time.time() - t0, 2),
            "synthetic": True}, ensure_ascii=False, indent=2), encoding="utf-8")
        ok += 1
    print(f"[e2e-fake] 写出 {ok}/71 -> {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
