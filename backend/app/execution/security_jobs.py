"""The executor's security jobs (Phase 3c).

A scan runs in two parts, one after the other to keep memory low (your decision):
1. Trivy, in the test-runner container with no network: the commit's dependencies and secrets, against a read-only
   copy of the organization's vulnerability database. It also returns the app's preview plan from aidlc.json.
2. When a web scan was asked for and the app declares a preview: a fresh Docker network marked internal, the preview
   ("aut") and a ZAP container on it, nothing else. ZAP runs as its image's unprivileged user, read-only, all
   capabilities dropped, a 1 GB limit, a time cap. Containers and network are removed whatever happens.
The vulnerability database is one platform-wide copy (public data, about 2 GB); scans mount it read-only.
The database update is the only security job with internet access (the default bridge), with the organization's cache
writable; it runs only after an administrator started it.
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
from app.execution import qa_jobs

log = logging.getLogger("aidlc.executor")
DB_LOCK = uuid.UUID("7a1d9e7e-0000-4000-8000-000000000db1")  # the shared database's download lock
_IN_IMAGE = pathlib.Path("/app/sandbox_scripts/zapjob.py")  # infrastructure/docker/backend.Dockerfile
ZAP_SCRIPT = _IN_IMAGE if _IN_IMAGE.is_file() else pathlib.Path(__file__).resolve().parents[3] / "sandbox" / "zapjob.py"


def trivy_volume(organization_id: uuid.UUID | None = None) -> str:
    """One platform-wide copy: the database is public data (about 2 GB) and scans only ever read it."""
    return "aidlc-trivydb"


def _zap_archive(job_input: dict[str, Any], script: bytes) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        for name, data in (("job.json", json.dumps(job_input).encode()), ("zapjob.py", script)):
            info = tarfile.TarInfo(name)
            info.size, info.mode = len(data), 0o444
            archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def _container(client: Any, template: ex.Template, label: str, *, network: str, trivydb: str | None,
               trivydb_read_only: bool = True, repo: bool = True, alias: str | None = None, zap: bool = False) -> Any:
    from docker.types import Mount

    mounts = [Mount(target="/job", source=None, type="volume")]
    if repo:
        mounts.append(Mount(target="/repo", source=None, type="volume"))
    if trivydb:
        mounts.append(Mount(target="/trivydb", source=trivydb, type="volume", read_only=trivydb_read_only))
    tmpfs = ({"/zap/wrk": "size=256m,mode=1777,nosuid,nodev", "/home/zap": "size=256m,mode=1777,nosuid,nodev",
              "/tmp": "size=256m,mode=1777,nosuid,nodev"} if zap else
             {"/work": f"size={template.work_mb}m,mode=0711,nosuid,nodev", "/tmp": "size=256m,mode=1777,nosuid,nodev"})
    networking = {network: client.api.create_endpoint_config(aliases=[alias])} if alias else None
    return client.containers.create(
        template.image, list(template.command), detach=True, network=network, networking_config=networking,
        read_only=True, mem_limit=template.memory, memswap_limit=template.memory, nano_cpus=int(template.cpus * 1e9),
        pids_limit=template.pids, cap_drop=["ALL"], cap_add=list(template.caps),
        security_opt=["no-new-privileges:true"], init=True, environment=dict(template.env), mounts=mounts, tmpfs=tmpfs,
        labels={"aidlc.execution-job": label})


def _run(c: Any, timeout: int) -> tuple[int | None, str, bool]:
    timed_out, code = False, None
    c.start()
    try:
        code = int(c.wait(timeout=timeout).get("StatusCode", -1))
    except Exception:  # noqa: BLE001 - the docker client raises a requests timeout here
        timed_out = True
        c.kill()
    return code, c.logs(stdout=True, stderr=True).decode("utf-8", "replace"), timed_out


def _remove(*containers: Any) -> None:
    for c in containers:
        try:
            c.remove(force=True, v=True)
        except Exception:  # noqa: BLE001
            log.warning("could not remove a security job container")


def run_scan(client: Any, job_id: uuid.UUID, organization_id: uuid.UUID, payload: dict[str, Any],
             project_dir: pathlib.Path) -> tuple[int | None, str, dict[str, Any] | None, bool]:
    label = str(job_id)
    kinds = payload["kinds"]
    template = ex.TEMPLATES["security.scan"]
    repo = ex._repo_archive(project_dir)
    trivy = _container(client, template, label, network="none", trivydb=trivy_volume(organization_id))
    try:
        trivy.put_archive("/job", ex._job_archive({"kind": "security.scan", "commit": payload["commit"],
                                                   "kinds": [k for k in kinds if k != "web"]}))
        trivy.put_archive("/repo", repo)
        code, output, timed_out = _run(trivy, template.timeout_seconds)
    finally:
        _remove(trivy)
    output, result = qa_jobs._parse(output)
    if timed_out or result is None:
        return code, output, result, timed_out
    if "web" in kinds:
        result["web"] = _web(client, label, payload, result.get("preview"), repo)
    return code, output, result, False


def _web(client: Any, label: str, payload: dict[str, Any], preview: dict | None, repo: bytes) -> dict[str, Any]:
    if not preview:
        return {"status": "not_run", "error": "aidlc.json declares no app preview to scan"}
    network = client.networks.create(f"aidlc-sec-{label.replace('-', '')[:20]}", driver="bridge", internal=True,
                                     labels={"aidlc.execution-job": label})
    started: list[Any] = []
    try:
        app = qa_jobs.container(client, ex.PREVIEW, label, network=network.name, deps=qa_jobs.deps_volume(
            uuid.UUID(payload["project_id"])) if payload.get("project_id") else f"aidlc-deps-{label}",
            deps_read_only=True, alias="aut")
        started.append(app)
        app.put_archive("/job", ex._job_archive({"kind": "preview", "commit": payload["commit"]}))
        app.put_archive("/repo", repo)
        app.start()
        zap = _container(client, ex.ZAP, label, network=network.name, trivydb=None, repo=False, zap=True)
        started.append(zap)
        zap.put_archive("/job", _zap_archive({"target": f"http://aut:{preview['port']}",
                                              "health": preview.get("health", "/"),
                                              "active": bool(payload.get("active"))}, ZAP_SCRIPT.read_bytes()))
        _, output, timed_out = _run(zap, ex.ZAP.timeout_seconds)
        _, result = qa_jobs._parse(output)
        if timed_out:
            return {"status": "timed_out", "error": "the web scan ran past its time limit"}
        return result or {"status": "error", "error": "the web scan produced no result", "output": output[-2000:]}
    finally:
        _remove(*started)
        try:
            network.remove()
        except Exception:  # noqa: BLE001
            log.warning("could not remove the network of job %s", label)


def run_db_update(client: Any, job_id: uuid.UUID, organization_id: uuid.UUID
                  ) -> tuple[int | None, str, dict[str, Any] | None, bool]:
    template = ex.TEMPLATES["security.db_update"]
    c = _container(client, template, str(job_id), network="bridge", trivydb=trivy_volume(organization_id),
                   trivydb_read_only=False, repo=False)
    try:
        c.put_archive("/job", ex._job_archive({"kind": "security.db_update"}))
        code, output, timed_out = _run(c, template.timeout_seconds)
    finally:
        _remove(c)
    output, result = qa_jobs._parse(output)
    return code, output, result, timed_out


def process(factory: sessionmaker[Session], client: Any, job_id: uuid.UUID, kind: str, payload: dict[str, Any],
            project_id: uuid.UUID, template: ex.Template, limits: dict[str, Any], project_dir: pathlib.Path | None
            ) -> None:
    from app.execution.models import ExecutionJob

    with factory() as db:
        organization_id = db.get(ExecutionJob, job_id).organization_id  # from the job's row, never its input
    limits = {**limits, "network": "internet: the administrator-started database download" if kind == "security.db_update"
              else "none for Trivy; internal (preview and ZAP only) for the web scan"}
    try:
        if kind == "security.scan":
            code, output, result, timed_out = run_scan(client, job_id, organization_id,
                                                       {**payload, "project_id": str(project_id)},
                                                       project_dir or ex.REPOS / str(project_id))
        else:
            with ex.ProjectLock(factory, DB_LOCK, True):  # one download at a time, platform-wide
                code, output, result, timed_out = run_db_update(client, job_id, organization_id)
    except Exception as exc:  # noqa: BLE001 - Docker unavailable, image missing: an error, never a pass
        ex._finish(factory, job_id, status="error", image=template.image, limits=limits,
                   failure=f"{type(exc).__name__}: {str(exc)[:300]}")
        return
    if timed_out:
        status, result = "timed_out", None
    elif result is None:
        status = "error"
    else:
        status = "succeeded" if result.get("status") == "completed" else "failed"
    ex._finish(factory, job_id, status=status, image=template.image, limits=limits, exit_code=code, output=output,
               result=result or {}, failure="" if result else ("timed out" if timed_out else "no result was produced"))
