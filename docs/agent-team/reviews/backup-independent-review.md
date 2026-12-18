# Independent backup review — 18 December 2026

## Current verdict — independent remediation re-review

**PASS for the bounded local snapshot/new-offline-target restore increment. Both original P2 findings below are RESOLVED within that contract. No new blocking defect identified in this re-review. This is NOT a production recovery certificate.**

Re-read the current helper (144 lines), CLI (42 lines) and focused tests (260 lines), then independently reran the full focused module with the exact interpreter/environment command preserved under “Actual verification” below.

**Actual rerun:** `Ran 20 tests in 0.308s`, `OK`, exit 0. All 20 focused synthetic tests passed; these are this reviewer's results, not adoption of the owner's reported run. No full regression, production data access, service cutover or power-loss experiment was performed. Only this report was updated.

| Original finding | Current evidence and disposition |
|---|---|
| P2: no parent-directory fsync | **RESOLVED for explicit local durability handling.** `corridor_lifeline/sqlite_backup.py:47–54` opens/fsyncs/closes the directory; `:121–132` attempts it after publication/cleanup and rejects an unconfirmed result. `tests/test_sqlite_backup.py:128–139` verifies file-then-directory fsync with real calls on this environment; `:181–197` verifies directory-descriptor closure on failure. This does not prove hardware/power-loss durability. |
| P2: ambiguous cleanup error after publication | **RESOLVED for outcome reporting, not a promise that cleanup cannot fail.** `sqlite_backup.py:21–34` defines `SnapshotPublishedError` with `published`, `directory_synced`, `cleanup_complete`; `:37–44` attempts each temporary-file/sidecar removal; `:115–132` distinguishes pre-publication failure from verified-target-retained outcomes. `tests/test_sqlite_backup.py:141–172`, `:199–219` cover cleanup failure, unsupported/failed directory sync, combined faults and pre-publication verification/cleanup failure. |

### Explicit unsupported-fsync behavior and remaining limits

- Directory open/fsync can be unsupported or fail on other platforms/filesystems. `OSError` is **not silently converted into success**: the verified target is retained and `SnapshotPublishedError` reports `published=True`, `directory_synced=False`, with actual cleanup status. Injected `EINVAL`, `ENOTSUP` and `EIO` paths passed. This is not a claim that those filesystems were physically tested.
- CLI `mining_admin.py:37–38` catches the `BackupError` subclass and exits **1** with the explicit “Snapshot published and integrity verified” explanation; `tests/test_sqlite_backup.py:221–234` verifies that behavior. A nonzero exit in this case does not mean no snapshot exists. Operators must inspect the reported retained-target state; do not blindly retry or delete it.
- Cleanup can still fail and leave a temporary hard link/copy. Its occurrence is now explicitly reported rather than mistaken for a clean pre-publication failure. No unconditional erasure claim follows.
- Successful directory fsync here is not evidence of all-filesystem support, storage-device power-loss behavior, end-to-end service restoration or a production recovery objective. Scheduling, off-host copies, encryption, coordinated three-database recovery, operational validation and deletion replay remain outside the helper's scope.
- Trusted destination-directory, no-overwrite, source-symlink, deadline, single-database WAL and application-semantic limits in the original review remain applicable. No additional real customer data, model requests, private draft changes, commits or deployments were involved.

**Recommended next action:** lead may accept this local increment with its documented limits. Production/pilot recovery still requires its separately approved environment-specific plan and recovery evidence.

---

## Original review verdict (historical; superseded by remediation verdict above)

**PASS WITH P2 HARDENING FINDINGS for the narrowly scoped local, explicitly selected-file snapshot/restore helper. NOT production-backup approval.** No P0/P1 defect was reproduced within the documented trusted-directory/offline-restore contract. Directory durability and post-publication cleanup/error semantics need attention before stronger operational guarantees.

Read `agents/roles/reviewer.md`. Product source remained read-only; this review owns only this new report. No production data, service credentials, deployment, commit, push or coordination edits were used.

## Scope and delta

Inspected `corridor_lifeline/sqlite_backup.py` (90 lines), `corridor_lifeline/mining_admin.py` (42 lines), `tests/test_sqlite_backup.py` (149 lines) and the working-tree CLI diff. Helper/test files were untracked at inspection; the CLI delta replaces direct target creation/copy with the helper, preserves dangling-target-symlink rejection by avoiding `resolve()` on the destination, and catches `BackupError`.

The CLI invokes `backup_database` for both directions, rather than `restore_database`; it still verifies the resulting snapshot and refuses existing destinations. This does not establish source application compatibility, active recovery or stronger restore semantics.

## Findings

### P2 — Published directory entry is not explicitly made crash-durable

**Anchor:** `corridor_lifeline/sqlite_backup.py:73–76`.

The temporary snapshot file is fsynced before `os.link`, but the containing directory is not fsynced after publication. Atomic no-clobber publication is supported; guaranteed persistence of that new name after sudden host/power loss is not established.

**Concrete observation:** wrap `corridor_lifeline.sqlite_backup.os.fsync` with a recorder that calls the real function and classifies each descriptor using `os.fstat`/`stat.S_ISREG`; call `backup_database` on a generated SQLite file. Observed exactly one fsync, on a regular file, none on a directory. This is an execution trace plus source finding, **not** a reproduced power-loss data-loss event.

**Recommendation:** consider a platform/filesystem-appropriate parent-directory fsync and document the failure semantics after publication. Until verified, do not describe the helper as power-loss-safe or an established disaster-recovery mechanism. This is hardening for the local contract, not evidence that ordinary completed snapshots are corrupt.

### P2 — Cleanup failure after publication reports failure with a valid target left behind

**Anchor:** `corridor_lifeline/sqlite_backup.py:75–79`; CLI error handling `corridor_lifeline/mining_admin.py:35–38`.

**Concrete reproduction (synthetic):** patch `Path.unlink` to raise `PermissionError("synthetic cleanup failure")` only for `.sqlite-backup-*.sqlite3`; leave `os.link` real. Invoke `backup_database` on a generated database. Actual result: `PermissionError` raised **after** the destination exists, with the temporary hard link also present. Automatic retry to the same destination is then refused.

No existing target was overwritten; the published copy was valid. The issue is ambiguous operational status and residual sensitive copies, not incomplete snapshot publication.

**Recommendation:** distinguish publication success plus cleanup failure from pre-publication failure, document what operators should verify, and add a regression covering post-link cleanup failure. Do not blindly delete the published destination on error. Cleanup remains best-effort under permission/filesystem faults; do not promise unconditional removal of all copies.

## Independently verified strengths

- Existing destination files and dangling symlinks are refused. Additional probes rejected a destination symlink to an existing sentinel without changing its referent, through both helper and CLI wrapper.
- Existing `-wal`, `-shm`, `-journal` sidecars, including dangling symlinks for all three suffixes, are refused. `os.link` provides no-clobber destination-name publication; the included simulated publication race preserved the competing file.
- SQLite online backup includes committed WAL pages and excludes an open writer's uncommitted changes in the focused test. This is single-database snapshot consistency, not atomic multi-database consistency.
- Generated snapshots had mode `0600`; fsync and link failures injected independently left neither destination nor temporary artifacts. Included tests also cover corruption, failed integrity verification, elapsed deadline, invalid allowance and missing source without accidental creation.
- Restore to an existing target was refused and bytes preserved. Synthetic CLI round-trip preserved the reported hash and explicitly returned `encrypted: false`.

## Contract and coverage limits

- Parent directories must be trusted. Source symlinks are followed by `_reader` (`sqlite_backup.py:21–24`); parent-directory symlinks are not prohibited. This is **not** an adversarial-path sandbox or universal symlink refusal. Destination sidecar checks occur before publication, so concurrent external manipulation of the target namespace is outside the trusted/offline contract.
- Timeout bounds backup progress callbacks, not all I/O, initial verification, integrity-check runtime or end-to-end CLI time. Hard-link publication requires compatible filesystem support.
- Empty SQLite inputs are structurally valid: an additional generated zero-byte source returned `table_count=0`. No application/schema/foreign-key/tenant-link validation is implied by `integrity: ok`. This is a documented semantic limit, not a newly discovered integrity-check bypass.
- `tests/test_sqlite_backup.py:16–26` creates generated fixture data. CLI probes selected those temporary files explicitly. No customer database or production source was opened. Imports were used for tests, not to start a server or paid worker.
- There is no automatic schedule, off-host replication, encryption, retention/deletion policy, monitoring, recovery objective or active-service cutover here. Three same-directory application databases need a separate coordinated recovery plan; selecting only one file excludes the others, secrets/configuration and external copies.
- Unit coverage is strong for bounded failures, but does not prove real disk-full/power-loss recovery, hostile filesystem behavior, multi-process sustained writes, production restore or all-platform portability.
- The claims register withholds production recovery and encryption guarantees. A separate local-only data-handling review draft was also checked for consistency; it is excluded from staging/publication and is not a public policy or a published dependency of this report. Helper docstrings expressly limit restore to a new offline path and do not promise semantic validation. CLI “never overwrites a file” is supported for snapshot destinations in this scope, not a review of the unrelated `seed` command.

## Actual verification

Working directory: the assigned `atlasiq-loop` integration checkout.

```sh
PYTHONDONTWRITEBYTECODE=1 \
TMPDIR='/private/var/folders/0m/hb36v0d526sdtfyrh3wvf3j00000gn/T/opencode' \
"/Volumes/Jay's SSD/Mac Files/codex-data/runtime-envs/atlasiq-platform/bin/python" \
-m unittest tests.test_sqlite_backup -v
```

**Actual result:** 12 tests passed, `Ran 12 tests in 0.286s`, `OK`, exit 0. An initial invocation accidentally used a typographic apostrophe in the interpreter path and exited 127 without running tests; the corrected exact path above succeeded.

Additional inline Python probe used the same interpreter, `PYTHONDONTWRITEBYTECODE=1`, approved `TMPDIR`, and `TemporaryDirectory(prefix='backup-independent-')`; exit 0. Actual output:

```text
PASS existing destination symlink rejected by helper and CLI wrapper
PASS all dangling sidecar types rejected
PASS fsync and publication failures leave no snapshot or temporary artifacts
PASS restrictive permissions and restored-target preservation
OBSERVED empty source accepted with table_count=0; structural integrity is not application validation
OBSERVED only snapshot file fsynced; no parent-directory fsync
OBSERVED post-publication cleanup fault raises despite valid published snapshot and leaves temporary hard link
Independent synthetic probes completed; no production paths accessed
```

The inline fault reproductions are described above so the owner can convert them into permanent tests. Its temporary directory was cleaned after patches were removed. No full regression suite or production recovery was run.

## Original handoff (historical)

Local helper acceptance can proceed with these explicit limits. Backup owner should triage the two P2 findings and add targeted tests/documentation if strengthening crash/error guarantees. Lead must separately gate real pilot data on an approved whole-service backup/restore and deletion plan; this report supplies no such approval.
