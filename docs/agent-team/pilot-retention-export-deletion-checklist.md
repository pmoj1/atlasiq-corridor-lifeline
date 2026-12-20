# Pilot retention, export and deletion checklist (A51)

**Status: operator checklist and current-state inventory only — docs only.**
This document does **not** decide or invent any retention period, backup
expiry, audit-retention rule, account-closure process, encryption-at-rest
design or erasure promise. Those are explicit **OPEN** decisions for
**Jaydeane** (with legal/privacy advice where needed), listed in section 5.
No production code, tests, frontend/UI, deployment, DNS, secrets, spending,
signups, provider calls or buyer contact were changed or performed by A51.
Examples and dry-run instructions are synthetic/local only.

**Grounding / verification boundary:** all routes, files, tables, flags and
CLI commands below were checked against `origin/main` source at
`09237a266202b29747ddb8e56106c189ff241411` (A48/A49/A50 DONE included;
A51 docs only, no code changed). Re-check current source before relying on a
command or behaviour in a future change. This runbook is not a legal
privacy opinion, deletion certificate, erasure proof, backup-recovery proof or
production-readiness sign-off.

**Non-negotiable rules**

- **Do not enter, export, delete or paste real customer data in this repo or
  in chat.** Never place passwords, session cookies, CSRF tokens, API keys,
  password hashes, customer emails/readings, full audit JSON or database files
  in docs/commits/tickets/chat. Use private approved storage and role/private
  reference placeholders.
- **Real onboarding/deletion/export/restore is currently blocked** by open
  founder/operator gates in [founder-gates.md](founder-gates.md) and
  [CONTINUATION-ACCEPTANCE.md](CONTINUATION-ACCEPTANCE.md). Until written
  approval exists, run only **disposable local synthetic** checks and do not
  contact buyers/customers.
- Production deployment/rollback, DNS/TLS, host secrets, encrypted/offsite
  backup keys, production restore/cutover, real-data deletion and external
  communications are **Jaydeane-gated** (see section 7 and
  [pilot-incident-rollback-drill.md](pilot-incident-rollback-drill.md)).
- Current code has **no default retention period**, no expiry/retention job,
  no audit purge/redaction, no tenant/account deletion/closure and no
  encrypted/offsite/scheduled backup. Do not promise “deleted on request”,
  “never shared”, complete erasure, backup recovery or compliance before the
  relevant decisions/evidence exist (see [pilot-claims-register.md](../pilot-claims-register.md)
  C12–C14 and [founder-gates.md](founder-gates.md) G09/G12/G16).

**Related existing procedures**

- [Pilot data lifecycle and offboarding (A38/A44)](pilot-data-lifecycle-offboarding.md)
  — current site-readings deletion, operator procedure, disclosure of retained
  audit snapshots/auth/backups/exports and open decisions.
- [Pilot onboarding backend checklist (A33/A41/A44)](../pilot-onboarding-backend-checklist.md)
  — synthetic setup, provisioning, export/audit review, backup/restore drill
  and offboarding checks.
- [Pilot incident-response and rollback drill runbook (A47)](pilot-incident-rollback-drill.md)
  — severity/response, backup/restore/rollback decision tree and founder gates.
- [Pilot API wiring](../pilot-api-wiring.md), [pilot OpenAPI](../api/pilot-openapi.json)
  and [render deployment notes](../../deploy/render/README.md) — route/storage
  semantics and deployment constraints.
- [Operations and monitoring runbook](../ops-monitoring-runbook.md),
  [operations runbook](../operations-runbook.md) and
  [A43 account lifecycle ops](a43-account-lifecycle-ops.md) — read-only review,
  backup/restore limits, per-user account operations and schema/audit notes.
- [A27 security P2 hardening](a27-security-p2-hardening.md) — local audit
  hash-chain tamper-evidence and storage/rate-limit hardening.

## 1. Current state at a glance

| Capability | Exists today? | Verified behaviour / boundary |
| --- | --- | --- |
| Tenant-scoped pilot data stores | **Yes** | `$ATLASIQ_DATA_DIR/auth.sqlite3` (tenants, users, sessions, auth_audit) and `pilot.sqlite3` (pilot_readings, pilot_audit), plus legacy shared `mining.sqlite3` when present; private data files mode `0600` in `0700` dirs. |
| Manual and CSV reading ingestion | **Yes** | `POST /api/pilot/readings` and `POST /api/pilot/readings/import`; validated, transactionally stored; CSV ≤1,000,000 bytes/≤500 rows atomic; exact duplicate CSV re-import rows already stored are skipped/reported (A49) without double-counting; no separate import-batch table or raw upload archive. |
| Read/export APIs | **Yes, bounded** | Own-tenant CSV export (all/site), paginated readings/audit JSON, CLI equivalents; **no** account/tenant/auth export or cross-tenant/admin export. Details in section 3. |
| Delete one site’s readings | **Yes** | `DELETE /api/pilot/sites/{site_id}/readings` with exact `{"confirm":"<site_id>"}`; one own-tenant site per call; appends `data_deletion` audit; prior audit snapshots/auth records/exports/backups remain. Details in section 4. |
| Per-user account lifecycle | **Yes (A43 CLI only)** | `pilot_admin` `reset-password` (alias `change-password`), `disable-user`, `enable-user`, tenant-scoped, hidden prompts; per-user session revocation; **not** tenant/user deletion, closure or erasure. |
| Coherent local backup/restore | **Yes, local unencrypted helper** | `pilot_backup backup --data-dir --backup-dir` / `restore --backup-dir --target-dir`; `encrypted:false`, new dirs only, no writer lock/quiesce, no schedule/offsite/expiry/key management. |
| Read-only local audit/integrity check | **Yes** | `scripts/ops_check.py --data-dir ... --limit 1-200`; opens SQLite `mode=ro`, no network/writes; counts/integrity/redacted recent audit; caller-shell flag labels only. |
| Automated retention/expiry job | **No** | No scheduler, retention configuration, TTL, purge, archive or expiry command/route in code. |
| Bulk/all-site/tenant/account deletion or closure | **No** | Only per-site reading DELETE and per-user A43 disable/reset/enable; no tenant/user/account delete/closure/erasure, no tenant-wide force-logout-all, no user-list admin command. |
| Audit purge, redaction or external WORM log | **No** | Audit rows are appended and locally hash-chained (A27) but no purge/redaction/expiry tool or external immutable log shipping; retention policy OPEN. |
| Encrypted/offsite/scheduled backup or cloud restore rehearsal | **No** | Local `pilot_backup` is unencrypted and unverified on hosted/Render/TLS; no automatic backup, key custody, offsite copy, expiry or cloud restore. |
| Export tracking/deletion/expiry | **No** | Exported CSV/JSON copies and raw uploaded CSV copies on operator disks are outside the app; no registry, timer, or delete route for copies. |

**No default retention window is defined or enforced by the code.** Any number
or schedule mentioned in other documents is a proposal/draft unless Jaydeane
records an explicit approval; this doc does not set one.

## 2. What pilot data exists (verified inventory)

| Data category | Stored in / fields (verified source) | How created / source | Export path today | Deletion path today | Retention/expiry |
| --- | --- | --- | --- | --- | --- |
| **Tenants** | `auth.sqlite3` → `tenants(id, name, created_at)` (`corridor_lifeline/tenant_auth.py` `TenantAuthStore` schema/create_tenant) | `python -m corridor_lifeline.pilot_admin --data-dir "$ATLASIQ_DATA_DIR" create-tenant --name "<name>"`; one `tenant_created` audit event; no list/delete command. | No tenant-specific export endpoint/CLI; only a full local `pilot_backup` snapshot (all tenants, not a customer export) or direct DB operator file (not approved customer export). | **No tenant deletion/closure path.** | **OPEN** — no expiry/config; tenant rows remain. |
| **Users/accounts** | `auth.sqlite3` → `users(id, tenant_id, email, password_hash, role, failed_attempts, locked_until, disabled, created_at)`; password hashes PBKDF2-HMAC-SHA256, never plaintext; `disabled` migrated by A43 (`tenant_auth.py`). | `pilot_admin ... create-user --tenant-id ... --email ... --role <member\|admin>` (hidden double password prompt, min 12); A43 operator lifecycle `reset-password`/`change-password`, `disable-user`, `enable-user`; audit auth events. | No user/account export endpoint/CLI; `GET /api/pilot/audit` returns own-tenant `auth_entries` (latest 100) only; full backup copy is all-tenant local snapshot. | **No user/tenant delete or closure path.** A43 disable/reset/enable changes status/password and revokes that user’s sessions; rows/audit remain. No `pilot_admin` list command. | **OPEN** — no expiry/config; account rows remain. |
| **Sessions** | `auth.sqlite3` → `sessions(token_hash, user_id, expires_at, revoked)` — token hashes only, no raw token stored (`tenant_auth.py`). | `POST /api/pilot/login` creates session; `POST /api/pilot/logout` revokes presented token; A43 reset/disable revokes all sessions for one user; 12 h TTL (`PILOT_SESSION_SECONDS = 12 * 3600` in `mining_server.py`). | No session listing/export route/CLI. | Logout/A43 per-user revoke set `revoked`; **no tenant-wide force-logout-all and no row purge/delete path** observed. Rows remain in `sessions`. | **OPEN** — session rows are not auto-deleted by an expiry job; TTL affects authentication only. |
| **Auth audit** | `auth.sqlite3` → `auth_audit(id, at epoch seconds, event, user_id, tenant_id, detail, prev_hash, entry_hash)`; A27 local SHA-256 hash chain; events include `tenant_created`, `user_created`, `login_succeeded`, `login_failed`, `login_locked`, `session_revoked`, `tenant_access_denied`, A43 `password_reset`, `user_disabled`, `user_enabled` (see `tenant_auth.py`/source). | Written by auth operations; `detail` bounded text, never passwords/raw tokens. | Own-tenant `GET /api/pilot/audit` returns `auth_entries` (latest 100, fixed; not paginated by `limit`/`offset`); `scripts/atlasiq audit --json` wraps API; `ops_check.py` shows recent entries with details (no raw detail for pilot; redacted summaries); no dedicated auth-audit CSV/account export. | **No delete, purge, redaction or expiry path.** Application writes append new rows only; no purge/redaction/expiry path; local hash chain only. | **OPEN** — no default retention; backups retain copies. |
| **Pilot readings — manual and CSV imports** | `pilot.sqlite3` → `pilot_readings(id rd_..., tenant_id, site_id, measured_at, imported_at, actor, source, payload JSON)`; payload fields = template header: `site_id, measured_at, tank_capacity_l, fuel_level_l, burn_lph, reserve_l, next_delivery_at, next_delivery_l, delivery_confirmed` (`pilot_data.py` schema; `fuel_ingestion.TEMPLATE_HEADER`). Source values `manual` or `csv_import`. Storage quotas per tenant in `pilot_data.py` (`DEFAULT_MAX_READINGS_PER_TENANT=5000`, `DEFAULT_MAX_AUDIT_PER_TENANT=20000`, `DEFAULT_MAX_BYTES_PER_TENANT=8 MiB`; volume caps, not time-based retention). | Manual `POST /api/pilot/readings` (validated, `201`); CSV `POST /api/pilot/readings/import` (`text/csv`/`application/csv`, ≤1,000,000 bytes, ≤500 rows, atomic; `201` accepted or `422`/`400` rejection); CLI `scripts/atlasiq readings add`/`import` wrap these routes (dry-run available). | Own-tenant CSV `GET /api/pilot/export.csv` / `/api/pilot/sites/{site_id}/export.csv` and `scripts/atlasiq export [--site] [-o FILE]`; JSON `GET /api/pilot/readings?site_id=&limit=&offset=` and `/api/pilot/readings/{reading_id}`, `scripts/atlasiq readings list --site --limit --json` (CLI has no offset flag; server has `limit` 1–500 default 100, `offset` 0–100000). CSV contains only the nine reading template columns, not audit/auth metadata. | `DELETE /api/pilot/sites/{site_id}/readings` with exact `{"confirm":"<site_id>"}` removes **all readings for that tenant+site** in one transaction and appends `data_deletion` audit; no per-reading edit/delete, no site-all/tenant delete; prior audit snapshots/auth/exports/backups remain. | **OPEN** — no expiry/retention job; readings remain until an authorized per-site delete or other separately approved procedure; deletion leaves audit/backups/exports. |
| **CSV import metadata / uploaded files** | No separate import-batch table or original-upload archive observed in `pilot_data.py`/`mining_server.py`: each accepted new row is a `pilot_readings` row with `source='csv_import'` and a per-row `pilot_audit` action `reading_csv_import` snapshot; rejected authenticated attempts can leave bounded `csv_import_rejected` audit rows (A27). A49 exact duplicate rows already stored for the same tenant/site/UTC instant/values are skipped and reported in `duplicates` (`row`, `site_id`, `measured_at`, `existing_reading_id`) without double-counting; only new rows appear in `readings`/`sites` and increment `imported`; when any duplicates are skipped one `csv_import_duplicates_skipped` audit summary records `imported`, `duplicates`, `duplicate_rows`; genuinely different rows at the same timestamp follow existing import rules, and in-file duplicate `site_id`+`measured_at` rows remain row errors. Original uploaded CSV file remains only wherever the client/operator saved it. | `POST /api/pilot/readings/import` or `scripts/atlasiq import <csv>`; atomic accept/reject; exact duplicate re-imports skipped/reported (A49). | Reading rows via reading export paths; audit rows via `GET /api/pilot/audit` JSON; no raw original-CSV download/export endpoint. | Per-site reading DELETE removes readings (and leaves audit snapshots); no separate raw-upload deletion path because server does not retain the original file. Operator-held input copies are outside app control. | **OPEN** — copies on operator disks/backups/exports need approved retention/disposal; audit rows have no expiry. |
| **Pilot audit** | `pilot.sqlite3` → `pilot_audit(id, at, tenant_id, actor, action, entity_id, detail JSON, prev_hash, entry_hash)` (`pilot_data.py`). Actions include `reading_manual`, `reading_csv_import`, `data_export`, `data_export_all`, `data_deletion`, A49 `csv_import_duplicates_skipped`, and A27 rejected actions `reading_rejected`, `csv_import_rejected`, `data_deletion_rejected` (`mining_server.py`/`pilot_data.py`). `detail` for reading actions includes actor email, source, timestamps, fuel/burn/reserve values, full reading snapshot and `reading_sha256`; deletion detail `{site_id, deleted_count, deleted_at}`; export detail `{format:"csv", row_count, site_id}`. | Every accepted reading/export/delete and authenticated rejection audit writes a row; A27 local SHA-256 chain (`prev_hash`/`entry_hash`; legacy empty-only backfill, no silent repair). | Own-tenant `GET /api/pilot/audit?limit=&offset=` (`items` newest first: default limit 200, max 500; offset max 100000; `auth_entries` fixed latest 100); CLI `scripts/atlasiq audit --json` wraps default API (no limit/offset flags); no audit CSV export path; full content is restricted/PII/snapshots; local `ops_check.py` gives only redacted recent summary (`actor_ref`, detail omitted). | **No delete, purge, redaction, anonymisation or expiry path.** Site reading deletion deliberately leaves prior reading snapshots and deletion rows. | **OPEN** — no default retention; local hash chain is tamper-evidence for direct edits, not an external immutable/WORM archive; full-DB rewrite could recompute; backups retain copies. |
| **Backups/snapshots** | `pilot_backup` creates a new directory with `auth.sqlite3`, `pilot.sqlite3`, optional `mining.sqlite3` if present, and `manifest.json` (`corridor_lifeline/pilot_backup.py`). Manifest fields: `format:"atlasiq-pilot-backup"`, `version:1`, `created_at`, `encrypted:false`, `files` each `{sha256,size_bytes,integrity,table_count,user_version}` — structural metadata only, no customer rows/emails/credentials. Snapshot DB files themselves contain all auth/readings/audit data (including deleted/older rows present at snapshot time). `mining_admin backup/restore --database ... --file ...` copies one SQLite file only (not a coherent pilot set). | `python -m corridor_lifeline.pilot_backup backup --data-dir "$ATLASIQ_DATA_DIR" --backup-dir "<new-dir>"`; `restore --backup-dir "<verified-dir>" --target-dir "<new-isolated-dir>"`; helper does **not** lock or quiesce writers; refuses existing/symlink target; partial cleanup except verified `SnapshotPublishedError`; no schedule, offsite copy, encryption/key custody or expiry job. | Backup files are operator copies, not a tenant-scoped export; restore verifies manifest/hashes/integrity/schema before creating new target; no cloud/offsite download or export route. | **No backup expiry/destruction route/tool.** Restoring a pre-deletion snapshot can resurrect deleted data; never restore over live data; no cloud restore rehearsal. | **OPEN** — backup expiry, destination, encryption/keys, retention/RPO/RTO and destruction are undecided founder gates G09/G12; local snapshots are `encrypted:false`. |
| **Exported copies / operator artifacts** | CSV exports (`atlasiq-all-sites-readings.csv` / `atlasiq-<site>-readings.csv`), saved audit JSON (if operator redirects `GET /api/pilot/audit`/CLI), raw input CSV files, backup snapshots, incident/support records on operator systems. | Created by export/audit/backup CLI/API or operator file copy; export writes `data_export`/`data_export_all` audit row; app does not know where copies are stored or who received them. | — (these are the copies) | **No app tracking/deletion/expiry** for copies; deleting readings/accounts does not reach them. | **OPEN** — recipient/secure channel/retention/disposal decisions; never promise automatic copy deletion. |
| **Legacy shared demo DB** | `mining.sqlite3` under `ATLASIQ_DATA_DIR`: shared synthetic demo/Chief/workflow/live-agent state; not tenant-scoped and **not read by `/api/pilot/*`**; included in `pilot_backup` when present because backup covers the data directory set. | Shared demo/legacy app activity; not created by pilot routes. | Not part of pilot CSV export; included only in full local backup snapshot. | Not part of pilot deletion route; do not confuse with pilot customer data. | Separate from pilot tenant-data policy; retention decision if any is not made here. |
| **Operational logs / incident records** | Structured stderr JSON error lines `{"request_id","route","status","error_class"}` (`mining_server.py` `log_structured_error`/`route_for_log`); response `X-Request-ID`/JSON `request_id`; no application access log, no Sentry/error tracker, no log shipping configured. Render platform logs/capture retention is platform-controlled and unknown/unverified. Private incident records are outside the app. | Error responses and platform capture; `ops_check.py` is read-only review, not logging. | No log export API; Render logs only via Jaydeane/platform access; private incident record separately maintained. | No app log deletion/expiry path; no log shipping/retention policy configured. | **OPEN** — log retention/access/redaction and incident-record retention require Jaydeane/ops decision; unknown hosted log retention. |

## 3. Export paths that exist today (verified routes/CLI)

All pilot data routes require a valid `atlasiq_pilot_session` cookie (and Host
validation; mutating routes require same-origin `Origin` + `X-AtlasIQ-Token`
CSRF checks). Foreign/missing site or reading IDs return the same
tenant-scoped `404`/empty result as unknown IDs. Keep exported files private;
never commit or paste their contents.

| Path / command | What it returns / scope | Status/effects and limits | Source |
| --- | --- | --- | --- |
| `GET /api/pilot/export.csv` | Own-tenant **all-sites readings CSV**; `Content-Type: text/csv; charset=utf-8`; `Content-Disposition: attachment; filename="atlasiq-all-sites-readings.csv"`; template header + nine reading fields (`site_id, measured_at, tank_capacity_l, fuel_level_l, burn_lph, reserve_l, next_delivery_at, next_delivery_l, delivery_confirmed`); text cells pass `_spreadsheet_safe` formula neutralization. Does **not** include auth/audit metadata, DB IDs, actor email or deletion history. | `200`; `404 {"error":"No ingested readings found for export"}` if no readings; `401`/`403`/`503`; `429` rate/quota limit possible. **Not read-only:** succeeds only after appending `data_export_all` audit row (audit quota failure → `429`, export not returned). | `mining_server.py` (`pilot_export`, `_handle_get`), `fuel_ingestion.py` (`export_csv`, `_spreadsheet_safe`), `pilot_data.py` (`export_readings`, `add_audit`) |
| `GET /api/pilot/sites/{site_id}/export.csv` | Own-tenant **one-site readings CSV**; same nine template fields; `Content-Disposition: attachment; filename="atlasiq-<safe-site>-readings.csv"`. | `200`; `404 {"error":"No ingested readings found for export"}` for missing/foreign/no-reading site; appends `data_export` audit row; not read-only; rate/quota `429` possible. | `mining_server.py` (`pilot_export`, `_handle_get`), `fuel_ingestion.py`, `pilot_data.py` |
| `scripts/atlasiq export [--site <site>] [-o <file>] [--json]` | CLI wrapper for the two CSV endpoints; writes file with `-o`/`--output`; `--json` returns metadata (`filename`, `content_type`, `bytes`, `sha256`, `row_count`, and `csv` if no output file). Uses `ATLASIQ_URL` and 0600 session file at `ATLASIQ_SESSION_FILE`/default outside repo; login hidden prompt/`--password-stdin`. | Same `200`/`404`/`401`/`403`/`503` and audit side effect; **no delete command** in CLI; no cross-tenant or operator-global export. | `scripts/atlasiq` (`build_parser`, `cmd_export`) |
| `GET /api/pilot/readings?site_id=<id>&limit=<1-500>&offset=<0-100000>` | Own-tenant **JSON reading list** (newest measured_at first; each item includes reading fields plus `id`, `tenant_id`, `actor`, `source`, `imported_at`, `runway`); `site_id` optional own-tenant filter (blank treated omitted). Defaults `limit=100`, `offset=0`; limit range 1–500, offset range 0–100000; invalid → `422`. | `200 {"items":[...],"count":N}` (count is page length, not total); no export audit event; `401`/`403`/`422`/`503`. Pagination is bounded offset/limit only (no cursor/total/unbounded dump). | `mining_server.py` (`pilot_list_readings`, `pilot_get` `/api/pilot/readings`, `pilot_query_int`), `pilot_data.py` (`list_readings`, `MAX_LIST_LIMIT=500`, `MAX_LIST_OFFSET=100000`), [pilot-openapi.json](../api/pilot-openapi.json) |
| `GET /api/pilot/readings/{reading_id}` | One own-tenant reading JSON record (reading fields + id/tenant/actor/source/imported_at/runway). | `200`; missing/foreign `404 {"error":"Reading not found"}`; no bulk/export event; lookup rate limits can return `429`. | `mining_server.py` (`pilot_get_reading`, `pilot_get` `/api/pilot/readings/{reading_id}`) |
| `scripts/atlasiq readings list [--site <site>] [--limit 1-500] --json` | CLI wrapper for reading list JSON; default limit omitted → server default; no offset option in the current CLI parser (use the HTTP route above if offset pagination is needed). | Same tenant scope/errors; does not write audit events. | `scripts/atlasiq` (`build_parser`, `cmd_readings_list`) |
| `GET /api/pilot/audit?limit=<1-500>&offset=<0-100000>` | Own-tenant **JSON audit extract**: `items` = pilot audit newest first (default `limit=200`, max 500, offset 0–100000; includes actor email, action, entity_id, detail with reading snapshots for reading actions, deletion/export details); `auth_entries` = latest **100** tenant auth audit rows fixed (not affected by `limit`/`offset`). | `200 {"items":[...],"auth_entries":[...]}`; restricted PII/customer content; no audit CSV export; no cross-tenant/admin export; invalid limit/offset → `422`; read does not add an audit row; `401`/`403`/`503`. | `mining_server.py` (`pilot_audit`, `pilot_get` `/api/pilot/audit`), `pilot_data.py` (`list_audit`), `tenant_auth.py` (`audit_for_tenant`) |
| `scripts/atlasiq audit --json` | CLI wrapper for `GET /api/pilot/audit` default response; prints JSON (`items`, `auth_entries`); no limit/offset flags in current CLI; operator must protect output (contains restricted audit content). | Same as route; no separate audit export format/CSV; `--json` failures go to stderr with safe fields. | `scripts/atlasiq` (`cmd_audit`, `_print_audit`) |
| `python scripts/ops_check.py --data-dir "$ATLASIQ_DATA_DIR" --limit 20` | Read-only local operational report (JSON): `healthy`, per-DB `exists`/`integrity`/`size_bytes`, `auth.sqlite3` tenant/user/session/active-session/auth-audit counts + recent auth events, `pilot.sqlite3` reading/audit counts + `readings_by_tenant`/`audit_by_tenant` + recent pilot audit with 8-char `actor_ref` and detail JSON omitted, `mining.sqlite3` tables count, safe env-flag labels. `--limit` 1–200, default 20. | Exit `0` healthy / `1` unhealthy/unreadable; opens SQLite `mode=ro`, no network/writes/creation; **not** a customer portability export or backup; flags reflect caller shell not live server; redacted summary only, no raw rows. | `scripts/ops_check.py` (`main`, `build_report`, `_inspect_auth`, `_inspect_pilot`, `_actor_ref`) |
| `python -m corridor_lifeline.pilot_backup backup --data-dir "$ATLASIQ_DATA_DIR" --backup-dir "<new-dir>"`; `restore --backup-dir "<verified-dir>" --target-dir "<new-isolated-dir>"` | Full coherent local snapshot set (`auth.sqlite3` + `pilot.sqlite3` + optional `mining.sqlite3`) + `manifest.json` structural metadata; restore into a brand-new isolated directory only after verifying manifest/hashes/integrity/schema. | Backup is **all-tenant** operator copy, not a single-customer export; `encrypted:false`, no writer lock/quiesce, no schedule/offsite/keys/expiry; no overwrite; restore may resurrect deleted data; never restore over live data. | `corridor_lifeline/pilot_backup.py` (`main`, `backup_pilot_data`, `restore_pilot_data`, `_read_manifest`) |
| `python -m corridor_lifeline.mining_admin backup --database <file> --file <new-file>` / `restore --database <new-file> --file <backup-file>` | Single SQLite file copy/restore helper; receipt `path`, `sha256`, `integrity:"ok"`, `encrypted:false`; refuses existing target. | Not a coherent auth+pilot+mining set; do not use as pilot backup/export substitute; no schedule/expiry. | `corridor_lifeline/mining_admin.py` (`main`, `copy_database`) |

**No export path exists today for:** customer-facing tenant/account metadata
(`tenants`/`users`/`email`/`role`/account history) as a portable file; full
`auth_audit` history as CSV/JSON beyond the fixed latest 100 `auth_entries` in
`/api/pilot/audit` (no `/api/pilot/audit` pagination for auth entries; no
account export endpoint); raw uploaded CSV batches/import history; cross-tenant
or operator-global export; audit CSV; scheduled/automatic exports; export-copy
tracking, expiry or deletion. A full `pilot_backup` snapshot contains **all
tenants and auth data**, so it is not an acceptable substitute for one
customer’s portability/erasure request without an approved process.

## 4. Deletion and offboarding paths that exist today (A38/A43)

### 4.1 Site-readings deletion — the only reading-deletion route

`DELETE /api/pilot/sites/{site_id}/readings` (`mining_server.py`
`do_DELETE`/`pilot_delete_site_readings`, `pilot_data.py`
`PilotStore.delete_site_readings`):

- Requires valid pilot session cookie, allowed Host, exact same-origin
  `Origin`, `X-AtlasIQ-Token` CSRF header, `Content-Type: application/json`,
  and JSON body `{"confirm":"<site_id>"}` whose string equals the URL site id
  exactly. `scripts/atlasiq` has **no delete command**; use the direct HTTP
  route as documented in [pilot-data-lifecycle-offboarding.md](pilot-data-lifecycle-offboarding.md).
- Deletes **all `pilot_readings` rows for that tenant + site only** in one
  `BEGIN IMMEDIATE` transaction and appends one `pilot_audit` row
  `action="data_deletion"`, `entity_id=<site_id>`,
  `detail={"site_id":..., "deleted_count":N, "deleted_at":...}` (same
  timestamp as row `at`; actor from session). The route is per-site; repeat
  per approved site from the own-tenant site list; there is no multi-site,
  bulk, tenant-wide, or all-sites delete route.
- Success `200 {"status":"deleted","site_id":"<site_id>","deleted_count":N}`;
  `422` confirmation required (nothing deleted); `400` malformed/wrong type/
  oversized; `401` missing/auth; `403` Host/Origin/CSRF; `404 {"error":"No ingested readings for this site"}` for missing/foreign/already-deleted site
  with no audit side effect; `429` rate/audit quota; `503` storage/audit
  failure rolled back (no deletion confirmed).
- After success: readings disappear from lists/sites/runway/export for that
  site; **prior `pilot_audit` rows remain** (including reading snapshots with
  values and actor email), and `data_deletion` is appended. `auth.sqlite3`
  tenants/users/sessions/auth_audit, exported copies, and any backup snapshots
  are untouched. Deleted site deletion is therefore **not erasure of audit,
  account or copy data**.

### 4.2 Per-user account lifecycle (A43 CLI) — not account closure

`python -m corridor_lifeline.pilot_admin --data-dir "$ATLASIQ_DATA_DIR" ...`
(`corridor_lifeline/pilot_admin.py`; `tenant_auth.py`
`reset_password`/`disable_user`/`enable_user`):

| Command (with global `--data-dir`) | Flags / prompts | Effect and retained records |
| --- | --- | --- |
| `reset-password` (alias `change-password`) | `--tenant-id <id> --email <email>`; hidden double prompt for new password (12+ chars; never argv/env/log) | Updates PBKDF2 hash, clears lockout counters, revokes all non-revoked sessions for that user, writes `password_reset` auth audit with bounded count; user/tenant rows/auth audit remain. Missing/foreign tenant-email target returns same generic `User not found` with no side effects. |
| `disable-user` | `--tenant-id <id> --email <email>` | Sets `disabled=1`, clears lockout, revokes all sessions for that user, writes `user_disabled`; disabled login gives generic `Invalid email or password` (dummy-hash work, no new session); rows/audit remain. |
| `enable-user` | `--tenant-id <id> --email <email>` | Re-enables existing password, clears lockout, revokes residual sessions only if user was disabled, writes `user_enabled`; idempotent enable of active user does not log out active sessions; rows remain. |

- All lifecycle commands are tenant-scoped and CLI-only; there is **no**
  `pilot_admin` list-users/delete-tenant/delete-user/close-account command, no
  HTTP admin route/UI backend, no tenant-wide force-logout-all and no erasure.
  Account closure/tenant deletion/self-service delete or reset-token/email
  flows **do not exist**; treat them as open decisions/gaps (sections 5–6).

### 4.3 Logout, session expiry and A38 offboarding sequence

- `POST /api/pilot/logout` (Host/Origin/CSRF + valid or present cookie;
  body optional/idempotent per A28) returns `200 {"status":"signed_out"}` and
  a clearing `Set-Cookie: atlasiq_pilot_session=; ... Max-Age=0`; revokes only
  the presented session token; old cookie then gets `401` on session/data
  routes. Sessions also expire after the 12-hour TTL; rows remain. A43
  reset/disable revokes all sessions for one user; no tenant-wide bulk
  revocation command.
- Approved offboarding uses the A38 operator procedure in
  [pilot-data-lifecycle-offboarding.md](pilot-data-lifecycle-offboarding.md):
  precheck `ops_check.py`/`/api/ready` → login (hidden prompt, private cookie
  jar) → inventory own sites → export approved readings CSV and audit JSON
  while protecting copies → optional approved backup only if retention
  requires it (G09/G12) → exact-confirm per-site `DELETE` for each approved
  site → verify readings/sites/runway/export/audit + `ops_check.py` → logout
  → private offboarding record/disclosure. No real action is executable by
  agents; placeholder fields only.
- **Disclosure required:** site deletion removes current readings for that
  site only; prior reading audit snapshots (including deleted values/actor
  email), `data_deletion` history, auth/account/session/auth-audit rows,
  exported CSV/audit copies and backup snapshots remain. Full account/tenant
  closure or audit/backup erasure is **not supported** by current tools; do
  not claim it happened.

### 4.4 Deletion/offboarding gaps (no path exists)

- No bulk/all-sites/tenant delete; no user/tenant/account deletion, closure,
  deactivation-erasure or self-service delete; no account export.
- No audit purge/redaction/anonymisation/expiry; no external immutable/WORM
  log (A27 local hash chain is tamper-evidence only; no HTTP/CLI/ops_check
  chain-verification command is exposed at this head).
- No backup expiry/destruction tool or offsite deletion; no export-copy
  tracking/deletion/expiry; no raw-upload archive server-side to delete.
- No per-reading edit/delete or time/site-policy retention job; only coarse
  per-site DELETE (all readings for that tenant+site).
- No tenant-wide force-logout-all, no user list command, no admin HTTP/UI
  backend; anything beyond A38/A43 requires escalation/approved separate lane.

## 5. Retention decisions Jaydeane must make — explicit OPEN decisions

**Nothing in this section is decided, proposed as policy, or enforced by
code.** Do not turn any placeholder, example, draft or unapproved schedule
from another document into a customer commitment or retention number. Every
row is **OPEN — Jaydeane/legal decision required**; record the written
approval privately with date/scope/reference before any real data is loaded.

| Open decision | Current code/docs reality | Questions/decisions Jaydeane must record (no default assumed) | Blocks real pilot data? |
| --- | --- | --- | --- |
| **Retention period for live pilot readings** (manual + imported rows in `pilot_readings`) | No TTL/expiry/config/scheduler; readings persist until an authorized per-site DELETE; storage caps are volume limits only; no retention default in code or this doc. | Decide the retention period/trigger per tenant/site/data class (e.g., pilot term/end, contractual/legal period, rolling window/request basis), who authorizes deletion, what exceptions/legal holds apply, and how deletion is verified/recorded. No number is set here. | **Yes** — do not onboard real readings until decided and approved in writing. |
| **Audit retention** (`pilot_audit` including reading snapshots, deletion/export/rejection rows; `auth_audit` events) | Appends only; no purge/redaction/anonymisation/expiry; A27 local hash chain detects direct edits but is not external WORM; site deletion leaves snapshots; backups copy audit; fixed/paginated read APIs only. | Decide audit retention period per category (pilot vs auth, reading snapshots vs deletion/rejection/export events), whether/when audit rows or snapshots may be redacted/erased for privacy requests vs retained for legal/dispute/security, how to implement approved redaction without destroying evidence, and whether an external immutable/WORM log destination is required. No policy/number is set here. | **Yes** — disclose current retention limits; decide before real data/pilot terms. |
| **Auth/account retention and account closure** (`tenants`, `users`, `sessions`, `auth_audit`; closure/erasure of accounts) | No tenant/user/account deletion or closure; A43 per-user reset/disable/enable and per-user session revocation only; rows remain; sessions expire in 12 h TTL but rows remain; no user-list/export command. | Decide retention for tenant/user/account/auth-audit records; define account-closure trigger, authorized requester/identity verification, what “closure” means (disable vs delete vs anonymize), whether/when tenant/user rows/sessions/auth_audit can be erased or retained, required tooling/approved procedure, and how closure/erasure is communicated and verified. Do not promise closure via current A43 CLI. | **Yes** — current tooling cannot perform account/tenant closure/erasure; decide and implement/approve separate lane before promising it. |
| **Backup retention, expiry and destruction** (`pilot_backup` snapshots/offsite copies/keys; restore and cutover) | Local `pilot_backup` is unencrypted (`encrypted:false`), no schedule/offsite/encryption/keys/expiry/deletion job; snapshots contain deleted/old readings/audit/auth; `mining_admin` single file only; no cloud restore rehearsal. | Decide approved destination/region, encryption/key custody/access, backup schedule and retention/expiry/destruction rules (including legal exceptions), RPO/RTO, who may restore/cut over, restore verification cadence, and what happens to backups/copies after pilot end. No number/policy is set here; G09/G12 remain open. | **Yes** — no real data until approved encrypted/offsite backup, retention/destruction and restore procedure exists; local unencrypted helper is not an approved production backup policy. |
| **Export copies, audit extracts and uploaded-CSV copies** (CSV/JSON files, recipient copies, raw client files) | No app tracking/deletion/expiry of copies; CSV contains readings only (not audit/auth); audit JSON contains PII/snapshots; export writes audit event; raw uploaded CSV not stored server-side; full `pilot_backup` is all-tenant. | Decide approved recipients/purposes, secure channel/storage, format/redaction, retention/disposal period for each copy class, how to handle deletion/erasure of copies already shared, and how to fulfil wider portability/erasure requests current app tools cannot satisfy (e.g., account/tenant export, audit erasure). No policy/number is set here. | **Yes** — define before exporting/deleting real customer data; draft-only disclosures until approved. |
| **Operational log / incident-record / support-communication retention** | Structured stderr error lines only (`request_id`,`route`,`status`,`error_class`, no PII/access log); Render log capture/retention unknown; no log shipping; private incident/support records outside app; no policy. | Decide retention/access/redaction/disposal for platform logs, incident records and support communications; confirm provider log retention/region with legal/ops advice; decide what can be disclosed to customers. No default assumed. | **Yes** — include in approved privacy/ops/data-handling policy before real data. |
| **Customer-facing privacy/terms, legal/privacy review, identity/authority and record-keeping** | Terms/privacy drafts are unapproved/not published; claims register C12–C14 block unconditional durability/deletion/confidentiality/secure claims; open gates G05/G06/G12/G15; no real customer data/contact exists. | Jaydeane/legal to approve truthful notice/agreement wording that accurately discloses retention/deletion exceptions (audit snapshots, account records, backups, exports), processors/residency/model access (AI default off; no customer input approved), data-subject/customer request handling, identity verification, notification/response duties, and private approval/offboarding records. Do not invent policy, contacts, legal conclusions or SLAs. | **Yes** — no real customer data until written approval and legal/privacy terms are in place. |

**Data residency/processors/model access (related open founder gates):** hosting
is recorded as a dated provider checkpoint, not proof of all backup/processor
locations; no customer operational data is approved for external model
providers (keep `ATLASIQ_CLOUD_AUTO_AI=false` unless separately approved);
source/processor rights remain open (G08/G11/G12). These are not decided by
this checklist.

## 6. Gaps where no path exists (summary)

1. **No time-based retention or automated lifecycle job:** no scheduler/CLI/
   route/API to expire readings, auth/audit rows, sessions, exports or
   backups; only volume caps and manual per-site deletion/per-user lifecycle.
2. **No bulk/tenant/account deletion/closure/erasure:** no all-sites/tenant/
   user delete, no account closure, no self-service deletion/reset-token/
   email flow, no user list; A43 per-user CLI `disable`/`reset`/`enable` does
   not delete rows/audit or close an account; no tenant-wide force-logout-all.
3. **No audit deletion/redaction/expiry or external immutable archive:**
   prior reading snapshots remain after site DELETE; local A27 hash chain is
   tamper-evidence only; chain verification is not exposed via HTTP/CLI/
   ops_check; no log shipping/retention policy.
4. **No automated/encrypted/offsite backup, key management, expiry or cloud
   restore:** local `pilot_backup` is `encrypted:false`, does not quiesce
   writers and preserves deleted/old data; single-file `mining_admin` is not
   a coherent pilot backup; no backup deletion/expiry path.
5. **Incomplete portability export:** no customer-facing tenant/account/auth
   export; `auth_entries` fixed latest 100 and no audit CSV; CLI lacks
   offset/audit-limit flags (server API has bounded limit/offset); raw import
   files/import batch not stored/exportable; no export-copy registry or
   deletion/expiry; backups are all-tenant not tenant-scoped.
6. **No per-reading edit/delete or site-tenant retention scoping:** only
   coarse per-site DELETE (all readings for one tenant+site); no
   per-record correction path.
7. **No backend/admin HTTP or web UI for retention/export/deletion/account
   management:** operator CLI/HTTP routes only; frontend/UI work is deferred
   to Codex and not claimed here.
8. **No production/hosted evidence or legal approval:** local synthetic
   helper/drill evidence is not encrypted/offsite/cloud recovery or erasure
   proof; open founder gates remain (G01–G16).

## 7. Pre-pilot checklist (synthetic/local only until approvals exist)

Use this as an approval gate before any real pilot data, real tenant or
customer contact. Each item is **not done by A51**; checkboxes require
Jaydeane/authorized operator evidence recorded privately (no real customer
data/secrets in this repo). If any required decision is OPEN or gate is
uncleared, **stop: synthetic/local only; no real data, deletion/export of real
data, deployment, DNS, secrets, spend, signup, provider call or buyer contact.**

- [ ] **Founder/legal approval and privacy/data-handling terms (G01/G05/G06/
  G12/G15):** written pilot scope, privacy/terms/data-handling approval and
  legal review recorded privately; no unconditional “deleted on request”,
  “never shared”, complete-erasure or compliance claims; no invented
  customers/contacts; no real data until approved.
- [ ] **All retention decisions in section 5 explicitly decided and recorded
  privately:** periods for live readings/pilot audit/auth records/exports/
  backups/logs, backup expiry/destruction, audit retention/redaction policy,
  account/tenant closure/erasure policy, retention of operator/export copies;
  no default from this doc used. If any is undecided → keep synthetic only.
- [ ] **Deployment/security gates cleared by Jaydeane/approved operator
  (G02/G03/G04/G11/G14/G16):** exact approved HTTPS origin, DNS/TLS,
  `ATLASIQ_PILOT_ONLY=true`, host secrets only in Render secret manager (never
  repo/chat/argv/logs), one instance/data directory, `ATLASIQ_CLOUD_AUTO_AI=false`
  unless separately approved, resource/disk budget/alert owner, final security
  acceptance/residual-risk sign-off; agents do not deploy or change these.
- [ ] **Support, monitoring and incident readiness (G10/G13):** named
  founder-approved support channel/escalation path/on-call/alert routing
  actually configured and published; acknowledge no automatic 24/7
  monitoring/SLA unless approved; A47 incident/rollback runbook shared and
  tabletop scheduled/approved; no placeholder treated as live contact.
- [ ] **Backup/restore readiness (G09/G12):** approved encrypted offsite
  destination, key ownership/custodians, retention/expiry/RPO/RTO, restore
  owner and production-like restore rehearsal authorized; before first real
  reading, baselines snapshot written to approved storage and isolated restore
  verified; understand local `pilot_backup` is unencrypted/lock-free and does
  not expire backups. If no approved procedure → stop/no real data; never
  upload `encrypted:false` snapshots to unapproved storage.
- [ ] **Tenant/account/access provisioning:** define approved tenant/legal
  entity and least-privilege users/roles; create with
  `python -m corridor_lifeline.pilot_admin --data-dir "$ATLASIQ_DATA_DIR" create-tenant --name "<approved name>"`
  and `create-user --tenant-id "<tenant>" --email "<approved email>" --role <member|admin>`
  using hidden password prompts (never pass password in argv/env/log/chat);
  record IDs/approvals privately; plan A43 per-user reset/disable/enable and
  session revocation; confirm no account-closure/delete/export tool exists and
  how requests will be escalated; understand role labels are not an admin UI
  (frontend deferred Codex).
- [ ] **Approved data/ingestion scope and storage baseline:** approve pilot
  sites/fields and data-handling basis; use synthetic/local dry runs (A41)
  before real data; know CSV ≤1,000,000 bytes/≤500 rows atomic, manual/CSV
  actor/tenant from session, no raw upload archive/import-batch table, and
  current CSV semantics in source (exact duplicate re-import rows skipped/
  reported; in-file duplicate site+timestamp rows rejected; verify current head);
  per-tenant storage caps/rate limits; only approved private
  data dir on host; run read-only `python scripts/ops_check.py --data-dir "$ATLASIQ_DATA_DIR" --limit 20` baseline (exit 0, healthy, integrity ok;
  never treat caller-shell flag labels as live server proof).
- [ ] **Export/portability procedure approved:** approve recipients/secure
  channels/format/redaction/retention/disposal; verify current paths
  `GET /api/pilot/export.csv` / site export, `/api/pilot/readings?limit=&offset=`,
  `/api/pilot/audit?limit=&offset=`, `scripts/atlasiq export`/`audit`; account
  for limits (CSV readings only; audit JSON restricted/PII; auth entries only
  last 100; no account/tenant export; full `pilot_backup` is all-tenant and
  not a customer export; export appends audit); define how wider requests/
  copy deletion will be handled/escalated honestly. No export copies or raw
  uploads in repo.
- [ ] **Deletion/offboarding procedure approved:** A38 procedure/authority/
  identity verification/private record approved; export first, optional
  approved backup only if retention requires, exact-confirm per-site DELETE
  for each approved site, verify readings/sites/runway/export/audit/ops_check,
  logout/per-user A43 if needed; disclose prior audit snapshots/auth/backups/
  exports remain; no bulk/tenant/account/audit deletion; never hand-edit
  SQLite/WAL/SHM; no agents executing real deletion.
- [ ] **Pre-go-live evidence and claims review:** current code commit/tree and
  test/rehearsal evidence recorded (synthetic onboarding A41, backup/restore
  local synthetic drill, A47 incident tabletop when acted on); `/api/health`/
  `/api/ready`/pilot-only gating/pilot routes verified by approved operator on
  the approved environment; no hosted/TLS/512 MB/cloud restore proof claimed
  without evidence; claims register C12/C13/C14 wording reviewed and approved
  (no unsupported durability/deletion/confidentiality/secure claims); open
  risks/residual sign-off recorded by Jaydeane; no secrets/real customer data
  in repo/commits/chat.

**Decision record placeholder (private; do not paste real customer data):**

```text
Pilot/date: [YYYY-MM-DD AWST]  Approval reference: [PRIVATE REF]
Decision owner: Jaydeane
Retention decisions approved (per section 5): [LIST APPROVED DECISIONS/REFS; none unless recorded]
Backup retention/expiry/encryption/keys/RPO-RTO: [APPROVED REF OR "OPEN — synthetic only"]
Audit retention/redaction policy: [APPROVED REF OR "OPEN — synthetic only"]
Account/tenant closure/erasure policy: [APPROVED REF OR "OPEN — current tools do not support closure"]
Export-copy retention/disposal: [APPROVED REF OR "OPEN"]
Log/incident-record retention: [APPROVED REF OR "OPEN"]
Known gaps accepted/blocked: [REFERENCE]
```

## 8. Source/route/command verification map

Verified against `origin/main` at `09237a2` (A48/A49/A50 DONE included; A51 docs only):

| Cited item | Verified source / expected match |
| --- | --- |
| SQLite files/tables/fields: `auth.sqlite3` (`tenants`, `users` incl. `disabled`, `sessions`, `auth_audit` incl. hash-chain columns); `pilot.sqlite3` (`pilot_readings`, `pilot_audit` incl. hash-chain columns) | `corridor_lifeline/tenant_auth.py` (`TenantAuthStore` schema, `_ensure_user_lifecycle_columns`, `_ensure_audit_chain`), `corridor_lifeline/pilot_data.py` (`PilotStore` schema, `_ensure_audit_chain`), `docs/pilot-api-wiring.md`, `docs/ops-monitoring-runbook.md` section 4 |
| Routes: `GET /api/pilot/session`, `POST /api/pilot/login`, `POST /api/pilot/logout`, `GET /api/pilot/sites`, `GET /api/pilot/readings`, `POST /api/pilot/readings`, `GET /api/pilot/readings/{reading_id}`, `POST /api/pilot/readings/import`, `GET /api/pilot/sites/{site_id}/runway`, `GET /api/pilot/sites/{site_id}/export.csv`, `GET /api/pilot/export.csv`, `GET /api/pilot/audit`, `DELETE /api/pilot/sites/{site_id}/readings`; blocked/health context `/api/health`, `/api/ready` | `corridor_lifeline/mining_server.py` (`_handle_get`, `_handle_post`, `do_DELETE`, `pilot_*` handlers, `pilot_get`/`pilot_post` route branches), `corridor_lifeline/pilot_data.py`, `corridor_lifeline/fuel_ingestion.py`; `docs/api/pilot-openapi.json` (15 paths / 16 operations incl. A50 public `/api/pilot/csrf` not used by these flows; readings/audit query params `limit`, `offset`; no auth/account export route) |
| Reading template/export columns and audit snapshot fields: `site_id, measured_at, tank_capacity_l, fuel_level_l, burn_lph, reserve_l, next_delivery_at, next_delivery_l, delivery_confirmed`; `_spreadsheet_safe`; `audit_record` fields incl. `reading_sha256` | `corridor_lifeline/fuel_ingestion.py` (`TEMPLATE_HEADER`, `export_csv`, `_spreadsheet_safe`, `audit_record`), `corridor_lifeline/pilot_data.py` (`insert_readings`, `export_readings`, `list_audit`), `corridor_lifeline/mining_server.py` (`pilot_export`) |
| CSV import atomic limits (≤1,000,000 bytes, ≤500 rows, UTF-8 `text/csv`/`application/csv`), no separate import-batch/raw-upload archive; accepted rows `source="csv_import"`; per-row audit `reading_csv_import`; A27 rejection actions | `corridor_lifeline/mining_server.py` (`pilot_import_csv`, `_handle_post` `/api/pilot/readings/import`, `_reject_pilot_action`), `corridor_lifeline/fuel_ingestion.py` (`parse_csv`, `validate_reading`), `corridor_lifeline/pilot_data.py` (`insert_readings`), `tests/test_pilot_http.py`, `docs/pilot-api-wiring.md` |
| Deletion route confirmation/errors/transaction/audit detail; retained snapshots/auth/exports/backups; no bulk/tenant/account/audit delete; no CLI delete command | `corridor_lifeline/mining_server.py` (`do_DELETE`, `pilot_delete_site_readings`, `pilot_record_rejection`), `corridor_lifeline/pilot_data.py` (`delete_site_readings`), `scripts/atlasiq` (`build_parser` has no delete command), [pilot-data-lifecycle-offboarding.md](pilot-data-lifecycle-offboarding.md), `tests/test_pilot_http.py`, `tests/test_backend_contract.py` |
| `pilot_admin --data-dir ... create-tenant --name`, `create-user --tenant-id --email --role`, `reset-password`/`change-password --tenant-id --email`, `disable-user --tenant-id --email`, `enable-user --tenant-id --email`; hidden prompts; no list/delete/closure/UI route | `corridor_lifeline/pilot_admin.py` (`main`, `_new_password`, parser subcommands/aliases), `corridor_lifeline/tenant_auth.py` (`create_tenant`, `create_user`, `reset_password`, `disable_user`, `enable_user`, `require_tenant`, `revoke_session`), [a43-account-lifecycle-ops.md](a43-account-lifecycle-ops.md) |
| Backup/restore: `pilot_backup backup --data-dir --backup-dir`, `restore --backup-dir --target-dir`; required auth/pilot + optional mining; manifest fields/`encrypted:false`; no writer lock/quiesce/new-target only; `mining_admin backup/restore --database --file` single file only | `corridor_lifeline/pilot_backup.py` (`main`, `backup_pilot_data`, `restore_pilot_data`, `_read_manifest`, `PILOT_DATABASES`, `REQUIRED_DATABASES`), `corridor_lifeline/sqlite_backup.py`, `corridor_lifeline/mining_admin.py` (`main`, `copy_database`), [ops-monitoring-runbook.md](../ops-monitoring-runbook.md) sections 5–6, [pilot-onboarding-backend-checklist.md](../pilot-onboarding-backend-checklist.md) section 8.3 |
| Read-only local check: `python scripts/ops_check.py --data-dir <dir> [--limit 1-200]`; fields/redaction/mode=ro/no writes; caller-shell flag labels | `scripts/ops_check.py` (`main`, `build_report`, `_inspect_auth`, `_inspect_pilot`, `_actor_ref`), `tests/test_ops_check.py` |
| `scripts/atlasiq` commands: `login --email`, `logout --json`, `export [--site <site>] [-o <file>] [--json]`, `audit --json`, `readings list [--site <site>] [--limit 1-500] --json`, `readings add`/`import`/dry-run; `ATLASIQ_URL`, `ATLASIQ_SESSION_FILE`; no delete command/no readings offset flag/audit limit flags | `scripts/atlasiq` (`build_parser`, `cmd_login`, `cmd_logout`, `cmd_export`, `cmd_audit`, `cmd_readings_list`, `cmd_readings_add`, `cmd_import`; A50 JSON `/api/pilot/csrf` primary with `/pilot` HTML fallback), [cli/SKILL.md](../../cli/SKILL.md) |
| Audit/action/auth events, local hash-chain boundaries, no audit purge/redaction/exposed chain-verify CLI/API | `corridor_lifeline/pilot_data.py` (`insert_readings`, `add_audit`, `delete_site_readings`, `list_audit`, `_append_audit_locked`, `verify_audit_chain`), `corridor_lifeline/tenant_auth.py` (`_append_audit`, `verify_audit_chain`, `audit_for_tenant`, `audit_entry_hash`, `verify_chain_rows`), `corridor_lifeline/mining_server.py` (`pilot_audit`, rejection hooks), [a27-security-p2-hardening.md](a27-security-p2-hardening.md) |
| Open founder gates/claims/limits: retention periods, backup expiry/encryption/offsite/restore, account closure, legal/privacy, real-data authorization | [founder-gates.md](founder-gates.md) G01–G16 (esp. G05/G06/G09/G10/G12/G15/G16), [CONTINUATION-ACCEPTANCE.md](CONTINUATION-ACCEPTANCE.md), [pilot-claims-register.md](../pilot-claims-register.md) C12–C14 |

All relative links above were checked to resolve. A51 did not touch production
code, tests, frontend/UI, deployment, DNS, secrets, spend, signups, provider
calls or buyer contact; no real customer data or contacts were used. Full
Python suite is not required for this docs-only change (0 code/test files
changed).
