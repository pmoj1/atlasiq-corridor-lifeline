# Independent pilot portal review

18 December 2026. **Final bounded pass: both original P2 findings resolved and independently rechecked. No P0/P1 portal defect established.**

Original evidence below is preserved as history; the final re-review section records current resolution and test results.

This reviewer did not author the portal. Followed `agents/roles/reviewer.md`; only this new report was added. No source/test edits, commits, deployment, real customer data, account contact or external requests. This review does not clear the separately owned HTTP/auth fixes or certify production readiness.

## Reviewed evidence

Read all of:

- `corridor_lifeline/dashboard_assets/pilot.html`
- `corridor_lifeline/dashboard_assets/pilot.js`
- `corridor_lifeline/dashboard_assets/pilot.css`
- `tests/frontend-pilot-portal.test.cjs`
- `docs/pilot-portal.md`
- `docs/pilot-portal-browser-qa.md`

Reviewed hashes:

| File | SHA-256 |
|---|---|
| `pilot.html` | `f991912fd7111cc457439f3d330297629e252ae0b23253e6fb843fee08cd04c3` |
| `pilot.js` | `1cf8fe27e45b3997f5e7db98079e442d353c9f77e3332e07fbac2a6b1a5cacfd` |
| `pilot.css` | `4e735c9998ef1d62b181159c2516d04e2097d42f59e2c445a14d9d25108f3f4c` |
| `frontend-pilot-portal.test.cjs` | `75b6601469bdaa8032a0afb4b4bdd70895b73e07e6cbe5ec1314b849f4cfa82a` |
| `pilot-portal.md` | `53f7b775e0412b263af0263e6963b65fb9a7b6ad4f7134bf1aa47fd1440dcf99` |
| `pilot-portal-browser-qa.md` | `6aadba95922baff1f19d9c24ff9c31756ebe1902b2832aa0227a108bd1c23f1a` |

Asset/test/document basenames above refer to the full paths in the preceding list. This shared checkout is mutable; hashes identify the inspected contents, not a deployed release.

## Original findings — resolved in final re-review

### P2 — Save success status overwrites failed follow-up reading status

**Locations:** `pilot.js:156–169,209–216`.

`selectSite` catches a failed follow-up request, clears the reading/export and reports unavailable, but resolves normally. `saveManual` subsequently replaces the status with “Test reading saved. Review the measured-time calculation.”

**Executed reproduction:** bootstrap a synthetic session/site, return 201 from the manual-save endpoint, then 503 with a synthetic error from the requested site's runway endpoint. Actual result:

- Runway stays hidden; export remains unavailable. No substitute data is shown.
- The error remains visible.
- Status nevertheless tells the user to review a calculation that could not be retrieved.

The write itself succeeded in this reproduction, so this is not a false claim that an unsuccessful write persisted, nor a tenant-data disclosure. It is conflicting follow-up guidance.

**Recommendation:** return a success/failure result from `selectSite`, or distinguish “saved; calculation unavailable—retry loading” from a fully loaded result. Add a 201-save/503-read regression and a save-success/follow-up-401 regression. Do not retry the write merely because the read failed.

### P2 — Exceptional download path omits Blob URL/anchor cleanup

**Location:** `pilot.js:258–260`.

Normal download removes its anchor and schedules URL revocation after one second. However, cleanup is after `a.click()` without `finally`.

**Executed controlled-browser-branch probe:** a normal synthetic click scheduled and executed one URL revocation. Replacing the click with a throwing DOM stub caused the download helper to throw before any revocation timer was scheduled. Anchor removal is likewise not reached.

This demonstrates an exceptional-path resource leak, not a proven ordinary Chromium failure, XSS path or cross-tenant leak. Object URLs already handed to a successful download are also intentionally usable briefly before revocation; revocation cannot erase an exported file.

**Recommendation:** protect anchor removal and URL-revocation scheduling with `try/finally`; retain an appropriate download-completion delay. Add a throwing-click cleanup regression. The existing suite injects a download callback and does not itself execute this browser helper.

## Verification actually performed

Command from integration checkout `atlasiq-loop`:

```sh
node --test tests/frontend-pilot-portal.test.cjs
```

**Actual result: 21 passed, 0 failed, 0 skipped; 141.573333 ms total**, exit 0.

Additional inline Node/VM probes reused only the test harness's preamble and actual portal module, with synthetic objects and injected fetch—no server or network request:

- **11 assertion scenarios completed:** late A-login response after logout/B-login; JSON and Blob completion races; five invalid timestamp/quantity combinations; save-success/read-failure reproduction; normal browser-helper URL revocation; throwing-click cleanup reproduction.
- **Two strengthened race scenarios completed separately:** explicitly asserted the JSON decoder or Blob decoder had been entered and remained pending *before* logout, then released the old body afterward. Both left the account label empty, runway hidden, error list clear and download count zero.
- The first extra-probe harness run did not complete because its logout fixture accidentally shared an unresolved body promise. It exited without a completion result and is not counted as a pass. Corrected fixtures plus a watchdog completed the runs reported above.

## Bounded review conclusions

| Area | Evidence and conclusion |
|---|---|
| Authentication/session failure | Bootstrap uses only the pilot session endpoint. Current 401 clears tenant identity, forms, file selection, options and reading. Login errors remain actionable; password input is cleared. Client state does not replace server authentication. |
| Generation/selection isolation | `clearTenant` advances both generations and aborts pending requests. Site changes clear the previous reading/export. Guards run after fetch and JSON/Blob decoding. Existing tests and extra delayed-body probes rejected obsolete data and downloads. Late A login did not replace B identity. |
| Logout ordering | Logout invalidates local state immediately and uses an operation counter so an older mutation cannot unlock login while logout is pending. Revocation failure is explicitly unconfirmed and retryable. Browser cancellation is not rollback of an accepted server write. |
| Scope checks | Returned reading tenant and site must match current principal/selection before render. This is a useful frontend guard, not proof that every backend query/export enforces tenant scope. |
| XSS/text handling | Dynamic account labels, options, errors, timestamps and assumptions use `textContent` or DOM creation. No HTML interpolation sink, browser-storage persistence or dynamic script insertion was found in these assets. Existing malicious-markup error tests run with an `innerHTML` setter that throws. |
| Export | Fixed pilot endpoint with encoded site ID, same-origin authenticated fetch, CSV content-type check and generation/selection checks before download. Normal browser-helper cleanup was exercised separately; exceptional-path finding above remains. Downloaded files are outside logout's memory-clearing guarantee. |
| Manual/CSV errors | Server field/row errors render as text. Prior calculation is cleared before mutation. Empty/oversized/non-UTF-8 file rejection occurs before upload. Server remains responsible for full CSV validation, 500-row bound and atomic persistence. Timeout wording acknowledges uncertain save outcome; repeated uploads are explicitly not idempotent. |
| Measurement clock | Absolute reserve time derives from `measured_at + hours`, not import/fetch/current time. No elapsed-time decrement is applied. Missing/invalid/overflow timestamps and invalid hour values do not fabricate an absolute reserve timestamp. Zero hours remains meaningful. |
| Future/stale readings | Server stale flag, missing/invalid clock, future measurement and age over 24 hours produce warnings. Periodic freshness handling updates warnings, not the calculated runway. Numeric output remains a labelled historical/assumption-based calculation, not “fuel left now.” Backend acceptance/order policies are outside this pass. |
| No legacy fallback | Portal source uses only `/api/pilot/` fetch suffixes. HTML loads its own JS/CSS, not legacy modules. Existing tests enforce no legacy API names, shared-token login, storage APIs or HTML sinks. Lead's separate browser report records zero legacy mining/v1 requests; this reviewer did not independently recapture traffic. |
| Presentation | Labels, role/live error/status regions, focus styles and responsive rules are present in source. This is not a visual, screen-reader, mobile, contrast or accessibility certification. |

## Limits and recommended checkpoint

Lead Chromium smoke evidence was read, not rerun or claimed as this reviewer's observation. Its successful manual/import/export/logout/account-switch flow does not establish every race, actual CSV correctness, secure production cookies, HTTP isolation, source permissions, privacy handling or restore readiness.

No browser automation, screenshot capture, live HTTP request, production session, full frontend suite or Python suite was run in this task. Mocked races cannot prove browser cookie-header ordering or server mutation cancellation. Failed server logout leaves revocation unconfirmed; closing a browser is not evidence of server-side revocation.

**Recommendation:** accept only this bounded frontend review with the two P2 items tracked. Keep the HTTP security/clock blockers and final integrated tests separate and open until their owners provide independent acceptance. No deployment or real-data onboarding approval follows from this report.

## Final independent re-review

Both P2 findings are **closed at the rechecked snapshot**:

- **Save/follow-up failure:** `pilot.js:158–189,214–230` propagates a loaded/failure outcome, preserves generation checks and distinguishes a persisted reading from failed sites/runway retrieval. The shared action error path also recognises a post-save load error. New regressions at `frontend-pilot-portal.test.cjs:173–215` cover sites and runway 503/401 responses, hidden calculation/export, account clearing on 401 and exactly one write rather than an automatic resubmission.
- **Download cleanup:** `pilot.js:273–282` now uses nested `finally` blocks. Anchor removal is attempted after click failure; URL revocation is scheduled even if removal throws. The actual helper regression at `frontend-pilot-portal.test.cjs:218–237` exercises normal, throwing-click and throwing-remove paths and invokes the scheduled revocation callback.

Independently reran:

```sh
node --test tests/frontend-pilot-portal.test.cjs
```

**24 passed, 0 failed, 0 skipped; 94.56225 ms total**, exit 0. The owner's reported 74-test full-frontend count was not independently rerun in this bounded pass.

Current SHA-256 values:

- `pilot.js`: `0fac332c14d347ef351fcde630394418c9be3269c4394ae29038135cc919ef1c`
- `frontend-pilot-portal.test.cjs`: `2996baba00146851a3b673634c0db47dcbb6cd64a99af0949c929971acde6a73`

The final HTTP review separately reports closure of its original blockers; see [independent HTTP review](http-independent-review.md), final resolution section. Those HTTP tests were not rerun here. Earlier “keep open” recommendations above describe the original checkpoint, not the current disposition.

### Final bounded public-delta privacy check

Read-only scan against fixed base `2f259d576afc2fb3498c4a7ba1c7ff7a4dea4bc0` inspected **47 UTF-8 text paths** from **22 tracked-delta paths plus 26 untracked paths**. One binary screenshot was excluded from content scanning. For tracked files, patterns were checked on added lines; untracked text was checked in full.

- No configured provider-token/private-key, personal-profile, phone-pattern or private-contact-name matches were found. Contact-name comparisons used private source keys in memory; identifiers were not emitted.
- Email-like matches were reserved example/test-domain fixtures only. One quoted password-assignment candidate was confined to a frontend test fixture; no candidate value was printed.
- No runtime database/private outreach artifact path or new deploy/workflow delta was found.
- The private data-handling draft was **not staged**. Its non-publication designation remains a gate; broad staging must not silently include it.
- The private buyer artifact and outreach directory were absent from the tracked tree.

This is a bounded pattern/delta check, not full history, entropy analysis, arbitrary PII detection, archive/image inspection or publication approval. Existing remote author names were not classified as newly copied contact data. No credential validity checks, external requests or repository edits beyond the two assigned review reports were performed.

**Final verdict:** scoped frontend pass; both P2s resolved. Preserve prototype/data-handling/deployment gates and obtain final-tree integration acceptance before any release or real-data onboarding.
