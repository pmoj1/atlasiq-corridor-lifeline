# Pilot UI ↔ `/api/pilot/*` integration (browser flow)

**Status:** implemented and merged to `main` (A3, 18 December 2026), verified locally; not deployed. See [pilot-mode-ui.md](pilot-mode-ui.md) for UI detail and [pilot-api-wiring.md](pilot-api-wiring.md) for the server contract.

```mermaid
flowchart TD
  A[Open /?pilot=1] --> B[GET /api/pilot/session]
  B -->|401 / error| L[#pilot-login-panel]
  L -->|POST /api/pilot/login| B2[Set-Cookie atlasiq_pilot_session]
  B2 --> C[Load pilot data]
  B -->|200 principal| C
  C --> D[GET /api/pilot/sites]
  D -->|no sites| E[Hero + workspace empty states]
  D -->|site selected| F[GET /sites/:id/runway + GET /readings?site_id&limit=50]
  C --> G[GET /api/pilot/audit]
  E --> H[renderPilotHero / renderPilotWorkspace]
  F --> H
  G --> H
  H -->|manual form| I[POST /api/pilot/readings JSON]
  H -->|CSV form| J[POST /api/pilot/readings/import raw text/csv]
  I -->|201| C
  J -->|201| C
  H -->|export links| K[GET /sites/:id/export.csv or /api/pilot/export.csv]
  H -->|sign out| M[POST /api/pilot/logout] --> L
```

## Endpoint use

| UI action | Request | Notes |
| --- | --- | --- |
| Check session on load | `GET /api/pilot/session` | `401` → login panel; other errors → login panel with generic error. |
| Sign in | `POST /api/pilot/login` `{email,password}` | JSON + `X-AtlasIQ-Token` CSRF header, same-origin. `401` (including locked accounts) → "Invalid email or password."; `429` → IP rate-limit message. |
| Sign out | `POST /api/pilot/logout` `{}` | CSRF header; client clears principal/sites/readings/audit and shows login. |
| Load sites | `GET /api/pilot/sites` | Selects latest site by `latest_measured_at`; empty list → honest empty states, no demo values. |
| Load hero | `GET /api/pilot/sites/{site_id}/runway` | Latest reading's deterministic runway, assumptions, `stale`, `measured_by`, `source`. |
| Load readings | `GET /api/pilot/readings?site_id={site_id}&limit=50` | Selected site only; table shows up to 50. |
| Load audit | `GET /api/pilot/audit` | `items` (pilot actions) + `auth_entries` (recent account events). |
| Save manual reading | `POST /api/pilot/readings` JSON | Field names match the CSV template; `delivery_confirmed` boolean. `422` → `#pilot-row-errors`. |
| Upload CSV | `POST /api/pilot/readings/import` raw `text/csv` | File read as text; `422` → row errors "Row N: …", no rows stored. |
| Export site / all | `GET /api/pilot/sites/{site_id}/export.csv`, `GET /api/pilot/export.csv` | Plain download links, shown only when readings exist; server writes export audit row. |
| Refresh | re-runs sites → runway + readings → audit | `#pilot-refresh`. |

## Client state and error handling

- State lives in `S.pilotPrincipal`, `S.pilotSites`, `S.pilotSiteId`, `S.pilotRunway`, `S.pilotReadings`, `S.pilotAudit` (`mining.js`). No pilot data is persisted to `localStorage`/`sessionStorage`; only the pilot-mode flag (`atlasiq.pilotMode`) is stored per tab.
- `pilotRequest()` sends `credentials: 'same-origin'`, adds the CSRF header on non-GET methods, and applies a 90 s abort timeout. JSON is parsed when present; non-JSON error bodies fall back to status-based messages.
- A `401` on any pilot request calls `pilotShowLogin('Your session has ended. Sign in again.')` and hides hero/workspace.
- Validation failures (`422`) are shown inline with the form status message; no optimistic values are rendered. After a successful save/import the data is reloaded from the server.
- Pilot mode never calls `/api/mining/*` or `/api/v1/*`, and does not load `/api/mining/demo`. The shared-token demo workspace (`/` without pilot flag) is unchanged.
- All dynamic strings are inserted with `textContent` or `createElement`.

## Boundaries

- Client-side UI integration only. `/office/` and agent/workflow APIs remain shared-token gated server-side; deployment, backups/encryption/residency/legal review and real customer data remain open.
- Verification is recorded in `docs/pilot-mode-ui.md`: Node frontend tests 58 pass (27 pilot tests), Python 503 tests OK, a Node vm + fake-DOM harness exercised login/dashboard/manual/CSV flows, and a HeadlessChrome 148 CDP browser QA pass passed 39/39 HTTP checks and 31/31 browser checks with 10 screenshots (login, hero, manual/CSV 422/201, export, audit, logout, demo mode unaffected). Two minor bugs found in that pass (mobile form grid cascade, account-event Unix-seconds rendering) were fixed; Safari/WebKit and axe/contrast remain unverified.
