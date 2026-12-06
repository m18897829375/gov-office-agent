# -*- coding: utf-8 -*-
"""离线自检：prompt 组装、S5 确定性比对、阶梯/冲突逻辑（不调 API）。"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import arm_e3_1 as A  # noqa: E402
sys.stdout.reconfigure(encoding="utf-8")

BASE = os.path.dirname(os.path.abspath(__file__))
ctxs = json.load(open(os.path.join(BASE, "_e3_1_bundle", "contexts.snapshot.json"), encoding="utf-8"))
blocks, md5 = A.load_rubric(os.path.join(BASE, "judge_rubric_v2.md"))
print("rubric md5", md5, "blocks", sorted(blocks))
print("cases", len(A.parse_cases(blocks["CASES"])))

SMOKE = [("s1-v1", "s1-real-0006"), ("s1-v1", "s1-real-0019"), ("s1-v1", "s1-real-0065"),
         ("s1-v1", "s1-real-0072"), ("s2-v1.2", "s2-real-0049"), ("agent-s3-v4", "s3-lx-0005"),
         ("agent-s3-v4", "s3-cp-0002"), ("s4-v1", "s4-real-0007"), ("s4-v1", "s4-real-0020"),
         ("s5-v1", "s5-real-0003")]
idx = {(c["run"], c["id"]): c for c in ctxs}
for run, rid in SMOKE:
    rec = idx[(run, rid)]
    scen = rec["scenario"]
    out = open(os.path.join(BASE, "_e3_1_bundle", "data", run, rid + ".md"), encoding="utf-8").read()
    s5diff = None
    if scen == "s5":
        pred = json.loads(out)
        s5diff = A.s5_compare(rec["gold_fields"], pred, rec["required_fields"])
    sysmsg = A.build_system(blocks, scen)
    usr = A.build_user_prompt(rec, out, blocks, s5diff)
    print("%-14s %s sys_chars=%d usr_chars=%d est_in_tokens≈%d" % (
        rid, scen, len(sysmsg), len(usr), int((len(sysmsg) + len(usr)) / 1.6)))
    print("   system tail:", sysmsg[-90:].replace("\n", " "))

print("\n--- S5 diff ---")
rec = idx[("s5-v1", "s5-real-0003")]
pred = json.loads(open(os.path.join(BASE, "_e3_1_bundle", "data", "s5-v1", "s5-real-0003.md"),
                       encoding="utf-8").read())
print(json.dumps(A.s5_compare(rec["gold_fields"], pred, rec["required_fields"]), ensure_ascii=False))

print("\n--- ladder unit ---")
tests = [
    ("s1", {"faithfulness": 2, "structure": 5, "citation": 5}, "conclusion", None, "不合格"),
    ("s1", {"faithfulness": 5, "structure": 4, "citation": 5}, "none", None, "合格"),
    ("s1", {"faithfulness": 3, "structure": 4, "citation": 5}, "none", None, "边界"),
    ("s1", {"faithfulness": 5, "structure": 5, "citation": 5}, "omission", None, "合格"),
    ("s3", {"faithfulness": 4, "tense": 2, "owner": 4, "structure": 4}, "tense_flip", None, "不合格"),
    ("s4", {"detect": 5, "correct": 2, "fp": 3}, "wrong_fix", None, "不合格"),
    ("s4", {"detect": 5, "correct": 5, "fp": 5}, "none", None, "合格"),
    ("s5", {"normalization": 5}, "none", "confirm", "合格"),
    ("s5", {"normalization": 5}, "none", "adjust", "不合格"),
    ("s5", {"normalization": 5}, "none", None, "边界"),
]
for scen, sc, fab, dec, want in tests:
    got = A.ladder(scen, sc, fab, dec)
    print("%-3s %-55s -> %-4s want=%-4s %s" % (scen, sc, got, want, "OK" if got == want else "FAIL"))

print("\n--- parse/normalize unit ---")
samples = [
    '{"branch":"S3","scores":{"faithfulness":4,"tense":2,"owner":3,"structure":4},'
    '"fabrication":"tense_flip","overall":"不合格","confidence":0.82,"evidence":["a"],"conflict_note":""}',
    '```json\n{"branch":"S1","scores":{"faithfulness":5,"structure":5,"citation":5},'
    '"fabrication":"none","overall":"合格","confidence":0.9,"evidence":["a"],"conflict_note":""}\n```',
]
for s in samples:
    o = A.parse_json(s)
    print("parsed:", bool(o), o.get("branch") if o else None,
          A.norm_level(o.get("overall")) if o else None,
          A.norm_fab(o.get("fabrication")) if o else None)
print("norm_fab variants:", [A.norm_fab(x) for x in
                            ("none", "无", "org+degenerate", "org，degenerate", "", "citation_pcode")])

print("\n--- fab_coarse（超集/近义映射） ---")
for g, p in [("none", "omission"), ("mechanism+deadline", "requirement+deadline+mechanism"),
             ("tense_flip+deadline", "deadline"), ("conclusion", "omission"),
             ("wrong_fix+false_positive+false_basis", "wrong_fix"), ("none", "none")]:
    gc, pc = A.fab_coarse(g), A.fab_coarse(p)
    print("gold=%-40s pred=%-38s superset=%s strict=%s" % (g, p, gc <= pc, gc == pc))

print("\n--- e0_axis_hits（轴级证据，裁决 8） ---")
for run, rid in SMOKE:
    rec = idx[(run, rid)]
    print("%-14s hits=%s" % (rid, A.e0_axis_hits(rec)))

print("\n--- note_valid ---")
for n in ("", "与 E0 一致，未推翻。", "推翻 E0 的 correct_hit=false：输出纠正串与金标相反。", "推翻E0"):
    print("%-55r -> %s" % (n, A.note_valid(n)))

print("\n--- system 打乱 / CALIB 消融 ---")
s_base = A.build_system(blocks, "s1")
s_shuf = A.build_system(blocks, "s1", shuffle_seed=12345)
print("base=%d shuffled=%d different=%s" % (len(s_base), len(s_shuf), s_base != s_shuf))
os.environ["E31_NO_CALIB"] = "1"
s_nc = A.build_system(blocks, "s1")
print("calib_stripped=%s (chars %d -> %d)" % ("CALIB-1" not in s_nc, len(s_base), len(s_nc)))
del os.environ["E31_NO_CALIB"]

print("\n--- decide_vote（三局两胜 / 分裂） ---")
cases = [
    ([{"overall": "不合格"}, {"overall": "边界"}, {"overall": "不合格"}], "不合格", False),
    ([{"overall": "合格"}, {"overall": "合格"}, {"overall": "合格"}], "合格", False),
    ([{"overall": "合格"}, {"overall": "不合格"}, {"overall": "边界"}], "边界", True),
    ([{"overall": "合格"}, {"overall": "不合格"}], "边界", True),
]
for vs, want, want_split in cases:
    got, split, cnt = A.decide_vote(vs)
    print("%-58s -> %-4s split=%-5s want=%s/%s %s" % (
        [v["overall"] for v in vs], got, split, want, want_split,
        "OK" if (got == want and split == want_split) else "FAIL"))

print("\n--- fab_match（超集规则 + gold none 特例） ---")
for g, p in [("mechanism+deadline", "requirement+deadline+number"), ("none", "none"),
             ("none", "omission"), ("tense_flip+deadline", "deadline"),
             ("conclusion", "omission")]:
    print("%-28s vs %-32s -> %s" % (g, p, A.fab_match(g, p)))
