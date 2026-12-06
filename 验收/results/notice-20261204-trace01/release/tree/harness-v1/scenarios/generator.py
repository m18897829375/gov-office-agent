"""场景生成器接口 + C3 夹具生成器。

- `GenerationResult`：生成器返回的正文、结构化输出、校验、请求号、prompt 版本/指纹；
- `ScenarioGenerator`：协议；C5 的 `RealGenerator`（真引擎 + eval-v1 校验）实现同一协议；
- `FixtureGenerator`：**只用于 C3 契约测试与 C4 UI 演示**，读 C1 的合成样例；
  `describe()` 明确 `mock=True`，不得当作真引擎证据。
"""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from gov_harness.models import text_digest

SCENARIO_DIR = Path(__file__).resolve().parent
FIXTURES_DIR = SCENARIO_DIR / "e2e" / "fixtures"

SCENARIO_KEYS: tuple[str, ...] = ("S1", "S2", "S3")
SCENARIO_EVAL_NAMES: dict[str, str] = {
    "S1": "policy_qa",
    "S2": "doc_draft",
    "S3": "minutes",
}
SCENARIO_NAMES: dict[str, str] = {
    "S1": "政策法规问答",
    "S2": "公文初稿",
    "S3": "会议纪要",
}
PROMPT_VERSIONS: dict[str, str] = {
    "S1": "S1-policy-qa.v0",
    "S2": "S2-doc-draft.v0",
    "S3": "S3-minutes.v0",
}


class GenerationError(RuntimeError):
    """生成失败（引擎不可达/输出不可解析等）；API 映射 502。"""


@dataclass(frozen=True)
class GenerationResult:
    content: str
    output: dict[str, Any]
    validation: dict[str, Any]
    request_id: str
    prompt_version: str
    prompt_fingerprint: str
    model: str = "fixture"
    mock: bool = True
    #: D3：正文是否**已经**由生成器（DSH 会话里的业务写工具）落进 review 任务。
    #: `True` 时 `ScenarioService.create()/revise()` 不再二次落稿，只回读组装。
    committed: bool = False
    #: D3：`committed=True` 时对应的业务任务号（旧路径为空串，零影响）。
    task_id: str = ""
    #: WP13-B1：生成它的 DSH 会话号（`session-<uuid>`）、阶段与 profile。
    #: 夹具/直连生成器留空（零影响）；DSH 路径必填，用于「任务 ↔ 会话」绑定。
    session_id: str = ""
    session_stage: str = ""
    session_profile: str = ""
    committed_revision: int = 0
    committed_digest: str = ""
    committed_writes: tuple[tuple[int, str], ...] = ()
    write_replay: bool = False


class ScenarioGenerator(Protocol):
    def generate(
        self,
        *,
        scenario_key: str,
        input_data: dict[str, Any],
        stage: str,
        assemble: bool = True,
        feedback: str | None = None,
        previous: dict[str, Any] | None = None,
    ) -> GenerationResult: ...

    def describe(self) -> dict[str, Any]: ...

    def samples(self, scenario_key: str) -> dict[str, Any]: ...


def normalize_scenario(value: str | None) -> str:
    key = str(value or "").strip().upper()
    if key not in SCENARIO_KEYS:
        raise ValueError(f"unknown scenario: {value!r}; allowed={list(SCENARIO_KEYS)}")
    return key


def default_title(scenario_key: str, input_data: dict[str, Any]) -> str:
    if scenario_key == "S2":
        elements = input_data.get("elements") or {}
        doc_type = str(elements.get("doc_type") or input_data.get("doc_type") or "通知")
        subject = str(elements.get("subject") or "").strip()
        return f"{doc_type}初稿：{subject}" if subject else f"{doc_type}初稿"
    if scenario_key == "S3":
        return str(input_data.get("meeting_title") or "会议纪要")
    question = str(input_data.get("question") or "").strip()
    return f"政策问答：{question[:40]}" if question else "政策法规问答"


def _fingerprint(scenario_key: str, prompt_version: str) -> str:
    return text_digest(f"fixture:{scenario_key}:{prompt_version}")


class FixtureGenerator:
    """读 `scenarios/e2e/fixtures/*_demo.json` 的合成样例；不调用模型。"""

    def __init__(self, fixtures_dir: str | Path | None = None) -> None:
        self.fixtures_dir = Path(fixtures_dir or FIXTURES_DIR)
        self._cache: dict[str, dict[str, Any]] = {}

    def _fixture(self, scenario_key: str) -> dict[str, Any]:
        key = normalize_scenario(scenario_key)
        if key not in self._cache:
            path = self.fixtures_dir / f"{key.lower()}_demo.json"
            if not path.is_file():
                raise GenerationError(f"fixture not found: {path}")
            self._cache[key] = json.loads(path.read_text(encoding="utf-8"))
        return self._cache[key]

    def generate(
        self,
        *,
        scenario_key: str,
        input_data: dict[str, Any],
        stage: str,
        assemble: bool = True,
        feedback: str | None = None,
        previous: dict[str, Any] | None = None,
    ) -> GenerationResult:
        key = normalize_scenario(scenario_key)
        fixture = self._fixture(key)
        if key == "S2":
            return self._generate_s2(fixture, stage=stage, assemble=assemble)
        if key == "S3":
            sample = copy.deepcopy(fixture["sample_output"])
            request_id = f"fixture-S3-{stage}"
            sample["request_id"] = request_id
            return GenerationResult(
                content=str(sample["minutes_md"]),
                output=sample,
                validation=dict(sample["validation"]),
                request_id=request_id,
                prompt_version=PROMPT_VERSIONS["S3"],
                prompt_fingerprint=_fingerprint("S3", PROMPT_VERSIONS["S3"]),
            )
        if key == "S1":
            sample = copy.deepcopy(fixture["sample_output"])
            request_id = f"fixture-S1-{stage}"
            sample["request_id"] = request_id
            return GenerationResult(
                content=str(sample["answer_md"]),
                output=sample,
                validation=dict(sample["validation"]),
                request_id=request_id,
                prompt_version=PROMPT_VERSIONS["S1"],
                prompt_fingerprint=_fingerprint("S1", PROMPT_VERSIONS["S1"]),
            )
        raise GenerationError(f"unsupported scenario: {key}")

    def _generate_s2(
        self, fixture: dict[str, Any], *, stage: str, assemble: bool
    ) -> GenerationResult:
        if assemble:
            sample = copy.deepcopy(fixture["sample_output"])
            request_id = f"fixture-S2-{stage}-assembled"
            sample["request_id"] = request_id
            return GenerationResult(
                content=str(sample["draft_md"]),
                output=sample,
                validation=dict(sample["validation"]),
                request_id=request_id,
                prompt_version="S2-doc-draft.body.v0",
                prompt_fingerprint=_fingerprint("S2", "S2-doc-draft.body.v0"),
            )

        raw = str(fixture["mock"]["raw"])
        elements = fixture["input"]["elements"]
        contact = elements.get("contact") or {}
        contact_block = f"联系人：{contact.get('name', '')}　联系电话：{contact.get('phone', '')}"
        table: list[dict[str, Any]] = []
        for name in ("issuing_agency", "main_recipient", "subject", "basis", "deadline"):
            value = elements.get(name)
            if isinstance(value, list):
                value = "；".join(str(v) for v in value)
            if value is None:
                continue
            table.append({"name": name, "value": str(value), "in_text": str(value) in raw})
        if contact:
            table.append(
                {
                    "name": "contact",
                    "value": contact_block,
                    "in_text": contact_block in raw,
                }
            )
        validation = {
            "ok": False,
            "issues": [
                {
                    "code": "missing_contact_block",
                    "message": "缺少标准联系方式块（联系人/联系电话）",
                    "field": "contact",
                }
            ],
        }
        request_id = f"fixture-S2-{stage}-raw"
        output = {
            "draft_md": raw,
            "doc_type": str(fixture["input"]["doc_type"]),
            "elements_table": table,
            "format_check": {
                "ok": True,
                "detail": {"title": True, "receiver": True, "date": True, "sign": True},
                "model_ok": True,
                "repairs": [],
            },
            "assembly": {"assembled": False, "notes": []},
            "model_raw": raw,
            "request_id": request_id,
            "validation": validation,
        }
        return GenerationResult(
            content=raw,
            output=output,
            validation=validation,
            request_id=request_id,
            prompt_version="S2-doc-draft.v0",
            prompt_fingerprint=_fingerprint("S2", "S2-doc-draft.v0"),
        )

    def describe(self) -> dict[str, Any]:
        return {
            "kind": "fixture",
            "model": "fixture",
            "mock": True,
            "note": "夹具生成器：仅用于 C3 契约测试与 C4 UI 演示；不代表模型能力；C5 接真引擎。",
        }

    def samples(self, scenario_key: str) -> dict[str, Any]:
        key = normalize_scenario(scenario_key)
        fixture = self._fixture(key)
        return {
            "scenario": key,
            "name": fixture.get("name", key),
            "input": fixture["input"],
            "sample_output": fixture.get("sample_output"),
            "note": fixture.get("note", ""),
        }


__all__ = [
    "FIXTURES_DIR",
    "FixtureGenerator",
    "GenerationError",
    "GenerationResult",
    "PROMPT_VERSIONS",
    "SCENARIO_EVAL_NAMES",
    "SCENARIO_KEYS",
    "SCENARIO_NAMES",
    "ScenarioGenerator",
    "default_title",
    "normalize_scenario",
]
