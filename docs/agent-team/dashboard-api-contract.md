# Dashboard API client contract (pilot mode)

Prepared 2026-12-22 for the dashboard frontend/backend link plan (Jaydeane,
21:44 AWST). **Backend contract only** — no frontend/UI/styles/templates were
edited. Status: **prototype / synthetic data only; NOT YET READY FOR PILOTS**.

Grounding: every wired route and shape below is taken from
`corridor_lifeline/mining_server.py` (`Handler`, `MiningService`),
`corridor_lifeline/api_v1.py`, `corridor_lifeline/pilot_data.py`,
`corridor_lifeline/fuel_ingestion.py`, `corridor_lifeline/pilot_options.py`,
`corridor_lifeline/feedback_loop.py`, `corridor_lifeline/tenant_auth.py`, and
`corridor_lifeline/runtime_config.py` on this branch. Hand-maintained schema
reference: `docs/api/pilot-openapi.json` (21 paths / 23 operations). Anything
not present in those files is marked **GAP** — no route is invented here.

## 1. View-to-route summary

| Dashboard view | Available pilot HTTP routes | Status |
|---|---|---|
| Sign-in | `GET /api/pilot/csrf`, `POST /api/pilot/login`, `GET /api/pilot/session`, `POST /api/pilot/logout` | Wired |
| Overview / runway | `GET /api/pilot/sites`, `GET /api/pilot/sites/{site_id}/runway` | Wired (single-reading runway only); no aggregate overview route |
| Sites | `GET /api/pilot/sites` | Read-only derived list; site-registry CRUD is **GAP** |
| Readings / upload | `GET /api/pilot/readings`, `POST /api/pilot/readings`, `GET /api/pilot/readings/{reading_id}`, `POST /api/pilot/readings/import`, `DELETE /api/pilot/sites/{site_id}/readings` | Wired; single-record edit/delete is **GAP** |
| Corridors / map | `GET /api/pilot/corridors`, `GET /api/pilot/weather`, `GET /api/pilot/hazards` | Wired read-only cached/synthetic summary with provenance/stale/unavailable labels; no full map geometry or live provider feeds |
| Alerts | None under `/api/pilot/*` | **GAP** |
| AI | None under `/api/pilot/*` | **GAP** |
| Settings / export | `GET /api/pilot/export.csv`, `GET /api/pilot/sites/{site_id}/export.csv`, `GET /api/pilot/audit`, feedback routes (`GET/POST /api/pilot/feedback`, `POST /api/pilot/feedback/status`, `GET /api/pilot/feedback/summary`) | Export/audit/feedback wired; account/settings HTTP routes are **GAP** |

Health/readiness probes used by clients/operators (not a dashboard view):
`GET /api/health` and `GET /api/ready` (section 11).

## 2. Cross-cutting rules (all pilot views)

### Host allowlist
Every request first passes `Handler.valid_host()` (`mining_server.py`).
Accepted `Host` values are `127.0.0.1:<port>`, `localhost:<port>`, plus the
configured public origin host (if `ATLASIQ_PUBLIC_ORIGIN` is configured).
Anything else returns `403 {"error": "Host not allowed"}` with a
`request_id`. `Host` is never trusted for tenant identity.

### Pilot-only gate
With `ATLASIQ_PILOT_ONLY=true`, `MiningService.pilot_only_blocked`
(`mining_server.py:1041`) returns `404 {"error": "Not found"}` before auth,
CSRF or route handling for legacy demo surfaces: `/office*`, `/api/mining*`,
`/api/v1*`, `/api/login*`, `/api/historical-replays`, `/evidence-replays`,
`/sissingue-replay`, `/reroute-demo`, and replay assets. Canonicalisation
rejects percent-encoded/duplicate-slash/dot path variants. `/pilot` and
`/api/pilot/*`, `/api/health`, `/api/ready` and ordinary assets remain.
Unsupported methods on blocked paths also return the same 404.

### Session cookie
Pilot authentication uses a per-user account (`email` + `password`) and the
cookie `atlasiq_pilot_session`:
- `HttpOnly; SameSite=Strict; Path=/; Max-Age=43200` (12 hours);
  `Secure` is appended only when `public_origin` starts with `https://`.
- Token is 43 URL-safe characters; stored only as SHA-256 hash by
  `TenantAuthStore.resolve_session`; expired/revoked/disabled sessions fail
  closed.
- Missing, expired, malformed, duplicate or shared-demo cookie yields `401`
  with a generic sign-in message. A valid shared demo cookie is never accepted
  on `/api/pilot/*`, and a pilot cookie is never accepted on demo APIs.
- Logout is idempotent and revokes the supplied token when present; storage
  failure returns `503` rather than a false sign-out.

### CSRF and Origin
- `GET` pilot routes need the session cookie but not CSRF (rate limits and
  read gates still apply). Exports are `GET` but write an audit event.
- Every `POST`/`DELETE` under `/api/pilot/*` requires **both**:
  1. `Origin` exactly matching the current loopback origin
     (`http://127.0.0.1:<port>` or `http://localhost:<port>`), the configured
     public origin, or an explicitly configured dev origin (section 10); and
  2. `X-AtlasIQ-Token` exactly matching the service CSRF token
     (`secrets.compare_digest`).
  A mismatch returns `403 {"error": "Same-origin authorization required.
  Reload the page."}` and performs no write.
- CSRF token bootstrap: `GET /api/pilot/csrf` (public, Host-validated, no
  cookie/CSRF/session required) returns `200 {"csrf_token": "<token>"}`. The
  same token is embedded in the `/pilot` HTML meta tag
  `<meta name="atlasiq-token">`. It is a per-service token (not per-session).

### Error envelope
Default JSON error (all wired routes):

```json
{"error": "<fixed message>", "request_id": "<request id>"}
```

- `request_id` matches the `X-Request-ID` response header. Generated IDs are
  32 lowercase hex chars; the server also preserves a client-supplied
  `X-Request-ID` when it is a safe `[A-Za-z0-9][A-Za-z0-9._:-]{0,127}` value.
- Validation errors may add fields:
  - manual reading / feedback: `errors: ["...", ...]` (422);
  - CSV import: `row_errors: [{"row": <int>, "errors": [...]}, ...]` and
    `imported: 0` (422);
  - delete confirmation: `detail: "..."` (422).
- `/api/ready` `503` is the documented exception: readiness body plus
  `request_id`, no `error` key.
- Opt-in structured envelope: send `X-AtlasIQ-Error-Envelope: structured` on
  `/api/pilot/*`. Any JSON error (`status >= 400`) is then replaced by exactly
  `{"error_code", "message", "request_id", "status"}` from
  `pilot_error_envelope.ERROR_CATALOG` (`validation_error`,
  `authentication_required`, `forbidden`, `not_found`, `conflict`,
  `rate_limited`, `storage_unavailable`, `internal_error`). Route-specific
  fields such as `errors`/`row_errors` are not present in structured mode.
- Every response carries security headers: `Cache-Control: no-store`,
  `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`,
  `Permissions-Policy`, `Content-Security-Policy`, `X-Frame-Options: DENY`
  (`SAMEORIGIN` only for `/office`), `X-Request-ID`; HSTS
  `max-age=31536000; includeSubDomains` only when an HTTPS public origin is
  configured. COOP/COEP/CORP and HSTS `preload` are deliberately omitted (see
  `docs/ops-monitoring-runbook.md` section 8).

### Tenant scoping
- `tenant_id`, `actor` (`principal.email`) and `user_id`/`role` are always
  derived from the authenticated cookie principal (`tenant_auth.py`
  `resolve_session`). Request bodies, query strings and URL path segments are
  never accepted as tenant/actor identity; unknown body fields such as
  `tenant_id`/`actor` are ignored.
- Every service method calls `TenantAuthStore.require_tenant(principal,
  tenant_id)` before touching stored data (`mining_server.py` pilot service
  methods; `tenant_auth.py:541`). All SQL reads/writes filter by `tenant_id`.
- Foreign and missing IDs are indistinguishable: list results omit foreign
  rows; lookups/exports/runway/deletes return the same generic `404`/`None`.
  Same `site_id`/`reading_id`/label values may exist independently in another
  tenant without leakage.
- Role values `admin`/`member` exist on the principal, but **route-level role
  enforcement is not implemented (GAP)**: any authenticated tenant session
  can call every wired route below, including feedback status updates and site
  reading deletion. Do not build a client-side permission assumption around
  `role` until a backend policy exists.

### Synthetic-labelling rule
- The pilot backend is a **prototype with synthetic caller-supplied data**:
  no real customer, field, telemetry, supplier, price, contract or live
  closure data is provided; there is no demo fallback on `/api/pilot/*`.
- Every dashboard view must visibly label itself prototype/synthetic and must
  not present results as a prediction, remaining fuel time now, verified
  measurement, operational instruction or dispatch. `/api/health` reports
  `"mode": "synthetic"`; `/api/ready` reports `"mode": "pilot"` when the
  pilot-only flag is on (or `"synthetic"` otherwise). Legacy demo ledger
  routes report fictional/demo scope and are blocked in pilot-only mode.
- Runway is deterministic arithmetic from the latest stored reading and stated
  assumptions, computed "as of measurement", with no elapsed-time decrement.
  Missing/invalid inputs return explicit `unknown: true` and `null` hours with
  a `reason`; the client must render `Unavailable` and never substitute a
  number or demo data. Stale/future measurements stay visible (`stale: true`
  / `future_clock_skew: true`), and the `24 h` stale threshold is recomputed at
  read time without renewing verification timestamps.

## 3. Sign-in view

### `GET /api/pilot/csrf`
- Auth: none (Host-validated, public).
- Response `200`: `{"csrf_token": "<urlsafe token>"}`.
- Notes: no cookie is set; peer rate limit (`PILOT_READ_PEER_LIMIT`) applies.

### `POST /api/pilot/login`
- Auth: CSRF + Origin; no session cookie required.
- Request: JSON object `{"email": "<string>", "password": "<string>"}`
  (Content-Type `application/json`; body 1–32768 bytes; duplicate JSON keys
  and non-finite constants rejected).
- Success `200`: `{"status": "authenticated", "principal": {"user_id",
  "tenant_id", "email", "role"}}` plus `Set-Cookie: atlasiq_pilot_session=…`.
- Errors: `400` malformed/wrong-type/oversized body; `401 {"error": "Invalid
  email or password"}` (generic, no account enumeration); `403` Host/Origin/
  CSRF; `429` login rate limit (hybrid per-peer bucket: 20/min local or
  240/min behind configured HTTPS public origin; plus per-account-hash
  20/min); `503` credential-rotation backend/unavailable; forced rotation
  returns `403` forbidden envelope. Successful login records one API usage
  event.
- Notes: account lifecycle, lockout, password rotation and session expiry are
  backend-enforced; there is **no HTTP password-reset/rotation route (GAP)**.

### `GET /api/pilot/session`
- Auth: pilot session cookie.
- Success `200`: `{"principal": {"user_id", "tenant_id", "email", "role"}}`.
- Errors: `401` missing/expired/revoked/shared/invalid cookie; `403` Host;
  `429` read limit.

### `POST /api/pilot/logout`
- Auth: CSRF + Origin; body optional. Empty body or one JSON object is
  accepted (1–32768 bytes if supplied).
- Success `200`: `{"status": "signed_out"}` with clearing
  `Set-Cookie` (`Max-Age=0`); revokes supplied session token.
- Errors: `400` malformed/non-JSON/oversized body; `403` Host/Origin/CSRF;
  `503` storage failure during revocation (no false success).

## 4. Overview / runway view

### `GET /api/pilot/sites`
- Auth: pilot cookie.
- Query: none.
- Success `200`: `{"items": [{"site_id": str, "reading_count": int,
  "latest_measured_at": str|null, "latest_imported_at": str|null}, ...],
  "count": int}`. Ordered by `site_id`; only sites that have stored readings
  for the session tenant (latest timestamps exclude future readings beyond
  the 5-minute clock skew cutoff). Empty list means no imported readings.
- Errors: `401` unauthenticated; `403` Host; `429` read limits.

### `GET /api/pilot/sites/{site_id}/runway`
- Auth: pilot cookie.
- Path: `site_id` URL-decoded; >128 chars or control chars -> `404`.
- Optional query parameters (strict unsigned decimal, at most one each;
  invalid/duplicate/out-of-range -> `422` generic error):
  `delivery_advance_hours` 0–720 default 12; `safety_buffer_hours` 0–168
  default 6; `topup_litres` 1–10000000 (omit for target-derived top-up);
  `target_runway_hours` 1–8760 default 48; `burn_reduction_pct` 1–90 default
  20.
- Success `200`:
  ```json
  {
    "site_id": "...", "tenant_id": "...", "reading_id": "rd_...",
    "measured_at": "...", "imported_at": "...", "measured_by": "...",
    "source": "manual|csv_import", "stale": false,
    "future_clock_skew": false, "as_of": "...",
    "runway": {
      "hours_to_reserve": 32.14, "hours_to_empty": 32.14,
      "hours_to_reserve_with_confirmed_delivery": 32.14,
      "already_below_reserve": false, "unknown": false,
      "reason": "...", "assumptions": {
        "fuel_level_l": 185000, "burn_lph": 4200, "reserve_l": 50000,
        "measured_at": "...", "confirmed_delivery_counted": false
      }
    },
    "headline": "...",
    "options": {
      "engine": "pilot_runway_options_v1", "unknown": false,
      "parameters": {"delivery_advance_hours": 12, "safety_buffer_hours": 6,
        "topup_litres": null, "target_runway_hours": 48,
        "burn_reduction_pct": 20, "topup_litres_supplied": false},
      "reading": {"measured_at": "...", "stale": false,
                  "future_clock_skew": false},
      "baseline": {"hours_to_reserve": 32.14, "hours_to_empty": 32.14,
                   "already_below_reserve": false,
                   "reserve_breach_at": "..."},
      "items": [{"id": "...", "label": "...", "summary": "...",
                 "data_still_needed": ["..."], "...": "..."}],
      "cost_feasibility_note": "cost/feasibility not modelled — operator to confirm",
      "reason": "..."
    }
  }
  ```
  Exact top-level keys/required fields are pinned in
  `docs/api/pilot-openapi.json` (`RunwayResponse`, `Runway`, `RunwayOptions`).
  The reading is the latest own-tenant reading at/before the observation
  cutoff. `stale` is true when measurement is invalid, future, or older than
  24 h; `future_clock_skew` is true when future-dated. Options are
  deterministic arithmetic (do nothing, bring delivery forward, emergency
  top-up, reduce burn, combined) and state assumptions/`data_still_needed`;
  cost/feasibility and corridor closure timing are explicitly not modelled.
- Errors: `401`; `403` Host; `404 {"error": "No ingested readings for this
  site"}` for missing/foreign/empty site; `422` invalid option; `429` read
  limits.
- **GAP:** there is no `/api/pilot/overview` or multi-site aggregate route,
  no fuel-threshold/notification alert evaluation route, no delivery/forecast
  HTTP route, no corridor-closure/route-availability input route, and no
  `GET /api/pilot/sites/{site_id}/readings` list route. Backend service
  modules for thresholds, forecasts, deliveries and disruptions exist as
  unwired libraries only.

## 5. Sites view

### `GET /api/pilot/sites`
Same request/response/errors as section 4. This list is derived from stored
readings; it is not the `pilot_site_registry` registry.

### `DELETE /api/pilot/sites/{site_id}/readings`
- Auth: pilot cookie + CSRF + Origin.
- Request: JSON object `{"confirm": "<exact site_id from URL>"}` (body must
  contain the exact string; blank body fails the confirmation check; 1–32768
  bytes when supplied; duplicate keys/non-finite JSON rejected).
- Success `200`: `{"status": "deleted", "site_id": "...",
  "deleted_count": <int>}`. Deletes only own-tenant readings for that site and
  writes a `data_deletion` audit entry.
- Errors: `400` malformed body; `401`; `403` Host/Origin/CSRF; `404 {"error":
  "No ingested readings for this site"}` for missing/foreign/empty;
  `422 {"error": "Deletion confirmation required", "detail": "..."}` when
  `confirm` is not the exact URL site id (nothing deleted); `429` write/row
  limits; `503` storage failure (rollback).
- **GAP:** there is no HTTP route to create, update, decommission, list
  registry metadata for, or inspect a `PilotSiteRegistry` site; no
  `site_id` validation against an approved site allowlist at HTTP layer. Sites
  are opaque string labels bounded to 128 chars/control-free/not starting
  `=+-@'` by reading validation.

## 6. Readings / upload view

### `GET /api/pilot/readings`
- Auth: pilot cookie.
- Query: optional `site_id` (blank treated as omitted; >128/control ->
  `404 {"error": "Site not found"}`), `limit` integer 1–500 default 100,
  `offset` integer 0–100000 default 0 (invalid -> `422` generic error).
- Success `200`: `{"items": [Reading, ...], "count": <len(items)>}` ordered
  UTC `measured_at DESC, rowid DESC`. A `Reading` has exact keys
  `id, tenant_id, site_id, measured_at, imported_at, actor, source,
  tank_capacity_l, fuel_level_l, burn_lph, reserve_l, next_delivery_at,
  next_delivery_l, delivery_confirmed, runway`. No total-row count or cursor
  field is returned (**GAP** for total counts/cursor paging).
- Errors: `401`; `403` Host; `404` invalid site id; `422` invalid pagination;
  `429` read limits.

### `GET /api/pilot/readings/{reading_id}`
- Auth: pilot cookie.
- Path: id URL-decoded, non-empty, no `/`, ≤128 chars.
- Success `200`: `Reading`; `404 {"error": "Reading not found"}` for
  missing/foreign/malformed ids (indistinguishable; foreign denial is
  audited server-side). `429` lookup limit.

### `POST /api/pilot/readings`
- Auth: pilot cookie + CSRF + Origin.
- Request: JSON object (Content-Type `application/json`, 1–32768 bytes,
  single object, duplicate keys/non-finite rejected) with reading fields:
  `site_id` (required string, trimmed, ≤128, no control/formula prefix),
  `measured_at` (required ISO-8601 with timezone; observations >5 minutes in
  the future rejected), `tank_capacity_l` (required >0 finite),
  `fuel_level_l` (required ≥0 finite ≤ capacity), `burn_lph` (required >0
  finite), `reserve_l` (required ≥0 finite < capacity),
  `next_delivery_at`/`next_delivery_l` (optional pair; must be given together;
  delivery ≥ measured_at), `delivery_confirmed` (bool or
  yes/no/true/false/1/0/confirmed/unconfirmed; non-delivery is false).
  Body fields `tenant_id`, `actor`, `source`, `id`, `runway` are ignored;
  tenant/actor/source are server-derived.
- Success `201`: `{"reading": Reading, "audit": ReadingAudit}` where
  `ReadingAudit` keys are `site_id, actor, source, imported_at, measured_at,
  fuel_level_l, burn_lph, reserve_l, reading, reading_sha256, reading_id`.
- Errors: `400` malformed body/JSON, wrong content type or oversized request;
  `401`; `403` Host/Origin/CSRF; `422 {"error": "Reading validation failed",
  "errors": [...]}` for scalar/reading validation failures (no rows written);
  `429` write/row limits or storage quota; `503` storage failure (no partial
  write confirmed).

### `POST /api/pilot/readings/import`
- Auth: pilot cookie + CSRF + Origin.
- Request: raw CSV body, `Content-Type: text/csv` or `application/csv`
  (any charset parameter allowed by `get_content_type`), `Transfer-Encoding`
  rejected, 1–1,000,000 bytes, valid UTF-8 (BOM accepted). Header must match
  the exact 9-column template:
  `site_id,measured_at,tank_capacity_l,fuel_level_l,burn_lph,reserve_l,next_delivery_at,next_delivery_l,delivery_confirmed`;
  maximum 500 data rows. All row validation happens before any insert; future
  timestamps (>5 minutes) are rejected as row errors. Exact duplicate rows
  already stored for the tenant are skipped and reported (not double-counted,
  no per-row audit; one `csv_import_duplicates_skipped` summary audit row).
- Success `201`: `{"imported": <int>, "sites": [<site_id>, ...],
  "readings": [Reading, ...], "row_errors": [], "duplicates": [{"row",
  "site_id", "measured_at", "existing_reading_id"}, ...]}`. 0-row CSV with a
  valid header yields `imported: 0` (interpretation is client-side).
- Errors: `400 {"error": "Send a UTF-8 CSV body (Content-Type: text/csv)"}` /
  invalid size/encoding/CSV/empty body; `401`; `403` Host/Origin/CSRF;
  `422 {"error": "CSV contains row errors; no rows imported", "row_errors":
  [{"row": <physical row start, header=1>, "errors": ["..."]}], "imported": 0}`
  (nothing imported); `429` row/write limits or quota; `503` storage failure
  (transaction rollback).
- **GAP:** no single-reading update/delete route; no server-side file-upload
  multipart endpoint (client sends raw CSV body); no asynchronous job status;
  no upload progress/history route beyond `/api/pilot/audit`.

## 7. Corridors / map view

Three read-only GET routes are wired for an authenticated pilot tenant
principal (cookieAuth only; same `401`/`403` Host and tenant rules as section
2; rate-limited as pilot reads; no CSRF because GET; no provider refresh or
external call is performed by these routes):

- `GET /api/pilot/corridors` — fictional schematic corridor reference routes
  from the existing `Domain.network()` adapter (`simulated: true`,
  `operating_status: unverified`) plus cached WA road notices from
  `open_operations.status()`. Each road notice item carries only provider
  attribution/licence (`CC BY 4.0`), closure/incident/traffic/region labels,
  retrieval/observation times and a notice; no live closure feed exists.
- `GET /api/pilot/weather` — cached point-forecast summary from
  `monitor.status()` (`reference_points`) and
  `global_intelligence.status()['australia']` (`Australia`): site points and
  only the current-hour frame when one exists. Source is ECMWF AIFS via
  Open-Meteo; `commercial_use_allowed: false`,
  `licence_status: evaluation_prototype_commercial_api_licence_not_configured`,
  `bom_commercial_use: false`, `bom_data_used: false`. Missing frames/missing
  values stay `null` with `current_available: false` — never invented.
- `GET /api/pilot/hazards` — cached hazard layer/source summary from
  `hazard_intelligence.status()`: layers carry counts/status/coverage/notice,
  sources carry id/url/status/timestamps/count/gaps with fixed error text
  (raw provider errors never echoed). When a public origin is configured,
  Victoria warning geometry is excluded and labelled unavailable pending
  documented public-use permission.

All three responses are `200` JSON even when data is unavailable, with top-level
`route`, `tenant_id` (derived only from the cookie principal; query/body
`tenant_id` is ignored), `status` (`ok|partial|stale|unavailable`),
`available`, `stale`, `fetched_at` (normalized UTC or `null`), `generated_at`,
`provenance`, `unavailable` (`[{component, reason}]`, fixed text no secret/
exception echo), and `notice`. `corridors` includes sections `corridors` and
`road_notices`; `weather` includes `datasets.reference_points` and
`datasets.australia`; `hazards` includes `feature_count`, `layers` and
`sources`. Every payload states read-only/tenant-scoped provenance and no BOM
commercial use; stale/unavailable caches are labelled rather than replaced with
demo or invented values. The routes never fetch providers, mutate readings or
audit, or claim verified closures, active hazards, weather observations or mine
impact.

**GAP:** there is no full GeoJSON/map-geometry endpoint, no provider refresh
route, no live closure feed, and no real-time weather/hazard telemetry. Legacy
`/api/v1/geospatial/*`, `/api/v1/operations/network`, `/api/mining/network` and
`/api/mining/*` routes remain shared-demo routes and are blocked with `404`
when `ATLASIQ_PILOT_ONLY=true`; a pilot cookie cannot use them.

## 8. Alerts view — GAP

No `/api/pilot/*` alerts/notifications/thresholds route exists. Legacy
`/api/mining/monitor`, `/api/mining/jobs`, `/api/mining/history` and
`/api/mining/network` are shared demo endpoints, not tenant-scoped pilot
alerts, and are blocked 404 in pilot-only mode. Backend libraries for fuel
thresholds, notification preferences, escalation policies, SLA policies and
incident rollups exist under `corridor_lifeline/pilot_*.py` but are not wired
into `Handler` or `MiningService` HTTP dispatch. No alert-delivery/sending
route exists (`alerts.py` only drafts bytes; no SMTP client/sender is wired).
Alert UI must not call invented endpoints or claim alerting is active.

## 9. AI view — GAP

No `/api/pilot/*` AI route exists. The AI/typed routes that exist are legacy
demo/shared surfaces:
- `mining_server.py`: `GET/POST /api/mining/ai/connection`,
  `POST /api/mining/investigate`, `POST /api/mining/jobs`,
  `/api/mining/monitor` etc.
- `api_v1.py`: `GET /api/v1/ai/connection`, `GET
  /api/v1/intelligence/briefing`, `POST /api/v1/investigations`,
  `GET /api/v1/live-agents`, `POST /api/v1/live-agents/investigate`,
  `/api/v1/chief/investigations*`, `/api/v1/agents/dashboard`,
  `/api/v1/office/state`.

They require the shared demo session and are blocked 404 in pilot-only mode.
There is no pilot-session AI model call, no per-tenant AI history/audit route,
and no model credential path for the dashboard. Any AI panel in the dashboard
must be disabled/labelled unavailable until a coordinated pilot AI contract
and security lane exists. Do not send provider keys to the browser or call
legacy `/api/v1`/`/api/mining` from pilot mode.

## 10. Settings / export view

### Export routes
- `GET /api/pilot/export.csv?export_request_id=<optional>` — all own-tenant
  readings as UTF-8 CSV attachment (`Content-Type: text/csv; charset=utf-8`,
  `Content-Disposition: attachment; filename="atlasiq-all-sites-readings.csv"`),
  ordered UTC `measured_at ASC, rowid ASC`, template header, writes
  `data_export_all` audit event and usage export count.
- `GET /api/pilot/sites/{site_id}/export.csv?export_request_id=<optional>` —
  same for one own-tenant site; filename sanitised from site id; writes
  `data_export` audit event.
- Optional `export_request_id` must be one non-empty value ≤80 chars; if
  supplied the export service requires an own-tenant export request in
  `ready` status covering `readings` (errors: `422` invalid id, `404` request
  not found, `409` expired/not ready/dataset mismatch, `503` storage).
- Errors: `401`; `403` Host; `404 {"error": "No ingested readings found for
  export"}` when missing/foreign/no readings (or `"Export request not
  found"` when an explicit request id is absent for this tenant); `422`
  invalid request id; `429` export rate limit (`PILOT_EXPORT_LIMIT`) or export
  quota; `409` explicit export request expired/not ready/dataset mismatch;
  `503` storage/audit quota failure. Exports do not change readings.
- **GAP:** there is no HTTP route for export-request creation/approval/
  status or deletion-request workflow; those backend service stores are
  unwired. Do not invent settings workflow endpoints.

### Audit route
- `GET /api/pilot/audit?limit=&offset=&integrity=1` — auth pilot cookie.
  `limit` 1–500 default 200, `offset` 0–100000 default 0.
  `integrity=1` (or `verify=1`, single value in `1/true/yes`) adds
  tenant-scoped audit-integrity verification; invalid flag -> `422`.
- Success `200`: `{"items": [PilotAuditEntry, ...], "auth_entries":
  [AuthAuditEntry, ...]}`. `PilotAuditEntry` keys: `id (int), at, tenant_id,
  actor, action, entity_id (str|null), detail (object)`. `auth_entries` is
  the latest 100 tenant auth audit rows (`event, at, user_id, tenant_id,
  detail`), not paginated. With `integrity=1`, the response also contains
  exact keys `integrity` (`ok, checked, broken_at, reason`),
  `integrity_sources` (per-source verdicts for `pilot_audit`, `tenant_audit`,
  `auth_audit`), `stored_chain_ok` and `stored_chains`; no foreign data.
  `429` read limit; `503` `{"error": "Audit integrity check unavailable"}`.
- **GAP:** no export of audit as CSV/JSON file route; audit list is the
  read-only view.

### Feedback/support routes (wired)
- `GET /api/pilot/feedback?status=&category=&limit=&offset=` — pilot cookie;
  items ordered newest first; response `{"items": [Feedback], "count": int}`.
  `status` enum `new|triaged|actioned|closed`; `category` enum
  `bug|feature|improvement|question|other`; invalid filters/pagination ->
  `422`.
- `POST /api/pilot/feedback` — pilot cookie + CSRF + Origin; JSON
  `{"category": enum, "message": "1–4000 chars", "title": "0–200 chars"}`
  (`tenant_id`/`actor`/`status` ignored/derived); success `201 {"feedback":
  Feedback}` with status `new`, id `fb_<24hex>`, audit row, actor from session;
  validation `422 {"error": "Feedback validation failed", "errors": [...]}`;
  `429` write/feedback quota; `400` malformed body; `403`; `401`.
- `POST /api/pilot/feedback/status` — pilot cookie + CSRF + Origin; JSON
  `{"feedback_id": str ≤128, "status": enum}`; only forward transitions
  `new -> triaged|closed`, `triaged -> actioned|closed`, `actioned ->
  closed`, `closed` terminal; success `200 {"feedback": Feedback}`; foreign/
  missing `404 {"error": "Feedback not found"}`; invalid state `422
  {"error": "Invalid feedback status transition", "errors": [...]}`;
  `403`/`401`/`429`. No admin-role check is enforced (**GAP**).
- `GET /api/pilot/feedback/summary` — pilot cookie; success `200
  {"total": int, "by_status": {...}, "by_category": {...}}` own-tenant counts.

### Account/settings — GAP
There is no `/api/pilot/settings`, profile update, password change/rotation,
notification preference, data-residency, consent, quota-policy, API-key,
feature-flag, webhook, document/backup drill or tenant-admin HTTP route wired
in `Handler`; backend modules exist as libraries only. The only user-facing
settings actions in the wired HTTP contract are sign-in's session/logout and
the export/audit/feedback routes above. Any settings screen must show these
gaps rather than calling unwired modules.

## 11. Health / readiness (pilot mode verified)

### `GET /api/health`
- Auth: none; Host-validated public probe; works with `ATLASIQ_PILOT_ONLY=true`.
- `200` exact body (kept synthetic-labelled in every mode):
  `{"service": "AtlasIQ mining demo", "status": "ok", "mode": "synthetic"}`.
- No `Set-Cookie`, no `request_id` in the success body; `X-Request-ID` and
  security headers are present. Invalid Host -> `403`. Non-GET methods on this
  path return safe `501` JSON (except pilot-only blocked paths -> `404`).
- Liveness remains `200` even while the service is closing; it does not check
  stores or dependencies.

### `GET /api/ready`
- Auth: none; Host-validated public probe; works with `ATLASIQ_PILOT_ONLY=true`.
- Read-only: checks required tables in `auth.sqlite3` and `pilot.sqlite3` via
  read-only SQLite (`mode=ro`) with 2 s overall timeout/isolation; never
  creates/migrates/repairs a database or changes bytes.
- Pilot mode (`ATLASIQ_PILOT_ONLY=true`) healthy `200` exact body:
  `{"service": "AtlasIQ", "status": "ready", "mode": "pilot", "checks":
  {"auth_store": "ok", "pilot_store": "ok", "ledger": "not_checked"}}`.
  `mining_schema` legacy ledger is deliberately not checked in pilot mode.
- Demo mode (pilot-only false) uses `"mode": "synthetic"` and also checks the
  shared ledger (`ledger: ok|failed`).
- Missing/corrupt auth or pilot store, or service closing -> `503` with
  `status: "not_ready"`, `mode: "pilot"`, failed check flags, and a
  `request_id` field matching `X-Request-ID` (no `error` key; no paths/secrets/
  SQL/exception text in body or structured error log). Success body has no
  `request_id`; `Set-Cookie` is never sent.
- `GET /api/v1/health/ready` is the legacy typed demo route
  (`api_v1.py:256`): it requires the shared demo gateway/session in demo mode
  and is blocked `404` when `ATLASIQ_PILOT_ONLY=true`. Do not use it for the
  pilot dashboard.
- Invalid Host -> `403` on both probes.

## 12. Dev-origin CORS allowlist (backend config)

Default is **no CORS headers** (same-origin only, unchanged). For a separately
served local frontend dev server, set the explicit env var:

```
ATLASIQ_CORS_DEV_ORIGINS=http://localhost:5173,http://127.0.0.1:5173
```

Rules (`runtime_config.parse_dev_origins`, `mining_server.py`):
- Exact comma-separated loopback origins only: scheme `http`/`https`, host
  `localhost` / `127.0.0.1` / `[::1]`, **explicit port 1–65535**, no userinfo,
  path, query, fragment, wildcard, duplicate or control chars; at most 8.
- Empty/unset = disabled. `MiningService(..., cors_dev_origins=...)` validates
  the same way; combining dev origins with a public origin raises `ValueError`
  at startup, and `cloud_server.load_config` rejects the env var (cloud runtime
  cannot enable dev CORS). Local `main()` fails closed on invalid config or
  public-origin + dev-origin combination.
- When an allowlisted `Origin` calls `/api/*`:
  - response adds `Access-Control-Allow-Origin: <exact origin>`,
    `Access-Control-Allow-Credentials: true` and `Vary: Origin`;
  - `OPTIONS` preflight for an allowlisted origin + `/api/*` returns `204`
    with `Access-Control-Allow-Origin`, `Allow-Credentials: true`,
    `Allow-Methods: GET, POST, DELETE`, `Allow-Headers: Accept, Content-Type,
    X-AtlasIQ-Token, X-AtlasIQ-Error-Envelope, X-Request-ID`, `Max-Age: 600`,
    plus the normal security headers/request id/`Vary: Origin`;
  - preflight from a non-allowlisted Origin, non-`/api/*` path, disallowed
    method/header -> `403` (no `Access-Control-Allow-Origin` for a
    non-allowlisted origin); pilot-only blocked paths still return `404`
    before CORS handling.
- A dev Origin is added to the CSRF `Origin` allowlist only as an exact
  allowlisted value; the `X-AtlasIQ-Token` CSRF header and session cookie
  remain mandatory on writes. When the allowlist is unset/empty, `OPTIONS`
  keeps its previous safe `501` JSON method-not-allowed response (no
  `do_OPTIONS` handler). CORS is not a substitute for Host validation, session
  auth, tenant scoping or CSRF. Do not use wildcard origins or put real data
  behind a dev-origin deployment.

## 13. Verification notes

New tests in `tests/test_dashboard_api_contract_prep.py` cover dev-origin
config validation, reject-with-public/cloud modes, default-off CORS,
allowlisted response/preflight headers, CSRF/session enforcement through a
dev origin, pilot-only preflight blocking, and pilot-mode `/api/health` +
`/api/ready` (healthy, invalid Host, closing 503, blocked legacy probes).
Existing suites cover the rest of the header/session/readiness rules.

**NOT YET READY FOR PILOTS**: this contract documents the current synthetic
prototype API and gaps; it is not evidence of hosted deployment, real-data
permission, role enforcement or pilot approval.
