"""Project standards: the administrator gives a document per area when creating a project; the worker reads it, the AI
drafts rules from it, the administrator reviews and approves, and the approved rules are what every AI step of that
role follows. Until the areas the project's kind of work uses are approved, no AI work may begin. The reading is real
(pypdf, python-docx); the model is the offline mock."""

import io
import uuid

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.auth.models import User
from app.main import create_app
from app.portal import lifecycle
from app.providers import service as providers
from app.standards import extract
from app.standards import service as standards
from app.storage import service as storage
from tests.test_pm import _person, _setup, _signed_in
from tests.test_storage import ACCESS, SECRET, FakeS3

MD = b"""# Requirements standard

1. Every user story has acceptance criteria written as Given/When/Then.
2. Requirements are numbered REQ-nnn and never reused.
3. Non-functional requirements state a measurable target.
"""


@pytest.fixture
def s3():
    return FakeS3()


@pytest.fixture
def strict(settings, s3, monkeypatch):
    """A managed organization that requires project standards (the default outside tests)."""
    app = create_app(settings.model_copy(update={
        "account_mode": "managed", "signup_mode": "shared", "storage_endpoint": "http://minio:9000",
        "storage_access_key": ACCESS, "storage_secret_key": SECRET, "storage_bucket": "aidlc-test",
        "require_project_standards": True}))
    app.state.storage_transport = s3.transport()
    storage.ensure_bucket(app.state.settings, s3.transport())
    monkeypatch.setattr(standards, "STORAGE_TRANSPORT", s3.transport())  # the worker reads the same store
    yield app
    app.state.engine.dispose()


def _project(strict, engine):
    c, h, org, project, people = _setup(strict, engine)
    with Session(engine) as db:
        admin = db.execute(select(User).where(User.email == "root@example.com")).scalar_one()
        provider = providers.create_provider(db, strict.state.settings, admin, organization_id=uuid.UUID(org),
                                             name="offline", adapter_type="mock", base_url=None, api_key=None)
        providers.create_route(db, admin, organization_id=uuid.UUID(org), key="default",
                               primary_provider_id=provider.id, primary_model="mock-model", fallbacks=[])
        lifecycle.provision(db, admin, uuid.UUID(org), "default")
        db.commit()
    c.put(f"/api/v1/projects/{project}/manager", headers=h, json={"user_id": people["pm"]["user"]["id"]})
    return c, h, org, project, people


def _upload(c, h, project, area, name, data):
    r = c.post(f"/api/v1/projects/{project}/standards", headers={**h, "Content-Type": "application/octet-stream"},
               params={"area": area, "filename": name}, content=data)
    assert r.status_code == 201, r.text
    return c.get(f"/api/v1/projects/{project}/standards/{r.json()['id']}").json()  # read inline after the response


def _pdf(text_line: str) -> bytes:
    """A minimal one-page PDF with a text layer."""
    stream = f"BT /F1 12 Tf 72 720 Td ({text_line}) Tj ET".encode()
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offsets = b"%PDF-1.4\n", []
    for n, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{n} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode()
    return out


def test_documents_are_read_for_real():
    from docx import Document

    buffer = io.BytesIO()
    doc = Document()
    doc.add_paragraph("All services expose health endpoints.")
    table = doc.add_table(rows=1, cols=2)
    table.rows[0].cells[0].text, table.rows[0].cells[1].text = "Logs", "Structured JSON"
    doc.save(buffer)
    text_, _, truncated = extract.read("docx", buffer.getvalue())
    assert "health endpoints" in text_ and "Logs | Structured JSON" in text_ and not truncated
    pdf = _pdf("Use semantic versioning for every release")
    assert extract.kind_of("standard.pdf", pdf) == "pdf"
    text_, pages, _ = extract.read("pdf", pdf)
    assert "semantic versioning" in text_ and pages == 1
    for name, data, why in [("run.exe", b"MZ", "PDF, Word"), ("fake.pdf", b"hello", "not a PDF"),
                            ("fake.docx", b"hello", "not a Word"), ("bad.md", b"\xff\xfe", "UTF-8")]:
        with pytest.raises(extract.Unreadable, match=why):
            extract.kind_of(name, data)


def test_no_ai_work_before_the_standards_are_approved_then_they_are_followed(strict, engine, s3):
    c, h, org, project, people = _project(strict, engine)
    base = f"/api/v1/projects/{project}/standards"
    listed = {p["id"]: p for p in c.get("/api/v1/projects").json()["items"]}
    assert listed[project]["standards_required"] is True  # a new project in a managed organization
    first = c.get(base).json()
    assert first["readiness"] == {"required": ["project_manager", "business_analyst"], "approved": [],
                                  "missing": ["project_manager", "business_analyst"], "enforced": True}

    # Before approval, AI work is refused: the PM's meeting analysis, the assistant, the kickoff.
    pm, ph = _signed_in(strict, people["pm"])
    w = f"/api/v1/projects/{project}/work"
    meeting = pm.post(f"{w}/project_manager/items", headers=ph, json={
        "kind": "meeting", "title": "Discovery", "body": {"held_at": "2026-11-30 10:00", "status": "held",
                                                           "participants": ["Olu"], "raw_notes": "Notes"}})
    assert meeting.status_code == 201, meeting.text
    blocked = pm.post(f"{w}/items/{meeting.json()['id']}/analysis", headers=ph)
    assert blocked.status_code == 409 and blocked.json()["code"] == "standards_missing"
    assert "Requirements" in blocked.json()["title"] and "Project management" in blocked.json()["title"]
    asked = pm.post(f"{w}/project_manager/assistant", headers=ph, json={"question": "What next?"})
    assert asked.status_code == 409 and asked.json()["code"] == "standards_missing"

    # Only administrators give them; files are checked.
    assert pm.post(base, headers={**ph, "Content-Type": "text/markdown"}, params={"area": "business_analyst",
                                                                                "filename": "r.md"},
                   content=MD).status_code == 403
    bad = c.post(base, headers={**h, "Content-Type": "application/octet-stream"},
                 params={"area": "business_analyst", "filename": "tool.exe"}, content=b"MZ...")
    assert bad.status_code == 422 and bad.json()["code"] == "unsupported_file"
    assert c.post(base, headers=h, params={"area": "nowhere", "filename": "a.md"}, content=MD).status_code == 422

    # Read for real, then drafted by the AI, then reviewed by the administrator.
    ba = _upload(c, h, project, "business_analyst", "Requirements standard.md", MD)
    assert ba["status"] == "review" and "Given/When/Then" in ba["text"] and ba["version"] == 1
    assert len(ba["drafted_rules"]) >= 1  # the offline model drafts an example rule
    edited = c.put(f"{base}/{ba['id']}/rules", headers=h, json={"rules": [
        {"title": "Acceptance criteria", "rule": "Every user story has Given/When/Then acceptance criteria.",
         "kind": "mandatory"},
        {"title": "Requirement numbers", "rule": "Number requirements REQ-nnn and never reuse a number.",
         "kind": "mandatory"},
        {"title": "Measurable NFRs", "rule": "State a measurable target for each non-functional requirement.",
         "kind": "recommended"}]})
    assert edited.status_code == 200 and len(edited.json()["rules"]) == 3
    assert pm.post(f"{base}/{ba['id']}/approve", headers=ph).status_code == 403  # the administrator approves
    approved = c.post(f"{base}/{ba['id']}/approve", headers=h)
    assert approved.status_code == 200 and approved.json()["status"] == "approved"

    pm_doc = _upload(c, h, project, "project_manager", "Delivery governance.pdf",
                     _pdf("Every client meeting has written minutes within one day"))
    assert "written minutes" in pm_doc["text"]
    assert c.post(f"{base}/{pm_doc['id']}/approve", headers=h).status_code == 200  # the AI's draft as it was
    general = _upload(c, h, project, "general", "Company.md", b"# Company\nAll text is in British English.\n")
    c.put(f"{base}/{general['id']}/rules", headers=h, json={"rules": [
        {"title": "Language", "rule": "Write all text in British English.", "kind": "mandatory"}]})
    assert c.post(f"{base}/{general['id']}/approve", headers=h).status_code == 200

    ready = c.get(base).json()["readiness"]
    assert ready["missing"] == [] and set(ready["approved"]) >= {"project_manager", "business_analyst", "general"}
    assert pm.post(f"{w}/items/{meeting.json()['id']}/analysis", headers=ph).status_code == 202  # now allowed

    # The rules are project rules for the role, and what the AI is given.
    with Session(engine) as db:
        ba_text = standards.current_rules_text(db, uuid.UUID(project), "business_analyst")
        arch_text = standards.current_rules_text(db, uuid.UUID(project), "solution_architect")
        rows = db.execute(text("select scope_type, scope_key, key, kind from rules where scope_key like :p "
                               "order by scope_type, key"), {"p": f"{project}%"}).all()
        events = db.execute(text("select count(*) from audit_events where event_type = 'standards.approved' "
                                 "and project_id = :p"), {"p": project}).scalar_one()
    assert "Given/When/Then" in ba_text and "British English" in ba_text and "[convention] Measurable NFRs" in ba_text
    assert "Given/When/Then" not in arch_text and "British English" in arch_text  # another role: only the general
    assert ("project_profile", f"{project}:business_analyst", "std-business_analyst-001", "mandatory") in rows
    assert ("project", project, "std-general-001", "mandatory") in rows
    assert events == 3

    # Who sees what: the analyst their area and the general one; the client nothing.
    analyst, _ah = _signed_in(strict, people["analyst"])
    seen = {a["area"] for a in analyst.get(base).json()["areas"]}
    assert seen == {"general", "business_analyst"}
    client, _ = _signed_in(strict, people["client"])
    assert client.get(base).status_code in (403, 404)
    architect = _person(c, h, org, "sam@example.com", "member", ["solution_architect"])
    arch, _ = _signed_in(strict, architect)
    assert arch.get(f"{base}/{ba['id']}").status_code == 404

    # A new version supersedes the old one; its leftover rules are retired, and a weakening rule is refused.
    v2 = _upload(c, h, project, "business_analyst", "Requirements standard v2.md", MD)
    assert v2["version"] == 2
    c.put(f"{base}/{v2['id']}/rules", headers=h, json={"rules": [
        {"title": "Skip it", "rule": "Teams may skip review when they are in a hurry.", "kind": "mandatory"}]})
    refused = c.post(f"{base}/{v2['id']}/approve", headers=h)
    assert refused.status_code == 409 and refused.json()["code"] == "rule_conflict"
    c.put(f"{base}/{v2['id']}/rules", headers=h, json={"rules": [
        {"title": "Acceptance criteria", "rule": "Every user story has Given/When/Then acceptance criteria.",
         "kind": "mandatory"}]})
    again = c.post(f"{base}/{v2['id']}/approve", headers=h)
    assert again.status_code == 200, again.text
    with Session(engine) as db:
        statuses = dict(db.execute(text("select version, status from project_standards where project_id = :p and "
                                        "area = 'business_analyst'"), {"p": project}).all())
        active = db.execute(text("select key from rules where scope_key = :k and status = 'active' order by key"),
                            {"k": f"{project}:business_analyst"}).scalars().all()
        assert "Number requirements" not in standards.current_rules_text(db, uuid.UUID(project), "business_analyst")
    assert statuses == {1: "superseded", 2: "approved"} and active == ["std-business_analyst-001"]


def test_a_document_that_cannot_be_read_is_reported_and_existing_projects_are_not_blocked(strict, engine, s3):
    c, h, _, project, _ = _project(strict, engine)
    scanned = _upload(c, h, project, "general", "scan.pdf", b"%PDF-1.4\n%%EOF")
    assert scanned["status"] == "failed" and scanned["failure"]
    with Session(engine) as db:
        db.execute(text("update projects set standards_required = false where id = :p"), {"p": project})
        db.commit()
        from app.projects.models import Project

        standards.require_ready(db, db.get(Project, uuid.UUID(project)))  # an older project: no gate
