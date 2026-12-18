# AtlasIQ operations and monitoring runbook

**Status: operator checklist and procedure, not a report that monitoring exists.** As of 19 Dec 2026 the app has no uptime alerting, error tracking, status page or cost alerts configured; it writes no application access log (see [Gaps and honest status](#gaps-and-honest-status)). Nothing in this document deploys, signs up for a service, spends money, changes DNS or secrets, or contacts a customer. External accounts and live checks are founder actions. This runbook covers the hosted Render service (`atlasiq-cloud`, `srv-dceiqbt9fdbs73f92gj0`, Singapore, `0.5c-512mb`, one instance, 1 GB disk at `/var/data`, app data in `/var/data/atlasiq`) and the pilot-only mode described in [pilot-deployment-checklist.md](pilot-deployment-checklist.md).

## 1. What "healthy" means

- `GET /api/health` returning `200` with `{"service":"AtlasIQ mining demo","status":"ok","mode":"synthetic"}` proves **only that the HTTP process answers**. It does not prove collectors, Chief, the workflow worker, the database, source freshness, disk headroom or that the running revision is the expected one. `mode: synthetic` is a static label, not a real-time mode or build report.
- `/api/health` stays public in both modes and is safe to probe without a token. Do not put tokens, cookies or query strings in health-check URLs.
- With `ATLASIQ_PILOT_ONLY=true`, `/office/`, `/api/mining/*`, `/api/v1/*`, shared `/api/login` and replay routes return `404 {"error":"Not found"}`. **404 on those paths is expected, not an outage.** Pilot routes live under `/api/pilot/*`; `/`, `/assets/*` and `/api/health` remain available.
- Last external check recorded in the deployment docs: 18 Dec 2026, `GET https://atlasiq-cloud.onrender.com/api/health` → 200, protected routes → 401. The last documented application deployment is 14 Dec 2026 (`13aa631`); later commits are not proven live. Do not assume `ATLASIQ_PILOT_ONLY` is set on the live service until checked.

## 2. Alerting to set up (founder action; none configured yet)

1. **Uptime:** in Render's notifications and/or an external uptime monitor, watch `https://<exact-production-origin>/api/health` from at least one region outside Render. Alert to the founder's phone/email on non-200, timeout or TLS failure; require two consecutive failures to avoid restart noise. Do not create a monitor that calls authenticated routes or includes credentials.
2. **Errors and deploys:** enable Render deploy/instance failure notifications (build failed, service crashed, instance restarted, disk/usage warnings). Automatic deploys are off; deploy reviewed revisions explicitly.
3. **Spend:** set Render billing alerts and an OpenAI project usage limit. Keep `ATLASIQ_CLOUD_AUTO_AI=false` unless explicitly approved. `ATLASIQ_CLOUD_DAILY_ATTEMPTS` is an attempt cap (1–24), not a monetary budget. The cap does not cover every legacy AI path; see section 7.
4. **No silent third-party sign-up:** choosing Sentry/UptimeRobot or another provider is a founder decision. Until one is live, monitoring is manual.

## 3. Incident triage

1. Check Render service state, recent deploys/restarts and disk/instance metrics; confirm whether the current revision is the expected reviewed one.
2. Probe `/api/health` and the production origin with curl; confirm the TLS certificate and host. Note whether the failure is 5xx, timeout, TLS, or a 401/403 on an expected-auth route.
3. Confirm the configured mode and environment in Render (secret values are never pasted into chat, tickets, logs or the repo). Startup fails closed on invalid `ATLASIQ_PILOT_ONLY`, invalid `ATLASIQ_CLOUD_AUTO_AI`, invalid `PORT`/`ATLASIQ_CLOUD_DAILY_ATTEMPTS`, an invalid/non-HTTPS origin, or a token shorter than 32 characters. A failed start after a config edit usually means one of these validations rejected.
4. If pilot users report errors, confirm which route failed: `/api/pilot/*` (pilot login/session/readings/sites/runway/export/audit) versus a legacy route returning an expected 404 under pilot-only mode. Common non-outage responses: 401 no/expired session, 403 Host/origin/CSRF/lockout, 422 validation, 404 cross-tenant or not-found.
5. For persistent data or deployment failures, stop before changing data. Follow section 5 (restore) and section 6 (rollback). Do not delete the disk, rotate secrets or scale instances as a first response.
6. Record what happened, time (AWST), observed status, action taken and follow-up, without customer data or secrets.

## 4. Logs and privacy limits

- `mining_server` suppresses HTTP access logs (`log_message` is a no-op) so query strings, tokens, bodies and upstream errors are not logged, but this also means there are **no application access or request-ID logs**. Render platform logs/events are the only runtime record today.
- No error tracker (e.g. Sentry) is integrated. Do not paste `.env` contents, tokens, cookies, secrets, customer readings or personal data into logs, tickets, chat or commits.
- If request-ID/structured logging is added later, log method, route and status only — never query strings, headers, cookies, bodies or credentials.

## 5. Backup and restore (not yet a verified cloud procedure)

- Local CLI (one SQLite file at a time; SQLite backup API, integrity check, refuses to overwrite an existing target, reports `"encrypted": false`):

  ```bash
  python -m corridor_lifeline.mining_admin backup  --database output/mining/mining.sqlite3 --file /approved/encrypted-volume/mining-backup.sqlite3
  python -m corridor_lifeline.mining_admin restore --database /tmp/restore-check.sqlite3 --file /approved/encrypted-volume/mining-backup.sqlite3
  ```

- On cloud data (`/var/data/atlasiq`), state spans **three** databases: `mining.sqlite3` (demo, Chief, workflow and legacy app state), `auth.sqlite3` (pilot accounts/sessions/audit) and `pilot.sqlite3` (pilot readings/audit). Back up all three consistently (stop the service first, or use SQLite online backup) into **encrypted** storage; `mining_admin` covers only the single file passed to it. Losing `auth.sqlite3`/`pilot.sqlite3` loses pilot accounts/readings.
- Restore into an isolated location, run `PRAGMA integrity_check`, then start the app against the copy and verify sign-in plus saved data. A snapshot alone, or a copy that reports `"encrypted": false` left on an unencrypted disk, is not a tested encrypted restore. Automated cloud backup and an isolated restore rehearsal remain open (task 11/A4).

## 6. Rollback and restarts

- Render keeps prior deploys: roll back by deploying the last reviewed good revision/image, keeping a compatible tested data backup. Stop the new runtime before restoring data; do not delete the disk to roll back code.
- Run **one** HTTP process per data directory: horizontal scaling, a second instance or a second API process against the same SQLite files is unsupported. `cloud_lock` rejects a duplicate cloud owner.
- `ATLASIQ_PILOT_ONLY=true` hides legacy API/UI surfaces; it does **not** stop background collectors, Chief, the workflow scheduler or the live-agent service from starting in the cloud runtime. Keep `ATLASIQ_CLOUD_AUTO_AI=false` unless approved, and restart with a reviewed environment.
- Shared-token demo sessions do not survive process replacement; pilot users may need to sign in again. Verify `/api/pilot/session` after a restart.
- A custom `atlasiqco.com` hostname requires verified domain control and approval; its certificate was failing per the 18 Dec audit. Use the provider HTTPS origin until fixed.

## 7. Spend, secrets and source checks

- **Spend:** `ATLASIQ_CLOUD_DAILY_ATTEMPTS` caps the cloud live-agent attempt count per day; it is an attempt cap, not a dollar budget. Legacy shared-token paths (for example `/api/mining/investigate` with `use_ai:true`, jobs and `/api/v1/investigations`) are reachable in demo mode and bypass the shared cap; `ATLASIQ_PILOT_ONLY=true` blocks them with 404 but does not remove the need for a monetary limit and `ATLASIQ_CLOUD_AUTO_AI=false` for pilot use.
- **Secrets:** `ATLASIQ_ACCESS_TOKEN`, `OPENAI_API_KEY` and other secrets live only in Render's secret manager, never in the repo, DMG, chat or docs. To rotate `ATLASIQ_ACCESS_TOKEN`, generate a new 32–1024 character printable token in Render, redeploy/restart, and verify old shared sessions/access fail. Rotating a leaked token does not revoke pilot accounts; disable/rotate those separately with `pilot_admin`/auth procedures. `ATLASIQ_ACCESS_TOKEN` must be at least 32 characters; `OPENAI_API_KEY` is only required when automatic AI is `true`.
- **Source permissions:** Open-Meteo's free endpoint and VicEmergency geometry are unresolved for commercial use; keep the pilot-only mode and licence review as gates before invoicing. Do not turn on new feeds without recording permission/attribution.

## 8. Support and escalation

- Support contact: **_founder to fill before any pilot onboarding_** (support email and response expectation are not yet published; do not invent one in customer-facing material).
- Escalation: founder/operator on call → check Render status and `/api/health` → preserve logs and data → roll back or restore → record incident and notify pilot contact through the founder-approved channel. No buyer sending without Jaydeane's approval.

## 9. Gaps and honest status (audit #7)

Still open after this documentation task, unless separately implemented:

- No uptime/error/cost alerting configured; no status page; no Sentry/error tracker; no request IDs; no application access logs.
- Missing security headers noted in the 18 Dec audit (HSTS, Permissions-Policy, COOP/COEP/CORP); `python:3.12-slim` base image tag is not pinned by digest.
- No `pip-audit` dependency scan result recorded; no load test of the 512 MB instance with all workers; `/api/health` does not report build revision, real mode or last source check.
- Cloud backup/encrypted restore and rollback steps have not been rehearsed against the hosted service; automated/encrypted cloud backup is still owned by task 11/A4.
- Live Render configuration of `ATLASIQ_PILOT_ONLY` is unverified; no deployment, DNS or secret change was made by this runbook.
