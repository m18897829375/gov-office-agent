"""观测层：DSH 事件流 → session/turn/step/tool 树。

背景（T25/E156 实测）：DSH 原生 OTel 只产 logs 不产 spans，因此 trace 树必须自研；
join 键固定为 `sessionId + callId`。本模块只做"把已有证据拼成树"，不产生新埋点。
"""

from .trace_tree import TraceTreeError, build_tree, render_markdown, summarize

__all__ = ["TraceTreeError", "build_tree", "render_markdown", "summarize"]
