"""PII 最小化 + "原文不落盘"的最后一公里（G5 日志合规）。

分工写在最前面，避免后续被误用：

1. **值层脱敏**（正则可判定）：身份证、手机号、固话、邮箱、API key。
2. **键层脱敏**（键名可判定）：`姓名 / 联系人 / 电话 / 身份证 / 邮箱 / 地址` 这类
   字段名本身就是 PII 的键，**整值屏蔽**——不猜内容，因为姓名无法用正则可靠识别。
3. **不猜"长文本=正文"**：正文入口不靠正则兜底，而是靠 ingest 侧**根本不存原文**
   （`describe_value()` 把任意工具结果压成 `chars/keys/sha256` 三元组）。
   用"长度阈值"判正文会把 `trajectory_keys`（320 字符的字段名列表）误杀，
   所以这里不做长度启发式。

落盘路径：`obs/store.py` 的三个写入口（span attrs / link evidence / event payload）
在 `canonical_json` 之前统一过 `scrub_attrs()`——任何写入路径都覆盖，不依赖调用方自觉。

检测器（`pii_find`）与脱敏器（`scrub_text`）**同一套规则**，
这样抽样报告判"PII 条数"与线上脱敏口径一致，不会出现"报告说没有、脱敏器说命中"。
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Mapping

#: 屏蔽后的占位符（与 `obs/sample.py` / `training/dataset.py` 同形，便于跨模块 grep）
MASK = "<REDACTED>"

# 规则顺序：先长后短。身份证 18 位必须排在手机号前，否则会被手机号规则切碎。
# 18 位 = 6 位地址码 + 8 位出生日期 + 3 位顺序码 + 1 位校验位；
# 出生日期段要求合法年月日（19xx/20xx），把"任意 18 位数字"排除掉，
# 避免误伤 64 位十六进制摘要里恰好连续出现的数字串。
PII_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "id_card",
        re.compile(
            r"(?<!\d)\d{6}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?!\d)"
        ),
    ),
    ("phone", re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")),
    # 固话（区号-号码）：公文"联系方式块"是真实存在的 PII 形态（0871-12345678）
    ("landline", re.compile(r"(?<!\d)0\d{2,3}-\d{7,8}(?!\d)")),
    ("email", re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")),
    ("api_key", re.compile(r"\bsk-[A-Za-z0-9]{8,}\b")),
)

#: 键名本身就是 PII 的字段（小写精确匹配）。命中后**整值屏蔽**。
SENSITIVE_KEYS: frozenset[str] = frozenset(
    {
        "name",
        "full_name",
        "real_name",
        "nickname",
        "contact",
        "contact_name",
        "contact_person",
        "person",
        "person_name",
        "user_name",
        "phone",
        "mobile",
        "tel",
        "telephone",
        "phone_number",
        "id_card",
        "id_no",
        "id_number",
        "email",
        "address",
        "联系人",
        "姓名",
        "电话",
        "手机号",
        "身份证号",
        "邮箱",
        "地址",
    }
)

#: 技术键：即使命中 `*name` 形态也**不**按键屏蔽（它们存的是工具/模型/文件标识）。
TECHNICAL_KEYS: frozenset[str] = frozenset(
    {
        "tool",
        "tool_name",
        "tool_name_mapped",
        "gateway_tool",
        "model",
        "model_name",
        "model_id",
        "scenario",
        "scenario_name",
        "stage",
        "artifact",
        "artifact_path",
        "path",
        "file",
        "file_name",
        "span_name",
        "rule",
        "rule_name",
        "kind",
        "action",
        "source",
        "chain",
        "session",
        "session_id",
        "trace_id",
        "task_id",
        "tenant_id",
        "audit_kind",
        "provider",
        "engine",
        "stage_name",
    }
)

#: `*_name` 后缀里，只有这些前缀算"人"。
PERSONAL_NAME_PREFIXES: frozenset[str] = frozenset(
    {"contact", "person", "user", "real", "full", "customer", "client", "reviewer", "submitter"}
)


def _normalize_key(key: Any) -> str:
    return str(key).strip().lower()


def pii_key_is_sensitive(key: Any) -> bool:
    """键名是否本身即 PII（`姓名/联系人/电话/…`）。"""
    k = _normalize_key(key)
    if k in TECHNICAL_KEYS:
        return False
    if k in SENSITIVE_KEYS:
        return True
    if k.endswith("_name"):
        prefix = k[:-5]
        return prefix in PERSONAL_NAME_PREFIXES
    return False


#: 判定「这段数字是不是落在一个摘要里」用的 token 字符集
_TOKEN_CHARS = frozenset(
    "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_:.-"
)
_HEX_ONLY = re.compile(r"[0-9a-f]+")


def _token_bounds(text: str, start: int, end: int) -> tuple[int, int]:
    left = start
    while left > 0 and text[left - 1] in _TOKEN_CHARS:
        left -= 1
    right = end
    while right < len(text) and text[right] in _TOKEN_CHARS:
        right += 1
    return left, right


def _is_digest_like(token: str) -> bool:
    """token 是否是一个摘要/十六进制串（不是人写的号码）。

    这条守卫是必须的：`sha256:` 摘要里偶尔会出现"1[3-9] + 9 位数字"的连续片段，
    不加守卫会把它误判成手机号——既会让抽样报告出现假阳性，
    也会让 `scrub_text()` 把摘要本身改掉（破坏 join 的 digest 比对）。
    纯数字长串（18 位身份证）**不算**摘要，仍会被识别。
    """
    low = token.strip().lower()
    if low.startswith("sha256:"):
        return True
    core = low.split(":", 1)[-1]
    if len(core) >= 16 and _HEX_ONLY.fullmatch(core) and re.search(r"[a-f]", core):
        return True
    return False


def _iter_findings(text: str):
    """按规则顺序产出 (规则名, match)，跳过落在摘要里的假阳性。"""
    for name, pattern in PII_RULES:
        for match in pattern.finditer(text):
            left, right = _token_bounds(text, match.start(), match.end())
            if _is_digest_like(text[left:right]):
                continue
            yield name, match


def pii_find(text: Any) -> dict[str, int]:
    """只检测、不改写。返回 {规则名: 命中次数}；非字符串返回空。"""
    if not isinstance(text, str) or not text:
        return {}
    hits: dict[str, int] = {}
    for name, _match in _iter_findings(text):
        hits[name] = hits.get(name, 0) + 1
    return hits


def scrub_text(text: str) -> tuple[str, dict[str, int]]:
    """返回 (脱敏后文本, 命中数)。空输入原样返回。"""
    if not text:
        return text, {}
    hits: dict[str, int] = {}
    out = text
    for name, pattern in PII_RULES:
        def _sub(match: re.Match[str], _name: str = name) -> str:
            left, right = _token_bounds(out, match.start(), match.end())
            if _is_digest_like(out[left:right]):
                return match.group(0)
            hits[_name] = hits.get(_name, 0) + 1
            return MASK

        out = pattern.sub(_sub, out)
    return out, hits


def scrub_attrs(obj: Any) -> tuple[Any, dict[str, int]]:
    """递归脱敏 dict/list/str：先按键名整值屏蔽，再对剩余字符串做值层脱敏。"""
    hits: dict[str, int] = {}

    def _bump(key: str, count: int = 1) -> None:
        if count:
            hits[key] = hits.get(key, 0) + count

    def walk(value: Any, key: Any = None) -> Any:
        if isinstance(value, str):
            if pii_key_is_sensitive(key):
                _bump(f"key:{_normalize_key(key)}")
                return MASK
            new, h = scrub_text(value)
            for name, count in h.items():
                _bump(name, count)
            return new
        if isinstance(value, list):
            return [walk(item, key) for item in value]
        if isinstance(value, tuple):
            return [walk(item, key) for item in value]
        if isinstance(value, Mapping):
            return {str(k): walk(v, k) for k, v in value.items()}
        return value

    return walk(obj), hits


def sha256_hex(value: str) -> str:
    """`sha256:<hex>`，与 ingest 侧 `_digest` 同形。"""
    return "sha256:" + hashlib.sha256(value.encode("utf-8")).hexdigest()


def _shape_keys(value: Any, *, depth: int = 0, max_depth: int = 3, prefix: str = "") -> list[str]:
    """收集键路径（`detail.draft_md`），只到 `max_depth` 层，**不取任何值**。"""
    if depth >= max_depth or not isinstance(value, Mapping):
        return []
    out: list[str] = []
    for key, child in value.items():
        path = f"{prefix}{key}"
        out.append(path)
        if isinstance(child, Mapping):
            out.extend(_shape_keys(child, depth=depth + 1, max_depth=max_depth, prefix=f"{path}."))
        elif isinstance(child, (list, tuple)) and child and isinstance(child[0], Mapping):
            out.extend(
                _shape_keys(child[0], depth=depth + 1, max_depth=max_depth, prefix=f"{path}[].")
            )
    return out


def describe_value(value: Any, *, max_keys: int = 12) -> str | None:
    """把任意"工具结果"压成不含原文的摘要（正文入口的唯一出口）。

    - `None` → `None`
    - JSON object → `<json keys=<排序后的键路径>;chars=N;sha256=…>`
    - JSON array → `<json array;len=N;chars=N;sha256=…>`
    - 其它（含纯文本/公文正文）→ `<text;chars=N;sha256=…>`

    **只保留字符数、键路径、摘要**：既能让审计员看出"这次返回了什么形状"
    （例如 `detail.draft_md` 说明写了一份公文初稿），又不可能把正文带进日志库。
    """
    if value is None:
        return None
    if isinstance(value, (dict, list, tuple)):
        text = json.dumps(value, ensure_ascii=False, default=str)
        if isinstance(value, Mapping):
            keys = sorted(_shape_keys(value))
            shown = ",".join(keys[:max_keys]) + ("…" if len(keys) > max_keys else "")
            return f"<json keys={shown};chars={len(text)};sha256={sha256_hex(text)}>"
        return f"<json array;len={len(value)};chars={len(text)};sha256={sha256_hex(text)}>"
    text = str(value)
    stripped = text.strip()
    if stripped[:1] in ("{", "["):
        try:
            parsed = json.loads(stripped)
        except (TypeError, ValueError):
            parsed = None
        if isinstance(parsed, (dict, list)):
            return describe_value(parsed, max_keys=max_keys)
    return f"<text;chars={len(text)};sha256={sha256_hex(text)}>"


__all__ = [
    "MASK",
    "PII_RULES",
    "SENSITIVE_KEYS",
    "TECHNICAL_KEYS",
    "describe_value",
    "pii_find",
    "pii_key_is_sensitive",
    "scrub_attrs",
    "scrub_text",
    "sha256_hex",
]
