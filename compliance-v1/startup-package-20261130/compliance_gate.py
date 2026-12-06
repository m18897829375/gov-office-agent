#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
compliance_gate.py —— `06-合规差距与整改计划.md` 第 5 节 8 条 Go/No-Go 门禁的可执行化实现

性质：合规工作底稿配套技术件，非法律意见。本脚本只做**门禁结构与状态的一致性检查**，
      不产生任何"已满足/已通过"的事实认定——状态列写什么，脚本就只校验什么。

两种模式
--------
1) 默认模式（check-machinery，缺项即 FAIL）
   校验 8 条门禁是否**齐全、可执行、无占位**：
     - 8 个门禁编号 G1–G8 全部存在且无重复、无未知编号
     - 每条门禁都有 责任人 / 判定规则 / 证据要求 / 合法状态值
     - 状态值写 PASS 时，证据链接不得为空、不得是占位符
   本模式 GREEN ≠ 合规通过，只表示"门禁清单本身可用、不能糊过去"。
   删除任意一条门禁、任意一个必填字段 → exit 1。

2) `--require-pass`（上线放行模式，fail-closed）
   8 条门禁状态**全部** PASS 才给 GREEN / exit 0；否则 NO-GO / exit 1。
   这是写进 CI 与上线检查单的那一条命令。

退出码：0 = 通过；1 = 门禁不通过（缺项/红项）；2 = 输入错误（文件/表头不可用）

用法
----
  python compliance_gate.py --tracker tracker.csv
  python compliance_gate.py --tracker tracker.csv --require-pass
  python compliance_gate.py --tracker tracker.csv --selftest
  python compliance_gate.py --tracker tracker.json --require-pass
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
import sys

# ---------------------------------------------------------------- 常量

GATE_IDS = ["G%d" % i for i in range(1, 9)]

REQUIRED_COLUMNS = [
    "编号", "类型", "项目", "周次", "责任人", "检查人",
    "判定规则", "证据要求", "状态", "证据链接",
]

STATUS_PASS = {"PASS", "GREEN", "通过", "绿", "OK"}

STATUS_KNOWN = STATUS_PASS | {
    "OPEN", "TODO", "PENDING", "IN_PROGRESS", "DOING",
    "BLOCKED", "RED", "红", "未开始", "进行中", "阻塞", "待办",
}

# 门禁明确不允许"不适用"——如确不适用，须合规负责人书面说明后改为 PASS 或保持 OPEN，
# 并在 阻塞 列写明依据。把这些词单列为非法值，避免用"不适用"绕门禁。
STATUS_ILLEGAL_FOR_GATE = {"NA", "N/A", "N／A", "不适用", "–", "-", "—", ""}

PLACEHOLDER_TOKENS = [
    "待填", "待定", "待补", "待指定", "todo", "tbd", "xxx", "占位", "示例",
    "【】", "（）", "( )", "__",
]

GATE_TYPE_TOKENS = {"GATE", "门禁", "GATE_"}


# ---------------------------------------------------------------- 工具

def _norm(s: str) -> str:
    return (s or "").strip()


def _is_placeholder(s: str) -> bool:
    low = _norm(s).lower()
    if not low:
        return True
    return any(tok in low for tok in PLACEHOLDER_TOKENS)


def _status_norm(s: str) -> str:
    return _norm(s).upper().replace("　", "")


def _w(s: str) -> int:
    """近似显示宽度：CJK 全角算 2 列，用于对齐表格。"""
    import unicodedata
    return sum(2 if unicodedata.east_asian_width(c) in ("W", "F") else 1 for c in s)


def _pad(s: str, width: int) -> str:
    s = _norm(s)
    n = width - _w(s)
    return s + (" " * n if n > 0 else " ")


class Report:
    def __init__(self) -> None:
        self.problems: list[str] = []
        self.gate_lines: list[str] = []
        self.n_complete = 0
        self.n_pass = 0
        self.gate_status: dict[str, str] = {}

    @property
    def ok(self) -> bool:
        return not self.problems

    def add(self, msg: str) -> None:
        self.problems.append(msg)


# ---------------------------------------------------------------- 读取

def load_tracker(path: str):
    """返回 (columns, rows)。CSV 与 JSON 两种输入。"""
    if not os.path.exists(path):
        raise FileNotFoundError(path)

    if path.lower().endswith(".json"):
        with open(path, "r", encoding="utf-8-sig") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            rows_raw = data.get("gates") or data.get("rows") or []
        elif isinstance(data, list):
            rows_raw = data
        else:
            raise ValueError("JSON 顶层应为对象{gate:[...]}或数组")
        rows = [{str(k): ("" if v is None else str(v)) for k, v in r.items()} for r in rows_raw]
        columns = REQUIRED_COLUMNS[:]
        for r in rows:
            for k in r:
                if k not in columns:
                    columns.append(k)
        return columns, rows

    # CSV：先按文本读，允许 Excel 导出的 BOM
    with open(path, "r", encoding="utf-8-sig", newline="") as fh:
        text = fh.read()
    reader = csv.reader(io.StringIO(text))
    raw = list(reader)
    if not raw:
        return [], []
    columns = [_norm(c) for c in raw[0]]
    rows = []
    for line in raw[1:]:
        if not any(_norm(c) for c in line):
            continue  # 跳过空行
        rows.append({columns[i]: (line[i] if i < len(line) else "") for i in range(len(columns))})
    return columns, rows


def gate_rows(rows):
    """筛出类型=GATE 的行，以及编号形如 Gx 的行。"""
    out = []
    for r in rows:
        typ = _norm(r.get("类型", "")).upper()
        gid = _norm(r.get("编号", "")).upper()
        if typ in GATE_TYPE_TOKENS or (gid.startswith("G") and gid[1:].isdigit()):
            out.append(r)
    return out


# ---------------------------------------------------------------- 核心检查

def check(columns, rows, require_pass: bool = False,
          verify_evidence_files: bool = False) -> Report:
    rep = Report()

    # 1) 表头完整性
    missing_cols = [c for c in REQUIRED_COLUMNS if c not in columns]
    for c in missing_cols:
        rep.add("表头缺列：[%s]（缺列后本列所有约束失效，按 FAIL 处理）" % c)
    if missing_cols:
        return rep

    # 2) 全表编号不得重复
    seen: dict[str, int] = {}
    for r in rows:
        gid = _norm(r.get("编号", "")).upper()
        if gid:
            seen[gid] = seen.get(gid, 0) + 1
    for gid, n in sorted(seen.items()):
        if n > 1:
            rep.add("编号重复：%s 出现 %d 次（重复行会让「删一项」的校验失效）" % (gid, n))

    grs = gate_rows(rows)

    # 3) 未知门禁编号
    found_ids = []
    for r in grs:
        gid = _norm(r.get("编号", "")).upper()
        found_ids.append(gid)
        if gid not in GATE_IDS:
            rep.add("未知门禁编号：%s（合法编号仅 G1–G8；改名会同时造成缺项）" % (gid or "<空>"))

    # 4) 缺项：8 条必须全在
    for gid in GATE_IDS:
        if gid not in found_ids:
            rep.add("缺项：门禁 %s 未在 tracker 中出现" % gid)

    # 5) 逐条门禁字段校验
    by_id: dict[str, dict] = {}
    for r in grs:
        gid = _norm(r.get("编号", "")).upper()
        if gid in GATE_IDS and gid not in by_id:
            by_id[gid] = r

    for gid in GATE_IDS:
        r = by_id.get(gid)
        if r is None:
            continue
        name = _norm(r.get("项目", ""))
        owner = _norm(r.get("责任人", ""))
        checker = _norm(r.get("检查人", ""))
        rule = _norm(r.get("判定规则", ""))
        ev_req = _norm(r.get("证据要求", ""))
        ev_link = _norm(r.get("证据链接", ""))
        st_raw = _norm(r.get("状态", ""))
        st = _status_norm(st_raw)

        local: list[str] = []

        if not owner:
            local.append("责任人为空")
        elif _is_placeholder(owner):
            local.append("责任人仍是占位符（%s）" % owner)

        # 责任人 ≠ 检查人：同一角色即构成自检，门禁失去意义（05 §2 分工原则）
        if not checker:
            local.append("检查人为空（责任人不得自检）")
        elif _is_placeholder(checker):
            local.append("检查人仍是占位符（%s）" % checker)
        elif checker == owner:
            local.append("责任人=检查人（%s）：构成自检，须换上一级或跨职能角色" % checker)

        if not rule:
            local.append("判定规则为空")
        elif _is_placeholder(rule):
            local.append("判定规则仍是占位符（%s）" % rule)
        elif len(rule) < 10:
            local.append("判定规则过短（%d 字），无法据此判定绿/红" % len(rule))

        if not ev_req:
            local.append("证据要求为空")
        elif _is_placeholder(ev_req):
            local.append("证据要求仍是占位符（%s）" % ev_req)

        if st in STATUS_ILLEGAL_FOR_GATE:
            local.append("状态值非法/为空（%r）：门禁不允许「不适用」或空白" % st_raw)
        elif st not in STATUS_KNOWN:
            local.append("状态值不在枚举内（%r）：合法值 PASS/OPEN/IN_PROGRESS/BLOCKED/RED" % st_raw)

        if st in STATUS_PASS:
            rep.n_pass += 1
            if not ev_link:
                local.append("状态 PASS 但证据链接为空（不得无证据判绿）")
            elif _is_placeholder(ev_link):
                local.append("状态 PASS 但证据链接是占位符（%s）" % ev_link)
            elif verify_evidence_files and ev_link.lower().startswith("file:"):
                p = ev_link.split(":", 1)[1].strip()
                if not os.path.exists(p):
                    local.append("状态 PASS 但证据文件不存在（%s）" % p)

        rep.gate_status[gid] = st_raw or "<空>"
        if not local:
            rep.n_complete += 1
            rep.gate_lines.append("[ OK ] %s %s 状态=%s 责任人=%s 检查人=%s"
                                  % (gid, _pad(name, 40), _pad(st_raw, 12), owner, checker))
        else:
            for m in local:
                rep.add("%s %s：%s" % (gid, name, m))
            rep.gate_lines.append("[FAIL] %s %s 状态=%s 责任人=%s 检查人=%s %s"
                                  % (gid, _pad(name, 40), _pad(st_raw, 12), owner, checker,
                                     "；".join(local)))

    # 6) 放行模式
    if require_pass:
        for gid in GATE_IDS:
            st = _status_norm(by_id.get(gid, {}).get("状态", "")) if gid in by_id else ""
            if st not in STATUS_PASS:
                rep.add("NO-GO：门禁 %s 当前状态为 %r，未达 PASS" % (gid, st or "<缺>"))

    return rep


# ---------------------------------------------------------------- 输出

def render(rep: Report, path: str, require_pass: bool, columns, rows) -> None:
    mode = "require-pass（上线放行）" if require_pass else "check-machinery（门禁清单可执行性）"
    print("=" * 78)
    print("合规 Go/No-Go 门禁检查　（合规工作底稿配套技术件，非法律意见）")
    print("依据：06-合规差距与整改计划.md 第 5 节 8 条门禁")
    print("输入：%s（%d 行，其中门禁行 %d）" % (path, len(rows), len(gate_rows(rows))))
    print("模式：%s" % mode)
    print("=" * 78)
    for line in rep.gate_lines:
        print(line)
    if rep.problems:
        print("-" * 78)
        print("问题明细（%d）：" % len(rep.problems))
        for i, p in enumerate(rep.problems, 1):
            print("  %2d. %s" % (i, p))
    print("-" * 78)
    verdict = "GREEN" if rep.ok else ("NO-GO" if require_pass else "FAIL")
    print("GATE_SUMMARY complete=%d/8 pass=%d/8 problems=%d mode=%s verdict=%s"
          % (rep.n_complete, rep.n_pass, len(rep.problems),
             "require-pass" if require_pass else "check", verdict))
    if not require_pass:
        print("注：本模式 GREEN 仅表示「8 条门禁定义完整可执行」，**不是** 合规结论；")
        print("    上线放行请用 --require-pass（8 条全 PASS 才 exit 0）。")
    else:
        print("注：门禁全部 PASS 也只代表「材料齐、路径清」，不代表主管部门已批准；")
        print("    书面意见以保密办/网信办/数据局/公安出具的正式文件为准。")
    print("=" * 78)


# ---------------------------------------------------------------- 自检（非空转证明）

def _copy_rows(rows):
    return [dict(r) for r in rows]


def _set(rows, gid, key, val):
    for r in rows:
        if _norm(r.get("编号", "")).upper() == gid:
            r[key] = val
            return True
    return False


def _owner(rows, gid):
    for r in rows:
        if _norm(r.get("编号", "")).upper() == gid:
            return _norm(r.get("责任人", ""))
    return ""


def _del(rows, gid):
    before = len(rows)
    rows[:] = [r for r in rows if _norm(r.get("编号", "")).upper() != gid]
    return len(rows) < before


def _dup(rows, gid):
    for r in rows:
        if _norm(r.get("编号", "")).upper() == gid:
            rows.append(dict(r))
            return True
    return False


def selftest(path: str) -> int:
    columns, rows = load_tracker(path)

    cases = []  # (名称, mutate(rows, columns)->(rows,columns), 期望ok, require_pass)

    def mk(name, fn, expect_ok, rp=False):
        cases.append((name, fn, expect_ok, rp))

    mk("baseline 原样（完整性）", lambda r, c: (r, c), True)
    mk("删掉门禁 G1", lambda r, c: (_del(r, "G1"), (r, c))[1], False)
    mk("删掉门禁 G8", lambda r, c: (_del(r, "G8"), (r, c))[1], False)
    mk("G3 改名 G33（未知编号+缺项）", lambda r, c: (_set(r, "G3", "编号", "G33"), (r, c))[1], False)
    mk("复制一行 G6（重复编号）", lambda r, c: (_dup(r, "G6"), (r, c))[1], False)
    mk("G2 责任人留空", lambda r, c: (_set(r, "G2", "责任人", ""), (r, c))[1], False)
    mk("G5 判定规则留空", lambda r, c: (_set(r, "G5", "判定规则", ""), (r, c))[1], False)
    mk("G7 判定规则写占位符 待填", lambda r, c: (_set(r, "G7", "判定规则", "〔待填：判定规则〕"), (r, c))[1], False)
    mk("G4 证据要求留空", lambda r, c: (_set(r, "G4", "证据要求", ""), (r, c))[1], False)
    mk("G2 状态写非法值 差不多", lambda r, c: (_set(r, "G2", "状态", "差不多"), (r, c))[1], False)
    mk("G1 状态 PASS 但证据链接为空", lambda r, c: (_set(r, "G1", "状态", "PASS") and _set(r, "G1", "证据链接", ""), (r, c))[1], False)
    mk("G1 状态 PASS 但证据链接是占位符", lambda r, c: (_set(r, "G1", "状态", "PASS") and _set(r, "G1", "证据链接", "〔待填：保密办函复文号〕"), (r, c))[1], False)
    mk("G6 状态写 不适用（绕过门禁）", lambda r, c: (_set(r, "G6", "状态", "不适用"), (r, c))[1], False)
    mk("G4 责任人=检查人（自检）", lambda r, c: (_set(r, "G4", "检查人", _owner(r, "G4")), (r, c))[1], False)
    mk("G2 检查人留空", lambda r, c: (_set(r, "G2", "检查人", ""), (r, c))[1], False)
    mk("删掉 检查人 列", lambda r, c: (r, [x for x in c if x != "检查人"]), False)
    mk("删掉 状态 列", lambda r, c: (r, [x for x in c if x != "状态"]), False)
    mk("只剩表头，无门禁行", lambda r, c: ([], c), False)
    mk("require-pass：全 OPEN（当前真实态，应 NO-GO）", lambda r, c: (r, c), False, True)

    def _all_pass(r, c):
        for i in GATE_IDS:
            _set(r, i, "状态", "PASS")
            _set(r, i, "证据链接", "HF-2026-0%s 书面意见扫描件 归档号 A-%s" % (i[1], i[1]))
        return r, c
    mk("require-pass：8 条全 PASS（放行路径应通过）", _all_pass, True, True)

    passed = 0
    print("=" * 78)
    print("SELFTEST：非空转证明——每删/改一处，检查器必须变红")
    print("样本：%s" % path)
    print("=" * 78)
    for name, fn, expect_ok, rp in cases:
        r2, c2 = _copy_rows(rows), list(columns)
        try:
            r2, c2 = fn(r2, c2)
        except Exception as exc:  # 变异失败也算自检不通过
            print("[BAD ] %-42s 变异抛异常: %s" % (name, exc))
            continue
        rep = check(c2, r2, require_pass=rp)
        actual_ok = rep.ok
        good = (actual_ok == expect_ok)
        passed += 1 if good else 0
        print("[%s] %-42s 期望=%-4s 实际=%-4s %s"
              % ("ok " if good else "BAD", name,
                 "GREEN" if expect_ok else "FAIL",
                 "GREEN" if actual_ok else "FAIL",
                 "" if good else ("问题数=%d" % len(rep.problems))))
    total = len(cases)
    print("-" * 78)
    print("SELFTEST_RESULT passed=%d/%d" % (passed, total))
    print("=" * 78)
    return 0 if passed == total else 1


# ---------------------------------------------------------------- main

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="06 §5 八条 Go/No-Go 门禁的可执行检查器（合规工作底稿配套件，非法律意见）")
    ap.add_argument("--tracker", required=True, help="tracker CSV 或 JSON 路径")
    ap.add_argument("--require-pass", action="store_true",
                    help="上线放行模式：8 条门禁状态全 PASS 才 exit 0")
    ap.add_argument("--verify-evidence-files", action="store_true",
                    help="证据链接若写 file:<路径>，该文件必须存在")
    ap.add_argument("--selftest", action="store_true", help="跑非空转自检（变异测试）")
    ap.add_argument("--quiet", action="store_true", help="只打印 SUMMARY 行")
    args = ap.parse_args(argv)

    try:
        columns, rows = load_tracker(args.tracker)
    except FileNotFoundError:
        print("ERROR: 找不到 tracker 文件：%s" % args.tracker)
        return 2
    except Exception as exc:
        print("ERROR: 读取失败：%s" % exc)
        return 2

    if not columns:
        print("ERROR: 文件为空或没有表头：%s" % args.tracker)
        return 2

    if args.selftest:
        return selftest(args.tracker)

    rep = check(columns, rows,
                require_pass=args.require_pass,
                verify_evidence_files=args.verify_evidence_files)
    if not args.quiet:
        render(rep, args.tracker, args.require_pass, columns, rows)
    else:
        print("GATE_SUMMARY complete=%d/8 pass=%d/8 problems=%d verdict=%s"
              % (rep.n_complete, rep.n_pass, len(rep.problems),
                 ("GREEN" if rep.ok else "NO-GO")))
    return 0 if rep.ok else 1


if __name__ == "__main__":
    sys.exit(main())
