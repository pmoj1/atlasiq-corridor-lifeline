# Pilot-mode UI (runway-first workspace)

**Status:** pilot-mode UI integrated with the `/api/pilot/*` routes (A3, task 10, 18 December 2026); merged to `main` by the lead with Wave 2 hardening and A6 pilot-only gating, verified locally (see [Verification](#verification-18-december-2026) below and [pilot-api-wiring.md](pilot-api-wiring.md#verification)). Not deployed; server deployment and production hardening remain open.
**Scope owner:** OpenCode (lead build). **Docs:** this file, [pilot-api-wiring.md](pilot-api-wiring.md), [pilot-ui-integration.md](pilot-ui-integration.md) and a short README section.

## Purpose

A pilot fuel manager should land on the number that matters — **hours of fuel left before the minimum reserve** — with the assumptions that produce it visible beside the outputs. Pilot mode signs in against a per-user pilot account, loads only that tenant's sites and readings from `/api/pilot/*`, and accepts manual or CSV-entered readings. The legacy demo workspace (agents, workflows, office, investigations, replays, maps) stays in the codebase but is hidden and initialisation-guarded in pilot mode.

## Activation and exit

Pilot mode is opt-in on the workspace root `/`:

- `/?pilot=1` turns pilot mode on; the hash form (`#continuity?scope=mine&pilot=1`) is also recognised.
- The flag persists per browser tab in `sessionStorage` (`atlasiq.pilotMode`), so a reload or in-tab navigation keeps pilot mode; a new tab starts in the default workspace.
- `?pilot=0` (query or hash) exits pilot mode for that tab and removes the stored flag.
- The frontend also recognises a server-rendered marker `<meta name="atlasiq-pilot-mode" content="on">`. Nothing emits that tag yet; it is a hook, not an active server feature.
- Explicit `?pilot=1`/`?pilot=0` wins even if `sessionStorage` throws.
- Pilot mode is a client-side presentation and navigation guard, not an authorisation boundary. Hidden surfaces are blocked from initialising in the browser; server-side enforcement is available separately through the `ATLASIQ_PILOT_ONLY=true` flag (see "Not in this increment").

## Sign-in, session and sign-out

On load in pilot mode the page calls `GET /api/pilot/session` instead of loading the synthetic demo assessment.

- **Unauthenticated visitors** see only `#pilot-login-panel`: an email + password form (`#pilot-login-form`, `#pilot-email`, `#pilot-password`, minimum 12 characters). There is no public sign-up; accounts are provisioned with the `pilot_admin` CLI (see [pilot-api-wiring.md](pilot-api-wiring.md)). The runway hero and workspace are hidden until a session exists.
- **Sign in** posts JSON to `POST /api/pilot/login` with the same-origin CSRF header (`X-AtlasIQ-Token` from the page's `atlasiq-token` meta). The server sets the `atlasiq_pilot_session` cookie: `HttpOnly; SameSite=Strict; Path=/; Max-Age=43200` (12 h), with `Secure` added on HTTPS. Root scope intentionally presents the pilot cookie to legacy routes so they fail closed; pilot authentication is still accepted only under `/api/pilot/*`.
- **Errors** are generic: `401` (including locked accounts, no lockout enumeration) shows "Invalid email or password."; `429` is the IP request limiter (20 login requests/minute) and shows the server's rate-limit message (or "Too many attempts or account locked. Try again later."). Timeouts show "Request timed out. Retry when the service is available." in the page status line. The login status line is `role="status" aria-live="polite"`.
- **Sign out** is `#pilot-logout` → `POST /api/pilot/logout`; client state is cleared and the login panel is shown again ("Signed out.").
- A `401` from any later pilot request returns the user to the login panel with "Your session has ended. Sign in again."

## Authenticated pilot dashboard

After sign-in the page loads tenant-scoped data from:

- `GET /api/pilot/sites` — sites for the session tenant (defaults to the site with the latest `measured_at`),
- `GET /api/pilot/sites/{site_id}/runway` — latest reading's deterministic runway result,
- `GET /api/pilot/readings?site_id=...&limit=50` — recent readings for the selected site,
- `GET /api/pilot/audit` — pilot audit rows and recent account (auth) events.

Pilot mode makes **no `/api/mining/*` or `/api/v1/*` requests**. When the tenant has no readings, no synthetic demo values are substituted: the hero shows "No pilot readings yet", "Add a manual reading or upload a CSV to calculate the first runway", and an explicit note that no synthetic demo values are substituted for the pilot workspace. The site list shows "No pilot sites yet. Add a reading or upload a CSV to create one."

### Runway hero (`#pilot-hero`)

Shown only after sign-in and only from the loaded pilot runway response:

- **Hours of fuel before minimum reserve** from the latest ingested reading (`hours_to_reserve`). A null result reads "Not reached in horizon"; an unusable value reads "Unavailable". If `already_below_reserve` is true the page says the reading is already at or below minimum reserve.
- **Modelled reserve time** computed from `measured_at` + `hours_to_reserve`, displayed in AWST and labelled as this model's clock, not operational advice.
- **Tank level vs capacity bar** with a reserve line. Capacity comes from the reading's `tank_capacity_l`; if capacity is not available the bar is scaled to current stock and labelled so. The bar carries an `aria-label` with the fuel, capacity and reserve values.
- **Visible assumptions**: current stock (with measured timestamp and `measured_by`), burn rate, minimum reserve, tank capacity, next planned delivery with confirmation status ("confirmed in reading (unverified)" or "unconfirmed — not counted"), physical empty (`hours_to_empty`), data source and reading id, and — when the server returns `hours_to_reserve_with_confirmed_delivery` — the runway including the stated confirmed delivery.
- **Timestamps and provenance**: reading measured time, imported time, `measured_by` and `source` are shown beside the hero.
- **Stale badge** (`#pilot-stale-badge`): shown when the server marks `stale` (measurement older than 24 h) — "Reading older than 24 h — add a current reading".
- **Honest labels**: the data badge reads "Prototype · pilot-entered reading (unverified)"; the hero states the reading is user-entered, not independently verified; deterministic arithmetic, not operational advice; "Not a prediction, closure forecast or operational instruction."; the corridor status strip says "not connected in this prototype — no closure forecast"; and the footnote says nothing is ordered, paid or dispatched.
- The old synthetic what-if buttons (`Tanker +12 h`, burn +20%, reset) were removed from the pilot hero. The hero is not shown before sign-in.

### Workspace (`#pilot-workspace`)

Visible only after sign-in. Header shows the signed-in email, tenant id and role, plus export, refresh and sign-out controls.

- **Manual reading form** (`#pilot-manual-form`) posts JSON to `POST /api/pilot/readings` with `site_id`, `measured_at` (ISO with timezone), `tank_capacity_l`, `fuel_level_l`, `burn_lph`, `reserve_l`, optional `next_delivery_at` / `next_delivery_l`, and a `delivery_confirmed` checkbox (labelled as a planning assumption; supplier not verified). Validation errors (`422`) are listed in `#pilot-row-errors`, and the reading is not saved.
- **CSV upload** (`#pilot-csv-form`) reads the selected file as text and sends it as raw `text/csv` to `POST /api/pilot/readings/import` (template header, UTF-8, max 500 data rows / 1 MB, atomic reject). Row errors are shown in `#pilot-row-errors` as "Row N: …" and no rows are stored.
- **Sites**: a button per site (`reading_count`) switches the selected site (`aria-pressed`) and reloads the hero, readings and exports for it.
- **Readings table**: up to 50 recent readings for the selected site — measured (AWST), stock, burn, reserve, runway, source, entered-by.
- **Audit trail**: recent pilot actions (`reading_manual`, `reading_csv_import`, `data_export`, `data_export_all`) and recent account events (logins, lockouts, provisioning, tenant-access denials) from `GET /api/pilot/audit`.
- **Exports**: `#pilot-export` links to `/api/pilot/sites/{site_id}/export.csv`; `#pilot-export-all` links to `/api/pilot/export.csv`. Both are hidden when there is nothing to export; the server appends an audit row per export.
- **Refresh** (`#pilot-refresh`) reloads sites, runway, readings and audit.
- All server-derived text is rendered with `textContent` / DOM construction (`createElement`), not HTML injection.

## Navigation and hidden surfaces

`atlas-navigation.js` renders a pilot-only header: **Runway · Readings · Audit** plus **Exit pilot view**. Pilot links point at `/?pilot=1#continuity?scope=mine`, `#readings?scope=mine` and `#audit?scope=mine`. Clicking Readings or Audit calls `window.AtlasIQ.pilotSection(...)`, which scrolls to the readings or audit section in the workspace (and focuses it); Runway scrolls to the top. On load, `#readings` / `#audit` hashes are handled the same way after sign-in.

Hidden from pilot navigation and blocked from initialising in pilot mode: command centre/map, source intelligence, operations, continuity demo engine, investigations, contingencies/resolve, executive reports, agent activity, Workflow Studio and historical replays. Guards live in `live-agents.js`, `workflows.js`, `workspace.js`, `map-controls.js` and `mining-map.mjs`; `mining.css` also hides legacy pilot-mode views.

The shared-token demo workspace (`/` without a pilot flag) is unchanged: it still loads the synthetic demo assessment through `/api/mining/demo` behind the shared workspace token.

## Honest claims boundaries

This is a **solo-built prototype**. Pilot readings are entered by the pilot account (manual form or CSV) and are **not independently verified**. Runway values are deterministic arithmetic on the stated reading assumptions — not a prediction, closure probability, forecast, measured saving or validated warning lead time. A confirmed-delivery runway assumes the stated delivery arrives as confirmed.

- No deployment and no real customer data on the live service yet; no customers, pilots, revenue or measured savings; no validated lead time.
- No action is ordered, paid, dispatched or messaged from this UI.
- Do not claim production readiness, real customer data, measured savings or validated lead time from this screen.
- Backups/restore, encryption at rest and in transit beyond reverse-proxy TLS, key management, data residency, retention/deletion and legal/privacy review remain open. Do not enter real site operational data until these are completed and reviewed.
- Account provisioning is via `pilot_admin`; the `member`/`admin` role does not change pilot route permissions yet.
- A pilot session never unlocks `/office/`, `/api/mining/*`, `/api/v1/*` or replay/workflow surfaces. With `ATLASIQ_PILOT_ONLY=true` those surfaces return `404`; with the flag off (default) `/office/` remains gated by the shared workspace token, not by a pilot session.

## Accessibility and responsive notes

- Layout is single-column below ~950 px (workspace) and ~900 px (hero); the manual form collapses to one column below 600 px. Hero numbers and assumptions stack in reading order.
- Login, entry status and row-error containers use text; status lines use `role="status" aria-live="polite"`. Site buttons use `aria-pressed`; the tank bar has a text `aria-label`.
- Badges (prototype, stale) are text, not colour alone; timestamps include AWST, and reading provenance is plain text.
- Form fields use visible `<label for>` associations; controls are real buttons/links. `prefers-reduced-motion` disables the tank-fill transition.
- No automated axe/contrast audit or real-device/browser testing has been recorded for this increment; treat the above as design intent, not a certified audit.

## Not in this increment

1. **Server-side route/API gating (available via `ATLASIQ_PILOT_ONLY=true`, not enabled by default).** The A6 flag is implemented and merged to `main`: when strictly `true`, `/office/` and `/office/*`, `/api/mining/*`, `/api/v1/*` (including workflow SSE and readiness), shared `POST /api/login` and the replay surfaces (`/evidence-replays`, `/sissingue-replay`, `/reroute-demo`, `/api/historical-replays`) return `404 {"error":"Not found","request_id":"<id>"}` for GET and POST regardless of shared or pilot cookies, while `/`, `/api/health`, `/assets/*` and `/api/pilot/*` keep working. Any value other than `true`/`false` fails startup closed. Default `false` preserves the shared-token synthetic demo unchanged. The deployed Render value is unknown/unverified and no deployment was changed; setting the flag is operator work covered by [pilot-deployment-checklist.md](pilot-deployment-checklist.md). Direct `/office/` is never pilot-session or pilot-admin gated: it is shared-token gated when the flag is off and `404` when it is on.
2. **Tokenless public access.** No new public routes; the existing demo workspace still requires the shared token.
3. **Real-world data protection and operations.** Backups/restore testing, application-level encryption at rest, key management, data residency, retention/deletion, monitoring and legal/privacy review.
4. **Deployment changes / live verification.** No deploy config, service restart, HTTPS origin, database permissions or `pilot_admin` runbook steps are changed here. Frontend login, CSV, runway and export now consume `/api/pilot/*`, but the deployed backend was not verified live in this increment. Setting `ATLASIQ_PILOT_ONLY=true` on Render and verifying the pilot-only checks is a separate operator step; see [pilot-deployment-checklist.md](pilot-deployment-checklist.md).
5. **Editable/resettable readings, duplicate detection, unit conversion or telemetry.** Readings are append-only; re-uploading a CSV creates new records. No background ingestion or live tank feed exists.
6. **Server-rendered pilot marker.** The `atlasiq-pilot-mode` meta hook is recognised but not emitted.
7. **Role-based differences in the pilot UI.** Both roles see the same tenant-scoped view.

## Verification (18 December 2026)

- **Frontend tests:** `node --test tests/frontend-*.test.cjs` → **58 pass, 0 fail** (31 pre-existing + 27 pilot tests in `tests/frontend-pilot-mode.test.cjs`: pilot nav/click interception, detection/storage exceptions, module guards, extracted `pilotRequest`/`loadPilotData`/`checkPilotSession`/`renderPilotHero`/`renderPilotWorkspace`/`pilotLogin`/manual/CSV submits/logout/pilotSection, HTML/CSS and honest-copy checks).
- **Backend regression:** `PYTHONDONTWRITEBYTECODE=1 OPENAI_API_KEY='' OPENAI_MODEL='' <venv>/bin/python -m unittest discover -s tests` → **503 tests OK** (the 14 `/api/pilot/*` route tests including cross-tenant denial remain green).
- **DOM-level integration harness (Node vm + fake DOM, not a real browser):** in pilot mode unauthenticated load called only `GET /api/pilot/session` and showed the login panel with hero/workspace hidden; authenticated load called exactly session → sites → site runway → readings?site_id&limit=50 → audit (no `/api/mining/*` or `/api/v1/*`), populated `#pilot-hours` (32.14), site label, unverified badge, stale badge, assumptions and readings table, and set export link `/api/pilot/sites/site-a/export.csv`; invalid login POST sent JSON + `X-AtlasIQ-Token` and showed "Invalid email or password."; manual 422 showed row-error strings; CSV 422 showed `Row 3: fuel_level_l cannot be more than tank_capacity_l` and sent `Content-Type: text/csv`; no synthetic demo endpoints were requested.
- **Local server smoke:** `mining_server` served `/` HTTP 200 (50,418 bytes) containing the pilot login/workspace/form IDs; `mining.js`, `mining.css`, `atlas-navigation.js` returned 200.
- **Rendered browser QA (HeadlessChrome 148 driven over raw CDP, against a fresh seeded local server; 23:34 AWST):** Python HTTP checks **39/39 passed**; browser checks **31/31 passed** with 10 full-page screenshots captured/inspected. Verified: pilot 401 shows login panel; wrong password shows error; correct login fetch order `login → sites → runway + readings → audit`; hero populated (34.38 h, tank fill 37.5%, reserve marker, 7 assumptions, delivery, imported note); manual 422 shows row errors; manual 201 updates hero to 30 h, resets form, refreshes export links/tables/audit; CSV 422 shows per-row errors; CSV 201 imports 2 rows; logout returns to login; **zero `/api/mining/demo` or `/api/v1/*` requests in pilot mode**; `?pilot=0` demo mode still works (15-link nav, demo API, 38.4 h). No console errors or CSP violations (only expected 401/422 network logs). Two minor bugs found and fixed in the follow-up: mobile ≤600 px manual-reading grid was overridden by `atlas-operations.css` `.fields` (selector strengthened); account-event timestamps (Unix seconds) rendered as 1970 dates (now converted to ms); logout now also clears the hidden session label. **Round-2 recheck after those fixes (fresh HeadlessChrome profile): 35/35 browser checks, 39/39 HTTP checks, 10 regenerated screenshots** — 390 px form single-column (328 px fields, scrollWidth 390, no overflow), account events show `18 Dec, 23:35 AWST`, logout clears the hidden label, and login/hero/manual/CSV/export/demo flows had no regressions.
- **Not verified here:** Safari/WebKit or real-device rendering, automated axe/contrast audit, deployed cloud behaviour, live `ATLASIQ_PILOT_ONLY` behaviour on Render, backups/encryption/legal. A6 gating tests (`tests/test_pilot_only_gating.py`, 11/11) run against the merged server; lead's Node-on-PATH run on pushed tree `50c74c7` before A8: 592 tests OK (0 skipped), frontend suite 88 pass; A8 full Python run on merged tree locally: 598 OK with 9 Node-dependent skips (Node absent); A8 changed no frontend. The gate remains undeployed; the live Render value is unverified. A8 response headers/request IDs/error-log tests: `tests/test_security_headers_logging.py` 6/6 pass; see [docs/ops-monitoring-runbook.md](ops-monitoring-runbook.md#8-security-headers-request-ids-and-error-logging-a8).
