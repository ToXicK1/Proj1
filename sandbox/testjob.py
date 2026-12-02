"""An automated test run (Phase 3b), inside the test-runner container.

It checks the commit out, becomes the unprivileged user, checks the fetched dependencies match the commit's lock files,
waits for the preview to answer, then runs the suites aidlc.json declares: pytest for unit and API tests, Playwright
(through pytest) for browser tests with traces and screenshots kept for failures, and Newman for Postman collections.
Results come from the tools' own reports (JUnit XML, Newman JSON), never from reading their screen output. A suite that
could not run says why; it is never counted as passed. The result is printed after a marker, as every job does.
"""

import json
import os
import pathlib
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request

import qashared

MARKER = "@@AIDLC-RESULT@@"
SRC = pathlib.Path("/work/src")
OUT = pathlib.Path("/out")
SUITE_SECONDS = 300
WAIT_SECONDS = 90
TAIL = 6000


def wait_for(url: str) -> tuple[bool, int]:
    started = time.monotonic()
    while time.monotonic() - started < WAIT_SECONDS:
        try:
            with urllib.request.urlopen(url, timeout=3) as response:
                if response.status < 500:
                    return True, int((time.monotonic() - started) * 1000)
        except urllib.error.HTTPError as exc:
            if exc.code < 500:
                return True, int((time.monotonic() - started) * 1000)
        except (urllib.error.URLError, OSError, TimeoutError):
            pass
        time.sleep(1)
    return False, int((time.monotonic() - started) * 1000)


def run(command: list[str], env: dict[str, str]) -> tuple[int | None, str]:
    process = subprocess.Popen(command, cwd=SRC, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, start_new_session=True)
    try:
        out, _ = process.communicate(timeout=SUITE_SECONDS)
        code: int | None = process.returncode
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        out, _ = process.communicate()
        code = None
    return code, out.decode("utf-8", "replace")[-TAIL:]


def main() -> None:
    started = time.monotonic()
    job = json.loads(pathlib.Path("/job/job.json").read_text(encoding="utf-8"))
    for folder in ("/work/home", "/out/artifacts/reports"):
        os.makedirs(folder, exist_ok=True)
    try:
        qashared.drop_privileges("/repo", "/work", "/out")  # git and the tests only run as the unprivileged user
        files = qashared.checkout(job["commit"], SRC)
        result = execute(job, files)
    except qashared.ManifestError as exc:
        result = {"status": "failed", "error": f"aidlc.json: {exc}"}
    except Exception as exc:  # noqa: BLE001 - a broken run reports, it never crashes silently
        result = {"status": "error", "error": f"{type(exc).__name__}: {str(exc)[:300]}"}
    result["duration_ms"] = int((time.monotonic() - started) * 1000)
    sys.stdout.write("\n" + MARKER + json.dumps(result) + "\n")
    sys.stdout.flush()


def execute(job: dict, files: set[str]) -> dict:
    plan = qashared.read_manifest(SRC, files)
    wanted = [s for s in job.get("suites") or qashared.SUITES if s in qashared.SUITES]
    locks = qashared.lock_hashes(SRC, plan["dependencies"])
    if locks:
        fetched_file = pathlib.Path("/deps/LOCKS.json")
        fetched = json.loads(fetched_file.read_text()) if fetched_file.is_file() else {}
        if fetched != locks:
            return {"status": "failed", "error": "dependencies_not_fetched", "locks": locks,
                    "fetched_locks": fetched, "plan": plan}
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": "/work/home", "TMPDIR": "/tmp", "LANG": "C.UTF-8",
           "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUNBUFFERED": "1", "NODE_NO_WARNINGS": "1",
           "PLAYWRIGHT_BROWSERS_PATH": "/ms-playwright", **qashared.deps_env()}
    env["PYTHONPATH"] = f"{SRC}:{env['PYTHONPATH']}" if "PYTHONPATH" in env else str(SRC)
    preview = plan["preview"]
    base = f"http://aut:{preview['port']}" if preview else ""
    reachable, waited = (False, 0)
    if preview and any(plan["tests"][s] for s in wanted if s in qashared.NEEDS_APP):
        reachable, waited = wait_for(base + preview["health"])
    suites: dict[str, dict] = {}
    tests: list[dict] = []
    performance: dict = {}
    reports = OUT / "artifacts" / "reports"
    for suite in qashared.SUITES:
        paths = plan["tests"][suite]
        if suite not in wanted:
            suites[suite] = {"state": "not_requested"}
            continue
        if not paths:
            suites[suite] = {"state": "none_declared"}
            continue
        if suite in qashared.NEEDS_APP and not reachable:
            suites[suite] = {"state": "not_run", "reason": f"the app did not answer at {preview['health']} "
                                                           f"within {WAIT_SECONDS} seconds"}
            continue
        if suite == "performance":
            load = plan["performance"]
            prefix = reports / "perf"
            code, output = run(["locust", "-f", paths[0], "--headless", "-u", str(load["users"]), "-r",
                                str(load["spawn_rate"]), "-t", f"{load['seconds']}s", "--host", base, "--csv",
                                str(prefix), "--only-summary", "--exit-code-on-error", "0"], env)
            stats_file = reports / "perf_stats.csv"
            stats = qashared.locust_stats(stats_file.read_text(encoding="utf-8")) if stats_file.is_file() else {}
            tests.extend(qashared.judge(stats, load["targets"]) if stats else [])
            performance = {**load, **stats}
            suites[suite] = {"state": "ran", "exit_code": code, "timed_out": code is None, "output": output}
            if not stats:
                suites[suite]["reason"] = "Locust reported no statistics"
            continue
        if suite == "postman":
            outputs, codes = [], []
            for n, collection in enumerate(paths, 1):
                export = reports / f"postman-{n}.json"
                code, output = run(["newman", "run", collection, "--env-var", f"baseUrl={base}", "--reporters",
                                    "cli,json", "--reporter-json-export", str(export), "--timeout-request", "30000",
                                    "--color", "off"], env)
                codes.append(code)
                outputs.append(output)
                if export.is_file():
                    tests.extend(qashared.newman(json.loads(export.read_text(encoding="utf-8")), collection))
            suites[suite] = {"state": "ran", "exit_code": None if None in codes else max(codes),
                             "timed_out": None in codes, "output": "\n".join(outputs)[-TAIL:]}
            continue
        xml = reports / f"{suite}.xml"
        command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--tb=short",
                   f"--junitxml={xml}", "-o", "junit_family=xunit1", *paths]
        suite_env = dict(env)
        if suite in ("api", "browser"):
            suite_env["BASE_URL"] = base
        if suite == "browser":
            command += ["--base-url", base, "--browser", "chromium", "--output", str(OUT / "artifacts" / "browser"),
                        "--tracing", "retain-on-failure", "--screenshot", "only-on-failure"]
        code, output = run(command, suite_env)
        found = qashared.junit(xml.read_text(encoding="utf-8"), suite) if xml.is_file() else []
        tests.extend(found)
        suites[suite] = {"state": "ran", "exit_code": code, "timed_out": code is None, "output": output}
        if not found and code not in (0, 5):
            suites[suite]["reason"] = "the tests could not be collected or the run stopped before reporting"
    return {"status": "completed", "plan": plan, "suites": suites, "tests": tests, "locks": locks,
            "performance": performance,
            "preview": {"declared": preview is not None, "reachable": reachable, "waited_ms": waited}}


if __name__ == "__main__":
    main()
