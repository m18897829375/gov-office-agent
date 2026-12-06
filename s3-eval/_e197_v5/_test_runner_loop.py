# -*- coding: utf-8 -*-
"""用假引擎把 run_item 的完整回路跑通（不联网、不需 GPU）。

覆盖：read_material 前置门 -> check_draft 自检（含体例 lint）-> submit_minutes -> 拼装 -> meta 字段。
目的：在 live 前排除「回路/lint/拼装」类失败，避免把引擎问题误判成代码问题。
"""
import json
import sys
from pathlib import Path

DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(DIR))

import run_agent_eval_v5 as v5  # noqa: E402
from style_probe import lead_family_of  # noqa: E402

CASES = {
    "s3-real-0001": ("确定体", "确定",
                     {"decision": "会议确定，原则同意汇报内容。",
                      "owners": ["区司法局"],
                      "actions": ["提高站位抓履职，各部门主要负责人履行第一责任人职责",
                                  "对标对表抓整改，实行台账式管理、销号式整改"],
                      "not_stated": []}),
    "s3-dc-0001": ("叙事体", "叙事听取",
                   {"decision": "", "owners": ["区水利局"],
                    "actions": ["细化完善相关方案，抓好各项工作措施落实",
                                "对重点点位全面开展风险隐患排查整治"],
                    "not_stated": []}),
    "s3-lx-0001": ("解读体", "其他",
                   {"decision": "", "owners": [],
                    "actions": ["强化运行监测，加快转型升级，提速项目建设",
                                "深化改革创新，精细城市治理，增进民生福祉"],
                    "not_stated": []}),
    "s3-cp-0001": ("议程体", "议程条目",
                   # 该材料白名单为空（正文只出现「自然资源部」），实体锁下 owners 只能留空
                   {"decision": "", "owners": [],
                    "actions": ["严格对照目标任务，分类精准施策，扎实推进落实"],
                    "not_stated": []}),
    "s3-dc-0006": ("叙事体", "叙事听取",
                   {"decision": "", "owners": [],
                    "actions": ["深入贯彻落实重要批示精神，深入实施服务业扩能提质行动"],
                    "not_stated": []}),
}


def make_engine(script):
    state = {"i": 0}

    def post(payload, timeout=300, endpoint=""):
        step = script[min(state["i"], len(script) - 1)]
        state["i"] += 1
        return {"choices": [{"message": step, "finish_reason": "tool_calls"}]}
    return post


def call(name, args):
    return {"role": "assistant", "content": "",
            "tool_calls": [{"id": f"c-{name}", "type": "function",
                            "function": {"name": name,
                                         "arguments": json.dumps(args, ensure_ascii=False)}}]}


def main() -> int:
    items = {r["id"]: r for r in
             (json.loads(l) for l in (DIR / "s3-eval-set-v2.jsonl").read_text("utf-8").splitlines()
              if l.strip())}
    kind_map = v5.load_kind_map()
    orig_post = v5.post
    ok_all = True
    print("=" * 78)
    print("run_item 假引擎回路测试（5 条，覆盖 4 类体例）")
    for pid, (want_style, want_family, obj) in CASES.items():
        it = items[pid]
        script = [call("read_material", {}),
                  call("check_draft", {"draft": json.dumps(obj, ensure_ascii=False)}),
                  call("submit_minutes", obj)]
        v5.post = make_engine(script)
        try:
            res = v5.run_item(it, kind_map, max_steps=6)
        finally:
            v5.post = orig_post
        fam = lead_family_of(res["final"].strip())
        lint_ok = "未提交" not in (res["final"] or "")
        good = (res["style"] == want_style and fam == want_family
                and res["submitted"] and len(res["final"]) > 0 and res["run_class"] == "ok")
        ok_all = ok_all and good
        print(f"  [{ 'PASS' if good else 'FAIL' }] {pid} style={res['style']} "
              f"family={fam} submitted={res['submitted']} chars={len(res['final'])} "
              f"checks={res['checks']} opening_rule={res['opening_rule']}")
        if not good:
            print("       final:", res["final"][:200])
    # 反向用例：确定体首句写错 -> lint 必须报「应以…开头」，且拼装层仍强制校正
    bad = {"decision": "会议认为该议题可行。", "owners": ["区司法局"],
           "actions": ["提高站位抓履职"], "not_stated": []}
    wl = v5.build_whitelist(items["s3-real-0001"]["input"]["documents"][0]["text"])
    lint = v5.lint_structured(json.dumps(bad, ensure_ascii=False),
                              items["s3-real-0001"]["input"]["documents"][0]["text"], wl,
                              v5.KIND_HUIBAO, v5.STYLE_HUIBAO)
    lint_bad_ok = "应以「会议确定，原则同意…」开头" in lint
    text, _ev = v5.assemble(v5.STYLE_HUIBAO, v5.KIND_HUIBAO, bad,
                            material=items["s3-real-0001"]["input"]["documents"][0]["text"],
                            wl_orgs=wl["orgs"], title="")
    forced_ok = text.startswith("会议确定，原则同意")
    ok_all = ok_all and lint_bad_ok and forced_ok
    print(f"  [{'PASS' if lint_bad_ok else 'FAIL'}] 反向用例：错误首句被 lint 指出 -> {lint[:80]}")
    print(f"  [{'PASS' if forced_ok else 'FAIL'}] 反向用例：拼装层强制校正为「会议确定，原则同意」")
    print("-" * 78)
    print("结论: " + ("PASS" if ok_all else "FAIL"))
    return 0 if ok_all else 1


if __name__ == "__main__":
    raise SystemExit(main())
