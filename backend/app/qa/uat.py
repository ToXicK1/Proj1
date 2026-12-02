"""User acceptance testing with the client (Phase 3d, your decision).

QA chooses reviewed or approved cases (usually UAT cases) and starts a UAT on a commit: a run of kind "uat", each
scenario bound to its case version, and a temporary preview of the app the client opens through the UAT gateway
(signed in, the project's client and team only, time-limited, stopped at its expiry). The client accepts or does not
accept each scenario, with a comment, and may report a problem, which lands on the defect board as New. The client's
answers are input, not an approval (the owner gives input, RD-2), and only the client gives them: QA never records an
answer for the client. QA completes the UAT; its outcome feeds the sign-off gates.
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.auth.models import User
from app.core.config import Settings
from app.core.db import uuid7
from app.core.errors import AppError, not_found
from app.execution import service as execution
from app.projects.models import Project, ProjectMember
from app.qa import service as qa
from app.qa.models import TestResult, TestRun, UatPreview
from app.work.models import WorkItem, WorkItemVersion

MAX_HOURS = 4
START_WAIT = 240


def _owners(db: Session, project: Project) -> set[uuid.UUID]:
    return set(db.execute(select(ProjectMember.user_id).where(ProjectMember.project_id == project.id,
                                                              ProjectMember.project_role == "project_owner")).scalars())


def _preview_out(settings: Settings, row: UatPreview | None) -> dict[str, Any] | None:
    if row is None:
        return None
    live = row.status == "ready" and row.expires_at > datetime.now(UTC)
    return {"id": str(row.id), "status": row.status if row.status != "ready" or live else "expired",
            "expires_at": row.expires_at.isoformat(), "failure": row.failure,
            "open_url": f"{settings.uat_gateway_url.rstrip('/')}/__aidlc_uat/open/{row.id}" if live else None}


def _latest_preview(db: Session, run: TestRun) -> UatPreview | None:
    return db.execute(select(UatPreview).where(UatPreview.run_id == run.id)
                      .order_by(UatPreview.created_at.desc())).scalars().first()


def start(db: Session, settings: Settings, user: User, project_id: uuid.UUID, *, title: str,
          case_ids: list[uuid.UUID], suite_id: uuid.UUID | None, change_set_id: uuid.UUID | None,
          hours: int) -> tuple[dict[str, Any], uuid.UUID]:
    project, _ = qa._readable(db, user, project_id)
    qa._require_qa(db, user, project)
    if not 1 <= hours <= MAX_HOURS:
        raise AppError(422, "invalid_window", f"A UAT preview stays open 1 to {MAX_HOURS} hours")
    if not _owners(db, project):
        raise AppError(409, "no_client", "This project has no client to do the acceptance testing")
    suite = qa.work._item(db, project.id, suite_id) if suite_id else None
    items = qa._cases(db, project, suite, case_ids)
    sha, source = qa._build(db, project, change_set_id)
    db.execute(select(Project.id).where(Project.id == project.id).with_for_update())
    number = (db.execute(select(func.max(TestRun.number)).where(TestRun.project_id == project.id)).scalar_one()
              or 0) + 1
    run = TestRun(id=uuid7(), organization_id=project.organization_id, project_id=project.id, number=number,
                  kind="uat", title=(title.strip() or f"UAT {number}")[:200], status="in_progress",
                  suite_item_id=suite.id if suite else None, commit_sha=sha, commit_source=source,
                  started_by_user_id=user.id)
    db.add(run)
    db.flush()
    for n, item in enumerate(items):
        db.add(TestResult(id=uuid7(), run_id=run.id, position=n, case_item_id=item.id,
                          case_version_id=item.current_version_id, steps=[]))
    preview = UatPreview(id=uuid7(), project_id=project.id, run_id=run.id, status="starting", commit_sha=sha,
                         started_by_user_id=user.id, expires_at=datetime.now(UTC) + timedelta(hours=hours))
    db.add(preview)
    db.flush()
    job = execution.submit(db, organization_id=project.organization_id, project_id=project.id, kind="uat.start",
                           payload={"commit": sha, "preview_id": str(preview.id)}, user_id=user.id)
    preview.execution_job_id = job.id
    qa._audit(db, project, "qa.uat_started", user, {"run": number, "commit": sha, "scenarios": len(items),
                                                    "hours": hours})
    db.commit()
    return run_view(db, settings, run), preview.id


def collect_start(factory: sessionmaker[Session], preview_id: uuid.UUID, finish: Any = None) -> None:
    with factory() as db:
        row = db.get(UatPreview, preview_id)
        if row is None or row.status != "starting":
            return
        job_id = row.execution_job_id
    job = execution.wait(factory, job_id, START_WAIT)
    with factory() as db:
        row = db.get(UatPreview, preview_id)
        project = db.get(Project, row.project_id)
        result = (job.result if job else None) or {}
        if job is not None and job.status == "succeeded" and result.get("target"):
            row.status, row.target = "ready", str(result["target"])[:200]
            run = db.get(TestRun, row.run_id)
            qa._notify(db, project, _owners(db, project), f"uat:{run.id}",
                       f"{project.name}: acceptance testing is open until "
                       f"{row.expires_at.strftime('%H:%M')} UTC ({run.title})")
        else:
            row.status = "failed"
            row.failure = str(result.get("error") or (job.failure if job else "the preview did not start"))[:500]
        qa._audit(db, project, f"qa.uat_preview_{row.status}", None, {"preview": str(row.id), "failure": row.failure})
        if finish:
            finish(db)
        db.commit()


def stop_preview(db: Session, project: Project, run: TestRun, user: User) -> bool:
    """Stops the UAT's preview if it runs (also when QA completes the UAT). The caller commits."""
    row = _latest_preview(db, run)
    if row is None or row.status not in ("starting", "ready"):
        return False
    execution.submit(db, organization_id=project.organization_id, project_id=project.id, kind="uat.stop",
                     payload={"preview_id": str(row.id)}, user_id=user.id)
    row.status, row.stopped_at = "stopped", datetime.now(UTC)
    qa._audit(db, project, "qa.uat_preview_stopped", user, {"preview": str(row.id), "run": run.number})
    return True


def stop(db: Session, user: User, project_id: uuid.UUID, run_id: uuid.UUID) -> dict[str, Any]:
    project, _ = qa._readable(db, user, project_id)
    qa._require_qa(db, user, project)
    run = qa._run(db, project, run_id)
    if not stop_preview(db, project, run, user):
        raise AppError(409, "not_running", "No UAT preview is running for this UAT")
    db.commit()
    return {"status": "stopped"}


# The client's side ---------------------------------------------------------------------------------------------------

def _client(db: Session, user: User, project_id: uuid.UUID) -> Project:
    project = db.get(Project, project_id)
    if project is None or user.id not in _owners(db, project):
        raise not_found()
    return project


def run_view(db: Session, settings: Settings, run: TestRun) -> dict[str, Any]:
    rows = db.execute(select(TestResult).where(TestResult.run_id == run.id).order_by(TestResult.position)).scalars()
    scenarios = []
    for r in rows:
        item, version = db.get(WorkItem, r.case_item_id), db.get(WorkItemVersion, r.case_version_id)
        body = version.body
        scenarios.append({"id": str(r.id), "key": item.key, "title": version.title,
                          "why": body.get("description") or body.get("objective"),
                          "before": body.get("preconditions"), "steps": body.get("steps") or [],
                          "expected": body.get("expected_result"),
                          "answer": None if r.status == "not_run" else ("accepted" if r.status == "passed"
                                                                         else "not_accepted"),
                          "comment": r.notes})
    return {"id": str(run.id), "number": run.number, "title": run.title, "status": run.status,
            "commit_sha": run.commit_sha, "preview": _preview_out(settings, _latest_preview(db, run)),
            "scenarios": scenarios,
            "answered": sum(1 for s in scenarios if s["answer"]), "total": len(scenarios)}


def client_view(db: Session, settings: Settings, user: User, project_id: uuid.UUID) -> dict[str, Any]:
    project = _client(db, user, project_id)
    runs = db.execute(select(TestRun).where(TestRun.project_id == project.id, TestRun.kind == "uat")
                      .order_by(TestRun.number.desc()).limit(10)).scalars().all()
    return {"items": [run_view(db, settings, r) for r in runs]}


def answer(db: Session, settings: Settings, user: User, project_id: uuid.UUID, run_id: uuid.UUID,
           result_id: uuid.UUID, *, accepted: bool, comment: str, report_problem: bool) -> dict[str, Any]:
    project = _client(db, user, project_id)
    run = db.get(TestRun, run_id)
    if run is None or run.project_id != project.id or run.kind != "uat":
        raise not_found()
    if run.status != "in_progress":
        raise AppError(409, "uat_closed", "This acceptance testing has been closed")
    result = db.get(TestResult, result_id)
    if result is None or result.run_id != run.id:
        raise not_found()
    if not accepted and not comment.strip():
        raise AppError(422, "comment_required", "Say what is not right, so the team can act on it")
    result.status = "passed" if accepted else "failed"
    result.notes, result.executed_by_user_id, result.executed_at = comment.strip()[:4000], user.id, datetime.now(UTC)
    item = db.get(WorkItem, result.case_item_id)
    if not accepted and report_problem:
        from app.qa.service import record_reported

        record_reported(db, project, title=f"UAT {run.number}, {item.key}: {item.title}"[:300],
                        source={"uat": f"run {run.number}, {item.key}"},
                        body={"actual": comment.strip()[:20000], "severity": "medium", "reported_by": "the client (UAT)",
                              "found_in_sha": run.commit_sha}, found_in_result=result)
    qa._audit(db, project, "qa.uat_answered", user, {"run": run.number, "case": item.key,
                                                     "accepted": accepted, "problem_reported": bool(report_problem)})
    db.commit()
    return run_view(db, settings, run)
