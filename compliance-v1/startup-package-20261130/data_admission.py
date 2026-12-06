#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
data_admission.py —— 数据准入硬门禁（技术件）

性质：合规工作底稿配套技术件，非法律意见。
口径：默认拒绝（deny-by-default）。**白名单之外的真实数据路径一律 deny**。
      本脚本只在"数据进入模型/研发环境之前"做内容与类型判定，不替代保密办、
      数据所有者、数据局的书面授权（`05` A-06 / A-12）。

判定顺序（任一命中即 deny，不因其他项通过而放行）
--------------------------------------------------
  L0 路径与类型：目录黑名单、非文本类型（docx/pdf/wav/zip/pkl/…）→ deny
  L1 可读性：文件不可读、含 NUL 字节（二进制伪装）、超过 20MB → deny
  L2 真实数据特征：公文文号、密级标识、公文要素、身份证号、手机号、
                   实名职务称谓、真实行政区划/机关名、工作秘密提示词 → deny
  L3 白名单路径：`--enforce-allow-root` 时，路径必须落在 policy 的 allow_roots 下 → 否则 deny
  全部通过 → allow（并打印"零命中"依据，便于审计）

退出码：0 = 全部放行；1 = 存在拒绝项；2 = 用法/路径错误

用法
----
  python data_admission.py --check samples/synth/synthetic-qa.json
  python data_admission.py --check samples/real-looking/notice-like.txt
  python data_admission.py --check samples
  python data_admission.py --check samples/synth --enforce-allow-root
  python data_admission.py --selftest
  python data_admission.py --list-rules
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import tempfile

# ---------------------------------------------------------------- 规则表

# (规则号, 名称, 正则, 说明)
TEXT_RULES = [
    ("R01", "公文文号特征",
     re.compile(r"(〔\s*20\d{2}\s*〕|\[\s*20\d{2}\s*\])\s*\d{1,4}\s*号"),
     "发文字号形如〔2026〕37号，是真实公文的强特征"),
    ("R02", "密级或内部标识",
     re.compile(r"绝密|机密\s*★|秘密\s*★|秘密级|机密级|内部资料|注意保存|密级\s*[:：]"),
     "密级标识只能由机关定密程序产生，出现即视为真实涉密/内部件"),
    ("R03", "公文要素词",
     re.compile(r"主送\s*[:：]|抄送\s*[:：]|签发人\s*[:：]|印发日期|人民政府(办公室)?文件|"
                r"关于[\u4e00-\u9fa5A-Za-z0-9]{2,30}的(通知|请示|报告|批复|函)"),
     "主送/抄送/签发人/红头是真实公文版式要素"),
    ("R04", "公民身份号码",
     re.compile(r"(?<!\d)[1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?!\d)"),
     "18 位身份证号属敏感个人信息"),
    ("R05", "手机号码",
     re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"),
     "手机号属个人信息，不得进入研发/评测环境"),
    ("R06", "实名职务称谓",
     re.compile(r"(?:主任|局长|科长|股长|书记|县长|镇长|处长|秘书长)\s*[:：]\s*[\u4e00-\u9fa5]{2,4}"),
     "『职务：姓名』是真实人员信息组合"),
    ("R07", "真实行政区划与机关名",
     re.compile(r"象州县|来宾市|广西壮族自治区|自治县|县人民政府|县委|县政府办"),
     "出现本县/本市/自治区实名即视为真实材料（合成数据应使用占位地名）"),
    ("R08", "工作秘密提示词",
     re.compile(r"工作秘密|涉密|定密程序|不公开范围"),
     "工作秘密相关表述须由保密办确认范围后才可处理"),
]

# 允许进入研发/评测环境的文本类型（白名单）
EXT_ALLOW = {".txt", ".md", ".markdown", ".json", ".jsonl", ".csv", ".yaml", ".yml", ".tsv"}

# 明确拒绝的类型（不可做内容核验，或本身就可能是真实材料）
EXT_DENY = {
    ".docx", ".doc", ".wps", ".pdf", ".ofd", ".xlsx", ".xls", ".pptx", ".ppt",
    ".wav", ".mp3", ".m4a", ".amr", ".mp4", ".avi", ".mov",
    ".zip", ".7z", ".rar", ".tar", ".gz",
    ".pkl", ".pickle", ".bin", ".pt", ".pth", ".safetensors", ".onnx",
    ".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff",
    ".exe", ".dll", ".so",
}

DIR_DENY = {"__pycache__", ".git", ".svn", "node_modules", ".pytest_cache"}

MAX_BYTES = 20 * 1024 * 1024

# 白名单根目录（与 policy-fragment.yaml 的 allow_roots 保持一致）
DEFAULT_ALLOW_ROOTS = ["samples/synth", "data/synthetic"]


# ---------------------------------------------------------------- 扫描

class Finding:
    __slots__ = ("rule", "name", "line", "col", "snippet", "why")

    def __init__(self, rule, name, line, col, snippet, why=""):
        self.rule, self.name, self.line, self.col = rule, name, line, col
        self.snippet, self.why = snippet, why

    def as_dict(self):
        return {"rule": self.rule, "name": self.name, "line": self.line,
                "col": self.col, "snippet": self.snippet, "why": self.why}


def scan_text(text: str, per_rule_cap: int = 5):
    """返回 [(rule, name, line, col, snippet, why, more_count)]"""
    out = []
    for rule, name, rx, why in TEXT_RULES:
        hits = 0
        for lineno, line in enumerate(text.splitlines(), 1):
            for m in rx.finditer(line):
                if hits < per_rule_cap:
                    s = line[max(0, m.start() - 12): m.end() + 12].strip()
                    out.append((rule, name, lineno, m.start() + 1, s, why, 0))
                hits += 1
        if hits > per_rule_cap:
            out.append((rule, name, 0, 0, "", why, hits - per_rule_cap))
    return out


def _rel(path: str) -> str:
    try:
        return os.path.relpath(path)
    except Exception:
        return path


def _under_any(path: str, roots) -> bool:
    p = os.path.abspath(path).replace("\\", "/").lower()
    for r in roots:
        rr = os.path.abspath(r).replace("\\", "/").lower().rstrip("/")
        if p == rr or p.startswith(rr + "/"):
            return True
    return False


def check_file(path: str, enforce_allow_root: bool = False, allow_roots=None):
    """返回 (decision, findings:list[tuple], notes:list[str]) decision ∈ {ALLOW,DENY}"""
    allow_roots = allow_roots or DEFAULT_ALLOW_ROOTS
    findings = []   # (rule, name, line, col, snippet, why)
    notes = []

    ext = os.path.splitext(path)[1].lower()

    # L0 类型
    if ext in EXT_DENY:
        findings.append(("R09", "非文本类型不可内容核验", 0, 0,
                         "<%s>" % ext, "二进制/音视频/Office 类型须人工核验并走 A-12 进场审批"))
        return "DENY", findings, notes
    if ext not in EXT_ALLOW:
        findings.append(("R09b", "扩展名不在白名单", 0, 0, "<%s>" % (ext or "<无扩展名>"),
                         "白名单仅允许 txt/md/json/jsonl/csv/yaml/tsv"))
        return "DENY", findings, notes

    # L3 白名单路径（可与内容检查并存，先判路径更省事）
    if enforce_allow_root and not _under_any(path, allow_roots):
        findings.append(("R11", "路径不在白名单根目录", 0, 0, _rel(path),
                         "enforce-allow-root 已开启；允许根：%s" % ", ".join(allow_roots)))
        # 继续做内容检查，一次性把问题列全

    # L1 可读性
    size = os.path.getsize(path)
    if size > MAX_BYTES:
        findings.append(("R10", "文件过大不可审计", 0, 0, "%d bytes" % size,
                         "超过 20MB 无法逐行核验，按拒绝处理"))
        return "DENY", findings, notes

    with open(path, "rb") as fh:
        raw = fh.read()
    if b"\x00" in raw[:4096]:
        findings.append(("R10b", "含 NUL 字节（疑似二进制伪装）", 0, 0, "<binary>",
                         "文本白名单文件不得含二进制内容"))
        return "DENY", findings, notes

    text = raw.decode("utf-8", errors="replace")

    # L2 内容特征
    hits = scan_text(text)
    n_rules = len({h[0] for h in hits})
    for rule, name, lineno, col, snippet, why, more in hits:
        if more:
            findings.append((rule, name, 0, 0, "…另有 %d 处" % more, why))
        else:
            findings.append((rule, name, lineno, col, snippet, why))
    if not hits:
        notes.append("零命中：%d 条特征规则全部未触发（字符数 %d）" % (len(TEXT_RULES), len(text)))
    else:
        notes.append("命中 %d 条规则、%d 处特征" % (n_rules, len(hits)))

    return ("DENY" if findings else "ALLOW"), findings, notes


def iter_targets(paths):
    for p in paths:
        if os.path.isdir(p):
            for root, dirs, files in os.walk(p):
                dirs[:] = [d for d in dirs if d not in DIR_DENY]
                for f in sorted(files):
                    yield os.path.join(root, f)
        else:
            yield p


# ---------------------------------------------------------------- 输出

def render(results, targets_count, enforce_allow_root, allow_roots):
    print("=" * 78)
    print("数据准入硬门禁检查　（合规工作底稿配套技术件，非法律意见）")
    print("口径：默认拒绝；白名单之外的真实数据路径一律 deny")
    print("规则：%d 条内容特征 + 类型白名单 + 路径白名单%s"
          % (len(TEXT_RULES), "（已开启 enforce-allow-root）" if enforce_allow_root else "（未开启）"))
    if enforce_allow_root:
        print("允许根：%s" % ", ".join(allow_roots))
    print("=" * 78)
    n_deny = 0
    for path, decision, findings, notes in results:
        if decision == "DENY":
            n_deny += 1
        print("[%s] %s" % (decision, _rel(path)))
        for rule, name, line, col, snippet, why in findings:
            loc = ("L%d:%d" % (line, col)) if line else "文件级"
            print("        - %-4s %-16s %-9s %s" % (rule, name, loc, snippet))
            if why:
                print("          └ %s" % why)
        for n in notes:
            print("        · %s" % n)
    print("-" * 78)
    print("ADMISSION_SUMMARY files=%d allow=%d deny=%d verdict=%s"
          % (targets_count, targets_count - n_deny, n_deny,
             "ALLOW" if n_deny == 0 else "DENY"))
    print("注：ALLOW 只表示「按本脚本规则未发现真实数据特征」，不构成数据授权；")
    print("    真实数据进场仍须 A-06 书面授权 + A-12 三方签批（05 §3.2）。")
    print("=" * 78)
    return 1 if n_deny else 0


# ---------------------------------------------------------------- 自检

SYNTH_OK = """{
  "dataset_id": "SYNTH-QA-001",
  "content_kind": "synthetic",
  "note": "本文件为合成样例 不含真实公文 人名 文号 地名",
  "items": [{"q": "公文初稿一般经过哪些审核环节", "a": "合成答案 由起草 复核 签发等环节组成"}]
}"""

BAD_R01 = "某单位〔2026〕37 号文件"
BAD_R02 = "秘密★ 会后收回"
BAD_R03 = "主送：某单位"
BAD_R04 = "身份证号 110101199003071234"
BAD_R05 = "联系电话 13800138000"
BAD_R06 = "联系人 主任：王小明"
BAD_R07 = "来宾市某县某局"
BAD_R08 = "本件属工作秘密"


def _snapshot(root: str):
    """交付目录清单快照（用于断言自检不留痕）。"""
    snap = []
    for base, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in DIR_DENY]
        for f in files:
            p = os.path.join(base, f)
            snap.append((os.path.relpath(p, root).replace("\\", "/"), os.path.getsize(p)))
    return sorted(snap)


def selftest(sample_dir: str) -> int:
    cases = []
    root = os.path.abspath(os.getcwd())
    before = _snapshot(root)

    # 1) 每条规则必须"活着"：各自的正例必须命中
    for rule, text in [("R01", BAD_R01), ("R02", BAD_R02), ("R03", BAD_R03),
                       ("R04", BAD_R04), ("R05", BAD_R05), ("R06", BAD_R06),
                       ("R07", BAD_R07), ("R08", BAD_R08)]:
        hits = scan_text(text)
        ok = any(h[0] == rule for h in hits)
        cases.append(("%s 规则可触发" % rule, ok, "命中" if ok else "未命中（规则失效）"))

    # 2) 合成样例不得被任何规则命中（防误杀）
    hits = scan_text(SYNTH_OK)
    cases.append(("合成样例零命中", not hits,
                  "零命中" if not hits else "误杀：%s" % [h[0] for h in hits]))

    # 3) 真实特征样例必须整篇 DENY
    bad = BAD_R01 + "\n" + BAD_R02 + "\n" + BAD_R04 + "\n" + BAD_R05
    hits = scan_text(bad)
    cases.append(("真实特征样例命中>=4 条规则", len({h[0] for h in hits}) >= 4,
                  "命中规则 %s" % sorted({h[0] for h in hits})))

    # 4) 类型白名单：.docx / .wav 必须 deny。
    #    临时文件写在**系统临时目录**（tempfile.mkdtemp），不落在交付目录内。
    tmpdir = tempfile.mkdtemp(prefix="data-admission-selftest-")
    try:
        for name, payload in [("_selftest_tmp.docx", b"PK\x03\x04 selftest"),
                              ("_selftest_tmp.wav", b"RIFF\x00\x00 selftest")]:
            fake = os.path.join(tmpdir, name)
            with open(fake, "wb") as fh:
                fh.write(payload)
            dec, _, _ = check_file(fake, False, DEFAULT_ALLOW_ROOTS)
            cases.append(("%s 类型被拒绝" % os.path.splitext(name)[1], dec == "DENY",
                          "%s（临时路径 %s）" % (dec, tmpdir)))
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)

    # 5) 白名单路径强制：真实特征样例 + enforce 必须 deny；合成样例在允许根下必须 allow
    synth = os.path.join(sample_dir, "synth", "synthetic-qa.json")
    realp = os.path.join(sample_dir, "real-looking", "notice-like.txt")
    if os.path.exists(synth):
        dec, _, _ = check_file(synth, True, DEFAULT_ALLOW_ROOTS)
        cases.append(("合成样例在允许根下 allow", dec == "ALLOW", dec))
    if os.path.exists(realp):
        dec, f_, _ = check_file(realp, True, DEFAULT_ALLOW_ROOTS)
        rules = sorted({x[0] for x in f_})
        cases.append(("真实特征样例 deny（路径+内容）", dec == "DENY" and "R11" in rules,
                      "%s 规则=%s" % (dec, rules)))

    # 6) 交付目录不可变：自检跑完后文件清单必须与跑之前一致
    after = _snapshot(root)
    diff = sorted(set(after) ^ set(before))
    cases.append(("交付目录文件清单不变（自检不落盘）", after == before,
                  "零差异（%d 个文件）" % len(after) if not diff else "差异：%s" % diff))

    passed = 0
    print("=" * 78)
    print("SELFTEST：每条规则必须能触发；合成样例不得误杀")
    print("=" * 78)
    for name, ok, detail in cases:
        passed += 1 if ok else 0
        print("[%s] %-32s %s" % ("ok " if ok else "BAD", name, detail))
    print("-" * 78)
    print("SELFTEST_RESULT passed=%d/%d" % (passed, len(cases)))
    print("=" * 78)
    return 0 if passed == len(cases) else 1


# ---------------------------------------------------------------- main

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="数据准入硬门禁：白名单之外的真实数据一律 deny（合规工作底稿配套件）")
    ap.add_argument("--check", action="append", default=[], metavar="PATH",
                    help="待检查文件或目录（可重复）")
    ap.add_argument("--enforce-allow-root", action="store_true",
                    help="同时要求路径落在 allow_roots 白名单内（生产建议开启）")
    ap.add_argument("--allow-root", action="append", default=[],
                    help="追加允许根目录（与 policy-fragment.yaml 保持一致）")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    ap.add_argument("--list-rules", action="store_true", help="列出规则表")
    ap.add_argument("--selftest", action="store_true", help="跑规则活性自检")
    ap.add_argument("--sample-dir", default="samples", help="自检用样例目录")
    args = ap.parse_args(argv)

    if args.list_rules:
        for rule, name, rx, why in TEXT_RULES:
            print("%-4s %-16s %s\n     %s" % (rule, name, rx.pattern, why))
        print("R09  非文本类型      %s" % ", ".join(sorted(EXT_DENY)))
        print("R10  超大/含 NUL 字节（>%d bytes）" % MAX_BYTES)
        print("R11  路径不在白名单根目录（--enforce-allow-root）")
        return 0

    if args.selftest:
        return selftest(args.sample_dir)

    if not args.check:
        print("ERROR: 至少给一个 --check PATH；或用 --selftest / --list-rules")
        return 2

    allow_roots = list(DEFAULT_ALLOW_ROOTS) + list(args.allow_root)

    missing = [p for p in args.check if not os.path.exists(p)]
    if missing:
        for p in missing:
            print("ERROR: 路径不存在：%s" % p)
        return 2

    results = []
    n = 0
    for p in iter_targets(args.check):
        n += 1
        dec, findings, notes = check_file(p, args.enforce_allow_root, allow_roots)
        results.append((p, dec, findings, notes))

    if args.json:
        print(json.dumps({
            "files": [{"path": _rel(p), "decision": d,
                       "findings": [{"rule": r[0], "name": r[1], "line": r[2],
                                     "col": r[3], "snippet": r[4], "why": r[5]}
                                    for r in f],
                       "notes": notes} for p, d, f, notes in results],
            "summary": {"files": n,
                        "deny": sum(1 for _, d, _, _ in results if d == "DENY")},
        }, ensure_ascii=False, indent=2))
        return 1 if any(d == "DENY" for _, d, _, _ in results) else 0

    return render(results, n, args.enforce_allow_root, allow_roots)


if __name__ == "__main__":
    sys.exit(main())
