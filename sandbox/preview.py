"""The test preview (Phase 3b): the project's app, from one commit, running for one automated test run.

The executor starts this container on a private Docker network marked internal (no route to the internet or to the
platform), reachable only by that run's test-runner container under the name "aut" (the application under test; not
"app", which browsers treat as the HSTS-preloaded .app domain and force onto HTTPS). It checks the commit out, gives
the files to the unprivileged user, becomes that user, and starts the app as aidlc.json says (or serves index.html).
The fetched dependencies, if any, are mounted read-only. The container is removed when the run ends.
"""

import json
import os
import pathlib
import sys

import qashared

SRC = pathlib.Path("/work/app")


def main() -> None:
    job = json.loads(pathlib.Path("/job/job.json").read_text(encoding="utf-8"))
    os.makedirs("/work/home", exist_ok=True)
    qashared.drop_privileges("/repo", "/work")  # git and the app only ever run as the unprivileged user
    files = qashared.checkout(job["commit"], SRC)
    plan = qashared.read_manifest(SRC, files)
    preview = plan["preview"]
    if preview is None:
        print("aidlc-preview: this commit has no app to start", flush=True)
        sys.exit(3)
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": "/work/home", "TMPDIR": "/tmp", "LANG": "C.UTF-8",
           "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUNBUFFERED": "1", "HOST": "0.0.0.0",
           "PORT": str(preview["port"]), "NODE_ENV": "production", **qashared.deps_env()}
    if preview["runtime"] == "static":
        root = (SRC / preview["root"]).resolve()
        if SRC.resolve() not in (root, *root.parents):
            sys.exit("aidlc-preview: preview.root leaves the repository")
        command = [sys.executable, "-m", "http.server", str(preview["port"]), "--bind", "0.0.0.0", "--directory",
                   str(root)]
    else:
        if "PYTHONPATH" in env:
            env["PYTHONPATH"] = f"{SRC}:{env['PYTHONPATH']}"
        command = ["/bin/sh", "-c", preview["start"]]
    print(f"aidlc-preview: starting {preview['runtime']} app on port {preview['port']}", flush=True)
    os.chdir(SRC)
    os.execve(command[0], command, env)  # the app replaces this process; the container ends when it does


if __name__ == "__main__":
    main()
