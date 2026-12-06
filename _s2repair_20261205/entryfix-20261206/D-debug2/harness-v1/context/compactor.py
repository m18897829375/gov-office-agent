"""压缩器抽象（M5-a）。

设计取材（只读参考，不引入依赖）：
- OpenHands：``Condenser`` 抽象、硬/软触发、头+尾逐字保留 + 中间摘要/墓碑、
  ``minimum_progress``（一次至少压掉 10%，防抖动）；
- SWE-agent：**纯函数历史处理器** + ``ObservationMasking``（窗口外 observation 替换为
  ``<MASKED>``，零 LLM 成本）；
- Aider：按**窗口比例**设阈值（默认 soft 0.7 / hard 0.9），不用固定条数。

本层只做"可离线验证的确定性压缩"，不做 LLM 摘要（摘要属 DSH 原生 compaction 的职责，
见 00 §3；本层不重复实现）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Protocol, Sequence

from .assembler import HeuristicEstimator, TokenEstimator, estimate_messages

Message = dict[str, Any]

DEFAULT_MARKER = "<MASKED>"


# --------------------------------------------------------------------------- trigger


@dataclass(frozen=True)
class Trigger:
    """按预算比例触发压缩。``ok`` / ``soft`` / ``hard``。"""

    soft: float = 0.7
    hard: float = 0.9

    def level(self, tokens: int, budget: int) -> str:
        if budget <= 0:
            return "ok"
        if tokens >= int(budget * self.hard):
            return "hard"
        if tokens >= int(budget * self.soft):
            return "soft"
        return "ok"


# --------------------------------------------------------------------------- report


@dataclass
class CompactionReport:
    """一次压缩的账目。"""

    compactor: str
    level: str
    before: int
    after: int
    progress: float
    no_progress: bool = False
    reverted: bool = False
    notes: dict[str, Any] = field(default_factory=dict)

    @property
    def ratio(self) -> float:
        """压缩后 / 压缩前。"""
        return round(self.after / self.before, 4) if self.before else 1.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "compactor": self.compactor,
            "level": self.level,
            "before_tokens": self.before,
            "after_tokens": self.after,
            "ratio": self.ratio,
            "progress": round(self.progress, 4),
            "no_progress": self.no_progress,
            "reverted": self.reverted,
            "notes": self.notes,
        }


@dataclass
class CompactionResult:
    messages: list[Message]
    report: CompactionReport


class Compactor(Protocol):
    name: str

    def compact(
        self,
        messages: Sequence[Message],
        budget_tokens: int,
        estimator: TokenEstimator | None = None,
    ) -> CompactionResult:  # pragma: no cover - 协议
        ...


def _count(messages: Sequence[Message], est: TokenEstimator) -> int:
    return estimate_messages(messages, est)


def _drop_orphan_tools(messages: list[Message]) -> tuple[list[Message], int]:
    """去掉"父调用已不在列表中"的 tool 消息，返回 (结果, 丢弃数)。"""

    live: set[str] = set()
    kept: list[Message] = []
    dropped = 0
    for msg in messages:
        for call in msg.get("tool_calls") or []:
            cid = call.get("id") if isinstance(call, Mapping) else None
            if cid:
                live.add(str(cid))
        if msg.get("role") == "tool" and msg.get("tool_call_id"):
            if str(msg["tool_call_id"]) not in live:
                dropped += 1
                continue
        kept.append(msg)
    return kept, dropped


# --------------------------------------------------------------------------- compactors


class Noop:
    """不压缩；用于对照与"不需要压缩"的场景。"""

    name = "noop"

    def compact(
        self,
        messages: Sequence[Message],
        budget_tokens: int,
        estimator: TokenEstimator | None = None,
    ) -> CompactionResult:
        est = estimator or HeuristicEstimator()
        before = _count(messages, est)
        return CompactionResult(
            messages=list(messages),
            report=CompactionReport(
                compactor=self.name,
                level="ok",
                before=before,
                after=before,
                progress=0.0,
            ),
        )


class ObservationMasking:
    """零 LLM 的观察遮蔽：只保留最近 ``window`` 条工具/检索结果，其余正文替换为标记。"""

    name = "observation_masking"

    def __init__(self, window: int = 5, marker: str = DEFAULT_MARKER) -> None:
        if window < 0:
            raise ValueError("window must be >= 0")
        self.window = window
        self.marker = marker

    def compact(
        self,
        messages: Sequence[Message],
        budget_tokens: int,
        estimator: TokenEstimator | None = None,
    ) -> CompactionResult:
        est = estimator or HeuristicEstimator()
        before = _count(messages, est)
        idx = [i for i, m in enumerate(messages) if m.get("role") == "tool"]
        masked = 0
        out: list[Message] = []
        keep_from = set(idx[-self.window :]) if self.window else set()
        for i, msg in enumerate(messages):
            if msg.get("role") == "tool" and i not in keep_from and msg.get("content") != self.marker:
                new = dict(msg)
                new["content"] = self.marker
                out.append(new)
                masked += 1
            else:
                out.append(dict(msg))
        after = _count(out, est)
        progress = (before - after) / before if before else 0.0
        return CompactionResult(
            messages=out,
            report=CompactionReport(
                compactor=self.name,
                level="ok",
                before=before,
                after=after,
                progress=progress,
                notes={"window": self.window, "masked": masked},
            ),
        )


class HeadTailKeep:
    """保留头 ``keep_first`` 条与尾 ``keep_last`` 条，中间替换为一条墓碑消息。

    - ``system`` 消息始终在最前且不参与计数；
    - 被丢掉区段里的 tool 结果会把对应调用一起带走，避免破坏 tool_call 配对。
    """

    name = "head_tail_keep"

    def __init__(
        self, keep_first: int = 2, keep_last: int = 4, tombstone: str = "[... {n} 条历史已省略 ...]"
    ) -> None:
        if keep_first < 0 or keep_last < 0:
            raise ValueError("keep_first/keep_last must be >= 0")
        self.keep_first = keep_first
        self.keep_last = keep_last
        self.tombstone = tombstone

    def compact(
        self,
        messages: Sequence[Message],
        budget_tokens: int,
        estimator: TokenEstimator | None = None,
    ) -> CompactionResult:
        est = estimator or HeuristicEstimator()
        before = _count(messages, est)
        head_sys: list[Message] = []
        rest: list[Message] = []
        for msg in messages:
            (head_sys if msg.get("role") == "system" and not rest else rest).append(dict(msg))

        if len(rest) <= self.keep_first + self.keep_last:
            return CompactionResult(
                messages=list(messages),
                report=CompactionReport(
                    compactor=self.name,
                    level="ok",
                    before=before,
                    after=before,
                    progress=0.0,
                    notes={"omitted": 0, "skipped": "under_keep_window"},
                ),
            )

        head = rest[: self.keep_first]
        tail = rest[len(rest) - self.keep_last :]
        omitted = len(rest) - len(head) - len(tail)
        merged = head_sys + head + ([{"role": "user", "content": self.tombstone.format(n=omitted)}] if omitted else []) + tail
        cleaned, dropped = _drop_orphan_tools(merged)
        after = _count(cleaned, est)
        progress = (before - after) / before if before else 0.0
        return CompactionResult(
            messages=cleaned,
            report=CompactionReport(
                compactor=self.name,
                level="ok",
                before=before,
                after=after,
                progress=progress,
                notes={
                    "keep_first": self.keep_first,
                    "keep_last": self.keep_last,
                    "omitted": omitted,
                    "orphan_tools_dropped": dropped,
                },
            ),
        )


class Pipeline:
    """顺序压缩管线：先按触发级别判断，再逐个应用，最后做 ``minimum_progress`` 校验。

    - 硬触发且仍高于 soft 线时，若给了 ``hard_fallback`` 就再压一次；
    - 一次压缩收益 < ``minimum_progress`` 判 ``no_progress``（默认回滚，防抖动）；
    - **单调性**：任何一步后 token 不得增加，否则抛 ``AssertionError``。
    """

    name = "pipeline"

    def __init__(
        self,
        compactors: Sequence[Compactor],
        trigger: Trigger | None = None,
        minimum_progress: float = 0.1,
        revert_on_no_progress: bool = True,
        hard_fallback: Compactor | None = None,
    ) -> None:
        self.compactors = list(compactors)
        self.trigger = trigger or Trigger()
        self.minimum_progress = minimum_progress
        self.revert_on_no_progress = revert_on_no_progress
        self.hard_fallback = hard_fallback

    def compact(
        self,
        messages: Sequence[Message],
        budget_tokens: int,
        estimator: TokenEstimator | None = None,
    ) -> CompactionResult:
        est = estimator or HeuristicEstimator()
        before = _count(messages, est)
        level = self.trigger.level(before, budget_tokens)
        if level == "ok":
            return CompactionResult(
                messages=list(messages),
                report=CompactionReport(
                    compactor=self.name,
                    level="ok",
                    before=before,
                    after=before,
                    progress=0.0,
                    notes={"steps": [], "trigger": "ok"},
                ),
            )

        current = [dict(m) for m in messages]
        steps: list[dict[str, Any]] = []
        for compactor in self.compactors:
            result = compactor.compact(current, budget_tokens, est)
            if result.report.after > result.report.before:
                raise AssertionError(
                    f"compactor {compactor.name} increased tokens "
                    f"({result.report.before} -> {result.report.after})"
                )
            steps.append(result.report.to_dict())
            current = result.messages

        if level == "hard" and self.hard_fallback is not None:
            tokens_now = _count(current, est)
            if tokens_now > int(budget_tokens * self.trigger.soft):
                fb = self.hard_fallback.compact(current, budget_tokens, est)
                if fb.report.after > fb.report.before:
                    raise AssertionError("hard_fallback increased tokens")
                steps.append({"hard_fallback": fb.report.to_dict()})
                current = fb.messages

        after = _count(current, est)
        progress = (before - after) / before if before else 0.0
        no_progress = progress < self.minimum_progress
        reverted = False
        if no_progress and self.revert_on_no_progress:
            current = [dict(m) for m in messages]
            after = before
            reverted = True

        return CompactionResult(
            messages=current,
            report=CompactionReport(
                compactor=self.name,
                level=level,
                before=before,
                after=after,
                progress=progress,
                no_progress=no_progress,
                reverted=reverted,
                notes={
                    "trigger": level,
                    "minimum_progress": self.minimum_progress,
                    "steps": steps,
                },
            ),
        )


def compress(
    messages: Sequence[Message],
    budget_tokens: int,
    compactors: Sequence[Compactor] | None = None,
    *,
    trigger: Trigger | None = None,
    estimator: TokenEstimator | None = None,
) -> CompactionResult:
    """便捷入口：默认管线 = 观察遮蔽 → 头尾保留（硬回退用更强的头尾保留）。"""

    pipeline = Pipeline(
        compactors or [ObservationMasking(window=5), HeadTailKeep(keep_first=2, keep_last=4)],
        trigger=trigger,
        hard_fallback=HeadTailKeep(keep_first=1, keep_last=2),
    )
    return pipeline.compact(messages, budget_tokens, estimator)
