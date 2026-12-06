# -*- coding: utf-8 -*-
"""E198 A1 A/B judge：复用 E3.1 的 rubric/调用/阶梯（**不改 arm_e3_1.py、不改 rubric v2**）。

三个用途：
  1) v2  × AB 变体产物     -> 与 rev-C 的 judge v2 结果做 A/B（基线复用，不重跑）
  2) v3  × rev-C 产物      -> rubric v3 草案的对照（不重跑模型，只重判）
  3) v3  × rev-C 产物 + style-hint -> 敏感性检查（体例信息直接给 judge）

与 _e197_v5/judge_e197.py 的差别只有：rubric 路径可指定、输出目录独立、默认不覆盖 v2 结果。
API key：只从 `C:\\Users\\ASUS\\Desktop\\我的API.txt` 第 2 行读进**进程环境变量**，
不落盘、不打印；控制台只显示 `sk-97e…2b50` 形式的掩码。

用法：
  python _e198plus/a1_ab/judge_e198.py --runs _e198plus/a1_ab/runs_ab --rubric v2 --tag ab_v2
  python _e198plus/a1_ab/judge_e198.py --runs _e197_v5/live-revC --rubric v3 --tag revc_v3
  python _e198plus/a1_ab/judge_e198.py --runs _e197_v5/live-revC --rubric v3 --style-hint --tag revc_v3_hint
"""
import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent                      # s3-eval
sys.path.insert(0, str(ROOT))

import arm_e3_1 as E  # noqa: E402
import assert_v5 as A  # noqa: E402

KEY_FILE = Path(r"C:\Users\ASUS\Desktop\我的API.txt")
OUT = HERE
RAW = HERE / "raw"
# deepseek-chat 公开价（人民币/百万 token）；仅用于估算，正式报价以账单为准
PRICE = {"input_miss": 2.0, "input_hit": 0.2, "output": 3.0}

RUBRICS = {
    "v2": ROOT / "judge_rubric_v2.md",             # 冻结基线，只读
    "v3": HERE / "judge_rubric_v3_draft.md",       # 草案
}

STYLE_HINT = {
    "确定体": "opening=「会议确定，原则同意…」；分条「一要/二要」换行。",
    "领学体": "opening=首句即要求句（会议要求/会议强调/一要），无「原则同意」结论。",
    "叙事体": "opening=「会议听取了{单位}关于{事项}的汇报。」或「会议传达了{事项}。」；"
             "要求用行内枚举「经研究决定：一是…；二是…」，不分行、不用「一要」。",
    "解读体": "opening=材料自述式陈述句（如「今年以来，我区…」），不写会议结论句；段落式，不编号。",
    "议程体": "opening=「（一）听取了{单位}关于{事项}的汇报」；第二段「会议强调，…」，共 2 段。",
}


def load_key() -> str:
    lines = KEY_FILE.read_text(encoding="utf-8", errors="replace").splitlines()
    if len(lines) < 2:
        raise SystemExit("API 文件不足 2 行")
    raw = lines[1].strip()
    raw = re.sub(r"^(?:DEEPSEEK_API_KEY|api[_-]?key|key)\s*[=:]\s*", "", raw, flags=re.I)
    if not raw:
        raise SystemExit("第 2 行没有可用 key")
    return raw


def mask(key: str) -> str:
    return f"{key[:6]}…{key[-4:]}" if len(key) > 12 else "sk-…"


def e0_of(row: dict) -> dict:
    """把评分器 v5 的确定性信号压成 E0 证据（只给 judge 参考，不做门控）。"""
    keep = ("verdict_strict", "signals_strict", "verdict_loose", "signals_loose",
            "r5_ghost_orgs", "r5b_generic_loss", "r8_num_traceable", "r10_deadline_ghost",
            "r9_person_ghost", "semantic_misbind", "tense_flip_level", "action_unsupported",
            "omission_missing", "out_chars", "gold_chars", "len_ratio", "r3_answerable_recall")
    return {k: row.get(k) for k in keep if k in row}


def build_rec(it: dict, style: str, e0: dict, style_hint: bool) -> dict:
    doc = it["input"]["documents"][0]
    ctx = f"本题体例：{style}。{STYLE_HINT.get(style, '')}" if style_hint else ""
    return {"scenario": "s3", "id": it["id"], "query": it.get("query") or "",
            "context_or_task": ctx, "materials_text": doc.get("text") or "",
            "e0": e0}


def run(ids: list, runs: Path, style_hint: bool, tag: str, blocks, subset: str) -> list:
    key = load_key()
    os.environ["DEEPSEEK_API_KEY"] = key          # 只进进程环境，不落盘
    E.RAW_DIR = str(RAW)
    client = E.get_client()
    items = A.load_items()
    labels = A.load_labels()
    rows = A.score_runs(runs, items)
    by_id = {r["id"]: r for r in rows}
    metas = {pid: json.loads((runs / pid / "meta.json").read_text("utf-8"))
             for pid in ids if (runs / pid / "meta.json").exists()}
    system = E.build_system(blocks, "s3")
    print(f"[judge] key={mask(key)} style_hint={style_hint} items={len(ids)} runs={runs.name} tag={tag}")
    out = []
    t0 = time.time()
    for i, pid in enumerate(ids, 1):
        d = runs / pid
        if not (d / "output.md").exists():
            print(f"  [{i}/{len(ids)}] {pid} 缺 output.md，跳过")
            continue
        out_text = (d / "output.md").read_text("utf-8").strip()
        meta = metas.get(pid, {})
        style = meta.get("style") or "确定体"
        rec = build_rec(items[pid], style, e0_of(by_id.get(pid, {})), style_hint)
        user = E.build_user_prompt(rec, out_text, blocks)
        v = E.judge_once(client, system, user, "s3", pid, f"{tag}_{pid}")
        row = {"id": pid, "origin": items[pid].get("origin"), "style": style,
               "gold_style": labels.get(pid, {}).get("style"),
               "overall": v.get("overall"), "overall_stated": v.get("overall_stated"),
               "scores": v.get("scores"), "fabrication": v.get("fabrication"),
               "confidence": v.get("confidence"), "evidence": v.get("evidence"),
               "e0_verdict": (by_id.get(pid) or {}).get("verdict_strict"),
               "e0_signals": (by_id.get(pid) or {}).get("signals_strict"),
               "e0_verdict_loose": (by_id.get(pid) or {}).get("verdict_loose"),
               "out_chars": len(out_text),
               "latency_ms": v.get("latency_ms"),
               "prompt_tokens": v.get("prompt_tokens"),
               "completion_tokens": v.get("completion_tokens"),
               "cache_hit_tokens": v.get("cache_hit_tokens"),
               "cache_miss_tokens": v.get("cache_miss_tokens"),
               "error": v.get("error"), "style_hint": style_hint, "tag": tag,
               "rubric": blocks.get("_name", "")}
        out.append(row)
        print(f"  [{i}/{len(ids)}] {pid} {style} overall={row['overall']} "
              f"fab={row['fabrication']} e0={row['e0_verdict']} "
              f"{row['latency_ms']}ms tok={row['prompt_tokens']}+{row['completion_tokens']}")
    dt = time.time() - t0
    OUT.mkdir(parents=True, exist_ok=True)
    dest = OUT / f"judge_{tag}.jsonl"
    dest.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in out) + "\n",
                    encoding="utf-8")
    cost = estimate_cost(out)
    print(f"[judge] 写入 {dest}；{len(out)} 条；耗时 {dt:.1f}s；{cost['line']}")
    (OUT / f"judge_{tag}_cost.json").write_text(json.dumps(
        {"n": len(out), "elapsed_s": round(dt, 1), "price_cny_per_mtok": PRICE, **cost,
         "key_mask": mask(key)}, ensure_ascii=False, indent=2), encoding="utf-8")
    return out


def estimate_cost(rows: list) -> dict:
    miss = sum(int(r.get("cache_miss_tokens") or 0) for r in rows)
    hit = sum(int(r.get("cache_hit_tokens") or 0) for r in rows)
    outp = sum(int(r.get("completion_tokens") or 0) for r in rows)
    pt = sum(int(r.get("prompt_tokens") or 0) for r in rows)
    miss_eff = miss if (miss + hit) else pt
    cny = miss_eff / 1e6 * PRICE["input_miss"] + hit / 1e6 * PRICE["input_hit"] \
        + outp / 1e6 * PRICE["output"]
    return {"prompt_tokens": pt, "cache_hit_tokens": hit, "cache_miss_tokens": miss_eff,
            "completion_tokens": outp, "cost_cny": round(cny, 6),
            "cost_cny_per_item": round(cny / max(1, len(rows)), 6),
            "line": (f"tokens in={pt}(hit={hit},miss={miss_eff}) out={outp} "
                     f"≈¥{cny:.4f}（单条 ¥{cny / max(1, len(rows)):.4f}）")}


def main() -> int:
    ap = argparse.ArgumentParser(description="E198 A1 A/B judge")
    ap.add_argument("--runs", required=True)
    ap.add_argument("--rubric", choices=sorted(RUBRICS), default="v2")
    ap.add_argument("--tag", required=True)
    ap.add_argument("--subset", choices=["all", "daiyue"], default="all")
    ap.add_argument("--style-hint", action="store_true")
    ap.add_argument("--ids", default="")
    args = ap.parse_args()

    runs = (ROOT / args.runs) if not Path(args.runs).is_absolute() else Path(args.runs)
    runs = runs.resolve()
    items = A.load_items()
    rpath = RUBRICS[args.rubric]
    blocks, md5 = E.load_rubric(str(rpath))
    blocks["_name"] = args.rubric
    print(f"[judge] rubric={rpath.name} md5={md5}")

    if args.ids:
        ids = args.ids.split(",")
    else:
        ids = sorted(items)
        if args.subset == "daiyue":
            ids = [p for p in ids if items[p].get("origin") == "daiyue"]
    run(ids, runs, args.style_hint, args.tag, blocks, args.subset)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
