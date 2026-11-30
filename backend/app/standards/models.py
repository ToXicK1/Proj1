"""Project standards: the documents an administrator gives when creating a project, which the AI-DLC follows throughout.

One row per uploaded document version, for one area: "general" (every step) or one of the seven roles. The file is kept
in object storage; its text is read in the worker; the AI drafts short rules from it; the administrator reviews and
approves them, which turns them into versioned project rules (app/rules) that every matching AI step receives. A new
version of an area's document supersedes the previous one when it is approved; work already running keeps the rule
versions it started with.
"""

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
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

AREAS = ("general", "project_manager", "business_analyst", "solution_architect", "ui_ux_designer",
         "software_developer", "qa_security", "devops_release")
STATUS = ("reading", "drafting", "review", "approved", "superseded", "failed")


class ProjectStandard(Base):
    __tablename__ = "project_standards"
    __table_args__ = (
        UniqueConstraint("project_id", "area", "version", name="uq_project_standards_area_version"),
        CheckConstraint(f"area in {AREAS}", name="area_valid"),
        CheckConstraint(f"status in {STATUS}", name="status_valid"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("organizations.id"), nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("projects.id"), nullable=False, index=True)
    area: Mapped[str] = mapped_column(String(32), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="reading")
    file_object_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("stored_objects.id"), nullable=False)
    filename: Mapped[str] = mapped_column(String(200), nullable=False)
    content_type: Mapped[str] = mapped_column(String(100), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False, default="")  # the document's text (not source code)
    text_truncated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    pages: Mapped[int | None] = mapped_column(Integer, nullable=True)
    drafted_rules: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)  # [{title, rule, kind}] by the AI
    rules: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)  # as reviewed and approved
    failure: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    uploaded_by_user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=False)
    approved_by_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
