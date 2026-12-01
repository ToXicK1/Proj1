"""The dependency fetch (Phase 3b): the one job allowed to reach the internet, and only after an administrator approved.

It checks the commit out and installs exactly what its lock files pin into the project's dependency cache (/deps):
- Python: every requirement pinned name==version (hashes honoured when given); binary wheels only, so no package's
  build code runs; no dependency resolution beyond the file (--no-deps).
- Node: `npm ci` from package-lock.json with install scripts disabled.
It runs as the unprivileged user, records every package with its hash, and writes the lock files' hashes to
/deps/LOCKS.json; test runs use the cache only while the commit's lock files still match.
"""

import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
import time

import qashared

MARKER = "@@AIDLC-RESULT@@"
SRC = pathlib.Path("/work/src")
DEPS = pathlib.Path("/deps")
TAIL = 6000


def run(command: list[str], cwd: pathlib.Path, env: dict[str, str]) -> tuple[int | None, str]:
    try:
        done = subprocess.run(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                              timeout=420, check=False)
        return done.returncode, (done.stdout + done.stderr).decode("utf-8", "replace")[-TAIL:]
    except subprocess.TimeoutExpired:
        return None, "timed out"


def main() -> None:
    started = time.monotonic()
    job = json.loads(pathlib.Path("/job/job.json").read_text(encoding="utf-8"))
    os.makedirs("/work/home", exist_ok=True)
    try:
        for child in DEPS.iterdir():  # a fetch replaces the whole cache
            shutil.rmtree(child) if child.is_dir() else child.unlink()
        qashared.drop_privileges("/repo", "/work", "/deps")  # pip, npm and git only run as the unprivileged user
        files = qashared.checkout(job["commit"], SRC)
        result = fetch(files)
    except qashared.ManifestError as exc:
        result = {"status": "failed", "error": str(exc)}
    except Exception as exc:  # noqa: BLE001
        result = {"status": "error", "error": f"{type(exc).__name__}: {str(exc)[:300]}"}
    result["duration_ms"] = int((time.monotonic() - started) * 1000)
    sys.stdout.write("\n" + MARKER + json.dumps(result) + "\n")
    sys.stdout.flush()


def fetch(files: set[str]) -> dict:
    plan = qashared.read_manifest(SRC, files)
    deps = plan["dependencies"]
    if not deps:
        return {"status": "failed", "error": "aidlc.json declares no dependencies to fetch"}
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": "/work/home", "TMPDIR": "/tmp", "LANG": "C.UTF-8",
           "PIP_DISABLE_PIP_VERSION_CHECK": "1", "PIP_NO_INPUT": "1", "npm_config_update_notifier": "false"}
    packages: list[dict] = []
    outputs = []
    if "python" in deps:
        lines = qashared.pinned_requirements((SRC / deps["python"]).read_text(encoding="utf-8"))
        pinned = SRC / ".aidlc-requirements.txt"
        pinned.write_text("\n".join(lines) + "\n", encoding="utf-8")
        report = pathlib.Path("/work/pip-report.json")
        command = [sys.executable, "-m", "pip", "install", "--no-cache-dir", "--only-binary=:all:", "--no-deps",
                   "--target", str(DEPS / "python"), "--report", str(report), "-r", str(pinned)]
        if any("--hash=" in x for x in lines):
            command.append("--require-hashes")
        code, output = run(command, SRC, env)
        outputs.append(output)
        if code != 0:
            return {"status": "failed", "error": "pip could not install the pinned requirements", "output": output}
        for item in json.loads(report.read_text(encoding="utf-8")).get("install", []):
            meta = item.get("metadata") or {}
            hashes = ((item.get("download_info") or {}).get("archive_info") or {}).get("hashes") or {}
            packages.append({"ecosystem": "python", "name": meta.get("name"), "version": meta.get("version"),
                             "hash": f"sha256:{hashes['sha256']}" if hashes.get("sha256") else ""})
    if "node" in deps:
        lock = SRC / deps["node"]
        package = lock.parent / "package.json"
        if not package.is_file():
            raise qashared.ManifestError(f"{deps['node']} needs its package.json beside it")
        target = DEPS / "node"
        target.mkdir(parents=True, exist_ok=True)
        shutil.copy(package, target / "package.json")
        shutil.copy(lock, target / "package-lock.json")
        code, output = run(["npm", "ci", "--ignore-scripts", "--no-audit", "--no-fund", "--omit=dev"], target, env)
        outputs.append(output)
        if code != 0:
            return {"status": "failed", "error": "npm could not install package-lock.json", "output": output}
        tree = json.loads(lock.read_text(encoding="utf-8")).get("packages") or {}
        for path, meta in tree.items():
            if path and not meta.get("dev"):
                packages.append({"ecosystem": "node", "name": path.rsplit("node_modules/", 1)[-1],
                                 "version": meta.get("version"), "hash": meta.get("integrity") or ""})
    locks = qashared.lock_hashes(SRC, deps)
    (DEPS / "LOCKS.json").write_text(json.dumps(locks), encoding="utf-8")
    digest = hashlib.sha256(json.dumps(packages, sort_keys=True).encode()).hexdigest()
    return {"status": "completed", "locks": locks, "packages": packages[:5000], "packages_sha256": digest,
            "output": "\n".join(outputs)[-TAIL:]}


if __name__ == "__main__":
    main()
