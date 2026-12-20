# A31 — Dependency declaration / deploy-lock reconciliation

**Date:** 19 December 2026 (AWST)
**Lane:** OpenCode A31 (backend/build configuration only)
**Scope:** repository dependency declarations, install commands and drift guard;
no backend code, frontend/UI/styles/templates, deployment, DNS, secrets, spend,
sign-ups, provider calls, buyer contact or package installs (static verification
and the existing project venv only). Synthetic/local only.

## Decision — one canonical install source of truth

**`requirements-platform.lock` is the single canonical exact-pin install set for
every install path.** It was already installed by the Makefile and all three
deploy Dockerfiles; A31 keeps those exact 19 pins unchanged so deployed behaviour
does not change, documents the policy, and makes the drift guard enforce it.

`requirements.txt` and `requirements-dev.txt` remain **direct-declaration
manifests**, not separate deploy/install paths:

- `requirements.txt` documents direct runtime third-party usage and minimum
  floors (`fastapi>=0.100.0`, `pydantic>=2.0`) from the A19 import inventory.
- `requirements-dev.txt` documents the test-only direct dependency and floor
  (`httpx>=0.23.0` for FastAPI/Starlette `TestClient`; no runtime import).
- The existing drift guard validates that every direct requirement appears in
  `requirements-platform.lock` at a pin satisfying its floor/pin and that
  `httpx` stays test-only. A31 extends that guard to the actual install paths.

Why this direction: all deploy Dockerfiles and `Makefile setup` already install
`requirements-platform.lock`; switching them to the floor files would change
resolved versions (for example `fastapi` 0.166.0 → 0.168.3 in the A19 fresh-venv
check) and reduce exact reproducibility. Keeping the pre-existing lock preserves
the deployed pins (`fastapi==0.166.0`, `pydantic==2.14.4`, `starlette==1.10.0`,
`httpx==0.29.0` and 16 transitive/legacy pins), while one documented policy and
a failing test prevent future forks.

## Install path map (all paths use the canonical lock)

| Install path | Command / files | Source of installed versions | Notes |
|---|---|---|---|
| Local environment setup | [Makefile](../../Makefile) `setup` → `$(APP_PYTHON) -m pip install -r requirements-platform.lock` | `requirements-platform.lock` (exact pins) | A31 added a comment only; command unchanged. |
| Render cloud image | [deploy/render/Dockerfile](../../deploy/render/Dockerfile): `COPY requirements-platform.lock /app/requirements-platform.lock`, `RUN pip install --no-cache-dir -r /app/requirements-platform.lock ...` | `requirements-platform.lock` (exact pins) | A31 added a comment only; COPY/install unchanged. |
| Local mining-demo image | [deploy/mining-demo/Dockerfile](../../deploy/mining-demo/Dockerfile): `COPY requirements-platform.lock /app/requirements-platform.lock`, `RUN pip install --no-cache-dir -r /app/requirements-platform.lock` | `requirements-platform.lock` (exact pins) | A31 added a comment only; COPY/install unchanged. |
| Workflow worker candidate image | [deploy/workflows/Dockerfile](../../deploy/workflows/Dockerfile): `COPY requirements-platform.lock /app/requirements-platform.lock`, `RUN pip install --no-cache-dir -r /app/requirements-platform.lock`; [deploy/workflows/Dockerfile.dockerignore](../../deploy/workflows/Dockerfile.dockerignore) allowlist keeps `!requirements-platform.lock` | `requirements-platform.lock` (exact pins) | A31 added a comment only; build context allowlist already permitted the lock and is now explicitly guarded by tests. |
| Direct declaration manifests | [requirements.txt](../../requirements.txt), [requirements-dev.txt](../../requirements-dev.txt) | Validated against the lock; not a deploy install path | Comments updated to state the A31 policy and exact-pin install command; version floors/package entries unchanged. |
| Lock | [requirements-platform.lock](../../requirements-platform.lock) | **Canonical exact-pin install set** (19 `name==version` pins) | Byte content unchanged by A31; no pins added/removed/upgraded; no hashes. |

The A19 fresh-venv command (`pip install -r requirements.txt -r requirements-dev.txt`)
is retained in historical notes only to explain what A19 verified before this
reconciliation. For an exact-pin local/test environment matching deploys, the
documented command is now `pip install -r requirements-platform.lock`.

## Drift guard extension (`tests/test_dependency_declaration.py`)

Existing A22 checks remain (direct requirement files, exact-pin lock, no
duplicate/conflicting pins, every direct floor satisfied by its locked pin,
`httpx` test-only). A31 adds stdlib-only install-path checks using
`shlex`/`re`/`pathlib` (no `packaging`, no network, no installs):

- **Makefile:** every `pip install` command must use `-r requirements-platform.lock`
  and must not reference `requirements.txt`/`requirements-dev.txt` or add an
  unpinned/extra package argument.
- **Deploy Dockerfiles:** each must `COPY requirements-platform.lock` to a
  destination and every subsequent `pip install` must use that exact copied
  requirement path; missing COPY, wrong destination, direct declaration files,
  unpinned package arguments and mixed lock+extra arguments fail with
  `DeclarationError`.
- **Dockerignore allowlist:** if a `Dockerfile.dockerignore` begins with `*`
  whitelist mode, it must contain `!requirements-platform.lock` so the canonical
  lock reaches the build context.
- Synthetic temp-file drift examples exercise both the real files and failure
  paths (direct file, dev file, unpinned, mixed, missing COPY, wrong dest,
  missing allowlist).

## Files changed

- Comments/policy notes only, no command or pin behaviour change:
  `Makefile`, `deploy/render/Dockerfile`, `deploy/mining-demo/Dockerfile`,
  `deploy/workflows/Dockerfile`, `requirements.txt`, `requirements-dev.txt`.
- `requirements-platform.lock`: unchanged (19 exact pins preserved).
- `tests/test_dependency_declaration.py`: A31 install-path guard and tests.
- This document: `docs/agent-team/a31-dependency-reconciliation.md`.
- Coordination only: `docs/agent-team/AGENT-COMMS.md`, `docs/agent-team/TASK-BOARD.md`.

No `deploy/*/compose.yaml`, `render.yaml`, backend/frontend code, or active-lane
files were edited; no new packages were installed.

## Verification

- Static guard: `PYTHONDONTWRITEBYTECODE=1 OPENAI_API_KEY='' OPENAI_MODEL='' <project-venv-python> -m unittest tests.test_dependency_declaration -v`
  → **6/6 pass** (4 existing A22 tests + 2 new A31 install-path tests) in 0.017s.
- Full Python suite on the final rebased tree with the existing project venv and
  empty provider environment: `<project-venv-python> -m unittest discover -s tests`
  → **707 tests run, OK (skipped=10)** in 94.846s, 0 failures/errors (the 10 skips
  are environment-dependent Node/external-fixture tests; `node` absent from
  default PATH). No package installs were performed by A31.
- `git diff --check` clean; 8/8 relative links resolve; no secrets/PII introduced.

## Limits / still open

- This is **repository configuration consistency**, not a deployment, Docker
  build/run verification, security certification or vulnerability scan. No
  Docker build, Render deploy, DNS, secret or network action was performed.
- `requirements-platform.lock` remains an exact-pin lock **without hashes**;
  `pip-audit`/OSV vulnerability scanning and base-image digest pinning remain
  open founder/approval items (no installs/network authorised here).
- Four legacy/unused lock packages (`uvicorn`, `click`, `openpyxl`, `et_xmlfile`)
  are intentionally retained to avoid changing deployed image contents; pruning
  them is a separate approved change.
- Future dependency changes must update `requirements-platform.lock` deliberately
  and keep direct declarations in `requirements.txt`/`requirements-dev.txt`
  satisfied; the extended guard will fail otherwise.

## A46 follow-up (20 December 2026)

[docs/agent-team/a46-dependency-vulnerability-scan.md](a46-dependency-vulnerability-scan.md)
adds the no-credential, stdlib-only OSV PyPI scan
(`python scripts/check_dependency_vulnerabilities.py --lock requirements-platform.lock`,
also wired into `.github/workflows/atlas-demo.yml`) and pins all three deploy
Dockerfiles to the registry-verified `python:3.12-slim` OCI index digest
`sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14`.
`requirements-platform.lock` remains 19 exact pins **without hashes**; container/OS
and npm/frontend scans, CI-green verification after the `b2fd51e` failure,
continuous monitoring and founder/security acceptance remain open as recorded in
the A46 doc. This follow-up does not change the A31 lock pins or deploy commands.
