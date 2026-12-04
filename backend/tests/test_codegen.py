"""Code written one file at a time (RD-35): a plan, one reply per file, then real build and test rounds."""

import httpx
import pytest

from app.agents import codegen
from tests.test_portal import FakeSandbox, box, env  # noqa: F401  (fixtures)
from tests.test_sandbox_flow import CODE, _instruct, _reach_code

GOOD = "def add(a, b):\n    return a + b\n"
TEST = "from app.core import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n"
PLAN = {"plan": "Adds numbers", "tests_to_write": ["add"], "known_limits": "none", "files": [
    {"path": "app/__init__.py", "purpose": "package"}, {"path": "app/core.py", "purpose": "add(a, b)"},
    {"path": "tests/test_core.py", "purpose": "tests"}]}


def block(path, content, cause=""):
    return (f"cause: {cause}\n" if cause else "") + f"path: {path}\n```python\n{content}```\n"


class Script:
    """Answers in order; keeps what was asked."""

    def __init__(self, *replies):
        self.replies, self.asked = list(replies), []

    def __call__(self, task, user, keys, accept):
        self.asked.append(user)
        reply = self.replies.pop(0)
        if isinstance(reply, str):
            reply, problems = codegen.parse_code(reply)
            assert not problems
        return None if reply is None or accept(reply) else reply


def run(script, results, previous=None, instructed=False):
    seen = []

    def check(files):
        seen.append({f["path"]: f["content"] for f in files})
        return results.pop(0)

    out = codegen.build(script, check, brief="<project_input>add</project_input>", feedback="it must add",
                        previous=previous or {}, instructed=instructed, note=lambda *a: None)
    return out, seen


def outcome(text, passed=False):
    return {"status": "completed", "checks": {"build": {"passed": True, "summary": "ok"}, "unit_tests": {
        "passed": passed, "summary": f"Tests: {text}", "output": f"output of {text}"}}}


def files_of(out):
    return {f["path"]: f["content"] for f in out["source_files"]}


def test_files_are_planned_written_and_checked():
    script = Script(PLAN, block("app/core.py", GOOD), block("tests/test_core.py", TEST))
    out, seen = run(script, [outcome("1 passed", True)])
    assert files_of(out) == {"app/__init__.py": "", "app/core.py": GOOD, "tests/test_core.py": TEST} == seen[0]
    assert GOOD in script.asked[2]  # the test is written against the real module
    assert out["plan"] == "Adds numbers" and out["known_limits"] == "none"


def test_an_undefined_name_is_sent_back_before_anything_runs():
    script = Script(PLAN, block("app/core.py", "def add(a, b):\n    return a + c\n"),
                    block("app/core.py", "<<<<<<< SEARCH\n    return a + c\n=======\n    return a + b\n>>>>>>> REPLACE\n", "c"),
                    block("tests/test_core.py", TEST))
    out, seen = run(script, [outcome("1 passed", True)])
    assert "undefined name 'c'" in script.asked[2] and len(seen) == 1 and files_of(out)["app/core.py"] == GOOD


def test_real_failures_are_corrected_and_a_worse_attempt_is_undone():
    previous = {"app/core.py": "def add(a, b):\n    return a\n", "tests/test_core.py": TEST}
    script = Script(block("app/core.py", "x = 1\n", "wrong"), block("app/core.py", GOOD, "adds nothing"))
    out, seen = run(script, [outcome("1 failed, 2 passed"), outcome("3 failed"),
                             outcome("3 passed", True)], previous)
    assert "output of 1 failed" in script.asked[0] and "it must add" in script.asked[0]
    assert "output of 1 failed" in script.asked[1] and "was undone" in script.asked[1]
    assert previous["app/core.py"] in script.asked[1]  # the better version is the one corrected
    assert files_of(out)["app/core.py"] == GOOD and len(seen) == 3


def test_it_stops_at_the_limit_and_returns_the_best_attempt():
    previous = {"app/core.py": "x = 1\n", "tests/test_core.py": TEST}
    script = Script(*[block("app/core.py", f"x = {i}\n", "try") for i in range(2, 2 + codegen.MAX_ROUNDS)])
    out, seen = run(script, [outcome("1 failed")] + [outcome("2 failed")] * codegen.MAX_ROUNDS, previous)
    assert len(seen) == codegen.MAX_ROUNDS + 1 and files_of(out) == previous


def test_a_file_can_be_kept_when_a_person_asked_for_changes():
    plan = {**PLAN, "files": [{"path": "app/core.py", "purpose": "", "action": "keep"},
                              {"path": "tests/test_core.py", "purpose": "", "action": "write"}]}
    out, _ = run(Script(plan, block("tests/test_core.py", TEST)), [outcome("1 passed", True)],
                 {"app/core.py": GOOD, "old.py": "x = 1\n"}, instructed=True)
    assert files_of(out) == {"app/core.py": GOOD, "tests/test_core.py": TEST}


@pytest.mark.parametrize("path", ["../x.py", "/etc/x.py", "C:/x.py", "a/../../x_test.py", ""])
def test_unsafe_paths_are_refused(path):
    plan = {**PLAN, "files": [{"path": path, "purpose": "x"}, {"path": "test_a.py", "purpose": "x"}]}
    assert "not allowed" in codegen._plan_ok({})(plan)
    assert "not allowed" in codegen._file_ok(None, {})({"path": path, "content": "x"})


def test_a_plan_without_tests_is_refused():
    assert "test file" in codegen._plan_ok({})({**PLAN, "files": [{"path": "a.py", "purpose": "x"}]})


def test_edits_change_only_the_named_lines():
    assert codegen.apply_edits("a\nb\nc\n", "<<<<<<< SEARCH\nb\n=======\nB\n>>>>>>> REPLACE\n") == ("a\nB\nc\n", "")
    assert "found 2 times" in codegen.apply_edits("b\nb\n", "<<<<<<< SEARCH\nb\n=======\nB\n>>>>>>> REPLACE\n")[1]
    assert "found 0 times" in codegen.apply_edits("a\n", "<<<<<<< SEARCH\nb\n=======\nB\n>>>>>>> REPLACE\n")[1]
    assert "not in the form" in codegen.apply_edits("a\n", "<<<<<<< SEARCH\nb\n")[1]
    assert codegen.apply_edits("a\n", "whole\n") == ("whole\n", "")


def test_long_files_are_shown_as_outlines():
    long = "import os\n\nclass Store:\n    def add(self, a, b=1) -> int:\n        \"\"\"Adds.\"\"\"\n        return 1\n" + "# x\n" * 4000
    shown = codegen._shown({"app/store.py": long, "a.html": "<p>{{ name }}</p>"})
    assert "def add(self, a, b=1) -> int: ...  # Adds." in shown and "return 1" not in shown and "{{ name }}" in shown
    assert "return 1" in codegen._shown({"app/store.py": long}, ("app/store.py",))  # the failing file is always whole


def test_a_cut_off_code_block_is_not_accepted():
    assert codegen.parse_code("path: a.py\n```python\nx = 1\n")[1]
    assert codegen.parse_code("no code")[1]
    inner = codegen.parse_code("**path:** `README.md`\n```\nRun:\n```sh\npytest\n```\nDone\n```")[0]
    assert inner["path"] == "README.md" and inner["content"].endswith("Done\n")


def test_the_code_step_uses_it_when_switched_on(env):  # noqa: F811
    env.client.app.state.settings.code_file_by_file = True
    plain = type(env.model).handler
    replies = []

    def handler(request):
        import json

        body = json.loads(request.content)
        system, user = body["messages"][0]["content"], body["messages"][1]["content"]
        if "one file at a time" not in system and "correct one file" not in system:
            return plain(env.model, request)
        replies.append(user)
        if "only plan it" in system:
            text = json.dumps(PLAN)
        elif "<write>app/core.py</write>" in user:
            text = block("app/core.py", GOOD)
        elif "<write>tests/test_core.py</write>" in user:
            text = block("tests/test_core.py", TEST)
        else:
            text = block("app/core.py", GOOD + "# fixed\n", "fixed")
        return httpx.Response(200, json={"model": body["model"], "usage": {"prompt_tokens": 1, "completion_tokens": 1},
                                         "choices": [{"finish_reason": "stop", "message": {"content": text}}]})

    env.client.app.state.provider_transport = httpx.MockTransport(handler)
    env.box.results = [FakeSandbox.verdict(tests=False, output="boom")]
    person, h = _reach_code(env)
    assert env.step_status(CODE) == "Awaiting Review"
    item = env.item(CODE, person)
    assert len(item["versions"]) == 1  # the rounds inside the run are one version
    assert len(env.box.jobs) == 3  # failed, corrected, and the stage's own mandatory check
    assert "boom" in replies[-1] and "# fixed" in str(item["versions"][0]["content"])
    assert _instruct(env, person, h).json()["code"] == "nothing_to_retry"
