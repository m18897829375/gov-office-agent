# -*- coding: utf-8 -*-
"""E197 judge 校准（复用 E3.1 的 rubric/调用/阶梯，不改 arm_e3_1.py 与 rubric 文件）。

做三件事：
  smoke   1 条冒烟：证明链路通、给出 token 与费用（不写 key）
  sample  20% 抽检（71→14 条，按 origin 分层 + 覆盖 5 体例）→ 人工可核对对照表
  all     全量 71；--subset daiyue 时只跑岱岳 20

体例说明开关：
  --style-hint  在 user prompt 里追加「本题体例：…；structure 轴按该体例判，不按岱岳
                『会议确定』体例判」。因为 rubric v2 的 S3 structure 轴写的是岱岳体例
                （「会议确定」起笔+分条），对叙事/解读/议程体会系统性扣分；
                默认关闭以便与历史 E3.1 口径可比，两口径都跑时并列报告。

API key：只从 `C:\\Users\\ASUS\\Desktop\\我的API.txt` 第 2 行读取，写进**进程环境变量**，
不落盘、不打印；控制台只显示 `sk-97e…` + 后 4 位。
"""
import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(DIR))

import arm_e3_1 as E  # noqa: E402
import assert_v5 as A  # noqa: E402

KEY_FILE = Path(r"C:\Users\ASUS\Desktop\我的API.txt")
OUT = DIR / "_e197_v5" / "judge"
RAW = OUT / "raw"
RUNS_V5 = DIR / "_e197_v5" / "runs"
RUNS_REVB = DIR / "_e197_v5" / "_revb_preview"
# deepseek-chat 公开价（人民币/百万 token）；仅用于估算，正式报价以账单为准
PRICE = {"input_miss": 2.0, "input_hit": 0.2, "output": 3.0}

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


def pick_sample(items: dict, n: int = 14) -> list:
    """20% 分层抽检：按 origin 配额 + 至少覆盖 5 体例，确定性取（按 id 排序后等距）。"""
    from collections import OrderedDict
    by = OrderedDict()
    for pid in sorted(items):
        by.setdefault(items[pid].get("origin"), []).append(pid)
    quota = {"daiyue": 4, "decheng": 6, "lixia": 3, "chiping": 1}
    out = []
    for origin, ids in by.items():
        k = quota.get(origin, 1)
        if not ids:
            continue
        step = max(1, len(ids) // k)
        out.extend(ids[::step][:k])
    return out[:n]


def build_rec(it: dict, style: str, e0: dict, style_hint: bool) -> dict:
    doc = it["input"]["documents"][0]
    ctx = f"本题体例：{style}。{STYLE_HINT.get(style, '')}" if style_hint else ""
    return {"scenario": "s3", "id": it["id"], "query": it.get("query") or "",
            "context_or_task": ctx, "materials_text": doc.get("text") or "",
            "e0": e0}


def run(ids: list, runs: Path, style_hint: bool, tag: str, blocks) -> list:
    key = load_key()
    os.environ["DEEPSEEK_API_KEY"] = key          # 只进进程环境，不落盘
    E.RAW_DIR = str(RAW)
    client = E.get_client()
    items = A.load_items()
    rows = A.score_runs(runs, items)
    by_id = {r["id"]: r for r in rows}
    metas = {pid: json.loads((runs / pid / "meta.json").read_text("utf-8"))
             for pid in ids if (runs / pid / "meta.json").exists()}
    system = E.build_system(blocks, "s3")
    print(f"[judge] key={mask(key)} mode={'style_hint' if style_hint else 'rubric_as_is'} "
          f"items={len(ids)} runs={runs.name}")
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
        v = E.judge_once(client, system, user, "s3", pid, tag)
        row = {"id": pid, "origin": items[pid].get("origin"), "style": style,
               "gold_style": items[pid].get("_gold_style"),
               "overall": v.get("overall"), "overall_stated": v.get("overall_stated"),
               "scores": v.get("scores"), "fabrication": v.get("fabrication"),
               "confidence": v.get("confidence"), "evidence": v.get("evidence"),
               "e0_verdict": (by_id.get(pid) or {}).get("verdict_strict"),
               "e0_signals": (by_id.get(pid) or {}).get("signals_strict"),
               "out_chars": len(out_text),
               "latency_ms": v.get("latency_ms"),
               "prompt_tokens": v.get("prompt_tokens"),
               "completion_tokens": v.get("completion_tokens"),
               "cache_hit_tokens": v.get("cache_hit_tokens"),
               "cache_miss_tokens": v.get("cache_miss_tokens"),
               "error": v.get("error"), "style_hint": style_hint, "tag": tag}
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
    # 有些返回不带 cache 字段：把总 prompt 里 cache 字段缺失的部分按 miss 计
    pt = sum(int(r.get("prompt_tokens") or 0) for r in rows)
    miss_eff = miss if (miss + hit) else pt
    cny = miss_eff / 1e6 * PRICE["input_miss"] + hit / 1e6 * PRICE["input_hit"] \
        + outp / 1e6 * PRICE["output"]
    return {"prompt_tokens": pt, "cache_hit_tokens": hit, "cache_miss_tokens": miss_eff,
            "completion_tokens": outp, "cost_cny": round(cny, 6),
            "cost_cny_per_item": round(cny / max(1, len(rows)), 6),
            "line": (f"tokens in={pt}(hit={hit},miss={miss_eff}) out={outp} "
                     f"≈¥{cny:.4f}（单条 ¥{cny / max(1, len(rows)):.4f}）")}


def write_sample_table(rows: list, dest: Path) -> None:
    lines = ["# judge 抽检对照表（20%，人工核对用）", "",
             "| # | id | origin | 体例 | judge overall | judge 轴分 | fabrication | conf "
             "| E0 严格判定 | E0 信号 | 一致? | 字数 | evidence 摘要 |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    agree = 0
    for i, r in enumerate(rows, 1):
        j = r.get("overall")
        e0 = r.get("e0_verdict")
        ok = (j == "合格" and e0 == "pass") or (j == "不合格" and e0 == "fail") or \
             (j == "边界")
        agree += 1 if ok else 0
        ev = r.get("evidence")
        ev = ev[0] if isinstance(ev, list) and ev else (ev or "")
        ev = str(ev).replace("|", "｜")[:80]
        lines.append(f"| {i} | {r['id']} | {r.get('origin')} | {r.get('style')} | {j} "
                     f"| {json.dumps(r.get('scores'), ensure_ascii=False)} "
                     f"| {r.get('fabrication')} | {r.get('confidence')} | {e0} "
                     f"| {r.get('e0_signals')} | {'是' if ok else '否'} | {r.get('out_chars')} "
                     f"| {ev} |")
    lines += ["", f"- 一致 {agree}/{len(rows)}（口径：judge 合格↔E0 pass；judge 不合格↔E0 fail；"
                  "judge 边界记为一致，需人工裁决）", ""]
    dest.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description="E197 judge 校准（E3.1 复用）")
    ap.add_argument("--mode", choices=["smoke", "sample", "all"], default="smoke")
    ap.add_argument("--runs", default=str(RUNS_V5))
    ap.add_argument("--subset", choices=["all", "daiyue"], default="all")
    ap.add_argument("--style-hint", action="store_true")
    ap.add_argument("--ids", default="")
    args = ap.parse_args()

    runs = Path(args.runs).resolve()
    items = A.load_items()
    labels = A.load_labels()
    for pid in items:
        items[pid]["_gold_style"] = labels.get(pid, {}).get("style")
    blocks, rubric_md5 = E.load_rubric(str(DIR / "judge_rubric_v2.md"))
    print(f"[judge] rubric=judge_rubric_v2.md md5={rubric_md5}")

    if args.mode == "smoke":
        ids = args.ids.split(",") if args.ids else ["s3-real-0001"]
        tag = "smoke_stylehint" if args.style_hint else "smoke"
    elif args.mode == "sample":
        ids = pick_sample(items, 14)
        tag = "sample_stylehint" if args.style_hint else "sample"
    else:
        ids = sorted(items)
        if args.subset == "daiyue":
            ids = [p for p in ids if items[p].get("origin") == "daiyue"]
        tag = ("all_daiyue" if args.subset == "daiyue" else "all") + \
              ("_stylehint" if args.style_hint else "")
    rows = run(ids, runs, args.style_hint, tag, blocks)
    if args.mode != "smoke":
        dest = OUT / f"sample_table_{tag}.md"
        write_sample_table(rows, dest)
        print(f"[judge] 对照表 -> {dest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
