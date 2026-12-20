# Independent evidence-citation review: A82–A87 DONE evidence (A93)

**Review snapshot:** `origin/main` at A93 claim **`f9d72b529242023d837408aee37e97467dd8130c`** (20 December 2026, AWST). Reviewed TASK-BOARD rows 88–93 and AGENT-COMMS DONE entries for **A82–A87**. Working lanes A88–A92 were not counted/edited; cited evidence files were checked on `origin/main`.

**Scope:** documentation/evidence-citation review only (BACKEND/DOCS ONLY). Checked every cited commit SHA exists on `origin/main` and is an ancestor, every cited evidence path exists (or is an explicitly claimed absence), every cited test count/file metric is copy-consistent and matches the cited commit/tree/file, and every cited file:line range points at the claimed code/test. Flagged discrepancies are quoted exactly below and in the A93 DONE record; no other lane's row, doc, code or tests were edited. No production code or test files were changed; the only Python-suite run is the required full-suite verification recorded in DONE. No buyer contact/sending, spending/signups, deployment/DNS/secrets, provider calls, package installs, or invented customers/prices/suppliers/licences occurred.

## Method and definitions

- **SHA tokens:** every backticked 7–40-hex / full 40-hex SHA token in each reviewed board row + AGENT-COMMS DONE entry was deduplicated per lane, resolved via `git rev-parse --verify <token>^{commit}`, and checked with `git merge-base --is-ancestor <sha> origin/main`. Historical non-commit identifiers explicitly disclosed by the lane text are reported separately.
- **Paths:** every cited repository path (`tests/`, `corridor_lifeline/`, `scripts/`, `docs/`) excluding `AGENT-COMMS.md`/`TASK-BOARD.md` themselves was checked with `git cat-file -e origin/main:<path>`. Explicitly-claimed-absent files are confirmed absent.
- **Counts:** recorded board-row and AGENT-COMMS test counts/timings/status/skip values were compared, and objective new-test-file line/test counts, commit change stats, and doc line/byte/SHA/link/row counts were verified against `origin/main`/commit objects.
- **File:line citations:** all unique cited line/range targets for lanes with source/test citations were checked against current `origin/main` content/function ownership; A82/A85 have no source line ranges and A86 is a docs review summary (its referenced prior-lane findings match the review file).

## Summary

| Lane | Verdict | SHA tokens checked / unique commit ancestors / bad | Evidence paths checked / bad | Count checks / mismatches | Line citations checked / bad |
|---|---|---|---|---|---|
| **A82 — OpenAPI route inventory** | **PASS** | **4 / 4 / 0** | **8 / 0** | **12 / 0** | **0 / 0** |
| **A83 — readings pagination boundaries** | **PASS** | **5 / 4 / 0** | **12 / 0** | **8 / 0** | **23 / 0** |
| **A84 — CLI auth/session error proof** | **PASS** | **3 / 2 / 0** | **7 / 0** | **12 / 0** | **24 / 0** |
| **A85 — gate evidence refresh** | **PASS** | **23 tokens / 20 commit tokens → 18 commits / 0 bad** (+3 historical non-commit identifiers) | **1 / 0** | **23 / 0** | **0 / 0** (docs) |
| **A86 — review A74–A81** | **PASS** (docs review lane) | **14 tokens / 13 commit tokens → 10 commits / 0 bad** (+1 quoted historical non-commit token) | **8 / 0** (5 exist +3 explicit absent negatives) | **8 / 0** | **0 / 0** (prior findings referenced accurately) |
| **A87 — options HTTP parameter boundaries** | **PASS WITH CITATION DISCREPANCY** | **3 / 3 / 0** | **5 / 0** | **12 / 0** | **4 / 1** |
| **Totals (lane-scoped)** | — | **52 tokens: 48 commit-SHA tokens resolving to 29 distinct ancestors, 0 bad; 4 historical non-commit token occurrences (3 distinct identifiers) disclosed; 0 bad commit SHAs** | **41 / 0** (38 exist + 3 explicitly-absent negatives confirmed) | **75 / 0** | **51 / 1** |

## Per-lane findings

### A82 — pilot OpenAPI full route-inventory parity proof (row 88 / AGENT-COMMS DONE)

- **Record/scope:** feature/test `0e6aee018e2ee72b9bbd98a686944f39ffb0b25f` (new `tests/test_pilot_openapi_route_inventory.py`, **322 lines / 2 tests** — exact; defs `test_static_handler_inventory_matches_documented_pilot_routes` and `test_live_auth_csrf_behaviour_matches_documented_security_per_route`), claim `52e232e08890ba34e845afb8bcc1d87c1a936c9a`, parent refs `ae6d8e8`/`fa69310` all ancestors of `origin/main`. Commit `0e6aee0` changes only the new test file; `docs/api/pilot-openapi.json` unchanged / no production change. All 8 cited paths exist (including `scripts/atlasiq`, OpenAPI and contract/schema/CLI tests).
- **Counts:** board row and AGENT-COMMS match new file **2 tests in 1.123s OK**, focused 5 modules **35 tests in 14.662s OK exit 0**, full **861 tests in 138.006s OK exit 0**; 322 lines / 2 tests match actual file; no source line-range citations. Observation in row/comms about stale `info.description` prose is a truthful note (doc unchanged; no drift claimed).
- **Verdict:** **PASS** — no discrepancy.

### A83 — readings pagination/filter boundary proof (row 89 / AGENT-COMMS DONE)

- **Record/scope:** feature `b7235f090e06740bbcafabe8a5bdf85260d02b64` (new `tests/test_pilot_readings_pagination.py`, **186 lines / 1 test**; def `test_invalid_and_boundary_pagination_filter_requests_are_generic_and_side_effect_free`), claim `fa6931056f4f252a90934f5342dbd876eb3c8d33`, parent `16e37fd1ef39e8772a104502692b215063cb646a`, and reference `6dce736` all ancestors. Commit `b7235f0` changes only the new test file; no production change; all 12 cited evidence paths exist.
- **Line citations:** **23/23** unique cited line/range targets match current `origin/main` content and claimed behavior — code `mining_server.py:190-209` (`pilot_query_int`), `:739-743` (`pilot_list_readings`), `:1109-1128` (limit/offset/route validation), `pilot_data.py:450-464` (`list_readings`), `docs/pilot-api-wiring.md:75`, `docs/api/pilot-openapi.json:1432-1527` (readings pagination schema/summary); tests `test_a45_pilot_pagination.py:99-149,151-170,222-335` (incl. comms splits 222-257/259-310/312-335), `test_a52_cross_lane_integration.py:251-281` (splits 251-260/279-281), `test_pilot_export_completeness.py:239-276,320-355`, `test_pilot_http.py:615-645,671-698,860-876`, `test_backend_contract.py:711-736`, `test_ingestion_runway_integrity.py:354-373`, `test_csv_reimport_idempotency.py:147-196`.
- **Counts:** board/comms match focused **79 tests in 46.729s OK**, full **868 tests in 145.252s OK (0 failures/errors/skips), exit 0**; 1 test matches file; commit `b7235f0` only new test file.
- **Verdict:** **PASS** — no discrepancy.

### A84 — pilot CLI auth/session error proof (row 90 / AGENT-COMMS DONE)

- **Record/scope:** feature/test `8c06df3accd13e4223ce05ef23ff8aacfe148cbf` (new `tests/test_pilot_cli_auth_errors.py`, **254 lines / 3 tests** — defs at 125/160/216), claim `a7fe8c22ee70f46862867c2dc2dab7bc8f28957d` both ancestors; commit `8c06df3` changes only the new test file; `scripts/atlasiq`/production untouched; all 7 cited evidence paths exist.
- **Line citations:** **24/24** match current content — `tests/test_pilot_cli_error_paths.py:190,228,287` (A62 defs), `tests/test_atlasiq_cli.py:365,414,454` (doctor/login/unauth-not-signed-in), `tests/test_pilot_integration_cli_load.py:437,503-527` (wrong/unknown login non-leak), `tests/test_pilot_session_expiry.py:56,157` (A81 defs), `corridor_lifeline/tenant_auth.py:29,498,515-525` (TTL/session expiry/resolve), `scripts/atlasiq:144-157,169-178,188-195,215-230,265-271,385-427,302-316,853-868` (session read, exit map, error parse, Client, auth headers, cmd_login, emit_error, main), and new-file defs `tests/test_pilot_cli_auth_errors.py:125,160,216`.
- **Counts:** board/comms match new file **3 tests in 1.835s OK**, related 6-module CLI set **42 tests in 17.105s OK**, full **865 tests in 139.778s OK (skipped=10, 0 failures/errors)**; 254 lines / 3 tests exact; skipped=10 explained by Node absent PATH.
- **Verdict:** **PASS** — no discrepancy.

**Post-snapshot drift note (A84 `scripts/atlasiq` only):** after the A93 claim snapshot `f9d72b5`, A89's CLI export-write atomicity commit `dc27c26471f93d819f1478b27dc807769d82b03e` added 15 lines at line 728 of `scripts/atlasiq` (after `cmd_export`), shifting `def main` from line 853 to line 868. A84's citation `scripts/atlasiq:853-868` was correct at the A93 claim snapshot (and all other A84 cited files/ranges remain unchanged), but on current `origin/main` it maps to **`868-883`**; the other cited `scripts/atlasiq` ranges before line 728 are unaffected. No other cited A82–A87 evidence file changed between `f9d72b5` and finalization `origin/main`.

### A85 — pilot gate evidence refresh post A74–A81 (row 91 / AGENT-COMMS DONE)

- **Record/scope:** docs-only refresh `6dce7365dc9d65567ec37ea6701a9b25657b06ae` (claim `4bcce3a8bd2aaf59ae6b55399bf1b5539f29e5bf`; reference files/commits all ancestors); commit `6dce736` changes only `docs/agent-team/pilot-readiness-gate-evidence.md` (**1 file, 29 insertions / 21 deletions**); 0 code/tests/frontend/deploy files. The 20 commit tokens cited in row/comms resolve to 18 distinct ancestors; the 3 historical non-commit identifiers (`50556590477`, `50558611746` Actions run IDs; `c6544f0` unresolvable historical A49 token) are explicitly disclosed as non-commit.
- **Verified document counts:** doc **124→132 lines / 128,590 bytes** (previous snapshot 124 lines); **188 distinct full 40-hex commit SHAs / 0 missing** (all `git cat-file -e` + `git merge-base --is-ancestor origin/main` pass); **45 short tokens: 42 commit SHAs all ancestors, 0 bad, 3 historical non-commit identifiers**; relative links **21 refs / 18 unique / 0 missing**; matrix **72 lane rows + header = 73 rows total**, **8 new A74–A81 rows** (counted exactly 8); **5 numbered Jaydeane-only blocker items**; `NOT YET READY FOR PILOTS` **6 occurrences**; 0 code/tests/frontend/deploy files.
- **Counts:** board/comms match focused **106 tests in 21.783s OK exit 0**, full **868 tests in 145.371s OK exit 0** on tree `6dce736` (includes outside-scope A82/A83/A84/A87 tests, as honestly noted); no source line-range citations (docs-only).
- **Verdict:** **PASS** (historical non-commit note only: `c6544f0` is an unresolvable historical A49 token explicitly disclosed as non-commit, not a commit-SHA claim).

### A86 — independent evidence-citation review of A74–A81 (row 92 / AGENT-COMMS DONE)

- **Record/scope:** docs review lane; claim `9848822e494d36b44d50e204f3c00f771d236e59`; review doc commit `66dd4588fb1fbe0948aebc0ae5af9e5824b71150`; review file `docs/agent-team/reviews/a74-a81-evidence-review.md` **96 lines** / commit `66dd458` 1 file 96 insertions; all cited tokens resolve to 10 distinct commit ancestors, 0 bad, plus the quoted historical non-commit `c6544f0` noted in prior-review summary. 8 cited paths: 5 exist +3 explicit absent negatives confirmed (`tests/test_pilot_concurrent_import.py`, `tests/test_pilot_runway_boundary.py`, `tests/test_pilot_measured_at_timezones.py`).
- **Summary consistency:** row92/AGENT-COMMS A86 totals match the review file — 57 SHA tokens / 51 commit tokens → 38 distinct ancestors / 0 bad + 6 historical non-commit occurrences; 58 paths / 0 bad (55 exist +3 explicitly absent negatives); 101 count checks / 0 mismatches; 2 flagged documentation/citation mismatch groups (A77 literal `{feature}` placeholder + A81 5 bad line ranges = 6 quoted items). A86's referenced prior-lane findings are intentional review findings, not A86 self-defects.
- **Verdict:** **PASS** — no A86 self-discrepancy.

### A87 — pilot runway options HTTP parameter boundary proof (row 93 / AGENT-COMMS DONE)

- **Record/scope:** feature/test `eff0bd7864f2e35ffb613ddd63ce3f6441b3c8d1` (new `tests/test_pilot_options_param_boundaries.py`, **263 lines / 3 tests** — exact defs at lines 113/169/230; verified 3 tests and 263 lines), claim `3b9595d906d67aacfcf902d9c56eb6b7968abfd3`, rebased onto `8c06df3` both ancestors; commit `eff0bd7` changes only the new test file; no production change (`pilot_options.py`, `mining_server.py` untouched); all 5 cited evidence paths exist.
- **Line citations:** **4 checked / 1 bad** — three good: `corridor_lifeline/pilot_options.py:38-96` (PARAMETER_BOUNDS + parse + static `Invalid <name>; use a number from ...` error), `corridor_lifeline/mining_server.py:1161-1170` (query parse/422/route call), `tests/test_pilot_options.py:480-527` (defaults/valid params/invalid queries 422/no secret echo). **Flagged citation:** `tests/test_pilot_options_openapi_contract.py:290-340` is cited in row 93/AGENT-COMMS A87 DONE as proving “all five params accept live min/max valid values and rejects invalid/duplicate/NaN/unauth cases with documented 422 error”; the unauth-precedence assertion is at **lines 341-343** (`# Unauthenticated options requests stay 401 before parameter validation.` + `assert_error_envelope(self.request('/api/pilot/sites/site-a/runway?burn_reduction_pct=0', cookie=''), 401)`), outside the cited range. Use **`290-343`** (or the full test body **`252-343`**). The other claimed cases (min/max 290-310, invalid/NaN 312-334, duplicate 335-340) are inside 290-340.
- **Counts:** board/comms match new file **3 tests in 1.653s OK**, focused 4 modules **29 tests in 7.744s OK**, full **864 tests in 141.978s OK exit 0**; 263 lines / 3 tests exact; commit `eff0bd7` only new test file.
- **Verdict:** **PASS WITH CITATION DISCREPANCY** — evidence, SHAs, paths, counts and 3/4 line citations valid; the single range above should be extended to include unauth lines 341-343 (not edited here).

## Flagged discrepancies (verbatim)

1. **A87 — range omits claimed unauth case:** row 93/AGENT-COMMS A87 DONE says “`tests/test_pilot_options_openapi_contract.py:290-340` proves all five params accept live min/max valid values and rejects invalid/duplicate/NaN/unauth cases with documented 422 error.” Actual file has the unauth-precedence checks at **lines 341-343**, outside 290-340. Bad range: `290-340`; correct range: **`290-343`** (or full test `252-343`).

*This review is an independent SHA/path/count/citation check at snapshot `f9d72b529242023d837408aee37e97467dd8130c`; it does not replace Bianca/Jaydeane acceptance, does not edit any reviewed lane's files/rows/docs/code/tests, and no secrets, customers, licences or counts were invented.*
