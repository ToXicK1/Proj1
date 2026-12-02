"""The structure of a drawn diagram (Phase 4a). Two notations are stored in a record's `diagram` field:

- a process flow: {"nodes": [{id, type, label, x, y}], "edges": [{id, from, to, label}]}
- a C4 diagram:   {"notation": "c4", "nodes": [...], "edges": [...]} with typed shapes, where a node may name the
  `component` record it stands for (CMP-001) and the trust boundary it is inside (`parent`).

The level of a C4 diagram is the record's `diagram_type`; it decides which shapes belong in it. Checked here on every
version, whoever wrote it (a person or the AI); the canvas is never the only check.
"""

from typing import Any

MAX_NODES, MAX_EDGES, LABEL_MAX, TEXT_MAX = 200, 400, 200, 2000
FLOW_SHAPES = ("start", "task", "decision", "end")
BOUNDARY = "trust_boundary"
CONTEXT = ("person", "system", "external_system", BOUNDARY)
CONTAINER = (*CONTEXT, "container", "database", "queue")
C4_SHAPES = (*CONTAINER, "component")
# The other diagram types (deployment, data flow, ...) may use every shape.
LEVEL_SHAPES: dict[str, tuple[str, ...]] = {"system_context": CONTEXT, "container": CONTAINER}

NODE_KEYS = {"flow": {"id", "type", "label", "x", "y"},
             "c4": {"id", "type", "label", "x", "y", "w", "h", "description", "technology", "component", "parent"}}
EDGE_KEYS = {"flow": {"id", "from", "to", "label"}, "c4": {"id", "from", "to", "label", "technology"}}


def _number(value: Any, low: int, high: int) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool) and low <= value <= high  # never NaN


def _text(value: Any, limit: int) -> bool:
    return isinstance(value, str) and len(value) <= limit


def problems(value: Any, diagram_type: Any = None, *, c4: bool = True) -> list[str]:
    """What is wrong with a diagram, in words the person drawing it can act on. Empty when it is sound."""
    if not isinstance(value, dict) or not set(value) <= {"notation", "nodes", "edges"}:
        return ["the diagram must be an object with nodes and edges"]
    if value.get("notation") not in (None, *(("c4",) if c4 else ())):
        return ["the diagram has an unknown notation"]
    style = "c4" if value.get("notation") else "flow"
    nodes, edges = value.get("nodes"), value.get("edges", [])
    if not isinstance(nodes, list) or not 0 < len(nodes) <= MAX_NODES:
        return [f"the diagram needs 1 to {MAX_NODES} shapes"]
    if not isinstance(edges, list) or len(edges) > MAX_EDGES:
        return [f"the diagram may have at most {MAX_EDGES} arrows"]
    out: list[str] = []
    shapes = C4_SHAPES if style == "c4" else FLOW_SHAPES
    allowed = LEVEL_SHAPES.get(str(diagram_type), shapes) if style == "c4" else shapes
    by_id: dict[str, dict] = {}
    for i, n in enumerate(nodes, 1):
        if not isinstance(n, dict) or not set(n) <= NODE_KEYS[style]:
            out.append(f"shape {i} is not a valid shape")
            continue
        if not _text(n.get("id"), 80) or not n["id"] or n["id"] in by_id:
            out.append(f"shape {i} needs an id of its own")
            continue
        by_id[n["id"]] = n
        if not _text(n.get("label"), LABEL_MAX) or not n["label"].strip():
            out.append(f"shape {i} needs a name of at most {LABEL_MAX} characters")
        name = str(n.get("label"))[:60]
        if n.get("type") not in shapes:
            out.append(f"'{name}' must be one of {', '.join(shapes)}")
        elif n["type"] not in allowed:
            out.append(f"'{name}' is a {n['type'].replace('_', ' ')}, which does not belong in a "
                       f"{str(diagram_type).replace('_', ' ')} diagram")
        if not (_number(n.get("x"), -100_000, 100_000) and _number(n.get("y"), -100_000, 100_000)):
            out.append(f"'{name}' needs a position")
        if any(k in n and not _number(n[k], 40, 20_000) for k in ("w", "h")):
            out.append(f"'{name}' has a size that is not valid")
        if not (_text(n.get("description", ""), TEXT_MAX) and _text(n.get("technology", ""), LABEL_MAX)):
            out.append(f"'{name}' has a description or technology that is too long")
        if "component" in n and (n.get("type") == BOUNDARY or not _text(n["component"], 40) or not n["component"]):
            out.append(f"'{name}' has a component link that is not valid")
    for n in by_id.values():
        if "parent" not in n:
            continue
        seen, at = {n["id"]}, n
        while "parent" in at:
            parent = by_id.get(at["parent"]) if isinstance(at["parent"], str) else None
            if parent is None or parent.get("type") != BOUNDARY or parent["id"] in seen:
                out.append(f"'{str(n.get('label'))[:60]}' must be inside a trust boundary of this diagram")
                break
            seen.add(parent["id"])
            at = parent
    ids: set[str] = set()
    for i, e in enumerate(edges, 1):
        if not isinstance(e, dict) or not set(e) <= EDGE_KEYS[style] or not _text(e.get("id"), 80) or not e["id"] \
                or e["id"] in ids:
            out.append(f"arrow {i} is not a valid arrow")
            continue
        ids.add(e["id"])
        ends = [by_id.get(e[k]) if isinstance(e.get(k), str) else None for k in ("from", "to")]
        if None in ends:
            out.append(f"arrow {i} must join two shapes of this diagram")
        elif any(n.get("type") == BOUNDARY for n in ends):
            out.append(f"arrow {i} joins a trust boundary; join the shapes inside it")
        if not (_text(e.get("label", ""), LABEL_MAX) and _text(e.get("technology", ""), LABEL_MAX)):
            out.append(f"arrow {i} has a label that is too long")
    return out[:20]


def component_keys(value: Any) -> set[str]:
    """The component records a checked diagram names."""
    return {n["component"] for n in (value or {}).get("nodes", []) if "component" in n}


EXAMPLES: dict[str, dict[str, Any]] = {
    "process_flow": {"nodes": [{"id": "n1", "type": "start", "label": "<where it starts>", "x": 0, "y": 0},
                               {"id": "n2", "type": "task", "label": "<step>", "x": 0, "y": 120}],
                     "edges": [{"id": "e1", "from": "n1", "to": "n2", "label": ""}]},
    "architecture_diagram": {
        "notation": "c4",
        "nodes": [{"id": "n1", "type": "person", "label": "<who uses it>", "x": 0, "y": 0},
                  {"id": "n2", "type": "system", "label": "<system>", "description": "<what it does>", "x": 0,
                   "y": 200}],
        "edges": [{"id": "e1", "from": "n1", "to": "n2", "label": "<what it does with it>"}]},
}
