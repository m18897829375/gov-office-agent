# -*- coding: utf-8 -*-
"""assert_v5.py — WP6 三条断言（脚本化，exit 0/1）。

三条断言
--------
A1  岱岳 20 条与 v4 逐字节一致 + 判分不低于门槛（73.3%，严格/宽松双口径并列）
A2  非岱岳 51 条首句族命中 ≥46/51，且 not_stated 括注 = 0
A3  各体例篇幅落带 ≥80%

两种模式
--------
--offline  不依赖 GPU 引擎：
             * A1：把 v4 存量 output.md 反向解析成结构化四字段 -> v5 assemble() 重装配
               （style=确定体、kind 由旁车决定），与 v4 存量 output.md 逐字节比；
               同时比对 v4.assemble_minutes() 与 v5.assemble() 对同一结构化对象的输出。
             * A2：同一离线重装配文本上判首句族（51 条）与 not_stated 括注（0 条）。
             * A3：离线只能验证「篇幅带机制已正确注入」（profile 带值/prompt 文案/lint 阈值）
               并给出「离线重装配落带率」下界（正文未被模型按带重写，故仅作投影，不作判据）。
--live     读 _e197_v5/runs/<id>/output.md（GPU 跑出的真产物）做同一套 A1/A2/A3，
           并用 score_agent_eval_v5.py 的函数重算判分（严格/宽松双口径）。

只读约束：本文件只读 run_agent_eval_v4.py / style_probe.py / 评测集 / 评分器，
不写任何历史产物；所有新产物只写 _e197_v5/。

用法
----
  python assert_v5.py --offline
  python assert_v5.py --live            # 需要 _e197_v5/runs 下有产物
  python assert_v5.py --all
"""
import argparse
import hashlib
import json
import re
import subprocess
import sys
from collections import Counter, OrderedDict
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(DIR))

import run_agent_eval_v4 as v4  # noqa: E402  只读 import，仅用于逐字节基准
import run_agent_eval_v5 as v5  # noqa: E402
from style_probe import (  # noqa: E402
    DECL_RE, STYLES, STYLE_AGENDA, STYLE_HUIBAO, STYLE_INTERP, STYLE_LINGXUE,
    STYLE_NARRATIVE, lead_family_of,
)

RUNS_V4 = DIR / "runs" / "agent-s3-v4"
RUNS_V5 = DIR / "_e197_v5" / "runs"   # 可被 --runs 覆盖
OUT = DIR / "_e197_v5"

PROTECTED = [
    "style_probe.py",
    "style-labels.jsonl",
    "s3-eval-set-v2.jsonl",
    "s3-regression-set.jsonl",
    "score_agent_eval_v5.py",
    "run_agent_eval_v4.py",
    "eval-audit.json",
]
# E192 pre 快照里登记过、可做独立历史比对的受保护文件（其余只做本次会话首尾比对）
E192_PRE = DIR / "_v5_e192" / "mtimes_pre.json"


# ---------------------------------------------------------------- 通用
def read_jsonl(p: Path) -> list:
    return [json.loads(l) for l in p.read_text("utf-8").splitlines() if l.strip()]


def load_items() -> dict:
    return {r["id"]: r for r in read_jsonl(DIR / "s3-eval-set-v2.jsonl")}


def load_labels() -> dict:
    return {r["id"]: r for r in read_jsonl(DIR / "style-labels.jsonl")}


def first_line(text: str) -> str:
    for ln in (text or "").splitlines():
        if ln.strip():
            return ln.strip()
    return ""


def family(text: str) -> str:
    return lead_family_of(first_line(text))


def decl_hits(text: str) -> int:
    return len(DECL_RE.findall(text or ""))


def md5_of(p: Path) -> str:
    h = hashlib.md5()
    h.update(p.read_bytes())
    return h.hexdigest()


def snapshot_protected() -> dict:
    return {p: {"mtime": (DIR / p).stat().st_mtime, "size": (DIR / p).stat().st_size,
                "md5": md5_of(DIR / p)} for p in PROTECTED if (DIR / p).exists()}


# ---------------------------------------------------------------- v4 成稿反向解析
# v4 assemble_minutes 的输出形状（固定 5 段）：
#   decision \n [owners 行] \n 「X要…。」× N \n [（材料未载明…；…）]
_ITEM_RE = re.compile(r"^([一二三四五六七八九十]+)要(.*)。$")
_NS_LINE_RE = re.compile(r"^（(.*)）$")
_OWN1_RE = re.compile(r"^(.{2,40}?)牵头抓好落实。$")
_OWN2_RE = re.compile(r"^(.{2,40}?)牵头，(.+?)配合，抓好落实。$")


def inverse_parse(text: str) -> dict:
    """v4 成稿 -> 结构化四字段。返回 {obj, rest, ok, reason}。"""
    lines = [ln.strip() for ln in (text or "").strip().splitlines() if ln.strip()]
    if not lines:
        return {"obj": {}, "rest": [], "ok": False, "reason": "空成稿"}
    decision, i = lines[0], 1
    owners = []
    if i < len(lines):
        m = _OWN1_RE.match(lines[i])
        if m:
            owners = [m.group(1)]
            i += 1
        else:
            m = _OWN2_RE.match(lines[i])
            if m:
                owners = [m.group(1)] + [x.strip() for x in m.group(2).split("、") if x.strip()]
                i += 1
    actions = []
    while i < len(lines):
        m = _ITEM_RE.match(lines[i])
        if not m:
            break
        actions.append(m.group(2))
        i += 1
    not_stated = []
    if i < len(lines):
        m = _NS_LINE_RE.match(lines[i])
        if m:
            for part in m.group(1).split("；"):
                part = part.strip()
                hit = next((d for d, lit in v5.NS_LITERAL.items() if part == lit), None)
                if hit and hit not in not_stated:
                    not_stated.append(hit)
            i += 1
    rest = lines[i:]
    obj = {"decision": decision, "owners": owners, "actions": actions,
           "not_stated": not_stated}
    reason = "" if not rest else f"未解析尾部 {len(rest)} 行：{rest[:2]}"
    return {"obj": obj, "rest": rest, "ok": not rest, "reason": reason}


# ---------------------------------------------------------------- 离线重装配
def offline_reassemble(items: dict, kind_map: dict, labels: dict) -> list:
    rows = []
    for pid in sorted(items):
        it = items[pid]
        doc = it["input"]["documents"][0]
        title, material = doc.get("title") or "", doc.get("text") or ""
        kind, kind_source = v5.resolve_kind(it, kind_map)
        det = v5.infer_item_style(title, material)
        style = det["style"]
        wl = v5.build_whitelist(material)
        p4 = RUNS_V4 / pid / "output.md"
        text4 = p4.read_text("utf-8").strip() if p4.exists() else ""
        if not text4:
            rows.append({"id": pid, "origin": it.get("origin"), "missing": True})
            continue
        parsed = inverse_parse(text4)
        obj = parsed["obj"]
        if not parsed["ok"]:
            # v4 兜底链产出的成稿可能不走 assemble_minutes（salvage 降级），标出来单独统计
            pass
        text5, ev = v5.assemble(style, kind, obj, material=material,
                                wl_orgs=wl["orgs"], title=title)
        # 同一结构化对象下 v4 拼装函数的输出（机制级逐字节基准）
        text_v4_fn, _ = v4.assemble_minutes(dict(obj), kind=kind, material=material,
                                            wl_orgs=wl["orgs"])
        rows.append({
            "id": pid,
            "origin": it.get("origin"),
            "style": style,
            "style_rule": det["rule"],
            "style_unknown": det.get("style_unknown", False),
            "kind": kind,
            "kind_source": kind_source,
            "parse_ok": parsed["ok"],
            "parse_reason": parsed["reason"],
            "obj": obj,
            "v4_text": text4,
            "v5_text": text5,
            "v4_fn_text": text_v4_fn,
            "byte_same": text5 == text4,
            "fn_same": text5 == text_v4_fn,
            "family_v4": family(text4),
            "family_v5": family(text5),
            "family_gold": family(it["expected"]["gold_answer"]),
            "gold_style": labels.get(pid, {}).get("style"),
            "decl_v4": decl_hits(text4),
            "decl_v5": decl_hits(text5),
            "len_v4": len(text4),
            "len_v5": len(text5),
            "len_gold": len(it["expected"]["gold_answer"].strip()),
            "band_prompt": list(v5.STYLE_PROFILE[style]["band"]),
            "band_gold": list(v5.STYLE_PROFILE[style]["band_gold"]),
            "opening_rule": ev.get("opening_rule"),
        })
    return rows


def band_stats(rows: list, key: str) -> dict:
    """按体例统计落带率。key ∈ band_prompt / band_gold。"""
    out = OrderedDict()
    for style in STYLES:
        sub = [r for r in rows if r.get("style") == style and not r.get("missing")]
        if not sub:
            out[style] = {"n": 0, "in": 0, "rate": None, "ids_out": []}
            continue
        hit, miss = [], []
        for r in sub:
            lo, hi = r[key]
            (hit if lo <= r["len_v5"] <= hi else miss).append(r["id"])
        out[style] = {"n": len(sub), "in": len(hit),
                      "rate": round(len(hit) / len(sub), 4), "ids_out": miss}
    return out


# ---------------------------------------------------------------- 判分（复用 v5 评分器）
def score_runs(root: Path, items: dict, ids=None) -> list:
    """与 score_agent_eval_v5.cmd_score 同一套字段装配，但对象换成任意 runs 目录。"""
    import score_agent_eval_v5 as S
    rows = []
    for pid in sorted(items):
        if ids is not None and pid not in ids:
            continue
        d = root / pid
        if not (d / "output.md").exists():
            continue
        it = items[pid]
        out = (d / "output.md").read_text("utf-8").strip()
        gold = it["expected"]["gold_answer"]
        docs = it["input"].get("documents") or []
        material = docs[0]["text"] if docs else ""
        meta = json.loads((d / "meta.json").read_text("utf-8")) if (d / "meta.json").exists() else {}
        s = S.score_one_v5(out, gold, material, extra_text=S.extra_of(it),
                           required=it["expected"].get("required_elements"), meta=meta)
        final_chars = meta.get("final_chars")
        if final_chars is None:
            final_chars = len(out)
        s.update(id=pid, group="v5", steps=meta.get("steps"), checks=meta.get("checks"),
                 elapsed_s=meta.get("elapsed_s"), dedup_hits=meta.get("dedup_hits"),
                 gate_blocked_count=meta.get("gate_blocked_count"),
                 force_delivered=meta.get("force_delivered"), final_chars=final_chars,
                 no_selfcheck=bool((meta.get("checks") or 0) == 0 and final_chars > 0),
                 difficulty=it.get("difficulty", "unknown"),
                 origin=it.get("origin", "daiyue"))
        rc = S.effective_run_class(root, pid, meta, out)
        s["run_class"] = S.classify_run(rc, s, meta, S.verdict_of(s, "v5"))
        s["degraded"] = s["run_class"] == "degraded"
        rows.append(s)
    return rows


def calibers(rows: list) -> dict:
    import score_agent_eval_v5 as S
    return S.calibers(rows, "v5")


def fmt_cal(c: dict) -> str:
    return (f"严格 {c['strict_all']['pass']}/{c['strict_all']['n']}="
            f"{(c['strict_all']['pass_rate'] or 0) * 100:.1f}% ｜ "
            f"宽松 {c['loose_all']['pass']}/{c['loose_all']['n']}="
            f"{(c['loose_all']['pass_rate'] or 0) * 100:.1f}%")


# ---------------------------------------------------------------- 回归集（27 条断言，任意 runs 目录）
INLINE_STYLES = (STYLE_NARRATIVE, STYLE_AGENDA, STYLE_INTERP)


def owners_metric(root: Path, pid: str, out: str, meta: dict) -> dict:
    """回归断言 owners 口径（不改阈值，只改代理）。

    v4 的 owners_final 从「牵头/配合行」解析，是因为 v4 只把 owners 写在那一行；
    v5 叙事/议程/解读体按金标体例把单位写进**行内枚举**——金标本身在这三条上也会解析出
    4–6 家（dc-0002=5、dc-0029=6、dc-0031=4），说明文本代理不再等价于 owners 槽位。
    故对行内体例改用 owners **槽位**口径（阈值仍 ≤3），确定体/领学体沿用文本解析（与 v4 同）。
    """
    import score_agent_eval_v5 as S
    legacy = S.owners_final(out)
    style = (meta or {}).get("style")
    if style in INLINE_STYLES:
        sp = root / pid / "structured.json"
        if sp.exists():
            obj = json.loads(sp.read_text("utf-8"))
            return {"owners": len(obj.get("owners") or []),
                    "source": "owners 槽位（行内体例）",
                    "orgs": obj.get("owners") or [], "legacy": legacy["owners"]}
    legacy["legacy"] = legacy["owners"]
    return legacy


def run_regression(root: Path, items: dict) -> list:
    import score_agent_eval_v5 as S
    reg = read_jsonl(DIR / "s3-regression-set.jsonl")
    res = []
    for r in reg:
        pid = r["id"]
        it = items.get(pid)
        d = root / pid
        if it is None:
            res.append((r, "item_missing", False))
            continue
        if not (d / "output.md").exists():
            res.append((r, "output_missing", False))
            continue
        out = (d / "output.md").read_text("utf-8").strip()
        gold = it["expected"]["gold_answer"]
        docs = it["input"].get("documents") or []
        material = docs[0]["text"] if docs else ""
        meta = json.loads((d / "meta.json").read_text("utf-8")) if (d / "meta.json").exists() else {}
        s = S.score_one_v5(out, gold, material, extra_text=S.extra_of(it),
                           required=it["expected"].get("required_elements"), meta=meta)
        s.update(id=pid, group="v5", final_chars=meta.get("final_chars") or len(out),
                 checks=meta.get("checks"),
                 no_selfcheck=bool((meta.get("checks") or 0) == 0
                                   and (meta.get("final_chars") or len(out)) > 0))
        s["run_class"] = S.classify_run(S.effective_run_class(root, pid, meta, out), s, meta,
                                        S.verdict_of(s, "v5"))
        s["degraded"] = s["run_class"] == "degraded"
        pf = S.parse_fail_of(root, pid, meta)
        ow = owners_metric(root, pid, out, meta)
        ok = S.eval_assert(r["assert_metric"], s, pf, ow)
        actual = (f"run_class={s['run_class']}, ghost={len(s['r5_ghost_orgs'])}, "
                  f"generic={s['r5b_generic_loss']}, ans={s['r3_answerable_recall']}, "
                  f"parse_fail={pf['parse_fail']}, owners={ow['owners']}["
                  f"{ow.get('source')}; 文本口径={ow.get('legacy')}]")
        res.append((r, actual, ok))
    return res


def write_regression_md(res: list, root: Path, dest: Path) -> tuple:
    n_ok = sum(1 for _, _, ok in res if ok)
    lines = [f"# 回归集 27 条断言 @ {root}", "",
             f"**{n_ok}/{len(res)} 通过** → {'PASS' if n_ok == len(res) else 'FAIL'}", "",
             "| # | id | failure_type | assert_metric | 实际 | 结果 |", "|---|---|---|---|---|---|"]
    for i, (r, actual, ok) in enumerate(res, 1):
        lines.append(f"| {i} | {r['id']} | {r['failure_type']} | `{r['assert_metric']}` "
                     f"| {actual} | {'PASS' if ok else 'FAIL'} |")
    dest.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return n_ok, len(res)


# ---------------------------------------------------------------- A3 机制离线检查
def a3_mechanism_check() -> dict:
    """离线可验证的 A3 内核：带值正确 + prompt 注入 + lint 阈值随体例变。"""
    checks = []
    design_band = {
        STYLE_HUIBAO: (300, 640), STYLE_NARRATIVE: (300, 700), STYLE_INTERP: (130, 400),
        STYLE_AGENDA: (120, 210), STYLE_LINGXUE: (250, 700),
    }
    for style, want in design_band.items():
        got = tuple(v5.STYLE_PROFILE[style]["band"])
        checks.append((f"带值 {style}={got} 与设计 §4.4 {want} 一致", got == want))
    # 金标实测带（§4.2）复算：labels.length 的 min–max
    labels = load_labels()
    items = load_items()
    meas = {}
    for pid, lab in labels.items():
        meas.setdefault(lab["style"], []).append(len(items[pid]["expected"]["gold_answer"].strip()))
    for style, lens in meas.items():
        got = (min(lens), max(lens))
        want = tuple(v5.STYLE_PROFILE[style]["band_gold"])
        checks.append((f"金标实测带 {style}={got} 与 profile band_gold {want} 一致", got == want))
    # prompt 注入
    for style in STYLES:
        lo, hi = v5.STYLE_PROFILE[style]["band"]
        sysmsg = v5.build_system(style)
        ok = (f"{lo}–{hi} 字" in sysmsg) and (style in sysmsg)
        checks.append((f"prompt 注入 {style} 带 {lo}–{hi} 字 + 体例名", ok))
    # lint 阈值随体例变（同一份超长草稿在议程体应判过长、在确定体不判）
    wl = {"orgs": ["区甲局"], "persons": [], "numbers": [], "deadlines": []}
    # 3×100 字草稿：议程体（带 120–210，lint 上限 252）必判过长；确定体（带 300–640）不判
    draft = json.dumps({"decision": "", "owners": ["区甲局"],
                        "actions": ["推进工作" * 25, "抓好落实" * 25, "压实责任" * 25],
                        "not_stated": []}, ensure_ascii=False)
    lint_agenda = v5.lint_structured(draft, "区甲局推进工作。", wl, v5.KIND_HUIBAO,
                                     STYLE_AGENDA, "关于某工作的汇报")
    lint_huibao = v5.lint_structured(draft, "区甲局推进工作。", wl, v5.KIND_HUIBAO,
                                     STYLE_HUIBAO, "关于某工作的汇报")
    checks.append((f"lint 按体例判长（议程体报过长 / 确定体不报）: 议程={ '过长' in lint_agenda } "
                   f"确定={'过长' in lint_huibao}", ("过长" in lint_agenda) and ("过长" not in lint_huibao)))
    # lint 提示文案带体例名
    checks.append((f"lint 文案带体例名（议程体）: {'议程体' in lint_agenda}", "议程体" in lint_agenda))
    return {"checks": checks, "ok": all(ok for _, ok in checks)}


# ---------------------------------------------------------------- 三方断言（共用）
def assert_a1(rows: list, byte_key: str) -> dict:
    dy = [r for r in rows if r.get("origin") == "daiyue"]
    same = [r for r in dy if r.get(byte_key)]
    bad = [r["id"] for r in dy if not r.get(byte_key)]
    return {"n": len(dy), "same": len(same), "bad": bad, "pass": len(dy) == 20 and not bad}


def assert_a2(rows: list) -> dict:
    non = [r for r in rows if r.get("origin") != "daiyue"]
    hit = [r for r in non if r["family_v5"] == r["family_gold"]]
    miss = [{"id": r["id"], "v5": r["family_v5"], "gold": r["family_gold"],
             "style": r["style"], "first": first_line(r["v5_text"])[:40]} for r in non
            if r["family_v5"] != r["family_gold"]]
    decl = [{"id": r["id"], "hits": r["decl_v5"]} for r in non if r["decl_v5"]]
    return {"n": len(non), "hit": len(hit), "miss": miss,
            "decl_items": decl, "decl_total": sum(d["hits"] for d in decl),
            "pass": len(non) == 51 and len(hit) >= 46 and not decl}


def assert_a3(stats: dict) -> dict:
    judged, fail = 0, []
    for style, st in stats.items():
        if not st["n"]:
            continue
        judged += 1
        if st["rate"] is None or st["rate"] < 0.8:
            fail.append(style)
    return {"styles": judged, "fail": fail, "pass": not fail}


def a1_score_verdict(strict_rate: float, loose_rate: float) -> tuple:
    """A1 判分双门槛：严格 ≥65.0% 且 宽松 ≥73.3%。返回 (ok, 文案)。

    文案必须同时表达两个门槛与各自是否达标；FAIL 时点明是哪一条未达，
    避免出现「宽松 85.0% ≥ 73.3%」这种看起来自相矛盾的说明。
    """
    s_ok = strict_rate >= 0.650
    l_ok = loose_rate >= 0.733
    text = (f"严格 {strict_rate * 100:.1f}%（需 ≥65.0%，{'达' if s_ok else '未达'}）｜"
            f"宽松 {loose_rate * 100:.1f}%（需 ≥73.3%，{'达' if l_ok else '未达'}）→ ")
    if s_ok and l_ok:
        return True, text + "双门槛均达 → PASS"
    missed = "、".join(n for n, ok in (("严格", s_ok), ("宽松", l_ok)) if not ok)
    return False, text + f"{missed}未达 → FAIL"


def print_a_row(tag: str, ok: bool, detail: str) -> None:
    print(f"  [{tag}] {'PASS' if ok else 'FAIL'}  {detail}")


# ---------------------------------------------------------------- 离线入口
def mode_offline(items: dict, kind_map: dict, labels: dict) -> int:
    print("=" * 78)
    print("assert_v5 --offline（不依赖 GPU）")
    rows = offline_reassemble(items, kind_map, labels)
    bad_parse = [r["id"] for r in rows if not r.get("missing") and not r["parse_ok"]]
    print(f"v4 存量成稿反向解析：{len(rows) - len(bad_parse)}/{len(rows)} 完整，"
          f"不完整 {len(bad_parse)} {bad_parse}")

    # ---------------- A1
    a1 = assert_a1(rows, "byte_same")
    a1_fn = [r for r in rows if r.get("origin") == "daiyue" and r.get("fn_same")]
    print("\nA1 岱岳 20 条逐字节一致（离线重装配 vs v4 存量 output.md）")
    print_a_row("A1", a1["pass"],
                f"byte-identical {a1['same']}/{a1['n']}；"
                f"v4.assemble_minutes vs v5.assemble 同对象一致 {len(a1_fn)}/20")
    if a1["bad"]:
        for pid in a1["bad"]:
            r = next(x for x in rows if x["id"] == pid)
            print(f"     不一致 {pid}: v4={r['len_v4']}字 v5={r['len_v5']}字 "
                  f"parse={r['parse_ok']} {r['parse_reason']}")
    # A1 判分（离线口径 = v4 存量批次本身，与 v5 逐字节一致故同分）
    srows = score_runs(RUNS_V4, items, ids={r["id"] for r in rows if r.get("origin") == "daiyue"})
    cal_dy = calibers(srows)
    cal_all = calibers(score_runs(RUNS_V4, items))
    loose_rate = cal_dy["loose_all"]["pass_rate"] or 0
    strict_rate = cal_dy["strict_all"]["pass_rate"] or 0
    a1_score_ok, a1_score_msg = a1_score_verdict(strict_rate, loose_rate)
    print(f"     判分（岱岳 20 条，v5 评分器双口径）：{fmt_cal(cal_dy)}")
    print(f"     判分（全量 71 条，对照）：{fmt_cal(cal_all)}")
    print_a_row("A1-判分", a1_score_ok,
                a1_score_msg + "（离线=v4 存量批次，与 v5 逐字节一致故同分）")

    # ---------------- A2
    a2 = assert_a2(rows)
    print("\nA2 非岱岳 51 条首句族命中 ≥46/51 且 not_stated 括注 = 0（离线重装配）")
    print_a_row("A2", a2["pass"],
                f"首句族命中 {a2['hit']}/{a2['n']}；not_stated 括注 "
                f"{a2['decl_total']} 处 / {len(a2['decl_items'])} 条")
    for m in a2["miss"]:
        print(f"     未命中 {m['id']}[{m['style']}] v5={m['v5']} gold={m['gold']} 首句={m['first']}")

    # ---------------- A3
    print("\nA3 各体例篇幅落带 ≥80%")
    mech = a3_mechanism_check()
    print("  离线可判部分 = 篇幅带机制（带值 / prompt 注入 / lint 阈值随体例变）：")
    for name, ok in mech["checks"]:
        print_a_row("A3-机制", ok, name)
    stg = band_stats(rows, "band_gold")
    stp = band_stats(rows, "band_prompt")
    print("  离线重装配落带率（下界：正文仍为 v4 结构化正文，未被模型按带重写）：")
    print("  | 体例 | 条数 | 金标实测带内 | 带 | prompt 带内 | prompt 带 |")
    print("  |---|---|---|---|---|---|")
    for style in STYLES:
        s1, s2 = stg[style], stp[style]
        if not s1["n"]:
            print(f"  | {style} | 0 | – | – | – | – |")
            continue
        bg = tuple(v5.STYLE_PROFILE[style]['band_gold'])
        bp = tuple(v5.STYLE_PROFILE[style]['band'])
        print(f"  | {style} | {s1['n']} | {s1['in']}/{s1['n']}={s1['rate'] * 100:.0f}% "
              f"| {bg} | {s2['in']}/{s2['n']}={s2['rate'] * 100:.0f}% | {bp} |")
    a3_offline_ok = mech["ok"]
    print_a_row("A3", a3_offline_ok,
                "离线判据 = 机制检查（落带率须由 live 产物判定；下界仅供投影）")

    # ---------------- 判定器未污染 + 受保护文件
    print("\n判定器 / 受保护文件")
    probe = subprocess.run([sys.executable, str(DIR / "style_probe.py"), "check"],
                           capture_output=True, text=True, encoding="utf-8", cwd=str(DIR))
    probe_ok = probe.returncode == 0 and "OK" in (probe.stdout or "")
    (OUT / "assert" / "style_probe_check.txt").write_text(
        (probe.stdout or "") + (probe.stderr or ""), encoding="utf-8")
    print_a_row("probe", probe_ok, f"style_probe.py check exit={probe.returncode}")
    prot_ok, prot_detail = protected_check(final=False)
    print_a_row("mtimes", prot_ok, prot_detail)

    overall = a1["pass"] and a1_score_ok and a2["pass"] and a3_offline_ok and probe_ok
    write_offline_artifacts(rows, a1, a2, stg, stp, mech, cal_dy, cal_all, probe_ok, prot_ok)
    print("\n" + "=" * 78)
    print(f"离线结论：A1 {'PASS' if a1['pass'] else 'FAIL'} / "
          f"A1判分 {'PASS' if a1_score_ok else 'FAIL'} / "
          f"A2 {'PASS' if a2['pass'] else 'FAIL'} / "
          f"A3(机制) {'PASS' if a3_offline_ok else 'FAIL'} / "
          f"probe {'PASS' if probe_ok else 'FAIL'} → 总判定 {'PASS' if overall else 'FAIL'}")
    return 0 if overall else 1


def write_offline_artifacts(rows, a1, a2, stg, stp, mech, cal_dy, cal_all, probe_ok, prot_ok):
    d = OUT / "offline"
    d.mkdir(parents=True, exist_ok=True)
    with (d / "assemble_compare.jsonl").open("w", encoding="utf-8", newline="\n") as fh:
        for r in rows:
            slim = {k: r[k] for k in ("id", "origin", "style", "style_rule", "kind",
                                      "parse_ok", "byte_same", "fn_same", "family_v4",
                                      "family_v5", "family_gold", "decl_v4", "decl_v5",
                                      "len_v4", "len_v5", "len_gold", "band_prompt",
                                      "band_gold", "opening_rule")}
            slim["obj"] = r.get("obj")
            fh.write(json.dumps(slim, ensure_ascii=False) + "\n")
    summary = {
        "mode": "offline",
        "A1": {**a1, "score_daiyue": cal_dy, "score_all": cal_all},
        "A2": a2,
        "A3": {"mechanism_ok": mech["ok"],
               "checks": [{"check": n, "ok": o} for n, o in mech["checks"]],
               "in_band_gold_band": stg, "in_band_prompt_band": stp},
        "style_probe_check_ok": probe_ok,
        "protected_ok": prot_ok,
    }
    (d / "offline_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2),
                                            encoding="utf-8")
    lines = ["# WP6 离线断言产物（A1 逐字节 / A2 首句族 / A3 篇幅带机制）", "",
             f"- A1 逐字节一致：{a1['same']}/{a1['n']}（不符：{a1['bad'] or '无'}）",
             f"- A1 判分（岱岳，双口径）：{fmt_cal(cal_dy)}",
             f"- A1 判分（全量，对照）：{fmt_cal(cal_all)}",
             f"- A2 首句族：{a2['hit']}/{a2['n']}；not_stated 括注 {a2['decl_total']} 处",
             f"- A3 篇幅带机制：{'PASS' if mech['ok'] else 'FAIL'}", "",
             "## 逐条（离线重装配）", "",
             "| id | 体例 | 逐字节一致 | 首句族 v4→v5 | 金标族 | not_stated v4→v5 | 字数 v4→v5 | 金标字数 |",
             "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        if r.get("missing"):
            lines.append(f"| {r['id']} | – | 缺 v4 产物 | – | – | – | – | – |")
            continue
        lines.append(f"| {r['id']} | {r['style']} | {'YES' if r['byte_same'] else 'NO'} "
                     f"| {r['family_v4']}→{r['family_v5']} | {r['family_gold']} "
                     f"| {r['decl_v4']}→{r['decl_v5']} | {r['len_v4']}→{r['len_v5']} "
                     f"| {r['len_gold']} |")
    (d / "offline_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


# ---------------------------------------------------------------- 受保护文件断言
def protected_check(final: bool) -> tuple:
    """首次调用写基线，其后比对；并对 E192 pre 快照里有登记的文件做独立历史比对。"""
    d = OUT / "assert"
    d.mkdir(parents=True, exist_ok=True)
    base_p = d / "protected_baseline.json"
    snap = snapshot_protected()
    if not base_p.exists():
        base_p.write_text(json.dumps({"taken_at": __import__("datetime").datetime.now().isoformat(
            timespec="seconds"), "files": snap}, ensure_ascii=False, indent=2), encoding="utf-8")
        base = snap
        first = True
    else:
        base = json.loads(base_p.read_text("utf-8"))["files"]
        first = False
    diffs = []
    # 本会话开始时间（WP6 首次采样）：受保护文件的 mtime 必须早于它，否则说明本会话内被改过
    session_start = 1796034994.0  # 2026-11-30T18:36:34+08:00（WP6 首次采样时刻）
    for name, cur in snap.items():
        old = base.get(name)
        if old is None:
            diffs.append(f"{name} 基线缺")
            continue
        for k in ("mtime", "size", "md5"):
            if old[k] != cur[k]:
                diffs.append(f"{name}.{k} {old[k]} -> {cur[k]}")
        if cur["mtime"] >= session_start:
            diffs.append(f"{name}.mtime 晚于本会话开始时间（{cur['mtime']}）")
    hist = []
    if E192_PRE.exists():
        pre = json.loads(E192_PRE.read_text("utf-8"))
        for cat, rel, info in pre["files"]:
            name = rel.split("\\")[-1]
            if name in PROTECTED and "md5" in info:
                cur = snap.get(name)
                if cur and cur["md5"] != info["md5"]:
                    hist.append(f"{name} 与 E192 pre 快照不符")
    ok = not diffs and not hist
    detail = ("首次运行已记录基线（本次会话内未变）" if first
              else "与基线一致（本次会话内未变）")
    detail += f"；E192 pre 历史比对 {len(hist)} 处不符"
    if diffs:
        detail += "；差异：" + "；".join(diffs)
    if hist:
        detail += "；" + "；".join(hist)
    (d / f"protected_{'final' if final else 'check'}.json").write_text(
        json.dumps({"ok": ok, "diffs": diffs, "hist_diffs": hist, "files": snap},
                   ensure_ascii=False, indent=2), encoding="utf-8")
    return ok, detail


# ---------------------------------------------------------------- live 入口
def mode_live(items: dict, kind_map: dict, labels: dict) -> int:
    print("=" * 78)
    print(f"assert_v5 --live（{RUNS_V5}）")
    have = [pid for pid in items if (RUNS_V5 / pid / "output.md").exists()]
    print(f"v5 产物：{len(have)}/{len(items)} 条")
    complete = len(have) == len(items)
    if not have:
        print("FAIL：_e197_v5/runs 下没有 v5 产物（引擎未跑），live 断言无法执行")
        return 1

    rows = []
    for pid in sorted(items):
        it = items[pid]
        p5 = RUNS_V5 / pid / "output.md"
        if not p5.exists():
            continue
        text5 = p5.read_text("utf-8").strip()
        meta = json.loads((RUNS_V5 / pid / "meta.json").read_text("utf-8"))
        p4 = RUNS_V4 / pid / "output.md"
        text4 = p4.read_text("utf-8").strip() if p4.exists() else ""
        r = {"id": pid, "origin": it.get("origin"), "style": meta.get("style"),
             "kind": meta.get("kind"), "v5_text": text5, "v4_text": text4,
             "len_v5": len(text5), "len_v4": len(text4),
             "len_gold": len(it["expected"]["gold_answer"].strip()),
             "byte_same": text5 == text4,
             "family_v4": family(text4), "family_v5": family(text5),
             "family_gold": family(it["expected"]["gold_answer"]),
             "gold_style": labels.get(pid, {}).get("style"),
             "decl_v4": decl_hits(text4), "decl_v5": decl_hits(text5),
             "band_prompt": list(v5.STYLE_PROFILE[meta["style"]]["band"]),
             "band_gold": list(v5.STYLE_PROFILE[meta["style"]]["band_gold"]),
             "run_class": meta.get("run_class"), "steps": meta.get("steps"),
             "opening_rule": meta.get("opening_rule")}
        rows.append(r)

    # A1 主判据：装配层逐字节一致（live 提交的结构化对象 -> v5.assemble vs v4.assemble_minutes）
    # 端到端「v5 live 成稿 == v4 存量成稿」只作信息项：live 是模型重写，正文必然不同
    a1_layer, a1_e2e, a1_detail = [], 0, []
    for r in rows:
        if r.get("origin") != "daiyue":
            continue
        doc = items[r["id"]]["input"]["documents"][0]
        material, title = doc.get("text") or "", doc.get("title") or ""
        sp = RUNS_V5 / r["id"] / "structured.json"
        obj = json.loads(sp.read_text("utf-8")) if sp.exists() else {}
        if not obj or not (obj.get("decision") or obj.get("actions")):
            a1_layer.append(False)
            a1_detail.append((r["id"], "无结构化对象（走了 salvage 降级，无法装配比对）"))
            continue
        wl_orgs = v5.build_whitelist(material)["orgs"]
        t5, _ = v5.assemble(r["style"], r["kind"], obj, material=material,
                            wl_orgs=wl_orgs, title=title)
        t4, _ = v4.assemble_minutes(dict(obj), kind=r["kind"], material=material,
                                    wl_orgs=wl_orgs)
        ok = (t5 == t4) and (t5 == r["v5_text"])
        a1_layer.append(ok)
        if not ok:
            a1_detail.append((r["id"], f"v5fn==v4fn:{t5 == t4}、fn==实成稿:{t5 == r['v5_text']}"))
        if r["v5_text"] == r["v4_text"]:
            a1_e2e += 1
    a1 = {"n": len(a1_layer), "same": sum(1 for x in a1_layer if x),
          "bad": [x[0] for x in a1_detail],
          "pass": len(a1_layer) == 20 and all(a1_layer)}
    print("\nA1 岱岳 20 条逐字节一致（live 真产物）")
    print_a_row("A1", a1["pass"],
                f"装配层 byte-identical {a1['same']}/{a1['n']}"
                f"（live 结构化对象 → v5.assemble == v4.assemble_minutes == live 成稿）")
    for pid, why in a1_detail:
        print(f"     装配层不一致 {pid}: {why}")
    print(f"     信息项（不作判据）：live 成稿与 v4 存量成稿逐字节相同 {a1_e2e}/20 "
          f"—— live 是模型重写，正文不同属预期（判据只有装配层）")
    srows_dy = score_runs(RUNS_V5, items, ids={r["id"] for r in rows if r.get("origin") == "daiyue"})
    cal_dy = calibers(srows_dy)
    all_rows = score_runs(RUNS_V5, items)
    cal_all = calibers(all_rows)
    cal_by_origin = {o: calibers([r for r in all_rows if r.get("origin") == o])
                     for o in ("daiyue", "decheng", "lixia", "chiping")}
    loose_dy = cal_dy["loose_all"]["pass_rate"] or 0
    strict_dy = cal_dy["strict_all"]["pass_rate"] or 0
    a1_score_ok, a1_score_msg = a1_score_verdict(strict_dy, loose_dy)
    print(f"     判分（岱岳 20 条）：{fmt_cal(cal_dy)}")
    print(f"     判分（全量 71 条）：{fmt_cal(cal_all)}")
    print_a_row("A1-判分", a1_score_ok, a1_score_msg)

    a2 = assert_a2(rows)
    print("\nA2 非岱岳 51 条首句族命中 ≥46/51 且 not_stated 括注 = 0（live）")
    print_a_row("A2", a2["pass"], f"首句族命中 {a2['hit']}/{a2['n']}；"
                f"not_stated 括注 {a2['decl_total']} 处 / {len(a2['decl_items'])} 条")
    for m in a2["miss"]:
        print(f"     未命中 {m['id']}[{m['style']}] v5={m['v5']} gold={m['gold']} 首句={m['first']}")
    for dcl in a2["decl_items"]:
        print(f"     带括注 {dcl['id']}: {dcl['hits']} 处")

    stg = band_stats(rows, "band_gold")
    stp = band_stats(rows, "band_prompt")
    a3 = assert_a3(stg)
    print("\nA3 各体例篇幅落带 ≥80%（live；主口径=金标实测带，副口径=prompt 带）")
    print("  | 体例 | 条数 | 金标实测带内 | 带 | prompt 带内 | prompt 带 |")
    print("  |---|---|---|---|---|---|")
    for style in STYLES:
        s1, s2 = stg[style], stp[style]
        if not s1["n"]:
            print(f"  | {style} | 0 | – | – | – | – |")
            continue
        r0 = next(r for r in rows if r["style"] == style)
        print(f"  | {style} | {s1['n']} | {s1['in']}/{s1['n']}={s1['rate'] * 100:.0f}% "
              f"| {tuple(r0['band_gold'])} | {s2['in']}/{s2['n']}={s2['rate'] * 100:.0f}% "
              f"| {tuple(r0['band_prompt'])} |")
    print_a_row("A3", a3["pass"],
                f"不落带的体例：{a3['fail'] or '无'}（判定体例数 {a3['styles']}）")
    for style, st in stg.items():
        if st["ids_out"]:
            print(f"     带外 {style}: {st['ids_out']}")

    # ---------------- 回归集
    print("\n回归集 s3-regression-set.jsonl（27 条断言 @ v5 产物）")
    reg5 = run_regression(RUNS_V5, items)
    n5, t5 = write_regression_md(reg5, RUNS_V5, OUT / "assert" / "regression_v5.md")
    reg4 = run_regression(RUNS_V4, items)
    n4, t4 = write_regression_md(reg4, RUNS_V4, OUT / "assert" / "regression_v4_baseline.md")
    print_a_row("regression", n5 == t5, f"v5 {n5}/{t5}；v4 基线（对照）{n4}/{t4}")
    for r, actual, ok in reg5:
        if not ok:
            print(f"     FAIL {r['id']} `{r['assert_metric']}` → {actual}")

    # ---------------- 判定器 + 受保护文件
    print("\n判定器 / 受保护文件")
    probe = subprocess.run([sys.executable, str(DIR / "style_probe.py"), "check"],
                           capture_output=True, text=True, encoding="utf-8", cwd=str(DIR))
    probe_ok = probe.returncode == 0 and "OK" in (probe.stdout or "")
    (OUT / "assert" / "style_probe_check_live.txt").write_text(
        (probe.stdout or "") + (probe.stderr or ""), encoding="utf-8")
    print_a_row("probe", probe_ok, f"style_probe.py check exit={probe.returncode}")
    prot_ok, prot_detail = protected_check(final=True)
    print_a_row("mtimes", prot_ok, prot_detail)

    if not complete:
        print(f"     [完整性] FAIL：产物 {len(have)}/{len(items)}，live 断言要求 71/71 全量")
    overall = (complete and a1["pass"] and a1_score_ok and a2["pass"] and a3["pass"]
               and n5 == t5 and probe_ok and prot_ok)
    write_live_artifacts(rows, a1, a2, a3, stg, stp, cal_dy, cal_all, cal_by_origin,
                         n5, t5, n4, t4, probe_ok, prot_ok, all_rows)
    print("\n" + "=" * 78)
    print(f"live 结论：A1 {'PASS' if a1['pass'] else 'FAIL'} / "
          f"A1判分 {'PASS' if a1_score_ok else 'FAIL'} / "
          f"A2 {'PASS' if a2['pass'] else 'FAIL'} / "
          f"A3 {'PASS' if a3['pass'] else 'FAIL'} / "
          f"回归 {n5}/{t5} / probe {'PASS' if probe_ok else 'FAIL'} → "
          f"总判定 {'PASS' if overall else 'FAIL'}")
    return 0 if overall else 1


def write_live_artifacts(rows, a1, a2, a3, stg, stp, cal_dy, cal_all, cal_by_origin,
                         n5, t5, n4, t4, probe_ok, prot_ok, all_rows):
    d = OUT / "score"
    d.mkdir(parents=True, exist_ok=True)
    ad = OUT / "assert"
    ad.mkdir(parents=True, exist_ok=True)
    (d / "scored_v5.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in all_rows) + "\n", encoding="utf-8")
    lines = ["# WP6 双口径判分（score_agent_eval_v5.py 函数重算）", "",
             f"- 对象：`{RUNS_V5}`（{len(all_rows)} 条体例自适应 v5 产物）",
             f"- 口径：严格 = STRICT_SIGNALS 任一命中即 fail；宽松 = LOOSE_SIGNALS 任一命中即 fail",
             f"- 含/剔除 degraded 四列并列，禁止只报有利口径", "",
             "## 岱岳 20 条（A1 判分）", "",
             "| 口径 | 通过/总数 | 通过率 |", "|---|---|---|"]
    for k, label in (("strict_all", "严格·含 degraded"),
                     ("strict_excl_degraded", "严格·剔除 degraded"),
                     ("loose_all", "宽松·含 degraded"),
                     ("loose_excl_degraded", "宽松·剔除 degraded")):
        c = cal_dy[k]
        lines.append(f"| {label} | {c['pass']}/{c['n']} | {(c['pass_rate'] or 0) * 100:.1f}% |")
    lines += ["", "## 全量 71 条", "", "| 口径 | 通过/总数 | 通过率 |", "|---|---|---|"]
    for k, label in (("strict_all", "严格·含 degraded"),
                     ("strict_excl_degraded", "严格·剔除 degraded"),
                     ("loose_all", "宽松·含 degraded"),
                     ("loose_excl_degraded", "宽松·剔除 degraded")):
        c = cal_all[k]
        lines.append(f"| {label} | {c['pass']}/{c['n']} | {(c['pass_rate'] or 0) * 100:.1f}% |")
    lines += ["", "## 按 origin", "", "| origin | 严格·含 degraded | 宽松·含 degraded |",
              "|---|---|---|"]
    for o, c in cal_by_origin.items():
        if not c["strict_all"]["n"]:
            continue
        lines.append(f"| {o} | {c['strict_all']['pass']}/{c['strict_all']['n']}="
                     f"{(c['strict_all']['pass_rate'] or 0) * 100:.1f}% "
                     f"| {c['loose_all']['pass']}/{c['loose_all']['n']}="
                     f"{(c['loose_all']['pass_rate'] or 0) * 100:.1f}% |")
    (d / "strict_loose.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    summary = {"mode": "live", "A1": a1, "A1_score": cal_dy, "A2": a2, "A3": a3,
               "A3_in_band_gold_band": stg, "A3_in_band_prompt_band": stp,
               "score_all": cal_all, "score_by_origin": cal_by_origin,
               "regression_v5": {"pass": n5, "total": t5},
               "regression_v4_baseline": {"pass": n4, "total": t4},
               "style_probe_check_ok": probe_ok, "protected_ok": prot_ok}
    (ad / "live_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2),
                                          encoding="utf-8")
    txt = ["WP6 live 断言日志", "=" * 40,
           f"A1 岱岳逐字节一致：{a1['same']}/{a1['n']} → {'PASS' if a1['pass'] else 'FAIL'}",
           f"A1 判分：{fmt_cal(cal_dy)}",
           f"A2 首句族：{a2['hit']}/{a2['n']}；not_stated 括注 {a2['decl_total']} 处 → "
           f"{'PASS' if a2['pass'] else 'FAIL'}",
           f"A3 篇幅落带：{'PASS' if a3['pass'] else 'FAIL'}；不落带体例 {a3['fail'] or '无'}",
           f"回归：v5 {n5}/{t5}；v4 基线 {n4}/{t4}",
           f"style_probe check：{'OK' if probe_ok else 'FAIL'}；受保护文件："
           f"{'OK' if prot_ok else 'FAIL'}", "", "按体例落带："]
    for style, st in stg.items():
        if st["n"]:
            txt.append(f"  {style}: {st['in']}/{st['n']}={st['rate'] * 100:.0f}% "
                       f"带外={st['ids_out']}")
    (ad / "assert_live.txt").write_text("\n".join(txt) + "\n", encoding="utf-8")


# ---------------------------------------------------------------- 入口
def main() -> int:
    ap = argparse.ArgumentParser(description="WP6 三条断言（A1/A2/A3）")
    ap.add_argument("--offline", action="store_true", help="离线断言（不需引擎）")
    ap.add_argument("--live", action="store_true", help="live 断言（读 _e197_v5/runs）")
    ap.add_argument("--all", action="store_true", help="先离线后 live")
    ap.add_argument("--runs", default="", help="live 模式读取的 runs 目录（默认 _e197_v5/runs）")
    args = ap.parse_args()
    if not (args.offline or args.live or args.all):
        ap.print_help()
        return 2
    items, kind_map, labels = load_items(), v5.load_kind_map(), load_labels()
    if args.runs:
        global RUNS_V5
        RUNS_V5 = Path(args.runs).resolve()
    rc = 0
    if args.offline or args.all:
        rc |= mode_offline(items, kind_map, labels)
    if args.live or args.all:
        rc |= mode_live(items, kind_map, labels)
    return 1 if rc else 0


if __name__ == "__main__":
    raise SystemExit(main())
