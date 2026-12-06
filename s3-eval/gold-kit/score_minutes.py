"""
S3 会议纪要事实级评分器（gold-kit v1）

用法：
    python score_minutes.py --gold examples/gold.demo.jsonl \
                            --pred examples/pred.demo.jsonl \
                            --aliases aliases.json \
                            --out result.json

只依赖标准库。预测与金标都应是结构化 JSON（S3 合同的输出形态）。
"""

import argparse
import json
import re
import sys
import unicodedata
from pathlib import Path

PUNCT = re.compile(r"[\s，。；：、！？\"'“”‘’（）()《》【】\[\]·—…,.;:!?/\\|]+")
CN_DIGIT = {"一": "1", "二": "2", "三": "3", "四": "4", "五": "5",
            "六": "6", "七": "7", "八": "8", "九": "9", "十": "10",
            "两": "2"}


def norm(text: str) -> str:
    """匹配用规范化：NFKC、去标点空白、中文数字转阿拉伯。"""
    if not text:
        return ""
    s = unicodedata.normalize("NFKC", str(text)).lower()
    s = PUNCT.sub("", s)
    # 六月底 -> 6月底；三十个 -> 30个（仅处理 1-99 的简单情形）
    s = re.sub(r"([一二三四五六七八九十两])(?=[月日号个条项人天年届次])",
               lambda m: CN_DIGIT.get(m.group(1), m.group(1)), s)
    return s


def bigrams(s: str) -> set:
    if len(s) < 2:
        return {s} if s else set()
    return {s[i:i + 2] for i in range(len(s) - 1)}


def jaccard(a: str, b: str) -> float:
    ba, bb = bigrams(a), bigrams(b)
    if not ba or not bb:
        return 0.0
    return len(ba & bb) / len(ba | bb)


def alias_set(name: str, aliases: dict) -> set:
    n = norm(name)
    out = {n}
    for canon, variants in aliases.items():
        group = {norm(canon)} | {norm(v) for v in variants}
        if n in group:
            out |= group
    return out


def owner_overlap(pred_owners, gold_owners, aliases):
    if not gold_owners:
        return 0.0
    g = set()
    for o in gold_owners:
        g |= alias_set(o, aliases)
    p = set()
    for o in pred_owners:
        p |= alias_set(o, aliases)
    if not p:
        return 0.0
    return len(p & g) / len(g)


def deadline_ok(pred_dl, gold_dl):
    """None 对 None 算对；日期误差 ≤3 天算对。"""
    if pred_dl is None and gold_dl is None:
        return True
    if pred_dl is None or gold_dl is None:
        return False
    try:
        from datetime import date
        pd = date.fromisoformat(str(pred_dl)[:10])
        gd = date.fromisoformat(str(gold_dl)[:10])
        return abs((pd - gd).days) <= 3
    except ValueError:
        return norm(pred_dl) == norm(gold_dl)


def find_all_names(transcript, candidates):
    return {c for c in candidates if c and c in transcript}


def score_one(gold, pred, aliases):
    meeting = gold["meeting"]
    transcript = meeting["transcript"]
    t_norm = norm(transcript)
    g = gold["gold"]

    pred_decisions = pred.get("decisions") or []
    pred_actions = pred.get("action_items") or []

    # ---- decisions: greedy best match ----
    used = set()
    tp = 0
    type_mismatch = 0
    for pd in pred_decisions:
        best, best_sim = None, 0.0
        for i, gd in enumerate(g["decisions"]):
            if i in used:
                continue
            sim = jaccard(norm(pd.get("topic", "")), norm(gd["topic"]))
            if sim > best_sim:
                best, best_sim = i, sim
        if best is not None and best_sim >= 0.45:
            used.add(best)
            if pd.get("decision_type") == g["decisions"][best]["decision_type"]:
                tp += 1
            else:
                type_mismatch += 1
    fp = len(pred_decisions) - tp
    fn = len(g["decisions"]) - len(used)

    # ---- action items ----
    # 只按 task 匹配；owner/deadline 在"任务已对上"的样本内单独算准确率。
    # 若把 owner 也作为匹配条件，错责任人的待办会被判成"没这个待办"，
    # 责任人准确率就只在已经对的样本上统计，会系统性高估。
    used_a = set()
    tp_a = 0
    owner_hit = 0
    owner_total = 0
    deadline_hit = 0
    deadline_total = 0
    for pa in pred_actions:
        best, best_sim = None, 0.0
        for i, ga in enumerate(g["action_items"]):
            if i in used_a:
                continue
            sim = jaccard(norm(pa.get("task", "")), norm(ga["task"]))
            if sim >= 0.45 and sim > best_sim:
                best, best_sim = i, sim
        if best is not None:
            used_a.add(best)
            tp_a += 1
            ga = g["action_items"][best]
            if ga["owner"]:
                owner_total += 1
                if owner_overlap(pa.get("owner") or [], ga["owner"], aliases) >= 0.999:
                    owner_hit += 1
            if ga.get("deadline") is not None or pa.get("deadline") is not None:
                deadline_total += 1
                if deadline_ok(pa.get("deadline"), ga.get("deadline")):
                    deadline_hit += 1
    fp_a = len(pred_actions) - tp_a
    fn_a = len(g["action_items"]) - len(used_a)

    # ---- unsupported: 未匹配 且 证据不在转写里（或没写证据） ----
    unsupported = []
    for pd in pred_decisions:
        matched = any(
            jaccard(norm(pd.get("topic", "")), norm(gd["topic"])) >= 0.45
            for gd in g["decisions"]
        )
        ev = pd.get("evidence") or []
        quote = norm(ev[0].get("quote", "")) if ev else ""
        if not matched and (not quote or quote not in t_norm):
            unsupported.append(pd.get("id") or pd.get("topic"))
    for pa in pred_actions:
        matched = any(
            jaccard(norm(pa.get("task", "")), norm(ga["task"])) >= 0.45
            for ga in g["action_items"]
        )
        ev = pa.get("evidence") or []
        quote = norm(ev[0].get("quote", "")) if ev else ""
        if not matched and (not quote or quote not in t_norm):
            unsupported.append(pa.get("id") or pa.get("task"))

    # ---- attendance ----
    roster = {a["name"] for a in meeting["attendees"]}
    mentioned = pred.get("mentioned_names") or []
    att_bad = [n for n in mentioned if n not in roster and n not in transcript]

    def prf(t, p, n):
        prec = t / (t + p) if (t + p) else 0.0
        rec = t / (t + n) if (t + n) else 0.0
        f1 = 2 * prec * rec / (prec + rec) if (prec + rec) else 0.0
        return {"p": round(prec, 4), "r": round(rec, 4), "f1": round(f1, 4)}

    return {
        "id": gold["id"],
        "decisions": prf(tp, fp, fn),
        "decision_type_mismatch": type_mismatch,
        "action_items": prf(tp_a, fp_a, fn_a),
        "owner_acc": round(owner_hit / owner_total, 4) if owner_total else None,
        "deadline_acc": round(deadline_hit / deadline_total, 4) if deadline_total else None,
        "unsupported": unsupported,
        "attendance_violations": att_bad,
    }


def aggregate(rows, golds):
    def avg(key, sub):
        vals = [r[key][sub] for r in rows if r.get(key)]
        return round(sum(vals) / len(vals), 4) if vals else None

    decisions = {k: avg("decisions", k) for k in ("p", "r", "f1")}
    actions = {k: avg("action_items", k) for k in ("p", "r", "f1")}
    owner = [r["owner_acc"] for r in rows if r["owner_acc"] is not None]
    dl = [r["deadline_acc"] for r in rows if r["deadline_acc"] is not None]
    unsupported = sum(len(r["unsupported"]) for r in rows)
    att_bad = sum(len(r["attendance_violations"]) for r in rows)
    return {
        "n": len(rows),
        "decisions": decisions,
        "action_items": actions,
        "owner_acc": round(sum(owner) / len(owner), 4) if owner else None,
        "deadline_acc": round(sum(dl) / len(dl), 4) if dl else None,
        "unsupported_total": unsupported,
        "attendance_violations_total": att_bad,
        "gate": "pass" if unsupported == 0 and att_bad == 0 else "fail",
    }


def load_jsonl(path):
    out = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                obj = json.loads(line)
                out[obj["id"]] = obj
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--gold", required=True)
    ap.add_argument("--pred", required=True)
    ap.add_argument("--aliases", default="")
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    aliases = {}
    if args.aliases and Path(args.aliases).exists():
        aliases = json.loads(Path(args.aliases).read_text(encoding="utf-8"))

    golds = load_jsonl(args.gold)
    preds = load_jsonl(args.pred)
    missing = sorted(set(golds) - set(preds))
    if missing:
        print(f"[warn] 缺少预测：{missing}", file=sys.stderr)

    rows = [score_one(golds[i], preds[i], aliases) for i in golds if i in preds]
    result = aggregate(rows, golds)
    result["missing_predictions"] = missing
    result["per_sample"] = rows

    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        print(f"written: {args.out}")
    else:
        print(text)


if __name__ == "__main__":
    main()
