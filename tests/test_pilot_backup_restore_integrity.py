"""A73: uncovered pilot backup/restore integrity proofs.

Synthetic temporary SQLite data only; never touches real data. Focuses on
uncovered parts: (a) exact multi-tenant table/site/reading/audit counts before
backup vs after restore into a new directory; (d) restored tenants remain
isolated over HTTP; (b) corrupt/truncated backups fail via CLI generically
with no partial target, stack trace or synthetic secret leakage.
(Existing tests cover (c): new-path only / existing target refusal.)
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline.mining_server import MiningService
from corridor_lifeline.pilot_backup import backup_pilot_data, restore_pilot_data
from corridor_lifeline.sqlite_backup import BackupError, verify_database

REPO_ROOT = Path(__file__).resolve().parents[1]
EMAIL_A = 'synthetic.alpha@example.invalid'
EMAIL_B = 'synthetic.beta@example.invalid'
PASSWORD_A = 'synthetic-alpha-password-1'
PASSWORD_B = 'synthetic-beta-password-2'
SITE_A1 = 'synthetic-site-a1'
SITE_A2 = 'synthetic-site-a2'
SITE_B1 = 'synthetic-site-b1'
SECRETS = (EMAIL_A, EMAIL_B, PASSWORD_A, PASSWORD_B, SITE_A1, SITE_A2, SITE_B1, '185000', '220000')


def reading(site_id, measured_at, fuel_level_l):
    return {'site_id': site_id, 'measured_at': measured_at,
            'tank_capacity_l': 500000, 'fuel_level_l': fuel_level_l,
            'burn_lph': 4200, 'reserve_l': 50000}


def seed_two_tenants(directory):
    service = MiningService(str(directory), '', auth_iterations=1000)
    try:
        tenant_a = service.auth.create_tenant('Synthetic Operator A')
        tenant_b = service.auth.create_tenant('Synthetic Operator B')
        user_a = service.auth.create_user(tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        user_b = service.auth.create_user(tenant_b, EMAIL_B, PASSWORD_B, 'member')
        service.auth.authenticate(EMAIL_A, PASSWORD_A)
        service.auth.authenticate(EMAIL_B, PASSWORD_B)
        service.pilot_store.insert_readings(
            tenant_a,
            [reading(SITE_A1, '2000-01-01T00:00:00+00:00', 185000),
             reading(SITE_A1, '2000-01-01T01:00:00+00:00', 184000),
             reading(SITE_A2, '2000-01-01T00:00:00+00:00', 150000)],
            actor=EMAIL_A, source='manual')
        service.pilot_store.insert_readings(
            tenant_b,
            [reading(SITE_B1, '2000-01-01T00:00:00+00:00', 220000),
             reading(SITE_B1, '2000-01-01T01:00:00+00:00', 219000)],
            actor=EMAIL_B, source='manual')
        service.pilot_store.add_audit(
            tenant_a, EMAIL_A, 'data_export', entity_id=SITE_A1,
            detail={'format': 'csv', 'row_count': 1})
        service.pilot_store.add_audit(
            tenant_b, EMAIL_B, 'data_export', entity_id=SITE_B1,
            detail={'format': 'csv', 'row_count': 1})
        return {'tenant_a': tenant_a, 'tenant_b': tenant_b,
                'user_a': user_a, 'user_b': user_b}
    finally:
        service.close()


def table_metrics(directory):
    directory = Path(directory)
    auth = sqlite3.connect('file:' + str(directory / 'auth.sqlite3') + '?mode=ro', uri=True)
    pilot = sqlite3.connect('file:' + str(directory / 'pilot.sqlite3') + '?mode=ro', uri=True)
    try:
        def scalar(db, sql):
            return db.execute(sql).fetchone()[0]
        return {
            'auth': {
                'tenants': scalar(auth, 'SELECT COUNT(*) FROM tenants'),
                'users': scalar(auth, 'SELECT COUNT(*) FROM users'),
                'sessions': scalar(auth, 'SELECT COUNT(*) FROM sessions'),
                'auth_audit': scalar(auth, 'SELECT COUNT(*) FROM auth_audit'),
                'users_by_tenant': dict(auth.execute(
                    'SELECT tenant_id, COUNT(*) FROM users GROUP BY tenant_id ORDER BY tenant_id')),
            },
            'pilot': {
                'readings': scalar(pilot, 'SELECT COUNT(*) FROM pilot_readings'),
                'audit': scalar(pilot, 'SELECT COUNT(*) FROM pilot_audit'),
                'readings_by_tenant': dict(pilot.execute(
                    'SELECT tenant_id, COUNT(*) FROM pilot_readings GROUP BY tenant_id ORDER BY tenant_id')),
                'audit_by_tenant': dict(pilot.execute(
                    'SELECT tenant_id, COUNT(*) FROM pilot_audit GROUP BY tenant_id ORDER BY tenant_id')),
                'sites_by_tenant': {tenant: [row[0] for row in pilot.execute(
                    'SELECT DISTINCT site_id FROM pilot_readings WHERE tenant_id=? ORDER BY site_id', (tenant,))]
                    for tenant in (row[0] for row in pilot.execute(
                        'SELECT DISTINCT tenant_id FROM pilot_readings ORDER BY tenant_id'))},
            },
        }
    finally:
        auth.close()
        pilot.close()


def tree_hashes(directory):
    return {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(Path(directory).iterdir()) if path.is_file()}


class PilotBackupRestoreIntegrityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.data = self.root / 'live-data'
        self.data.mkdir()
        self.ids = seed_two_tenants(self.data)
        self.backup = self.root / 'snapshot'
        self.receipt = backup_pilot_data(self.data, self.backup)

    def copy_backup(self, name):
        target = self.root / name
        shutil.copytree(self.backup, target)
        return target

    def run_cli(self, *args):
        env = dict(os.environ)
        env['PYTHONDONTWRITEBYTECODE'] = '1'
        return subprocess.run(
            [sys.executable, '-m', 'corridor_lifeline.pilot_backup', *args],
            capture_output=True, text=True, timeout=60, cwd=str(REPO_ROOT), env=env)

    def assert_cli_failure_generic(self, result, target):
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, '')
        self.assertIn('Pilot database operation failed', result.stderr)
        self.assertFalse(target.exists())
        self.assertNotIn('Traceback', result.stderr)
        self.assertNotIn('File "', result.stderr)
        self.assertNotIn('sqlite3.DatabaseError', result.stderr)
        for secret in SECRETS:
            self.assertNotIn(secret, result.stderr)

    def test_restore_reproduces_exact_multitenant_counts_and_stays_isolated(self):
        before = table_metrics(self.data)
        self.assertEqual(before['auth']['tenants'], 2)
        self.assertEqual(before['auth']['users'], 2)
        self.assertEqual(before['auth']['sessions'], 2)
        self.assertEqual(before['pilot']['readings'], 5)
        self.assertEqual(before['pilot']['readings_by_tenant'],
                         {self.ids['tenant_a']: 3, self.ids['tenant_b']: 2})
        self.assertEqual(before['pilot']['sites_by_tenant'],
                         {self.ids['tenant_a']: [SITE_A1, SITE_A2],
                          self.ids['tenant_b']: [SITE_B1]})
        self.assertGreater(before['pilot']['audit_by_tenant'][self.ids['tenant_a']], 0)
        self.assertGreater(before['pilot']['audit_by_tenant'][self.ids['tenant_b']], 0)
        live_before = tree_hashes(self.data)

        target = self.root / 'isolated-restore'
        restored = restore_pilot_data(self.backup, target)
        self.assertEqual(restored['files'], self.receipt['files'])
        self.assertFalse(restored['encrypted'])
        self.assertEqual(table_metrics(target), before)
        for name in ('auth.sqlite3', 'pilot.sqlite3', 'mining.sqlite3'):
            self.assertTrue((target / name).is_file(), name)
            self.assertEqual(verify_database(target / name)['integrity'], 'ok')
        self.assertEqual(tree_hashes(self.data), live_before)

        # Restored data is served from the new directory; tenants stay isolated.
        service = MiningService(str(target), '', auth_iterations=1000)
        server = ThreadingHTTPServer(('127.0.0.1', 0), service.handler())
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f'http://127.0.0.1:{server.server_port}'
        try:
            def request(path, body=None, cookie=''):
                headers = {'Origin': base, 'X-AtlasIQ-Token': service.csrf}
                if cookie:
                    headers['Cookie'] = cookie
                data = json.dumps(body).encode() if body is not None else None
                if data is not None:
                    headers['Content-Type'] = 'application/json'
                req = Request(base + path, data=data, headers=headers,
                              method='POST' if data is not None else 'GET')
                try:
                    resp = urlopen(req, timeout=5)
                except HTTPError as exc:
                    resp = exc
                raw = resp.read()
                ctype = resp.headers.get('Content-Type') or ''
                return resp.status, json.loads(raw) if 'json' in ctype else raw, resp.headers

            def login(email, password):
                status, payload, headers = request(
                    '/api/pilot/login', {'email': email, 'password': password}, cookie='')
                self.assertEqual(status, 200, payload)
                return headers['Set-Cookie'].split(';', 1)[0]

            cookie_a = login(EMAIL_A, PASSWORD_A)
            cookie_b = login(EMAIL_B, PASSWORD_B)
            status, principal_a, _ = request('/api/pilot/session', cookie=cookie_a)
            self.assertEqual(status, 200)
            self.assertEqual(principal_a['principal']['tenant_id'], self.ids['tenant_a'])
            status, principal_b, _ = request('/api/pilot/session', cookie=cookie_b)
            self.assertEqual(status, 200)
            self.assertEqual(principal_b['principal']['tenant_id'], self.ids['tenant_b'])

            status, sites_a, _ = request('/api/pilot/sites', cookie=cookie_a)
            self.assertEqual(status, 200)
            self.assertEqual([item['site_id'] for item in sites_a['items']], [SITE_A1, SITE_A2])
            status, sites_b, _ = request('/api/pilot/sites', cookie=cookie_b)
            self.assertEqual(status, 200)
            self.assertEqual([item['site_id'] for item in sites_b['items']], [SITE_B1])
            status, readings_a, _ = request('/api/pilot/readings', cookie=cookie_a)
            status2, readings_b, _ = request('/api/pilot/readings', cookie=cookie_b)
            self.assertEqual((status, status2), (200, 200))
            self.assertEqual(readings_a['count'], 3)
            self.assertEqual(readings_b['count'], 2)
            a_ids = {item['id'] for item in readings_a['items']}
            b_ids = {item['id'] for item in readings_b['items']}
            self.assertTrue(a_ids.isdisjoint(b_ids))
            self.assertEqual({item['site_id'] for item in readings_a['items']}, {SITE_A1, SITE_A2})
            self.assertEqual({item['site_id'] for item in readings_b['items']}, {SITE_B1})

            b_reading_id = next(iter(b_ids))
            for path in (f'/api/pilot/readings/{b_reading_id}',
                         f'/api/pilot/sites/{SITE_B1}/runway',
                         f'/api/pilot/sites/{SITE_B1}/export.csv'):
                status, payload, _ = request(path, cookie=cookie_a)
                self.assertEqual(status, 404)
                self.assertEqual(set(payload), {'error', 'request_id'})
                blob = json.dumps(payload)
                for secret in (SITE_B1, b_reading_id, EMAIL_B, self.ids['tenant_b']):
                    self.assertNotIn(secret, blob)

            audit_blob_a = json.dumps(request('/api/pilot/audit', cookie=cookie_a)[1])
            audit_blob_b = json.dumps(request('/api/pilot/audit', cookie=cookie_b)[1])
            for secret in (SITE_B1, EMAIL_B, self.ids['tenant_b'], b_reading_id):
                self.assertNotIn(secret, audit_blob_a)
            for secret in (SITE_A1, SITE_A2, EMAIL_A, self.ids['tenant_a']):
                self.assertNotIn(secret, audit_blob_b)
            export_a = request('/api/pilot/export.csv', cookie=cookie_a)[1].decode()
            export_b = request('/api/pilot/export.csv', cookie=cookie_b)[1].decode()
            self.assertIn(SITE_A1, export_a)
            self.assertIn(SITE_A2, export_a)
            self.assertNotIn(SITE_B1, export_a)
            self.assertIn(SITE_B1, export_b)
            self.assertNotIn(SITE_A1, export_b)
            self.assertNotIn(SITE_A2, export_b)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
            service.close()

    def test_corrupt_or_truncated_backup_cli_rejected_generically_no_partial_or_leak(self):
        live_before = tree_hashes(self.data)
        backup_before = tree_hashes(self.backup)

        corrupt = self.copy_backup('corrupt-snapshot')
        (corrupt / 'pilot.sqlite3').write_bytes(
            b'SYNTHETIC-CORRUPT-NOT-SQLITE-' + b'x' * 128)
        target = self.root / 'corrupt-target'
        result = self.run_cli('restore', '--backup-dir', str(corrupt),
                              '--target-dir', str(target))
        self.assert_cli_failure_generic(result, target)

        truncated = self.copy_backup('truncated-snapshot')
        snapshot = truncated / 'pilot.sqlite3'
        raw = snapshot.read_bytes()
        cut = raw[:max(1, len(raw) // 2)]
        snapshot.write_bytes(cut)
        manifest_path = truncated / 'manifest.json'
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
        manifest['files']['pilot.sqlite3']['sha256'] = hashlib.sha256(cut).hexdigest()
        manifest['files']['pilot.sqlite3']['size_bytes'] = len(cut)
        manifest_path.write_text(json.dumps(manifest), encoding='utf-8')
        target = self.root / 'truncated-target'
        result = self.run_cli('restore', '--backup-dir', str(truncated),
                              '--target-dir', str(target))
        self.assert_cli_failure_generic(result, target)

        broken_manifest = self.copy_backup('truncated-manifest')
        mpath = broken_manifest / 'manifest.json'
        mpath.write_bytes(mpath.read_bytes()[:max(1, mpath.stat().st_size // 2)])
        target = self.root / 'broken-manifest-target'
        result = self.run_cli('restore', '--backup-dir', str(broken_manifest),
                              '--target-dir', str(target))
        self.assert_cli_failure_generic(result, target)

        # API-level rejection also leaves no target and leaks no secrets/stack.
        target = self.root / 'api-corrupt-target'
        with self.assertRaises((BackupError, sqlite3.DatabaseError)) as caught:
            restore_pilot_data(corrupt, target)
        self.assertFalse(target.exists())
        message = str(caught.exception)
        self.assertNotIn('Traceback', message)
        for secret in SECRETS:
            self.assertNotIn(secret, message)
        self.assertEqual(tree_hashes(self.data), live_before)
        self.assertEqual(tree_hashes(self.backup), backup_before)


if __name__ == '__main__':
    unittest.main()
