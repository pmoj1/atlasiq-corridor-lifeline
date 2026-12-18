# Pilot-mode UI (runway-first workspace)

**Status:** frontend increment implemented and tested (P0 task 10, chief-of-staff loop, 18 December 2026); Codex CLI review findings addressed; awaiting Bianca QA and rendered browser check.
**Scope owner:** OpenCode (lead build), Bianca QA. **Docs:** this file + a short README section.
**Historical scope note:** this report describes the original `d512c93`
frontend-only demo checkpoint. Its “unwired”/next-task statements below are
checkpoint history, not the current backend status. The later local
[/pilot tenant portal](pilot-portal.md) and [HTTP wiring](pilot-api-wiring.md)
now have separate tests and [rendered fixture evidence](pilot-portal-browser-qa.md).
Legacy `?pilot=1` still uses synthetic demo APIs; it is not the tenant portal.
Neither increment establishes customer-data release or deployment approval.

## Purpose

A pilot fuel manager should land on the number that matters — **hours of fuel left before the minimum reserve** — with the assumptions that produce it visible beside the outputs. The existing workspace is a command-centre prototype with agents, workflows, office, investigations, replays and maps in the navigation. Pilot mode hides that sprawl for the pilot user without deleting it: the surfaces stay in the codebase behind the founder/admin default until a paid pilot justifies more.

This is a UI increment only. It changes no backend routes, no auth model and no stored data.

## Activation and exit

Pilot mode is opt-in via the workspace root `/`:

- `/?pilot=1` turns pilot mode on. The same state is reachable at `/#continuity?scope=mine&pilot=1`.
- The flag is persisted per browser tab in `sessionStorage`, so a reload or in-tab navigation keeps pilot mode; a new tab starts in the default workspace.
- `?pilot=0` exits pilot mode for that tab.
- The frontend also recognises a future server-rendered marker, `<meta name="atlasiq-pilot-mode" content="on">`. Today nothing renders that meta tag; it is a hook for Bianca's server/auth wiring task, not an active server feature.
- No server-side enforcement exists in this increment: pilot mode is a client-side presentation and navigation guard. A user who knows the URLs can still reach other workspace pages and call existing APIs.

## What the pilot user sees

Pilot landing is `/#continuity?scope=mine`, scoped to the single fictional demonstration mine (no real site or customer data is loaded in this increment), with a **runway hero** at the top:

- Large **hours of fuel before minimum reserve**.
- Estimated **date and time (AWST)** when the tank reaches reserve, derived from the current stock and burn rate.
- **Tank level vs capacity bar** with a reserve line. If capacity is not supplied, the bar is scaled to current stock and labelled so.
- **Assumptions visible beside the outputs:** current stock, burn L/h, reserve, capacity, next planned delivery, and illustrative exposure.
- **Scenario timestamp / "last updated"** with a stale badge when the timestamp is older than 24 hours.
- **Synthetic demonstration data** is labelled on the hero itself.

The page heading is replaced by the runway hero ("Fuel runway"). No 0–100 risk score is shown in this workspace; the hero carries the boundary text "Not a prediction, closure forecast or operational instruction."

## What is hidden or frozen in pilot mode

Navigation is rendered pilot-only with three destinations:

| Pilot destination | Route | What it covers |
| --- | --- | --- |
| Runway | `continuity` | Fuel runway hero, assumptions, what-if scenarios |
| Options | `resolve` | Contingency comparison and recorded reviewer decisions (no orders sent) |
| Briefing | `executive` | Assessment, assumptions and review/export (no agent or external-feed panels) |

Hidden from pilot navigation and blocked from initialising / issuing API calls in pilot mode:

- agent activity and the virtual office (`office/`),
- Workflow Studio,
- investigations,
- source intelligence,
- mining operations & dependencies,
- command map / map controls,
- historical replays.

The guards live in `live-agents.js`, `workflows.js`, `workspace.js`, `map-controls.js`, `mining-map.mjs`, with pilot-only navigation rendered by `atlas-navigation.js`. This is a frontend guard, not an authorisation boundary. **Direct `/office/` URL gating and blocking agent/workflow APIs server-side remain server/auth wiring for Bianca's next task.**

## What-if scenarios and calculation source

One-tap buttons on the hero compute the same deterministic scenarios:

- tanker **+12 h**, **+24 h**, **+48 h**,
- burn **+20%**,
- **reset to demo baseline**.

Each button calls the existing deterministic `POST /api/v1/continuity/scenarios` endpoint (`corridor_lifeline/api_v1.py`) — no new calculation engine is introduced, and no scenario is a prediction or closure forecast. Results replace the hero outputs and keep assumptions visible; resetting restores the labelled synthetic baseline.

## Honest claims boundaries

This is a **solo-built prototype** using **synthetic demonstration data**. The scenario figures are deterministic arithmetic on stated assumptions, not a forecast, a closure probability, a measured saving or validated warning lead time.

- No customers, no pilots, no revenue, no backers yet.
- No action is ordered, dispatched, purchased or messaged from this UI; Contingencies records human decisions only.
- No real customer data is loaded or present in this increment.
- Do not claim real customer data, measured savings, validated lead time or production readiness from this screen.
- Pilot mode does not make the shared-token development deployment safe for customer operational data. Do not enter real site data until per-user auth, tenant isolation, HTTP wiring and backup/restore are complete.

## Accessibility and responsive notes

- The stylesheet targets a single-column layout that works down to **390 px** width (phone) with the hero number and assumptions stacked in reading order.
- Scenario controls are real buttons with text labels (not icon-only), tab-reachable, and keep visible focus styling.
- Status and stale badges are text, not colour alone; the runway hero and assumption values are plain text with units.
- Meaningful date/time values include AWST and an explicit "last updated" label.
- Automated accessibility/axe and real-device testing have not been run in this increment; treat the notes above as the design intent, not a certified audit.

## Not in this increment / next wiring

1. **HTTP auth + ingestion wiring** — `corridor_lifeline/tenant_auth.py` and `corridor_lifeline/fuel_ingestion.py` exist as tested stdlib cores only; neither is wired to `MiningService` HTTP routes. Bianca's next task wires them behind the existing Host/Origin/CSRF checks; the shared workspace token still gates the server today.
2. **Server-side route and API gating** for `/office/`, agent/workflow APIs and other hidden surfaces. The client-side pilot guard is bypassable by URL; real enforcement needs server/auth wiring.
3. **Real measured readings vs scenario assumptions.** The pilot hero still displays the labelled synthetic demonstration baseline unless a scenario is applied; there is no live tank reading, telemetry or customer feed. Real readings will arrive only through the wired manual/CSV ingestion path.
4. **CSV upload UI, editable assumptions, audit trail and export controls.** `fuel_ingestion.py` provides template parsing, row errors, runway and audit-record helpers, but no upload form or route is exposed in the UI yet.
5. **A server-rendered pilot marker.** The `<meta name="atlasiq-pilot-mode" content="on">` hook is recognised but not emitted by any template yet.

## Why the backend cores are not used yet

`tenant_auth.py` provides PBKDF2-HMAC-SHA256 password hashing, hashed session tokens, lockout, `require_tenant` isolation and auth audit. `fuel_ingestion.py` provides CSV template/parse, row-level plain-English validation, deterministic runway with the confirmed-delivery rule, export and audit-record helpers. Both modules are deliberately unwired: pilot data must not touch a server until per-user sessions and tenant isolation gate the routes. This UI increment therefore ships the runway-first presentation against existing endpoints and synthetic data only.

## Verification notes (18 December 2026)

Run from the repo root in the implementation clone on top of `21d7a2e`:

- **Backend regression:** `PYTHONDONTWRITEBYTECODE=1 OPENAI_API_KEY='' OPENAI_MODEL='' <venv>/bin/python -m unittest discover -s tests` → **489 tests OK** (no backend files changed).
- **Frontend regression:** `node --test tests/frontend-*.test.cjs` → **31 existing tests + 15 new pilot-mode tests = 46 pass, 0 fail** (see `tests/frontend-pilot-mode.test.cjs`).
- **Syntax:** `node --check` passed for `mining.js`, `atlas-navigation.js`, `workspace.js`, `workflows.js`, `map-controls.js`, `live-agents.js`, `mining-map.mjs`.
- **Local server smoke:** `mining_server` served `/` (HTTP 200, 46,659 bytes) with `#pilot-hero` and the five scenario buttons present; all nine affected JS/CSS assets returned 200. With the page token + Origin/CSRF headers, `POST /api/v1/continuity/scenarios` returned 201 for +12 h tanker delay (38.4 h runway, 21.6 h modelled interruption, A$540,000 illustrative exposure) and burn +20% (32 h runway, 16 h interruption, A$400,000 exposure). No live paid model call was made.
- **Codex CLI reviewer:** reviewed the uncommitted diff read-only; three blocking defects fixed before this record — explicit `?pilot=1` now works when `sessionStorage` throws; Reset to demo baseline now works while assumptions are dirty; one-tap what-ifs now apply to the saved baseline scenario rather than being cumulative. Reviewer wording concerns ("Act before…", "entered [timestamp]", unavailable-vs-not-reached) were also fixed.
- **Not verified here:** rendered browser/WebKit interaction, contrast/axe accessibility audit, mobile device check, deployed cloud behaviour, server-side route gating, wired per-user auth/ingestion. Bianca QA and the next HTTP wiring task cover those.

The increment covers: pilot-mode detection and tab persistence (including storage-exception handling), pilot-only navigation and blocked initialisation of hidden surfaces, hero fields/labels/assumptions/timestamp/stale badge, non-cumulative what-if flows, dirty-state and unavailable-result wording, honest-claim strings and synthetic-data labelling, and default demo-mode preservation.
