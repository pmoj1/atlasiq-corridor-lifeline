# AtlasIQ backend commercial readiness — pilot API contract verification (A15)

**Status:** local backend contract verification completed 19 December 2026
(A15). Synthetic local data only; no deployment, DNS, secret, spend, signup,
provider-call, package-install or buyer-contact action was performed. This is
not a production-readiness, security or compliance certificate. Commercial
and customer-data release gates remain governed by
[CONTINUATION-ACCEPTANCE.md](CONTINUATION-ACCEPTANCE.md).

**What this covers:** every `/api/pilot/*` route in the current backend,
plus the public `/api/health` route a pilot integration checks first. The
frontend/UI is out of scope for A15 and was not modified beyond the backend
JSON error-message fix noted below.

## Verification at a glance

| Check | Exact result |
| --- | --- |
| New backend contract tests (`tests/test_backend_contract.py`) | **17 tests pass, 0 failed, 0 errors, 0 skipped** (9.826s on final tree); combined with A22's 4 dependency tests on the final tree: **21/21 pass** (10.660s) |
| Full Python suite on the rebased A15 code/test tree (`unittest discover -s tests`, Node on PATH, empty provider env, clean pre-docs run commit `5b1a46c`; final rebased feature commit `684a100` adds only A22's 4-test `tests/test_dependency_declaration.py` on top of identical A15/A10/A12/A13 code/tests plus A19 requirements/A20/A21/A22 claim docs) | **667 tests ran: 666 passed, 1 failed, 0 skipped** — the sole failure is the pre-existing timing-sensitive `tests/test_mining_build_context.py::test_filtered_sources_import_and_cli_starts_without_private_keys_or_network` (subprocess startup exceeded its 8s deadline under concurrent-lane CPU/IO load); isolated rerun of `tests.test_mining_build_context` passed **3/3**. Counts: 604 pre-existing + A10 CLI 12 + A12 auth hardening 9 + A13 ingestion/runway 25 + A15 17; final tree discovery adds A22 4 tests (**4/4 pass**, combined A15+A22 21/21) = **671 total** |
| Existing Node frontend suite (regression only; no frontend files changed) | **88 pass, 0 fail, 0 skipped** |
| Pilot API route-methods covered | **13/13** plus `/api/health` |
| Small backend contract fix made | **1**: pilot malformed/oversized JSON 400 responses now use a pilot-specific message instead of demo/assessment wording (`corridor_lifeline/mining_server.py`, 4-line conditional) |
| Deployment / live TLS / live `ATLASIQ_PILOT_ONLY` verified | **No** — no deployment is authorised or performed by this lane |

Commands used:

```sh
env PYTHONDONTWRITEBYTECODE=1 OPENAI_API_KEY='' OPENAI_MODEL='' \
  "<project-python>" -m unittest tests.test_backend_contract -v
env PATH="<node-bin>:$PATH" PYTHONDONTWRITEBYTECODE=1 \
  OPENAI_API_KEY='' OPENAI_MODEL='' \
  "<project-python>" -m unittest discover -s tests
```

The full-suite run on the clean committed tree (`5b1a46c`) covered 667 tests:
604 pre-existing + A10 CLI 12 + A12 auth-hardening 9 + A13 ingestion/runway 25 +
A15 contract 17. **666 passed and 1 failed**: the only failure was the
pre-existing timing-sensitive `tests/test_mining_build_context.py` startup test
(its 8s subprocess deadline expired while several other lanes were running
heavy suites concurrently; the same failure occurred on both full-suite runs
under load). An isolated rerun of `tests.test_mining_build_context` passed
**3/3**; an earlier clean-worktree full run on the pre-A13 tree (`26cc432`)
passed **642 tests OK, 0 skipped**. All 17 A15 contract tests pass on the final
rebased tree. The final rebased A15 feature commit is `684a100`; A22 then added
the 4-test `tests/test_dependency_declaration.py` (all 4 pass; combined with
A15: 21/21 pass), so final-tree discovery is **671 tests** (667 + 4), with the
A22 delta and A19 requirements/A20/A21/A22 claim docs not touching any A15/A10/
A12/A13 code or test. Running in the shared working copy also picks up untracked
files from other lanes, so the final pushed-tree counts are recorded in the A15
DONE entry in [AGENT-COMMS.md](AGENT-COMMS.md). A12 landed before this rebased
verification (0600 pilot/auth DB file modes and normalized error-log route
templates; its 9 tests pass) and A13 landed before the final rebase (runway
unknown-result handling, CSV record-counting/export integrity and header-only
CSV rejection; its 25 tests pass); neither changed the pilot route contract
asserted here
except that A13 closed the header-only-CSV gap noted below.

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
| 2 | `POST /api/pilot/logout` | Host + same-origin + CSRF; bounded JSON object body `{}` (idempotent when no valid session) | `200` `{status:"signed_out"}` + clearing cookie (`Max-Age=0`); revokes valid server-side session | `400` malformed/missing/wrong-type JSON body; `403` Host/Origin/CSRF; `503` storage failure during revocation (no false success) |
| 3 | `GET /api/pilot/session` | Host + valid pilot session | `200` `{principal}` | `401` missing/invalid/expired/shared cookie; `403` Host |
| 4 | `GET /api/pilot/sites` | Host + valid pilot session | `200` `{items:[{site_id,reading_count,latest_measured_at,latest_imported_at}],count}` scoped to session tenant | `401`; `403` Host |
| 5 | `GET /api/pilot/readings?site_id=&limit=` | Host + valid pilot session; `limit` integer 1–500 (default 100); `site_id` ≤128 chars, no control chars | `200` `{items:[...],count}` ordered by canonical UTC `measured_at` descending, scoped to tenant | `401`; `403` Host; `422` invalid limit; `404` overlong/control `site_id` (`Site not found`) |
| 6 | `GET /api/pilot/readings/{reading_id}` | Host + valid pilot session; id ≤128 chars, no `/` | `200` own-tenant reading record | `401`; `403` Host; `404` missing, foreign-tenant or malformed id (`Reading not found`) |
| 7 | `POST /api/pilot/readings` | Host + same-origin + CSRF; pilot session; JSON single reading object ≤ 32,768 bytes; session-derived tenant/actor | `201` `{reading:{...id,tenant_id,imported_at,actor,source:"manual",runway},audit}` | `400` malformed JSON / non-object / duplicate keys / non-finite / oversized / wrong content type; `401`; `403`; `422` `{error:"Reading validation failed",errors:[...]}` including future > 5 min |
| 8 | `POST /api/pilot/readings/import` | Host + same-origin + CSRF; pilot session; raw UTF-8 CSV (`text/csv` or `application/csv`) ≤ 1,000,000 bytes, ≤ 500 data rows, AtlasIQ template header | `201` `{imported,sites,readings,row_errors:[]}`; all rows atomic in one transaction | `400` wrong content type / invalid UTF-8 / empty or oversized declared body / malformed request; `401`; `403`; `422` `{error:"CSV contains row errors; no rows imported",row_errors:[{row,errors}],imported:0}` (nothing stored); `503` storage unavailable |
| 9 | `GET /api/pilot/sites/{site_id}/runway` | Host + valid pilot session; site id ≤128 chars | `200` latest own-tenant reading for site with `{site_id,tenant_id,reading_id,measured_at,imported_at,measured_by,source,stale,future_clock_skew,as_of,runway}` | `401`; `403` Host; `404` no reading or foreign-tenant site (`No ingested readings for this site`) |
| 10 | `GET /api/pilot/sites/{site_id}/export.csv` | Host + valid pilot session | `200` `text/csv; charset=utf-8`, `Content-Disposition: attachment; filename="atlasiq-<safe-site>-readings.csv"`; writes `data_export` audit | `401`; `403` Host; `404` no own-tenant readings (`No ingested readings found for export`) |
| 11 | `GET /api/pilot/export.csv` | Host + valid pilot session | `200` all own-tenant readings as template CSV, `atlasiq-all-sites-readings.csv`; writes `data_export_all` audit | `401`; `403` Host; `404` no own-tenant readings (`No ingested readings found for export`) |
| 12 | `GET /api/pilot/audit` | Host + valid pilot session | `200` `{items:[pilot audit rows newest first],auth_entries:[tenant auth audit rows]}`, tenant-scoped; no passwords/raw tokens | `401`; `403` Host |
| 13 | `DELETE /api/pilot/sites/{site_id}/readings` | Host + same-origin + CSRF; pilot session; bounded JSON body `{"confirm":"<exact site_id>"}` ≤ 32,768 bytes | `200` `{status:"deleted",site_id,deleted_count}` in one transaction with `data_deletion` audit row | `400` malformed/duplicate/non-object/wrong content-type/oversized body; `401`; `403` Host/Origin/CSRF; `422` `{error:"Deletion confirmation required",detail}`; `404` missing/foreign/already deleted (`No ingested readings for this site`, indistinguishable); `503` storage failure with rollback |

### Supporting public route

| Method and path | Success | Errors |
| --- | --- | --- |
| `GET /api/health` | `200` exact JSON `{service:"AtlasIQ mining demo",status:"ok",mode:"synthetic"}`; no cookie; no `request_id` in success body | `403` Host not allowed; unsupported methods `501` |

### Error envelope and global route/method behavior

Every JSON error response (`status >= 400`) is `application/json`, includes a
non-empty string `error`, includes `request_id` matching the response
`X-Request-ID` header (32 lowercase hex), and includes no `Set-Cookie` header.
Success bodies never contain a `request_id` field (the header is still sent).
Stable shapes:

| Error class | Status | Exact payload keys beyond `request_id` |
| --- | --- | --- |
| Generic / auth / origin / not-found | `400`, `401`, `403`, `404`, `429`, `503` | `{error}` |
| Reading validation | `422` | `{error, errors}` (`errors` is a non-empty list of strings) |
| CSV row validation | `422` | `{error, row_errors, imported:0}`; each row error is `{row:int, errors:[str,...]}` |
| Delete confirmation | `422` | `{error, detail}` (`detail` mentions `confirm`) |
| Unsupported method | `501` | `{error:"Method not allowed"}` |

- Unknown path under `/api/pilot/*` with a valid session → `404` `{error:"Not found"}`; without a session → `401` auth error before route matching. `GET /api/pilot/readings/<anything>` that is not a stored id resolves as a reading lookup → `404` `{error:"Reading not found"}` (including `/readings/import` and trailing slash).
- Wrong known method (e.g. `GET /api/pilot/login`, `POST /api/pilot/sites`, `DELETE /api/pilot/readings`) → `404` `{error:"Not found"}` (with session).
- `PUT`, `PATCH`, `OPTIONS` on pilot or health paths → `501` `{error:"Method not allowed"}` JSON (non-standard HTTP semantics; see gap P1-1). `HEAD` also hits the 501 path but HTTP clients receive no body by HEAD semantics.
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

## 2. What is proven by tests (exact counts)

`tests/test_backend_contract.py` is a standalone loopback-server contract
suite (temporary synthetic SQLite databases and accounts per test; no external
calls). All 17 tests pass. Every error assertion goes through a helper that
checks the status, JSON content type, non-empty `error`, `request_id` matching
the `X-Request-ID` header, exact key set where specified, and absence of
`Set-Cookie` on errors.

### Test methods (17/17 pass)

| Test | What it proves |
| --- | --- |
| `test_health_endpoint_contract` | `/api/health` exact 200 body/headers; invalid Host 403 envelope |
| `test_login_session_logout_happy_path` | Login + cookie flags/principal, spoofed `tenant_id` ignored, session, logout revocation/clearing, idempotent logout with missing/invalid cookie, old cookie 401 |
| `test_full_pilot_data_journey_happy_path` | Every pilot read/write route happy path: manual reading, CSV import, sites, readings filter/limit, reading by id, runway, site + all CSV exports, audit actions/scoping/no secret leakage |
| `test_delete_site_readings_happy_path_and_repeat` | Scoped delete, cascade from lists/runway/exports, retained reading audit + `data_deletion`, repeat delete 404 without duplicate audit |
| `test_protected_route_auth_failure_matrix` | All 11 protected route-methods reject missing, invalid and shared-token cookies with 401; no writes occur |
| `test_login_failure_generic_and_lockout` | Wrong password and unknown email are identical generic 401 with no cookie; 5 failures lock account; locked-correct login stays generic 401 and records `login_locked` |
| `test_login_rate_limit_returns_429_contract` | 20 login requests allowed (401), 21st and 22nd return 429 envelope |
| `test_login_and_logout_input_validation` | 7 invalid login bodies return 400 envelope; logout rejects wrong content type and empty JSON body with 400 envelope |
| `test_mutating_routes_host_origin_csrf_matrix` | 5 mutating routes × bad Host/Origin/CSRF variants return 403 envelope; GET Host refusal; no mutation/audit side effects |
| `test_cross_tenant_denial_and_tampering_matrix` | Foreign vs missing 404s indistinguishable except `request_id`; scoped sites/readings/export/audit; body tenant/actor spoof ignored; same-site delete only own tenant; tenant B data/audit/export unchanged |
| `test_manual_reading_and_read_query_validation` | 12 invalid manual bodies → 422; 5 bad limits → 422; 10 malformed/missing/overlong read paths → 404; store unchanged |
| `test_csv_import_validation_malformed_and_atomic` | 11 malformed header/row/duplicate/future/oversized-field/>500-row CSV cases → 422 atomic (0 stored); 2 wrong content types, invalid UTF-8 and empty body → 400; valid `application/csv` accepted exactly once |
| `test_delete_confirmation_validation` | 8 invalid confirmation bodies + body-less delete → 422 envelope; nothing deleted |
| `test_malformed_json_and_content_type_matrix` | 4 JSON routes × 8 malformed bodies = 32 exceptions → 400; 4 wrong content types and 3 empty JSON POST bodies → 400; no mutation/revocation |
| `test_oversized_payloads_rejected` | 4 JSON routes with actual bodies > 32,768 bytes → 400 envelope; declared > 1,000,000-byte CSV → 400 envelope; seeded reading remains |
| `test_unknown_routes_and_wrong_methods` | 11 authenticated unknown route/wrong-method cases → 404 envelope; 3 unauthenticated cases → 401 auth-first envelope |
| `test_unsupported_methods_return_json_501` | `PUT`/`PATCH`/`OPTIONS` × 4 pilot/health paths = 12 JSON 501 envelopes with matching request IDs |

### Exact dimension coverage

- **Happy paths:** all **13/13** pilot route-methods plus `/api/health`.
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
  **32** cases, **4** wrong-content-type cases, **3** empty JSON POST body
  cases.
- **Oversized payloads:** **4** actual >32,768-byte JSON requests (login,
  logout, manual reading, delete) + **1** declared >1,000,000-byte CSV request.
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
soak or multi-process SQLite contention; backup/restore; browser/UI rendering
(separate Node/portal suites); legal/privacy/source-rights gates; that
user-entered fuel data is accurate or that runway output is a prediction.

---

## 3. Remaining backend gaps (ranked, honest status at this head)

Statuses reflect this repository state only. No gap below is closed by green
contract tests.

### P0 — must be closed before a paying pilot uses real operational data

| ID | Gap | Honest status / evidence | Proposed lane |
| --- | --- | --- | --- |
| P0-1 | **Production deployment, TLS and live pilot-only configuration unverified.** No deployment was performed by this lane. The last documented live service is a paid Render instance, but its configured `ATLASIQ_PILOT_ONLY` value/behavior, HTTPS proxy/header passthrough and live route gating are unknown; the stdlib server itself speaks plain HTTP behind a reverse proxy. Previous atlasiqco.com TLS/hostname checks failed. | **Open / not verified.** `docs/pilot-deployment-checklist.md` is a checklist only; `docs/operations-runbook.md` records no deployment authorization. | Release/ops owner (Bianca + founder approval) with deployment lane; do not deploy from A15. |
| P0-2 | **Encrypted offsite backup + tested restore for all pilot state.** Cloud state spans `auth.sqlite3`, `pilot.sqlite3`, `mining.sqlite3` and JSON state/locks. Current local helper is a single-file unencrypted backup (`encrypted:false`); no automated offsite backup, key/retention schedule, RPO/RTO or cloud restore rehearsal is evidenced. A14 has claimed a reliability/backup lane but its work is not verified at this head. | **Open / not verified.** `docs/ops-monitoring-runbook.md` and `docs/operations-runbook.md` document procedures and the gap; `tests/test_sqlite_backup.py` tests local SQLite helper only. | A14 reliability/operability lane + ops/founder for storage/keys/retention. |
| P0-3 | **Customer-data lifecycle, retention and privacy gates.** Only one site's readings can be deleted per tenant; there is no tenant/user/account closure, no retention/offboarding job/policy, and deleted reading snapshots remain in append-only audit rows (disclosed). No application-level encryption at rest/field-level protection, data-residency decision, processor/model-access/legal review, or audit tamper-evidence/log shipping. | **Open.** Disclosed in `docs/pilot-api-wiring.md` and `CONTINUATION-ACCEPTANCE.md`; not implemented by A15. | Backend lifecycle lane (A12/A13 scope) + Bianca/founder/legal; do not enter real customer data until accepted. |
| P0-4 | **Release security and operations evidence.** No uptime/error/cost/backup alerts or log shipping are configured (runbook is prepared only); no readiness endpoint proving SQLite/disk/worker health (health returns static `mode:"synthetic"`); no independent production security acceptance recorded; dependency vulnerability audit (`pip-audit`) and base-image digest pin remain open because no network/package-install approval was given. A19 added `requirements.txt`/`requirements-dev.txt` (fresh-venv full suite reported; deploy Dockerfiles still install pre-existing `requirements-platform.lock`), while A14 reliability, A18 secret-history/dependency-audit and A21 adversarial backend review lanes are still pending/claimed separately. | **Open / partly pending A14, A18, A21 (A19 declaration done; deploy lock mismatch flagged).** `docs/ops-monitoring-runbook.md` sections 8–12 and audit gap list; runbooks are procedure only; A19 DONE in [AGENT-COMMS.md](AGENT-COMMS.md). | A14 reliability/operability lane + A18/A21 security/dependency lanes + deploy-lock reconciliation + security/release reviewer + founder approval for tooling/network. |

### P1 — close during first pilot or before scaling / broader integration

Note: one P1 item from the initial A15 inspection (P1-3: header-only CSV
returned `201 imported:0`) was fixed by A13 (`2f8b45f`) before the final
rebase; header-only CSV now rejects atomically with `422` (covered by
`tests/test_ingestion_runway_integrity.py`) and is not an open gap below.
The open gaps are:

| ID | Gap | Honest status / evidence | Proposed lane |
| --- | --- | --- | --- |
| P1-1 | **HTTP method semantics are non-standard.** `PUT`/`PATCH`/`OPTIONS` return `501 {"error":"Method not allowed"}` without an `Allow` header; `HEAD` returns 501 with no client-visible JSON body. `tests/test_backend_contract.py::test_unsupported_methods_return_json_501` and `tests/test_security_headers_logging.py` pin 501 today. | **Open; tests document current behavior.** | A15 API-contract follow-up (or integration lane) coordinating updates to security-header tests and docs. |
| P1-2 | **Very large actual bodies can fail before the JSON error is read.** The server rejects on declared `Content-Length` before draining the request body. Declared >1,000,000 CSV and an actual >32,768-byte JSON request return the expected 400 JSON, but an actual 1,000,001-byte CSV upload through a standard Python HTTP client hit a client-side `BrokenPipeError` instead of reading the 400 (observed during A15 probing). | **Open; contract test uses declared oversize for CSV to assert server behavior.** No data was imported; integration clients may see a connection error. | A14 reliability/HTTP-hardening lane (bounded drain or documented 413/close semantics) or A15 follow-up. |
| P1-4 | **Pilot API is absent from the OpenAPI contract and lacks machine-client bootstrap/pagination.** `docs/api/openapi.json` contains **0** `/api/pilot` paths; integrations rely on markdown. `X-AtlasIQ-Token` is only embedded in `/pilot` HTML (no JSON bootstrap), so non-browser clients must scrape it; readings have `limit` but no cursor/offset, and audit limits are fixed. | **Open.** Discovered during A15 route inventory and machine-client walkthrough. | API/docs lane (A15 follow-up or A16 docs/CLI) coordinating with A10 CLI documentation. |
| P1-5 | **Logout requires a JSON object body.** A valid logout with `{}` and `application/json` works, but a body-less/bare POST or wrong content type returns 400 rather than treating logout as body-optional/idempotent. Docs call logout idempotent without requiring a body. | **Open; contract test pins current `{}` requirement.** | A15/A14 route-handling follow-up to special-case empty logout body and update docs/tests. |
| P1-6 | **Role enforcement is absent.** `users.role` is `admin`/`member`, but every pilot route gives both roles identical tenant access; a `member` can export/audit and `DELETE` all site readings. | **Open / documented.** `docs/pilot-api-wiring.md` states both roles have the same access. | Auth/tenant lane (A12 or A13) with founder decision on role policy; add route tests. |
| P1-7 | **Ingestion is manual/CSV only with coarse correction semantics.** No cross-upload duplicate detection/idempotency (re-uploading a CSV duplicates readings), no reading edit/correction, no bulk/tenant delete, no unit conversion; deleting a mistaken site removes all readings for that site only. User-entered values are unverified by design. (A13 fixed runway unknown-result/export/record-count/header-only-CSV integrity issues; cross-upload duplicate re-imports remain allowed by the documented contract and are a product decision.) | **Open / documented.** `docs/pilot-api-wiring.md` “Limits, known gaps and next steps”; A13 DONE in [AGENT-COMMS.md](AGENT-COMMS.md). | Ingestion/data-lifecycle lane (A1 or A12) after first-pilot feedback; keep synthetic tests. |
| P1-8 | **Rate limiting and abuse controls are minimal.** Only pilot login (in-process 20/min/IP) and legacy demo routes have limiters; login lockout can be abused to deny a known account; no per-tenant or per-route limits on readings/import/export/audit/delete; in-memory limits/sessions reset on restart; no edge/WAF/alerting evidenced. | **Open.** `mining_server.py` (`limited`, `pilot_login`), `docs/pilot-api-wiring.md`; A14 reliability lane scope includes request limits. | A14 reliability/operability lane + deployment/edge ops. |
| P1-9 | **Single-process reliability and readiness.** SQLite single-writer stores + JSON state + in-process sessions/rate limits cannot safely run multiple replicas; there is no readiness probe for SQLite writability/disk/collectors; hosted 512 MB load/soak is untested (A9 local loopback only); graceful shutdown/health-vs-readiness work is claimed by A14 but not verified at this head. | **Open / partly pending A14.** `docs/ops-monitoring-runbook.md` and `tests/test_load_check.py` limits; `MiningService` life cycle in `mining_server.py`. | A14 reliability/operability lane; first pilot remains single-instance with documented limits. |
| P1-10 | **Account lifecycle operations are CLI/manual only.** Provisioning uses `pilot_admin create-tenant/create-user` with hidden password prompts; no password change/reset, user disable/delete, tenant delete, session listing/revoke-all or admin UI/API. Acceptable for a small manually onboarded first pilot only with an operator procedure. | **Open / documented.** `docs/pilot-api-wiring.md` “Account provisioning CLI”; no admin console/pilot-admin gate. | Auth/lifecycle lane (A12/A13) + ops procedure; frontend/admin UI deferred to Codex lane if approved. |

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
  `python -m unittest discover -s tests` — require **0 failures/errors**; run
  `tests.test_backend_contract` explicitly (currently **17/17**) and, if any
  frontend file changed, `node --test tests/frontend-*.test.cjs`.
- [ ] Run `scripts/export_openapi.py --check` if API code changed; run
  `git diff --check`, `py_compile` and JS syntax checks as applicable; confirm
  no secret patterns in the diff/artifacts.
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
  /api/pilot/session` → `200`; `POST /api/pilot/logout` with `{}` → `200`
  clearing cookie and old cookie → `401`.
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
- [ ] Mutating requests need the same-origin token and JSON body; logout
  currently sends `{}`; keep pilot credentials and cookies out of logs/tickets
  and rotate credentials through the operator if exposure is suspected.

---

## 5. Handoff

- **Files added/changed by A15:** `tests/test_backend_contract.py` (new, 17
  tests), `docs/agent-team/backend-commercial-readiness.md` (this document),
  and a minimal 4-line pilot-specific JSON 400 wording fix in
  `corridor_lifeline/mining_server.py` (shared backend file, disclosed in
  DONE). No frontend/UI/styles/templates, no deployment/DNS/secrets/spend/
  signup/provider calls/buyer contact/package installs. The rebased A15
  code/test commit is `684a100` (full-suite tests run on identical code/test
  tree `5b1a46c`; A22 added 4 tests after it, all pass); final pushed-tree counts/SHA are in
  [AGENT-COMMS.md](AGENT-COMMS.md) A15 DONE.
- **Next owner:** Bianca/lead verifies on GitHub; P0-1..P0-4 go to
  release/ops + A14/A12/A13 + founder/legal as listed; P1 items can be scheduled
  after first-pilot feedback or in the API-contract follow-up. Green tests here
  do not close `CONTINUATION-ACCEPTANCE.md` gates or authorise real customer
  data.
