# -*- coding: utf-8 -*-
"""WP11「版本化合并就绪包」公共库。

铁律
----
1. **源文件永久只读**：本模块只读取下面 `SOURCES` 里登记的文件，从不写它们。
2. **产物只写 `_wp11_merge/`**：任何写操作前先 `assert_inside()`，越界直接抛错。
3. **基线锁**：`sources.lock.json` 记录合并前每个源的 md5/sha256/字节数。
   锁文件一旦生成就不再自动覆盖（`--relock` 才会重写），这样「原文件 md5 全程不变」
   才是可验证的事实，而不是自证。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
S3 = HERE.parent
LOCK_PATH = HERE / "sources.lock.json"

# 合并包版本（与评测集 v1.1 同步）
GEM_VERSION = "gem-1.1"
SET_VERSION = "1.1"
SET_SCHEMA = "s1-eval-set-v1.1"
RAG_GOLD_SCHEMA = "s1-rag-gold-v2"
PROPOSAL_SCHEMA = "s1-proposed-changes-1.1"
CORPUS_VERSION = "corpus-v1.1"

# 源的相对路径 → 角色（角色写进 manifest/报告，便于审计）
SOURCES: list[tuple[str, str]] = [
    ("_wp7_e198/eval-100/eval-100-set.jsonl", "eval-base-100（v1.1 的 base，逐字保留来源）"),
    ("_wp7_e198/eval-100/eval-100-manifest.json", "eval-base-100 构建清单（refusal_ids 5 条来源）"),
    ("_wp7_e198/unanswerable.jsonl", "拒答集 5 行（WP7 判定依据）"),
    ("_wp10_gold/eval-100-set-v2.jsonl", "金标 v2 候选（100 条，rebuilt 53 / needs 47）"),
    ("_wp10_gold/citation-evidence.jsonl", "金标 v2 逐条引用证据（123 行）"),
    ("_wp10_gold/gold_rebuild_check.py", "金标 v2 逐字命中复核脚本"),
    ("_wp10_index/corpus-additions.jsonl", "补语料 45 篇"),
    ("_wp10_index/index/_build_stats.json", "索引重建实测耗时（116 篇 2401 块 94.4s）"),
    ("_wp10_index/index/corpus-combined.jsonl", "既有合并语料视图（交叉校验用）"),
    ("_wp10_index/index/chunks-combined.jsonl", "既有合并切块（交叉校验用）"),
    ("_cache/s1kb/corpus.jsonl", "原语料 71 篇"),
    ("_cache/s1kb/chunks.jsonl", "原切块 2241 块"),
    ("_cache/s1kb/corpus_stats.json", "原语料规模统计"),
    ("s1-rag-gold.jsonl", "检索金标 53 条（rag gold v2 的 base）"),
    ("s1-eval-set-v1.jsonl", "正式评测集 v1（必须零改动）"),
    ("run_s1_rag_eval.py", "RAG 评测 loader/runner（必须零改动＝未激活）"),
    ("score_s1_eval_v2.py", "评分器（is_unans='不可' in sub，评分口径依赖）"),
    ("_wp10_index/build_index.py", "索引导入脚本（重建命令来源）"),
]

# 需要「逐字保留」的 base 文件 → 用在 verify 的字段逐字校验
WS = re.compile(r"[\s\u00a0\u3000\u200b\ufeff]+")

# 「参考文件」：脚本类，允许被并行任务修改（本包不写它们，但它们的漂移不代表本包越界）
REFERENCE_RELS = {
    "run_s1_rag_eval.py",
    "score_s1_eval_v2.py",
    "_wp10_index/build_index.py",
    "_wp10_gold/gold_rebuild_check.py",
}


def source_kind(rel: str) -> str:
    return "reference" if rel in REFERENCE_RELS else "frozen"


# ------------------------------------------------------------------ 基础工具
def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def md5_bytes(b: bytes) -> str:
    return hashlib.md5(b).hexdigest()


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def md5_file(p: Path) -> str:
    h = hashlib.md5()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_raw_lines(p: Path) -> list[str]:
    """按行切原始文本（行内字节原样，行尾 CR 去掉；丢空行与文件末尾空串）。

    本项目全部产物均为 CRLF（Windows 落盘），去掉行尾 CR 只影响行分隔符，
    行内字节一个都不动 —— 这样才能做到「base 行逐字节保留」。
    """
    txt = p.read_bytes().decode("utf-8")
    return [ln.rstrip("\r") for ln in txt.split("\n") if ln.strip()]


def read_jsonl(p: Path) -> list[dict]:
    return [json.loads(ln) for ln in read_raw_lines(p)]


def dump_line(obj) -> str:
    return json.dumps(obj, ensure_ascii=False)


def crlf(text: str) -> str:
    """统一 CRLF（本项目全部产物都是 Windows 落盘，md5 对照才成立）。"""
    return text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r\n")


def lines_bytes(lines: list[str]) -> bytes:
    """与 write_text 落盘完全一致的字节（用于可信哈希）。"""
    return crlf("\n".join(lines) + "\n").encode("utf-8")


def write_text(p: Path, text: str) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(crlf(text).encode("utf-8"))


def write_jsonl(p: Path, lines: list[str]) -> None:
    assert_inside(p)
    write_text(p, "\n".join(lines) + "\n")


def write_json(p: Path, obj) -> None:
    assert_inside(p)
    write_text(p, json.dumps(obj, ensure_ascii=False, indent=1) + "\n")


def assert_inside(p: Path, root: Path = None) -> Path:
    """任何写操作前调用：解析后的绝对路径必须落在允许的根目录内。"""
    root = (root or HERE).resolve()
    rp = Path(p).resolve()
    if root != rp and root not in rp.parents:
        raise SystemExit(f"[拒绝] 写路径越界：{rp} 不在 {root} 内")
    return rp


def flat(s: str) -> str:
    return WS.sub("", s or "")


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime())


def run_id() -> str:
    return f"{time.strftime('%Y%m%dT%H%M%S', time.localtime())}-{os.urandom(3).hex()}"


# ------------------------------------------------------------------ 基线锁
def build_lock() -> dict:
    rows = []
    for rel, role in SOURCES:
        p = S3 / rel
        if not p.exists():
            rows.append({"rel": rel, "role": role, "exists": False})
            continue
        b = p.read_bytes()
        rows.append({
            "rel": rel, "role": role, "exists": True,
            "bytes": len(b), "md5": md5_bytes(b), "sha256": sha256_bytes(b),
        })
    return {
        "schema": "wp11-sources-lock-1",
        "generated_at": now_iso(),
        "note": "合并前的只读源基线。锁生成后不再自动覆盖；--relock 才会重写（会破坏「原文件未变」的自证链，慎用）。",
        "n": len(rows),
        "sources": rows,
    }


def load_lock(create: bool = True) -> dict:
    if LOCK_PATH.exists():
        return json.loads(LOCK_PATH.read_text("utf-8"))
    if not create:
        return {}
    lock = build_lock()
    write_json(LOCK_PATH, lock)
    print(f"[lock] 已生成基线锁 {LOCK_PATH.name}（{lock['n']} 个源）")
    return lock


def md5_table(lock: dict) -> list[dict]:
    """逐源比对当前 md5 与基线。kind=frozen 的漂移是关键失败，reference 只算 INFO。"""
    rows = []
    for s in lock.get("sources", []):
        rel = s["rel"]
        kind = source_kind(rel)
        p = S3 / rel
        if not s.get("exists"):
            rows.append({"rel": rel, "kind": kind, "lock": "-", "now": "-",
                         "status": "基线时不存在", "fail": False})
            continue
        if not p.exists():
            rows.append({"rel": rel, "kind": kind, "lock": s["md5"], "now": "-",
                         "status": "已消失", "fail": True})
            continue
        cur = md5_file(p)
        same = cur == s["md5"]
        rows.append({"rel": rel, "kind": kind, "lock": s["md5"], "now": cur,
                     "status": "一致" if same else ("漂移(参考文件/外部编辑)" if kind == "reference"
                                                  else "不一致"),
                     "fail": (not same) and kind == "frozen"})
    return rows


def print_md5_table(lock: dict, title: str = "源文件 md5 校验") -> bool:
    rows = md5_table(lock)
    print(f"\n== {title} ==")
    w = max(len(r["rel"]) for r in rows)
    for r in rows:
        print(f"  {r['rel'].ljust(w)}  {r['lock']}  {r['now']}  {r['status']}")
    bad = [r for r in rows if r["fail"]]
    drift = [r for r in rows if r["kind"] == "reference" and r["status"].startswith("漂移")]
    print(f"  frozen 源 {sum(1 for r in rows if r['kind'] == 'frozen')} 个："
          f"{'全部与基线一致' if not bad else '有变化 ' + str([r['rel'] for r in bad])}")
    if drift:
        print(f"  reference 漂移 {len(drift)} 个（脚本类，非本包写入）：{[r['rel'] for r in drift]}")
    print(f"  结论：{'PASS' if not bad else 'FAIL'}")
    return not bad


def eprint(*a) -> None:
    print(*a, file=sys.stderr)
