"""A292/A440 tests for the founder-runnable synthetic backup/restore drill.

Synthetic temporary SQLite/loopback only; no real data, secrets, cloud or
provider calls. The drill module exercises the existing backup/restore engine
(audited in its docstring) rather than duplicating backup implementation. A440
adds local/synthetic stage timings and corrupt/delete working-copy recovery.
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


    def test_timings_local_synthetic_and_damage_recovery_proof_is_deterministic(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / 'drill-with-recovery'
            report = pilot_backup_drill.run_backup_restore_drill(work)
            timings = report['timings']
            self.assertEqual(timings['measurement_scope'],
                             'local_synthetic_only')
            self.assertEqual(timings['clock'], 'time.monotonic')
            self.assertIs(timings['off_box_transfer'], False)
            stages = timings['stages_seconds']
            self.assertEqual(set(stages), {
                'seed_synthetic_seconds', 'backup_snapshot_seconds',
                'initial_restore_seconds',
                'damage_simulate_and_restore_seconds'})
            for value in (*stages.values(), timings['total_seconds']):
                self.assertIsInstance(value, float)
                self.assertGreaterEqual(value, 0.0)
                self.assertLess(value, 60.0)
            self.assertGreaterEqual(
                timings['total_seconds'], max(stages.values()))

            recovery = report['recovery']
            self.assertEqual(recovery['simulated_loss'],
                             'live_copy_auth_corrupted_pilot_deleted_then_copy_deleted')
            self.assertEqual(recovery['damage_checks'], {
                'auth_corrupt_rejected': True,
                'pilot_deleted': True,
                'copy_deleted_before_restore': True})
            self.assertEqual(set(recovery['restored_files']),
                             set(report['backup_files']))
            self.assertEqual(recovery['restored_file_integrity'], {
                name: 'ok' for name in recovery['restored_files']})
            self.assertIs(recovery['table_counts_match_before_after'], True)
            self.assertIs(
                recovery['table_content_checksums_match_before_after'], True)
            self.assertIs(recovery['tenant_counts_match_before_after'], True)
            self.assertIs(recovery['tenant_isolation_verified'], True)
            self.assertIs(recovery['live_source_unchanged'], True)
            self.assertIs(recovery['backup_unchanged'], True)
            for key in (
                    'damaged_copy_corruption_and_loss_detected',
                    'damaged_copy_deleted_before_restore',
                    'recovery_receipt_matches_backup',
                    'recovery_table_counts_match_before_after',
                    'recovery_table_content_checksums_match_before_after',
                    'recovery_file_integrity_ok',
                    'recovery_tenant_counts_match_before_after',
                    'recovery_tenant_isolation_verified',
                    'recovery_live_source_unchanged',
                    'recovery_backup_unchanged'):
                self.assertIs(report['checks'][key], True, key)
            self.assertFalse((work / 'damaged-live-copy').exists())
            recovered = work / 'recovered-after-loss'
            self.assertTrue(recovered.is_dir())
            for name in report['backup_files']:
                self.assertEqual(
                    verify_database(recovered / name)['integrity'], 'ok', name)
            for marker in pilot_backup_drill.SECRET_MARKERS:
                self.assertNotIn(marker, json.dumps(report, sort_keys=True))

            # A second run has the same deterministic structural result; only
            # local timing numbers and content-derived hashes may vary.
            with tempfile.TemporaryDirectory() as tmp2:
                report2 = pilot_backup_drill.run_backup_restore_drill(
                    Path(tmp2) / 'drill-with-recovery-2')
            for key in ('status', 'synthetic_only', 'engine', 'manifest',
                        'encrypted', 'counts', 'checks', 'refusals',
                        'recovery'):
                self.assertEqual(report[key], report2[key], key)
            self.assertEqual(set(report['timings']),
                             set(report2['timings']))
            self.assertEqual(set(report['timings']['stages_seconds']),
                             set(report2['timings']['stages_seconds']))
            self.assertEqual(report['timings']['measurement_scope'],
                             report2['timings']['measurement_scope'])

    def test_drill_fails_when_recovered_table_checksum_drifts(self):
        real_fingerprint = pilot_backup_drill._database_fingerprint

        def tampered_fingerprint(directory):
            result = real_fingerprint(directory)
            if Path(directory).name == 'recovered-after-loss':
                result['pilot.sqlite3']['tables']['pilot_readings']['sha256'] = '0' * 64
            return result

        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(pilot_backup_drill, '_database_fingerprint',
                              side_effect=tampered_fingerprint):
                with self.assertRaises(pilot_backup_drill.DrillError) as caught:
                    pilot_backup_drill.run_backup_restore_drill(Path(tmp) / 'drill')
        self.assertIn(
            'recovery_table_content_checksums_match_before_after',
            str(caught.exception))


if __name__ == '__main__':
    unittest.main()
