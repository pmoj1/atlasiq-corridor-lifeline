# Initial release, stack and infrastructure audit

Baseline `f77946ee2a7164925d269fc9d513ae97612d67b4`, branch `fix/ui-compliance-20261210`. This is an initial audit, not remediation or a deployment claim. Only this artifact directory and `/tmp/atlasiq-backend-audit-stack/` were written. Product, CI and infrastructure configuration were not changed. No package/software installation, weather/catalogue/model request, purchase, push, DNS change or cloud action occurred. Private key contents, environment dumps and process command-line credentials were not read.

The Release role, project instructions, current README/status and all three masters were reviewed; the Technology directive is the primary inventory source. The new 2,047-line backend audit directive was read, including its full worker/AI/engine/security/container/CI/observability/recovery requirements. Spec hashes and line counts are in `source-manifest.json`. The inventory covers **all 88 preferred technologies in Technology §2**, not just the shorter new-audit list. Installed metadata for all 20 project Python distributions is separate from those preferred rows. Conditional/Pilot/Later status is explicit. No substitute was labelled APPROVED ALTERNATIVE without specific approval evidence.

## Actual source and service boundaries

- Fresh full Git-tree inventory found **1,227 tracked paths**, including **761 omitted from the sparse working tree**. All **90 tracked Python sources** were inspected through Git, along with package/requirements/Docker/Compose/CI/environment-template files. The unrelated creative `package.json` uses Hyperframes; it is not a React/Vite product application. Full file/hash/size inventory: `full-git-tree.txt`; source/manifest inventory: `full-tree-source-inventory.json`.
- The current core contains 36 Python modules. Its only third-party product imports are FastAPI and Pydantic. Python standard-library `http.server`, `sqlite3`, `threading`, `ThreadPoolExecutor` and `urllib` carry major runtime responsibilities. No circular core relative-import cycle was found by AST inspection, including lazy imports; that is not proof of every possible dynamic import path.
- `ThreadingHTTPServer` is the actual HTTP process host. It serves static assets and legacy `/api/mining` handlers and calls an in-process FastAPI/Pydantic bridge for `/api/v1`. Uvicorn is installed but not the running ASGI host. HTTPX is installed but has no core product import. `opentelemetry-api` is installed without tracing/metrics integration. `openpyxl` and its XML dependency are not used by this core runtime; their presence does not establish current customer workbook ingestion.
- SQLite is the actual local ledger, with explicit SQL/transaction operations and additive `CREATE TABLE IF NOT EXISTS` initialization. PostgreSQL/PostGIS/pgvector, SQLAlchemy/Alembic/psycopg, Redis and object storage are absent from the integrated system. SQLite durability is a real local capability; it is not production tenant isolation, a migration framework or PostGIS spatial analysis.
- Jobs use one executor and persisted SQLite events. Weather/live-feed analysis use in-process threads; there is no separately deployable worker/scheduler service, Celery/Beat broker or general event outbox. Monitor work can run independently of the browser while the process is alive. The fixture probe deliberately left all monitors/model analysis disabled.
- Frontend: static HTML/CSS/JS, custom SVG charts/relationship graph and self-hosted MapLibre 6.21.0 with local Natural Earth data. React/TypeScript/TanStack/ECharts/React Flow/Dockview are not adopted. They remain preferred targets or documented temporary compatibility deviations; installing them would not itself complete missing functionality.

```mermaid
flowchart LR
  B[Browser / shared static shell] --> G[Python ThreadingHTTPServer gateway]
  G --> A[In-process FastAPI + Pydantic routes]
  G --> L[Compatibility JSON handlers]
  A --> D[Deterministic inventory / finance / domain services]
  L --> D
  D --> S[(SQLite local ledger)]
  G --> J[Single investigation executor]
  J --> S
  J --> T[Bounded read-only tools / fixed Responses HTTP client]
  G --> M[Opt-in process-local weather thread]
  M -. authorized runtime only .-> W[Open-Meteo evaluation endpoint]
  G --> U[Explicit USGS refresh]
  U -. authorized runtime only .-> Q[USGS catalogue]
  G --> V[Opt-in changed-feed analysis thread]
  V --> T
  T -. configured paid requests only .-> O[OpenAI]
  X[Original Australia desk / separate service] -. not integrated .-> B
```

External arrows describe source architecture; **this audit made no weather/catalogue/model call**. Read-only public GitHub, DNS, corporate-domain HEAD and official documentation checks are separate release evidence.

## Prioritized findings

| ID | Severity / scope | Evidence | Finding | Required action / acceptance |
|---|---|---|---|---|
| INF-01 | P1 release blocker; deterministic container startup defect | `deploy/mining-demo/Dockerfile.dockerignore:7-8`; `mining_server.py:410`; `docker-context-proof.json` | `**/*credentials*` removes required `corridor_lifeline/mining_credentials.py` from the Docker build context. A filtered-source startup reproduces `ModuleNotFoundError` before binding. Docker itself is unavailable, so no image-build success/failure is claimed. | Narrow secret exclusions so required source remains. Add an executable build-context import/startup regression and run actual image/Compose health/persistence checks on an approved Docker host. |
| INF-02 | P1 infrastructure gate | `tools-runtime.json`; Compose/Dockerfile | Docker/Compose are unavailable. No container creation, volume recreation, Linux build, TLS/proxy, staging or deployment verification exists from this audit. | Obtain an authorized compatible environment; build/run the actual immutable image, test permissions, memory limits, health, auth, volume survival and rollback. Do not promote prepared YAML to deployment-ready status. |
| INF-03 | P1 CI gate | `github-actions-runs.json`; `remote-heads.txt`; local `.github/workflows/atlas-demo.yml` | Public GitHub API returned **zero workflow runs**; remote exposes only old main `aae224d…`. Current YAML is local/unpublished. It runs unit/syntax/contract/offline checks, not a frontend framework build, image build, vulnerability/secret/type scans or deployment gate. | After authorization, publish and execute appropriate CI with results/artifacts. Add container-context regression immediately after initial audit preservation; do not trigger a workflow during this audit. |
| INF-04 | P1 production data/worker gate | `source-imports.json`; ADR0001; `inventory.json` | PostgreSQL/PostGIS, tenant repositories/migrations, Redis/Celery, transactional event publication, identity-backed authorization and distributed worker recovery are absent. | Retain a labelled synthetic local demo; migrate only through tested boundaries. Approve the target, schema/tenant/role model and worker semantics before customer use. |
| INF-05 | P2 release reproducibility | Dockerfile:1; requirements-platform.lock; CI action refs | Base image uses mutable `python:3.12-slim`, not a reviewed digest. pip pins versions but not hashes. CI actions use major tags. This stack subtask ran no SBOM or image scan. The separate security audit reports OSV checks for 20 installed packages with zero returned advisory entries; that is not a complete dependency or image-security clearance. | Record exact image/action provenance and validated dependency hashes or equivalent reproducible process. Scan actual chosen artifacts; do not claim dependencies vulnerability-free from pinning alone. |
| INF-06 | P2 observability | `mining_server.py:190-191`; `source-imports.json`; `inventory.json` | Request logging is suppressed for privacy. SQLite job/event records and health/status endpoints exist, but no structured request/error logs, correlation tracing, queue/latency/error metrics, alerts or external uptime monitoring is integrated. Installed OpenTelemetry API performs no instrumentation. | Add bounded redacted operational diagnostics and measured health/queue/provider metrics. Preserve secret redaction. Prometheus/Grafana/Sentry/Kuma are optional until a justified deployment calls for them. |
| INF-07 | P2 dependency/config debt | `python-installed.json`; `full-tree-source-inventory.json` | Uvicorn, HTTPX and OpenTelemetry API are installed but unused by the actual server path. `openpyxl` is also not imported by core product modules. Creative dependency files are separate, some unpinned; parallel legacy clients/services increase maintenance. | Confirm intended uses before cleanup. Remove or integrate direct unused dependencies with regression tests; do not remove required transitives blindly or install the entire preferred stack solely for a score. |
| INF-08 | P1 commercial feed gate | `official-sources.json`; source endpoint code | Open-Meteo's free endpoint is non-commercial/evaluation, while its terms explicitly include commercial products/promotional activity in commercial use. BOM RSS is personal/non-commercial only. No commercial entitlement was established. | Keep attribution and gaps; verify the exact demonstration/commercial use with the provider before publication or promotional use. Select licensed endpoints/terms and document retention/redistribution. No purchase or legal clearance is implied. |
| INF-09 | P1 release ownership gate | `domains.json`; public GitHub metadata | Root `atlasiqco.com` had an A answer but the HTTPS probe failed TLS from this environment. Proposed app/api/demo/docs/status subdomains and old `atlasiqai.com` did not resolve in this check. DNS/HTTP cannot establish account ownership. | Verify intended exact hostname and authenticated registrar/DNS/hosting control before any change. Do not conclude global outage solely from this probe or invent a deployed application from a corporate hostname. |
| INF-10 | P2 recovery/documentation | deployment README; CI; worker architecture | Local restore mechanisms are documented, but encrypted off-host automatic backup, retention, recovery objectives and deployment rollback were not operationally established. Several deployment README statements describe the earlier initial build rather than the newer monitor/live-agent implementation. | Reconcile docs after preserving this audit, then test an isolated restore and actual image compatibility. Keep production recovery distinct from local SQLite backup capability. |

## Bounded measurements actually executed

`runtime-probe.py` instantiated `MiningService` directly against a new fixture ledger, never called the CLI credential loader and never loaded the user's credential file. Environment model variables were removed; non-loopback socket connections were blocked. The HTTP service used an ephemeral loopback port and was shut down at the end. No main-service mutation occurred.

- Cold construction/start through the first actual typed readiness request: **193.319 ms**.
- **70 serial HTTP requests** across seven paths (10 each), all 200. Per-path medians: **0.296–1.514 ms**. A 1.12 MB MapLibre asset was included; byte counts/times are in the raw evidence.
- **144 concurrent HTTP requests**: 48 at each concurrency 1, 4 and 8; **zero errors**. At concurrency 8, median **6.446 ms**, maximum **33.001 ms**. These are short warm loopback fixture reads, not an enterprise load test, cloud sizing or provider latency.
- SQLite `integrity_check=ok`; actual fixture table counts and 100 primary-key lookup timings are recorded in `runtime-performance.json`. The probe seeded only its own synthetic assessment.
- Probe-process high-water RSS: **67,354,624 bytes**. It includes server, HTTP clients and harness in one process and is not isolated server heap or steady-state production memory. User/system CPU seconds are also recorded.
- Shutdown: **497.172 ms**; server thread stopped. Outbound blocked-attempt list was empty; provider/model request count was zero.

Main-process inspection was limited to PID/parent/RSS/CPU/elapsed/executable metadata, with no argument or environment dump. Fresh listeners showed only the main Python service on loopback 8780 among the relevant Python/database/container filters. No PostgreSQL/Redis/container listener was observed; remote services are not inferred absent merely from local PATH/listeners.

## Deviation assessment

ADRs document retained P0 choices. They do not prove that the founder individually approved every substitute or that partial equivalents satisfy all required responsibilities. `inventory.json` therefore awards no APPROVED ALTERNATIVE label. SQLite/raw SQL, in-process threads/executor, direct Responses HTTP, static JS and custom graph/chart primitives are recorded as **temporary implementations / technical debt**, with narrowly stated functional equivalence and risks. Native CSS transitions are a compatible conditional alternative; Cesium/Tauri/Rust/Terraform are conditional/optional, not mandatory missing infrastructure.

No core startup/import cycle was found. Hardcoded endpoint URLs, four illustrative weather coordinates and cadence defaults remain in adapters/configuration; fixed public destinations reduce arbitrary URL risk but limit provider/region configurability. Production data-provider selection, license rights, typed contracts, secret injection, authoritative spatial matching and multi-tenant access remain unresolved.

## Actual CI/deployment readiness

| Gate | Initial result |
|---|---|
| Local fixture service construction, typed reads and short concurrency | Narrow behavior VERIFIED by this audit |
| Operational local SQLite | Fixture integrity/read queries VERIFIED; full recovery/tenant semantics belong to separate tests |
| Required module present in container context | FAIL — actual filtered-source startup import failure |
| Docker build / Compose runtime / volume survival | BLOCKED — Docker unavailable |
| Remote CI execution | No runs found; prepared YAML is not operational CI evidence |
| Staging / demonstration / production hosted | UNVERIFIED / not established; no cloud account/control access |
| TLS reverse proxy / encrypted off-host recovery | UNVERIFIED |
| Domain ownership | UNVERIFIED; public DNS/HEAD is not proof |
| Licensed commercial provider access | Not established |
| Security/vulnerability clearance | Not established; no Trivy/image scan or built container available; see the separate installed-package OSV evidence |

The lead owns overall scores and readiness after joining API/database/security/AI audits. This release audit does not grant a full backend, demonstration, pilot or production PASS.
