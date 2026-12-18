# Pilot UI continuation QA — 18 December 2026

## Outcome

The existing runway-first **synthetic demo** remains intact. This increment
fixes missing-data presentation and scheduled-delivery inconsistencies; it
does **not** connect tenant readings to the frontend or establish pilot readiness.
No deployment, provider/model call, external message, purchase, commit or push
was performed by this lane.

## Changed files

- `corridor_lifeline/dashboard_assets/mining.js`
  - Missing/blank/null assessment timestamps cannot produce an epoch-based reserve
    date. Out-of-range date arithmetic also returns unavailable.
  - Missing fuel/reserve values remain unavailable, not zero; missing stock hides
    the fill, and missing reserve hides the reserve marker. Valid zero stock is
    still a zero.
  - Explicit `deliveries: []` means no scheduled delivery, matching
    `corridor_lifeline/mining.py`'s explicit-arrivals semantics. The hero does not
    fall back to legacy `delivery_hours`/`delivery_l`; a tanker-delay variation
    refuses that empty plan rather than saving an ineffective variation.
- `corridor_lifeline/dashboard_assets/mining.html`
  - Visible disclosure: “Per-user login and fuel CSV import are not connected to
    this view.”
- `tests/frontend-pilot-mode.test.cjs`
  - Four new behavior tests exercise the hero renderer, missing/invalid timestamps,
    finite/null/missing runway, stale/edited badges, missing tank values, explicit
    empty arrivals and failed scenario requests preserving existing state.
- This report.

## Verification actually performed

Working directory: shared integration checkout `atlasiq-loop`.

| Command | Actual result |
| --- | --- |
| `node --test tests/frontend-*.test.cjs` before edits | 46 passed, 0 failed |
| `node --test tests/frontend-*.test.cjs` after edits | 50 passed, 0 failed, 0 skipped |
| `node --check corridor_lifeline/dashboard_assets/mining.js` | Exit 0 |
| `git diff --check -- corridor_lifeline/dashboard_assets/mining.js corridor_lifeline/dashboard_assets/mining.html tests/frontend-pilot-mode.test.cjs` | Exit 0 |

The new renderer tests execute actual frontend functions against lightweight
DOM doubles in Node VM. **These are not real-browser rendering evidence.**
The lead owns the final rendered-browser acceptance pass; this lane did not
launch a browser or claim screenshot, layout, accessibility or visual QA.
The full Python regression suite is reserved for lead integration verification.

Existing tests also continue to verify restricted navigation, forbidden-module
startup guards, dirty-input gating, non-cumulative variations, preserved full-demo
navigation and the synthetic/prototype disclosures.

## UI vs backend integration readiness

Inspected the original sibling checkout's `docs/pilot-api-wiring.md` and the
shared HTTP owner's in-progress `corridor_lifeline/mining_server.py`.
The implemented/documented namespace is **`/api/pilot/*`**, not
`/api/v1/pilot/*`. Backend work is independently owned and was not edited here.
Its own tests/review must establish readiness; source inspection is not a pass
claim for that work.

The current `/?pilot=1` frontend still:

- Signs in using the **shared workspace token** through `POST /api/login`.
- Loads the synthetic scenario through `GET /api/mining/demo`.
- Saves what-ifs through `POST /api/v1/continuity/scenarios`.
- Uses legacy demo history/decision/briefing flows for Options and Briefing.
- Has no per-user login/logout, CSV/manual import, tenant site selection, stored
  reading runway or tenant CSV export controls.

It must not be described as backed by tenant readings. The footer and hero
retain synthetic data labels; no fresh measured-data status is fabricated.
Client-side hiding is not a server-side access-control boundary.

## Concrete next task for the lead

Build a separate tenant-data entry/state/rendering path with dedicated frontend
assets (and an agreed server HTML entry if needed), after the HTTP contract and
review stabilize. Do not repurpose the demo's assessment state.

Minimum flow using the existing contract:

1. Bootstrap only `GET /api/pilot/session`; `401` shows per-user login.
   `POST /api/pilot/login` accepts `{email,password}` with existing same-origin
   CSRF header. Never call `/api/login` or store passwords in browser storage.
2. Load `GET /api/pilot/sites`; an empty list shows “No readings imported” with
   manual/CSV controls, never demo data.
3. Submit manual readings to `POST /api/pilot/readings`, or raw UTF-8 CSV to
   `POST /api/pilot/readings/import` using the documented header/units. Display
   `422` field/row errors and atomic rejection; refresh sites only after success.
4. Select a tenant site and render
   `GET /api/pilot/sites/{encoded_site_id}/runway`. Keep `measured_at`,
   `imported_at`, `source`, `stale` and calculation assumptions separate.
   Per [claims register C01–C03](pilot-claims-register.md), label the result
   **“Hours from measured reading to reserve at supplied constant burn”**, not
   “fuel left now.” Show `measured_at` prominently and derive any absolute
   reserve time from **`measured_at + hours_to_reserve`**, never import/fetch time
   or the browser's current clock. A stale reading must remain visibly stale;
   do not decrement the value for elapsed time unless that is a separate,
   explicitly modelled and labelled estimate.
   `hours_to_reserve_with_confirmed_delivery` is optional, not a substitute for
   missing baseline hours. No tenant scenario/Options/Briefing endpoint exists
   in the inspected contract; do not invent one or reuse demo endpoints.
5. Export via `GET /api/pilot/sites/{encoded_site_id}/export.csv`; logout via
   `POST /api/pilot/logout` and clear tenant state. On `401`, site change,
   `404` or network error, invalidate visible runway/export state and pending
   responses; never fall back to synthetic values.

Acceptance: browser request tracing proves zero `/api/mining/*`, `/api/login`,
`/api/v1/continuity/*`, model or collector requests on that tenant surface;
test empty sites, expired session, failed/partial CSV, stale readings, missing
delivery extension, out-of-order site responses, logout and A-to-B sign-in
without retained A data. Provision only synthetic test accounts/readings until
the broader security/data-handling gates are reviewed.
