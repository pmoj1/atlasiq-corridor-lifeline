# Pilot portal — rendered local QA

18 December 2026. Actual Chromium browser against `http://127.0.0.1:8896/pilot`,
not DOM doubles. Disposable SQLite stores and two reserved-domain synthetic
accounts only; no production database, customer input, collectors or model calls.
This is local prototype evidence, not deployment or production signoff.

## Observed

1. Fixture A signed in using the per-user form; empty state showed no invented
   readings or runway.
2. Saved a manual test reading: capacity 500,000 L, level 185,000 L, burn
   4,200 L/h, reserve 50,000 L, measured `2026-12-18T08:00:00+08:00`.
   Rendered **32.14 hours from measurement**, modelled reserve threshold
   **19 December 16:08 AWST**, with explicit “not remaining fuel time now.”
   Import time was separately labelled and did not renew measurement freshness.
3. Uploaded a CSV with zero burn. UI displayed `Row 2: burn_lph must be positive`
   and atomic no-import error. Rejected site's name was absent from subsequent
   returned site choices.
4. Uploaded a valid CSV: one reading imported. Selected its site and observed
   the same calculation with `csv_import` provenance.
5. Activated site export. UI confirmed download; browser recorded a completed
   CSV download of **205 bytes**.
6. Signed out: prior tenant/site/runway/form state cleared. Signed into fixture
   B: no prior sites or `32.14 hours` result appeared.
7. Browser resource entries contained only portal assets and `/api/pilot/*`
   requests; **zero `/api/mining/*` or `/api/v1/*` calls**.
8. At 1,000 CSS pixels, document width equalled viewport width: no horizontal
   overflow. Rendered screenshot visually inspected for labels, calculation,
   account/site controls, forms and prototype notice.

## Evidence

[Rendered synthetic portal screenshot](screenshots/pilot-portal-synthetic-20261218.jpg)

SHA-256:
`82d21c84162e03231ddd42457dc4b18138e7fd8abd4a7a0fa720afc2f44e1094`

All displayed account/site/tenant/reading identifiers are disposable fixtures.
Screenshot is deliberately labelled synthetic; it is not a customer case study.

## Limits and harness observations

- Some scrolled pointer clicks failed Chromium location lookup before submission;
  inspected state, focused the same button and used Enter successfully. This is
  keyboard/browser evidence, not a claim that every pointer target was tested.
- A wait for the guessed text “CSV import completed” timed out; the actual
  successful UI said “Imported 1 test reading(s).” Inspected result instead of
  resubmitting, so no duplicate import was created.
- Initial unauthenticated session check showed an unnecessary error-style prompt;
  UI owner was assigned normal signed-out handling.
- Mobile/screen-reader coverage, expired-session races, production TLS/proxy,
  power-loss recovery and real customer data were not established by this browser
  run. Unit/HTTP tests provide separate evidence, not substitutes for these gates.
- Independent review subsequently identified HTTP audit/timestamp/future-date
  blockers. Their fixes and final regression status belong in the review reports
  and `agent-team/AGENT-COMMS.md`; this screenshot alone does not clear them.

## Post-fix browser rerun

Restarted the disposable service from the updated HTTP implementation and
reloaded assets without cache. Confirmed:

- Normal signed-out prompt, without the initial error-style message.
- Fresh fixture login, empty state and manual save again produced **32.14 h**
  with the measured-time warning; zero legacy API requests.
- Same-origin test POST of an observation one day in the future returned **422**;
  subsequent site list contained no rejected future site.
- Non-ASCII CSRF header returned controlled **403**, not a dropped connection.

These two rejection probes used browser `fetch` against the same disposable
server, not form controls. Audit/timestamp regressions are verified separately
by HTTP tests and independent review. No production or customer data was used.

After the final status/Blob-cleanup polish, reloaded assets without cache:
session restore, explicit site selection and **32.14 h** rendering passed;
logout completed and removed the previous site's name and runway. Again zero
legacy API requests. The disposable fixture service was stopped afterward.

## Wave 2 accessibility, mobile and header browser rerun (18 December 2026)

Rerun in real headless Chromium via the DevTools protocol against a fresh
disposable fixture at `http://127.0.0.1:8896/pilot` (synthetic reserved-domain
accounts, temporary SQLite stores; no customer data, provider calls, model
calls or deployment). The QA runner and screenshot remain local temporary
artifacts and are not committed. **32 checks passed, 0 failed.**

Observed in the rendered page:

- Correct landmarks (`header`, focusable `main#main`, `footer`), one `h1`,
  explicit `label[for]` for all 13 tested controls, four `fieldset`/`legend`
  groups, login `autocomplete=email`/`current-password`, polite atomic status
  and assertive focusable error summary.
- Skip link became visible at `top: 0` on focus (48 px high) and Enter moved
  focus to `main`; Tab moved email -> password -> Sign in; Enter signed in
  with the password cleared and focus placed on the main heading.
- Invalid manual reading (`burn_lph=0`) returned the atomic error, marked only
  `field-burn_lph` with `aria-invalid="true"` and
  `aria-describedby="portal-errors"`, focused that field, and showed a solid
  focus outline. Corrected submission rendered **32.14 hours** from
  measurement (not remaining time now), placed focus on `runway-title`, cleared
  field errors and left `stale-badge` hidden for the one-hour-old reading.
- The screen-reader summary was present in `.sr-only`, described `#runway-hours`,
  contained the normalised raw `measured_at` (UTC), displayed measurement time
  and “This is not remaining now”, and also stated no elapsed-time decrement.
- At a 390 CSS px mobile viewport: document and body scroll width were both
  390 (no overflowing element), all 18 visible controls/links/disclosure/label
  touch targets were at least 44 px high, and the form grid collapsed to one
  `358px` track with all cards inside the viewport. Under
  `prefers-reduced-motion: reduce`, transition duration was `0s` and animation
  name `none`.
- Invalid CSV (row 2, burn 0) was rejected atomically, the rejected site was
  absent, and focus moved to the error summary with a solid outline. Valid CSV
  imported one reading, reset the file input and listed both synthetic sites.
  Selecting the stored site re-rendered 32.14 h and focused the runway heading;
  the export control confirmed a tenant-scoped CSV download.
- Logout via keyboard returned focus to the main heading and removed prior
  tenant/site/runway text, options, form values and the hidden screen-reader
  summary from the DOM. Signing in as the second synthetic tenant showed only
  its empty state and none of the prior tenant's sites/readings.
- Only `/api/pilot/*` was requested (zero `/api/mining/*` or `/api/v1/*`).
  No runtime exceptions or console errors occurred; expected 401/422 responses
  for the signed-out/session and negative-test probes were logged by Chromium
  as resource errors. `/pilot` document headers included `Server: AtlasIQ`,
  `Permissions-Policy: camera=(), microphone=(), geolocation=()` and the
  existing CSP/no-store/nosniff controls, with **no** HSTS over plain loopback.

Limits: this is Chromium-only local evidence. It is not a screen-reader
announcement test (VoiceOver/NVDA not run), not an exhaustive pointer/touch
gesture test, not an axe/WCAG conformance audit, and not production TLS/proxy
evidence. Independent review and release gates remain separate.

A lead review found one gap after the lane handoff: the newly added
`runway-sr-summary` was not cleared by `clearReading()` on logout. That was
fixed (`pilot.js` now clears it), a DOM-double assertion was added, and this
browser run confirmed the hidden summary is empty after logout before the
tenant switch.
