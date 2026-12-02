"""Downloads the Trivy vulnerability database into the platform's shared cache (Phase 3c).

The only security job with internet access, and only after an administrator started it. It runs as the unprivileged
user, downloads the database Trivy publishes (and nothing else), and returns its metadata (schema version, when it was
built, when it was downloaded) so every scan can say which database it used. The result follows a marker.
"""

import json
import os
import pathlib
import shutil
import subprocess
import sys
import time

import qashared

MARKER = "@@AIDLC-RESULT@@"
CACHE = pathlib.Path("/trivydb")


def main() -> None:
    started = time.monotonic()
    os.makedirs("/work/home", exist_ok=True)
    try:
        stage, scratch = CACHE / ".staging", CACHE / ".tmp"
        for leftover in (stage, scratch):  # an earlier download that stopped half-way
            shutil.rmtree(leftover, ignore_errors=True)
        scratch.mkdir()
        qashared.drop_privileges("/work", "/trivydb")
        # The database is about 2 GB: Trivy's temporary files go on the volume, not in memory.
        env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": "/work/home", "TMPDIR": str(scratch)}
        done = subprocess.run(["trivy", "image", "--download-db-only", "--cache-dir", str(stage), "--no-progress",
                               "--quiet"], env=env, capture_output=True, timeout=540, check=False)
        shutil.rmtree(scratch, ignore_errors=True)
        meta = stage / "db" / "metadata.json"
        if done.returncode == 0 and meta.is_file():  # swap it in: scans never read half a database
            old = CACHE / ".old"
            shutil.rmtree(old, ignore_errors=True)
            if (CACHE / "db").exists():
                (CACHE / "db").rename(old)
            (stage / "db").rename(CACHE / "db")
            shutil.rmtree(old, ignore_errors=True)
            shutil.rmtree(stage, ignore_errors=True)
            meta = CACHE / "db" / "metadata.json"
        if done.returncode != 0 or not meta.is_file():
            result = {"status": "failed", "error": "the download failed",
                      "output": (done.stdout + done.stderr).decode("utf-8", "replace")[-3000:]}
        else:
            data = json.loads(meta.read_text(encoding="utf-8"))
            size = sum(p.stat().st_size for p in (CACHE / "db").rglob("*") if p.is_file())
            result = {"status": "completed", "metadata": {**data, "size_bytes": size}}
    except Exception as exc:  # noqa: BLE001
        result = {"status": "error", "error": f"{type(exc).__name__}: {str(exc)[:300]}"}
    result["duration_ms"] = int((time.monotonic() - started) * 1000)
    sys.stdout.write("\n" + MARKER + json.dumps(result) + "\n")
    sys.stdout.flush()


if __name__ == "__main__":
    main()
