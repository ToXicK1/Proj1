# The image QA's automated runs and dependency fetches run in (Phase 3b). The executor starts one container per job from
# it, with a read-only root, dropped capabilities and hard limits; nothing in a job can choose another image or command.
# Pinned (each released more than two weeks before it was chosen, see docs/rebuild/DEPENDENCIES.md):
#   pytest 9.2.0 (MIT), playwright 1.65.2 with its Chromium (Apache-2.0), pytest-playwright 0.10.0 (Apache-2.0),
#   newman 6.2.3 (Apache-2.0), locust 2.47.0 (MIT; short load runs against the preview only), trivy 0.76.2 (Apache-2.0, the official image's binary; its vulnerability database is not
#   in the image: an administrator-started job downloads it into the organization's cache). The browser is downloaded when the image is built; job containers have no internet
#   (except the administrator-approved dependency fetch, which only runs pip and npm on the project's lock files).
FROM aquasec/trivy:0.76.2 AS trivy

FROM python:3.12-slim

ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/opt/runner
RUN apt-get update && apt-get install -y --no-install-recommends nodejs npm git ca-certificates libatomic1
RUN pip install --no-cache-dir "pytest==9.2.0" "playwright==1.65.2" "pytest-playwright==0.10.0" "locust==2.47.0"
RUN python -m playwright install --with-deps --only-shell chromium && chmod -R a+rX /ms-playwright
RUN npm install --global --no-audit --no-fund "newman@6.2.3" && npm cache clean --force
RUN rm -rf /var/lib/apt/lists/* /root/.npm \
    && groupadd --gid 2000 code && useradd --uid 2000 --gid 2000 --no-create-home --shell /usr/sbin/nologin code

COPY --from=trivy /usr/local/bin/trivy /usr/local/bin/trivy
COPY sandbox/qashared.py sandbox/testjob.py sandbox/depsjob.py sandbox/securityjob.py sandbox/vulndb.py /opt/runner/
WORKDIR /opt/runner
