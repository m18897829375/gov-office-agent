"""场景产物写工具（C3）：经网关七步流水线写 `draft.md` / `final.md`。

为什么不让 service 直接 `Path.write_text`：
- 写类副作用必须过 `validate → decide → claim → execute → verify → commit`；
- 必须留下 1 行 `tool_calls` + 1 条 `kind="tool_call"` 轨迹（任务书 §7.2 断言 4）；
- 必须由网关独立读回、摘要一致才算提交（"工具自报成功不算成功"）。

工具：`scenario.write_artifact`
- 幂等键：`{task_id}:{args.revision}:{args.artifact}`；
- verify：读回文件后与回执做 `content_digest` 比对；
- 路径：`<run_root>/artifacts/<task_id>/r<NNNN>/<draft.md|final.md>`。
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any, Mapping

from gov_harness.gateway import InvokeContext
from gov_harness.models import (
    Autonomy,
    Clearance,
    NetworkDecl,
    Protocol_,
    SideEffect,
    Subject,
    ToolSpec,
)

from scenarios.ai_marking import FOOTER_MARKER, apply_mark, verify_mark

TOOL_NAME = "scenario.write_artifact"
ALLOWED_ARTIFACTS: tuple[str, ...] = ("draft.md", "final.md")
SCENARIO_DIR = Path(__file__).resolve().parent
SCENARIO_POLICY = SCENARIO_DIR / "policy.scenarios.yaml"
ARTIFACTS_SUBDIR = "artifacts"
#: 导出目录（默认与 `artifacts/` 同级，前缀 `exports/`）：**只写副本，不动原件**
EXPORTS_SUBDIR = "exports"


class ArtifactWriteError(RuntimeError):
    """网关写入/读回失败。"""

    def __init__(self, message: str, result: Any = None) -> None:
        self.result = result
        super().__init__(message)


def build_spec() -> ToolSpec:
    return ToolSpec(
        name=TOOL_NAME,
        version="1.0.0",
        schema={
            "type": "object",
            "required": ["task_id", "revision", "artifact", "content"],
            "additionalProperties": False,
            "properties": {
                "task_id": {"type": "string", "minLength": 1, "maxLength": 80},
                "revision": {"type": "integer", "minimum": 1, "maximum": 9999},
                "artifact": {"type": "string", "enum": list(ALLOWED_ARTIFACTS)},
                "content": {"type": "string", "minLength": 1, "maxLength": 200000},
            },
        },
        side_effect=SideEffect.WRITE,
        idempotency_key="{task_id}:{args.revision}:{args.artifact}",
        network=NetworkDecl.no_egress(),
        max_clearance=Clearance.PUBLIC,
        timeout_ms=2000,
        result_budget_chars=2000,
        protocol=Protocol_.BUILTIN,
        verify_spec={"mode": "readback"},
        compensate="none",
    )


def _safe_task_id(task_id: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", str(task_id))[:80]
    if not safe:
        raise ValueError("task_id is empty after sanitization")
    return safe


class FileArtifactAdapter:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)

    def _path(self, task_id: str, revision: int, artifact: str) -> Path:
        if artifact not in ALLOWED_ARTIFACTS:
            raise ValueError(f"artifact not allowed: {artifact!r}")
        rev = int(revision)
        if rev < 1 or rev > 9999:
            raise ValueError(f"revision out of range: {rev}")
        return (
            self.root
            / ARTIFACTS_SUBDIR
            / _safe_task_id(task_id)
            / f"r{rev:04d}"
            / artifact
        )

    def path_of(self, task_id: str, revision: int, artifact: str) -> Path:
        """只读解析产物路径（导出/抽样核对用，不写盘、不改原件）。"""
        return self._path(task_id, revision, artifact)

    @staticmethod
    def _receipt(data: bytes, path: Path, root: Path) -> dict[str, Any]:
        return {
            "path": path.relative_to(root).as_posix(),
            "sha256": "sha256:" + hashlib.sha256(data).hexdigest(),
            "bytes": len(data),
        }

    def execute(self, args: Mapping[str, Any], ctx: Any) -> Any:
        task_id = str(args.get("task_id") or ctx.task_id)
        if task_id != ctx.task_id:
            raise ValueError(
                f"args.task_id mismatch: {task_id!r} != ctx.task_id {ctx.task_id!r}"
            )
        path = self._path(task_id, int(args["revision"]), str(args["artifact"]))
        data = str(args["content"]).encode("utf-8")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return self._receipt(data, path, self.root)

    def readback(self, args: Mapping[str, Any]) -> Any:
        task_id = str(args.get("task_id") or "")
        if not task_id:
            return None
        path = self._path(task_id, int(args["revision"]), str(args["artifact"]))
        if not path.is_file():
            return None
        data = path.read_bytes()
        return self._receipt(data, path, self.root)


def register(rt: Any, root: str | Path | None = None) -> FileArtifactAdapter:
    """幂等注册工具；已注册且指纹一致则复用。"""
    resolved_root = Path(root or rt.root)
    spec = build_spec()
    existing = rt.registry.get(TOOL_NAME)
    if existing is not None:
        current_spec, adapter = existing
        if current_spec.fingerprint() != spec.fingerprint():
            raise RuntimeError(
                "scenario.write_artifact already registered with a different spec"
            )
        return adapter  # type: ignore[return-value]
    adapter = FileArtifactAdapter(resolved_root)
    rt.registry.register(spec, adapter)
    return adapter


def write_artifact(
    rt: Any,
    *,
    task_id: str,
    revision: int,
    artifact: str,
    content: str,
    actor: Subject,
    session_id: str,
    trace_id: str,
    model_id: str = "fixture",
    prompt_fingerprint: str = "",
) -> dict[str, Any]:
    register(rt)
    ctx = InvokeContext(
        task_id=task_id,
        step=int(revision),
        session_id=session_id,
        subject=actor,
        autonomy=Autonomy.AUTONOMOUS_WITH_AUDIT,
        model_id=model_id,
        prompt_fingerprint=prompt_fingerprint,
        trace_id=trace_id,
        approver=None,
    )
    result = rt.gateway.invoke(
        TOOL_NAME,
        {
            "task_id": task_id,
            "revision": int(revision),
            "artifact": artifact,
            "content": content,
        },
        ctx,
    )
    if not result.ok or not isinstance(result.output, dict):
        raise ArtifactWriteError(
            f"artifact write failed: {result.reason or result.error_kind}", result
        )
    return result.output


def export_marked(
    root: str | Path,
    *,
    task_id: str,
    revision: int,
    artifact: str,
    dest_dir: str | Path | None = None,
    scenario: str = "",
    approver: str = "",
    finalized_at: str = "",
) -> dict[str, Any]:
    """把一份已产出的 `draft.md` / `final.md` **带 AI 标识**导出（G7 标识可用性）。

    与 `write_artifact` 的分工：
    - `write_artifact` 走网关七步流水线，写**原件**（审计口径的 `sha256` 以此为准）；
    - `export_marked` 是**导出边界**：只读原件、写副本，副本带三层标识（显式声明行 /
      零宽水印 / 文末标识块，见 `scenarios.ai_marking`）。

    因此原件与既有断言完全不受影响：导出前后对原件重算 `sha256` 必须一致
    （回执里的 `source_unchanged`），正文逐字保留（`lines_preserved`）。
    """
    adapter = FileArtifactAdapter(root)
    src = adapter.path_of(task_id, revision, artifact)
    if not src.is_file():
        raise ArtifactWriteError(f"artifact not found: {src}")
    raw = src.read_bytes()
    src_digest = "sha256:" + hashlib.sha256(raw).hexdigest()
    try:
        body = raw.decode("utf-8")
    except UnicodeDecodeError as exc:  # 导出件必须是文本；二进制不猜格式
        raise ArtifactWriteError(f"artifact is not utf-8 text: {src}") from exc

    marked = apply_mark(
        body,
        task_id=task_id,
        revision=int(revision),
        artifact=artifact,
        scenario=scenario,
        approver=approver,
        finalized_at=finalized_at,
    )
    marking = verify_mark(marked)
    out_root = Path(dest_dir) if dest_dir is not None else Path(root) / EXPORTS_SUBDIR
    dst = out_root / f"{_safe_task_id(task_id)}-r{int(revision):04d}-{artifact}"
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(marked.encode("utf-8"))

    after_digest = "sha256:" + hashlib.sha256(src.read_bytes()).hexdigest()
    original_lines = [line for line in body.splitlines() if line.strip()]
    lines_preserved = all(line in marked for line in original_lines)
    return {
        "task_id": task_id,
        "revision": int(revision),
        "artifact": artifact,
        "scenario": scenario,
        "source": {"path": src.as_posix(), "sha256": src_digest},
        "export": {
            "path": dst.as_posix(),
            "sha256": "sha256:" + hashlib.sha256(marked.encode("utf-8")).hexdigest(),
            "bytes": len(marked.encode("utf-8")),
        },
        "marking": marking,
        "source_unchanged": after_digest == src_digest,
        "lines_preserved": bool(lines_preserved),
        "marker": FOOTER_MARKER,
    }


__all__ = [
    "ALLOWED_ARTIFACTS",
    "ARTIFACTS_SUBDIR",
    "ArtifactWriteError",
    "EXPORTS_SUBDIR",
    "FileArtifactAdapter",
    "SCENARIO_DIR",
    "SCENARIO_POLICY",
    "TOOL_NAME",
    "build_spec",
    "export_marked",
    "register",
    "write_artifact",
]
