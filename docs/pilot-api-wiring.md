# Pilot API wiring (per-user sessions and fuel ingestion)

**Status:** implemented and verified for the P0 task 8/9 HTTP wiring increment (18 December 2026); awaiting independent/Bianca review and push. Test and smoke results are recorded in [Verification](#verification).
**Scope:** HTTP route contract, auth boundary, storage and provisioning notes for `docs/pilot-api-wiring.md` + a short README section.
**Not yet done:** deployment, live verification of the `ATLASIQ_PILOT_ONLY` gate on Render, backup/encryption/residency/legal work. Do not enter real customer operational data.

## Purpose and scope

The existing AtlasIQ gateway protects a shared-token synthetic demo. Pilot fuel managers need per-account login and tenant-isolated fuel readings, so this increment adds a **separate `/api/pilot/*` namespace** on top of the existing Host allowlist, Origin and CSRF checks. It reuses the tested stdlib cores `corridor_lifeline/tenant_auth.py` (per-user auth and tenant guard) and `corridor_lifeline/fuel_ingestion.py` (reading validation, runway, CSV parse/export and audit records) and persists them in their own SQLite files. The legacy demo ledger and its readiness gate are not changed.

No customers or pilots exist yet. These backend routes were added first; the pilot-mode UI now consumes them via `/api/pilot/login|logout|session`, sites/readings/runway/export/audit, manual reading and CSV upload (see `docs/pilot-mode-ui.md` and `docs/pilot-ui-integration.md`). No deployment is changed.

## Shared-token surfaces vs per-user pilot sessions

The two auth paths are deliberately independent. Neither cookie is accepted in place of the other.

| Surface | Auth today | Data boundary |
| --- | --- | --- |
| `POST /api/login` with `{token}` (sets `atlasiq_session`) | Shared workspace token | Unchanged. Gates the legacy demo routes. |
| `/api/mining/*`, `/api/v1/*`, `/office/`, historical replays, workflow SSE | Shared token cookie (`atlasiq_session`) when pilot-only mode is off; `404` in pilot-only mode | Synthetic/demo-scoped. These routes do **not** read the new pilot tables. |
| `/api/pilot/*` | Per-user session cookie (`atlasiq_pilot_session`) | Pilot readings in `pilot.sqlite3` and auth records in `auth.sqlite3`, filtered by session `tenant_id`. |
| `/api/health`, `/`, static assets | Public | Unchanged. |

- A valid pilot session does **not** authorise `/api/mining/*`, `/api/v1/*`, `/office/`, replays or workflow SSE.
- The shared `atlasiq_session` cookie does **not** authorise `/api/pilot/*`.
- Direct `/office/` is never pilot-session or pilot-admin gated: with pilot-only mode off it remains gated by the shared workspace token, and with `ATLASIQ_PILOT_ONLY=true` it returns `404` (see below). There is no pilot admin console in this increment.
- `mining.sqlite3` schema, contents and readiness gate are untouched. No pilot route reads or writes the shared demo ledger.

## Pilot-only server-side gating (A6)

The A6 increment adds a strict server-side flag, `ATLASIQ_PILOT_ONLY`, implemented in the working tree. Verification results are recorded by the lead (see [Verification](#verification-18-december-2026)); the flag is not deployed or live-verified on Render.

- **Strict validation, fail closed.** Only literal `'true'` or `'false'` is accepted; default `'false'`. Any other value is rejected (cloud `cloud_server.load_config` raises `ValueError` and the cloud entrypoint exits; local `mining_server.main` errors out). There is no silent fallback to demo behaviour. `CloudConfig.pilot_only` defaults to `False`.
- **`true` (pilot-only mode).** GET and POST to `/office` and `/office/*`, `/api/mining` and `/api/mining/*`, `/api/v1` and `/api/v1/*` (typed API, workflow API, workflow SSE at `/api/v1/workflows/executions/<id>/stream`, readiness), shared `POST /api/login`, and the replay surfaces `/evidence-replays`, `/sissingue-replay`, `/reroute-demo`, `/api/historical-replays` all return the same `404 {"error":"Not found"}` regardless of any shared or pilot cookie. `/`, `/api/health`, pilot UI static assets under `/assets/*` (replay-specific asset prefixes `/assets/evidence-replays*`, `/assets/sissingue-*`, `/assets/reroute-demo*` return 404), and `/api/pilot/*` (login/logout/session, manual/CSV readings, sites, runway, export, audit) keep working. Direct `/office/` is blocked in pilot-only mode, not merely pilot-session gated.
- **Cookies never cross.** The shared `atlasiq_session` cookie does not authorise `/api/pilot/*`, and a pilot `atlasiq_pilot_session` cookie never unlocks `/office/`, `/api/mining/*`, `/api/v1/*`, replays or workflow SSE in either mode.
- **`false` (default).** Existing shared-token demo behaviour, `/api/login` and the demo tests are unchanged.
- **Not done here.** No deployment, DNS or secret change and no Render redeploy; the live service's configured value and behaviour are unknown/unverified. Operator steps and checks: [pilot-deployment-checklist.md](pilot-deployment-checklist.md).

## Files and storage

| Path / location | Role |
| --- | --- |
| `corridor_lifeline/tenant_auth.py` | PBKDF2-HMAC-SHA256 password hashes (600,000 iterations), SHA-256-hashed session tokens, 12 h session TTL, 5-failure/15-minute lockout, `require_tenant`, auth audit. |
| `corridor_lifeline/fuel_ingestion.py` | CSV template/parse/validation, deterministic runway, CSV export, `audit_record` helper. |
| `corridor_lifeline/pilot_admin.py` | CLI account provisioning (hidden password prompt). |
| `corridor_lifeline/mining_server.py` | Existing gateway and new `/api/pilot/*` wiring behind Host/Origin/CSRF checks. |
| `$ATLASIQ_DATA_DIR/auth.sqlite3` | `tenants`, `users`, `sessions`, `auth_audit` tables. |
| `$ATLASIQ_DATA_DIR/pilot.sqlite3` | Pilot readings and pilot audit records. |
| `$ATLASIQ_DATA_DIR/mining.sqlite3` | Existing synthetic demo ledger — **unchanged**. |

`ATLASIQ_DATA_DIR` selects the private persistent data directory; the CLI also accepts `--data-dir`. The demo default is `output/mining/`. Storage files must be excluded from source control, backed up together and protected at the OS/filesystem level; application-level encryption and managed backups are not implemented by this increment.

## Route reference

All `/api/pilot/*` routes first pass the existing Host allowlist. `POST` routes also require the same-origin `Origin` header and `X-AtlasIQ-Token` CSRF header. `GET` routes do not change reading data; the two CSV export routes append an audit row (`data_export` / `data_export_all`). Every data/session route requires a valid `atlasiq_pilot_session` cookie (`401` otherwise); the exceptions are `POST /api/pilot/login` (creates a session) and `POST /api/pilot/logout` (idempotent, CSRF-protected cookie clear + revocation when a session token is present).

| Method and path | Behaviour and success response | Errors and notes |
| --- | --- | --- |
| `POST /api/pilot/login` | JSON `{email,password}`. `200` `{"status":"authenticated","principal":{user_id,tenant_id,email,role}}` plus `Set-Cookie` for `atlasiq_pilot_session`. CSRF-protected. | `401` generic invalid credentials (same message for unknown email/wrong password; unknown accounts still run the same PBKDF2 work factor). `429` on lockout/rate-limit; note a locked existing account returns `429` while an unknown email returns `401`, so lockout status can reveal that an account exists — do not claim strict non-enumeration. |
| `POST /api/pilot/logout` | `200`, revokes the server-side session and clears the cookie; idempotent. CSRF-protected. | Requires CSRF headers. |
| `GET /api/pilot/session` | `200` `{principal}` for the current session. | `401` when missing, expired or revoked. |
| `GET /api/pilot/sites` | Own-tenant sites: `{"items":[{site_id,reading_count,latest_measured_at,latest_imported_at}]}`. | Never includes other tenants' sites. |
| `GET /api/pilot/readings?site_id=&limit=` | Own-tenant readings `{"items":[...]}`. `limit` defaults to 100, capped at 500. | `site_id` filters within the session tenant only. |
| `GET /api/pilot/readings/{id}` | Own-tenant reading record. | Missing or another tenant's id → `404 {"error":"Reading not found"}`. `require_tenant` runs and logs `tenant_access_denied` when a valid principal asks for another tenant's record. |
| `POST /api/pilot/readings` | JSON single reading using the CSV template field names (values as strings/numbers per template). Actor comes only from the session. `201 {reading, audit}`. | `422 {"error":"Reading validation failed","errors":[...]}`. |
| `POST /api/pilot/readings/import` | Raw UTF-8 body, `Content-Type: text/csv` or `application/csv`, body ≤ 1,000,000 bytes, same template header. Source is `csv_import`, actor from session. All rows valid → `201 {imported, sites, readings, row_errors:[]}`. | Any row error → `422 {"error":"CSV contains row errors; no rows imported","row_errors":[{row,errors}],"imported":0}`. Atomic reject: nothing is stored. Row numbers are 1-based parsed record numbers (header row 1; normally the file line for single-line records). Oversized fields return the parse-error shape with `row_errors`. |
| `GET /api/pilot/sites/{site_id}/runway` | Latest ingested reading for the principal's tenant + site, computed with `fuel_ingestion.runway`. `200 {site_id,tenant_id,reading_id,measured_at,imported_at,measured_by,source,stale,runway:{hours_to_reserve,hours_to_empty,already_below_reserve,assumptions, optional hours_to_reserve_with_confirmed_delivery}}`. | `404` if no reading exists for that site, including another tenant's site. `stale` is true when `measured_at` is more than 24 h old. |
| `GET /api/pilot/sites/{site_id}/export.csv` | Tenant + site readings CSV from `fuel_ingestion.export_csv`; `Content-Disposition: attachment; filename="atlasiq-<safe-site>-readings.csv"`. Writes audit event `data_export`. | `404` if no readings or another tenant's site. |
| `GET /api/pilot/export.csv` | All own-tenant readings as CSV. Writes audit event `data_export_all`. | `404` if the tenant has no readings. |
| `GET /api/pilot/audit` | `200 {"items":[pilot audit rows newest first],"auth_entries":[tenant auth audit rows newest first]}`. | Scoped to the session tenant. |

Runway output is deterministic arithmetic from the stored reading's stated assumptions, not a prediction, closure forecast or dispatch instruction. A delivery is counted only when `delivery_confirmed` is true and the projected level at delivery is still above reserve; `hours_to_reserve_with_confirmed_delivery` is omitted otherwise.

## Cookie, CSRF and Host rules

- Cookie name `atlasiq_pilot_session`; flags `HttpOnly; SameSite=Strict; Path=/api/pilot; Max-Age=43200` (12 h), with `Secure` added when the public origin is HTTPS. The cookie is scoped to `/api/pilot` and is not sent to demo workspace routes.
- Server-side sessions store only the SHA-256 hash of the random token in `auth.sqlite3`; logout sets `revoked=1`. Raw session tokens and passwords are never written to audit rows.
- `POST` routes under `/api/pilot/*` (including login, logout, single-reading creation and CSV import) require the existing Host allowlist plus `Origin` and `X-AtlasIQ-Token` CSRF checks. A cross-origin or missing-CSRF request is rejected with `403` and creates/revokes nothing.
- Login accepts JSON only and applies the existing bounded-request discipline; do not put credentials in URLs, query strings, logs or shell history.
- The `X-AtlasIQ-Token` CSRF value is a same-origin request token, not the shared workspace access token; obtaining it does not grant pilot or shared-token access.

## Account provisioning CLI

Run on the server host with the same `ATLASIQ_DATA_DIR` the service uses. Passwords are entered at a hidden prompt (minimum 12 characters), never as a CLI argument and never echoed; examples below contain no real credentials.

```sh
# Optional: select the data directory; defaults to ATLASIQ_DATA_DIR or output/mining
export ATLASIQ_DATA_DIR=/srv/atlasiq/private-data

# Create a tenant (prints a ten_... id)
python -m corridor_lifeline.pilot_admin create-tenant --name "Operator A"

# Create a user in that tenant; --role accepts member or admin
python -m corridor_lifeline.pilot_admin create-user \
  --tenant-id ten_xxxxxxxxxxxxxxxx --email user@example.com --role member
```

- `create-user` prompts twice for the password (entry and confirmation) without echo. The password is never accepted as a CLI argument, never echoed and never stored in plain text; remove any copied transcript that might contain it.
- Both commands print a small JSON summary (`tenant_id` or `user_id`/`tenant_id`/`email`/`role`) — no password. They record `tenant_created` and `user_created` in `auth_audit`. The CLI also accepts `--data-dir <path>` instead of `ATLASIQ_DATA_DIR`.
- Stored emails are lowercased and must be unique across all tenants; roles are `member` or `admin`. No pilot route in this increment restricts access by role: both roles have the same tenant-scoped pilot access, and `admin` does not grant access to `/office/` or the shared-token demo.

## CSV template and error responses

Canonical units only: litres (L), litres per hour (L/h), ISO-8601 timestamps **with timezone** (for example `+08:00` for Perth), and `delivery_confirmed` as `yes`/`no` (also accepts `true`/`false`, `1`/`0`, `confirmed`/`unconfirmed`). No unit conversion is performed.

```csv
site_id,measured_at,tank_capacity_l,fuel_level_l,burn_lph,reserve_l,next_delivery_at,next_delivery_l,delivery_confirmed
example-site,2026-12-19T06:00:00+08:00,500000,185000,4200,50000,2026-12-20T14:00:00+08:00,120000,yes
```

Required fields: `site_id`, `measured_at`, `tank_capacity_l`, `fuel_level_l`, `burn_lph`, `reserve_l`. Capacity and burn must be positive; level and reserve must be zero or more; level cannot exceed capacity; reserve must be below capacity. `site_id` is trimmed, at most 128 characters, must contain no control characters and cannot start with `=`, `+`, `-` or `@` (spreadsheet formula safety). `next_delivery_at` and `next_delivery_l` must be supplied together, with delivery not before `measured_at`. Optional delivery columns may be left blank. A file holds at most 500 data rows; blank lines are skipped. Timestamps are stored as supplied and ordered by their normalized UTC instant, so mixed offsets compare correctly. A single CSV field beyond Python's default parser limit is rejected with a bounded `422` parse-error response and no rows stored.

For a single manual reading, send the same field names as a JSON object:

```json
{"site_id":"example-site","measured_at":"2026-12-19T06:00:00+08:00","tank_capacity_l":500000,"fuel_level_l":185000,"burn_lph":4200,"reserve_l":50000,"next_delivery_at":"","next_delivery_l":"","delivery_confirmed":"no"}
```

Validation failures return plain-English messages the manager can act on. Single-reading example (`POST /api/pilot/readings`):

```json
{"error":"Reading validation failed","errors":["measured_at must include a timezone (e.g. +08:00 for Perth)","burn_lph must be positive"]}
```

CSV import is **all-or-nothing**: if any row has an error, the whole upload is rejected with `imported: 0` and nothing is stored. Row numbers are 1-based file lines with the header at row 1, so the first data row is row 2:

```json
{"error":"CSV contains row errors; no rows imported","row_errors":[{"row":3,"errors":["fuel_level_l cannot be more than tank_capacity_l"]}],"imported":0}
```

A bad header returns a row error at row 1 (for example `missing column(s): ... — use the AtlasIQ template`). Oversized bodies (> 1,000,000 bytes), non-UTF-8 input and wrong content types are rejected without importing rows. When every row is valid the response is `201 {"imported":<n>,"sites":[...],"readings":[...],"row_errors":[]}`; a second upload of the same file creates new reading records — duplicate detection is not implemented.

## Tenant isolation and URL/body tampering

- `tenant_id` is derived **only** from the validated session cookie via the server-side session record. The server ignores any `tenant_id` supplied in the URL, query string, JSON body or CSV columns.
- Every pilot query filters by the session's `tenant_id`. A `site_id` from the URL, query or body scopes only within that tenant; another tenant using the same `site_id` does not share data.
- Before returning a tenant-owned record, the handler calls `require_tenant(principal, record_tenant_id)`. Asking for a reading, runway or export by another tenant's identifier returns the same `404` shape as a missing record — the server never confirms that another tenant's record exists.
- When a valid principal requests another tenant's record, `require_tenant` writes a `tenant_access_denied` row to the requester's `auth_audit` with generic detail `tenant_scope_mismatch` (never the foreign tenant id or record id, so the audit endpoint cannot be used to confirm another tenant's existence). That event is visible via `GET /api/pilot/audit`'s `auth_entries`.
- The audit actor for readings and exports is taken from the authenticated session, never from the request body, uploaded CSV or query parameters.

## Audit events

Pilot audit rows (`GET /api/pilot/audit` → `items`, newest first) use these action names:

| Action | When written |
| --- | --- |
| `reading_manual` | A single reading is accepted via `POST /api/pilot/readings`. |
| `reading_csv_import` | A CSV import is accepted; all rows were valid. Rejected imports are not recorded as accepted imports. |
| `data_export` | A tenant + site CSV export is produced. |
| `data_export_all` | A tenant-wide CSV export is produced. |

Each reading audit detail includes the `fuel_ingestion.audit_record` fields — `actor` (from session), `source`, `imported_at`, `measured_at`, `fuel_level_l`, `burn_lph`, `reserve_l`, and `site_id` — plus `reading_id`. Single manual readings use source `manual`; CSV imports use source `csv_import` and store one audit row per accepted reading. Export audit rows use `data_export`/`data_export_all` with `detail: {"format":"csv","row_count":<n>,"site_id":<site or null>}` and `entity_id` set to the site id (or `all`), and are covered by `tests/test_pilot_http_wiring.py`.

Auth events (`auth_entries`, newest first) come from `TenantAuthStore`'s `auth_audit` table (for example `tenant_created`, `user_created`, `login_succeeded`, `login_failed`, `login_locked`, `tenant_access_denied`). Each auth row has `at`, `event`, `user_id`, `tenant_id` and `detail`; no password or raw session token is ever recorded. Audit rows are scoped to the session tenant and are append-only by application convention only — there is no tamper-evident chain, log shipping or retention policy yet.

## Limits, known gaps and next steps

- **Shared-token demo remains shared-token.** With pilot-only mode off (the default), `/api/mining/*`, `/api/v1/*`, `/office/`, replays and workflow SSE remain gated only by the workspace token and run on synthetic/demo data. Setting `ATLASIQ_PILOT_ONLY=true` blocks those legacy surfaces with `404` (see above), but there is still no role separation inside the demo workspace: direct `/office/` is never pilot-admin gated.
- **Frontend integration added separately (task 10/A3).** The pilot-mode UI now signs in through `/api/pilot/login`, loads tenant-scoped sites/readings/runway/audit, submits manual readings and CSV uploads with row-error display, and links to CSV exports; see `docs/pilot-mode-ui.md` and `docs/pilot-ui-integration.md`. The shared-token demo workspace remains unchanged in default mode.
- **Not production-ready.** Server-side auth wiring is only part of P0. Backups/restore, encryption at rest and in transit beyond the existing reverse-proxy TLS, key management, data residency, retention/deletion, monitoring and legal/privacy review remain open. Do not enter real customer operational data until these are completed and reviewed.
- **No customers or pilots.** Nothing here establishes a measured customer, a pilot deployment, a validated fuel saving or production readiness. Runway values are deterministic arithmetic on user-supplied readings.
- **Rate limiting caveat.** Failed logins lock an account for 15 minutes after 5 failures, and login can return `429` for lockout/rate-limit. Per-account lockout can be abused to deny a known account and is not a substitute for edge/IP rate limiting, alerting and service monitoring; confirm any additional request limiter in the deployment environment.
- **CSV and duplicate limits.** CSV rejection is atomic, capped at 500 data rows and 1,000,000 bytes; there is no duplicate detection, unit conversion, background ingestion, editable-reading UI or telemetry feed. Re-uploading a file creates new readings.
- **Staleness wording.** `stale` compares ingestion-time `measured_at` against 24 hours; it does not prove the reading is accurate, and a fresh timestamp can still carry an erroneous manual value.
- **No deployment changes.** Host allowlist/HTTPS origin configuration, service restarts, database file permissions and `pilot_admin` runbook steps are deployment work outside this increment.
- **Next steps:** push and verify deployed build; set and verify `ATLASIQ_PILOT_ONLY=true` per [pilot-deployment-checklist.md](pilot-deployment-checklist.md); backup/restore and security review; then a scoped pilot with real operational data only after approvals.

## Verification (18 December 2026)

Run from the repo root in the implementation clone rebased on top of current `origin/main` (`93a15bd`) with the task 10 pilot UI changes applied locally:

- **Backend tests:** `PYTHONDONTWRITEBYTECODE=1 OPENAI_API_KEY='' OPENAI_MODEL='' <venv>/bin/python -m unittest discover -s tests` → **503 tests OK** (489 pre-existing + 14 new route-level tests in `tests/test_pilot_http_wiring.py`). Compile checks passed for all changed Python modules.
- **New route tests:** `tests.test_pilot_http_wiring` → **14/14 pass**: login/session/logout cookie contract (HttpOnly/SameSite/Path/Max-Age; Secure under HTTPS origin), wrong-password prefix/timing path, five-failure lockout 429, CSRF/Origin/Host rejection, manual reading 201/422 with session-derived actor/tenant and spoofed `actor`/`tenant_id` ignored, CSV import 201/422 atomic no-store plus 400/401/403/content-type/UTF-8 handling, oversized CSV field bounded 422, formula-leading `site_id` rejection, latest-by-UTC ordering across mixed timezone offsets, stale/fresh flags and confirmed-delivery runway, cross-tenant same/unique site isolation, foreign reading id 404 + generic `tenant_access_denied` without foreign tenant id, URL/body tenant tampering ignored, per-tenant exports CSV round-trip and sanitized filenames, audit actions/order/details with no password/token leakage, limit validation, and shared-token vs pilot-cookie boundaries.
- **Frontend regression (after A3 UI integration):** `node --test tests/frontend-*.test.cjs` → **58 pass, 0 fail** (31 pre-existing + 27 pilot integration tests; backend routes unchanged).
- **Local HTTP smoke:** two tenants/users created through `TenantAuthStore`; pilot login → CSV import 201 → runway 32.14 h (60.71 h with confirmed delivery) → tenant B gets 404 on A's reading id and A-only site → B same-site reading returns B's own 40.0 h runway → A/B exports contain only own rows → audit shows `data_export`, `reading_csv_import`, and B `tenant_access_denied` → pilot cookie on `/api/mining/history` 401 → logout 200 then session 401. `pilot_admin create-tenant` CLI smoke returned a tenant id and created `auth.sqlite3`.
- **Independent Codex CLI review:** reviewed the uncommitted diff read-only. Three blocking defects were fixed before commit: (1) timestamp ordering now uses a normalized UTC column (`measured_utc`) so mixed timezone offsets cannot make an older reading appear latest; (2) `require_tenant` audit detail is generic `tenant_scope_mismatch` and no longer exposes a foreign tenant id; (3) CSV parser errors (including oversized fields) return a bounded 422 with no writes. Non-blocking fixes applied: unknown-account dummy PBKDF2 uses the default work factor; `site_id` validation blocks spreadsheet formula prefixes/control characters and >128 chars; logout propagates storage failure instead of claiming success; docs corrected for export audit writes and CSV record numbering.
- **A6 pilot-only gating tests:** `tests/test_pilot_only_gating.py` → **11/11 pass** (strict `ATLASIQ_PILOT_ONLY` true/false validation and invalid values raise; `run_cloud` forwards `pilot_only`; flag on returns 404 `{"error":"Not found"}` for GET/POST `/office/`, `/api/mining/*`, `/api/v1/*`, workflow SSE, replays and shared `/api/login` even with shared/pilot cookies; `/`, `/api/health`, pilot UI assets and `/api/pilot/*` login/manual/CSV/runway/export/audit/logout keep working; flag off keeps shared demo flow and pilot cookies get 401 on all shared surfaces). Targeted `test_pilot_only_gating + test_pilot_http_wiring + test_cloud_server` → 38 tests OK. Full Python suite → **514 tests OK (9 skipped)**: the skips are Node-dependent replay/finance tests because the local Node runtime disappeared at ~23:54 AWST; 505 Python tests passed. Node frontend tests last passed 58/58 before the runtime vanished and were unaffected by A6's backend/docs-only changes. Local HTTP smoke confirmed all blocked/allowed cases above, including invalid flag rejection and flag-off pilot-cookie 401.
- **Not verified here:** deployed Render/Render env, the live `ATLASIQ_PILOT_ONLY` value, real proxy/TLS behaviour, multi-process SQLite contention, backups/encryption/residency, real customer data handling. Frontend integration was separately verified with Node vm/fake-DOM harness + HeadlessChrome 148 CDP browser QA (39/39 HTTP, 31/31 browser checks; see `docs/pilot-mode-ui.md`); Safari/WebKit and axe/contrast remain unverified.
