# Platform architecture and actual contracts

This is the current demonstration architecture, reconciled with the master build prompt on 10 December 2026. Mining extends the original global/logistics foundation. It does not replace the preserved weather, corridor, signals, site-imagery and planning tools. The shared eight-view shell and typed API are implemented for a single demonstration workspace. The original Australia desk remains externally linked; full legacy-shell migration and customer authorization are incomplete. The generated contract is docs/api/openapi.json.

```mermaid
flowchart LR
  Browser[AtlasIQ command centre] --> HTTP[Python HTTP application]
  Legacy[Preserved weather and corridor desk] --> LegacyAPI[Existing dashboard adapters and APIs]
  HTTP --> Engine[Deterministic continuity and contingency engine]
  HTTP --> Jobs[Single-worker investigation jobs]
  HTTP --> Monitor[Opt-in weather monitor]
  Jobs --> Engine
  Jobs --> Evidence[Bounded USGS source adapter]
  Jobs --> AI[Optional read-only OpenAI tools]
  AI --> Snapshot[Stored assessment and evidence snapshots]
  HTTP --> DB[(SQLite assessments decisions investigations jobs events)]
  Jobs --> DB
  Monitor --> Forecast[Open-Meteo ECMWF AIFS point forecasts]
  Monitor --> Saved[Atomic weather snapshot and 24 checks]
```

## Ownership and boundaries

`mining_domain.py` owns a seeded fictional single-tenant operational network and versioned incident transition audit. `mining.py` owns deterministic calculations. `mining_ai.py` owns the optional bounded provider connection. `mining_jobs.py` owns one in-process worker and persisted execution events. `mining_monitor.py` owns four illustrative-coordinate weather forecasts and one opt-in background thread. `mining_server.py` owns access checks, fixed routes and SQLite persistence. No tool sends emails, buys resources, instructs suppliers or dispatches vehicles.

SQLite and a single-process worker were retained for a stable P0 demo. PostgreSQL/PostGIS, Redis, a durable external queue, tenant-scoped authorization and shared operational-domain services remain planned. There is no migration that silently imports real customer data.

## Domain schema in use

| Record | Current identifier and fields | Relationship/limitation |
| --- | --- | --- |
| Fictional network | Stable UUIDs, demonstration tenant ID, site ID, created/updated times, simulated=true and source | SQLite domain records link site, assets, suppliers, routes, resources, shipment, dependency and incident; no customer isolation. |
| Scenario | Synthetic string `id`, `mode`, `mining_context`, `incident`, `inputs`, `options` | One illustrative operation; no tenant ownership field. |
| Assessment | SHA-256 `assessment_id`, `as_of`, rule version, scenario snapshot, comparison, gaps | Snapshot inserted into SQLite; edited assumptions create a new snapshot. Hash includes timestamp, so repeated requests are not idempotent. |
| Option | Unique scenario-local `id`, `name`, `cost_aud`, overrides | Overrides currently delivery time/quantity or burn. No verified supplier commitment. |
| Evidence | Provider `id`, `title`, URL, observed/retrieved timestamps, maximum age, health, summary | External context never silently verifies the synthetic incident. |
| Investigation | SHA-256 `investigation_id`, assessment ID, recorded time, deterministic result, optional AI, brief | Persisted snapshot; no operational execution. |
| Approval | Random ID, assessment ID, option ID, decision, reviewer, reason, recorded time | Exact assessment/option binding. Reviewer is self-reported; shared token does not prove personal identity. |
| Job | Random ID, assessment ID, flags, queued/running/completed/error/interrupted, timestamps, result | One worker, bounded queue; pending work is interrupted on restart rather than automatically replayed; queued futures are cancelled on orderly shutdown. |
| Job event | Job ID + increasing sequence, UTC time, stage, actor, tool, status, message | Actual operations recorded; no fabricated progress or private chain-of-thought. |
| Weather snapshot | Source/model metadata, exact fixed request URL, fetched time, valid-hour samples, status | Separate from synthetic fuel data; model initialization unknown. Last 24 check summaries retained; restart disables monitoring. |

A generic SQLite domain-record table persists the fictional network; this is not normalized customer operations or tenant authorization. Users/roles, measured tank/consumption observations, real shipment tracking, exposure matching, import preview/rollback and read-only customer integrations remain planned P1 work.

## Actual HTTP routes

All application routes are same-origin. Public shell/assets and `/api/health` require valid Host. When an access token is configured, data routes additionally require the session cookie. Every POST, including login, requires valid Origin, `X-AtlasIQ-Token` from the served page, `Content-Type: application/json`, no Transfer-Encoding and 1–32768 bytes JSON object. Nonfinite JSON and malformed inputs are rejected. No provider key is returned to the browser.

| Method/path | Request | Response/behavior |
| --- | --- | --- |
| GET `/`, `/mining` | None | Command-centre HTML. |
| GET `/assets/mining.*` | Fixed allowlist only | Local script/style/geography/brand/font assets. Not arbitrary filesystem access. |
| GET `/api/health` | None | Process/service health; does not verify source freshness or deployment readiness. |
| POST `/api/login` | `{"token":"<secret supplied securely>"}` | Session cookie, 8 h lifetime; HttpOnly/SameSite=Strict, Secure with HTTPS public origin. No login needed in default loopback-only mode. |
| GET `/api/mining/demo` | None | Creates/stores synthetic assessment and returns full snapshot plus AI configuration status. This GET currently writes a new snapshot. |
| POST `/api/mining/calculate` | `inputs`, optional `options` (at most 10) | Stored deterministic assessment and comparison. |
| POST `/api/mining/approval` | `assessment_id`, `option_id`, `decision` approved/rejected, `reviewer`, `reason` |201 stored decision, `execution_status:not_executed`. Reviewer/reason each 1–1000 characters after trimming. |
| POST `/api/mining/sources` | `{}` | Explicit fixed USGS refresh, real URLs/times, status/errors. No arbitrary URL fetching. |
| POST `/api/mining/jobs` | `assessment_id`, optional Boolean `use_ai`, `refresh_sources` |202 durable job ID/snapshot; actual execution follows on single worker. |
| GET `/api/mining/jobs` | None | Up to 50 recent job summaries; full results omitted. |
| GET `/api/mining/jobs/{id}` | Job ID | Full persisted job, ordered events and result; 404 if absent. |
| GET `/api/mining/network` | None | Persisted fictional domain records with stable IDs and simulation flags. |
| POST `/api/mining/incidents/{id}/transition` | `state`, `expected_version`, `actor`, `reason` | Transactional allowed-state transition and audit record; no external action. |
| GET `/api/mining/history` | None | Up to 50 assessment summaries, approvals and investigation summaries per type. |
| GET `/api/mining/assessments/{id}` | Assessment ID | Stored snapshot; 404 if absent. |
| GET `/api/mining/monitor` | None | Pure status/read-time aging; never fetches weather. |
| POST `/api/mining/monitor` | Exactly `{"enabled":true}` or false | Enables immediate then 15-minute background checks, or disables future checks. An in-flight check may finish. |
| POST `/api/mining/investigate` | Assessment ID, optional `use_ai` | Compatibility synchronous investigation; preferred UI uses durable `/jobs`. |

Errors: 400 invalid request or queue conflict; 401 missing/invalid session; 403 Host/Origin/CSRF mismatch; 404 missing explicit record; 429 request budget exceeded; 500 internal error; 503 storage failure. A8: every response carries `X-Request-ID` and security headers (`X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `Permissions-Policy`, CSP/`Cache-Control`/`X-Frame-Options`; `Strict-Transport-Security` (`max-age=31536000; includeSubDomains`) only when a public HTTPS origin is configured); JSON error bodies include `request_id` matching the header. Error log lines to stderr are structured JSON with only `request_id`, normalized `route`, `status` and `error_class` — sanitized, no token/cookie/header/body/email/customer-data/upstream-exception logging. Rate limits are per-process/shared-workspace, not enterprise per-user quota management. Authentication is not tenant isolation or RBAC.

Example calculation body:

```json
{"inputs":{"fuel_l":96000,"reserve_l":0,"consumption_lph":2500,"delivery_hours":48,"delivery_l":120000,"downtime_cost_audph":25000}}
```

Hours are relative to assessment, quantities litres, consumption litres/hour, monetary values AUD. Horizon defaults to delivery time. Reserve is advisory by default; `preserve_reserve:true` explicitly stops production at reserve. Zero burn yields null threshold/depletion times when not reached. Optional `deliveries:[{hours,quantity_l,confirmed}]` replaces the legacy single delivery; unconfirmed arrivals do not replenish inventory. Optional `burn_schedule:[{hours,consumption_lph}]` changes consumption piecewise; `capacity_l` limits stock and records overflow. Burn stops during modeled interruption. Missing hourly loss or option costs are rejected rather than fabricated. Outputs include `inventory_trace`, reserve breach, physical depletion, interruption and overflow. Uncertainty modeling remains absent.

## Source register and provenance

| Source | Actual use | Timestamps/limits |
| --- | --- | --- |
| Open-Meteo ECMWF AIFS | Four real point forecasts at illustrative West African coordinates | Fixed request URL retained; fetched=request start, per-hour valid times, `model_run_at:null`; hourly interpolation from native 6 h output, preceding-hour rainfall. Public endpoint evaluation only; commercial licence not configured. [Documentation](https://open-meteo.com/en/docs/ecmwf-api). |
| USGS | M2.5+ global past 7 day catalogue, up to 20 recent reports selected by new service | Feed generation/event observation and retrieval timestamps; no mine impact, flood or closure inferred. [Feed](https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/2.5_week.geojson). |
| Natural Earth | Geographic reference map only | Local simplified country geometry, no current operational boundaries/status. Keep attribution in UI. |
| Existing BOM/JMA/Open-Meteo/authority adapters | Preserved original desk only | Root README owns coverage/licensing caveats. BOM RSS/noncommercial and Open-Meteo evaluation restrictions require review before commercial deployment. |

Monitor failures retain previous successful weather with original timestamps and stale warning; no all-clear. Read-time freshness evaluates fetch/first valid time. Monitoring is independent of browser sessions but stops with the service/host. Restart requires explicit enable. Repeated user enabling is not a persistent system schedule.

## Deployment/domain contract

`ATLASIQ_DATA_DIR` contains SQLite plus weather snapshot; one writer process only. `ATLASIQ_ACCESS_TOKEN` and optional `OPENAI_API_KEY`/`OPENAI_MODEL` come from external secrets/environment. Nonloopback requires 32+character token and valid HTTPS `ATLASIQ_PUBLIC_ORIGIN`. The service itself serves HTTP behind an approved TLS proxy; preserve Host and Origin and keep upstream/firewall private. Do not expose the original local dashboard directly.

The founder selected a subdomain of atlasiqco.com. Exact hostname and account control remain unverified; public resolution does not prove ownership. No DNS edits, hosting purchases or publication are authorized by these artifacts. See `../deploy/mining-demo/README.md` for image, persistence, backup and rollback preparation. Container execution/HTTPS/backup restoration remain unverified.

## Current typed API and connected record additions

The actual FastAPI layer sits behind the existing authenticated Host/Origin/CSRF gateway. See [generated OpenAPI](api/openapi.json); generate with make contracts and check drift using scripts/export_openapi.py --check with the repository on PYTHONPATH.

Implemented typed paths cover readiness, source health, sites, operational network, continuity scenarios, asynchronous investigations, job lookup, live-agent status, connection proof, latest intelligence briefing, per-run provenance and incident detail/audit/transitions. General events/exposures/customer shipment/resource CRUD, tenant identity and external enterprise integrations remain planned.

GET /api/v1/intelligence/briefing returns latest_successful_run separately from latest_attempt, immutable source records, recorded gaps, current cached freshness and connection status. GET /api/v1/live-agents/runs/{run_id}/provenance returns the original recorded_snapshot, canonical source IDs, actual model receipts/events and separately labelled current_freshness. Neither route fetches a provider or runs a model. Ordinary agent status omits the large historical snapshots; provenance remains available explicitly.

GET /api/v1/incidents/{id} links stored resources/routes/shipments/suppliers/sites and allowed next states. GET /api/v1/incidents/{id}/audit returns persisted chronology. POST /api/v1/incidents/{id}/transitions accepts state, positive expected_version, actor and reason. Missing IDs return404; stale/illegal transitions409; invalid schemas422. Names are self-reported demonstration actors, not authenticated enterprise approvers.

The network response includes a derived graph: one node per backend ID, merged site/asset identity where appropriate, and edges only for explicit foreign keys or declared dependencies. Ownership site_id is not an inferred causal edge. This11-node/8-edge fictional network is not a validated real supply network.

Rule1.1 financial outputs use canonical decimal inputs in an exact segment accounting simulation and half-up cents, with explicit monetary_rounding metadata. Engineering time/inventory values retain their original numerical precision. Options expose cost_coverage, excluded_costs and comparison_requires_verification. Only complete_within_stated_model options qualify for headline_option_id; this is conditional on stated assumptions and not verified feasibility. No monetary cost is invented for excluded production impact.

Current-process connection proof is bound to the exact key/model through a private in-memory keyed identity. Nothing identifying a key is returned or persisted as proof. Replacement, restart or later failed attempt removes verified status. Historical receipts remain readable and cannot verify new credentials.

## Scheduled planning and sensitivity increment

Calculation rule1.2 exposes scheduled inputs through the existing Continuity editor. Capacity is optional in either mode; explicit arrivals replace basic timing, and only assumed-confirmed entries replenish inventory. The event ledger uses the authoritative inventory trace. Scalar option delivery overrides replace the baseline arrivals with one assumed confirmed arrival; scalar consumption overrides replace the baseline burn schedule with a constant rate. Explicit option schedule arrays take precedence. `override_effects` and continuity assumptions record replacement effects. No external supplier commitment is verified.

`POST /api/v1/continuity/sensitivity` accepts `assessment_id`, optional `arrival_offsets_hours` (1–9 finite numbers, default−12/−6/0/6/12) and `consumption_multipliers` (1–7 finite nonnegative numbers, default0.8/1/1.2). The response contains an explicit baseline, matrix, exact inputs, metrics, fixed horizon, current rule version, original assessment provenance and validity counts. Each cell invokes the existing engine. Negative adjusted arrivals and unsupported numerical ranges return an invalid cell with null metrics. The saved assessment and decisions are not changed; no model/provider calls occur. The existing shared-process limiter bounds sensitivity to10requests/minute. Direct ASGI access remains rejected without the gateway authorization state.

Delivery and burn records are typed, reject unknown fields and are bounded at100entries each. Validation responses omit untrusted values, including nonfinite values. The generated OpenAPI contains the actual request/response models. [Verification](planning-verification.md) records tests and UI/export evidence. Uncertainty probabilities and operational prediction validation are not implemented by this deterministic matrix.
