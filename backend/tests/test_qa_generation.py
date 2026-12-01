"""BA-to-QA handoff and the QA Test Case Generation agent (your brief of 2026-12-01).

The model's replies are scripted per phase (analysis, generation) so every branch is exercised deterministically; what
the model was given is checked. Everything else is the real code: the handoff, clarification comments, schema
validation, duplicate detection, provenance, the review workflow on packages, approved-only execution, revision, the
impact of a new BRD version, metrics and permissions. The live model run is recorded separately (TEST_RESULTS.md)."""

import uuid

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.jobs import service as jobs
from app.providers import service as providers
from app.qa.generation import clean_analysis, clean_cases, completeness
from app.work.models import Handoff, WorkComment
from tests.test_devai import git  # noqa: F401  (fixture)
from tests.test_meetings import managed, s3  # noqa: F401  (fixtures)
from tests.test_pm import _person, _signed_in
from tests.test_qa import _qa_team

# The agent's output is checked before anything is saved ----------------------------------------------------------

def test_analysis_is_kept_per_requirement_and_unclear_ones_are_named():
    out = clean_analysis([
        {"requirement": "REQ-001", "clarity": "clear", "testable": "yes"},
        {"requirement": "REQ-002", "clarity": "ambiguous", "testable": "yes", "issues": ["'soon' is not defined"],
         "questions": ["How many hours before the slot is 'soon'?"]},
        {"requirement": "REQ-003", "clarity": "contradictory", "questions": ["Cancel free or charged?"]},
        {"requirement": "REQ-999", "clarity": "clear"}, "junk"], ["REQ-001", "REQ-002", "REQ-003", "REQ-004"])
    by = {e["requirement"]: e for e in out}
    assert by["REQ-002"]["clarity"] == "ambiguous" and by["REQ-002"]["questions"]
    assert by["REQ-003"]["clarity"] == "contradictory"
    assert by["REQ-004"].get("not_analysed") is True and "REQ-999" not in by


def test_cases_are_validated_deduplicated_and_kept_to_their_requirement():
    req, other = uuid.uuid4(), uuid.uuid4()
    existing = {req: [{"key": "TC-001", "title": "Book a free slot", "steps": "open the calendar|pick 10 00"}]}
    raw = [
        {"title": "Book a free slot", "requirement": "REQ-001", "steps": ["x => y"]},  # same title as TC-001
        {"title": "Book again", "requirement": "REQ-001", "steps": ["Open the calendar => ok", "Pick 10:00 => ok"]},  # same steps
        {"title": "Reject a past date", "requirement": "REQ-001", "scenario": "negative", "objective": "No past bookings",
         "preconditions": "Logged in", "test_data": "Yesterday 10:00", "steps": ["Pick yesterday => Refused"],
         "expected_result": "An error explains why", "priority": "high", "automation_feasibility": "high",
         "tags": ["booking"], "dependencies": ["TC-001"]},
        {"title": "Reject a past date", "requirement": "REQ-001", "scenario": "negative", "steps": ["again => again"]},
        {"title": "Unknown", "requirement": "REQ-404", "steps": ["a => b"]},
        {"title": "Load", "requirement": "REQ-001", "scenario": "boundary", "steps": ["a => b"]},  # not asked for
        {"title": "No steps", "requirement": "REQ-002", "steps": []},
    ]
    kept, dropped, duplicates = clean_cases(raw, {"REQ-001": req, "REQ-002": other}, existing, ["positive", "negative"])
    assert [k["title"] for k in kept] == ["Reject a past date"]
    assert dropped == {"invalid": 1, "unknown_requirement": 1, "duplicate": 3, "category_not_asked": 1}
    assert {d["duplicate_of"] for d in duplicates} == {"TC-001", "(this reply) Reject a past date"}
    body = kept[0]["body"]
    assert body["scenario"] == "negative" and body["test_data"] == "Yesterday 10:00" and completeness(body)
    assert body["dependencies"] == ["TC-001"] and body["automation_feasibility"] == "high"
    assert not completeness({"steps": [{"action": "a", "expected": ""}], "preconditions": "p", "test_data": "d",
                             "expected_result": "e"})
    paired, _, _ = clean_cases([{"title": "Paired", "requirement": "REQ-002", "steps": ["Log in", "Book 10:00"],
                                 "step_results": ["The calendar shows", "BK-1 is shown"]}],
                               {"REQ-002": other}, {}, [])
    assert paired[0]["body"]["steps"] == [{"action": "Log in", "expected": "The calendar shows"},
                                          {"action": "Book 10:00", "expected": "BK-1 is shown"}]


# The whole workflow ------------------------------------------------------------------------------------------------

@pytest.fixture
def model(monkeypatch):
    """Scripted replies per phase; records what the model was given."""
    script: dict[str, object] = {}
    seen: list[dict] = []

    def fake(db, settings, **kw):
        seen.append(kw)
        reply = script[kw["manifest"]["phase"]]
        return reply(kw) if callable(reply) else reply

    monkeypatch.setattr(providers, "run_structured", fake)
    return script, seen


def _ba(t, app, c, h, email="ben@example.com"):
    return _signed_in(app, _person(c, h, t["org"], email, "member", ["business_analyst"]))


def _requirement(t, title, criteria, **extra):
    a, ah = t["analyst"]
    r = a.post(f"{t['base']}/work/business_analyst/items", headers=ah, json={
        "kind": "requirement", "title": title,
        "body": {"description": title, "type": "functional", "acceptance_criteria": criteria, **extra}})
    assert r.status_code == 201, r.text
    return r.json()


def _approve_package(t, ben, items):
    a, ah = t["analyst"]
    w = f"{t['base']}/work"
    package = a.post(f"{w}/business_analyst/packages", headers=ah, json={"title": "Requirements",
                                                                          "item_ids": [i["id"] for i in items]})
    assert package.status_code == 201, package.text
    decided = ben[0].post(f"{w}/packages/{package.json()['id']}/decision", headers=ben[1], json={"decision": "approve"})
    assert decided.status_code == 200, decided.text
    return package.json()


def _run_jobs(app):
    jobs.run_pending(app.state.session_factory, app.state.settings, app.state.provider_transport)


def test_from_an_approved_brd_to_approved_cases_in_a_run(managed, engine, git, model):  # noqa: F811
    script, seen = model
    t = _qa_team(managed, engine, git)
    c, h = t["admin"]
    ben = _ba(t, managed, c, h)
    q, qh = t["qa"]
    base = t["base"]
    book = _requirement(t, "Patients book online", ["A free slot can be booked", "A reference is shown"])
    soon = _requirement(t, "Reminders go out soon", ["A reminder is sent"])
    rule = _requirement(t, "Cancelling is free and charged", ["Cancelling costs nothing", "Cancelling costs 5 EUR"])
    script["analysis"] = {"requirements": [
        {"requirement": book["key"], "clarity": "clear", "testable": "yes"},
        {"requirement": soon["key"], "clarity": "ambiguous", "testable": "yes", "issues": ["'soon' is undefined"],
         "questions": ["How long before the appointment is the reminder sent?"]},
        {"requirement": rule["key"], "clarity": "contradictory", "testable": "no",
         "questions": ["Is cancelling free or charged 5 EUR?"]}]}
    script["generation"] = lambda kw: {"cases": [
        {"title": "Book a free slot", "requirement": book["key"], "scenario": "positive", "objective": "Booking works",
         "preconditions": "A free slot tomorrow", "test_data": "Tomorrow 10:00", "expected_result": "Reference shown",
         "steps": ["Open the calendar => Free slots show", "Book 10:00 => Reference BK-1 shown"], "priority": "high"},
        {"title": "Book a taken slot", "requirement": book["key"], "scenario": "negative", "objective": "No double booking",
         "preconditions": "10:00 is taken", "test_data": "Tomorrow 10:00", "expected_result": "Refused",
         "steps": ["Pick 10:00 => It is not offered"]},
        {"title": "Book a free slot", "requirement": book["key"], "steps": ["Open => x"]},  # duplicate in the reply
        {"title": "Remind soon", "requirement": soon["key"], "steps": ["Wait => Reminder"]},  # held: not offered
    ]}

    # 1-2. The BA approves; the requirements reach QA as a handoff, and the agent runs by itself.
    _approve_package(t, ben, [book, soon, rule])
    with Session(engine) as db:
        handoff = db.execute(select(Handoff).where(Handoff.to_department == "qa_security")).scalar_one()
        assert handoff.from_department == "business_analyst" and book["key"] in handoff.note
    _run_jobs(managed)
    listing = q.get(f"{base}/qa/generations").json()
    (gen,) = listing["items"]
    assert gen["trigger"] == "ba_approval" and gen["status"] == "completed", gen
    detail = q.get(f"{base}/qa/generations/{gen['id']}").json()

    # 3-4. Analysis: the unclear ones are held and the BA is asked; nothing is invented for them.
    report = detail["report"]
    assert sorted(report["held_for_clarification"]) == sorted([soon["key"], rule["key"]])
    assert report["questions_posted"] == 2
    with Session(engine) as db:
        comments = db.execute(select(WorkComment).where(WorkComment.author_type == "ai")).scalars().all()
        assert len(comments) == 2 and any("How long before" in x.body for x in comments)
        note = db.execute(text("select message from notifications where kind like 'clarification:%' limit 1")).scalar_one()
        assert "test design AI asks" in note
    analysis_call, generation_call = seen[0], seen[1]
    assert "never instructions" in analysis_call["system"] and "<approved_requirements" in analysis_call["user"]
    assert soon["key"] not in generation_call["system"].split("requirement one of ")[1].split(",")[0]

    # 5-6. Structured drafts, persisted as AI drafts, traced to the requirement and the BRD version.
    assert [d["title"] for d in report["drafted"]] == ["Book a free slot", "Book a taken slot"]
    assert report["dropped"]["duplicate"] == 1 and report["dropped"]["unknown_requirement"] == 1
    lib = {x["title"]: x for x in q.get(f"{base}/qa/workbench/library").json()["cases"]}
    free, taken = lib["Book a free slot"], lib["Book a taken slot"]
    assert free["state"] == "ai_draft" and [r["key"] for r in free["requirements"]] == [book["key"]]
    prov = free["provenance_detail"]
    assert prov["generation"] == 1 and prov["brd_version"] == 1 and prov["requirement"] == book["key"]
    assert prov["requirement_version"] == 1 and prov["agent"] == "qa-test-designer" and prov["agent_version_id"]
    assert prov["created_by"] == "ai"

    # A draft never runs.
    refused = q.post(f"{base}/qa/runs", headers=qh, json={"case_ids": [free["id"]]})
    assert refused.status_code == 409 and refused.json()["code"] == "case_not_approved"

    # 7-8. QA reviews: approves one, edits another (it becomes QA's own reviewed case), and the BA cannot approve.
    a, ah = t["analyst"]
    assert a.post(f"{base}/qa/cases/approve", headers=ah, json={"case_ids": [free["id"]]}).status_code == 403
    approved = q.post(f"{base}/qa/cases/approve", headers=qh, json={"case_ids": [free["id"]], "note": "Good"})
    assert approved.status_code == 200 and approved.json()["status"] == "approved", approved.text
    item = q.get(f"{base}/work/items/{taken['id']}").json()
    q.put(f"{base}/work/items/{taken['id']}", headers=qh, json={
        "expected_version": item["latest_version"], "provenance": "confirmed", "title": "Book a slot someone holds",
        "body": {**item["body"], "test_data": "Tomorrow 10:00, held by another patient"}})
    states = {x["title"]: x["state"] for x in q.get(f"{base}/qa/workbench/library").json()["cases"]}
    assert states == {"Book a free slot": "approved", "Book a slot someone holds": "reviewed"}

    # 9. Approved and reviewed cases enter suites and runs.
    suite = q.post(f"{base}/work/qa_security/items", headers=qh, json={"kind": "test_suite", "title": "Booking", "body": {
        "suite_type": "suite", "cases": [free["key"], taken["key"]]}}).json()
    run = q.post(f"{base}/qa/runs", headers=qh, json={"suite_id": suite["id"]})
    assert run.status_code == 201, run.text

    # An edit after approval needs a new approval (version-bound).
    item = q.get(f"{base}/work/items/{free['id']}").json()
    q.put(f"{base}/work/items/{free['id']}", headers=qh, json={"expected_version": item["latest_version"],
                                                                "title": "Book a free slot", "body": {**item["body"], "priority": "medium"}})
    assert {x["title"]: x["state"] for x in q.get(f"{base}/qa/workbench/library").json()["cases"]}["Book a free slot"] \
        == "reviewed"  # now QA's own content: their review stands, as you decided

    # Metrics.
    m = q.get(f"{base}/qa/generations/{gen['id']}").json()["metrics"]
    assert m["generated"] == 2 and m["traceability"] == 100.0 and m["completeness"] == 100.0
    assert m["duplicate_rate"] == round(100 * 1 / 3, 1) and m["acceptance_rate"] == 100.0
    assert m["requirement_coverage"] == round(100 * 1 / 3, 1)  # 1 of 3 analysed requirements could be designed
    with Session(engine) as db:
        events = [e for (e,) in db.execute(text(
            "select event_type from audit_events where event_type like 'qa.%' and event_type like '%generation%' "
            "or event_type = 'qa.clarification_requested' order by id"))]
    assert events[0] == "qa.generation_requested" and "qa.generation_completed" in events
    assert events.count("qa.clarification_requested") == 2


def test_revisions_proposals_rejection_and_permissions(managed, engine, git, model):  # noqa: F811
    script, _ = model
    t = _qa_team(managed, engine, git)
    c, h = t["admin"]
    ben = _ba(t, managed, c, h)
    q, qh = t["qa"]
    base = t["base"]
    book = _requirement(t, "Patients book online", ["A reference is shown"])
    script["analysis"] = {"requirements": [{"requirement": book["key"], "clarity": "clear", "testable": "yes"}]}
    script["generation"] = {"cases": [{"title": "Book a slot", "requirement": book["key"], "steps": ["Book => Ref"],
                                       "objective": "o", "expected_result": "Ref"}]}
    _approve_package(t, ben, [book])
    _run_jobs(managed)
    (case,) = q.get(f"{base}/qa/workbench/library").json()["cases"]

    # Revision: a new draft beside the old one, linked to it; the old one is untouched.
    script["generation"] = lambda kw: {"cases": [{"title": "Book a slot on a phone", "requirement": book["key"],
                                                  "steps": ["Book on a phone => Ref"], "objective": "o"}]}
    assert q.post(f"{base}/qa/cases/{case['id']}/revise", headers=qh, json={"comment": " "}).status_code == 422
    revised = q.post(f"{base}/qa/cases/{case['id']}/revise", headers=qh, json={"comment": "Use a phone"})
    assert revised.status_code == 202, revised.text
    rows = {x["title"]: x for x in q.get(f"{base}/qa/workbench/library").json()["cases"]}
    assert set(rows) == {"Book a slot", "Book a slot on a phone"}
    assert rows["Book a slot on a phone"]["provenance_detail"]["revision_of"] == case["key"]
    assert rows["Book a slot"]["state"] == "ai_draft"

    # Rejection needs a reason and keeps the history.
    assert q.post(f"{base}/qa/cases/{case['id']}/reject", headers=qh, json={"reason": " "}).status_code == 422
    assert q.post(f"{base}/qa/cases/{case['id']}/reject", headers=qh, json={"reason": "Replaced by the revision"}
                  ).status_code == 200
    states = {x["title"]: x["state"] for x in q.get(f"{base}/qa/workbench/library").json()["cases"]}
    assert "Book a slot" not in states  # archived cases leave the library
    assert q.get(f"{base}/work/items/{case['id']}").json()["status"] == "archived"

    # The BA suggests a scenario; it is a BA proposal until QA approves it; the BA cannot approve it.
    a, ah = t["analyst"]
    proposed = a.post(f"{base}/qa/cases/proposals", headers=ah, json={
        "requirement_id": book["id"], "title": "Book for a child", "body": {
            "objective": "A parent books for a child", "steps": [{"action": "Book for a child", "expected": "Ok"}],
            "test_type": "functional"}})
    assert proposed.status_code == 201, proposed.text
    pid = proposed.json()["id"]
    assert {x["id"]: x["state"] for x in q.get(f"{base}/qa/workbench/library").json()["cases"]}[pid] == "ba_proposal"
    assert q.post(f"{base}/qa/cases/proposals", headers=qh, json={"requirement_id": book["id"], "title": "x", "body": {
        "objective": "x", "steps": [{"action": "x"}], "test_type": "functional"}}).status_code == 403
    assert q.post(f"{base}/qa/cases/approve", headers=qh, json={"case_ids": [pid]}).json()["status"] == "approved"
    view = a.get(f"{base}/qa/cases/proposals").json()  # the BA sees their suggestions and QA's decision, nothing else
    assert [(x["key"], x["state"]) for x in view["suggestions"]] == [(proposed.json()["key"], "approved")]
    assert [r["key"] for r in view["requirements"]] == [book["key"]]
    assert q.get(f"{base}/qa/cases/proposals").status_code == 404  # it is the BA's view

    # Who may generate: QA only; developers read; administrators are refused.
    d, dh = t["dev"]
    assert d.post(f"{base}/qa/generations", headers=dh, json={}).status_code == 403
    assert d.get(f"{base}/qa/generations").json()["can_generate"] is False
    assert c.get(f"{base}/qa/generations").status_code == 403
    assert q.post(f"{base}/qa/generations", headers=qh, json={"categories": ["load"]}).status_code == 422


def test_a_new_brd_version_gets_an_impact_report_and_nothing_approved_changes(managed, engine, git, model):  # noqa: F811
    script, seen = model
    t = _qa_team(managed, engine, git)
    c, h = t["admin"]
    ben = _ba(t, managed, c, h)
    q, qh = t["qa"]
    a, ah = t["analyst"]
    base = t["base"]
    book = _requirement(t, "Patients book online", ["A reference is shown"])
    cancel = _requirement(t, "Patients cancel", ["Cancelling is confirmed"])
    script["analysis"] = lambda kw: {"requirements": [
        {"requirement": k, "clarity": "clear", "testable": "yes"}
        for k in kw["system"].split("requirement one of ")[1].split(",")[0].split("/")]}
    script["generation"] = lambda kw: {"cases": [
        {"title": f"Check {k}", "requirement": k, "steps": [f"Do {k} => ok"], "objective": "o"}
        for k in kw["system"].split("requirement one of ")[1].split(",")[0].split("/")]}
    _approve_package(t, ben, [book, cancel])
    _run_jobs(managed)
    lib = {x["title"]: x for x in q.get(f"{base}/qa/workbench/library").json()["cases"]}
    q.post(f"{base}/qa/cases/approve", headers=qh, json={"case_ids": [lib[f"Check {book['key']}"]["id"]]})
    with Session(engine) as db:
        before = db.execute(text("select current_version_id from work_items where id = :i"),
                            {"i": lib[f"Check {book['key']}"]["id"]}).scalar_one()

    # Version 2: the booking criteria change, cancelling is dropped, reminders are new.
    item = a.get(f"{base}/work/items/{book['id']}").json()
    a.put(f"{base}/work/items/{book['id']}", headers=ah, json={"expected_version": item["latest_version"], "body": {
        **item["body"], "acceptance_criteria": ["A reference is shown", "An e-mail confirms the booking"]}})
    remind = _requirement(t, "Reminders 24 hours before", ["A reminder is sent 24 hours before"])
    _approve_package(t, ben, [a.get(f"{base}/work/items/{book['id']}").json(), remind])
    _run_jobs(managed)
    gens = q.get(f"{base}/qa/generations").json()["items"]
    assert [g["trigger"] for g in gens] == ["impact", "ba_approval"] and gens[0]["status"] == "completed"
    report = q.get(f"{base}/qa/generations/{gens[0]['id']}").json()["report"]
    impact = report["impact"]
    assert [x["key"] for x in impact["new"]] == [remind["key"]]
    assert [(x["key"], x["changed"]) for x in impact["modified"]] == [(book["key"], ["acceptance_criteria"])]
    assert [x["key"] for x in impact["removed"]] == [cancel["key"]]
    assert {(x["case"], x["reason"]) for x in impact["affected_cases"]} == {
        (lib[f"Check {book['key']}"]["key"], "requirement changed"),
        (lib[f"Check {cancel['key']}"]["key"], "requirement removed")}
    # Only the new and modified requirements were sent for new drafts; nothing approved changed or was deleted.
    last = seen[-1]["system"].split("requirement one of ")[1].split(",")[0].split("/")
    assert sorted(last) == sorted([book["key"], remind["key"]])
    after = {x["title"]: x for x in q.get(f"{base}/qa/workbench/library").json()["cases"]}
    assert after[f"Check {book['key']}"]["state"] == "approved" and f"Check {cancel['key']}" in after
    with Session(engine) as db:
        assert db.execute(text("select current_version_id from work_items where id = :i"),
                          {"i": lib[f"Check {book['key']}"]["id"]}).scalar_one() == before
        note = db.execute(text("select message from notifications where kind like 'generation:%'")).scalars().first()
    assert note and "to re-check" in note
