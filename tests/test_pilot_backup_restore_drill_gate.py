"""A537 pilot-gate proof: backup/restore drill evidence gate.

Synthetic private SQLite and local loopback only; no real/customer data,
secrets, network/provider/LLM/email/deployment calls. **NOT YET READY FOR
PILOTS** retained.

Audit first (read-only):
- ``corridor_lifeline/pilot_backup.py`` owns the local snapshot set for
  required ``auth.sqlite3``/``pilot.sqlite3`` (plus existing
  ``mining.sqlite3``), SHA-256 manifest, new-path-only restore and pre-target
  snapshot verification; snapshots are explicitly ``encrypted: false`` and
  manifests exclude row content/credentials.
- ``corridor_lifeline/sqlite_backup.py`` uses SQLite's online backup API,
  verifies integrity/table count/user_version, publishes via same-directory
  temp + hard link (no clobber) and restores only to a new verified path.
- ``corridor_lifeline/pilot_backup_drill.py`` runs a founder-runnable synthetic
  end-to-end drill with two tenants, source/damage recovery, corrupt and
  truncated backup refusal, structural counts/checksums only, and local
  monotonic stage timings.
- Existing tests ``test_pilot_backup_drill.py``/``test_pilot_agent_stores_backup_gate.py``
  cover standalone drill and agent stores; this gate independently proves
  seeded tenant backup -> source wipe -> restored integrity/isolation,
  corrupted-backup fail-closed secret-free behavior and deterministic drill
  report structure/counts without editing any production module, server, CLI,
  OpenAPI or existing test.
"""
from __future__ import annotations

import hashlib
from http.server import ThreadingHTTPServer
import json
import math
from pathlib import Path
import shutil
import sqlite3
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline import pilot_backup_drill
from corridor_lifeline.mining_server import MiningService
from corridor_lifeline.pilot_backup import (
    MANIFEST_NAME, backup_pilot_data, restore_pilot_data,
)
from corridor_lifeline.sqlite_backup import BackupError, verify_database

TENANT_A_NAME = 'Synthetic A537 Operator Alpha'
TENANT_B_NAME = 'Synthetic A537 Operator Bravo'
EMAIL_A = 'synthetic.a537.alpha@example.invalid'
EMAIL_B = 'synthetic.a537.beta@example.invalid'
PASSWORD_A = 'synthetic-a537-alpha-password-1'
PASSWORD_B = 'synthetic-a537-beta-password-2'
SHARED_SITE = 'synthetic-a537-shared-site'
A_SITE = 'synthetic-a537-alpha-site'
B_SITE = 'synthetic-a537-beta-site'
SECRET_MARKERS = (
    TENANT_A_NAME, TENANT_B_NAME, EMAIL_A, EMAIL_B, PASSWORD_A, PASSWORD_B,
    SHARED_SITE, A_SITE, B_SITE, 'SYNTHETIC-A537-CORRUPT-MARKER',
)


def sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def tree_hashes(directory):
    return {path.name: sha256_file(path)
            for path in sorted(Path(directory).iterdir()) if path.is_file()}


def canonical_row(row):
    values = []
    for value in row:
        if isinstance(value, (bytes, bytearray, memoryview)):
            values.append({'bytes_hex': bytes(value).hex()})
        else:
            values.append(value)
    return json.dumps(values, ensure_ascii=True, separators=(',', ':'),
                      sort_keys=True)


def database_fingerprint(directory):
    result = {}
    for path in sorted(Path(directory).glob('*.sqlite3')):
        connection = sqlite3.connect(
            path.resolve().as_uri() + '?mode=ro', uri=True, timeout=0.1)
        try:
            tables = [row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
            table_info = {}
            for table in tables:
                rows = connection.execute(
                    'SELECT * FROM "' + table.replace('"', '""') + '"').fetchall()
                digest = hashlib.sha256()
                for line in sorted(canonical_row(row) for row in rows):
                    digest.update(line.encode('ascii') + b'\n')
                table_info[table] = {'rows': len(rows), 'sha256': digest.hexdigest()}
        finally:
            connection.close()
        result[path.name] = {
            'sha256': sha256_file(path),
            'size_bytes': path.stat().st_size,
            'integrity': verify_database(path)['integrity'],
            'tables': table_info,
        }
    return result


def seed_synthetic_live_dir(base):
    live_dir = Path(base) / 'live-data'
    live_dir.mkdir(mode=0o700)
    service = MiningService(str(live_dir), '', auth_iterations=1000)
    try:
        tenant_a = service.auth.create_tenant(TENANT_A_NAME)
        tenant_b = service.auth.create_tenant(TENANT_B_NAME)
        service.auth.create_user(tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        service.auth.create_user(tenant_b, EMAIL_B, PASSWORD_B, 'member')
        service.auth.authenticate(EMAIL_A, PASSWORD_A)
        service.auth.authenticate(EMAIL_B, PASSWORD_B)

        def reading(site_id, measured_at, level):
            return {
                'site_id': site_id,
                'measured_at': measured_at,
                'tank_capacity_l': 500000,
                'fuel_level_l': level,
                'burn_lph': 4200,
                'reserve_l': 50000,
            }

        service.pilot_store.insert_readings(
            tenant_a,
            [reading(SHARED_SITE, '2000-01-01T00:00:00+00:00', 185000),
             reading(A_SITE, '2000-01-01T01:00:00+00:00', 184000),
             reading(A_SITE, '2000-01-01T02:00:00+00:00', 183000)],
            actor=EMAIL_A, source='manual')
        service.pilot_store.insert_readings(
            tenant_b,
            [reading(SHARED_SITE, '2000-01-01T00:00:00+00:00', 220000),
             reading(SHARED_SITE, '2000-01-01T01:00:00+00:00', 219000),
             reading(B_SITE, '2000-01-01T02:00:00+00:00', 170000)],
            actor=EMAIL_B, source='manual')
        service.pilot_store.add_audit(
            tenant_a, EMAIL_A, 'data_export', entity_id=A_SITE,
            detail={'format': 'csv', 'row_count': 1})
        service.pilot_store.add_audit(
            tenant_b, EMAIL_B, 'data_export', entity_id=B_SITE,
            detail={'format': 'csv', 'row_count': 1})
        ids = {
            'tenant_a': tenant_a, 'tenant_b': tenant_b,
            'email_a': EMAIL_A, 'email_b': EMAIL_B,
            'password_a': PASSWORD_A, 'password_b': PASSWORD_B,
            'sites_a': {SHARED_SITE, A_SITE},
            'sites_b': {SHARED_SITE, B_SITE},
        }
        return live_dir, ids
    finally:
        service.close()


def http_request(base, csrf, path, *, method='GET', body=None, cookie=''):
    headers = {'Origin': base, 'X-AtlasIQ-Token': csrf}
    if cookie:
        headers['Cookie'] = cookie
    data = None
    if body is not None:
        data = json.dumps(body).encode('utf-8')
        headers['Content-Type'] = 'application/json'
    request = Request(base + path, data=data, headers=headers, method=method)
    try:
        response = urlopen(request, timeout=10)
    except HTTPError as exc:
        response = exc
    raw = response.read()
    content_type = response.headers.get('Content-Type') or ''
    payload = (json.loads(raw.decode('utf-8'))
               if 'json' in content_type and raw
               else raw.decode('utf-8'))
    return response.status, payload, response.headers, raw.decode('utf-8')


def assert_restored_tenant_isolation(restored_dir, ids):
    service = MiningService(str(restored_dir), '', auth_iterations=1000)
    server = ThreadingHTTPServer(('127.0.0.1', 0), service.handler())
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = 'http://127.0.0.1:%d' % server.server_port
    try:
        def login(email, password):
            status, payload, headers, raw = http_request(
                base, service.csrf, '/api/pilot/login', method='POST',
                body={'email': email, 'password': password})
            if status != 200:
                raise AssertionError('restored tenant login failed')
            cookie_header = headers.get('Set-Cookie') or ''
            if not cookie_header:
                raise AssertionError('restored tenant login returned no cookie')
            return cookie_header.split(';', 1)[0]

        cookie_a = login(EMAIL_A, PASSWORD_A)
        cookie_b = login(EMAIL_B, PASSWORD_B)
        for cookie, tenant_id, sites in (
                (cookie_a, ids['tenant_a'], ids['sites_a']),
                (cookie_b, ids['tenant_b'], ids['sites_b'])):
            status, payload, _headers, _raw = http_request(
                base, service.csrf, '/api/pilot/session', cookie=cookie)
            if status != 200 or payload['principal']['tenant_id'] != tenant_id:
                raise AssertionError('restored session tenant mismatch')
            status, payload, _headers, _raw = http_request(
                base, service.csrf, '/api/pilot/readings?limit=500', cookie=cookie)
            if status != 200 or payload['count'] != 3:
                raise AssertionError('restored reading count mismatch')
            if {item['site_id'] for item in payload['items']} != sites:
                raise AssertionError('restored reading site scope mismatch')
            if any(item['tenant_id'] != tenant_id for item in payload['items']):
                raise AssertionError('restored reading tenant mismatch')
        # Cross-tenant reads are fixed generic 404s with no foreign markers.
        connection = sqlite3.connect(
            (Path(restored_dir) / 'pilot.sqlite3').resolve().as_uri() + '?mode=ro',
            uri=True)
        try:
            b_id = connection.execute(
                'SELECT id FROM pilot_readings WHERE tenant_id=? LIMIT 1',
                (ids['tenant_b'],)).fetchone()[0]
        finally:
            connection.close()
        for path in ('/api/pilot/readings/' + str(b_id),
                     '/api/pilot/sites/' + B_SITE + '/runway'):
            status, payload, _headers, raw = http_request(
                base, service.csrf, path, cookie=cookie_a)
            if status != 404 or set(payload) != {'error', 'request_id'}:
                raise AssertionError('foreign restored route not generic 404')
            for marker in SECRET_MARKERS:
                if marker in raw:
                    raise AssertionError('foreign restored 404 leaked a marker')
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        service.close()


class BackupRestoreDrillGateTests(unittest.TestCase):
    def test_seeded_tenant_backup_source_wipe_restore_integrity_and_isolation(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            live_dir, ids = seed_synthetic_live_dir(base)
            before_fingerprint = database_fingerprint(live_dir)
            self.assertIn('auth.sqlite3', before_fingerprint)
            self.assertIn('pilot.sqlite3', before_fingerprint)
            backup_dir = base / 'snapshot'
            receipt = backup_pilot_data(live_dir, backup_dir, timeout_seconds=30)
            self.assertIs(receipt['encrypted'], False)
            self.assertEqual(set(receipt['files']),
                             {'auth.sqlite3', 'pilot.sqlite3', 'mining.sqlite3'})
            manifest_text = (backup_dir / MANIFEST_NAME).read_text(encoding='utf-8')
            manifest = json.loads(manifest_text)
            self.assertIs(manifest['encrypted'], False)
            for marker in SECRET_MARKERS:
                self.assertNotIn(marker, manifest_text)
            for name, entry in receipt['files'].items():
                self.assertEqual(entry['integrity'], 'ok')
                self.assertEqual(sha256_file(backup_dir / name), entry['sha256'])
                self.assertEqual(manifest['files'][name]['sha256'], entry['sha256'])
                self.assertEqual((backup_dir / name).stat().st_mode & 0o777, 0o600)
            backup_tree_before = tree_hashes(backup_dir)

            # Wipe the seeded source directory before restoring.
            shutil.rmtree(live_dir)
            self.assertFalse(live_dir.exists())
            restored_dir = base / 'restored-data'
            restored = restore_pilot_data(backup_dir, restored_dir,
                                          timeout_seconds=30)
            self.assertEqual(restored['files'], receipt['files'])
            self.assertFalse(live_dir.exists())
            self.assertEqual(tree_hashes(backup_dir), backup_tree_before)

            for name in receipt['files']:
                self.assertEqual(verify_database(restored_dir / name)['integrity'],
                                 'ok')
            after_fingerprint = database_fingerprint(restored_dir)
            # Online SQLite backup can normalize page layout/header bytes, so
            # compare integrity and canonical per-table row content/checksums
            # (the drill's structural contract), not raw live-file layout.
            for name in before_fingerprint:
                self.assertEqual(after_fingerprint[name]['integrity'], 'ok')
                self.assertEqual(after_fingerprint[name]['tables'],
                                 before_fingerprint[name]['tables'])
                self.assertEqual(
                    after_fingerprint[name]['sha256'],
                    restored['files'][name]['sha256'])
            # Direct restored tenant isolation / counts before opening a service.
            connection = sqlite3.connect(
                (restored_dir / 'pilot.sqlite3').resolve().as_uri() + '?mode=ro',
                uri=True)
            try:
                counts = dict(connection.execute(
                    'SELECT tenant_id, COUNT(*) FROM pilot_readings '
                    'GROUP BY tenant_id').fetchall())
                self.assertEqual(counts, {ids['tenant_a']: 3, ids['tenant_b']: 3})
                sites_a = {row[0] for row in connection.execute(
                    'SELECT DISTINCT site_id FROM pilot_readings WHERE tenant_id=?',
                    (ids['tenant_a'],))}
                sites_b = {row[0] for row in connection.execute(
                    'SELECT DISTINCT site_id FROM pilot_readings WHERE tenant_id=?',
                    (ids['tenant_b'],))}
                self.assertEqual(sites_a, ids['sites_a'])
                self.assertEqual(sites_b, ids['sites_b'])
                audits = dict(connection.execute(
                    'SELECT tenant_id, COUNT(*) FROM pilot_audit '
                    'GROUP BY tenant_id').fetchall())
                self.assertEqual(audits, {ids['tenant_a']: 4, ids['tenant_b']: 4})
            finally:
                connection.close()
            assert_restored_tenant_isolation(restored_dir, ids)
            self.assertFalse(live_dir.exists())

    def test_corrupted_backup_fails_closed_secret_free_without_partial_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            live_dir, _ids = seed_synthetic_live_dir(base)
            backup_dir = base / 'snapshot'
            receipt = backup_pilot_data(live_dir, backup_dir, timeout_seconds=30)
            original_snapshot = (backup_dir / 'pilot.sqlite3').read_bytes()
            original_tree = tree_hashes(backup_dir)

            # 1) Corrupt snapshot bytes and rewrite manifest hash/size so the
            # manifest hash check passes; restore must still fail closed.
            corrupt_dir = base / 'corrupt-backup'
            shutil.copytree(backup_dir, corrupt_dir)
            corrupt_bytes = (b'SYNTHETIC-A537-CORRUPT-MARKER-' + b'x' * 512)
            (corrupt_dir / 'pilot.sqlite3').write_bytes(corrupt_bytes)
            manifest_path = corrupt_dir / MANIFEST_NAME
            manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
            manifest['files']['pilot.sqlite3']['sha256'] = hashlib.sha256(
                corrupt_bytes).hexdigest()
            manifest['files']['pilot.sqlite3']['size_bytes'] = len(corrupt_bytes)
            manifest['files']['pilot.sqlite3']['integrity'] = 'ok'
            manifest_path.write_text(
                json.dumps(manifest, indent=2, sort_keys=True) + '\n',
                encoding='utf-8')
            target = base / 'corrupt-target'
            with self.assertRaises((BackupError, sqlite3.DatabaseError)) as ctx:
                restore_pilot_data(corrupt_dir, target, timeout_seconds=30)
            self.assertFalse(target.exists())
            error_text = str(ctx.exception)
            for marker in SECRET_MARKERS:
                self.assertNotIn(marker, error_text)
            self.assertNotIn('Traceback', error_text)

            # 2) Manifest hash mismatch (snapshot modified after manifest) also
            # refuses before creating a target and never echoes row content.
            mismatch_dir = base / 'mismatch-backup'
            shutil.copytree(backup_dir, mismatch_dir)
            (mismatch_dir / 'auth.sqlite3').write_bytes(
                original_snapshot + b'\x00')
            mismatch_target = base / 'mismatch-target'
            with self.assertRaises((BackupError, sqlite3.DatabaseError)) as ctx2:
                restore_pilot_data(mismatch_dir, mismatch_target,
                                   timeout_seconds=30)
            self.assertFalse(mismatch_target.exists())
            self.assertNotIn('Traceback', str(ctx2.exception))
            for marker in SECRET_MARKERS:
                self.assertNotIn(marker, str(ctx2.exception))

            # 3) Truncated snapshot with matching rewritten manifest refused.
            truncated_dir = base / 'truncated-backup'
            shutil.copytree(backup_dir, truncated_dir)
            truncated = original_snapshot[:max(1, len(original_snapshot) // 2)]
            (truncated_dir / 'pilot.sqlite3').write_bytes(truncated)
            truncated_manifest_path = truncated_dir / MANIFEST_NAME
            truncated_manifest = json.loads(
                truncated_manifest_path.read_text(encoding='utf-8'))
            truncated_manifest['files']['pilot.sqlite3']['sha256'] = (
                hashlib.sha256(truncated).hexdigest())
            truncated_manifest['files']['pilot.sqlite3']['size_bytes'] = len(truncated)
            truncated_manifest_path.write_text(
                json.dumps(truncated_manifest, indent=2, sort_keys=True) + '\n',
                encoding='utf-8')
            truncated_target = base / 'truncated-target'
            with self.assertRaises((BackupError, sqlite3.DatabaseError)) as ctx3:
                restore_pilot_data(truncated_dir, truncated_target,
                                   timeout_seconds=30)
            self.assertFalse(truncated_target.exists())
            for marker in SECRET_MARKERS:
                self.assertNotIn(marker, str(ctx3.exception))

            # Original verified snapshot/live source were not changed and a
            # clean restore remains possible after refusals.
            self.assertEqual(tree_hashes(backup_dir), original_tree)
            self.assertEqual(receipt['encrypted'], False)
            clean_target = base / 'clean-after-refusals'
            restored = restore_pilot_data(backup_dir, clean_target,
                                          timeout_seconds=30)
            self.assertEqual(restored['files'], receipt['files'])
            self.assertEqual(verify_database(clean_target / 'pilot.sqlite3')['integrity'],
                             'ok')

    def test_drill_timings_counts_and_refusals_are_deterministic_structural_records(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            work1 = base / 'drill-1'
            work2 = base / 'drill-2'
            report1 = pilot_backup_drill.run_backup_restore_drill(work1)
            report2 = pilot_backup_drill.run_backup_restore_drill(work2)
            self.assertEqual(report1['status'], 'pass')
            self.assertIs(report1['synthetic_only'], True)
            self.assertEqual(report1['engine'], 'corridor_lifeline.pilot_backup')
            self.assertEqual(report1['manifest'], MANIFEST_NAME)
            self.assertIs(report1['encrypted'], False)
            self.assertTrue(report1['checks'])
            self.assertTrue(all(report1['checks'].values()))
            counts = report1['counts']
            self.assertEqual(counts['tenants'], 2)
            self.assertEqual(counts['users'], 2)
            self.assertEqual(counts['sessions'], 2)
            self.assertEqual(counts['readings'], 6)
            self.assertEqual(counts['readings_by_tenant'], [3, 3])
            self.assertEqual(counts['sites_by_tenant'], [2, 2])
            self.assertEqual(counts['audit_by_tenant'], [4, 4])
            self.assertEqual(counts['pilot_audit'], 8)
            self.assertGreater(counts['auth_audit'], 0)
            self.assertEqual(set(report1['backup_files']),
                             {'auth.sqlite3', 'pilot.sqlite3', 'mining.sqlite3'})
            for entry in report1['backup_files'].values():
                self.assertEqual(entry['integrity'], 'ok')
                self.assertRegex(entry['sha256'], r'^[0-9a-f]{64}$')
                self.assertGreater(entry['size_bytes'], 0)
                self.assertGreater(entry['table_count'], 0)
            self.assertEqual(report1['refusals']['corrupt'],
                             {'refused': True, 'error_type': 'BackupError',
                              'target_created': False})
            self.assertTrue(report1['refusals']['truncated']['refused'])
            self.assertFalse(report1['refusals']['truncated']['target_created'])
            recovery = report1['recovery']
            self.assertEqual(
                recovery['simulated_loss'],
                'live_copy_auth_corrupted_pilot_deleted_then_copy_deleted')
            self.assertEqual(recovery['damage_checks'], {
                'auth_corrupt_rejected': True,
                'pilot_deleted': True,
                'copy_deleted_before_restore': True})
            self.assertEqual(set(recovery['restored_files']),
                             set(report1['backup_files']))
            self.assertEqual(recovery['restored_file_integrity'],
                             {name: 'ok' for name in recovery['restored_files']})
            self.assertIs(recovery['table_counts_match_before_after'], True)
            self.assertIs(
                recovery['table_content_checksums_match_before_after'], True)
            self.assertIs(recovery['tenant_counts_match_before_after'], True)
            self.assertIs(recovery['tenant_isolation_verified'], True)
            self.assertIs(recovery['live_source_unchanged'], True)
            self.assertIs(recovery['backup_unchanged'], True)
            self.assertFalse((work1 / 'corrupt-target').exists())
            self.assertFalse((work1 / 'truncated-target').exists())
            self.assertFalse((work1 / 'damaged-live-copy').exists())
            self.assertTrue((work1 / 'recovered-after-loss').is_dir())

            timings = report1['timings']
            self.assertEqual(timings['measurement_scope'], 'local_synthetic_only')
            self.assertEqual(timings['clock'], 'time.monotonic')
            self.assertIs(timings['off_box_transfer'], False)
            stages = timings['stages_seconds']
            self.assertEqual(set(stages), {
                'seed_synthetic_seconds', 'backup_snapshot_seconds',
                'initial_restore_seconds',
                'damage_simulate_and_restore_seconds'})
            for value in (*stages.values(), timings['total_seconds']):
                self.assertIsInstance(value, float)
                self.assertTrue(math.isfinite(value))
                self.assertGreaterEqual(value, 0.0)
            self.assertGreaterEqual(timings['total_seconds'], max(stages.values()))

            # Deterministic structural report across independent runs: counts,
            # checks, refusals, recovery and timing field/stage keys match.
            for key in ('status', 'synthetic_only', 'engine', 'manifest',
                        'encrypted', 'counts', 'checks', 'refusals', 'recovery'):
                self.assertEqual(report1[key], report2[key], key)
            self.assertEqual(set(report1['timings']), set(report2['timings']))
            self.assertEqual(
                set(report1['timings']['stages_seconds']),
                set(report2['timings']['stages_seconds']))
            self.assertEqual(report1['timings']['measurement_scope'],
                             report2['timings']['measurement_scope'])
            self.assertEqual(report1['timings']['clock'],
                             report2['timings']['clock'])
            self.assertIs(report1['timings']['off_box_transfer'],
                          report2['timings']['off_box_transfer'])
            for value in (*report2['timings']['stages_seconds'].values(),
                          report2['timings']['total_seconds']):
                self.assertIsInstance(value, float)
                self.assertTrue(math.isfinite(value))
                self.assertGreaterEqual(value, 0.0)
            # Structural report never echoes tenant/user/site/password markers.
            report_text = json.dumps(report1, sort_keys=True)
            for marker in pilot_backup_drill.SECRET_MARKERS:
                self.assertNotIn(marker, report_text)
            for marker in SECRET_MARKERS:
                self.assertNotIn(marker, report_text)


if __name__ == '__main__':
    unittest.main()
