# Pilot onboarding backend checklist — evidence refresh (A441)

> **Status: NOT YET READY FOR PILOTS.**
> This is a backend/docs evidence checklist only. It is built from a solo,
> working **prototype** with **synthetic/local demo data**: **no customers, no
> pilots, no revenue and no backers yet**. No real buyer, customer, recipient or
> operational data is used, and nothing here is a deployment, compliance,
> security or legal sign-off.
>
> **Scope and evidence base:** new `docs/agent-team/pilot-onboarding-backend-checklist.md`
> plus `tests/test_pilot_onboarding_checklist.py` only; the older `docs/pilot-onboarding-backend-checklist.md`
> is left unchanged. No backend route, CLI, schema, OpenAPI, frontend/UI,
> style or template was edited, and no live server/CLI/backup rollout was
> executed for this refresh. Every route, file, class and function named below
> is pinned to the repository by the focused test file; anything not wired is
> marked **GAP** rather than described as a capability.
>
> **Pause and safety boundaries:** buyer outreach is **PAUSED since 2026-12-21
> 02:08 AWST** and must not be resumed by agents. No real email sending,
> deployment, DNS/TLS change, secret entry, spending, signup, provider call,
> package install or buyer/customer contact is performed or authorised here.

## 0. How to read the status labels

- **WIRED** — a real local CLI command or HTTP route exists in the named source
  file and is exercised by the checklist commands below.
- **STANDALONE** — a tested backend module/function exists, but it is **not
  wired** into the HTTP server or operator CLI in this tree; treat it as a
  building block, not an operator capability. Listed as a **GAP** for onboarding.
- **GAP** — no working operator capability exists in this tree; do not demo,
  promise or sell it as available.
- **JAYDEANE-ONLY** — a founder gate requiring Jaydeane's decision/action; not
  executed, approved or waived by this document.

**Hard stop:** use disposable synthetic data and a loopback/local data directory
only. Never enter real customer data, real credentials, buyer contacts or
secrets in the repo, chat, tickets, logs or command arguments. Passwords are
hidden-prompted or supplied with `--password-stdin` and are never printed.

## 1. Create tenant

**Status: WIRED as a local operator CLI; no HTTP tenant-creation route (GAP).**

The canonical operator path is `corridor_lifeline/pilot_admin.py` backed by
`TenantAuthStore.create_tenant` and `TenantAuthStore.create_user` in
`corridor_lifeline/tenant_auth.py`:

```bash
python -m corridor_lifeline.pilot_admin --data-dir "$ATLASIQ_DATA_DIR" \
  create-tenant --name "Synthetic Operator A"
python -m corridor_lifeline.pilot_admin --data-dir "$ATLASIQ_DATA_DIR" \
  create-user --tenant-id "ten_<synthetic>" \
  --email "synthetic-pilot@example.invalid" --role admin
```

- **Expected:** tenant JSON has a synthetic `ten_` id and trimmed name (160
  characters maximum); create-user prompts for a synthetic password twice
  (hidden; 12 characters minimum), stores only a PBKDF2 hash and returns a
  synthetic `usr_` id. Use `.invalid` addresses only. Verify read-only with:
  `python scripts/ops_check.py --data-dir "$ATLASIQ_DATA_DIR" --limit 5`.
- **Evidence pins:** `corridor_lifeline/pilot_admin.py` (`main`),
  `corridor_lifeline/tenant_auth.py` (`TenantAuthStore.create_tenant`,
  `TenantAuthStore.create_user`, `prepare_private_sqlite`),
  `tests/test_pilot_tenant_provisioning.py`.
- **Standalone alternative (not wired into server/CLI):**
  `corridor_lifeline/pilot_tenant_provisioning.py` provides the module CLI
  `provision-tenant`, `disable-tenant` and `enable-tenant` with `--dry-run`;
  `TenantProvisioner.provision` returns a one-time credential once and sends no
  email. This is **not** wired into `mining_server.py` or `scripts/atlasiq`.
- **GAPS:** no HTTP admin tenant-creation route; no self-service tenant signup
  served over HTTP (the transport-neutral registration flow in section 2 is
  not mounted); no dashboard/frontend workspace (frontend is parked for Codex).
  Do not claim a hosted signup or billing flow.

## 2. Register / verify / password-reset codes

**Status: STANDALONE — transport-neutral backend dispatch only; HTTP/email
wiring is a GAP.**

`corridor_lifeline/tenant_auth.py` implements the registration and one-time-code
state machine:

- `TenantAuthStore.register_tenant` creates an unverified tenant/admin and a
  6-digit email-confirmation code (10-minute expiry, salted PBKDF2 hash stored);
  `TenantAuthStore.verify_email_code` confirms it;
  `TenantAuthStore.resend_email_confirmation` reissues within rate limits.
- `TenantAuthStore.request_password_reset_code` and
  `TenantAuthStore.confirm_password_reset_code` implement the code-based reset
  flow. Operator password reset without a code remains the local CLI in section 8.
- `MailSender.send_code` is an **interface only**: the caller must inject a
  sender; `TenantAuthStore.register_tenant`/verification/reset require it, and a
  delivery failure rolls the transaction back. `corridor_lifeline/tenant_auth.py`
  performs no network call and contains no SMTP client or real mailbox sender.
- `dispatch_auth_route` and the `AUTH_ROUTES` table expose transport-neutral
  handlers for these exact routes: `POST /api/auth/register`,
  `POST /api/auth/verify-email`, `POST /api/auth/resend-verification`,
  `POST /api/auth/password-reset/request`,
  `POST /api/auth/password-reset/confirm`.

```python
# Future-wiring shape only (not an HTTP route in this tree):
#   status, body = dispatch_auth_route(store, "POST", "/api/auth/register",
#                                      payload, mail_sender=<approved sender>)
```

- **Evidence pins:** `corridor_lifeline/tenant_auth.py` (`MailSender.send_code`,
  `TenantAuthStore.register_tenant`, `TenantAuthStore.verify_email_code`,
  `TenantAuthStore.resend_email_confirmation`,
  `TenantAuthStore.request_password_reset_code`,
  `TenantAuthStore.confirm_password_reset_code`, `dispatch_auth_route`,
  `AUTH_ROUTES`), `tests/test_tenant_auth_registration.py`.
- **GAP (honest):** those five auth routes in the route table are **not served by
  `corridor_lifeline/mining_server.py`**; there is no live registration page,
  no SMTP/mail transport implementation and no real email delivery. Do not show
  or promise self-service signup or password-reset email until a future wiring
  lane approves a real mail transport and HTTP dispatch. Real SMTP is a
  Jaydeane-only gate (section 9). No real email address may be used in tests or
  demos.

## 3. Invite

**Status: STANDALONE — backend module only; HTTP/CLI and email delivery are
GAPs.**

`corridor_lifeline/pilot_invitations.py` provides `TenantInvitationStore`:
`issue_invitation`, `verify_invitation`, `accept_invitation`,
`revoke_invitation`, `get_invitation` and `list_invitations`. It stores only a
SHA-256 hash of the high-entropy token in `tenant_invitations` inside the
private `auth.sqlite3`; issue returns the one-time token once for the caller to
deliver, accept is single-use and binds tenant/email/role, and revoke is
tenant-scoped/idempotent. No email is sent by the module.

- **Evidence pins:** `corridor_lifeline/pilot_invitations.py`
  (`TenantInvitationStore.issue_invitation`,
  `TenantInvitationStore.verify_invitation`,
  `TenantInvitationStore.accept_invitation`,
  `TenantInvitationStore.revoke_invitation`,
  `TenantInvitationStore.get_invitation`,
  `TenantInvitationStore.list_invitations`), `tests/test_pilot_invitations.py`.
- **GAP (honest):** no route is wired in `corridor_lifeline/mining_server.py`
  and no `scripts/atlasiq` or `pilot_admin` invite command exists; there is no
  email invitation delivery. For a synthetic local account today, use the
  `pilot_admin.py create-user` command in section 1. Do not claim an invite
  email or self-service invite flow.

## 4. Load data / upload

**Status: WIRED — loopback/local pilot HTTP API and CLI.**

Routes served by `corridor_lifeline/mining_server.py` (tenant derived from the
authenticated pilot session; pilot routes reject missing/invalid session and
enforces same-origin/CSRF on writes):

- `POST /api/pilot/readings` — add one manual synthetic reading.
- `POST /api/pilot/readings/import` — atomic CSV template import
  (`text/csv` or `application/csv`; bounded to 500 rows / 1,000,000 bytes /
  4,096-character fields by `fuel_ingestion.parse_csv`).
- `GET /api/pilot/readings` and `GET /api/pilot/readings/{reading_id}` — read
  own-tenant readings; `GET /api/pilot/sites` — list own-tenant sites.
- `GET /api/pilot/export.csv` — export own-tenant readings CSV.
- `DELETE /api/pilot/sites/{site_id}/readings` — delete one own-tenant site's
  readings only (destructive; synthetic data only; no tenant-wide delete exists).

CLI commands in `scripts/atlasiq`: `readings add`, `readings list`, `import`,
`sites`, `export`; use `--json` for structured output, `--dry-run` on
`readings add`/`import` to validate without sending, and `ATLASIQ_URL`/
`ATLASIQ_SESSION_FILE` pointing at a loopback server and a private session file
outside the repo. Example synthetic manual add:

```bash
ATLASIQ_URL="$BASE" ATLASIQ_SESSION_FILE="$CLI_DIR/session.json" \
  scripts/atlasiq readings add --site-id synthetic-site-a \
  --measured-at "2026-12-22T06:00:00+00:00" --tank-capacity-l 500000 \
  --fuel-level-l 185000 --burn-lph 4200 --reserve-l 50000 --dry-run --json
scripts/atlasiq readings add --site-id synthetic-site-a \
  --measured-at "2026-12-22T06:00:00+00:00" --tank-capacity-l 500000 \
  --fuel-level-l 185000 --burn-lph 4200 --reserve-l 50000 --json
```

- **Expected:** manual add returns the stored reading and audit snapshot for the
  synthetic tenant; CSV import returns imported/sites/readings/row_errors and is
  all-or-nothing on validation errors. `measured_at` must be an aware ISO-8601
  timestamp (for example `+08:00` or `Z`); validation, size and timezone rules
  are enforced by `corridor_lifeline/fuel_ingestion.py` (`validate_reading`,
  `parse_csv`) and `corridor_lifeline/pilot_data.py` (`PilotStore.insert_readings`,
  `PilotStore.insert_csv_readings`, `PilotStore.list_readings`,
  `PilotStore.list_sites`, `PilotStore.list_audit`). `scripts/load_check.py`
  (`run_load_check`, optional `--concurrency`, `--rounds`, `--timeout`) is a
  local loopback synthetic load/smoke harness only; it proves nothing about
  hosted capacity.
- **Evidence pins:** `corridor_lifeline/mining_server.py`
  (`MiningService.pilot_add_reading`, `MiningService.pilot_import_csv`,
  `MiningService.pilot_list_readings`, `MiningService.pilot_get_reading`,
  `MiningService.pilot_list_sites`, `MiningService.pilot_export`,
  `MiningService.pilot_delete_site_readings`, `route_for_log`),
  `corridor_lifeline/fuel_ingestion.py` (`validate_reading`, `parse_csv`),
  `corridor_lifeline/pilot_data.py` (`PilotStore.insert_readings`,
  `PilotStore.insert_csv_readings`, `PilotStore.list_readings`,
  `PilotStore.list_sites`, `PilotStore.list_audit`), `scripts/atlasiq`
  (`build_parser`, `cmd_readings_list`, `cmd_readings_add`, `cmd_import`,
  `cmd_sites`, `cmd_export`), `scripts/load_check.py` (`run_load_check`),
  `tests/test_pilot_http.py`, `tests/test_atlasiq_cli.py`.
- **GAP/limits:** no file-attachment/document-upload route exists; "upload"
  means bounded CSV import or manual reading JSON only. No real customer data,
  no arbitrary SQLite edits, no extra ingest source integration is wired here.

## 5. Verify runway

**Status: WIRED — deterministic arithmetic from caller-supplied readings; not a
prediction, guarantee or compliance claim.**

- **Routes:** `GET /api/pilot/sites` (own-tenant sites);
  `GET /api/pilot/readings?site_id=synthetic-site-a` (bounded list);
  `GET /api/pilot/sites/{site_id}/runway` with optional runway query options.
- **CLI:** `scripts/atlasiq runway synthetic-site-a --json` (optional flags
  `--delivery-advance-hours`, `--safety-buffer-hours`, `--topup-litres`,
  `--target-runway-hours`, `--burn-reduction-pct`); `scripts/atlasiq sites
  --json`; `scripts/atlasiq readings list --site synthetic-site-a --json`.
- **Expected:** own-tenant loaded site returns the headline/options and runway
  arithmetic derived from the stored synthetic reading; unknown/no-reading site
  returns a generic not-found error rather than an invented number; stale data
  is surfaced honestly by the existing freshness/unknown semantics. The runway
  calculation lives in `corridor_lifeline/fuel_ingestion.py` (`runway`) and is
  served through `MiningService.pilot_runway` in `corridor_lifeline/mining_server.py`.
- **Evidence pins:** `corridor_lifeline/mining_server.py`
  (`MiningService.pilot_runway`, `MiningService.pilot_list_sites`),
  `corridor_lifeline/fuel_ingestion.py` (`runway`), `scripts/atlasiq`
  (`cmd_runway`, `cmd_sites`), `tests/test_pilot_cli_runway_options.py`,
  `tests/test_pilot_http.py`.
- **GAP/limits:** no guarantee of supply, savings, route safety or dispatch
  decision; no live supplier pricing/cost/lead-time model promised; not a real
  customer validation or hosted performance proof. Verify against synthetic
  local fixtures only in this lane.

## 6. Demo tenant seed / reset

**Status: WIRED as a local operator script; no HTTP route (GAP).**

`scripts/seed_demo_tenant.py` provides the local synthetic demo utility:

```bash
python scripts/seed_demo_tenant.py --data-dir "$ATLASIQ_DATA_DIR" seed --password-stdin
python scripts/seed_demo_tenant.py --data-dir "$ATLASIQ_DATA_DIR" reset --password-stdin
```

- **What it does:** `seed_demo_tenant` idempotently creates/uses the clearly
  labelled synthetic demo tenant (`SYNTHETIC DEMO TENANT - ...`) and synthetic
  `.invalid` admin, then inserts only missing fixed synthetic demo readings for
  two synthetic demo sites. `reset_demo_tenant` deletes only that synthetic demo
  tenant's readings via `PilotStore.delete_site_readings` and re-inserts the
  fixed seed set; it never touches other tenants. JSON output carries
  `synthetic: true`, `synthetic_seed_version`, synthetic site ids and the notice
  `SYNTHETIC DEMO ONLY - not real customer/operational data`.
- **Evidence pins:** `scripts/seed_demo_tenant.py` (`seed_demo_tenant`,
  `reset_demo_tenant`, `synthetic_demo_readings`, `main`),
  `corridor_lifeline/pilot_data.py` (`PilotStore.delete_site_readings`),
  `tests/test_seed_demo_tenant.py`.
- **GAP (honest):** this is a **local script only** — no HTTP demo
  seed/reset route exists and it is not a real customer provisioning,
  offboarding or tenant-erasure tool. Do not present reset as production
  cleanup or let real data share that tenant. Password must come from hidden
  prompt or stdin; never pass it as an argument.

## 7. Backup / restore

**Status: WIRED as a local coherent helper; offsite/encrypted/scheduled
production recovery is a GAP and Jaydeane-only (G09).**

```bash
BACKUP_BASELINE="$SYNTHETIC_BACKUP_ROOT/baseline-$(date -u +%Y%m%dT%H%M%SZ)"  # new path outside repo/live data
python -m corridor_lifeline.pilot_backup backup \
  --data-dir "$ATLASIQ_DATA_DIR" --backup-dir "$BACKUP_BASELINE"
RESTORE_TARGET="$SYNTHETIC_BACKUP_ROOT/restore-check-$(date -u +%Y%m%dT%H%M%SZ)" # new target; never live data
python -m corridor_lifeline.pilot_backup restore \
  --backup-dir "$BACKUP_BASELINE" --target-dir "$RESTORE_TARGET"
```

- **What it does:** `backup_pilot_data` / `restore_pilot_data` in
  `corridor_lifeline/pilot_backup.py` create a coherent snapshot set of the
  private pilot SQLite databases (including `auth.sqlite3` and `pilot.sqlite3`,
  and `mining.sqlite3` if present) with a SHA-256/integrity `manifest.json`,
  refuse an existing target and restore only into a new isolated directory.
  `corridor_lifeline/sqlite_backup.py` (`backup_database`, `restore_database`,
  `verify_database`) is the SQLite online-backup primitive.
  `python -m corridor_lifeline.pilot_backup_drill` (`run_backup_restore_drill`)
  is a disposable synthetic end-to-end backup/restore proof, not a production
  restore.
- **Evidence pins:** `corridor_lifeline/pilot_backup.py` (`backup_pilot_data`,
  `restore_pilot_data`, `main`), `corridor_lifeline/sqlite_backup.py`
  (`backup_database`, `restore_database`, `verify_database`),
  `corridor_lifeline/pilot_backup_drill.py` (`run_backup_restore_drill`,
  `main`), `corridor_lifeline/pilot_backup_verification.py`
  (`PilotBackupVerificationStore.register_backup`,
  `PilotBackupVerificationStore.record_restore_test`,
  `PilotBackupVerificationStore.check_freshness`),
  `scripts/ops_check.py` (`build_report`),
  `tests/test_pilot_backup_restore_proof.py`,
  `tests/test_pilot_backup_restore_integrity.py`,
  `tests/test_pilot_backup_drill.py`, `tests/test_sqlite_backup.py`.
- **GAPS (honest):** the snapshot is local and unencrypted (`encrypted: false`);
  there is no encrypted offsite destination, key custody, scheduled backup,
  retention/expiry job, production restore rehearsal or hosted restore verified.
  `PilotBackupVerificationStore` is standalone metadata history only and is not
  wired to the server or CLI. Quiesce writers before any future approved backup;
  never restore over a live data directory. Offsite backup/key custody/real-data
  policy is Jaydeane-only (G09/G12).

## 8. Support / rollback

**Status: PARTIAL — read-only local checks, local account CLI and tabletop docs
exist; hosted monitoring, automated rollback, support access wiring and
tenant-wide erasure are GAPs.**

- **Read-only local checks:** `python scripts/ops_check.py --data-dir
  "$ATLASIQ_DATA_DIR" --limit 5` inspects SQLite integrity/row/audit summaries
  without writes or network; `scripts/atlasiq health --json`, `doctor --json`
  and `audit --json` check the loopback pilot service and audit view.
- **Local account lifecycle CLI (`corridor_lifeline/pilot_admin.py`):**
  `reset-password` (alias `change-password`), `disable-user`, `enable-user`
  operate on one tenant-scoped synthetic account, use hidden prompts and revoke
  sessions where implemented. There is **no** tenant-wide deletion, account
  closure or bulk force-logout CLI.
- **Standalone modules (not wired into `mining_server.py` / CLI — GAP):**
  `corridor_lifeline/pilot_support_access.py`
  (`SupportAccessStore.request_grant`, `approve_grant`, `revoke_grant`,
  `get_grant`, `list_grants`, `require_active_grant`) models time-boxed operator
  grants without secrets; `corridor_lifeline/pilot_diagnostics.py`
  (`build_diagnostics_snapshot`, `redact_diagnostics`) builds a redacted
  tenant-scoped diagnostics snapshot; `corridor_lifeline/pilot_onboarding_progress.py`
  (`PilotOnboardingProgressStore.create_checklist`,
  `PilotOnboardingProgressStore.update_step`,
  `PilotOnboardingProgressStore.get_checklist`) models checklist progress.
  None is exposed as an HTTP route or CLI command today.
- **Operator docs (read-only evidence, not an executed drill):**
  [pilot-incident-rollback-drill.md](pilot-incident-rollback-drill.md) is an
  operator runbook/tabletop plan only; [pilot-data-lifecycle-offboarding.md](pilot-data-lifecycle-offboarding.md)
  records lifecycle/offboarding boundaries; [ops-monitoring-runbook.md](../ops-monitoring-runbook.md)
  documents health/readiness/backup gaps; [founder-gates.md](founder-gates.md)
  lists open founder gates.
- **GAPS (honest):** no automated monitoring, alerting, pager, error tracker,
  status page or published support contact/escalation channel exists; support
  contact and on-call ownership are Jaydeane-only (G10/G13). No production
  restart/rollback/deployment/migration is performed or verified by agents;
  those actions are Jaydeane-only. No real tenant deletion/erasure, encrypted
  backup restore or data cutover exists. Never hand-edit live SQLite, never
  delete `-wal`/`-shm`/lock files and never restore over a live data directory.
- **Evidence pins:** `scripts/ops_check.py` (`build_report`, `main`),
  `corridor_lifeline/pilot_admin.py` (`main`),
  `corridor_lifeline/pilot_support_access.py`
  (`SupportAccessStore.request_grant`, `SupportAccessStore.approve_grant`,
  `SupportAccessStore.revoke_grant`, `SupportAccessStore.get_grant`,
  `SupportAccessStore.list_grants`, `SupportAccessStore.require_active_grant`),
  `corridor_lifeline/pilot_diagnostics.py` (`build_diagnostics_snapshot`,
  `redact_diagnostics`), `corridor_lifeline/pilot_onboarding_progress.py`
  (`PilotOnboardingProgressStore.create_checklist`,
  `PilotOnboardingProgressStore.update_step`,
  `PilotOnboardingProgressStore.get_checklist`), `scripts/atlasiq`
  (`cmd_health`, `cmd_doctor`, `cmd_audit`),
  `tests/test_pilot_support_access.py`,
  `tests/test_pilot_onboarding_progress.py`,
  `tests/test_pilot_ops_readiness_negative.py`.

## 9. Founder gates — Jaydeane-only (Fly / DNS / SMTP / pricing)

All gates below are **Jaydeane-only** and remain open/unexecuted by agents.
This checklist does not clear, waive or perform any of them.

| Gate | Current honest status | Jaydeane-only action / evidence |
| --- | --- | --- |
| **Fly.io deployment** | Setup path approved 21 Dec 2026 morning per gate evidence, but **not deployed or verified by agents**; live `ATLASIQ_PILOT_ONLY=true`, host config, persistent volume and rollback revision are unverified. `deploy/fly/fly.toml` and `deploy/fly/Dockerfile` are preparation templates only. | Decide and execute any production deployment directly; see [founder-gates.md](founder-gates.md) and [fly-pilot-runbook.md](fly-pilot-runbook.md). |
| **DNS / TLS / public HTTPS origin** | Current live DNS/TLS state is unknown/unverified; no DNS or certificate change/probe was made by agents; custom hostname and mail DNS records must be preserved. | Own the registrar/DNS/web-host account and approve exact TLS/DNS records or accepted provider origin. |
| **SMTP / email sending** | No SMTP client or outbound email sender exists in the runtime; `MailSender` in `tenant_auth.py` is a caller-supplied interface only, and `corridor_lifeline/alerts.py` only constructs local draft email bytes. `SMTP_*` names in [fly-pilot-runbook.md](fly-pilot-runbook.md) are reserved, inactive secret names; buyer outreach is PAUSED since 2026-12-21 02:08 AWST. | Do not send real email or contact buyers. Only Jaydeane may approve a mail provider/domain/SMTP credentials and any future sending feature. |
| **Pricing / commercial terms** | Proposal only — no approved price, offer, discount, licence, contract or terms; no customers/pilots/revenue exist. Do not invent prices, customers, licences or endorsements. | Jaydeane alone decides and records final pricing and commercial terms. |

Other open gates (host secrets/env G04, buyer approval G01, legal/privacy
G06/G12, backup destination/keys G09, monitoring G10, support contact G13,
final security acceptance G16) remain listed in [founder-gates.md](founder-gates.md)
and are not cleared here. Frontend/UI/styles/templates and UI acceptance are
parked for Codex and untouched by this backend/docs lane.

## 10. Gaps that are not capabilities

| ID | Gap | Current truth |
| --- | --- | --- |
| GAP-1 | Self-service registration / email verification / reset over HTTP and SMTP | `tenant_auth.py` has transport-neutral dispatch + `MailSender` interface only; not served by `mining_server.py`; no SMTP transport; no real email sending. |
| GAP-2 | Operator invite HTTP/CLI and invite email | `pilot_invitations.py` standalone module only; use `pilot_admin.py create-user` for synthetic local accounts; no email sending. |
| GAP-3 | Remote demo seed/reset route | `scripts/seed_demo_tenant.py` is local CLI only; synthetic demo tenant only; not real cleanup/offboarding. |
| GAP-4 | Encrypted/offsite/scheduled backup, key custody, production restore | `pilot_backup.py` is local coherent `encrypted:false` helper; `pilot_backup_drill.py` is disposable synthetic proof; no offsite/encryption/retention/production restore. |
| GAP-5 | Support access grants, diagnostics snapshot, onboarding progress wiring | Standalone modules `pilot_support_access.py`, `pilot_diagnostics.py`, `pilot_onboarding_progress.py` exist with tests but no HTTP/CLI wiring; no monitoring/pager/support contact. |
| GAP-6 | Tenant provisioning/progress server wiring | `pilot_tenant_provisioning.py` has module CLI only; `pilot_onboarding_progress.py` is standalone; operator bootstrap remains `pilot_admin.py`. |
| GAP-7 | Tenant-wide deletion / closure / erasure | Only per-site readings deletion route exists (`DELETE /api/pilot/sites/{site_id}/readings`); no tenant-wide delete/offboard/erasure command or UI exists. |
| GAP-8 | Real compliance, safety, certification, hosted capacity or security proof | None claimed; synthetic prototype only; `NOT YET READY FOR PILOTS`. |

## 11. Route evidence table

Routes are pinned to the source file and symbol named in the row. The five
auth routes below exist only as `AUTH_ROUTES` entries in
`corridor_lifeline/tenant_auth.py` and are **not served** by
`corridor_lifeline/mining_server.py` (GAP).

| Method | Route | Source and symbol | Status |
| --- | --- | --- | --- |
| POST | `/api/pilot/login` | `corridor_lifeline/mining_server.py` (`MiningService.pilot_login`) | WIRED |
| POST | `/api/pilot/logout` | `corridor_lifeline/mining_server.py` (`MiningService.pilot_logout`) | WIRED |
| GET | `/api/pilot/session` | `corridor_lifeline/mining_server.py` (`MiningService.pilot_principal`) | WIRED |
| GET | `/api/pilot/csrf` | `corridor_lifeline/mining_server.py` (CSRF bootstrap in HTTP handler) | WIRED |
| GET | `/api/pilot/sites` | `corridor_lifeline/mining_server.py` (`MiningService.pilot_list_sites`) | WIRED |
| GET | `/api/pilot/sites/{site_id}/runway` | `corridor_lifeline/mining_server.py` (`MiningService.pilot_runway`) | WIRED |
| POST | `/api/pilot/readings` | `corridor_lifeline/mining_server.py` (`MiningService.pilot_add_reading`) | WIRED |
| GET | `/api/pilot/readings` | `corridor_lifeline/mining_server.py` (`MiningService.pilot_list_readings`) | WIRED |
| GET | `/api/pilot/readings/{reading_id}` | `corridor_lifeline/mining_server.py` (`MiningService.pilot_get_reading`) | WIRED |
| POST | `/api/pilot/readings/import` | `corridor_lifeline/mining_server.py` (`MiningService.pilot_import_csv`) | WIRED |
| GET | `/api/pilot/export.csv` | `corridor_lifeline/mining_server.py` (`MiningService.pilot_export`) | WIRED |
| DELETE | `/api/pilot/sites/{site_id}/readings` | `corridor_lifeline/mining_server.py` (`MiningService.pilot_delete_site_readings`) | WIRED (site readings only; destructive) |
| GET | `/api/pilot/audit` | `corridor_lifeline/mining_server.py` (`MiningService.pilot_audit`) | WIRED |
| GET | `/api/health` | `corridor_lifeline/mining_server.py` (liveness only) | WIRED |
| GET | `/api/ready` | `corridor_lifeline/mining_server.py` (read-only store readiness) | WIRED |
| POST | `/api/auth/register` | `corridor_lifeline/tenant_auth.py` (`AUTH_ROUTES`, `dispatch_auth_route`) | GAP — transport-neutral only; not served by mining_server |
| POST | `/api/auth/verify-email` | `corridor_lifeline/tenant_auth.py` (`AUTH_ROUTES`, `dispatch_auth_route`) | GAP — transport-neutral only; not served by mining_server |
| POST | `/api/auth/resend-verification` | `corridor_lifeline/tenant_auth.py` (`AUTH_ROUTES`, `dispatch_auth_route`) | GAP — transport-neutral only; not served by mining_server |
| POST | `/api/auth/password-reset/request` | `corridor_lifeline/tenant_auth.py` (`AUTH_ROUTES`, `dispatch_auth_route`) | GAP — transport-neutral only; not served by mining_server |
| POST | `/api/auth/password-reset/confirm` | `corridor_lifeline/tenant_auth.py` (`AUTH_ROUTES`, `dispatch_auth_route`) | GAP — transport-neutral only; not served by mining_server |

`route_for_log` in `corridor_lifeline/mining_server.py` keeps structured-log
route templates for these pilot routes and never logs query strings or raw
sensitive identifiers.

## 12. Module, CLI, and symbol evidence

| Area | Path | Pinned symbols / commands | Status |
| --- | --- | --- | --- |
| HTTP server/routes | `corridor_lifeline/mining_server.py` | `route_for_log`, `MiningService.pilot_login`, `MiningService.pilot_logout`, `MiningService.pilot_principal`, `MiningService.pilot_add_reading`, `MiningService.pilot_import_csv`, `MiningService.pilot_list_readings`, `MiningService.pilot_get_reading`, `MiningService.pilot_list_sites`, `MiningService.pilot_runway`, `MiningService.pilot_export`, `MiningService.pilot_delete_site_readings`, `MiningService.pilot_audit` | WIRED (pilot routes above) |
| Auth and tenancy | `corridor_lifeline/tenant_auth.py` | `MailSender.send_code`, `TenantAuthStore.create_tenant`, `TenantAuthStore.create_user`, `TenantAuthStore.reset_password`, `TenantAuthStore.disable_user`, `TenantAuthStore.enable_user`, `TenantAuthStore.register_tenant`, `TenantAuthStore.verify_email_code`, `TenantAuthStore.resend_email_confirmation`, `TenantAuthStore.request_password_reset_code`, `TenantAuthStore.confirm_password_reset_code`, `TenantAuthStore.authenticate`, `dispatch_auth_route`, `AUTH_ROUTES`, `prepare_private_sqlite` | WIRED core store; auth code HTTP dispatch GAP |
| Operator account CLI | `corridor_lifeline/pilot_admin.py` | `main`; subcommands `create-tenant`, `create-user`, `reset-password` (alias `change-password`), `disable-user`, `enable-user` | WIRED local CLI |
| Provisioning module | `corridor_lifeline/pilot_tenant_provisioning.py` | `TenantProvisioner.provision`, `TenantProvisioner.disable_tenant`, `TenantProvisioner.enable_tenant`, `main`; subcommands `provision-tenant`, `disable-tenant`, `enable-tenant` | STANDALONE (module CLI; not server/scripts wired) |
| Invitations | `corridor_lifeline/pilot_invitations.py` | `TenantInvitationStore.issue_invitation`, `TenantInvitationStore.verify_invitation`, `TenantInvitationStore.accept_invitation`, `TenantInvitationStore.revoke_invitation`, `TenantInvitationStore.get_invitation`, `TenantInvitationStore.list_invitations` | STANDALONE / GAP |
| Onboarding progress | `corridor_lifeline/pilot_onboarding_progress.py` | `PilotOnboardingProgressStore.create_checklist`, `PilotOnboardingProgressStore.update_step`, `PilotOnboardingProgressStore.get_checklist` | STANDALONE / GAP |
| Pilot data store | `corridor_lifeline/pilot_data.py` | `PilotStore.insert_readings`, `PilotStore.insert_csv_readings`, `PilotStore.list_readings`, `PilotStore.list_sites`, `PilotStore.list_audit`, `PilotStore.delete_site_readings`, `PilotStore.export_readings` | WIRED through server/CLI |
| Ingestion/runway | `corridor_lifeline/fuel_ingestion.py` | `validate_reading`, `parse_csv`, `runway`, `audit_record` | WIRED |
| CLI | `scripts/atlasiq` | `build_parser`, `cmd_health`, `cmd_doctor`, `cmd_login`, `cmd_logout`, `cmd_sites`, `cmd_runway`, `cmd_readings_list`, `cmd_readings_add`, `cmd_import`, `cmd_export`, `cmd_audit` | WIRED local CLI |
| Synthetic demo seed/reset | `scripts/seed_demo_tenant.py` | `synthetic_demo_readings`, `seed_demo_tenant`, `reset_demo_tenant`, `main`; subcommands `seed`, `reset`; option `--password-stdin` | WIRED local CLI only |
| Read-only ops check | `scripts/ops_check.py` | `build_report`, `main`; options `--data-dir`, `--limit` | WIRED local read-only check |
| Loopback load/smoke | `scripts/load_check.py` | `run_load_check`, `main`; options `--concurrency`, `--rounds`, `--timeout` | WIRED local synthetic harness |
| Backup/restore | `corridor_lifeline/pilot_backup.py` | `backup_pilot_data`, `restore_pilot_data`, `main`; subcommands `backup`, `restore`; options `--data-dir`, `--backup-dir`, `--target-dir` | WIRED local CLI; encrypted/offsite GAP |
| SQLite backup primitive | `corridor_lifeline/sqlite_backup.py` | `backup_database`, `restore_database`, `verify_database` | WIRED internal primitive |
| Backup drill | `corridor_lifeline/pilot_backup_drill.py` | `run_backup_restore_drill`, `main` | WIRED disposable synthetic drill |
| Backup verification registry | `corridor_lifeline/pilot_backup_verification.py` | `PilotBackupVerificationStore.register_backup`, `PilotBackupVerificationStore.record_restore_test`, `PilotBackupVerificationStore.check_freshness` | STANDALONE / GAP |
| Support access module | `corridor_lifeline/pilot_support_access.py` | `SupportAccessStore.request_grant`, `SupportAccessStore.approve_grant`, `SupportAccessStore.revoke_grant`, `SupportAccessStore.get_grant`, `SupportAccessStore.list_grants`, `SupportAccessStore.require_active_grant` | STANDALONE / GAP |
| Diagnostics module | `corridor_lifeline/pilot_diagnostics.py` | `build_diagnostics_snapshot`, `redact_diagnostics` | STANDALONE / GAP |
| Draft email only | `corridor_lifeline/alerts.py` | local draft email construction only; **no** SMTP/network sending path | WIRED draft text only; SMTP GAP |
| Related docs | `docs/pilot-onboarding-backend-checklist.md`, `docs/agent-team/founder-gates.md`, `docs/agent-team/fly-pilot-runbook.md`, `docs/agent-team/pilot-incident-rollback-drill.md`, `docs/agent-team/pilot-data-lifecycle-offboarding.md`, `docs/ops-monitoring-runbook.md`, `docs/pilot-deployment-checklist.md`, `deploy/fly/fly.toml`, `deploy/fly/Dockerfile` | evidence context only; older checklist left unchanged; Fly files are templates only | READ-ONLY references |
| Existing focused tests | `tests/test_tenant_auth_registration.py`, `tests/test_pilot_invitations.py`, `tests/test_seed_demo_tenant.py`, `tests/test_pilot_http.py`, `tests/test_atlasiq_cli.py`, `tests/test_pilot_cli_runway_options.py`, `tests/test_pilot_backup_restore_proof.py`, `tests/test_pilot_backup_restore_integrity.py`, `tests/test_pilot_backup_drill.py`, `tests/test_pilot_support_access.py`, `tests/test_pilot_onboarding_progress.py`, `tests/test_pilot_tenant_provisioning.py` | existing synthetic evidence; this lane does not edit or claim a full-suite rerun | REFERENCE |

## 13. Honest limits and handoff

- This file and `tests/test_pilot_onboarding_checklist.py` are the only
  new work artifacts in this lane (plus claim/DONE entries and own TASK-BOARD
  row). Existing route, CLI, module, old checklist, OpenAPI, frontend/UI,
  style and template files were not changed.
- Static evidence pins prove that referenced files, routes, classes, functions
  and CLI commands exist in the tested tree; they do **not** prove a live
  hosted service, real email delivery, browser/UI usability, security
  certification, regulatory/legal compliance, backup restore at production,
  capacity or incident readiness.
- Honest baseline repeated: solo-built prototype, synthetic/local demo only,
  **no customers, no pilots, no revenue**, no invented prices/customers/
  licences/endorsements. **NOT YET READY FOR PILOTS** remains the verdict until
  founder gates in [founder-gates.md](founder-gates.md) are explicitly cleared.
- Hard limits respected: backend/docs only; no frontend/UI/styles/templates;
  no email/buyer contact (outreach PAUSED since 2026-12-21 02:08 AWST); no
  deployment, DNS, secrets, spending, signups, provider calls or package
  installs; secrets never written to code, prompts or logs; synthetic data only.
