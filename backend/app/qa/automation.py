"""Automated test runs and the dependency fetch (Phase 3b).

An automated run: QA starts it on a commit; the platform binds every automated test case (one with `automated_ref`)
at its current version, then the executor runs the project's suites against a preview of the app on a private
network. When the job ends, the worker reads the tools' own reports: each case gets the outcome of the test its
reference names, or "not run" if no such test ran. Tests no case covers are kept in the run's report as unlinked.
The files the run produced (traces, screenshots, reports, the app's log) become evidence in object storage. Nothing is
counted as passed unless the report says it passed; a run whose job failed is aborted with its reason.

The dependency fetch: someone on the team asks; only an administrator approves (never the person who asked); only then
does the executor run the one job with internet access. Runs use the cache only while the lock files still match.
"""

import re
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.auth.models import User
from app.collab.service import holders, scope_for
from app.core.db import uuid7
from app.core.errors import AppError, not_found
from app.events.service import publish
from app.execution import service as execution
from app.execution.models import ExecutionArtifact, ExecutionJob
from app.projects.models import Project
from app.qa import service as qa
from app.qa.models import DependencyFetch, TestEvidence, TestResult, TestRun
from app.work import service as work
from app.work.models import WorkItem, WorkItemVersion

SUITES = ("unit", "api", "browser", "postman", "performance")
RUN_WAIT = 1100  # the executor's limit for a run (900 s) plus starting the containers
FETCH_WAIT = 800
STORAGE_TRANSPORT: Any = None  # tests hand the fake object store's transport here (the worker has no request)


# Automated runs ----------------------------------------------------------------------------------------------------

def _automated_cases(db: Session, project: Project) -> list[tuple[WorkItem, WorkItemVersion, str]]:
    from app.qa import review

    rows = db.execute(select(WorkItem).where(WorkItem.project_id == project.id, WorkItem.kind == "test_case",
                                             WorkItem.status != "archived").order_by(WorkItem.key)).scalars().all()
    found = review.states(db, project.id, rows)
    out = []
    for item in rows:
        if found[item.id] not in review.RUNNABLE:
            continue  # an AI draft or BA proposal runs only once QA approved it
        version = db.get(WorkItemVersion, item.current_version_id)
        ref = str(version.body.get("automated_ref") or "").strip()
        if ref and version.body.get("automation") == "automated":
            out.append((item, version, ref))
    return out


def start(db: Session, user: User, project_id: uuid.UUID, *, title: str, suites: list[str],
          change_set_id: uuid.UUID | None) -> tuple[dict[str, Any], uuid.UUID]:
    project, _ = qa._readable(db, user, project_id)
    qa._require_qa(db, user, project)
    suites = [s for s in SUITES if s in set(suites)] or list(SUITES)
    sha, source = qa._build(db, project, change_set_id)
    cases = _automated_cases(db, project)
    db.execute(select(Project.id).where(Project.id == project.id).with_for_update())
    number = (db.execute(select(func.max(TestRun.number)).where(TestRun.project_id == project.id)).scalar_one()
              or 0) + 1
    job = execution.submit(db, organization_id=project.organization_id, project_id=project.id, kind="qa.automated",
                           payload={"commit": sha, "suites": suites}, user_id=user.id)
    run = TestRun(id=uuid7(), organization_id=project.organization_id, project_id=project.id, number=number,
                  kind="automated", title=(title.strip() or f"Automated run {number}")[:200], status="in_progress",
                  commit_sha=sha, commit_source=source, started_by_user_id=user.id, execution_job_id=job.id,
                  report={"suites_requested": suites,
                          "cases": [{"case_id": str(i.id), "version_id": str(v.id), "ref": ref}
                                    for i, v, ref in cases]})
    db.add(run)
    qa._audit(db, project, "qa.run_started", user, {"run": number, "commit": sha, "kind": "automated",
                                                     "suites": suites, "cases": len(cases), "job": str(job.id)})
    db.commit()
    return qa.run_out(db, run, full=True), run.id


def matches(ref: str, test: dict[str, Any]) -> bool:
    """A case's reference names a test as `file::name` (pytest's node id; classes in between are allowed) or
    `collection.json::request name`. Parametrised tests (`name[1]`) count as the test."""
    parts = [p for p in ref.split("::") if p]
    if len(parts) < 2:
        return False
    file, name = parts[0], parts[-1]
    return test.get("file") == file and (test.get("name") == name or str(test.get("name", "")).startswith(name + "["))


def outcome(tests: list[dict[str, Any]]) -> str:
    statuses = {t["status"] for t in tests}
    if not tests:
        return "not_run"
    if statuses & {"failed", "error"}:
        return "failed"
    if statuses == {"skipped"}:
        return "skipped"
    return "passed"


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def collect(factory: sessionmaker[Session], settings: Any, run_id: uuid.UUID, finish: Any = None) -> None:
    """The worker's part: waits for the executor, then records exactly what the reports say."""
    with factory() as db:
        run = db.get(TestRun, run_id)
        if run is None or run.status != "in_progress" or run.execution_job_id is None:
            return
        job_id = run.execution_job_id
    job = execution.wait(factory, job_id, RUN_WAIT)
    with factory() as db:
        run = db.get(TestRun, run_id)
        project = db.get(Project, run.project_id)
        result = (job.result if job else None) or {}
        tests = [t for t in result.get("tests") or [] if isinstance(t, dict)][:5000]
        report = dict(run.report)
        report.update({"job_status": job.status if job else "no_answer", "image": job.image if job else "",
                       "limits": job.limits if job else {}, "suites": result.get("suites") or {},
                       "preview": result.get("preview") or {}, "tests": tests,
                       "error": result.get("error") or (job.failure if job else "the executor did not answer"),
                       "locks": result.get("locks") or {}, "performance": result.get("performance") or {}})
        linked: set[int] = set()
        results: list[TestResult] = []
        for n, case in enumerate(report.get("cases") or []):
            found = [t for t in tests if matches(case["ref"], t)]
            linked.update(id(t) for t in found)
            status = outcome(found) if job is not None and job.status == "succeeded" else "not_run"
            notes = "\n".join(f"{t['id']}: {t['status']}{(' - ' + t['message']) if t.get('message') else ''}"
                              for t in found)[:8000] or f"No test named {case['ref']} ran"
            row = TestResult(id=uuid7(), run_id=run.id, position=n, case_item_id=uuid.UUID(case["case_id"]),
                             case_version_id=uuid.UUID(case["version_id"]), status=status, steps=[], notes=notes,
                             executed_at=datetime.now(UTC) if status != "not_run" else None)
            db.add(row)
            results.append(row)
        report["unlinked"] = [t["id"] for t in tests if id(t) not in linked][:2000]
        db.flush()
        _evidence(db, settings, project, run, job_id, results, report)
        counts = {s: 0 for s in ("not_run", "passed", "failed", "blocked", "skipped")}
        for r in results:
            counts[r.status] += 1
        totals = {s: sum(1 for t in tests if t["status"] == s) for s in ("passed", "failed", "error", "skipped")}
        run.summary = {"total": len(results), **counts, "tests": len(tests), "tests_by_status": totals}
        run.report = report
        run.status = "completed" if job is not None and job.status == "succeeded" else "aborted"
        run.finished_at = datetime.now(UTC)
        qa._audit(db, project, "qa.run_completed" if run.status == "completed" else "qa.run_aborted", None,
                  {"run": run.number, "commit": run.commit_sha, "kind": "automated", **counts,
                   "job": str(job_id), "job_status": report["job_status"]})
        publish(db, organization_id=project.organization_id, project_id=project.id, kind="qa.run",
                subject=str(run.number), actor="platform", data={"status": run.status})
        if finish:
            finish(db)
        db.commit()


BROWSER_SUFFIX = re.compile(r"-(chromium|firefox|webkit)(-[a-z0-9-]*)?$")


def test_folder(ref: str) -> str:
    """The folder pytest-playwright gives a test's files: its file and test name, slugged (classes left out)."""
    parts = [p for p in ref.split("::") if p]
    return _slug(f"{parts[0]}-{parts[-1]}") if len(parts) >= 2 else ""


def owner_folder(path: str) -> str:
    """A browser file's test folder (browser/<folder>/trace.zip), without the browser name and parameters."""
    folder = path.split("/")[1] if path.count("/") >= 2 else ""
    return BROWSER_SUFFIX.sub("", folder)


def _evidence(db: Session, settings: Any, project: Project, run: TestRun, job_id: uuid.UUID,
              results: list[TestResult], report: dict[str, Any]) -> None:
    """The job's files go to object storage as evidence: a browser test's trace and screenshot go with its case's
    result; reports and the app's log with the run. The handover rows are then deleted."""
    from app.storage import service as storage

    rows = db.execute(select(ExecutionArtifact).where(ExecutionArtifact.job_id == job_id)).scalars().all()
    by_test = {}
    for r, case in zip(results, report.get("cases") or [], strict=False):
        by_test[test_folder(case["ref"])] = r
    kept = []
    for a in rows:
        if settings.storage_enabled:
            ext = a.path.rsplit(".", 1)[-1][:8] if "." in a.path else "bin"
            stored = storage.save(db, settings, organization_id=project.organization_id, project_id=project.id,
                                  purpose="qa-evidence", name=f"{uuid.uuid4().hex}.{ext}", data=a.data,
                                  content_type=a.content_type, transport=STORAGE_TRANSPORT)
            owner = by_test.get(owner_folder(a.path)) if a.path.startswith("browser/") else None
            db.add(TestEvidence(id=uuid7(), project_id=project.id, result_id=owner.id if owner else None,
                                run_id=run.id, stored_object_id=stored.id, filename=a.path.rsplit("/", 1)[-1][:200],
                                content_type=a.content_type, size_bytes=a.size_bytes, sha256=a.sha256,
                                uploaded_by_user_id=None))
            kept.append(a.path)
        db.delete(a)
    report["files"] = kept if settings.storage_enabled else []
    if rows and not settings.storage_enabled:
        report["files_note"] = "File storage is not configured, so the run's files were not kept"


# Dependency fetches ------------------------------------------------------------------------------------------------

def _fetch_out(db: Session, f: DependencyFetch) -> dict[str, Any]:
    names = work._names(db, {x for x in (f.requested_by_user_id, f.decided_by_user_id) if x})
    return {"id": str(f.id), "number": f.number, "status": f.status, "commit_sha": f.commit_sha,
            "commit_source": f.commit_source, "reason": f.reason, "requested_by": names.get(f.requested_by_user_id),
            "decided_by": names.get(f.decided_by_user_id), "decision_note": f.decision_note,
            "locks": f.locks, "packages": f.packages, "failure": f.failure,
            "created_at": f.created_at.isoformat() if f.created_at else None,
            "finished_at": f.finished_at.isoformat() if f.finished_at else None}


def _fetch_scope(db: Session, user: User, project_id: uuid.UUID) -> tuple[Project, str]:
    """Administrators (who approve) and the project's team (who ask and read)."""
    project, scope = scope_for(db, user, project_id)
    if scope.kind == "admin":
        return project, "admin"
    qa._readable(db, user, project_id)
    return project, "team"


def request_fetch(db: Session, user: User, project_id: uuid.UUID, *, reason: str,
                  change_set_id: uuid.UUID | None) -> dict[str, Any]:
    project, role = _fetch_scope(db, user, project_id)
    if role != "team" or user.id not in holders(db, project, qa.QA) | holders(db, project, qa.DEV):
        raise AppError(403, "not_permitted", "The project's QA & Security or Software Developers ask for a fetch")
    if not reason.strip():
        raise AppError(422, "reason_required", "Say why the dependencies are needed")
    sha, source = qa._build(db, project, change_set_id)
    db.execute(select(Project.id).where(Project.id == project.id).with_for_update())
    number = (db.execute(select(func.max(DependencyFetch.number)).where(DependencyFetch.project_id == project.id))
              .scalar_one() or 0) + 1
    row = DependencyFetch(id=uuid7(), organization_id=project.organization_id, project_id=project.id, number=number,
                          status="requested", commit_sha=sha, commit_source=source, reason=reason.strip()[:1000],
                          requested_by_user_id=user.id)
    db.add(row)
    from app.organizations.models import Membership

    admins = set(db.execute(select(Membership.user_id).where(Membership.organization_id == project.organization_id,
                                                              Membership.role == "org_admin")).scalars())
    qa._notify(db, project, admins, f"deps_fetch:{row.id}",
               f"{project.name}: dependency fetch #{number} waits for your approval")
    qa._audit(db, project, "qa.dependency_fetch_requested", user, {"fetch": number, "commit": sha})
    db.commit()
    return _fetch_out(db, row)


def decide_fetch(db: Session, user: User, project_id: uuid.UUID, fetch_id: uuid.UUID, *, approve: bool,
                 note: str) -> tuple[dict[str, Any], uuid.UUID | None]:
    project, role = _fetch_scope(db, user, project_id)
    if role != "admin":
        raise AppError(403, "not_permitted", "Only an administrator approves internet access for a dependency fetch")
    row = db.execute(select(DependencyFetch).where(DependencyFetch.id == fetch_id,
                                                   DependencyFetch.project_id == project.id).with_for_update()
                     ).scalar_one_or_none()
    if row is None:
        raise not_found()
    if row.status != "requested":
        raise AppError(409, "already_decided", "This fetch was already decided")
    if row.requested_by_user_id == user.id:
        raise AppError(403, "separation_of_duties", "The person who asked does not approve")
    row.decided_by_user_id, row.decided_at, row.decision_note = user.id, datetime.now(UTC), note.strip()[:1000]
    if approve:
        job = execution.submit(db, organization_id=project.organization_id, project_id=project.id,
                               kind="deps.fetch", payload={"commit": row.commit_sha}, user_id=user.id)
        row.status, row.execution_job_id = "queued", job.id
    else:
        row.status = "declined"
    qa._notify(db, project, {row.requested_by_user_id}, f"deps_fetch:{row.id}",
               f"Dependency fetch #{row.number} was {'approved' if approve else 'declined'}")
    qa._audit(db, project, "qa.dependency_fetch_approved" if approve else "qa.dependency_fetch_declined", user,
              {"fetch": row.number, "commit": row.commit_sha, "note": row.decision_note})
    db.commit()
    return _fetch_out(db, row), (row.id if approve else None)


def collect_fetch(factory: sessionmaker[Session], fetch_id: uuid.UUID, finish: Any = None) -> None:
    with factory() as db:
        row = db.get(DependencyFetch, fetch_id)
        if row is None or row.status != "queued":
            return
        job_id = row.execution_job_id
    job = execution.wait(factory, job_id, FETCH_WAIT)
    with factory() as db:
        row = db.get(DependencyFetch, fetch_id)
        project = db.get(Project, row.project_id)
        result = (job.result if job else None) or {}
        if job is not None and job.status == "succeeded":
            row.status, row.locks, row.packages = "succeeded", result.get("locks") or {}, result.get("packages") or []
        else:
            row.status = "failed"
            row.failure = str(result.get("error") or (job.failure if job else "the executor did not answer"))[:500]
        row.finished_at = datetime.now(UTC)
        qa._audit(db, project, f"qa.dependency_fetch_{row.status}", None,
                  {"fetch": row.number, "packages": len(row.packages), "locks": row.locks, "job": str(job_id)})
        if finish:
            finish(db)
        db.commit()


def list_fetches(db: Session, user: User, project_id: uuid.UUID) -> dict[str, Any]:
    project, role = _fetch_scope(db, user, project_id)
    rows = db.execute(select(DependencyFetch).where(DependencyFetch.project_id == project.id)
                      .order_by(DependencyFetch.number.desc()).limit(50)).scalars()
    return {"items": [_fetch_out(db, r) for r in rows], "can_approve": role == "admin",
            "can_request": role == "team" and user.id in holders(db, project, qa.QA) | holders(db, project, qa.DEV)}


def job_of(db: Session, run: TestRun) -> ExecutionJob | None:
    return db.get(ExecutionJob, run.execution_job_id) if run.execution_job_id else None
