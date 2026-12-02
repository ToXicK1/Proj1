"""The executor's UAT previews (Phase 3d, your decision): a temporary preview of one commit for the client's
acceptance testing, reachable only through the platform's UAT gateway.

`uat.start` creates a fresh Docker network marked internal, starts the project's app there (read-only, unprivileged,
limits, as every preview) under a name unique to that preview, reads the port the app listens on from the preview's
own start-up line, and attaches the UAT gateway service to that network. The container keeps running after the job;
it carries its expiry in a label. `uat.stop` removes it, and the executor's sweep removes any preview past its expiry,
so nothing outlives its window. The gateway checks every request (signed in, the project's client or team) before
forwarding it; nothing else can reach the preview.
"""

import logging
import re
import time
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from app.execution import executor as ex
from app.execution import qa_jobs

log = logging.getLogger("aidlc.executor")
LABEL = "aidlc.uat-preview"
PORT_LINE = re.compile(r"aidlc-preview: starting \w+ app on port (\d+)")
START_WAIT = 90


def names(preview_id: str) -> tuple[str, str]:
    short = uuid.UUID(preview_id).hex[:16]
    return f"aidlc-uat-{short}", f"uat-{short}"  # network, the preview's name on it


def _gateway(client: Any) -> Any | None:
    """The UAT gateway container of this platform's own compose project (found by the executor's own labels)."""
    import socket

    try:
        me = client.containers.get(socket.gethostname())
        project = me.labels.get("com.docker.compose.project")
    except Exception:  # noqa: BLE001 - not running under compose (tests)
        project = None
    filters = {"label": ["com.docker.compose.service=uat-gateway"]}
    if project:
        filters["label"].append(f"com.docker.compose.project={project}")
    found = client.containers.list(filters=filters)
    return found[0] if found else None


def start(client: Any, job_id: uuid.UUID, payload: dict[str, Any], project_dir: Any, expires_at: float
          ) -> dict[str, Any]:
    network_name, alias = names(payload["preview_id"])
    network = client.networks.create(network_name, driver="bridge", internal=True,
                                     labels={LABEL: payload["preview_id"], "aidlc.expires": str(int(expires_at))})
    container = None
    try:
        container = qa_jobs.container(client, ex.PREVIEW, str(job_id), network=network.name,
                                      deps=qa_jobs.deps_volume(uuid.UUID(payload["project_id"])),
                                      deps_read_only=True, alias=alias)
        container.put_archive("/job", ex._job_archive({"kind": "preview", "commit": payload["commit"]}))
        container.put_archive("/repo", ex._repo_archive(project_dir))
        container.start()
        port = None
        deadline = time.monotonic() + START_WAIT
        while time.monotonic() < deadline and port is None:
            logs = container.logs(stdout=True, stderr=True).decode("utf-8", "replace")
            match = PORT_LINE.search(logs)
            if match:
                port = int(match.group(1))
                break
            container.reload()
            if container.status == "exited":
                return {"status": "failed", "error": "the app stopped while starting", "output": logs[-2000:]}
            time.sleep(1)
        if port is None:
            raise RuntimeError("the app did not say which port it listens on")
        gateway = _gateway(client)
        if gateway is None:
            raise RuntimeError("the UAT gateway service is not running")
        network.connect(gateway)
        # Label the running container with its expiry, for the sweep (labels cannot change after creation, so the
        # network carries it too and the container is found through it).
        return {"status": "completed", "target": f"{alias}:{port}", "network": network.name}
    except Exception:
        stop(client, payload["preview_id"])
        raise


def stop(client: Any, preview_id: str) -> None:
    network_name, _ = names(preview_id)
    try:
        network = client.networks.get(network_name)
    except Exception:  # noqa: BLE001 - already gone
        return
    try:
        network.reload()
        for c in client.containers.list(all=True, filters={"network": network_name}):
            if c.labels.get("com.docker.compose.service") == "uat-gateway":
                network.disconnect(c, force=True)
            else:
                c.remove(force=True, v=True)
    finally:
        try:
            network.remove()
        except Exception:  # noqa: BLE001
            log.warning("could not remove UAT network %s", network_name)


def sweep(factory: sessionmaker[Session], client: Any) -> int:
    """Stops every UAT preview past its expiry. Returns how many were stopped."""
    from app.qa.models import UatPreview

    stopped = 0
    now = time.time()
    for network in client.networks.list(filters={"label": LABEL}):
        expires = float((network.attrs.get("Labels") or {}).get("aidlc.expires") or 0)
        if expires and expires < now:
            preview_id = network.attrs["Labels"][LABEL]
            stop(client, preview_id)
            stopped += 1
            with factory() as db:
                row = db.get(UatPreview, uuid.UUID(preview_id))
                if row is not None and row.status in ("starting", "ready"):
                    row.status, row.stopped_at = "stopped", datetime.now(UTC)
                    db.commit()
    return stopped


def process(factory: sessionmaker[Session], client: Any, job_id: uuid.UUID, kind: str, payload: dict[str, Any],
            project_id: uuid.UUID, template: ex.Template, limits: dict[str, Any], project_dir: Any) -> None:
    from app.qa.models import UatPreview

    limits = {**limits, "network": "internal: the preview and the UAT gateway only"}
    try:
        if kind == "uat.start":
            with factory() as db:
                row = db.get(UatPreview, uuid.UUID(payload["preview_id"]))
                expires = row.expires_at.timestamp() if row else time.time() + 7200
            result = start(client, job_id, {**payload, "project_id": str(project_id)}, project_dir, expires)
        else:
            stop(client, payload["preview_id"])
            result = {"status": "completed"}
    except Exception as exc:  # noqa: BLE001 - Docker unavailable, image missing: an error, never a pass
        ex._finish(factory, job_id, status="error", image=template.image, limits=limits,
                   failure=f"{type(exc).__name__}: {str(exc)[:300]}")
        return
    ex._finish(factory, job_id, status="succeeded" if result.get("status") == "completed" else "failed",
               image=template.image, limits=limits, exit_code=0, output=str(result.get("output") or "")[-4000:],
               result=result, failure=str(result.get("error") or ""))
