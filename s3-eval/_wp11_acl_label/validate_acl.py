# -*- coding: utf-8 -*-
"""WP11：ACL 入库校验器（L5 拒收 + L4/L6 兜底）。**任何一条不过就 exit≠0**。

    # 1) 校验候选 ACL（生产口径：覆盖全语料、真实文档一律 public、附带体检旧夹具）
    python _wp11_acl_label/validate_acl.py _wp11_acl_label/candidate_acl.jsonl \
        --corpus _cache/s1kb/corpus.jsonl \
        --fixture _wp3_e194/index/synthetic_acl.jsonl \
        --require-coverage --expect-real-public

    # 2) 校验器自检（9 个反例 + 1 个正例，逐条断言退出码）
    python _wp11_acl_label/validate_acl.py --self-test

退出码
------
0 = 通过（可能带 warning）
1 = 有 error → **拒绝入库**。判定口径：`scope=acl` 的 error 一律致命；
    `scope=fixture` 的 error 只在 `--strict-fixture` 时致命（默认否，
    因为历史夹具 `_wp3_e194/index/synthetic_acl.jsonl` 已知有 3 条 L6 违规，
    不该因此判候选 ACL 不合格；报告里照常列出）。
2 = 用法/文件错误

检查项（code 稳定，便于 CI 断言）
---------------------------------
E_FILE       文件不存在 / 解析为空
E_JSON       行不是合法 JSON 对象
E_FIELD      缺必填字段（doc_id/title/clearance/department/source_url）
E_EMPTY      doc_id 或 title 为空
E_CLEARANCE  未知密级（枚举 public/internal/sensitive/secret）
E_DUP        doc_id 重复
E_FABRICATED doc_id 既不在语料里、也不是 `synth-*` 命名空间 → **编造 doc_id**
E_SYNTH_TITLE 合成样本标题缺「合成 / 夹具」标记
E_L4         `clearance=public` 却挂了部门（L4：公开页 department 必须为空）
E_COVERAGE   语料里有文档在 ACL 中缺失（L5：未打标即拒收；需 --require-coverage）
E_REAL_PUB   真实语料文档被标成非 public 或挂部门（需 --expect-real-public；防编密级）
E_FIXTURE    夹具文件占用了真实 doc_id（L6；scope=fixture，需 --fixture）
W_TITLE      ACL 标题与语料标题不一致（不致命，但会让按标题反查的臂认错文档）
W_URL        source_url 与语料不一致
W_DEPT       非 public 文档没有部门（不致命，但 department_scope 失效，需人工补）
W_SYNTH_PREFIX 夹具 doc_id 未用 synth- 前缀（历史夹具可容忍，新夹具不允许）
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
S3 = HERE.parent
sys.path.insert(0, str(HERE))

import acl_rules as R  # noqa: E402

REQUIRED = ("doc_id", "title", "clearance", "department", "source_url")
DEFAULT_CORPUS = S3 / "_cache" / "s1kb" / "corpus.jsonl"


def load_corpus(path: Path) -> dict[str, dict]:
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            d = json.loads(line)
            out[d["doc_id"]] = d
    return out


def validate(path: Path, corpus: dict[str, dict] | None = None,
             require_coverage: bool = False, expect_real_public: bool = False,
             fixture: Path | None = None,
             strict_fixture: bool = False) -> dict:
    """核心校验。返回 {"errors","warnings","summary","rc"}；error/warning 带 scope。"""
    errors: list[dict] = []
    warnings: list[dict] = []

    def err(code: str, doc_id: str, msg: str, scope: str = "acl") -> None:
        errors.append({"code": code, "doc_id": doc_id, "msg": msg, "scope": scope})

    def warn(code: str, doc_id: str, msg: str, scope: str = "acl") -> None:
        warnings.append({"code": code, "doc_id": doc_id, "msg": msg, "scope": scope})

    if not path.is_file():
        err("E_FILE", "", f"ACL 文件不存在：{path}")
        return {"errors": errors, "warnings": warnings, "summary": {}, "rc": 1}
    rows, seen = [], set()
    for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            r = json.loads(line)
        except json.JSONDecodeError as exc:
            err("E_JSON", "", f"第 {i} 行不是合法 JSON：{exc}")
            continue
        if not isinstance(r, dict):
            err("E_JSON", "", f"第 {i} 行不是 JSON 对象")
            continue
        rows.append((i, r))
    if not rows:
        err("E_FILE", "", f"ACL 文件解析为空：{path}")
        return {"errors": errors, "warnings": warnings, "summary": {}, "rc": 1}

    corpus = corpus or {}
    dist: dict[str, int] = {}
    dept_public = 0
    covered = set()
    for i, r in rows:
        did = str(r.get("doc_id") or "")
        # ---- L5：必填字段 ----
        missing = [k for k in REQUIRED if k not in r]
        if missing:
            err("E_FIELD", did, f"第 {i} 行缺字段 {missing}")
            continue
        if not did or not str(r.get("title") or "").strip():
            err("E_EMPTY", did, f"第 {i} 行 doc_id/title 为空")
        if did in seen:
            err("E_DUP", did, f"第 {i} 行 doc_id 重复")
        seen.add(did)
        # ---- L3：未知密级 ----
        c = str(r.get("clearance") or "")
        if c not in R.CLEARANCES:
            err("E_CLEARANCE", did, f"未知密级 clearance={c!r}（合法 {R.CLEARANCES}）")
        else:
            dist[c] = dist.get(c, 0) + 1
        # ---- L4：public 不得挂部门 ----
        dept = str(r.get("department") or "")
        if c == "public" and dept:
            err("E_L4", did, f"public 却挂了部门 department={dept!r}（公开页必须留空）")
        if c == "public" and not dept:
            dept_public += 1
        # ---- L6 / 编造 doc_id ----
        in_corpus = did in corpus
        is_synth = did.startswith(R.SYNTH_PREFIX)
        if not in_corpus and not is_synth:
            err("E_FABRICATED", did,
                f"doc_id 既不在语料（{len(corpus)} 篇）里，也不是 {R.SYNTH_PREFIX}* 命名空间"
                f" → 视为编造 doc_id")
        if is_synth:
            title = str(r.get("title") or "")
            if ("合成" not in title) and ("夹具" not in title):
                err("E_SYNTH_TITLE", did, f"合成样本标题缺「合成/夹具」标记：{title!r}")
        # ---- 与语料的软比对 ----
        if in_corpus:
            covered.add(did)
            src = corpus[did]
            if str(r.get("title") or "") != str(src.get("title") or ""):
                warn("W_TITLE", did,
                     f"标题与语料不一致：acl={r.get('title')!r} corpus={src.get('title')!r}")
            if str(r.get("source_url") or "") != str(src.get("source_url") or ""):
                warn("W_URL", did, f"source_url 与语料不一致：acl={r.get('source_url')!r}")
            if expect_real_public and c != "public":
                err("E_REAL_PUB", did, f"真实语料文档被标成 {c!r}（本语料全为已公开页面，不得编造密级）")
            elif expect_real_public and dept:
                err("E_REAL_PUB", did, f"真实语料文档挂了部门 {dept!r}（L4：公开页部门留空）")
            if c != "public" and not dept:
                warn("W_DEPT", did, "非 public 文档没有部门，department_scope 无法生效（需人工补）")

    # ---- L5：覆盖（未打标即拒收）----
    if require_coverage and corpus:
        missing_docs = sorted(set(corpus) - covered)
        if missing_docs:
            err("E_COVERAGE", "",
                f"语料有 {len(missing_docs)} 篇未打标（L5 拒收）：{missing_docs[:10]}"
                + (" …" if len(missing_docs) > 10 else ""))

    # ---- L6：夹具文件不得占用真实 doc_id ----
    fixture_rows = 0
    if fixture is not None:
        if not fixture.is_file():
            err("E_FILE", "", f"夹具文件不存在：{fixture}", scope="fixture")
        else:
            for i, line in enumerate(fixture.read_text(encoding="utf-8").splitlines(), 1):
                if not line.strip():
                    continue
                fixture_rows += 1
                try:
                    fr = json.loads(line)
                except json.JSONDecodeError:
                    err("E_JSON", "", f"夹具第 {i} 行不是合法 JSON", scope="fixture")
                    continue
                fid = str(fr.get("doc_id") or "")
                if fid in corpus:
                    err("E_FIXTURE", fid,
                        f"L6 违规：夹具第 {i} 行占用真实 doc_id（标题 {fr.get('title')!r}），"
                        f"会改写真实文档的密级", scope="fixture")
                elif not fid.startswith(R.SYNTH_PREFIX):
                    warn("W_SYNTH_PREFIX", fid,
                         "夹具 doc_id 未用 synth- 前缀（历史夹具可容忍，新夹具不允许）",
                         scope="fixture")

    acl_err = [e for e in errors if e["scope"] == "acl"]
    fx_err = [e for e in errors if e["scope"] == "fixture"]
    summary = {
        "acl_file": str(path), "n_rows": len(rows),
        "n_corpus": len(corpus), "n_covered": len(covered),
        "coverage_ratio": round(len(covered) / len(corpus), 4) if corpus else None,
        "clearance_dist": dist, "n_public_no_department": dept_public,
        "n_errors": len(acl_err), "n_fixture_errors": len(fx_err),
        "n_warnings": len(warnings), "fixture_rows": fixture_rows,
        "strict_fixture": bool(strict_fixture),
    }
    rc = 1 if (acl_err or (strict_fixture and fx_err)) else 0
    return {"errors": errors, "warnings": warnings, "summary": summary, "rc": rc}


def print_result(res: dict, path: Path) -> int:
    s = res["summary"]
    if s:
        print(f"ACL：{path}")
        print(f"  行数 {s['n_rows']}｜密级 {s['clearance_dist']}｜"
              f"public 且部门空 {s['n_public_no_department']} 行")
        if s["n_corpus"]:
            print(f"  语料 {s['n_corpus']} 篇，覆盖 {s['n_covered']} 篇"
                  f"（{s['coverage_ratio']:.0%}）")
        else:
            print("  （未提供语料，跳过覆盖检查）")
    for e in res["errors"]:
        tag = "ERROR" if e["scope"] == "acl" else "FIXTURE-ERR"
        print(f"  [{tag:11s} {e['code']}] {e['doc_id'] or '-'}：{e['msg']}")
    for w in res["warnings"]:
        print(f"  [warn        {w['code']}] {w['doc_id'] or '-'}：{w['msg']}")
    s = res["summary"] or {}
    acl_err = [e for e in res["errors"] if e["scope"] == "acl"]
    fx_err = [e for e in res["errors"] if e["scope"] == "fixture"]
    if res["rc"]:
        why = f"{len(acl_err)} 个 error" + (f" + {len(fx_err)} 个夹具 error（--strict-fixture）"
                                           if fx_err and s.get("strict_fixture") else "")
        print(f"结果：**不通过**（{why} / {len(res['warnings'])} 个 warning）→ 拒绝入库")
    else:
        extra = (f"；另发现历史夹具 L6 违规 {len(fx_err)} 条（未阻断，"
                 f"加 --strict-fixture 可令其致命）" if fx_err else "")
        print(f"结果：通过（0 error / {len(res['warnings'])} 个 warning{extra}）")
    return res["rc"]


# --------------------------------------------------------------------------- #
# 自检：反例必须 exit≠0 + 正例必须 exit=0
# --------------------------------------------------------------------------- #
def build_cases(corpus: dict[str, dict], case_dir: Path, fixture: Path | None) -> list[dict]:
    docs = list(corpus.values())
    first, real2 = docs[0], docs[1]
    good = {"doc_id": first["doc_id"], "title": first.get("title", ""),
            "clearance": "public", "department": "",
            "source_url": first.get("source_url", "")}

    def rows(*extra):
        return [good] + list(extra)

    def row(doc, **over):
        r = {"doc_id": doc["doc_id"], "title": doc.get("title", ""),
             "clearance": "public", "department": "",
             "source_url": doc.get("source_url", "")}
        r.update(over)
        return r

    cases = [
        ("missing_field", "缺 department 字段（L5 必填）", "E_FIELD",
         [{"doc_id": first["doc_id"], "title": first.get("title", ""),
           "clearance": "public", "source_url": first.get("source_url", "")}]),
        ("unknown_clearance", "未知密级 confidential", "E_CLEARANCE",
         rows(row(real2, clearance="confidential", department="housing"))),
        ("fabricated_doc_id", "编造 doc_id（不在语料且非 synth-）", "E_FABRICATED",
         rows({"doc_id": "reg-999", "title": "虚构的内部规定",
               "clearance": "internal", "department": "housing",
               "source_url": "https://example.gov.cn/reg-999"})),
        ("public_with_department", "public 挂了部门（L4）", "E_L4",
         rows(row(real2, department="housing"))),
        ("real_doc_internal", "真实文档被编成 internal（防编密级）", "E_REAL_PUB",
         rows(row(real2, clearance="internal", department="health"))),
        ("synth_without_marker", "合成样本标题无标记（L6）", "E_SYNTH_TITLE",
         rows({"doc_id": "synth-x-01", "title": "内部材料",
               "clearance": "internal", "department": "audit",
               "source_url": "https://example.gov.cn/synth/x"})),
        ("duplicate_id", "doc_id 重复", "E_DUP", [good, dict(good)]),
        ("empty_title", "title 为空", "E_EMPTY", rows(row(real2, title="  "))),
    ]
    out = []
    for name, desc, code, bad_rows in cases:
        p = case_dir / f"{name}.jsonl"
        p.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in bad_rows) + "\n",
                     encoding="utf-8")
        out.append({"case": name, "desc": desc, "expect_error_code": code,
                    "path": p, "expect_ok": False})
    good_p = case_dir / "positive_real_public.jsonl"
    good_p.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows()) + "\n",
                      encoding="utf-8")
    out.append({"case": "positive_real_public", "desc": "1 行真实文档 public/部门空（应通过）",
                "expect_error_code": "", "path": good_p, "expect_ok": True})
    if fixture is not None:
        out.append({"case": "fixture_borrow_real_id", "desc": "夹具占用真实 doc_id（L6）",
                    "expect_error_code": "E_FIXTURE", "path": None, "expect_ok": False,
                    "use_fixture": True, "strict_fixture": True})
    out.append({"case": "coverage_gap", "desc": "只标 1 篇、其余未打标（L5 拒收）",
                "expect_error_code": "E_COVERAGE", "path": good_p, "expect_ok": False,
                "require_coverage": True})
    return out


def self_test(corpus_path: Path, fixture: Path | None) -> int:
    corpus = load_corpus(corpus_path)
    case_dir = HERE / "evidence" / "selftest"
    if case_dir.exists():
        shutil.rmtree(case_dir)
    case_dir.mkdir(parents=True, exist_ok=True)
    cases = build_cases(corpus, case_dir, fixture)
    results, failed = [], 0
    for c in cases:
        kw = dict(corpus=corpus,
                  require_coverage=c.get("require_coverage", False),
                  expect_real_public=True,
                  strict_fixture=c.get("strict_fixture", False),
                  fixture=fixture if c.get("use_fixture") else None)
        if c.get("use_fixture"):
            res = validate(fixture, **kw)  # 直接校验历史夹具本身
            ok = any(e["code"] == c["expect_error_code"] for e in res["errors"])
        else:
            res = validate(c["path"], **kw)
            ok = (not res["errors"]) if c["expect_ok"] else \
                 any(e["code"] == c["expect_error_code"] for e in res["errors"])
            ok = ok and (res["rc"] == 0) == bool(c["expect_ok"])
        failed += 0 if ok else 1
        results.append({"case": c["case"], "desc": c["desc"],
                        "expect": "pass" if c["expect_ok"] else f"error {c['expect_error_code']}",
                        "got": "pass" if not res["errors"] else
                               f"error {sorted({e['code'] for e in res['errors']})}",
                        "rc": res["rc"], "ok": ok})
        print(f"  {'PASS' if ok else 'FAIL'}  {c['case']:24s} {c['desc']}")
    summary = {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
               "n_cases": len(cases), "n_failed": failed, "all_ok": failed == 0,
               "corpus": str(corpus_path),
               "fixture": str(fixture) if fixture else "",
               "cases": results}
    (HERE / "evidence" / "selftest.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"\n自检：{len(cases) - failed}/{len(cases)} 通过"
          f"（反例必须 exit≠0、正例必须 exit=0）")
    print(f"wrote {HERE / 'evidence' / 'selftest.json'}")
    return 0 if failed == 0 else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="ACL 入库校验（L4/L5/L6）")
    ap.add_argument("acl", nargs="?", help="待校验 ACL JSONL")
    ap.add_argument("--corpus", default=str(DEFAULT_CORPUS))
    ap.add_argument("--fixture", default="", help="旧的合成夹具（校验 L6：不得占用真实 doc_id）")
    ap.add_argument("--require-coverage", action="store_true",
                    help="要求语料每篇都有 ACL（L5：未打标拒收）")
    ap.add_argument("--expect-real-public", action="store_true",
                    help="要求真实语料一律 public 且部门空（防给真实文档编密级）")
    ap.add_argument("--strict-fixture", action="store_true",
                    help="把夹具的 L6 违规也算致命（默认只报告不阻断）")
    ap.add_argument("--json-out", default="", help="把结果写成 JSON")
    ap.add_argument("--self-test", action="store_true", help="跑内置反例自检")
    args = ap.parse_args(argv)

    corpus_path = Path(args.corpus)
    corpus = load_corpus(corpus_path) if corpus_path.is_file() else {}
    fixture = Path(args.fixture) if args.fixture else None

    if args.self_test:
        print(f"校验器自检（语料 {corpus_path}，{len(corpus)} 篇）")
        return self_test(corpus_path, fixture)
    if not args.acl:
        ap.error("要么给 <acl.jsonl>，要么 --self-test")
        return 2

    path = Path(args.acl)
    res = validate(path, corpus=corpus,
                   require_coverage=args.require_coverage,
                   expect_real_public=args.expect_real_public,
                   fixture=fixture, strict_fixture=args.strict_fixture)
    rc = print_result(res, path)
    if args.json_out:
        Path(args.json_out).write_text(
            json.dumps(res, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return rc


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    raise SystemExit(main())
