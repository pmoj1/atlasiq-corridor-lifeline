# AtlasIQ cloud service for the macOS client

This package runs the Python application, real-source monitors, Chief supervision and deterministic workflow scheduler on an always-on Render service. The macOS DMG is a client; GitHub hosts the source, build definitions and downloads. GitHub Pages cannot run these background services.

**Prepared, not deployed or container-tested.** Service creation incurs hosting/storage charges and requires founder approval. No provider account, service, purchase or DNS change is created by these files. The connected provider's actual plan and billing quote must be checked before approval; the blueprint uses the current documented `0.5c-512mb` plan identifier and a 1 GB persistent disk in Singapore.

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
| `ATLASIQ_CLOUD_DAILY_ATTEMPTS` | Explicit cloud allowance, 8 in the prepared blueprint; enforced range 1–24 |

Unconfigured model access does not prevent deterministic source collection or Chief tools. If automatic model operation is `true`, both model variables must be configured or startup fails before creating application services. No key is loaded from a Mac credential file by this cloud entrypoint.

## Restart and spending policy

This is a distinct cloud entrypoint; normal local `mining_server` startup still pauses paid automation after restart. The prepared cloud blueprint also defaults paid automation off. The existing interface can explicitly enable a run or automation while the process is running. While cloud autostart is false, the cloud allowance variable is inactive: a new ledger retains the application default of four attempts/day, and an existing ledger retains its saved allowance. The operator can save the intended cap through the existing controls without making a model request.

When `ATLASIQ_CLOUD_AUTO_AI=true`, every cloud start explicitly re-enables model monitoring under `ATLASIQ_CLOUD_DAILY_ATTEMPTS`. This is a standing deployment policy: a pause made in the interface lasts for that process and does not override the environment on the next restart. Set the deployment variable to `false` and redeploy if automatic re-enable must stop. Re-enabling does not reset daily counts, erase failed attempts or replay an indeterminate request. Daily attempts reset naturally at UTC midnight, 08:00 in Perth. The allowance is not an account-wide monetary budget, and assessment-AI controls remain separate.

Source monitors and Chief services run in the shared HTTP application's process. The existing deterministic workflow CLI scheduler runs in a supervised thread against the same local disk; it creates no duplicate LiveAgents instance. If the HTTP loop or workflow thread exits unexpectedly, the runtime stops and returns failure so the host can restart it. SIGTERM/SIGINT request listener shutdown and coordinated service/worker cleanup. Provider work already in flight may be indeterminate; the existing durable attempt record is retained and recovered conservatively on restart.

## Hosted acceptance checks

1. Confirm the actual configured HTTPS origin, authentication token, persistent disk and one-instance policy. Verify the service runs as UID/GID 10001 after bootstrap.
2. Fetch `/api/health`. This confirms the HTTP process only. Complete sign-in through the existing same-origin `/api/login` flow; check HttpOnly, SameSite Strict and Secure cookie flags, CSRF and Host denial.
3. Open `/office/` from the macOS client and normal browser. Inspect each source service, current timestamps, unavailable feeds, Chief worker/observer and the workflow heartbeat. An alive scheduler waiting for new evidence is not an actively reasoning model.
4. Verify any approved paid policy/cap and perform only an authorised real model check. Keep the actual response receipts and failed outcomes. Never enable or reset usage to make the office look busy.
5. Restart and verify saved assessments, Chief history, source provenance, workflow records and daily model counts survive. Exercise SIGTERM and confirm worker shutdown/recovery.
6. Back up the persistent disk/database through an approved encrypted procedure and restore an isolated copy. Check integrity and the authenticated end-to-end application; a snapshot alone is not a verified restore.
7. Close the macOS client and verify new cloud-source/worker records appear independently. This establishes Mac-off operation; a DMG download or CI build alone does not.

The Docker base image is currently a version tag, not an approved immutable digest. Container execution, the 512 MB service's capacity, live cloud model access and backup recovery remain unverified until the actual hosted checks succeed. The gateway is a controlled-demo shared-token foundation; enterprise identities, tenant isolation, PostGIS and the broader production migration remain separate work. Existing source permissions must be reviewed before commercial use.

For rollback, retain the prior reviewed image/revision and a compatible tested backup. Stop the new runtime before restoring data. Do not delete the disk to roll back code. A custom `atlasiqco.com` hostname requires verified domain control and approval of the exact DNS record; preserve existing website and email records.

References: [Render Blueprint specification](https://render.com/docs/blueprint-spec), [persistent disks](https://render.com/docs/disks), [free-service limitations](https://render.com/docs/free), [deployment audit](../../docs/cloud-desktop-deployment-audit.md). Render Free sleeps and cannot attach the required persistent disk, so it does not meet this always-on SQLite deployment's requirements.
