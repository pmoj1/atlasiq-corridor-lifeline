# AtlasIQ API verification

Verified 10 December 2026. Initial product baseline: `f77946e`. Initial audit preserved at `fd20f59`; remediation branch: `codex/backend-remediation-20261210`. This is a local demo API with a shared-token gateway, not a verified enterprise tenant service.

## Evidence and boundaries

The initial audit made 125 actual HTTP requests to an isolated service with real SQLite, plus 25 legacy HTTP requests. Provider boundaries were explicitly injected; neither paid models nor live feeds were called. See [HTTP results](artifacts/backend-audit/api-db/http-verification.json), [legacy results](artifacts/backend-audit/api-db/legacy-endpoint-verification.json), [endpoint inventory](artifacts/backend-audit/api-db/endpoint-inventory.json) and the immutable [count correction](artifacts/backend-audit/api-db/INITIAL-CORRECTIONS.md). Request counts are coverage evidence, not counts of passing tests.

The gateway is ThreadingHTTPServer dispatching typed requests into FastAPI in process. Direct ASGI access fails closed. Every one of the 35 protected typed/compatibility route registrations rejected unauthenticated requests (401); protected POST routes rejected invalid CSRF (403). Host and Origin rejection were exercised. Public health, login and fixed frontend assets have separate behavior. Login uses the configured shared demo token and ephemeral sessions; no organisation membership or role-based authorization was demonstrated.

## Typed routes

Paths below have prefix `/api/v1`. Exact method, validation, response, persistence and probe references are retained in the machine-readable inventory.

| Method | Path | Purpose |
|---|---|---|
| GET | /openapi.json | Contract |
| GET | /health/ready | Local ledger compatibility |
| GET | /sources/health | Cached source state |
| GET | /sites | Site records |
| GET | /legacy/status | Legacy availability |
| GET | /operations/network | Domain graph |
| POST | /continuity/scenarios | Validate, calculate, persist assessment |
| POST | /continuity/sensitivity | Bounded deterministic matrix; no persistence |
| POST | /investigations | Submit bounded investigation job |
| GET | /jobs/{job_id} | Persisted job/result |
| GET | /live-agents | Agent state/history |
| GET | /ai/connection | Configuration/current-process verification |
| GET | /intelligence/briefing | Persisted latest-success briefing/current freshness |
| GET | /live-agents/runs/{run_id}/provenance | Immutable run snapshot |
| GET | /incidents/{incident_id} | Incident record |
| GET | /incidents/{incident_id}/audit | Incident audit |
| POST | /incidents/{incident_id}/transitions | Versioned local transition |

Only four initial typed registrations declared explicit response models; runtime payload probes cover the listed examples, not every possible output. POST validation includes bounds and unknown fields; GET routes do not initiate provider collection. Incident version conflict was verified; a forced audit-insert failure rolled back the incident update and returned 503. Assessment/job/approval identifiers have application-level checks; database foreign-key enforcement remains absent.

## Compatibility and legacy surface

The 18 `/api/mining` registrations comprise GET `/demo`, `/jobs`, `/jobs/{id}`, `/monitor`, `/history`, `/ai/connection`, `/live-agents`, `/network`, `/assessments/{id}` and POST `/ai/connection`, `/live-agents`, `/jobs`, `/monitor`, `/calculate`, `/incidents/{id}/transition`, `/approval`, `/sources`, `/investigate`. Some POST paths intentionally perform source refresh or model work when explicitly configured; the audit replaced those boundaries with fixtures. It does not establish provider behavior. Public `/api/health` is liveness; readiness is the typed route above. Login is a separate gateway endpoint.

The legacy audit used an actual Workspace, local fixture files, geometry operations and SQLite. Weather, satellite and context acquisition were mocked. Its 25 requests are individually recorded; `/road-simulation` returned 400 because generated simulation HTML was absent. Successful local rail replay/CSV/geometry responses are not verified live services.

Static frontend inspection matched 35 literal/template calls to known routes. This is static coverage, not a claim that every browser flow executed; generic/computed wrappers remain a limitation. See [frontend map](artifacts/backend-audit/api-db/frontend-route-map.json). The [29-domain matrix](artifacts/backend-audit/api-db/domain-availability.json) separates partial local features from missing domains. Organisation/user/workspace creation APIs are absent, so an actual two-organisation isolation test cannot pass and was not simulated.

## Remediation verification

Readiness now inspects the seven mandatory eager SQLite table layouts using a read-only connection. The exact previously accepted incompatible assessments table now returns 503/non-ready instead of a false 200. Healthy fresh/restarted stores remain ready without optional AI/provider tables. The check neither creates a missing database nor migrates schemas; it does not prove data integrity, successful writes or full cloud readiness.

Canonical numerical field names specify litres, litres/hour, elapsed hours and AUD. Unsupported explicit unit/currency metadata is rejected consistently by direct calculations and compatibility routes, matching typed extra-field rejection. No conversion is invented. Canonical and scheduled calculations remain unchanged, including AUD 240,000 baseline exposure; formula version remains 1.3.

Five readiness and four validation-parity tests passed; logs and exact scope are recorded in [remediation results](artifacts/backend-audit/remediation/api-db/results.json). OpenAPI export and consistency check passed. The integrated lead verification subsequently passed 215 backend tests; the exact result and tested source hashes are in [the final ledger](artifacts/backend-audit/remediation/tests/test-results.json).

Remaining gaps include shared-token single-workspace authorization, missing tenant APIs, limited response typing/pagination, duplicate approval creation on retry, and GET demo assessment writes. Local approval records do not execute external purchases, messages or operational actions. Secure cloud deployment and domain ownership/DNS remain separate release gates.

## Integrated lead verification and runtime handover

The final integrated backend suite passed **215/215**, with zero failures/errors/skips; all **11 Node behavior checks** also passed. Syntax, actual generated OpenAPI drift and offline corridor examples passed. These counts are separate from specialist focused probes. [Exact final results/source hashes](artifacts/backend-audit/remediation/tests/test-results.json).

The lead replayed an actual isolated API/job/incident/planning-decision/export subset and checked all eight current views at 1440×900, including reload and downloaded briefing. This does not complete the missing source-event/spatial chain. After a private local backup, main port 8780 was restarted with the existing data and explicit weather monitoring; readiness/core compatibility and database integrity are OK. Automatic AI remains disabled with cap 1 / used 1 and the historical run preserved. The app normally loads its configured key; auditors did not read or display secret values. QA services were stopped. [Runtime evidence](artifacts/backend-audit/remediation/main-runtime-final.json). Full classification remains **LEVEL 1 — BASIC PROTOTYPE**, as defined in [the compliance report](ATLASIQ_BACKEND_COMPLIANCE_REPORT.md). No paid call, remote push or cloud deployment occurred.
