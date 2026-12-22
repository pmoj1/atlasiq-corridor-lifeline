"""A563: pilot backup/restore operator drill documentation gate.

Read-only audit of existing pilot backup/restore and operator drill docs
(``docs/ops-monitoring-runbook.md``, ``docs/operations-runbook.md``,
``docs/pilot-onboarding-backend-checklist.md``,
``docs/agent-team/pilot-onboarding-backend-checklist.md``,
``docs/agent-team/pilot-onboarding-rehearsal.md``,
``docs/agent-team/pilot-incident-rollback-drill.md``,
``docs/pilot-readiness-gate-onboarding-checklist.md``,
``docs/agent-team/backup-onboarding-evidence.md``,
``docs/agent-team/founder-gates.md`` and related operator docs): they
accurately state the local unencrypted status (A555), restore-into-a-fresh
target steps, positive restored-auth/session verification (the auth marker
requirement expressed in the docs as restored pilot login/session/principal
plus auth/tenant-scoped audit and counts), fail-closed corrupt/tampered/
truncated snapshot refusal, and founder-only offsite/encryption/retention
gaps. No production code, docs, server, CLI, OpenAPI, existing tests or
sibling lane files are edited; this lane adds tests only, so any doc gap found
would be recorded honestly in the DONE record instead of changing docs.

Pure doc assertions over repository files: no network, real data, secrets,
provider/LLM/email calls, deployment, package installs or synthetic fixtures.
**NOT YET READY FOR PILOTS** is retained.
"""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]

UNENCRYPTED_DISCLOSURES = {
    'docs/ops-monitoring-runbook.md': (
        'The backup is **unencrypted** (`encrypted: false`)',
        'No automated cloud backup, encryption-at-rest helper',
    ),
    'docs/operations-runbook.md': (
        'Snapshots are **not encrypted**',
        'The receipt says `encrypted: false`',
    ),
    'docs/pilot-onboarding-backend-checklist.md': (
        '`pilot_backup` is unencrypted/local',
        '`encrypted:false`',
    ),
    'docs/agent-team/pilot-onboarding-backend-checklist.md': (
        'the snapshot is local and unencrypted (`encrypted: false`)',
        'no encrypted offsite destination, key custody, scheduled backup',
    ),
    'docs/agent-team/founder-gates.md': (
        'local `pilot_backup` coherent `encrypted:false` helper',
    ),
    'docs/agent-team/pilot-incident-rollback-drill.md': (
        '`pilot_backup` is local and `encrypted:false`',
        'local unencrypted helpers',
    ),
    'docs/pilot-readiness-gate-onboarding-checklist.md': (
        'local synthetic `encrypted:false` backup/restore',
    ),
    'docs/agent-team/pilot-onboarding-rehearsal.md': (
        'local synthetic only, `encrypted:false`',
    ),
    'docs/agent-team/backup-onboarding-evidence.md': (
        'snapshots not encrypted',
        '`encrypted:false`',
    ),
    'docs/agent-team/pilot-retention-export-deletion-checklist.md': (
        'local `pilot_backup` is unencrypted (`encrypted:false`)',
    ),
}

FRESH_TARGET_STEPS = {
    'docs/ops-monitoring-runbook.md': (
        'isolated** new directory first — never over the live database',
        'brand-new target paths only; both refuse existing targets and '
        'verify hashes/integrity',
        'python -m corridor_lifeline.pilot_backup restore \\ '
        '--backup-dir /secure/backup/atlasiq/<verified-stamp> \\ '
        '--target-dir /isolated/restore-check',
    ),
    'docs/operations-runbook.md': (
        'Restore **only to a NEW, empty target path**; never overwrite a live '
        'SQLite',
        'The helper and CLI refuse existing targets.',
        'refuses any existing target directory.',
        '--backup-dir "$SNAP" --target-dir "$REHEARSAL"',
    ),
    'docs/pilot-onboarding-backend-checklist.md': (
        'Restore into NEW isolated target',
        '--backup-dir "$BACKUP_DIR" --target-dir "$RESTORE_TARGET"',
        'new target only/no symlink',
    ),
    'docs/agent-team/pilot-onboarding-backend-checklist.md': (
        'restore only into a new isolated directory',
        '--backup-dir "$BACKUP_BASELINE" --target-dir "$RESTORE_TARGET"',
        'never restore over a live data directory',
    ),
    'docs/agent-team/pilot-onboarding-rehearsal.md': (
        'RESTORE_TARGET="$WORK_DIR/restore-target"',
        'Expected — restore:** exit `0`; new target only',
    ),
    'docs/agent-team/pilot-incident-rollback-drill.md': (
        'Restore to a BRAND-NEW ISOLATED directory',
        '--backup-dir "$VERIFIED_BACKUP_DIR" '
        '--target-dir "$NEW_ISOLATED_RESTORE_DIR"',
        'Never restore over live data',
    ),
    'docs/pilot-readiness-gate-onboarding-checklist.md': (
        'restore verifies every snapshot hash/integrity/schema before creating '
        'the brand-new target directory and never overwrites/merges into an '
        'existing path',
    ),
}

AUTH_MARKER_REQUIREMENTS = {
    'docs/ops-monitoring-runbook.md': (
        'pilot login/session, sites/readings/runway/export/audit match '
        'expected data',
        'isolated `MiningService` login/readings/audit returned the seeded '
        "synthetic tenant's one reading and audit rows",
    ),
    'docs/operations-runbook.md': (
        'sign in with a non-customer test account or',
        'pilot session, sites, readings, runway and export return expected '
        'counts; audit rows exist;',
    ),
    'docs/pilot-onboarding-backend-checklist.md': (
        'tenant-isolated restored logins',
        'pilot login/session',
        '`scripts/ops_check.py --data-dir "$RESTORE_TARGET"` healthy',
    ),
    'docs/agent-team/pilot-onboarding-rehearsal.md': (
        'authenticated principal for same synthetic tenant/user',
        '`auth.sqlite3` `tenants_count:1`, `users_count:1`, '
        '`sessions_count:3`,',
        '`auth_audit_count:6`',
    ),
    'docs/pilot-readiness-gate-onboarding-checklist.md': (
        'restored loopback HTTP tenant isolation (login/session, sites, '
        'readings, audit, export CSV, cross-tenant generic 404/no foreign '
        'markers)',
    ),
    'docs/agent-team/pilot-incident-rollback-drill.md': (
        'isolated loopback pilot-only login/sites/readings/runway/',
        'export/audit match; record actual data-loss window.',
        'pilot login/session',
    ),
}

FAIL_CLOSED_CORRUPTION = {
    'docs/pilot-onboarding-backend-checklist.md': (
        'corrupt/truncated snapshot/manifest CLI nonzero, empty stdout, '
        'generic `Pilot database operation failed`, no Traceback/File"/sqlite3/'
        'secret, no target dir; API raises `BackupError`/'
        '`sqlite3.DatabaseError` no stack/secret/no target',
        'corrupt/missing/tampered/traversal/mid-restore failures clean '
        'operator error with no partial target and unchanged live/backup hashes',
        'refuses existing/symlink/tampered/missing required DB/unexpected '
        'name/no overwrite',
    ),
    'docs/agent-team/backup-onboarding-evidence.md': (
        'rejects missing/tampered/corrupt/truncated snapshots without leaks',
        'verifies every snapshot SHA-256/integrity/table_count/user_version '
        '**before** creating target',
    ),
    'docs/ops-monitoring-runbook.md': (
        'tampered/existing/missing-DB sets were refused without overwriting',
    ),
    'docs/agent-team/pilot-incident-rollback-drill.md': (
        'before creating target; refuses overwrite/tamper/missing required DB',
        'Do NOT hand-edit DBs or restore over live data',
        'Is there a verified, untampered backup predating the damage?',
    ),
    'docs/pilot-readiness-gate-onboarding-checklist.md': (
        'corrupt snapshot refused (`BackupError`, no partial target)',
        'truncated snapshot with manifest hash/size rewritten refused '
        '(`DatabaseError`, no partial target)',
    ),
}

FOUNDER_ONLY_GAPS = {
    'docs/agent-team/founder-gates.md': (
        'G09 Backup/recovery destination + keys',
        'LOCAL SYNTHETIC PROOFS ONLY.',
        'no automated schedule, encrypted offsite copy, key custody, '
        'retention/expiry job, production restore rehearsal or deletion '
        'propagation exists',
        'G12 Retention + deletion + offboarding + residency + processors',
        '**NOT RESOLVED.**',
        'Approve the written retention/redaction periods per data class, '
        'tenant/account closure and backup-deletion exceptions',
    ),
    'docs/agent-team/pilot-incident-rollback-drill.md': (
        'Encrypted/offsite backup destination, keys/RPO/RTO/retention, '
        'production restore or data cutover | **Jaydeane only**',
        'production restore/cutover are **Jaydeane-gated** (G09/G12).',
        'Encrypted/offsite backup destination, keys/RPO/RTO/retention, '
        'production restore or data cutover',
    ),
    'docs/pilot-onboarding-backend-checklist.md': (
        'STOP for real data until Gate 4 (retention/real-data/backup policy, '
        'NOT DONE) is cleared and an approved encrypted offsite procedure '
        'exists.',
        'Jaydeane-only blocked founder gates — Gate 4 (retention '
        'decisions/real data/backup policy, NOT DONE)',
    ),
    'docs/agent-team/pilot-onboarding-backend-checklist.md': (
        'offsite/encrypted/scheduled production recovery is a GAP and '
        'Jaydeane-only (G09)',
        'Offsite backup/key custody/real-data policy is Jaydeane-only '
        '(G09/G12).',
    ),
    'docs/pilot-readiness-gate-onboarding-checklist.md': (
        'H4 — Production backup encryption/offsite/schedule/keys/RPO/RTO/'
        'deletion propagation remain founder-only G09 open.',
    ),
    'docs/agent-team/pilot-onboarding-rehearsal.md': (
        'Retention decisions:** retention periods, audit/backup expiry, '
        'account/tenant closure/erasure, encryption/key custody/offsite '
        'backup and legal/privacy policy decisions.',
    ),
    'docs/ops-monitoring-runbook.md': (
        'No automated cloud backup, encryption-at-rest helper, retention '
        'policy, offsite copy or provider snapshot restore is implemented or '
        'verified',
    ),
    'docs/operations-runbook.md': (
        'A rehearsal against real pilot data requires explicit founder/lead '
        'authorization',
    ),
    'docs/agent-team/pilot-retention-export-deletion-checklist.md': (
        'Decide approved destination/region, encryption/key custody/access, '
        'backup schedule and retention/expiry/destruction rules',
    ),
}


def _normalized(text):
    """Case-fold and collapse line wraps so citations survive reflow."""
    return ' '.join(text.lower().split())


class PilotBackupDrillDocGateTests(unittest.TestCase):
    def assert_doc_snippets(self, requirements):
        for relative, snippets in requirements.items():
            path = ROOT / relative
            self.assertTrue(path.is_file(), f'missing pilot doc: {relative}')
            normalized = _normalized(path.read_text(encoding='utf-8'))
            for snippet in snippets:
                self.assertTrue(
                    _normalized(snippet) in normalized,
                    f'{relative} missing required drill statement: {snippet!r}',
                )

    def test_backup_drill_docs_state_unencrypted_local_status(self):
        self.assert_doc_snippets(UNENCRYPTED_DISCLOSURES)

    def test_backup_drill_docs_require_restore_into_fresh_target_only(self):
        self.assert_doc_snippets(FRESH_TARGET_STEPS)

    def test_backup_drill_docs_require_restored_auth_login_session_marker(self):
        self.assert_doc_snippets(AUTH_MARKER_REQUIREMENTS)

    def test_backup_drill_docs_require_fail_closed_corruption_refusal(self):
        self.assert_doc_snippets(FAIL_CLOSED_CORRUPTION)

    def test_backup_drill_docs_keep_founder_only_offsite_encryption_retention_gaps(self):
        self.assert_doc_snippets(FOUNDER_ONLY_GAPS)


if __name__ == '__main__':
    unittest.main()
