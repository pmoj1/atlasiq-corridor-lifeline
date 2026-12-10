"""Assemble evidence-linked backend reports without changing sealed initial data."""
from pathlib import Path
import copy,json,re
R=Path.cwd();B=Path('artifacts/backend-audit');F=B/'remediation'
initial=json.loads((B/'initial-score.json').read_text());final=copy.deepcopy(initial)
for c in final['categories']:
 if c['category']=='AI orchestration':
  c['score_percent']=50;c['reason']='Bounded core now independently retains manual receipts and recovers storage failures without replaying indeterminate provider work. Full nine-role graph, semantic retrieval, fresh integrated provider proof and enterprise permissions remain incomplete.';c['evidence']='remediation/review/worker-independent.json'
final['method']='Evidence-based composite rubric judgments. Each category uses 0/25/50/75/100; technology is the mean of 82 fixed target responsibility rows. Weighted sum(weight × rating / 100). Missing Core/Pilot scope remains included; six optional Later/Conditional choices are listed separately. These are not percentages of source sentences passed. Release gates override scores.'
final['initial_audit_checkpoint']='fd20f59';final['remediation_branch']='codex/backend-remediation-20261210'
final['overall_weighted_percent']=sum(c['weight_percent']*c['score_percent']/100 for c in final['categories'])
backend_names={'Backend API','Database infrastructure','Intelligence ingestion','Background processing','AI orchestration','Operational intelligence engines','Real-time communication'}
parts=[c for c in final['categories'] if c['category'] in backend_names]
final['separate_scores']['backend_functionality_percent']=sum(c['weight_percent']*c['score_percent'] for c in parts)/sum(c['weight_percent'] for c in parts)
final['comparison_note']='AI category moves25→50 after known evidence/recovery defects are independently repaired. Other broad categories retain partial thresholds; container-context repair is not a container execution pass.'
(B/'final-score.json').write_text(json.dumps(final,indent=2)+'\n')
steps=[
 ('A configured source retrieves a weather record.','PASS','Real scheduled Open-Meteo point retrieval at07:14AWST with frontend closed; four illustrative sites ×48frames.','lead/background-with-frontend-closed.json'),
 ('Ingestion validates the record.','PASS','Actual fetch/series validation produced a usable recorded forecast; malformed units/fields/failures separately exercised with injected providers.','lead/background-with-frontend-closed.json'),
 ('Normalization converts it to a unified AtlasIQ event.','FAIL','Source-specific forecast JSON exists; no unified versioned durable intelligence-event pipeline. First failed full-chain stage.','security-ai/findings.md'),
 ('The event is persisted in PostgreSQL.','FAIL','Application writes SQLite/JSON, not PostgreSQL. Installing a driver would not satisfy this.','api-db/main-schema.json'),
 ('PostGIS evaluates hazard/corridor geography.','FAIL','No PostGIS geometry/index/query or hazard-time intersection service. Map overlap and legacy point distance are different capabilities.','api-db/infrastructure-integration.json'),
 ('Operational context identifies the affected shipment.','PARTIAL','Persisted fictional shipment/route relation is available, but no external hazard selects it.','api-db/domain-availability.json'),
 ('Dependencies identify its supplier.','PARTIAL','Stored supplier_id is traversable; not a verified weather-triggered consequence.','api-db/domain-availability.json'),
 ('Dependencies identify the mining operation.','PARTIAL','Stored site/resource relationships exist; external-event causality is absent.','api-db/domain-availability.json'),
 ('Resources retrieve inventory and consumption.','PARTIAL','Scenario inputs are saved assumptions, not measured inventory/consumption observations.','remediation/browser/final-assessment.json'),
 ('Continuity calculates reserve/depletion.','PASS','Separate synthetic subset:34.4h reserve,38.4h physical depletion,9.6h interruption.','lead/mandatory-domain-checks.json'),
 ('Finance calculates exposure.','PASS','Separate synthetic subset:AUD240000 exposure; hypothetical alternative net avoidance205000.','lead/mandatory-domain-checks.json'),
 ('Background worker initiates an investigation.','PASS','Actual isolated queued job completed19 persisted events; no AI requested or new source collection.','remediation/browser/final-api-replay.json'),
 ('Atlas Prime orchestrates relevant AI tasks.','PARTIAL','Generic bounded coordinator/two live roles exist, not full specialist graph or fresh integrated run.','remediation/review/worker-independent.json'),
 ('Agents retrieve authorized operational data.','PARTIAL','Fixed read-only snapshots; no customer identity/tenant authorization, PostgreSQL or document retrieval.','security-ai/ai-worker-inventory.json'),
 ('Agents execute appropriate tools.','PARTIAL','Current job has real deterministic tools. Provider-tool requests were injected in tests; historical real receipts are separate.','remediation/browser/final-job.json'),
 ('Resolve evaluates contingencies.','PARTIAL','Deterministic option comparison works; no complete Resolve AI role or confirmed supplier/rerouting feasibility.','remediation/browser/final-assessment.json'),
 ('Auditor verifies evidence/assumptions.','PARTIAL','Bounded evidence-ID/schema/known-claim checks and historical role; not semantic factual proof or fresh integrated review.','ATLASIQ_AI_VERIFICATION.md'),
 ('Incident engine creates/updates persistent incident.','PARTIAL','Actual QA lifecycle updates persisted. Seeded incident is manually advanced, not created by hazard exposure.','remediation/browser/final-incident-audit.json'),
 ('Real-time layer delivers the update.','PARTIAL','Polling/refetch reads real records; no SSE/WebSocket/outbox replay.','security-ai/failure-matrix.md'),
 ('Frontend displays incident and analysis.','PARTIAL','Eight views and exact saved assessment/decision/brief were observed; not the missing source-triggered chain.','remediation/browser/browser-smoke-final.json'),
 ('An authorized user reviews options.','PARTIAL','Shared demo gate/self-reported reviewer supports QA planning only; identity-backed approver roles absent.','remediation/browser/final-api-replay.json'),
 ('A decision is recorded.','PASS','Actual exact-assessment planning record; execution_status=not_executed.','remediation/browser/final-assessment.json'),
 ('An executive briefing is generated.','PASS','Browser briefing and actual downloaded text retain job, original source times, assumptions and decision.','remediation/browser/downloaded-executive-brief.txt'),
 ('Investigation survives application restart.','PASS','Actual isolated server restart/restore and final browser reload recovered saved records; container/redeploy recovery not verified.','api-db/isolated-backup-restore.json'),
]
e2e={'audit_correlation_id':json.loads((F/'browser/final-api-replay.json').read_text())['audit_correlation_id'],'first_failed_step':3,'full_chain':'FAIL','scope':'PASS entries after failed steps are separately exercised synthetic subset functions, never a completed correlated end-to-end chain. Audit ID in QA reasons is not a unified product event/correlation/outbox implementation.','steps':[{'step':n,'requirement':t,'status':st,'evidence':e,'finding':d,'score_percent':final['demo_step_scores'][n-1]} for n,(t,st,d,e) in enumerate(steps,1)]}
(F/'e2e-final.json').write_text(json.dumps(e2e,indent=2)+'\n')

def md(s):return str(s).replace('|','\\|').replace('\n',' ')
def link(path,label=None):
 target=path if path.startswith('ATLASIQ_') else str(B/path)
 return '['+(label or path)+']('+target+')'

report='''# AtlasIQ backend compliance report

10 December 2026. Product baseline `f77946e`; independent initial audit preserved at `fd20f59`. Repairs are on `codex/backend-remediation-20261210`. No push, deployment, purchase or DNS change occurred.

**Final classification: LEVEL 1 — BASIC PROTOTYPE.** There is a genuine working local backend: typed APIs, SQLite persistence, deterministic continuity/finance, scheduled weather collection and bounded model tooling. Significant requirements remain missing. The complete 24-step backend scenario first fails at **step 3: unified intelligence-event normalization**, then PostgreSQL persistence and PostGIS exposure at steps 4 and 5. The platform is not demonstration, pilot or production ready under this directive.

## Scores and method

These are composite engineering judgments with explicit scope, not a percentage of all specification sentences passed. The required 12 category weights total100%. Ratings follow the directive’s0/25/50/75/100 scale. The technology category averages82 Core/Pilot/credential-available responsibilities from all88 preferred inventory rows; six Later/Conditional choices without a demonstrated present need are listed separately. Compatible functionality gets credit even where the preferred package differs. Missing/deferred Core/Pilot scope remains in the denominator. The backend functionality score normalizes the seven API/data/ingestion/worker/AI/engine/transport category weights (65total); infrastructure and security use their corresponding categories. The separate demonstration card averages24 fixed step ratings; later standalone subset checks do not repair an earlier chain failure.

| Scorecard | Initial | Final | Interpretation |
|---|---:|---:|---|
'''
labels={'approved_technology_stack_percent':'Preferred technology responsibilities','backend_functionality_percent':'Backend functionality','infrastructure_readiness_percent':'Infrastructure readiness','security_readiness_percent':'Security readiness','demonstration_readiness_percent':'Demonstration step coverage'}
for k,label in labels.items():report+=f'| {label} | {initial["separate_scores"][k]:.2f}% | {final["separate_scores"][k]:.2f}% | '+('Critical chain remains broken; this is not a demonstration pass.' if k=='demonstration_readiness_percent' else 'See category scope and supporting evidence below.')+' |\n'
report+=f'| **Required weighted overall** | **{initial["overall_weighted_percent"]:.2f}%** | **{final["overall_weighted_percent"]:.2f}%** | Release gates override the aggregate. |\n\n'
report+='| Category | Weight | Initial | Final | Evidence and remaining scope |\n|---|---:|---:|---:|---|\n'
for old,c in zip(initial['categories'],final['categories']):report+=f'| {c["category"]} | {c["weight_percent"]}% | {old["score_percent"]:.2f}% | {c["score_percent"]:.2f}% | {md(c["reason"])} {link(c["evidence"],"Evidence")} |\n'
report+='''
The AI category moves from25% to50% because bounded execution now retains manual receipts and independently recovers storage failures without repeating indeterminate provider work. It remains partial. Other broad ratings are unchanged: fixing a container source omission does not prove an image builds or runs. This backend rubric differs from the earlier UI rubric; the percentages are not directly comparable. [Initial/final calculation](artifacts/backend-audit/final-score.json).

## Scope, independence and actual architecture

All three master files were read from the GitHub-based checkout and their hashes rechecked. The Build file’s exact repeated lines were read with occurrence counts and retained in all original capability scopes; no repetition was silently discarded. Technology is the primary technical reference. The supplied backend directive is preserved verbatim. The full Git tree has1,227tracked paths;90Python sources were inspected, including files omitted by sparse checkout. Specialists reviewed API/database, release/stack and security/AI/workers; the lead performed independent domain, live-source, background and browser checks. Known defects were reproduced before repairs, then reviewed by a different specialist.

The actual host is Python’s ThreadingHTTPServer. It serves static HTML/CSS/JS and dispatches `/api/v1` through an in-process FastAPI/Pydantic bridge; Uvicorn is installed but not hosting the app. SQLite JSON-payload tables are the ledger. A single local executor runs investigations; weather and live analysis use process-local threads. Forecast/history is also stored in an atomic local JSON file. The browser polls actual jobs/status; SSE/WebSockets and a durable event outbox are absent. Model requests use a fixed bounded urllib Responses client. PostgreSQL/PostGIS/Redis/LangGraph/object storage are not operational responsibilities in the inspected app.

The original Australian weather, road, satellite, corridor, signals and rail tools remain in source and a separate interface. Twenty-five isolated legacy HTTP requests were made with actual Workspace/history/geometry and explicitly injected provider responses. The initial specialist prose mistakenly said27; the preserved correction establishes25. `/road-simulation` returned400 because its generated HTML is absent. Main port8770 was not running; no working legacy destination is implied. Mining remains a vertical in the shared global shell, but full global news/geopolitics/tracking/customer ingestion and original-shell migration are incomplete.

## Verified execution

- **215 backend tests passed**, zero failures/errors/skips, in6.674seconds wall time. The fresh initial suite was182. The final runner records tested source hashes and the dirty checkout, so the baseline commit is not misrepresented as the clean repaired product. Parent test sockets were restricted to loopback; the filtered-context child separately blocked outbound traffic and used offline dummy configuration.
- **11 Node behavior tests passed**: currency precision, actual monitor-controller functions and unknown attempt-count presentation. Six script syntax checks, Python compilation, actual OpenAPI drift and offline LOW0/CRITICAL100 examples passed. These are not Pytest/Vitest/TypeScript/Ruff/ESLint or a runnable full CI Playwright suite.
- Initial independent API evidence contains125 mining HTTP requests across17 typed and18 compatibility routes plus login/negative cases. Protected auth401, CSRF403 and direct-ASGI403 denials were exercised. The29-domain matrix retains missing APIs. Thirty-five literal/template frontend calls matched existing contracts; this static mapping is not full browser coverage.
- New independent reviews passed eight additional API/schema probes and four real-SQLite worker probes, alongside focused authored regressions. Counts are separate and must not be added to the full215 as a single suite.
- Main weather monitoring completed a real07:14AWST retrieval and saved four×48forecast frames while the frontend was closed. A new explicit USGS call validated524global reports with original generation/retrieval times. These are source context, not weather disruption, road closure or mine-impact verification.
- Mandatory synthetic results were34.4h to10,000L reserve,38.4h physical depletion,9.6h interruption, AUD240,000.00 exposure and AUD205,000.00 potential net avoidance. Existing spherical point/corridor-distance helpers were also executed. No PostGIS polygon/time exposure or customer measurement is inferred.
- Actual main-ledger backup and isolated restore returned integrity OK and matching per-table content hashes. The final restore also passed the new seven-table compatibility check. Copies remain unencrypted/local; off-host disaster recovery is not verified.

[Final automated results](artifacts/backend-audit/remediation/tests/test-results.json), [initial API captures](artifacts/backend-audit/api-db/http-verification.json), [independent worker review](artifacts/backend-audit/remediation/review/worker-independent.json), [headless live monitoring](artifacts/backend-audit/lead/background-with-frontend-closed.json), [new public-source collection](artifacts/backend-audit/lead/live-source-check.json), [mandatory calculations](artifacts/backend-audit/lead/mandatory-domain-checks.json), [restoration](artifacts/backend-audit/remediation/tests/restore-final.json).

## Actual API-to-browser subset

The final isolated copied ledger produced job `73b9a58b8387aeb9a06d3224bc3c3fdb` for assessment `9be482fc529c66b1762442b48f738279cc304ca1533bb692c0bcbdfcca7d5da3`, with19real recorded events. AI and source refresh were explicitly not requested. The job read copied real forecasts and an explicitly captured earlier USGS snapshot, then ran deterministic calculations and saved a brief. A QA incident was acknowledged and advanced to investigating; an exact-assessment planning decision was stored with execution_status=not_executed.

The browser loaded that assessment and matching decision after reload, showed34.4hreserve versus38.4hdepletion, retained20captured external-event records and four cached forecast points, and downloaded the actual executive text. All eight current navigation views were checked at1440×900 with no page-level overflow. This is eight smoke checks, not the prior56-size matrix or complete control/WCAG coverage. The audit correlation ID is recorded in QA reasons/evidence; the product lacks full event correlation/outbox propagation.

[Final API replay](artifacts/backend-audit/remediation/browser/final-api-replay.json), [read-back JSON](artifacts/backend-audit/remediation/browser/final-assessment.json), [downloaded briefing](artifacts/backend-audit/remediation/browser/downloaded-executive-brief.txt), [eight-view browser check](artifacts/backend-audit/remediation/browser/browser-smoke-final.json), [executive screenshot](artifacts/backend-audit/remediation/browser/executive-1440x900.jpg).

## Complete 24-step backend chain

'''
report+='| Step | Result | Actual scope / break |\n|---|---|---|\n'
for n,(t,st,d,e) in enumerate(steps,1):report+=f'| {n}. {t} | {st} | {md(d)} {link(e,"Evidence")} |\n'
report+='''
**First full-chain failure: step3.** Source-specific normalized forecasts are not a unified event-ingestion ledger. Steps4and5fail explicitly. Later PASS entries prove separately exercised synthetic functions only. Fresh integrated AI is not verified: the current automatic budget remains one of one UTC-day attempts used, and no cap was raised or bypassed. Historical provider records were inspected, not reauthenticated with OpenAI. No new paid call occurred. [Structured replay](artifacts/backend-audit/remediation/e2e-final.json).

## Repairs and remaining defects

Repaired: required container source inclusion; live-thread storage-failure containment/liveness; durable provider-attempt markers and conservative indeterminate/no-replay recovery; manual provider IDs/model/token receipts on success and partial failure; read-only readiness compatibility503; consistent rejection of unsupported unit/currency metadata; forecast retrieval/valid-hour separation; Command Centre monitor copy; Unknown attempt counts during storage failure. Existing tests were retained; one restart assertion was made stricter for indeterminate no-replay, with legacy unmarked interruption coverage retained separately. No formula-version change was needed.

The full causal backend remains a **critical demonstration release gate**. Missing identity/tenant isolation blocks customer use. PostgreSQL/PostGIS, versioned migrations/FKs, independent durable workers, complete roles/RAG/workflows, source entitlements, SSE/replay, idempotent writes, fuller response schemas and observability remain open. Authenticated GET/demo still appends assessments, and identical approval retries still create distinct rows; both P2 defects are documented. A package install or cosmetic activity indicator would not resolve these.

## Security, infrastructure, performance and blockers

The synthetic workspace has a tested shared gate, Host/Origin/CSRF checks, bounded input and read-only tools; it is not OIDC/RBAC or organisation isolation. No two real organisations can be provisioned through current APIs, so cross-tenant tests are MISSING, not simulated passes. A bounded scan covered465tracked files and1,123history blobs;84blobs were excluded by documented limits. Only intentional credential-format fixtures matched; no actual exposed key was established. This is not proof that every secret/history/image/log is clean. Current OSV queries returned zero entries for20exact installed Python distributions, excluding vendor JS, OS and images. Dedicated Gitleaks/Trivy and full scans were unavailable. See the security report for limits.

The fixture benchmark made214loopback requests, including48requests each at concurrency1/4/8, with zero recorded HTTP errors. Cold readiness was193.3ms. Serial path medians were0.296–1.514ms; the probe process peaked near67.35MBRSS including client/server/harness. This small local dataset and subsecond batches are not an enterprise load, browser-frame or cloud sizing result. Spatial/queue/production throughput remains unverified. [Raw method/data](artifacts/backend-audit/stack-infra/runtime-performance.json).

Docker is unavailable. The repaired filtered source starts and serves health, but a true image/Compose/volume/TLS/recreation test is BLOCKED. CI has prepared local checks; the public GitHub API returned zero runs, and remote main remains older than the local implementation. No CI execution or deployment is claimed. Proposed subdomains were not resolved in the read-only check; corporate HTTPS probing encountered a certificate error and was not bypassed. Ownership, exact hostname, hosting account/budget and provider rights remain unverified. No DNS or repository visibility changes were made. Optional heavyweight monitoring/desktop/3D software was not installed merely for compliance.

## Reports and next acceptance gates

- [Software inventory and deviations](ATLASIQ_SOFTWARE_INVENTORY.md)
- [Actual backend architecture](ATLASIQ_BACKEND_ARCHITECTURE.md)
- [API verification](ATLASIQ_API_VERIFICATION.md)
- [Database verification](ATLASIQ_DATABASE_VERIFICATION.md)
- [AI verification](ATLASIQ_AI_VERIFICATION.md)
- [Security audit](ATLASIQ_SECURITY_AUDIT.md)
- [Prioritised remediation](ATLASIQ_BACKEND_REMEDIATION_PLAN.md)
- [Complete requirements/source traceability](ATLASIQ_BACKEND_REQUIREMENTS_TRACEABILITY.md)

The next acceptance gate is a genuinely normalized event, persistent source identity and validated geometry/time exposure linked to the stored route, shipment, resource and incident, followed by a budgeted actual AI run when permitted. Pilot identity, tenant security, recovery and cloud/container acceptance remain separate gates. The December15demonstration is a priority, not a verified delivery promise. **Final readiness remains LEVEL1 — BASIC PROTOTYPE.**
'''
# Clean compact numeric prose introduced during deterministic assembly.
replacements={'total100':'total 100','directive’s0/25/50/75/100':'directive’s 0/25/50/75/100','averages82':'averages 82','all88':'all 88','six Later':'six Later','(65total)':'(65 total)','averages24':'averages 24','from25% to50%':'from 25% to 50%','has1,227tracked':'has 1,227 tracked',';90Python':'; 90 Python','Twenty-five':'Twenty-five','said27':'said 27','establishes25':'establishes 25','port8770':'port 8770','in6.674seconds':'in 6.674 seconds','was182':'was 182','full215':'full 215','contains125':'contains 125','across17':'across 17','and18':'and 18','auth401':'auth 401','CSRF403':'CSRF 403','direct-ASGI403':'direct-ASGI 403','The29-domain':'The 29-domain','07:14AWST':'07:14 AWST','four×48forecast':'four × 48 forecast','validated524global':'validated 524 global','were34.4h':'were 34.4 h','to10,000L':'to 10,000 L','reserve,38.4h':'reserve, 38.4 h','depletion,9.6h':'depletion, 9.6 h','AUD240,000.00':'AUD 240,000.00','AUD205,000.00':'AUD 205,000.00','with19real':'with 19 real','showed34.4hreserve':'showed 34.4 h reserve','versus38.4hdepletion':'versus 38.4 h depletion','retained20captured':'retained 20 captured','at1440×900':'at 1440×900','prior56-size':'prior 56-size','step3':'step 3','Steps4and5fail':'Steps 4 and 5 fail','compatibility503':'compatibility 503','covered465tracked':'covered 465 tracked','and1,123history':'and 1,123 history',';84blobs':'; 84 blobs','for20exact':'for 20 exact','made214loopback':'made 214 loopback','including48requests':'including 48 requests','concurrency1/4/8':'concurrency 1/4/8','was193.3ms':'was 193.3 ms','were0.296–1.514ms':'were 0.296–1.514 ms','near67.35MBRSS':'near 67.35 MB RSS','December15demonstration':'December 15 demonstration','LEVEL1':'LEVEL 1'}
for a,b in replacements.items():report=report.replace(a,b)
Path('ATLASIQ_BACKEND_COMPLIANCE_REPORT.md').write_text(report)

plan='''# AtlasIQ backend remediation plan

10 December 2026. Initial evidence remains sealed at `fd20f59`; product baseline `f77946e`. Repairs are local on `codex/backend-remediation-20261210`. Estimates are rough engineering effort, not a founder-approved roadmap or a deadline guarantee. No purchase, production migration, DNS change, external operational action or deployment is authorized by this report.

| ID / priority | Status / problem | Required changes and affected files | Dependencies / approach | Rough effort | Acceptance criteria |
|---|---|---|---|---|---|
| BE-08 critical demo gate | OPEN: event → hazard → route → shipment → mine chain | Intelligence event schema/repository, geo exposure service, jobs/incidents/map context | Explicit synthetic hazard fixture first; verify CRS/geometry/time, provenance and stored relationships. PostgreSQL/PostGIS are target responsibilities, not assumed running. | 4–8 days for bounded chain after environment; broader production validation longer | Positive/negative geometry and time cases; one correlation trace through all24steps; potential exposure never treated as verified closure; fresh provider/AI checks separate. |
| BE-09 P1 pilot gate | OPEN: identity/roles/tenant ownership | Auth/core settings, every repository/API/job/report/retrieval; decision actor | Choose one OIDC provider; introduce authenticated membership and tenant ownership. No customer onboarding before boundary tests. | 2–4 weeks plus identity access/security review | Actual A/B organisation API, joins, jobs, exports and retrieval denials; server-attributed approvers; logout/revocation/retention policy. |
| BE-10 P1 release gate | OPEN: PostgreSQL/PostGIS, durable workers, migrations and event publication | Persistence/migrations, spatial domain, scheduler/worker, outbox, streams, deployment | Retain working monolith while introducing justified boundaries and real integration tests. No redundant microservices. | Multiple vertical slices; estimate after approved runtime setup | Operational writes in target DB; actual spatial queries, versioned upgrade/rollback, idempotent durable jobs, interrupted-task recovery and authorized replay. |
| BE-01 P1 | FIXED source omission; actual container runtime BLOCKED | Dockerfile.dockerignore, test_mining_build_context.py, CI | Keep broad credential exclusions; reinclude only required application source. Filtered package/startup checks are bounded approximations. Docker still absent. | Source fix completed; clean image/staging verification 1–3 days after environment access | Required modules included, fake secrets excluded, filtered CLI health passes; then actual Docker build/Compose/persistence/TLS/recreation must pass before deployment-ready. |
| BE-02 P1 | FIXED known storage-outage dead scheduler | mining_live_agents.py; worker recovery tests | Guard storage failures, expose liveness/pending/unknown usage; persist provider-attempt marker before callback; flush completed result without replay. | Completed for reproduced paths | Pre/post-provider outage recovery, cap preserved, no duplicate callback, crash outcome indeterminate/no automatic replay, stop/restart safe. General distributed durability remains open. |
| BE-03 P1 | FIXED manual receipt loss | mining_ai.py; receipt/job tests | Keep actual bounded response IDs/model/allowlisted usage on success and partial failure; never fabricate absent metadata or USD costs. | Completed | Actual injected receipts persist through job/export, unknown usage stays unknown, error details sanitized. Real bill reconciliation remains separate. |
| BE-04 P1 | FIXED incompatible-schema false readiness | mining_schema.py, api_v1.py, readiness tests/OpenAPI | Read-only shape/type/key checks on seven mandatory tables; lazy AI excluded. No destructive migration. | Completed | Compatible current ledger200; old/extra/reordered/missing/view/absent file503 without mutation. Do not imply full write-health, JSON integrity or migration framework. |
| BE-05/06 P2 | FIXED freshness/header mismatch | mining_monitor.py, mining.js/html, new Python/Node tests | Age retrieval and current valid frames separately; update cheap monitor status outside hidden chart renderer. | Completed | Current continuing series accepted; stale/missing/future/failure remains visible; original timestamps and unknown model initialization preserved; actual enabled footer agrees with backend. |
| BE-07 P2 | FIXED unsupported metadata parity | mining.py, direct/typed/compatibility tests | Reject extra unit/currency metadata at roots and nested plans/options. Canonical L/hour/AUD fields only; no conversion invented. | Completed | Conflicting metadata rejected without save; published valid scenarios and34.4/38.4/240000 results unchanged. |
| BE-11 P2 | OPEN: duplicate decision retries / GET creates records | Store.approve/save, compatibility routes, clients | Add explicit idempotency/review-revision semantics and read-only stable seed lookup; preserve historical snapshots. | 1–3 days | Retried same key yields one decision; conflicting retry rejected; GET causes no record growth; explicit reset/versioned write scoped to demo. |
| BE-12 P2 | OPEN: JSON payload constraints/indexes and migration history | SQLite/PostgreSQL repositories, migration tests, backup validation | Audit/repair a restored copy; add FKs/checks/indexes and schema evolution without rewriting live data blindly. | 2–5 days local plan; target migration longer | Orphans/NULL IDs/malformed payloads rejected, relationships preserved, query plans measured, compatible restore and upgrades verified. |
| BE-13 P1/P2 | OPEN: full agents, RAG, workflows and source entitlements | Orchestration/tools/knowledge/workflow/API/providers | Build only permission-scoped roles with real execution. Licensed AIS/ADS-B/news/customer adapters require rights and credentials. | Several increments; scope and access dependent | Real tools/data/citations/receipts, unsupported claims rejected, failure/cancel/retry covered; no decorative workforce. One fresh integrated run within explicit budget. |
| BE-14 P2 | OPEN: operational observability and cost controls | Logging/metrics/health/jobs/provider clients | Add bounded redacted structured diagnostics/correlation first; measure total deadlines, input tokens and pricing separately. Heavy monitoring only if justified. | 2–4 days bounded instrumentation | Failures diagnosable, real queue/worker/source-age metrics, no secrets, unknown spend visible, no repeated expensive model calls. |
| BE-15 P1 release gate | BLOCKED: cloud/TLS/off-host recovery/CI acceptance | deploy/mining-demo, CI, backup/runbook, hosting/DNS | Docker environment, approved account/budget and exact controlled atlasiqco.com hostname required. No subdomain ownership inferred from DNS. | 2–4 days after access, plus review | Actual clean staging image/volume/TLS/private network/restore/rollback/load checks; immutable image tag; executed CI results; authorized publication only. |

## Verification and sequence

The initial182-case suite and new uncovered failure reproductions are preserved. Final215backend tests and11frontend checks passed; syntax, actual contract drift, offline corridor examples and a local backup/restore passed. Independent reviewers checked changes they did not author. The actual eight-view browser smoke and saved planning/briefing subset do not constitute the complete24-step source-driven chain. Exact logs and scope are in the compliance report.

Resolve the critical causal demonstration gate using a bounded, explicitly labelled fixture and validated persistent exposure path. Next verify a budgeted actual provider/AI run when permitted; do not bypass the existing daily cap. Complete identity/tenancy and deployment/recovery/security gates separately before customer or production use. Current classification remains **LEVEL1 — BASIC PROTOTYPE**.
'''
for a,b in {'all24steps':'all 24 steps','ledger200':'ledger 200','file503':'file 503','and34.4':'and 34.4','initial182-case':'initial 182-case','Final215backend':'Final 215 backend','and11frontend':'and 11 frontend','complete24-step':'complete 24-step','LEVEL1':'LEVEL 1'}.items():plan=plan.replace(a,b)
Path('ATLASIQ_BACKEND_REMEDIATION_PLAN.md').write_text(plan)
print('Wrote compliance report, remediation plan, final score and24-step evidence.')
