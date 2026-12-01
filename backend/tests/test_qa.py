"""Phase 3a: QA & Security records, manual test runs and the defect board.

Covers: test cases with structured steps, suites, runs bound to exact case versions and to a commit, honest results
(no pass while a step failed), evidence in storage, frozen completed runs; the board's transitions and who may make
each one, a fix that needs a reviewed change set, a retest that must pass on the fixed build and cannot be verified by
the person who fixed it; defects reported by tickets and the client landing on the board; the migration of earlier
defects; and who can read what (administrators refused, the client refused). Git is simulated (tests/test_devai.py)."""

import importlib.util
import pathlib
import uuid

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.qa.models import Defect, DefectEvent
from app.work.models import WorkItem
from tests.test_devai import _team, git  # noqa: F401  (fixtures)
from tests.test_meetings import managed, s3  # noqa: F401  (fixtures)
from tests.test_pm import _person, _signed_in

STEPS = [{"action": "Open the booking page", "expected": "The calendar shows"},
         {"action": "Pick tomorrow at 10:00 and confirm", "expected": "A booking reference is shown"}]


def _qa_team(managed, engine, git):  # noqa: F811
    t = _team(managed, engine)
    c, h = t["admin"]
    quinn = _person(c, h, t["org"], "quinn@example.com", "member", ["qa_security"])
    tess = _person(c, h, t["org"], "tess@example.com", "member", ["qa_security"])
    t["qa"], t["qa2"] = _signed_in(managed, quinn), _signed_in(managed, tess)
    t["dev_id"] = t["dev"][0].get("/api/v1/auth/me").json()["user"]["id"]
    t["qa_id"] = t["qa"][0].get("/api/v1/auth/me").json()["user"]["id"]
    return t


def _case(t, title="Book an appointment", steps=STEPS, **extra):
    q, qh = t["qa"]
    r = q.post(f"{t['base']}/work/qa_security/items", headers=qh, json={
        "kind": "test_case", "title": title,
        "body": {"objective": "A patient can book", "steps": steps, "test_type": "functional", **extra}})
    assert r.status_code == 201, r.text
    return r.json()


def _fix(t, path="booking.py"):
    """The developer commits a fix on a branch and opens a change set; the other developer approves and merges."""
    d, dh = t["dev"]
    o, oh = t["other"]
    url = f"{t['base']}/repository"
    assert d.post(f"{url}/commits", headers=dh, json={"branch": "fix/booking", "message": "Fix booking",
                                                       "files": [{"path": path, "content": "ok = True\n"}]}
                  ).status_code == 201
    cs = d.post(f"{url}/change-sets", headers=dh, json={"branch": "fix/booking", "title": "Fix booking"}).json()
    return cs, url, (o, oh)


def test_test_cases_suites_and_an_honest_manual_run(managed, engine, git, s3):  # noqa: F811
    t = _qa_team(managed, engine, git)
    q, qh = t["qa"]
    base = t["base"]
    # Structured steps are checked on every version.
    bad = q.post(f"{base}/work/qa_security/items", headers=qh, json={
        "kind": "test_case", "title": "No steps", "body": {"objective": "x", "steps": [{"expected": "y"}],
                                                          "test_type": "functional"}})
    assert bad.status_code == 422 and "steps" in str(bad.json())
    case = _case(t)
    other = _case(t, "Cancel a booking", [{"action": "Cancel it", "expected": "It is cancelled"}])
    assert case["key"] == "TC-001" and other["key"] == "TC-002"
    suite = q.post(f"{base}/work/qa_security/items", headers=qh, json={
        "kind": "test_suite", "title": "Booking smoke",
        "body": {"suite_type": "suite", "cases": ["TC-001", "TC-002"]}}).json()
    # Only QA runs tests; the developer and the administrator cannot.
    d, dh = t["dev"]
    assert d.post(f"{base}/qa/runs", headers=dh, json={"suite_id": suite["id"]}).status_code == 403
    a, ah = t["admin"]
    assert a.post(f"{base}/qa/runs", headers=ah, json={"suite_id": suite["id"]}).status_code == 403
    assert a.get(f"{base}/qa/runs").status_code == 403
    client, _ = t["client"]
    assert client.get(f"{base}/qa/defects").status_code in (403, 404)

    run = q.post(f"{base}/qa/runs", headers=qh, json={"title": "Smoke", "suite_id": suite["id"]})
    assert run.status_code == 201, run.text
    run = run.json()
    assert run["commit_sha"] == git.heads["main"] and run["commit_source"] == "main"
    assert [r["case_key"] for r in run["results"]] == ["TC-001", "TC-002"]
    first = run["results"][0]
    assert first["case_version"] == 1 and len(first["steps"]) == 2 and first["status"] == "not_run"
    url = f"{base}/qa/runs/{run['id']}/results/{first['id']}"
    # A pass with a failed step is refused; a failure must say what happened.
    lie = q.put(url, headers=qh, json={"status": "passed", "steps": [{"actual": "ok", "status": "passed"},
                                                                      {"actual": "error", "status": "failed"}]})
    assert lie.status_code == 422 and lie.json()["code"] == "not_all_passed"
    vague = q.put(url, headers=qh, json={"status": "failed", "steps": [{"actual": "", "status": "passed"},
                                                                        {"actual": "", "status": "failed"}]})
    assert vague.json()["code"] == "say_what_happened"
    short = q.put(url, headers=qh, json={"status": "failed", "steps": [{"actual": "x", "status": "failed"}]})
    assert short.json()["code"] == "steps_mismatch"
    failed = q.put(url, headers=qh, json={"status": "failed", "notes": "Seen on Chrome", "steps": [
        {"actual": "Calendar shows", "status": "passed"}, {"actual": "Error 500 on confirm", "status": "failed"}]})
    assert failed.status_code == 200 and failed.json()["results"][0]["executed_by"]
    # Evidence goes to storage with its hash; scripts and HTML are refused.
    shot = b"\x89PNG\r\n\x1a\n" + b"0" * 64
    up = q.post(f"{url}/evidence?filename=confirm error.png", headers={**qh, "Content-Type": "image/png"}, content=shot)
    assert up.status_code == 201, up.text
    assert q.post(f"{url}/evidence?filename=x.html", headers={**qh, "Content-Type": "text/html"},
                  content=b"<script>").status_code == 415
    got = q.get(f"{base}/qa/evidence/{up.json()['id']}")
    assert got.status_code == 200 and got.content == shot and got.headers["x-content-type-options"] == "nosniff"
    # Editing the case later does not change what this run recorded: it stays bound to version 1.
    q.put(f"{base}/work/items/{case['id']}", headers=qh, json={"expected_version": 1, "title": "Book an appointment",
                                                                "body": {"objective": "Changed", "steps": STEPS,
                                                                         "test_type": "functional"}})
    done = q.post(f"{base}/qa/runs/{run['id']}/complete", headers=qh).json()
    assert done["status"] == "completed"
    assert done["summary"] == {"total": 2, "not_run": 1, "passed": 0, "failed": 1, "blocked": 0, "skipped": 0}
    assert done["results"][0]["case_version"] == 1
    frozen = q.put(url, headers=qh, json={"status": "passed", "steps": [{"actual": "ok", "status": "passed"}] * 2})
    assert frozen.status_code == 409 and frozen.json()["code"] == "run_finished"
    # The PM and the developers read runs.
    assert d.get(f"{base}/qa/runs/{run['id']}").status_code == 200
    with Session(engine) as db:
        events = [e for (e,) in db.execute(text(
            "select event_type from audit_events where project_id = :p and event_type like 'qa.%' order by id"),
            {"p": t["project"]})]
    assert events == ["qa.run_started", "qa.evidence_added", "qa.run_completed"]


def test_unconfirmed_ai_cases_and_runs_without_a_repository_are_refused(managed, engine, git):  # noqa: F811
    t = _qa_team(managed, engine, git)
    q, qh = t["qa"]
    case = _case(t)
    with Session(engine) as db:
        item = db.get(WorkItem, uuid.UUID(case["id"]))
        item.provenance = "ai_suggestion"
        db.commit()
    r = q.post(f"{t['base']}/qa/runs", headers=qh, json={"case_ids": [case["id"]]})
    assert r.status_code == 409 and r.json()["code"] == "case_not_approved"
    with Session(engine) as db:
        db.execute(text("update repositories set status = 'creating' where project_id = :p"), {"p": t["project"]})
        db.commit()
    other = _case(t, "Another")
    assert q.post(f"{t['base']}/qa/runs", headers=qh, json={"case_ids": [other["id"]]}).json()["code"] == \
        "no_repository"


def test_a_defect_goes_to_the_developer_and_back(managed, engine, git, s3):  # noqa: F811
    t = _qa_team(managed, engine, git)
    q, qh = t["qa"]
    d, dh = t["dev"]
    o, oh = t["other"]
    base = t["base"]
    case = _case(t)
    run = q.post(f"{base}/qa/runs", headers=qh, json={"case_ids": [case["id"]]}).json()
    result = run["results"][0]
    q.put(f"{base}/qa/runs/{run['id']}/results/{result['id']}", headers=qh, json={"status": "failed", "steps": [
        {"actual": "Calendar shows", "status": "passed"}, {"actual": "Error 500", "status": "failed"}]})
    # Defects are reported on the board, not as plain records.
    plain = q.post(f"{base}/work/qa_security/items", headers=qh, json={
        "kind": "defect", "title": "x", "body": {"actual": "x", "severity": "low"}})
    assert plain.json()["code"] == "use_defect_board"
    assert d.post(f"{base}/qa/defects", headers=dh, json={"title": "x", "body": {"actual": "x", "severity": "low"}}
                  ).status_code == 403
    made = q.post(f"{base}/qa/defects", headers=qh, json={
        "title": "Booking confirm fails", "from_result_id": result["id"],
        "body": {"actual": "Error 500 on confirm", "expected": "A reference", "severity": "high"}})
    assert made.status_code == 201, made.text
    defect = made.json()
    assert defect["key"] == "DEF-001" and defect["state"] == "new" and defect["found_in_run"] == 1
    assert defect["body"]["found_in_sha"] == run["commit_sha"]
    move = f"{base}/qa/defects/{defect['id']}/move"

    def go(who, to, **kw):
        c, h = who
        return c.post(move, headers=h, json={"to": to, **kw})

    assert go(t["qa"], "fixed").json()["code"] == "invalid_transition"  # only along the board
    assert go(t["dev"], "triaged").status_code == 403  # QA triages
    assert go(t["qa"], "triaged").json()["state"] == "triaged"
    assert go(t["qa"], "assigned").json()["code"] == "assignee_required"
    analyst_id = t["analyst"][0].get("/api/v1/auth/me").json()["user"]["id"]
    assert go(t["qa"], "assigned", assignee=analyst_id).json()["code"] == "assignee_required"  # not a developer
    assert go(t["qa"], "assigned", assignee=t["dev_id"]).json()["assignee"]
    assert go(t["other"], "in_progress").status_code == 403  # only the assignee
    assert go(t["qa"], "in_progress").status_code == 403
    assert go(t["dev"], "in_progress").json()["state"] == "in_progress"
    mine = d.get(f"{base}/qa/defects?mine=true").json()
    assert [x["key"] for x in mine["defects"]] == ["DEF-001"] and mine["you"]["developer"] is True
    assert go(t["dev"], "fixed").json()["code"] == "change_set_required"
    cs, url, (o, oh) = _fix(t)
    fixed = go(t["dev"], "fixed", change_set_id=cs["id"])
    assert fixed.status_code == 200 and fixed.json()["fixed_in_sha"] == cs["head_sha"]
    # The fix is retested only after code review.
    assert go(t["dev"], "ready_for_retest").json()["code"] == "fix_not_reviewed"
    o.post(f"{url}/change-sets/{cs['id']}/decision", headers=oh, json={"decision": "approve",
                                                                         "reviewed_sha": cs["head_sha"]})
    assert o.post(f"{url}/change-sets/{cs['id']}/merge", headers=oh).status_code == 200
    ready = go(t["dev"], "ready_for_retest")
    assert ready.status_code == 200 and ready.json()["fixed_in_sha"] == git.heads["main"]
    assert go(t["qa"], "retesting").json()["state"] == "retesting"
    # A passing result is needed, on the fixed build.
    assert go(t["qa"], "closed").json()["code"] == "retest_result_required"
    old = go(t["qa"], "closed", result_id=result["id"])
    assert old.json()["code"] == "retest_not_passed"
    retest = q.post(f"{base}/qa/runs", headers=qh, json={"title": "Retest DEF-001", "case_ids": [case["id"]]}).json()
    assert retest["commit_sha"] == git.heads["main"]
    passed = retest["results"][0]
    q.put(f"{base}/qa/runs/{retest['id']}/results/{passed['id']}", headers=qh, json={"status": "passed", "steps": [
        {"actual": "Calendar shows", "status": "passed"}, {"actual": "Reference BK-1 shown", "status": "passed"}]})
    q.post(f"{base}/qa/runs/{retest['id']}/complete", headers=qh)
    # Reopen once (the note is required), then the full way round again to a close.
    assert go(t["qa"], "reopened").json()["code"] == "note_required"
    assert go(t["qa"], "reopened", note="Still fails on Safari").json()["state"] == "reopened"
    assert go(t["dev"], "in_progress").json()["state"] == "in_progress"
    assert go(t["dev"], "fixed", change_set_id=cs["id"]).status_code == 200
    assert go(t["qa"], "ready_for_retest").status_code == 200  # QA may also send it to retest
    go(t["qa"], "retesting")
    closed = go(t["qa"], "closed", result_id=passed["id"])
    assert closed.status_code == 200, closed.text
    out = closed.json()
    assert out["state"] == "closed" and out["retest_run"] == 2
    assert [h["to"] for h in out["history"]] == ["new", "triaged", "assigned", "in_progress", "fixed",
                                                 "ready_for_retest", "retesting", "reopened", "in_progress", "fixed",
                                                 "ready_for_retest", "retesting", "closed"]
    assert out["history"][-1]["sha"] == git.heads["main"]
    with Session(engine) as db:
        notes = [n for (n,) in db.execute(text("select message from notifications where kind like 'defect:%'"))]
    assert any("assigned to you" in n for n in notes) and any("ready for retest" in n for n in notes)
    assert any("reopened" in n for n in notes)


def test_the_fixer_never_verifies_their_own_fix(managed, engine, git):  # noqa: F811
    """A person who is both QA and a developer cannot close a defect they fixed."""
    t = _qa_team(managed, engine, git)
    c, h = t["admin"]
    both = _person(c, h, t["org"], "bo@example.com", "member", ["qa_security", "software_developer"])
    b, bh = _signed_in(managed, both)
    b_id = b.get("/api/v1/auth/me").json()["user"]["id"]
    base = t["base"]
    case = _case(t)
    defect = b.post(f"{base}/qa/defects", headers=bh, json={"title": "Broken", "body": {"actual": "x",
                                                                                       "severity": "low"}}).json()
    move = f"{base}/qa/defects/{defect['id']}/move"
    for to, kw in [("triaged", {}), ("assigned", {"assignee": b_id}), ("in_progress", {})]:
        assert b.post(move, headers=bh, json={"to": to, **kw}).status_code == 200
    d, dh = t["dev"]
    url = f"{base}/repository"
    b.post(f"{url}/commits", headers=bh, json={"branch": "fix/x", "message": "Fix",
                                               "files": [{"path": "x.py", "content": "x = 1\n"}]})
    cs = b.post(f"{url}/change-sets", headers=bh, json={"branch": "fix/x", "title": "Fix"}).json()
    d.post(f"{url}/change-sets/{cs['id']}/decision", headers=dh, json={"decision": "approve",
                                                                         "reviewed_sha": cs["head_sha"]})
    for to, kw in [("fixed", {"change_set_id": cs["id"]}), ("ready_for_retest", {}), ("retesting", {})]:
        assert b.post(move, headers=bh, json={"to": to, **kw}).status_code == 200, to
    q, qh = t["qa"]
    run = q.post(f"{base}/qa/runs", headers=qh, json={"case_ids": [case["id"]], "change_set_id": cs["id"]}).json()
    assert run["commit_sha"] == cs["head_sha"] and run["commit_source"].startswith("change set #")
    res = run["results"][0]
    q.put(f"{base}/qa/runs/{run['id']}/results/{res['id']}", headers=qh, json={
        "status": "passed", "steps": [{"actual": "ok", "status": "passed"}] * 2})
    own = b.post(move, headers=bh, json={"to": "closed", "result_id": res["id"]})
    assert own.status_code == 403 and own.json()["code"] == "self_verification"
    assert q.post(move, headers=qh, json={"to": "closed", "result_id": res["id"]}).json()["state"] == "closed"


def test_reported_defects_land_on_the_board(managed, engine, git):  # noqa: F811
    t = _qa_team(managed, engine, git)
    base = t["base"]
    # A ticket of kind defect.
    a, ah = t["analyst"]
    portal = base.replace("/api/v1/projects/", "/api/v1/portal/projects/")
    r = a.post(f"{portal}/tickets", headers=ah, json={"title": "Login button does nothing", "body": "On the home page",
                                                     "kind": "defect", "profile": "qa_security"})
    assert r.status_code in (200, 201), r.text
    board = t["qa"][0].get(f"{base}/qa/defects").json()
    assert [(x["key"], x["state"], x["source"]) for x in board["defects"]] == [
        ("DEF-001", "new", {"ticket": 1})]
    comments = a.get(f"{portal}/tickets/{r.json()['id']}").json()["comments"]
    assert any("DEF-001" in c["body"] for c in comments)
    with Session(engine) as db:
        first = db.get(Defect, uuid.UUID(board["defects"][0]["id"]))
        assert first.state == "new"
        ev = db.execute(select(DefectEvent).where(DefectEvent.defect_item_id == first.item_id)).scalars().all()
        assert [e.to_state for e in ev] == ["new"] and ev[0].actor_user_id is None


def test_the_migration_moves_earlier_defects_onto_the_board(managed, engine, git):  # noqa: F811
    t = _qa_team(managed, engine, git)
    with Session(engine) as db:
        db.execute(text(
            "insert into tickets (id, organization_id, project_id, number, title, body, kind, profile_key, "
            "raised_by, status) select :i, organization_id, id, 7, 'Old crash', 'It crashed', 'defect', "
            "'qa_security', :u, 'open' from projects where id = :p"),
            {"i": uuid.uuid4(), "u": t["qa_id"], "p": t["project"]})
        db.commit()
    path = pathlib.Path(__file__).resolve().parents[1] / "migrations" / "versions" / "0039_qa_workbench.py"
    spec = importlib.util.spec_from_file_location("m0039", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    class Op:
        def __init__(self, conn):
            self.conn = conn

        def get_bind(self):
            return self.conn

    with engine.begin() as conn:
        module.op = Op(conn)
        module._move_defects_to_board()
    board = t["qa"][0].get(f"{t['base']}/qa/defects").json()["defects"]
    moved = [x for x in board if x["source"] == {"ticket": 7}]
    assert len(moved) == 1 and moved[0]["state"] == "new" and moved[0]["key"].startswith("DEF-")
    full = t["qa"][0].get(f"{t['base']}/qa/defects/{moved[0]['id']}").json()
    assert full["body"]["actual"] == "It crashed" and full["history"][0]["by"] == "Platform"
    item = t["qa"][0].get(f"{t['base']}/work/items/{moved[0]['id']}").json()
    assert item["kind"] == "defect" and item["versions"][0]["author_type"] == "system"
