# AtlasIQ database verification

Verified 10 December 2026 against initial product baseline `f77946e`; immutable initial audit commit `fd20f59`. Remediation branch: `codex/backend-remediation-20261210`. Real SQLite persistence was exercised locally. PostgreSQL, PostGIS, vector storage and Redis are not operationally integrated by this application.

## Observed ledger

The main ledger was inspected read-only (SQLite 3.53.1). Counts are the captured audit snapshot, not current live totals. See [schema evidence](artifacts/backend-audit/api-db/main-schema.json).

| Table | Rows at capture | Purpose |
|---|---:|---|
| assessments | 10 | Saved calculation/scenario JSON |
| approvals | 1 | Local human decision JSON |
| investigations | 4 | Investigation artifacts |
| domain_records | 14 | Domain entities grouped by kind/tenant label |
| domain_audit | 0 | Domain transition audit |
| mining_jobs | 4 | Persisted job payloads |
| mining_job_events | 76 | Ordered job events |
| live_agent_runs | 1 | Feed snapshots/results/attempt state |
| live_agent_events | 15 | Worker activity history |
| settings | 1 | Agent configuration |
| sqlite_sequence | 1 | SQLite sequence metadata |

The schema has zero declared foreign keys, primary-key indexes only, no JSON validity or domain CHECK constraints, and no versioned migration ledger (`user_version=0`, `application_id=0`). An empty foreign_key_check result therefore does not demonstrate relationship enforcement. In rolled-back isolated transactions, an orphan approval, NULL text primary key and malformed JSON payload were accepted by SQLite. These are actual constraint gaps; application checks do not replace database integrity guarantees. Read-only query plans showed scans for sampled approval/run/event queries.

## Persistence, backup and transactions

The audit used the SQLite backup API from a read-only main connection into new temporary files. Every captured table's deterministic content hash matched after backup and restore; see [content parity](artifacts/backend-audit/api-db/backup-content-parity.json) and [main backup/restore](artifacts/backend-audit/api-db/main-backup-restore.json). Main data and the running service were not mutated.

An isolated real HTTP/SQLite service also persisted assessments, a domain graph with eight edges and two incident audit records through restart and restore; ephemeral login sessions were lost as expected. Restored records were read through a newly started service. A forced SQLite audit-insert failure returned 503 and atomically rolled back the incident transition. See [isolated restore](artifacts/backend-audit/api-db/isolated-backup-restore.json), [HTTP probes](artifacts/backend-audit/api-db/http-verification.json) and [constraint probes](artifacts/backend-audit/api-db/constraint-probes.json). This is local logical restore evidence, not offsite encrypted backup, disaster recovery, RPO/RTO or multi-host resilience verification.

The ledger is a single demo workspace. Stored tenant labels and fictional foreign-key-like identifiers do not create tenant isolation. Organisation APIs and an actual two-organisation isolation test are missing. Some provenance records were explicitly seeded no-model fixtures for API verification, not provider execution history.

## Readiness repair

The initial audit reproduced a false readiness response: an older incompatible `assessments(id INTEGER PRIMARY KEY, fingerprint TEXT UNIQUE, payload TEXT NOT NULL)` table survived CREATE TABLE IF NOT EXISTS and SELECT 1 returned ready, while scenario persistence failed.

The repair adds a read-only metadata compatibility check for seven mandatory eager tables: assessments, approvals, investigations, domain_records, domain_audit, mining_jobs and mining_job_events. Column layout, declared types, primary-key positions and required nullability are checked because repository writes depend on those layouts. Incompatible/missing required layouts now return 503/non-ready. Optional lazy AI tables are not required. No destructive migration, schema rewrite or versioned migration framework was added. Missing database paths are not created by readiness. The response sanitizes storage errors.

Five focused readiness tests passed, including exact old-schema reproduction, healthy fresh/restarted ledgers, missing optional providers, unchanged file bytes after read checks, additional/missing columns and missing/corrupt database handling. Four unit-validation parity tests also passed with financial/formula behavior unchanged. See [remediation results](artifacts/backend-audit/remediation/api-db/results.json). The lead's integrated test ledger is expected at `artifacts/backend-audit/remediation/tests/test-results.json`; this document does not invent its result.

## Stack compliance and remaining work

The actual application uses sqlite3. Inspection found no working application integration for PostgreSQL/PostGIS, vector storage or Redis. Relevant project dependencies were unavailable and sampled localhost database/broker ports had no listeners; this does not prove those products are absent everywhere on the computer. See [infrastructure evidence](artifacts/backend-audit/api-db/infrastructure-integration.json). The documented demo architecture deviation is a temporary implementation choice, not completion of the required stack.

Remaining work includes versioned reversible migrations, foreign keys/domain checks and indexes, real tenant authorization, production database/broker integration, idempotent decisions, retention and restore operations. The readiness compatibility repair addresses one false-positive health signal; it does not close these architectural gaps.

## Integrated lead verification and runtime handover

The final integrated backend suite passed **215/215**, with zero failures/errors/skips; all **11 Node behavior checks** also passed. Syntax, actual generated OpenAPI drift and offline corridor examples passed. These counts are separate from specialist focused probes. [Exact final results/source hashes](artifacts/backend-audit/remediation/tests/test-results.json).

The lead replayed an actual isolated API/job/incident/planning-decision/export subset and checked all eight current views at 1440×900, including reload and downloaded briefing. This does not complete the missing source-event/spatial chain. After a private local backup, main port 8780 was restarted with the existing data and explicit weather monitoring; readiness/core compatibility and database integrity are OK. Automatic AI remains disabled with cap 1 / used 1 and the historical run preserved. The app normally loads its configured key; auditors did not read or display secret values. QA services were stopped. [Runtime evidence](artifacts/backend-audit/remediation/main-runtime-final.json). Full classification remains **LEVEL 1 — BASIC PROTOTYPE**, as defined in [the compliance report](ATLASIQ_BACKEND_COMPLIANCE_REPORT.md). No paid call, remote push or cloud deployment occurred.
