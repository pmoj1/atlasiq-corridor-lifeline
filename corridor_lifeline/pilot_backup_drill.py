"""Automated synthetic backup -> restore proof drill for the pilot datastore.

Audit note: the local coherent backup/restore engine already exists in
``corridor_lifeline/pilot_backup.py`` and ``corridor_lifeline/sqlite_backup.py``
(SQLite online backup, SHA-256 manifest, new-path-only restore, pre-target
verification), with focused tests in ``test_pilot_backup_restore_proof.py``,
``test_pilot_backup_restore_integrity.py``, ``test_pilot_backup_negative.py``,
``test_a14_pilot_backup.py`` and ``test_sqlite_backup.py``. This module does
not implement another backup engine; it is a standalone, founder-runnable drill
that proves the existing mechanism end to end with generated synthetic tenants:

1. create two synthetic tenants and readings/audit through the existing
   ``MiningService`` auth/pilot store APIs;
2. back up the live temporary data directory with ``backup_pilot_data``;
3. restore into a brand-new temporary directory with ``restore_pilot_data``;
4. assert manifest/file SHA-256 values, per-table row counts and canonical
   row-content checksums, per-tenant counts and restored-HTTP tenant isolation;
5. assert a corrupt snapshot and a truncated snapshot (even with its manifest
   hash/size rewritten to match) are refused without creating a partial target;
6. simulate loss of a disposable working copy (corrupt auth + delete pilot
   database, then delete the copy) and restore from the verified snapshot into
   a new local synthetic directory, re-verifying counts, checksums, integrity
   and loopback tenant isolation;
7. report structural counts/checks plus monotonic stage timings explicitly
   labelled local/synthetic only (no real data, no off-box transfer).

A440 refresh: refreshes the existing A292 drill pair in place rather than
duplicating the backup engine; ``pilot_backup.py`` and ``sqlite_backup.py`` are
consumed unchanged.

Synthetic local temporary SQLite and loopback HTTP only: no real/customer data,
no cloud/provider calls, no deployment, no package installs, no secrets.

Run from the repository root (self-cleaning temporary workspace):
    python3 -m corridor_lifeline.pilot_backup_drill

Optional artifact directory (must not already exist; caller owns cleanup):
    python3 -m corridor_lifeline.pilot_backup_drill --work-dir /tmp/drill-out
"""
import argparse
import hashlib
import json
import math
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from .mining_server import MiningService
from .pilot_backup import (
    MANIFEST_NAME, PILOT_DATABASES, backup_pilot_data, restore_pilot_data,
)
from .sqlite_backup import BackupError, verify_database

TENANT_A_NAME = 'Synthetic Drill Operator A'
TENANT_B_NAME = 'Synthetic Drill Operator B'
EMAIL_A = 'synthetic.drill.alpha@example.invalid'
EMAIL_B = 'synthetic.drill.beta@example.invalid'
PASSWORD_A = 'synthetic-drill-alpha-password-1'
PASSWORD_B = 'synthetic-drill-beta-password-2'
SHARED_SITE = 'synthetic-drill-shared-site'
A_SITE = 'synthetic-drill-alpha-site'
B_SITE = 'synthetic-drill-beta-site'
SYNTHETIC_LEVELS = ('185000', '184000', '183000', '220000', '219000', '170000')
IDENTITY_MARKERS = (
    TENANT_A_NAME, TENANT_B_NAME, EMAIL_A, EMAIL_B, PASSWORD_A, PASSWORD_B,
    SHARED_SITE, A_SITE, B_SITE,
)
SECRET_MARKERS = (*IDENTITY_MARKERS, *SYNTHETIC_LEVELS)


class DrillError(RuntimeError):
    """The synthetic backup/restore drill failed one of its proof checks."""


def _sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _elapsed(started):
    """Return non-negative monotonic elapsed seconds for local timing reports."""
    return round(max(0.0, time.monotonic() - started), 6)


def _compare_fingerprints(before, after):
    """Compare structural counts, row checksums and integrity for recovery."""
    counts_match = True
    checksums_match = True
    integrity_ok = True
    if not before or not after or set(before) != set(after):
        return False, False, False
    for name in sorted(before):
        b = before[name]
        a = after[name]
        if (b['table_count'] != a['table_count']
                or b['user_version'] != a['user_version']
                or set(b['tables']) != set(a['tables'])):
            counts_match = False
        if b['integrity'] != 'ok' or a['integrity'] != 'ok':
            integrity_ok = False
            counts_match = False
        for table in sorted(set(b['tables']) & set(a['tables'])):
            if b['tables'][table]['rows'] != a['tables'][table]['rows']:
                counts_match = False
            if b['tables'][table]['sha256'] != a['tables'][table]['sha256']:
                checksums_match = False
    return counts_match, checksums_match, integrity_ok


def _connect_ro(path):
    return sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True,
                           timeout=0.1)


def _quote_identifier(name):
    return '"' + str(name).replace('"', '""') + '"'


def _canonical_row(row):
    values = []
    for value in row:
        if isinstance(value, (bytes, bytearray, memoryview)):
            values.append({'bytes_hex': bytes(value).hex()})
        else:
            values.append(value)
    return json.dumps(values, ensure_ascii=True, separators=(',', ':'), sort_keys=True)


def _table_digest(connection, table):
    rows = connection.execute('SELECT * FROM ' + _quote_identifier(table)).fetchall()
    lines = sorted(_canonical_row(row) for row in rows)
    digest = hashlib.sha256()
    for line in lines:
        digest.update(line.encode('ascii'))
        digest.update(b'\n')
    return {'rows': len(rows), 'sha256': digest.hexdigest()}


def _database_fingerprint(directory):
    """Per-database file SHA-256 + per-table row counts/canonical row checksums."""
    directory = Path(directory)
    result = {}
    for name in PILOT_DATABASES:
        path = directory / name
        if not path.is_file():
            continue
        verification = verify_database(path)
        connection = _connect_ro(path)
        try:
            tables = [row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
            table_info = {table: _table_digest(connection, table) for table in tables}
        finally:
            connection.close()
        result[name] = {
            'sha256': _sha256_file(path),
            'size_bytes': path.stat().st_size,
            'integrity': verification['integrity'],
            'table_count': verification['table_count'],
            'user_version': verification['user_version'],
            'tables': table_info,
        }
    return result


def _tree_hashes(directory):
    return {path.name: _sha256_file(path)
            for path in sorted(Path(directory).iterdir()) if path.is_file()}


def _tenant_counts(directory):
    directory = Path(directory)
    auth = _connect_ro(directory / 'auth.sqlite3')
    pilot = _connect_ro(directory / 'pilot.sqlite3')
    try:
        def scalar(connection, sql):
            return connection.execute(sql).fetchone()[0]
        tenant_ids = set()
        for row in auth.execute('SELECT tenant_id FROM users'):
            tenant_ids.add(row[0])
        for row in pilot.execute('SELECT DISTINCT tenant_id FROM pilot_readings'):
            tenant_ids.add(row[0])
        for row in pilot.execute('SELECT DISTINCT tenant_id FROM pilot_audit'):
            tenant_ids.add(row[0])
        counts = {
            'tenants': scalar(auth, 'SELECT COUNT(*) FROM tenants'),
            'users': scalar(auth, 'SELECT COUNT(*) FROM users'),
            'sessions': scalar(auth, 'SELECT COUNT(*) FROM sessions'),
            'auth_audit': scalar(auth, 'SELECT COUNT(*) FROM auth_audit'),
            'readings': scalar(pilot, 'SELECT COUNT(*) FROM pilot_readings'),
            'pilot_audit': scalar(pilot, 'SELECT COUNT(*) FROM pilot_audit'),
            'readings_by_tenant': {},
            'audit_by_tenant': {},
            'sites_by_tenant': {},
        }
        for tenant_id in sorted(tenant_ids):
            counts['readings_by_tenant'][tenant_id] = pilot.execute(
                'SELECT COUNT(*) FROM pilot_readings WHERE tenant_id=?',
                (tenant_id,)).fetchone()[0]
            counts['audit_by_tenant'][tenant_id] = pilot.execute(
                'SELECT COUNT(*) FROM pilot_audit WHERE tenant_id=?',
                (tenant_id,)).fetchone()[0]
            counts['sites_by_tenant'][tenant_id] = [
                row[0] for row in pilot.execute(
                    'SELECT DISTINCT site_id FROM pilot_readings WHERE tenant_id=? '
                    'ORDER BY site_id', (tenant_id,))]
        return counts
    finally:
        auth.close()
        pilot.close()


def _public_counts(counts):
    """Counts-only report view: never include tenant/user/site identifiers."""
    return {
        'tenants': counts['tenants'],
        'users': counts['users'],
        'sessions': counts['sessions'],
        'auth_audit': counts['auth_audit'],
        'readings': counts['readings'],
        'pilot_audit': counts['pilot_audit'],
        'readings_by_tenant': sorted(counts['readings_by_tenant'].values()),
        'audit_by_tenant': sorted(counts['audit_by_tenant'].values()),
        'sites_by_tenant': sorted(len(items) for items in counts['sites_by_tenant'].values()),
    }


def _seed_synthetic_tenants(live_dir):
    service = MiningService(str(live_dir), '', auth_iterations=1000)
    try:
        tenant_a = service.auth.create_tenant(TENANT_A_NAME)
        tenant_b = service.auth.create_tenant(TENANT_B_NAME)
        service.auth.create_user(tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        service.auth.create_user(tenant_b, EMAIL_B, PASSWORD_B, 'member')
        service.auth.authenticate(EMAIL_A, PASSWORD_A)
        service.auth.authenticate(EMAIL_B, PASSWORD_B)

        def reading(site_id, measured_at, fuel_level_l, *, capacity=500000,
                    burn=4200, reserve=50000):
            return {
                'site_id': site_id, 'measured_at': measured_at,
                'tank_capacity_l': capacity, 'fuel_level_l': fuel_level_l,
                'burn_lph': burn, 'reserve_l': reserve,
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
        return {
            'tenant_a': tenant_a, 'tenant_b': tenant_b,
            'email_a': EMAIL_A, 'email_b': EMAIL_B,
            'password_a': PASSWORD_A, 'password_b': PASSWORD_B,
            'sites_a': {SHARED_SITE, A_SITE}, 'sites_b': {SHARED_SITE, B_SITE},
        }
    finally:
        service.close()


def _http_request(base, service, path, *, method='GET', body=None, cookie=''):
    headers = {'Origin': base, 'X-AtlasIQ-Token': service.csrf}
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
    if 'json' in content_type and raw:
        payload = json.loads(raw.decode('utf-8'))
    else:
        payload = raw.decode('utf-8')
    return response.status, payload, response.headers, raw.decode('utf-8')


def _restored_tenant_isolation_check(restored_dir, ids):
    """Prove restored tenants authenticate and stay isolated over loopback HTTP."""
    service = MiningService(str(restored_dir), '', auth_iterations=1000)
    server = ThreadingHTTPServer(('127.0.0.1', 0), service.handler())
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = 'http://127.0.0.1:%d' % server.server_port
    try:
        def login(email, password):
            status, payload, headers, _raw = _http_request(
                base, service, '/api/pilot/login', method='POST',
                body={'email': email, 'password': password})
            if status != 200:
                raise DrillError('restored tenant login failed')
            cookie_header = headers.get('Set-Cookie') or ''
            if not cookie_header:
                raise DrillError('restored tenant login returned no session cookie')
            return cookie_header.split(';', 1)[0]

        cookie_a = login(ids['email_a'], ids['password_a'])
        cookie_b = login(ids['email_b'], ids['password_b'])
        for cookie, tenant_id, sites in (
                (cookie_a, ids['tenant_a'], ids['sites_a']),
                (cookie_b, ids['tenant_b'], ids['sites_b'])):
            status, payload, _headers, _raw = _http_request(
                base, service, '/api/pilot/session', cookie=cookie)
            if status != 200 or payload['principal']['tenant_id'] != tenant_id:
                raise DrillError('restored session principal tenant mismatch')
            status, payload, _headers, raw = _http_request(
                base, service, '/api/pilot/sites', cookie=cookie)
            if status != 200 or {item['site_id'] for item in payload['items']} != sites:
                raise DrillError('restored tenant site scope mismatch')
            status, readings, _headers, raw = _http_request(
                base, service, '/api/pilot/readings?limit=500', cookie=cookie)
            if status != 200 or readings['count'] != 3:
                raise DrillError('restored tenant reading count mismatch')
            if {item['site_id'] for item in readings['items']} != sites:
                raise DrillError('restored tenant reading site scope mismatch')
            status, audit, _headers, raw = _http_request(
                base, service, '/api/pilot/audit', cookie=cookie)
            if status != 200 or not audit['items']:
                raise DrillError('restored tenant audit missing')
            if any(item.get('tenant_id') != tenant_id for item in audit['items']):
                raise DrillError('restored audit includes a foreign tenant row')
            status, _export_text, _headers, raw = _http_request(
                base, service, '/api/pilot/export.csv', cookie=cookie)
            if status != 200:
                raise DrillError('restored tenant export failed')
            own_site = A_SITE if tenant_id == ids['tenant_a'] else B_SITE
            foreign_site = B_SITE if tenant_id == ids['tenant_a'] else A_SITE
            if own_site not in raw or SHARED_SITE not in raw or foreign_site in raw:
                raise DrillError('restored tenant CSV export crossed tenant scope')

        status, readings_a, _headers, _raw = _http_request(
            base, service, '/api/pilot/readings?limit=500', cookie=cookie_a)
        status_b, readings_b, _headers, _raw_b = _http_request(
            base, service, '/api/pilot/readings?limit=500', cookie=cookie_b)
        if (status, status_b) != (200, 200):
            raise DrillError('restored tenant readings read failed')
        a_ids = {item['id'] for item in readings_a['items']}
        b_ids = {item['id'] for item in readings_b['items']}
        if not a_ids or not b_ids or not a_ids.isdisjoint(b_ids):
            raise DrillError('restored reading IDs not tenant-disjoint')
        b_foreign_id = next(iter(b_ids))
        b_markers = (ids['email_b'], ids['tenant_b'], SHARED_SITE, B_SITE,
                     b_foreign_id, *sorted(b_ids))
        for path in (
                '/api/pilot/readings/' + b_foreign_id,
                '/api/pilot/sites/' + B_SITE + '/runway',
                '/api/pilot/sites/' + B_SITE + '/export.csv'):
            status, payload, _headers, raw = _http_request(
                base, service, path, cookie=cookie_a)
            if status != 404 or set(payload) != {'error', 'request_id'}:
                raise DrillError('foreign-tenant restored route did not return generic 404')
            if any(marker in raw for marker in b_markers):
                raise DrillError('foreign-tenant 404 leaked a tenant marker')
        return True
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        service.close()


def _expect_restore_refused(backup_dir, target_dir, label, timeout_seconds):
    if target_dir.exists() or target_dir.is_symlink():
        raise DrillError(label + ' refusal target unexpectedly existed before restore')
    try:
        restore_pilot_data(backup_dir, target_dir, timeout_seconds=timeout_seconds)
    except (BackupError, sqlite3.DatabaseError) as exc:
        if target_dir.exists() or target_dir.is_symlink():
            raise DrillError(label + ' restore refusal left a partial target directory')
        message = str(exc)
        for marker in SECRET_MARKERS:
            if marker in message:
                raise DrillError(label + ' restore refusal message leaked synthetic marker')
        return {'refused': True, 'error_type': type(exc).__name__, 'target_created': False}
    raise DrillError(label + ' backup was accepted; restore must refuse corrupt/truncated backups')


def run_backup_restore_drill(work_dir=None, *, timeout_seconds=30.0):
    """Run the full synthetic drill; return a counts/checksums-only report."""
    if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
        raise ValueError('timeout_seconds must be finite and positive')
    temp = None
    if work_dir is None:
        temp = tempfile.TemporaryDirectory(prefix='atlasiq-pilot-backup-drill-')
        root = Path(temp.name)
    else:
        root = Path(work_dir)
        if root.exists() or root.is_symlink():
            raise FileExistsError('Drill work directory already exists')
        root.mkdir(parents=True, mode=0o700)
    started = time.monotonic()
    stages = {}
    try:
        live_dir = root / 'live-data'
        live_dir.mkdir(mode=0o700)
        stage_started = time.monotonic()
        ids = _seed_synthetic_tenants(live_dir)
        live_tree_before = _tree_hashes(live_dir)
        before_counts = _tenant_counts(live_dir)
        before_fingerprint = _database_fingerprint(live_dir)
        stages['seed_synthetic_seconds'] = _elapsed(stage_started)

        stage_started = time.monotonic()
        backup_dir = root / 'snapshot'
        backup_receipt = backup_pilot_data(live_dir, backup_dir,
                                           timeout_seconds=timeout_seconds)
        stages['backup_snapshot_seconds'] = _elapsed(stage_started)
        backup_tree_before = _tree_hashes(backup_dir)
        manifest_path = backup_dir / MANIFEST_NAME
        manifest_text = manifest_path.read_text(encoding='utf-8')
        manifest = json.loads(manifest_text)
        manifest_checks = {
            'encrypted_false': backup_receipt.get('encrypted') is False
            and manifest.get('encrypted') is False,
            'no_content_markers': not any(marker in manifest_text
                                          for marker in IDENTITY_MARKERS),
            'files_complete': set(backup_receipt.get('files', {})) == set(manifest.get('files', {}))
            and {'auth.sqlite3', 'pilot.sqlite3'} <= set(manifest.get('files', {})),
            'file_hashes_match_manifest': all(
                manifest['files'][name]['sha256'] == _sha256_file(backup_dir / name)
                and manifest['files'][name]['sha256'] == entry['sha256']
                for name, entry in backup_receipt['files'].items()),
            'file_integrity_ok': all(
                entry['integrity'] == 'ok' and verify_database(backup_dir / name)['integrity'] == 'ok'
                for name, entry in backup_receipt['files'].items()),
        }

        stage_started = time.monotonic()
        restored_dir = root / 'restored-data'
        restored_receipt = restore_pilot_data(backup_dir, restored_dir,
                                              timeout_seconds=timeout_seconds)
        restored_fingerprint = _database_fingerprint(restored_dir)
        restored_counts = _tenant_counts(restored_dir)
        backup_tree_after_restore = _tree_hashes(backup_dir)
        live_tree_after_restore = _tree_hashes(live_dir)
        stages['initial_restore_seconds'] = _elapsed(stage_started)

        counts_match = True
        checksums_match = True
        for name in sorted(set(before_fingerprint) | set(restored_fingerprint)):
            before = before_fingerprint.get(name)
            after = restored_fingerprint.get(name)
            if before is None or after is None:
                counts_match = False
                checksums_match = False
                continue
            if (before['table_count'] != after['table_count']
                    or before['user_version'] != after['user_version']
                    or before['integrity'] != 'ok' or after['integrity'] != 'ok'
                    or set(before['tables']) != set(after['tables'])):
                counts_match = False
            for table in sorted(set(before['tables']) & set(after['tables'])):
                if before['tables'][table]['rows'] != after['tables'][table]['rows']:
                    counts_match = False
                if before['tables'][table]['sha256'] != after['tables'][table]['sha256']:
                    checksums_match = False

        checks = {
            'manifest_encrypted_false': manifest_checks['encrypted_false'],
            'manifest_no_content_markers': manifest_checks['no_content_markers'],
            'manifest_files_complete': manifest_checks['files_complete'],
            'manifest_file_hashes_match': manifest_checks['file_hashes_match_manifest'],
            'backup_file_integrity_ok': manifest_checks['file_integrity_ok'],
            'restore_receipt_matches_backup': restored_receipt.get('files') == backup_receipt.get('files'),
            'restored_sha256_matches_backup': all(
                restored_fingerprint[name]['sha256'] == entry['sha256']
                for name, entry in backup_receipt['files'].items()
                if name in restored_fingerprint),
            'table_counts_match_before_after': counts_match,
            'table_content_checksums_match_before_after': checksums_match,
            'tenant_counts_match_before_after': before_counts == restored_counts,
            'tenant_isolation_verified': _restored_tenant_isolation_check(restored_dir, ids),
            'live_source_unchanged_by_restore': live_tree_after_restore == live_tree_before,
            'backup_snapshot_unchanged_by_restore': backup_tree_after_restore == backup_tree_before,
        }

        # Simulate loss of a disposable working copy: corrupt auth, delete
        # pilot, then delete the whole copy; restore fresh from the snapshot.
        stage_started = time.monotonic()
        damaged_dir = root / 'damaged-live-copy'
        shutil.copytree(live_dir, damaged_dir)
        (damaged_dir / 'auth.sqlite3').write_bytes(
            b'SYNTHETIC-CORRUPT-DAMAGED-AUTH-' + b'y' * 128)
        (damaged_dir / 'pilot.sqlite3').unlink()
        auth_corrupt_rejected = False
        try:
            verify_database(damaged_dir / 'auth.sqlite3')
        except (BackupError, sqlite3.DatabaseError):
            auth_corrupt_rejected = True
        pilot_deleted = not (damaged_dir / 'pilot.sqlite3').exists()
        damage_detected = auth_corrupt_rejected and pilot_deleted
        shutil.rmtree(damaged_dir)
        damage_copy_deleted = not damaged_dir.exists()

        recovered_dir = root / 'recovered-after-loss'
        recovered_receipt = restore_pilot_data(
            backup_dir, recovered_dir, timeout_seconds=timeout_seconds)
        recovered_fingerprint = _database_fingerprint(recovered_dir)
        recovered_counts = _tenant_counts(recovered_dir)
        recover_counts_match, recover_checksums_match, recover_integrity_ok = (
            _compare_fingerprints(before_fingerprint, recovered_fingerprint))
        recovered_receipt_matches = (
            recovered_receipt.get('files') == backup_receipt.get('files'))
        recovered_isolation = _restored_tenant_isolation_check(
            recovered_dir, ids)
        backup_tree_after_damage = _tree_hashes(backup_dir)
        live_tree_after_damage = _tree_hashes(live_dir)
        stages['damage_simulate_and_restore_seconds'] = _elapsed(stage_started)
        checks.update({
            'damaged_copy_corruption_and_loss_detected': damage_detected,
            'damaged_copy_deleted_before_restore': damage_copy_deleted,
            'recovery_receipt_matches_backup': recovered_receipt_matches,
            'recovery_table_counts_match_before_after': recover_counts_match,
            'recovery_table_content_checksums_match_before_after':
                recover_checksums_match,
            'recovery_file_integrity_ok': recover_integrity_ok,
            'recovery_tenant_counts_match_before_after':
                before_counts == recovered_counts,
            'recovery_tenant_isolation_verified': recovered_isolation,
            'recovery_live_source_unchanged':
                live_tree_after_damage == live_tree_before,
            'recovery_backup_unchanged':
                backup_tree_after_damage == backup_tree_before,
        })

        # Refusal checks work on disposable copies of the verified snapshot.
        corrupt_dir = root / 'corrupt-backup'
        shutil.copytree(backup_dir, corrupt_dir)
        (corrupt_dir / 'pilot.sqlite3').write_bytes(
            b'SYNTHETIC-CORRUPT-NOT-SQLITE-' + b'x' * 256)
        corrupt_result = _expect_restore_refused(
            corrupt_dir, root / 'corrupt-target', 'corrupt', timeout_seconds)

        truncated_dir = root / 'truncated-backup'
        shutil.copytree(backup_dir, truncated_dir)
        truncated_snapshot = truncated_dir / 'pilot.sqlite3'
        raw = truncated_snapshot.read_bytes()
        cut = raw[:max(1, len(raw) // 2)]
        truncated_snapshot.write_bytes(cut)
        truncated_manifest_path = truncated_dir / MANIFEST_NAME
        truncated_manifest = json.loads(truncated_manifest_path.read_text(encoding='utf-8'))
        truncated_manifest['files']['pilot.sqlite3']['sha256'] = hashlib.sha256(cut).hexdigest()
        truncated_manifest['files']['pilot.sqlite3']['size_bytes'] = len(cut)
        truncated_manifest_path.write_text(
            json.dumps(truncated_manifest, indent=2, sort_keys=True) + '\n',
            encoding='utf-8')
        truncated_result = _expect_restore_refused(
            truncated_dir, root / 'truncated-target', 'truncated', timeout_seconds)

        checks['corrupt_backup_refused'] = corrupt_result['refused']
        checks['corrupt_refusal_no_partial_target'] = not corrupt_result['target_created']
        checks['truncated_backup_refused'] = truncated_result['refused']
        checks['truncated_refusal_no_partial_target'] = not truncated_result['target_created']
        checks['live_source_unchanged_by_refusals'] = _tree_hashes(live_dir) == live_tree_before
        checks['backup_snapshot_unchanged_by_refusals'] = _tree_hashes(backup_dir) == backup_tree_before

        failed = sorted(name for name, passed in checks.items() if not passed)
        if failed:
            raise DrillError('drill checks failed: ' + ', '.join(failed))

        return {
            'status': 'pass',
            'synthetic_only': True,
            'engine': 'corridor_lifeline.pilot_backup',
            'manifest': MANIFEST_NAME,
            'encrypted': False,
            'backup_files': {
                name: {
                    'sha256': entry['sha256'],
                    'size_bytes': entry['size_bytes'],
                    'integrity': entry['integrity'],
                    'table_count': entry['table_count'],
                    'user_version': entry['user_version'],
                }
                for name, entry in backup_receipt['files'].items()
            },
            'counts': _public_counts(before_counts),
            'tables': {
                name: {
                    table: {'rows': info['rows'], 'sha256': info['sha256']}
                    for table, info in sorted(fingerprint['tables'].items())
                }
                for name, fingerprint in sorted(before_fingerprint.items())
            },
            'refusals': {
                'corrupt': corrupt_result,
                'truncated': truncated_result,
            },
            'timings': {
                'measurement_scope': 'local_synthetic_only',
                'clock': 'time.monotonic',
                'off_box_transfer': False,
                'stages_seconds': dict(stages),
                'total_seconds': _elapsed(started),
            },
            'recovery': {
                'simulated_loss':
                    'live_copy_auth_corrupted_pilot_deleted_then_copy_deleted',
                'damage_checks': {
                    'auth_corrupt_rejected': auth_corrupt_rejected,
                    'pilot_deleted': pilot_deleted,
                    'copy_deleted_before_restore': damage_copy_deleted,
                },
                'restored_files': sorted(recovered_receipt.get('files', {})),
                'restored_file_integrity': {
                    name: recovered_fingerprint[name]['integrity']
                    for name in sorted(recovered_fingerprint)
                },
                'table_counts_match_before_after': recover_counts_match,
                'table_content_checksums_match_before_after':
                    recover_checksums_match,
                'tenant_counts_match_before_after':
                    before_counts == recovered_counts,
                'tenant_isolation_verified': recovered_isolation,
                'live_source_unchanged':
                    live_tree_after_damage == live_tree_before,
                'backup_unchanged':
                    backup_tree_after_damage == backup_tree_before,
            },
            'checks': checks,
        }
    finally:
        if temp is not None:
            temp.cleanup()


def main(argv=None):
    parser = argparse.ArgumentParser(
        description='Run the synthetic pilot backup/restore proof drill (local temp SQLite only)')
    parser.add_argument('--work-dir', default=None,
                        help='New directory to keep drill artifacts (default: self-cleaning temp dir)')
    parser.add_argument('--timeout-seconds', type=float, default=30.0)
    args = parser.parse_args(argv)
    try:
        report = run_backup_restore_drill(args.work_dir, timeout_seconds=args.timeout_seconds)
    except Exception as exc:
        print(json.dumps({'status': 'fail', 'error_type': type(exc).__name__,
                          'message': str(exc)}, indent=2, sort_keys=True), file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == '__main__':
    sys.exit(main())
