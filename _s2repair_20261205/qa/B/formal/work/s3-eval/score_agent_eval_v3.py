# -*- coding: utf-8 -*-
"""评分器 v3（新文件，不改 v1/v2）：机构别名归一 + r3 双口径 + 新标签。

在 score_agent_eval_v2（A/B 双组、分片、双口径 bad 剔除、p50/p95）基础上：
  1. ORG 正则扩展后缀：局|委员会|办公室|中心|大队|分局|院|委办|专委会|指挥部|领导小组|联席办|集团|部
     （"部"仅在不接"门/署"时生效，避免"有关部门/政府部署"类垃圾抽取）。
  2. normalize_org 别名归一：去市/区/县/镇行政前缀；"安全生产委员会→安委会"、
     "委员会→委"、"办公室→办"、"安委办→安委会办" 等系统性缩写收敛；
     命中 = 归一后相等 / 互为子串 / SequenceMatcher ≥ 0.7。
  3. r3 双口径：r3_answerable_recall（分母仅为"材料中可答"的金标单位）、
     r3_unanswerable（G 全部不在 M 的条目单列，不进分母）、r3_legacy（旧口径，分母全 G，
     但命中判定用新归一规则，用于与 v2 的 0.506 对照）。
  4. 新标签：r9_person_ghost / r10_deadline_ghost / low_traceability(r8<0.8) /
     no_selfcheck(B 组 checks=0 且 final_chars>0)；GENERIC 词表扩充。

产物：agent-score-v4.jsonl / agent-score-v4-summary.json
"""
import json
import re
import statistics
import sys
from difflib import SequenceMatcher
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
DIR = Path(__file__).resolve().parent

# 复用 v1 基础评分（r1/r2/r4/r6/r7/r8 口径不变）与 v2 汇总/分片/分位数函数
import score_agent_eval as base  # noqa: E402
import score_agent_eval_v2 as v2  # noqa: E402

GROUPS = {"a": DIR / "runs" / "agent-s3-v1", "b": DIR / "runs" / "agent-s3-v2"}
# C 组（agent-s3-v3 运行器）目录存在才纳入；条目可少于 A/B，正常出部分结果
if (DIR / "runs" / "agent-s3-v3").is_dir():
    GROUPS["c"] = DIR / "runs" / "agent-s3-v3"

# ---------------------------------------------------------------- 机构抽取与归一
ORG = re.compile(
    r"(?:区|市|县|镇)[一-龥（）]{1,12}?"
    r"(?:局|委员会|办公室|中心|大队|分局|院|委办|专委会|指挥部|领导小组|联席办|集团|部)")
# "X部门/X部署" 中的"部"不是机构后缀
_ORG_TAIL_STOP = "门署"
# 抽取体(boby)含这些词的是泛化指称/动词残片，不是具体单位
# 第二段为 v3.1 增补：格局/布局/体系/机制类尾字伪机构（如"镇发展格局"）、
# 「第X届委员会」届次表述、「消费/会议/精神」类功能表述（如"区域消费中心"）。
# 注意：发展/改革/工作 不过滤——"区公路事业发展中心"类真实机构大量含这些字。
_ORG_BODY_JUNK = re.compile(
    r"(各|有关|相关|其他|大局|干部|党组织|募捐|捐助|决策|落实|亲自|上级"
    r"|格局|布局|体系|机制|第[一二三四五六七八九十百\d]+届|消费|精神|会议)")

GENERIC = re.compile(
    r"(各镇街|各有关部门|有关单位|相关部门|各部门单位|区直各部门"
    r"|各重点执法单位|各级各有关部门|相关成员单位|各承办单位|相关责任单位)")


def _canon(s: str) -> str:
    """系统性缩写收敛（长词优先，方向：全称→通用简称，保证两侧一致）。"""
    s = re.sub(r"\s+", "", s)
    s = s.replace("消防安全委员会", "消安委会")
    s = s.replace("安全生产委员会", "安委会")
    s = s.replace("消安委办", "消安委会办")
    s = s.replace("安委办", "安委会办")
    s = s.replace("委员会", "委")
    s = s.replace("办公室", "办")
    return s


def normalize_org(s: str) -> str:
    """机构名归一：去行政前缀（市/区/县/镇，可叠加）+ 缩写收敛。"""
    s = re.sub(r"\s+", "", s)
    s = re.sub(r"^中共", "", s)
    while s and s[0] in "市区县镇":
        s = s[1:]
    return _canon(s)


def extract_orgs(text: str) -> set:
    out = set()
    for m in ORG.finditer(text):
        tok = m.group()
        if tok.endswith("部"):
            nxt = text[m.end()] if m.end() < len(text) else ""
            if nxt in _ORG_TAIL_STOP:
                continue  # X部门 / X部署
        body = tok.lstrip("市区县镇")
        if _ORG_BODY_JUNK.search(body):
            continue
        out.add(tok)
    return out


def org_hit(g: str, outs: set) -> bool:
    """归一后相等 / 互为子串 / 相似度 ≥ 0.7。"""
    ng = normalize_org(g)
    if not ng:
        return False
    for o in outs:
        no = normalize_org(o)
        if not no:
            continue
        if ng == no or ng in no or no in ng:
            return True
        if SequenceMatcher(None, ng, no).ratio() >= 0.7:
            return True
    return False


def org_in_text(g: str, canon_text: str) -> bool:
    ng = normalize_org(g)
    return bool(ng) and ng in canon_text


# ---------------------------------------------------------------- 人名 / 时限
# 注意（lead 裁决确认）：姓名（职务）形式按「（前 2–4 个汉字」抓人名，极端语序下可能
# 卷入虚字（如「由张三」），目前靠 PERSON_STOP/TITLE_WORDS 过滤，精度不保证 100%。
PERSON_TONGZHI = re.compile(r"([一-龥]{2,3})同志")
PERSON_TITLE = re.compile(r"([一-龥]{2,4})[（(]([^（）()]{1,15})[）)]")
TITLE_WORDS = ("书记", "主任", "局长", "部长", "区长", "市长", "县长", "镇长",
               "组长", "科长", "院长", "经理", "总工", "负责人", "主席")
PERSON_STOP = {"各位", "大家", "全体", "同志", "广大", "与会", "参会", "列席"}

DEADLINE = re.compile(
    r"(\d{4}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日\s*前"
    r"|\d{4}\s*年\s*\d{1,2}\s*月\s*底\s*前"
    r"|\d{4}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日"
    r"|\d{1,2}\s*月\s*\d{1,2}\s*日\s*前"
    r"|\d{1,2}\s*月\s*底\s*前"
    r"|\d{4}\s*年\s*底\s*前"
    r"|\d+\s*年内"          # 如「2年内」，须排在裸「年内」之前
    r"|年底前|季度前|月底前|年内)")


def person_ghosts(out: str, material: str, gold: str) -> list:
    names = set(PERSON_TONGZHI.findall(out))
    for m in PERSON_TITLE.finditer(out):
        if any(w in m.group(2) for w in TITLE_WORDS):
            names.add(m.group(1))
    names = {n for n in names if n not in PERSON_STOP
             and not any(w in n for w in TITLE_WORDS)}
    return sorted(n for n in names if n not in material and n not in gold)


def deadline_ghosts(out: str, material: str, gold: str) -> list:
    flat = lambda s: re.sub(r"\s+", "", s)  # noqa: E731
    m_flat, g_flat = flat(material), flat(gold)
    seen, ghosts = set(), []
    for d in DEADLINE.findall(out):
        d = flat(d)
        if d in seen:
            continue
        seen.add(d)
        if d not in m_flat and d not in g_flat:
            ghosts.append(d)
    return ghosts


# ---------------------------------------------------------------- 单条评分
def score_one_v3(out: str, gold: str, material: str) -> dict:
    s = base.score_one(out, gold, material)  # v2 口径（org 相关字段随后覆盖）
    s["r3_org_recall_v2"] = s["r3_org_recall"]      # 旧抽取+旧命中，留档对照
    s["r5_ghost_orgs_v2"] = s["r5_ghost_orgs"]
    s["r5b_generic_loss_v2"] = s["r5b_generic_loss"]

    o_org, g_org, m_org = extract_orgs(out), extract_orgs(gold), extract_orgs(material)
    c_out, c_mat, c_gold = _canon(out), _canon(material), _canon(gold)

    # r5 ghost：归一后在材料/金标全文与机构集合中均无依据
    ghost = sorted(u for u in o_org
                   if not org_in_text(u, c_mat) and not org_in_text(u, c_gold)
                   and not org_hit(u, m_org | g_org))

    # r3：命中 = 归一命中输出机构集合，或归一后子串于输出全文
    def hit(g: str) -> bool:
        return org_hit(g, o_org) or org_in_text(g, c_out)

    answerable = [g for g in g_org if org_in_text(g, c_mat) or org_hit(g, m_org)]
    r3_legacy = (sum(1 for g in g_org if hit(g)) / len(g_org)) if g_org else None
    r3_ans = (sum(1 for g in answerable if hit(g)) / len(answerable)) if answerable else None

    generic_loss = bool(g_org) and not any(hit(g) for g in g_org) and bool(GENERIC.search(out))

    s.update({
        "r3_org_recall": None if r3_legacy is None else round(r3_legacy, 3),  # legacy 口径
        "r3_answerable_recall": None if r3_ans is None else round(r3_ans, 3),
        "r3_gold_orgs": len(g_org),
        "r3_answerable_n": len(answerable),
        "r3_unanswerable": len(g_org) - len(answerable),  # 本条不可答单位数
        "r5_ghost_orgs": ghost,
        "r5b_generic_loss": generic_loss,
        "r9_person_ghost": person_ghosts(out, material, gold),
        "r10_deadline_ghost": deadline_ghosts(out, material, gold),
        "low_traceability": bool(s["r8_num_traceable"] is not None and s["r8_num_traceable"] < 0.8),
    })
    return s


# ---------------------------------------------------------------- 汇总
NEW_METRIC_KEYS = ["r3_answerable_recall_mean", "r3_unanswerable_items",
                   "r9_person_ghost_items", "r10_deadline_ghost_items",
                   "low_traceability_items", "no_selfcheck_items"]


def group_stats_v3(rows: list) -> dict:
    st = v2.group_stats(rows)
    if not rows:
        return st
    st["r3_legacy_mean"] = st["r3_org_recall_mean"]
    st["r3_answerable_recall_mean"] = v2.mean_of(rows, "r3_answerable_recall")
    st["r3_answerable_items"] = sum(1 for r in rows if r["r3_answerable_recall"] is not None)
    st["r3_unanswerable_items"] = sum(
        1 for r in rows if r["r3_gold_orgs"] > 0 and r["r3_answerable_n"] == 0)
    st["r3_unanswerable_orgs"] = sum(r["r3_unanswerable"] for r in rows)
    for key, fld in (("r9_person_ghost_items", "r9_person_ghost"),
                     ("r10_deadline_ghost_items", "r10_deadline_ghost")):
        st[key] = sum(1 for r in rows if r[fld])
        st[key.replace("_items", "_ids")] = sorted(r["id"] for r in rows if r[fld])
    st["low_traceability_items"] = sum(1 for r in rows if r["low_traceability"])
    st["low_traceability_ids"] = sorted(r["id"] for r in rows if r["low_traceability"])
    st["no_selfcheck_items"] = sum(1 for r in rows if r["no_selfcheck"])
    st["no_selfcheck_ids"] = sorted(r["id"] for r in rows if r["no_selfcheck"])
    st["r3_org_recall_v2_mean"] = v2.mean_of(rows, "r3_org_recall_v2")
    st["ghost_items_v2"] = sum(1 for r in rows if r["r5_ghost_orgs_v2"])
    st["generic_loss_items_v2"] = sum(1 for r in rows if r["r5b_generic_loss_v2"])
    return st


def diff_v3(a: dict, b: dict) -> dict:
    d = v2.diff_b_minus_a(a, b)
    for k in NEW_METRIC_KEYS:
        va, vb = a.get(k), b.get(k)
        d[k] = round(vb - va, 3) if isinstance(va, (int, float)) and isinstance(vb, (int, float)) else None
    return d


def selftest() -> None:
    """judge 确认的别名用例自证。"""
    a = normalize_org("区安委办")
    b = normalize_org("区安委会办公室")
    c = normalize_org("区安全生产委员会及其办公室")
    assert a == b == "安委会办", (a, b)
    assert "安委会" in c, c                     # 收敛后可互相锚定
    assert org_hit("区安委办", {"区安委会办公室"})
    assert org_hit("区安委会办公室", {"区安全生产委员会及其办公室"})
    assert org_hit("市生态环境局岱岳分局", {"区生态环境分局"})
    assert org_hit("区生态环境分局", {"市生态环境局岱岳分局"})
    assert org_hit("区消安委办", {"区消防安全委员会"})
    # "X部门/X部署" 不应抽成机构
    assert not extract_orgs("区政府有关部门、市相关部门要落实")
    assert "区安委办" in extract_orgs("区安委办牵头抓落实")
    print("[selftest] 别名归一 5 组断言全部通过")


# ---------------------------------------------------------------- 主流程
def main() -> int:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--items-file", default="s3-eval-set-v2.jsonl")
    ap.add_argument("--out-prefix", default="agent-score-v4")
    a = ap.parse_args()
    selftest()

    src = DIR / a.items_file
    items = {i["id"]: i for i in
             (json.loads(l) for l in src.read_text("utf-8").splitlines() if l.strip())}

    audit_file = DIR / "eval-audit.json"
    bad_ids = []
    if audit_file.exists():
        audit = json.loads(audit_file.read_text("utf-8"))
        entries = audit.values() if isinstance(audit, dict) else audit
        bad_ids = [e["id"] for e in entries if e.get("bad")]

    rows = []
    for pid, it in sorted(items.items()):
        gold = it["expected"]["gold_answer"]
        material = it["input"]["documents"][0]["text"]
        for g, root in GROUPS.items():
            d = root / pid
            if not (d / "output.md").exists():
                continue
            out = (d / "output.md").read_text("utf-8").strip()
            meta = json.loads((d / "meta.json").read_text("utf-8")) \
                if (d / "meta.json").exists() else {}
            s = score_one_v3(out, gold, material)
            final_chars = meta.get("final_chars")
            if final_chars is None:
                final_chars = len(out)
            s.update(id=pid, group=g,
                     run_class=meta.get("run_class"),
                     steps=meta.get("steps"), checks=meta.get("checks"),
                     elapsed_s=meta.get("elapsed_s"),
                     dedup_hits=meta.get("dedup_hits"),
                     gate_blocked_count=meta.get("gate_blocked_count"),
                     force_delivered=meta.get("force_delivered"),
                     final_chars=final_chars,
                     # no_selfcheck 适用于带自检机制的 B/C 组运行器（A 组恒 False）
                     no_selfcheck=bool(g in ("b", "c") and (meta.get("checks") or 0) == 0
                                       and final_chars > 0),
                     difficulty=it.get("difficulty", "unknown"),
                     origin=it.get("origin", "daiyue"))
            rows.append(s)

    (DIR / f"{a.out_prefix}.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")

    rows_a = [r for r in rows if r["group"] == "a"]
    rows_b = [r for r in rows if r["group"] == "b"]
    rows_c = [r for r in rows if r["group"] == "c"]

    def with_sensitivity(rs: list) -> dict:
        clean = [r for r in rs if r["id"] not in bad_ids]
        return {"all": group_stats_v3(rs), "excl_bad": group_stats_v3(clean)}

    sum_a, sum_b = with_sensitivity(rows_a), with_sensitivity(rows_b)
    sum_c = with_sensitivity(rows_c) if "c" in GROUPS else None
    summary = {
        "items_file": a.items_file,
        "scorer": "score_agent_eval_v3.py（别名归一 + r3 双口径 + r9/r10/low_traceability/no_selfcheck）",
        "groups": {g: str(p) for g, p in GROUPS.items()},
        "bad_ids": bad_ids,
        "percentile_note": "p50/p95 为线性插值分位数（(n-1)*q 定位，numpy 'linear' 口径）",
        "r9_note": "r9 的「姓名（职务）」按括号前 2–4 个汉字抓人名，极端语序下可能卷入虚字"
                   "（如「由张三」），靠停用词过滤，精度不保证 100%（lead 已裁决接受）",
        "r10_note": "r10 时限含 XXXX年X月X日前 / X月X日前 / X月底前 / 年底前 / \\d+年内 / 年内等，"
                    "按字面在材料与金标中查无依据即列出",
        "a": sum_a, "b": sum_b,
        "diff_b_minus_a": {"all": diff_v3(sum_a["all"], sum_b["all"]),
                           "excl_bad": diff_v3(sum_a["excl_bad"], sum_b["excl_bad"])},
        "slices": {"by_origin": {g: v2.slice_stats(rs, "origin")
                                 for g, rs in (("a", rows_a), ("b", rows_b), ("c", rows_c)) if rs},
                   "by_difficulty": {g: v2.slice_stats(rs, "difficulty")
                                     for g, rs in (("a", rows_a), ("b", rows_b), ("c", rows_c)) if rs}},
    }
    if sum_c is not None:
        summary["c"] = sum_c
        summary["diff_c_minus_b"] = {"all": diff_v3(sum_b["all"], sum_c["all"]),
                                     "excl_bad": diff_v3(sum_b["excl_bad"], sum_c["excl_bad"])}
        # 同题对比：只在 C∩B 交集 id 上算差值，剔除选题偏差（lead 裁决）
        common = sorted({r["id"] for r in rows_b} & {r["id"] for r in rows_c})
        cb = with_sensitivity([r for r in rows_b if r["id"] in common])
        cc = with_sensitivity([r for r in rows_c if r["id"] in common])
        summary["diff_c_minus_b_common_ids"] = {
            "n": len(common), "ids": common,
            "note": "仅在 C∩B 交集条目上重算两组统计后取差，避免 C 组选题偏差",
            "all": diff_v3(cb["all"], cc["all"]),
            "excl_bad": diff_v3(cb["excl_bad"], cc["excl_bad"]),
        }
    (DIR / f"{a.out_prefix}-summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    # ---------- 逐条表 ----------
    print(f"\n{'id':<14}{'组':>3}{'步':>3}{'字':>6}{'R1':>4}{'R3L':>6}{'R3A':>6}"
          f"{'不可答':>5}{'重合':>7}{'数字':>6}{'编造':>5}{'泛化':>5}{'R9':>4}{'R10':>4}{'低溯':>5}{'零检':>5}")
    for r in rows:
        fmt = lambda x: f"{x:>6.2f}" if x is not None else f"{'-':>6}"  # noqa: E731
        print(f"{r['id']:<14}{r['group']:>3}{r['steps'] or 0:>3}{r['out_chars']:>6}"
              f"{'Y' if r['r1_decision'] else 'N':>4}{fmt(r['r3_org_recall'])}{fmt(r['r3_answerable_recall'])}"
              f"{r['r3_unanswerable']:>5}{r['r7_gold_coverage']:>7.3f}{r['r8_num_traceable']:>6.2f}"
              f"{len(r['r5_ghost_orgs']):>5}{'G' if r['r5b_generic_loss'] else '-':>5}"
              f"{len(r['r9_person_ghost']):>4}{len(r['r10_deadline_ghost']):>4}"
              f"{'Y' if r['low_traceability'] else '':>5}{'Y' if r['no_selfcheck'] else '':>5}")

    # ---------- 汇总 ----------
    print("\n===== 汇总（含 bad）=====")
    blk = {"a": sum_a["all"], "b": sum_b["all"],
           "diff_b_minus_a": summary["diff_b_minus_a"]["all"]}
    if sum_c is not None:
        blk["c"] = sum_c["all"]
        blk["diff_c_minus_b"] = summary["diff_c_minus_b"]["all"]
        blk["diff_c_minus_b_common_ids"] = summary["diff_c_minus_b_common_ids"]
    print(json.dumps(blk, ensure_ascii=False, indent=2))
    print(f"\n===== 剔除 bad（{len(bad_ids)} 条: {', '.join(bad_ids)}）=====")
    blk = {"a": sum_a["excl_bad"], "b": sum_b["excl_bad"],
           "diff_b_minus_a": summary["diff_b_minus_a"]["excl_bad"]}
    if sum_c is not None:
        blk["c"] = sum_c["excl_bad"]
        blk["diff_c_minus_b"] = summary["diff_c_minus_b"]["excl_bad"]
    print(json.dumps(blk, ensure_ascii=False, indent=2))

    # ---------- 三条 judge 确认样本的验证 ----------
    print("\n===== 验证点 =====")
    def row(pid, g):
        return next((r for r in rows if r["id"] == pid and r["group"] == g), None)
    r = row("s3-dc-0025", "b")
    print(f"1) s3-dc-0025(B) ghost={r['r5_ghost_orgs']}  "
          f"含「区安委会及其办公室」: {'区安委会及其办公室' in r['r5_ghost_orgs']}")
    r = row("s3-real-0011", "a")
    print(f"2) s3-real-0011(A) generic_loss={r['r5b_generic_loss']}  r3_legacy={r['r3_org_recall']}")
    r = row("s3-dc-0015", "b")
    print(f"3) s3-dc-0015(B) r3_legacy={r['r3_org_recall']}  r3_answerable={r['r3_answerable_recall']}"
          f"  （旧口径 r3={r['r3_org_recall_v2']}）")
    print(f"4) B 组 r3 三口径：legacy={sum_b['all']['r3_legacy_mean']}  "
          f"answerable={sum_b['all']['r3_answerable_recall_mean']} "
          f"(可答 {sum_b['all']['r3_answerable_items']} 条)  "
          f"unanswerable={sum_b['all']['r3_unanswerable_items']} 条/"
          f"{sum_b['all']['r3_unanswerable_orgs']} 单位")
    print(f"   r9 命中({sum_b['all']['r9_person_ghost_items']}): {sum_b['all']['r9_person_ghost_ids']}")
    print(f"   r10 命中({sum_b['all']['r10_deadline_ghost_items']}): {sum_b['all']['r10_deadline_ghost_ids']}")
    if sum_c is not None:
        print(f"5) C 组（n={sum_c['all']['n']}）r3 三口径：legacy={sum_c['all'].get('r3_legacy_mean')}  "
              f"answerable={sum_c['all'].get('r3_answerable_recall_mean')} "
              f"(可答 {sum_c['all'].get('r3_answerable_items')} 条)  "
              f"unanswerable={sum_c['all'].get('r3_unanswerable_items')} 条")

    # ---------- 与 v2 报告对照 ----------
    old_file = DIR / "agent-score-v3-summary.json"
    if old_file.exists():
        old = json.loads(old_file.read_text("utf-8"))
        print("\n===== 与 v2 汇总对照（all 口径；ghost/generic 因归一预期变化）=====")
        keys = ["r1_decision_rate", "r7_gold_coverage_mean", "r8_num_traceable_mean",
                "items_cover_rate", "empty_outputs", "ghost_items", "generic_loss_items",
                "r3_org_recall_mean"]
        for g in ("a", "b"):
            print(f"-- 组 {g} --")
            for k in keys:
                ov = old[g]["all"].get(k)
                nv = sum_a["all"].get(k) if g == "a" else sum_b["all"].get(k)
                tag = "  <== 归一致变" if k in ("ghost_items", "generic_loss_items",
                                              "r3_org_recall_mean") and ov != nv else ""
                print(f"   {k:<24} v2={ov!r:<10} v4={nv!r}{tag}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
