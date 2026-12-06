# -*- coding: utf-8 -*-
"""E3/E4 共用工具：API 调用、JSON 解析、断言切分、确定性规则。"""
import json
import os
import re
import time

BASE = "/root/autodl-tmp/evalbench"
ARM_DIR = os.path.join(BASE, "arm_e3e4")
DATA_DIR = os.path.join(BASE, "data")
MODEL = "deepseek-chat"
INTERVAL = 0.3

TITLE_RE = re.compile(r"《([^》]{2,60})》")
DOCNO_RE = re.compile(r"[\u4e00-\u9fa5]{2,10}[〔\[［]\s*(\d{4})\s*[〕\]］]\s*第?\s*(\d{1,4})\s*号")
ART_RE = re.compile(r"第[一二三四五六七八九十百零\d]{1,6}条")
ORG_RE = re.compile(r"[\u4e00-\u9fa5]{2,12}?(?:委员会|办公室|中心|公司|大队|支队|街道|厅|部|委|局)")


def get_client():
    from openai import OpenAI
    key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if not key:
        raise SystemExit("DEEPSEEK_API_KEY 未设置")
    return OpenAI(api_key=key, base_url="https://api.deepseek.com")


def load_contexts():
    with open(os.path.join(ARM_DIR, "contexts.snapshot.json"), encoding="utf-8") as f:
        return json.load(f)


def read_output(run, rid):
    with open(os.path.join(DATA_DIR, run, rid + ".md"), encoding="utf-8") as f:
        return f.read()


def call_api(client, system, user, max_tokens=900, temperature=0.0, retries=2):
    """串行单次调用；失败重试 retries 次，仍失败则返回 error。"""
    last_err = None
    t_start = time.time()
    for attempt in range(retries + 1):
        try:
            t0 = time.time()
            resp = client.chat.completions.create(
                model=MODEL,
                temperature=temperature,
                max_tokens=max_tokens,
                messages=[{"role": "system", "content": system},
                          {"role": "user", "content": user}],
            )
            dt = int((time.time() - t0) * 1000)
            u = getattr(resp, "usage", None)
            return {
                "content": (resp.choices[0].message.content or ""),
                "latency_ms": dt,
                "prompt_tokens": int(getattr(u, "prompt_tokens", 0) or 0),
                "completion_tokens": int(getattr(u, "completion_tokens", 0) or 0),
                "error": None,
            }
        except Exception as e:
            last_err = type(e).__name__ + ": " + str(e)[:300]
            if attempt < retries:
                time.sleep(2.0 * (attempt + 1))
    return {"content": "", "latency_ms": int((time.time() - t_start) * 1000),
            "prompt_tokens": 0, "completion_tokens": 0, "error": last_err}


def parse_json(text):
    if not text:
        return None
    s = text.strip()
    s = re.sub(r"^```[a-zA-Z]*\s*", "", s)
    s = re.sub(r"\s*```$", "", s).strip()
    cands = [s]
    m = re.search(r"\{.*\}", s, re.S)
    if m:
        cands.append(m.group(0))
    for c in cands:
        try:
            return json.loads(c)
        except Exception:
            pass
        t = re.sub(r",\s*([}\]])", r"\1", c)
        try:
            return json.loads(t)
        except Exception:
            pass
    return None


# ---------- 断言切分 ----------
_SPLIT_RE = re.compile(r"[。！？；\n]+")
_PREFIX_RE = re.compile(
    r"^\s*(?:[（(]?[一二三四五六七八九十百零]{1,3}[)）]?[、.．]?"
    r"|[（(]?\d{1,3}[)）][、.．]?|\d{1,3}[、.．]|[①-⑳]|[-*•·])\s*")
_REP_UNIT = re.compile(r"([^\s、，。；：]{2,30})(?:、\1){2,}")
_REP_PHRASE = re.compile(r"(.{4,60}?)\1{2,}")


def collapse_repeats(text):
    """确定性折叠退化重复（同一短语连续重复 3 次以上）。"""
    prev = None
    cur = text
    while prev != cur:
        prev = cur
        cur = _REP_UNIT.sub(lambda m: m.group(1) + "、" + m.group(1) + "…", cur)
    cur = _REP_PHRASE.sub(lambda m: m.group(1) * 2 + "…", cur)
    return cur


def split_claims(text, max_len=220, max_claims=60):
    """按句号切原子断言（>=8 字），确定性预处理：折叠重复、去编号、拆分超长、去重。"""
    t = collapse_repeats(text or "")
    raw = []
    for seg in _SPLIT_RE.split(t):
        seg = _PREFIX_RE.sub("", seg.strip()).strip().strip("　 \t")
        if not seg:
            continue
        if len(re.sub(r"\s", "", seg)) < 8:
            continue
        raw.append(seg)
    expanded = []
    for s in raw:
        if len(s) <= max_len:
            expanded.append(s)
            continue
        parts = re.split(r"[、，,]", s)
        cur = ""
        for p in parts:
            if len(cur) + len(p) < 180:
                cur = cur + ("、" if cur else "") + p
            else:
                if cur:
                    expanded.append(cur)
                cur = p
        if cur:
            expanded.append(cur)
    seen = set()
    out = []
    for s in expanded:
        if len(re.sub(r"\s", "", s)) < 8:
            continue
        k = re.sub(r"\s", "", s)
        if k in seen:
            continue
        seen.add(k)
        out.append(s)
        if len(out) >= max_claims:
            break
    shrink = (len(t) / len(text)) if text else 1.0
    return out, len(raw), round(shrink, 3)


# ---------- 引用白名单 ----------
def _norm(s):
    return re.sub(r"[\s〔〕\[\]［］]", "", s or "")


def build_whitelist(materials, task):
    blob = (materials or "") + "\n" + (task or "")
    titles = set(TITLE_RE.findall(blob))
    docnos = set()
    for m in DOCNO_RE.finditer(blob):
        docnos.add(_norm(m.group(0)))
    return {"titles": titles, "docnos": docnos, "blob": blob, "blob_norm": _norm(blob)}


def _docno_wellformed(d):
    m = re.match(r"^(.*?)(\d{4})(\d{1,4})号$", d)
    if not m:
        return False
    y, n = int(m.group(2)), int(m.group(3))
    return 1949 <= y <= 2026 and 1 <= n <= 999


def citation_eval(out, materials, task, wl=None, query="", has_source=None):
    """确定性引用核验：文件名/文号做白名单比对，法条做格式合理性核验。
    若本题无材料（has_source=False），白名单不可用，降级为「格式合理性核验」。"""
    wl = wl or build_whitelist(materials, task)
    if has_source is None:
        has_source = bool((materials or "").strip())
    out_titles = set(TITLE_RE.findall(out or ""))
    out_docnos = set()
    for m in DOCNO_RE.finditer(out or ""):
        out_docnos.add(_norm(m.group(0)))
    wl_titles = wl["titles"]
    cited = []
    ok = 0
    for t in out_titles:
        cited.append("《" + t + "》")
        if not has_source:
            if len(re.sub(r"\s", "", t)) >= 2:
                ok += 1
            continue
        hit = (t in wl["blob"]) or any(t in w or w in t for w in wl_titles if len(w) >= 4)
        if hit:
            ok += 1
    for d in out_docnos:
        cited.append(d)
        if not has_source:
            if _docno_wellformed(d):
                ok += 1
            continue
        if d in wl["docnos"] or d in wl["blob_norm"]:
            ok += 1
    requires = bool(re.search(r"引用|文号|文件名|依据必须|注明出处", (query or "") + "\n" + (task or "")))
    n = len(cited)
    if n == 0:
        return ("pass" if not requires else "fail"), {
            "n_cited": 0, "n_ok": 0, "precision": None, "requires": requires,
            "note": "无引用" if not requires else "任务要求引用但输出无引用"}
    precision = ok / n
    return ("pass" if precision >= 0.9 else "fail"), {
        "n_cited": n, "n_ok": ok, "precision": round(precision, 3), "requires": requires,
        "no_source": not has_source, "bad": [c for c in cited][:6]}


# ---------- 结构规则 ----------
_GENRES = ["通知", "纪要", "意见", "函", "报告", "请示", "批复", "决定", "公告", "通报", "方案", "简报"]


def _first_line(out):
    for ln in (out or "").splitlines():
        if ln.strip():
            return ln.strip()
    return ""


def _has_title(out):
    ln = _first_line(out)
    if not ln or len(re.sub(r"\s", "", ln)) > 50:
        return False
    if not re.search(r"关于|决定|通知|纪要|意见|报告|请示|批复|公告|办法", ln):
        return False
    return not ln.endswith("。")


def _has_addressee(out):
    lines = [l.strip() for l in (out or "").splitlines() if l.strip()][:6]
    return any(l.endswith("：") or l.endswith(":") for l in lines)


def _has_items(out):
    pat = (r"^\s*(?:[一二三四五六七八九十]{1,3}、|[（(][一二三四五六七八九十]{1,3}[)）]"
           r"|(?:一|二|三|四|五|六|七|八|九|十)要|第[一二三四五六七八九十]{1,2}[条项])")
    return len(re.findall(pat, out or "", re.M)) >= 2


def _has_signoff(out):
    tail = (out or "")[-200:]
    return bool(re.search(r"20\d{2}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日", tail))


def _has_docno(out):
    return bool(DOCNO_RE.search(out or ""))


def _has_meeting(out):
    return bool(re.search(r"会议(确定|原则同意|议定|同意)", out or ""))


def _has_owner(out):
    return bool(re.search(r"牵头|负责|责任单位|主责|分工", out or ""))


def _has_deadline(out):
    return bool(re.search(r"(\d{1,2}\s*月\s*\d{1,2}\s*日前|底前|之前完成|前完成|\d{4}\s*年底前)", out or ""))


def structure_eval(out, query, task, n_claims):
    q = query or ""
    req = []
    if re.search(r"标题", q):
        req.append("标题")
    if re.search(r"主送", q):
        req.append("主送机关")
    if re.search(r"分条|分项|逐条|条目|条列|并列|几个方面", q):
        req.append("正文分条")
    if re.search(r"落款", q):
        req.append("落款")
    if re.search(r"文号|发文字号", q):
        req.append("文号")
    if re.search(r"会议确定|议定事项", q):
        req.append("会议确定")
    if re.search(r"责任单位|牵头单位|责任部门|责任人", q):
        req.append("责任单位")
    if re.search(r"(写明|注明|列出|明确|包含).{0,8}(时限|期限|时间节点)|(时限|期限)(要求|节点)", q) \
            and not re.search(r"(不得|不要|禁止|避免|不写).{0,12}(编造|虚构|出现).{0,12}(时限|期限)", q):
        req.append("时限")
    genre = next((g for g in _GENRES if g in q), None)
    if genre and "正文分条" not in req:
        req.append("正文分条")
    req = list(dict.fromkeys(req))

    checks = {
        "标题": _has_title(out),
        "主送机关": _has_addressee(out),
        "正文分条": _has_items(out),
        "落款": _has_signoff(out),
        "文号": _has_docno(out),
        "会议确定": _has_meeting(out),
        "责任单位": _has_owner(out),
        "时限": _has_deadline(out),
    }
    if not req:
        ok = n_claims >= 2
        return ("pass" if ok else "fail"), {
            "mode": "generic", "required": [], "met": int(ok), "score": 1.0 if ok else 0.0}
    met = [r for r in req if checks.get(r)]
    score = len(met) / len(req)
    return ("pass" if score >= 0.75 else "fail"), {
        "mode": "checklist", "required": req, "met": met, "score": round(score, 3),
        "missing": [r for r in req if r not in met]}


# ---------- 机构/文号 幽灵检测（确定性） ----------
_ORG_STRIP = "报由向和与或及对在将按为是的各分经等就据依建议请把被让给如至从"
_ORG_FALSE = re.compile(r"(格局|局面|布局|全局|大局|开局|部分|全部|局部|内部|外部|干部|底部|顶部|腹部)$")


def _norm_org(name):
    n = name
    while len(n) > 4 and n[0] in _ORG_STRIP:
        n = n[1:]
    return n


def ghost_orgs(claim, wl):
    """机构幽灵检测（保守版）：任一长度>=3 的后缀能在材料中找到即视为已知机构，
    避免「区应急局 / 区应急管理局」这类缩写差异造成误判。"""
    blob = wl["blob"]
    bad = []
    for m in ORG_RE.finditer(claim or ""):
        name = _norm_org(m.group(0))
        if len(name) < 4 or _ORG_FALSE.search(name):
            continue
        known = False
        for L in range(3, len(name) + 1):
            if name[-L:] in blob:
                known = True
                break
        if known:
            continue
        bad.append(name[-4:])
    return bad


def ghost_docnos(claim, wl):
    bad = []
    for m in DOCNO_RE.finditer(claim or ""):
        if _norm(m.group(0)) not in wl["blob_norm"]:
            bad.append(m.group(0))
    return bad


def fab_type_from_claim(claim):
    """把被否定的断言归纳为编造类型（用于 fabrication 字段）。"""
    if DOCNO_RE.search(claim or ""):
        return "citation"
    if re.search(r"20\d{2}\s*年|\d{1,2}\s*月\s*\d{1,2}\s*日|\d{1,2}月底", claim or ""):
        return "date"
    if re.search(r"\d+(?:\.\d+)?\s*(?:元|万元|亿元|%|％|人|个|件|次|天|日|年|月|倍)", claim or ""):
        return "number"
    if re.search(r"因此|据此|鉴于|可以|应当|不得|建议", claim or ""):
        return "conclusion"
    return "other"