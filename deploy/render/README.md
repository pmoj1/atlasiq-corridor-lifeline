# AtlasIQ cloud service for the macOS client

This package runs the Python application, real-source monitors, Chief supervision and deterministic workflow scheduler on an always-on Render service. The macOS DMG is a client; GitHub hosts the source, build definitions and downloads. GitHub Pages cannot run these background services.

**Live service — configuration and runbook.** A paid Render web service `atlasiq-cloud` (`srv-dceiqbt9fdbs73f92gj0`) exists in Singapore on the `0.5c-512mb` plan with one instance and a 1 GB persistent disk at `/var/data`; founder approval for about US$7.25/month before tax was recorded on 12 Dec 2026. External unauthenticated checks on 18 Dec 2026 observed `GET https://atlasiq-cloud.onrender.com/api/health` → 200 and protected routes → 401. The last documented application deployment is 14 Dec 2026 (`13aa631`, recorded in `agents/STATUS.md` and `agents/GITHUB_PUBLICATION.md`); later commits are docs-only or otherwise not proven live from outside. This file is a configuration/runbook reference only — changing plan, secrets or DNS requires founder approval. The per-user pilot routes (`/api/pilot/*`) are wired in source and documented in `docs/pilot-api-wiring.md`, but their behaviour on the deployed service has not been verified here.

## Concrete configuration

Create the Blueprint from the reviewed GitHub branch using `deploy/render/render.yaml` as its path. Alternatively create one Docker web service with repository root as build context and `deploy/render/Dockerfile` as Dockerfile. Review the generated resource list and charges before confirming creation. Automatic deployments are off; deploy reviewed revisions explicitly until the hosted smoke checks pass.

The service has one instance and one `/var/data` disk. `ATLASIQ_DATA_DIR=/var/data/atlasiq` contains the SQLite ledger, source caches, Chief history and workflow records. Do not scale this configuration horizontally or share the SQLite files over a network filesystem. Do not attach a second API process to the same data directory. A filesystem lock rejects duplicate cloud HTTP owners; the existing workflow lock and database leases remain in effect.

The image starts as root only to initialize the fixed mounted `/var/data/atlasiq` folder. The entrypoint rejects symlinked ancestors and arbitrary root paths, changes ownership of that folder only, clears supplementary groups and drops UID/GID to 10001 before constructing the application or opening a listener. It does not recursively change existing records or import the founder's Mac database. An approved data migration is separate work.

The cloud runtime derives its exact HTTPS public origin from `ATLASIQ_PUBLIC_ORIGIN`, or Render's `RENDER_EXTERNAL_URL` when no explicit origin is supplied. `PORT` is supplied by Render and defaults to 10000. No corporate domain or DNS edit is required for the provider-generated HTTPS hostname. Preserve that public Host header through the proxy. The existing gateway rejects requests for other hosts.

Set the following through Render's secret manager, never the repository or DMG:

| Variable | Configuration |
| --- | --- |
| `ATLASIQ_ACCESS_TOKEN` | Blueprint generates a random secret; use this only for the controlled-demo sign-in |
| `OPENAI_API_KEY` | Existing authorised API key, entered privately at deployment time |
| `OPENAI_MODEL` | Exact model ID available to that API account |
| `ATLASIQ_CLOUD_AUTO_AI` | `false` by default; set `true` only for explicitly approved automatic model operation |
| `ATLASIQ_CLOUD_DAILY_ATTEMPTS` | Explicit cloud allowance, 8 in the blueprint; enforced range 1–24 |
| `ATLASIQ_PILOT_ONLY` | `false` by default in the blueprint; must be `true` for any real pilot deployment. Strict literal `true`/`false` only: any other value is rejected and startup fails closed. |

Unconfigured model access does not prevent deterministic source collection or Chief tools. If automatic model operation is `true`, both model variables must be configured or startup fails before creating application services. No key is loaded from a Mac credential file by this cloud entrypoint.

**Pilot-only mode.** Setting `ATLASIQ_PILOT_ONLY=true` makes the server return `404 {"error":"Not found","request_id":"<id>"}` for `/office` and `/office/*`, `/api/mining` and `/api/mining/*`, `/api/v1` and `/api/v1/*` (including workflow SSE and readiness), shared `POST /api/login`, and the replay surfaces `/evidence-replays`, `/sissingue-replay`, `/reroute-demo` and `/api/historical-replays`, for GET and POST regardless of shared or pilot cookies. `/`, `/api/health`, pilot UI assets under `/assets/*` (replay-specific asset prefixes also return 404) and `/api/pilot/*` remain available. The default `false` leaves the shared-token synthetic demo unchanged. The live Render service's configured value has not been verified here and no redeploy was done by this documentation change; follow [the pilot deployment checklist](../../docs/pilot-deployment-checklist.md) before and after setting it (including for the pilot-mode login and acceptance checks, where the shared `/api/login` route is intentionally unavailable).

**Monitoring and incidents.** No uptime alerting, error tracking, status page or cost alerts are configured yet; the app writes no application access log. A8 adds per-request `X-Request-ID` headers (and `request_id` in JSON error bodies), structured JSON stderr error lines with only request_id/route/status/error_class, restrictive `Permissions-Policy` and HSTS only when an HTTPS public origin is configured; no secret, cookie, token, query, body or customer data is logged. Operator steps for alert setup, triage, privacy-safe logs, backup/restore (all three SQLite databases), rollback and spend/secret checks are in [docs/ops-monitoring-runbook.md](../../docs/ops-monitoring-runbook.md). That runbook does not claim monitoring is live.

## Restart and spending policy

This is a distinct cloud entrypoint; normal local `mining_server` startup still pauses paid automation after restart. The cloud blueprint also defaults paid automation off. The existing interface can explicitly enable a run or automation while the process is running. While cloud autostart is false, the cloud allowance variable is inactive: a new ledger retains the application default of four attempts/day, and an existing ledger retains its saved allowance. The operator can save the intended cap through the existing controls without making a model request.

When `ATLASIQ_CLOUD_AUTO_AI=true`, every cloud start explicitly re-enables model monitoring under `ATLASIQ_CLOUD_DAILY_ATTEMPTS`. This is a standing deployment policy: a pause made in the interface lasts for that process and does not override the environment on the next restart. Set the deployment variable to `false` and redeploy if automatic re-enable must stop. Re-enabling does not reset daily counts, erase failed attempts or replay an indeterminate request. Daily attempts reset naturally at UTC midnight, 08:00 in Perth. The allowance is not an account-wide monetary budget, and assessment-AI controls remain separate.

Source monitors and Chief services run in the shared HTTP application's process. The existing deterministic workflow CLI scheduler runs in a supervised thread against the same local disk; it creates no duplicate LiveAgents instance. If the HTTP loop or workflow thread exits unexpectedly, the runtime stops and returns failure so the host can restart it. SIGTERM/SIGINT request listener shutdown and coordinated service/worker cleanup. Provider work already in flight may be indeterminate; the existing durable attempt record is retained and recovered conservatively on restart.

## Hosted acceptance checks

1. Confirm the actual configured HTTPS origin, authentication token, persistent disk and one-instance policy. Verify the service runs as UID/GID 10001 after bootstrap.
2. Fetch `/api/health`. This confirms the HTTP process only. Complete sign-in through the existing same-origin `/api/login` flow (or `/api/pilot/login` when `ATLASIQ_PILOT_ONLY=true`; see the pilot deployment checklist); check HttpOnly, SameSite Strict and Secure cookie flags, CSRF and Host denial.
3. Open `/office/` from the macOS client and normal browser (not available when `ATLASIQ_PILOT_ONLY=true`; verify it returns `404` and use the pilot routes per the checklist). Inspect each source service, current timestamps, unavailable feeds, Chief worker/observer and the workflow heartbeat. An alive scheduler waiting for new evidence is not an actively reasoning model.
4. Verify any approved paid policy/cap and perform only an authorised real model check. Keep the actual response receipts and failed outcomes. Never enable or reset usage to make the office look busy.
5. Restart and verify saved assessments, Chief history, source provenance, workflow records and daily model counts survive. Exercise SIGTERM and confirm worker shutdown/recovery.
6. Back up the persistent disk/database through an approved encrypted procedure and restore an isolated copy. Check integrity and the authenticated end-to-end application; a snapshot alone is not a verified restore.
7. Close the macOS client and verify new cloud-source/worker records appear independently. This establishes Mac-off operation; a DMG download or CI build alone does not.

As of A46 (20 Dec 2026), `deploy/render/Dockerfile` pins `python:3.12-slim` to the registry-verified OCI index digest `sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14` (see [A46 scan/digest evidence](../../docs/agent-team/a46-dependency-vulnerability-scan.md)); this is not a hosted deployment or founder security approval. Container execution, the 512 MB service's capacity, live cloud model access and backup recovery remain unverified until the actual hosted checks succeed. The gateway is a controlled-demo shared-token foundation; enterprise identities, tenant isolation, PostGIS and the broader production migration remain separate work. Existing source permissions must be reviewed before commercial use.

For rollback, retain the prior reviewed image/revision and a compatible tested backup. Stop the new runtime before restoring data. Do not delete the disk to roll back code. A custom `atlasiqco.com` hostname requires verified domain control and approval of the exact DNS record; preserve existing website and email records.

References: [Render Blueprint specification](https://render.com/docs/blueprint-spec), [persistent disks](https://render.com/docs/disks), [free-service limitations](https://render.com/docs/free), [deployment audit](../../docs/cloud-desktop-deployment-audit.md). Render Free sleeps and cannot attach the required persistent disk, so it does not meet this always-on SQLite deployment's requirements.
