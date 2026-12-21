# Latest pilot CLI + load-harness cross-lane integration evidence (A204)

**Prepared:** 21 December 2026 (AWST) — A204 docs/evidence-only refresh.
**Gate claims covered:** A10 AtlasIQ CLI works against the current backend; A9 local load/smoke harness passes on the merged tree.
**Lane claim commit:** `b9ba492f40071a32e681e44dcdf513f4dd1920db` on `origin/main` (`docs(agent-team): claim A204 CLI and load-harness integration refresh`).
**Audit/rebase baseline:** `4fbb2068eaba248cefc43935932a5991ca16a7e3` (latest `origin/main` fetched before writing this document). Between the lane claim `b9ba492` and baseline `4fbb206`, only docs under `docs/agent-team/` changed; production code, `scripts/`, `cli/`, OpenAPI and tests are identical.
**Scope:** this lane updates ONLY this document plus the required `AGENT-COMMS.md` and own `TASK-BOARD.md` row 206; **0 production, test, frontend, UI, style or template files changed**.

> **Pilot gate remains NOT YET READY FOR PILOTS.** This document maps local synthetic loopback evidence only. It is not pilot approval, deployment approval, security acceptance, legal clearance, a capacity guarantee or customer authorisation. Founder/legal/security/design-partner gates recorded in `docs/agent-team/pilot-readiness-gate-evidence.md` remain open.

All line numbers below were verified at baseline `4fbb206` (code/test files unchanged from claim `b9ba492`).

## 1. A204 verification runs (foreground, exact counts)

| Run | Command | Result |
|---|---|---|
| Focused core (5 modules: A10 CLI, A9 harness, A20 integration, A37 OpenAPI drift guard, A52 integration) | `python -m unittest tests.test_atlasiq_cli tests.test_load_check tests.test_pilot_integration_cli_load tests.test_cli_openapi_coverage tests.test_a52_cross_lane_integration` | **Ran 29 tests in 14.158s — OK**. Breakdown: `test_atlasiq_cli` 13, `test_load_check` 6, `test_pilot_integration_cli_load` 3, `test_cli_openapi_coverage` 6, `test_a52_cross_lane_integration` 1. Executed on code/test tree `b9ba492` (identical to baseline `4fbb206`). |
| Related CLI modules (focused 5 + all 24 `tests/test_pilot_cli_*.py` modules = 29 modules) | `python -m unittest tests.test_atlasiq_cli tests.test_load_check tests.test_pilot_integration_cli_load tests.test_cli_openapi_coverage tests.test_a52_cross_lane_integration tests.test_pilot_cli_*` | **Ran 91 tests in 62.157s — OK** on baseline `4fbb206` (includes 62 tests across the 24 `test_pilot_cli_*` modules). |
| Full Python suite | `python -m unittest discover -s tests -p 'test_*.py'` | **Ran 1021 tests in 230.398s — OK (skipped=9)** on code/test tree `b9ba492` (identical to baseline `4fbb206`; 9 skips reported by the suite on this host, 0 failures/errors). |
| Manual A9 harness run | `python scripts/load_check.py --concurrency 4 --rounds 2` | **Exit 0, `ok: true`**; `synthetic_data_only: true`, `loopback_only: true`, `pilot_only: true`; **44 requests, 0 errors, `error_classes: {}`**. Totals latency ms: p50 `1.623`, p95 `76.866`, p99 `83.417`, max `83.417`. Operation counts: `pilot_login` 4; `health`, `pilot_session`, `runway`, `csv_import`, `csv_export` 8 each. Latency values are from this single local workstation run only, not a capacity/SLO claim. |

The project interpreter used for all Python runs was Python 3.12.16 (`/Volumes/Jay's SSD/Mac Files/codex-data/runtime-envs/atlasiq-platform/bin/python`) with `PYTHONDONTWRITEBYTECODE=1 OPENAI_API_KEY='' OPENAI_MODEL=''`. The final docs-tree verification counts are recorded in the A204 `AGENT-COMMS.md` DONE entry and `TASK-BOARD.md` row 206.

## 2. Claim A10 — AtlasIQ CLI works against the current backend

### 2.1 Current CLI implementation evidence

| Claim element | Current file:line evidence | Tests/guards |
|---|---|---|
| Stdlib-only executable pilot API CLI, speaks only real pilot/health routes; cookie stored in a 0600 file outside repo and never printed; every command accepts `--json` | `scripts/atlasiq:1-10` (module contract), `scripts/atlasiq:30-35` (defaults/limits), git index mode **100755** for `scripts/atlasiq` | `tests/test_atlasiq_cli.py:314` (`test_script_is_stdlib_only_and_executable`), `tests/test_atlasiq_cli.py:567` (`test_session_file_inside_repo_is_refused`) |
| Commands and parser: `doctor`, `health`, `login`, `logout`, `sites`, `runway`, `readings list`, `readings add`, `import`, `export`, `audit`; dry-run flags; runway options; readings/audit `--limit`/`--offset`; export `--site`/`-o` | `scripts/atlasiq:848-920` (argparse tree), `scripts/atlasiq:923-933` (command dispatch map), handlers at `scripts/atlasiq:371` (health), `:381` (doctor), `:437` (login), `:482` (logout), `:503` (sites), `:524` (runway), `:609` (readings list), `:639` (readings add), `:713` (import), `:764` (export), `:817` (audit) | `tests/test_atlasiq_cli.py:329` health/doctor, `:435` runway, `:456` dry-run no-write, `:485` sites/readings/audit/export, `:519` readings add/import, `:550` usage errors, `:577` missing CSV; `tests/test_pilot_cli_pagination_flags.py:133,166`; `tests/test_pilot_cli_pagination_integration.py:159,209,277` |
| Stable exit codes 0/1/2/3/4/5/6 and HTTP-to-exit mapping; JSON errors on stderr; human errors clear | `scripts/atlasiq:42-48` (exit constants), `scripts/atlasiq:211-220` (`_status_exit_code`), `scripts/atlasiq:267-283` (`_perform` HTTP/transport mapping), `scripts/atlasiq:354-368` (`emit_error`), `scripts/atlasiq:848-854` (epilog), `scripts/atlasiq:936-951` (main dispatch) | `tests/test_atlasiq_cli.py:365` unreachable exit 3, `:414` auth failure exit 4, `:550` bad command/usage exit 2; `tests/test_pilot_cli_error_paths.py:190,228,287,325`; `tests/test_pilot_cli_auth_errors.py:125,160,216`; `tests/test_pilot_cli_output_contract.py:142,198`; `tests/test_pilot_cli_rate_limit.py:157,222` |
| Safe base URL/session configuration: `ATLASIQ_URL` default `http://127.0.0.1:8780`; plain HTTP only for loopback; session file defaults to `~/.config/atlasiq/session.json` or `ATLASIQ_SESSION_FILE`; repo path refused; atomic 0600 save; invalid/stale session handled without leaking secrets | `scripts/atlasiq:8-9`, `:30-34`, `:106-126` (URL validation), `:129-141` (outside-repo enforcement), `:144-183` (atomic 0600 save), `:186-199` (session read/validation), `:317-323` (`_auth_headers`) | `tests/test_atlasiq_cli.py:567,577`; `tests/test_pilot_cli_session_file_safety.py:116,150,196`; `tests/test_pilot_cli_config.py:145,247,306`; `tests/test_pilot_cli_config_errors.py:107,140,164` |
| CSRF bootstrap: primary documented public `GET /api/pilot/csrf` JSON token, fallback public `/pilot` HTML meta; no session/auth/cookie needed for bootstrap; never prints token | `scripts/atlasiq:284-315` (`_csrf_token`) | `tests/test_atlasiq_cli.py:378`; `tests/test_cli_openapi_coverage.py:273,314`; `tests/test_a52_cross_lane_integration.py:155` (proves JSON token equals `/pilot` meta on real server) |
| Agent guide documents commands, outputs, exit codes, auth/CSRF rules and limits | `cli/SKILL.md:6` title/scope, `:21` hard limits, `:46` setup, `:79` commands, `:115` output/exit codes, `:140` auth details, `:157` response shapes, `:166` verification | `tests/test_cli_openapi_coverage.py:314` checks SKILL session/CSRF wording against non-API `/pilot` bootstrap |
| CLI surface stays aligned with published contract `docs/api/pilot-openapi.json` (currently 15 paths / 16 operations) | `docs/api/pilot-openapi.json`; `scripts/atlasiq:4-5`, route literals at `:290`, `:373`, `:385`, `:408`, `:505`, `:527`, `:618`, `:655`, `:720`, `:767`, `:769`, `:824` | `tests/test_cli_openapi_coverage.py:1-30` docstring explains guard; tests `:206` contract shape, `:227` every command maps to documented operations, `:251` path literals documented/justified, `:273` CSRF bootstrap rule, `:296` local-only modes, `:314` SKILL wording |

### 2.2 Current backend route compatibility

The CLI handlers above call `/api/health`, `/api/pilot/session`, `/api/pilot/login`, `/api/pilot/logout`, `/api/pilot/csrf`, `/api/pilot/sites`, `/api/pilot/sites/<site>/runway`, `/api/pilot/readings`, `/api/pilot/readings/import`, `/api/pilot/export.csv` (or site `/export.csv`), and `/api/pilot/audit`. Current backend handlers in `corridor_lifeline/mining_server.py`:

- `GET /api/health` at `corridor_lifeline/mining_server.py:1205-1206`; `GET /api/ready` at `:1207-1209`.
- `GET /api/pilot/session` at `:1118-1119`; `GET /api/pilot/sites` at `:1120-1122`; `GET /api/pilot/readings` at `:1123-1128` (limit validation); `GET /api/pilot/audit` at `:1147-1150`; `GET /api/pilot/export.csv` at `:1160-1165`; site `GET /api/pilot/sites/<site>/runway` and `/export.csv` at `:1166-1174`.
- Public `GET /api/pilot/csrf` at `:1254-1258`.
- `POST /api/pilot/logout` at `:1356` and `:1483-1485`; `POST /api/pilot/readings/import` at `:1400-1404`.
- `POST /api/pilot/login` at `:1461-1482`; `POST /api/pilot/readings` at `:1490-1492`.

### 2.3 Real-server integration proof (synthetic loopback only)

- **A20 feature `402630963f1d8a0bab4c76d7d3876f7bef7f1b6c`** (claim `a30dd82975f58cf39689e19c139b1ca39c01c478`; DONE record `26ca1c62f2b12b356460d0f3d38cd22042579c11`; `TASK-BOARD.md:35` row 26): `tests/test_pilot_integration_cli_load.py` starts the real `corridor_lifeline.mining_server` subprocess on loopback (`127.0.0.1`, ephemeral port) with disposable synthetic data/home (`:59-130`), provisions synthetic tenants via real `pilot_admin.main` (`:116-130`), runs `scripts/atlasiq` as a subprocess (`:178-190`), and asserts:
  - `test_cli_full_workflow_against_real_pilot_only_server` (`:207`): pilot-only 404 legacy block and 401 unauthenticated session (`:210-214`), private DB file modes 0600 (`:216-219`), CLI `health`/`doctor` unauth/auth (`:221-255`), empty sites (`:258-262`), readings add dry-run changes nothing then real add (`:274-297`), import dry-run then real import (`:307-325`), site listings/filter (`:327-337`), runway with data and missing-site exit 5 (`:339-360`), export one/all CSV (`:362-394`), audit actions (`:396-406`), logout revokes and signed-out exit 4 (`:420-435`).
  - `test_cli_wrong_password_and_cross_tenant_denials_are_non_leaking` (`:437`): tenant B creates private site (`:438-447`); tenant A cannot see B's site/email/tenant IDs, wrong password and unknown email produce identical visible error with exit 4 and no session file or secret echo (`:505-527`).
- **A30 re-verification** (claim `e694ccf41eb28e44cc8de8cde23fec38a9544c64`; DONE `8329fb95f5029a299ede2a5529fe23485b141fe5`; `TASK-BOARD.md:45` row 35; `docs/agent-team/pilot-readiness-gate-evidence.md:50`): found no integration breakage on the then-merged tree; only docs were updated. A30 recorded `test_atlasiq_cli + test_load_check + test_pilot_integration_cli_load` **21 tests OK** (12 CLI / 6 harness / 3 integration) and no code changes needed.
- **A52 feature `dfd8e2441c6510d80608988d6017299dd207a401`** (claim `62327c9e7568ff963c0547892bdc15bd1c108805`; DONE `f7c42412575d28c7efc3462bce6892945b338790`; gate evidence row `docs/agent-team/pilot-readiness-gate-evidence.md:73`): `tests/test_a52_cross_lane_integration.py:155` proves on a real pilot-only loopback server that the public JSON CSRF token matches the `/pilot` meta token and has no `Set-Cookie`, CLI login uses the JSON bootstrap path and writes a 0600 session file without leaking password/token/cookie, CSV import of 3 rows then exact duplicate re-import stores 0 and reports 3 duplicates with existing IDs, and CSV/audit/export/logout flows work with tenant scoping. The earlier A52-documented residual CLI pagination gap was closed by A101.
- **Supporting CLI regression modules (all in the related 91-test run):** A37 OpenAPI drift guard (`tests/test_cli_openapi_coverage.py`, feature `7f97aab3d2c2f54faa9221436ee5cef099785a9c`); A62 operator error paths (`tests/test_pilot_cli_error_paths.py:190,228,287,325`, feature `8cbe181a57a92ca102c11ccc64f4b383b700f254`); A84 auth/session errors (`tests/test_pilot_cli_auth_errors.py:125,160,216`, feature `8c06df3accd13e4223ce05ef23ff8aacfe148cbf`); A89 CLI export/data-command error paths and atomic export writes (`tests/test_pilot_cli_export_errors.py:200,292,325,370,416`, feature `dc27c26471f93d819f1478b27dc807769d82b03e`); A101 readings/audit CLI `--limit`/`--offset` flags (`tests/test_pilot_cli_pagination_flags.py:133,166`, feature `9a5719662d283133d4dd9e514f1d267b7361a2d2`), plus site/readings/audit/session/tenant-isolation CLI modules.

## 3. Claim A9 — local load harness passes on the merged tree

### 3.1 Current harness implementation evidence

| Claim element | Current file:line evidence | Tests |
|---|---|---|
| Stdlib-only local loopback smoke/load check; explicit limits (no TLS/reverse proxy/Render limits/multi-instance contention/production credentials/sustained soak/backup-restore/real data); uses local entrypoint, not cloud runtime | `scripts/load_check.py:1-29` (purpose, steps, explicit limits) | `tests/test_load_check.py:23` stdlib-only import check |
| Safe bounds and operation set: max concurrency 8 (pilot login IP limit 20/min; one login per worker), max rounds 20, synthetic site/email/timestamps; expected ops `health`, `pilot_login`, `pilot_session`, `runway`, `csv_import`, `csv_export` | `scripts/load_check.py:46-57`, `:473-488` CLI validation | `tests/test_load_check.py:131` rejects out-of-range `--concurrency`/`--rounds`/`--timeout` with exit 2 |
| Hermetic synthetic child environment: temporary data/home, `ATLASIQ_PILOT_ONLY=true`, cloud auto AI off, blank access token/public origin/model keys, no inherited parent secrets | `scripts/load_check.py:96-110` (`_minimal_env`), `:410-416` temp dirs/provisioning | `tests/test_load_check.py:68` asserts exact hermetic env set and blank secret keys |
| Disposable synthetic pilot tenant/account with random password; local server started only on `127.0.0.1` ephemeral port; pilot-only gate probed (`/api/v1/sites` 404 not-found) | `scripts/load_check.py:113-141` (free port/provision), `:144-158` (server start), `:227-239` (`_probe_pilot_only`), `:406-423` (run setup) | `tests/test_load_check.py:83` real loopback CLI run; `tests/test_pilot_integration_cli_load.py:529` runs harness on merged tree |
| Per-operation response validation: health 200 synthetic/ok; login 200 authenticated + principal + session cookie; session 200 principal tenant; runway 200 site/hours; CSV import 201 imported==1; CSV export 200 text/csv starting `site_id,` containing synthetic site | `scripts/load_check.py:264-338` (`_op_health`, `_op_login`, `_op_session`, `_op_runway`, `_op_csv_import`, `_op_csv_export`), `:341-353` job dispatch | `tests/test_pilot_integration_cli_load.py:529-569`; `tests/test_load_check.py:83-129` |
| Safe aggregate JSON only: counts, error classes, nearest-rank p50/p95/p99/max ms; no payloads, credentials, cookies, CSRF tokens, emails, site IDs, values, file paths, request IDs or response bodies; `ok` requires zero errors and expected request counts; exit 0 only when `ok` | `scripts/load_check.py:15-18`, `:356-371` percentiles, `:374-403` `summarize`, `:452-470` expected counts/ok/report, `:488-500` output/exit | `tests/test_load_check.py:34` safe aggregates/error classes, `:60` empty summary null percentiles, `:83` output forbids secrets/identifiers and asserts 12 requests/0 errors |
| Default/higher manual run on current tree | `scripts/load_check.py:476-481` defaults and bounded flags; A204 run `--concurrency 4 --rounds 2` exit 0, 44 requests, 0 errors (section 1) | `tests/test_load_check.py:83` (2×1 = 12 requests), `tests/test_pilot_integration_cli_load.py:529` (2×1 = 12 requests); A204 4×2 = 44 requests |

### 3.2 Real merged-tree proof

- **A20** `test_load_check_cli_succeeds_with_zero_errors_on_merged_tree` (`tests/test_pilot_integration_cli_load.py:529-569`) runs `scripts/load_check.py --concurrency 2 --rounds 1` as a subprocess against the merged tree and asserts exit 0, no traceback, `ok: true`, synthetic/loopback/pilot-only flags, totals 12 requests / 0 errors / `error_classes: {}`, per-operation request counts 2 each for all six operations, and numeric latency keys `p50/p95/p99/max`.
- **A9 feature `34e3587cd4cb8de3a889330e0d234df985fab69c`** (claim `cc0cc6445c991627585fbfd175bc7be1cdc2fb6d`; `TASK-BOARD.md:24` row 16): original lane recorded `tests/test_load_check.py` 6/6 pass and default harness 12 requests / 0 errors at lane time.
- **A204** focused/related/full runs above re-confirm all 6 harness unit tests and the merged-tree integration test pass on the current code/test tree, and the manual 4×2 harness run passes with 44 requests / 0 errors.

## 4. Provenance / commit ancestry (all verified ancestors of `origin/main` at baseline `4fbb206`)

| Lane | Role | Commit SHA |
|---|---|---|
| A9 | feature: `scripts/load_check.py` + `tests/test_load_check.py` | `34e3587cd4cb8de3a889330e0d234df985fab69c` |
| A9 | claim | `cc0cc6445c991627585fbfd175bc7be1cdc2fb6d` |
| A10 | feature: `scripts/atlasiq` + `cli/SKILL.md` + tests | `ceb808d4cab204b414fcfb91ddccd962a633bf4a` |
| A10 | claim | `9aaa4e53581cb0f825cb87e0356ed2a87b4290d0` |
| A10 | DONE record | `3d196d294bfe94f1b3654741f0db6a2622f6ef42` |
| A20 | feature: `tests/test_pilot_integration_cli_load.py` (3 tests) | `402630963f1d8a0bab4c76d7d3876f7bef7f1b6c` |
| A20 | claim / DONE record | `a30dd82975f58cf39689e19c139b1ca39c01c478` / `26ca1c62f2b12b356460d0f3d38cd22042579c11` |
| A30 | claim / DONE record (no code changes) | `e694ccf41eb28e44cc8de8cde23fec38a9544c64` / `8329fb95f5029a299ede2a5529fe23485b141fe5` |
| A37 | feature: `tests/test_cli_openapi_coverage.py` OpenAPI drift guard | `7f97aab3d2c2f54faa9221436ee5cef099785a9c` |
| A52 | feature: `tests/test_a52_cross_lane_integration.py` | `dfd8e2441c6510d80608988d6017299dd207a401` |
| A52 | claim / DONE record | `62327c9e7568ff963c0547892bdc15bd1c108805` / `f7c42412575d28c7efc3462bce6892945b338790` |
| A62 | feature: `tests/test_pilot_cli_error_paths.py` | `8cbe181a57a92ca102c11ccc64f4b383b700f254` |
| A84 | feature: `tests/test_pilot_cli_auth_errors.py` | `8c06df3accd13e4223ce05ef23ff8aacfe148cbf` |
| A89 | feature/fix: CLI export atomic writes + `tests/test_pilot_cli_export_errors.py` | `dc27c26471f93d819f1478b27dc807769d82b03e` |
| A101 | feature: CLI readings/audit `--limit`/`--offset` flags + tests | `9a5719662d283133d4dd9e514f1d267b7361a2d2` |
| A101 | claim | `d61cc99e3bfbbfcb750d44c955f7b7dd192f61bc` |
| A204 | claim (this refresh) | `b9ba492f40071a32e681e44dcdf513f4dd1920db` |
| A204 | audit/rebase baseline | `4fbb2068eaba248cefc43935932a5991ca16a7e3` |

Existing cross-references (read-only for this lane): `docs/agent-team/pilot-readiness-gate-evidence.md:30` (A10 row), `:40` (A20 row), `:50` (A30 row), `:73` (A52 row); `docs/agent-team/TASK-BOARD.md:24` (row 16 A9 Done), `:25` (row 17 A10 Done), `:35` (row 26 A20 Done), `:45` (row 35 A30 Done); `docs/agent-team/AGENT-COMMS.md` DONE entries A9/A10/A20/A30/A52.

## 5. Explicitly unproven / limits (honest gaps)

1. **No hosted/production proof.** All server/CLI/harness tests run on loopback (`127.0.0.1`) against a local single-process synthetic server; nothing here tests TLS, a reverse proxy, Render runtime/limits, multi-instance contention, production credentials, non-default PBKDF2 configuration, sustained soak, backup/restore or real customer data (mirrors `scripts/load_check.py:24-28`).
2. **Load numbers are local smoke evidence, not capacity/SLO proof.** The A204 manual run was one workstation run at concurrency 4, 2 rounds, 44 total requests, 0 errors; harness bounds cap concurrency at 8 and rounds at 20 (`scripts/load_check.py:48-49`). It does not prove latency under production load, sustained concurrency, or login-rate behavior beyond the modest local run. Latency values are not comparable across machines/runs.
3. **No live external actions.** A204 performed no deployment, DNS, secrets, spending, signups, provider calls, package installs, email sending or buyer contact. No real/customer/personal data was used; synthetic data only.
4. **Not a complete CLI fuzz/exhaustive audit.** CLI behavior is evidenced by the cited unit/fake-server and real-loopback regression tests plus the A20/A52 end-to-end tests; this refresh did not prove every malformed input, every OS/filesystem failure mode or every route/error-code permutation. The related run covered 29 modules / 91 tests and the full suite covered 1021 tests with 9 skips on this host; skipped tests are not claimed as passed.
5. **No frontend/UI/browser proof.** Frontend/UI/styles/templates are parked for Codex and untouched; A10 CLI is a terminal client and this evidence does not validate browser UX or hosted front-end flows.
6. **No new CI observation for this docs refresh.** Verification here is foreground local runs only; no claim is made about GitHub Actions status on the A204 docs commit.
7. **Pilot gate status unchanged.** Nothing in this evidence removes founder, legal, security, design-partner or deployment gates; **NOT YET READY FOR PILOTS**.
