# Pilot deployment checklist (server-side pilot-only mode)

**This is a checklist, not a report.** Nothing here states that a deployment, Render configuration change, DNS change or secret change has been made. It lists what an operator must set and verify before a real pilot deployment. Writing or reading these docs does not deploy, contact a buyer, send a message or verify the live service. The deployed Render backend's `ATLASIQ_PILOT_ONLY` value and behaviour are unknown and unverified until the checks below are run against it.

## What `ATLASIQ_PILOT_ONLY` does

- Strict server-side environment flag: only literal `'true'` or `'false'` is accepted; default is `'false'`.
- Any other value is rejected and startup fails closed: cloud `cloud_server.load_config` raises `ValueError` and the cloud entrypoint exits; local `mining_server.main` errors out. There is no silent fallback to the demo.
- Applies to the cloud entrypoint (`cloud_server.load_config`) and the local server (`mining_server.main`).
- **`true` (pilot-only mode) blocks, for both GET and POST, with `404 {"error":"Not found","request_id":"<id>"}`:**
  - `/office` and `/office/*` (including direct `/office/` requests, not merely pilot-session gating);
  - `/api/mining` and `/api/mining/*`;
  - `/api/v1` and `/api/v1/*` (typed API, workflow API, workflow SSE at `/api/v1/workflows/executions/<id>/stream`, readiness);
  - shared `POST /api/login`;
  - replay surfaces `/evidence-replays`, `/sissingue-replay`, `/reroute-demo`, `/api/historical-replays`.
- Blocked responses all use the same shape — `404` with `error: "Not found"` plus a per-request `request_id` matching the `X-Request-ID` header — regardless of shared or pilot session cookies. A valid shared-token cookie does not unlock them; a valid pilot cookie never unlocks `/office/`, `/api/mining/*`, `/api/v1/*`, replays or workflow SSE in either mode.
- **Still allowed with the flag on:** `/` (pilot UI and login panel), `/api/health`, pilot UI static assets under `/assets/*` (replay-specific asset prefixes `/assets/evidence-replays*`, `/assets/sissingue-*`, `/assets/reroute-demo*` also return 404), and `/api/pilot/*` (login/logout/session, manual/CSV readings, sites, runway, exports, audit).
- **`false` (default):** existing shared-token synthetic demo behaviour is unchanged. Existing cookie boundaries still apply: the shared cookie never authorises `/api/pilot/*` and the pilot cookie never authorises demo surfaces.

## Before deploying

1. Get explicit owner/founder approval for the deployment and environment change. Render auto-deploy is off; a redeploy is a separate, deliberate action.
2. Set `ATLASIQ_PILOT_ONLY=true` for **any real pilot deployment**. Use the exact lowercase strings `true` or `false`; a typo or empty value stops startup instead of exposing legacy surfaces.
3. Confirm the other deployment settings: exact HTTPS `ATLASIQ_PUBLIC_ORIGIN` (or provider HTTPS URL), private `ATLASIQ_ACCESS_TOKEN` (32+ characters) in the secret manager, `ATLASIQ_DATA_DIR` on the persistent disk, one instance. See `deploy/render/README.md`.
4. Review paid automation: keep `ATLASIQ_CLOUD_AUTO_AI=false` unless automatic model operation is explicitly approved. If `true`, model credentials are required, startup re-enables monitoring, and usage is bounded only by `ATLASIQ_CLOUD_DAILY_ATTEMPTS` (1–24, blueprint default 8). That daily attempt cap is not an account-wide monetary budget; confirm the spend cap separately before enabling.
5. Provision pilot accounts on the server host against the same `ATLASIQ_DATA_DIR` with `python -m corridor_lifeline.pilot_admin create-tenant` and `create-user`. Passwords are entered at hidden prompts (minimum 12 characters), never as CLI arguments or in docs/chat.
6. Do not enter real customer operational data. The current demo uses synthetic data only; see the open gates below.

## Post-deploy verification (HTTP / curl)

Use the actual approved HTTPS origin; keep shared tokens and pilot passwords out of shell history and shared transcripts. Expect `404` on blocked routes with `error: "Not found"` and a matching `request_id`/`X-Request-ID` (not `401`, `403` or `200`), and `200` on the allowed public routes.

```sh
ORIGIN="https://<actual-service-host>"

# Health and pilot UI load
curl -sS -o /dev/null -w '%{http_code}\n' "$ORIGIN/api/health"   # expect 200
curl -sS -o /dev/null -w '%{http_code}\n' "$ORIGIN/"            # expect 200 (pilot login UI)

# Pilot UI static assets still load (spot-check; representative examples)
curl -sS -o /dev/null -w '%{http_code}\n' "$ORIGIN/assets/mining.js"
curl -sS -o /dev/null -w '%{http_code}\n' "$ORIGIN/assets/mining.css"

# Blocked surfaces: GET must return 404 {"error":"Not found","request_id":"<id>"}
for p in /office/ /office/index.html /api/mining/demo /api/mining/history \
         /api/v1/sites /api/v1/workflows/executions/example/stream \
         /api/historical-replays /reroute-demo /sissingue-replay /evidence-replays; do
  printf '%s ' "$p"
  curl -sS -w ' %{http_code}\n' "$ORIGIN$p"
done

# Shared login and a blocked POST: must return 404 even with a shared-token cookie attempt
curl -sS -w ' %{http_code}\n' -X POST "$ORIGIN/api/login" \
  -H "Origin: $ORIGIN" -H 'Content-Type: application/json' \
  -H 'X-AtlasIQ-Token: <same-origin-csrf-token>' --data '{"token":"<placeholder>"}'
curl -sS -w ' %{http_code}\n' -X POST "$ORIGIN/api/mining/demo" \
  -H "Origin: $ORIGIN" -H 'Content-Type: application/json' \
  -H 'X-AtlasIQ-Token: <same-origin-csrf-token>' --data '{}'

# Blocked POST surfaces: must also return 404 {"error":"Not found","request_id":"<id>"}
for p in /office/ /api/v1/sites /api/historical-replays /reroute-demo /sissingue-replay /evidence-replays; do
  printf 'POST %s ' "$p"
  curl -sS -X POST -w ' %{http_code}\n' "$ORIGIN$p" \
    -H "Origin: $ORIGIN" -H 'Content-Type: application/json' \
    -H 'X-AtlasIQ-Token: <same-origin-csrf-token>' --data '{}'
done
```

- Repeat the blocked checks while sending a valid `atlasiq_session` cookie captured earlier from the demo and while sending a valid `atlasiq_pilot_session` cookie from the pilot login below; both must still get `404`.
- Use the exact public origin so the Host allowlist passes; a `403 Host not allowed` is a different failure to investigate.
- Pilot routes with the flag on: `GET /api/pilot/session` without a session returns `401` (route exists, not `404`). Sign in via `POST /api/pilot/login` with the same-origin `Origin` and page `X-AtlasIQ-Token` header, then verify `GET /api/pilot/session`, `/api/pilot/sites`, `/api/pilot/readings`, `/api/pilot/sites/<site>/runway`, `/api/pilot/export.csv` and `/api/pilot/audit` respond normally; verify a manual reading POST and CSV import accept valid input and reject invalid input with `422`.
- Run the existing hosted acceptance checks in `deploy/render/README.md` for persistence, restart and backup/restore.

## Still-open gates before real customer data

- Backups and restore: encrypted procedure and an isolated restore tested (a snapshot alone is not a verified restore).
- Encryption at rest, key management, and data residency/legal/privacy review.
- HTTPS origin and token handling, including secret manager use and Host preservation.
- Source feed licences and permissions for commercial use.
- Monitoring and alerting (uptime/error/cost alerts, lockouts, worker/scheduler health) and log shipping: A8 adds structured stderr error lines with request IDs, not alerting or access logs.
- Data retention and deletion policy.
- No customer data in the current demo; synthetic data only. No customers, pilots, revenue or measured savings are established, and pilot entry remains user-entered, unverified data.

## Verification status

- Automated tests (merged tree, 19 Dec 2026): `tests.test_pilot_only_gating` → **11/11 pass**; targeted `test_pilot_only_gating + test_pilot_http + test_pilot_http_wiring + test_cloud_server` → **69 tests pass**; full Python `unittest discover -s tests` with Node on PATH on pushed tree `50c74c7` before A8 → **592 tests OK, 0 skipped**; frontend `node --test tests/frontend-*.test.cjs` → **88 pass, 0 fail**. The flag-on/flag-off cases from this checklist were exercised against loopback servers only.
- A8 response hardening (merged tree + A8, 19 Dec 2026): **`tests.test_security_headers_logging` → 6/6 pass** (headers on pilot/legacy/error/asset surfaces; conditional HSTS `max-age=31536000; includeSubDomains` only when an HTTPS public origin is configured, plain-HTTP origin gets none; unique per-request `X-Request-ID` echoed in JSON error `request_id`; stderr error lines contain exactly `request_id`/`route`/`status`/`error_class` with no secret, cookie, token, query, body, email or dynamic-ID leakage; unsupported-method 501 and unexpected exceptions return JSON errors with safe error class). Blocked-route bodies now carry `request_id` alongside `error` (status remains 404); merged/A1/A6 route tests were updated for that field and pass. Full Python suite on this merged tree with Node absent locally: **598 tests OK (9 skipped)**; the lead's Node-on-PATH run on pushed tree `50c74c7` before A8 recorded 592 tests OK (0 skipped) and frontend 88 pass (+6 new A8 tests = 598 total); A8 changed no frontend files. Deliberately omitted headers (COOP/COEP/CORP, HSTS `preload`) and reasons are in [docs/ops-monitoring-runbook.md](ops-monitoring-runbook.md#8-security-headers-request-ids-and-error-logging-a8).
- Live deployed backend: not verified for `ATLASIQ_PILOT_ONLY`. The Render service environment value is unknown/unverified and no redeploy was performed as part of this documentation change.
- No deployment, DNS, secret, buyer-contact or external-send action was taken by the documentation work.
