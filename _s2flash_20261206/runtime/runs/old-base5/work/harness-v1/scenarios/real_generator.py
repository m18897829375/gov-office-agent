"""C5 RealGenerator：真引擎/ MockEngine + prompt + eval-v1 确定性校验。

输出形状与 C3 的 `FixtureGenerator` 一致（`GenerationResult`），因此 C3 的
`ScenarioService` / API / UI 无需改动即可注入。
"""

from __future__ import annotations

import json
import re
from datetime import date
from typing import Any

from scenarios import validators
from scenarios.engine import Engine, EngineError
from scenarios.generator import (
    FIXTURES_DIR,
    FixtureGenerator,
    GenerationError,
    GenerationResult,
    normalize_scenario,
)
from scenarios.prompting import MAX_TOKENS, RenderedPrompt, render_prompt

_DIGITS = "〇一二三四五六七八九"


def _cn_number(value: int) -> str:
    if value < 10:
        return _DIGITS[value]
    if value == 10:
        return "十"
    if value < 20:
        return "十" + _DIGITS[value % 10]
    if value % 10 == 0:
        return _DIGITS[value // 10] + "十"
    return _DIGITS[value // 10] + "十" + _DIGITS[value % 10]


def to_chinese_date(value: date) -> str:
    year = "".join(_DIGITS[int(ch)] for ch in str(value.year)) + "年"
    return f"{year}{_cn_number(value.month)}月{_cn_number(value.day)}日"


def _strip_code_fences(raw: str) -> str:
    text = str(raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[A-Za-z0-9_-]*\s*\n?", "", text)
        text = re.sub(r"\n?```\s*$", "", text).strip()
    return text


def _parse_json(raw: str) -> dict[str, Any]:
    text = _strip_code_fences(raw)
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, re.S)
        if not match:
            raise GenerationError("engine output is not valid JSON") from None
        try:
            data = json.loads(match.group(0))
        except json.JSONDecodeError as exc:
            raise GenerationError(f"engine JSON parse failed: {exc}") from exc
    if not isinstance(data, dict):
        raise GenerationError("engine output JSON must be an object")
    return data


class RealGenerator:
    """真引擎生成器；`engine` 可以是 OpenAICompatibleEngine 或 MockEngine。"""

    def __init__(
        self,
        *,
        engine: Engine,
        clock: Any,
        fixtures_dir: str | Any | None = None,
        validator: Any | None = None,
    ) -> None:
        self.engine = engine
        self.clock = clock
        self.fixtures = FixtureGenerator(fixtures_dir or FIXTURES_DIR)
        self.validators = validator or validators
        self.last_prompt: RenderedPrompt | None = None

    # ------------------------------------------------------------------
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
        rendered = render_prompt(
            key, input_data, feedback=feedback, previous=previous, stage=stage
        )
        self.last_prompt = rendered
        try:
            response = self.engine.complete(
                rendered.text,
                scenario_key=key,
                stage=stage,
                max_tokens=MAX_TOKENS[key],
            )
        except EngineError as exc:
            raise GenerationError(str(exc)) from exc
        raw = str(response.content or "").strip()
        if not raw:
            raise GenerationError("engine returned empty content")

        if key == "S1":
            parsed = _parse_json(raw)
            output = self.validators.validate_s1(
                input_data, parsed, model_raw=raw, request_id=response.request_id
            )
            content = output["answer_md"]
        elif key == "S2":
            body = _strip_code_fences(raw)
            output = self.validators.validate_s2(
                input_data,
                body,
                assemble=bool(assemble),
                date_cn=to_chinese_date(self.clock.now().date()),
                model_raw=raw,
                request_id=response.request_id,
            )
            content = output["draft_md"]
        elif key == "S3":
            parsed = _parse_json(raw)
            output = self.validators.validate_s3(
                input_data, parsed, model_raw=raw, request_id=response.request_id
            )
            content = output["minutes_md"]
        else:  # pragma: no cover - normalize_scenario 已经拦截
            raise GenerationError(f"unsupported scenario: {key}")

        return GenerationResult(
            content=content,
            output=output,
            validation=output["validation"],
            request_id=response.request_id,
            prompt_version=rendered.version,
            prompt_fingerprint=rendered.fingerprint,
            model=response.model,
            mock=response.mock,
        )

    # ------------------------------------------------------------------
    def describe(self) -> dict[str, Any]:
        engine = self.engine.describe()
        return {
            "kind": "engine",
            "model": self.engine.name,
            "mock": bool(engine.get("mock")),
            "engine": engine,
            "note": (
                "真引擎生成器（moe-a3b）；输出经 eval-v1 确定性校验"
                if not engine.get("mock")
                else "MockEngine 生成器；只用于无引擎/回归演示，mock=true"
            ),
        }

    def samples(self, scenario_key: str) -> dict[str, Any]:
        sample = self.fixtures.samples(scenario_key)
        sample["note"] = (
            (sample.get("note") or "")
            + "；sample_output 仅用于预览输入/契约，真实输出以引擎为准。"
        )
        return sample


__all__ = ["RealGenerator", "to_chinese_date"]
