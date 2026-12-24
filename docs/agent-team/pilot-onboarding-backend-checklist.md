# Pilot onboarding backend checklist — evidence refresh (A441; A473 merged-reality refresh; A633 current refresh)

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

> **A473 refresh (current merged backend reality):** this existing checklist was refreshed docs-only on 23 December 2026 AWST against the merged backend at A473 claim `6aedf8e0b1c44bedb8bb53db1a6517248bc6666c`, preserving the A441 baseline sections and frozen route-token table below. Read **section 14** for the current capability evidence map and [buyer-packet-readiness.md](buyer-packet-readiness.md) for the machine-readable capability register and one consolidated Jaydeane-only blocker list. Tendai-verified baseline cited honestly: **2266 tests OK, skipped=1 at `d2420f5`** (Tendai re-verifies the merged tree; A473 does not rerun the long full suite and invents no coverage). Every newly wired route/CLI claim is mapped to an existing module/symbol by `tests/test_pilot_onboarding_packet_guard.py`; unwired modules stay marked STANDALONE/GAP. **NOT YET READY FOR PILOTS** remains the verdict.

> **A633 refresh (current operator runbook):** this existing checklist was refreshed docs-only on 24 December 2026 AWST against `origin/main` at A633 claim `dfb19354be6d20e7ef22b17d877466698078db39`, incorporating the A629 closure ML operator CLI (`corridor_lifeline/pilot_closure_admin.py`), the A628 workflow operator CLI (`corridor_lifeline/pilot_workflow_admin.py`) and the A630 closure-to-workflow bridge (`corridor_lifeline/pilot_closure_workflow_bridge.py`). Read **section 16** for the refreshed end-to-end runbook covering tenant/user creation, synthetic corridor/site data and runway, closure ML ingest/predict/audit, workflow cases and human approval, the bridge landing a pending human approval, audit checks, backup/restore pointer, support/rollback and remaining Jaydeane-only gates. The A441 baseline sections and A473 sections 14–15 are retained as historical evidence; the pinned current inventory is 31 implemented/documented operations over 28 OpenAPI paths (29 pilot operations over 26 pilot paths plus 2 public probes). A633 edits only this checklist, its pinning test and its own AGENT-COMMS/TASK-BOARD records; no production module, server, route, OpenAPI, CLI, frontend/UI or sibling lane file was edited. Sibling A632 (row 621, bridge operator CLI) landed on `origin/main` after this audit began (`5ef8688` work, `ef8d528` DONE); it was not part of the A633 audit, is not relied on by this runbook, and A633 claims nothing for it and leaves its files/row untouched. Focused test counts are recorded in AGENT-COMMS DONE; Tendai re-verifies the merged tree and A633 invents no full-suite baseline. **NOT YET READY FOR PILOTS** remains the verdict; live polling requires Jaydeane's explicit say-so, and outreach remains PAUSED since 2026-12-21 02:08 AWST.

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
- **A473 refresh / A466 proof:** `tests/test_pilot_onboarding_e2e.py` proves a synthetic tenant and first admin provisioned through `TenantProvisioner`/`TenantAuthStore` authenticate through the wired pilot login route and reach authenticated pilot routes with cross-tenant denial. No HTTP tenant-creation or self-service signup route exists; `corridor_lifeline/pilot_tenant_provisioning.py` remains a standalone module CLI (CAP-02), and `pilot_admin.py` is the only local operator account CLI (CAP-01).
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

**A473 refresh — password-reset token routes and remaining gaps:** the wired pilot password-reset token routes are the admin-only request/consume routes (canonical paths `api/pilot/password-resets` and `api/pilot/password-resets/consume`, written without the leading api slash to preserve the frozen A441 route-token guard; see the register in buyer-packet-readiness.md), backed by `corridor_lifeline/pilot_password_resets.py` (`PilotPasswordResetRegistry.request_reset`, `consume_reset`, `verify_reset`) through `MiningService.pilot_request_password_reset` and `MiningService.pilot_consume_password_reset` (A444/A448/A466). Request returns a one-time 15-minute token (3 per 15 minutes, 60-second cooldown) to the admin caller; consume marks the token consumed only and does **not** itself change the auth password or revoke sessions. Actual auth password change, invite acceptance and MFA TOTP enrolment/verification remain module APIs (`TenantAuthStore.reset_password`, `PilotInviteRegistry.accept_invite`, `PilotMFATOTPStore`) as proved in `tests/test_pilot_onboarding_e2e.py`; no SMTP or email delivery exists. The five auth routes below remain transport-neutral `AUTH_ROUTES` gaps not served by `mining_server.py` (CAP-07).

## 3. Invite

**Status: WIRED HTTP for admin-only invite management; acceptance/account creation are module APIs; no email delivery or invite CLI (GAP).**

A439 added wired admin-only pilot invite routes served by `corridor_lifeline/mining_server.py` and backed by `corridor_lifeline/pilot_invites.py` (`PilotInviteRegistry`):

- list/create/resend/revoke invite routes (canonical paths recorded in the A473 capability register in buyer-packet-readiness.md; written without the leading api slash here to preserve the frozen A441 route-token guard); own-tenant list supports status/role filters and bounded limit/offset; create returns a one-time token to the caller with only a hash stored; admin role required.
- **Module APIs only (no HTTP route yet):** `PilotInviteRegistry.verify_invite`, `PilotInviteRegistry.accept_invite`, `PilotInviteRegistry.get_invite`, `PilotInviteRegistry.list_events`; invited-account creation/password setup is not an HTTP flow. `tests/test_pilot_onboarding_e2e.py` (A466) proves invite route create/list/resend/revoke plus module accept/verify and cross-tenant denial.
- **No SMTP/email delivery:** nothing in `pilot_invites.py` or `mining_server.py` sends email; there is no CLI invite command in `scripts/atlasiq`. Do not claim an invite email or self-service signup flow.
- **Older standalone module (not wired):** `corridor_lifeline/pilot_invitations.py` provides `TenantInvitationStore` (`issue_invitation`, `verify_invitation`, `accept_invitation`, `revoke_invitation`, `get_invitation`, `list_invitations`), stores only a SHA-256 hash of the high-entropy token in `tenant_invitations` inside private `auth.sqlite3`, returns the one-time token once for the caller to deliver, is single-use on accept and tenant-scoped/idempotent on revoke. It remains standalone with `tests/test_pilot_invitations.py`; no `mining_server.py`, `scripts/atlasiq` or `pilot_admin.py` route/command wires it.
- **Evidence pins:** `corridor_lifeline/pilot_invites.py` (`PilotInviteRegistry`), `corridor_lifeline/mining_server.py` (`MiningService.pilot_create_invite`, `MiningService.pilot_list_invites`, `MiningService.pilot_resend_invite`, `MiningService.pilot_revoke_invite`), `tests/test_pilot_invites.py`, `tests/test_pilot_invite_reset_routes.py`, `tests/test_pilot_onboarding_e2e.py`.
- **GAP (honest):** no invite accept HTTP route, no email invite delivery, no CLI invite management. For a synthetic local account today, use `pilot_admin.py create-user` in section 1. Do not claim an invite email or self-service invite flow.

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

**A473 refresh — routes added after A441 (current 31 implemented/documented operations over 28 OpenAPI paths: 29 pilot operations over 26 pilot paths plus 2 public probes; see section 14 and the buyer-packet-readiness register):** wired member/cookie routes include feedback collection/status/summary (GET/POST feedback, POST feedback/status, GET feedback/summary), corridors/weather/hazards summaries, site-scoped CSV export, bounded readings list, and audit view with optional `integrity=1` verification. Admin-only invite and password-reset routes are in sections 2–3. Feedback writes require cookie + CSRF; no feedback CLI command exists. No file-attachment/document upload or extra ingest source is wired; "upload" still means bounded CSV import or manual reading JSON only (CAP-08, CAP-10, CAP-11).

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

**A473 refresh:** the A467 contract audit counts 31 implemented/documented operations (29 pilot operations over 26 pilot paths + 2 public probes) and **0 P0 contract gaps** (`docs/agent-team/pilot-contract-p0-gaps.md`; do not repeat its OpenAPI file path here because the frozen A441 route-token guard treats it as a route token). Runway remains wired through `MiningService.pilot_runway` and `fuel_ingestion.runway`, with bounded optional parameters parsed by `pilot_options.parse_options_query` and mirrored in `scripts/atlasiq`. Unknown/no-reading sites return a fixed not-found response rather than an invented number; stale/future/below-reserve cases keep honest unknown/degraded semantics; supplier names/prices/costs/lead times/feasibility remain not modelled (`cost/feasibility not modelled — operator to confirm`). A466 proves authenticated runway route access and cross-tenant denial (CAP-09, CAP-17).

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

**A473 refresh / A468 proof:** `tests/test_pilot_backup_restore_proof_a468.py` proves local coherent backup, wipe and restore across shared private `auth.sqlite3`/`pilot.sqlite3` stores for two synthetic tenants with row counts, checksums and restored tenant isolation, composing `corridor_lifeline/pilot_backup.py`, `corridor_lifeline/sqlite_backup.py` and `corridor_lifeline/pilot_backup_drill.py`. It remains local and unencrypted (`encrypted: false`); there is no encrypted offsite destination, key custody, scheduling, retention expiry, production restore rehearsal or hosted restore (CAP-13).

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

**A473 refresh:** the operator support surface remains read-only local checks plus local account CLI only. `corridor_lifeline/pilot_deploy_smoke.py` (`run_smoke_checks`, A465) checks expected post-deployment behavior through an injected fetcher only (no network, credentials, deployment or logging of raw responses); `corridor_lifeline/pilot_deploy_preflight.py` (`run_deploy_preflight`, `founder_gate_items`, A452) checks env-var names/presence, data-dir writability and read-only SQLite only. Both are standalone and not wired into the server or CLI. `corridor_lifeline/pilot_support_tickets.py`, `corridor_lifeline/pilot_support_sla.py`, `corridor_lifeline/pilot_mfa_totp.py`, `corridor_lifeline/pilot_privacy_evidence.py`, `corridor_lifeline/pilot_success_metrics.py`, `corridor_lifeline/pilot_onboarding_progress.py`, `corridor_lifeline/pilot_diagnostics.py` and `corridor_lifeline/pilot_support_access.py` remain standalone tested modules with no HTTP/CLI wiring (CAP-15, CAP-16). No monitoring/alerting/pager/status page/support contact, tenant-wide deletion/erasure, production restart/rollback or deployment is performed or verified.

## 9. Founder gates — Jaydeane-only (Fly token / DNS / SMTP secrets / pricing / Codex frontend)

All gates below are **Jaydeane-only** and remain open/unexecuted by agents. This checklist does not clear, waive or perform any of them. **A473 refresh: this table is the single Jaydeane-only blocker list for this checklist and the buyer-packet readiness evidence.**

| Gate | Current honest status | Jaydeane-only action / evidence |
| --- | --- | --- |
| **Fly token secure-entry / Fly.io deployment** | Fly setup path was approved 21 Dec 2026 morning per gate evidence, but production deployment is **NOT EXECUTED or verified by agents**; live `ATLASIQ_PILOT_ONLY=true`, host config, persistent volume, rollback revision and Fly token secure-entry are unverified. `deploy/fly/fly.toml` and `deploy/fly/Dockerfile` are preparation templates only; `corridor_lifeline/pilot_deploy_preflight.py` (env-name presence/local readiness only) and `corridor_lifeline/pilot_deploy_smoke.py` (injected fetcher only) are standalone and do not deploy or read secrets. | Enter the Fly token securely and decide/execute any production deployment directly; see [founder-gates.md](founder-gates.md) and [fly-pilot-runbook.md](fly-pilot-runbook.md). |
| **DNS / TLS / public HTTPS origin** | Current live DNS/TLS state is unknown/unverified; no DNS or certificate change/probe was made by agents; custom hostname and mail DNS records must be preserved. | Own the registrar/DNS/web-host account and approve exact TLS/DNS records or accepted provider origin. |
| **SMTP / email sending secrets** | No SMTP client or outbound email sender exists in the runtime; `MailSender` in `corridor_lifeline/tenant_auth.py` is a caller-supplied interface only, and `corridor_lifeline/alerts.py` only constructs local draft email bytes. `SMTP_*` names in [fly-pilot-runbook.md](fly-pilot-runbook.md) are reserved, inactive secret names; buyer outreach is PAUSED since 2026-12-21 02:08 AWST. | Do not send real email or contact buyers. Only Jaydeane may approve a mail provider/domain/SMTP credentials and any future sending feature. |
| **Pricing / commercial terms** | Proposal only — no approved price, offer, discount, licence, contract or terms; no customers/pilots/revenue exist. Do not invent prices, customers, licences or endorsements. | Jaydeane alone decides and records final pricing and commercial terms. |
| **Codex frontend / final UI acceptance** | No completed Codex frontend deliverable or UI acceptance exists on `origin/main`; frontend/UI/styles/templates are parked for Codex and untouched by this backend/docs lane. Existing bounded portal remains unverified for Safari/WebKit, accessibility/axe checks and the separate Codex review/acceptance. | Jaydeane commissions/reviews Codex frontend work or explicitly records acceptance of the bounded existing portal with its limits. |
| **Buyer outreach approval (G01)** | **HARD PAUSED — NOT APPROVED — NOT SENT** since Jaydeane 2026-12-21 02:08 AWST; 0 candidate rows populated from repo evidence; no buyer contact or email is authorised. | Jaydeane must give written direction to resume and approve the exact list/drafts/channel before any contact. |

Other open gates (host secrets/env G04, legal/privacy G06, backup offsite/keys G09, monitoring G10, AI spending G11, retention/offboarding G12, support contact G13, hosting budget/capacity G14, qualified pilot data permission G15, final security acceptance G16) remain listed in [founder-gates.md](founder-gates.md) and are not cleared here. Frontend/UI/styles/templates and UI acceptance are parked for Codex and untouched by this backend/docs lane.

## 10. Gaps that are not capabilities

| ID | Gap | Current truth |
| --- | --- | --- |
| GAP-1 | Self-service registration / email verification / reset over HTTP and SMTP | `tenant_auth.py` has transport-neutral dispatch + `MailSender` interface only; not served by `mining_server.py`; no SMTP transport; no real email sending. |
| GAP-2 | Invite acceptance/account-creation HTTP, email delivery and CLI invite commands | Admin-only invite list/create/resend/revoke and password-reset token request/consume routes are wired (A439/A444); acceptance, auth password change and MFA remain module APIs; older `pilot_invitations.py` is standalone; no SMTP/email sending or CLI invite commands. |
| GAP-3 | Remote demo seed/reset route | `scripts/seed_demo_tenant.py` is local CLI only; synthetic demo tenant only; not real cleanup/offboarding. |
| GAP-4 | Encrypted/offsite/scheduled backup, key custody, production restore | `pilot_backup.py` is local coherent `encrypted:false` helper; `pilot_backup_drill.py` is disposable synthetic proof; no offsite/encryption/retention/production restore. |
| GAP-5 | Support access grants, diagnostics snapshot, onboarding progress, tickets/SLA, MFA, privacy evidence and success metrics wiring | Standalone modules `pilot_support_access.py`, `pilot_diagnostics.py`, `pilot_onboarding_progress.py`, `pilot_support_tickets.py`, `pilot_support_sla.py`, `pilot_mfa_totp.py`, `pilot_privacy_evidence.py`, `pilot_success_metrics.py`, `pilot_deploy_preflight.py`, `pilot_deploy_smoke.py` exist with tests but no HTTP/CLI wiring; no monitoring/pager/support contact. |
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

## 14. A473 refreshed merged backend reality — capability evidence map

**Status: NOT YET READY FOR PILOTS.** This section refreshes the A441 baseline against the merged backend at A473 claim `6aedf8e0b1c44bedb8bb53db1a6517248bc6666c` (A466 onboarding e2e, A467 contract P0 audit, A468 backup/restore proof, A465 deployment smoke checker, A452 preflight). Tendai-verified baseline cited honestly: **2266 tests OK, skipped=1 at `d2420f5`** (Tendai re-verifies the merged tree; A473 does not rerun the long full suite; its focused guard test count is recorded in AGENT-COMMS DONE). No production module, server route, OpenAPI, CLI, frontend/UI/style/template or sibling lane file was edited by A473.

**Route notation:** canonical server paths added after A441 are written in this file without the leading api slash (for example `api/pilot/invites`) so the frozen A441 route-token table and guard in `tests/test_pilot_onboarding_checklist.py` remain valid. The canonical slash-prefixed route paths, machine-readable capability register and A467 inventory live in [buyer-packet-readiness.md](buyer-packet-readiness.md) and [pilot-contract-p0-gaps.md](pilot-contract-p0-gaps.md); `tests/test_pilot_onboarding_packet_guard.py` recomputes every wired route against `corridor_lifeline/mining_server.py` and the OpenAPI document.

| Capability ID | Onboarding / support area | Honest status | What is true today and where it maps |
| --- | --- | --- | --- |
| `CAP-01` | Create tenant / local accounts | `WIRED_CLI` | `corridor_lifeline/pilot_admin.py` (`main`; `create-tenant`, `create-user`, `reset-password`/`change-password`, `disable-user`, `enable-user`) backed by `TenantAuthStore` in `corridor_lifeline/tenant_auth.py`; no HTTP tenant-creation route. |
| `CAP-02` | Tenant provisioning module CLI | `STANDALONE` | `corridor_lifeline/pilot_tenant_provisioning.py` (`TenantProvisioner.provision`, `disable_tenant`, `enable_tenant`, `main`; `--dry-run`) is module CLI only, not server/scripts wired. |
| `CAP-03` | Pilot login / session / logout / CSRF | `WIRED_HTTP` | `corridor_lifeline/mining_server.py` (`MiningService.pilot_login`, `pilot_logout`, `pilot_principal`, `Handler._handle_get`) and `corridor_lifeline/tenant_auth.py`; A466 proves provisioned admin login and authenticated route access. |
| `CAP-04` | Invite management | `WIRED_HTTP` | Admin-only list/create/resend/revoke invite routes via `MiningService.pilot_list_invites`, `pilot_create_invite`, `pilot_resend_invite`, `pilot_revoke_invite` and `corridor_lifeline/pilot_invites.py` (`PilotInviteRegistry`); accept/verify are module APIs; no email delivery or CLI invite command. |
| `CAP-05` | Password-reset tokens | `WIRED_HTTP` | Admin-only request/consume token routes via `MiningService.pilot_request_password_reset`, `pilot_consume_password_reset` and `corridor_lifeline/pilot_password_resets.py` (`PilotPasswordResetRegistry`); consume does not change the auth password or revoke sessions; no email delivery. |
| `CAP-06` | MFA TOTP store | `STANDALONE` | `corridor_lifeline/pilot_mfa_totp.py` (`PilotMFATOTPStore.enrol`, `confirm_enrolment`, `verify_totp`, `verify_recovery_code`, `disable_enrolment`) is module API only; TOTP secret stored in private SQLite and returned once; no MFA HTTP route. |
| `CAP-07` | Transport-neutral auth routes / SMTP | `GAP` | Five auth paths in `corridor_lifeline/tenant_auth.py` (`AUTH_ROUTES`, `dispatch_auth_route`, `MailSender.send_code`, `TenantAuthStore.register_tenant`, `verify_email_code`, `resend_email_confirmation`, `request_password_reset_code`, `confirm_password_reset_code`) are not served by `mining_server.py`; no SMTP client or outbound sender exists. |
| `CAP-08` | Load / import / export / delete site readings | `WIRED_HTTP` | Manual add, atomic CSV import, bounded list/get, all-tenant and site CSV export, sites list and destructive per-site readings delete via `MiningService.pilot_add_reading`, `pilot_import_csv`, `pilot_list_readings`, `pilot_get_reading`, `pilot_export`, `pilot_delete_site_readings`, `pilot_list_sites`; `PilotStore` and `fuel_ingestion.validate_reading`/`parse_csv`; CLI `readings add/list`, `import`, `export`, `sites` with `--json`/`--dry-run`; no file attachment upload. |
| `CAP-09` | Verify runway + options | `WIRED_HTTP` | `MiningService.pilot_runway`, `fuel_ingestion.runway`, `pilot_options.parse_options_query`; CLI `runway` with bounded option flags; unknown site returns fixed not-found; no supplier names/prices/lead times/feasibility modelled. |
| `CAP-10` | Corridors / weather / hazards / summaries / audit | `WIRED_HTTP` | `MiningService.pilot_corridor_summary`, `pilot_weather_summary`, `pilot_hazard_summary`, `pilot_agent_summary`, `pilot_operator_summary`, `pilot_audit`, `pilot_audit_integrity`; CLI `audit`, `agent-summary`, `operator-summary`; audit is a local hash chain, not WORM; optional integrity query parameter is a documented P2 OpenAPI parameter-list gap. |
| `CAP-11` | Feedback collection | `WIRED_HTTP` | `MiningService.pilot_add_feedback`, `pilot_list_feedback`, `pilot_update_feedback_status`, `pilot_feedback_summary` and `feedback_loop.FEEDBACK_STATUSES`/`FEEDBACK_CATEGORIES`; cookie GET, cookie+CSRF writes; no CLI feedback command. |
| `CAP-12` | Synthetic demo seed / reset | `WIRED_CLI` | `scripts/seed_demo_tenant.py` (`synthetic_demo_readings`, `seed_demo_tenant`, `reset_demo_tenant`, `main`; `seed`, `reset`, `--password-stdin`) local synthetic tenant only; no HTTP route or real cleanup/offboarding. |
| `CAP-13` | Backup / restore | `WIRED_CLI` | `corridor_lifeline/pilot_backup.py` (`backup_pilot_data`, `restore_pilot_data`, `main`; `backup`, `restore`), `corridor_lifeline/sqlite_backup.py`, `corridor_lifeline/pilot_backup_drill.py` (`run_backup_restore_drill`), A468 merged-tree proof `tests/test_pilot_backup_restore_proof_a468.py`; local/unencrypted only, offsite/scheduled/key-custody/production restore remain GAP. |
| `CAP-14` | Read-only ops + local load harness | `WIRED_CLI` | `scripts/ops_check.py` (`build_report`, `main`; `--data-dir`, `--limit`) and `scripts/load_check.py` (`run_load_check`, `main`; `--concurrency`, `--rounds`, `--timeout`) local/loopback only. |
| `CAP-15` | Support / diagnostics / progress / tickets / SLA / privacy / metrics | `STANDALONE` | `pilot_support_access.py`, `pilot_diagnostics.py`, `pilot_onboarding_progress.py`, `pilot_support_tickets.py`, `pilot_support_sla.py`, `pilot_privacy_evidence.py`, `pilot_success_metrics.py` exist and are tested, but have no HTTP/CLI wiring in this tree. |
| `CAP-16` | Deployment preflight + smoke checker | `STANDALONE` | `corridor_lifeline/pilot_deploy_preflight.py` (`run_deploy_preflight`, `founder_gate_items`) checks env names/data-dir/read-only readiness; `corridor_lifeline/pilot_deploy_smoke.py` (`run_smoke_checks`) uses an injected fetcher only; neither deploys or calls network. |
| `CAP-17` | API contract audit evidence | `EVIDENCE` | `docs/agent-team/pilot-contract-p0-gaps.md` and `tests/test_pilot_contract_p0_gaps.py` record 31 implemented/documented operations and 0 P0 contract gaps at the audit snapshot, with P2 observations only; no production edit by A473. |
| `CAP-18` | Buyer packet preparation | `PREPARATION_ONLY` | `docs/agent-team/buyer-top20-approval-packet.md`, `docs/agent-team/buyer-top20-readiness.md`, `docs/agent-team/founder-gates.md`: 0 candidate rows from repo evidence, not approved, not sent, outreach hard paused; not a backend capability. |
| `CAP-19` | Public health / ready probes | `WIRED_HTTP` | `corridor_lifeline/mining_server.py` (`Handler._handle_get`) serves liveness and readiness probes; Host-validated, no auth; readiness reports local store state only, not hosted capacity. |

The machine-readable `A473-CAPABILITY-EVIDENCE` block in `docs/agent-team/buyer-packet-readiness.md` carries exact routes, files, symbols, CLI tokens and tests for every row above. `tests/test_pilot_onboarding_packet_guard.py` verifies every registered file, symbol, CLI token, route and honesty phrase.

## 15. A473 refreshed limits and handoff

- **Scope:** docs-only refresh of `docs/agent-team/pilot-onboarding-backend-checklist.md`, `docs/agent-team/buyer-packet-readiness.md` and a dated refresh note in `docs/agent-team/buyer-top20-approval-packet.md`, plus new `tests/test_pilot_onboarding_packet_guard.py` and required AGENT-COMMS/TASK-BOARD records. Existing production modules, `mining_server.py`, OpenAPI, scripts, frontend/UI/styles/templates and sibling lane files/rows were not edited by A473.
- **What the guard proves:** static repository evidence only — every registered capability file/symbol/CLI token/test exists, every `WIRED_HTTP` route appears in both `corridor_lifeline/mining_server.py` and the OpenAPI operation inventory, the 29 registered wired routes equal the 29 OpenAPI operations, the five auth routes exist only in `AUTH_ROUTES` and not served by the server, and honest framing (`NOT YET READY FOR PILOTS`, synthetic-only, pause timestamp, no buyer rows) is retained.
- **What it does not prove:** hosted deployment, TLS/DNS, real email/SMTP, real customer data, legal/privacy compliance, security certification, production backup/restore, capacity or pilot success. No buyer contact/email/sending, deployment, DNS, secrets, spending, signups, provider calls or package installs were performed; secrets never appear in code, prompts or logs; synthetic/local data only; no invented customers, licences or prices. **NOT YET READY FOR PILOTS** retained; all Jaydeane-only blockers remain open in section 9 and `docs/agent-team/founder-gates.md`.

## 16. A633 refreshed current operator runbook (24 December 2026 AWST)

**Status: NOT YET READY FOR PILOTS.** This section refreshes the operator-facing backend runbook against `origin/main` at A633 claim `dfb19354be6d20e7ef22b17d877466698078db39` for the A629 closure ML CLI, A628/A634 workflow admin CLI and A630 closure-to-workflow bridge (A636 refreshed section 16.4 for the A634 CLI additions). All commands below are **existing local/synthetic commands only**: use disposable `.invalid` synthetic identities and a private synthetic data directory outside the repository. No live polling, scheduler, network fetch, provider/LLM call, email sending, deployment, DNS, secret entry, spending or signup is implemented or authorised by this runbook. **NOT YET READY FOR PILOTS** remains the verdict.

**Current route/operation inventory (read-only context):** 31 implemented/documented operations over 28 OpenAPI paths (29 pilot operations over 26 pilot paths plus 2 public probes), matching section 14 and `tests/test_pilot_onboarding_packet_guard.py`. The frozen A441 route-token table in section 11 is preserved unchanged; new operational commands below are CLI/module commands, not new HTTP routes.

### 16.1 Create tenant and synthetic user

Run from the repository root with the project Python. Passwords are entered only at a hidden prompt and are never passed as arguments or printed.

```bash
python -m corridor_lifeline.pilot_admin --data-dir "$SYNTHETIC_DATA_DIR" \
  create-tenant --name "Synthetic Operator A"
python -m corridor_lifeline.pilot_admin --data-dir "$SYNTHETIC_DATA_DIR" \
  create-user --tenant-id "ten_<synthetic>" \
  --email "synthetic-pilot@example.invalid" --role admin
python scripts/ops_check.py --data-dir "$SYNTHETIC_DATA_DIR" --limit 5
```

- **Expected:** create-tenant prints a synthetic `ten_` id; create-user prompts twice for a synthetic password (12 characters minimum), stores only a PBKDF2 hash and prints a synthetic `usr_` id. Record the returned tenant id for the workflow commands below. `ops_check.py` is read-only (no network, no writes).
- **Evidence pins:** `corridor_lifeline/pilot_admin.py` (`main`; `create-tenant`, `create-user`, `reset-password`/`change-password`, `disable-user`, `enable-user`), `corridor_lifeline/tenant_auth.py` (`TenantAuthStore.create_tenant`, `TenantAuthStore.create_user`), `scripts/ops_check.py` (`build_report`, `main`), `tests/test_pilot_tenant_provisioning.py`.
- **GAP:** no HTTP tenant-creation or self-service signup route exists in this tree; `corridor_lifeline/pilot_tenant_provisioning.py` remains a standalone module CLI (CAP-02).

### 16.2 Load synthetic corridor/site data and verify runway output

Start a disposable loopback pilot-only server in a separate terminal with synthetic data only (no host secrets or public origin):

```bash
ATLASIQ_PILOT_ONLY=true ATLASIQ_DATA_DIR="$SYNTHETIC_DATA_DIR" \
  python -m corridor_lifeline.mining_server --host 127.0.0.1 --port 58107
```

Then, from another terminal, sign in with the synthetic account and add/verify one synthetic site reading (the site id is the synthetic corridor/site label):

```bash
export BASE="http://127.0.0.1:58107"
mkdir -p "$SYNTHETIC_CLI_DIR" && chmod 700 "$SYNTHETIC_CLI_DIR"
ATLASIQ_URL="$BASE" ATLASIQ_SESSION_FILE="$SYNTHETIC_CLI_DIR/session.json" \
  scripts/atlasiq login --email "synthetic-pilot@example.invalid" \
  --password-stdin --json
ATLASIQ_URL="$BASE" ATLASIQ_SESSION_FILE="$SYNTHETIC_CLI_DIR/session.json" \
  scripts/atlasiq readings add --site-id synthetic-site-a \
  --measured-at "2026-12-24T06:00:00+08:00" --tank-capacity-l 500000 \
  --fuel-level-l 185000 --burn-lph 4200 --reserve-l 50000 --json
ATLASIQ_URL="$BASE" ATLASIQ_SESSION_FILE="$SYNTHETIC_CLI_DIR/session.json" \
  scripts/atlasiq runway synthetic-site-a --json
```

- **Expected:** the synthetic reading is stored for the synthetic tenant and `runway synthetic-site-a --json` returns the deterministic headline/options arithmetic derived from that stored reading. Runway is explicitly **not** remaining fuel time now, not a prediction, guarantee or operational instruction. Unknown/no-reading sites return a generic not-found error rather than an invented number; stale/future/below-reserve cases keep honest unknown/degraded semantics. Supplier names, prices, costs, lead times and feasibility are not modelled (`cost/feasibility not modelled — operator to confirm`).
- **Evidence pins:** `scripts/atlasiq` (`build_parser`, `cmd_login`, `cmd_readings_add`, `cmd_runway`, `cmd_sites`, `cmd_readings_list`, `cmd_audit`), `corridor_lifeline/mining_server.py` (`MiningService.pilot_add_reading`, `MiningService.pilot_runway`), `corridor_lifeline/fuel_ingestion.py` (`validate_reading`, `runway`), `corridor_lifeline/pilot_data.py` (`PilotStore.insert_readings`, `PilotStore.list_sites`), `tests/test_pilot_cli_runway_options.py`, `tests/test_pilot_http.py`.
- **Optional synthetic demo seed:** `scripts/seed_demo_tenant.py --data-dir "$SYNTHETIC_DATA_DIR" seed --password-stdin` creates only the clearly labelled synthetic demo tenant/sites; section 6 has the exact seed/reset commands and limits. Corridor labels for closure data (`road`/`segment`) are supplied only in a local synthetic snapshot file below.

### 16.3 Closure ML CLI — ingest, predict and audit (A629)

The A629 operator CLI is `corridor_lifeline/pilot_closure_admin.py`. It reads a **local synthetic snapshot JSON file** captured elsewhere; it has no live polling, no scheduler, no network and no provider call. Write a synthetic snapshot outside the repository:

```json
[
  {
    "external_id": "synthetic-a633-001",
    "road": "Synthetic A633 Highway",
    "segment": "Synthetic Alpha Segment",
    "cause": "Cyclone flooding",
    "restriction_type": "Closed",
    "source_url": "https://synthetic.invalid/a633/alpha"
  }
]
```

Then run the real CLI commands (all emit one JSON object on stdout; fixed secret-free JSON errors go to stderr with exit 2 for arguments/input and exit 1 for operation failure):

```bash
python -m corridor_lifeline.pilot_closure_admin ingest \
  --db "$SYNTHETIC_CLOSURE_DB" --source "synthetic-a633-feed" \
  --observed-at "2026-12-24T06:00:00+08:00" \
  --snapshot "$SYNTHETIC_SNAPSHOT_JSON"
python -m corridor_lifeline.pilot_closure_admin list-open \
  --db "$SYNTHETIC_CLOSURE_DB" --source "synthetic-a633-feed"
python -m corridor_lifeline.pilot_closure_admin predict \
  --cause "Cyclone flooding" --elapsed-days 1 --runway-hours 48
python -m corridor_lifeline.pilot_closure_admin record-prediction \
  --db "$SYNTHETIC_CLOSURE_DB" --event-id "<opened_event_id>" \
  --issued-at "2026-12-24T06:00:00+08:00" --runway-hours 48
python -m corridor_lifeline.pilot_closure_admin calibration \
  --db "$SYNTHETIC_CLOSURE_DB"
```

- **Expected:** `ingest` reports `status: ok`, `record_count`, `opened`/`updated`/`reopened` event ids and `duplicate_snapshot`; re-ingesting the same snapshot is idempotent. A missing row on a later snapshot from the same source is archived as reopened, not silently ignored. Use the actual opened event id printed by `ingest` (or listed by `list-open`) in place of `<opened_event_id>`.
- **Honest labels:** `predict` and `calibration` always carry `label: "early_estimate_not_calibrated"` and `calibrated: false`, plus `sample_size`. These are **early estimates from a small seed sample, not calibrated reopening predictions or accuracy claims**; `record-prediction` builds the local audit loop so later reopenings can be scored, and calibration remains `calibrated: false`.
- **Evidence pins:** `corridor_lifeline/pilot_closure_admin.py` (`main`, `cmd_ingest`, `cmd_list_open`, `cmd_predict`, `cmd_record_prediction`, `cmd_calibration`), `corridor_lifeline/closure_ml.py` (`ClosureDurationPredictor`, `ClosureLogger`, `EARLY_ESTIMATE_LABEL`, `GROUPS`), `tests/test_pilot_closure_admin.py`.
- **Limits / GAP:** local JSON + private SQLite only; no live feed polling, auto-refresh, scheduler, hosted job or calibrated duration guarantee. Live polling requires Jaydeane's explicit say-so.

### 16.4 Workflow operator CLI — cases, human approval, dry-run outbox (A628; A634 CLI completeness)

`corridor_lifeline/pilot_workflow_admin.py` is the local A628/A634 operator CLI. Every command requires `--db` (operator-supplied private workflow SQLite path) and `--tenant`/`--tenant-id`; it is a local operator CLI over that private SQLite database only. On success it emits one JSON line with `ok`, `command`, `synthetic_only: true`, `not_yet_ready_for_pilots: true`, `tenant_id`, `external_calls: 0`, `network_used: false`, `sending_performed: false` and `result`; fixed secret-free JSON errors go to stderr with exit 2. It never calls the network, sends a message or email, dispatches a truck, lodges a permit or pays anyone. No auth layer, HTTP server/route, scheduler or live polling exists here.

```bash
python -m corridor_lifeline.pilot_workflow_admin list-cases \
  --db "$SYNTHETIC_WORKFLOW_DB" --tenant "$SYNTHETIC_TENANT_ID" --limit 50
python -m corridor_lifeline.pilot_workflow_admin show-timeline \
  --db "$SYNTHETIC_WORKFLOW_DB" --tenant "$SYNTHETIC_TENANT_ID" \
  --case-id "$SYNTHETIC_CASE_ID"
python -m corridor_lifeline.pilot_workflow_admin list-pending-approvals \
  --db "$SYNTHETIC_WORKFLOW_DB" --tenant "$SYNTHETIC_TENANT_ID" \
  --gate dispatch
python -m corridor_lifeline.pilot_workflow_admin list-packs \
  --db "$SYNTHETIC_WORKFLOW_DB" --tenant "$SYNTHETIC_TENANT_ID"
python -m corridor_lifeline.pilot_workflow_admin open-case \
  --db "$SYNTHETIC_WORKFLOW_DB" --tenant "$SYNTHETIC_TENANT_ID" \
  --site-id "synthetic-site-a636" --site-label "Synthetic Site A636" \
  --corridor-label "Synthetic Corridor A636" --actor "operator-synthetic-1" \
  --signal-ref "synthetic-signal-a636" \
  --signal-fingerprint "synthetic-fingerprint-a636" --severity high \
  --signal-observed-at "2026-12-24T06:00:00+08:00" \
  --reading-at "2026-12-24T06:00:00+08:00"
python -m corridor_lifeline.pilot_workflow_admin grant-approver \
  --db "$SYNTHETIC_WORKFLOW_DB" --tenant "$SYNTHETIC_TENANT_ID" \
  --user-id "approver-synthetic-1" --gate dispatch \
  --actor "admin-synthetic-1" --limit-cents 500000 --active true
python -m corridor_lifeline.pilot_workflow_admin request-approval \
  --db "$SYNTHETIC_WORKFLOW_DB" --tenant "$SYNTHETIC_TENANT_ID" \
  --case-id "$SYNTHETIC_CASE_ID" --gate dispatch \
  --requested-by "operator-synthetic-1" --amount-cents 500000 \
  --currency AUD --payload '{"move_id":"synthetic-a636-move"}' \
  --approver "approver-synthetic-1"
python -m corridor_lifeline.pilot_workflow_admin approve \
  --db "$SYNTHETIC_WORKFLOW_DB" --tenant "$SYNTHETIC_TENANT_ID" \
  --approval-id "$SYNTHETIC_APPROVAL_ID" \
  --approver "approver-synthetic-1" --reason "synthetic tabletop approval"
python -m corridor_lifeline.pilot_workflow_admin reject \
  --db "$SYNTHETIC_WORKFLOW_DB" --tenant "$SYNTHETIC_TENANT_ID" \
  --approval-id "$SYNTHETIC_APPROVAL_ID" \
  --approver "approver-synthetic-1" --reason "synthetic rehearsal rejection"
python -m corridor_lifeline.pilot_workflow_admin snooze \
  --db "$SYNTHETIC_WORKFLOW_DB" --tenant "$SYNTHETIC_TENANT_ID" \
  --approval-id "$SYNTHETIC_APPROVAL_ID" --approver "approver-synthetic-1"
python -m corridor_lifeline.pilot_workflow_admin list-outbox \
  --db "$SYNTHETIC_WORKFLOW_DB" --tenant "$SYNTHETIC_TENANT_ID" \
  --actor "viewer-synthetic-1"
```

- **What the CLI does:** list own-tenant cases (`--status`, `--site-id`, `--limit`, `--offset`; alias `list`), show one case timeline (`--case-id`, `--kind`, paging; alias `show`), list pending approvals (aliases include `list-approvals`, `pending-approvals`, `approvals`; `--case-id`, `--gate`, `--awaiting-user`/`--awaiting-user-id`, paging), list permit packs read-only (`--status`, `--case-id`, paging), approve/reject/snooze a pending approval through the workflow engine, and list the fake chaser outbox as a dry run (`dry_run: true`; sends nothing). A634 adds three engine-backed commands over existing `PilotWorkflowStore` public methods only: `open-case` (required `--site-id`, `--site-label`, `--corridor-label`, `--actor`; optional `--signal-ref`, `--signal-fingerprint`, `--severity` default `medium`, `--signal-observed-at`, `--reading-at`, `--case-id`, `--at`; returns `case` plus `created`, and repeats with the same active tenant/site/fingerprint are idempotent with `created: false`), `grant-approver` (required `--user-id` with aliases `--user`/`--approver`/`--approver-id`/`--approver-user-id`, `--gate`, `--actor`; optional `--limit-cents`, `--escalation-order` default `0`, explicit `--active` default `true` or `--revoke` which records `active: false`, `--at`; records a tenant-scoped `can_approve_<gate>` grant/revoke only), and `request-approval` (required `--case-id`, `--gate`, `--requested-by`; optional `--amount-cents` — required by the engine for `spend` approvals — `--currency` default `AUD`, `--payload`/`--payload-json` carrying a JSON object string, `--approver`/`--approver-id`/`--approver-user-id`, `--expires-in-minutes`, `--approval-id`, `--at`; creates at most one pending human approval for the tenant-scoped active case and never auto-approves). Subcommands come first; each subcommand takes `--db` and `--tenant` plus its own flags (`--limit`, `--offset`, `--case-id`, `--kind`, `--status`, `--site-id`, `--gate`, `--approval-id`, `--approver`, `--reason`, `--stale-override-reason`, `--actor`). Aliases `list`, `show`, `list-approvals`, `pending-approvals`, `approvals`, `list-chaser-outbox`, `outbox` and `chaser-outbox` exist.
- **Human-approval gates and tenant scoping:** approve/reject/snooze require an explicit `--approver`/`--approver-id` (omitting it is an argument error); reject requires `--reason`. The engine requires an active `can_approve_<gate>` grant for that exact actor and gate, enforces approver assignment, limits, separation of duties for spend, payload binding, legality and stale-field checks, and never auto-approves on timeout/expiry/snooze. `grant-approver` records a human operator's grant/revoke action with explicit `--actor`; it never approves any pending request or bypasses grants, limits, separation of duties, legality or staleness checks. `request-approval` creates a pending request only; it never auto-approves, even when a grant exists. Only an explicit human `approve` records an approval; a pending request is not an approval. Every query and action is tenant-scoped by the required `--tenant`: a foreign tenant cannot list or show another tenant's case, request or decide another tenant's approval, or reuse that tenant's grants. `--stale-override-reason` is only an explicit recorded override and is never a default; do not use it to bypass fresh synthetic timestamps. The fixed timestamps in the example above are illustrative: use fresh synthetic `--signal-observed-at`/`--reading-at`/`--at` values so the engine's staleness checks pass for a runnable flow. Human approval authorises/records a decision only.
- **Errors and safety:** malformed or unknown ids, invalid gates, malformed or non-object `--payload` JSON, argument errors and secret-like labels/payloads/users return fixed secret-free JSON errors on stderr with exit 2 (`invalid_arguments`, `validation_error`, `not_found`, `secret_rejected`, `forbidden` and other fixed engine codes) without echoing raw arguments, paths or secrets and without DB mutation on rejected input. The CLI is for local synthetic use only; it has no auth, HTTP server, scheduler or live polling, and no network, email/SMS sending, dispatch, permit lodgement or payment. **NOT YET READY FOR PILOTS.**
- **Case creation, grants and bridge references:** `open-case`, `request-approval` and `grant-approver` now exist as CLI subcommands backed by the existing `PilotWorkflowStore.open_case`, `PilotWorkflowStore.request_approval` and `PilotWorkflowStore.grant_approver` public methods. Permit-pack creation (`create-pack`) remains a module API (`PilotWorkflowPackStore.create_permit_pack`), not a CLI command; `list-packs` is read-only. The A630 closure-to-workflow bridge in section 16.5 remains a module API (no CLI): it uses `PilotWorkflowStore.open_case`, `PilotWorkflowStore.record_brief` and `PilotWorkflowStore.request_approval`, leaves exactly one pending human approval, and that approval can be decided with the CLI above (or a case/grant can be created directly with the new CLI commands). There is no live dispatch, email/SMS sending, payment or scheduler.
- **Evidence pins:** `corridor_lifeline/pilot_workflow_admin.py` (`main`, `_build_parser`), `corridor_lifeline/pilot_workflow.py` (`PilotWorkflowStore`, `PilotWorkflowStore.open_case`, `PilotWorkflowStore.record_brief`, `PilotWorkflowStore.request_approval`, `PilotWorkflowStore.grant_approver`, `PilotWorkflowStore.approve`, `PilotWorkflowStore.reject`, `PilotWorkflowStore.snooze_approval`, `PilotWorkflowStore.list_cases`, `PilotWorkflowStore.list_approvals`, `PilotWorkflowStore.list_timeline`), `tests/test_pilot_workflow_admin.py`.

### 16.5 Closure-to-workflow bridge — lands a pending human approval (A630)

`corridor_lifeline/pilot_closure_workflow_bridge.py` is a **module API only** (no CLI, no HTTP route, no server wiring, no live polling). It takes one open/reopened synthetic closure record plus one `closure_ml` prediction and creates/updates one tenant workflow case through public `PilotWorkflowStore` methods, records the brief and requests exactly one pending human approval. It requires the prediction to carry `label: "early_estimate_not_calibrated"` and `calibrated: false`. It **never auto-approves**, even when approver grants exist, and returns `auto_approval: false`, `human_approval_required: true`, `external_calls: 0` and `not_yet_ready_for_pilots: true`. Re-running while the case is active is idempotent while the closure is active; a reopened closure creates a new case with a reopened fingerprint and leaves the prior case untouched (`REOPENED_CLOSURE_POLICY`). A pending approval can then be decided with the A628/A634 CLI in section 16.4.

```python
import os
from datetime import datetime, timezone
from corridor_lifeline.closure_ml import ClosureDurationPredictor
from corridor_lifeline.pilot_closure_workflow_bridge import ClosureWorkflowBridge
from corridor_lifeline.pilot_workflow import PilotWorkflowStore

tenant = os.environ["SYNTHETIC_TENANT_ID"]
workflow_db = os.environ["SYNTHETIC_WORKFLOW_DB"]
now = datetime.now(timezone.utc).isoformat()
closure = {
    "id": "synthetic-a633-closure-001",
    "status": "open",
    "road": "Synthetic A633 Highway",
    "segment": "Synthetic Alpha Segment",
    "cause": "Cyclone flooding",
    "restriction_type": "Closed",
    "source": "synthetic-a633-feed",
    "first_seen_closed_at": now,
    "last_seen_closed_at": now,
}
prediction = ClosureDurationPredictor().predict(
    "flood_cyclone", elapsed_days=1.0, runway_hours=48.0)
with PilotWorkflowStore(workflow_db) as store:
    store.grant_approver(
        tenant, user_id="approver-synthetic-1", gate="dispatch",
        limit_cents=None, actor="admin-synthetic-1")
    result = ClosureWorkflowBridge(store).sync_case(
        tenant, closure, prediction, actor="operator-synthetic-1",
        requested_by="operator-synthetic-1", gate="dispatch")
print({
    "case_id": result["case_id"],
    "approval_id": result["approval_id"],
    "case_status": result["case"]["status"],
    "approval_status": result["approval"]["status"],
    "label": result["label"],
    "calibrated": result["calibrated"],
    "auto_approval": result["auto_approval"],
    "human_approval_required": result["human_approval_required"],
    "external_calls": result["external_calls"],
})
```

- **Expected:** `case_status: awaiting_approval`, `approval_status: pending`, `label: early_estimate_not_calibrated`, `calibrated: false`, `auto_approval: false`, `human_approval_required: true`, `external_calls: 0`; the timeline records `case_opened`, `brief_recorded`, `approval_requested` and **not** `approval_approved` or `approval_rejected`. The output ids are the `$SYNTHETIC_CASE_ID` and `$SYNTHETIC_APPROVAL_ID` used by the CLI in section 16.4; approval applies default stale-field checks, so run the synthetic flow within the freshness window or refresh the synthetic timestamps (do not bypass checks). The bridge invents no price, supplier, cost, dispatch or sending.
- **Evidence pins:** `corridor_lifeline/pilot_closure_workflow_bridge.py` (`BridgeError`, `ClosureWorkflowBridge`, `ClosureWorkflowBridge.sync_case`, `PilotClosureWorkflowBridge`, `sync_closure_case`, `REOPENED_CLOSURE_POLICY`), `corridor_lifeline/closure_ml.py` (`ClosureDurationPredictor`, `EARLY_ESTIMATE_LABEL`), `corridor_lifeline/pilot_workflow.py` (`PilotWorkflowStore`), `tests/test_pilot_closure_workflow_bridge.py`.
- **Limits / GAP:** no CLI/HTTP route, scheduler, live polling, auto-approval, dispatch, permit lodgement, payment or notification exists. A pending approval is not an approval.

### 16.6 Audit checks

```bash
python scripts/ops_check.py --data-dir "$SYNTHETIC_DATA_DIR" --limit 5
ATLASIQ_URL="$BASE" ATLASIQ_SESSION_FILE="$SYNTHETIC_CLI_DIR/session.json" \
  scripts/atlasiq health --json
ATLASIQ_URL="$BASE" ATLASIQ_SESSION_FILE="$SYNTHETIC_CLI_DIR/session.json" \
  scripts/atlasiq doctor --json
ATLASIQ_URL="$BASE" ATLASIQ_SESSION_FILE="$SYNTHETIC_CLI_DIR/session.json" \
  scripts/atlasiq audit --limit 50 --json
python -m corridor_lifeline.pilot_closure_admin calibration \
  --db "$SYNTHETIC_CLOSURE_DB"
python -m corridor_lifeline.pilot_workflow_admin show-timeline \
  --db "$SYNTHETIC_WORKFLOW_DB" --tenant "$SYNTHETIC_TENANT_ID" \
  --case-id "$SYNTHETIC_CASE_ID"
```

- **What is checked:** `ops_check.py` is a read-only local SQLite integrity/row/audit summary (no network or writes); `health` is liveness only; `doctor` checks loopback reachability/local auth state; `audit` returns own-tenant pilot and account audit events; closure `calibration` reports scored prediction counts and predictor sample sizes while remaining `calibrated: false`; workflow `show-timeline` shows case/approval decisions. The pilot audit is an append-only local hash chain, **not WORM**, and no live monitoring, alerting, pager, error tracker or status page exists.
- **Evidence pins:** `scripts/ops_check.py` (`build_report`, `main`), `scripts/atlasiq` (`cmd_health`, `cmd_doctor`, `cmd_audit`), `corridor_lifeline/pilot_closure_admin.py` (`cmd_calibration`), `corridor_lifeline/pilot_workflow_admin.py` (`main`), `corridor_lifeline/pilot_data.py` (`PilotStore.list_audit`), `tests/test_pilot_ops_readiness_negative.py`, `tests/test_pilot_closure_admin.py`, `tests/test_pilot_workflow_admin.py`.

### 16.7 Backup / restore pointer

Use section 7 for the exact local coherent backup/restore commands (`corridor_lifeline/pilot_backup.py` `backup` and `restore`, plus `corridor_lifeline/sqlite_backup.py` and `corridor_lifeline/pilot_backup_drill.py`). The snapshot is **local and unencrypted** (`encrypted: false`); restore only into a **new isolated target directory** and never over live data. Encrypted/offsite destinations, key custody, scheduling, retention/expiry jobs, production restore rehearsal and hosted restore remain **GAP / Jaydeane-only** (G09/G12). Do not hand-edit live SQLite or delete `-wal`/`-shm`/lock files.

### 16.8 Support / rollback steps

1. **Stop and preserve:** do not hand-edit or delete live SQLite files, WAL/SHM files or logs; do not restore over a live data directory. Record the synthetic tenant/case/approval ids and the observed failure.
2. **Read-only triage:** run `python scripts/ops_check.py --data-dir "$SYNTHETIC_DATA_DIR" --limit 5`, then `scripts/atlasiq health --json`, `doctor --json` and `audit --json` against the loopback server. These are local checks only and are not hosted monitoring.
3. **Local account lifecycle:** `python -m corridor_lifeline.pilot_admin --data-dir "$SYNTHETIC_DATA_DIR" disable-user --tenant-id "ten_<synthetic>" --email "synthetic-pilot@example.invalid"` (and `enable-user` / `reset-password`) operates on one tenant-scoped synthetic account; reset/disable revoke that user's sessions. There is no tenant-wide deletion, bulk logout or self-service recovery CLI.
4. **Local restore path:** for deliberate local loss, follow section 7 to restore a verified snapshot into a fresh isolated directory and re-run the read-only checks there. Cutover to any live/hosted directory, production restart/rollback, DNS/TLS, host secret changes and deployment remain **Jaydeane-only** and unexecuted by agents.
5. **Operator docs (plans/reference only, not executed drills):** [pilot-incident-rollback-drill.md](pilot-incident-rollback-drill.md), [pilot-data-lifecycle-offboarding.md](pilot-data-lifecycle-offboarding.md), [ops-monitoring-runbook.md](../ops-monitoring-runbook.md), [fly-pilot-runbook.md](fly-pilot-runbook.md) and [founder-gates.md](founder-gates.md). No support contact, on-call rota, alerting, support-access HTTP route or production rollback exists; support contact/on-call ownership remain Jaydeane-only (G10/G13).

### 16.9 Remaining founder-only gates (Jaydeane-only)

The consolidated list remains **section 9**; this is the current runbook reminder, not a second approval list. All remain open and unexecuted by agents:

- **Deployment / Fly token / DNS / TLS / host secrets:** production deployment is **NOT EXECUTED or verified by agents**; the Fly token secure-entry, live pilot-only host config, persistent volume, rollback revision and DNS/TLS changes are **Jaydeane-only**. `deploy/fly/fly.toml` and `deploy/fly/Dockerfile` are preparation templates only. Never place secrets in code, prompts, logs, chat or command arguments.
- **Pricing / commercial sign-off:** no approved price, offer, discount, licence, contract or commercial terms exist; proposal/discussion only. **Do not invent prices, customers, licences or endorsements.** Jaydeane alone decides and records pricing and commercial terms.
- **Frontend / Codex link and final UI acceptance:** the frontend/UI/styles/templates work is parked for Codex and untouched by this backend lane; no completed Codex frontend deliverable or final UI acceptance exists on `origin/main`. Jaydeane commissions/reviews Codex frontend work or explicitly records acceptance of the bounded existing portal with its limits.
- **Live polling / live feed ingestion:** **not implemented** and requires **Jaydeane's explicit say-so** before any live polling, scheduler, provider/feed call or network fetch is built or enabled. Today the closure CLI ingests an operator-supplied local snapshot JSON file only; no live feed, provider call or open-data fetch runs here.
- **Buyer outreach / email sending:** **PAUSED since Jaydeane 2026-12-21 02:08 AWST**; **HARD PAUSED — NOT APPROVED — NOT SENT**. No SMTP sender or outbound email exists; no buyer contact or email is authorised. Jaydeane must give written direction to resume and approve the exact list/drafts/channel first.
- **Other open gates:** legal/privacy/security acceptance, offsite backup/key custody/residency, monitoring/on-call, AI spending, hosting budget/capacity and qualified pilot data permission remain listed in [founder-gates.md](founder-gates.md) and [buyer-packet-readiness.md](buyer-packet-readiness.md).

**Handoff verdict: NOT YET READY FOR PILOTS.** Static pins prove only that the named modules, symbols, CLI commands and local labels exist in this repository tree; they do not prove a hosted service, live polling, real email, browser/UI acceptance, legal/privacy compliance, security certification, production backup restore or pilot success. No full-suite rerun or coverage claim is made by A633; only focused foreground test counts are recorded in AGENT-COMMS DONE. Synthetic/local data only; no real customer, licence, price or accuracy claim.
