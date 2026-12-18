# Backup/history continuation — 18 December 2026

## Outcome and scope

Local **synthetic recovery drill only**, not production recovery acceptance.
No production database, credentials or personal records were opened or copied.
The initial phase used no network. A subsequently authorized public Git fetch
obtained complete advertised branch/tag ancestry, as recorded below. No live
service scans, deployment, paid service, external sending, commits or shared
coordination edits were performed by this lane.

The existing `corridor_lifeline.mining_admin` CLI already used SQLite's online
backup API, integrity verification and an overwrite guard. It remains the public
entry point; `copy_database()` now delegates to `sqlite_backup.backup_database()`.
Its JSON receipt remains `path`, `sha256`, `integrity`, `encrypted: false`.

### Files

- `corridor_lifeline/sqlite_backup.py`: online backup, structural verification,
  restore-to-new-path helper; no service integration or automation.
- `corridor_lifeline/mining_admin.py`: reuse that helper from existing backup and
  restore commands, preserve receipt/CLI, handle helper failures.
- `tests/test_sqlite_backup.py`: generated non-personal SQLite fixtures only.
- `scripts/scan_history_redacted.py`: offline, read-only Git object scan; candidate
  contents are never printed or saved.
- This report.

### Backup guarantees checked

- Committed WAL rows are present; an open uncommitted transaction is excluded.
- Structural integrity, schema version, table count and synthetic rows survive
  backup/restore. CLI receipts' SHA-256 values agree.
- Existing destinations, dangling symlinks and destination sidecars are refused.
- Verification/corruption/deadline/publication failures clean temporary files;
  a competing destination appearing at publication is not overwritten.
- Temporary snapshots are private mode 0600, verified and file-fsynced before
  atomic no-clobber hard-link publication.

The destination directory must be trusted and support hard links. The helper
requires an existing parent; the established CLI creates its parent as before.
The backup deadline bounds SQLite progress/busy retries, not integrity checking.
The later hardening below adds directory fsync and explicit partial-outcome
reporting. This remains no hardware/power-loss recovery proof,
application-semantic validation, active-service replacement or cutover plan.

## Initial history scan: shallow coverage (superseded by continuation below)

Command: `python3 scripts/scan_history_redacted.py` (Python 3.9.6), exit **0**.
The JSON report was retained outside the repository at
`/private/var/folders/0m/hb36v0d526sdtfyrh3wvf3j00000gn/T/opencode/atlasiq-history-redacted.json`.

| Measurement | Result |
|---|---:|
| Checkout HEAD scanned | `417cfa97bfa4c4881b7d2ab743cb6ff57f1e8ff7` |
| Local refs | 3 |
| Reachable commits | 4 |
| Reachable trees | 215 |
| Reachable unique blobs | 1,958 |
| Scanned UTF-8 text blobs | 1,539 |
| Excluded database/media/archive extensions | 414 |
| Excluded blobs above 2 MiB | 2 |
| Excluded binary blobs | 3 |
| Non-UTF-8 exclusions | 0 |
| Shallow repository | **Yes** |

Patterns checked: AWS access-key IDs, GitHub tokens, OpenAI-style tokens,
private-key headers, and selected quoted literal secret assignments.

Only two OpenAI-style candidates were found, both in
`tests/test_mining_credentials.py`, blob
`1265d8bad1df90af683ec53a876c7c6072eb8a92`.
Both match the known fixture-prefix classification; prior coordination notes
identify these as fake test fixtures. Their values are deliberately not
reproduced here. No other configured pattern matched scanned blobs. No provider
validity check or credential rotation was performed.

**Not a full-history or security clearance.** The scan uses
`git rev-list --objects --all` without fetching. Earlier history beyond shallow
boundaries, remote-only objects, reflog-only/dangling objects, submodule contents
and LFS payloads are not covered. Each unique blob has one representative path;
not every historical path alias is enumerated. Database/media/archive extensions,
large blobs, binary/non-UTF-8 contents and uncommitted worktree files are excluded.
The regex rules do not establish absence of arbitrary PII, encoded secrets,
provider formats not listed, short passwords or high-entropy credentials.
No raw matched content is emitted, including on scanner errors.

## Verification commands and actual results

Interpreter:
`/Volumes/Jay's SSD/Mac Files/codex-data/runtime-envs/atlasiq-platform/bin/python`

- `"$PYTHON" -m unittest discover -s tests -p test_sqlite_backup.py -v`:
  **12 tests passed**, 0.271 seconds. Includes subprocess calls to the existing
  backup and restore CLI, using temporary synthetic files.
- `git diff --check -- corridor_lifeline/mining_admin.py corridor_lifeline/sqlite_backup.py tests/test_sqlite_backup.py scripts/scan_history_redacted.py`:
  exit **0**.
- `"$PYTHON" -m corridor_lifeline demo --out "$TEMP/atlasiq-backup-lane-demo"`:
  exit **0**; historical fixture examples produced LOW 0/100 and CRITICAL 100/100.
- `"$PYTHON" -m unittest discover -s tests -v`:
  **536 tests passed**, 35.059 seconds, exit **0**. This is a shared in-progress
  integration checkout, not an immutable published revision. Full output is
  outside the repository at
  `/private/var/folders/0m/hb36v0d526sdtfyrh3wvf3j00000gn/T/opencode/atlasiq-backup-full-tests.log`.

## Remaining release blockers / recommended handoff

1. Obtain authorized access and a protected recovery destination for a separately
   approved production backup/restore rehearsal. This lane has not measured
   production recovery time, maximum data loss, schema compatibility or service
   restart/cutover.
2. Choose encrypted, access-controlled offsite storage and externally managed
   encryption keys. Current snapshots and receipts explicitly say **not encrypted**.
3. Implement and independently verify scheduling, retention, integrity monitoring,
   failure alerts and periodic restore exercises; document recovery ownership,
   RPO/RTO, key recovery, deletion and audit policy.
4. Preserve the exact fetched-ref boundary below and inspect excluded surfaces
   under a secure redaction procedure. Neither scan establishes “all secrets clean”.

Lead owns integration, independent review, shared status updates and any later
publication. No production-readiness, encrypted-offsite or automated-recovery
claim is supported by this synthetic drill.

## Authorized history-completeness continuation

Only this report changed during the continuation; the scanner needed no repair.
Git object storage and remote-tracking refs were updated by read-only public
fetches. No merge, reset, rebase, branch integration, commit or push occurred.
Working `main`/HEAD remained `417cfa97bfa4c4881b7d2ab743cb6ff57f1e8ff7`.

Commands/results:

1. `git fetch --unshallow origin`: exit **0**. Removed the shallow boundary,
   fetched all four advertised branches and the one advertised tag.
2. `git ls-remote --heads --tags origin`: exit **0**; detected main had advanced
   after the first fetch, from `93a15bd8e162de1b428b2de8207d27b38e4c2919` to
   `c5802171f2f9c59fadcfca5c0a84605348dcad6e`.
3. `git fetch origin`: exit **0**, updated `origin/main` to that newer tip.
4. Repeated `git ls-remote --heads --tags origin`: exit **0**; all advertised
   branch/tag object IDs matched the local refs in the following table.
5. `python3 scripts/scan_history_redacted.py`: exit **0**, rerun after the second
   fetch. JSON retained outside the repository at
   `/private/var/folders/0m/hb36v0d526sdtfyrh3wvf3j00000gn/T/opencode/atlasiq-history-full-redacted.json`.
6. `git for-each-ref --format='%(refname) %(objectname)'` and metadata-only
   `git rev-list --objects <ref>` / `git cat-file --batch-check` enumeration:
   exit **0**; counts below. No matching candidate contents were emitted.

### Exact fetched coverage

The final remote advertisement contained **four heads and one tag**, all covered.
`origin/HEAD` is a symbolic alias of `origin/main`, not another branch.
Per-ref counts overlap and must not be summed.

| Local fetched ref | Exact object ID | Reachable commits | Unique blobs |
|---|---|---:|---:|
| `origin/main` (also `origin/HEAD`) | `c5802171f2f9c59fadcfca5c0a84605348dcad6e` | 50 | 2,199 |
| `origin/codex/chief-of-staff-20261212` | `36599424f10c87e9779b9d82e3800203ceb24d5a` | 8 | 1,822 |
| `origin/codex/claude-office-command-centre-20261212` | `bb7eb2ee9215ec2da4614b8eee9a36826e59bbe4` | 6 | 1,664 |
| `origin/codex/macos-cloud-client-20261212` | `a18c90212d598fe654b2a678e46790185ff6fd24` | 11 | 1,851 |
| `desktop-v0.3.0` tag | `8a6aa0ff4acc002c1846486a8d70786d09f1a02a` | 9 | 1,842 |

The scanner's `--all` union includes those refs plus local integration `main`:
**52 commits, 536 trees, 2,215 unique blobs, seven local refs including the
symbolic origin/HEAD**. Repository shallow status: **false**.

Of those blobs, **1,796 UTF-8 text blobs were scanned**; **414** were excluded
by database/media/archive extension, **2** by the 2 MiB size cap and **3** as
binary; zero non-UTF-8 exclusions. The totals reconcile to 2,215.

Findings are unchanged: **two OpenAI-style matches**, both in the already
identified synthetic fixture blob/path above; both have known fixture-prefix
classification. **Zero other configured-rule matches** in scanned content.
No fetch/scanner errors occurred. No provider-validity check was attempted.

### Remaining boundary

No advertised heads/tags were missing at the final remote check. This covers
their fetched reachable ancestry, not future remote changes, hidden GitHub
pull-request refs, other unadvertised namespaces, deleted/dangling/reflog-only
objects, LFS payloads or submodule repositories. Excluded formats, oversized and
binary content, worktree changes, representative-path deduplication and regex
limitations remain as described above. This is **not an assertion that all
secrets are absent**.

No full suite was rerun for this documentation-only continuation. The 536-test
result above remains an in-flight integration snapshot; lead owns the final
suite after portal stabilization. Production recovery, encrypted offsite backup,
key management and automation blockers remain unchanged.

## Independent-review P2 hardening

Read `reviews/backup-independent-review.md`; addressed both findings without
adding scheduling, encryption or live recovery:

- **Directory durability:** after file fsync, successful no-clobber publication
  and attempted temporary cleanup, the helper opens and fsyncs the parent
  directory. A normal return now means both fsync calls completed and cleanup
  completed. The directory descriptor closes even when fsync raises.
- **Published-but-incomplete outcome:** `SnapshotPublishedError`, a `BackupError`
  subclass, explicitly carries `published=True`, `directory_synced` and
  `cleanup_complete`. Cleanup faults cannot be mistaken for a failure to publish.
  Both faults can be reported together. The verified destination is never deleted.
- **Unsupported directory fsync:** platforms/filesystems that reject directory
  open/fsync return the explicit published outcome with
  `directory_synced=False`, not silent/degraded success. The existing CLI catches
  this subclass, exits **1**, prints “Snapshot published and integrity verified”
  with the outstanding conditions, and emits no normal success receipt.
  Unsupported directory fsync and genuine I/O faults are treated conservatively
  alike; neither claims durable publication.
- **Pre-publication failure:** integrity/file-fsync/copy failures do not publish
  the target. Cleanup remains best-effort. If cleanup also fails, `BackupError`
  reports that no snapshot was published and temporary cleanup is incomplete,
  preserving the original exception as its cause. Integrity failure never
  produces a success result or a published-outcome exception.

Operators receiving `SnapshotPublishedError` must first inspect its outcome
flags and verify the explicitly selected target. Do **not** blindly retry the
same name (it will correctly be refused) or delete a verified published target.
If cleanup is incomplete, a private temporary hard link or sidecar may remain
in the selected trusted directory; resolve permissions/I/O and remove only
identified task-owned residuals. Successful directory fsync after a cleanup
failure confirms the publication syscall sequence completed, not that all
temporary copies were removed.

This narrows syscall-level durability/error semantics on supporting local
filesystems. It does not establish disk/controller behavior, power-loss
survival, network-filesystem guarantees, durability of newly created ancestor
directories (the CLI may create parents), application compatibility or production
recovery. No actual host-crash or power-loss test was performed.

### Hardening verification

Command:

```sh
"/Volumes/Jay's SSD/Mac Files/codex-data/runtime-envs/atlasiq-platform/bin/python" \
  -m unittest discover -s tests -p test_sqlite_backup.py -v
```

Final result: **20 tests passed in 0.245 seconds**, exit **0** (the original
12 plus eight hardening regressions). Actual local execution observed successful
file then parent-directory fsync. Fault injections cover unsupported/failed
directory fsync, descriptor closure, file-fsync failure, post-publication cleanup
failure, combined post-publication faults, combined integrity/cleanup failure,
and nonzero CLI reporting of a published-but-durability-unconfirmed target.
All databases were temporary synthetic fixtures.

`git diff --check -- corridor_lifeline/sqlite_backup.py corridor_lifeline/mining_admin.py tests/test_sqlite_backup.py docs/agent-team/backup-history-continuation.md`:
exit **0**.

Changed for this hardening: `sqlite_backup.py`, `tests/test_sqlite_backup.py` and
this report. `mining_admin.py` required no further change because its existing
`BackupError` handler catches the explicit published-outcome subclass.
No full suite rerun; lead retains final integration-suite ownership.
Both P2 implementation gaps are addressed within the stated local contract;
cross-platform execution, real power-loss tests and production recovery remain
unverified, and encrypted/offsite automation remains out of scope.
