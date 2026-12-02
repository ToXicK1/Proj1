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

RUN_KIND = ("manual", "automated", "uat")  # uat: the client's acceptance of scenarios (3d)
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
    # Automated runs (3b): the executor job, and every test it ran as reported (linked to a case or not).
    execution_job_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("execution_jobs.id"), nullable=True)
    report: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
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
    __table_args__ = (CheckConstraint("result_id is not null or run_id is not null", name="belongs"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("projects.id"), nullable=False, index=True)
    result_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("qa_results.id"), nullable=True, index=True)
    run_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("qa_runs.id"), nullable=True, index=True)
    stored_object_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("stored_objects.id"), nullable=False)
    filename: Mapped[str] = mapped_column(String(200), nullable=False)
    content_type: Mapped[str] = mapped_column(String(120), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    uploaded_by_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"), nullable=True)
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


FETCH_STATUS = ("requested", "queued", "succeeded", "failed", "declined")


class DependencyFetch(Base):
    """The one way a project's dependencies reach the offline preview and test runs (3b). Someone on the team asks;
    an administrator approves; only then does an executor job, the only one with internet access, install exactly
    what the lock files pin (binary wheels only, no install scripts) into the project's cache, recording every
    package and its hash. Runs use the cache only while the commit's lock files match the ones fetched."""

    __tablename__ = "qa_dependency_fetches"
    __table_args__ = (
        UniqueConstraint("project_id", "number", name="uq_qa_fetch_number"),
        CheckConstraint(f"status in {FETCH_STATUS}", name="status_valid"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("organizations.id"), nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("projects.id"), nullable=False, index=True)
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="requested")
    commit_sha: Mapped[str] = mapped_column(String(40), nullable=False)
    commit_source: Mapped[str] = mapped_column(String(80), nullable=False)
    reason: Mapped[str] = mapped_column(String(1000), nullable=False, default="")
    requested_by_user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=False)
    decided_by_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decision_note: Mapped[str] = mapped_column(String(1000), nullable=False, default="")
    execution_job_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("execution_jobs.id"), nullable=True)
    locks: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)  # {"python": sha256, "node": sha256}
    packages: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)  # [{ecosystem, name, version, hash}]
    failure: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)



GENERATION_TRIGGER = ("ba_approval", "on_demand", "revision", "impact")
GENERATION_STATUS = ("pending", "analysing", "generating", "completed", "failed")


class TestGeneration(Base):
    """One run of the QA Test Case Generation agent: what it was asked to cover, what it found unclear (and asked the
    BA about), what it drafted, what it dropped and why, and the provenance of every call. The drafts themselves are
    ordinary test case records (AI suggestions) linked to their requirements; QA reviews them."""

    __tablename__ = "qa_generations"
    __test__ = False
    __table_args__ = (
        UniqueConstraint("project_id", "number", name="uq_qa_generation_number"),
        CheckConstraint(f"trigger in {GENERATION_TRIGGER}", name="trigger_valid"),
        CheckConstraint(f"status in {GENERATION_STATUS}", name="status_valid"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("organizations.id"), nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("projects.id"), nullable=False, index=True)
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    trigger: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    requested_by_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"), nullable=True)
    # What to cover: the BA package (BRD version), requirement keys (empty: all), categories, a case to revise.
    params: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    analysis: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)  # per requirement: clarity, questions
    report: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)  # drafted, dropped, duplicates, gaps
    agent_key: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    agent_version_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("agent_config_versions.id"),
                                                               nullable=True)
    agent_run_ids: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    failure: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


SCAN_STATUS = ("running", "completed", "failed")
FINDING_TOOL = ("trivy", "zap", "manual")
FINDING_CATEGORY = ("vulnerability", "secret", "web", "other")
SEVERITY = ("critical", "high", "medium", "low", "info", "unknown")
FINDING_STATUS = ("open", "confirmed", "false_positive", "accepted_risk", "fixed")


class SecurityScan(Base):
    """One security scan of a commit (Phase 3c): Trivy on the repository (dependencies, secrets), offline against the
    organization's vulnerability database, and/or ZAP against the test preview of the app on a private network. An
    active (attacking) ZAP scan carries who authorised it and why."""

    __tablename__ = "qa_security_scans"
    __table_args__ = (
        UniqueConstraint("project_id", "number", name="uq_qa_security_scan_number"),
        CheckConstraint(f"status in {SCAN_STATUS}", name="status_valid"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("organizations.id"), nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("projects.id"), nullable=False, index=True)
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="running")
    commit_sha: Mapped[str] = mapped_column(String(40), nullable=False)
    commit_source: Mapped[str] = mapped_column(String(80), nullable=False)
    kinds: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)  # dependencies, secrets, web
    active: Mapped[bool] = mapped_column(nullable=False, default=False)
    active_reason: Mapped[str] = mapped_column(String(1000), nullable=False, default="")
    authorised_by_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"), nullable=True)
    database: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)  # the vulnerability DB version used
    execution_job_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("execution_jobs.id"), nullable=True)
    summary: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    report: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    failure: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    started_by_user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SecurityFinding(Base):
    """A security finding, tracked across scans by its fingerprint (tool, rule, location): a scan that sees it again
    updates it instead of adding a new one. Secret values are never stored, only the rule, file and line. QA triages."""

    __tablename__ = "qa_findings"
    __table_args__ = (
        UniqueConstraint("project_id", "fingerprint", name="uq_qa_finding_fingerprint"),
        CheckConstraint(f"tool in {FINDING_TOOL}", name="tool_valid"),
        CheckConstraint(f"category in {FINDING_CATEGORY}", name="category_valid"),
        CheckConstraint(f"severity in {SEVERITY}", name="severity_valid"),
        CheckConstraint(f"status in {FINDING_STATUS}", name="status_valid"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("projects.id"), nullable=False, index=True)
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    tool: Mapped[str] = mapped_column(String(16), nullable=False)
    category: Mapped[str] = mapped_column(String(16), nullable=False)
    rule_id: Mapped[str] = mapped_column(String(120), nullable=False)  # CVE-…, a secret rule, a ZAP plugin id
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    location: Mapped[str] = mapped_column(String(500), nullable=False)  # package@version · file:line · URL
    fixed_version: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    references: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="open")
    triage_note: Mapped[str] = mapped_column(String(2000), nullable=False, default="")
    triaged_by_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"), nullable=True)
    defect_item_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("work_items.id"), nullable=True)
    first_scan_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("qa_security_scans.id"), nullable=True)
    last_scan_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("qa_security_scans.id"), nullable=True)
    seen_in_latest: Mapped[bool] = mapped_column(nullable=False, default=True)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


DB_UPDATE_STATUS = ("queued", "succeeded", "failed")


class VulnerabilityDbUpdate(Base):
    """A download of the organization's Trivy vulnerability database: started by an administrator, the only security
    job with internet access. Scans run offline against the latest successful download and record its version."""

    __tablename__ = "qa_vulndb_updates"
    __table_args__ = (CheckConstraint(f"status in {DB_UPDATE_STATUS}", name="status_valid"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("organizations.id"), nullable=False,
                                                       index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("projects.id"), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="queued")
    requested_by_user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=False)
    execution_job_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("execution_jobs.id"), nullable=True)
    metadata_: Mapped[dict] = mapped_column("metadata", JSONB, nullable=False, default=dict)
    failure: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


SIGNOFF_STATUS = ("reviewing", "awaiting_decision", "approved", "rejected")


class QualityReport(Base):
    """A quality report for one commit (Phase 3d): computed only from what was recorded (runs, results, defects,
    findings, performance, UAT) and frozen when made, with its SHA-256, so a sign-off points at exact facts."""

    __tablename__ = "qa_quality_reports"
    __table_args__ = (UniqueConstraint("project_id", "number", name="uq_qa_quality_report_number"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("projects.id"), nullable=False, index=True)
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    commit_sha: Mapped[str] = mapped_column(String(40), nullable=False)
    commit_source: Mapped[str] = mapped_column(String(80), nullable=False)
    data: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    gates: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)  # [{key, label, passed, blocking, detail}]
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    created_by_user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class SignOff(Base):
    """QA's sign-off of a commit, three things kept apart: the test facts (the frozen report and its gates), the AI's
    recommendation (an advisory verdict with reasons, never a decision) and the human QA decision, bound to the commit
    and the report's hash. The server refuses an approval while a blocking gate fails."""

    __tablename__ = "qa_signoffs"
    __table_args__ = (
        UniqueConstraint("project_id", "number", name="uq_qa_signoff_number"),
        CheckConstraint(f"status in {SIGNOFF_STATUS}", name="status_valid"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("organizations.id"), nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("projects.id"), nullable=False, index=True)
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    report_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("qa_quality_reports.id"), nullable=False)
    commit_sha: Mapped[str] = mapped_column(String(40), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="reviewing")
    ai_recommendation: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    decision_note: Mapped[str] = mapped_column(String(2000), nullable=False, default="")
    requested_by_user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=False)
    decided_by_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id"), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


UAT_PREVIEW_STATUS = ("starting", "ready", "stopped", "failed")


class UatPreview(Base):
    """A temporary preview of the app for the client's acceptance testing (Phase 3d): one commit, started by QA,
    reachable only through the platform's UAT gateway by the project's client and team, stopped at its expiry."""

    __tablename__ = "qa_uat_previews"
    __table_args__ = (CheckConstraint(f"status in {UAT_PREVIEW_STATUS}", name="status_valid"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("projects.id"), nullable=False, index=True)
    run_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("qa_runs.id"), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="starting")
    commit_sha: Mapped[str] = mapped_column(String(40), nullable=False)
    target: Mapped[str] = mapped_column(String(200), nullable=False, default="")  # host:port on the UAT network
    execution_job_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("execution_jobs.id"), nullable=True)
    failure: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    started_by_user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    stopped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

