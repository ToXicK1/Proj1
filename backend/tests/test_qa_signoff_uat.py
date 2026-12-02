"""Phase 3d: performance testing with Locust, the quality report and QA's sign-off, and user acceptance testing with the
client through a temporary preview behind the UAT gateway.

Real code throughout: the manifest's load plan and Locust's statistics file (shaped as Locust 2.47 writes it), the
executor's UAT network and containers through a recording Docker client, the gateway's access checks against the
database, and the API and worker flow. Docker, the executor's answer and the model's reply are simulated here; the real
Locust run and a real UAT preview are demonstrated against Docker separately (TEST_RESULTS.md)."""

import json
import pathlib
import sys
import time
import types
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.execution import executor as ex
from app.execution import uat_jobs
from app.execution.models import ExecutionJob
from app.providers import service as providers
from app.qa.models import UatPreview
from tests.test_devai import git  # noqa: F401  (fixture)
from tests.test_meetings import managed, s3  # noqa: F401  (fixtures)
from tests.test_qa import _case, _qa_team
from tests.test_qa_automation import executor_answers  # noqa: F401  (fixture)
from tests.test_qa_generation import _run_jobs

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sandbox"))
import qashared

STATS = """Type,Name,Request Count,Failure Count,Median Response Time,Average Response Time,Min Response Time,\
Max Response Time,Average Content Size,Requests/s,Failures/s,50%,66%,75%,80%,90%,95%,98%,99%,99.9%,99.99%,100%
GET,/api/slots,400,2,12,15.31,4,210,512,13.3,0.07,12,14,16,18,25,40,90,120,200,210,210
POST,/api/bookings,100,3,30,41.02,9,600,128,3.3,0.1,30,35,40,45,80,150,400,550,600,600,600
,Aggregated,500,5,14,20.45,4,600,435,16.6,0.17,14,17,20,22,35,60,150,300,590,600,600
"""


# The load plan and Locust's numbers ---------------------------------------------------------------------------------

def test_the_load_plan_is_capped_and_checked():
    assert qashared.load_plan(None) == {"users": 10, "spawn_rate": 5, "seconds": 30, "capped": [], "targets": {}}
    big = qashared.load_plan({"users": 500, "seconds": 600, "targets": {"p95_ms": 300, "error_rate": 1}})
    assert big["users"] == 50 and big["seconds"] == 120 and sorted(big["capped"]) == ["seconds", "users"]
    assert big["targets"] == {"p95_ms": 300, "error_rate": 1}
    for bad in ({"users": 0}, {"users": True}, {"host": "http://elsewhere"}, {"targets": {"p50": 1}},
                {"targets": {"p95_ms": "fast"}}):
        with pytest.raises(qashared.ManifestError):
            qashared.load_plan(bad)
    with pytest.raises(qashared.ManifestError):
        qashared.manifest(json.dumps({"preview": {"runtime": "python", "start": ["python", "app.py"], "port": 8000},
                                      "tests": {"performance": ["a.py", "b.py"]}}), {"app.py", "a.py", "b.py"})


def test_locust_statistics_and_the_targets():
    stats = qashared.locust_stats(STATS)
    total = stats["total"]
    assert [e["name"] for e in stats["endpoints"]] == ["/api/slots", "/api/bookings"]
    assert total["requests"] == 500 and total["failures"] == 5 and total["error_rate"] == 1.0
    assert total["p95_ms"] == 60 and total["p99_ms"] == 300 and total["rps"] == 16.6
    met = qashared.judge(stats, {"p95_ms": 100, "error_rate": 2})
    assert [(t["id"], t["status"]) for t in met] == [("performance::p95_ms", "passed"),
                                                      ("performance::error_rate", "passed")]
    missed = qashared.judge(stats, {"p95_ms": 50, "error_rate": 0.5})
    assert all(t["status"] == "failed" for t in missed) and "measured 60.0ms, target at most 50ms" in missed[0]["message"]
    # Nothing measured is never a pass.
    assert qashared.judge({"total": None}, {"p95_ms": 100})[0]["status"] == "failed"
    assert qashared.judge(qashared.locust_stats(STATS.splitlines()[0]), {"p95_ms": 100})[0]["status"] == "failed"


# The executor's UAT previews ----------------------------------------------------------------------------------------

def test_the_executor_checks_uat_jobs_again():
    good, pid = "c" * 40, str(uuid.uuid4())
    assert ex.validate("uat.start", {"commit": good, "preview_id": pid}) is None
    assert ex.validate("uat.start", {"commit": good, "preview_id": "../x"}) is not None
    assert ex.validate("uat.start", {"commit": good, "preview_id": pid, "image": "evil"}) is not None
    assert ex.validate("uat.stop", {"preview_id": pid}) is None
    assert ex.validate("uat.stop", {"preview_id": pid, "commit": good}) is not None


class UatDocker:
    """Records the network, the preview and the gateway's connection; the preview says its port in its log."""

    def __init__(self, log=b"aidlc-preview: starting python app on port 8000\n", exits=False):
        self.created, self.nets, self.log, self.exits = [], {}, log, exits
        outer = self
        self.gateway = types.SimpleNamespace(labels={"com.docker.compose.service": "uat-gateway"}, name="gw")

        class Net:
            def __init__(self, name, internal, labels):
                self.name, self.internal, self.removed, self.members = name, internal, False, []
                self.attrs = {"Labels": labels}

            def connect(self, c):
                self.members.append(c)

            def disconnect(self, c, force):
                self.members.remove(c)

            def reload(self):
                pass

            def remove(self):
                self.removed = True
                outer.nets.pop(self.name, None)

        class Networks:
            def create(self, name, driver, internal, labels):
                outer.nets[name] = Net(name, internal, labels)
                return outer.nets[name]

            def get(self, name):
                if name not in outer.nets:
                    raise LookupError(name)
                return outer.nets[name]

            def list(self, filters):
                return [n for n in outer.nets.values() if uat_jobs.LABEL in n.attrs["Labels"]]

        class Container:
            def __init__(self, image, command, kwargs):
                self.image, self.command, self.kwargs, self.removed = image, command, kwargs, False
                self.labels, self.status = kwargs.get("labels") or {}, "running"

            def put_archive(self, path, data):
                pass

            def start(self):
                pass

            def logs(self, stdout, stderr):
                return outer.log

            def reload(self):
                self.status = "exited" if outer.exits else "running"

            def remove(self, force, v):
                self.removed = True

        class Containers:
            def create(self, image, command, **kwargs):
                c = Container(image, command, kwargs)
                outer.created.append(c)
                return c

            def get(self, name):
                raise LookupError(name)

            def list(self, filters=None, all=False):
                if "network" in (filters or {}):
                    net = outer.nets.get(filters["network"])
                    return ([c for c in outer.created if not c.removed] + net.members) if net else []
                return [outer.gateway]

        class Api:
            def create_endpoint_config(self, aliases):
                return {"Aliases": aliases}

        self.containers, self.api, self.networks = Containers(), Api(), Networks()


def _docker(**kw):
    return UatDocker(**kw)


def test_a_uat_preview_sits_on_its_own_network_with_the_gateway_only(tmp_path, monkeypatch):
    monkeypatch.setattr(uat_jobs.time, "sleep", lambda s: None)
    pid = str(uuid.uuid4())
    docker = _docker()
    out = uat_jobs.start(docker, uuid.uuid4(), {"commit": "c" * 40, "preview_id": pid, "project_id": str(uuid.uuid4())},
                         tmp_path, time.time() + 3600)
    network, alias = uat_jobs.names(pid)
    net = docker.nets[network]
    assert out == {"status": "completed", "target": f"{alias}:8000", "network": network}
    assert net.internal and net.attrs["Labels"][uat_jobs.LABEL] == pid and net.members == [docker.gateway]
    (preview,) = docker.created
    assert preview.kwargs["networking_config"] == {network: {"Aliases": [alias]}}
    assert preview.kwargs["read_only"] and preview.kwargs["cap_drop"] == ["ALL"]
    assert not preview.removed  # it keeps running for the client until stopped or expired
    uat_jobs.stop(docker, pid)
    assert preview.removed and net.removed and network not in docker.nets

    # An app that stops while starting fails, and nothing is left behind.
    broken = _docker(log=b"Traceback\n", exits=True)
    failed = uat_jobs.start(broken, uuid.uuid4(), {"commit": "c" * 40, "preview_id": pid,
                                                   "project_id": str(uuid.uuid4())}, tmp_path, time.time() + 60)
    assert failed["status"] == "failed"


def test_the_sweep_stops_previews_past_their_window(engine, tmp_path, monkeypatch):
    from sqlalchemy.orm import sessionmaker

    monkeypatch.setattr(uat_jobs.time, "sleep", lambda s: None)
    docker = _docker()
    old, fresh = str(uuid.uuid4()), str(uuid.uuid4())
    for pid, expires in ((old, time.time() - 5), (fresh, time.time() + 3600)):
        uat_jobs.start(docker, uuid.uuid4(), {"commit": "c" * 40, "preview_id": pid, "project_id": str(uuid.uuid4())},
                       tmp_path, expires)
    assert uat_jobs.sweep(sessionmaker(engine), docker) == 1
    assert set(docker.nets) == {uat_jobs.names(fresh)[0]}


# The API, the client and the gateway --------------------------------------------------------------------------------

def _start_uat(t, executor_answers, cases):  # noqa: F811
    q, qh = t["qa"]
    alias = "uat-0123456789abcdef"
    executor_answers["uat.start"] = {"status": "succeeded", "result": {"status": "completed", "target": f"{alias}:8000"}}
    r = q.post(f"{t['base']}/qa/uat", headers=qh, json={"title": "Release 1", "case_ids": [c["id"] for c in cases],
                                                          "hours": 2})
    assert r.status_code == 202, r.text
    return r.json()


def test_acceptance_testing_with_the_client(managed, engine, git, executor_answers):  # noqa: F811
    t = _qa_team(managed, engine, git)
    q, qh = t["qa"]
    c, ch = t["client"]
    d, dh = t["dev"]
    a, ah = t["admin"]
    base = t["base"]
    book, cancel = _case(t), _case(t, "Cancel a booking", [{"action": "Cancel it", "expected": "It is cancelled"}])

    # Only QA opens acceptance testing, within the window's limits.
    assert d.post(f"{base}/qa/uat", headers=dh, json={"case_ids": [book["id"]]}).status_code == 403
    assert a.post(f"{base}/qa/uat", headers=ah, json={"case_ids": [book["id"]]}).status_code == 403
    assert q.post(f"{base}/qa/uat", headers=qh, json={"case_ids": [book["id"]], "hours": 9}).status_code == 422
    uat = _start_uat(t, executor_answers, [book, cancel])
    with Session(engine) as db:
        job = db.execute(select(ExecutionJob).where(ExecutionJob.kind == "uat.start")).scalar_one()
        preview = db.execute(select(UatPreview)).scalar_one()
        assert job.payload == {"commit": git.heads["main"], "preview_id": str(preview.id)}
        assert preview.status == "ready" and preview.target == "uat-0123456789abcdef:8000"
        notes = db.execute(text("select message from notifications where kind like 'uat:%'")).scalars().all()
    assert len(notes) == 1 and "acceptance testing is open" in notes[0]  # the client is told

    # The client sees the scenarios and the link to the preview; others cannot use the client's side.
    portal = f"/api/v1/portal/projects/{t['project']}/uat"
    (mine,) = c.get(portal).json()["items"]
    assert mine["preview"]["status"] == "ready" and mine["preview"]["open_url"].endswith(f"/__aidlc_uat/open/{preview.id}")
    assert [s["key"] for s in mine["scenarios"]] == ["TC-001", "TC-002"] and mine["answered"] == 0
    assert q.get(portal).status_code == 404 and d.get(portal).status_code == 404
    first, second = mine["scenarios"]
    answer = f"{portal}/{uat['id']}/scenarios"

    # QA never records the client's answers; the developer cannot either.
    assert q.put(f"{base}/qa/runs/{uat['id']}/results/{first['id']}", headers=qh, json={
        "status": "passed", "steps": [{"actual": "ok", "status": "passed"}], "notes": ""}).json()["code"] == \
        "client_answers"
    assert d.put(f"{answer}/{first['id']}", headers=dh, json={"accepted": True}).status_code == 404

    # The client accepts one and does not accept the other, which needs a comment and may become a defect.
    assert c.put(f"{answer}/{first['id']}", headers=ch, json={"accepted": True}).json()["answered"] == 1
    assert c.put(f"{answer}/{second['id']}", headers=ch, json={"accepted": False}).json()["code"] == "comment_required"
    done = c.put(f"{answer}/{second['id']}", headers=ch, json={"accepted": False, "report_problem": True,
                                                                  "comment": "Cancelling keeps the slot taken"})
    assert done.status_code == 200 and done.json()["scenarios"][1]["answer"] == "not_accepted"
    (defect,) = q.get(f"{base}/qa/defects").json()["defects"]
    assert defect["state"] == "new" and defect["source"] == {"uat": "run 1, TC-002"}
    assert defect["title"].startswith("UAT 1, TC-002")

    # QA sees the answers and completes the UAT, which stops the preview; then the client's answers are closed.
    view = q.get(f"{base}/qa/uat/{uat['id']}").json()
    assert [s["answer"] for s in view["scenarios"]] == ["accepted", "not_accepted"]
    completed = q.post(f"{base}/qa/runs/{uat['id']}/complete", headers=qh)
    assert completed.status_code == 200 and completed.json()["summary"]["failed"] == 1
    with Session(engine) as db:
        assert db.get(UatPreview, preview.id).status == "stopped"
        stops = db.execute(select(ExecutionJob).where(ExecutionJob.kind == "uat.stop")).scalars().all()
        assert [j.payload for j in stops] == [{"preview_id": str(preview.id)}]
    assert c.put(f"{answer}/{first['id']}", headers=ch, json={"accepted": True}).json()["code"] == "uat_closed"
    assert c.get(portal).json()["items"][0]["preview"]["open_url"] is None

    with Session(engine) as db:
        events = [e for (e,) in db.execute(text("select event_type from audit_events where event_type like 'qa.uat%' "
                                                "order by id"))]
    assert events[:3] == ["qa.uat_started", "qa.uat_preview_ready", "qa.uat_answered"]
    assert "qa.uat_preview_stopped" in events


def test_the_gateway_lets_in_only_the_project_signed_in(managed, engine, git, executor_answers):  # noqa: F811
    from app.uat import gateway

    t = _qa_team(managed, engine, git)
    c, _ = t["client"]
    a, _ = t["admin"]
    q, _ = t["qa"]
    _start_uat(t, executor_answers, [_case(t)])
    from sqlalchemy.orm import sessionmaker

    gateway._factory = sessionmaker(engine)
    gateway._checked.clear()
    with Session(engine) as db:
        preview = db.execute(select(UatPreview)).scalar_one()
    cookie = gateway.settings.session_cookie_name
    pid = str(preview.id)
    assert gateway.allowed(c.cookies.get(cookie), pid) == "uat-0123456789abcdef:8000"  # the client
    assert gateway.allowed(q.cookies.get(cookie), pid) == "uat-0123456789abcdef:8000"  # the team
    assert gateway.allowed(a.cookies.get(cookie), pid) is None  # administrators oversee; they do not test
    assert gateway.allowed(None, pid) is None and gateway.allowed("forged", pid) is None
    assert gateway.allowed(c.cookies.get(cookie), "not-a-uuid") is None
    gateway._checked.clear()
    with Session(engine) as db:
        db.get(UatPreview, preview.id).expires_at = datetime.now(UTC) - timedelta(minutes=1)
        db.commit()
    assert gateway.allowed(c.cookies.get(cookie), pid) is None  # past its window

    # Over HTTP: without a sign-in nothing is forwarded, and the open link refuses a stranger.
    from starlette.testclient import TestClient

    with TestClient(gateway.app) as web:
        assert web.get("/__aidlc_uat/health").text == "ok"
        assert web.get("/").status_code == 403
        assert web.get(f"/__aidlc_uat/open/{pid}", follow_redirects=False).status_code == 403


# The quality report and the sign-off --------------------------------------------------------------------------------

@pytest.fixture
def reviewer(monkeypatch):
    replies: list = [{"verdict": "ship", "findings": ["All gates met"]}]

    def fake(db, settings, **kw):
        assert kw["manifest"]["purpose"] == "signoff_review" and "<quality_report>" in kw["user"]
        reply = replies[0]
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(providers, "run_structured", fake)
    return replies


def _pass_run(t, cases):
    q, qh = t["qa"]
    run = q.post(f"{t['base']}/qa/runs", headers=qh, json={"case_ids": [c["id"] for c in cases]}).json()
    for r in run["results"]:
        q.put(f"{t['base']}/qa/runs/{run['id']}/results/{r['id']}", headers=qh, json={
            "status": "passed", "steps": [{"actual": "as expected", "status": "passed"} for _ in r["case_steps"]],
            "notes": ""})
    assert q.post(f"{t['base']}/qa/runs/{run['id']}/complete", headers=qh).status_code == 200


def test_sign_off_is_refused_while_a_blocking_defect_is_open(managed, engine, git, executor_answers,  # noqa: F811
                                                             reviewer):
    t = _qa_team(managed, engine, git)
    q, qh = t["qa"]
    d, dh = t["dev"]
    base = f"{t['base']}/qa"
    case = _case(t)
    _pass_run(t, [case])
    blocker = q.post(f"{base}/defects", headers=qh, json={"title": "Payments fail", "body": {
        "actual": "500 on pay", "severity": "critical"}})
    assert blocker.status_code == 201, blocker.text

    now = q.get(f"{base}/report").json()
    gates = {g["key"]: g for g in now["gates"]}
    assert now["commit_sha"] == git.heads["main"] and now["data"]["results"]["passed"] == 1
    assert not gates["defects"]["passed"] and "critical" in gates["defects"]["detail"]
    assert gates["security"]["passed"] and now["blocked"] == ["defects"]
    assert gates["uat"]["passed"] and gates["uat"]["detail"] == "not run on this commit"  # blocks only once run

    # Only QA prepares and decides; the report is frozen with its fingerprint; the AI only advises.
    assert d.post(f"{base}/signoffs", headers=dh, json={}).status_code == 403
    prepared = q.post(f"{base}/signoffs", headers=qh, json={})
    assert prepared.status_code == 202, prepared.text
    _run_jobs(managed)
    (s,) = q.get(f"{base}/signoffs").json()["items"]
    assert s["status"] == "awaiting_decision" and len(s["report"]["sha256"]) == 64
    assert s["ai_recommendation"]["verdict"] == "ship" and s["ai_recommendation"]["advisory"] is True

    # The AI said ship, but the gates decide: approval is refused with the reasons; rejecting needs a reason.
    refused = q.post(f"{base}/signoffs/{s['id']}/decision", headers=qh, json={"decision": "approve"})
    assert refused.status_code == 409 and refused.json()["code"] == "sign_off_blocked"
    assert any("critical" in p for p in refused.json()["problems"])
    assert d.post(f"{base}/signoffs/{s['id']}/decision", headers=dh, json={"decision": "reject", "note": "x"}
                  ).status_code == 403
    assert q.post(f"{base}/signoffs/{s['id']}/decision", headers=qh, json={"decision": "reject"}).json()["code"] == \
        "reason_required"
    rejected = q.post(f"{base}/signoffs/{s['id']}/decision", headers=qh, json={
        "decision": "reject", "note": "DEF-001 blocks release"})
    assert rejected.json()["status"] == "rejected" and rejected.json()["decided_by"]
    assert q.post(f"{base}/signoffs/{s['id']}/decision", headers=qh, json={"decision": "approve"}).json()["code"] == \
        "already_decided"

    # When the model fails, the sign-off still waits for QA, with no recommendation.
    reviewer[0] = providers.ProviderRunFailed("timeout", "the model did not answer") \
        if hasattr(providers, "ProviderRunFailed") else ValueError("no model")
    q.post(f"{base}/signoffs", headers=qh, json={})
    _run_jobs(managed)
    latest = q.get(f"{base}/signoffs").json()["items"][0]
    assert latest["status"] == "awaiting_decision" and latest["ai_recommendation"].get("error")
    with Session(engine) as db:
        events = [e for (e,) in db.execute(text("select event_type from audit_events where event_type like "
                                                "'qa.signoff%' order by id"))]
    assert events[:3] == ["qa.signoff_prepared", "qa.signoff_reviewed_by_ai", "qa.signoff_rejected"]


def test_a_commit_is_signed_off_when_every_gate_is_met(managed, engine, git, executor_answers,  # noqa: F811
                                                       reviewer):
    t = _qa_team(managed, engine, git)
    q, qh = t["qa"]
    c, ch = t["client"]
    base = f"{t['base']}/qa"
    case = _case(t)
    _pass_run(t, [case])
    uat = _start_uat(t, executor_answers, [case])
    (scenario,) = uat["scenarios"]
    assert c.put(f"/api/v1/portal/projects/{t['project']}/uat/{uat['id']}/scenarios/{scenario['id']}", headers=ch,
                 json={"accepted": True, "comment": "Works as asked"}).status_code == 200
    q.post(f"{base}/runs/{uat['id']}/complete", headers=qh)
    now = q.get(f"{base}/report").json()
    assert now["blocked"] == [] and now["data"]["uat"]["accepted"] == 1
    q.post(f"{base}/signoffs", headers=qh, json={})
    _run_jobs(managed)
    (s,) = q.get(f"{base}/signoffs").json()["items"]
    approved = q.post(f"{base}/signoffs/{s['id']}/decision", headers=qh, json={"decision": "approve"})
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved" and approved.json()["report"]["commit_sha"] == git.heads["main"]
