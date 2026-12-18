# Independent auth / ingestion correctness review

18 December 2026. **Final disposition: scoped pass. Original timestamp P1 resolved through independently reviewed persistence fixes; huge-integer P2 independently rechecked and resolved.**

Original findings below are retained as historical evidence. See the final resolution section for current status; this is not production certification.

Independent reviewer did not author the reviewed auth/ingestion modules or their tests. Read `agents/roles/reviewer.md` and the security specialist's `security-continuation.md`. Only this new report was edited. No source/test repairs, commits, push, real data, external requests or production certification.

## Scope and evidence

Fully inspected:

- `corridor_lifeline/tenant_auth.py`
- `corridor_lifeline/fuel_ingestion.py`
- `tests/test_tenant_auth.py`
- `tests/test_fuel_ingestion.py`
- `docs/agent-team/reviews/security-continuation.md`

Additionally inspected the relevant session resolution, manual/CSV ingestion, audit, runway and HTTP JSON-boundary portions of `mining_server.py`, and `pilot_data.py`, to check the two modules' caller assumptions. This was not a complete independent HTTP or frontend review.

Source SHA-256 values captured after the probes:

| File | SHA-256 |
|---|---|
| `corridor_lifeline/tenant_auth.py` | `5cb9610aa666062e83ecc2d1a1a7f94fb8094298c9610b8c5b28a2216c18e2a9` |
| `corridor_lifeline/fuel_ingestion.py` | `8a9f89bb53f9e5b1593107d8c5adbefba327a24bb4368a82c16a5f5e096b6cc5` |
| `tests/test_tenant_auth.py` | `671101869d778d65a1c97e372a4b958004f6a9c9cbc0af4143676749475b1331` |
| `tests/test_fuel_ingestion.py` | `2709db8237af371efef754a4f901b973ed11bb8ce2c8b82471ead1e3dafbe8a2` |

The shared checkout remains mutable. These hashes identify the reviewed module/test contents, not an immutable integrated release.

## Original required finding — resolved in final HTTP re-review

### P1 — Accepted offset-seconds timestamps break latest-reading selection

**Locations:** `fuel_ingestion.py:77–98,137`; `pilot_data.py:112–150`; consumption in `mining_server.py:379–400`.

`datetime.fromisoformat` accepts timezone offsets containing seconds. Validation checks UTC convertibility but preserves that offset in `measured_at.isoformat()`. SQLite `julianday` does not parse that stored representation. A valid, newer measurement consequently gets a NULL ordering key and loses to an older standard-offset measurement.

**Executed reproduction:** using a temporary synthetic `PilotStore`, insert these readings in order for one synthetic tenant/site, with capacity 1000, burn 100 L/h and reserve 100:

1. `2026-12-19T00:00:00+00:00`, level 800.
2. `2026-12-20T08:00:30+08:00:30`, level 500.

Both pass `validate_reading` with no errors. The second measurement is exactly `2026-12-20T00:00:00Z`, one day newer. Actual observations:

- `SELECT julianday(?)` for the stored second timestamp returned `None`.
- `latest_reading` selected the first, older reading.
- The older reading computes 7 hours to reserve, while the newer reading computes 4 hours.

Thus accepted input can silently select the wrong stock/burn snapshot. This is not a cross-tenant leak, but it blocks claims of correct absolute-time latest-reading selection.

**Required correction:** canonicalise accepted timestamps to UTC before storage, or reject offset forms unsupported by the persistence ordering contract. Apply a consistent policy to measurement/delivery timestamps, preserving actual instants. Review legacy stored timestamps before assuming new-input validation repairs existing rows.

**Required regression:** insert both timestamps above, prove selection/listing/site summary/export order uses the newer instant correctly, and assert duplicate detection still treats equivalent representations as the same instant. Check boundary UTC dates and offset fractions/seconds explicitly. No repair was made here.

## Additional original bounded findings — resolution below

### P2 — Huge direct-Python integers escape the reading error contract

**Location:** `fuel_ingestion.py:53–58`.

Executed `validate_reading` with an otherwise valid synthetic reading and `fuel_level_l = 10**5000`. `str(value)` raises an uncaught `ValueError` under the selected interpreter's integer-string limit, before the numeric conversion's exception handler.

This violates the pure function's `(reading_or_None, errors)` contract for arbitrary Python inputs. It is **not an established remote HTTP bypass**: the inspected gateway bounds JSON bodies and catches JSON/value errors; its decoder's integer-string limit can reject such a JSON literal earlier. Add a bound or catch conversion failure before calling `str`, with a direct unit regression.

### P2 — Security report's lockout HTTP description is stale

`security-continuation.md:41–42,59–61` describes retained HTTP 429 lockout-state disclosure. The inspected `mining_server.py:781–784` instead maps every `AuthError` from login to generic 401. Separate source/IP limiting still returns 429.

The auth core itself retains a distinct locked-account exception. Reconcile the report with final integrated code rather than reporting the earlier HTTP enumeration finding as current. This is report drift, not a newly demonstrated authentication bypass.

## Focused tests actually run

Working directory: integration checkout `atlasiq-loop`. Commands:

```sh
env OPENAI_API_KEY='' OPENAI_MODEL='' PYTHONDONTWRITEBYTECODE=1 \
  "/Volumes/Jay's SSD/Mac Files/codex-data/runtime-envs/atlasiq-platform/bin/python" \
  -m unittest discover -s tests -p 'test_tenant_auth.py' -v

env OPENAI_API_KEY='' OPENAI_MODEL='' PYTHONDONTWRITEBYTECODE=1 \
  "/Volumes/Jay's SSD/Mac Files/codex-data/runtime-envs/atlasiq-platform/bin/python" \
  -m unittest discover -s tests -p 'test_fuel_ingestion.py' -v
```

Actual results: **15 auth tests passed in 0.077 s; 19 ingestion tests passed in 0.010 s**, both exit 0. Those existing tests did not catch the P1 above.

Also executed one standard-library inline Python probe with the same environment/interpreter: **108 assertion cases passed**, plus the two explicit reproductions above. It used synthetic in-memory objects and temporary SQLite files under the approved OpenCode temporary directory; all stores were closed and temporary directories removed. `socket.socket.connect` was patched to raise throughout that probe; no HTTP server or external connection was started.

Probe coverage:

| Area | Actual coverage / result |
|---|---|
| JSON-shaped invalid input | Non-object booleans, null, arrays, strings; booleans/arrays/objects in eight scalar fields rejected. Confirmation booleans remain intentionally supported. |
| Nonfinite / numeric extremes | Numeric/string NaN, positive/negative infinity, exponential overflow across five quantity fields; subnormal burn yielding infinite runway rejected. Huge direct-Python integer exception reproduced separately. |
| CSV bounds/framing | Over-1 MB body, roughly 100,000-column header, duplicate headers, 140,000-character field and unterminated quote rejected; 501-row input returned 500 preview readings plus an error. |
| Duplicate/partial behaviour | Same site/instant expressed in UTC and +08:00 produced a duplicate error; a valid row plus invalid row returned valid preview data and errors. This is explicitly not atomic persistence by the parser itself. |
| Clocks | Naive time, UTC-range underflow and delivery before measurement rejected; seconds-offset persistence failure reproduced. Runway remains relative to measurement, not wall-clock “fuel left now.” |
| Formula handling | Five formula/control-prefix IDs rejected; export neutralised the same synthetic dangerous legacy IDs with an apostrophe. |
| Audit inputs | Full template snapshot and reproducible SHA-256 checked; changes to capacity/delivery time/volume/confirmation changed the digest. Hash is not a signature or tamper-proof ledger. |
| Sessions/isolation | Seven malformed token shapes rejected; principal tenant mismatch/stored-membership mismatch denied; revocation and exact expiry denied; ordinary denial audit did not reveal the actual target tenant. |
| Trusted-principal assumptions | A dictionary containing another existing user's matching user/tenant IDs passed `require_tenant`, even with a different email. This is expected for a membership guard, not authentication; HTTP callers must resolve sessions themselves. |

## Authentication, actor and audit ownership boundaries

- The inspected HTTP GET/POST pilot handlers obtain principals through `pilot_principal` → `resolve_session`. They do not construct identity from uploaded tenant/user fields. Session tokens are bounded and resolved from hashed server-side session records.
- `require_tenant` checks stored user membership but does **not** independently prove a principal dictionary came from a live session. `audit_for_tenant` explicitly requires caller authorisation. These methods must not be exposed directly as unauthenticated RPC/tool endpoints.
- Manual/CSV insertion uses the resolved principal's tenant and email for persistence and actor. Upload-supplied actor/tenant fields do not become the audit owner in the inspected paths. Core `audit_record` validates actor presence/type, not identity; it cannot authenticate its caller.
- The manual service method assumes a dictionary before calling `.get`; the inspected HTTP decoder enforces a top-level object first. Non-dictionary direct service-method callers need their own precondition or defensive checks.
- Parser preview returns valid rows even alongside errors. The inspected HTTP CSV service rejects all persistence if any row error exists. This review did not execute HTTP-level atomicity or cross-tenant tests; those require separate final-tree acceptance.
- Existing focused tests also passed same-store/two-connection lockout, configured dummy-hash cost, secret-storage checks and synthetic auth-audit failure rollback. Test auth uses a reduced 1000-iteration work factor; that is not production load/performance evidence. Production default remains 600,000.

## Remaining limits and handoff

No P0 exploit was established. **P1 remains open** at the accepted-timestamp/persistence boundary. Request an owner repair plus independent regression before checkpointing latest-reading correctness.

Not covered: exhaustive fuzzing, all Unicode/spreadsheet implementations, production concurrency/load, HTTP request execution, gateway/browser integration, rate-limit deployment, future-reading policy, wall-clock freshness acceptance, cross-upload idempotency, database migrations, real backup/recovery, dependency/history scanning or production security. Future/stale readings and repeated imports remain explicit product/persistence policies, not automatically safe because the parser accepts them.

Only this report was added. No real identifiers, uploaded data, credentials or runtime database artifacts belong in this report or Git.

## Final bounded resolution re-review

### P2 huge direct-Python integer — resolved, independently rechecked

`fuel_ingestion.py:53–61` rejects integers with bit length greater than 1024 before calling `str(value)`. This avoids the interpreter's integer-to-decimal string limit and returns a controlled finite-number validation error. The regression at `tests/test_fuel_ingestion.py:90–99` covers positive/negative `10**5000` across capacity, stock, burn, reserve and optional delivery volume.

Independently executed:

```sh
env OPENAI_API_KEY='' OPENAI_MODEL='' PYTHONDONTWRITEBYTECODE=1 \
  "/Volumes/Jay's SSD/Mac Files/codex-data/runtime-envs/atlasiq-platform/bin/python" \
  -m unittest tests.test_tenant_auth tests.test_fuel_ingestion -v
```

**35 tests passed in 0.100 s**, exit 0: 15 auth and 20 ingestion tests. Additionally reran a separate inline Python probe with the same environment/interpreter, supplying positive and negative `10**5000` in each of those five fields: **10/10 cases returned no reading and bounded errors**, without exceptions. No real data or network requests.

Current SHA-256 values:

- `fuel_ingestion.py`: `051c49ee788f07b59e6f56638c13b9bb6a3e45d74acf452dc2993d96bf4cf426`
- `tests/test_fuel_ingestion.py`: `f61948807136c90045584b8032d9eee40dffe471cfc3752b1b43c1dfc7ed50da`

### P1 accepted timestamp ordering — resolved by independent HTTP evidence

Read [http-independent-review.md](http-independent-review.md), final resolution section. That independent reviewer reports **30 focused tests passed in 16.020 s**, plus fresh ordering/reopen probes. Its accepted-clock finding includes this report's offset-seconds reproduction and additionally microsecond precision and legacy records.

The implemented persistence fix registers an exact fixed-six-digit UTC SQL conversion function instead of relying on SQLite floating-point `julianday`; original timestamps remain stored for provenance. Reported probes confirm correct ordering across runway, reading lists, site summaries and exports for second/fractional-second offsets, microseconds and legacy records after close/reopen.

The HTTP report's final hashes match the source present during this bounded re-review:

- `pilot_data.py`: `054e369f2b9446b2cbf196a729ae58cfa8d271b521a9529ee9a0c3bd93c1fe0b`
- `mining_server.py`: `39e0c8360454c69bf3b757d6f626a10294393920a64e246b969609ac0449b36e`

This closes this report's P1 **by the separately executed independent HTTP review**, not by claiming its 30 tests or reopen probes were rerun here. That report also independently closes the audit/future-reading/malformed-CSRF findings owned by its scope.

### P2 lockout report drift — superseded by current contract evidence

The final HTTP review explicitly records generic 401 for account lockout and distinguishes source-rate-limit 429. It supersedes the older security-continuation HTTP wording. No implementation blocker remains on this documentation discrepancy; do not reuse the old 429 statement as the current gateway contract.

**Final verdict:** no remaining P0/P1 finding in this bounded review; huge-integer P2 is resolved and the timestamp P1 is closed by the matching independent HTTP acceptance. Original findings and initial counts remain historical, not reopened defects. Final integration, production operation, privacy, deployment and real-data approval gates remain outside this pass.

This final task updated only this report and `portal-independent-review.md`; no source/test edits, commits, pushes or deployment.
