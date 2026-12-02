"""An OWASP ZAP scan of the test preview (Phase 3c), inside the ZAP container, on the run's private internal network.

The target is always the project's own preview ("aut"), given by the executor, never by the project. A baseline scan
is passive: it spiders the app and reports what it sees, sending nothing harmful. A full (active) scan sends attack-
style requests and runs only when QA authorised it for this run. Both have a time cap. The findings come from ZAP's
own JSON report; the result follows a marker.
"""

import json
import pathlib
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

MARKER = "@@AIDLC-RESULT@@"
RISK = {"3": "high", "2": "medium", "1": "low", "0": "info"}
WORK = pathlib.Path("/zap/wrk")


def wait_for(url: str, seconds: int = 90) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            with urllib.request.urlopen(url, timeout=3) as response:  # the run's private preview only
                if response.status < 500:
                    return True
        except urllib.error.HTTPError as exc:
            if exc.code < 500:
                return True
        except (urllib.error.URLError, OSError):
            pass
        time.sleep(1)
    return False


def _path(uri: str) -> str:
    """Where on the app: the path and query, without the private host and port."""
    parts = urllib.parse.urlsplit(uri)
    return (parts.path or "/") + (f"?{parts.query}" if parts.query else "")


def parse(report: dict) -> list[dict]:
    out = []
    for site in report.get("site") or []:
        for alert in site.get("alerts") or []:
            instances = alert.get("instances") or []
            uri = str((instances[0] if instances else {}).get("uri") or site.get("@name") or "")
            out.append({"tool": "zap", "category": "web", "rule_id": f"zap-{alert.get('pluginid')}",
                        "title": str(alert.get("alert") or alert.get("name") or "")[:300],
                        "severity": RISK.get(str(alert.get("riskcode")), "unknown"),
                        "location": _path(uri)[:500], "fixed_version": "",
                        "description": (str(alert.get("desc") or "") + "\n\nSolution: " +
                                        str(alert.get("solution") or "")).replace("<p>", "").replace("</p>", "\n")
                                       .strip()[:4000],
                        "references": [r for r in str(alert.get("reference") or "").replace("<p>", "\n")
                                       .replace("</p>", "").split() if r.startswith("http")][:8],
                        "instances": len(instances)})
    return out[:2000]


def main() -> None:
    started = time.monotonic()
    job = json.loads(pathlib.Path("/job/job.json").read_text(encoding="utf-8"))
    target, health, active = job["target"], job.get("health", "/"), bool(job.get("active"))
    try:
        if not wait_for(target + health):
            result = {"status": "failed", "error": "the app did not answer, so it could not be scanned"}
        else:
            script = "zap-full-scan.py" if active else "zap-baseline.py"
            minutes = "4" if active else "2"
            done = subprocess.run([script, "-t", target, "-J", "report.json", "-I", "-m", minutes, "-T",
                                   "8" if active else "5"], cwd=WORK, capture_output=True, timeout=720, check=False)
            report = WORK / "report.json"
            if not report.is_file():
                result = {"status": "failed", "error": "ZAP produced no report",
                          "output": (done.stdout + done.stderr).decode("utf-8", "replace")[-3000:]}
            else:
                result = {"status": "completed", "mode": "full" if active else "baseline",
                          "findings": parse(json.loads(report.read_text(encoding="utf-8")))}
    except Exception as exc:  # noqa: BLE001
        result = {"status": "error", "error": f"{type(exc).__name__}: {str(exc)[:300]}"}
    result["duration_ms"] = int((time.monotonic() - started) * 1000)
    sys.stdout.write("\n" + MARKER + json.dumps(result) + "\n")
    sys.stdout.flush()


if __name__ == "__main__":
    main()
