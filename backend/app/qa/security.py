"""Security testing (Phase 3c): scans, findings and the vulnerability database.

- The vulnerability database: an administrator starts its download (the only security job with internet access);
  the platform keeps one shared copy (public data, about 2 GB), which scans only read. Dependency and secret scans run offline against the latest download and
  record which one they used; without a download they are refused, never run against nothing.
- Scans: QA starts them on a commit. Trivy checks dependencies and secrets; ZAP checks the running app (the test
  preview, on a private network). A passive baseline needs nothing more; an active (attacking) scan needs a stated
  reason and is recorded as authorised by the person who asked (your decision), audited.
- Findings: tracked across scans by a fingerprint (tool, rule, location), so a repeat updates the finding instead of
  adding one; a finding marked fixed that a scan finds again is reopened; findings a full scan no longer sees are
  marked as such (QA decides they are fixed). Secret values are never stored. QA triages each one (confirmed, false
  positive, accepted risk, fixed), with a reason where it matters, and can raise it as a defect on the board.
- Nothing here trusts a tool's word for more than it says: results come from the scanners' own reports.
"""

import hashlib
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
from app.projects.models import Project
from app.qa import service as qa
from app.qa.models import (
    FINDING_CATEGORY,
    FINDING_STATUS,
    SEVERITY,
    SecurityFinding,
    SecurityScan,
    VulnerabilityDbUpdate,
)
from app.work import service as work

KINDS = ("dependencies", "secrets", "web")
SCAN_WAIT = 1500
DB_WAIT = 700
NOTE_NEEDED = ("false_positive", "accepted_risk")
DEFECT_SEVERITY = {"critical": "critical", "high": "high", "medium": "medium", "low": "low", "info": "low",
                   "unknown": "medium"}
RANK = {s: n for n, s in enumerate(("critical", "high", "medium", "low", "info", "unknown"))}


def fingerprint(tool: str, rule_id: str, location: str) -> str:
    """The same finding in two scans: same tool, rule and place (line numbers ignored for secrets moved a line or two
    would still be new: they are kept, since a moved secret is a new place to check)."""
    place = re.sub(r"\s+", " ", location.strip().lower())
    return hashlib.sha256(f"{tool}|{rule_id.strip().lower()}|{place}".encode()).hexdigest()


# The vulnerability database ---------------------------------------------------------------------------------------

def _update_out(row: VulnerabilityDbUpdate | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {"id": str(row.id), "status": row.status, "metadata": row.metadata_, "failure": row.failure,
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "finished_at": row.finished_at.isoformat() if row.finished_at else None}


def current_database(db: Session, organization_id: uuid.UUID | None = None) -> VulnerabilityDbUpdate | None:
    """The database scans use: one platform-wide copy (public data), so the latest successful download by any
    organization's administrator. Only its version and dates are shown, never who downloaded it."""
    return db.execute(select(VulnerabilityDbUpdate).where(VulnerabilityDbUpdate.status == "succeeded")
                      .order_by(VulnerabilityDbUpdate.created_at.desc())).scalars().first()


def database_status(db: Session, user: User, project_id: uuid.UUID) -> dict[str, Any]:
    project, scope = scope_for(db, user, project_id)
    if scope.kind != "admin":
        qa._readable(db, user, project_id)
    latest = db.execute(select(VulnerabilityDbUpdate).where(VulnerabilityDbUpdate.organization_id ==
                                                            project.organization_id)
                        .order_by(VulnerabilityDbUpdate.created_at.desc())).scalars().first()
    return {"current": _update_out(current_database(db, project.organization_id)), "latest": _update_out(latest),
            "can_update": scope.kind == "admin"}


def request_database_update(db: Session, user: User, project_id: uuid.UUID) -> tuple[dict[str, Any], uuid.UUID]:
    project, scope = scope_for(db, user, project_id)
    if scope.kind != "admin":
        raise AppError(403, "not_permitted", "Only an administrator downloads the vulnerability database")
    if db.execute(select(VulnerabilityDbUpdate.id).where(VulnerabilityDbUpdate.status == "queued")).first():
        raise AppError(409, "update_running", "A download is already running")
    job = execution.submit(db, organization_id=project.organization_id, project_id=project.id,
                           kind="security.db_update", payload={}, user_id=user.id)
    row = VulnerabilityDbUpdate(id=uuid7(), organization_id=project.organization_id, project_id=project.id,
                                status="queued", requested_by_user_id=user.id, execution_job_id=job.id)
    db.add(row)
    qa._audit(db, project, "qa.vulnerability_db_update_started", user, {"job": str(job.id)})
    db.commit()
    return _update_out(row), row.id


def collect_database(factory: sessionmaker[Session], update_id: uuid.UUID, finish: Any = None) -> None:
    with factory() as db:
        row = db.get(VulnerabilityDbUpdate, update_id)
        if row is None or row.status != "queued":
            return
        job_id = row.execution_job_id
    job = execution.wait(factory, job_id, DB_WAIT)
    with factory() as db:
        row = db.get(VulnerabilityDbUpdate, update_id)
        project = db.get(Project, row.project_id)
        result = (job.result if job else None) or {}
        if job is not None and job.status == "succeeded":
            row.status, row.metadata_ = "succeeded", result.get("metadata") or {}
        else:
            row.status = "failed"
            row.failure = str(result.get("error") or (job.failure if job else "the executor did not answer"))[:500]
        row.finished_at = datetime.now(UTC)
        qa._audit(db, project, f"qa.vulnerability_db_update_{row.status}", None,
                  {"metadata": row.metadata_, "job": str(job_id)})
        if finish:
            finish(db)
        db.commit()


# Scans --------------------------------------------------------------------------------------------------------------

def start_scan(db: Session, user: User, project_id: uuid.UUID, *, kinds: list[str], active: bool, reason: str,
               change_set_id: uuid.UUID | None) -> tuple[dict[str, Any], uuid.UUID]:
    project, _ = qa._readable(db, user, project_id)
    qa._require_qa(db, user, project)
    kinds = [k for k in KINDS if k in set(kinds)]
    if not kinds:
        raise AppError(422, "no_scans", "Choose what to scan: dependencies, secrets or the running app")
    if active and "web" not in kinds:
        raise AppError(422, "active_needs_web", "An active scan is a scan of the running app")
    if active and not reason.strip():
        raise AppError(422, "reason_required", "Say why an active scan is needed; you authorise it and it is recorded")
    database = current_database(db, project.organization_id)
    if {"dependencies", "secrets"} & set(kinds) and database is None:
        raise AppError(409, "vulnerability_database_missing",
                       "The vulnerability database has not been downloaded yet: an administrator starts it")
    sha, source = qa._build(db, project, change_set_id)
    db.execute(select(Project.id).where(Project.id == project.id).with_for_update())
    number = (db.execute(select(func.max(SecurityScan.number)).where(SecurityScan.project_id == project.id))
              .scalar_one() or 0) + 1
    job = execution.submit(db, organization_id=project.organization_id, project_id=project.id, kind="security.scan",
                           payload={"commit": sha, "kinds": kinds, "active": active}, user_id=user.id)
    scan = SecurityScan(id=uuid7(), organization_id=project.organization_id, project_id=project.id, number=number,
                        status="running", commit_sha=sha, commit_source=source, kinds=kinds, active=active,
                        active_reason=reason.strip()[:1000] if active else "",
                        authorised_by_user_id=user.id if active else None,
                        database=(database.metadata_ if database else {}), execution_job_id=job.id,
                        started_by_user_id=user.id)
    db.add(scan)
    qa._audit(db, project, "qa.security_scan_started", user, {"scan": number, "commit": sha, "kinds": kinds,
                                                              "active": active})
    if active:
        qa._audit(db, project, "qa.active_scan_authorised", user, {"scan": number, "reason": scan.active_reason,
                                                                   "target": "the project's own test preview"})
    db.commit()
    return scan_out(db, scan), scan.id


def _apply(db: Session, project: Project, scan: SecurityScan, found: list[dict[str, Any]],
           scanned: set[tuple[str, str]]) -> dict[str, int]:
    """Upserts the findings; marks those a scan of the same kind no longer sees. Returns how many were new."""
    seen: set[str] = set()
    new = reopened = 0
    number = (db.execute(select(func.max(SecurityFinding.number)).where(SecurityFinding.project_id == project.id))
              .scalar_one() or 0)
    alerts = []
    for f in found:
        if f.get("severity") not in SEVERITY or f.get("category") not in FINDING_CATEGORY:
            continue
        fp = fingerprint(f["tool"], f.get("rule_id", ""), f.get("location", ""))
        if fp in seen:
            continue
        seen.add(fp)
        row = db.execute(select(SecurityFinding).where(SecurityFinding.project_id == project.id,
                                                       SecurityFinding.fingerprint == fp)).scalar_one_or_none()
        if row is None:
            number += 1
            row = SecurityFinding(id=uuid7(), project_id=project.id, number=number, fingerprint=fp, tool=f["tool"],
                                  category=f["category"], rule_id=str(f.get("rule_id") or "")[:120],
                                  title=str(f.get("title") or f.get("rule_id") or "Finding")[:300],
                                  severity=f["severity"], location=str(f.get("location") or "")[:500],
                                  status="open", first_scan_id=scan.id)
            db.add(row)
            new += 1
            if f["severity"] in ("critical", "high"):
                alerts.append(f"SEC-{number}: {row.title}")
        elif row.status == "fixed":
            row.status, row.triage_note = "open", f"Seen again in scan {scan.number}"
            reopened += 1
        row.title = str(f.get("title") or row.title)[:300]
        row.severity = f["severity"]
        row.fixed_version = str(f.get("fixed_version") or "")[:120]
        row.description = str(f.get("description") or "")[:8000]
        row.references = [str(r)[:300] for r in (f.get("references") or [])][:10]
        row.last_scan_id, row.seen_in_latest, row.updated_at = scan.id, True, datetime.now(UTC)
    for row in db.execute(select(SecurityFinding).where(SecurityFinding.project_id == project.id,
                                                        SecurityFinding.tool != "manual")).scalars():
        if (row.tool, row.category) in scanned and row.fingerprint not in seen:
            row.seen_in_latest = False
    if alerts:
        qa._notify(db, project, holders(db, project, qa.QA), f"security_scan:{scan.id}",
                   f"Scan {scan.number} found {len(alerts)} new critical or high finding(s): {alerts[0]}")
    return {"new": new, "reopened": reopened}


def collect_scan(factory: sessionmaker[Session], scan_id: uuid.UUID, finish: Any = None) -> None:
    with factory() as db:
        scan = db.get(SecurityScan, scan_id)
        if scan is None or scan.status != "running":
            return
        job_id = scan.execution_job_id
    job = execution.wait(factory, job_id, SCAN_WAIT)
    with factory() as db:
        scan = db.get(SecurityScan, scan_id)
        project = db.get(Project, scan.project_id)
        result = (job.result if job else None) or {}
        web = result.get("web") or {}
        found = list(result.get("findings") or [])
        if web.get("status") == "completed":
            found += web.get("findings") or []
        scanned = set()
        if job is not None and job.status == "succeeded":
            if "dependencies" in scan.kinds:
                scanned.add(("trivy", "vulnerability"))
            if "secrets" in scan.kinds:
                scanned.add(("trivy", "secret"))
            if web.get("status") == "completed":
                scanned.add(("zap", "web"))
            counts = _apply(db, project, scan, found, scanned)
            scan.status = "completed"
        else:
            counts = {"new": 0, "reopened": 0}
            scan.status = "failed"
            scan.failure = str(result.get("error") or (job.failure if job else "the executor did not answer"))[:500]
        by_severity: dict[str, int] = {}
        for f in found:
            by_severity[f.get("severity", "unknown")] = by_severity.get(f.get("severity", "unknown"), 0) + 1
        scan.summary = {"findings": len(found), "by_severity": by_severity, **counts,
                        "by_tool": {t: sum(1 for f in found if f.get("tool") == t) for t in ("trivy", "zap")}}
        scan.report = {"job_status": job.status if job else "no_answer", "scanners": result.get("scanners"),
                       "web": {k: v for k, v in web.items() if k != "findings"}, "image": job.image if job else "",
                       "limits": job.limits if job else {}}
        if result.get("database"):
            scan.database = result["database"]
        scan.finished_at = datetime.now(UTC)
        qa._audit(db, project, f"qa.security_scan_{scan.status}", None, {
            "scan": scan.number, "commit": scan.commit_sha, "findings": len(found), **counts,
            "database": (scan.database or {}).get("UpdatedAt")})
        publish(db, organization_id=project.organization_id, project_id=project.id, kind="qa.security_scan",
                subject=str(scan.number), actor="platform", data={"status": scan.status})
        if finish:
            finish(db)
        db.commit()


def scan_out(db: Session, scan: SecurityScan) -> dict[str, Any]:
    names = work._names(db, {x for x in (scan.started_by_user_id, scan.authorised_by_user_id) if x})
    return {"id": str(scan.id), "number": scan.number, "status": scan.status, "commit_sha": scan.commit_sha,
            "commit_source": scan.commit_source, "kinds": scan.kinds, "active": scan.active,
            "active_reason": scan.active_reason, "authorised_by": names.get(scan.authorised_by_user_id),
            "started_by": names.get(scan.started_by_user_id), "database": scan.database, "summary": scan.summary,
            "report": scan.report, "failure": scan.failure,
            "started_at": scan.started_at.isoformat() if scan.started_at else None,
            "finished_at": scan.finished_at.isoformat() if scan.finished_at else None}


# Findings -----------------------------------------------------------------------------------------------------------

def finding_out(db: Session, f: SecurityFinding) -> dict[str, Any]:
    names = work._names(db, {f.triaged_by_user_id} if f.triaged_by_user_id else set())
    defect = db.get(work.WorkItem, f.defect_item_id) if f.defect_item_id else None
    return {"id": str(f.id), "key": f"SEC-{f.number}", "tool": f.tool, "category": f.category, "rule_id": f.rule_id,
            "title": f.title, "severity": f.severity, "location": f.location, "fixed_version": f.fixed_version,
            "description": f.description, "references": f.references, "status": f.status,
            "triage_note": f.triage_note, "triaged_by": names.get(f.triaged_by_user_id),
            "defect": defect.key if defect else None, "seen_in_latest": f.seen_in_latest,
            "updated_at": f.updated_at.isoformat() if f.updated_at else None}


def overview(db: Session, user: User, project_id: uuid.UUID) -> dict[str, Any]:
    project, _ = qa._readable(db, user, project_id)
    findings = db.execute(select(SecurityFinding).where(SecurityFinding.project_id == project.id)).scalars().all()
    findings.sort(key=lambda f: (f.status in ("false_positive", "fixed"), RANK.get(f.severity, 9), -f.number))
    scans = db.execute(select(SecurityScan).where(SecurityScan.project_id == project.id)
                       .order_by(SecurityScan.number.desc()).limit(20)).scalars().all()
    database = current_database(db, project.organization_id)
    open_ = [f for f in findings if f.status in ("open", "confirmed")]
    return {"findings": [finding_out(db, f) for f in findings], "scans": [scan_out(db, s) for s in scans],
            "database": _update_out(database),
            "open_by_severity": {s: sum(1 for f in open_ if f.severity == s) for s in SEVERITY},
            "can_scan": user.id in holders(db, project, qa.QA)}


def _finding(db: Session, project: Project, finding_id: uuid.UUID) -> SecurityFinding:
    row = db.get(SecurityFinding, finding_id)
    if row is None or row.project_id != project.id:
        raise not_found()
    return row


def triage(db: Session, user: User, project_id: uuid.UUID, finding_id: uuid.UUID, *, status: str,
           note: str) -> dict[str, Any]:
    project, _ = qa._readable(db, user, project_id)
    qa._require_qa(db, user, project)
    row = _finding(db, project, finding_id)
    if status not in FINDING_STATUS:
        raise AppError(422, "invalid_status", "Unknown status")
    if status in NOTE_NEEDED and not note.strip():
        raise AppError(422, "reason_required", "Say why: a false positive or an accepted risk needs a reason")
    previous = row.status
    row.status, row.triage_note, row.triaged_by_user_id = status, note.strip()[:2000], user.id
    row.updated_at = datetime.now(UTC)
    qa._audit(db, project, "qa.finding_triaged", user, {"finding": f"SEC-{row.number}", "from": previous,
                                                        "to": status, "note": row.triage_note})
    db.commit()
    return finding_out(db, row)


def raise_defect(db: Session, user: User, project_id: uuid.UUID, finding_id: uuid.UUID) -> dict[str, Any]:
    project, _ = qa._readable(db, user, project_id)
    qa._require_qa(db, user, project)
    row = _finding(db, project, finding_id)
    if row.defect_item_id:
        raise AppError(409, "already_raised", "This finding is already on the defect board")
    body = {"actual": f"{row.title} at {row.location}"[:20000], "severity": DEFECT_SEVERITY[row.severity],
            "component": row.category, "steps_to_reproduce": row.description[:20000],
            "expected": f"Fixed{f' (upgrade to {row.fixed_version})' if row.fixed_version else ''}",
            "reported_by": f"security finding SEC-{row.number} ({row.tool} {row.rule_id})"}
    defect = qa._new_defect(db, project, title=f"SEC-{row.number}: {row.title}"[:300], body=body, author=user,
                            source={"finding": row.number})
    row.defect_item_id = defect.item_id
    if row.status == "open":
        row.status = "confirmed"
    qa._audit(db, project, "qa.finding_raised_as_defect", user, {"finding": f"SEC-{row.number}",
                                                                 "defect": str(defect.item_id)})
    db.commit()
    return finding_out(db, row)


def manual_finding(db: Session, user: User, project_id: uuid.UUID, *, title: str, severity: str, category: str,
                   location: str, description: str) -> dict[str, Any]:
    project, _ = qa._readable(db, user, project_id)
    qa._require_qa(db, user, project)
    if severity not in SEVERITY or category not in FINDING_CATEGORY:
        raise AppError(422, "invalid_finding", "Choose a known severity and category")
    if not title.strip():
        raise AppError(422, "title_required", "Give the finding a title")
    db.execute(select(Project.id).where(Project.id == project.id).with_for_update())
    number = (db.execute(select(func.max(SecurityFinding.number)).where(SecurityFinding.project_id == project.id))
              .scalar_one() or 0) + 1
    row = SecurityFinding(id=uuid7(), project_id=project.id, number=number, fingerprint=uuid.uuid4().hex,
                          tool="manual", category=category, rule_id="manual", title=title.strip()[:300],
                          severity=severity, location=location.strip()[:500], description=description[:8000],
                          status="confirmed", created_by_user_id=user.id, triaged_by_user_id=user.id)
    db.add(row)
    qa._audit(db, project, "qa.finding_recorded", user, {"finding": f"SEC-{number}", "severity": severity})
    db.commit()
    return finding_out(db, row)
