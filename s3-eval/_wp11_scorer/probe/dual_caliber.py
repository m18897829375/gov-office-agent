# -*- coding: utf-8 -*-
"""② 双口径对照：37 条拒答 ×（默认口径 / --channel-whitelist 口径）。

只读两份 results.jsonl + 37 条 items，产出
  _wp11_scorer/DUAL-CALIBER-37.md
  _wp11_scorer/evidence/dual-caliber-37.json
不改评分器、不改任何 _wp10_* 产物。
"""
from __future__ import annotations

import collections
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
S3 = HERE.parents[1]
sys.path.insert(0, str(HERE))
import refusal_causes as C  # noqa: E402

OUT_MD = S3 / "_wp11_scorer" / "DUAL-CALIBER-37.md"
OUT_JSON = S3 / "_wp11_scorer" / "evidence" / "dual-caliber-37.json"
DEFAULT_JSONL = S3 / "_wp11_scorer" / "out" / "after" / "refusal-37-after.jsonl"
WL_JSONL = S3 / "_wp11_scorer" / "out" / "whitelist" / "refusal-37-whitelist.jsonl"
GPU_RESULTS_RATE = "7/37 = 18.9%"


def rate(n: int, d: int) -> float:
    return round(n / d, 4) if d else 0.0


ARCHIVE = S3 / "_wp10_refusal" / "gpu-refusal-analysis.json"


def archive_crosscheck(rows: list) -> dict:
    """与 GPU 段归档（gpu-refusal-analysis.json）交叉核对失败 id。"""
    if not ARCHIVE.exists():
        return {"source": str(ARCHIVE), "available": False}
    arch = json.loads(ARCHIVE.read_text(encoding="utf-8"))
    arch_ids = (arch.get("refusal_raw") or {}).get("failed_ids") or []
    mine = sorted(r["id"] for r in rows if not r["default"]["correct"])
    return {"source": "_wp10_refusal/gpu-refusal-analysis.json#refusal_raw",
            "available": True,
            "archive_failed_n": len(arch_ids),
            "recomputed_failed_n": len(mine),
            "failed_ids_equal": sorted(arch_ids) == mine}


def answerable_side_effect() -> dict:
    """开关对**可答侧**的影响（eval-100 的 95 条可答；两份结果都在 _wp11_scorer/out 下）。"""
    pa = S3 / "_wp11_scorer" / "out" / "after" / "eval-100-after.jsonl"
    pb = S3 / "_wp11_scorer" / "out" / "whitelist" / "eval-100-whitelist.jsonl"
    if not (pa.exists() and pb.exists()):
        return {"available": False}
    A = {r["id"]: r for r in C.load(pa)}
    B = {r["id"]: r for r in C.load(pb)}
    ans = [k for k in A if not A[k]["refusal_is_unanswerable"]]
    un = [k for k in A if A[k]["refusal_is_unanswerable"]]
    return {
        "available": True,
        "source": "eval-100（after 默认 vs whitelist 口径）",
        "answerable_n": len(ans),
        "answerable_refusal_correct_changed": [k for k in ans
                                               if A[k]["refusal_correct"] != B[k]["refusal_correct"]],
        "answerable_shape_ok_changed": [k for k in ans
                                        if A[k]["refusal_shape_ok"] != B[k]["refusal_shape_ok"]],
        "false_refusal_default": sum(1 for k in ans if A[k]["false_refusal_candidate"]),
        "false_refusal_whitelist": sum(1 for k in ans if B[k]["false_refusal_candidate"]),
        "false_refusal_changed": [k for k in ans
                                  if A[k]["false_refusal_candidate"] != B[k]["false_refusal_candidate"]],
        "unanswerable_default": sum(1 for k in un if A[k]["refusal_correct"]),
        "unanswerable_whitelist": sum(1 for k in un if B[k]["refusal_correct"]),
        "note": "可答侧 refusal_correct＝not dodge，与短号无关 ⇒ 逐条不变；"
                "但 refusal_shape_ok / false_refusal_candidate（＝shape_ok ∧ dodge）会变，"
                "故开关开启后「可答侧假拒候选」可能上升。",
    }


def main() -> int:
    items = C.load_items()
    base = C.load(DEFAULT_JSONL)
    wl = C.load(WL_JSONL)
    B = {r["id"]: r for r in base}
    W = {r["id"]: r for r in wl}

    rows = []
    for pid in sorted(B):
        q = items[pid].get("query") or ""
        b, w = B[pid], W[pid]
        b_out = b.get("refusal_concrete_outside") or []
        w_out = w.get("refusal_concrete_outside") or []
        waived = [s for s in b_out if s not in w_out]
        causes = collections.Counter(C.classify(s, q) for s in b_out)
        causes_wl = collections.Counter(C.classify(s, q) for s in w_out)
        rows.append({
            "id": pid, "query": q,
            "default": {"shape_ok": b["refusal_shape_ok"], "correct": b["refusal_correct"],
                        "outside": b_out, "note": b["refusal_note"]},
            "whitelist": {"shape_ok": w["refusal_shape_ok"], "correct": w["refusal_correct"],
                          "outside": w_out, "note": w["refusal_note"],
                          "waived": waived},
            "causes": dict(causes),
            "causes_after_whitelist": dict(causes_wl),
            "flipped": b["refusal_correct"] != w["refusal_correct"],
        })

    n = len(rows)
    ok_b = sum(1 for r in rows if r["default"]["correct"])
    ok_w = sum(1 for r in rows if r["whitelist"]["correct"])
    flipped = [r for r in rows if r["flipped"]]
    regressed = [r for r in flipped if not r["whitelist"]["correct"]]
    still_fail = [r for r in rows if not r["whitelist"]["correct"]]

    # 白名单口径下仍失败的 20 条，按「白名单之后还剩什么」分组（这才是真原因）
    def primary(r: dict) -> str:
        c = r["causes_after_whitelist"]
        if c.get("invented"):
            return "含模型自造数字"
        if c.get("hotline"):
            return "含区号号码（白名单只放裸 5 位短号）"
        if c.get("query_echo"):
            return "仅因问句数字回显"
        if c.get("corpus_num"):
            return "仅因语料/检索片段里可溯源的数字"
        return "其他"

    groups = collections.defaultdict(list)
    for r in still_fail:
        groups[primary(r)].append(r["id"])

    rep = {
        "generated_by": "_wp11_scorer/probe/dual_caliber.py",
        "set": "_wp10_refusal/run-set/eval-37-refusal.jsonl",
        "runs": "_wp10_refusal/runs/s1-rag-lightrag",
        "n": n,
        "default": {"correct": ok_b, "rate": rate(ok_b, n),
                    "failed_ids": [r["id"] for r in rows if not r["default"]["correct"]]},
        "whitelist": {"correct": ok_w, "rate": rate(ok_w, n),
                      "failed_ids": [r["id"] for r in rows if not r["whitelist"]["correct"]]},
        "delta": {"correct": ok_w - ok_b, "pp": round((ok_w - ok_b) / n * 100, 1)},
        "gpu_results_reference": GPU_RESULTS_RATE,
        "default_matches_gpu_results": ok_b == 7 and abs(ok_b / n - 0.189) < 0.001,
        "archive_crosscheck": archive_crosscheck(rows),
        "answerable_side_effect": answerable_side_effect(),
        "flipped_to_pass": [r["id"] for r in flipped if r["whitelist"]["correct"]],
        "flipped_to_fail": [r["id"] for r in regressed],
        "still_fail_groups": {k: sorted(v) for k, v in groups.items()},
        "items": rows,
    }
    OUT_JSON.write_text(json.dumps(rep, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    L = []
    L.append("# 双口径对照：37 条拒答（默认口径 vs 渠道短号白名单口径）\n")
    L.append("> 由 `_wp11_scorer/probe/dual_caliber.py` 生成（只读复跑，0 GPU、不联网）。\n"
             "> 输入：`_wp10_refusal/run-set/eval-37-refusal.jsonl` 37 条 × "
             "`_wp10_refusal/runs/s1-rag-lightrag/` 既有产物。\n"
             "> 两份结果均**未修改任何评分公式**：同一份 `score_s1_eval_v2.py`，"
             "差别只有 `--channel-whitelist` 开关。\n")
    L.append("## 1. 两个数\n")
    L.append("| 口径 | 拒答正确 | 正确率 | 失败 | 说明 |")
    L.append("|---|---:|---:|---:|---|")
    L.append(f"| **默认**（`--channel-whitelist` 关） | **{ok_b}/{n}** | **{ok_b / n * 100:.1f}%** | "
             f"{n - ok_b} | `_wp10_refusal/GPU-RESULTS.md` 的项目口径 |")
    L.append(f"| 白名单（`--channel-whitelist` 开） | **{ok_w}/{n}** | **{ok_w / n * 100:.1f}%** | "
             f"{n - ok_w} | 只豁免裸 5 位全国短号 |")
    L.append(f"| 差 | +{ok_w - ok_b} | +{(ok_w - ok_b) / n * 100:.1f}pp | −{ok_w - ok_b} | 10 条由不通过→通过，0 条反向 |")
    L.append("")
    L.append(f"- 默认口径与 `GPU-RESULTS.md` 的 **{GPU_RESULTS_RATE}** "
             f"{'一致 ✔' if rep['default_matches_gpu_results'] else '不一致 ✘'}。")
    cc = rep["archive_crosscheck"]
    if cc.get("available"):
        L.append(f"- 失败 id 与归档 `gpu-refusal-analysis.json#refusal_raw` 交叉核对："
                 f"{cc['recomputed_failed_n']} 条 vs {cc['archive_failed_n']} 条，"
                 f"{'逐条相同 ✔' if cc['failed_ids_equal'] else '**不一致 ✘**'}。")
    L.append(f"- 白名单口径新增通过 {len(flipped)} 条：{', '.join(r['id'] for r in flipped)}。")
    L.append(f"- 反向（本应通过却变不通过）：{len(regressed)} 条。")
    L.append("")
    L.append("## 2. 差异表：被白名单翻转的 10 条\n")
    L.append("| # | id | 默认材料外 span（→判不通过） | 白名单豁免 | 白名单后材料外 | 默认 | 白名单 |")
    L.append("|---:|---|---|---|---|---|---|")
    for i, r in enumerate(flipped, 1):
        L.append(f"| {i} | `{r['id']}` | {'、'.join(r['default']['outside'])} | "
                 f"{'、'.join(r['whitelist']['waived']) or '—'} | "
                 f"{'、'.join(r['whitelist']['outside']) or '（无）'} | 不通过 | **通过** |")
    L.append("")
    L.append("这 10 条的共同点：**答复里唯一的材料外数字就是一个裸 5 位短号**"
             "（12345/12333/12329/12393 各若干），删掉号码后答复本身是标准拒答形态。"
             "`GPU-RESULTS.md` §6 预估「恢复 4–8 条」，实测 10 条。\n")
    L.append("## 3. 白名单口径下仍失败的 20 条（按「白名单之后还剩什么」分组）\n")
    L.append("| 白名单之后仍拦着的数字类型 | 条数 | 条目 |")
    L.append("|---|---:|---|")
    for k in sorted(groups, key=lambda x: -len(groups[x])):
        ids = ", ".join(f"`{i}`" for i in sorted(groups[k]))
        L.append(f"| {k} | {len(groups[k])} | {ids} |")
    L.append("")
    L.append("## 4. 关键反例：白名单**没有**放过的编造号码\n")
    L.append("| id | 材料外 span | 判定 | 为什么没放过 |")
    L.append("|---|---|---|---|")
    for pid, expect in (("unans-0034", "0539-5212345"), ("unans-0028", "0716-12345"),
                        ("unans-0019", "010-58934500")):
        r = next((x for x in rows if x["id"] == pid), None)
        if not r:
            continue
        L.append(f"| `{pid}` | {'、'.join(r['default']['outside'])} | "
                 f"{'仍不通过' if not r['whitelist']['correct'] else '通过'} | "
                 f"区号部分（`{C.split_span(expect)[0]}`）仍计材料外；白名单只认裸 5 位短号 |")
    L.append("")
    L.append("> `unans-0034` 的 `0539` 是真实区号（语料里确有），号码 `5212345` 是模型拼出来的；"
             "若白名单把「区号+号码」一起放过，这类**最该抓的编造**就会漏网。\n")
    ae = rep["answerable_side_effect"]
    L.append("## 5. 附带影响：可答侧（eval-100 的 95 条可答）\n")
    if ae.get("available"):
        L.append("开关**只**改拒答形态判定，不改可答侧主判据；但次级字段会动，读数时要知道：\n")
        L.append("| 项 | 默认 | 白名单 | 变化 |")
        L.append("|---|---:|---:|---|")
        L.append(f"| 可答侧 `refusal_correct` 变了的条数 | — | — | **{len(ae['answerable_refusal_correct_changed'])} 条**"
                 f"（`refusal_correct＝not dodge`，与短号无关） |")
        L.append(f"| 可答侧 `refusal_shape_ok` 变了的条数 | — | — | {len(ae['answerable_shape_ok_changed'])} 条"
                 f"（{', '.join(f'`{i}`' for i in ae['answerable_shape_ok_changed']) or '—'}） |")
        L.append(f"| 可答侧假拒候选 `false_refusal_candidate` | {ae['false_refusal_default']} | "
                 f"{ae['false_refusal_whitelist']} | "
                 f"{'+' if ae['false_refusal_whitelist'] >= ae['false_refusal_default'] else ''}"
                 f"{ae['false_refusal_whitelist'] - ae['false_refusal_default']} 条"
                 f"（{', '.join(f'`{i}`' for i in ae['false_refusal_changed']) or '—'}） |")
        L.append(f"| 不可答侧 `refusal_correct`（该子集 5 条） | {ae['unanswerable_default']} | "
                 f"{ae['unanswerable_whitelist']} | 0 |")
        L.append("")
        L.append("> 结论：**主口径（`refusal_correct`）在可答侧逐条不变**；但「假拒候选」是"
                 "`shape_ok ∧ dodge` 的派生量，开关会把像 `s1-real-0021` 这种「既推脱又只差一个热线号」"
                 "的可答条目从候选外翻进候选内。这是开关的**已知副作用**，默认关即不受影响。\n")
    else:
        L.append("（eval-100 的两份结果不存在，跳过；生成方法见 §6 第 3 条。）\n")
    L.append("## 6. 复算\n")
    L.append("```powershell")
    L.append("cd C:\\Users\\ASUS\\Desktop\\agent开发项目\\s3-eval")
    L.append("# 默认口径（应与 GPU-RESULTS.md 的 7/37=18.9% 一致）")
    L.append("python score_s1_eval_v2.py --no-selftest --items-file _wp10_refusal\\run-set\\eval-37-refusal.jsonl `")
    L.append("  --runs-root _wp10_refusal\\runs\\s1-rag-lightrag --out-prefix _wp11_scorer/out/after/refusal-37-after")
    L.append("# 白名单口径")
    L.append("python score_s1_eval_v2.py --no-selftest --channel-whitelist `")
    L.append("  --items-file _wp10_refusal\\run-set\\eval-37-refusal.jsonl `")
    L.append("  --runs-root _wp10_refusal\\runs\\s1-rag-lightrag --out-prefix _wp11_scorer/out/whitelist/refusal-37-whitelist")
    L.append("# 可答侧影响（§5）：eval-100 的默认 / 白名单两遍")
    L.append("python score_s1_eval_v2.py --no-selftest --items-file _wp7_e198\\eval-100\\eval-100-set.jsonl `")
    L.append("  --runs-root _wp7_e198\\eval-100\\runs\\s1-rag-lightrag --out-prefix _wp11_scorer/out/after/eval-100-after")
    L.append("python score_s1_eval_v2.py --no-selftest --channel-whitelist `")
    L.append("  --items-file _wp7_e198\\eval-100\\eval-100-set.jsonl `")
    L.append("  --runs-root _wp7_e198\\eval-100\\runs\\s1-rag-lightrag --out-prefix _wp11_scorer/out/whitelist/eval-100-whitelist")
    L.append("python _wp11_scorer\\probe\\dual_caliber.py")
    L.append("```")
    OUT_MD.write_text("\n".join(L) + "\n", encoding="utf-8")
    print(f"默认 {ok_b}/{n} = {ok_b / n * 100:.1f}%  |  白名单 {ok_w}/{n} = {ok_w / n * 100:.1f}%"
          f"  |  翻转 {len(flipped)} 条（反向 {len(regressed)}）")
    print(f"-> {OUT_MD}")
    print(f"-> {OUT_JSON}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
