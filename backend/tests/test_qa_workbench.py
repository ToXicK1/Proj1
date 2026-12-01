"""The QA Workbench's dashboard and test library: computed from recorded results only, and respecting what QA may read
of the BA's work (approved packages only). Real API, real database; git is simulated (tests/test_devai.py)."""

from app.qa.workbench import coverage_state, pass_rate
from tests.test_devai import git  # noqa: F401  (fixture)
from tests.test_meetings import managed, s3  # noqa: F401  (fixtures)
from tests.test_pm import _person, _signed_in
from tests.test_qa import _case, _qa_team


def test_the_numbers_are_computed_honestly():
    assert pass_rate({"passed": 3, "failed": 1, "blocked": 0, "not_run": 6}) == 75.0  # not-run cases are not counted
    assert pass_rate({"not_run": 4}) is None
    assert coverage_state([]) == "not_covered"
    assert coverage_state(["passed", "failed"]) == "failing"
    assert coverage_state(["passed", "blocked"]) == "failing"
    assert coverage_state(["passed", "passed"]) == "passing"
    assert coverage_state(["passed", "not_run"]) == "not_run"


def test_the_dashboard_and_library_show_coverage_of_approved_requirements(managed, engine, git):  # noqa: F811
    t = _qa_team(managed, engine, git)
    c, h = t["admin"]
    a, ah = t["analyst"]
    ben = _signed_in(managed, _person(c, h, t["org"], "ben@example.com", "member", ["business_analyst"]))
    base = t["base"]
    w = f"{base}/work"

    def requirement(title):
        r = a.post(f"{w}/business_analyst/items", headers=ah, json={
            "kind": "requirement", "title": title, "body": {"description": title, "type": "functional"}})
        assert r.status_code == 201, r.text
        return r.json()

    book, cancel, remind = requirement("Book online"), requirement("Cancel a booking"), requirement("Reminders")
    draft = requirement("Not approved yet")
    package = a.post(f"{w}/business_analyst/packages", headers=ah, json={
        "title": "Requirements", "item_ids": [book["id"], cancel["id"], remind["id"]]}).json()
    decided = ben[0].post(f"{w}/packages/{package['id']}/decision", headers=ben[1], json={"decision": "approve"})
    assert decided.status_code == 200, decided.text

    q, qh = t["qa"]
    tc_book, tc_cancel, tc_free = _case(t, "Book a slot"), _case(t, "Cancel a slot"), _case(t, "Unlinked check")
    for case, req in ((tc_book, book), (tc_cancel, cancel)):
        assert q.post(f"{w}/items/{case['id']}/links", headers=qh,
                      json={"to_item_id": req["id"], "link_type": "tests"}).status_code == 200
    # QA cannot link to (or see) BA work that is not approved.
    assert q.post(f"{w}/items/{tc_free['id']}/links", headers=qh,
                  json={"to_item_id": draft["id"], "link_type": "tests"}).status_code in (403, 404)

    run = q.post(f"{base}/qa/runs", headers=qh, json={"case_ids": [tc_book["id"], tc_cancel["id"]]}).json()
    two = [{"actual": "ok", "status": "passed"}] * 2
    q.put(f"{base}/qa/runs/{run['id']}/results/{run['results'][0]['id']}", headers=qh,
          json={"status": "passed", "steps": two})
    q.put(f"{base}/qa/runs/{run['id']}/results/{run['results'][1]['id']}", headers=qh, json={
        "status": "failed", "steps": [{"actual": "ok", "status": "passed"}, {"actual": "Error 500", "status": "failed"}]})
    q.post(f"{base}/qa/runs/{run['id']}/complete", headers=qh)
    q.post(f"{base}/qa/defects", headers=qh, json={"title": "Cancel fails", "body": {"actual": "500", "severity": "high"}})

    dash = q.get(f"{base}/qa/workbench/dashboard")
    assert dash.status_code == 200, dash.text
    d = dash.json()
    assert [(r["number"], r["pass_rate"]) for r in d["runs"]] == [(1, 50.0)]
    assert d["runs"][0]["commit_sha"] == git.heads["main"]
    assert d["defects"] == {"open": 1, "by_state": {"new": 1}, "by_severity": {"high": 1}}
    assert d["cases"] == {"total": 3, "automated": 0, "never_run": 1}
    states = {x["key"]: x["state"] for x in d["coverage"]["items"]}
    assert states == {book["key"]: "passing", cancel["key"]: "failing", remind["key"]: "not_covered"}
    assert draft["key"] not in states  # unapproved BA work is not QA's to see
    assert d["coverage"]["requirements"] == 3 and d["coverage"]["not_covered"] == 1

    lib = q.get(f"{base}/qa/workbench/library").json()
    rows = {r["key"]: r for r in lib["cases"]}
    assert [x["key"] for x in rows[tc_book["key"]]["requirements"]] == [book["key"]]
    assert rows[tc_book["key"]]["last"] == {"status": "passed", "run": 1, "kind": "manual",
                                            "commit_sha": git.heads["main"]}
    assert rows[tc_cancel["key"]]["last"]["status"] == "failed"
    assert rows[tc_free["key"]]["last"] is None and rows[tc_free["key"]]["requirements"] == []
    assert {r["key"] for r in lib["requirements"]} == {book["key"], cancel["key"], remind["key"]}
    assert lib["can_edit"] is True

    # Who may open it: QA, the PM's read, the developers; never administrators or the client.
    d_c, _ = t["dev"]
    assert d_c.get(f"{base}/qa/workbench/dashboard").status_code == 200
    assert d_c.get(f"{base}/qa/workbench/library").json()["can_edit"] is False
    assert c.get(f"{base}/qa/workbench/dashboard").status_code == 403
    assert t["client"][0].get(f"{base}/qa/workbench/library").status_code in (403, 404)
