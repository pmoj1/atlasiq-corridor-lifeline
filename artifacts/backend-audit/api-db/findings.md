# Initial API and database audit — baseline f77946e

This evidence is **initial, before remediation**. Only artifacts under this directory and isolated files under `/tmp/atlasiq-backend-audit-api-db` were written. The main database was opened read-only and backed up to a new temporary destination; main8780 was not restarted or mutated. No private key file, paid model call or live provider fetch was used.

## Actual verification

- **125 real HTTP requests** exercised17 typed routes (including OpenAPI),18 compatibility mining routes, login and negative cases on dynamically allocated loopback services. [Inventory](endpoint-inventory.json); [complete captures/checks](http-verification.json); [execution log](execution.log).
- Every inventoried protected route rejected unauthenticated requests with401; every inventoried protected POST rejected invalid CSRF with403. Direct untrusted ASGI access returned403. Host/cross-origin checks passed. These are shared-token workspace gates, **not user roles or organisation isolation**.
- Actual SQLite-backed calculations produced34.4h reserve breach,38.4h physical depletion,9.6h hypothetical interruption,240000AUD exposure and205000AUD alternative net avoidance. Zero burn and invalid inputs were exercised through HTTP.
- A real in-process investigation job completed and persisted tool/brief records without model/provider calls. An explicitly artificial persisted live-run fixture tested provenance dispatch; it is not evidence of a new model execution.
- Backend restart preserved saved assessment, graph8edges and two incident audit records; pre-restart session was rejected. A forced SQLite audit-insert failure returned503 and rolled back the incident update. Real backup/restore returned integrity=ok, preserved table counts and exposed the restored assessment/relationships through a new HTTP server.
- The main read-only backup and restore have **identical per-table content hashes**: [parity](backup-content-parity.json). Copies are unencrypted; no off-host/cloud/container recovery is demonstrated.
- The preserved legacy app received27 additional HTTP requests using its actual `Workspace`, local corridor fixture files, SQLite history and Python reference geometry. Weather/satellite/context boundaries were explicitly mocked. [Legacy evidence](legacy-endpoint-verification.json). Local history persisted; this does not verify a fresh live legacy provider connection.
-35 literal/template frontend API calls mapped to known typed/compatibility/legacy routes, with no unresolved literal paths. [Map](frontend-route-map.json). Generic runtime URL construction and browser interactions are outside this static mapping claim.

The audit's33 requirement probes yielded18 verified passes and15 nonpasses/missing capabilities; they are not a passing test suite. No package/service is considered operational merely because it is installed or responds200.

## API-DB-01 — P1: readiness can claim healthy with an incompatible persistent schema

Actual reproduction: create a valid isolated SQLite file with the old-style `assessments(id INTEGER PRIMARY KEY,fingerprint TEXT UNIQUE,payload TEXT NOT NULL)`. Current `Store` startup uses only `CREATE TABLE IF NOT EXISTS` (`mining_server.py:27-37`) and performs no format/version validation. `GET /api/v1/health/ready` returns200/status=ok while `POST /api/v1/continuity/scenarios` returns503 due incompatible writes. The health handler checks only `SELECT1` (`api_v1.py:166-171`). See the **readiness detects incompatible schema** check and labelled HTTP records.

Fix: validate required table/column/key schema and supported application schema version before claiming ready; return sanitized503 on mismatch, preserve existing data and offer explicit non-destructive migration instructions. Do not silently mutate arbitrary backup formats. Add a regression for readiness versus successful critical ledger operations. Full Alembic migration support remains a separate requirement.

## API-DB-02 — P1 before customer use: organisation identity/isolation is absent

`POST /api/v1/organisations` and user/workspace domain requests return404. The domain is one deterministic fictional tenant (`mining_domain.py:9,54-64`); sessions grant the whole shared workspace (`mining_server.py:95-103,214-225,310-323`). Assessment IDs/approval records have no tenant/user ownership columns (`:32-34,49-70`). Readiness honestly reports `tenant_isolation=false`.

Two organisations cannot be provisioned through an actual API, so the requested A/B isolation test is **MISSING/FAIL**, not simulated as a pass. No real customer data breach is asserted in this synthetic demonstration. Block customer onboarding until authenticated memberships, role enforcement and repository/job ownership checks are implemented and direct cross-tenant tests pass.

## API-DB-03 — P1 data architecture gap: schema does not enforce record relationships or evolution

Main database: SQLite3.53.1, integrity=ok,11tables including `sqlite_sequence`, `user_version=0`, `application_id=0`, foreign-key enforcement off and **zero declared foreign keys**. All operational fields except a few keys/status columns are JSON TEXT. No SQL CHECK/JSON schema constraints or migration ledger exists. [Main schema](main-schema.json), [isolated schema](isolated-schema.json).

Rolled-back isolated probes accepted an orphan approval, a NULL text primary key and malformed JSON payload. `PRAGMA foreign_key_check` returning no rows therefore proves nothing about these absent relationships. Application code does correctly reject a foreign assessment's option and uses parameterized ID lookups, but direct corruption/import/migration errors have no database-level guard.

Fix: introduce explicit non-destructive schema versions/migrations, required constraints and relationship validation, then migrate to the documented tenant-scoped PostgreSQL design before a pilot. Preserve snapshots and decisions; verify a migrated restored copy, not main data. Representative queries for approval-by-assessment, live fingerprint/status and live events by run currently use full table scans; add justified indexes before growth. This tiny dataset does not establish a performance failure.

## API-DB-04 — P1 target functionality missing: PostgreSQL/PostGIS/vector/Redis are not integrated

Actual production-domain reads/writes, restart and restore are SQLite via `Store.connect`. Project modules for SQLAlchemy, Alembic, psycopg, GeoAlchemy2, Redis and pgvector were unavailable in the inspected `.venv`; standard localhost5432/6379 listeners were not reachable. More importantly, source, table schemas and actual queries show no PostgreSQL operational writes, geometry/vector columns/indexes, spatial SQL, vector retrieval or Redis broker/cache. [Integration evidence](infrastructure-integration.json).

This does not prove no software could exist anywhere on the computer or that an unreachable nonstandard server is impossible. It proves these responsibilities are not performed by the inspected application. ADR0001 explicitly allows a temporary single-workspace SQLite/in-process demonstration; retain its honest limitation. Package installation alone will not complete tenant isolation, spatial matching, durable workers or RAG. Implement and test each necessary capability rather than adopting technology for a checklist.

## API-DB-05 — P2: duplicate decision retries are not idempotent

Two identical approval POSTs returned201 with different decision IDs and created two rows. No idempotency key or uniqueness rule exists (`mining_server.py:56-70`). Assessment-scoped option validation passed, but a retry can create ambiguous duplicate history. Add an explicit retry key and define append-only revision/review semantics; do not silently overwrite an earlier decision.

## API-DB-06 — P2: authenticated GET creates new assessments

One `GET /api/mining/demo` increased the assessment count by1 (`mining_server.py:260-263`). `Store.save` hashes a result including a fresh assessment time (`:39-46`), so repeated demo reads append records. History returns only50 but underlying assessment retention is unbounded. Replace this with a read-only stable seed lookup or explicit versioned POST/reset action; preserve meaningful snapshots. This is not a claim of an unauthenticated write bypass.

## API-DB-07 — P2: compatibility validation differs from the typed contract

Exact conflicting-metadata input: `fuel_l=96000`, `consumption_lph=2500`, `reserve_l=10000`, `delivery_hours=48`, `delivery_l=120000`, `downtime_cost_audph=25000`, plus `unit="gallons"` and `currency="USD"`. Typed scenario POST returns422; compatibility `/api/mining/calculate` returns200, persists those extra fields and calculates AUD240000 using litre/hour field semantics (`mining_server.py:359-367`). See labelled **unsupported units typed/compatibility** records.

This is verified validation inconsistency, **not a demonstrated conversion error**: canonical field names explicitly say litres/hour and output explicitly says AUD. Reject conflicting/unsupported metadata centrally across both routes rather than pretending to perform conversion. Add parity tests and preserve unknown input as a validation error.

## API-DB-08 — P2: API breadth and contract completeness remain partial

Only4 of17 typed route registrations have explicit response models; remaining results are untyped dictionaries. Compatibility endpoints use manual validation, and many desired domain routes are missing or aggregate seeded fictional records. History/jobs have fixed limits, not cursor pagination; query/filter/search contracts and comprehensive configuration/access audits are absent. [Domain matrix](domain-availability.json); [OpenAPI observed](openapi-observed.json).

The correct status is functional development/demo primitives with missing operational domains, not a complete enterprise backend. Add typed outputs and shared validation incrementally, with schema drift, pagination and access tests. Keep genuinely absent modules visible as unavailable.

## Recovery and scope limits

Local backup/restore and transaction atomicity are verified with real SQLite. Encryption, scheduled off-host backups, PostgreSQL/Redis recovery, container restart, deployment migrations and enterprise disaster recovery remain unverified/missing. `copy_database` validates SQLite integrity but not application schema (`mining_admin.py:11-26`); an arbitrary valid SQLite backup need not be an AtlasIQ-compatible database. Typed API and compatibility gateway remain one process, not a deployed Uvicorn service.

No product repair was performed during this initial audit. The [machine-readable domain matrix](domain-availability.json) explicitly separates actual APIs, seeded fixtures, isolated persistence and missing infrastructure. Initial findings must be sealed before approved repair work begins.
