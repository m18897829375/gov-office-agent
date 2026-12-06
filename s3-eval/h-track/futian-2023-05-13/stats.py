"""复算福田听证一场会的数据卡。只读 record.md / report.md，不联网。"""

import json
import re
from pathlib import Path

HERE = Path(__file__).parent
REC = (HERE / "record.md").read_text(encoding="utf-8").split("-->", 1)[1].strip()
REP = (HERE / "report.md").read_text(encoding="utf-8").split("-->", 1)[1].strip()


def nows(s):
    return len(re.sub(r"\s", "", s))


def turns_of(text):
    """按 '角色：' 切轮次；'听证参加人（按…）：' 是名单段，单独记。"""
    out, cur = [], None
    for ln in [x.strip() for x in text.split("\n") if x.strip()]:
        if ln.startswith("听证参加人（按"):
            out.append(["名单", ln])
            cur = out[-1]
            continue
        m = re.match(r"^(听证参加人-[^：:]+|主持人|听证陈述人|书记员|听证员)[：:]\s*(.*)$", ln)
        if m:
            out.append([m.group(1), m.group(2)])
            cur = out[-1]
        elif cur:
            cur[1] += " " + ln
    return out


turns = turns_of(REC)
per = {}
for s, t in turns:
    per[s] = per.get(s, 0) + nows(t)

# 功能分段：陈述段 = "下面由我简要汇报" 那一轮；程序段 = 它之前的角色轮；讨论段 = 其余
si = next(i for i, (s, t) in enumerate(turns) if t.startswith("下面由我简要汇报"))
stmt = nows(turns[si][1])
proc = sum(nows(t) for s, t in turns[:si])
disc = nows(REC) - proc - stmt

# 报告分节
lines = [x.strip() for x in REP.split("\n") if x.strip()]
idx = [i for i, l in enumerate(lines) if re.match(r"^[一二三四]、", l)]
secs = {}
for k, i in enumerate(idx):
    j = idx[k + 1] if k + 1 < len(idx) else len(lines)
    secs[lines[i][:12]] = nows("\n".join(lines[i:j]))

m = re.search(r"（二）听证参加人主要意见建议(.*?)（三）", REP, re.S)
opinions = [nows(x) for x in re.findall(r"\n?\s*\d\.\s*(.+?)(?=\n?\s*\d\.|\Z)", m.group(1), re.S)]
m2 = re.search(r"（四）听证组意见(.*?)专此报告", REP, re.S)
conclusion = nows(m2.group(1))

data = {
    "record": {
        "chars": nows(REC),
        "paras": len([x for x in REC.split("\n") if x.strip()]),
        "turns": sum(1 for s, _ in turns if s != "名单"),
        "per_speaker": dict(sorted(per.items(), key=lambda kv: -kv[1])),
    },
    "segments": {"procedure": proc, "statement": stmt, "discussion": disc},
    "report": {"chars": nows(REP), "sections": secs, "opinions": opinions, "conclusion": conclusion},
    "ratios": {
        "record_over_report": round(nows(REC) / nows(REP), 2),
        "record_over_decision_gold": round(nows(REC) / (sum(opinions) + conclusion), 2),
        "decision_gold_over_report": round((sum(opinions) + conclusion) / nows(REP), 3),
    },
    "decision_gold_chars": sum(opinions) + conclusion,
}

print(json.dumps(data, ensure_ascii=False, indent=2))
