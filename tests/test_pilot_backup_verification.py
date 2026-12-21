"""Synthetic tests for tenant-scoped backup verification registry (A327).

Temp private SQLite files/in-memory databases and injected deterministic clocks
only; no real backups, customer data, secrets, network, email, provider or
deployment calls. Proves:
- register/get/list backup verification records with bounded metadata, audit
  rows, duplicate refusal, private 0600/0700 file permissions, persistence over
  reopen and secret-like input rejection without echoing/storing marker values;
- append-only restore-test history and audit records (UPDATE/DELETE triggers
  abort), failure escalation flag lifecycle and own-tenant isolation;
- deterministic freshness/staleness evaluation with injected clock/explicit at:
  untested/fresh/stale/failed/future statuses, exact age boundary, per-call
  override, future timestamp, read-only checks and own-tenant summary counts;
- strict tenant A/B isolation, clear validation errors, closed-store/clock
  failures, append-only triggers, `:memory:` support and no network/email/backup
  engine imports or calls.
"""
import ast
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline import pilot_backup_verification as registry
from corridor_lifeline.pilot_backup_verification import (
    BackupVerificationConflict,
    BackupVerificationNotFound,
    BackupVerificationStorageError,
    BackupVerificationValidationError,
    PilotBackupVerificationStore,
)

T0 = 1_800_000_000.0
UTC = timezone.utc


def _iso(epoch):
    return datetime.fromtimestamp(epoch, UTC).isoformat(timespec='microseconds')


def _dt(epoch):
    return datetime.fromtimestamp(epoch, UTC)


class PilotBackupVerificationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.store_path = self.root / 'pilot.sqlite3'
        self.clock = [T0]
        self.store = PilotBackupVerificationStore(
            self.store_path, now=lambda: self.clock[0],
            max_verification_age_hours=24.0)
        self.addCleanup(self.store.close)

    def _register(self, tenant_id='ten_a', backup_id='bkp-a', **kwargs):
        return self.store.register_backup(tenant_id, backup_id, **kwargs)

    def _test(self, tenant_id, backup_id, result, **kwargs):
        return self.store.record_restore_test(
            tenant_id, backup_id, result, **kwargs)

    def _memory_store(self, now=None):
        store = PilotBackupVerificationStore(
            ':memory:', now=now or (lambda: self.clock[0]))
        self.addCleanup(store.close)
        return store

    def test_register_list_audit_persistence_permissions_and_secret_rejection(self):
        created = _dt(T0 - 3600)
        result = self._register(
            'ten_a', 'bkp-a-1', label='Daily synthetic backup',
            backup_created_at=created, actor='admin-a@example.invalid')
        self.assertEqual(set(result), {'backup', 'audit'})
        backup = result['backup']
        audit = result['audit']
        self.assertEqual(backup, {
            'backup_id': 'bkp-a-1', 'tenant_id': 'ten_a',
            'label': 'Daily synthetic backup',
            'backup_created_at': _iso(T0 - 3600),
            'registered_at': _iso(T0),
            'registered_by': 'admin-a@example.invalid',
            'last_test_at': None, 'last_test_result': None,
            'last_test_id': None, 'test_count': 0, 'pass_count': 0,
            'fail_count': 0, 'escalation_required': False,
            'escalated_at': None, 'escalation_cleared_at': None,
        })
        self.assertEqual(audit, {
            'id': 1, 'at': _iso(T0), 'tenant_id': 'ten_a',
            'backup_id': 'bkp-a-1', 'actor': 'admin-a@example.invalid',
            'action': 'backup_registered', 'result': None,
        })

        # Auto-generated public backup id; second registration at later clock.
        self.clock[0] = T0 + 10
        auto = self._register(
            'ten_a', None, label='  ', actor=None)
        auto_id = auto['backup']['backup_id']
        self.assertRegex(auto_id, r'^bkp_[0-9a-f]{16}$')
        self.assertEqual(auto['backup']['label'], '')
        self.assertEqual(auto['backup']['registered_by'], 'system')
        self.assertEqual(auto['backup']['registered_at'], _iso(T0 + 10))
        self.assertEqual(auto['backup']['backup_created_at'], _iso(T0 + 10))
        self.assertEqual(auto['audit']['id'], 2)
        self.assertEqual(auto['audit']['action'], 'backup_registered')

        # Own-tenant get/list deterministic order (registered_at DESC, id ASC).
        self.assertEqual(self.store.get_backup('ten_a', 'bkp-a-1'), backup)
        self.assertEqual(
            [item['backup_id'] for item in self.store.list_backups('ten_a')],
            [auto_id, 'bkp-a-1'])
        self.assertEqual(self.store.get_backup('ten_b', 'bkp-a-1'), None)
        self.assertEqual(self.store.list_backups('ten_b'), [])
        self.assertEqual(
            [item['backup_id'] for item in self.store.list_backups(
                'ten_a', limit=1, offset=1)],
            ['bkp-a-1'])
        # Audit list newest first and own-tenant only; B empty.
        audits = self.store.list_audit('ten_a')
        self.assertEqual([row['id'] for row in audits], [2, 1])
        self.assertEqual(self.store.list_audit('ten_b'), [])
        self.assertEqual(self.store.list_audit('ten_a', backup_id=auto_id),
                         [auto['audit']])
        self.assertEqual(self.store.list_restore_tests('ten_a'), [])
        self.assertEqual(self.store.list_restore_tests('ten_b'), [])

        # Duplicate same-tenant refused; same id in another tenant independent.
        with self.assertRaises(BackupVerificationConflict) as caught:
            self._register('ten_a', 'bkp-a-1')
        self.assertEqual(str(caught.exception),
                         'Backup verification record already exists')
        other = self._register('ten_b', 'bkp-a-1', label='B backup')
        self.assertEqual(other['backup']['tenant_id'], 'ten_b')
        self.assertEqual(other['audit']['tenant_id'], 'ten_b')
        self.assertEqual(self.store.get_backup('ten_b', 'bkp-a-1')
                         ['label'], 'B backup')
        self.assertEqual(self.store.get_backup('ten_a', 'bkp-a-1')
                         ['label'], 'Daily synthetic backup')
        self.assertEqual([item['backup_id'] for item in
                          self.store.list_backups('ten_b')], ['bkp-a-1'])

        # File/directory privacy and append-only audit trigger.
        self.assertEqual(stat.S_IMODE(os.stat(self.store_path).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(self.root).st_mode), 0o700)
        connection = sqlite3.connect(self.store_path)
        try:
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    'UPDATE pilot_backup_verification_audit SET actor=? '
                    'WHERE id=1', ('tampered',))
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    'DELETE FROM pilot_backup_verification_audit WHERE id=1')
        finally:
            connection.close()

        # Reopen persistence: backup + audit survive and remain tenant-scoped.
        self.store.close()
        reopened = PilotBackupVerificationStore(
            self.store_path, now=lambda: self.clock[0],
            max_verification_age_hours=24.0)
        self.addCleanup(reopened.close)
        self.store = reopened
        self.assertEqual(reopened.get_backup('ten_a', 'bkp-a-1'), backup)
        self.assertEqual(
            [row['id'] for row in reopened.list_audit('ten_a')], [2, 1])
        self.assertEqual(
            [item['backup_id'] for item in reopened.list_backups('ten_a')],
            [auto_id, 'bkp-a-1'])

        # Secret-like values in label/actor are rejected without echo/storage.
        secret_marker = 'SYNTHETIC-A327-SECRET-MARKER-9f3a'
        for label in (
                f'password={secret_marker}', f'Bearer {secret_marker}',
                'pbkdf2_sha256$1000$00$11',
                '-----BEGIN PRIVATE KEY-----'):
            with self.subTest(label=label):
                with self.assertRaises(BackupVerificationValidationError) as caught:
                    self._register('ten_a', 'bkp-secret', label=label)
                self.assertNotIn(secret_marker, str(caught.exception))
                self.assertEqual(
                    str(caught.exception),
                    'label must not contain secret values')
        for actor in (
                f'token={secret_marker}', f'Bearer {secret_marker}',
                'cookie=abc'):
            with self.subTest(actor=actor):
                with self.assertRaises(BackupVerificationValidationError) as caught:
                    self._register('ten_a', 'bkp-secret', actor=actor)
                self.assertNotIn(secret_marker, str(caught.exception))
                self.assertEqual(
                    str(caught.exception),
                    'actor must not contain secret values')
        connection = sqlite3.connect(self.store_path)
        try:
            rows = connection.execute(
                'SELECT * FROM pilot_backup_verifications').fetchall()
            audit_rows = connection.execute(
                'SELECT * FROM pilot_backup_verification_audit').fetchall()
            self.assertIsNone(connection.execute(
                'SELECT 1 FROM pilot_backup_verifications WHERE backup_id=?',
                ('bkp-secret',)).fetchone())
        finally:
            connection.close()
        blob = json.dumps([rows, audit_rows], default=str)
        self.assertNotIn(secret_marker, blob)
        self.assertNotIn(secret_marker.encode('utf-8'), self.store_path.read_bytes())
        self.assertEqual(len(reopened.list_audit('ten_a')), 2)

        # Validation errors for malformed ids/labels/actor/timestamps.
        for tenant_id in ('', None, 'bad id', 'bad\nid', 'x' * 201):
            with self.assertRaises(BackupVerificationValidationError):
                self._register(tenant_id, 'bkp-invalid')
        for backup_id in ('', 'bad id', '-leading', 'x' * 129, 12):
            with self.assertRaises(BackupVerificationValidationError):
                self._register('ten_a', backup_id)
        for kwargs in (
                {'label': 'x' * 201}, {'label': 'bad\nlabel'},
                {'label': 12}, {'actor': ''}, {'actor': 'x' * 255},
                {'actor': 'bad\nactor'}, {'backup_created_at': datetime(2026, 1, 1)},
                {'backup_created_at': '2026-01-01T00:00:00'},
                {'backup_created_at': 'not-a-time'}):
            with self.subTest(register=kwargs):
                with self.assertRaises(BackupVerificationValidationError):
                    self._register('ten_a', 'bkp-bad-kwargs', **kwargs)

    def test_restore_test_history_failure_escalation_clear_audit_and_isolation(self):
        self._register('ten_a', 'bkp-a', label='A backup')
        self._register('ten_b', 'bkp-b', label='B backup')
        self.clock[0] = T0 + 50

        failed = self._test(
            'ten_a', 'bkp-a', 'failed', restore_test_id='test-1',
            actor='tester@example.invalid', tested_at=_dt(T0 + 100),
            restore_duration_seconds=12.5)
        self.assertEqual(set(failed), {'backup', 'test', 'audit'})
        backup = failed['backup']
        self.assertEqual(backup['last_test_at'], _iso(T0 + 100))
        self.assertEqual(backup['last_test_result'], 'failed')
        self.assertEqual(backup['last_test_id'], 'test-1')
        self.assertEqual(backup['test_count'], 1)
        self.assertEqual(backup['pass_count'], 0)
        self.assertEqual(backup['fail_count'], 1)
        self.assertIs(backup['escalation_required'], True)
        self.assertEqual(backup['escalated_at'], _iso(T0 + 100))
        self.assertIsNone(backup['escalation_cleared_at'])
        self.assertEqual(failed['test'], {
            'restore_test_id': 'test-1', 'tenant_id': 'ten_a',
            'backup_id': 'bkp-a', 'tested_at': _iso(T0 + 100),
            'result': 'failed', 'actor': 'tester@example.invalid',
            'restore_duration_seconds': 12.5,
        })
        self.assertEqual(failed['audit']['action'], 'restore_test_failed')
        self.assertEqual(failed['audit']['result'], 'failed')
        self.assertEqual(failed['audit']['actor'], 'tester@example.invalid')
        self.assertEqual(failed['audit']['backup_id'], 'bkp-a')

        passed = self._test(
            'ten_a', 'bkp-a', 'passed', restore_test_id='test-2',
            actor='tester@example.invalid', tested_at=_dt(T0 + 200),
            restore_duration_seconds=0)
        backup = passed['backup']
        self.assertEqual(backup['last_test_at'], _iso(T0 + 200))
        self.assertEqual(backup['last_test_result'], 'passed')
        self.assertEqual(backup['last_test_id'], 'test-2')
        self.assertEqual(backup['test_count'], 2)
        self.assertEqual(backup['pass_count'], 1)
        self.assertEqual(backup['fail_count'], 1)
        self.assertIs(backup['escalation_required'], False)
        self.assertEqual(backup['escalated_at'], _iso(T0 + 100))
        self.assertEqual(backup['escalation_cleared_at'], _iso(T0 + 200))
        self.assertEqual(passed['audit']['action'], 'restore_test_passed')
        self.assertEqual(passed['audit']['result'], 'passed')
        self.assertEqual(passed['test']['restore_duration_seconds'], 0.0)

        failed_again = self._test(
            'ten_a', 'bkp-a', 'failed', restore_test_id='test-3',
            tested_at=_dt(T0 + 300))
        backup = failed_again['backup']
        self.assertEqual(backup['test_count'], 3)
        self.assertEqual(backup['pass_count'], 1)
        self.assertEqual(backup['fail_count'], 2)
        self.assertIs(backup['escalation_required'], True)
        self.assertEqual(backup['escalated_at'], _iso(T0 + 300))
        self.assertEqual(backup['escalation_cleared_at'], _iso(T0 + 200))
        self.assertEqual(failed_again['audit']['action'], 'restore_test_failed')

        # Own-tenant test history newest first with exact bounded fields.
        history = self.store.list_restore_tests('ten_a', 'bkp-a')
        self.assertEqual(
            [item['restore_test_id'] for item in history],
            ['test-3', 'test-2', 'test-1'])
        self.assertEqual(
            [item['result'] for item in history], ['failed', 'passed', 'failed'])
        self.assertEqual(set(history[0]), {
            'restore_test_id', 'tenant_id', 'backup_id', 'tested_at',
            'result', 'actor', 'restore_duration_seconds',
        })
        self.assertEqual(self.store.list_restore_tests('ten_a', 'bkp-missing'), [])
        self.assertEqual(self.store.list_restore_tests('ten_b'), [])
        self.assertEqual(self.store.list_restore_tests('ten_b', 'bkp-a'), [])

        # Audit trail newest first for own tenant only; fixed metadata only.
        audit = self.store.list_audit('ten_a')
        self.assertEqual([row['id'] for row in audit], [5, 4, 3, 1])
        self.assertEqual([row['action'] for row in audit], [
            'restore_test_failed', 'restore_test_passed',
            'restore_test_failed', 'backup_registered'])
        self.assertEqual([row['result'] for row in audit],
                         ['failed', 'passed', 'failed', None])
        self.assertTrue(all(set(row) == {
            'id', 'at', 'tenant_id', 'backup_id', 'actor', 'action', 'result'}
            for row in audit))
        self.assertEqual([row['id'] for row in self.store.list_audit('ten_b')],
                         [2])
        self.assertEqual(self.store.list_audit('ten_b')[0]['action'],
                         'backup_registered')

        # Duplicate restore test id refused without side effects.
        with self.assertRaises(BackupVerificationConflict) as caught:
            self._test('ten_a', 'bkp-a', 'passed', restore_test_id='test-1')
        self.assertEqual(str(caught.exception), 'Restore test already exists')
        self.assertEqual(self.store.get_backup('ten_a', 'bkp-a')['test_count'], 3)
        self.assertEqual(len(self.store.list_restore_tests('ten_a')), 3)
        self.assertEqual(len(self.store.list_audit('ten_a')), 4)

        # Foreign/missing backup id refused generically with no writes anywhere.
        for tenant_id, backup_id in (
                ('ten_a', 'bkp-b'), ('ten_b', 'bkp-a'),
                ('ten_b', 'bkp-missing')):
            with self.subTest(tenant=tenant_id, backup=backup_id):
                with self.assertRaises(BackupVerificationNotFound) as caught:
                    self._test(tenant_id, backup_id, 'failed',
                               restore_test_id=f'foreign-{tenant_id}')
                self.assertEqual(str(caught.exception),
                                 'Backup verification record not found')
        self.assertEqual(len(self.store.list_audit('ten_a')), 4)
        self.assertEqual(len(self.store.list_audit('ten_b')), 1)
        self.assertEqual(len(self.store.list_restore_tests('ten_b')), 0)
        self.assertEqual(self.store.get_backup('ten_b', 'bkp-b')['test_count'], 0)

        # Validation errors and secret-free messages.
        secret_marker = 'SYNTHETIC-A327-RESTORE-SECRET-7d1c'
        for result in ('pass', 'FAILED', '', None, 1):
            with self.assertRaises(BackupVerificationValidationError):
                self._test('ten_a', 'bkp-a', result)
        for kwargs in (
                {'restore_test_id': 'bad id'},
                {'restore_test_id': 'x' * 129},
                {'actor': f'token={secret_marker}'},
                {'tested_at': datetime(2026, 1, 1)},
                {'tested_at': 'not-a-time'},
                {'restore_duration_seconds': -1},
                {'restore_duration_seconds': float('nan')},
                {'restore_duration_seconds': float('inf')},
                {'restore_duration_seconds': True},
                {'restore_duration_seconds': 'slow'}):
            with self.subTest(test_kwargs=kwargs):
                call_kwargs = {'restore_test_id': 'valid-id', **kwargs}
                with self.assertRaises(BackupVerificationValidationError) as caught:
                    self._test('ten_a', 'bkp-a', 'passed', **call_kwargs)
                self.assertNotIn(secret_marker, str(caught.exception))
        self.assertEqual(self.store.get_backup('ten_a', 'bkp-a')['test_count'], 3)

        # Restore-test history and audit are append-only via SQLite triggers.
        connection = sqlite3.connect(self.store_path)
        try:
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    'UPDATE pilot_backup_restore_tests SET result=? '
                    "WHERE restore_test_id='test-1'", ('passed',))
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    'DELETE FROM pilot_backup_restore_tests '
                    "WHERE restore_test_id='test-1'")
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    'DELETE FROM pilot_backup_verification_audit WHERE id=1')
            rows = connection.execute(
                'SELECT * FROM pilot_backup_restore_tests').fetchall()
            audit_rows = connection.execute(
                'SELECT * FROM pilot_backup_verification_audit').fetchall()
        finally:
            connection.close()
        self.assertNotIn(secret_marker, json.dumps(rows + audit_rows, default=str))
        self.assertNotIn(secret_marker.encode('utf-8'),
                         self.store_path.read_bytes())

    def test_freshness_staleness_injected_clock_boundaries_summary_readonly(self):
        self._register('ten_a', 'bkp-untested')
        untested = self.store.evaluate_freshness('ten_a', 'bkp-untested')
        self.assertEqual(untested, {
            'tenant_id': 'ten_a', 'backup_id': 'bkp-untested',
            'checked_at': _iso(T0), 'max_age_hours': 24.0,
            'freshness': 'untested', 'is_fresh': False, 'is_stale': False,
            'needs_attention': True, 'escalation_required': False,
            'verification_age_hours': None, 'last_test_at': None,
            'last_test_result': None, 'last_test_id': None,
            'test_count': 0, 'fail_count': 0,
        })
        self.assertEqual(
            self.store.check_freshness('ten_a', backup_id='bkp-untested'),
            untested)

        self._register('ten_a', 'bkp-fresh')
        self._test('ten_a', 'bkp-fresh', 'passed', restore_test_id='f-1',
                   tested_at=_dt(T0))
        fresh = self.store.evaluate_freshness('ten_a', 'bkp-fresh')
        self.assertEqual(fresh['freshness'], 'fresh')
        self.assertIs(fresh['is_fresh'], True)
        self.assertIs(fresh['is_stale'], False)
        self.assertIs(fresh['needs_attention'], False)
        self.assertIs(fresh['escalation_required'], False)
        self.assertEqual(fresh['verification_age_hours'], 0.0)
        # Exact 24h boundary is fresh; one microsecond beyond is stale.
        self.clock[0] = T0 + 24 * 3600
        boundary = self.store.evaluate_freshness('ten_a', 'bkp-fresh')
        self.assertEqual(boundary['freshness'], 'fresh')
        self.assertIs(boundary['is_fresh'], True)
        self.assertIs(boundary['is_stale'], False)
        self.assertEqual(boundary['verification_age_hours'], 24.0)
        self.clock[0] = T0 + 24 * 3600 + 1 / 1_000_000
        just_stale = self.store.evaluate_freshness('ten_a', 'bkp-fresh')
        self.assertEqual(just_stale['freshness'], 'stale')
        self.assertIs(just_stale['is_fresh'], False)
        self.assertIs(just_stale['is_stale'], True)
        self.assertIs(just_stale['needs_attention'], True)
        self.assertIs(just_stale['escalation_required'], False)
        self.assertGreater(just_stale['verification_age_hours'], 24.0)
        # Per-call override threshold and explicit aware at override clock.
        one_hour = self.store.evaluate_freshness(
            'ten_a', 'bkp-fresh', at=_dt(T0 + 3600), max_age_hours=1.0)
        self.assertEqual(one_hour['freshness'], 'fresh')
        self.assertEqual(one_hour['checked_at'], _iso(T0 + 3600))
        self.assertEqual(one_hour['max_age_hours'], 1.0)
        override_stale = self.store.evaluate_freshness(
            'ten_a', 'bkp-fresh', at=_dt(T0 + 3600 + 1 / 1_000_000),
            max_age_hours=1.0)
        self.assertEqual(override_stale['freshness'], 'stale')
        for bad_age in (0, -1, float('nan'), float('inf'), True, '24'):
            with self.subTest(max_age=bad_age):
                with self.assertRaises(BackupVerificationValidationError):
                    self.store.evaluate_freshness(
                        'ten_a', 'bkp-fresh', max_age_hours=bad_age)
        for bad_at in (datetime(2026, 1, 1), '2026-01-01T00:00:00',
                       'bad-time', True, object()):
            with self.subTest(at=bad_at):
                with self.assertRaises(BackupVerificationValidationError):
                    self.store.evaluate_freshness('ten_a', 'bkp-fresh', at=bad_at)

        # Failed result -> failed + escalation; failed remains failed even old.
        self._register('ten_a', 'bkp-failed')
        self._test('ten_a', 'bkp-failed', 'failed', restore_test_id='x-1',
                   tested_at=_dt(T0))
        failed = self.store.evaluate_freshness(
            'ten_a', 'bkp-failed', at=_dt(T0 + 100 * 3600))
        self.assertEqual(failed['freshness'], 'failed')
        self.assertIs(failed['is_fresh'], False)
        self.assertIs(failed['is_stale'], False)
        self.assertIs(failed['escalation_required'], True)
        self.assertIs(failed['needs_attention'], True)
        self.assertEqual(failed['last_test_result'], 'failed')
        self.assertGreater(failed['verification_age_hours'], 24.0)
        # A later passing test clears escalation and is fresh at that time.
        self._test('ten_a', 'bkp-failed', 'passed', restore_test_id='x-2',
                   tested_at=_dt(T0 + 50 * 3600))
        cleared = self.store.evaluate_freshness(
            'ten_a', 'bkp-failed', at=_dt(T0 + 51 * 3600))
        self.assertEqual(cleared['freshness'], 'fresh')
        self.assertIs(cleared['escalation_required'], False)
        self.assertEqual(cleared['fail_count'], 1)

        # Future passing test timestamp is flagged future until clock catches up.
        self._register('ten_a', 'bkp-future')
        self._test('ten_a', 'bkp-future', 'passed', restore_test_id='z-1',
                   tested_at=_dt(T0 + 26 * 3600))
        future = self.store.evaluate_freshness(
            'ten_a', 'bkp-future', at=_dt(T0 + 25 * 3600))
        self.assertEqual(future['freshness'], 'future')
        self.assertIs(future['is_fresh'], False)
        self.assertIs(future['is_stale'], False)
        self.assertIs(future['needs_attention'], True)
        self.assertEqual(future['verification_age_hours'], -1.0)
        caught_up = self.store.evaluate_freshness(
            'ten_a', 'bkp-future', at=_dt(T0 + 26 * 3600))
        self.assertEqual(caught_up['freshness'], 'fresh')

        # Another tenant backup is excluded from tenant A aggregate checks.
        self._register('ten_b', 'bkp-b')
        self._register('ten_a', 'bkp-fresh2')
        self._test('ten_a', 'bkp-fresh2', 'passed', restore_test_id='q-1',
                   tested_at=_dt(T0 + 25 * 3600))
        self._register('ten_a', 'bkp-failed2')
        self._test('ten_a', 'bkp-failed2', 'failed', restore_test_id='q-2',
                   tested_at=_dt(T0 + 24 * 3600))
        before_audit = self.store.list_audit('ten_a')
        before_backups = self.store.list_backups('ten_a')
        summary = self.store.check_freshness('ten_a', at=_dt(T0 + 25 * 3600))
        self.assertEqual(summary['tenant_id'], 'ten_a')
        self.assertEqual(summary['checked_at'], _iso(T0 + 25 * 3600))
        self.assertEqual(summary['max_age_hours'], 24.0)
        self.assertEqual(summary['total_backups'], 6)
        self.assertEqual(summary['fresh'], 1)
        self.assertEqual(summary['stale'], 1)
        self.assertEqual(summary['failed'], 1)
        self.assertEqual(summary['untested'], 1)
        self.assertEqual(summary['future'], 2)
        self.assertEqual(summary['escalation_required_count'], 1)
        self.assertEqual(summary['needs_attention_count'], 5)
        self.assertEqual(
            [item['backup_id'] for item in summary['backups']],
            ['bkp-failed', 'bkp-failed2', 'bkp-fresh', 'bkp-fresh2',
             'bkp-future', 'bkp-untested'])
        statuses = {item['backup_id']: item['freshness']
                    for item in summary['backups']}
        self.assertEqual(statuses, {
            'bkp-failed': 'future', 'bkp-failed2': 'failed',
            'bkp-fresh': 'stale', 'bkp-fresh2': 'fresh',
            'bkp-future': 'future', 'bkp-untested': 'untested',
        })
        # Tenant B summary sees only its own backup.
        summary_b = self.store.check_freshness('ten_b', at=_dt(T0 + 25 * 3600))
        self.assertEqual(summary_b['total_backups'], 1)
        self.assertEqual(summary_b['untested'], 1)
        self.assertEqual([item['backup_id'] for item in summary_b['backups']],
                         ['bkp-b'])
        # Freshness evaluation is read-only (records/audit unchanged).
        self.assertEqual(self.store.list_audit('ten_a'), before_audit)
        self.assertEqual(self.store.list_backups('ten_a'), before_backups)
        # Foreign/missing backup evaluation raises indistinguishable NotFound.
        for tenant_id, backup_id in (
                ('ten_a', 'bkp-b'), ('ten_b', 'bkp-fresh'),
                ('ten_b', 'bkp-missing')):
            with self.assertRaises(BackupVerificationNotFound) as caught:
                self.store.evaluate_freshness(tenant_id, backup_id)
            self.assertEqual(str(caught.exception),
                             'Backup verification record not found')

    def test_tenant_isolation_validation_closed_memory_and_no_external_imports(self):
        # Same public backup id in two tenants remains independent.
        self._register('ten_a', 'shared', label='A shared id')
        self._register('ten_b', 'shared', label='B shared id')
        self._test('ten_a', 'shared', 'failed', restore_test_id='a-test',
                   tested_at=_dt(T0), actor='a-actor')
        self._test('ten_b', 'shared', 'passed', restore_test_id='b-test',
                   tested_at=_dt(T0), actor='b-actor')
        a_record = self.store.get_backup('ten_a', 'shared')
        b_record = self.store.get_backup('ten_b', 'shared')
        self.assertEqual(a_record['label'], 'A shared id')
        self.assertEqual(b_record['label'], 'B shared id')
        self.assertIs(a_record['escalation_required'], True)
        self.assertIs(b_record['escalation_required'], False)
        self.assertEqual(a_record['test_count'], 1)
        self.assertEqual(b_record['test_count'], 1)
        self.assertEqual(a_record['fail_count'], 1)
        self.assertEqual(b_record['pass_count'], 1)
        self.assertEqual(
            [item['restore_test_id'] for item in
             self.store.list_restore_tests('ten_a')], ['a-test'])
        self.assertEqual(
            [item['restore_test_id'] for item in
             self.store.list_restore_tests('ten_b')], ['b-test'])
        self.assertEqual(
            [row['result'] for row in self.store.list_audit('ten_a')],
            ['failed', None])
        self.assertEqual(
            [row['result'] for row in self.store.list_audit('ten_b')],
            ['passed', None])
        self.assertEqual(
            self.store.evaluate_freshness('ten_a', 'shared')['freshness'],
            'failed')
        self.assertEqual(
            self.store.evaluate_freshness('ten_b', 'shared')['freshness'],
            'fresh')
        self._register('ten_b', 'b-only')
        with self.assertRaises(BackupVerificationNotFound):
            self._test('ten_a', 'b-only', 'failed',
                       restore_test_id='foreign-test')
        with self.assertRaises(BackupVerificationNotFound):
            self.store.evaluate_freshness('ten_a', 'b-only')
        self.assertEqual(self.store.list_restore_tests('ten_a', 'b-only'), [])
        self.assertEqual(len(self.store.list_audit('ten_a')), 2)
        self.assertEqual(len(self.store.list_audit('ten_b')), 3)
        self.assertEqual(self.store.get_backup('ten_a', 'shared')
                         ['test_count'], 1)

        # Persisted restore tests and audit survive reopen; triggers stay active.
        self.store.close()
        reopened = PilotBackupVerificationStore(
            self.store_path, now=lambda: self.clock[0])
        self.addCleanup(reopened.close)
        self.store = reopened
        self.assertEqual(
            [item['restore_test_id'] for item in
             reopened.list_restore_tests('ten_a')], ['a-test'])
        self.assertEqual(
            [row['action'] for row in reopened.list_audit('ten_a')],
            ['restore_test_failed', 'backup_registered'])
        connection = sqlite3.connect(self.store_path)
        try:
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    'UPDATE pilot_backup_restore_tests SET result=?',
                    ('failed',))
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    'DELETE FROM pilot_backup_verification_audit')
        finally:
            connection.close()

        # :memory: store works independently and tenant-scoped too.
        memory = self._memory_store()
        memory.register_backup('ten-mem', 'bkp-mem', label='Memory backup')
        self.assertEqual(memory.get_backup('ten-mem', 'bkp-mem')['label'],
                         'Memory backup')
        self.assertIsNone(memory.get_backup('other', 'bkp-mem'))
        memory.record_restore_test('ten-mem', 'bkp-mem', 'passed',
                                   restore_test_id='mem-test')
        self.assertEqual(memory.evaluate_freshness(
            'ten-mem', 'bkp-mem')['freshness'], 'fresh')

        # Closed store, invalid clocks and constructor validation fail safely.
        reopened.close()
        for operation in (
                lambda: reopened.list_backups('ten_a'),
                lambda: reopened.get_backup('ten_a', 'shared'),
                lambda: reopened.register_backup('ten_a', 'new-id'),
                lambda: reopened.record_restore_test(
                    'ten_a', 'shared', 'passed', restore_test_id='after-close'),
                lambda: reopened.list_restore_tests('ten_a'),
                lambda: reopened.list_audit('ten_a'),
                lambda: reopened.evaluate_freshness('ten_a', 'shared'),
                lambda: reopened.check_freshness('ten_a')):
            with self.assertRaises(BackupVerificationStorageError):
                operation()
        with self.assertRaises(ValueError):
            PilotBackupVerificationStore(self.store_path, now='not-callable')
        for bad_clock in (
                lambda: datetime(2026, 1, 1),
                lambda: '2026-01-01T00:00:00',
                lambda: 'bad-time',
                lambda: float('nan'),
                lambda: (_ for _ in ()).throw(RuntimeError('clock boom'))):
            store = PilotBackupVerificationStore(self.store_path, now=bad_clock)
            self.addCleanup(store.close)
            with self.assertRaises(BackupVerificationValidationError) as caught:
                store.check_freshness('ten_a')
            self.assertEqual(str(caught.exception),
                             'Verification clock is invalid')
        for invalid_tenant in ('', None, 'bad id', 'bad\nid', 7):
            with self.assertRaises(BackupVerificationValidationError):
                self.store.list_backups(invalid_tenant)
        for invalid_id in ('', 'bad id', '-x', 'x' * 129, None):
            with self.assertRaises(BackupVerificationValidationError):
                self.store.get_backup('ten_a', invalid_id)
        for invalid_age in (0, -1, float('nan'), float('inf'), True, '24'):
            with self.assertRaises(BackupVerificationValidationError):
                PilotBackupVerificationStore(
                    ':memory:', max_verification_age_hours=invalid_age)

        # Source imports only pure stdlib/SQLite helpers — no external calls,
        # network, email, backup-engine or filesystem-copy modules.
        source = Path(registry.__file__).read_text(encoding='utf-8')
        tree = ast.parse(source)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split('.')[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split('.')[0])
        self.assertTrue(imported.issubset({
            '__future__', 'datetime', 'math', 'os', 'pathlib', 're', 'secrets',
            'sqlite3', 'threading', 'time', 'tenant_auth',
        }), imported)
        for name in ('backup_pilot_data', 'restore_pilot_data', 'backup_database',
                     'restore_database', 'verify_database'):
            self.assertFalse(hasattr(registry, name))


if __name__ == '__main__':
    unittest.main()
