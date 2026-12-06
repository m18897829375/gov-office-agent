"""场景闭环编排（C3）：API 的领域后端。

职责：
- 创建场景任务：生成（`ScenarioGenerator`）→ 建 runtime task/api meta → 建 review task →
  经网关写 `draft.md` → 记 revision → 可选提交；
- 修订/回退/定稿：状态由 `review/` 持久化；产物仍经网关写；
- S1 批准门禁：批准前检查当前 revision 的 `output.citation_check.ok`；
- 列表/详情/revision/diff/队列/审计/事件源/meta/samples 的组装。

C3 注入 `FixtureGenerator`（契约/UI 演示）；C5 注入 `RealGenerator`（真引擎 + eval-v1），
本文件的状态机/网关/审计路径不变。
"""

from __future__ import annotations

import difflib
import inspect
import json
from functools import wraps
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from gov_harness.models import Autonomy, TaskStatus, text_digest
from review import (
    GateBlocked,
    REASON_CODES,
    REVIEW_POLICY_VERSION,
    ReviewForbidden,
    ReviewService,
    ReviewState,
    StateConflict,
    allowed_actions,
)
from scenarios import business_tools
from scenarios.artifacts import write_artifact
from scenarios.contracts import validate_input
from scenarios.generator import (
    PROMPT_VERSIONS,
    SCENARIO_EVAL_NAMES,
    SCENARIO_KEYS,
    SCENARIO_NAMES,
    GenerationError,
    GenerationResult,
    ScenarioGenerator,
    default_title,
    normalize_scenario,
)

DEFAULT_BUDGET: dict[str, Any] = {
    "max_tokens": 20000,
    "max_cost": 0.5,
    "max_steps": 30,
}

# ---------------------------------------------------------------------------
# B3：继续修改（草稿人给的指令）与文本材料（v0 只收纯文本）
# ---------------------------------------------------------------------------
#: 「继续修改」指令上限（字符）。指令越短越可控；超长不是"更自由"，而是多一处失控点。
INSTRUCTION_MAX_CHARS = 4000
#: 文本材料：篇数/每篇字数/文件名长度/扩展名白名单（与 S2 契约 `references` 同一口径）。
MATERIAL_MAX_FILES = 3
MATERIAL_MAX_CHARS = 8000
MATERIAL_NAME_MAX = 200
MATERIAL_EXTENSIONS: tuple[str, ...] = (".txt", ".md", ".markdown", ".text")
#: 只接受 `draft` 加材料（v0：材料在起草阶段进输入；审核中/已批准不得补料）。
MATERIAL_STATES: tuple[str, ...] = (ReviewState.DRAFT.value,)
#: 可「继续修改」起新 revision 的状态（`final` 起新周期，旧 final 只读）。
MESSAGE_STATES: tuple[str, ...] = (
    ReviewState.DRAFT.value,
    ReviewState.REJECTED.value,
    ReviewState.FINAL.value,
)


class MaterialRejected(ValueError):
    """材料被拒（类型/编码/大小/篇数/名称）；API 映射 400 + `details.reason`。"""

    def __init__(self, reason: str, message: str) -> None:
        self.reason = str(reason)
        super().__init__(message)


def _keyword_names(fn: Any) -> set[str] | None:
    """生成器 `generate` 接受的关键字名；`None` 表示有 `**kwargs`（收什么都行）。

    用途：`FixtureGenerator` / `RealGenerator` 没有 B3 的 `instruction`/`materials`
    形参，**不能**把新参数硬塞给它们（会 TypeError）；这里按签名分派，旧路径零改动。
    """
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):  # pragma: no cover - C 扩展/内建可调用
        return None
    names: set[str] = set()
    for param in sig.parameters.values():
        if param.kind is inspect.Parameter.VAR_KEYWORD:
            return None
        if param.name != "self":
            names.add(param.name)
    return names


def _material_name(value: Any) -> str:
    """校验材料文件名（只作 `references[].title`，不落文件系统、不允许路径）。"""
    raw = str(value or "").strip()
    if not raw or len(raw) > MATERIAL_NAME_MAX:
        raise MaterialRejected(
            "material_name_invalid",
            f"material name must be 1..{MATERIAL_NAME_MAX} characters",
        )
    if "/" in raw or "\\" in raw or raw in (".", ".."):
        raise MaterialRejected(
            "material_name_invalid", "material name must be a plain file name (no path)"
        )
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw):
        raise MaterialRejected(
            "material_name_invalid", "material name must not contain control characters"
        )
    suffix = Path(raw).suffix.lower()
    if suffix not in MATERIAL_EXTENSIONS:
        raise MaterialRejected(
            "material_type_denied",
            f"only text materials are accepted: {list(MATERIAL_EXTENSIONS)}",
        )
    return raw


def _material_text(value: Any) -> str:
    """校验材料正文：非空、≤8000 字、无 NUL、可 UTF-8 编码（纯文本白名单）。"""
    raw = value if isinstance(value, str) else ""
    if not raw.strip():
        raise MaterialRejected("material_empty", "material text must not be empty")
    if len(raw) > MATERIAL_MAX_CHARS:
        raise MaterialRejected(
            "material_too_large",
            f"material text must be at most {MATERIAL_MAX_CHARS} characters",
        )
    if "\x00" in raw:
        raise MaterialRejected(
            "material_encoding_invalid", "material text must be plain text (no NUL byte)"
        )
    try:
        raw.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise MaterialRejected(
            "material_encoding_invalid", "material text must be valid UTF-8 text"
        ) from exc
    return raw


def _next_doc_id(references: list[Mapping[str, Any]]) -> str:
    """下一个材料 `doc_id`（`mat-001`…；与既有 id 不撞，满足契约 `^[A-Za-z0-9_-]{1,40}$`）。"""
    used = {str(ref.get("doc_id") or "") for ref in references if isinstance(ref, Mapping)}
    for index in range(1, 1000):
        candidate = f"mat-{index:03d}"
        if candidate not in used:
            return candidate
    raise MaterialRejected("material_limit_reached", "no free material doc_id")  # pragma: no cover


def materials_view(input_data: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """任务输入 → 材料列表（只读视图：doc_id/name/chars/digest；不是第二份事实）。"""
    if not isinstance(input_data, Mapping):
        return []
    items: list[dict[str, Any]] = []
    for ref in input_data.get("references") or []:
        if not isinstance(ref, Mapping):
            continue
        text = str(ref.get("text") or "")
        items.append(
            {
                "doc_id": str(ref.get("doc_id") or ""),
                "name": str(ref.get("title") or ""),
                "chars": len(text),
                "digest": text_digest(text),
            }
        )
    return items


def _normalize_instruction(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        raise ValueError("instruction must be a non-empty string")
    if len(text) > INSTRUCTION_MAX_CHARS:
        raise ValueError(
            f"instruction must be at most {INSTRUCTION_MAX_CHARS} characters"
        )
    return text


def _extract_json_object(text: str) -> dict[str, Any] | None:
    """从正文里取一个 JSON 对象（容忍 ```json 围栏与前后说明文字）。"""
    raw = str(text or "").strip()
    if not raw:
        return None
    fenced = re.search(r"```(?:json)?\s*\n(.*?)```", raw, re.S)
    if fenced:
        raw = fenced.group(1).strip()
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", raw, re.S)
        if not match:
            return None
        try:
            parsed = json.loads(match.group(0))
        except json.JSONDecodeError:
            return None
    return parsed if isinstance(parsed, dict) else None


def _serialize_notice_revision(commit):
    from inspect import signature
    parameters = signature(commit)
    @wraps(commit)
    def ordered(self, task_id, *args, **options):
        actor = parameters.bind(self, task_id, *args, **options).arguments["actor"]
        task = self._review.get_task(task_id, actor, include_content=False)
        if task.get("scenario_key") == "S2":
            with self._api.serialize_notice_revision():
                return commit(self, task_id, *args, **options)
        return commit(self, task_id, *args, **options)
    return ordered


class ScenarioService:
    def __init__(
        self,
        *,
        rt: Any,
        api_store: Any,
        review: ReviewService,
        generator: ScenarioGenerator,
        sla_hours: float = 24.0,
        dsh_evidence_root: str | Path | None = None,
    ) -> None:
        self._rt = rt
        self._api = api_store
        self._review = review
        self._generator = generator
        self._sla = float(sla_hours)
        # WP13-B1：DSH 会话证据根目录（`<root>/dsh/*/meta.json`）。
        # `None` = 不做会话绑定（老调用方/纯夹具测试零影响）。
        self._dsh_root = (
            Path(dsh_evidence_root) if dsh_evidence_root is not None else None
        )
        from scenarios.file_library import FileLibrary
        self.library = FileLibrary(review._store.path)
        # 注册写工具（若已注册且指纹一致则复用）
        from scenarios.artifacts import register

        register(rt)
        # D2：业务写工具（biz.draft.write / biz.draft.submit / biz.revision.revise）
        business_tools.register(rt, review=self._review, api_store=self._api)

    @property
    def generator(self) -> ScenarioGenerator:
        return self._generator

    @property
    def review(self) -> ReviewService:
        return self._review

    def close(self) -> None:
        self._review.close()

    # ------------------------------------------------------------------
    # 创建 / 修订 / 回退 / 定稿
    # ------------------------------------------------------------------
    def supports_creation_recovery(self, scenario_key: str) -> bool:
        from scenarios.dsh_generator import DSHGenerator
        return scenario_key == "S2" and isinstance(self._generator, DSHGenerator)

    def create_for_request(self, on_open, operation_id, **kwargs):
        task_id = self._rt.ids.new("task")
        on_open(task_id)
        self.open_task(scenario_key=kwargs["scenario_key"], input_data=kwargs["input_data"],
                       actor=kwargs["actor"], title=kwargs["title"], sla_hours=kwargs["sla_hours"],
                       allocated_id=task_id)
        return self.create(**kwargs, initial_task_id=task_id, operation_id=operation_id)

    def confirmed_interrupted_draft(self, task_id, actor, operation_id):
        """Show only the current head if the original S2 generation actually wrote those bytes."""
        import hashlib
        from review import ReviewNotFound
        if not task_id or not self._dsh_root:
            return None
        try:
            view = self._review.get_task(task_id, actor, include_content=True)
        except ReviewNotFound:
            return None
        if view["created_by"] != actor.user_id or view["scenario_key"] != "S2":
            return None
        head = view["head"]
        if not head or head["source"] not in ("generated", "revised") or not head.get("content"):
            return None
        revision = head["revision"]
        digest = "sha256:" + hashlib.sha256(head["content"].encode()).hexdigest()
        parent_digest = None
        if revision == 2 and head.get("source") == "revised" and head.get("parent_revision") == 1:
            claim = self._api.idempotency_get("s2-directed-revision", task_id)
            parent = self._review.get_revision(task_id, 1, actor)
            if claim and claim["body_digest"] == parent["content_digest"] and parent.get("dsh_session_id"):
                parent_digest = claim["body_digest"]
        candidates = self._review.dsh_write_evidence(
            task_id, self._dsh_root, operation_id=operation_id, repair_parent_digest=parent_digest,
        )
        evidence = candidates.get(revision, set())
        if len(evidence) != 1 or digest != head["content_digest"] or digest != head["artifact_digest"]:
            return None
        receipt, session = next(iter(evidence))
        if receipt != digest or head["dsh_session_id"] not in (None, session):
            return None
        artifact = (Path(self._rt.root) / head["artifact_path"]).resolve()
        if not artifact.is_relative_to(Path(self._rt.root).resolve()) or not artifact.is_file():
            return None
        if hashlib.sha256(artifact.read_bytes()).hexdigest() != digest.removeprefix("sha256:"):
            return None
        self._review.bind_dsh_session(task_id, revision, digest, session, actor)
        pending = view.get("pending_review") or {}
        review_id = pending.get("id") if pending.get("revision") == revision else None
        return {
            "task_id": task_id, "revision": revision, "state": view["state"], "content": head["content"],
            "dsh_session_id": session, "artifact_digest": digest, "generation_status": "interrupted",
            "validation": head["validation"], "allowed_actions": view["allowed_actions"], "review_id": review_id,
        }

    def create(
        self,
        *,
        scenario_key: str,
        input_data: dict[str, Any],
        actor: Any,
        title: str | None = None,
        submit: bool = False,
        assemble: bool = True,
        sla_hours: float | None = None,
        initial_task_id: str | None = None,
        operation_id: str | None = None,
    ) -> dict[str, Any]:
        key = normalize_scenario(scenario_key)
        if not isinstance(input_data, dict):
            raise ValueError("input must be a JSON object")
        validate_input(key, input_data)
        gen = self._generator.generate(
            scenario_key=key,
            input_data=input_data,
            stage="initial",
            assemble=bool(assemble),
            **({"initial_task_id": initial_task_id, "operation_id": operation_id} if initial_task_id else {}),
        )
        # D3：生成器**已经**在别处（DSH 会话里的业务写工具）落了稿 → 只回读组装，
        # 不再建任务/二次落稿。旧路径（committed=False）逐字段不变。
        if getattr(gen, "committed", False):
            initial = self._committed_payload(gen, actor)
            if key == "S2" and gen.committed_revision == 1 and self.supports_creation_recovery(key):
                return self._repair_initial(initial, gen, actor, input_data, operation_id)
            return initial
        opened = self.open_task(
            scenario_key=key,
            input_data=input_data,
            actor=actor,
            title=title,
            sla_hours=sla_hours,
            prompt_version=gen.prompt_version,
            prompt_fingerprint=gen.prompt_fingerprint,
            served_by=gen.model,
        )
        task_id = opened["task_id"]
        revision = self.commit_draft(
            task_id,
            revision=1,
            content=gen.content,
            actor=actor,
            output=gen.output,
            validation=gen.validation,
            source="generated",
            request_id=gen.request_id,
            prompt_version=gen.prompt_version,
            prompt_fingerprint=gen.prompt_fingerprint,
            model=gen.model,
        )
        artifact = revision["artifact"]
        review_id: str | None = None
        if submit:
<<<<<<< current
            submitted = self.submit(task_id, actor)
            pending = submitted.get("pending_review") or {}
            review_id = pending.get("id")
||||||| A
            submitted = self._review.submit(task_id, actor)
            pending = submitted.get("pending_review") or {}
            review_id = pending.get("id")
=======
            submitted = self.submit(task_id, actor, revision["revision"])
            review_id = submitted.get("review_id")
>>>>>>> D
        view = self._review.get_task(task_id, actor)
        return self._payload(view, revision, artifact, review_id, gen, idempotent=False)

    def open_task(
        self,
        *,
        scenario_key: str,
        input_data: dict[str, Any],
        actor: Any,
        title: str | None = None,
        sla_hours: float | None = None,
        prompt_version: str = "",
        prompt_fingerprint: str = "",
        served_by: str = "dsh",
        allocated_id: str | None = None,
    ) -> dict[str, Any]:
        """只建任务、不生成不落稿（D2：`POST /v1/scenarios/tasks/open` 的领域动作）。

        等价于 C3 `create()` 的前半段：契约校验 → 分配 task_id → 建控制面任务与 api
        元数据 → 建 review 任务。`served_by` 由调用方给（生成器模型名；MCP 起草默认
        `dsh`），不在这里猜。
        """
        key = normalize_scenario(scenario_key)
        if not isinstance(input_data, dict):
            raise ValueError("input must be a JSON object")
        validate_input(key, input_data)
<<<<<<< current
        for ref in input_data.get("references", []):
            if ref["doc_id"].startswith("lib-"):
                match = re.fullmatch(r"lib-([0-9a-f]{24})-v([1-9][0-9]*)", ref["doc_id"])
                if not match or ref != self.library.reference(actor,match[1],int(match[2])):
                    raise ValueError("材料版本或正文与文件库不一致")
        task_id = self._rt.ids.new("task")
||||||| A
        task_id = self._rt.ids.new("task")
=======
        task_id = allocated_id or self._rt.ids.new("task")
>>>>>>> D
        session_id = f"sess-{task_id}"
        trace_id = f"tr-{task_id}"
        self._rt.store.create_task(task_id, actor.tenant_id, actor.user_id)
        self._api.task_meta_put(
            task_id,
            scenario=SCENARIO_EVAL_NAMES[key],
            autonomy=Autonomy.AUTONOMOUS_WITH_AUDIT.value,
            budget=dict(DEFAULT_BUDGET),
            session_id=session_id,
            trace_id=trace_id,
            clearance=actor.clearance.value,
            served_by=served_by,
            models_config=None,
        )
        self._review.create_task(
            task_id=task_id,
            scenario_key=key,
            scenario=SCENARIO_EVAL_NAMES[key],
            title=title or default_title(key, input_data),
            input_data=input_data,
            actor=actor,
            trace_id=trace_id,
            session_id=session_id,
            sla_hours=sla_hours,
            prompt_version=prompt_version,
            prompt_fingerprint=prompt_fingerprint,
            policy_fingerprint=self._rt.policy.fingerprint,
        )
        return {
            "task_id": task_id,
            "trace_id": trace_id,
            "session_id": session_id,
            "state": ReviewState.DRAFT.value,
            "scenario": SCENARIO_EVAL_NAMES[key],
            "scenario_key": key,
            "scenario_name": SCENARIO_NAMES[key],
            "input": input_data,
        }

    def _repair_initial(self, initial, gen, actor, inputs, operation_id):
        """One language pass for grounded work that needs rewriting. Missing sources stay editable."""
        issues = (gen.validation or {}).get("issues") or []
        fields = {"assignment", "required_action", "training", "报送", "考核", "deadline"}
        if not any(i.get("field") in fields for i in issues) or any(
                i.get("code") == "citation_doc_unknown" for i in issues):
            return initial
        task_id = gen.task_id
        view = self._review.get_task(task_id, actor, include_content=True)
        head = view.get("head") or {}
        if view["state"] != "draft" or head.get("revision") != 1 or view["input"] != inputs:
            return initial
        # Claim is committed before launching the child. A dead worker consumes this
        # optional pass; manual editing remains available, including after restart.
        if not self._api.claim_s2_repair(task_id, head["content_digest"]):
            return initial
        instruction = "只修正下列有原材料可对照的问题，保留其他正文和引用。\n" + "\n".join(
            str(i["message"]) for i in issues if i.get("field") in fields)
        try:
            repaired = self._generator.generate(
                scenario_key="S2", input_data=inputs, stage="revise", assemble=True,
                previous={"task_id":task_id, "parent_revision":1, "repair_parent_digest":head["content_digest"], "content":gen.content},
                instruction=instruction, materials=inputs.get("references"), operation_id=operation_id)
        except GenerationError as exc:
            if operation_id:
                # The create endpoint resolves the actual head and preserves the original failure.
                raise
            current = self._review.get_task(task_id, actor)
            if current["current_revision"] != 1 or current["input"] != inputs:
                raise
            initial["targeted_revision"] = {"status":"failed", "parent_revision":1, "detail":str(exc)[:300]}
            return initial
        result = self._committed_payload(repaired, actor)
        result["targeted_revision"] = {"status":"written", "parent_revision":1,
                                       "parent_digest":head["content_digest"], "revision":repaired.committed_revision}
        return result

    @_serialize_notice_revision
    def commit_draft(
        self,
        task_id: str,
        *,
        revision: int | None,
        content: str,
        actor: Any,
        output: Any = None,
        validation: Any = None,
        assemble: bool = True,
        source: str = "generated",
        request_id: str | None = None,
        prompt_version: str | None = None,
        prompt_fingerprint: str | None = None,
        model: str = "dsh",
        via_gateway: bool = False,
        initial_write_key: str | None = None,
        expected_parent: int | None = None,
        expected_input_digest: str | None = None,
    ) -> dict[str, Any]:
        """写一版 `draft.md` 并记 revision。

        - `via_gateway=False`（默认）：走既有 `scenario.write_artifact` + `review.add_revision`
          —— `create()` 用的就是这条路径，逐字段与 C3 等价（D2 不做行为漂移）；
        - `via_gateway=True`：走 D2 的业务写工具 `biz.draft.write` / `biz.revision.revise`
          （`POST /v1/scenarios/tasks/{task_id}/drafts`），一次业务写 = 1 行 tool_calls +
          1 条 tool_call 轨迹 + journal begin/commit；
        - `revision=None` 表示当前 head + 1。
        """
        if not isinstance(content, str) or not content.strip():
            raise ValueError("content must be a non-empty string")
        view = self._review.get_task(task_id, actor, include_content=False)
        if expected_parent is not None:
            from gov_harness.models import content_digest
            if expected_input_digest != content_digest(view["input"]):
                raise StateConflict("会话启动后材料已变化，请核对当前稿")
            head_revision = int(view.get("current_revision") or 0)
            if revision != expected_parent + 1 or head_revision not in (expected_parent, revision):
                raise StateConflict("会话目标版本已变化，请核对当前稿")
            if head_revision == revision:
                # Retry only the exact gateway operation; a manual revision at this
                # number must never be accepted as a machine write.
                head = view.get("head") or {}
                if not initial_write_key or head.get("source") != source or head.get("request_id") != initial_write_key:
                    raise StateConflict("目标版本已有其他写入")
        rev_no = (
            int(revision)
            if revision is not None
            else int(view.get("current_revision") or 0) + 1
        )
        operation_id = initial_write_key if expected_parent is not None else None
        if (expected_parent is None and via_gateway and source == "generated" and revision in (None, 1)
                and view.get("scenario_key") == "S2"
                and re.fullmatch(r"mcp-initial-[0-9a-f]{64}", initial_write_key or "")):
            from gov_harness.models import content_digest

            operation_id = content_digest({"key": initial_write_key, "actor": actor.user_id,
                                           "content": content, "output": output or {}, "assemble": assemble})
            head = view.get("head") or {}
            if (view.get("current_revision") == 1 and head.get("source") == "generated"
                    and head.get("request_id") == operation_id and view.get("state") in ("draft", "pending_review")):
                rev_no = 1
        if rev_no < 1:
            raise ValueError("revision must be >= 1")
        session_id = str(view.get("session_id") or f"sess-{task_id}")
        trace_id = str(view.get("trace_id") or f"tr-{task_id}")
        if via_gateway:
            if (view.get("scenario_key") == "S1" and isinstance(output, Mapping)
                    and ("evidence_ids" in output or output.get("refused") is True)):
                from scenarios.validators import validate_s1

                resolved = validate_s1(view.get("input") or {}, dict(output),
                                       model_raw=content, request_id=f"derive-{task_id}-r{rev_no}")
                if not resolved["validation"]["ok"]:
                    raise ValueError(resolved["validation"]["issues"][-1]["message"])
                content, output, validation = resolved["answer_md"], resolved, resolved["validation"]
            # D3：MCP 写工具现在同时承载 `content`（markdown 正文）与 `output`
            # （结构化事实，WP8/e199 补齐）。DSH 路径的历史形态是只传 content、
            # 由这里用确定性校验**派生** output/validation：
            #   - S1 的批准门禁读 `output.citation_check`，没有它任何 S1 都无法批准；
            #   - 只读校验器不产 tool_calls/journal（E172），派生发生在写调用内部，
            #     一次业务写仍然只有 1 行 tool_calls + 1 条轨迹。
            # 调用方显式给了 output/validation 时不派生（D2 行为不变）。
            if view.get("scenario_key") == "S2":
                # Validate the exact bytes destined for the gateway using the stored task input.
                from datetime import date
                from scenarios.real_generator import to_chinese_date
                from scenarios.validators import validate_s2

                output = validate_s2(view["input"], content, assemble=bool(assemble),
                                     date_cn=to_chinese_date(date.today()), model_raw=content,
                                     request_id=f"derive-{task_id}-r{rev_no}")
                content = output["draft_md"]
                validation = output["validation"]
            elif output is None and validation is None:
                derived = self._derive_scenario_output(
                    view, content=content, assemble=bool(assemble), revision=rev_no
                )
                if derived is not None:
                    output, validation = derived
            # WP8（e199）：显式 `output`（模型给的结构化事实，如 S1 citations / S3
            # decisions）且没有 `validation` 时，用同一套确定性校验器**校验 output**
            # 派生 output/validation；不伪造、不放松：校验不过就照旧落 None，由 review
            # 门禁显式拒绝。优先级：
            #   1) 显式 validation —— 永不覆盖；
            #   2) 显式 output → validate_s1/validate_s3（真实结构化事实）；
            #   3) 都没有 → 按 content 派生（旧 D3 行为，不变）。
            if validation is None and isinstance(output, Mapping):
                derived = self._derive_scenario_output(
                    view,
                    content=content,
                    assemble=bool(assemble),
                    revision=rev_no,
                    structured=output,
                )
                if derived is not None:
                    output, validation = derived
            return business_tools.write_draft(
                self._rt,
                review=self._review,
                task_id=task_id,
                request_id=operation_id,
                revision=rev_no,
                content=content,
                actor=actor,
                source=source,
                output=output,
                validation=validation,
                assemble=bool(assemble),
                prompt_version=prompt_version,
                prompt_fingerprint=prompt_fingerprint,
                model=model,
                session_id=session_id,
                trace_id=trace_id,
            )
        artifact = self._write(
            task_id,
            revision=rev_no,
            artifact="draft.md",
            content=content,
            actor=actor,
            session_id=session_id,
            trace_id=trace_id,
            model_id=model,
            prompt_fingerprint=str(prompt_fingerprint or ""),
        )
        recorded = self._review.add_revision(
            task_id,
            content=content,
            actor=actor,
            output=output,
            validation=validation,
            artifact=artifact,
            source=source,
            request_id=request_id,
            prompt_version=prompt_version,
            prompt_fingerprint=prompt_fingerprint,
        )
        return {
            **recorded,
            "task_id": task_id,
            "artifact": artifact,
            "content": content,
            "assemble": bool(assemble),
            "revision": int(recorded.get("revision") or rev_no),
        }

    def revise(
        self,
        task_id: str,
        actor: Any,
        *,
        mode: str = "regenerate",
        content: str | None = None,
        instruction: str | None = None,
        assemble: bool = True,
        expected_revision: int | None = None,
    ) -> dict[str, Any]:
        """修订（`regenerate` / `manual`）。

        B3 加性参数 `instruction`：起草人「继续修改」时给 AI 的指令。默认 `None`，
        旧调用方（`POST /revise` 不带 instruction）行为逐字段不变；给了就走
        `_generate()`，能识别 `instruction` 的生成器（`DSHGenerator`）会把它写进任务书，
        其余生成器退回旧口径（拼进 `feedback`）。
        """
        if mode == "manual":
            with self._api.serialize_notice_revision():
                return self._revise(task_id, actor, mode=mode, content=content, instruction=instruction,
                                    assemble=assemble, expected_revision=expected_revision)
        return self._revise(task_id, actor, mode=mode, content=content, instruction=instruction,
                            assemble=assemble, expected_revision=expected_revision)

    def _revise(self, task_id, actor, *, mode, content, instruction, assemble, expected_revision, new_input=None):
        current = self._review.get_task(task_id, actor, include_content=True)
        self._review.assert_can_revise(task_id, actor)
        head = current.get("head") or {}
        head_rev = int(head.get("revision") or 0)
        scenario_key = str(current["scenario_key"])
        if mode == "manual":
            if scenario_key != "S2":
                raise ValueError("manual revise is only supported for S2")
            if not isinstance(content, str) or not content.strip():
                raise ValueError("manual revise requires non-empty content")
            new_content = content
            if expected_revision is not None and expected_revision != head_rev:
                raise StateConflict("正文已有更新，请刷新后核对版本")
            from scenarios.validators import validate_s2
            output = validate_s2(new_input or current["input"], content, assemble=False, date_cn="", model_raw=content,
                                 request_id=f"manual-{task_id}-{head_rev + 1}")
            output.update(draft_md=content, manual=True)
            validation = output["validation"]
            gen = GenerationResult(
                content=new_content,
                output=output,
                validation=validation,
                request_id=f"manual-{task_id}-{head_rev + 1}",
                prompt_version=str(current.get("prompt_version") or ""),
                prompt_fingerprint=str(current.get("prompt_fingerprint") or ""),
                model="human",
                mock=False,
            )
            source = "manual"
        elif mode == "regenerate":
            feedback = self._feedback(current)
            input_data = current.get("input") or {}
            gen = self._generate(
                scenario_key=scenario_key,
                input_data=input_data,
                stage="revise",
                assemble=bool(assemble),
                feedback=feedback or None,
                previous={
                    # D3：DSH 生成器需要 task_id 才能调 `biz_revision_revise`；
                    # 旧生成器只读 content/output/validation，多这一个键零影响。
                    "task_id": task_id,
                    "parent_revision": head_rev,
                    "content": head.get("content"),
                    "output": head.get("output"),
                    "validation": head.get("validation"),
                },
                instruction=instruction,
                # B3：材料在任务输入的 `references` 里（`/materials` 已落库）；
                # 交给生成器只是"在任务书里点名"，不是第二份事实来源。
                materials=input_data.get("references"),
            )
            source = "revised"
            # D3：修订已经由生成器（DSH 会话里的 `biz.revision.revise`）落库 → 只回读。
            if getattr(gen, "committed", False):
                return self._committed_payload(gen, actor)
        else:
            raise ValueError("mode must be 'regenerate' or 'manual'")

        rev_no = head_rev + 1
        artifact = self._write(
            task_id,
            revision=rev_no,
            artifact="draft.md",
            content=gen.content,
            actor=actor,
            session_id=str(current.get("session_id") or f"sess-{task_id}"),
            trace_id=str(current.get("trace_id") or f"tr-{task_id}"),
            model_id=gen.model,
            prompt_fingerprint=gen.prompt_fingerprint,
        )
        revision = self._review.add_revision(
            task_id,
            content=gen.content,
            actor=actor,
            output=gen.output,
            validation=gen.validation,
            artifact=artifact,
            source=source,
            new_input=new_input,
            parent_revision=head_rev if head_rev > 0 else None,
            request_id=gen.request_id,
            prompt_version=gen.prompt_version,
            prompt_fingerprint=gen.prompt_fingerprint,
        )
        return {
            "task_id": task_id,
            "state": revision["state"],
            "revision": revision["revision"],
            "parent_revision": revision["parent_revision"],
            "source": source,
            "content": gen.content,
            "output": gen.output,
            "validation": gen.validation,
            "artifact": {**artifact, **self._artifact_origin(revision["revision_view"])},
            "model": gen.model,
            "mock": gen.mock,
            # WP13-B1：修订轮同样带会话绑定（非 DSH 路径退回业务占位会话号）
            **self._session_fields(current, gen),
        }

    @_serialize_notice_revision
    def restore(
        self, task_id: str, target_revision: int, actor: Any
    ) -> dict[str, Any]:
        current = self._review.assert_can_restore(task_id, int(target_revision), actor)
        target = current["target"]
        head_rev = int(current["current_revision"])
        rev_no = head_rev + 1
        view = self._review.get_task(task_id, actor, include_content=False)
        artifact = self._write(
            task_id,
            revision=rev_no,
            artifact="draft.md",
            content=str(target["content"]),
            actor=actor,
            session_id=str(view.get("session_id") or f"sess-{task_id}"),
            trace_id=str(view.get("trace_id") or f"tr-{task_id}"),
            model_id="human",
            prompt_fingerprint=str(view.get("prompt_fingerprint") or ""),
        )
        revision = self._review.add_revision(
            task_id,
            content=str(target["content"]),
            actor=actor,
            output=target.get("output"),
            validation=target.get("validation"),
            artifact=artifact,
            source="restored",
            parent_revision=int(target["revision"]),
            restored_from=head_rev,
            prompt_version=str(view.get("prompt_version") or ""),
            prompt_fingerprint=str(view.get("prompt_fingerprint") or ""),
        )
        return {
            "task_id": task_id,
            "state": revision["state"],
            "revision": revision["revision"],
            "parent_revision": revision["parent_revision"],
            "restored_from": revision["restored_from"],
            "source": "restored",
            "content": target["content"],
            "output": target.get("output"),
            "validation": target.get("validation"),
            "artifact": {**artifact, **self._artifact_origin(revision["revision_view"])},
        }

    def finalize(self, task_id: str, actor: Any) -> dict[str, Any]:
        view = self._review.get_task(task_id, actor, include_content=True)
        if view["state"] == ReviewState.FINAL.value:
            result = self._review.finalize(task_id, actor)
            self._rt.store.set_task_status(task_id, TaskStatus.COMPLETED)
            return {
                "task_id": task_id,
                "state": "final",
                "final_revision": result.get("final_revision"),
                "final_artifact": result.get("final_artifact"),
                "idempotent_replay": True,
            }
        if view["state"] != ReviewState.APPROVED.value:
            # 让 review 域抛 IllegalTransition 并落审计（不先写 final 产物）
            self._review.finalize(task_id, actor)
        head = view.get("head") or {}
        revision = int(head.get("revision") or 0)
        if revision < 1:
            raise ValueError("cannot finalize a task without a revision")
        artifact = self._write(
            task_id,
            revision=revision,
            artifact="final.md",
            content=str(head.get("content") or ""),
            actor=actor,
            session_id=str(view.get("session_id") or f"sess-{task_id}"),
            trace_id=str(view.get("trace_id") or f"tr-{task_id}"),
            model_id="human",
            prompt_fingerprint=str(view.get("prompt_fingerprint") or ""),
        )
        result = self._review.finalize(task_id, actor, final_artifact=artifact, expected_revision=revision)
        self._rt.store.set_task_status(task_id, TaskStatus.COMPLETED)
        return {
            "task_id": task_id,
            "state": "final",
            "final_revision": result.get("final_revision"),
            "final_artifact": result.get("final_artifact") or artifact,
            "idempotent_replay": result["idempotent_replay"],
        }

    # ------------------------------------------------------------------
    # B3：继续修改（指令）与文本材料
    # ------------------------------------------------------------------
    def add_message(
        self,
        task_id: str,
        actor: Any,
        *,
        instruction: str,
        submit: bool = False,
    ) -> dict[str, Any]:
        """「继续修改」：把指令交给 AI 起一个新 revision（可顺便提交审核）。

        允许的状态：`draft` / `rejected` / `final`（`final` 起新周期，旧 final 只读）。
        `pending_review` / `approved` **一律 409**：必须先由审核人批准/驳回（或等超时），
        系统不绕过人审；也不因为"起草人想改"就把待审版本顶掉。

        `submit=True` 且 DSH 会话里模型已按契约自行提交（任务已在 `pending_review`）时，
        本方法**复用那张待审单**（不重复提交、不给假 409）；否则由本方法提交。

        返回 `{task_id, revision, session_id, state}`（另带加性字段：本轮指令、
        `parent_revision`、`review_id`、`generation_status` 等）。**不产生**
        `biz_finalize` / 批准能力：本方法只会 revise（+ 可选 submit）。
        """
        text = _normalize_instruction(instruction)
        view = self._review.get_task(task_id, actor, include_content=True)
        state = str(view.get("state") or "")
        if state in (ReviewState.PENDING_REVIEW.value, ReviewState.APPROVED.value):
            raise StateConflict(
                f"task {task_id} is in {state}: finish the human review "
                "(approve/reject/timeout) before asking the AI to revise again; "
                "the system does not bypass review"
            )
        result = self.revise(task_id, actor, mode="regenerate", instruction=text)
        state_after = str(result.get("state") or "")
        review_id: str | None = None
        submission_error: str | None = None
        if submit and state_after == ReviewState.PENDING_REVIEW.value:
            # DSH 契约要求"落稿后提交审批"：模型可能**在会话里已经提交**这一版。
            # 此时"改完顺便提交"的意图已经满足：取那张待审单，不重复提交（否则 409 假失败）。
            pending = self._review.get_task(
                task_id, actor, include_content=False
            ).get("pending_review") or {}
            if isinstance(pending, Mapping):
                review_id = pending.get("id")
        elif submit:
            # The revision is already committed. Preserve it if the AI submission
            # fails a gate so the client can display and repair the same version.
            try:
<<<<<<< current
                submitted = self.submit_via_gateway(task_id, actor)
            except (StateConflict, GateBlocked) as exc:
||||||| A
                submitted = self.submit_via_gateway(task_id, actor)
            except StateConflict as exc:
=======
                submitted = self.submit_via_gateway(task_id, actor, result.get("revision"))
            except StateConflict as exc:
>>>>>>> D
                submission_error = str(exc)
                state_after = self._review.get_task(task_id, actor)["state"]
            else:
                state_after = str(submitted["state"])
                review_id = submitted.get("review_id")
        return {
            "task_id": task_id,
            "revision": int(result.get("revision") or 0),
            "parent_revision": result.get("parent_revision"),
            "session_id": result.get("session_id"),
            "dsh_session_id": result.get("dsh_session_id"),
            "state": state_after,
            "instruction": text,
            # `submitted` = 本次调用的结果处于待审（AI 自己提交或本方法提交），不是"批准"。
            "submitted": bool(review_id),
            "submission_error": submission_error,
            "review_id": review_id,
            "source": result.get("source"),
            "model": result.get("model"),
            "mock": result.get("mock"),
            "generation_status": result.get("generation_status"),
        }

    def list_materials(self, task_id: str, actor: Any) -> dict[str, Any]:
        """材料列表（只读；可见性同任务详情）。"""
        view = self._review.get_task(task_id, actor, include_content=True)
        materials = materials_view(view.get("input") or {})
        return {
            "task_id": view["id"],
            "state": view["state"],
            "scenario_key": view["scenario_key"],
            "materials": materials,
            "total": len(materials),
            "limits": self._material_limits(),
        }

    @_serialize_notice_revision
    def add_material(
        self, task_id: str, actor: Any, *, name: str, text: str
    ) -> dict[str, Any]:
        """加一篇**纯文本**材料（v0）：写进任务输入 `references`，下一次 revise 带上。

        - 仅 `draft` 接受（`pending_review`/`approved`/`rejected`/`final` → 409）；
        - 仅创建人（其余 403，与修订同一口径）；
        - v0 只支持 S2（`references` 是 S2 输入契约里的字段；S1/S3 材料口径不同，
          不做"把任意文本塞进别的场景"的映射）；
        - 白名单：`.txt/.md/.markdown/.text`、≤3 篇、每篇 ≤8000 字、纯文本（无 NUL）；
        - **不提供**任意文件系统/上传执行入口：`name` 只是标题，不落盘、不解析。
        """
        safe_name = _material_name(name)
        body = _material_text(text)
        view = self._review.get_task(task_id, actor, include_content=True)
        if str(view.get("created_by") or "") != str(actor.user_id):
            raise ReviewForbidden(
                f"only the creator can add materials to {task_id} "
                f"(creator={view.get('created_by')})"
            )
        scenario_key = str(view.get("scenario_key") or "")
        if scenario_key != "S2":
            raise MaterialRejected(
                "material_scenario_unsupported",
                f"text materials are only supported for S2 (task scenario={scenario_key})",
            )
        state = str(view.get("state") or "")
        if state not in MATERIAL_STATES:
            raise StateConflict(
                f"task {task_id} is in {state}: materials are only accepted in draft"
            )
        input_data = dict(view.get("input") or {})
        references = [
            dict(ref) for ref in (input_data.get("references") or []) if isinstance(ref, Mapping)
        ]
        if len(references) >= MATERIAL_MAX_FILES:
            raise MaterialRejected(
                "material_limit_reached",
                f"at most {MATERIAL_MAX_FILES} materials per task",
            )
        doc_id = _next_doc_id(references)
        references.append({"doc_id": doc_id, "title": safe_name, "text": body})
        input_data["references"] = references
        # 契约兜底：材料必须仍是合法的 S2 输入（≤3 篇 / 每篇 ≤8000 / doc_id 形状）。
        validate_input("S2", input_data)
        self._persist_input(task_id, input_data, view)
        materials = materials_view(input_data)
        return {
            "task_id": task_id,
            "state": state,
            "doc_id": doc_id,
            "materials": materials,
            "total": len(materials),
            "limits": self._material_limits(),
        }

    # ------------------------------------------------------------------
    # 审批（含 S1 引用门禁）
    # ------------------------------------------------------------------
    def adopt_file_version(self, task_id, actor, file_id, expected_revision, version):
        with self._api.serialize_notice_revision():
            task = self._review.get_task(task_id, actor, include_content=True)
            self._review.assert_can_revise(task_id,actor)
            if task["state"] not in ("draft","rejected") or task["current_revision"] != expected_revision:
                raise StateConflict("任务状态或版本已变化")
            data = dict(task["input"])
            refs = list(data.get("references") or [])
            for i, ref in enumerate(refs):
                if ref["doc_id"].startswith("lib-"+file_id+"-v"):
                    old_version = int(ref["doc_id"].rsplit("-v",1)[1])
                    if version <= old_version:
                        raise StateConflict("请选择较新的文件版本")
                    refs[i] = self.library.reference(actor,file_id,version)
                    break
            else:
                raise ValueError("任务没有采用此文件")
            data["references"] = refs
            validate_input("S2",data)
            return self._revise(task_id,actor,mode="manual",content=task["head"]["content"],instruction=None,
                                assemble=False,expected_revision=expected_revision,new_input=data)

    def decide(
        self,
        review_id: str,
        actor: Any,
        *,
        decision: str,
        reason_code: str | None = None,
        reason_text: str | None = None,
        confirmed_decisions: list[int] | None = None,
    ) -> dict[str, Any]:
        review_row, task = self._review.review_task(review_id, actor)
        # 角色/自审先于场景门禁：非审核角色、或提交人自审，直接交给 review 域报 403。
        if not (actor.roles & {"reviewer", "admin"}):
            return self._review.decide(
                review_id,
                actor,
                decision=decision,
                reason_code=reason_code,
                reason_text=reason_text,
            )
        if review_row.get("submitter_id") == actor.user_id:
            return self._review.decide(
                review_id,
                actor,
                decision=decision,
                reason_code=reason_code,
                reason_text=reason_text,
            )
        if task["scenario_key"] == "S1" and str(decision or "").strip().lower() == "approve":
            head = task.get("head") or {}
            output = head.get("output") or {}
            check = output.get("citation_check") or {}
            if check.get("ok") is not True:
                self._review.gate_block(
                    task["id"],
                    actor,
                    review_id=review_id,
                    gate="citation_check",
                    reason="unverified_citations",
                    details={"citation_check": check},
                )
            if (head.get("validation") or {}).get("ok") is not True:
                self._review.gate_block(
                    task["id"], actor, review_id=review_id, gate="answer_validation",
                    reason="unverified_answer", details={"validation": head.get("validation")},
                )
            if output.get("refused"):
                from scenarios.validators import policy_refusal_markdown

                if (output.get("citations") or (head.get("content") or "").strip()
                        != policy_refusal_markdown(task.get("input") or {})):
                    self._review.gate_block(task["id"], actor, review_id=review_id, gate="refusal_evidence",
                                            reason="unverified_refusal_text")
            else:
                from scenarios.validators import check_citations, policy_claim_issues

                citations = output.get("citations") or []
                original = (task.get("input") or {}).get("documents") or []
                checked = check_citations(original, citations)
                issues = policy_claim_issues(head.get("content") or "", citations)
                if not checked["ok"] or issues:
                    self._review.gate_block(
                        task["id"], actor, review_id=review_id, gate="claim_evidence",
                        reason="unverified_claims", details={"issues": issues, "citations": checked},
                    )
        return self._review.decide(
            review_id,
            actor,
            decision=decision,
            reason_code=reason_code,
            reason_text=reason_text,
            confirmed_decisions=confirmed_decisions,
        )

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    def get_task(self, task_id: str, actor: Any) -> dict[str, Any]:
        view = self._review.get_task(task_id, actor, include_content=True)
        if self._dsh_root and any(r["source"] in ("generated", "revised") and not r["dsh_session_id"]
                                  for r in view["revisions"]):
            if self._review.recover_dsh_sessions(task_id, self._dsh_root):
                view = self._review.get_task(task_id, actor, include_content=True)
        warning = self._api.interrupted_creation(task_id)
        if warning:
            view["interrupted_creation"] = warning
        return self._enrich(view)

    def get_revision(self, task_id: str, revision: int, actor: Any) -> dict[str, Any]:
        detail = self._review.get_revision(task_id, int(revision), actor)
        if self._dsh_root and detail["origin_dsh_session_id"] is None:
            if self._review.recover_dsh_sessions(task_id, self._dsh_root):
                return self._review.get_revision(task_id, int(revision), actor)
        return detail

    def list_tasks(
        self,
        actor: Any,
        *,
        state: str | None = None,
        scenario_key: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> dict[str, Any]:
        result = self._review.list_tasks(
            actor,
            state=state,
            scenario_key=normalize_scenario(scenario_key) if scenario_key else None,
            limit=limit,
            offset=offset,
        )
        for item in result["items"]:
            item["scenario_name"] = SCENARIO_NAMES.get(item["scenario_key"], item["scenario"])
        return result

    def list_queue(
        self,
        actor: Any,
        *,
        status: str = "pending",
        scenario_key: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> dict[str, Any]:
        result = self._review.list_queue(
            actor,
            status=status,
            scenario_key=normalize_scenario(scenario_key) if scenario_key else None,
            limit=limit,
            offset=offset,
        )
        for item in result["items"]:
            item["scenario_name"] = SCENARIO_NAMES.get(item["scenario_key"], item["scenario"])
        return result

    def diff(
        self,
        task_id: str,
        actor: Any,
        *,
        from_revision: int | None = None,
        to_revision: int | None = None,
    ) -> dict[str, Any]:
        view = self._review.get_task(task_id, actor, include_content=False)
        head = int(view["current_revision"])
        to_rev = int(to_revision) if to_revision is not None else head
        if to_rev < 1:
            raise ValueError("to_revision must be >= 1")
        from_rev = (
            int(from_revision)
            if from_revision is not None
            else max(1, to_rev - 1)
        )
        if from_rev < 1:
            raise ValueError("from_revision must be >= 1")
        left = self._review.get_revision(task_id, from_rev, actor)
        right = self._review.get_revision(task_id, to_rev, actor)
        unified = "".join(
            difflib.unified_diff(
                str(left["content"]).splitlines(keepends=True),
                str(right["content"]).splitlines(keepends=True),
                fromfile=f"r{from_rev}",
                tofile=f"r{to_rev}",
                n=3,
            )
        )
        added = sum(
            1
            for line in unified.splitlines()
            if line.startswith("+") and not line.startswith("+++")
        )
        removed = sum(
            1
            for line in unified.splitlines()
            if line.startswith("-") and not line.startswith("---")
        )
        return {
            "from": from_rev,
            "to": to_rev,
            "from_digest": left["content_digest"],
            "to_digest": right["content_digest"],
            "unified": unified,
            "stats": {"added": added, "removed": removed},
        }

    def validate_submission(self, task, actor):
        from scenarios.validators import validate_s2
        if task["created_by"] != actor.user_id:
            raise ReviewForbidden("只有经办人可以送审")
        head = task["head"]
<<<<<<< current
        if head["revision"] != task["current_revision"]:
            raise StateConflict("正文版本已变化")
||||||| A
=======
        import hashlib
        root = Path(self._rt.root).resolve()
        path = (root / str(head.get("artifact_path") or "")).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            raise StateConflict("待送审版本产物缺失，请核对该版文件")
        digest = "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()
        if (digest != head.get("artifact_digest") or digest != head.get("content_digest")
                or digest != "sha256:" + hashlib.sha256(head["content"].encode("utf8")).hexdigest()):
            raise StateConflict("待送审版本正文与产物摘要不一致")
>>>>>>> D
        inputs = head.get("input_snapshot") or task["input"]
        if inputs != task["input"]:
            raise StateConflict("材料已变化，请使用当前材料保存或重新生成稿件再送审")
        check = validate_s2(inputs, head["content"], assemble=False, date_cn="",
                            model_raw=head["content"], request_id="submit")["validation"]
        if not check["ok"]:
            self._review.gate_block(task["id"], actor, review_id=None, gate="s2_validation",
                                    reason="validation.ok=false："+"；".join(x["message"] for x in check["issues"]), details=check)

    @_serialize_notice_revision
    def submit(self, task_id: str, actor: Any, expected_revision: int | None = None) -> dict[str, Any]:
        task = self._review.get_task(task_id, actor, include_content=True)
        revision = int(task["current_revision"])
        if expected_revision is not None and revision != expected_revision:
            raise StateConflict("待提交版本已变化，请刷新后核对")
        if task["scenario_key"] == "S2" and task["state"] == "draft" and revision:
            self.validate_submission(task, actor)
        view = self._review.submit(task_id, actor, expected_revision=revision)
        pending = view.get("pending_review") or {}
        return {
            "task_id": task_id,
            "state": view["state"],
            "review_id": pending.get("id"),
            "due_at": view.get("due_at"),
            "pending_review": pending,
        }

<<<<<<< current
    def submit_via_gateway(self, task_id: str, actor: Any, expected_revision: int | None = None) -> dict[str, Any]:
||||||| A
    def submit_via_gateway(self, task_id: str, actor: Any) -> dict[str, Any]:
=======
    @_serialize_notice_revision
    def submit_via_gateway(self, task_id: str, actor: Any, expected_revision: int | None = None) -> dict[str, Any]:
>>>>>>> D
        """经网关提交审批（D2）：`biz.draft.submit` 落 1 行 tool_calls + journal。

        与 `submit()` 同一返回形状（多带 `dedup_hit` 等凭证字段），状态机行为一致。
        """
<<<<<<< current
        view = self._review.get_task(task_id, actor, include_content=False)
        if expected_revision is not None and view["current_revision"] != expected_revision:
            raise StateConflict("待提交版本已变化")
||||||| A
        view = self._review.get_task(task_id, actor, include_content=False)
=======
        view = self._review.get_task(task_id, actor, include_content=True)
        if expected_revision is not None and view["current_revision"] != expected_revision:
            raise StateConflict("待提交版本已变化，请刷新后核对")
>>>>>>> D
        if view["scenario_key"] == "S2" and view["state"] == "draft" and view["current_revision"]:
            self.validate_submission(view, actor)
        result = business_tools.submit_draft(
            self._rt,
            review=self._review,
            task_id=task_id,
            revision=int(view.get("current_revision") or 0),
            actor=actor,
            session_id=str(view.get("session_id") or ""),
            trace_id=str(view.get("trace_id") or ""),
        )
        detail = self._review.get_task(task_id, actor)
        pending = detail.get("pending_review") or {}
        return {
            "task_id": task_id,
            "state": detail["state"],
            "review_id": pending.get("id"),
            "due_at": detail.get("due_at"),
            "pending_review": pending,
            "dedup_hit": bool(result.get("dedup_hit")),
            "idempotency_key": result.get("idempotency_key"),
            "tool": result.get("tool"),
            "tool_call_id": result.get("tool_call_id"),
        }

    def audit(
        self, task_id: str | None, actor: Any
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        if task_id:
            self._review.get_task(task_id, actor, include_content=False)
        elif not (actor.roles & {"reviewer", "admin"}):
            from review import ReviewForbidden

            raise ReviewForbidden("audit export for all tasks requires reviewer/admin")
        ok, broken = self._review.verify_audit()
        return self._review.audit_events(task_id), {
            "chain_ok": ok,
            "first_broken_seq": broken,
        }

    def event_sources(
        self, task_id: str, actor: Any
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        self._review.get_task(task_id, actor, include_content=False)
        return (
            self._review.audit_events(task_id),
            self._rt.audit.query(task_id=task_id),
        )

    def meta(self, principal: Any) -> dict[str, Any]:
        return {
            "scenarios": [
                {
                    "key": key,
                    "name": SCENARIO_NAMES[key],
                    "scenario": SCENARIO_EVAL_NAMES[key],
                    "contract": f"contracts/{key}.schema.json",
                    "prompt_version": PROMPT_VERSIONS[key],
                }
                for key in SCENARIO_KEYS
            ],
            "states": [state.value for state in ReviewState],
            "transitions": [
                {
                    "state": state.value,
                    "actions": [a.value for a in allowed_actions(state)],
                }
                for state in ReviewState
            ],
            "reason_codes": list(REASON_CODES),
            "roles": {"drafter": "clerk", "reviewer": "reviewer", "admin": "admin"},
            "sla_hours": self._sla,
            "engine": self._generator.describe(),
            "policy_fingerprint": self._rt.policy.fingerprint,
            "review_policy_version": REVIEW_POLICY_VERSION,
            "me": principal.to_dict()
            if hasattr(principal, "to_dict")
            else dict(principal or {}),
        }

    def samples(self, scenario_key: str) -> dict[str, Any]:
        return self._generator.samples(normalize_scenario(scenario_key))

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------
    def _write(
        self,
        task_id: str,
        *,
        revision: int,
        artifact: str,
        content: str,
        actor: Any,
        session_id: str,
        trace_id: str,
        model_id: str,
        prompt_fingerprint: str,
    ) -> dict[str, Any]:
        return write_artifact(
            self._rt,
            task_id=task_id,
            revision=int(revision),
            artifact=artifact,
            content=content,
            actor=actor,
            session_id=session_id,
            trace_id=trace_id,
            model_id=model_id,
            prompt_fingerprint=prompt_fingerprint,
        )

    @staticmethod
    def _feedback(view: dict[str, Any]) -> str:
        for row in reversed(view.get("reviews") or []):
            if row.get("action") == "reject":
                code = str(row.get("reason_code") or "").strip()
                text = str(row.get("reason_text") or "").strip()
                return f"审核意见（{code}）：{text}".strip()
        return ""

    @staticmethod
    def _material_limits() -> dict[str, Any]:
        return {
            "max_files": MATERIAL_MAX_FILES,
            "max_chars": MATERIAL_MAX_CHARS,
            "max_name_chars": MATERIAL_NAME_MAX,
            "extensions": list(MATERIAL_EXTENSIONS),
            "states": list(MATERIAL_STATES),
            "kind": "text",
        }

    def _persist_input(self, task_id: str, input_data: Mapping[str, Any], previous: dict) -> None:
        """把任务输入（含新加的材料 `references`）写回 review 任务。

        `review/` 没有公开的"更新任务输入"入口，而 B3 的改动面只到
        `scenarios/**` + `api/scenarios.py`；这里复用 `ReviewStore.update_task`
        （store 的公开方法）落库。拿不到就**显式失败**，不静默丢材料。
        """
        ok = self._review._store.update_draft_input(task_id, previous["current_revision"],
            json.dumps(previous["input"], ensure_ascii=False,sort_keys=True),
            json.dumps(input_data,ensure_ascii=False,sort_keys=True),self._rt.clock.now().isoformat())
        if not ok:
            raise StateConflict("材料、正文或审核状态已变化，请刷新后重试")

    def _generate(
        self,
        *,
        scenario_key: str,
        input_data: dict[str, Any],
        stage: str,
        assemble: bool,
        feedback: str | None = None,
        previous: Mapping[str, Any] | None = None,
        instruction: str | None = None,
        materials: Any = None,
    ) -> GenerationResult:
        """调生成器；`instruction` / `materials` 是 B3 的**加性**参数。

        生成器协议没有这两个关键字时（`FixtureGenerator` / `RealGenerator`）：
        指令退回旧口径（拼进 `feedback` 的「补充要求」），材料本来就在
        `input_data["references"]` 里（`render_prompt` 会把它整段放进 prompt）。
        这样老引擎零改动、也不会因多了关键字而 TypeError。
        """
        generate = self._generator.generate
        accepts = _keyword_names(generate)
        kwargs: dict[str, Any] = {
            "scenario_key": scenario_key,
            "input_data": input_data,
            "stage": stage,
            "assemble": bool(assemble),
            "feedback": feedback or None,
            "previous": dict(previous) if previous else None,
        }
        text = str(instruction or "").strip()
        if text:
            if accepts is None or "instruction" in accepts:
                kwargs["instruction"] = text
            else:
                combined = (str(feedback or "") + f"\n补充要求：{text}").strip()
                kwargs["feedback"] = combined or None
        if materials and (accepts is None or "materials" in accepts):
            kwargs["materials"] = list(materials)
        return generate(**kwargs)

    # -- D3：committed 生成器的回读组装 / 网关写的 output 派生 --------------
    @staticmethod
    def _artifact_origin(view: dict[str, Any]) -> dict[str, Any]:
        return {key: view.get(key) for key in ("revision", "source", "dsh_session_id", "origin_dsh_session_id", "origin_revision")}

    def _committed_payload(
        self, gen: GenerationResult, actor: Any
    ) -> dict[str, Any]:
        """`committed=True` 的生成结果 → 与旧 `_payload` 同形的响应（不再落稿）。

        `idempotent=False`（这是一次新的生成，不是幂等重放）。`review_id` 取会话内
        已提交的待审单（DSH 契约里模型会自己 submit）；没提交则为 None。
        """
        task_id = str(getattr(gen, "task_id", "") or "").strip()
        if not task_id:
            raise GenerationError(
                "generator reported committed=True without task_id"
            )
        view = self._review.get_task(task_id, actor)
        revision_no = gen.committed_revision or int(view.get("current_revision") or 0)
        for written_revision, digest in gen.committed_writes:
            self._review.bind_dsh_session(task_id, written_revision, digest, gen.session_id, actor)
        if revision_no < 1:
            raise GenerationError(f"committed task {task_id} has no revision")
        revision = self._review.get_revision(task_id, revision_no, actor)
        pending = view.get("pending_review") or {}
        artifact = {
            "path": revision.get("artifact_path"),
            "sha256": revision.get("artifact_digest"),
            **self._artifact_origin(revision),
        }
        response = self._payload(
            view,
            {
                "revision": int(revision["revision"]),
                "parent_revision": revision.get("parent_revision"),
            },
            artifact,
            pending.get("id") if isinstance(pending, dict) else None,
            gen,
            idempotent=gen.write_replay,
        )
        if gen.write_replay:
            response["replay_dsh_session_id"] = gen.session_id
            response["dsh_session_id"] = revision.get("dsh_session_id")
            response["session_id"] = revision.get("dsh_session_id") or view.get("session_id")
        return response

    def _derive_scenario_output(
        self,
        view: dict[str, Any],
        *,
        content: str,
        assemble: bool,
        revision: int,
        structured: Any = None,
    ) -> tuple[dict[str, Any], dict[str, Any]] | None:
        """按场景用 `scenarios.validators` 派生 `(output, validation)`。

        **只在网关写没有显式 output/validation 时调用**（DSH 路径）；解析不出结构化
        输出（S1/S3 的 content 不是 JSON）就返回 None，让写照旧成功但无 output ——
        由 review 门禁显式拒绝，绝不伪造 `citation_check`。

        `structured`（WP8/e199）：模型显式传入的 `output`（结构化事实）。给了就校验它，
        不再从 content 抠 JSON —— content 是 markdown 正文，本来就抠不出来。
        """
        from scenarios import validators

        key = str(view.get("scenario_key") or "")
        input_data = view.get("input") or {}
        task_id = str(view.get("id") or "")
        request_id = f"derive-{task_id}-r{int(revision)}"
        try:
            if key == "S2":
                from datetime import date

                from scenarios.real_generator import to_chinese_date

                output = validators.validate_s2(
                    input_data,
                    content,
                    assemble=bool(assemble),
                    date_cn=to_chinese_date(date.today()),
                    model_raw=content,
                    request_id=request_id,
                )
            elif key in ("S1", "S3"):
                parsed = structured if isinstance(structured, Mapping) else _extract_json_object(content)
                if parsed is None:
                    return None
                validator = validators.validate_s1 if key == "S1" else validators.validate_s3
                output = validator(
                    input_data, parsed, model_raw=content, request_id=request_id
                )
            else:
                return None
        except Exception:  # noqa: BLE001 - 派生失败不得让业务写失败（fail-soft）
            return None
        validation = output.get("validation")
        return output, validation if isinstance(validation, dict) else {"ok": False, "issues": []}

    def _enrich(self, view: dict[str, Any]) -> dict[str, Any]:
        meta = self._api.task_meta_get(view["id"]) or {}
        control = self._rt.store.get_task(view["id"]) or {}
        sessions = self._session_evidence(view["id"])
        latest = sessions[0] if sessions else None
        view["control"] = {
            "status": control.get("status"),
            "served_by": meta.get("served_by"),
            "scenario": meta.get("scenario"),
        }
        view["scenario_name"] = SCENARIO_NAMES.get(
            view["scenario_key"], view["scenario"]
        )
        # WP13-B1：任务 ↔ DSH 会话绑定（只读证据，不参与状态机）。
        # `session_id` / `trace_id` 是业务侧既有字段（占位会话号 `sess-…`），
        # 这里**不改写**它们，另给 `dsh_session_id` 等 DSH 专属字段。
        view["sessions"] = sessions
        view["session_count"] = len(sessions)
        view["dsh_session_id"] = latest.get("session_id") if latest else None
        view["session_stage"] = latest.get("stage") if latest else None
        view["session_profile"] = latest.get("profile") if latest else None
        view["generation_status"] = self._generation_status(sessions)
        view["generator"] = self._generator.describe()
        # B3：材料 = 任务输入 `references` 的只读视图（不另存一份事实，避免漂移），
        # 审核人据此核对"AI 读的是哪几篇"；`/materials` 的写入见 `add_material()`。
        view["materials"] = materials_view(view.get("input") or {})
        view["material_limits"] = self._material_limits()
        return view

    # -- WP13-B1：DSH 会话证据（只读扫描，按 task id 过滤） --------------
    def _session_evidence(self, task_id: str) -> list[dict[str, Any]]:
        """该任务的 DSH 会话证据（最新在前）；没有证据根目录 → `[]`。"""
        if self._dsh_root is None:
            return []
        # 延迟导入：`api.scenarios` 在模块末尾 import 本文件，顶层互相 import 会成环。
        from api.scenarios import scan_dsh_sessions

        return scan_dsh_sessions(self._dsh_root, task_id=str(task_id))

    @staticmethod
    def _generation_status(sessions: list[dict[str, Any]]) -> str:
        """最近一次生成的证据状态：`committed`（成功）/ `failed`（失败可见）/ `unknown`。"""
        if not sessions:
            return "unknown"
        from api.scenarios import session_ok

        return "committed" if session_ok(sessions[0]) else "failed"

    def task_sessions(self, task_id: str, actor: Any) -> dict[str, Any]:
        """`GET /v1/scenarios/tasks/{task_id}/sessions` 的领域动作（只读）。

        先过一遍既有可见性校验（不可见 → `ReviewNotFound` → 404），再按 task id
        过滤只读扫描结果；无会话返回空列表（**不 500、不伪造**）。
        """
        view = self._review.get_task(task_id, actor, include_content=False)
        sessions = self._session_evidence(view["id"])
        latest = sessions[0] if sessions else None
        return {
            "task_id": view["id"],
            "scenario_key": view["scenario_key"],
            "state": view["state"],
            "trace_id": view.get("trace_id"),
            "session": (
                {
                    "session_id": latest.get("session_id"),
                    "stage": latest.get("stage"),
                    "profile": latest.get("profile"),
                    "elapsed_s": latest.get("elapsed_s"),
                    "tool_calls": latest.get("tool_calls"),
                    "events": latest.get("events"),
                    "started_at": latest.get("started_at"),
                    # B3：这一轮起草人要求改什么 / 用了哪几篇材料（会话证据的一部分）
                    "instruction": latest.get("instruction"),
                    "material_doc_ids": latest.get("material_doc_ids") or [],
                }
                if latest
                else None
            ),
            "generation_status": self._generation_status(sessions),
            "items": sessions,
            "total": len(sessions),
        }

    def _session_fields(
        self, view: dict[str, Any], gen: GenerationResult
    ) -> dict[str, Any]:
        """生成结果 → 会话绑定字段（POST create/revise 响应用）。

        `session_id`：DSH 路径给**真实 DSH 会话号**（产物可回溯到会话）；
        夹具/直连没有 DSH 会话，退回业务侧占位会话号（`sess-<task>`），
        同时 `dsh_session_id=None`，不冒充。`generation_status` 同理。
        """
        dsh_session_id = str(getattr(gen, "session_id", "") or "")
        committed = bool(getattr(gen, "committed", False))
        return {
            "session_id": dsh_session_id or str(view.get("session_id") or ""),
            "dsh_session_id": dsh_session_id or None,
            "session_stage": str(getattr(gen, "session_stage", "") or "") or None,
            "session_profile": str(getattr(gen, "session_profile", "") or "") or None,
            "trace_id": str(view.get("trace_id") or f"tr-{view.get('id')}"),
            "generation_status": "committed" if committed else "generated",
        }

    def _payload(
        self,
        view: dict[str, Any],
        revision: dict[str, Any],
        artifact: dict[str, Any],
        review_id: str | None,
        gen: GenerationResult,
        *,
        idempotent: bool,
    ) -> dict[str, Any]:
        return {
            "task_id": view["id"],
            "scenario": view["scenario"],
            "scenario_key": view["scenario_key"],
            "scenario_name": view.get("scenario_name", view["scenario"]),
            "title": view["title"],
            "state": view["state"],
            "revision": revision["revision"],
            "parent_revision": revision.get("parent_revision"),
            "content": gen.content,
            "output": gen.output,
            "validation": gen.validation,
            "artifact": artifact,
            "review_id": review_id,
            "model": gen.model,
            "engine": gen.model,
            "mock": gen.mock,
            "prompt_version": gen.prompt_version,
            "prompt_fingerprint": gen.prompt_fingerprint,
            "idempotent_replay": idempotent,
            # WP13-B1：任务 ↔ DSH 会话绑定（纯新增字段）
            **self._session_fields(view, gen),
        }


__all__ = [
    "DEFAULT_BUDGET",
    "INSTRUCTION_MAX_CHARS",
    "MATERIAL_EXTENSIONS",
    "MATERIAL_MAX_CHARS",
    "MATERIAL_MAX_FILES",
    "MATERIAL_STATES",
    "MESSAGE_STATES",
    "MaterialRejected",
    "ScenarioService",
    "materials_view",
]
