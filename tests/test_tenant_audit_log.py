"""Synthetic tests for the tenant-scoped append-only security audit trail (A293).

Uses temp SQLite files and in-memory databases only; no real customers, secrets
or provider calls. Proves append-only triggers/hash chain, secret redaction,
tenant-scoped query isolation, security action helpers (login success/failure,
data import, feedback status change, admin actions), persistence, quota and
concurrent appends.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline.tenant_audit import (
    ACTION_DATA_IMPORT,
    ACTION_FEEDBACK_STATUS_CHANGED,
    ACTION_LOGIN_FAILED,
    ACTION_LOGIN_SUCCEEDED,
    ACTION_USER_CREATED,
    REDACTED,
    TenantAuditLog,
    TenantAuditQuotaExceeded,
)

PASSWORD_SECRET_A = 'Synthetic-A293-Password-Secret-A-9f3a'
TOKEN_SECRET_A = 'Synthetic-A293-Token-Secret-A-8e2b'
LEAK_SECRET_A = 'Synthetic-A293-Embedded-Secret-A-7d1c'
CSRF_SECRET_B = 'Synthetic-A293-CSRF-Secret-B-6c0d'


class TenantAuditLogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'tenant_audit.sqlite3'
        self.clock = [datetime(2026, 12, 21, 1, 0, 0, tzinfo=timezone.utc)]
        self.audit = TenantAuditLog(self.path, now=lambda: self.clock[0])
        self.addCleanup(self.audit.close)

    def tick(self, seconds=1):
        self.clock[0] += timedelta(seconds=seconds)

    def test_security_actions_and_tenant_scoped_query_isolation(self):
        a1 = self.audit.record_login_success(
            'ten_a', 'alice@example.invalid',
            detail={
                'reason': 'ok',
                'password': PASSWORD_SECRET_A,
                'nested': {'token': TOKEN_SECRET_A, 'safe': 'kept'},
                'note': f'password={LEAK_SECRET_A}',
            })
        self.tick()
        a2 = self.audit.record_login_failure(
            'ten_a', 'alice@example.invalid', detail={'reason': 'credentials_rejected'})
        self.tick()
        b1 = self.audit.record_login_success(
            'ten_b', 'bob@example.invalid', detail={'reason': 'ok', 'csrf': CSRF_SECRET_B})
        self.tick()
        a3 = self.audit.record_data_import(
            'ten_a', 'alice@example.invalid', entity_id='imp-1', source='csv',
            row_count=3, detail={'site_id': 'S1', 'note': 'ok'})
        self.tick()
        a4 = self.audit.record_feedback_status_change(
            'ten_a', 'alice@example.invalid', entity_id='fb-1',
            previous_status='new', status='triaged', detail={'note': 'triaged'})
        self.tick()
        a5 = self.audit.record_admin_action(
            'ten_a', 'admin@example.invalid', ACTION_USER_CREATED,
            entity_id='usr_1', detail={'role': 'member'})
        self.tick()
        b2 = self.audit.record_data_import(
            'ten_b', 'bob@example.invalid', entity_id='imp-b', source='manual',
            row_count=1, detail={'site_id': 'S9'})

        self.assertEqual(a1['action'], ACTION_LOGIN_SUCCEEDED)
        self.assertEqual(a1['at'], '2026-12-21T01:00:00.000000+00:00')
        self.assertEqual(a2['action'], ACTION_LOGIN_FAILED)
        self.assertEqual(a3['action'], ACTION_DATA_IMPORT)
        self.assertEqual(a3['detail'], {'note': 'ok', 'row_count': 3, 'site_id': 'S1', 'source': 'csv'})
        self.assertEqual(a4['action'], ACTION_FEEDBACK_STATUS_CHANGED)
        self.assertEqual(a4['detail'],
                         {'note': 'triaged', 'previous_status': 'new', 'status': 'triaged'})
        self.assertEqual(a5['action'], 'user_created')
        self.assertEqual(a5['detail'], {'role': 'member'})
        self.assertEqual(a1['detail']['reason'], 'ok')
        self.assertEqual(a1['detail']['password'], REDACTED)
        self.assertEqual(a1['detail']['nested']['token'], REDACTED)
        self.assertEqual(a1['detail']['nested']['safe'], 'kept')
        self.assertEqual(a1['detail']['note'], REDACTED)
        self.assertEqual({a1['tenant_id'], a2['tenant_id'], a3['tenant_id'],
                          a4['tenant_id'], a5['tenant_id']}, {'ten_a'})
        self.assertEqual({b1['tenant_id'], b2['tenant_id']}, {'ten_b'})

        rows_a = self.audit.query('ten_a')
        self.assertEqual([row['id'] for row in rows_a], [6, 5, 4, 2, 1])
        self.assertEqual([row['action'] for row in rows_a], [
            'user_created', ACTION_FEEDBACK_STATUS_CHANGED, ACTION_DATA_IMPORT,
            ACTION_LOGIN_FAILED, ACTION_LOGIN_SUCCEEDED])
        self.assertTrue(all(set(row) == {'id', 'at', 'tenant_id', 'actor', 'action',
                                         'entity_id', 'detail'} for row in rows_a))
        self.assertTrue(all(row['tenant_id'] == 'ten_a' for row in rows_a))
        blob_a = json.dumps(rows_a, sort_keys=True)
        for forbidden in ('ten_b', 'bob@example.invalid', 'imp-b', 'S9', CSRF_SECRET_B):
            self.assertNotIn(forbidden, blob_a)
        rows_b = self.audit.query('ten_b')
        self.assertEqual([row['id'] for row in rows_b], [7, 3])
        self.assertTrue(all(row['tenant_id'] == 'ten_b' for row in rows_b))
        blob_b = json.dumps(rows_b, sort_keys=True)
        for forbidden in ('ten_a', 'alice@example.invalid', 'admin@example.invalid',
                          'imp-1', 'S1', PASSWORD_SECRET_A, TOKEN_SECRET_A, LEAK_SECRET_A):
            self.assertNotIn(forbidden, blob_b)
        self.assertEqual(self.audit.query('ten_c'), [])

        for forbidden in (PASSWORD_SECRET_A, TOKEN_SECRET_A, LEAK_SECRET_A, CSRF_SECRET_B):
            self.assertNotIn(forbidden, json.dumps(rows_a + rows_b, sort_keys=True))
            self.assertNotIn(forbidden.encode(), self.path.read_bytes())

        self.assertEqual(
            [row['id'] for row in self.audit.query(
                'ten_a', actor='alice@example.invalid', action=ACTION_LOGIN_SUCCEEDED)],
            [1])
        self.assertEqual(
            [row['id'] for row in self.audit.query(
                'ten_a', since=a2['at'], until=a4['at'])],
            [5, 4, 2])
        self.assertEqual([row['id'] for row in self.audit.query('ten_a', limit=2, offset=1)],
                         [5, 4])
        self.assertEqual(self.audit.query(
            'ten_a', since='2026-12-21T01:00:05+00:00', until='2026-12-21T01:00:04+00:00'), [])

        # Returned rows are copies and cannot mutate stored audit content.
        rows_a[0]['detail']['role'] = 'tampered-client-copy'
        self.assertEqual(self.audit.query('ten_a')[0]['detail'], {'role': 'member'})

    def test_query_validation_and_injection_attempts_cannot_leak(self):
        self.audit.record_login_success('ten_a', 'alice@example.invalid', detail={'reason': 'ok'})
        self.audit.record_login_failure('ten_a', 'alice@example.invalid', detail={'reason': 'bad'})
        self.audit.record_login_success('ten_b', 'bob@example.invalid', detail={'reason': 'ok'})
        for bad in (None, '', ' ten_a', 'ten_a ', 42, 'x' * 201, 'ten_a\n', []) :
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    self.audit.query(bad)
        for attempt in ("ten_a' OR 1=1 --", 'ten_%', 'ten_a" UNION SELECT 1'):
            self.assertEqual(self.audit.query(attempt), [])
        with self.assertRaises(ValueError):
            self.audit.query('ten_a', action='LOGIN_SUCCEEDED')
        with self.assertRaises(ValueError):
            self.audit.query('ten_a', actor=' alice@example.invalid')
        with self.assertRaises(ValueError):
            self.audit.query('ten_a', since='2026-12-21T01:00:00')
        with self.assertRaises(ValueError):
            self.audit.query('ten_a', until='not-a-timestamp')
        with self.assertRaises(ValueError):
            self.audit.record_login_success('ten_a', 'password=ACTOR_SECRET', detail={'reason': 'x'})
        with self.assertRaises(ValueError):
            self.audit.record_login_success('ten_a', 'alice@example.invalid', entity_id='token=ENTITY_SECRET')
        self.assertEqual(len(self.audit.query('ten_a')), 2)
        self.assertTrue(self.audit.verify_chain()['ok'])

    def test_secret_values_are_never_logged_in_rows_db_or_errors(self):
        secrets = [
            'PW_SECRET_1', 'PW_SECRET_2', 'PASSWD_SECRET_3', 'PASSCODE_SECRET_4',
            'SECRET_VALUE_5', 'TOKEN_SECRET_6', 'ACCESS_TOKEN_SECRET_7',
            'COOKIE_SECRET_8', 'AUTH_SECRET_9', 'CREDENTIAL_SECRET_10',
            'API_KEY_SECRET_11', 'APIKEY_SECRET_12', 'PRIVATE_KEY_SECRET_13',
            'SESSION_SECRET_14', 'CSRF_SECRET_15', 'CSRF_TOKEN_SECRET_16',
            'OTP_SECRET_17', 'BEARER_SECRET_18', 'SIGNATURE_SECRET_19',
            'NESTED_SECRET_20', 'EMBED_SECRET_21', 'BEARER_EMBED_SECRET_22',
            'COOKIE_EMBED_SECRET_23',
        ]
        detail = {
            'password': secrets[0], 'new_password': secrets[1], 'passwd': secrets[2],
            'passcode': secrets[3], 'client_secret': secrets[4], 'token': secrets[5],
            'access_token': secrets[6], 'cookie': secrets[7], 'authorization': secrets[8],
            'credential': secrets[9], 'api_key': secrets[10], 'apikey': secrets[11],
            'private_key': secrets[12], 'session': secrets[13], 'session_id': secrets[14],
            'csrf': secrets[15], 'csrf_token': secrets[16], 'otp': secrets[17],
            'bearer': secrets[18], 'signature': secrets[19],
            'nested': {'token': secrets[20]},
            'embedded': f'password={secrets[20]}',
            'bearer_text': f'Bearer {secrets[21]}',
            'cookie_text': f'atlasiq_pilot_session={secrets[22]}; Path=/',
            'reason': 'validation_failed',
            'safe_count': 2,
        }
        row = self.audit.record_login_failure('ten_a', 'alice@example.invalid', detail=detail)
        for key in ('password', 'new_password', 'passwd', 'passcode', 'client_secret',
                    'token', 'access_token', 'cookie', 'authorization', 'credential',
                    'api_key', 'apikey', 'private_key', 'session', 'session_id', 'csrf',
                    'csrf_token', 'otp', 'bearer', 'signature'):
            self.assertEqual(row['detail'][key], REDACTED, key)
        self.assertEqual(row['detail']['nested']['token'], REDACTED)
        self.assertEqual(row['detail']['embedded'], REDACTED)
        self.assertEqual(row['detail']['bearer_text'], REDACTED)
        self.assertEqual(row['detail']['cookie_text'], REDACTED)
        self.assertEqual(row['detail']['reason'], 'validation_failed')
        self.assertEqual(row['detail']['safe_count'], 2)
        inspected = json.dumps(row, sort_keys=True) + json.dumps(
            self.audit.query('ten_a'), sort_keys=True) + self.path.read_bytes().decode('latin-1')
        db_rows = [repr(tuple(r)) for r in self.audit._db.execute(
            'SELECT * FROM tenant_audit_log ORDER BY id')]
        inspected += '\n'.join(db_rows)
        for secret in secrets:
            self.assertNotIn(secret, inspected)

        before = len(self.audit.query('ten_a'))
        class SecretObject:
            def __repr__(self):
                return 'REPR_SECRET_DO_NOT_ECHO'

        bad_details = [
            ['not', 'object'], {'safe': SecretObject()}, {'safe': float('nan')},
            {'safe': float('inf')}, {'safe': 'x' * 5000}, {'safe': 1 << 1025},
            {'bad\nkey': 'value'}, {1: 'non-string-key'},
        ]
        nested = {'a': {'b': {'c': {'d': {'e': {'f': {'g': 'too-deep'}}}}}}}
        bad_details.append(nested)
        for bad in bad_details:
            with self.assertRaises(ValueError) as ctx:
                self.audit.record_login_failure('ten_a', 'alice@example.invalid', detail=bad)
            self.assertNotIn('REPR_SECRET_DO_NOT_ECHO', str(ctx.exception))
        self.assertEqual(len(self.audit.query('ten_a')), before)
        self.assertTrue(self.audit.verify_chain()['ok'])

    def test_append_only_triggers_and_tamper_detection(self):
        self.audit.record_login_success('ten_a', 'alice@example.invalid', detail={'reason': 'ok'})
        self.audit.record_data_import('ten_a', 'alice@example.invalid', source='csv',
                                      row_count=1, detail={'site_id': 'S1'})
        self.audit.record_login_failure('ten_b', 'bob@example.invalid',
                                        detail={'reason': 'credentials_rejected'})
        self.assertTrue(self.audit.verify_chain()['ok'])
        self.assertEqual(self.audit.verify_chain()['checked'], 3)
        with self.assertRaises(sqlite3.DatabaseError):
            self.audit._db.execute(
                "UPDATE tenant_audit_log SET detail=? WHERE id=2",
                (json.dumps({'tampered': 'TAMPER_SECRET'}),))
        with self.assertRaises(sqlite3.DatabaseError):
            self.audit._db.execute('DELETE FROM tenant_audit_log WHERE id=2')
        self.audit._db.rollback()
        self.assertEqual(self.audit.verify_chain(),
                         {'ok': True, 'checked': 3, 'broken_at': None, 'reason': None})
        self.assertEqual(len(self.audit.query('ten_a')), 2)

        # Simulate a direct DB attacker bypassing triggers; the hash chain detects it.
        self.audit._db.execute('DROP TRIGGER trg_tenant_audit_log_no_update')
        self.audit._db.execute('DROP TRIGGER trg_tenant_audit_log_no_delete')
        self.audit._db.execute(
            'UPDATE tenant_audit_log SET detail=? WHERE id=2',
            (json.dumps({'tampered': 'TAMPER_SECRET'}),))
        self.audit._db.commit()
        broken = self.audit.verify_chain()
        self.assertEqual(broken, {'ok': False, 'checked': 1, 'broken_at': 2,
                                  'reason': 'entry_hash_mismatch'})
        self.assertEqual(set(broken), {'ok', 'checked', 'broken_at', 'reason'})
        self.assertNotIn('TAMPER_SECRET', json.dumps(broken))
        reopened = TenantAuditLog(self.path, now=lambda: self.clock[0])
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.verify_chain(), broken)

    def test_persistence_quota_and_concurrent_appends(self):
        path = Path(self.tmp.name) / 'persisted.sqlite3'
        store = TenantAuditLog(path, now=lambda: 1_000.0)
        first = store.record_login_success('ten_a', 'alice@example.invalid', detail={'reason': 'ok'})
        store.record_data_import('ten_b', 'bob@example.invalid', source='csv',
                                 row_count=2, detail={'site_id': 'S2'})
        self.assertEqual(first['at'], '1970-01-01T00:16:40.000000+00:00')
        store.close()
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        reopened = TenantAuditLog(path, now=lambda: 1_001.0)
        try:
            self.assertEqual([r['id'] for r in reopened.query('ten_a')], [1])
            self.assertEqual([r['id'] for r in reopened.query('ten_b')], [2])
            self.assertEqual(reopened.verify_chain(),
                             {'ok': True, 'checked': 2, 'broken_at': None, 'reason': None})
        finally:
            reopened.close()

        quota_path = Path(self.tmp.name) / 'quota.sqlite3'
        quota = TenantAuditLog(quota_path, now=lambda: 1_000.0, max_records_per_tenant=2)
        try:
            quota.record_login_success('ten_a', 'alice@example.invalid', detail={'reason': 'ok'})
            quota.record_login_failure('ten_a', 'alice@example.invalid',
                                       detail={'reason': 'credentials_rejected'})
            quota.record_login_success('ten_b', 'bob@example.invalid', detail={'reason': 'ok'})
            with self.assertRaises(TenantAuditQuotaExceeded):
                quota.record_data_import('ten_a', 'alice@example.invalid',
                                         source='csv', row_count=5,
                                         detail={'note': 'password=QUOTA_SECRET'})
            self.assertEqual(len(quota.query('ten_a')), 2)
            self.assertEqual(len(quota.query('ten_b')), 1)
            self.assertNotIn('QUOTA_SECRET', quota_path.read_bytes().decode('latin-1'))
            self.assertEqual(quota.query('ten_b')[0]['id'], 3)
            quota.record_data_import('ten_b', 'bob@example.invalid', source='manual', row_count=1)
            self.assertEqual(quota.verify_chain()['checked'], 4)
            self.assertTrue(quota.verify_chain()['ok'])
        finally:
            quota.close()

        concurrent_path = Path(self.tmp.name) / 'concurrent.sqlite3'
        concurrent = TenantAuditLog(concurrent_path, now=lambda: 2_000.0)
        try:
            def append(index):
                tenant = 'ten_a' if index % 2 == 0 else 'ten_b'
                return concurrent.record_data_import(
                    tenant, f'user-{index}@example.invalid', entity_id=f'imp-{index}',
                    source='csv', row_count=1, detail={'index': index})
            with ThreadPoolExecutor(max_workers=4) as pool:
                rows = list(pool.map(append, range(20)))
            self.assertEqual(sorted(r['id'] for r in rows), list(range(1, 21)))
            self.assertEqual(concurrent.verify_chain(),
                             {'ok': True, 'checked': 20, 'broken_at': None, 'reason': None})
            self.assertEqual(len(concurrent.query('ten_a', limit=500)), 10)
            self.assertEqual(len(concurrent.query('ten_b', limit=500)), 10)
        finally:
            concurrent.close()

    def test_timezone_bounds_and_query_clamps_and_memory_store(self):
        tz_plus_8 = timezone(timedelta(hours=8))
        store = TenantAuditLog(':memory:', now=lambda: datetime(2026, 12, 21, 9, 30, tzinfo=tz_plus_8))
        try:
            event = store.record_login_success('ten_a', 'alice@example.invalid', detail={'reason': 'ok'})
            self.assertEqual(event['at'], '2026-12-21T01:30:00.000000+00:00')
            self.assertEqual(len(store.query('ten_a', since='2026-12-21T09:30:00+08:00')), 1)
            self.assertEqual(len(store.query('ten_a', until='2026-12-21T09:30:00+08:00')), 1)
            store.record_login_failure('ten_a', 'alice@example.invalid', detail={'reason': 'bad'})
            self.assertEqual(len(store.query('ten_a', limit=0)), 1)
            self.assertEqual(len(store.query('ten_a', limit='bad')), 2)
            self.assertEqual(len(store.query('ten_a', limit=2, offset=-5)), 2)
            self.assertEqual(store.query('ten_a', action=ACTION_LOGIN_FAILED)[0]['action'],
                             ACTION_LOGIN_FAILED)
            self.assertEqual(store.query('ten_a', action=ACTION_LOGIN_FAILED)[0]['detail'],
                             {'reason': 'bad'})
        finally:
            store.close()

        naive = TenantAuditLog(':memory:', now=lambda: datetime(2026, 12, 21, 1, 0, 0))
        try:
            with self.assertRaises(ValueError):
                naive.record_login_success('ten_a', 'alice@example.invalid')
            self.assertEqual(naive.query('ten_a'), [])
        finally:
            naive.close()

        original = {'site_id': 'S1'}
        row = self.audit.record_data_import('ten_a', 'alice@example.invalid',
                                            source='csv', row_count=2, detail=original)
        self.assertEqual(original, {'site_id': 'S1'})
        self.assertEqual(row['detail'], {'site_id': 'S1', 'source': 'csv', 'row_count': 2})
        self.assertEqual(self.audit.query('ten_a')[0]['detail'],
                         {'site_id': 'S1', 'source': 'csv', 'row_count': 2})


if __name__ == '__main__':
    unittest.main()
