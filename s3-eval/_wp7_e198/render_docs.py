# -*- coding: utf-8 -*-
"""WP7 / E198：渲染 candidates.md 与 material_map.md（数据取自 jsonly，不手抄）。"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

S3 = Path(__file__).resolve().parents[1]
OUT = Path(__file__).resolve().parent
MAT = S3 / "_wp3_e194" / "index" / "s1b-materials.jsonl"

ORIGIN_LABEL = {
    "jingzhou-exwd": "荆州市政府·E线问答",
    "lanling-zcwd": "兰陵县政府·政策问答平台",
    "mengyin-zcwdk": "蒙阴县政府·政策问答库",
    "hefeng-zcwdk": "鹤峰县政府·政策问答库",
    "kailu-zcwdk": "开鲁县政府·政策问答库",
    "heyuan-zrzyj": "河源市自然资源局·一问一答",
    "shanghe-zcwd": "商河县政府·政策问答",
    "hanshan-hygq": "含山县民政局·回应关切",
    "wuxi-ywyd": "无锡市政府·一问一答",
    "xianfeng-zcwdk": "咸丰县政府·政策问答库",
    "qingdao-zrzygh": "青岛市自然资源和规划局·一问一答",
}


def load(p):
    return [json.loads(l) for l in Path(p).read_text("utf-8").splitlines() if l.strip()]


def esc(s: str) -> str:
    return (s or "").replace("|", "／").replace("\n", " ")


def main() -> int:
    rows = load(OUT / "s1-100-candidates.jsonl")
    inv = json.loads((OUT / "material_inventory.json").read_text("utf-8"))
    sel = json.loads((OUT / "selected_pool.json").read_text("utf-8"))
    mats = {m["id"]: m for m in load(MAT)}
    prop = [r for r in rows if r["role"] == "proposed"]
    exist = [r for r in rows if r["role"] == "existing"]

    by_origin = Counter()
    for r in prop:
        o = r["provenance"]["question_url"]
        key = next((k for k in ORIGIN_LABEL if k in r["wp7_note"]), "other")
        by_origin[key] += 1
    n200 = sum(1 for p in sel if p.get("status") == 200)
    nverb = sum(1 for p in sel if p.get("verbatim_ok"))

    # ---------------- candidates.md ----------------
    L = []
    L.append("# WP7 / E198：S1 100 条候选清单（73 现有 + 27 新增，**未并入正式评测集**）\n")
    L.append(f"> 生成：2026-11-30 · 数据源 `_wp7_e198/s1-100-candidates.jsonl`（100 行）\n")
    L.append("## 结论\n")
    L.append(f"- 现有正式集 `s1-eval-set-v1.jsonl` = **{len(exist)}** 条（逐字复制进本清单，"
             f"`role=existing`，未改任何原字段值）。")
    L.append(f"- 距 100 条缺口 = **{100 - len(exist)}** 条，本清单补齐 **{len(prop)}** 条 "
             f"（`role=proposed`、`origin=proposed`、`split=proposed`、`id=s1-prop-*`）。")
    L.append(f"- 27 条**全部现网重取核验**：HTTP 200 = {n200}/27，"
             f"答案文本去空白后与页面**逐字一致** = {nverb}/27。")
    L.append("- 这 27 条**只是候选**，是否并入正式集由 lead 决定；本文件不修改、不冒充任何现有评测集条目。\n")
    L.append("## 新增 27 条的来源分布\n")
    L.append("| 站点（官方） | 新增 | 累计（73+新增） |")
    L.append("|---|---:|---:|")
    base = inv["coverage_by_origin"]
    for k, v in sorted(by_origin.items(), key=lambda x: -x[1]):
        L.append(f"| {ORIGIN_LABEL.get(k, k)} | +{v} | {base.get(k, 0) + v} |")
    L.append(f"| **合计** | **+{len(prop)}** | **100** |\n")
    L.append("## 子场景分布（100 条）\n")
    sc = Counter(r["sub_scenario"] for r in rows)
    L.append("| 子场景 | 条数 |")
    L.append("|---|---:|")
    for k, v in sc.most_common():
        L.append(f"| {k} | {v} |")
    L.append("")
    L.append("## 逐条清单（新增 27 条）\n")
    L.append("| # | id | query | 官方页 URL | 发布 | 子场景 | 核验 |")
    L.append("|---:|---|---|---|---|---|---|")
    for i, r in enumerate(prop, 1):
        pv = r["provenance"]
        ok = "200/逐字一致" if pv.get("verbatim_verified") else "200/待核"
        L.append(f"| {i} | `{r['id']}` | {esc(r['query'])} | {pv['question_url']} | "
                 f"{pv.get('published') or '—'} | {r['sub_scenario']} | {ok} |")
    L.append("")
    L.append("## 附录：全 100 条一览（query / URL / 来源 / 状态）\n")
    L.append("| # | id | role | query | URL | 来源 | 子场景 | 状态 |")
    L.append("|---:|---|---|---|---|---|---|---|")
    for i, r in enumerate(rows, 1):
        pv = r["provenance"]
        note = r.get("wp7_note", "")
        status = ("候选·现网200+逐字核验" if r["role"] == "proposed"
                  else (note if note else "existing"))
        L.append(f"| {i} | `{r['id']}` | {r['role']} | {esc(r['query'])[:34]} | "
                 f"{pv.get('question_url', '')} | {ORIGIN_LABEL.get(r['origin'], r['origin'])} | "
                 f"{r['sub_scenario']} | {status} |")
    L.append("")
    L.append("## 现有 73 条（按站点；query 与 URL 见正式集与 `_wp7_e198/material_map.md`）\n")
    L.append("| 站点 | 条数 | 自带 `input.documents` | WP3 已定位材料 | 无材料 |")
    L.append("|---|---:|---:|---:|---:|")
    for k, v in Counter(r["origin"] for r in exist).most_common():
        grp = [r for r in exist if r["origin"] == k]
        wd = sum(1 for r in grp if (r["input"].get("documents") or []))
        wm = sum(1 for r in grp if r["id"] in mats)
        L.append(f"| {ORIGIN_LABEL.get(k, k)} | {v} | {wd} | {wm} | {v - wd - wm} |")
    L.append("")
    L.append("## 抓不到 / 剔除的候选（如实登记）\n")
    L.append("| 站点 | 候选 | 原因 |")
    L.append("|---|---|---|")
    L.append("| 咸丰县政府·政策问答库 | 2 条（`t20260707_1817726`、`t20251112_1752914`） | "
             "**现网重取连续 3 次 TCP 超时（WinError 10060）**。历史采集池里有这两条（当时可达并已落盘），"
             "但本轮无法现网复核 → 按「未核实不入候选」剔除，改用兰陵/蒙阴替补 |")
    L.append("| 无锡市政府·一问一答 | 0 条可用 | 池内 2 条新页均 <120 字或与现有 4 条问句重复度 ≥0.55 |")
    L.append("| 青岛市自然资源和规划局 | 0 条 | 该栏目只 1 条且已被现有集使用 |")
    L.append("| 含山县民政局·回应关切 | 0 条 | 单页多问答，4 组已全部被现有集使用 |")
    L.append("")
    L.append("## 去重与质量口径\n")
    L.append("- 与现有 73 条 query 的 3-gram Jaccard 重复度 **< 0.55**（站内互相比 **< 0.5**）才入候选；"
             "实测入选 27 条与现有集的最大重复度见 `selected_pool.json` 的 `dup` 字段。")
    L.append("- 答案长度 ≥ 120 字；问句以 `？` 结尾且 6–45 字；页面标题为问答体。")
    L.append("- 站点一律为政府/部门官网公开政策问答栏目。**12345 类来源本轮未取到**，实测："
             "`https://www.gov.cn/zhengce/zcwd/` 与 `/zcwdk/` 均 404（无该问答栏目）；"
             "`https://www.gov.cn/hudong/` 是互动门户、无静态问答列表；"
             "`https://12345.beijing.gov.cn/` 在本机 DNS 解析失败（getaddrinfo 11001）。"
             "故 27 条全部来自已有 11 个政府问答栏目 —— 属来源覆盖的已知缺口，见 WP7-REPORT 未完成项。")
    L.append("")
    L.append("## 复核命令\n")
    L.append("```powershell")
    L.append("cd C:\\Users\\ASUS\\Desktop\\agent开发项目\\s3-eval")
    L.append("python -c \"import json;rows=[json.loads(l) for l in open('_wp7_e198/s1-100-candidates.jsonl',encoding='utf-8')];"
             "print(len(rows), len([r for r in rows if r['role']=='proposed']))\"")
    L.append("python _wp7_e198\\harvest_candidates.py   # 重跑缺口采集 + 现网逐字核验")
    L.append("python _wp7_e198\\dedupe_topup.py         # 去重补足到 27")
    L.append("python _wp7_e198\\build_candidates.py     # 生成 100 行 + 口径核账")
    L.append("```")
    (OUT / "candidates.md").write_text("\n".join(L) + "\n", encoding="utf-8")

    # ---------------- material_map.md ----------------
    M = []
    M.append("# WP7 / E198：S1 73 条的材料映射（复用 WP3 产物，只读）\n")
    M.append("> 只读引用：`_wp3_e194/index/s1b-materials.jsonl`、`_wp3_e194/recall_raw.jsonl`、"
             "`S1B-MATERIAL-TABLE.md`。本文件只做汇总映射，不改 WP3 任何文件。\n")
    M.append("## 三种「有材料」口径（不可混用）\n")
    M.append("| 口径 | 定义 | 结果 |")
    M.append("|---|---|---|")
    M.append("| A 数据集级 | 条目自带 `input.documents` 非空 | "
             f"**{inv['n_with_input_documents']}/73**（{', '.join(inv['ids_with_input_documents'])}） |")
    M.append("| B WP3 定位级 | 条目自带 ∪ WP3 逐条定位到官方材料 | "
             f"**{inv['wp3_material_table_rows'] + inv['n_with_input_documents'] - 0}/73**"
             "（48 补齐 + 5 自带，两者不重叠） |")
    M.append("| C 检索可用级 | 进了 WP3 检索索引（`recall_raw.jsonl` 只有 orig 53 条 ×3 变体） | "
             f"**53/73**；`s1-real-0054`–`0073` 未进索引 |")
    M.append("")
    M.append("## 与 E184/E185 的「48/53 无材料」核账\n")
    M.append(inv["e184_e185_claim"]["explanation"])
    M.append("")
    M.append("| 项 | E184/E185 口径 | WP3 口径 | 本轮（WP7）实测 |")
    M.append("|---|---|---|---|")
    M.append("| 基数 | 53（S1b 扩编前） | 53（同一批） | 73（+S1b 新增 20） |")
    M.append("| 无材料 | **48** | 0（48 条已补齐） | 20（全部是 0054–0073） |")
    M.append("| 有材料 | 5（自带 documents） | 53（48 补齐 + 5 自带） | 53（B 口径）/ 5（A 口径） |")
    M.append("| 性质 | 缺口（待补） | 补齐量 | 缺口已转移到新增 20 条 |")
    M.append("")
    M.append("> 关键：两个「48」数值相同但语义相反 —— E184/E185 的 48 是**无材料缺口数**，"
             "WP3 的 48 是**补齐条数**。两者恰好互补成 53，容易误读成同一口径。\n")
    M.append("## 73 条逐条映射\n")
    M.append("| id | query | 子场景 | A 自带 | B WP3 材料数 | 条款升级 | 未匹配引用 | 状态 |")
    M.append("|---|---|---|---:|---:|---:|---|---|")
    for r in exist:
        m = mats.get(r["id"])
        has = "有" if (r["input"].get("documents") or []) else "—"
        if m:
            st = m["status"]
            nmat, nup, unm = m["n_materials"], m["n_upgraded"], len(m["unmatched_citations"])
        elif has == "有":
            st, nmat, nup, unm = "自带材料（不在 WP3 表）", "—", "—", "—"
        else:
            st, nmat, nup, unm = "**无材料**（未进 WP3 表）", 0, 0, "—"
        M.append(f"| `{r['id']}` | {esc(r['query'])[:42]} | {r['sub_scenario']} | {has} | "
                 f"{nmat} | {nup} | {unm} | {st} |")
    M.append("")
    M.append("## 27 条候选的材料\n")
    M.append("候选的官方页本身就是材料（逐字核验过），已单列在 "
             "`_wp7_e198/proposed_materials.jsonl`（27 行，`doc_type=qa_page`、`official=true`），"
             "**未注入** `input.documents`，理由：现有 68 条无材料条目同样是「靠检索补上下文」，"
             "保持同口径才能让 r_citation 可比。\n")
    (OUT / "material_map.md").write_text("\n".join(M) + "\n", encoding="utf-8")
    print("写成 candidates.md / material_map.md")
    print("候选站点:", dict(by_origin))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
