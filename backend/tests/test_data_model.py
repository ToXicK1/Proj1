"""Phase 4b: data entities are checked, the AI's attributes are read leniently, and the SQL export is one PostgreSQL
accepts, or says what stands in its way."""

import copy
import uuid

import pytest
from sqlalchemy import text

from app.work import data_model as dm
from app.work.kinds import KINDS, InvalidBody, validate
from tests.test_portal import box  # noqa: F401  (fixture)
from tests.test_work import SA, _w, env  # noqa: F401  (fixture)


def _a(name, kind="text", key="none", **more):
    return {"name": name, "type": kind, "key": key, **more}


def _entity(key, title, attributes, **body):
    return {"key": key, "title": title, "version": 1, "body": {"description": f"A {title}", "attributes": attributes, **body}}


CLINIC = [
    _entity("ENT-001", "Patient", [_a("id", "uuid", "pk"), _a("full name", "varchar(120)"),
                                   _a("email", unique=True, description="Where the patient's letters go"),
                                   _a("dateOfBirth", "date", nullable=True),
                                   _a("last booking", "integer", nullable=True, references="Booking")]),
    _entity("ENT-002", "Booking", [_a("id", "integer", "pk"), _a("patient", "uuid", "fk", references="ENT-001"),
                                   _a("starts at", "timestamp"), _a("fee", "decimal(8,2)"), _a("order", "json")],
            indexes=["starts at", "unique (patient, starts at)", "whatever is slow"]),
    _entity("ENT-003", "Booking Note", [_a("booking", "bigint", "pk", references="Booking.id"), _a("line", "int", "pk"),
                                        _a("patient email", references="Patient.email")]),
]


def _changed(i, j, **more):
    d = copy.deepcopy(CLINIC)
    d[i]["body"]["attributes"][j].update(more)
    return d


def _run(engine, sql):
    """PostgreSQL itself runs the SQL, in a schema that is rolled back."""
    with engine.connect() as conn:
        name = f"ddl_{uuid.uuid4().hex}"
        conn.execute(text(f"CREATE SCHEMA {name}"))
        conn.execute(text(f"SET LOCAL search_path TO {name}"))
        conn.exec_driver_sql(sql)
        rows = conn.execute(text("select table_name, column_name, data_type, is_nullable from information_schema.columns "
                                 "where table_schema = :s"), {"s": name}).all()
        kinds = conn.execute(text("select contype::text, count(*) from pg_constraint c join pg_namespace n "
                                  "on n.oid = c.connamespace where nspname = :s and contype in ('p', 'f', 'u') "
                                  "group by 1"), {"s": name}).all()
        conn.rollback()
    return {(r[0], r[1]): (r[2], r[3]) for r in rows}, dict(kinds)


def test_postgresql_accepts_the_exported_schema(engine):
    out = dm.ddl(CLINIC)
    assert out["problems"] == [] and out["notes"] == [
        "ENT-002 Booking: the index 'whatever is slow' is not a list of its attributes, so it is not in the SQL"]
    columns, constraints = _run(engine, out["sql"])
    assert columns[("patient", "date_of_birth")] == ("date", "YES") and columns[("booking", "fee")] == ("numeric", "NO")
    assert columns[("booking", "starts_at")] == ("timestamp with time zone", "NO")
    assert columns[("booking", "order")] == ("jsonb", "NO")  # a reserved word is still a column
    assert constraints == {"p": 3, "f": 4, "u": 1}  # patient and booking reference each other


def test_text_in_a_record_is_never_sql(engine):
    hostile = [_entity("ENT-001", 'x"; DROP TABLE users; --', [_a('id"); DROP SCHEMA public; --', "uuid", "pk"),
                                                               _a("note", description="it's'; DROP TABLE users; -- \\")],
                       description="'); DROP TABLE users; --", indexes=['note"); DROP TABLE users; --'])]
    out = dm.ddl(hostile)
    columns, _ = _run(engine, out["sql"])
    assert set(columns) == {("x_drop_table_users", "id_drop_schema_public"), ("x_drop_table_users", "note")}
    assert dm.ddl(_changed(0, 1, type="text); DROP TABLE users; --"))["sql"] is None


@pytest.mark.parametrize(("entities", "words"), [
    (_changed(0, 1, type="a nice name"), "not a PostgreSQL type"),
    (_changed(0, 1, type="varchar(99999)"), "not a PostgreSQL type"),
    (_changed(0, 1, name="Email"), "two attributes become the column email"),
    (_changed(1, 1, references=""), "without saying what it references"),
    (_changed(1, 1, references="Doctor"), "not one of these entities"),
    (_changed(1, 1, references="Patient.phone"), "say which attribute"),
    (_changed(1, 1, references="Booking Note"), "say which attribute"),
    (_changed(1, 1, references="Patient.full name"), "not its only primary key or unique"),
    (_changed(1, 1, type="integer"), "is integer but patient.id is uuid"),
    ([*CLINIC, _entity("ENT-004", "booking", [_a("id", "uuid", "pk")])], "both become the table booking"),
])
def test_what_stands_in_the_way_is_said(entities, words):
    out = dm.ddl(entities)
    assert out["sql"] is None and any(words in p for p in out["problems"]), out["problems"]


def test_the_structure_of_attributes_is_checked():
    kind = KINDS["data_entity"]
    body = {"description": "x", "attributes": [_a("id", "uuid", "pk")]}
    validate(kind, body)
    for bad in ("id, name", [1], [{"name": "id"}], [_a("", "text")], [_a("id"), _a("ID")], [_a("id", key="primary")],
                [_a("id", nullable="no")], [_a("id", sql="x")], [_a("x" * 64)], {"id": "uuid"}, [_a(["id"])]):
        with pytest.raises(InvalidBody):
            validate(kind, {**body, "attributes": bad})


def test_the_ais_ways_of_writing_attributes_are_read():
    assert dm.normalise({"email": "text"}) == [_a("email")]
    assert dm.normalise(["email: text", "age"]) == [_a("email"), _a("age")]
    read = dm.normalise([{"name": " id ", "type": "uuid", "key": "Primary Key", "nullable": "no", "size": 3},
                         {"name": "patient", "key": "FK", "references": "Patient", "nullable": None},
                         {"name": "note", "type": "text", "key": None, "references": "none"},
                         {"name": "<attribute>", "type": "<text>"}])
    assert read == [_a("id", "uuid", "pk", nullable=False), _a("patient", "uuid", "fk", references="Patient"), _a("note")]
    assert dm.problems(read) == [] and dm.normalise("id, name") == "id, name"


def test_the_export_follows_who_may_read(env, engine):  # noqa: F811
    url = _w(env, "/database/ddl")
    assert env.architect.get(url).json()["code"] == "no_entities"
    made = []
    for e in CLINIC:
        r = env.architect.post(_w(env, f"/{SA}/items"), headers=env.sh,
                               json={"kind": "data_entity", "title": e["title"], "body": e["body"]})
        assert r.status_code == 201, r.text
        made.append(r.json())
    out = env.architect.get(url).json()
    assert out["problems"] == [] and out["view"] == "working" and "ENT-001 v1, ENT-002 v1" in out["sql"]
    _run(engine, out["sql"])

    assert env.analyst.get(url).json()["code"] == "no_entities"  # nothing approved yet
    package = env.architect.post(_w(env, f"/{SA}/packages"), headers=env.sh, json={"item_ids": [i["id"] for i in made]})
    second, h = env.holder(SA)
    assert second.post(_w(env, f"/packages/{package.json()['id']}/decision"), headers=h,
                       json={"decision": "approve"}).json()["status"] == "approved"
    edited = env.architect.put(_w(env, f"/items/{made[0]['id']}"), headers=env.sh,
                               json={"expected_version": 1, "title": "Person"})
    assert edited.status_code == 200
    seen = env.analyst.get(url).json()
    assert seen["view"] == "approved" and '"patient"' in seen["sql"] and '"person"' not in seen["sql"]
    stranger, _, _ = env.person()
    assert stranger.get(url).status_code == 404
