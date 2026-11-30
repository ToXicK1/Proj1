"""Project standards over HTTP. Administrators upload, review and approve; the team reads its areas."""

import uuid

from fastapi import APIRouter, BackgroundTasks, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from app.auth.deps import CsrfCaller, CurrentCaller, DbSession
from app.jobs.api import queue
from app.standards import service

router = APIRouter(prefix="/api/v1/projects/{project_id}/standards", tags=["standards"])


class RuleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(default="", max_length=120)
    rule: str = Field(min_length=1, max_length=1500)
    kind: str = Field(default="mandatory", pattern="^(mandatory|recommended)$")


class RulesIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rules: list[RuleIn] = Field(max_length=service.MAX_RULES)


@router.get("")
def overview(project_id: uuid.UUID, caller: CurrentCaller, db: DbSession) -> dict:
    return service.overview(db, caller.user, project_id)


@router.post("", status_code=201)
async def upload(project_id: uuid.UUID, request: Request, tasks: BackgroundTasks, caller: CsrfCaller, db: DbSession,
                 area: str = Query(max_length=32), filename: str = Query(min_length=1, max_length=255)) -> dict:
    """The file is the request body; its name is the `filename` query parameter."""
    data = await request.body()
    row = service.upload(db, request.app.state.settings, caller.user, project_id, area=area, filename=filename,
                         data=data, transport=request.app.state.storage_transport)
    out = service.standard_out(row)
    queue(request, tasks, db, "standards.read", {"standard_id": str(row.id)}, dedupe_key=f"standards:{row.id}",
          project_id=project_id)
    return out


@router.get("/{standard_id}")
def document(project_id: uuid.UUID, standard_id: uuid.UUID, caller: CurrentCaller, db: DbSession) -> dict:
    return service.standard_out(service.document(db, caller.user, project_id, standard_id), full=True)


@router.put("/{standard_id}/rules")
def set_rules(project_id: uuid.UUID, standard_id: uuid.UUID, body: RulesIn, caller: CsrfCaller, db: DbSession) -> dict:
    return service.standard_out(service.set_rules(db, caller.user, project_id, standard_id,
                                                  [r.model_dump() for r in body.rules]))


@router.post("/{standard_id}/approve")
def approve(project_id: uuid.UUID, standard_id: uuid.UUID, caller: CsrfCaller, db: DbSession) -> dict:
    return service.standard_out(service.approve(db, caller.user, project_id, standard_id))
