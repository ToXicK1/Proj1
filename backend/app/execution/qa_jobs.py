"""The executor's QA jobs (Phase 3b): automated test runs and the administrator-approved dependency fetch.

An automated run starts two containers on a fresh Docker network marked internal, so neither has any route to the
internet or to the platform: the preview (the project's app at the commit, reachable as "aut", the application under
test) and the test runner. Both
have read-only roots, dropped capabilities, no new privileges and hard limits, and the project's dependency cache is
mounted read-only. When the runner ends, its result and files are collected and both containers and the network are
removed, whatever happened.

The dependency fetch is the only job with internet access (the default bridge network). It runs only after an
administrator approved it, and mounts the project's cache writable; it installs only what the lock files pin.
"""

import io
import json
import logging
import pathlib
import tarfile
import uuid
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from app.execution import executor as ex

log = logging.getLogger("aidlc.executor")


def deps_volume(project_id: uuid.UUID) -> str:
    return f"aidlc-deps-{project_id}"


def container(client: Any, template: ex.Template, label: str, *, network: str, deps: str, deps_read_only: bool,
              alias: str | None = None, out_volume: bool = False, shm: str | None = None) -> Any:
    from docker.types import Mount

    networking = {network: client.api.create_endpoint_config(aliases=[alias])} if alias else None
    return client.containers.create(
        template.image, list(template.command), detach=True, network=network, networking_config=networking,
        read_only=True, mem_limit=template.memory, memswap_limit=template.memory,
        nano_cpus=int(template.cpus * 1e9), pids_limit=template.pids, cap_drop=["ALL"], cap_add=list(template.caps),
        security_opt=["no-new-privileges:true"], init=True, environment=dict(template.env), shm_size=shm,
        mounts=[Mount(target="/job", source=None, type="volume"), Mount(target="/repo", source=None, type="volume"),
                Mount(target="/deps", source=deps, type="volume", read_only=deps_read_only),
                *([Mount(target="/out", source=None, type="volume")] if out_volume else [])],
        tmpfs={"/work": f"size={template.work_mb}m,mode=0711,nosuid,nodev",
               "/tmp": "size=256m,mode=1777,nosuid,nodev"},
        labels={"aidlc.execution-job": label})


def collect(archive_bytes: bytes) -> list[dict[str, Any]]:
    """The files in a tar of /out/artifacts, within limits; other types, oversize files and links are skipped."""
    import hashlib

    out, total = [], 0
    with tarfile.open(fileobj=io.BytesIO(archive_bytes)) as archive:
        for member in archive.getmembers():
            if not member.isfile() or member.size > ex.ARTIFACT_FILE_MAX or len(out) >= ex.ARTIFACT_COUNT_MAX:
                continue
            kind = ex.ARTIFACT_TYPES.get(pathlib.PurePosixPath(member.name).suffix.lower())
            if kind is None or total + member.size > ex.ARTIFACT_TOTAL_MAX:
                continue
            data = archive.extractfile(member).read()
            total += len(data)
            path = member.name.split("/", 1)[1] if "/" in member.name else member.name
            out.append({"path": path[:300], "content_type": kind, "data": data,
                        "sha256": hashlib.sha256(data).hexdigest()})
    return out


def _parse(output: str) -> tuple[str, dict[str, Any] | None]:
    result = None
    if ex.MARKER in output:
        try:
            result = json.loads(output.rsplit(ex.MARKER, 1)[1].strip().splitlines()[0])
        except (ValueError, IndexError):
            result = None
        output = output.rsplit(ex.MARKER, 1)[0]
    return output[-ex.OUTPUT_LIMIT:], result


def run_automated(client: Any, job_id: uuid.UUID, project_id: uuid.UUID, payload: dict[str, Any],
                  project_dir: pathlib.Path) -> tuple[int | None, str, dict[str, Any] | None, bool, list[dict]]:
    import hashlib

    label = str(job_id)
    network = client.networks.create(f"aidlc-qa-{job_id.hex[:20]}", driver="bridge", internal=True,
                                     labels={"aidlc.execution-job": label})
    template = ex.TEMPLATES["qa.automated"]
    job_input = ex._job_archive({"kind": "qa.automated", **payload})
    repo = ex._repo_archive(project_dir)
    started: list[Any] = []
    timed_out, code, output, artifacts = False, None, "", []
    try:
        preview = container(client, ex.PREVIEW, label, network=network.name, deps=deps_volume(project_id),
                            deps_read_only=True, alias="aut")
        started.append(preview)
        preview.put_archive("/job", job_input)
        preview.put_archive("/repo", repo)
        preview.start()
        runner = container(client, template, label, network=network.name, deps=deps_volume(project_id),
                           deps_read_only=True, out_volume=True, shm="512m")
        started.append(runner)
        runner.put_archive("/job", job_input)
        runner.put_archive("/repo", repo)
        runner.start()
        try:
            code = int(runner.wait(timeout=template.timeout_seconds).get("StatusCode", -1))
        except Exception:  # noqa: BLE001 - the docker client raises a requests timeout here
            timed_out = True
            runner.kill()
        output = runner.logs(stdout=True, stderr=True).decode("utf-8", "replace")
        try:
            stream, _ = runner.get_archive("/out/artifacts")
            artifacts = collect(b"".join(stream))
        except Exception:  # noqa: BLE001 - nothing was produced
            artifacts = []
        app_log = preview.logs(stdout=True, stderr=True)[-ex.OUTPUT_LIMIT:]
        artifacts.append({"path": "preview.log", "content_type": "text/plain", "data": app_log,
                          "sha256": hashlib.sha256(app_log).hexdigest()})
    finally:
        for c in started:
            try:
                c.remove(force=True, v=True)
            except Exception:  # noqa: BLE001
                log.warning("could not remove a container of job %s", label)
        try:
            network.remove()
        except Exception:  # noqa: BLE001
            log.warning("could not remove the network of job %s", label)
    output, result = _parse(output)
    return code, output, result, timed_out, artifacts


def run_fetch(client: Any, job_id: uuid.UUID, project_id: uuid.UUID, payload: dict[str, Any],
              project_dir: pathlib.Path) -> tuple[int | None, str, dict[str, Any] | None, bool]:
    template = ex.TEMPLATES["deps.fetch"]
    c = container(client, template, str(job_id), network="bridge", deps=deps_volume(project_id), deps_read_only=False)
    timed_out, code, output = False, None, ""
    try:
        c.put_archive("/job", ex._job_archive({"kind": "deps.fetch", **payload}))
        c.put_archive("/repo", ex._repo_archive(project_dir))
        c.start()
        try:
            code = int(c.wait(timeout=template.timeout_seconds).get("StatusCode", -1))
        except Exception:  # noqa: BLE001
            timed_out = True
            c.kill()
        output = c.logs(stdout=True, stderr=True).decode("utf-8", "replace")
    finally:
        try:
            c.remove(force=True, v=True)
        except Exception:  # noqa: BLE001
            log.warning("could not remove container for job %s", job_id)
    output, result = _parse(output)
    return code, output, result, timed_out


def store_artifacts(factory: sessionmaker[Session], job_id: uuid.UUID, artifacts: list[dict[str, Any]]) -> None:
    from app.core.db import uuid7
    from app.execution.models import ExecutionArtifact

    with factory() as db:
        for a in artifacts:
            db.add(ExecutionArtifact(id=uuid7(), job_id=job_id, path=a["path"], content_type=a["content_type"],
                                     size_bytes=len(a["data"]), sha256=a["sha256"], data=a["data"]))
        db.commit()


def process(factory: sessionmaker[Session], client: Any, job_id: uuid.UUID, kind: str, payload: dict[str, Any],
            project_id: uuid.UUID, template: ex.Template, limits: dict[str, Any], project_dir: pathlib.Path) -> None:
    limits = {**limits, "network": "internal: the preview and the test runner only" if kind == "qa.automated"
              else "internet: the administrator-approved dependency fetch"}
    artifacts: list[dict[str, Any]] = []
    try:
        with ex.ProjectLock(factory, project_id, kind == "deps.fetch"):  # one fetch at a time per project cache
            if kind == "qa.automated":
                code, output, result, timed_out, artifacts = run_automated(client, job_id, project_id, payload,
                                                                           project_dir)
            else:
                code, output, result, timed_out = run_fetch(client, job_id, project_id, payload, project_dir)
    except Exception as exc:  # noqa: BLE001 - Docker unavailable, image missing: an error, never a pass
        ex._finish(factory, job_id, status="error", image=template.image, limits=limits,
                   failure=f"{type(exc).__name__}: {str(exc)[:300]}")
        return
    if artifacts:
        store_artifacts(factory, job_id, artifacts)
    if timed_out:
        status, result = "timed_out", None  # whatever it printed before it was stopped is not a result
    elif result is None:
        status = "error"
    else:
        status = "succeeded" if result.get("status") == "completed" else "failed"
    ex._finish(factory, job_id, status=status, image=template.image, limits=limits, exit_code=code, output=output,
               result=result or {}, failure="" if result else ("timed out" if timed_out else "no result was produced"))
