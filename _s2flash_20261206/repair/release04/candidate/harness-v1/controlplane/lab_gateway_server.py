"""MCP stdio server: lab tool surface, writes routed through gov_harness.Gateway.

Tool routing
------------
* read-only tools (read_doc / read_doc_chunk / search_docs / list_docs /
  list_doc_sections / extract_fields / validate_fields / plan_batch /
  process_document) -> the lab implementation directly; no journal, no
  idempotency (there is no side effect to account for);
* write tools (write_result / start_batch / finish) -> ``ControlPlane.call``
  i.e. ``gov_harness.Gateway.invoke`` with the full seven-step pipeline.

The server keeps the lab's stdio contract: one process, tool names identical to
``deterministic_lab_server`` so it can be swapped into a DSH profile without
touching the policy layer.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

HARNESS = Path(__file__).resolve().parents[1]
if str(HARNESS) not in sys.path:
    sys.path.insert(0, str(HARNESS))

from mcp.server.fastmcp import FastMCP  # noqa: E402

from controlplane.lab_gateway import ALL_TOOLS, ControlPlane  # noqa: E402


def _plan_text(plan: Any) -> str:
    """The lab chain accepts a JSON *string*; models often send a dict/list."""
    if plan is None:
        return ""
    if isinstance(plan, (dict, list)):
        return json.dumps(plan, ensure_ascii=False)
    return str(plan)


mcp = FastMCP("deterministic-lab")

_CP: ControlPlane | None = None


def control_plane() -> ControlPlane:
    global _CP
    if _CP is None:
        _CP = ControlPlane()
    return _CP


def lab() -> Any:
    return control_plane().lab


# ---------------------------------------------------------------------------
# read-only tools: direct passthrough
# ---------------------------------------------------------------------------
@mcp.tool(description="Read a whole document by doc_id.")
def read_doc(doc_id: str) -> str:
    return lab().read_doc(doc_id)


@mcp.tool(description="Read a slice of a document when read_doc was truncated.")
def read_doc_chunk(doc_id: str, offset: int = 0, limit: int = 1200) -> str:
    return lab().read_doc_chunk(doc_id, offset=offset, limit=limit)


@mcp.tool(description="Search documents by keyword.")
def search_docs(query: str, limit: int = 5) -> list:
    fn = getattr(lab(), "search_docs")
    try:
        return fn(query, limit=limit)
    except TypeError:
        return fn(query)


@mcp.tool(description="List every document id.")
def list_docs() -> list:
    return lab().list_docs()


@mcp.tool(description="List the sections of one document.")
def list_doc_sections(doc_id: str) -> dict:
    fn = getattr(lab(), "list_doc_sections", None)
    if fn is None:
        return {"ok": False, "error": "list_doc_sections unavailable"}
    return fn(doc_id)


@mcp.tool(description="Extract structured fields for a document.")
def extract_fields(doc_id: str) -> dict:
    return lab().extract_fields(doc_id)


@mcp.tool(description="Validate extracted fields for a document.")
def validate_fields(doc_id: str, fields: dict) -> dict:
    return lab().validate_fields(doc_id, fields)


@mcp.tool(
    description=(
        "Validate a structured batch plan before start_batch. Pass `plan` as a JSON string "
        "(a dict/list is accepted and serialized automatically). The plan must contain a "
        "`documents` mapping, e.g. "
        '{"documents": {"01_standard_cn.txt": {}}}. '
        "Do NOT pass expected_docs: this tool has no such parameter and unknown arguments are rejected."
    )
)
def plan_batch(plan: Any = "") -> dict:
    return lab().plan_batch(_plan_text(plan))


@mcp.tool(description="Composite: read, extract, validate and write one document.")
def process_document(doc_id: str) -> dict:
    fn = getattr(lab(), "process_document", None)
    if fn is None:
        return {"ok": False, "error": "process_document disabled (LAB_COMPOSITE!=1)"}
    return fn(doc_id)


# ---------------------------------------------------------------------------
# write tools: control plane
# ---------------------------------------------------------------------------
@mcp.tool(description="Persist a result for one document (control-plane routed).")
def write_result(doc_id: str, fields: dict) -> dict:
    return control_plane().call("write_result", {"doc_id": doc_id, "fields": fields})


@mcp.tool(
    description=(
        "Start a batch (control-plane routed). Arguments are exactly `batch_id` (string) and "
        "optionally `plan` (JSON string; dict/list accepted and serialized). Do NOT pass "
        "expected_docs or documents here: unknown arguments are rejected by the schema, and a "
        "list-valued plan is rejected by the lab chain."
    )
)
def start_batch(batch_id: str, plan: Any = "") -> dict:
    return control_plane().call("start_batch", {"batch_id": batch_id, "plan": _plan_text(plan)})


@mcp.tool(description="Finish the task (control-plane routed).")
def finish(status: str = "done", reason: str = "") -> dict:
    return control_plane().call("finish", {"status": status, "reason": reason})


def main() -> None:
    state_dir = os.environ.get("GOV_CTRL_STATE_DIR")
    if state_dir:
        Path(state_dir).mkdir(parents=True, exist_ok=True)
    mcp.run()


if __name__ == "__main__":
    main()

__all__ = ["mcp", "control_plane", "main", "ALL_TOOLS"]
