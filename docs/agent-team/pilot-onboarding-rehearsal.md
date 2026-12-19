# Synthetic pilot onboarding rehearsal evidence (A41)

**Status:** local, disposable, **synthetic-only** operator rehearsal of
[pilot-onboarding-backend-checklist.md](../pilot-onboarding-backend-checklist.md)
end to end on a loopback pilot-only server. This is **NOT hosted/Render, TLS,
512 MB capacity, encrypted/offsite backup, multi-instance or production
readiness proof**, and it is not pilot or customer-data approval. No real
customer data, customers or revenue are involved or implied.

- **Rehearsal run:** 2026-12-20 07:38:42–07:38:57 AWST (about 15 s for the
  server/curl/CLI/backup flow; extra component-test time recorded below).
- **Code tree:** `origin/main` at `0b7e7c367087f3dcf945c41d1333616224ba9b84`
  (A27 DONE) plus the A41 RESUME docs commit
  `b88021e345fbf33f917a709244b1b8955575ea9d` (docs only; no code change
  between those commits). The earlier pre-A27 run was discarded and re-run on
  this head because A27 changed `pilot_admin.py`, `tenant_auth.py`,
  `pilot_data.py` and `mining_server.py`.
- **Runtime:** project Python `3.12.16`; Node `v24.22.1` on `PATH` (used for
  the component-test subprocess check); loopback `127.0.0.1`, server port
  `58107` (isolated restored app port `58857`).
- **Disposable data:** temp directory
  `/private/var/folders/0m/hb36v0d526sdtfyrh3wvf3j00000gn/T/opencode/a41-onboarding-ne690so_`
  containing only `data/`, `backup-baseline/`, `backup-post/`,
  `restore-target/`, `cli/`, a private cookie jar and synthetic exports/
  DBs. It was removed after the run. Synthetic identity:
  `synthetic-pilot@example.invalid` / tenant `ten_552edf2b9362bc06`
  (`"Synthetic Operator A"`) / user `usr_27031ae53c167328` (role `admin`).
  The generated synthetic password was answered only at hidden prompts and is
  not recorded here or in logs.
- **Scope discipline:** A41 wrote this one new evidence file plus
  `AGENT-COMMS.md` and `TASK-BOARD.md` row 47 only. No production code, tests,
  frontend/UI, deployment, DNS, secret, spend, signup, provider call, package
  install or buyer contact was made. No active-lane files were edited.

**Result in one line:** all executed checklist steps completed with the
expected HTTP statuses/exit codes (62 captured steps, 0 failures, 0 backend
bugs/BLOCKED items); one **checklist wording mismatch** (Step 4.2
`audit.action` not present in the POST response) and several operational
frictions/limits are recorded below. No production fix was made.

## 1. How the rehearsal was run and what is redacted

- Commands below match the checklist and were executed with the project
  Python venv and Node runtime on `PATH`, `PYTHONDONTWRITEBYTECODE=1`,
  `OPENAI_API_KEY=''`, `OPENAI_MODEL=''`, and `ATLASIQ_DATA_DIR` pointing at
  the disposable temp directory.
- `BASE`/`ORIGIN` were `http://127.0.0.1:58107`; the server was started
  pilot-only with blank shared token and public origin (section 2).
- Hidden password prompts (Steps 2.2, 3.1, 4.5, 8.3 isolated login) require a
  terminal at runtime; the rehearsal drove them through a pseudo-terminal
  and answered with the generated synthetic password. The terminal output was
  redacted so no password, cookie value or CSRF token appears below.
- For GET checks that the checklist shows without a status flag, curl
  `-w '\nHTTP %{http_code}\n'` was appended only to capture the actual status
  in this evidence; endpoint, method, headers and body were unchanged.
- Every step's duration below is wall time measured around the command
  (including Python/CLI startup, curl connection and terminal handling).
- Temporary files, the cookie jar and the disposable data/backup/restore
  directory were deleted after evidence capture. No test/customer data was
  committed.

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

### Step 1.2 — Health, readiness, pilot-only gating and CSRF

```bash
curl -sS "$BASE/api/health"
curl -sS -i "$BASE/api/ready"
curl -sS -o /dev/null -w 'legacy_sites=%{http_code}\n' "$BASE/api/v1/sites"
curl -sS -o /dev/null -w 'office=%{http_code}\n' "$BASE/office/"
curl -sS -o /dev/null -w 'pilot_session_without_cookie=%{http_code}\n' "$BASE/api/pilot/session"
curl -sS -o /dev/null -w 'pilot_page=%{http_code}\n' "$BASE/pilot"
CSRF="$(curl -sS "$BASE/pilot" | sed -n 's/.*<meta name="atlasiq-token" content="\([^"]*\)".*/\1/p')"
test -n "$CSRF" || echo 'No CSRF token found; do not proceed'
```

- **Expected:** health `200` synthetic liveness; `/api/ready` `200 status:"ready"`,
  `mode:"pilot"`, `checks.auth_store/pilot_store:"ok"`, `ledger:"not_checked"`;
  `legacy_sites=404`, `office=404`, `pilot_session_without_cookie=401`,
  `pilot_page=200`, non-empty CSRF token.
- **Actual (durations):**
  - Health (**24.0 ms**): `200`
    `{"service":"AtlasIQ mining demo","status":"ok","mode":"synthetic"}`.
  - Ready (**13.4 ms**): `200`
    `{"service":"AtlasIQ","status":"ready","mode":"pilot","checks":{"auth_store":"ok","pilot_store":"ok","ledger":"not_checked"}}`.
  - Gating block (**35.6 ms**): `legacy_sites=404`, `office=404`,
    `pilot_session_without_cookie=401`, `pilot_page=200`.
  - CSRF check (**13.1 ms**): `csrf_present=yes` (token not printed; redacted
    from this doc).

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

## 4. Sign in and verify session (Steps 3.1–3.2)

### Step 3.1 — Login through `/api/pilot/login` with CSRF/cookie jar

```bash
CSRF="$(curl -sS "$BASE/pilot" | sed -n 's/.*<meta name="atlasiq-token" content="\([^"]*\)".*/\1/p')"
python3 -c 'import getpass,json; print(json.dumps({"email":"synthetic-pilot@example.invalid","password":getpass.getpass("Pilot password: ")}))' \
  | curl -sS -i -c "$COOKIES" -X POST "$BASE/api/pilot/login" \
      -H "Origin: $ORIGIN" -H "X-AtlasIQ-Token: $CSRF" -H 'Content-Type: application/json' \
      --data-binary @-
```

- **Expected:** `200` authenticated principal; `Set-Cookie` for
  `atlasiq_pilot_session` with `HttpOnly; SameSite=Strict; Path=/;
  Max-Age=43200` (no `Secure` on plain HTTP loopback); cookie jar outside
  repo.
- **Actual (116.5 ms):** exit `0`; hidden prompt `Pilot password:` appeared;
  HTTP `200`; header
  `Set-Cookie: atlasiq_pilot_session=<redacted>; HttpOnly; SameSite=Strict; Path=/; Max-Age=43200`;
  body
  `{"status":"authenticated","principal":{"user_id":"usr_27031ae53c167328","tenant_id":"ten_552edf2b9362bc06","email":"synthetic-pilot@example.invalid","role":"admin"}}`.
  Cookie value not logged.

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

- **Expected (checklist line 221):** `201` with `reading`+`audit`;
  tenant/actor from session; `source:"manual"`; `id` starts `rd_`;
  `reading.runway.hours_to_reserve:32.14`, `hours_to_empty:44.05`,
  `already_below_reserve:false`; **`audit.action` is `reading_manual`** with
  `reading_id` equal to the reading id.
- **Actual (16.2 ms):** HTTP `201`; body had top-level `reading` and `audit`.
  - `reading`: `id:"rd_29a4286d8a43447661f6ffc9"`, `tenant_id:"ten_552edf2b9362bc06"`,
    `actor:"synthetic-pilot@example.invalid"`, `source:"manual"`,
    `measured_at:"2026-12-19T23:38:54+00:00"`,
    `imported_at:"2026-12-19T23:38:54.971894+00:00"`,
    `tank_capacity_l:500000.0`, `fuel_level_l:185000.0`, `burn_lph:4200.0`,
    `reserve_l:50000.0`, `delivery_confirmed:false`,
    `runway:{"hours_to_reserve":32.14,"hours_to_empty":44.05,"already_below_reserve":false,"assumptions":{fuel_level_l:185000.0,burn_lph:4200.0,reserve_l:50000.0,measured_at:"2026-12-19T23:38:54+00:00",confirmed_delivery_counted:false}}`.
  - `audit`: `actor`, `source:"manual"`, `site_id`, `imported_at`,
    `measured_at`, `fuel_level_l`, `burn_lph`, `reserve_l`, full `reading`
    snapshot, `reading_sha256`, `reading_id:"rd_29a4286d8a43447661f6ffc9"`.
  - **Checklist expectation mismatch (documentation wording only, not a
    backend failure):** the returned `audit` object has **no `action` key**
    (`sorted(audit.keys())` has no `action`), so the checklist line 221
    expectation `audit.action is reading_manual` is not literally true for
    this POST response. The persisted audit row returned by
    `GET /api/pilot/audit` (Step 6.1 / below) **does** carry
    `"action":"reading_manual"`. Source trace: `pilot_data.py:187` computes
    `action = "reading_manual"` and persists it, while
    `mining_server.py:669` returns `stored[0]['audit']` from `audit_record`,
    which has no `action` field. No production code was changed in this lane;
    this is recorded for a future docs/checklist correction. All other Step
    4.2 expectations matched.

### Step 4.3 — Import synthetic CSV atomically

```bash
CSV_FILE="$(mktemp)"
cat > "$CSV_FILE" <<'CSV'
site_id,measured_at,tank_capacity_l,fuel_level_l,burn_lph,reserve_l,next_delivery_at,next_delivery_l,delivery_confirmed
synthetic-site-b,2026-12-18T06:00:00+08:00,500000,100000,3000,40000,,,
CSV
curl -sS -i -b "$COOKIES" -X POST "$BASE/api/pilot/readings/import" \
  -H "Origin: $ORIGIN" -H "X-AtlasIQ-Token: $CSRF" -H 'Content-Type: text/csv; charset=utf-8' \
  --data-binary "@$CSV_FILE"
rm -f "$CSV_FILE"
```

- **Expected:** `201 {"imported":1,"sites":["synthetic-site-b"],"readings":[...],"row_errors":[]}`;
  past fixture timestamp will be stale when queried later.
- **Actual (23.8 ms):** HTTP `201`;
  `{"imported":1,"sites":["synthetic-site-b"],"row_errors":[]}`;
  one reading `id:"rd_8c0fece0dce36466ccd41fb3"`,
  `tenant_id:"ten_552edf2b9362bc06"`,
  `actor:"synthetic-pilot@example.invalid"`,
  `source:"csv_import"`, `measured_at:"2026-12-18T06:00:00+08:00"`,
  `fuel_level_l:100000.0`, `burn_lph:3000.0`, `reserve_l:40000.0`,
  `runway:{"hours_to_reserve":20.0,"hours_to_empty":33.33,"already_below_reserve":false}`.

### Step 4.4 — Verify sites and readings after loading

```bash
curl -sS -w "\nHTTP %{http_code}\n" -b "$COOKIES" "$BASE/api/pilot/sites"
curl -sS -w "\nHTTP %{http_code}\n" -b "$COOKIES" "$BASE/api/pilot/readings?site_id=synthetic-site-a&limit=50"
curl -sS -w "\nHTTP %{http_code}\n" -b "$COOKIES" "$BASE/api/pilot/readings?site_id=synthetic-never-seen&limit=50"
```

- **Expected:** sites `200` with `synthetic-site-a` and `synthetic-site-b`,
  each `reading_count:1`; site-a readings `200`, count `1`; unknown site
  `200 {"items":[],"count":0}` (scoped empty list).
- **Actual:**
  - Sites (**12.6 ms**): HTTP `200`, `count:2`; items:
    `synthetic-site-a` `reading_count:1`, `latest_measured_at:"2026-12-19T23:38:54+00:00"`,
    `latest_imported_at:"2026-12-19T23:38:54.971894+00:00"`;
    `synthetic-site-b` `reading_count:1`, `latest_measured_at:"2026-12-18T06:00:00+08:00"`,
    `latest_imported_at:"2026-12-19T23:38:54.993486+00:00"`.
  - Site-a readings (**12.4 ms**): HTTP `200`, `count:1`; item includes
    manual reading fields plus `runway` `32.14`/`44.05`/`false`.
  - Never-seen readings (**12.4 ms**): HTTP `200`, `{"items":[],"count":0}`.

### Step 4.5 — CLI + load-harness smoke (`scripts/atlasiq`)

All commands were run with `ATLASIQ_URL="$BASE"` and
`ATLASIQ_SESSION_FILE="$CLI_DIR/session.json"` (private path outside repo,
removed at cleanup). Every command exited `0`.

| Step/command (prefix `ATLASIQ_URL="$BASE" ATLASIQ_SESSION_FILE="$CLI_DIR/session.json"`) | Actual result | Duration |
| --- | --- | --- |
| `scripts/atlasiq doctor --json` | exit 0; `server.reachable:true`, `status:"ok"`, `mode:"synthetic"`, `auth.authenticated:false`, reason `not signed in` | 122.3 ms |
| `scripts/atlasiq login --email synthetic-pilot@example.invalid --json` | hidden `Pilot password:` prompt (pty); exit 0; `status:"authenticated"`; principal matches; `session_file:"$CLI_DIR/session.json"`; no cookie printed | 139.7 ms |
| `scripts/atlasiq health --json` | exit 0; `{"service":"AtlasIQ mining demo","status":"ok","mode":"synthetic"}` | 84.4 ms |
| `scripts/atlasiq sites --json` | exit 0; `items` count 2 (`synthetic-site-a`, `synthetic-site-b`) | 80.5 ms |
| `scripts/atlasiq runway synthetic-site-a --json` | exit 0; `hours_to_reserve:32.14`, `hours_to_empty:44.05`, `already_below_reserve:false`, `stale:false`, `future_clock_skew:false`, `assumptions` present | 76.1 ms |
| `scripts/atlasiq readings list --site synthetic-site-a --limit 50 --json` | exit 0; `items` count 1 | 74.2 ms |
| `MEASURED_AT="$(date -u +%Y-%m-%dT%H:%M:%SZ)"; scripts/atlasiq readings add --site-id synthetic-cli-site --measured-at "$MEASURED_AT" --tank-capacity-l 500000 --fuel-level-l 185000 --burn-lph 4200 --reserve-l 50000 --dry-run --json` | exit 0; `dry_run:true`, method POST path `/api/pilot/readings`, payload synthetic, `note:"No request sent; no data stored."` | 72.3 ms |
| `CLI_CSV="$WORK_DIR/cli/synthetic.csv"; printf ... > "$CLI_CSV"; scripts/atlasiq import "$CLI_CSV" --dry-run --json` | exit 0; `dry_run:true`, bytes 193, header 9 fields, rows 1, `note:"No request sent; no data stored. The server validates all rows atomically."` | 73.2 ms |
| `scripts/atlasiq import "$CLI_CSV" --json` | exit 0; `imported:1`, `sites:["synthetic-cli-site"]`, one `csv_import` reading, `row_errors:[]` | 75.5 ms |
| `scripts/atlasiq export --site synthetic-cli-site -o "$CLI_DIR/export.csv" --json` | exit 0; filename `atlasiq-synthetic-cli-site-readings.csv`, content type `text/csv; charset=utf-8`, bytes 205, sha256 `d8304a2a...156cf9`, row_count 1, output written | 76.7 ms |
| `scripts/atlasiq audit --json` | exit 0; own-tenant `items` (newest `data_export` for `synthetic-cli-site`; includes `reading_csv_import`) and `auth_entries` | 72.3 ms |
| `scripts/atlasiq logout --json` | exit 0; `{"status":"signed_out","server_revoked":true}` | 77.4 ms |

The CLI smoke created a third synthetic site `synthetic-cli-site` with one
imported reading; later backup/restore evidence includes that site (3
sites/readings total in the coherent snapshot). No CLI or load-harness failures
occurred.

## 6. Runway, unknown/stale behaviour and exports (Steps 5.1–5.3)

### Step 5.1 — Loaded site runway arithmetic and assumptions

```bash
curl -sS -w "\nHTTP %{http_code}\n" -b "$COOKIES" "$BASE/api/pilot/sites/synthetic-site-a/runway"
```

- **Expected:** `200`; `hours_to_reserve:32.14`, `hours_to_empty:44.05`,
  `already_below_reserve:false`, assumptions containing `fuel_level_l`,
  `burn_lph`, `reserve_l`, `measured_at`, `confirmed_delivery_counted`;
  fresh current synthetic reading `stale:false`, `future_clock_skew:false`.
- **Actual (13.2 ms):** HTTP `200`;
  `site_id:"synthetic-site-a"`, `tenant_id:"ten_552edf2b9362bc06"`,
  `reading_id:"rd_29a4286d8a43447661f6ffc9"`,
  `measured_at:"2026-12-19T23:38:54+00:00"`,
  `measured_by:"synthetic-pilot@example.invalid"`, `source:"manual"`,
  `stale:false`, `future_clock_skew:false`,
  `runway:{"hours_to_reserve":32.14,"hours_to_empty":44.05,"already_below_reserve":false,"assumptions":{"fuel_level_l":185000.0,"burn_lph":4200.0,"reserve_l":50000.0,"measured_at":"2026-12-19T23:38:54+00:00","confirmed_delivery_counted":false}}`.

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
    limit, not a failure.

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

### Step 6.1 — Tenant-scoped product audit API

```bash
curl -sS -w "\nHTTP %{http_code}\n" -b "$COOKIES" "$BASE/api/pilot/audit"
```

- **Expected:** `200` own-tenant `items` newest first + `auth_entries`; no
  passwords/raw session tokens; actor/detail may contain synthetic email and
  reading snapshots (confidential in real data).
- **Actual (12.8 ms):** HTTP `200`; `items` **6**, `auth_entries` **5**;
  `items` actions `["data_export","data_export_all","reading_csv_import","reading_manual"]`
  (includes persisted `action:"reading_manual"`, confirming the Step 4.2
  response-shape note); auth events
  `["login_succeeded","session_revoked","tenant_created","user_created"]`.
  Neither the synthetic password nor any session cookie string appeared in the
  audit response.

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

### Step 7.1 — Confirm support/escalation contact (blocked founder gate G4)

- **Expected:** named founder-approved support contact/escalation path.
- **Actual:** no command executed because the checklist/runbook states the
  support contact is **not yet published/placeholder**; **G4 remains open**.
  Synthetic dry run continued only. No external contact, signup or account was
  created. Not a rehearsal failure; real onboarding remains blocked.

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
  **Observed:** CSRF meta token value changed after restart
  (`csrf_refreshed_after_restart=true`); the saved session cookie survived,
  but cached CSRF from before restart was not reused. Refresh `/pilot` token
  before POST/DELETE after restart.

### Step 8.2 — Deployed/Render rollback (founder gate G2)

**Not executed — founder gate G2.** No deployment, Render action, DNS, TLS or
secret change occurred. Local rehearsal only.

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

- **Expected:** logout `200 {"status":"signed_out"}` with cleared cookie
  (`Max-Age=0`); old cookie gets `401` on session/data routes.
- **Actual:** logout (13.0 ms): HTTP `200`,
  `Set-Cookie: atlasiq_pilot_session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0`,
  body `{"status":"signed_out"}`. Session denial (26.8 ms):
  `after_logout_session=401`, `after_logout_sites=401`, body
  `{"error":"Sign in with a pilot account to continue.","request_id":"..."}`,
  HTTP `401`.
- **Final `ops_check.py --data-dir "$ATLASIQ_DATA_DIR" --limit 20` (34.3 ms):**
  exit `0`, `healthy:true`, all DBs `integrity:"ok"`;
  - `auth.sqlite3`: `tenants_count:1`, `users_count:1`, `sessions_count:2`,
    `active_sessions:0`, `auth_audit_count:6` (account remains; only current
    session revoked).
  - `pilot.sqlite3`: `pilot_readings_count:2` (site-a removed; site-b and CLI
    site remain), `pilot_audit_count:8`,
    `readings_by_tenant:{"ten_552edf2b9362bc06":2}`,
    `audit_by_tenant:{"ten_552edf2b9362bc06":8}` (prior reading snapshots
    retained).
  - `mining.sqlite3`: `integrity:"ok"`, `tables_count:18`.
- Local main server was then stopped gracefully (exit `0` in **181.2 ms**);
  temp cookie jar/exports/data were removed.

## 11. Full Python test suite (exact counts)

Run on the final A41 tree with project Python `3.12.16`, Node `v24.22.1` on
`PATH`, empty provider environment, `PYTHONDONTWRITEBYTECODE=1`:

```bash
PYTHONDONTWRITEBYTECODE=1 OPENAI_API_KEY='' OPENAI_MODEL='' \
  python -m unittest discover -s tests -p 'test_*.py'
```

- **Result on the final A41 tree:** **`Ran 742 tests in 113.571s` → `OK`, exit
  `0`, 0 failures/errors/skips**. This was run after the A27/A42 code changes
  and with this evidence doc present (docs do not affect tests). The
  rehearsal-specific component tests Step 1.4 were **29 tests OK in 7.733s**
  on their own.
- Targeted load harness default/8×10: **44 requests / 0 errors** (774.4 ms)
  and **408 requests / 0 errors** (1,041.3 ms), local loopback synthetic only.
- No production code or tests were changed by A41; existing suite covers
  cross-tenant/negative/quota/audit-chain paths outside this normal rehearsal.

## 12. Gaps and friction found (honest list)

1. **Checklist expectation mismatch (documentation only; not a backend bug,
   not BLOCKED):** Step 4.2 in
   [pilot-onboarding-backend-checklist.md](../pilot-onboarding-backend-checklist.md)
   line 221 says the `POST /api/pilot/readings` response has
   `audit.action is reading_manual`. Actual `201` response returns an `audit`
   object with no `action` key (`actor`, `source`, `site_id`, timestamps,
   metrics, `reading` snapshot, `reading_sha256`, `reading_id`); the persisted
   audit row returned later by `GET /api/pilot/audit` has
   `"action":"reading_manual"`. Code trace:
   `corridor_lifeline/pilot_data.py:187` computes/persists the action;
   `corridor_lifeline/mining_server.py:669` returns
   `stored[0]['audit']` from `audit_record`. No production change made (A41
   scope); recommend a docs-only checklist correction in a later lane. All
   other Step 4.2 expectations (including `reading.runway` `32.14`/`44.05` and
   matching `reading_id`) matched.
2. **`ops_check.py` flags reflect the caller shell, not the running server:**
   every ops_check run reported `"ATLASIQ_PILOT_ONLY":"unset (default false)"`
   and `"ATLASIQ_CLOUD_AUTO_AI":"unset (default false)"` because those values
   were passed inline to the server command, not exported in the operator
   shell. The server was nevertheless verified pilot-only by gating checks
   (`/api/v1/sites`/`/office/` `404`, `/api/ready` `mode:"pilot"`). Treat
   `ops_check.flags` as caller-environment labels, not live-process inspection;
   for real operations export approved non-secret flags in the shell if you
   want the labels to reflect them, and rely on HTTP gating/readiness for live
   verification.
3. **Interactive hidden prompts are friction for automation:**
   `pilot_admin create-user`, the curl login `getpass` pipeline and
   `scripts/atlasiq login --email ... --json` all require a terminal; they
   cannot be fed a password through a non-interactive pipe without a
   pseudo-terminal (or, for the CLI only, its documented
   `--password-stdin` flag, which the checklist Step 4.5 command does not
   show). This rehearsal used a pty with a generated synthetic password; no
   password/cookie/token was logged. Real operators must use an interactive
   terminal and never place passwords in argv/env/logs.
4. **CSRF token rotates on restart while session cookie survives:** after
   graceful stop/restart, `session_with_saved_cookie=200` and legacy gating
   remained correct, but the `/pilot` meta CSRF value changed. Refetch `/pilot`
   CSRF before writes after restart; do not reuse a cached token. Step 8.1
   says to repeat Step 1.2, which covers this.
5. **`pilot_backup` is unencrypted and does not lock/quiesce writers:** both
   baseline and post-data receipts reported `encrypted:false`; the helper ran
   while the local server was idle (no concurrent writes), and no lock exists
   to stop writers. Real data requires approved G3/G9 encrypted/offsite
   destination, key custody, retention/RPO/RTO and writer quiescing; snapshots
   preserve deleted data and are not an erasure tool. No production offsite/
   encrypted/cloud restore is implemented or verified.
6. **Restore-drill verification mutates the isolated copy:** isolated login
   added a session/auth-audit entry and isolated export appended
   `data_export_all`, so `ops_check` on the restored target showed
   `sessions_count:3`, `active_sessions:2`, `auth_audit_count:6`,
   `pilot_audit_count:7` versus the backup receipt's files. Main data was
   unchanged; keep restored targets isolated and compare expected content
   before/after verification side effects.
7. **Founder/operator gates remain open (real onboarding blocked):**
   Step 7.1 support/escalation contact is still unpublished/placeholder (G4),
   Step 8.2 cloud/Render rollback is G2, and deployment/DNS/TLS/host secrets
   (G02–G04), encrypted offsite backup/key custody/restore (G09),
   retention/account-closure/encryption policy (G12), legal/privacy terms
   (G05/G06), monitoring/capacity (G10/G14) and final security acceptance
   (G16) are not cleared. This rehearsal is **local synthetic evidence only**;
   no hosted/Render/TLS/512 MB/real-customer proof follows. No retention,
   account-closure or encryption-at-rest decision was made.
8. **Covered elsewhere / not exercised by this normal-flow rehearsal:**
   future timestamp >5 min rejection, +5-minute skew flag, cross-tenant probe,
   confirmed/unconfirmed delivery extension, formula-prefixed CSV export
   defence, quota/rate-limit `429`, audit hash-chain tamper checks and rejected-
   write audit rows were not individually recreated in these normal synthetic
   steps; existing tests in the full suite cover those paths (A12/A23/A24/A27/
   A40/A42 etc.). The component test command Step 1.4 ran **29 tests OK**;
   full suite result is in A41 DONE and `TASK-BOARD.md` row 47. A27 added local
   audit hash-chain verification after A38's lifecycle doc; retention/redaction
   and account closure still remain open policy decisions.

## 13. Source/route verification map

| Rehearsal item | Source on `origin/main` at `0b7e7c3` |
| --- | --- |
| Server start/ready/gating/shutdown/restart | `corridor_lifeline/mining_server.py` (`main`, `MiningService.readiness_status`, `pilot_only_blocked`, `canonical_gate_path`, `run_local_service`, `GracefulHTTPServer`), `corridor_lifeline/runtime_config.py` |
| `pilot_admin` tenant/user hidden prompts; 0700 private path | `corridor_lifeline/pilot_admin.py` (`main`, `_auth`), `corridor_lifeline/tenant_auth.py` (`create_tenant`, `create_user`, `prepare_private_directory`, `authenticate`, `revoke_session`) |
| Login/session/CSRF/cookie/logout | `corridor_lifeline/mining_server.py` (`_handle_get` `/pilot`, `_handle_post` `/api/pilot/login`/`logout`, `pilot_cookie`, `parse_unique_cookies`), `corridor_lifeline/dashboard_assets/pilot.html`, `corridor_lifeline/tenant_auth.py` (`_SESSION_TTL`, `resolve_session`) |
| Manual/CSV readings, runway, export, audit, unknown/stale | `corridor_lifeline/mining_server.py` (`pilot_add_reading`, `pilot_import_csv`, `pilot_list_sites`, `pilot_list_readings`, `pilot_runway`, `pilot_export`, `pilot_audit`, `pilot_delete_site_readings`), `corridor_lifeline/fuel_ingestion.py` (`validate_reading`, `parse_csv`, `runway`, `export_csv`, `audit_record`), `corridor_lifeline/pilot_data.py` (`PilotStore`) |
| CLI smoke (`scripts/atlasiq`) | `scripts/atlasiq` (`doctor`, `login`, `health`, `sites`, `runway`, `readings list/add`, `import`, `export`, `audit`, `logout`; `ATLASIQ_URL`, `ATLASIQ_SESSION_FILE`, `--dry-run`, `-o`, `--json`) |
| Load/smoke harness | `scripts/load_check.py` (`--concurrency`, `--rounds`, `--timeout`; loopback synthetic only) |
| `ops_check.py` read-only counts/redaction/exit codes | `scripts/ops_check.py` (`build_report`, `_inspect_auth`, `_inspect_pilot`, `--data-dir`, `--limit`) |
| `pilot_backup` backup/restore; `mining_admin` single file | `corridor_lifeline/pilot_backup.py` (`main`, `backup_pilot_data`, `restore_pilot_data`, `_read_manifest`), `corridor_lifeline/sqlite_backup.py`, `corridor_lifeline/mining_admin.py` (`main`, `copy_database`) |
| Component tests Step 1.4 | `tests/test_cloud_server.py`, `tests/test_pilot_only_gating.py` (29 tests OK in 7.733s) |
| Lifecycle/offboarding disclosure | [pilot-api-wiring.md](../pilot-api-wiring.md), [ops-monitoring-runbook.md](../ops-monitoring-runbook.md), [pilot-data-lifecycle-offboarding.md](pilot-data-lifecycle-offboarding.md) |

*Synthetic/local rehearsal evidence only; no real customer data, deployment,
DNS, secret, spend, signup, provider call, package install or buyer contact.*
