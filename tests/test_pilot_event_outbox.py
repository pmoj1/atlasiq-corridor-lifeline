"""Synthetic tests for tenant-scoped append-only pilot event outbox (A306).

Temp private SQLite/outbox databases only; no real notifications, recipients,
credentials or provider/network calls. Covers tenant scoping and idempotency,
payload size/secret guards, no-secret errors/logs/storage, status transitions
pending/sent/failed/dead, retry backoff schedule, due listing, append-only
triggers, persistence across reopen and concurrent idempotent enqueue.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import math
from pathlib import Path
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline.pilot_event_outbox import (
    OUTBOX_STATUSES,
    OutboxConflictError,
    OutboxNotFoundError,
    OutboxPayloadError,
    OutboxTransitionError,
    OutboxValidationError,
    PilotEventOutbox,
    backoff_schedule,
    compute_backoff,
)

TENANT_A = 'ten_a306_alpha'
TENANT_B = 'ten_b306_beta'
EMAIL_A = 'outbox.a306@example.invalid'
EMAIL_B = 'outbox.b306@example.invalid'
SECRET_MARKERS = (
    'SYNTHETIC_A306_PASSWORD_SECRET',
    'SYNTHETIC_A306_TOKEN_SECRET',
    'SYNTHETIC_A306_COOKIE_SECRET',
    'SYNTHETIC_A306_EMBEDDED_SECRET',
    'SYNTHETIC_A306_BEARER_SECRET',
    'REPR_A306_SECRET_DO_NOT_ECHO',
)


class OutboxTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'outbox.sqlite3'
        self.clock = [1000.0]
        self.outbox = PilotEventOutbox(
            self.path, max_payload_bytes=512, max_attempts=3,
            base_backoff_seconds=60.0, backoff_multiplier=2.0,
            max_backoff_seconds=300.0, now=lambda: self.clock[0])
        self.addCleanup(self.outbox.close)

    def tick(self, seconds):
        self.clock[0] += seconds

    def enqueue(self, tenant=TENANT_A, key='key-1', event_type='reading_alert',
                payload=..., recipient=EMAIL_A):
        if payload is ...:
            payload = {'site_id': 'site-a', 'message': 'low fuel level',
                       'level_l': 150000.0, 'severity': 'warning'}
        return self.outbox.enqueue(
            tenant, key, event_type, payload, recipient=recipient)

    def test_enqueue_idempotency_tenant_scoping_and_private_storage(self):
        self.assertEqual(sorted(p.name for p in Path(self.tmp.name).iterdir()),
                         ['outbox.sqlite3'])
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        first = self.enqueue()
        self.assertGreater(first['id'], 0)
        self.assertEqual(first['tenant_id'], TENANT_A)
        self.assertEqual(first['idempotency_key'], 'key-1')
        self.assertEqual(first['event_type'], 'reading_alert')
        self.assertEqual(first['recipient'], EMAIL_A)
        self.assertEqual(first['payload'], {
            'site_id': 'site-a', 'message': 'low fuel level',
            'level_l': 150000.0, 'severity': 'warning'})
        self.assertEqual((first['status'], first['attempts']), ('pending', 0))
        self.assertEqual((first['created_at'], first['updated_at'],
                          first['next_attempt_at']), (1000.0, 1000.0, 1000.0))
        self.assertEqual((first['sent_at'], first['failed_at'],
                          first['dead_at'], first['last_error']),
                         (None, None, None, None))
        self.assertEqual(OUTBOX_STATUSES, ('pending', 'sent', 'failed', 'dead'))

        replay = self.outbox.enqueue(
            TENANT_A, 'key-1', 'reading_alert',
            {'severity': 'warning', 'level_l': 150000.0,
             'message': 'low fuel level', 'site_id': 'site-a'},
            recipient=EMAIL_A)
        self.assertEqual(replay, first)
        self.assertEqual(len(self.outbox.list_events(TENANT_A)), 1)
        self.assertEqual(self.outbox.get_by_idempotency_key(TENANT_A, 'key-1'), first)
        with self.assertRaises(OutboxConflictError) as conflict:
            self.enqueue(key='key-1', payload={'site_id': 'different'})
        self.assertEqual(
            str(conflict.exception),
            'Idempotency key already used with different event content')
        self.assertEqual(len(self.outbox.list_events(TENANT_A)), 1)

        second = self.enqueue(
            tenant=TENANT_B, key='key-1', event_type='reading_alert',
            payload={'site_id': 'site-b', 'message': 'second tenant'},
            recipient=EMAIL_B)
        self.assertNotEqual(second['id'], first['id'])
        self.assertEqual(second['tenant_id'], TENANT_B)
        self.assertEqual(len(self.outbox.list_events(TENANT_A)), 1)
        self.assertEqual(len(self.outbox.list_events(TENANT_B)), 1)
        self.assertEqual(self.outbox.list_events(TENANT_A)[0]['id'], first['id'])
        self.assertEqual(self.outbox.list_events(TENANT_B)[0]['id'], second['id'])
        self.assertIsNone(self.outbox.get_event(TENANT_A, second['id']))
        self.assertIsNone(self.outbox.get_event(TENANT_B, first['id']))
        self.assertIsNone(self.outbox.get_event('ten_missing', first['id']))
        self.assertEqual(self.outbox.list_events('ten_missing'), [])
        with self.assertRaises(OutboxNotFoundError) as cross:
            self.outbox.mark_sent(TENANT_A, second['id'])
        self.assertEqual(str(cross.exception), 'Event not found')
        self.assertEqual(self.outbox.get_event(TENANT_B, second['id'])['status'],
                         'pending')
        self.assertEqual(self.outbox.get_event(TENANT_A, first['id'])['status'],
                         'pending')
        for bad_tenant in (None, '', ' ten', 'ten ', 42, 'x' * 201, 'ten\n', []):
            with self.subTest(bad_tenant=bad_tenant):
                with self.assertRaises(OutboxValidationError):
                    self.outbox.list_events(bad_tenant)
                with self.assertRaises(OutboxValidationError):
                    self.outbox.enqueue(bad_tenant, 'key-x', 'reading_alert',
                                        {'site_id': 'x'})
        for bad_id in (None, '', 0, -1, True, '1', []):
            with self.subTest(bad_id=bad_id):
                with self.assertRaises(OutboxValidationError):
                    self.outbox.get_event(TENANT_A, bad_id)

    def test_payload_size_secret_guards_and_no_secret_errors_or_storage(self):
        sensitive_payloads = [
            {'password': SECRET_MARKERS[0]},
            {'nested': {'token': SECRET_MARKERS[1]}},
            {'items': [{'cookie': SECRET_MARKERS[2]}]},
            {'note': 'password=' + SECRET_MARKERS[3]},
            {'note': 'Bearer ' + SECRET_MARKERS[4]},
            {'note': 'atlasiq_pilot_session=' + SECRET_MARKERS[2]},
            {'secret': 'x'}, {'passwd': 'x'}, {'passcode': 'x'},
            {'authorization': 'x'}, {'credential': 'x'}, {'api_key': 'x'},
            {'apikey': 'x'}, {'private_key': 'x'}, {'session': 'x'},
            {'session_id': 'x'}, {'csrf': 'x'}, {'otp': 'x'},
            {'bearer': 'x'}, {'signature': 'x'},
        ]
        class SecretObject:
            def __repr__(self):
                return 'REPR_A306_SECRET_DO_NOT_ECHO'

        invalid_payloads = [
            ['not-an-object'], 'text', None,
            {'safe': float('nan')}, {'safe': float('inf')},
            {'safe': SecretObject()}, {'safe': 1 << 1025},
            {'safe': 'x' * 600}, {'safe': 'x' * 5000},
            {'a': {'b': {'c': {'d': {'e': {'f': {'g': 'too-deep'}}}}}}},
            {'x' * 101: 'value'}, {'bad\nkey': 'value'}, {1: 'key'},
            {'safe': ['x'] * 201},
        ]
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            for payload in sensitive_payloads:
                with self.subTest(payload=payload):
                    with self.assertRaises(OutboxPayloadError) as exc:
                        self.enqueue(payload=payload)
                    self.assertEqual(str(exc.exception),
                                     'payload must not contain secret values')
                    for marker in SECRET_MARKERS:
                        self.assertNotIn(marker, str(exc.exception))
            for payload in invalid_payloads:
                with self.subTest(payload_type=type(payload).__name__):
                    with self.assertRaises(OutboxPayloadError) as exc:
                        self.enqueue(key='bad-payload', payload=payload)
                    for marker in SECRET_MARKERS:
                        self.assertNotIn(marker, str(exc.exception))
        self.assertEqual(out.getvalue() + err.getvalue(), '')
        self.assertEqual(self.outbox.list_events(TENANT_A), [])

        for bad_recipient in ('line\nbreak@example.invalid', ' x@example.invalid',
                              'x' * 255, 'Bearer ' + SECRET_MARKERS[4], 42, []):
            with self.assertRaises(OutboxPayloadError):
                self.enqueue(key='bad-recipient', recipient=bad_recipient)
        for bad_type in ('UPPER', 'has space', 'x' * 65, None, 3, []):
            with self.assertRaises(OutboxValidationError):
                self.outbox.enqueue(TENANT_A, 'key-type', bad_type, {'site_id': 's'})
        for bad_key in ('', ' has', 'has ', 'has space', 'x' * 129, None, 3, []):
            with self.assertRaises(OutboxValidationError):
                self.outbox.enqueue(TENANT_A, bad_key, 'reading_alert',
                                    {'site_id': 's'})
        # Valid event, then a bad error on mark_failed must not change state or echo.
        event = self.enqueue(key='valid-1')
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            for bad_error in (123, 'x' * 241, 'bad\nline', 'password=' + SECRET_MARKERS[0],
                              'Bearer ' + SECRET_MARKERS[4]):
                with self.assertRaises(OutboxValidationError):
                    self.outbox.mark_failed(TENANT_A, event['id'], error=bad_error)
        self.assertEqual(out.getvalue() + err.getvalue(), '')
        self.assertEqual(self.outbox.get_event(TENANT_A, event['id'])['status'],
                         'pending')
        self.assertEqual(self.outbox.get_event(TENANT_A, event['id'])['attempts'], 0)

        raw = self.path.read_bytes().decode('latin-1')
        rows = '\n'.join(repr(tuple(row)) for row in self.outbox._db.execute(
            'SELECT * FROM pilot_event_outbox'))
        blob = raw + rows + json.dumps(self.outbox.list_events(TENANT_A))
        for marker in SECRET_MARKERS:
            self.assertNotIn(marker, blob)
        self.assertNotIn(repr(SecretObject()), blob)

    def test_backoff_schedule_and_delivery_state_transitions(self):
        self.assertEqual(compute_backoff(1, base_seconds=60.0, multiplier=2.0,
                                         max_seconds=300.0), 60.0)
        self.assertEqual(compute_backoff(2, base_seconds=60.0, multiplier=2.0,
                                         max_seconds=300.0), 120.0)
        self.assertEqual(compute_backoff(3, base_seconds=60.0, multiplier=2.0,
                                         max_seconds=300.0), 240.0)
        self.assertEqual(compute_backoff(4, base_seconds=60.0, multiplier=2.0,
                                         max_seconds=300.0), 300.0)
        self.assertEqual(backoff_schedule(4, base_seconds=60.0, multiplier=2.0,
                                          max_seconds=300.0),
                         (60.0, 120.0, 240.0))
        self.assertEqual(backoff_schedule(1), ())
        for bad_attempt in (0, -1, True, 1.5, '1', None):
            with self.assertRaises(OutboxValidationError):
                compute_backoff(bad_attempt)
        for kwargs in ({'base_seconds': 0}, {'base_seconds': float('nan')},
                       {'multiplier': 0.5}, {'multiplier': float('inf')},
                       {'max_seconds': 30, 'base_seconds': 60},
                       {'max_seconds': float('nan')}):
            with self.assertRaises(OutboxValidationError):
                backoff_schedule(3, **kwargs)
        for bad_attempts in (0, 101, True, '5', None):
            with self.assertRaises(OutboxValidationError):
                backoff_schedule(bad_attempts)

        first = self.enqueue(key='state-1')
        self.assertEqual([row['id'] for row in self.outbox.list_due(TENANT_A)],
                         [first['id']])
        self.tick(10)
        failed1 = self.outbox.mark_failed(
            TENANT_A, first['id'], error='synthetic timeout', retryable=True)
        self.assertEqual(failed1['status'], 'failed')
        self.assertEqual(failed1['attempts'], 1)
        self.assertEqual(failed1['failed_at'], 1010.0)
        self.assertEqual(failed1['next_attempt_at'], 1070.0)
        self.assertEqual(failed1['last_error'], 'synthetic timeout')
        self.assertEqual(self.outbox.list_due(TENANT_A), [])
        self.assertEqual(self.outbox.list_events(TENANT_A, status='failed')[0]['id'],
                         first['id'])
        self.tick(60)
        self.assertEqual([row['id'] for row in self.outbox.list_due(TENANT_A)],
                         [first['id']])
        failed2 = self.outbox.mark_failed(
            TENANT_A, first['id'], error='synthetic timeout 2', retryable=True)
        self.assertEqual((failed2['status'], failed2['attempts']), ('failed', 2))
        self.assertEqual(failed2['next_attempt_at'], 1070.0 + 120.0)
        self.tick(119)
        self.assertEqual(self.outbox.list_due(TENANT_A), [])
        self.tick(1)
        self.assertEqual([row['id'] for row in self.outbox.list_due(TENANT_A)],
                         [first['id']])
        sent = self.outbox.mark_sent(TENANT_A, first['id'])
        self.assertEqual((sent['status'], sent['attempts'], sent['sent_at']),
                         ('sent', 3, 1190.0))
        self.assertIsNone(sent['next_attempt_at'])
        self.assertIsNone(sent['last_error'])
        self.assertEqual(self.outbox.list_due(TENANT_A), [])
        self.assertEqual(self.outbox.list_events(TENANT_A, status='sent')[0]['id'],
                         first['id'])
        for action in (
            lambda: self.outbox.mark_sent(TENANT_A, first['id']),
            lambda: self.outbox.mark_failed(TENANT_A, first['id']),
            lambda: self.outbox.mark_dead(TENANT_A, first['id']),
        ):
            with self.assertRaises(OutboxTransitionError):
                action()

        second = self.enqueue(key='state-2')
        dead_direct = self.outbox.mark_failed(
            TENANT_A, second['id'], error='permanent failure', retryable=False)
        self.assertEqual((dead_direct['status'], dead_direct['attempts']),
                         ('dead', 1))
        self.assertEqual(dead_direct['dead_at'], 1190.0)
        self.assertIsNone(dead_direct['next_attempt_at'])
        self.assertEqual(self.outbox.list_due(TENANT_A), [])
        with self.assertRaises(OutboxTransitionError):
            self.outbox.mark_sent(TENANT_A, second['id'])

        third = self.enqueue(key='state-3')
        self.outbox.mark_failed(TENANT_A, third['id'], error='failure one')
        self.outbox.mark_failed(TENANT_A, third['id'], error='failure two')
        dead_limit = self.outbox.mark_failed(
            TENANT_A, third['id'], error='failure three')
        self.assertEqual((dead_limit['status'], dead_limit['attempts']),
                         ('dead', 3))
        self.assertEqual(dead_limit['dead_at'], 1190.0)
        self.assertIsNone(dead_limit['next_attempt_at'])
        self.assertEqual(dead_limit['last_error'], 'failure three')
        self.assertEqual(len(self.outbox.list_due(TENANT_A)), 0)

        fourth = self.enqueue(key='state-4')
        dead_pending = self.outbox.mark_dead(TENANT_A, fourth['id'],
                                             error='cancelled')
        self.assertEqual((dead_pending['status'], dead_pending['attempts'],
                          dead_pending['dead_at']), ('dead', 0, 1190.0))
        self.assertEqual(self.outbox.list_due(TENANT_A), [])
        with self.assertRaises(OutboxValidationError):
            self.outbox.mark_failed(TENANT_A, fourth['id'], retryable='yes')
        with self.assertRaises(OutboxNotFoundError):
            self.outbox.mark_sent(TENANT_A, 999999)
        with self.assertRaises(OutboxTransitionError):
            self.outbox.mark_failed(TENANT_A, second['id'])

    def test_list_filters_pagination_persistence_and_append_only_triggers(self):
        e1 = self.enqueue(key='list-1', event_type='reading_alert')
        self.tick(1)
        e2 = self.enqueue(key='list-2', event_type='feedback_event',
                          payload={'feedback_id': 'fb_1', 'status': 'new'})
        self.tick(1)
        e3 = self.enqueue(key='list-3', event_type='reading_alert',
                          payload={'site_id': 'site-c', 'message': 'second'})
        self.outbox.mark_failed(TENANT_A, e1['id'], error='retry me')
        self.outbox.mark_sent(TENANT_A, e2['id'])
        self.outbox.mark_dead(TENANT_A, e3['id'], error='stopped')
        b1 = self.enqueue(tenant=TENANT_B, key='list-1',
                          event_type='feedback_event',
                          payload={'feedback_id': 'fb_b', 'status': 'new'},
                          recipient=EMAIL_B)

        self.assertEqual([row['id'] for row in self.outbox.list_events(TENANT_A)],
                         [e1['id'], e2['id'], e3['id']])
        self.assertEqual(
            [row['id'] for row in self.outbox.list_events(TENANT_A, limit=1, offset=1)],
            [e2['id']])
        self.assertEqual(
            [row['id'] for row in self.outbox.list_events(
                TENANT_A, event_type='reading_alert')],
            [e1['id'], e3['id']])
        self.assertEqual(
            [row['id'] for row in self.outbox.list_events(TENANT_A, status='sent')],
            [e2['id']])
        self.assertEqual(
            [row['id'] for row in self.outbox.list_events(
                TENANT_A, status='pending')], [])
        self.assertEqual([row['id'] for row in self.outbox.list_events(TENANT_B)],
                         [b1['id']])
        with self.assertRaises(OutboxValidationError):
            self.outbox.list_events(TENANT_A, status='unknown')
        with self.assertRaises(OutboxValidationError):
            self.outbox.list_events(TENANT_A, event_type='UPPER')
        self.assertEqual(len(self.outbox.list_events(TENANT_A, limit='bad')), 3)
        self.assertEqual(len(self.outbox.list_events(TENANT_A, limit=0, offset=-5)), 1)
        self.assertEqual(self.outbox.list_due(TENANT_A, limit=0), [])

        # Close/reopen preserves all state, tenant isolation and idempotency.
        self.outbox.close()
        reopened = PilotEventOutbox(
            self.path, max_payload_bytes=512, max_attempts=3,
            base_backoff_seconds=60.0, backoff_multiplier=2.0,
            max_backoff_seconds=300.0, now=lambda: self.clock[0])
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.get_event(TENANT_A, e1['id'])['status'], 'failed')
        self.assertEqual(reopened.get_event(TENANT_A, e2['id'])['status'], 'sent')
        self.assertEqual(reopened.get_event(TENANT_A, e3['id'])['status'], 'dead')
        self.assertEqual(reopened.get_event(TENANT_A, e3['id'])['last_error'],
                         'stopped')
        self.assertEqual(reopened.list_events(TENANT_B)[0]['id'], b1['id'])
        replay = reopened.enqueue(TENANT_A, 'list-2', 'feedback_event',
                                  {'status': 'new', 'feedback_id': 'fb_1'},
                                  recipient=EMAIL_A)
        self.assertEqual(replay['id'], e2['id'])
        self.assertEqual(len(reopened.list_events(TENANT_A)), 3)
        self.tick(60)
        due = reopened.list_due(TENANT_A)
        self.assertEqual([row['id'] for row in due], [e1['id']])
        self.assertEqual(due[0]['next_attempt_at'], 1002.0 + 60.0)

        # Append-only triggers reject delete and immutable event-field updates.
        with self.assertRaises(sqlite3.DatabaseError):
            reopened._db.execute('DELETE FROM pilot_event_outbox WHERE id=?',
                                 (e1['id'],))
        reopened._db.rollback()
        immutable_updates = [
            ('UPDATE pilot_event_outbox SET payload=? WHERE id=?',
             ('{"tampered":true}', e1['id'])),
            ('UPDATE pilot_event_outbox SET tenant_id=? WHERE id=?',
             (TENANT_B, e1['id'])),
            ('UPDATE pilot_event_outbox SET idempotency_key=? WHERE id=?',
             ('tampered-key', e1['id'])),
            ('UPDATE pilot_event_outbox SET event_type=? WHERE id=?',
             ('tampered_event', e1['id'])),
            ('UPDATE pilot_event_outbox SET created_at=? WHERE id=?',
             (1.0, e1['id'])),
        ]
        for query, params in immutable_updates:
            with self.subTest(query=query):
                with self.assertRaises(sqlite3.DatabaseError):
                    reopened._db.execute(query, params)
                reopened._db.rollback()
        # A direct illegal status regression is also rejected at the DB trigger.
        with self.assertRaises(sqlite3.DatabaseError):
            reopened._db.execute(
                "UPDATE pilot_event_outbox SET status='pending' WHERE id=?",
                (e2['id'],))
        reopened._db.rollback()
        self.assertEqual(reopened.get_event(TENANT_A, e1['id'])['status'], 'failed')
        self.assertEqual(reopened.get_event(TENANT_A, e2['id'])['status'], 'sent')
        self.assertEqual(reopened.get_event(TENANT_A, e3['id'])['status'], 'dead')
        self.assertEqual(len(reopened.list_events(TENANT_A)), 3)
        self.assertEqual(len(reopened.list_events(TENANT_B)), 1)

    def test_concurrent_idempotent_enqueue_creates_exactly_one_event(self):
        payload = {'site_id': 'concurrent-site', 'message': 'same event'}
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(
                lambda _index: self.outbox.enqueue(
                    TENANT_A, 'concurrent-key', 'reading_alert', payload),
                range(8)))
        self.assertEqual(len({row['id'] for row in results}), 1)
        self.assertEqual(len(self.outbox.list_events(TENANT_A)), 1)
        self.assertEqual(results[0]['payload'], payload)
        self.assertEqual(results[0]['status'], 'pending')


if __name__ == '__main__':
    unittest.main()
