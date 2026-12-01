"""The QA Workbench's views (Phase 3, before 3c): the dashboard and the test library, computed from recorded data only.

- Runs: pass rate per run and the commit it tested, from the results recorded (never from anything else).
- Defects: open ones by state and severity.
- Coverage: the BA's requirements and user stories that QA may read (those in an approved BA package, the cross-
  department rule), each with the test cases linked to it ("tests" links) and those cases' latest results.
- Library: every test case with its links, its automation and its latest result.
Readers are the same as for QA's runs: QA, the PM and the project's Software Developers; administrators are refused.
"""

import uuid
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.auth.models import User
from app.qa import service as qa
from app.qa.models import Defect, TestResult, TestRun
from app.work import service as work
from app.work.models import WorkItem, WorkItemLink, WorkItemVersion

REQUIREMENT_KINDS = ("requirement", "user_story")
OPEN = ("new", "triaged", "assigned", "in_progress", "fixed", "ready_for_retest", "retesting", "reopened")
RUNS_SHOWN = 20


def pass_rate(summary: dict[str, Any]) -> float | None:
    """Passed out of the cases that were actually decided (passed, failed or blocked); None when none were."""
    decided = sum(int(summary.get(k) or 0) for k in ("passed", "failed", "blocked"))
    return round(100 * int(summary.get("passed") or 0) / decided, 1) if decided else None


def coverage_state(results: list[str]) -> str:
    """A requirement's state from its cases' latest results."""
    if not results:
        return "not_covered"
    if any(r in ("failed", "blocked") for r in results):
        return "failing"
    if all(r == "passed" for r in results):
        return "passing"
    return "not_run"


def _latest_results(db: Session, project_id: uuid.UUID, case_ids: list[uuid.UUID]) -> dict[uuid.UUID, dict]:
    """Each case's most recent decided result (in the highest-numbered finished run where it was not 'not run')."""
    if not case_ids:
        return {}
    rows = db.execute(select(TestResult, TestRun).join(TestRun, TestRun.id == TestResult.run_id).where(
        TestRun.project_id == project_id, TestResult.case_item_id.in_(case_ids), TestResult.status != "not_run",
        TestRun.status.in_(("completed", "in_progress"))).order_by(TestRun.number.desc())).all()
    out: dict[uuid.UUID, dict] = {}
    for result, run in rows:
        out.setdefault(result.case_item_id, {"status": result.status, "run": run.number, "kind": run.kind,
                                             "commit_sha": run.commit_sha})
    return out


def _cases(db: Session, project_id: uuid.UUID) -> list[WorkItem]:
    return db.execute(select(WorkItem).where(WorkItem.project_id == project_id, WorkItem.kind == "test_case",
                                             WorkItem.status != "archived").order_by(WorkItem.key)).scalars().all()


def _readable_requirements(db: Session, project_id: uuid.UUID) -> list[tuple[WorkItem, WorkItemVersion]]:
    """The BA's requirements and stories in an approved package, at the approved version."""
    approved = work.approved_versions(db, project_id)
    if not approved:
        return []
    items = db.execute(select(WorkItem).where(WorkItem.project_id == project_id, WorkItem.id.in_(approved),
                                              WorkItem.kind.in_(REQUIREMENT_KINDS), WorkItem.status != "archived")
                       .order_by(WorkItem.key)).scalars().all()
    return [(i, db.get(WorkItemVersion, approved[i.id])) for i in items]


def _tests_links(db: Session, case_ids: list[uuid.UUID]) -> list[WorkItemLink]:
    if not case_ids:
        return []
    return db.execute(select(WorkItemLink).where(WorkItemLink.link_type == "tests", or_(
        WorkItemLink.from_item_id.in_(case_ids), WorkItemLink.to_item_id.in_(case_ids)))).scalars().all()


def library(db: Session, user: User, project_id: uuid.UUID) -> dict[str, Any]:
    project, _ = qa._readable(db, user, project_id)
    cases = _cases(db, project.id)
    ids = [c.id for c in cases]
    latest = _latest_results(db, project.id, ids)
    requirements = _readable_requirements(db, project.id)
    readable = {i.id: (i, v) for i, v in requirements}
    linked: dict[uuid.UUID, list[dict]] = {c: [] for c in ids}
    for link in _tests_links(db, ids):
        case, other = (link.from_item_id, link.to_item_id) if link.from_item_id in linked else \
            (link.to_item_id, link.from_item_id)
        if other in readable:
            item, version = readable[other]
            linked[case].append({"id": str(item.id), "key": item.key, "title": version.title, "link_id": str(link.id)})
    from app.qa import review

    found = review.states(db, project.id, cases)
    rows = []
    for c in cases:
        body = db.get(WorkItemVersion, c.current_version_id).body
        rows.append({"id": str(c.id), "key": c.key, "title": c.title, "provenance": c.provenance,
                     "version": c.current_version,
                     "test_type": body.get("test_type"), "priority": body.get("priority"),
                     "automation": body.get("automation") or "manual", "automated_ref": body.get("automated_ref"),
                     "steps": len(body.get("steps") or []), "requirements": linked[c.id], "last": latest.get(c.id),
                     "state": found[c.id], "scenario": body.get("scenario"), "provenance_detail": review.provenance_of(db, c)})
    return {"cases": rows, "requirements": [{"id": str(i.id), "key": i.key, "title": v.title, "kind": i.kind}
                                            for i, v in requirements],
            "can_edit": user.id in qa.holders(db, project, qa.QA)}


def dashboard(db: Session, user: User, project_id: uuid.UUID) -> dict[str, Any]:
    project, _ = qa._readable(db, user, project_id)
    runs = db.execute(select(TestRun).where(TestRun.project_id == project.id, TestRun.status != "in_progress")
                      .order_by(TestRun.number.desc()).limit(RUNS_SHOWN)).scalars().all()
    running = db.execute(select(TestRun).where(TestRun.project_id == project.id, TestRun.status == "in_progress")
                         .order_by(TestRun.number.desc())).scalars().all()
    defects = db.execute(select(Defect, WorkItem).join(WorkItem, WorkItem.id == Defect.item_id).where(
        Defect.project_id == project.id, WorkItem.status != "archived")).all()
    by_state: dict[str, int] = {}
    by_severity: dict[str, int] = {}
    for d, item in defects:
        if d.state not in OPEN:
            continue
        by_state[d.state] = by_state.get(d.state, 0) + 1
        severity = db.get(WorkItemVersion, item.current_version_id).body.get("severity") or "unknown"
        by_severity[severity] = by_severity.get(severity, 0) + 1
    cases = _cases(db, project.id)
    ids = [c.id for c in cases]
    latest = _latest_results(db, project.id, ids)
    links = _tests_links(db, ids)
    requirements = _readable_requirements(db, project.id)
    coverage = []
    for item, version in requirements:
        mine = {link.from_item_id if link.to_item_id == item.id else link.to_item_id
                for link in links if item.id in (link.from_item_id, link.to_item_id)}
        results = [latest[c]["status"] if c in latest else "not_run" for c in mine]
        coverage.append({"id": str(item.id), "key": item.key, "title": version.title, "kind": item.kind,
                         "cases": len(mine), "state": coverage_state(results)})
    counts = {s: sum(1 for c in coverage if c["state"] == s) for s in ("passing", "failing", "not_run", "not_covered")}
    automated = 0
    for c in cases:
        if db.get(WorkItemVersion, c.current_version_id).body.get("automation") == "automated":
            automated += 1
    return {
        "runs": [{"id": str(r.id), "number": r.number, "kind": r.kind, "title": r.title, "status": r.status,
                  "commit_sha": r.commit_sha, "commit_source": r.commit_source, "summary": r.summary,
                  "pass_rate": pass_rate(r.summary or {}),
                  "finished_at": r.finished_at.isoformat() if r.finished_at else None} for r in reversed(runs)],
        "running": [{"id": str(r.id), "number": r.number, "kind": r.kind, "title": r.title} for r in running],
        "defects": {"open": sum(by_state.values()), "by_state": by_state, "by_severity": by_severity},
        "cases": {"total": len(cases), "automated": automated,
                  "never_run": sum(1 for c in ids if c not in latest)},
        "coverage": {"requirements": len(coverage), **counts, "items": coverage},
    }
