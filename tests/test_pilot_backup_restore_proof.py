"""A195 focused proof: synthetic pilot backup/restore into a fresh store.

Audit summary (existing coverage cited, not duplicated):
- Backup helper `corridor_lifeline/pilot_backup.py` (`backup_pilot_data:95-150`,
  `restore_pilot_data:193-244`, `_read_manifest:152-190`, CLI `main:246-263`)
  copies coherent `auth.sqlite3`/`pilot.sqlite3`/optional `mining.sqlite3` via
  SQLite online backup, records SHA-256/size/integrity/table_count/user_version
  manifest with `encrypted:false`, refuses existing/symlink targets, verifies
  every snapshot/hash/integrity BEFORE creating target, and cleans partial
  target on failure. `sqlite_backup.py` owns snapshot/restore integrity and
  cleanup; docs `docs/agent-team/pilot-data-lifecycle-offboarding.md:52-88`,
  retention checklist `:88-98` and onboarding rehearsal Step 8.3 document local
  synthetic-only `encrypted:false` limits (not encryption/offsite/deletion).
- Existing tests already prove new-target refusal/manifest metadata/CLI
  roundtrip (`tests/test_a14_pilot_backup.py:44-185`), count/site multi-tenant
  restore isolation over HTTP readings/sites/audit/export and corrupt/truncated
  CLI rejection without partial target/leak (`tests/test_pilot_backup_restore_integrity.py:151-308`),
  missing/corrupt/truncated manifest, traversal, truncated/corrupt snapshot even
  with matching manifest hash, failed-restore cleanup and live/backup hash
  preservation (`tests/test_pilot_backup_negative.py:71-250`), and sqlite
  backup primitive cleanup/fsync/corruption cases (`tests/test_sqlite_backup.py`).
- Uncovered positive fresh-store delivery-bearing gap covered here only: no
  existing test restores a delivery-bearing multi-tenant synthetic dataset into
  a brand-new directory and proves fresh-store own runway/options/headline
  recomputation (confirmed/unconfirmed delivery fields), readings/sites/audit
  (including auth_entries and both audit chains), and byte-identical CSV export
  intact while same-named foreign tenant/delivery IDs/emails/levels are absent
  from every own response and generic foreign 404s leak nothing. A focused
  corrupt-auth/truncated-pilot rejection also verifies no partial restore target
  or secret/stack leak for this delivery dataset (existing negative matrix cited
  above).

Synthetic local temp SQLite/loopback only; no real data, no secrets; tests-only
unless a real defect is proven failing-first; no frontend/UI, deployment,
provider calls, package installs or buyer contact.
"""
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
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
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline.fuel_ingestion import parse_csv
from corridor_lifeline.mining_server import MiningService
from corridor_lifeline.pilot_backup import backup_pilot_data, restore_pilot_data
from corridor_lifeline.sqlite_backup import BackupError, verify_database

REPO_ROOT = Path(__file__).resolve().parents[1]
TOKEN = 'b' * 32
EMAIL_A = 'a195-alpha@example.invalid'
EMAIL_B = 'a195-beta@example.invalid'
PASSWORD_A = 'synthetic-A195-pass-alpha'
PASSWORD_B = 'synthetic-A195-pass-beta'
SHARED_SITE = 'a195-shared-site'
A_KEEP_SITE = 'a195-a-keep-site'
B_ONLY_SITE = 'a195-b-only-site'
STACK_MARKERS = (
    'Traceback', 'File "', 'sqlite3.DatabaseError', 'OperationalError',
    'RuntimeError', 'prev_hash', 'entry_hash',
)


class PilotBackupRestoreProofTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.live_dir = self.root / 'live-data'
        self.live_dir.mkdir()
        self.now = datetime.now(timezone.utc).replace(microsecond=0)

    def tearDown(self):
        self.tmp.cleanup()

    def start_server(self, data_dir):
        service = MiningService(str(data_dir), TOKEN, auth_iterations=1000)
        server = ThreadingHTTPServer(('127.0.0.1', 0), service.handler())
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        return service, server, thread

    def stop_server(self, service, server, thread):
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        service.close()

    @staticmethod
    def request(base, service, method, path, *, cookie='', body=None):
        headers = {'Origin': base, 'X-AtlasIQ-Token': service.csrf}
        if cookie:
            headers['Cookie'] = cookie
        data = None
        if body is not None:
            data = json.dumps(body).encode('utf-8')
            headers['Content-Type'] = 'application/json'
        req = Request(base + path, data=data, headers=headers, method=method)
        try:
            resp = urlopen(req, timeout=10)
        except HTTPError as exc:
            resp = exc
        raw = resp.read()
        ctype = resp.headers.get('Content-Type') or ''
        parsed = json.loads(raw.decode('utf-8')) if 'json' in ctype and raw else raw
        return resp.status, parsed, resp.headers, raw.decode('utf-8')

    def iso(self, hours):
        return (self.now + timedelta(hours=hours)).isoformat()

    def reading_body(self, site, measured_at, level, *, capacity=500000,
                     burn=4200, reserve=50000, delivery_at=None,
                     delivery_l=None, confirmed=False):
        body = {
            'site_id': site, 'measured_at': measured_at,
            'tank_capacity_l': capacity, 'fuel_level_l': level,
            'burn_lph': burn, 'reserve_l': reserve,
        }
        if delivery_at is not None:
            body.update({'next_delivery_at': delivery_at,
                         'next_delivery_l': delivery_l,
                         'delivery_confirmed': confirmed})
        return body

    def login(self, base, service, email, password):
        status, payload, headers, _raw = self.request(
            base, service, 'POST', '/api/pilot/login', cookie='',
            body={'email': email, 'password': password})
        self.assertEqual(status, 200, payload)
        cookie = headers['Set-Cookie'].split(';', 1)[0]
        return cookie, cookie.split('=', 1)[1]

    def get(self, base, service, cookie, path):
        return self.request(base, service, 'GET', path, cookie=cookie)

    @staticmethod
    def option(payload, option_id):
        matches = [item for item in payload['options']['items']
                   if item['id'] == option_id]
        return matches[0] if len(matches) == 1 else None

    @staticmethod
    def stable(payload):
        return {k: v for k, v in payload.items() if k != 'as_of'}

    def assert_no_secret(self, text, extra=()):
        for marker in (
                PASSWORD_A, PASSWORD_B, TOKEN, *STACK_MARKERS, '<', *extra):
            self.assertNotIn(marker, text)

    def tree_hashes(self, directory):
        return {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                for path in sorted(Path(directory).iterdir()) if path.is_file()}

    def test_delivery_bearing_backup_restores_fresh_store_runway_audit_export_isolated(self):
        live_service, live_server, live_thread = self.start_server(self.live_dir)
        live_base = f'http://127.0.0.1:{live_server.server_port}'
        self.addCleanup(lambda: None)
        try:
            tenant_a = live_service.auth.create_tenant('Synthetic A195 Tenant A')
            tenant_b = live_service.auth.create_tenant('Synthetic A195 Tenant B')
            live_service.auth.create_user(tenant_a, EMAIL_A, PASSWORD_A, 'admin')
            live_service.auth.create_user(tenant_b, EMAIL_B, PASSWORD_B, 'member')
            cookie_a, token_a = self.login(live_base, live_service, EMAIL_A, PASSWORD_A)
            cookie_b, token_b = self.login(live_base, live_service, EMAIL_B, PASSWORD_B)

            seeded = []
            for cookie, body in (
                    (cookie_a, self.reading_body(
                        SHARED_SITE, self.iso(-4), 160000)),
                    (cookie_a, self.reading_body(
                        SHARED_SITE, self.iso(-2), 185000,
                        delivery_at=self.iso(8), delivery_l=120000,
                        confirmed=True)),
                    (cookie_a, self.reading_body(
                        A_KEEP_SITE, self.iso(-3), 200000, capacity=550000,
                        burn=4000, delivery_at=self.iso(9), delivery_l=150000,
                        confirmed=True)),
                    (cookie_b, self.reading_body(
                        SHARED_SITE, self.iso(-4), 300000, capacity=600000,
                        burn=5000, reserve=60000)),
                    (cookie_b, self.reading_body(
                        SHARED_SITE, self.iso(-2), 260000, capacity=600000,
                        burn=5000, reserve=60000, delivery_at=self.iso(12),
                        delivery_l=220000, confirmed=True)),
                    (cookie_b, self.reading_body(
                        B_ONLY_SITE, self.iso(-2), 170000, capacity=500000,
                        burn=3000, reserve=40000, delivery_at=self.iso(6),
                        delivery_l=90000, confirmed=False))):
                status, payload, _headers, _raw = self.request(
                    live_base, live_service, 'POST', '/api/pilot/readings',
                    cookie=cookie, body=body)
                self.assertEqual(status, 201, payload)
                seeded.append(payload['reading'])
            a_reading_ids = [item['id'] for item in seeded if item['tenant_id'] == tenant_a]
            b_reading_ids = [item['id'] for item in seeded if item['tenant_id'] == tenant_b]
            b_markers = (EMAIL_B, tenant_b, B_ONLY_SITE, *b_reading_ids)
            a_markers = (EMAIL_A, tenant_a, A_KEEP_SITE, *a_reading_ids)

            # Pre-backup exports (append data_export audit rows) then full reads.
            pre = {}
            for key, cookie, path in (
                    ('a_all_csv', cookie_a, '/api/pilot/export.csv'),
                    ('a_shared_csv', cookie_a, f'/api/pilot/sites/{SHARED_SITE}/export.csv'),
                    ('a_keep_csv', cookie_a, f'/api/pilot/sites/{A_KEEP_SITE}/export.csv'),
                    ('b_all_csv', cookie_b, '/api/pilot/export.csv'),
                    ('b_shared_csv', cookie_b, f'/api/pilot/sites/{SHARED_SITE}/export.csv'),
                    ('b_only_csv', cookie_b, f'/api/pilot/sites/{B_ONLY_SITE}/export.csv')):
                status, _payload, _headers, text = self.get(
                    live_base, live_service, cookie, path)
                self.assertEqual(status, 200, path)
                self.assert_no_secret(text)
                pre[key] = text
            for key, cookie, path in (
                    ('a_sites', cookie_a, '/api/pilot/sites'),
                    ('a_readings', cookie_a, '/api/pilot/readings?limit=500'),
                    ('a_audit', cookie_a, '/api/pilot/audit'),
                    ('a_session', cookie_a, '/api/pilot/session'),
                    ('a_shared_runway', cookie_a, f'/api/pilot/sites/{SHARED_SITE}/runway'),
                    ('a_keep_runway', cookie_a, f'/api/pilot/sites/{A_KEEP_SITE}/runway'),
                    ('b_sites', cookie_b, '/api/pilot/sites'),
                    ('b_readings', cookie_b, '/api/pilot/readings?limit=500'),
                    ('b_audit', cookie_b, '/api/pilot/audit'),
                    ('b_session', cookie_b, '/api/pilot/session'),
                    ('b_shared_runway', cookie_b, f'/api/pilot/sites/{SHARED_SITE}/runway'),
                    ('b_only_runway', cookie_b, f'/api/pilot/sites/{B_ONLY_SITE}/runway')):
                status, payload, _headers, raw = self.get(
                    live_base, live_service, cookie, path)
                self.assertEqual(status, 200, (path, payload))
                pre[key] = payload
                if 'runway' in key:
                    self.assert_no_secret(raw, b_markers if key.startswith('a_') else a_markers)
                    pre[key] = self.stable(payload)
            self.assertEqual(len(pre['a_readings']['items']), 3)
            self.assertEqual(len(pre['b_readings']['items']), 3)
            self.assertEqual(pre['a_shared_runway']['runway']['hours_to_reserve'], 32.14)
            self.assertEqual(
                pre['a_shared_runway']['runway']
                ['hours_to_reserve_with_confirmed_delivery'], 60.71)
            self.assertEqual(
                self.option(pre['a_shared_runway'], 'bring_delivery_forward')
                ['delivery_litres'], 120000.0)
            self.assertEqual(pre['a_keep_runway']['runway']['hours_to_reserve'], 37.5)
            self.assertEqual(
                pre['a_keep_runway']['runway']
                ['hours_to_reserve_with_confirmed_delivery'], 75.0)
            self.assertEqual(
                self.option(pre['a_keep_runway'], 'bring_delivery_forward')
                ['delivery_litres'], 150000.0)
            self.assertEqual(pre['b_shared_runway']['runway']['hours_to_reserve'], 40.0)
            self.assertEqual(
                pre['b_shared_runway']['runway']
                ['hours_to_reserve_with_confirmed_delivery'], 84.0)
            self.assertEqual(
                self.option(pre['b_shared_runway'], 'bring_delivery_forward')
                ['delivery_litres'], 220000.0)
            b_only_bring = self.option(pre['b_only_runway'], 'bring_delivery_forward')
            self.assertIs(b_only_bring['delivery_confirmed'], False)
            self.assertIs(b_only_bring['conditional_on_unconfirmed_delivery'], True)
            self.assertEqual(b_only_bring['delivery_litres'], 90000.0)
            live_before_hashes = self.tree_hashes(self.live_dir)

            # Snapshot while live service is open (documented no quiesce helper);
            # manifest carries only structural metadata, never tenant content.
            backup_dir = self.root / 'snapshot'
            receipt = backup_pilot_data(self.live_dir, backup_dir)
            self.assertFalse(receipt['encrypted'])
            self.assertEqual(receipt['manifest'], 'manifest.json')
            self.assertEqual(set(receipt['files']),
                             {'auth.sqlite3', 'pilot.sqlite3', 'mining.sqlite3'})
            manifest_text = (backup_dir / 'manifest.json').read_text(encoding='utf-8')
            for marker in (EMAIL_A, EMAIL_B, PASSWORD_A, PASSWORD_B,
                           SHARED_SITE, A_KEEP_SITE, B_ONLY_SITE,
                           '185000', '260000', '120000', '220000'):
                self.assertNotIn(marker, manifest_text)
            for name, entry in receipt['files'].items():
                self.assertEqual(entry['integrity'], 'ok')
                self.assertRegex(entry['sha256'], r'^[0-9a-f]{64}$')
                self.assertEqual((backup_dir / name).stat().st_mode & 0o777, 0o600)
            backup_hashes = self.tree_hashes(backup_dir)

            # Restore into a brand-new directory and boot a fresh MiningService.
            restored_dir = self.root / 'restored-fresh'
            restored = restore_pilot_data(backup_dir, restored_dir)
            self.assertFalse(restored['encrypted'])
            self.assertEqual(restored['files'], receipt['files'])
            self.assertEqual(self.tree_hashes(backup_dir), backup_hashes)
            self.assertTrue((backup_dir / 'manifest.json').is_file())
            for name in ('auth.sqlite3', 'pilot.sqlite3', 'mining.sqlite3'):
                self.assertEqual((restored_dir / name).stat().st_mode & 0o777, 0o600)
                self.assertEqual(verify_database(restored_dir / name)['integrity'], 'ok')
            restored_service, restored_server, restored_thread = self.start_server(
                restored_dir)
            restored_base = f'http://127.0.0.1:{restored_server.server_port}'
            try:
                # Restored sessions authenticate without mutating audit; all
                # own readings/sites/audit/auth_entries/runway/options match
                # pre-backup live state exactly (stable sans volatile as_of).
                for key, cookie, path, marker_extra in (
                        ('a_sites', cookie_a, '/api/pilot/sites', b_markers),
                        ('a_readings', cookie_a, '/api/pilot/readings?limit=500', b_markers),
                        ('a_audit', cookie_a, '/api/pilot/audit', b_markers),
                        ('a_session', cookie_a, '/api/pilot/session', b_markers),
                        ('a_shared_runway', cookie_a,
                         f'/api/pilot/sites/{SHARED_SITE}/runway', b_markers),
                        ('a_keep_runway', cookie_a,
                         f'/api/pilot/sites/{A_KEEP_SITE}/runway', b_markers),
                        ('b_sites', cookie_b, '/api/pilot/sites', a_markers),
                        ('b_readings', cookie_b, '/api/pilot/readings?limit=500', a_markers),
                        ('b_audit', cookie_b, '/api/pilot/audit', a_markers),
                        ('b_session', cookie_b, '/api/pilot/session', a_markers),
                        ('b_shared_runway', cookie_b,
                         f'/api/pilot/sites/{SHARED_SITE}/runway', a_markers),
                        ('b_only_runway', cookie_b,
                         f'/api/pilot/sites/{B_ONLY_SITE}/runway', a_markers)):
                    status, payload, _headers, raw = self.get(
                        restored_base, restored_service, cookie, path)
                    self.assertEqual(status, 200, (key, payload))
                    self.assert_no_secret(raw, marker_extra)
                    compared = self.stable(payload) if 'runway' in key else payload
                    self.assertEqual(compared, pre[key], key)
                self.assertEqual(
                    restored_service.pilot_store.verify_audit_chain()['ok'], True)
                self.assertEqual(
                    restored_service.auth.verify_audit_chain()['ok'], True)
                # Foreign/unknown restored routes stay generic 404 no-leak.
                b_foreign_id = b_reading_ids[0]
                for path in (f'/api/pilot/readings/{b_foreign_id}',
                             f'/api/pilot/sites/{B_ONLY_SITE}/runway',
                             f'/api/pilot/sites/{B_ONLY_SITE}/export.csv'):
                    status, payload, _headers, raw = self.get(
                        restored_base, restored_service, cookie_a, path)
                    self.assertEqual(status, 404)
                    self.assertEqual(set(payload), {'error', 'request_id'})
                    self.assert_no_secret(raw, b_markers)
                # Restored CSV exports are byte-identical to pre-backup bytes
                # for own tenant/site slices and never leak foreign markers.
                for key, cookie, path, marker_extra in (
                        ('a_all_csv', cookie_a, '/api/pilot/export.csv', b_markers),
                        ('a_shared_csv', cookie_a,
                         f'/api/pilot/sites/{SHARED_SITE}/export.csv', b_markers),
                        ('a_keep_csv', cookie_a,
                         f'/api/pilot/sites/{A_KEEP_SITE}/export.csv', b_markers),
                        ('b_all_csv', cookie_b, '/api/pilot/export.csv', a_markers),
                        ('b_shared_csv', cookie_b,
                         f'/api/pilot/sites/{SHARED_SITE}/export.csv', a_markers),
                        ('b_only_csv', cookie_b,
                         f'/api/pilot/sites/{B_ONLY_SITE}/export.csv', a_markers)):
                    status, _payload, _headers, text = self.get(
                        restored_base, restored_service, cookie, path)
                    self.assertEqual(status, 200, key)
                    self.assertEqual(text, pre[key], key)
                    self.assert_no_secret(text, marker_extra)
                self.assertEqual(parse_csv(pre['a_all_csv'])[1], [])
                self.assertEqual(parse_csv(pre['b_all_csv'])[1], [])
                # Restored export side effects append only own-tenant audit rows.
                status, audit_a_after, _headers, _raw = self.get(
                    restored_base, restored_service, cookie_a, '/api/pilot/audit')
                self.assertEqual(status, 200)
                self.assertEqual(
                    [item['action'] for item in audit_a_after['items'][:3]],
                    ['data_export', 'data_export', 'data_export_all'])
                self.assertTrue(all(item['tenant_id'] == tenant_a
                                    for item in audit_a_after['items'][:3]))
                self.assertEqual(audit_a_after['items'][3:],
                                 pre['a_audit']['items'])
                status, audit_b_after, _headers, _raw = self.get(
                    restored_base, restored_service, cookie_b, '/api/pilot/audit')
                self.assertEqual(status, 200)
                self.assertEqual(
                    [item['action'] for item in audit_b_after['items'][:3]],
                    ['data_export', 'data_export', 'data_export_all'])
                self.assertTrue(all(item['tenant_id'] == tenant_b
                                    for item in audit_b_after['items'][:3]))
                self.assertEqual(audit_b_after['items'][3:],
                                 pre['b_audit']['items'])
                self.assertTrue(restored_service.pilot_store.verify_audit_chain()['ok'])
                self.assertTrue(restored_service.auth.verify_audit_chain()['ok'])
            finally:
                self.stop_server(restored_service, restored_server, restored_thread)
            self.assertEqual(self.tree_hashes(self.live_dir), live_before_hashes)
        finally:
            self.stop_server(live_service, live_server, live_thread)

    def test_corrupted_auth_or_truncated_pilot_backup_rejected_no_partial_or_leak(self):
        service = MiningService(str(self.live_dir), TOKEN, auth_iterations=1000)
        try:
            tenant_a = service.auth.create_tenant('Synthetic A195 Backup A')
            tenant_b = service.auth.create_tenant('Synthetic A195 Backup B')
            service.auth.create_user(tenant_a, EMAIL_A, PASSWORD_A, 'admin')
            service.auth.create_user(tenant_b, EMAIL_B, PASSWORD_B, 'member')
            service.pilot_store.insert_readings(tenant_a, [{
                'site_id': SHARED_SITE, 'measured_at': self.iso(-2),
                'tank_capacity_l': 500000, 'fuel_level_l': 185000,
                'burn_lph': 4200, 'reserve_l': 50000,
                'next_delivery_at': self.iso(8), 'next_delivery_l': 120000,
                'delivery_confirmed': True}], actor=EMAIL_A, source='manual')
            service.pilot_store.insert_readings(tenant_b, [{
                'site_id': B_ONLY_SITE, 'measured_at': self.iso(-2),
                'tank_capacity_l': 500000, 'fuel_level_l': 170000,
                'burn_lph': 3000, 'reserve_l': 40000}],
                actor=EMAIL_B, source='manual')
        finally:
            service.close()
        backup_dir = self.root / 'snapshot-neg'
        backup_pilot_data(self.live_dir, backup_dir)
        live_hashes = self.tree_hashes(self.live_dir)
        backup_hashes = self.tree_hashes(backup_dir)
        secrets = (EMAIL_A, EMAIL_B, PASSWORD_A, PASSWORD_B,
                   SHARED_SITE, B_ONLY_SITE, '120000', '185000')

        # Corrupt auth snapshot bytes (manifest hash untouched): fail before target.
        corrupt_auth = self.root / 'corrupt-auth-backup'
        shutil.copytree(backup_dir, corrupt_auth)
        (corrupt_auth / 'auth.sqlite3').write_bytes(
            b'SYNTHETIC-CORRUPT-AUTH-SNAPSHOT-' + b'x' * 256)
        target = self.root / 'corrupt-auth-target'
        with self.assertRaises((BackupError, sqlite3.DatabaseError)) as caught:
            restore_pilot_data(corrupt_auth, target)
        self.assertFalse(target.exists())
        self.assert_no_secret(str(caught.exception), secrets)
        self.assertEqual(self.tree_hashes(self.live_dir), live_hashes)
        self.assertEqual(self.tree_hashes(backup_dir), backup_hashes)

        # Truncated pilot snapshot with matching updated manifest hash/size:
        # integrity check still rejects before creating any partial target.
        truncated = self.root / 'truncated-pilot-backup'
        shutil.copytree(backup_dir, truncated)
        pilot_path = truncated / 'pilot.sqlite3'
        raw = pilot_path.read_bytes()
        cut = raw[:max(1, len(raw) // 2)]
        pilot_path.write_bytes(cut)
        manifest_path = truncated / 'manifest.json'
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
        manifest['files']['pilot.sqlite3']['sha256'] = hashlib.sha256(cut).hexdigest()
        manifest['files']['pilot.sqlite3']['size_bytes'] = len(cut)
        manifest_path.write_text(json.dumps(manifest), encoding='utf-8')
        target2 = self.root / 'truncated-pilot-target'
        env = dict(os.environ)
        env['PYTHONDONTWRITEBYTECODE'] = '1'
        result = subprocess.run(
            [sys.executable, '-m', 'corridor_lifeline.pilot_backup', 'restore',
             '--backup-dir', str(truncated), '--target-dir', str(target2)],
            capture_output=True, text=True, timeout=60, cwd=str(REPO_ROOT), env=env)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, '')
        self.assertIn('Pilot database operation failed', result.stderr)
        self.assertFalse(target2.exists())
        self.assert_no_secret(result.stderr, secrets)
        self.assertEqual(self.tree_hashes(self.live_dir), live_hashes)
        self.assertEqual(self.tree_hashes(backup_dir), backup_hashes)
        for name in ('auth.sqlite3', 'pilot.sqlite3'):
            self.assertEqual(verify_database(self.live_dir / name)['integrity'], 'ok')


if __name__ == '__main__':
    unittest.main()
