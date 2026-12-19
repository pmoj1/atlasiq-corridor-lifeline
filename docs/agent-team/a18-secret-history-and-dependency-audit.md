# A18 — Full git-history secret scan and dependency audit

**Date:** 2026-12-19 AWST  
**Owner:** OpenCode (A18, backend/docs only)  
**Status:** Complete — read-only audit; no secrets, code, deploy configuration, dependencies or frontend/UI files were changed by this lane.

This report contains **counts and file/commit locations only**. No matched secret-like value, fixture value, credential-bearing URL or raw matched line is reproduced here or was committed. Candidate classifications below are based on redacted inspection and pattern/prefix checks, not provider validation.

## Scope and method

- **Repository:** `github.com/pmoj1/atlasiq-corridor-lifeline`, scanning history reachable from `origin/main` only. Other local/remote branches, unadvertised namespaces, dangling/reflog objects, submodules and LFS payloads are outside this scope.
- **History completeness:** the shared clone was initially marked shallow at `aae224d` even though that commit has a parent (`db0ba50`). Ran `git fetch --unshallow origin` to obtain complete ancestry back to the root `db0ba50` (“Initial commit”); `git rev-parse --is-shallow-repository` then returned `false`. No secret values were fetched from new services; this was the existing `origin` remote only.
- **Full snapshot:** all unique Git blobs present in every reachable commit tree were enumerated with `git ls-tree -r` (not just current files or one path per blob), then every blob was scanned byte-for-byte through `git cat-file --batch`.
- **Snapshot head:** `009a99ec737110d2b394816453ebe9cbaa47c061` — **119 reachable commits**, **2,447 unique blobs**, **198,015,918 bytes** scanned, **418 blobs contained NUL bytes** and were still scanned as raw bytes, **0 skipped**, maximum blob size **8,081,810 bytes** (20 MiB safety cap not hit).
- **Delta through current scan head:** all commits after `009a99e` through `26ca1c62f2b12b356460d0f3d38cd22042579c11` were enumerated and scanned as a cumulative range (`009a99e..26ca1c6`): **14 commits, 27 new unique blobs, 1,445,038 bytes**, **0 matches**. This includes the A15/A19/A20/A21/A22 declaration, test, review, DONE and team-doc commits. Combined coverage at final scan head `26ca1c62f2b12b356460d0f3d38cd22042579c11` is **133 commits, 2,474 unique blobs, 199,460,956 bytes**.
- **Patterns checked:** AWS access key IDs (`AKIA`/`ASIA` + 16 uppercase alphanumeric), literal `aws_secret_access_key` assignments, GitHub tokens (`ghp_`/`gho_`/`ghu_`/`ghs_`/`ghr_` and fine-grained `github_pat_` prefixes), private-key PEM headers (RSA/EC/DSA/OpenSSH/encrypted/PGP forms), `sk-` API-style tokens (16+ token characters), passwords embedded in URL userinfo, and URL query secret parameters (`password`/`passwd`/`pwd`/`secret`/`token`/`api_key`/`access_token`, 3+ value characters).
- **`.env` files:** every path in every reachable commit tree was checked for `.env`, `.env.<suffix>` and `<name>.env` names; contents of any matching blobs were included in the full byte scan.
- **No worktree-only files** are included in the history result. No package installs, signups, deployment/DNS/secret changes, spending, provider calls or buyer contact occurred.

## Exact secret-pattern results

| Rule | Matches | Blobs / files | Classification |
|---|---:|---:|---|
| AWS access key ID | **0** | 0 | Clean |
| AWS secret access key literal assignment | **0** | 0 | Clean |
| GitHub token prefixes | **0** | 0 | Clean |
| Private-key PEM header | **0** | 0 | Clean (a plain substring search for “PRIVATE KEY” would match scanner regex source text, not key material; the PEM-header rule itself found none) |
| `sk-` API-style token | **2** | 1 blob / 1 file | Known synthetic test fixtures, excluded with justification below |
| Password in URL userinfo | **7** | 7 blobs / 6 paths | Synthetic negative-test / invalid-origin fixtures only; no live credential |
| URL query secret parameter | **3** | 2 blobs / 2 files | Synthetic logging-test fixtures / rejected-URL test list; no live credential |
| Actual `.env` files ever committed | **0** | 0 | Clean; only the safe `.env.example` template path exists |
| `.env.example` template paths ever committed | **1** | `deploy/mining-demo/.env.example` | Template only: all token/key values empty or example/boolean placeholders; 2 historical blobs, both scanned, 0 matches |

### Finding locations (values redacted; no content reproduced)

| Rule | File and line(s) | Blob | First reachable commit containing blob | Present at `26ca1c6`? | Notes |
|---|---|---|---|---|---:|---|
| `sk-` API token (2) | `tests/test_mining_credentials.py:10,33` | `1265d8bad1df90af683ec53a876c7c6072eb8a92` | `a24c6a918cdbeead8ca6cefb95a2f61e18139303` | Yes | Both matches have synthetic `sk-test`/`sk-repl` fixture prefixes; non-fixture matches = 0 |
| Password in URL (1) | `tests/test_news_intelligence.py:54` | `15d8199ee2caf172a8e7045732132c4082308e00` | `fc7a76afc7df54a07ed1bf04235f59022839e16c` | Yes | Rejected-URL test fixture (placeholder host in test input) |
| Password in URL (1) | `tests/test_global_intelligence.py:75` | `2db62953badbb9cc615d1b59f0edaacf30384bb3` | `fc7a76afc7df54a07ed1bf04235f59022839e16c` | Yes | Rejected-URL test fixture (reserved test domain) |
| Password in URL (1) | `integrations/claude-office/tests/adapter.test.mjs:38` | `48ef955b54400afafb7c67f11a88370d3260079d` | `8d5b9b39a720d3561c52f28aa72c9d4490ab054c` | Yes | Test asserts embedded credentials are rejected |
| Password in URL (1, historical) | `integrations/claude-office/tests/adapter.test.mjs:7` | `b3822276145af365c0a1d54cd465412755332d8c` | `fc7a76afc7df54a07ed1bf04235f59022839e16c` | No (superseded in history by `8d5b9b3`) | Earlier version of same rejected-credential URL test |
| Password in URL (1) | `tests/test_cloud_server.py:31` | `7223742c636e2f5a6bfa2cd46e2bfeb76c542c8e` | `8a6aa0ff4acc002c1846486a8d70786d09f1a02a` | Yes | Invalid-origin test fixture for cloud config |
| Password in URL (1) + query secret (1) | `desktop/macos/AtlasIQ.swift:45` | `b9ba97c5830bb374a33da63c35f25bd9ffcc1294` | `8a6aa0ff4acc002c1846486a8d70786d09f1a02a` | Yes | Native client list of rejected URLs (example credentials/query fixture) |
| Password in URL (1) | `tests/test_hazard_eonet.py:45` | `f69e427189f7267181e35e0ed98f0fd486267cb6` | `fc7a76afc7df54a07ed1bf04235f59022839e16c` | Yes | Rejected source-URL test fixture |
| URL query secret (2) | `tests/test_security_headers_logging.py:172,178` | `51cf9c1366ec7b0ac6104022db1f53ae6d88d119` | `4084172f98178cb0997d4e53d34b70eec47c25d9` | Yes | Privacy logging test queries; test ensures they never appear in error logs |
| `.env.example` template | `deploy/mining-demo/.env.example` | `678b3e4eca7427136f74fe7e2cd7e17e35caed76`, `740a7653dc48e420da0491b33cac5e0d1d51c9ae` | `a24c6a918cdbeead8ca6cefb95a2f61e18139303` | Yes | Only path matching `.env` names; tokens/keys empty or example placeholders; `.gitignore` ignores `.env` and `.env.*` except `!.env.example` |

### Known-fixture confirmation

- The two `sk-` matches are the only `sk-` matches in the full reachable history. Both are in `tests/test_mining_credentials.py` lines 10 and 33, blob `1265d8bad1df90af683ec53a876c7c6072eb8a92`; both begin with the previously verified synthetic `sk-test` / `sk-repl` fixture prefixes and non-fixture matches = 0. Redacted context shows line 10 defining a `KEY` test constant and line 33 passing a key into `save_credentials`; prior 18 Dec verification recorded these as test fixtures. They are excluded from live-secret findings with no rotation needed.
- The password-URL and URL-query candidates are all test/native rejection fixtures or a test assertion that secrets never enter structured error logs. They contain no live credential; no rotation is required. Classification used redacted in-memory inspection only (host/path/fixture checks), and no values are repeated here.
- No `.gitignore` change is required: `.env` and `.env.*` are ignored while `.env.example` is explicitly allowed.

## Dependency audit

### Snapshot and manifest reality

- A19 landed `requirements.txt` and `requirements-dev.txt` **during this lane** (commit `b21ad86`, comment update `dc322ff`), and A22 added `tests/test_dependency_declaration.py` (`6d562c2`). At A18 claim start (`0f1de2e`/`bf30a6e`) the only root dependency declaration was the pre-existing `requirements-platform.lock`; this audit is reconciled to the current scan head `26ca1c6` so the report matches `origin/main` rather than a stale claim-time snapshot (the later A15 commit changed `mining_server.py`, added a test and docs only; A21 added review docs only; A20 added one stdlib-only integration test; A22/A20 DONE docs added no dependency change; none changed dependency declarations or third-party import roots).
- **Current root declarations:** `requirements.txt` (runtime floors: `fastapi>=0.100.0`, `pydantic>=2.0`; SHA-256 `eb9772fdcdebe46097c567f06e722c35a4019db537e936937f922e6a43b9b3a1`), `requirements-dev.txt` (test-only floor: `httpx>=0.23.0`; SHA-256 `858511cc07e4961b17a5a24e27247b394a9d8cc5534e32aacddf0abaf15b6ca5`), and `requirements-platform.lock` (19 exact `name==version` pins, no hashes; SHA-256 `bb10dd4ffe84e8e811b1ea4eb4b93795634ea2440f5b7b60b094f45162677756`).
- **Still absent:** `pyproject.toml`, `setup.py`, `setup.cfg`, `Pipfile*`, `poetry.lock`, root `package.json`, and no root `.github/workflows` CI configuration in the checkout. There is therefore no project metadata, no single source of truth for runtime vs test dependencies, no dependency-group/extras model, no lock hash verification, and no automated advisory scan configuration.
- **Optional map-stack build tool:** `scripts/map-stack-package.json` + `scripts/map-stack-package-lock.json` exist for an optional browser asset rebuild script (`npm ci` in a temporary directory, `--ignore-scripts`); lockfile v3 has 248 package entries and 247 integrity fields. No root `package.json`, no committed `node_modules`; this is not a server-runtime dependency.

### Third-party import inventory

AST scan across all **154 tracked Python files** (62 under `corridor_lifeline/`, 84 under `tests/`, plus scripts/config helpers; all parsed with no parse errors):

| Third-party root | Import statements | Files | Runtime use |
|---|---:|---:|---|
| `fastapi` | 13 | 10 | `corridor_lifeline/api_v1.py` (runtime); 9 test modules use `fastapi.testclient` |
| `pydantic` | 5 | 4 | `corridor_lifeline/api_v1.py`, `workflow_engine.py`, `workflow_nodes.py` (runtime); `tests/test_workflow_engine.py` (test) |

No other third-party Python package is imported by tracked Python files; local test helper modules (`test_agent_dashboard`, `test_live_feed_evidence`, `test_mining_jobs`, `test_mining_live_agents`) are repository-local test modules, not third-party dependencies.

### Declared dependencies vs inventory and lock drift

- `requirements.txt` matches the direct runtime imports (`fastapi`, `pydantic`) with justified lower bounds and comments; no pinned upper bounds or hashes.
- `requirements-dev.txt` declares `httpx>=0.23.0` for `fastapi.testclient.TestClient`/Starlette TestClient runtime; it is not imported directly by tracked Python code but is required indirectly to drive ASGI tests. It does not duplicate runtime requirements.
- `requirements-platform.lock` contains **19** exact pins. Of these, 11 are in the base metadata closure of `fastapi`/`pydantic` (`fastapi`, `pydantic`, `pydantic-core`, `starlette`, `anyio`, `annotated-doc`, `annotated-types`, `idna`, `opentelemetry-api`, `typing-extensions`, `typing-inspection`); 4 support `httpx`/TestClient (`httpx`, `httpcore`, `h11`, `certifi`); the remaining 4 (`uvicorn`, `click`, `openpyxl`, `et_xmlfile`) are not imported by tracked Python code and not in the base runtime/test closure. They are unused/legacy candidates for removal or explicit justification. (A19 DONE text says “20 packages”; this audit counts 19 pins in the file.)
- **Deploy mismatch (pre-existing, left untouched):** `deploy/render/Dockerfile`, `deploy/mining-demo/Dockerfile`, `deploy/workflows/Dockerfile` and `Makefile` install `requirements-platform.lock`, not `requirements.txt`/`requirements-dev.txt`. `requirements.txt` floors resolve newer releases than the lock (A19 fresh-venv run recorded fastapi 0.168.3 / starlette 1.11.1 vs lock fastapi 0.166.0 / starlette 1.10.0). A22's `tests/test_dependency_declaration.py` checks direct declaration/lock floor agreement only; it does not verify deploy wiring, hashes or vulnerability status.
- Local project venv check (no installs by this lane): **19/19** lock pins are installed at the exact locked versions; the only extra distribution is `pip==26.2.2`. `python -m pip check --disable-pip-version-check` → `No broken requirements found.` (metadata consistency only). Existing `tests.test_dependency_declaration` → **4/4 pass** (0.521s), confirming current declaration/lock floor alignment.

### Known-vulnerability check

- **Not performed.** No local advisory tooling is available: `pip-audit`, `safety`, `bandit`, `osv-scanner`, `trivy`, `grype`, `syft`, `cyclonedx` and `pipdeptree` are absent from PATH and from the project/system Python modules; there is no local advisory database. Per hard limits, no packages were installed and no network advisory service was called. Therefore this audit makes **no claim** that resolved versions are free of known CVEs; versions must be checked with an approved tool/database before a pilot deployment.

## Remediation recommendations (not performed here)

1. **No rotation is flagged:** no real secret was found in reachable `origin/main` history. Keep the known test fixtures excluded by documented fixture policy; enable GitHub secret scanning/push protection when the founder approves repository settings; re-run this redacted scan before future public releases.
2. **Dependency single source of truth:** add `pyproject.toml` (or otherwise document ownership) for runtime/test groups; reconcile `requirements.txt`/`requirements-dev.txt` with the lock used by Dockerfiles/Makefile; decide whether `fastapi`/`pydantic` floors or exact pins are authoritative.
3. **Supply-chain hardening:** add `--hash` verification to lock/install files, pin the `python:3.12-slim` base image digest, and remove or explicitly justify unused lock packages (`uvicorn`, `click`, `openpyxl`, `et_xmlfile`).
4. **Vulnerability scanning:** add an approved local/CI job using `pip-audit` or OSV-Scanner with a controlled advisory database/source, plus dependency review on changes; do not treat this report or `pip check` as a vulnerability clearance.
5. **Reconciliation follow-up:** founder/lead should approve deploy configuration changes to consume the reconciled declarations; A18 did not edit Dockerfiles, lock/requirements files, `Makefile` or any active-lane files.

## Verification and limits

- Commands were read-only for repository content; the redacted scanner emitted only counts, paths/blob IDs/commit SHAs and accepted no raw match content into this report. `git diff --check` clean on A18's docs-only changes.
- This is a **pattern-candidate scan and dependency inventory**, not a security certification, provider-validity check, entropy audit, encoded-secret detector, arbitrary-PII scan, or CVE assessment. Excluded from history coverage: non-`origin/main` refs, unadvertised/dangling/reflog objects, submodules, LFS payloads and future commits after the recorded scan head. No secrets were rotated because none was found; any future rotation is founder-only.

## Post-feature scan delta (A18 DONE docs commit)

After the A18 feature doc commit (`87f0600`, scan head `26ca1c6`), `origin/main` advanced through `94ea3e7685defac020725aa382323083cd6b8246` with two coordination/docs commits (A23/A24 claim entries): cumulative range `26ca1c6..94ea3e7` = **2 commits, 3 new unique blobs, 296,779 bytes**, **0 matched values** across all configured pattern rules. Combined coverage through this DONE-docs preparation head `94ea3e7` is **135 commits, 2,477 unique blobs, 199,757,735 bytes**. No dependency declarations or Python files changed in that delta. The A18 doc/comms/board edits themselves were pattern-checked at 0 matches before commit; no secret values were emitted.
