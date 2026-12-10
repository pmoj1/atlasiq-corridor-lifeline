# AtlasIQ backend compliance report

10 December 2026. Product baseline `f77946e`; independent initial audit preserved at `fd20f59`. Repairs are on `codex/backend-remediation-20261210`. No push, deployment, purchase or DNS change occurred.

**Final classification: LEVEL 1 — BASIC PROTOTYPE.** There is a genuine working local backend: typed APIs, SQLite persistence, deterministic continuity/finance, scheduled weather collection and bounded model tooling. Significant requirements remain missing. The complete 24-step backend scenario first fails at **step 3: unified intelligence-event normalization**, then PostgreSQL persistence and PostGIS exposure at steps 4 and 5. The platform is not demonstration, pilot or production ready under this directive.

## Scores and method

These are composite engineering judgments with explicit scope, not a percentage of all specification sentences passed. The required 12 category weights total 100%. Ratings follow the directive’s 0/25/50/75/100 scale. The technology category averages 82 Core/Pilot/credential-available responsibilities from all 88 preferred inventory rows; six Later/Conditional choices without a demonstrated present need are listed separately. Compatible functionality gets credit even where the preferred package differs. Missing/deferred Core/Pilot scope remains in the denominator. The backend functionality score normalizes the seven API/data/ingestion/worker/AI/engine/transport category weights (65 total); infrastructure and security use their corresponding categories. The separate demonstration card averages 24 fixed step ratings; later standalone subset checks do not repair an earlier chain failure.

| Scorecard | Initial | Final | Interpretation |
|---|---:|---:|---|
| Preferred technology responsibilities | 21.65% | 21.65% | See category scope and supporting evidence below. |
| Backend functionality | 40.38% | 44.23% | See category scope and supporting evidence below. |
| Infrastructure readiness | 0.00% | 0.00% | See category scope and supporting evidence below. |
| Security readiness | 25.00% | 25.00% | See category scope and supporting evidence below. |
| Demonstration step coverage | 56.25% | 56.25% | Critical chain remains broken; this is not a demonstration pass. |
| **Required weighted overall** | **35.91%** | **38.41%** | Release gates override the aggregate. |

| Category | Weight | Initial | Final | Evidence and remaining scope |
|---|---:|---:|---:|---|
| Technology stack compliance | 10% | 21.65% | 21.65% | All 82 Core/Pilot/credential-available responsibilities; six optional/conditional items listed separately. Compatible implemented responsibilities get partial credit even without preferred package. [Evidence](artifacts/backend-audit/stack-infra/inventory.json) |
| Backend API | 10% | 50.00% | 50.00% | Genuine gateway/typed routes and persistent calculations work; complete auth/users/organisations/workflows and validation/parity/readiness gaps remain. [Evidence](artifacts/backend-audit/api-db/endpoint-inventory.json) |
| Database infrastructure | 10% | 25.00% | 25.00% | SQLite persists local records and rollback/restore work. PostgreSQL/PostGIS/vector, FKs, versioned migrations, tenant isolation and container lifecycle absent. [Evidence](artifacts/backend-audit/api-db/main-schema.json) |
| Intelligence ingestion | 10% | 50.00% | 50.00% | Real validated point forecasts and USGS collection; source-specific caches/snapshots rather than unified durable geographic event ingestion. Broad providers absent. [Evidence](artifacts/backend-audit/lead/live-source-check.json) |
| Background processing | 8% | 50.00% | 50.00% | Actual headless scheduled thread and persisted jobs; in-process lifecycle, failed live-thread recovery, independent durable broker/worker/retry gaps. [Evidence](artifacts/backend-audit/security-ai/failure-probes.json) |
| AI orchestration | 10% | 25.00% | 50.00% | Bounded core now independently retains manual receipts and recovers storage failures without replaying indeterminate provider work. Full nine-role graph, semantic retrieval, fresh integrated provider proof and enterprise permissions remain incomplete. [Evidence](artifacts/backend-audit/remediation/review/worker-independent.json) |
| Operational intelligence engines | 12% | 50.00% | 50.00% | Mandatory continuity/finance and persisted fictional dependencies verified. Geographic causal exposure, measured observations, unit/uncertainty/full financial categories incomplete. [Evidence](artifacts/backend-audit/lead/mandatory-domain-checks.json) |
| Real-time communication | 5% | 25.00% | 25.00% | Actual records polled with retained-state recovery. No authenticated SSE/WebSocket event stream, replay/outbox or exposure propagation. [Evidence](artifacts/backend-audit/security-ai/failure-matrix.md) |
| Security and organisation isolation | 10% | 25.00% | 25.00% | Shared demo gate/CSRF/Host/input checks tested. OIDC/RBAC/tenancy, cloud TLS/secret governance and comprehensive security assurance absent. [Evidence](artifacts/backend-audit/security-ai/api-probes.json) |
| Cloud and container infrastructure | 5% | 0.00% | 0.00% | No running container/cloud acceptance. The required source omission is repaired in filtered-context tests; actual Docker and approved release-environment checks remain blocked. [Initial proof](artifacts/backend-audit/stack-infra/docker-context-proof.json); [repair proof](artifacts/backend-audit/remediation/stack-infra/context-remediation-proof.json) |
| Automated testing | 5% | 50.00% | 50.00% | The final 215 backend tests, 11 Node checks and independent API/provider/failure probes ran; missing true PostGIS/Redis/tenant/container/CI/frontend end-to-end coverage. [Final evidence](artifacts/backend-audit/remediation/tests/test-results.json) |
| Monitoring and recovery | 5% | 50.00% | 50.00% | Real weather history, readiness, job/incident records and isolated actual restore; no central logs/metrics or off-host encrypted recovery. Reproduced worker, readiness and freshness defects were repaired locally. [Evidence](artifacts/backend-audit/api-db/main-backup-restore.json) |

The AI category moves from 25% to 50% because bounded execution now retains manual receipts and independently recovers storage failures without repeating indeterminate provider work. It remains partial. Other broad ratings are unchanged: fixing a container source omission does not prove an image builds or runs. This backend rubric differs from the earlier UI rubric; the percentages are not directly comparable. [Initial/final calculation](artifacts/backend-audit/final-score.json).

## Scope, independence and actual architecture

All three master files were read from the GitHub-based checkout and their hashes rechecked. The Build file’s exact repeated lines were read with occurrence counts and retained in all original capability scopes; no repetition was silently discarded. Technology is the primary technical reference. The supplied backend directive is preserved verbatim. The full Git tree has 1,227 tracked paths; 90 Python sources were inspected, including files omitted by sparse checkout. Specialists reviewed API/database, release/stack and security/AI/workers; the lead performed independent domain, live-source, background and browser checks. Known defects were reproduced before repairs, then reviewed by a different specialist.

The actual host is Python’s ThreadingHTTPServer. It serves static HTML/CSS/JS and dispatches `/api/v1` through an in-process FastAPI/Pydantic bridge; Uvicorn is installed but not hosting the app. SQLite JSON-payload tables are the ledger. A single local executor runs investigations; weather and live analysis use process-local threads. Forecast/history is also stored in an atomic local JSON file. The browser polls actual jobs/status; SSE/WebSockets and a durable event outbox are absent. Model requests use a fixed bounded urllib Responses client. PostgreSQL/PostGIS/Redis/LangGraph/object storage are not operational responsibilities in the inspected app.

The original Australian weather, road, satellite, corridor, signals and rail tools remain in source and a separate interface. Twenty-five isolated legacy HTTP requests were made with actual Workspace/history/geometry and explicitly injected provider responses. The initial specialist prose mistakenly said 27; the preserved correction establishes 25. `/road-simulation` returned 400 because its generated HTML is absent. Main port 8770 was not running; no working legacy destination is implied. Mining remains a vertical in the shared global shell, but full global news/geopolitics/tracking/customer ingestion and original-shell migration are incomplete.

## Verified execution

- **215 backend tests passed**, zero failures/errors/skips, in 6.674 seconds wall time. The fresh initial suite was 182. The final runner records tested source hashes and the dirty checkout, so the baseline commit is not misrepresented as the clean repaired product. Parent test sockets were restricted to loopback; the filtered-context child separately blocked outbound traffic and used offline dummy configuration.
- **11 Node behavior tests passed**: currency precision, actual monitor-controller functions and unknown attempt-count presentation. Six script syntax checks, Python compilation, actual OpenAPI drift and offline LOW0/CRITICAL100 examples passed. These are not Pytest/Vitest/TypeScript/Ruff/ESLint or a runnable full CI Playwright suite.
- Initial independent API evidence contains 125 mining HTTP requests across 17 typed and 18 compatibility routes plus login/negative cases. Protected auth 401, CSRF 403 and direct-ASGI 403 denials were exercised. The 29-domain matrix retains missing APIs. Thirty-five literal/template frontend calls matched existing contracts; this static mapping is not full browser coverage.
- New independent reviews passed eight additional API/schema probes and four real-SQLite worker probes, alongside focused authored regressions. Counts are separate and must not be added to the full 215 as a single suite.
- Main weather monitoring completed a real 07:14 AWST retrieval and saved four × 48 forecast frames while the frontend was closed. A new explicit USGS call validated 524 global reports with original generation/retrieval times. These are source context, not weather disruption, road closure or mine-impact verification.
- Mandatory synthetic results were 34.4 h to 10,000 L reserve, 38.4 h physical depletion, 9.6 h interruption, AUD 240,000.00 exposure and AUD 205,000.00 potential net avoidance. Existing spherical point/corridor-distance helpers were also executed. No PostGIS polygon/time exposure or customer measurement is inferred.
- Actual main-ledger backup and isolated restore returned integrity OK and matching per-table content hashes. The final restore also passed the new seven-table compatibility check. Copies remain unencrypted/local; off-host disaster recovery is not verified.

[Final automated results](artifacts/backend-audit/remediation/tests/test-results.json), [initial API captures](artifacts/backend-audit/api-db/http-verification.json), [independent worker review](artifacts/backend-audit/remediation/review/worker-independent.json), [headless live monitoring](artifacts/backend-audit/lead/background-with-frontend-closed.json), [new public-source collection](artifacts/backend-audit/lead/live-source-check.json), [mandatory calculations](artifacts/backend-audit/lead/mandatory-domain-checks.json), [restoration](artifacts/backend-audit/remediation/tests/restore-final.json).

## Actual API-to-browser subset

The final isolated copied ledger produced job `73b9a58b8387aeb9a06d3224bc3c3fdb` for assessment `9be482fc529c66b1762442b48f738279cc304ca1533bb692c0bcbdfcca7d5da3`, with 19 real recorded events. AI and source refresh were explicitly not requested. The job read copied real forecasts and an explicitly captured earlier USGS snapshot, then ran deterministic calculations and saved a brief. A QA incident was acknowledged and advanced to investigating; an exact-assessment planning decision was stored with execution_status=not_executed.

The browser loaded that assessment and matching decision after reload, showed 34.4 h reserve versus 38.4 h depletion, retained 20 captured external-event records and four cached forecast points, and downloaded the actual executive text. All eight current navigation views were checked at 1440×900 with no page-level overflow. This is eight smoke checks, not the prior 56-size matrix or complete control/WCAG coverage. The audit correlation ID is recorded in QA reasons/evidence; the product lacks full event correlation/outbox propagation.

[Final API replay](artifacts/backend-audit/remediation/browser/final-api-replay.json), [read-back JSON](artifacts/backend-audit/remediation/browser/final-assessment.json), [downloaded briefing](artifacts/backend-audit/remediation/browser/downloaded-executive-brief.txt), [eight-view browser check](artifacts/backend-audit/remediation/browser/browser-smoke-final.json), [executive screenshot](artifacts/backend-audit/remediation/browser/executive-1440x900.jpg).

## Complete 24-step backend chain

| Step | Result | Actual scope / break |
|---|---|---|
| 1. A configured source retrieves a weather record. | PASS | Real scheduled Open-Meteo point retrieval at 07:14 AWST with frontend closed; four illustrative sites × 48 frames. [Evidence](artifacts/backend-audit/lead/background-with-frontend-closed.json) |
| 2. Ingestion validates the record. | PASS | Actual fetch/series validation produced a usable recorded forecast; malformed units/fields/failures separately exercised with injected providers. [Evidence](artifacts/backend-audit/lead/background-with-frontend-closed.json) |
| 3. Normalization converts it to a unified AtlasIQ event. | FAIL | Source-specific forecast JSON exists; no unified versioned durable intelligence-event pipeline. First failed full-chain stage. [Evidence](artifacts/backend-audit/security-ai/findings.md) |
| 4. The event is persisted in PostgreSQL. | FAIL | Application writes SQLite/JSON, not PostgreSQL. Installing a driver would not satisfy this. [Evidence](artifacts/backend-audit/api-db/main-schema.json) |
| 5. PostGIS evaluates hazard/corridor geography. | FAIL | No PostGIS geometry/index/query or hazard-time intersection service. Map overlap and legacy point distance are different capabilities. [Evidence](artifacts/backend-audit/api-db/infrastructure-integration.json) |
| 6. Operational context identifies the affected shipment. | PARTIAL | Persisted fictional shipment/route relation is available, but no external hazard selects it. [Evidence](artifacts/backend-audit/api-db/domain-availability.json) |
| 7. Dependencies identify its supplier. | PARTIAL | Stored supplier_id is traversable; not a verified weather-triggered consequence. [Evidence](artifacts/backend-audit/api-db/domain-availability.json) |
| 8. Dependencies identify the mining operation. | PARTIAL | Stored site/resource relationships exist; external-event causality is absent. [Evidence](artifacts/backend-audit/api-db/domain-availability.json) |
| 9. Resources retrieve inventory and consumption. | PARTIAL | Scenario inputs are saved assumptions, not measured inventory/consumption observations. [Evidence](artifacts/backend-audit/remediation/browser/final-assessment.json) |
| 10. Continuity calculates reserve/depletion. | PASS | Separate synthetic subset: 34.4 h reserve, 38.4 h physical depletion, 9.6 h interruption. [Evidence](artifacts/backend-audit/lead/mandatory-domain-checks.json) |
| 11. Finance calculates exposure. | PASS | Separate synthetic subset: AUD 240,000 exposure; hypothetical alternative net avoidance of AUD 205,000. [Evidence](artifacts/backend-audit/lead/mandatory-domain-checks.json) |
| 12. Background worker initiates an investigation. | PASS | Actual isolated queued job completed 19 persisted events; no AI requested or new source collection. [Evidence](artifacts/backend-audit/remediation/browser/final-api-replay.json) |
| 13. Atlas Prime orchestrates relevant AI tasks. | PARTIAL | Generic bounded coordinator/two live roles exist, not full specialist graph or fresh integrated run. [Evidence](artifacts/backend-audit/remediation/review/worker-independent.json) |
| 14. Agents retrieve authorized operational data. | PARTIAL | Fixed read-only snapshots; no customer identity/tenant authorization, PostgreSQL or document retrieval. [Evidence](artifacts/backend-audit/security-ai/ai-worker-inventory.json) |
| 15. Agents execute appropriate tools. | PARTIAL | Current job has real deterministic tools. Provider-tool requests were injected in tests; historical real receipts are separate. [Evidence](artifacts/backend-audit/remediation/browser/final-job.json) |
| 16. Resolve evaluates contingencies. | PARTIAL | Deterministic option comparison works; no complete Resolve AI role or confirmed supplier/rerouting feasibility. [Evidence](artifacts/backend-audit/remediation/browser/final-assessment.json) |
| 17. Auditor verifies evidence/assumptions. | PARTIAL | Bounded evidence-ID/schema/known-claim checks and historical role; not semantic factual proof or fresh integrated review. [Evidence](ATLASIQ_AI_VERIFICATION.md) |
| 18. Incident engine creates/updates persistent incident. | PARTIAL | Actual QA lifecycle updates persisted. Seeded incident is manually advanced, not created by hazard exposure. [Evidence](artifacts/backend-audit/remediation/browser/final-incident-audit.json) |
| 19. Real-time layer delivers the update. | PARTIAL | Polling/refetch reads real records; no SSE/WebSocket/outbox replay. [Evidence](artifacts/backend-audit/security-ai/failure-matrix.md) |
| 20. Frontend displays incident and analysis. | PARTIAL | Eight views and exact saved assessment/decision/brief were observed; not the missing source-triggered chain. [Evidence](artifacts/backend-audit/remediation/browser/browser-smoke-final.json) |
| 21. An authorized user reviews options. | PARTIAL | Shared demo gate/self-reported reviewer supports QA planning only; identity-backed approver roles absent. [Evidence](artifacts/backend-audit/remediation/browser/final-api-replay.json) |
| 22. A decision is recorded. | PASS | Actual exact-assessment planning record; execution_status=not_executed. [Evidence](artifacts/backend-audit/remediation/browser/final-assessment.json) |
| 23. An executive briefing is generated. | PASS | Browser briefing and actual downloaded text retain job, original source times, assumptions and decision. [Evidence](artifacts/backend-audit/remediation/browser/downloaded-executive-brief.txt) |
| 24. Investigation survives application restart. | PASS | Actual isolated server restart/restore and final browser reload recovered saved records; container/redeploy recovery not verified. [Evidence](artifacts/backend-audit/api-db/isolated-backup-restore.json) |

**First full-chain failure: step 3.** Source-specific normalized forecasts are not a unified event-ingestion ledger. Steps 4 and 5 fail explicitly. Later PASS entries prove separately exercised synthetic functions only. Fresh integrated AI is not verified: the current automatic budget remains one of one UTC-day attempts used, and no cap was raised or bypassed. Historical provider records were inspected, not reauthenticated with OpenAI. No new paid call occurred. [Structured replay](artifacts/backend-audit/remediation/e2e-final.json).

## Repairs and remaining defects

Repaired: required container source inclusion; live-thread storage-failure containment/liveness; durable provider-attempt markers and conservative indeterminate/no-replay recovery; manual provider IDs/model/token receipts on success and partial failure; read-only readiness compatibility 503; consistent rejection of unsupported unit/currency metadata; forecast retrieval/valid-hour separation; Command Centre monitor copy; Unknown attempt counts during storage failure. Existing tests were retained; one restart assertion was made stricter for indeterminate no-replay, with legacy unmarked interruption coverage retained separately. No formula-version change was needed.

The full causal backend remains a **critical demonstration release gate**. Missing identity/tenant isolation blocks customer use. PostgreSQL/PostGIS, versioned migrations/FKs, independent durable workers, complete roles/RAG/workflows, source entitlements, SSE/replay, idempotent writes, fuller response schemas and observability remain open. Authenticated GET/demo still appends assessments, and identical approval retries still create distinct rows; both P2 defects are documented. A package install or cosmetic activity indicator would not resolve these.

## Security, infrastructure, performance and blockers

The synthetic workspace has a tested shared gate, Host/Origin/CSRF checks, bounded input and read-only tools; it is not OIDC/RBAC or organisation isolation. No two real organisations can be provisioned through current APIs, so cross-tenant tests are MISSING, not simulated passes. A bounded scan covered 465 tracked files and 1,123 history blobs; 84 blobs were excluded by documented limits. Only intentional credential-format fixtures matched; no actual exposed key was established. This is not proof that every secret/history/image/log is clean. Current OSV queries returned zero entries for 20 exact installed Python distributions, excluding vendor JS, OS and images. Dedicated Gitleaks/Trivy and full scans were unavailable. See the security report for limits.

The fixture benchmark made 214 loopback requests, including 48 requests each at concurrency 1/4/8, with zero recorded HTTP errors. Cold readiness was 193.3 ms. Serial path medians were 0.296–1.514 ms; the probe process peaked near 67.35 MB RSS including client/server/harness. This small local dataset and subsecond batches are not an enterprise load, browser-frame or cloud sizing result. Spatial/queue/production throughput remains unverified. [Raw method/data](artifacts/backend-audit/stack-infra/runtime-performance.json).

Docker is unavailable. The repaired filtered source starts and serves health, but a true image/Compose/volume/TLS/recreation test is BLOCKED. CI has prepared local checks; the public GitHub API returned zero runs, and remote main remains older than the local implementation. No CI execution or deployment is claimed. Proposed subdomains were not resolved in the read-only check; corporate HTTPS probing encountered a TLS error and was not bypassed. Ownership, exact hostname, hosting account/budget and provider rights remain unverified. No DNS or repository visibility changes were made. Optional heavyweight monitoring/desktop/3D software was not installed merely for compliance.

The updated main service is running on loopback port 8780, with readiness and core-schema compatibility checks passing. Weather monitoring is enabled, and the browser footer reports the 15-minute schedule. Model configuration is present, but fresh provider access in this process remains unverified. Automatic model analysis is disabled; the daily cap remains 1, with 1 attempt already used. The isolated QA helper has stopped. No fresh paid call was made. [Final runtime evidence](artifacts/backend-audit/remediation/main-runtime-final.json).

A post-repair check against the actual local main service made 30 serial read-only GETs with no failures: median readiness 1.019 ms and network read 1.622 ms. The complete-response method, payload sizes and maxima are in [final local latency evidence](artifacts/backend-audit/remediation/tests/http-latency-final.json). These small-data loopback measurements are separate from the initial fixture benchmark and do not establish enterprise capacity.

The narrow acceptance crosswalk contains 63 checks: 33 VERIFIED, 11 PARTIAL, six MISSING, five FAIL, five BLOCKED, two UNVERIFIED and one justified DEFERRED item. These are acceptance obligations, not 63 additional unit tests. The full source register retains all 88 preferred components, 1,417 non-empty backend-directive/context lines and 2,755 three-master source clauses; whole composite clauses remain unverified until fully demonstrated. Unavailable PostGIS/Redis/tenant/container/cloud/provider-budget acceptance families are not falsely recorded as skipped passing tests.

## Reports and next acceptance gates

- [Software inventory and deviations](ATLASIQ_SOFTWARE_INVENTORY.md)
- [Actual backend architecture](ATLASIQ_BACKEND_ARCHITECTURE.md)
- [API verification](ATLASIQ_API_VERIFICATION.md)
- [Database verification](ATLASIQ_DATABASE_VERIFICATION.md)
- [AI verification](ATLASIQ_AI_VERIFICATION.md)
- [Security audit](ATLASIQ_SECURITY_AUDIT.md)
- [Prioritised remediation](ATLASIQ_BACKEND_REMEDIATION_PLAN.md)
- [Complete requirements/source traceability](ATLASIQ_BACKEND_REQUIREMENTS_TRACEABILITY.md)

The next acceptance gate is a genuinely normalized event, persistent source identity and validated geometry/time exposure linked to the stored route, shipment, resource and incident, followed by a budgeted actual AI run when permitted. Pilot identity, tenant security, recovery and cloud/container acceptance remain separate gates. The December 15 demonstration is a priority, not a verified delivery promise. **Final readiness remains LEVEL 1 — BASIC PROTOTYPE.**
