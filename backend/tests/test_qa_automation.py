"""Phase 3b: automated test runs against a preview of the app, and the administrator-approved dependency fetch.

Real code throughout: the container scripts' manifest and lock-file rules, JUnit parsing of a real pytest run, Newman
report parsing, the executor's container set-up (checked through a recording fake Docker client: internal network,
read-only roots, dropped capabilities, read-only dependency cache, everything removed even when something fails), and
the API and worker flow. Only Docker itself and the executor's answer are simulated here; the real containers are
demonstrated on the test stack."""

import io
import json
import pathlib
import subprocess
import sys
import tarfile
import types
import uuid

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.execution import executor as ex
from app.execution import qa_jobs
from app.execution import service as execution
from app.execution.models import ExecutionArtifact, ExecutionJob
from app.qa import automation
from app.qa.models import TestEvidence
from tests.test_devai import git  # noqa: F401  (fixture)
from tests.test_meetings import managed, s3  # noqa: F401  (fixtures)
from tests.test_qa import _case, _qa_team

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sandbox"))
import qashared

# The container side: aidlc.json, lock files, reports ---------------------------------------------------------------

def test_the_manifest_is_validated_field_by_field():
    ok = qashared.manifest(json.dumps({
        "preview": {"runtime": "python", "start": "python -m app", "port": 8000, "health": "/healthz"},
        "tests": {"unit": ["tests/unit"], "api": ["tests/api"], "browser": ["tests/e2e"],
                  "postman": ["tests/clinic.postman_collection.json"]},
        "dependencies": {"python": "requirements.txt", "node": "web/package-lock.json"}}), set())
    assert ok["preview"]["port"] == 8000 and ok["tests"]["browser"] == ["tests/e2e"] and ok["declared"]
    # Without aidlc.json: a static preview when index.html is at the root, and the repository's pytest tests.
    assert qashared.manifest(None, {"index.html", "tests/test_a.py"})["preview"]["runtime"] == "static"
    assert qashared.manifest(None, {"calc.py", "test_calc.py"})["tests"]["unit"] == ["."]
    assert qashared.manifest(None, {"calc.py"})["preview"] is None
    bad = [
        ({"preview": {"runtime": "php", "start": "x"}}, "runtime"),
        ({"preview": {"runtime": "python", "start": "x", "port": 80}}, "port"),
        ({"preview": {"runtime": "python", "port": 8000}}, "start"),
        ({"preview": {"runtime": "python", "start": "a\nb"}}, "start"),
        ({"preview": {"runtime": "static", "root": "../etc"}}, "inside"),
        ({"tests": {"unit": ["/etc"]}}, "inside"),
        ({"tests": {"api": ["tests/api"]}}, "need a preview"),
        ({"tests": {"postman": ["c.yaml"]}}, "Postman"),
        ({"tests": {"load": ["x"]}}, "may only"),
        ({"dependencies": {"node": "package.json"}}, "package-lock"),
        ({"other": 1}, "may only"),
    ]
    for raw, words in bad:
        with pytest.raises(qashared.ManifestError, match=words):
            qashared.manifest(json.dumps(raw), set())
    with pytest.raises(qashared.ManifestError, match="valid JSON"):
        qashared.manifest("{", set())


def test_only_exactly_pinned_requirements_are_fetched():
    sha = "a" * 64
    assert qashared.pinned_requirements(f"# deps\nidna==3.10\nrequests[socks]==2.32.3 ; python_version >= '3.8'\n"
                                        f"certifi==2025.1.31 \\\n    --hash=sha256:{sha}\n") == [
        "idna==3.10", "requests[socks]==2.32.3 ; python_version >= '3.8'", f"certifi==2025.1.31 --hash=sha256:{sha}"]
    for line in ("idna>=3", "idna", "-e .", "-r other.txt", "--index-url https://evil.example/simple",
                 "https://evil.example/x.whl", "idna==3.10 --extra-index-url https://evil.example"):
        with pytest.raises(qashared.ManifestError, match="pinned"):
            qashared.pinned_requirements(line)
    with pytest.raises(qashared.ManifestError, match="lists nothing"):
        qashared.pinned_requirements("# nothing\n")


def test_results_come_from_a_real_pytest_report(tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_booking.py").write_text(
        "import pytest\n"
        "def test_book():\n    assert 1 + 1 == 2\n"
        "def test_cancel():\n    assert 'cancelled' == 'kept', 'not cancelled'\n"
        "@pytest.mark.skip(reason='later')\ndef test_move():\n    pass\n"
        "@pytest.mark.parametrize('n', [1, 2])\ndef test_many(n):\n    assert n\n"
        "class TestSlots:\n    def test_free(self):\n        assert True\n")
    xml = tmp_path / "unit.xml"
    subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--junitxml={xml}",
                    "-o", "junit_family=xunit1", "tests"], cwd=tmp_path, capture_output=True, check=False)
    found = {t["id"]: t for t in qashared.junit(xml.read_text(), "unit")}
    assert found["tests/test_booking.py::test_book"]["status"] == "passed"
    assert found["tests/test_booking.py::test_cancel"]["status"] == "failed"
    assert "not cancelled" in found["tests/test_booking.py::test_cancel"]["message"]
    assert found["tests/test_booking.py::test_move"]["status"] == "skipped"
    assert {"tests/test_booking.py::test_many[1]", "tests/test_booking.py::test_many[2]",
            "tests/test_booking.py::test_free"} <= set(found)
    # A case's reference matches its test, including a class in between and parametrised variants.
    tests = list(found.values())
    assert [t["id"] for t in tests if automation.matches("tests/test_booking.py::TestSlots::test_free", t)] == [
        "tests/test_booking.py::test_free"]
    many = [t for t in tests if automation.matches("tests/test_booking.py::test_many", t)]
    assert len(many) == 2 and automation.outcome(many) == "passed"
    assert automation.outcome([found["tests/test_booking.py::test_book"],
                               found["tests/test_booking.py::test_cancel"]]) == "failed"
    assert automation.outcome([]) == "not_run"
    assert not automation.matches("tests/test_booking.py", tests[0])


def test_newman_reports_are_read_per_request():
    report = {"run": {"executions": [
        {"item": {"name": "List slots"}, "response": {"responseTime": 12}, "assertions": [{"assertion": "200"}]},
        {"item": {"name": "Book"}, "assertions": [{"assertion": "201", "error": {"message": "expected 201 got 500"}}]},
        {"item": {"name": "Health"}, "requestError": {"message": "ECONNREFUSED"}}]}}
    out = qashared.newman(report, "tests/clinic.postman_collection.json")
    assert [(t["name"], t["status"]) for t in out] == [("List slots", "passed"), ("Book", "failed"),
                                                       ("Health", "error")]
    assert "expected 201 got 500" in out[1]["message"] and out[0]["id"].endswith("::List slots")


def test_only_allowed_files_come_back_from_a_run():
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        def add(name, data, kind=tarfile.REGTYPE):
            info = tarfile.TarInfo(name)
            info.size, info.type = len(data), kind
            archive.addfile(info, io.BytesIO(data))
        add("artifacts/browser/test-book-chromium/trace.zip", b"PK" + b"0" * 10)
        add("artifacts/reports/unit.xml", b"<testsuite/>")
        add("artifacts/run.sh", b"rm -rf /")
        add("artifacts/huge.png", b"0" * (ex.ARTIFACT_FILE_MAX + 1))
        info = tarfile.TarInfo("artifacts/link.png")
        info.type, info.linkname = tarfile.SYMTYPE, "/etc/passwd"
        archive.addfile(info)
    got = qashared and qa_jobs.collect(buffer.getvalue())
    assert sorted(a["path"] for a in got) == ["browser/test-book-chromium/trace.zip", "reports/unit.xml"]
    assert got[0]["sha256"] and {a["content_type"] for a in got} == {"application/zip", "application/xml"}


def test_the_executor_checks_qa_jobs_again():
    good = "c" * 40
    assert ex.validate("qa.automated", {"commit": good, "suites": ["unit", "browser"]}) is None
    assert ex.validate("deps.fetch", {"commit": good}) is None
    assert ex.validate("qa.automated", {"commit": "main"}) == "a QA job takes one commit"
    assert ex.validate("qa.automated", {"commit": good, "suites": ["load"]}) == "unknown test suites"
    assert ex.validate("qa.automated", {"commit": good, "image": "evil"}) == "a QA job takes one commit"
    assert ex.validate("deps.fetch", {"commit": good, "command": "curl"}) == "a QA job takes one commit"


# The executor's containers -----------------------------------------------------------------------------------------

class FakeContainer:
    def __init__(self, client, image, command, kwargs):
        self.client, self.image, self.command, self.kwargs = client, image, command, kwargs
        self.archives, self.started, self.removed = [], False, False

    def put_archive(self, path, data):
        self.archives.append(path)

    def start(self):
        self.started = True
        if self.client.fail_on_start == self.command[-1]:
            raise RuntimeError("could not start")

    def wait(self, timeout):
        return {"StatusCode": 0}

    def kill(self):
        pass

    def logs(self, stdout, stderr):
        if self.command[-1].endswith("testjob.py"):
            return b"ok\n" + ex.MARKER.encode() + json.dumps({"status": "completed", "tests": []}).encode() + b"\n"
        return b"aidlc-preview: starting\n"

    def get_archive(self, path):
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w") as archive:
            info = tarfile.TarInfo("artifacts/reports/unit.xml")
            info.size = 12
            archive.addfile(info, io.BytesIO(b"<testsuite/>"))
        return [buffer.getvalue()], {}

    def remove(self, force, v):
        self.removed = True


class FakeDocker:
    def __init__(self, fail_on_start=None):
        self.created, self.networks_made, self.fail_on_start = [], [], fail_on_start
        outer = self

        class Networks:
            def create(self, name, driver, internal, labels):
                net = types.SimpleNamespace(name=name, internal=internal, removed=False)
                net.remove = lambda: setattr(net, "removed", True)
                outer.networks_made.append(net)
                return net

        class Containers:
            def create(self, image, command, **kwargs):
                c = FakeContainer(outer, image, command, kwargs)
                outer.created.append(c)
                return c

        class Api:
            def create_endpoint_config(self, aliases):
                return {"Aliases": aliases}

        self.networks, self.containers, self.api = Networks(), Containers(), Api()


def test_an_automated_run_is_sealed_off_and_always_cleaned_up(tmp_path):
    project = uuid.uuid4()
    docker = FakeDocker()
    code, _, result, timed_out, artifacts = qa_jobs.run_automated(
        docker, uuid.uuid4(), project, {"commit": "c" * 40, "suites": ["unit"]}, tmp_path)
    assert result["status"] == "completed" and code == 0 and not timed_out
    assert [a["path"] for a in artifacts] == ["reports/unit.xml", "preview.log"]
    net = docker.networks_made[0]
    assert net.internal is True and net.removed
    preview, runner = docker.created
    assert preview.command[-1].endswith("preview.py") and runner.command[-1].endswith("testjob.py")
    assert preview.kwargs["networking_config"] == {net.name: {"Aliases": ["aut"]}}
    for c in (preview, runner):
        k = c.kwargs
        assert k["network"] == net.name and k["read_only"] and k["cap_drop"] == ["ALL"]
        assert "no-new-privileges:true" in k["security_opt"] and c.removed
        deps = next(m for m in k["mounts"] if m["Target"] == "/deps")
        assert deps["Source"] == f"aidlc-deps-{project}" and deps["ReadOnly"] is True
    # Even when something fails half-way, the containers and the network go.
    broken = FakeDocker(fail_on_start="/opt/runner/testjob.py")
    with pytest.raises(RuntimeError):
        qa_jobs.run_automated(broken, uuid.uuid4(), project, {"commit": "c" * 40}, tmp_path)
    assert all(c.removed for c in broken.created) and broken.networks_made[0].removed


def test_the_dependency_fetch_alone_has_internet_and_a_writable_cache(tmp_path):
    project = uuid.uuid4()
    docker = FakeDocker()
    qa_jobs.run_fetch(docker, uuid.uuid4(), project, {"commit": "c" * 40}, tmp_path)
    (fetch,) = docker.created
    assert fetch.kwargs["network"] == "bridge" and fetch.kwargs["read_only"] and fetch.removed
    deps = next(m for m in fetch.kwargs["mounts"] if m["Target"] == "/deps")
    assert deps["ReadOnly"] is False and not docker.networks_made


# The API and the worker --------------------------------------------------------------------------------------------

@pytest.fixture
def executor_answers(monkeypatch, engine):
    """Answers each queued QA job as the executor would, from a script the test sets."""
    script: dict[str, dict] = {}

    def wait(factory, job_id, timeout, poll=0.5):
        with factory() as db:
            job = db.get(ExecutionJob, job_id)
            answer = script[job.kind]
            job.status, job.result = answer["status"], answer.get("result", {})
            job.image, job.failure = "aidlc-testrunner:latest", answer.get("failure", "")
            for path, data, kind in answer.get("files", []):
                import hashlib

                db.add(ExecutionArtifact(id=uuid.uuid4(), job_id=job.id, path=path, content_type=kind,
                                         size_bytes=len(data), sha256=hashlib.sha256(data).hexdigest(), data=data))
            db.commit()
            db.refresh(job)
            db.expunge(job)
            return job

    monkeypatch.setattr(execution, "wait", wait)
    return script


def _automated_case(t, title, ref):
    return _case(t, title, automation="automated", automated_ref=ref)


def test_an_automated_run_records_what_the_reports_say(managed, engine, git, s3, executor_answers):  # noqa: F811
    t = _qa_team(managed, engine, git)
    q, qh = t["qa"]
    base = t["base"]
    automation.STORAGE_TRANSPORT = s3.transport()
    book = _automated_case(t, "Book online", "tests/e2e/test_booking.py::test_book")
    cancel = _automated_case(t, "Cancel", "tests/api/test_api.py::TestCancel::test_cancel")
    lost = _automated_case(t, "Reschedule", "tests/api/test_api.py::test_reschedule")
    _case(t, "Manual only")  # not automated: not part of an automated run
    executor_answers["qa.automated"] = {"status": "succeeded", "result": {
        "status": "completed", "preview": {"declared": True, "reachable": True, "waited_ms": 900},
        "suites": {"api": {"state": "ran", "exit_code": 1}, "browser": {"state": "ran", "exit_code": 0}},
        "tests": [
            {"suite": "browser", "id": "tests/e2e/test_booking.py::test_book", "file": "tests/e2e/test_booking.py",
             "name": "test_book", "status": "passed", "seconds": 2.1, "message": ""},
            {"suite": "api", "id": "tests/api/test_api.py::test_cancel", "file": "tests/api/test_api.py",
             "name": "test_cancel", "status": "failed", "seconds": 0.2, "message": "assert 500 == 200"},
            {"suite": "api", "id": "tests/api/test_api.py::test_health", "file": "tests/api/test_api.py",
             "name": "test_health", "status": "passed", "seconds": 0.1, "message": ""}]},
        "files": [("browser/tests-e2e-test-booking-py-test-book-chromium/trace.zip", b"PK-trace", "application/zip"),
                  ("browser/tests-api-test-api-py-test-cancel-chromium/test-failed-1.png", b"PNG-cancel", "image/png"),
                  # A different test whose name starts the same: it must not be attached to test_book.
                  ("browser/tests-e2e-test-booking-py-test-bookings-list-chromium/test-failed-1.png", b"PNG-list",
                   "image/png"),
                  ("reports/api.xml", b"<testsuite/>", "application/xml"),
                  ("preview.log", b"started", "text/plain")]}
    # Only QA starts automated runs.
    d, dh = t["dev"]
    assert d.post(f"{base}/qa/runs/automated", headers=dh, json={}).status_code == 403
    started = q.post(f"{base}/qa/runs/automated", headers=qh, json={"title": "Nightly", "suites": ["api", "browser"]})
    assert started.status_code == 201, started.text
    run_id = started.json()["id"]
    with Session(engine) as db:
        job = db.execute(select(ExecutionJob).where(ExecutionJob.kind == "qa.automated")).scalar_one()
        assert job.payload == {"commit": git.heads["main"], "suites": ["api", "browser"]}
    run = q.get(f"{base}/qa/runs/{run_id}").json()
    assert run["kind"] == "automated" and run["status"] == "completed", run
    by_key = {r["case_key"]: r for r in run["results"]}
    assert by_key[book["key"]]["status"] == "passed"
    assert by_key[cancel["key"]]["status"] == "failed" and "assert 500 == 200" in by_key[cancel["key"]]["notes"]
    assert by_key[lost["key"]]["status"] == "not_run" and "No test named" in by_key[lost["key"]]["notes"]
    assert "Manual only" not in {r["case_title"] for r in run["results"]}
    assert run["automated"]["unlinked"] == ["tests/api/test_api.py::test_health"]
    assert run["summary"]["passed"] == 1 and run["summary"]["failed"] == 1 and run["summary"]["not_run"] == 1
    assert run["summary"]["tests"] == 3
    # The trace goes with its case's result; the report and the app's log with the run; the handover rows are gone.
    assert [e["filename"] for e in by_key[book["key"]]["evidence"]] == ["trace.zip"]
    assert [e["filename"] for e in by_key[cancel["key"]]["evidence"]] == ["test-failed-1.png"]
    assert sorted(e["filename"] for e in run["evidence"]) == ["api.xml", "preview.log", "test-failed-1.png"]
    trace = q.get(f"{base}/qa/evidence/{by_key[book['key']]['evidence'][0]['id']}")
    assert trace.status_code == 200 and trace.content == b"PK-trace"
    with Session(engine) as db:
        assert db.execute(select(ExecutionArtifact)).first() is None
        assert db.execute(select(TestEvidence).where(TestEvidence.uploaded_by_user_id.is_(None))).scalars().all()
    # Nobody edits an automated run; a defect can be raised from its failure.
    res = by_key[cancel["key"]]
    edit = q.put(f"{base}/qa/runs/{run_id}/results/{res['id']}", headers=qh, json={"status": "passed", "steps": []})
    assert edit.status_code == 409 and edit.json()["code"] == "automated_run"
    defect = q.post(f"{base}/qa/defects", headers=qh, json={"title": "Cancel fails", "from_result_id": res["id"],
                                                             "body": {"actual": "500", "severity": "high"}})
    assert defect.status_code == 201 and defect.json()["body"]["found_in_sha"] == git.heads["main"]
    with Session(engine) as db:
        events = [e for (e,) in db.execute(text("select event_type from audit_events where event_type like "
                                                "'qa.run_%' order by id"))]
    assert events == ["qa.run_started", "qa.run_completed"]


def test_a_run_that_could_not_test_is_aborted_with_its_reason(managed, engine, git, s3, executor_answers):  # noqa: F811
    t = _qa_team(managed, engine, git)
    q, qh = t["qa"]
    _automated_case(t, "Book", "tests/test_booking.py::test_book")
    executor_answers["qa.automated"] = {"status": "failed", "result": {
        "status": "failed", "error": "dependencies_not_fetched", "locks": {"python": "ab" * 32}}}
    run = q.post(f"{t['base']}/qa/runs/automated", headers=qh, json={}).json()
    run = q.get(f"{t['base']}/qa/runs/{run['id']}").json()
    assert run["status"] == "aborted" and run["automated"]["error"] == "dependencies_not_fetched"
    assert [r["status"] for r in run["results"]] == ["not_run"]  # never a pass when nothing was tested


def test_dependencies_are_fetched_only_after_an_administrator_approves(managed, engine, git, executor_answers):  # noqa: F811
    t = _qa_team(managed, engine, git)
    q, qh = t["qa"]
    d, dh = t["dev"]
    a, ah = t["admin"]
    analyst, anh = t["analyst"]
    base = f"{t['base']}/qa/dependencies"
    assert q.post(base, headers=qh, json={"reason": " "}).status_code == 422
    assert analyst.post(base, headers=anh, json={"reason": "x"}).status_code in (403, 404)
    assert a.post(base, headers=ah, json={"reason": "x"}).status_code == 403  # administrators approve, not ask
    asked = q.post(base, headers=qh, json={"reason": "The booking API needs FastAPI"})
    assert asked.status_code == 201 and asked.json()["status"] == "requested"
    fetch = asked.json()
    assert fetch["commit_sha"] == git.heads["main"]
    with Session(engine) as db:
        assert db.execute(select(ExecutionJob).where(ExecutionJob.kind == "deps.fetch")).first() is None
        note = db.execute(text("select message from notifications where kind like 'deps_fetch:%'")).scalar_one()
        assert "waits for your approval" in note
    # Only an administrator decides.
    assert q.post(f"{base}/{fetch['id']}/decision", headers=qh, json={"approve": True}).status_code == 403
    assert d.post(f"{base}/{fetch['id']}/decision", headers=dh, json={"approve": True}).status_code == 403
    executor_answers["deps.fetch"] = {"status": "succeeded", "result": {
        "status": "completed", "locks": {"python": "ab" * 32},
        "packages": [{"ecosystem": "python", "name": "idna", "version": "3.10", "hash": "sha256:" + "c" * 64}]}}
    approved = a.post(f"{base}/{fetch['id']}/decision", headers=ah, json={"approve": True, "note": "Pinned, fine"})
    assert approved.status_code == 200, approved.text
    listed = q.get(base).json()
    assert listed["can_request"] and not listed["can_approve"]
    done = listed["items"][0]
    assert done["status"] == "succeeded" and done["packages"][0]["name"] == "idna" and done["decided_by"]
    assert a.get(base).json()["can_approve"] is True
    assert a.post(f"{base}/{fetch['id']}/decision", headers=ah, json={"approve": True}).json()["code"] == \
        "already_decided"
    with Session(engine) as db:
        job = db.execute(select(ExecutionJob).where(ExecutionJob.kind == "deps.fetch")).scalar_one()
        assert job.payload == {"commit": git.heads["main"]}
    # A declined request never runs.
    second = d.post(base, headers=dh, json={"reason": "Another"}).json()
    declined = a.post(f"{base}/{second['id']}/decision", headers=ah, json={"approve": False, "note": "Not needed"})
    assert declined.json()["status"] == "declined"
    with Session(engine) as db:
        assert db.execute(text("select count(*) from execution_jobs where kind = 'deps.fetch'")).scalar_one() == 1
        events = [e for (e,) in db.execute(text("select event_type from audit_events where event_type like "
                                                "'qa.dependency%' order by id"))]
    assert events == ["qa.dependency_fetch_requested", "qa.dependency_fetch_approved",
                      "qa.dependency_fetch_succeeded", "qa.dependency_fetch_requested",
                      "qa.dependency_fetch_declined"]
