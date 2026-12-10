# AtlasIQ workflow deployment guide

10 December 2026. **Local worker implementation and candidate container files; no hosted/container deployment claim.** No hosting purchase, DNS change, provider subscription or remote publication occurred.

## Local independent worker

Use the existing project virtual environment and a trusted isolated data directory:

```sh
.venv/bin/python -m corridor_lifeline.workflow_worker --data-dir /absolute/isolated-demo-data --interval 1
```

The worker creates only the narrow Store context required by the workflow engine. It does not instantiate MiningService/JobManager, interrupt unrelated investigation jobs, read saved provider credentials, run the web server, collect external data or initiate AI. It processes due schedules and persisted pending workflow work. `--once` performs one tick; it is useful for controlled verification, not continuous monitoring. SIGINT/SIGTERM request shutdown after current bounded deterministic work. Workflow state remains in mining.sqlite3.

The process must remain running on an awake host. Closing a browser does not stop it. Sleeping/shutting down the Mac does. True personal-computer independence requires a separately authorized hosted server plus observed execution while the Mac is off; that has not been verified.

A nonblocking filesystem lock prevents duplicate CLI schedulers on the same directory. Engine database leases coordinate claimed work with API execution; do not infer distributed exactly-once delivery. Run one intended scheduler and use a local persistent filesystem, not SQLite on network storage. `workflow-worker-status.json` is a real atomic loop heartbeat; it is not proof that any configured source/node/workflow succeeded. Read the persistent execution events for node outcomes.

## Candidate Docker/Compose

Files: [Dockerfile](deploy/workflows/Dockerfile), [Compose](deploy/workflows/compose.yaml), [notes](deploy/workflows/README.md). Docker was unavailable in the verified environment, so build, image health, recreation/persistence and hosted TLS remain unverified.

The candidate runs nonroot, publishes no ports, removes capabilities, uses a read-only root filesystem and bounded temporary/log resources. It receives no OpenAI credentials. It requires an explicitly selected pre-existing **isolated demo** data volume through ATLASIQ_WORKFLOW_VOLUME. No main volume is created, copied, reset or attached automatically. Validate Compose, build from the intended commit and start only in an approved test environment. Verify volume ownership, backup/restore, duplicate worker rejection, heartbeat, scheduled execution, record survival and clean shutdown before any deployment claim.

API/frontend hosting reuses the existing authenticated same-origin gateway. External access needs a confirmed domain, strong access token and actual TLS reverse proxy. The workflow worker itself has no inbound listener. Verify domain/account ownership and intended hostname before DNS changes. File preparation does not authorize purchase, live DNS changes or production deployment.

## Migration boundary and rollback

The workflow foundation currently uses SQLite and a local executable scheduler/worker. PostgreSQL/PostGIS, Redis/Celery/Beat, LangGraph, React Flow and production OIDC/RBAC remain incomplete migration targets. No unused placeholder services are presented as operational. Preserve existing compatible code until typed persistence/queue adapters, migrations, concurrency/idempotency and failure-recovery tests demonstrate replacement equivalence.

Before migration: back up the isolated ledger, test restoration, record schema/code versions, disable schedules, drain safe work and identify indeterminate external operations. Never replay completed consequential actions to recover a deployment. Rollback stops the new worker/image and restores compatible prior code and a separately validated backup as appropriate; do not overwrite current records blindly. Container rollback, encrypted off-host backup, automated retention and disaster recovery still require independent verification.
