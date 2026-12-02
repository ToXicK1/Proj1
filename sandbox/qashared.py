"""Shared by the QA jobs (Phase 3b): the project's aidlc.json, safe checkout of one commit, and test reports.

Everything here runs inside a job container, before any project code, and is pure Python so the platform's tests run
it directly. Nothing here trusts the project: the manifest is validated field by field, paths may not leave the
checkout, and reports are parsed with size limits.
"""

import io
import json
import os
import pathlib
import re
import subprocess
import tarfile
import xml.etree.ElementTree as ET
from typing import Any

MANIFEST = "aidlc.json"
RUNTIMES = ("python", "node", "static")
SUITES = ("unit", "api", "browser", "postman", "performance")
NEEDS_APP = ("api", "browser", "postman", "performance")
# Load tests stay short and small whatever aidlc.json asks (your decision): the preview is a test container.
LOAD_CAPS = {"users": 50, "spawn_rate": 50, "seconds": 120}
LOAD_DEFAULTS = {"users": 10, "spawn_rate": 5, "seconds": 30}
CODE_UID = 2000
SHA = re.compile(r"^[0-9a-f]{40}$")
MESSAGE_CHARS = 2000


class ManifestError(ValueError):
    pass


def _rel(value: Any, where: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 300:
        raise ManifestError(f"{where} must be a relative path")
    path = pathlib.PurePosixPath(value.strip())
    if path.is_absolute() or ".." in path.parts or "\\" in value:
        raise ManifestError(f"{where} must stay inside the repository")
    return str(path)


def manifest(text: str | None, files: set[str]) -> dict[str, Any]:
    """The validated plan for this commit. Without aidlc.json: a static preview if index.html is at the root, and the
    repository's pytest tests as unit tests."""
    if text is None:
        has_tests = any(re.search(r"(^|/)(test_[^/]*|[^/]*_test)\.py$", f) for f in files)
        return {"preview": {"runtime": "static", "root": ".", "port": 8080, "health": "/"} if "index.html" in files
                else None, "tests": {"unit": ["."] if has_tests else [], "api": [], "browser": [], "postman": []},
                "dependencies": {}, "declared": False}
    try:
        raw = json.loads(text)
    except ValueError as exc:
        raise ManifestError("aidlc.json is not valid JSON") from exc
    if not isinstance(raw, dict) or set(raw) - {"preview", "tests", "dependencies", "performance"}:
        raise ManifestError("aidlc.json may only have preview, tests, dependencies and performance")
    preview = None
    if raw.get("preview") is not None:
        p = raw["preview"]
        if not isinstance(p, dict) or set(p) - {"runtime", "start", "port", "health", "root"}:
            raise ManifestError("preview may only have runtime, start, port, health and root")
        runtime = p.get("runtime")
        if runtime not in RUNTIMES:
            raise ManifestError(f"preview.runtime must be one of {', '.join(RUNTIMES)}")
        port = p.get("port", 8080)
        if not isinstance(port, int) or isinstance(port, bool) or not 1024 <= port <= 65535:
            raise ManifestError("preview.port must be a number from 1024 to 65535")
        health = p.get("health", "/")
        if not isinstance(health, str) or not health.startswith("/") or len(health) > 200 or "\n" in health:
            raise ManifestError("preview.health must be a path such as /healthz")
        preview = {"runtime": runtime, "port": port, "health": health}
        if runtime == "static":
            preview["root"] = _rel(p.get("root", "."), "preview.root")
        else:
            start = p.get("start")
            if not isinstance(start, str) or not start.strip() or len(start) > 500 or "\n" in start:
                raise ManifestError("preview.start must be the one-line command that starts the app")
            preview["start"] = start.strip()
    tests: dict[str, list[str]] = {s: [] for s in SUITES}
    given = raw.get("tests") or {}
    if not isinstance(given, dict) or set(given) - set(SUITES):
        raise ManifestError(f"tests may only have {', '.join(SUITES)}")
    for suite, paths in given.items():
        if not isinstance(paths, list) or len(paths) > 20:
            raise ManifestError(f"tests.{suite} must be a list of up to 20 paths")
        tests[suite] = [_rel(x, f"tests.{suite}") for x in paths]
        if suite == "postman" and any(not x.endswith(".json") for x in tests[suite]):
            raise ManifestError("tests.postman lists Postman collection files (.json)")
        if suite == "performance" and (len(tests[suite]) > 1 or any(not x.endswith(".py") for x in tests[suite])):
            raise ManifestError("tests.performance names one Locust file (.py)")
    deps = raw.get("dependencies") or {}
    if not isinstance(deps, dict) or set(deps) - {"python", "node"}:
        raise ManifestError("dependencies may only have python and node")
    clean_deps = {k: _rel(v, f"dependencies.{k}") for k, v in deps.items()}
    if "node" in clean_deps and not clean_deps["node"].endswith("package-lock.json"):
        raise ManifestError("dependencies.node must be a package-lock.json")
    if preview is None and any(tests[s] for s in NEEDS_APP):
        raise ManifestError("api, browser, postman and performance tests need a preview: say how the app starts")
    return {"preview": preview, "tests": tests, "dependencies": clean_deps, "declared": True,
            "performance": load_plan(raw.get("performance"))}


def load_plan(raw: Any) -> dict[str, Any]:
    """The load and the targets: within the platform's caps; targets are optional (without them, numbers only)."""
    raw = raw or {}
    if not isinstance(raw, dict) or set(raw) - {"users", "spawn_rate", "seconds", "targets"}:
        raise ManifestError("performance may only have users, spawn_rate, seconds and targets")
    out: dict[str, Any] = {}
    for key, cap in LOAD_CAPS.items():
        value = raw.get(key, LOAD_DEFAULTS[key])
        if not isinstance(value, int) or isinstance(value, bool) or value < 1:
            raise ManifestError(f"performance.{key} must be a whole number of at least 1")
        out[key] = min(value, cap)
    out["capped"] = [k for k in LOAD_CAPS if isinstance(raw.get(k), int) and raw[k] > LOAD_CAPS[k]]
    targets = raw.get("targets") or {}
    if not isinstance(targets, dict) or set(targets) - {"p95_ms", "error_rate"}:
        raise ManifestError("performance.targets may only have p95_ms and error_rate (percent)")
    for key, value in targets.items():
        if not isinstance(value, (int, float)) or isinstance(value, bool) or value < 0:
            raise ManifestError(f"performance.targets.{key} must be a number")
    out["targets"] = targets
    return out


def locust_stats(csv_text: str) -> dict[str, Any]:
    """Locust's own statistics file (--csv): per endpoint and the aggregate."""
    import csv

    rows = list(csv.DictReader(io.StringIO(csv_text)))

    def num(row: dict, key: str) -> float:
        try:
            return float(row.get(key) or 0)
        except ValueError:
            return 0.0

    def shape(row: dict) -> dict[str, Any]:
        requests, failures = num(row, "Request Count"), num(row, "Failure Count")
        return {"name": row.get("Name") or "", "method": row.get("Type") or "", "requests": int(requests),
                "failures": int(failures), "error_rate": round(100 * failures / requests, 2) if requests else 0.0,
                "median_ms": num(row, "Median Response Time"), "p95_ms": num(row, "95%"), "p99_ms": num(row, "99%"),
                "avg_ms": round(num(row, "Average Response Time"), 1), "rps": round(num(row, "Requests/s"), 2)}

    total = next((r for r in rows if (r.get("Name") or "") == "Aggregated"), None)
    return {"endpoints": [shape(r) for r in rows if (r.get("Name") or "") != "Aggregated"][:200],
            "total": shape(total) if total else None}


def judge(stats: dict[str, Any], targets: dict[str, Any]) -> list[dict[str, Any]]:
    """Each target as a test the run reports: passed only when the measured aggregate meets it."""
    total = stats.get("total")
    out = []
    for key, limit in targets.items():
        measured = total.get(key) if total else None
        ok = measured is not None and total["requests"] > 0 and measured <= limit
        unit = "ms" if key.endswith("_ms") else "%"
        out.append({"suite": "performance", "id": f"performance::{key}", "name": key, "file": "performance",
                    "status": "passed" if ok else "failed", "seconds": 0.0,
                    "message": f"measured {measured}{unit}, target at most {limit}{unit}" if measured is not None
                    else "no requests were measured"})
    return out


PIN = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)(\[[A-Za-z0-9,._-]+\])?==([A-Za-z0-9.+!_-]+)"
                 r"(\s*;[^#]*)?(\s+--hash=sha256:[0-9a-f]{64})*\s*$")


def pinned_requirements(text: str) -> list[str]:
    """Every requirement must be pinned exactly (name==version), optionally with hashes. Options that could point pip
    elsewhere (-e, -r, --index-url, URLs) are refused."""
    lines, current = [], ""
    for raw in text.splitlines():
        line = raw.split(" #", 1)[0].strip() if not raw.lstrip().startswith("#") else ""
        if line.endswith("\\"):
            current += line[:-1] + " "
            continue
        current += line
        if current.strip():
            entry = " ".join(current.split())
            if not PIN.match(entry):
                raise ManifestError(f"every requirement must be pinned exactly (name==version): '{entry[:80]}'")
            lines.append(entry)
        current = ""
    if not lines:
        raise ManifestError("the requirements file lists nothing")
    return lines


def checkout(sha: str, target: pathlib.Path, repo: pathlib.Path = pathlib.Path("/repo/project.git")) -> set[str]:
    """Writes the commit's files into target. The archive comes from git, but it is still extracted with the 'data'
    filter: no absolute paths, no '..', no links out, no devices."""
    if not SHA.match(sha):
        raise ValueError("not a commit")
    data = subprocess.run(["git", f"--git-dir={repo}", "-c", "core.hooksPath=/dev/null", "archive", "--format=tar",
                           sha], capture_output=True, check=True, timeout=120).stdout
    target.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        names = {m.name for m in archive.getmembers() if m.isfile()}
        archive.extractall(target, filter="data")
    return names


def read_manifest(src: pathlib.Path, files: set[str]) -> dict[str, Any]:
    path = src / MANIFEST
    text = path.read_text(encoding="utf-8")[:100_000] if MANIFEST in files and path.is_file() else None
    return manifest(text, files)


def junit(xml_text: str, suite: str) -> list[dict[str, Any]]:
    """Each test case in a JUnit report: its id (file::name as pytest prints it), status and failure message."""
    if len(xml_text) > 20_000_000:
        raise ValueError("the report is too large")
    root = ET.fromstring(xml_text)
    out = []
    for case in root.iter("testcase"):
        classname, name = case.get("classname", ""), case.get("name", "")
        file = (case.get("file") or (classname.replace(".", "/") + ".py" if classname else "")).replace("\\", "/")
        status, message = "passed", ""
        for child, label in (("failure", "failed"), ("error", "error"), ("skipped", "skipped")):
            node = case.find(child)
            if node is not None:
                status = label
                message = ((node.get("message") or "") + "\n" + (node.text or "")).strip()[:MESSAGE_CHARS]
                break
        try:
            seconds = float(case.get("time") or 0)
        except ValueError:
            seconds = 0.0
        out.append({"suite": suite, "id": f"{file}::{name}" if file else name, "name": name, "file": file,
                    "status": status, "seconds": round(seconds, 3), "message": message})
    return out


def newman(report: dict[str, Any], collection: str) -> list[dict[str, Any]]:
    """Each request in a Newman JSON report, with its assertions: failed if any assertion failed or it errored."""
    out = []
    for execution in (report.get("run") or {}).get("executions") or []:
        item = (execution.get("item") or {}).get("name") or "request"
        failures = [a for a in execution.get("assertions") or [] if a.get("error")]
        errored = execution.get("requestError")
        status = "error" if errored else "failed" if failures else "passed"
        message = "; ".join(f"{a.get('assertion')}: {(a.get('error') or {}).get('message', '')}" for a in failures)
        if errored:
            message = str((errored or {}).get("message") or errored)
        timing = ((execution.get("response") or {}).get("responseTime") or 0) / 1000
        out.append({"suite": "postman", "id": f"{collection}::{item}", "name": item, "file": collection,
                    "status": status, "seconds": round(float(timing), 3), "message": message[:MESSAGE_CHARS]})
    return out


def drop_privileges(*paths: str) -> None:
    """Starts as root with only CHOWN, SETUID and SETGID: hands the given folders to the unprivileged user, then
    becomes it for good. No project code ever runs as root."""
    if os.getuid() != 0:
        return
    for top in paths:
        if not os.path.exists(top):
            continue
        for root, folders, files in os.walk(top):
            for name in [*folders, *files]:
                os.lchown(os.path.join(root, name), CODE_UID, CODE_UID)
        os.lchown(top, CODE_UID, CODE_UID)
    os.setgroups([])
    os.setgid(CODE_UID)
    os.setuid(CODE_UID)
    if os.getuid() != CODE_UID or os.geteuid() != CODE_UID:
        raise SystemExit("could not drop privileges")


def deps_env(deps: pathlib.Path = pathlib.Path("/deps")) -> dict[str, str]:
    """Where the fetched dependencies are, if any: they are only ever read."""
    env = {}
    if (deps / "python").is_dir():
        env["PYTHONPATH"] = str(deps / "python")
    if (deps / "node" / "node_modules").is_dir():
        env["NODE_PATH"] = str(deps / "node" / "node_modules")
    return env


def lock_hashes(src: pathlib.Path, deps: dict[str, str]) -> dict[str, str]:
    import hashlib

    out = {}
    for eco, rel in deps.items():
        path = src / rel
        if not path.is_file():
            raise ManifestError(f"dependencies.{eco}: {rel} is not in this commit")
        out[eco] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out
