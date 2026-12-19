# AtlasIQ operations runbook (prepared, not executed)

**Status:** reviewable local operations document, 18 December 2026. **No
deployment, backup, restore, rotation, alert configuration or cloud mutation
was performed for this document.** It describes the system as implemented in
the reviewed source and separates observed behavior from proposed procedure.

**Not a production-readiness or compliance certificate.** Commercial and
customer-data release remains blocked by the gates in
[CONTINUATION-ACCEPTANCE.md](agent-team/CONTINUATION-ACCEPTANCE.md). This
runbook does not approve real customer operational data, spending, offsite
storage or retention periods. Each numbered gate is tracked in
[Open decisions and gates](#10-open-decisions-and-gates).

Related evidence:

- [Render runtime and preparation contract](../deploy/render/README.md) and
  [render.yaml](../deploy/render/render.yaml)
- [Desktop/cloud release record](desktop-cloud-release.md) and
  [deployment audit](cloud-desktop-deployment-audit.md)
- [Backup/history continuation](agent-team/backup-history-continuation.md) and
  [independent backup review](agent-team/reviews/backup-independent-review.md)
- [Pilot API wiring](pilot-api-wiring.md) (tenant isolation and the Wave 2-A
  site-reading deletion route) and [pilot portal](pilot-portal.md)
- [Pilot claims register](pilot-claims-register.md)

Conventions: `$CLOUD_ORIGIN` is the exact deployed HTTPS origin (for example
the provider hostname of the one service) and `$ATLASIQ_DATA_DIR` is the
persistent data directory. Never paste real tokens, keys, passwords, session
cookies or customer values into shell history, tickets, screenshots or these
docs. Replace `curl` bodies with values read from your secret manager at the
time of use.

---

## 1. Service topology and trust boundaries (as implemented)

| Layer | Implemented behavior | Source evidence |
| --- | --- | --- |
| Hosting | One Render web service, Singapore, plan `0.5c-512mb`, `numInstances: 1`, one 1 GB disk mounted at `/var/data`, `autoDeployTrigger: "off"`, health check path `/api/health`. No autoscaling, replicas, shared network filesystem or multi-region failover. | `deploy/render/render.yaml` |
| Container | `python:3.12-slim`, dependencies from `requirements-platform.lock`, container `HEALTHCHECK` calls `/api/health` on loopback. Runs as root only to create/chown `/var/data/atlasiq` (0700) and drop to UID/GID `10001`; rejects symlinked ancestors and arbitrary root bootstrap paths. | `deploy/render/Dockerfile`, `corridor_lifeline/cloud_server.py` (`prepare_data_directory`) |
| Process | Single `corridor_lifeline.cloud_server` entry. Starts one `MiningService`, a `ThreadingHTTPServer` bound to `0.0.0.0:$PORT` (default 10000), and supervised daemon threads. If the HTTP loop or workflow thread exits, the runtime records a failure, stops and returns nonzero so the platform restarts it. SIGTERM/SIGINT request listener shutdown and cleanup. | `cloud_server.py` (`run_cloud`) |
| In-process workers | Chief of Staff, live-agent scheduler, Chief post-run observer, the weather/forecast monitor (enabled at cloud start), and the global-intelligence, hazard-intelligence, open-operations and news-intelligence collectors. Workflow CLI scheduler runs in a same-process thread against the same directory. | `cloud_server.py`; `mining_server.py` |
| Singleton guards | `.cloud-server.lock` (`flock`) rejects a second cloud HTTP owner on the same data directory. `.workflow-worker.lock` limits the workflow scheduler. Do not run a second API process or manual `workflow_worker` against the same directory. | `cloud_server.py` (`cloud_lock`), `workflow_worker.py` (`worker_lock`) |
| HTTP gateway | stdlib `ThreadingHTTPServer`; Host allowlist (loopback host:port plus the configured public origin netloc); same-origin `Origin` plus `X-AtlasIQ-Token` CSRF header on `POST`/`DELETE`; JSON and body-size bounds; shared rate limits. | `mining_server.py` (`valid_host`, `do_POST`, `do_DELETE`) |
| Demo identity | One shared `ATLASIQ_ACCESS_TOKEN` (≥32 chars enforced by cloud config) exchanged at `POST /api/login` for an in-process 8 h `atlasiq_session` cookie. Shared token gates legacy demo routes (`/office/`, `/api/mining/*`, `/api/v1/*`, replays, workflow SSE). No per-user identity, roles or tenant separation inside the demo workspace. Sessions are lost on restart. | `cloud_server.py` (`load_config`), `mining_server.py` |
| Pilot identity | Separate per-user accounts in `auth.sqlite3` (PBKDF2-HMAC-SHA256, 600,000 iterations; hashed session tokens; 12 h TTL; 5-failure/15-minute lockout; IP login limiter) and tenant-scoped readings in `pilot.sqlite3`. `POST /api/pilot/login` sets `atlasiq_pilot_session` (HttpOnly, SameSite=Strict, Secure on HTTPS). Shared token cookie does not authorize `/api/pilot/*`. Any pilot cookie fails closed (`401`) on legacy demo routes. | `tenant_auth.py`, `pilot_data.py`, `mining_server.py` |
| Public surfaces | `/api/health`, `/`, `/mining`, `/pilot`, `/pilot/` login shell and the static asset allowlist are served without a session. Pilot/admin data always requires a pilot session; demo data APIs require the shared-token session. | `mining_server.py` (`do_GET`) |
| Persistent state | Under `$ATLASIQ_DATA_DIR` (`/var/data/atlasiq` in cloud): three SQLite stores `mining.sqlite3` (demo assessments/approvals/investigations, workflow, Chief, live-agent records), `auth.sqlite3` (tenants, users, sessions, `auth_audit`) and `pilot.sqlite3` (`pilot_readings`, `pilot_audit`); plus JSON state/caches `weather-monitor.json`, `global-intelligence.json`, `hazard-intelligence.json`, `open-operations.json`, `news-intelligence.json`, `workflow-worker-status.json`; lock files. Directory mode 0700, service umask 077. | `mining_server.py` (`MiningService.__init__`), `cloud_server.py`, `workflow_worker.py`, `pilot_data.py`, `tenant_auth.py`, `pilot-api-wiring.md` |
| Secrets | `ATLASIQ_ACCESS_TOKEN`, `OPENAI_API_KEY`, `OPENAI_MODEL`, `ATLASIQ_CLOUD_AUTO_AI`, `ATLASIQ_CLOUD_DAILY_ATTEMPTS` are Render environment variables / secret manager. Cloud entrypoint never loads a Mac credential file. No secret belongs in the repository. | `deploy/render/README.md`, `cloud_server.py` |
| Outbound | Public source/forecast feeds collected by in-process workers; optional OpenAI API calls only when model access is configured and enabled. No external operational dispatch, order, payment or message action is implemented. | `mining_server.py`, `mining_live_agents.py`, `deploy/render/README.md` |

Trust boundaries, in one sentence each:

- **Internet → gateway:** only Host-allowed HTTPS traffic through the provider
  proxy reaches the listener; the shared token is a controlled-demo gate, not
  enterprise identity.
- **Browser → pilot data:** tenant comes only from the server-side session;
  URL/query/body tenant selectors are ignored or rejected; foreign and missing
  records return the same `404` shape.
- **Container → disk:** the service user owns only `/var/data/atlasiq`; all
  state and lock files live there; no secret is written to disk by the cloud
  entrypoint.
- **Process → third parties:** only configured model credentials can incur
  paid usage; the daily attempt cap counts failures and is not a monetary
  budget.

---

## 2. Version identification (SHA verification)

There is **no `/api/version` route or build SHA embedded in `/api/health`** in
the current code. Verify the deployed revision with the records below instead;
adding a version endpoint is an open decision.

```sh
# Local reviewed checkout
INTENDED_COMMIT=REPLACE_WITH_REVIEWED_COMMIT_SHA
git rev-parse HEAD
git rev-parse 'HEAD^{tree}'

# Served static asset fingerprint (compare with the intended commit)
git show "$INTENDED_COMMIT":corridor_lifeline/dashboard_assets/atlas-glass.css | sha256sum
curl -fsS "$CLOUD_ORIGIN/assets/atlas-glass.css" | sha256sum
```

- Record the Render deployment ID, commit SHA and status from the Render
  dashboard/API together with the checks above. Do not rely on the historical
  SHA in `docs/desktop-cloud-release.md`; the platform record is authoritative
  for what is live now.
- `sha256sum` on macOS is `shasum -a 256`. Asset comparison proves the served
  static file matches the commit; it does not prove every Python module or
  container layer matches. Provider build logs plus commit SHA are the primary
  code-identity evidence.
- **Unverified:** Render dashboard/API access, build-log retention and whether
  in-container `git` metadata exists for an on-host check. Confirm before the
  first deployment.

---

## 3. Start, health and readiness checks

### 3.1 Start (procedure only; not run here)

Cloud start is performed by the platform from the Docker image. A local
rehearsal of the same application uses a loopback-only server:

```sh
# Local only. Use the project's Python interpreter with dependencies installed.
export ATLASIQ_DATA_DIR="$PWD/output/rehearsal-private"   # never a real customer path
python -m corridor_lifeline.mining_server --host 127.0.0.1 --port 8780
```

- Non-loopback start requires a ≥32-char `ATLASIQ_ACCESS_TOKEN` and an HTTPS
  `ATLASIQ_PUBLIC_ORIGIN`; use a TLS reverse proxy. Do not expose the stdlib
  server directly.
- Cloud startup fails closed (exit 2, no services started) on invalid origin,
  token, port, data-directory permissions, duplicate cloud lock or an
  auto-AI policy without model variables.
- Local startup keeps the desktop behavior that pauses paid automation after
  restart. Cloud behavior depends on the actual `ATLASIQ_CLOUD_AUTO_AI` value.

### 3.2 Checks and exactly what each proves

Run against the deployed origin (or `http://127.0.0.1:8780` locally). These are
read-only and anonymous.

```sh
# 1. HTTP process answers (Host must be the configured origin)
curl -fsS -w '\nHTTP %{http_code}\n' "$CLOUD_ORIGIN/api/health"
# Expected: {"service": "AtlasIQ mining demo", "status": "ok", "mode": "synthetic"}

# 1b. Readiness of the SQLite stores this process serves (A14)
curl -fsS "$CLOUD_ORIGIN/api/ready"
# Expected: {"service":"AtlasIQ","status":"ready","mode":"pilot"|"synthetic","checks":{...}}
# Pilot-only mode: auth_store ok, pilot_store ok, ledger not_checked; demo also checks ledger.

# 2. Protected dashboard is gated without a session
curl -sS -o /dev/null -w 'office HTTP %{http_code}\n' "$CLOUD_ORIGIN/office/"
# Expected: 401

# 3. Demo data API is gated
curl -sS -o /dev/null -w 'network HTTP %{http_code}\n' "$CLOUD_ORIGIN/api/mining/network"
# Expected: 401

# 4. Pilot session route is gated
curl -sS -o /dev/null -w 'pilot HTTP %{http_code}\n' "$CLOUD_ORIGIN/api/pilot/session"
# Expected: 401

# 5. Foreign Host is refused
curl -sS -o /dev/null -w 'foreign host HTTP %{http_code}\n' -H 'Host: foreign.example' "$CLOUD_ORIGIN/api/health"
# Expected: 403
```

| Check | What it proves | What it does **not** prove |
| --- | --- | --- |
| `GET /api/health` → 200 | Listener and HTTP handler answer with the allowed Host; platform health check passes. | SQLite open/writable, free disk space, auth correctness, collectors running, workflow scheduler alive, model budget state. |
| `GET /api/ready` → 200 `status: ready` | A14 read-only check of required tables in `auth.sqlite3` and `pilot.sqlite3` (pilot-only mode) plus the `mining.sqlite3` ledger schema in demo mode; returns 503 `not_ready` while shutting down or on failure. No writes, migrations, provider calls or paths exposed. Public, Host-validated. | Workers/collectors, source freshness, disk free space, alerting, model budget, multi-instance health or the deployed Render revision. In pilot-only mode `ledger` is intentionally `not_checked` and legacy `/api/v1/health/ready` remains 404. |
| `/office/` → 401, `/api/mining/network` → 401 | Shared-token gate rejects anonymous legacy access. A `200` here is a **critical** misconfiguration signal (for example an empty access token in a local/non-cloud run). | Pilot tenant isolation, CSRF on mutations, or that the configured token is strong/private. |
| `/api/pilot/session` → 401 | Pilot routes require a pilot session cookie. | That any account exists or that lockout/rate limits work. |
| Foreign `Host` → 403 | Host allowlist applied. | Proxy/TLS configuration upstream (verified by the platform contract, not by this probe). |
| Authenticated `/office/` and `/api/mining/live-agents` | With an operator-obtained session: demo data loads, model settings/attempt counts visible. | Real customer use, correctness of AI output, or approval for a paid call. |

**Readiness (A14, 19 Dec 2026):** `GET /api/ready` is now implemented and
read-only as described above; `/api/health` remains a process-liveness probe.
Treat a service as pilot-ready only after `/api/health` 200, `/api/ready` 200
with expected `mode`/`checks`, the pilot-only gate checks, and version checks
**plus** operator observation of storage, worker/collector timestamps,
failures, workflow heartbeat and model attempts where those surfaces are
available; in pilot-only mode legacy office/agent surfaces are intentionally
404. A `warn`/`fail` on any single check is reported as unknown/partial, never
as all-clear.

Scheduler/collector identities are not the same as paid activity: an alive
scheduler waiting for changed evidence is not an actively reasoning model.

---

## 4. Deployment procedure (documented sequence; not executed)

`autoDeployTrigger` is `off`; every production change is an explicit operator
action. This procedure is a **proposal for a separately authorized release**.
Prerequisites are the gates in section 10, at minimum an approved change
window, a verified backup, and an independent review of the exact commit.

**Prechecks**

1. Founder/lead authorization recorded for this exact commit and window.
2. Exact commit/tree identified locally (`git rev-parse HEAD`, `HEAD^{tree}`)
   and in CI; required CI checks green; independent review recorded.
3. Confirm `deploy/render/render.yaml` still has one instance, `autoDeployTrigger:
   "off"`, expected disk size, and the intended `ATLASIQ_CLOUD_AUTO_AI` /
   `ATLASIQ_CLOUD_DAILY_ATTEMPTS` policy. Do not change model policy silently.
4. Confirm Render environment variable names are present without printing
   values; confirm `OPENAI_MODEL` is configured if auto-AI is `true`.
5. Confirm persistent disk headroom and that the previous known-good deployment
   ID is recorded.
6. **Backup first** (section 5): a verified snapshot set of all three SQLite
   stores plus JSON state, retained in a destination outside the Render disk,
   with receipts, SHA-256 values and an approved offsite copy. If backup cannot
   be completed and verified, stop the deployment.
7. Note that deployment restarts the process: in-process sessions expire,
   browser/demo users must sign in again; model monitoring re-enables only if
   `ATLASIQ_CLOUD_AUTO_AI=true`; in-flight provider attempts may become
   indeterminate and are conservatively retained.

**Deploy**

8. Trigger a manual deploy of the exact reviewed commit on the one existing
   service (Render dashboard/API or equivalent platform control). Do not enable
   auto-deploy, do not scale instances, do not delete or recreate the disk.
9. Watch the build and deploy until the platform reports live; record the
   deployment ID, commit SHA and timestamps (UTC and AWST).

**Smoke (immediately after live)**

10. Run section 3.2 checks and version checks (section 2).
11. Sign in with the operator's authorized account only; confirm `Secure`;
    `HttpOnly`; `SameSite=Strict` flags on the cookie, a rejected foreign-origin
    mutation (`403`), and that `/pilot` login/tenant-scoped views work if pilot
    routes are in scope for this release.
12. Inspect the authenticated dashboard: collectors' last timestamps and
    failures, Chief/observer state, workflow heartbeat, daily model attempt
    count and enabled/paused state. Do not enable or reset usage merely to make
    activity appear.
13. Confirm existing saved assessments, Chief history, workflow records and
    model attempt counters survived the restart. No paid model call is part of
    routine smoke; any authorized paid check must be explicitly approved and
    its receipts retained.
14. Close the desktop client and confirm new cloud records appear
    independently (Mac-off check), if the release claims background operation.
15. Record smoke evidence (commands, status codes, timestamps, deployment ID,
    any failures). On any failed gate, stop and roll back (section 4.1).

### 4.1 Rollback (documented; not executed)

Rollback is to the **previous known-good deployment ID plus its compatible
tested backup**. Rollback reference: `deploy/render/README.md` ("For rollback,
retain the prior reviewed image/revision and a compatible tested backup. Stop
the new runtime before restoring data. Do not delete the disk to roll back
code.").

1. Declare the rollback decision and record why; freeze further writes/deploys.
2. Redeploy the previous known-good commit/deployment ID explicitly. Do not
   roll back code by deleting the disk.
3. If schema or data was changed incompatibly by the new release, stop the
   runtime and restore the pre-deployment snapshot set to a **new** directory
   on the disk (section 6), verify it (section 6.4), then point
   `ATLASIQ_DATA_DIR` at the verified directory and redeploy the previous
   commit. Keep the failed directory untouched as evidence until the incident
   record says otherwise.
4. Re-run section 3.2 and section 4 smoke checks; record actual results and
   any data loss window.
5. **Unverified:** whether schema changes in any release are backward
   compatible, how long Render retains previous deploys for instant rollback,
   and how to change `ATLASIQ_DATA_DIR` without a redeploy. Confirm per
   release, not from this document.

---

## 5. Backup

### 5.1 What to back up

Back up the **complete application data directory as one logical set**:

| Item | Path under `$ATLASIQ_DATA_DIR` | Why |
| --- | --- | --- |
| Demo/agent/workflow ledger | `mining.sqlite3` | Assessments, approvals, investigations, Chief, live-agent records and settings, workflow definitions/executions/artifacts/approvals. |
| Auth store | `auth.sqlite3` | Tenants, users (password hashes), sessions, `auth_audit`. Required to keep pilot logins and audit trail consistent with `pilot.sqlite3`. |
| Pilot store | `pilot.sqlite3` | `pilot_readings`, `pilot_audit`. Must be restored with `auth.sqlite3` from the same snapshot set. |
| JSON state/caches | `weather-monitor.json`, `global-intelligence.json`, `hazard-intelligence.json`, `open-operations.json`, `news-intelligence.json`, `workflow-worker-status.json` | Latest recorded collector/monitor state and workflow heartbeat. Caches are partly reconstructible, but timestamps and provenance should be preserved. |
| Lock files | `.cloud-server.lock`, `.workflow-worker.lock` | **Not** backed up. Never restore locks; a fresh runtime recreates them. |

- Confirm the actual file list with a read-only directory listing on the
  authorized host at backup time. Do not assume the list above is exhaustive
  across future releases.
- Exclude secrets/configuration (`ATLASIQ_ACCESS_TOKEN`, `OPENAI_API_KEY`,
  model configuration): they live in the platform secret manager, not in the
  data directory, and must not be copied into backup artifacts.
- **A Git repository bundle, DMG or source archive is not an application-data
  backup.** It cannot restore tenants, readings, audit rows, agent history or
  workflow state.

### 5.2 Consistent snapshot using the existing helper

**Preferred coherent pilot-set helper (A14, 19 Dec 2026):** `python -m
corridor_lifeline.pilot_backup backup --data-dir <data-dir> --backup-dir
<new-directory>` snapshots `pilot.sqlite3` and `auth.sqlite3` (required) plus
`mining.sqlite3` when present, all from one invocation, via SQLite's online
backup API. It requires a new destination directory, integrity-checks and
hashes each file, writes a mode-0600 `manifest.json` with structural metadata
only (`encrypted: false`; no emails/passwords/readings/audit rows) and cleans up
partial output on ordinary failure (`SnapshotPublishedError` keeps the verified
published file and exits nonzero, inspect before retrying). Restore through
`python -m corridor_lifeline.pilot_backup restore --backup-dir <snapshot-dir>
--target-dir <new-isolated-directory>` verifies hashes/integrity before
creating anything and refuses existing targets. Exact commands, synthetic
restore proof and limits are in
[ops-monitoring-runbook.md](ops-monitoring-runbook.md#5-backups--what-exists-and-what-is-not-backed-up);
snapshots are still unencrypted and no automated/cloud backup is implemented.
For a coherent set, quiesce/suspend writers while the snapshot command runs;
the helper does not stop the service.

The single-file entry point is `python -m corridor_lifeline.mining_admin
backup --database <source.sqlite3> --file <new-target.sqlite3>`. It delegates
to `corridor_lifeline.sqlite_backup.backup_database`, which uses SQLite's
online backup API, verifies structural integrity (`PRAGMA integrity_check`),
writes a private mode-0600 temporary copy, fsyncs it, publishes with an atomic
no-clobber hard link, then fsyncs the directory. It refuses existing targets,
sidecars and dangling symlinks. Its JSON receipt is `path`, `sha256`,
`integrity`, `encrypted: false`.

**Important properties and limits**

- The helper snapshots **one SQLite database at a time**. Running it
  sequentially against a live service gives individually consistent snapshots
  but **not atomic cross-database consistency**: writes can land between the
  three snapshots. For a coherent restore of `pilot.sqlite3` and
  `auth.sqlite3` (and demo/workflow state) the proposed approach is to quiesce
  writers for the snapshot set: suspend the service via an approved maintenance
  action or run from an approved one-off job/offline copy, then run all three
  helpers back-to-back. **The quiesce mechanism on Render is unverified** (see
  gate 2).
- Do not copy live `-wal`/`-shm` files by hand; use the helper (it includes
  committed pages and excludes an open writer's uncommitted transaction).
- Snapshots are **not encrypted**. The receipt says `encrypted: false`.
  Encryption at rest and in transit to offsite storage must be provided by the
  chosen storage/key procedure (gate 3) before real pilot data exists.
- If a command raises `SnapshotPublishedError`, the verified target **exists**
  and must not be deleted or blindly retried; inspect the reported outcome
  flags and hash. A nonzero exit in this case does not mean no snapshot exists.
- The helper bounds backup progress with a 30 s default `timeout_seconds`;
  `mining_admin` does not expose a `--timeout` CLI flag. That deadline does
  not bound integrity checking or total CLI time.

Concrete local/destination commands (copy-paste; use an approved private
filesystem path with space for the copies; never point at a customer database
without authorization):

```sh
set -euo pipefail
# Set these for the authorized host or offline rehearsal copy.
export ATLASIQ_DATA_DIR=/var/data/atlasiq          # cloud service directory
export BACKUP_ROOT=/secure/backup/atlasiq           # NOT on the 1 GB Render disk
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
export DEST="$BACKUP_ROOT/$STAMP"
mkdir -p "$DEST"

# Preferred: service writers quiesced/suspended for the duration of this block.
for DB in mining auth pilot; do
  python -m corridor_lifeline.mining_admin backup \
    --database "$ATLASIQ_DATA_DIR/$DB.sqlite3" \
    --file "$DEST/$DB.sqlite3" | tee "$DEST/$DB.receipt.json"
done

# JSON state/caches (not SQLite): copies are point-in-time, not transactional.
for F in weather-monitor.json global-intelligence.json hazard-intelligence.json \
         open-operations.json news-intelligence.json workflow-worker-status.json; do
  if [ -f "$ATLASIQ_DATA_DIR/$F" ]; then cp -p "$ATLASIQ_DATA_DIR/$F" "$DEST/$F"; fi
done

chmod 700 "$DEST" && chmod 600 "$DEST"/* 2>/dev/null || true
```

- `set -euo pipefail` is required: without pipefail, `helper | tee` would hide
  a failed helper behind tee's exit status and the loop could continue after a
  failed snapshot. A failed helper may leave an empty `*.receipt.json`; treat
  that as failure, stop the backup set, and do not proceed to deployment or
  claim a verified snapshot.
- Check each receipt shows `"integrity": "ok"`, a non-empty `sha256`, and
  `"encrypted": false`. Record the receipt JSON as evidence. The backup receipt
  does not include a table count; obtain `table_count` only from
  `verify_database` during verification/rehearsal if needed.
- `mining_admin` imports `mining_server` (stdlib plus project modules), so run
  it with an interpreter/environment where the project imports work.
- If `ATLASIQ_DATA_DIR` is on the Render disk only, an external operator cannot
  use the helper unless an approved in-container shell/one-off job or provider
  disk snapshot flow exists. **Unverified** (gate 2). Do not claim the commands
  above have been run on Render.

### 5.3 Offsite, encrypted storage and key ownership (proposed)

- **Encryption in transit and at rest:** upload snapshot sets only over TLS to
  an approved encrypted object store or encrypted archive; avoid unencrypted
  email, chat or tickets. Prefer client-side encryption before upload so the
  storage provider does not hold plaintext SQLite.
- **Key ownership:** encryption keys are held outside the repository and
  outside the backup bucket, in an externally managed secret/key vault.
  At least two authorized custodians (founder plus approved delegate) are
  needed for recovery; record key identifier, rotation date and recovery
  procedure without storing key material in this repo.
- **Access:** least-privilege write from backup job, separate read/restore role,
  logging enabled, no shared credentials.
- **Residency:** choose storage region consistent with the pilot's disclosed
  data-residency commitments; hosting/backup residency is still an open
  commercial gate.
- **Never** store encryption passphrases, tokens or provider keys in this
  repository, in backup receipts, in tickets or in shell history.

### 5.4 Schedule, retention and targets (all proposed; founder approval required)

| Item | Proposed value | Basis / status |
| --- | --- | --- |
| Full snapshot set (3 DBs + JSON state) | Daily, plus before every deployment and before any destructive maintenance | Pilot write volume is manual/CSV ingest and agent records; daily limits worst-case loss to 24 h. Needs founder approval. |
| Secondary/incremental set | Optional 6-hourly if pilot usage grows | Revisit after measuring actual write volume. |
| Local retention on/near host | Do not rely on the 1 GB Render disk for retention | Same disk failure loses both live data and copies. |
| Offsite retention | Proposed 7 daily, 4 weekly, 3 monthly; hard-delete after expiry with recorded confirmation | Proposed only; must align with customer retention/deletion commitments and privacy terms (gate 6). |
| **RPO target (proposed)** | ≤ 24 h (worst case since last verified snapshot set) | 6 h if 6-hourly backup is approved. Not yet measured. |
| **RTO target (proposed)** | ≤ 4 h for pilot service restoration from a verified snapshot set | Includes incident decision, new-path restore, verification, cutover. Not yet measured; cross-database skew may extend effective recovery of auth↔pilot consistency. |
| Backup verification | Integrity check on every snapshot (helper) + periodic offsite restore rehearsal (section 6) | Rehearsal cadence proposed monthly for pilot, after changing backup tooling, and before go-live. |

No schedule, retention job, encryption or offsite copy is implemented in this
repository; section 5.2 only documents helper commands.

### 5.5 Evidence to record per backup

Record outside the repo in the approved operations log (no customer data):

- UTC timestamp, operator, host/service and commit SHA being run.
- Source `$ATLASIQ_DATA_DIR`, whether writers were quiesced (and how), and the
  exact file list with sizes.
- For each SQLite receipt: path, `sha256`, `integrity`, `encrypted` flag and
  helper exit code; any `SnapshotPublishedError` outcome flags and cleanup
  status. (`table_count` is not part of the backup receipt; record it only if
  `verify_database` is run separately during verification/rehearsal.)
- Destination/offsite object identifier, encryption key identifier (not the
  key), upload confirmation and expiry/retention date.
- Result: success, failure, or partial with named gaps.

---

## 6. Restore rehearsal (proposed; synthetic drill is not production recovery)

The completed work in
[backup-history-continuation.md](agent-team/backup-history-continuation.md) is
a **local synthetic drill** using generated fixtures. It verified helper
behavior (20 focused tests) but did not restore production data, run a
production drill, stop or restart a production service, measure real RPO/RTO,
or test hardware/power loss. Do not cite it as production recovery evidence.

### 6.1 Rules

- Restore **only to a NEW, empty target path**; never overwrite a live SQLite
  file. The helper and CLI refuse existing targets.
- Rehearse with synthetic fixtures in the local repository context. A rehearsal
  against real pilot data requires explicit founder/lead authorization, an
  authorized environment, approved handling of the restored copy, and a
  recorded destruction date for the rehearsal copy.
- Restore **all three SQLite stores from the same snapshot set** and verify
  together; restoring one store alone excludes the others and may make
  `pilot.sqlite3` unusable with a mismatched `auth.sqlite3`.
- Do not restore JSON state over a newer live directory during a drill; verify
  it separately by reading it.

### 6.2 Steps (synthetic or authorized rehearsal)

```sh
set -euo pipefail
# Choose a brand-new rehearsal directory and a fresh target path.
export REHEARSAL=/secure/rehearsal/$(date -u +%Y%m%dT%H%M%SZ)
SNAP=/secure/backup/atlasiq/REPLACE_WITH_VERIFIED_SNAPSHOT_STAMP   # verified snapshot set

# Preferred coherent set restore (A14): verifies manifest hashes/integrity and
# refuses any existing target directory.
python -m corridor_lifeline.pilot_backup restore \
  --backup-dir "$SNAP" --target-dir "$REHEARSAL"
python scripts/ops_check.py --data-dir "$REHEARSAL"

# Single-file fallback (use a separate empty directory; restore all three from
# the same snapshot set):
# mkdir -p "$REHEARSAL"
# for DB in mining auth pilot; do
#   python -m corridor_lifeline.mining_admin restore \
#     --database "$REHEARSAL/$DB.sqlite3" \
#     --file "$SNAP/$DB.sqlite3" | tee "$REHEARSAL/$DB.restore-receipt.json"
# done
```

`set -euo pipefail` stops on the first failed restore instead of letting tee
mask it. Stop and report partial restore output; do not start a service against
an incomplete rehearsal set.

The CLI uses the same helper for restore, verifies the restored copy's
integrity, refuses existing targets, and reports the restored `sha256`,
`integrity` and `encrypted: false`.

### 6.3 Verify restored copies (read-only)

```sh
python - "$REHEARSAL" <<'PY'
import sys
from pathlib import Path
from corridor_lifeline.sqlite_backup import verify_database
root = Path(sys.argv[1])
for name in ("mining.sqlite3", "auth.sqlite3", "pilot.sqlite3"):
    print(name, verify_database(root / name))
PY
```

- `integrity: ok` and a table count are **structural** checks, not
  application-semantic validation. Empty or wrong-schema databases can pass.
- For an authorized production rehearsal, also start an **isolated** instance
  against the rehearsal directory on a loopback-only port (never the live
  data directory or public port), sign in with a non-customer test account or
  authorized pilot account, and verify: demo dashboard loads; pilot session,
  sites, readings, runway and export return expected counts; audit rows exist;
  workflow heartbeat appears; no writes are directed at the live directory.

```sh
ATLASIQ_DATA_DIR="$REHEARSAL" python -m corridor_lifeline.mining_server \
  --host 127.0.0.1 --port 8791
# In another terminal (same-origin sign-in uses the CSRF token embedded in the
# served HTML; obtain it per session, never reuse or log real credentials).
curl -fsS -o /dev/null -w 'rehearsal health HTTP %{http_code}\n' http://127.0.0.1:8791/api/health
curl -sS -o /dev/null -w 'rehearsal office HTTP %{http_code}\n' http://127.0.0.1:8791/office/
```

### 6.4 Production cutover (separate authorized procedure; unverified)

Real recovery requires: stop the running service or put it in maintenance;
preserve the failed data directory as evidence; restore the snapshot set to a
new directory on the disk; verify (6.3); point `ATLASIQ_DATA_DIR` at the
verified directory; redeploy/restart; run section 3.2 and 4 smoke checks; record
the actual data-loss window (RPO achieved) and elapsed recovery time (RTO
achieved). How the platform lets an operator run the helper/restore inside the
environment and switch `ATLASIQ_DATA_DIR` is **unverified** (gate 2/4).

### 6.5 Evidence to record per rehearsal

UTC start/end timestamps and actual elapsed time; operator; snapshot set
identifiers and hashes; restore target paths; restore receipts; structural
verification output; application checks with observed results; discrepancies
(missing tables, cross-database skew, failed login, stale timestamps);
cleanup/destruction of the rehearsal copy (time, method, actor); deviations
from the proposed RPO/RTO.

---

## 7. Monitoring and alerts

No built-in alert transport, paging, 5xx metric or external uptime monitor is
configured in the repository. The table below defines **proposed** signals and
owners; wiring them requires approved tooling and credentials outside this
repo.

| Signal | Source / how to check | Proposed trigger | Owner placeholder (to be named) | Status |
| --- | --- | --- | --- | --- |
| Service health | External poll of `GET $CLOUD_ORIGIN/api/health` (expects 200 with expected JSON) | 2–3 consecutive failures or non-200 over ≥2 min | On-call operator | Not configured |
| Auth gate regression | Anonymous `GET /office/` and `/api/pilot/session` (expect 401) | Any 200 or 5xx on `/office/` | On-call operator | Not configured; **critical** if 200 |
| Disk space | Render disk metric for `/var/data` (1 GB) or host `df -h /var/data` | Warn at ≥80% used; page at ≥90% | Founders/platform owner | Not configured; health endpoint does not detect this |
| Backup success | Backup job exit code + receipts (`integrity: ok`, non-empty sha256) + offsite upload confirmation | Any missed run, nonzero exit, missing receipt, missing offsite object, or `SnapshotPublishedError` | Backup owner | Not implemented |
| Backup restore drill | Periodic rehearsal record | Missed monthly drill or failed verification | Backup owner | Not implemented |
| Login failures / lockouts | `auth_audit` events `login_failed`, `login_locked`, `login_succeeded`, `tenant_access_denied` in `auth.sqlite3` (read-only) | Sudden increase in failures/lockouts or any `tenant_access_denied` spike | Security/on-call | Not configured |
| HTTP 5xx | Platform request logs (e.g., Render logs) for 5xx/503 | Any sustained 5xx, especially storage-unavailable 503 | On-call operator | Not configured |
| Collector staleness | Authenticated office/agent view; JSON state files' timestamps (`weather-monitor.json`, `global-intelligence.json`, `hazard-intelligence.json`, `open-operations.json`, `news-intelligence.json`) | A collector past its expected interval without a fresh timestamp, or repeated failures | On-call operator | Not configured; stale/missing must be reported as unknown, never all-clear |
| Workflow heartbeat | `workflow-worker-status.json` (`status`, `checked_at`, `last_successful_tick_at`) | `status` not `running` or heartbeat older than expected interval | On-call operator | Not configured |
| Model budget / policy | Authenticated `/api/mining/live-agents` and agent dashboard; `ATLASIQ_CLOUD_AUTO_AI`/`ATLASIQ_CLOUD_DAILY_ATTEMPTS` in Render config | Unexpected enabled state, cap change, attempts exhausted, repeated failures (each counted) | Founder (budget owner) | Visible in app; no alerting |
| TLS/hostname | External HTTPS probe with certificate validation (never disable validation) | Certificate expiry or mismatch | Platform owner | Not configured |

Example read-only login-failure query (authorized host only; uses SQLite
read-only URI; no writes, no credential values):

```sh
python - "$ATLASIQ_DATA_DIR/auth.sqlite3" <<'PY'
import sqlite3, sys
from pathlib import Path
uri = Path(sys.argv[1]).resolve(strict=True).as_uri() + "?mode=ro"
with sqlite3.connect(uri, uri=True) as db:
    for row in db.execute(
        "SELECT event, COUNT(*) FROM auth_audit "
        "WHERE at >= strftime('%Y-%m-%dT%H:%M:%S', 'now', '-1 day') "
        "GROUP BY event ORDER BY event"):
        print(row[0], row[1])
PY
```

`at` values are ISO-8601 with offsets/microseconds; the string comparison is
approximate, so verify the stored format before depending on it. Prefer the
authenticated tenant audit view for exact per-tenant audit records.

Owner/on-call placeholders to be filled by the founder before any pilot:
primary on-call, backup on-call, backup owner, security incident owner,
founder/budget approver, escalation contact and response-time expectation. No
names or contact details are invented here.

---

## 8. Incident response

General rules: preserve evidence first (copy logs/state/files to an approved
private location; do not edit databases in place), never paste secrets or
customer data into tickets or chat, and never claim recovery until verification
in section 6.3 succeeds. Commands below are references; **rotation, deletion
and direct database manipulation require founder/lead authorization** and
should be recorded in the incident log.

### 8.1 Suspected credential exposure

Applies to `ATLASIQ_ACCESS_TOKEN`, `OPENAI_API_KEY`, pilot passwords, session
cookies/tokens, or cloud account credentials.

1. **Contain:** do not repeat the secret; stop any artifact sharing. If the
   shared workspace token is exposed, rotate it immediately.
2. **Rotate `ATLASIQ_ACCESS_TOKEN`:** generate a new random secret (≥32 chars)
   in the Render secret manager, save, and redeploy/restart the service. This
   invalidates in-process `atlasiq_session` cookies. Record time and deployment
   ID; do not print the value.
3. **Rotate `OPENAI_API_KEY`:** revoke/rotate at the provider console, update
   the Render secret, redeploy. Review provider usage/billing for unauthorized
   calls; if automatic AI was enabled, consider setting
   `ATLASIQ_CLOUD_AUTO_AI=false` and redeploying while investigating (this is
   a deployment-policy change, not an in-app pause).
4. **Pilot sessions/credentials:** no admin CLI exists for bulk session
   revocation or password reset (only `pilot_admin create-tenant/create-user`).
   Proposed immediate containment for an authorized operator with DB access:
   stop the service, take a verified backup, then mark `sessions.revoked=1` in
   `auth.sqlite3` via a reviewed one-off script and restart. Password reset for
   an existing user is not implemented; provisioning a new account or a
   reviewed script is required. Treat as gate 8.
5. **Preserve evidence:** `auth_audit` (login/lockout/access-denied events),
   Render access/deploy logs, and provider usage records. Do not delete audit
   rows.
6. **Assess:** which sessions/tenants/data could be accessed; founder decides
   notification duties. This runbook does not provide legal advice.

### 8.2 Suspected data loss or corruption

1. Stop writes / suspend the service if data is still being damaged; do not
   run destructive repairs on the live directory.
2. Preserve the current data directory and disk state as evidence.
3. Identify the newest **verified** snapshot set that predates the loss
   (section 5.5 receipts and offsite objects).
4. Restore to a new directory and verify (section 6); perform cutover only
   after verification and approval.
5. Record actual data-loss window and recovery time; update the incident log.

### 8.3 Suspected cross-tenant exposure (pilot)

1. Preserve `pilot_audit` and `auth_audit`; identify the exact window, routes
   and tenants involved.
2. Contain by rotating the workspace token if exposed, revoking pilot sessions
   (see 8.1 step 4), and pausing affected pilot access if necessary.
3. Do not delete evidence; founder decides customer notification and any
   containment disclosure.
4. Fix, add a regression test, and obtain independent review before resuming;
   `/api/pilot/*` isolation is covered by `docs/agent-team/reviews/` evidence,
   but a live incident requires fresh verification.

### 8.4 Upstream/provider outage

- **Public feeds/forecast providers:** collectors will show errors or stale
  timestamps. The product rule is to keep missing/stale data visible as unknown
  or incomplete; never present an outage as all-clear. No action may invent
  data or refresh verification timestamps. Record affected sources and times.
- **OpenAI/provider:** failed attempts count toward the daily allowance; do
  not reset the cap or raise it to mask an outage. Deterministic features
  continue without model access. If cost/abuse is a concern, set
  `ATLASIQ_CLOUD_AUTO_AI=false` and redeploy (policy change).
- **Render hosting outage:** single-instance, single-region design means no
  automatic failover. Data persists on the attached disk; wait for provider
  recovery, then verify state and run section 3.2. Do not create a second
  instance against the same disk or move SQLite to a network filesystem.

### 8.5 Disk full

1. Writes can fail (routes return `503` storage-unavailable; `/api/health` may
   still return `200`). Treat possible partial writes carefully; take/verify a
   snapshot if any space can be freed safely, or preserve disk evidence.
2. Free space only by removing identified non-evidence temporary files or by an
   approved disk resize/plan change. Never delete SQLite files, `-wal`/`-shm`
   sidecars, audit rows, backups or unknown files to make room.
3. Verify `PRAGMA integrity_check` on a copy and re-run application checks
   after space is restored. Review whether any failed write returned a false
   success (routes should have returned `503`).

---

## 9. Data lifecycle: retention, deletion and offboarding

### 9.1 Retention (proposed; needs founder approval)

| Data | Where | Proposed retention | Status |
| --- | --- | --- | --- |
| Pilot readings and pilot audit | `pilot.sqlite3` | While pilot active; site readings deletable via route once merged; audit retained for the pilot term + 90 days (proposal) | No automated retention implemented |
| Pilot tenant/user/auth audit | `auth.sqlite3` | Active accounts while pilot active; offboarded tenant/auth audit retained for the pilot term + 90 days (proposal) | No automated retention; no bulk/tenant deletion route |
| Demo/workflow/Chief/agent history | `mining.sqlite3` | Demo/synthetic only; not customer data unless confirmed otherwise | No retention automation |
| Collector caches/state | JSON files | Reconstructible; retain latest per monitor as needed | Not customer data |
| Backups (offsite) | Approved encrypted storage | 7 daily / 4 weekly / 3 monthly (proposal) with recorded expiry | Not implemented |
| Exports (CSV downloads) | Customer's own systems | Outside AtlasIQ control; must be covered by customer terms | Not addressed |

No automated retention job exists. Deletion of backups at expiry must also
cover derived copies and rehearsal copies; record deletion evidence.

### 9.2 Pilot site-reading deletion (Wave 2-A route; present in reviewed source)

New route documented by the Wave 2-A owner in
[pilot-api-wiring.md](pilot-api-wiring.md):
`DELETE /api/pilot/sites/{site_id}/readings` with JSON body
`{"confirm":"<site_id>"}` matching the URL site id exactly. It requires a
valid `atlasiq_pilot_session`, Host/Origin/`X-AtlasIQ-Token` CSRF checks,
deletes **all** readings for that site within the authenticated session's
tenant in one transaction, and writes a `data_deletion` audit row in the same
transaction. Missing/mismatched confirmation returns `422` and deletes
nothing; foreign, missing or already-deleted sites return an indistinguishable
`404` with no audit side effect; storage failure returns `503` without a
confirmed deletion.

**Status caveat (verify before relying):** this route is part of the reviewed
Wave 2 integration source, but deployment and the actual deployed revision
remain unverified. Confirm the deployed origin exposes the route before using
it. It deletes rows from `pilot_readings` only: it does **not** remove prior
`pilot_audit` rows (whose reading snapshots retain the measured values and
timestamps and remain visible to tenant audit readers), `auth.sqlite3`
users/tenants/sessions/auth audit, backups or CSV exports already taken. There
is no bulk delete-all, tenant deletion, account closure, audit redaction or
user deletion route, and no per-route rate limiter beyond the session and
same-origin/CSRF checks.

Operator procedure for a deletion request (authorized, logged):

1. Confirm requester authority for that tenant and exact scope (tenant, site).
2. Verify timing and scope; disclose to the requester that prior exports and
   backups are outside the route, and that earlier audit rows retain the
   reading snapshots (including fuel/burn/reserve values and `measured_at`)
   and remain accessible via `GET /api/pilot/audit`. Obtain acknowledgement or
   an approved redaction decision before claiming erasure is complete.
3. Requester (or authorized operator) performs the `DELETE` from an
   authenticated pilot session with the same-origin CSRF header. There is no
   guided deletion button in `/pilot`; use an approved operator procedure or
   ephemeral session and never place session cookies or CSRF tokens in shell
   history, logs or repository files.
4. Verify the `200 {"status":"deleted", ...}` response and check `GET
   /api/pilot/audit` shows the `data_deletion` audit row. A repeat delete returns
   `404`; do not treat it as success.
5. Record request, scope, time, actor, result and any backup copies still
   retained (with their expiry dates), plus the audit-snapshot disclosure.

### 9.3 Tenant offboarding checklist (proposed; no route exists)

1. Confirm offboarding request and effective date.
2. Export or return customer data if required by the agreement (CSV export is
   per-site or per-tenant via `/api/pilot/export.csv`).
3. Contain access: revoke pilot sessions for tenant users (no bulk CLI today;
   needs a reviewed procedure, gate 8) and confirm no active sessions.
4. Delete tenant readings via the per-site deletion route for each site, or a
   reviewed one-off script if bulk removal is approved.
5. Remove tenant/user/auth rows only under an approved, recorded procedure;
   delete or anonymize per agreed retention. Preserve audit records as required
   until their retention expiry.
6. Expire all backup copies containing the tenant at their scheduled expiry;
   record offsite deletion when completed.
7. Record completion evidence, remaining copies and expiry dates; notify
   founder for final sign-off.

---

## 10. Open decisions and gates

Each gate must be resolved with named owner and recorded evidence before any
claim of production or customer-data readiness.

| # | Decision / gate | Owner | Acceptance evidence required |
| --- | --- | --- | --- |
| 1 | Approve production deployment of a specific release and window | Founder (with lead) | Written approval, exact commit/tree, CI + independent review, change window, smoke results |
| 2 | Choose backup execution path on Render (one-off job, in-container shell or approved provider disk snapshot) including how writers are quiesced for a coherent three-database set | Lead/operator with founder | Documented, tested path run on a non-production copy first; verified snapshot set receipt and restore |
| 3 | Offsite encrypted storage, key ownership/custodians, access separation and residency | Founder | Chosen storage/key architecture, proof-of-concept backup/restore with encryption, access and key-recovery procedure |
| 4 | Production restore rehearsal: approved environment, authorization, measured RPO/RTO against proposed targets | Lead/operator with founder | Rehearsal record from section 6.5 using approved data, measured times and disposition of rehearsal copies |
| 5 | Monitoring and alert routing, on-call owner, thresholds and response expectations | Founder | Concrete tool/config, test alert delivered to on-call, named owners (no placeholder) |
| 6 | Retention periods, deletion/offboarding policy, backup expiry and privacy/legal review | Founder (with legal review) | Approved schedule, customer-facing terms consistent with it, deletion evidence procedure |
| 7 | Model spending policy: `ATLASIQ_CLOUD_AUTO_AI` value on the live service, daily cap, approval for any paid call | Founder | Recorded Render env values (names/observations only), written cap policy, receipts from any authorized check |
| 8 | Credential rotation and account recovery: bulk session revocation, password reset, offboarding script | Lead (engineering) with founder | Reviewed procedure/tooling and a synthetic test; incident log template |
| 9 | Pilot bulk/tenant deletion beyond per-site readings; whether auth/audit rows are removable | W2-A owner/lead with founder | Merged, reviewed routes or approved one-off script plus verification and audit behavior |
| 10 | Add a `/api/version` or build identity signal (optional) | Lead | Implementation + test + deploy verification, or recorded decision not to |
| 11 | Disk headroom policy: alert thresholds, resize trigger and budget owner (1 GB current disk) | Founder | Agreed thresholds, alert wiring, plan for emergency resize with cost approval |
| 12 | Verify platform capabilities assumed here (Render shell/one-off jobs, previous-deploy rollback, disk metrics/API, log retention) | Operator | Dated platform verification notes |

Until these are closed, treat AtlasIQ cloud as a **controlled demo and
development pilot only**, not a production service, and do not enter real
customer operational data into it.
