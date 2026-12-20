# Pilot onboarding backend checklist (operator runbook)

**Status:** operator checklist refreshed in place by **A92** against current backend evidence on `origin/main` (verified at A92 claim `83ebc7df64988a9eca6daf5ae2651654788fab3e`; includes A82–A87 evidence and prior A43/A45/A49/A50/A62/A68/A71/A73/A81/A85 work). **NOT YET READY FOR POTENTIAL PILOTS — preparation/operator checklist only, not pilot approval, deployment approval, security certification or customer-data authorisation.** No buyer sending/contact, real customer data, spending, signup, deployment, DNS/TLS or secret change is authorised here; every command below is synthetic/local unless Jaydeane explicitly clears the relevant gate below. Source code, routes and tests on `origin/main` remain authoritative; re-verify if code changes.

**Honest baseline — keep in every pilot conversation and record:** AtlasIQ is a solo-built working prototype for remote WA fuel runway. The current demo uses **synthetic operational data**. There are **no customers, pilots, revenue or measured savings yet**. Runway output and the A68 options are deterministic arithmetic on user-supplied tank, burn, reserve and delivery assumptions — **not remaining fuel time now**, not a prediction, not a closure/risk/supply guarantee and not an operational instruction. Cost, supplier names, prices, lead times and feasibility are deliberately **not modelled** (`cost/feasibility not modelled — operator to confirm`). The 0–100 score is supporting context only; pilot API/CLI/UI lead with runway + options. Proposed pricing, pilot scope and dates are discussion proposals only, not commitments or first-touch claims. No customer, licence, supplier, endorsement or provider permission is invented in this checklist.

**How to read this checklist**

- Replace every `<PLACEHOLDER>` with an approved local/synthetic value first. Dry runs use reserved-domain synthetic identities such as `synthetic-pilot@example.invalid`, fictional tenant/site names (`Synthetic Operator A`, `synthetic-site-a`) and synthetic CSVs only. Never paste real customer data into this repo, shell output, tickets or chat.
- `BASE` is the exact origin you are checking. For local loopback use `http://127.0.0.1:8780` (default `mining_server` port). Only use an approved `https://<approved-origin>` under Jaydeane's deployment gate; `Origin` must equal `$BASE` (or the configured public origin).
- Start a fresh shell and remove temporary cookie/export/CLI files when finished. Cookie jars and CLI session files are sensitive session material; never `cat`, commit or log them; never put passwords, cookies or CSRF tokens in query strings, argv, env, docs or chat.
- Every step below cites its current source/docs/tests and, where relevant, the committed evidence lane and commit SHA. Recorded test counts are copied from lane DONE entries; synthetic local tests are not hosted/TLS/production/security acceptance.

## 0. Founder gates — explicit stop-list and honest verdict

**This checklist is NOT pilot approval.** If any gate box below is missing or has no evidence, stop and continue **local loopback synthetic dry runs only**. The full register with exact decisions/evidence is [founder-gates.md](agent-team/founder-gates.md); the current evidence pack is [pilot-readiness-gate-evidence.md](agent-team/pilot-readiness-gate-evidence.md) (A85 refresh, docs `6dce7365dc9d65567ec37ea6701a9b25657b06ae`, DONE `8743f373ce47c0e6234d6bb42e87fecd1dc5de59`).

| Gate | What remains open / Jaydeane-only decision | Evidence to inspect | Verdict if not evidenced |
|---|---|---|---|
| **1. Buyer sending approval (G01)** | Exact buyer/pilot list + exact drafts + recipient/channel rows + written approval block. A11 preparation is **NOT APPROVED — NOT SENT** with 0 candidate rows populated from repo evidence; no real tenant, identity, buyer contact or sending until Jaydeane approves. | [buyer-top20-approval-packet.md](agent-team/buyer-top20-approval-packet.md), [pilot-claims-register.md](pilot-claims-register.md), [CONTINUATION-ACCEPTANCE.md](agent-team/CONTINUATION-ACCEPTANCE.md) | **OPEN — stop**; local synthetic only. |
| **2. Deployment, DNS/TLS and secrets (G02–G04)** | No deployment approval or live verification exists. Live Render revision and `ATLASIQ_PILOT_ONLY` value/behaviour are unknown/unverified; last documented app deploy is 14 Dec 2026 (`13aa631`). Custom apex `atlasiqco.com` TLS failed (exit 35) and `www` validation failed (exit 60) on 18 Dec 2026; current live DNS/TLS state unknown. Host secrets are unknown/unverified; no values in repo/docs/logs. Only Jaydeane controls Render, registrar/DNS/web-host, certificates, secret manager and approved HTTPS origin. Pre-A6 rollback hazard: before `882beb4` ignores `ATLASIQ_PILOT_ONLY` and exposes legacy surfaces. | [pilot-deployment-checklist.md](pilot-deployment-checklist.md), [deploy/render/README.md](../deploy/render/README.md), [ops-monitoring-runbook.md](ops-monitoring-runbook.md), `corridor_lifeline/cloud_server.py`, `corridor_lifeline/runtime_config.py` | **OPEN — stop**; no deploy/DNS/secret change; local loopback synthetic only. |
| **3. Pricing and commercial terms (G05)** | Prices, 50/50 payment, four-week scope and success criteria are proposals only; no signed pilot, revenue or customer exists. Jaydeane is the pricing/contracting owner and must confirm scope, price, tax/GST wording, terms and commitments in writing before any offer/kickoff; first-touch outreach must not quote price/dates. A68 options model no costs/prices/supplier names/lead times/feasibility. | [pilot-claims-register.md](pilot-claims-register.md), [CONTINUATION-ACCEPTANCE.md](agent-team/CONTINUATION-ACCEPTANCE.md), [atlasiq-pilot-offer.md](agent-team/atlasiq-pilot-offer.md) | **OPEN — stop**; no price or commercial claim. |
| **4. Retention decisions (G12 and related policy)** | A51 leaves **7 explicit OPEN retention decisions** (reading retention; audit/auth retention + account-closure linkage; backup expiry/encryption/destruction; export-copy retention; log retention; privacy/residency/processor policy) for Jaydeane/legal; A38/A51 leave retention windows, account closure, audit redaction and backup destruction **NOT decided**. No retention number/policy is invented. A43 per-user operator lifecycle is CLI-only; A53 duplicate detection is read-only; A27/A56 audit hash chains are local tamper-evidence only (not WORM/tail-truncation proof); A73 backup is local synthetic/unencrypted (`encrypted:false`) without quiescing. `__Host-` cookie migration coordination remains open. | [pilot-retention-export-deletion-checklist.md](agent-team/pilot-retention-export-deletion-checklist.md), [pilot-data-lifecycle-offboarding.md](agent-team/pilot-data-lifecycle-offboarding.md), [a43-account-lifecycle-ops.md](agent-team/a43-account-lifecycle-ops.md), [ops-monitoring-runbook.md](ops-monitoring-runbook.md) | **OPEN — stop**; synthetic local only; no erasure/retention/encryption claim. |
| **5. Codex frontend / final UI acceptance (G07)** | Repo evidence records no completed Codex frontend deliverable or acceptance. Existing `/pilot` portal has local Chromium QA and bounded independent review, but Safari/WebKit and axe/accessibility checks are unverified and the separate A2 Codex security review/acceptance is absent. A68 added only minimal runway headline/options display under the existing hero in `pilot.html`/`pilot.js` (textContent, clears on logout, hidden for legacy responses; no redesign/CSS change); A74–A87 are backend/docs/review/test-only. Only Jaydeane can prompt/scope Codex or explicitly accept the existing bounded portal; do not claim Codex UI work or edit frontend/UI files here. | [pilot-portal.md](pilot-portal.md), [reviews/a21-pilot-backend-security-review.md](agent-team/reviews/a21-pilot-backend-security-review.md), `corridor_lifeline/dashboard_assets/pilot.html`, `pilot.js`, frontend tests | **OPEN — stop**; frontend/UI parked for Codex; no frontend/UI edits. |

*Other open founder gates in [founder-gates.md](agent-team/founder-gates.md) remain open and are not cleared by this checklist:* G06 public legal/privacy pages/site claims, G08 provider data rights/attribution, G09 backup destination/encryption/keys/RPO/RTO/cloud restore, G10 monitoring/alert routing/on-call, G11 AI spending policy/automatic AI (default off), G13 support contact/escalation, G14 disk/capacity/hosting budget owner, G15 qualified pilot site/founder-led discovery/data permissions, G16 final security acceptance/residual-risk sign-off.

**Verdict rule and current verdict:** **NOT YET READY FOR POTENTIAL PILOTS.** Every gate box above must have real evidence and written Jaydeane approval before any real onboarding, buyer sending/contact, real data or production use. None of the five gate boxes is cleared at this A92 refresh; local synthetic tests, including A82–A87 evidence below, do **not** clear any gate or constitute Bianca/Jaydeane acceptance.

### 0.1 Current evidence baseline for this refresh (A82–A87 and grounding)

| Lane | Committed evidence (full SHAs) | Recorded evidence / counts (copied from DONE/board) | What it establishes / honest limit |
|---|---|---|---|
| **A82 — OpenAPI route-inventory parity proof** | claim `52e232e08890ba34e845afb8bcc1d87c1a936c9a` / feature/test `0e6aee018e2ee72b9bbd98a686944f39ffb0b25f` / DONE `16e37fd1ef39e8772a104502692b215063cb646a` | New `tests/test_pilot_openapi_route_inventory.py` (322 lines, 2 tests): **2 tests in 1.123s OK**; focused 5 modules **35 tests in 14.662s OK**; full Python **861 tests in 138.006s OK exit 0 (0 failures/errors/skips)**. | Handler AST has only GET/POST/DELETE verbs; `_handle_get`/`pilot_get`/`_handle_post`/`do_DELETE` `/api/pilot` literals match expected sets; **14 documented pilot ops / 13 pilot paths** equal OpenAPI `/api/pilot/*` ops; live loopback probes prove auth/CSRF parity across every documented pilot op (`GET /api/pilot/csrf` public; cookie-only GETs 401 without cookie/200 with cookie; CSRF+Origin required on login/logout/POST/DELETE mutations; undocumented mutations generic 404). **No OpenAPI/production/frontend change.** Observation only: OpenAPI `info.description` still carries historical known-open-gaps prose predating A45/A50 (does not affect route/auth parity; left unchanged). Limits: AST/source-pattern tied to current Handler structure; synthetic local only; not arbitrary dynamic dispatch or hosted proof. |
| **A83 — Readings pagination/filter boundary proof** | claim `fa6931056f4f252a90934f5342dbd876eb3c8d33` / feature `b7235f090e06740bbcafabe8a5bdf85260d02b64` / DONE `9d3b19ca8a9ebf0bfc41e83eeb250e069f7d78b6` | New `tests/test_pilot_readings_pagination.py` (1 test): focused 8 modules **79 tests in 46.729s OK**; full Python **868 tests in 145.252s OK exit 0 (0 failures/errors/skips)**. | Existing tests + new no-side-effect test prove readings/audit pagination boundaries and filtering: `limit` 1–500 (readings default 100, audit default 200), `offset` 0–100000, `auth_entries` fixed latest 100; invalid values return generic bounded 422/404 with no raw query echo and auth precedence preserved; valid/invalid GET queries leave readings/sites/audit/chains and raw SQLite bytes identical, tenant isolation and UTC+`rowid` ordering unchanged. **No production code changed.** Limits: no cursor/keyset/total count/extra filters; UTC+`rowid` tie-break only; synthetic local only; no hosted/CI-green claim. |
| **A84 — CLI auth/session error proof** | claim `a7fe8c22ee70f46862867c2dc2dab7bc8f28957d` / feature/test `8c06df3accd13e4223ce05ef23ff8aacfe148cbf` / DONE `fe26cd7afda4ccf36cf759813f7711ad5b8f0d9a` | New `tests/test_pilot_cli_auth_errors.py` (254 lines, 3 tests): **3 tests in 1.835s OK**; related 6-module auth/CLI set **42 tests in 17.105s OK**; full Python **865 tests in 139.778s OK exit 0 (skipped=10, 0 failures/errors; lane Node absent)**. | Real TTL-expired CLI session protected commands exit `4` with generic `Sign in with a pilot account to continue.` and no token/password/cookie/CSRF/stack echo; corrupt/structurally invalid/wrong-`cookie_name`/blank-token/different-server local 0600 session files exit `4` generic `Not signed in (<reason>). Run: atlasiq login --email <email>` with no file-content/secret echo; closed-port CLI `login --password-stdin` exits `3` generic `Cannot reach AtlasIQ server` with no password/session file. **No production/CLI change.** Limits: synthetic loopback/temp SQLite only; expiry uses patched server test clock not wall-clock wait; invalid files cover corrupt JSON/structural/server mismatch, not OS permission-denied read; no hosted/TLS/pen-test proof. |
| **A85 — Pilot gate evidence refresh post A74–A81** | claim `4bcce3a8bd2aaf59ae6b55399bf1b5539f29e5bf` / docs `6dce7365dc9d65567ec37ea6701a9b25657b06ae` / DONE `8743f373ce47c0e6234d6bb42e87fecd1dc5de59` | Docs-only: gate pack 124→132 lines (29+/21-, 128,590 bytes); 8 new rows A74–A81; **188/188** full SHAs ancestors; 42 short commit ancestors+3 noncommit; links 21 refs/18 unique/0 missing; focused **106 tests in 21.783s OK**; full **868 tests in 145.371s OK** on tree `6dce736`. | Current gate evidence map through A81 including A74/A80 review findings, A75/A77/A78/A81 test proofs, A79 prior gate refresh; retains A79 assignment anchor for A68/A70/A71/A72/A73; records A74–A81 DONE without inventing Bianca acceptance; verdict **NOT YET READY FOR PILOTS** and 5 numbered Jaydeane-only blockers; docs-only/no product/test/frontend edits by A85. Limits: records lane counts from board/comms; does not replace lane evidence; A74/A80 flagged citation discrepancies remain upstream. |
| **A86 — Independent evidence-citation review of A74–A81** | claim `9848822e494d36b44d50e204f3c00f771d236e59` / review doc `66dd4588fb1fbe0948aebc0ae5af9e5824b71150` / DONE `821ac2af877aa9cf67fb8d51e9ccb5410ac2724e` | Docs-only review `docs/agent-team/reviews/a74-a81-evidence-review.md` (96 lines): 57 SHA tokens / 51 commit tokens → 38 distinct ancestors / **0 bad** + 6 historical noncommit occurrences; 58 paths / **0 bad** (55 exist + 3 explicitly absent negatives); **101 count checks / 0 mismatches**; **2 flagged doc/citation groups** (A77 literal feature-placeholder token in upstream comms — board/header correct; A81 5 bad line ranges = 6 quoted items). No test suite run by A86. | Independent citation audit of A74–A81 DONE evidence: A74/A75/A76/A78/A79/A80 **PASS**; A77 **PASS WITH DOC DISCREPANCY** (placeholder only); A81 **PASS WITH CITATION DISCREPANCIES** (bad upstream line ranges: `test_pilot_http.py:813-821` unrelated logout-storage-failure test; `838-856` truncates 857-858; `test_auth_hardening.py:290-344` omits def 289/final 345-346; `test_pilot_http.py:248-261` use 252-264; `test_security_headers_logging.py:303-356` omits final line 357). A86 did not edit other lanes' files/rows; discrepancies remain upstream and are **not** copied as verified line claims here. Limits: citation/evidence review only, not Bianca/Jaydeane acceptance, test re-run or security review. |
| **A87 — Runway options HTTP parameter boundary proof** | claim `3b9595d906d67aacfcf902d9c56eb6b7968abfd3` / feature/test `eff0bd7864f2e35ffb613ddd63ce3f6441b3c8d1` / DONE `7758f21c7f2eb069283c213b9b94f4489e34798b` | New `tests/test_pilot_options_param_boundaries.py` (263 lines, 3 tests): **3 tests in 1.653s OK**; focused 4 modules **29 tests in 7.744s OK**; full Python **864 tests in 141.978s OK exit 0 (0 failures/errors/skips)**. | Exact option bounds/regex: `delivery_advance_hours` 0–720 (default 12), `safety_buffer_hours` 0–168 (default 6), `topup_litres` 1–10000000 (omitted = target sizing), `target_runway_hours` 1–8760 (default 48), `burn_reduction_pct` 1–90 (default 20); only unsigned ASCII decimal. Negative/zero/out-of-range/huge/NaN/inf/unicode/signed/duplicate/secret values across five params (~150 cases) return static generic 422 envelope with matching request ID, bounded body, no Set-Cookie/stack/path/sqlite/secret echo, exactly one safe 4-field structured log, and leave readings/audit/sessions unchanged; valid decimal min/max edges (including topup 315000 L exact tank headroom) return 200 with parsed params/headline/5 options. **No production change.** Limits: synthetic local loopback/temp SQLite only; proves tested invalid families and side-effect snapshots, not exhaustive fuzzing or hosted/TLS/real-data behavior. |

*Earlier grounding SHAs cited in steps:* A49 feature `28de5b88d82392fb21d896a9224068f87a5e2bef` / DONE `e3e88a04b33773f779d2043bde9623089d8d1fde`; A50 feature `a2537ebb1c122ebe876c9953e45cbae36267907b` / DONE `09237a266202b29747ddb8e56106c189ff241411`; A62 feature `8cbe181a57a92ca102c11ccc64f4b383b700f254` / DONE `0b58a0cc0dd449f83447159536cc1ab8e9c55fa1`; A68 feature `cb6cb6fe175fda4bead90055f55af627e0f7e401` / DONE `050c9f87246559238e67d71f8991b5f8d189e7fe`; A71 docs `1eab018a9decb90fc2312064934c75584f44ffb5` / DONE `308bbc7b8f66b7cb58e67c4c962d6bce665f28ea`; A73 feature `a47f49b80cef835bc5306e4ef2566f146627ef67` / DONE `7ef5fd1cfe2c25efa8030400a85e17dadf4c5c73`; A79 docs `5ded1daf37e47baaed460ec1f2162b52fcdb8ed8` / DONE `326e96f5f21dcc022608a9fa47977a75c311d29b`; A81 feature `de6a66bb29c8c1bca6dfa52135b49d33b3d482b0` / DONE `d627daef88e0658d4dd7be3ce83d953dbac8463b`. A86 review flags upstream A81 line-range discrepancies; this checklist relies on A81-backed behavior/tests and A86's audit note rather than copying those cited ranges.

## 1. Prepare a local synthetic environment (loopback only; no founder gate needed)

### Step 1.1 — Choose an isolated data directory and start the pilot-only loopback server

```bash
export ATLASIQ_DATA_DIR="/absolute/private/path/atlasiq-pilot-onboarding"   # outside repo; private directory
mkdir -p "$ATLASIQ_DATA_DIR" && chmod 700 "$ATLASIQ_DATA_DIR"
ATLASIQ_PILOT_ONLY=true ATLASIQ_ACCESS_TOKEN='' ATLASIQ_PUBLIC_ORIGIN='' \
  OPENAI_API_KEY='' OPENAI_MODEL='' \
  python -m corridor_lifeline.mining_server --host 127.0.0.1 --port 8780
```

- **Evidence citation:** `corridor_lifeline/mining_server.py` (`main`, `parse_pilot_only`, `validate_local_config`, `run_local_service`, `GracefulHTTPServer`, `MiningService`), `corridor_lifeline/runtime_config.py`, `corridor_lifeline/cloud_server.py`; [ops-monitoring-runbook.md](ops-monitoring-runbook.md) section 7; [pilot-deployment-checklist.md](pilot-deployment-checklist.md). A85 gate pack (`6dce7365dc9d65567ec37ea6701a9b25657b06ae` / DONE `8743f373ce47c0e6234d6bb42e87fecd1dc5de59`) records current gate state.
- **Expected:** process stays running and prints the loopback startup banner; config is validated before any listener starts. `ATLASIQ_PILOT_ONLY` accepts only literal lowercase `true`/`false`; `--host`, `--port` (and optional `--monitor`, which onboarding must not use) are the server flags. `Ctrl+C`/`SIGTERM` exits `0` after cooperative drain.
- **Failure action:** parser/config failure prints a generic fail-closed error (exit 2); fix the named flag/value without printing secret values; do not disable pilot-only for a real pilot. Port in use → stop old process or choose another loopback port and update `BASE`.
- **Gate:** starting a deployed/cloud runtime or setting production env/secrets is **Gate 2 (deployment/DNS/TLS/secrets)**; this tokenless loopback synthetic command is local dry-run only.

### Step 1.2 — Health, readiness, pilot-only gating, JSON CSRF bootstrap and OpenAPI route inventory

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
CSRF="$(curl -sS "$BASE/api/pilot/csrf" | python3 -c 'import json,sys; print(json.load(sys.stdin)["csrf_token"])')"
test -n "$CSRF" || echo 'No CSRF token found; do not proceed'
# Older-server HTML fallback (same token): CSRF="$(curl -sS "$BASE/pilot" | sed -n 's/.*<meta name="atlasiq-token" content="\([^"]*\)".*/\1/p')"
```

- **Evidence citation:** `corridor_lifeline/mining_server.py` (`_handle_get` `/api/health`/`/api/ready`/`/api/pilot/csrf`/`/pilot`, `readiness_status`, `pilot_only_blocked`, `pilot_cookie`, `read_body`/`BodyReadTimeout`); [ops-monitoring-runbook.md](ops-monitoring-runbook.md) sections 1, 3, 8, 12; **A82** route-inventory proof (`0e6aee018e2ee72b9bbd98a686944f39ffb0b25f`, DONE `16e37fd1ef39e8772a104502692b215063cb646a`, counts in section 0.1) confirms documented pilot ops count **14 pilot ops / 13 pilot paths** (OpenAPI unchanged **15 paths / 16 operations**), GET/POST/DELETE-only Handler AST, live auth/CSRF matrix, public `/api/pilot/csrf`, undocumented mutation generic 404; **A50** feature `a2537ebb1c122ebe876c9953e45cbae36267907b` / DONE `09237a266202b29747ddb8e56106c189ff241411`; **A61** error/header contract and A71 rehearsal docs (`1eab018a9decb90fc2312064934c75584f44ffb5`) support the same CSRF/error behavior.
- **Expected:** health `200` synthetic liveness only; `/api/ready` `200 {"service":"AtlasIQ","status":"ready","mode":"pilot","checks":{"auth_store":"ok","pilot_store":"ok","ledger":"not_checked"}}` (demo checks ledger too; readiness is read-only, no worker/source/deployment proof); `legacy_sites=404`, `office=404`, `pilot_session_without_cookie=401`, `pilot_page=200`; `GET /api/pilot/csrf` returns `200 {"csrf_token":"<redacted>"}` with no cookie/auth/CSRF requirement, security headers/no-store, bad Host generic 403; token alone is not auth; `/pilot` meta fallback remains. Per A82, every documented pilot op follows the auth/CSRF matrix and undocumented pilot mutations return generic 404; OpenAPI stays 15 paths/16 operations.
- **Failure action:** `/api/ready` `503 not_ready` → missing/unreadable required table, shutdown, or wrong data dir; stop, preserve files/logs, run Step 6.2 `ops_check.py`, never hand-create schemas. Legacy path returning 200/401/403 instead of 404 → pilot-only/Host misconfiguration; stop. Missing/invalid CSRF/Host → do not POST; verify server/Host/Origin. Body limits: 15s total read deadline (`408` expiry), declared JSON >32,768 or CSV >1,000,000 bytes/incomplete body safe `400`; no raw request-line echo.
- **Gate:** public/deployed origin verification is **Gate 2**; local loopback synthetic checks need no founder gate.

### Step 1.3 — Local loopback load/smoke harness (optional)

```bash
python scripts/load_check.py
# optional larger local sanity run (still loopback synthetic only):
python scripts/load_check.py --concurrency 8 --rounds 10 --timeout 30
```

- **Evidence citation:** `scripts/load_check.py`, `tests/test_load_check.py`, `tests/test_pilot_integration_cli_load.py`; [ops-monitoring-runbook.md](ops-monitoring-runbook.md) section 12; A52/A55/A65 integration/contention evidence in AGENT-COMMS and matrix rows in [pilot-readiness-gate-evidence.md](agent-team/pilot-readiness-gate-evidence.md).
- **Expected:** exit `0`; JSON `ok:true`, `synthetic_data_only:true`, `pilot_only:true`, empty `error_classes`, 0 errors; default `--concurrency 4 --rounds 2` is **44 requests** (4 login; 8 each health/csv_export/csv_import/pilot_session/runway). Larger `8x10` historical run was 408 requests/0 errors. Harness creates its own disposable temp data/home; does not use your `ATLASIQ_DATA_DIR`/server; output contains no cookies/tokens/emails/site IDs/readings/temp paths/response bodies.
- **Failure action:** non-zero exit/`errors>0` → inspect `error_classes`, local Python, loopback port, server logs; single-process loopback only, not hosted capacity/TLS/multi-process proof.
- **Gate:** none for local synthetic loopback; does not clear any real deployment gate.

### Step 1.4 — Cloud/HTTPS Host + Origin policy component tests (local only)

```bash
PYTHONDONTWRITEBYTECODE=1 OPENAI_API_KEY='' OPENAI_MODEL='' \
  python -m unittest tests.test_cloud_server tests.test_pilot_only_gating -v
```

- **Evidence citation:** `corridor_lifeline/cloud_server.py` (`CloudConfig.local_development`, `load_config`, `CloudOriginHandler`, `run_cloud`), `corridor_lifeline/runtime_config.py`, `tests/test_cloud_server.py`, `tests/test_pilot_only_gating.py`; A82 route-inventory test `tests/test_pilot_openapi_route_inventory.py` and A85 gate pack record current OpenAPI/gating parity and real-host status (gate open).
- **Expected:** **29 tests OK** (A26 recorded 18 cloud + 11 gating tests; local A26 count); cloud HTTPS mode accepts only exact configured public `Host` and exact public `Origin` for POST/DELETE; loopback/localhost/unknown `Host` → generic `403 Host not allowed`; loopback Origin mutation → `403 Same-origin authorization required. Reload the page.`; local/demo behavior unchanged; `ATLASIQ_CLOUD_LOCAL_DEV` literal true/false default false, local-development only, never production.
- **Failure action:** any cloud HTTPS acceptance of loopback/unknown Host or loopback Origin is a release blocker; stop/escalate; never set `ATLASIQ_CLOUD_LOCAL_DEV=true` to work around production; never deploy/change DNS/secrets here.
- **Gate:** **Gate 2 (deployment/DNS/TLS/secrets)** for any real origin/host/deployment; no deployment performed.

## 2. Provision the pilot tenant, user and operator lifecycle

Use the same `ATLASIQ_DATA_DIR` as the running server. For a deployed server this provisioning runs only on the approved host under Gates 1/2; never copy `auth.sqlite3` or paste passwords.

### Step 2.1 — Create the synthetic tenant

```bash
python -m corridor_lifeline.pilot_admin --data-dir "$ATLASIQ_DATA_DIR" create-tenant --name "Synthetic Operator A"
```

- **Evidence citation:** `corridor_lifeline/pilot_admin.py` (`create-tenant`, `_auth`), `corridor_lifeline/tenant_auth.py` (`create_tenant`, `prepare_private_directory`), `scripts/ops_check.py`; [a43-account-lifecycle-ops.md](agent-team/a43-account-lifecycle-ops.md).
- **Expected:** exit `0`; JSON `{"tenant_id":"ten_<16 hex>","name":"Synthetic Operator A"}` (name non-empty, 160 chars or fewer). Record `tenant_id` in private onboarding notes without customer PII. DB files private under 0700 directory.
- **Failure action:** nonzero/`Not created:` → fix name length, data-dir path/permissions; never hand-create/edit SQLite; ensure same `--data-dir` as server.
- **Gate:** real tenant name/legal identity/data handling is **Gate 1 (buyer approval)** and **Gate 4 (retention/real-data policy)**; use synthetic name only now.

### Step 2.2 — Create the synthetic pilot user (hidden password prompt)

```bash
python -m corridor_lifeline.pilot_admin --data-dir "$ATLASIQ_DATA_DIR" create-user \
  --tenant-id "ten_<from step 2.1>" --email "synthetic-pilot@example.invalid" --role admin
```

- **Evidence citation:** `corridor_lifeline/pilot_admin.py` (`create-user`; `getpass.getpass` twice; `--role` `member`/`admin` default `member`), `corridor_lifeline/tenant_auth.py` (`create_user`, `_email`, `_password_valid`, PBKDF2-HMAC-SHA256), A64 credential-storage proof (salted hashes/no plaintext, 12–4096 char policy; low test iterations only), A43 lifecycle docs.
- **Expected:** hidden prompts `Pilot password (minimum 12 characters):` and `Repeat password:`; exit `0`; JSON `{"user_id":"usr_<16 hex>","tenant_id":"ten_...","email":"synthetic-pilot@example.invalid","role":"admin"}` (email lowercased). Password is 12+ chars / ≤4096 bytes, never in argv/env/logs/chat. `--role member` unless pilot truly needs `admin`; role is principal metadata and both roles use the same tenant-scoped `/api/pilot/*` routes.
- **Failure action:** exit `2`/`Not created:` → wrong tenant ID, invalid/duplicate email, short/mismatched password; run in a terminal, never feed hidden prompt via exposed argv/env; no user-deletion command exists.
- **Gate:** real user identity/consent/role is **Gate 1**; synthetic reserved-domain identity only now.

### Step 2.3 — Verify provisioning and audit records read-only

```bash
python scripts/ops_check.py --data-dir "$ATLASIQ_DATA_DIR" --limit 5
```

- **Evidence citation:** `scripts/ops_check.py` (`build_report`, SQLite `mode=ro`, no network/writes; `--limit` 1–200), `tests/test_ops_check.py`, `tests/test_pilot_ops_readiness_negative.py`, A59 ops/readiness evidence, [ops-monitoring-runbook.md](ops-monitoring-runbook.md) section 4.
- **Expected:** exit `0`; JSON `healthy:true`; `auth.sqlite3` integrity `ok`, `tenants_count>=1`, `users_count>=1`, recent auth audit includes `tenant_created` and `user_created`; safe env-flag labels only; actor emails redacted to 8-char SHA-256 `actor_ref`, detail JSON omitted. Missing files reported not created; unreadable existing DB exits 1.
- **Failure action:** exit `1`/`healthy:false`/missing DB → stop, preserve DB files/logs, follow runbook section 7; never create/migrate/edit DBs by hand or restore over live data.
- **Gate:** local read-only check needs none; sharing/restoring real data is **Gate 4 (retention/real-data)**.

### Step 2.4 — Operator account lifecycle operations (A43; CLI-only; hidden prompts)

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

- **Evidence citation:** `corridor_lifeline/pilot_admin.py` (`reset-password`/alias `change-password`, `disable-user`, `enable-user`), `corridor_lifeline/tenant_auth.py` (`reset_password`, `disable_user`, `enable_user`, session revocation/audit events), [a43-account-lifecycle-ops.md](agent-team/a43-account-lifecycle-ops.md), `tests/test_pilot_account_lifecycle_ops.py`, `tests/test_pilot_credential_storage.py`.
- **Expected:** reset prompts `New pilot password (minimum 12 characters):` + `Repeat new password:`, returns `{"status":"password_reset","user_id":"...","tenant_id":"...","email":"...","sessions_revoked":N}`; disable returns `{"status":"disabled",...,"already_disabled":bool,"sessions_revoked":N}`; enable returns `{"status":"enabled",...,"already_enabled":bool,"sessions_revoked":N}`. Reset/disable clear lockout counters and revoke all sessions for that user; disabled login returns generic `401 Invalid email or password` until re-enabled; enable restores existing password. Wrong tenant/email or cross-tenant target exits `2` with generic `Not changed: User not found` and changes nothing. Audit events `password_reset`/`user_disabled`/`user_enabled` contain bounded counts/flags only.
- **Failure action:** mismatched/weak password aborts exit 2 with no changes; cross-tenant generic error; never pass password in argv/env/logs; no HTTP admin route/frontend account-management screen/tenant/account deletion/closure/self-service reset/email/tenant-wide force-logout exists.
- **Gate:** real identity/account lifecycle decisions are **Gate 1** and **Gate 4**; local synthetic dry run only; frontend account UI is **Gate 5 (Codex frontend)**.

## 3. Sign in, verify session and CLI auth/session errors

### Step 3.1 — Fetch fresh JSON CSRF and log in through `/api/pilot/login`

```bash
CSRF="$(curl -sS "$BASE/api/pilot/csrf" | python3 -c 'import json,sys; print(json.load(sys.stdin)["csrf_token"])')"
test -n "$CSRF" || echo 'No CSRF token found; do not proceed'
python3 -c 'import getpass,json; print(json.dumps({"email":"synthetic-pilot@example.invalid","password":getpass.getpass("Pilot password: ")}))' \
  | curl -sS -i -c "$COOKIES" -X POST "$BASE/api/pilot/login" \
      -H "Origin: $ORIGIN" -H "X-AtlasIQ-Token: $CSRF" -H 'Content-Type: application/json' \
      --data-binary @-
# Legacy HTML fallback: /pilot meta atlasiq-token carries the same token.
```

- **Evidence citation:** `corridor_lifeline/mining_server.py` (`_handle_get` `/api/pilot/csrf`, `_handle_post` `/api/pilot/login`, `pilot_login`, `pilot_cookie`, login peer/account limits), `corridor_lifeline/tenant_auth.py` (`authenticate`, `_SESSION_TTL = 12*3600`, 5-failure/900s lockout), **A50** (JSON CSRF bootstrap feature `a2537ebb1c122ebe876c9953e45cbae36267907b` / DONE `09237a266202b29747ddb8e56106c189ff241411`; token alone is not auth, `/pilot` meta fallback remains), **A82** (route inventory 14 pilot ops/13 pilot paths, live auth/CSRF matrix; OpenAPI 15/16 unchanged), **A81** session-expiry/cookie proof (feature `de6a66bb29c8c1bca6dfa52135b49d33b3d482b0` / DONE `d627daef88e0658d4dd7be3ce83d953dbac8463b`; A86 flags upstream A81 line-range discrepancies, behavior/evidence retained), **A84** CLI auth-error proof (section 3.3).
- **Expected:** JSON CSRF `200 {"csrf_token":"<redacted>"}` public Host-validated/no cookie/no-store; login `200 {"status":"authenticated","principal":{...}}`; `Set-Cookie: atlasiq_pilot_session=<opaque>; HttpOnly; SameSite=Strict; Path=/; Max-Age=43200` (`Secure` only under HTTPS public origin). A50 token alone cannot access pilot data; all pilot mutations require valid Origin + CSRF (A82 matrix); cookie jar outside repo/private.
- **Failure action:** `403 Same-origin authorization required. Reload the page.` → refetch `/api/pilot/csrf` (or `/pilot` fallback), check Origin/Host; `401 Invalid email or password` → check synthetic credentials without >5 failures (900s lockout still generic); `429 Too many sign-in attempts; wait one minute` → stop/wait; `400/422` → JSON body/content type/size/Host issue. Shared `/api/login` is blocked `404` in pilot-only mode.
- **Gate:** deployed public HTTPS origin/credentials is **Gate 2**; synthetic loopback only here.

### Step 3.2 — Confirm session and namespace

```bash
curl -sS -b "$COOKIES" "$BASE/api/pilot/session"
```

- **Evidence citation:** `corridor_lifeline/mining_server.py` (`pilot_get` `/api/pilot/session`, `pilot_principal` → `TenantAuthStore.resolve_session`), `corridor_lifeline/tenant_auth.py` (`resolve_session`, exact 12h expiry, revoked/disabled checks, token hashing), **A81** session-expiry/cookie proof and **A86** review notes (see section 0.1); [pilot-api-wiring.md](pilot-api-wiring.md).
- **Expected:** `200 {"principal":{"user_id":"usr_...","tenant_id":"ten_...","email":"...","role":"..."}}`. Without cookie or with expired/revoked/disabled-user cookie returns `401 {"error":"Sign in with a pilot account to continue.",...}` with no data, no `Set-Cookie`, no stack/secret. Session expiry is server-clock comparison; no clock-rollback policy claimed.
- **Failure action:** `401` → re-login with fresh CSRF/cookie; never reuse cookie across bases; `404` means blocked/misconfigured route; never copy cookie into docs/chat/tickets.
- **Gate:** **Gate 2** for real public origin; none for local synthetic loopback.

### Step 3.3 — CLI auth/session error-path checks (A84; synthetic loopback)

```bash
CLI_DIR="$(mktemp -d)"   # outside repo; CLI refuses session paths inside repo
ATLASIQ_URL="$BASE" ATLASIQ_SESSION_FILE="$CLI_DIR/session.json" scripts/atlasiq login \
  --email synthetic-pilot@example.invalid --json
# Use --password-stdin for operator automation (never put password in argv/env/logs):
# printf '%s\n' '<synthetic-password>' | ATLASIQ_URL="$BASE" ... scripts/atlasiq login --email synthetic-pilot@example.invalid --password-stdin --json
ATLASIQ_URL="$BASE" ATLASIQ_SESSION_FILE="$CLI_DIR/session.json" scripts/atlasiq doctor --json
ATLASIQ_URL="$BASE" ATLASIQ_SESSION_FILE="$CLI_DIR/session.json" scripts/atlasiq sites --json
ATLASIQ_URL="$BASE" ATLASIQ_SESSION_FILE="$CLI_DIR/session.json" scripts/atlasiq logout --json
```

- **Evidence citation:** `scripts/atlasiq` (`EXIT_OK`–`EXIT_SERVER`, `emit_error`, `_csrf_token`, `cmd_login`, `_auth_headers`, session-file validation), `cli/SKILL.md`, **A62** CLI error paths (feature `8cbe181a57a92ca102c11ccc64f4b383b700f254` / DONE `0b58a0cc0dd449f83447159536cc1ab8e9c55fa1`), **A84** CLI auth/session error proof (feature `8c06df3accd13e4223ce05ef23ff8aacfe148cbf` / DONE `fe26cd7afda4ccf36cf759813f7711ad5b8f0d9a`; counts section 0.1: new 3 tests 1.835s OK, related 42 tests 17.105s OK, full 865 tests 139.778s OK skipped=10), **A85/A86** gate/review records.
- **Expected (A84/A62):** exit codes `0` ok, `1` local/runtime, `2` usage/local input, `3` unreachable, `4` auth/not signed in/expired/wrong credentials/forbidden, `5` rejected/not found (`400/404/409/422/429`), `6` server error/invalid response. `--json` errors are JSON on stderr with `error`/`exit_code` plus optional `status`/`errors`/`row_errors`/`request_id`, no Python traceback/password/cookie/session token/CSRF echo. Real TTL-expired session: protected command exits `4` generic `Sign in with a pilot account to continue.` (human `export` same generic); corrupt/structural/wrong-cookie/blank-token/different-server 0600 session files exit `4` generic `Not signed in (<reason>). Run: atlasiq login --email <email>` and do not echo file contents/secrets; closed-port `login --password-stdin` exits `3` generic `Cannot reach AtlasIQ server` and writes no session file. CLI JSON CSRF uses `/api/pilot/csrf` primary with `/pilot` HTML fallback (A50/A62/A84).
- **Failure action:** non-zero → read generic error/exit code; never scrape/print session file/cookie; remove `$CLI_DIR`; do not retry writes blindly. A84 limits: patched server test clock not real 12h wait; invalid-file matrix covers corrupt JSON/structural/server mismatch, not OS permission-denied read; local synthetic only, no hosted/TLS/pen-test proof.
- **Gate:** local synthetic loopback only; deployed URL/TLS/session-file sharing requires **Gate 2**; no real credentials.

## 4. Load synthetic data (CSV import, manual reading and pagination)

### Step 4.0 — Baseline coherent backup before any real customer reading

**STOP for real data until Gate 4 (retention/real-data/backup policy) is cleared and an approved encrypted offsite procedure exists.** The local synthetic command below is safe now; `pilot_backup` is unencrypted/local and does not lock/quiesce writers. Before the first real customer reading, write a coherent `pilot_backup` snapshot to the approved encrypted offsite destination and complete an isolated restore drill (Step 8.3).

```bash
BACKUP_BASELINE="/approved/private-storage/pilot-baseline-$(date -u +%Y%m%dT%H%M%SZ)"   # NEW path outside repo/disk
python -m corridor_lifeline.pilot_backup backup \
  --data-dir "$ATLASIQ_DATA_DIR" --backup-dir "$BACKUP_BASELINE"
```

- **Evidence citation:** `corridor_lifeline/pilot_backup.py` (`backup_pilot_data`, `restore_pilot_data`, `_read_manifest`, CLI `backup --data-dir --backup-dir`/`restore --backup-dir --target-dir`), `corridor_lifeline/sqlite_backup.py`, **A14/A42** backup basics, **A73** backup/restore integrity proof (feature `a47f49b80cef835bc5306e4ef2566f146627ef67` / DONE `7ef5fd1cfe2c25efa8030400a85e17dadf4c5c73`: new 2 tests 0.679s OK, focused 31 tests 1.309s OK, full 824 tests 125.674s OK; synthetic temp SQLite/loopback, no real restore; exact multi-tenant counts/isolation, corrupt/truncated manifest/snapshot generic rejection no partial target, no-clobber), [ops-monitoring-runbook.md](ops-monitoring-runbook.md) sections 5–6.
- **Expected:** exit `0`; JSON receipt has `backup_dir`, `manifest:"manifest.json"`, `created_at`, `encrypted:false`, `files` for required `auth.sqlite3`+`pilot.sqlite3` (+`mining.sqlite3` if present) with `sha256`,`size_bytes`,`integrity:"ok"`,`table_count`,`user_version`; destination new/refused if exists/symlink; 0600 files/0700 dir; manifest has no credentials/emails/readings/audit rows. Quiesce/suspend writers; helper does not lock service.
- **Failure action:** nonzero/`Pilot database operation failed`/existing target/missing required DB/tampered manifest or snapshot/symlink/partial output → stop, preserve source/logs, never overwrite live DB/delete WAL/shmm or upload unencrypted snapshots to unapproved storage; `SnapshotPublishedError` keeps verified published file — inspect before retry.
- **Gate:** **Gate 4 (retention decisions + real data/backup policy)** for real data/destination/encryption/keys/RPO-RTO/offsite restore; local synthetic only now; no real-data backup performed.

### Step 4.1 — Verify empty/unknown-data baseline before any reading

```bash
curl -sS -b "$COOKIES" "$BASE/api/pilot/sites"
curl -sS -b "$COOKIES" "$BASE/api/pilot/sites/synthetic-never-seen/runway"
curl -sS -b "$COOKIES" "$BASE/api/pilot/export.csv"
```

- **Evidence citation:** `corridor_lifeline/mining_server.py` (`pilot_get` `/api/pilot/sites`, `pilot_runway`, `/api/pilot/export.csv`), `corridor_lifeline/pilot_data.py` (`list_sites`, `latest_reading`, `export_readings`), **A82** route inventory (all pilot routes documented/auth/CSRF parity), **A87** options param proof (unknown site still generic 404 before options validation).
- **Expected:** fresh tenant `/api/pilot/sites` → `200 {"items":[],"count":0}`; unknown site runway → `404 {"error":"No ingested readings for this site","request_id":"..."}`; empty all-sites export → `404 {"error":"No ingested readings found for export","request_id":"..."}`. Unknown/no reading is explicit generic 404, never fake 0 or another tenant's value.
- **Failure action:** unexpected data in fresh tenant → verify `ATLASIQ_DATA_DIR`/tenant, stop before deleting; if unknown site returns numeric runway or foreign data → stop/preserve evidence/escalate tenant-isolation incident.
- **Gate:** local synthetic only; real tenant data is **Gate 1**.

### Step 4.2 — Add one manual synthetic reading

```bash
MEASURED_AT="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
curl -sS -i -b "$COOKIES" -X POST "$BASE/api/pilot/readings" \
  -H "Origin: $ORIGIN" -H "X-AtlasIQ-Token: $CSRF" -H 'Content-Type: application/json' \
  --data-binary "{\"site_id\":\"synthetic-site-a\",\"measured_at\":\"$MEASURED_AT\",\"tank_capacity_l\":500000,\"fuel_level_l\":185000,\"burn_lph\":4200,\"reserve_l\":50000}"
```

- **Evidence citation:** `corridor_lifeline/mining_server.py` (`pilot_add_reading`, `_handle_post` `/api/pilot/readings`), `corridor_lifeline/fuel_ingestion.py` (`validate_reading`, `runway`, `audit_record`), `corridor_lifeline/pilot_data.py` (`insert_readings`, `list_audit`), `tests/test_pilot_http.py`, `tests/test_backend_contract.py`; **A82** route inventory (documented POST `/api/pilot/readings` auth/CSRF parity); **A76** timezone/ordering evidence-only (aware timestamps normalized for comparison, naive rejected; no new prod change); **A68** options evidence.
- **Expected:** `201` with `reading`+`audit`; tenant/actor from session (`synthetic-pilot@example.invalid`/tenant), `source:"manual"`, `id` starts `rd_`; synthetic values `reading.runway.hours_to_reserve:32.14`, `hours_to_empty:44.05`, `already_below_reserve:false`. POST response `audit` is `audit_record` snapshot + `reading_id` and has **no `action` key**; persisted `GET /api/pilot/audit` row has `"action":"reading_manual"` and `entity_id` equal reading ID. `measured_at` aware ISO, not >5min ahead; validation rejects zero/negative burn, level>capacity, reserve>=capacity, formula/control characters in site ID.
- **Failure action:** `422 Reading validation failed` + `errors` → fix payload; `400` malformed/duplicate-key/non-object/wrong Content-Type/oversized (>32,768 bytes) → fix request; `401` re-login; `403` Host/Origin/CSRF; `503` storage unavailable; do not retry writes blindly. Manual acceptance timezone validation rejects naive/invalid; no invented value.
- **Gate:** local synthetic only; real reading data is **Gate 1** and **Gate 4 (retention/real-data)**.

### Step 4.3 — Import a synthetic CSV atomically; duplicate and concurrency semantics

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

- **Evidence citation:** `corridor_lifeline/fuel_ingestion.py` (`TEMPLATE_HEADER`, `parse_csv`, `validate_reading`, limits 500 original rows/1,000,000 bytes/4096 field), `corridor_lifeline/mining_server.py` (`pilot_import_csv`, `_handle_post` `/api/pilot/readings/import`), `corridor_lifeline/pilot_data.py` (`insert_csv_readings`, `reading_duplicate_identity`), **A82** route inventory (documented import auth/CSRF parity), **A49** duplicate re-import feature `28de5b88d82392fb21d896a9224068f87a5e2bef` / DONE `e3e88a04b33773f779d2043bde9623089d8d1fde`, **A65** concurrent CSV evidence (row 71/DONE `72643502a9dd539f0ccfd8cb65bc4c72c2f632df`), **A58** CSV limits evidence, **A84** CLI auth-error proof (for `scripts/atlasiq import` error output).
- **Expected:** first import `201 {"imported":1,"sites":["synthetic-site-b"],"readings":[...],"row_errors":[],"duplicates":[]}`. Exact duplicate row for same tenant (same site, UTC instant, values, normalized delivery fields) is skipped in the same `BEGIN IMMEDIATE` transaction as inserts: re-importing same CSV returns `201` with `imported:0`, `sites:[]`, `readings:[]`, `row_errors:[]`, and `duplicates:[{"row":N,"site_id":"synthetic-site-b","measured_at":"...","existing_reading_id":"rd_..."}]`; `csv_import_duplicates_skipped` audit summary appended. Rows with same timestamp but different values still import; same-file duplicate instant is a row error (`422`). Concurrent identical imports are serialized by `PilotStore` `RLock` + `BEGIN IMMEDIATE` (A49/A65 evidence), so no double count. Same file timestamp in past is stale when queried later; replace with current aware timestamp for fresh data.
- **Failure action:** `422 CSV contains row errors; no rows imported` + `row_errors` + `imported:0` → nothing stored (fix listed rows/delivery/future/field limits); `400` wrong Content-Type (must `text/csv`/`application/csv`)/invalid UTF-8/empty/>1,000,000 bytes/malformed request; `401/403/503` as above. CSV parser `csv.Error` returns generic 400; import atomic. Do not assume cross-upload identical semantics beyond exact duplicate identity.
- **Gate:** local synthetic CSV only; real customer CSV is **Gate 1** and **Gate 4 (retention/real-data)**.

### Step 4.4 — Verify sites and readings; pagination/filter boundaries (A83)

```bash
curl -sS -b "$COOKIES" "$BASE/api/pilot/sites"
curl -sS -b "$COOKIES" "$BASE/api/pilot/readings?site_id=synthetic-site-a&limit=50&offset=0"
curl -sS -b "$COOKIES" "$BASE/api/pilot/readings?site_id=synthetic-never-seen&limit=50&offset=0"
```

- **Evidence citation:** `corridor_lifeline/mining_server.py` (`pilot_get` `/api/pilot/readings`, `pilot_query_int`, `pilot_list_sites`, `pilot_list_readings`), `corridor_lifeline/pilot_data.py` (`list_sites`, `list_readings`, `MAX_LIST_LIMIT=500`, `MAX_LIST_OFFSET=100000`, UTC+`rowid` ordering), `tests/test_a45_pilot_pagination.py`, `tests/test_pilot_export_completeness.py`, **A83** pagination boundary proof (feature `b7235f090e06740bbcafabe8a5bdf85260d02b64` / DONE `9d3b19ca8a9ebf0bfc41e83eeb250e069f7d78b6`; 1 new test, focused 79 tests 46.729s OK, full 868 tests 145.252s OK; no production change).
- **Expected:** `/api/pilot/sites` lists only own-tenant sites (`reading_count`, `latest_measured_at`, `latest_imported_at`); `/api/pilot/readings` query supports `site_id`, `limit` default **100** min **1** max **500**, `offset` default **0** max **100000**; valid responses own-tenant only, newest by canonical UTC first (UTC+`rowid` tie-break); unknown/foreign site returns scoped `200 {"items":[],"count":0}`. Invalid query values return generic bounded 422/404 without raw query echo and leave readings/sites/audit/chains/DB bytes unchanged (A83). `/api/pilot/audit` separately uses limit default 200/1–500, offset 0–100000 and fixed latest 100 `auth_entries` (Step 6.1).
- **Failure action:** `401` re-login; invalid limit/offset → use documented integers (`limit=1..500`, `offset=0..100000`); missing readings → verify CSV was not rejected/tenant/site ID; foreign data or cross-tenant count → stop/escalate incident; do not query SQLite to bypass API. No cursor/keyset/total-count or extra filter beyond `site_id`/limit/offset; CLI `readings list` only exposes `--limit` (no `--offset`; use HTTP).
- **Gate:** local synthetic only; real data **Gate 1/Gate 4**.

### Step 4.5 — CLI + load-harness cross-check (A10/A20/A30; optional operator smoke)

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

- **Evidence citation:** `scripts/atlasiq` (`doctor`, `health`, `login` with `--email`/`--password-stdin`/`--json`, `logout`, `sites`, `runway`, `readings list`/`add`, `import`, `export`, `audit`; exit codes 0–6), `cli/SKILL.md`, `tests/test_atlasiq_cli.py`, `tests/test_pilot_integration_cli_load.py`, **A62** CLI error paths, **A78** CLI runway flags proof (feature `9b0ad318525d1b96804c8661cbf969f8f35b7648` / DONE `992c2259d48292f4148be4daa0583f21c7583844`; new 3 tests 2.961s OK, related 49 tests 19.953s OK, full 855 tests 135.679s OK skipped=10; no production/CLI change), **A84** CLI auth/session errors (new 3 tests 1.835s OK, related 42 tests 17.105s OK, full 865 tests 139.778s OK skipped=10; no production change), **A50/A82** JSON CSRF primary `/api/pilot/csrf` + `/pilot` fallback and OpenAPI route inventory.
- **Expected:** `doctor --json` server.reachable true, auth not signed in before login/authenticated after; `login --json` hidden prompt (or `--password-stdin` from stdin only), exit 0, `status:"authenticated"`, private 0600 session file outside repo, no cookie/token/password printed; `logout --json` exit 0, `server_revoked:true`, local session file removed; `health --json` liveness ok; `sites`/`readings list`/`audit` own-tenant JSON; `runway --json` has headline+options plus existing runway fields (see Step 5.1); `readings add --dry-run`/`import --dry-run` exit 0, no server write; real `import` reports imported/sites/duplicates/row_errors; `export --site ... -o ... --json` writes private CSV and returns filename/content_type/bytes/sha256/row_count. Valid CLI runway flags (A78): `--delivery-advance-hours`, `--safety-buffer-hours`, `--topup-litres`, `--target-runway-hours`, `--burn-reduction-pct`; all-five valid flags forward to query, `--json` includes `headline`+`options` with all five parsed floats, human output prints headline line 1 then details/options/data needed/cost note; invalid/out-of-bound/malformed values exit `5` generic static error with matching 422 structured log and no secret/sentinel/stack echo (A78).
- **Failure action:** use exit codes `0` ok, `1` local/runtime, `2` usage, `3` unreachable, `4` auth/not signed in/expired/wrong credentials, `5` rejected/not found (400/404/409/422/429), `6` server error/invalid response; JSON errors go to stderr with `error`, `exit_code`, optional `status`/`errors`/`row_errors`/`request_id`; no traceback/cookie/session token/password/CSRF echo. A84 specifically: TTL-expired session/invalid local session file exit `4` generic, unreachable login exit `3` generic and no session file; never print/copy `$CLI_DIR`; remove here.
- **Gate:** local synthetic loopback only; real data/deployed URL/TLS/session sharing requires **Gate 1/Gate 2**; no hosted capacity/TLS proof from load harness.

## 5. Verify runway/headline/options, stale/unknown and export

### Step 5.1 — Loaded site runway arithmetic, headline, options and A87 parameter boundaries

```bash
curl -sS -b "$COOKIES" "$BASE/api/pilot/sites/synthetic-site-a/runway"
# Example bounded option query (optional; defaults compute all options):
curl -sS -b "$COOKIES" "$BASE/api/pilot/sites/synthetic-site-a/runway?delivery_advance_hours=4&safety_buffer_hours=8&topup_litres=50000&target_runway_hours=60&burn_reduction_pct=25"
```

- **Evidence citation:** `corridor_lifeline/mining_server.py` (`pilot_runway`, `_handle_get` `/api/pilot/sites/{site_id}/runway`, `pilot_options.parse_options_query` 422 before service), `corridor_lifeline/fuel_ingestion.py` (`runway`), `corridor_lifeline/pilot_options.py` (`build_runway_options`, `PARAMETER_BOUNDS`, `parse_options_query`, `COST_FEASIBILITY_NOTE`), `corridor_lifeline/pilot_data.py` (`latest_reading`, 24h stale/+5min future policy), `docs/api/pilot-openapi.json` (A77 feature `26c35ccd17e97bb644d9fdac799e7e8d0d6f5daf` / DONE `35627a3cff8a074383f6cbee56329fa5dea3515d`: 2 tests 1.097s OK, focused 53 tests 16.104s OK, full 855 tests 138.504s OK; OpenAPI unchanged 15 paths/16 ops, no drift/no prod change), **A82** route inventory (14 pilot ops/13 paths; documented runway auth/CSRF parity), **A87** options HTTP boundaries (feature `eff0bd7864f2e35ffb613ddd63ce3f6441b3c8d1` / DONE `7758f21c7f2eb069283c213b9b94f4489e34798b`: 3 tests 1.653s OK, focused 29 tests 7.744s OK, full 864 tests 141.978s OK; no production change), **A68** feature `cb6cb6fe175fda4bead90055f55af627e0f7e401` / DONE `050c9f87246559238e67d71f8991b5f8d189e7fe`, **A75** invariants (6 tests 0.018s OK, focused 26 tests 2.895s OK, full 850 tests 142.864s OK; pure-function tested grids only), **A76** evidence-only timestamp ordering.
- **Expected (200, current backend):** fields `site_id`, `tenant_id`, `reading_id`, `measured_at`, `imported_at`, `measured_by`, `source`, `stale`, `future_clock_skew`, `as_of`, `runway`, plus A68 `headline` and `options` (deterministic: do nothing; bring delivery forward with latest safe arrival; capacity-checked emergency/top-up; burn reduction curtailment framing; combined delivery+burn where composable; each with assumptions/data still needed and cost/feasibility note `cost/feasibility not modelled — operator to confirm`; unconfirmed deliveries conditional; top-up beyond headroom `capacity_exceeded`; zero/negative burn returns unknown headline/no numeric options; no supplier names/prices/costs/lead times/feasibility invented). Synthetic 185000 L/4200 lph/50000 reserve gives `runway.hours_to_reserve:32.14`, `hours_to_empty:44.05`, `already_below_reserve:false`; fresh current reading `stale:false`, `future_clock_skew:false`. Options query bounds (A87/A68): `delivery_advance_hours` 0–720 (default 12), `safety_buffer_hours` 0–168 (default 6), `topup_litres` 1–10000000 (omitted = target sizing), `target_runway_hours` 1–8760 (default 48), `burn_reduction_pct` 1–90 (default 20), only unsigned ASCII decimal; valid decimal min/max including topup 315000 exact tank headroom returns 200 with echoed parsed params, headline/5 options. Invalid families (~150 A87 cases: negative/zero/out-of-range/huge/NaN/inf/non-numeric/duplicate/blank/signed/unicode/secret) return static generic 422 `{error, request_id}` envelope, bounded body, matching request ID, no Set-Cookie/stack/path/sqlite/secret echo, exactly one safe 4-field structured log, no reading/audit/session side effects.
- **Failure action:** `404 No ingested readings for this site` → unknown/foreign/no reading; import first; do not fabricate. `422` options param → use bounded unsigned decimal; generic message should name the parameter/bounds without echoing raw input; `401` re-login, `403` Host/Origin/CSRF, `503` storage failure. A68 cost/supplier/lead-time/price/feasibility not modelled — operator confirms; options are arithmetic decision-support, not prediction/instruction; if headline/options/runway assumptions missing, stale presented as fresh, or param error returns non-generic/secret data → stop/escalate data-integrity/security issue.
- **Gate:** local synthetic only; real operational decisions/data **Gate 1** and **Gate 3 (pricing/commercial)** no price/feasibility claim; deployed origin **Gate 2**.

### Step 5.2 — Unknown, stale, future-skew and cross-tenant checks

```bash
curl -sS -b "$COOKIES" "$BASE/api/pilot/sites/synthetic-never-seen/runway"
curl -sS -b "$COOKIES" "$BASE/api/pilot/sites/synthetic-site-b/runway"
```

- **Evidence citation:** `corridor_lifeline/mining_server.py` (`pilot_runway`, `pilot_get_reading`, `pilot_list_readings`), `corridor_lifeline/pilot_data.py` (`latest_reading`, `utc_instant`, `MAX_OBSERVATION_CLOCK_SKEW_SECONDS=300`), `corridor_lifeline/tenant_auth.py` (`require_tenant`), **A66** runway boundary evidence (row 72/DONE `8c3e2fb810ca845e7115373720a7617609e6fb51`; focused 130 tests 50.098s OK, full 818 tests 136.824s OK), **A76** timezone/ordering evidence (DONE `24219fe10e0280a57397d6037a333d9dba37ff38`; focused 145 tests 41.346s OK, full 855 tests 136.073s OK), **A87** invalid option query behavior (422 before service/no data side effects; unauthenticated 401 precedes validation), **A81** session/auth isolation proof (row 87/DONE `d627daef88e0658d4dd7be3ce83d953dbac8463b`; A86 flags upstream line-range discrepancies).
- **Expected:** unknown/no non-future reading site → generic `404 {"error":"No ingested readings for this site"}`; old latest reading → `200` with `stale:true` and its `measured_at`/`reading_id`; fresh reading → `stale:false`; readings >5min future rejected (`422` manual/CSV); within +5min acceptance skew ahead-of-server-clock flagged `future_clock_skew:true` and `stale:true` (not silently fresh); >24h old flagged stale; foreign/tenant IDs return same 404/no data as unknown; same site ID across two tenants returns each tenant's own reading/hours/headline/options only. Cross-tenant isolation/no foreign oracle is covered in A68/A81/A87 and prior tests.
- **Failure action:** any numeric runway/headline/options for unknown site, or any foreign data/leak → stop, preserve request/response evidence without cookies/passwords, escalate security/data-integrity incident to founder; do not continue onboarding.
- **Gate:** local synthetic none; real tenant isolation/data review is **Gate 4/Gate 1**; not a hosted proof.

### Step 5.3 — Export CSV (one-site and all-sites), formula defence and audit side effect

```bash
EXPORT_FILE="$(mktemp)"
curl -sS -b "$COOKIES" -D - -o "$EXPORT_FILE" "$BASE/api/pilot/sites/synthetic-site-a/export.csv"
head -n 2 "$EXPORT_FILE"
curl -sS -b "$COOKIES" -D - -o "$EXPORT_FILE" "$BASE/api/pilot/export.csv"
```

- **Evidence citation:** `corridor_lifeline/mining_server.py` (`pilot_export`, `pilot_get` `/api/pilot/sites/{site_id}/export.csv` and `/api/pilot/export.csv`), `corridor_lifeline/fuel_ingestion.py` (`export_csv`, `TEMPLATE_HEADER`, `_spreadsheet_safe` A24), `corridor_lifeline/pilot_data.py` (`export_readings`, `add_audit`), **A55** export completeness (3 tests 1.738s OK; full 794 tests 140.723s OK on A55 tree; default page caps documented: readings 100/audit 200, max 500/offset 100000, auth_entries fixed 100), **A83** pagination boundary proof (pagination/filter queries no side effects; valid boundaries), **A84** CLI export auth error (expired/invalid session export exits 4 generic), **A82** route inventory (documented export GET auth/CSRF posture; GET requires valid session/Host, no Origin/CSRF on GET per existing contract).
- **Expected:** `200`, `Content-Type: text/csv; charset=utf-8`, `Content-Disposition: attachment; filename="atlasiq-synthetic-site-a-readings.csv"` (single site) / `atlasiq-all-sites-readings.csv` (all sites); template header and only authenticated tenant readings; export appends `data_export` (site) or `data_export_all` (all sites) audit event. A24 `_spreadsheet_safe` prefixes dangerous formula cells (`= + - @`, tab/CR/LF) with `'`, skipping leading Unicode whitespace/control/format prefixes before checking, preserving legitimate values/roundtrip; defense-in-depth only (actual spreadsheet execution unverified). Unknown/no-reading site or empty all-sites → `404 No ingested readings found for export`. All rows exported (no pagination/cursor on export; subject to quotas/rate limit); A49 exact duplicate re-import semantics still apply to imported CSV, not to export. Export is not read-only.
- **Failure action:** `404` no readings; `401` re-login; `503` storage failure; if formula-prefixed cell unneutralized/corrupt value/cross-tenant rows → stop/escalate data-integrity/security incident; treat exports as confidential (actor email/readings/audit metadata), do not commit/chat, remove temp copies per approved retention (Gate 4); no export copy deletion/expiry tool currently exists.
- **Gate:** exporting real customer data is **Gate 1** and **Gate 4 (retention/real-data)**; local synthetic only now.

## 6. Review audit trail and local integrity

### Step 6.1 — Tenant-scoped audit API (items + fixed auth entries; A83 pagination boundaries)

```bash
curl -sS -b "$COOKIES" "$BASE/api/pilot/audit"
curl -sS -b "$COOKIES" "$BASE/api/pilot/audit?limit=20&offset=0"
```

- **Evidence citation:** `corridor_lifeline/mining_server.py` (`pilot_get` `/api/pilot/audit`, `pilot_audit`, `pilot_query_int`), `corridor_lifeline/pilot_data.py` (`list_audit`, `verify_audit_chain`, `MAX_LIST_LIMIT=500`, `MAX_LIST_OFFSET=100000`), `corridor_lifeline/tenant_auth.py` (`audit_for_tenant(tenant_id, 100)`, lifecycle/auth audit events), `tests/test_a45_pilot_pagination.py`, `tests/test_pilot_account_lifecycle_ops.py`, `tests/test_csv_reimport_idempotency.py`, **A83** (pagination/filter boundary proof; 1 test, focused 79 tests 46.729s OK, full 868 tests 145.252s OK), **A65/A49** (duplicate summary actions), **A81/A86** (session/auth/audit behavior and review caveat).
- **Expected:** `200 {"items":[own-tenant pilot audit newest first],"auth_entries":[own-tenant auth audit newest first]}`; `/api/pilot/audit` `limit` default **200** min **1** max **500**, `offset` default **0** max **100000**, generic bounded 422 error without raw echo on invalid values; `auth_entries` **fixed latest 100** and not paginated (A45/A83). Product actions include `reading_manual`, `reading_csv_import`, `csv_import_duplicates_skipped`, `data_export`, `data_export_all`, `data_deletion`; auth events include `tenant_created`, `user_created`, `login_succeeded`, `login_failed`, `login_locked`, `session_revoked`, `password_reset`, `user_disabled`, `user_enabled`, `tenant_access_denied`. Audit rows never contain passwords/raw tokens; actor/detail may contain email PII/reading snapshots (confidential). Local SHA-256 hash chains (`verify_audit_chain`) are local tamper-evidence only, not external WORM/log shipping; no exposed CLI/HTTP chain-verify endpoint. `scripts/atlasiq audit --json` currently has **no limit/offset flags** (uses default); use HTTP for explicit pagination.
- **Failure action:** `401` re-login; invalid limit/offset → use allowed ranges; missing/foreign audit actions or leak → stop/escalate; do not paste emails/readings/tokens/full audit JSON into chat/tickets/commits; use Step 6.2 redacted check for sharing.
- **Gate:** local synthetic none; real audit/PII review is **Gate 1/Gate 4**; restrict access to authorised operator/founder.

### Step 6.2 — Read-only local integrity/count check for support evidence

```bash
python scripts/ops_check.py --data-dir "$ATLASIQ_DATA_DIR" --limit 20
```

- **Evidence citation:** `scripts/ops_check.py` (`build_report`, `mode=ro`, no network/writes; `--limit` 1–200), `tests/test_ops_check.py`, `tests/test_pilot_ops_readiness_negative.py`, **A59** ops/readiness negative proof (feature `5a69a1afbfa5f4342d0c9c8f3be09d49cb4d22f8` / DONE `922dc9eda2a721314a29468bc484564b4baaf2c3` + count correction `54df626c2d6f9674c4ed8d8cd3a463593a4b5179`; focused 59 tests 22.948s OK, full 808 tests 164.546s OK), [ops-monitoring-runbook.md](ops-monitoring-runbook.md) section 4.
- **Expected:** exit `0`, `healthy:true`, integrity `ok` for existing `auth.sqlite3`, `pilot.sqlite3`, `mining.sqlite3`; counts match onboarding (tenants/users/sessions/readings/audit); recent audit redacts `actor_ref` 8-char SHA-256, omits detail JSON; flags are caller-shell labels not live process inspection; corrupt existing DB exits 1/generic unreadable with no secrets/paths beyond operator `data_dir`; missing files reported not created.
- **Failure action:** exit `1`/unhealthy → stop writes, preserve DB copies/logs, follow runbook section 7, escalate founder; do not run SQLite surgery/restore over live data; if DBs missing, verify `ATLASIQ_DATA_DIR` matches server and server started; do not create manually.
- **Gate:** local read-only synthetic none; sharing/restoring real data **Gate 4**; ops_check is review aid, not monitoring.

## 7. Support, incident first response and escalation

### Step 7.1 — Confirm founder-approved support/escalation contact before onboarding

- **Evidence citation:** [ops-monitoring-runbook.md](ops-monitoring-runbook.md) section 10, [founder-gates.md](agent-team/founder-gates.md) (G13), [pilot-readiness-gate-evidence.md](agent-team/pilot-readiness-gate-evidence.md) section 4; no command/route invented.
- **Expected:** for any real pilot, named founder-approved support contact, escalation path and response expectation recorded; alerting status acknowledged honestly (no uptime/error/cost alerts, status page, error tracker or application access log configured yet; Render platform notices/manual checks baseline).
- **Failure action:** contact/escalation record missing or placeholder → stop before real onboarding, continue synthetic dry run only, ask founder to fill it; do not contact buyer or create external account/service/signup.
- **Gate:** support contact/escalation/monitoring is **Gate 2/other open founder gates** (G13/G10); no external action performed.

### Step 7.2 — First-response evidence collection, redaction and triage

```bash
curl -sS -o /dev/null -w 'health=%{http_code}\n' "$BASE/api/health"
curl -sS -o /dev/null -w 'ready=%{http_code}\n' "$BASE/api/ready"
curl -sS -o /dev/null -w 'session=%{http_code}\n' -b "$COOKIES" "$BASE/api/pilot/session"
python scripts/ops_check.py --data-dir "$ATLASIQ_DATA_DIR" --limit 20
```

- **Evidence citation:** `corridor_lifeline/mining_server.py` (`_handle_get` `/api/health`, `/api/ready`, `/api/pilot/session`; `readiness_status`, `security_headers`, `log_structured_error`, `route_for_log`, `send_error`, `read_body`/`BodyReadTimeout`), `scripts/ops_check.py`, [ops-monitoring-runbook.md](ops-monitoring-runbook.md) sections 1, 2, 7, 8, 10, 12, [pilot-incident-rollback-drill.md](agent-team/pilot-incident-rollback-drill.md) (A47 runbook/tabletop only), **A61** HTTP error/header contract (4 tests 2.118s OK; focused 59 tests 29.651s OK; full 805 tests 127.206s OK), **A70** JSON request-guard proof (new 3 tests 1.639s OK; related 131 tests 70.475s OK; full 844 tests 132.393s OK skipped=10), **A82** route inventory (documented ops count/auth-CSRF matrix/undocumented generic 404).
- **Expected normal:** health 200 liveness only; ready 200 `status:"ready"`/expected mode/checks; session 200 with valid cookie (401 → re-login); ops_check exit 0/healthy. Error responses carry `X-Request-ID` and JSON `request_id`; structured stderr lines exactly `request_id`, `route`, `status`, `error_class`; `route_for_log` strips query/fragment and uses fixed templates/placeholders, never raw site/reading IDs, query strings, cookies/tokens/emails/passwords/stack traces; protocol/oversized errors fixed generic JSON (`400`, `408` total read deadline then close). Capture incident facts by AWST time, route template, status, request_id/error_class; never paste secrets/raw data/DB files. Health is liveness only; `/api/ready` is read-only store readiness, not workers/source freshness/disk/alerts/deployed revision; `/api/v1/health/ready` 404 in pilot-only.
- **Failure action:** follow runbook section 7: fix startup/config errors fail-closed (exit 2) without printing secret values; `/api/ready` 503 → closing/missing-unreadable table/wrong data dir, preserve files/logs, never hand-create schemas; slow/oversized 408/400 → simplify/complete request, don't raise timeouts/limits without review; SQLite 503 lock → one process per data dir/one cloud owner, never delete WAL/SHM/DBs; corruption → stop, preserve, use approved restore only under Gate 4; disk full → no manual live DB deletion, founder approval; expected pilot-only 404s (`/office/`, `/api/v1/*`, `/api/mining/*`, shared `/api/login`, replay) are intended not outage; TLS/domain failures → provider origin only until founder fixes; data-loss/security suspicion → stop/preserve/escalate founder, no hidden retries/direct SQLite edits.
- **Gate:** deployment/Render/restart/config change **Gate 2**; restore/backup destination/encryption **Gate 4**; support/alerting contact **other open founder gate (G13/G10)**; none performed by this step.

## 8. Rollback, restart and backup/restore

### Step 8.1 — Stop/restart local dry-run server gracefully (A14)

- **Evidence citation:** `corridor_lifeline/mining_server.py` (`main`, `run_local_service`, `GracefulHTTPServer`, `MiningService.close`, `closing`, `readiness_status`), `corridor_lifeline/cloud_server.py` (`run_cloud` sets `closing`), [ops-monitoring-runbook.md](ops-monitoring-runbook.md) sections 8–9, 11, **A71** rehearsal docs (`1eab018a9decb90fc2312064934c75584f44ffb5` / DONE `308bbc7b8f66b7cb58e67c4c962d6bce665f28ea`) and **A85** gate pack.
- **Expected:** send `Ctrl+C` or `SIGTERM <local synthetic pid>`; server drains in-flight requests, closes idempotently, exits `0`; while closing `/api/ready` may return 503 not_ready; restart with Step 1.1 same `ATLASIQ_DATA_DIR`/port. Pilot sessions persist in `auth.sqlite3` across same-data restart; CSRF token may rotate — refetch `/api/pilot/csrf` (or `/pilot` meta fallback) before POST/DELETE; verify health/ready/session/pilot-only gating after restart. Only one HTTP process per data dir (`cloud_lock` for cloud).
- **Failure action:** port in use/duplicate owner → stop old process; do not start second server on same data dir; nonzero/stuck/ready 503 → inspect storage/config/logs (runbook section 7), fix permissions/disk/missing tables, preserve evidence; forced kill only after normal drain fails on synthetic/local and never against live customer write without founder approval.
- **Gate:** none for loopback synthetic; cloud/Render restart or SIGTERM production is **Gate 2**.

### Step 8.2 — Deployed/Render rollback if a deployment is ever approved (A14/A26)

- **Evidence citation:** [ops-monitoring-runbook.md](ops-monitoring-runbook.md) section 9, [pilot-deployment-checklist.md](pilot-deployment-checklist.md), [pilot-incident-rollback-drill.md](agent-team/pilot-incident-rollback-drill.md), `corridor_lifeline/cloud_server.py` (`CloudOriginHandler` A26), **A82** route inventory/gating parity, **A85** gate pack.
- **Command/route:** **Gate 2 (deployment/DNS/TLS/secrets) — do not execute in onboarding dry run.** Use Render approved rollback/redeploy to last reviewed good revision; then verify `/api/health`, `/api/ready` (`status:"ready"`, `mode:"pilot"` in pilot-only), pilot login/session, blocked legacy 404s; cloud HTTPS exact Host/Origin; `ATLASIQ_CLOUD_LOCAL_DEV=false` production default never true.
- **Expected:** approved revision serving with `ATLASIQ_PILOT_ONLY=true` literal, `ATLASIQ_CLOUD_AUTO_AI=false` unless separately approved, exact HTTPS public origin/token in secret manager, one instance/data-dir owner, `ATLASIQ_CLOUD_LOCAL_DEV=false`, compatible tested coherent backup per Gate 4; config fails closed before listener on bad flags/origin/token/data-dir traversal; graceful shutdown `/api/ready` not_ready; automatic deploys off.
- **Failure action:** blocked route returning 200/401/403 instead of 404, ready 503 outside shutdown/storage, cloud accepting loopback/unknown Host or Origin, crash loop, missing persistent data, uncertain env/secret state → stop, no onboarding, rollback/redeploy only with founder approval, record incident. Pre-A6 rollback hazard: before `882beb4` ignores `ATLASIQ_PILOT_ONLY`, exposes legacy surfaces; do not roll back before A6 for real-data pilot without proxy block/data removal and founder approval. `ATLASIQ_PILOT_ONLY=true` does not stop collectors/Chief/workflow scheduler; keep `ATLASIQ_CLOUD_AUTO_AI=false` unless approved.
- **Gate:** **Gate 2 (deployment/DNS/TLS/secrets)** and **Gate 4 (backup/retention/real data)**; no deployment/DNS/remote action performed.

### Step 8.3 — Coherent pilot backup/restore with `pilot_backup` (A14/A73)

```bash
# Backup coherent pilot set into NEW directory outside repo/live disk (requires auth.sqlite3 + pilot.sqlite3; includes mining.sqlite3 if present):
BACKUP_DIR="/approved/private-storage/pilot-backup-$(date -u +%Y%m%dT%H%M%SZ)"
python -m corridor_lifeline.pilot_backup backup \
  --data-dir "$ATLASIQ_DATA_DIR" --backup-dir "$BACKUP_DIR"
# Restore into NEW isolated target; verifies manifest hashes/integrity before creating target:
RESTORE_TARGET="/isolated/restore-check-$(date -u +%Y%m%dT%H%M%SZ)"
python -m corridor_lifeline.pilot_backup restore \
  --backup-dir "$BACKUP_DIR" --target-dir "$RESTORE_TARGET"
```

- **Evidence citation:** `corridor_lifeline/pilot_backup.py` (`backup_pilot_data`, `restore_pilot_data`, `_read_manifest`, CLI `backup --data-dir --backup-dir`/`restore --backup-dir --target-dir`), `corridor_lifeline/sqlite_backup.py`, `tests/test_a14_pilot_backup.py`, `tests/test_pilot_backup_negative.py`, `tests/test_sqlite_backup.py`, `tests/test_pilot_backup_restore_integrity.py`, **A73** backup/restore integrity proof (feature `a47f49b80cef835bc5306e4ef2566f146627ef67` / DONE `7ef5fd1cfe2c25efa8030400a85e17dadf4c5c73`; new 2 tests 0.679s OK, focused 31 tests 1.309s OK, full 824 tests 125.674s OK; synthetic temp SQLite/loopback; exact multi-tenant counts/isolation, corrupt/truncated snapshot/manifest generic rejection with no target, no-clobber), [ops-monitoring-runbook.md](ops-monitoring-runbook.md) sections 5–6, [pilot-retention-export-deletion-checklist.md](agent-team/pilot-retention-export-deletion-checklist.md).
- **Expected backup:** exit `0`; receipt `backup_dir`, `manifest:"manifest.json"`, `created_at`, `encrypted:false`, `files` for required `auth.sqlite3`+`pilot.sqlite3` (+`mining.sqlite3` if present) with `sha256`, `size_bytes`, `integrity:"ok"`, `table_count`, `user_version`; new target only/no symlink; private modes 0600/0700; manifest format/hashes/schema no credentials/emails/readings/audit rows; quiesce/suspend writers (helper does not lock service); required DBs regular files; partial output cleanup except `SnapshotPublishedError` keeps verified published file and exits nonzero. Not encrypted/local only; approved encryption/offsite/key custody/retention/RPO/RTO **Gate 4**.
- **Expected restore/drill:** exit `0`; target receipt `target_dir`, `manifest`, `created_at`, `encrypted:false`, restored file hashes/integrity/schema counts matching manifest; restore verifies every manifest hash/integrity/table_count/user_version before creating target; refuses existing/symlink/tampered/missing required DB/unexpected name/no overwrite; corrupt/truncated snapshot/manifest CLI nonzero, empty stdout, generic `Pilot database operation failed`, no Traceback/File"/sqlite3/secret, no target dir; API raises `BackupError`/`sqlite3.DatabaseError` no stack/secret/no target; live+backup hashes unchanged. Drill: start app against `RESTORE_TARGET` loopback (`ATLASIQ_PILOT_ONLY=true`, blank credentials, synthetic only), verify health 200, ready 200 expected mode/checks, pilot login/session, sites/readings/runway/export/audit match expected data, tenant-isolated restored logins, `scripts/ops_check.py --data-dir "$RESTORE_TARGET"` healthy; keep restored target isolated and clean per approved cleanup.
- **Failure action:** nonzero/`Pilot database operation failed`/existing target/missing required DB/tampered manifest/hash/integrity/schema mismatch/partial target → stop, preserve source/logs, never overwrite live DB/delete WAL/SHM/merge by hand/upload unencrypted snapshot to unapproved storage; `SnapshotPublishedError` inspect published file before retry. No encrypted cloud backup/key-managed offsite/retention schedule/rehearsed cloud restore exists; local synthetic drill not production recovery proof; state cloud pilot data not verified backed up until approved procedure exists.
- **Gate:** **Gate 4 (retention decisions/real data/backup policy)** for real data/destination/encryption/keys/RPO-RTO/restore cutover; **Gate 2** for cloud stop/cutover; no real-data backup/restore or offsite/cloud action performed.

### Step 8.4 — Secondary single-file `mining_admin` helper (local demo/single DB only; not complete pilot backup)

```bash
# Backup ONE SQLite file to NEW path outside repo/disk (repeat separately only if explicitly approved):
python -m corridor_lifeline.mining_admin backup \
  --database "$ATLASIQ_DATA_DIR/pilot.sqlite3" --file "/approved/encrypted-volume/pilot-backup.sqlite3"
# Restore into NEW isolated target, never over live database:
python -m corridor_lifeline.mining_admin restore \
  --database "/isolated/restore-check.sqlite3" --file "/approved/encrypted-volume/pilot-backup.sqlite3"
```

- **Evidence citation:** `corridor_lifeline/mining_admin.py` (`backup`, `restore`, `copy_database`, SQLite backup API, `PRAGMA integrity_check`, refuses existing/symlink target, reports SHA-256 and `encrypted:false`), [ops-monitoring-runbook.md](ops-monitoring-runbook.md) sections 5–6; **A73** backup integrity limits (single-file helper is not coherent set; A73 proves `pilot_backup`, not a real restore).
- **Expected:** backup/restore exit `0` as applicable; JSON path, SHA-256, `integrity:"ok"`, `encrypted:false`; destination must not already exist; single file only, no set manifest; restore verification checks isolated copy health/ready/session/sites/readings/runway/export/audit/DB integrity.
- **Failure action:** nonzero/destination exists/integrity failure → stop, preserve source/logs, never overwrite live DB/delete WAL/SHM/invent backup; no encrypted/offsite/cloud restore rehearsal exists.
- **Gate:** **Gate 4 (backup/retention/real data)** and **Gate 2** for cloud stop/cutover; no real-data execution authorised.

## 9. Offboarding export, deletion and logout

### Step 9.1 — Export approved tenant data before deletion/offboarding

```bash
EXPORT_FILE="$(mktemp)"
curl -sS -b "$COOKIES" -D - -o "$EXPORT_FILE" "$BASE/api/pilot/export.csv"
```

- **Evidence citation:** `corridor_lifeline/mining_server.py` (`pilot_export` `/api/pilot/export.csv` and `/api/pilot/sites/{site_id}/export.csv`), `corridor_lifeline/fuel_ingestion.py` (`export_csv`), `corridor_lifeline/pilot_data.py` (`export_readings`, `add_audit`), **A55** export completeness evidence (all rows via export; JSON pagination caps separate), **A83** pagination boundary proof (JSON list/audit pagination does not mutate data), **A84** CLI auth error proof (expired/invalid CLI export exits 4 generic).
- **Expected:** `200 text/csv` template header and own-tenant readings; filename `atlasiq-all-sites-readings.csv` (single-site `atlasiq-<safe-site>-readings.csv`); appends `data_export_all` (or `data_export`); hand protected file only to approved recipient; do not commit/paste; keep secure/remove per approved retention.
- **Failure action:** `404` no readings; `401` re-login; `503` storage failure; export not a substitute for verified backup; if foreign data/formula issue → stop/escalate; no export expiration/deletion path exists.
- **Gate:** **Gate 1** and **Gate 4 (retention/real data)** for real offboarding/portability; local synthetic only now.

### Step 9.2 — Delete one site's readings with exact confirmation (only deletion route)

```bash
SITE_ID="synthetic-site-a"
curl -sS -i -b "$COOKIES" -X DELETE "$BASE/api/pilot/sites/$SITE_ID/readings" \
  -H "Origin: $ORIGIN" -H "X-AtlasIQ-Token: $CSRF" -H 'Content-Type: application/json' \
  --data-binary "{\"confirm\":\"$SITE_ID\"}"
```

- **Evidence citation:** `corridor_lifeline/mining_server.py` (`do_DELETE`, `pilot_delete_site_readings`, `_handle_get`), `corridor_lifeline/pilot_data.py` (`delete_site_readings` transaction + `data_deletion` audit), `tests/test_pilot_http.py`, `tests/test_backend_contract.py`, `tests/test_pilot_readings_deletion_proof.py` (**A72** feature `dc45b06c782bdbb0ac55fee4c0365dd712bbf3d3` / DONE `791397a3df4bca5541dd79b196f3b4eb0ed7895e`: 1 new secret-safety test; focused 99 tests 57.565s OK; full 822 tests 126.353s OK; exact response/audit/DB no session/CSRF/password/pbkdf2, no production change), **A82** route inventory (documented DELETE auth/CSRF parity, undocumented mutations 404), [pilot-api-wiring.md](pilot-api-wiring.md).
- **Expected:** valid session+Host/Origin/CSRF+exact JSON string confirmation matching URL site id → `200 {"status":"deleted","site_id":"<site_id>","deleted_count":N}`; delete and `data_deletion` audit insert one immediate transaction; detail `site_id`/`deleted_count`/`deleted_at`; site readings disappear from lists/sites/runway/export; repeat delete `404`; prior reading audit snapshots remain in `GET /api/pilot/audit` (not erased).
- **Failure action:** missing/mismatched/non-string confirmation/bodyless → `422 Deletion confirmation required` and nothing deleted; malformed/duplicate-key/non-object/wrong content type/oversized JSON → `400` nothing deleted; wrong/missing Host/Origin/CSRF → 403; missing/invalid session/shared cookie → 401; nonexistent/foreign/already-deleted → indistinguishable `404 No ingested readings for this site` no side effect; storage/audit failure → 503 transaction rollback. No bulk/site-all/tenant/user/account deletion or auth/session-record erasure route, no guided UI delete control; CSV exports/DB backups already taken remain outside route; prior audit snapshots require separate approved redaction decision.
- **Gate:** if retained copy needed, take approved **Gate 4** `pilot_backup` snapshot before deletion; real offboarding/erasure/retention/redaction/legal review is **Gate 1/Gate 4**; local synthetic only unless approved.

### Step 9.3 — Sign out, clean up and close offboarding record

```bash
curl -sS -i -b "$COOKIES" -X POST "$BASE/api/pilot/logout" \
  -H "Origin: $ORIGIN" -H "X-AtlasIQ-Token: $CSRF" -H 'Content-Type: application/json' \
  --data-binary '{}'
curl -sS -o /dev/null -w 'after_logout_session=%{http_code}\n' -b "$COOKIES" "$BASE/api/pilot/session"
rm -f "$COOKIES" "$EXPORT_FILE"
```

- **Evidence citation:** `corridor_lifeline/mining_server.py` (`_handle_post` `/api/pilot/logout`, `pilot_logout`, `pilot_cookie(..., clear=True)`, `pilot_get` `/api/pilot/session`), `corridor_lifeline/tenant_auth.py` (`revoke_session`, 12h expiry), **A81** session-expiry/cookie attributes proof (feature `de6a66bb29c8c1bca6dfa52135b49d33b3d482b0` / DONE `d627daef88e0658d4dd7be3ce83d953dbac8463b`: 4 new tests 1.574s OK, focused 59 tests 25.245s OK, full 859 tests 144.628s OK; no production change), **A84** CLI auth/logout error paths, **A43** lifecycle CLI docs, **A86** review note (upstream A81 line citations have flagged discrepancies; behavior/tests retained).
- **Expected:** logout `200 {"status":"signed_out"}` with cleared `Set-Cookie` (`HttpOnly; SameSite=Strict; Path=/; Max-Age=0`, `Secure` only HTTPS, no Domain, no raw token); server session revoked; `after_logout_session=401`; old cookie rejected on all pilot routes; temp cookie/export files removed. Plain/HTTPS cookie attrs and logout clearing verified by A81 synthetic tests. Record offboarding facts (date AWST, tenant/site IDs, approved reference, deleted/exported, remaining backup/audit copies) without customer PII in repo. A43 supports tenant-scoped `reset-password`/`change-password`, `disable-user`, `enable-user` (Step 2.4) revoking that user's sessions; **no tenant/account deletion/closure/erasure command or route exists**.
- **Failure action:** logout not 200/session still valid → retry once only for network error otherwise preserve/escalate; never delete DB rows manually; if full tenant/user/account deletion or erasure of auth/backups/audit snapshots required → stop/escalate: no supported command/route exists, do not claim completion; mark offboarding blocked on **Gate 1/Gate 4** until separate approved procedure exists.
- **Gate:** real offboarding/account removal/backup destruction/communication is **Gate 1/Gate 4** (and **Gate 2** for deployed environment changes); none performed here.

## 10. Source, route and evidence-verification map

| Named item / step | Current code/docs/tests on `origin/main` | Evidence / limit |
|---|---|---|
| **A82 route inventory** | `docs/api/pilot-openapi.json`, `corridor_lifeline/mining_server.py` (`_handle_get`, `pilot_get`, `_handle_post`, `do_DELETE`), `tests/test_pilot_openapi_route_inventory.py` | Claim `52e232e08890ba34e845afb8bcc1d87c1a936c9a`; feature `0e6aee018e2ee72b9bbd98a686944f39ffb0b25f`; DONE `16e37fd1ef39e8772a104502692b215063cb646a`; **14 pilot ops / 13 pilot paths**; OpenAPI **15 paths/16 operations** unchanged; live auth/CSRF matrix; undocumented mutation generic 404; no production/OpenAPI change; observation historical `info.description` gaps prose; counts section 0.1. |
| **A83 pagination boundaries** | `corridor_lifeline/mining_server.py` (`pilot_query_int`, `/api/pilot/readings`, `/api/pilot/audit`), `corridor_lifeline/pilot_data.py` (`MAX_LIST_LIMIT=500`, `MAX_LIST_OFFSET=100000`, `list_readings`, `list_audit`), `corridor_lifeline/tenant_auth.py` (`audit_for_tenant(...,100)`), `tests/test_pilot_readings_pagination.py`, `tests/test_a45_pilot_pagination.py` | Claim `fa6931056f4f252a90934f5342dbd876eb3c8d33`; feature `b7235f090e06740bbcafabe8a5bdf85260d02b64`; DONE `9d3b19ca8a9ebf0bfc41e83eeb250e069f7d78b6`; readings limit 1–500 default100/offset 0–100000; audit limit 1–500 default200/offset 0–100000; `auth_entries` fixed100; generic bounded 422/404 no echo; A83 one no-side-effect test, focused 79 tests 46.729s OK, full 868 tests 145.252s OK; no cursor/keyset/total count/extra filters; UTC+rowid order; no production change. |
| **A84 CLI auth/session errors** | `scripts/atlasiq` (`EXIT_*`, `emit_error`, `_auth_headers`, `cmd_login`, `cmd_logout`, session-file validation), `cli/SKILL.md`, `tests/test_pilot_cli_auth_errors.py`, `tests/test_pilot_cli_error_paths.py` | Claim `a7fe8c22ee70f46862867c2dc2dab7bc8f28957d`; feature `8c06df3accd13e4223ce05ef23ff8aacfe148cbf`; DONE `fe26cd7afda4ccf36cf759813f7711ad5b8f0d9a`; exit codes 0–6; TTL-expired session/invalid 0600 session files exit4 generic no secret/traceback/flag echo; unreachable login exit3 generic no session file; new 3 tests 1.835s OK, related 42 tests 17.105s OK, full 865 tests 139.778s OK skipped=10; no production/CLI change; synthetic loopback/patched clock/not OS-permission test. |
| **A85 gate evidence refresh** | `docs/agent-team/pilot-readiness-gate-evidence.md` | Claim `4bcce3a8bd2aaf59ae6b55399bf1b5539f29e5bf`; docs `6dce7365dc9d65567ec37ea6701a9b25657b06ae`; DONE `8743f373ce47c0e6234d6bb42e87fecd1dc5de59`; covers A74–A81 DONE, 8 new matrix rows, 188/188 full SHAs ancestors, 42 short commits+3 noncommit, links 21/18/0, 5 Jaydeane-only blockers listed once, verdict NOT YET READY; docs-only/no suite. |
| **A86 evidence review** | `docs/agent-team/reviews/a74-a81-evidence-review.md`, [AGENT-COMMS.md](agent-team/AGENT-COMMS.md), [TASK-BOARD.md](agent-team/TASK-BOARD.md) rows 80–87 | Claim `9848822e494d36b44d50e204f3c00f771d236e59`; review `66dd4588fb1fbe0948aebc0ae5af9e5824b71150`; DONE `821ac2af877aa9cf67fb8d51e9ccb5410ac2724e`; 57 SHA tokens/38 distinct ancestors+6 noncommit occurrences, 58 paths/0 bad (55 exist+3 absent negatives), 101 count checks/0 mismatch, 2 flagged doc/citation groups (A77 placeholder; A81 5 bad line ranges = 6 quoted items); A74/A75/A76/A78/A79/A80 PASS, A77 pass with doc discrepancy, A81 pass with citation discrepancies; citation review only/no suite. |
| **A87 options HTTP params** | `corridor_lifeline/pilot_options.py` (`PARAMETER_BOUNDS`, `parse_options_query`, `build_runway_options`, `COST_FEASIBILITY_NOTE`), `corridor_lifeline/mining_server.py` (`pilot_runway` query parse/422 before service), `tests/test_pilot_options_param_boundaries.py`, `tests/test_pilot_options.py`, `tests/test_pilot_options_openapi_contract.py` | Claim `3b9595d906d67aacfcf902d9c56eb6b7968abfd3`; feature `eff0bd7864f2e35ffb613ddd63ce3f6441b3c8d1`; DONE `7758f21c7f2eb069283c213b9b94f4489e34798b`; five bounds/defaults/default12/6/omitted/48/20; unsigned ASCII decimal only; ~150 invalid cases static 422/no secret/stack/one 4-field log/no side effects; decimal min/max incl topup315000 headroom 200; new 3 tests 1.653s OK, focused 29 tests 7.744s OK, full 864 tests 141.978s OK; no production change; tested families not exhaustive fuzzing. |
| **A43 lifecycle / A45 pagination / A49 duplicate import / A50 CSRF / A62 CLI / A68 options / A71 rehearsal / A73 backup / A81 session / A79 gate refresh** | `corridor_lifeline/pilot_admin.py`, `tenant_auth.py`, `mining_server.py`, `fuel_ingestion.py`, `pilot_data.py`, `pilot_options.py`, `pilot_backup.py`, `scripts/atlasiq`, `docs/agent-team/pilot-onboarding-rehearsal.md`, `docs/agent-team/pilot-readiness-gate-evidence.md` | Grounding SHAs in section 0.1: A49 `28de5b8`/`e3e88a0`; A50 `a2537eb`/`09237a2`; A62 `8cbe181`/`0b58a0c`; A68 `cb6cb6f`/`050c9f8`; A71 `1eab018`/`308bbc7`; A73 `a47f49b`/`7ef5fd1`; A79 `5ded1da`/`326e96f`; A81 `de6a66b`/`d627dae`; full 40-hex SHAs listed in section 0.1. Earlier A14/A20/A23/A24/A26/A27/A45/A47/A48/A51/A58/A61/A63/A64/A65–A73 evidence remains in `AGENT-COMMS.md`/gate pack. Do not overclaim hosted/TLS/real-data/security acceptance. |
| `python -m corridor_lifeline.pilot_admin ... create-tenant` / `create-user` / `reset-password`/`change-password` / `disable-user` / `enable-user` | `corridor_lifeline/pilot_admin.py`; `corridor_lifeline/tenant_auth.py`; [a43-account-lifecycle-ops.md](agent-team/a43-account-lifecycle-ops.md); `tests/test_pilot_account_lifecycle_ops.py` | Tenant/user provisioning + operator lifecycle; hidden prompts, no secrets in argv/env/logs, per-user session revocation, no delete/account closure/admin HTTP/UI; synthetic/local. |
| `python -m corridor_lifeline.mining_server --host 127.0.0.1 --port 8780` / `scripts/load_check.py` / `scripts/ops_check.py` / `scripts/atlasiq` | `corridor_lifeline/mining_server.py` (`main`, `parse_pilot_only`, `validate_local_config`, `run_local_service`, `GracefulHTTPServer`, `MiningService`, `pilot_only_blocked`, `pilot_cookie`, `readiness_status`, `read_body`/`BodyReadTimeout`), `corridor_lifeline/cloud_server.py`, `runtime_config.py`, `scripts/load_check.py`, `scripts/ops_check.py`, `scripts/atlasiq`, `cli/SKILL.md`, [ops-monitoring-runbook.md](ops-monitoring-runbook.md) | Local pilot-only server/config fail-closed/graceful shutdown/body limits/fixed protocol errors; loopback load harness; read-only ops_check; CLI routes/CSRF/dry-run/session file/exit codes; **A82** route inventory, **A83** pagination, **A84** CLI auth errors and **A87** options params are current evidence; no hosted/Render/TLS proof. |
| `GET /api/health`, `/api/ready`, `/api/v1/sites` (blocked), `/office/` (blocked), `/pilot`, `/api/pilot/csrf`, `/api/pilot/session`, `/api/pilot/sites`, `/api/pilot/readings`, `/api/pilot/readings/import`, `/api/pilot/sites/{site_id}/runway`, `/api/pilot/export.csv`, `/api/pilot/sites/{site_id}/export.csv`, `/api/pilot/audit`, `POST /api/pilot/login`, `POST /api/pilot/logout`, `DELETE /api/pilot/sites/{site_id}/readings` | `corridor_lifeline/mining_server.py`; `docs/api/pilot-openapi.json`; `scripts/atlasiq`; tests cited in Steps 1–9 | Routes/commands audited against current source/OpenAPI; A82 documents **14 pilot ops / 13 pilot paths** and OpenAPI **15 paths/16 operations** unchanged, live auth/CSRF parity; A50 public JSON CSRF; A82/A84/A87 cover auth/CSRF/options error parity; no undocumented mutation routes; legacy pilot-only blocked paths 404. |
| Relative docs/evidence links | [pilot-readiness-gate-evidence.md](agent-team/pilot-readiness-gate-evidence.md), [reviews/a74-a81-evidence-review.md](agent-team/reviews/a74-a81-evidence-review.md), [review of A65–A69](agent-team/reviews/a65-a69-evidence-review.md), [reviews/a70-a73-evidence-review.md](agent-team/reviews/a70-a73-evidence-review.md), [pilot-onboarding-rehearsal.md](agent-team/pilot-onboarding-rehearsal.md), [a43-account-lifecycle-ops.md](agent-team/a43-account-lifecycle-ops.md), [pilot-retention-export-deletion-checklist.md](agent-team/pilot-retention-export-deletion-checklist.md), [pilot-data-lifecycle-offboarding.md](agent-team/pilot-data-lifecycle-offboarding.md), [pilot-incident-rollback-drill.md](agent-team/pilot-incident-rollback-drill.md), [founder-gates.md](agent-team/founder-gates.md), [ops-monitoring-runbook.md](ops-monitoring-runbook.md), [pilot-deployment-checklist.md](pilot-deployment-checklist.md), [pilot-api-wiring.md](pilot-api-wiring.md), [cli/SKILL.md](../cli/SKILL.md) | All cited full 40-hex SHAs are checked against `origin/main` via `git cat-file` with counts matching lane DONE entries; A86 flags upstream citation discrepancies (A77 placeholder, A81 line ranges) which this checklist does not treat as verified line claims; docs/links verified by A92. |

**Outstanding gates before real customer data — verdict:** **NOT YET READY FOR POTENTIAL PILOTS.** The five gate boxes in section 0 all remain **OPEN**: buyer sending/contact approval (exact list+drafts, NOT APPROVED — NOT SENT), deployment/DNS/TLS/secrets (no deployment/live verification; host secrets/TLS unknown), pricing/commercial terms (proposals only, no signed pilot/revenue/customer), retention decisions (A51 7 explicit OPEN decisions; no account closure/erasure/encryption policy), and Codex frontend/final UI acceptance (no completed Codex deliverable; Safari/WebKit/axe unverified). Other founder gates G06/G08–G11/G13–G16 also remain open. Until every gate box has current written evidence and Jaydeane/Bianca verification, do not onboard a real pilot, contact/send to buyers, use real customer data, deploy, change DNS/secrets, or claim production/compliance/security acceptance. All commands/dry runs here are **synthetic/local only**; no deployment, DNS/TLS, secret value, spend, sign-up, provider call, buyer contact/sending or package install is performed by this checklist, and no customer, licence, price or supplier is invented.
