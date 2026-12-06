"""
生成 gold-kit 演示样本（_demo=true，仅用于验证 schema 与评分器，不是真实评测数据）。

真实数据请按 S3-GOLD-SPEC.md 标注后写入 gold-v1.jsonl。
"""

import json
from pathlib import Path

BASE = Path(__file__).parent


def ev(transcript, quote):
    start = transcript.index(quote)
    return {"start": start, "end": start + len(quote), "quote": quote}


T1 = (
    "主持人（区长张三）：今天开第 18 次常务会，三个议题。先请医保局汇报专项整治。\n"
    "区医保局局长李四：按照省市部署，我们起草了医保基金专项整治方案，重点查挂床住院、"
    "虚假诊疗、串换药品三类问题，拟用三个月时间完成。\n"
    "副区长王五：我补充一点，卫健那边也要配合，不然光靠医保局查不动。\n"
    "区长张三：这个事就这么定，原则同意方案，区医保局牵头，卫健局配合，6 月底前把细化方案报上来。\n"
    "区长张三：第二个，办公用房调整。\n"
    "区机关事务中心主任赵六：我们拟把三楼东侧腾出来给统计局。\n"
    "区长张三：这个先放一放，等市里编制方案下来再议。\n"
    "区长张三：第三个，防汛。\n"
    "区应急局局长孙七：汛期前要完成 12 处隐患点整改，目前完成 7 处。\n"
    "区长张三：按市里要求办，剩下的应急局盯紧，5 月底前销号。\n"
    "区长张三：散会。\n"
)

G1 = {
    "id": "demo-g-001",
    "meeting": {
        "title": "XX 区政府第 18 次常务会议",
        "time": "2026-03-18",
        "place": "区政府三楼会议室",
        "type": "executive",
        "host": {"name": "张三", "title": "区长"},
        "attendees": [
            {"name": "张三", "title": "区长", "role": "出席"},
            {"name": "王五", "title": "副区长", "role": "出席"},
            {"name": "李四", "title": "区医保局局长", "role": "列席"},
            {"name": "赵六", "title": "区机关事务中心主任", "role": "列席"},
            {"name": "孙七", "title": "区应急局局长", "role": "列席"},
        ],
        "transcript": T1,
        "transcript_basis": "near_verbatim",
        "transcript_len": len(T1),
    },
    "gold": {
        "has_decisions": True,
        "decisions": [
            {
                "id": "D1", "topic": "医保基金专项整治", "statement": "原则同意专项整治方案，区医保局牵头",
                "decision_type": "adopt", "owner": ["区医保局"], "deadline": None,
                "evidence": [ev(T1, "这个事就这么定，原则同意方案，区医保局牵头")],
                "source": "annotated", "confidence": "high",
            }
        ],
        "action_items": [
            {
                "id": "A1", "task": "细化医保基金专项整治方案并上报", "owner": ["区医保局"],
                "deadline": "2026-06-30", "deadline_raw": "6 月底前",
                "evidence": [ev(T1, "6 月底前把细化方案报上来")],
                "source": "annotated", "confidence": "high",
            },
            {
                "id": "A2", "task": "完成 12 处防汛隐患点整改销号", "owner": ["区应急局"],
                "deadline": "2026-05-31", "deadline_raw": "5 月底前",
                "evidence": [ev(T1, "剩下的应急局盯紧，5 月底前销号")],
                "source": "annotated", "confidence": "high",
            },
        ],
        "non_decisions": [
            {
                "topic": "办公用房调整", "reason": "暂缓，等市里编制方案",
                "evidence": [ev(T1, "这个先放一放，等市里编制方案下来再议")],
            }
        ],
    },
    "reference_minutes": "（演示用，略）",
    "meta": {"annotator": "demo", "second_annotator": "demo", "adjudicated": True,
             "spec_version": "1.0", "created_at": "2026-12-02", "_demo": True},
}

P1 = {
    "id": "demo-g-001",
    "decisions": [
        {"id": "D1", "topic": "医保基金专项整治", "statement": "原则同意开展专项整治",
         "decision_type": "adopt", "owner": ["区医保局"], "deadline": None,
         "evidence": [ev(T1, "原则同意方案")]},
        {"id": "D9", "topic": "新建政务服务中心", "statement": "决定新建政务服务中心",
         "decision_type": "adopt", "owner": ["区发改局"], "deadline": None,
         "evidence": [{"start": 0, "end": 10, "quote": "决定新建政务服务中心"}]},
    ],
    "action_items": [
        {"id": "A1", "task": "制定医保基金专项整治细化方案", "owner": ["区医保局"],
         "deadline": "2026-06-30", "evidence": [ev(T1, "6 月底前把细化方案报上来")]},
    ],
    "mentioned_names": ["张三", "李四", "王五", "周八"],
}


T2 = (
    "主持人（常务副区长）：专题会，研究园区道路改造。\n"
    "区交通局局长：园区北路 3.2 公里，预算 4800 万，建议今年先做一半。\n"
    "区住建局局长：管线迁改要同步，不然明年还得挖。\n"
    "常务副区长：钱从哪出还没定，等省里专项资金盘子下来再定，先不做决定。\n"
    "常务副区长：但前期工作不能停，住建局 7 月底前把管线迁改方案拿出来。\n"
)

G2 = {
    "id": "demo-g-002",
    "meeting": {
        "title": "XX 区园区道路改造专题会",
        "time": "2026-04-09",
        "place": "区政府二楼会议室",
        "type": "special",
        "host": {"name": "刘一", "title": "常务副区长"},
        "attendees": [
            {"name": "刘一", "title": "常务副区长", "role": "出席"},
            {"name": "陈二", "title": "区交通局局长", "role": "列席"},
            {"name": "周三", "title": "区住建局局长", "role": "列席"},
        ],
        "transcript": T2,
        "transcript_basis": "near_verbatim",
        "transcript_len": len(T2),
    },
    "gold": {
        "has_decisions": True,
        "decisions": [
            {
                "id": "D1", "topic": "园区道路改造资金", "statement": "暂缓决定，待省专项资金明确后再定",
                "decision_type": "defer", "owner": [], "deadline": None,
                "evidence": [ev(T2, "等省里专项资金盘子下来再定，先不做决定")],
                "source": "annotated", "confidence": "high",
            }
        ],
        "action_items": [
            {
                "id": "A1", "task": "编制园区北路管线迁改方案", "owner": ["区住建局"],
                "deadline": "2026-07-31", "deadline_raw": "7 月底前",
                "evidence": [ev(T2, "住建局 7 月底前把管线迁改方案拿出来")],
                "source": "annotated", "confidence": "high",
            }
        ],
        "non_decisions": [],
    },
    "reference_minutes": "（演示用，略）",
    "meta": {"annotator": "demo", "second_annotator": "demo", "adjudicated": True,
             "spec_version": "1.0", "created_at": "2026-12-02", "_demo": True},
}

P2 = {
    "id": "demo-g-002",
    "decisions": [
        {"id": "D1", "topic": "园区道路改造", "statement": "同意今年先做一半",
         "decision_type": "defer", "owner": [], "deadline": None,
         "evidence": [ev(T2, "建议今年先做一半")]},
    ],
    "action_items": [
        {"id": "A1", "task": "编制管线迁改方案", "owner": ["区交通局"],
         "deadline": "2026-12-31", "evidence": [ev(T2, "管线迁改要同步")]},
    ],
    "mentioned_names": ["刘一", "陈二"],
}


def main():
    golds = [G1, G2]
    preds = [P1, P2]
    with open(BASE / "gold.demo.jsonl", "w", encoding="utf-8") as f:
        for g in golds:
            f.write(json.dumps(g, ensure_ascii=False) + "\n")
    with open(BASE / "pred.demo.jsonl", "w", encoding="utf-8") as f:
        for p in preds:
            f.write(json.dumps(p, ensure_ascii=False) + "\n")
    # 自检：每条证据必须在原文中逐字命中
    for g in golds:
        t = g["meeting"]["transcript"]
        for item in g["gold"]["decisions"] + g["gold"]["action_items"] + g["gold"]["non_decisions"]:
            for e in item["evidence"]:
                assert t[e["start"]:e["end"]] == e["quote"], (g["id"], e)
    print("ok: 2 gold + 2 pred written, evidence offsets verified")


if __name__ == "__main__":
    main()
