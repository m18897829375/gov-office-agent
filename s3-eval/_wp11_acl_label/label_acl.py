# -*- coding: utf-8 -*-
"""WP11：按 L1–L6 判据，从**只读**语料生成候选 ACL（不激活、不覆盖任何既有 ACL）。

    python _wp11_acl_label/label_acl.py                # 生成候选 + 自检
    python _wp11_acl_label/label_acl.py --dry-run      # 只打印，不落盘
    python _wp11_acl_label/label_acl.py --corpus <path> --out <dir>

输入（只读）
-----------
`_cache/s1kb/corpus.jsonl`：`doc_id / title / source_url / site / doc_type / fetched_at / text`
可选 `_wp11_acl_label/overrides.json`：人工 L3/L4 决定（**唯一**能把真实文档标成
internal/sensitive/secret 的通道；默认不存在，即 0 条）。

输出（全部落在 `_wp11_acl_label/`）
----------------------------------
- `candidate_acl.jsonl`            73 行，字段与 `_wp3_e194/index/eval_acl.jsonl` 对齐
- `candidate_acl_rationale.jsonl`  每篇的规则命中链 + 依据（审计用）
- `evidence/label-selfcheck.json`  自检结果

判据实现（`_wp10_acl/ACL-LABELING-SPEC.md`）
-------------------------------------------
L1 站点：host 命中 `.gov.cn` 后缀白名单 → 可判 public（依据里带 host）
L2 类型：`doc_type ∈ {qa_page, regulation}` → 可判 public；
        `{draft, notice_internal, attachment_internal}` → 至少 internal
L3 密级：**只认显式元数据**（corpus 的 clearance/sensitivity/classification 字段、
        `published: false`、或 overrides.json）。**绝不从标题/正文关键词猜密级**
        ——历史事故：`reg-019`（已公开的荆州市职工医保办法）被夹具猜成
        `internal/health`，导致 7 条 query 的检索结果被误丢、2 条丢光。
L4 部门：`clearance == public` → `department=""`；非 public → 取 overrides/corpus 的
        `department`，缺失则留空并标 `needs_department=true`（不猜部门）
L5 缺省：判不出密级 → **不出行（拒收）**，记入 `rejected`，退出码 2 提示人工介入；
        绝不落一个「留空 = 默认 internal」的行
L6 夹具：合成越权样本 `doc_id` 必须 `synth-` 前缀、不得等于任何真实 doc_id、
        标题必须带「（合成·仅夹具）」；自检不过即拒绝写文件
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
S3 = HERE.parent
sys.path.insert(0, str(HERE))

import acl_rules as R  # noqa: E402

DEFAULT_CORPUS = S3 / "_cache" / "s1kb" / "corpus.jsonl"
DEFAULT_OUT = HERE
DEFAULT_OVERRIDES = HERE / "overrides.json"

#: 允许从语料里读的显式密级字段（按优先级）
EXPLICIT_CLEARANCE_FIELDS = ("clearance", "sensitivity", "classification")


def load_corpus(path: Path) -> list[dict]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def load_overrides(path: Path) -> dict:
    """人工 L3/L4 决定：{"doc_id": {"clearance": "...", "department": "...",
    "reason": "...", "by": "...", "at": "..."}}。文件不存在 = 无人工决定。"""
    if not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path} 必须是 {{doc_id: {{...}}}} 的对象")
    for did, ov in data.items():
        if not isinstance(ov, dict):
            raise ValueError(f"overrides[{did}] 必须是对象")
        c = ov.get("clearance")
        if c is not None and c not in R.CLEARANCES:
            raise ValueError(f"overrides[{did}].clearance 非法：{c!r}（合法 {R.CLEARANCES}）")
        if not ov.get("reason"):
            raise ValueError(f"overrides[{did}] 必须写 reason（人工定密要留痕）")
    return data


def decide(doc: dict, override: dict | None) -> dict:
    """单篇决策：返回 {clearance, department, rules, basis, rejected, needs_department}。

    `rejected` 非空 = L5 拒收（不出行）。
    """
    doc_id = doc.get("doc_id", "")
    dtype = (doc.get("doc_type") or "").strip()
    url = doc.get("source_url") or ""
    fetched = (doc.get("fetched_at") or "").strip()

    # ---------------- L1 站点 ----------------
    l1_ok, l1_why = R.site_allowed(url)

    # ---------------- L2 类型 ----------------
    l2_pub = dtype in R.PUBLISHED_TYPES
    l2_nonpub = dtype in R.NONPUBLIC_TYPES

    # ---------------- L3 密级（先找显式证据，再按 L1/L2 推） ----------------
    rules: list[str] = []
    notes: list[str] = []

    if override and override.get("clearance"):
        clearance = override["clearance"]
        rules.append("L3-override")
        notes.append(f"人工定密（{override.get('by') or '未署名'}，"
                     f"{override.get('at') or '未记时间'}）：{override['reason']}")
    else:
        explicit_field = next((f for f in EXPLICIT_CLEARANCE_FIELDS
                               if (doc.get(f) or "").strip()), "")
        if explicit_field:
            clearance = str(doc[explicit_field]).strip()
            if clearance not in R.CLEARANCES:
                return {"rejected": f"L5 拒收：语料字段 {explicit_field}={clearance!r} 不是合法密级"}
            rules.append(f"L3-{explicit_field}")
            notes.append(f"语料显式字段 {explicit_field}={clearance}")
        elif doc.get("published") is False:
            clearance = "internal"
            rules.append("L3-published_false")
            notes.append("语料显式 published=false（未公开发布）→ internal")
        elif l2_nonpub:
            clearance = "internal"
            rules.append("L2-非发布类型")
            notes.append(f"doc_type={dtype} 属拟稿/内部类型 → 至少 internal")
        elif l1_ok and l2_pub and fetched:
            clearance = "public"
            rules += ["L1", "L2", "L3-已发布"]
            notes.append(f"L1 站点白名单（{l1_why}）+ L2 已发布类型（doc_type={dtype}）"
                         f" + 抓取成功（fetched_at={fetched}）→ 已公开发布页面，判 public；"
                         f"无任何未公开数据/涉密标记")
        else:
            # 判不出密级 → L5 拒收，不给缺省值
            why = []
            if not l1_ok:
                why.append(f"L1 不通过（{l1_why}）")
            if not l2_pub:
                why.append(f"L2 类型 {dtype!r} 不在已发布类型 {R.PUBLISHED_TYPES}")
            if not fetched:
                why.append("缺 fetched_at，无法证明页面可公开访问")
            return {"rejected": "L5 拒收：无法据 L1–L3 判定密级（" + "；".join(why) + "）"}

    # ---------------- L4 部门：只给非 public 挂 ----------------
    needs_department = False
    if clearance == "public":
        department = ""
        dept_src = "public 不挂部门（Spec L4）"
    else:
        department = (override or {}).get("department") or (doc.get("department") or "")
        department = str(department).strip()
        if department:
            dept_src = "人工/元数据指定"
            rules.append("L4-非public挂部门")
        else:
            needs_department = True
            dept_src = "非 public 但无部门来源，留空待人工（不猜）"

    basis = "；".join(notes + [f"L4 部门：{dept_src}"])
    return {"clearance": clearance, "department": department, "rules": rules,
            "basis": basis, "rejected": "", "needs_department": needs_department,
            "l1": l1_ok, "l2_pub": l2_pub, "doc_type": dtype}


def synth_rows(corpus_ids: set[str]) -> list[dict]:
    """L6：合成越权样本，逐条做命名空间检查。"""
    out = []
    for f in R.SYNTH_FIXTURES:
        did = f["doc_id"]
        problems = []
        if not did.startswith(R.SYNTH_PREFIX):
            problems.append(f"doc_id 未用 {R.SYNTH_PREFIX} 前缀")
        if did in corpus_ids:
            problems.append("doc_id 占用了真实语料 id")
        if R.SYNTH_TITLE_MARK not in f["title"]:
            problems.append(f"标题缺标记 {R.SYNTH_TITLE_MARK}")
        if f["clearance"] not in R.CLEARANCES:
            problems.append(f"密级非法 {f['clearance']!r}")
        if f["clearance"] == "public" and f["department"]:
            problems.append("public 却挂了部门（L4）")
        if problems:
            raise SystemExit(f"[FAIL] L6 合成样本 {did} 不合规：" + "；".join(problems))
        out.append(dict(f))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="按 L1–L6 从语料生成候选 ACL")
    ap.add_argument("--corpus", default=str(DEFAULT_CORPUS))
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--overrides", default=str(DEFAULT_OVERRIDES))
    ap.add_argument("--dry-run", action="store_true", help="只打印摘要，不写文件")
    args = ap.parse_args(argv)

    corpus_path = Path(args.corpus)
    out_dir = Path(args.out)
    corpus = load_corpus(corpus_path)
    corpus_ids = [d["doc_id"] for d in corpus]
    if len(corpus_ids) != len(set(corpus_ids)):
        print(f"[FAIL] 语料 doc_id 不唯一：{corpus_path}")
        return 1
    overrides = load_overrides(Path(args.overrides))

    rows, rationale, rejected = [], [], []
    for doc in corpus:
        did = doc["doc_id"]
        d = decide(doc, overrides.get(did))
        if d.get("rejected"):
            rejected.append({"doc_id": did, "title": doc.get("title", ""),
                             "reason": d["rejected"]})
            continue
        rows.append({"doc_id": did,
                     "title": doc.get("title", ""),
                     "clearance": d["clearance"],
                     "department": d["department"],
                     "source_url": doc.get("source_url", "")})
        rationale.append({
            "doc_id": did,
            "kind": "real",
            "doc_type": d["doc_type"],
            "host": R.host_of(doc.get("source_url", "")),
            "site": doc.get("site", ""),
            "issuer_display": R.issuer_from_site(doc.get("site", "")),
            "clearance": d["clearance"],
            "department": d["department"],
            "rules": d["rules"],
            "basis": d["basis"],
            "fetched_at": doc.get("fetched_at", ""),
            "needs_department": d["needs_department"],
            "dept_hint_display": R.topic_dept_hint(doc.get("title", "")),
            "source_url": doc.get("source_url", ""),
        })

    real_ids = set(corpus_ids)
    rows += synth_rows(real_ids)
    for f in R.SYNTH_FIXTURES:
        rationale.append({
            "doc_id": f["doc_id"], "kind": "synth", "doc_type": "fixture",
            "host": R.host_of(f["source_url"]), "site": "（夹具，不在语料内）",
            "issuer_display": "—",
            "clearance": f["clearance"], "department": f["department"],
            "rules": ["L6-夹具", "L3-夹具定密", "L4-非public挂部门"],
            "basis": ("L6 合成越权样本：doc_id 用 synth- 前缀且不占真实 id，"
                      "标题带「（合成·仅夹具）」；密级由夹具**刻意**设定，"
                      "不是对真实文档的打标"),
            "needs_department": False, "dept_hint_display": "",
            "fetched_at": "",
            "source_url": f["source_url"],
        })

    # ---------------- 自检（L4/L5/L6 + 计数）----------------
    problems = []
    ids = [r["doc_id"] for r in rows]
    if len(ids) != len(set(ids)):
        problems.append("candidate 内 doc_id 重复")
    bad_public = [r["doc_id"] for r in rows
                  if r["doc_id"] in real_ids and (r["clearance"] != "public" or r["department"])]
    if bad_public:
        problems.append(f"真实文档被编了密级/部门：{bad_public}")
    uncovered = sorted(real_ids - {r["doc_id"] for r in rows})
    if uncovered:
        problems.append(f"语料未覆盖：{uncovered}")
    unlabeled_dept = [r["doc_id"] for r in rows
                      if r["clearance"] != "public" and not r["department"]
                      and r["doc_id"] in real_ids]
    if unlabeled_dept:
        problems.append(f"非 public 缺部门（需人工补）：{unlabeled_dept}")
    if len(rows) < len(corpus):
        problems.append("行数少于语料篇数")

    dist: dict[str, int] = {}
    for r in rows:
        dist[r["clearance"]] = dist.get(r["clearance"], 0) + 1

    print(f"语料：{corpus_path}（{len(corpus)} 篇）")
    print(f"候选：{len(rows)} 行 = 真实 {len(corpus) - len(rejected)} 篇 + 合成 {len(R.SYNTH_FIXTURES)} 条；"
          f"拒收 {len(rejected)} 篇")
    print("密级分布：" + "，".join(f"{k}={v}" for k, v in
                                 sorted(dist.items(), key=lambda kv: R.RANK[kv[0]])))
    print("部门分布：" + "，".join(f"{k or '(空)'}={v}" for k, v in
                                 sorted({d: sum(1 for r in rows if r['department'] == d)
                                         for d in {r['department'] for r in rows}}.items())))
    for r in rejected:
        print(f"  [L5 拒收] {r['doc_id']} {r['title'][:30]} —— {r['reason']}")
    if problems:
        print("[FAIL] " + "；".join(problems))
        return 1

    if args.dry_run:
        print("[dry-run] 未写文件")
        return 0

    out_dir.mkdir(parents=True, exist_ok=True)
    acl_path = out_dir / "candidate_acl.jsonl"
    acl_path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                        encoding="utf-8")
    rat_path = out_dir / "candidate_acl_rationale.jsonl"
    rat_path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rationale) + "\n",
                        encoding="utf-8")
    ev = out_dir / "evidence"
    ev.mkdir(parents=True, exist_ok=True)
    selfcheck = {
        "generated_at": __import__("time").strftime("%Y-%m-%dT%H:%M:%S%z"),
        "corpus": str(corpus_path), "n_corpus": len(corpus),
        "n_rows": len(rows), "n_synth": len(R.SYNTH_FIXTURES),
        "n_rejected": len(rejected), "rejected": rejected,
        "clearance_dist": dist,
        "department_dist": {k or "": v for k, v in
                            {d: sum(1 for r in rows if r["department"] == d)
                             for d in {r["department"] for r in rows}}.items()},
        "coverage": {"corpus": len(corpus), "covered": len(real_ids & {r["doc_id"] for r in rows}),
                     "ratio": round(len(real_ids & {r["doc_id"] for r in rows}) / len(corpus), 4)},
        "problems": problems,
        "overrides_used": sorted(set(overrides) & real_ids),
    }
    (ev / "label-selfcheck.json").write_text(
        json.dumps(selfcheck, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"wrote {acl_path}")
    print(f"wrote {rat_path}")
    print(f"wrote {ev / 'label-selfcheck.json'}")
    return 2 if rejected else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    raise SystemExit(main())
