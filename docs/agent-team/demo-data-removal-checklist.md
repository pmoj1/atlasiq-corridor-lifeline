# Demo-data removal checklist — production dashboard build (A442)

**Status:** BACKEND/DOCS ONLY checklist prepared 2026-12-22 AWST for the
frontend-backend link plan approved by Jaydeane at 21:44 AWST 22 Dec 2026.
**This is a checklist, not a frontend change, acceptance report or production
claim.** Frontend/UI/styles/templates remain parked for Codex and nothing in
`corridor_lifeline/dashboard_assets/`, `website/`, `desktop/` or `macos/` was
edited by A442. Backend/docs guard tests are in
`tests/test_production_honesty_guard.py`. Prototype only, synthetic data only,
**NOT YET READY FOR PILOTS** retained. Outreach remains **PAUSED since
Jaydeane 2026-12-21 02:08 AWST**.

## 1. Purpose and scope

Production/pilot builds must not ship or expose demo-only dashboard surfaces,
demo datasets presented as operational records, pre-filled demo inbox/access
codes, the shared demo login token, or fabricated customer/pilot claims.
Codex owns the frontend removals below; this document lists the concrete
repository artefacts and acceptance checks so the frontend change can be
reviewed against actual paths instead of assumptions. A442 does not modify
frontend files, `mining_server.py`, `scripts/atlasiq` or OpenAPI.

The backend guard is intentionally limited to **backend Python/scripts and
backend docs** (never frontend assets/UI/styles/templates). It is deterministic
and makes no network calls.

## 2. Guard scope and explicit allowlist

`tests/test_production_honesty_guard.py` scans:

- backend: `corridor_lifeline/**/*.py` (excluding `dashboard_assets/` and
  historical evidence fixtures), `scripts/**/*.py` and `scripts/atlasiq`;
- docs: `README.md`, `AGENTS.md`, `docs/**/*.md`, `docs/**/*.json`,
  `cli/**/*.md` and `deploy/**/*.md`.

Forbidden guards include fabricated customer/pilot claims (negated disclaimers,
targets, proposals and synthetic labels are not flagged), synthetic/demo data
presented as real/verified/production without a truthful label, demo inbox
codes or hardcoded six-digit/bypass code patterns in backend auth paths, and
secret-like key/token/private-key/credential patterns. The guard also checks
that the backend clearly labels its synthetic/demo mode and keeps legacy demo
routes behind the `ATLASIQ_PILOT_ONLY` gate.

**Allowlist (explicit and documented):**

- `scripts/seed_demo_tenant.py` — the A424 local-only synthetic demo tenant
  seed/reset script is explicitly allowlisted for labelled synthetic demo
  identity/email/tenant wording (`SYNTHETIC DEMO TENANT - ... (NOT REAL)`,
  `synthetic.demo.admin@example.invalid`, `SYNTHETIC_LABEL`, `"synthetic": true`).
  It uses a hidden/stdin password (no fixed password literal), is never
  imported or served by the production backend/frontend and must not be
  bundled into a production build. It is still scanned for secrets and
  hardcoded credential/code values.
- Existing local synthetic test/smoke fixtures
  `corridor_lifeline/pilot_backup_drill.py` and `scripts/load_check.py` use
  reserved `.invalid` identities only for local synthetic tests/checks and
  explicitly label themselves synthetic; they are not production data or
  downloadable demo accounts.

No other backend demo seed/identity is allowlisted. Any new synthetic demo
identity must carry explicit synthetic/NOT REAL labels and be reviewed; the
production backend must never hardcode the A424 demo email.

## 3. Dashboard demo artefacts Codex must remove or replace

The paths below are in `corridor_lifeline/dashboard_assets/` unless noted.
Codex should verify the final import/build graph, then remove them from the
production dashboard bundle and navigation (keep a clearly separated research
archive only if explicitly out of production scope).

### 3.1 Demo-only pages, simulators and replay bundles

- [ ] `dashboard_assets/reroute-demo.html`, `dashboard_assets/reroute-demo.js`,
  `dashboard_assets/reroute-demo.css` — mock rerouting simulation with fictional routes,
  simulated permit/authority text and mock notifications; remove from the
  production bundle and route map.
- [ ] `dashboard_assets/sissingue-replay.html`, `dashboard_assets/sissingue-replay.js`,
  `dashboard_assets/sissingue-replay.css`, `dashboard_assets/sissingue-regional.js`,
  `dashboard_assets/sissingue-value.js` —
  recorded historical replay/value-case assets; remove from the production
  dashboard bundle and do not link `/sissingue-replay`.
- [ ] `dashboard_assets/evidence-replays.html`, `dashboard_assets/evidence-replays.js`,
  `dashboard_assets/evidence-replays.css` — historical replay workspace; remove from production
  navigation/build and do not fetch `/api/historical-replays`.
- [ ] `dashboard_assets/office/` — React virtual-office demo workspace
  (`office/index.html`, `office/assets/index-DUnd5YMf.css` and related built
  assets); remove from the production pilot dashboard bundle and remove
  `/office/#overview`, `/office/#investigations`, `/office/#office` links.
- [ ] `dashboard_assets/mining.html`, `dashboard_assets/mining.js`,
  `dashboard_assets/mining.css`, `dashboard_assets/mining-map.mjs`,
  `dashboard_assets/mining-world.geojson` — legacy demo shell includes
  `loadDemo()`, `/api/mining/demo`, the `reset-demo` control, `/api/login`
  shared-token form and synthetic geodata; replace the production entrypoint
  with a pilot-only shell or remove these demo-only pieces. In particular
  `mining.js` must not ship `loadDemo`, `reset-demo` or `/api/mining/demo`
  fetches.
- [ ] `dashboard_assets/atlas-navigation.js` — remove demo/legacy navigation
  entries and route keys (`evidence-replays`, `sissingue-replay`,
  `reroute-demo`, `/office/#overview`, `/office/#investigations`,
  `/office/#office`) and remove the `?pilot=0` / Exit-pilot switching back to
  the demo workspace; keep only production-supported pilot links
  (`Runway`, `Readings`, `Audit` or later approved `/api/pilot/*` views).

### 3.2 Shared legacy workspace assets to audit before shipping

- [ ] Audit `workspace.js`, `app.js`, `planning.js`, `agent-dashboard.css`,
  `app.css`, `atlas-glass.css`, `atlas-operations.css`, `map-controls.js`,
  `map-controls.css`, `monitor.js`, `live-agents.js`, `formatters.js`,
  `context.html`, `context.js`, `earth.html`, `earth.js`, `locations.html`,
  `locations.js`, `operations.html`, `road.html`, `road.js`, `road.css`,
  `weather.html`, `weather.js`, `weather.css`, `workflows.js`, `studio.css`.
  If an asset is only consumed by the removed `/office` app or legacy demo
  shell, remove it from the production bundle. If shared with the pilot view,
  keep only the pilot-required parts and confirm it makes no
  `/api/mining/*`, `/api/v1/*`, `/api/historical-replays`, `/api/login` or
  `/api/mining/demo` requests and contains no demo datasets.
- [ ] Keep and verify the production pilot portal assets (`pilot.html`,
  `pilot.js`, `pilot.css`) against the existing `/api/pilot/*` contract; they
  must not add a demo fallback, fabricated values or legacy nav links.
- [ ] Remove/exclude demo launchers and demo-only distributables from the
  production package path: repo-root `Start Mining Demo.command` (and, if
  packaged for production, demo-only launcher/deploy files such as
  `Start Corridor.command`, `deploy/mining-demo/` and `website/` demo pages —
  Codex/operator to confirm packaging boundary; not edited by A442).

### 3.3 Demo routes, login shortcuts and bundled data

- [ ] Ensure the production dashboard never requests or links legacy/demo
  surfaces: `/office*`, `/api/mining*`, `/api/mining/demo`, `/api/v1*`,
  `/api/login`, `/api/historical-replays`, `/evidence-replays`,
  `/sissingue-replay`, `/reroute-demo`. Production backend must run with
  `ATLASIQ_PILOT_ONLY=true`, under which the existing backend gate returns
  404 for these demo routes.
- [ ] Remove any pre-filled demo login fields, demo inbox/verification code
  flows, six-digit demo code hints, shared demo access-token login form
  (`access-token` / `/api/login`) or `?pilot=0` demo fallback from the
  production dashboard. Production sign-in uses `GET /api/pilot/csrf` then
  `POST /api/pilot/login` with the pilot session cookie; sign-out/logout and
  data views use only `/api/pilot/*`.
- [ ] Do not bundle the A424 synthetic seed or its reserved demo identity in
  production frontend assets/build output; keep any explicitly labelled
  synthetic demo mode out of the production entrypoint. Production displays
  real tenant-authorized API data only and shows honest empty/unavailable/error
  states instead of demo placeholders.
- [ ] Remove bundled demo geodata/replay JSON/JS fixtures and any hardcoded
  demo incidents, routes, vehicles or site names from production JS bundles;
  confirm production UI copy has no fabricated customers, pilots, licences,
  prices, endorsements or "live" claims.

## 4. Production build acceptance checks (Codex)

- [ ] Production build output and asset manifest contain none of the removed
  demo files above; searching the built bundle for `reroute-demo`,
  `sissingue-replay`, `evidence-replays`, `/office/`, `loadDemo`,
  `reset-demo`, `/api/mining/demo`, `/api/login`, `/api/historical-replays`
  returns zero production references.
- [ ] Entry navigation exposes only pilot/approved production views and makes
  no network requests outside `/api/health`, `/api/ready`, `/api/pilot/csrf`,
  `/api/pilot/*`; verify with browser/network log or harness and record exact
  checks/counts.
- [ ] Sign-in/logout/session work through `/api/pilot/*`; no demo inbox/code,
  fixed credential, demo email prefill or shared token remains in the
  production UI or bundle.
- [ ] Backend production configuration has `ATLASIQ_PILOT_ONLY=true`; demo
  routes return 404; `/api/pilot/*` remains tenant-isolated; `/api/health` and
  `/api/ready` retain explicit synthetic/pilot mode labels.
- [ ] Run the frontend build/tests and `/api/pilot` smoke checks after
  removal; report exact commands, counts and any unresolved failures
  honestly. Keep `NOT YET READY FOR PILOTS` until founder gates and final
  acceptance are cleared.

## 5. A442 verification and limits

- **Files changed by A442:** ONLY new
  `tests/test_production_honesty_guard.py` + this new checklist +
  `AGENT-COMMS.md` DONE and own `TASK-BOARD.md` row Done. **0 frontend/UI/
  styles/templates files, 0 `mining_server.py`/`scripts/atlasiq`/OpenAPI/
  sibling files/rows changed.**
- **Guard tests:** deterministic synthetic/local self-checks plus read-only
  repository scans; no network, no provider calls, no secrets printed/reproduced.
- **Honest limits:** the guard is a focused static policy guard, not a full
  semantic/NLP proof, secret-history scan, frontend build test or legal
  review; frontend removals above remain Codex work and must be verified in the
  production build. No deployment/DNS/secrets/spending/signups/provider calls/
  package installs/email/buyer contact. **NOT YET READY FOR PILOTS.**
