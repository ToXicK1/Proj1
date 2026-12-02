"""Phase 4a: C4 diagrams are checked on the server, versioned, linked to component records and reviewed like any record."""

import copy

import pytest

from app.work import diagrams
from app.work.kinds import KINDS, InvalidBody, example, validate
from app.work.service import propose
from tests.test_portal import box  # noqa: F401  (fixture)
from tests.test_work import SA, _w, env  # noqa: F401  (fixture)

C4 = {"notation": "c4", "nodes": [
    {"id": "b", "type": "trust_boundary", "label": "Clinic network", "x": 0, "y": 0, "w": 400, "h": 300},
    {"id": "p", "type": "person", "label": "Patient", "x": -200, "y": 40},
    {"id": "api", "type": "container", "label": "Booking API", "technology": "FastAPI", "x": 20, "y": 40, "parent": "b"},
    {"id": "db", "type": "database", "label": "Bookings", "x": 20, "y": 180, "parent": "b"}],
    "edges": [{"id": "e1", "from": "p", "to": "api", "label": "books", "technology": "HTTPS"},
              {"id": "e2", "from": "api", "to": "db", "label": "reads and writes"}]}
FLOW = {"nodes": [{"id": "a", "type": "start", "label": "Start", "x": 0, "y": 0},
                  {"id": "z", "type": "end", "label": "End", "x": 0, "y": 90}],
        "edges": [{"id": "e", "from": "a", "to": "z", "label": ""}]}


def _changed(**node):
    """C4 with the API shape changed."""
    d = copy.deepcopy(C4)
    d["nodes"][2].update(node)
    return d


def test_sound_diagrams_pass_in_both_notations():
    assert diagrams.problems(C4, "container") == [] and diagrams.problems(FLOW) == []
    for kind in ("architecture_diagram", "process_flow"):
        body = example(KINDS[kind])
        body.pop("title")
        validate(KINDS[kind], body)  # the shape the AI is shown is itself accepted


@pytest.mark.parametrize(("value", "level", "words"), [
    ({"image": "data:png"}, None, "object with nodes"),
    ([], None, "object with nodes"),
    ({**C4, "notation": "uml"}, None, "notation"),
    ({**C4, "notation": []}, None, "notation"),
    ({"notation": "c4", "nodes": [], "edges": []}, None, "needs 1 to"),
    (C4, "system_context", "does not belong in a system context"),
    (_changed(type="component"), "container", "does not belong in a container"),
    (_changed(type="cloud"), "component", "must be one of"),
    (_changed(type=["container"]), "component", "must be one of"),
    (_changed(id="p"), "container", "id of its own"),
    (_changed(label=" "), "container", "needs a name"),
    (_changed(x=float("nan")), "container", "position"),
    (_changed(x=10 ** 400), "container", "position"),
    (_changed(x=True), "container", "position"),
    (_changed(parent="p"), "container", "inside a trust boundary"),
    (_changed(parent="gone"), "container", "inside a trust boundary"),
    (_changed(html="<script>"), "container", "not a valid shape"),
    ({**C4, "edges": [{"id": "e", "from": "p", "to": "gone"}]}, "container", "join two shapes"),
    ({**C4, "edges": [{"id": "e", "from": "p", "to": ["b"]}]}, "container", "join two shapes"),
    ({**C4, "edges": [{"id": "e", "from": "p", "to": "b"}]}, "container", "joins a trust boundary"),
])
def test_unsound_diagrams_are_refused_with_the_reason(value, level, words):
    assert any(words in p for p in diagrams.problems(value, level)), diagrams.problems(value, level)


def test_boundaries_cannot_contain_each_other():
    d = copy.deepcopy(C4)
    d["nodes"][0]["parent"] = "c"
    d["nodes"].append({"id": "c", "type": "trust_boundary", "label": "C", "x": 0, "y": 0, "parent": "b"})
    assert any("inside a trust boundary" in p for p in diagrams.problems(d, "container"))


def test_a_process_flow_stays_a_process_flow():
    validate(KINDS["process_flow"], {"flow_type": "as_is", "diagram": FLOW})
    with pytest.raises(InvalidBody):
        validate(KINDS["process_flow"], {"flow_type": "as_is", "diagram": C4})


def _diagram(env, diagram, level="container"):  # noqa: F811
    return env.architect.post(_w(env, f"/{SA}/items"), headers=env.sh, json={
        "kind": "architecture_diagram", "title": "Booking containers",
        "body": {"diagram_type": level, "diagram": diagram}})


def test_a_diagram_is_versioned_compared_linked_and_reviewed(env):  # noqa: F811
    bad = _diagram(env, _changed(component="CMP-001"))
    assert bad.status_code == 422 and bad.json()["problems"] == ["CMP-001 is not a component of this project"]
    made = env.architect.post(_w(env, f"/{SA}/items"), headers=env.sh, json={
        "kind": "component", "title": "Booking API", "body": {"responsibility": "Bookings", "type": "service"}})
    assert made.json()["key"] == "CMP-001"

    item = _diagram(env, _changed(component="CMP-001"))
    assert item.status_code == 201, item.text
    item = item.json()
    assert item["body"]["diagram"]["nodes"][2]["component"] == "CMP-001"
    url = _w(env, f"/items/{item['id']}")
    refused = env.architect.put(url, headers=env.sh, json={
        "expected_version": 1, "body": {"diagram_type": "container", "diagram": _changed(component="REQ-001")}})
    assert refused.status_code == 422
    edited = env.architect.put(url, headers=env.sh, json={
        "expected_version": 1, "body": {"diagram_type": "container", "diagram": C4}, "reason": "Unlinked"})
    assert edited.status_code == 200 and edited.json()["version"] == 2
    diff = env.architect.get(f"{url}/compare?a=1&b=2").json()["changes"]
    assert [c["field"] for c in diff] == ["diagram"] and diff[0]["after"] == C4

    # Only the architect edits; the diagram goes through the same package review, decided by a second architect.
    assert env.analyst.put(url, headers=env.ah, json={"expected_version": 2, "title": "Mine"}).status_code in (403, 404)
    assert env.analyst.get(url).status_code == 404
    package = env.architect.post(_w(env, f"/{SA}/packages"), headers=env.sh, json={"item_ids": [item["id"]]}).json()
    decide = _w(env, f"/packages/{package['id']}/decision")
    assert env.architect.post(decide, headers=env.sh, json={"decision": "approve"}).status_code in (403, 409)
    second, h = env.holder(SA)
    assert second.post(decide, headers=h, json={"decision": "approve"}).json()["status"] == "approved"
    assert env.analyst.get(url).json()["body"]["diagram"] == C4  # other departments now read the approved version


def test_the_ai_cannot_propose_an_unsound_diagram(env):  # noqa: F811
    from sqlalchemy.orm import Session

    from app.core.errors import AppError
    from app.projects.models import Project

    with Session(env.engine) as db:
        project = db.get(Project, env.project)
        with pytest.raises(AppError):
            propose(db, project, SA, agent="architect", kind="architecture_diagram", title="x", sources=[],
                    body={"diagram_type": "container", "diagram": _changed(component="CMP-009")})
        with pytest.raises(AppError):
            propose(db, project, SA, agent="architect", kind="architecture_diagram", title="x", sources=[],
                    body={"diagram_type": "container", "diagram": {"mermaid": "graph TD"}})
        item = propose(db, project, SA, agent="architect", kind="architecture_diagram", title="Context", sources=[],
                       body={"diagram_type": "container", "diagram": C4})
        assert item.status == "draft" and item.provenance == "ai_suggestion"
        db.rollback()
