# Historical AtlasIQ build notes

These are dated development checkpoints, retained for context. Statements about publishing, agent limits or readiness describe their original dates. Use the current README and latest verification reports for current behavior.

# AtlasIQ operational intelligence

## Working live-feed investigations — 12 December 2026

Sentinel and Auditor have now completed four new real investigations with source-linked findings, persisted tool events and four actual model-response receipts each. Automatic analysis is enabled with a cap of8live-feed attempts per UTC day; failures remain counted. Source ageing stays visible but no longer triggers another paid analysis by itself. Save daily limit and Enable/Pause are separate controls, and Follow latest tracks automatic runs. See [verified repairs and live results](docs/live-agents-repair-verification.md). The older paused/failed checkpoints below describe prior states.

## Agent command dashboard — 11 December 2026

Open Agent activity for the live command workspace: model-role state, source-service health and next-check countdowns, candidate filters, recorded investigation stages, persisted tool events, evidence and model receipts. Settings are separate from the workspace; original mining jobs/history remain available in a disclosure below it. Telemetry refreshes from cached backend state and never invents agent activity. Current models remain paused at the existing daily limit, while enabled source services keep monitoring. See [dashboard verification](docs/agent-dashboard-verification.md).

## Live-feed investigations — 11 December 2026

Agent activity and selected real map records now launch bounded, source-linked OpenAI investigations over the connected public feeds. The UI shows actual persisted tool/actor events, original evidence, model receipts and validation failures. Candidate snapshots and the smaller exact model-tool projection are retained separately. Attempts share the existing daily limit; manual investigation does not enable recurring model work.

Two real attempts reached OpenAI but produced no accepted final finding: the first failed answer validation and the approved extra attempt was rejected for an unsupported operating-safety claim. The limit is restored to1 and automatic model analysis remains paused. The later Auditor-correction repair passes offline tests but still needs successful live verification. See [actual results and limitations](docs/live-feed-agents-verification.md). Free source access does not make OpenAI analysis free.

## Free map-source connections — 11 December 2026

The map now collects real GDACS/NASA event geometry, Main Roads WA notices, ADSB.lol aircraft within 250 nautical miles of Perth, and one bounded GDELT Events export. Existing worldwide USGS earthquake context and 17 Australian forecast reference locations remain connected. OpenFreeMap supplies global reference streets/buildings and rail cartography where mapped. “Refresh all free feeds” reports each collector separately; stale, partial, quota-limited and unavailable states stay visible. The 15-minute collection cadence is not continuous tracking. These source collectors do not by themselves run AI or prove mine impacts.

Flood/fire areas and cyclone advisory geometry preserve the provider role and raw dates; NASA points are curated event locations. They are not verified inundation/burned extent. GDELT metadata includes machine-coded event dates, ingestion and original report links; no article text or invented headlines are stored. Victoria warning data is local evaluation only and excluded for configured public origins pending rights. Live vessels, customer fleet and rail operating status remain unconnected. No new accounts, paid model requests, DNS changes or cloud deployment occurred. See [source review](docs/hazard-source-verification.md) and [implementation verification](docs/free-feed-verification.md).

## Working global and Australian map — 10 December 2026

Layers & sources now uses a stable drawer that preserves open source details, focused sliders and toggles during refresh. World fits a single global map; Australia, regional and CBD presets navigate detailed basemap streets/buildings, and the last chosen region persists independently of the fictional mine scenario. Actual global catalogue records appear in the queue and coverage counters.

The explicit public-source collector now caches worldwide USGS M2.5+ earthquake reports (past7days) and17 Australian ECMWF AIFS/Open-Meteo forecast localities (48hours each). The current verified refresh returned511events/17points/816hours. `--monitor` enables15-minute browser-independent refresh on the awake host; cached GETs do not collect data or call AI. This is bounded coverage, not every global feed or verified mine telemetry. Missing tracking/hazard integrations remain marked unavailable. See [verified results and remaining coverage](docs/map-global-verification.md). Final checks:250backend and11frontend tests passed, with actual drawer/global/Perth browser checks.

## Specified map stack — 10 December 2026

The command-centre map now actually combines self-hosted MapLibre GL JS6.21.0, deck.gl9.4.2 GPU GeoJSON overlays and Turf7.5.1 bounds. The detailed OpenFreeMap dark basemap has source attribution and a local Natural Earth fallback. Same-origin backend viewport queries supply synthetic assets/routes and cached source/forecast points, with per-layer provenance, opacity, time filtering, search, bookmarks and linked stored operational records. No tracking positions or hazard polygons are invented. See [map stack compliance](docs/map-stack-compliance.md), [dependency manifest](docs/map-stack-dependencies.json) and [integration evidence](docs/map-stack-integration.md).

Actual browser verification observed deck rendering and picking receipts, globe alignment, SVG/vector fallback, route search, bookmarks, expansion/Escape and visible related-record inspection. The final backend suite passed237tests; the existing11frontend checks and14real-bundle/helper assertions passed. The first deck build had conflicting Luma versions; final pins are coherent and the corrected bundle was rendered in the browser. The founder confirmed no existing PostgreSQL/PostGIS database. Docker and local PostgreSQL are absent and free disk space was about326MB after temporary-build cleanup. **PostGIS exposure analysis and the wider target-stack migration remain incomplete.** Display bounding boxes are not geographic risk analysis. No hosting, paid subscription, push or DNS change occurred.

## Persistent workflows — 10 December 2026

Workflow Studio now uses real saved definitions, immutable published versions, execution/node history, durable events with SSE replay, human approval and JSON artifacts. The first executable template connects a saved synthetic mining assessment to the existing continuity and contingency calculators. Seven supported node types are returned by the backend; unsupported AI/provider nodes cannot be executed. The existing eight workspaces and source integrations remain available.

A separate local worker runs fixed-interval schedules and resumes safe deterministic work without a browser: `.venv/bin/python -m corridor_lifeline.workflow_worker --data-dir /absolute/demo-data --interval 1`. It requires an awake host. SQLite and the compatible vanilla graph editor are explicit temporary foundations; PostgreSQL/Celery/LangGraph/React Flow, the full weather-to-mine causal chain, enterprise identity and hosted Mac-off execution are **not complete**. No new paid model call or deployment occurred. See [actual implementation status](ATLASIQ_WORKFLOW_IMPLEMENTATION_STATUS.md), [verification](ATLASIQ_WORKFLOW_TEST_REPORT.md) and [deployment guide](ATLASIQ_WORKFLOW_DEPLOYMENT_GUIDE.md).

## Backend, infrastructure and stack audit — 10 December 2026

**Current classification: LEVEL 1 — BASIC PROTOTYPE.** A genuine local API, persistent SQLite records, scheduled forecasts and deterministic planning work. The complete 24-step backend chain first fails at unified event normalization (step 3), followed by missing PostgreSQL persistence and PostGIS exposure. Identity/tenant isolation and actual container/cloud acceptance remain release gates.

The [backend compliance report](ATLASIQ_BACKEND_COMPLIANCE_REPORT.md) links the software, architecture, API, database, AI and security reports, [complete traceability](ATLASIQ_BACKEND_REQUIREMENTS_TRACEABILITY.md) and [remediation backlog](ATLASIQ_BACKEND_REMEDIATION_PLAN.md). The new backend rubric scores **35.91% → 38.41%**; this differs from the earlier UI rubric below. Full target responsibilities and critical gates remain visible.

Initial evidence was committed as `fd20f59` before repairs on `codex/backend-remediation-20261210`. Fixed required container-source inclusion, live-agent storage recovery/no-replay handling, manual provider receipts, incompatible-schema readiness, unit-metadata validation parity, forecast freshness, monitoring copy and unknown attempt presentation. Readiness checks seven mandatory table contracts read-only; it is not a migration framework or full write-health proof.

**Verified final checks:** 215 backend tests and 11 Node behavior checks passed with zero failures/skips; syntax, actual OpenAPI drift, offline examples and local backup/restore passed. New independent API/worker probes and an actual eight-view browser smoke/briefing download passed within their narrow scope. Real scheduled weather retrieval continued while the frontend was closed. No fresh paid model request occurred; the configured key stays private, automatic AI remains disabled and the founder's one-attempt cap is unchanged. Initial and final logs are under [artifacts/backend-audit](artifacts/backend-audit/).

The main service was backed up and restarted with explicit 15-minute weather monitoring at [127.0.0.1:8780](http://127.0.0.1:8780/). Temporary QA services were stopped. No software installation, remote push, publication, DNS change or purchase occurred. Docker remains unavailable; prepared files and filtered-source startup do not prove a deployable image.

## Independent compliance audit — 10 December 2026

**Current readiness: EARLY PROTOTYPE.** The full master-specification rubric scores **43.75%**; the fixed P0 demonstration checklist scores **75.00%** (initially 72.50%). These are review judgements with explicit scope and release gates. The complete disruption-to-decision workflow first fails at geographic disruption detection, then corridor exposure. Working synthetic planning functions do not establish that causal chain or enterprise readiness.

See the [compliance report](ATLASIQ_UI_COMPLIANCE_REPORT.md), [requirements traceability](ATLASIQ_REQUIREMENTS_TRACEABILITY.md) and [prioritised remediation](ATLASIQ_UI_REMEDIATION_PLAN.md). Initial findings and screenshots were committed as `0140d10` before product fixes on `fix/ui-compliance-20261210`. Evidence is preserved under [artifacts/ui-audit](artifacts/ui-audit/).

Verified fixes include cent-preserving AUD presentation, contained mobile weather tables, saved width controls, time-zero inventory thresholds (rule 1.3), known unsupported AI claim bypasses, bounded live-agent client requests and a health-gated legacy destination. The AI claim screen is deliberately limited; it is not a general truth validator. Fresh verification passed 182 backend tests, three currency tests, six layout-controller checks, syntax/contract checks, offline corridor examples and a local backup restore. Actual browser checks covered eight views at seven viewport sizes (56 combinations), plus the isolated saved-assessment → deterministic investigation → planning approval → briefing/export subset. No fresh paid model call was made.

The original Australia desk remains separate and was not running on port 8770 at final verification; its link now explicitly reports unavailable. The main local app remains at [127.0.0.1:8780](http://127.0.0.1:8780/), with synthetic operations labelled, real forecast provenance retained and historical model receipts visible. Automatic AI remains disabled with the founder's daily cap unchanged. No push, publication, hosting purchase or DNS change occurred. Storage was approximately 4.8 GB free at final audit, superseding the earlier low-space warning below.

## Scheduled planning and sensitivity — 10 December 2026

The connected Continuity view now saves multiple planned arrivals, scenario confirmation flags, changing consumption, optional capacity and a fixed horizon. A backend-calculated sensitivity matrix varies arrival timing and consumption, with exact cell inputs, invalid states and saved-assessment provenance. Comparison controls explicitly inherit or replace schedules. The inventory event ledger, JSON export and executive briefing retain those assumptions. No AI or source request is needed for these calculations.

Verified: **162 backend tests**, five script syntax checks, actual OpenAPI drift check, independent review and browser save/reload/sensitivity/export journeys. See [planning verification](docs/planning-verification.md). This checkpoint encountered no-space failures before successful verification; the later independent audit above records recovered free space. This is a local controlled demo, with the enterprise and cloud limitations below still open.

## Connected enterprise workspace — 10 December 2026

The [Build Prompt](docs/AtlasIQ_Master_Build_Prompt.md), [UI Redesign](docs/AtlasIQ_Master_UI_Redesign.md) and [Technology Stack](docs/AtlasIQ_Master_Technology_Stack.md) now govern one incremental implementation. The local app adds the Atlas design tokens and compact shared shell, self-hosted MapLibre 6.21.0 with 2D/globe and SVG fallback, backend-derived asset selection and dependency graph, real recorded AI findings with source inspectors, versioned incident review and combined briefing exports. Global coverage counts link to their backend records; synthetic financial metrics appear in the mining scope.

Run `make setup`, then `make dev`, and open http://127.0.0.1:8780. To retain this Mac's existing demonstration records, launch with `ATLASIQ_DATA_DIR="$HOME/.codex/app-data/atlasiq" make dev`. Credentials remain outside this checkout. The service must stay running and the Mac awake. `make contracts` exports the actual typed API to [OpenAPI](docs/api/openapi.json); `PYTHONPATH=. .venv/bin/python scripts/export_openapi.py --check` checks drift without source/model calls.

Verified: 147 backend tests; four JS syntax checks; offline corridor examples; real browser calculation → investigation → planning decision → export; source provenance, persistent incident acknowledgement, map/globe/fallback, asset/graph selection, keyboard search, history, four desktop sizes and focused mobile layout. See [implementation and QA report](docs/ui-integration-verification.md), [UI section status](docs/ui-specification-status.md) and [walkthrough](docs/demo-walkthrough.md). GitHub Actions checks are prepared, not run remotely. No extra paid AI run was started during UI verification.

This remains a controlled single-workspace demonstration. The original Australian desk source is preserved; a separate service on port 8770 is required, and the link is enabled only when that service is ready. Its complete migration into this shared shell is unfinished. Customer tenant isolation, OIDC/RBAC, PostgreSQL/PostGIS, durable external workers, React/TypeScript migration, broad licensed tracking/news/hazard feeds, full docking, complete accessibility/performance testing and hosted/container/TLS verification remain incomplete. No deployment, DNS change or purchase has occurred.

## Current setup: typed API and live-feed agents

Clone the GitHub repository and check out the intended development branch before working. Use `make setup` (Python3.12 recommended) to create the isolated `.venv` from `requirements-platform.lock`, then `make dev`. The launcher also prefers `.venv` when present. `make test`, `make lint`, `make seed-demo` and `make health` provide repeatable commands. Docker remains required for `make build`; it is not installed on this Mac.

The running application now mounts a FastAPI/Pydantic route layer inside its authenticated compatibility gateway. UI scenario calculations, network reads and investigation creation use this layer and the same existing services/database. Inspect the actual generated contract at `/api/v1/openapi.json`. Implemented families are readiness, source health, sites, operational network, continuity scenarios, investigations, job lookup and live-agent status. The direct ASGI app rejects requests without the gateway's internal authorization state; do not run it as an unprotected standalone server. Uvicorn is installed but is not the current process host. PostgreSQL/PostGIS, Redis/Celery, React/TypeScript and LangGraph remain migration targets rather than implemented components. See [ADR0001](docs/adr/0001-incremental-platform-migration.md).

Open Agent activity to configure OpenAI locally. The key is saved with owner-only permissions under `~/Library/Application Support/AtlasIQ/ai.json`, outside this repository, and is never returned through the status API. This local file is not encrypted. Cloud setup must use environment secrets; the credential-writing endpoint is loopback-only and disabled for a configured public origin. Saving a key pauses automatic analysis and does not verify account access or make a model request.

Enable live agents separately after selecting the model and daily attempt cap. Sentinel inspects the cached real weather/context snapshot; Auditor independently reviews that snapshot and Sentinel's findings. These are two bounded model roles, not permanently active personalities. Each attempt makes at most four OpenAI Responses requests, stores actual response IDs/token usage, rejects unsupported evidence IDs and uses no fictional inventory/financial inputs. Default cap4attempts per UTC day; failures count; configurable1–24. This is a request/attempt cap, not a guaranteed monetary budget. OpenAI charges apply. The founder-enabled real run completed on10December2026 at01:37:44AWST with four provider receipts; see [verified run](docs/live-agent-verification.json). Current-process connection proof is deliberately reset by service restart or key/model replacement; historical results stay readable and do not prove a replacement key works.

The worker runs independently of browser sessions, only on changed current feed content, with deduplication, stale-source checks and bounded retry backoff. Weather collection remains the separate15-minute monitor; USGS context remains explicitly refreshed. Pausing prevents subsequent model operations; in-flight HTTP requests may finish. A restart leaves automatic model analysis disabled. No source/model activity is fabricated and no operational messages/orders/dispatch actions are available.

The founder supplied the UI Redesign directive after the earlier checkpoint where none existed. It now supersedes that earlier absence; [UI direction](docs/ui-direction.md) records the precedence.

## Master-specification implementation checkpoint

The [master specification](docs/AtlasIQ_Master_Build_Prompt.md) governs the expanded global intelligence foundation and mining vertical. The shared command centre at http://127.0.0.1:8780 now provides global/site selection, an interactive reference map, eight consistent views, source intelligence, point-weather charts/matrix, persistent investigation jobs with actual tool events, continuity scenarios, human decisions and executive text export. Original Australian weather, satellite, signals and corridor functionality remains available through the clearly labelled local Australia desk at port8770; it has not yet been fully mounted into the new shared shell.

Run `Start Mining Demo.command`, or use the bundled Python command below with `--monitor` to enable genuine 15-minute point-weather checks independently of browser sessions. The CLI flag explicitly enables monitoring on each launch. Without it, use the Intelligence panel's Enable monitoring control. AIFS forecasts are real model outputs at four illustrative coordinates; mine operations and disruption remain fictional. AI tools/connection and the first real live-feed run are verified. Further paid execution requires `OPENAI_API_KEY` plus `OPENAI_MODEL` configured on the server.

Continuity now supports confirmed multiple arrivals, variable burn, capacity and zero burn. Reserve is advisory by default; the explicit preserve-reserve policy can stop production. Physical depletion and reserve breach remain separate. Persisted fictional domain records and version-checked incident transitions are available through the API. This remains one demonstration workspace, not customer tenant authorization.

See [feature matrix](docs/master-feature-status.md) and [architecture, domain and API contracts](docs/platform-contracts.md). Source authority is [pmoj1/atlasiq-corridor-lifeline](https://github.com/pmoj1/atlasiq-corridor-lifeline). Development now uses `feature/master-platform-live-agents`, descended from remote `main` at `aae224dacc5b5cfa67cbebef45852729c6905bf2`. The newer authorized local implementation was reconciled once with a [hash manifest](docs/github-migration-manifest.json); future source reads and updates use this GitHub-based checkout. The original Desktop folder is retained as a recovery copy. No GitHub push or deployment has occurred.

Database creation is additive/idempotent on startup. An explicit seed command is `python -m corridor_lifeline.mining_admin seed --database output/mining/mining.sqlite3`. For local backup use `python -m corridor_lifeline.mining_admin backup --database output/mining/mining.sqlite3 --file /absolute/new-backup.sqlite3`; restore uses `restore --database /absolute/new-database.sqlite3 --file /absolute/backup.sqlite3`. Both validate SQLite integrity; restore refuses an existing destination. These local copies are unencrypted; cloud encrypted backups and recovery rehearsal remain separate release requirements.

## Mining-first demonstration — 10 December 2026

The additive mining workflow runs separately from the existing weather/map desktop. Start it from this folder:

```sh
/Users/a111/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3 -m corridor_lifeline.mining_server --port 8780
```

Open http://127.0.0.1:8780. This starts no background data collectors. The clearly labelled synthetic mine demonstrates editable fuel inputs → deterministic continuity/exposure → evidence investigation → contingency comparison → saved human review. The default case has 96,000 L at 2,500 L/hour, 38.4 hours to minimum reserve, a delivery at 48 hours, 9.6 hours interruption and A$240,000 illustrative exposure. A synthetic alternative delivery costs A$35,000, giving A$205,000 net avoidance over the same 48-hour horizon. Reduced consumption excludes its production impact and is not a recommendation.

Calculations include a minimum reserve, one delivery quantity and a fixed comparison horizon. They assume constant consumption, no burn during shutdown, successful delivery at its stated time, and a fixed hourly downtime cost. They are deterministic scenarios, not calibrated closure probabilities or validated loss predictions. Options and approvals never place orders or send instructions. Reviewer names are self-reported demo fields.

The optional explicit USGS refresh retains original source URLs and separate observation/retrieval times; stale or missing data remains visible. It retrieves global M2.5+ earthquake context for seven days, displaying up to 20 recent reports. It cannot verify the synthetic flood, mine impact or road closure. No live mine inventory, supplier feed or incident verification is connected. Real-source retrieval was observed working during this build; upstream availability is not guaranteed.

Deterministic investigation works without an AI key. Configure both `OPENAI_API_KEY` and `OPENAI_MODEL` in the server environment to enable an explicitly requested Responses API investigation using the stored assessment and evidence tools. The initial bounded tool flow was tested with injected providers; a subsequent founder-enabled live-feed run returned four genuine model receipts. Manual scenario investigations are separately requested and are not counted by the automatic live-feed attempt cap. AI text never changes calculations or approves actions. Assessments, investigation snapshots and decision records persist in `output/mining/mining.sqlite3`; use `ATLASIQ_DATA_DIR` to choose a separate folder. Source cache and login sessions are memory-only. JSON export includes the current assessment and any completed investigation/decision in that browser session.

See [repository/domain audit](docs/mining-audit.md), [deployment package](deploy/mining-demo/README.md) and [demo verification](docs/mining-demo-verification.md). The existing [GitHub repository](https://github.com/pmoj1/atlasiq-corridor-lifeline) was located and inspected; it predates local December fixes. Nothing was pushed, hosted or connected to DNS. Domain ownership, hosting approval, live AI configuration and container execution remain release blockers.

## Existing corridor prototype

A minimal, dependency-free Python prototype for the east-west rail corridor. It polls public BOM observation JSON and warning RSS feeds, reads a manually verified rail-status JSON file or HTTP endpoint, calculates an explainable score, and produces plain-language email drafts. No account, API key, paid service, LLM or third-party Python package is needed. It never sends email.

See [the organised project file guide](PROJECT_FILES.md) for the website revision, solo plan, creative projects and archived research. The [website workspace](website/README.md) contains the Corridor Lifeline narrative update and sole-founder presentation.

## Run locally

Install Python 3.10 or newer, then run from this project directory:

```sh
python3 -m corridor_lifeline demo
python3 -m unittest discover -s tests -v
```

The offline demo reads the same adapter formats as live mode. Results appear in `output/demo/2022/` and `output/demo/2024/`:

- `alert.txt`: subject and plain-language text, ready to review and paste into email.
- `alert.eml`: MIME email draft; open/import it in an email client and add recipients.
- `latest.json`: score components, reasons, source health, timestamps and historical provenance.

The 2022 reopening snapshot produces LOW, 0/100. The 2024 closure snapshot produces CRITICAL, 100/100. These are software demonstrations, **not proof of advance-warning accuracy**. Weather/warnings are explicitly illustrative, not recovered historical BOM measurements. See [fixture provenance](fixtures/README.md).

On this Mac, `/usr/bin/python3` requires missing Apple developer tools. The installed Codex runtime can run the prototype without installing anything:

```sh
/Users/a111/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3 -m corridor_lifeline demo
```

## Live inputs and scheduling

1. Edit `config/rail-status.json` with a verified current rail update, its URL and verification time. The shipped example is deliberately stale and unknown.
2. Review `config/live.json`: URLs, weather stations, corridor keywords and maximum ages. Source file paths resolve relative to the config file, not your shell directory. Weather and warning sources can be repeated; exactly one rail source is required.
3. Run one collection, or leave the polling process running:

```sh
python3 -m corridor_lifeline once --config config/live.json
python3 -m corridor_lifeline watch --config config/live.json --interval 900
```

`watch` polls immediately, then every 900 seconds after the previous cycle finishes. Ctrl-C stops it. A single worker prevents overlapping cycles. Reads use a 20-second HTTP timeout and a 2 MB response limit. Each failed adapter is isolated and retried on the next cycle. Rail file content is reloaded each cycle; restart to apply config changes. The process must remain running and the computer awake. No system schedule is installed automatically.

Outputs are overwritten under `output/live/`; `--out /absolute/path` changes the output root. Each individual file is replaced atomically. Run only one writer per output directory. Each collection also retains a bounded SQLite history (the latest 1,000 distinct assessment payloads per output folder). Email delivery, subscriber management, a retry queue and notification deduplication are not implemented.

Exit codes: `0` successful complete collection/demo or clean stop; `2` a one-shot collection has incomplete data; `1` invalid configuration or output failure. HIGH/CRITICAL with healthy inputs is a successful collection, not a process error.

For an optional Unix cron schedule, use absolute paths for both Python and the project, replacing `/path/to/python3` with a real interpreter. Use cron **or** watch, not both:

```cron
*/15 * * * * cd /Users/a111/Desktop/AtlasIQ && /path/to/python3 -m corridor_lifeline once >> /Users/a111/Desktop/AtlasIQ/corridor.log 2>&1
```

## Rail input contract

Change the rail source in `config/live.json` to a local path or public HTTP(S) JSON URL. No ARTC machine-readable status API is assumed; this is a human-verified bridge to operator announcements.

```json
{
  "corridor_id": "east-west",
  "observed_at": "2026-09-21T04:00:00Z",
  "status": "unknown",
  "summary": "Awaiting operator confirmation for this corridor.",
  "source_url": "https://www.artc.com.au/artc-news/"
}
```

Allowed statuses: `open`, `restricted`, `closed`, `unknown`. `observed_at` is the time the status was verified, must include a timezone, and must not be refreshed just because the file was fetched. A planned future reopening stays `closed` until verified. The corridor ID must match the configured rail source.

## Transparent rules (version 1.0)

| Component | Rule | Points |
| --- | --- | --- |
| Rainfall | Latest station rain since local 9 am: below 25 / at least 25 / 50 / 100 mm | 0 / 10 / 25 / 40 |
| Warnings | Relevant hazard with corridor place-name match | 30 |
| Warnings | Relevant state-wide hazard, geographic relevance unconfirmed | 10 |
| Rail | Open / restricted / closed | 0 / 40 / 100 |

Take the maximum rainfall contribution across configured stations and the maximum warning contribution across feeds, then add rail points and cap at 100. Warnings include flood, severe weather, severe thunderstorm, cyclone and fire weather. Cancellation/final notices are excluded by title. LOW = 0–24, WATCH = 25–49, HIGH = 50–79, CRITICAL = 80–100. Thresholds are illustrative policy choices, not fitted probabilities.

Missing, malformed, future-dated (>5 minutes) or stale inputs never contribute zero as if healthy: they are excluded and explicitly listed as gaps. With gaps and a score below 25 the displayed level is UNKNOWN. Higher scores remain visible with incomplete coverage. Unknown rail status is also a gap. A stale closure is retained in the JSON feed detail but not represented as a current closure. No automatic all-clear is generated.

BOM `rain_trace` is **rain since local 9 am**, not rolling 24-hour rainfall; cumulative observations must not be summed. The counter resets daily and can lower the score. Observation time comes from `aifstime_utc`; warnings use RSS channel `lastBuildDate` or `pubDate`. Missing feed publication time is an error. A feed that does not refresh while empty becomes stale rather than silently implying all-clear.

Warning filtering is coarse text matching, not geospatial intersection or full warning lifecycle tracking. The default weather source covers only Kalgoorlie-Boulder; configure additional stations before assessing the whole corridor. Complete coverage means all **configured** sources passed checks, not that every corridor segment is monitored. No rainfall forecast, river model or closure prediction is implemented.

## Public sources and practical limits

- [BOM data services](https://www.bom.gov.au/catalogue/data-feeds.shtml) documents public observation products.
- [Kalgoorlie-Boulder observations](https://www.bom.gov.au/products/IDW60801/IDW60801.94637.shtml) links the JSON observation product used in config.
- [BOM RSS catalogue and terms](https://www.bom.gov.au/rss/) links state warning feeds. BOM restricts this RSS service to personal and non-commercial use; review permissions or an appropriately licensed feed before commercial deployment. Keep attribution and direct warning links. RSS is not intended as the sole warning channel.
- [ARTC news](https://www.artc.com.au/artc-news/) provides announcements for manual verification.

Public endpoints can change, block automated requests or return an HTML page. Such responses become visible data gaps; this prototype does not bypass access controls. Live endpoint availability is not guaranteed. Use the offline demo to verify local functionality independently of network access.

Validation on 21 September 2026: the observation endpoint and both land-warning RSS feeds fetched and parsed successfully in a network-enabled smoke test. The deliberately stale rail placeholder correctly kept the live result UNKNOWN. All 17 automated tests and both offline demos passed.

## Project map

`corridor_lifeline/adapters.py` handles transport, parsing and freshness; `engine.py` contains scoring rules; `alerts.py` generates deterministic copy and MIME drafts; `__main__.py` supplies the demo, one-shot and polling CLI. `tests/` exercises input failures, thresholds, replay output, email structure and scheduler retries.

## Local corridor workspace

View an existing result with the bundled Python interpreter:

```sh
/Users/a111/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3 -m corridor_lifeline.dashboard --input output/demo/2024/latest.json --port 8770
```

Open http://127.0.0.1:8770, or double-click **Start Corridor.command**. The server binds only to this Mac. With no `--input`, the startup view uses `output/live/latest.json`. Use the selector to switch between saved/current and clearly labelled historical demonstrations. No data is fetched just by opening the workspace.

### Working features

- **Overview:** saved assessment, component charts, freshness, coverage gaps and evidence. Refresh reloads saved output; **Check configured sources now** explicitly collects weather/warnings and rereads the manual rail file. One background worker prevents overlapping button requests. Collection can take about a minute when public endpoints time out.
- **Locations:** seven searchable reference localities from Perth to Port Augusta, schematic route display, latitude/longitude checking and optional one-time browser position. Returns nearest reference locality and approximate segment distance with a 50 km screening buffer. Coordinates and connecting arcs are approximate; not track geometry, mine connectivity, local hazard intersection, vehicle tracking or operating permission. Off-corridor means outside this reference, not safe. Sources and coordinate limitations live in `config/locations.json`.
- **Evidence:** searchable source records, source-health filters, observation/fetch times and raw details. Saved source health is not reverified by viewing it.
- **Supply scenario:** editable stock, daily use, ETA, delay and safety buffer, depletion chart and sensitivity table. Inputs are illustrative assumptions; this does not forecast a delay or model incoming delivery quantities.
- **History and drafts:** latest 100 current collections displayed; latest 1,000 distinct payloads retained transactionally in `history.sqlite3`. Identical payloads deduplicate; a changed collection time creates a new record. Historical/demo output folders keep separate histories. Export selected assessment JSON, print a brief or download the latest current email draft. Nothing is sent.

Saved results older than 60 minutes are prominently stale; `--max-age-minutes` changes this display policy. Future/missing dates remain unknown. Historical demonstrations cannot establish current conditions. Failed feeds remain explicit gaps, and manual rail observation times are preserved.

`--config` chooses the server's fixed collection configuration; `--out` chooses its current-output folder (default `output/live`). Do not run another writer/watch process against that same folder. The CLI `watch` can still poll into a separate output folder; the browser itself does not install a schedule. Do not change the config to demo fixtures for a current collection.

History uses SQLite transactions; latest JSON/drafts each use atomic replacement, but the entire multi-file bundle is not one transaction. An output/archive failure can leave a partial new bundle: inspect timestamps and error messages. Restart preserves history; browser location checks are not written to the archive. Location query coordinates can appear in local server access logs. No coordinate requests go to a third-party map provider.

### Remaining operational boundaries

Rail status is still a manually verified bridge, not an automatic operator feed. Only Kalgoorlie weather plus configured WA/SA warning feeds are collected by default. Place-name warning matching does not prove hazard coverage at a chosen coordinate. The schematic map is a screening tool, not a routing or emergency-navigation system. BOM RSS permission limits above still apply before commercial use. Hosting, accounts, delivered alerts, surveyed route data, fleet tracking and validated closure predictions are not implemented.

Verification of the 25 October workspace build is recorded in `corridor_lifeline/verification/RESULTS.md`.

## Real event context

The **Real events** tab adds explicitly refreshed USGS magnitude2.5+ earthquake reports for the past7days, an upstream source also documented by World Monitor. This is a direct USGS connection, not data delivered by World Monitor. Events retain geographic coordinates, source links, event/update times and feed-generation/fetch times. Distance screening uses the same approximate corridor geometry; earthquakes do not change the rail score or establish closure. This single feed is not comprehensive hazard monitoring. Context is held in server memory and requires refresh after restart.

World Monitor hosted access remains unconnected: its official developer documentation requires subscription credentials for event data. Merely setting a key does not activate an unimplemented hosted adapter. No World Monitor platform code was copied. Hosted service/output terms are separate from its AGPL source licence. References: https://github.com/koala73/worldmonitor/blob/main/public/developers.md and https://github.com/koala73/worldmonitor/blob/main/docs/license.mdx . Do not paste credentials in chat or commit them to project files.

### November notice desk

The workspace opens on the Notice desk. Choose **Check event sources now** to collect public reports. Filter by road, rail news, weather or earthquake, then inspect the original source and the basis for a location match. Main Roads WA incident points can be screened against the approximate route. BOM WA/SA warnings and ARTC news without coordinates stay in the table; a place-name match is a candidate only. ARTC news is not a live operator-status service. The DFES source is explicitly unavailable when no verified queryable warning layer exists. Road records without a feed publication time have unknown feed freshness even after successful retrieval. These context feeds do not alter the rail assessment.

### If the local page refuses to connect

Double-click `Start Corridor.command`. It waits for the local server before opening the page and keeps the server detached from the launcher terminal. Closing the terminal will not intentionally stop the server. After a restart of your Mac, run the launcher again. Startup logs are in `~/Library/Logs/AtlasIQ/corridor.log`. This remains a local application; no login service or cloud hosting is installed.

## Freight rail replay and hotspot screening

Expand **Historical freight rail replay** on the Notice desk. The [offline report](research/rail-replay/comparison.html) and [row-level results](research/rail-replay/replay-results.csv) cover the 7 November 2026 collection. To reproduce the comparison locally, run:

```sh
python3 research/rail-replay/route_build.py
python3 research/rail-replay/replay.py
python3 research/rail-replay/render_report.py
```

The Notice desk screens coordinates against the reviewed Forrestfield freight terminal–Port Augusta line. The Locations explorer draws the same reviewed line, shows the nearest mapped section for a coordinate check and keeps the original town-based distance alongside it. Use **Refresh notices** for the three-day DEA satellite hotspot layer. Detection time and distance are evidence for investigation. Satellite detections can come from other heat sources, and cloud or overpass timing can hide fires. Gaps in notices do not establish safe operation. Data attribution: Geoscience Australia, Digital Earth Australia Hotspots (CC BY 4.0). See the [provider documentation](https://knowledge.dea.ga.gov.au/data/product/dea-hotspots/).

### Australia Operations workspace

National outlook opens by default. It shows the latest JMA Himawari observation across mainland Australia and Tasmania. The visible desk checks for updates every five minutes. Select a point or matrix row to inspect 48 hourly ECMWF AIFS forecasts. Twelve sample locations cover six states, the NT and the ACT. Signals charts reflect each feed’s geographic coverage. Site imagery uses the selected forecast location and shows a dated DEA Landsat annual composite in natural and false colour. East–west rail tools remain accessible separately.

ApiVault lists Open-Meteo and USGS in API_LIST.md. Satellite and land imagery are retrieved from JMA and Digital Earth Australia directly. Open-Meteo’s public endpoint is for non-commercial evaluation; operational closure probability remains unvalidated.

### Road watch and advance permit preparation

The running Mac dashboard server checks a pinned Wilson Street freight section in Port Hedland every ten minutes, including while the browser is closed. Keep the Mac awake and connected. The National outlook layers the road and point forecasts over the latest Himawari infrared observation. The monitor checks the satellite catalogue time and applies illustrative precipitation and wind thresholds to AIFS point forecasts. The image provides geographic and cloud context. Each actual crossing creates an internal preparation draft in the local check history (144 checks retained). Logistics can edit a working copy and download text. Confirm the road condition, load, alternate route, authority and permit requirement before using a draft.

Open **National outlook → Open road access watch** to monitor a logistics segment. While the Mac is awake and the local server is running, an independent worker checks the configured road every 15 minutes. Wilson Street (Port Hedland) uses three points on a published freight-road feature. Configure a different segment using 2–12 points. Point forecasts and satellite image brightness can coincide when several road points fall within the same model or satellite pixel. Brightness measures displayed Band 13 image intensity, on a 0–255 scale. The forecast triggers are illustrative. The generated access enquiry requires the planner to confirm the road status, authority, permit type and movement details.

## macOS application

The local desktop wrapper is in `macos/`. See `macos/README.md` for building and opening `AtlasIQ.app`, project-folder dependencies and verification limits. It embeds the existing local workspace; data coverage and operational limitations above still apply.

## Analyst weather workstation

The National outlook view now uses a compact dark analysis layout: a forecast-point table, selectable map layers, a linked 48-hour forecast timeline, point charts and a time–location matrix. Map navigation supports zoom, pan and fit. The rail overlay uses the existing pinned reference geometry; it does not establish operating status. Satellite imagery remains the latest observed Himawari Band 13 scan while the timeline changes model forecast values at the selected points.

Open-Meteo ECMWF AIFS Single requests cover 17 reference localities, including every configured east–west reference point, across 48 hourly steps. Available fields are precipitation, temperature, sustained wind, relative humidity, dewpoint, sea-level pressure, wind direction and cloud cover. Missing optional fields remain unavailable. Hourly values are interpolated from native six-hour AIFS output; precipitation is the preceding-hour total, not an instantaneous rain-rate measurement. Fetch time is not the model initialization time, which is unknown in this integration.

These point samples do not constitute continuous weather coverage, radar, pressure contours or ensemble forecasts. The free Open-Meteo endpoint is used for prototype evaluation; a commercial service subscription has not been configured. See the [ECMWF API documentation](https://open-meteo.com/en/docs/ecmwf-api) and [Open-Meteo pricing](https://open-meteo.com/en/pricing). The UI redesign does not establish readiness for a commercial release.
