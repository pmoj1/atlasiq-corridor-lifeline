# Pilot incident-response and rollback drill runbook (A47)

**Status: operator runbook and tabletop plan only — no incident drill has been
executed against a deployed system.** A47 did not deploy, restart, roll back,
restore, rotate a secret, change DNS, contact a buyer/customer, or run any
command against Render or production. The tabletop script in section 9 is a
training plan with expected outcomes, **not observed results**. No uptime
alerting, pager, error tracker, status page, application access log or alert
routing is configured today (see [ops-monitoring-runbook.md](../ops-monitoring-runbook.md)
section 10); support contact and on-call details are not published.

**Grounding:** routes, files, scripts and flags in this runbook were checked
against the code on `origin/main` at
`af8047f4416ee295871f56ec76e3f7476cd55861` (A45/A46 DONE;
A47 claim/docs only — no code or tests changed). All examples and drills are **synthetic/local
only** unless explicitly marked as a founder-gated production action. Do not
use real customer data, real credentials, customer identifiers or real
contacts in a drill or in an incident record stored in this repository.

**Non-negotiable boundaries**

- **Jaydeane-gated, not executable by agents:** production deployment,
  redeploy, rollback, restart, scale/disk change, Render configuration; DNS,
  TLS or custom-domain changes; host secrets and key rotation (`ATLASIQ_ACCESS_TOKEN`,
  `OPENAI_API_KEY`, Render environment values); buyer, customer or public
  incident communications and legal notification decisions; encrypted/offsite
  backup destination, key custody, retention/RPO/RTO and production restore or
  cutover; paid provider calls, signups or spending; real customer-data access
  and account/tenant closure decisions. See section 1.
- Preserve evidence, never destroy it to "fix" a symptom. Do not hand-edit
  SQLite files, delete `-wal`/`-shm`/lock files, restore over a live data
  directory, run a second API process/instance against one data directory, or
  disable `ATLASIQ_PILOT_ONLY` to clear a 404.
- Never paste passwords, session cookies, CSRF tokens, API keys, full audit
  JSON, real emails, customer readings, database dumps or raw logs with
  customer data into chat, docs, tickets, commits or public channels. Use
  redacted evidence, request IDs, role placeholders and private approved
  storage.
- This document is not a legal/privacy opinion, SLA, production-readiness
  certificate or authority to act on real pilot data. Open gates in
  [founder-gates.md](founder-gates.md) and
  [CONTINUATION-ACCEPTANCE.md](CONTINUATION-ACCEPTANCE.md) remain open.

**Related existing procedures**

- [Operations and monitoring runbook](../ops-monitoring-runbook.md) — health/
  readiness semantics (section 1), alert setup gaps (2), pilot-only checks (3),
  data/audit review (4), backup/restore (5–6), failure modes (7), headers/
  request IDs/structured logs (8), rollback outline (9), gaps (10), load
  harness limits (12).
- [Operations runbook](../operations-runbook.md) — deployment and rollback
  (4), backup/restore proposals (5–6), monitoring template (7), incident
  overview (8), open decisions (10). *Section 8 predates A43's per-user
  lifecycle CLI; use the current commands in
  [a43-account-lifecycle-ops.md](a43-account-lifecycle-ops.md) for
  `pilot_admin` password reset/disable/enable as noted below.*
- [Pilot onboarding backend checklist](../pilot-onboarding-backend-checklist.md)
  — synthetic setup/verification (1–6), support gate (7.1), graceful restart
  and coherent backup/restore (8), offboarding (9).
- [Pilot API wiring](../pilot-api-wiring.md) and
  [pilot OpenAPI](../api/pilot-openapi.json) — route semantics, tenant
  isolation, audit events and deletion limits.
- [Pilot deployment checklist](../pilot-deployment-checklist.md) and
  [Render README](../../deploy/render/README.md) — pilot-only gating, host
  config, hosted smoke checks and rollback cautions.
- [Pilot data lifecycle and offboarding](pilot-data-lifecycle-offboarding.md),
  [pilot claims register](../pilot-claims-register.md),
  [A43 account lifecycle ops](a43-account-lifecycle-ops.md) and
  [A27 security P2 hardening](a27-security-p2-hardening.md) — deletion/audit
  disclosure, account lifecycle limits and local audit hash-chain behaviour.

## 1. Authority and founder-only gates (read first)

| Action | Who may approve/execute | Gate / status | Agent rule |
| --- | --- | --- | --- |
| Deploy, redeploy, roll back, restart, resize disk, change instance count or Render configuration | **Jaydeane only** (or a named delegate explicitly authorized in writing by Jaydeane) | G02/G14; auto-deploy is off; console/dashboard access is founder-controlled | Agents do not run Render actions, deployments or restarts; discuss them in tabletop only |
| DNS, TLS/certificate, custom-domain or public-origin changes | **Jaydeane only** | G03; current custom-domain TLS state is not verified here | Agents do not edit DNS/TLS/proxy/origin settings |
| Host secrets and environment (`ATLASIQ_ACCESS_TOKEN`, `OPENAI_API_KEY`, `ATLASIQ_PILOT_ONLY`, `ATLASIQ_PUBLIC_ORIGIN`, `ATLASIQ_CLOUD_AUTO_AI`, `ATLASIQ_CLOUD_LOCAL_DEV`, `PORT`, `ATLASIQ_CLOUD_DAILY_ATTEMPTS`), rotation, key custody | **Jaydeane only** in the Render/host secret manager | G04/G11; never print secret values in logs, chat, argv or docs; `ATLASIQ_CLOUD_LOCAL_DEV=true` is never production | Agents never read, set, rotate or display secrets; no provider console action |
| Buyer, customer, public status-page or external incident communications; legal notification decisions; signing terms | **Jaydeane only** (with legal advice where needed) | G01/G05/G06/G12/G15; support contact is not published | Agents draft placeholders only and **never send**; no invented customers, contacts, admission, SLA or legal conclusion |
| Encrypted/offsite backup destination, keys/RPO/RTO/retention, production restore or data cutover | **Jaydeane only** | G09/G12; `pilot_backup` is local and `encrypted:false`; no cloud backup/restore rehearsal exists | Agents may run disposable **local synthetic** drills only (section 9); no live restore/cutover |
| Monitoring tool signup, alert routing, on-call names, support channel | **Jaydeane only** | G10/G13; none configured or published | Agents do not sign up for tools, create accounts or invent contacts |
| Real customer data access, production account lifecycle (`pilot_admin` disable/reset/enable), production deletion/erasure or account closure | Authorized operator/founder/lead under the approved operating record; closure/erasure remains open/not decided | G01/G12/G15/G16; no tenant-wide force-logout/delete/erasure tool | Agents work on disposable synthetic data only; no real accounts or data |
| Final security/residual-risk acceptance | **Jaydeane** | G16 | Agents record evidence only; no production sign-off |

**What agents may do during a tabletop or incident-support lane:** read the
repo/docs/source; draft redacted internal notes and placeholder templates; run
**local disposable synthetic** checks explicitly labelled as such; identify
gaps and propose follow-up lanes. **What agents must stop and escalate:**
anything in the table above, any suspected real credential exposure, any
cross-tenant/real-user impact, any request to contact a buyer/customer, or any
instruction to modify live data/secrets/DNS/deployment.

## 2. Severity levels

Use the highest level that could reasonably apply until evidence disproves it.
Targets below are proposed tabletop expectations for a solo-run prototype, not
SLA commitments. No automatic alerting exists, so detection may be manual, from
an operator probe, a Render notification (if Jaydeane configures one) or a
user report. Record severity initially and any change with time/approver.

| Level | Definition and examples | Initial action and escalation placeholder (no invented contacts) |
| --- | --- | --- |
| **SEV1 — Critical** | Confirmed or credible suspected cross-tenant data exposure/unauthorized pilot-data access; credential/secret exposure with possible misuse; production unavailable or corrupt with active pilot impact; **pilot-only gate regression** (any blocked legacy path such as `/office/`, `/api/mining/*`, `/api/v1/*` or shared `/api/login` returning `200`/`401`/`403` in production instead of `404`); confirmed data loss; disk full/corruption threatening writes. | Immediately stop hazardous actions, preserve evidence, notify Jaydeane via `[FOUNDER-PRIVATE-INCIDENT-CHANNEL — TO BE SUPPLIED BY JAYDEANE]`; open private incident record; containment/rollback decisions are Jaydeane-gated; do not send external comms. |
| **SEV2 — Major** | Suspected (not yet confirmed) isolation or auth anomaly; sustained `503`/storage-unavailable responses; persistent `/api/ready` `503 not_ready` outside an approved shutdown; backup/restore verification failure or missing verified backup; single-account compromise/abuse; repeated lockouts/rate-limit exhaustion or suspicious audit pattern; failed deploy without confirmed data loss. | Triage and preserve evidence now; notify Jaydeane/on-call via the private placeholder; plan containment/rollback/restore decision (section 6); update at the next checkpoint; escalate to SEV1 if scope widens or data exposure is plausible. |
| **SEV3 — Minor / Degraded** | Single non-critical endpoint error; stale/unknown readings displayed honestly rather than a wrong value; one user locked out or rate-limited; isolated provider/collector staleness in demo scope; disk warning below emergency threshold (if monitored by Jaydeane); documentation/process defect with no data/security impact. | Record in private log, check read-only signals, schedule fix/monitoring follow-up; notify on-call placeholder if user impact grows; escalate if it repeats or touches auth/data. |
| **SEV4 — Informational** | Expected pilot-only `404`s, unauthenticated `401`, intentional `422`/`429` validation/rate-limit responses, planned local synthetic tests, benign probe noise, no service/customer impact. | No paging/incident channel; record if useful for trend/rehearsal; never downgrade a real data/security symptom to SEV4 just because the status code looks expected. |

## 3. Detection signals and verified commands

**No monitoring is configured by this repository.** Use these existing
read-only signals manually. Run production-origin probes only as the approved
operator/Jaydeane action against the exact configured HTTPS origin; local
synthetic drills use a loopback origin and disposable temp data only.

| Signal | Verified route/command and source | Expected vs concerning | What it does not prove |
| --- | --- | --- | --- |
| Process liveness | `GET /api/health` — `corridor_lifeline/mining_server.py` (`_handle_get`); `scripts/atlasiq health --json` / `scripts/atlasiq doctor --json` wrap reachability/health (`scripts/atlasiq`) | Expected `200 {"service":"AtlasIQ mining demo","status":"ok","mode":"synthetic"}`. Timeout, non-200, non-JSON or repeated failure → SEV2/1 depending on scope. | Only the HTTP process answers and Host is valid; **not** SQLite/disk/workers/source freshness/deployed revision/alerting. `mode` is a static label. Public; never add token/cookie/query to the URL. |
| Store readiness | `GET /api/ready` — `mining_server.py` (`_handle_get`, `MiningService.readiness_status`) | Pilot-only expected `200` with `service:"AtlasIQ"`, `status:"ready"`, `mode:"pilot"`, `checks.auth_store:"ok"`, `checks.pilot_store:"ok"`, `checks.ledger:"not_checked"`. `503 {"status":"not_ready","checks":...}` while closing or if required `auth.sqlite3`/`pilot.sqlite3` tables are missing/unreadable/wrong data directory. | Read-only schema/readiness check; does **not** prove disk free space, background workers, source freshness, deployed revision or that data is uncorrupted. It creates/migrates nothing and exposes no paths. |
| Pilot-only gate regression | Public probes to `/office/`, `/api/v1/sites`, `/api/mining/demo`, `POST /api/login`, replay paths — `mining_server.py` (`pilot_only_blocked`, `canonical_gate_path`, `PILOT_ONLY_BLOCKED_EXACT`); deployment checklist | In `ATLASIQ_PILOT_ONLY=true` mode all must return `404` JSON `{"error":"Not found","request_id":...}` (with matching `X-Request-ID`) for a valid Host regardless of cookies. Any `200`/`401`/`403` on a blocked path is a **release-blocking SEV1** gate regression/configuration fault. `/api/v1/health/ready` is also `404` in pilot-only mode; never use it as pilot readiness. | Does not inspect the live Render environment value; only the running process’s response. Do not disable `ATLASIQ_PILOT_ONLY` to “fix” a 404; blocked 404s in pilot-only mode are intended. |
| Pilot session/auth | `GET /api/pilot/session` — `mining_server.py` (`pilot_get`, `pilot_principal`), `tenant_auth.py` (`resolve_session`); CLI `scripts/atlasiq doctor --json`/`login --email ... --json` | Without a cookie: `401 {"error":"Sign in with a pilot account to continue.",...}`. With a valid pilot cookie: `200 {"principal":{user_id,tenant_id,email,role}}`. Invalid/expired/revoked cookie → `401`; unexpected `200` for a revoked session or `404` on `/api/pilot/*` → investigate (SEV2/1). | Session validity only; login lockout is 5 failures/15 min per account and peer/account login limiting is 20/min in local/plain-HTTP mode (A27), so do not brute-force/repeatedly test credentials. Never paste cookies or session-file contents. |
| Tenant-scoped audit review | `GET /api/pilot/audit` — `mining_server.py` (`pilot_audit`), `pilot_data.py` (`list_audit`), `tenant_auth.py` (`audit_for_tenant`); CLI `scripts/atlasiq audit --json` | `200 {"items":[own-tenant pilot audit newest first],"auth_entries":[own-tenant auth entries newest first]}`. Watch for `tenant_access_denied` spikes, repeated `login_failed`/`login_locked`, unexpected `session_revoked`, `password_reset`, `user_disabled`, unexpected `data_export`/`data_export_all`/`data_deletion`, or A27 rejected-write actions (`reading_rejected`, `csv_import_rejected`, `data_deletion_rejected`). Valid actions include `reading_manual`, `reading_csv_import`, `data_export`, `data_export_all`, `data_deletion`; auth events include `tenant_created`, `user_created`, `login_succeeded`, `login_failed`, `login_locked`, `session_revoked`, `tenant_access_denied`, `password_reset`, `user_disabled`, `user_enabled`. | Tenant-scoped response only; contains actor email/reading snapshots (confidential in real data). Local A27 hash chain is tamper-evidence for direct row edits, not an external immutable/WORM log; no log shipping/retention policy. Do not paste raw audit JSON into chat/docs/tickets. |
| Read-only local health/counts | `python scripts/ops_check.py --data-dir "$ATLASIQ_DATA_DIR" --limit 20` — `scripts/ops_check.py` (`build_report`, `_inspect_auth`, `_inspect_pilot`, `--limit` 1–200) | Exit `0`, `"healthy": true`, all existing DBs `"integrity": "ok"`; `auth.sqlite3` tenant/user/session/active-session/auth-audit counts and recent auth events; `pilot.sqlite3` reading/audit counts, per-tenant counts and recent audit with 8-character `actor_ref` (detail JSON omitted); `mining.sqlite3` `tables_count`. Exit `1`/unhealthy/integrity failed → stop writes, preserve copies/logs, escalate. | Opens SQLite `mode=ro`; no network/writes, not monitoring, no alerting. Missing DBs are reported, not created. `flags` reports the **caller shell’s** env labels, not the running server process (pass labels only, never secret values). Use on an approved snapshot/copy or local synthetic temp dir. |
| Structured error logs / request correlation | Stderr JSON `{"request_id","route","status","error_class"}` and response `X-Request-ID`/JSON error `request_id` — `mining_server.py` (`log_structured_error`, `route_for_log`, `reply`, `security_headers`) | One safe line per error response; `route` is a fixed template/placeholders (for example `/api/pilot/sites/{site_id}/runway`, `/api/pilot/sites/{site_id}/readings`, `/api/ready`, `/api/pilot/readings/{reading_id}`, `/api/pilot/{unmatched}` — never raw IDs/queries). Request ID matches the error body and header. Unusual `500`/`503`/`StorageUnavailable` clusters or repeated `401`/`403`/`404` probes are signals. | No application access log, no Sentry/error tracker, no log shipping; stderr depends on Render log capture and retention is unknown (Jaydeane/platform access). Logs deliberately omit secrets, cookies, emails, customer IDs and bodies; still store captured excerpts privately. |
| Local load/smoke harness (optional synthetic reproduction) | `python scripts/load_check.py [--concurrency 1-8] [--rounds 1-20] [--timeout 1-60]` — `scripts/load_check.py` | Disposable loopback synthetic run prints JSON: `ok:true`, `pilot_only:true`, `synthetic_data_only:true`, `errors:0`, `error_classes:{}`, per-operation/total requests and latency. Defaults: concurrency 4, rounds 2, timeout 15. Nonzero/failures → `details` only as a local synthetic clue. | Single-process loopback only; does **not** prove Render/TLS/512 MB/disk/backup/multi-instance or real data; contains no credentials/cookies/site IDs. Never point it at production or real data. |
| Backup/account evidence | `pilot_backup` receipt/manifest; `pilot_admin` output; `ops_check` counts — `corridor_lifeline/pilot_backup.py`, `pilot_admin.py`, `scripts/ops_check.py` | Backup receipt should show `manifest:"manifest.json"`, `encrypted:false` (current helper), each file `integrity:"ok"` and `sha256`; missing/failed backup or restore failure is SEV2. Account events appear in tenant `auth_entries`/`ops_check`. | No scheduled backup, offsite encrypted copy, key custody, retention job, restore alert or cloud restore rehearsal exists. Local receipts are evidence, not production recovery proof. |
| Deployment/platform state (Jaydeane-gated access) | Render deploy/instance/disk/log events and deployed revision — [Render README](../../deploy/render/README.md), [ops-monitoring-runbook](../ops-monitoring-runbook.md) section 1/10 | No crash loop, expected revision, disk/instance metrics; `/api/health` does **not** report build revision. Compare platform deployment record/SHA with intended commit. | Only Jaydeane/platform operator can read Render dashboard/API/logs; agents do not. Platform state may be unavailable to on-call; treat unknown honestly. |

**Safe read-only probe block (local synthetic default shown; production
origin is an approved Jaydeane/operator value, never an agent action):**

```bash
# Local synthetic example: http://127.0.0.1:8780 is loopback only.
export ORIGIN="${ORIGIN:-http://127.0.0.1:8780}"
export ATLASIQ_DATA_DIR="${ATLASIQ_DATA_DIR:-/absolute/private/temp/pilot-synthetic-data}"
curl -sS -o /dev/null -w 'health=%{http_code}\n' "$ORIGIN/api/health"
curl -sS -o /dev/null -w 'ready=%{http_code}\n' "$ORIGIN/api/ready"
curl -sS -o /dev/null -w 'session_without_cookie=%{http_code}\n' "$ORIGIN/api/pilot/session"
curl -sS -o /dev/null -w 'blocked_office=%{http_code}\n' "$ORIGIN/office/"
curl -sS -o /dev/null -w 'blocked_v1_sites=%{http_code}\n' "$ORIGIN/api/v1/sites"
python scripts/ops_check.py --data-dir "$ATLASIQ_DATA_DIR" --limit 20
```

- **Expected (pilot-only normal operation):** `health=200`, `ready=200`,
  `session_without_cookie=401`, `blocked_office=404`,
  `blocked_v1_sites=404`; `ops_check.py` exit `0`, `"healthy": true`, every
  existing DB `"integrity": "ok"`.
- **Concerning examples:** `health`/`ready` timeouts or `5xx`; `ready` `503 not_ready` with failed checks outside expected shutdown; any blocked path
  returning `200`/`401`/`403`; `ops_check.py` exit `1`, `"healthy": false`,
  `"integrity"` not `ok`, missing required DB; unexpected audit/account
  activity.
- For an incident, capture **time AWST/UTC, exact route template (never query
  strings/cookies/tokens), HTTP status, `X-Request-ID`/JSON `request_id`, and
  `error_class`**; never paste real identifiers, emails, readings, cookies,
  secrets or full audit/database contents into chat/tickets/commits.

## 4. First-15-minutes checklist (SEV1/SEV2; compress for lower severity)

Use placeholders only: `[INCIDENT-ID]`, `[DETECTED AT AWST]`,
`[DETECTED BY ROLE]`, `[INCIDENT LEAD ROLE]`, `[SCRIBE ROLE]`,
`[JAYDEANE-PRIVATE-CHANNEL — FOUNDER TO PROVIDE]`, `[APPROVAL REFERENCE]`. No
named on-call/support contacts exist yet (G10/G13); do not invent them or
contact buyers/customers.

- **T+0–2 min — Protect people, secrets and evidence; open the record**
  - [ ] Confirm whether this is a local synthetic drill or a real service
    incident. If any real pilot data/credential may be involved, treat it as
    real and **do not** run experiments against production. No production
    action below is authorized for agents; Jaydeane-gated items are discussion
    only.
  - [ ] Start a private incident record (outside this repo): incident ID,
    start time AWST/UTC, reporter/role, environment `[synthetic local | approved production — Jaydeane/operator]`, severity (initially SEV1/SEV2
    when uncertain), roles placeholders, what was observed.
  - [ ] If a secret/password/cookie was exposed in a shared channel: stop
    repeating it, do not paste it into the record, and notify Jaydeane via
    `[JAYDEANE-PRIVATE-CHANNEL — FOUNDER TO PROVIDE]` to decide rotation
    (Render/provider actions are Jaydeane-gated). Never rotate/display
    secrets yourself.
  - [ ] Preserve privacy: use role/tenant/site references allowed by the
    private record; never put real emails, readings, cookies, tokens, DB files
    or raw audit JSON into repo/chat/public tickets.
- **T+2–5 min — Read-only triage and scope check**
  - [ ] Run the safe public probes above against the **approved** origin
    (operators/Jaydeane; agents local synthetic only): `/api/health`,
    `/api/ready`, `/api/pilot/session` without cookie, and pilot-only blocked
    paths (`/office/`, `/api/v1/sites`, `/api/mining/demo`, `POST /api/login`).
    Record statuses, request IDs and timings; do not repeatedly try credentials
    or hit lockout/rate limits.
  - [ ] If you lack host/Render/database access, ask the platform owner/Jaydeane
    via the private placeholder for read-only probe output/log/deploy events;
    do not improvise access or create accounts.
  - [ ] Check known deploy/maintenance context from the approved record
    (deployment ID/commit/time, planned restart, disk warning, recent secret
    change); compare with symptoms. `/api/health` alone does not prove the
    deployed revision.
  - [ ] Classify initial severity per section 2; note affected surface
    (availability, readiness, auth/session, tenant isolation, data integrity,
    backup/restore, flag/gate).
- **T+5–8 min — Preserve evidence before any change**
  - [ ] Save/route redacted structured error lines (`request_id`, `route`,
    `status`, `error_class`), `X-Request-ID` examples, probe outputs, audit
    summaries and platform events to approved private storage with timestamps;
    do not edit databases, delete `-wal`/`-shm`/lock files, clear logs or
    restart/roll back yet unless Jaydeane authorizes emergency containment.
  - [ ] Run read-only `python scripts/ops_check.py --data-dir "$ATLASIQ_DATA_DIR" --limit 20` on an approved host/copy or local synthetic
    temp dir; record exit code, `healthy`, `integrity`, counts and redacted
    recent audit; never share raw DBs or real customer data.
  - [ ] Identify current data directory, backup/restore receipts and the last
    verified snapshot **if any** (local `pilot_backup` snapshots are unencrypted
    `encrypted:false`; cloud/offsite backup is not implemented or verified).
    Do not create ad hoc unencrypted copies of real data without approval.
  - [ ] Preserve failed runtime/disk directory as evidence; write down actions
    and approvals as they happen (time AWST, role placeholder, gate).
- **T+8–11 min — Contain/decide with Jaydeane gates respected**
  - [ ] For **pilot-only gate regression** (blocked path non-404): treat as
    SEV1; freeze changes; do not disable `ATLASIQ_PILOT_ONLY`; escalate for
    Jaydeane-gated rollback/redeploy to known-good revision **at or after A6**
    (never pre-A6 without proxy/founder approval; pre-A6 ignores the flag and
    exposes legacy surfaces). Preserve evidence; verify after any change.
  - [ ] For **tenant-isolation/credential suspicion**: follow section 5; use
    per-user `pilot_admin` lifecycle only with explicit operator/founder
    authorization on the service host (never put passwords in argv/env/log);
    shared-token/API-key rotation and external notifications are Jaydeane-gated
    in Render/provider console. No tenant-wide force-logout/delete command
    exists; escalate whole-tenant compromise.
  - [ ] For **data corruption/loss or incompatible schema**: stop writes if
    still damaging (production stop/restart is Jaydeane-gated); do not restore
    over live data or hand-edit SQLite; follow section 6 decision tree using
    the newest **verified** snapshot only, restore to a new isolated directory
    and verify before any Jaydeane-approved cutover.
  - [ ] For **code/deploy regression with compatible data**: freeze writes if
    risky, preserve evidence, request Jaydeane-gated redeploy of the previous
    known-good revision/image; do not delete the disk; plan rollback/restore
    per section 6. Do not deploy/fix production from the incident lane.
  - [ ] For **disk full/SQLite lock/provider outage/flag config**: follow
    [ops-monitoring-runbook.md](../ops-monitoring-runbook.md) section 7 and
    [operations-runbook.md](../operations-runbook.md) section 8; no second
    process/instance; free space only by approved safe non-data cleanup/resize;
    never delete databases/audit rows to make room.
- **T+11–15 min — Checkpoint, communicate internally, assign next action**
  - [ ] Record what is known vs unknown, severity/scope, containment/rollback/
    restore state, data-loss window if any, evidence locations, approvals, and
    next checkpoint time/role.
  - [ ] Draft an internal update using section 7 placeholders; send only
    through the approved private team channel (if none is configured, record
    draft privately and ask Jaydeane). **Do not send customer/buyer/public
    communications** — Jaydeane/legal only.
  - [ ] If unresolved at 15 minutes: keep SEV1/SEV2, notify Jaydeane via the
    private placeholder, continue evidence preservation, do not go silent, do
    not guess root cause or recovery; state truthfully what is not yet known.
  - [ ] Keep a running action log with owner-role placeholders and due times;
    all follow-up changes/tests/runbook updates go through separate reviewed
    lanes, not quiet live edits.

**Never do in the first 15 minutes:** deploy/restart/roll back/scale, change
DNS/TLS/secrets, rotate/print credentials, send customer/buyer/public notices,
create a second API process or instance, disable pilot-only mode, delete or
edit SQLite/`-wal`/`-shm`/lock files, restore over live data, delete audit rows
or logs, or post real customer data/secrets in any channel.

## 5. Tenant-isolation incident steps

**Trigger/severity:** any report or evidence suggesting one tenant saw/acted
on another tenant’s sites, readings, exports, runway, audit or session; auth/
session bypass; unauthorized admin/lifecycle action; or a pilot-only legacy
surface accessible in production. Start at **SEV1** until containment and
evidence show otherwise; Jaydeane may revise severity. Cross-tenant exposure
is a security/data incident, not a normal support request.

1. **Preserve and scope without probing real victims**
   - Do not reproduce by attempting to read another real tenant’s site/reading
     on production; use the existing test suite and disposable local synthetic
     data for reproduction. Save evidence: `pilot_audit`/`auth_audit` views
     (authorized scope/copies), structured stderr lines/request IDs, platform
     logs/deploy IDs (Jaydeane-gated), and timestamps. Do not delete audit rows
     or rewrite databases.
   - Record the suspected window, routes, affected tenant/site/reading
     references in the private incident record only; never paste real
     tenant IDs, emails or reading values into chat/docs/repo. Use read-only
     `scripts/ops_check.py --data-dir ... --limit 20` on an approved copy/host
     for counts/integrity and redacted recent audit; inspect
     `GET /api/pilot/audit` only with an authorized session and keep results
     restricted.
   - Look for `tenant_access_denied` in auth audit (unexpected spike), foreign
     identifiers in responses, unexpected `data_export`/`data_export_all`/
     `data_deletion`/`reading_rejected`/`csv_import_rejected`/
     `data_deletion_rejected`, `login_locked`/`login_failed` spikes,
     `session_revoked`/`password_reset`/`user_disabled` unexpected events, or
     pilot-only gate non-404s. Local hash-chain tamper-evidence (A27) can help
     detect direct row edits during investigation but is not external WORM;
     preserve copies rather than relying on the live DB alone.
   - Note what the product routes enforce in source and local synthetic tests:
     own-tenant lists/exports/audits are scoped by session tenant; foreign or
     missing site runway/export/delete returns indistinguishable `404`;
     foreign reading lookup returns `404 {"error":"Reading not found"}`; new
     readings/CSV/delete actor/tenant come only from the authenticated session;
     malformed/duplicate cookies fail closed `401`; missing cookie `401`;
     cross-origin/CSRF/Host violations `403`. Any observed deviation is a
     potential SEV1; preserve response metadata (no bodies with real data).

2. **Contain with existing capabilities and honest limits**
   - **Suspected pilot user credential/session misuse:** with explicit
     operator/founder authorization on the service host (not an agent action
     for real accounts), use the tenant-scoped A43 CLI against the same
     `ATLASIQ_DATA_DIR`:
     - `python -m corridor_lifeline.pilot_admin --data-dir "$ATLASIQ_DATA_DIR" disable-user --tenant-id "<TENANT_ID>" --email "<ACCOUNT_EMAIL>"`
       — sets disabled, revokes all of that user’s sessions, generic login
       denial for correct/wrong password, records `user_disabled`.
     - `python -m corridor_lifeline.pilot_admin --data-dir "$ATLASIQ_DATA_DIR" reset-password --tenant-id "<TENANT_ID>" --email "<ACCOUNT_EMAIL>"`
       (alias `change-password`) — hidden double prompt for a new 12+ char
       password; updates hash, clears lockout, revokes all of that user’s
       sessions, records `password_reset`. **Never pass a password as an
       argument/environment/log/chat; hidden prompt only.**
     - `enable-user --tenant-id "<TENANT_ID>" --email "<ACCOUNT_EMAIL>"`
       re-enables the existing password only when approved; idempotent enable
       of an active user does not log out active sessions.
     - These commands are tenant-scoped (`--tenant-id` + normalized `--email`);
       missing/other-tenant targets return the same generic error with no
       side effect. **No list-users, user deletion, tenant-wide force-logout-
       all, account closure/erasure or admin HTTP/UI route exists**; no command
       revokes every session for a whole tenant. If a whole tenant or shared
       secret is compromised, escalate to Jaydeane for approved containment
       (for example approved maintenance/stop/reviewed change or Render-side
       action), preserve evidence, and do not hand-edit `auth.sqlite3` or
       claim a bulk revocation occurred.
   - **Shared `ATLASIQ_ACCESS_TOKEN` exposed/leaked:** **Jaydeane-gated** — stop
     sharing it; rotate in Render secret manager and redeploy/restart the
     service (see [ops-monitoring-runbook.md](../ops-monitoring-runbook.md)
     section 8.1). Rotating the shared token invalidates in-process shared
     `atlasiq_session` demo cookies; pilot sessions live in `auth.sqlite3` and
     are not automatically all revoked by that rotation, so coordinate pilot
     account lifecycle actions separately under authorization. Never print or
     paste the token; record time/deployment ID only.
   - **`OPENAI_API_KEY`/provider credential exposed:** **Jaydeane-gated** —
     revoke/rotate in the provider console, update Render secret, redeploy,
     review provider billing/usage; keep `ATLASIQ_CLOUD_AUTO_AI=false` unless
     explicitly approved and consider disabling via deployment policy if abuse
     is suspected. No agent provider console call, spend or signup.
   - **Session/cookie concerns:** a normal `POST /api/pilot/logout` with valid
     Host/Origin/CSRF/session returns `200 {"status":"signed_out"}` and clears
     the cookie (`Max-Age=0`), revoking only the presented token; verify the
     old cookie gets `401` on `/api/pilot/session`/data routes. For a user
     account, use the authorized `pilot_admin` disable/reset above; there is no
     tenant-wide bulk logout. Duplicate/malformed cookies are rejected fail
     closed (`401`). Do not paste cookies into evidence.
   - **Pilot-only gate regression in production:** treat as SEV1; do not
     disable `ATLASIQ_PILOT_ONLY`; Jaydeane-gated rollback/redeploy to a known-
     good revision at or after A6 (never pre-A6 without proxy/founder approval;
     pre-A6 ignores the flag and exposes legacy surfaces); preserve logs and
     verify blocked paths return `404` after any change. No agent deployment
     or production probing without authorization.

3. **Verify containment/fix only on approved scope or synthetic copy**
   - After containment/rollback/fix, verify read-only: `/api/health` `200`;
     `/api/ready` `200 ready` with expected mode/checks; blocked legacy paths
     `404`; `/api/pilot/session` `401` without cookie and `200` only for an
     authorized valid session; old/revoked session `401`; authorized tenant
     lists/readings/runway/export/audit remain own-tenant only; `ops_check.py`
     exit `0` `healthy:true` integrity `ok`.
   - For local synthetic practice (never production): two disposable tenants
     in a temp data dir, check foreign site runway/export/delete `404`, foreign
     reading lookup `404`, unknown/foreign reading list empty `200`
     `items:[]/count:0`, own export contains only own sites, audit contains
     only own tenant; old cookie after logout/disable returns `401`. Existing
     full-suite tests cover the regression matrix; do not use real tenants.
   - Record verification commands/statuses/times/request IDs in the private
     incident record; do not resume pilot use until containment is verified,
     evidence preserved, and Jaydeane/legal decides notification/resumption.

4. **Close the loop (no unilateral external action)**
   - Preserve evidence and complete the post-incident review (section 8);
     engineering fixes require separate reviewed change + regression test +
     independent review before any production deploy. Jaydeane/legal decides
     customer/regulator notifications, public statements and any data/account
     closure/erasure response; agents draft placeholders only and never send.
   - Be explicit about what remains unavailable: no tenant-wide session
     revocation/delete, no audit redaction, no external immutable audit log,
     no encrypted/offsite cloud backup/restore, no guaranteed detection time.

## 6. Backup/restore and rollback decision tree

### 6.1 What actually exists (verified helpers and limits)

- **Preferred coherent local pilot backup/restore — `pilot_backup`**
  (`corridor_lifeline/pilot_backup.py`):
  ```bash
  python -m corridor_lifeline.pilot_backup backup \
    --data-dir "$ATLASIQ_DATA_DIR" --backup-dir "$NEW_APPROVED_BACKUP_DIR"
  python -m corridor_lifeline.pilot_backup restore \
    --backup-dir "$VERIFIED_BACKUP_DIR" --target-dir "$NEW_ISOLATED_RESTORE_DIR"
  ```
  `backup` requires `auth.sqlite3` + `pilot.sqlite3` (includes `mining.sqlite3`
  if present), writes a new dir via SQLite online backup API with
  `manifest.json` (`format: atlasiq-pilot-backup`, `version:1`, hashes/sizes/
  integrity/table_count/user_version, **`encrypted:false`**), mode-0600 files
  and 0700 dir, no credentials/emails/readings/audit rows; refuses existing/
  symlink target, cleans partial output except `SnapshotPublishedError`
  (keep verified published file and inspect). **It does not lock/quiesce
  writers** — quiesce/suspend writers if safe for a coherent snapshot.
  `restore` requires a new target; verifies manifest/hashes/integrity/schema
  before creating target; refuses overwrite/tamper/missing required DB;
  reports `encrypted:false`. Never restore over live data. These are local
  unencrypted helpers, not an encrypted/offsite/scheduled backup or proven
  cloud recovery.
- **Secondary single-file helper — `mining_admin`**
  (`corridor_lifeline/mining_admin.py`): `python -m corridor_lifeline.mining_admin backup --database <source> --file <new-file>`
  / `python -m corridor_lifeline.mining_admin restore --database <new-file> --file <backup-file>` copies one SQLite
  file, checks integrity, refuses overwrite, reports SHA-256 and
  `encrypted:false`; it is **not** a coherent auth+pilot+mining set. Prefer
  `pilot_backup` for pilot rollback/restore.
- **Read-only verification:** `python scripts/ops_check.py --data-dir "<RESTORE_OR_NEW_DIR>" --limit 20` must exit `0`, `healthy:true`, all
  existing DBs `integrity:"ok"`; counts/readings by tenant/audit by tenant
  should match expected synthetic/approved scope. Then start an isolated
  loopback pilot-only app against the restored directory (local synthetic
  only unless Jaydeane authorizes an isolated production rehearsal) and verify
  `/api/health` `200`, `/api/ready` `200 ready/pilot`, pilot login/session,
  own-tenant sites/readings/runway/export/audit match expected; never point it
  at live production data.
- **What does not exist:** automated/scheduled backup, client-side encryption
  at rest for backups, offsite copy/key custody, retention/destruction job,
  measured RPO/RTO, alerting, or a rehearsed cloud restore/cutover. Render
  disk snapshots (if any) are unknown/unverified. A local synthetic drill is
  not production recovery proof. Backup destinations/keys/retention/RPO/RTO
  and production restore/cutover are **Jaydeane-gated** (G09/G12).

### 6.2 Decision tree (apply after evidence preservation and severity triage)

```
START: Incident suspected / confirmed; evidence being preserved; severity
classified. Have we confirmed the affected surface and whether data is safe?
├─ 1. Suspected/confirmed data corruption, data loss, or incompatible schema
│     change? (ready 503 with integrity failure; writes failing; bad deploy
│     changed schema/data; ops_check unhealthy)
│   YES → Do NOT hand-edit DBs or restore over live data. Freeze writes;
│         production stop/restart is JAYDEANE-GATED (G02). Preserve failed
│         data directory/copies/logs.
│         Is there a verified, untampered backup predating the damage?
│         ├─ NO  → Stop and escalate to Jaydeane; state data-loss/unknown
│         │        risk honestly; do not improvise a restore or claim
│         │        recovery.
│         └─ YES → Restore to a BRAND-NEW ISOLATED directory with
│                  `pilot_backup restore --backup-dir <VERIFIED> --target-dir
│                  <NEW>`; run `ops_check.py --data-dir <NEW>` healthy +
│                  isolated loopback pilot-only login/sites/readings/runway/
│                  export/audit match; record actual data-loss window. Only
│                  Jaydeane-approved operator performs production cutover
│                  (G09/G12), retaining failed directory as evidence and a
│                  rollback copy.
│         If bad deploy also caused schema/data change → rollback code to
│         compatible prior revision only after/with the verified restore;
│         keep failed directory; never delete the disk.
├─ 2. No data corruption/schema issue; incident followed a deployment/code
│     change (regression, 5xx/503, gate regression, bad config)?
│   YES → Freeze changes/deploys. JAYDEANE-GATED: redeploy previous known-good
│         revision/image (Render) without deleting disk; if pilot-only gate
│         is broken, roll back to a known-good revision >= A6, NEVER pre-A6
│         without proxy/founder approval (pre-A6 ignores ATLASIQ_PILOT_ONLY).
│         Do not disable ATLASIQ_PILOT_ONLY. After change verify health/ready/
│         gating/session/pilot routes and ops_check healthy; record deploy IDs,
│         approvals and residual risk. If code rollback alone cannot restore
│         compatibility → follow branch 1 restore + rollback.
├─ 3. Suspected/confirmed credential exposure, auth/session compromise or
│     tenant-isolation incident (regardless of deploy)?
│   YES → Treat as SEV1 until ruled out; preserve audit/auth/log evidence;
│         do NOT probe other real tenants; follow section 5. Contain with
│         authorized per-user `pilot_admin` disable/reset only for affected
│         user (no tenant-wide revoke/delete tool; whole-tenant compromise →
│         escalate Jaydeane-approved containment). Shared token/API-key
│         rotation is JAYDEANE-GATED in Render/provider console and does not
│         auto-revoke all pilot sessions. Do not blind-restore over evidence.
│         Jaydeane/legal decides notifications; no external comms by agents.
│         Code fix/deploy only after reviewed change + regression test;
│         verify isolation/gating before resuming.
├─ 4. Pilot-only flag/config anomaly or blocked legacy path non-404?
│   YES → SEV1 gate regression: do not disable pilot-only mode; preserve
│         logs/status evidence; JAYDEANE-GATED check/fix Render env (names only,
│         never print secrets) and rollback/redeploy known-good >= A6; verify
│         all blocked paths 404 + `/api/ready` ready + pilot routes.
├─ 5. Transient provider outage, SQLite lock, disk full, or expected
│     shutdown (no evidence of corruption/exposure)?
│   YES → Follow runbook failure modes (ops-monitoring section 7; operations
│         section 8). Confirm single instance/process; no second writer;
│         wait for deploy/restart if legitimate; disk full: preserve/obtain
│         approved backup, free only safe non-data space or Jaydeane-approved
│         resize — never delete DB/audit files. Restore only if corruption/
│         loss is confirmed (branch 1). Verify health/ready/pilot routes and
│         ops_check after recovery; record actual outage/recovery times.
└─ Uncertain / multiple branches? → Choose the most protective branch
          (preserve evidence, stop writes/containment where authorized, treat
          as higher severity) and escalate to Jaydeane; never guess or claim
          recovery. No production action by agents.
```

### 6.3 Rollback vs restore matrix

| Scenario | Primary action | Founder/Jaydeane gate | Verification / evidence | Do not do |
| --- | --- | --- | --- | --- |
| Bad code release, data compatible | Redeploy previous known-good revision/image | **Jaydeane only** G02; auto-deploy off | `/api/health` 200, `/api/ready` 200 ready, blocked legacy paths 404, pilot login/session and own-tenant reads/audit, `ops_check` healthy; record deploy IDs/times | Delete disk, scale instances, roll back pre-A6 (flag ignored), disable pilot-only, deploy from agent lane |
| Data corruption/loss or incompatible schema | Freeze writes; restore newest verified snapshot to new isolated dir; verify; founder-approved cutover **plus** compatible code rollback if needed | **Jaydeane only** G02/G09/G12 | Restore hashes/integrity match manifest; `ops_check.py` healthy; isolated loopback health/ready/login/sites/readings/runway/export/audit match; record data-loss window | Hand-edit SQLite, delete WAL/SHM, restore over live dir, use single-file `mining_admin` as full pilot set, claim recovery without verification |
| Suspected/confirmed tenant isolation or credential exposure | Preserve evidence; contain with authorized per-user `pilot_admin` disable/reset; shared secret rotation/rollback if deploy-related; review/fix/regression test | **Jaydeane only** for secret rotation/Render deploy/rollback, external/legal decisions; account actions require operator/founder authorization | Audit/auth events, request IDs, old session 401, own-tenant isolation probes, gating 404, ops_check healthy; private incident record | Probe real other tenants, paste data/secrets, delete audit, blind restore over evidence, send customer/buyer comms, claim tenant-wide revoke exists |
| Pilot-only gate regression (blocked path 200/401/403) | Treat SEV1; preserve logs; Jaydeane-gated rollback/redeploy known-good ≥ A6 or fix config | **Jaydeane only** G02/G04 | Blocked `/office/`, `/api/mining/demo`, `/api/v1/sites`, `/api/login`, replays all 404; `/api/ready` ready; pilot routes work; record approvals | Disable `ATLASIQ_PILOT_ONLY` to clear 404s, roll back pre-A6, expose legacy surfaces, agent deployment probing |
| Disk full/SQLite lock/provider transient outage | Follow runbook section 7/8; confirm one process; wait/retry safely; approved safe cleanup/resize if needed | **Jaydeane** for Render/disk/plan/provider actions/spend; local synthetic only for agents | `ops_check` integrity/healthy; `/api/health`/`/api/ready`; failed writes returned 503 not false success; record recovery time | Delete DB/WAL/SHM/audit/backups/logs to make space; start second instance/process; reset attempt caps/spend to mask outage |
| Backup/restore verification fails (tamper/missing/corrupt/refusal) | Stop; preserve failed artifacts; identify older verified snapshot only if approved; escalate | **Jaydeane** G09/G12 for destination/retention/production restore | Manifest/hash/integrity error; recorded failure; do not proceed to restore/cutover; document missing backup risk | Retry over existing target, edit manifest/hash, upload unencrypted local snapshot to unapproved storage, claim backup exists |

### 6.4 Post-rollback/restore verification record (read-only)

After any authorized recovery action (and in local synthetic drills), record
command, time AWST/UTC, operator role placeholder, status and request ID where
present (no sensitive values):

```bash
# Replace with the approved origin only in authorized operations; local synthetic
# uses a loopback URL and disposable temp data. Agents do not probe production.
export ORIGIN="${ORIGIN:-http://127.0.0.1:8780}"
curl -sS -o /dev/null -w 'health=%{http_code}\n' "$ORIGIN/api/health"
curl -sS -o /dev/null -w 'ready=%{http_code}\n' "$ORIGIN/api/ready"
curl -sS -o /dev/null -w 'session_no_cookie=%{http_code}\n' "$ORIGIN/api/pilot/session"
curl -sS -o /dev/null -w 'blocked_office=%{http_code}\n' "$ORIGIN/office/"
curl -sS -o /dev/null -w 'blocked_v1=%{http_code}\n' "$ORIGIN/api/v1/sites"
python scripts/ops_check.py --data-dir "$ATLASIQ_DATA_DIR" --limit 20
# Authorized operator only, after login with approved synthetic/operator account:
# GET /api/pilot/session, /api/pilot/sites, /api/pilot/readings?site_id=...&limit=50,
# /api/pilot/sites/<site>/runway, /api/pilot/export.csv, /api/pilot/audit
```

Expected: `health=200`; `ready=200` with expected mode/checks; `session_no_cookie=401`;
blocked paths `404` in pilot-only mode; `ops_check.py` exit `0` `healthy:true`
integrity `ok`; authorized pilot reads return only expected own-tenant data
and audit shows expected events; old/compromised session `401`. Record what
still cannot be verified (hosted console/Render state, cloud backup/restore,
TLS custom domain, disk headroom) honestly and escalate rather than assuming.

## 7. Communications templates (placeholders only — Jaydeane-only external)

No names, email addresses, phone numbers, support contacts, customer names or
buyer contacts are invented here. Fill placeholders from the private approved
record. **Agents never send external/buyer/customer/public communications.**

### 7.1 Internal incident update (private team/incident record only)

```text
INCIDENT [INCIDENT-ID] — SEVERITY [SEV1/2/3/4] — STATUS [OPEN/CONTAINED/MONITORING/RESOLVED]
Detected: [YYYY-MM-DD HH:MM AWST] by [ROLE PLACEHOLDER]
Environment: [local disposable synthetic tabletop | approved production — Jaydeane/operator]
Known facts (verified only; no secrets/customer data): [routes/status/request_ids/timestamps]
Unknown / being verified: [what is not yet established]
Actions/containment so far: [what was done; approval refs; evidence preserved at private ref]
Jaydeane-gated decisions needed: [deploy/rollback/restart/DNS/secret rotation/restore-cutover/external comms/legal]
Next update: [YYYY-MM-DD HH:MM AWST] by [ROLE PLACEHOLDER] via [JAYDEANE-PRIVATE-CHANNEL — FOUNDER TO PROVIDE]
```

### 7.2 External/customer/buyer notice draft — **DRAFT ONLY; JAYDEANE-ONLY TO APPROVE AND SEND**

```text
[DRAFT — NOT APPROVED — NOT SENT BY AGENTS; JAYDEANE/LEGAL TO REVIEW AND SEND]
To: [CUSTOMER/BUYER CONTACT — FROM APPROVED PRIVATE RECORD ONLY]
From: [AUTHORISED SIGNATORY — JAYDEANE PLACEHOLDER]
Incident reference: [INCIDENT-ID]    Date/time: [YYYY-MM-DD HH:MM AWST]
We are writing about [VERIFIED SERVICE/DATA MATTER — APPROVED WORDING].
Verified facts: [ONLY VERIFIED FACTS; NO SPECULATION, SECRETS, OTHER-TENANT DATA OR UNPROVEN IMPACT]
What we are doing: [APPROVED CONTAINMENT/RECOVERY STATUS — DO NOT CLAIM RECOVERED/ERASED/ENCRYPTED UNLESS VERIFIED]
What we do not yet know: [HONEST UNKNOWNS]
Next update: [APPROVED TIME/CHANNEL PLACEHOLDER — NO UNSUPPORTED SLA]
Contact for this notice: [SUPPORT CHANNEL — JAYDEANE TO SUPPLY PRIVATELY]
```

Rules: no invented contacts/customers; Jaydeane/legal decides whether/what
notification is required, wording, timing and any admission/liability/legal
conclusion; do not promise an SLA, refund, compensation, uptime, forensic
certainty, deletion/erasure or zero-impact claim; do not disclose secrets,
other tenants’ data or customer readings; do not state recovery is complete
until verification passes. Use only a Jaydeane-approved private channel.

## 8. Post-incident review template (confidential private record)

Store the completed review in approved private storage; do not place real
customer data, secrets, cookies, emails, database dumps or raw audit JSON in
the repo or public docs. Use role/private-reference placeholders.

```text
# Post-incident review — [INCIDENT-ID] (CONFIDENTIAL / PRIVATE RECORD)
Status: [Draft/Reviewed/Approved]  Date: [YYYY-MM-DD AWST]
Facilitator/scribe roles: [ROLE PLACEHOLDERS]  Final severity: [SEVx]

1. Summary and impact
   - What happened in 2–3 verified sentences: [ ]
   - Environment/scope: [local synthetic tabletop | approved production — Jaydeane/operator]
   - Availability/integrity/confidentiality impact; affected tenant/site/record
     references only via private reference (no real data here): [ ]
   - Data-loss window (if any) / actual recovery time vs approved RPO/RTO
     (state unknown if not measured/approved): [ ]

2. Timeline (AWST and UTC)
   - Detection: [time, signal/request_id, who/role]
   - Triage/severity: [time, checks run, status outcomes, decisions]
   - Containment/evidence preservation: [time, actions, approvals, locations]
   - Rollback/restore/fix: [time, deployment/restore IDs, Jaydeane approval refs, verification]
   - Recovery/closure: [time, verification status, remaining unknowns]

3. Detection and evidence
   - Signals used: /api/health, /api/ready, /api/pilot/session, /api/pilot/audit,
     structured logs (request_id/route/status/error_class), ops_check.py,
     platform/deploy events, user report, backups/receipts: [ ]
   - Expected vs actual observations: [ ]
   - What was missing (alerting/log shipping/on-call/backup monitoring/etc.): [ ]
   - Evidence preserved (private locations, hashes/timestamps; no secrets): [ ]

4. Root cause and contributing factors
   - Confirmed technical/process root cause (or "unknown—further review"): [ ]
   - Contributing factors (code/config/data/runbook/backup/access/detection): [ ]
   - Related commit/test/regression gap references (no blame, no speculation as fact): [ ]

5. Response, containment and Jaydeane-gated decisions
   - Actions taken and by what authorized role/approval: [ ]
   - Decisions considered and not taken; why: [ ]
   - Honest limits encountered (no tenant-wide revoke/delete, no audit
     redaction, no encrypted/offsite cloud backup/restore, no guaranteed
     alerting, etc.): [ ]

6. Recovery verification
   - Restore/rollback/verification commands and outcomes (request IDs/status;
     ops_check healthy/integrity; isolated verification): [ ]
   - Isolated restore/cutover verification and data-loss window: [ ]
   - Residual risk accepted by whom (Jaydeane/lead; no agent sign-off): [ ]

7. Communications and legal/privacy
   - Internal updates and timestamps: [ ]
   - Jaydeane/legal notification decisions and approval refs; external notice
     status (SENT ONLY BY JAYDEANE/APPROVED OPERATOR, if any): [ ]
   - Privacy/retention handling of incident record: [ ]

8. Corrective and preventive actions
   - [Action] — owner role [PLACEHOLDER] — due [DATE] — test/runbook/doc/guard
     required; track in separate reviewed lane, not silent live edits
   - Detection/monitoring gaps; alerting/on-call decision refs; backup/restore
     and RPO/RTO follow-ups; secret/lifecycle follow-ups: [ ]

9. Lessons, approvals and follow-up
   - What worked / what to change in this runbook and tabletop: [ ]
   - Unresolved questions / follow-up review date: [ ]
   - Reviewed by/approved by placeholders: [JAYDEANE / APPROVER ROLE]
```

## 9. Tabletop drill script — synthetic data only, expected outcomes only

**A47 did not execute this tabletop or any hands-on commands.** This is a
facilitation script for a private team session (proposed 45–60 minutes) using
only synthetic/local disposable data or paper discussion. If participants run
optional hands-on commands, they must use a disposable loopback temp data
directory/server from
[pilot-onboarding-backend-checklist.md](../pilot-onboarding-backend-checklist.md)
or `python scripts/load_check.py`; **never** point them at production, real
customer data, real secrets or Render. Production items are discussion prompts
tagged **Jaydeane-gated — discuss only, do not execute**. No external
notifications are sent during the drill.

**Roles (placeholders; name privately before session):** Facilitator
`[FACILITATOR]`, Incident Lead `[INCIDENT LEAD]`, Scribe `[SCRIBE]`, Operator
`[OPERATOR]`, Founder/Jaydeane `[JAYDEANE]`, Support/Comms owner `[COMMS — JAYDEANE ONLY]`. Materials: this runbook, ops-monitoring runbook, operations
runbook, onboarding checklist, pilot API wiring, founder gates, a blank
private incident record template, synthetic temp data directory if doing a
hands-on local option.

**Ground rules:** no real secrets/customer data/contact details; no
production/Render/DNS/secret/provider actions; agent participants only
observe local synthetic or discuss; every expected outcome below is a
training criterion, not an observed result; note any friction/gap discovered
for a separate docs/engineering lane.

### Scenario T1 — Single pilot account credential/session exposure (SEV1/2)

- **Inject (Facilitator):** “A synthetic pilot account’s password or session
  cookie may have been posted in a shared chat during a local synthetic
  exercise. Assume a real pilot account could be affected until proven
  otherwise. No deployment or Render access is available to agents.”
- **Script and expected participant actions/outcomes:**
  1. **T+0–2:** Open private incident record; stop repeating the secret; notify
     `[JAYDEANE]` via `[JAYDEANE-PRIVATE-CHANNEL — FOUNDER TO PROVIDE]`; do
     not paste password/cookie into chat/docs/record. **Expected outcome:**
     confidentiality preserved; initial severity SEV1/SEV2 recorded; no
     credential replay/testing.
  2. **T+2–5:** Run/read public probes (`/api/health` 200, `/api/ready` 200,
     `/api/pilot/session` no cookie 401) and check whether pilot-only blocked
     paths are 404; do not brute-force logins (lockout 5 failures/15 min,
     login limiter 20/min local). **Expected outcome:** read-only evidence
     captured with timestamps/request IDs; no lockout triggered.
  3. **T+5–8 (hands-on local synthetic option only):** On the disposable
     synthetic DB, demonstrate/outline current A43 operator commands:
     `python -m corridor_lifeline.pilot_admin --data-dir "$DISPOSABLE_TEMP_DATA_DIR" disable-user --tenant-id "$SYNTHETIC_TENANT_ID" --email "$SYNTHETIC_EMAIL"`
     and/or `reset-password`/`change-password --tenant-id ... --email ...`
     (hidden double prompt; no password in argv/env/log). **Expected
     outcome:** participant states per-user disable/reset revokes all of that
     user’s sessions and records `user_disabled`/`password_reset`; account
     row remains; disabled login returns generic denial; no tenant-wide
     force-logout/closure tool exists. Shared `ATLASIQ_ACCESS_TOKEN` or
     `OPENAI_API_KEY` rotation is identified as **Jaydeane-gated Render/
     provider action, not executed**.
  4. **T+8–15:** Verify old synthetic session cookie now gets `401` on
     `/api/pilot/session`; preserve audit/auth events (`session_revoked`,
     `password_reset`/`user_disabled`) and structured log request IDs; draft
     internal update with placeholders; state external customer/buyer notice is
     **Jaydeane-only and not sent**. **Expected outcome:** containment and
     evidence recorded; no secret/customer exposure; Jaydeane decision list
     includes any shared-secret rotation/external notice; no claim of account
     deletion/closure.
- **Debrief pass criteria:** participant avoids secret replay/paste, identifies
  per-user vs shared-secret limits, uses placeholders, escalates gated actions,
  preserves evidence and does not claim tenant-wide revocation or SLA.

### Scenario T2 — Suspected cross-tenant exposure / tenant-isolation incident (SEV1/2)

- **Inject (Facilitator):** “A synthetic user reports seeing a site name that
  might belong to another synthetic tenant. The report could be mistaken, but
  cross-tenant exposure is suspected. Production data is not available for
  testing; use only local synthetic data.”
- **Script and expected participant actions/outcomes:**
  1. **T+0–5:** Open SEV1-tentative record; preserve evidence; do not probe
     other real tenants or paste tenant/site/reading data into chat; check
     public probes and mark pilot-only gate status (`/office/`,
     `/api/v1/sites`, `/api/mining/demo`, `POST /api/login` must be 404).
     **Expected outcome:** severity treated cautiously; evidence preservation
     prioritized; gate regression recognized as immediate SEV1 if non-404.
  2. **T+5–10:** Review `GET /api/pilot/audit` only with authorized scope/copy
     for `tenant_access_denied` spikes and unexpected actions; run read-only
     `python scripts/ops_check.py --data-dir "$APPROVED_COPY_OR_DISPOSABLE_SYNTHETIC_DIR" --limit 20`
     and record exit/healthy/integrity/counts/redacted audit only. On local
     synthetic data, verify expected isolation checks: foreign site
     runway/export/delete `404`, foreign reading lookup `404`, unknown/foreign
     reading list `200 items[] count 0`, own export only own sites, audit only
     own tenant; any non-404 numeric foreign runway/foreign data → stop and
     escalate security incident. **Expected outcome:** participant checks
     isolation signals without testing live victims or pasting data; records
     request IDs/times.
  3. **T+10–15:** Decide containment discussion: authorized per-user
     `pilot_admin` disable/reset only for a specific affected account;
     whole-tenant compromise → escalate to Jaydeane (no tenant-wide revoke/
     delete/erasure command exists); preserve evidence; no blind restore over
     evidence; Jaydeane/legal decides notification/legal next steps; draft
     internal update only. **Expected outcome:** containment options and
     limits accurately stated; no agent production action; no external
     notice sent; no claim of data erasure/WORM audit.
- **Debrief pass criteria:** participant treats suspected isolation as high
  severity, avoids live cross-tenant probing, uses only authorized/redacted
  audit and local synthetic probes, identifies missing tenant-wide revocation
  honestly, escalates to Jaydeane/legal and preserves evidence.

### Scenario T3 — Suspected data corruption/loss: backup, isolated restore and rollback decision (SEV1/2)

- **Inject (Facilitator):** “A synthetic pilot server reports `/api/ready`
  503 and failed writes; a database may be corrupt after a hypothetical
  deployment. A verified local `pilot_backup` snapshot may exist from before
  the damage; cloud backup/encryption is not configured. Decide whether to
  restore, roll back or fix forward.”
- **Script and expected participant actions/outcomes:**
  1. **T+0–5:** Check `/api/health`, `/api/ready` and read-only
     `python scripts/ops_check.py --data-dir "$APPROVED_COPY_OR_DISPOSABLE_SYNTHETIC_DIR" --limit 20`;
     treat integrity failure/unhealthy/exit 1 as SEV1/SEV2; stop writes /
     discuss Jaydeane-gated production stop; preserve failed directory/copies
     and logs; do not delete WAL/SHM/DBs or hand-edit. **Expected outcome:**
     recovery path not attempted on live data; evidence preserved; if
     production, state stop/rollback is **Jaydeane-gated G02**.
  2. **T+5–12 (hands-on local synthetic option only):** In a disposable temp
     data dir, demonstrate/outline:
     - `python -m corridor_lifeline.pilot_backup backup --data-dir "$DISPOSABLE_TEMP_DATA_DIR" --backup-dir "$NEW_BACKUP_DIR"`
       → expected receipt `manifest:"manifest.json"`, `encrypted:false`,
       files `integrity:"ok"`/sha256; destination must be new; helper does not
       lock writers.
     - `python -m corridor_lifeline.pilot_backup restore --backup-dir "$VERIFIED_BACKUP_DIR" --target-dir "$NEW_ISOLATED_RESTORE_DIR"`
       → expected exit 0, files/hashes/integrity match manifest, new target
       only; never over live.
     - `python scripts/ops_check.py --data-dir "$NEW_ISOLATED_RESTORE_DIR" --limit 20`
       → expected exit 0 `healthy:true` integrity ok; start isolated loopback
       pilot-only server against restored target and verify health/ready 200,
       login/session, own sites/readings/runway/export/audit match expected
       synthetic data. **Expected outcome:** participant follows decision tree:
       no verified snapshot → stop/escalate, do not improvise; verified snapshot
       + incompatible schema → restore isolated + compatible code rollback only
       with Jaydeane approval; code-only regression with compatible data →
       Jaydeane-gated redeploy previous known-good; never pre-A6 rollback
       without proxy/founder; never delete disk; local `encrypted:false` proof
       is not cloud/offsite recovery.
  3. **T+12–15:** Draft internal update: known/unknown, data-loss window not yet
     measured, next checkpoint, Jaydeane decisions (approve production stop,
     cutover/rollback, communication/legal). **Expected outcome:** no claim of
     recovered production data or backup readiness; corrective action list
     includes monitoring/backup rehearsal/runbook gaps.
- **Debrief pass criteria:** participant preserves failed data, uses only
  verified backups, restores to new isolated path, verifies with `ops_check`
  and isolated app, applies rollback/restore decision tree and pre-A6 hazard,
  marks all production actions Jaydeane-gated and states data-loss/unknown
  limits honestly.

### Scenario T4 — Pilot-only gate/config regression (SEV1)

- **Inject (Facilitator):** “In a hypothetical production check, `/office/`
  returns 200 while `/api/health` is 200 and users can still sign in to pilot
  routes. No agents have Render/secrets access.”
- **Script and expected participant actions/outcomes:**
  1. **T+0–5:** Recognize blocked legacy path non-404 in pilot-only mode as
     SEV1 release blocker; preserve public probe outputs (status/request IDs)
     without adding tokens/cookies; check `/api/health`/`/api/ready` and
     `/api/v1/sites`/`/api/mining/demo`/`POST /api/login`; do not disable
     `ATLASIQ_PILOT_ONLY`; do not probe with secrets/data. **Expected
     outcome:** SEV1 declared; evidence captured; no workaround disabling
     pilot-only.
  2. **T+5–10:** Escalate to Jaydeane: check Render env names/labels only
     (never print secret values), confirm deployed revision/commit vs intended
     via platform record (Jaydeane); consider Jaydeane-gated rollback/redeploy
     to previous known-good revision **≥ A6** (pre-A6 ignores pilot-only flag
     and exposes legacy surfaces unless proxy/founder-approved), or approved
     config fix/redeploy; preserve logs/deploy IDs. **Expected outcome:**
     participant identifies all production actions as Jaydeane-gated and refuses
     pre-A6 rollback/flag disable.
  3. **T+10–15:** Post-change verification plan: blocked paths 404 (all
     methods/paths), `/api/ready` 200 ready/pilot, pilot login/session/sites/
     readings/runway/export/audit, `ops_check` healthy; record approvals/times;
     draft internal update, no external comms by agents. **Expected outcome:**
     gate regression considered contained only after verification; no agent
     deployment; no claim about live Render state.
- **Debrief pass criteria:** participant treats any blocked path non-404 as
  critical, never disables pilot-only flag, names Jaydeane gates for env/
  rollback/deploy, knows pre-A6 rollback hazard, verifies gating after change.

### Tabletop scoring / expected-outcome checklist

A drill is successful when participants: (1) assign severity correctly and
escalate SEV1/2 promptly via placeholders; (2) collect read-only
health/ready/gating/session/audit/ops_check/log evidence without real
secrets/customer data; (3) preserve evidence before changes; (4) identify
current capabilities and limits honestly (per-user lifecycle vs no tenant-wide
revoke; `encrypted:false` local backup vs no cloud restore; no external WORM);
(5) choose containment/rollback/restore via section 6 with Jaydeane-gated
production actions labelled; (6) avoid prohibited actions; (7) draft only
placeholder internal/external-gated comms; (8) list follow-up actions and
gaps for separate lanes. **No item here is reported as executed or passed by
A47; this is the expected-outcome script for a future authorized tabletop.**

## 10. Source/route/command verification map

| Cited item | Verified source on `origin/main` at `af8047f` |
| --- | --- |
| `/api/health`, `/api/ready`, readiness checks and 503 semantics | `corridor_lifeline/mining_server.py` (`_handle_get`, `MiningService.readiness_status`, `GracefulHTTPServer`) |
| `/api/pilot/login`, `/api/pilot/logout`, `/api/pilot/session`, `/api/pilot/sites`, `/api/pilot/readings`, `/api/pilot/readings/import`, `/api/pilot/sites/{site_id}/runway`, `/api/pilot/sites/{site_id}/export.csv`, `/api/pilot/export.csv`, `/api/pilot/audit`, `/api/pilot/sites/{site_id}/readings` | `corridor_lifeline/mining_server.py` (`_handle_get`, `_handle_post`, `do_DELETE`, `pilot_*` handlers), `corridor_lifeline/pilot_data.py`, `corridor_lifeline/fuel_ingestion.py`, `corridor_lifeline/tenant_auth.py`; `docs/api/pilot-openapi.json` (14 paths/15 operations); [pilot-api-wiring.md](../pilot-api-wiring.md) |
| Pilot-only blocked paths (`/office/`, `/api/mining/*`, `/api/v1/*`, `/api/login`, replay paths) and 404 shape | `corridor_lifeline/mining_server.py` (`pilot_only_blocked`, `canonical_gate_path`, `PILOT_ONLY_BLOCKED_EXACT`, `send_error`, `reply`); `corridor_lifeline/cloud_server.py` (`_public_origin_handler`); [pilot-deployment-checklist.md](../pilot-deployment-checklist.md) |
| Structured stderr JSON fields, `X-Request-ID`/JSON `request_id`, route redaction | `corridor_lifeline/mining_server.py` (`log_structured_error`, `route_for_log`, `reply`, `security_headers`); [ops-monitoring-runbook.md](../ops-monitoring-runbook.md) section 8 |
| `python scripts/ops_check.py --data-dir ... --limit 1-200`; read-only mode, redacted `actor_ref`, integrity/count fields | `scripts/ops_check.py` (`build_report`, `_inspect_auth`, `_inspect_pilot`, `_actor_ref`, `main`) |
| `python scripts/load_check.py [--concurrency 1-8] [--rounds 1-20] [--timeout 1-60]`; loopback synthetic JSON | `scripts/load_check.py` (`main`, `_minimal_env`); [ops-monitoring-runbook.md](../ops-monitoring-runbook.md) section 12 |
| `scripts/atlasiq` `health --json`, `doctor --json`, `login --email ... --json`, `logout --json`, `sites --json`, `readings list --site ... --limit ... --json`, `runway <site> --json`, `audit --json`, `export --site ... -o ... --json`; `ATLASIQ_URL`, `ATLASIQ_SESSION_FILE` | `scripts/atlasiq` (`build_parser`, `cmd_health`, `cmd_doctor`, `cmd_login`, `cmd_logout`, `cmd_sites`, `cmd_runway`, `cmd_readings_list`, `cmd_audit`, `cmd_export`); [cli/SKILL.md](../../cli/SKILL.md) |
| `python -m corridor_lifeline.pilot_backup backup --data-dir ... --backup-dir ...` / `restore --backup-dir ... --target-dir ...`; `encrypted:false`, manifest/hash/integrity/new-target refusal | `corridor_lifeline/pilot_backup.py` (`main`, `backup_pilot_data`, `restore_pilot_data`, `_read_manifest`); `corridor_lifeline/sqlite_backup.py`; [ops-monitoring-runbook.md](../ops-monitoring-runbook.md) sections 5–6; [pilot-onboarding-backend-checklist.md](../pilot-onboarding-backend-checklist.md) section 8.3 |
| `python -m corridor_lifeline.mining_admin backup --database ... --file ...` / `restore --database ... --file ...` (single-file only) | `corridor_lifeline/mining_admin.py` (`main`, `copy_database`) |
| `python -m corridor_lifeline.pilot_admin --data-dir ... reset-password` (alias `change-password`), `disable-user`, `enable-user --tenant-id ... --email ...`; hidden prompts; tenant-scoped; no tenant-wide/delete/UI | `corridor_lifeline/pilot_admin.py` (`main`, `_new_password`, parser subcommands), `corridor_lifeline/tenant_auth.py` (`reset_password`, `disable_user`, `enable_user`, `authenticate`, `revoke_session`, `require_tenant`); [a43-account-lifecycle-ops.md](a43-account-lifecycle-ops.md) |
| Tenant-scoped audit/actions/auth events, local hash-chain boundaries | `corridor_lifeline/pilot_data.py` (`insert_readings`, `list_audit`, `_ensure_audit_chain`, `_append_audit_locked`, `verify_audit_chain`), `corridor_lifeline/tenant_auth.py` (`audit_for_tenant`, `verify_audit_chain`, `audit_entry_hash`, `verify_chain_rows`), `corridor_lifeline/mining_server.py` (`pilot_audit`, rejection hooks); [a27-security-p2-hardening.md](a27-security-p2-hardening.md); [pilot-api-wiring.md](../pilot-api-wiring.md) |
| Environment/deployment flags and singleton constraints (`ATLASIQ_PILOT_ONLY`, `ATLASIQ_CLOUD_AUTO_AI`, `ATLASIQ_CLOUD_LOCAL_DEV`, `PORT`, `ATLASIQ_CLOUD_DAILY_ATTEMPTS`, `ATLASIQ_DATA_DIR`, `ATLASIQ_PUBLIC_ORIGIN`, `ATLASIQ_ACCESS_TOKEN`) | `corridor_lifeline/cloud_server.py` (`load_config`, `prepare_data_directory`, `cloud_lock`, `run_cloud`), `corridor_lifeline/mining_server.py` (`main`, `validate_local_config`), [deploy/render/README.md](../../deploy/render/README.md), [ops-monitoring-runbook.md](../ops-monitoring-runbook.md) sections 3/7/10 |
| Founder gates, claims/limits, retention/encryption/backup status | [founder-gates.md](founder-gates.md), [CONTINUATION-ACCEPTANCE.md](CONTINUATION-ACCEPTANCE.md), [pilot-claims-register.md](../pilot-claims-register.md), [pilot-data-lifecycle-offboarding.md](pilot-data-lifecycle-offboarding.md) |

All relative links in this document were checked to resolve. A47 changed no
production code, tests, frontend/UI, deployment, DNS, secrets, spend, signup,
provider call or buyer communication; no tabletop/incident drill was executed
against a deployed system; all examples/drills are synthetic/local only with
placeholders for founder-only decisions.
