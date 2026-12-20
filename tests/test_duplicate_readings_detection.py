"""A53 synthetic tests for read-only pre-existing duplicate readings detection.

Synthetic local temp SQLite only. No mutation, deletion, network, deployment,
secrets, provider calls or frontend/UI changes are involved.
"""
import hashlib
import importlib.util
import io
import json
import os
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from corridor_lifeline.fuel_ingestion import validate_reading
from corridor_lifeline.pilot_data import PilotStore

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'scripts' / 'check_duplicate_readings.py'
BASE = {
    'site_id': 'site-synthetic',
    'measured_at': '2026-12-18T06:00:00+08:00',
    'tank_capacity_l': '500000',
    'fuel_level_l': '185000',
    'burn_lph': '4200',
    'reserve_l': '50000',
}
ACTOR = 'operator-synthetic@example.invalid'
TENANT_A = 'ten_synthetic_a53_a'
TENANT_B = 'ten_synthetic_a53_b'
GROUP_KEYS = {'tenant_id', 'site_id', 'measured_at_utc', 'count', 'reading_ids'}
TENANT_KEYS = {
    'tenant_id', 'readings_scanned', 'malformed_readings_skipped',
    'duplicate_group_count', 'duplicate_reading_count', 'duplicate_excess_count',
}
REPORT_KEYS = {
    'check', 'mode', 'data_dir', 'database_exists', 'status', 'readings_scanned',
    'malformed_readings_skipped', 'duplicate_group_count', 'duplicate_reading_count',
    'duplicate_excess_count', 'groups', 'tenants',
}


def load_script():
    spec = importlib.util.spec_from_file_location('check_duplicate_readings', SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def validated(**overrides):
    reading, errors = validate_reading({**BASE, **overrides})
    if errors:
        raise AssertionError(errors)
    return reading


class DuplicateReadingsDetectionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.directory = Path(self.tmp.name)
        self.database = self.directory / 'pilot.sqlite3'

    def insert_ids(self, tenant, readings, *, source='csv_import'):
        store = PilotStore(self.database)
        try:
            ids = []
            for reading in readings:
                stored = store.insert_readings(
                    tenant, [reading], actor=ACTOR, source=source)
                ids.append(stored[0]['reading']['id'])
            return ids
        finally:
            store.close()

    def run_main(self, argv):
        scanner = load_script()
        stdout = io.StringIO()
        stderr = io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = scanner.main(argv)
        return code, stdout.getvalue(), stderr.getvalue()

    def test_detects_exact_duplicate_groups_and_reports_counts_and_ids_only(self):
        duplicate_reading = validated(site_id='site-dup', fuel_level_l='43219.25')
        unique_reading = validated(
            site_id='site-clean', measured_at='2026-12-18T07:00:00+08:00',
            fuel_level_l='176543.5')
        duplicate_ids = self.insert_ids(TENANT_A, [duplicate_reading] * 3)
        unique_id = self.insert_ids(TENANT_A, [unique_reading])[0]

        code, stdout, stderr = self.run_main(['--data-dir', str(self.directory)])
        self.assertEqual(code, 0, stderr)
        self.assertEqual(stderr, '')
        report = json.loads(stdout)
        self.assertEqual(set(report), REPORT_KEYS)
        self.assertEqual(report['check'], 'atlasiq-duplicate-pilot-readings')
        self.assertIn('read-only', report['mode'])
        self.assertTrue(report['database_exists'])
        self.assertEqual(report['status'], 'duplicates_found')
        self.assertEqual(report['readings_scanned'], 4)
        self.assertEqual(report['malformed_readings_skipped'], 0)
        self.assertEqual(report['duplicate_group_count'], 1)
        self.assertEqual(report['duplicate_reading_count'], 3)
        self.assertEqual(report['duplicate_excess_count'], 2)
        self.assertEqual(len(report['groups']), 1)
        group = report['groups'][0]
        self.assertEqual(set(group), GROUP_KEYS)
        self.assertEqual(group, {
            'tenant_id': TENANT_A,
            'site_id': 'site-dup',
            'measured_at_utc': '2026-12-17T22:00:00.000000+00:00',
            'count': 3,
            'reading_ids': sorted(duplicate_ids),
        })
        self.assertNotIn(unique_id, group['reading_ids'])
        self.assertEqual(len(report['tenants']), 1)
        tenant = report['tenants'][0]
        self.assertEqual(set(tenant), TENANT_KEYS)
        self.assertEqual(tenant, {
            'tenant_id': TENANT_A,
            'readings_scanned': 4,
            'malformed_readings_skipped': 0,
            'duplicate_group_count': 1,
            'duplicate_reading_count': 3,
            'duplicate_excess_count': 2,
        })
        # Only counts/IDs and grouping labels: no values, actor email or secrets.
        self.assertNotIn('43219.25', stdout)
        self.assertNotIn('176543.5', stdout)
        self.assertNotIn(ACTOR, stdout)

    def test_distinct_same_timestamp_rows_are_not_flagged(self):
        self.insert_ids(TENANT_A, [
            validated(measured_at='2026-12-18T06:00:00+08:00', fuel_level_l='185000'),
            validated(measured_at='2026-12-18T06:00:00+08:00', fuel_level_l='175000'),
            validated(measured_at='2026-12-18T06:00:00+08:00', fuel_level_l='185000',
                      burn_lph='4100'),
            validated(measured_at='2026-12-18T06:00:00+08:00', fuel_level_l='185000',
                      next_delivery_at='2026-12-19T06:00:00+08:00',
                      next_delivery_l='100000', delivery_confirmed='yes'),
        ])
        code, stdout, stderr = self.run_main(['--data-dir', str(self.directory)])
        self.assertEqual(code, 0, stderr)
        report = json.loads(stdout)
        self.assertEqual(report['status'], 'clean')
        self.assertEqual(report['readings_scanned'], 4)
        self.assertEqual(report['duplicate_group_count'], 0)
        self.assertEqual(report['duplicate_reading_count'], 0)
        self.assertEqual(report['duplicate_excess_count'], 0)
        self.assertEqual(report['groups'], [])
        self.assertEqual(report['tenants'], [{
            'tenant_id': TENANT_A,
            'readings_scanned': 4,
            'malformed_readings_skipped': 0,
            'duplicate_group_count': 0,
            'duplicate_reading_count': 0,
            'duplicate_excess_count': 0,
        }])

    def test_timezone_equivalent_exact_duplicates_use_a49_identity(self):
        ids = self.insert_ids(TENANT_A, [
            validated(measured_at='2026-12-18T06:00:00+08:00', fuel_level_l='185000'),
            validated(measured_at='2026-12-17T22:00:00+00:00', fuel_level_l='185000'),
        ])
        scanner = load_script()
        report = scanner.build_report(self.directory)
        self.assertEqual(report['duplicate_group_count'], 1)
        self.assertEqual(report['groups'], [{
            'tenant_id': TENANT_A,
            'site_id': 'site-synthetic',
            'measured_at_utc': '2026-12-17T22:00:00.000000+00:00',
            'count': 2,
            'reading_ids': sorted(ids),
        }])

    def test_cross_tenant_same_values_reported_separately(self):
        reading = validated(site_id='site-shared', fuel_level_l='165000')
        ids_a = self.insert_ids(TENANT_A, [reading] * 2)
        ids_b = self.insert_ids(TENANT_B, [reading] * 3)
        ids_clean = self.insert_ids('ten_synthetic_a53_c', [reading])

        scanner = load_script()
        report = scanner.build_report(self.directory)
        self.assertEqual(report['status'], 'duplicates_found')
        self.assertEqual(report['duplicate_group_count'], 2)
        self.assertEqual(report['duplicate_reading_count'], 5)
        self.assertEqual(report['duplicate_excess_count'], 3)
        groups = report['groups']
        self.assertEqual([group['tenant_id'] for group in groups],
                         [TENANT_A, TENANT_B])
        self.assertEqual(groups[0]['reading_ids'], sorted(ids_a))
        self.assertEqual(groups[1]['reading_ids'], sorted(ids_b))
        self.assertTrue(set(groups[0]['reading_ids']).isdisjoint(groups[1]['reading_ids']))
        self.assertNotIn(ids_clean[0], groups[0]['reading_ids'] + groups[1]['reading_ids'])
        self.assertEqual([tenant['tenant_id'] for tenant in report['tenants']],
                         [TENANT_A, TENANT_B, 'ten_synthetic_a53_c'])
        self.assertEqual(report['tenants'][0]['duplicate_group_count'], 1)
        self.assertEqual(report['tenants'][1]['duplicate_group_count'], 1)
        self.assertEqual(report['tenants'][2]['duplicate_group_count'], 0)
        self.assertEqual(report['tenants'][2]['readings_scanned'], 1)

    def test_empty_database_and_missing_directory_are_clean_and_not_created(self):
        store = PilotStore(self.database)
        store.close()
        scanner = load_script()
        report = scanner.build_report(self.directory)
        self.assertEqual(set(report), REPORT_KEYS)
        self.assertTrue(report['database_exists'])
        self.assertEqual(report['status'], 'clean')
        self.assertEqual(report['readings_scanned'], 0)
        self.assertEqual(report['duplicate_group_count'], 0)
        self.assertEqual(report['groups'], [])
        self.assertEqual(report['tenants'], [])

        missing = self.directory / 'does-not-exist'
        report = scanner.build_report(missing)
        self.assertFalse(report['database_exists'])
        self.assertEqual(report['status'], 'clean')
        self.assertEqual(report['readings_scanned'], 0)
        self.assertEqual(report['duplicate_group_count'], 0)
        self.assertEqual(report['groups'], [])
        self.assertFalse(missing.exists())
        code, stdout, stderr = self.run_main(['--data-dir', str(missing)])
        self.assertEqual(code, 0, stderr)
        self.assertEqual(json.loads(stdout)['status'], 'clean')
        self.assertFalse(missing.exists())

    def test_read_only_proof_database_bytes_mtime_and_files_unchanged(self):
        duplicate_ids = self.insert_ids(TENANT_A, [validated()] * 2)
        unrelated = self.directory / 'unrelated.txt'
        unrelated.write_text('synthetic sentinel\n', encoding='utf-8')
        before_bytes = self.database.read_bytes()
        before_hash = hashlib.sha256(before_bytes).hexdigest()
        before_stat = self.database.stat()
        before_files = sorted(path.name for path in self.directory.iterdir())

        env = dict(os.environ)
        env['SYNTHETIC_SECRET_TOKEN'] = 'never-print-this-synthetic-token'
        result = subprocess.run(
            [sys.executable, str(SCRIPT), '--data-dir', str(self.directory)],
            cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, '')
        report = json.loads(result.stdout)
        self.assertEqual(report['groups'][0]['reading_ids'], sorted(duplicate_ids))
        self.assertNotIn('never-print-this-synthetic-token', result.stdout + result.stderr)

        after_bytes = self.database.read_bytes()
        after_stat = self.database.stat()
        self.assertEqual(hashlib.sha256(after_bytes).hexdigest(), before_hash)
        self.assertEqual(after_bytes, before_bytes)
        self.assertEqual(after_stat.st_size, before_stat.st_size)
        self.assertEqual(after_stat.st_mtime_ns, before_stat.st_mtime_ns)
        self.assertEqual(sorted(path.name for path in self.directory.iterdir()),
                         before_files)
        self.assertEqual(unrelated.read_text(encoding='utf-8'), 'synthetic sentinel\n')

        # The script connection itself is query-only and refuses writes.
        scanner = load_script()
        connection = scanner._connect_readonly(self.database)
        try:
            with self.assertRaises(sqlite3.OperationalError):
                connection.execute('DELETE FROM pilot_readings')
        finally:
            connection.close()
        self.assertEqual(self.database.read_bytes(), before_bytes)

    def test_corrupt_database_returns_generic_error_and_leaves_file_unchanged(self):
        corrupt = self.directory / 'pilot.sqlite3'
        original = b'not a sqlite database: synthetic-secret-value'
        corrupt.write_bytes(original)
        code, stdout, stderr = self.run_main(['--data-dir', str(self.directory)])
        self.assertEqual(code, 1)
        self.assertEqual(stdout, '')
        self.assertNotIn('Traceback', stderr)
        self.assertNotIn('synthetic-secret-value', stderr)
        self.assertNotIn(str(self.directory), stderr)
        error = json.loads(stderr)
        self.assertEqual(set(error), {'error'})
        self.assertIn('Could not read', error['error'])
        self.assertEqual(corrupt.read_bytes(), original)


if __name__ == '__main__':
    unittest.main()
