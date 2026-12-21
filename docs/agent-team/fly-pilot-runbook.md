# Fly.io pilot deployment runbook (A291 — PREP ONLY)

**Status: preparation-only template and founder runbook. Nothing in this pack has been deployed, built, DNS-changed, secret-loaded, purchased or called against Fly.io or any external provider.** Jaydeane approved the **Fly.io setup path** for the pilot API in Sydney (founder-gate evidence recorded in [founder-gates.md](founder-gates.md):30-32,66-68); that is setup-path approval only. Production deployment, the live `ATLASIQ_PILOT_ONLY=true` state, host secret values, `app.atlasiqco.com` DNS/TLS, Fly.io resource/budget confirmation and rollback revision remain founder-only and unverified. All gates remain open as listed in [founder-gates.md](founder-gates.md):29-44,66-80; buyer outreach is hard-paused since 2026-12-21 02:08 AWST; synthetic/local data only; **NOT YET READY FOR PILOTS** is unchanged.

## 1. What this pack contains and what it does not claim

- `deploy/fly/fly.toml` — Fly.io app template for Sydney (`primary_region = "syd"`), port `10000`, `/var/data` volume mount `atlasiq_data`, one HTTP service, health check `GET /api/health` with the approved `Host` header, and non-secret environment settings. It contains **environment variable names only** for secret values (in comments); no secret value, token, SMTP credential or model key is present.
- `deploy/fly/Dockerfile` and `deploy/fly/Dockerfile.dockerignore` — image template reusing the reviewed cloud-service pattern from `deploy/render/Dockerfile`: the A46-pinned `python:3.12-slim` digest, the A31 canonical `requirements-platform.lock`, `corridor_lifeline/` + `config/locations.json`, `python -m corridor_lifeline.cloud_server`, UID/GID 10001 after root bootstrap, and an allowlist build context.
- `tests/test_fly_deploy_config.py` — static/config validation against the real entrypoint and `/api/health` route (including a loopback probe of the Host rule); it does not invoke `flyctl`, build an image, deploy or call providers.
- **Not done here:** `flyctl` was not run, no app/volume/IP/cert was created, no Docker image was built, no DNS record was changed, no secret was set, no payment/card was entered, no provider/API call was made, and no live health/TLS check was performed. Container execution on this Mac remains unverified as recorded in the existing deploy READMEs. The founder must confirm current Fly.io pricing, CLI syntax and account/organization state before executing any step below.

## 2. Configuration verified against the actual application code

The template values match the existing cloud entrypoint and health route:

- **Entrypoint:** `deploy/fly/Dockerfile` runs `CMD ["python", "-m", "corridor_lifeline.cloud_server"]`. `corridor_lifeline/cloud_server.py:243-264` is the `main()` bootstrap: `load_config()` then `prepare_data_directory()` before any service/listener/worker starts (lines 244-249); failure exits 2 without starting services (lines 247-249); SIGTERM/SIGINT install cooperative shutdown (lines 250-260).
- **Environment validation:** `corridor_lifeline/cloud_server.py:27-54` defines `load_config`: `ATLASIQ_PUBLIC_ORIGIN` (or Render fallback) is validated by `runtime_config.validate_public_origin` (line 29); `ATLASIQ_ACCESS_TOKEN` must be 32–1024 printable characters (lines 30-32); `PORT` defaults to 10000 and accepts 1–65535 (lines 33-35); `ATLASIQ_CLOUD_AUTO_AI` accepts only `true`/`false` and defaults `false` (lines 36-38); `ATLASIQ_CLOUD_DAILY_ATTEMPTS` is 1–24 default 8 (lines 39-41); `ATLASIQ_PILOT_ONLY` accepts only `true`/`false` and defaults `false` (lines 42-44); `ATLASIQ_DATA_DIR` defaults to `/var/data/atlasiq` and must be absolute without traversal (lines 50-54). `deploy/fly/fly.toml` sets the non-secret values `PORT=10000`, `ATLASIQ_DATA_DIR=/var/data/atlasiq`, `ATLASIQ_PUBLIC_ORIGIN=https://app.atlasiqco.com`, `ATLASIQ_PILOT_ONLY=true`, `ATLASIQ_CLOUD_AUTO_AI=false`, `ATLASIQ_CLOUD_DAILY_ATTEMPTS=8`; secret names are comment-only.
- **Binding and single writer:** `cloud_server.py:188-191` acquires the one-owner lock (`cloud_lock`, lines 84-94) and binds `('0.0.0.0', config.port)`; the Dockerfile sets `PORT=10000` and `EXPOSE 10000`, matching `fly.toml` `http_service.internal_port = 10000`. Keep exactly one Machine: SQLite is single-writer and the filesystem lock rejects a second cloud owner.
- **Persistent data and root bootstrap:** cloud data default is `/var/data/atlasiq` (`cloud_server.py:18,50`); root bootstrap is restricted to the fixed `/var/data/atlasiq` mount path, changes ownership only there and drops supplementary groups and UID/GID to 10001 before creating `MiningService`/opening the listener (`cloud_server.py:57-81`). `fly.toml` mounts volume `atlasiq_data` at `/var/data` (`[[mounts]]`), so app data lives at `/var/data/atlasiq` on the attached volume. Never attach two Machines or a second API process to the same volume.
- **Health route:** `corridor_lifeline/mining_server.py:1326-1340` handles GET `/api/health` at lines 1336-1337, returning HTTP 200 JSON `{"service": "AtlasIQ mining demo", "status": "ok", "mode": "synthetic"}`. In pilot-only mode, blocked legacy paths are checked at lines 1330-1331 via `pilot_only_blocked` (`mining_server.py:606-632`, with exact blocked legacy paths at lines 37-38 and prefix checks); `/api/health` is not blocked, so Fly's probe stays public while `/office/`, `/api/mining/*`, `/api/v1/*`, `/api/login`, replays and legacy workflow routes return 404. `/api/ready` (lines 1338-1340) calls `MiningService.readiness_status` (`mining_server.py:456-481`), which is read-only and in pilot mode checks the `auth.sqlite3`/`pilot.sqlite3` required tables (`ledger: not_checked`); it is a readiness/on-demand check, not the Fly liveness probe. `/api/health` proves only that the HTTP process answers and passes Host validation; it does not prove store/worker/source/CI/commit state.
- **Host header on Fly's private health check:** `cloud_server.py:97-109,112-166` installs a Cloud origin handler. When a public HTTPS origin is configured, `valid_host()` at lines 127-128 requires the request `Host` to equal the exact origin netloc (`app.atlasiqco.com`), in addition to the base host check (`mining_server.py:1141-1145`). Fly health checks run against the Machine on its private network rather than through the public hostname (Fly config reference: `http_service.checks` runs over the private network). Therefore `fly.toml` includes the nested `[http_service.checks.headers] Host = "app.atlasiqco.com"` block; if the founder changes `ATLASIQ_PUBLIC_ORIGIN`, the health-check `Host` header must be changed to the same hostname or checks will receive 403. The config test verifies the header equals the origin hostname and probes `/api/health` through the real cloud handler with that Host.

## 3. Exact founder steps (all executed by the founder, in an approved environment; not run by agents)

### 3.1 Account, card, organization and cost approval (G02/G03/G04/G14)

1. Sign in or create the approved Fly.io account/organization; add the founder-approved payment method/card. Agents have not created an account, entered a card, accepted terms or spent money.
2. Confirm the Fly.io Sydney (`syd`) region, the one-Machine 1 GB volume shape, IPv4/IPv6 requirements and current pricing in the Fly dashboard/CLI. The target cost ceiling is **~A$10/month** (Section 3.10); it is a proposed ceiling, not a Fly.io quote, and resource/budget approval remains G14 founder-only.
3. Run `fly auth login` and `fly orgs list`, then record the approved organization name. Keep the Fly login token and billing details out of the repository, chat and logs.

### 3.2 Preflight the reviewed commit and template

1. Start from the founder-approved reviewed commit on a clean checkout; do not edit secrets into the repository. Confirm `app = "atlasiq-pilot"` in `deploy/fly/fly.toml` is available or choose the founder-approved unique app name and update it consistently in the commands below (keep `app.atlasiqco.com` as the public origin unless the founder approves a different hostname and updates both `ATLASIQ_PUBLIC_ORIGIN` and the health-check `Host` header).
2. Confirm the non-secret `[env]` values in `deploy/fly/fly.toml`: `ATLASIQ_PILOT_ONLY="true"`, `ATLASIQ_CLOUD_AUTO_AI="false"` unless G11 is separately approved, `ATLASIQ_CLOUD_DAILY_ATTEMPTS="8"`, `ATLASIQ_DATA_DIR="/var/data/atlasiq"`, `ATLASIQ_PUBLIC_ORIGIN="https://app.atlasiqco.com"`, `PORT="10000"`.
3. Optional local static validation before founder changes: `python -m unittest tests.test_fly_deploy_config -v` (no Fly/network/deploy action).

### 3.3 Create the app, volume and network addresses

Run from the approved environment after recording the approved org/app name. These commands create billable/attached resources; verify the target app/org and review Fly's confirmation/pricing before accepting.

```sh
fly apps create atlasiq-pilot --org <approved-org>
fly volumes create atlasiq_data --region syd --size 1 --app atlasiq-pilot
fly ips list --app atlasiq-pilot
fly ips allocate-v4 --app atlasiq-pilot   # confirm Fly's current billing/type for the custom domain
fly ips allocate-v6 --app atlasiq-pilot
```

- The template expects volume name `atlasiq_data` at `/var/data`; do not create a second volume or a second Machine. Confirm `fly volumes list --app atlasiq-pilot` shows `atlasiq_data` in `syd` and `fly machines list --app atlasiq-pilot` never shows more than one Machine.
- Record the allocated IPv4/IPv6 values from `fly ips list`.

### 3.4 DNS for `app.atlasiqco.com` (G03 — founder-only; no agent DNS action)

1. Back up or record the existing `atlasiqco.com` DNS records first. Preserve the corporate website, apex/www and all existing mail/SMTP-related records; do not change them.
2. Ask Fly for the exact certificate/DNS records for the approved host:

   ```sh
   fly certs add app.atlasiqco.com --app atlasiq-pilot
   fly certs show app.atlasiqco.com --app atlasiq-pilot
   ```

3. In the approved DNS provider, create **only** the record(s) Fly shows for host `app.atlasiqco.com` (typically A to the Fly IPv4 address and AAAA to the Fly IPv6 address; if Fly's output specifies CNAME for the selected setup, use that instead). Keep the TTL low while validating; do not alter existing mail MX/TXT/DKIM/SPF/DMARC records or the apex/www records.
4. Wait for DNS propagation and confirm `fly certs show app.atlasiqco.com --app atlasiq-pilot` reports the certificate as issued/verified. Only then expect `https://app.atlasiqco.com/api/health` to work after deployment. The app enforces exact Host `app.atlasiqco.com`; `*.fly.dev` or raw IP requests return `403 Host not allowed` by design.

### 3.5 Secrets using `fly secrets set` (G04 — founder-only; never commit values)

Set secret values from a private terminal/password manager; do not paste them into chat, docs, tickets, curl commands or repository files. Generate the shared demo token locally with a cryptographically secure random source and keep it at least 32 printable characters; use the pilot login/account flow for real pilot users, never a URL token.

```sh
fly secrets set --app atlasiq-pilot ATLASIQ_ACCESS_TOKEN="<founder-generated-32+-char-token>"
# Only if model use is separately approved under G11 and ATLASIQ_CLOUD_AUTO_AI is changed to true:
# fly secrets set --app atlasiq-pilot OPENAI_API_KEY="<approved-key>" OPENAI_MODEL="<approved-model-id>"

# Reserved SMTP secret names (see note below; only set if/when an approved email feature exists):
fly secrets set --app atlasiq-pilot \
  SMTP_HOST="<approved-smtp-host>" \
  SMTP_PORT="<approved-smtp-port>" \
  SMTP_USERNAME="<approved-smtp-username>" \
  SMTP_PASSWORD="<approved-smtp-password>" \
  SMTP_FROM="<approved-sender-address>"

fly secrets list --app atlasiq-pilot
```

- **SMTP honesty note:** the current runtime has **no SMTP client or outbound email sender**. `corridor_lifeline/alerts.py:1-38` only constructs draft email text/bytes locally; there is no `smtplib`/network sending path, and buyer outreach is paused. `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM` are reserved names for a future founder-approved email capability; setting them does not enable sending, does not change current behaviour, and must not be treated as authorisation to contact any buyer. If no approved feature consumes them, the founder may defer setting them. Never put SMTP values or addresses into `[env]` in `fly.toml`, the repo or logs.
- `fly secrets list` shows names/digests only; verify `ATLASIQ_ACCESS_TOKEN` (and any approved OpenAI/SMTP names) are listed without printing values. If a secret is accidentally exposed, rotate it through the Fly secret manager and record the incident privately; do not commit it.
- Keep `ATLASIQ_PILOT_ONLY=true` and `ATLASIQ_CLOUD_AUTO_AI=false` in `fly.toml`; setting AI true requires both OpenAI secrets and separate approval. The daily attempt count is not a monetary budget (G11).

### 3.6 Deploy the reviewed template (founder-only; not run by agents)

From the **repository root** (so the Docker build context is the repository root and `deploy/fly/Dockerfile` can COPY the lock/source/config):

```sh
fly deploy --config deploy/fly/fly.toml --dockerfile deploy/fly/Dockerfile --app atlasiq-pilot
```

- Review the plan/build/volume attachment/Machine count before confirming; use one Machine and volume `atlasiq_data`; never perform a multi-Machine scale for this SQLite service. Do not use `fly deploy --remote-only` to bypass local build inspection unless the founder has approved that build path.
- Watch the deploy logs for configuration failure (exit 2 with `Cloud configuration or persistent-storage permissions are invalid; no services started.`), port/Host mismatch, or missing secret names. Do not disable `ATLASIQ_PILOT_ONLY`, expose raw `PORT`, or switch to demo mode to work around a failure.
- After deploy, verify `fly status --app atlasiq-pilot`, `fly machines list --app atlasiq-pilot` (one Machine, passing health check), `fly volumes list --app atlasiq-pilot` (one attached volume), `fly logs --app atlasiq-pilot` (no secrets), and `fly certs show app.atlasiqco.com --app atlasiq-pilot` (certificate issued).

### 3.7 Post-deploy verification against the public origin (founder-run; HTTPS public route only)

Use the exact approved origin; never put tokens or session cookies in URLs/logs. First confirm `/api/health` with the Host the app expects; if it returns 403 `Host not allowed`, check DNS/cert/Host before changing anything.

```sh
ORIGIN="https://app.atlasiqco.com"
curl -sS -i "$ORIGIN/api/health"          # expect 200 {"service":"AtlasIQ mining demo","status":"ok","mode":"synthetic"}
curl -sS -i "$ORIGIN/api/ready"           # expect 200 status ready, mode pilot, auth_store/pilot_store ok, ledger not_checked
curl -sS -o /dev/null -w '%{http_code}\n' "$ORIGIN/"                    # expect 200 (pilot UI)
curl -sS -o /dev/null -w '%{http_code}\n' "$ORIGIN/api/pilot/session"   # expect 401 without cookie
for p in /office/ /api/mining/demo /api/v1/sites /api/v1/health/ready /api/historical-replays /reroute-demo /sissingue-replay; do
  curl -sS -o /dev/null -w "$p %{http_code}\n" "$ORIGIN$p"              # expect 404
done
curl -sS -o /dev/null -w 'POST /api/login %{http_code}\n' -X POST "$ORIGIN/api/login"   # expect 404 in pilot-only mode
```

- Confirm blocked responses are `404 {"error":"Not found","request_id":"<id>"}` (not 401/403/200), not a Host error. Check `/api/health` 200 and `/api/ready` 200 as separate facts: health is liveness only; readiness covers required auth/pilot stores and `mode: pilot`. Do not turn `ATLASIQ_PILOT_ONLY` off to test legacy routes.
- Follow [pilot-deployment-checklist.md](../pilot-deployment-checklist.md) for the full pilot login/read/import/export/audit acceptance checks and [ops-monitoring-runbook.md](../ops-monitoring-runbook.md) for monitoring, privacy, backup and incident procedures. Use synthetic accounts/readings only; no real customer data is authorised (G12/G15/G16 open).
- Verify `/api/ready` and pilot login after a restart; confirm data persists on the `atlasiq_data` volume and only one Machine owns the directory (`cloud_server.py:84-94`).

### 3.8 Rollback (founder-only; keep the volume and a compatible tested backup)

1. Before enabling pilot use, record the deployed commit SHA, Fly release version/image reference, Machine ID, volume ID, exact `fly.toml`/Dockerfile, secret **names** (not values), and the verified health/ready/flag probe outputs in the private operations record.
2. List releases with `fly releases --app atlasiq-pilot` (or the Fly dashboard). To roll back code with compatible data, use Fly's release rollback or redeploy the **previous reviewed good image/release** to the same single Machine with the same `atlasiq_data` volume; keep the new release's image reference and data state recorded. Do not delete the volume or create a second Machine to roll back.
3. Never roll back to a revision before the `ATLASIQ_PILOT_ONLY` gate existed (pre-A6): old code does not understand the flag and would expose legacy `/office/`, `/api/mining/*`, `/api/v1/*`, replays and shared login. Keep the pilot-only flag true across rollback.
4. Stop the new runtime before any data restore. Restore data only into an isolated new directory first, verify it (Section 3.9), and only then perform a founder-approved cutover with a rollback copy retained. A code rollback with compatible schema does not need a data restore; do not overwrite live `/var/data/atlasiq` in place.
5. After any rollback, repeat the `/api/health`, `/api/ready`, blocked-route 404 and `/api/pilot/session` checks and record the result.

### 3.9 Backup/restore hookup (G09 — founder-only; not implemented/verified by this pack)

**Current honest status:** Fly.io setup approval does not supply encrypted offsite backup, key custody, schedule, retention or a tested restore (G09 in [founder-gates.md](founder-gates.md):37,73). The existing local coherent helper is `corridor_lifeline/pilot_backup.py` (`python -m corridor_lifeline.pilot_backup backup|restore`), covering `auth.sqlite3` + `pilot.sqlite3` (required) plus `mining.sqlite3` when present; it writes/checks SHA-256/integrity metadata and reports `encrypted: false`, and it does **not** quiesce writers. No encrypted offsite destination or automated Fly backup schedule is configured here.

- **Fly volume snapshots / provider hookup:** in the Fly dashboard or approved CLI, check whether volume snapshots are enabled for `atlasiq_data`, what retention/region/cost applies, and whether the founder approves that provider snapshot add-on. A provider snapshot is infrastructure-level only; it is not an independently encrypted/off-host restore proof and must not be represented as one. Record the volume ID and snapshot policy; test a restore into an isolated temporary volume/directory before relying on it.
- **Coherent application backup on Fly (maintenance window, writers quiesced):** the helper's cross-database snapshot needs writers suspended. During an approved window with the service stopped/quiesced (or on an isolated temporary Machine attached to a copy of the volume, never with live clients writing), run a new-directory backup on the Machine:

  ```sh
  python -m corridor_lifeline.pilot_backup backup \
    --data-dir /var/data/atlasiq \
    --backup-dir "/tmp/atlasiq-backup-$(date -u +%Y%m%dT%H%M%SZ)"
  ```

  The backup directory must be new; verify its `manifest.json` (`encrypted:false`, integrity/hash entries) and copy it off-host through approved encrypted transport/key-management storage (for example the founder's approved secure copy method or `fly sftp get` to an approved host—do not assume encryption from transport alone). Delete temporary copies from `/tmp` on the Machine after the approved copy is verified; never commit backups, manifests containing real data or credentials to Git.
- **Isolated restore verification:** restore into a brand-new directory (the helper refuses existing targets) on an isolated temporary Machine/volume or approved host, then run the read-only health check:

  ```sh
  python -m corridor_lifeline.pilot_backup restore \
    --backup-dir "/tmp/<verified-backup-stamp>" \
    --target-dir "/tmp/atlasiq-restore-$(date -u +%Y%m%dT%H%M%SZ)"
  python scripts/ops_check.py --data-dir "/tmp/atlasiq-restore-<UTC-stamp>"
  ```

  Confirm `ops_check.py` reports healthy/integrity ok and start an isolated loopback pilot-only check for login/readings/export/audit before any cutover; never restore over live `/var/data/atlasiq`. A snapshot alone is not a tested restore. Full restore steps and limits are in [ops-monitoring-runbook.md](../ops-monitoring-runbook.md) sections 5–6. Keep G09 open until encrypted offsite storage, key custody, schedule/RPO/RTO and an isolated production-shape restore are founder-approved and rehearsed.

### 3.10 Cost ceiling note (~A$10/month; proposed, not a Fly.io quote)

- The assignment target is a **~A$10/month** ceiling for the Fly.io pilot API (proposed cost ceiling; not a provider quote, not a committed price and not yet approved under G14). Confirm current Fly.io Sydney pricing, currency, tax/GST and any IPv4/IPv6/volume/snapshot charges in the Fly dashboard/CLI before creating resources.
- This template targets the minimal shape: one shared-CPU `1x` Machine with `512mb` memory (`[[vm]]`), one 1 GB volume `atlasiq_data` in `syd`, one Machine, no extra region/volumes/Machines, and no paid add-ons unless the founder explicitly approves them. Do not scale horizontally; SQLite single-writer requirements and `cloud_lock` require one owner.
- Set founder billing alerts/usage review where Fly provides them; record the actual month-to-date estimate before and after deploy. If projected or actual spend exceeds ~A$10/month, stop and obtain founder approval to resize/deallocate/rollback; do not let unbounded extras accrue. Model/AI spend is separate and off by default (`ATLASIQ_CLOUD_AUTO_AI=false`; daily attempts cap is not a monetary budget; G11 open).

## 4. What remains open / handoff

- Founder-only gates still open: G01 (buyer outreach paused; never resume from this runbook), G02/G03/G04 production deployment + live `ATLASIQ_PILOT_ONLY=true` + DNS/TLS/host secrets, G05 pricing, G06 legal/privacy, G07 Codex frontend parked, G08 provider rights, G09 backup/encryption/restore, G10 monitoring/on-call, G11 AI spending, G12 retention/offsite/residency, G13 support contact, G14 Fly.io budget/resource/headroom, G15 qualified pilot/data permission, G16 final security acceptance.
- This pack is **not** a deployment proof, container-build proof, TLS probe, backup restore rehearsal, security acceptance or permission to onboard real pilot data. No customers, pilots, licences, prices or revenue are created or implied; synthetic/local evidence only; **NOT YET READY FOR PILOTS** remains the verdict.
