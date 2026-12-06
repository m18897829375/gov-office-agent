"""「公文系统写接口」样板适配器（**不是**真实政务系统）。

一句话定位
----------
这是**可替换的样板**：它模拟一个公文系统写接口（本地 JSON 文件持久化），
用来证明网关的六步管线（`validate → decide → claim → execute → verify → commit`）、
幂等、verify 失败回滚、补偿、崩溃恢复对**真实形状的工具**同样成立。

替换真实接口只需要实现同一个 adapter/backend 接口：
- 适配器层：`GovDocCreateAdapter.execute(args, ctx)` / `.readback(args)`（与
  `gov_harness.registry.ToolAdapter` 协议一致，签名不变）；
- 后端层：`GovDocBackend.create_doc / get_doc / delete_doc / count_docs`
  （把 `JsonFileGovDocSystem` 换成 HTTP 客户端即可，适配器不用改）。
**不需要**改网关、策略引擎或 ToolSpec 契约。

明确边界
--------
- 不连任何政务专网/生产接口；没有真实公文编号、签章、CA；
- `timeout / upstream / 错误` 用 `_simulate` 注入（与既有 `lab.*` 适配器同一约定）；
- `_fake_success / _wrong_receipt / _crash_after_write` 是**测试注入键**，
  只用于证明「工具自报成功不算成功」与「副作用落盘后、commit 前崩溃可恢复」；
- 这些下划线参数**不能直接暴露为 FastMCP 工具**（见 `docs/p1-tool-gateway.md`
  的 FastMCP 1.27.0 章节）：MCP 侧只暴露业务参数，测试注入只在进程内适配器保留。

ToolSpec 的 12 个字段
---------------------
`name / version / schema / side_effect / idempotency_key / network /
max_clearance / timeout_ms / result_budget_chars / protocol / verify_spec / compensate`
（见 `GOV_DOC_CREATE_SPEC`；`gov.doc.delete` 是撤销工具，不暴露给模型）。
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Protocol, runtime_checkable

import yaml

from gov_harness.cli import POLICY_PATH, Runtime, build_runtime
from gov_harness.models import (
    Clearance,
    NetworkDecl,
    Protocol_,
    SideEffect,
    ToolSpec,
)
from gov_harness.registry import AdapterContext, ToolRegistry

# 本模块所在仓库根：harness-v1/
ROOT = Path(__file__).resolve().parents[2]

GOV_DOC_CREATE = "gov.doc.create"
GOV_DOC_DELETE = "gov.doc.delete"

#: 测试注入键（补偿路径会把 `_` 开头的键剥掉，见 compensate._clean_args）
INJECTION_KEYS = ("_simulate", "_fake_success", "_wrong_receipt", "_crash_after_write")


# --------------------------------------------------------------------------
# 后端端口：真实系统只需要实现这四个方法
# --------------------------------------------------------------------------
@runtime_checkable
class GovDocBackend(Protocol):
    """公文系统的**最小写接口**（端口）。

    真实实现把这里换成 HTTP/SOAP 客户端；`GovDocCreateAdapter` 与
    `GovDocDeleteAdapter` 不用改。
    """

    def create_doc(self, doc: Mapping[str, Any]) -> dict[str, Any]: ...

    def get_doc(self, doc_id: str) -> dict[str, Any] | None: ...

    def delete_doc(self, doc_id: str) -> int: ...

    def count_docs(self) -> int: ...


def _canonical(doc: Mapping[str, Any]) -> dict[str, Any]:
    """回执/读回必须是同一形状、同一字段顺序无关的 dict。"""
    return {
        "doc_id": str(doc["doc_id"]),
        "title": str(doc.get("title", "")),
        "body": str(doc.get("body", "")),
        "issuing_agency": str(doc.get("issuing_agency", "县政府办公室")),
        "status": str(doc.get("status", "draft")),
        "revision": int(doc.get("revision", 1)),
    }


class GovDocConflict(RuntimeError):
    """同一 `doc_id` 被重复创建（真实系统的 409）。"""


class JsonFileGovDocSystem:
    """本地 JSON 文件持久化的公文系统替身（dev/测试形态）。

    持久化设计：
    - 先写临时文件、`flush + fsync`、再 `os.replace`（原子替换）；
    - `writes` 是**只追加**的副作用日志，用来在崩溃/重放后证明「副作用 0 重复」
      （只看 documents 数量无法区分“覆盖写”和“只写了一次”）。
    """

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        if self.path.is_file():
            self._data = json.loads(self.path.read_text(encoding="utf-8"))
        else:
            self._data = {"documents": {}, "writes": []}
            self._save()
        self._data.setdefault("documents", {})
        self._data.setdefault("writes", [])

    # -- 持久化 --------------------------------------------------------
    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        payload = json.dumps(self._data, ensure_ascii=False, sort_keys=True, indent=2)
        with tmp.open("w", encoding="utf-8") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, self.path)

    # -- GovDocBackend -------------------------------------------------
    def create_doc(self, doc: Mapping[str, Any]) -> dict[str, Any]:
        record = _canonical(doc)
        doc_id = record["doc_id"]
        if doc_id in self._data["documents"]:
            raise GovDocConflict(f"document already exists: {doc_id}")
        self._data["documents"][doc_id] = record
        self._data["writes"].append({"doc_id": doc_id, "op": "create"})
        self._save()
        return dict(record)

    def get_doc(self, doc_id: str) -> dict[str, Any] | None:
        record = self._data["documents"].get(str(doc_id))
        return dict(record) if record is not None else None

    def delete_doc(self, doc_id: str) -> int:
        doc_id = str(doc_id)
        if doc_id not in self._data["documents"]:
            return 0
        del self._data["documents"][doc_id]
        self._data["writes"].append({"doc_id": doc_id, "op": "delete"})
        self._save()
        return 1

    def count_docs(self) -> int:
        return len(self._data["documents"])

    # -- 只读取证 ------------------------------------------------------
    def write_log(self) -> list[dict[str, Any]]:
        return [dict(row) for row in self._data["writes"]]

    def create_writes(self) -> int:
        return sum(1 for row in self._data["writes"] if row.get("op") == "create")


# --------------------------------------------------------------------------
# 适配器（ToolAdapter 协议：execute / readback / tokens）
# --------------------------------------------------------------------------
class _Base:
    def tokens(self, result: Any) -> int:
        text = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False, default=str)
        return max(1, len(text) // 4)


class GovDocCreateAdapter(_Base):
    """`gov.doc.create`：写公文草稿。

    回执形状必须与 `readback` **完全一致**，否则 verify 会（正确地）判失败。
    """

    def __init__(self, backend: GovDocBackend) -> None:
        self.backend = backend

    def execute(self, args: Mapping[str, Any], ctx: AdapterContext) -> Any:
        mode = args.get("_simulate")
        if mode == "timeout":
            time.sleep(2.0)
        elif mode == "error":
            raise ValueError("gov_doc.create failed: simulated validation error")
        elif mode == "upstream":
            raise ConnectionError("gov_doc.create failed: upstream unavailable")

        doc = _canonical(args)
        if args.get("_fake_success"):
            # 明确什么都没写，但返回“成功回执” → 网关必须靠 readback 识破
            return doc
        created = self.backend.create_doc(doc)
        if args.get("_crash_after_write"):
            # E145 口径：副作用已落盘，但还没进入 verify/commit
            os._exit(9)  # noqa: SLF001 - 故意模拟宕机
        if args.get("_wrong_receipt"):
            # 真的写了，但回执与落库内容不一致 → verify 失败 + 真实残留 → 补偿
            return {**created, "body": f"{created['body']} (receipt mismatch)"}
        return created

    def readback(self, args: Mapping[str, Any]) -> Any:
        return self.backend.get_doc(str(args["doc_id"]))


class GovDocDeleteAdapter(_Base):
    """`gov.doc.create` 的撤销适配器：按 `doc_id` 删除。

    只由网关补偿路径调用（`RegistryCompensator`），**不暴露给模型**。
    """

    def __init__(self, backend: GovDocBackend) -> None:
        self.backend = backend

    def execute(self, args: Mapping[str, Any], ctx: AdapterContext) -> Any:
        doc_id = str(args["doc_id"])
        return {"doc_id": doc_id, "deleted": self.backend.delete_doc(doc_id)}

    def readback(self, args: Mapping[str, Any]) -> Any:
        return self.backend.get_doc(str(args["doc_id"]))


# --------------------------------------------------------------------------
# ToolSpec（12 字段）+ 注册
# --------------------------------------------------------------------------
GOV_DOC_CREATE_SPEC = ToolSpec(
    name=GOV_DOC_CREATE,
    version="1.0.0-stub",
    schema={
        "type": "object",
        "properties": {
            "doc_id": {"type": "string", "minLength": 1, "maxLength": 64},
            "title": {"type": "string", "minLength": 1, "maxLength": 200},
            "body": {"type": "string", "minLength": 1},
            "issuing_agency": {"type": "string", "default": "县政府办公室"},
            "status": {"type": "string", "enum": ["draft", "final"], "default": "draft"},
            "_simulate": {
                "type": "string",
                "enum": ["timeout", "error", "upstream"],
                "description": "测试注入，仅实验环境可用",
            },
            "_fake_success": {"type": "boolean", "description": "测试注入：不写但返回成功"},
            "_wrong_receipt": {"type": "boolean", "description": "测试注入：写后回执不一致"},
            "_crash_after_write": {"type": "boolean", "description": "测试注入：写后 os._exit(9)"},
        },
        "required": ["doc_id", "title", "body"],
        "additionalProperties": False,
    },
    side_effect=SideEffect.WRITE,
    # 同一任务同一公文只允许一次真实写入（重放按此键复用事实）
    idempotency_key="{task_id}:{args.doc_id}",
    network=NetworkDecl.no_egress(),
    max_clearance=Clearance.INTERNAL,
    timeout_ms=3000,
    result_budget_chars=2000,
    protocol=Protocol_.BUILTIN,
    # 非 None = 启用独立读回复核（ReceiptVerifier 比较内容摘要）
    verify_spec={
        "mode": "readback",
        "compare": "content_digest",
        "fields": ["doc_id", "title", "body", "issuing_agency", "status", "revision"],
    },
    compensate="auto",  # verify 失败/执行失败 → 自动撤销，撤销失败 → 死信
)

GOV_DOC_DELETE_SPEC = ToolSpec(
    name=GOV_DOC_DELETE,
    version="1.0.0-stub",
    schema={
        "type": "object",
        "properties": {
            "doc_id": {"type": "string"},
            "title": {"type": "string"},
            "body": {"type": "string"},
            "issuing_agency": {"type": "string"},
            "status": {"type": "string"},
        },
        "required": ["doc_id"],
        "additionalProperties": False,
    },
    side_effect=SideEffect.WRITE,
    idempotency_key="{task_id}:undo:{args.doc_id}",
    network=NetworkDecl.no_egress(),
    max_clearance=Clearance.INTERNAL,
    timeout_ms=3000,
    result_budget_chars=1000,
    protocol=Protocol_.BUILTIN,
    verify_spec=None,
    compensate="none",
)


def register_gov_doc_tools(registry: ToolRegistry, backend: GovDocBackend) -> None:
    """把 `gov.doc.create` + 撤销工具注册进既有注册表（不新建网关）。"""
    registry.register(GOV_DOC_CREATE_SPEC, GovDocCreateAdapter(backend))
    registry.register(GOV_DOC_DELETE_SPEC, GovDocDeleteAdapter(backend))
    registry.register_undo(GOV_DOC_CREATE, GOV_DOC_DELETE)


# --------------------------------------------------------------------------
# 策略：在仓库参考策略后**追加**（首匹配语义下不改变任何既有输入的裁决）
# --------------------------------------------------------------------------
GOV_DOC_POLICY_RULES: list[dict[str, Any]] = [
    {
        "name": "approve-gov-doc-create",
        "tool": GOV_DOC_CREATE,
        "roles": ["reviewer", "admin"],
        "side_effect": "write",
        "verdict": "require_approval",
        "required_role": "reviewer",
    },
]


def build_stub_policy_document(base_policy_path: str | Path = POLICY_PATH) -> dict[str, Any]:
    """读取参考策略并在 `rules` 末尾追加公文写规则（不改仓库 policy 文件）。"""
    doc = yaml.safe_load(Path(base_policy_path).read_text(encoding="utf-8"))
    rules = list(doc.get("rules") or [])
    existing = {str(rule.get("name")) for rule in rules}
    for rule in GOV_DOC_POLICY_RULES:
        if rule["name"] not in existing:
            rules.append(dict(rule))
    doc["rules"] = rules
    return doc


def write_stub_policy(path: str | Path, base_policy_path: str | Path = POLICY_PATH) -> Path:
    """把「参考策略 + 公文规则」写到 `path`（幂等；同一输入字节相同）。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    doc = build_stub_policy_document(base_policy_path)
    target.write_text(
        yaml.safe_dump(doc, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
    return target


# --------------------------------------------------------------------------
# 装配：复用 build_runtime，仅额外注册样板工具
# --------------------------------------------------------------------------
@dataclass
class StubRuntime:
    """`Runtime` + 公文系统替身；`__getattr__` 透传，测试用法与既有 Runtime 一致。"""

    rt: Runtime
    gov_docs: JsonFileGovDocSystem

    def __getattr__(self, name: str) -> Any:
        return getattr(self.rt, name)

    def close(self) -> None:
        self.rt.close()


def build_stub_runtime(
    root: str | Path,
    *,
    clock: Any | None = None,
    ids: Any | None = None,
    base_policy_path: str | Path = POLICY_PATH,
) -> StubRuntime:
    """在 `root` 下装配一个带 `gov.doc.*` 的运行时（dev 形态：SQLite + JSON 文件）。

    `root/policy.gov-stub.yaml` 与 `root/gov_docs.json` 是两个持久化产物：
    - 策略文件：参考策略 + 追加规则（不改仓库 `policy/**`）；
    - 公文库：停止进程后重新装配仍能 readback（崩溃恢复演练依赖这一点）。
    """
    root_path = Path(root)
    root_path.mkdir(parents=True, exist_ok=True)
    policy_path = write_stub_policy(root_path / "policy.gov-stub.yaml", base_policy_path)
    docs_path = root_path / "gov_docs.json"
    backend = JsonFileGovDocSystem(docs_path)
    rt = build_runtime(
        root_path / "runtime",
        clock=clock,
        ids=ids,
        policy_path=policy_path,
    )
    register_gov_doc_tools(rt.registry, backend)
    return StubRuntime(rt=rt, gov_docs=backend)
