# Isolated pilot reading portal

## Scope and safety

`/pilot` is a separate frontend for provisioned per-user accounts and their
tenant-scoped stored readings. It does not reuse the synthetic demo's state,
navigation, assessment engine or shared workspace-token login.

**Prototype, synthetic test accounts/readings only. Do not enter real customer
operational data until the security, privacy, backup and release gates are
approved.** No customer deployment, production readiness, supply guarantee,
savings, prediction or operational instruction is established by this UI.

The original `/?pilot=1` remains a different, explicitly synthetic **demo**.
Nothing in this increment makes that legacy view tenant-backed.

## Files and server handoff

- `corridor_lifeline/dashboard_assets/pilot.html`
- `corridor_lifeline/dashboard_assets/pilot.js`
- `corridor_lifeline/dashboard_assets/pilot.css`
- `tests/frontend-pilot-portal.test.cjs`

The HTTP lane owns registration of `GET /pilot`, replacing
`__MINING_TOKEN__` in HTML with the existing CSRF token, and serving
`/assets/pilot.js` and `/assets/pilot.css`. The CSRF token is not an
authentication secret; account passwords and session tokens are never
embedded in these assets.

The portal uses the [pilot HTTP contract](pilot-api-wiring.md):

| Action | Endpoint |
| --- | --- |
| Session bootstrap | `GET /api/pilot/session` |
| Per-user sign-in | `POST /api/pilot/login` with `{email,password}` |
| Sign-out/revocation | `POST /api/pilot/logout` |
| Stored sites | `GET /api/pilot/sites` |
| Manual reading | `POST /api/pilot/readings` |
| Raw UTF-8 CSV | `POST /api/pilot/readings/import` |
| Reading-based runway | `GET /api/pilot/sites/{encoded_site_id}/runway` |
| Site CSV attachment | `GET /api/pilot/sites/{encoded_site_id}/export.csv` |

All calls use same-origin cookie credentials. POST calls carry the HTML
meta CSRF value in `X-AtlasIQ-Token`. The portal calls no `/api/mining/*`,
`/api/v1/*`, `/api/login`, provider, model, collector or demo endpoints.
It loads no legacy frontend modules. Site identifiers are URL-encoded, not
treated as paths. Account provisioning remains an out-of-band server-admin
operation; there is no account creation or secret configuration form.

## User flow

1. Normal signed-out bootstrap shows the per-user sign-in form, without a red
   error alert. Failed login, lockout, service errors and later session loss
   show actionable text errors.
2. The signed-in account/tenant is visible. Empty tenant sites show “No readings
   imported”; no example readings, timestamps or stock values are generated.
3. Add a manual reading using canonical litres, litres/hour and timezone-bearing
   ISO timestamps, or import a test CSV. Optional delivery fields must both be
   supplied or both left blank. The server validates all quantities and rows.
4. CSV input is rejected locally when empty, over 1,000,000 bytes or invalid
   UTF-8. The server enforces its 500-row limit and atomic all-row validation.
   Field and row errors, including row numbers, render as text. A rejected
   import never produces a success message or reloads sites as though saved.
   There is no cross-upload duplicate detection/idempotency in the inspected
   store: re-importing an accepted file creates new records. Duplicate
   site/measurement rows within one file are a separate parser validation.
5. Select a stored site to inspect its latest returned reading, calculation
   assumptions and source. Download that site's tenant-scoped CSV through
   authenticated fetch, then a local Blob attachment.
6. Sign out clears all local tenant forms, file selection, site options,
   account label, visually hidden runway summary and reading from the DOM
   immediately. Server revocation failure is
   explicitly unconfirmed and has a retry control.

## Clock semantics and honest output

Per [claims C01–C03](pilot-claims-register.md), the hero shows **hours from
`measured_at` to minimum reserve at supplied constant burn, without delivery**.
It is **not remaining time now**. No elapsed-time decrement is calculated.

- The measurement time is prominent, with its original timezone-bearing value.
- The absolute reserve time is `measured_at + hours_to_reserve`, displayed in
  AWST and UTC; it is never based on import, fetch or current-browser time.
- Missing/invalid timestamps do not become epoch dates. Zero hours is a valid
  threshold; missing hours remain unavailable, not zero.
- Missing timestamps, future measurements, server-marked stale readings and
  measurements older than 24 hours have visible warnings. A periodic local
  freshness check updates only that warning, never the numeric runway.
- A confirmed-delivery extension is separate and shown only if returned.
  Confirmation is a supplied flag, not supplier verification. An absent
  extension does not imply continuous supply or a confirmed delivery.
- The server's runway-first **headline** is displayed in `#runway-headline`
  under the hours hero, and the deterministic **options** list is displayed in
  `#runway-options` / `#runway-options-list` with the active parameter summary
  and the cost/feasibility note in `#runway-options-parameters`. Each option
  shows its summary and data still needed; no supplier names, prices, costs or
  feasibility claims are invented (`cost/feasibility not modelled — operator to
  confirm`). Stale, future-timestamp and at/below-reserve headline variants are
  rendered as returned text. Both sections stay hidden when an older server
  response omits them, and both clear immediately on logout.
- Import time, source, reading ID, stock, reserve and supplied constant burn
  remain visible. Importing does not refresh a reading's measurement clock.

## State isolation and error handling

Session loss and logout invalidate the account generation and abort pending
requests. Site changes invalidate selection generations and clear the old
runway/export before loading. Responses are checked after fetch and body
decoding. Old responses, old network errors, slow CSV file reads and late
exports cannot populate a new site/account or download another selection.
Returned tenant/site mismatches hide the reading and disable export.

Password inputs are cleared after capture and login completion. No account
data, passwords, raw session tokens or readings are written to browser storage.
Untrusted values are rendered with `textContent` and DOM node creation, never
HTML interpolation. Export requires an actual CSV response.

Client behavior is not the tenant authorization boundary. Backend isolation,
cookie/Host/Origin/CSRF controls, provisioning, storage protections, audit and
independent security review remain mandatory. Browser request cancellation
cannot roll back a server-accepted mutation; after an uncertain timeout,
refresh stored sites before retrying an import.

## Accessibility and narrow-screen hardening

The portal markup and assets include bounded accessibility safeguards; they
are not a WCAG conformance claim or a substitute for assistive-technology
testing.

- Landmarks are top-level `header`, `main#main` (focus target for the skip
  link) and `footer`, with one `h1` followed by section `h2` headings.
- Every input/select has an explicit `for`/`id` label; groups use
  `fieldset`/`legend`. Login email uses `autocomplete="email"` and password
  `autocomplete="current-password"`.
- `#portal-status` is a polite atomic status region. `#portal-errors` is an
  assertive alert region and focusable error summary.
- Manual server field errors mark matching inputs with `aria-invalid="true"`
  and `aria-describedby="portal-errors"`, and focus the first invalid field.
  Errors without a single owning field (login, CSV rows, logout/export or
  load failures) focus the error summary. Errors never render as HTML.
- Focus moves to the main heading after session restore/login and successful
  logout, to the runway heading after a site reading loads, and to the error
  summary/field on failures. There are no custom focus traps; all controls
  are native inputs, buttons, selects, links or disclosure widgets.
- The runway heading is a programmatic focus target and `#runway-hours` is
  described by a visually hidden summary containing the `measured_at` value
  and the statement that this is not remaining time now.
- Portal CSS uses spacing/colour tokens, keeps form layouts single-column on
  narrow screens, removes rigid minimum widths, wraps long values, gives
  controls at least a 44 px touch target, disables animation/transition under
  `prefers-reduced-motion: reduce`, and keeps text/control colours above the
  tested AA contrast thresholds (including disabled controls).

## Local verification and remaining gates

UI-lane verification:

- `node --test tests/frontend-pilot-portal.test.cjs`: 30 tests passed.
- `node --test --test-reporter=dot tests/frontend-*.test.cjs`: 80 tests passed.
- `node --check corridor_lifeline/dashboard_assets/pilot.js`: passed.
- Scoped `git diff --check`: passed.

Tests use dependency-injected fetch and lightweight DOM doubles, not a real
browser. They cover signed-out bootstrap, network/session/login failure,
empty sites, clock semantics, invalid/stale/future timestamps, validation and
CSV row errors, bounded UTF-8 uploads, text-safe rendering, successful manual
save/export, cross-tenant response rejection, account clearing, out-of-order
site/401/network responses, file/export races, logout operation ordering, and
the accessibility contract (landmark/label/fieldset/live-region markup, focus
after login/logout/site load, error focus and `aria-describedby` association,
hidden runway summary text, reduced-motion and contrast tokens). DOM doubles
verify intended attributes and focus calls only; they do not establish real
browser layout, screen-reader announcements, keyboard traversal, focus
visibility or 390 px overflow. The lead's rendered-browser checks remain
required for those claims.

Independent review P2 follow-ups are covered by three additional regressions:
an accepted manual write followed by a sites/runway `503` or `401` reports
“saved, but loading failed,” keeps calculation/export unavailable, preserves
session clearing and never retries the write. The browser download helper is
executed directly in a VM to confirm anchor removal and delayed Blob URL
revocation even when clicking or removing the anchor throws.

The lead owns actual rendered-browser acceptance, screenshots, integrated HTTP
tests and final full Python regression. This lane makes no rendered-browser,
deployment, provider-call or production-isolation pass claim. Follow-up:
complete those checks on the final integrated tree; verify no prohibited
network requests, narrow-screen layout and actual CSV download contents.
