---
name: atlasiq-cli
description: Drive the AtlasIQ pilot API from a terminal with scripts/atlasiq — typed commands and --json, no UI clicking and no invented API shapes. Use when an agent needs AtlasIQ health, pilot login/logout, sites, runway, readings, CSV import, export, or audit.
---

# AtlasIQ CLI (`scripts/atlasiq`)

`scripts/atlasiq` is a stdlib-only Python CLI for the **real** AtlasIQ API
operations in `docs/api/pilot-openapi.json` (`/api/health` and `/api/pilot/*`,
served by `corridor_lifeline/mining_server.py`). For mutating commands it first
fetches the public `GET /api/pilot/csrf` JSON bootstrap (`{"csrf_token":"..."}`,
a documented API operation; no session, cookie, or CSRF header required, and no
cookie is set). If an older server does not expose that JSON endpoint, it falls
back to the public `/pilot` HTML page's embedded `atlasiq-token` meta tag; that
`/pilot` page is a non-API fallback bootstrap, **not an API operation** in
`docs/api/pilot-openapi.json`. No credentials or session cookie are sent to
either bootstrap, and the CSRF token is never printed or logged. It replaces
clicking the pilot UI or guessing request shapes. It does not deploy, change
DNS, spend money, contact buyers, or handle real customer data.

## Hard limits (read first)

- **Always pass `--json`.** It is accepted by every command and subcommand, and
  is the stable interface for agents. Never scrape human output.
- **`--dry-run` before every write.** Run `readings add --dry-run --json` and
  `import <csv> --dry-run --json` first; dry-run sends no request and changes
  nothing. Only drop `--dry-run` after checking the payload/summary.
- **Synthetic/local data only in tests and exploration.** Do not enter or
  export real customer data without Jaydeane's explicit approval. Never put real
  fuel-operator data in test fixtures, commits, or shared logs.
- **No deployment, DNS, secret, spend, signup, provider-call, or buyer-contact
  actions.** This CLI only talks to an already-running AtlasIQ server you were
  given a URL for.
- **Secrets never appear in argv, env text, output, or committed files.** Login
  reads the password from a hidden prompt (or `--password-stdin` for
  automation), sends it once, and stores only the server session cookie in a
  `0600` file outside the repo. Never `cat`, print, log, or paste that file or
  the cookie. The CLI never prints the cookie.
- **No invented endpoints.** Only the commands below exist because those routes
  exist. There is no `delete` command in this CLI; site-reading deletion is an
  operator API action, not part of this skill.
- Runway output is deterministic arithmetic from the supplied measured reading,
  **not remaining time now** and not a prediction. Check `stale` and
  `measured_at`; do not present stale data as current.

## Setup

- **Server URL:** read from `ATLASIQ_URL`, e.g.
  `ATLASIQ_URL=http://127.0.0.1:8780 scripts/atlasiq health --json`.
  Default is `http://127.0.0.1:8780` (the repo's local `mining_server` port).
  Use an origin only (scheme + host + optional port, no path/query); malformed
  origins are refused with a generic exit-2 usage error before any request.
  Plain `http://` is accepted only for loopback hosts (`localhost`, `127.0.0.0/8`,
  `::1`); for a public deployment use the configured `https://` origin.
- **Session file:** defaults to `~/.config/atlasiq/session.json` (`0600`),
  outside the repository. Override with `ATLASIQ_SESSION_FILE=/private/path`
  when needed; the CLI refuses paths inside the repo. The file remembers the
  base URL and is ignored if `ATLASIQ_URL` changes, so a cookie is never sent
  to a different server.
- Script is executable: `scripts/atlasiq ...` (or `python3 scripts/atlasiq ...`).

## Recommended agent flow

```bash
scripts/atlasiq doctor --json                 # server reachable? signed in?
scripts/atlasiq login --email you@example.com --json   # hidden password prompt
scripts/atlasiq sites --json
scripts/atlasiq runway SITE_ID --json      # headline first, then options; optional bounded flags
scripts/atlasiq readings list --site SITE_ID --limit 50 --offset 0 --json
scripts/atlasiq readings add ... --dry-run --json      # inspect first
scripts/atlasiq readings add ... --json                # real write
scripts/atlasiq import data.csv --dry-run --json       # inspect first
scripts/atlasiq import data.csv --json                 # real atomic import
scripts/atlasiq export --site SITE_ID -o export.csv --json
scripts/atlasiq audit --limit 200 --offset 0 --json
scripts/atlasiq logout --json
```

## Commands and exact syntax

Every command accepts `--json` (before or after the command/options).

| Command | Real route | Auth | Notes |
|---|---|---|---|
| `scripts/atlasiq doctor --json` | `GET /api/health`, then `GET /api/pilot/session` if a session exists | optional | Reports `server.reachable/status` and `auth.authenticated`. Exit `0` when the server is reachable even if not signed in; inspect `auth`. Exit `3` if unreachable; on unreachable, `doctor` still prints its diagnostic report on **stdout** (JSON object with `base_url`, `server.reachable:false`, `server.error`, `auth.authenticated:false`, `auth.reason:"server unreachable"`, or two human lines) with empty stderr — the one exit-nonzero command that does not use the stderr error envelope. |
| `scripts/atlasiq health --json` | `GET /api/health` | no | Liveness only (`status`, `mode`). Does not prove auth, data, or deployment health. |
| `scripts/atlasiq login --email EMAIL [--password-stdin] --json` | `GET /api/pilot/csrf` (JSON CSRF token; fallback `GET /pilot` meta) then `POST /api/pilot/login` | no | Hidden password prompt by default. `--password-stdin` reads one line from stdin for automation; never pass a password as an argument or env var. Stores `atlasiq_pilot_session` in the `0600` session file. Never prints the cookie. Exit `4` on bad credentials. |
| `scripts/atlasiq logout --json` | `GET /api/pilot/csrf` (JSON CSRF token; fallback `GET /pilot` meta) then `POST /api/pilot/logout` | session | Revokes the server session and removes the local session file. Idempotent if no local session. |
| `scripts/atlasiq sites --json` | `GET /api/pilot/sites` | session | Own-tenant sites with reading counts and latest timestamps. |
| `scripts/atlasiq runway SITE [--delivery-advance-hours N] [--safety-buffer-hours N] [--topup-litres N] [--target-runway-hours N] [--burn-reduction-pct N] --json` | `GET /api/pilot/sites/{site_id}/runway` | session | Prints the runway-first `headline` first (never a score), then latest own-tenant reading + `stale`, `measured_at`, `runway.hours_to_reserve`, `hours_to_empty`, assumptions, and `options` (do nothing, bring delivery forward, capacity-checked top-up, burn curtailment, combined) with hours gained, new reserve-breach time, assumptions and data still needed. Flags forward bounded query parameters; `422` → exit `5`. `404` → exit `5`. |
| `scripts/atlasiq readings list [--site SITE] [--limit 1-500] [--offset 0-100000] --json` | `GET /api/pilot/readings?site_id=&limit=&offset=` | session | Own-tenant readings. Server defaults limit `100`, offset `0`; max limit `500`, max offset `100000`. Flags validate strict ASCII unsigned integers locally; invalid/out-of-range values fail with exit `2` and send no request. |
| `scripts/atlasiq readings add --site-id S --measured-at ISO --tank-capacity-l N --fuel-level-l N --burn-lph N --reserve-l N [--next-delivery-at ISO --next-delivery-l N --delivery-confirmed] [--dry-run] --json` | `POST /api/pilot/readings` | session | Canonical units only (litres, L/h). ISO timestamp **must include timezone**, e.g. `2026-12-18T06:00:00+08:00`. Actor comes from the session, never from the payload. `--dry-run` shows `payload` and sends nothing. Server validates; `422` → exit `5` with `errors`. |
| `scripts/atlasiq import CSV [--dry-run] --json` | `POST /api/pilot/readings/import` | session | CSV must be UTF-8, 1–1,000,000 bytes, template header: `site_id,measured_at,tank_capacity_l,fuel_level_l,burn_lph,reserve_l,next_delivery_at,next_delivery_l,delivery_confirmed`. Import is **atomic**: any row error rejects the whole file, nothing stored; `422` includes `row_errors` with row numbers. `--dry-run` only summarises header/bytes/rows locally and sends nothing. |
| `scripts/atlasiq export [--site SITE] [-o FILE] --json` | `GET /api/pilot/export.csv` or `GET /api/pilot/sites/{site_id}/export.csv` | session | Without `-o`, streams CSV to stdout (in non-JSON mode). With `--json` returns metadata (`filename`, `bytes`, `sha256`, `row_count`; plus `csv` only when no `-o`). With `-o`, writes the file. **Export is not read-only:** the server appends a `data_export`/`data_export_all` audit row. |
| `scripts/atlasiq audit [--limit 1-500] [--offset 0-100000] --json` | `GET /api/pilot/audit?limit=&offset=` | session | Own-tenant pilot audit `items` (newest first; server defaults limit `200`, offset `0`; max limit `500`, max offset `100000`; strict ASCII unsigned integer flags validated locally, usage error sends no request) and recent `auth_entries` (not paginated). |

`GET /api/pilot/csrf` is the public, Host-validated JSON CSRF bootstrap
documented in `docs/api/pilot-openapi.json`; it returns the same origin-bound
service token as the `/pilot` HTML meta tag and sets no cookie. No credentials,
session cookie, or CSRF header are sent to it. The `/pilot` HTML page (embedded
`atlasiq-token` meta) remains as an automatic fallback for older servers where
the JSON endpoint is unavailable; it is a non-API bootstrap, not an operation in
`docs/api/pilot-openapi.json`. Only mutating commands (`login`, `logout`,
`readings add`, `import`) fetch a CSRF token automatically; the token is never
printed or logged.

Commands that require an existing session file are shown in the Auth column:
`sites`, `runway`, `readings list`, real `readings add`/`import`, `export`, and
`audit`. `login` creates the session file; `health` and unauth `doctor` work
without one; `doctor` checks `/api/pilot/session` only when a local session file
exists; `logout` clears a local session if present and is idempotent; `--dry-run`
never contacts the server. If the server returns `401`, run `login` again; do not
retry writes blindly.

## Output and exit codes

- `--json` success: JSON on **stdout** with empty stderr.
- `--json` failure: JSON object on **stderr** with `error`, `exit_code`, and
  when present `status`, `errors`, `row_errors`, `detail`, `request_id`, and
  empty stdout. Single exception: `doctor` when the server is unreachable exits
  `3` but prints its diagnostic report JSON on **stdout** (no top-level
  `error`/`exit_code` keys) with empty stderr; `health` and other commands use
  the stderr error contract.
- Human mode prints concise text to stdout (errors go to stderr with empty
  stdout; `doctor` unreachable likewise prints its two-line diagnostic report
  to stdout with exit `3` and empty stderr). Never parse human text from an
  agent; always `--json`.
- Exit codes:

| Code | Meaning | Agent action |
|---|---|---|
| `0` | Success | Continue |
| `1` | Local/runtime error | Inspect error |
| `2` | Usage / bad command / invalid local input | Fix syntax or file path |
| `3` | Server unreachable (network/timeout/TLS) | Check `ATLASIQ_URL` / server availability; do not retry writes blindly |
| `4` | Not signed in / expired cookie / invalid credentials / forbidden | Run `login` again |
| `5` | Rejected by server: `400`, `404`, `409`, `422`, `429` | Read `error`, `errors`, `row_errors`; fix data or wait |
| `6` | Server `5xx` or invalid server response | Report/stop; do not assume the write succeeded |

## Auth handling details

- `login` fetches the CSRF token from the public `GET /api/pilot/csrf` JSON
  bootstrap (falling back to the `/pilot` HTML meta only if that endpoint is
  unavailable), posts JSON `{email,password}` to `/api/pilot/login` with
  `Origin` and `X-AtlasIQ-Token`, parses `Set-Cookie`, and writes the session
  file atomically with mode `0600`.
- Write commands (`login`, `logout`, `readings add`, `import`) automatically
  fetch a fresh CSRF token from `/api/pilot/csrf` (JSON primary; `/pilot` HTML
  meta fallback) and send `Origin` plus `X-AtlasIQ-Token`; you do not need to
  manage CSRF headers yourself. The token is public, origin-bound bootstrap
  material, not a session credential; never print or log it.
- `ATLASIQ_SESSION_FILE` must resolve outside the repo. Keep it private; do not
  copy it between machines or into logs/artifacts.
- No package installation is required or permitted for this CLI; it uses only
  the Python standard library.

## Response shapes to expect (for parsing)

- `sites`: `{"items":[{site_id, reading_count, latest_measured_at, latest_imported_at}], "count": n}`
- `readings list`: `{"items":[...], "count": n}`
- `readings add`: `201 {"reading":{...}, "audit":{...}}`
- `import`: `201 {"imported": n, "sites":[...], "readings":[...], "row_errors":[]}`
- `runway`: `{site_id, tenant_id, reading_id, measured_at, imported_at, measured_by, source, stale, future_clock_skew, as_of, runway:{hours_to_reserve, hours_to_empty, already_below_reserve, assumptions, optional hours_to_reserve_with_confirmed_delivery}, headline, options:{engine, unknown, parameters:{delivery_advance_hours, safety_buffer_hours, topup_litres, target_runway_hours, burn_reduction_pct}, baseline, reading, cost_feasibility_note, items:[{id, label, available, status, summary, hours_to_reserve, hours_gained, new_reserve_breach_at, latest_safe_arrival_at?, litres?, assumptions, data_still_needed, cost_feasibility}]}}`. Human output prints `headline` on the first line; cost/feasibility is never invented (`cost/feasibility not modelled — operator to confirm`).
- `audit`: `{"items":[...], "auth_entries":[...]}`

## Verification

Synthetic fake-server tests live in `tests/test_atlasiq_cli.py`; run them with
the project Python:

```bash
PYTHONDONTWRITEBYTECODE=1 OPENAI_API_KEY='' OPENAI_MODEL='' \
  /Volumes/Jay's\ SSD/Mac\ Files/codex-data/runtime-envs/atlasiq-platform/bin/python \
  -m unittest tests.test_atlasiq_cli -v
```

They use loopback only, synthetic `pilot@example.com` credentials, and temp
session files outside the repo.
