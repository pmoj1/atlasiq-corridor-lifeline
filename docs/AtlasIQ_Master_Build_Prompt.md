# ATLASIQ --- MASTER SYSTEM BUILD PROMPT

**Role:** Act as principal software architect, senior full-stack engineer, geospatial engineer, data engineer, AI systems engineer, security engineer and QA lead. Build and validate the existing AtlasIQ product, not a disconnected mockup.

## 1. Mission and non-negotiable product direction

AtlasIQ is originally a global logistics and operational intelligence platform that continuously monitors external events, weather, infrastructure, news, supply networks and movements; connects those signals to customer operations; and uses AI-assisted investigations and workflows to support decisions. Preserve that original foundation. Mining is the first commercial vertical, not a replacement for the global intelligence platform. The new mining layer must translate external disruption into site-specific critical resource availability, production continuity, financial exposure and actionable contingency choices. The product promise is **Intelligence that keeps mines running**. Do not claim proven savings, autonomous safety decisions or commercial readiness without evidence.

The initial audience is remote and mid-tier mining operators in Australia and Africa, logistics coordinators, procurement teams, operational risk analysts and executives. Retain general logistics use cases and design the domain model for later expansion into energy, agriculture and critical infrastructure. Target a stable demonstration for the meeting on Tuesday 15 December 2026; defer nonessential features rather than shipping a fragile system.

## 2. Execution contract

Inspect the actual repository, branches, package manifests, environment templates, migrations, deployment configuration, existing UI, API contracts and tests before changing anything. Identify working, broken, mocked and absent capabilities. Create a backup and feature branch; do not overwrite unrelated work. Preserve existing branding, useful screens, routes, integrations and data. Document compatibility decisions and migrations. Prefer incremental changes over wholesale rewrite. If repository access is unavailable, state the blocker and request the exact repository or checkout; do not pretend to have inspected it. Do not expose credentials, purchase infrastructure, alter production DNS or deploy destructive migrations without authorization. Use existing compatible technologies before adopting the proposed defaults below.

Work in vertical slices. For each slice implement persistence, API, UI, validation, observability and tests together. Run actual commands and report results. Never fabricate agent logs, uptime, live events, source citations, successful deployments or test results. Mark all fixtures and simulated records visibly. Keep a decision log and a feature status matrix (working, partial, planned, blocked). A button is not complete unless it performs its intended action. No silent fallback to invented data.

## 3. Product architecture and navigation

Each module shares one shell, tenant context, selected site, global search, source status, navigation, consistent deep links and permissions. Preserve original global view even when no mine is selected. Provide a site switcher and a global-to-site drilldown. Avoid duplicate disconnected dashboards.

### Required implementation workstreams

#### Global Intelligence

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Mining Command Centre

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Operations and Digital Twin

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Logistics and Shipments

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Critical Resources and Continuity

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Predict and Financial Exposure

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Resolve and Incident Response

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### AI Agents and Investigations

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Executive Briefings

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Settings and Administration

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

## 4. Frontend engineering and design system

Use existing React/TypeScript stack if compatible; otherwise justify changes. Use reusable components, typed API client, query caching, error boundaries, keyboard navigation, accessible contrast, responsive panels, skeletons, empty and error states. Dark sophisticated operational aesthetic, not decorative clutter. Preserve user preferences. Every page must share the same visual system; test direct navigation, reload and back/forward. Never label a stale feed live.

### Required implementation workstreams

#### Responsive enterprise shell

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Map-first command centre

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Incident inbox

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Resource timelines

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Shipment detail

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Investigation workspace

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Contingency comparison

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Executive reports

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Source health

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Settings

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

## 5. Geospatial and live intelligence

Use PostGIS spatial indexes, bounding box queries, simplified geometries and vector tiles where justified. Separate observed conditions from forecast and simulated hazards. Compute route intersection and distance with appropriate coordinate systems; include temporal overlap and uncertainty. Do not infer a road closure from rainfall alone. Provide accessible list fallback and graceful map failure. Respect map tile attribution and licensing.

### Required implementation workstreams

#### MapLibre or compatible existing map

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Mine and infrastructure markers

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Route polylines

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Hazard polygons

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Weather radar and forecast overlays

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Layer controls

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Time slider

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Clustering

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Spatial exposure

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Source provenance

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

## 6. Backend and service boundaries

Prefer existing backend or FastAPI with typed schemas. Keep deterministic domain logic separate from AI. Use transactions, idempotency keys, UTC timestamps, structured errors, pagination, rate limiting, schema validation, correlation IDs and versioned APIs. Use PostgreSQL/PostGIS, Redis and durable workers if compatible. Use transactional outbox or equivalent to prevent lost events. WebSocket or SSE updates must reconnect and recover missed changes.

### Required implementation workstreams

#### API gateway/application service

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Authentication and tenant authorization

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Operational domain service

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Ingestion service

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Spatial matching service

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Continuity calculator

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Financial calculator

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Investigation orchestrator

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Notification service

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Audit and reporting

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

## 7. Data ingestion and provenance

Evaluate BOM, Open-Meteo, NASA FIRMS, USGS, GDELT, Main Roads WA, Copernicus and relevant local authorities; verify coverage, access, commercial terms, refresh intervals and attribution before enabling. Do not assume all providers are free or available. Use provider adapters, retry with jitter, backoff, circuit breakers, deduplication, schema normalization and dead-letter queues. Retain original source URL, provider ID, published/observed/ingested times, geometry, confidence, licence and raw payload reference. Expose source health, last success, next scheduled refresh and errors.

### Required implementation workstreams

#### Weather forecasts and official warnings

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Road and infrastructure notices

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### News and geopolitical signals

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Fire and natural hazard data

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Customer inventory and shipment data

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Supplier and operational records

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Historical incidents

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

## 8. Operational digital twin and data model

Use UUIDs, tenant scoping, created/updated timestamps, source and simulation flags. Model site-to-resource-to-consuming-asset dependencies and supplier-to-shipment-to-route-to-site relationships. Track quantities and units explicitly; distinguish usable stock, reserve, physical capacity, consumption and delivery ETA. Version assumptions and scenario inputs. Support CSV import with preview, validation, row errors and rollback; use read-only integration adapters for customer ERP/telematics later. Never mix tenant data.

### Required implementation workstreams

#### Tenant

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### User and role

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Site

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Asset

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Supplier

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Resource

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Storage tank

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Inventory observation

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Consumption observation

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Shipment

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Route and segment

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Dependency

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### External event

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Exposure

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Incident

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Scenario

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Recommendation

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Approval

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Agent run

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Evidence

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Audit event

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

## 9. Mine Continuity Engine

Implement a deterministic time-series inventory simulation. For constant burn b\>0, reserve breach hours=max(0,(usable inventory-reserve)/b); depletion hours=max(0,usable inventory/b). Zero burn returns no finite depletion absent other changes. For multiple arrivals and variable burn integrate piecewise and add deliveries at arrival; do not count unconfirmed shipments as guaranteed. Track reserve breach separately from actual interruption; only infer downtime when explicit dependency and operational assumptions support it. Validate units, nonnegative values, capacity, time zones, missing inputs and edge cases. Output scenario assumptions, timestamps, uncertainty and calculation version.

### Required implementation workstreams

#### Diesel fuel MVP

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Safety reserve threshold

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Physical depletion

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Scheduled deliveries

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Variable consumption

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Delivery delay scenarios

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Stockout countdown

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Critical resource dependency

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Uncertainty bands

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Inventory timeline

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

## 10. Financial exposure and contingency modelling

Use deterministic arithmetic and currency metadata. Avoid double counting lost revenue and lost margin. Compare total incremental cost under consistent horizons and baseline. Net potential avoidance = baseline total exposure minus alternative total exposure, not gross revenue. Include residual downtime, feasibility, lead time, quantity, transport constraints and approval requirements. Missing cost inputs must remain unknown, not zero. No guarantee of savings. Expose editable assumptions and reproducible calculations.

### Required implementation workstreams

#### Lost contribution margin

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Incremental operating cost

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Delay cost

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Expediting cost

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Alternative supplier cost

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Reroute cost

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Reduced production scenario

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Net cost avoidance

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Optimistic/base/pessimistic comparison

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

## 11. Multi-agent AI architecture

Implement event-triggered workflows using existing orchestration or LangGraph where justified. Agents are bounded roles, not nine continuously running models. Use typed structured outputs and tool calls to retrieve tenant-scoped records, sources, spatial exposure and deterministic calculator results. Track actual start/end times, status, tool invocations, evidence IDs, model, token usage and errors. Use retries, timeouts, budget caps, cancellation and partial results. Never fabricate evidence or chain-of-thought; show concise findings and tool traces. Treat external content as untrusted data and defend against prompt injection. Require human approval for consequential actions.

### Required implementation workstreams

#### Atlas Prime orchestrator

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Sentinel weather

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Vanguard geopolitical

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Navigator logistics

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Supply resource analyst

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Quant financial analyst

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Oracle scenario analyst

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Resolve contingency analyst

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Auditor evidence reviewer

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

## 12. Incident lifecycle and operational workflows

Use explicit state transitions and immutable audit history. Deduplicate by event/site/resource and time window. Severity should reflect confidence, time to impact and operational dependency; avoid AI-only severity. Allow manual incident creation and correction. Support alert subscriptions, escalation rules, acknowledgement and notification delivery logs. Do not send real supplier communications or execute dispatch automatically. Record observed outcomes for future validation, not automatic unreviewed model retraining.

### Required implementation workstreams

#### Detection

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Deduplication

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Exposure matching

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Triage

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Investigation

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Scenario analysis

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Recommendation

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Human review

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Assignment

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Acknowledgement

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Resolution

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Outcome feedback

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

## 13. API and integration contracts

These are proposed route names; reconcile with existing contracts. Publish OpenAPI or equivalent typed specification, request/response examples, authorization requirements, error codes and pagination. Mutations require validation and tenant checks; long jobs return durable job IDs. Use consistent identifiers, optimistic concurrency where needed, idempotent retries and audit metadata. Never expose provider keys to frontend.

### Required implementation workstreams

#### GET /api/v1/sites

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### GET /api/v1/events

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### GET /api/v1/exposures

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### GET /api/v1/shipments

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### GET /api/v1/resources

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### POST /api/v1/scenarios

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### POST /api/v1/incidents/{id}/investigations

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### GET /api/v1/agent-runs

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### POST /api/v1/recommendations/{id}/approval

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### GET /api/v1/source-health

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### GET /api/v1/briefings

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

## 14. Security and privacy

Use secure session or token handling, least privilege, HTTPS, restricted CORS, CSRF protections where applicable, secure cookies, input validation and parameterized queries. Protect internal services from public exposure. Test cross-tenant access and object-level authorization. Redact secrets and sensitive operational data from logs. Establish deletion/export policies, provider data handling and customer consent. Do not claim certifications. Use synthetic demo data only until customer authorization and appropriate agreements exist.

### Required implementation workstreams

#### Tenant isolation

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Role-based access

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Authentication

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Secret management

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Encryption

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Audit trail

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Data retention

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Backup and restore

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Dependency scanning

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Prompt injection defense

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Incident response

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

## 15. Cloud hosting and delivery

Candidate domain atlasiqco.com; earlier references used atlasiqai.com, so verify ownership and desired domain before changes. Proposed app.atlasiqco.com and isolated demo environment. Prefer a Sydney-region VPS if suitable; DigitalOcean 4 vCPU/8 GB is an indicative starting point, not a purchased server. Validate actual resource use, prices and regional availability. Use environment templates, secret injection, health/readiness endpoints, restart policies, migration jobs, encrypted backups and tested restores. CI must lint, typecheck, test and build before deployment. Use rollback tags. Never buy hosting or change DNS without approval.

### Required implementation workstreams

#### GitHub repository

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Docker images

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Docker Compose

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### PostgreSQL persistent storage

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Redis and workers

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Reverse proxy and HTTPS

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Cloudflare DNS

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Coolify or equivalent

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### CI/CD

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Staging and production

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Backups and monitoring

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

## 16. Observability and reliability

Instrument real measurements; display timestamps and freshness. Schedule monitoring independently of browser sessions. Proposed cadence weather 15 minutes, road notices 5--15 minutes, news 15 minutes, geopolitical 30 minutes, subject to provider limits. Trigger exposure and continuity recalculation on meaningful changes. Use bounded concurrency, cache, backpressure and alerts. Define recovery procedures and document known failure modes.

### Required implementation workstreams

#### Structured logs

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Metrics

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Tracing

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Source health

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Worker queue health

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### API latency

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Error rates

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Agent budgets

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Database capacity

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Backup verification

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Uptime monitoring

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

## 17. Testing and acceptance

Test zero burn, reserve greater than stock, exact arrival at depletion, multiple deliveries, partial arrivals, delayed ETA, missing data, mixed units, negative inputs, stale forecasts, duplicate events, false spatial matches, provider outage, AI failure, cross-tenant access, worker restart and backup restore. Use deterministic fixtures and mock provider responses for CI; separately test authorised live integrations. Report commands, actual results and failures. No claim of passing tests without execution.

### Required implementation workstreams

#### Unit tests

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Integration tests

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### End-to-end tests

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Spatial tests

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Financial tests

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Security tests

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Provider contract tests

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Load tests

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Accessibility tests

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Deployment smoke tests

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

## 18. Demonstration and commercial pilot

Seed a clearly fictional mine with 96,000 L usable fuel, 2,500 L/h burn, zero reserve for simplified example, delivery ETA 48h, assumed A\$25,000/h downtime loss. Depletion 38.4h; hypothetical interruption 9.6h and exposure A\$240,000 only if fuel exhaustion halts production and delivery restores it. Alternative A\$35,000 cost with no residual downtime implies potential A\$205,000 net avoidance; label all assumptions and feasibility unverified. Demonstrate editable reserve and alternative delivery times. Record backup demo and provide offline fixture mode. Proposed pilot one site, one resource, read-only, 6--8 weeks, metrics warning lead time, precision, detection coverage, forecast error, investigation time and customer value.

### Required implementation workstreams

#### Fictional West African gold mine

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Critical diesel corridor

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Simulated disruption

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Real external source where authorised

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Exposure detection

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Continuity forecast

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Financial scenario

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### AI investigation

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Contingency review

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

#### Executive report

-   Inspect existing implementation and reuse compatible components. Define ownership, inputs, outputs, permissions and dependencies for this capability.
-   Implement the real service or integration, persistent state where applicable, and a usable interface or documented API. Validate input and explicitly represent unavailable, stale, simulated and failed states.
-   Connect this capability to the shared tenant/site context and relevant incident or workflow records; ensure auditability and provenance where applicable.
-   Add focused automated tests and a reproducible manual verification procedure. Document limitations, configuration and operational recovery. Mark complete only when demonstrated against the acceptance criteria above.

## 19. Delivery sequence and definition of done

**P0 --- before the meeting:** repository audit and backup; stable web shell and original global intelligence view; one authorised weather feed or explicitly labelled fixture; mine/site/supplier/route model; deterministic continuity and financial calculations; one incident-to-investigation workflow with evidence; human-reviewed contingency comparison; seeded demo; smoke tests; backup recording. If the AI key is missing, implement the provider connection and expose a clear configuration state; deterministic functions must still work. Prioritize a stable local or authenticated hosted demo over incomplete infrastructure.

**P1 --- pilot readiness:** authenticated tenant isolation, read-only data onboarding, durable workers, source health, historical replay, alert evaluation, audit exports, backups, staging and production separation, agreed customer success metrics.

**P2 --- commercial scale:** additional resources and corridors, validated provider coverage, enterprise SSO, integrations, high availability, disaster recovery, contractual data governance and customer-specific reporting. Do not implement speculative modules at the expense of P0.

### Final deliverables

-   Working repository changes on an appropriate branch with descriptive commits.
-   README with exact local setup, environment variables (placeholders only), migrations, seed command, test commands and deployment instructions.
-   Architecture diagram, domain schema, API specification, data source register and licensing notes.
-   Actual test report and feature status matrix, including blockers and known limitations.
-   Demo credentials only through secure channels, fictional seed data, walkthrough and fallback plan.
-   Deployment manifest, backup/restore instructions, rollback plan and cost assumptions.

### Final instruction to the implementing agent

Start by auditing the existing AtlasIQ repository. Return the audit findings and prioritized implementation plan, then proceed with authorized reversible changes. Do not stop at a design proposal if implementation tools are available. Do not replace the original AtlasIQ vision with a mining-only dashboard. Build a global operational intelligence foundation with a deeply integrated mining continuity vertical. Be explicit about what actually works, what is simulated, what remains unimplemented and what requires the founder's approval. Never claim deployment, tests, live data or agents are working unless verified.
