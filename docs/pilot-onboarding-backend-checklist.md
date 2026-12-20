# Pilot onboarding backend checklist (operator runbook)

**Status:** operator checklist grounded in the code on `origin/main` — refreshed by A33 (19 December 2026) for everything landed since A16 (A14, A18, A20, A23, A24, A26, A29, A30; full suite **703 tests OK, skipped=1 at `6f618fc`** per Bianca). **NOT YET READY FOR POTENTIAL PILOTS — preparation/operator checklist only, not pilot approval, deployment approval, security certification or customer-data authorisation.** No deployment, buyer contact or real customer data is authorised here; every command below is synthetic/local unless a founder gate is explicitly cleared. A28 (feature `29e575222bc9f874d1f98ca5f43330703053c487`, DONE `b2fd51e`), A31 dependency/deploy-lock reconciliation (`d5030ef`), and A32 timing-flake hardening (`a1d050e`; DONE `51f8be3`) landed on `origin/main` during this refresh; **A27 remains in flight**, and the just-landed A28/A31/A32 changes (including A31 DONE when recorded) must complete and be verified (including Bianca's review) before this checklist can be treated as release evidence.

**Honest baseline — keep in every pilot conversation and record:** AtlasIQ is a solo-built working prototype for remote WA fuel runway. The current demo uses **synthetic operational data**. There are **no customers, pilots, revenue or measured savings yet**. The runway number is deterministic arithmetic from the user-supplied tank, burn, reserve and delivery assumptions; it is **not remaining fuel time now**, not a prediction, not a closure/risk guarantee and not an operational instruction. The 0–100 score is supporting context only. Proposed pricing, pilot scope and dates are discussion proposals for founder-led conversations, not commitments or first-touch claims.

**How to read this checklist**

- Replace every `<PLACEHOLDER>` with an approved local/synthetic value first. For dry runs use reserved-domain synthetic identities such as `synthetic-pilot@example.invalid`, fictional names and synthetic sites only. Never paste real customer data into this repo, shell output, tickets or chat.
- `BASE` is the exact origin of the server you are checking. For a local dry run use `http://127.0.0.1:8780` (the default `mining_server` port). For a deployed server use the approved `https://<approved-origin>` only under the deployment founder gate; `Origin` must be the configured public origin (or the local `http://127.0.0.1:<port>` origin). Do not put tokens, passwords or cookies in query strings or command arguments.
- Start a fresh shell for the examples and remove temporary cookie/export files when finished. The cookie jar is sensitive session material; never `cat`, commit or log it.
- Every command, route, script and env flag in this checklist is cited to its source file on `main`. The code paths are authoritative; if code changes, re-verify before using a step.

## 0. STOP — founder-gates stop-list before any real onboarding

**This checklist is NOT pilot approval and does not authorise any buyer contact, sending, deployment, DNS/TLS change, secret access, spending, sign-up, provider call or real customer data.** If any item below is missing or unverified, stop and continue **local loopback synthetic dry runs only**. The full register with exact decisions/evidence is [founder-gates.md](agent-team/founder-gates.md); the current gate matrix is [pilot-readiness-gate-evidence.md](agent-team/pilot-readiness-gate-evidence.md).

1. **Buyer/pilot approval and exact draft approval (G01/G1):** A11 is preparation only, **NOT APPROVED — NOT SENT**, with 0 candidate rows populated from repo evidence; no real tenant, real identity, buyer contact or outreach until Jaydeane approves the exact list/drafts/terms and data handling. See [buyer-top20-approval-packet.md](agent-team/buyer-top20-approval-packet.md), [pilot-claims-register.md](pilot-claims-register.md), [CONTINUATION-ACCEPTANCE.md](agent-team/CONTINUATION-ACCEPTANCE.md).
2. **Deployment + real-host `ATLASIQ_PILOT_ONLY=true` (G02/G2):** no deployment approval or live verification exists here; the deployed Render revision and configured `ATLASIQ_PILOT_ONLY` value/behaviour are unknown/unverified (last documented deploy `13aa631`). Jaydeane must approve any deployment/environment change and verify live gating; rolling back before A6 (`882beb4`) ignores the flag and exposes legacy surfaces.
3. **DNS/TLS and approved public HTTPS origin (G03):** custom apex `atlasiqco.com` TLS failed (exit 35) and `www` hostname validation failed (exit 60) on 18 Dec 2026; the provider HTTPS origin responded, but current live state is unknown. Only Jaydeane controls registrar/DNS/web-host/certificate changes; use only the approved HTTPS origin until fixed.
4. **Host secrets + environment (G04):** live Render secret values are unknown/unverified; no secret values may enter the repo, docs, chat, argv or logs. `ATLASIQ_ACCESS_TOKEN` (32–1024 printable chars), `ATLASIQ_PILOT_ONLY=true`, exact HTTPS origin, `ATLASIQ_CLOUD_AUTO_AI=false` (unless separately approved) and strict `ATLASIQ_CLOUD_LOCAL_DEV=false` belong in the host secret manager, set only by the founder under G2/G4. No `ATLASIQ_CLOUD_LOCAL_DEV=true` in production.
5. **Pricing, commercial terms, legal/privacy/source rights (G05/G06/G08/G12/G15):** prices, four-week scope, payment and success criteria are proposals only; no signed pilot, revenue, customer, endorsement or provider licence exists. Keep all data synthetic/fictional; no external source permission is invented; no real data until written handling/retention/rights approval.
6. **Frontend UI via Codex / final UI acceptance (G07):** no Codex frontend deliverable or frontend assignment is recorded; existing `/pilot` portal has local Chromium QA and bounded review, but Safari/WebKit and axe/accessibility checks are unverified and the A2 Codex security review is absent. Only Jaydeane can prompt/scope Codex or explicitly accept the existing bounded portal; do not claim Codex UI work or edit frontend/UI files here.

*Other open founder gates in the same register, also not cleared by this checklist:* **G09** encrypted offsite backup destination/keys/RPO/RTO and rehearsed cloud restore (local `pilot_backup` is unencrypted); **G10** alerting/error/cost monitoring and on-call ownership (none configured); **G11** model/AI spending policy and automatic AI (default off; live billing unknown); **G13** support contact/escalation expectations (not published); **G14** disk/capacity/hosting budget owner (hosted load/soak unverified); **G16** final security acceptance/residual-risk sign-off (in-flight A27/A28 and remaining P2/P1 items).

### Evidence baseline — what landed since A16 and what remains open

- **A14 reliability/operability DONE** (`ed122deb82082e448d971542070f6c8bd7478857`, DONE `fd071581d8e43ab8e465f43acc3a55dd31e2f147`): new read-only `GET /api/ready` (200 ready / 503 not_ready while closing or missing required tables; pilot-only mode checks `auth_store` + `pilot_store`, reports `ledger: not_checked`); strict local/cloud public-HTTPS-origin config validation; graceful SIGTERM/SIGINT shutdown; one total 15-second body-read deadline (`408` expiry) and declared-size/incomplete-body `400`s; fixed protocol-error JSON messages; coherent local `corridor_lifeline.pilot_backup` backup/restore CLI with manifest, SHA-256 and integrity/schema verification (`encrypted: false`); 20/20 new tests; full merged suite 703 tests OK (10 skipped when Node absent + 1 external fixture absent) in A14 DONE, with Bianca recording **703 tests OK, skipped=1 at `6f618fc`**. **Still open:** encrypted offsite/key-managed backup, rehearsed cloud restore, hosted soak/contention and live Render verification.
- **A26 cloud Host/Origin policy DONE** (`bb00081477d20501846aa2d0d810cc1864077d8e`, DONE `3df650f2931d65e3f038c925db4a24935c799b3a`): cloud HTTPS mode accepts only the exact configured public `Host` and exact public `Origin` for POST/DELETE; loopback/localhost Host/Origin and unknown hosts get `403`; explicit `ATLASIQ_CLOUD_LOCAL_DEV=true` is local-development opt-in only (default false, strict literal `true`/`false`), never for production; local/demo behavior unchanged; `tests.test_cloud_server + tests.test_pilot_only_gating` **29/29 OK** (8.909s). No live TLS/Render verification.
- **A23 log-redaction DONE** (`7e98a3d7a2d47de3c38315e1775d02ffed5c57ee`, DONE `62edd324a70c18d60008d901ab4249b98d332319`): `route_for_log` strips query/fragment and logs fixed templates/redacted placeholders, never raw site/reading IDs or raw paths for unrecognised pilot paths; security 8/8, contract 17/17, auth 9/9, combined 25 OK.
- **A24 CSV formula-defence DONE** (`b18e90add0d7bdbd6dfca9cf11606888f91ff458`, DONE `8aa0e6e288171f7a18d04fb793398f8b062dceae`): `_spreadsheet_safe` skips leading Unicode whitespace/control/format prefixes (BOM, zero-width, etc.) before formula checks and prefixes dangerous cells with `'`, preserving legitimate values/roundtrip; defense-in-depth only (spreadsheet execution unverified); targeted `test_fuel_ingestion + test_ingestion_runway_integrity + test_backend_contract` **64 OK**.
- **A20/A30 CLI + load-harness integration proof DONE** (A20 feature `402630963f1d8a0bab4c76d7d3876f7bef7f1b6c`, DONE `26ca1c62f2b12b356460d0f3d38cd22042579c11`; A30 re-verification DONE `8329fb95f5029a299ede2a5529fe23485b141fe5`): loopback synthetic server + `scripts/atlasiq` full workflow + `scripts/load_check.py` verified with no breakage after A14/A23/A24/A26; A30 targeted **21 tests OK** (12 CLI + 6 load-harness unit + 3 integration; 13.059s), full suite **703 OK (skipped=10 with Node absent)**; default load harness **44 requests, 0 errors** (p50 1.284 ms, p95 126.785 ms, p99/max 251.283 ms) and A14 `--concurrency 8 --rounds 10` **408 requests, 0 errors**.
- **A18 secret-history/dependency audit DONE** (`87f0600c27ce64f405e5ea15a9b1b0d4c96b21df`, DONE `1d09080598f4fcafa4c532637a8bab14be93f0b4`): full reachable-history redacted scan at documented head (135 commits / 2,477 blobs / 199,757,735 bytes) found **0 actual secret matches**; 2 `sk-` hits are known synthetic `tests/test_mining_credentials.py` fixtures excluded with no rotation; password-in-URL/query hits are test/native rejected-URL fixtures; dependency inventory lists only `fastapi`/`pydantic` runtime roots and `httpx` test-only. It is a pattern/inventory scan, **not** entropy/CVE/vulnerability certification (pip-audit/OSV and base-image digest pin remain open). Never put a real key/password in the repo, docs, chat, argv or logs; secrets stay in the founder secret manager under G4. A31 code (`d5030ef`) now reconciles dependency declarations with the canonical exact-pin deploy set `requirements-platform.lock` (installed by Makefile and all Dockerfiles; `requirements.txt`/`requirements-dev.txt` are direct-declaration manifests and `tests/test_dependency_declaration.py` guards install-path drift; see `docs/agent-team/a31-dependency-reconciliation.md`); A31 DONE/test-count verification is pending at snapshot — do not edit deploy config/lock from this checklist.
- **A29 evidence pack** — refreshed gate matrix/test counts and founder-gates status are in [pilot-readiness-gate-evidence.md](agent-team/pilot-readiness-gate-evidence.md); **NOT YET READY until A27 completes and the just-landed A28/A31/A32 changes (including A31 DONE verification) are verified and the founder gates clear; A30 re-verification is DONE**.

## 0.1 Founder gates before any real onboarding

These are decisions, not commands. Do not perform them as part of a synthetic dry run; stop and ask Jaydeane if any gate is missing. The table below is the operator summary; the stop-list above and [founder-gates.md](agent-team/founder-gates.md) are authoritative.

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

- **Source:** `corridor_lifeline/mining_server.py` (`main`, `parse_pilot_only`, `validate_local_config`, `run_local_service`, `GracefulHTTPServer`, `MiningService`; A14); `corridor_lifeline/runtime_config.py` (`validate_public_origin`); `corridor_lifeline/cloud_server.py` (`load_config`, `run_cloud`, `cloud_lock`, `ATLASIQ_CLOUD_LOCAL_DEV`). Local server allows loopback without a public origin/token; non-loopback binds require a 32–1024 printable `ATLASIQ_ACCESS_TOKEN` plus an exact public HTTPS `ATLASIQ_PUBLIC_ORIGIN` and config is validated **before** any service/listener starts. `ATLASIQ_PILOT_ONLY` must be literal `true`/`false`; `--host`, `--port` and optional `--monitor` (do not pass `--monitor` for onboarding) are the accepted flags.
- **Expected:** process stays running and prints `AtlasIQ synthetic mining demo: http://127.0.0.1:8780`; startup does not raise a parser/config error. Keep this terminal open (or run it under your local process manager) and use a second terminal for the calls below. It handles `Ctrl+C`/`SIGTERM` cooperatively and exits 0 after draining in-flight requests (see Step 8.1).
- **Failure action:** startup exits/parser error → fix the exact config error (`ATLASIQ_PILOT_ONLY`, `ATLASIQ_ACCESS_TOKEN` length/printable, exact HTTPS `ATLASIQ_PUBLIC_ORIGIN`, `--host` value); flags accept only lowercase `true`/`false`. Invalid local/cloud config fails before constructing a service/listener and prints a generic fail-closed error (exit 2). Port in use → stop the old process or choose another local port and update `BASE`. Never switch pilot-only off to clear an error on a real pilot. See [ops-monitoring-runbook.md](ops-monitoring-runbook.md) section 7.
- **Founder gate:** starting a **deployed/cloud** runtime or setting production env/secrets is G2/G4; this loopback, tokenless, synthetic-only command is the local dry run. Never point the local run at `/var/data/atlasiq` or a real customer's data.

### Step 1.2 — Verify health, readiness, pilot-only gating and the pilot login shell/CSRF

```bash
BASE="${BASE:-http://127.0.0.1:8780}"
ORIGIN="$BASE"
curl -sS "$BASE/api/health"
curl -sS -i "$BASE/api/ready"
curl -sS -o /dev/null -w 'legacy_sites=%{http_code}\n' "$BASE/api/v1/sites"
curl -sS -o /dev/null -w 'office=%{http_code}\n' "$BASE/office/"
curl -sS -o /dev/null -w 'pilot_session_without_cookie=%{http_code}\n' "$BASE/api/pilot/session"
curl -sS -o /dev/null -w 'pilot_page=%{http_code}\n' "$BASE/pilot"
COOKIES="$(mktemp)"
CSRF="$(curl -sS "$BASE/pilot" | sed -n 's/.*<meta name="atlasiq-token" content="\([^"]*\)".*/\1/p')"
test -n "$CSRF" || echo 'No CSRF token found; do not proceed'
```

- **Source:** `corridor_lifeline/mining_server.py` (`_handle_get` `/api/health`, `/api/ready`; `readiness_status`; `pilot_only_blocked`; `do_GET`/`do_POST`/`do_DELETE`; `pilot_cookie`; `read_body`/`BodyReadTimeout`; A14/A23/A26); `docs/pilot-deployment-checklist.md`; [ops-monitoring-runbook.md](ops-monitoring-runbook.md) sections 1, 3, 8, 12.
- **Expected:** health `200 {"service":"AtlasIQ mining demo","status":"ok","mode":"synthetic"}` (liveness only — not SQLite/worker/deployment proof); `/api/ready` `200 {"service":"AtlasIQ","status":"ready","mode":"pilot","checks":{"auth_store":"ok","pilot_store":"ok","ledger":"not_checked"}}` in pilot-only mode after the service/data directory exist (read-only; no writes, migrations, provider calls or paths; in demo mode `ledger` is checked too); `legacy_sites=404` and `office=404` with JSON `{"error":"Not found","request_id":"<id>"}`; `pilot_session_without_cookie=401`; `pilot_page=200`; `CSRF` non-empty. `/api/v1/health/ready` remains `404` under pilot-only — use `/api/ready`. `/pilot` exposes the `atlasiq-token` meta value for same-origin writes.
- **Failure action:** `/api/ready` `503 {"status":"not_ready","checks":{...}}` → a required `auth.sqlite3`/`pilot.sqlite3` table is missing/unreadable, the service is shutting down, or the data directory is wrong; stop before onboarding, preserve files/logs, check `ops_check.py`, do not hand-create schemas; escalate storage/corruption per runbook section 7. If any legacy path returns `200`, `401` or `403` instead of `404`, stop — pilot-only mode is not active or Host is wrong; do not onboard anyone. Fix `ATLASIQ_PILOT_ONLY` literal `true`, confirm exact `Host`, restart. A missing CSRF token means `/pilot` did not come from the pilot server or an asset/config is broken; do not attempt POSTs. `403 Host not allowed` means a host/origin mismatch. **Request-limit behavior (A14):** bodies use one total 15-second read deadline; a trickled/expired body gets `408 {"error":"Request timed out"}` and connection close (do not retry blindly or raise timeouts); declared JSON body >32,768 bytes or CSV >1,000,000 bytes, invalid/incomplete length gets safe `400`; protocol errors return fixed JSON, never the raw request line. For a deployed origin, follow [pilot-deployment-checklist.md](pilot-deployment-checklist.md) and treat any mismatch as a release blocker (G2).
- **Founder gate:** public/deployed origin verification is G2; this local loopback synthetic verification needs no founder gate.

### Step 1.3 — (Recommended) run the local loopback load/smoke harness

```bash
python scripts/load_check.py
# optional larger local sanity run used by A14/A30 (still loopback synthetic only):
python scripts/load_check.py --concurrency 8 --rounds 10 --timeout 30
```

- **Source:** `scripts/load_check.py` (A9; re-verified by A30) and [ops-monitoring-runbook.md](ops-monitoring-runbook.md) section 12; loopback proofs in `tests/test_load_check.py` (6 tests), `tests/test_pilot_integration_cli_load.py` (3 tests). The harness creates its own disposable temp data/home directory, provisions a synthetic account, starts `python -m corridor_lifeline.mining_server` on loopback with `ATLASIQ_PILOT_ONLY=true`, blank credentials/no monitor, checks health and pilot-only `404`, and runs concurrent synthetic logins/session/runway/CSV import/export. It does not use your `ATLASIQ_DATA_DIR`/server.
- **Expected:** exit `0`; JSON contains `"ok": true`, `"synthetic_data_only": true`, `"pilot_only": true`, empty `error_classes` and zero errors. Default `--concurrency 4 --rounds 2`: **44 requests** (4 `pilot_login`; 8 each health/csv_export/csv_import/pilot_session/runway), 0 errors (A30 recorded p50 1.284 ms, p95 126.785 ms, p99/max 251.283 ms). A14's larger local run `--concurrency 8 --rounds 10`: **408 requests, 0 errors** (8 logins; 80 each of the five workload ops). Output contains no cookies, tokens, emails, site IDs, readings, temp paths or response bodies; exit `1` with a generic error code if counts/errors fail.
- **Failure action:** non-zero exit or `errors > 0` → read `error_classes` (for example `timeout`, `connection_error`, `http_*`); check local Python, loopback port availability and server logs. The harness is single-process loopback only; it does not prove TLS, Render/512 MB capacity, multi-process locking or sustained soak. Do not point it at real customer data or a deployed production service.
- **Founder gate:** none for local synthetic loopback. It does not verify Render/TLS/live `ATLASIQ_PILOT_ONLY`.

### Step 1.4 — Confirm the cloud/HTTPS Host + Origin policy (A26; local dry run only — no deployment)

No cloud deployment or secret entry is performed here. Inspect/verify the policy locally with the existing synthetic tests; a deployed run is founder gate G2.

```bash
PYTHONDONTWRITEBYTECODE=1 OPENAI_API_KEY='' OPENAI_MODEL='' \
  python -m unittest tests.test_cloud_server tests.test_pilot_only_gating -v
```

- **Source:** `corridor_lifeline/cloud_server.py` (`CloudConfig.local_development`, `load_config` `ATLASIQ_CLOUD_LOCAL_DEV`, `_restricts_to_public_origin`, `_public_origin_handler`/`CloudOriginHandler`, `run_cloud`); `tests/test_cloud_server.py` (5 new A26 tests). Use the project Python environment (the tests import fastapi/pydantic). No environment values or deployment changes are needed for this local check.
- **Expected:** **29 tests OK** (A26 recorded 8.909s: 18 `test_cloud_server` including 5 added + 11 `test_pilot_only_gating`). In cloud HTTPS mode (`ATLASIQ_PUBLIC_ORIGIN=https://...`, `local_development=False` default): only exact configured public `Host` is accepted (loopback/localhost/evil Host → `403 {"error":"Host not allowed"}`); POST/DELETE require `Origin` exactly equal to the configured public origin (loopback `http://127.0.0.1:<port>`/`http://localhost:<port>` → `403 {"error":"Same-origin authorization required. Reload the page."}`; ordering Host→pilot-only→Origin for POST preserved). Local/demo mode with empty origin keeps loopback behavior; `ATLASIQ_CLOUD_LOCAL_DEV` accepts only literal `'true'`/`'false'` (default false; invalid fails closed), and `true` is a local-development opt-in only. `load_config` still requires an exact HTTPS public origin, valid token and valid data directory.
- **Failure action:** any case where cloud HTTPS mode accepts a loopback/localhost/unknown `Host` or loopback `Origin` is a release blocker — stop and escalate; never set `ATLASIQ_CLOUD_LOCAL_DEV=true` to work around production Host/Origin errors, and never deploy/change secrets/DNS from this checklist. Invalid local config fails before creating service/listener (exit 2) — fix exact error/flag without printing secret values.
- **Founder gate:** **G2/G4** for any real deployment, origin, TLS, host secret or enabling `ATLASIQ_CLOUD_LOCAL_DEV` anywhere outside local development. No deployment/DNS/TLS/secret change is authorised by this step.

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

### Step 4.0 — Backup-before-first-real-data gate (A14; required before loading any real customer reading)

**STOP for real data until founder gate G3/G9 is cleared and this baseline/backup step is complete.** The command below is safe for local synthetic rehearsal now; for a real pilot it may run only after Jaydeane approves the encrypted offsite destination, key custody, retention/RPO/RTO and restore owner. **Do not load the first real customer reading until a coherent `pilot_backup` snapshot of the current state has been written to the approved encrypted off-hole storage and an isolated restore drill has passed** (then follow the approved ongoing backup schedule; `pilot_backup` is unencrypted and local only).

```bash
BACKUP_BASELINE="/approved/private-storage/pilot-baseline-$(date -u +%Y%m%dT%H%M%SZ)"   # must be a NEW path, outside repo
python -m corridor_lifeline.pilot_backup backup \
  --data-dir "$ATLASIQ_DATA_DIR" \
  --backup-dir "$BACKUP_BASELINE"
```

- **Source:** `corridor_lifeline/pilot_backup.py` (`backup_pilot_data`, `restore_pilot_data`, `_read_manifest`, CLI `backup --data-dir --backup-dir` / `restore --backup-dir --target-dir`); [ops-monitoring-runbook.md](ops-monitoring-runbook.md) sections 5–6; A14 tests `tests/test_a14_pilot_backup.py` (3/3 pass; synthetic round-trip and refusal cases). Full backup/restore detail and rollback are in Step 8.3.
- **Expected:** exit `0`; JSON receipt includes `backup_dir`, `"manifest": "manifest.json"`, `created_at`, **`"encrypted": false`**, and `files` for required `auth.sqlite3` + `pilot.sqlite3` (and `mining.sqlite3` if present), each with `sha256`, `size_bytes`, `integrity: "ok"`, `table_count`, `user_version`. Destination is new (helper refuses existing dir), files/snapshot dir/manifest are mode-0600/0700, manifest contains no credentials, emails, readings or audit rows; snapshot uses SQLite online backup API and refuses missing required DBs/partial output. Quiesce/suspend writers for the snapshot invocation if possible — the helper does not lock the service. Then move/store this unencrypted snapshot only into the approved encrypted storage process (founder-approved encryption/offsite step) and perform the Step 8.3 isolated restore drill.
- **Failure action:** `Pilot database operation failed: ...` / nonzero exit / existing target / missing `auth.sqlite3` or `pilot.sqlite3` / symlink / partial output → stop; do not load real data and do not hand-edit DBs. If `SnapshotPublishedError` occurs, keep the verified published file and inspect before retrying (never overwrite). Never upload an unencrypted snapshot to unapproved storage; if no approved encrypted/offsite procedure exists, state honestly that cloud pilot data is not backed up and escalate to founder (G3/G9).
- **Founder gate:** **G3/G9** for real data, destination, encryption/keys, retention/RPO/RTO and offsite/cloud restore; local synthetic drill only until cleared. No backup of real data is performed by this checklist's authorisation.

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

- **Source:** `corridor_lifeline/mining_server.py` (`pilot_add_reading`, `_normalise_manual_reading`, `_handle_post` `/api/pilot/readings`); `corridor_lifeline/fuel_ingestion.py` (`validate_reading`, `runway`, `audit_record`); `corridor_lifeline/pilot_data.py` (`PilotStore.insert_readings`, `list_audit`); response shape verified in `tests/test_pilot_http.py` (`test_manual_reading_actor_from_session_and_runway`) and `tests/test_backend_contract.py`.
- **Expected:** `201` with `{"reading":{...},"audit":{...}}`; `reading.tenant_id` is the session tenant (never a body-supplied tenant), `reading.actor` is the session email (actor/tenant fields in the body are ignored/not accepted as identity), `reading.source` is `"manual"`, `reading.id` starts `rd_`; for these synthetic numbers `reading.runway.hours_to_reserve` is `32.14`, `hours_to_empty` `44.05`, `already_below_reserve` `false`. The response `audit` object is the per-reading snapshot from `fuel_ingestion.audit_record` (`site_id`, `actor`, `source`, `imported_at`, `measured_at`, `fuel_level_l`, `burn_lph`, `reserve_l`, `reading` snapshot, `reading_sha256`) plus `reading_id` equal to the reading id; it has **no `action` key**. The persisted pilot audit row created in the same transaction carries `action:"reading_manual"` and `entity_id` equal to the reading id, is visible via `GET /api/pilot/audit` (`items` newest first) with `detail` holding that snapshot, and is checked against the reading response in tests. The session actor is recorded, not a caller-supplied `actor`.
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

### Step 4.5 — CLI + load-harness cross-check (A10/A20/A30; optional operator smoke)

Use the project Python interpreter. This proves the documented CLI (`scripts/atlasiq`) and load harness (`scripts/load_check.py`) work against the merged backend on loopback synthetic data; it is not a new test run or UI check.

```bash
CLI_DIR="$(mktemp -d)"   # outside repo; CLI refuses session paths inside repo
MEASURED_AT="${MEASURED_AT:-$(date -u +%Y-%m-%dT%H:%M:%SZ)}"
ATLASIQ_URL="$BASE" ATLASIQ_SESSION_FILE="$CLI_DIR/session.json" scripts/atlasiq doctor --json
ATLASIQ_URL="$BASE" ATLASIQ_SESSION_FILE="$CLI_DIR/session.json" scripts/atlasiq login --email synthetic-pilot@example.invalid --json
ATLASIQ_URL="$BASE" ATLASIQ_SESSION_FILE="$CLI_DIR/session.json" scripts/atlasiq health --json
ATLASIQ_URL="$BASE" ATLASIQ_SESSION_FILE="$CLI_DIR/session.json" scripts/atlasiq sites --json
ATLASIQ_URL="$BASE" ATLASIQ_SESSION_FILE="$CLI_DIR/session.json" scripts/atlasiq runway synthetic-site-a --json
ATLASIQ_URL="$BASE" ATLASIQ_SESSION_FILE="$CLI_DIR/session.json" scripts/atlasiq readings list --site synthetic-site-a --limit 50 --json
ATLASIQ_URL="$BASE" ATLASIQ_SESSION_FILE="$CLI_DIR/session.json" scripts/atlasiq readings add --site-id synthetic-cli-site --measured-at "$MEASURED_AT" --tank-capacity-l 500000 --fuel-level-l 185000 --burn-lph 4200 --reserve-l 50000 --dry-run --json
CLI_CSV="$CLI_DIR/synthetic.csv"
printf '%s\n' 'site_id,measured_at,tank_capacity_l,fuel_level_l,burn_lph,reserve_l,next_delivery_at,next_delivery_l,delivery_confirmed' 'synthetic-cli-site,2026-12-18T06:00:00+08:00,500000,100000,3000,40000,,,' > "$CLI_CSV"
ATLASIQ_URL="$BASE" ATLASIQ_SESSION_FILE="$CLI_DIR/session.json" scripts/atlasiq import "$CLI_CSV" --dry-run --json
ATLASIQ_URL="$BASE" ATLASIQ_SESSION_FILE="$CLI_DIR/session.json" scripts/atlasiq import "$CLI_CSV" --json
ATLASIQ_URL="$BASE" ATLASIQ_SESSION_FILE="$CLI_DIR/session.json" scripts/atlasiq export --site synthetic-cli-site -o "$CLI_DIR/export.csv" --json
ATLASIQ_URL="$BASE" ATLASIQ_SESSION_FILE="$CLI_DIR/session.json" scripts/atlasiq audit --json
ATLASIQ_URL="$BASE" ATLASIQ_SESSION_FILE="$CLI_DIR/session.json" scripts/atlasiq logout --json
rm -rf "$CLI_DIR"
```

- **Source:** `scripts/atlasiq` and [cli/SKILL.md](../cli/SKILL.md) (A10); `scripts/load_check.py` (A9); integration proof `tests/test_pilot_integration_cli_load.py` (A20; 3 tests) and A30 re-verification. `ATLASIQ_URL` defaults to `http://127.0.0.1:8780`; session file is a 0600 file outside repo, never printed/committed; `--dry-run` sends no write and `readings add`/import/export use real `/api/pilot/*` routes. Use `python scripts/atlasiq ...` if the executable bit/shebang is not available with your project Python.
- **Expected (A20/A30 recorded):** `doctor --json` exit `0` with `server.reachable:true` and `auth.authenticated:false` before login (after login `auth.authenticated:true`); `login --json` exit `0` hiding password prompt and reporting `status:"authenticated"` + session file (never cookie); `health --json` liveness `status:"ok"`/`mode:"synthetic"`; `sites --json` `{items,count}` scoped to tenant; `runway synthetic-site-a --json` `runway.hours_to_reserve:32.14` with stale/future-skew/assumptions fields; `readings list --json` `{items,count}`; `readings add --dry-run --json` exit `0` showing payload with no server write; `import ... --dry-run --json` exit `0` showing local header/row/bytes summary with no server write; real `import` exit `0` with `imported:1`, `sites`, `readings`, `row_errors:[]` (atomic); `export --site ... -o ... --json` writes CSV file and returns filename/bytes/sha256/row_count (export records `data_export` audit); `audit --json` own-tenant `items` + `auth_entries`; `logout --json` revokes server session and removes session file. A20/A30 recorded targeted `test_atlasiq_cli + test_load_check + test_pilot_integration_cli_load` **21 tests OK** (12+6+3; 13.059s; 3/3 integration 4.104s) and full suite **703 tests OK (skipped=10 when Node absent)** (86.230s); no CLI/harness/backend breakage found after A14/A23/A24/A26.
- **Failure action:** map CLI exit codes: `0` success; `1` local/runtime error; `2` usage/bad local input; `3` server unreachable (check `ATLASIQ_URL`/server); `4` not signed in/expired/invalid credentials/forbidden (re-run `login`); `5` server rejected 400/404/409/422/429 (read `error`/`errors`/`row_errors`; fix data/wait); `6` server 5xx or invalid response (stop; do not assume write succeeded). `--json` failures are JSON on stderr with `error`, `exit_code`, optional `status`/`errors`/`row_errors`/`request_id`; never scrape human output or retry writes blindly. Do not print/copy session file/cookie; remove `$CLI_DIR` when done.
- **Founder gate:** local synthetic loopback only; real customer data, deployed URL/TLS or session-file sharing require G1/G2/G5 and the founder gates above. The load harness `scripts/load_check.py` is separately documented in Step 1.3; A30's default 44-request 0-error result and A14's 408-request 0-error local run do not prove hosted capacity or TLS.

## 5. Verify runway output, stale/unknown behaviour and exports

### Step 5.1 — Read the runway for a loaded site and check the arithmetic/assumptions

```bash
curl -sS -b "$COOKIES" "$BASE/api/pilot/sites/synthetic-site-a/runway"
```

- **Source:** `corridor_lifeline/mining_server.py` (`pilot_runway`, `_handle_get` `/api/pilot/sites/<site>/runway`); `corridor_lifeline/fuel_ingestion.py` (`runway`); `corridor_lifeline/pilot_data.py` (`latest_reading`, observation cutoff `MAX_OBSERVATION_CLOCK_SKEW_SECONDS = 300`). Response fields include `site_id`, `tenant_id`, `reading_id`, `measured_at`, `imported_at`, `measured_by`, `source`, `stale`, `future_clock_skew`, `as_of`, `runway`, runway-first `headline` and deterministic `options` (do nothing, bring delivery forward, capacity-checked top-up, burn curtailment, combined; each with hours gained, new reserve-breach time, assumptions and data still needed; cost/feasibility not modelled — operator to confirm). Optional bounded query parameters tune the options: `delivery_advance_hours`, `safety_buffer_hours`, `topup_litres`, `target_runway_hours`, `burn_reduction_pct`; invalid values return `422` with a generic error envelope.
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

### Step 5.3 — Export CSV (data portability), formula defence and audit side effect

```bash
EXPORT_FILE="$(mktemp)"
curl -sS -b "$COOKIES" -D - -o "$EXPORT_FILE" "$BASE/api/pilot/sites/synthetic-site-a/export.csv"
head -n 2 "$EXPORT_FILE"
curl -sS -b "$COOKIES" -D - -o "$EXPORT_FILE" "$BASE/api/pilot/export.csv"
```

- **Source:** `corridor_lifeline/mining_server.py` (`pilot_export`, `pilot_get` `/api/pilot/sites/<site>/export.csv` and `/api/pilot/export.csv`); `corridor_lifeline/fuel_ingestion.py` (`export_csv`, `TEMPLATE_HEADER`, `_spreadsheet_safe` — A24); `corridor_lifeline/pilot_data.py` (`export_readings`, `add_audit`).
- **Expected:** `200`, `Content-Type: text/csv; charset=utf-8`, `Content-Disposition: attachment; filename="atlasiq-<safe-site>-readings.csv"` for one site (e.g. `atlasiq-synthetic-site-a-readings.csv`) or `atlasiq-all-sites-readings.csv` for all sites; CSV header is the template header and contains only the authenticated tenant's readings. **Export is not read-only:** it appends a `data_export` audit event for a single site or `data_export_all` for all sites. **A24:** exported text cells use `_spreadsheet_safe`; hidden Unicode prefixes before formula characters are neutralized with a leading `'` (defense-in-depth; spreadsheet execution unverified). Unknown/no-reading site → `404 {"error":"No ingested readings found for export"}`; empty all-sites export → same 404. **A24 formula defense:** every exported text cell passes through `_spreadsheet_safe`, which skips leading Unicode whitespace, control (`Cc`) and format (`Cf`: BOM U+FEFF, zero-width U+200B/C/D, word joiner, soft hyphen, bidi marks, etc.) prefixes before checking the first visible character for formula prefixes `=`, `+`, `-`, `@` and any tab/CR/LF; dangerous cells are neutralized with a leading apostrophe before the original full value (e.g. `﻿=1+1` → `'\ufeff=1+1`, ASCII `=1+1` → `'=1+1`), preserving the value after the text marker. Legitimate non-formula values (including hidden-prefix-prefixed non-formula text, Unicode names, internal spaces/punctuation) are unchanged and normal export/parse roundtrip is preserved. This is **defense-in-depth only** — actual Excel/LibreOffice evaluation of Unicode-prefixed cells was not verified; validation/runway/API semantics are unchanged; targeted A24 tests (`test_fuel_ingestion + test_ingestion_runway_integrity + test_backend_contract`) = **64 OK** (27 ingestion tests incl. 2 added).
- **Failure action:** `404` → no readings/unknown site; check step 4.4. `401` → re-login. `503` → storage failure. If an exported CSV leaves a hidden-prefix+formula cell unneutralized, corrupts a legitimate value/roundtrip, or includes another tenant's rows, stop and escalate a data-integrity/security incident rather than hand-editing exports. Treat exported CSVs as confidential pilot data (they contain actor email, readings and audit metadata); keep them protected, do not commit/chat, and remove temporary files after the approved purpose. There is no cross-upload duplicate protection on re-import and no editable-reading UI.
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

### Step 7.2 — First-response evidence collection, redaction and triage

```bash
curl -sS -o /dev/null -w 'health=%{http_code}\n' "$BASE/api/health"
curl -sS -o /dev/null -w 'ready=%{http_code}\n' "$BASE/api/ready"
curl -sS -o /dev/null -w 'session=%{http_code}\n' -b "$COOKIES" "$BASE/api/pilot/session"
python scripts/ops_check.py --data-dir "$ATLASIQ_DATA_DIR" --limit 20
```

- **Source:** `corridor_lifeline/mining_server.py` (`_handle_get` `/api/health`, `/api/ready`, `/api/pilot/session`; `readiness_status`; `reply`; `security_headers`; `log_structured_error`; `route_for_log` — A14/A23; `read_body`/`BodyReadTimeout`; `send_error`; `do_*`); `scripts/ops_check.py`; [ops-monitoring-runbook.md](ops-monitoring-runbook.md) sections 1, 2, 7, 8, 10, 12; A18 audit [a18-secret-history-and-dependency-audit.md](agent-team/a18-secret-history-and-dependency-audit.md). Error responses carry `X-Request-ID` and JSON `request_id`; structured stderr lines contain exactly `request_id`, `route`, `status`, `error_class`. **A23:** `route_for_log` strips query/fragment and logs fixed templates/placeholders (`/api/ready`, `/api/pilot/readings/{reading_id}`, `/api/pilot/sites/{site_id}/runway|export.csv|readings`, `/api/v1/workflows/executions/{execution_id}/...`, unrecognised pilot paths → `/api/pilot/.../{unmatched}` etc.) — never raw site/reading IDs, query strings or raw `path[:160]`. **A14:** protocol errors return fixed JSON (e.g. `400 {"error":"Bad request"}`) without echoing the raw request line, and still carry headers/request ID/log; a body exceeding the single 15s total read deadline returns `408 {"error":"Request timed out"}` then closes; declared JSON >32,768 bytes/CSV >1,000,000 bytes/incomplete body gets safe `400`. Health is liveness only; `/api/ready` is read-only store readiness (no workers/source freshness/disk/alerts/deployed revision); `/api/v1/health/ready` remains `404` in pilot-only mode.
- **Expected for normal operation:** `health=200`; `ready=200` (`status:"ready"`, `mode:"pilot"` in pilot-only or `mode:"synthetic"` in demo, `checks.auth_store`/`pilot_store` `ok`, `ledger` appropriate); `session=200` with a valid pilot cookie (`401` means re-login); `ops_check.py` exit `0` and `healthy:true`. For an incident, capture the time in AWST, exact route template (never query strings/cookies/tokens), HTTP status, `request_id`/`X-Request-ID` and `error_class`; never paste passwords, cookies, tokens, email addresses, reading values, raw audit JSON or full database files into tickets/chat/commits. A23 verified `test_security_headers_logging` **8/8** (6 existing + 2 new), `test_backend_contract` **17/17**, `test_auth_hardening` **9/9**, combined **25 tests OK**; no raw IDs/queries reach logs or error JSON for unrecognised pilot paths. A18 full-history pattern scan found 0 actual secret matches (2 synthetic `sk-` fixtures excluded) but is not CVE/entropy certification — keep secrets only in the founder secret manager.
- **Failure action (use runbook section 7):**
  - **Startup/config failure:** `ATLASIQ_PILOT_ONLY`, `ATLASIQ_CLOUD_AUTO_AI`, `ATLASIQ_CLOUD_LOCAL_DEV`, `PORT`, `ATLASIQ_CLOUD_DAILY_ATTEMPTS`, origin or token error → check environment in the secret manager without printing values; flags accept only literal lowercase `true`/`false`; config is validated before service/listener and fails closed (exit 2), fix and redeploy only under G2; do not turn pilot-only off on a real pilot.
  - **`/api/ready` `503` / `not_ready`:** service is closing, or a required `auth.sqlite3`/`pilot.sqlite3` table (or demo ledger table) is missing/unreadable, or `ATLASIQ_DATA_DIR` is wrong; stop onboarding, preserve files/logs, run `ops_check.py`, never hand-create schemas; escalate storage/corruption.
  - **Slow/oversized body `408`/`400`:** client exceeded the single 15-second total body-read deadline (`408 Request timed out` then connection close), or declared body exceeded JSON 32,768 / CSV 1,000,000 bytes / incomplete length / malformed HTTP (safe `400`); retry with a smaller/complete request; do not raise limits or disable timeouts without reviewed change.
  - **SQLite lock / `503` storage errors:** confirm one HTTP process per data directory (and one Render instance; `cloud_lock` rejects a duplicate cloud owner); wait for deploy/restart to finish; never delete `-wal`/`-shm`/lock files or databases; if wedged, restart via the approved process/Render action under G2 and check integrity on a copy.
  - **Corruption/integrity failure:** stop the service, preserve all three DB files and logs, run `scripts/ops_check.py` against a copy, do not improvise writes/restores on the live file; use a verified `pilot_backup` restore only under an approved G3 procedure, otherwise escalate to founder.
  - **Disk full:** check disk/instance usage, do not manually delete live SQLite files, preserve/obtain an approved backup, expand/clean only with founder approval; restart under G2 and verify `/api/health`, `/api/ready`, pilot session.
  - **Expected pilot-only `404`s:** `/office/`, `/api/mining/*`, `/api/v1/*`, shared `/api/login` and replay paths returning `404 {"error":"Not found","request_id":"..."}` are the intended block — not an outage; do not disable the flag.
  - **TLS/custom domain:** `atlasiqco.com` certificate failures (audit 18 Dec) → use the provider HTTPS origin until founder fixes the certificate/domain; do not claim the custom domain works. In cloud HTTPS mode A26 requires exact public `Host`/`Origin`; loopback/unknown values get `403` (never enable `ATLASIQ_CLOUD_LOCAL_DEV=true` in production).
  - **Data-loss/security suspicion:** stop onboarding, preserve evidence, escalate immediately to the founder; no hidden retries or direct SQLite edits.
- **Founder gate:** G2 for any deployment/Render action/restart/config change, G3 for restore/backup destination/encryption, G4 for support contact/alerting; none of those external actions are performed by this checklist.

## 8. Rollback, restart and backup/restore outline

### Step 8.1 — Stop/restart the local dry-run server gracefully (A14)

- **Command/route:** in the server terminal send `Ctrl+C`, or send `SIGTERM` to the local synthetic process (`kill -TERM <PID>`). `corridor_lifeline/mining_server.py` `main()` installs SIGTERM/SIGINT handlers and calls `run_local_service` (local cooperative server; the cloud runtime uses `GracefulHTTPServer`); it stops `serve_forever`, waits for in-flight request threads, closes the service idempotently and exits `0`. Restart with the Step 1.1 command against the same `ATLASIQ_DATA_DIR`, then repeat Step 1.2 (`/api/health` + `/api/ready`) and Step 3.1/3.2.
- **Source:** `corridor_lifeline/mining_server.py` (`run_local_service`, `GracefulHTTPServer`, `main`, `MiningService.close`, `closing`, `readiness_status`); `corridor_lifeline/cloud_server.py` (`run_cloud` sets `service.closing` before HTTP shutdown); [ops-monitoring-runbook.md](ops-monitoring-runbook.md) sections 8–9, 11. A14 manual loopback SIGTERM smoke: ready then exit `0` in ~0.21s.
- **Expected:** local process exits `0` after draining (not a forced kill); while closing, `/api/ready` may return `503 {"status":"not_ready",...}` instead of claiming ready. After restart `/api/health` is `200`, `/api/ready` is `200 status:"ready"` with expected `checks`, `/api/pilot/session` becomes `200` after login with the existing account (pilot sessions live in `auth.sqlite3` and survive a same-data restart; shared-token demo sessions do not), and the pilot-only `404` checks still pass. Only one HTTP process may own a data dir (`corridor_lifeline/cloud_server.py` `cloud_lock` for cloud).
- **Failure action:** port in use/duplicate owner → stop the old process/find the stale process before restarting; do not start a second server on the same data dir; process exits nonzero/stuck or `/api/ready` stays 503 → inspect storage/config/logs (runbook section 7), fix permissions/disk or missing required DB tables, preserve evidence; use forced kill only after normal drain fails on a synthetic/local process and never against a live customer write without founder approval.
- **Founder gate:** none for loopback synthetic; cloud/Render restart or `SIGTERM` to production is G2.

### Step 8.2 — Deployed/Render rollback if a deployment is ever approved (A14/A26/G2)

- **Command/route:** **founder gate G2 — do not execute in this onboarding dry run.** Use Render's approved rollback/redeploy to the last reviewed good revision/image and the documented checks in [ops-monitoring-runbook.md](ops-monitoring-runbook.md) section 9 and [pilot-deployment-checklist.md](pilot-deployment-checklist.md); then verify `GET /api/health`, `GET /api/ready` (`status:"ready"`, `mode:"pilot"` in pilot-only mode), pilot login/session and blocked-route `404`s. In cloud HTTPS mode `corridor_lifeline/cloud_server.py` `CloudOriginHandler` (A26) must accept only the exact configured public `Host` and exact public `Origin` for POST/DELETE; loopback/localhost/unknown Host → `403 {"error":"Host not allowed"}`, loopback Origin on POST/DELETE → `403 {"error":"Same-origin authorization required. Reload the page."}`. `ATLASIQ_CLOUD_LOCAL_DEV=false` is the production default and must remain false; `true` is explicit local-development opt-in only and is never used for production.
- **Expected:** the approved revision is serving with `ATLASIQ_PILOT_ONLY=true` (strict literal), `ATLASIQ_CLOUD_AUTO_AI=false` unless separately approved, exact HTTPS public origin/token in the secret manager, one instance/data-dir owner, strict `ATLASIQ_CLOUD_LOCAL_DEV=false`, and a compatible tested coherent `pilot_backup` snapshot per G3/G9. Startup/config validation fails closed before service/listener on bad flags/origin/token/data-dir traversal; graceful shutdown sets `closing` and `/api/ready` reports not_ready during shutdown. Automatic deploys are off.
- **Failure action:** any blocked route returning `200`/`401`/`403` instead of `404`, `/api/ready` 503 outside an expected shutdown/storage fault, cloud HTTPS mode accepting loopback/unknown Host or loopback Origin, crash loop, missing persistent data, or uncertain env/secret state → stop, do not onboard, roll back again/forward only with founder approval, and record the incident. **Pre-A6 rollback hazard:** `ATLASIQ_PILOT_ONLY` was added in A6 (`882beb4`); rolling back before A6 ignores the flag and exposes legacy `/office/`, `/api/mining/*`, `/api/v1/*` and replay surfaces. For any pilot with real data, do not roll back before A6 unless legacy access is blocked at the proxy or data is removed, and only with founder approval. `ATLASIQ_PILOT_ONLY=true` does not stop background collectors/Chief/workflow scheduler; keep `ATLASIQ_CLOUD_AUTO_AI=false` unless approved.
- **Founder gate:** **G2** (deployment/rollback/secrets/TLS/real-host `ATLASIQ_PILOT_ONLY`) and **G3/G9** (backup/restore/encryption/offsite/retention); this checklist itself performs no deployment, DNS/TLS or remote changes.

### Step 8.3 — Coherent pilot backup/restore with `pilot_backup` (A14; preferred, and required baseline before first real data)

```bash
# Backup the coherent pilot set into a NEW directory outside the repo/live disk (requires auth.sqlite3 + pilot.sqlite3; includes mining.sqlite3 if present):
BACKUP_DIR="/approved/private-storage/pilot-backup-$(date -u +%Y%m%dT%H%M%SZ)"
python -m corridor_lifeline.pilot_backup backup \
  --data-dir "$ATLASIQ_DATA_DIR" \
  --backup-dir "$BACKUP_DIR"

# Restore into a NEW isolated target (never over the live database); verifies manifest hashes/integrity before creating target:
RESTORE_TARGET="/isolated/restore-check-$(date -u +%Y%m%dT%H%M%SZ)"
python -m corridor_lifeline.pilot_backup restore \
  --backup-dir "$BACKUP_DIR" \
  --target-dir "$RESTORE_TARGET"
```

- **Source:** `corridor_lifeline/pilot_backup.py` (`backup_pilot_data`, `restore_pilot_data`, `_read_manifest`, CLI `backup --data-dir --backup-dir`, `restore --backup-dir --target-dir`; stdlib + SQLite online backup API); [ops-monitoring-runbook.md](ops-monitoring-runbook.md) sections 5–6; A14 tests `tests/test_a14_pilot_backup.py` **3/3 pass** (synthetic round-trip, manifests/modes/hash/integrity, refusal of existing target/tampered hash/missing required DB with no partial target, CLI backup/restore overwrite refusal). This is the **preferred coherent pilot-data-set helper** for `auth.sqlite3` + `pilot.sqlite3` (+ `mining.sqlite3` when present).
- **Expected — backup:** exit `0`; JSON receipt has `backup_dir`, `"manifest":"manifest.json"`, `created_at`, **`"encrypted": false`**, `files` for each selected DB with `sha256`, `size_bytes`, `"integrity":"ok"`, `table_count`, `user_version`. Snapshot uses SQLite online backup API; target dir is new (refuses existing/symlink destination), files/dir/manifest are private modes (0600/0700), `manifest.json` has format `atlasiq-pilot-backup`, version 1, `encrypted:false`, hashes/integrity/schema counts and **no credentials, emails, readings or audit rows**. Required `auth.sqlite3`/`pilot.sqlite3` must exist as regular files; a missing required DB refuses; partial output is cleaned up except `SnapshotPublishedError` keeps the verified published file and exits nonzero (inspect before retrying). **Quiesce/suspend writers for a coherent cross-database snapshot invocation** — this helper does not lock the service or stop writes. It is **not encrypted** and is local; approved encryption/offsite storage/key custody/retention/RPO/RTO remain **founder gate G3/G9**.
- **Expected — restore/drill:** exit `0`; receipt has `target_dir`, `manifest`, `created_at`, `encrypted:false`, restored file hashes/integrity/schema counts matching manifest. Restore verifies every manifest hash, integrity, table count and user_version **before** creating target; refuses existing/symlink target, tampered hash, missing required DB or unexpected name without overwriting; cleans partial target on failure except published-file error. For the drill, start the app against `RESTORE_TARGET` on a loopback-only port (`ATLASIQ_PILOT_ONLY=true`, blank credentials, synthetic/local only), verify `/api/health` 200, `/api/ready` 200 `status:"ready"`/expected `mode`/`checks`, pilot login/session, sites/readings/runway/export/audit match expected data, and `python scripts/ops_check.py --data-dir "$RESTORE_TARGET"` healthy; keep the restored target isolated and delete it only per approved cleanup.
- **Failure action:** nonzero exit / `Pilot database operation failed: ...` / existing or symlink destination / missing required DB / tampered or missing manifest/hash / integrity/schema mismatch / partial target → stop; preserve source/logs; never overwrite live DB, delete WAL/SHM, merge files by hand or upload unencrypted snapshots to unapproved storage. If `SnapshotPublishedError` occurs, keep/inspect the published file before retrying. **There is still no automated encrypted cloud backup, key-managed offsite copy, retention schedule or rehearsed cloud restore; the local synthetic drill is not a production recovery proof** — state honestly that cloud pilot data is not verified as backed up until an approved procedure exists and escalate to the founder.
- **Founder gate:** **G3/G9** for real data, encrypted offsite destination, key custody, retention/RPO/RTO, backup-before-first-real-data and any restore/cutover; **G2** for stopping/restarting the cloud service. No backup/restore of real data or offsite/cloud action is performed by this checklist.

### Step 8.4 — Secondary single-file `mining_admin` helper (local demo/single DB only; not a complete pilot backup)

```bash
# Backup ONE SQLite file to a NEW path outside the repo/disk (repeat separately if explicitly approved):
python -m corridor_lifeline.mining_admin backup \
  --database "$ATLASIQ_DATA_DIR/pilot.sqlite3" \
  --file "/approved/encrypted-volume/pilot-backup.sqlite3"

# Restore into a NEW isolated target, never over the live database:
python -m corridor_lifeline.mining_admin restore \
  --database "/isolated/restore-check.sqlite3" \
  --file "/approved/encrypted-volume/pilot-backup.sqlite3"
```

- **Source:** `corridor_lifeline/mining_admin.py` (`backup`, `restore`, `copy_database`, SQLite backup API, `PRAGMA integrity_check`, refuses existing/symlink target, reports SHA-256 and `"encrypted": false`); [ops-monitoring-runbook.md](ops-monitoring-runbook.md) sections 5–6. This copies **one** SQLite file with no coherent set manifest; it does **not** cover `auth.sqlite3` + `pilot.sqlite3` together — use Step 8.3 `pilot_backup` for pilot onboarding backup/restore.
- **Expected:** backup/restore exit `0` as applicable, JSON with path, SHA-256, `"integrity":"ok"`, `"encrypted":false`; destination must not already exist. Restore verification runs the app against an isolated copy and checks `/api/health`, `/api/ready`, pilot login/session, sites/readings/runway/export/audit and DB integrity.
- **Failure action:** nonzero exit / destination exists / integrity failure → stop; preserve source and logs; never overwrite the live DB, delete WAL/SHM or invent a backup. No encrypted/offsite/cloud restore rehearsal exists.
- **Founder gate:** **G3/G9** (and G2 for cloud stop/cutover); no real-data backup/restore execution is authorised by this checklist.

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
- **Backup before offboarding/deletion (A14):** if a retained copy is required, take a coherent Step 8.3 `pilot_backup` snapshot to an approved G3/G9 destination **before** deleting site readings; deleting a site cannot remove exports, backups or prior audit snapshots. **Founder gate:** G1/G5 for offboarding/erasure authorisation, retention/redaction decision and legal review, and G3/G9 for any retained backup; local synthetic dry run only unless approved.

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
| `python -m corridor_lifeline.mining_server --host 127.0.0.1 --port 8780 [--monitor]` | `corridor_lifeline/mining_server.py` (`main`, `parse_pilot_only`, `validate_local_config`, `run_local_service`, `GracefulHTTPServer` for cloud, `MiningService`, `pilot_only_blocked`, `pilot_cookie`, `readiness_status`, `read_body`, `BodyReadTimeout`); `corridor_lifeline/runtime_config.py` (`validate_public_origin`) | Local pilot server: strict `ATLASIQ_PILOT_ONLY` literal `true`/`false`; strict nonloopback/host/origin/token config before service/listener; SIGTERM/SIGINT graceful drain/exit 0; one total 15s body deadline (`408`), declared size/incomplete `400`; fixed protocol-error JSON; blocked legacy paths `404 {"error":"Not found","request_id":"..."}`. |
| `corridor_lifeline/cloud_server.py` (`load_config`, `run_cloud`, `cloud_lock`, `CloudOriginHandler`, `CloudConfig.local_development`) | `corridor_lifeline/cloud_server.py`; `corridor_lifeline/runtime_config.py` | Cloud config validation: exact public HTTPS origin, 32–1024 printable access token, port, `ATLASIQ_CLOUD_AUTO_AI` literal, attempts 1–24, `ATLASIQ_PILOT_ONLY` literal, **`ATLASIQ_CLOUD_LOCAL_DEV` literal `true`/`false` default false**, absolute data dir without `..`/NUL, single-owner lock; **A26** cloud HTTPS exact public Host + exact public Origin for POST/DELETE (loopback/unknown rejected `403`; local/demo/opt-in unchanged); not deployed here. |
| `GET /api/health` | `corridor_lifeline/mining_server.py` (`_handle_get`) | Liveness only: `200 {"service":"AtlasIQ mining demo","status":"ok","mode":"synthetic"}`; not SQLite/worker/source/deploy proof. |
| `GET /api/ready` | `corridor_lifeline/mining_server.py` (`_handle_get`, `readiness_status`); `tests/test_a14_server_operability.py` | **A14** read-only readiness: `200 {"service":"AtlasIQ","status":"ready","mode":"pilot"\|"synthetic","checks":{...}}` or `503 not_ready` while closing/failure; pilot-only checks `auth_store`/`pilot_store` ok and `ledger:"not_checked"`, demo also checks ledger; no writes/migrations/provider calls/paths; `/api/v1/health/ready` remains `404` in pilot-only. |
| `GET /pilot` | `corridor_lifeline/mining_server.py` (`_handle_get`; `pilot.html` meta tag `atlasiq-token`) | Pilot page and same-origin CSRF token used for POST/DELETE headers. |
| `POST /api/pilot/login`, `POST /api/pilot/logout` | `corridor_lifeline/mining_server.py` (`_handle_post`; `pilot_login`, `pilot_logout`, `pilot_cookie`); `tenant_auth.py` | Per-user session cookie (`atlasiq_pilot_session`, HttpOnly/SameSite=Strict/Path=/, Max-Age 43200, Secure under HTTPS); generic 401/lockout/rate limit; logout revokes/clears. |
| `GET /api/pilot/session`, `GET /api/pilot/sites`, `GET /api/pilot/readings`, `GET /api/pilot/audit` | `corridor_lifeline/mining_server.py` (`pilot_get`, `pilot_principal`, `pilot_list_sites`, `pilot_list_readings`, `pilot_audit`); `corridor_lifeline/pilot_data.py` | Session/tenant-scoped reads; audit items + tenant auth entries; no shared/demo data. |
| `POST /api/pilot/readings` | `corridor_lifeline/mining_server.py` (`pilot_add_reading`, `read_body`); `corridor_lifeline/fuel_ingestion.py` (`validate_reading`, `runway`) | Manual reading validation, 201 stored reading + audit, 422 row errors, future-timestamp rejection; 15s body deadline/32,768-byte limit; actor/tenant from session. |
| `POST /api/pilot/readings/import` | `corridor_lifeline/mining_server.py` (`pilot_import_csv`, `read_body`); `corridor_lifeline/fuel_ingestion.py` (`parse_csv`, `TEMPLATE_HEADER`) | Raw UTF-8 CSV atomic import; 201 or 422 row errors; limits 500 rows/1,000,000 bytes/4096 field; 15s body deadline; no unit conversion. |
| `GET /api/pilot/sites/<site>/runway` | `corridor_lifeline/mining_server.py` (`pilot_runway`); `corridor_lifeline/fuel_ingestion.py` (`runway`); `corridor_lifeline/pilot_data.py` (`latest_reading`) | Latest non-future own-tenant reading → runway arithmetic/assumptions; unknown/no reading → 404; stale/future-skew flags; unknown-result behavior per tests. |
| `GET /api/pilot/export.csv`, `GET /api/pilot/sites/<site>/export.csv`; `_spreadsheet_safe` | `corridor_lifeline/mining_server.py` (`pilot_export`); `corridor_lifeline/fuel_ingestion.py` (`export_csv`, `_spreadsheet_safe` — A24); `tests/test_ingestion_runway_integrity.py` | Template CSV export, filename, records `data_export`/`data_export_all` audit; no readings → 404; **A24** neutralizes leading Unicode whitespace/control/format prefixes before formula checks with leading `'`, preserving legitimate values/roundtrip (defense-in-depth only). |
| `DELETE /api/pilot/sites/<site>/readings` | `corridor_lifeline/mining_server.py` (`do_DELETE`, `pilot_delete_site_readings`, `read_body`); `corridor_lifeline/pilot_data.py` (`delete_site_readings`) | Session + Host/Origin/CSRF + exact JSON `{"confirm":"<site>"}`; transaction + `data_deletion` audit; prior audit snapshots remain; no tenant/user/account delete route. |
| `python -m corridor_lifeline.pilot_backup backup --data-dir ... --backup-dir ...` / `restore --backup-dir ... --target-dir ...` | `corridor_lifeline/pilot_backup.py` (`backup_pilot_data`, `restore_pilot_data`, `_read_manifest`); `corridor_lifeline/sqlite_backup.py`; `tests/test_a14_pilot_backup.py` (3 tests) | **A14 preferred coherent pilot-set helper**: snapshots required `auth.sqlite3` + `pilot.sqlite3` (+ `mining.sqlite3` if present) via SQLite online backup API; manifest with format/version/created_at/`encrypted:false`/hashes/size/integrity/table_count/user_version (no credentials/emails/readings/audit rows); files 0600/dir 0700; refuses existing destination/tampered/missing required DB/new-target-only; quiesce writers; not encrypted; cloud/offsite restore still open. |
| `python -m corridor_lifeline.mining_admin backup|restore ...` | `corridor_lifeline/mining_admin.py` | Secondary per-file SQLite helper via SQLite backup API + integrity check, refuses existing target, reports unencrypted SHA-256; single file only, no set manifest; not a complete pilot backup. |
| `python scripts/ops_check.py --data-dir ... [--limit N]` | `scripts/ops_check.py` | Stdlib read-only SQLite integrity/count/audit review (`mode=ro`, no network/writes); redacts actor emails, omits detail JSON; exit 1 on unhealthy. |
| `python scripts/load_check.py [--concurrency N --rounds N --timeout N]` | `scripts/load_check.py`; `tests/test_load_check.py` (6), `tests/test_pilot_integration_cli_load.py` (3) | Stdlib loopback synthetic load/smoke harness: health, pilot-only probe, concurrent login/session/runway/CSV import/export, safe latency/error JSON; default 44 req/0 errors; A14 408 req/0 errors; no real data/secrets/hosted-load proof. |
| `scripts/atlasiq doctor|health|login|logout|sites|runway|readings list|readings add [--dry-run]|import <csv> [--dry-run]|export [--site] [-o]|audit --json` | `scripts/atlasiq`; `cli/SKILL.md`; `tests/test_atlasiq_cli.py` (12), `tests/test_pilot_integration_cli_load.py` (3) | **A10/A20/A30** stdlib CLI on real `/api/health` + `/api/pilot/*` routes: hidden prompt/`--password-stdin`, 0600 session file outside repo never printed, dry-run before writes, exit codes 0–6, JSON output/errors, export metadata; A20/A30 **21 targeted tests OK** (12+6+3) and CLI integration 3/3; no delete command. |
| `route_for_log` redaction | `corridor_lifeline/mining_server.py` (`route_for_log`, `log_structured_error`); `tests/test_security_headers_logging.py` | **A23/A14:** fixed route templates/placeholders; query/fragment stripped; unrecognised pilot paths never log raw IDs/query/path; fixed protocol-error JSON; stderr JSON only `request_id`/`route`/`status`/`error_class`; tests 8/8 security + 17/17 contract + 9/9 auth = combined 25 OK. |
| `python -m unittest tests.test_cloud_server tests.test_pilot_only_gating -v` | `tests/test_cloud_server.py` (18 tests incl 5 A26), `tests/test_pilot_only_gating.py` (11) | **A26** local cloud HTTPS Host/Origin rejection probes + local/demo/opt-in preservation + strict config flag validation; recorded **29/29 OK** (8.909s). |
| `ATLASIQ_PILOT_ONLY`, `ATLASIQ_DATA_DIR`, `ATLASIQ_PUBLIC_ORIGIN`, `ATLASIQ_ACCESS_TOKEN`, `ATLASIQ_CLOUD_AUTO_AI`, `ATLASIQ_CLOUD_DAILY_ATTEMPTS`, `ATLASIQ_CLOUD_LOCAL_DEV` | `corridor_lifeline/mining_server.py`; `corridor_lifeline/cloud_server.py`; `corridor_lifeline/runtime_config.py`; `deploy/render/README.md`; `docs/pilot-deployment-checklist.md` | Strict literal flag validation and fail-closed config wiring; A31 (`d5030ef`) makes exact-pin `requirements-platform.lock` the canonical install set for Makefile and all Dockerfiles, with `requirements.txt`/`requirements-dev.txt` as direct-declaration manifests guarded by `tests/test_dependency_declaration.py` (A31 DONE verification pending); live Render env/flag/TLS/behaviour remains unverified (G2). |
| Evidence/security references | [pilot-readiness-gate-evidence.md](agent-team/pilot-readiness-gate-evidence.md), [a18-secret-history-and-dependency-audit.md](agent-team/a18-secret-history-and-dependency-audit.md), [founder-gates.md](agent-team/founder-gates.md), [ops-monitoring-runbook.md](ops-monitoring-runbook.md), [operations-runbook.md](operations-runbook.md), [pilot-deployment-checklist.md](pilot-deployment-checklist.md) | A29 evidence matrix (Bianca verified **703 tests OK, skipped=1 at `6f618fc`**), A18 history/dependency audit (0 actual secret matches; pattern-only, not CVE certification), 16 founder gates G01–G16, A14 readiness/backup/shutdown/log hardening, A23/A24/A26 evidence. A27 remains in flight; A28/A31/A32 landed during refresh and require final verification (see their DONE entries); encrypted/offsite backup, hosted verification, monitoring, pip-audit/digest pin remain open. |

**Outstanding gates before real customer data (not closed by this checklist):** **NOT YET READY for potential pilots.** Founder gates G01–G16 / G1–G5 above remain open or unverified: buyer list + exact drafts approval (no sending), deployment + real-host `ATLASIQ_PILOT_ONLY=true`, DNS/TLS approved public HTTPS origin, host secrets/environment, pricing/terms/legal/privacy/provider rights, frontend UI via Codex/final UI acceptance, encrypted offsite backup/key custody/retention/RPO/RTO and rehearsed cloud restore (A14 `pilot_backup` is local/unencrypted only), support contact/conversation/alerting, capacity/hosted soak, and final security acceptance/residual-risk sign-off. In-flight **A27** and verification of just-landed **A28** (`29e5752` fix / `b2fd51e` DONE), **A31** (`d5030ef` dependency/deploy-lock reconciliation; DONE verification pending), and **A32** (`a1d050e` timing-flake hardening / `51f8be3` DONE), plus remaining A15/A21 P0/P1/P2 items, must complete and be verified on `origin/main` before this checklist can support a real pilot. **All dry runs in this checklist use synthetic/local data only; there are no customers, pilots, revenue or measured savings established, and no licence, endorsement or provider permission is invented.** No deployment, DNS/TLS, secret value, spend, sign-up, provider call, buyer contact, sending or package install is performed by this checklist.
