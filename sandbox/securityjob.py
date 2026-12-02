"""Security scanning of one commit with Trivy (Phase 3c), inside the test-runner container, with no network.

It checks the commit out as the unprivileged user, copies the platform's vulnerability database (mounted read-only; 1.85 GB,
so it is read where it is, with Trivy's working cache in memory) and runs Trivy offline: vulnerable dependencies from the lock files and leaked secrets in
the files. The result keeps what QA needs to judge each finding (rule, severity, package and versions, file and line,
references) and never a secret's value: Trivy's matched text and code excerpts are dropped. It also returns the app's
preview plan from aidlc.json, so the executor can start a ZAP scan against it. The result follows a marker, as every
job's does.
"""

import json
import os
import pathlib
import subprocess
import sys
import time

import qashared

MARKER = "@@AIDLC-RESULT@@"
SRC = pathlib.Path("/work/src")
SEVERITIES = {"CRITICAL": "critical", "HIGH": "high", "MEDIUM": "medium", "LOW": "low", "UNKNOWN": "unknown"}
MAX_FINDINGS = 2000


def parse(report: dict) -> list[dict]:
    """Trivy's JSON report as findings. Secret values never leave this function."""
    out = []
    for result in report.get("Results") or []:
        target = str(result.get("Target") or "")[:300]
        for v in result.get("Vulnerabilities") or []:
            pkg, installed = str(v.get("PkgName") or ""), str(v.get("InstalledVersion") or "")
            out.append({"tool": "trivy", "category": "vulnerability", "rule_id": str(v.get("VulnerabilityID") or "")[:120],
                        "title": str(v.get("Title") or v.get("VulnerabilityID") or "")[:300],
                        "severity": SEVERITIES.get(str(v.get("Severity") or "").upper(), "unknown"),
                        "location": f"{pkg}@{installed} ({target})"[:500],
                        "fixed_version": str(v.get("FixedVersion") or "")[:120],
                        "description": str(v.get("Description") or "")[:4000],
                        "references": [str(r)[:300] for r in (v.get("References") or [])[:8]]})
        for s in result.get("Secrets") or []:
            line = s.get("StartLine")
            out.append({"tool": "trivy", "category": "secret", "rule_id": str(s.get("RuleID") or "")[:120],
                        "title": str(s.get("Title") or s.get("RuleID") or "")[:300],
                        "severity": SEVERITIES.get(str(s.get("Severity") or "").upper(), "unknown"),
                        "location": f"{target}:{line}"[:500] if line else target, "fixed_version": "",
                        "description": f"A {s.get('Category') or 'secret'} credential pattern was found. Its value is "
                                       "not recorded; open the file at that line, remove the secret and rotate it.",
                        "references": []})
    return out[:MAX_FINDINGS]


def main() -> None:
    started = time.monotonic()
    job = json.loads(pathlib.Path("/job/job.json").read_text(encoding="utf-8"))
    os.makedirs("/work/home", exist_ok=True)
    try:
        qashared.drop_privileges("/repo", "/work")
        files = qashared.checkout(job["commit"], SRC)
        result = scan(job, files)
    except qashared.ManifestError as exc:
        result = {"status": "failed", "error": f"aidlc.json: {exc}"}
    except Exception as exc:  # noqa: BLE001
        result = {"status": "error", "error": f"{type(exc).__name__}: {str(exc)[:300]}"}
    result["duration_ms"] = int((time.monotonic() - started) * 1000)
    sys.stdout.write("\n" + MARKER + json.dumps(result) + "\n")
    sys.stdout.flush()


def scan(job: dict, files: set[str]) -> dict:
    plan = qashared.read_manifest(SRC, files)
    kinds = [k for k in job.get("kinds") or [] if k in ("dependencies", "secrets")]
    out: dict = {"status": "completed", "preview": plan["preview"], "findings": [], "database": {}}
    if not kinds:
        return out
    meta = pathlib.Path("/trivydb/db/metadata.json")
    if not meta.is_file():
        return {"status": "failed", "error": "vulnerability_database_missing", "preview": plan["preview"]}
    out["database"] = json.loads(meta.read_text(encoding="utf-8"))
    scanners = ",".join(s for k, s in (("dependencies", "vuln"), ("secrets", "secret")) if k in kinds)
    report = pathlib.Path("/work/trivy-report.json")
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": "/work/home", "TMPDIR": "/tmp"}
    done = subprocess.run(["trivy", "fs", "--scanners", scanners, "--offline-scan", "--skip-db-update",
                           "--skip-java-db-update", "--cache-dir", "/trivydb", "--cache-backend", "memory",
                           "--format", "json", "--output", str(report),
                           "--quiet", "--timeout", "8m", str(SRC)], env=env, capture_output=True, timeout=600,
                          check=False)
    if done.returncode != 0 or not report.is_file():
        return {"status": "failed", "error": "trivy failed", "output": (done.stdout + done.stderr).decode(
            "utf-8", "replace")[-4000:], "preview": plan["preview"], "database": out["database"]}
    out["findings"] = parse(json.loads(report.read_text(encoding="utf-8")))
    out["scanners"] = scanners
    return out


if __name__ == "__main__":
    main()
