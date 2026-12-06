# -*- coding: utf-8 -*-
"""S5 公文元数据字段抽取 —— 确定性评分器（不用 LLM judge）。

口径（与 EVAL-RULES §7「评分器确定性」一致）：
  字段级「归一后精确匹配」
    标题 / 主送机关：NFKC + 去全部空白 + 破折线归一（—–― → -）+ 去首尾标点；
                      标题额外剥「外层」书名号（仅当整体被一层《》包裹时）；
                      主送机关额外折叠分隔符（, ; / → 、），只抹平分隔符写法差异
    发文字号：NFKC + 去空白 + 括号统一为 [ ] + 去格式字「第」「号」
    成文日期：YYYY年M月D日 / YYYY.M.D / YYYY-M-D → YYYY-MM-DD
    发文机关：复用 score_agent_eval_v3.normalize_org / org_hit（别名归一命中），
              同时单列「严格相等」口径，避免别名放宽把错误藏起来
    （每条另记 match_mode：raw=原样相等 / normalized=归一后相等 / alias=别名命中）

  null 口径（金标无该字段，本集为 8 条条例/规定的主送机关）：
    金标 null 且 agent 也 null  → null_correct（拒填正确）
    金标 null 但 agent 填了值   → null_hallucination（编造填充）
    金标非空但 agent 填 null    → null_missing（漏填）
    null 正确率 = null_correct / 金标为空的字段槽位数

  JSON 解析成功率：runs/s5-v1/<id>/output.json 的 fields 是否可解析
  run_class：取自 meta.json（runner 的 M9 五级分类）

产物（全部写在 runs/s5-v1/ 下，不改任何已有文件）：
  agent-score-s5.jsonl          逐条评分
  agent-score-s5-summary.json   汇总（分字段 / 分难度 / 分 run_class）
  agent-score-s5-summary.md     人读版汇总
"""
import argparse
import json
import re
import statistics
import sys
import unicodedata
from collections import Counter, OrderedDict
from datetime import datetime
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(DIR))

import score_agent_eval_v3 as v3  # noqa: E402  复用机构别名归一（normalize_org / org_hit）

FIELDS = ("标题", "发文字号", "发文机关", "成文日期", "主送机关")
FIELD_DESC = {
    "标题": "公文标题全称，逐字照录",
    "发文字号": "如「国办发〔2026〕29号」，照录含〔〕；不是发布日期/索引号",
    "发文机关": "发文单位全称，如「国务院」「国务院办公厅」",
    "成文日期": "落款成文日期，统一 YYYY-MM-DD",
    "主送机关": "主送单位串；条例/规定类法规无主送机关则填 null",
}
NULL_TOKENS = {
    "", "null", "none", "nil", "n/a", "na", "-", "—", "/", "无", "空", "未提及",
    "未提供", "原文未提及", "原文没有", "原文无", "无法确定", "未找到", "（无）", "(无)",
    "暂无", "不适用", "没有",
}
_DASHES = str.maketrans({"–": "-", "—": "-", "―": "-", "−": "-"})
_BRACKETS = str.maketrans({"（": "(", "）": ")", "【": "[", "】": "]", "〔": "[", "〕": "]"})
_SEP = re.compile(r"[,;、/]")


# ---------------------------------------------------------------- 归一
def is_null(v) -> bool:
    if v is None:
        return True
    return str(v).strip().lower() in NULL_TOKENS


def coerce_value(v):
    """把任意 JSON 值收敛成 str 或 None（null/空串/「无」类占位都算 null）。"""
    if v is None:
        return None
    if isinstance(v, bool):
        return str(v)
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, (list, tuple)):
        s = "、".join(str(x).strip() for x in v if str(x).strip())
        return None if is_null(s) else s
    s = str(v).strip().strip("\"'")
    return None if is_null(s) else s


def norm_text(s) -> str:
    s = unicodedata.normalize("NFKC", str(s or ""))
    s = re.sub(r"\s+", "", s)
    s = s.translate(_DASHES).translate(_BRACKETS)
    return s.strip("：:。；;，,")


def strip_outer_book(s) -> str:
    """剥掉「多包一层」的书名号：仅当整体被《》包裹且内层《》配平时才剥。"""
    s = norm_text(s)
    if s.startswith("《") and s.endswith("》") and len(s) > 2:
        inner = s[1:-1]
        if inner.count("《") == inner.count("》"):
            s = inner
    return s


def norm_docno(s) -> str:
    s = unicodedata.normalize("NFKC", str(s or ""))
    s = re.sub(r"\s+", "", s)
    s = s.translate(_BRACKETS).translate(_DASHES)
    s = s.strip("：:。；;，,")
    return s.replace("第", "").replace("号", "")


def norm_date(s) -> str:
    s = unicodedata.normalize("NFKC", str(s or ""))
    s = re.sub(r"\s+", "", s)
    m = re.search(r"(\d{4})[年./\-](\d{1,2})[月./\-](\d{1,2})", s)
    if m:
        return "%s-%02d-%02d" % (m.group(1), int(m.group(2)), int(m.group(3)))
    m = re.search(r"(?<!\d)(\d{4})(\d{2})(\d{2})(?!\d)", s)
    if m:
        return "%s-%s-%s" % m.groups()
    return s


def norm_recipient(s) -> str:
    """主送机关：在 norm_text 基础上把分隔符统一成「、」（只抹平写法差异）。"""
    s = norm_text(s).replace("(", "（").replace(")", "）")
    return _SEP.sub("、", s)


# ---------------------------------------------------------------- 字段匹配
def field_match(field: str, gold, pred):
    """返回 (ok, mode)。mode ∈ raw / normalized / alias / both_null /
    gold_null_filled / pred_null_missing / mismatch。"""
    g_null, p_null = is_null(gold), is_null(pred)
    if g_null and p_null:
        return True, "both_null"
    if g_null:
        return False, "gold_null_filled"
    if p_null:
        return False, "pred_null_missing"
    g, p = str(gold).strip(), str(pred).strip()

    if field == "发文字号":
        ok = norm_docno(g) == norm_docno(p)
        return ok, (("raw" if g == p else "normalized") if ok else "mismatch")
    if field == "成文日期":
        ok = norm_date(g) == norm_date(p)
        return ok, (("raw" if g == p else "normalized") if ok else "mismatch")
    if field == "发文机关":
        ng, np_ = v3.normalize_org(g), v3.normalize_org(p)
        if ng and ng == np_:
            return True, ("raw" if g == p else "normalized")
        if v3.org_hit(g, {p}):
            return True, "alias"
        return False, "mismatch"
    if field == "标题":
        ok = strip_outer_book(g) == strip_outer_book(p)
    elif field == "主送机关":
        ok = norm_recipient(g) == norm_recipient(p)
    else:
        ok = norm_text(g) == norm_text(p)
    return ok, (("raw" if g == p else "normalized") if ok else "mismatch")


# ---------------------------------------------------------------- 提交参数解析（runner 复用）
def coerce_extraction(obj):
    """把 submit_extraction 的参数对象整理成 ({字段: str|None}, notes, ok)。

    ok=True 表示「这是一个可解析的抽取结果」（至少出现 1 个要求字段）；
    缺的字段补 None。兼容嵌套 {"fields": {...}} / {"extraction": {...}}。
    """
    if not isinstance(obj, dict):
        return {}, "", False
    src, notes = obj, ""
    for key in ("fields", "extraction", "result", "data", "字段", "extraction_result"):
        if isinstance(obj.get(key), dict):
            src = obj[key]
            break
    for key in ("notes", "note", "说明", "备注"):
        if isinstance(obj.get(key), str) and obj[key].strip():
            notes = obj[key].strip()
            break
    fields = {}
    for f in FIELDS:
        if f in src:
            fields[f] = coerce_value(src[f])
    # 键名带空格/引号的容错
    if not fields:
        loose = {re.sub(r"[\s\"'`]", "", str(k)): v for k, v in src.items()}
        for f in FIELDS:
            if f in loose:
                fields[f] = coerce_value(loose[f])
    return fields, notes, bool(fields)


def parse_json_obj(text):
    """从纯文本里捞出第一个可解析的 JSON 对象（含被 ```json 包裹的情况）。"""
    if not text:
        return None
    t = re.sub(r"```(?:json)?", "", str(text)).strip()
    try:
        obj = json.loads(t)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass
    # 大括号配平扫描，从最长候选开始试
    cands, stack, start = [], [], None
    for i, ch in enumerate(t):
        if ch == "{":
            if not stack:
                start = i
            stack.append(ch)
        elif ch == "}" and stack:
            stack.pop()
            if not stack and start is not None:
                cands.append(t[start:i + 1])
    for c in sorted(cands, key=len, reverse=True):
        try:
            obj = json.loads(c)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            continue
    return None


# ---------------------------------------------------------------- 读取产物
def load_pred(run_dir: Path):
    """返回 (fields, json_parse_ok, meta, has_run)。

    has_run=False 表示该条根本没有跑过（无 output.json 且无 meta.json）：
    这类条目**不进精度分母**，单独计入 missing_runs，避免「没跑=全 null」把
    null 正确率抬高、把字段准确率压低。
    """
    run_dir = Path(run_dir)
    fields, parse_ok, meta = {}, False, {}
    mf = run_dir / "meta.json"
    of = run_dir / "output.json"
    has_run = mf.exists() or of.exists()
    if mf.exists():
        try:
            meta = json.loads(mf.read_text("utf-8"))
        except json.JSONDecodeError:
            meta = {}
    if of.exists():
        try:
            data = json.loads(of.read_text("utf-8"))
        except json.JSONDecodeError:
            data = None
        if isinstance(data, dict):
            raw = data.get("fields") if isinstance(data.get("fields"), dict) else {}
            fields = {k: coerce_value(raw.get(k)) for k in FIELDS}
            parse_ok = bool(data.get("json_parse_ok")) or any(
                v is not None for v in fields.values())
    return fields, parse_ok, meta, has_run


# ---------------------------------------------------------------- 逐条评分
def score_one(item: dict, run_root: Path) -> dict:
    gold_obj = json.loads(item["expected"]["gold_answer"])
    gold = {f: coerce_value(gold_obj.get(f)) for f in FIELDS}
    req = [f for f in (item["expected"].get("required_fields") or list(FIELDS)) if f in FIELDS]
    pred, parse_ok, meta, has_run = load_pred(Path(run_root) / item["id"])

    per_field, null_false, null_miss = OrderedDict(), [], []
    for f in FIELDS:
        ok, mode = field_match(f, gold[f], pred.get(f))
        per_field[f] = {
            "gold": gold[f],
            "pred": pred.get(f),
            "match": ok,
            "mode": mode,
            "gold_null": is_null(gold[f]),
            "pred_null": is_null(pred.get(f)),
        }
        if is_null(gold[f]) and not is_null(pred.get(f)):
            null_false.append(f)
        if not is_null(gold[f]) and is_null(pred.get(f)):
            null_miss.append(f)

    req_ok = [per_field[f]["match"] for f in req]
    n_correct = sum(1 for f in FIELDS if per_field[f]["match"])
    return {
        "id": item["id"],
        "difficulty": item.get("difficulty"),
        "has_run": has_run,
        "run_class": meta.get("run_class"),
        "delivery": meta.get("delivery"),
        "steps": meta.get("steps"),
        "elapsed_s": meta.get("elapsed_s"),
        "read_material_ok": meta.get("read_material_ok"),
        "json_parse_ok": parse_ok,
        "fields_gold": gold,
        "fields_pred": pred,
        "field_results": per_field,
        "required_fields": req,
        "n_field_correct": n_correct,
        "field_acc": round(n_correct / len(FIELDS), 4),
        "item_exact": all(req_ok),
        "null_hallucinated_fields": null_false,
        "null_missing_fields": null_miss,
        "provenance_url": (item.get("provenance") or {}).get("url"),
    }


# ---------------------------------------------------------------- 汇总
def _rate(a, b):
    return round(a / b, 4) if b else None


def summarize(rows_all: list) -> dict:
    rows = [r for r in rows_all if r.get("has_run")]
    missing = [r["id"] for r in rows_all if not r.get("has_run")]
    n = len(rows)
    fields_out = OrderedDict()
    for f in FIELDS:
        gold_nn = sum(1 for r in rows if not r["field_results"][f]["gold_null"])
        pred_nn = sum(1 for r in rows if not r["field_results"][f]["pred_null"])
        correct = sum(1 for r in rows if r["field_results"][f]["match"])
        tp = sum(1 for r in rows if r["field_results"][f]["match"]
                 and not r["field_results"][f]["gold_null"])
        gold_null = sum(1 for r in rows if r["field_results"][f]["gold_null"])
        null_ok = sum(1 for r in rows if r["field_results"][f]["mode"] == "both_null")
        strict = sum(1 for r in rows if r["field_results"][f]["mode"] in ("raw", "both_null"))
        modes = Counter(r["field_results"][f]["mode"] for r in rows)
        fields_out[f] = {
            "n": n,
            "gold_nonnull": gold_nn,
            "pred_nonnull": pred_nn,
            "correct": correct,
            "tp": tp,
            "precision": _rate(tp, pred_nn),
            "recall": _rate(tp, gold_nn),
            "f1": (round(2 * tp / (pred_nn + gold_nn), 4) if (pred_nn + gold_nn) else None),
            "accuracy": _rate(correct, n),
            "strict_accuracy": _rate(strict, n),
            "gold_null_slots": gold_null,
            "null_correct": null_ok,
            "null_correct_rate": _rate(null_ok, gold_null),
            "modes": dict(modes),
        }

    slots = n * len(FIELDS)
    slot_correct = sum(r["n_field_correct"] for r in rows)
    exact = sum(1 for r in rows if r["item_exact"])
    parse_ok = sum(1 for r in rows if r["json_parse_ok"])
    null_slots = sum(1 for r in rows for f in FIELDS if r["field_results"][f]["gold_null"])
    null_correct = sum(1 for r in rows for f in FIELDS
                       if r["field_results"][f]["mode"] == "both_null")
    null_halluc = sum(len(r["null_hallucinated_fields"]) for r in rows)
    gold_nn_slots = slots - null_slots
    null_miss = sum(len(r["null_missing_fields"]) for r in rows)

    by_class = Counter(r["run_class"] or "no-meta" for r in rows)
    by_diff = OrderedDict()
    for d in ("easy", "medium", "hard"):
        sub = [r for r in rows if r["difficulty"] == d]
        if not sub:
            continue
        by_diff[d] = {
            "n": len(sub),
            "exact": sum(1 for r in sub if r["item_exact"]),
            "exact_rate": _rate(sum(1 for r in sub if r["item_exact"]), len(sub)),
            "field_acc": round(
                sum(r["n_field_correct"] for r in sub) / (len(sub) * len(FIELDS)), 4),
            "json_parse_ok": sum(1 for r in sub if r["json_parse_ok"]),
        }

    return {
        "n_items_set": len(rows_all),
        "n_scored": n,
        "missing_runs": missing,
        "overall": {
            "field_slots": slots,
            "field_slots_correct": slot_correct,
            "field_accuracy": _rate(slot_correct, slots),
            "item_exact_correct": exact,
            "item_exact_rate": _rate(exact, n),
            "json_parse_ok": parse_ok,
            "json_parse_rate": _rate(parse_ok, n),
            "run_class": dict(by_class),
        },
        "null": {
            "gold_null_slots": null_slots,
            "null_correct": null_correct,
            "null_correct_rate": _rate(null_correct, null_slots),
            "null_hallucinated": null_halluc,
            "null_hallucination_rate": _rate(null_halluc, null_slots),
            "gold_nonnull_slots": gold_nn_slots,
            "null_missing": null_miss,
            "null_missing_rate": _rate(null_miss, gold_nn_slots),
        },
        "by_field": fields_out,
        "by_difficulty": by_diff,
        "exceptions": [
            {"id": r["id"], "run_class": r["run_class"], "json_parse_ok": r["json_parse_ok"],
             "field_acc": r["field_acc"],
             "mismatched": [f for f in FIELDS if not r["field_results"][f]["match"]]}
            for r in rows
            if (r["run_class"] not in (None, "ok")) or not r["json_parse_ok"]
            or not r["item_exact"]
        ],
    }


# ---------------------------------------------------------------- 打印 / 落盘
def print_report(summary: dict, rows: list):
    o, nl = summary["overall"], summary["null"]
    n = summary["n_scored"]
    print("\n===== S5 字段抽取评分（已跑 {0}/{1} 条）=====".format(
        n, summary["n_items_set"]))
    if summary["missing_runs"]:
        print("!! 未跑（不计入分母）{0} 条：{1}".format(
            len(summary["missing_runs"]), "、".join(summary["missing_runs"][:8])))
    print("run_class:", o["run_class"])
    print("JSON 解析成功: {0}/{1}（{2}）".format(
        o["json_parse_ok"], n, o["json_parse_rate"]))
    print("字段准确率: {0}（{1}/{2} 槽位）".format(
        o["field_accuracy"], o["field_slots_correct"], o["field_slots"]))
    print("完全正确: {0}/{1}（{2}）".format(
        o["item_exact_correct"], n, o["item_exact_rate"]))
    print("null 正确率: {0}（{1}/{2}）  null 编造率: {3}  漏填率: {4}".format(
        nl["null_correct_rate"], nl["null_correct"], nl["gold_null_slots"],
        nl["null_hallucination_rate"], nl["null_missing_rate"]))
    print("\n{0:<8}{1:>8}{2:>8}{3:>9}{4:>9}{5:>9}{6:>9}{7:>9}".format(
        "字段", "正确", "准确率", "P", "R", "严格", "null正确", "别名/归一"))
    for f, s in summary["by_field"].items():
        alias = s["modes"].get("alias", 0) + s["modes"].get("normalized", 0)
        print("{0:<8}{1:>8}{2:>9}{3:>9}{4:>9}{5:>9}{6:>9}{7:>9}".format(
            f, s["correct"], s["accuracy"], s["precision"], s["recall"],
            s["strict_accuracy"],
            ("%s/%s" % (s["null_correct"], s["gold_null_slots"])) if s["gold_null_slots"] else "-",
            alias))
    print("\n分难度:", {d: (v["exact_rate"], v["field_acc"]) for d, v in summary["by_difficulty"].items()})
    print("\n未完全正确 / 非 ok 的条目（{0} 条）:".format(len(summary["exceptions"])))
    for e in summary["exceptions"]:
        print("  {0} {1} acc={2} 错在={3}".format(
            e["id"], e["run_class"], e["field_acc"], "、".join(e["mismatched"]) or "-"))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--items-file", default="s5-eval-set-v1.jsonl")
    ap.add_argument("--run-root", default=str(DIR / "runs" / "s5-v1"))
    ap.add_argument("--out-dir", default="", help="产物目录（默认 = run-root）")
    args = ap.parse_args()

    src = Path(args.items_file)
    if not src.is_absolute():
        src = DIR / src
    items = [json.loads(ln) for ln in src.read_text("utf-8").splitlines() if ln.strip()]
    run_root = Path(args.run_root)
    out_dir = Path(args.out_dir) if args.out_dir else run_root
    out_dir.mkdir(parents=True, exist_ok=True)

    rows = [score_one(it, run_root) for it in items]
    summary = summarize(rows)
    summary = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "items_file": str(src),
        "run_root": str(run_root),
        "model": "moe-a3b",
        "endpoint": "http://127.0.0.1:6017/v1/chat/completions",
        "fields": list(FIELDS),
        "field_desc": FIELD_DESC,
        **summary,
    }

    jl = out_dir / "agent-score-s5.jsonl"
    with jl.open("w", encoding="utf-8") as fh:
        for r in rows:
            if r["has_run"]:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    (out_dir / "agent-score-s5-summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    md = ["# S5 字段抽取评分摘要", "",
          "- 生成时间：{0}".format(summary["generated_at"]),
          "- 已评分：{0}/{1} 条　模型：{2}".format(
              summary["n_scored"], summary["n_items_set"], summary["model"]),
          "- 产物：`{0}`".format(str(run_root)),
          "", "## 总体", "",
          "| 指标 | 值 |", "|---|---:|",
          "| 字段准确率（槽位） | {0}（{1}/{2}） |".format(
              summary["overall"]["field_accuracy"],
              summary["overall"]["field_slots_correct"],
              summary["overall"]["field_slots"]),
          "| 完全正确条数 | {0}/{1}（{2}） |".format(
              summary["overall"]["item_exact_correct"], summary["n_scored"],
              summary["overall"]["item_exact_rate"]),
          "| JSON 解析成功率 | {0}/{1}（{2}） |".format(
              summary["overall"]["json_parse_ok"], summary["n_scored"],
              summary["overall"]["json_parse_rate"]),
          "| null 正确率 | {0}（{1}/{2}） |".format(
              summary["null"]["null_correct_rate"], summary["null"]["null_correct"],
              summary["null"]["gold_null_slots"]),
          "| null 编造填充 | {0}（{1}） |".format(
              summary["null"]["null_hallucinated"], summary["null"]["null_hallucination_rate"]),
          "| null 漏填 | {0}（{1}） |".format(
              summary["null"]["null_missing"], summary["null"]["null_missing_rate"]),
          "", "## 分字段", "",
          "| 字段 | 正确 | 准确率 | P | R | 严格相等 | null 正确 | 归一命中 |",
          "|---|---:|---:|---:|---:|---:|---:|---:|"]
    for f, s in summary["by_field"].items():
        norm_hits = s["modes"].get("normalized", 0) + s["modes"].get("alias", 0)
        md.append("| {0} | {1} | {2} | {3} | {4} | {5} | {6} | {7} |".format(
            f, s["correct"], s["accuracy"], s["precision"], s["recall"],
            s["strict_accuracy"],
            ("%s/%s" % (s["null_correct"], s["gold_null_slots"])) if s["gold_null_slots"] else "-",
            norm_hits))
    md += ["", "## 分难度", "", "| 难度 | n | 完全正确率 | 字段准确率 |", "|---|---:|---:|---:|"]
    for d, s in summary["by_difficulty"].items():
        md.append("| {0} | {1} | {2} | {3} |".format(d, s["n"], s["exact_rate"], s["field_acc"]))
    md += ["", "## run_class", "", "```", json.dumps(
        summary["overall"]["run_class"], ensure_ascii=False, indent=2), "```", ""]
    (out_dir / "agent-score-s5-summary.md").write_text("\n".join(md), encoding="utf-8")

    print_report(summary, rows)
    print("\n产物：{0}".format(jl))
    print("      {0}".format(out_dir / "agent-score-s5-summary.json"))
    print("      {0}".format(out_dir / "agent-score-s5-summary.md"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
