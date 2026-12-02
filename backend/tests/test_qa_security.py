"""Phase 3c: security scans (Trivy, ZAP), findings across scans, triage, defects, and the vulnerability database.

Real code throughout: the report parsers (with reports shaped as Trivy 0.76 and ZAP 2.17 write them), the executor's
container set-up through a recording Docker client, and the API and worker flow. Docker and the executor's answer are
simulated here; the real scanners are demonstrated against Docker separately (TEST_RESULTS.md)."""

import json
import pathlib
import sys
import uuid

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.execution import executor as ex
from app.execution import security_jobs
from app.execution.models import ExecutionJob
from app.qa.models import SecurityFinding
from app.qa.security import fingerprint
from tests.test_devai import git  # noqa: F401  (fixture)
from tests.test_meetings import managed, s3  # noqa: F401  (fixtures)
from tests.test_qa import _qa_team
from tests.test_qa_automation import FakeDocker, executor_answers  # noqa: F401  (fixture)

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sandbox"))
import securityjob
import zapjob

SECRET = "ghp_" + "Z" * 36  # never a real token; Trivy redacts the match anyway

TRIVY = {"SchemaVersion": 2, "Results": [
    {"Target": "requirements.txt", "Class": "lang-pkgs", "Type": "pip", "Vulnerabilities": [
        {"VulnerabilityID": "CVE-2023-32681", "PkgName": "requests", "InstalledVersion": "2.19.1",
         "FixedVersion": "2.31.0", "Severity": "MEDIUM", "Title": "requests: Unintended leak of Proxy-Authorization",
         "Description": "Requests leaks Proxy-Authorization headers to destination servers.",
         "References": ["https://nvd.nist.gov/vuln/detail/CVE-2023-32681"]},
        {"VulnerabilityID": "CVE-2018-18074", "PkgName": "requests", "InstalledVersion": "2.19.1",
         "FixedVersion": "2.20.0", "Severity": "HIGH", "Title": "requests: Redirect leaks credentials",
         "Description": "The Requests package sends an HTTP Authorization header to an http URI upon redirect."}]},
    {"Target": "config.py", "Class": "secret", "Secrets": [
        {"RuleID": "github-pat", "Category": "GitHub", "Severity": "CRITICAL", "Title": "GitHub Personal Access Token",
         "StartLine": 3, "EndLine": 3, "Match": f"TOKEN = \"{SECRET}\"",
         "Code": {"Lines": [{"Number": 3, "Content": f"TOKEN = \"{SECRET}\""}]}}]}]}

ZAP = {"@programName": "ZAP", "@version": "2.17.0", "site": [{"@name": "http://aut:8000", "alerts": [
    {"pluginid": "10038", "alert": "Content Security Policy (CSP) Header Not Set", "riskcode": "2",
     "desc": "<p>CSP is an added layer of security.</p>", "solution": "<p>Set the Content-Security-Policy header.</p>",
     "reference": "<p>https://developer.mozilla.org/en-US/docs/Web/HTTP/CSP</p>",
     "instances": [{"uri": "http://aut:8000/", "method": "GET"}, {"uri": "http://aut:8000/api/slots", "method": "GET"}]},
    {"pluginid": "10036", "alert": "Server Leaks Version Information", "riskcode": "1", "desc": "<p>Server header.</p>",
     "solution": "<p>Hide it.</p>", "reference": "", "instances": [{"uri": "http://aut:8000/health"}]}]}]}


# Reports ------------------------------------------------------------------------------------------------------------

def test_trivy_reports_become_findings_without_secret_values():
    found = securityjob.parse(TRIVY)
    assert [(f["category"], f["rule_id"], f["severity"]) for f in found] == [
        ("vulnerability", "CVE-2023-32681", "medium"), ("vulnerability", "CVE-2018-18074", "high"),
        ("secret", "github-pat", "critical")]
    assert found[1]["location"] == "requests@2.19.1 (requirements.txt)" and found[1]["fixed_version"] == "2.20.0"
    assert found[2]["location"] == "config.py:3"
    assert SECRET not in json.dumps(found) and "Match" not in json.dumps(found)


def test_zap_reports_become_findings():
    found = zapjob.parse(ZAP)
    assert [(f["rule_id"], f["severity"], f["location"], f["instances"]) for f in found] == [
        ("zap-10038", "medium", "/", 2), ("zap-10036", "low", "/health", 1)]
    assert "Content-Security-Policy" in found[0]["description"] and found[0]["references"][0].startswith("https://")
    assert "<p>" not in found[0]["description"]


def test_the_same_finding_keeps_its_fingerprint():
    assert fingerprint("trivy", "CVE-1", "requests@2.19.1 (requirements.txt)") == \
        fingerprint("trivy", "cve-1", "  Requests@2.19.1  (requirements.txt)")
    assert fingerprint("trivy", "CVE-1", "a") != fingerprint("zap", "CVE-1", "a")


# The executor -------------------------------------------------------------------------------------------------------

def test_the_executor_checks_security_jobs_again():
    good = "c" * 40
    assert ex.validate("security.scan", {"commit": good, "kinds": ["dependencies", "web"], "active": True}) is None
    assert ex.validate("security.scan", {"commit": good, "kinds": []}) == "unknown security scans"
    assert ex.validate("security.scan", {"commit": good, "kinds": ["dependencies"], "active": True}) == \
        "an active scan is a web scan"
    assert ex.validate("security.scan", {"commit": good, "kinds": ["web"], "target": "http://evil"}) == \
        "a security scan takes one commit"
    assert ex.validate("security.db_update", {"url": "http://evil"}) == "the database update takes no input"
    assert ex.validate("security.db_update", {}) is None


class ScanDocker(FakeDocker):
    """Answers the Trivy container with a preview plan and the ZAP container with a report."""

    def __init__(self):
        super().__init__()
        original = self.containers.create

        def create(image, command, **kwargs):
            c = original(image, command, **kwargs)
            script = command[-1]
            payload = ({"status": "completed", "preview": {"runtime": "python", "port": 8000, "health": "/health"},
                        "findings": securityjob.parse(TRIVY)} if script.endswith("securityjob.py") else
                       {"status": "completed", "mode": "baseline", "findings": zapjob.parse(ZAP)})
            c.logs = lambda stdout, stderr, p=payload: ex.MARKER.encode() + json.dumps(p).encode() + b"\n"
            return c

        self.containers.create = create


def test_a_scan_runs_trivy_offline_then_zap_on_a_private_network(tmp_path):
    org = uuid.uuid4()
    docker = ScanDocker()
    _, _, result, timed_out = security_jobs.run_scan(
        docker, uuid.uuid4(), org, {"commit": "c" * 40, "kinds": ["dependencies", "secrets", "web"], "active": False,
                                    "project_id": str(uuid.uuid4())}, tmp_path)
    assert result["status"] == "completed" and not timed_out and result["web"]["mode"] == "baseline"
    trivy, preview, zap = docker.created
    assert trivy.kwargs["network"] == "none" and trivy.removed
    db = next(m for m in trivy.kwargs["mounts"] if m["Target"] == "/trivydb")
    assert db["Source"] == "aidlc-trivydb" and db["ReadOnly"] is True
    net = docker.networks_made[0]
    assert net.internal and net.removed
    assert preview.kwargs["networking_config"] == {net.name: {"Aliases": ["aut"]}} and preview.removed
    assert zap.image.startswith("zaproxy/zap-stable:") and zap.kwargs["network"] == net.name and zap.removed
    assert zap.kwargs["read_only"] and zap.kwargs["cap_drop"] == ["ALL"] and zap.kwargs["mem_limit"] == "1g"
    assert "/zap/wrk" in zap.kwargs["tmpfs"] and not any(m["Target"] == "/trivydb" for m in zap.kwargs["mounts"])


def test_the_database_download_alone_reaches_the_internet(tmp_path):
    org = uuid.uuid4()
    docker = FakeDocker()
    security_jobs.run_db_update(docker, uuid.uuid4(), org)
    (c,) = docker.created
    assert c.kwargs["network"] == "bridge" and c.removed and not docker.networks_made
    db = next(m for m in c.kwargs["mounts"] if m["Target"] == "/trivydb")
    assert db["ReadOnly"] is False and not any(m["Target"] == "/repo" for m in c.kwargs["mounts"])


# The API and the worker ---------------------------------------------------------------------------------------------

def test_scans_findings_triage_and_defects(managed, engine, git, executor_answers):  # noqa: F811
    t = _qa_team(managed, engine, git)
    q, qh = t["qa"]
    a, ah = t["admin"]
    d, dh = t["dev"]
    base = f"{t['base']}/qa/security"

    # Without the vulnerability database, dependency and secret scans are refused; only an administrator downloads it.
    refused = q.post(f"{base}/scans", headers=qh, json={"kinds": ["dependencies"]})
    assert refused.status_code == 409 and refused.json()["code"] == "vulnerability_database_missing"
    assert q.post(f"{base}/database", headers=qh).status_code == 403
    executor_answers["security.db_update"] = {"status": "succeeded", "result": {"status": "completed", "metadata": {
        "Version": 2, "UpdatedAt": "2026-12-01T06:00:00Z", "DownloadedAt": "2026-12-01T09:00:00Z"}}}
    assert a.post(f"{base}/database", headers=ah).status_code == 202
    status = a.get(f"{base}/database").json()
    assert status["current"]["metadata"]["UpdatedAt"] == "2026-12-01T06:00:00Z" and status["can_update"]
    assert q.get(f"{base}/database").json()["can_update"] is False

    # An active scan needs a reason, recorded as the requester's own authorisation.
    assert q.post(f"{base}/scans", headers=qh, json={"kinds": ["web"], "active": True}).json()["code"] == \
        "reason_required"
    assert d.post(f"{base}/scans", headers=dh, json={"kinds": ["web"]}).status_code == 403  # only QA scans

    executor_answers["security.scan"] = {"status": "succeeded", "result": {
        "status": "completed", "findings": securityjob.parse(TRIVY), "database": {"UpdatedAt": "2026-12-01T06:00:00Z"},
        "scanners": "vuln,secret", "web": {"status": "completed", "mode": "full", "findings": zapjob.parse(ZAP)}}}
    first = q.post(f"{base}/scans", headers=qh, json={"kinds": ["dependencies", "secrets", "web"], "active": True,
                                                       "reason": "Before the client's pen test"})
    assert first.status_code == 202, first.text
    assert first.json()["active"] and first.json()["authorised_by"]
    with Session(engine) as db:
        job = db.execute(select(ExecutionJob).where(ExecutionJob.kind == "security.scan")).scalar_one()
        assert job.payload == {"commit": git.heads["main"], "kinds": ["dependencies", "secrets", "web"], "active": True}
    view = q.get(base).json()
    scan = view["scans"][0]
    assert scan["status"] == "completed" and scan["summary"]["new"] == 5 and scan["database"]["UpdatedAt"]
    keys = {f["rule_id"]: f for f in view["findings"]}
    assert view["findings"][0]["severity"] == "critical"  # worst first
    assert keys["CVE-2018-18074"]["fixed_version"] == "2.20.0" and keys["github-pat"]["location"] == "config.py:3"
    assert view["open_by_severity"]["critical"] == 1 and view["open_by_severity"]["high"] == 1
    with Session(engine) as db:
        assert SECRET not in json.dumps([r.description + r.location for r in db.execute(select(SecurityFinding)).scalars()])
        notes = db.execute(text("select message from notifications where kind like 'security_scan:%'")).scalars().all()
    assert len(notes) == 2 and all("new critical or high" in n for n in notes)  # both QA professionals

    # Triage: a false positive or an accepted risk needs a reason; a finding becomes a defect once.
    csp = keys["zap-10038"]
    assert q.post(f"{base}/findings/{csp['id']}/triage", headers=qh, json={"status": "accepted_risk"}).json()["code"] \
        == "reason_required"
    assert q.post(f"{base}/findings/{csp['id']}/triage", headers=qh, json={
        "status": "accepted_risk", "note": "Internal tool, CSP planned for release 2"}).json()["status"] == "accepted_risk"
    raised = q.post(f"{base}/findings/{keys['CVE-2018-18074']['id']}/defect", headers=qh)
    assert raised.status_code == 201 and raised.json()["defect"] == "DEF-001" and raised.json()["status"] == "confirmed"
    assert q.post(f"{base}/findings/{keys['CVE-2018-18074']['id']}/defect", headers=qh).json()["code"] == "already_raised"
    (defect,) = q.get(f"{t['base']}/qa/defects").json()["defects"]
    assert defect["severity"] == "high" and defect["title"].startswith(keys["CVE-2018-18074"]["key"] + ":")
    assert defect["source"] == {"finding": int(keys["CVE-2018-18074"]["key"].split("-")[1])}
    fixed = keys["CVE-2023-32681"]
    q.post(f"{base}/findings/{fixed['id']}/triage", headers=qh, json={"status": "fixed", "note": "Upgraded"})

    # A second scan: no duplicates; a fixed finding seen again is reopened; findings no longer seen are marked.
    executor_answers["security.scan"]["result"] = {
        "status": "completed", "findings": securityjob.parse(TRIVY)[:1], "database": {}, "web": {"status": "not_run"}}
    q.post(f"{base}/scans", headers=qh, json={"kinds": ["dependencies", "secrets"]})
    view = q.get(base).json()
    assert view["scans"][0]["summary"]["new"] == 0 and view["scans"][0]["summary"]["reopened"] == 1
    keys = {f["rule_id"]: f for f in view["findings"]}
    assert len(view["findings"]) == 5
    assert keys["CVE-2023-32681"]["status"] == "open" and "Seen again in scan 2" in keys["CVE-2023-32681"]["triage_note"]
    assert keys["CVE-2018-18074"]["seen_in_latest"] is False and keys["github-pat"]["seen_in_latest"] is False
    assert keys["zap-10038"]["seen_in_latest"] is True  # the web was not scanned this time: unchanged

    # A finding found by hand; readers and refusals.
    manual = q.post(f"{base}/findings", headers=qh, json={"title": "Password reset link never expires",
                                                          "severity": "high", "category": "web", "location": "/reset"})
    assert manual.status_code == 201 and manual.json()["tool"] == "manual" and manual.json()["status"] == "confirmed"
    assert d.get(base).status_code == 200 and d.get(base).json()["can_scan"] is False
    assert a.get(base).status_code == 403  # administrators oversee; they keep only the database
    with Session(engine) as db:
        events = [e for (e,) in db.execute(text("select event_type from audit_events where event_type like 'qa.%' and "
                                                "(event_type like '%scan%' or event_type like '%finding%' or "
                                                "event_type like '%vulnerability%') order by id"))]
    assert events[:4] == ["qa.vulnerability_db_update_started", "qa.vulnerability_db_update_succeeded",
                          "qa.security_scan_started", "qa.active_scan_authorised"]
    assert "qa.finding_raised_as_defect" in events and "qa.finding_recorded" in events
