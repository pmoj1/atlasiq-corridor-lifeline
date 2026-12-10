# AtlasIQ workflow verification — 10 December 2026

**Result: tested deterministic local foundation; full autonomous directive acceptance remains PARTIAL.** Actual backend records, calculations, approvals and JSON artifacts were exercised. No paid model/provider request, external notification, purchase, deployment or DNS change was part of these checks.

## Independent executed checks

| Check | Actual result | Evidence |
|---|---|---|
| Worker mechanics using explicitly injected engine | 4 tests passed | artifacts/workflow-build/review/worker-harness-results.json and worker-harness.log |
| Real engine + actual HTTP SSE/replay tests | 17 tests passed; zero failures/errors/skips | artifacts/workflow-build/review/engine-stream-final-results.json and engine-stream-final.log |
| Separate headless CLI process and persisted DAG | Passed | artifacts/workflow-build/review/headless-workflow-results.json |
| Publication/scheduler race | Failed initially; event and interval reproductions both reject retired version after fix | version-publication-race-results.json and version-publication-race-after-fix.json in review evidence |
| Python worker syntax | py_compile passed | Executed on corridor_lifeline/workflow_worker.py |
| Container build/runtime/hosted operation | Not run; Docker unavailable | Deployment files are candidates, not deployment proof |

Counts above describe separate checks and overlapping scopes; they are not cumulative. The lead's final integrated run passed **233 backend tests in8.069seconds**, with zero failures/skips, recorded in [backend-tests.log](artifacts/workflow-build/lead/backend-tests.log); this reviewer inspected the saved final summary. The lead also reports11 Node behavior checks, Python/seven-JavaScript syntax checks, actual regenerated OpenAPI drift and offline LOW0/CRITICAL100 corridor examples passed. Those broader commands were executed by the lead, not repeated by this specialist.

## Actual headless journey

The independent probe creates a new temporary SQLite ledger and a clearly synthetic saved assessment with10,000L reserve. It publishes an interval workflow and advances only that isolated schedule's due timestamp to test delivery without waiting60wall-clock seconds. A fresh Python process executes the actual workflow_worker CLI module with sockets forbidden and provider credential environment removed. No frontend is created or polled.

The first process persists three completed analytical nodes and a WAITING_FOR_APPROVAL checkpoint. A recorded human planning approval is then supplied. A second fresh process resumes the same execution, retains prior results and completes one JSON artifact. Calculations are reserve34.4h, physical depletion38.4h, interruption approximately9.6h and AUD240,000 exposure under explicit fictional assumptions. A duplicate delivery returns the same execution and does not create another artifact. A foreign-organization definition is rejected; that literal demo restriction is not proof of real membership/RBAC. An expired deterministic node claim is recovered once with attempt2 and a persisted recovery event.

This proves browser-independent **local** processing and restart persistence for the tested workflow. It does not prove cloud execution, Mac-off independence, a real severe-weather warning, PostGIS exposure, supplier availability, model execution, PDF/XLSX outputs or the full33-step target.

## Independent findings and fixes rechecked

A P1 publication race initially allowed a trigger snapshot from v1 to queue after inactive v2 was published. Both event and interval paths reproduced it. The fixed enqueue transaction rechecks latest published/active eligibility and expected schedule due before inserting; schedule advancement is in the same transaction. The independent identical race injection now yields no retired-version executions. Original failure evidence was retained. Historical manual execution is a separate explicitly versioned operation; prior execution snapshots remain unchanged.

Source review also identified oversized SSE/event cursors that exceeded SQLite signed64 binding. The lead added bounded cursor validation and HTTP regression coverage. Authentication, durable event IDs and replay were exercised through real local HTTP. No enterprise cross-tenant stream security claim follows from single-demo authentication.

The new worker uses only service.store; it does not construct MiningService/JobManager and therefore does not interrupt unrelated investigation jobs during startup. Nonblocking filesystem locking, explicit interval bounds, sanitized tick failure/recovery, atomic real heartbeat and requested shutdown were tested. Its engine relies on transactional owner/lease checks for deterministic node claims. A lease/replay description is not a hard wall-clock node cancellation or distributed exactly-once guarantee.

## Remaining acceptance

True parallel workers/joins, cron/time-zone schedules, general retries/timeouts/data mapping, source event bus, PostGIS causal matching, twenty completed templates, React Flow/LangGraph/Celery/PostgreSQL target integration, authenticated organization/role permissions, provider billing budgets, broad exports and hosted/container recovery remain incomplete or unverified. The UI/browser checks and final integrated count belong to the lead's evidence; they should not be silently substituted for missing backend target capabilities.

## Lead browser and runtime acceptance

The lead exercised save/validate, publish, execute, persisted calculation results, approval pause, a QA planning approval, completion and artifact retention in isolated data at8781. The browser's history survived reload and original workspace navigation remained functional, with no captured console errors. The main8780application was then restarted against preserved data after a verified SQLite backup. Its real mining-review execution `5cc87c1f5edf2623e68acefd99f30726` is left WAITING_FOR_APPROVAL; no founder operational approval is inferred. The separate workflow worker heartbeat was observed running. Main browser measured911pxviewport/911pxdocument width with five actual graph nodes and one waiting approval. A narrow-panel no-wrap inheritance problem found visually was corrected and rechecked.

Evidence: [integrated verification](artifacts/workflow-build/lead/integrated-verification.json), [Studio screenshot](artifacts/workflow-build/lead/workflow-studio.jpg), [backup evidence](artifacts/workflow-build/lead/main-backup.json). The source-scoped secret-shaped-string check found no candidate workflow files; handover local links resolved. This is a bounded scan, not a security certification. Coverage percentage/static type-check coverage were not measured; Docker/hosted target acceptance remains NOT PERFORMED. No production readiness claim follows from local acceptance.
