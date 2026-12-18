"""Tests for the stdlib-only, read-only ops check script (A7)."""
import ast
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from corridor_lifeline.mining_server import MiningService

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts' / 'ops_check.py'


def load_script():
    spec = importlib.util.spec_from_file_location('ops_check', SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class OpsCheckTests(unittest.TestCase):
    READING = {
        'site_id': 'site-a', 'measured_at': '2026-12-19T06:00:00+08:00',
        'tank_capacity_l': 500000, 'fuel_level_l': 185000,
        'burn_lph': 4200, 'reserve_l': 50000,
    }

    def seed(self, directory):
        service = MiningService(directory, '', auth_iterations=1000)
        try:
            tenant = service.auth.create_tenant('Operator A')
            service.auth.create_user(tenant, 'pilot@example.com', 'correct-horse-12')
            service.pilot_store.insert_readings(
                tenant, [self.READING], actor='pilot@example.com', source='manual')
            service.pilot_store.add_audit(
                tenant, 'pilot@example.com', 'data_export', entity_id=None,
                detail={'actor': 'pilot@example.com', 'format': 'csv'})
            return tenant
        finally:
            service.close()

    def test_script_is_stdlib_only_and_has_no_network_imports(self):
        tree = ast.parse(SCRIPT.read_text())
        roots = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                roots.update(alias.name.split('.')[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                roots.add(node.module.split('.')[0])
        allowed = {'argparse', 'datetime', 'hashlib', 'json', 'os', 'pathlib', 'sqlite3', 'sys'}
        self.assertTrue(roots <= allowed, f'unexpected imports: {sorted(roots - allowed)}')
        self.assertFalse(roots & {'socket', 'urllib', 'http', 'requests', 'ftplib', 'smtplib', 'ssl'})

    def test_missing_data_dir_is_reported_and_not_created(self):
        ops = load_script()
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / 'does-not-exist'
            report = ops.build_report(str(missing), environ={})
            self.assertTrue(report['healthy'])
            self.assertFalse(missing.exists())
            for name in ('mining.sqlite3', 'auth.sqlite3', 'pilot.sqlite3'):
                self.assertFalse(report['databases'][name]['exists'])
                self.assertEqual(report['databases'][name]['integrity'], 'missing')
            self.assertEqual(report['flags']['ATLASIQ_PILOT_ONLY'], 'unset (default false)')
            self.assertEqual(report['flags']['ATLASIQ_CLOUD_AUTO_AI'], 'unset (default false)')

    def test_report_counts_audit_and_redacts_emails(self):
        ops = load_script()
        with tempfile.TemporaryDirectory() as tmp:
            tenant = self.seed(tmp)
            report = ops.build_report(tmp, environ={'ATLASIQ_PILOT_ONLY': 'true',
                                                    'ATLASIQ_CLOUD_AUTO_AI': 'false'}, limit=5)
            self.assertTrue(report['healthy'])
            self.assertEqual(report['flags'], {'ATLASIQ_PILOT_ONLY': 'true',
                                               'ATLASIQ_CLOUD_AUTO_AI': 'false'})
            for name in ('mining.sqlite3', 'auth.sqlite3', 'pilot.sqlite3'):
                db = report['databases'][name]
                self.assertTrue(db['exists'])
                self.assertEqual(db['integrity'], 'ok')
                self.assertGreater(db['size_bytes'], 0)
            auth = report['databases']['auth.sqlite3']
            self.assertEqual(auth['tenants_count'], 1)
            self.assertEqual(auth['users_count'], 1)
            self.assertEqual(auth['sessions_count'], 0)
            self.assertEqual(auth['active_sessions'], 0)
            self.assertEqual(auth['auth_audit_count'], 2)
            events = [row['event'] for row in auth['recent_auth_audit']]
            self.assertIn('tenant_created', events)
            self.assertIn('user_created', events)
            pilot = report['databases']['pilot.sqlite3']
            self.assertEqual(pilot['pilot_readings_count'], 1)
            self.assertEqual(pilot['pilot_audit_count'], 2)
            self.assertEqual(pilot['readings_by_tenant'], {tenant: 1})
            self.assertEqual(pilot['audit_by_tenant'], {tenant: 2})
            actions = [row['action'] for row in pilot['recent_pilot_audit']]
            self.assertEqual(actions, ['data_export', 'reading_manual'])
            expected_ref = hashlib.sha256(b'pilot@example.com').hexdigest()[:8]
            self.assertEqual(pilot['recent_pilot_audit'][0]['actor_ref'], expected_ref)
            dumped = json.dumps(report, sort_keys=True)
            self.assertNotIn('pilot@example.com', dumped)
            self.assertNotIn('correct-horse-12', dumped)
            self.assertNotIn('185000', dumped)

    def test_report_is_read_only_and_leaves_databases_unchanged(self):
        ops = load_script()
        with tempfile.TemporaryDirectory() as tmp:
            self.seed(tmp)
            before = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                      for p in Path(tmp).iterdir() if p.is_file()}
            listing_before = sorted(p.name for p in Path(tmp).iterdir())
            report = ops.build_report(tmp)
            self.assertTrue(report['healthy'])
            after = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                     for p in Path(tmp).iterdir() if p.is_file()}
            self.assertEqual(before, after)
            self.assertEqual(listing_before, sorted(p.name for p in Path(tmp).iterdir()))

    def test_invalid_flag_state_never_echoes_value(self):
        ops = load_script()
        report = ops.build_report('/nonexistent-ops-check-dir', environ={
            'ATLASIQ_PILOT_ONLY': 'secret-ish-invalid-value',
            'ATLASIQ_CLOUD_AUTO_AI': 'TRUE'})
        self.assertEqual(report['flags']['ATLASIQ_PILOT_ONLY'], 'invalid (startup fails closed)')
        self.assertEqual(report['flags']['ATLASIQ_CLOUD_AUTO_AI'], 'invalid (startup fails closed)')
        self.assertNotIn('secret-ish-invalid-value', json.dumps(report))

    def test_corrupt_database_reports_unhealthy_and_cli_exit_one(self):
        ops = load_script()
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / 'mining.sqlite3').write_bytes(b'not a sqlite database')
            report = ops.build_report(tmp)
            self.assertFalse(report['healthy'])
            self.assertFalse(report['databases']['mining.sqlite3']['integrity'] == 'ok')
            result = subprocess.run([sys.executable, str(SCRIPT), '--data-dir', tmp],
                                    capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 1)
            parsed = json.loads(result.stdout)
            self.assertFalse(parsed['healthy'])

    def test_cli_emits_json_for_seeded_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            tenant = self.seed(tmp)
            result = subprocess.run([sys.executable, str(SCRIPT), '--data-dir', tmp, '--limit', '3'],
                                    capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            parsed = json.loads(result.stdout)
            self.assertTrue(parsed['healthy'])
            self.assertEqual(parsed['databases']['pilot.sqlite3']['readings_by_tenant'], {tenant: 1})
            self.assertNotIn('pilot@example.com', result.stdout)


if __name__ == '__main__':
    unittest.main()
