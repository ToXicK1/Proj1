"""Data entities (Phase 4b): the structure of an entity's attributes, and PostgreSQL DDL from the entity records.

Two levels of strictness, on purpose. A record may hold a draft in plain words (a type of "number", a reference to an
entity that is not written yet), so `problems` checks only its structure. The export is strict: it writes SQL only when
every entity can be expressed, and otherwise says what is missing. No text of a record is ever copied into SQL as
syntax: names are reduced to plain identifiers and quoted, types come from the list here, descriptions are literals.
"""

import re
import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.auth.models import User
from app.core.errors import AppError

KEYS = ("pk", "fk", "none")
ATTRIBUTE_KEYS = {"name", "type", "key", "nullable", "unique", "references", "description"}
MAX_ATTRIBUTES = 200
SA = "solution_architect"

# What people and the AI write, and the PostgreSQL type it means.
TYPES = {
    "text": "text", "string": "text", "str": "text", "email": "text", "url": "text", "enum": "text", "char": "text",
    "varchar": "text", "character varying": "text",
    "integer": "integer", "int": "integer", "int4": "integer", "smallint": "smallint", "bigint": "bigint",
    "int8": "bigint", "long": "bigint",
    "number": "numeric", "decimal": "numeric", "numeric": "numeric", "money": "numeric(12, 2)",
    "currency": "numeric(12, 2)", "float": "double precision", "double": "double precision",
    "double precision": "double precision", "real": "double precision",
    "boolean": "boolean", "bool": "boolean", "date": "date", "time": "time",
    "timestamp": "timestamptz", "timestamptz": "timestamptz", "datetime": "timestamptz",
    "timestamp with time zone": "timestamptz",
    "uuid": "uuid", "json": "jsonb", "jsonb": "jsonb", "object": "jsonb", "binary": "bytea", "bytea": "bytea",
}
_SIZED = re.compile(r"(varchar|character varying|char|string)\s*\(\s*(\d{1,5})\s*\)")
_NUMERIC = re.compile(r"(numeric|decimal)\s*\(\s*(\d{1,3})\s*(?:,\s*(\d{1,3})\s*)?\)")
_FAMILY = {"smallint": "whole number", "integer": "whole number", "bigint": "whole number"}


def sql_type(words: Any) -> str | None:
    """The PostgreSQL type for a written type, or None when it is not one this platform knows."""
    t = " ".join(str(words or "").lower().split())
    if t in TYPES:
        return TYPES[t]
    if (m := _SIZED.fullmatch(t)) and 1 <= int(m[2]) <= 10_000:
        return f"varchar({int(m[2])})"
    if (m := _NUMERIC.fullmatch(t)) and 1 <= int(m[2]) <= 100 and int(m[3] or 0) <= int(m[2]):
        return f"numeric({int(m[2])}, {int(m[3] or 0)})"
    return None


def _family(sql: str) -> str:
    base = sql.split("(")[0]
    return "text" if base == "varchar" else _FAMILY.get(base, base)


def _short(value: Any, limit: int) -> bool:
    return isinstance(value, str) and len(value) <= limit


def problems(value: Any) -> list[str]:
    """What is wrong with the structure of an entity's attributes. Empty when it is sound."""
    if not isinstance(value, list) or not 0 < len(value) <= MAX_ATTRIBUTES:
        return [f"'attributes' must be a list of 1 to {MAX_ATTRIBUTES} attributes"]
    out: list[str] = []
    seen: set[str] = set()
    for i, a in enumerate(value, 1):
        if not isinstance(a, dict) or not set(a) <= ATTRIBUTE_KEYS:
            out.append(f"attribute {i} is not valid: it may have {', '.join(sorted(ATTRIBUTE_KEYS))}")
            continue
        if not _short(a.get("name"), 63) or not a["name"].strip():
            out.append(f"attribute {i} needs a name of at most 63 characters")
            continue
        name = a["name"].strip()
        if name.lower() in seen:
            out.append(f"there are two attributes called '{name}'")
        seen.add(name.lower())
        if not _short(a.get("type"), 60) or not a["type"].strip():
            out.append(f"'{name}' needs a type")
        if a.get("key", "none") not in KEYS:
            out.append(f"the key of '{name}' must be pk, fk or none")
        if any(not isinstance(a.get(k, False), bool) for k in ("nullable", "unique")):
            out.append(f"nullable and unique of '{name}' must be true or false")
        if not (_short(a.get("references", ""), 400) and _short(a.get("description", ""), 1000)):
            out.append(f"'{name}' has a reference or description that is too long")
    return out[:20]


_YES, _NO = {"true", "yes", "y", "1"}, {"false", "no", "n", "0"}


def normalise(value: Any) -> Any:
    """The AI's attributes in the stored shape: small models write keys, flags and lists in many ways. Anything that
    cannot be read stays as it is, so `problems` refuses it. Placeholders copied from the example are dropped."""
    if isinstance(value, dict):  # {"email": "text"}
        value = [{"name": k, "type": v} for k, v in value.items()]
    if not isinstance(value, list):
        return value
    out: list[Any] = []
    for a in value:
        if isinstance(a, str):  # "email: text"
            name, _, kind = a.partition(":")
            a = {"name": name, "type": kind.strip() or "text"}
        if not isinstance(a, dict):
            out.append(a)
            continue
        n: dict[str, Any] = {}
        for k in ("name", "type", "references", "description"):
            v = a.get(k)
            if isinstance(v, str) and v.strip() and not v.strip().startswith("<"):
                n[k] = v.strip()
        if "name" not in n:
            continue
        if n.get("references", "").lower() in ("none", "null", "n/a", "-"):
            del n["references"]
        key = re.sub(r"[^a-z]", "", str(a.get("key") or "").lower())
        n["key"] = "pk" if key.startswith(("pk", "primary")) else "fk" if key.startswith(("fk", "foreign")) else "none"
        for k in ("nullable", "unique"):
            v = a.get(k)
            word = str(v).strip().lower()
            if word in _YES | _NO:
                n[k] = word in _YES
        n.setdefault("type", "uuid" if n["key"] != "none" else "text")
        out.append(n)
    return out


def identifier(words: str) -> str:
    """`Appointment Slot` and `appointmentSlot` become appointment_slot; "" when nothing usable is left."""
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", words)
    s = re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_")
    return (f"_{s}" if s[:1].isdigit() else s)[:63]


def _literal(text: str) -> str:
    return "'" + text.replace("\x00", "").replace("'", "''") + "'"


def _index(words: str, columns: dict[str, str]) -> tuple[bool, list[str]] | None:
    """`unique (email, clinic)` or `starts_at` as an index over known attributes, or None."""
    m = re.fullmatch(r"\s*(unique\b)?\s*(?:index\b)?\s*(?:on\b)?\s*\(?([^()]*)\)?\s*", words, re.IGNORECASE)
    if not m:
        return None
    names = [columns.get(identifier(part)) for part in m[2].split(",")]
    return (bool(m[1]), names) if all(names) and len(set(names)) == len(names) else None  # type: ignore[return-value]


def ddl(entities: list[dict[str, Any]]) -> dict[str, Any]:
    """PostgreSQL DDL for entity records (as `item_out` returns them): {"sql", "problems", "notes"}. `sql` is None when
    there are problems; notes are things worth knowing that do not stop the export."""
    wrong: list[str] = []
    notes: list[str] = []
    tables: dict[str, dict[str, Any]] = {}  # by record key
    by_name: dict[str, list[str]] = {}
    for e in entities:
        name = identifier(e["title"]) or identifier(e["key"])
        columns: dict[str, dict[str, Any]] = {}
        for i, a in enumerate(e["body"].get("attributes") or [], 1):
            if not isinstance(a, dict) or not isinstance(a.get("name"), str):
                wrong.append(f"{e['key']} {e['title']}: attribute {i} cannot be read; open the entity and save it again")
                continue
            col = identifier(a["name"]) or f"column_{i}"
            if col in columns:
                wrong.append(f"{e['key']} {e['title']}: two attributes become the column {col}")
            kind = sql_type(a.get("type"))
            if kind is None:
                wrong.append(f"{e['key']} {e['title']}: '{a['name']}' has the type '{a.get('type')}', which is not a "
                             f"PostgreSQL type this export knows")
            columns[col] = {**a, "sql": kind}
        tables[e["key"]] = {"name": name, "columns": columns, "entity": e}
        by_name.setdefault(name, []).append(e["key"])
        if not columns:
            wrong.append(f"{e['key']} {e['title']} has no attributes")
        elif not any(c.get("key") == "pk" for c in columns.values()):
            notes.append(f"{e['key']} {e['title']} has no primary key")
    for name, keys in by_name.items():
        if len(keys) > 1:
            wrong.append(f"{' and '.join(keys)} both become the table {name}")

    foreign: list[str] = []
    for key, t in tables.items():
        for col, a in t["columns"].items():
            where = f"{key} {t['entity']['title']}: '{a['name']}'"
            ref = str(a.get("references") or "").strip()
            if not ref:
                if a.get("key") == "fk":
                    wrong.append(f"{where} is a foreign key without saying what it references")
                continue
            head, _, tail = ref.partition(".")
            found = [head.strip().upper()] if head.strip().upper() in tables else by_name.get(identifier(head), [])
            if len(found) != 1:
                wrong.append(f"{where} references '{ref}', which is not one of these entities")
                continue
            target = tables[found[0]]
            primary = [c for c, v in target["columns"].items() if v.get("key") == "pk"]
            to = identifier(tail) if tail else (primary[0] if len(primary) == 1 else "")
            if to not in target["columns"]:
                wrong.append(f"{where} references '{ref}': say which attribute of {target['entity']['title']}")
                continue
            if primary != [to] and not target["columns"][to].get("unique"):
                wrong.append(f"{where} references {target['name']}.{to}, which is not its only primary key or unique")
                continue
            kinds = a["sql"], target["columns"][to]["sql"]
            if all(kinds) and _family(kinds[0]) != _family(kinds[1]):
                wrong.append(f"{where} is {kinds[0]} but {target['name']}.{to} is {kinds[1]}")
                continue
            foreign.append(f'ALTER TABLE "{t["name"]}" ADD FOREIGN KEY ("{col}") '
                           f'REFERENCES "{target["name"]}" ("{to}");')
    if wrong:
        return {"sql": None, "problems": wrong, "notes": notes}

    out = ["-- PostgreSQL schema, written by the platform from the data entity records:",
           "-- " + ", ".join(f"{k} v{t['entity']['version']}" for k, t in tables.items()), ""]
    after: list[str] = []
    for key, t in tables.items():
        primary = [c for c, v in t["columns"].items() if v.get("key") == "pk"]
        lines = []
        for col, a in t["columns"].items():
            needed = "" if a.get("nullable") and col not in primary else " NOT NULL"
            unique = " UNIQUE" if a.get("unique") and primary != [col] else ""
            lines.append(f'  "{col}" {a["sql"]}{needed}{unique}')
            if a.get("description"):
                after.append(f'COMMENT ON COLUMN "{t["name"]}"."{col}" IS {_literal(a["description"])};')
        if primary:
            lines.append("  PRIMARY KEY (" + ", ".join(f'"{c}"' for c in primary) + ")")
        out += [f'CREATE TABLE "{t["name"]}" (', ",\n".join(lines), ");"]
        if t["entity"]["body"].get("description"):
            out.append(f'COMMENT ON TABLE "{t["name"]}" IS {_literal(t["entity"]["body"]["description"])};')
        out.append("")
        for words in t["entity"]["body"].get("indexes") or []:
            index = _index(words, {c: c for c in t["columns"]})
            if index is None:
                notes.append(f"{key} {t['entity']['title']}: the index '{words}' is not a list of its attributes, so it "
                             f"is not in the SQL")
                continue
            after.append(f'CREATE {"UNIQUE " if index[0] else ""}INDEX ON "{t["name"]}" ('
                         + ", ".join(f'"{c}"' for c in index[1]) + ");")
    return {"sql": "\n".join([*out, *foreign, *after]).rstrip() + "\n", "problems": [], "notes": notes}


def export(db: Session, user: User, project_id: uuid.UUID) -> dict[str, Any]:
    """The SQL of the entities this person may read: the working versions for the architects and the Project Manager,
    the approved ones for the other departments."""
    from app.work import service as work

    listed = work.list_items(db, user, project_id, SA, kind="data_entity")
    if not listed["items"]:
        raise AppError(409, "no_entities", "There are no data entities to export yet")
    return {**ddl(listed["items"]), "view": listed["view"], "entities": len(listed["items"])}
