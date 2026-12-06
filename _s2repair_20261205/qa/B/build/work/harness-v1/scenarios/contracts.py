"""场景契约：加载、校验与样例自检（C1）。

用法（在 `harness-v1/` 下）：

    python -m scenarios.contracts --check

约定：
- 每份 `contracts/<S>.schema.json` 顶层是 `{input, output}` 两个子契约；
- 校验时分别传 `{"input": ...}` / `{"output": ...}`，这样 `#/$defs` 能正常解析；
- fixture 命名 `<s>_demo.json`（如 `s2_demo.json`），必须含 `scenario` / `input` / `sample_output`；
- 本模块不依赖 eval-v1，也不依赖 review/api/web，C1 即可独立自检。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Iterable

import jsonschema
from jsonschema import Draft202012Validator

SCENARIO_DIR = Path(__file__).resolve().parent
CONTRACTS_DIR = SCENARIO_DIR / "contracts"
FIXTURES_DIR = SCENARIO_DIR / "e2e" / "fixtures"
SCENARIOS: tuple[str, ...] = ("S1", "S2", "S3")
SCHEMA_FILES: dict[str, Path] = {s: CONTRACTS_DIR / f"{s}.schema.json" for s in SCENARIOS}
PARTS: tuple[str, ...] = ("input", "output")


class ContractError(ValueError):
    """契约不合法（schema 缺失/非法，或样例不满足 schema）。"""

    def __init__(self, scenario: str, part: str, message: str, path: str = "") -> None:
        self.scenario = scenario
        self.part = part
        self.message = message
        self.path = path
        where = f"{scenario}/{part}" + (f" at {path}" if path else "")
        super().__init__(f"{where}: {message}")

    def to_dict(self) -> dict[str, str]:
        return {
            "scenario": self.scenario,
            "part": self.part,
            "path": self.path,
            "message": self.message,
        }


_SCHEMAS: dict[str, dict[str, Any]] = {}
_VALIDATORS: dict[str, Draft202012Validator] = {}


def load_schema(scenario: str) -> dict[str, Any]:
    """加载并自检一份场景 schema（结果缓存）。"""
    if scenario not in SCHEMA_FILES:
        raise ContractError(scenario, "schema", f"unknown scenario; allowed={list(SCENARIOS)}")
    if scenario not in _SCHEMAS:
        path = SCHEMA_FILES[scenario]
        if not path.is_file():
            raise ContractError(scenario, "schema", f"schema file not found: {path}")
        try:
            schema = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ContractError(scenario, "schema", f"invalid JSON: {exc}") from exc
        try:
            Draft202012Validator.check_schema(schema)
        except jsonschema.SchemaError as exc:
            raise ContractError(scenario, "schema", f"invalid JSON Schema: {exc.message}") from exc
        _SCHEMAS[scenario] = schema
    return _SCHEMAS[scenario]


def _validator(scenario: str) -> Draft202012Validator:
    if scenario not in _VALIDATORS:
        _VALIDATORS[scenario] = Draft202012Validator(load_schema(scenario))
    return _VALIDATORS[scenario]


def _validate(scenario: str, part: str, data: Any) -> None:
    if part not in PARTS:
        raise ValueError(f"unknown part: {part!r}; allowed={list(PARTS)}")
    try:
        _validator(scenario).validate({part: data})
    except jsonschema.ValidationError as exc:
        path = "/".join(str(p) for p in exc.absolute_path)
        raise ContractError(scenario, part, exc.message, path) from exc


def validate_input(scenario: str, data: Any) -> None:
    """校验场景输入；不合法抛 `ContractError`。"""
    _validate(scenario, "input", data)


def validate_output(scenario: str, data: Any) -> None:
    """校验场景输出；不合法抛 `ContractError`。"""
    _validate(scenario, "output", data)


def load_fixture(path: str | Path) -> dict[str, Any]:
    p = Path(path)
    try:
        fixture = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ContractError("?", "fixture", f"{p.name}: invalid JSON: {exc}") from exc
    if not isinstance(fixture, dict):
        raise ContractError("?", "fixture", f"{p.name}: fixture must be a JSON object")
    return fixture


def fixture_paths() -> list[Path]:
    return sorted(FIXTURES_DIR.glob("*_demo.json"))


def check_fixtures(paths: Iterable[str | Path] | None = None) -> tuple[int, int, list[str]]:
    """校验 fixture 的 input / sample_output。

    返回 `(fixture 数, 已执行校验数, 失败信息列表)`；失败信息为空表示全过。
    """
    files = [Path(p) for p in paths] if paths else fixture_paths()
    failures: list[str] = []
    checks = 0
    if not files:
        return 0, 0, [f"no fixtures found under {FIXTURES_DIR}"]
    for path in files:
        scenario = path.stem.split("_", 1)[0].upper()
        if scenario not in SCENARIOS:
            failures.append(f"{path.name}: cannot infer scenario from file name")
            continue
        try:
            fixture = load_fixture(path)
            declared = fixture.get("scenario")
            if declared != scenario:
                raise ContractError(
                    scenario, "fixture", f"{path.name}: scenario={declared!r} != {scenario!r}"
                )
            if "input" not in fixture:
                raise ContractError(scenario, "input", f"{path.name}: missing 'input'")
            validate_input(scenario, fixture["input"])
            checks += 1
            print(f"[contracts] {scenario} input  OK  ({path.name})")
            if "sample_output" not in fixture:
                raise ContractError(scenario, "output", f"{path.name}: missing 'sample_output'")
            validate_output(scenario, fixture["sample_output"])
            checks += 1
            print(f"[contracts] {scenario} output OK  ({path.name})")
        except ContractError as exc:
            failures.append(str(exc))
            print(f"[contracts] FAIL {exc}", file=sys.stderr)
    return len(files), checks, failures


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m scenarios.contracts",
        description="场景契约校验（C1）：校验 fixtures 的 input 与 sample_output。",
    )
    parser.add_argument("--check", action="store_true", help="执行校验（唯一支持的模式）")
    parser.add_argument(
        "--fixture",
        action="append",
        default=[],
        metavar="PATH",
        help="只校验指定 fixture（可重复）；缺省校验 e2e/fixtures/*_demo.json",
    )
    args = parser.parse_args(argv)
    if not args.check:
        parser.print_help()
        return 2
    files, checks, failures = check_fixtures(args.fixture or None)
    print(
        f"[contracts] {files} fixture(s) / {checks} check(s) / {len(failures)} failure(s)"
    )
    return 0 if not failures else 1


if __name__ == "__main__":  # pragma: no cover - CLI 入口
    raise SystemExit(main())
