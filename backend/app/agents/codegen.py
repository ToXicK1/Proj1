"""Writes a code deliverable one file at a time, for models too small to write a whole project in one reply (RD-35).

1. Plan: the files the project needs, in writing order.
2. Write each file in its own call, seeing the files already written (outlines, when the whole text would not fit).
   Python is parsed (never run), and syntax errors and undefined names are sent back.
3. Build and test in the sandbox, and give the model the real failures, one edited file per round. A round that makes
   the result worse is undone.

Nothing here decides anything: the result is checked again by the stage's own mandatory sandbox run and sensors, and a
person approves it. All rounds together are one version of the deliverable, and the stage's rework limit is unchanged.
"""

import ast
import re
from collections.abc import Callable
from typing import Any

from pyflakes import checker, messages

from app.sandbox_client import SAFE_PATH, SandboxUnavailable

MAX_FILES = 12
FILE_FIXES = 2  # per file, for problems found by reading it
MAX_ROUNDS = 8  # build and test rounds that fix a failure
MAX_CHARS = 40_000
OUTPUT_CHARS = 3500
FULL_TEXT_CHARS = 9000  # of other files shown whole in one prompt; the rest are shown as outlines

# ask(task, user, keys, accept) -> the reply, or None if it was unusable. Keys with content are read by parse_code.
Ask = Callable[..., dict[str, Any] | None]
Files = dict[str, str]

PLAN_TASK = (
    "The project is written one file at a time. In this step only plan it; write no code. files is a JSON list, in "
    "writing order, of every file the project will have, each an object with path, purpose (the functions and classes "
    "it has with their parameters and what they return, and what it uses from the other files) and action: 'write' to "
    "write it, or 'keep' to leave an existing file exactly as it is. Put modules before the files that import them and "
    "tests last. Plan only what is needed. plan is a short text. You may add known_limits: what the project will not do.")
CODE_REPLY = (
    "Reply with a first line 'path: ' and the file's path, then the file's whole text in one code block that starts "
    "with ``` on a line of its own and ends with ``` on a line of its own. Do not use JSON.")
FILE_TASK = (
    "The project is written one file at a time. Write only the one file named in <write>, complete, with no "
    "placeholders. Import every module you use. Use the other files exactly as they are written. " + CODE_REPLY)
EDIT_REPLY = (
    "Reply with a line 'cause: ' that says what is wrong, a line 'path: ' with the file to change, and one code block "
    "that starts and ends with ``` on a line of its own. In it, change only the lines that are wrong, with one or more "
    "edits in exactly this form:\n<<<<<<< SEARCH\nlines copied exactly from the file, enough to be found only once\n"
    "=======\nthe new lines\n>>>>>>> REPLACE\nTo add a new file, or if most of a file is wrong, put the file's whole "
    "text in the code block instead. Do not use JSON.")
REPAIR_TASK = "One file you wrote has problems, listed in <problems>. Correct them and keep the rest. " + EDIT_REPLY
FIX_TASK = (
    "The project was built and tested, and the real results are in <check_results>. Find the cause and correct one "
    "file, keeping everything in it that works. Correct the code when the code is wrong; change a test only "
    "when the test itself is wrong, and never delete a test or make it check less. " + EDIT_REPLY)


def problems_in(path: str, content: str) -> list[str]:
    """What reading a Python file shows to be wrong: syntax errors and names that do not exist. It is never run."""
    if not path.endswith(".py"):
        return []
    try:
        tree = ast.parse(content)
    except (SyntaxError, ValueError, RecursionError) as exc:
        return [f"line {getattr(exc, 'lineno', '?')}: {str(exc)[:200]}"]
    found = checker.Checker(tree, filename=path).messages
    bad = (messages.UndefinedName, messages.UndefinedLocal, messages.UndefinedExport, messages.ReturnOutsideFunction)
    return [f"line {m.lineno}: {m.message % m.message_args}" for m in found if isinstance(m, bad)][:10]


def parse_code(text: str) -> tuple[dict[str, Any] | None, list[str]]:
    """A reply with a path and one code block. Code inside JSON must be escaped, which small models get wrong."""
    lines = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip().splitlines()
    fences = [i for i, line in enumerate(lines) if re.match(r"^```[\w.+-]*\s*$", line)]
    if len(fences) < 2 or fences[-1] == fences[0] + 1:
        return None, ["there was no complete code block; the file may be too long, so write it shorter"]
    out: dict[str, Any] = {"cause": "", "path": ""}
    for line in lines[:fences[0]]:
        head = re.match(r"^[*`\s]*(path|cause)[*`\s]*:[*`\s]*(.+?)[`*\s]*$", line, re.IGNORECASE)
        if head and not out[head.group(1).lower()]:
            out[head.group(1).lower()] = head.group(2)
    out["content"] = "\n".join(lines[fences[0] + 1:fences[-1]]) + "\n"
    return out, []


def apply_edits(text: str, content: str) -> tuple[str | None, str]:
    """The file after the reply's SEARCH/REPLACE edits (or its whole new text), or None and what is wrong."""
    if "<<<<<<< SEARCH" not in content:
        return content, ""
    edits = re.findall(r"^<{7} SEARCH\n(.*?)^={7}\n(.*?)^>{7} REPLACE", content, re.DOTALL | re.MULTILINE)
    if not edits or len(edits) != content.count("<<<<<<< SEARCH"):
        return None, "an edit was not in the form SEARCH, =======, REPLACE"
    for old, new in edits:
        if not old.strip():
            return None, "a SEARCH part was empty"
        if text.count(old) != 1:
            return None, (f"the lines of a SEARCH part were found {text.count(old)} times in the file, not once; copy "
                          f"them exactly, with their spaces: {old[:200]!r}")
        text = text.replace(old, new)
    return text, ""


def outline(path: str, content: str) -> str:
    """What other files need to know about a file: a Python file's imports, classes, functions and first doc line."""
    if not path.endswith(".py"):
        found = sorted(set(re.findall(r"\{\{\s*\w+\s*\}\}", content)))
        ids = sorted(set(re.findall(r"""\b(?:id|name|action|class)=["'][^"'{}]+["']""", content)))
        return "\n".join([f"({len(content)} characters)", *(["placeholders: " + " ".join(found)] if found else []),
                          *([" ".join(ids)[:900]] if ids else [])])
    try:
        tree = ast.parse(content)
    except (SyntaxError, ValueError, RecursionError):
        return content[:2000]
    out: list[str] = []

    def walk(body: list[ast.stmt], pad: str) -> None:
        for node in body:
            if isinstance(node, ast.ClassDef):
                out.append(f"{pad}class {node.name}({', '.join(ast.unparse(b) for b in node.bases)}):")
                walk(node.body, pad + "    ")
            elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                returns = f" -> {ast.unparse(node.returns)}" if node.returns else ""
                doc = (ast.get_docstring(node) or "").split("\n")[0][:160]
                out.append(f"{pad}def {node.name}({ast.unparse(node.args)}){returns}: ..." + (f"  # {doc}" if doc else ""))
            elif isinstance(node, ast.Import | ast.ImportFrom | ast.Assign | ast.AnnAssign):
                out.append(pad + ast.unparse(node)[:160])

    walk(tree.body, "")
    return "\n".join(out)[:3000]


def _path_problem(path: Any) -> str | None:
    if not isinstance(path, str) or not SAFE_PATH.match(path) or ".." in path or len(path) > 200:
        return f"the path {str(path)[:80]!r} is not allowed; use a relative path such as app/core.py"
    return None


def _is_test(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return (name.startswith("test_") and name.endswith(".py")) or name.endswith(".test.js")


def _plan_ok(previous: Files) -> Callable[[dict[str, Any]], str | None]:
    def accept(reply: dict[str, Any]) -> str | None:
        files = reply.get("files")
        if not isinstance(files, list) or not files or not all(isinstance(f, dict) for f in files):
            return "files must be a list of objects with path, purpose and action"
        if len(files) > MAX_FILES:
            return f"at most {MAX_FILES} files"
        paths = [f.get("path") for f in files]
        bad = next(filter(None, map(_path_problem, paths)), None)
        if bad:
            return bad
        if len(set(paths)) != len(paths):
            return "a path is listed twice"
        if not any(_is_test(p) for p in paths):
            return "there must be a test file named test_*.py or *.test.js"
        if any(f.get("action") == "keep" and f["path"] not in previous for f in files):
            return "only a file that already exists can have the action keep"
        return None

    return accept


def _file_ok(expected: str | None, known: Files) -> Callable[[dict[str, Any]], str | None]:
    def accept(reply: dict[str, Any]) -> str | None:
        path, content = reply.get("path"), reply.get("content")
        if not isinstance(content, str) or len(content) > MAX_CHARS:
            return f"content must be the file's whole text, at most {MAX_CHARS} characters"
        if expected is not None:
            return None  # the file asked for is the file written, whatever path it repeats
        if _path_problem(path):
            return _path_problem(path)
        if path not in known and len(known) >= MAX_FILES:
            return f"at most {MAX_FILES} files"
        return None

    return accept


def _edit_ok(files: Files, only: str | None = None) -> Callable[[dict[str, Any]], str | None]:
    """Checks that the edits fit the file, and puts the file's whole new text in the reply."""
    basic = _file_ok(None, files)

    def accept(reply: dict[str, Any]) -> str | None:
        if only is not None:
            reply["path"] = only
        problem = basic(reply)
        if problem:
            return problem
        text, problem = apply_edits(files.get(reply["path"], ""), reply["content"])
        if text is None:
            if "found 0 times" in problem and reply["path"] in files:  # it may have seen only an outline
                problem += (f". This is the whole text of {reply['path']}; copy SEARCH lines from it:\n"
                            f"<file path=\"{reply['path']}\">\n{files[reply['path']][:MAX_CHARS]}\n</file>\n")
            return problem
        if text == files.get(reply["path"]):
            return "the edit changes nothing"
        reply["content"] = text
        return None

    return accept


def _shown(files: Files, first: tuple[str, ...] = ()) -> str:
    """Whole texts while they fit, the named files first; outlines for the rest."""
    left, whole = FULL_TEXT_CHARS, set()
    code_first = sorted(files, key=lambda p: (not p.endswith((".py", ".js")), len(files[p])))
    for path in dict.fromkeys([*(p for p in first if p in files), *code_first]):
        if len(files[path]) <= left or path in first[:1]:
            whole.add(path)
            left -= len(files[path])
    return "\n".join(f'<file path="{p}">\n{c}\n</file>' if p in whole
                     else f'<file path="{p}" shown="outline">\n{outline(p, c)}\n</file>'
                     for p, c in files.items()) or "(none yet)"


def _named_in(text: str, files: Files) -> tuple[str, ...]:
    """The files a failure talks about, the most mentioned first."""
    return tuple(sorted((p for p in files if p in text), key=lambda p: -text.count(p)))


def _listing(plan: list[dict[str, Any]]) -> str:
    return "\n".join(f"- {f['path']}: {str(f.get('purpose', ''))[:800]}" for f in plan)


def score(result: dict[str, Any]) -> tuple[int, int, int]:
    """Higher is better: it builds, it has fewer failures, more tests pass. Only used to keep the best attempt."""
    checks = result.get("checks") or {}
    tests = checks.get("unit_tests") or {}
    text = str(tests.get("summary", ""))
    failures = sum(int(n) for n in re.findall(r"(\d+) (?:failed|errors?)\b", text))
    if not tests.get("passed") and not failures:
        failures = 999  # the tests did not run at all
    passed = re.search(r"(\d+) passed", text)
    return int(bool((checks.get("build") or {}).get("passed"))), -failures, int(passed.group(1)) if passed else 0


def _all_passed(result: dict[str, Any]) -> bool:
    checks = result.get("checks") or {}
    return bool(checks) and all(bool(c.get("passed")) for c in checks.values())


def _failures(result: dict[str, Any]) -> str:
    return "\n".join(f"{name}: {c.get('summary', '')}\n{str(c.get('output', ''))[-OUTPUT_CHARS:]}"
                     for name, c in (result.get("checks") or {}).items() if not c.get("passed"))


def build(ask: Ask, check: Callable[[list[dict[str, str]]], dict[str, Any]], *, brief: str, feedback: str,
          previous: Files, instructed: bool, note: Callable[[str, dict[str, Any]], None]) -> dict[str, Any] | None:
    """The deliverable's content, or None if the model never gave a usable plan or file.

    Code that only failed its checks (nobody asked for changes) is corrected; everything else is planned afresh."""
    files: Files = {}
    plan: dict[str, Any] = {}
    if previous and not instructed:
        files = dict(previous)
        plan = {"plan": "Corrects the failures of the previous version.", "files": [{"path": p} for p in files],
                "tests_to_write": "None: the tests are in the project", "known_limits": "See the previous version."}
    else:
        existing = "\n".join(f"- {p} ({len(c)} characters)" for p, c in previous.items()) or "none"
        reply = ask(PLAN_TASK, f"{brief}\n<existing_files>\n{existing}\n</existing_files>",
                    ("plan", "files"), _plan_ok(previous))
        if reply is None:
            return None
        plan = reply
        steps = plan["files"]
        note(f"Planned {len(steps)} files", {"files": [f["path"] for f in steps]})
        for number, step in enumerate(steps, 1):
            path = step["path"]
            if step.get("action") == "keep":
                files[path] = previous[path]
                continue
            if path.endswith("__init__.py"):
                files[path] = ""  # nothing to write: it only marks a package
                continue
            context = (f"{brief}\n<planned_files>\n{_listing(steps)}\n</planned_files>\n<written_files>\n"
                       f"{_shown(files)}\n</written_files>\n<write>{path}</write>")
            reply = ask(FILE_TASK, context, ("path", "content"), _file_ok(path, files))
            if reply is None:
                return None
            files[path] = reply["content"]
            found = problems_in(path, files[path])
            for _ in range(FILE_FIXES):
                if not found:
                    break
                others = {p: c for p, c in files.items() if p != path}
                reply = ask(REPAIR_TASK, f"<files>\n{_shown(others)}\n</files>\n<file path=\"{path}\">\n{files[path]}\n"
                            "</file>\n<problems>\n" + "\n".join(found) + "\n</problems>",
                            ("cause", "path", "content"), _edit_ok(files, path))
                if reply is None:
                    break
                files[path] = reply["content"]
                found = problems_in(path, files[path])
            note(f"Wrote {path} ({number} of {len(steps)})",
                 {"lines": files[path].count("\n") + 1, "problems": found})

    files = _until_it_passes(ask, check, files, feedback, note)
    return {"plan": plan["plan"], "source_files": [{"path": p, "content": c} for p, c in files.items()],
            "tests_to_write": plan.get("tests_to_write") or [f"{f['path']}: {f.get('purpose', '')}" for f in plan["files"]
                                                             if _is_test(f["path"])] or "None stated by the AI",
            "known_limits": plan.get("known_limits") or "None stated by the AI"}


def _until_it_passes(ask: Ask, check: Callable[[list[dict[str, str]]], dict[str, Any]], files: Files, feedback: str,
                     note: Callable[[str, dict[str, Any]], None]) -> Files:
    best: tuple[tuple[int, int, int], Files, dict[str, Any]] | None = None
    tried: list[str] = []
    for round_ in range(MAX_ROUNDS + 1):
        try:
            result = check([{"path": p, "content": c} for p, c in files.items()])
        except (SandboxUnavailable, OSError, ValueError):
            note("The sandbox could not run the code, so it was not corrected", {})
            return best[1] if best else files
        if result.get("status") != "completed" or not result.get("checks"):
            return best[1] if best else files
        summary = "; ".join(str(c.get("summary", "")) for c in result["checks"].values())
        note(f"Build and test, round {round_ + 1}: {summary}", {"passed": _all_passed(result)})
        if _all_passed(result):
            return files
        if best is None or score(result) >= best[0]:
            best = (score(result), files, result)
        elif tried:
            tried[-1] += " (it made the result worse and was undone)"
        if round_ == MAX_ROUNDS:
            break
        _, base, seen = best
        known = [f"{p}: {x}" for p, c in base.items() for x in problems_in(p, c)]
        user = (f"<requirements>\n{feedback}\n</requirements>\n<files>\n"
                f"{_shown(base, _named_in(_failures(seen), base))}\n</files>\n<check_results>\n"
                f"{_failures(seen)}\n" + "\n".join(known) + "\n</check_results>"
                + ("\nAlready tried:\n" + "\n".join(f"- {t}" for t in tried[-4:]) if tried else ""))
        reply = ask(FIX_TASK, user, ("cause", "path", "content"), _edit_ok(base))
        if reply is None:
            tried.append("a reply that could not be used")
            files = base
            continue
        tried.append(f"{reply['path']}: {reply['cause'][:300]}")
        files = {**base, reply["path"]: reply["content"]}
    return best[1]
