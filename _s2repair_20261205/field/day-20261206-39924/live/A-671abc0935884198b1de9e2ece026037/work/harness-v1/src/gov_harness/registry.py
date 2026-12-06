"""工具适配器与注册表（B 系统的 M1 形态）。

M1 用 Python 适配器承载工具，`ToolSpec` 是契约；**不引 FastMCP**（留到 T-04/M2，
避免在 B 的选型对比前锁定框架）。

三个前提由注册表强制：
1. 写类工具必须有幂等键模板（否则注册失败）；
2. 工具名必须 `namespace.tool`；
3. 同名重复注册直接失败（不允许静默覆盖）。
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Protocol

from .models import (
    Clearance,
    NetworkDecl,
    Protocol_,
    SideEffect,
    Subject,
    ToolSpec,
)


class RegistrationError(ValueError):
    pass


class ToolTimeoutError(TimeoutError):
    """适配器超时（由网关的 timeout 守卫抛出）。"""


class ToolNeedsHuman(RuntimeError):
    """适配器明确要求人工介入。"""


class World:
    """极简“外部系统”替身：一个 JSON 文件里的文档与记录。"""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        if self.path.is_file():
            self._data = json.loads(self.path.read_text(encoding="utf-8"))
        else:
            self._data = {"docs": {}, "records": []}
            self.save()

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(self._data, ensure_ascii=False, sort_keys=True, indent=2), encoding="utf-8"
        )

    def add_doc(self, doc_id: str, text: str) -> None:
        self._data["docs"][doc_id] = text
        self.save()

    def get_doc(self, doc_id: str) -> str | None:
        return self._data["docs"].get(doc_id)

    def records(self) -> list[dict[str, Any]]:
        return list(self._data["records"])

    def find_record(self, record_id: str) -> dict[str, Any] | None:
        for record in self._data["records"]:
            if record.get("record_id") == record_id:
                return dict(record)
        return None

    def put_record(self, record: Mapping[str, Any]) -> None:
        self._data["records"].append(dict(record))
        self.save()

    def record_count(self) -> int:
        return len(self._data["records"])

    def delete_record(self, record_id: str) -> int:
        """按 `record_id` 删除记录，返回删除条数（补偿用）。"""
        before = len(self._data["records"])
        self._data["records"] = [
            r for r in self._data["records"] if r.get("record_id") != record_id
        ]
        removed = before - len(self._data["records"])
        if removed:
            self.save()
        return removed


@dataclass(frozen=True)
class AdapterContext:
    task_id: str
    step: int
    call_id: str
    subject: Subject


class ToolAdapter(Protocol):
    def execute(self, args: Mapping[str, Any], ctx: AdapterContext) -> Any: ...

    def readback(self, args: Mapping[str, Any]) -> Any: ...


class _BaseAdapter:
    def readback(self, args: Mapping[str, Any]) -> Any:  # pragma: no cover - 只读工具不用
        return None

    def tokens(self, result: Any) -> int:
        text = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False, default=str)
        return max(1, len(text) // 4)


class ReadDocAdapter(_BaseAdapter):
    def __init__(self, world: World) -> None:
        self.world = world

    def execute(self, args: Mapping[str, Any], ctx: AdapterContext) -> Any:
        mode = args.get("_simulate")
        if mode == "timeout":
            time.sleep(2.0)
        elif mode == "error":
            raise RuntimeError("read_doc failed: simulated error")
        elif mode == "upstream":
            raise ConnectionError("read_doc failed: upstream unavailable")
        doc_id = str(args["doc_id"])
        text = self.world.get_doc(doc_id)
        if text is None:
            raise ValueError(f"document not found: {doc_id}")
        return {"doc_id": doc_id, "text": text}

    def readback(self, args: Mapping[str, Any]) -> Any:
        text = self.world.get_doc(str(args["doc_id"]))
        return {"doc_id": str(args["doc_id"]), "text": text} if text is not None else None


class SearchDocsAdapter(_BaseAdapter):
    def __init__(self, world: World) -> None:
        self.world = world
        self._attempts: dict[str, int] = {}

    def execute(self, args: Mapping[str, Any], ctx: AdapterContext) -> Any:
        key = hashlib.sha256(json.dumps(dict(args), sort_keys=True).encode("utf-8")).hexdigest()
        self._attempts[key] = self._attempts.get(key, 0) + 1
        mode = args.get("_simulate")
        if mode == "upstream_once" and self._attempts[key] == 1:
            raise ConnectionError("search_docs failed: transient upstream")
        if mode == "timeout":
            time.sleep(2.0)
        query = str(args.get("q", ""))
        top_k = int(args.get("top_k", 3))
        hits = [
            {"doc_id": doc_id, "text": text}
            for doc_id, text in self.world._data["docs"].items()  # noqa: SLF001 - 测试替身
            if query in text
        ][:top_k]
        return {"query": query, "hits": hits}

    def readback(self, args: Mapping[str, Any]) -> Any:
        return None


class WriteRecordAdapter(_BaseAdapter):
    """写类工具：可注入“假成功”（返回成功但不落库）与“写后崩溃”（测重放）。"""

    def __init__(self, world: World) -> None:
        self.world = world

    def execute(self, args: Mapping[str, Any], ctx: AdapterContext) -> Any:
        record_id = str(args["record_id"])
        text = str(args["text"])
        # 回执形状必须与 readback 完全一致，否则 verify 会（正确地）判为不一致
        receipt = {"record_id": record_id, "text": text}
        if args.get("_simulate") == "timeout":
            time.sleep(0.25)
            return receipt
        if args.get("_fake_success"):
            return receipt
        self.world.put_record({"record_id": record_id, "text": text})
        if args.get("_crash_after_write"):
            os._exit(9)  # noqa: SLF001 - 模拟进程在提交点之前被 kill
        if args.get("_wrong_receipt"):
            # T21 F2：真的写了，但回执与落库内容不一致 → verify 失败、副作用真实存在
            return {"record_id": record_id, "text": f"{text} (receipt mismatch)"}
        return receipt

    def readback(self, args: Mapping[str, Any]) -> Any:
        return self.world.find_record(str(args["record_id"]))


class DeleteRecordAdapter(_BaseAdapter):
    """`lab.write_record` 的撤销适配器（T21）：按 record_id 删记录。

    只由网关的补偿路径调用（`RegistryCompensator`），**不暴露给模型**
    （不进 `policy/tools.yaml`，策略默认拒绝即不可达）。
    """

    def __init__(self, world: World) -> None:
        self.world = world

    def execute(self, args: Mapping[str, Any], ctx: AdapterContext) -> Any:
        record_id = str(args["record_id"])
        removed = self.world.delete_record(record_id)
        return {"record_id": record_id, "deleted": removed}

    def readback(self, args: Mapping[str, Any]) -> Any:
        return self.world.find_record(str(args["record_id"]))


class ExportReportAdapter(_BaseAdapter):
    def __init__(self, world: World) -> None:
        self.world = world

    def execute(self, args: Mapping[str, Any], ctx: AdapterContext) -> Any:
        rows = self.world.record_count()
        return {"report_id": str(args["report_id"]), "rows": rows, "exported": True}

    def readback(self, args: Mapping[str, Any]) -> Any:
        return {
            "report_id": str(args["report_id"]),
            "rows": self.world.record_count(),
            "exported": True,
        }


class ToolRegistry:
    def __init__(self) -> None:
        self._items: dict[str, tuple[ToolSpec, ToolAdapter]] = {}
        # T21：补偿映射（原工具 → undo 工具）；undo 工具不暴露给模型
        self._undo: dict[str, str] = {}

    def register_undo(self, tool: str, undo_tool: str) -> None:
        """声明 `tool` 的撤销工具。要求原工具已注册；undo 工具可在之后注册。"""
        if tool not in self._items:
            raise RegistrationError(f"cannot register undo for unknown tool: {tool}")
        if tool == undo_tool:
            raise RegistrationError(f"undo tool must differ from tool: {tool}")
        self._undo[tool] = undo_tool

    def undo_for(self, tool: str) -> str | None:
        """返回可用的 undo 工具名；未声明或 undo 未注册时返回 None。"""
        undo_tool = self._undo.get(tool)
        if undo_tool is None or undo_tool not in self._items:
            return None
        return undo_tool

    def register(self, spec: ToolSpec, adapter: ToolAdapter) -> None:
        if not isinstance(spec, ToolSpec):
            raise RegistrationError(f"spec must be ToolSpec, got {type(spec)!r}")
        if spec.name in self._items:
            raise RegistrationError(f"tool already registered: {spec.name}")
        if spec.is_write and not spec.idempotency_key:
            raise RegistrationError(
                f"tool {spec.name}: side_effect={spec.side_effect.value} requires idempotency_key"
            )
        self._items[spec.name] = (spec, adapter)

    def get(self, name: str) -> tuple[ToolSpec, ToolAdapter] | None:
        return self._items.get(name)

    def update_spec(self, name: str, spec: ToolSpec) -> None:
        """替换已注册工具的 spec（保持适配器不变）；用于配置热更新与测试注入。"""
        item = self._items.get(name)
        if item is None:
            raise RegistrationError(f"tool not registered: {name}")
        if spec.name != name:
            raise RegistrationError(f"spec.name mismatch: {spec.name!r} != {name!r}")
        self._items[name] = (spec, item[1])

    def require(self, name: str) -> tuple[ToolSpec, ToolAdapter]:
        item = self.get(name)
        if item is None:
            raise KeyError(f"tool not registered: {name}")
        return item

    def names(self) -> tuple[str, ...]:
        return tuple(sorted(self._items))

    def specs(self) -> tuple[ToolSpec, ...]:
        return tuple(spec for spec, _ in self._items.values())


def build_registry(world: World) -> ToolRegistry:
    """默认工具面：只读×2 + 写×1 + 外发×1。"""

    registry = ToolRegistry()
    simulate = {
        "type": "string",
        "enum": ["timeout", "error", "upstream", "upstream_once"],
        "description": "测试注入，仅实验环境可用",
    }
    registry.register(
        ToolSpec(
            name="lab.read_doc",
            version="1.0.0",
            schema={
                "type": "object",
                "properties": {"doc_id": {"type": "string"}, "_simulate": simulate},
                "required": ["doc_id"],
                "additionalProperties": False,
            },
            side_effect=SideEffect.NONE,
            idempotency_key=None,
            network=NetworkDecl.no_egress(),
            max_clearance=Clearance.PUBLIC,
            timeout_ms=1500,
            result_budget_chars=4000,
            protocol=Protocol_.BUILTIN,
            verify_spec=None,
            compensate="none",
        ),
        ReadDocAdapter(world),
    )
    registry.register(
        ToolSpec(
            name="lab.search_docs",
            version="1.0.0",
            schema={
                "type": "object",
                "properties": {
                    "q": {"type": "string"},
                    "top_k": {"type": "integer", "minimum": 1, "maximum": 20},
                    "_simulate": simulate,
                },
                "required": ["q"],
                "additionalProperties": False,
            },
            side_effect=SideEffect.NONE,
            idempotency_key=None,
            network=NetworkDecl.no_egress(),
            max_clearance=Clearance.INTERNAL,
            timeout_ms=1500,
            result_budget_chars=4000,
            protocol=Protocol_.BUILTIN,
            verify_spec=None,
            compensate="none",
        ),
        SearchDocsAdapter(world),
    )
    registry.register(
        ToolSpec(
            name="lab.write_record",
            version="1.0.0",
            schema={
                "type": "object",
                "properties": {
                    "record_id": {"type": "string"},
                    "text": {"type": "string"},
                    "_fake_success": {"type": "boolean"},
                    "_crash_after_write": {"type": "boolean"},
                    "_wrong_receipt": {"type": "boolean"},
                    "_simulate": {
                        "type": "string",
                        "enum": ["timeout"],
                        "description": "测试注入：写类超时（T21 F1 用）",
                    },
                },
                "required": ["record_id", "text"],
                "additionalProperties": False,
            },
            side_effect=SideEffect.WRITE,
            idempotency_key="{task_id}:{args.record_id}",
            network=NetworkDecl.no_egress(),
            max_clearance=Clearance.INTERNAL,
            timeout_ms=2000,
            result_budget_chars=2000,
            protocol=Protocol_.BUILTIN,
            verify_spec={"mode": "readback"},
            # T21：写类默认走自动补偿（有 undo 时才真正执行，见 registry.undo_for）
            compensate="auto",
        ),
        WriteRecordAdapter(world),
    )
    # 撤销工具：只由网关补偿路径调用，不暴露给模型（不进 tools.yaml）
    registry.register(
        ToolSpec(
            name="lab.delete_record",
            version="1.0.0",
            schema={
                "type": "object",
                "properties": {
                    "record_id": {"type": "string"},
                    "text": {"type": "string"},
                },
                "required": ["record_id"],
                "additionalProperties": False,
            },
            side_effect=SideEffect.WRITE,
            idempotency_key="{task_id}:undo:{args.record_id}",
            network=NetworkDecl.no_egress(),
            max_clearance=Clearance.INTERNAL,
            timeout_ms=2000,
            result_budget_chars=1000,
            protocol=Protocol_.BUILTIN,
            verify_spec=None,
            compensate="none",
        ),
        DeleteRecordAdapter(world),
    )
    registry.register_undo("lab.write_record", "lab.delete_record")
    registry.register(
        ToolSpec(
            name="lab.export_report",
            version="1.0.0",
            schema={
                "type": "object",
                "properties": {"report_id": {"type": "string"}},
                "required": ["report_id"],
                "additionalProperties": False,
            },
            side_effect=SideEffect.EXTERNAL,
            idempotency_key="{task_id}:{args.report_id}",
            # 声明了不在策略白名单内的域名：网关必须 deny(egress)
            network=NetworkDecl.allowlist(["external.example.com"]),
            max_clearance=Clearance.SENSITIVE,
            timeout_ms=2000,
            result_budget_chars=2000,
            protocol=Protocol_.BUILTIN,
            verify_spec={"mode": "readback"},
            compensate="manual",
        ),
        ExportReportAdapter(world),
    )
    return registry
