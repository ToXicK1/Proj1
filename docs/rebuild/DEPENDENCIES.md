# Dependency and licence register

The platform is a commercial product (licensing policy: prefer MIT, Apache-2.0 and BSD; review MPL-2.0 and LGPL;
explicit approval for GPL, AGPL, BSL, proprietary SDKs, or unclear licences). Each entry below was verified against
the npm or PyPI registry on the date shown. Exact versions are pinned. An SBOM and automated licence scanning are still
to be added (open item).

## Frontend: Phase 2, the Developer IDE (added 2026-11-25)

| Package | Version | Licence (SPDX) | Repository | Why | Notes |
|---|---|---|---|---|---|
| `monaco-editor` | 0.57.0 (2026-09-24) | MIT | github.com/microsoft/monaco-editor | Code editor and diff editor | 0.58.0 was two days old, so a version more than two weeks old was chosen. **Bundled locally by Vite**, never loaded from a CDN. |
| `@monaco-editor/react` | 4.7.0 (2025-02-13) | MIT | github.com/suren-atoyan/monaco-react | React wrapper for Monaco | Peer support includes React 18. Its loader defaults to jsDelivr; it is configured to use the local `monaco-editor`. |
| `@xterm/xterm` | 6.0.0 (2025-12-22) | MIT | github.com/xtermjs/xterm.js | Browser terminal display | No dependencies. |
| `@xterm/addon-fit` | 0.11.0 (2025-12-22) | MIT | github.com/xtermjs/xterm.js | Fits the terminal to its panel | No dependencies. |
| `@dagrejs/dagre` | 1.1.4 (2024-08-15) | MIT | github.com/dagrejs/dagre | Codebase Explorer: lays the dependency graph out left to right | Brings `@dagrejs/graphlib` 2.2.4 (MIT, 2024-08-15). |
| `marked` (via monaco-editor) | 14.0.0 | MIT | github.com/markedjs/marked | Markdown in hovers | Transitive. |
| `dompurify` (via monaco-editor) | **3.4.17** (npm override; 2026-10-12) | MPL-2.0 OR Apache-2.0 | github.com/cure53/DOMPurify | HTML sanitising in Monaco | **Used under Apache-2.0**, the policy's preferred option. Overridden from 3.4.15 to fix five advisories affecting ≤3.4.16; same 3.4 line. |
| `mermaid` | **11.17.2** (2026-08-25) | MIT | github.com/mermaid-js/mermaid | Architecture Studio: draws a diagram's Mermaid text in the browser | Loaded only when the Mermaid view opens; never sent to a public renderer; strict mode, and the result is shown as an image. **Substitution:** not 12.x, which depends on `elkjs` (EPL-2.0 or GPL-3.0). |
| Packages Mermaid brings (94) | pinned in `package-lock.json` | MIT, ISC, BSD-3-Clause, Apache-2.0; `robust-predicates` 3.0.3 is Unlicense (public domain); `khroma` 2.1.0 names no licence in its package file, its licence file is MIT | d3, cytoscape, katex, roughjs, dagre-d3-es and others | Mermaid's own use | No GPL, AGPL, LGPL, EPL or MPL-only package. None has an install script. `dompurify` stays on the 3.4.17 override. |
| `katex` (via Mermaid) | **0.18.11** (2026-10-01), npm override | MIT | github.com/KaTeX/KaTeX | Formulas in Mermaid labels; the Studio writes none | Overridden from 0.16.47 to fix GHSA-238p-pmpm-9mq7 (fixed in 0.18.2). Mermaid only calls `renderToString`, which is unchanged. |
| `tinyexec`, `package-manager-detector` (via Mermaid's icon helper) | **1.3.1** (2026-09-03), **1.9.0** (2026-10-05), npm overrides | MIT | github.com/tinylibs/tinyexec, github.com/antfu-collective/package-manager-detector | Node-side icon installer; not used in the browser | Overridden because npm chose 1.4.0 (2026-11-24) and 1.10.0 (2026-11-30), both under two weeks old. |
| `@monaco-editor/loader` (via @monaco-editor/react) | ^1.5.0 | MIT | github.com/suren-atoyan/monaco-loader | Loader | Transitive. |

## Backend: Phase 1 (added 2026-11-25)

| Package | Version | Licence (SPDX) | Why | Notes |
|---|---|---|---|---|
| `docker` (Docker SDK for Python) | 7.1.0 | Apache-2.0 | The executor service starts job containers | Used only by the executor, never by the API or worker. Brings `requests`, `urllib3` (MIT) and, on Windows, `pywin32` (PSF). |
| `websockets` | >=14,<18 (17.4 installed) | BSD-3-Clause | Phase 2d terminal: the API's relay client and the executor's internal terminal server | Already installed through `uvicorn[standard]`; now declared directly. No new transitive packages. |
| `pyflakes` | 4.1.0 | MIT | File-by-file code generation (`app/agents/codegen.py`, off unless `AIDLC_CODE_FILE_BY_FILE=true`): finds undefined names in generated Python by reading it, never running it | No dependencies. Runs in the worker on text only; generated code still only runs in the sandbox. |

## Backend: project standards (added 2026-11-30)

| Package | Version | Licence (SPDX) | Why | Notes |
|---|---|---|---|---|
| `pypdf` | 7.1.0 | BSD-3-Clause | Reads the text of PDF standards documents in the worker | Pure Python, no dependencies. Encrypted or image-only PDFs are refused, not guessed at. |
| `python-docx` | 1.2.0 | MIT | Reads the text of Word (.docx) standards documents in the worker | Brings `lxml` 6.2.1 (BSD-3-Clause) and `typing_extensions` (already present). |

## Test-runner image: QA automated runs (Phase 3b, added 2026-11-30)

Installed only in `aidlc-testrunner` (built from `infrastructure/docker/testrunner.Dockerfile`), never in the API, worker or web images. Each version was released more than two weeks before it was chosen.

| Package | Version | Licence (SPDX) | Why | Notes |
|---|---|---|---|---|
| `pytest` | 9.2.0 (2026-10-27) | MIT | Runs the project's unit and API tests; JUnit XML reports | The platform's own backend keeps its own pytest version. |
| `playwright` (Python) | 1.65.2 (2026-11-14) | Apache-2.0 | Browser tests against the preview | Only Chromium's headless shell is installed (`--only-shell`), downloaded when the image is built. Brings `greenlet` (MIT), `pyee` (MIT). |
| `pytest-playwright` | 0.10.0 (2026-10-08) | Apache-2.0 | The `page` fixture, `--base-url`, traces and screenshots on failure | Brings `pytest-base-url` (MPL-2.0, unmodified, used as a library), `python-slugify` (MIT), `text-unidecode` (Artistic-1.0 / GPL-2.0+ dual; chosen under Artistic-1.0, unmodified). |
| `newman` (npm, global) | 6.2.3 (2026-10-09) | Apache-2.0 | Runs Postman collections; JSON reports | Installed from the npm registry when the image is built. |
| Debian `nodejs`, `npm`, `git`, `libatomic1` | bookworm packages | various (MIT, Artistic-2.0, GPL-2.0 for git used as a program) | Newman, the dependency fetch's `npm ci`, checking a commit out | System packages, run as separate programs. |

**Licence notes needing review:** `pytest-base-url` is MPL-2.0 (file-level copyleft; we do not modify it). `text-unidecode` is dual-licensed Artistic-1.0 or GPL-2.0+; we use it under Artistic-1.0 as an unmodified transitive dependency inside a test image that is not distributed to customers. Flagged for your review per the licensing policy.

## Security scanners (Phase 3c, added 2026-12-01)

| Tool | Version | Licence (SPDX) | Where | Why | Notes |
|---|---|---|---|---|---|
| Trivy | 0.76.2 (2026-11-05) | Apache-2.0 | Binary copied from the official `aquasec/trivy:0.76.2` image into `aidlc-testrunner` | Dependency vulnerabilities and leaked secrets in a commit | Runs offline (`--offline-scan --skip-db-update`) against a copy of the organization's database. |
| Trivy vulnerability database | as published, recorded per scan | Apache-2.0 (the database repository) | Docker volume `aidlc-trivydb`, one platform-wide copy (about 1.85 GB) | Vulnerability data for Trivy | Downloaded only by the administrator-started job (the one security job with internet access). It aggregates advisories from many sources under their own terms (NVD, GitHub advisories, distribution trackers); used for internal scanning only. |
| OWASP ZAP | 2.17.0 (`zaproxy/zap-stable:2.17.0`, 2026-11-03) | Apache-2.0 | Its own image (3.75 GB unpacked), started only by the executor | Passive baseline and authorised active scans of the test preview | 2.17.1 was two days old, so 2.17.0 was chosen. Runs as the image's unprivileged user, read-only, 1 GB limit (your decision), on the run's internal network only. Bundles a Java runtime and ZAP add-ons under their own open-source licences. |

## Performance testing (Phase 3d, added 2026-12-02)

| Tool | Version | Licence (SPDX) | Where | Why | Notes |
|---|---|---|---|---|---|
| Locust | 2.47.0 | MIT | pip, in `aidlc-testrunner` | Load tests the project writes (`tests.performance` in `aidlc.json`), run headless against the test preview | The platform caps the load (50 users, 50/s ramp-up, 120 s) whatever the manifest asks, and records what it capped. Results come only from Locust's own statistics file. Pulls in gevent, Flask, pyzmq, psutil and their dependencies, all under permissive licences (MIT, BSD, Apache-2.0); pyzmq's bundled libzmq is MPL-2.0 (file-level copyleft; not modified). |

No new package for the UAT gateway: it is the backend image (Starlette and httpx, already listed) run as its own service.

## Images

| Image | Base | Contents | Notes |
|---|---|---|---|
| `aidlc-runner` (Codebase Explorer) | adds `typescript` **5.5.4** (Apache-2.0), installed at image build time from a `node:20-bookworm-slim` build stage | The TypeScript compiler's parser, for deterministic import analysis of TS/JS in the `git.index` job | Same version as the frontend's. Job containers have no network; nothing is installed at run time. |
| `aidlc-runner` | `python:3.12-slim` (Debian) | Python with pytest 8.3.3 (MIT), Node.js and git from Debian packages (git: GPL-2.0, run as a separate program, not linked) | Image licensing to be reviewed with the SBOM work. |

## Known findings in existing dependencies (not introduced by Phase 2)

`npm audit` on 2026-11-25 reports 10 findings in packages that predate Phase 2: react-router-dom 6.26.2 (high: open
redirects); vite 5 and esbuild (high and moderate: dev server); vitest and tinypool (critical: test runner and its UI
server). Most concern the development server and test runner, not the built app. Fixing them needs major-version
upgrades, which are a separate piece of work.
