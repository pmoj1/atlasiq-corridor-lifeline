# Operations continuation — Wave 2 lane W2-C (18 December 2026)

## Outcome and scope

Prepared two reviewable local operations documents — **no deployment, backup,
restore, rotation, alert configuration, spending or cloud mutation was
performed**, and none was authorized for this lane.

- `docs/operations-runbook.md`: concrete runbook covering service topology and
  trust boundaries as implemented, SHA/version verification, health and
  protected-route checks (with what each does and does not prove), a documented
  deployment/rollback sequence, backup/offsite/encryption proposals, restore
  rehearsal steps to a new path, monitoring/alerts with owner placeholders,
  incident response, data lifecycle, and open decisions/gates.
- `docs/agent-team/operations-continuation.md` (this report).

Owned files only; no commits, push, agent spawning or edits to shared
coordination files (`agents/STATUS.md`, `AGENT-COMMS.md`, `TASK-BOARD.md`)
were made. A repository bundle is explicitly documented as **not** an
application-data backup, and the existing local synthetic drill is explicitly
**not** production recovery.

## Source evidence inspected

Read current files in the shared integration checkout (`atlasiq-loop`):

- `AGENTS.md`, `agents/STATUS.md`, `agents/roles/release.md`
- `deploy/render/README.md`, `deploy/render/render.yaml`, `deploy/render/Dockerfile`
- `docs/desktop-cloud-release.md`, `docs/cloud-desktop-deployment-audit.md`
- `docs/agent-team/backup-history-continuation.md`,
  `docs/agent-team/CONTINUATION-ACCEPTANCE.md`,
  `docs/agent-team/reviews/backup-independent-review.md`
- `docs/pilot-api-wiring.md`, `docs/pilot-portal.md`, `docs/pilot-claims-register.md`
- `corridor_lifeline/cloud_server.py` (config validation, privilege drop,
  singleton lock, supervised threads, SIGTERM handling, auto-AI policy)
- `corridor_lifeline/mining_server.py` (`MiningService`, three SQLite stores,
  JSON state paths, `/api/health`, Host allowlist, shared-token and pilot-cookie
  gating, `do_DELETE` pilot route)
- `corridor_lifeline/sqlite_backup.py` (`backup_database`, `verify_database`,
  `restore_database`, `SnapshotPublishedError` semantics)
- `corridor_lifeline/mining_admin.py` (CLI backup/restore and receipts)
- `corridor_lifeline/pilot_data.py` (`delete_site_readings` transaction and audit)
- `corridor_lifeline/tenant_auth.py` (auth tables, hashing, sessions, lockout)
- `corridor_lifeline/workflow_worker.py` (worker lock, heartbeat file)
- `corridor_lifeline/monitoring.py`, `corridor_lifeline/mining_monitor.py`
  (collector/monitor state distinctions)

Observed at inspection time: integration checkout HEAD
`753cfe8134e0ef8e680f7fe3fc02f1ea041c140d` with uncommitted working-tree
changes from other Wave 2 lanes, including the Wave 2-A `DELETE
/api/pilot/sites/{site_id}/readings` route and its documentation. The runbook
references that route through `docs/pilot-api-wiring.md` with an explicit
caveat that it was not yet committed or independently reviewed at the time of
writing and must be verified as merged/reviewed/deployed before use.

## Verification performed and actual results

Documentation-only change per `AGENTS.md`: no new product tests or server runs
were required or claimed. Verification was limited to local link checking of
both new documents against the filesystem, whitespace checks and a scan that
neither document contains credentials.

```sh
# Link check: every Markdown link to a local path in the two new files resolves
# (run from the integration checkout root with a stdlib Python)
python - <<'PY'
from pathlib import Path
import re, urllib.parse
missing, checked = [], []
for doc in (Path("docs/operations-runbook.md"),
            Path("docs/agent-team/operations-continuation.md")):
    text = doc.read_text()
    for target in re.findall(r"\]\(([^)#]+)(?:#[^)]*)?\)", text):
        if target.startswith(("http://", "https://", "mailto:")):
            continue
        path = (doc.parent / urllib.parse.unquote(target)).resolve()
        checked.append((str(doc), target))
        if not path.exists():
            missing.append((str(doc), target))
print("links checked:", len(checked))
print("missing:", missing)
raise SystemExit(1 if missing else 0)
PY
```

**Actual result (run from the integration checkout root, Python 3.9.6):**
`links checked: 12`, `missing: []`, exit 0. The check covers the 10 unique
local targets across both documents (two targets are each linked twice). A separate
line scan found no trailing whitespace and no credential-like strings; the
`#open-decisions-and-gates` anchor was corrected to match the numbered heading
`## 10. Open decisions and gates`. `git status --porcelain` showed only the two
new owned files from this lane in addition to other lanes' pre-existing
working-tree changes.

The link check is the only automated verification; no command in the runbook
was executed against a live or cloud directory.

## Remaining blockers and limitations

All production/commercial blockers in
`docs/agent-team/CONTINUATION-ACCEPTANCE.md` remain. Specifically unresolved for
operations:

1. There is no version/build-SHA endpoint; verification relies on Render
   deployment records plus static-asset hash comparison.
2. `/api/health` is a static 200 and does not prove SQLite, disk space, auth,
   collectors or model state. There is no readiness endpoint.
3. Backup helper is per-database and unencrypted (`encrypted: false`); no
   scheduler, offsite storage, encryption, retention job or alerting exists.
4. Cross-database consistency for the three SQLite stores from a live cloud
   service is not established; how to run the helper inside Render and quiesce
   writers is unverified.
5. No restore rehearsal has been performed against production; measured
   RPO/RTO are not available. Proposed targets require founder approval.
6. Bulk session revocation, password reset and tenant/bulk deletion are not
   implemented; the Wave 2-A route deletes one site's readings per tenant only
   and was uncommitted at inspection.
7. Monitoring signals, on-call owners, monitoring tooling and credentials are
   placeholders only.

## Recommended next action

Lead: review `docs/operations-runbook.md` for accuracy against the merged Wave 2
tree, assign the open gates in section 10 to owners, and route the document for
independent review alongside the Wave 2-A/2-B changes. Founder decisions needed
first: gates 1, 3, 5, 6 and 7 (deployment approval, encrypted offsite
storage/keys, monitoring/on-call, retention policy, model spend policy). Do not
publish this runbook as evidence of production readiness or compliance.

## Lead integration follow-up (18 December 2026)

Independent read-only review approved the Wave 2 code for commit and found
runbook corrections, all applied by the lead: added `set -euo pipefail` to the
backup and restore shell blocks so `tee` cannot mask helper failure (and noted
empty receipt files are not success); documented that `pilot_audit` reading
snapshots retain deleted values and remain visible via `/api/pilot/audit`,
requiring disclosure/redaction decision in the operator procedure; removed the
nonexistent `--timeout` CLI flag claim; corrected the gates cross-reference to
section 10; removed `table_count` from backup-receipt fields; fixed the
ADSB.lol register cap to 1,000; and recorded that `DELETE` has no dedicated
rate limiter/guided portal control. Lead also verified the runbook's health
payload, backup/restore CLI flags, Render plan/disk/UID and topology claims
against source, and ran full 560 Python + 80 frontend tests and the Chromium
32-check rerun. Deployment, backup/restore execution and founder gates remain
open.
