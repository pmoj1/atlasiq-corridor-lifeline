"""A292 tests for the founder-runnable synthetic backup/restore proof drill.

Synthetic temporary SQLite/loopback only; no real data, secrets, cloud or
provider calls. The drill module exercises the existing backup/restore engine
(audited in its docstring) rather than duplicating backup implementation.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from corridor_lifeline import pilot_backup_drill
from corridor_lifeline.pilot_backup import restore_pilot_data as real_restore_pilot_data
from corridor_lifeline.sqlite_backup import verify_database

REPO_ROOT = Path(__file__).resolve().parents[1]


class PilotBackupDrillTests(unittest.TestCase):
    def test_drill_end_to_end_retains_work_dir_and_reports_checks_counts_and_refusals(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / 'drill-artifacts'
            report = pilot_backup_drill.run_backup_restore_drill(work)
            self.assertEqual(report['status'], 'pass')
            self.assertTrue(report['synthetic_only'])
            self.assertIs(report['encrypted'], False)
            self.assertEqual(report['engine'], 'corridor_lifeline.pilot_backup')
            self.assertEqual(report['manifest'], 'manifest.json')
            self.assertTrue(report['checks'])
            self.assertTrue(all(report['checks'].values()), report['checks'])

            counts = report['counts']
            self.assertEqual(counts['tenants'], 2)
            self.assertEqual(counts['users'], 2)
            self.assertEqual(counts['sessions'], 2)
            self.assertEqual(counts['readings'], 6)
            self.assertEqual(counts['readings_by_tenant'], [3, 3])
            self.assertEqual(counts['sites_by_tenant'], [2, 2])
            self.assertEqual(counts['audit_by_tenant'], [4, 4])
            self.assertEqual(counts['pilot_audit'], 8)
            self.assertGreater(counts['auth_audit'], 0)

            self.assertEqual(set(report['backup_files']),
                             {'auth.sqlite3', 'pilot.sqlite3', 'mining.sqlite3'})
            for name, entry in report['backup_files'].items():
                self.assertEqual(entry['integrity'], 'ok', name)
                self.assertRegex(entry['sha256'], r'^[0-9a-f]{64}$')
                self.assertGreater(entry['size_bytes'], 0)
                self.assertGreater(entry['table_count'], 0)
            for table, info in report['tables']['pilot.sqlite3'].items():
                self.assertRegex(info['sha256'], r'^[0-9a-f]{64}$')
                self.assertGreaterEqual(info['rows'], 0)
            self.assertEqual(report['tables']['auth.sqlite3']['tenants']['rows'], 2)
            self.assertEqual(report['tables']['pilot.sqlite3']['pilot_readings']['rows'], 6)
            self.assertEqual(report['tables']['pilot.sqlite3']['pilot_audit']['rows'], 8)

            refusals = report['refusals']
            self.assertEqual(refusals['corrupt'],
                             {'refused': True, 'error_type': 'BackupError',
                              'target_created': False})
            self.assertTrue(refusals['truncated']['refused'])
            self.assertIn(refusals['truncated']['error_type'],
                          ('BackupError', 'DatabaseError'))
            self.assertFalse(refusals['truncated']['target_created'])

            # Report/CLI output is structural only: never tenant content/identifiers.
            report_text = json.dumps(report, sort_keys=True)
            for marker in (*pilot_backup_drill.SECRET_MARKERS,):
                self.assertNotIn(marker, report_text)

            # Retained artifacts: verified manifest (no content markers), verified
            # restored DBs, and no partial corrupt/truncated target directories.
            snapshot = work / 'snapshot'
            manifest_text = (snapshot / 'manifest.json').read_text(encoding='utf-8')
            manifest = json.loads(manifest_text)
            self.assertIs(manifest['encrypted'], False)
            for marker in (*pilot_backup_drill.IDENTITY_MARKERS,):
                self.assertNotIn(marker, manifest_text)
            restored = work / 'restored-data'
            for name in ('auth.sqlite3', 'pilot.sqlite3', 'mining.sqlite3'):
                self.assertEqual((snapshot / name).stat().st_mode & 0o777, 0o600)
                self.assertEqual(verify_database(restored / name)['integrity'], 'ok')
            self.assertFalse((work / 'corrupt-target').exists())
            self.assertFalse((work / 'truncated-target').exists())
            self.assertTrue((work / 'corrupt-backup').is_dir())
            self.assertTrue((work / 'truncated-backup').is_dir())

    def test_cli_founder_command_passes_without_arguments_and_prints_structural_json(self):
        env = dict(os.environ)
        env['PYTHONDONTWRITEBYTECODE'] = '1'
        result = subprocess.run(
            [sys.executable, '-m', 'corridor_lifeline.pilot_backup_drill'],
            capture_output=True, text=True, timeout=90, cwd=str(REPO_ROOT), env=env)
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        self.assertNotIn('Traceback', result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report['status'], 'pass')
        self.assertTrue(all(report['checks'].values()))
        self.assertEqual(report['counts']['readings_by_tenant'], [3, 3])
        for marker in pilot_backup_drill.SECRET_MARKERS:
            self.assertNotIn(marker, result.stdout)

    def test_drill_fails_when_restored_table_checksum_drifts(self):
        real_fingerprint = pilot_backup_drill._database_fingerprint

        def tampered_fingerprint(directory):
            result = real_fingerprint(directory)
            if Path(directory).name == 'restored-data':
                result['pilot.sqlite3']['tables']['pilot_readings']['sha256'] = '0' * 64
            return result

        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(pilot_backup_drill, '_database_fingerprint',
                              side_effect=tampered_fingerprint):
                with self.assertRaises(pilot_backup_drill.DrillError) as caught:
                    pilot_backup_drill.run_backup_restore_drill(Path(tmp) / 'drill')
        self.assertIn('table_content_checksums_match_before_after', str(caught.exception))

    def test_drill_fails_if_restore_wrongly_accepts_corrupt_backup(self):
        def accepting_restore(backup_dir, target_dir, *, timeout_seconds=30.0):
            if Path(target_dir).name == 'corrupt-target':
                return {'files': {}, 'encrypted': False}
            return real_restore_pilot_data(backup_dir, target_dir,
                                           timeout_seconds=timeout_seconds)

        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(pilot_backup_drill, 'restore_pilot_data',
                              side_effect=accepting_restore):
                with self.assertRaises(pilot_backup_drill.DrillError) as caught:
                    pilot_backup_drill.run_backup_restore_drill(Path(tmp) / 'drill')
        self.assertIn('corrupt backup was accepted', str(caught.exception))

    def test_existing_work_dir_and_invalid_timeout_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            existing = Path(tmp) / 'already-there'
            existing.mkdir()
            with self.assertRaises(FileExistsError):
                pilot_backup_drill.run_backup_restore_drill(existing)
            for value in (0, -1, float('inf'), float('nan')):
                with self.assertRaises(ValueError):
                    pilot_backup_drill.run_backup_restore_drill(
                        Path(tmp) / 'never-created', timeout_seconds=value)


if __name__ == '__main__':
    unittest.main()
