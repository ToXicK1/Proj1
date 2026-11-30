"""QA & Security records that are not documents: test runs, their results and evidence, and the defect board.

Test cases, suites and defects themselves are work records (app/work/kinds.py: versioned, linked, commented). What
happens to them lives here: a run binds exact case versions to an exact commit, each result records what was actually
observed, and a defect's state moves only through the transitions the service allows, each one recorded.
"""

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base

RUN_KIND = ("manual", "automated")
RUN_STATUS = ("in_progress", "completed", "aborted")
RESULT_STATUS = ("not_run", "passed", "failed", "blocked", "skipped")
DEFECT_STATE = ("new", "triaged", "assigned", "in_progress", "fixed", "ready_for_retest", "retesting", "closed",
                "reopened")


class TestRun(Base):
    """One execution of a set of test cases against one commit of the project's repository."""

    __tablename__ = "qa_runs"
    __test__ = False  # not a pytest class
    __table_args__ = (
        UniqueConstraint("project_id", "number", name="uq_qa_run_number"),
        CheckConstraint(f"kind in {RUN_KIND}", name="kind_valid"),
        CheckConstraint(f"status in {RUN_STATUS}", name="status_valid"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("organizations.id"), nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("projects.id"), nullable=False, index=True)
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False, default="manual")
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="in_progress")
    suite_item_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("work_items.id"), nullable=True)
    commit_sha: Mapped[str] = mapped_column(String(40), nullable=False)  # the build under test
    commit_source: Mapped[str] = mapped_column(String(80), nullable=False)  # "main", "change set #3"
    summary: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)  # counts, computed at completion
    started_by_user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class TestResult(Base):
    """What happened when one exact version of a test case ran. `steps` holds the actual result of each step."""

    __tablename__ = "qa_results"
    __test__ = False
    __table_args__ = (
        UniqueConstraint("run_id", "case_item_id", name="uq_qa_result_case"),
        CheckConstraint(f"status in {RESULT_STATUS}", name="status_valid"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    run_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("qa_runs.id"), nullable=False, index=True)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    case_item_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("work_items.id"), nullable=False, index=True)
    case_version_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("work_item_versions.id"), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="not_run")
    steps: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)  # [{actual, status}]
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    executed_by_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"), nullable=True)
    executed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class TestEvidence(Base):
    """A file recorded with a result: a screenshot, a log. The bytes live in object storage with their hash."""

    __tablename__ = "qa_evidence"
    __test__ = False

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("projects.id"), nullable=False, index=True)
    result_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("qa_results.id"), nullable=False, index=True)
    stored_object_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("stored_objects.id"), nullable=False)
    filename: Mapped[str] = mapped_column(String(200), nullable=False)
    content_type: Mapped[str] = mapped_column(String(120), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    uploaded_by_user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class Defect(Base):
    """A defect's place on the board. Its description is the `defect` work record with the same id."""

    __tablename__ = "qa_defects"
    __table_args__ = (CheckConstraint(f"state in {DEFECT_STATE}", name="state_valid"),)

    item_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("work_items.id"), primary_key=True)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("projects.id"), nullable=False, index=True)
    state: Mapped[str] = mapped_column(String(24), nullable=False, default="new")
    assignee_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"), nullable=True,
                                                               index=True)
    found_in_result_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("qa_results.id"), nullable=True)
    fixed_in_change_set_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("change_sets.id"),
                                                                     nullable=True)
    fixed_in_sha: Mapped[str] = mapped_column(String(40), nullable=False, default="")
    fixed_by_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"), nullable=True)
    retest_result_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("qa_results.id"), nullable=True)
    source: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)  # {"ticket": 4} / {"feedback": id}
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class DefectEvent(Base):
    """One move on the board, by whom, with the note and commit it carried. Append-only."""

    __tablename__ = "qa_defect_events"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    defect_item_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("qa_defects.item_id"), nullable=False,
                                                      index=True)
    from_state: Mapped[str] = mapped_column(String(24), nullable=False, default="")
    to_state: Mapped[str] = mapped_column(String(24), nullable=False)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"), nullable=True)
    note: Mapped[str] = mapped_column(String(2000), nullable=False, default="")
    sha: Mapped[str] = mapped_column(String(40), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
