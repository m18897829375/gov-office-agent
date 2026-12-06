"""C5 prompt 渲染：模板 + 输入 JSON + 审核意见/上一版 + 指纹。

注意：模板目录是 `scenarios/prompts/`（C1 的 .md 文件），因此本模块命名为
`prompting.py`，避免 `prompts.py` 与同名数据目录冲突。
S2 使用“正文 + 系统装配”版本（body），标题/主送/联系方式/落款/日期由
`scenarios/validators.py` 的装配逻辑生成。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from gov_harness.models import text_digest

PROMPT_DIR = Path(__file__).resolve().parent / "prompts"
TEMPLATE_DIR = Path(__file__).resolve().parent / "templates"

PROMPT_FILES: dict[str, tuple[str, str]] = {
    "S1": ("S1-policy-qa.v0.md", "S1-policy-qa.v0"),
    "S2": ("S2-doc-draft.body.v0.md", "S2-doc-draft.body.v0"),
    "S3": ("S3-minutes.v0.md", "S3-minutes.v0"),
}
S2_FULL_FILE = ("S2-doc-draft.v0.md", "S2-doc-draft.v0")
S2_TEMPLATE_FILE = "S2-notice.v0.md"

#: 与 eval-v1 baseline 相同的 max_tokens 口径
MAX_TOKENS: dict[str, int] = {"S1": 1024, "S2": 2048, "S3": 3072}

PROMPT_VERSIONS: dict[str, str] = {key: value[1] for key, value in PROMPT_FILES.items()}


class PromptError(RuntimeError):
    """模板缺失/渲染失败。"""


@dataclass(frozen=True)
class RenderedPrompt:
    text: str
    version: str
    fingerprint: str
    template_sha256: str
    path: str


def normalize_scenario(value: str) -> str:
    key = str(value or "").strip().upper()
    if key not in PROMPT_FILES:
        raise PromptError(f"unknown scenario: {value!r}; allowed={list(PROMPT_FILES)}")
    return key


def _read(path: Path) -> str:
    if not path.is_file():
        raise PromptError(f"prompt file not found: {path}")
    return path.read_text(encoding="utf-8")


def render_prompt(
    scenario_key: str,
    input_data: dict[str, Any],
    *,
    feedback: str | None = None,
    previous: dict[str, Any] | None = None,
    stage: str = "initial",
    full: bool = False,
) -> RenderedPrompt:
    key = normalize_scenario(scenario_key)
    file_name, version = S2_FULL_FILE if (key == "S2" and full) else PROMPT_FILES[key]
    template = _read(PROMPT_DIR / file_name)
    template_sha = text_digest(template)

    text = template.replace(
        "{{INPUT_JSON}}",
        json.dumps(input_data, ensure_ascii=False, indent=2, sort_keys=True),
    )
    if "{{TEMPLATE}}" in text:
        text = text.replace("{{TEMPLATE}}", _read(TEMPLATE_DIR / S2_TEMPLATE_FILE))

    feedback_block = ""
    if feedback and feedback.strip():
        feedback_block += f"\n## 审核意见\n{feedback.strip()}\n"
    if previous:
        content = str(previous.get("content") or "").strip()
        validation = previous.get("validation")
        if content:
            feedback_block += "\n## 上一版正文\n```text\n" + content + "\n```\n"
        if validation:
            feedback_block += (
                "\n## 上一版校验\n```json\n"
                + json.dumps(validation, ensure_ascii=False, indent=2, sort_keys=True)
                + "\n```\n"
            )
        output = previous.get("output")
        if output and key != "S2":
            feedback_block += (
                "\n## 上一版结构化输出\n```json\n"
                + json.dumps(output, ensure_ascii=False, indent=2, sort_keys=True)
                + "\n```\n"
            )
    if "{{FEEDBACK}}" in text:
        text = text.replace("{{FEEDBACK}}", feedback_block)
    elif feedback_block:
        text = text + "\n" + feedback_block

    return RenderedPrompt(
        text=text,
        version=version,
        fingerprint=text_digest(text),
        template_sha256=template_sha,
        path=str(PROMPT_DIR / file_name),
    )


def prompt_versions() -> dict[str, str]:
    return dict(PROMPT_VERSIONS)


def prompt_templates() -> dict[str, str]:
    return {
        "S1": str(PROMPT_DIR / PROMPT_FILES["S1"][0]),
        "S2": str(PROMPT_DIR / PROMPT_FILES["S2"][0]),
        "S3": str(PROMPT_DIR / PROMPT_FILES["S3"][0]),
    }


__all__ = [
    "MAX_TOKENS",
    "PROMPT_DIR",
    "PROMPT_FILES",
    "PROMPT_VERSIONS",
    "PromptError",
    "RenderedPrompt",
    "normalize_scenario",
    "prompt_templates",
    "prompt_versions",
    "render_prompt",
]
