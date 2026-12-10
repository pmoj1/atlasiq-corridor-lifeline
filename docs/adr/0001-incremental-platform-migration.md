# ADR 0001: Preserve the working platform while migrating its boundaries

Date: 10 December 2026
Status: Accepted for the controlled demonstration; target architecture remains partially implemented.
Scope: Reconcile the founder's Master Build Prompt and Master Technology Stack directive with the inspected repository. This ADR does not authorize purchases, publication or live DNS changes.

## Context

AtlasIQ's existing application uses Python modules, standard-library HTTP servers, static HTML/CSS/JavaScript, SQLite and a Swift/macOS wrapper. Its weather, corridor, external-source, site-imagery and logistics planning features are working assets with existing tests. The new mining service adds a seeded fictional network, deterministic continuity and financial calculations, stored investigations, actual background jobs, human decisions and opt-in real forecast monitoring. The global logistics and external-intelligence vision remains the foundation; mining is a vertical within it.

The technology directive explicitly treats its software list as the preferred target and permits compatible existing implementations. It prohibits duplicate frameworks and requests a reliable disruption-to-decision demonstration for 15 December. Replacing every working module before that demonstration would add migration risk without establishing customer readiness.

## Decision

Retain the current Python domain code, static enterprise interface and SQLite single-workspace demonstration store during P0. Preserve old routes and integrations, and integrate global-to-mine navigation through the common command centre. Keep deterministic calculators independent of optional AI. Keep source collection, model analysis and human review separate: enabling weather monitoring does not silently authorize model spending, and configuring a key does not claim a successful model call.

Implement and verify migration boundaries incrementally. A typed FastAPI/Pydantic route layer now serves eight versioned paths behind the existing authenticated gateway and shares the existing domain services/database. The narrow bridge, generated OpenAPI, strict numeric validation and standalone-gateway denial passed an integration test. FastAPI, Pydantic, Uvicorn and HTTPX were installed in the isolated project environment and exact resolved versions recorded in requirements-platform.lock. Uvicorn is not yet the serving process. Actual endpoint availability must be established from its source, setup instructions and executed checks. Do not advertise all proposed `/api/v1` route families merely because a bridge exists.

SQLite is a controlled demonstration compatibility choice, not the final customer ledger. In-process threads and a single investigation executor are a P0 worker choice, not Celery or LangGraph. The existing custom SVG/projected map is a geographic reference renderer, not MapLibre/deck.gl or validated spatial exposure analysis. The Swift wrapper is retained compatibility software, not Tauri.

## Current implementation versus preferred target

| Boundary | Current observed implementation | Target and acceptance gate |
| --- | --- | --- |
| Web interface | Static HTML/CSS/JavaScript; shared view state, map and forecast charts | React/TypeScript/Vite, shared design system and generated client types. Migrate one verified route at a time, preserving navigation and user behavior. Commit dependency versions and lockfiles before claiming adoption. |
| API | Existing Python HTTP service and validated JSON handlers | FastAPI/Pydantic/Uvicorn with a reconciled versioned contract and OpenAPI. Verify compatibility, authentication parity and typed request/response tests. |
| Domain logic | Python deterministic inventory/financial functions and source adapters | Keep these authoritative behind typed interfaces; AI interprets, never replaces arithmetic. Add Decimal financial persistence where production precision requires it. |
| Database | SQLite records and transaction/version checks; one fictional demonstration tenant | SQLAlchemy/Alembic/PostgreSQL with declared ownership, foreign keys and tested tenant isolation. Migration must preserve snapshots, decisions and audit evidence. |
| Geometry | Local GeoJSON, approximate/schematic routes and Python distance utilities | PostGIS/GeoAlchemy2, declared SRIDs, spatial indexes and viewport/time/tenant filters. Test antimeridian, temporal mismatch and false exposure. |
| Background work | Opt-in weather thread, single job executor, opt-in changed-feed analysis | Celery/Redis and exactly one Beat scheduler, idempotent tasks, retries/dead-letter records and durable Postgres job states. No duplicate schedulers during cutover. |
| AI orchestration | Fixed OpenAI Responses HTTP connection, bounded read-only tools and persisted real events | OpenAI SDK plus LangGraph if compatible and justified; keep strict tools, evidence IDs, runtime/token budgets and human gates. No claim of LangGraph deployment today. |
| Identity | Shared demo token/session with Host/Origin/CSRF controls; self-reported reviewer | OIDC and tested tenant/role enforcement before customer use. A demonstration tenant ID is not access isolation. |
| Operations | Prepared Docker/Compose artifacts; local runtime verification | Reviewed pinned images, TLS reverse proxy, staging, secret injection, tested backup restore and approved deployment. Docker/hosting/DNS readiness must be measured, not inferred. |
| Quality | Existing unittest suite and manual browser evidence | Add target Pytest, type/lint, Vitest/RTL, Playwright, secret scans and CI gates as their corresponding stack is adopted. Preserve current regression checks throughout. |

## Credentials and analysis safety

The explicit local setup stores an OpenAI key under the user's private Application Support directory outside Git, with owner-only file/folder permissions. Public status exposes the model/configuration state, never the key. Startup loads missing environment values; supplied environment credentials have precedence. Local UI setup is restricted to loopback and same-origin checks; cloud deployments must use their secret manager. No key is committed to satisfy a setup example.

Live feed analysis runs only after explicit enabling. It uses cached real forecast/context records, separates illustrative coordinates from actual telemetry, counts failed attempts toward the daily attempt cap and records actual model/tool events. The attempt cap is not a monetary budget. A successful structured response is an AI interpretation requiring human review, not independently verified mine impact, safe operation or a supplier instruction. No external operational actions are exposed to the model.

## Migration sequence and rollback

1. Capture the lead's verified source baseline, backup and regression evidence. Do not infer their completion from this ADR.
2. Expose a narrow typed API over existing domain services; preserve current UI/API compatibility and authentication behavior. Generate and check the actual OpenAPI contract.
3. Introduce the React shell behind an explicit local route or feature gate. Port the global view and one mining journey before removing any legacy route. Validate desktop/laptop, direct links, back/forward, stale/error states and keyboard use.
4. Migrate persistence with versioned scripts and an isolated restored copy. Prove tenant filtering and snapshot/decision/audit parity before customer data is accepted. Keep a reversible export and compatibility path.
5. Move workers/scheduling to Celery/Redis only after durable job identity, no duplicate execution and restart/replay tests pass. Stop old schedulers explicitly at cutover.
6. Introduce licensed map/data services, PostGIS exposure, monitored HTTPS deployment and pilot identity after approval and provider rights checks. Test rollback and restore independently.

Each step has its own acceptance evidence. Until it passes, retain the previous working route/service and mark the target capability partial, planned or blocked. Do not run a second competing map engine, scheduler, identity stack or operational ledger merely to populate the preferred software inventory.

## Consequences and unresolved work

This decision preserves a stable P0 demo and the original global product scope while making deviations explicit. It carries technical debt in untyped frontend contracts, single-process workers, SQLite concurrency, shared-token identity and custom maps. Those limits block commercial/multi-tenant readiness; a polished interface does not resolve them.

Provider commercial rights, customer authorization, OIDC/tenant isolation, durable workers, production migrations, tested backup restoration, current hosting pricing/region, container execution, TLS, domain control and deployment approval remain separate gates. Kubernetes, Kafka, multiple vector stores, a service per agent and self-hosted GPUs remain unnecessary without measured requirements.
