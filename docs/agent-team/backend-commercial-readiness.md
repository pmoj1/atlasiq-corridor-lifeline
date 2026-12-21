# AtlasIQ backend commercial readiness — pilot API contract verification (A15, reconciled by A28)

**Status:** local backend contract verification completed 19 December 2026
(A15) and reconciled against `origin/main` by A28 on 19 December 2026
(feature commit `29e575222bc9f874d1f98ca5f43330703053c487`). Synthetic local
data only; no deployment, DNS, secret, spend, signup, provider-call,
package-install or buyer-contact action was performed. This is not a
production-readiness, security or compliance certificate. Commercial and
customer-data release gates remain governed by
[CONTINUATION-ACCEPTANCE.md](CONTINUATION-ACCEPTANCE.md) and the still-open
items in §3 below.

**What this covers:** every `/api/pilot/*` route in the current backend,
plus the public `/api/health` and `/api/ready` routes a pilot integration
checks first. The frontend/UI is out of scope for A15/A28 and was not modified.

## A198 pilot API contract P0 gap refresh (current `origin/main`, 21 Dec 2026)

**Current P0 API-contract list: EMPTY — no open P0 gap in the pilot API contract at audit snapshot `origin/main` `610b31a387c180d8df6c851ff394fea5e706a048` (routes/OpenAPI/source unchanged by A198).** Every route and operation below is implemented in the backend and covered by existing contract/OpenAPI tests; **no endpoints are invented or added**, and no production/test/frontend code was changed by A198. Docs-only evidence refresh.

**Existing coverage audit first (file:line citations):**
- This existing gap document is the repository's A15/A28 commercial-readiness gap record: historical summary/OpenAPI count `docs/agent-team/backend-commercial-readiness.md:17-28`, route inventory `:66-131`, historical remaining-gap ranking `:259-294`, and handoff `:443-470`. Its A28 counts/statuses are historical snapshots (e.g. `13/13` route-methods and `14 paths / 15 operations` at `:26`; P1-4 `:288` says bootstrap/pagination/audit limits open at A28) and are superseded for current truth by this A198 audit and the current tests cited below.
- Current published OpenAPI contract: `docs/api/pilot-openapi.json` has **15 paths / 16 operations** — `/api/health` (`:1082`), `/api/pilot/audit` (`:1113`), `/api/pilot/csrf` (`:1194`), `/api/pilot/export.csv` (`:1225`), `/api/pilot/login` (`:1280`), `/api/pilot/logout` (`:1367`), `/api/pilot/readings` GET+POST (`:1432`), `/api/pilot/readings/import` (`:1607`), `/api/pilot/readings/{reading_id}` (`:1694`), `/api/pilot/session` (`:1760`), `/api/pilot/sites` (`:1813`), `/api/pilot/sites/{site_id}/export.csv` (`:1858`), `/api/pilot/sites/{site_id}/readings` DELETE (`:1924`), `/api/pilot/sites/{site_id}/runway` (`:2039`), `/api/ready` (`:2175`). That is 14 documented `/api/pilot/*` operations across 13 pilot paths plus `/api/health` and `/api/ready`.
- Current backend route handlers match the contract: authenticated pilot GET routes in `corridor_lifeline/mining_server.py:1118-1187` (`session`, `sites`, `readings`, `readings/{reading_id}`, `audit`, `export.csv`, `sites/{site_id}/runway`/`export.csv`), `/api/health`/`/api/ready` at `:1205-1209`, public `/api/pilot/csrf` at `:1254-1262`, POST logout at `:1356-1398`, CSV import at `:1400`, login/logout at `:1461-1485`, manual reading POST at `:1490-1493`, and DELETE `/api/pilot/sites/{site_id}/readings` at `:1573-1640`. Undocumented pilot mutations return generic 404 (`:1187`, `:1493`, `:1596-1597`); no extra route is claimed.
- Existing static/live contract coverage already proves this mapping and needs no new test/endpoint: `tests/test_backend_contract.py:182-987` (health, login/session/logout, full journey, delete, auth/CSRF/cross-tenant/validation/malformed/oversized/wrong-method matrices, readiness, and `test_pilot_openapi_contract_covers_all_routes` at `:951`), `tests/test_pilot_openapi_route_inventory.py:134,208` (Handler AST inventory and live auth/CSRF parity), `tests/test_pilot_openapi_schema_completeness.py:180,195,221,263,286,320` (operations match server routes/methods, parameters, bodies, refs, error envelopes, security), `tests/test_pilot_openapi_contract_consistency.py:207,295` (every documented valid/invalid operation response matches OpenAPI/no leak), and `tests/test_cli_openapi_coverage.py:206,227,251,273,296,314` (CLI/OpenAPI coverage and CSRF bootstrap rule). **Uncovered gap:** none in the API-contract/P0 implementation; only this gap doc needed the current P0 audit/status update, so this is an evidence-only DONE with zero production/test/frontend changes.

**P0 disposition (explicit):**
- **API-contract code P0 gaps: NONE / empty list.** All published pilot operations exist, all routes are documented, and contract tests cover valid/invalid requests, status/shape, auth/CSRF/tenant boundaries, and generic error/no-secret behavior. There is no known missing endpoint or contract mismatch to waive.
- Historical `P0-1..P0-4` in this document (`:270-273`) are **not API-contract endpoint gaps**; they are operational/founder gates and are explicitly waived from this API-contract P0 lane for the reasons recorded there and in [founder-gates.md](founder-gates.md): deployment/TLS/live `ATLASIQ_PILOT_ONLY` verification (G02–G04), encrypted offsite backup/cloud restore (G09/G12), customer-data retention/legal/privacy policy (G12), and production release/security operations acceptance (G10/G16). They remain **NOT DONE / OPEN** and are not cleared by green contract tests; pilot gate stays **NOT YET READY FOR PILOTS**.
- No invented customers, prices, licences, suppliers or endpoints; no email/buyer contact, deployment/DNS/secrets/spend/signups/provider calls/package installs or frontend/UI changes.

## Verification at a glance

| Check | Exact result |
| --- | --- |
| A28 backend contract tests (`tests/test_backend_contract.py` after A28) | **19 tests pass, 0 failed, 0 errors, 0 skipped** (12.688s, project Python 3.12.16, empty provider env); added `test_readiness_probe_contract` and `test_pilot_openapi_contract_covers_all_routes`, and updated logout/oversize assertions |
| A28 focused regression set (`test_backend_contract`, `test_pilot_http`, `test_pilot_http_wiring`, `test_auth_hardening`, `test_security_headers_logging`, `test_a14_server_operability`) | **98 tests OK, 0 failed, 0 errors, 0 skipped** (51.492s) |
| A28 full Python suite at feature tree `29e5752` (`unittest discover -s tests`, Node runtime on PATH, `PYTHONDONTWRITEBYTECODE=1 OPENAI_API_KEY='' OPENAI_MODEL=''`) | **705 tests ran: 705 OK (skipped=1)** in 100.188s. First pass on this sparse checkout errored on the pre-existing missing `research/sissingue-acquisition/daily_rainfall_regional.csv` fixture (tracked in git, excluded by sparse-checkout); after materialising that tracked file from HEAD unchanged, the full suite passed with only the pre-existing 1 skip. No A28 test failed. |
| A15 original contract tests (`tests/test_backend_contract.py` at A15) | **17 tests pass, 0 failed, 0 errors, 0 skipped** (9.826s on final A15 tree); combined with A22's 4 dependency tests: **21/21 pass** (10.660s) |
| Existing Node frontend suite (regression only; no frontend files changed) | **88 pass, 0 fail, 0 skipped** (A15 run; not rerun by A28) |
| Pilot API route-methods covered | **13/13** plus `/api/health` and `/api/ready`; published as an OpenAPI 3.1 contract at [`docs/api/pilot-openapi.json`](../api/pilot-openapi.json) (14 paths / 15 operations, A28) |
| Backend contract fixes made | **A15:** pilot malformed/oversized JSON 400 wording. **A28:** body-less/idempotent logout (P1-5) and bounded drain of rejected oversized bodies so standard Python clients read the 400 instead of a BrokenPipeError (P1-2), both in `corridor_lifeline/mining_server.py` with contract tests |
| Deployment / live TLS / live `ATLASIQ_PILOT_ONLY` verified | **No** — no deployment is authorised or performed by this lane |

Commands used:

```sh
env PYTHONDONTWRITEBYTECODE=1 OPENAI_API_KEY='' OPENAI_MODEL='' \
  "<project-python>" -m unittest tests.test_backend_contract -v
env PATH="<node-bin>:$PATH" PYTHONDONTWRITEBYTECODE=1 \
  OPENAI_API_KEY='' OPENAI_MODEL='' \
  "<project-python>" -m unittest discover -s tests
```

**A15 historical baseline:** the full-suite run on the clean committed tree
(`5b1a46c`) covered 667 tests: 604 pre-existing + A10 CLI 12 + A12 auth-hardening
9 + A13 ingestion/runway 25 + A15 contract 17. **666 passed and 1 failed**: the
only failure was the pre-existing timing-sensitive
`tests/test_mining_build_context.py` startup test (its 8s subprocess deadline
expired while several other lanes were running heavy suites concurrently; an
isolated rerun of `tests.test_mining_build_context` passed **3/3**; an earlier
clean-worktree run on the pre-A13 tree `26cc432` passed **642 tests OK, 0
skipped**). The final rebased A15 feature commit is `684a100`; A22 then added
the 4-test `tests/test_dependency_declaration.py` (combined with A15:
21/21 pass), so that final-tree discovery was **671 tests**. A12 (0600
pilot/auth DB modes, normalized error-log routes; 9 tests) and A13 (runway
unknown handling, CSV record/export integrity, header-only CSV rejection; 25
tests) landed before the final A15 rebase and did not change the pilot route
contract except that A13 closed the header-only-CSV gap.

**A28 reconciliation:** on 19 December 2026 the tree had advanced through
A14/A18/A19/A20/A21/A22/A23/A24/A26; the full suite at A28 feature commit
`29e5752` is **705 tests OK (skipped=1)** in 100.188s and
`tests.test_backend_contract` is **19/19 OK** (12.688s). A28 closed the
remediable A15 API-contract gaps and recorded commit evidence for the rest;
see §3. Counts from other lanes are their recorded DONE evidence and were not
independently re-run except where stated.

---

## 1. Route inventory

All routes enforce the Host allowlist (`127.0.0.1:<port>`, `localhost:<port>`,
and the configured public origin netloc). `POST` and `DELETE` routes also
require the same-origin `Origin` header and `X-AtlasIQ-Token` CSRF header.
Except for `POST /api/pilot/login` and `POST /api/pilot/logout`, every pilot
route requires a valid `atlasiq_pilot_session` cookie and returns `401` without
one (or with an invalid/expired/shared-token cookie). The shared
`atlasiq_session` cookie never authorises `/api/pilot/*`.

### Pilot API route-methods (13)

| # | Method and path | Request contract | Success contract | Error contract (all include `request_id` and `X-Request-ID`) |
| --- | --- | --- | --- | --- |
| 1 | `POST /api/pilot/login` | Host + same-origin + CSRF; JSON `{email,password}` ≤ 32,768 bytes; email case-insensitive | `200` `{status:"authenticated", principal:{user_id,tenant_id,email,role}}` + `atlasiq_pilot_session` cookie (`HttpOnly; SameSite=Strict; Path=/; Max-Age=43200; Secure` only with HTTPS public origin) | `400` malformed JSON / missing or wrong-type fields / oversized body / wrong content type; `401` generic invalid credentials including locked account; `403` Host/Origin/CSRF; `429` IP limiter (20/min, 21st rejected) |
| 2 | `POST /api/pilot/logout` | Host + same-origin + CSRF; body optional — bare/empty POST or bounded JSON object `{}` (idempotent when no valid session); non-empty supplied body must be bounded JSON | `200` `{status:"signed_out"}` + clearing cookie (`Max-Age=0`); revokes valid server-side session | `400` malformed/non-object/wrong-type/oversized supplied body; `403` Host/Origin/CSRF; `503` storage failure during revocation (no false success) |
| 3 | `GET /api/pilot/session` | Host + valid pilot session | `200` `{principal}` | `401` missing/invalid/expired/shared cookie; `403` Host |
| 4 | `GET /api/pilot/sites` | Host + valid pilot session | `200` `{items:[{site_id,reading_count,latest_measured_at,latest_imported_at}],count}` scoped to session tenant | `401`; `403` Host |
| 5 | `GET /api/pilot/readings?site_id=&limit=` | Host + valid pilot session; `limit` integer 1–500 (default 100); `site_id` ≤128 chars, no control chars | `200` `{items:[...],count}` ordered by canonical UTC `measured_at` descending, scoped to tenant | `401`; `403` Host; `422` invalid limit; `404` overlong/control `site_id` (`Site not found`) |
| 6 | `GET /api/pilot/readings/{reading_id}` | Host + valid pilot session; id ≤128 chars, no `/` | `200` own-tenant reading record | `401`; `403` Host; `404` missing, foreign-tenant or malformed id (`Reading not found`) |
| 7 | `POST /api/pilot/readings` | Host + same-origin + CSRF; pilot session; JSON single reading object ≤ 32,768 bytes; session-derived tenant/actor | `201` `{reading:{...id,tenant_id,imported_at,actor,source:"manual",runway},audit}` | `400` malformed JSON / non-object / duplicate keys / non-finite / oversized / wrong content type; `401`; `403`; `422` `{error:"Reading validation failed",errors:[...]}` including future > 5 min |
| 8 | `POST /api/pilot/readings/import` | Host + same-origin + CSRF; pilot session; raw UTF-8 CSV (`text/csv` or `application/csv`) ≤ 1,000,000 bytes, ≤ 500 data rows, AtlasIQ template header | `201` `{imported,sites,readings,row_errors:[],duplicates:[]}`; all rows atomic in one transaction; exact duplicates already stored for the same tenant/site/UTC instant/values are skipped and reported in `duplicates` without double-counting, and when any are skipped one `csv_import_duplicates_skipped` audit summary records the outcome (only new rows increment `imported`/`sites`/`readings`) | `400` wrong content type / invalid UTF-8 / empty or oversized declared body / malformed request; `401`; `403`; `422` `{error:"CSV contains row errors; no rows imported",row_errors:[{row,errors}],imported:0}` (nothing stored; in-file duplicate site_id+measured_at rows remain row errors); `503` storage unavailable |
| 9 | `GET /api/pilot/sites/{site_id}/runway` | Host + valid pilot session; site id ≤128 chars; optional bounded options query parameters `delivery_advance_hours` (0–720), `safety_buffer_hours` (0–168), `topup_litres` (1–10000000, omitted = litres for target), `target_runway_hours` (1–8760), `burn_reduction_pct` (1–90) | `200` latest own-tenant reading for site with `{site_id,tenant_id,reading_id,measured_at,imported_at,measured_by,source,stale,future_clock_skew,as_of,runway,headline,options}` — runway-first `headline` plus deterministic options (do nothing, bring delivery forward with latest safe arrival, capacity-checked top-up, burn curtailment, combined); each with hours gained, new reserve-breach time, assumptions and data still needed; no invented suppliers/prices/costs (`cost/feasibility not modelled — operator to confirm`) | `401`; `403` Host; `404` no reading or foreign-tenant site (`No ingested readings for this site`, indistinguishable); `422 {error,request_id}` invalid/duplicate/out-of-range options parameter (static generic message) |
| 10 | `GET /api/pilot/sites/{site_id}/export.csv` | Host + valid pilot session | `200` `text/csv; charset=utf-8`, `Content-Disposition: attachment; filename="atlasiq-<safe-site>-readings.csv"`; writes `data_export` audit | `401`; `403` Host; `404` no own-tenant readings (`No ingested readings found for export`) |
| 11 | `GET /api/pilot/export.csv` | Host + valid pilot session | `200` all own-tenant readings as template CSV, `atlasiq-all-sites-readings.csv`; writes `data_export_all` audit | `401`; `403` Host; `404` no own-tenant readings (`No ingested readings found for export`) |
| 12 | `GET /api/pilot/audit` | Host + valid pilot session | `200` `{items:[pilot audit rows newest first],auth_entries:[tenant auth audit rows]}`, tenant-scoped; no passwords/raw tokens | `401`; `403` Host |
| 13 | `DELETE /api/pilot/sites/{site_id}/readings` | Host + same-origin + CSRF; pilot session; bounded JSON body `{"confirm":"<exact site_id>"}` ≤ 32,768 bytes | `200` `{status:"deleted",site_id,deleted_count}` in one transaction with `data_deletion` audit row | `400` malformed/duplicate/non-object/wrong content-type/oversized body; `401`; `403` Host/Origin/CSRF; `422` `{error:"Deletion confirmation required",detail}`; `404` missing/foreign/already deleted (`No ingested readings for this site`, indistinguishable); `503` storage failure with rollback |

### Supporting public routes

| Method and path | Success | Errors |
| --- | --- | --- |
| `GET /api/health` | `200` exact JSON `{service:"AtlasIQ mining demo",status:"ok",mode:"synthetic"}`; no cookie; no `request_id` in success body | `403` Host not allowed; unsupported methods `501` |
| `GET /api/ready` | `200` JSON `{service:"AtlasIQ",status:"ready",mode:"pilot"|"synthetic",checks:{auth_store,pilot_store,ledger}}`; no cookie; no `request_id` in success body; read-only (A14) | `403` Host not allowed; `503` JSON readiness payload `{service,status:"not_ready",mode,checks,request_id}` (no `error` key by design) while closing or when a required store/table check fails |

A machine-readable OpenAPI 3.1 contract for the 13 pilot route-methods plus
`/api/health` and `/api/ready` is published at
[`docs/api/pilot-openapi.json`](../api/pilot-openapi.json) (A28; 14 paths / 15
operations). It is hand-maintained beside the generated legacy typed-API
document `docs/api/openapi.json` and checked for route coverage by
`tests/test_backend_contract.py::test_pilot_openapi_contract_covers_all_routes`.

### Error envelope and global route/method behavior

Every JSON error response (`status >= 400`) is `application/json`, includes a
non-empty string `error`, includes `request_id` matching the response
`X-Request-ID` header (32 lowercase hex), and includes no `Set-Cookie` header.
**Documented exception:** the `/api/ready` `503` probe response returns the
readiness payload (`service`, `status:"not_ready"`, `mode`, `checks`) plus
`request_id` but intentionally has no `error` key; it is a health probe, not
an error envelope. Success bodies never contain a `request_id` field (the
header is still sent). Stable shapes:

| Error class | Status | Exact payload keys beyond `request_id` |
| --- | --- | --- |
| Generic / auth / origin / not-found | `400`, `401`, `403`, `404`, `429`, `503` | `{error}` |
| Reading validation | `422` | `{error, errors}` (`errors` is a non-empty list of strings) |
| CSV row validation | `422` | `{error, row_errors, imported:0}`; each row error is `{row:int, errors:[str,...]}` |
| Delete confirmation | `422` | `{error, detail}` (`detail` mentions `confirm`) |
| Unsupported method | `501` | `{error:"Method not allowed"}` |

- Unknown path under `/api/pilot/*` with a valid session → `404` `{error:"Not found"}`; without a session → `401` auth error before route matching. `GET /api/pilot/readings/<anything>` that is not a stored id resolves as a reading lookup → `404` `{error:"Reading not found"}` (including `/readings/import` and trailing slash).
- Wrong known method (e.g. `GET /api/pilot/login`, `POST /api/pilot/sites`, `DELETE /api/pilot/readings`) → `404` `{error:"Not found"}` (with session).
- `PUT`, `PATCH`, `OPTIONS` on pilot or health paths → `501` `{error:"Method not allowed"}` JSON (non-standard HTTP semantics; still open as gap P1-1, with unsupported-method gate ordering in the active A27 lane). `HEAD` also hits the 501 path but HTTP clients receive no body by HEAD semantics.
- Oversized declared bodies are rejected with `400` after a bounded drain (up to 2,000,000 bytes, short deadline) so standard HTTP clients read the JSON error rather than hitting a client-side `BrokenPipeError`; larger declared bodies close the connection instead of tying up a worker (A28 P1-2).
- Pilot-only legacy surfaces (`/office*`, `/api/mining*`, `/api/v1*`, shared `/api/login`, replays, workflow SSE) are not part of the pilot contract; with `ATLASIQ_PILOT_ONLY=true` they return `404` `{error:"Not found"}`. That gating is covered by `tests/test_pilot_only_gating.py` and documented in [../pilot-api-wiring.md](../pilot-api-wiring.md) and [../pilot-deployment-checklist.md](../pilot-deployment-checklist.md).

### Small contract fix made in A15

`corridor_lifeline/mining_server.py` (`_handle_post`) previously returned the
demo-oriented `400` message “Invalid request. Check numeric inputs, required
fields and assessment selection.” for malformed/oversized JSON and missing
login fields on `/api/pilot/*`. It now returns the pilot-specific
`{"error":"Invalid request. Check required fields and send one bounded JSON
object.","request_id":"..."}` for pilot paths while leaving legacy demo route
behavior unchanged. No status, shape or success behavior changed; existing
tests did not pin the old wording.

---

### Runway-first headline and options (A68, 20 December 2026)

`GET /api/pilot/sites/{site_id}/runway` now returns a runway-first `headline`
and deterministic `options` computed from the same latest stored pilot reading
(A68, `corridor_lifeline/pilot_options.py`). The headline leads with the pain
(`"<hours> hours of fuel left before reserve (from reading at <time>). Options: ..."`)
with explicit stale, future-clock-skew and at/below-reserve variants. Options
cover do nothing, bring the reading's next delivery forward by X hours (with
latest safe arrival = breach time minus the safety buffer), emergency/top-up
of Y litres (or litres needed for a target runway), capacity-checked against
tank headroom, burn reduction by Z% (operational curtailment framing), and a
combined delivery + burn reduction where composable. Every option carries
hours gained, new reserve-breach time, assumptions and data still needed. No
supplier names, prices, costs or feasibility claims are generated: unknown
cost/feasibility is reported as `cost/feasibility not modelled — operator to
confirm`; unconfirmed deliveries are labelled conditional; deliveries at/after
breach or at/below reserve do not remove the initial breach; top-ups beyond
headroom return `capacity_exceeded`; zero/negative/missing burn returns an
explicit unknown headline with no numeric options. The existing `runway`
arithmetic is unchanged and no 0–100 score appears in the runway response,
pilot UI or `scripts/atlasiq runway` output (headline printed first). Tests:
`tests/test_pilot_options.py` (synthetic fixtures only) covers every option
type, edge cases, parameter bounds, tenant isolation, HTTP validation and CLI
output; `tests/frontend-pilot-portal.test.cjs` covers the minimal plain/aria
display in the `/pilot` portal. Query parameters are additive on the existing
route, so the published OpenAPI contract remains 15 paths / 16 operations
with updated `RunwayResponse`, `RunwayOption`, `RunwayOptions` and
`RunwayOptionsParameters` schemas and documented 422 error envelope.

**A68 verification (final rebased feature tree `cb6cb6f`, synthetic local only; Node v24.22.1 on PATH, project Python 3.12.16, empty provider env):** focused 9 modules (`test_pilot_options`, `test_backend_contract`, `test_pilot_http`, `test_pilot_http_wiring`, `test_atlasiq_cli`, `test_pilot_openapi_schema_completeness`, `test_cli_openapi_coverage`, `test_pilot_http_error_contract`, `test_csv_reimport_idempotency`) **120 tests in 51.542s, OK** (0 failures/errors/skips); full Python suite `unittest discover -s tests -p 'test_*.py'` **842 tests in 136.247s, OK** (0 failures/errors/skips); frontend `node --test tests/frontend-*.test.cjs` **90 pass, 0 fail, 0 skipped** (88 existing + 2 new portal tests); `git diff --check` clean. Limits: local synthetic loopback/temp SQLite only; not deployed, no real customer data, provider calls, package installs, buyer sending, spend or signups; cost/supplier lead-time/price/feasibility remain unmodelled and operator-confirmed; the separate legacy synthetic demo's 0–100 corridor score is unchanged and not part of the pilot runway response/UI/CLI.

## 2. What is proven by tests (exact counts)

`tests/test_backend_contract.py` is a standalone loopback-server contract
suite (temporary synthetic SQLite databases and accounts per test; no external
calls). **19 tests pass** at A28 (17 at A15). Every error assertion goes through
a helper that checks the status, JSON content type, non-empty `error`,
`request_id` matching the `X-Request-ID` header, exact key set where specified,
and absence of `Set-Cookie` on errors (the `/api/ready` 503 probe is the
documented no-`error` exception and is asserted directly in
`test_readiness_probe_contract`).

### Test methods (19/19 pass)

| Test | What it proves |
| --- | --- |
| `test_health_endpoint_contract` | `/api/health` exact 200 body/headers; invalid Host 403 envelope |
| `test_login_session_logout_happy_path` | Login + cookie flags/principal, spoofed `tenant_id` ignored, session, logout revocation/clearing, idempotent logout with missing/invalid cookie, old cookie 401 |
| `test_full_pilot_data_journey_happy_path` | Every pilot read/write route happy path: manual reading, CSV import, sites, readings filter/limit, reading by id, runway, site + all CSV exports, audit actions/scoping/no secret leakage |
| `test_delete_site_readings_happy_path_and_repeat` | Scoped delete, cascade from lists/runway/exports, retained reading audit + `data_deletion`, repeat delete 404 without duplicate audit |
| `test_protected_route_auth_failure_matrix` | All 11 protected route-methods reject missing, invalid and shared-token cookies with 401; no writes occur |
| `test_login_failure_generic_and_lockout` | Wrong password and unknown email are identical generic 401 with no cookie; 5 failures lock account; locked-correct login stays generic 401 and records `login_locked` |
| `test_login_rate_limit_returns_429_contract` | 20 login requests allowed (401), 21st and 22nd return 429 envelope |
| `test_login_and_logout_input_validation` | 7 invalid login bodies return 400 envelope; logout rejects a non-JSON body, accepts empty JSON and bare-body POST (idempotent, clearing cookie, old session 401) — A28 P1-5 |
| `test_mutating_routes_host_origin_csrf_matrix` | 5 mutating routes × bad Host/Origin/CSRF variants return 403 envelope; GET Host refusal; no mutation/audit side effects |
| `test_cross_tenant_denial_and_tampering_matrix` | Foreign vs missing 404s indistinguishable except `request_id`; scoped sites/readings/export/audit; body tenant/actor spoof ignored; same-site delete only own tenant; tenant B data/audit/export unchanged |
| `test_manual_reading_and_read_query_validation` | 12 invalid manual bodies → 422; 5 bad limits → 422; 10 malformed/missing/overlong read paths → 404; store unchanged |
| `test_csv_import_validation_malformed_and_atomic` | 11 malformed header/row/duplicate/future/oversized-field/>500-row CSV cases → 422 atomic (0 stored); 2 wrong content types, invalid UTF-8 and empty body → 400; valid `application/csv` accepted exactly once |
| `test_delete_confirmation_validation` | 8 invalid confirmation bodies + body-less delete → 422 envelope; nothing deleted |
| `test_malformed_json_and_content_type_matrix` | 4 JSON routes × 8 malformed bodies = 32 exceptions → 400; 4 wrong content types and 2 non-optional empty JSON POST bodies (login, manual reading) → 400; no mutation/revocation (logout body optional, covered above) |
| `test_oversized_payloads_rejected` | 4 JSON routes with actual bodies > 32,768 bytes → 400 envelope; declared > 1,000,000-byte CSV → 400 envelope; actual > 1,000,000-byte CSV body drained so Python client receives the 400 envelope instead of BrokenPipeError (A28 P1-2); seeded reading remains |
| `test_readiness_probe_contract` | `/api/ready` 200 exact readiness keys/checks, no request_id field and no cookie; invalid Host 403 envelope; closing 503 readiness payload with matching request_id and no `error` key (A28 contract test for A14 P1-9) |
| `test_pilot_openapi_contract_covers_all_routes` | `docs/api/pilot-openapi.json` is valid JSON OpenAPI 3.1 covering exactly the 13 pilot route-methods + health/ready, every operation has summary/responses; body-optional logout and readiness schema documented (A28 P1-4) |
| `test_unknown_routes_and_wrong_methods` | 11 authenticated unknown route/wrong-method cases → 404 envelope; 3 unauthenticated cases → 401 auth-first envelope |
| `test_unsupported_methods_return_json_501` | `PUT`/`PATCH`/`OPTIONS` × 4 pilot/health paths = 12 JSON 501 envelopes with matching request IDs (still pins current non-standard behaviour; gap P1-1 open) |

### Exact dimension coverage

- **Happy paths:** all **13/13** pilot route-methods plus `/api/health` and `/api/ready`.
- **Authentication failures:** **11** protected route-methods × **3** identity
  classes (missing, invalid, shared-token cookie) = **33** `401` cases, plus
  login wrong/unknown credentials (generic `401`), 5-failure lockout and
  locked-correct `401`, 20-then-2 login rate-limit cases, and idempotent
  logout with missing/invalid session.
- **Same-origin / CSRF / Host failures:** **5** mutating routes × **6** bad
  header variants (Host, Origin, empty Origin, empty CSRF, wrong CSRF,
  non-ASCII CSRF) = **30** `403` cases, plus **2** GET Host `403` cases.
- **Cross-tenant denial:** **4** foreign-vs-missing selector pairs
  (reading id, runway site, site export, delete site) = **8** indistinguishable
  `404` responses (request IDs differ), tenant-scoped list/sites/export/audit
  checks, ignored spoofed body tenant/actor, and same-named site delete
  isolation with tenant B data/audit/export unchanged.
- **Validation failures:** **12** invalid manual reading bodies, **5** invalid
  `limit` values, **10** invalid/missing read paths, **11** malformed CSV
  cases, **2** wrong CSV content types + invalid UTF-8 + empty CSV, **8**
  invalid delete confirmation bodies + body-less delete, **7** invalid login
  bodies.
- **Malformed JSON/content type:** **4** JSON routes × **8** malformed bodies =
  **32** cases, **4** wrong-content-type cases, **2** non-optional empty JSON
  POST body cases (logout is body-optional and covered as a success case).
- **Oversized payloads:** **4** actual >32,768-byte JSON requests (login,
  logout, manual reading, delete) + **1** declared and **1** actual
  >1,000,000-byte CSV request (actual body drained, 400 envelope read).
- **Unknown route/method:** **11** authenticated wrong-route/wrong-method cases,
  **3** unauthenticated auth-first cases, **12** unsupported-method `501`
  cases.
- **Success/response purity:** all success envelopes are checked for absence of
  `request_id`; audit JSON is checked for absence of the test password, raw
  session token and password-hash prefix; all error assertions check matching
  `X-Request-ID`/`request_id`, JSON content type and no `Set-Cookie`.

**Not proven by these tests:** TLS/reverse-proxy behavior or HSTS on a real
HTTPS origin (existing header tests cover loopback/configured-origin logic
only); real Render/cloud config or live `ATLASIQ_PILOT_ONLY`; hosted load,
soak or multi-process SQLite contention; encrypted offsite backup/restore
(A14 proves local synthetic backup/restore separately); browser/UI rendering
(separate Node/portal suites); legal/privacy/source-rights gates; role-based
authorisation (not implemented, P1-6); machine token bootstrap or cursor
pagination (open, P1-4); that user-entered fuel data is accurate or that
runway output is a prediction.

---

## 3. Remaining backend gaps (A15/A28 historical snapshot; current P0 status in A198 section above)

Statuses below reflect repository state at A28 (`29e575222bc9f874d1f98ca5f43330703053c487`
rebased onto `0bf79ce`, with A14/A18/A19/A20/A21/A22/A23/A24/A26 evidence merged). **Superseded for current API-contract status by the A198 section above:** the current API-contract P0 list is **EMPTY**, and current OpenAPI coverage is **15 paths / 16 operations** (see A198 audit and tests cited there). The historical P0-1..P0-4 and P1 table below are retained as A15/A28 historical evidence; operational/founder items remain **NOT DONE / OPEN** and are not cleared by green contract tests.

### P0 — must be closed before a paying pilot uses real operational data

| ID | Gap | Honest status / evidence | Proposed lane |
| --- | --- | --- | --- |
| P0-1 | **Production deployment, TLS and live pilot-only configuration unverified.** No deployment was performed by A15/A28. The last documented live service is a paid Render instance, but its configured `ATLASIQ_PILOT_ONLY` value/behavior, HTTPS proxy/header passthrough and live route gating are unknown; the stdlib server speaks plain HTTP behind a reverse proxy. Previous atlasiqco.com TLS/hostname checks failed. | **Open / not verified.** A14 `ed122de` hardened local/cloud startup config validation and `/api/ready`; A26 `bb00081` rejects loopback Host/Origin in cloud HTTPS mode unless explicit local development; neither deploys or verifies live. `docs/pilot-deployment-checklist.md` is a checklist only; `docs/operations-runbook.md` records no deployment authorization. | Release/ops owner (Bianca + founder approval) with deployment lane; do not deploy from A28. |
| P0-2 | **Encrypted offsite backup + tested restore for all pilot state.** Cloud state spans `auth.sqlite3`, `pilot.sqlite3`, `mining.sqlite3` and JSON state/locks. No automated offsite backup, key/retention schedule, RPO/RTO or cloud restore rehearsal is evidenced. | **Partially addressed; still open for real data.** A14 `ed122de` added `corridor_lifeline/pilot_backup.py` (new): coherent local combined auth+pilot (+mining if present) backup/restore CLI using SQLite online backup API, integrity/hash checks, 0600 files, structural-only mode-0600 manifest (`encrypted: false`), refuses overwrite/tamper/missing DB; `tests/test_a14_pilot_backup.py` **3/3** and a disposable synthetic local backup→restore→`ops_check.py` healthy→isolated login/readings/audit drill recorded in A14 DONE. **Still open:** encryption at rest, automated offsite destination/keys/retention, measured RPO/RTO and cloud restore rehearsal. | Ops/founder for encrypted offsite storage/keys/retention + cloud restore rehearsal; local tested helper is not an offsite backup. |
| P0-3 | **Customer-data lifecycle, retention and privacy gates.** Only one site's readings can be deleted per tenant; there is no tenant/user/account closure, no retention/offboarding job/policy, and deleted reading snapshots remain in append-only audit rows (disclosed). No application-level encryption at rest/field-level protection, data-residency decision, processor/model-access/legal review, or audit tamper-evidence/log shipping. | **Open.** Disclosed in `docs/pilot-api-wiring.md` and `CONTINUATION-ACCEPTANCE.md`; not implemented by A15/A28. (A21 P2-8 audit tamper-evidence/rejected-write/retention is in the separate A27 claimed lane, not verified at this head.) | Backend lifecycle lane + Bianca/founder/legal; do not enter real customer data until accepted. |
| P0-4 | **Release security and operations evidence.** No live uptime/error/cost/backup alerts or log shipping are configured (runbooks are prepared only); no independent production security acceptance recorded; dependency vulnerability audit (`pip-audit`/OSV) and base-image digest pin remain open because no network/package-install approval was given. Deploy Dockerfiles/Makefile still install `requirements-platform.lock`, not A19's new `requirements.txt`/`requirements-dev.txt`. | **Partially addressed; still open.** A14 `ed122de` added read-only `/api/ready` (SQLite required-table checks), graceful local shutdown/timeouts, 15s body-read deadline and protocol-error/log hardening; A18 `87f0600` full-history secret scan (0 actual secrets) + dependency audit; A19 `b21ad86` declarations + A22 `6d562c2` drift guard; A21 `651b1c3` independent review (no P0, 1 P1, 9 P2); A23 `7e98a3d` log-route redaction; A24 `b18e90a` Unicode-prefix CSV formula defence; A26 `bb00081` cloud loopback Host/Origin policy; A28 `29e5752` bounded body drain/logout/OpenAPI (see P1s). **Still open:** live alerts/log shipping, CVE/pip-audit/base-image digest, deploy-lock reconciliation decision, A27 residual P2s (claimed, not verified at this head), independent production security acceptance and live verification. | Security/release reviewer + ops + founder approval for tooling/network and deploy-lock decision. |

### P1 — close during first pilot or before scaling / broader integration

Note: **P1-3 (header-only CSV returned `201 imported:0`) was fixed by A13**
(`2f8b45f0c2035f9cfce47c3940fbbff6477f7629`) before A15's final rebase:
header-only CSV now rejects atomically with `422` (covered by
`tests/test_ingestion_runway_integrity.py`) and is **closed**. The status of
the remaining P1 gaps at A28 is:

| ID | Gap | Honest status / evidence | Proposed lane |
| --- | --- | --- | --- |
| P1-1 | **HTTP method semantics are non-standard.** `PUT`/`PATCH`/`OPTIONS` return `501 {"error":"Method not allowed"}` without an `Allow` header; `HEAD` returns 501 with no client-visible JSON body. `tests/test_backend_contract.py::test_unsupported_methods_return_json_501` and `tests/test_security_headers_logging.py` pin 501 today. | **Open; unchanged by A28.** A27 has claimed the remaining A21 P2 hardening including unsupported-method gate ordering; A28 deliberately did not alter 501/Allow to avoid overlapping that active lane. | A15/A27 follow-up coordinating 405/Allow/HEAD semantics, security-header tests and docs. |
| P1-2 | **Very large actual bodies can fail before the JSON error is read.** The server previously rejected on declared `Content-Length` before draining; an actual 1,000,001-byte CSV upload through a standard Python client hit client-side `BrokenPipeError` instead of reading the 400. | **FIXED by A28** (`29e575222bc9f874d1f98ca5f43330703053c487`). `mining_server.py` now drains rejected bodies up to 2,000,000 bytes under a short bounded deadline before replying (CSV/JSON POST and DELETE); actual >1,000,000-byte CSV returns the 400 JSON envelope to a Python client with nothing imported, covered by `test_oversized_payloads_rejected`. Honest limit: declared bodies larger than the drain cap still close the connection rather than reading/draining the whole body; no 413 semantics added. | Closed for the observed 1 MB CSV case; residual huge-body close semantics documented. |
| P1-3 | Header-only CSV returned `201 imported:0`. | **FIXED by A13** (`2f8b45f0c2035f9cfce47c3940fbbff6477f7629`); atomically rejects with `422`, covered in `tests/test_ingestion_runway_integrity.py`. | Closed (recorded by A28 with commit evidence). |
| P1-4 | **Pilot API absent from OpenAPI and lacks machine-client bootstrap/pagination.** `docs/api/openapi.json` (generated legacy typed demo API) has 0 `/api/pilot` paths; `X-AtlasIQ-Token` is only embedded in `/pilot` HTML (no JSON bootstrap), so non-browser clients must scrape it; readings have `limit` but no cursor/offset, and audit limits are fixed. | **Partially FIXED by A28** (`29e575222bc9f874d1f98ca5f43330703053c487`): new hand-maintained OpenAPI 3.1 contract `docs/api/pilot-openapi.json` covers 13 pilot route-methods + `/api/health` + `/api/ready` (14 paths / 15 operations, schemas, auth/CSRF/error envelopes, documented readiness-503 exception and open gaps), checked by `test_pilot_openapi_contract_covers_all_routes`. **Still open:** `docs/api/openapi.json` remains the generated legacy typed-API document only; no JSON CSRF token-bootstrap route; no cursor/offset pagination; audit limits remain fixed. | API/CLI lane for token bootstrap and pagination if needed; pilot OpenAPI contract is now discoverable. |
| P1-5 | **Logout required a JSON object body.** A valid logout with `{}` and `application/json` worked, but body-less/bare POST returned 400 even though docs call logout body-optional/idempotent. | **FIXED by A28** (`29e575222bc9f874d1f98ca5f43330703053c487`). `POST /api/pilot/logout` now accepts a bare/empty POST and clears the cookie/revokes the session idempotently while retaining the Host/Origin/CSRF gate, rejecting non-JSON/oversized/malformed supplied bodies with 400 and storage failure with 503; covered by updated `test_login_and_logout_input_validation` (empty JSON and bare POST both 200 `signed_out`, old session 401). | Closed; existing browser client `{}` body remains compatible. |
| P1-6 | **Role enforcement is absent.** `users.role` is `admin`/`member`, but every pilot route gives both roles identical tenant access; a `member` can export/audit and `DELETE` all site readings. | **Open / documented.** `docs/pilot-api-wiring.md` states both roles have the same access; requires a founder role-policy decision (no policy invented by A28). | Auth/tenant lane with founder decision on role policy; add route tests. |
| P1-7 | **Ingestion is manual/CSV only with coarse correction semantics.** No reading edit/correction, no bulk/tenant delete, no unit conversion; deleting a mistaken site removes all readings for that site only. User-entered values are unverified by design. | **Exact duplicate CSV re-imports FIXED by A49** (`tests/test_csv_reimport_idempotency.py`): `POST /api/pilot/readings/import` now skips exact duplicates already stored for the same tenant/site/UTC instant/values, reports them in additive `duplicates` (`row,site_id,measured_at,existing_reading_id`), never double-counts them, keeps cross-tenant isolation unchanged, leaves runway unchanged, and writes one `csv_import_duplicates_skipped` summary audit row when any are skipped; genuinely different rows at the same timestamp still import per existing rules and in-file duplicate site_id+measured_at rows remain 422 row errors. A13 fixed runway unknown-result/export/record-count/header-only-CSV/Unicode-export integrity. **Still open product decisions:** reading edit/correction, bulk/tenant delete, unit conversion and any UI/review workflow for non-identical corrections. | Ingestion/data-lifecycle lane after first-pilot feedback; keep synthetic tests; frontend UI parked for Codex. |
| P1-8 | **Rate limiting and abuse controls are minimal.** Only pilot login (in-process 20/min/IP) and legacy demo routes have limiters; login lockout can be abused to deny a known account; no per-tenant or per-route limits on readings/import/export/audit/delete; in-memory limits/sessions reset on restart; no edge/WAF/alerting evidenced. | **Open; unchanged by A28.** A27 has claimed A21 P2-5 (per-tenant quotas/rate limits and missing-reading audit spam) and P2-6 (login limiter/PBKDF2); not verified at this head. | A27 lane + deployment/edge ops. |
| P1-9 | **Single-process reliability and readiness.** SQLite single-writer stores + JSON state + in-process sessions/rate limits cannot safely run multiple replicas; hosted 512 MB load/soak is untested (A9 local loopback only). | **Partially addressed; still open for hosted/multi-process.** A14 `ed122de` added read-only `/api/ready` (required-table checks, 200/503, no writes/paths/provider calls), cooperative local SIGTERM/SIGINT shutdown/idempotent close, 15s body-read deadline/408, fixed protocol errors and structured-log hardening; `tests/test_a14_server_operability.py` **17/17**, local load harness 408 req/0 errors recorded in A14 DONE. A28 added contract test `test_readiness_probe_contract` and documented the readiness 503 schema. **Still open:** hosted load/soak, multi-process SQLite contention, worker/disk/freshness readiness beyond required SQLite tables, deployed-revision verification. | A14/ops follow-up; first pilot remains single-instance with documented limits. |
| P1-10 | **Account lifecycle operations are CLI/manual only.** Provisioning uses `pilot_admin create-tenant/create-user` with hidden password prompts; no password change/reset, user disable/delete, tenant delete, session listing/revoke-all or admin UI/API. Acceptable for a small manually onboarded first pilot only with an operator procedure. | **Open / documented.** `docs/pilot-api-wiring.md` “Account provisioning CLI”; no admin console/pilot-admin gate. | Auth/lifecycle lane + ops procedure; frontend/admin UI deferred to Codex lane if approved. |

---

## 4. Exact checklist to onboard a first paying pilot (backend side)

Do these in order; check off only with recorded evidence. P0 gaps above must
be closed or explicitly risk-accepted by the founder before real customer
operational data is entered. Do not paste passwords, cookies, tokens, customer
values or provider keys into tickets, chat, docs or shell history. Operator
commands and failure actions are detailed separately in
[../pilot-onboarding-backend-checklist.md](../pilot-onboarding-backend-checklist.md)
(A16), and the founder-only decisions are consolidated in
[founder-gates.md](founder-gates.md) (A17); this section is the backend
release/contract gate sequence that ties them to the A15 evidence.

### A. Approval and data-handling gates (before any real pilot data)

- [ ] Founder approval recorded for the pilot scope, first tenant name/sites,
  pricing/invoice path and the exact deployment change window (this doc does
  not grant approval).
- [ ] Pilot agreement, terms/privacy review, support contact and evaluation
  method agreed; customer data ownership/export and retention/deletion/
  offboarding policy written and accepted (P0-3).
- [ ] Data residency/hosting/backup location and processor/model-access rules
  agreed; keep paid AI disabled for the pilot unless separately approved.
- [ ] Confirm no real customer operational data enters the current demo,
  synthetic fixtures, repo files or tickets; use synthetic data for smoke tests.

### B. Release, verification and provisioning (backend)

- [ ] Fetch approved `main`; verify commit SHA/tree (`git rev-parse HEAD`,
  `git rev-parse 'HEAD^{tree}'`) and record it; confirm no untracked/private
  drafts are included.
- [ ] Run the full Python suite with empty provider keys and Node on PATH:
  `python -m unittest discover -s tests` — require **0 failures/errors** (A28
  tree: **705 OK, skipped=1** in 100.188s; note sparse checkouts may lack the
  tracked `research/sissingue-acquisition/daily_rainfall_regional.csv` fixture);
  run `tests.test_backend_contract` explicitly (currently **19/19**) and, if any
  frontend file changed, `node --test tests/frontend-*.test.cjs`.
- [ ] Run `scripts/export_openapi.py --check` if typed demo API code changed
  (the pilot OpenAPI contract in `docs/api/pilot-openapi.json` is separate and
  cover-checked by `tests.test_backend_contract`); run `git diff --check`,
  `py_compile` and JS syntax checks as applicable; confirm no secret patterns
  in the diff/artifacts.
- [ ] Close P0-4 tooling items with approval: dependency vulnerability scan
  (`pip-audit`) and pinned base-image digest, or record an explicit founder
  risk acceptance with expiry.
- [ ] Confirm one service instance with the documented Render blueprint shape
  (or equivalent): persistent disk mounted at the data directory, `autoDeploy`
  off, one replica, TLS/reverse proxy terminating HTTPS.
- [ ] Environment values set in the secret manager (never in repo/logs):
  `ATLASIQ_PILOT_ONLY=true` (exact lowercase; invalid/missing fails closed),
  exact HTTPS `ATLASIQ_PUBLIC_ORIGIN=https://<pilot-host>` (no trailing slash),
  `ATLASIQ_ACCESS_TOKEN` ≥32 random chars, `ATLASIQ_DATA_DIR` on persistent
  storage, `ATLASIQ_CLOUD_AUTO_AI=false`; leave `OPENAI_API_KEY`/`OPENAI_MODEL`
  unset unless a separately approved paid-AI pilot is in scope; set
  `ATLASIQ_CLOUD_DAILY_ATTEMPTS` within 1–24 only if auto-AI is approved.
- [ ] Confirm data directory permissions/ownership and one HTTP owner per data
  directory; no second process/workflow worker against the same directory.
- [ ] Provision the pilot tenant and user on the server host with the same
  data dir:
  `python -m corridor_lifeline.pilot_admin create-tenant --name "<Operator>"`
  then
  `python -m corridor_lifeline.pilot_admin create-user --tenant-id <ten_id>
  --email <user@example.com> --role <admin|member>`.
  Enter the ≥12-character password at the hidden prompt, never as an argument;
  deliver credentials through an approved secure channel; record no password
  in audit/tickets. Provision a second synthetic tenant for isolation smoke
  only if needed, then remove/disable per policy.

### C. Post-deploy backend smoke (exact HTTPS origin; synthetic test data only)

- [ ] `GET /api/health` → `200` exact JSON `{service,status:"ok",mode:"synthetic"}`
  with expected security headers; foreign `Host` → `403` JSON error shape.
  `GET /api/ready` → `200` `{service:"AtlasIQ",status:"ready",mode:"pilot",
  checks:{auth_store:"ok",pilot_store:"ok",ledger:"not_checked"}}` (A14), and
  returns `503` while closing or if a required store table is missing.
- [ ] `GET /pilot` (and `/` if used) → `200` pilot login shell; static pilot
  assets load; `GET /api/pilot/session` without cookie → `401` JSON envelope
  with matching `X-Request-ID`/`request_id`.
- [ ] Legacy surfaces are blocked pilot-only with `404 {"error":"Not found"}`
  for GET and POST, regardless of shared/pilot cookies: `/office/`,
  `/api/mining/demo`, `/api/v1/sites`, `/api/v1/health/ready`, workflow SSE,
  `/api/historical-replays`, replay pages and replay asset prefixes, and shared
  `POST /api/login`. Verify via the exact steps in
  [../pilot-deployment-checklist.md](../pilot-deployment-checklist.md).
- [ ] Browser/pilot integration login from the exact origin: obtain the
  same-origin `X-AtlasIQ-Token` from the served page, POST `/api/pilot/login`
  with `Origin` and JSON credentials, verify `200` principal and cookie flags
  `HttpOnly; SameSite=Strict; Path=/; Max-Age=43200; Secure`; `GET
  /api/pilot/session` → `200`; `POST /api/pilot/logout` with `{}` (or a
  body-less POST since A28) → `200` clearing cookie and old cookie → `401`.
- [ ] Using synthetic non-customer readings, exercise the full contract:
  `POST /api/pilot/readings` `201`; `POST /api/pilot/readings/import` valid CSV
  `201`; `GET /api/pilot/sites`, `/readings`, `/readings/{id}`,
  `/sites/{site}/runway`, `/sites/{site}/export.csv`, `/export.csv`, `/audit`
  all `200` with tenant-scoped data and expected audit actions.
- [ ] Negative smoke on the live origin: malformed JSON → `400` stable shape;
  invalid reading → `422` with `errors`; bad CSV row → `422` atomic `imported:0`;
  invalid delete confirmation → `422` and no deletion; second synthetic tenant
  reading/site/export/delete lookups → indistinguishable `404`; cross-origin or
  missing CSRF mutation → `403`; unknown pilot route with session → `404`;
  declared oversized JSON/CSV → `400`; capture status codes and JSON shapes
  (not secrets/customer values) as evidence.
- [ ] Confirm error JSON `X-Request-ID` matches `request_id`, security headers
  are present, HSTS appears only on the HTTPS configured origin, and stderr
  structured logs contain only `request_id`/route/status/error_class (no
  emails/cookies/tokens/bodies). Do not enable paid AI or external provider
  calls during smoke.

### D. Backups, monitoring, rollback and pilot-day operations

- [ ] P0-2 closed: encrypted offsite backup schedule configured for the full
  cloud state (`auth.sqlite3`, `pilot.sqlite3`, `mining.sqlite3`, JSON state/
  locks) with keys/access/retention/alerts, measured RPO/RTO, and a **restore
  rehearsal** from an isolated copy verified before go-live; record receipts
  and never claim the local repository bundle is a backup.
- [ ] Monitoring/alerts confirmed live: external uptime probe on exact HTTPS
  `/api/health` without tokens, Render deploy/instance notices, disk/backup
  alerts, cost/provider limits and login-lockout/audit review procedure;
  operations runbook contact placeholders filled
  ([../ops-monitoring-runbook.md](../ops-monitoring-runbook.md),
  [../operations-runbook.md](../operations-runbook.md)).
- [ ] Rollback plan rehearsed/recorded: previous known-good deployment ID plus
  compatible tested backup; stop runtime before restore; never delete the disk
  to roll back; note older revisions may ignore `ATLASIQ_PILOT_ONLY`.
- [ ] Legal/privacy/source-rights gates tracked outside backend code are signed
  off (website TLS/terms/privacy, source permissions, claims review); this is
  not a backend test pass.

### E. First-pilot operating notes to give the customer/integration owner

- [ ] Canonical units only: litres, litres/hour, ISO-8601 timestamps with
  timezone, `delivery_confirmed` yes/no; one template header; at most 500 data
  rows and 1 MB per CSV; observations >5 minutes in the future are rejected.
- [ ] Manual/CSV data is user-entered and unverified; runway is deterministic
  arithmetic from stated assumptions with `stale`/`future_clock_skew`/`as_of`
  visible — not a prediction or dispatch instruction.
- [ ] Re-uploading a CSV creates new readings (no cross-upload dedupe yet);
  site deletion removes all readings for that site in the tenant and retains
  prior audit snapshots (disclose per policy).
- [ ] Mutating requests need the same-origin token and JSON body; logout accepts
  a body-less POST or `{}` (existing browser client still sends `{}`); keep
  pilot credentials and cookies out of logs/tickets and rotate credentials
  through the operator if exposure is suspected.

---

## 5. Handoff

- **Files added/changed by A15:** `tests/test_backend_contract.py` (new, 17
  tests), `docs/agent-team/backend-commercial-readiness.md` (this document),
  and a minimal 4-line pilot-specific JSON 400 wording fix in
  `corridor_lifeline/mining_server.py` (shared backend file, disclosed in
  DONE). No frontend/UI/styles/templates, no deployment/DNS/secrets/spend/
  signup/provider calls/buyer contact/package installs. The rebased A15
  code/test commit is `684a100` (full-suite tests run on identical code/test
  tree `5b1a46c`; A22 added 4 tests after it, all pass).
- **Files added/changed by A28 (reconciliation):** `corridor_lifeline/mining_server.py`
  (narrow P1-2 bounded `discard_body`/drain and P1-5 body-optional logout;
  shared file, disclosed against A27's claimed lane), `tests/test_backend_contract.py`
  (now 19 tests: updated logout/oversize assertions + `test_readiness_probe_contract`
  + `test_pilot_openapi_contract_covers_all_routes`), new `docs/api/pilot-openapi.json`,
  and this document; plus required `AGENT-COMMS.md`/`TASK-BOARD.md`. A28 feature
  commit is `29e575222bc9f874d1f98ca5f43330703053c487`; final pushed-tree counts/SHA
  are in [AGENT-COMMS.md](AGENT-COMMS.md) A28 DONE. No frontend/UI/styles/templates,
  deployment/DNS/secrets/spend/signups/provider calls/package installs or buyer
  contact; synthetic local data only.
- **Next owner:** Bianca/lead verifies on GitHub; P0-1..P0-4 go to release/ops +
  founder/legal as listed (P0-2 local helper done, encrypted offsite/cloud restore
  open; P0-4 partial evidence mapped above); P1-6/P1-10 need founder/product
  decisions; P1-7 exact duplicate CSV re-imports are fixed by A49 while
  edit/correction/bulk-delete/unit-conversion remain product decisions;
  P1-1/P1-8 overlap A27's claimed lane; P1-4 bootstrap/pagination and
  P1-9 hosted load remain open. Green tests here do not close
  `CONTINUATION-ACCEPTANCE.md` gates or authorise real customer data.
