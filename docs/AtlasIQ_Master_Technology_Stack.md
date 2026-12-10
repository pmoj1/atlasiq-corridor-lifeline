# ATLASIQ — MASTER TECHNOLOGY STACK AND ENGINEERING DIRECTIVE

## 1. Mission and execution mandate

Act as the principal software architect, full-stack engineering team, geospatial engineering team, AI engineering team, data engineering team, security team, DevOps team and QA team for AtlasIQ. Implement a functioning, cloud-ready operational intelligence platform, not a static mockup. Read the existing AtlasIQ Master Build and UI Redesign directives alongside this document. Preserve the original global intelligence, logistics, weather, news, infrastructure monitoring, AI and automation vision. Mining is the first commercial vertical: add operational dependencies, critical resource forecasting, mine continuity, financial exposure, contingency comparisons and human-approved incident response without removing general-purpose capabilities.

Audit the existing repository, branches, lockfiles, licenses, API contracts, deployment configuration and working features before changing architecture. Establish a reproducible baseline and a regression test. Do not overwrite uncommitted work or blindly replace compatible software. Treat the stack below as the preferred target, not an instruction to introduce duplicate frameworks. Record deviations in architecture decision records (ADRs), including reasons, risks and migration steps. Never fabricate live feeds, agent executions, operational records, test results or deployment success. Prioritise one reliable disruption-to-decision demonstration for 15 December 2026, then harden the system for a controlled customer pilot. No purchases, production DNS changes, or external operational actions without authorisation.

## 2. Complete software inventory

The following inventory specifies preferred software, its purpose and adoption stage. Core means required for the proposed baseline unless a compatible existing implementation is retained. Later means conditional on a demonstrated requirement. Select supported, mutually compatible releases from official documentation; pin exact versions and commit lockfiles. Do not assume current version numbers or pricing.

| Software | Responsibility | Stage |
|---|---|---|
| Git | Source control, branches and history | Core |
| GitHub | Private source repository and code review | Core |
| GitHub Actions | Automated CI, tests, image builds and deployment gates | Core |
| Node.js LTS | Frontend development and build runtime | Core |
| pnpm | JavaScript package management and workspace lockfile | Core |
| TypeScript | Typed frontend and shared contracts | Core |
| React | Application interface | Core |
| Vite | Frontend development server and production bundler | Core |
| React Router | Application navigation and route guards | Core |
| Tailwind CSS | Design tokens and utility styling | Core |
| Radix UI | Accessible primitive controls | Core |
| Lucide React | Consistent interface icons | Core |
| TanStack Query | API caching, cancellation and synchronisation | Core |
| Zustand | Local UI and workspace state | Core |
| TanStack Table | Dense operational tables | Core |
| TanStack Virtual | Large list and table virtualisation | Core |
| React Hook Form | Forms and validation UX | Core |
| Zod | Client-side runtime schema validation | Core |
| MapLibre GL JS | Primary interactive geospatial renderer, globe where supported | Core |
| deck.gl | High-volume spatial overlays and visualisation | Core |
| Turf.js | Lightweight client-side spatial utilities, not authoritative risk calculations | Core |
| Apache ECharts | Forecast, financial and analytical charts | Core |
| React Flow (@xyflow/react) | Operational dependency graphs and workflow editor | Core |
| Dockview | Resizable, dockable workspace panels | Pilot |
| Motion or CSS transitions | Purposeful animations and reduced-motion support | Pilot |
| CesiumJS | Advanced terrain or 3D globe only if MapLibre cannot meet validated needs | Later |
| Tauri | Optional desktop wrapper for the hosted platform | Later |
| Rust toolchain | Required only for Tauri native development | Later |
| Python | Backend, data processing and AI runtime | Core |
| uv | Python environment, dependencies and lockfile | Core |
| FastAPI | Typed HTTP API and OpenAPI specification | Core |
| Uvicorn | ASGI application server | Core |
| Pydantic | Request, response and configuration validation | Core |
| pydantic-settings | Environment-driven settings | Core |
| SQLAlchemy 2 | Database access and transaction boundaries | Core |
| Alembic | Versioned database migrations | Core |
| psycopg | PostgreSQL driver | Core |
| GeoAlchemy2 | PostGIS geometry integration | Core |
| HTTPX | External HTTP API clients with timeouts | Core |
| Tenacity | Bounded retries with backoff | Core |
| Celery | Background tasks and investigation jobs | Core |
| Celery Beat | Scheduled ingestion and monitoring | Core |
| Redis | Broker, cache, rate limiting and ephemeral state | Core |
| PostgreSQL | Durable relational operational records | Core |
| PostGIS | Spatial geometry, indexing and exposure analysis | Core |
| pgvector | Optional semantic document retrieval within PostgreSQL | Pilot |
| Shapely | Geometry validation and offline processing | Core |
| pyproj | Coordinate transformations and geodesic calculations | Core |
| pandas | Controlled batch imports and analytical transformations | Pilot |
| NumPy | Numerical modelling where justified | Pilot |
| LangGraph | Stateful, bounded AI investigation orchestration | Core |
| OpenAI Python SDK | Configurable hosted model and embedding access | Core when credentials available |
| LangChain Core | Optional tool/message abstractions compatible with LangGraph | Conditional |
| PyMuPDF or pypdf | Authorised PDF text extraction; review license before choosing | Pilot |
| S3-compatible object storage | Durable authorised documents, exports and backups | Pilot |
| boto3 | Object storage integration | Pilot |
| Keycloak or managed OIDC provider | Enterprise identity; choose one, not both | Pilot |
| Authlib | OIDC integration and token validation where appropriate | Pilot |
| Argon2-cffi | Password hashing only if local authentication is necessary | Conditional |
| Docker Engine | Container runtime | Core |
| Docker Compose | Local and initial single-host deployment orchestration | Core |
| Coolify | Optional self-hosted deployment control plane | Pilot |
| Caddy or Traefik | TLS and reverse proxy; use the deployment platform's existing proxy | Core |
| Ubuntu LTS | Preferred cloud server operating system | Core |
| DigitalOcean or equivalent | Initial VPS provider, subject to region and cost approval | Pilot |
| Cloudflare | DNS, TLS and optional edge protection | Pilot |
| OpenTelemetry | Structured traces and metrics instrumentation | Pilot |
| Prometheus | Metrics collection | Pilot |
| Grafana | Operational monitoring dashboards | Pilot |
| Sentry | Application error tracking, with sensitive data scrubbing | Pilot |
| Uptime Kuma | External uptime and endpoint checks | Pilot |
| structlog or standard JSON logging | Structured application logs | Core |
| Pytest | Backend unit and integration tests | Core |
| pytest-asyncio | Async test execution | Core |
| Testcontainers | Integration tests against real PostgreSQL/Redis containers | Pilot |
| Ruff | Python linting and formatting | Core |
| mypy or Pyright | Python static type checking | Core |
| ESLint | TypeScript and React linting | Core |
| Prettier | Frontend formatting | Core |
| Vitest | Frontend unit tests | Core |
| React Testing Library | Component interaction tests | Core |
| Playwright | Browser and end-to-end tests | Core |
| axe-core | Accessibility testing | Pilot |
| k6 or Locust | Load testing; choose one | Pilot |
| Trivy | Container and dependency vulnerability scanning | Pilot |
| Gitleaks | Secret scanning | Core |
| Dependabot or Renovate | Automated dependency update proposals; choose one | Pilot |
| Terraform or OpenTofu | Infrastructure as code when infrastructure grows | Later |

Do not add Kubernetes, Kafka, Elasticsearch, a dedicated graph database, multiple vector databases, multiple competing map engines or a separate service for every agent unless a documented measured requirement warrants it. Use PostgreSQL relational edges and recursive queries initially. Do not self-host a GPU model merely to run the demonstration. Hosted model APIs are sufficient when configured and authorised.

## 3. Architecture and repository boundaries

Prefer a modular monolith for the API plus independently running background workers. Separate logical domains with typed interfaces; avoid network calls between modules that can safely share a process. Use a single repository where practical.

```text
atlasiq/
  apps/
    web/                    React application
    desktop/                optional Tauri wrapper
  services/
    api/
      app/
        core/               settings, identity, tenancy, logging
        api/v1/             HTTP endpoints
        domains/
          intelligence/
          geospatial/
          logistics/
          operations/
          mining/
          continuity/
          financial/
          investigations/
          incidents/
          workflows/
          reporting/
        integrations/       provider adapters
        agents/             LangGraph workflows and tools
        persistence/        models, repositories, transactions
        workers/            Celery tasks and schedules
      migrations/
      tests/
  packages/
    ui/                     shared Atlas design system
    contracts/              generated API types and schemas
    sdk/                    typed API client
  infrastructure/
    docker/
    deployment/
    monitoring/
    backups/
  scripts/
    bootstrap/
    demo/
    maintenance/
  docs/
    architecture/
    adr/
    api/
    security/
    operations/
    pilot/
  tests/e2e/
  .github/workflows/
  compose.yaml
  .env.example
  README.md
```

This tree is illustrative. Avoid moving working code simply to match it. Keep deployment boundaries explicit: web, API, worker, scheduler, database, Redis and reverse proxy. The AI graph runs in the worker, not the browser. Use one scheduler instance to prevent duplicate scheduled work. Ensure the API and worker use the same versioned domain code.

## 4. Development environment and installation

Support macOS Apple Silicon development and Linux production. Document prerequisites, architecture-specific images and setup commands. Install Git, Node LTS, pnpm, Python, uv and Docker using official instructions. Avoid requiring host installations of PostgreSQL and Redis when containers suffice. Provide a single bootstrap command or documented Makefile targets: setup, dev, migrate, seed-demo, test, lint, build, health and reset-demo. Make destructive reset operations explicitly scoped to the demo environment.

Commit pnpm-lock.yaml and uv.lock (or existing equivalent). Use deterministic CI installs. Generate TypeScript API contracts from FastAPI OpenAPI using a suitable generator such as openapi-typescript; validate drift in CI. Store secrets in local untracked environment files or an approved secret store. Provide a complete .env.example with placeholders, not real credentials. Validate configuration at startup and expose missing optional providers as unavailable rather than crashing unrelated functions.

## 5. Frontend implementation

Build the unified AtlasIQ command centre using React, TypeScript, Vite and the Atlas design system. Preserve working routes and migrate legacy pages to a shared shell. Implement global search, command palette, organisation and workspace selection, time and freshness indicators, compact navigation, resizable panels, context inspector and activity timeline. Optimise for a 13-inch MacBook and larger displays. Support keyboard navigation, reduced motion, contrast and screen-reader labels. Use semantic severity text in addition to colour.

Use TanStack Query for server state; Zustand for local panel configuration and selected entities. Do not duplicate authoritative records in client stores. Use TanStack Table and virtualisation for dense feeds. Use Zod and React Hook Form for user input; backend validation remains authoritative. Use ECharts for resource depletion, forecast uncertainty and financial scenario comparison. Use React Flow for operational dependencies and workflow execution. Use Dockview only after the core workspace is stable; persist per-user layouts and provide a reset.

Implement routes for global command, intelligence feed, weather, infrastructure, logistics, sites, suppliers, shipments, resources, digital twin, continuity, financial exposure, agents, investigations, incidents, contingencies, workflows, executive briefings, integrations and administration. Unimplemented routes must be clearly disabled or marked unavailable, never populated with deceptive mock activity. Every page needs loading, empty, stale, forbidden and error states. Separate demonstration data from production through explicit tenant/environment indicators.

## 6. Geospatial system

Use MapLibre as the primary renderer and deck.gl for large spatial layers. Confirm supported globe projection and compatibility before selecting the exact library versions. If advanced globe or terrain requirements exceed the chosen stack, evaluate CesiumJS as an alternative, not an always-running second engine. Use licensed basemaps and vector tiles with attribution. Never assume free public tile servers allow commercial high-volume usage.

Represent sites, ports, depots, routes, weather polygons, disruptions and authorised tracking positions using GeoJSON or vector tiles. Store canonical geometries in PostGIS with declared SRIDs and GiST indexes. Use appropriate geography or projected coordinate systems for distances and buffers; do not treat degrees as metres. Handle antimeridian, invalid geometry, missing coordinates and uncertainty. Query by viewport, time and tenant; cluster markers, cap result counts and use progressive rendering. Use server-side ST_Intersects and appropriate temporal overlap to identify potentially exposed routes. Spatial overlap alone does not establish a closure or actual delay. Record evidence and confidence separately.

Expose layers for mines, logistics, infrastructure, weather, hazards, news, vessels, aircraft and fleets only where data exists and use is permitted. Display source, observation time, last refresh, coverage, attribution, forecast valid time and stale status. Distinguish observed positions from interpolated or forecast positions. Selecting an entity must update the contextual inspector and relevant dependencies, incidents and investigation actions.

## 7. Backend and API contracts

FastAPI is the authoritative API. Use Pydantic schemas, SQLAlchemy repositories, explicit transaction boundaries and Alembic migrations. Organise endpoints under /api/v1. Implement consistent error objects, request IDs, pagination, filtering, sort whitelists, validation and permission checks. Generate OpenAPI and typed frontend clients. Never trust a client-supplied organisation ID without checking authenticated membership.

Minimum endpoint families:

- /health/live and /health/ready: process and dependency readiness without leaking secrets.
- /auth, /organisations, /memberships, /workspaces: identity and preferences.
- /sources, /intelligence/events, /geo/layers, /geo/exposures: provenance and spatial intelligence.
- /sites, /assets, /suppliers, /routes, /shipments, /resources, /dependencies: operational context.
- /continuity/forecasts, /financial/scenarios, /contingencies/compare: deterministic analytics.
- /investigations, /agents, /jobs, /workflows: asynchronous orchestration and execution records.
- /incidents, /decisions, /approvals, /notifications, /reports: response and management.
- /events/stream or /ws: authorised real-time updates with reconnect and replay support.

Use idempotency keys for retriable writes and job creation. Long-running work returns a job identifier and status endpoint, not a blocked HTTP request. Persist state transitions and use an outbox or equivalent durable publication strategy so committed records and emitted events do not silently diverge. Use cursor-based pagination for event feeds. Use UTC timestamps and display local operating time separately.

## 8. Database and data ownership

PostgreSQL is the source of truth. Redis is not a durable operational ledger. Model organisations, users, memberships, roles, sources, ingestion runs, raw references, events, locations, assets, sites, suppliers, routes, shipments, resource measurements, consumption assumptions, replenishments, dependencies, forecasts, financial assumptions, scenarios, incidents, investigations, agent runs, tool executions, evidence, workflow definitions, approvals, decisions, reports and audit events.

Every customer-owned record must have a tenant boundary and appropriate foreign keys. Enforce tenant isolation in repository queries and consider PostgreSQL row-level security as defence in depth; test cross-tenant reads, writes, joins, streams and background jobs. Global public intelligence is a separate data scope. Preserve observation time, ingestion time, effective time, source identifiers and version history. Use unique provider identifiers or content fingerprints for deduplication. Record currency, units and conversion assumptions explicitly. Store financial values using Decimal or numeric columns, not binary floating-point where monetary precision matters.

Use pgvector only for authorised semantic retrieval. Store embedding model and version, chunk identifiers, document ownership and provenance. Apply tenant filtering before returning retrieval results. Support deletion and reindexing. Use S3-compatible object storage for documents and exports with private buckets, short-lived signed URLs and retention rules. Do not expose private source files publicly.

## 9. External intelligence providers and integration software

These are candidate integrations, not confirmed entitlements or guarantees of real-time coverage. Verify terms, API authentication, rate limits, commercial rights, attribution, retention and redistribution restrictions before enabling any feed. Maintain a provider registry and source health dashboard.

| Domain | Candidate software or service | Integration requirement |
|---|---|---|
| Weather forecasts | Open-Meteo | Forecast grids/points; verify commercial plan and limits |
| Australian warnings | Bureau of Meteorology | Use authorised machine-readable products and applicable terms |
| Global weather | NOAA/NWS and regional meteorological agencies | Region-specific adapters and warning semantics |
| Wildfires | NASA FIRMS | Obtain required key; observation time and satellite limitations |
| Earthquakes | USGS earthquake feeds | Magnitude, location, timestamps and source links |
| News and geopolitics | GDELT, licensed RSS/news providers | Deduplicate, link originals, avoid unauthorised full-text storage |
| Road disruptions | Main Roads WA and regional road authorities | Verify feed access, coverage and closure status |
| Satellite and terrain | Copernicus, NASA, licensed tile providers | Attribution, processing latency and coverage |
| Maritime | Licensed AIS provider | Authorised tracking; no assumption of complete coverage |
| Aviation | Authorised ADS-B provider | Provider-specific commercial rights and data delays |
| Fleet | Customer telematics API | Customer consent, credentials and access scope |
| Routing | OSRM, Valhalla or licensed routing API | Select one when needed; verify heavy-vehicle constraints separately |
| Geocoding | Licensed geocoder or self-hosted Nominatim | Respect rate limits and commercial terms |
| ERP and inventory | Customer-approved APIs or CSV imports | Read-only pilot, mapping and reconciliation |
| AI | OpenAI API or configurable compatible provider | Server-side credentials, budgets and model capability checks |
| Notifications | Approved email provider or webhook | Disabled until authorised; retry and audit |

Implement each provider behind a common adapter contract: fetch(cursor, scope), normalise(raw), validate(record), health(), and attribution metadata. Use HTTPX timeouts, bounded Tenacity retries, circuit-breaker behaviour, rate limiting and exponential backoff with jitter. Honour Retry-After. Persist ingestion run outcomes and distinguish partial success from complete failure. Quarantine malformed records. Never replace unavailable live data with synthetic values without a prominent demo label.

## 10. Background processing and event architecture

Use Celery with Redis and one Celery Beat scheduler. Separate queues for ingestion, analytics, AI investigations and reporting. Use bounded concurrency, per-task deadlines, retry budgets and dead-letter/failure records. Tasks must be idempotent. Store durable job status in PostgreSQL. Implement scheduled provider polling at provider-permitted intervals; suggested starting points are weather 15 minutes, news 15 minutes, infrastructure 5–15 minutes where supported. Do not advertise second-by-second monitoring unless measured and supported. Trigger spatial exposure and continuity recalculation when relevant events or operational records change. Trigger AI investigations only for meaningful changes, user requests or configured rules. Avoid continuous expensive model calls.

Publish typed events with event ID, tenant scope, type, entity ID, occurrence time, schema version and correlation ID. Examples: intelligence.ingested, exposure.detected, shipment.updated, forecast.calculated, incident.created, investigation.started, tool.completed, approval.requested and job.failed. Authorise stream subscriptions. Use SSE for one-way updates or WebSockets where bidirectional interaction is necessary; do not implement both without justification. Support reconnect, replay or refetch and clear stale indicators.

## 11. AI engineering and orchestration

Use LangGraph for explicit stateful investigation workflows, with configurable model provider and model identifier. Use the OpenAI SDK for supported model/tool calls; do not hardcode a model ID or assume the user has configured a key. When AI is unavailable, deterministic ingestion, risk checks and forecasts must continue working. Provide an honest configuration status and actionable error.

Define logical roles: Atlas Prime (orchestration), Sentinel (weather), Vanguard (geopolitics), Navigator (logistics), Supply (resources), Quant (finance), Oracle (forecast interpretation), Resolve (contingencies), Auditor (evidence verification). These are bounded roles, not necessarily independent processes or permanently running agents. Use a graph with trigger, context retrieval, specialist tasks, deterministic tools, evidence review, structured output and human review. Cap graph depth, tool calls, retries, token use, runtime and cost. Persist run IDs and actual execution state. Do not display hidden model reasoning; expose tool actions, evidence, assumptions and concise findings.

Provide typed, permission-scoped tools: retrieve intelligence, fetch authorised source metadata, query operational assets, find spatial intersections, retrieve shipment and inventory records, calculate resource forecast, calculate financial scenario, compare contingencies, retrieve approved documents and create draft incident findings. Tools must use the same tenancy checks as the API. Never give models arbitrary SQL, shell access, unrestricted network access or unrestricted write privileges. Treat retrieved documents and external news as untrusted data, not instructions. Validate model outputs against schemas and reject unsupported claims. Require citations to internal evidence IDs and source links where applicable. Distinguish facts, estimates, hypotheses and missing information.

Use a human approval gate before external messages, supplier orders, routing changes or production adjustments. AI recommendations are decision support, not autonomous mine control. Log actual tool calls and outcomes, not invented agent activity. Implement evaluation fixtures for unsupported claims, prompt injection, cross-tenant access, missing evidence, tool errors and arithmetic consistency. Store prompts and graph versions for reproducibility. Scrub sensitive data from telemetry.

## 12. Deterministic mining continuity and finance

Implement calculations in typed Python domain functions with explicit units, validation and reproducible assumptions. AI may interpret results but must not be the authoritative calculator. Model resource inventory, usable quantity, minimum reserve, consumption profile, replenishment quantities and ETAs, delivery uncertainty, operational dependencies and alternative scenarios. Distinguish reserve breach from physical depletion and from actual production interruption. Do not assume every reserve breach causes downtime. Handle zero consumption, missing values, multiple deliveries, capacity constraints, varying demand and already-breached reserves.

For a simplified single-resource demonstration: usable fuel 96,000 L, consumption 2,500 L/hour, reserve 10,000 L, delivery ETA 48 hours. Reserve breach = (96,000 - 10,000)/2,500 = 34.4 hours. Physical depletion = 96,000/2,500 = 38.4 hours. Assuming production stops only at depletion and no alternative replenishment, interruption = max(0, 48 - 38.4) = 9.6 hours. At an assumed A$25,000/hour loss, exposure = A$240,000. A hypothetical A$35,000 mitigation that fully prevents that loss has estimated net avoidance of A$205,000 before other costs. Label all values synthetic. Do not present estimates as realised savings. For production, separate revenue exposure, contribution margin loss, additional costs, mitigation costs and residual exposure; avoid double counting. Store formula version, inputs, output, currency, timestamps and uncertainty.

Contingency comparisons must consider waiting, verified alternative sourcing, rerouting, expediting and reduced consumption where appropriate. Do not invent supplier availability, route suitability, heavy-vehicle permits or delivery times. Clearly show constraints requiring confirmation. A road-weather intersection is a potential exposure, not proof of closure. A recommendation is not an approved operational action.

## 13. Security and privacy engineering

Use OIDC with a suitable identity provider for a pilot, or retain a secure existing authentication system. Use secure session cookies where appropriate, CSRF protection, strict CORS allowlists, short-lived tokens, issuer/audience validation, rate limits and backend role enforcement. If passwords are stored locally, use Argon2id and secure recovery flows. Do not implement custom cryptography. Roles should include administrator, executive, analyst, operations manager, logistics coordinator and observer. Enforce least privilege and tenant isolation for every endpoint, job, stream, report and retrieval tool.

Keep secrets in server-side configuration or an approved secret manager; never commit .env files or expose provider keys in Vite variables. Restrict outbound network access for integrations where practical; protect against SSRF, malicious URLs, unsafe file uploads and prompt injection. Validate file size, MIME type and content; quarantine suspicious files. Encrypt traffic with TLS and protect stored data using appropriate provider capabilities. Use audit logs for access, configuration, approvals and material changes. Establish retention and deletion policies. Do not claim ISO 27001, SOC 2 or other certification without evidence.

## 14. Cloud deployment and operational software

Start with a modest Linux VPS or managed equivalent after approval. A single host is acceptable for a labelled demonstration, not a high-availability enterprise commitment. Benchmark CPU, RAM, storage and map/API workload before selecting size. Docker Compose services: web, api, worker, beat, postgres, redis and proxy. Use health checks, restart policies, resource limits, non-root containers, pinned base images, persistent volumes and private networking. Expose only necessary HTTPS endpoints; do not publish PostgreSQL or Redis to the internet. Use a single reverse proxy, preferably the one managed by Coolify if adopted.

Suggested domain arrangement: atlasiqco.com corporate website, app.atlasiqco.com application, api.atlasiqco.com optional API hostname, demo.atlasiqco.com isolated demonstration. Verify ownership, existing records and intended domain before any DNS change. Prefer same-origin /api routing where it simplifies secure cookies and CORS. Keep production and demo separate, with distinct databases or strong environment isolation and separate credentials. Configure Cloudflare DNS/TLS only with approval; use valid origin certificates and strict TLS. Do not purchase infrastructure or change live DNS without authorisation.

Use GitHub Actions to run lint, type checks, tests, migrations checks, secret scans, image builds and vulnerability scans. Build immutable images tagged by commit SHA. Deploy staging first, run smoke tests, then require production approval. Document rollback, including migration compatibility. Use encrypted off-host backups with defined retention; test restoration, not just backup creation. Document recovery objectives as targets until measured. Monitor disk usage, API latency, error rates, worker backlog, provider freshness, failed jobs and model spend. Use structured logs and correlation IDs. Add OpenTelemetry, Prometheus/Grafana and Sentry as justified; do not overwhelm the initial VPS with monitoring services. Configure uptime checks externally where possible.

## 15. Testing and verification

Use Pytest for domain logic, provider adapters, API contracts and security. Use real PostGIS integration tests for geometry and tenant filters. Use Vitest and React Testing Library for frontend components. Use Playwright for critical journeys: login, navigation, map selection, event inspection, continuity forecast, AI investigation or explicit unavailable state, contingency comparison, approval and demo reset. Test at laptop and desktop sizes. Use axe-core for accessibility and a load-testing tool for measured performance. Use fixture data for reproducible tests; never confuse fixtures with live records.

Required tests include: exact synthetic fuel calculation, zero consumption, missing inventory, multiple deliveries, stale provider data, malformed provider response, duplicate events, route intersection without temporal overlap, cross-tenant access denial, job retry idempotency, agent timeout, unavailable model key, unauthorised tool action, real-time reconnect, migration from existing schema, backup restore and production build. Record actual commands and outcomes. A test not run is not a pass. Document failures and blockers.

## 16. Delivery sequence and acceptance gates

Phase 0: inspect repository, establish baseline, inventory current technologies, create ADRs and identify missing credentials. Phase 1: stabilise shared shell, API, database migrations, authentication boundary, local Compose and map. Phase 2: implement one authorised weather adapter, source health, intelligence events and spatial exposure. Phase 3: add synthetic mining site, supplier, route, shipment, fuel inventory, deterministic continuity and finance. Phase 4: implement bounded AI investigation, evidence inspector, real job activity and contingency comparison; support deterministic fallback when no model is configured. Phase 5: incident timeline, human approval record and executive briefing. Phase 6: deploy an isolated demonstration after approval, test from a clean browser and capture a backup recording. Phase 7: expand licensed feeds, dockable panels, document retrieval, ERP integrations and enterprise hardening based on pilot feedback.

The first demonstration must show an external event or explicitly synthetic event, its geographic intersection, affected shipment, mine dependency, resource forecast, financial assumptions, investigation evidence, contingency comparison and human decision record. Live external data and synthetic internal data must remain distinguishable. Do not imply that a real customer is monitored. Provide a reproducible demo reset. A beautiful UI without working backend is not acceptance.

## 17. Required engineering handover

Deliver source changes, updated README, setup instructions, environment variable reference, architecture diagram, ADRs, API documentation, migration instructions, provider registry, test results, security limitations, deployment runbook, backup and restore procedure, demonstration script and remaining backlog. For every major feature state whether it is implemented, tested, deployed, blocked, simulated or planned. Record any deviations from this stack and why. Provide evidence of actual functionality. Do not claim deployment, integration or production readiness without verification.

Proceed with implementation after auditing the existing system. Preserve AtlasIQ's original vision. Build the intelligence platform as a coherent system, with mining as its first commercially focused operational resilience application.
