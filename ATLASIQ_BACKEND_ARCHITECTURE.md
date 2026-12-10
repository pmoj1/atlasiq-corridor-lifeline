# AtlasIQ backend architecture

10 December 2026. Initial product baseline `f77946e`, sealed initial audit `fd20f59`; local remediation branch `codex/backend-remediation-20261210`. This describes the observed implementation, not the preferred future stack. Until the lead restarts the main process, source remediation is not evidence of a live runtime fix.

## Current system and repository

The initial full Git-tree audit inspected 1,227 tracked paths, including 761 omitted by the sparse checkout, and 90 tracked Python sources. It found 36 core Python modules; the current remediation context contains 37. Creative tooling and the older Australia desk are separate from the mining/global command shell. [Full-tree evidence](artifacts/backend-audit/stack-infra/full-tree-source-inventory.json), [source imports](artifacts/backend-audit/stack-infra/source-imports.json), [software inventory](ATLASIQ_SOFTWARE_INVENTORY.md).

```mermaid
flowchart TB
  Browser[Browser: static shared shell and MapLibre] --> Gateway[ThreadingHTTPServer gateway]
  Gateway --> Legacy[Compatibility JSON handlers]
  Gateway --> Typed[In-process FastAPI and Pydantic bridge]
  Typed --> Domain[Domain records and deterministic continuity engine]
  Legacy --> Domain
  Domain --> DB[(Local SQLite ledger)]
  Gateway --> Jobs[Process-local investigation executor]
  Jobs --> DB
  Jobs --> Tools[Bounded read-only tools]
  Tools --> Domain
  Tools -. configured requests .-> Model[OpenAI Responses HTTP]
  Gateway --> Weather[Opt-in weather monitor thread]
  Weather -. fixed destination .-> Forecast[Open-Meteo point forecasts]
  Gateway --> Context[Explicit source refresh]
  Context -. fixed destination .-> USGS[USGS catalogue]
  Gateway --> Agents[Opt-in changed-feed analysis thread]
  Agents --> Tools
  Weather --> Cache[Local persisted weather snapshot]
  Agents --> DB
```

The Python standard library hosts HTTP, threads, SQL and outgoing HTTP. FastAPI supplies typed routes through an in-process bridge; installed Uvicorn is not the actual listener. HTTPX and OpenTelemetry API are installed without corresponding core client/instrumentation integration. No separately deployed broker, worker or telemetry collector was observed. External arrows show code capabilities, not calls made by this audit.

## Storage, calculations and event boundaries

SQLite holds persisted domain records, assessments, investigations, job events and approval/audit records. SQL transactions and additive table initialization are actual local capabilities. They are not a PostgreSQL migration system, row-level tenant isolation or PostGIS spatial matching. Weather snapshots also use a local file with atomic replacement. Persistent storage must be mounted and backed up deliberately when deployed.

```mermaid
sequenceDiagram
  participant U as Analyst
  participant H as HTTP gateway / typed API
  participant E as Deterministic engine
  participant D as SQLite
  participant J as In-process job executor
  U->>H: Save scenario / calculate
  H->>E: Validated inventory, arrival and burn assumptions
  E-->>H: Inventory trace, continuity and exposure
  H->>D: Persist assessment
  U->>H: Request investigation for assessment
  H->>J: Queue actual job
  J->>D: Persist actual stage/tool events
  J->>E: Read-only calculation / comparison tools
  J->>D: Persist result and brief
  U->>H: Record human approval or rejection
  H->>D: Persist decision and reason
  Note over H,D: Approval does not dispatch transport or execute a contingency
```

The engine separates reserve policy from physical depletion, supports explicit planning arrivals and burn changes, and keeps synthetic assumptions labelled. Investigation tool events are not an enterprise event bus. A single executor and process-local scheduler cannot provide broker-backed distributed recovery, cross-instance ownership or a transactional outbox. Restart and failure semantics must be tested for each deployment mode.

AI execution requires configured model access and explicit workflow policy. Credentials belong outside the source tree. A model narrative is separate from deterministic calculation and source provenance; a configured model is not proof of a successful verified run. Attempts and failures must remain auditable. Null attempt counts now display Unknown rather than an invented zero. This audit made no paid/model request.

## Forecast and source semantics

Forecast points are real model output at illustrative coordinates, not verified operating-mine telemetry, road closure detection or supplier confirmation. Retrieval time, forecast valid time and unknown model-initialization time remain distinct. Current local remediation requires both recent retrieval and a current hourly frame at every point. Old retrievals, latest-check errors and missing or invalid current coverage remain stale. Partial measurements remain partial. This replaces the earlier policy that could expire an otherwise current 48-hour series solely because its first frame was old.

The frontend's lightweight monitor-status update is independent of chart rendering, so a hidden Intelligence view no longer prevents command-footer state from updating. Nine focused freshness tests and all 11 frontend tests passed in this specialist's fresh run. [Independent review](artifacts/backend-audit/remediation/review/lead-monitor-review.md). These are source-level checks, not proof the main service has restarted or that a provider currently succeeds.

## Deployment and trust boundary

```mermaid
flowchart LR
  Internet[Future authorized users] -. unverified hosting / TLS .-> Proxy[Prepared reverse-proxy boundary]
  Proxy -. not deployed by this audit .-> Image[Prepared Python container]
  Image --> Volume[(Required persistent local volume)]
  Source[Local source and locked dependencies] --> Filter[Docker-specific context exclusions]
  Filter --> Image
  Secret[Runtime secret injection outside source] -. deployment responsibility .-> Image
  CI[Local GitHub Actions YAML] -. no remote run observed .-> Source
```

The initial container context excluded required application source through `**/*credentials*`, reproducing an actual startup ImportError. The local repair explicitly re-includes only `corridor_lifeline/mining_credentials.py`. Three focused tests now retain all current core sources, exclude temporary fake credentials/environment/output files, import the deployed closure, start the actual filtered CLI with non-secret dummy model environment values and unchanged HOME and check health. The matcher intentionally approximates only the current ignore grammar. **Docker is unavailable; image build, Compose, Linux permissions, volume survival and container health remain blocked.** [Context proof](artifacts/backend-audit/remediation/stack-infra/context-remediation-proof.json).

The existing CI discovers the new Python regression; its frontend command now includes all frontend test files. The initial public GitHub check returned zero workflow runs and only an older remote main. No workflow was triggered or source pushed during this work. Prepared CI and deployment files are not evidence of operational cloud hosting. Mutable base-image/action tags and dependency hashes remain release debt.

## Measured behavior and limits

A fresh isolated, credential-free initial fixture test measured 193.319 ms startup through typed readiness, 70 serial HTTP reads and 144 concurrent reads at concurrency 1/4/8 with zero errors. At concurrency 8, median latency was 6.446 ms and maximum 33.001 ms. SQLite integrity was `ok`. Process peak RSS was 67,354,624 bytes including harness and clients; it is not production memory sizing. No non-loopback/model/provider calls occurred. [Raw performance evidence](artifacts/backend-audit/stack-infra/runtime-performance.json). These are short warm loopback measurements, not enterprise capacity or cloud SLA evidence.

No structured request tracing, operational metrics pipeline, external alerting or automatic encrypted off-host backup was established. Health endpoints and persisted job records offer useful local visibility, while installed OpenTelemetry alone adds none of those operational guarantees. PostgreSQL/PostGIS, distributed queues, identity-backed multi-tenant RBAC, authoritative geospatial exposure and production recovery remain explicit gaps or later-stage work. Do not present a preferred-stack diagram as current architecture.

Public DNS/HTTP checks do not establish ownership of either `atlasiqco.com` or the earlier `atlasiqai.com`. Root `atlasiqco.com` resolved during the audit; HTTPS failed from the audit environment, and proposed subdomains did not resolve. No global outage conclusion follows. Exact hostname and authenticated account control must be verified before any DNS change. Commercial feed rights, cloud account ownership, TLS, backup and deployment authorization remain release gates. No DNS, purchase or deployment action occurred.

Overall acceptance and complete regression results belong to the lead's [final test evidence](artifacts/backend-audit/remediation/tests/test-results.json). This report grants no whole-backend or production PASS. The sealed [initial findings](artifacts/backend-audit/stack-infra/architecture-findings.md) remain unchanged for comparison.

## Integrated lead verification and runtime handover

The final integrated backend suite passed **215/215**, with zero failures/errors/skips; all **11 Node behavior checks** also passed. Syntax, actual generated OpenAPI drift and offline corridor examples passed. These counts are separate from specialist focused probes. [Exact final results/source hashes](artifacts/backend-audit/remediation/tests/test-results.json).

The lead replayed an actual isolated API/job/incident/planning-decision/export subset and checked all eight current views at 1440×900, including reload and downloaded briefing. This does not complete the missing source-event/spatial chain. After a private local backup, main port 8780 was restarted with the existing data and explicit weather monitoring; readiness/core compatibility and database integrity are OK. Automatic AI remains disabled with cap 1 / used 1 and the historical run preserved. The app normally loads its configured key; auditors did not read or display secret values. QA services were stopped. [Runtime evidence](artifacts/backend-audit/remediation/main-runtime-final.json). Full classification remains **LEVEL 1 — BASIC PROTOTYPE**, as defined in [the compliance report](ATLASIQ_BACKEND_COMPLIANCE_REPORT.md). No paid call, remote push or cloud deployment occurred.
