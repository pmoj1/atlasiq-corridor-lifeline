# Failure and recovery matrix — initial baseline

| Condition | Actual verification | Result / limit |
|---|---|---|
| Actual worker without frontend | failure_probes.py real thread/temp DB/injected model | PASS persisted1 run, stopped thread |
| Live-agent run-write outage and restored storage | failure_probes.py real thread/_save_run OperationalError | FAIL thread dies; re-enable reports waiting with dead thread |
| Manual provider receipt retention | failure_probes.py injected two responses with IDs/usage | FAIL completed output loses receipts/usage |
| Provider401/429/timeout/malformed | provider_failure_probes.py mocked exceptions | PASS sanitized error, empty narrative4/4; no real API |
| Weather outage, malformed units/fields, stale cached data | full suite test_mining_monitor | PASS explicit failure/retained timestamps/read-time aging; actual thread on fixture |
| Weather no GET-triggered collection/restart disabled | test_mining_monitor.test_background_checks_no_read_fetch_and_restart_disabled | PASS |
| Duplicate unchanged model input | test_mining_live_agents.test_real_callback_provenance_and_dedupe_transport_times | PASS; updated retrieval times do not trigger paid work |
| Failed attempt cap/backoff/day reset | test_mining_live_agents.test_daily_cap_counts_failed_attempts_and_backoff | PASS controlled clock+injected failing callback |
| Restart unfinished model execution | test_mining_live_agents.test_restart_interrupts_unfinished_run_and_enforces_backoff | PASS persisted fixture marked interrupted; disabled restart |
| Concurrent model poll | test_mining_live_agents.test_single_flight | PASS one injected callback |
| Queued investigation shutdown | test_mining_jobs.test_shutdown_cancels_queued_jobs_without_tools | PASS real local executor |
| Job duplicate/full queue | test_mining_jobs.test_queue_bound_and_duplicate_rejection | PASS isolated executor |
| Investigation source/model failure | test_mining_jobs.test_source_error_remains_gap_but_brief_completes;test_model_exception_retains_deterministic_brief | PASS deterministic findings retained with explicit gaps |
| Token/Host/Origin/CSRF/expiry/body/ASGI bypass | api_probes.py isolated HTTP service | PASS12 checks |
| Customer organization A→B isolation | absent users/membership/ownership architecture | NOT IMPLEMENTED; cannot manufacture valid organization test |
| PostgreSQL/Redis unavailable | neither runtime integrated | BLOCKED; SQLite failure is separate evidence |
| SSE/WebSocket disconnect/replay | transport absent | NOT IMPLEMENTED; polling is not verified stream recovery |
| Whole causal severe-weather→shipment→incident chain | source/domain review | FAIL normalization pipeline/Postgres/PostGIS exposure absent; synthetic FK graph insufficient |
| Cloud/container restart and total network deadlines | no real environment under this specialist scope | UNVERIFIED |

Every mentioned existing test was freshly executed within the182-case guarded full suite; fixture/provider results are not actual external service verification. No production/main-service failures were induced.
