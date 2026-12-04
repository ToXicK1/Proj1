"""A screen's wireframe: the `layout` field of a `screen` record, checked on every version, whoever wrote it.

    {"align": "center" | "left", "elements": [{"type": "button", "text": "Select winner", "style": {...}}, ...]}

Elements are drawn top to bottom by the Design Studio as plain elements; nothing in a layout is ever run or inserted
as HTML. Styles are limited to a short list of visual properties whose values are short and cannot load anything.
"""

import re
from typing import Any

MAX_ELEMENTS, TEXT_MAX, VALUE_MAX = 100, 500, 60
ALIGN = ("center", "left")
# Shown as what they are; any other type (a wheel, a chart) is drawn as a labelled placeholder box.
KNOWN = ("heading", "text", "button", "input", "image", "list", "card", "message", "link", "divider", "form", "nav")
STYLE = ("color", "backgroundColor", "fontSize", "fontWeight", "fontFamily", "padding", "margin", "border",
         "borderRadius", "width", "height", "textAlign")
_TYPE = re.compile(r"^[a-z][a-z0-9_ \-]{0,39}$")
_UNSAFE = re.compile(r"url\s*\(|expression|javascript:|[<>;{}\\]|@import", re.I)
_CSS = {"background": "backgroundColor", "background_color": "backgroundColor", "font_size": "fontSize",
        "font": "fontFamily", "font_weight": "fontWeight", "border_radius": "borderRadius", "text_align": "textAlign"}


def problems(value: Any) -> list[str]:
    """What is wrong with a layout, in words the designer can act on. Empty when it is sound."""
    if not isinstance(value, dict) or not set(value) <= {"align", "elements"}:
        return ["the layout must be an object with elements (and optionally align)"]
    if value.get("align", "center") not in ALIGN:
        return [f"align must be one of {', '.join(ALIGN)}"]
    elements = value.get("elements")
    if not isinstance(elements, list) or len(elements) > MAX_ELEMENTS:
        return [f"the layout needs a list of at most {MAX_ELEMENTS} elements"]
    out: list[str] = []
    for i, e in enumerate(elements, 1):
        if not isinstance(e, dict) or not set(e) <= {"type", "text", "style"}:
            out.append(f"element {i} may only have a type, a text and a style")
            continue
        if not isinstance(e.get("type"), str) or not _TYPE.match(e["type"]):
            out.append(f"element {i} needs a type of lowercase letters, such as button or heading")
        if not isinstance(e.get("text", ""), str) or len(e.get("text", "")) > TEXT_MAX:
            out.append(f"the text of element {i} must be at most {TEXT_MAX} characters")
        style = e.get("style", {})
        if not isinstance(style, dict):
            out.append(f"the style of element {i} must be an object")
            continue
        for k, v in style.items():
            if k not in STYLE:
                out.append(f"element {i}: '{k}' is not a style this wireframe uses ({', '.join(STYLE)})")
            elif not (isinstance(v, str | int | float) and not isinstance(v, bool)) or len(str(v)) > VALUE_MAX \
                    or _UNSAFE.search(str(v)):
                out.append(f"element {i}: the value of '{k}' must be a short plain value such as 16px or #1f2a44")
    return out[:20]


def _style(raw: Any) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if not isinstance(raw, dict):
        return out
    for k, v in raw.items():
        key = _CSS.get(str(k).lower(), str(k))
        key = re.sub(r"[-_](\w)", lambda m: m[1].upper(), key)
        if key in STYLE and isinstance(v, str | int | float) and not isinstance(v, bool) \
                and len(str(v)) <= VALUE_MAX and not _UNSAFE.search(str(v)):
            out[key] = v
    return out


def from_mockup(mockup: Any) -> dict[str, Any] | None:
    """The AI's mockup ({"layout": "centered", "elements": [...]} or a bare list of elements) as a layout, keeping
    only what a layout may hold. None when there is nothing to draw."""
    if isinstance(mockup, list):
        mockup = {"elements": mockup}
    if not isinstance(mockup, dict) or not isinstance(mockup.get("elements"), list):
        return None
    elements = []
    for e in mockup["elements"][:MAX_ELEMENTS]:
        if isinstance(e, str) and e.strip():
            e = {"type": "text", "text": e}
        if not isinstance(e, dict):
            continue
        kind = re.sub(r"[^a-z0-9_ \-]", "", str(e.get("type") or "text").lower())[:40] or "text"
        if not kind[0].isalpha():
            kind = "text"
        text = e.get("text") or e.get("label") or e.get("content") or e.get("placeholder") or ""
        element: dict[str, Any] = {"type": kind}
        if isinstance(text, str) and text.strip():
            element["text"] = text.strip()[:TEXT_MAX]
        style = _style(e.get("style"))
        if style:
            element["style"] = style
        elements.append(element)
    if not elements:
        return None
    align = "left" if str(mockup.get("layout", "")).lower().startswith("left") else "center"
    return {"align": align, "elements": elements}
