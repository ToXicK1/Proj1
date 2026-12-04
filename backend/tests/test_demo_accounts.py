"""The demo account setup: its Project Manager can really be assigned to a project."""

import sys
import uuid

from fastapi.testclient import TestClient
from sqlalchemy import text

from app import demo
from tests.helpers import PASSWORD, signup_verify_login


def test_the_demo_project_manager_can_be_assigned_to_a_project(client, engine, settings, monkeypatch):
    client.app.state.settings.signup_mode = "shared"
    signup_verify_login(client, engine, f"first-{uuid.uuid4().hex[:8]}@example.com")  # the shared organization's admin
    monkeypatch.setenv("DEMO_PASSWORD", PASSWORD)
    monkeypatch.setattr(sys, "argv", ["demo", "--no-run"])
    monkeypatch.setattr(demo, "get_settings", lambda: settings)
    demo.main()
    demo.main()  # running it again changes nothing
    with engine.begin() as c:
        pam = c.execute(text("select id from users where email = 'demo.pm@aidlc.test'")).scalar_one()
        project = c.execute(text("select id from projects where name = :n"), {"n": demo.PROJECT_NAME}).scalar_one()
    admin = TestClient(client.app)
    csrf = admin.post("/api/v1/auth/login", json={"email": "demo.admin@aidlc.test", "password": PASSWORD}).json()["csrf_token"]
    r = admin.put(f"/api/v1/projects/{project}/manager", headers={"X-CSRF-Token": csrf}, json={"user_id": str(pam)})
    assert r.status_code == 200, r.text
    assert r.json()["project_manager_id"] == str(pam)
