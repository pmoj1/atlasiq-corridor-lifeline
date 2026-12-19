# AtlasIQ operations and monitoring runbook

**Status: operator checklist and procedure, not a report that monitoring exists.** As of 19 Dec 2026 the app has no uptime alerting, error tracking, status page or cost alerts configured and writes no application access log (see [Gaps and honest status](#10-gaps-and-honest-status-audit-7)). Nothing in this document deploys, signs up for a service, spends money, changes DNS or secrets, runs a restore, or contacts a customer. External accounts and live checks are founder actions. Hosted service facts come from [deploy/render/README.md](../deploy/render/README.md): Render web service `atlasiq-cloud` (`srv-dceiqbt9fdbs73f92gj0`), Singapore, `0.5c-512mb`, one instance, 1 GB persistent disk at `/var/data`, app data in `/var/data/atlasiq`; last documented app deploy 14 Dec 2026 (`13aa631`), later commits not proven live. Pilot-only mode and checks are in [pilot-deployment-checklist.md](pilot-deployment-checklist.md).

## 1. Health and readiness checks — what each proves

| Check | Expected | What it proves — and does not prove |
| --- | --- | --- |
| `GET /api/health` | `200 {"service":"AtlasIQ mining demo","status":"ok","mode":"synthetic"}` | Only that the HTTP process answers and passes Host validation. It does not check SQLite, disk, collectors, Chief, workflow worker, source freshness, model spend or the running commit. `mode: synthetic` is a static label. Public in both modes; safe to probe without a token (never put tokens/cookies/query strings in the URL). |
| `GET /api/v1/health/ready` | `200` with `status: ok` when `mining.sqlite3` ledger schema is ready, `503` `not_ready` otherwise | Legacy typed-API readiness for the **single-demonstration mining ledger** (`workspace: single-demonstration`, `tenant_isolation: false`). Requires the shared-token gateway when a token is configured, and returns **`404` when `ATLASIQ_PILOT_ONLY=true`** — it is not pilot readiness. It does not check `auth.sqlite3`, `pilot.sqlite3`, background workers or source collectors. |
| `GET /api/pilot/session` | `401` without a pilot cookie; `200` with a valid pilot session | Pilot session validity only; not worker/source health. Use after login or restart to confirm pilot auth is up. |
| Render platform state / logs | No crash loop; expected revision; disk/instance metrics normal | Process/deploy/disk events only; app suppresses access logs, so it is not a request log. |
| Source / worker status | Only while in demo mode and authenticated: `/office/` or typed API views | Collector freshness, Chief worker and workflow scheduler state. In pilot-only mode those surfaces return `404`; check Render logs/platform events instead. `/api/health` alone never proves collection or worker health. |

Last external check recorded in docs: 18 Dec 2026, `GET https://atlasiq-cloud.onrender.com/api/health` → 200, protected routes → 401. Treat that as a point-in-time observation, not live monitoring.

## 2. Alerting to set up (founder action; none configured yet)

1. **Uptime:** in Render notifications and/or an external uptime monitor, probe `https://<exact-production-origin>/api/health` from at least one region outside Render. Alert the founder's phone/email on non-200, timeout or TLS failure; require two consecutive failures to avoid restart noise. Do not probe authenticated routes or include credentials.
2. **Errors and deploys:** enable Render deploy/instance failure notices (build failed, service crashed, restarted, disk/usage warning). Automatic deploys are off; deploy reviewed revisions explicitly.
3. **Spend:** set Render billing alerts and an OpenAI project usage limit. Keep `ATLASIQ_CLOUD_AUTO_AI=false` unless explicitly approved. `ATLASIQ_CLOUD_DAILY_ATTEMPTS` is an attempt cap (1–24), not a monetary budget, and does not cover every legacy AI path (section 7).
4. **No silent sign-up:** choosing Sentry/UptimeRobot or another provider is a founder decision. Until one is live, monitoring is manual.

## 3. Pilot-only flag verification steps for a future deploy

Run only as part of an approved future deployment; **no deployment or live verification was done here**. Render's current `ATLASIQ_PILOT_ONLY` value is unknown/unverified.

1. **Before deploy:** in Render's secret manager confirm `ATLASIQ_PILOT_ONLY=true` (strict literal `true`/`false`; any other value fails startup closed), `ATLASIQ_CLOUD_AUTO_AI=false` unless approved, a valid HTTPS origin, and `ATLASIQ_ACCESS_TOKEN` of 32–1024 printable characters. The Blueprint default is `false`; a real pilot must override it to `true`. Provision pilot accounts with `python -m corridor_lifeline.pilot_admin --data-dir <data-dir> create-tenant --name "..."` then `create-user --tenant-id ten_... --email ...` (hidden password prompt, minimum 12 characters).
2. **After deploy, with `ORIGIN=https://<production-origin>` and a valid Host (curl sets it from the URL):**

   ```bash
   curl -sS -o /dev/null -w '%{http_code}\n' "$ORIGIN/api/health"                  # expect 200
   curl -sS -o /dev/null -w '%{http_code}\n' "$ORIGIN/"                            # expect 200 (pilot login UI)
   curl -sS -o /dev/null -w '%{http_code}\n' "$ORIGIN/api/pilot/session"           # expect 401 without cookie
   for p in /office/ /office/index.html /api/mining/demo /api/v1/sites \
            /api/v1/health/ready /api/v1/workflows/registry \
            /api/v1/workflows/executions/x/stream /evidence-replays \
            /sissingue-replay /reroute-demo /api/historical-replays; do
     curl -sS -o /dev/null -w "$p %{http_code}\n" "$ORIGIN$p"                      # expect 404
   done
   curl -sS -X POST -o /dev/null -w '%{http_code}\n' "$ORIGIN/api/login"           # expect 404
   ```

   Blocked GET/POST paths must return `404` with an error body `{"error":"Not found","request_id":"<id>"}` (A8 added the matching `request_id`; the `X-Request-ID` header carries the same value) regardless of shared or pilot cookies; `/assets/mining.js` and `/assets/mining.css` remain 200 (replay-specific asset prefixes return 404).
3. **Pilot flow through the browser or curl with the page CSRF token/origin:** login `POST /api/pilot/login` → 200 + `atlasiq_pilot_session` cookie (HttpOnly/SameSite Strict); `GET /api/pilot/session` → 200; `GET /api/pilot/sites`; `POST /api/pilot/readings` (manual) → 201; CSV `POST /api/pilot/readings/import`; `GET /api/pilot/sites/{site}/runway`, `/api/pilot/export.csv` / `/api/pilot/sites/{site}/export.csv`, `/api/pilot/audit`; logout → 200 and session → 401. Pilot cookies must never unlock legacy surfaces (404 when flag on; 401 when flag off).
4. **Do not turn the flag off on a real pilot to "fix" 404s on legacy paths** — those 404s are the intended block. Keep a screenshot/record of the checks and record the deployed commit hash. If any blocked path returns 200/401 instead of 404, treat as a release blocker and roll back (section 8).

## 4. Auth and pilot audit data: where it lives and how to review it

Data directory is `ATLASIQ_DATA_DIR` (cloud `/var/data/atlasiq`; local default `output/mining`). Three separate SQLite databases exist; pilot routes never read `mining.sqlite3`, and shared demo routes never read the pilot tables.

| File | Tables | Contents |
| --- | --- | --- |
| `auth.sqlite3` | `tenants`, `users`, `sessions`, `auth_audit` | Pilot tenants; accounts (`email`, PBKDF2 `password_hash` — never reviewable as plaintext, never copy hashes into chat); hashed session tokens/expiry/revocation; `auth_audit(at, event, user_id, tenant_id, detail)` with events such as `tenant_created`, `user_created`, `login_succeeded`, `login_failed`, `login_locked`, `tenant_access_denied`. `at` is Unix epoch seconds (UTC). `detail` is bounded text (e.g. `unknown_email`), never passwords/tokens. |
| `pilot.sqlite3` | `pilot_readings`, `pilot_audit` | Tenant-scoped readings (`tenant_id`, `site_id`, measured/imported timestamps, actor email, source, JSON payload) and `pilot_audit(id, at, tenant_id, actor, action, entity_id, detail)` where `at` is UTC ISO time, `actor` is the account email (PII), and actions include `reading_manual`, `reading_csv_import`, `data_export`, `data_export_all`. `detail` holds the audit record, which also includes the actor email. |
| `mining.sqlite3` | demo/Chief/workflow/legacy tables | Shared synthetic demo state. Not tenant-scoped; not read by `/api/pilot/*`. |

**Review options (read-only):**

- **Through the product (tenant-scoped):** after pilot login, `GET /api/pilot/audit` returns the caller's tenant `items` (pilot audit, newest first) and `auth_entries` (recent auth audit for that tenant only); `GET /api/pilot/export.csv` or `/api/pilot/sites/{site_id}/export.csv` exports readings/audit columns and records a `data_export`/`data_export_all` audit event. Another tenant's IDs return `404`.
- **Local / approved snapshot, stdlib-only, no network:**

  ```bash
  python scripts/ops_check.py --data-dir output/mining
  ```

  `scripts/ops_check.py` opens each database with SQLite `mode=ro` (never creates or migrates files, never calls the network), reports existence/size/integrity checks, tenant/user/active-session/reading/audit counts, safe env-flag state (`ATLASIQ_PILOT_ONLY`, `ATLASIQ_CLOUD_AUTO_AI` — states only, never secret values), and the latest auth/pilot audit events with actor emails replaced by an 8-character SHA-256 reference (detail JSON is not printed). It is a review aid, not a monitoring system.
- **Privacy:** `pilot_audit.actor`, export CSVs and reading records are customer/pilot confidential data. Do not paste emails, customer readings, tokens, cookies or password hashes into chat, tickets, commits or docs. Audit rows never contain passwords or raw session tokens; still treat them as restricted.

## 5. Backups — what exists and what is not backed up

- **What exists in the repo:** `python -m corridor_lifeline.mining_admin backup|restore` copies **one** SQLite file at a time via SQLite's backup API, checks `PRAGMA integrity_check`, refuses to overwrite an existing target, and reports the SHA-256 and `"encrypted": false`. Script source: `corridor_lifeline/mining_admin.py`. Example (local demo file):

  ```bash
  python -m corridor_lifeline.mining_admin backup --database output/mining/mining.sqlite3 --file /approved/encrypted-volume/mining-backup.sqlite3
  ```

- **What is not backed up by that command:** `auth.sqlite3` and `pilot.sqlite3` (all pilot accounts, sessions, readings and pilot/auth audit data). Cloud state spans all three files under `/var/data/atlasiq`: `mining.sqlite3`, `auth.sqlite3`, `pilot.sqlite3`. A single-file command does not cover the pilot data. The CLI output is unencrypted; never leave it on an unencrypted disk or commit it to the repo.
- **Unknowns — do not invent a backup:** no automated cloud backup, encrypted backup procedure, retention policy or offsite copy is documented or verified for this app; whether Render's persistent disk has provider snapshots enabled is unknown and not a tested restore. No cloud restore has been rehearsed. Task 11/A4 (Bianca) remains the owner for backups/terms. Until a verified encrypted backup procedure exists, state honestly that pilot data is not backed up.
- **What a real procedure must cover (not yet done):** a consistent copy of all three SQLite files (stop the service or use online backup), encryption at rest with key management, storage outside the service disk, tested restore steps and a recorded retention/deletion policy.

## 6. Restore procedure outline (do not run as part of this task)

1. Stop the cloud service or put it in maintenance so no writer is active; confirm no second process owns the data directory (`cloud_lock` and workflow lock).
2. Restore the backup files into an **isolated** new directory first — never over the live database. For a single file: `python -m corridor_lifeline.mining_admin restore --database /isolated/restore-check.sqlite3 --file /approved/encrypted-volume/<backup>.sqlite3` (refuses to overwrite an existing target; checks integrity). For cloud state, do this for `mining.sqlite3`, `auth.sqlite3` and `pilot.sqlite3` from the same backup set.
3. Start the app against the isolated copy and verify: `/api/health` 200, pilot login/session, sites/readings/runway/export/audit match expected data, and `PRAGMA integrity_check` returns `ok` for each DB.
4. Only after verification and founder approval, plan the cutover to the live data directory with a rollback copy retained. A snapshot or copied file alone is not a tested restore. Record what was restored and when (AWST) without customer data.

## 7. Common failure modes and first-response steps

| Failure | Symptoms | First response |
| --- | --- | --- |
| **Flag / config misconfiguration** | Startup exits before serving; logs mention `ATLASIQ_PILOT_ONLY`, `ATLASIQ_CLOUD_AUTO_AI`, `PORT`, `ATLASIQ_CLOUD_DAILY_ATTEMPTS`, origin or access token. `cloud_server.load_config` raises `ValueError`; local `mining_server` prints a parser error. | Flags accept only literal `true`/`false` (no `yes`, `1`, `TRUE`, empty). Check the Render env values (never paste secrets), fix to literal `true`/`false` or the valid range, redeploy. Do not disable pilot-only mode on a real pilot to clear errors. Note startup failure is fail-closed, so data is not exposed by the bad config. |
| **SQLite lock** | Requests return `503` (`Storage unavailable; no successful save confirmed` / pilot storage errors) or logs show `database is locked`; startup error that a cloud HTTP process already owns the data directory, or workflow lock contention. | Confirm only **one** Render instance and one HTTP process are running against `/var/data/atlasiq` (no horizontal scaling, no second service/worker on the same disk). Wait for any deploy/restart to finish; do not delete `-wal`/`-shm`/lock files or the DB. If a crash left the instance wedged, restart via Render and verify integrity on a copy if failures persist. |
| **SQLite corruption / integrity failure** | `PRAGMA integrity_check` not `ok`, `mining_admin` reports `Database integrity check failed`, repeated `sqlite3.DatabaseError` (`malformed`/`not a database`). | Stop the service to prevent further writes; preserve the three DB files and logs; run read-only `scripts/ops_check.py` against a copy. Restore from a verified backup into an isolated directory (section 6); if no verified backup exists, do not improvise writes to the live file and escalate to the founder. |
| **Disk full** | Writes fail (`503`/storage errors), deploys or backups fail, process restart issues, Render disk usage warning. | Check Render disk usage/metrics; stop non-essential growth (do not manually delete live SQLite/WAL files, `auth.sqlite3`, `pilot.sqlite3` or `mining.sqlite3`). Preserve/uploads a verified backup to approved storage, then expand disk or clean only non-data artifacts with founder approval; restart and verify `/api/health` plus pilot login. |
| **Node runtime missing** | Local/CI Python tests skip Node-dependent replay/finance tests; `node --test tests/frontend-*.test.cjs` cannot run. Not a production HTTP dependency (checked-in office assets are served by Python). | Restore a Node runtime (v22) for dev/CI; re-run both the full Python suite (expect 0 skips when Node present) and `node --test tests/frontend-*.test.cjs`. Do not report skipped Node tests as passed. Current Mac state (19 Dec ~00:30 AWST): Node binary missing; merged tree + A8 full Python run was 598 tests with 9 Node-dependent skips. The lead's Node-on-PATH run on pushed tree `50c74c7` (before +6 A8 tests) recorded 592 tests OK / 0 skipped and frontend 88 pass; A8 changed no frontend files. |
| **Expected pilot-only 404s** | `/office/`, `/api/mining/*`, `/api/v1/*`, shared `/api/login` or replays return `404` with `{"error":"Not found","request_id":"<id>"}`. | Expected when `ATLASIQ_PILOT_ONLY=true`; use `/api/pilot/*` and `/`. Check `ATLASIQ_PILOT_ONLY` state and verify the pilot routes; this is not an outage. |
| **TLS / custom domain** | `atlasiqco.com` certificate errors (audit 18 Dec). | Use the provider HTTPS origin (`atlasiq-cloud.onrender.com`) until the certificate/domain is fixed by the founder; do not claim the custom domain works. |

## 8. Security headers, request IDs and error logging (A8)

Implemented in `corridor_lifeline/mining_server.py` on both pilot and legacy responses (including gated 404s, protocol errors, JSON/HTML/assets/CSV and workflow SSE), merged with the continuation branch's earlier partial header work:

- **Headers on every response:** `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `Permissions-Policy: accelerometer=(), autoplay=(), camera=(), geolocation=(), gyroscope=(), magnetometer=(), microphone=(), payment=(), usb=()`; existing `Content-Security-Policy`, `Cache-Control: no-store` and `X-Frame-Options` (`DENY`, `SAMEORIGIN` only for the passive office shell) remain. `X-Request-ID` carries the per-request ID.
- **HSTS (conditional):** `Strict-Transport-Security: max-age=31536000; includeSubDomains` is sent only when `ATLASIQ_PUBLIC_ORIGIN` is configured with an `https://` scheme (the cloud config also rejects a non-HTTPS public origin; plain-HTTP/no-origin local development gets no HSTS). This matches the merged main header tests and is applied to JSON, HTML, assets, CSV and workflow SSE. `preload` is deliberately omitted (hard to undo, not requested); `includeSubDomains` covers only subdomains of the service host, not sibling `onrender.com` services.
- **Per-request ID:** 32-hex ID generated per request (also safe if HTTP keep-alive is ever enabled); returned in the `X-Request-ID` response header and, for JSON error responses (`status >= 400`), as `request_id` in the body. It is not added to successful JSON bodies. Logs and error bodies share the same ID so one user report can be matched to one log line.
- **Structured error log:** one JSON line per error response to stderr with exactly `{"request_id","route","status","error_class"}` (e.g. `NotFound`, `AuthenticationRequired`, `Forbidden`, `ValidationError`, `RateLimited`, `InternalServerError`, `StorageUnavailable`, or the unexpected exception class name for a caught 500). `route` is a template for known dynamic paths (`/api/pilot/readings/{reading_id}`, `/api/pilot/sites/{site_id}/runway|export.csv`, `/api/v1/workflows/executions/{execution_id}/...`), truncated to 160 chars otherwise. It never contains query strings, cookies, tokens, headers, request/response bodies, email addresses, customer/site IDs, stack traces or exception messages.
- **Deliberately omitted headers and why:** `Cross-Origin-Opener-Policy`, `Cross-Origin-Embedder-Policy` and `Cross-Origin-Resource-Policy` are not added in this slice because cross-origin isolation/embedding rules can break OpenFreeMap map tiles/workers or the self-hosted office shell and need compatibility testing; HSTS `preload` is omitted (hard to undo, not requested). `Permissions-Policy` is feature-restrictive while maps/workers remain allowed. No access log, Sentry/error tracking or stdout log shipping is added; stderr lines depend on Render's log capture (retention unknown).

## 9. Rollback and restart outline

- Automatic deploys are off. Roll back by deploying the last reviewed good revision/image from Render, keeping a compatible tested data backup; stop the new runtime before restoring data. Do not delete the disk to roll back code.
- Run one HTTP process per data directory; horizontal scaling and a second API process are unsupported (`cloud_lock` rejects a duplicate cloud owner).
- **Pre-A6 rollback hazard:** `ATLASIQ_PILOT_ONLY` was added in A6 (`882beb4`). Rolling back to a revision before that does **not** understand the flag and would expose legacy `/office/`, `/api/mining/*`, `/api/v1/*` and replay surfaces. For any pilot carrying real data, do not roll back before A6 unless access to legacy surfaces is blocked at the proxy or the data is removed, and get founder approval.
- `ATLASIQ_PILOT_ONLY=true` hides legacy API/UI surfaces but does **not** stop background collectors, Chief, the workflow scheduler or live-agent service from starting in the cloud runtime; keep `ATLASIQ_CLOUD_AUTO_AI=false` unless approved.
- Pilot sessions live in `auth.sqlite3` and survive a process restart on the same data; shared-token demo sessions are process-local and require signing in again. Verify `/api/pilot/session` and `/api/health` after restart/rollback.
- Backups/restore: see sections 5–6; neither cloud backup nor restore has been rehearsed. Custom `atlasiqco.com` hostname requires verified domain control and approval (certificate failing per 18 Dec audit).

## 10. Gaps and honest status (audit #7)

Still open unless separately implemented:

- No uptime/error/cost alerting configured; no status page; no Sentry/error tracker; no application access log (A8 adds per-request IDs, `X-Request-ID`, JSON error `request_id` and structured stderr error lines only — no request/access log and no log shipping verified).
- Headers after A8/merged main: Permissions-Policy, conditional HSTS (`https://` public origin only, `max-age=31536000; includeSubDomains`), X-Content-Type-Options, Referrer-Policy, existing CSP/X-Frame-Options; COOP/COEP/CORP and HSTS `preload` are deliberately omitted with reasons in section 8 and remain open if needed after compatibility review. `python:3.12-slim` base image tag is not pinned by digest.
- No `pip-audit` dependency scan result recorded; no load/soak test of the 512 MB Render instance with all workers (A9 adds only a stdlib loopback local pilot-server harness — see section 12); `/api/health` does not report build revision, real mode or last source check.
- Cloud backup/encrypted restore and rollback steps have not been rehearsed against the hosted service; automated/encrypted cloud backup remains open (task 11/A4).
- Live Render configuration of `ATLASIQ_PILOT_ONLY` is unverified; no deployment, DNS or secret change was made by this runbook.
- Support contact and escalation email are not yet published; founder to fill before any pilot onboarding (do not invent one in customer-facing material).
- Spend: legacy shared-token AI paths bypass the cloud attempt cap in demo mode; `ATLASIQ_PILOT_ONLY=true` blocks them with 404, but keep `ATLASIQ_CLOUD_AUTO_AI=false` and a monetary limit for pilot use. Source permissions (Open-Meteo free endpoint, VicEmergency geometry) remain unresolved for commercial use.

## 11. Verification (A7/A8/A9, 19 Dec 2026)

- `tests/test_ops_check.py`: **7/7 pass** — stdlib-only/no-network import check, missing data dir reported without creating files, seeded counts/audit summary with actor emails and reading values redacted, read-only mode leaves DB SHA-256 hashes and directory listing unchanged, invalid env flag values never echoed, corrupt DB exits 1, CLI JSON output. Script makes no network calls and never calls production.
- `tests/test_security_headers_logging.py`: **6/6 pass** — headers on pilot/legacy/error/asset surfaces, conditional HSTS when an HTTPS public origin is configured (plain-HTTP origin gets none; `max-age=31536000; includeSubDomains`, no `preload`), pilot-only 404 gating preserved with headers and body `request_id`, IDs unique per request and echoed in header/JSON error body, structured stderr lines contain exactly `request_id`/`route`/`status`/`error_class` with no secret, cookie, token, query, email, password, body or dynamic ID leakage, normalized routes, unsupported-method 501 and unexpected exceptions return JSON errors with safe error class. Existing merged/A1/A6 pilot tests updated for error `request_id` and pass.
- Full Python suite (merged tree + A8, 19 Dec 2026, Node absent locally): `PYTHONDONTWRITEBYTECODE=1 OPENAI_API_KEY='' OPENAI_MODEL='' <python> -m unittest discover -s tests` → **598 tests OK (9 skipped)**; the 9 skips are Node-dependent replay/finance tests because this Mac's Node binary is missing. The lead's Node-on-PATH run on pushed tree `50c74c7` before A8 recorded **592 tests OK (0 skipped)** and frontend **88 pass** (+6 new A8 tests = 598 total); A8 changed no frontend files and could not rerun Node locally.
- `tests/test_load_check.py`: **6/6 pass** — stdlib-only import check; nearest-rank percentile/error-count aggregation; empty summary; hermetic child environment (synthetic pilot-only settings, blank credentials, no inherited `PATH`); end-to-end CLI run starting the local pilot server on loopback with synthetic data, checking health/login/session/runway/CSV import/export counts/zero errors and asserting output excludes decoy secrets, cookies, tokens, emails, site IDs, reading values, paths and response bodies; out-of-range CLI limits rejected. A default manual harness run (`--concurrency 4 --rounds 2`) completed 44 requests with 0 errors against loopback and wrote only the JSON report.
- Full Python suite on the merged tree after A9 (19 Dec 2026, Node on `PATH`): `PYTHONDONTWRITEBYTECODE=1 OPENAI_API_KEY='' OPENAI_MODEL='' <python> -m unittest discover -s tests` → **604 tests OK, 0 skipped** (55.345s); `node --test tests/frontend-*.test.cjs` → **88 pass, 0 fail**; `scripts/export_openapi.py --check` matches; `py_compile` and `git diff --check` clean.
- A7/A8/A9 made no deployment, Render config change, alert sign-up, spend, DNS, secret, restore run or buyer contact. Live Render value of `ATLASIQ_PILOT_ONLY` remains unverified.

## 12. Local pilot load/smoke harness (A9, 19 Dec 2026)

`scripts/load_check.py` is a **stdlib-only local smoke/load harness**, not a production capacity test. It creates a disposable temporary data directory and home directory, provisions one synthetic pilot tenant/account with a random password, and starts the local pilot server (`python -m corridor_lifeline.mining_server`) on loopback (`127.0.0.1`, ephemeral port) with `ATLASIQ_PILOT_ONLY=true`, empty shared token/public origin, `ATLASIQ_CLOUD_AUTO_AI=false`, no `--monitor`, and empty `OPENAI_API_KEY`/`OPENAI_MODEL`. It also points `HOME` at the temporary directory so a saved local AI credential file is not loaded, and it does not pass the parent shell's environment to the server. The temporary data is synthetic only and is removed when the run exits.

**What it exercises**

1. Waits for `GET /api/health` and confirms the expected synthetic health payload; fetches the pilot page CSRF token.
2. Confirms the started server is really pilot-only by checking that a legacy surface (`GET /api/v1/sites`) returns `404 {"error":"Not found"}`. If that probe fails, the harness exits non-zero instead of reporting success.
3. Logs in concurrently (`POST /api/pilot/login`, one synthetic login per worker; the pilot login IP limiter is 20 requests/minute, so `--concurrency` is capped at 8). Each worker keeps its own session cookie in memory only.
4. Seeds one synthetic CSV reading into a synthetic site, then runs `--rounds` rounds per worker of: `GET /api/health`; `GET /api/pilot/session`; `GET /api/pilot/sites/load-site/runway`; `POST /api/pilot/readings/import` with a synthetic CSV row; and `GET /api/pilot/sites/load-site/export.csv`. Each operation is checked for the expected HTTP status and response structure.

**How to run**

```bash
python scripts/load_check.py
python scripts/load_check.py --concurrency 4 --rounds 2 --timeout 15
```

- Defaults: `--concurrency 4` (allowed 1–8), `--rounds 2` (allowed 1–20), `--timeout 15` seconds (allowed 1–60). The default run sends 4 concurrent logins plus 8 rounds × 5 operations × 4 workers = **44 requests** total (4 login + 40 workload).
- Use the project's Python environment (the same interpreter used for the test suite) if it is not the default `python` on `PATH`.
- Output is one JSON object on stdout. It reports per-operation and total `requests`, `errors`, `error_classes` (for example `http_500`, `timeout`, `connection_error`), and nearest-rank latency percentiles in milliseconds (`p50`, `p95`, `p99`, `max`). Exit code is `0` only when all expected operation counts are present and total errors are zero; otherwise it is `1` with a generic error code. The output deliberately contains no credentials, cookies, CSRF tokens, email addresses, site IDs, reading values, temp paths, request IDs or response bodies.
- Example output shape:

  ```json
  {
    "check": "atlasiq-local-loopback-load-check",
    "synthetic_data_only": true,
    "loopback_only": true,
    "pilot_only": true,
    "concurrency": 4,
    "rounds": 2,
    "operations": {
      "csv_export": {"requests": 8, "errors": 0, "error_classes": {}, "latency_ms": {"p50": 0.8, "p95": 1.4, "p99": 1.9, "max": 2.1}},
      "csv_import": {"requests": 8, "errors": 0, "error_classes": {}, "latency_ms": {"p50": 1.1, "p95": 1.9, "p99": 2.3, "max": 2.5}},
      "health": {"requests": 8, "errors": 0, "error_classes": {}, "latency_ms": {"p50": 0.3, "p95": 0.5, "p99": 0.6, "max": 0.7}},
      "pilot_login": {"requests": 4, "errors": 0, "error_classes": {}, "latency_ms": {"p50": 70.0, "p95": 95.0, "p99": 98.0, "max": 100.0}},
      "pilot_session": {"requests": 8, "errors": 0, "error_classes": {}, "latency_ms": {"p50": 0.5, "p95": 0.8, "p99": 0.9, "max": 1.0}},
      "runway": {"requests": 8, "errors": 0, "error_classes": {}, "latency_ms": {"p50": 0.7, "p95": 1.0, "p99": 1.2, "max": 1.3}}
    },
    "totals": {"requests": 44, "errors": 0, "error_classes": {}, "latency_ms": {"p50": 0.7, "p95": 70.0, "p99": 99.0, "max": 100.0}},
    "ok": true
  }
  ```

  (Latency numbers are illustrative only; actual results depend on the machine and load.)

**Limits — what it does not prove**

- It runs against one local loopback server process on the same machine; it does **not** test TLS, DNS, a reverse proxy, the Render runtime or 512 MB instance, multi-instance or multi-process SQLite contention, disk-full/backup/restore behaviour, or real network latency. Latency includes a fresh local connection per request and is not a production performance promise.
- It uses synthetic disposable data and a synthetic account only; no real customer data, provider/source calls, model calls, buyer contact or deployment is involved. It does not run the shared-token demo workload or workflow SSE streams.
- It exercises default local PBKDF2 settings for one account; it does not test account lockout, rate-limit exhaustion (concurrency is capped below the login limiter), tenant-switch/cross-tenant denial under load, or sustained soak behaviour. The login latency has only `--concurrency` samples (1–8), so its percentiles are coarse.
- It does not verify the deployed Render value of `ATLASIQ_PILOT_ONLY`; follow [pilot-deployment-checklist.md](./pilot-deployment-checklist.md) for any real deployment. It also does not close the `pip-audit`, base-image digest pin or full hosted load-test gaps; no packages were installed for it.
