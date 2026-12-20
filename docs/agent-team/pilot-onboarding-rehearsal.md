# Synthetic pilot onboarding rehearsal (A41 evidence; A71 refresh)

**Status:** local, disposable, **synthetic-only** operator rehearsal and refreshed step guide for [pilot-onboarding-backend-checklist.md](../pilot-onboarding-backend-checklist.md) on a loopback pilot-only server. This is **NOT hosted/Render, TLS, 512 MB capacity, encrypted/offsite backup, multi-instance or production readiness proof**, and it is not pilot, customer-data or commercial approval. No real customer data, customers, licences or revenue are involved or implied; every identity/site/CSV below is **synthetic/fictional example data**.

- **A41 historical rehearsal run:** 2026-12-20 07:38:42–07:38:57 AWST (about 15 s for the server/curl/CLI/backup flow; extra component-test time recorded below). Code tree `origin/main` at `0b7e7c367087f3dcf945c41d1333616224ba9b84` (A27 DONE) plus A41 RESUME docs `b88021e345fbf33f917a709244b1b8955575ea9d` (docs only). A41 captured 62 steps, 0 failures, 0 backend bugs/BLOCKED; one checklist wording mismatch was later fixed by A44. All `Actual` timings/outputs retained below are **A41 historical observations** on that old tree, not a new A71 run.
- **A71 docs-only refresh (2026-12-20):** audited this document against current `origin/main` at A71 claim `5d6bf3951aedf6a02d944047bafd74dbfd8ba607` (includes A70 feature `e6a97e3`, A72/A73 claims, A65–A67 DONE, and A43/A45/A49/A50/A62/A65–A67 code/evidence), then rebased onto `origin/main` `050c9f8` (A68 runway-first options DONE `cb6cb6f`/`050c9f8`, A72/A73 DONE, A74 claim; no route removals/renames). Refreshed commands, routes and expected behaviour for **A43** account lifecycle ops, **A45** pagination, **A49/A65** duplicate/concurrent CSV import semantics, **A50** JSON CSRF bootstrap, **A62** CLI error paths, **A65–A67** proof context and **A68** current runway `headline`/`options` output. **A71 did not re-execute the interactive curl/CLI/backup/restore rehearsal**; changed steps are marked `A71 source/test-verified; runtime not re-run` and no new timing/count was invented. Any runtime result not present in A41 or verified from current code/tests is **unverified**.
- **Runtime used by A41:** project Python `3.12.16`; Node `v24.22.1` on `PATH`; loopback `127.0.0.1`, server port `58107` (isolated restored app port `58857`).
- **Disposable data (A41 historical):** temp directory `/private/.../a41-onboarding-ne690so_` containing only `data/`, `backup-baseline/`, `backup-post/`, `restore-target/`, `cli/`, a private cookie jar and synthetic exports/DBs; removed after the run. Synthetic identity: `synthetic-pilot@example.invalid` / tenant `ten_552edf2b9362bc06` (`"Synthetic Operator A"`) / user `usr_27031ae53c167328` (role `admin`). The generated synthetic password was answered only at hidden prompts and is not recorded here or in logs/secrets.
- **Scope discipline:** A41 wrote this evidence file plus `AGENT-COMMS.md` and `TASK-BOARD.md` row 47. A71 refreshed **only** this doc + `AGENT-COMMS.md` + `TASK-BOARD.md` row 77. No production code, tests, frontend/UI, styles/templates, deployment, DNS/TLS/secret change, spend, signup, provider call, package install, buyer contact or sending was made by A71; A68/A69/A70 lane files/rows were not edited by A71 (their landed commits on `origin/main` are only cited where current behaviour is described).

## Jaydeane-only gates — listed once (not executed by this rehearsal)

No step below performs and no local synthetic result approves any of these. They are listed once here and referenced elsewhere as **Jaydeane-only gates**:

- **Buyer approval:** Jaydeane alone approves any buyer/pilot contact, exact list/drafts, real identity or real customer data; no buyer sending/contact occurs here.
- **Deployment, DNS and secrets:** production hosting/Render actions, deployment/rollback, DNS/TLS/custom-domain changes, host secret values/rotation and real-host `ATLASIQ_PILOT_ONLY=true` verification.
- **Pricing:** prices, commercial terms, discounts, licences/endorsements or contract commitments are not decided or implied here.
- **Retention decisions:** retention periods, audit/backup expiry, account/tenant closure/erasure, encryption/key custody/offsite backup and legal/privacy policy decisions.
- **Codex frontend:** frontend/UI work, account-management screens and final frontend acceptance remain with Codex/Jaydeane; no frontend/UI/styles/templates were changed.

**Result in one line:** A41 completed its historical local synthetic flow on the old tree (62 captured steps, 0 failures, 0 backend bugs/BLOCKED; one checklist wording mismatch fixed later by A44). A71 refreshes the steps/commands/routes to current backend behaviour and proof context; it makes **no new live rehearsal run claim**, and runtime-dependent steps not re-run are labelled accordingly. No production fix was made in A71.

## 1. How the rehearsal was run and what is redacted

- A41 commands ran with the project Python venv and Node on `PATH`, `PYTHONDONTWRITEBYTECODE=1`, `OPENAI_API_KEY=''`, `OPENAI_MODEL=''`, and `ATLASIQ_DATA_DIR` pointing at the disposable temp directory; `BASE`/`ORIGIN` were `http://127.0.0.1:58107`; the server was pilot-only with blank shared token/public origin (section 2).
- A71 refresh basis: static code/docs/tests audit on current `origin/main`; every route/command cited below is verified against source/parser/help/tests (exact counts in A71 DONE). All commands/examples use synthetic placeholder identities; no customer, licence or price is invented.
- Hidden password prompts (Steps 2.2, 2.4, 3.1, 4.5, 8.3 isolated login) require a terminal at runtime; A41 drove them through a pseudo-terminal with a generated synthetic password and redacted terminal output so no password, cookie value or CSRF token appears below. The CLI also supports `login --password-stdin` for operator automation; still never pass a password in argv, environment, logs or chat.
- A41 appended curl `-w '\nHTTP %{http_code}\n'` to GET checks only to capture status in evidence; endpoint/method/headers/body were unchanged. Every A41 duration below is wall time around that old-tree command; A71 measured no new timings.
- Temporary files, cookie jar and disposable data/backup/restore directories were deleted after A41. No customer/test data is committed; do not paste cookies, CSRF tokens, passwords or real readings into docs, logs, tickets or chat.

## 2. Start, prechecks and local harness (Steps 1.1–1.4)

### Step 1.1 — Start disposable pilot-only loopback server

```bash
export ATLASIQ_DATA_DIR="/absolute/private/temp/a41-onboarding-.../data"
mkdir -p "$ATLASIQ_DATA_DIR" && chmod 700 "$ATLASIQ_DATA_DIR"
export BASE="http://127.0.0.1:58107"
export ORIGIN="$BASE"
ATLASIQ_PILOT_ONLY=true ATLASIQ_ACCESS_TOKEN='' ATLASIQ_PUBLIC_ORIGIN='' \
  OPENAI_API_KEY='' OPENAI_MODEL='' \
  python -m corridor_lifeline.mining_server --host 127.0.0.1 --port 58107
```

- **Expected:** process stays running; loopback pilot-only server becomes ready.
- **Actual:** startup banner `AtlasIQ synthetic mining demo: http://127.0.0.1:58107`;
  `/api/ready` returned `200` in **233.4 ms**:
  `{"service":"AtlasIQ","status":"ready","mode":"pilot","checks":{"auth_store":"ok","pilot_store":"ok","ledger":"not_checked"}}`.
- **Later graceful stop:** exit code `0` in **181.2 ms** after final logout
  (server terminal also received the expected structured 404/401 error logs
  for deliberate negative probes below).

### Step 1.2 — Health, readiness, pilot-only gating and CSRF bootstrap

```bash
curl -sS "$BASE/api/health"
curl -sS -i "$BASE/api/ready"
curl -sS -o /dev/null -w 'legacy_sites=%{http_code}\n' "$BASE/api/v1/sites"
curl -sS -o /dev/null -w 'office=%{http_code}\n' "$BASE/office/"
curl -sS -o /dev/null -w 'pilot_session_without_cookie=%{http_code}\n' "$BASE/api/pilot/session"
curl -sS -o /dev/null -w 'pilot_page=%{http_code}\n' "$BASE/pilot"
CSRF="$(curl -sS "$BASE/api/pilot/csrf" | python3 -c 'import json,sys; print(json.load(sys.stdin)["csrf_token"])')"
test -n "$CSRF" || echo 'No CSRF token found; do not proceed'
# HTML meta fallback still exists for older servers:
# CSRF="$(curl -sS "$BASE/pilot" | sed -n 's/.*<meta name="atlasiq-token" content="\([^"]*\)".*/\1/p')"
```

- **Expected (current backend):** health `200` synthetic liveness; `/api/ready` `200 status:"ready"`, `mode:"pilot"`, `checks.auth_store` and `checks.pilot_store` "ok", `ledger:"not_checked"`; `legacy_sites=404`, `office=404`, `pilot_session_without_cookie=401`, `pilot_page=200`; `GET /api/pilot/csrf` returns `200 {"csrf_token":"<redacted>"}` — the same origin-bound token as the `/pilot` HTML `atlasiq-token` meta tag, no cookie/Set-Cookie/auth/CSRF required, security headers/no-store, query strings ignored, bad Host generic `403`; token alone is not auth. HTML meta fallback remains for older servers/CLI fallback.
- **Actual (A41 historical on old tree; durations in ms):** health **24.0** `200 {"service":"AtlasIQ mining demo","status":"ok","mode":"synthetic"}`; ready **13.4** `200 {"service":"AtlasIQ","status":"ready","mode":"pilot","checks":{"auth_store":"ok","pilot_store":"ok","ledger":"not_checked"}}`; gating block **35.6** `legacy_sites=404, office=404, pilot_session_without_cookie=401, pilot_page=200`; CSRF check **13.1** `csrf_present=yes` (token not printed; A41 extracted `/pilot` meta, not `/api/pilot/csrf`).
- **A71 verification:** `/api/pilot/csrf` exists in `corridor_lifeline/mining_server.py` (`_handle_get`) and is tested by `tests/test_a50_csrf_bootstrap.py` and `tests/test_a52_cross_lane_integration.py`; refreshed JSON bootstrap step is **A71 source/test-verified, runtime not re-run**. Do not invent a new `/api/pilot/csrf` timing.
- **Failure action:** `/api/ready` `503 not_ready` → required auth/pilot store table missing/unreadable, closing, or wrong data dir; stop and check `scripts/ops_check.py --data-dir "$ATLASIQ_DATA_DIR" --limit 5`, do not hand-create schemas. Legacy path `200/401/403` instead of `404` → pilot-only mode/Host mismatch; stop. Missing CSRF token or `/api/pilot/csrf` failure → do not POST; verify Host/server; never log the token.

### Step 1.3 — Local loopback load/smoke harness (default + optional larger)

```bash
python scripts/load_check.py
python scripts/load_check.py --concurrency 8 --rounds 10 --timeout 30
```

- **Expected (checklist):** exit `0`; `ok:true`, `pilot_only:true`,
  `synthetic_data_only:true`, 0 errors; default 44 requests, optional larger
  408 requests. Local loopback only; not hosted capacity proof.
- **Actual:**
  - Default (**774.4 ms**): exit `0`; `ok:true`, `pilot_only:true`,
    `synthetic_data_only:true`; **44 requests, 0 errors**; latency totals
    p50 **1.479 ms**, p95 **68.462 ms**, p99/max **70.894 ms**.
  - Larger 8×10 (**1,041.3 ms**): exit `0`; same flags; **408 requests,
    0 errors**; latency totals p50 **4.291 ms**, p95 **13.921 ms**,
    p99 **113.243 ms**, max **131.455 ms**.

### Step 1.4 — Cloud/HTTPS Host + Origin policy component tests (local only)

```bash
PYTHONDONTWRITEBYTECODE=1 OPENAI_API_KEY='' OPENAI_MODEL='' \
  python -m unittest tests.test_cloud_server tests.test_pilot_only_gating -v
```

- **Expected (checklist A26):** 29 tests OK.
- **Actual:** exit `0`; **Ran 29 tests in 7.733s — OK** (command wall time
  **7,913.6 ms**). No deployment, DNS or secret changes.

## 3. Provision tenant/user and verify read-only (Steps 2.1–2.3)

### Step 2.1 — Create synthetic tenant

```bash
python -m corridor_lifeline.pilot_admin --data-dir "$ATLASIQ_DATA_DIR" \
  create-tenant --name "Synthetic Operator A"
```

- **Expected:** exit `0`; JSON `ten_<16 hex>` and name.
- **Actual (156.8 ms):** exit `0`;
  `{"tenant_id":"ten_552edf2b9362bc06","name":"Synthetic Operator A"}`.
  (`TENANT_ID=ten_552edf2b9362bc06` used below.)

### Step 2.2 — Create synthetic user via hidden double password prompt

```bash
python -m corridor_lifeline.pilot_admin --data-dir "$ATLASIQ_DATA_DIR" \
  create-user --tenant-id "$TENANT_ID" \
  --email "synthetic-pilot@example.invalid" --role admin
```

- **Expected:** hidden prompts `Pilot password (minimum 12 characters):` and
  `Repeat password:`; exit `0`; JSON user id/tenant/email lowercase/role.
- **Actual (176.4 ms):** prompts appeared in that order; exit `0`;
  `{"user_id":"usr_27031ae53c167328","tenant_id":"ten_552edf2b9362bc06","email":"synthetic-pilot@example.invalid","role":"admin"}`.
  Password was supplied at hidden prompts only and is not recorded.

### Step 2.3 — Read-only provisioning check

```bash
python scripts/ops_check.py --data-dir "$ATLASIQ_DATA_DIR" --limit 5
```

- **Expected:** exit `0`; `healthy:true`; integrity `ok`; tenants/users ≥1;
  recent auth audit has `tenant_created` and `user_created`; flag state labels
  only.
- **Actual (37.3 ms):** exit `0`;
  - `healthy:true`; all three present DBs (`auth.sqlite3`, `pilot.sqlite3`,
    `mining.sqlite3`) `integrity:"ok"`.
  - `auth.sqlite3`: `tenants_count:1`, `users_count:1`, `sessions_count:0`,
    `active_sessions:0`, `auth_audit_count:2`; `recent_auth_audit` shows
    `user_created` and `tenant_created` with detail omitted.
  - `pilot.sqlite3`: `pilot_readings_count:0`, `pilot_audit_count:0`,
    `readings_by_tenant:{}`, `audit_by_tenant:{}`.
  - `mining.sqlite3`: `tables_count:18`, `integrity:"ok"`.
  - `flags` reported `ATLASIQ_PILOT_ONLY:"unset (default false)"` and
    `ATLASIQ_CLOUD_AUTO_AI:"unset (default false)"` because the server's
    pilot-only flag was passed inline only to the server process, not exported
    into the operator shell (**friction recorded in section 12**).

### Step 2.4 — Operator account lifecycle operations (A43; CLI-only; current backend; A71 source/test-verified, not re-run)

These commands extend the A43 operator CLI; they require `--tenant-id` and `--email` and read new passwords only from hidden `getpass` prompts (never CLI argv/env/logs/JSON). A41 did not run them (A43 landed later). Use only the synthetic account in a local disposable DB.

```bash
# Password reset/change (alias: change-password); revokes all sessions for that user:
python -m corridor_lifeline.pilot_admin --data-dir "$ATLASIQ_DATA_DIR" \
  reset-password --tenant-id "$TENANT_ID" --email "synthetic-pilot@example.invalid"
# Disable user (generic login denial, revokes all sessions for that user):
python -m corridor_lifeline.pilot_admin --data-dir "$ATLASIQ_DATA_DIR" \
  disable-user --tenant-id "$TENANT_ID" --email "synthetic-pilot@example.invalid"
# Re-enable user (restores existing password; idempotent if already active):
python -m corridor_lifeline.pilot_admin --data-dir "$ATLASIQ_DATA_DIR" \
  enable-user --tenant-id "$TENANT_ID" --email "synthetic-pilot@example.invalid"
```

- **Expected outputs (no secrets):** reset prompts `New pilot password (minimum 12 characters):` and `Repeat new password:`, then JSON `{"status":"password_reset","user_id":"...","tenant_id":"...","email":"...","sessions_revoked":N}`; disable returns `{"status":"disabled","user_id":"...","tenant_id":"...","email":"...","already_disabled":bool,"sessions_revoked":N}`; enable returns `{"status":"enabled","user_id":"...","tenant_id":"...","email":"...","already_enabled":bool,"sessions_revoked":N}`. Reset/disable clear lockout counters and revoke all sessions for that user; disable makes correct/wrong login return generic `401 {"error":"Invalid email or password"}` until re-enabled; enable restores the existing password. Wrong tenant/email or cross-tenant target exits `2` with generic `Not changed: User not found` and changes nothing.
- **Limits/scope:** operator CLI only; no HTTP admin route, no frontend account-management screen/Codex UI, no tenant/account deletion/closure/erasure, no self-service reset-token/email, no tenant-wide force-logout-all. Password/hash/tokens stay local and are never printed. Source: `corridor_lifeline/pilot_admin.py`, `corridor_lifeline/tenant_auth.py`, [a43-account-lifecycle-ops.md](a43-account-lifecycle-ops.md), `tests/test_pilot_account_lifecycle_ops.py`.
- **Gate:** any real identity/account lifecycle is covered by the **Jaydeane-only gates** above; local synthetic dry run only here.

## 4. Sign in and verify session (Steps 3.1–3.2)

### Step 3.1 — Fetch fresh JSON CSRF and log in through `/api/pilot/login`

```bash
CSRF="$(curl -sS "$BASE/api/pilot/csrf" | python3 -c 'import json,sys; print(json.load(sys.stdin)["csrf_token"])')"
test -n "$CSRF" || echo 'No CSRF token found; do not proceed'
python3 -c 'import getpass,json; print(json.dumps({"email":"synthetic-pilot@example.invalid","password":getpass.getpass("Pilot password: ")}))' \
  | curl -sS -i -c "$COOKIES" -X POST "$BASE/api/pilot/login" \
      -H "Origin: $ORIGIN" -H "X-AtlasIQ-Token: $CSRF" -H 'Content-Type: application/json' \
      --data-binary @-
# Older-server HTML fallback: /pilot meta name="atlasiq-token" holds the same token.
```

- **Expected (current backend):** JSON bootstrap `/api/pilot/csrf` is the primary A50 path (same token as `/pilot` meta); login `200` with `{"status":"authenticated","principal":{...}}`; `Set-Cookie: atlasiq_pilot_session=<opaque>; HttpOnly; SameSite=Strict; Path=/; Max-Age=43200` (adds `Secure` only under HTTPS public origin). Cookie jar is outside repo/private. A67 evidence proves session expiry boundary and logout invalidation; A43 reset/disable revoke all user sessions; A62 CLI error paths are separate in Step 4.6.
- **Actual (A41 historical on old tree):** **116.5 ms**; hidden `Pilot password:` prompt; HTTP `200`; `Set-Cookie` as above; body `{"status":"authenticated","principal":{"user_id":"usr_27031ae53c167328","tenant_id":"ten_552edf2b9362bc06","email":"synthetic-pilot@example.invalid","role":"admin"}}`; cookie value not logged. A41 used `/pilot` meta extraction; A71 refreshed to JSON `/api/pilot/csrf` (source/test-verified, runtime not re-run).
- **Source:** `corridor_lifeline/mining_server.py` (`pilot_get` `/api/pilot/session`, `_handle_get` `/api/pilot/csrf`, `_handle_post` `/api/pilot/login`, `pilot_cookie`); `corridor_lifeline/tenant_auth.py` (`_SESSION_TTL = 12*3600`, expiry/logout revocation); `scripts/atlasiq` (`_csrf_token` JSON primary + `/pilot` HTML fallback); `tests/test_a50_csrf_bootstrap.py`, `tests/test_auth_hardening.py`, `tests/test_pilot_account_lifecycle_ops.py`, `tests/test_pilot_cli_error_paths.py`.
- **Gate:** non-local/deployed origin is covered by the **Jaydeane-only gates** above; local synthetic loopback only here.

### Step 3.2 — Confirm session

```bash
curl -sS -w "\nHTTP %{http_code}\n" -b "$COOKIES" "$BASE/api/pilot/session"
```

- **Expected:** `200 {"principal":{...}}`.
- **Actual (12.8 ms):** HTTP `200`;
  `{"principal":{"user_id":"usr_27031ae53c167328","tenant_id":"ten_552edf2b9362bc06","email":"synthetic-pilot@example.invalid","role":"admin"}}`.

## 5. Load synthetic data (Steps 4.0–4.5)

### Step 4.0 — Baseline coherent backup before any reading

```bash
export BACKUP_BASELINE="$WORK_DIR/backup-baseline"
python -m corridor_lifeline.pilot_backup backup \
  --data-dir "$ATLASIQ_DATA_DIR" --backup-dir "$BACKUP_BASELINE"
```

- **Expected:** exit `0`; receipt `backup_dir`, `manifest:"manifest.json"`,
  `created_at`, `encrypted:false`, `files` for required auth/pilot (+mining if
  present) with `sha256`, `size_bytes`, `integrity:"ok"`, `table_count`,
  `user_version`; private modes; manifest no credentials/emails/readings/audit
  rows.
- **Actual (44.6 ms):** exit `0`; `manifest:"manifest.json"`,
  `encrypted:false`, `created_at:"2026-12-19T23:38:54.913361+00:00"`.
  - `auth.sqlite3`: `integrity:"ok"`, `size_bytes:40960`, `table_count:5`,
    `user_version:0`, `sha256:bb8184c016154d805a2124ba38c454c2bc4c1d321d0c76be600d0780cb0000d1`.
  - `mining.sqlite3`: `integrity:"ok"`, `size_bytes:151552`,
    `table_count:18`, `user_version:0`,
    `sha256:9886bf005f381c795795efd832ffeba18ce115eb8c23db7b33326268432ab2ce`.
  - `pilot.sqlite3`: `integrity:"ok"`, `size_bytes:28672`, `table_count:3`,
    `user_version:0`,
    `sha256:ba432f539760dfd358974b7580587a5115c07c974a0e72e2db8cbe07c177c342`.
  - Directory mode `0o700`; files and `manifest.json` mode `0o600`; manifest
    text did **not** contain the synthetic email or password.
  - This is **unencrypted** (`encrypted:false`) local synthetic evidence, not
    an approved offsite/encrypted backup.

### Step 4.1 — Empty/unknown-data baseline before any reading

```bash
curl -sS -w "\nHTTP %{http_code}\n" -b "$COOKIES" "$BASE/api/pilot/sites"
curl -sS -w "\nHTTP %{http_code}\n" -b "$COOKIES" "$BASE/api/pilot/sites/synthetic-never-seen/runway"
curl -sS -w "\nHTTP %{http_code}\n" -b "$COOKIES" "$BASE/api/pilot/export.csv"
```

- **Expected:** sites `200 {"items":[],"count":0}`; unknown runway
  `404 {"error":"No ingested readings for this site"}`; empty all-sites export
  `404 {"error":"No ingested readings found for export"}`.
- **Actual:**
  - Sites (**12.7 ms**): HTTP `200`, `{"items":[],"count":0}`.
  - Unknown runway (**12.9 ms**): HTTP `404`,
    `{"error":"No ingested readings for this site","request_id":"..."}`.
  - Empty export (**12.9 ms**): HTTP `404`,
    `{"error":"No ingested readings found for export","request_id":"..."}`.

### Step 4.2 — Add one manual synthetic reading

```bash
MEASURED_AT="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
curl -sS -i -b "$COOKIES" -X POST "$BASE/api/pilot/readings" \
  -H "Origin: $ORIGIN" -H "X-AtlasIQ-Token: $CSRF" -H 'Content-Type: application/json' \
  --data-binary "{\"site_id\":\"synthetic-site-a\",\"measured_at\":\"$MEASURED_AT\",\"tank_capacity_l\":500000,\"fuel_level_l\":185000,\"burn_lph\":4200,\"reserve_l\":50000}"
```

- **Expected (current docs/code):** `201` with top-level `reading`+`audit`; tenant/actor from session (`synthetic-pilot@example.invalid` / `ten_552edf2b9362bc06`); `source:"manual"`; `id` starts `rd_`; for these synthetic values `reading.runway.hours_to_reserve:32.14`, `hours_to_empty:44.05`, `already_below_reserve:false`; **the POST response `audit` object has no `action` key** (it is the `audit_record` snapshot plus `reading_id`); the persisted row returned later by `GET /api/pilot/audit` carries `"action":"reading_manual"` and `entity_id` equal to the reading id. A44 corrected the checklist wording to match this current code.
- **Actual (A41 historical on old tree; 16.2 ms):** HTTP `201`; `reading.id:"rd_29a4286d8a43447661f6ffc9"`, tenant/actor/source/manual fields and runway values as above; `audit` had `actor`, `source`, `site_id`, timestamps, metrics, `reading` snapshot, `reading_sha256`, `reading_id` and **no `action` key**. Persisted `reading_manual` action confirmed later via audit API. This historical response shape still matches current `tests/test_pilot_http.py` / `tests/test_backend_contract.py`; A71 did not re-run the step.
- **Source:** `corridor_lifeline/mining_server.py` (`pilot_add_reading`, `_handle_post` `/api/pilot/readings`), `corridor_lifeline/fuel_ingestion.py` (`validate_reading`, `runway`, `audit_record`), `corridor_lifeline/pilot_data.py` (`insert_readings`, `list_audit`).

### Step 4.3 — Import synthetic CSV atomically; duplicate re-import semantics (A49/A65)

```bash
CSV_FILE="$(mktemp)"
cat > "$CSV_FILE" <<'CSV'
site_id,measured_at,tank_capacity_l,fuel_level_l,burn_lph,reserve_l,next_delivery_at,next_delivery_l,delivery_confirmed
synthetic-site-b,2026-12-18T06:00:00+08:00,500000,100000,3000,40000,,,
CSV
curl -sS -i -b "$COOKIES" -X POST "$BASE/api/pilot/readings/import" \
  -H "Origin: $ORIGIN" -H "X-AtlasIQ-Token: $CSRF" -H 'Content-Type: text/csv; charset=utf-8' \
  --data-binary "@$CSV_FILE"
# Optional A49 duplicate re-import check with the same synthetic CSV (same tenant):
curl -sS -i -b "$COOKIES" -X POST "$BASE/api/pilot/readings/import" \
  -H "Origin: $ORIGIN" -H "X-AtlasIQ-Token: $CSRF" -H 'Content-Type: text/csv; charset=utf-8' \
  --data-binary "@$CSV_FILE"
rm -f "$CSV_FILE"
```

- **Expected first import:** `201 {"imported":1,"sites":["synthetic-site-b"],"readings":[...],"row_errors":[],"duplicates":[]}`; the fixture timestamp is in the past, so it is stale when queried later. Invalid rows/malformed CSV still return generic `422` `CSV contains row errors; no rows imported` with `imported:0` and nothing stored; wrong type/encoding/size returns `400`; parser failures are atomic.
- **A49 duplicate re-import semantics (current backend; A71 source/tests-verified; runtime not re-run in A71):** an exact duplicate row for the same tenant (same `site_id`, UTC instant, values and normalized delivery fields; timezone/formatting equivalents count) is skipped inside the same `BEGIN IMMEDIATE` transaction as inserts. Re-uploading the same CSV returns `201` with `imported:0`, `sites:[]`, `readings:[]`, `row_errors:[]`, and `duplicates:[{"row":N,"site_id":"synthetic-site-b","measured_at":"...","existing_reading_id":"rd_..."}]`; a `csv_import_duplicates_skipped` audit summary records skipped rows. Rows with the same timestamp but different values still import. Duplicates in the same CSV are row errors (`422`). **A65/A49 concurrency:** `PilotStore` `RLock` + `BEGIN IMMEDIATE` duplicate check/insert transaction serializes concurrent identical imports for the same tenant/site so readings are never double-counted (`tests/test_csv_reimport_idempotency.py::test_concurrent_identical_imports_insert_each_row_once`, `tests/test_pilot_contention_soak.py::test_threaded_http_contention_ready_and_isolated_rows`; A65 evidence-only DONE).
- **Actual (A41 historical on old tree; first import only; 23.8 ms):** HTTP `201`; `{"imported":1,"sites":["synthetic-site-b"],"row_errors":[]}`; reading `id:"rd_8c0fece0dce36466ccd41fb3"`, `tenant_id:"ten_552edf2b9362bc06"`, `actor:"synthetic-pilot@example.invalid"`, `source:"csv_import"`, `measured_at:"2026-12-18T06:00:00+08:00"`, `fuel_level_l:100000.0`, `burn_lph:3000.0`, `reserve_l:40000.0`, runway `20.0`/`33.33`/`false`. A41 ran before A49 duplicate re-import; the second curl above is refreshed/current-behaviour guidance, **not** an A41 or A71 runtime observation.
- **Source:** `corridor_lifeline/fuel_ingestion.py` (`TEMPLATE_HEADER`, `parse_csv`, `validate_reading`, limits 500 rows/1,000,000 bytes/4096 field), `corridor_lifeline/mining_server.py` (`pilot_import_csv`, `_handle_post` `/api/pilot/readings/import`), `corridor_lifeline/pilot_data.py` (`insert_csv_readings`, `reading_duplicate_identity`), `tests/test_csv_reimport_idempotency.py`, `tests/test_ingestion_runway_integrity.py`.

### Step 4.4 — Verify sites and readings after loading (A45 pagination)

```bash
curl -sS -w "\nHTTP %{http_code}\n" -b "$COOKIES" "$BASE/api/pilot/sites"
curl -sS -w "\nHTTP %{http_code}\n" -b "$COOKIES" "$BASE/api/pilot/readings?site_id=synthetic-site-a&limit=50&offset=0"
curl -sS -w "\nHTTP %{http_code}\n" -b "$COOKIES" "$BASE/api/pilot/readings?site_id=synthetic-never-seen&limit=50&offset=0"
```

- **Expected (current backend; A45):** sites `200` with synthetic `synthetic-site-a` and `synthetic-site-b` (plus `synthetic-cli-site` after CLI import), each `reading_count:1`; site-a readings `200` `{"items":[...],"count":1}` newest by UTC first; unknown site scoped empty `200 {"items":[],"count":0}`. `/api/pilot/readings` query parameters: `site_id`, `limit` default **100** min **1** max **500**, `offset` default **0** max **100000**; invalid values return generic `422 {"error":"Invalid limit; use an integer from 1 to 500"}` or `422 {"error":"Invalid offset; use an integer from 0 to 100000"}` with no raw query echo. CLI `scripts/atlasiq readings list` exposes `--limit` (1–500) and `--site`; it currently has **no `--offset` option** (A52 residual factual gap; use HTTP for offset).
- **Actual (A41 historical on old tree):** sites **12.6 ms** `200 count:2` with site-a/site-b metadata; site-a readings **12.4 ms** `200 count:1`; never-seen readings **12.4 ms** `200 {"items":[],"count":0}`. A41 used `limit=50` only; `offset` params above are A71 source/test-verified against `tests/test_a45_pilot_pagination.py` / `tests/test_a52_cross_lane_integration.py`, **runtime not re-run in A71**.
- **Source:** `corridor_lifeline/mining_server.py` (`pilot_get` `/api/pilot/sites`, `/api/pilot/readings`; `pilot_query_int`, `MAX_LIST_LIMIT`, `MAX_LIST_OFFSET`), `corridor_lifeline/pilot_data.py` (`list_sites`, `list_readings`, `MAX_LIST_LIMIT=500`, `MAX_LIST_OFFSET=100000`), `docs/api/pilot-openapi.json` (15 paths/16 ops including `/api/pilot/csrf`), `tests/test_a45_pilot_pagination.py`.

### Step 4.5 — CLI + load-harness smoke (`scripts/atlasiq`)

All commands use `ATLASIQ_URL="$BASE"` and `ATLASIQ_SESSION_FILE="$CLI_DIR/session.json"` (private 0600 session path outside repo; CLI refuses session paths inside repo; removed at cleanup). A41 ran the table below; A71 refreshed notes for A50/A62.

| Step / command (prefix `ATLASIQ_URL="$BASE" ATLASIQ_SESSION_FILE="$CLI_DIR/session.json"`) | Expected / A41 historical result |
| --- | --- |
| `scripts/atlasiq doctor --json` | exit 0; `server.reachable:true`, `status:"ok"`, `mode:"synthetic"`, `auth.authenticated:false` before login (reason `not signed in`) |
| `scripts/atlasiq login --email synthetic-pilot@example.invalid --json` | hidden `Pilot password:` prompt; exit 0; `status:"authenticated"`; principal matches; `session_file` private; no cookie/token printed; JSON CSRF bootstrap primary (`/api/pilot/csrf`), HTML `/pilot` fallback only if JSON unavailable (A50) |
| `scripts/atlasiq login --email synthetic-pilot@example.invalid --password-stdin --json` | optional non-interactive operator form (A52/A62 tests); reads password only from stdin; never put password in argv/env/logs; same exit/JSON shape; one bad attempt must not be used to exhaust the 5-failure lockout |
| `scripts/atlasiq health --json` | exit 0; `{"service":"AtlasIQ mining demo","status":"ok","mode":"synthetic"}` |
| `scripts/atlasiq sites --json` | exit 0; own-tenant `items`, A41 count 2 (`synthetic-site-a`, `synthetic-site-b`) |
| `scripts/atlasiq runway synthetic-site-a --json` | exit 0; existing `hours_to_reserve:32.14`, `hours_to_empty:44.05`, `already_below_reserve:false`, `stale:false`, `future_clock_skew:false`, assumptions present, **plus A68 `headline` and deterministic `options`** (JSON includes both; human output prints the runway-first headline on line 1, never a score, then existing detail and `Options detail:` lines; cost/feasibility note `cost/feasibility not modelled — operator to confirm`) |
| `scripts/atlasiq readings list --site synthetic-site-a --limit 50 --json` | exit 0; `items` count 1; A45 `--limit` 1–500; CLI has no `--offset` flag (use HTTP) |
| `scripts/atlasiq readings add --site-id synthetic-cli-site --measured-at "$MEASURED_AT" --tank-capacity-l 500000 --fuel-level-l 185000 --burn-lph 4200 --reserve-l 50000 --dry-run --json` | exit 0; `dry_run:true`, POST `/api/pilot/readings`, synthetic payload, `note:"No request sent; no data stored."` |
| `scripts/atlasiq import "$CLI_CSV" --dry-run --json` | exit 0; dry-run summary bytes/header/rows, `note:"No request sent; no data stored. The server validates all rows atomically."` |
| `scripts/atlasiq import "$CLI_CSV" --json` | exit 0; `imported:1`, `sites:["synthetic-cli-site"]`, one `csv_import` reading, `row_errors:[]` (A49 duplicate re-import returns `imported:0` + `duplicates` array) |
| `scripts/atlasiq export --site synthetic-cli-site -o "$CLI_DIR/export.csv" --json` | exit 0; filename `atlasiq-synthetic-cli-site-readings.csv`, content type `text/csv; charset=utf-8`, bytes/hash/row_count 1, output written |
| `scripts/atlasiq audit --json` | exit 0; own-tenant `items` + `auth_entries`; CLI has no limit/offset flags for audit |
| `scripts/atlasiq logout --json` | exit 0; `{"status":"signed_out","server_revoked":true}`; local session file removed; old cookie denied `401` |

`CLI_CSV` setup used by A41: create a private temp file with `TEMPLATE_HEADER` and the synthetic `synthetic-cli-site` row (the A41 CSV was 193 bytes, 1 data row). A41 table actuals were on old tree; A71 did not re-run CLI commands or timings, but source/route/parser/help and cited tests verify the current command surface (`tests/test_atlasiq_cli.py`, `tests/test_pilot_integration_cli_load.py`, `tests/test_a52_cross_lane_integration.py`).

### Step 4.6 — CLI operator error-path checks (A62; current backend; A71 source/test-verified, not re-run)

These checks prove generic failures without stack traces/secrets/tokens and atomic zero-row rejection. Use only synthetic credentials/session files and never paste actual error output containing secrets.

```bash
# Unauthenticated local command: exit 4, JSON error on stderr, stdout empty, no traceback/secret (use a separate empty session path):
ATLASIQ_URL="$BASE" ATLASIQ_SESSION_FILE="$CLI_DIR/empty-session.json" scripts/atlasiq readings list --json
# Usage error: exit 2, JSON error on stderr, no server write:
ATLASIQ_URL="$BASE" ATLASIQ_SESSION_FILE="$CLI_DIR/session.json" scripts/atlasiq readings list --limit 0 --json
# Wrong synthetic password via stdin: exit 4, generic "Invalid email or password", no password/cookie/token echo (single attempt only):
printf '%s\n' 'synthetic-wrong-password-not-real' | ATLASIQ_URL="$BASE" ATLASIQ_SESSION_FILE="$CLI_DIR/bad-login.json" scripts/atlasiq login --email synthetic-pilot@example.invalid --password-stdin --json
# Malformed synthetic CSV import: exit 5, 422 generic "CSV contains row errors; no rows imported", row_errors reported, zero stored rows:
ATLASIQ_URL="$BASE" ATLASIQ_SESSION_FILE="$CLI_DIR/session.json" scripts/atlasiq import "$CLI_DIR/malformed.csv" --json
```

- **Expected contract (A62 code/tests):** exit codes `0` ok, `1` local/runtime error, `2` usage/local input, `3` unreachable, `4` auth/not signed in/expired/wrong credentials/forbidden, `5` rejected/not found (`400/404/409/422/429`), `6` server error/invalid response. `--json` errors go to stderr as JSON with `error`, `exit_code`, optional `status`/`errors`/`row_errors`/`request_id`; no Python traceback, password, cookie, session token or CSRF token. Stale/revoked local session → exit `4`, empty stdout, generic re-login message; malformed CSV import → exit `5` and post-failure readings/sites count 0 (the CLI may omit server body's `imported:0` key while storage stays atomic zero). Invalid UTF-8 CSV is local usage exit `2`. Source/tests: `scripts/atlasiq` (`EXIT_*`, `emit_error`, `_csrf_token`), `tests/test_pilot_cli_error_paths.py`.
- **A71 note:** commands/flags above exist in `scripts/atlasiq`; expected exits are taken from A62 code/tests. A71 did not re-run these interactive subprocesses beyond static grep/parser checks.

## 6. Runway, unknown/stale behaviour and exports (Steps 5.1–5.3)

### Step 5.1 — Loaded site runway arithmetic and assumptions

```bash
curl -sS -w "\nHTTP %{http_code}\n" -b "$COOKIES" "$BASE/api/pilot/sites/synthetic-site-a/runway"
```

- **Expected (current backend, including A68):** `200`; existing
  `runway` arithmetic (`hours_to_reserve:32.14`, `hours_to_empty:44.05`,
  `already_below_reserve:false`, assumptions containing `fuel_level_l`,
  `burn_lph`, `reserve_l`, `measured_at`, `confirmed_delivery_counted`);
  fresh current synthetic reading `stale:false`, `future_clock_skew:false`;
  and A68 top-level `headline` + `options` (deterministic runway-first summary
  and options computed from the same reading: do nothing, bring delivery
  forward, emergency/top-up litres capacity-checked, reduce burn, combined
  where inputs compose). Cost, supplier names, prices, lead times and
  feasibility are not modelled (`cost/feasibility not modelled — operator to
  confirm`); no invented commercial claims. A68 bounded options query
  parameters are optional; default response still computes all options.
- **Actual (A41 historical on old tree before A68; 13.2 ms):** HTTP `200`;
  `site_id:"synthetic-site-a"`, `tenant_id:"ten_552edf2b9362bc06"`,
  `reading_id:"rd_29a4286d8a43447661f6ffc9"`,
  `measured_at:"2026-12-19T23:38:54+00:00"`,
  `measured_by:"synthetic-pilot@example.invalid"`, `source:"manual"`,
  `stale:false`, `future_clock_skew:false`,
  `runway:{"hours_to_reserve":32.14,"hours_to_empty":44.05,"already_below_reserve":false,"assumptions":{"fuel_level_l":185000.0,"burn_lph":4200.0,"reserve_l":50000.0,"measured_at":"2026-12-19T23:38:54+00:00","confirmed_delivery_counted":false}}`. A41 predates A68; current responses also carry `headline` and `options` (A71 source/test-verified against `tests/test_pilot_options.py` and `pilot_options.py`; runtime not re-run in A71).
- **Source:** `corridor_lifeline/mining_server.py` (`pilot_runway`, `_handle_get` `/api/pilot/sites/{site_id}/runway`), `corridor_lifeline/fuel_ingestion.py` (`runway`), `corridor_lifeline/pilot_options.py` (`build_runway_options`, `parse_options_query`, `COST_FEASIBILITY_NOTE`), `corridor_lifeline/pilot_data.py` (`latest_reading`), `tests/test_pilot_options.py`.

### Step 5.2 — Unknown/never-seen and stale CSV fixture runway

```bash
curl -sS -w "\nHTTP %{http_code}\n" -b "$COOKIES" "$BASE/api/pilot/sites/synthetic-never-seen/runway"
curl -sS -w "\nHTTP %{http_code}\n" -b "$COOKIES" "$BASE/api/pilot/sites/synthetic-site-b/runway"
```

- **Expected:** unknown/never-seen → `404 {"error":"No ingested readings for this site"}`
  (no fake 0/demo/other-tenant value); stale fixture site-b → `200` with
  `"stale":true` and its `measured_at`/`reading_id`.
- **Actual:**
  - Unknown (**12.5 ms**): HTTP `404`,
    `{"error":"No ingested readings for this site","request_id":"..."}`.
  - Site-b (**12.6 ms**): HTTP `200`; `site_id:"synthetic-site-b"`,
    `reading_id:"rd_8c0fece0dce36466ccd41fb3"`,
    `measured_at:"2026-12-18T06:00:00+08:00"`, `source:"csv_import"`,
    `stale:true`, `future_clock_skew:false`, `hours_to_reserve:20.0`,
    `hours_to_empty:33.33`, `already_below_reserve:false`.
  - **Not separately recreated in this rehearsal:** future-skew, future
    rejection, cross-tenant probe and confirmed-delivery variants mentioned in
    checklist text. The checklist commands above were run; existing full-suite
    tests cover the wider matrix (section 11). This is an evidence-scope
    limit, not a failure. **A68 (current backend):** stale/future/below-reserve
    runway responses also include the A68 `headline`/`options` variants from
    `corridor_lifeline/pilot_options.py`; unknown site still returns generic
    `404 {"error":"No ingested readings for this site"}`. A71 did not re-run
    these steps; `tests/test_pilot_options.py` covers current response shape
    and tenant isolation.

### Step 5.3 — Export one-site and all-sites CSV; audit side effect

```bash
EXPORT_FILE="$WORK_DIR/export.csv"
curl -sS -b "$COOKIES" -D - -o "$EXPORT_FILE" "$BASE/api/pilot/sites/synthetic-site-a/export.csv"
head -n 2 "$EXPORT_FILE"
curl -sS -b "$COOKIES" -D - -o "$EXPORT_FILE" "$BASE/api/pilot/export.csv"
```

- **Expected:** `200 text/csv; charset=utf-8`; single-site attachment filename
  `atlasiq-synthetic-site-a-readings.csv`, all-sites
  `atlasiq-all-sites-readings.csv`; template header; only authenticated
  tenant readings; export appends `data_export` / `data_export_all`.
- **Actual:**
  - Single site (**21.1 ms**): HTTP `200`, `Content-Type: text/csv; charset=utf-8`,
    `Content-Disposition: attachment; filename="atlasiq-synthetic-site-a-readings.csv"`,
    `Content-Length: 203`; first two lines:
    `site_id,measured_at,tank_capacity_l,fuel_level_l,burn_lph,reserve_l,next_delivery_at,next_delivery_l,delivery_confirmed`
    and `synthetic-site-a,2026-12-19T23:38:54+00:00,500000.0,185000.0,4200.0,50000.0,,,no`.
  - All sites (**16.8 ms**): HTTP `200`, same content type,
    `Content-Disposition: attachment; filename="atlasiq-all-sites-readings.csv"`,
    `Content-Length: 369`; header plus rows including `synthetic-site-b` and
    `synthetic-site-a`/`synthetic-cli-site` (after CLI import); only own-tenant
    sites.
  - No hidden-Unicode/formula-prefixed cell was present in this ordinary
    synthetic flow; A24 `_spreadsheet_safe` formula defence was therefore not
    exercised by this rehearsal (covered by existing full-suite tests).

## 7. Audit review and read-only integrity check (Steps 6.1–6.2)

### Step 6.1 — Tenant-scoped product audit API (A45 pagination)

```bash
curl -sS -w "\nHTTP %{http_code}\n" -b "$COOKIES" "$BASE/api/pilot/audit"
curl -sS -w "\nHTTP %{http_code}\n" -b "$COOKIES" "$BASE/api/pilot/audit?limit=20&offset=0"
```

- **Expected (current backend; A45/A43/A49):** `200` own-tenant `items` newest first + `auth_entries`; no passwords/raw session tokens; actor/detail may contain synthetic email and reading snapshots (confidential in real data). `/api/pilot/audit` query parameters: `limit` default **200** min **1** max **500**, `offset` default **0** max **100000**; invalid values return generic `422 {"error":"Invalid limit; use an integer from 1 to 500"}` / `422 {"error":"Invalid offset; use an integer from 0 to 100000"}` with no raw query echo. `auth_entries` is **fixed latest 100** and is not paginated (A45/A55). Audit `items` actions include `reading_manual`, `reading_csv_import`, `csv_import_duplicates_skipped`, `data_export`, `data_export_all`, `data_deletion`; auth events include `tenant_created`, `user_created`, `login_succeeded`, `login_failed`, `login_locked`, `session_revoked`, `password_reset`, `user_disabled`, `user_enabled`, `tenant_access_denied`. Both audit stores use local SHA-256 hash chains (`verify_audit_chain`, A27) — local tamper-evidence only, not external WORM/log shipping; no exposed CLI/HTTP chain-verify endpoint.
- **Actual (A41 historical on old tree; 12.8 ms):** HTTP `200`; `items` **6**, `auth_entries` **5**; `items` actions `["data_export","data_export_all","reading_csv_import","reading_manual"]`; auth events `["login_succeeded","session_revoked","tenant_created","user_created"]`; neither synthetic password nor session cookie appeared. A41 did not include later A43/A49 actions or A45 query params; refreshed params/actions are A71 source/test-verified, runtime not re-run.
- **Source:** `corridor_lifeline/mining_server.py` (`pilot_get` `/api/pilot/audit`, `pilot_audit`), `corridor_lifeline/pilot_data.py` (`list_audit`, `verify_audit_chain`, `MAX_LIST_LIMIT/MAX_LIST_OFFSET`), `corridor_lifeline/tenant_auth.py` (`audit_for_tenant(..., 100)`, `verify_audit_chain`, lifecycle events), `tests/test_a45_pilot_pagination.py`, `tests/test_pilot_account_lifecycle_ops.py`, `tests/test_csv_reimport_idempotency.py`.

### Step 6.2 — Read-only local integrity/count check

```bash
python scripts/ops_check.py --data-dir "$ATLASIQ_DATA_DIR" --limit 20
```

- **Expected:** exit `0`, `healthy:true`, integrity `ok`, counts match
  onboarding; redacted `actor_ref` and no detail JSON.
- **Actual (34.5 ms):** exit `0`, `healthy:true`, all three DBs
  `integrity:"ok"`.
  - `auth.sqlite3`: `tenants_count:1`, `users_count:1`, `sessions_count:2`,
    `active_sessions:1`, `auth_audit_count:5` (main session active + CLI
    session revoked).
  - `pilot.sqlite3`: `pilot_readings_count:3` (3 sites),
    `pilot_audit_count:6`; `readings_by_tenant` and `audit_by_tenant` both
    `{"ten_552edf2b9362bc06":3}` / `{"ten_552edf2b9362bc06":6}`.
  - `mining.sqlite3`: `integrity:"ok"`, `tables_count:18`.
  - `flags` still reported `unset (default false)` (caller shell, see section
    12).

## 8. Support gate and first-response checks (Steps 7.1–7.2)

### Step 7.1 — Confirm support/escalation contact before real onboarding

- **Command/route:** none — this is a founder/operator decision listed under the **Jaydeane-only gates** above (for a real deployment support/monitoring is not configured in this repo; no contact exists in repo evidence).
- **Expected:** for any real pilot, a named founder-approved support contact, escalation path and response expectation recorded; alerting status acknowledged honestly (no uptime/error/cost alerts, status page, error tracker or application access log configured yet; Render platform notices/manual checks are the baseline).
- **Actual (A41 historical):** no command executed because support contact is **not yet published/placeholder**; synthetic dry run continued only. No external contact, signup or account was created. Not a rehearsal failure; real onboarding remains blocked until the founder gates above are cleared.

### Step 7.2 — First-response health/ready/session + ops_check

```bash
curl -sS -o /dev/null -w 'health=%{http_code}\n' "$BASE/api/health"
curl -sS -o /dev/null -w 'ready=%{http_code}\n' "$BASE/api/ready"
curl -sS -o /dev/null -w 'session=%{http_code}\n' -b "$COOKIES" "$BASE/api/pilot/session"
python scripts/ops_check.py --data-dir "$ATLASIQ_DATA_DIR" --limit 20
```

- **Expected:** `health=200`, `ready=200`, `session=200`, ops_check exit `0`
  healthy.
- **Actual (61.1 ms combined):** `health=200`, `ready=200`, `session=200`,
  ops_check exit `0` `healthy:true` with same integrity/counts as Step 6.2.

## 9. Graceful stop/restart and backup/restore (Steps 8.1–8.4)

### Step 8.1 — Graceful stop and same-data restart

```bash
kill -TERM <local server pid>
# restart with the Step 1.1 command against the same ATLASIQ_DATA_DIR/port
curl -sS -o /dev/null -w 'health=%{http_code}\n' "$BASE/api/health"
curl -sS -o /dev/null -w 'ready=%{http_code}\n' "$BASE/api/ready"
curl -sS -o /dev/null -w 'session_with_saved_cookie=%{http_code}\n' -b "$COOKIES" "$BASE/api/pilot/session"
curl -sS -o /dev/null -w 'legacy_sites=%{http_code}\n' "$BASE/api/v1/sites"
```

- **Expected:** SIGTERM exit `0` after draining; after restart health `200`,
  ready `200 ready/pilot`, saved cookie session `200`, pilot-only legacy path
  `404`; refetch CSRF if needed.
- **Actual:** SIGTERM exit `0` in **186.0 ms**; restart ready in **238.7 ms**
  with `{"service":"AtlasIQ","status":"ready","mode":"pilot","checks":{"auth_store":"ok","pilot_store":"ok","ledger":"not_checked"}}`;
  checks (**36.6 ms**): `health=200`, `ready=200`,
  `session_with_saved_cookie=200`, `legacy_sites=404`.
  **Observed (A41 historical):** CSRF meta token value changed after restart
  (`csrf_refreshed_after_restart=true`); the saved session cookie survived,
  but cached CSRF from before restart was not reused. Refresh a fresh token
  from `/api/pilot/csrf` (or the `/pilot` meta fallback) before POST/DELETE
  after restart; never reuse a cached token.

### Step 8.2 — Deployed/Render rollback if ever approved

**Not executed — covered by the Jaydeane-only gates above.** No deployment, Render action, DNS, TLS or secret change occurred in A41 or A71. Local synthetic rehearsal only. If a deployment is ever approved, use the documented rollback/checks in [ops-monitoring-runbook.md](../ops-monitoring-runbook.md) and [pilot-deployment-checklist.md](../pilot-deployment-checklist.md); verify `/api/health`, `/api/ready`, pilot login/session and blocked legacy paths, and never roll back before A6 (`882beb4`) for a pilot with real data because pre-A6 ignores `ATLASIQ_PILOT_ONLY` and exposes legacy surfaces. `ATLASIQ_CLOUD_LOCAL_DEV=false` remains the production default; never enable it in production.

### Step 8.3 — Coherent post-data backup and isolated restore drill

```bash
export BACKUP_DIR="$WORK_DIR/backup-post"
export RESTORE_TARGET="$WORK_DIR/restore-target"
python -m corridor_lifeline.pilot_backup backup \
  --data-dir "$ATLASIQ_DATA_DIR" --backup-dir "$BACKUP_DIR"
python -m corridor_lifeline.pilot_backup restore \
  --backup-dir "$BACKUP_DIR" --target-dir "$RESTORE_TARGET"
# start isolated app against RESTORE_TARGET on loopback 127.0.0.1:58857:
ATLASIQ_PILOT_ONLY=true ATLASIQ_ACCESS_TOKEN='' ATLASIQ_PUBLIC_ORIGIN='' \
  OPENAI_API_KEY='' OPENAI_MODEL='' ATLASIQ_DATA_DIR="$RESTORE_TARGET" \
  python -m corridor_lifeline.mining_server --host 127.0.0.1 --port 58857
python scripts/ops_check.py --data-dir "$RESTORE_TARGET" --limit 20
```

- **Expected — backup:** exit `0`; receipt with `manifest:"manifest.json"`,
  `created_at`, `encrypted:false`, files auth/pilot(+mining) `integrity:"ok"`,
  hashes/sizes/schema metadata; helper does not lock service, so quiesce
  writers for real coherence.
- **Actual — backup (45.0 ms):** exit `0`; `manifest:"manifest.json"`,
  `encrypted:false`, `created_at:"2026-12-19T23:38:56.760346+00:00"`.
  - `auth.sqlite3`: integrity `ok`, size 40960, table_count 5,
    user_version 0, sha256 `71d09938...91eddf`.
  - `mining.sqlite3`: integrity `ok`, size 151552, table_count 18,
    user_version 0, sha256 `f168c546...26ffba`.
  - `pilot.sqlite3`: integrity `ok`, size 28672, table_count 3,
    user_version 0, sha256 `e306dd4e...8a3e8e`.
  - Run while the main server was idle (no concurrent writes); the helper did
    not quiesce the service.
- **Expected — restore:** exit `0`; new target only; receipt `target_dir`,
  `manifest`, `created_at`, `encrypted:false`, restored file hashes/integrity/
  schema matching manifest.
- **Actual — restore (46.9 ms):** exit `0`;
  `target_dir:".../restore-target"`, `manifest:"manifest.json"`,
  `created_at:"2026-12-19T23:38:56.760346+00:00"`, `encrypted:false`; all
  three restored file entries **identical** to backup receipt
  (`integrity:"ok"`, same hashes/sizes/table_counts/user_versions).
- **Isolated restored app verification:**
  - Start/ready (**204.3 ms**): `/api/ready` `200 status:"ready"`,
    `mode:"pilot"`, checks `auth_store:ok`, `pilot_store:ok`,
    `ledger:not_checked`.
  - Health/ready (**24.3 ms**): `health=200`, `ready=200`.
  - Isolated login (**109.0 ms**, hidden prompt via pty): HTTP `200`,
    authenticated principal for same synthetic tenant/user.
  - Data comparison (**53.2 ms**): session `200`; sites `200` with **3**
    sites (`synthetic-cli-site`, `synthetic-site-a`, `synthetic-site-b`),
    each `reading_count:1`; site-a readings `200` count 1 with `runway`
    `32.14`/`44.05`/`false`; site-a runway `200` with matching
    `measured_at`/`reading_id`/assumptions; all-sites export `200` **369
    bytes**; audit `200` showing `data_export`, `data_export_all`,
    `reading_csv_import`, `reading_manual` (latest `data_export_all`).
  - `ops_check.py --data-dir "$RESTORE_TARGET"` (**34.8 ms**): exit `0`,
    `healthy:true`, all DBs `integrity:"ok"`; `auth.sqlite3`
    `tenants_count:1`, `users_count:1`, `sessions_count:3`,
    `active_sessions:2`, `auth_audit_count:6`; `pilot.sqlite3`
    `pilot_readings_count:3`, `pilot_audit_count:7`,
    `readings_by_tenant` / `audit_by_tenant` tenant count 3 / 7;
    `mining.sqlite3` tables 18.
    - **Friction/expected side effect:** the isolated copy's counts are one
      auth session/audit row and one export audit row higher than the backup
      because the isolated login and isolated export write to the restored
      copy. Main data was unchanged; keep the restored target isolated and
      interpret post-drill counts accordingly.
  - SIGTERM isolated server: exit `0` in **181.5 ms**.
- **Actual — backup/restore limits:** local synthetic only, `encrypted:false`,
  no offsite/key management/retention/cloud restore; a pre-deletion snapshot
  can restore deleted data; not a production recovery proof.

### Step 8.4 — Secondary single-file `mining_admin` helper (optional)

```bash
python -m corridor_lifeline.mining_admin backup \
  --database "$ATLASIQ_DATA_DIR/pilot.sqlite3" \
  --file "$WORK_DIR/mining-admin-pilot-backup.sqlite3"
python -m corridor_lifeline.mining_admin restore \
  --database "$WORK_DIR/mining-admin-pilot-restore.sqlite3" \
  --file "$WORK_DIR/mining-admin-pilot-backup.sqlite3"
```

- **Expected:** exit `0`; single file only with path, sha256, `integrity:"ok"`,
  `encrypted:false`; not a coherent multi-DB pilot backup.
- **Actual:** backup (89.8 ms) exit `0`, sha256
  `e306dd4e3b96380ead2912c6a891641b78accfb4409c9627a0dd45e4fe8a3e8e`,
  `integrity:"ok"`, `encrypted:false`; restore (85.5 ms) exit `0`, same
  sha256/integrity/`encrypted:false` from backup file. Single file only.

## 10. Offboarding export/deletion and logout/session denial (Steps 9.1–9.3)

### Step 9.1 — Export before deletion

```bash
curl -sS -b "$COOKIES" -D - -o "$WORK_DIR/export-before-delete.csv" "$BASE/api/pilot/export.csv"
```

- **Expected:** `200 text/csv`, own-tenant readings, filename
  `atlasiq-all-sites-readings.csv`, appends `data_export_all` audit event.
- **Actual (15.6 ms):** HTTP `200`, `Content-Type: text/csv; charset=utf-8`,
  `Content-Disposition: attachment; filename="atlasiq-all-sites-readings.csv"`,
  `Content-Length: 369`, 369 bytes written.

### Step 9.2 — Delete one site's readings with exact confirmation

```bash
SITE_ID="synthetic-site-a"
curl -sS -i -b "$COOKIES" -X DELETE "$BASE/api/pilot/sites/$SITE_ID/readings" \
  -H "Origin: $ORIGIN" -H "X-AtlasIQ-Token: $CSRF" -H 'Content-Type: application/json' \
  --data-binary "{\"confirm\":\"$SITE_ID\"}"
```

- **Expected:** `200 {"status":"deleted","site_id":"synthetic-site-a","deleted_count":1}`;
  `data_deletion` audit detail; site readings disappear from lists/runway/
  export; repeat delete `404`; prior reading snapshots remain in audit.
- **Actual (13.5 ms):** HTTP `200`;
  `{"status":"deleted","site_id":"synthetic-site-a","deleted_count":1}`.
  - Post-delete checks (**28.0 ms**): `GET /api/pilot/readings?site_id=synthetic-site-a&limit=50`
    → HTTP `200 {"items":[],"count":0}`; runway → HTTP `404`; repeat DELETE →
    HTTP `404 {"error":"No ingested readings for this site","request_id":"..."}`.
  - Audit after delete (**12.2 ms**): HTTP `200`; `items` **8**,
    `auth_entries` **5**; actions include `data_deletion` with
    `id:8`, `at:"2026-12-19T23:38:57.624707+00:00"`,
    `tenant_id:"ten_552edf2b9362bc06"`,
    `actor:"synthetic-pilot@example.invalid"`,
    `entity_id:"synthetic-site-a"`,
    `detail:{"site_id":"synthetic-site-a","deleted_count":1,"deleted_at":"2026-12-19T23:38:57.624707+00:00"}`;
    prior `reading_manual`/`reading_csv_import`/`data_export`/`data_export_all`
    rows remain (audit snapshots retained; not erasure).

### Step 9.3 — Logout and verify old cookie denial

```bash
curl -sS -i -b "$COOKIES" -X POST "$BASE/api/pilot/logout" \
  -H "Origin: $ORIGIN" -H "X-AtlasIQ-Token: $CSRF" -H 'Content-Type: application/json' \
  --data-binary '{}'
curl -sS -o /dev/null -w 'after_logout_session=%{http_code}\n' -b "$COOKIES" "$BASE/api/pilot/session"
curl -sS -o /dev/null -w 'after_logout_sites=%{http_code}\n' -b "$COOKIES" "$BASE/api/pilot/sites"
curl -sS -w "\nHTTP %{http_code}\n" -b "$COOKIES" "$BASE/api/pilot/session"
```

- **Expected (current backend):** logout `200 {"status":"signed_out"}` with cleared cookie (`Max-Age=0`); server session revoked; old cookie gets `401` on session/data routes (A67 logout-invalidation evidence). The account/user rows remain; logout is per-session, not account deletion. Operator account lifecycle (A43) supports tenant-scoped `reset-password`/`change-password`, `disable-user`, `enable-user` (Step 2.4) that revoke that user's sessions; there is **no** tenant/account deletion/closure/erasure command or route and no admin UI/HTTP route (Codex frontend remains parked under the gates above).
- **Actual (A41 historical on old tree):** logout (13.0 ms): HTTP `200`, `Set-Cookie: atlasiq_pilot_session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0`, body `{"status":"signed_out"}`. Session denial (26.8 ms): `after_logout_session=401`, `after_logout_sites=401`, body `{"error":"Sign in with a pilot account to continue.","request_id":"..."}`.
- **Final `ops_check.py --data-dir "$ATLASIQ_DATA_DIR" --limit 20` (A41 historical 34.3 ms; current script unchanged):** exit `0`, `healthy:true`, all DBs `integrity:"ok"`; `auth.sqlite3`: `tenants_count:1`, `users_count:1`, `sessions_count:2`, `active_sessions:0`, `auth_audit_count:6`; `pilot.sqlite3`: `pilot_readings_count:2` (site-a removed; site-b/CLI site remain), `pilot_audit_count:8`, tenant counts 2/8 (prior reading snapshots retained); `mining.sqlite3`: `integrity:"ok"`, `tables_count:18`.
- A41 local main server was then stopped gracefully (exit `0`, 181.2 ms); temp cookie jar/exports/data removed. A43/A67 refreshed notes are source/test-verified; A71 runtime not re-run.

## 11. Full Python test suite (historical and current evidence)

Run on the final A41 tree with project Python `3.12.16`, Node `v24.22.1` on `PATH`, empty provider environment, `PYTHONDONTWRITEBYTECODE=1`:

```bash
PYTHONDONTWRITEBYTECODE=1 OPENAI_API_KEY='' OPENAI_MODEL='' \
  python -m unittest discover -s tests -p 'test_*.py'
```

- **A41 historical result (old tree `0b7e7c3` + docs):** **`Ran 742 tests in 113.571s` → `OK`, exit `0`, 0 failures/errors/skips.** This was not re-run by A71. The current `origin/main` contains many later lanes/tests (A42–A74, including A50 CSRF, A62 CLI errors, A65–A67 proofs, A68 runway-first headline/options, A69 gate refresh, A70 JSON guards, A72/A73 proofs); latest recorded lane counts live in `docs/agent-team/AGENT-COMMS.md` and `TASK-BOARD.md`. **A71 is docs-only and does not claim a new full-suite run or count.**
- A41's rehearsal-specific component tests Step 1.4 were **29 tests OK in 7.733s** on their own. A71 did not re-run them; the command remains valid against the current tree.
- A41 targeted load harness defaults: **44 requests / 0 errors** (774.4 ms) and optional 8×10 **408 requests / 0 errors** (1,041.3 ms), local loopback synthetic only. A52 later re-verified `scripts/load_check.py --concurrency 4 --rounds 2` on merged tree (exit 0, 44 requests, 0 errors); current lane records are in `AGENT-COMMS.md`.
- No production code or tests were changed by A41 or A71. Existing suite and tests cited in Steps 2.4/4.3/4.4/4.6/6.1 cover cross-tenant/negative/quota/audit-chain/account-lifecycle/pagination/concurrency paths outside this normal rehearsal.

## 12. Refresh notes, current proof context and gaps

### Current completed proof context referenced by A71 (A65–A67)

- **A65 (concurrent CSV import safety, TASK-BOARD row 71, evidence-only DONE):** existing coverage proves concurrent identical imports for the same tenant insert each row once (`tests/test_csv_reimport_idempotency.py::test_concurrent_identical_imports_insert_each_row_once` lines 270-290, `ThreadPoolExecutor(2)`, both 201, imported `[0,2]`, duplicates `[0,2]`, 2 stored, audit chain ok); concurrent multi-tenant HTTP CSV imports stay isolated with exact counts (`tests/test_pilot_contention_soak.py::test_threaded_http_contention_ready_and_isolated_rows` lines 222-445, 3 tenants × 3 workers × 4 rounds, exact per-tenant rows/no duplicates/foreign 404/audit leak checks/integrity ok); generic error/no-secret/traceback coverage in `tests/test_pilot_http_error_contract.py` and `tests/test_security_headers_logging.py`. Implementation: `PilotStore` RLock + `BEGIN IMMEDIATE` duplicate check/insert transaction (`corridor_lifeline/pilot_data.py`); no production change needed. A65 added no duplicate test file.
- **A66 (runway calculation boundary proof, TASK-BOARD row 72, evidence-only DONE):** existing tests cover zero/negative burn direct `runway()` unknown vs ingestion rejection, at/above/below reserve clamping and sign, stale/old latest reading and future skew, and cross-tenant isolation; runway is deterministic arithmetic on stated assumptions (not forecast/prediction), 24h stale/5-min future tolerance and 2-decimal rounding are existing policy. See A66 DONE entry in `AGENT-COMMS.md` and `tests/test_ingestion_runway_integrity.py`, `tests/test_pilot_http.py`, `tests/test_backend_contract.py`; no production change.
- **A67 (session expiry and logout invalidation proof, TASK-BOARD row 73, evidence-only DONE):** existing tests cover exact 43200s expiry boundary, logout server-side revocation/clear cookie and old-token denial on every pilot route, concurrent/second-session isolation, and A43 password-reset/disable revocation; current code uses `_SESSION_TTL = 12*3600`, `resolve_session`, `revoke_session`, `pilot_logout`. See A67 DONE entry in `AGENT-COMMS.md`, `tests/test_auth_hardening.py`, `tests/test_tenant_auth.py`, `tests/test_pilot_http.py`, `tests/test_pilot_account_lifecycle_ops.py`; no production change.
- **A43/A45/A49/A50/A62:** account lifecycle CLI operations (Step 2.4), bounded readings/audit pagination with fixed latest 100 `auth_entries` (Steps 4.4/6.1), duplicate CSV re-import/concurrent safety (Step 4.3), public JSON CSRF bootstrap `/api/pilot/csrf` with `/pilot` HTML fallback (Steps 1.2/3.1/4.5), and CLI generic error/exit-code/atomic-import behavior (Step 4.6) are current backend facts cited to code/tests above. A71 did not modify those files or invent new runtime measurements.
- **A68 (landed during A71 refresh; runway-first headline + deterministic options, TASK-BOARD row 74 DONE at `050c9f8`):** current `GET /api/pilot/sites/{site_id}/runway` returns existing `runway` arithmetic plus `headline` and `options` (do nothing, bring delivery forward, capacity-checked top-up, burn reduction, combined where composable); `scripts/atlasiq runway SITE` prints the runway-first headline first (never a score) and JSON carries both fields; OpenAPI remains 15 paths/16 operations; cost/supplier/price/lead-time/feasibility are not modelled. A71 did not edit A68 files/rows; only this references A68 current behaviour. Source/tests: `corridor_lifeline/pilot_options.py`, `tests/test_pilot_options.py`; A68 DONE entry in `AGENT-COMMS.md`.

### Gaps and friction (honest list)

1. **A41 historical observations vs current commands:** the `Actual` outputs/timings in this doc are A41 historical evidence on `0b7e7c3`; A71 updated steps to current code/tests and marked changed runtime steps `runtime not re-run`. Do not cite A71 as a new end-to-end live rehearsal, hosted capacity proof or production recovery proof. If a live rehearsal is required, execute the refreshed steps on an approved local synthetic environment and record fresh counts separately.
2. **Checklist wording corrected; do not regress:** A41 found `POST /api/pilot/readings` response `audit` has no `action` key while persisted `GET /api/pilot/audit` row carries `reading_manual`; A44 corrected `pilot-onboarding-backend-checklist.md` Step 4.2 to match current code. Our rehearsal doc follows current code.
3. **`ops_check.py` flags reflect the caller shell, not the running server:** A41 runs showed `ATLASIQ_PILOT_ONLY`/`ATLASIQ_CLOUD_AUTO_AI` as `unset (default false)` because flags were passed inline to the server process, not exported in the operator shell. Server pilot-only behavior was still proven by `/api/ready` `mode:"pilot"` and blocked legacy `404`s. Treat `ops_check.flags` as caller-environment labels, not live-process inspection.
4. **Interactive hidden prompts and safe alternatives:** `pilot_admin create-user`/`reset-password`/`change-password` still require hidden terminal prompts (never argv/env); curl login uses a hidden `getpass` pipeline. CLI `scripts/atlasiq login --password-stdin` provides a safe non-interactive operator path (A52/A62), but never put passwords in argv/env/logs and avoid exhausting the 5-failure account lockout. A43 operator lifecycle ops are CLI-only (no frontend/UI admin screens or HTTP admin route); Codex frontend remains parked under the gates above.
5. **CSRF token rotates on restart while session cookie survives:** A41 observed `session_with_saved_cookie=200` after graceful restart while `/pilot` meta CSRF changed. A50 adds public JSON bootstrap `GET /api/pilot/csrf` (same token as `/pilot` meta; CLI uses JSON primary with HTML fallback); refetch a fresh token before POST/DELETE after restart and never reuse cached tokens.
6. **Backup/restore limits remain:** `pilot_backup` is unencrypted (`encrypted:false`), does not lock/quiesce writers, and local-only; `mining_admin` is single-file. `pilot_backup` snapshots preserve deleted data and are not an erasure tool. A41 restored-target login/export mutation and counts are historical; keep restored targets isolated. Real-data backup destination/encryption/key custody/offsite/retention/RPO/RTO remain under the **Jaydeane-only gates** above; no cloud production restore proof exists.
7. **All external/founder decisions:** the five items in the **Jaydeane-only gates** list above (listed once there) remain open unless Jaydeane explicitly clears them; nothing in this rehearsal approves or executes them. This rehearsal is local synthetic evidence only; no hosted/Render/TLS/512 MB/real-customer/real-data proof follows.
8. **Covered elsewhere / not exercised in this normal flow:** future >5 min rejection, +5 min skew flag, cross-tenant probes, confirmed/unconfirmed delivery, formula-defence export, quota/rate-limit `429`, audit-chain tamper checks, rejected-write audit rows, A43 lifecycle operations, A45 pagination invalid bounds, A49 duplicate/concurrent imports, A50 CSRF bootstrap security, A62 CLI error paths, A65–A67 proof matrices and A68 runway options/stale/future/below-reserve variants are not recreated step-by-step here; existing tests and A43/A45/A49/A50/A62/A65–A68 DONE evidence cover them. Open policy/operational decisions remain as above.

## 13. Source/route verification map

| Rehearsal item | Source on `origin/main` verified by A71 at claim `5d6bf39` and rebased onto `050c9f8` (includes A68 feature `cb6cb6f`/DONE `050c9f8`, A70 feature `e6a97e3`, A72/A73 DONE; A65–A67 DONE) |
| --- | --- |
| Server start/ready/gating/shutdown/restart | `corridor_lifeline/mining_server.py` (`main`, `MiningService.readiness_status`, `pilot_only_blocked`, `canonical_gate_path`, `run_local_service`, `GracefulHTTPServer`), `corridor_lifeline/runtime_config.py` |
| `pilot_admin` tenant/user hidden prompts; 0700 private path | `corridor_lifeline/pilot_admin.py` (`main`, `_auth`, `create-tenant`, `create-user`), `corridor_lifeline/tenant_auth.py` (`create_tenant`, `create_user`, `prepare_private_directory`, `authenticate`, `revoke_session`) |
| A43 account lifecycle ops (`reset-password`/`change-password`, `disable-user`, `enable-user`) | `corridor_lifeline/pilot_admin.py` (`main`, argparse subcommands/alias), `corridor_lifeline/tenant_auth.py` (`reset_password`, `disable_user`, `enable_user`, `authenticate`, `resolve_session`, `require_tenant`), [a43-account-lifecycle-ops.md](a43-account-lifecycle-ops.md), `tests/test_pilot_account_lifecycle_ops.py` |
| A50 JSON CSRF bootstrap + HTML fallback | `corridor_lifeline/mining_server.py` (`_handle_get` `/api/pilot/csrf`, `/pilot` meta `atlasiq-token` route), `docs/api/pilot-openapi.json` (15 paths/16 operations, public `GET /api/pilot/csrf`), `scripts/atlasiq` (`_csrf_token` JSON primary `/pilot` fallback), `tests/test_a50_csrf_bootstrap.py`, `tests/test_a52_cross_lane_integration.py` |
| Login/session/logout/cookie | `corridor_lifeline/mining_server.py` (`_handle_get` `/pilot`, `_handle_post` `/api/pilot/login`/`logout`, `pilot_cookie`, `parse_unique_cookies`), `corridor_lifeline/dashboard_assets/pilot.html`, `corridor_lifeline/tenant_auth.py` (`_SESSION_TTL`, `resolve_session`, `revoke_session`), `tests/test_auth_hardening.py`, `tests/test_pilot_http.py`, A67 DONE |
| Manual/CSV readings, duplicate/concurrent semantics, runway, export, audit, unknown/stale | `corridor_lifeline/mining_server.py` (`pilot_add_reading`, `pilot_import_csv`, `pilot_list_sites`, `pilot_list_readings`, `pilot_runway`, `pilot_export`, `pilot_audit`, `pilot_delete_site_readings`, `pilot_get_reading`), `corridor_lifeline/fuel_ingestion.py` (`validate_reading`, `parse_csv`, `runway`, `export_csv`, `audit_record`), `corridor_lifeline/pilot_data.py` (`PilotStore`, `insert_readings`, `insert_csv_readings`, `reading_duplicate_identity`, `verify_audit_chain`), `corridor_lifeline/pilot_options.py` (`build_runway_options`, `parse_options_query`, `COST_FEASIBILITY_NOTE`), `tests/test_csv_reimport_idempotency.py`, `tests/test_pilot_contention_soak.py`, `tests/test_ingestion_runway_integrity.py`, `tests/test_pilot_options.py`, A65/A66/A68 DONE |
| A45 pagination (readings/audit) | `corridor_lifeline/mining_server.py` (`pilot_get` `/api/pilot/readings`/`/api/pilot/audit`, `pilot_query_int`, `MAX_LIST_LIMIT`, `MAX_LIST_OFFSET`), `corridor_lifeline/pilot_data.py` (`MAX_LIST_LIMIT=500`, `MAX_LIST_OFFSET=100000`, `list_readings`, `list_audit`), `corridor_lifeline/tenant_auth.py` (`audit_for_tenant(tenant_id, 100)`), `docs/api/pilot-openapi.json`, `tests/test_a45_pilot_pagination.py`, `tests/test_a52_cross_lane_integration.py`, `tests/test_pilot_export_completeness.py` |
| CLI smoke (`scripts/atlasiq`) | `scripts/atlasiq` (`doctor`, `login` with `--email`/`--password-stdin`/`--json`, `health`, `sites`, `runway` with headline-first human output + `--json` headline/options, `readings list` `--site`/`--limit`, `readings add` `--dry-run`, `import` `--dry-run`, `export` `--site`/`-o`, `audit`, `logout`; `ATLASIQ_URL`, `ATLASIQ_SESSION_FILE`, exit codes 0-6), `tests/test_atlasiq_cli.py`, `tests/test_pilot_integration_cli_load.py`, `tests/test_pilot_cli_error_paths.py`, `tests/test_a52_cross_lane_integration.py`, A62 DONE |
| Load/smoke harness | `scripts/load_check.py` (`--concurrency`, `--rounds`, `--timeout`; loopback synthetic only), `tests/test_load_check.py` |
| `ops_check.py` read-only counts/redaction/exit codes | `scripts/ops_check.py` (`build_report`, `_inspect_auth`, `_inspect_pilot`, `--data-dir`, `--limit`), `tests/test_ops_check.py`, `tests/test_pilot_ops_readiness_negative.py` |
| `pilot_backup` backup/restore; `mining_admin` single file | `corridor_lifeline/pilot_backup.py` (`main`, `backup_pilot_data`, `restore_pilot_data`, `_read_manifest`), `corridor_lifeline/sqlite_backup.py`, `corridor_lifeline/mining_admin.py` (`main`, `copy_database`), `tests/test_a14_pilot_backup.py` |
| Component tests Step 1.4 | `tests/test_cloud_server.py`, `tests/test_pilot_only_gating.py` (A41 historical 29 tests OK in 7.733s; A71 did not re-run) |
| Lifecycle/offboarding/security/error references | [pilot-api-wiring.md](../pilot-api-wiring.md), [ops-monitoring-runbook.md](../ops-monitoring-runbook.md), [pilot-data-lifecycle-offboarding.md](pilot-data-lifecycle-offboarding.md), [pilot-retention-export-deletion-checklist.md](pilot-retention-export-deletion-checklist.md), [a27-security-p2-hardening.md](a27-security-p2-hardening.md), `tests/test_pilot_http_error_contract.py`, `tests/test_security_headers_logging.py` |

*Synthetic/local rehearsal evidence refreshed by A71 against current `origin/main`; no real customer data, licence, price, deployment, DNS, secret, spend, signup, provider call, package install or buyer contact/sending. Jaydeane-only gates are listed once above and remain open.*
