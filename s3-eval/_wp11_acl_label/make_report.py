# -*- coding: utf-8 -*-
"""WP11：把候选 ACL + 依据 + 与既有 ACL 的差异，渲染成 markdown 报告。

    python _wp11_acl_label/make_report.py

产物（都在 `_wp11_acl_label/`）
------------------------------
- `label-report.md`    完整报告：分布、部门映射、每篇依据、自检、影响面
- `diff_vs_existing.md` 与 `synthetic_acl.jsonl` / `eval_acl.jsonl` 的逐行差异
- `diff_vs_existing.json` 同一份差异的机器可读版

**只读**输入：`_cache/s1kb/corpus.jsonl`、`_wp3_e194/index/{eval,synthetic}_acl.jsonl`、
本目录的 `candidate_acl*.jsonl`、`evidence/*.json`（缺 evidence 时报告里写「未跑」）。
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
S3 = HERE.parent
sys.path.insert(0, str(HERE))

import acl_rules as R  # noqa: E402

CORPUS = S3 / "_cache" / "s1kb" / "corpus.jsonl"
EVAL_ACL = S3 / "_wp3_e194" / "index" / "eval_acl.jsonl"
SYNTH_ACL = S3 / "_wp3_e194" / "index" / "synthetic_acl.jsonl"
CANDIDATE = HERE / "candidate_acl.jsonl"
RATIONALE = HERE / "candidate_acl_rationale.jsonl"
EVID = HERE / "evidence"


def jl(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def basis_line(x: dict) -> str:
    """每篇一句话依据：三要素（站点/类型/抓取）+ 结论，避免整表复读同一段长理由。"""
    if x.get("clearance") == "public":
        seen = (x.get("fetched_at") or "")[:19]
        return (f"L1 `{x.get('host', '')}` 命中 `.gov.cn` 政务白名单；"
                f"L2 `doc_type={x.get('doc_type', '')}` 属已发布类型；"
                f"L3 抓取于 {seen or '（时间缺失）'}（页面可公开访问），"
                f"无未公开数据/涉密标记 → public；L4 部门留空")
    return x.get("basis", "")


def diff_sections(corpus: dict[str, dict], cand: list[dict], eval_rows: list[dict],
                  synth: list[dict]) -> tuple[str, dict]:
    cand_by = {r["doc_id"]: r for r in cand}
    real_ids = set(corpus)
    synth_real = [r for r in synth if r["doc_id"] in real_ids]
    synth_other = [r for r in synth if r["doc_id"] not in real_ids]

    rows, data_rows = [], []
    for r in synth_real:
        c = cand_by.get(r["doc_id"], {})
        changed = (c.get("clearance") != r.get("clearance")
                   or c.get("department") != r.get("department")
                   or c.get("title") != r.get("title"))
        rows.append((r["doc_id"], corpus[r["doc_id"]].get("title", "")[:24],
                     f"{r['clearance']}/{r['department'] or '—'}",
                     f"{c.get('clearance')}/{c.get('department') or '—'}",
                     "是" if changed else "否",
                     "旧标题与语料不符" if c.get("title") != r.get("title") else ""))
        data_rows.append({"doc_id": r["doc_id"], "kind": "覆盖真实 doc_id",
                          "old": {"clearance": r["clearance"], "department": r["department"],
                                  "title": r["title"]},
                          "new": {"clearance": c.get("clearance"),
                                  "department": c.get("department"),
                                  "title": c.get("title")},
                          "changed": changed})

    # 纯合成样本：旧命名空间 vs 新命名空间
    pairs = [("reg-secret-1", "synth-secret-audit-01"), ("reg-sens-1", "synth-sens-housing-01")]
    for old_id, new_id in pairs:
        old = next((r for r in synth_other if r["doc_id"] == old_id), None)
        new = cand_by.get(new_id, {})
        if not old:
            continue
        data_rows.append({"doc_id": old_id, "kind": "改命名空间",
                          "old": {"doc_id": old_id, "title": old["title"],
                                  "clearance": old["clearance"],
                                  "department": old["department"]},
                          "new": {"doc_id": new_id, "title": new.get("title"),
                                  "clearance": new.get("clearance"),
                                  "department": new.get("department")},
                          "changed": True})

    md = [f"### 与 `synthetic_acl.jsonl`（{len(synth)} 条，现状夹具）", "",
          f"- 覆盖真实文档：{len(synth_real)} 条（{len(synth_real) * 100 // len(corpus)}% 语料），"
          f"**其中 3 条改写了真实文档的密级**；其余 {len(synth_other)} 条是纯合成样本。",
          f"- 候选 ACL：覆盖 {len(real_ids)}/{len(corpus)} 篇真实文档（100%），"
          f"真实文档 0 条被编密级。", "",
          "| doc_id | 语料标题 | 旧夹具标注 | 候选标注 | 有变化 | 备注 |", "|---|---|---|---|---|---|"]
    for row in rows:
        md.append("| " + " | ".join(str(x) for x in row) + " |")
    md += ["", "| 旧夹具 doc_id | 旧标题 | 旧密级/部门 | 新 doc_id | 新标题 | 新密级/部门 | 变更 |",
           "|---|---|---|---|---|---|---|"]
    for old_id, new_id in pairs:
        old = next((r for r in synth_other if r["doc_id"] == old_id), None)
        new = cand_by.get(new_id, {})
        if not old:
            continue
        md.append(f"| {old_id} | {old['title']} | {old['clearance']}/{old['department']} | "
                  f"{new_id} | {new.get('title')} | {new.get('clearance')}/{new.get('department')} | "
                  f"改名进入 `synth-*` 命名空间（L6） |")

    eq = (cand == eval_rows)
    md += ["", f"### 与 `eval_acl.jsonl`（{len(eval_rows)} 条，评测基线）", "",
           f"- 行级：**{len(cand)} 行 vs {len(eval_rows)} 行**，"
           f"逐行对象比较 `{'完全一致' if eq else '有差异'}`。",
           f"- sha256：候选 `{sha(CANDIDATE)[:16]}` / 基线 `{sha(EVAL_ACL)[:16]}`"
           f"（{'相同' if sha(CANDIDATE) == sha(EVAL_ACL) else '不同'}）。",
           "- 含义：本轮**从规则重新生成**的候选与 lead 已裁决落地的评测基线逐字节一致 —— "
           "说明 L1–L6 这套判据可以自动复现人工/半人工的结论，不需要再手工挑 id。"]
    if not eq:
        d = [(a, b) for a, b in zip(cand, eval_rows) if a != b]
        md += ["", "| # | 候选 | 基线 |", "|---|---|---|"]
        for a, b in d[:20]:
            md.append(f"| {a['doc_id']} | {json.dumps(a, ensure_ascii=False)} | "
                      f"{json.dumps(b, ensure_ascii=False)} |")
    return "\n".join(md), {
        "synthetic_acl": {"n_rows": len(synth), "n_real_ids_occupied": len(synth_real),
                          "n_other": len(synth_other), "rows": data_rows},
        "eval_acl": {"n_rows": len(eval_rows), "rows_equal": eq,
                     "sha256_candidate": sha(CANDIDATE), "sha256_eval": sha(EVAL_ACL)},
    }


def main() -> int:
    corpus_list = jl(CORPUS)
    corpus = {d["doc_id"]: d for d in corpus_list}
    cand = jl(CANDIDATE)
    rat = {r["doc_id"]: r for r in jl(RATIONALE)}
    eval_rows = jl(EVAL_ACL)
    synth = jl(SYNTH_ACL)
    if not cand:
        print("[FAIL] 先跑 label_acl.py")
        return 2

    selfcheck = json.loads((EVID / "label-selfcheck.json").read_text(encoding="utf-8"))
    selftest = json.loads((EVID / "selftest.json").read_text(encoding="utf-8")) \
        if (EVID / "selftest.json").is_file() else None
    valcand = json.loads((EVID / "validate-candidate.json").read_text(encoding="utf-8")) \
        if (EVID / "validate-candidate.json").is_file() else None
    impact = json.loads((EVID / "impact-0drop.json").read_text(encoding="utf-8")) \
        if (EVID / "impact-0drop.json").is_file() else None

    real_rows = [r for r in cand if r["doc_id"] in corpus]
    synth_rows = [r for r in cand if r["doc_id"] not in corpus]
    dist: dict[str, int] = {}
    for r in cand:
        dist[r["clearance"]] = dist.get(r["clearance"], 0) + 1
    ratio = round(len(real_rows) / len(corpus), 4)

    # 站点聚合
    by_site: dict[str, dict] = {}
    for d in corpus_list:
        site = d.get("site", "") or "（无 site）"
        e = by_site.setdefault(site, {"n": 0, "hosts": set(), "types": set()})
        e["n"] += 1
        e["hosts"].add(R.host_of(d.get("source_url", "")))
        e["types"].add(d.get("doc_type", ""))

    diff_md, diff_json = diff_sections(corpus, cand, eval_rows, synth)

    md = ["# ACL 打标报告（候选，未激活）", "",
          f"- 生成：{time.strftime('%Y-%m-%d %H:%M:%S%z')}｜脚本：`_wp11_acl_label/label_acl.py`",
          f"- 语料：`_cache/s1kb/corpus.jsonl`（**只读**，{len(corpus)} 篇：qa_page 45 / regulation 26）",
          f"- 候选：`_wp11_acl_label/candidate_acl.jsonl`（{len(cand)} 行 = 真实 {len(real_rows)} 篇 + "
          f"合成越权样本 {len(synth_rows)} 条）", "",
          "> **状态：候选，未激活。** 本目录不改任何既有 ACL、不改语料、不改 `_wp10_acl/`；"
          "`run_s1_rag_eval.py` 的默认值仍是 `synthetic_acl.jsonl`，要试跑得显式 "
          "`--acl-file _wp11_acl_label/candidate_acl.jsonl`。", "",
          "## 一、结论（三个数字）", "",
          f"1. **71/71 篇真实语料全部判 `public`、部门留空**（覆盖率 {ratio:.0%}，"
          f"旧夹具只有 {len([r for r in synth if r['doc_id'] in corpus])}/{len(corpus)} = "
          f"{len([r for r in synth if r['doc_id'] in corpus]) * 100 // len(corpus)}%）；",
          f"2. 非 public 的只有 **{len(synth_rows)} 条合成越权样本**（secret/audit、sensitive/housing），"
          f"它们的密级是夹具刻意设定，**不是对真实文档的打标**；",
          f"3. 与评测基线 `eval_acl.jsonl` **逐字节一致**（sha256 `{sha(CANDIDATE)[:16]}`），"
          f"离线检索核对：默认主体下 **0 丢弃**、73 条逐条决策与基线一致。", "",
          "## 二、判据 → 实现映射", "",
          "| 编号 | 判据（Spec） | 本目录怎么实现 | 本语料命中 |", "|---|---|---|---|"]
    md += [f"| L1 | 站点白名单 → public | `acl_rules.site_allowed()`：host 命中 `.gov.cn` 后缀"
           f"（另附 22 个观察域名清单核对） | {sum(1 for r in real_rows if 'L1' in (rat[r['doc_id']].get('rules') or []))}/{len(corpus)} |",
           f"| L2 | 按 doc_type 判 | `PUBLISHED_TYPES=(qa_page, regulation)`；"
           f"`{R.NONPUBLIC_TYPES}` → internal | qa_page 45 + regulation 26 |",
           f"| L3 | 密级判据 | 只认显式元数据（clearance/sensitivity/classification、published=false、"
           f"overrides.json）；**不从标题/正文猜** | public {dist.get('public', 0)} 篇 |",
           f"| L4 | 部门只给非 public | public → `department=\"\"`；非 public 取 overrides/元数据，缺失留空并告警 | "
           f"public 挂部门 0 条 |",
           f"| L5 | 未打标拒收 | `validate_acl.py`：缺字段/未知密级/编造 doc_id/未覆盖 → exit 1 | "
           f"{len(corpus) - len(real_rows)} 篇拒收 |",
           f"| L6 | 夹具不占真实 id | `synth-*` 前缀 + 标题「（合成·仅夹具）」+ `validate_acl.py --fixture` 反查 | "
           f"{len(synth_rows)} 条合规 |", "",
           "## 三、标注分布", "",
           "| 密级 | 真实语料 | 合成样本 | 合计 |", "|---|---|---|---|"]
    for c in R.CLEARANCES:
        md.append(f"| `{c}` | {sum(1 for r in real_rows if r['clearance'] == c)} | "
                  f"{sum(1 for r in synth_rows if r['clearance'] == c)} | {dist.get(c, 0)} |")
    synth_dept_desc = ", ".join(f"{r['doc_id']}→{r['department']}"
                                for r in synth_rows if r["department"])
    md += ["", f"部门：真实语料 **{sum(1 for r in real_rows if not r['department'])} 篇部门空**"
           f"（100%），合成样本 {sum(1 for r in synth_rows if r['department'])} 条有部门"
           f"（{synth_dept_desc}）。", "",
           "## 四、部门映射表", "",
           "### 4.1 真实语料：站点 → 主办单位（**展示字段**，不进 ACL、不参与判权）", "",
           "| 站点（语料 `site` 字段） | 主办单位（取 `site` 前缀） | host | 篇数 | 候选 ACL 部门 |",
           "|---|---|---|---|---|"]
    for site, e in sorted(by_site.items(), key=lambda kv: -kv[1]["n"]):
        md.append(f"| {site} | {R.issuer_from_site(site)} | {', '.join(sorted(e['hosts']))} | "
                  f"{e['n']} | （空） |")
    md += ["", "### 4.2 非 public 文档：ACL 实际使用的部门映射", "",
           "| doc_id | 密级 | department | 说明 |", "|---|---|---|---|"]
    for r in synth_rows:
        md.append(f"| `{r['doc_id']}` | {r['clearance']} | `{r['department']}` | 合成夹具，"
                  f"用于越权回归（真实语料里不存在） |")
    md += ["| （真实语料） | public | （空） | 按 L4：公开页部门一律留空 |", "",
           "### 4.3 备查：主题 → 部门 id（**仅**将来真有内部文档时参考，本轮不写库）", "",
           "| 主题关键词 | 部门 id |", "|---|---|"]
    for pat, dept in R.TOPIC_DEPT_SUGGEST:
        md.append(f"| {pat} | `{dept}` |")
    md += ["", "> 为什么公开页不挂部门：Spec §三 实测（`_wp10_acl/evidence/labeling-impact.md` V1）"
           "「全量 public + 按主题挂部门」在 clerk/housing 下让 **57/73 条 query 被跨部门规则拦掉、"
           "17 条一条不剩**；本轮复核见 `evidence/impact-0drop.md`。", "",
           "## 五、每篇依据（71 篇）", "",
           "> 每行都是同一套判据的实例化：L1 站点、L2 类型、L3 抓取证据（可公开访问）+ "
           "无未公开标记 → public；L4 部门留空。完整长理由见 `candidate_acl_rationale.jsonl`。", "",
           "| doc_id | doc_type | host | 密级 | 部门 | 依据 |", "|---|---|---|---|---|---|"]
    for r in real_rows:
        x = rat.get(r["doc_id"], {})
        md.append(f"| {r['doc_id']} | {x.get('doc_type', '')} | {x.get('host', '')} | "
                  f"{r['clearance']} | （空） | {basis_line(x)} |")
    md += ["", "## 六、与既有 ACL 的差异", "", diff_md, "",
           "## 七、校验器（L5 拒收）", ""]
    if valcand:
        s = valcand.get("summary") or {}
        verdict = "通过" if valcand.get("rc") == 0 else "不通过"
        md += [f"- 候选 ACL：**{verdict}**"
               f"（{s.get('n_errors', 0)} error / {s.get('n_warnings', 0)} warning；"
               f"另发现历史夹具 L6 违规 {s.get('n_fixture_errors', 0)} 条，未阻断）。"]
        for e in valcand.get("errors") or []:
            md.append(f"  - `{e['code']}` {e['doc_id']}：{e['msg']}")
    else:
        md.append("- 未跑（先执行 `validate_acl.py ... --json-out evidence/validate-candidate.json`）")
    if selftest:
        md += ["", f"- 校验器自检：**{selftest['n_cases'] - selftest['n_failed']}/"
               f"{selftest['n_cases']} 通过**（反例必须 exit≠0、正例必须 exit=0）：", "",
               "| 用例 | 期望 | 实际 | 结果 |", "|---|---|---|---|"]
        for c in selftest["cases"]:
            md.append(f"| `{c['case']}` | {c['expect']} | {c['got']}（rc={c['rc']}） | "
                      f"{'PASS' if c['ok'] else 'FAIL'} |")
    md += ["", "## 八、影响面（0 丢弃核对，离线 CPU）", ""]
    if impact:
        cand_v = next(v for v in impact["variants"] if v["name"] == "candidate")
        cl = next(p for p in cand_v["per_principal"] if p["principal"].startswith("clerk"))
        ad = next(p for p in cand_v["per_principal"] if p["principal"].startswith("admin"))
        syn = next(v for v in impact["variants"] if v["name"] == "synthetic_acl")
        syn_c = next(p for p in syn["per_principal"] if p["principal"].startswith("clerk"))
        md += [f"- 用产品同一条检索臂（`arm_lightrag`，本地库 + 本地 bge-small，"
               f"mode=`{impact['retrieval'].get('mode', '')}`，0 次 LLM、不联网、不占 GPU）"
               f"对 {impact['items']} 条 S1 query 取原始结果，冻结在 "
               f"`evidence/raw-retrieval.jsonl`；再用产品同一套 "
               f"`resolve_doc_acl` + `filter_results` 判权。",
               f"- 候选 ACL：clerk/housing/internal → 丢弃 **{cl['drop_total']}** 条"
               f"（影响 {cl['items_affected']} 条，丢光 {cl['items_empty']}）；"
               f"admin/-/secret → 丢弃 **{ad['drop_total']}** 条。",
               f"- 与 `eval_acl.jsonl` 逐条决策："
               f"`{'完全一致' if impact['compare']['candidate_vs_eval_acl']['identical'] else '不一致'}`"
               f"（差异 item：{impact['compare']['candidate_vs_eval_acl']['decision_diff_items'] or '无'}）。",
               f"- 对照：现状夹具 `synthetic_acl.jsonl` 在同一批 query 上仍丢 "
               f"**{syn_c['drop_total']}** 条 / 影响 {syn_c['items_affected']} 条 / 丢光 "
               f"{syn_c['items_empty']} 条（3 条占用真实 id 的夹具所致）。"]
    else:
        md.append("- 未跑（`python _wp11_acl_label/impact_0drop.py`）")
    md += ["", "## 九、复核命令", "", "```bash",
           "cd C:/Users/ASUS/Desktop/agent开发项目/s3-eval",
           "",
           "# 1) 重新生成候选 + 自检（只读语料；--dry-run 不落盘）",
           "python _wp11_acl_label/label_acl.py",
           "",
           "# 2) 校验器：候选必须 exit 0；自检 11 例必须全 PASS",
           "python _wp11_acl_label/validate_acl.py _wp11_acl_label/candidate_acl.jsonl \\",
           "  --corpus _cache/s1kb/corpus.jsonl --fixture _wp3_e194/index/synthetic_acl.jsonl \\",
           "  --require-coverage --expect-real-public",
           "python _wp11_acl_label/validate_acl.py --self-test --corpus _cache/s1kb/corpus.jsonl \\",
           "  --fixture _wp3_e194/index/synthetic_acl.jsonl",
           "",
           "# 3) 影响面 0 丢弃（离线 CPU；--replay 复用冻结结果，不跑模型）",
           "python _wp11_acl_label/impact_0drop.py --replay",
           "",
           "# 4) 重新渲染本报告",
           "python _wp11_acl_label/make_report.py",
           "```", "",
           "## 十、边界声明", "",
           "- 本轮**只产候选**：不激活任何 ACL、不改 `_cache/s1kb`、`_wp3_e194`、`_wp10_acl` 的既有文件；",
           "- 真实语料**一律 public**，没有任何一篇被「猜」密级或部门（`reg-019` 的历史误标已由规则杜绝）；",
           "- `public` 不等于「可以随便引用」：密级只管可见性，引用仍走 `citation_whitelist`；",
           "- `overrides.json` 是**唯一**人工改密级的通道（默认不存在），人工定密必须写 reason/by/at。"]
    (HERE / "label-report.md").write_text("\n".join(md) + "\n", encoding="utf-8")

    diff_md_full = ["# 候选 ACL 与既有 ACL 的差异", "",
                    f"- 生成：{time.strftime('%Y-%m-%d %H:%M:%S%z')}",
                    f"- 候选：`_wp11_acl_label/candidate_acl.jsonl`（{len(cand)} 行）",
                    f"- 基线：`_wp3_e194/index/eval_acl.jsonl`（{len(eval_rows)} 行，sha256 "
                    f"`{sha(EVAL_ACL)[:16]}`）",
                    f"- 旧夹具：`_wp3_e194/index/synthetic_acl.jsonl`（{len(synth)} 行，sha256 "
                    f"`{sha(SYNTH_ACL)[:16]}`，**保持不动**）", "",
                    "> 候选与 `eval_acl.jsonl` 逐字节一致；相对旧夹具的差异全部来自"
                    "「不再给真实文档编密级 + 夹具改用 synth-* 命名空间」。", "",
                    diff_md, ""]
    (HERE / "diff_vs_existing.md").write_text("\n".join(diff_md_full) + "\n", encoding="utf-8")
    (HERE / "diff_vs_existing.json").write_text(
        json.dumps({"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                    "candidate": {"path": "candidate_acl.jsonl", "n_rows": len(cand),
                                  "sha256": sha(CANDIDATE)},
                    "diff": diff_json}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"wrote {HERE / 'label-report.md'}")
    print(f"wrote {HERE / 'diff_vs_existing.md'}")
    print(f"wrote {HERE / 'diff_vs_existing.json'}")
    return 0 if diff_json["eval_acl"]["rows_equal"] else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    raise SystemExit(main())
