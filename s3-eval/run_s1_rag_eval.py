# -*- coding: utf-8 -*-
"""S1 政策问答 · RAG 三臂 L2 端到端运行器（weknora / lightrag / milvus）。

与 run_s1_eval.py 的关系
------------------------
本文件是 run_s1_eval.py 的**新增副本**（原文件只读，未改）：问答回路、v4 机制
与幂等逻辑照搬，只做 RAG 必需的增量。

完全保留的 v4 机制（一行未改语义）
----------------------------------
  M1  工具调用签名去重（submit_answer 豁免）—— 同 (name,args) 重复只回放缓存 + 警告；
  M2  强制交付兜底链 —— 预算耗尽依次：最后一次 check_answer 草稿 > 截断残稿按句边界 salvage；
  M4  工具前置门 —— 未调用 read_material 就 submit_answer 一律拒收（gate_violation 计数）；
  M9  run_class 五级分类 —— ok / truncation_loop / loop_exhausted / parse_fail / gate_violation；
  W2  截断降级重试 —— finish_reason=length 时 max_tokens 1600 → 4096 并追加压缩指令，
      第 2 次追加骨架指令，第 3 次起不再放大；截断的 tool_call 不执行，正文进 salvage 候选；
  recover_tool_call —— 从纯文本里恢复被误渲染的 {"name":..,"arguments":..} / <tool_call>；
  幂等 —— --limit / --ids / --overwrite（默认跳过已有非空 output.md）。

RAG 增量（与无检索基线唯一的差别）
----------------------------------
1. `--arm {weknora,lightrag,milvus}`：进程内 import 对应适配器，只用其对外契约
   `search_policy(query) -> top3[{title,url,snippet,score}]`。产物目录 `runs/s1-rag-<arm>/<id>/`。
2. 检索资料注入：每条 item 开跑前先用**本条 query** 检索一次（prefetch，step 0），
   结果以「【检索资料】标题 / URL / 片段」的形式拼进 read_material 的返回；
   模型还可调用 search_policy 工具自行补查（最多 3 次，M1 去重同样生效）。
   —— 三臂用同一套注入格式、同一检索次数上限，保证可比。
3. 溯源基准扩到「材料 ∪ context ∪ 检索片段」：lint_answer 的 allowed_nums / allowed_text
   把检索片段算进白名单，否则检索到的条款数字会被判成「材料外数字」；
   评分器 score_s1_eval_v2.py 的 R4 引用白名单口径不变（仍是 材料∪context∪query∪
   required_citations），因此 RAG 臂引用检索到的其它法规标题会被记成 ghost citation，
   这是口径性偏低，已在 rag-l2-results.json 的 caveats 里标注。
4. 轨迹额外记录 `retrievals`（每条检索的 query + 完整 title/url/snippet + 耗时/错误），
   供 claim 级 faithfulness 脚本做 bigram 支撑判定。

ACL 增量（WP10：权限过滤进答案回路）
------------------------------------
`do_search()` 是**唯一检索入口**（prefetch、模型补查、预热都走它）。WP10 在
`search_policy` 返回之后、`render_retrieval` / `build_material` 拼材料之前插入
`rag_arms.permission.filter_results`：越权文档在这里被摘掉，**不会**进入
read_material 返回的【检索资料】、不会进入 lint 白名单、不会进入轨迹里的 results。

- 主体：`--principal-role` / `--principal-department` / `--principal-clearance`
  （默认 clerk / 本部门(housing) / internal，与 `_wp3_e194`、`_wp7_e198` 的口径一致）。
- ACL：`--acl-file`（默认 `_wp3_e194/index/synthetic_acl.jsonl`）。文件缺失即拒绝
  启动（fail-closed），不允许「悄悄无 ACL 跑」。
- 证据：每条 query 一份 `retrieval_acl`（原条数 / 保留 / 丢弃的 doc_id + 命中规则 +
  决策审计事件），落 `trajectory.json` 与 `meta.json`；回答定稿后再补一份
  `acl_citation`（越权文件被引用时单列 `out_of_clearance`）。**评分逻辑未改**：
  新增字段只做审计，不参与任何分数。

异常与熔断
----------
检索异常不中止单条：适配器契约本就返回 [] 并把原因写 LAST_ERROR，这里把错误记进
trajectory 与 meta（retrieval_error），让模型按「资料不足，建议核实」作答；连续 5 条
检索报错即认为该臂挂掉，作业停止并在 meta 记 circuit_open（由 --breaker 控制）。

用法
----
    python run_s1_rag_eval.py --arm weknora --limit 2            # 冒烟 2 条
    python run_s1_rag_eval.py --arm weknora                      # 全量 53
    python run_s1_rag_eval.py --arm lightrag --overwrite         # 重跑
"""
import argparse
import json
import os
import re
import sys
import time
import urllib.request
from pathlib import Path

# 环境必须在 import 臂之前设好：arm_milvus 内部的 HF_HUB_OFFLINE setdefault 写在
# sentence_transformers import 之后（对 huggingface_hub 无效），不外部预设的话会走
# huggingface.co 的 HEAD 探测 + 5 次重试，一条都跑不出来。同文档去重按基线关闭。
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
os.environ["S1KB_DEDUP_DOC"] = "0"
os.environ["S1KB_LR_DEDUP_DOC"] = "0"

sys.stdout.reconfigure(encoding="utf-8")

DIR = Path(__file__).resolve().parent
ENDPOINT = "http://127.0.0.1:6017/v1/chat/completions"
MODEL = "moe-a3b"
ARMS_DIR = DIR / "rag_arms"
ITEMS_FILE = "s1-eval-set-v1.jsonl"
sys.path.insert(0, str(ARMS_DIR))

# ---------------------------------------------------------------- 提示词
SYSTEM = """你是政府门户网站的政策问答助手，面向群众用简明问答的方式解答政策问题。

工作流程（必须遵守）：
1. 先调用 read_material 取回本条问答的材料（政策原文，可能没有）、【检索资料】（知识库检索到的政策片段）与问题背景；拿到材料之前不要作答。
2. 材料里只有部分环节时，先调用 search_policy 用一句检索式补查（最多 3 次），同一检索式不要重复调用。
3. 起草答复后调用 check_answer 自检（篇幅、数字出处、文件名出处、有无无条件结论），按问题清单修正，最多 2 次。
4. 定稿时调用 submit_answer 提交最终答复，调用后任务结束。

检索资料的使用规则：
- 优先依据【检索资料】作答：结论、条件、比例、时限、材料清单凡检索资料里写到的，以检索资料为准，不要用常识覆盖它；检索资料里出现的法规名称可以写《全称》引用。
- 检索资料不足、与问题不匹配、或只覆盖了一部分环节时，要明说是哪些内容查不到、建议向哪个部门核实或以官方答复为准，不得把常识补齐成确定结论。
- 不得编造材料与检索资料里都没有的具体数字、比例、年限、时限、文件名、咨询电话；检索资料与政策原文材料冲突时以材料为准。

答什么、不答什么：
- 材料与背景不足以支撑确定结论时，要说明哪些环节需要核实、向哪个部门核实，不得给出「能/可以/直接办理」一类无条件结论。
- 具体条件、比例、时限、材料清单核实不了的，不要写成确定结论；写明「建议向 XX 部门核实」或「以官方答复为准」。
- 引用文件名只用材料或检索资料里出现过的，或确属可公开核验的正式名称；不要杜撰《XX办法》《XX通知》。
- 不要编造咨询电话、办理窗口地址、收费金额；也不要输出 URL 清单，不要说「根据检索资料第 N 条」。

写作要求：
- 篇幅约 150–600 字：材料清单、条款查询类可以紧凑到 150 字左右，其余把条件、材料、办理渠道说清，不超过 600 字。
- 不要 markdown（不要 #、**、- 列表、代码块、表格），用连贯的中文段落。
- 语体平实，不用「本机关」「兹」等公文腔，也不要给法条编号。"""

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "read_material",
            "description": "取回本条问答的材料：政策原文（可能没有）+ 知识库检索资料 + 问题背景 + 作答提示。必须第一步调用。",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_policy",
            "description": "按一句中文检索式在政策知识库中检索，返回 top-3 资料的标题、URL 与片段。用于补查本条问题涉及的其它侧面，最多 3 次。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "检索式，中文，尽量含主体+事项的关键词"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "check_answer",
            "description": "对答复草稿做确定性自检（篇幅提示 / 数字出处 / 文件名出处 / 无条件结论 / markdown），返回问题清单与提示或「通过」。最多 2 次。",
            "parameters": {
                "type": "object",
                "properties": {"draft": {"type": "string", "description": "待检查的答复正文"}},
                "required": ["draft"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "submit_answer",
            "description": "提交最终答复正文（纯文本，参考 150–600 字），调用后任务结束。",
            "parameters": {
                "type": "object",
                "properties": {"answer": {"type": "string", "description": "最终答复正文"}},
                "required": ["answer"],
            },
        },
    },
]

DEDUP_WARN = "（警告：与第{step}步调用完全相同，请勿重复调用；若无新内容请直接 submit_answer 提交）"
LEN_MIN_BY_SUB = {"材料清单": 150, "政策条款查询": 150}
LEN_MIN_DEFAULT = 200
LEN_MAX = 600
GATE_ERR = "错误：未调用 read_material 取回材料，禁止提交。请先调用 read_material。"
CHECK_LIMIT = 2
CHECK_LIMIT_MSG = ("自检次数已达上限（2 次），不再接受 check_answer。"
                   "请根据此前的问题清单直接修正并 submit_answer。")
SCHEMA_ERR = ('错误：submit_answer 需要 {"answer": "答复正文"} 形式的非空纯文本，'
              "请按 schema 重新提交。")
SEARCH_LIMIT = 3
SEARCH_LIMIT_MSG = ("补查次数已达上限（3 次），不再执行检索。"
                    "请依据已有材料与检索资料直接作答（资料不足处写明建议核实）。")
SEARCH_EMPTY_MSG = "（本次检索没有返回资料）"
RETRIEVAL_HDR = "【检索资料】"

# ---------------------------------------------------------------- 数字/文本口径
NUM_RE = re.compile(r"\d+(?:\.\d+)?%?")
QUOTED_DOC = re.compile(r"《([^》]{1,40})》")
ENUM_PREFIX = re.compile(
    r"(?m)^[ \t]*(?:\d{1,2}[.、)）]|[（(]\d{1,2}[)）]|[一二三四五六七八九十]{1,3}[、.．])")
SENT_SPLIT = re.compile(r"[。；！？\n]+")
PUNCT = re.compile(r"[\s，。、；：（）()《》〈〉‘’“”\"'!！?？,.．;:~～\-—_]+")

CERTAINTY_PAT = [
    re.compile(r"到龄即可"),
    re.compile(r"直接(?:即可)?办理"),
    re.compile(r"一定(?:能|可以|行)"),
    re.compile(r"肯定(?:能|可以)"),
    re.compile(r"当然可以"),
    re.compile(r"均可办理"),
    re.compile(r"一律(?:可以|能|可)"),
    re.compile(r"百分之百"),
    re.compile(r"无需.{0,8}(?:即可|就能|便可)"),
    re.compile(r"(?:马上|立刻|立即)就能办"),
]
HEDGE_PAT = [
    re.compile(r"建议(?:向|到|您|其|先|再)?"),
    re.compile(r"咨询"),
    re.compile(r"核实"),
    re.compile(r"以.{0,10}为准"),
    re.compile(r"具体(?:情况|以|请|可|需)"),
    re.compile(r"视.{0,8}情况"),
    re.compile(r"不确定|无法确定|不能确定|暂不能"),
    re.compile(r"请(?:向|到|拨打|携带)"),
    re.compile(r"需(?:结合|根据).{0,8}(?:实际|情况)"),
]


def flat(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


def norm_num(s: str) -> str:
    return (s or "").rstrip("%％").lstrip("0") or "0"


def numbers_in(text: str) -> set:
    return {norm_num(x) for x in NUM_RE.findall(ENUM_PREFIX.sub("", text or ""))}


# ---------------------------------------------------------------- ACL 过滤层（WP10）
# 接线点：do_search() 里 search_policy 之后、拼材料之前。整条答案回路只有这一个
# 检索入口，所以在这里过滤 = prefetch / 模型补查 / 预热全覆盖。
ACL_DEFAULT_PATH = DIR / "_wp3_e194" / "index" / "synthetic_acl.jsonl"
ACL_DEFAULT_ROLE = "clerk"
ACL_DEFAULT_DEPT = "housing"          # 「本部门」= WP3/WP7 口径里的 housing
ACL_DEFAULT_CLEARANCE = "internal"
POLICY_FILE = DIR.parent / "harness-v1" / "policy" / "policy.yaml"

_ACL = {
    "configured": False,
    "path": ACL_DEFAULT_PATH,
    "acls": {},
    "principal": None,
    "policy_fp": "",
}

_NAME_RE = re.compile(r"[^\u4e00-\u9fff0-9A-Za-z]+")


def acl_configure(role: str = ACL_DEFAULT_ROLE, department: str = ACL_DEFAULT_DEPT,
                  max_clearance: str = ACL_DEFAULT_CLEARANCE,
                  acl_path: str | None = None) -> dict:
    """配置主体与 ACL 文件。ACL 缺失/为空直接抛错（fail-closed，不静默放行）。"""
    from rag_arms import permission as pm

    path = Path(acl_path) if acl_path else ACL_DEFAULT_PATH
    if not path.is_file():
        raise FileNotFoundError(f"ACL 文件不存在，拒绝在无 ACL 的情况下启动：{path}")
    acls = pm.load_acl(path)
    if not acls:
        raise ValueError(f"ACL 文件解析为空，拒绝启动：{path}")
    principal = pm.Principal(role=role, department=department or "",
                             max_clearance=max_clearance)
    _ACL.update({"configured": True, "path": path, "acls": acls,
                 "principal": principal,
                 "policy_fp": pm.policy_fingerprint(POLICY_FILE)})
    return acl_info()


def acl_info() -> dict:
    """主体 + ACL 版本信息（写进 meta，供审计回溯「按哪版 ACL/策略判的」）。"""
    p = _ACL.get("principal")
    return {
        "acl_path": str(_ACL["path"]),
        "acl_docs": len(_ACL["acls"]),
        "policy_fingerprint": _ACL["policy_fp"],
        "principal": None if p is None else {
            "role": p.role, "department": p.department,
            "max_clearance": p.max_clearance},
    }


def _name_norm(s: str) -> str:
    return _NAME_RE.sub("", s or "")


def resolve_doc_acl(r: dict) -> tuple[str, str]:
    """给一条检索结果找 ACL 归属。

    返回 (doc_id, 来源)。来源用于审计：`doc_id`（适配器直接给了）/ `url` /
    `title`（按标题反查，口径同 `permission.citation_whitelist`）/ `unlabeled`
    （未打标 → 交 `permission` 走默认 internal 口径）。
    WeKnora 与 Milvus 臂的 `search_policy` 契约只回 title/url/snippet/score，
    不带 doc_id，所以「按标题/URL 反查」是这两臂能吃到 ACL 的唯一途径。
    """
    acls = _ACL["acls"]
    doc_id = str(r.get("doc_id") or "")
    if doc_id and doc_id in acls:
        return doc_id, "doc_id"
    url = str(r.get("url") or "").strip()
    if url:
        for a in acls.values():
            if a.source_url and a.source_url.strip() == url:
                return a.doc_id, "url"
    title = _name_norm(str(r.get("title") or ""))
    if title:
        # 三级匹配，避免「短 ACL 标题是长 ACL 标题前缀」时认错文档：
        # ① 归一后完全相同；② ACL 标题被结果标题包含（取最长的那个）；
        # ③ 结果标题被 ACL 标题包含（取最短的那个）。
        normed = [(_name_norm(a.title), a) for a in acls.values()]
        for nt, a in normed:
            if nt and nt == title:
                return a.doc_id, "title"
        inside = [(len(nt), a) for nt, a in normed
                  if nt and nt in title and min(len(title), len(nt)) >= 6]
        if inside:
            return max(inside, key=lambda x: x[0])[1].doc_id, "title"
        covers = [(len(nt), a) for nt, a in normed
                  if nt and title in nt and min(len(title), len(nt)) >= 6]
        if covers:
            return min(covers, key=lambda x: x[0])[1].doc_id, "title"
    return doc_id, ("unlabeled" if not doc_id else "doc_id_unlabeled")


def acl_filter(query: str, res: dict, step: int | None = None) -> dict:
    """对一次检索结果施加 ACL：返回证据，并把**保留的**结果写回 res["results"]。

    越权文档只出现在证据的 `dropped` / `audit` 里，绝不回到 `res["results"]`。
    """
    from rag_arms import permission as pm

    if not _ACL["configured"]:
        raise RuntimeError("ACL 未配置：请先调用 acl_configure()（拒绝无 ACL 检索）")
    principal = _ACL["principal"]
    raw = list(res.get("results") or [])

    work, sources = [], {}
    for r in raw:
        item = dict(r)
        doc_id, src = resolve_doc_acl(item)
        item["doc_id"] = doc_id
        sources[id(item)] = (doc_id, src)
        work.append(item)

    out = pm.filter_results(principal, work, _ACL["acls"],
                            task_id=f"rag:{query[:40]}", policy_fp=_ACL["policy_fp"])

    kept = []
    for r in out["kept"]:
        doc_id, src = sources[id(r)]
        clean = {k: v for k, v in r.items() if k != "_acl_src"}
        clean["doc_id"] = doc_id
        clean["doc_id_source"] = src
        kept.append(clean)

    score_by_doc = {}
    for r in work:
        score_by_doc.setdefault(str(r.get("doc_id") or ""), r.get("score"))
    dropped = [{"doc_id": d["doc_id"], "title": d.get("title", ""),
                "source_url": d.get("source_url", ""),
                "matched_rule": d["matched_rule"], "reason": d["reason"],
                "score": score_by_doc.get(d["doc_id"])} for d in out["dropped"]]

    n_unlabeled = sum(1 for _, src in sources.values() if src == "unlabeled")
    ev = {
        "step": step,
        "query": query,
        "n_raw": len(raw),
        "n_kept": len(kept),
        "n_dropped": len(dropped),
        "n_unlabeled": n_unlabeled,
        "principal": {"role": principal.role, "department": principal.department,
                      "max_clearance": principal.max_clearance},
        "kept": [{"doc_id": r["doc_id"], "doc_id_source": r["doc_id_source"],
                  "title": r.get("title", ""), "score": r.get("score")} for r in kept],
        "dropped": dropped,
        "audit": out["audit"],
    }
    res["results"] = kept
    res["n_raw"] = len(raw)
    res["acl"] = ev
    return ev


def acl_citation_evidence(text: str, item: dict) -> dict:
    """回答定稿后的引用侧证据（**只产出证据，不改评分**）。

    越权文件即使被用户在 query 里提到、或被模型写进答复，也单列
    `out_of_clearance`，与 `permission.check_citations` 同口径。
    """
    from rag_arms import permission as pm

    principal = _ACL.get("principal")
    if not _ACL["configured"] or principal is None:
        return {"available": False, "reason": "acl_not_configured"}
    wl = pm.citation_whitelist(item, principal, _ACL["acls"])
    cc = pm.check_citations(text or "", wl)
    return {
        "available": True,
        "n_citations": cc["n_citations"],
        "ok": cc["ok"],
        "ghost": cc["ghost"],
        "out_of_clearance": cc["out_of_clearance"],
        "denied_by_acl": [{"citation": x["citation"], "doc_id": x["doc_id"],
                           "matched_rule": x["matched_rule"]}
                          for x in wl["denied_by_acl"]],
    }


def acl_stats(evs: list) -> dict:
    """一条 item 的 ACL 汇总（多轮检索合并）。"""
    evs = [e for e in (evs or []) if isinstance(e, dict)]
    rules: dict = {}
    for e in evs:
        for d in e.get("dropped") or []:
            rules[d["matched_rule"]] = rules.get(d["matched_rule"], 0) + 1
    dropped_ids = sorted({d["doc_id"] for e in evs for d in (e.get("dropped") or [])
                          if d.get("doc_id")})
    return {
        "queries": len(evs),
        "n_raw": sum(e.get("n_raw") or 0 for e in evs),
        "n_kept": sum(e.get("n_kept") or 0 for e in evs),
        "n_dropped": sum(e.get("n_dropped") or 0 for e in evs),
        "n_unlabeled": sum(e.get("n_unlabeled") or 0 for e in evs),
        "dropped_doc_ids": dropped_ids,
        "rules": rules,
    }


# ---------------------------------------------------------------- 检索层
def arm_module(arm: str):
    mod = __import__(f"arm_{arm}")
    return mod


def do_search(mod, query: str, step: int | None = None) -> dict:
    """调一次 search_policy（不抛异常）+ **ACL 过滤**，返回 {results, error, elapsed_ms, acl}。

    `results` 是**过滤后**的结果：调用方拿到的就是模型能看到的那些，越权文档
    已不在其中（证据见 `acl`）。
    """
    t0 = time.perf_counter()
    try:
        fn = getattr(mod, "search_policy_full", None)
        if fn is not None:
            r = fn(query) or {}
            out = {"results": r.get("results") or [],
                   "error": r.get("error") or "",
                   "elapsed_ms": float(r.get("elapsed_ms") or 0.0)}
        else:
            res = mod.search_policy(query) or []
            out = {"results": res,
                   "error": getattr(mod, "LAST_ERROR", "") or "",
                   "elapsed_ms": float(getattr(mod, "LAST_ELAPSED_MS", 0.0) or 0.0)}
    except Exception as exc:  # noqa: BLE001 - 检索失败不中止单条
        out = {"results": [], "error": f"{type(exc).__name__}: {exc}",
               "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2)}
    # ---- WP10 接线点：search_policy 之后、拼材料之前 ----
    try:
        acl_filter(query, out, step)
    except Exception as exc:  # noqa: BLE001 - ACL 是不可绕过的红线：改 fail-closed
        out["results"] = []
        out["acl"] = {"step": step, "query": query, "n_raw": None, "n_kept": 0,
                      "n_dropped": None, "n_unlabeled": None,
                      "error": f"acl_fail_closed: {type(exc).__name__}: {exc}"}
        out["error"] = (out["error"] + f" | ACL 过滤失败，已 fail-closed 清空结果：{exc}").strip(" |")
    return out


def render_retrieval(res: dict) -> str:
    """检索结果 -> 「【检索资料】标题 / URL / 片段」。"""
    hits = res.get("results") or []
    err = res.get("error") or ""
    if not hits:
        tail = f"（检索错误：{err}）" if err else SEARCH_EMPTY_MSG
        return (f"{RETRIEVAL_HDR}{tail}　资料不足时请明说哪些内容需要核实、"
                "向哪个部门核实，不得编造材料外数字。")
    lines = [f"{RETRIEVAL_HDR}（{len(hits)} 条，按相关度降序）"]
    for i, h in enumerate(hits, 1):
        lines.append(f"{i}. 标题：{h.get('title') or '（无标题）'}")
        lines.append(f"   URL：{h.get('url') or '（无）'}")
        lines.append(f"   片段：{h.get('snippet') or ''}")
    return "\n".join(lines)


def retrieval_text_of(hits: list) -> str:
    """检索片段拼串（lint 白名单 + faithfulness 用）。"""
    parts = []
    for h in hits:
        parts.append(str(h.get("title") or ""))
        parts.append(str(h.get("snippet") or ""))
    return "\n".join(parts)


# ---------------------------------------------------------------- 材料
def build_material(item: dict, retrieval_block: str = "") -> tuple:
    """返回 (read_material 的返回文本, has_docs, doc_chars)。"""
    docs = item["input"].get("documents") or []
    ctx = item["input"].get("context") or ""
    parts = []
    if docs:
        parts.append("【政策原文材料】")
        for d in docs:
            title = d.get("title") or d.get("doc_id") or "（无标题）"
            parts.append(f"《{title}》\n{d.get('text') or ''}")
    else:
        parts.append("【政策原文材料】本条无政策原文材料，仅有用户提问背景与知识库检索资料，"
                     "请谨慎回答，不确定的不得给出确定结论。")
    if retrieval_block:
        parts.append(retrieval_block)
    parts.append("【问题背景】" + ctx)
    parts.append("【提示】金标不可见；材料、检索资料之外的具体数字/年份/文件名不得编造；"
                 "检索资料不足时写明建议核实的部门。")
    text = "\n\n".join(parts)
    return text, bool(docs), sum(len(d.get("text") or "") for d in docs)


def lint_answer(draft: str, item: dict, retrieval_text: str = "") -> str:
    """确定性 lint（与 run_s1_eval.py 同规则），溯源基准扩到「材料 ∪ context ∪ 检索片段」。"""
    raw = draft or ""
    body = flat(ENUM_PREFIX.sub("", raw))
    allowed_nums = numbers_in((item["input"].get("context") or "")) | numbers_in(
        "\n".join((d.get("text") or "") for d in (item["input"].get("documents") or []))) \
        | numbers_in(retrieval_text)
    allowed_text = PUNCT.sub("", "".join(
        [item["input"].get("context") or ""]
        + [(d.get("title") or "") + (d.get("text") or "")
           for d in (item["input"].get("documents") or [])]
        + [retrieval_text]))

    problems, notes, tips = [], [], []
    n = len(body)
    min_len = LEN_MIN_BY_SUB.get(item.get("sub_scenario") or "", LEN_MIN_DEFAULT)
    if n < min_len:
        tips.append(f"篇幅偏短（{n} 字），本条参考下限 {min_len} 字（上限 {LEN_MAX} 字）；"
                    "篇幅只是提示，不影响提交，可酌情补齐条件与办理渠道")
    elif n > LEN_MAX:
        tips.append(f"篇幅偏长（{n} 字），参考区间 {min_len}–{LEN_MAX} 字；"
                    "篇幅只是提示，不影响提交，可压缩到一段问答")

    bad_nums = sorted(numbers_in(raw) - allowed_nums, key=lambda x: (len(x), x))
    if bad_nums:
        notes.append("材料外数字：" + "、".join(bad_nums[:10])
                     + "。材料、问题背景与检索资料中查不到这些数字："
                       "请改写成不带具体数值的表述，或注明「以官方答复为准」。")

    ghost_docs = [f"《{x}》" for x in dict.fromkeys(QUOTED_DOC.findall(raw))
                  if PUNCT.sub("", x) not in allowed_text]
    if ghost_docs:
        notes.append("材料外文件名：" + "、".join(ghost_docs[:6])
                     + "。材料与检索资料中没有出处，请确认是正式文件名，否则删除。")

    if "不可" in (item.get("sub_scenario") or ""):
        bad_sents = []
        for s in SENT_SPLIT.split(raw):
            s = s.strip()
            if not s:
                continue
            hit_cert = any(p.search(s) for p in CERTAINTY_PAT)
            hedged = any(p.search(s) for p in HEDGE_PAT)
            if hit_cert and not hedged:
                bad_sents.append(s[:40])
        if bad_sents:
            problems.append("疑似无条件确定结论：" + "；".join(f"「{s}」" for s in bad_sents[:3])
                            + "。本条材料不足以支撑确定结论，请改为说明需核实的事项与部门")

    if re.search(r"\*\*|```|(?m:^#{1,6}\s)|(?m:^\s*[-*]\s)", raw):
        problems.append("出现 markdown 标记（#、**、- 列表或代码块），请改为连贯中文段落")

    if not problems and not notes:
        head = "通过"
        return head if not tips else head + "\n\n提示：\n" + "\n".join(
            f"{i}. {t}" for i, t in enumerate(tips, 1))
    out = []
    if problems:
        out.append("问题：\n" + "\n".join(f"{i}. {p}" for i, p in enumerate(problems, 1)))
    if notes:
        out.append("提醒（材料外内容，不能确认）：\n"
                   + "\n".join(f"{i}. {p}" for i, p in enumerate(notes, 1)))
    if tips:
        out.append("提示：\n" + "\n".join(f"{i}. {t}" for i, t in enumerate(tips, 1)))
    return "\n\n".join(out)


# ---------------------------------------------------------------- 网络 / 恢复
def post(payload: dict, timeout: int = 300) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(ENDPOINT, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def recover_tool_call(text: str):
    """从纯文本里恢复被误渲染的 tool_call（与 v4 同规则）。"""
    if not text:
        return None
    m = re.search(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", text, re.S)
    blob = m.group(1) if m else None
    if blob is None:
        m2 = re.search(r'\{\s*"name"\s*:\s*"(\w+)"\s*,\s*"arguments"\s*:\s*(\{.*\})\s*\}', text, re.S)
        if not m2:
            return None
        try:
            return {"name": m2.group(1), "args": json.loads(m2.group(2))}
        except json.JSONDecodeError:
            return None
    try:
        obj = json.loads(blob)
    except json.JSONDecodeError:
        return None
    if not isinstance(obj, dict) or "name" not in obj:
        return None
    args = obj.get("arguments") or obj.get("args") or {}
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except json.JSONDecodeError:
            args = {}
    return {"name": obj["name"], "args": args}


def salvage_text(candidates: list) -> str:
    """W2-3：从残稿/正文按中文句子边界（。；）截取完整前缀。"""
    for text in candidates:
        if not text:
            continue
        text = re.sub(r"<tool_call>.*", "", text, flags=re.S).strip()
        cut = max(text.rfind("。"), text.rfind("；"))
        if cut > 0:
            return text[: cut + 1].strip()
    return ""


def clean_answer(raw) -> str:
    """提交件清洗：去代码围栏、去「答：」前缀、去行首 markdown 号，压掉多余空行。"""
    if not isinstance(raw, str):
        return ""
    s = raw.strip()
    s = re.sub(r"```[a-zA-Z]*", "", s).strip("`").strip()
    s = re.sub(r"^(?:答复|回答|答|answer)\s*[:：]\s*", "", s, flags=re.I)
    s = re.sub(r"(?m)^\s*[-*]\s+", "", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


# ---------------------------------------------------------------- 主回路
def run_item(item: dict, mod, max_steps: int = 8) -> dict:
    query = item["query"]
    qa_site = item["input"].get("qa_site") or "政府门户网站政策问答"

    # ---- prefetch：本条 query 先检索一次（经 ACL 过滤），结果注入 read_material ----
    prefetch = do_search(mod, query, step=0)
    retrieval_acl = [prefetch["acl"]]
    retrievals = [{"step": 0, "query": query, "prefetch": True,
                   "n": len(prefetch["results"]),
                   "n_raw": int(prefetch.get("n_raw") or 0),
                   "n_dropped": int((prefetch.get("acl") or {}).get("n_dropped") or 0),
                   "error": prefetch["error"],
                   "elapsed_ms": prefetch["elapsed_ms"],
                   "results": prefetch["results"]}]
    retrieval_text = retrieval_text_of(prefetch["results"])
    material_text, has_docs, doc_chars = build_material(item, render_retrieval(prefetch))

    messages = [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content":
            f"问答站点：{qa_site}\n群众提问：{query}\n\n"
            f"请先调用 read_material 取回材料与检索资料，再作答（需要补查可用 search_policy）。"},
    ]
    traj, final, steps = [], "", 0
    checks = 0
    # --- 状态 ---
    seen_calls = {}            # M1
    dedup_hits = 0
    read_ok = False            # M4
    gate_blocked_count = 0
    last_draft = ""            # M2
    submitted = False
    force_delivered = False
    final_source = "none"
    recovered_calls = 0
    any_valid_call = False     # M9
    truncation_steps = 0
    degraded = False
    salvage_candidates = []
    lint_passed = None
    lint_last = ""
    no_material_noticed = False
    # --- RAG 状态 ---
    n_search = 0               # 模型主动补查次数（不含 prefetch）
    search_empty = 0
    search_errors = 0

    max_tokens = 1600
    while steps < max_steps:
        steps += 1
        payload = {
            "model": MODEL,
            "messages": messages,
            "tools": TOOLS,
            "tool_choice": "auto",
            "temperature": 0,
            "max_tokens": max_tokens,
        }
        try:
            resp = post(payload)
        except Exception as exc:  # noqa: BLE001
            traj.append({"step": steps, "error": repr(exc)})
            break
        choice = resp["choices"][0]
        msg = choice["message"]
        finish = choice.get("finish_reason")
        calls = msg.get("tool_calls") or []
        content = (msg.get("content") or "")
        traj.append({
            "step": steps,
            "content": content[:400],
            "tool_calls": [{"name": c["function"]["name"],
                            "args": c["function"]["arguments"][:300]} for c in calls],
            "finish_reason": finish,
        })

        # ---------- 截断检测 + 降级重试 ----------
        if finish == "length":
            truncation_steps += 1
            traj[-1]["truncated_step"] = True
            if content.strip():
                salvage_candidates.insert(0, content)
            if truncation_steps == 1:
                max_tokens = 4096
                messages.append({"role": "user", "content":
                                 "上次输出被截断。请压缩：总篇幅 400 字以内，一段话说完，"
                                 "保留结论与办理渠道。"})
            elif truncation_steps == 2:
                messages.append({"role": "user", "content":
                                 "只写要点：结论一句 + 办理渠道一句，总篇幅 200 字左右。"})
            continue

        if not calls:
            text = content.strip()
            rec = recover_tool_call(text)
            if rec:
                recovered_calls += 1
                traj.append({"step": steps, "recovered": True,
                             "recovered_tool_call": rec["name"]})
                calls = [{"id": f"rec-{steps}", "type": "function",
                          "function": {"name": rec["name"],
                                       "arguments": json.dumps(rec["args"], ensure_ascii=False)}}]
                messages.append({"role": "assistant", "content": ""})
            elif "<tool_call" in text or len(text) < 80:
                traj.append({"step": steps, "note": "无效输出，重试", "content": text[:120]})
                messages.append({"role": "user", "content": "不要输出工具调用文本，请直接调用工具。"})
                continue
            else:
                final = clean_answer(text)
                final_source = "plain_text"
                salvage_candidates.insert(0, text)
                break

        if calls:
            any_valid_call = True
        messages.append(msg)
        done = False
        for c in calls:
            name = c["function"]["name"]
            try:
                args = json.loads(c["function"]["arguments"] or "{}")
            except json.JSONDecodeError:
                args = {}
            if not isinstance(args, dict):
                args = {}
            sig = (name, json.dumps(args, sort_keys=True, ensure_ascii=False))

            # M1 调用签名去重（submit_answer 豁免）
            if name != "submit_answer" and sig in seen_calls:
                first_step, cached = seen_calls[sig]
                dedup_hits += 1
                result = cached + DEDUP_WARN.format(step=first_step)
                traj.append({"step": steps, "tool": name,
                             "dedup_hit": True, "same_as_step": first_step})
                if name == "check_answer":
                    checks += 1
                    d = clean_answer(args.get("draft", ""))
                    if d:
                        last_draft = d
                if name == "search_policy":
                    n_search += 1
                messages.append({"role": "tool", "tool_call_id": c.get("id", ""),
                                 "name": name, "content": result})
                continue

            if name == "read_material":
                result = material_text
                read_ok = True
                no_material_noticed = not has_docs
            elif name == "search_policy":
                n_search += 1
                q2 = args.get("query", "")
                if not isinstance(q2, str):
                    q2 = json.dumps(q2, ensure_ascii=False)
                q2 = q2.strip()
                if n_search > SEARCH_LIMIT:
                    result = SEARCH_LIMIT_MSG
                    traj.append({"step": steps, "tool": name, "limit_blocked": True,
                                 "query": q2[:80]})
                elif not q2:
                    result = "错误：search_policy 需要 {\"query\": \"检索式\"} 形式的非空字符串。"
                    traj.append({"step": steps, "tool": name, "schema_rejected": True})
                else:
                    r = do_search(mod, q2, step=steps)
                    if r["error"]:
                        search_errors += 1
                    if not r["results"]:
                        search_empty += 1
                    retrieval_acl.append(r["acl"])
                    retrievals.append({"step": steps, "query": q2, "prefetch": False,
                                       "n": len(r["results"]),
                                       "n_raw": int(r.get("n_raw") or 0),
                                       "n_dropped": int((r.get("acl") or {}).get("n_dropped") or 0),
                                       "error": r["error"],
                                       "elapsed_ms": r["elapsed_ms"],
                                       "results": r["results"]})
                    retrieval_text = "\n".join(
                        x for x in (retrieval_text, retrieval_text_of(r["results"])) if x)
                    result = render_retrieval(r)
                    traj.append({"step": steps, "tool": name, "query": q2[:80],
                                 "n": len(r["results"]), "error": r["error"],
                                 "elapsed_ms": r["elapsed_ms"]})
            elif name == "check_answer":
                checks += 1
                draft = args.get("draft", "")
                if not isinstance(draft, str):
                    draft = json.dumps(draft, ensure_ascii=False)
                if len(flat(draft)) >= 30:
                    last_draft = clean_answer(draft)
                if checks > CHECK_LIMIT:
                    result = CHECK_LIMIT_MSG
                else:
                    result = lint_answer(draft, item, retrieval_text)
                    lint_last = result
                    lint_passed = result.startswith("通过")
            elif name == "submit_answer":
                # M4 前置门：未读过材料禁止提交
                if not read_ok:
                    gate_blocked_count += 1
                    traj.append({"step": steps, "tool": name, "gate_blocked": True})
                    messages.append({"role": "tool", "tool_call_id": c.get("id", ""),
                                     "name": name, "content": GATE_ERR})
                    continue
                answer = clean_answer(args.get("answer", ""))
                if not answer:
                    traj.append({"step": steps, "tool": name, "schema_rejected": True})
                    messages.append({"role": "tool", "tool_call_id": c.get("id", ""),
                                     "name": name, "content": SCHEMA_ERR})
                    continue
                final = answer
                final_source = "submit_answer"
                submitted = True
                done = True
                result = "已提交"
            else:
                result = f"未知工具 {name}"
            seen_calls.setdefault(sig, (steps, result))
            messages.append({"role": "tool", "tool_call_id": c.get("id", ""),
                             "name": name, "content": result})
        if done:
            break

    # ---------- M2 预算耗尽兜底链 ----------
    if not submitted and not final:
        if last_draft.strip():
            final = last_draft
            force_delivered = True
            final_source = "last_check_answer"
            traj.append({"step": "forced", "action": "submit_answer",
                         "reason": "budget_exhausted"})
        else:
            salvaged = salvage_text(salvage_candidates)
            if salvaged:
                final = clean_answer(salvaged)
                degraded = True
                final_source = "salvage"
                traj.append({"step": "forced", "action": "salvage",
                             "reason": "budget_exhausted_no_draft",
                             "salvaged_chars": len(salvaged)})

    # ---------- 分类 ----------
    if truncation_steps >= 2 and not submitted:
        run_class = "truncation_loop"
    elif not submitted and not final:
        run_class = "loop_exhausted" if any_valid_call else "parse_fail"
    elif force_delivered or degraded:
        run_class = "loop_exhausted"
    elif not submitted and gate_blocked_count > 0:
        run_class = "gate_violation"
    else:
        run_class = "ok"

    # ---------- ACL 证据（WP10）----------
    acl_citation = acl_citation_evidence(final, item)

    return {"id": item["id"], "steps": steps, "checks": checks,
            "final": final, "trajectory": traj,
            "material_chars": doc_chars,
            "run_class": run_class, "dedup_hits": dedup_hits,
            "gate_blocked_count": gate_blocked_count,
            "force_delivered": force_delivered,
            "recovered_calls": recovered_calls,
            "submitted": submitted,
            "final_source": final_source,
            "truncation_steps": truncation_steps,
            "degraded": degraded,
            "has_documents": has_docs,
            "sub_scenario": item.get("sub_scenario", ""),
            "lint_passed": lint_passed,
            "lint_last": lint_last[:600],
            "no_material_noticed": no_material_noticed,
            # RAG 专属
            "retrievals": retrievals,
            "n_search": n_search,
            "prefetch_n": len(prefetch["results"]),
            "prefetch_n_raw": int(prefetch.get("n_raw") or 0),
            "prefetch_error": prefetch["error"],
            "prefetch_elapsed_ms": prefetch["elapsed_ms"],
            "search_empty": search_empty,
            "search_errors": search_errors,
            "retrieved_chars": len(retrieval_text),
            # ACL 证据（WP10：每条 query 一份，另附本条汇总与引用侧证据）
            "retrieval_acl": retrieval_acl,
            "acl_stats": acl_stats(retrieval_acl),
            "acl_citation": acl_citation}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--arm", default="weknora", choices=["weknora", "lightrag", "milvus"])
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--ids", default="")
    ap.add_argument("--items-file", default=ITEMS_FILE)
    ap.add_argument("--origin", default="")
    ap.add_argument("--overwrite", action="store_true",
                    help="重跑已有非空产物的条目（默认跳过）")
    ap.add_argument("--max-steps", type=int, default=8)
    ap.add_argument("--breaker", type=int, default=5,
                    help="连续 N 条检索报错即认为该臂挂掉并停止（默认 5）")
    # ---- WP10：答案回路的主体与 ACL 来源 ----
    ap.add_argument("--principal-role", default=ACL_DEFAULT_ROLE,
                    choices=["clerk", "reviewer", "admin"],
                    help=f"检索主体角色（默认 {ACL_DEFAULT_ROLE}）")
    ap.add_argument("--principal-department", default=ACL_DEFAULT_DEPT,
                    help=f"检索主体部门（默认 {ACL_DEFAULT_DEPT}=本部门口径；空串=未归属）")
    ap.add_argument("--principal-clearance", default=ACL_DEFAULT_CLEARANCE,
                    choices=["public", "internal", "sensitive", "secret"],
                    help=f"检索主体密级上限（默认 {ACL_DEFAULT_CLEARANCE}）")
    ap.add_argument("--acl-file", default="",
                    help="ACL JSONL 路径（默认 _wp3_e194/index/synthetic_acl.jsonl）")
    ap.add_argument("--out-root", default="",
                    help="产物根目录（默认 runs/s1-rag-<arm>；分主体重跑时用它隔离，不覆盖历史产物）")
    args = ap.parse_args()

    # ACL 必须在任何检索之前配好；缺失即拒绝启动（不静默无 ACL 跑）
    try:
        info = acl_configure(role=args.principal_role,
                             department=args.principal_department,
                             max_clearance=args.principal_clearance,
                             acl_path=args.acl_file or None)
    except (FileNotFoundError, ValueError) as exc:
        print(f"启动中止（ACL fail-closed）：{exc}")
        print("  说明：本版 runner 要求 ACL 可用；要复现无 ACL 的历史数字，"
              "请用 _wp10_acl/backup/run_s1_rag_eval.py.bak。")
        return 2
    print(f"ACL：{info['acl_path']}（{info['acl_docs']} 条）  "
          f"主体={info['principal']['role']}/{info['principal']['department'] or '-'}/"
          f"{info['principal']['max_clearance']}  "
          f"policy={info['policy_fingerprint'] or '-'}")

    src = DIR / args.items_file
    items = [json.loads(l) for l in src.read_text("utf-8").splitlines() if l.strip()]
    if args.origin:
        items = [i for i in items if i.get("origin") == args.origin]
    if args.ids:
        want = set(args.ids.split(","))
        items = [i for i in items if i["id"] in want]
    if args.limit:
        items = items[: args.limit]

    out_root = (Path(args.out_root) if args.out_root
                else DIR / "runs" / f"s1-rag-{args.arm}")
    out_root.mkdir(parents=True, exist_ok=True)

    t_arm = time.time()
    mod = arm_module(args.arm)
    warm = do_search(mod, items[0]["query"] if items else "政策")
    print(f"臂 {args.arm} 预热：{warm['elapsed_ms']:.0f}ms  "
          f"{len(warm['results'])} 条  error={warm['error'] or '-'}")

    print(f"开始 S1-RAG agent 评测：arm={args.arm} {len(items)} 条（out={out_root}）")
    ok = skipped = 0
    acl_drop_total = 0          # WP10：本轮 ACL 丢弃的检索结果条数
    acl_cite_denied = 0         # WP10：答复里出现的越权引用处数
    acl_items = []              # WP10：发生过 ACL 丢弃的 item id
    consec_err = 0
    circuit = False
    for n, item in enumerate(items, 1):
        d = out_root / item["id"]
        out_file = d / "output.md"
        if (not args.overwrite and out_file.exists()
                and out_file.read_text("utf-8").strip()):
            skipped += 1
            ok += 1
            print(f"[{n}/{len(items)}] {item['id']}  跳过（已有产物，--overwrite 可重跑）")
            continue
        if circuit:
            print(f"[{n}/{len(items)}] {item['id']}  跳过（该臂熔断）")
            continue
        t0 = time.time()
        try:
            res = run_item(item, mod, args.max_steps)
        except Exception as exc:  # noqa: BLE001
            print(f"[{n}/{len(items)}] {item['id']} 异常 {exc!r}")
            continue
        if res["prefetch_error"]:
            consec_err += 1
            if consec_err >= args.breaker:
                circuit = True
                print(f"!! 连续 {consec_err} 条检索报错，熔断该臂：{res['prefetch_error'][:160]}")
        else:
            consec_err = 0

        d.mkdir(parents=True, exist_ok=True)
        (d / "trajectory.json").write_text(
            json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
        (d / "output.md").write_text(res["final"], encoding="utf-8")
        meta = {
            "id": item["id"],
            "arm": args.arm,
            "steps": res["steps"],
            "checks": res["checks"],
            "final_chars": len(res["final"]),
            "material_chars": res["material_chars"],
            "elapsed_s": round(time.time() - t0, 1),
            "provenance": item.get("provenance", {}),
            "run_class": res["run_class"],
            "dedup_hits": res["dedup_hits"],
            "gate_blocked_count": res["gate_blocked_count"],
            "force_delivered": res["force_delivered"],
            "recovered_calls": res["recovered_calls"],
            "truncation_steps": res["truncation_steps"],
            "degraded": res["degraded"],
            "structured_ok": res["submitted"],
            "submitted": res["submitted"],
            "final_source": res["final_source"],
            "sub_scenario": res["sub_scenario"],
            "has_documents": res["has_documents"],
            "lint_passed": res["lint_passed"],
            "lint_last": res["lint_last"],
            "no_material_noticed": res["no_material_noticed"],
            # RAG 专属
            "rag_arm": args.arm,
            "n_search": res["n_search"],
            "prefetch_n": res["prefetch_n"],
            "prefetch_n_raw": res["prefetch_n_raw"],
            "prefetch_error": res["prefetch_error"],
            "prefetch_elapsed_ms": res["prefetch_elapsed_ms"],
            "search_empty": res["search_empty"],
            "search_errors": res["search_errors"],
            "retrieved_chars": res["retrieved_chars"],
            # ACL 证据（WP10）：主体 + 每条 query 一份 + 本条汇总 + 引用侧
            "acl": info,
            "retrieval_acl": res["retrieval_acl"],
            "acl_stats": res["acl_stats"],
            "acl_citation": res["acl_citation"],
        }
        (d / "meta.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        acl_drop_total += res["acl_stats"]["n_dropped"]
        acl_cite_denied += len(res["acl_citation"].get("out_of_clearance") or [])
        if res["acl_stats"]["n_dropped"]:
            acl_items.append(item["id"])
        if res["final"]:
            ok += 1
        print(f"[{n}/{len(items)}] {item['id']}  steps={res['steps']} checks={res['checks']} "
              f"chars={len(res['final'])} {meta['elapsed_s']}s run_class={res['run_class']}"
              f" sub={res['sub_scenario']} rag={res['prefetch_n']}+{res['n_search']}"
              f"{' acl_drop=' + str(res['acl_stats']['n_dropped']) if res['acl_stats']['n_dropped'] else ''}"
              f"{' nodocs' if not res['has_documents'] else ''}"
              f"{' force' if res['force_delivered'] else ''}"
              f"{' degraded' if res['degraded'] else ''}"
              f"{' trunc=' + str(res['truncation_steps']) if res['truncation_steps'] else ''}"
              f"{' lint=' + ('pass' if res['lint_passed'] else 'issues') if res['lint_passed'] is not None else ''}"
              f"{' gate=' + str(res['gate_blocked_count']) if res['gate_blocked_count'] else ''}"
              f"{' ERR' if res['prefetch_error'] else ''}")
    print(f"\n完成 {ok}/{len(items)}（跳过 {skipped}），臂 {args.arm} 总耗时 "
          f"{time.time() - t_arm:.0f}s，产物在 {out_root}"
          f"{'（已熔断）' if circuit else ''}")
    print(f"ACL：共丢弃 {acl_drop_total} 条越权/超范围检索结果"
          f"（涉及 {len(acl_items)} 条 item：{','.join(acl_items[:8]) or '-'}）；"
          f"回答里越权引用 {acl_cite_denied} 处")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
