"""QA & Security over HTTP: test runs, results and evidence, and the defect board."""

import uuid
from typing import Any

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from app.auth.deps import CsrfCaller, CurrentCaller, DbSession
from app.qa import service

router = APIRouter(prefix="/api/v1/projects/{project_id}/qa", tags=["qa"])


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


@router.get("/runs")
def runs(project_id: uuid.UUID, caller: CurrentCaller, db: DbSession) -> dict:
    return {"items": service.list_runs(db, caller.user, project_id)}


@router.post("/runs", status_code=201)
def start_run(project_id: uuid.UUID, body: RunIn, caller: CsrfCaller, db: DbSession) -> dict:
    return service.start_run(db, caller.user, project_id, title=body.title, suite_id=body.suite_id,
                             case_ids=body.case_ids, change_set_id=body.change_set_id)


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
