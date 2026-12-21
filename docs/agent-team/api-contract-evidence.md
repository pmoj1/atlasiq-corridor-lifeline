# Pilot API contract evidence map (pilot-readiness gate item A15)

**Prepared:** 21 December 2026 (AWST) by OpenCode for A215, BACKEND/DOCS ONLY.
Frontend/UI/styles/templates parked for Codex and untouched.
**Claim:** `051c9d45c6260471de41600227f7149995546fdc` (assignment A215 / row 215;
next free TASK-BOARD row 213 was taken and stated — concurrent lanes had not
used row 213 at claim time).
**Verified baseline (stated explicitly because this is a docs-only lane):**
Tendai verified suite **1021 tests OK, skipped=1 at `00b1667`**; A215 ran **no
test suite** because it changed no production/test/script/frontend/OpenAPI
paths. `git diff --name-only 00b1667..origin/main` contains no `corridor_lifeline/`,
`tests/`, `scripts/`, `docs/api/` or frontend/assets changes — **code/test/API
tree unchanged since `00b1667`** (only docs/AGENT-COMMS/TASK-BOARD updates).
Synthetic/local evidence only; this map is not hosted/production/security
acceptance. **Pilot gate remains NOT YET READY FOR PILOTS.**

## Current contract summary and honest P0 verdict

- Published contract `docs/api/pilot-openapi.json` at current `origin/main`:
  **15 paths / 16 operations** — **14 operations across 13 `/api/pilot/*`
  paths**, plus public `GET /api/health` and `GET /api/ready`.
- Current **API-contract code P0 gaps: EMPTY / none open** at the verified
  code/test tree: every published pilot operation is implemented in
  `corridor_lifeline/mining_server.py`, documented in OpenAPI, and covered by
  contract/OpenAPI/CLI/error tests cited below. No missing endpoint, invented
  endpoint, or contract mismatch was found; **no production fix or test addition
  was made by A215**. This matches the current A198 P0 audit section
  `docs/agent-team/backend-commercial-readiness.md:17-30` (P0 API-contract list
  empty; OpenAPI 15 paths / 16 operations; routes/OpenAPI/source unchanged by
  docs refreshes).
- **Operational/founder P0 items are NOT cleared by API-contract evidence** and
  remain open honestly (see [P0 gap table](#p0-contract-gap-map--honest-status)):
  P0-1 live deployment/TLS/`ATLASIQ_PILOT_ONLY` verification
  (`docs/agent-team/backend-commercial-readiness.md:283`,
  `docs/agent-team/founder-gates.md:30-32` G02-G04); P0-2 encrypted offsite
  backup/cloud restore (`backend-commercial-readiness.md:284`,
  `founder-gates.md:37` G09); P0-3 retention/privacy/closure/audit-redaction
  policy (`backend-commercial-readiness.md:285`, `founder-gates.md:40` G12);
  P0-4 production release/security/operations evidence including live
  monitoring/log shipping and independent production acceptance
  (`backend-commercial-readiness.md:286`, `founder-gates.md:38,44` G10/G16).
- **Documentation drift flagged (not a P0 API-contract code gap):**
  `docs/pilot-api-wiring.md:55-73` route reference lists the 13 original pilot
  routes but has no explicit `GET /api/pilot/csrf` or `GET /api/ready` row, and
  its readings/audit descriptions do not mention later A45/A83 `offset`
  pagination or fixed `auth_entries` 100 semantics; the current OpenAPI file,
  source handlers and contract tests below are authoritative. Historical P1
  rows in `backend-commercial-readiness.md:288-307` also retain A15/A28
  snapshots (several later lanes closed or changed them; role enforcement
  remains open) and are superseded for current P0 status by the A198 section
  `:17-30`.

## Route-to-evidence map (all 14 `/api/pilot/*` operations + 2 public probes)

`OpenAPI` cites the path block line range in `docs/api/pilot-openapi.json`
(current file); `Wiring` cites the route row in `docs/pilot-api-wiring.md`;
`Source` cites the HTTP handler plus backing service/store lines in
`corridor_lifeline/mining_server.py` and modules; `Tests` cite current test
definition lines. Every route below exists in all cited artifacts; no route is
missing from OpenAPI or source.

| # | Method and path | OpenAPI (`docs/api/pilot-openapi.json`) | Wiring doc (`docs/pilot-api-wiring.md`) | Source handler + backing logic | Contract/route tests (current defs) |
|---|---|---|---|---|---|
| 1 | `POST /api/pilot/login` | `:1280-1366` (op `:1281`) | `:61` | `corridor_lifeline/mining_server.py:1461-1482` login limiter/auth/cookie; `:637-638` `pilot_login`; `corridor_lifeline/tenant_auth.py:437-507` `authenticate` | `tests/test_backend_contract.py:195,454,477,491`; `tests/test_auth_hardening.py:145,350,372,411`; `tests/test_pilot_http.py:181,238,252`; `tests/test_pilot_openapi_contract_consistency.py:207,295` |
| 2 | `POST /api/pilot/logout` | `:1367-1431` (op `:1368`) | `:62` | `corridor_lifeline/mining_server.py:1356-1399` body-optional logout + `:1483-1485`; `:632-635` `pilot_logout`; `corridor_lifeline/tenant_auth.py:527-538` revocation | `tests/test_backend_contract.py:195,491,522`; `tests/test_auth_hardening.py:289`; `tests/test_pilot_http.py:226,814`; `tests/test_a50_csrf_bootstrap.py:156,196` |
| 3 | `GET /api/pilot/session` | `:1760-1812` (op `:1761`) | `:63` | `corridor_lifeline/mining_server.py:1110-1119` `pilot_get` principal/session; `:611-631` cookie/token/principal; `corridor_lifeline/tenant_auth.py:515-524` `resolve_session` | `tests/test_backend_contract.py:195,420`; `tests/test_auth_hardening.py:251,289`; `tests/test_pilot_http.py:838`; `tests/test_pilot_only_gating.py:244,331` |
| 4 | `GET /api/pilot/sites` | `:1813-1857` (op `:1814`) | `:64` | `corridor_lifeline/mining_server.py:1120-1122`, `:753-756` `pilot_list_sites`; `corridor_lifeline/pilot_data.py:487-500` tenant-scoped site list | `tests/test_backend_contract.py:241,567`; `tests/test_pilot_http.py:417,615`; `tests/test_auth_hardening.py:411`; `tests/test_pilot_openapi_route_inventory.py:208` |
| 5 | `GET /api/pilot/readings` | `:1432-1531` (GET op `:1433`) | `:65` (omits later `offset` detail) | `corridor_lifeline/mining_server.py:1123-1140`, `:196-216` query bounds, `:747-751` `pilot_list_readings`; `corridor_lifeline/pilot_data.py:450-464` tenant/UTC order/limit+offset | `tests/test_backend_contract.py:241,567,686`; `tests/test_pilot_http.py:615`; `tests/test_a45_pilot_pagination.py:99,151,222,259,312`; `tests/test_auth_hardening.py:411` |
| 6 | `POST /api/pilot/readings` | op `:1532` (path block `:1432-1606`) | `:67` | `corridor_lifeline/mining_server.py:1490-1493`, `:673-700` `pilot_add_reading`; `corridor_lifeline/pilot_data.py:227-280`; `corridor_lifeline/fuel_ingestion.py:110-165` validation | `tests/test_backend_contract.py:241,567,686,823,862`; `tests/test_pilot_http.py:267,345,775`; `tests/test_pilot_json_request_guards.py:183,227,268`; `tests/test_pilot_ingestion_idempotency.py:146,252`; `tests/test_pilot_delivery_idempotency.py:163,251,348` |
| 7 | `POST /api/pilot/readings/import` | `:1607-1693` (op `:1608`) | `:68` | `corridor_lifeline/mining_server.py:1400-1427`, `:702-745` `pilot_import_csv`; `corridor_lifeline/pilot_data.py:282-385`; `corridor_lifeline/fuel_ingestion.py:300-362` parser | `tests/test_backend_contract.py:738,823,862`; `tests/test_pilot_http.py:370,799,823`; `tests/test_pilot_csv_format_variants.py:143,182,235,272,309`; `tests/test_pilot_bulk_import_atomicity.py:148,246,292`; `tests/test_csv_reimport_idempotency.py:58,147,215,254,270`; `tests/test_pilot_csv_row_errors.py:148,305`; `tests/test_pilot_ingestion_timestamp_boundaries.py:136,298` |
| 8 | `GET /api/pilot/readings/{reading_id}` | `:1694-1759` (op `:1695`) | `:66` | `corridor_lifeline/mining_server.py:1141-1146`, `:758-772` `pilot_get_reading`; `corridor_lifeline/pilot_data.py:445-448` lookup + tenant guard | `tests/test_backend_contract.py:567`; `tests/test_auth_hardening.py:411`; `tests/test_pilot_http.py:648` |
| 9 | `GET /api/pilot/sites/{site_id}/runway` | `:2039-2174` (op `:2040`) | `:69` | `corridor_lifeline/mining_server.py:1173-1181`, `:774-803` `pilot_runway`; `corridor_lifeline/pilot_options.py:67-100` strict query bounds + `:251-697` options; `corridor_lifeline/fuel_ingestion.py:213-299` runway | `tests/test_backend_contract.py:241,567`; `tests/test_pilot_options.py:480,530,573`; `tests/test_pilot_options_openapi_contract.py:170,252`; `tests/test_pilot_options_param_boundaries.py:122,183,244`; `tests/test_pilot_delivery_runway.py:129,172,214,259`; `tests/test_pilot_openapi_contract_consistency.py:207,295` |
| 10 | `GET /api/pilot/sites/{site_id}/export.csv` | `:1858-1923` (op `:1859`) | `:70` | `corridor_lifeline/mining_server.py:1182-1186`, `:805-827` `pilot_export`; `corridor_lifeline/pilot_data.py:475-485`; `corridor_lifeline/fuel_ingestion.py:365-403` export | `tests/test_backend_contract.py:241`; `tests/test_pilot_http.py:532`; `tests/test_pilot_tenant_export_isolation.py:220,295,318`; `tests/test_pilot_export_completeness.py:170` |
| 11 | `GET /api/pilot/export.csv` | `:1225-1279` (op `:1226`) | `:71` | `corridor_lifeline/mining_server.py:1160-1165`, `:805-827` `pilot_export`; `corridor_lifeline/pilot_data.py:475-485`; `corridor_lifeline/fuel_ingestion.py:365-403` | `tests/test_backend_contract.py:241`; `tests/test_pilot_http.py:532`; `tests/test_pilot_export_completeness.py:170`; `tests/test_pilot_tenant_export_isolation.py:220,318`; `tests/test_pilot_export_roundtrip_isolation.py:226` |
| 12 | `GET /api/pilot/audit` | `:1113-1193` (op `:1114`) | `:72` (omits later pagination/auth-entries details) | `corridor_lifeline/mining_server.py:1147-1159`, `:844-848` `pilot_audit`; `corridor_lifeline/pilot_data.py:502-515`; `corridor_lifeline/tenant_auth.py:557-566` | `tests/test_backend_contract.py:241,567`; `tests/test_pilot_http.py:532`; `tests/test_a45_pilot_pagination.py:151,193,222,259`; `tests/test_pilot_audit_export_isolation.py:227,400`; `tests/test_pilot_audit_immutability.py:248,519` |
| 13 | `DELETE /api/pilot/sites/{site_id}/readings` | `:1924-2038` (op `:1925`) | `:73` | `corridor_lifeline/mining_server.py:1573-1646` exact confirm/auth/tenant/transaction/rollback, `:829-842` `pilot_delete_site_readings`; `corridor_lifeline/pilot_data.py:408-443` | `tests/test_backend_contract.py:369,802,823`; `tests/test_pilot_http.py:927,985,1034,1100`; `tests/test_pilot_tenant_deletion_cascade.py:214,536`; `tests/test_pilot_site_recreation_after_deletion.py:225,453`; `tests/test_pilot_readings_deletion_proof.py:27` |
| 14 | `GET /api/pilot/csrf` | `:1194-1224` (op `:1195`) | **missing explicit row** in `:55-73` table (doc drift; only general CSRF prose `:55-58,87`) | `corridor_lifeline/mining_server.py:1254-1262` public Host-validated JSON bootstrap + peer read limit; same token as `/pilot` meta; no session/CSRF required | `tests/test_a50_csrf_bootstrap.py:105,156,196,251,299,320`; `tests/test_pilot_openapi_route_inventory.py:146,220`; `tests/test_pilot_openapi_schema_completeness.py:58,79,100`; `tests/test_pilot_openapi_contract_consistency.py:229,301`; `tests/test_cli_openapi_coverage.py:273`; `tests/test_pilot_read_rate_limit_honesty.py:190` |
| 15 | `GET /api/health` (supporting public) | `:1082-1112` (op `:1083`) | `:22,35` (general public/health mention; not route table) | `corridor_lifeline/mining_server.py:1205-1206` exact liveness body | `tests/test_backend_contract.py:182,924`; `tests/test_pilot_only_gating.py:244`; `tests/test_pilot_http_error_contract.py:150` |
| 16 | `GET /api/ready` (supporting public) | `:2175-2244` (op `:2176`) | **absent** from wiring route reference (doc drift) | `corridor_lifeline/mining_server.py:1207-1209` `readiness_status`; `:30-31` request limits; `README`/A14 operability tests | `tests/test_backend_contract.py:924`; `tests/test_pilot_only_gating.py:244`; `tests/test_a14_server_operability.py` |

### Cross-route contract/OpenAPI/CLI guards

- `tests/test_backend_contract.py:951` asserts `docs/api/pilot-openapi.json`
  covers exactly the 13 pilot path-methods plus health/ready, valid OpenAPI 3.1
  JSON; `:987` pins unsupported-method JSON 501 envelopes; `:522` mutating
  Host/Origin/CSRF matrix; `:862` oversized body contract; `:897` unknown
  routes/wrong methods.
- `tests/test_pilot_openapi_route_inventory.py:134` (Handler AST literals/
  verbs equal documented operations; delete only `/api/pilot/sites/{site_id}/
  readings`) and `:208` (live per-route auth/CSRF security parity).
- `tests/test_pilot_openapi_schema_completeness.py:180` (operations equal server
  routes/methods), `:195` (summaries/tags/parameters), `:221`
  (request/response schemas), `:263` (components/refs), `:286` (error envelope
  schemas), `:320` (security requirements match real route checks).
- `tests/test_pilot_openapi_contract_consistency.py:207,295` exercise every
  documented valid operation response and invalid request/error schema with no
  leak against live loopback responses.
- `tests/test_cli_openapi_coverage.py:206,227,251,273,296,314` prove OpenAPI
  shape, every CLI command maps to documented operations, CLI path literals are
  documented/justified, primary CSRF bootstrap is the documented public
  `/api/pilot/csrf` with no auth, and local-only modes do no network.
- `tests/test_pilot_http_error_contract.py:150,180,219,264` prove generic
  unknown-pilot-path 401/404, unsupported-method 501, oversized request error
  and cross-tenant error bodies no foreign/secret leak; `tests/test_pilot_json_
  request_guards.py:183,227,268` prove malformed/wrong-content-type/non-object/
  oversized JSON generic bounded errors with no side effects.
- `tests/test_pilot_only_gating.py:193,216,244,316,331,338` prove pilot-only
  blocked legacy surfaces 404 vs allowed `/api/health`/`/api/pilot/*`, cookie
  separation and separate shared demo flows; `tests/test_auth_hardening.py:251,
  289,411,557` prove session expiry across every pilot route, logout
  revocation, cross-tenant denial and non-leaking errors.

## P0 contract gap map + honest status

| Gap / item | Current status at verified tree | Evidence / why not closed by local contract proofs |
|---|---|---|
| **API-contract code P0 endpoint/shape/schema gaps** | **NONE / empty list** — all 15 paths /16 OpenAPI operations implemented + documented + tested; no invented endpoint; no production/test fix by A215 | `docs/api/pilot-openapi.json` current 15 paths/16 ops; `backend-commercial-readiness.md:17-30` A198 P0 refresh; route/cross-guard tests above; local loopback synthetic only |
| **P0-1 Deployment / TLS / live `ATLASIQ_PILOT_ONLY`** | **OPEN / NOT VERIFIED** — no production deploy/DNS/TLS/flag observation; founder G02-G04 untouched | `backend-commercial-readiness.md:283`; `founder-gates.md:30-32`; local pilot-only gating tests (`tests/test_pilot_only_gating.py:193-338`) prove loopback config only; `docs/pilot-deployment-checklist.md` is checklist, not live evidence |
| **P0-2 Encrypted offsite backup + tested production restore** | **OPEN for real data** — local synthetic helper/proofs only, `encrypted:false`, no schedule/offsite keys/RPO/RTO/cloud restore; founder G09 | `backend-commercial-readiness.md:284`; `founder-gates.md:37`; local proofs `tests/test_a14_pilot_backup.py:44,151`, `tests/test_pilot_backup_restore_integrity.py:151,263`, `tests/test_pilot_backup_restore_proof.py:163,393`, `tests/test_pilot_backup_negative.py:71,96`; `corridor_lifeline/pilot_backup.py:95,193` |
| **P0-3 Data lifecycle / retention / privacy / closure** | **OPEN policy + tooling gaps** — per-user A43 reset/disable/enable and per-site reading deletion exist; no bulk/tenant/account closure, audit redaction/purge, retention job, encryption-at-rest, residency/processor/legal decision; prior audit snapshots/auth/backups remain; founder G12 | `backend-commercial-readiness.md:285`; `founder-gates.md:40`; `docs/agent-team/pilot-data-lifecycle-offboarding.md:52-88`; local proofs `tests/test_pilot_tenant_deletion_cascade.py:214,536`, `tests/test_pilot_audit_export_isolation.py:227,400`, `tests/test_pilot_audit_immutability.py:248,519` do not invent policy/erasure |
| **P0-4 Production release security / ops evidence** | **OPEN for production** — local hardening exists (readiness `/api/ready` contract `tests/test_backend_contract.py:924`, log/header error tests, A23/A24/A26/A27/A28/A46 local evidence), but live alerts/on-call/log shipping, hosted/TLS/flag verification, independent production security acceptance and A2 Codex report remain absent; founder G10/G16 | `backend-commercial-readiness.md:17-30,286` (A198 supersedes stale historical P1 snapshot); `founder-gates.md:38,44`; local contract/error tests above are synthetic loopback only, not live release acceptance |

### Historical P1 snapshot note (not P0, intentionally not re-scored here)

`docs/agent-team/backend-commercial-readiness.md:288-307` retains the A15/A28
P1 table; several rows are historical snapshots (for example A45/A83 pagination
and A50 JSON CSRF bootstrap have since landed, and A141/A147/A152 added rate
limits; exact current P1 truth belongs to those lane DONE entries). Role
enforcement (P1-4/P1-6 lineage; `docs/pilot-api-wiring.md:109` — both roles get
same tenant-scoped access) remains an open founder/product policy decision and
is not invented here. No P0 contract endpoint gap is hidden by these notes.

## Honest limits

- A215 is a **docs-only evidence map**: no production fix, no test added or
  run; verified baseline is Tendai suite **1021 tests OK, skipped=1 at
  `00b1667`** with code/test/API tree unchanged since (`git diff --name-only
  00b1667..origin/main` shows docs/comms/board changes only). `git diff --check`
  clean.
- All contract proofs are local synthetic temp-SQLite/loopback tests, not hosted
  deployment/TLS/proxy/real-data proof. OpenAPI is hand-maintained and checked
  against routes/tests locally; no independent production security/legal
  acceptance is claimed. Documentation references in `docs/pilot-api-wiring.md`
  have drift noted above and should be refreshed separately without changing the
  validated contract.
- No frontend/UI/styles/templates or other active lanes' files/rows or upstream
  DONE entries were touched; no email sending or buyer contact of any kind
  (outreach paused by Jaydeane 2026-12-21 02:08 AWST), no deployment/DNS/secrets/
  spend/signups/provider calls/package installs. Honest claims only, no invented
  customers/licences/prices; **NOT YET READY FOR PILOTS** retained.
