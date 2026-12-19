# Pilot data lifecycle and offboarding operator procedure (P0-3)

**Status:** A38 operator procedure, refreshed by A44 (20 December 2026) against
the code on `origin/main` at
`0e50d7f5bcbac1b79a63c91981bef671afa853fe` (A43 DONE; docs-only wording and
tool-verification refresh). This is a **procedure document only**. It adds no
code, route, CLI command, scheduler or policy. It is **not** pilot approval, a
legal/privacy opinion, a deletion certificate, or proof of
hosted/encrypted/offsite readiness.

**Hard boundaries**

- All examples and dry-run instructions are **synthetic/local only**. Do not
  enter, paste or process real customer data until the founder gates in
  [founder-gates.md](founder-gates.md), [pilot-claims-register.md](../pilot-claims-register.md)
  and [CONTINUATION-ACCEPTANCE.md](CONTINUATION-ACCEPTANCE.md) are cleared in writing.
- **No retention period, account-closure process or encryption-at-rest design
  is decided here.** Those items are explicitly marked **NOT decided** below.
  Do not turn an example, placeholder or proposal in another document into a
  customer promise.
- Existing tools only: `corridor_lifeline.pilot_backup`,
  `corridor_lifeline.pilot_admin`, the site-readings `DELETE` route, pilot
  CSV/audit reads, and read-only `scripts/ops_check.py`. There is **no**
  tenant/account deletion tool, no retention job and no encrypted/offsite
  backup procedure in this repository.
- Never put passwords, session cookies, tokens, real emails, customer readings
  or exported customer files in the repo, chat, tickets, shell arguments or
  logs. `pilot_admin` and the curl login below read the password from a hidden
  prompt; do not replace that with a password argument or environment variable.
- Do not hand-edit SQLite databases, delete `-wal`/`-shm`/lock files, or restore
  a snapshot over a live data directory. Stop and escalate if storage fails.

**Related operator documents**

- [Pilot API wiring](../pilot-api-wiring.md) — route semantics, audit event
  fields, deletion limits and snapshot disclosure.
- [Pilot onboarding backend checklist](../pilot-onboarding-backend-checklist.md)
  — setup, provisioning, verification and offboarding stop-list.
- [Operations and monitoring runbook](../ops-monitoring-runbook.md) — data
  files, read-only review, backup/restore helper and failure modes.
- [Pilot deployment checklist](../pilot-deployment-checklist.md) and
  [founder gates register](founder-gates.md) — deployment, backup/encryption,
  retention/deletion/offboarding and legal decisions.
- [Pilot account lifecycle operator operations](a43-account-lifecycle-ops.md)
  and [A27 security P2 hardening](a27-security-p2-hardening.md) — per-user
  lifecycle CLI and local audit hash-chain details.

## 1. What exists in code, and what does not

| Existing tool/route | Verified behaviour and exact options | Offboarding use and limits |
| --- | --- | --- |
| `python -m corridor_lifeline.pilot_backup backup --data-dir <dir> --backup-dir <new-dir>` | `corridor_lifeline/pilot_backup.py` (`main`, `backup_pilot_data`). `--data-dir` defaults to `ATLASIQ_DATA_DIR` or `output/mining`; `--backup-dir` is required and must be a **new** directory. Snapshots required `auth.sqlite3` and `pilot.sqlite3` plus `mining.sqlite3` if present, using SQLite's online backup API; writes `manifest.json` (`format: atlasiq-pilot-backup`, `version: 1`, hashes, sizes, `integrity`, `table_count`, `user_version`, **`encrypted: false`**), mode-0600 files/dir. Refuses missing required DBs, symlinks, existing target; cleans partial output except `SnapshotPublishedError` (keeps the verified published target). **Does not lock the service or quiesce writers.** | Optional **retained copy** only when an approved contract/legal requirement says to retain one. **Not a deletion or erasure tool**, and **unencrypted**: move/store it only through the founder-approved G09/G12 encrypted-storage/keys procedure. No schedule, offsite copy, key management or cloud restore is implemented. |
| `python -m corridor_lifeline.pilot_backup restore --backup-dir <verified-dir> --target-dir <new-dir>` | Same file (`main`, `restore_pilot_data`, `_read_manifest`). Both flags required; target must be a new path. Verifies manifest, every snapshot SHA-256, integrity, `table_count` and `user_version` **before** creating the target; refuses overwrite/tamper/missing required DB; receipt reports `encrypted: false`. | Isolated verification drill only. Never restore over live data. A pre-deletion snapshot still contains the deleted readings/audit and could resurrect them if restored. |
| `python -m corridor_lifeline.pilot_admin --data-dir <dir> create-tenant --name <name>`, `... create-user --tenant-id <id> --email <email> --role <member\|admin>`, and A43 lifecycle `reset-password` (alias `change-password`), `disable-user`, `enable-user` (all `--tenant-id <id> --email <email>`) | `corridor_lifeline/pilot_admin.py` (`main`, `_new_password`). `--data-dir` defaults to `ATLASIQ_DATA_DIR` or `output/mining`. `create-tenant` takes `--name`; `create-user` reads the password twice at a hidden prompt (minimum 12 characters) and `--role` defaults to `member`; `reset-password`/`change-password` reads the new password twice at a hidden prompt (minimum 12 characters) and revokes all of that user's sessions; `disable-user` blocks login generically and revokes all of that user's sessions; `enable-user` re-enables the existing password. Lifecycle targets are tenant-scoped (`--tenant-id` plus normalized `--email`); missing and foreign-tenant targets return the same generic error. | Provisioning and operator account lifecycle only. **There is no `pilot_admin` list-users command, tenant/user/account deletion or account-closure command, self-service reset-token/email flow, tenant-wide force-logout-all command or admin UI/HTTP route.** `reset-password`/`disable-user` revoke sessions per user; account/user rows remain. See [a43-account-lifecycle-ops.md](a43-account-lifecycle-ops.md). Do not claim account closure via `pilot_admin`. |
| `DELETE /api/pilot/sites/{site_id}/readings` | `corridor_lifeline/mining_server.py` (`do_DELETE`, `pilot_delete_site_readings`) and `corridor_lifeline/pilot_data.py` (`PilotStore.delete_site_readings`). Requires valid `atlasiq_pilot_session` cookie, allowed Host, exact same-origin `Origin` and `X-AtlasIQ-Token` CSRF header, JSON `Content-Type: application/json`, and body `{"confirm":"<site_id>"}` whose string equals the URL site id exactly. Deletes **all readings for that site in the authenticated session tenant only** in one `BEGIN IMMEDIATE` transaction with an appended `pilot_audit` row `action=data_deletion`, `entity_id=<site_id>`, `detail={site_id, deleted_count, deleted_at}`. | The **only** deletion route in the product. No bulk delete-all, tenant delete, user/account delete, tenant-wide force-logout-all or audit redaction exists; per-user lifecycle session revocation is operator CLI only (see `pilot_admin`/A43). The `delete_site_readings` route is first-party HTTP only; `scripts/atlasiq` has no delete subcommand, so use the exact curl request in section 4. |
| `GET /api/pilot/export.csv` and `GET /api/pilot/sites/{site_id}/export.csv`; optional CLI `scripts/atlasiq export [--site <site>] [-o <file>] --json` | `corridor_lifeline/mining_server.py` (`pilot_export`), `corridor_lifeline/fuel_ingestion.py` (`export_csv`), `corridor_lifeline/pilot_data.py` (`export_readings`, `add_audit`); CLI `scripts/atlasiq` (`cmd_export`, flags `--site`, `-o`/`--output`, `--json`). Exports own-tenant CSV; all-sites export appends `data_export_all`, single-site export appends `data_export`. | Use before deletion for an approved portability/offboarding export. Export itself appends an audit row. It is **not** a backup and copies already exported remain outside the app. Never put the file in the repo or paste its contents. |
| `GET /api/pilot/audit`; optional CLI `scripts/atlasiq audit --json` | `corridor_lifeline/mining_server.py` (`pilot_audit`), `pilot_data.py` (`list_audit`), `tenant_auth.py` (`audit_for_tenant`). Returns own-tenant `items` (pilot audit, newest first; default limit 200) and `auth_entries` (recent tenant auth audit, limit 100). | Use to capture before/after offboarding evidence and verify `data_deletion`. Restricted customer data: reading audit detail contains actor emails and reading values/snapshots. Store privately, not in repo/chat. |
| `python scripts/ops_check.py --data-dir <dir> [--limit <1-200>]` | `scripts/ops_check.py` (`build_report`, `_inspect_auth`, `_inspect_pilot`). Opens SQLite files read-only (`mode=ro`), makes no network calls or writes, reports existence, size, `PRAGMA integrity_check`, tenant/user/session/reading/audit counts, redacted audit summaries (actor emails replaced by 8-character SHA-256 references; raw detail JSON omitted), and safe flag states. `--limit` default 20; range 1–200. | Read-only verification before and after deletion. Exit `0` when healthy, `1` if an existing database fails integrity/read fails. Not a monitoring system or a backup. |

Other exact route/CLI facts used below: `POST /api/pilot/login` accepts JSON
`{"email","password"}` after Host/Origin/CSRF checks and sets the
`atlasiq_pilot_session` cookie (`HttpOnly`, `SameSite=Strict`, `Path=/`,
`Max-Age=43200`; `Secure` when the configured public origin is HTTPS).
`GET /pilot` serves the HTML page containing the `atlasiq-token` meta CSRF
value. `GET /api/pilot/session` returns the authenticated principal or `401`.
`POST /api/pilot/logout` requires Host/Origin/CSRF, revokes only the presented
session token and returns `{"status":"signed_out"}` with a cleared cookie.
`GET /api/pilot/sites` and `GET /api/pilot/readings?site_id=<id>` are
own-tenant reads. `GET /api/ready` is the read-only store-readiness check.

## 2. Decisions that are NOT decided (founder/legal blockers)

**Nothing in this section is approved by this document.** They are listed so an
operator does not accidentally invent a promise, retention number, encryption
claim or closure outcome. Until written founder/legal approval exists, keep all
work synthetic/local and disclose these limits honestly.

| Decision needed | Current status in code/docs | What an operator must say/do now |
| --- | --- | --- |
| Retention period for live `pilot_readings` | **NOT decided. No automated retention window exists.** Readings remain until deleted one site at a time via `DELETE /api/pilot/sites/{site_id}/readings`; there is no expiry job. | Do not state a retention period. Do not delete live data without written approval. For pilots, agree the period in the approved agreement before data is entered. |
| Retention period for `pilot_audit` rows, including deleted-reading snapshots and `data_deletion` entries | **NOT decided. No audit expiry, purge or redaction tool exists.** Rows are appended by the application only and carry a local SHA-256 hash chain (`prev_hash`/`entry_hash`, A27; legacy rows backfilled only when empty). `PilotStore.verify_audit_chain()` and `TenantAuthStore.verify_audit_chain()` report `{ok, checked, broken_at, reason}` and detect edited rows, broken `prev_hash` links and id gaps. This is **local tamper-evidence**, not cryptographic tamper-proofing or an external immutable/WORM log: someone who can rewrite the whole database could recompute the chain, and there is no log shipping/retention policy. | Disclose that prior reading audit rows retain reading values and actor email after site deletion. Do not claim audit erasure. Escalate any request to remove audit history for an approved separate decision. |
| Retention/closure for `auth.sqlite3` tenants, users, sessions and `auth_audit` | **NOT decided. No tenant/user deletion, account-closure tool, user-list command or tenant-wide force-logout-all exists.** A43 adds tenant-scoped operator CLI `reset-password` (alias `change-password`, hidden double prompt), `disable-user` and `enable-user` in `pilot_admin.py`: reset/disable revoke all sessions for that one user; disabled login is generic; `enable-user` restores the existing password; account/user rows and `auth_audit` remain (auth_audit is locally hash-chained by A27). Sessions also expire after a 12-hour TTL; `POST /api/pilot/logout` revokes only the presented token. | Do not claim an account is deleted/closed when only readings were deleted or a user was disabled/reset. Use the approved operator lifecycle CLI where applicable (see [a43-account-lifecycle-ops.md](a43-account-lifecycle-ops.md)); otherwise sign out your own session. Escalate tenant/account closure or erasure; no supported command exists. |
| Retention/disposal of CSV exports, saved audit JSON and any copies sent to a recipient | **NOT decided. No app tool tracks or deletes copies.** | Hand files only to the approved recipient through an approved secure channel, keep them outside the repo, and follow the approved retention/disposal decision. Do not promise automatic deletion. |
| Backup snapshots, offsite copies, backup retention and destruction | **NOT decided and not implemented as a managed service.** Local `pilot_backup` snapshots are unencrypted (`encrypted: false`) and restorable; no schedule, offsite destination, key custody, expiry job or cloud restore rehearsal exists. | Do not create ad hoc unencrypted copies. Only take a snapshot if retention is approved, then move it through the approved G09/G12 encrypted-storage/key procedure. Do not claim a backup was deleted or encrypted unless the approved external procedure actually did it. |
| Encryption at rest / key management for live data and snapshots | **NOT decided / not implemented by the application.** `pilot_backup` receipts explicitly report `encrypted: false`; live storage relies on host/filesystem protections, not app-level encryption. | Never describe `pilot_backup` snapshots as encrypted. Do not claim encryption at rest or key custody without the founder-approved infrastructure evidence. |
| Erasure/redaction of historical audit snapshots on customer request | **NOT decided. The deletion route deliberately leaves prior reading audit rows (with reading snapshots) and `data_deletion` history intact.** No supported tool exists to rewrite/remove them; A27's local hash chain detects direct edits but adds no redaction/removal path. | Disclose the retention of audit snapshots before deletion and escalate any erasure demand; do not hand-edit `pilot.sqlite3` or promise full erasure. |
| Account closure, identity/authority verification for an offboarding request, customer notice/communication and legal/privacy terms | **NOT decided.** Terms/privacy drafts and proposed retention schedules in other docs are not approved commitments; legal review and founder authorization are required (G05/G06/G12/G15). | Record the approval reference privately, verify the requester through the approved founder process, and use only truthful bounded wording. A43 per-user disable/password-reset CLI operations are not account deletion, closure or erasure and do not remove records. No real offboarding without written authorization. |
| Production execution, backup destination, encryption keys, RPO/RTO and restore rehearsal | **Open founder gates G02/G09/G12.** No hosted/cloud offboarding has been verified by this procedure. | Local synthetic dry run only unless the relevant gates are cleared in writing; never change deployment/DNS/secrets or delete production data from this doc alone. |

**Retention-window placeholder:** there is **no default or approved number of
days/months** for any data class. Any future approved period must be recorded in
writing by the founder/legal owner per data class (live readings, pilot audit,
auth/account records, exports, backups and logs) and reflected in a separately
approved procedure; this document does not set one.

## 3. Before starting: safety checks and session setup

Use a fresh shell. Set values for the **approved** target only; the example
values below are synthetic/fictional.

```bash
# Example only. For production use the exact approved HTTPS origin and an
# existing private data directory under founder authorization (G02/G12).
export BASE="${BASE:-http://127.0.0.1:8780}"   # local synthetic default; e.g. https://<approved-origin>
export ORIGIN="$BASE"                          # must exactly equal the server's allowed origin
export ATLASIQ_DATA_DIR="${ATLASIQ_DATA_DIR:-/absolute/private/path/atlasiq-pilot-offboarding-synthetic}"
export SITE_A="synthetic-site-a"               # synthetic example site id to offboard
export SITE_B="synthetic-site-b"               # optional second synthetic site id
umask 077
WORK_DIR="$(mktemp -d)"                        # outside repo; protected temporary workspace
COOKIES="$WORK_DIR/pilot-cookies.txt"          # sensitive session jar; never cat/commit
```

1. **Read-only precheck.** Confirm the stores are healthy before changing
   anything:

   ```bash
   python scripts/ops_check.py --data-dir "$ATLASIQ_DATA_DIR"
   ```

   Expected: exit `0`; JSON has `"healthy": true`; every existing database shows
   `"integrity": "ok"`; `pilot.sqlite3` reports `pilot_readings_count`,
   `pilot_audit_count`, `readings_by_tenant`, `audit_by_tenant`; `auth.sqlite3`
   reports tenant/user/session/auth-audit counts. Missing files are reported,
   not created. If exit `1` or `"healthy": false`, stop, preserve files/logs and
   escalate per the [operations and monitoring runbook](../ops-monitoring-runbook.md);
   never hand-edit or delete live SQLite files.

   For an HTTP service, also confirm readiness (read-only, no auth):

   ```bash
   curl -sS -w '\nHTTP %{http_code}\n' "$BASE/api/ready"
   ```

   Expected in a pilot-only deployment: HTTP `200` with `"status":"ready"`,
   `"mode":"pilot"` and `checks.auth_store`/`checks.pilot_store` `"ok"`
   (`ledger` is `"not_checked"` in pilot-only mode). If `503`/`not_ready`, stop
   and follow the runbook; do not proceed with deletion.

2. **Get a fresh CSRF token and sign in** (hidden password prompt; cookie jar
   kept private):

   ```bash
   CSRF="$(curl -sS "$BASE/pilot" | sed -n 's/.*<meta name="atlasiq-token" content="\([^"]*\)".*/\1/p' | head -n 1)"
   test -n "$CSRF" || { echo "No CSRF token found; stop before any write"; exit 1; }
   printf 'Pilot account email: '; IFS= read -r PILOT_EMAIL
   python3 -c 'import getpass,json,sys; print(json.dumps({"email": sys.argv[1], "password": getpass.getpass("Pilot password: ")}))' "$PILOT_EMAIL" \
     | curl -sS -X POST -c "$COOKIES" -H "Origin: $ORIGIN" -H "X-AtlasIQ-Token: $CSRF" \
         -H 'Content-Type: application/json' --data-binary @- "$BASE/api/pilot/login"
   ```

   Expected: HTTP `200` JSON `{"status":"authenticated","principal":{...}}`
   with the approved tenant/user/role; the cookie jar is written privately.
   `401` means bad credentials or a locked account (five failures lock 15
   minutes); `429` means the 20/minute login limiter; `403` means wrong
   Host/Origin/CSRF. Do not retry passwords repeatedly. Sample synthetic
   identity for dry runs: `synthetic-pilot@example.invalid`.

   *Optional CLI equivalents* (`scripts/atlasiq`, which stores its own 0600
   session file at `ATLASIQ_SESSION_FILE` or `~/.config/atlasiq/session.json`,
   outside the repo): `python scripts/atlasiq login --email "$PILOT_EMAIL" --json`,
   `python scripts/atlasiq export -o "$WORK_DIR/tenant-readings.csv" --json`,
   `python scripts/atlasiq audit --json`, `python scripts/atlasiq logout --json`.
   The CLI has **no delete command**; do not mix its session file with the
   cookie-jar curl flow. Use one flow consistently.

3. **Inventory own-tenant sites before deletion** (protected file, outside the
   repo):

   ```bash
   curl -sS -b "$COOKIES" -o "$WORK_DIR/sites-before.json" "$BASE/api/pilot/sites"
   cat "$WORK_DIR/sites-before.json"   # view privately; contains customer site IDs/counts
   ```

   Expected: HTTP `200` with only the authenticated tenant's sites, each
   `{site_id, reading_count, latest_measured_at, latest_imported_at}`. Confirm
   each approved site id is present and record its expected `reading_count`
   privately as the expected `deleted_count`. Do not use another tenant's
   session or shared demo token.

## 4. Step-by-step offboarding procedure

### Step 4.1 — Export the approved tenant data (before deletion)

Export all own-tenant readings and capture the pre-deletion audit. Exports are
**not read-only**: the all-sites export appends a `data_export_all` audit row,
and a single-site export appends `data_export`.

```bash
curl -sS -b "$COOKIES" -D "$WORK_DIR/export-headers.txt" \
  -o "$WORK_DIR/tenant-readings.csv" -w 'export_http=%{http_code}\n' "$BASE/api/pilot/export.csv"
curl -sS -b "$COOKIES" \
  -o "$WORK_DIR/tenant-audit-before.json" -w 'audit_before_http=%{http_code}\n' "$BASE/api/pilot/audit"
```

Single-site alternative (if only one site is in scope):

```bash
curl -sS -b "$COOKIES" \
  -o "$WORK_DIR/$SITE_A-readings.csv" -w 'site_export_http=%{http_code}\n' \
  "$BASE/api/pilot/sites/$SITE_A/export.csv"
```

Expected: `export_http=200` (`text/csv`, template header and only own-tenant
readings; filename `atlasiq-all-sites-readings.csv` for all-sites or
`atlasiq-<safe-site>-readings.csv` for one site); `audit_before_http=200` with
`items` and `auth_entries`. `404` means no readings for export; `401` requires a
fresh login; `503` means storage failure — stop. Verify the export file contains
only the approved tenant's sites before handing it to the approved recipient
through the approved secure channel. Keep it outside the repo and never paste
its contents. The pre-deletion audit JSON may already contain reading snapshots
and actor emails; protect it as confidential.

### Step 4.2 — (Conditional, founder-approved) take a coherent backup snapshot before deletion

**Do this only if the approved retention/contract decision requires retaining
a recoverable copy, and only to an approved destination.** If no retention is
approved, skip this step; do not create ad hoc unencrypted copies. The helper
does not lock the service; for a coherent cross-database snapshot, quiesce
writers if approved (stopping/restarting a deployed service is a separate G02
action, not performed here).

```bash
# APPROVED_NEW_BACKUP_DIR must not exist yet and must be on approved private storage.
# For synthetic local dry runs, set it under "$WORK_DIR" only.
python -m corridor_lifeline.pilot_backup backup \
  --data-dir "$ATLASIQ_DATA_DIR" \
  --backup-dir "$APPROVED_NEW_BACKUP_DIR"
```

Expected: exit `0`; JSON receipt with `backup_dir`, `"manifest": "manifest.json"`,
`created_at`, **`"encrypted": false`**, and `files` entries (`auth.sqlite3`,
`pilot.sqlite3`, and `mining.sqlite3` if present) each containing `sha256`,
`size_bytes`, `"integrity": "ok"`, `table_count`, `user_version`. The manifest
is structural metadata only (no credentials, emails, readings or audit rows).
Exit `1` / `Pilot database operation failed: ...` / existing or symlink
destination / missing required DB: stop; do not overwrite or hand-fix. If
`SnapshotPublishedError` occurs, keep the verified published target and inspect
before retrying. **This snapshot is unencrypted and includes the data being
deleted.** Move/store it only through the founder-approved encrypted/offsite
procedure (G09/G12). It is not an erasure or deletion tool and must not be
uploaded to unapproved storage.

Optional isolated restore check (only in a brand-new directory; never over
live data):

```bash
python -m corridor_lifeline.pilot_backup restore \
  --backup-dir "$APPROVED_NEW_BACKUP_DIR" \
  --target-dir "$ISOLATED_RESTORE_DIR"
python scripts/ops_check.py --data-dir "$ISOLATED_RESTORE_DIR"
```

Expected: restore exit `0` with receipt `files` matching the manifest and
`encrypted: false`; `ops_check.py` exits `0` with `"healthy": true` and
`"integrity": "ok"` for restored DBs. This proves only local snapshot integrity
and application data round-trip on the isolated copy; it is **not** an
encrypted/offsite/cloud recovery rehearsal. Keep the restored copy isolated and
dispose of it only per the approved procedure.

### Step 4.3 — Delete each approved site's readings (the only deletion route)

Target **one tenant + one site at a time**, using that tenant's own session.
The exact URL path is `/api/pilot/sites/<site_id>/readings`; the JSON
confirmation must be the exact string equal to the site id (no extra spaces,
case change or array/number type). The actor and tenant come only from the
session; body-supplied actor/tenant fields are ignored. If a site id contains
URL-special characters, percent-encode it in the URL path and keep the raw
exact string in `"confirm"`; if it contains JSON/shell-special characters,
build the JSON body with a JSON serializer instead of shell interpolation (the
synthetic examples below use plain names).

```bash
# Repeat only for each approved site belonging to this tenant.
SITE_ID="$SITE_A"
curl -sS -i -b "$COOKIES" -X DELETE "$BASE/api/pilot/sites/$SITE_ID/readings" \
  -H "Origin: $ORIGIN" -H "X-AtlasIQ-Token: $CSRF" -H 'Content-Type: application/json' \
  --data-binary "{\"confirm\":\"$SITE_ID\"}"
```

Expected success: HTTP `200` with
`{"status":"deleted","site_id":"<site_id>","deleted_count":N}` where `N`
matches the pre-deletion inventory count for that site. In the same immediate
transaction, all readings for that tenant+site are removed from
`pilot_readings` and a `pilot_audit` row is appended: `action="data_deletion"`,
`entity_id=<site_id>`, `detail={"site_id":..., "deleted_count":N, "deleted_at":...}`
(`detail.deleted_at` equals the row `at`; `actor` is the session email).
Other tenants' sites and other sites of the same tenant are untouched.

Failure handling (do not retry blindly):

| Result | Meaning | Operator action |
| --- | --- | --- |
| `422 {"error":"Deletion confirmation required","detail":"Send JSON {\"confirm\":\"<site_id>\"} with the exact site id from the URL; nothing was deleted."}` | Missing/mismatched/non-string confirmation or bodyless DELETE | Nothing was deleted. Fix the exact URL/body match; verify inventory before retrying. |
| `400 {"error":"Invalid request"}` / wrong content type / oversized / duplicate keys / malformed JSON | Malformed request; nothing was deleted | Fix JSON/headers; do not loop. |
| `403 {"error":"Same-origin authorization required. Reload the page."}` or Host error | Wrong/missing Host, Origin or CSRF | Refetch CSRF from `/pilot`, check exact `ORIGIN`/`BASE`; nothing was deleted. |
| `401` | Missing/expired/revoked pilot session or shared cookie used | Re-login with the correct pilot account; nothing was deleted. |
| `404 {"error":"No ingested readings for this site"}` | Missing, foreign-tenant, or already-deleted site; indistinguishable by design, with no audit side effect | Do not claim success. Confirm via own-tenant inventory/site id; a repeated delete is expected to return `404`. |
| `503` / `Storage unavailable; deletion was not confirmed` | Storage/audit transaction failed and rolled back | Stop. Nothing was confirmed deleted; preserve logs, check `ops_check.py`/service health, escalate per runbook. Do not hand-edit the DB. |

If the tenant has multiple approved sites, repeat the single DELETE for each
site id from the own-tenant inventory (for example `SITE_ID="$SITE_B"`). There
is no multi-site/tenant/account delete command; loop only over the explicitly
approved own-tenant site ids.

### Step 4.4 — Sign out and clean local working files

After verification in section 5, revoke the current session and remove the
local cookie jar:

```bash
curl -sS -b "$COOKIES" -X POST "$BASE/api/pilot/logout" \
  -H "Origin: $ORIGIN" -H "X-AtlasIQ-Token: $CSRF" -H 'Content-Type: application/json' \
  --data-binary '{}'
curl -sS -o /dev/null -w 'after_logout_session=%{http_code}\n' -b "$COOKIES" "$BASE/api/pilot/session"
rm -f "$COOKIES"
# Synthetic dry run only: remove temporary exports/audit JSON when no retention applies.
# For real data, keep/remove files only according to the approved retention/disposal decision.
```

Expected logout: `200 {"status":"signed_out"}` with cleared cookie;
`after_logout_session=401`. Logout revokes only the token presented by that
session; other active sessions/accounts are not closed by site deletion or by
this logout. For real data, never `rm` exported evidence until the approved
retention/disposal decision allows it; for synthetic dry runs remove
`$WORK_DIR` when finished.

## 5. Verification steps after deletion

Run these checks with the **same own-tenant session** before logout, then run
the read-only server-side check. Record exact observed values in the private
offboarding record (section 6), not in the repository.

1. **Product API checks — readings, sites, runway, repeat delete**

   ```bash
   curl -sS -b "$COOKIES" "$BASE/api/pilot/readings?site_id=$SITE_A"
   curl -sS -o /dev/null -w 'runway_after=%{http_code}\n' \
     -b "$COOKIES" "$BASE/api/pilot/sites/$SITE_A/runway"
   curl -sS -b "$COOKIES" "$BASE/api/pilot/sites"
   ```

   Expected after deleting `SITE_A`:
   - `GET /api/pilot/readings?site_id=$SITE_A` → `200` with `items: []`,
     `count: 0` (site-filtered list is empty; it does not 404).
   - `runway_after=404` with body `{"error":"No ingested readings for this site",...}`.
   - `GET /api/pilot/sites` omits `SITE_A`; any remaining own-tenant sites
     stay unchanged. Other tenants are unaffected.
   - Repeating the exact DELETE for `SITE_A` returns `404` with the same
     foreign/missing shape and adds **no** audit row; do not retry expecting
     `200`.

2. **Export check after deletion**

   ```bash
   curl -sS -o "$WORK_DIR/tenant-readings-after.csv" -w 'export_after=%{http_code}\n' \
     -b "$COOKIES" "$BASE/api/pilot/export.csv"
   ```

   Expected: `404` (`{"error":"No ingested readings found for export"}`) when
   the tenant has no remaining readings; if other own-tenant sites remain,
   `200` with CSV containing only those remaining sites and no deleted site
   rows. Remember this call itself appends a `data_export_all` audit row when
   it succeeds (and does not create an export audit row on `404`).

3. **Audit disclosure check (confirms what deletion did NOT erase)**

   ```bash
   curl -sS -b "$COOKIES" \
     -o "$WORK_DIR/tenant-audit-after.json" -w 'audit_after_http=%{http_code}\n' \
     "$BASE/api/pilot/audit"
   ```

   Expected: `200` with own-tenant `items` and `auth_entries`. In `items`
   (newest first) confirm:
   - A `data_deletion` row exists with `entity_id` equal to the deleted site id,
     `detail.site_id`, `detail.deleted_count` matching the DELETE response, and
     `detail.deleted_at` equal to the row `at`; actor/tenant are from the
     session.
   - **Prior `reading_manual` / `reading_csv_import` rows remain** for the
     deleted readings, including reading ID/snapshot values/metrics/actor
     email/source/timestamps and input hash. Their detail includes
     `site_id`, `actor`, `source`, `imported_at`, `measured_at`,
     `fuel_level_l`, `burn_lph`, `reserve_l`, `reading` snapshot and
     `reading_sha256`. This is expected: **site-reading deletion is not erasure
     of historical audit snapshots.**
   - `data_export_all` / `data_export` rows remain (including the pre-deletion
     export and any successful post-deletion export).
   - `auth_entries` still show tenant account events such as `tenant_created`,
     `user_created`, `login_succeeded`, `session_revoked`; no password or raw
     session token is present. Deleting readings did not remove or close the
     account, user, session rows or auth audit.

4. **Read-only data/audit check**

   ```bash
   python scripts/ops_check.py --data-dir "$ATLASIQ_DATA_DIR"
   ```

   Expected: exit `0`, `"healthy": true`, every existing DB `"integrity": "ok"`;
   `pilot.sqlite3` `readings_by_tenant` has no key for a fully deleted tenant
   (or shows only remaining counts for a partially offboarded tenant), while
   `audit_by_tenant` still includes the tenant's historical audit count and
   `pilot_audit_count` has not dropped; `pilot_readings_count` decreased by the
   summed `deleted_count`s; `auth.sqlite3` `tenants_count`, `users_count`,
   `sessions_count` and `auth_audit_count` are unchanged by reading deletion.
   `recent_pilot_audit` shows redacted `actor_ref` values and the deletion
   action/entity id. If exit `1`/unhealthy or integrity fails, stop, preserve
   files/logs and escalate; do not repair by hand.

5. **If a backup snapshot was taken** (section 4.2), verify its receipt and
   manifest independently and record the manifest `created_at`, per-file
   `sha256`, `integrity: "ok"`, `encrypted: false`, destination/approval
   reference and storage location outside the repo. If an approved restore
   drill is required, use the isolated `pilot_backup restore --backup-dir ...
   --target-dir <new-path>` + `ops_check.py` check above; never restore over
   live data and never represent a local synthetic restore as an encrypted,
   offsite or hosted recovery proof.

6. **Disclosure to requester/approver (truthful wording):** state exactly which
   tenant sites were deleted, the `deleted_count` per site, the date/time AWST,
   and that **current readings/exports no longer include them**, while
   **historical pilot audit rows (including reading snapshots), auth/account
   records, previously exported files and any backup snapshots remain**; no
   account closure, audit redaction, backup destruction or encryption-at-rest
   claim is made. If full tenant/account erasure is requested, say it is
   **not supported by current tools** and escalate for a separately approved
   decision/procedure; do not mark that part complete.

## 6. Private offboarding record template (synthetic example only)

Keep the completed record in the approved private location outside the repo.
Do not include passwords, cookies, tokens, customer readings, real emails or
raw customer files in the repo/chat. Illustrative synthetic values:

```text
Recorded at (AWST): 2026-12-20T00:30+08:00
Operator: <approved operator>
Approval reference (private): <G01/G12/offboarding approval reference>
Environment: local synthetic dry run | approved production (G02 cleared)
Tenant id/label: ten_0123456789abcdef / "Synthetic Operator" (fictional)
Approved sites deleted: synthetic-site-a (deleted_count=2), synthetic-site-b (deleted_count=1)
Export file/location/hash/recipient: <private path>, sha256 <hash>, approved recipient
Pre-deletion audit saved: <private path> (contains confidential snapshots/emails)
Backup snapshot (optional): manifest created_at <UTC>, encrypted: false, destination approval ref <...>, manifest sha256 <...>
Post-deletion checks: readings list empty/0; runway 404; repeat DELETE 404 no new audit; sites omit deleted sites; export 404/remaining-only; audit has data_deletion + prior reading snapshots + auth entries; ops_check healthy true integrity ok; reading count decreased by 3; audit/auth counts retained
Disclosure given: deletion is per-site readings only; prior audit snapshots, auth/account records, exports and backups are NOT erased; no account closure/encryption claim
Pending founder/legal decisions: retention windows (all classes) NOT decided; account closure/tenant-user deletion NOT implemented (A43 per-user disable/reset does not erase accounts); audit snapshot redaction NOT decided; backup destruction/encryption NOT decided
Session closed: own session logout 200 signed_out; after_logout_session=401; local cookie jar removed; other sessions/accounts remain
```

## 7. Command/flag verification against `origin/main` at `0e50d7f`

| Documented command/flag/route | Exists in code at |
| --- | --- |
| `pilot_backup backup --data-dir --backup-dir`, `restore --backup-dir --target-dir`; receipt fields `manifest`, `created_at`, `encrypted: false`, `files.sha256/size_bytes/integrity/table_count/user_version`; existing/tampered/missing refusal; `Pilot database operation failed:` | `corridor_lifeline/pilot_backup.py` (`main`, `backup_pilot_data`, `restore_pilot_data`, `_read_manifest`, `_write_manifest`) |
| `pilot_admin --data-dir ... create-tenant --name`, `create-user --tenant-id --email --role {member,admin}`, `reset-password`/`change-password --tenant-id --email`, `disable-user --tenant-id --email`, `enable-user --tenant-id --email`; hidden password prompts (min 12); tenant-scoped lifecycle; no list/delete/tenant-wide force-logout/UI | `corridor_lifeline/pilot_admin.py` (`main`, `_new_password`), `corridor_lifeline/tenant_auth.py` (`create_tenant`, `create_user`, `authenticate`, `revoke_session`, `reset_password`, `disable_user`, `enable_user`), [a43-account-lifecycle-ops.md](a43-account-lifecycle-ops.md) |
| `DELETE /api/pilot/sites/{site_id}/readings` with `{"confirm":"<site_id>"}`; `200 {"status":"deleted","site_id",...,"deleted_count":N}`; `422` confirmation required; `404` `No ingested readings for this site`; `503` rolled back; `data_deletion` audit detail/actor/tenant; prior snapshots retained; repeat delete 404 no audit; cross-tenant isolation; no bulk/tenant/account delete | `corridor_lifeline/mining_server.py` (`do_DELETE`, `pilot_delete_site_readings`, `_handle_get`, `_handle_post`), `corridor_lifeline/pilot_data.py` (`PilotStore.delete_site_readings`, `insert_readings`, `export_readings`, `list_audit`), `corridor_lifeline/fuel_ingestion.py` (`audit_record`); tests `tests/test_pilot_http.py`, `tests/test_backend_contract.py` |
| `GET /api/pilot/export.csv`, `/api/pilot/sites/{site_id}/export.csv`; `GET /api/pilot/audit`; `GET /api/pilot/sites`; `GET /api/pilot/readings?site_id=`; `GET /api/pilot/session`; `POST /api/pilot/login`; `POST /api/pilot/logout`; `GET /pilot` CSRF meta; `GET /api/ready`; cookie flags/TTL 12 h; origin/CSRF/Host checks | `corridor_lifeline/mining_server.py` (`_handle_get`, `_handle_post`, `pilot_export`, `pilot_audit`, `pilot_list_sites`, `pilot_list_readings`, `pilot_logout`, `pilot_cookie`, `readiness_status`), `corridor_lifeline/tenant_auth.py` (`_SESSION_TTL`, `resolve_session`, `revoke_session`), `corridor_lifeline/dashboard_assets/pilot.html` (`atlasiq-token` meta) |
| `scripts/atlasiq` commands `login --email [--password-stdin]`, `logout`, `export [--site SITE] [-o FILE] [--json]`, `audit --json`, `sites --json`; env `ATLASIQ_URL`, `ATLASIQ_SESSION_FILE`; no delete subcommand | `scripts/atlasiq` (`build_parser`, `cmd_login`, `cmd_logout`, `cmd_export`, `cmd_audit`, `cmd_sites`), `cli/SKILL.md` |
| `scripts/ops_check.py --data-dir --limit` (1–200, default 20); read-only `mode=ro`; fields `healthy`, `integrity`, `pilot_readings_count`, `pilot_audit_count`, `readings_by_tenant`, `audit_by_tenant`, `tenants_count`, `users_count`, `sessions_count`, `auth_audit_count`, redacted `recent_pilot_audit`; no network/writes | `scripts/ops_check.py` (`main`, `build_report`, `_inspect_auth`, `_inspect_pilot`, `_actor_ref`) |
| `mining.sqlite3`/`auth.sqlite3`/`pilot.sqlite3` separation; `pilot_admin`/pilot routes do not expose tenant/account deletion; no encrypted offsite/cloud restore | `docs/pilot-api-wiring.md`, `docs/ops-monitoring-runbook.md`, `docs/pilot-claims-register.md` C12/C14, `docs/agent-team/founder-gates.md` G09/G12, `docs/agent-team/CONTINUATION-ACCEPTANCE.md` gates 2–3 |
| Audit local hash-chain tamper-evidence (`prev_hash`/`entry_hash`, legacy empty-only backfill, edited-row/link/id-gap detection); retention/redaction still absent | `corridor_lifeline/pilot_data.py` (`_ensure_audit_chain`, `_append_audit_locked`, `verify_audit_chain`, `list_audit`), `corridor_lifeline/tenant_auth.py` (`audit_entry_hash`, `verify_chain_rows`, `_ensure_audit_chain`, `verify_audit_chain`, `audit_for_tenant`); `tests/test_a27_security_p2_hardening.py` (`test_p2_8_*`); [a27-security-p2-hardening.md](a27-security-p2-hardening.md) |

All relative links in this document were checked to resolve from this
directory. No production code, test, frontend/UI, deployment, DNS, secret,
spend, signup, provider call or buyer communication was changed or performed by
A38; no real customer data was used.
