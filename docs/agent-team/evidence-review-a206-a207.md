# Independent evidence-citation review: A206 auth/tenancy map and A207 ingestion/runway map (A209)

**Reviewer:** OpenCode for A209, BACKEND/DOCS ONLY, 21 December 2026 (AWST).
**Review snapshot:** `origin/main` `e39956b1f0e0426afe1b76beb4fe071c7c279c76`
(claim `39d888622fab51d34b9ba4627cb43e51c7d5a9f8` is docs-only on top; no code/test/
scripts/API paths changed since `00b1667`).
**Targets reviewed:**

- **A206** `docs/agent-team/auth-tenancy-evidence.md` (DONE `4fbb2068eaba248cefc43935932a5991ca16a7e3`;
  map audit base `f73c3a92b8001fbbdd8ce029a8f8dce80f4245d0`).
- **A207** `docs/agent-team/ingestion-runway-evidence.md` (evidence map commit
  `c9011500d5bf5c321abe2c86bad4cd7e584e7c4e`; DONE `3e6ccee92577f8f59ae58472340aa0569fd4d3d3`).

All target DONE/map commits above, and all 6 full 40-hex SHAs in the A206 map
and 24 full 40-hex SHAs in the A207 map, resolve as commits and are ancestors of
`origin/main` at the review snapshot. **No upstream map, DONE entry, board row,
production code, test, frontend/UI or other lane file was edited by A209.**
This review is a static citation/evidence check only; it is not a security
review, test re-execution or hosted/production acceptance. **NOT YET READY FOR
PILOTS** remains the verdict.

## Method and coverage

- Read both maps in full and audited every cited repository file path against
  `origin/main` using `git cat-file -e`:
  - **A206 map:** **16/16 distinct cited paths exist** (resolved to their actual
    repository paths). Bare shorthand cells (written without the `corridor_lifeline/` prefix;
    resolved here as `corridor_lifeline/tenant_auth.py`,
    `corridor_lifeline/mining_server.py` and `corridor_lifeline/pilot_admin.py`)
    exist under `corridor_lifeline/`; no missing file.
  - **A207 map:** **41/41 distinct cited paths exist** including its relative
    `founder-gates.md` link (`docs/agent-team/founder-gates.md`) and
    `corridor_lifeline/engine.py`; no missing file.
  - Each map's cited paths are all present; no missing citation in either map
    (shared paths such as `corridor_lifeline/mining_server.py` are not double
    counted across the two totals).
- Bounds check of every `path:line` citation in both maps against
  `origin/main` line counts: A206 **33** path-line occurrences, A207 **77**
  path-line occurrences — **0 out-of-bounds references**. Bounds validity is
  separated below from content/staleness findings.
- **Sample size:** **27 file:line citations across 26 table rows (13 A206 rows
  + 14 A207 citations; row 26 combines two A207 citations)** independently
  opened at `origin/main` and checked against the claim they are cited to
  support; results table below (requirement was at least 20). Every path in the
  maps was checked for existence; in-bound line checks covered all occurrences;
  this sample additionally verifies semantic support.
- **Tests not run by A209 (docs-only):** A209 changed no code/tests/scripts/API
  paths. Recorded verified baseline from the assignment: Tendai suite **1021
  tests OK, skipped=1 at `00b1667`**, and `git diff --name-only 00b1667..origin/main`
  contains no `corridor_lifeline/`, `tests/`, `scripts/` or `docs/api/` changes —
  code/test tree unchanged since. Prior A206/A207 recorded runs (for example
  A207 `1021 tests 231.306s OK, 0 skips` with bundled Node on PATH) differ only
  in environment skip accounting, not in code/test-tree content.

## Sample of 26 file:line citations verified at `origin/main`

| # | Map / cited reference | Actual content at `origin/main` | Supports cited claim? / flag |
|---|---|---|---|
| 1 | A206 `docs/agent-team/pilot-readiness-gate-evidence.md:32` | **Blank line** at current origin/main; A12 row is now `:37` (current `:47` is A22, `:52` A27, `:63` A38, `:68` A43). At A206 snapshot `f73c3a9` lines 32/47/63 were A12/A27/A43. | **STALE on current origin/main** — post-snapshot gate refresh `c6294bd` shifted rows; update A206 line 7 to `:37/:52/:68`. Content claim itself true. |
| 2 | A206 `docs/agent-team/backend-commercial-readiness.md:17-28,66-131` | Current/snapshot `:17-30` is `## A198 pilot API contract P0 gap refresh`, not historical contract notes; A15 historical baseline is `:55-77`, route inventory starts `:81`, historical remaining gaps `:274-309`. | **WRONG/OVERCLAIMED citation** — file exists and bounds valid, but `:17-28` does not support “historical contract/route notes”; use `:17-30` (A198 refresh) + `:55-77` baseline + `:81-147` route/error inventory. |
| 3 | A206 `corridor_lifeline/tenant_auth.py:29` | `_SESSION_TTL = 12 * 3600` | **PASS** — 12h TTL claim. |
| 4 | A206 `corridor_lifeline/tenant_auth.py:65` | `def _password_valid(value):` | **PASS** — password policy helper; `create_user` `:297` enforces >=12 chars. |
| 5 | A206 `corridor_lifeline/tenant_auth.py:541-555` | `require_tenant` guard reads stored user tenant/disabled, audits `tenant_access_denied`, raises generic `AuthError("Not found")` | **PASS** — cross-tenant isolation/no-target-disclosure claim. |
| 6 | A206 `corridor_lifeline/mining_server.py:611-615` | `pilot_cookie` returns `HttpOnly; SameSite=Strict; Path=...; Max-Age=...` with `Secure` only for HTTPS origin | **PASS** — cookie flags claim. |
| 7 | A206 `corridor_lifeline/mining_server.py:1455-1482` | Lines 1455-1460 are legacy `/api/login` demo session code; pilot login peer/account limit and auth are `:1461-1482` | **MINOR OVERBROAD RANGE** — claim supported by `:1461-1482`; start should not include demo login lines. |
| 8 | A206 `corridor_lifeline/mining_server.py:660-661` | `_reject_pilot_action` try block calls `require_tenant` before bounded rejection audit | **PASS** — every-route guard/audit support (also verified `:674,703,748,754,759,769,775,780,806,815,830,845`). |
| 9 | A206 `corridor_lifeline/mining_server.py:129-157` | `route_for_log` maps known pilot paths, `/readings/{reading_id}`, `/sites/{site}/{unmatched}`, `/api/pilot/{unmatched}`, workflow/generic redaction | **PASS** — error-log route redaction claim. |
| 10 | A206 `tests/test_auth_hardening.py:557` | `def test_error_bodies_and_logs_never_leak_account_or_tenant_secrets(self):` | **PASS** — no secret/body/log leak claim. |
| 11 | A206 `tests/test_pilot_account_lifecycle_ops.py:186` | `def test_cross_tenant_operator_ops_are_generic_and_do_not_touch_other_tenant(self):` | **PASS** — generic cross-tenant operator misuse claim. |
| 12 | A206 `tests/test_pilot_credential_storage.py:152` | `def test_d_password_reset_invalidates_old_password_and_existing_sessions(self):` | **PASS** — credential/session reset claim. |
| 13 | A206 `tests/test_pilot_tenant_deletion_cascade.py:214` | `def test_delivery_bearing_delete_keeps_remaining_own_and_foreign_runway_options_export(self):` | **PASS** — local tenant export/deletion isolation lineage reference. |
| 14 | A207 `corridor_lifeline/fuel_ingestion.py:110` | `def validate_reading(row):` | **PASS** — manual/CSV validation claim. |
| 15 | A207 `corridor_lifeline/fuel_ingestion.py:300-362` | `def parse_csv(text):` through `return readings, row_errors` | **PASS** — current parser/row-error/limits claim; current lines correct after A128 shift. |
| 16 | A207 `corridor_lifeline/pilot_options.py:251-694` | `def build_runway_options(...)` begins at 251; function return/options tail actually ends at `:697` (`:695` items, `:697` return) | **PASS WITH MINOR RANGE NOTE** — range omits final 3 function lines; recommend `:251-697`; no behavioral mismatch. |
| 17 | A207 `corridor_lifeline/pilot_data.py:68` | `def reading_duplicate_identity(reading):` | **PASS** — canonical duplicate identity claim. |
| 18 | A207 `corridor_lifeline/pilot_data.py:282` | `def insert_csv_readings(self, tenant_id, readings, *, actor, row_numbers=None):` | **PASS** — atomic CSV duplicate/insert claim. |
| 19 | A207 `corridor_lifeline/mining_server.py:673` | `def pilot_add_reading(self, principal, body):` | **PASS** — manual profile/rejection wiring claim. |
| 20 | A207 `corridor_lifeline/mining_server.py:702` | `def pilot_import_csv(self, principal, text):` | **PASS** — CSV HTTP/import rejection wiring claim. |
| 21 | A207 `tests/test_ingestion_runway_integrity.py:54` | `def test_zero_and_negative_burn_return_explicit_unknown(self):` | **PASS** — unknown/never-invented burn claim. |
| 22 | A207 `tests/test_pilot_runway_unknown_data.py:169` | `def test_partial_or_nonfinite_delivery_fields_never_invent_delivery_or_values(self):` | **PASS** — partial/non-finite delivery claim. |
| 23 | A207 `tests/test_pilot_runway_monotonicity.py:174` | `def test_larger_confirmed_delivery_never_worsens_runway_or_options(self):` | **PASS** — monotonicity claim. |
| 24 | A207 `tests/test_pilot_csv_format_variants.py:309` | `def test_variant_import_tenant_isolation_and_spoofed_tenant_column_rejected(self):` | **PASS** — CSV format/tenant spoof rejection claim. |
| 25 | A207 `tests/test_pilot_options_extreme_invariants.py:212` | `def test_http_near_min_burn_high_reduction_returns_finite_200(self):` | **PASS** — strict finite extreme-overflow claim. |
| 26 | A207 `tests/test_pilot_runway_reopening_recovery.py:197` and `tests/test_pilot_burn_schedule_runway.py:64` | Legacy closed reopens/pilot exact test; variable-schedule rejects negative/mid-window zero test | **PASS** — A207's honest caveats correctly separate legacy engine/continuity schedule from pilot schema constant burn/no closure input. |

## Findings / flags (recorded, not edited upstream)

### A206 `docs/agent-team/auth-tenancy-evidence.md` — **PASS WITH CITATION FIXES REQUIRED**

Core auth/tenancy claims are supported by current code/tests and the map's
residual gaps are honest (role policy absent, no closure/erasure, in-process
rate limits, `__Host-` open, synthetic local-only scope). Citation defects:

1. **Stale line references (current `origin/main`):** line 7 cites
   `docs/agent-team/pilot-readiness-gate-evidence.md:32` for A12, `:47` for
   A27, `:63` for A43. These matched A206's `f73c3a9` snapshot but are now
   **blank/A22/A38**; current rows are **A12 `:37`, A27 `:52`, A43 `:68`**
   after gate refresh `c6294bd`. Fix the map citations; underlying claims/SHAs
   remain correct.
2. **Wrong/overclaimed range:** line 7 cites
   `docs/agent-team/backend-commercial-readiness.md:17-28,66-131` as
   “historical contract/route notes”. At both A206 snapshot and current
   `origin/main`, `:17-30` is the **A198 API P0 refresh** (not historical
   contract notes); historical baseline starts `:55`, route inventory starts
   `:81`, historical remaining gaps start `:274`. Use those ranges or
   explicitly label `:17-30` as A198 refresh.
3. **Minor precision issues (non-blocking, do not invalidate claims):**
   - `corridor_lifeline/tenant_auth.py:159-170` is cited for PBKDF2
     hash/verification, but actual methods are `_hash_password` `:157-160` and
     `_verify_password` `:163-174`; range starts mid-method/ends before
     `compare_digest`.
   - `corridor_lifeline/mining_server.py:1455-1482` includes legacy
     `/api/login` demo lines `:1455-1460`; pilot login limiter/auth is
     `:1461-1482`.
   - `corridor_lifeline/tenant_auth.py:359,389,422` point to SQL mutation
     statements inside `reset_password` (`:330`), `disable_user` (`:374`),
     `enable_user` (`:404`); use method defs for clarity.
   - A206 writes module filenames without the `corridor_lifeline/` prefix
     (resolved as `corridor_lifeline/tenant_auth.py`,
     `corridor_lifeline/mining_server.py` and `corridor_lifeline/pilot_admin.py`);
     all exist under `corridor_lifeline/`, not repository root, so full paths
     would make file-existence checks literal.

### A207 `docs/agent-team/ingestion-runway-evidence.md` — **PASS WITH MINOR RANGE NOTE**

- All **41/41** cited file paths exist on `origin/main`; all **24** full 40-hex
  SHAs resolve and are ancestors; **77** path-line occurrences are in bounds;
  **14/14 sampled citations** (and additional def checks) support the claims.
- No stale, wrong or overclaimed evidence claim found. The map's own honest
  caveats are accurate and grounded: A13 initial 25-test file grew to current
  27 (A24 added `:281,305`); current `parse_csv` is `:300-362` (A128 shift);
  A173/A193 closure/reopening tests use legacy `corridor_lifeline/engine.py` fixture + static
  pilot caveat/no-closure-penalty isolation, and pilot template
  `corridor_lifeline/fuel_ingestion.py:22-28` has no closure field; A96 variable
  `burn_schedule` exercises `mining.calculate_continuity`, not pilot constant
  `burn_lph`; upstream review flags (A173 994-vs-996, A111 board scope) are
  preserved rather than hidden.
- **Minor fix:** entry-point table cites `corridor_lifeline/pilot_options.py:251-694`
  for `build_runway_options`; function actually spans `:251-697`. Extend range
  to `:697` for completeness; no claim mismatch.

## Explicit limits and verdict

- This review is static, docs-only citation validation at the stated snapshot.
  A209 ran **no test suite** (production/test/script/API paths unchanged;
  Tendai verified baseline **1021 tests OK, skipped=1 at `00b1667`**, code tree
  unchanged since). It does not re-run A206/A207 tests, does not audit
  production/hosted/TLS/real-data behavior, and is not security or privacy
  assurance.
- No production code, tests, frontend/UI/styles/templates, other lanes' files/
  rows or upstream DONE entries were touched. `git diff --check` clean; only
  this new review file + A209 AGENT-COMMS DONE entry + own TASK-BOARD row
  changed. No deployment/DNS/secrets/spend/signups/provider calls/package
  installs/email sending or buyer contact; buyer outreach remains paused by
  Jaydeane (2026-12-21 02:08 AWST). Synthetic/local evidence only; honest
  claims, no invented customers/licences/prices; **NOT YET READY FOR PILOTS**.
