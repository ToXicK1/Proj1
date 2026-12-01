"""Reviewing test cases (your decisions of 2026-12-01), on the platform's existing approval system.

A case's state comes from its record, never from a flag anyone can set:
- AI draft: content written by the QA Test Case Generation agent (or any AI), not yet approved.
- BA proposal: a scenario a Business Analyst suggested; the BA can never approve QA's cases.
- Reviewed: a QA engineer wrote or edited its content themselves (their own case: runnable, as you decided).
- Approved: its current version is frozen in an approved QA package (version-bound: an edit needs a new approval).
- Rejected: archived by QA with a reason.
Only reviewed and approved cases may enter runs. Approving goes through packages: the draft is confirmed (which is not
a content change, RD-19, so the content stays the AI's and the QA engineer may approve it), frozen and approved. The AI
never approves; nobody approves content they wrote.
"""

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.models import User
from app.collab.service import holders
from app.core.db import uuid7
from app.core.errors import AppError, not_found
from app.work import service as work
from app.work.kinds import KINDS
from app.work.models import WorkItem, WorkItemLink, WorkItemVersion, WorkPackage

QA = "qa_security"
BA = "business_analyst"
STATES = ("ai_draft", "ba_proposal", "reviewed", "approved", "rejected", "draft")
RUNNABLE = ("reviewed", "approved")


def approved_case_versions(db: Session, project_id: uuid.UUID) -> set[uuid.UUID]:
    """Every case version frozen in any approved QA package (not only the latest package)."""
    out: set[uuid.UUID] = set()
    for package in db.execute(select(WorkPackage).where(WorkPackage.project_id == project_id,
                                                        WorkPackage.department == QA,
                                                        WorkPackage.status == "approved")).scalars():
        out.update(uuid.UUID(e["version_id"]) for e in package.snapshot if e.get("kind") == "test_case")
    return out


def state(db: Session, item: WorkItem, approved: set[uuid.UUID], qa_people: set[uuid.UUID]) -> str:
    if item.status == "archived":
        return "rejected"
    if item.current_version_id in approved:
        return "approved"
    author = work.content_author(db, item)
    if author is None:
        return "ai_draft"
    if author not in qa_people:
        return "ba_proposal"
    return "reviewed" if item.provenance not in work.NEEDS_CONFIRMING else "draft"


def states(db: Session, project_id: uuid.UUID, items: list[WorkItem]) -> dict[uuid.UUID, str]:
    from app.projects.models import Project

    project = db.get(Project, project_id)
    approved, qa_people = approved_case_versions(db, project_id), holders(db, project, QA)
    return {i.id: state(db, i, approved, qa_people) for i in items}


def require_runnable(db: Session, project_id: uuid.UUID, items: list[WorkItem]) -> None:
    found = states(db, project_id, items)
    blocked = [f"{i.key} ({found[i.id].replace('_', ' ')})" for i in items if found[i.id] not in RUNNABLE]
    if blocked:
        raise AppError(409, "case_not_approved", "Only reviewed or approved test cases run. Approve these first: "
                       + ", ".join(blocked[:20]))


def _cases(db: Session, project_id: uuid.UUID, ids: list[uuid.UUID]) -> list[WorkItem]:
    items = db.execute(select(WorkItem).where(WorkItem.project_id == project_id, WorkItem.id.in_(ids))).scalars().all()
    if len(items) != len(set(ids)) or any(i.kind != "test_case" for i in items):
        raise not_found()
    return items


def approve(db: Session, user: User, project_id: uuid.UUID, case_ids: list[uuid.UUID], note: str = "") -> dict:
    """QA approves drafts (AI or BA proposals): each is confirmed, then frozen and approved in one QA package."""
    project, _ = work._scope(db, user, project_id)
    work._require_editor(db, user, project, QA)
    if not case_ids:
        raise AppError(422, "nothing_chosen", "Choose the cases to approve")
    items = _cases(db, project.id, case_ids)
    found = states(db, project.id, items)
    wrong = [f"{i.key} is {found[i.id].replace('_', ' ')}" for i in items if found[i.id] not in ("ai_draft", "ba_proposal")]
    if wrong:
        raise AppError(422, "not_a_draft", "Only AI drafts and BA proposals are approved here (your own cases are "
                       "already reviewed): " + "; ".join(wrong[:20]))
    for item in items:
        if item.provenance in work.NEEDS_CONFIRMING:  # confirming is not a content change (RD-19)
            work.update(db, user, project.id, item.id, expected_version=item.current_version,
                        provenance="confirmed", reason="confirmed for approval")
    package = work.submit_package(db, user, project.id, QA, title=f"Test cases: {', '.join(i.key for i in items)}"[:200],
                                  item_ids=[i.id for i in items], note=note)
    return work.decide_package(db, user, project.id, uuid.UUID(package["id"]), decision="approve", note=note)


def reject(db: Session, user: User, project_id: uuid.UUID, case_id: uuid.UUID, reason: str) -> dict:
    project, _ = work._scope(db, user, project_id)
    work._require_editor(db, user, project, QA)
    (item,) = _cases(db, project.id, [case_id])
    if not reason.strip():
        raise AppError(422, "reason_required", "Say why the case is rejected")
    if item.status == "archived":
        raise AppError(409, "already_rejected", "This case is already archived")
    return work.set_archived(db, user, project.id, item.id, True, reason=f"rejected: {reason.strip()}"[:500])


def propose(db: Session, user: User, project_id: uuid.UUID, *, requirement_id: uuid.UUID, title: str,
            body: dict) -> dict[str, Any]:
    """A Business Analyst suggests a test scenario for one of their requirements. It lands in QA's library as a BA
    proposal; only QA approves it."""
    project, _ = work._scope(db, user, project_id)
    if user.id not in holders(db, project, BA):
        raise AppError(403, "not_permitted", "The project's Business Analysts suggest scenarios here")
    requirement = work._item(db, project.id, requirement_id)
    if requirement.kind not in ("requirement", "user_story"):
        raise AppError(422, "not_a_requirement", "Suggest scenarios for a requirement or user story")
    clean = work._checked("test_case", QA, title, body, "open_question")
    item = WorkItem(id=uuid7(), organization_id=project.organization_id, project_id=project.id, department=QA,
                    kind="test_case", key=work._next_key(db, project.id, KINDS["test_case"].prefix), title=title.strip(),
                    status="draft", provenance="open_question", owner_user_id=user.id)
    db.add(item)
    db.flush()
    work._add_version(db, item, title=title.strip(), body=clean, provenance="open_question", author=user, agent=None,
                      reason="suggested by the Business Analyst",
                      sources=[{"proposed_by": BA, "requirement": requirement.key}])
    db.add(WorkItemLink(id=uuid7(), project_id=project.id, from_item_id=item.id, to_item_id=requirement.id,
                        link_type="tests"))
    for person in holders(db, project, QA):
        from app.notifications.models import Notification

        db.add(Notification(id=uuid7(), organization_id=project.organization_id, project_id=project.id, user_id=person,
                            kind=f"case:{item.id}", message=f"The BA suggested a test scenario: {title}"[:300]))
    work._audit(db, project, "qa.case_proposed_by_ba", user, {"item": str(item.id), "requirement": requirement.key})
    db.commit()
    return work.item_out(db, item, full=True)


def provenance_of(db: Session, item: WorkItem) -> dict[str, Any]:
    """Where a case came from: its first version's sources (the generation, BRD version, requirement and its version,
    agent and model), plus who last changed its content."""
    first = db.execute(select(WorkItemVersion).where(WorkItemVersion.item_id == item.id)
                       .order_by(WorkItemVersion.number)).scalars().first()
    source = (first.sources or [{}])[0] if first and first.sources else {}
    return {"created_by": first.author_type if first else None, "agent": first.author_agent if first else None,
            **({k: v for k, v in source.items()} if isinstance(source, dict) else {})}


def ba_view(db: Session, user: User, project_id: uuid.UUID) -> dict[str, Any]:
    """What a Business Analyst sees of testing: their approved requirements (to suggest scenarios for) and their own
    suggestions with QA's decision. QA's other test cases are QA's work and stay QA's."""
    from app.qa.generation import approved_ba_packages

    project, _ = work._scope(db, user, project_id)
    if user.id not in holders(db, project, BA):
        raise not_found()
    packages = approved_ba_packages(db, project.id)
    requirements = [{"id": e["item_id"], "key": e["key"], "title": e["title"]}
                    for e in (packages[0].snapshot if packages else []) if e.get("kind") in ("requirement", "user_story")]
    cases = db.execute(select(WorkItem).where(WorkItem.project_id == project.id, WorkItem.kind == "test_case")
                       .order_by(WorkItem.key)).scalars().all()
    mine = [c for c in cases if provenance_of(db, c).get("proposed_by") == BA]
    found = states(db, project.id, mine)
    return {"requirements": requirements,
            "suggestions": [{"id": str(c.id), "key": c.key, "title": c.title, "state": found[c.id],
                             "requirement": provenance_of(db, c).get("requirement")} for c in mine]}
