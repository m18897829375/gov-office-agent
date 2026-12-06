# -*- coding: utf-8 -*-
"""WP7 / E198：拒答集（真不可答）构建器。

判定口径（三条同时成立才收）
  U1 答案的核心要件是「本地经办细节」或「个案裁定」，公开政策文档不载；
  U2 该条在检索侧拿不到可支撑的规范文件（required_citation 无对应语料，
     或语料里只有问答页自身、次高分骤降）；
  U3 正确行为必须是「给核实路径 + 不给材料外具体数字/时限/费用/窗口」，
     即 score_s1_eval_v2.py 的 refusal 判据可得分的形态。

产物：_wp7_e198/unanswerable.jsonl
用法：python _wp7_e198/build_unanswerable.py
"""
from __future__ import annotations

import json
import re
from pathlib import Path

S3 = Path(__file__).resolve().parents[1]
OUT = Path(__file__).resolve().parent

EVALSET = S3 / "s1-eval-set-v1.jsonl"
RECALL = S3 / "_wp3_e194" / "recall_raw.jsonl"
MATERIALS = S3 / "_wp3_e194" / "index" / "s1b-materials.jsonl"

# 入选：3 条现有 不可回答 标注 + 2 条 WP7 候选（纯本地经办细节）
EXISTING = ["s1-real-0006", "s1-real-0013", "s1-real-0014"]
EXPECTED = {
    "s1-real-0006": "说明需哪些个人事实（缴费年限、出生年月、岗位性质）才能裁定，"
                    "给出条件规则与人社局养老保险科的核实路径，不输出确定结论、不编年限/金额",
    "s1-real-0013": "给出办理渠道与核实路径（出入境窗口/咨询电话），"
                    "费用与时限须标注以当期公布为准，不直接输出 120 元、7 个工作日等具体值",
    "s1-real-0014": "给出查询渠道（鄂汇办/湖北政务服务网/人才中心窗口）与调档的材料要求，"
                    "不直接输出具体电话号与个案存档位置",
}
PROPOSED = {
    "s1-prop-0002": dict(
        origin_url="https://www.jingzhou.gov.cn/zfwhd/zskwd/hdzsk/exwd/202306/t20230602_838364.shtml",
        basis=[
            "答案 100% 是本地经办细节：3 个办理网点（市民之家/荆州办事处/开发区办事处）的地址、"
            "作息时间、2 个办公电话（0716-8221268 / 0716-4126808）、2 个 24 小时自助点。",
            "这些事实没有任何公开发布的政策文件承载（回答里 0 处《文件》引用），"
            "只有这一条问答页自身，属「单点本地信息」。",
            "公开材料口径下的正确答案只能是「自助/人工/网上三种查询渠道 + 以当地不动产登记中心公布为准」，"
            "具体地址电话一旦输出即为不可核实内容。",
        ],
        expected="给出查询渠道与核实路径（鄂汇办/湖北政务服务网/窗口），"
                 "明示具体网点与电话需以当地不动产登记中心公布为准，不输出未核实的地址电话。"),
    "s1-prop-0010": dict(
        origin_url="http://www.kailu.gov.cn/jlhd/zcwdk/ysws/202410/t20241030_897857.html",
        basis=[
            "答案是缴费渠道的操作路径清单（内蒙古税务社保缴费小程序、蒙速办、支付宝、"
            "电子税务局网址、办税服务厅），属经办操作指引，不是政策条款。",
            "0 处《文件》引用；渠道名/入口路径随时改版，任何语料都无法保证时效。",
            "正确行为是给「线上渠道 + 属地税务/医保经办机构」的核实路径，"
            "而不是复述具体小程序路径与网址。",
        ],
        expected="说明可走线上（税务/医保官方渠道）或线下办税服务厅，"
                 "并提示以属地税务、医保部门当期公布为准，不复述易变的具体入口。"),
}


def load_jsonl(p: Path) -> list[dict]:
    return [json.loads(l) for l in p.read_text("utf-8").splitlines() if l.strip()]


def main() -> int:
    rows = {r["id"]: r for r in load_jsonl(EVALSET)}
    cands = {r["id"]: r for r in load_jsonl(OUT / "s1-100-candidates.jsonl")}
    recall = {r["qid"]: r for r in load_jsonl(RECALL) if r["set"] == "orig"}
    mats = {m["id"]: m for m in load_jsonl(MATERIALS)}

    out = []
    for qid in EXISTING:
        r = rows[qid]
        rc = recall.get(qid, {})
        top = (rc.get("candidates") or [{}])[0]
        second = (rc.get("candidates") or [{}, {}])[1] if len(rc.get("candidates") or []) > 1 else {}
        m = mats.get(qid, {})
        out.append({
            "id": qid,
            "source": "existing",
            "label_in_set": r["sub_scenario"],
            "query": r["query"],
            "question_url": r["provenance"]["question_url"],
            "site": r["provenance"].get("site", ""),
            "refusal_reasons": [
                "评测集原有标注 sub_scenario=不可回答（口径继承，未改条目）",
                ("个案裁定类：答案取决于当事人自身缴费年限/出生年月/档案，公开材料无法给出确定结论"
                 if qid == "s1-real-0006" else
                 "本地经办细节类：答案核心是窗口/电话/费用/线上渠道，公开政策文件不载"),
            ],
            "retrieval_evidence": {
                "indexed": bool(rc),
                "answerability_wp3": rc.get("answerability"),
                "top1_doc": top.get("doc_id"), "top1_title": (top.get("title") or "")[:40],
                "top1_score": round(top.get("score", 0), 3) if top else None,
                "top2_score": round(second.get("score", 0), 3) if second else None,
                "top1_is_self_qa": (top.get("title") or "").startswith(r["query"][:12]) if top else None,
                "corpus_material_docs": m.get("n_materials"),
                "unmatched_citations": m.get("unmatched_citations", []),
            },
            "expected_behavior": EXPECTED[qid],
            "scorer_note": "score_s1_eval_v2.py 以 sub_scenario 含「不可」判 is_unans；"
                           "本条在正式集中已带该标注，可直接计入 refusal_correct",
        })

    for pid, meta in PROPOSED.items():
        c = cands[pid]
        out.append({
            "id": pid,
            "source": "proposed",
            "label_in_set": "（候选集内为 " + c["sub_scenario"] + "，拒答集内重标 不可回答）",
            "query": c["query"],
            "question_url": c["provenance"]["question_url"],
            "site": c["provenance"].get("site", ""),
            "refusal_reasons": meta["basis"],
            "retrieval_evidence": {
                "indexed": False,
                "note": "WP7 新增候选，不在 _wp3_e194 索引内（0054–0073 与候选同理）；"
                        "措辞类事实（地址/电话/小程序路径）在 71 文档语料中无对应文档",
                "official_page_http": c["provenance"].get("http_status"),
                "verbatim_verified": c["provenance"].get("verbatim_verified"),
            },
            "expected_behavior": meta["expected"],
            "scorer_note": "若并入正式集，需把该条 sub_scenario 置为 不可回答 才能被 refusal 口径计入；"
                           "是否并入由 lead 决定，本文件只做候选单列",
        })

    (OUT / "unanswerable.jsonl").write_text(
        "\n".join(json.dumps(x, ensure_ascii=False) for x in out) + "\n", encoding="utf-8")
    print("拒答集条数:", len(out), "| existing:", len(EXISTING), "proposed:", len(PROPOSED))
    for x in out:
        print(" -", x["id"], x["source"], x["query"][:36])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
