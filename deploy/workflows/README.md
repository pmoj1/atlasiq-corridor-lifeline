# Independent workflow worker candidate

Run the local worker using the project's venv:

```sh
.venv/bin/python -m corridor_lifeline.workflow_worker --data-dir /absolute/isolated-demo-data --interval 1
```

The worker uses persisted workflow definitions/executions in that directory's mining.sqlite3. It does not launch the HTTP server, load local credentials, initialize unrelated investigation workers, collect external data or call AI. Closing the browser does not terminate it. Stopping this process, sleeping/switching off the host, or losing the filesystem does. Mac-off independence requires an authorized hosted deployment and separate verification.

`--once` ticks once and exits. SIGINT/SIGTERM request a graceful stop; the current bounded deterministic node may finish. A nonblocking OS file lock prevents two CLI schedulers using the same directory on one filesystem; database execution leases remain authoritative against API/worker overlap. Do not run SQLite over a shared network filesystem or claim multi-host distributed guarantees.

Docker/Compose are candidates and have not been built/run here. The worker publishes no network ports and receives no model credentials. Select an existing **isolated** API/demo data volume through ATLASIQ_WORKFLOW_VOLUME, confirm its ownership/backup, then use `docker compose -f deploy/workflows/compose.yaml config` and build/start in an approved test environment. No volume is automatically created or copied from the main database. The heartbeat proves recent worker-loop completion only, not current sources, executed schedules, successful nodes, tenant security or cloud readiness.

PostgreSQL/PostGIS, Redis/Celery/Beat, LangGraph and a production identity system are migration targets, not services this candidate secretly supplies. Do not add unused containers simply to make the stack appear complete. Migrate through explicit schema/adapter/backfill tests, one scheduler owner, queue idempotency and safe recovery tests before switching execution. Back up and test restore before changes; rollback stops this worker/image and restores the prior compatible code against a verified backup. No purchase, deployment or DNS change is authorized by these files.
