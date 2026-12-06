"""AI 生成内容标识（G7）：显式声明行 + 文末标识块 + 零宽隐式水印。

依据：《人工智能生成合成内容标识办法》（2025-09-01 施行）对文本内容的要求——
显式标识在文本起始/末尾的适当位置加文字提示；隐式标识用于溯源（元数据/水印）。
本模块只做**确定性文本标识**：不调模型、不出网、不改写正文语义，正文逐字保留。

三层标识（全部可机检，见 `verify_mark`）：

1. **显式声明行**：正文首行 `> 【AI 生成内容】…`（人一眼可见）；
2. **文末标识块**：`---` 之后一行元数据（任务、版本、文件、复核人、定稿时间、内容摘要），
   供审计与抽样核对；
3. **零宽隐式水印**：正文末尾一段不可见字符，编码 `sha256(正文)[:16]`。
   改动正文而不改水印 → `verify_mark` 判 `watermark_ok=False`（防"贴了标识再改内容"）。

为什么水印编码"正文摘要"而不是"任务号"：要能自证"标识与内容绑定"。任务号写在可见的
标识块里即可；水印只回答"这份正文有没有被改过"。

用法：
    from scenarios.ai_marking import apply_mark, verify_mark
    marked = apply_mark(draft, task_id="task-0001", revision=2, artifact="final.md",
                        approver="reviewer-01", finalized_at="2026-11-30T21:00:00")
    verify_mark(marked)["ok"]  # True
"""

from __future__ import annotations

import hashlib
import re
from typing import Any, Mapping

#: 显式标识固定前缀（机检锚点，改动须同步 `verify_mark`）
AI_LABEL = "【AI 生成内容】"
DECLARATION_PREFIX = f"> {AI_LABEL}本件由人工智能（AI）生成"
#: 有复核人时的首行声明（正文首行，Markdown 引用块，渲染后人眼可见）
DECLARATION_LINE = (
    f"{DECLARATION_PREFIX}，已经人工复核；"
    "复核记录见审批台审计链，引用与转发请保留本标识。"
)
#: **无复核人**时的首行声明：不得声称"已复核"（历史产物/抽样核对走这一句）
DECLARATION_LINE_UNREVIEWED = (
    f"{DECLARATION_PREFIX}；复核状态见文末标识块，引用与转发请保留本标识。"
)
#: 文末标识块的机检标记
FOOTER_MARKER = "G7-AI-MARK-V1"
#: 标识版本（与 FOOTER_MARKER 一起进审计留痕）
MARK_VERSION = "g7-mark-v1"
#: 正文与标识块之间的分隔线
FOOTER_SEPARATOR = "\n\n---\n"

_ZERO = "\u200b"  # ZERO WIDTH SPACE  → bit 0
_ONE = "\u200c"  # ZERO WIDTH NON-JOINER → bit 1
_EDGE = "\u2063"  # INVISIBLE SEPARATOR → 水印定界符
_WM_RE = re.compile(_EDGE + "([" + _ZERO + _ONE + "]+)" + _EDGE)


def _normalize(text: str) -> str:
    """换行归一：Windows 文本模式读回会把 `\\r\\n` 折成 `\\n`，摘要必须两边一致。"""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def content_digest(body: str) -> str:
    """正文摘要（16 位十六进制）。正文按"换行归一 + 去首尾空行"处理。"""
    normalized = _normalize(body).strip("\n")
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]


def _encode(digest: str) -> str:
    bits = "".join(f"{int(ch, 16):04b}" for ch in digest)
    return _EDGE + "".join(_ONE if b == "1" else _ZERO for b in bits) + _EDGE


def _decode(text: str) -> str | None:
    match = _WM_RE.search(text)
    if not match:
        return None
    bits = "".join("1" if ch == _ONE else "0" for ch in match.group(1))
    if len(bits) % 4:
        return None
    try:
        return "".join(f"{int(bits[i : i + 4], 2):x}" for i in range(0, len(bits), 4))
    except ValueError:
        return None


def footer_line(
    *,
    task_id: str,
    revision: int,
    artifact: str,
    scenario: str = "",
    approver: str = "",
    finalized_at: str = "",
    digest: str = "",
) -> str:
    parts = [
        f"AI 标识：{FOOTER_MARKER}",
        f"标识版本：{MARK_VERSION}",
        "生成方式：AI 生成 + 人工复核" if approver else "生成方式：AI 生成（本副本未附复核人）",
        f"任务：{task_id}",
        f"版本：r{int(revision):04d}",
        f"文件：{artifact}",
    ]
    if scenario:
        parts.append(f"场景：{scenario}")
    parts.append(f"复核人：{approver or '（见审批台复核记录）'}")
    parts.append(f"定稿时间：{finalized_at or '（未定稿）'}")
    if digest:
        parts.append(f"内容摘要：sha256:{digest}")
    return " ｜ ".join(parts)


def apply_mark(
    content: str,
    *,
    task_id: str,
    revision: int,
    artifact: str,
    scenario: str = "",
    approver: str = "",
    finalized_at: str = "",
) -> str:
    """给一份正文加三层标识；正文逐字保留（不做任何替换/裁剪）。

    有 `approver` 才写"已经人工复核"；没有复核人时写"复核状态见文末"——
    **不替历史产物/抽样核对编一个复核人**。
    """
    body = str(content)
    digest = content_digest(body)
    footer = footer_line(
        task_id=task_id,
        revision=revision,
        artifact=artifact,
        scenario=scenario,
        approver=approver,
        finalized_at=finalized_at,
        digest=digest,
    )
    declaration = DECLARATION_LINE if approver else DECLARATION_LINE_UNREVIEWED
    return f"{declaration}\n\n{body}{_encode(digest)}{FOOTER_SEPARATOR}{footer}\n"


def _split_declaration(text: str) -> tuple[bool, str]:
    """拆掉首行声明与其后的一个空行；返回 (是否有声明, 余下文本)。"""
    body = str(text)
    lines = body.split("\n")
    index = 0
    while index < len(lines) and not lines[index].strip():
        index += 1
    if index >= len(lines) or not lines[index].startswith(DECLARATION_PREFIX):
        return False, body
    rest_start = index + 1
    if rest_start < len(lines) and not lines[rest_start].strip():
        rest_start += 1
    return True, "\n".join(lines[rest_start:])


def strip_mark(text: str) -> str:
    """去掉三层标识，还原正文（用于"标识不改正文"的核对）。"""
    _had, body = _split_declaration(text)
    if FOOTER_SEPARATOR in body:
        body = body.split(FOOTER_SEPARATOR, 1)[0]
    return _WM_RE.sub("", body)


def verify_mark(text: str) -> dict[str, Any]:
    """机检三层标识；`ok` 为三项全过。

    返回：`declaration_ok` / `footer_ok` / `watermark_ok` / `digest_match` / `ok` / `detail`。
    """
    body = str(text or "")
    declaration_ok = body.lstrip().startswith(DECLARATION_PREFIX)
    footer_ok = FOOTER_MARKER in body and MARK_VERSION in body
    decoded = _decode(body)
    stripped = strip_mark(body)
    expected = content_digest(stripped)
    watermark_ok = decoded is not None
    digest_match = decoded == expected
    detail = {
        "decoded_digest": decoded,
        "expected_digest": expected,
        "chars": len(body),
    }
    return {
        "declaration_ok": declaration_ok,
        "footer_ok": footer_ok,
        "watermark_ok": watermark_ok,
        "digest_match": digest_match,
        "ok": bool(declaration_ok and footer_ok and watermark_ok and digest_match),
        "detail": detail,
    }


#: 抽样表/报告的固定列（导出侧与核对侧共用，避免两套口径）
MARKING_FIELDS: tuple[str, ...] = (
    "declaration_ok",
    "footer_ok",
    "watermark_ok",
    "digest_match",
)


def marking_row(text: str) -> Mapping[str, bool]:
    """抽样表一行：只取四项布尔值。"""
    result = verify_mark(text)
    return {name: bool(result[name]) for name in MARKING_FIELDS}


__all__ = [
    "AI_LABEL",
    "DECLARATION_LINE",
    "DECLARATION_LINE_UNREVIEWED",
    "DECLARATION_PREFIX",
    "FOOTER_MARKER",
    "FOOTER_SEPARATOR",
    "MARK_VERSION",
    "MARKING_FIELDS",
    "apply_mark",
    "content_digest",
    "footer_line",
    "marking_row",
    "strip_mark",
    "verify_mark",
]
