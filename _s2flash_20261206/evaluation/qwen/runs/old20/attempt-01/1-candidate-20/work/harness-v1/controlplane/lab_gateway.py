"""Control-plane core for the DSH MCP path (T42).

Design:
  * read-only lab tools are NOT routed here (``lab_gateway_server`` calls the
    lab implementation directly) — they have no side effects and must not
    create journal rows;
  * write tools (``write_result`` / ``start_batch`` / ``finish``) are executed
    by ``gov_harness.Gateway.invoke`` so validate/decide/claim/execute/verify/
    commit, journal, idempotency and trajectory all really happen;
  * DSH's L1 plugin already adjudicated the call. We therefore pass
    ``pre_approved=True`` so the gateway does not escalate a second time.
  * MCP stdio does not expose DSH's ``callId`` to the server, so a retry is
    deduplicated by the deterministic ``(tool, args)`` idempotency key instead
    of by reusing a row: the second call still reports ``dedup_hit=True`` and
    performs no second side effect.
"""

from __future__ import annotations

import contextvars
import hashlib
import importlib.util
import json
import os
import sys
from pathlib import Path
from types import ModuleType
from typing import Any, Mapping

HARNESS = Path(__file__).resolve().parents[1]
SRC = HARNESS / "src"
if str(SRC) not in sys.path:  # pragma: no cover - import bootstrap
    sys.path.insert(0, str(SRC))

from gov_harness.audit import AuditLog  # noqa: E402
from gov_harness.models import AuditKind  # noqa: E402
from gov_harness.cli import build_policy  # noqa: E402
from gov_harness.compensate import RegistryCompensator  # noqa: E402
from gov_harness.fact import VerifyOutcome, Verifier  # noqa: E402
from gov_harness.gateway import InvokeContext, build_gateway  # noqa: E402
from gov_harness.journal import SqliteJournalStore  # noqa: E402
from gov_harness.metrics import Metrics  # noqa: E402
from gov_harness.models import (  # noqa: E402
    Clearance,
    NetworkDecl,
    Protocol_,
    SideEffect,
    Subject,
    ToolSpec,
    content_digest,
)
from gov_harness.registry import AdapterContext, ToolAdapter, ToolRegistry  # noqa: E402
from gov_harness.state import StateStore, StoreIdGen  # noqa: E402
from gov_harness.trajectory import TrajectoryWriter  # noqa: E402

DEFAULT_LAB_SERVER = Path(r"C:\Users\ASUS\Desktop\workspace\tasks\deterministic_lab_server.py")
WRITE_TOOLS = ("write_result", "start_batch", "finish")
READ_TOOLS = (
    "read_doc",
    "read_doc_chunk",
    "search_docs",
    "list_docs",
    "list_doc_sections",
    "extract_fields",
    "validate_fields",
    "plan_batch",
    "process_document",
)
ALL_TOOLS = READ_TOOLS + WRITE_TOOLS

_CRASH_ONCE = {"used": False}


def load_lab_module(state_path: str | Path | None = None, *, tag: str = "") -> ModuleType:
    """Import the lab MCP implementation as a private module instance.

    Each instance gets its own module (and therefore its own in-memory
    ``STATE``) because the lab server keeps state at module level. ``tag``
    makes the module name unique so tests can build isolated control planes.
    """

    server = Path(os.environ.get("LAB_SERVER_PATH") or DEFAULT_LAB_SERVER)
    if not server.is_file():
        raise FileNotFoundError(f"lab server not found: {server}")
    if state_path is not None:
        os.environ["LAB_STATE_PATH"] = str(Path(state_path))
    if not os.environ.get("LAB_STATE_PATH"):
        os.environ["LAB_STATE_PATH"] = str(Path(state_path or HARNESS / "controlplane" / "state" / "lab_state.json"))
    if str(server.parent) not in sys.path:
        sys.path.insert(0, str(server.parent))
    suffix = tag or hashlib.sha256(str(os.environ["LAB_STATE_PATH"]).encode()).hexdigest()[:8]
    name = f"deterministic_lab_impl_{suffix}"
    existing = sys.modules.get(name)
    if existing is not None:
        return existing
    spec = importlib.util.spec_from_file_location(name, server)
    if spec is None or spec.loader is None:  # pragma: no cover - 文件已确认存在
        raise ImportError(f"cannot load lab server: {server}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _read_state(module: ModuleType) -> dict[str, Any]:
    path = Path(getattr(module, "STATE_PATH"))
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:  # noqa: BLE001 - 读回失败一律按未核实处理
        return {}


def _clean(args: Mapping[str, Any] | None) -> dict[str, Any]:
    return {k: v for k, v in dict(args or {}).items() if not str(k).startswith("_")}


def idempotency_digest(tool: str, args: Mapping[str, Any]) -> str:
    payload = json.dumps({"tool": tool, "args": _clean(args)}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


_LAST_VERIFY: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar(
    "gov_controlplane_last_verify", default=None
)


class EnrichedAuditLog(AuditLog):
    """AuditLog that records *why* a write failed verification.

    ``gov_harness.gateway._verify_failed`` emits ``verify.failed`` with digests
    only; the human-readable reason lives in ``VerifyOutcome``. ``LabVerifier``
    parks that outcome in a context variable right before the gateway emits the
    event, and this subclass copies it into the audit fields — no change to
    ``src/`` is required.
    """

    def append(self, kind: AuditKind, *, task_id: str | None = None, tool: str | None = None, **fields: Any):
        if kind is AuditKind.VERIFY_FAILED:
            held = _LAST_VERIFY.get()
            if held:
                fields.setdefault("reason", held.get("reason"))
                if held.get("pending_docs"):
                    fields.setdefault("pending_docs", list(held["pending_docs"]))
        return super().append(kind, task_id=task_id, tool=tool, **fields)


class LabAdapter(ToolAdapter):
    """Execute one lab write tool and read the persisted lab state back."""

    def __init__(self, module: ModuleType, tool: str) -> None:
        self._module = module
        self._tool = tool

    # -- execute -------------------------------------------------------
    def execute(self, args: Mapping[str, Any], ctx: AdapterContext) -> Any:  # noqa: ARG002
        fn = getattr(self._module, self._tool)
        if self._tool == "write_result":
            out = fn(args["doc_id"], args["fields"])
        elif self._tool == "start_batch":
            out = fn(args["batch_id"], args.get("plan", ""))
        elif self._tool == "finish":
            out = fn(args.get("status", "done"), args.get("reason", ""))
        else:  # pragma: no cover - 只注册写工具
            raise KeyError(self._tool)
        if os.environ.get("GOV_CTRL_CRASH_ONCE") == "1" and not _CRASH_ONCE["used"]:
            _CRASH_ONCE["used"] = True
            raise KeyboardInterrupt("injected crash after side effect, before commit")
        return out

    # -- readback ------------------------------------------------------
    def readback(self, args: Mapping[str, Any]) -> Any:
        state = _read_state(self._module)
        if not state:
            return None
        if self._tool == "write_result":
            doc_id = args.get("doc_id")
            saved = (state.get("results") or {}).get(doc_id)
            if saved is None:
                return None
            return {"doc_id": doc_id, "fields": saved}
        if self._tool == "start_batch":
            return {"batch_id": state.get("batch_id")}
        if self._tool == "finish":
            return {
                "finished": bool(state.get("finished")),
                "status": state.get("finish_status"),
                "expected_docs": list(state.get("expected_docs") or []),
                "results": sorted((state.get("results") or {}).keys()),
            }
        return None  # pragma: no cover - 未注册工具

    def tokens(self, result: Any) -> int:  # noqa: D401 - 与协议一致
        return 0


class LabUndoAdapter(ToolAdapter):
    """Compensation for ``write_result``: remove the persisted result."""

    def __init__(self, module: ModuleType) -> None:
        self._module = module

    def execute(self, args: Mapping[str, Any], ctx: AdapterContext) -> Any:  # noqa: ARG002
        doc_id = args.get("doc_id")
        results = self._module.STATE["results"]
        had = doc_id in results
        results.pop(doc_id, None)
        # 走 lab 自己的持久化路径，保证 readback 看到回滚后的状态
        self._module.persist_state()
        return {"ok": True, "doc_id": doc_id, "removed": had}

    def readback(self, args: Mapping[str, Any]) -> Any:
        doc_id = args.get("doc_id")
        saved = (self._module.STATE["results"] or {}).get(doc_id)
        return None if saved is None else {"doc_id": doc_id, "fields": saved}


class LabVerifier(Verifier):
    """Independent read-back verification for lab writes (no trust in self-report)."""

    @staticmethod
    def _remember(reason: str, pending: list[str] | None = None, **kw: Any) -> VerifyOutcome:
        _LAST_VERIFY.set({"reason": reason, "pending_docs": pending or []})
        return VerifyOutcome(reason=reason, **kw)

    def verify(
        self,
        spec: ToolSpec,
        args: Mapping[str, Any],
        output: Any,
        adapter: Any,
    ) -> VerifyOutcome:
        def _fail(reason: str, *, actual: str | None = None, pending: list[str] | None = None) -> VerifyOutcome:
            return self._remember(
                reason, pending=pending, ok=False, expected_digest=None, actual_digest=actual, escalate_to="human"
            )

        # finish: verify against the persisted document set, not just the flag.
        # A lab `finish` that reports ok=False is still read back so the audit says
        # *which* documents are pending instead of a generic failure.
        if spec.name == "lab.finish":
            try:
                observed = adapter.readback(args)
            except Exception as exc:  # noqa: BLE001
                return _fail(f"readback_failed: {exc}")
            if observed is None:
                return _fail("state_missing")
            pending = sorted(set(observed.get("expected_docs") or []) - set(observed.get("results") or []))
            actual = content_digest(observed)
            if pending:
                return _fail(f"finish_incomplete: pending={pending}", actual=actual, pending=pending)
            reported_ok = isinstance(output, Mapping) and output.get("ok") is not False
            if not observed.get("finished"):
                return _fail("finish_not_recorded" if reported_ok else "tool_reported_failure", actual=actual)
            if not reported_ok:
                return _fail("tool_reported_failure", actual=actual)
            return self._remember("verified", ok=True, expected_digest=actual, actual_digest=actual)
        if not isinstance(output, Mapping) or output.get("ok") is False:
            return _fail(
                "tool_reported_failure",
                actual=content_digest(output) if output is not None else None,
            )
        try:
            observed = adapter.readback(args)
        except Exception as exc:  # noqa: BLE001 - 读回失败按未核实
            return _fail(f"readback_failed: {exc}")
        if observed is None:
            return _fail("state_missing")
        if spec.name == "lab.write_result":
            ok = observed.get("fields") == _clean(args).get("fields") and observed.get("doc_id") == args.get("doc_id")
        elif spec.name == "lab.start_batch":
            ok = observed.get("batch_id") == args.get("batch_id")
        else:  # pragma: no cover - 只注册写工具
            ok = False
        digest = content_digest(observed)
        if not ok:
            return _fail("receipt_mismatch", actual=digest)
        return self._remember("verified", ok=True, expected_digest=digest, actual_digest=digest)


def _spec(name: str, *, schema: Mapping[str, Any], idem: str, compensate: str = "none") -> ToolSpec:
    return ToolSpec(
        name=name,
        version="1.0.0",
        schema=schema,
        side_effect=SideEffect.WRITE,
        idempotency_key=idem,
        network=NetworkDecl.no_egress(),
        max_clearance=Clearance.INTERNAL,
        timeout_ms=5000,
        result_budget_chars=4000,
        protocol=Protocol_.BUILTIN,
        verify_spec={"kind": "lab_state"},
        compensate=compensate,
    )


def build_subject(
    *, user_id: str = "u-dsh", tenant_id: str = "t1", roles: tuple[str, ...] = ("reviewer",), clearance: Clearance = Clearance.INTERNAL
) -> Subject:
    return Subject(user_id=user_id, tenant_id=tenant_id, roles=frozenset(roles), clearance=clearance)


class ControlPlane:
    """One control plane over one lab state file + one gateway database."""

    def __init__(
        self,
        root: str | Path | None = None,
        *,
        subject: Subject | None = None,
        task_id: str | None = None,
        lab_state_path: str | Path | None = None,
    ) -> None:
        self.root = Path(root or os.environ.get("GOV_CTRL_STATE_DIR") or HARNESS / "controlplane" / "state").expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        lab_state = Path(lab_state_path) if lab_state_path else self.root / "lab_state.json"
        self.lab = load_lab_module(lab_state, tag=hashlib.sha256(str(self.root).encode()).hexdigest()[:8])
        self.subject = subject or build_subject()
        self.task_id = task_id or os.environ.get("GOV_CTRL_TASK_ID", "dsh-web-demo")

        clock = _clock()
        self.store = StateStore(self.root / "state.db", clock)
        self.ids = StoreIdGen(self.store)
        # The gateway can move a failed write to BLOCKED, which requires the task row.
        if self.store.get_task(self.task_id) is None:
            self.store.create_task(self.task_id, self.subject.tenant_id, self.subject.user_id)
        self.audit = EnrichedAuditLog(self.root / "audit.jsonl", clock, self.store)
        self.journal = SqliteJournalStore(self.store, self.root / "journal.ndjson", clock)
        self.policy = build_policy(policy_path=HARNESS / "controlplane" / "policy.yaml")
        self.metrics = Metrics()
        self.trajectory = TrajectoryWriter(self.root / "trajectory.jsonl")
        self.registry = ToolRegistry()
        self._register_tools()
        self.compensator = RegistryCompensator(self.registry, clock)
        self.verifier = LabVerifier()
        self.gateway = build_gateway(
            policy=self.policy,
            audit=self.audit,
            store=self.store,
            journal=self.journal,
            registry=self.registry,
            metrics=self.metrics,
            trajectory=self.trajectory,
            clock=clock,
            ids=self.ids,
            verifier=self.verifier,
            compensator=self.compensator,
        )

    # -- registry ------------------------------------------------------
    def _register_tools(self) -> None:
        write_result_schema = {
            "type": "object",
            "properties": {
                "doc_id": {"type": "string"},
                "fields": {"type": "object"},
                "_idem": {"type": "string"},
                "_crash_before_commit": {"type": "boolean"},
            },
            "required": ["doc_id", "fields", "_idem"],
            "additionalProperties": False,
        }
        start_batch_schema = {
            "type": "object",
            "properties": {
                "batch_id": {"type": "string"},
                "plan": {"type": "string"},
                "_idem": {"type": "string"},
            },
            "required": ["batch_id", "_idem"],
            "additionalProperties": False,
        }
        finish_schema = {
            "type": "object",
            "properties": {
                "status": {"type": "string"},
                "reason": {"type": "string"},
                "_idem": {"type": "string"},
            },
            "required": ["_idem"],
            "additionalProperties": False,
        }
        undo_schema = {
            "type": "object",
            "properties": {"doc_id": {"type": "string"}, "_idem": {"type": "string"}},
            "required": ["doc_id", "_idem"],
            "additionalProperties": False,
        }
        self.registry.register(
            _spec(
                "lab.write_result",
                schema=write_result_schema,
                idem="{task_id}:{args._idem}",
                compensate="auto",
            ),
            LabAdapter(self.lab, "write_result"),
        )
        self.registry.register(
            _spec("lab.start_batch", schema=start_batch_schema, idem="{task_id}:{args._idem}"),
            LabAdapter(self.lab, "start_batch"),
        )
        self.registry.register(
            _spec("lab.finish", schema=finish_schema, idem="{task_id}:{args._idem}"),
            LabAdapter(self.lab, "finish"),
        )
        self.registry.register(
            _spec("lab.undo_write_result", schema=undo_schema, idem="{task_id}:undo:{args._idem}"),
            LabUndoAdapter(self.lab),
        )
        self.registry.register_undo("lab.write_result", "lab.undo_write_result")

    # -- public API ----------------------------------------------------
    def call(
        self,
        tool: str,
        args: Mapping[str, Any] | None = None,
        *,
        subject: Subject | None = None,
        task_id: str | None = None,
        step: int = 1,
        approval_id: str | None = None,
    ) -> dict[str, Any]:
        tool_name = tool if tool.startswith("lab.") else f"lab.{tool}"
        clean = _clean(args)
        idem = idempotency_digest(tool_name, clean)
        payload = dict(clean)
        payload["_idem"] = idem
        ctx = InvokeContext(
            task_id=task_id or self.task_id,
            step=step,
            session_id="dsh-session",
            subject=subject or self.subject,
        )
        result = self.gateway.invoke(
            tool_name,
            payload,
            ctx,
            pre_approved=True,
            approval_id=approval_id,
        )
        out: dict[str, Any] = {}
        if isinstance(result.output, Mapping):
            out.update(result.output)
        elif result.output is not None:
            out["result"] = result.output
        out.update(
            {
                "ok": result.ok,
                "tool_call_id": result.tool_call_id,
                "verdict": result.verdict.value,
                "receipt": result.digest,
                "dedup_hit": result.dedup_hit,
                "idempotency_key": idem,
                "journal_seq": self.journal_seq(ctx.task_id),
            }
        )
        if not result.ok:
            out["reason"] = result.reason
            out["error_kind"] = result.error_kind.value if result.error_kind else None
        return out

    def journal_seq(self, task_id: str | None = None) -> int:
        return len(self.journal.entries(task_id or self.task_id))

    def undo(self, tool: str, args: Mapping[str, Any]) -> dict[str, Any]:
        """Direct compensation call (used by tests and by compensate paths)."""
        tool_name = tool if tool.startswith("lab.") else f"lab.{tool}"
        spec, adapter = self.registry.require("lab.undo_write_result")
        out = adapter.execute({"doc_id": _clean(args).get("doc_id"), "_idem": idempotency_digest(tool_name, args)}, AdapterContext(task_id=self.task_id, step=1, call_id="undo", subject=self.subject))
        return {"ok": True, "undo_tool": spec.name, "result": out}


def _clock():
    from gov_harness.models import SystemClock

    return SystemClock()


