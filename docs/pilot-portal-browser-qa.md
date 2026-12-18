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
