# Pilot onboarding backend checklist (operator runbook)

**Status:** operator checklist grounded in the code on `main` (A16, 19 December 2026). **Preparation only — no deployment, no buyer contact, no real customer data.** Founder gates are marked explicitly and must be approved by Jaydeane before any step marked founder-gated is acted on.

**Honest baseline — keep in every pilot conversation and record:** AtlasIQ is a solo-built working prototype for remote WA fuel runway. The current demo uses **synthetic operational data**. There are **no customers, pilots, revenue or measured savings yet**. The runway number is deterministic arithmetic from the user-supplied tank, burn, reserve and delivery assumptions; it is **not remaining fuel time now**, not a prediction, not a closure/risk guarantee and not an operational instruction. The 0–100 score is supporting context only. Proposed pricing, pilot scope and dates are discussion proposals for founder-led conversations, not commitments or first-touch claims.

**How to read this checklist**

- Replace every `<PLACEHOLDER>` with an approved local/synthetic value first. For dry runs use reserved-domain synthetic identities such as `synthetic-pilot@example.invalid`, fictional names and synthetic sites only. Never paste real customer data into this repo, shell output, tickets or chat.
- `BASE` is the exact origin of the server you are checking. For a local dry run use `http://127.0.0.1:8780` (the default `mining_server` port). For a deployed server use the approved `https://<approved-origin>` only under the deployment founder gate; `Origin` must be the configured public origin (or the local `http://127.0.0.1:<port>` origin). Do not put tokens, passwords or cookies in query strings or command arguments.
- Start a fresh shell for the examples and remove temporary cookie/export files when finished. The cookie jar is sensitive session material; never `cat`, commit or log it.
- Every command, route, script and env flag in this checklist is cited to its source file on `main`. The code paths are authoritative; if code changes, re-verify before using a step.

## 0. Founder gates before any real onboarding

These are decisions, not commands. Do not perform them as part of a synthetic dry run; stop and ask Jaydeane if any gate is missing.

| Gate | What Jaydeane must approve/confirm | Evidence to inspect | If missing |
|---|---|---|---|
| G1 — Buyer/pilot authorisation and honest stage | Approved pilot/buyer name, scope, written pilot terms, pricing and any data-handling agreement; acknowledgement that this is a solo prototype using synthetic demo data with no customers/pilots/revenue yet | [pilot-claims-register.md](pilot-claims-register.md), [buyer-top20-approval-packet.md](agent-team/buyer-top20-approval-packet.md), [CONTINUATION-ACCEPTANCE.md](agent-team/CONTINUATION-ACCEPTANCE.md), [atlasiq-pilot-offer.md](agent-team/atlasiq-pilot-offer.md) | Stop; do not use a real tenant, real identity or real readings. Continue local synthetic dry run only. |
| G2 — Deployment, DNS, TLS and secrets | Explicit approval for deployment/environment change, exact HTTPS public origin, `ATLASIQ_PILOT_ONLY=true` for any real pilot, secret-manager values (`ATLASIQ_ACCESS_TOKEN` 32–1024 printable chars, no values in repo/chat), one instance/one data-dir owner, `ATLASIQ_CLOUD_AUTO_AI=false` unless separately approved | `corridor_lifeline/cloud_server.py` (`load_config`, `run_cloud`, `cloud_lock`), [pilot-deployment-checklist.md](pilot-deployment-checklist.md), [deploy/render/README.md](../deploy/render/README.md), [ops-monitoring-runbook.md](ops-monitoring-runbook.md) | Stop; do not deploy, change Render/DNS, set secrets or test real data. Local loopback synthetic checks only. |
| G3 — Backup, restore, encryption, retention and offboarding | Approved encrypted backup/restore procedure, retention/offboarding decision, and who owns restore evidence; cloud backup/restore has not been rehearsed in the repo | [ops-monitoring-runbook.md](ops-monitoring-runbook.md) sections 5, 6, 9, 10; `corridor_lifeline/mining_admin.py` | Do not onboard real operational data; state honestly that cloud pilot data is not verified as backed up. Synthetic local only. |
| G4 — Support contact, escalation and monitoring | Named support contact and escalation path; founder-owned alerting/limits decisions (no uptime/error/cost alerting or published support email is configured yet); check the runbook status before promising support | [ops-monitoring-runbook.md](ops-monitoring-runbook.md) sections 2, 7, 10 | Do not onboard a real pilot; the runbook's support contact placeholder is not a live contact. |
| G5 — Legal/privacy/source rights and real-data approval | Written approval for real customer operational data, privacy/handling terms, retention, rights to any external source data, and any pricing/contract commitment | [pilot-claims-register.md](pilot-claims-register.md), [CONTINUATION-ACCEPTANCE.md](agent-team/CONTINUATION-ACCEPTANCE.md), [provider-rights-register.md](agent-team/provider-rights-register.md) | Keep all data synthetic/fictional; do not promise production readiness, compliance or provider rights. |

## 1. Prepare a local synthetic environment (no founder gate needed for loopback only)

### Step 1.1 — Choose an isolated data directory and start the local pilot server in pilot-only mode

```bash
export ATLASIQ_DATA_DIR="/absolute/private/path/atlasiq-pilot-onboarding"   # outside the repo; private directory
mkdir -p "$ATLASIQ_DATA_DIR" && chmod 700 "$ATLASIQ_DATA_DIR"
ATLASIQ_PILOT_ONLY=true ATLASIQ_ACCESS_TOKEN='' ATLASIQ_PUBLIC_ORIGIN='' \
  OPENAI_API_KEY='' OPENAI_MODEL='' \
  python -m corridor_lifeline.mining_server --host 127.0.0.1 --port 8780
```

- **Source:** `corridor_lifeline/mining_server.py` (`main`, `parse_pilot_only`, `MiningService`); local server allows loopback without a public origin/token, blocks legacy routes only when the flag is literally `true`, and accepts `--host`, `--port` and optional `--monitor` (do not pass `--monitor` for onboarding). Cloud entrypoint/config is `corridor_lifeline/cloud_server.py` (`load_config`, `run_cloud`, `cloud_lock`).
- **Expected:** process stays running and prints the local demo URL; startup does not raise a parser/config error. Keep this terminal open (or run it under your local process manager) and use a second terminal for the calls below.
- **Failure action:** startup exits/`ATLASIQ_PILOT_ONLY` parser error → flag must be exact lowercase `true` or `false` (not `yes`, `1`, `TRUE`, empty); fix and restart. Port in use → stop the old process or choose another local port and update `BASE`. Never switch pilot-only off to clear an error on a real pilot. See [ops-monitoring-runbook.md](ops-monitoring-runbook.md) section 7.
- **Founder gate:** starting a **deployed/cloud** runtime is G2; this loopback, tokenless, synthetic-only command is the local dry run. Never point the local run at `/var/data/atlasiq` or a real customer's data.

### Step 1.2 — Verify health, pilot-only gating and the pilot login shell/CSRF

```bash
BASE="${BASE:-http://127.0.0.1:8780}"
ORIGIN="$BASE"
curl -sS "$BASE/api/health"
curl -sS -o /dev/null -w 'legacy_sites=%{http_code}\n' "$BASE/api/v1/sites"
curl -sS -o /dev/null -w 'office=%{http_code}\n' "$BASE/office/"
curl -sS -o /dev/null -w 'pilot_session_without_cookie=%{http_code}\n' "$BASE/api/pilot/session"
curl -sS -o /dev/null -w 'pilot_page=%{http_code}\n' "$BASE/pilot"
COOKIES="$(mktemp)"
CSRF="$(curl -sS "$BASE/pilot" | sed -n 's/.*<meta name="atlasiq-token" content="\([^"]*\)".*/\1/p')"
test -n "$CSRF" || echo 'No CSRF token found; do not proceed'
```

- **Source:** `corridor_lifeline/mining_server.py` (`pilot_only_blocked`, `do_GET`, `do_POST`, `do_DELETE`, `pilot_cookie`); `docs/pilot-deployment-checklist.md` (gated surfaces and expected bodies).
- **Expected:** health `200 {"service":"AtlasIQ mining demo","status":"ok","mode":"synthetic"}`; `legacy_sites=404` and `office=404` with JSON `{"error":"Not found","request_id":"<id>"}` (error responses include a matching `request_id`/`X-Request-ID`); `pilot_session_without_cookie=401`; `pilot_page=200`; `CSRF` non-empty. `/pilot` HTML exposes the `atlasiq-token` meta value used for same-origin writes.
- **Failure action:** if any legacy path returns `200`, `401` or `403` instead of `404`, stop — pilot-only mode is not active or Host is wrong; do not onboard anyone. Fix `ATLASIQ_PILOT_ONLY` literal `true`, confirm exact `Host`, restart. A missing CSRF token means `/pilot` did not come from the pilot server or an asset/config is broken; do not attempt POSTs. `403 Host not allowed` means you used a different host/origin than the server expects. For a deployed origin, follow [pilot-deployment-checklist.md](pilot-deployment-checklist.md) and treat any mismatch as a release blocker (G2).
- **Founder gate:** public/deployed origin verification is G2.

### Step 1.3 — (Recommended) run the local loopback load/smoke harness

```bash
python scripts/load_check.py
```

- **Source:** `scripts/load_check.py` (A9) and [ops-monitoring-runbook.md](ops-monitoring-runbook.md) section 12. The harness creates its own disposable temp data/home directory, provisions a synthetic account, starts `python -m corridor_lifeline.mining_server` on loopback with `ATLASIQ_PILOT_ONLY=true` and blank credentials/no monitor, checks health and the pilot-only `404` probe, and runs concurrent synthetic logins/session/runway/CSV import/export.
- **Expected:** exit code `0`; JSON contains `"ok": true`, `"synthetic_data_only": true`, `"pilot_only": true`, `"totals": {"requests": 44, "errors": 0, ...}` with no secrets/PII/site IDs/reading values in output. Default own-server run uses 4 concurrent logins and 44 total requests; it does not use your `ATLASIQ_DATA_DIR`/server.
- **Failure action:** non-zero exit or `errors > 0` → read `error_classes` (for example `timeout`, `connection_error`, `http_*`); check the local Python environment, loopback port availability and server logs. Do not point this at real customer data or a deployed production service; it is a local synthetic smoke/load check only (see limits in the runbook section 12).
- **Founder gate:** none for local synthetic loopback. It does not verify Render/TLS/512 MB/soak or live `ATLASIQ_PILOT_ONLY`.

## 2. Provision the pilot tenant and user

Use the same `ATLASIQ_DATA_DIR` as the running server. For a **deployed** server, provisioning runs on the server host against the persistent data directory only under G2 and G5; never copy `auth.sqlite3` around or paste the password.

### Step 2.1 — Create the tenant

```bash
python -m corridor_lifeline.pilot_admin --data-dir "$ATLASIQ_DATA_DIR" create-tenant --name "Synthetic Operator A"
```

- **Source:** `corridor_lifeline/pilot_admin.py` (`create-tenant`, `_auth` → `TenantAuthStore.create_tenant`); `corridor_lifeline/tenant_auth.py`. The CLI is stdlib-only and accepts `--data-dir` (default `ATLASIQ_DATA_DIR` or `output/mining`).
- **Expected:** exit `0`; one-line JSON like `{"tenant_id": "ten_<16 hex>", "name": "Synthetic Operator A"}`. A tenant name must be non-empty and 160 characters or fewer for this CLI. Record the returned `tenant_id` in your private onboarding notes without customer PII.
- **Failure action:** nonzero exit / `Not created:` → fix name length, data-directory path or filesystem permissions; do not hand-create or edit SQLite tables. If a long name is rejected by `--name` length check, use the approved shorter tenant name. Re-run with the same `--data-dir` as the server so the server sees the tenant.
- **Founder gate:** G1/G5 for real tenant naming/legal entity and customer identity; use synthetic name only during dry run.

### Step 2.2 — Create the pilot user (hidden password prompt)

```bash
python -m corridor_lifeline.pilot_admin --data-dir "$ATLASIQ_DATA_DIR" create-user \
  --tenant-id "ten_<from step 2.1>" --email "synthetic-pilot@example.invalid" --role admin
```

- **Source:** `corridor_lifeline/pilot_admin.py` (`create-user`; `getpass.getpass` twice; `--role` choices `member`/`admin`, default `member`); `corridor_lifeline/tenant_auth.py` (`create_user`, `_email`, `_password_valid`, PBKDF2-HMAC-SHA256 hashing).
- **Expected:** hidden prompts `Pilot password (minimum 12 characters):` and `Repeat password:` in an interactive terminal; exit `0`; JSON like `{"user_id":"usr_<16 hex>","tenant_id":"ten_...","email":"synthetic-pilot@example.invalid","role":"admin"}` (email normalised lowercase). Password must be 12 characters or more (up to 4096 bytes) and must never be passed as a CLI argument, env value, log line or chat text. Use `--role member` unless the pilot actually needs the `admin` label; role is stored on the principal but both roles use the same tenant-scoped `/api/pilot/*` routes in this backend.
- **Failure action:** exit `2` / `Not created:` → wrong tenant id, invalid email, duplicate email (`That email already has an account`), or password too short/mismatch (password mismatch is a CLI parser error); verify `tenant_id` from step 2.1 and use a valid synthetic reserved-domain email of 254 chars or fewer. `getpass` cannot read a hidden prompt in a non-interactive pipeline; run it in an interactive terminal, do not paste the password into argv/env. There is **no** user-deletion command in `pilot_admin.py`.
- **Founder gate:** G1/G5 for a real user's identity, consent/legal basis and role; use synthetic identity only during dry run.

### Step 2.3 — Verify provisioning and audit records read-only

```bash
python scripts/ops_check.py --data-dir "$ATLASIQ_DATA_DIR" --limit 5
```

- **Source:** `scripts/ops_check.py` (`build_report`; opens SQLite `mode=ro`, no network/writes; `--limit` 1–200). See [ops-monitoring-runbook.md](ops-monitoring-runbook.md) section 4.
- **Expected:** exit `0`; JSON `"healthy": true`; `auth.sqlite3` exists with `integrity: "ok"`, `tenants_count >= 1`, `users_count >= 1`; `recent_auth_audit` includes `tenant_created` and `user_created`; `flags.ATLASIQ_PILOT_ONLY` reports the safe state label (never a secret value). Actor emails in pilot audit are replaced by 8-character SHA-256 references; detail JSON is omitted.
- **Failure action:** exit `1`/`"healthy": false` or missing database → stop, preserve all three SQLite files (`auth.sqlite3`, `pilot.sqlite3`, `mining.sqlite3`) and logs; do not create/migrate/edit DBs by hand or restore over live data. Follow [ops-monitoring-runbook.md](ops-monitoring-runbook.md) section 7 and escalate corruption/unreadable state to the founder. If counts are missing because the data dir differs from the server's, fix `ATLASIQ_DATA_DIR` and rerun.
- **Founder gate:** none for local read-only check; real data/snapshot review is G5.

## 3. Sign in and verify the pilot session

### Step 3.1 — Fetch a fresh CSRF token and log in through the pilot route

```bash
CSRF="$(curl -sS "$BASE/pilot" | sed -n 's/.*<meta name="atlasiq-token" content="\([^"]*\)".*/\1/p')"
python3 -c 'import getpass,json; print(json.dumps({"email":"synthetic-pilot@example.invalid","password":getpass.getpass("Pilot password: ")}))' \
  | curl -sS -i -c "$COOKIES" -X POST "$BASE/api/pilot/login" \
      -H "Origin: $ORIGIN" -H "X-AtlasIQ-Token: $CSRF" -H 'Content-Type: application/json' \
      --data-binary @-
```

- **Source:** `corridor_lifeline/mining_server.py` (`_handle_post` `/api/pilot/login`, `pilot_login`, `pilot_cookie`, `limited(('pilot-login', ip), 20)`); `corridor_lifeline/tenant_auth.py` (`authenticate`, `_SESSION_TTL = 12 * 3600`, `_MAX_FAILURES = 5`, `_LOCK_SECONDS = 900`). The route requires the same-origin `Origin` and page CSRF header; the password is typed at a hidden prompt and sent in the JSON body, not argv.
- **Expected:** `200` with JSON `{"status":"authenticated","principal":{"user_id":"usr_...","tenant_id":"ten_...","email":"...","role":"..."}}`; `Set-Cookie: atlasiq_pilot_session=<opaque>; HttpOnly; SameSite=Strict; Path=/; Max-Age=43200` (adds `Secure` only when the configured public origin is `https://`). Cookie jar `$COOKIES` is written outside the repo; keep it private and `rm -f "$COOKIES"` when done.
- **Failure action:** `403 {"error":"Same-origin authorization required. Reload the page.",...}` → refetch `/pilot` CSRF, check exact `Origin` matches `$BASE`/configured public origin and Host is allowed; `401 {"error":"Invalid email or password",...}` → check synthetic account/password without retrying more than 5 failures (5 failures lock the account for 15 minutes and locked accounts still get generic `401`); `429 {"error":"Too many sign-in attempts; wait one minute",...}` → stop and wait for the in-process IP limit (20/min); `400`/`422` → JSON body/fields or content type/Host/Size problem. Do not use shared `/api/login` under `ATLASIQ_PILOT_ONLY=true` (it is blocked with `404`); source `mining_server.py` and `tenant_auth.py`.
- **Founder gate:** G2 for a deployed public HTTPS origin/credentials; no real user password during dry run.

### Step 3.2 — Confirm the session and pilot namespace

```bash
curl -sS -b "$COOKIES" "$BASE/api/pilot/session"
```

- **Source:** `corridor_lifeline/mining_server.py` (`pilot_get` `/api/pilot/session`; `pilot_principal` → `TenantAuthStore.resolve_session`).
- **Expected:** `200 {"principal":{"user_id":"usr_...","tenant_id":"ten_...","email":"...","role":"..."}}`. Without a cookie or with an expired/revoked cookie the route returns `401 {"error":"Sign in with a pilot account to continue.",...}`.
- **Failure action:** `401` → sign in again with step 3.1; do not reuse a cookie across different bases. `404` would mean the route is blocked/misconfigured (not expected for `/api/pilot/*` in pilot-only mode); check `ATLASIQ_PILOT_ONLY`/server URL. Never copy the cookie into tickets, docs or chat.
- **Founder gate:** G2 for public origin.

## 4. Load the first synthetic data (baseline, manual and CSV)

### Step 4.1 — Verify empty/unknown-data behaviour before any reading

```bash
curl -sS -b "$COOKIES" "$BASE/api/pilot/sites"
curl -sS -b "$COOKIES" "$BASE/api/pilot/sites/synthetic-never-seen/runway"
curl -sS -b "$COOKIES" "$BASE/api/pilot/export.csv"
```

- **Source:** `corridor_lifeline/mining_server.py` (`pilot_list_sites`, `pilot_runway`, `pilot_export`, `_handle_get`); `corridor_lifeline/pilot_data.py` (`PilotStore.latest_reading`, `export_readings`).
- **Expected for a fresh tenant:** `/api/pilot/sites` → `200 {"items":[],"count":0}`; runway for an unknown site → `404 {"error":"No ingested readings for this site","request_id":"..."}`; all-sites export with no readings → `404 {"error":"No ingested readings found for export","request_id":"..."}`. Unknown data is an explicit no-readings error, never a fake `0` runway number.
- **Failure action:** if a fresh tenant already shows sites/readings, verify you are on the intended `ATLASIQ_DATA_DIR` and tenant, and stop before deleting anything blindly; if any unknown site returns a numeric runway or another tenant's data, stop — treat as a tenant-isolation/data-integrity incident, preserve evidence and escalate to the founder. Do not substitute shared demo values from `mining.sqlite3`.
- **Founder gate:** local synthetic only for dry run; real tenant data is G1/G5.

### Step 4.2 — Add one manual synthetic reading

```bash
MEASURED_AT="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
curl -sS -i -b "$COOKIES" -X POST "$BASE/api/pilot/readings" \
  -H "Origin: $ORIGIN" -H "X-AtlasIQ-Token: $CSRF" -H 'Content-Type: application/json' \
  --data-binary "{\"site_id\":\"synthetic-site-a\",\"measured_at\":\"$MEASURED_AT\",\"tank_capacity_l\":500000,\"fuel_level_l\":185000,\"burn_lph\":4200,\"reserve_l\":50000}"
```

- **Source:** `corridor_lifeline/mining_server.py` (`pilot_add_reading`, `_normalise_manual_reading`, `_handle_post` `/api/pilot/readings`); `corridor_lifeline/fuel_ingestion.py` (`validate_reading`, `runway`); `corridor_lifeline/pilot_data.py` (`PilotStore.insert_readings`).
- **Expected:** `201` with `{"reading":{...},"audit":{...}}`; `reading.tenant_id` is the session tenant (never a body-supplied tenant), `reading.actor` is the session email (actor/tenant fields in the body are ignored/not accepted as identity), `reading.source` is `"manual"`, `reading.id` starts `rd_`; for these synthetic numbers `reading.runway.hours_to_reserve` is `32.14`, `hours_to_empty` `44.05`, `already_below_reserve` `false`, and `audit.action` is `reading_manual` with `reading_id` equal to the reading id. The session actor is recorded, not a caller-supplied `actor`.
- **Failure action:** `422 {"error":"Reading validation failed","errors":[...]}` → fix the payload; validation requires: `site_id` non-empty ≤128 chars and no formula prefixes (`= + - @ '`) or control chars; `measured_at` ISO with timezone (e.g. `+08:00` or `Z`) and **no more than 5 minutes in the future**; `tank_capacity_l > 0`; `fuel_level_l >= 0` and `<= tank_capacity_l`; `burn_lph > 0`; `reserve_l >= 0` and `< tank_capacity_l`; `next_delivery_at` and `next_delivery_l` given together if either is supplied, with delivery not before `measured_at`; `delivery_confirmed` accepted values include yes/no/true/false/1/0/confirmed/unconfirmed (boolean accepted for manual). `400` → malformed/duplicate-key/non-object JSON, wrong content type or body >32,768 bytes; `401` → re-login; `403` → Origin/CSRF/Host; `503` → storage unavailable; do not retry writes blindly. Cite `fuel_ingestion.validate_reading`, `mining_server.py`.
- **Founder gate:** real reading data is G1/G5; synthetics only until approved.

### Step 4.3 — Import a synthetic CSV atomically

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

- **Source:** `corridor_lifeline/fuel_ingestion.py` (`TEMPLATE_HEADER`, `TEMPLATE_EXAMPLE`, `parse_csv`, `validate_reading`, `_MAX_ROWS = 500`, `_MAX_BYTES = 1_000_000`, `_MAX_FIELD = 4096`); `corridor_lifeline/mining_server.py` (`pilot_import_csv`, `_handle_post` `/api/pilot/readings/import`). CSV body is raw UTF-8 `text/csv` (or `application/csv`), not multipart/JSON. Canonical units only: litres and litres/hour; timestamps must include timezone; no unit conversion.
- **Expected:** `201 {"imported":1,"sites":["synthetic-site-b"],"readings":[...],"row_errors":[]}` (or `imported:n` for multiple rows). Optional columns are `next_delivery_at,next_delivery_l,delivery_confirmed`; `delivery_confirmed` accepts `yes/true/1/confirmed` and `no/false/0/unconfirmed`, and only a confirmed delivery is counted by the runway calculation. The fixture timestamp is in the past, so that reading is stale if queried later; replace with a current timezone-aware time for a fresh reading.
- **Failure action:** `422 {"error":"CSV contains row errors; no rows imported","row_errors":[{"row":N,"errors":[...]}],"imported":0}` → **nothing was stored** (atomic rejection); fix every listed row/duplicate (`site_id`+`measured_at` within the file) and reupload. Validation includes row limits (>500 data rows), field limits, missing/unknown/duplicate headers, wrong field counts, invalid numbers/dates, future `measured_at` (>5 minutes ahead) and delivery/range constraints. `400` → wrong Content-Type (must be `text/csv`/`application/csv`), invalid UTF-8, empty body or body larger than 1,000,000 bytes, or malformed request; `401`/`403`/`503` as above. Re-uploading a valid file creates new readings; there is no cross-upload duplicate detection and no unit conversion. Cite `fuel_ingestion.parse_csv`, `mining_server.py`.
- **Founder gate:** real CSV/customer data is G1/G5; only synthetic CSV in dry run.

### Step 4.4 — Verify sites and readings after loading

```bash
curl -sS -b "$COOKIES" "$BASE/api/pilot/sites"
curl -sS -b "$COOKIES" "$BASE/api/pilot/readings?site_id=synthetic-site-a&limit=50"
curl -sS -b "$COOKIES" "$BASE/api/pilot/readings?site_id=synthetic-never-seen&limit=50"
```

- **Source:** `corridor_lifeline/mining_server.py` (`pilot_list_sites`, `pilot_list_readings`, `_handle_get` `/api/pilot/readings`); `corridor_lifeline/pilot_data.py` (`list_sites`, `list_readings`, `utc_instant` ordering). Default `limit` for `/api/pilot/readings` is 100; allowed range 1–500 (`Invalid limit; use an integer from 1 to 500` → 422).
- **Expected:** `/api/pilot/sites` lists only own-tenant sites with `reading_count`, `latest_measured_at`, `latest_imported_at` (both synthetic sites after steps 4.2/4.3); site readings return `{"items":[...],"count":n}` newest by UTC `measured_at` first; a never-seen/foreign site returns `{"items":[],"count":0}` without leaking another tenant's rows.
- **Failure action:** `401` → re-login; `422` with limit error → use 1–500; missing readings → recheck whether the CSV was rejected (step 4.3) or the site ID differs; any foreign/other-tenant data or cross-tenant count → stop and escalate security/data-integrity incident. Do not query SQLite directly to work around the API.
- **Founder gate:** G1/G5 for real data.

## 5. Verify runway output, stale/unknown behaviour and exports

### Step 5.1 — Read the runway for a loaded site and check the arithmetic/assumptions

```bash
curl -sS -b "$COOKIES" "$BASE/api/pilot/sites/synthetic-site-a/runway"
```

- **Source:** `corridor_lifeline/mining_server.py` (`pilot_runway`, `_handle_get` `/api/pilot/sites/<site>/runway`); `corridor_lifeline/fuel_ingestion.py` (`runway`); `corridor_lifeline/pilot_data.py` (`latest_reading`, observation cutoff `MAX_OBSERVATION_CLOCK_SKEW_SECONDS = 300`). Response fields include `site_id`, `tenant_id`, `reading_id`, `measured_at`, `imported_at`, `measured_by`, `source`, `stale`, `future_clock_skew`, `as_of`, `runway`.
- **Expected:** `200` for synthetic-site-a with `runway.hours_to_reserve` `32.14`, `runway.hours_to_empty` `44.05`, `runway.already_below_reserve` `false`, and `runway.assumptions` containing `fuel_level_l`, `burn_lph`, `reserve_l`, `measured_at`, `confirmed_delivery_counted`. If the latest accepted reading is older than 24 hours (or the fixture timestamp is in the past), `stale` is `true`; a fresh reading at the current time is `stale:false` and `future_clock_skew:false`. The server accepts readings up to 5 minutes ahead of its clock, but flags any ahead-of-clock reading `future_clock_skew:true` and `stale:true`; treat that as not current and re-enter a current reading. If a confirmed delivery is supplied before reserve is exhausted, `runway.hours_to_reserve_with_confirmed_delivery` appears and `confirmed_delivery_counted` is `true`; an unconfirmed delivery is not counted.
- **Failure action:** `404 {"error":"No ingested readings for this site",...}` → unknown/no readings or wrong site/tenant; import the approved reading first, do not fabricate a value. `401` → re-login; `403` → session/Host/Origin issue; `503`/timeout → storage/process failure (runbook section 7). If the runway arithmetic/assumption fields are missing or a stale reading is presented as current, stop and escalate a data-integrity issue; do not make operational decisions from it.
- **Founder gate:** real operational decisions/data are G1/G5; the prototype is not a prediction or guarantee.

### Step 5.2 — Unknown, stale, future-skew and cross-tenant checks

```bash
curl -sS -b "$COOKIES" "$BASE/api/pilot/sites/synthetic-never-seen/runway"
curl -sS -b "$COOKIES" "$BASE/api/pilot/sites/synthetic-site-b/runway"
```

- **Source:** `corridor_lifeline/mining_server.py` (`pilot_runway`, `pilot_get_reading`, `pilot_list_readings`); `corridor_lifeline/pilot_data.py` (`latest_reading`, `utc_instant`, `MAX_OBSERVATION_CLOCK_SKEW_SECONDS`); `corridor_lifeline/tenant_auth.py` (`require_tenant`).
- **Expected:** unknown/never-seen site (or no non-future reading for it) → `404 {"error":"No ingested readings for this site"}`; the server never substitutes `0`, the synthetic demo value or another tenant's reading. An old latest reading returns `200` with `"stale": true` and its `measured_at`/`reading_id`; readings more than 5 minutes in the future are rejected (`422` manual/CSV), while a reading within the +5-minute acceptance skew that is ahead of the server clock is flagged `future_clock_skew:true`/`stale:true` and is not silently treated as fresh. Cross-tenant site IDs/reading IDs return the same `404`/no data as unknown IDs.
- **Failure action:** any non-404 numeric runway for an unknown site, or any data leak from another tenant → stop, preserve request/response evidence (no cookies/passwords), escalate as a security/data-integrity incident to the founder; do not continue onboarding.
- **Founder gate:** none for local synthetic; real tenant isolation/data review is G5.

### Step 5.3 — Export CSV (data portability) and understand its audit side effect

```bash
EXPORT_FILE="$(mktemp)"
curl -sS -b "$COOKIES" -D - -o "$EXPORT_FILE" "$BASE/api/pilot/sites/synthetic-site-a/export.csv"
head -n 2 "$EXPORT_FILE"
curl -sS -b "$COOKIES" -D - -o "$EXPORT_FILE" "$BASE/api/pilot/export.csv"
```

- **Source:** `corridor_lifeline/mining_server.py` (`pilot_export`, `pilot_get` `/api/pilot/sites/<site>/export.csv` and `/api/pilot/export.csv`); `corridor_lifeline/fuel_ingestion.py` (`export_csv`, `TEMPLATE_HEADER`); `corridor_lifeline/pilot_data.py` (`export_readings`, `add_audit`).
- **Expected:** `200`, `Content-Type: text/csv; charset=utf-8`, `Content-Disposition: attachment; filename="atlasiq-<safe-site>-readings.csv"` for one site (e.g. `atlasiq-synthetic-site-a-readings.csv`) or `atlasiq-all-sites-readings.csv` for all sites; CSV header is the template header and contains only the authenticated tenant's readings. **Export is not read-only:** it appends a `data_export` audit event for a single site or `data_export_all` for all sites. Unknown/no-reading site → `404 {"error":"No ingested readings found for export"}`; empty all-sites export → same 404.
- **Failure action:** `404` → no readings/unknown site; check step 4.4. `401` → re-login. `503` → storage failure. Treat exported CSVs as confidential pilot data (they contain actor email, readings and audit metadata); keep them protected, do not commit/chat, and remove temporary files after the approved purpose. There is no cross-upload duplicate protection on re-import and no editable-reading UI.
- **Founder gate:** exporting real customer data is G1/G5; local synthetic only for dry run.

## 6. Review the audit trail

### Step 6.1 — Tenant-scoped audit through the product API

```bash
curl -sS -b "$COOKIES" "$BASE/api/pilot/audit"
```

- **Source:** `corridor_lifeline/mining_server.py` (`pilot_audit`, `pilot_get` `/api/pilot/audit`); `corridor_lifeline/pilot_data.py` (`list_audit`, newest first, default limit 200); `corridor_lifeline/tenant_auth.py` (`audit_for_tenant`, 100 auth entries). Product audit actions include `reading_manual`, `reading_csv_import`, `data_export`, `data_export_all` and (after deletion) `data_deletion`; auth events include `tenant_created`, `user_created`, `login_succeeded`, `login_failed`, `login_locked`, `session_revoked`, `tenant_access_denied`.
- **Expected:** `200 {"items":[own-tenant pilot audit newest first],"auth_entries":[own-tenant auth audit newest first]}`. Audit rows never contain passwords or raw session tokens; note that `actor` / `detail` contain account email PII and pilot reading snapshot values. Foreign tenant data must not appear.
- **Failure action:** `401` → re-login; unexpected cross-tenant or missing audit actions → stop and escalate; do not paste emails, readings, tokens or full audit JSON into chat, tickets, commits or docs. Use the redacted local check (step 6.2) when sharing diagnostics.
- **Founder gate:** real audit/PII review is G1/G5; restrict access to authorised operator/founder.

### Step 6.2 — Read-only local integrity/count check for support evidence

```bash
python scripts/ops_check.py --data-dir "$ATLASIQ_DATA_DIR" --limit 20
```

- **Source:** `scripts/ops_check.py` (`build_report`, `mode=ro`, no network/writes; `--limit` 1–200). Fields include `healthy`, per-database `exists`/`integrity`/size/counts, `auth.sqlite3` tables/counts/active sessions/recent auth audit, `pilot.sqlite3` readings/audit counts and recent pilot audit with `actor_ref` (8-char SHA-256) and no `detail` JSON, and safe env-flag states.
- **Expected:** exit `0` and `"healthy": true` with `PRAGMA integrity_check` `ok` for existing `auth.sqlite3`, `pilot.sqlite3`, `mining.sqlite3`; counts match onboarding (at least 1 tenant/user, readings/audit increments from steps 4–5); invalid/missing databases are reported honestly (missing files are not created). The script never prints secrets; it is a review aid, not monitoring.
- **Failure action:** exit `1`/unhealthy → stop writes, preserve DB copies and logs, follow [ops-monitoring-runbook.md](ops-monitoring-runbook.md) section 7, escalate to founder; do not run SQLite surgery or restore over live data. If databases are missing, check `ATLASIQ_DATA_DIR` matches the server and that the server has started/created the files; do not create them manually.
- **Founder gate:** local synthetic check none; sharing/restoring real data is G3/G5.

## 7. Support, incident first response and escalation

### Step 7.1 — Confirm the founder-approved support/escalation contact before onboarding

- **Command/route:** none — this is **founder gate G4**. Inspect [ops-monitoring-runbook.md](ops-monitoring-runbook.md) section 10 and the founder-approved onboarding record. The runbook currently states that the support contact and escalation email are **not yet published**; do not invent one or promise support a real pilot cannot receive.
- **Expected:** a named, founder-approved support contact, escalation path and response expectation recorded for this pilot; alerting status acknowledged honestly (no uptime/error/cost alerts, status page, Sentry/error tracker or application access log configured yet; Render platform notices and manual checks are the baseline).
- **Failure action:** if the contact/escalation record is missing or still a placeholder, stop before real onboarding; continue synthetic dry run only and ask the founder to fill it. Do not contact any buyer or create an external account/service.
- **Founder gate:** G4 (and G2 for any monitoring/provider signup, which this checklist does not perform).

### Step 7.2 — First-response evidence collection and triage

```bash
curl -sS -o /dev/null -w 'health=%{http_code}\n' "$BASE/api/health"
curl -sS -o /dev/null -w 'session=%{http_code}\n' -b "$COOKIES" "$BASE/api/pilot/session"
python scripts/ops_check.py --data-dir "$ATLASIQ_DATA_DIR" --limit 20
```

- **Source:** `corridor_lifeline/mining_server.py` (`_handle_get`, `reply`, `security_headers`, `log_structured_error`, `route_for_log`, `do_*`; `/api/health`, `/api/pilot/session`); `scripts/ops_check.py`; [ops-monitoring-runbook.md](ops-monitoring-runbook.md) sections 1, 2, 7, 8, 10. Error responses carry `X-Request-ID` and JSON `request_id`; structured stderr error lines contain only `request_id`, normalized `route`, `status` and `error_class`. Health proves only that the HTTP process answers and passes Host validation — it does not check SQLite, disk, collectors, workers, source freshness, model spend or deployed commit.
- **Expected for normal operation:** `health=200`; `session=200` with a valid pilot cookie (`401` means re-login); `ops_check.py` exit `0` and `healthy:true`. For an incident, capture the time in AWST, the exact route template (never query strings/cookies/tokens), HTTP status, `request_id`/`X-Request-ID` and `error_class`; never paste passwords, cookies, tokens, email addresses, reading values, raw audit JSON or full database files into tickets/chat/commits.
- **Failure action (use runbook section 7):**
  - **Startup/config failure:** `ATLASIQ_PILOT_ONLY`, `ATLASIQ_CLOUD_AUTO_AI`, `PORT`, `ATLASIQ_CLOUD_DAILY_ATTEMPTS`, origin or token error → check environment in the secret manager without printing values; flags accept only literal lowercase `true`/`false`; startup fails closed, fix and redeploy only under G2; do not turn pilot-only off on a real pilot.
  - **SQLite lock / `503` storage errors:** confirm one HTTP process per data directory (and one Render instance; `cloud_lock` rejects a duplicate cloud owner); wait for deploy/restart to finish; never delete `-wal`/`-shm`/lock files or databases; if wedged, restart via the approved process/Render action under G2 and check integrity on a copy.
  - **Corruption/integrity failure:** stop the service, preserve all three DB files and logs, run `scripts/ops_check.py` against a copy, do not improvise writes/restores on the live file; use a verified backup/restore only under G3, otherwise escalate to founder.
  - **Disk full:** check disk/instance usage, do not manually delete live SQLite files, preserve/obtain an approved backup, expand/clean only with founder approval; restart under G2 and verify health + pilot session.
  - **Expected pilot-only `404`s:** `/office/`, `/api/mining/*`, `/api/v1/*`, shared `/api/login` and replay paths returning `404 {"error":"Not found","request_id":"..."}` are the intended block — not an outage; do not disable the flag.
  - **TLS/custom domain:** `atlasiqco.com` certificate failures (audit 18 Dec) → use the provider HTTPS origin until founder fixes the certificate/domain; do not claim the custom domain works.
  - **Data-loss/security suspicion:** stop onboarding, preserve evidence, escalate immediately to the founder; no hidden retries or direct SQLite edits.
- **Founder gate:** G2 for any deployment/Render action/restart/config change, G3 for restore, G4 for support contact/alerting; none of those external actions are performed by this checklist.

## 8. Rollback, restart and backup/restore outline

### Step 8.1 — Stop/restart the local dry-run server

- **Command/route:** in the server terminal send `Ctrl+C` (or stop the local process manager); `corridor_lifeline/mining_server.py` `main()` catches `KeyboardInterrupt` and calls `service.close()` in `finally`. Restart with the Step 1.1 command against the same `ATLASIQ_DATA_DIR`, then repeat Step 1.2 and Step 3.1/3.2.
- **Expected:** local process exits cleanly; after restart `/api/health` is `200`, `/api/pilot/session` becomes `200` after login with the existing account (pilot sessions live in `auth.sqlite3` and survive a same-data restart; shared-token demo sessions do not), and the pilot-only `404` checks still pass. Only one HTTP process may own a data dir (`corridor_lifeline/cloud_server.py` `cloud_lock` for cloud).
- **Failure action:** port already in use or duplicate owner error → stop the old process/find the stale process before restarting; do not start a second server on the same data dir; data directory permission/disk errors → fix permissions/disk under runbook section 7 and preserve evidence.
- **Founder gate:** none for loopback synthetic; cloud/Render restart is G2.

### Step 8.2 — Deployed/Render rollback if a deployment is ever approved

- **Command/route:** **founder gate G2 — do not execute in this onboarding dry run.** Use Render's approved rollback/redeploy to the last reviewed good revision/image and the documented checks in [ops-monitoring-runbook.md](ops-monitoring-runbook.md) section 9 and [pilot-deployment-checklist.md](pilot-deployment-checklist.md); verify `/api/health`, pilot login/session and blocked-route `404`s after the rollback.
- **Expected:** the approved revision is serving with `ATLASIQ_PILOT_ONLY=true` (strict literal), `ATLASIQ_CLOUD_AUTO_AI=false` unless separately approved, exact HTTPS origin, valid secret-manager token and one instance/data dir owner; keep a compatible tested data backup per G3. Automatic deploys are off.
- **Failure action:** any blocked route returning `200`/`401`/`403` instead of `404`, a crash loop, missing persistent data, or uncertain env/secret state → stop, do not onboard, roll back again/forward only with founder approval, and record the incident. **Pre-A6 rollback hazard:** `ATLASIQ_PILOT_ONLY` was added in A6 (`882beb4`); rolling back to a revision before A6 ignores the flag and exposes legacy `/office/`, `/api/mining/*`, `/api/v1/*` and replay surfaces. For any pilot with real data, do not roll back before A6 unless legacy access is blocked at the proxy or data is removed, and only with founder approval. `ATLASIQ_PILOT_ONLY=true` does not stop background collectors/Chief/workflow scheduler; keep `ATLASIQ_CLOUD_AUTO_AI=false` unless approved.
- **Founder gate:** G2 (deployment/rollback/secrets) and G3 (backup/restore); this checklist itself performs no deployment or remote changes.

### Step 8.3 — Backup/restore commands if an approved procedure requires them

```bash
# Backup ONE SQLite file to a NEW path outside the repo/disk (repeat for auth.sqlite3, pilot.sqlite3, mining.sqlite3 as approved):
python -m corridor_lifeline.mining_admin backup \
  --database "$ATLASIQ_DATA_DIR/pilot.sqlite3" \
  --file "/approved/encrypted-volume/pilot-backup.sqlite3"

# Restore into a NEW isolated target, never over the live database:
python -m corridor_lifeline.mining_admin restore \
  --database "/isolated/restore-check.sqlite3" \
  --file "/approved/encrypted-volume/pilot-backup.sqlite3"
```

- **Source:** `corridor_lifeline/mining_admin.py` (`backup`, `restore`, `copy_database`, SQLite backup API, `PRAGMA integrity_check`, refuses existing/symlink target, reports SHA-256 and `"encrypted": false`); [ops-monitoring-runbook.md](ops-monitoring-runbook.md) sections 5 and 6. Cloud state spans **all three** files (`auth.sqlite3`, `pilot.sqlite3`, `mining.sqlite3`); a single-file copy is not complete pilot backup.
- **Expected:** backup/restore exit `0` as applicable, prints JSON with path, SHA-256, `"integrity":"ok"`, `"encrypted":false`; restore target must not already exist. Restore verification runs the app against the isolated copy and checks `/api/health`, pilot login/session, sites/readings/runway/export/audit and DB integrity.
- **Failure action:** nonzero exit / destination exists / integrity failure → stop; preserve source and logs; never overwrite the live DB, delete WAL/SHM or invent a backup. The repo has **no** verified automated/encrypted cloud backup or rehearsed cloud restore; without an approved verified backup, state honestly that pilot data is not backed up and escalate to the founder.
- **Founder gate:** G3 (and G2 for cloud/service stop/cutover); no backup/restore execution is performed by this checklist on real data.

## 9. Offboarding and data deletion

### Step 9.1 — Export the approved tenant data before deletion/offboarding

```bash
EXPORT_FILE="$(mktemp)"
curl -sS -b "$COOKIES" -D - -o "$EXPORT_FILE" "$BASE/api/pilot/export.csv"
```

- **Source:** `corridor_lifeline/mining_server.py` (`pilot_export` all-sites `/api/pilot/export.csv`; single-site `/api/pilot/sites/<site>/export.csv`); `corridor_lifeline/fuel_ingestion.py` (`export_csv`); `corridor_lifeline/pilot_data.py` (`export_readings`, `add_audit`).
- **Expected:** `200 text/csv` with the template header and own-tenant readings; file named `atlasiq-all-sites-readings.csv`; appends `data_export_all` audit event (single-site export appends `data_export`). Hand the protected file only to the approved recipient; do not commit or paste it.
- **Failure action:** `404` → no readings; `401` → re-login; `503` → storage failure; export is not a substitute for a verified backup. Keep the file secure and remove temporary copies when the approved retention period ends.
- **Founder gate:** G1/G5 (authorised offboarding/portability request and recipient); no real data during dry run.

### Step 9.2 — Delete one site's readings with exact confirmation (the only deletion route)

```bash
SITE_ID="synthetic-site-a"
curl -sS -i -b "$COOKIES" -X DELETE "$BASE/api/pilot/sites/$SITE_ID/readings" \
  -H "Origin: $ORIGIN" -H "X-AtlasIQ-Token: $CSRF" -H 'Content-Type: application/json' \
  --data-binary "{\"confirm\":\"$SITE_ID\"}"
```

- **Source:** `corridor_lifeline/mining_server.py` (`do_DELETE`, `pilot_delete_site_readings`, `_handle_get`); `corridor_lifeline/pilot_data.py` (`PilotStore.delete_site_readings`); documented in [pilot-api-wiring.md](pilot-api-wiring.md) section “Wave 2 deletion and response hardening”; tests in `tests/test_pilot_http.py`.
- **Expected:** with valid pilot session + valid Host/Origin/CSRF and exact JSON string confirmation matching the URL site id: `200 {"status":"deleted","site_id":"<site_id>","deleted_count":N}`. The delete and `data_deletion` audit insert run in one immediate SQLite transaction; `data_deletion` detail records `site_id`, `deleted_count`, `deleted_at`; the site's current readings disappear from list/sites/runway/export and a repeat delete returns `404`. Prior reading audit snapshots remain in `GET /api/pilot/audit` and are **not** erased by this route.
- **Failure action:** missing/mismatched/non-string confirmation or bodyless DELETE → `422 {"error":"Deletion confirmation required","detail":...}` and **nothing deleted**; malformed JSON, duplicate keys, non-object JSON, wrong content type or oversized body → `400` and nothing deleted; wrong/missing Host/Origin/CSRF → `403 Same-origin authorization required...`; missing/invalid session or shared cookie → `401`; nonexistent, foreign-tenant or already-deleted site → indistinguishable `404 {"error":"No ingested readings for this site"}` with no side effect; storage/audit failure → `503` and transaction rolls back (no deletion claimed). Do not retry blindly or edit SQLite directly. There is **no** bulk/site-all/tenant/user/account deletion or auth/session-record erasure route, and no guided delete control in the `/pilot` UI — CSV exports and SQLite backups already taken remain outside this route; prior audit snapshots require a separate approved redaction decision.
- **Founder gate:** G1/G5 for offboarding/erasure authorisation, retention/redaction decision and legal review; local synthetic dry run only unless approved.

### Step 9.3 — Sign out, clean up and close the offboarding record

```bash
curl -sS -i -b "$COOKIES" -X POST "$BASE/api/pilot/logout" \
  -H "Origin: $ORIGIN" -H "X-AtlasIQ-Token: $CSRF" -H 'Content-Type: application/json' \
  --data-binary '{}'
curl -sS -o /dev/null -w 'after_logout_session=%{http_code}\n' -b "$COOKIES" "$BASE/api/pilot/session"
rm -f "$COOKIES" "$EXPORT_FILE"
```

- **Source:** `corridor_lifeline/mining_server.py` (`_handle_post` `/api/pilot/logout`, `pilot_logout`, `pilot_cookie(..., clear=True)`; `pilot_get` `/api/pilot/session`); `corridor_lifeline/tenant_auth.py` (`revoke_session`). For local dry-run stop, use Step 8.1; for a deployed server, logout is a normal pilot route but any tenant/account deletion or environment change is **founder gate G2/G5** and not supported by `pilot_admin.py` (which only creates tenants/users) or any `/api/pilot/*` deletion route for accounts/sessions.
- **Expected:** logout `200 {"status":"signed_out"}` with `Set-Cookie` clearing the cookie (`Max-Age=0`) and server session revoked; `after_logout_session=401`; temporary cookie/export files removed. Record offboarding facts (date AWST, tenant/site IDs, approved reference, what was deleted/exported, remaining backup/audit copies) without customer PII in the repo.
- **Failure action:** logout not `200` or session still valid → retry once only if network error; otherwise preserve evidence and escalate to founder; do not delete DB rows manually. If the pilot requires full tenant/user/account deletion or erasure of `auth.sqlite3` records/backups/audit snapshots, stop and escalate: **no supported command or route exists in this codebase**, so do not claim deletion was completed. Mark offboarding blocked/pending on G1/G3/G5 until a separately approved procedure exists.
- **Founder gate:** G1/G2/G3/G5 for real offboarding, account removal, backup destruction and communication; none performed by this checklist.

## 10. Code/route verification map (for this checklist)

| Named item | Exists in code at | What it proves/does |
|---|---|---|
| `python -m corridor_lifeline.pilot_admin ... create-tenant` / `create-user` | `corridor_lifeline/pilot_admin.py`; `corridor_lifeline/tenant_auth.py` (`TenantAuthStore.create_tenant`, `create_user`) | Creates isolated tenant and pilot user in `auth.sqlite3`; hidden password prompt; no delete command. |
| `python -m corridor_lifeline.mining_server --host 127.0.0.1 --port 8780` | `corridor_lifeline/mining_server.py` (`main`, `parse_pilot_only`, `pilot_only_blocked`, `pilot_cookie`) | Local pilot server; `ATLASIQ_PILOT_ONLY` strict literal `true`/`false`; blocked legacy paths return `404 {"error":"Not found","request_id":"..."}`. |
| `corridor_lifeline/cloud_server.py` (`load_config`, `run_cloud`, `cloud_lock`) | `corridor_lifeline/cloud_server.py` | Cloud runtime config validation (HTTPS public origin, 32–1024 printable access token, port, auto-AI literal, attempt cap 1–24, pilot-only literal, absolute data dir), single-owner lock; not deployed here. |
| `GET /api/health` | `corridor_lifeline/mining_server.py` (`_handle_get`) | Liveness only: `200 {"service":"AtlasIQ mining demo","status":"ok","mode":"synthetic"}`. |
| `GET /pilot` | `corridor_lifeline/mining_server.py` (`_handle_get`; `pilot.html` meta tag `atlasiq-token`) | Pilot page and same-origin CSRF token used for POST/DELETE headers. |
| `POST /api/pilot/login`, `POST /api/pilot/logout` | `corridor_lifeline/mining_server.py` (`_handle_post`; `pilot_login`, `pilot_logout`, `pilot_cookie`); `tenant_auth.py` | Per-user session cookie (`atlasiq_pilot_session`, HttpOnly/SameSite=Strict/Path=/, Max-Age 43200, Secure under HTTPS); generic 401/lockout/rate limit; logout revokes/clears. |
| `GET /api/pilot/session`, `GET /api/pilot/sites`, `GET /api/pilot/readings`, `GET /api/pilot/audit` | `corridor_lifeline/mining_server.py` (`pilot_get`, `pilot_principal`, `pilot_list_sites`, `pilot_list_readings`, `pilot_audit`); `corridor_lifeline/pilot_data.py` | Session/tenant-scoped reads; audit items + tenant auth entries; no shared/demo data. |
| `POST /api/pilot/readings` | `corridor_lifeline/mining_server.py` (`pilot_add_reading`); `corridor_lifeline/fuel_ingestion.py` (`validate_reading`, `runway`) | Manual reading validation, 201 stored reading + audit, 422 row errors, future-timestamp rejection; actor/tenant from session. |
| `POST /api/pilot/readings/import` | `corridor_lifeline/mining_server.py` (`pilot_import_csv`); `corridor_lifeline/fuel_ingestion.py` (`parse_csv`, `TEMPLATE_HEADER`) | Raw UTF-8 CSV atomic import; 201 or 422 row errors; limits 500 rows/1,000,000 bytes/4096 field; no unit conversion. |
| `GET /api/pilot/sites/<site>/runway` | `corridor_lifeline/mining_server.py` (`pilot_runway`); `corridor_lifeline/fuel_ingestion.py` (`runway`); `corridor_lifeline/pilot_data.py` (`latest_reading`) | Latest non-future own-tenant reading → runway arithmetic/assumptions; unknown/no reading → 404; stale/future-skew flags. |
| `GET /api/pilot/export.csv`, `GET /api/pilot/sites/<site>/export.csv` | `corridor_lifeline/mining_server.py` (`pilot_export`); `corridor_lifeline/fuel_ingestion.py` (`export_csv`) | Template CSV export, filename, records `data_export`/`data_export_all` audit; no readings → 404. |
| `DELETE /api/pilot/sites/<site>/readings` | `corridor_lifeline/mining_server.py` (`do_DELETE`, `pilot_delete_site_readings`); `corridor_lifeline/pilot_data.py` (`delete_site_readings`) | Session + Host/Origin/CSRF + exact JSON `{"confirm":"<site>"}`; transaction + `data_deletion` audit; prior audit snapshots remain; no tenant/user/account delete route. |
| `python scripts/ops_check.py --data-dir ... [--limit N]` | `scripts/ops_check.py` | Stdlib read-only SQLite integrity/count/audit review (`mode=ro`, no network/writes); redacts actor emails, omits detail JSON; exit 1 on unhealthy. |
| `python scripts/load_check.py` | `scripts/load_check.py` | Stdlib loopback synthetic load/smoke harness: health, pilot-only probe, concurrent login/session/runway/CSV import/export, safe latency/error JSON; no real data/secrets. |
| `python -m corridor_lifeline.mining_admin backup|restore ...` | `corridor_lifeline/mining_admin.py` | Per-file SQLite backup/restore via SQLite backup API + integrity check, refuses existing target, reports unencrypted SHA-256; single file only; no cloud restore rehearsal. |
| `ATLASIQ_PILOT_ONLY`, `ATLASIQ_DATA_DIR`, `ATLASIQ_PUBLIC_ORIGIN`, `ATLASIQ_ACCESS_TOKEN`, `ATLASIQ_CLOUD_AUTO_AI`, `ATLASIQ_CLOUD_DAILY_ATTEMPTS` | `corridor_lifeline/mining_server.py`; `corridor_lifeline/cloud_server.py`; `deploy/render/README.md`; `docs/pilot-deployment-checklist.md` | Strict flag validation and data/config wiring; deployed value/behaviour remains unverified (G2). |

**Outstanding gates before real customer data (not closed by this checklist):** G1–G5 above; encrypted cloud backup/restore and rehearsed restore (G3); privacy/retention/legal/source-rights review (G5); production monitoring/alerting and support contact (G4); deployed `ATLASIQ_PILOT_ONLY` live verification, TLS/custom domain and single-instance operations (G2); real tenant isolation/auth pen-test/review sign-off (A12/A15/A2 lanes as applicable). All onboarding dry runs in this checklist use synthetic data only; no customers, pilots, revenue or measured savings are established.
