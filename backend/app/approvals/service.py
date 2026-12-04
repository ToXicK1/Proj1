"""Human approval engine (APPROVAL_GOVERNANCE.md).

Rules enforced here, inside one locked transaction per decision:
- only a project member with a role named by the policy can decide; non-members get not_found
- a decision binds to one artifact version; a newer version makes older approvals stop counting
- one person fills at most one approval slot per version; sequential steps open in order
- an author cannot approve their own artifact version
- a repeated request with the same idempotency key returns the original result
- reject and request-changes need a comment
- APPROVED, and workflow completion, happen in the same transaction as the approval row
"""

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.approvals.models import DECISIONS, ApprovalDecision, ChangeRequest
from app.approvals.policy import (
    DEFAULT_POLICY,
    Slot,
    is_complete,
    open_slot_for,
    parse_policy,
    satisfied_slots,
    slots_for,
)
from app.artifacts import service as artifacts
from app.artifacts.models import ArtifactVersion
from app.audit.service import append_event, org_chain
from app.auth.models import User
from app.core.db import uuid7
from app.core.errors import AppError, not_found
from app.hooks import service as hooks
from app.projects.models import Project
from app.sensors import service as sensors
from app.workflows.models import StageExecution, WorkflowExecution, WorkflowVersion
from app.workflows.service import (
    approval_roles,
    hook_scope,
    lock_stage,
    project_role,
    stage_rows,
    stage_spec,
    transition_stage,
)
from app.workflows.state_machine import ActorType, StageStatus

MAX_COMMENT = 2000


def client_sign_off(execution: WorkflowExecution, spec: dict) -> bool:
    """D1: this step also needs the client's approval, after the professional's, in this execution."""
    return bool(spec.get("client_approval") and ((execution.config_snapshot or {}).get("facts") or {})
                .get("client_approvals"))


def waiting_for_client(db: Session, execution: WorkflowExecution, stage_key: str) -> bool:
    """D1: the professional has approved the current version and the client's sign-off is the open slot."""
    stage = stage_rows(db, execution.id).get(stage_key)
    if stage is None or stage.status != StageStatus.AWAITING_HUMAN_REVIEW.value:
        return False
    if not client_sign_off(execution, stage_spec(db.get(WorkflowVersion, execution.workflow_version_id), stage_key)):
        return False
    current = _current(db, stage)
    if current is None:
        return False
    slots = _slots(db, execution, stage_key)
    done = satisfied_slots(slots, _approvals_by_slot(db, current[1].id, stage.approval_epoch))
    return slots[0].id in done and slots[-1].id not in done


def _slots(db: Session, execution: WorkflowExecution, stage_key: str) -> list[Slot]:
    version = db.get(WorkflowVersion, execution.workflow_version_id)
    spec = stage_spec(version, stage_key)
    raw = spec.get("approval_policy") or DEFAULT_POLICY
    if client_sign_off(execution, spec) and raw.get("type") == "single" and raw.get("role") != "project_owner":
        raw = {"type": "sequential", "steps": [{"role": raw["role"]}, {"role": "project_owner"}]}
    return slots_for(parse_policy(raw))


def _approvals_by_slot(db: Session, artifact_version_id: uuid.UUID, epoch: int) -> dict[str, set[uuid.UUID]]:
    """Approvals for this version that still count (same approval epoch as the stage)."""
    rows = db.execute(
        select(ApprovalDecision.policy_slot, ApprovalDecision.approver_user_id).where(
            ApprovalDecision.artifact_version_id == artifact_version_id,
            ApprovalDecision.approval_epoch == epoch,
            ApprovalDecision.decision == "APPROVE",
        )
    ).all()
    grouped: dict[str, set[uuid.UUID]] = {}
    for slot, approver in rows:
        grouped.setdefault(slot, set()).add(approver)
    return grouped


def _current(db: Session, stage: StageExecution) -> tuple[Any, ArtifactVersion] | None:
    return artifacts.current_version(db, stage.id)


def _dependents(db: Session, execution: WorkflowExecution, stage_key: str) -> list[str]:
    """Every stage downstream of stage_key, nearest first, without duplicates."""
    version = db.get(WorkflowVersion, execution.workflow_version_id)
    children: dict[str, list[str]] = {s["id"]: [] for s in version.spec_json["stages"]}
    for s in version.spec_json["stages"]:
        for dep in s["depends_on"]:
            children[dep].append(s["id"])
    seen: list[str] = []
    frontier = list(children[stage_key])
    while frontier:
        node = frontier.pop(0)
        if node not in seen:
            seen.append(node)
            frontier.extend(children[node])
    return seen


def _complete_if_done(db: Session, execution: WorkflowExecution) -> None:
    stages = stage_rows(db, execution.id).values()
    if execution.status == "RUNNING" and all(
        s.status in {StageStatus.APPROVED.value, StageStatus.COMPLETED.value, StageStatus.SKIPPED.value}
        for s in stages
    ):
        execution.status = "COMPLETED"
        append_event(
            db,
            chain_key=org_chain(execution.organization_id),
            event_type="workflow.completed",
            actor_type=ActorType.SYSTEM.value,
            organization_id=execution.organization_id,
            project_id=execution.project_id,
            payload={"workflow_execution": execution.id.hex},
        )
        hooks.run_hooks(db, hook_scope(db, execution), "workflow.completed")


def _display_name(db: Session, user_id: uuid.UUID) -> str:
    user = db.get(User, user_id)
    return user.display_name if user else "Unknown"


def submit_decision(
    db: Session,
    user: User,
    *,
    execution_id: uuid.UUID,
    stage_key: str,
    artifact_version_id: uuid.UUID,
    decision: str,
    comment: str,
    idempotency_key: str,
) -> dict[str, Any]:
    if decision not in DECISIONS:
        raise AppError(422, "invalid_decision", "Decision must be APPROVE, REJECT or REQUEST_CHANGES")
    comment = comment.strip()
    if len(comment) > MAX_COMMENT:
        raise AppError(422, "comment_too_long", f"Comment must be at most {MAX_COMMENT} characters")
    try:
        execution, stage = lock_stage(db, execution_id, stage_key)
        role = project_role(db, user, execution.project_id)
        if role is None:
            raise not_found()

        existing = db.execute(
            select(ApprovalDecision).where(
                ApprovalDecision.approver_user_id == user.id,
                ApprovalDecision.idempotency_key == idempotency_key,
            )
        ).scalar_one_or_none()
        if existing is not None:
            if existing.artifact_version_id != artifact_version_id or existing.decision != decision:
                raise AppError(409, "idempotency_conflict", "This key was already used for a different decision")
            db.rollback()
            return review_view(db, user, execution_id, stage_key)

        if stage.status != StageStatus.AWAITING_HUMAN_REVIEW.value:
            raise AppError(409, "not_awaiting_review", "This stage is not waiting for a decision")
        from app.workflows.service import open_escalation

        if open_escalation(db, stage) is not None:
            raise AppError(409, "escalated", "This step is paused by an escalation until a professional resolves it")
        current = _current(db, stage)
        if current is None or current[1].id != artifact_version_id:
            raise AppError(409, "stale_version", "A newer version exists; review the current version")
        _, version = current
        if version.author_user_id == user.id:
            raise AppError(403, "separation_of_duties", "You cannot approve an artifact you authored")
        if decision != "APPROVE" and not comment:
            raise AppError(422, "comment_required", "A comment is required to reject or request changes")

        slots = _slots(db, execution, stage_key)
        approvals = _approvals_by_slot(db, version.id, stage.approval_epoch)
        spec = stage_spec(db.get(WorkflowVersion, execution.workflow_version_id), stage_key)
        scope = hook_scope(db, execution, stage_key)

        if decision == "APPROVE":
            if spec.get("owner_input"):
                from app.portal.supervision import owner_has_answered

                if not owner_has_answered(db, stage):
                    raise AppError(409, "owner_input_required", "Ask the project owner for their input first; "
                                   "the final approval comes after they answer")
            if spec.get("records"):
                from app.work.bridge import is_package_version

                if not is_package_version(db, version):
                    raise AppError(409, "package_required", "This step is approved through its package of "
                                   "confirmed records, in the department's workspace")
            blocked = sensors.blocking(db, stage, spec, version)
            if blocked:
                raise AppError(409, "sensor_blocking", f"Mandatory checks are not satisfied: {', '.join(blocked)}")
            if any(user.id in people for people in approvals.values()):
                raise AppError(409, "already_approved", "You already approved this version")
            project = db.get(Project, execution.project_id)
            slot = next((found for r in approval_roles(db, user, project, role)
                         if (found := open_slot_for(slots, r, approvals, user.id))), None)
            if slot is None:
                raise AppError(403, "approval_not_permitted", "No open approval slot matches your role")
            hooks.enforce(db, scope, "stage.approved", "pre")
            approvals.setdefault(slot.id, set()).add(user.id)
            db.add(_record(execution, stage, version, user, decision, slot.id, comment, idempotency_key, slots,
                           approvals, sensors.summary(db, stage, spec, version)))
            append_event(
                db,
                chain_key=org_chain(execution.organization_id),
                event_type="approval.recorded",
                actor_type=ActorType.HUMAN.value,
                actor_id=str(user.id),
                organization_id=execution.organization_id,
                project_id=execution.project_id,
                payload={"stage": stage_key, "slot": slot.id, "version": version.version_number},
            )
            db.flush()
            if is_complete(slots, approvals):
                transition_stage(db, execution_id=execution.id, stage_key=stage_key, to_status=StageStatus.APPROVED,
                                 actor=ActorType.HUMAN, actor_id=str(user.id), reason="policy satisfied",
                                 approval_satisfied=True, commit=False)
                hooks.enforce(db, scope, "stage.approved", "post")
                hooks.run_hooks(db, scope, "artifact.approved")
                _records_from_deliverable(db, execution, stage, stage_key, spec, version, user)
                _complete_if_done(db, execution)
        else:
            db.add(_record(execution, stage, version, user, decision, None, comment, idempotency_key, slots,
                           approvals, sensors.summary(db, stage, spec, version)))
            if decision == "REJECT":
                transition_stage(db, execution_id=execution.id, stage_key=stage_key, to_status=StageStatus.REJECTED,
                                 actor=ActorType.HUMAN, actor_id=str(user.id), reason=comment[:300], commit=False)
            else:
                db.add(
                    ChangeRequest(
                        id=uuid7(),
                        stage_execution_id=stage.id,
                        artifact_version_id=version.id,
                        author_user_id=user.id,
                        comment=comment,
                        status="open",
                    )
                )
                transition_stage(db, execution_id=execution.id, stage_key=stage_key,
                                 to_status=StageStatus.CHANGES_REQUESTED, actor=ActorType.HUMAN,
                                 actor_id=str(user.id), reason=comment[:300], commit=False)
        db.commit()
    except hooks.HookBlocked as exc:
        db.rollback()
        hooks.persist_blocked(db, exc)
        raise
    except Exception:
        db.rollback()
        raise
    return review_view(db, user, execution_id, stage_key)


def _record(
    execution: WorkflowExecution,
    stage: StageExecution,
    version: ArtifactVersion,
    user: User,
    decision: str,
    slot_id: str | None,
    comment: str,
    idempotency_key: str,
    slots: list[Slot],
    approvals: dict[str, set[uuid.UUID]],
    sensor_summary: list[dict[str, Any]],
) -> ApprovalDecision:
    return ApprovalDecision(
        id=uuid7(),
        organization_id=execution.organization_id,
        project_id=execution.project_id,
        stage_execution_id=stage.id,
        artifact_version_id=version.id,
        approval_epoch=stage.approval_epoch,
        approver_user_id=user.id,
        approver_type="human",
        decision=decision,
        policy_slot=slot_id,
        comment=comment,
        idempotency_key=idempotency_key,
        content_sha256=version.content_sha256,
        validation_snapshot={
            "version_number": version.version_number,
            "satisfied_slots": sorted(satisfied_slots(slots, approvals)),
            "sensors": [{"sensor": s["sensor"], "mandatory": s["mandatory"], "status": s["status"],
                         "risk_accepted": s["risk_accepted"]} for s in sensor_summary],
        },
    )


def record_upstream_change(
    db: Session,
    *,
    execution_id: uuid.UUID,
    stage_key: str,
    content: dict[str, Any],
    author_user_id: uuid.UUID | None = None,
) -> None:
    """A new version of an APPROVED stage's artifact invalidates that approval and any approved
    downstream stage. The approvals of the old version stop counting, because the stage now
    judges a newer version."""
    try:
        execution, stage = lock_stage(db, execution_id, stage_key)
        if stage.status != StageStatus.APPROVED.value:
            raise AppError(409, "not_approved", "Only an approved stage can be changed upstream")
        artifacts.create_version(
            db,
            project_id=execution.project_id,
            stage_execution_id=stage.id,
            kind=stage_key,
            content=content,
            author_user_id=author_user_id,
        )
        hooks.run_hooks(db, hook_scope(db, execution, stage_key), "artifact.versioned")
        transition_stage(db, execution_id=execution_id, stage_key=stage_key, to_status=StageStatus.AWAITING_HUMAN_REVIEW,
                         actor=ActorType.SYSTEM, reason="upstream artifact changed", commit=False)
        stage.approval_epoch += 1  # approvals of the previous epoch stop counting
        stages = stage_rows(db, execution.id)
        for key in _dependents(db, execution, stage_key):
            if stages[key].status == StageStatus.APPROVED.value:
                transition_stage(db, execution_id=execution_id, stage_key=key,
                                 to_status=StageStatus.AWAITING_HUMAN_REVIEW, actor=ActorType.SYSTEM,
                                 reason=f"upstream stage '{stage_key}' changed", commit=False)
                stages[key].approval_epoch += 1
        if execution.status == "COMPLETED":
            execution.status = "RUNNING"
            append_event(db, chain_key=org_chain(execution.organization_id), event_type="workflow.reopened",
                         actor_type=ActorType.SYSTEM.value, organization_id=execution.organization_id,
                         project_id=execution.project_id, payload={"workflow_execution": execution.id.hex})
        db.commit()
    except Exception:
        db.rollback()
        raise


def review_view(db: Session, user: User, execution_id: uuid.UUID, stage_key: str) -> dict[str, Any]:
    execution = db.get(WorkflowExecution, execution_id)
    role = project_role(db, user, execution.project_id) if execution else None
    if execution is None or role is None:
        raise not_found()
    stage = stage_rows(db, execution_id).get(stage_key)
    if stage is None:
        raise not_found()
    spec = stage_spec(db.get(WorkflowVersion, execution.workflow_version_id), stage_key)
    slots = _slots(db, execution, stage_key)

    current = _current(db, stage)
    artifact_block = None
    approvals: dict[str, set[uuid.UUID]] = {}
    decisions: list[dict[str, Any]] = []
    change_requests: list[dict[str, Any]] = []
    if current is not None:
        artifact, version = current
        approvals = _approvals_by_slot(db, version.id, stage.approval_epoch)
        artifact_block = {
            "kind": artifact.kind,
            "version_id": str(version.id),
            "version_number": version.version_number,
            "content": version.content_json,
            "content_sha256": version.content_sha256,
        }
        rows = db.execute(
            select(ApprovalDecision).where(
                ApprovalDecision.artifact_version_id == version.id,
                ApprovalDecision.approval_epoch == stage.approval_epoch,
            )
            .order_by(ApprovalDecision.decided_at)
        ).scalars()
        decisions = [
            {"decision": d.decision, "approver": _display_name(db, d.approver_user_id), "comment": d.comment,
             "decided_at": d.decided_at.isoformat(), "policy_slot": d.policy_slot}
            for d in rows
        ]
        crs = db.execute(
            select(ChangeRequest).where(ChangeRequest.stage_execution_id == stage.id)
            .order_by(ChangeRequest.created_at)
        ).scalars()
        change_requests = [
            {"comment": c.comment, "status": c.status, "author": _display_name(db, c.author_user_id)}
            for c in crs
        ]

    reviews: list[dict[str, Any]] = []
    if current is not None:
        from app.agents.models import ReviewRecord

        for rec in db.execute(select(ReviewRecord).where(
                ReviewRecord.stage_execution_id == stage.id,
                ReviewRecord.artifact_version_id == current[1].id)).scalars():
            reviews.append({"verdict": rec.verdict, "findings": rec.findings,
                            "reviewed_at": rec.created_at.isoformat()})
    done = satisfied_slots(slots, approvals)
    sensor_results = sensors.summary(db, stage, spec, current[1]) if current is not None else []
    can_decide = False
    if current is not None and stage.status == StageStatus.AWAITING_HUMAN_REVIEW.value:
        roles = approval_roles(db, user, db.get(Project, execution.project_id), role)
        can_decide = any(open_slot_for(slots, r, approvals, user.id) for r in roles) and (
            current[1].author_user_id != user.id
        ) and not any(s["blocking"] for s in sensor_results)

    return {
        "stage": {
            "key": stage_key,
            "name": spec["name"],
            "status": stage.status,
            "version": stage.version,
            "rework_count": stage.rework_count,
        },
        "artifact": artifact_block,
        "policy": {
            "slots": [
                {
                    "id": s.id,
                    "roles": sorted(s.roles),
                    "required": s.required,
                    "satisfied": s.id in done,
                    "approvals": len(approvals.get(s.id, set())),
                }
                for s in slots
            ]
        },
        "decisions": decisions,
        "reviews": reviews,
        "sensors": sensor_results,
        "change_requests": change_requests,
        "can_decide": can_decide,
        "your_role": role,
    }



def _records_from_deliverable(db: Session, execution: Any, stage: Any, stage_key: str, spec: dict, version: Any,
                              user: Any) -> None:
    """A standard step's approved deliverable becomes workspace records (RD-36). It never blocks the approval: if
    the records cannot be written, the approval stands and the failure is noted for the team."""
    from app.work import from_deliverables

    try:
        with db.begin_nested():
            from_deliverables.on_approved(db, project=db.get(Project, execution.project_id), stage_execution_id=stage.id,
                                          workflow_execution_id=execution.id, stage_key=stage_key, spec=spec or {},
                                          version=version, approver=user)
    except Exception as exc:  # noqa: BLE001  the approval is the decision; the records are a view of it
        append_event(db, chain_key=org_chain(execution.organization_id),
                     event_type="work.records_from_deliverable_failed", actor_type=ActorType.SYSTEM.value,
                     organization_id=execution.organization_id, project_id=execution.project_id,
                     payload={"stage": stage_key, "error": type(exc).__name__})
