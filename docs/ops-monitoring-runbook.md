# AtlasIQ operations and monitoring runbook

**Status: operator checklist and procedure, not a report that monitoring exists.** As of 19 Dec 2026 the app has no uptime alerting, error tracking, status page or cost alerts configured and writes no application access log (see [Gaps and honest status](#10-gaps-and-honest-status-audit-7)). Nothing in this document deploys, signs up for a service, spends money, changes DNS or secrets, runs a restore, or contacts a customer. External accounts and live checks are founder actions. Hosted service facts come from [deploy/render/README.md](../deploy/render/README.md): Render web service `atlasiq-cloud` (`srv-dceiqbt9fdbs73f92gj0`), Singapore, `0.5c-512mb`, one instance, 1 GB persistent disk at `/var/data`, app data in `/var/data/atlasiq`; last documented app deploy 14 Dec 2026 (`13aa631`), later commits not proven live. Pilot-only mode and checks are in [pilot-deployment-checklist.md](pilot-deployment-checklist.md).

## 1. Health and readiness checks — what each proves

| Check | Expected | What it proves — and does not prove |
| --- | --- | --- |
| `GET /api/health` | `200 {"service":"AtlasIQ mining demo","status":"ok","mode":"synthetic"}` | Only that the HTTP process answers and passes Host validation. It does not check SQLite, disk, collectors, Chief, workflow worker, source freshness, model spend or the running commit. `mode: synthetic` is a static label. Public in both modes; safe to probe without a token (never put tokens/cookies/query strings in the URL). |
| `GET /api/ready` | `200` with `service: AtlasIQ`, `status: ready`, `mode: pilot` or `synthetic`, `checks: {...}`; or `503` `not_ready` | A14 read-only readiness for the SQLite stores this process serves: pilot-only mode checks `auth.sqlite3` (`tenants`/`users`/`sessions`/`auth_audit`) and `pilot.sqlite3` (`pilot_readings`/`pilot_audit`) required tables and reports legacy `ledger: not_checked`; demo mode also checks the `mining.sqlite3` ledger schema. Returns `503` while shutting down or if a required read-only check fails. Public (Host-validated, no token/cookie), creates/migrates nothing, performs no provider work and exposes no paths or exception text. It does not prove background workers, source freshness, disk free space, alerting or the deployed Render revision. |
| `GET /api/v1/health/ready` | `200` with `status: ok` when `mining.sqlite3` ledger schema is ready, `503` `not_ready` otherwise | Legacy typed-API readiness for the **single-demonstration mining ledger** (`workspace: single-demonstration`, `tenant_isolation: false`). Requires the shared-token gateway when a token is configured, and returns **`404` when `ATLASIQ_PILOT_ONLY=true`** — it is not pilot readiness (use `/api/ready` for the pilot stores). It does not check `auth.sqlite3`, `pilot.sqlite3`, background workers or source collectors. |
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
   curl -sS "$ORIGIN/api/ready"                                                     # expect 200 status ready, mode pilot, checks auth/pilot ok; ledger not_checked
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

- **Preferred coherent pilot set (A14, 19 Dec 2026):** `python -m corridor_lifeline.pilot_backup backup --data-dir <data-dir> --backup-dir <new-dir>` snapshots `auth.sqlite3` and `pilot.sqlite3` (required) plus `mining.sqlite3` if present, all from the same invocation, through SQLite's online backup API. Each file is integrity-checked and hashed; the new directory gets mode-0600 files and a mode-0600 `manifest.json` (`format: atlasiq-pilot-backup`, `integrity: ok`, `table_count`, `user_version`, `sha256`, `encrypted: false`) containing no credentials, emails, readings or audit rows. It refuses an existing destination and cleans up partial output on failure, except that a `SnapshotPublishedError` keeps the verified published file and exits nonzero (inspect before retrying). For a coherent cross-database backup, quiesce/suspend writers for the snapshot invocation; the helper itself does not lock the service or stop writes. Script source: `corridor_lifeline/pilot_backup.py`. Example (use an approved private destination outside the repo and the 1 GB Render disk):

  ```bash
  python -m corridor_lifeline.pilot_backup backup \
    --data-dir "$ATLASIQ_DATA_DIR" \
    --backup-dir "/secure/backup/atlasiq/$(date -u +%Y%m%dT%H%M%SZ)"
  ```

  The backup is **unencrypted** (`encrypted: false`); move/copy it only to approved encrypted storage with key management, and never commit it. A synthetic disposable round-trip was run on 19 Dec 2026: snapshot -> `restore --backup-dir ... --target-dir <new-isolated-dir>` -> hashes and `verify_database` matched -> `scripts/ops_check.py` healthy -> isolated `MiningService` login, readings and audit returned the synthetic data. See section 11 for the exact tests and limits.

- **Single-file helper also exists:** `python -m corridor_lifeline.mining_admin backup|restore` copies **one** SQLite file at a time via SQLite's backup API, checks `PRAGMA integrity_check`, refuses to overwrite an existing target, and reports the SHA-256 and `"encrypted": false`. Script source: `corridor_lifeline/mining_admin.py`. Example (local demo file):

  ```bash
  python -m corridor_lifeline.mining_admin backup --database output/mining/mining.sqlite3 --file /approved/encrypted-volume/mining-backup.sqlite3
  ```

- **What is not backed up:** a single-file `mining_admin` run does not cover `auth.sqlite3` or `pilot.sqlite3`; use `pilot_backup` for the coherent pilot set. Cloud state spans all three files under `/var/data/atlasiq`: `mining.sqlite3`, `auth.sqlite3`, `pilot.sqlite3`. No automated cloud backup, encryption-at-rest helper, retention policy, offsite copy or provider snapshot restore is implemented or verified; whether Render's persistent disk has provider snapshots enabled is unknown and not a tested restore. No real cloud restore has been rehearsed. Task 11/A4 (Bianca) remains the owner for backups/terms. Until an approved encrypted off-host procedure exists, state honestly that production backup/encryption is not complete.
- **What a real procedure must still cover:** a schedule/automation, encryption at rest with key management, storage outside the service disk, a real authorized restore rehearsal on the hosted shape, and a recorded retention/deletion policy.

## 6. Restore procedure (synthetic drill tested; production restore not run)

1. Stop the cloud service or put it in maintenance so no writer is active; confirm no second process owns the data directory (`cloud_lock` and workflow lock).
2. Restore the backup set into an **isolated** new directory first — never over the live database. Exact preferred commands (brand-new target paths only; both refuse existing targets and verify hashes/integrity):

   ```bash
   python -m corridor_lifeline.pilot_backup restore \
     --backup-dir /secure/backup/atlasiq/<verified-stamp> \
     --target-dir /isolated/restore-check
   python scripts/ops_check.py --data-dir /isolated/restore-check
   ```

   For a single file, `python -m corridor_lifeline.mining_admin restore --database /isolated/restore-check.sqlite3 --file /approved/encrypted-volume/<backup>.sqlite3` also refuses to overwrite and checks integrity. If restoring all three databases manually from a backup set, do so from the same set.
3. Start the app against the isolated copy (loopback only) and verify: `/api/health` 200, `/api/ready` 200 `status: ready` with the expected `mode` and `checks`, pilot login/session, sites/readings/runway/export/audit match expected data, and `PRAGMA integrity_check` / `ops_check.py` report `ok`. On 19 Dec 2026 the `pilot_backup` path was proven only on a disposable **synthetic** copy: restore into a new temp directory, `ops_check.py` healthy, isolated `MiningService` login/readings/audit returned the seeded synthetic tenant's one reading and audit rows, and tampered/existing/missing-DB sets were refused without overwriting. That is a local synthetic drill, not a production recovery proof.
4. Only after verification and founder approval, plan the cutover to the live data directory with a rollback copy retained. A snapshot or copied file alone is not a tested restore. Record what was restored and when (AWST) without customer data.

## 7. Common failure modes and first-response steps

| Failure | Symptoms | First response |
| --- | --- | --- |
| **Flag / config misconfiguration** | Startup exits before serving; logs mention `ATLASIQ_PILOT_ONLY`, `ATLASIQ_CLOUD_AUTO_AI`, `PORT`, `ATLASIQ_CLOUD_DAILY_ATTEMPTS`, origin or access token. `cloud_server.load_config` raises `ValueError`; local `mining_server` prints a parser error. | Flags accept only literal `true`/`false` (no `yes`, `1`, `TRUE`, empty). Check the Render env values (never paste secrets), fix to literal `true`/`false` or the valid range, redeploy. Do not disable pilot-only mode on a real pilot to clear errors. Note startup failure is fail-closed, so data is not exposed by the bad config. |
| **SQLite lock** | Requests return `503` (`Storage unavailable; no successful save confirmed` / pilot storage errors) or logs show `database is locked`; startup error that a cloud HTTP process already owns the data directory, or workflow lock contention. | Confirm only **one** Render instance and one HTTP process are running against `/var/data/atlasiq` (no horizontal scaling, no second service/worker on the same disk). Wait for any deploy/restart to finish; do not delete `-wal`/`-shm`/lock files or the DB. If a crash left the instance wedged, restart via Render and verify integrity on a copy if failures persist. Local pilot writes under the A9 harness (`--concurrency 8 --rounds 10`, 408 requests) completed with 0 errors: in-process pilot/auth writes are serialized per process; this does not establish multi-process or hosted contention safety. |
| **Slow or oversized request body** | `408 {"error":"Request timed out"}` then connection close for a body that exceeds the single 15-second total read deadline (trickled bytes do not reset it); `400` for a declared JSON body > 32,768 bytes or CSV > 1,000,000 bytes, missing/invalid length or incomplete body. | Expected protection; the client must retry with a smaller/complete request. Do not raise limits or disable timeouts without a reviewed change. Protocol-level errors return fixed JSON messages and never echo the raw request line. |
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
- **Structured error log:** one JSON line per error response to stderr with exactly `{"request_id","route","status","error_class"}` (e.g. `NotFound`, `AuthenticationRequired`, `Forbidden`, `ValidationError`, `RateLimited`, `RequestTimeout`, `InternalServerError`, `StorageUnavailable`, or the unexpected exception class name for a caught 500). `route` is matched against fixed static/dynamic templates (`/api/health`, `/api/ready`, `/api/pilot/readings/{reading_id}`, `/api/pilot/sites/{site_id}/runway|export.csv|readings`, `/api/v1/workflows/executions/{execution_id}/events|approve|cancel|stream`, and other known API routes); unrecognised paths collapse to fixed redacted placeholders such as `/{unmatched}` or `/api/pilot/{unmatched}` (A23 merged; never the raw URL). Protocol errors return fixed JSON messages (e.g. `400 {"error":"Bad request"}`), never the raw request line. Logs never contain query strings, cookies, tokens, headers, request/response bodies, email addresses, customer/site IDs, stack traces or exception messages.
- **A14 hardening (19 Dec 2026):** local/cloud startup share strict public HTTPS origin validation (`runtime_config.validate_public_origin`); non-loopback local bind requires a 32–1024 char printable `ATLASIQ_ACCESS_TOKEN` plus a valid public HTTPS origin; cloud `ATLASIQ_DATA_DIR` and `prepare_data_directory` reject `..`/NUL path traversal; invalid config exits before constructing a service or listener. Local `SIGTERM`/`SIGINT` cooperatively stop `serve_forever`, wait for in-flight threads, close the service idempotently and exit 0 (manual loopback SIGTERM smoke: ready, then exit 0 in ~0.21 s); cloud sets the service `closing` flag before HTTP shutdown so SSE loops exit and readiness reports `not_ready`. Request bodies use one total 15-second deadline (`408` on expiry) and declared size limits (`400`) are checked before reading.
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

## 11. Verification (A7/A8/A9/A14, 19 Dec 2026)

- `tests/test_ops_check.py`: **7/7 pass** — stdlib-only/no-network import check, missing data dir reported without creating files, seeded counts/audit summary with actor emails and reading values redacted, read-only mode leaves DB SHA-256 hashes and directory listing unchanged, invalid env flag values never echoed, corrupt DB exits 1, CLI JSON output. Script makes no network calls and never calls production.
- A14 new tests (19 Dec 2026): `tests/test_a14_server_operability.py` **17/17 pass** — strict origin/local config and fail-closed `main` before service construction, cloud data-dir traversal rejection, cloud closing-before-HTTP-close, `/api/ready` read-only ok/readiness 200/503 while closing and on missing schema without changing files (pilot ledger `not_checked`; demo checks ledger; pilot-only `/api/v1/health/ready` stays 404), local cooperative shutdown success/failure paths, total body deadline `408` with private log, incomplete/oversized `400`, malformed request fixed JSON/no header or log leakage of secrets, unknown-path redacted placeholder logging (A23-compatible), and 32 concurrent pilot writes/reads/deletes without lock errors. `tests/test_a14_pilot_backup.py` **3/3 pass** — synthetic backup/restore round-trip (hashes, modes, manifest has no customer content, restored service login/readings/audit), refusal of existing target/tampered hash/missing required DB with no partial target, and CLI backup/restore round-trip with overwrite refusal. Manual local synthetic drill: `pilot_backup backup` -> `restore` -> `ops_check.py --data-dir <restored>` healthy -> isolated `MiningService` login/readings/audit matched; files `encrypted: false`. Manual loopback `SIGTERM` smoke: `/api/ready` ready, process exit 0 in ~0.21 s. Manual A9 load harness (`--concurrency 8 --rounds 10`): **408 requests, 0 errors** (8 logins + 80 each of health/session/runway/CSV import/export). No real customer data, deployment, DNS, secrets, spend, signups, provider calls or package installs.
- `tests/test_security_headers_logging.py`: **6/6 pass** — headers on pilot/legacy/error/asset surfaces, conditional HSTS when an HTTPS public origin is configured (plain-HTTP origin gets none; `max-age=31536000; includeSubDomains`, no `preload`), pilot-only 404 gating preserved with headers and body `request_id`, IDs unique per request and echoed in header/JSON error body, structured stderr lines contain exactly `request_id`/`route`/`status`/`error_class` with no secret, cookie, token, query, email, password, body or dynamic ID leakage, normalized routes, unsupported-method 501 and unexpected exceptions return JSON errors with safe error class. Existing merged/A1/A6 pilot tests updated for error `request_id` and pass.
- Full Python suite (merged tree + A8, 19 Dec 2026, Node absent locally): `PYTHONDONTWRITEBYTECODE=1 OPENAI_API_KEY='' OPENAI_MODEL='' <python> -m unittest discover -s tests` → **598 tests OK (9 skipped)**; the 9 skips are Node-dependent replay/finance tests because this Mac's Node binary is missing. The lead's Node-on-PATH run on pushed tree `50c74c7` before A8 recorded **592 tests OK (0 skipped)** and frontend **88 pass** (+6 new A8 tests = 598 total); A8 changed no frontend files and could not rerun Node locally.
- `tests/test_load_check.py`: **6/6 pass** — stdlib-only import check; nearest-rank percentile/error-count aggregation; empty summary; hermetic child environment (synthetic pilot-only settings, blank credentials, no inherited `PATH`); end-to-end CLI run starting the local pilot server on loopback with synthetic data, checking health/login/session/runway/CSV import/export counts/zero errors and asserting output excludes decoy secrets, cookies, tokens, emails, site IDs, reading values, paths and response bodies; out-of-range CLI limits rejected. A default manual harness run (`--concurrency 4 --rounds 2`) completed 44 requests with 0 errors against loopback and wrote only the JSON report.
- Full Python suite on the merged tree after A9 (19 Dec 2026, Node on `PATH`): `PYTHONDONTWRITEBYTECODE=1 OPENAI_API_KEY='' OPENAI_MODEL='' <python> -m unittest discover -s tests` → **604 tests OK, 0 skipped** (55.345s); `node --test tests/frontend-*.test.cjs` → **88 pass, 0 fail**; `scripts/export_openapi.py --check` matches; `py_compile` and `git diff --check` clean.
- Full Python suite on the rebased A14 tree (19 Dec 2026, Node absent locally, includes concurrent A10/A12/A13/A15/A20/A23/A24/A26 and other lane changes present at rebase): `PYTHONDONTWRITEBYTECODE=1 OPENAI_API_KEY='' OPENAI_MODEL='' <python> -m unittest discover -s tests` → **703 tests OK (10 skipped)** (89.790s; includes 20 new A14 tests; 9 Node-dependent replay/UI tests plus 1 captured external audit fixture absent in this checkout skipped). A14 changed no frontend files or templates.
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
- A14 audit re-run (19 Dec 2026): `python scripts/load_check.py --concurrency 8 --rounds 10 --timeout 30` → `ok: true`, **408 requests, 0 errors** (pilot login 8; health/session/runway/CSV import/CSV export 80 each; p50 4.2 ms, p95 11.8 ms, p99 273.6 ms, max 531.5 ms dominated by 8 serialized PBKDF2 logins). Login p99 is coarse (8 samples) and the run is still single-process loopback only; it does not prove the 512 MB Render instance, multi-process locking, or sustained soak. No lock errors were observed in this local run; `test_a14_server_operability.py` adds a 32-operation concurrent store test.
