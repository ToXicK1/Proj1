"""Approved standard-lifecycle deliverables become workspace records (RD-36).

The standard lifecycles (MVP, feature, PoC...) end each AI step in one JSON deliverable that a professional approves
as a whole. Department lifecycles instead propose records one by one (app.work.bridge). Without this module the
workspaces' record screens (Requirements, User Stories, Risks, Screens, Database Design...) stay empty on every
standard project, and no BRD/SRS is drafted.

When a standard step is approved:
- each mapped output list becomes records of the kind's department, written by the step's agent
  (`ai_suggestion`), sourced to the exact artifact version that was approved;
- the records are approved by the step's own decision: one package per department is written as decided by the
  approver, holding the department's approved records. No new approval is invented and nothing is approved that the
  person did not approve; a record a person edits later goes back to draft and needs a package of its own;
- on a later approval of the same step its unedited records are replaced, and records a person edited are kept;
- when Business Analyst records changed, the BRD and SRS drafts are (re)assembled from the approved records
  (app.work.documents): drafts, which the BA confirms or edits and submits for approval.

Only deterministic reshaping happens here: no model is called, and entries that cannot be read are skipped and
counted, never guessed.
"""

import hashlib
import json
import re
import sys
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from itertools import pairwise
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.activity import service as activity
from app.artifacts.models import ArtifactVersion
from app.auth.models import User
from app.core.db import uuid7
from app.core.errors import AppError
from app.projects.models import Project
from app.work import data_model, layouts
from app.work import service as work
from app.work.kinds import KINDS, InvalidBody, validate
from app.work.models import WorkItem, WorkItemVersion, WorkPackage

BA = "business_analyst"
SA = "solution_architect"
UX = "ui_ux_designer"
MAX_PER_KEY = 40
Entry = dict[str, Any]
Built = tuple[str, dict[str, Any]] | None

# Reading the AI's output ----------------------------------------------------------------------------------------


def _clean(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text)).strip().strip("-•*").strip() if text is not None else ""


def _lower(d: dict) -> dict:
    return {str(k).strip().lower(): v for k, v in d.items()}


def _split(text: str) -> list[str]:
    """A string the AI wrote instead of a list: one item per line or bullet; a run of questions is split too."""
    lines = [_clean(x) for x in re.split(r"\n+|(?:^|\s)[-•*]\s+|;\s+(?=[A-Za-z])", text) if _clean(x)]
    out: list[str] = []
    for line in lines:
        questions = [q.strip() for q in re.findall(r"[^?]+\?", line)]
        out += questions if len(questions) > 1 and "".join(questions).replace(" ", "") == line.replace(" ", "") \
            else [line]
    return out


def entries(value: Any) -> list[Entry]:
    """Any shape the AI chose (text, a list of text or objects, an object of objects) as a list of entries."""
    if isinstance(value, str):
        return [{"text": s} for s in _split(value)]
    if isinstance(value, list):
        out: list[Entry] = []
        for x in value:
            if isinstance(x, str) and _clean(x):
                out.append({"text": _clean(x)})
            elif isinstance(x, dict):
                out.append(_lower(x))
        return out
    if isinstance(value, dict):
        inner = [v for v in value.values() if isinstance(v, list) and v and all(isinstance(x, dict) for x in v)]
        if len(value) == 1 and inner:  # {"entities": [...]}
            return entries(inner[0])
        out = []
        for name, v in value.items():
            if isinstance(v, dict):
                out.append({"name": str(name), **_lower(v)})
            elif isinstance(v, list):
                out.append({"name": str(name), "text": "; ".join(_clean(x) for x in v if isinstance(x, str))})
            elif _clean(v):
                out.append({"name": str(name), "text": _clean(v)})
        return out
    return []


def _text(e: Entry, *keys: str) -> str:
    for k in keys or ("description", "text", "requirement", "statement", "summary", "details", "purpose"):
        v = e.get(k)
        if isinstance(v, str) and _clean(v):
            return _clean(v)
    return ""


def _name(e: Entry) -> str:
    v = e.get("name") or e.get("title")
    return _clean(v).replace("_", " ")[:300] if isinstance(v, str) else ""


def _short(text: str, limit: int = 120) -> str:
    text = _clean(text)
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0]
    return cut.rstrip(",;:") + "…"


def _strings(v: Any) -> list[str]:
    if isinstance(v, str):
        return _split(v)
    return [_clean(x) for x in v if isinstance(x, str) and _clean(x)] if isinstance(v, list) else []


def _choice(text: str, options: dict[str, tuple[str, ...]], default: str | None) -> str | None:
    low = text.lower()
    return next((key for key, words in options.items() if any(w in low for w in words)), default)


# Builders: one entry -> (title, body) of a record kind, or None when it cannot be read -------------------------

def requirement(kind: str) -> Callable[[Entry], Built]:
    def build(e: Entry) -> Built:
        text = _text(e)
        if not text:
            return None
        body: dict[str, Any] = {"description": text, "type": kind}
        if isinstance(e.get("priority"), str):
            body["priority"] = e["priority"]
        if _strings(e.get("acceptance_criteria")):
            body["acceptance_criteria"] = _strings(e["acceptance_criteria"])
        return _name(e) or _short(text), body
    return build


def assumption(e: Entry) -> Built:
    text = _text(e)
    return (_name(e) or _short(text), {"description": text}) if text else None


def risk(e: Entry) -> Built:
    text = _text(e, "description", "text", "risk", "summary")
    if not text:
        return None
    body: dict[str, Any] = {"description": text}
    for k in ("likelihood", "impact", "mitigation"):
        if isinstance(e.get(k), str) and _clean(e[k]):
            body[k] = _clean(e[k]).lower() if k != "mitigation" else _clean(e[k])
    return _name(e) or _short(text), body


def question(e: Entry) -> Built:
    text = _text(e, "question", "text", "description")
    return (_short(text, 300), {"question": text}) if text else None


STORY = re.compile(r"^as\s+(?:an?|the)\s+(?P<role>.+?),?\s+i\s+(?:want|need|would like)(?:\s+to)?\s+(?P<want>.+?)"
                   r"(?:,?\s+so\s+that\s+(?P<so_that>.+?))?\.?$", re.IGNORECASE)


def story(e: Entry) -> Built:
    text = _text(e, "story", "user_story", "text", "description")
    found = STORY.match(text) if text else None
    if found:
        body: dict[str, Any] = {"role": found["role"], "want": found["want"]}
        if found["so_that"]:
            body["so_that"] = found["so_that"]
    elif _text(e, "role") and _text(e, "want", "goal"):
        body = {"role": _text(e, "role"), "want": _text(e, "want", "goal")}
        if _text(e, "so_that", "benefit"):
            body["so_that"] = _text(e, "so_that", "benefit")
        text = f"As a {body['role']}, I want {body['want']}"
    else:
        return None
    if _strings(e.get("acceptance_criteria")):
        body["acceptance_criteria"] = _strings(e["acceptance_criteria"])
    return _short(text, 300), body


def persona(e: Entry) -> Built:
    name, text = _name(e), _text(e)
    return (name, {"description": text}) if name and text else None


def stakeholder(e: Entry) -> Built:
    text = _text(e, "description", "text", "role")
    if not text:
        return None
    label, sep, rest = text.partition(":")
    if sep and rest.strip() and len(label) < 40:
        return _short(rest), {"role": label.strip(), "interests": rest.strip()}
    return _name(e) or _short(text), {"role": _text(e, "role") or "Target user", "interests": text}


def screen(e: Entry) -> Built:
    name, text = _name(e), _text(e, "description", "purpose", "text")
    if not name or not text:
        return None
    body: dict[str, Any] = {"purpose": text}
    layout = layouts.from_mockup(e.get("mockup") or e.get("layout") or e.get("elements"))
    if layout is not None and not layouts.problems(layout):
        body["layout"] = layout
    if _strings(e.get("states")):
        body["states"] = _strings(e["states"])
    return name, body


def entity(e: Entry) -> Built:
    name = _name(e)
    attributes = data_model.normalise(e.get("attributes"))
    if not name or not isinstance(attributes, list) or data_model.problems(attributes):
        return None
    return name, {"description": _text(e) or f"The {name} data of the functional design.", "attributes": attributes}


def driver(kind: str, label: str = "") -> Callable[[Entry], Built]:
    def build(e: Entry) -> Built:
        text = _text(e)
        if not text:
            return None
        return (f"{label}: {_short(text, 100)}" if label else _name(e) or _short(text)), \
            {"description": text, "type": kind}
    return build


COMPONENT_TYPES = {"database": ("database", "sqlite", "postgres", "storage", "table"),
                   "frontend": ("page", "screen", "frontend", "ui", "wheel"), "queue": ("queue",),
                   "external": ("email", "smtp", "external", "third"), "library": ("library",)}


def component(e: Entry) -> Built:
    name, text = _name(e), _text(e, "description", "responsibility", "purpose", "text")
    if not name or not text:
        return None
    # external only by its name: "picks a winner from the registered emails" is not an email service
    kind = _choice(name, COMPONENT_TYPES, None) or         _choice(text, {k: v for k, v in COMPONENT_TYPES.items() if k != "external"}, "service")
    body: dict[str, Any] = {"responsibility": text, "type": kind}
    needs = [_clean(d).replace("_", " ") for d in _strings(e.get("dependencies") or e.get("depends_on"))]
    if needs:
        body["interfaces"] = "Depends on: " + ", ".join(needs)
    return name, body


INFRA_TYPES = {"database": ("database", "sqlite", "postgres"), "container": ("container", "docker"),
               "storage": ("volume", "storage", "bucket", "file"), "load_balancer": ("load balancer", "proxy"),
               "monitoring": ("monitor", "log", "metric"), "external": ("email", "smtp", "third", "external"),
               "network": ("network", "dns", "https", "tls")}


def infra(e: Entry) -> Built:
    text = _text(e)
    if not text:
        return None
    return _name(e) or _short(text), {"type": _choice(text, INFRA_TYPES, "compute"), "purpose": text}


SECURITY_AREAS = {"authentication": ("password", "login", "authenticat", "session"),
                  "authorization": ("role", "permission", "authoriz", "access control"),
                  "encryption": ("https", "tls", "encrypt", "hash"), "secrets": ("secret", "api key", "credential"),
                  "audit": ("audit", "log"), "network": ("firewall", "network", "rate limit"),
                  "data_classification": ("personal data", "pii", "gdpr", "privacy")}


def security(e: Entry) -> Built:
    text = _text(e)
    area = _choice(text, SECURITY_AREAS, None) if text else None
    return (_short(text), {"area": area, "description": text}) if area else None


ENDPOINT = re.compile(r"\b(GET|POST|PUT|PATCH|DELETE)\s+(/[\w\-./{}:]*)")


def endpoint(e: Entry) -> Built:
    """Only entries that name a method and a path: nothing is guessed."""
    text = f"{_name(e)} {_text(e, 'endpoint', 'path', 'description', 'text', 'purpose')}"
    found = ENDPOINT.search(text) or ENDPOINT.search(f"{e.get('method', '')} {e.get('path', '')}")
    if not found:
        return None
    purpose = _text(e, "purpose", "description", "text") or _name(e)
    return f"{found[1]} {found[2]}", {"method": found[1], "path": found[2], "purpose": purpose or found[0]}


def flow(value: Any, stage_name: str) -> list[tuple[str, dict[str, Any]]]:
    """The mockups' primary flow (user action -> system response, in order) drawn as one process flow."""
    steps = [e for e in entries(value) if _text(e, "user_action", "action", "step", "text")]
    if len(steps) < 2:
        return []
    nodes: list[dict[str, Any]] = [{"id": "start", "type": "start", "label": "Start", "x": 0, "y": 0}]
    for i, e in enumerate(steps[:30], 1):
        nodes.append({"id": f"a{i}", "type": "task", "label": _short(_text(e, "user_action", "action", "step",
                                                                           "text"), 190), "x": 0, "y": 140 * i})
        response = _text(e, "system_response", "response", "result")
        if response:
            nodes.append({"id": f"r{i}", "type": "task", "label": _short(response, 190), "x": 320, "y": 140 * i})
    nodes.append({"id": "end", "type": "end", "label": "End", "x": 0, "y": 140 * (len(steps) + 1)})
    edges, order = [], [n["id"] for n in nodes if not n["id"].startswith("r")]
    for a, b in pairwise(order):
        edges.append({"id": f"e-{a}-{b}", "from": a, "to": b, "label": ""})
    for n in nodes:
        if n["id"].startswith("r"):
            edges.append({"id": f"e-a{n['id'][1:]}-{n['id']}", "from": f"a{n['id'][1:]}", "to": n["id"],
                          "label": "system"})
    return [(f"Primary user flow ({stage_name})", {"flow_type": "user_workflow",
                                                    "diagram": {"nodes": nodes, "edges": edges}})]


# Which standard step's output goes where -------------------------------------------------------------------------
# step -> [(output key, record kind, builder)]. Steps not listed (practices, pipelines, runbooks...) have no record
# screen yet and stay deliverables only.
MAP: dict[str, list[tuple[str, str, Callable[[Entry], Built]]]] = {
    "intent_capture": [("desired_outcomes", "requirement", requirement("business")),
                       ("target_users", "stakeholder", stakeholder),
                       ("open_questions", "discovery_question", question)],
    "market_research": [("assumptions", "assumption", assumption)],
    "feasibility": [("risks", "tech_risk", risk), ("constraints", "architecture_driver", driver("constraint"))],
    "scope_definition": [("assumptions", "assumption", assumption)],
    "rough_mockups": [("screens", "screen", screen)],
    "requirements_analysis": [("functional_requirements", "requirement", requirement("functional")),
                              ("non_functional_requirements", "requirement", requirement("non_functional")),
                              ("assumptions", "assumption", assumption),
                              ("open_questions", "discovery_question", question)],
    "user_stories": [("user_stories", "user_story", story), ("personas", "persona", persona)],
    "refined_mockups": [("screens", "screen", screen)],
    "contract_design": [("interfaces", "api_endpoint", endpoint)],
    "delivery_planning": [("risks", "risk", risk)],
    "functional_design": [("data_models", "data_entity", entity)],
    "nfr_requirements": [("performance", "architecture_driver", driver("quality_attribute", "Performance")),
                         ("reliability", "architecture_driver", driver("quality_attribute", "Reliability")),
                         ("security", "architecture_driver", driver("quality_attribute", "Security")),
                         ("security", "security_control", security)],
    "nfr_design": [("components", "component", component)],
    "infrastructure_design": [("services", "infra_resource", infra)],
}
FLOWS = {"rough_mockups": "primary_flow"}  # drawn as a process flow for the BA
QA_TRIGGER = ("requirements_analysis", "user_stories")  # BA approvals that start QA's test design
BA_DOCUMENT_STEPS = ("intent_capture", "scope_definition", "requirements_analysis", "user_stories")


def _ident(words: str) -> str:
    return re.sub(r"[^a-z0-9]", "", words.lower())


def _link_entities(by_name: dict[str, dict]) -> None:
    """Keys the functional design left out: `id` is the primary key when none is marked, and `<entity>_id` refers
    to that entity's `id` when that entity is in the same design and has one. Nothing else is inferred."""
    names = {_ident(n): n for n in by_name}
    for name, body in by_name.items():
        attrs = body["attributes"]
        if not any(a.get("key") == "pk" for a in attrs):
            for a in attrs:
                if _ident(a["name"]) == "id":
                    a["key"] = "pk"
        for a in attrs:
            if a.get("key") != "none" or a.get("references"):
                continue
            found = re.fullmatch(r"(.+?)_?id", a["name"].strip(), re.IGNORECASE)
            target = names.get(_ident(found[1])) if found else None
            if target and target != name and any(_ident(x["name"]) == "id" for x in by_name[target]["attributes"]):
                a["key"], a["references"] = "fk", f"{target}.id"


def plan(stage_key: str, output: dict[str, Any], stage_name: str = "") -> tuple[list[tuple[str, str, str, dict]], int]:
    """What the step's approved output becomes: [(output key, kind, title, body)] and how many entries were
    skipped. Pure: reads nothing else and writes nothing."""
    out: list[tuple[str, str, str, dict]] = []
    skipped = 0
    for key, kind_key, build in MAP.get(stage_key, []):
        kind = KINDS[kind_key]
        for e in entries(output.get(key))[:MAX_PER_KEY]:
            made = build(e)
            if made is None:
                skipped += 1
                continue
            title, body = made
            try:
                body = validate(kind, body)
            except InvalidBody:
                skipped += 1
                continue
            out.append((key, kind_key, title[:300], body))
    _link_entities({title: body for _, kind, title, body in out if kind == "data_entity"})
    if stage_key in FLOWS:
        for title, body in flow(output.get(FLOWS[stage_key]), stage_name or stage_key):
            try:
                out.append((FLOWS[stage_key], "process_flow", title, validate(KINDS["process_flow"], body)))
            except InvalidBody:
                skipped += 1
    return out, skipped


# Writing ---------------------------------------------------------------------------------------------------------

def _norm(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()


def _edited_by_person(db: Session, item: WorkItem) -> bool:
    return work.content_author(db, item) is not None


def _order_of(db: Session, stage_execution_id: uuid.UUID) -> list[int]:
    """Where a step sits in the lifecycle (2.5 after 1.6), for the step that last wrote a record."""
    from app.portal.lifecycle import BY_STAGE
    from app.workflows.models import StageExecution

    row = db.get(StageExecution, stage_execution_id)
    stage = BY_STAGE.get(row.stage_key) if row else None
    return [int(x) for x in stage.number.split(".")] if stage else [0]


def _snapshot_entry(db: Session, item: WorkItem) -> dict[str, Any]:
    v = db.get(WorkItemVersion, item.current_version_id)
    author = work.content_author(db, item)
    return {"item_id": str(item.id), "key": item.key, "kind": item.kind, "title": v.title, "version_id": str(v.id),
            "number": v.number, "sha256": v.sha256, "content_author": str(author) if author else None}


def on_approved(db: Session, *, project: Project, stage_execution_id: uuid.UUID, workflow_execution_id: uuid.UUID,
                stage_key: str, spec: dict[str, Any], version: ArtifactVersion, approver: User,
                start_qa: bool = True) -> dict[str, Any]:
    """Called in the approval's transaction, after a standard step is approved. Does not commit. Returns what was
    written. A department step (with a `records` map) or a code step is never handled here."""
    if spec.get("records") or spec.get("sandbox") or stage_key not in MAP:
        return {"records": 0}
    from app.portal.lifecycle import BY_STAGE, lead_key

    stage = BY_STAGE.get(stage_key)
    stage_name = stage.name if stage else stage_key
    agent = spec.get("agent") or (lead_key(stage) if stage else f"{stage_key}-lead")
    planned, skipped = plan(stage_key, version.content_json or {}, stage_name)

    active = db.execute(select(WorkItem).where(WorkItem.project_id == project.id,
                                               WorkItem.status != "archived")).scalars().all()
    mine = [i for i in active if i.stage_execution_id == stage_execution_id]
    by_title = {(i.kind, _norm(i.title)): i for i in active}
    first = {v.item_id: v.title for v in db.execute(select(WorkItemVersion).where(
        WorkItemVersion.item_id.in_([i.id for i in active]), WorkItemVersion.number == 1)).scalars()} if active else {}
    for i in active:  # a record a person renamed is still the one the AI first wrote under its old title
        by_title.setdefault((i.kind, _norm(first.get(i.id, i.title))), i)
    keep = set()
    sources = lambda key: [{"stage": stage_key, "artifact_version": str(version.id),
                            "version": version.version_number, "output_key": key,
                            "approved_by": str(approver.id)}]
    reason = f"from the approved {stage_name} deliverable v{version.version_number}"
    changed: set[str] = set()  # departments whose approved records changed: only they get a new package
    made = updated = kept = 0
    order = _order_of(db, stage_execution_id)
    for key, kind_key, title, body in planned:
        department = KINDS[kind_key].department
        existing = by_title.get((kind_key, _norm(title)))
        if existing is not None and _edited_by_person(db, existing):
            kept += 1  # the professional's own wording wins
            keep.add(existing.id)
            continue
        if existing is not None and existing.stage_execution_id not in (None, stage_execution_id)                 and _order_of(db, existing.stage_execution_id) > order:
            continue  # a later step (Refined Mockups after Rough Mockups) already wrote it
        if existing is not None:
            current = db.get(WorkItemVersion, existing.current_version_id)
            if (current.title, current.body) != (title, body):
                work._add_version(db, existing, title=title, body=body, provenance="ai_suggestion", author=None,
                                  agent=agent, reason=reason, sources=sources(key))
                updated += 1
                changed.add(department)
            item = existing
        else:
            try:
                item = work.propose(db, project, department, agent=agent, kind=kind_key, title=title, body=body,
                                    sources=sources(key))
            except AppError:
                skipped += 1
                continue
            made += 1
            changed.add(department)
            by_title[(kind_key, _norm(title))] = item
        if item.status != "approved" or item.stage_execution_id != stage_execution_id:
            changed.add(department)
        item.stage_execution_id = stage_execution_id
        item.status = "approved"
        keep.add(item.id)
    for item in mine:  # this step's earlier unedited records that its new deliverable no longer has
        if item.id not in keep and not _edited_by_person(db, item) and item.kind != "document":
            item.status = "archived"
            changed.add(item.department)
    db.flush()

    packages = []
    for department in sorted(changed):
        packages.append(_package(db, project=project, department=department, stage_execution_id=stage_execution_id,
                                 version=version, approver=approver, stage_name=stage_name))
    documents_out: list[dict[str, Any]] = []
    if BA in changed and stage_key in BA_DOCUMENT_STEPS:
        from app.work import documents

        documents_out = documents.assemble(db, project=project, stage_execution_id=None,
                                           execution_id=workflow_execution_id, doc_types=["brd", "srs"])
    diagrams_out: list[str] = []
    if changed & {SA, UX}:
        diagrams_out = architecture_drafts(db, project)
    qa_generation = None
    ba_package = next((p for p in packages if p.department == BA), None)
    if start_qa and ba_package is not None and stage_key in QA_TRIGGER:
        from app.jobs import service as jobs
        from app.qa import generation

        qa_generation = generation.after_ba_approval(db, project, approver, ba_package)
        if qa_generation is not None:
            jobs.enqueue(db, "qa.generate_cases", {"generation_id": str(qa_generation)},
                         dedupe_key=f"qa-generation:{qa_generation}", organization_id=project.organization_id,
                         project_id=project.id)
    result = {"records": made, "updated": updated, "kept_edits": kept, "skipped": skipped,
              "packages": [p.number for p in packages], "documents": [d["key"] for d in documents_out],
              "diagrams": diagrams_out,
              "qa_generation": str(qa_generation) if qa_generation else None}
    work._audit(db, project, "work.records_from_deliverable", approver,
                {"stage": stage_key, "artifact_version": str(version.id), **result})
    if made or updated or skipped:
        activity.note("output", f"The approved deliverable became {made} new and {updated} updated workspace "
                      f"record(s)" + (f"; {skipped} entr{'y' if skipped == 1 else 'ies'} could not be read"
                                      if skipped else ""), {"stage": stage_key, **result})
    return result


def _package(db: Session, *, project: Project, department: str, stage_execution_id: uuid.UUID,
             version: ArtifactVersion, approver: User, stage_name: str) -> WorkPackage:
    """The department's approved records after this step: the latest approved package is what other departments
    read (app.work.service.approved_versions), so it holds every approved record of the department, not only this
    step's. Its decision is the step's: same person, same moment, the version they approved."""
    from sqlalchemy import func

    items = db.execute(select(WorkItem).where(WorkItem.project_id == project.id, WorkItem.department == department,
                                              WorkItem.status == "approved").order_by(WorkItem.key)).scalars().all()
    snapshot = [_snapshot_entry(db, i) for i in items]
    number = 1 + (db.execute(select(func.max(WorkPackage.number)).where(
        WorkPackage.project_id == project.id, WorkPackage.department == department)).scalar_one() or 0)
    now = datetime.now(UTC)
    package = WorkPackage(
        id=uuid7(), organization_id=project.organization_id, project_id=project.id, department=department,
        title=f"{stage_name} v{version.version_number} (approved step)"[:200], number=number, status="approved",
        snapshot=snapshot, sha256=hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest(),
        note=f"Records taken from the approved {stage_name} deliverable v{version.version_number}. The step's "
             "approval is this package's decision.", submitted_by_user_id=approver.id,
        stage_execution_id=stage_execution_id, artifact_version_id=version.id, decided_by_user_id=approver.id,
        decided_at=now, decision_note=f"Approved as the {stage_name} deliverable")
    db.add(package)
    db.flush()
    return package


# The architect's draft diagrams ----------------------------------------------------------------------------------

CONTEXT_TITLE = "System context (drafted from the approved records)"
CONTAINER_TITLE = "Containers (drafted from the approved components)"
SHAPE = {"frontend": "container", "service": "container", "library": "container", "database": "database",
         "queue": "queue"}


def _approved_of(db: Session, project: Project, kind: str) -> list[tuple[WorkItem, WorkItemVersion]]:
    rows = db.execute(select(WorkItem).where(WorkItem.project_id == project.id, WorkItem.kind == kind,
                                             WorkItem.status == "approved").order_by(WorkItem.key)).scalars()
    return [(i, db.get(WorkItemVersion, i.current_version_id)) for i in rows]


def diagrams_for(project_name: str, people: list[tuple[str, str]], components: list[tuple[str, str, dict]]
                 ) -> dict[str, dict[str, Any]]:
    """The C4 context and container diagrams of approved records. people: (name, description); components:
    (record key, name, body). Pure. A named dependency that is not an approved component is drawn as an external
    system, labelled as such."""
    people = people[:8]
    inside = [(k, n, b) for k, n, b in components if b.get("type") != "external"][:20]
    external = [(k, n, b) for k, n, b in components if b.get("type") == "external"][:8]
    by_name = {_ident(n): f"c{i}" for i, (_, n, _) in enumerate(inside)} | \
        {_ident(n): f"x{i}" for i, (_, n, _) in enumerate(external)}
    named: dict[str, str] = {}  # dependencies that are not components
    edges: list[tuple[str, str, str]] = []
    for i, (_, _, body) in enumerate(inside):
        text = str(body.get("interfaces") or "")
        if not text.startswith("Depends on: "):
            continue
        for dep in [d.strip() for d in text[len("Depends on: "):].split(",") if d.strip()]:
            target = by_name.get(_ident(dep))
            if target is None:
                target = named.setdefault(_ident(dep), f"d{len(named)}")
                by_name[_ident(dep)] = target
                external.append(("", dep, {"responsibility": "Named as a dependency; not one of the approved "
                                                             "components"}))
            if target != f"c{i}":
                edges.append((f"c{i}", target, "uses"))
    front = [f"c{i}" for i, (_, _, b) in enumerate(inside) if b.get("type") == "frontend"] or \
        (["c0"] if inside else [])
    x_ids = {**{f"x{i}": f"x{i}" for i in range(len(external) - len(named))}, **{v: v for v in named.values()}}

    def person_nodes() -> list[dict[str, Any]]:
        return [{"id": f"p{i}", "type": "person", "label": name[:200], "description": desc[:2000],
                 "x": 40 + 240 * i, "y": 0} for i, (name, desc) in enumerate(people)]

    def external_nodes(left: int) -> list[dict[str, Any]]:
        ids = list(x_ids)
        return [{"id": ids[i], "type": "external_system", "label": n[:200],
                 "description": str(b.get("responsibility", ""))[:2000], "x": left, "y": 200 + 140 * i}
                for i, (_, n, b) in enumerate(external)]

    system = {"id": "s", "type": "system", "label": project_name[:200], "x": 40, "y": 220,
              "description": "The system being built"}
    context = {"notation": "c4", "nodes": [*person_nodes(), system, *external_nodes(400)], "edges": [
        *({"id": f"e-p{i}", "from": f"p{i}", "to": "s", "label": "uses"} for i in range(len(people))),
        *({"id": f"e-s-{x}", "from": "s", "to": x, "label": "uses"} for x in x_ids)]}

    cols = 3
    rows = (len(inside) + cols - 1) // cols
    width, height = 40 + 220 * min(cols, max(len(inside), 1)), 80 + 130 * max(rows, 1)
    boundary = {"id": "b", "type": "trust_boundary", "label": project_name[:200], "x": 20, "y": 180,
                "w": max(width, 260), "h": max(height, 200)}
    boxes = [{"id": f"c{i}", "type": SHAPE.get(str(b.get("type")), "container"), "label": n[:200],
              "description": str(b.get("responsibility", ""))[:2000], "component": k, "parent": "b",
              "x": 20 + 220 * (i % cols), "y": 50 + 130 * (i // cols)} for i, (k, n, b) in enumerate(inside)]
    container = {"notation": "c4", "nodes": [*person_nodes(), boundary, *boxes,
                                             *external_nodes(boundary["x"] + boundary["w"] + 80)],
                 "edges": [*({"id": f"e-p{i}-{f}", "from": f"p{i}", "to": f, "label": "uses"}
                             for i in range(len(people)) for f in front[:2]),
                           *({"id": f"e-{a}-{b}", "from": a, "to": b, "label": label} for a, b, label in edges)]}
    out: dict[str, dict[str, Any]] = {}
    if people or external:
        out[CONTEXT_TITLE] = {"diagram_type": "system_context", "diagram": context,
                              "notes": "Drafted by the platform from the approved personas or stakeholders and "
                                       "components. Check it, move the shapes, and approve it in a package."}
    if inside:
        out[CONTAINER_TITLE] = {"diagram_type": "container", "diagram": container,
                                "notes": "Drafted by the platform from the approved components and the dependencies "
                                         "they name. Check it, move the shapes, and approve it in a package."}
    return out


def architecture_drafts(db: Session, project: Project) -> list[str]:
    """Creates or refreshes the draft diagrams (`system_draft`, for the architect to confirm or edit). A diagram the
    architect edited is never overwritten. Does not commit. Returns the keys written."""
    people = [(v.title, str(v.body.get("description", ""))) for _, v in _approved_of(db, project, "persona")] or \
        [(v.title, str(v.body.get("role", ""))) for _, v in _approved_of(db, project, "stakeholder")]
    components = [(i.key, v.title, v.body) for i, v in _approved_of(db, project, "component")]
    drafts = diagrams_for(project.name, people, components)
    existing = {i.title: i for i in db.execute(select(WorkItem).where(
        WorkItem.project_id == project.id, WorkItem.kind == "architecture_diagram",
        WorkItem.title.in_(list(drafts) or [""]), WorkItem.status != "archived")).scalars()}
    written = []
    for title, body in drafts.items():
        try:
            body = validate(KINDS["architecture_diagram"], body)
        except InvalidBody:
            continue
        item = existing.get(title)
        sources = [{"record": k, "version": v.number} for i, v in _approved_of(db, project, "component")
                   for k in [i.key]][:50]
        if item is None:
            item = WorkItem(id=uuid7(), organization_id=project.organization_id, project_id=project.id,
                            department=SA, kind="architecture_diagram",
                            key=work._next_key(db, project.id, KINDS["architecture_diagram"].prefix), title=title,
                            status="draft", provenance="system_draft")
            db.add(item)
            db.flush()
        elif _edited_by_person(db, item):
            continue  # the architect's drawing wins
        elif db.get(WorkItemVersion, item.current_version_id).body == body:
            continue
        work._add_version(db, item, title=title, body=body, provenance="system_draft", author=None,
                          agent=work.PLATFORM, reason="drafted from the approved records", sources=sources)
        item.status = "draft"
        written.append(item.key)
    db.flush()
    return written


# Projects approved before this existed ---------------------------------------------------------------------------

def backfill(db: Session, project_id: uuid.UUID) -> list[dict[str, Any]]:
    """Runs on_approved for every approved standard step of the project's latest execution, in lifecycle order,
    each with the person who approved that exact version. Commits once. QA's test design is not started here: the
    QA professional starts it from the Workbench."""
    from app.approvals.models import ApprovalDecision
    from app.artifacts import service as artifacts
    from app.portal.lifecycle import BY_STAGE
    from app.workflows import service as engine
    from app.workflows.models import WorkflowExecution, WorkflowVersion
    from app.workflows.state_machine import StageStatus

    project = db.get(Project, project_id)
    execution = db.execute(select(WorkflowExecution).where(WorkflowExecution.project_id == project_id)
                           .order_by(WorkflowExecution.created_at.desc())).scalars().first()
    if project is None or execution is None:
        raise AppError(404, "not_found", "No lifecycle for this project")
    workflow = db.get(WorkflowVersion, execution.workflow_version_id)
    rows = engine.stage_rows(db, execution.id)
    order = sorted(rows, key=lambda k: [int(x) for x in BY_STAGE[k].number.split(".")] if k in BY_STAGE else [99])
    out = []
    for key in order:
        stage = rows[key]
        if stage.status != StageStatus.APPROVED.value or key not in MAP:
            continue
        current = artifacts.current_version(db, stage.id)
        if current is None:
            continue
        decision = db.execute(select(ApprovalDecision).where(
            ApprovalDecision.artifact_version_id == current[1].id, ApprovalDecision.decision == "APPROVE")
            .order_by(ApprovalDecision.decided_at.desc())).scalars().first()
        if decision is None:
            continue
        result = on_approved(db, project=project, stage_execution_id=stage.id, workflow_execution_id=execution.id,
                             stage_key=key, spec=engine.stage_spec(workflow, key) or {}, version=current[1],
                             approver=db.get(User, decision.approver_user_id), start_qa=False)
        out.append({"stage": key, **result})
    out.append({"stage": "(architecture drafts)", "diagrams": architecture_drafts(db, project)})
    db.commit()
    return out


if __name__ == "__main__":  # python -m app.work.from_deliverables <project id>
    from sqlalchemy import create_engine

    import app.main  # noqa: F401  (loads every model)
    from app.core.config import get_settings

    with Session(create_engine(get_settings().database_url)) as session:
        for row in backfill(session, uuid.UUID(sys.argv[1])):
            print(json.dumps(row))
