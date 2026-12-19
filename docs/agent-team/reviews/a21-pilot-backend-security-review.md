# A21 — Independent adversarial review of the pilot backend

**Date:** 19 December 2026 (AWST)
**Reviewer/lane:** OpenCode A21 (backend only; independent adversarial review replacing
the absent A2 Codex report noted in [founder-gates.md](../founder-gates.md) G07/G16).
**Reviewed tree:** `origin/main` claim commit `168593d1c9f5f86737430c2ae05858de4738c79f`
(including A13 data/runway hardening `2f8b45f`). A15's post-claim wording-only
change `684a100` touched one pilot error message after review; line references
are aligned to the merged tree and that message does not change any finding.
**Scope:** `corridor_lifeline/tenant_auth.py`, `pilot_data.py`, `pilot_admin.py`,
`fuel_ingestion.py`, the `/api/pilot/*` handlers, pilot-only gating, and
security headers/error logging in `mining_server.py` and `cloud_server.py`.
**Method:** source-level adversarial review, existing security-related test suites
(recorded below), and disposable local synthetic probes against a loopback
`MiningService` with temporary data directories. No code, frontend/UI/styles/
templates, or active-lane files were edited. No secrets, credentials, PII,
customer data, external provider calls, deployment, DNS, spend or sign-up were used.
**Status:** solo prototype review, not a penetration test, production security
acceptance or compliance certification.

## Verdict

**No P0 finding established** in the reviewed source under the local threat model.
I found **1 P1** privacy/logging defect and **9 P2** hardening/robustness findings.
Authentication, session lifecycle, tenant isolation, CSRF/Host/Origin protections
and CSV/runway bounds are substantially sound and independently corroborated by
local probes/existing tests. Production deployment, TLS/proxy behavior, the live
`ATLASIQ_PILOT_ONLY` value, Render log retention, backup/restore and hosted load
were **not** verified by this lane and remain founder/operator gates.

## Findings (ranked)

### P1-1 — Structured error logs echo customer site/reading IDs for unrecognised pilot paths

- **References:** [mining_server.py](../../../corridor_lifeline/mining_server.py):45-63
  (`route_for_log`), :568-578 (`log_structured_error`), :590-605 (`reply`),
  :690-742 (`pilot_get`), :802-810, :879-917.
- **What happens:** `route_for_log` normalises only exact recognised shapes
  (`/api/pilot/readings/import`, single-segment `/api/pilot/readings/<id>`,
  `/api/pilot/sites/<site>/{runway,export.csv,readings}`, workflow execution
  template). Every other path falls back to `return path[:160]`, so any unexpected
  sub-path logs the raw caller-supplied path. Locally observed structured log records:
  - `GET /api/pilot/sites/site-secret-42/unknown` → log
    `route: "/api/pilot/sites/site-secret-42/unknown"`;
  - `GET /api/pilot/sites/site-secret-42/runway/extra` → same raw site ID in log;
  - `GET /api/pilot/readings/rd_7af93579a2025417c13104a4/extra` → raw reading ID in log.
  This path is evaluated regardless of authentication, so an unauthenticated request
  to a malformed `/api/pilot/...` path also writes the caller-supplied path into
  the structured error log (status 401/404). It violates the stated logging control
  (“no dynamic IDs/customer data”) in the A8/A12 docs and can put sensitive site or
  reading identifiers into host logs.
- **Impact:** privacy/log-integrity leakage to anyone with log access (host logs,
  operators, support tooling), not an authentication or tenant-data response bypass.
  An attacker can also pollute logs with arbitrary path text (JSON-escaped, length
  capped at 160).
- **Proposed fix lane:** bounded “pilot log-route redaction” lane in
  `mining_server.py` + tests: normalise every `/api/pilot/` path to fixed templates
  (replace any dynamic site/reading segment, or return `/api/pilot/{unmatched}` for
  unknown shapes); never emit arbitrary path fallbacks for `/api/pilot/`; add tests
  for unknown subpaths, extra slashes, unauth and auth, GET/POST/DELETE and
  protocol errors.

### P2-1 — Pilot-only gate is order/status inconsistent for DELETE, path variants and unsupported methods

- **References:** [mining_server.py](../../../corridor_lifeline/mining_server.py):329-341
  (`pilot_only_blocked`), :750-763 (`_handle_get`), :879-892 (`_handle_post`),
  :1052-1063 (`do_DELETE`), :580-588 (`send_error`).
- **What happens (local pilot-only probe):**
  - `DELETE /office/` with no `Origin`/CSRF returns **403** because `do_DELETE`
    performs Host/Origin/CSRF checks *before* `pilot_only_blocked`; the same path
    with valid headers returns **404**. `_handle_post` checks the gate before
    Origin/CSRF, so GET/POST documented blocked paths are 404.
  - Path variants not matched by exact/template logic return non-404 statuses:
    `GET /api/login/` → 401, `GET /pilot/extra` → 401,
    `GET /%6f%66%66%69%63%65/` → 401, `PUT /office/` → 501,
    `PUT /api/v1/sites` → 501.
  - `GET /mining` → **200** (same `mining.html` shell as `/`, which is intentionally
    allowed by the checklist); legacy static assets such as `/assets/mining.js`
    return 200 in pilot-only mode while replay-specific assets are 404.
  No legacy data/API handler was reachable in these probes; documented blocked API
  prefixes with GET/POST returned uniform 404 even with shared/pilot cookies. The
  defect is inconsistent gate ordering/coverage and a status oracle, not a proven
  data bypass.
- **Proposed fix lane:** “pilot-only gate ordering” lane in `mining_server.py`:
  evaluate the pilot-only gate before Origin/CSRF for all methods (return the same
  404 shape for blocked paths regardless of headers), decide/document `/mining`,
  trailing-slash and percent-encoded variants, and either normalise or consistently
  404 unsupported-method variants; add tests for DELETE/OPTIONS/PUT and encoded/
  trailing-slash paths.

### P2-2 — Malformed HTTP request parse errors bypass structured error, security headers, request ID and log

- **References:** [mining_server.py](../../../corridor_lifeline/mining_server.py):580-588
  (`send_error`), :590-605 (`reply`), :568-578 (`log_structured_error`),
  :533-540 (`setup`/`handle_one_request`).
- **What happens:** A raw loopback socket request `BADREQUEST\r\n\r\n` returned the
  default Python `BaseHTTPRequestHandler` HTML error body (`<title>Error response</title>`)
  with **no** `Content-Security-Policy`/`X-Content-Type-Options`/`X-Request-ID`/
  JSON error body, and stderr contained **no** structured JSON error line. The
  `send_error` override calls `reply`, which reads `self.path` (line 591) before the
  request path is available on parse failure; the exception is swallowed and falls
  back to `super().send_error`.
- **Impact:** malformed protocol requests miss the documented uniform security
  headers/request-ID/error-log controls; low direct risk, but a gap in the A8
  claim that protocol errors use the same headers/ID/log.
- **Proposed fix lane:** harden `reply`/`send_error` to use
  `getattr(self, 'path', '')`, send the JSON error/security headers/request ID even
  when `send_error` runs before routing, and log one safe structured line; add a
  raw-socket test for malformed request line/bad version. Keep no stack/trace/
  credential content in fallback.

### P2-3 — Cloud/HTTPS mode still accepts loopback Host and Origin values

- **References:** [mining_server.py](../../../corridor_lifeline/mining_server.py):622-626
  (`valid_host`), :880-892 and :1050-1057 (origin sets),
  [cloud_server.py](../../../corridor_lifeline/cloud_server.py):132-135
  (`run_cloud` binds `0.0.0.0:port`).
- **What happens:** `valid_host` always includes `127.0.0.1:<port>` and
  `localhost:<port>`; POST/DELETE `origins` always include
  `http://127.0.0.1:<port>` and `http://localhost:<port>` even when an HTTPS
  `public_origin` is configured. Local probe with
  `public_origin='https://pilot.example.test'` accepted `Host: 127.0.0.1:<port>`
  and `Origin: http://127.0.0.1:<port>` (login `200`, Secure cookie issued;
  `/api/health` `200`). Under Render’s normal public proxy the external Host is
  the public origin, so this is **not** a proven remote bypass; it weakens
  defense-in-depth if the internal port is exposed, misrouted, or reachable via
  SSRF/local proxy.
- **Proposed fix lane:** when `public_origin` is set, restrict `valid_host` and
  Origin checks to the exact public origin only (loopback names only when no
  public origin/local mode); add cloud-config tests that reject loopback Host/
  Origin under HTTPS public origin.

### P2-4 — CSV formula-injection defense misses Unicode format/BOM prefixes on `site_id`

- **References:** [fuel_ingestion.py](../../../corridor_lifeline/fuel_ingestion.py):114-119
  (`validate_reading` site_id check), :361-388 (`export_csv`/`_spreadsheet_safe`).
- **What happens:** ASCII formula prefixes (`=`, `+`, `-`, at-sign, leading
  apostrophe) are rejected by `validate_reading`; exports prefix cells whose
  `lstrip()` starts with formula characters or contain tab/CR/LF with `'`.
  Local probe showed `site_id` values `\ufeff=1+1` (BOM prefix) and
  `\u200b=1+1` (zero-width space) are accepted and exported verbatim without the
  apostrophe prefix. Whether Excel/LibreOffice evaluates such prefixed cells as
  formulas was **not** verified; this is a defense-in-depth gap, not a proven
  spreadsheet execution.
- **Proposed fix lane:** restrict/canonicalise `site_id` to a safe allowlist
  (or reject Unicode categories Cc/Cf and format chars), and make export escaping
  defensive for leading whitespace/format characters after Unicode normalisation;
  add synthetic unit tests for ASCII/Unicode payloads and round-trip export.

### P2-5 — Authenticated pilot writes/exports/404 reads have no quotas or rate limits; disk/audit growth can affect all tenants

- **References:** [mining_server.py](../../../corridor_lifeline/mining_server.py):392-440
  (manual add/CSV import), :452-460 (`pilot_get_reading` missing/foreign →
  `require_tenant`), :489-505 (export audit), :716-720,
  [tenant_auth.py](../../../corridor_lifeline/tenant_auth.py):230-242,
  [pilot_data.py](../../../corridor_lifeline/pilot_data.py):79-120, :122-136,
  :138-172; cloud 1 GB disk in [deploy/render/README.md](../../../deploy/render/README.md).
- **What happens:** A valid pilot account can repeat manual/500-row CSV uploads
  (bounded per request by 32 KB/1 MB and 500 rows, but no per-user/tenant quota or
  rate limit), repeat `GET /api/pilot/export.csv` (each appends an audit row), and
  request nonexistent/foreign reading IDs (each missing/foreign lookup calls
  `require_tenant(..., None/foreign)` and inserts an `auth_audit`
  `tenant_access_denied` row). All three stores live on the single service data
  directory/1 GB Render disk. There is no retention/pruning job yet. A compromised
  or careless pilot account can exhaust storage/audit tables and degrade the shared
  service for other tenants.
- **Proposed fix lane:** per-tenant/per-account request/row/export rate limits and
  storage quotas; separate “missing record” from “cross-tenant denial” audit
  handling (or bound/sample denied-audit rows); add retention/error propagation
  and synthetic tests. Coordinate resource policy with founder gates G09/G12/G14.

### P2-6 — Login limiter/lockout availability, proxy identity and PBKDF2 under the auth write lock

- **References:** [mining_server.py](../../../corridor_lifeline/mining_server.py):299-305
  (`limited` fixed window in process memory), :950-952 (`('pilot-login',
  self.client_address[0])`, 20/min), [tenant_auth.py](../../../corridor_lifeline/tenant_auth.py):164-197
  (`authenticate`: `BEGIN IMMEDIATE` + RLock held through PBKDF2 600k and lockout
  update; 5 failures/900s).
- **What happens:** Behind a TLS-terminating Render proxy the socket peer address
  is the proxy; all clients can share one limiter bucket, so 20 login requests
  per minute from one source can 429 every pilot login for the window. The limiter
  is in-process/memory and resets on restart. Account lockout is per-account and
  intentionally 5 failures/15 min, which also gives a targeted account-DoS tradeoff.
  `authenticate` holds the store RLock and an SQLite `BEGIN IMMEDIATE` transaction
  while running PBKDF2, so concurrent login attempts can serialize auth/session
  resolution and writes for the hash duration. No credential/login bypass was found.
- **Proposed fix lane:** deployment-aware client-IP policy (explicit trusted proxy
  handling without blindly trusting `X-Forwarded-For`) or per-account + per-IP
  hybrid limits that do not share one global bucket; avoid holding the auth DB
  write lock across PBKDF2 (verify before write transaction where safe); document
  caps/DoS tradeoffs and test with simulated proxy/restart scenarios.

### P2-7 — Local private DB directories are not forced to 0700 and files are chmod'd after connect

- **References:** [tenant_auth.py](../../../corridor_lifeline/tenant_auth.py):102-105,
  [pilot_data.py](../../../corridor_lifeline/pilot_data.py):43-49,
  [pilot_admin.py](../../../corridor_lifeline/pilot_admin.py):21-24,
  [mining_server.py](../../../corridor_lifeline/mining_server.py):81-88,
  [cloud_server.py](../../../corridor_lifeline/cloud_server.py):76-99.
- **What happens:** `auth.sqlite3` and `pilot.sqlite3` are chmod `0600` *after*
  `sqlite3.connect` creates them; parent directories are created with default
  umask (`pilot_admin`/default local `output/mining` observed `0755` under umask
  022). SQLite rollback journals inherit the DB file mode in a local probe
  (`0600` while DB is `0600`), and cloud `prepare_data_directory` correctly sets
  `0700` + `umask 077`; but the local creation-time window and directory listing
  permissions are weaker. Legacy `mining.sqlite3` (synthetic demo) remains
  umask-default.
- **Proposed fix lane:** pre-create private DB files with `0600` (or set
  `umask(0o077)` around connection creation) and force private data directories to
  `0700` in `pilot_admin`/`PilotStore`/`TenantAuthStore`; add tests under umask
  `022`/`000` checking files, directories, journals/sidecars and symlink refusal.

### P2-8 — Audit trail gaps: not tamper-evident, rejected writes not recorded, deleted snapshots retained, no retention

- **References:** [tenant_auth.py](../../../corridor_lifeline/tenant_auth.py):126-129,
  [pilot_data.py](../../../corridor_lifeline/pilot_data.py):79-120, :122-136,
  :138-172, [mining_server.py](../../../corridor_lifeline/mining_server.py):392-440,
  :489-514.
- **What happens:** Accepted reads are audited (manual/CSV per row, exports,
  deletion with transaction), and auth creates/failures/revocations/tenant denials
  are recorded; audit rows are plain mutable SQLite rows (append-only by
  convention, no hash chain/signature/external immutability), rejected validation/
  CSV import attempts are not audited, `DELETE` leaves prior `pilot_audit` rows
  with deleted reading snapshots visible via `/api/pilot/audit` (already
  documented), and there is no retention/redaction job or bulk offboarding. Reading
  audit pages is not itself audited. These are documented operational/design
  limitations, not a cross-tenant leak found here.
- **Proposed fix lane:** define audit requirements with founder gates G12/G16
  (retention/redaction, rejected-import audit with bounded non-sensitive detail);
  optionally add hash-chain/tamper-evident export or external log destination;
  tests for rejection audit behavior and redaction; keep prior-snapshot disclosure.
  No silent deletion/retention changes.

### P2-9 — Cookie hardening residual: no `__Host-` prefix and duplicate same-name cookies resolve last-wins

- **References:** [mining_server.py](../../../corridor_lifeline/mining_server.py):29-32,
  :343-355, :646-648.
- **What happens:** Cookie flags are sound (`HttpOnly; SameSite=Strict; Path=/;
  Max-Age=43200`, `Secure` only under HTTPS public origin, no `Domain`), but the
  name has no `__Host-` prefix. `SimpleCookie` resolves duplicate
  `atlasiq_pilot_session` values last-wins in a local probe; a sibling subdomain
  controlling a Domain cookie could cause session-confusion/DoS or shadowing
  behavior (requires attacker control of a sibling host/cookie injection, not a
  token forgery; no auth bypass found). Renaming to `__Host-atlasiq_pilot_session`
  is a cookie-contract/frontend change and is flagged here, not applied.
- **Proposed fix lane:** if deployment host/domain policy permits, migrate to a
  `__Host-` cookie name with coordinated frontend/CLI auth handling (flag UI need
  for Codex/UI lane; do not change UI in backend lane), reject duplicate/ambiguous
  same-name cookies, and add tests for duplicate/malformed Cookie headers.

## What I checked and found sound

- **Session generation/fixation/expiry/revocation:** login always creates a new
  256-bit `secrets.token_urlsafe(32)` token; it does not accept a caller-chosen
  session; server stores only SHA-256 token hash; 12 h expiry is enforced on every
  pilot GET/POST/DELETE; logout revokes only the presented token and clears the
  cookie; other sessions remain valid by design; invalid/expired/shared cookies
  get the same generic 401. No session fixation or token-in-URL/body leak found.
- **Cookie flags:** HttpOnly, SameSite=Strict, Path=/, Max-Age=43200, no Domain;
  Secure added for HTTPS public origin on login and logout clearing (local HTTP
  intentionally lacks Secure). Cookie is root-scoped so legacy routes fail closed
  when a pilot cookie is present (`has_pilot_cookie` presence check).
- **Password/auth handling:** PBKDF2-HMAC-SHA256 default 600,000 iterations,
  16-byte random salts, constant-time verification, dummy hash for unknown/locked
  accounts, min 12 chars/max 4096 bytes, generic HTTP login failures/lockout
  responses (no email enumeration in response body); hidden prompt in
  `pilot_admin` (no password printed/stored raw); no default credentials.
- **Tenant isolation:** every `/api/pilot/*` route derives tenant from session and
  calls `require_tenant` before data operations; SQL is parameterised; list/sites/
  runway/export/audit/delete filter by tenant; reading lookup by ID checks tenant
  and returns identical 404 for missing/foreign; DELETE requires exact URL site
  confirmation, uses one transaction with audit and rollback, and never deletes a
  foreign tenant; local probes and existing tests found no cross-tenant response.
- **Host/Origin/CSRF/gateway:** Host allowlist rejects unknown hosts; POST/DELETE
  require exact same-origin Origin and per-process `X-AtlasIQ-Token` (including
  login/logout/import/delete); pilot cookie cannot authorize legacy routes and
  shared cookie cannot authorize pilot routes in both modes; JSON/CSV bodies are
  bounded (32 KB JSON / 1 MB CSV), `Transfer-Encoding` rejected, duplicate JSON
  keys/non-finite values rejected; malformed/missing content types rejected;
  unsupported methods return JSON 501 via the handler (subject to P2-2/P2-1).
- **Pilot-only gating core:** strict literal `true`/`false` parsing with fail-closed
  invalid value handling in local and cloud entrypoints; documented blocked API
  prefixes (`/office*`, `/api/mining*`, `/api/v1*`, `/api/login`, replay surfaces,
  replay assets) return 404 GET/POST for shared/pilot/no cookies in tests/probes;
  `/api/health`, `/`, `/pilot`, pilot assets and `/api/pilot/*` stay usable; live
  Render value/behavior is **unknown/unverified** (founder gate G02).
- **Cloud config:** `load_config` validates HTTPS public origin (rejects loopback/
  private/test/localhost, credentials, non-443 ports, path/query/fragment), token
  length/charset, port range, strict flags, absolute data dir and requires model
  credentials only when auto-AI true; `prepare_data_directory` rejects symlinked
  ancestors, restricts root bootstrap to `/var/data/atlasiq`, drops to UID/GID
  10001, chmod 700 and umask 077; singleton lock uses O_NOFOLLOW/0600.
- **CSV/runway bounds and validation:** 1 MB file cap, 500 data-row cap, 4096-char
  field cap, UTF-8 only, header duplicate/missing/unknown rejection, strict CSV
  error handling, within-file duplicate rejection, timezone-required ISO
  timestamps, finite/non-negative numeric validation, atomic reject on row errors
  or storage failure, future-reading cutoff, unknown runway returns `None` rather
  than invented numbers; standard ASCII formula payloads blocked and export escapes
  controls/prefix characters; Content-Disposition filename sanitised. Unicode
  prefix gap is P2-4.
- **Response headers/error bodies:** normal 200/4xx/5xx and 501 responses carry
  `Cache-Control: no-store`, `X-Content-Type-Options: nosniff`,
  `Referrer-Policy: no-referrer`, `Permissions-Policy`, `X-Frame-Options`, CSP,
  `X-Request-ID`, and conditional HSTS only for HTTPS public origin; error JSON
  matches header request ID; structured logs contain only request_id/route/status/
  error_class for normal errors and no cookies/tokens/bodies/passwords/emails in
  tested routes. Malformed raw request and unrecognised-path gaps are P1-1/P2-2.
- **Storage/audit basics:** private pilot/auth DB files are 0600; password hashes
  and session token hashes are not plaintext; rollback journal mode inherited 0600
  in local probe; audit records actor from session never from uploaded CSV/manual
  fields; per-site deletion keeps audit and rolls back on audit failure.

## Could not verify / explicit limits

- **Production host, TLS and live deployment:** no deployment, DNS check, TLS
  probe, Render access, secret read or network call was performed. Live
  `ATLASIQ_PILOT_ONLY`, deployed commit, HTTP server/CDN/proxy header preservation,
  log shipping/retention and Render disk snapshot/backup are unknown/unverified.
- **Real browser behavior:** no browser run; duplicate-cookie ordering and
  `__Host-` migration behavior in real browsers not verified; actual Excel/
  LibreOffice formula evaluation of Unicode-prefixed cells not verified.
- **Scale/concurrency:** no multi-instance/multi-process contention, sustained
  load, disk-full behavior, callback/timeout under Render proxy, or backup/restore
  rehearsal was performed; local synthetic probes are single-process loopback.
- **Threat model limits:** local attacker with filesystem/DB access, OS compromise,
  malicious dependencies, side channels, third-party provider terms, external
  penetration test, compliance certification and customer data handling are out of
  scope/not certified. No real customer data touched.

## Verification commands and exact results

- **Existing security-related suites** (run against the reviewed tree using project
  Python; `fastapi` pre-imported because cold import of the external venv took
  ~11 s on this Mac and one existing `/api/v1/sites` test has a 5 s per-request
  timeout):
  ```sh
  PYTHONDONTWRITEBYTECODE=1 OPENAI_API_KEY='' OPENAI_MODEL='' \
  "/Volumes/Jay's SSD/Mac Files/codex-data/runtime-envs/atlasiq-platform/bin/python" - <<'PY'
  import fastapi, sys, unittest
  names = [
      'tests.test_auth_hardening', 'tests.test_pilot_http',
      'tests.test_pilot_http_wiring', 'tests.test_pilot_only_gating',
      'tests.test_security_headers_logging', 'tests.test_tenant_auth',
      'tests.test_fuel_ingestion', 'tests.test_ingestion_runway_integrity',
      'tests.test_cloud_server',
  ]
  result = unittest.TextTestRunner(verbosity=1).run(
      unittest.defaultTestLoader.loadTestsFromNames(names))
  print('TESTS_RUN', result.testsRun, 'FAILURES', len(result.failures),
        'ERRORS', len(result.errors), 'SKIPPED', len(result.skipped))
  sys.exit(0 if result.wasSuccessful() else 1)
  PY
  ```
  **Result: `TESTS_RUN 144 FAILURES 0 ERRORS 0 SKIPPED 0` (OK; 41.289 s).**
  A plain `python -m unittest ...` invocation of the same nine modules produced
  1 timeout error in existing `test_shared_login_flow_still_works_and_pilot_routes_stay_separate`
  at `/api/v1/sites` due to the cold FastAPI import exceeding its 5 s request
  timeout in this environment; with the dummy `fastapi` pre-import above all 144
  passed. Not counted as a security finding (environment import latency/test
  harness timeout).
- **Adversarial synthetic probes** (inline Python, disposable temp `MiningService`
  on loopback, no files committed; no external network): confirmed P1-1 raw site/
  reading IDs in structured log lines for unknown subpaths; P2-1 status matrix;
  P2-2 malformed raw 400 HTML/no headers/no stderr log; P2-3 HTTPS-origin service
  accepting loopback Host/Origin (login 200); P2-4 Unicode BOM/zero-width
  prefixed `site_id` accepted and exported; P2-7 directory 0755 versus DB/journal
  0600; P2-9 duplicate cookie last-wins behavior. All examples were synthetic.
- **Docs-only lane checks:** relative Markdown links in this report checked with a
  stdlib path checker; `git diff --check` clean; no email addresses, phone
  numbers, profile URLs, or secret-like patterns in this report.

## Handoff

- **Bianca:** triage findings into bounded follow-up lanes; P1-1 log redaction is
  the first priority before pilot logs are shipped/retained; P2 items can be
  scheduled with active-lane owners and founder gates noted in
  [founder-gates.md](../founder-gates.md).
- **Frontend/UI note:** P2-9 `__Host-` cookie migration requires a coordinated
  frontend/CLI cookie-name change; flagged for the Codex/UI lane, not edited here.
- **No code changes were made in A21.** This review does not clear production,
  real customer data, deployment or compliance.
