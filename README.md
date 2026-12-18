# AtlasIQ

AtlasIQ connects global disruption evidence to operational decisions. It combines an interactive intelligence map, source monitoring, evidence-linked AI investigations, mining supply continuity calculations and a recorded human decision workflow.

The application is a working, cloud-hosted, single-workspace demonstration under active development. Real external evidence and genuine model execution are kept separate from the explicitly synthetic mine, inventory, suppliers and financial assumptions. Customer production readiness is not claimed.

## Sissingué financial value case

Open **More → Sissingué replay** at `/sissingue-replay`. The main view compares the potential value of prepositioning suitable higher-grade feed before a haulage disruption with its incremental costs. Editable downside/base/upside examples produce modeled quarterly contributions of approximately **−US$52k / US$149k / US$398k**. These are assumption-based examples, not measured historical savings. The grade-only model holds processing volume constant, exposes costs and break-even, and leaves permanent savings unknown. Supporting company evidence and regional rainfall remain available separately. See the [financial method and assumptions](docs/sissingue-value-case.md), [source evidence](research/sissingue-replay/README.md) and [publication ledger](agents/GITHUB_PUBLICATION.md).

## Fictional rerouting workflow

The [rerouting prototype](docs/rerouting-fictional-demo.md) is available through **More → Rerouting demo** at `/reroute-demo`. Simulate a blocked road, compare fictional detours against vehicle limits, prepare an application, record simulated approval/refusal and create a mock driver notification. Every input and decision is simulated; no permit is issued and no message is sent. [Open the deployed demo](https://atlasiq-cloud.onrender.com/reroute-demo) after workspace sign-in. [Code checks and cloud verification](docs/rerouting-fictional-demo.md#cloud-deployment-verified---14-december-2026) cover this increment.

[View the fictional workflow screenshots](docs/screenshots/rerouting-demo/README.md). The prototype uses browser memory and resets on reload; it does not create a real operational case.

## Updated interface and system guide

The [12-page illustrated system guide](docs/guides/AtlasIQ_System_Guide.pdf) uses only fresh screenshots captured on **13 December 2026** from the updated app. See the [full screenshot gallery and capture notes](docs/screenshots/current-20261213/README.md). Recorded work, idle agents and synthetic operational figures are labelled; screenshots are not current worker-status indicators.

## macOS cloud app and GitHub downloads

All main and secondary destinations now share the same glass navigation, system typography and rounded controls, including Map, Operations, Sources, Continuity, Contingencies, Reports, Workflows and agent settings. The virtual office remains available. It scales automatically to the window without a sizing toolbar or enclosing card; select a character to inspect their work. The [office rendering verification and native screenshot](docs/office-rendering-fix.md) document the latest repair. See the [updated design directive](docs/AtlasIQ_Unified_Glass_UI_Directive.md) and [route-by-route verification](docs/unified-glass-ui-verification.md).

![Operations with the same AtlasIQ glass shell](docs/screenshots/current-20261213/operations.png)

The [minimal workspace](https://atlasiq-cloud.onrender.com/office/#overview) brings investigations and the virtual office into a simpler navigation. Blocked cases now offer **Answer questions**, with durable **Save answers** and **Save and resume** controls. Findings, Sources and Activity are separate tabs; detailed logs open on demand. User statements remain distinct from verified external evidence. An exhausted case can explicitly start a bounded follow-up using saved answers, without resetting the original case or shared daily allowance. See [implementation and verified limits](docs/minimal-workspace-verification.md).

![Current AtlasIQ overview with saved cases](docs/screenshots/current-20261213/overview.png)

AtlasIQ has a native macOS cloud client for Apple Silicon and Intel Macs running macOS 13 or later. The app connects to a separately deployed HTTPS AtlasIQ server, so closing the app does not stop cloud monitoring. [GitHub Releases](https://github.com/pmoj1/atlasiq-corridor-lifeline/releases) distributes the DMGs and checksums; GitHub hosts the source and build pipeline. GitHub Pages is static hosting and does not run this Python backend.

The [cloud workspace](https://atlasiq-cloud.onrender.com) runs on a paid Render instance with persistent storage. Download the [Apple Silicon DMG](https://github.com/pmoj1/atlasiq-corridor-lifeline/releases/download/desktop-v0.3.0/AtlasIQ-0.3.0-macOS-arm64.dmg) or [Intel DMG](https://github.com/pmoj1/atlasiq-corridor-lifeline/releases/download/desktop-v0.3.0/AtlasIQ-0.3.0-macOS-x86_64.dmg). The current DMGs are **development previews, ad-hoc signed and not Apple-notarized**. No credentials or database are bundled. First launch asks for `https://atlasiq-cloud.onrender.com` and uses the server's normal workspace-token login. Retrieve the access token privately from the service's Render environment; never put it in a URL or GitHub.

Three automatic cloud investigations completed with four recorded provider receipts each by 19:43 AWST on 12 December 2026. Automatic analysis is enabled with an eight-attempt UTC-day allowance. Cloud case persistence across redeployment and work with the Mac app closed were verified. See the [release verification and remaining limits](docs/desktop-cloud-release.md), [desktop connection instructions](desktop/macos/README.md), [cloud configuration](deploy/render/README.md), and [independent source review](docs/desktop-cloud-review.md).

![Native Mac app connected to the live cloud Agent Office](docs/screenshots/current-20261213/office.png)

## Agent command centre

![AtlasIQ native office command centre](docs/screenshots/current-20261213/office.png)

The command centre adapts the native React office renderer and original pixel artwork from [W17ANT/Claude-Office](https://github.com/W17ant/Claude-Office), pinned to revision `54766ef46dc755bdcaf88cfb7e049920f61ac270`. The current build adds a Chief of Staff above Atlas Prime and eight specialist executors. Characters and role cards expose the execution type, task, evidence, review feedback and blockers. Working states come from current backend tasks. Short movements can also represent newly recorded handoffs, labelled as recorded activity; selecting historical work never makes a character work again.

Open **http://127.0.0.1:8780/office/** after starting the service. Existing operational tools remain available through the office navigation and the original shared workspace at **http://127.0.0.1:8780/**. Opening the office reads cached telemetry. Its explicit controls create, pause, resume or cancel an investigation; merely viewing it starts no model request or provider fetch. The upstream terminal controls, hooks, simulated chatter, random incidents, audio and restricted television-show artwork are excluded. See [integration and verification](docs/claude-office-integration.md) and [independent source review](docs/claude-office-review.md).

## Chief of Staff supervision

The Chief of Staff records acceptance questions, delegates specialist work through Atlas Prime, checks returned evidence and calculations, and issues targeted revisions when a correctable defect remains. SQLite stores tasks, dependencies, attempts, review decisions and events. Default investigations have three review cycles, 32 tasks and a five-minute execution allowance. Missing evidence, repeated failure, indeterminate external work or an exhausted allowance produces an explicit stopped/waiting state.

The ten logical roles are **Chief of Staff, Atlas Prime, Sentinel, Vanguard, Navigator, Supply, Quant, Oracle, Resolve and Auditor**. Supervision and scheduling are deterministic. Specialist executors inspect cached environmental, news and transport records or run the existing resource, financial, sensitivity and contingency tools. They are not ten continuously running models. Optional paid mode adds question-specific Chief model review and an independent model Auditor through the existing shared LiveAgents service.

The paid path preserves the saved daily allowance, currently eight attempts per UTC day, with failures counted. A Chief case defaults to at most four model requests and a 32,000-token accounting allowance. It does not silently buy more calls for every specialist or revision. Existing assessment-AI controls remain separate; these limits are not an account-wide monetary budget.

The automatic observer checks recorded model outcomes every five seconds, queues bounded post-run reviews and keeps a durable seen/baseline ledger. It reviews existing results, including the newest startup historical result; it does not prove that the Chief approved an earlier run before execution or initiate fresh paid analysis itself.

Use the office control panel to submit a brief, inspect question coverage and revisions, or recheck current cached evidence. A recheck records revised inputs and pauses the case until explicit Resume. Completion refers to the listed acceptance questions. Unrestricted research coverage of an arbitrary free-text brief is not established. The semantic Chief/Auditor path has now completed a real WA road-source investigation with four recorded OpenAI receipts. Its accepted answer distinguished retrieval time from the missing observation time. An earlier synthetic model attempt failed validation and remains visible; scenario quantities are supplied by deterministic calculation artifacts, while synthetic model prose stays qualitative.

See [implementation, role roster and acceptance status](docs/chief-of-staff-implementation.md) and [independent review](docs/chief-of-staff-review.md). The current local checks pass 426 backend tests, 26 existing frontend checks and 16 native Office checks. Desktop/mobile controls and recorded handoff movement were inspected in the browser. See the report for dated model receipts and publication status.

![Current source provenance view with separate retrieval time](docs/screenshots/current-20261213/source-provenance.png)

## What the system does

| Workspace | Working capability | Evidence and boundary |
| --- | --- | --- |
| Command/map | MapLibre GL JS, deck.gl overlays, Turf bounds, layer controls, source inspector, geographic bookmarks and global/Australian navigation | Detailed OpenFreeMap cartography; actual overlay coverage varies by provider. Synthetic assets/routes are marked. |
| Intelligence | Cached source records, timestamps, health, coverage, errors and source links | Occurrence, ingestion and retrieval times remain distinct; missing or stale data remains visible. |
| Agent activity | Chief supervision, ten logical roles, question coverage, tasks/revisions, source services, recorded model investigations and receipts | Deterministic/tool work and optional model reasoning are labelled separately. Paid allowance and human review remain enforced. |
| Operations | Mine, port, supplier, route, resource, shipment and dependency records | Supplied demonstration operations are fictional; no customer telemetry is connected. |
| Continuity | Fuel runway, reserve threshold, delivery/burn scenarios, interruption, sensitivity and financial exposure | Deterministic calculations from explicit assumptions; no calibrated closure or loss prediction. |
| Investigations | Source-grounded live-feed investigation and assessment investigation tools | Accepted findings retain source IDs and recorded context; rejected or failed runs remain in history. |
| Resolve | Contingency comparison and immutable assessment-linked reviewer decisions | Human review records only; no purchase order, payment, route instruction or dispatch is sent. |
| Workflow Studio | Backend node registry, saved definitions, immutable published versions, durable runs, event stream, cancellation and approval checkpoint | Local deterministic workflow foundation. The full React Flow/Temporal target architecture remains unfinished. |
| Executive | Assessment, assumptions, source context and review/export | Scenario outputs are labelled; historical AI results remain historical. |

![Current Australia map crop; source coverage varies](docs/screenshots/current-20261213/map.png)

## Real feeds and their coverage

Free public connections require no provider account for the implemented evaluation scope. Their availability and commercial-use rights must still be reviewed before a customer release.

- **USGS:** worldwide earthquake context; an earthquake record does not establish mine impact.
- **GDACS and NASA EONET:** disaster reports and available provider hazard geometry. Point reports never become invented flood perimeters. Failed or missing polygons remain unavailable or stale.
- **Open-Meteo forecast services:** configured Australian reference locations plus illustrative mining reference locations. These are forecast outputs at selected points, not complete nationwide observations or mine sensors.
- **Main Roads Western Australia:** available public road notices with source references. Coverage is WA and source-dependent.
- **ADSB.lol:** bounded Perth-area aircraft observations, approximately 250 nautical miles. This is not global aircraft tracking or a customer fleet feed.
- **GDELT Events:** bounded machine-coded news/event metadata and locations. Event date, ingestion and retrieval may differ; locations do not verify operational incidents.
- **OpenFreeMap:** global basemap detail, including Australian streets. Basemap roads/railways do not establish current operating status.

![Australian intelligence map](docs/screenshots/current-20261213/map.png)

Live vessel tracking, private fleets, mine inventories and verified rail operations are not connected. The map can navigate globally while individual overlays have narrower coverage. Source rights, attribution and gaps are documented in [free-feed verification](docs/free-feed-verification.md), [hazard verification](docs/hazard-source-verification.md) and [map integration](docs/map-stack-integration.md).

## Genuine AI execution

Sentinel examines a bounded snapshot of cached real-source records using read-only tools. Auditor checks findings against that recorded evidence. The backend validates evidence IDs and unsupported authority claims before accepting a result. The system stores actual tool events, provider response identifiers and reported token usage; it does not invent costs or successful runs.

![Current Activity view of a recorded post-run review](docs/screenshots/current-20261213/investigation-activity.png)

The verified history now includes five recent completed real investigations, each with four actual OpenAI receipts. Earlier failures remain recorded. This office integration does not require a new paid test or change the configured budget. Current state and daily use should be read in the app rather than inferred from a screenshot. See [live investigation repair evidence](docs/live-agents-repair-verification.md).

Configure `OPENAI_API_KEY` and `OPENAI_MODEL` in the server environment or the loopback-only private connection panel. Never commit credentials. Both configuration and a successful real run are needed to verify access; historical success does not verify a replacement key. Automatic investigations are enabled separately, have a configurable daily attempt cap and count failures. Each live-feed attempt makes at most four model requests. The cap resets at UTC midnight, which is 08:00 in Perth, and is not an account-wide monetary budget. Explicit assessment AI requests have separate controls. Free source feeds do not make OpenAI calls free.

## Run locally

Python 3.12 is recommended. The original corridor CLI supports Python 3.10+. From a clone of this repository:

```sh
make setup
make dev
```

`make dev` runs the application on port 8780 with point-weather monitoring explicitly requested. Other source monitors and model automation expose separate controls; inspect their actual enabled state. A service restart pauses automatic model execution. Keep the process running and the computer awake for local monitoring.

To start without explicitly enabling the point-weather monitor:

```sh
.venv/bin/python -m corridor_lifeline.mining_server --port 8780
```

Use `ATLASIQ_DATA_DIR` to select a private persistent directory outside the checkout. Default demonstration storage is under `output/mining/`. The checked-in office assets are ready to serve; Node is needed only to rebuild the office frontend. Rebuild instructions and pinned dependencies are in [the office integration](integrations/claude-office/README.md).

The original Australian corridor/weather/satellite workspace remains available separately through `Start Corridor.command` on port 8770. Its explainable rule score is not a calibrated probability of closure. See [historical setup and source contracts](BUILD_HISTORY.md#existing-corridor-prototype), [fixture provenance](fixtures/README.md) and [project file guide](PROJECT_FILES.md).

## Pilot-mode UI

Pilot mode is a runway-first workspace for fuel managers wired to the `/api/pilot/*` routes (see [docs/pilot-api-wiring.md](docs/pilot-api-wiring.md)). Activate it on the workspace root with `/?pilot=1` (hash flags are also recognised); it persists per tab in `sessionStorage`, `?pilot=0` exits, and a future `<meta name="atlasiq-pilot-mode" content="on">` marker is recognised. Unauthenticated visitors see a pilot sign-in form (email + password, no public sign-up; accounts are provisioned with the `pilot_admin` CLI) that posts to `POST /api/pilot/login` and uses the `atlasiq_pilot_session` cookie. After sign-in the page loads tenant-scoped data from `GET /api/pilot/sites`, `/api/pilot/sites/{site_id}/runway`, `/api/pilot/readings?site_id=...&limit=50` and `/api/pilot/audit` — no `/api/mining/*` or `/api/v1/*` calls are made in pilot mode and no synthetic demo values are substituted.

The hero shows hours of fuel before minimum reserve from the latest ingested reading, the modelled AWST reserve time, tank level vs capacity with a reserve line, visible assumptions (stock, burn, reserve, capacity, next delivery confirmation, physical empty, source/reading id, confirmed-delivery runway when present), measured/imported timestamps, who entered it, a stale >24 h badge, and explicit prototype/unverified labels. The workspace provides a manual reading form (`POST /api/pilot/readings`), CSV upload (raw `text/csv` to `POST /api/pilot/readings/import`, max 500 rows / 1 MB, atomic reject with row errors), a site switcher, readings table, audit trail (pilot actions + recent account events), CSV export links and refresh. Navigation is reduced to Runway · Readings · Audit plus Exit pilot view; legacy demo views (command/map, intelligence, operations, continuity demo engine, investigations, contingencies, reports, agents, workflows, replays) are hidden and initialisation-guarded in pilot mode. The shared-token demo workspace at `/` without the pilot flag is unchanged by default; with `ATLASIQ_PILOT_ONLY=true` its legacy APIs return `404` (see below). Details: [docs/pilot-mode-ui.md](docs/pilot-mode-ui.md) and [docs/pilot-ui-integration.md](docs/pilot-ui-integration.md).

For any real pilot deployment, set `ATLASIQ_PILOT_ONLY=true` on the server. Server-side pilot-only mode (available on the cloud and local entrypoints; strict `true`/`false`, any other value fails startup closed) returns `404 {"error":"Not found","request_id":"<id>"}` for `/office/`, `/api/mining/*`, `/api/v1/*` (including workflow SSE), shared `POST /api/login` and replay surfaces, while `/`, `/api/health`, `/assets/*` and `/api/pilot/*` keep working. Default `false` preserves the synthetic demo. The flag does not deploy anything, and the live Render value is unverified: follow [docs/pilot-deployment-checklist.md](docs/pilot-deployment-checklist.md).

Open **`/pilot`** for the [separate tenant reading portal](docs/pilot-portal.md): per-user sign-in, manual readings, atomic CSV validation/import, site runway and CSV export. It never falls back to demo data or starts legacy APIs. [Rendered local QA](docs/pilot-portal-browser-qa.md) uses disposable synthetic accounts/readings only; this portal remains gated against real customer-data use.

Runway is calculated **from the reading's `measured_at`**, using stated constant burn and delivery assumptions—not a guarantee of remaining fuel now. Missing/stale readings must remain visible. The [claims register](docs/pilot-claims-register.md) records evidence boundaries and unresolved commercial gates. Local backup helpers and a synthetic WAL/restore drill are documented in [backup/history continuation](docs/agent-team/backup-history-continuation.md); they are not scheduled encrypted offsite backups or proof of production recovery. No deployment, operational sending or customer-data processing is authorized by this increment.

### Pilot API wiring

The P0 task 8/9 backend increment adds a separate `/api/pilot/*` namespace for per-user pilot accounts and fuel readings; the full contract is in [docs/pilot-api-wiring.md](docs/pilot-api-wiring.md). Accounts are provisioned with `python -m corridor_lifeline.pilot_admin` through a hidden password prompt (minimum 12 characters, never a CLI argument). Sessions use the `atlasiq_pilot_session` cookie, and pilot data is stored in `pilot.sqlite3` beside the auth database in `ATLASIQ_DATA_DIR`.

This is a new namespace, not a replacement for existing auth. `POST /api/login` with the shared workspace token still gates `/api/mining/*`, `/api/v1/*`, `/office/`, replays and workflow SSE by default, and those surfaces remain synthetic demo routes that do not read pilot tables. A pilot session does not authorise them, and the shared-token cookie does not authorise `/api/pilot/*`. Direct `/office/` remains shared-token gated with no pilot-session admin separation; with `ATLASIQ_PILOT_ONLY=true` it (with the other legacy surfaces) returns `404` in pilot-only mode. See [docs/pilot-api-wiring.md](docs/pilot-api-wiring.md) and [docs/pilot-deployment-checklist.md](docs/pilot-deployment-checklist.md).

Every pilot query is scoped by the session's `tenant_id`, and another tenant's identifiers return `404`; CSV imports are rejected atomically if any row fails validation. Pilot audit events (`reading_manual`, `reading_csv_import`, `data_export`, `data_export_all`, `data_deletion`) are recorded alongside auth audit entries. The Wave 2 backend adds tenant-scoped `DELETE /api/pilot/sites/{site_id}/readings` (session + Host/Origin/CSRF + exact `{"confirm":"<site_id>"}`; transaction with `data_deletion` audit; prior audit snapshots remain visible — not full erasure) and response hardening (`Server: AtlasIQ`, `Permissions-Policy`, HTTPS-only HSTS).

Boundaries: server-side auth wiring, the pilot-mode frontend consumer and the `ATLASIQ_PILOT_ONLY` gate (see above) are only part of P0. No deployment change has been made and no customers or pilots exist. Do not enter real customer operational data: backups, encryption, residency and legal review remain open. Routes, cookie/CSRF/Host rules, the CSV template and error examples, known gaps and verification results are documented in [docs/pilot-api-wiring.md](docs/pilot-api-wiring.md#verification); Wave 2 tenant deletion and header hardening are described in the same document; pre-deployment steps and checks are in [docs/pilot-deployment-checklist.md](docs/pilot-deployment-checklist.md).

## Try the end-to-end mining demonstration

1. Open the shared workspace and select the **fictional West African mine**.
2. Inspect assets, shipments and dependencies, then edit the continuity assumptions.
3. Calculate fuel runway, delivery delay, interruption and illustrative exposure.
4. Compare contingencies, inspect their cost assumptions and source limitations.
5. Launch a deterministic assessment investigation or explicitly request available AI reasoning.
6. Record an approve/reject decision against the exact saved assessment; inspect its audit record and export the briefing.

The baseline demonstration has 96,000 litres at 2,500 litres/hour, reaching its minimum reserve after 38.4 hours. A delivery at 48 hours creates 9.6 hours of modelled interruption and A$240,000 illustrative downtime exposure. The alternative delivery costs A$35,000 and yields A$205,000 modelled net avoidance over that horizon. These figures depend on scenario assumptions and unverified feasibility; they are not an operational recommendation.

## Architecture and security boundary

```mermaid
flowchart LR
  F[Public evidence feeds] --> C[Bounded source collectors]
  C --> L[SQLite evidence and execution ledger]
  L --> A[Sentinel and Auditor tools]
  A --> O[OpenAI Responses API]
  O --> V[Validation and recorded findings]
  V --> L
  L --> G[Authenticated Python gateway and typed FastAPI routes]
  G --> U[Native office and intelligence workspace]
  G --> D[Deterministic continuity and cost engines]
  D --> H[Recorded human review]
```

The current implementation retains Python services, FastAPI/Pydantic contracts, SQLite persistence and the established browser workspace. The office is a self-hosted React frontend using cached telemetry plus authenticated, CSRF-protected investigation controls. Durable Chief tasks and the post-run observer share the existing ledger and model-service boundary. It introduces no separate agent-control server, WebSocket listener, shell commands or Claude Code credentials. PostgreSQL/PostGIS, Redis, full distributed orchestration, enterprise identity and tenant isolation remain target work, rather than installed features.

The controlled-demo gateway includes Host checking, optional shared-token sessions, same-origin mutation checks, CSRF protection, bounded requests and browser security headers. The office shares authentication and has a scoped style policy for native sprite positioning. A shared demo token and Python HTTP server are insufficient for a customer multi-tenant release. Do not enter customer operational data without the appropriate security and data-handling work.

## Verification and deployment

```sh
make test
make lint
PYTHONPATH=. .venv/bin/python scripts/export_openapi.py --check
.venv/bin/python -m corridor_lifeline demo --out /tmp/atlasiq-corridor-verification
```

The [Chief implementation report](docs/chief-of-staff-implementation.md) records the current acceptance status; the [original office report](docs/claude-office-integration.md) records the preceding integration checkpoint. [The API contract](docs/api/openapi.json), [feature status](docs/master-feature-status.md), [backend audit](artifacts/backend-audit/initial/ATLASIQ_BACKEND_COMPLIANCE_REPORT.md) and [dated build history](BUILD_HISTORY.md) retain implementation evidence. Dated reports describe their own checkpoints and may differ from current runtime state.

A non-root Docker/Compose demonstration package is prepared under [deploy/mining-demo](deploy/mining-demo/README.md); container execution remains unverified on this Mac because Docker is unavailable. A separate Render cloud service is live at [atlasiq-cloud.onrender.com](https://atlasiq-cloud.onrender.com) (paid Singapore instance with persistent disk; external check 18 Dec 2026: `/api/health` 200, protected routes 401). Its configuration is in [deploy/render](deploy/render/README.md) and operator monitoring/incident steps are in [docs/ops-monitoring-runbook.md](docs/ops-monitoring-runbook.md); the last documented application deployment is 14 Dec 2026 (`13aa631`), and later commits are not proven live from outside. No uptime, error or cost alerting is configured yet; the runbook lists those as founder actions. This documentation update made no deployment, DNS or secret changes. Hosting, HTTPS, source permissions, backup/restore and security checks remain release gates. The founder selected a subdomain of `atlasiqco.com`; exact name and authenticated domain control must be confirmed before DNS changes.

## Specifications and third-party attribution

- [Master Build Prompt](docs/AtlasIQ_Master_Build_Prompt.md)
- [Master UI Redesign](docs/AtlasIQ_Master_UI_Redesign.md)
- [Master Technology Stack](docs/AtlasIQ_Master_Technology_Stack.md)
- [Claude-Office source, MIT licence, exclusions and modification manifest](integrations/claude-office/README.md)
- [Map dependency manifest and licences](docs/map-stack-dependencies.json)

AtlasIQ is an independent project. Upstream names and attributions identify their source; no endorsement is implied.

## Historical evidence and savings checks

Open **More → Historical replays** in the app for a simple three-step guide through Sissingué and BHP: documented facts, recorded test results and assumed value. The guide reads saved evidence through the backend, links original sources and keeps actual savings unknown. [Implementation and checks](docs/historical-replay-workspace.md).


The [BHP Veronica historical test](research/historical-disruption-20261214/FINDINGS.md) and [Perseus Sissingué audit](research/sissingue-historical-audit-20261214/FINDINGS.md) include reproducible inputs, actual outputs and missing-data limits. Neither establishes historical avoided loss or warning lead time. The existing Sissingué financial view is a retrospective what-if; its US$149,479 base contribution depends on unverified operational and cost assumptions. [Compare both verdicts](research/HISTORICAL_REPLAY_INDEX.md).
