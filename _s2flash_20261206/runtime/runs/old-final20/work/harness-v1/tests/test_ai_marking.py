"""G7 标识测试：三层标识可机检、正文逐字保留、导出不动原件。

与既有断言的关系：**只新增**，不改任何既有测试。对应门禁条款见
`compliance-v1/startup-package-20261130/05-门禁清单.md` §2 的 G7。
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from scenarios.ai_marking import (
    AI_LABEL,
    DECLARATION_LINE,
    DECLARATION_LINE_UNREVIEWED,
    FOOTER_MARKER,
    apply_mark,
    strip_mark,
    verify_mark,
)
from scenarios.artifacts import ArtifactWriteError, export_marked

BODY = "××县发展改革局关于做好2026年度重点项目申报工作的通知\n\n一、申报范围\n全县重点项目。\n"


def _mark(**overrides: object) -> str:
    kwargs: dict[str, object] = {
        "task_id": "task-9001",
        "revision": 2,
        "artifact": "final.md",
        "scenario": "S2",
        "approver": "reviewer-01",
        "finalized_at": "2026-11-30T21:00:00",
    }
    kwargs.update(overrides)
    return apply_mark(BODY, **kwargs)  # type: ignore[arg-type]


def test_three_layers_present_and_verified() -> None:
    marked = _mark()
    assert marked.lstrip().startswith(DECLARATION_LINE)
    assert AI_LABEL in marked.splitlines()[0]
    assert FOOTER_MARKER in marked
    result = verify_mark(marked)
    assert result["declaration_ok"] is True
    assert result["footer_ok"] is True
    assert result["watermark_ok"] is True
    assert result["digest_match"] is True
    assert result["ok"] is True


def test_strip_mark_restores_body_verbatim() -> None:
    assert strip_mark(_mark()) == BODY


def test_marked_text_keeps_every_body_line() -> None:
    marked = _mark()
    for line in BODY.splitlines():
        if line.strip():
            assert line in marked


def test_plain_text_has_no_marking() -> None:
    result = verify_mark(BODY)
    assert result["ok"] is False
    assert result["watermark_ok"] is False


def test_no_approver_does_not_claim_human_review() -> None:
    marked = apply_mark(BODY, task_id="task-9002", revision=1, artifact="draft.md")
    assert marked.startswith(DECLARATION_LINE_UNREVIEWED)
    assert DECLARATION_LINE_UNREVIEWED in marked
    assert "已经人工复核" not in marked
    assert "本副本未附复核人" in marked
    assert verify_mark(marked)["ok"] is True
    assert strip_mark(marked) == BODY


def test_with_approver_claims_review_and_names_reviewer() -> None:
    marked = _mark()
    assert marked.startswith(DECLARATION_LINE)
    assert "已经人工复核" in marked
    assert "复核人：reviewer-01" in marked


def test_tampered_body_breaks_watermark() -> None:
    marked = _mark()
    tampered = marked.replace("全县重点项目。", "全县所有项目，含涉密项目。")
    result = verify_mark(tampered)
    assert result["watermark_ok"] is True  # 水印还在
    assert result["digest_match"] is False  # 但与正文对不上
    assert result["ok"] is False


def test_repeated_marking_is_deterministic() -> None:
    assert _mark() == _mark()


def test_export_marked_writes_copy_and_leaves_source_untouched(tmp_path: Path) -> None:
    root = tmp_path / "run"
    src = root / "artifacts" / "task-9001" / "r0002" / "final.md"
    src.parent.mkdir(parents=True)
    src.write_text(BODY, encoding="utf-8")
    before = hashlib.sha256(src.read_bytes()).hexdigest()

    receipt = export_marked(
        root,
        task_id="task-9001",
        revision=2,
        artifact="final.md",
        dest_dir=tmp_path / "exports",
        approver="reviewer-01",
        finalized_at="2026-11-30T21:00:00",
    )
    assert receipt["marking"]["ok"] is True
    assert receipt["source_unchanged"] is True
    assert receipt["lines_preserved"] is True
    assert hashlib.sha256(src.read_bytes()).hexdigest() == before
    exported = Path(receipt["export"]["path"])
    assert exported.is_file()
    assert verify_mark(exported.read_text(encoding="utf-8"))["ok"] is True
    assert strip_mark(exported.read_text(encoding="utf-8")) == BODY


def test_export_marked_missing_artifact_fails_closed(tmp_path: Path) -> None:
    with pytest.raises(ArtifactWriteError):
        export_marked(
            tmp_path / "run",
            task_id="task-none",
            revision=1,
            artifact="draft.md",
            dest_dir=tmp_path / "exports",
        )
