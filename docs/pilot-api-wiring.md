# Pilot API wiring (per-user sessions and fuel ingestion)

**Status:** P0 task 8/9 HTTP wiring increment (18 December 2026), merged with upstream A6 `ATLASIQ_PILOT_ONLY` server-side gating and bounded Wave 2 tenant-scoped deletion and response-header hardening; verified locally; not deployed. See [Pilot-only server-side gating](#pilot-only-server-side-gating-a6), [Wave 2 deletion and response hardening](#wave-2-deletion-and-response-hardening) and [Verification](#verification).
**Scope:** HTTP route contract, auth boundary, pilot-only gate, storage and provisioning notes.
**Not yet done:** deployment and live verification of `ATLASIQ_PILOT_ONLY` on Render, production encryption/residency/legal and release gates. The separate local `/pilot` portal is described in [pilot-portal.md](pilot-portal.md); pre-deployment checks are in [pilot-deployment-checklist.md](pilot-deployment-checklist.md). Do not enter real customer operational data.

## Purpose and scope

The existing AtlasIQ gateway protects a shared-token synthetic demo. Pilot fuel managers need per-account login and tenant-isolated fuel readings, so this increment adds a **separate `/api/pilot/*` namespace** on top of the existing Host allowlist, Origin and CSRF checks. It reuses the tested stdlib cores `corridor_lifeline/tenant_auth.py` (per-user auth and tenant guard) and `corridor_lifeline/fuel_ingestion.py` (reading validation, runway, CSV parse/export and audit records) and persists them in their own SQLite files. The legacy demo ledger and its readiness gate are not changed.

No customers or pilots exist yet. Both the `/?pilot=1` workspace and the separate `/pilot` portal use these routes (see [pilot-mode-ui.md](pilot-mode-ui.md) and [pilot-portal.md](pilot-portal.md)). No deployment is changed.

## Shared-token surfaces vs per-user pilot sessions

The two auth paths are deliberately independent. Neither cookie is accepted in place of the other.

| Surface | Auth today | Data boundary |
| --- | --- | --- |
| `POST /api/login` with `{token}` (sets `atlasiq_session`) | Shared workspace token | Unchanged. Gates the legacy demo routes. |
| `/api/mining/*`, `/api/v1/*`, `/office/`, historical replays, workflow SSE | Shared token cookie (`atlasiq_session`) when pilot-only mode is off; `404` in pilot-only mode | Synthetic/demo-scoped. These routes do **not** read the new pilot tables. |
| `/api/pilot/*` | Per-user session cookie (`atlasiq_pilot_session`) | Pilot readings in `pilot.sqlite3` and auth records in `auth.sqlite3`, filtered by session `tenant_id`. |
| `/api/health`, `/`, static assets | Public | Unchanged. |
| `/pilot`, `/pilot/`, `/assets/pilot.js`, `/assets/pilot.css` | Public login shell/assets; data requires pilot session | Explicit allowlist, CSRF substitution in HTML, no legacy demo bootstrap. |

- Any pilot-cookie presence blocks `/api/mining/*`, `/api/v1/*`, `/office/`, replays and workflow SSE, including invalid/expired cookies, tokenless demo configuration and mixed pilot/shared cookies. This prevents identity downgrade within the pilot browser. The root page and public assets remain available.
- The shared `atlasiq_session` cookie does **not** authorise `/api/pilot/*`.
- Direct `/office/` is never pilot-session or pilot-admin gated: with pilot-only mode off it remains gated by the shared workspace token, and with `ATLASIQ_PILOT_ONLY=true` it returns `404` (see below). There is no pilot admin console in this increment.
- `mining.sqlite3` schema, contents and readiness gate are untouched. No pilot route reads or writes the shared demo ledger.

## Pilot-only server-side gating (A6)

The A6 increment adds a strict server-side flag, `ATLASIQ_PILOT_ONLY`, merged onto local Wave 2 hardening. Verification results are recorded below (see [Verification](#verification)); the flag is not deployed or live-verified on Render.

- **Strict validation, fail closed.** Only literal `'true'` or `'false'` is accepted; default `'false'`. Any other value is rejected (cloud `cloud_server.load_config` raises `ValueError` and the cloud entrypoint exits; local `mining_server.main` errors out). There is no silent fallback to demo behaviour. `CloudConfig.pilot_only` defaults to `False`.
- **`true` (pilot-only mode).** GET and POST to `/office` and `/office/*`, `/api/mining` and `/api/mining/*`, `/api/v1` and `/api/v1/*` (typed API, workflow API, workflow SSE at `/api/v1/workflows/executions/<id>/stream`, readiness), shared `POST /api/login`, and the replay surfaces `/evidence-replays`, `/sissingue-replay`, `/reroute-demo`, `/api/historical-replays` all return the same `404 {"error":"Not found","request_id":"<id>"}` regardless of any shared or pilot cookie. `/`, `/api/health`, pilot UI static assets under `/assets/*` (replay-specific asset prefixes `/assets/evidence-replays*`, `/assets/sissingue-*`, `/assets/reroute-demo*` return 404), and `/api/pilot/*` (login/logout/session, manual/CSV readings, sites, runway, export, audit) keep working. Direct `/office/` is blocked in pilot-only mode, not merely pilot-session gated.
- **Cookies never cross.** The shared `atlasiq_session` cookie does not authorise `/api/pilot/*`, and a pilot `atlasiq_pilot_session` cookie never unlocks `/office/`, `/api/mining/*`, `/api/v1/*`, replays or workflow SSE in either mode.
- **A8 response hardening (19 Dec 2026).** Every response (pilot, legacy, gated 404, protocol errors, assets, CSV and workflow SSE) carries `X-Request-ID` plus `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `Permissions-Policy` and existing CSP/`Cache-Control`/`X-Frame-Options`; `Strict-Transport-Security: max-age=31536000; includeSubDomains` is sent only when `ATLASIQ_PUBLIC_ORIGIN` is configured with `https://` (plain-HTTP configured origin or no origin gets none). JSON error responses (`status >= 400`, including pilot-only 404 and 401/403/404/422/429/500/503) include `"request_id"` matching the header; successful bodies are unchanged. Each error emits one JSON stderr line with exactly `request_id`, normalized `route` (no query or dynamic IDs), `status` and `error_class` — never secrets, cookies, tokens, headers, bodies, emails or customer data. Deliberately omitted headers (COOP/COEP/CORP, HSTS `preload`) and reasons are in [ops-monitoring-runbook.md](ops-monitoring-runbook.md#8-security-headers-request-ids-and-error-logging-a8).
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

All `/api/pilot/*` routes first pass the existing Host allowlist. `POST` and `DELETE` routes also require the same-origin `Origin` header and `X-AtlasIQ-Token` CSRF header. GET does not modify fuel readings, but CSV exports append export audit events and `DELETE` removes readings only after explicit confirmation. Every data/session route requires a valid `atlasiq_pilot_session` cookie (`401` otherwise); the exceptions are `POST /api/pilot/login` (creates a session) and `POST /api/pilot/logout` (idempotent, CSRF-protected cookie clear + revocation when a session token is present). Storage failure during revocation returns `503`, not a false logout success.

| Method and path | Behaviour and success response | Errors and notes |
| --- | --- | --- |
| `POST /api/pilot/login` | JSON `{email,password}`. `200` `{"status":"authenticated","principal":{user_id,tenant_id,email,role}}` plus `Set-Cookie` for `atlasiq_pilot_session`. CSRF-protected. | `401` generic invalid credentials including locked accounts (no lockout enumeration); `429` IP request limiter (20 attempts/minute). |
| `POST /api/pilot/logout` | `200`, revokes the server-side session and clears the cookie; idempotent. CSRF-protected. | Requires CSRF headers. |
| `GET /api/pilot/session` | `200` `{principal}` for the current session. | `401` when missing, expired or revoked. |
| `GET /api/pilot/sites` | Own-tenant sites: `{"items":[{site_id,reading_count,latest_measured_at,latest_imported_at}]}`. | Never includes other tenants' sites. |
| `GET /api/pilot/readings?site_id=&limit=` | Own-tenant readings `{"items":[...]}`. `limit` defaults to 100, capped at 500. | `site_id` filters within the session tenant only. |
| `GET /api/pilot/readings/{id}` | Own-tenant reading record. | Missing or another tenant's id → `404 {"error":"Reading not found"}`. `require_tenant` runs and logs `tenant_access_denied` when a valid principal asks for another tenant's record. |
| `POST /api/pilot/readings` | JSON single reading using the CSV template field names (values as strings/numbers per template). Actor comes only from the session. `201 {reading, audit}`. | `422 {"error":"Reading validation failed","errors":[...]}`. |
| `POST /api/pilot/readings/import` | Raw UTF-8 body, `Content-Type: text/csv` or `application/csv`, body ≤ 1,000,000 bytes, same template header. Source is `csv_import`, actor from session. All rows valid → `201 {imported, sites, readings, row_errors:[], duplicates:[]}`. Exact duplicate rows already stored for the same tenant/site/UTC instant/values are skipped and reported in `duplicates` (row, site_id, measured_at, existing_reading_id) without double-counting; only new rows appear in `readings`/`sites` and increment `imported`. When any duplicates are skipped, one `csv_import_duplicates_skipped` audit summary records `imported`, `duplicates` and `duplicate_rows`. Genuinely different rows at the same timestamp still follow existing import rules. | Any row error → `422 {"error":"CSV contains row errors; no rows imported","row_errors":[{row,errors}],"imported":0}`. Atomic reject: nothing is stored. Row numbers start at 2; header errors are row 1. In-file duplicate site_id+measured_at rows remain row errors (unchanged). |
| `GET /api/pilot/sites/{site_id}/runway` | Latest ingested reading for the principal's tenant + site, computed with `fuel_ingestion.runway`, plus a runway-first `headline` and deterministic `options` from `pilot_options.build_runway_options`: `200 {site_id,tenant_id,reading_id,measured_at,imported_at,measured_by,source,stale,future_clock_skew,as_of,runway,headline,options}`. Optional bounded query parameters: `delivery_advance_hours` (0–720, default 12), `safety_buffer_hours` (0–168, default 6), `topup_litres` (1–10000000; omitted = litres needed for `target_runway_hours`), `target_runway_hours` (1–8760, default 48), `burn_reduction_pct` (1–90, default 20). Options: do nothing baseline, bring delivery forward (latest safe arrival = breach time minus safety buffer), emergency/top-up litres (capacity-checked against tank headroom), reduce burn (curtailment framing) and combined delivery + burn reduction; each with hours gained, new reserve-breach time, assumptions and data still needed. | `404` if no reading exists for that site, including another tenant's site (indistinguishable). `422 {error,request_id}` for invalid/duplicate/out-of-range options parameters (static generic message, raw value not echoed). `stale` is true when `measured_at` is more than 24 h old or in the future. |
| `GET /api/pilot/sites/{site_id}/export.csv` | Tenant + site readings CSV from `fuel_ingestion.export_csv`; `Content-Disposition: attachment; filename="atlasiq-<safe-site>-readings.csv"`. Writes audit event `data_export`. | `404` if no readings or another tenant's site. |
| `GET /api/pilot/export.csv` | All own-tenant readings as CSV. Writes audit event `data_export_all`. | `404` if the tenant has no readings. |
| `GET /api/pilot/audit` | `200 {"items":[pilot audit rows newest first],"auth_entries":[tenant auth audit rows newest first]}`. | Scoped to the session tenant. |
| `GET /api/pilot/corridors` | Read-only own-tenant principal summary of fictional schematic corridors + cached WA road notices: `200 {route,tenant_id,status,available,stale,fetched_at,generated_at,provenance,unavailable,notice,corridors,road_notices}`. | No provider fetch/refresh; unknown/stale/unavailable labelled, never invented; no BOM commercial use. |
| `GET /api/pilot/weather` | Read-only cached point-forecast summary (`reference_points` + `australia`): `200 {route,tenant_id,status,available,stale,fetched_at,generated_at,provenance,unavailable,notice,datasets}`; current-hour frames only, missing values null. | ECMWF AIFS via Open-Meteo evaluation prototype; commercial use not configured; no Bureau of Meteorology (BOM) data/commercial use; stale/unavailable labelled. |
| `GET /api/pilot/hazards` | Read-only cached hazard layer/source summary: `200 {route,tenant_id,status,available,stale,fetched_at,generated_at,feature_count,provenance,unavailable,notice,layers,sources}`. | No provider fetch/refresh; Victoria warning geometry excluded on public origin pending permission; stale/unavailable labelled, no BOM commercial use. |
| `DELETE /api/pilot/sites/{site_id}/readings` | JSON body `{"confirm":"<site_id>"}` matching the URL site id exactly. Deletes **all** readings for that site in the authenticated session tenant only in one SQLite transaction with a `data_deletion` audit row. `200 {"status":"deleted","site_id":...,"deleted_count":n}`. | `401` without pilot session; `403` Host/Origin/CSRF; `400` malformed/oversized/wrong-type body; `422 {"error":"Deletion confirmation required","detail":...}` for missing, non-string or mismatched confirmation (nothing deleted); `404 {"error":"No ingested readings for this site"}` for missing, foreign-tenant or already-deleted sites (indistinguishable, including audit effects); `503` storage failure (rolled back). |

Runway output is deterministic arithmetic from the stored reading's stated assumptions, not a prediction, closure forecast or dispatch instruction. Latest-reading selection, listings and exports order by canonical UTC measurement time at full Python datetime microsecond precision, including accepted offsets with seconds. A connection-local SQLite function canonicalizes both existing and new stored timestamps during queries; original timestamp strings remain unchanged for provenance. No lossy SQLite date conversion or history rewrite is used.

Manual and CSV observations more than **five minutes ahead of the server clock** are rejected with `422`; any future row rejects the entire CSV. Existing out-of-policy future history stays available in historical listings/exports, but is excluded from runway/latest-site selection. A site containing only such records has `latest_measured_at:null` and runway `404`, not an all-clear. Within the five-minute tolerance, a future observation returns `future_clock_skew:true` and `stale:true`, never fresh. Past observations older than 24 hours also have `stale:true`.

Hours are relative to `measured_at`, not a fresh current-level estimate; `as_of` is response generation time only. A delivery is counted only when `delivery_confirmed` is true and the projected level at delivery is still above reserve; `hours_to_reserve_with_confirmed_delivery` is omitted otherwise.

**Runway-first headline + options (A68):** `headline` always starts with the pain/runway result from the reading, for example `"38.0 hours of fuel left before reserve (from reading at <time>). Options: ..."`, with explicit stale (`stale reading (>24 h old) — verify or add a newer reading`), future clock-skew (`reading timestamp is in the future — verify the timestamp`) and at/below-reserve (`Fuel is at or below reserve (0.0 hours of fuel left before reserve)`) variants. `options.items` are deterministic arithmetic from the same stored reading: (a) `do_nothing` baseline breach time, (b) `bring_delivery_forward` by the parameterised X hours with `latest_safe_arrival_at` = baseline breach time minus the safety buffer, (c) `emergency_topup` of parameterised Y litres (or the litres needed for target runway) capacity-checked against tank headroom, (d) `reduce_burn` by Z% as operational curtailment, and (e) `combined_delivery_and_burn_reduction` when both inputs are present. Each option returns `hours_to_reserve`, `hours_gained`, `new_reserve_breach_at`, `assumptions`, `data_still_needed` and status (modelled, unavailable, capacity exceeded or unknown). No supplier names, prices, costs or feasibility claims are invented: unknown cost/feasibility is reported as `cost/feasibility not modelled — operator to confirm`; unconfirmed deliveries are labelled conditional on confirmation; a delivery at/below reserve or after the breach does not remove the initial breach; a top-up beyond tank headroom is reported as `capacity_exceeded`, not silently accepted. A reading with zero/negative/invalid burn (or missing required values) returns an explicit unknown headline and no numeric options. The engine never changes the existing `runway` arithmetic or the 0–100 legacy demo score, and no score appears in the runway response, pilot UI or CLI runway output. Test examples use labelled synthetic readings only. The published contract is still 15 paths / 16 operations because options are query parameters on the existing runway route; `docs/api/pilot-openapi.json` documents the parameters and `RunwayOption`/`RunwayOptions`/`RunwayOptionsParameters` schemas plus the 422 envelope.

## Cookie, CSRF and Host rules

- Cookie name `atlasiq_pilot_session`; flags `HttpOnly; SameSite=Strict; Path=/; Max-Age=43200` (12 h), with `Secure` added when the public origin is HTTPS. Root scope intentionally sends the pilot identity to legacy routes so they can deny access even when the demo token is disabled. Pilot authentication is still accepted only in `/api/pilot/*`.
- Server-side sessions store only the SHA-256 hash of the random token in `auth.sqlite3`; logout sets `revoked=1`. Raw session tokens and passwords are never written to audit rows.
- `POST` and `DELETE` routes under `/api/pilot/*` (including login, logout, single-reading creation, CSV import and site-reading deletion) require the existing Host allowlist plus `Origin` and `X-AtlasIQ-Token` CSRF checks. A cross-origin or missing-CSRF request is rejected with `403` and creates/revokes/deletes nothing.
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

Required fields: `site_id`, `measured_at`, `tank_capacity_l`, `fuel_level_l`, `burn_lph`, `reserve_l`. Capacity and burn must be positive; level and reserve must be zero or more; level cannot exceed capacity; reserve must be below capacity. `next_delivery_at` and `next_delivery_l` must be supplied together, with delivery not before `measured_at`. Optional delivery columns may be left blank. A file holds at most 500 data rows; blank lines are skipped.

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

A bad header returns a row error at row 1 (for example `missing column(s): ... — use the AtlasIQ template`). Duplicate/unknown headers, malformed rows and duplicate site/timestamp pairs within one file are rejected. Oversized bodies (> 1,000,000 bytes), non-UTF-8 input and wrong content types are rejected without importing rows. When every row is valid the response is `201 {"imported":<n>,"sites":[...],"readings":[...],"row_errors":[]}`; a second upload of the same file creates new reading records — cross-upload duplicate detection is not implemented.

## Tenant isolation and URL/body tampering

- `tenant_id` is derived **only** from the validated session cookie via the server-side session record. JSON/query tenant selectors cannot override it. Unknown CSV columns, including a supplied `tenant_id`, are rejected.
- Every pilot query filters by the session's `tenant_id`. A `site_id` from the URL, query or body scopes only within that tenant; another tenant using the same `site_id` does not share data.
- Before returning a tenant-owned record, the handler calls `require_tenant(principal, record_tenant_id)`. Asking for a reading, runway or export by another tenant's identifier returns the same `404` shape as a missing record — the server never confirms that another tenant's record exists.
- Foreign and nonexistent reading IDs both produce the same `404` and one caller-visible `tenant_access_denied` audit event with identical generic detail, never the other tenant's identifier. Comparing caller-visible audit effects cannot distinguish those cases.
- The audit actor for readings and exports is taken from the authenticated session, never from the request body, uploaded CSV or query parameters.

## Audit events

Pilot audit rows (`GET /api/pilot/audit` → `items`, newest first) use these action names:

| Action | When written |
| --- | --- |
| `reading_manual` | A single reading is accepted via `POST /api/pilot/readings`. |
| `reading_csv_import` | A CSV import is accepted; all rows were valid. Rejected imports are not recorded as accepted imports. |
| `data_export` | A tenant + site CSV export is produced. |
| `data_export_all` | A tenant-wide CSV export is produced. |
| `data_deletion` | `DELETE /api/pilot/sites/{site_id}/readings` removes all readings for one site in the session tenant. Detail is `{site_id, deleted_count, deleted_at}`; `at` and `deleted_at` share the same UTC timestamp, `actor` comes from the session, and `entity_id` is the site id. Inserted in the same transaction as the deletion; prior reading audit rows and this deletion row remain after readings are removed. |

Each reading audit detail includes the `fuel_ingestion.audit_record` fields — `actor` (from session), `source`, `imported_at`, `measured_at`, `fuel_level_l`, `burn_lph`, `reserve_l`, and `site_id` — plus `reading_id`, full input snapshot and SHA-256 input hash. Single manual readings use source `manual`; CSV reading records use source `csv_import` while their core audit snapshots use source `csv`. Each accepted reading gets one audit row in the same transaction. Export audit detail is `{format:"csv", row_count, site_id}`; tenant scope and actor are separate columns.

Auth events (`auth_entries`, newest first) come from `TenantAuthStore`'s `auth_audit` table (for example `tenant_created`, `user_created`, `login_succeeded`, `login_failed`, `login_locked`, `tenant_access_denied`). Each auth row has `at`, `event`, `user_id`, `tenant_id` and `detail`; no password or raw session token is ever recorded. Audit rows are scoped to the session tenant and are append-only by application convention only — there is no tamper-evident chain, log shipping or retention policy yet.

## Limits, known gaps and next steps

- **Shared-token demo remains shared-token.** With pilot-only mode off (the default), `/api/mining/*`, `/api/v1/*`, `/office/`, replays and workflow SSE remain gated only by the workspace token and run on synthetic/demo data. Setting `ATLASIQ_PILOT_ONLY=true` blocks those legacy surfaces with `404` (see above), but there is still no role separation inside the demo workspace: direct `/office/` is never pilot-admin gated.
- **Two pilot frontends, one demo workspace.** `/pilot` and the `/?pilot=1` workspace connect per-user login and reading controls to `/api/pilot/*` (see [pilot-portal.md](pilot-portal.md), [pilot-mode-ui.md](pilot-mode-ui.md) and [pilot-ui-integration.md](pilot-ui-integration.md)). The shared-token demo workspace (`/` without `?pilot=1` or `#...pilot=1`) still uses synthetic demo routes and is not a tenant-data portal.
- **Not production-ready.** Server-side auth wiring is only part of P0. Backups/restore, encryption at rest and in transit beyond the existing reverse-proxy TLS, key management, data residency, retention/deletion, monitoring and legal/privacy review remain open. Do not enter real customer operational data until these are completed and reviewed.
- **No customers or pilots.** Nothing here establishes a measured customer, a pilot deployment, a validated fuel saving or production readiness. Runway values are deterministic arithmetic on user-supplied readings.
- **Rate limiting caveat.** Failed logins lock an account for 15 minutes after 5 failures, with generic `401` retained for locked accounts. An additional in-process IP limiter returns `429` after 20 login requests/minute. Per-account lockout can be abused to deny a known account and is not a substitute for edge/IP controls, alerting and service monitoring.
- **CSV and duplicate limits.** CSV rejection is atomic, capped at 500 data rows and 1,000,000 bytes; within-file duplicate site/timestamps are rejected. There is no cross-upload duplicate detection, unit conversion, background ingestion, editable-reading UI or telemetry feed. Re-uploading a file creates new readings.
- **Staleness wording.** `stale` compares observation `measured_at` against server time on each response: negative age or age over 24 hours is non-fresh. This does not prove accuracy, and a fresh timestamp can still carry an erroneous manual value.
- **No bulk, tenant or account deletion.** Only one site's readings within the authenticated tenant can be deleted. There is no bulk delete-all, tenant deletion, user deletion, account closure or auth/session record erasure; backups and exported CSV copies already taken are outside this route and require a separate operational retention/backup procedure. Audit rows are append-only by application convention, not cryptographically tamper-evident, and the deletion itself does not remove `auth.sqlite3` records.
- **No deployment changes.** Host allowlist/HTTPS origin configuration, service restarts, database file permissions and `pilot_admin` runbook steps are deployment work outside this increment.
- **Next steps:** set and verify `ATLASIQ_PILOT_ONLY=true` per [pilot-deployment-checklist.md](pilot-deployment-checklist.md) only as part of an approved deployment; operational backup/restore and security review; then a scoped pilot with real operational data only after approvals.

## Wave 2 deletion and response hardening

Added 18 December 2026 in `mining_server.py`, `pilot_data.py` and `test_pilot_http.py` (now merged with upstream A6 gating and publishing to `main`).

### Tenant-scoped reading deletion

- `DELETE /api/pilot/sites/{site_id}/readings` requires a valid `atlasiq_pilot_session`, the existing Host/Origin/`X-AtlasIQ-Token` checks, and an explicit JSON confirmation `{"confirm":"<site_id>"}` whose string value equals the URL site id exactly. Missing, non-string or mismatched confirmation returns `422 {"error":"Deletion confirmation required","detail":...}` and deletes nothing. A body-less request is treated as missing confirmation; malformed JSON, duplicate keys, non-object JSON, wrong content type or oversized body returns `400`.
- The delete and the `data_deletion` audit insert run in one `BEGIN IMMEDIATE` SQLite transaction (`PilotStore.delete_site_readings`). A failure rolls both back; the route returns `503` without claiming deletion. The actor and tenant come only from the session; body-supplied `actor` or `tenant_id` fields are ignored.
- Deletion filters `tenant_id` from the session and `site_id`. A foreign tenant's site, a nonexistent site and an already-deleted site all return the same `404 {"error":"No ingested readings for this site"}` and create no audit side effect; no cross-tenant lookup or deletion occurs. A repeated delete returns `404` (no false success). Deleting a site removes its current list, site summary, runway and CSV export rows because those read `pilot_readings`; `data_deletion` audit detail records `site_id`, `deleted_count` and `deleted_at`. Prior reading audit rows are retained and remain visible through `GET /api/pilot/audit`; their snapshots include the deleted reading values (`fuel_level_l`, `burn_lph`, `reserve_l`, `measured_at`, etc.). Site-reading deletion is therefore **not** erasure of historical audit content; disclose that to a requester or obtain a separate approved redaction decision. There is no dedicated per-route rate limiter on `DELETE` beyond session validation and Host/Origin/CSRF checks, and no guided deletion control in `/pilot`; only operator-run/API use is documented.
- This is deliberately **not** a bulk/tenant/user/account deletion or backup erasure mechanism. CSV copies already exported and SQLite backups remain.

### Response security headers

- `Server` is `AtlasIQ` for app replies and stdlib-generated errors; `Handler.server_version`, `sys_version` and `version_string()` no longer advertise Python or `BaseHTTPRequestHandler` versions.
- `Permissions-Policy: camera=(), microphone=(), geolocation=()` is sent on HTML/JSON replies (and the other `reply()` responses and workflow SSE headers). Existing CSP (including the office-specific `style-src 'self' 'unsafe-inline'` / `frame-ancestors 'self'` exception), `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `X-Frame-Options` and `Cache-Control: no-store` are preserved. `/pilot`, `/evidence-replays`, `/office/` and legacy routes keep serving.
- `Strict-Transport-Security: max-age=31536000; includeSubDomains` is added only when `service.public_origin` is configured with an `https://` scheme (also applied to workflow SSE). Plain HTTP and loopback configurations never receive HSTS.
- Local frontend development CORS is off by default. `ATLASIQ_CORS_DEV_ORIGINS` accepts an explicit comma-separated loopback origin allowlist (`http://localhost:5173`, `http://127.0.0.1:5173`, `https://[::1]:8443`; explicit ports, no wildcard/path/credentials); it is rejected with a public origin and in the cloud runtime. Allowlisted `/api/*` responses echo only that exact `Origin` with `Access-Control-Allow-Credentials: true` and `Vary: Origin`; `OPTIONS` preflight returns `204` for allowlisted origin/method/header, and non-allowlisted origins get `403`. Host, session cookie, CSRF `X-AtlasIQ-Token`, pilot-only gating and tenant scoping remain mandatory. See `docs/agent-team/dashboard-api-contract.md` section 12.
- Residual limits: these headers are defense-in-depth controls on this Python server only; reverse-proxy/CDN TLS termination, header passthrough, HSTS preload/domain policy and any other servers (for example the separate local dashboard process) are deployment work outside this lane. The local HTTP server itself still speaks plain HTTP and must sit behind the documented HTTPS reverse proxy for public use.

## Verification

All checks below are local, using disposable synthetic accounts/readings and
temporary databases. No deployment, real customer data, paid model call,
buyer contact or external message was involved.

### HTTP lane regression

```sh
env OPENAI_API_KEY='' OPENAI_MODEL='' PYTHONDONTWRITEBYTECODE=1 \
  "/Volumes/Jay's SSD/Mac Files/codex-data/runtime-envs/atlasiq-platform/bin/python" \
  -m unittest tests.test_pilot_http tests.test_pilot_http_wiring tests.test_tenant_auth tests.test_fuel_ingestion -v
```

**80 tests passed** across the local Wave 2 pilot HTTP/portal tests
(`test_pilot_http.py`, 31 tests), the integrated remote wiring tests
(`test_pilot_http_wiring.py`, 14 tests; reconciled with the intentional local
behaviours: root-scoped cookie, generic `401` for locked accounts, future
timestamp rejection, malformed-CSV wording, and generic tenant-denial audit
detail), plus tenant auth and ingestion core regressions.

The 14 route-level wiring tests cover login/session/logout cookie contract
(`HttpOnly; SameSite=Strict; Path=/; Max-Age=43200`, `Secure` under HTTPS),
generic invalid-credential response, lockout audit, IP rate limiter,
CSRF/Origin/Host rejection, manual reading 201/422 with session-derived
actor/tenant and spoofed fields ignored, atomic CSV import 201/422 (including
oversized field bounded error), rejection of future readings and formula-like
`site_id`s, latest-by-UTC ordering across mixed timezone offsets,
stale/fresh/future-skew flags and confirmed-delivery runway, cross-tenant
same/unique site isolation with indistinguishable `404`s and generic
`tenant_scope_mismatch` audit detail, URL/body tenant tampering ignored,
per-tenant exports CSV round-trip and sanitized filenames, audit actions/order
with no password or token leakage, limit validation, and shared-token vs
pilot-cookie boundaries.

### Wave 2 deletion and response hardening

`test_pilot_http.py` (31 tests) covers tenant-scoped `DELETE
/api/pilot/sites/{site_id}/readings` (session + Host/Origin/CSRF + exact JSON
confirmation; transaction with `data_deletion` audit; rollback on forced audit
failure returns `503`; indistinguishable missing/foreign/repeated `404`;
list/sites/runway/export exclusion; prior reading audit snapshots remain
visible), `Server: AtlasIQ` version suppression, `Permissions-Policy`,
HTTPS-only HSTS, and preservation of CSP/office/replay behaviour.

### A6 pilot-only server-side gating

`tests/test_pilot_only_gating.py` (11 tests) covers strict
`ATLASIQ_PILOT_ONLY` validation (`true`/`false` only; invalid values fail
startup in both cloud `load_config` and local `mining_server.main`), cloud
`run_cloud` forwarding of `pilot_only`, flag-on `404 {"error":"Not found"}`
for GET/POST `/office*`, `/api/mining*`, `/api/v1*` (including workflow SSE
and readiness), shared `/api/login` and replay surfaces regardless of
shared/pilot cookies, invalid Host still `403`, allowed `/`, `/api/health`,
assets and `/api/pilot/*` flows (login, session, manual/CSV reading, sites,
runway, export, audit, logout), and flag-off preservation of shared demo
behaviour with pilot cookies still denied (`401`) on shared surfaces.

### Full integration and frontend suites

```sh
PATH="<node-bin>:$PATH" env OPENAI_API_KEY='' OPENAI_MODEL='' PYTHONDONTWRITEBYTECODE=1 \
  "/Volumes/Jay's SSD/Mac Files/codex-data/runtime-envs/atlasiq-platform/bin/python" \
  -m unittest discover -s tests

node --test tests/frontend-*.test.cjs
```

**592 Python tests passed on pushed tree `50c74c7`** (with Node on PATH,
empty provider values, no skips; existing Starlette/httpx deprecation warning
only). After A8: local merged tree **598 tests OK (9 Node-dependent skipped
because local Node is absent)** — +6 A8 tests. **88 frontend Node tests
passed, 0 failed**
(pre-existing + 27 integrated pilot-mode tests + 30 portal tests).

- **Not verified here:** deployed Render/Render env or live
  `ATLASIQ_PILOT_ONLY` value, real reverse-proxy/TLS behaviour, Safari/WebKit
  or real-device rendering, automated axe/contrast audit, multi-process SQLite
  contention, backups/encryption/residency, real customer data handling.
- **Historical review notes:** independent Codex CLI review fixed three
  blocking defects before the HTTP wiring commit (`measured_utc` normalization,
  generic `tenant_scope_mismatch` audit detail, bounded CSV parse-error 422);
  Wave 2 independent review and lead browser QA are recorded in
  `docs/agent-team/reviews/` and `docs/pilot-portal-browser-qa.md`. Release
  gates remain open; these checks are not production or compliance sign-off.
