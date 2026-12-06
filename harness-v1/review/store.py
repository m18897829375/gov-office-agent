"""人审持久化（C2）：SQLAlchemy 2.0 + SQLite（WAL）。

三张业务表（与 `04 §3.3` 的 gov 库分开，属"人审记账"）：

- `review_tasks`：任务级状态、当前/最终 revision、SLA、输入与校验快照；
- `revisions`：每个版本的正文、摘要、结构化输出、校验、产物路径；
- `reviews`：审批单（提交/批准/驳回/超时/重提），记 submitter/reviewer/role/
  decided_at/reason_code/reason_text。

并发用条件 UPDATE（CAS）：`UPDATE ... WHERE id=? AND state=?`，rowcount=1 才算赢；
SQLite 的写锁 + `busy_timeout` 保证同一时刻只有一个赢家，后到者由 service 转 409。
"""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from sqlalchemy import (
    Float,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    create_engine,
    event,
    func,
    select,
    update,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker
from sqlalchemy.pool import NullPool


class Base(DeclarativeBase):
    pass


class ReviewTaskRow(Base):
    __tablename__ = "review_tasks"
    __table_args__ = (
        Index("ix_review_tasks_tenant_state", "tenant_id", "state"),
        Index("ix_review_tasks_due", "due_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)
    scenario_key: Mapped[str] = mapped_column(String(8), index=True)
    scenario: Mapped[str] = mapped_column(String(32))
    title: Mapped[str] = mapped_column(String(255), default="")
    state: Mapped[str] = mapped_column(String(32), index=True)
    current_revision: Mapped[int] = mapped_column(Integer, default=0)
    final_revision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    final_artifact_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    final_artifact_digest: Mapped[str | None] = mapped_column(String(80), nullable=True)
    created_by: Mapped[str] = mapped_column(String(64), index=True)
    created_role: Mapped[str] = mapped_column(String(120), default="")
    trace_id: Mapped[str] = mapped_column(String(64), default="")
    session_id: Mapped[str] = mapped_column(String(64), default="")
    input_json: Mapped[str] = mapped_column(Text, default="{}")
    sla_hours: Mapped[float] = mapped_column(Float, default=24.0)
    due_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    submitted_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    validation_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    prompt_version: Mapped[str] = mapped_column(String(64), default="")
    prompt_fingerprint: Mapped[str] = mapped_column(String(80), default="")
    policy_fingerprint: Mapped[str] = mapped_column(String(80), default="")
    created_at: Mapped[str] = mapped_column(String(40))
    updated_at: Mapped[str] = mapped_column(String(40))


class RevisionRow(Base):
    __tablename__ = "revisions"
    __table_args__ = (
        UniqueConstraint("task_id", "revision", name="uq_revision_task_revision"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    task_id: Mapped[str] = mapped_column(String(64), index=True)
    revision: Mapped[int] = mapped_column(Integer)
    parent_revision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    restored_from: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source: Mapped[str] = mapped_column(String(32))
    dsh_session_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    final_artifact_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    final_artifact_digest: Mapped[str | None] = mapped_column(String(80), nullable=True)
    content: Mapped[str] = mapped_column(Text)
    content_digest: Mapped[str] = mapped_column(String(80))
    input_snapshot: Mapped[str | None] = mapped_column(Text, nullable=True)
    output_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    validation_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    artifact_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    artifact_digest: Mapped[str | None] = mapped_column(String(80), nullable=True)
    request_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[str] = mapped_column(String(40))


class ReviewRow(Base):
    __tablename__ = "reviews"
    __table_args__ = (
        Index("ix_reviews_task", "task_id", "revision"),
        Index("ix_reviews_pending", "task_id", "decided_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    task_id: Mapped[str] = mapped_column(String(64), index=True)
    revision: Mapped[int] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(16))
    state_before: Mapped[str] = mapped_column(String(32))
    state_after: Mapped[str] = mapped_column(String(32))
    submitter_id: Mapped[str] = mapped_column(String(64), default="")
    submitter_role: Mapped[str] = mapped_column(String(120), default="")
    reviewer_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    reviewer_role: Mapped[str | None] = mapped_column(String(120), nullable=True)
    reason_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    reason_text: Mapped[str | None] = mapped_column(String(500), nullable=True)
    decided_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    due_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    created_at: Mapped[str] = mapped_column(String(40))


def _set_sqlite_pragma(dbapi_connection: Any, _connection_record: Any) -> None:
    cur = dbapi_connection.cursor()
    try:
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA busy_timeout=5000")
    finally:
        cur.close()


class ReviewStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.engine = create_engine(
            f"sqlite:///{self.path}",
            connect_args={"check_same_thread": False, "timeout": 5.0},
            poolclass=NullPool,
            future=True,
        )
        event.listen(self.engine, "connect", _set_sqlite_pragma)
        Base.metadata.create_all(self.engine)
        # Older installations have the same table without revision-level evidence.
        with self.engine.begin() as connection:
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            columns = connection.exec_driver_sql("PRAGMA table_info(revisions)")
            existing = {column[1] for column in columns}
            if "input_snapshot" not in existing:
                connection.exec_driver_sql("ALTER TABLE revisions ADD COLUMN input_snapshot TEXT")
            if "dsh_session_id" not in existing:
                connection.exec_driver_sql("ALTER TABLE revisions ADD COLUMN dsh_session_id VARCHAR(120)")
            if "final_artifact_path" not in existing:
                connection.exec_driver_sql("ALTER TABLE revisions ADD COLUMN final_artifact_path VARCHAR(500)")
                connection.exec_driver_sql("ALTER TABLE revisions ADD COLUMN final_artifact_digest VARCHAR(80)")
                connection.exec_driver_sql("""
                    UPDATE revisions SET (final_artifact_path, final_artifact_digest) = (
                        SELECT t.final_artifact_path, t.final_artifact_digest FROM review_tasks t
                        WHERE t.id = revisions.task_id AND t.final_revision = revisions.revision
                    ) WHERE EXISTS (SELECT 1 FROM review_tasks t WHERE t.id = revisions.task_id
                        AND t.final_revision = revisions.revision AND t.final_artifact_path IS NOT NULL)
                """)
        self._sessionmaker = sessionmaker(
            bind=self.engine, expire_on_commit=False, future=True
        )

    def close(self) -> None:
        self.engine.dispose()

    @contextmanager
    def session(self) -> Iterator[Any]:
        session = self._sessionmaker()
        try:
            yield session
        finally:
            session.close()

    # -- 任务 -----------------------------------------------------------
    @staticmethod
    def _check_library_sources(session, data, tenant, owner, previous=None):
        """Verify each newly selected version while the task/revision transaction owns the write lock."""
        import json
        from review.state import StateConflict
        old = {ref.get("doc_id") for ref in json.loads(previous or "{}").get("references", [])}
        for ref in json.loads(data or "{}").get("references", []):
            key = ref.get("doc_id", "")
            if not key.startswith("lib-") or key in old:
                continue
            found = session.connection().exec_driver_sql("""
                SELECT 1 FROM library_files f JOIN library_versions v ON f.id=v.file_id
                WHERE 'lib-'||f.id||'-v'||v.version=? AND f.tenant=? AND f.owner=?
                AND f.deleted IS NULL AND v.visible=1""", (key, tenant, owner)).first()
            if found is None:
                raise StateConflict("所选材料已更新或删除，请重新选择")

    def insert_task(self, **fields: Any) -> None:
        with self.session() as s:
            s.add(ReviewTaskRow(**fields))
            s.flush()
            self._check_library_sources(s,fields.get("input_json"),fields["tenant_id"],fields["created_by"])
            s.commit()

    def get_task(self, task_id: str) -> ReviewTaskRow | None:
        with self.session() as s:
            return s.get(ReviewTaskRow, task_id)

    def list_tasks(
        self,
        *,
        tenant_id: str,
        created_by: str | None = None,
        state: str | None = None,
        scenario_key: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> list[ReviewTaskRow]:
        stmt = select(ReviewTaskRow).where(ReviewTaskRow.tenant_id == tenant_id)
        if created_by:
            stmt = stmt.where(ReviewTaskRow.created_by == created_by)
        if state:
            stmt = stmt.where(ReviewTaskRow.state == state)
        if scenario_key:
            stmt = stmt.where(ReviewTaskRow.scenario_key == scenario_key)
        stmt = (
            stmt.order_by(ReviewTaskRow.created_at.desc(), ReviewTaskRow.id.desc())
            .limit(int(limit))
            .offset(int(offset))
        )
        with self.session() as s:
            return list(s.scalars(stmt))

    def count_tasks(
        self,
        *,
        tenant_id: str,
        created_by: str | None = None,
        state: str | None = None,
        scenario_key: str | None = None,
    ) -> int:
        stmt = select(func.count()).select_from(ReviewTaskRow).where(
            ReviewTaskRow.tenant_id == tenant_id
        )
        if created_by:
            stmt = stmt.where(ReviewTaskRow.created_by == created_by)
        if state:
            stmt = stmt.where(ReviewTaskRow.state == state)
        if scenario_key:
            stmt = stmt.where(ReviewTaskRow.scenario_key == scenario_key)
        with self.session() as s:
            return int(s.scalar(stmt) or 0)

    def update_task(self, task_id: str, **fields: Any) -> None:
        with self.session() as s:
            s.execute(update(ReviewTaskRow).where(ReviewTaskRow.id == task_id).values(**fields))
            s.commit()

    def update_draft_input(self, task_id, revision, original, updated, now):
        with self.session() as session:
            result = session.execute(update(ReviewTaskRow).where(
                ReviewTaskRow.id==task_id,ReviewTaskRow.state=="draft",
                ReviewTaskRow.current_revision==revision,ReviewTaskRow.input_json==original,
            ).values(input_json=updated,updated_at=now))
            session.commit()
            return result.rowcount == 1

    def cas_task(
        self, task_id: str, *, expected_state: str, new_state: str, **fields: Any
    ) -> bool:
        with self.session() as s:
            result = s.execute(
                update(ReviewTaskRow)
                .where(
                    ReviewTaskRow.id == task_id,
                    ReviewTaskRow.state == expected_state,
                )
                .values(state=new_state, **fields)
            )
            s.commit()
            return result.rowcount == 1

    # -- 版本 -----------------------------------------------------------
    def bind_dsh_session(self, task_id: str, revision: int, digest: str, session_id: str) -> bool:
        with self.session() as s:
            result = s.execute(update(RevisionRow).where(
                RevisionRow.task_id == task_id, RevisionRow.revision == revision,
                RevisionRow.artifact_digest == digest,
                RevisionRow.source.in_(("generated", "revised")),
                (RevisionRow.dsh_session_id.is_(None)) | (RevisionRow.dsh_session_id == session_id),
            ).values(dsh_session_id=session_id))
            s.commit()
            return result.rowcount == 1

    def insert_revision(self, **fields: Any) -> None:
        with self.session() as s:
            s.add(RevisionRow(**fields))
            s.commit()

    def insert_revision_and_update_task(
        self,
        *,
        revision_fields: dict[str, Any],
        task_id: str,
        task_fields: dict[str, Any],
        expected_state: str, expected_input: str,
    ) -> None:
        """同一事务里插入 revision 并推进 task（避免"有版本、无 head"的中间态）。"""
        with self.session() as s:
            s.add(RevisionRow(**revision_fields))
            result = s.execute(
                update(ReviewTaskRow)
                .where(ReviewTaskRow.id == task_id, ReviewTaskRow.state == expected_state,
                       ReviewTaskRow.current_revision == revision_fields["revision"]-1, ReviewTaskRow.input_json == expected_input)
                .values(**task_fields)
            )
            if "input_json" in task_fields and revision_fields["source"] != "restored":
                owner = s.get(ReviewTaskRow,task_id)
                self._check_library_sources(s,task_fields["input_json"],owner.tenant_id,owner.created_by,expected_input)
            if result.rowcount != 1:
                from review.state import StateConflict
                raise StateConflict("保存期间任务状态、材料或版本发生变化")
            s.commit()

    def get_revision(self, task_id: str, revision: int) -> RevisionRow | None:
        with self.session() as s:
            return s.scalar(
                select(RevisionRow).where(
                    RevisionRow.task_id == task_id,
                    RevisionRow.revision == int(revision),
                )
            )

    def list_revisions(self, task_id: str) -> list[RevisionRow]:
        stmt = (
            select(RevisionRow)
            .where(RevisionRow.task_id == task_id)
            .order_by(RevisionRow.revision.asc())
        )
        with self.session() as s:
            return list(s.scalars(stmt))

    def head_revision(self, task_id: str) -> RevisionRow | None:
        stmt = (
            select(RevisionRow)
            .where(RevisionRow.task_id == task_id)
            .order_by(RevisionRow.revision.desc())
            .limit(1)
        )
        with self.session() as s:
            return s.scalar(stmt)

    # -- 审批单 ---------------------------------------------------------
    def insert_review(self, **fields: Any) -> None:
        with self.session() as s:
            s.add(ReviewRow(**fields))
            s.commit()

    def get_review(self, review_id: str) -> ReviewRow | None:
        with self.session() as s:
            return s.get(ReviewRow, review_id)

    def list_reviews(self, task_id: str) -> list[ReviewRow]:
        stmt = (
            select(ReviewRow)
            .where(ReviewRow.task_id == task_id)
            .order_by(ReviewRow.created_at.asc(), ReviewRow.id.asc())
        )
        with self.session() as s:
            return list(s.scalars(stmt))

    def pending_review(self, task_id: str) -> ReviewRow | None:
        stmt = (
            select(ReviewRow)
            .where(
                ReviewRow.task_id == task_id,
                ReviewRow.decided_at.is_(None),
                ReviewRow.state_after == "pending_review",
            )
            .order_by(ReviewRow.created_at.desc(), ReviewRow.id.desc())
            .limit(1)
        )
        with self.session() as s:
            return s.scalar(stmt)

    def list_pending_queue(
        self,
        *,
        tenant_id: str,
        scenario_key: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> list[tuple[ReviewRow, ReviewTaskRow]]:
        stmt = (
            select(ReviewRow, ReviewTaskRow)
            .join(ReviewTaskRow, ReviewRow.task_id == ReviewTaskRow.id)
            .where(
                ReviewRow.decided_at.is_(None),
                ReviewTaskRow.state == "pending_review",
                ReviewTaskRow.tenant_id == tenant_id,
            )
        )
        if scenario_key:
            stmt = stmt.where(ReviewTaskRow.scenario_key == scenario_key)
        stmt = (
            stmt.order_by(ReviewTaskRow.due_at.asc(), ReviewTaskRow.created_at.asc())
            .limit(int(limit))
            .offset(int(offset))
        )
        with self.session() as s:
            rows = s.execute(stmt).all()
        return [(row[0], row[1]) for row in rows]

    def count_pending_queue(
        self, *, tenant_id: str, scenario_key: str | None = None
    ) -> int:
        stmt = (
            select(func.count())
            .select_from(ReviewRow)
            .join(ReviewTaskRow, ReviewRow.task_id == ReviewTaskRow.id)
            .where(
                ReviewRow.decided_at.is_(None),
                ReviewTaskRow.state == "pending_review",
                ReviewTaskRow.tenant_id == tenant_id,
            )
        )
        if scenario_key:
            stmt = stmt.where(ReviewTaskRow.scenario_key == scenario_key)
        with self.session() as s:
            return int(s.scalar(stmt) or 0)

    def sweep_candidates(self, now_iso: str) -> list[ReviewTaskRow]:
        stmt = select(ReviewTaskRow).where(
            ReviewTaskRow.state == "pending_review",
            ReviewTaskRow.due_at.is_not(None),
            ReviewTaskRow.due_at <= now_iso,
        )
        with self.session() as s:
            return list(s.scalars(stmt))

    # -- 原子迁移（CAS） ------------------------------------------------
    def cas_submit(
        self,
        *,
        task_id: str,
        review_fields: dict[str, Any],
        due_at: str,
        submitted_at: str,
        updated_at: str,
        expected_input: str,
    ) -> bool:
        with self.session() as s:
            result = s.execute(
                update(ReviewTaskRow)
                .where(
                    ReviewTaskRow.id == task_id,
                    ReviewTaskRow.state == "draft",
                    ReviewTaskRow.input_json == expected_input,
                    ReviewTaskRow.current_revision == review_fields["revision"],
                )
                .values(
                    state="pending_review",
                    due_at=due_at,
                    submitted_at=submitted_at,
                    updated_at=updated_at,
                )
            )
            if result.rowcount != 1:
                s.rollback()
                return False
            s.add(ReviewRow(**review_fields))
            s.commit()
            return True

    def cas_resubmit(
        self,
        *,
        task_id: str,
        review_fields: dict[str, Any],
        due_at: str,
        submitted_at: str,
        updated_at: str,
    ) -> bool:
        with self.session() as s:
            result = s.execute(
                update(ReviewTaskRow)
                .where(
                    ReviewTaskRow.id == task_id,
                    ReviewTaskRow.state == "expired",
                )
                .values(
                    state="pending_review",
                    due_at=due_at,
                    submitted_at=submitted_at,
                    updated_at=updated_at,
                )
            )
            if result.rowcount != 1:
                s.rollback()
                return False
            s.add(ReviewRow(**review_fields))
            s.commit()
            return True

    def cas_decide(
        self,
        *,
        review_id: str,
        task_id: str,
        new_state: str,
        review_fields: dict[str, Any],
        task_fields: dict[str, Any],
    ) -> bool:
        with self.session() as s:
            result = s.execute(
                update(ReviewTaskRow)
                .where(
                    ReviewTaskRow.id == task_id,
                    ReviewTaskRow.state == "pending_review",
                )
                .values(state=new_state, **task_fields)
            )
            if result.rowcount != 1:
                s.rollback()
                return False
            result2 = s.execute(
                update(ReviewRow)
                .where(
                    ReviewRow.id == review_id,
                    ReviewRow.decided_at.is_(None),
                )
                .values(**review_fields)
            )
            if result2.rowcount != 1:
                s.rollback()
                return False
            s.commit()
            return True

    def cas_timeout(
        self,
        *,
        review_id: str,
        task_id: str,
        now_iso: str,
    ) -> bool:
        with self.session() as s:
            result = s.execute(
                update(ReviewTaskRow)
                .where(
                    ReviewTaskRow.id == task_id,
                    ReviewTaskRow.state == "pending_review",
                )
                .values(state="expired", updated_at=now_iso)
            )
            if result.rowcount != 1:
                s.rollback()
                return False
            result2 = s.execute(
                update(ReviewRow)
                .where(
                    ReviewRow.id == review_id,
                    ReviewRow.decided_at.is_(None),
                )
                .values(
                    action="timeout",
                    state_after="expired",
                    decided_at=now_iso,
                )
            )
            if result2.rowcount != 1:
                s.rollback()
                return False
            s.commit()
            return True

    def cas_finalize(
        self,
        *,
        task_id: str,
        final_revision: int,
        final_artifact_path: str | None,
        final_artifact_digest: str | None,
        updated_at: str,
    ) -> bool:
        with self.session() as s:
            result = s.execute(
                update(ReviewTaskRow)
                .where(
                    ReviewTaskRow.id == task_id,
                    ReviewTaskRow.state == "approved",
                    ReviewTaskRow.current_revision == final_revision,
                )
                .values(
                    state="final",
                    final_revision=int(final_revision),
                    final_artifact_path=final_artifact_path,
                    final_artifact_digest=final_artifact_digest,
                    updated_at=updated_at,
                )
            )
            if result.rowcount != 1:
                s.rollback()
                return False
            s.execute(update(RevisionRow).where(
                RevisionRow.task_id == task_id, RevisionRow.revision == final_revision
            ).values(final_artifact_path=final_artifact_path, final_artifact_digest=final_artifact_digest))
            s.commit()
            return True


__all__ = [
    "Base",
    "ReviewRow",
    "ReviewStore",
    "ReviewTaskRow",
    "RevisionRow",
]
