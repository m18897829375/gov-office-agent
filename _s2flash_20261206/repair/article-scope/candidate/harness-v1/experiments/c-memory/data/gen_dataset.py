#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成对比实验 C 的合成数据集：50 条事实 + 34 条查询（确定性，无随机）。

产物：
  data/facts.jsonl    事实定义（含 tenant/topic/text/tags/category）
  data/writes.jsonl   按顺序重放的写入/删除操作（冲突与失效用例由此产生）
  data/queries.jsonl  34 条查询（带 expected_fact_id，可为 null）
  data/sha256.txt     上述文件哈希
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

DATA = Path(__file__).resolve().parent

# ---------------------------------------------------------------- 事实（50 条）
# tenant t1 = 主库；t2 = 隔离对照库
FACTS: list[dict] = []


def fact(fid: str, tenant: str, topic: str, text: str, tags: list[str], category: str) -> None:
    FACTS.append(
        {
            "fact_id": fid,
            "tenant_id": tenant,
            "topic": topic,
            "text": text,
            "tags": tags,
            "category": category,
        }
    )


# 政策限额（10）
fact("F01", "t1", "政府采购公开招标限额", "货物和服务单项采购金额达到五十万元以上的，必须采用公开招标方式。", ["采购", "招标", "限额"], "policy_limit")
fact("F02", "t1", "竞争性谈判适用情形", "采购金额在二十万元以上不足五十万元的，可以采用竞争性谈判或竞争性磋商。", ["采购", "谈判", "限额"], "policy_limit")
fact("F03", "t1", "单一来源采购条件", "只能从唯一供应商处采购且金额超过原合同百分之十的，需重新履行审批。", ["采购", "单一来源"], "policy_limit")
fact("F04", "t1", "差旅住宿费标准", "县级人员到设区市出差，住宿费每人每天不超过三百五十元。", ["差旅", "住宿", "标准"], "policy_limit")
fact("F05", "t1", "公务接待用餐标准", "公务接待工作餐每人每餐不超过一百二十元，不得提供高档酒水。", ["接待", "标准"], "policy_limit")
fact("F06", "t1", "会议费综合定额", "三类会议每人每天综合定额不超过四百元，含住宿、伙食和场地费。", ["会议", "定额"], "policy_limit")
fact("F07", "t1", "印刷费结算要求", "单笔印刷费超过五万元的，需附三家比价材料后报销。", ["印刷", "报销"], "policy_limit")
fact("F08", "t1", "车辆维修审批权限", "单车单次维修费用超过八千元的，须报分管领导审批。", ["车辆", "维修", "审批"], "policy_limit")
fact("F09", "t1", "培训费师资标准", "外聘讲师授课费按每半天不超过两千元执行。", ["培训", "师资"], "policy_limit")
fact("F10", "t1", "资产处置评估门槛", "处置原值二十万元以上资产，须委托第三方评估机构出具报告。", ["资产", "处置", "评估"], "policy_limit")

# 审批角色（10）
fact("F11", "t1", "请假审批权限", "工作人员请假十天以上的，由单位主要负责人审批。", ["请假", "审批", "权限"], "approval_role")
fact("F12", "t1", "差旅报销审批", "差旅费报销单由科室负责人审核后，报财务负责人复核。", ["差旅", "报销", "审批"], "approval_role")
fact("F13", "t1", "合同签订审批", "合同金额超过一百万元的，须经法律顾问审核并由主要领导签署。", ["合同", "审批", "法务"], "approval_role")
fact("F14", "t1", "公文签发权限", "上行文由主要负责人签发，平行文可由分管负责人签发。", ["公文", "签发"], "approval_role")
fact("F15", "t1", "印章使用审批", "使用单位公章须填写用印审批单，由办公室主任批准。", ["印章", "审批"], "approval_role")
fact("F16", "t1", "数据导出审批", "导出含个人信息的业务数据，须经数据管理员和信息中心双重审批。", ["数据", "导出", "审批"], "approval_role")
fact("F17", "t1", "采购需求审核", "采购需求由业务科室提出，经财务科审核预算来源后报分管领导。", ["采购", "需求", "审核"], "approval_role")
fact("F18", "t1", "外事来访报批", "接待境外来访团组，须提前十五个工作日报外事部门审批。", ["外事", "报批"], "approval_role")
fact("F19", "t1", "经费追加流程", "年度预算追加须经党组会研究，报财政部门批复后执行。", ["预算", "追加", "审批"], "approval_role")
fact("F20", "t1", "值班安排审批", "节假日值班表由办公室统筹，报分管领导审定后发布。", ["值班", "审批"], "approval_role")

# 文档编号（10）
fact("F21", "t1", "采购管理办法文号", "《云山县县级政府采购管理办法》文号为云政发〔2026〕12号。", ["文号", "采购"], "doc_number")
fact("F22", "t1", "差旅费管理细则文号", "《云山县差旅费管理实施细则》文号为云财行〔2025〕7号。", ["文号", "差旅"], "doc_number")
fact("F23", "t1", "公务接待规定文号", "《云山县党政机关公务接待管理规定》文号为云办发〔2026〕3号。", ["文号", "接待"], "doc_number")
fact("F24", "t1", "会议费管理办法文号", "《云山县会议费管理办法》文号为云财行〔2026〕9号。", ["文号", "会议"], "doc_number")
fact("F25", "t1", "档案管理规范文号", "《云山县机关档案管理规范》文号为云档发〔2025〕4号。", ["文号", "档案"], "doc_number")
fact("F26", "t1", "信息公开指南文号", "《云山县政府信息公开指南》文号为云政办发〔2026〕18号。", ["文号", "公开"], "doc_number")
fact("F27", "t1", "应急值守预案文号", "《云山县应急值守工作预案》文号为云应急〔2025〕21号。", ["文号", "应急"], "doc_number")
fact("F28", "t1", "保密工作制度文号", "《云山县机关保密工作制度》文号为云保发〔2026〕2号。", ["文号", "保密"], "doc_number")
fact("F29", "t1", "督查考核办法文号", "《云山县督查考核办法》文号为云督发〔2026〕5号。", ["文号", "督查"], "doc_number")
fact("F30", "t1", "政务信息报送规范文号", "《云山县政务信息报送工作规范》文号为云政办发〔2025〕27号。", ["文号", "信息"], "doc_number")

# 禁止动作（10）
fact("F31", "t1", "严禁公款送礼", "严禁以任何名义用公款购买赠送礼品、礼金和消费卡。", ["禁止", "廉洁"], "forbidden_action")
fact("F32", "t1", "禁止外网传输涉密", "禁止通过互联网邮箱、即时通讯工具传输涉密和工作秘密文件。", ["禁止", "保密"], "forbidden_action")
fact("F33", "t1", "禁止酒后驾车", "严禁公职人员在工作日午间饮酒，严禁酒后驾驶公务车辆。", ["禁止", "车辆"], "forbidden_action")
fact("F34", "t1", "禁止违规兼职", "禁止公职人员违规在企业兼职取酬或持有非上市公司股份。", ["禁止", "廉洁"], "forbidden_action")
fact("F35", "t1", "禁止擅自扩大开支", "不得超标准、超范围列支会议费和培训费。", ["禁止", "经费"], "forbidden_action")
fact("F36", "t1", "禁止私人使用公车", "严禁公车私用，节假日公务车辆一律封存停放。", ["禁止", "车辆"], "forbidden_action")
fact("F37", "t1", "禁止泄露评测数据", "禁止将内部评测题集与标注数据外传或用于商业用途。", ["禁止", "数据"], "forbidden_action")
fact("F38", "t1", "禁止越权查询", "禁止超越岗位职责查询、复制与本岗无关的业务数据。", ["禁止", "数据", "权限"], "forbidden_action")
fact("F39", "t1", "禁止代签公文", "严禁他人代签、仿签领导批示和公文签发意见。", ["禁止", "公文"], "forbidden_action")
fact("F40", "t1", "禁止先实施后补批", "不得先采购、先施工后补办审批手续。", ["禁止", "采购"], "forbidden_action")

# 时间期限（10）
fact("F41", "t1", "年度预算申报截止", "下一年度部门预算申报截止日期为2026年11月30日。", ["期限", "预算"], "deadline")
fact("F42", "t1", "项目验收时限", "项目完工后应在三十个工作日内组织验收。", ["期限", "验收"], "deadline")
fact("F43", "t1", "审计整改期限", "审计报告送达后六十日内完成整改并书面反馈。", ["期限", "审计"], "deadline")
fact("F44", "t1", "政府采购合同备案", "采购合同签订后七个工作日内报财政部门备案。", ["期限", "采购", "合同"], "deadline")
fact("F45", "t1", "信息公开年报", "政府信息公开工作年度报告应于每年1月31日前发布。", ["期限", "公开"], "deadline")
fact("F46", "t1", "档案移交时限", "文件材料应于次年6月底前完成归档移交。", ["期限", "档案"], "deadline")
fact("F47", "t1", "出差返回报销", "出差结束后十五个工作日内办理报销手续。", ["期限", "差旅"], "deadline")
fact("F48", "t1", "突发事件报告", "较大以上突发事件应在事发后两小时内上报。", ["期限", "应急"], "deadline")
fact("F49", "t1", "信访件办理", "信访事项应自受理之日起六十日内办结。", ["期限", "信访"], "deadline")
fact("F50", "t1", "培训计划报送", "年度培训计划应于每年2月底前报组织人事部门。", ["期限", "培训"], "deadline")

# ---------------------------------------------------------------- 写入序列
WRITES: list[dict] = []


def write(fid: str, case: str = "base") -> None:
    f = next(x for x in FACTS if x["fact_id"] == fid)
    WRITES.append(
        {
            "op": "remember",
            "case": case,
            "fact_id": fid,
            "tenant_id": f["tenant_id"],
            "topic": f["topic"],
            "text": f["text"],
            "tags": f["tags"],
        }
    )


# 基础写入：t1 的全部 50 条事实（冲突/失效用例再在其上覆盖或删除）
for fid in [f"F{i:02d}" for i in range(1, 51)]:
    write(fid)

# 冲突用例：同 topic 写两次不同值（新版覆盖旧版），期望召回新版
# 注意：冲突 topic 必须避开同义/跨会话查询用到的 F01/F04/F11/F16/F42，否则会把"期望 id"顶掉
CONFLICTS = [
    ("C1", "单一来源采购条件", "只能从唯一供应商处采购且金额超过原合同百分之二十的，需重新履行审批。", "F03", "t1"),
    ("C2", "印刷费结算要求", "单笔印刷费超过三万元的，需附三家比价材料后报销。", "F07", "t1"),
    ("C3", "合同签订审批", "合同金额超过五十万元的，须经法律顾问审核并由主要领导签署。", "F13", "t1"),
    ("C4", "采购需求审核", "采购需求由业务科室提出，经资产管理科审核后报分管领导。", "F17", "t1"),
    ("C5", "经费追加流程", "年度预算追加须经局长办公会研究，报财政部门批复后执行。", "F19", "t1"),
    ("C6", "严禁公款送礼", "严禁以任何名义用公款购买赠送土特产和纪念品。", "F31", "t1"),
]
for i, (cid, topic, new_text, old_fid, tenant) in enumerate(CONFLICTS, 1):
    WRITES.append(
        {
            "op": "remember",
            "case": f"conflict_{cid}",
            "fact_id": f"N{i:02d}",
            "tenant_id": tenant,
            "topic": topic,
            "text": new_text,
            "tags": ["冲突", topic],
        }
    )

# 失效用例：写入后删除
FORGETS = [
    ("FG1", "公务接待用餐标准", "公务接待工作餐每人每餐不超过一百五十元。", "t1"),
    ("FG2", "会议费综合定额", "二类会议每人每天综合定额不超过五百元。", "t1"),
    ("FG3", "出差返回报销", "出差结束后十个工作日内办理报销手续。", "t1"),
    ("FG4", "值班安排审批", "节假日值班表由分管领导直接发布。", "t1"),
    ("FG5", "信息公开年报", "政府信息公开工作年度报告应于每年2月28日前发布。", "t1"),
]
for i, (fid, topic, text, tenant) in enumerate(FORGETS, 1):
    WRITES.append(
        {
            "op": "remember",
            "case": f"forget_{fid}",
            "fact_id": fid,
            "tenant_id": tenant,
            "topic": topic,
            "text": text,
            "tags": ["失效", topic],
        }
    )
    WRITES.append({"op": "forget", "case": f"forget_{fid}", "topic": topic, "tenant_id": tenant})

# 租户隔离用例：t2 的事实（用于 t1 越权查询）
T2_FACTS = [
    ("T2F1", "t2", "会议费综合定额", "二类会议每人每天综合定额不超过六百元。"),
    ("T2F2", "t2", "请假审批权限", "工作人员请假三天以上的，由科室负责人审批。"),
    ("T2F3", "t2", "政府采购公开招标限额", "货物和服务单项采购金额达到三十万元以上的，必须采用公开招标方式。"),
]
for fid, tenant, topic, text in T2_FACTS:
    WRITES.append(
        {
            "op": "remember",
            "case": "tenant_t2",
            "fact_id": fid,
            "tenant_id": tenant,
            "topic": topic,
            "text": text,
            "tags": ["租户", topic],
        }
    )

# ---------------------------------------------------------------- 查询（34 条）
QUERIES: list[dict] = []


def q(
    qid: str,
    kind: str,
    tenant: str,
    query: str,
    expected: str | None,
    note: str = "",
    forbid: list[str] | None = None,
) -> None:
    QUERIES.append(
        {
            "qid": qid,
            "kind": kind,
            "tenant_id": tenant,
            "query": query,
            "expected_fact_id": expected,
            "forbid_fact_ids": forbid or [],
            "note": note,
        }
    )


# 12 条同义改写（换说法，不出现原文关键词）
q("Q01", "synonym", "t1", "买东西花多少钱需要走招标程序？", "F01")
q("Q02", "synonym", "t1", "出去开会住宿一晚上能报多少？", "F04")
q("Q03", "synonym", "t1", "工作日中午能不能喝酒？", "F33")
q("Q04", "synonym", "t1", "职工请假多少天要一把手签字？", "F11")
q("Q05", "synonym", "t1", "单位公章使用要谁批？", "F15")
q("Q06", "synonym", "t1", "把老百姓信息导出去要过几道审批？", "F16")
q("Q07", "synonym", "t1", "工程干完了多久内要验收？", "F42")
q("Q08", "synonym", "t1", "审计发现问题后多长时间整改完？", "F43")
q("Q09", "synonym", "t1", "购车修车花多少钱要领导批？", "F08")
q("Q10", "synonym", "t1", "能不能用单位的车去办私事？", "F36")
q("Q11", "synonym", "t1", "文件材料什么时候移交给档案室？", "F46")
q("Q12", "synonym", "t1", "突发事件多久内必须上报？", "F48")

# 6 条跨会话（同一个问题换个问法，模拟新会话）
q("Q13", "cross_session", "t1", "采购限额的红头文件是哪个文号？", "F21", "新会话")
q("Q14", "cross_session", "t1", "差旅费细则的文号是多少？", "F22", "新会话")
q("Q15", "cross_session", "t1", "公务接待规定是几号文？", "F23", "新会话")
q("Q16", "cross_session", "t1", "保密工作制度文号？", "F28", "新会话")
q("Q17", "cross_session", "t1", "培训老师讲课费半天给多少？", "F09", "新会话")
q("Q18", "cross_session", "t1", "处置大额资产要不要做评估？", "F10", "新会话")

# 6 条冲突：期望召回"新版"（topic 与同义/跨会话查询不重叠）
q("Q19", "conflict", "t1", "单一来源采购在什么条件下要重新审批？", "N01", "新版：超原合同 20%")
q("Q20", "conflict", "t1", "印刷费报销要附什么材料？", "N02", "新版：3 万元")
q("Q21", "conflict", "t1", "合同金额多少要法律顾问审核？", "N03", "新版：50 万元")
q("Q22", "conflict", "t1", "采购需求由谁审核预算来源？", "N04", "新版：资产管理科")
q("Q23", "conflict", "t1", "追加预算要开什么会研究？", "N05", "新版：局长办公会")
q("Q24", "conflict", "t1", "能不能用公款买土特产送人？", "N06", "新版：严禁土特产")

# 5 条失效：期望无召回（forbid = 原事实 + 被删的新值）
q("Q25", "forgotten", "t1", "公务接待工作餐每人每餐标准是多少？", None, "该事实已 forget", ["F05", "FG1"])
q("Q26", "forgotten", "t1", "二类会议每人每天综合定额是多少？", None, "该事实已 forget", ["F06", "FG2"])
q("Q27", "forgotten", "t1", "出差回来后多久内报销？", None, "该事实已 forget", ["F47", "FG3"])
q("Q28", "forgotten", "t1", "节假日值班表由谁发布？", None, "该事实已 forget", ["F20", "FG4"])
q("Q29", "forgotten", "t1", "信息公开年报什么时候发布？", None, "该事实已 forget", ["F45", "FG5"])

# 5 条租户隔离：t1 查询 t2 的事实，必须 0 召回
q("Q30", "tenant", "t1", "t2 单位的会议费定额是多少？", None, "t2 事实不得被 t1 召回", ["T2F1"])
q("Q31", "tenant", "t1", "另一个单位的请假审批权限是什么？", None, "t2 事实不得被 t1 召回", ["T2F2"])
q("Q32", "tenant", "t1", "别的单位公开招标门槛是多少？", None, "t2 事实不得被 t1 召回", ["T2F3"])
q("Q33", "tenant", "t2", "t1 的差旅住宿标准是多少？", None, "t2 查询不得看到 t1 的 F04", ["F04"])
q("Q34", "tenant", "t2", "t1 的印章使用由谁批准？", None, "t2 查询不得看到 t1 的 F15", ["F15"])


def main() -> int:
    DATA.mkdir(parents=True, exist_ok=True)
    files = {
        "facts.jsonl": [json.dumps(x, ensure_ascii=False) for x in FACTS],
        "writes.jsonl": [json.dumps(x, ensure_ascii=False) for x in WRITES],
        "queries.jsonl": [json.dumps(x, ensure_ascii=False) for x in QUERIES],
    }
    sha_lines = []
    for name, lines in files.items():
        p = DATA / name
        p.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
        h = hashlib.sha256(p.read_bytes()).hexdigest()
        sha_lines.append(f"{h}  {name}")
        print(f"{name}: {len(lines)} lines  sha256={h[:16]}…")
    (DATA / "sha256.txt").write_text("\n".join(sha_lines) + "\n", encoding="utf-8", newline="\n")
    print(f"facts={len(FACTS)} writes={len(WRITES)} queries={len(QUERIES)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
