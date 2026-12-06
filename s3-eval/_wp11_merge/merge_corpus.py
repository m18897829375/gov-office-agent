# -*- coding: utf-8 -*-
"""语料 v1.1 合并脚本（默认 dry-run，`--apply` 才写，`--rollback` 一键回滚）。

做什么
------
把「原 71 篇」(`_cache/s1kb/corpus.jsonl`) 与「补 45 篇」(`_wp10_index/corpus-additions.jsonl`)
合进**新版本目录** `_wp11_merge/corpus-v1.1/`：

    corpus.jsonl                116 行 = 71 原行 + 45 补行（逐字节照抄，不重排、不改字段）
    corpus-base-71.jsonl         71 行（原文件逐字节副本）
    corpus-additions-45.jsonl    45 行（补语料逐字节副本）
    corpus.index.jsonl          116 篇的**归一视图**（补语料 url→source_url 等），
                                与 `_wp10_index/build_index.py` 灌库口径逐字节一致
    manifest.json               源哈希 / 产物哈希 / 计数 / content_digest
    SHA256SUMS.txt              可 `certutil -hashfile` 独立复核

不做什么
--------
- **绝不写 `_cache/s1kb/`**（原语料、原索引都不动）；本脚本的写根目录只有 `_wp11_merge/`。
- 不激活：不改任何 loader / 默认路径；`s1-eval-set-v1.jsonl` 等正式集零改动。

用法
----
    python _wp11_merge\\merge_corpus.py                # dry-run：只打印计划，不落盘
    python _wp11_merge\\merge_corpus.py --apply        # 写入 corpus-v1.1/
    python _wp11_merge\\merge_corpus.py --apply --force  # 已存在且内容不同时才覆盖
    python _wp11_merge\\merge_corpus.py --check        # 校验已并入的版本目录
    python _wp11_merge\\merge_corpus.py --rollback     # 删掉 corpus-v1.1/（先验证源未变）
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mlib as M  # noqa: E402

HERE = M.HERE
OUT = HERE / "corpus-v1.1"
BASE_CORPUS = M.S3 / "_cache" / "s1kb" / "corpus.jsonl"
ADDITIONS = M.S3 / "_wp10_index" / "corpus-additions.jsonl"
REF_INDEX_VIEW = M.S3 / "_wp10_index" / "index" / "corpus-combined.jsonl"

STABLE = ("corpus.jsonl", "corpus-base-71.jsonl", "corpus-additions-45.jsonl", "corpus.index.jsonl")


# ------------------------------------------------------------------ 归一视图
def _host(url: str) -> str:
    return re.sub(r"^https?://([^/]+).*$", r"\1", url or "")


def corpus_of_addition(doc: dict) -> dict:
    """与 `_wp10_index/build_index.py:corpus_of_addition` 完全同口径。"""
    return {
        "doc_id": doc["doc_id"],
        "doc_type": doc["doc_type"],
        "fetched_at": doc.get("added_at", ""),
        "site": _host(doc.get("url", "")),
        "source_url": doc.get("url", ""),
        "text": doc["text"],
        "title": doc["title"],
        "added_by": doc.get("added_by", ""),
        "source": doc.get("source", ""),
        "text_sha256": doc.get("text_sha256", ""),
    }


# ------------------------------------------------------------------ 构建（纯内存）
def build() -> dict:
    base_lines = M.read_raw_lines(BASE_CORPUS)
    add_lines = M.read_raw_lines(ADDITIONS)
    base_docs = [json.loads(x) for x in base_lines]
    add_docs = [json.loads(x) for x in add_lines]

    # --- 校验（合并不合法就直接拒绝，宁可不动）
    errs = []
    if len(base_docs) != 71:
        errs.append(f"原语料应为 71 篇，实得 {len(base_docs)}")
    if len(add_docs) != 45:
        errs.append(f"补语料应为 45 篇，实得 {len(add_docs)}")
    bad_status = [d["doc_id"] for d in add_docs if d.get("parse_status") != "completed"]
    if bad_status:
        errs.append(f"补语料 parse_status 非 completed：{bad_status}")
    empty_text = [d["doc_id"] for d in add_docs + base_docs if not (d.get("text") or "").strip()]
    if empty_text:
        errs.append(f"正文为空：{empty_text}")
    base_ids = [d["doc_id"] for d in base_docs]
    add_ids = [d["doc_id"] for d in add_docs]
    if len(set(base_ids)) != len(base_ids):
        errs.append("原语料 doc_id 重复")
    if len(set(add_ids)) != len(add_ids):
        errs.append("补语料 doc_id 重复")
    clash = sorted(set(base_ids) & set(add_ids))
    if clash:
        errs.append(f"doc_id 冲突（原/补重名）：{clash}")
    if errs:
        raise SystemExit("[拒绝合并] " + "；".join(errs))

    merged_lines = base_lines + add_lines          # 逐字节照抄，base 在前
    # 归一视图：与 build_index.py 一致（base 原样 + 补语料归一，按 doc_id 排序）
    docs = {d["doc_id"]: d for d in base_docs}
    for d in add_docs:
        docs[d["doc_id"]] = corpus_of_addition(d)
    index_lines = [M.dump_line(docs[k]) for k in sorted(docs)]
    if len(index_lines) != len(docs):
        raise SystemExit("[拒绝合并] 归一视图 doc_id 折叠，疑似冲突")

    payload = {
        "corpus.jsonl": merged_lines,
        "corpus-base-71.jsonl": base_lines,
        "corpus-additions-45.jsonl": add_lines,
        "corpus.index.jsonl": index_lines,
    }
    outs = []
    for name in STABLE:
        b = M.lines_bytes(payload[name])          # 与 write_text 落盘字节一致（CRLF）
        outs.append({"name": name, "lines": len(payload[name]), "bytes": len(b),
                     "sha256": M.sha256_bytes(b), "md5": M.md5_bytes(b)})
    content_digest = M.sha256_bytes(
        "\n".join(f"{o['name']}:{o['sha256']}:{o['lines']}" for o in outs).encode("utf-8")
    )

    src = []
    for p, role, n in ((BASE_CORPUS, "原 71 篇语料", len(base_docs)),
                       (ADDITIONS, "补 45 篇语料", len(add_docs))):
        b = p.read_bytes()
        src.append({"rel": str(p.relative_to(M.S3)), "role": role, "lines": n,
                    "bytes": len(b), "md5": M.md5_bytes(b), "sha256": M.sha256_bytes(b)})

    # 交叉校验：归一视图应逐字节等于既有 index builder 的合并产物
    cross = {"ref": str(REF_INDEX_VIEW.relative_to(M.S3)), "ok": None, "why": "参照文件不存在"}
    if REF_INDEX_VIEW.exists():
        # 注意：参照文件是 CRLF（PowerShell 落盘），比较时按行归一（text 模式通用换行）
        mine = payload["corpus.index.jsonl"]
        ref_l = [x for x in REF_INDEX_VIEW.read_text("utf-8").split("\n") if x.strip()]
        cross["ok"] = (ref_l == mine)
        cross["why"] = "逐行（去行尾差异）一致" if cross["ok"] else "与既有合并产物不一致（见 diff）"
        if not cross["ok"]:
            diff = [(i, a[:60], (mine[i][:60] if i < len(mine) else "<缺>"))
                    for i, a in enumerate(ref_l) if i >= len(mine) or mine[i] != a][:5]
            cross["diff"] = [{"i": i, "ref": a, "mine": b} for i, a, b in diff]

    return {
        "payload": payload, "outputs": outs, "content_digest": content_digest,
        "sources": src, "cross": cross,
        "counts": {"base_docs": len(base_docs), "added_docs": len(add_docs),
                   "total_docs": len(docs),
                   "base_doc_ids": f"{base_ids[0]}..{base_ids[-1]}",
                   "added_doc_ids": f"{add_ids[0]}..{add_ids[-1]}",
                   "base_chars": sum(len(d.get("text") or "") for d in base_docs),
                   "added_chars": sum(len(d.get("text") or "") for d in add_docs)},
    }


# ------------------------------------------------------------------ 落盘
def write_dir(built: dict, force: bool) -> dict:
    M.assert_inside(OUT)
    tmp = HERE / f".corpus-v1.1.tmp-{M.run_id()}"
    M.assert_inside(tmp)
    if OUT.exists():
        if not force:
            raise SystemExit(f"[拒绝] {OUT.name} 已存在；先 --check，确认要重写请加 --force")
        shutil.rmtree(OUT)
    tmp.mkdir(parents=True)
    for name in STABLE:
        M.assert_inside(tmp / name)
        M.write_text(tmp / name, "\n".join(built["payload"][name]) + "\n")
    # 先写 SHA256SUMS 再写 manifest（manifest 记 SHA256SUMS 的哈希，保持单向依赖）
    sums = "\n".join(f"{o['sha256']}  {o['name']}" for o in built["outputs"]) + "\n"
    M.write_text(tmp / "SHA256SUMS.txt", sums)
    sums_b = M.crlf(sums).encode("utf-8")
    manifest = {
        "schema": "wp11-corpus-merge-1",
        "generator": "merge_corpus.py",
        "version": M.CORPUS_VERSION,
        "run_id": M.run_id(),
        "generated_at": M.now_iso(),
        "activation": "inactive：本目录不被任何 loader 默认引用；_cache/s1kb 未被写",
        "merge_order": "corpus-base-71.jsonl（71 行）→ corpus-additions-45.jsonl（45 行）",
        "sources": built["sources"],
        "counts": built["counts"],
        "outputs": built["outputs"],
        "sha256sums": {"bytes": len(sums_b), "sha256": M.sha256_bytes(sums_b)},
        "content_digest": built["content_digest"],
        "cross_check_ref_index_view": built["cross"],
        "index_rebuild": {
            "docs": built["counts"]["total_docs"],
            "chunks_expected": 2401,
            "chunks_ref": "_wp10_index/index/_build_stats.json",
            "elapsed_s_ref": 94.4,
            "command": "python _wp10_index/build_index.py",
            "note": "本包不建索引；重建命令与实测耗时见 _wp11_merge/impact.md §5",
        },
    }
    M.write_text(tmp / "manifest.json",
                 json.dumps(manifest, ensure_ascii=False, indent=1) + "\n")
    tmp.rename(OUT)
    return manifest


# ------------------------------------------------------------------ 计划/校验/回滚
def print_plan(built: dict, applied: bool = False) -> None:
    c = built["counts"]
    print("=" * 78)
    print(f"语料 {M.CORPUS_VERSION} 合并计划（{'已落盘' if applied else 'dry-run，不落盘'}）")
    print("=" * 78)
    print(f"  源 1  {built['sources'][0]['rel']}  {built['sources'][0]['lines']} 篇  "
          f"md5={built['sources'][0]['md5']}")
    print(f"  源 2  {built['sources'][1]['rel']}  {built['sources'][1]['lines']} 篇  "
          f"md5={built['sources'][1]['md5']}")
    print(f"  合并  {c['base_docs']} + {c['added_docs']} = {c['total_docs']} 篇 "
          f"（字符 {c['base_chars']} + {c['added_chars']} = {c['base_chars'] + c['added_chars']}）")
    print(f"  doc_id  原 {c['base_doc_ids']} / 补 {c['added_doc_ids']}（无冲突）")
    print("-" * 78)
    print(f"  {'产物':<26}{'行':>5}{'字节':>10}  sha256")
    for o in built["outputs"]:
        print(f"  {o['name']:<26}{o['lines']:>5}{o['bytes']:>10}  {o['sha256'][:32]}…")
    print(f"  {'manifest.json':<26}{'':>5}{'':>10}  （含源哈希与 content_digest）")
    print(f"  {'SHA256SUMS.txt':<26}{'':>5}{'':>10}")
    print("-" * 78)
    print(f"  content_digest = {built['content_digest']}（只覆盖 4 个内容产物，用于幂等判定）")
    x = built["cross"]
    print(f"  {'交叉校验 vs ' + x['ref']:<26} {'PASS（逐行一致）' if x['ok'] else ('SKIP' if x['ok'] is None else 'FAIL')} — {x['why']}")
    print(f"  写入目标 {OUT}  （不会写 _cache/s1kb）")


def do_check() -> int:
    if not OUT.exists():
        print("[check] 未并入（corpus-v1.1/ 不存在）→ 当前为「未激活」状态，符合预期")
        return 0
    mf = json.loads((OUT / "manifest.json").read_text("utf-8"))
    ok = True
    print(f"[check] manifest run_id={mf['run_id']} generated_at={mf['generated_at']}")
    for o in mf["outputs"]:
        p = OUT / o["name"]
        if not p.exists():
            print(f"  MISSING {o['name']}")
            ok = False
            continue
        cur = M.sha256_file(p)
        good = cur == o["sha256"]
        ok &= good
        print(f"  {o['name']:<26} {'OK ' if good else 'DRIFT'}  {cur[:32]}…")
    got = M.sha256_bytes(
        "\n".join(f"{o['name']}:{M.sha256_file(OUT / o['name'])}:{o['lines']}"
                  for o in mf["outputs"]).encode("utf-8"))
    print(f"  content_digest {'OK ' if got == mf['content_digest'] else 'DRIFT'} {got}")
    ok &= got == mf["content_digest"]
    ok &= M.print_md5_table(M.load_lock(create=False), "check：源文件相对基线")
    print(f"[check] {'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


def do_rollback() -> int:
    M.assert_inside(OUT)
    if not OUT.exists():
        print(f"[rollback] {OUT.name}/ 不存在 → 无需回滚（已处于未激活状态）")
        return 0
    mf_p = OUT / "manifest.json"
    if not mf_p.exists():
        raise SystemExit("[拒绝回滚] 目录内无 manifest.json，无法证明是本脚本产物")
    mf = json.loads(mf_p.read_text("utf-8"))
    if mf.get("generator") != "merge_corpus.py":
        raise SystemExit(f"[拒绝回滚] manifest.generator={mf.get('generator')!r}，不是本脚本产物")
    # 回滚前先证明源文件仍等于基线（说明我们确实只写了自己的版本目录）
    lock = M.load_lock(create=False)
    if not lock:
        raise SystemExit("[拒绝回滚] 缺 sources.lock.json，无法证明源未变")
    ok = M.print_md5_table(lock, "回滚前：源文件相对基线")
    if not ok:
        print("[警告] 源文件与基线不一致（不是本脚本改的，但请先查清再回滚）")
    digest = M.sha256_bytes(
        "\n".join(f"{o['name']}:{M.sha256_file(OUT / o['name'])}" for o in mf["outputs"]
                  if (OUT / o["name"]).exists()).encode("utf-8"))
    print(f"[rollback] 待删目录 {OUT}  run_id={mf['run_id']}  内容摘要={digest[:32]}…")
    shutil.rmtree(OUT)
    print(f"[rollback] 已删除 {OUT.name}/（源文件未被触碰）")
    ok2 = M.print_md5_table(lock, "回滚后：源文件相对基线")
    return 0 if (ok and ok2) else 1


def main() -> int:
    ap = argparse.ArgumentParser(description="语料 v1.1 合并（默认 dry-run）")
    ap.add_argument("--apply", action="store_true", help="真正写入 corpus-v1.1/")
    ap.add_argument("--force", action="store_true", help="已存在且内容不同时覆盖")
    ap.add_argument("--check", action="store_true", help="校验已并入的版本目录")
    ap.add_argument("--rollback", action="store_true", help="删除 corpus-v1.1/（先验源未变）")
    ap.add_argument("--relock", action="store_true", help="重建 sources.lock.json（会破坏自证链）")
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    if args.relock:
        M.write_json(M.LOCK_PATH, M.build_lock())
        print(f"[lock] 已重建 {M.LOCK_PATH.name}")
        return 0

    if args.rollback:
        return do_rollback()
    if args.check:
        return do_check()

    M.load_lock()          # 首次运行即固化基线（之后不再自动覆盖）
    built = build()

    if not args.apply:
        print_plan(built, applied=False)
        print("\n[dry-run] 未写入任何文件。执行写入：python _wp11_merge\\merge_corpus.py --apply")
        return 0

    if OUT.exists() and not args.force:
        mf = json.loads((OUT / "manifest.json").read_text("utf-8"))
        same = (mf.get("content_digest") == built["content_digest"])
        if same:
            print_plan(built, applied=True)
            print(f"\n[apply] 幂等命中：{OUT.name}/ 内容已与本次计划一致"
                  f"（content_digest={built['content_digest'][:16]}…），不重写。")
            return 0
        raise SystemExit("[拒绝] 目录已存在且内容不同；确认覆盖请加 --force")

    print_plan(built, applied=False)
    mf = write_dir(built, force=args.force)
    print(f"\n[apply] 已写入 {OUT}（run_id={mf['run_id']}）")
    ok = M.print_md5_table(M.load_lock(create=False), "apply 后：源文件相对基线")
    print(f"[apply] {'PASS' if ok else 'FAIL'}：合并只在 {M.HERE.name}/ 内落盘"
          f"{'' if ok else '，但源文件发生变化（异常）'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
