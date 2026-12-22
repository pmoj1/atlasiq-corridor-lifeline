"""A555: pilot backup encryption-honesty gate.

Read-only audit first of ``corridor_lifeline/pilot_backup.py``,
``sqlite_backup.py``, ``mining_admin.py``, ``pilot_backup_drill.py``,
``mining_server.py`` backup drill response projection, and pilot docs:
existing helpers report ``encrypted: false`` and describe local snapshots as
unencrypted; no proven false encryption-at-rest claim was found, so this lane
adds tests only (no backend/docs edits).

Proves synthetic-local backup manifest/receipt/restore/mining-admin receipts
and backup-drill API projection never claim encryption, raw snapshot files
are readable SQLite (not encrypted), manifests claiming encryption are
refused, and pilot docs disclose ``encrypted: false``/unencrypted limits with
no false present-tense encryption-at-rest claims. **NOT YET READY FOR PILOTS**
retained; synthetic temp files only, no real data/deployment/secrets/email/
buyer contact/provider calls.
"""
import ast
import json
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile
import unittest

from corridor_lifeline.mining_admin import copy_database
from corridor_lifeline.mining_server import MiningService
from corridor_lifeline.pilot_backup import (
    MANIFEST_FORMAT,
    MANIFEST_NAME,
    MANIFEST_VERSION,
    backup_pilot_data,
    restore_pilot_data,
)
from corridor_lifeline.pilot_data import PilotStore
from corridor_lifeline.sqlite_backup import BackupError, verify_database
from corridor_lifeline.tenant_auth import TenantAuthStore

ROOT = Path(__file__).resolve().parents[1]
EMAIL = 'synthetic.a555.operator@example.invalid'
PASSWORD = 'synthetic-a555-password-1'
TENANT_NAME = 'Synthetic A555 Operator'
SITE = 'synthetic-a555-site'
MEASURED_AT = '2026-12-23T00:00:00+00:00'
MINING_NOTE = 'SYNTHETIC-A555-MINING-NOTE'
SQLITE_HEADER = b'SQLite format 3\x00'

BACKUP_MODULES = (
    ROOT / 'corridor_lifeline' / 'pilot_backup.py',
    ROOT / 'corridor_lifeline' / 'pilot_backup_drill.py',
    ROOT / 'corridor_lifeline' / 'mining_admin.py',
    ROOT / 'corridor_lifeline' / 'mining_server.py',
    ROOT / 'corridor_lifeline' / 'sqlite_backup.py',
)

FORBIDDEN_DOC_CLAIMS = {
    'backup_is_encrypted': re.compile(
        r'(?i)\b(?:backups?|snapshots?)\s+'
        r'(?:are|is|will be|are now|have been|were)\s+'
        r'(?:already\s+)?encrypted\b'),
    'encrypted_backup_exists': re.compile(
        r'(?i)\bencrypted\s+(?:backups?|snapshots?)\s+'
        r'(?:are|is|exist|exists|enabled|configured|implemented|available)\b'),
    'encryption_at_rest_claim': re.compile(
        r'(?i)\bencryption at rest\s+'
        r'(?:is|has been|was|now)\s+'
        r'(?:implemented|enabled|configured|verified|tested|provided|applied)\b'),
    'json_encrypted_true': re.compile(
        r'(?i)["\']encrypted["\']\s*:\s*true\b'),
    'backup_protected_by_encryption': re.compile(
        r'(?i)\b(?:backups?|snapshots?)\s+(?:are|is)\s+protected\s+'
        r'(?:by|with)\s+(?:encryption|AES|KMS)\b'),
    'helper_encrypts_backups': re.compile(
        r'(?i)\b(?:we|the (?:helper|server|app(?:lication)?|system))\s+'
        r'encrypts?\s+(?:the\s+)?(?:backups?|snapshots?)\b'),
}

REQUIRED_DOC_DISCLOSURES = {
    'docs/pilot-api-wiring.md': (
        'application-level encryption and managed backups are not implemented',
    ),
    'docs/operations-runbook.md': (
        'snapshots are **not encrypted**',
        '`encrypted: false`',
    ),
    'docs/ops-monitoring-runbook.md': (
        'the backup is **unencrypted**',
        'no automated cloud backup, encryption-at-rest helper',
    ),
    'docs/pilot-onboarding-backend-checklist.md': (
        'encrypted:false',
        'stop for real data',
    ),
    'docs/agent-team/pilot-onboarding-backend-checklist.md': (
        'encrypted:false',
        'offsite/scheduled/key-custody/production restore',
    ),
    'docs/agent-team/pilot-data-lifecycle-offboarding.md': (
        'receipts explicitly report `encrypted: false`',
        'never describe `pilot_backup` snapshots as encrypted',
    ),
    'docs/agent-team/founder-gates.md': (
        'encrypted:false',
        'local synthetic proof only',
    ),
    'docs/agent-team/pilot-retention-export-deletion-checklist.md': (
        'local `pilot_backup` is unencrypted',
        'encrypted:false',
    ),
    'docs/pilot-readiness-gate-onboarding-checklist.md': (
        'production backup encryption/offsite',
        'encrypted:false',
    ),
    'docs/agent-team/fly-pilot-runbook.md': (
        'reports `encrypted: false`',
        'does not supply encrypted offsite backup',
    ),
    'docs/agent-team/backup-onboarding-evidence.md': (
        'snapshots not encrypted',
        'encrypted:false',
    ),
    'docs/agent-team/pilot-incident-rollback-drill.md': (
        'encrypted:false',
        'no encrypted/offsite cloud backup/restore',
    ),
}


def seed_synthetic_data(directory):
    directory.mkdir(mode=0o700)
    auth = TenantAuthStore(str(directory / 'auth.sqlite3'), iterations=1000)
    try:
        tenant = auth.create_tenant(TENANT_NAME)
        auth.create_user(tenant, EMAIL, PASSWORD, 'admin')
    finally:
        auth.close()
    pilot = PilotStore(str(directory / 'pilot.sqlite3'))
    try:
        pilot.insert_readings(
            tenant,
            [{
                'site_id': SITE,
                'measured_at': MEASURED_AT,
                'tank_capacity_l': 500000,
                'fuel_level_l': 185000,
                'burn_lph': 4200,
                'reserve_l': 50000,
            }],
            actor=EMAIL, source='manual')
        pilot.add_audit(
            tenant, EMAIL, 'data_export', entity_id=SITE,
            detail={'actor': EMAIL, 'format': 'csv', 'row_count': 1})
    finally:
        pilot.close()
    with sqlite3.connect(str(directory / 'mining.sqlite3')) as connection:
        connection.execute(
            'CREATE TABLE synthetic_mining (id INTEGER PRIMARY KEY, note TEXT)')
        connection.execute(
            'INSERT INTO synthetic_mining(note) VALUES(?)', (MINING_NOTE,))
        connection.commit()
    return tenant


class PilotBackupEncryptionHonestyGateTests(unittest.TestCase):
    def encrypted_claim_items(self, value):
        """Yield nested (key, value) for keys that assert encryption state."""
        if isinstance(value, dict):
            for key, item in value.items():
                lower = str(key).lower()
                if ('encrypt' in lower and 'false' not in lower
                        and ('encrypted' in lower or 'encryption' in lower)):
                    yield lower, item
                yield from self.encrypted_claim_items(item)
        elif isinstance(value, list):
            for item in value:
                yield from self.encrypted_claim_items(item)

    def assert_no_encryption_claim(self, value, label):
        items = list(self.encrypted_claim_items(value))
        for key, item in items:
            self.assertIs(item, False, f'{label}: {key}={item!r}')
        text = json.dumps(value, sort_keys=True, ensure_ascii=False)
        for forbidden in (
                '"encrypted": true', '"encrypted":true',
                '"encryption": true', '"encryption":true',
                '"encrypted_at_rest": true', 'AES-256', 'KMS key',
                'decrypt(', 'ciphertext'):
            self.assertNotIn(forbidden.lower(), text.lower(), label)

    def test_backup_manifest_receipts_and_raw_snapshots_are_honestly_false(self):
        with tempfile.TemporaryDirectory(prefix='atlasiq-a555-') as tmp:
            root = Path(tmp)
            live = root / 'live-data'
            tenant = seed_synthetic_data(live)
            backup = root / 'snapshot'
            restored = root / 'restored'

            receipt = backup_pilot_data(live, backup)
            self.assertEqual(receipt['manifest'], MANIFEST_NAME)
            self.assertIs(receipt['encrypted'], False)
            self.assertEqual(set(receipt['files']),
                             {'auth.sqlite3', 'pilot.sqlite3', 'mining.sqlite3'})
            self.assert_no_encryption_claim(receipt, 'backup receipt')
            manifest_path = backup / MANIFEST_NAME
            self.assertEqual(manifest_path.stat().st_mode & 0o777, 0o600)
            manifest_text = manifest_path.read_text(encoding='utf-8')
            manifest = json.loads(manifest_text)
            self.assertEqual(manifest['format'], MANIFEST_FORMAT)
            self.assertEqual(manifest['version'], MANIFEST_VERSION)
            self.assertEqual(set(manifest),
                             {'format', 'version', 'created_at',
                              'encrypted', 'files'})
            self.assertIs(manifest['encrypted'], False)
            self.assert_no_encryption_claim(manifest, 'backup manifest')
            for marker in (EMAIL, PASSWORD, TENANT_NAME, SITE,
                           MINING_NOTE, tenant):
                self.assertNotIn(marker, manifest_text)

            # Snapshots are readable raw SQLite files (not encrypted) and the
            # receipt honestly declares encrypted:false.
            for name in sorted(receipt['files']):
                path = backup / name
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                self.assertTrue(path.read_bytes().startswith(SQLITE_HEADER),
                                name)
                self.assertEqual(verify_database(path)['integrity'], 'ok')
            with sqlite3.connect(str(backup / 'pilot.sqlite3')) as connection:
                rows = connection.execute(
                    'SELECT site_id FROM pilot_readings').fetchall()
            self.assertEqual(rows, [(SITE,)])

            restored_receipt = restore_pilot_data(backup, restored)
            self.assertIs(restored_receipt['encrypted'], False)
            self.assertEqual(restored_receipt['files'], receipt['files'])
            self.assert_no_encryption_claim(restored_receipt, 'restore receipt')
            for name in sorted(receipt['files']):
                path = restored / name
                self.assertTrue(path.read_bytes().startswith(SQLITE_HEADER),
                                name)
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                self.assertEqual(verify_database(path)['integrity'], 'ok')

            # A manifest claiming encrypted:true (or any non-false value) is
            # refused before any restore target is created.
            for index, claim in enumerate((True, 'false', 1)):
                tampered = root / f'tampered-{index}'
                shutil.copytree(backup, tampered)
                tampered_manifest_path = tampered / MANIFEST_NAME
                tampered_manifest = json.loads(
                    tampered_manifest_path.read_text(encoding='utf-8'))
                tampered_manifest['encrypted'] = claim
                tampered_manifest_path.write_text(
                    json.dumps(tampered_manifest), encoding='utf-8')
                target = root / f'tampered-target-{index}'
                with self.assertRaises(BackupError) as caught:
                    restore_pilot_data(tampered, target)
                self.assertIn('encrypted: false', str(caught.exception))
                self.assertFalse(target.exists())

            # Single-file mining_admin helper also reports encrypted:false.
            single = root / 'single-copy.sqlite3'
            single_receipt = copy_database(backup / 'pilot.sqlite3', single)
            self.assertIs(single_receipt['encrypted'], False)
            self.assert_no_encryption_claim(single_receipt, 'mining_admin receipt')
            self.assertTrue(single.read_bytes().startswith(SQLITE_HEADER))
            self.assertEqual(verify_database(single)['integrity'], 'ok')

    def test_backup_modules_and_api_projection_never_emit_encryption_true(self):
        found_false_literals = {}
        for path in BACKUP_MODULES:
            source = path.read_text(encoding='utf-8')
            tree = ast.parse(source)
            count = 0
            for node in ast.walk(tree):
                if not isinstance(node, ast.Dict):
                    continue
                for key, value in zip(node.keys, node.values):
                    if not (isinstance(key, ast.Constant)
                            and isinstance(key.value, str)):
                        continue
                    lower = key.value.lower()
                    if ('encrypt' in lower and 'false' not in lower
                            and ('encrypted' in lower or 'encryption' in lower)):
                        self.assertIsInstance(
                            value, ast.Constant,
                            f'{path.name}: non-literal encryption claim {key.value}')
                        self.assertIs(
                            value.value, False,
                            f'{path.name}: encryption claim {key.value}={value.value!r}')
                        count += 1
            if count:
                found_false_literals[path.name] = count
        self.assertEqual(found_false_literals.get('pilot_backup.py'), 3)
        self.assertEqual(found_false_literals.get('pilot_backup_drill.py'), 1)
        self.assertEqual(found_false_literals.get('mining_admin.py'), 1)

        # Backup drill service response projection: not-run and pass states
        # carry synthetic_only and never a true encryption claim.
        not_run = MiningService._backup_drill_public(None)
        self.assertEqual(not_run['status'], 'not_run')
        self.assertIs(not_run['synthetic_only'], True)
        self.assert_no_encryption_claim(not_run, 'backup drill not-run API')
        report = {
            'status': 'pass', 'synthetic_only': True,
            'engine': 'corridor_lifeline.pilot_backup',
            'manifest': MANIFEST_NAME, 'encrypted': False,
            'checks': {'manifest_encrypted_false': True},
        }
        state = {
            'status': 'pass', 'started_at': '2026-12-23T00:00:00+00:00',
            'finished_at': '2026-12-23T00:00:01+00:00', 'run_count': 1,
            'last_report': report, 'error': None,
        }
        projected = MiningService._backup_drill_public(state)
        self.assertIs(projected['synthetic_only'], True)
        self.assertIs(projected['last_report']['encrypted'], False)
        self.assert_no_encryption_claim(projected, 'backup drill pass API')

    def test_pilot_docs_disclose_unencrypted_limits_and_never_claim_encryption(self):
        for relative, snippets in REQUIRED_DOC_DISCLOSURES.items():
            path = ROOT / relative
            self.assertTrue(path.is_file(), relative)
            text = path.read_text(encoding='utf-8').lower()
            for snippet in snippets:
                self.assertIn(snippet, text, (relative, snippet))

        scan_paths = [ROOT / 'README.md']
        scan_paths.extend(sorted((ROOT / 'docs').rglob('*.md')))
        scan_paths.extend(sorted((ROOT / 'docs' / 'api').glob('*.json')))
        scan_paths.extend(sorted((ROOT / 'deploy').rglob('*.md')))
        for path in scan_paths:
            if not path.is_file():
                continue
            text = path.read_text(encoding='utf-8', errors='replace')
            # Ignore inline-quoted examples (for example this lane's own DONE
            # ledger naming the forbidden patterns); real prose claims remain.
            text = re.sub(r'`[^`\n]*`', ' ', text)
            for name, pattern in FORBIDDEN_DOC_CLAIMS.items():
                match = pattern.search(text)
                self.assertIsNone(
                    match,
                    f'{path.relative_to(ROOT)} makes false encryption claim '
                    f'{name}: {match.group(0)!r}' if match else '')


if __name__ == '__main__':
    unittest.main()
