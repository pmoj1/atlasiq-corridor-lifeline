# Pilot API contract P0 gap audit (A467)

**Assignment:** A467 — Tendai chief-of-staff assignment, PILOT-GATE work (not
another registry). **Scope:** BACKEND/DOCS/TESTS ONLY; added ONLY
`docs/agent-team/pilot-contract-p0-gaps.md` and
`tests/test_pilot_contract_p0_gaps.py`, plus required AGENT-COMMS/TASK-BOARD
paperwork. **No production module, `mining_server.py` route, or OpenAPI change**
was made by A467. Frontend/UI/styles/templates remain parked for Codex and
untouched.

- **Claim:** `f7aa7d013581a58a2c35ff77c7306d9c4d28b409` (own board row 467 after
  concurrent A465/A466/A468 row collisions; never reused).
- **Audit snapshot:** `origin/main` at `8b83ae4ae19979117f0c04a12da717b4008b0e2f`
  plus the A467 audit/test work tree.
- **Tendai-verified baseline cited honestly:** **2221 tests OK skipped=1 at
  `08de460`** (Tendai re-verifies the merged tree; A467 does not rerun the long
  full suite and invents no coverage). Focused A467 test run is recorded in the
  A467 DONE entry.
- **Verdict: P0 gaps: NONE (0).** Under the three P0 categories below, the
  current pilot API contract has 0 open P0 gaps. This is a synthetic/local
  static contract audit, not hosted/production/security/legal acceptance.
  **NOT YET READY FOR PILOTS** retained.

## Scope and P0 definitions

This audit compares the **actual implemented HTTP operations** in
`corridor_lifeline/mining_server.py` (`Handler._handle_get`, `pilot_get`,
`Handler._handle_post`, `Handler.do_DELETE`) against the published contract in
`docs/api/pilot-openapi.json`. The OpenAPI contract covers 26 `/api/pilot/*`
paths/29 operations plus the two supporting Host-validated public probes
`GET /api/health` and `GET /api/ready` (28 paths / 31 operations total).

P0 categories checked deterministically:

1. **Undocumented route** — an implemented app operation absent from OpenAPI;
   also checked the inverse **documented-only/phantom route** (documented in
   OpenAPI but not implemented).
2. **Missing auth declaration** — a documented operation missing a valid
   OpenAPI `security` declaration or not matching actual handler/gateway auth
   behavior (public no-auth, CSRF-only login/logout, cookie-only pilot GET, or
   cookie+CSRF pilot POST/DELETE).
3. **Missing error shape** — a documented error response (status >= 400)
   lacking a resolvable JSON schema or lacking the required `error` +
   `request_id` envelope fields; `/api/ready` 503 is the one explicitly
   documented `Ready` exception (carries `request_id` property, no `error` key,
   matching live behavior). Every operation must also document at least one
   error response.

Out-of-scope/non-P0 surfaces are excluded explicitly: legacy demo typed APIs
(`/api/mining/*`, `/api/v1/*`), UI HTML/assets (`/`, `/mining`, `/pilot`,
`/assets/*`), unsupported HTTP method handling, and modules that are not wired
into server routes. They are not `/api/pilot/*` contract operations.

## Inventory counts (deterministic)

- App implemented operations: **31 operations / 28 paths** (29 pilot operations
  over 26 pilot paths + 2 public probes).
- OpenAPI documented operations: **31 operations / 28 paths** (29 pilot
  operations over 26 pilot paths + 2 public probes).
- Inventory route set digest (sorted `METHOD path` lines, UTF-8, trailing
  newline): `9446831d6f948d01239de415b792a50d345cb34058177d56a21edf6ea1d43076`.
- Undocumented routes: **0**. Documented-only/phantom routes: **0**.
- The 31-operation canonical list is in the `inventory_operations` array in the
  audit-facts JSON block below; the test recomputes it from the Handler AST and
  compares the digest/list and all counts with this document.

## Authentication declaration audit

- **31/31 documented operations** have an explicit `security` array using only
  declared schemes (`cookieAuth`, `csrfHeader`).
- Security categories: **3 public/no-auth** (`GET /api/health`, `GET /api/ready`,
  `GET /api/pilot/csrf`), **2 CSRF-only** (`POST /api/pilot/login`,
  `POST /api/pilot/logout`), **16 cookie-only pilot GETs**, **10 cookie+CSRF
  mutations** (`POST` pilot writes and site-reading `DELETE`). All 31 match the
  actual gateway/handler requirements; **0 missing declarations, 0 mismatches**.
- **6 admin-only operations** are documented in their summaries as `Admin-only`
  and in their 403 response descriptions: `GET /api/pilot/invites`,
  `POST /api/pilot/invites`, `POST /api/pilot/invites/{invite_id}/resend`,
  `POST /api/pilot/invites/{invite_id}/revoke`,
  `POST /api/pilot/password-resets`,
  `POST /api/pilot/password-resets/consume`. Live member-403/admin-success
  behavior is covered by `tests/test_pilot_invite_reset_routes.py` (A448).
- Existing live auth/CSRF route parity is also guarded by
  `tests/test_pilot_openapi_route_inventory.py` and
  `tests/test_pilot_openapi_schema_completeness.py`.

## Error shape audit

- **129 documented error responses across all 31 operations** (31/31 operations
  have at least one documented error response); **0 missing error shapes**, all
  error responses declare `application/json` content with a locally resolvable
  schema.
- Error envelope schema counts: `Error` 123, `FeedbackValidationError` 2,
  `ReadingValidationError` 1, `CsvValidationError` 1,
  `DeleteConfirmationError` 1, and the single documented `/api/ready` 503
  `Ready` exception 1. Every non-exception error envelope requires both
  `error` and `request_id`; the ready exception documents `request_id` and no
  `error` key, matching live behavior.
- Live valid/invalid response and error-envelope behavior remains covered by
  `tests/test_pilot_openapi_contract_consistency.py` and
  `tests/test_pilot_http_error_contract.py`; the Handler reply path adds
  `request_id` to JSON error dictionaries and uses fixed secret-free messages.

## P0 gap table

| Severity | Category | Operation | Evidence |
|---|---|---|---|
| P0 | Undocumented route | — | None found (0/31); all 31 implemented app operations are documented in OpenAPI |
| P0 | Documented-only/phantom route | — | None found (0/31); all 31 documented operations exist in the Handler route inventory |
| P0 | Missing auth declaration | — | None found (0/31); 31/31 explicit security arrays match actual gateway/handler auth behavior (0 missing, 0 mismatches) |
| P0 | Missing error shape | — | None found (0/129); every documented error response has a JSON schema with required error+request_id envelope (documented `/api/ready` 503 Ready exception) |

**P0 gaps: NONE (0).** No P0 gap entry is open at this audit snapshot. If a
future route, auth mismatch or error-shape omission appears, the A467 test fails
until this document and its audit-facts JSON are updated with the computed gap
entry and severity.

### Non-P0 observations (not counted as P0 gaps; no edits made)

- Historical docs `docs/agent-team/api-contract-evidence.md` and
  `docs/agent-team/backend-commercial-readiness.md` retain their earlier
  A198/A215 snapshot counts (15 paths / 16 operations); they are historical and
  untouched by A467. Current authoritative inventory is this audit, the OpenAPI
  file and the route/contract tests.
- Admin-only role constraints are human-readable in operation summaries and 403
  response descriptions (OpenAPI security schemes model authentication, not
  roles); this is a P2 documentation-machine-readability note, not a missing
  auth declaration.
- Request-parameter documentation drift exists outside the three P0 categories:
  the server reads optional `integrity`/`verify` on `GET /api/pilot/audit` and
  optional `export_request_id` on the two CSV export GET routes, while those
  query parameters are not declared in the OpenAPI parameter lists (P2 note;
  no OpenAPI edit in A467 scope).

## Evidence and limits

- Existing authoritative guards composed/reused without production edits:
  `tests/test_pilot_openapi_route_inventory.py` (AST inventory + live auth),
  `tests/test_pilot_openapi_schema_completeness.py` (schema/security/error
  completeness), `tests/test_pilot_openapi_contract_consistency.py` (live
  documented success/error schemas), `tests/test_pilot_http_error_contract.py`
  (generic error envelope/no-leak), `tests/test_pilot_invite_reset_routes.py`
  (A448 admin-only route behavior), and `tests/test_pilot_openapi_schema_completeness.py`.
- New deterministic guard: `tests/test_pilot_contract_p0_gaps.py` (3 tests,
  stdlib-only, no network/temp DB): recomputes the Handler route inventory,
  expected auth requirements, error envelope shapes, admin-annotated routes,
  digest and P0 gap lists, and asserts equality with the embedded audit-facts
  JSON/logic in this document.
- Honest limits: this is a static contract inventory audit of local synthetic
  code/OpenAPI, not a hosted/TLS/production/real-data proof, security audit,
  legal/compliance certification, or runtime fuzz of every failure status.
  Supporting errors beyond the three P0 categories (rate-limit/storage/gateway
  status coverage across every legacy operation) are not claimed as exhaustive
  here. No frontend/UI/styles/templates, no deployment/DNS/secrets/spending/
  signups/package installs/provider calls, no email/buyer contact (outreach
  PAUSED since Jaydeane 2026-12-21 02:08 AWST), no invented customers/
  licences/prices; **NOT YET READY FOR PILOTS** retained.

## Deterministic audit facts

<!-- A467-AUDIT-FACTS -->
```json
{
  "schema": "atlasiq-pilot-contract-p0-audit-v1",
  "app_paths": 28,
  "app_operations": 31,
  "pilot_paths": 26,
  "pilot_operations": 29,
  "documented_paths": 28,
  "documented_operations": 31,
  "documented_pilot_paths": 26,
  "documented_pilot_operations": 29,
  "inventory_sha256": "9446831d6f948d01239de415b792a50d345cb34058177d56a21edf6ea1d43076",
  "inventory_operations": [
    "DELETE /api/pilot/sites/{site_id}/readings",
    "GET /api/health",
    "GET /api/pilot/agents",
    "GET /api/pilot/audit",
    "GET /api/pilot/corridors",
    "GET /api/pilot/csrf",
    "GET /api/pilot/export.csv",
    "GET /api/pilot/feedback",
    "GET /api/pilot/feedback/summary",
    "GET /api/pilot/hazards",
    "GET /api/pilot/invites",
    "GET /api/pilot/operator-summary",
    "GET /api/pilot/readings",
    "GET /api/pilot/readings/{reading_id}",
    "GET /api/pilot/session",
    "GET /api/pilot/sites",
    "GET /api/pilot/sites/{site_id}/export.csv",
    "GET /api/pilot/sites/{site_id}/runway",
    "GET /api/pilot/weather",
    "GET /api/ready",
    "POST /api/pilot/feedback",
    "POST /api/pilot/feedback/status",
    "POST /api/pilot/invites",
    "POST /api/pilot/invites/{invite_id}/resend",
    "POST /api/pilot/invites/{invite_id}/revoke",
    "POST /api/pilot/login",
    "POST /api/pilot/logout",
    "POST /api/pilot/password-resets",
    "POST /api/pilot/password-resets/consume",
    "POST /api/pilot/readings",
    "POST /api/pilot/readings/import"
  ],
  "undocumented_routes": [],
  "documented_only_routes": [],
  "missing_auth_declarations": [],
  "auth_declaration_mismatches": [],
  "security_category_counts": {
    "cookie_and_csrf": 10,
    "cookie_only": 16,
    "csrf_only": 2,
    "other": 0,
    "public_no_auth": 3
  },
  "admin_only_operations": [
    "GET /api/pilot/invites",
    "POST /api/pilot/invites",
    "POST /api/pilot/invites/{invite_id}/resend",
    "POST /api/pilot/invites/{invite_id}/revoke",
    "POST /api/pilot/password-resets",
    "POST /api/pilot/password-resets/consume"
  ],
  "error_response_count": 129,
  "operations_with_error_responses": 31,
  "error_envelope_counts": {
    "CsvValidationError": 1,
    "DeleteConfirmationError": 1,
    "Error": 123,
    "FeedbackValidationError": 2,
    "ReadingValidationError": 1,
    "Ready": 1
  },
  "missing_error_shapes": [],
  "p0_gap_ids": []
}
```
<!-- /A467-AUDIT-FACTS -->
