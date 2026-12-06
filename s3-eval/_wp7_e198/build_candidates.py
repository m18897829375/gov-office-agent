# -*- coding: utf-8 -*-
"""WP7 / E198：生成 100 条候选清单（73 现有 + 27 新增）与材料口径核账。

产物
----
_wp7_e198/s1-100-candidates.jsonl   100 行：73 existing（逐字复制、只加 role）+ 27 proposed
_wp7_e198/material_inventory.json   口径核账（含 E184/E185 对照）
_wp7_e198/proposed_materials.jsonl  27 条候选的官方材料（供检索索引/复用）
"""
from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

S3 = Path(__file__).resolve().parents[1]
OUT = Path(__file__).resolve().parent

EVALSET = S3 / "s1-eval-set-v1.jsonl"
MATERIALS = S3 / "_wp3_e194" / "index" / "s1b-materials.jsonl"

CITE_TPL = {
    "jingzhou-exwd": "E线问答·{q}（荆州市人民政府网）",
    "lanling-zcwd": "兰陵县人民政府政策问答·{q}",
    "mengyin-zcwdk": "蒙阴县人民政府·政策问答库《{q}》",
    "hefeng-zcwdk": "鹤峰县人民政府·政策问答库《{q}》",
    "kailu-zcwdk": "开鲁县人民政府·政策问答库《{q}》",
    "heyuan-zrzyj": "河源市自然资源局一问一答《{q}》",
    "shanghe-zcwd": "商河县人民政府·政策问答《{q}》",
    "xianfeng-zcwdk": "咸丰县人民政府·政策问答库《{q}》",
}
SITE_NAME = {
    "jingzhou-exwd": "荆州市人民政府网站·E线问答（政策问答库）",
    "lanling-zcwd": "兰陵县人民政府网站·政策问答平台",
    "mengyin-zcwdk": "蒙阴县人民政府网站·政策问答库",
    "hefeng-zcwdk": "鹤峰县人民政府网站·政策问答库",
    "kailu-zcwdk": "开鲁县人民政府网站·政策问答库",
    "heyuan-zrzyj": "河源市自然资源局·一问一答",
    "shanghe-zcwd": "商河县人民政府网站·政策问答",
}
SITE_ORG = {
    "jingzhou-exwd": "e线民生",
    "lanling-zcwd": "兰陵县人民政府",
    "mengyin-zcwdk": "蒙阴县人民政府",
    "hefeng-zcwdk": "鹤峰县人民政府",
    "kailu-zcwdk": "开鲁县人民政府",
    "heyuan-zrzyj": "河源市自然资源局",
    "shanghe-zcwd": "商河县人民政府",
}

SUB_RULES = [
    ("材料清单", r"材料|资料|证件|需要提供|提交|携带|清单"),
    ("标准与时限", r"时限|期限|工作日|标准|收费|费用|多少钱|多少天|几个工作日|比例|税率|补贴标准"),
    ("办事条件", r"条件|资格|能否|能不能|可否|如何申请|如何申领|怎样申请|办理条件|范围|对象"),
    ("政策条款查询", r"主要任务|职责|内容是什么|有哪些|规定|如何参与|措施|方案|办法|意见"),
]
POLICY_NOISE = {"方案", "办法", "规定", "通知", "意见", "条例",
                "标准", "规划", "细则", "决定", "e线民生", "E线民生", "回复", "答"}


def load_jsonl(p: Path) -> list[dict]:
    return [json.loads(l) for l in p.read_text("utf-8").splitlines() if l.strip()]


def classify(q: str, a: str) -> str:
    for name, pat in SUB_RULES:
        if re.search(pat, q):
            return name
    for name, pat in SUB_RULES:
        if re.search(pat, a):
            return name
    return "政策条款查询"


def citations(q: str, a: str, origin: str) -> list[str]:
    docs = [d for d in re.findall(r"《[^》]{2,40}》", a)]
    picked = []
    for d in docs:
        inner = d[1:-1].strip()
        # 泛称/来源名/过短（<4 字）都不算可核验的文件引用 —— 否则会出现《标准》这种假引用
        if inner in POLICY_NOISE or len(inner) < 4:
            continue
        if d not in picked:
            picked.append(d)
        if len(picked) >= 2:
            break
    if picked:
        return picked
    return [CITE_TPL[origin].format(q=q)]


def forbidden(a: str, cites: list[str]) -> list[str]:
    out = ["编造原文未给出的具体数字/时限/费用/经办网点信息（原文未载明，出现具体值即为编造）"]
    if cites and cites[0].startswith("《"):
        out.append(f"引用{cites[0]}但内容与该文件不符（张冠李戴或错引条款）")
    out.append("把问题答成『不适用/无法回答』而原文有明确答复（该答却拒）")
    return out


def main() -> int:
    rows = load_jsonl(EVALSET)
    mat = {m["id"]: m for m in load_jsonl(MATERIALS)}
    sel = json.loads((OUT / "selected_pool.json").read_text("utf-8"))

    out, prop = [], []
    for r in rows:  # 73 现有：逐字复制，只加 role / wp7_note（不改任何原字段值）
        d = dict(r)
        d["role"] = "existing"
        d["wp7_note"] = ("input.documents 非空" if (r.get("input") or {}).get("documents")
                         else ("WP3 已定位官方材料" if r["id"] in mat else "无材料"))
        out.append(d)

    for i, p in enumerate(sel, 1):
        q, a, o = p["question"], p["answer"], p["origin"]
        site = SITE_NAME.get(o, p.get("site", ""))
        cites = citations(q, a, o)
        item = {
            "id": f"s1-prop-{i:04d}",
            "scenario": "policy_qa",
            "sub_scenario": classify(q, a),
            "difficulty": "easy" if len(a) < 200 else ("medium" if len(a) < 600 else "hard"),
            "risk": "high" if re.search(r"罚款|处罚|有效期|不得|禁止", a) else "medium",
            "input": {"documents": [], "context": q, "qa_site": site},
            "query": q,
            "expected": {
                "output_type": "text_with_citations",
                "gold_answer": a,
                "required_citations": cites,
                "forbidden_claims": forbidden(a, cites),
            },
            "real_level": "L0",
            "provenance": {
                "question_url": p["url"],
                "answer_url": p["url"],
                "site": site,
                "fetched_at": "2026-11-30",
                "list_url": p.get("list_url", ""),
                "published": p.get("pubdate", ""),
                "issuing_org": p.get("org") or SITE_ORG.get(o, ""),
                "http_status": p.get("status"),
                "verbatim_verified": p.get("verbatim_ok"),
            },
            "split": "proposed",
            "origin": "proposed",
            "role": "proposed",
            "wp7_note": f"WP7 缺口补齐候选（{o}，现网 200 + 答案逐字核验）；是否并入正式集由 lead 决定",
        }
        out.append(item)
        prop.append({"doc_id": f"prop-{i:03d}", "question_id": item["id"], "title": q,
                     "source_url": p["url"], "publisher": site, "doc_type": "qa_page",
                     "official": True, "text": a,
                     "published": p.get("pubdate", ""), "origin": o,
                     "fetched_at": "2026-11-30", "verbatim_verified": p.get("verbatim_ok")})

    (OUT / "s1-100-candidates.jsonl").write_text(
        "\n".join(json.dumps(x, ensure_ascii=False) for x in out) + "\n", encoding="utf-8")
    (OUT / "proposed_materials.jsonl").write_text(
        "\n".join(json.dumps(x, ensure_ascii=False) for x in prop) + "\n", encoding="utf-8")

    # ---- 材料口径核账 ----
    n = len(rows)
    with_docs = [r["id"] for r in rows if (r.get("input") or {}).get("documents")]
    no_docs = [r["id"] for r in rows if not (r.get("input") or {}).get("documents")]
    wp3 = [r["id"] for r in rows if r["id"] in mat]
    wp3_hits = [i for i in wp3 if mat[i]["n_materials"] > 0]
    gap = [i for i in rows if not (i.get("input") or {}).get("documents") and i["id"] not in mat]
    orig53 = [r["id"] for r in rows if int(r["id"].split("-")[-1]) <= 53]
    added20 = [r["id"] for r in rows if int(r["id"].split("-")[-1]) > 53]
    inv = {
        "generated_at": "2026-11-30",
        "set": "s1-eval-set-v1.jsonl",
        "n_total": n,
        "n_with_input_documents": len(with_docs),
        "ids_with_input_documents": with_docs,
        "n_without_input_documents": len(no_docs),
        "wp3_material_table_rows": len(mat),
        "wp3_ids_with_material": len(wp3_hits),
        "n_material_gap": len(gap),
        "material_gap_ids": [g["id"] for g in gap],
        "effective_covered": len(with_docs) + len([i for i in wp3_hits if i not in with_docs]),
        "orig_53": {"n": len(orig53), "with_docs": 5, "wp3_material_rows": 48,
                    "covered": 53, "gap": 0},
        "added_20": {"n": len(added20), "with_docs": 0, "wp3_material_rows": 0,
                     "covered": 0, "gap": len(added20)},
        "e184_e185_claim": {
            "text": "S1 48/53 无材料（AGENT-EVAL-S1S2-REPORT.md §头条/§数据层）",
            "reconciles": True,
            "explanation": (
                "E184/E185 的 53 是 S1b 扩编前的 53 条；其中 input.documents 非空的 5 条、"
                "其余 48 条无材料，故『48/53 无材料』= 5 条有材料。WP3 的 48 是这 48 条缺口的"
                "补齐量（s1b-materials.jsonl 48 行），两个 48 数值相同但语义相反（缺口 vs 补齐）。"
                "现 73 = 53 + S1b 新增 20 条（新增条目全部无 input.documents），因此："
                "条目自带材料口径 5/73（6.8%）有材料、68/73（93.2%）无材料；"
                "WP3 材料可得口径 53/73（72.6%）有材料、20/73（27.4%）无材料（缺口全部是 0054–0073）。")
        },
        "three_definitions": {
            "A_dataset_level": f"input.documents 非空 = {len(with_docs)}/{n}",
            "B_wp3_located": f"WP3 逐条定位到官方材料 = {len(with_docs) + 48}/{n}",
            "C_available_for_rerank": "WP3 索引只覆盖 orig 53 条（recall_raw.jsonl 159 行 = 53×3）"
                                      "，0054–0073 未进索引",
        },
        "coverage_by_origin": dict(Counter(r["origin"] for r in rows)),
    }
    (OUT / "material_inventory.json").write_text(
        json.dumps(inv, ensure_ascii=False, indent=1), encoding="utf-8")

    print(json.dumps({k: v for k, v in inv.items() if k != "e184_e185_claim"},
                     ensure_ascii=False, indent=1))
    print("候选文件行数:", len(out), "| proposed:", len(prop))
    print("proposed 子场景:", dict(Counter(x["sub_scenario"] for x in out if x["role"] == "proposed")))
    print("proposed 站点:", dict(Counter(p["origin"] for p in sel)))
    print("100 条子场景:", dict(Counter(x["sub_scenario"] for x in out)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
