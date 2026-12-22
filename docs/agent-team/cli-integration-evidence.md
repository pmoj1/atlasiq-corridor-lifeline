# A443 CLI/backend integration verification evidence

**Prepared:** 22 December 2026 (AWST) — A443 tests/docs verification only.
**Lane claim:** `23182570c158d325734496cedf404744a3985096` on `origin/main` (A443, own row **441**).
**Audit/test baseline:** `f6b7f2c0f7fc02d8c2b0049811ea2cb2937b230a` (`origin/main`, after claim). `scripts/atlasiq`, `scripts/load_check.py`, `docs/api/pilot-openapi.json`, `cli/SKILL.md`, `tests/test_cli_openapi_coverage.py`, `tests/test_atlasiq_cli.py`, `tests/test_load_check.py` and `tests/test_pilot_integration_cli_load.py` were unchanged between claim `2318257` and baseline `f6b7f2c` (empty `git diff` for those paths). Line references below were checked on that baseline; final work commit SHA is recorded in the A443 `AGENT-COMMS.md` DONE entry and `TASK-BOARD.md` row 441.
**Scope:** this lane adds ONLY `tests/test_cli_backend_integration.py` and this evidence document, plus its own `AGENT-COMMS.md` claim/DONE and own row 441. **No edits** were made to `scripts/atlasiq`, `scripts/load_check.py`, `corridor_lifeline/mining_server.py`, OpenAPI, frontend/UI/styles/templates or sibling files/rows.

> **VERDICT: local synthetic loopback CLI/load verification PASSES on the tested merged tree; NOT YET READY FOR PILOTS.** This is local single-process synthetic evidence only. It is not deployment, hosted/TLS, capacity/SLO, security acceptance, legal clearance, customer validation or founder-gate approval. All founder/legal/security/deployment/buyer gates in `docs/agent-team/pilot-readiness-gate-evidence.md` remain open.

## 1. Focused verification

Command (project interpreter, SSD temp dir, foreground):

```bash
PYTHONDONTWRITEBYTECODE=1 OPENAI_API_KEY='' OPENAI_MODEL='' \
  /Volumes/Jay's\ SSD/Mac\ Files/codex-data/runtime-envs/atlasiq-platform/bin/python \
  -m unittest -v tests.test_cli_backend_integration
```

- Pre-commit focused run on baseline `f6b7f2c` + new test file: **Ran 4 tests in 13.900s — OK**.
- Final post-rebase run on the landed work tree: exact foreground output/time (4 tests OK) recorded in the A443 `AGENT-COMMS.md` DONE entry; no full-suite rerun was performed by this lane.
- Full Python baseline cited honestly from the assignment: **2042 tests OK, skipped=1 at `a50538a`** (Tendai re-verifies the merged tree). This lane does not claim a new full-suite count.

## 2. A10 CLI — help and read-only commands against synthetic temp data

### 2.1 Entrypoint and parser contract

- `scripts/atlasiq` exists with git mode **100755**, Python 3 shebang at `:1`, stdlib-only client documented at `:1-10`; base URL/session file rules at `:30-35,106-141`; exit constants `0/1/2/3/4/5/6` at `:42-48`; parser at `:848-920`; dispatch at `:923-953`.
- New test `tests/test_cli_backend_integration.py` runs all **13 help forms** (`--help`; `doctor`, `health`, `login`, `logout`, `sites`, `runway`, `readings`, `readings list`, `readings add`, `import`, `export`, `audit` with `--help`) as subprocesses with `ATLASIQ_URL=http://127.0.0.1:1` (closed loopback port). Every help invocation exits **0**, prints `usage:` to stdout, leaves stderr empty, creates no session file, makes no successful network request, contains no decoy environment values, no CSRF token, no session cookie assignment and no traceback.
- Top-level help pins the 10 command names (`doctor`, `health`, `login`, `logout`, `sites`, `runway`, `readings`, `import`, `export`, `audit`) and the exit-code legend `0 ok, 1 error, 2 usage, 3 unreachable, 4 auth, 5 rejected/not found, 6 server/invalid response` (`scripts/atlasiq:848-854`). Subcommand help pins flags including `--password-stdin`, `--delivery-advance-hours`, readings `list`/`add`, `--limit`, `--offset`, `--dry-run` and export `-o`.
- Local usage failures are pinned at exit **2**, empty stdout and JSON error on stderr (`exit_code: 2`): unknown command `invalid choice`, `readings list --limit 0` (`1 to 500`), `readings list --offset -1` (`0 to 100000`), and missing CSV file (`CSV file not found`). These paths send no server request.

### 2.2 Real merged backend fixture (synthetic/local)

- `tests/test_cli_backend_integration.py` creates a disposable `TemporaryDirectory` under `TMPDIR` on the SSD during the focused run, with `data/`, `home/` and `sessions/` directories at mode `0700`; it provisions two synthetic tenants/users through the real `corridor_lifeline.pilot_admin.main` (`create-tenant`, `create-user`; random runtime passwords, never passed in argv or written to fixtures) and starts the real merged server with:

```text
python -m corridor_lifeline.mining_server --host 127.0.0.1 --port <ephemeral>
ATLASIQ_DATA_DIR=<temp data dir>
ATLASIQ_PILOT_ONLY=true
ATLASIQ_CLOUD_AUTO_AI=false
ATLASIQ_ACCESS_TOKEN=''  ATLASIQ_PUBLIC_ORIGIN=''
OPENAI_API_KEY=''        OPENAI_MODEL=''
HOME=<temp home dir>     NO_PROXY='*' / no_proxy='*'
```

- The fixture logs in through `scripts/atlasiq login --email <synthetic> --password-stdin --json` (stdin only), verifies the session file is mode `0600` and resolves outside the repository, and holds the session token only in test memory to assert it is never echoed. The real `/api/pilot/csrf` JSON token is fetched separately by the test solely to assert CLI output never prints it.
- **Fixture write, disclosed honestly:** after read-only empty-state checks, the test seeds exactly one synthetic reading for the read-only tenant with `readings add --dry-run --json` (no request, no state change) followed by one real `readings add --json` so runway/list/export/audit can be observed with data. That single write is test setup only and is not counted as a read-only command; no import, logout or other write was performed by this test.

### 2.3 Read-only command results on the real server

All commands below were run via `scripts/atlasiq` subprocess against the fixture above; every captured stdout/stderr was checked to contain no synthetic password, session cookie/token, CSRF token, decoy CLI environment values, `atlasiq_pilot_session=` literal or `Traceback`.

| Command | Observed result |
|---|---|
| `health --json` | Exit 0, stderr empty; JSON `service='AtlasIQ mining demo'`, `status='ok'`, `mode='synthetic'`. |
| `doctor --json` | Exit 0 before and after login; `server.reachable=true`, `server.ok=true`, `server.status='ok'`, `server.mode='synthetic'`; `auth.authenticated=false` before login, `true` after login with matching synthetic tenant/email. |
| `sites --json` | Unauthenticated: exit 4, stdout empty, JSON error `Not signed in`, no session file created. Authenticated: exit 0; empty state `{"items":[],"count":0}`; after the one seeded reading: `count=1`, one item `site_id='a443-readonly-site'`, `reading_count=1`. |
| `readings list --site <site> --limit 10 --offset 0 --json` | Exit 0; empty state `{"items":[],"count":0}`; after seed: keys `items,count`, `count=1`, item id equals the created reading id and site id matches. |
| `runway <missing-site> --json` | Exit 5, stdout empty; stderr JSON `status=404`, `exit_code=5`, fixed error `No ingested readings for this site`; no `hours_to_reserve`; missing site id not echoed. |
| `runway <site> --json` | Exit 0; matching `site_id`, synthetic `tenant_id`, `reading_id`; `runway.hours_to_reserve=32.14` and `hours_to_empty=44.05` (deterministic arithmetic from the supplied synthetic reading, not a prediction); `already_below_reserve=false`; `stale` boolean; non-empty `headline`; `options.items` list. |
| `export --site <site> -o <file> --json` | Exit 0; metadata has matching `site_id`, `filename='atlasiq-a443-readonly-site-readings.csv'`, `row_count=1`, `output`, `bytes` and matching SHA-256; no `csv` metadata key; file CSV parses with exact template header and one synthetic row (`fuel_level_l=185000.0`). |
| `export --json` | Exit 0; all-site metadata `filename='atlasiq-all-sites-readings.csv'`, `row_count=1`, includes `csv`; parsed CSV row matches the site export. |
| `audit --json` | Exit 0; `items` list and `auth_entries` list; audit items include `reading_manual`, `data_export` (site file export) and `data_export_all` (all-site export), all scoped to the synthetic tenant; auth entries include `login_succeeded`. |
| `doctor --json` with closed loopback port | Exit **3**, stderr empty, JSON diagnostic report on stdout with `server.reachable=false`, error `Cannot reach AtlasIQ server ...`, `auth.authenticated=false`, `auth.reason='server unreachable'` (documented special case vs other errors). |

**Boundary:** CLI `export` is an HTTP GET but is **not read-only server-side**: the observed audit contains `data_export`/`data_export_all` rows (`scripts/atlasiq:764-814`; `cli/SKILL.md:94`). `doctor` GETs `/api/health` and conditionally `/api/pilot/session`; `health` GETs `/api/health`; `sites`/`readings list`/`runway`/`audit` are GET reads. `login` and the fixture `readings add` mutate session/data state.

### 2.4 Exit codes 0–6 and secret-free error pins

`tests/test_cli_backend_integration.py` observes every documented A10 exit code on the merged backend or deterministic local fixtures:

| Exit | Scenario exercised | Pinned shape / secret check |
|---|---|---|
| 0 | Help forms; successful read-only CLI calls; login; dry-run/seed setup. | JSON stdout, empty stderr (or help stdout), no secret/token/decoy/traceback. |
| 1 | Login with `ATLASIQ_SESSION_FILE` pointing at an existing directory outside the repo (after successful server auth, local atomic save fails). | stdout empty; stderr JSON `exit_code=1`, fixed `Could not save the session file`; no password/token/decoy rendered; directory unchanged. |
| 2 | Unknown command, invalid limit/offset, missing CSV, non-loopback plain `http://203.0.113.10:8780` URL. | stdout empty; JSON stderr `exit_code=2`; invalid URL message generic and sent before any request; no secrets. |
| 3 | `doctor --json` and `health --json` against a closed loopback port. | `doctor`: exit 3 with diagnostic JSON on stdout and empty stderr; `health`: exit 3 with JSON error on stderr and empty stdout; no secrets/traceback. |
| 4 | Unauthenticated `sites --json`; wrong-password login with `--password-stdin`. | stdout empty; JSON stderr `exit_code=4`; `Not signed in` / fixed `Invalid email or password` with `status=401`; wrong/real passwords and synthetic email not echoed; no session file created. |
| 5 | Authenticated `runway` for a missing site (and the read-only test's missing-site runway). | stdout empty; JSON stderr `exit_code=5`, `status=404`, fixed `No ingested readings for this site`; no reading/runway number or site id leaked. |
| 6 | `health --json` against a loopback-only stub HTTP server returning 200 with body `not-json-A443-SERVER-BODY-MARKER`. | stdout empty; JSON stderr `exit_code=6`, fixed `AtlasIQ returned an invalid JSON response.`; raw response-body marker not echoed; stub bound to `127.0.0.1` only. |

The negative paths assert absence of: generated synthetic passwords (correct and wrong), session cookie/token, CSRF bootstrap token, all decoy environment secrets, `atlasiq_pilot_session=` in captured output, and traceback text. No real credentials, PII, customer data, provider calls or external network are used.

## 3. A9 load/smoke harness entrypoints and bounded synthetic run

- `scripts/load_check.py` exists with Python 3 shebang at `:1`, stdlib-only documented purpose/limits at `:1-29`, `run_load_check` at `:406-470`, `main` at `:473-500`, and `if __name__ == '__main__'` dispatch at `:503-504`. AST check in the new test verifies top-level `run_load_check` and `main` functions and stdlib-only imports (no `requests`, `httpx`, `aiohttp`, `urllib3`, `corridor_lifeline`).
- `python scripts/load_check.py --help` exits 0 with empty stderr and documents `--concurrency`, `--rounds`, `--timeout` and `synthetic data only`.
- **Bounded synthetic run:** `python scripts/load_check.py --concurrency 1 --rounds 1` exits **0**, stdout is parseable JSON, stderr has no traceback. Pinned report: `check='atlasiq-local-loopback-load-check'`, `synthetic_data_only=true`, `loopback_only=true`, `pilot_only=true`, `ok=true`, `concurrency=1`, `rounds=1`; operations exactly `health`, `pilot_login`, `pilot_session`, `runway`, `csv_import`, `csv_export`, each with `requests=1`, `errors=0`, `error_classes={}` and finite non-negative `latency_ms` keys `p50/p95/p99/max`; totals `requests=6`, `errors=0`, `error_classes={}` and the same latency keys; safe output contains none of the decoy parent secrets, `@`, `example.invalid`, password/cookie/token/secret/CSRF/request-id/tenant markers, synthetic site `load-site`, synthetic values (`500000`, `185000`, `4200`, `50000`), session cookie literal, `set-cookie`, or test temp path.
- The harness is hermetic about parent secrets: test sets decoy `OPENAI_API_KEY`, `OPENAI_MODEL`, `ATLASIQ_ACCESS_TOKEN`, `ATLASIQ_PILOT_ONLY=false` and decoy `ATLASIQ_DATA_DIR`, and none appear in output; `_minimal_env` (`:96-110`) resets child server env to synthetic loopback/local values.
- Out-of-range flags `--concurrency 0`, `--concurrency 9`, `--rounds 0`, `--rounds 21`, `--timeout 0` all exit **2**, stdout empty, `usage:` on stderr, no traceback, no decoy secrets. The harness validates bounded limits at `:483-488` and defaults/bounds at `:46-49`.

## 4. Exact CLI / harness wiring gaps observed (recorded, not edited)

The following are real current-surface boundaries/gaps. This lane did **not** edit CLI, harness, server, OpenAPI or frontend files; fixes would be separate lanes.

1. **Seven documented OpenAPI operations have no `scripts/atlasiq` command.** Current published contract `docs/api/pilot-openapi.json` has **18 paths / 20 operations** (pinned in `tests/test_cli_openapi_coverage.py:47-48`); the CLI maps **13 operations** across its 10 top-level commands (`tests/test_cli_openapi_coverage.py:75-87`). The remaining **7** are explicitly listed at `tests/test_cli_openapi_coverage.py:107-115`:
   - `GET /api/ready` — no CLI readiness command; `doctor` uses `/api/health` (and `/api/pilot/session` when locally signed in), not `/api/ready`.
   - `GET /api/pilot/readings/{reading_id}` — CLI exposes `readings list`/`add`, not single-reading fetch.
   - `DELETE /api/pilot/sites/{site_id}/readings` — intentionally no CLI delete command (`cli/SKILL.md:39-41`).
   - `GET /api/pilot/feedback`, `POST /api/pilot/feedback`, `GET /api/pilot/feedback/summary`, `POST /api/pilot/feedback/status` — no feedback CLI command.
2. **A9 harness is not wired into the A10 CLI entrypoint.** `scripts/load_check.py` is a separate script entrypoint invoked as `python scripts/load_check.py` (mode **100644**, no direct execute bit; shebang exists, so `./scripts/load_check.py` fails without chmod; A10 `scripts/atlasiq` is mode 100755). There is no `atlasiq load-check`/`smoke` subcommand and no CLI command that starts or wraps A9. A9 runs its own loopback server with its own temp dirs (`scripts/load_check.py:406-470`) and exercises six direct HTTP operations, not CLI help/read-only commands.
3. **A9 harness uses the HTML CSRF fallback, not the documented JSON CSRF route.** `scripts/load_check.py:214-224` fetches `GET /pilot` and regex-extracts the `atlasiq-token` meta; the documented public JSON bootstrap `GET /api/pilot/csrf` (`scripts/atlasiq:284-315`, OpenAPI operation) is not used by the load harness. The A10 CLI primary path uses JSON `/api/pilot/csrf` with HTML fallback only if unavailable; this lane's real-server CLI run used the JSON primary.
4. **Read-like CLI commands are not all side-effect free.** `export` is GET but appends `data_export`/`data_export_all` audit events (observed in A443 audit output; documented `cli/SKILL.md:94`). Any future claim that "all GET CLI commands are state-free" would be false; `doctor` also performs a conditional session read and `logout`/`login`/`readings add`/`import` are mutating commands.
5. **Backend surface outside the 18-path/20-operation OpenAPI contract has no CLI coverage.** `scripts/atlasiq` command set and path literals are pinned to the published contract (`tests/test_cli_openapi_coverage.py:231-275`); newer merged backend/lane surfaces (including asset/equipment registry modules and other module-only APIs) that are not in that published contract cannot be reached through this CLI. Also, `docs/agent-team/cli-load-integration-latest.md` (A204) is a historical snapshot citing an earlier 15-path/16-operation contract and older line numbers; A443 leaves it untouched and records the current 18/20 contract here.
6. **Existing coverage complements, but does not replace, this lane.** Existing A20 real-loopback test (`tests/test_pilot_integration_cli_load.py`), A52 cross-lane JSON-CSRF test and CLI/harness unit/fake-server suites remain sibling files and were not edited. This lane intentionally adds one new integration test module and this new evidence doc only.

## 5. Limits and honesty boundary

- **Local synthetic loopback only:** all server, CLI and load-harness checks bind `127.0.0.1`, use ephemeral ports and disposable temp directories (SSD `TMPDIR` during the focused run), with synthetic tenants/sites/readings and random runtime credentials. No hosted/Render/TLS/reverse-proxy, multi-instance contention, production credentials, real customer data or real device/fuel data is tested.
- **Measured values are fixture arithmetic:** runway `32.14 h` / `44.05 h` are deterministic outputs from the supplied synthetic reading values, not a prediction, SLO or capacity claim. The A9 bounded run's latency values are local host observations only and not a performance guarantee.
- **Not a full-suite rerun or frontend/UI test:** focused new test only; full Python baseline is cited from Tendai's verification (`2042 OK skipped=1 at a50538a`); frontend/UI/styles/templates are parked for Codex and untouched. No browser, deployment, DNS, secret, spending, signup, package install, provider call, email sending or buyer contact occurred; all credentials are synthetic/local and kept out of output, docs and commits.
- **NOT YET READY FOR PILOTS.** Passing local CLI/load integration does not clear deployment/hosted gates, founder/buyer gates, security/legal acceptance, real-data permissions or production readiness.
