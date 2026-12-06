# -*- coding: utf-8 -*-
"""生成 `_wp12_gui` 的 diff 证据（工作区没有 git，基线靠**反向还原**得到）。

- `backup/baseline/`：改动前的文件（`scripts/web_server.py` 是整体重写，基线为
  逐字重建的旧版；其余是"当前文件反向应用本次替换"得到，机械可核对）；
- `existing-file-diff.patch`：既有文件 old→new 的统一 diff；
- `changes.diff`：本次**新增**文件 vs /dev/null 的统一 diff。

用法：`python _wp12_gui/scripts/make_diff.py`
"""

from __future__ import annotations

import difflib
import json
import re
import shutil
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "_wp12_gui"
BASELINE = OUT / "backup" / "baseline"

MODIFIED = [
    "scripts/web_server.py",
    "scenarios/e2e/run_e2e.py",
    "web/app.js",
    "web/style.css",
    "web/README.md",
    "web/index.html",
    "web/task.html",
    "web/timeline.html",
]

NEW_FILES = [
    "tests/test_web_dsh.py",
    "docs/gui-dsh.md",
    "_wp12_gui/evidence.md",
    "_wp12_gui/existing-file-diff.patch",
    "_wp12_gui/scripts/make_diff.py",
    "_wp12_gui/scripts/gui_dsh_accept.py",
    "_wp12_gui/scripts/run_accept.ps1",
    "_wp12_gui/backup/manifest.json",
]

_OLD_SERVE_UVICORN = '''@contextmanager
def serve_uvicorn(app: Any) -> Iterator[str]:
    """在后台线程用 uvicorn 起真实 socket；端口从 `server.servers[0].sockets[0]` 取。"""
    import uvicorn

    config = uvicorn.Config(
        app, host="127.0.0.1", port=0, log_level="warning", lifespan="off"
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name="e2e-uvicorn", daemon=True)
    thread.start()
    deadline = time.monotonic() + 30
    while not server.started:
        if time.monotonic() > deadline:
            server.should_exit = True
            raise RuntimeError("uvicorn did not start within 30s")
        if not thread.is_alive() and not server.started:
            raise RuntimeError("uvicorn thread exited before startup")
        time.sleep(0.05)
    sockets = server.servers[0].sockets if server.servers else []
    if not sockets:
        raise RuntimeError("uvicorn started but exposes no sockets")
    port = sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=30)
'''


def _reverse_app_js(text: str) -> str:
    """`web/app.js`：去掉 WP12 新增的 DSH 证据块，还原 renderHead / loadTask。"""
    # 1) 新增的 DSH 证据辅助块（从注释头到 renderHead 之前）
    text = re.sub(
        r"\n/\* DSH 会话证据（WP12）.*?\nfunction renderHead\(\)",
        "\nfunction renderHead()",
        text,
        flags=re.S,
    )
    # 2) renderHead 里新增的两行（dshSessions 查询 + 条件 push）
    text = text.replace(
        '  ];\n'
        '  const dshSessions = dshSessionsFor(t.id);\n'
        '  if (dshSessions.length) rows.push(["DSH 证据", dshEvidenceHtml(dshSessions[0], dshSessions.length)]);\n'
        '  $("#task-head")',
        '  ];\n  $("#task-head")',
    )
    # 3) loadTask 改回单请求
    text = text.replace(
        "    const [task] = await Promise.all([\n"
        "      api(`/v1/scenarios/tasks/${encodeURIComponent(state.taskId)}`),\n"
        "      loadDshSessions(),\n"
        "    ]);\n"
        "    state.task = task;",
        "    state.task = await api(`/v1/scenarios/tasks/${encodeURIComponent(state.taskId)}`);",
    )
    return text


def _reverse_css(text: str) -> str:
    return re.sub(
        r"\n/\* -+ WP12 DSH 证据 \*/\n.*?\.dsh-fail \{[^}]*\}\n",
        "",
        text,
        flags=re.S,
    )


def _reverse_html(text: str) -> str:
    return text.replace("?v=wp12b", "")


def _reverse_run_e2e(text: str) -> str:
    new_block_start = text.index("@contextmanager\ndef serve_uvicorn(")
    new_block_end = text.index("        thread.join(timeout=30)\n", new_block_start) + len(
        "        thread.join(timeout=30)\n"
    )
    return text[:new_block_start] + _OLD_SERVE_UVICORN + text[new_block_end:]


def _reverse_readme(text: str) -> str:
    marker = "- **真实 DSH 会话**（WP12）"
    start = text.find(marker)
    if start < 0:
        return text
    end = text.find("\n\n", start)
    end = len(text) if end < 0 else end + 1
    return text[:start] + text[end:]


REVERSERS = {
    "web/app.js": _reverse_app_js,
    "web/style.css": _reverse_css,
    "web/README.md": _reverse_readme,
    "web/index.html": _reverse_html,
    "web/task.html": _reverse_html,
    "web/timeline.html": _reverse_html,
    "scenarios/e2e/run_e2e.py": _reverse_run_e2e,
}


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def build_baselines() -> dict[str, str]:
    out: dict[str, str] = {}
    for rel in MODIFIED:
        path = ROOT / rel
        current = _read(path)
        if rel == "scripts/web_server.py":
            base_path = BASELINE / rel
            if not base_path.is_file():
                raise SystemExit(f"missing手写基线: {base_path}")
            baseline = _read(base_path)
        else:
            baseline = REVERSERS[rel](current)
            base_path = BASELINE / rel
            base_path.parent.mkdir(parents=True, exist_ok=True)
            base_path.write_text(baseline, encoding="utf-8")
        out[rel] = baseline
    return out


def _unified(old: str, new: str, rel: str) -> str:
    return "".join(
        difflib.unified_diff(
            old.splitlines(keepends=True),
            new.splitlines(keepends=True),
            fromfile=f"a/{rel}",
            tofile=f"b/{rel}",
            n=3,
            lineterm="\n",
        )
    )


def main() -> int:
    baselines = build_baselines()
    header = [
        f"# WP12 existing-file diff (generated {datetime.now().isoformat(timespec='seconds')})",
        "# 既有文件 old→new。基线来源：backup/baseline/（scripts/web_server.py 为逐字重建的旧版；",
        "# 其余由当前文件反向应用本次替换得到）。",
        "",
    ]
    chunks = list(header)
    for rel in MODIFIED:
        chunks.append(_unified(baselines[rel], _read(ROOT / rel), rel))
        chunks.append("\n")
    (OUT / "existing-file-diff.patch").write_text("".join(chunks), encoding="utf-8")

    new_chunks = [
        f"# WP12 新增文件 diff（vs /dev/null，generated {datetime.now().isoformat(timespec='seconds')}）",
        "",
    ]
    missing = []
    for rel in NEW_FILES:
        path = ROOT / rel
        if not path.is_file():
            missing.append(rel)
            continue
        new_chunks.extend(
            difflib.unified_diff(
                [],
                _read(path).splitlines(keepends=True),
                fromfile="/dev/null",
                tofile=f"b/{rel}",
                n=3,
                lineterm="\n",
            )
        )
        new_chunks.append("\n")
    (OUT / "changes.diff").write_text("".join(new_chunks), encoding="utf-8")

    summary = {
        "modified": {
            rel: {
                "baseline_lines": len(baselines[rel].splitlines()),
                "current_lines": len(_read(ROOT / rel).splitlines()),
                "changed": baselines[rel] != _read(ROOT / rel),
            }
            for rel in MODIFIED
        },
        "new_files": [rel for rel in NEW_FILES if rel not in missing],
        "missing_new_files": missing,
    }
    (OUT / "backup" / "manifest.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if not missing else 1


if __name__ == "__main__":
    raise SystemExit(main())
