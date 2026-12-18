# Auth and fuel-ingestion security continuation

Date: 18 December 2026. Scope: repair-authorized adversarial review of
`tenant_auth.py`, `fuel_ingestion.py`, and their unit tests. No nested agents,
coordination edits, commits, publication, deployment, paid calls or external
messages. No production/customer database was opened or migrated.

## Outcome

The scoped fixes and regression tests pass. The integrated local tree passed
538 Python tests; the final focused run passed 52 tests including the separately
owned HTTP tests. This is not a production security certification or an
independent HTTP review. The earlier read-only Codex review was consulted;
HTTP/persistence repairs remain owned by the HTTP lane.

## Ranked findings and repairs

No P0 exploit was established within these two modules. The following P1 issues
were repaired (references describe the repaired source):

| Rank | Finding and evidence | Repair and regression evidence |
| --- | --- | --- |
| P1 | Foreign tenant identifier was interpolated into the requesting tenant's denial audit, exposing ownership despite a generic 404. | `tenant_auth.py:227` records only a generic mismatch. Stored user membership must also match the principal's tenant claim. Unit tests assert the foreign tenant is absent from returned audit rows and forged tenant claims fail. |
| P1 | Original SQLite connection could not serve HTTP worker threads; naive cross-thread use would race the lockout read/increment. | `tenant_auth.py:31,94,161` preserves sibling reentrant synchronization and adds `BEGIN IMMEDIATE` for cross-connection lockout serialization. Parallel same-store and two-store regressions prove five failures still lock the account without locking the other tenant's account. |
| P1 | Unknown-account hashes used 1,000 iterations versus the production default 600,000, enabling substantial timing discrimination. | `tenant_auth.py:99,170` uses a per-store dummy hash with the configured cost, also for locked accounts. Credential/password/token inputs are bounded and malformed types/Unicode fail safely. This reduces the timing signal; it does not promise perfect timing indistinguishability. |
| P1 | State changes were committed before their auth audit entries; an audit failure could leave a live session or revocation without its corresponding event. | `tenant_auth.py:31,122` commits state and audit together, rolls back unexpected failures, and deliberately commits controlled login-denial/lockout state. Synthetic audit-failure tests prove session creation and revocation roll back. Logout now records a revocation event. |
| P1 | CSV duplicate headers silently overwrote cells; extra/missing fields were discarded or misinterpreted; malformed/oversized quoted fields raised uncaught `csv.Error`. | `fuel_ingestion.py:189` uses strict bounded parsing, rejects duplicate/empty/unknown headers and row-width mismatches, catches parser errors, accepts BOM, and reports physical starting line numbers. Duplicate site/time rows are rejected after timezone normalization. Existing 1 MB and 500-row limits remain. |
| P1 | Manual JSON non-string fields caused `.strip()` exceptions; nonfinite/very small positive rates could yield infinite derived runway despite finite input validation; extreme offsets could overflow UTC conversion. | `fuel_ingestion.py:38,53,77,101` validates types, permits JSON numeric quantities/boolean confirmation, rejects ambiguous numeric grouping and invalid UTF-8, checks timezone-aware UTC range, and rejects nonfinite derived hours. Tests cover each failure without echoing uploaded cell values. |
| P1 | Unrestricted site identifiers could execute spreadsheet formulas when exported. | `fuel_ingestion.py:101,250,267` rejects formula prefixes/control characters and limits new IDs to 128 characters; export additionally prefixes dangerous legacy IDs with an apostrophe. Normal IDs round-trip unchanged. |
| P1 | Accepted-reading audits omitted capacity, delivery time/volume and confirmation, preventing reconstruction of delivery-adjusted runway assumptions. | `fuel_ingestion.py:274` retains existing audit fields and adds the complete canonical input snapshot and SHA-256 digest, with explicit UTC import time. Naive audit timestamps are rejected. The digest is an integrity reference, not a signature or tamper-proof ledger. |

## Compatibility and data preservation

- Inspected the sibling `atlasiq-ui/corridor_lifeline/tenant_auth.py` before
  changes. Preserved its threaded connection support and public methods:
  `create_tenant`, `create_user`, `authenticate`, `resolve_session`,
  `revoke_session`, `require_tenant`, `audit_for_tenant`, and `close`.
- Password/session hash formats, existing schema, default 12-hour session
  lifetime, five-failure/15-minute account lockout, and principal shape remain.
  Passwords now have a 4096-byte maximum; the default PBKDF2 cost stays 600,000.
- The auth core retains its distinct locked-account exception, but the stable
  HTTP gateway maps all credential/lockout failures to the same generic 401.
  Correct credentials remain blocked during lockout; `login_locked` is audited.
  Separate source-address request throttling returns 429.
- CSV parsing still returns `(valid_readings, row_errors)` for preview. A caller
  must reject the entire import when any row error exists before persistence;
  the HTTP suite verifies this atomic-import contract. Malformed CSV framing
  stops parsing rather than guessing where subsequent records begin.
- No records, tables or sessions were deleted. Stricter validation affects new
  submissions only. Legacy dangerous site IDs are neutralized only in exported
  text, not mutated in storage.
- Pilot persistence maps its `csv_import` source to canonical audit source
  `csv`; the separately owned integrated HTTP tests verify compatibility.

## Unresolved boundaries

- **P1 deployment boundary:** the integrated gateway limits pilot login to
  20 attempts/minute per observed source address. Reverse-proxy client-address
  attribution, multi-process limits and production abuse controls remain
  unverified. Per-account lockout is not a general denial-of-service defense.
  TLS/proxy configuration and production contention were not tested.
- **P2 enumeration boundary:** the core has a distinct locked-account exception;
  direct integrations must avoid exposing it if they promise generic credential
  failures. The current HTTP gateway returns generic 401 for both unknown and
  locked accounts. Constant-time whole-request behavior is not established.
- **P2 lifecycle:** session/audit retention, administrative password reset,
  all-session revocation and multi-factor authentication are not implemented
  here. Existing sessions are not revoked merely because failed logins lock an
  account.
- Duplicate detection covers one CSV file only. Repeat-import idempotency and
  same-instant correction policy belong to the persistence/product contract;
  no existing history was silently deduplicated or overwritten.
- `audit_for_tenant` is an internal API: the HTTP service must authenticate and
  authorize the tenant before calling it. `require_tenant` is a guard, not an
  authentication substitute; principals must originate from `resolve_session`.
- Future/stale reading presentation and cross-timezone latest-reading ordering
  are HTTP/persistence/UI responsibilities. The integrated HTTP timezone-order
  regression passed, but those files were not edited in this lane.

## Verification: exact commands and actual results

Working directory for all commands:
`/private/var/folders/0m/hb36v0d526sdtfyrh3wvf3j00000gn/T/opencode/atlasiq-loop`.

```sh
"/Volumes/Jay's SSD/Mac Files/codex-data/runtime-envs/atlasiq-platform/bin/python" -m unittest tests.test_tenant_auth tests.test_fuel_ingestion tests.test_pilot_http -v
```

Final run: **52 tests, OK, 9.768 seconds** (15 auth, 19 ingestion, 18 HTTP).
An earlier intermediate 32-test run found a malformed-Unicode credential error
and changed missing-column diagnostic; both were fixed. The core's distinct
lockout exception was retained. The stable gateway subsequently normalized
all credential/lockout failures to generic 401, superseding the earlier
HTTP/429 compatibility note.

```sh
"/Volumes/Jay's SSD/Mac Files/codex-data/runtime-envs/atlasiq-platform/bin/python" -m unittest discover -s tests -v
```

**538 tests, OK, 31.645 seconds**, including concurrent specialists' tests
present at execution. Existing Starlette/httpx deprecation warning only.

```sh
"/Volumes/Jay's SSD/Mac Files/codex-data/runtime-envs/atlasiq-platform/bin/python" -m corridor_lifeline demo --out /private/var/folders/0m/hb36v0d526sdtfyrh3wvf3j00000gn/T/opencode/security-continuation-demo
git diff --check -- corridor_lifeline/tenant_auth.py corridor_lifeline/fuel_ingestion.py tests/test_tenant_auth.py tests/test_fuel_ingestion.py
```

Demo: **LOW 0/100 and CRITICAL 100/100**, exit 0. Diff check: exit 0,
no whitespace errors.

Changed files in this lane only:

1. `corridor_lifeline/tenant_auth.py`
2. `corridor_lifeline/fuel_ingestion.py`
3. `tests/test_tenant_auth.py`
4. `tests/test_fuel_ingestion.py`
5. `docs/agent-team/reviews/security-continuation.md`

Recommended next action: lead integrates and requests independent review of
the HTTP boundary before any production/customer-data readiness claim.

## Independent-review follow-up — huge integers

The second independent reviewer reproduced a P2 pure-Python validation
exception for `fuel_level_l = 10**5000`: decimal conversion occurred before
the numeric exception handler and exceeded Python's integer-string limit.
The ingestion core now checks integer bit length before decimal conversion
and returns a bounded field-level error for values outside float range.
The regression covers positive and negative huge integers in all five
quantity fields, including optional delivery volume. No HTTP-owned files
were edited; timestamp ordering/future-freshness and HTTP audit/header fixes
remain with that owner.

```sh
env OPENAI_API_KEY='' OPENAI_MODEL='' PYTHONDONTWRITEBYTECODE=1 "/Volumes/Jay's SSD/Mac Files/codex-data/runtime-envs/atlasiq-platform/bin/python" -m unittest tests.test_fuel_ingestion tests.test_tenant_auth -v
git diff --check -- corridor_lifeline/fuel_ingestion.py tests/test_fuel_ingestion.py docs/agent-team/reviews/security-continuation.md
```

Actual result: **35 tests passed in 0.103 seconds** (20 ingestion,
15 auth); diff check exit 0. The earlier full-suite count above is historical,
not a claim of a new full-suite run after this follow-up. The lockout wording
above has been corrected to the stable gateway's generic 401 contract.
