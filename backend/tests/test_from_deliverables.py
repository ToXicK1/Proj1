"""RD-36: an approved standard-lifecycle deliverable becomes workspace records, and the BA gets BRD/SRS drafts."""

import uuid

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.work import from_deliverables as fd
from tests.test_portal import box, env  # noqa: F401  (fixtures)
from tests.test_sandbox_flow import BEFORE_CODE


def _kinds(planned):
    out: dict[str, list[str]] = {}
    for _, kind, title, _body in planned:
        out.setdefault(kind, []).append(title)
    return out


def test_every_shape_a_small_model_writes_is_read():
    planned, skipped = fd.plan("requirements_analysis", {
        "functional_requirements": ["Visitors register their email", "A button picks a winner at random"],
        "non_functional_requirements": "- Pages load in under 2 seconds\n- Works on phones",
        "assumptions": [{"description": "Emails are only logged in test mode"}],
        "open_questions": "Which look does the client want? Can an earlier winner win again?",
    })
    kinds = _kinds(planned)
    assert kinds["requirement"] == ["Visitors register their email", "A button picks a winner at random",
                                    "Pages load in under 2 seconds", "Works on phones"]
    assert [b["type"] for _, k, _, b in planned if k == "requirement"] == ["functional"] * 2 + ["non_functional"] * 2
    assert kinds["discovery_question"] == ["Which look does the client want?", "Can an earlier winner win again?"]
    assert kinds["assumption"] == ["Emails are only logged in test mode"] and skipped == 0


def test_stories_entities_screens_and_flows():
    stories, _ = fd.plan("user_stories", {
        "user_stories": [{"story": "As a Visitor, I want to register my email so that I can win.",
                          "acceptance_criteria": ["Given a new email, when I register, then I see it worked."]},
                         {"story": "As the Winner, I want an email saying I was selected."},
                         {"story": "Nothing like a story"}],
        "personas": [{"name": "Visitor", "description": "People who come to the site."}]})
    story = next(b for _, k, _, b in stories if k == "user_story")
    assert story == {"role": "Visitor", "want": "register my email", "so_that": "I can win",
                     "acceptance_criteria": ["Given a new email, when I register, then I see it worked."]}
    assert next(b for _, k, t, b in stories if t.startswith("As the Winner")) == {
        "role": "Winner", "want": "an email saying I was selected"}
    assert _kinds(stories)["persona"] == ["Visitor"]
    entities, _ = fd.plan("functional_design", {"data_models": {"entities": [
        {"name": "Registration", "attributes": [{"name": "id", "type": "string"}, {"name": "email", "type": "string",
                                                                                  "constraints": {"x": 1}}]}]}})
    assert entities[0][1:3] == ("data_entity", "Registration")
    assert [a["name"] for a in entities[0][3]["attributes"]] == ["id", "email"]
    screens, _ = fd.plan("rough_mockups", {
        "screens": [{"name": "Draw Page", "description": "The client picks a winner."}],
        "primary_flow": [{"user_action": "Visitor enters email", "system_response": "Shows they registered"},
                         {"user_action": "Client clicks Select Winner", "system_response": "Spins the wheel"}]})
    assert _kinds(screens) == {"screen": ["Draw Page"], "process_flow": ["Primary user flow (rough_mockups)"]}
    diagram = screens[1][3]["diagram"]
    assert diagram["nodes"][0]["type"] == "start" and diagram["nodes"][-1]["type"] == "end"


def test_nothing_is_guessed():
    planned, skipped = fd.plan("contract_design", {"interfaces": {"Draw Page": {"input": {"action": "string"}},
                                                                  "Register": {"description": "POST /register adds"}}})
    assert [(t, b["method"], b["path"]) for _, _, t, b in planned] == [("POST /register", "POST", "/register")]
    assert skipped == 1  # an interface without a method and path is not turned into an endpoint
    assert fd.plan("practices_discovery", {"testing_practices": "pytest"}) == ([], 0)  # no record screen for it


def _items(env, department, kind, client):  # noqa: F811
    r = client.get(f"/api/v1/projects/{env.project}/work/{department}/items", params={"kind": kind})
    assert r.status_code == 200, r.text
    return r.json()["items"]


def test_approving_standard_steps_fills_the_workspaces_and_drafts_the_brd(env):  # noqa: F811
    env.model.extra.update({
        "functional_requirements": ["Visitors register their email", "A button picks a winner at random"],
        "non_functional_requirements": ["Pages load in under 2 seconds"],
        "open_questions": "Which look does the client want? Can an earlier winner win again?",
        "desired_outcomes": "The lucky draw works as intended",
        "target_users": "Target user: People who come to the client's site.",
        "problem_statement": "The client wants a lucky draw on their site.",
    })
    env.setup_team()
    person, h = env.holder()
    env.start()
    for stage in BEFORE_CODE:  # intent capture, reverse engineering, requirements analysis
        version = env.item(stage.id, person)["current_version_id"]
        assert env.decide(stage.id, version=version, client=person, headers=h).status_code == 200

    requirements = _items(env, "business_analyst", "requirement", person)
    assert sorted((i["title"], i["status"]) for i in requirements) == [
        ("A button picks a winner at random", "approved"), ("Pages load in under 2 seconds", "approved"),
        ("The lucky draw works as intended", "approved"), ("Visitors register their email", "approved")]
    assert {i["provenance"] for i in requirements} == {"ai_suggestion"}  # the AI wrote them; a person approved them
    assert len(_items(env, "business_analyst", "discovery_question", person)) == 2
    assert [i["title"] for i in _items(env, "business_analyst", "stakeholder", person)] == ["People who come to the client's site."]

    documents = _items(env, "business_analyst", "document", person)
    assert sorted(i["title"] for i in documents) == ["Business Requirements Document (BRD)",
                                                     "Software Requirements Specification (SRS)"]
    assert {(i["status"], i["provenance"]) for i in documents} == {("draft", "system_draft")}  # the BA reviews them
    with env.engine.connect() as conn:
        packages = conn.execute(text(
            "select p.status, p.decided_by_user_id = p.submitted_by_user_id, jsonb_array_length(p.snapshot) "
            "from work_packages p where p.project_id = :p and p.department = 'business_analyst' order by number"),
            {"p": uuid.UUID(env.project)}).all()
    assert [p[0] for p in packages] == ["approved", "approved"] and all(p[1] for p in packages)
    approved = [i for kind in ("requirement", "discovery_question", "stakeholder", "assumption")
                for i in _items(env, "business_analyst", kind, person) if i["status"] == "approved"]
    assert packages[-1][2] == len(approved) >= 7  # every approved BA record, not only the last step's

    # A person's edit is kept when the records are written again; nothing is duplicated.
    target = next(i for i in requirements if i["title"] == "Visitors register their email")
    full = person.get(f"/api/v1/projects/{env.project}/work/items/{target['id']}").json()
    r = person.put(f"/api/v1/projects/{env.project}/work/items/{target['id']}", headers=h, json={
        "expected_version": full["latest_version"], "title": "Visitors register with their email address",
        "body": {**full["body"], "priority": "must"}, "reason": "clearer"})
    assert r.status_code == 200, r.text
    def package_count():
        with env.engine.connect() as conn:
            return conn.execute(text("select count(*) from work_packages where project_id = :p"),
                                {"p": uuid.UUID(env.project)}).scalar_one()

    before = package_count()
    with Session(env.engine) as db:
        again = fd.backfill(db, uuid.UUID(env.project))
    assert sum(row.get("records", 0) + row.get("updated", 0) for row in again) == 0
    assert package_count() == before  # nothing changed, so nothing new is approved
    titles = [i["title"] for i in _items(env, "business_analyst", "requirement", person)]
    assert "Visitors register with their email address" in titles and "Visitors register their email" not in titles


def test_a_department_step_is_left_to_its_own_package_flow():
    assert fd.on_approved(None, project=None, stage_execution_id=uuid.uuid4(), workflow_execution_id=uuid.uuid4(),
                          stage_key="ba_requirements", spec={"records": {"requirements": "requirement"}},
                          version=None, approver=None) == {"records": 0}


def test_entities_get_the_keys_the_design_implies_and_nothing_more():
    planned, _ = fd.plan("functional_design", {"data_models": {"entities": [
        {"name": "Registration", "attributes": [{"name": "id", "type": "string"}, {"name": "email", "type": "string"}]},
        {"name": "Winner", "attributes": [{"name": "id", "type": "string"},
                                          {"name": "registration_id", "type": "string"},
                                          {"name": "prize_id", "type": "string"}]}]}})
    winner = next(b for _, _, t, b in planned if t == "Winner")["attributes"]
    assert [(a["name"], a["key"], a.get("references")) for a in winner] == [
        ("id", "pk", None), ("registration_id", "fk", "Registration.id"), ("prize_id", "none", None)]
    from app.work.data_model import ddl

    out = ddl([{"key": f"ENT-00{i}", "title": t, "body": b, "version": 1} for i, (_, _, t, b) in enumerate(planned, 1)])
    assert out["problems"] == [] and "REFERENCES" in out["sql"].upper()


def test_the_architects_draft_diagrams_are_sound_c4():
    from app.work import diagrams

    components = [("CMP-001", "draw page", {"type": "frontend", "responsibility": "Picks the winner",
                                            "interfaces": "Depends on: winner selection, email service"}),
                  ("CMP-002", "winner selection", {"type": "service", "responsibility": "Chooses at random"}),
                  ("CMP-003", "store", {"type": "database", "responsibility": "Keeps the emails"})]
    drafts = fd.diagrams_for("Lucky draw", [("Client", "Runs the draw"), ("Visitor", "Registers")], components)
    context, container = drafts[fd.CONTEXT_TITLE], drafts[fd.CONTAINER_TITLE]
    for d in (context, container):
        assert diagrams.problems(d["diagram"], d["diagram_type"]) == []
    shapes = {n["label"]: n for n in container["diagram"]["nodes"]}
    assert shapes["store"]["type"] == "database" and shapes["store"]["component"] == "CMP-003"
    assert shapes["email service"]["type"] == "external_system"  # named, but not an approved component
    assert {(e["from"], e["to"]) for e in container["diagram"]["edges"]} >= {
        (shapes["draw page"]["id"], shapes["winner selection"]["id"]), ("p0", shapes["draw page"]["id"])}
    assert fd.diagrams_for("Empty", [], []) == {}  # nothing approved, nothing drawn


def test_drafts_are_written_for_review_and_the_architects_drawing_is_kept(env):  # noqa: F811
    from app.projects.models import Project
    from app.work import service as work

    env.setup_team()
    architect, h = env.holder("solution_architect")
    with Session(env.engine) as db:
        project = db.get(Project, uuid.UUID(env.project))
        for name, kind in (("web page", "frontend"), ("store", "database")):
            work.propose(db, project, "solution_architect", agent="nfr-design-lead", kind="component", title=name,
                         body={"responsibility": f"The {name}", "type": kind}, sources=[]).status = "approved"
        db.flush()
        assert len(fd.architecture_drafts(db, project)) == 1  # no people approved yet: the container view only
        db.commit()
    drawn = _items(env, "solution_architect", "architecture_diagram", architect)
    assert [(d["title"], d["status"], d["provenance"]) for d in drawn] == [
        (fd.CONTAINER_TITLE, "draft", "system_draft")]
    full = architect.get(f"/api/v1/projects/{env.project}/work/items/{drawn[0]['id']}").json()
    moved = {**full["body"], "notes": "Checked by the architect"}
    r = architect.put(f"/api/v1/projects/{env.project}/work/items/{drawn[0]['id']}", headers=h, json={
        "expected_version": full["latest_version"], "body": moved, "reason": "checked"})
    assert r.status_code == 200, r.text
    with Session(env.engine) as db:
        project = db.get(Project, uuid.UUID(env.project))
        work.propose(db, project, "solution_architect", agent="nfr-design-lead", kind="component", title="mailer",
                     body={"responsibility": "Sends email", "type": "service"}, sources=[]).status = "approved"
        db.flush()
        assert fd.architecture_drafts(db, project) == []  # the architect's version wins
        db.commit()


def test_a_component_is_external_only_by_its_name():
    planned, _ = fd.plan("nfr_design", {"components": {
        "winner_selection": {"description": "Picks a winner from the registered emails"},
        "email_service": {"description": "Sends the emails"},
        "draw_page": {"description": "The page with the wheel", "dependencies": ["winner_selection"]}}})
    types = {t: b["type"] for _, _, t, b in planned}
    assert types == {"winner selection": "service", "email service": "external", "draw page": "frontend"}
    assert next(b for _, _, t, b in planned if t == "draw page")["interfaces"] == "Depends on: winner selection"
