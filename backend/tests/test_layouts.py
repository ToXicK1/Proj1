"""A screen's wireframe (`layout`) is checked on the server, whoever wrote it."""

import pytest

from app.work import from_deliverables as fd
from app.work import layouts
from app.work.kinds import KINDS, InvalidBody, validate

MOCKUP = {"layout": "centered", "elements": [
    {"text": "Select Winner", "type": "button", "style": {"color": "#ffffff", "padding": "15px 30px",
                                                          "backgroundColor": "#007BFF", "cursor": "pointer"}},
    {"type": "wheel", "style": {"width": "200px", "border": "2px solid #007BFF", "borderRadius": "50%"}},
    {"text": "Winning email will be highlighted here...", "type": "message", "style": {"font": "Arial"}}]}


def test_the_mockups_layout_is_kept_with_only_safe_styles():
    layout = layouts.from_mockup(MOCKUP)
    assert layout == {"align": "center", "elements": [
        {"type": "button", "text": "Select Winner",
         "style": {"color": "#ffffff", "padding": "15px 30px", "backgroundColor": "#007BFF"}},  # no cursor
        {"type": "wheel", "style": {"width": "200px", "border": "2px solid #007BFF", "borderRadius": "50%"}},
        {"type": "message", "text": "Winning email will be highlighted here...", "style": {"fontFamily": "Arial"}}]}
    assert layouts.problems(layout) == []
    planned, _ = fd.plan("refined_mockups", {"screens": {"Draw Page": {"mockup": MOCKUP,
                                                                       "description": "The client picks a winner"}}})
    assert planned[0][3]["layout"] == layout


@pytest.mark.parametrize("bad", [
    {"elements": [{"type": "button", "style": {"backgroundColor": "url(https://x.test/a.png)"}}]},
    {"elements": [{"type": "button", "style": {"color": "red; position: fixed"}}]},
    {"elements": [{"type": "button", "style": {"position": "fixed"}}]},
    {"elements": [{"type": "<script>"}]},
    {"elements": [{"type": "text", "html": "<b>x</b>"}]},
    {"elements": "not a list"},
    {"align": "middle", "elements": []},
])
def test_anything_that_could_load_or_run_something_is_refused(bad):
    assert layouts.problems(bad)
    with pytest.raises(InvalidBody):
        validate(KINDS["screen"], {"purpose": "x", "layout": bad})


def test_nothing_to_draw_means_no_layout():
    assert layouts.from_mockup({"layout": "centered"}) is None and layouts.from_mockup("a picture") is None
