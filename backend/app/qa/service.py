"""QA & Security: test runs bound to commits, recorded results with evidence, and the defect board (Phase 3a).

Rules enforced here, never only on screen:
- Only the project's QA & Security professionals run tests, record results and move most defects. Administrators
  are refused (RD-31); the PM reads.
- A run binds the exact version of every case to one commit of the project's repository. A case the AI suggested
  is run only after a person confirms it. Once a run is completed, nothing in it changes.
- A result says what was observed. It cannot be "passed" while one of its steps failed or did not run.
- The defect board moves only along the allowed transitions, each by the right person, and every move is recorded:
  QA triages and assigns to a Software Developer of the project; only the assignee starts and fixes it, naming the
  change set; the fix goes to retest only once that change set is reviewed; QA closes it only with a passing result
  on the fixed build, and never the person who fixed it.
- The AI has no path here: it cannot run tests, record results or move a defect.
"""

import re
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth.models import User
from app.collab.service import holders
from app.core.config import Settings
from app.core.db import uuid7
from app.core.errors import AppError, not_found
from app.events.service import publish
from app.notifications.models import Notification
from app.projects.models import Project
from app.qa.models import (
    DEFECT_STATE,
    RESULT_STATUS,
    Defect,
    DefectEvent,
    TestEvidence,
    TestResult,
    TestRun,
)
from app.repos.models import ChangeSet, Repository
from app.storage import service as storage
from app.storage.models import StoredObject
from app.work import service as work
from app.work.attachments import ALLOWED, MAX_BYTES, _clean_name
from app.work.models import WorkItem, WorkItemLink, WorkItemVersion

QA = "qa_security"
DEV = "software_developer"
MAX_CASES = 200
STEP_STATUS = ("passed", "failed", "blocked", "not_run")
STATE_LABEL = {"new": "New", "triaged": "Triaged", "assigned": "Assigned", "in_progress": "In progress",
               "fixed": "Fixed", "ready_for_retest": "Ready for retest", "retesting": "Retesting", "closed": "Closed",
               "reopened": "Reopened"}
REVIEWED = ("approved", "merged")
KEY = re.compile(r"^[A-Z]{1,6}-\d{1,5}$")

# (from, to) -> who may make the move: "qa", "assignee", or "either" (the assignee or QA).
TRANSITIONS: dict[tuple[str, str], str] = {
    ("new", "triaged"): "qa", ("new", "closed"): "qa",
    ("triaged", "assigned"): "qa", ("triaged", "closed"): "qa",
    ("assigned", "assigned"): "qa", ("assigned", "in_progress"): "assignee",
    ("in_progress", "assigned"): "qa", ("in_progress", "fixed"): "assignee",
    ("fixed", "ready_for_retest"): "either", ("fixed", "in_progress"): "assignee",
    ("ready_for_retest", "retesting"): "qa",
    ("retesting", "closed"): "qa", ("retesting", "reopened"): "qa",
    ("closed", "reopened"): "qa",
    ("reopened", "assigned"): "qa", ("reopened", "in_progress"): "assignee",
}
NOTE_NEEDED = {("new", "closed"), ("triaged", "closed"), ("retesting", "reopened"), ("closed", "reopened")}


# Access ------------------------------------------------------------------------------------------------------------

def _readable(db: Session, user: User, project_id: uuid.UUID) -> tuple[Project, Any]:
    """QA, the PM, and the project's Software Developers (who fix the defects) read QA's runs and board."""
    project, scope = work._scope(db, user, project_id)
    if not (work.reads_all(scope, QA) or (scope.kind == "professional" and DEV in scope.profiles)):
        raise not_found()
    return project, scope


def _require_qa(db: Session, user: User, project: Project) -> None:
    if user.id not in holders(db, project, QA):
        raise AppError(403, "not_permitted", "Only the project's QA & Security professionals can do this")


def _audit(db: Session, project: Project, event: str, user: User | None, payload: dict) -> None:
    work._audit(db, project, event, user, payload, agent=None if user else work.PLATFORM)


def _notify(db: Session, project: Project, people: set[uuid.UUID], kind: str, message: str) -> None:
    for person in people:
        db.add(Notification(id=uuid7(), organization_id=project.organization_id, project_id=project.id,
                            user_id=person, kind=kind[:64], message=message[:300]))


# The build under test ----------------------------------------------------------------------------------------------

def _build(db: Session, project: Project, change_set_id: uuid.UUID | None) -> tuple[str, str]:
    """The commit a run tests: the default branch's head, or a change set's latest commit."""
    repo = db.execute(select(Repository).where(Repository.project_id == project.id)).scalar_one_or_none()
    if repo is None or repo.status != "ready":
        raise AppError(409, "no_repository", "The project has no repository yet: tests run against a commit of it")
    if change_set_id is None:
        if not repo.head_sha:
            raise AppError(409, "no_commit", f"'{repo.default_branch}' has no commit yet")
        return repo.head_sha, repo.default_branch
    cs = db.get(ChangeSet, change_set_id)
    if cs is None or cs.project_id != project.id:
        raise not_found()
    sha = cs.merged_sha or cs.head_sha
    if not sha:
        raise AppError(409, "no_commit", f"Change set #{cs.number} has no commit yet")
    return sha, f"change set #{cs.number}"


# Runs --------------------------------------------------------------------------------------------------------------

def _cases(db: Session, project: Project, suite: WorkItem | None, case_ids: list[uuid.UUID]) -> list[WorkItem]:
    if suite is not None:
        if suite.kind != "test_suite" or suite.status == "archived":
            raise AppError(422, "not_a_suite", "Choose a test suite")
        keys = list(db.get(WorkItemVersion, suite.current_version_id).body.get("cases") or [])
        rows = {i.key: i for i in db.execute(select(WorkItem).where(
            WorkItem.project_id == project.id, WorkItem.key.in_(keys))).scalars()}
        missing = [k for k in keys if k not in rows]
        if missing:
            raise AppError(422, "unknown_cases", f"The suite names cases that do not exist: {', '.join(missing)}")
        items = [rows[k] for k in dict.fromkeys(keys)]
    else:
        found = {i.id: i for i in db.execute(select(WorkItem).where(
            WorkItem.project_id == project.id, WorkItem.id.in_(case_ids))).scalars()}
        if len(found) != len(set(case_ids)):
            raise not_found()
        items = [found[i] for i in dict.fromkeys(case_ids)]
    if not items:
        raise AppError(422, "no_cases", "Choose at least one test case")
    if len(items) > MAX_CASES:
        raise AppError(422, "too_many_cases", f"A run holds at most {MAX_CASES} cases")
    for item in items:
        if item.kind != "test_case" or item.status == "archived":
            raise AppError(422, "not_a_case", f"{item.key} is not an active test case")
    from app.qa import review

    review.require_runnable(db, project.id, items)  # AI drafts and BA proposals run only once QA approved them
    return items


def start_run(db: Session, user: User, project_id: uuid.UUID, *, title: str, suite_id: uuid.UUID | None,
              case_ids: list[uuid.UUID], change_set_id: uuid.UUID | None) -> dict[str, Any]:
    project, _ = _readable(db, user, project_id)
    _require_qa(db, user, project)
    suite = work._item(db, project.id, suite_id) if suite_id else None
    items = _cases(db, project, suite, case_ids)
    sha, source = _build(db, project, change_set_id)
    db.execute(select(Project.id).where(Project.id == project.id).with_for_update())
    number = (db.execute(select(func.max(TestRun.number)).where(TestRun.project_id == project.id)).scalar_one()
              or 0) + 1
    run = TestRun(id=uuid7(), organization_id=project.organization_id, project_id=project.id, number=number,
                  kind="manual", title=(title.strip() or f"Run {number}")[:200], status="in_progress",
                  suite_item_id=suite.id if suite else None, commit_sha=sha, commit_source=source,
                  started_by_user_id=user.id)
    db.add(run)
    db.flush()
    for n, item in enumerate(items):
        steps = db.get(WorkItemVersion, item.current_version_id).body.get("steps") or []
        db.add(TestResult(id=uuid7(), run_id=run.id, position=n, case_item_id=item.id,
                          case_version_id=item.current_version_id,
                          steps=[{"actual": "", "status": "not_run"} for _ in steps]))
    _audit(db, project, "qa.run_started", user, {"run": number, "commit": sha, "cases": len(items)})
    db.commit()
    return run_out(db, run, full=True)


def _run(db: Session, project: Project, run_id: uuid.UUID) -> TestRun:
    run = db.get(TestRun, run_id)
    if run is None or run.project_id != project.id:
        raise not_found()
    return run


def _open_run(db: Session, user: User, project_id: uuid.UUID, run_id: uuid.UUID) -> tuple[Project, TestRun]:
    project, _ = _readable(db, user, project_id)
    _require_qa(db, user, project)
    run = _run(db, project, run_id)
    if run.kind == "automated":
        raise AppError(409, "automated_run", "An automated run records what its tests report; nobody edits it")
    if run.status != "in_progress":
        raise AppError(409, "run_finished", "This run is finished; its results no longer change")
    return project, run


def _result(db: Session, run: TestRun, result_id: uuid.UUID) -> TestResult:
    result = db.get(TestResult, result_id)
    if result is None or result.run_id != run.id:
        raise not_found()
    return result


def record_result(db: Session, user: User, project_id: uuid.UUID, run_id: uuid.UUID, result_id: uuid.UUID, *,
                  status: str, steps: list[dict[str, str]], notes: str) -> dict[str, Any]:
    _, run = _open_run(db, user, project_id, run_id)
    if run.kind == "uat":
        raise AppError(409, "client_answers", "The client answers acceptance scenarios; QA does not record them")
    result = _result(db, run, result_id)
    if status not in RESULT_STATUS:
        raise AppError(422, "invalid_status", "Unknown result")
    if len(steps) != len(result.steps):
        raise AppError(422, "steps_mismatch", f"This case has {len(result.steps)} step(s); record each one")
    clean = []
    for n, step in enumerate(steps, 1):
        if step.get("status") not in STEP_STATUS:
            raise AppError(422, "invalid_step", f"Step {n}: unknown result")
        clean.append({"actual": str(step.get("actual") or "")[:4000], "status": step["status"]})
    if status == "passed" and any(s["status"] != "passed" for s in clean):
        raise AppError(422, "not_all_passed", "A case passes only when every one of its steps passed")
    if status == "failed" and not any(s["status"] == "failed" and s["actual"].strip() for s in clean) \
            and not (not clean and notes.strip()):
        raise AppError(422, "say_what_happened", "Write what actually happened in the step that failed")
    result.status, result.steps, result.notes = status, clean, notes[:8000]
    result.executed_by_user_id = None if status == "not_run" else user.id
    result.executed_at = None if status == "not_run" else datetime.now(UTC)
    db.commit()
    return run_out(db, run, full=True)


def add_evidence(db: Session, settings: Settings, user: User, project_id: uuid.UUID, run_id: uuid.UUID,
                 result_id: uuid.UUID, *, filename: str, content_type: str, data: bytes, transport: Any = None
                 ) -> dict[str, Any]:
    project, run = _open_run(db, user, project_id, run_id)
    result = _result(db, run, result_id)
    kind = content_type.split(";", 1)[0].strip().lower()
    if kind not in ALLOWED:
        raise AppError(415, "file_type_not_allowed", "Attach a screenshot (PNG or JPEG), a PDF, a text log or CSV")
    if not data:
        raise AppError(422, "empty_file", "The file is empty")
    if len(data) > MAX_BYTES:
        raise AppError(413, "file_too_large", "Files can be at most 10 MB")
    if not settings.storage_enabled:
        raise AppError(503, "storage_unavailable", "File storage is not configured")
    stored = storage.save(db, settings, organization_id=project.organization_id, project_id=project.id,
                          purpose="qa-evidence", name=f"{uuid.uuid4().hex}.{ALLOWED[kind]}", data=data,
                          content_type=kind, transport=transport)
    row = TestEvidence(id=uuid7(), project_id=project.id, result_id=result.id, stored_object_id=stored.id,
                       filename=_clean_name(filename), content_type=kind, size_bytes=len(data), sha256=stored.sha256,
                       uploaded_by_user_id=user.id)
    db.add(row)
    _audit(db, project, "qa.evidence_added", user, {"run": run.number, "result": str(result.id),
                                                    "sha256": stored.sha256, "bytes": len(data)})
    db.commit()
    return _evidence_out(row)


def evidence(db: Session, settings: Settings, user: User, project_id: uuid.UUID, evidence_id: uuid.UUID,
             transport: Any = None) -> tuple[TestEvidence, bytes]:
    project, _ = _readable(db, user, project_id)
    row = db.get(TestEvidence, evidence_id)
    if row is None or row.project_id != project.id:
        raise not_found()
    try:
        return row, storage.load(settings, db.get(StoredObject, row.stored_object_id), transport)
    except storage.IntegrityError as exc:
        raise AppError(409, "file_changed", "This file no longer matches what was stored") from exc


def finish_run(db: Session, user: User, project_id: uuid.UUID, run_id: uuid.UUID, *, abort: bool = False
               ) -> dict[str, Any]:
    """Completed: the counts are computed from the recorded results and the run is frozen. Cases never run stay
    'not run'; nothing is filled in."""
    project, run = _open_run(db, user, project_id, run_id)
    results = db.execute(select(TestResult).where(TestResult.run_id == run.id)).scalars().all()
    counts = {s: 0 for s in RESULT_STATUS}
    for r in results:
        counts[r.status] += 1
    run.summary = {"total": len(results), **counts}
    run.status, run.finished_at = ("aborted" if abort else "completed"), datetime.now(UTC)
    if run.kind == "uat":
        from app.qa import uat

        uat.stop_preview(db, project, run, user)
    _audit(db, project, "qa.run_aborted" if abort else "qa.run_completed", user, {"run": run.number,
                                                                                  "commit": run.commit_sha, **counts})
    publish(db, organization_id=project.organization_id, project_id=project.id, kind="qa.run",
            subject=str(run.number), actor=str(user.id), data={"status": run.status})
    db.commit()
    return run_out(db, run, full=True)


def _evidence_out(e: TestEvidence) -> dict[str, Any]:
    return {"id": str(e.id), "filename": e.filename, "content_type": e.content_type, "size_bytes": e.size_bytes,
            "sha256": e.sha256, "created_at": e.created_at.isoformat() if e.created_at else None}


def run_out(db: Session, run: TestRun, *, full: bool = False) -> dict[str, Any]:
    names = work._names(db, {run.started_by_user_id})
    out: dict[str, Any] = {
        "id": str(run.id), "number": run.number, "kind": run.kind, "title": run.title, "status": run.status,
        "commit_sha": run.commit_sha, "commit_source": run.commit_source, "summary": run.summary,
        "started_by": names.get(run.started_by_user_id),
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
    }
    if run.kind == "automated":
        r = run.report or {}
        out["automated"] = {k: r.get(k) for k in ("suites_requested", "suites", "preview", "job_status", "error",
                                                  "unlinked", "locks", "image", "limits", "files_note",
                                                  "performance")}
        out["automated"]["cases_bound"] = len(r.get("cases") or [])
        if full:
            out["automated"]["tests"] = r.get("tests") or []
    if full:
        results = db.execute(select(TestResult).where(TestResult.run_id == run.id)
                             .order_by(TestResult.position)).scalars().all()
        people = work._names(db, {r.executed_by_user_id for r in results if r.executed_by_user_id})
        files: dict[uuid.UUID, list] = {}
        for e in db.execute(select(TestEvidence).where(TestEvidence.result_id.in_([r.id for r in results]))
                            .order_by(TestEvidence.created_at)).scalars():
            files.setdefault(e.result_id, []).append(_evidence_out(e))
        out["evidence"] = [_evidence_out(e) for e in db.execute(select(TestEvidence).where(
            TestEvidence.run_id == run.id, TestEvidence.result_id.is_(None)).order_by(TestEvidence.created_at)).scalars()]
        out["results"] = []
        for r in results:
            item, version = db.get(WorkItem, r.case_item_id), db.get(WorkItemVersion, r.case_version_id)
            out["results"].append({
                "id": str(r.id), "case_id": str(item.id), "case_key": item.key, "case_title": version.title,
                "case_version": version.number, "case_steps": version.body.get("steps") or [],
                "expected_result": version.body.get("expected_result", ""),
                "preconditions": version.body.get("preconditions", ""),
                "status": r.status, "steps": r.steps, "notes": r.notes,
                "executed_by": people.get(r.executed_by_user_id),
                "executed_at": r.executed_at.isoformat() if r.executed_at else None,
                "evidence": files.get(r.id, []),
            })
    return out


def list_runs(db: Session, user: User, project_id: uuid.UUID) -> list[dict[str, Any]]:
    project, _ = _readable(db, user, project_id)
    rows = db.execute(select(TestRun).where(TestRun.project_id == project.id)
                      .order_by(TestRun.number.desc()).limit(100)).scalars()
    return [run_out(db, r) for r in rows]


def get_run(db: Session, user: User, project_id: uuid.UUID, run_id: uuid.UUID) -> dict[str, Any]:
    project, _ = _readable(db, user, project_id)
    return run_out(db, _run(db, project, run_id), full=True)


# Defects -----------------------------------------------------------------------------------------------------------

def _new_defect(db: Session, project: Project, *, title: str, body: dict, author: User | None, source: dict,
                found_in_result: TestResult | None = None, sources: list | None = None) -> Defect:
    """The defect record and its place on the board. The caller audits and commits."""
    clean = work._checked("defect", QA, title, body, "confirmed")
    item = WorkItem(id=uuid7(), organization_id=project.organization_id, project_id=project.id, department=QA,
                    kind="defect", key=work._next_key(db, project.id, "DEF"), title=title.strip(), status="draft",
                    provenance="confirmed", owner_user_id=author.id if author else None)
    db.add(item)
    db.flush()
    work._add_version(db, item, title=title.strip(), body=clean, provenance="confirmed", author=author,
                      agent=None if author else work.PLATFORM, reason="reported", sources=sources or [])
    defect = Defect(item_id=item.id, project_id=project.id, state="new", source=source,
                    found_in_result_id=found_in_result.id if found_in_result else None)
    db.add(defect)
    db.flush()
    db.add(DefectEvent(id=uuid7(), defect_item_id=item.id, from_state="", to_state="new",
                       actor_user_id=author.id if author else None,
                       note="reported" if author else f"reported through {next(iter(source), 'the platform')}"))
    if found_in_result is not None:
        db.add(WorkItemLink(id=uuid7(), project_id=project.id, from_item_id=item.id,
                            to_item_id=found_in_result.case_item_id, link_type="relates_to"))
    return defect


def create_defect(db: Session, user: User, project_id: uuid.UUID, *, title: str, body: dict,
                  from_result_id: uuid.UUID | None) -> dict[str, Any]:
    project, _ = _readable(db, user, project_id)
    _require_qa(db, user, project)
    result, body = None, dict(body)
    if from_result_id is not None:
        result = db.get(TestResult, from_result_id)
        run = db.get(TestRun, result.run_id) if result else None
        if result is None or run.project_id != project.id:
            raise not_found()
        if result.status != "failed":
            raise AppError(422, "result_not_failed", "Raise a defect from a failed result")
        body.setdefault("found_in_sha", run.commit_sha)
    defect = _new_defect(db, project, title=title, body=body, author=user, source={"qa": True},
                         found_in_result=result)
    _audit(db, project, "qa.defect_reported", user, {"item": str(defect.item_id)})
    db.commit()
    return defect_out(db, defect, full=True)


def record_reported(db: Session, project: Project, *, title: str, body: dict, source: dict,
                    found_in_result: TestResult | None = None) -> Defect:
    """A defect someone outside QA reported (a ticket, the client's test report). It lands on the board as New for
    QA to triage. The caller commits."""
    clean = {k: v for k, v in body.items() if v not in (None, "")}
    clean.setdefault("actual", title)
    clean.setdefault("severity", "medium")
    defect = _new_defect(db, project, title=title[:300] or "Reported defect", body=clean, author=None,
                         source=source, sources=[source], found_in_result=found_in_result)
    _notify(db, project, holders(db, project, QA), f"defect:{defect.item_id}",
            f"A reported defect is waiting for triage: {title[:200]}")
    _audit(db, project, "qa.defect_reported", None, {"item": str(defect.item_id), "source": source})
    return defect


def _defect(db: Session, project: Project, item_id: uuid.UUID) -> Defect:
    defect = db.get(Defect, item_id)
    if defect is None or defect.project_id != project.id:
        raise not_found()
    return defect


def move(db: Session, user: User, project_id: uuid.UUID, item_id: uuid.UUID, *, to: str, note: str = "",
         assignee: uuid.UUID | None = None, change_set_id: uuid.UUID | None = None,
         result_id: uuid.UUID | None = None) -> dict[str, Any]:
    project, _ = _readable(db, user, project_id)
    defect = db.execute(select(Defect).where(Defect.item_id == item_id, Defect.project_id == project.id)
                        .with_for_update()).scalar_one_or_none()
    if defect is None:
        raise not_found()
    if to not in DEFECT_STATE:
        raise AppError(422, "invalid_state", "Unknown state")
    step = (defect.state, to)
    who = TRANSITIONS.get(step)
    if who is None:
        raise AppError(409, "invalid_transition",
                       f"A defect cannot go from {STATE_LABEL[defect.state]} to {STATE_LABEL[to]}")
    is_qa, is_assignee = user.id in holders(db, project, QA), defect.assignee_user_id == user.id
    allowed = {"qa": is_qa, "assignee": is_assignee, "either": is_qa or is_assignee}[who]
    if not allowed:
        raise AppError(403, "not_permitted", "QA & Security makes this move" if who == "qa"
                       else "Only the developer it is assigned to makes this move")
    if step in NOTE_NEEDED and not note.strip():
        raise AppError(422, "note_required", "Say why")
    sha = ""
    if to == "assigned":
        if assignee is None or assignee not in holders(db, project, DEV):
            raise AppError(422, "assignee_required", "Assign it to one of the project's Software Developers")
        defect.assignee_user_id = assignee
        _notify(db, project, {assignee}, f"defect:{defect.item_id}",
                f"A defect is assigned to you: {db.get(WorkItem, defect.item_id).title[:200]}")
    if to == "fixed":
        cs = db.get(ChangeSet, change_set_id) if change_set_id else None
        if cs is None or cs.project_id != project.id:
            raise AppError(422, "change_set_required", "Name the change set that fixes it")
        if not cs.head_sha:
            raise AppError(409, "no_commit", f"Change set #{cs.number} has no commit yet")
        defect.fixed_in_change_set_id, defect.fixed_in_sha, defect.fixed_by_user_id = cs.id, cs.head_sha, user.id
        defect.retest_result_id = None
        sha = cs.head_sha
    if to == "ready_for_retest":
        cs = db.get(ChangeSet, defect.fixed_in_change_set_id)
        if cs is None or cs.status not in REVIEWED:
            raise AppError(409, "fix_not_reviewed", f"Change set #{cs.number if cs else '?'} must be approved in "
                                                    "code review before the fix is retested")
        defect.fixed_in_sha = cs.merged_sha or cs.approved_sha or cs.head_sha
        sha = defect.fixed_in_sha
        _notify(db, project, holders(db, project, QA), f"defect:{defect.item_id}",
                f"A fix is ready for retest: {db.get(WorkItem, defect.item_id).title[:200]}")
    if step == ("retesting", "closed"):
        sha = _retest_passed(db, project, defect, user, result_id)
    if to == "reopened":
        defect.retest_result_id = None
        if defect.assignee_user_id:
            _notify(db, project, {defect.assignee_user_id}, f"defect:{defect.item_id}",
                    f"A defect was reopened: {db.get(WorkItem, defect.item_id).title[:200]}")
    db.add(DefectEvent(id=uuid7(), defect_item_id=defect.item_id, from_state=defect.state, to_state=to,
                       actor_user_id=user.id, note=note[:2000], sha=sha))
    _audit(db, project, "qa.defect_moved", user, {"item": str(defect.item_id), "from": defect.state, "to": to,
                                                  **({"commit": sha} if sha else {})})
    defect.state, defect.updated_at = to, datetime.now(UTC)
    publish(db, organization_id=project.organization_id, project_id=project.id, kind="qa.defect",
            subject=str(defect.item_id), actor=str(user.id), data={"state": to})
    db.commit()
    return defect_out(db, defect, full=True)


def _retest_passed(db: Session, project: Project, defect: Defect, user: User, result_id: uuid.UUID | None) -> str:
    """Closing after a retest needs a passing result, recorded on the fixed build, by someone other than the fixer."""
    if defect.fixed_by_user_id == user.id:
        raise AppError(403, "self_verification", "The person who fixed a defect does not verify their own fix")
    result = db.get(TestResult, result_id) if result_id else None
    run = db.get(TestRun, result.run_id) if result else None
    if result is None or run.project_id != project.id:
        raise AppError(422, "retest_result_required", "Choose the passing result of the retest")
    if result.status != "passed":
        raise AppError(409, "retest_not_passed", "That result did not pass")
    moved = db.execute(select(DefectEvent.created_at).where(DefectEvent.defect_item_id == defect.item_id,
                                                            DefectEvent.to_state == "ready_for_retest")
                       .order_by(DefectEvent.created_at.desc())).scalars().first()
    cs = db.get(ChangeSet, defect.fixed_in_change_set_id)
    repo = db.execute(select(Repository).where(Repository.project_id == project.id)).scalar_one()
    on_fixed = run.commit_sha == defect.fixed_in_sha or (
        cs is not None and cs.status == "merged" and run.commit_source == repo.default_branch
        and moved is not None and run.started_at >= moved)
    if not on_fixed:
        raise AppError(409, "retest_wrong_build", f"That result was recorded on {run.commit_sha[:10]}, not on the "
                                                  f"fixed build {defect.fixed_in_sha[:10]}")
    defect.retest_result_id = result.id
    return run.commit_sha


def defect_out(db: Session, defect: Defect, *, full: bool = False) -> dict[str, Any]:
    item = db.get(WorkItem, defect.item_id)
    version = db.get(WorkItemVersion, item.current_version_id)
    names = work._names(db, {x for x in (defect.assignee_user_id, defect.fixed_by_user_id) if x})
    cs = db.get(ChangeSet, defect.fixed_in_change_set_id) if defect.fixed_in_change_set_id else None
    out: dict[str, Any] = {
        "id": str(item.id), "key": item.key, "title": item.title, "state": defect.state,
        "state_label": STATE_LABEL[defect.state], "severity": version.body.get("severity"),
        "priority": version.body.get("priority"), "assignee_id": str(defect.assignee_user_id or "") or None,
        "assignee": names.get(defect.assignee_user_id), "fixed_by": names.get(defect.fixed_by_user_id),
        "fixed_in_sha": defect.fixed_in_sha, "fixed_in_change_set": cs.number if cs else None,
        "source": defect.source, "updated_at": defect.updated_at.isoformat() if defect.updated_at else None,
    }
    if full:
        out["body"] = version.body
        out["version"] = version.number
        events = db.execute(select(DefectEvent).where(DefectEvent.defect_item_id == defect.item_id)
                            .order_by(DefectEvent.created_at)).scalars().all()
        people = work._names(db, {e.actor_user_id for e in events if e.actor_user_id})
        out["history"] = [{"from": e.from_state, "to": e.to_state, "by": people.get(e.actor_user_id) or "Platform",
                           "note": e.note, "sha": e.sha, "at": e.created_at.isoformat() if e.created_at else None}
                          for e in events]
        found = db.get(TestResult, defect.found_in_result_id) if defect.found_in_result_id else None
        out["found_in_run"] = db.get(TestRun, found.run_id).number if found else None
        retest = db.get(TestResult, defect.retest_result_id) if defect.retest_result_id else None
        out["retest_run"] = db.get(TestRun, retest.run_id).number if retest else None
    return out


def board(db: Session, user: User, project_id: uuid.UUID, *, mine: bool = False) -> dict[str, Any]:
    project, _ = _readable(db, user, project_id)
    q = select(Defect).join(WorkItem, WorkItem.id == Defect.item_id).where(
        Defect.project_id == project.id, WorkItem.status != "archived")
    if mine:
        q = q.where(Defect.assignee_user_id == user.id)
    defects = db.execute(q.order_by(WorkItem.key)).scalars().all()
    qa = holders(db, project, QA)
    developers = holders(db, project, DEV)
    return {
        "states": [{"key": s, "label": STATE_LABEL[s]} for s in DEFECT_STATE],
        "defects": [defect_out(db, d) for d in defects],
        "transitions": [{"from": a, "to": b, "by": who, "note": (a, b) in NOTE_NEEDED}
                        for (a, b), who in TRANSITIONS.items()],
        "developers": [{"id": str(k), "name": v} for k, v in sorted(work._names(db, developers).items(),
                                                                     key=lambda kv: kv[1])],
        "you": {"qa": user.id in qa, "developer": user.id in developers, "id": str(user.id)},
    }


def get_defect(db: Session, user: User, project_id: uuid.UUID, item_id: uuid.UUID) -> dict[str, Any]:
    project, _ = _readable(db, user, project_id)
    return defect_out(db, _defect(db, project, item_id), full=True)


def summary(db: Session, project_id: uuid.UUID) -> dict[str, Any]:
    """Counts for overviews and Home: open defects by state, and the latest run."""
    rows = db.execute(select(Defect.state, func.count()).where(Defect.project_id == project_id)
                      .group_by(Defect.state)).all()
    latest = db.execute(select(TestRun).where(TestRun.project_id == project_id, TestRun.status == "completed")
                        .order_by(TestRun.number.desc())).scalars().first()
    return {"defects": {s: n for s, n in rows},
            "open_defects": sum(n for s, n in rows if s != "closed"),
            "latest_run": None if latest is None else {"number": latest.number, "summary": latest.summary,
                                                       "commit_sha": latest.commit_sha}}
