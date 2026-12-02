"""QA & Security over HTTP: test runs, results and evidence, and the defect board."""

import uuid
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from app.auth.deps import CsrfCaller, CurrentCaller, DbSession
from app.jobs.api import queue
from app.qa import automation, generation, review, security, service, signoff, uat, workbench

router = APIRouter(prefix="/api/v1/projects/{project_id}/qa", tags=["qa"])
# The client's side of acceptance testing, under the portal (Phase 3d).
portal_router = APIRouter(prefix="/api/v1/portal/projects/{project_id}/uat", tags=["qa"])


class RunIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(default="", max_length=200)
    suite_id: uuid.UUID | None = None
    case_ids: list[uuid.UUID] = Field(default_factory=list, max_length=service.MAX_CASES)
    change_set_id: uuid.UUID | None = None


class StepIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    actual: str = Field(default="", max_length=4000)
    status: str = Field(pattern="^(passed|failed|blocked|not_run)$")


class ResultIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: str = Field(pattern="^(not_run|passed|failed|blocked|skipped)$")
    steps: list[StepIn] = Field(default_factory=list, max_length=100)
    notes: str = Field(default="", max_length=8000)


class DefectIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=300)
    body: dict[str, Any]
    from_result_id: uuid.UUID | None = None


class MoveIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    to: str = Field(max_length=24)
    note: str = Field(default="", max_length=2000)
    assignee: uuid.UUID | None = None
    change_set_id: uuid.UUID | None = None
    result_id: uuid.UUID | None = None


class GenerateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    package_id: uuid.UUID | None = None  # the approved BRD version; the latest when left out
    requirement_ids: list[uuid.UUID] = Field(default_factory=list, max_length=200)  # none: all of them
    categories: list[str] = Field(default_factory=list, max_length=5)


class ReviseIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    comment: str = Field(min_length=1, max_length=2000)


class ApproveIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    case_ids: list[uuid.UUID] = Field(min_length=1, max_length=200)
    note: str = Field(default="", max_length=2000)


class RejectIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(min_length=1, max_length=500)


class ProposeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    requirement_id: uuid.UUID
    title: str = Field(min_length=1, max_length=300)
    body: dict[str, Any]


def _queue_generation(request: Request, tasks: BackgroundTasks, db: DbSession, project_id: uuid.UUID, row) -> dict:
    queue(request, tasks, db, "qa.generate_cases", {"generation_id": str(row.id)},
          dedupe_key=f"qa-generation:{row.id}", project_id=project_id)
    return generation.generation_out(db, row)


class ScanIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kinds: list[str] = Field(min_length=1, max_length=3)
    active: bool = False
    reason: str = Field(default="", max_length=1000)  # required for an active scan: you authorise it, recorded
    change_set_id: uuid.UUID | None = None


class TriageIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: str = Field(max_length=16)
    note: str = Field(default="", max_length=2000)


class FindingIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=300)
    severity: str = Field(max_length=16)
    category: str = Field(default="other", max_length=16)
    location: str = Field(default="", max_length=500)
    description: str = Field(default="", max_length=8000)


class SignOffIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    change_set_id: uuid.UUID | None = None


class DecisionOnSignOff(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: str = Field(pattern="^(approve|reject)$")
    note: str = Field(default="", max_length=2000)


class UatIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(default="", max_length=200)
    case_ids: list[uuid.UUID] = Field(default_factory=list, max_length=200)
    suite_id: uuid.UUID | None = None
    change_set_id: uuid.UUID | None = None
    hours: int = Field(default=2, ge=1, le=4)


class UatAnswerIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    accepted: bool
    comment: str = Field(default="", max_length=4000)
    report_problem: bool = False


@router.post("/uat", status_code=202)
def start_uat(project_id: uuid.UUID, body: UatIn, request: Request, tasks: BackgroundTasks, caller: CsrfCaller,
              db: DbSession) -> dict:
    """QA opens acceptance testing: the client's scenarios and a temporary preview of the app."""
    out, preview_id = uat.start(db, request.app.state.settings, caller.user, project_id, title=body.title,
                                case_ids=body.case_ids, suite_id=body.suite_id, change_set_id=body.change_set_id,
                                hours=body.hours)
    queue(request, tasks, db, "qa.uat_start", {"preview_id": str(preview_id)}, dedupe_key=f"qa-uat:{preview_id}",
          project_id=project_id)
    return out


@router.get("/uat/{run_id}")
def uat_view(project_id: uuid.UUID, run_id: uuid.UUID, request: Request, caller: CurrentCaller,
             db: DbSession) -> dict:
    project, _ = service._readable(db, caller.user, project_id)
    return uat.run_view(db, request.app.state.settings, service._run(db, project, run_id))


@router.post("/uat/{run_id}/stop")
def stop_uat(project_id: uuid.UUID, run_id: uuid.UUID, caller: CsrfCaller, db: DbSession) -> dict:
    return uat.stop(db, caller.user, project_id, run_id)


@portal_router.get("")
def client_uat(project_id: uuid.UUID, request: Request, caller: CurrentCaller, db: DbSession) -> dict:
    return uat.client_view(db, request.app.state.settings, caller.user, project_id)


@portal_router.put("/{run_id}/scenarios/{result_id}")
def client_answer(project_id: uuid.UUID, run_id: uuid.UUID, result_id: uuid.UUID, body: UatAnswerIn,
                  request: Request, caller: CsrfCaller, db: DbSession) -> dict:
    """The client accepts or does not accept one scenario: input, not an approval."""
    return uat.answer(db, request.app.state.settings, caller.user, project_id, run_id, result_id,
                      accepted=body.accepted, comment=body.comment, report_problem=body.report_problem)


@router.get("/report")
def quality_report(project_id: uuid.UUID, caller: CurrentCaller, db: DbSession,
                   change_set_id: uuid.UUID | None = None) -> dict:
    """The quality report as it stands now for the build (not frozen)."""
    return signoff.current_report(db, caller.user, project_id, change_set_id)


@router.get("/signoffs")
def signoffs(project_id: uuid.UUID, caller: CurrentCaller, db: DbSession) -> dict:
    return signoff.listing(db, caller.user, project_id)


@router.post("/signoffs", status_code=202)
def prepare_signoff(project_id: uuid.UUID, body: SignOffIn, request: Request, tasks: BackgroundTasks,
                    caller: CsrfCaller, db: DbSession) -> dict:
    """The report is frozen and the AI's advisory review queued; a QA professional then decides."""
    out, signoff_id = signoff.prepare(db, caller.user, project_id, change_set_id=body.change_set_id)
    queue(request, tasks, db, "qa.signoff_review", {"signoff_id": str(signoff_id)},
          dedupe_key=f"qa-signoff:{signoff_id}", project_id=project_id)
    return out


@router.post("/signoffs/{signoff_id}/decision")
def decide_signoff(project_id: uuid.UUID, signoff_id: uuid.UUID, body: DecisionOnSignOff, caller: CsrfCaller,
                   db: DbSession) -> dict:
    return signoff.decide(db, caller.user, project_id, signoff_id, decision=body.decision, note=body.note)


@router.get("/security")
def security_overview(project_id: uuid.UUID, caller: CurrentCaller, db: DbSession) -> dict:
    return security.overview(db, caller.user, project_id)


@router.post("/security/scans", status_code=202)
def start_scan(project_id: uuid.UUID, body: ScanIn, request: Request, tasks: BackgroundTasks, caller: CsrfCaller,
               db: DbSession) -> dict:
    """QA scans a commit: dependencies and secrets (Trivy, offline), the running app (ZAP on a private network)."""
    out, scan_id = security.start_scan(db, caller.user, project_id, kinds=body.kinds, active=body.active,
                                       reason=body.reason, change_set_id=body.change_set_id)
    queue(request, tasks, db, "qa.collect_scan", {"scan_id": str(scan_id)}, dedupe_key=f"qa-scan:{scan_id}",
          project_id=project_id)
    return out


@router.post("/security/findings", status_code=201)
def record_finding(project_id: uuid.UUID, body: FindingIn, caller: CsrfCaller, db: DbSession) -> dict:
    return security.manual_finding(db, caller.user, project_id, title=body.title, severity=body.severity,
                                   category=body.category, location=body.location, description=body.description)


@router.post("/security/findings/{finding_id}/triage")
def triage_finding(project_id: uuid.UUID, finding_id: uuid.UUID, body: TriageIn, caller: CsrfCaller,
                   db: DbSession) -> dict:
    return security.triage(db, caller.user, project_id, finding_id, status=body.status, note=body.note)


@router.post("/security/findings/{finding_id}/defect", status_code=201)
def finding_defect(project_id: uuid.UUID, finding_id: uuid.UUID, caller: CsrfCaller, db: DbSession) -> dict:
    return security.raise_defect(db, caller.user, project_id, finding_id)


@router.get("/security/database")
def vulnerability_database(project_id: uuid.UUID, caller: CurrentCaller, db: DbSession) -> dict:
    return security.database_status(db, caller.user, project_id)


@router.post("/security/database", status_code=202)
def update_database(project_id: uuid.UUID, request: Request, tasks: BackgroundTasks, caller: CsrfCaller,
                    db: DbSession) -> dict:
    """An administrator downloads the vulnerability database: the only security job with internet access."""
    out, update_id = security.request_database_update(db, caller.user, project_id)
    queue(request, tasks, db, "qa.collect_vulndb", {"update_id": str(update_id)}, dedupe_key=f"qa-vulndb:{update_id}",
          project_id=project_id)
    return out


@router.get("/generations")
def generations(project_id: uuid.UUID, caller: CurrentCaller, db: DbSession) -> dict:
    return generation.listing(db, caller.user, project_id)


@router.post("/generations", status_code=202)
def generate(project_id: uuid.UUID, body: GenerateIn, request: Request, tasks: BackgroundTasks, caller: CsrfCaller,
             db: DbSession) -> dict:
    """QA asks the Test Case Generation agent to analyse an approved BRD version and draft cases."""
    row = generation.request(db, caller.user, project_id, package_id=body.package_id,
                             requirement_ids=body.requirement_ids, categories=body.categories)
    return _queue_generation(request, tasks, db, project_id, row)


@router.get("/generations/{generation_id}")
def generation_detail(project_id: uuid.UUID, generation_id: uuid.UUID, caller: CurrentCaller, db: DbSession) -> dict:
    return generation.get(db, caller.user, project_id, generation_id)


@router.post("/cases/{case_id}/revise", status_code=202)
def revise(project_id: uuid.UUID, case_id: uuid.UUID, body: ReviseIn, request: Request, tasks: BackgroundTasks,
           caller: CsrfCaller, db: DbSession) -> dict:
    """QA asks the agent to redraft a case with a comment; the redraft is a new draft beside the old case."""
    row = generation.revise(db, caller.user, project_id, case_id, body.comment)
    return _queue_generation(request, tasks, db, project_id, row)


@router.post("/cases/approve")
def approve_cases(project_id: uuid.UUID, body: ApproveIn, caller: CsrfCaller, db: DbSession) -> dict:
    return review.approve(db, caller.user, project_id, body.case_ids, body.note)


@router.post("/cases/{case_id}/reject")
def reject_case(project_id: uuid.UUID, case_id: uuid.UUID, body: RejectIn, caller: CsrfCaller, db: DbSession) -> dict:
    return review.reject(db, caller.user, project_id, case_id, body.reason)


@router.get("/cases/proposals")
def ba_view(project_id: uuid.UUID, caller: CurrentCaller, db: DbSession) -> dict:
    return review.ba_view(db, caller.user, project_id)


@router.post("/cases/proposals", status_code=201)
def propose_case(project_id: uuid.UUID, body: ProposeIn, caller: CsrfCaller, db: DbSession) -> dict:
    """A Business Analyst suggests a test scenario; QA decides."""
    return review.propose(db, caller.user, project_id, requirement_id=body.requirement_id, title=body.title,
                          body=body.body)


@router.get("/workbench/dashboard")
def dashboard(project_id: uuid.UUID, caller: CurrentCaller, db: DbSession) -> dict:
    return workbench.dashboard(db, caller.user, project_id)


@router.get("/workbench/library")
def library(project_id: uuid.UUID, caller: CurrentCaller, db: DbSession) -> dict:
    return workbench.library(db, caller.user, project_id)


@router.get("/runs")
def runs(project_id: uuid.UUID, caller: CurrentCaller, db: DbSession) -> dict:
    return {"items": service.list_runs(db, caller.user, project_id)}


@router.post("/runs", status_code=201)
def start_run(project_id: uuid.UUID, body: RunIn, caller: CsrfCaller, db: DbSession) -> dict:
    return service.start_run(db, caller.user, project_id, title=body.title, suite_id=body.suite_id,
                             case_ids=body.case_ids, change_set_id=body.change_set_id)


class AutomatedIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(default="", max_length=200)
    suites: list[str] = Field(default_factory=list, max_length=4)
    change_set_id: uuid.UUID | None = None


class FetchIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(min_length=1, max_length=1000)
    change_set_id: uuid.UUID | None = None


class DecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    approve: bool
    note: str = Field(default="", max_length=1000)


@router.post("/runs/automated", status_code=201)
def start_automated(project_id: uuid.UUID, body: AutomatedIn, request: Request, tasks: BackgroundTasks,
                    caller: CsrfCaller, db: DbSession) -> dict:
    """The executor runs the project's suites against a preview of the app; the worker records the reports."""
    out, run_id = automation.start(db, caller.user, project_id, title=body.title, suites=body.suites,
                                   change_set_id=body.change_set_id)
    queue(request, tasks, db, "qa.collect_run", {"run_id": str(run_id)}, dedupe_key=f"qa-run:{run_id}",
          project_id=project_id)
    return out


@router.get("/dependencies")
def fetches(project_id: uuid.UUID, caller: CurrentCaller, db: DbSession) -> dict:
    return automation.list_fetches(db, caller.user, project_id)


@router.post("/dependencies", status_code=201)
def request_fetch(project_id: uuid.UUID, body: FetchIn, caller: CsrfCaller, db: DbSession) -> dict:
    return automation.request_fetch(db, caller.user, project_id, reason=body.reason,
                                    change_set_id=body.change_set_id)


@router.post("/dependencies/{fetch_id}/decision")
def decide_fetch(project_id: uuid.UUID, fetch_id: uuid.UUID, body: DecisionIn, request: Request,
                 tasks: BackgroundTasks, caller: CsrfCaller, db: DbSession) -> dict:
    """An administrator approves (the one job with internet access then runs) or declines."""
    out, queued = automation.decide_fetch(db, caller.user, project_id, fetch_id, approve=body.approve,
                                          note=body.note)
    if queued:
        queue(request, tasks, db, "qa.collect_fetch", {"fetch_id": str(queued)}, dedupe_key=f"qa-fetch:{queued}",
              project_id=project_id)
    return out


@router.get("/runs/{run_id}")
def get_run(project_id: uuid.UUID, run_id: uuid.UUID, caller: CurrentCaller, db: DbSession) -> dict:
    return service.get_run(db, caller.user, project_id, run_id)


@router.put("/runs/{run_id}/results/{result_id}")
def record(project_id: uuid.UUID, run_id: uuid.UUID, result_id: uuid.UUID, body: ResultIn, caller: CsrfCaller,
           db: DbSession) -> dict:
    return service.record_result(db, caller.user, project_id, run_id, result_id, status=body.status,
                                 steps=[s.model_dump() for s in body.steps], notes=body.notes)


@router.post("/runs/{run_id}/results/{result_id}/evidence", status_code=201)
async def add_evidence(project_id: uuid.UUID, run_id: uuid.UUID, result_id: uuid.UUID, request: Request,
                       caller: CsrfCaller, db: DbSession,
                       filename: str = Query(min_length=1, max_length=255)) -> dict:
    """The file is the request body (Content-Type: its type); its name is the `filename` query parameter."""
    data = await request.body()
    return service.add_evidence(db, request.app.state.settings, caller.user, project_id, run_id, result_id,
                                filename=filename, content_type=request.headers.get("content-type", ""), data=data,
                                transport=request.app.state.storage_transport)


@router.get("/evidence/{evidence_id}")
def get_evidence(project_id: uuid.UUID, evidence_id: uuid.UUID, request: Request, caller: CurrentCaller,
                 db: DbSession) -> Response:
    row, data = service.evidence(db, request.app.state.settings, caller.user, project_id, evidence_id,
                                 transport=request.app.state.storage_transport)
    return Response(content=data, media_type=row.content_type, headers={
        "Content-Disposition": f'attachment; filename="{row.filename}"', "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, no-store"})


@router.post("/runs/{run_id}/complete")
def complete(project_id: uuid.UUID, run_id: uuid.UUID, caller: CsrfCaller, db: DbSession) -> dict:
    return service.finish_run(db, caller.user, project_id, run_id)


@router.post("/runs/{run_id}/abort")
def abort(project_id: uuid.UUID, run_id: uuid.UUID, caller: CsrfCaller, db: DbSession) -> dict:
    return service.finish_run(db, caller.user, project_id, run_id, abort=True)


@router.get("/defects")
def board(project_id: uuid.UUID, caller: CurrentCaller, db: DbSession, mine: bool = False) -> dict:
    return service.board(db, caller.user, project_id, mine=mine)


@router.post("/defects", status_code=201)
def report(project_id: uuid.UUID, body: DefectIn, caller: CsrfCaller, db: DbSession) -> dict:
    return service.create_defect(db, caller.user, project_id, title=body.title, body=body.body,
                                 from_result_id=body.from_result_id)


@router.get("/defects/{item_id}")
def defect(project_id: uuid.UUID, item_id: uuid.UUID, caller: CurrentCaller, db: DbSession) -> dict:
    return service.get_defect(db, caller.user, project_id, item_id)


@router.post("/defects/{item_id}/move")
def move(project_id: uuid.UUID, item_id: uuid.UUID, body: MoveIn, caller: CsrfCaller, db: DbSession) -> dict:
    return service.move(db, caller.user, project_id, item_id, to=body.to, note=body.note, assignee=body.assignee,
                        change_set_id=body.change_set_id, result_id=body.result_id)
