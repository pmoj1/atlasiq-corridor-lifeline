"""Synthetic tests for tenant config-change approvals (A329).

Pure synthetic fixtures only: temp private SQLite or :memory:, deterministic
fake clocks, optional deterministic id generator, no real tenants, users,
secrets, network, HTTP, sleeps or wall-clock timing. Covers propose/approve/deny
separation of duties, exact expiry boundaries, append-only rollback records,
strict tenant isolation, audit-ready chronological records, secret-value
refusal/redaction, append-only SQLite triggers, persistence, deterministic
clock/id injection and concurrent decision/rollback behavior.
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

from corridor_lifeline.pilot_config_changes import (
    ConfigChangeError,
    ConfigChangeExpiredError,
    ConfigChangeNotFoundError,
    ConfigChangeSecretError,
    ConfigChangeSeparationError,
    ConfigChangeStateError,
    ConfigChangeStorageError,
    ConfigChangeValidationError,
    PilotConfigChangeStore,
)

TENANT_A = 'ten_a329_alpha'
TENANT_B = 'ten_a329_beta'
TENANT_MISSING = 'ten_a329_missing'
PROPOSER = 'alice@example.invalid'
APPROVER = 'bob@example.invalid'
ROLLBACK_ACTOR = 'carol@example.invalid'
SECRET_MARKER = 'SYNTHETIC_A329_SECRET_DO_NOT_ECHO'


class FakeClock:
    def __init__(self, now=1000.0):
        self.now = now
        self.calls = 0

    def __call__(self):
        self.calls += 1
        return self.now

    def advance(self, seconds):
        self.now += seconds


class DeterministicIds:
    def __init__(self):
        self.counts = {}

    def __call__(self, prefix):
        count = self.counts.get(prefix, 0) + 1
        self.counts[prefix] = count
        return prefix + f'{count:024x}'


class ConfigChangeTests(unittest.TestCase):
    def make_store(self, *, path=None, clock=None, id_generator=None, **kwargs):
        if path is None:
            temp = tempfile.TemporaryDirectory()
            self.addCleanup(temp.cleanup)
            path = Path(temp.name) / 'config_changes.sqlite3'
        if clock is None:
            clock = FakeClock(1000.0)
        if id_generator is None:
            id_generator = DeterministicIds()
        kwargs.setdefault('now', clock)
        store = PilotConfigChangeStore(
            str(path), id_generator=id_generator, **kwargs)
        self.addCleanup(store.close)
        return store, clock, Path(path)

    @staticmethod
    def actions_for(store, tenant_id, change_id):
        return [item['action'] for item in store.list_events(tenant_id)['items']
                if item['change_id'] == change_id]

    def test_propose_approve_deny_separation_and_expiry_boundaries(self):
        store, clock, path = self.make_store(default_expiry_seconds=60)
        record = store.propose_change(
            TENANT_A, 'pilot.maintenance_banner', False, True,
            proposed_by=PROPOSER)
        self.assertEqual(set(record), {
            'change_id', 'tenant_id', 'config_key', 'previous_value',
            'proposed_value', 'proposed_by', 'proposed_at', 'expires_at',
            'status', 'is_pending', 'is_approved', 'is_expired',
            'decided_by', 'decided_at', 'rolled_back_by', 'rolled_back_at',
            'rollback_id'})
        self.assertRegex(record['change_id'], r'^chg_[0-9a-f]{24}$')
        self.assertEqual(
            (record['tenant_id'], record['config_key'],
             record['previous_value'], record['proposed_value'],
             record['proposed_by'], record['proposed_at'],
             record['expires_at'], record['status'], record['is_pending'],
             record['is_approved'], record['is_expired']),
            (TENANT_A, 'pilot.maintenance_banner', False, True, PROPOSER,
             1000.0, 1060.0, 'pending', True, False, False))
        self.assertEqual(
            (record['decided_by'], record['decided_at'],
             record['rolled_back_by'], record['rolled_back_at'],
             record['rollback_id']), (None, None, None, None, None))
        events = store.list_events(TENANT_A)
        self.assertEqual(events['count'], 1)
        event = events['items'][0]
        self.assertEqual(
            (event['tenant_id'], event['change_id'], event['action'],
             event['actor'], event['at'], event['detail']),
            (TENANT_A, record['change_id'], 'proposed', PROPOSER, 1000.0,
             {'config_key': 'pilot.maintenance_banner',
              'expires_at': 1060.0, 'status': 'pending'}))
        self.assertEqual(store.get_change(TENANT_A, record['change_id']),
                         record)

        # Separation of duties: proposer cannot approve/deny own change,
        # including case variants; attempts never mutate state or events.
        for actor in (PROPOSER, PROPOSER.upper()):
            with self.assertRaises(ConfigChangeSeparationError) as exc:
                store.approve_change(
                    TENANT_A, record['change_id'], approver=actor)
            self.assertEqual(str(exc.exception),
                             'Proposer cannot approve their own change')
            with self.assertRaises(ConfigChangeSeparationError) as exc:
                store.deny_change(
                    TENANT_A, record['change_id'], approver=actor)
            self.assertEqual(str(exc.exception),
                             'Proposer cannot deny their own change')
        self.assertEqual(
            store.get_change(TENANT_A, record['change_id'])['status'],
            'pending')
        self.assertEqual(
            self.actions_for(store, TENANT_A, record['change_id']),
            ['proposed'])

        approved = store.approve_change(
            TENANT_A, record['change_id'], approver=APPROVER)
        self.assertEqual(
            (approved['status'], approved['is_approved'],
             approved['is_pending'], approved['decided_by'],
             approved['decided_at']),
            ('approved', True, False, APPROVER, 1000.0))
        self.assertEqual(
            self.actions_for(store, TENANT_A, record['change_id']),
            ['proposed', 'approved'])
        for action, message in (
                ('approve', 'Config change request is not awaiting approval'),
                ('deny', 'Config change request is not awaiting a decision')):
            with self.assertRaises(ConfigChangeStateError) as exc:
                if action == 'approve':
                    store.approve_change(
                        TENANT_A, record['change_id'], approver=APPROVER)
                else:
                    store.deny_change(
                        TENANT_A, record['change_id'], approver=APPROVER)
            self.assertEqual(str(exc.exception), message)

        # Deny flow also enforces separation of duties and is final.
        clock.now = 1001.0
        denied_req = store.propose_change(
            TENANT_A, 'pilot.export_bundle', False, True,
            proposed_by=PROPOSER, expires_in_seconds=60)
        self.assertEqual(denied_req['expires_at'], 1061.0)
        with self.assertRaises(ConfigChangeSeparationError):
            store.deny_change(
                TENANT_A, denied_req['change_id'], approver=PROPOSER)
        denied = store.deny_change(
            TENANT_A, denied_req['change_id'], approver=APPROVER)
        self.assertEqual(
            (denied['status'], denied['is_pending'], denied['is_expired'],
             denied['decided_by'], denied['decided_at']),
            ('denied', False, False, APPROVER, 1001.0))
        self.assertEqual(
            self.actions_for(store, TENANT_A, denied_req['change_id']),
            ['proposed', 'denied'])
        with self.assertRaises(ConfigChangeStateError):
            store.approve_change(
                TENANT_A, denied_req['change_id'], approver=APPROVER)
        with self.assertRaises(ConfigChangeStateError):
            store.deny_change(
                TENANT_A, denied_req['change_id'], approver=APPROVER)

        # No-op/equal values (including key-order equivalence) are rejected;
        # bounded nested JSON-safe values are preserved canonically.
        with self.assertRaises(ConfigChangeValidationError) as exc:
            store.propose_change(
                TENANT_A, 'pilot.nested', {'a': 1, 'b': [1, 2]},
                {'b': [1, 2], 'a': 1}, proposed_by=PROPOSER)
        self.assertEqual(str(exc.exception),
                         'proposed_value must differ from previous_value')
        nested = store.propose_change(
            TENANT_A, 'pilot.nested',
            {'a': [1, None, True], 'b': 2},
            {'a': [1, None, False], 'b': 2.5},
            proposed_by=PROPOSER, expires_in_seconds=3600)
        self.assertEqual(nested['previous_value'],
                         {'a': [1, None, True], 'b': 2})
        self.assertEqual(nested['proposed_value'],
                         {'a': [1, None, False], 'b': 2.5})
        self.assertEqual(nested['status'], 'pending')

        # Expiry boundary exact: at now >= expires_at status is expired and
        # approve/deny raise without mutation/events.
        clock.now = 2000.0
        expiring = store.propose_change(
            TENANT_A, 'pilot.expiring', False, True,
            proposed_by=PROPOSER, expires_in_seconds=10)
        self.assertEqual(expiring['expires_at'], 2010.0)
        clock.now = 2009.999
        self.assertEqual(
            store.get_change(TENANT_A, expiring['change_id'])['status'],
            'pending')
        clock.now = 2010.0
        expired = store.get_change(TENANT_A, expiring['change_id'])
        self.assertEqual(
            (expired['status'], expired['is_expired'], expired['is_pending'],
             expired['decided_by'], expired['decided_at']),
            ('expired', True, False, None, None))
        for action in ('approve', 'deny'):
            with self.assertRaises(ConfigChangeExpiredError) as exc:
                if action == 'approve':
                    store.approve_change(
                        TENANT_A, expiring['change_id'], approver=APPROVER)
                else:
                    store.deny_change(
                        TENANT_A, expiring['change_id'], approver=APPROVER)
            self.assertEqual(str(exc.exception),
                             'Config change request has expired')
        self.assertEqual(
            self.actions_for(store, TENANT_A, expiring['change_id']),
            ['proposed'])
        # Approval just before expiry succeeds and remains approved after the
        # original deadline because the approval decision was timely.
        clock.now = 3000.0
        timely = store.propose_change(
            TENANT_A, 'pilot.timely', 1, 2, proposed_by=PROPOSER,
            expires_in_seconds=10)
        clock.now = 3009.999
        timely_approved = store.approve_change(
            TENANT_A, timely['change_id'], approver=APPROVER)
        self.assertEqual(timely_approved['status'], 'approved')
        self.assertEqual(timely_approved['decided_at'], 3009.999)
        clock.now = 3010.0
        self.assertEqual(
            store.get_change(TENANT_A, timely['change_id'])['status'],
            'approved')
        listed = store.list_changes(TENANT_A, status='expired')
        self.assertEqual([item['change_id'] for item in listed['items']],
                         [expiring['change_id']])
        # Invalid expiry windows fail fixed validation without creating rows.
        before = store.list_changes(TENANT_A)['count']
        for bad_expiry in (0, -1, True, 60.0, '60', 30 * 24 * 3600 + 1):
            with self.assertRaises(ConfigChangeValidationError):
                store.propose_change(
                    TENANT_A, 'pilot.bad_expiry', False, True,
                    proposed_by=PROPOSER, expires_in_seconds=bad_expiry)
        self.assertEqual(store.list_changes(TENANT_A)['count'], before)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

    def test_rollback_record_idempotence_and_tenant_isolation(self):
        store, clock, path = self.make_store(default_expiry_seconds=60)
        change = store.propose_change(
            TENANT_A, 'pilot.fuel_threshold', {'enabled': False},
            {'enabled': True}, proposed_by=PROPOSER)
        store.approve_change(TENANT_A, change['change_id'], approver=APPROVER)
        clock.advance(5)
        rollback = store.rollback_change(
            TENANT_A, change['change_id'], rolled_back_by=ROLLBACK_ACTOR)
        self.assertEqual(set(rollback), {
            'rollback_id', 'change_id', 'tenant_id', 'config_key',
            'restored_value', 'reverted_value', 'rolled_back_by',
            'rolled_back_at'})
        self.assertRegex(rollback['rollback_id'], r'^rbl_[0-9a-f]{24}$')
        self.assertEqual(
            (rollback['change_id'], rollback['tenant_id'],
             rollback['config_key'], rollback['restored_value'],
             rollback['reverted_value'], rollback['rolled_back_by'],
             rollback['rolled_back_at']),
            (change['change_id'], TENANT_A, 'pilot.fuel_threshold',
             {'enabled': False}, {'enabled': True}, ROLLBACK_ACTOR, 1005.0))
        rolled = store.get_change(TENANT_A, change['change_id'])
        self.assertEqual(
            (rolled['status'], rolled['is_pending'], rolled['is_approved'],
             rolled['rolled_back_by'], rolled['rolled_back_at'],
             rolled['rollback_id']),
            ('rolled_back', False, False, ROLLBACK_ACTOR, 1005.0,
             rollback['rollback_id']))
        self.assertEqual(
            self.actions_for(store, TENANT_A, change['change_id']),
            ['proposed', 'approved', 'rolled_back'])
        self.assertEqual(
            store.get_rollback(TENANT_A, rollback['rollback_id']), rollback)
        self.assertEqual(
            store.get_rollback(TENANT_B, rollback['rollback_id']), None)
        self.assertEqual(store.get_rollback(
            TENANT_A, 'rbl_' + '0' * 24), None)
        # Idempotent rollback returns original record, no new event/row.
        replay = store.rollback_change(
            TENANT_A, change['change_id'], rolled_back_by='dave@example.invalid')
        self.assertEqual(replay, rollback)
        self.assertEqual(store.list_rollbacks(TENANT_A)['count'], 1)
        self.assertEqual(store.list_events(TENANT_A)['count'], 3)

        # Pending, denied and foreign/missing requests cannot be rolled back.
        pending = store.propose_change(
            TENANT_A, 'pilot.pending_rollback', 1, 2,
            proposed_by=PROPOSER, expires_in_seconds=86400)
        with self.assertRaises(ConfigChangeStateError) as exc:
            store.rollback_change(
                TENANT_A, pending['change_id'], rolled_back_by=ROLLBACK_ACTOR)
        self.assertEqual(str(exc.exception),
                         'Only approved config changes can be rolled back')
        denied = store.propose_change(
            TENANT_A, 'pilot.denied_rollback', 1, 2,
            proposed_by=PROPOSER, expires_in_seconds=60)
        store.deny_change(TENANT_A, denied['change_id'], approver=APPROVER)
        with self.assertRaises(ConfigChangeStateError):
            store.rollback_change(
                TENANT_A, denied['change_id'], rolled_back_by=ROLLBACK_ACTOR)
        with self.assertRaises(ConfigChangeNotFoundError) as exc:
            store.rollback_change(
                TENANT_B, pending['change_id'], rolled_back_by=ROLLBACK_ACTOR)
        self.assertEqual(str(exc.exception),
                         'Config change request not found')
        with self.assertRaises(ConfigChangeNotFoundError):
            store.rollback_change(
                TENANT_A, 'chg_' + '0' * 24, rolled_back_by=ROLLBACK_ACTOR)
        self.assertEqual(
            store.get_change(TENANT_A, pending['change_id'])['status'],
            'pending')

        # Approved change can still be rolled back after original approval
        # deadline; status remains approved until rolled back.
        clock.now = 4000.0
        approved_change = store.propose_change(
            TENANT_A, 'pilot.late_rollback', 'a', 'b',
            proposed_by=PROPOSER, expires_in_seconds=10)
        clock.now = 4009.999
        store.approve_change(
            TENANT_A, approved_change['change_id'], approver=APPROVER)
        clock.now = 5000.0
        self.assertEqual(
            store.get_change(TENANT_A, approved_change['change_id'])
            ['status'], 'approved')
        late = store.rollback_change(
            TENANT_A, approved_change['change_id'],
            rolled_back_by=ROLLBACK_ACTOR)
        self.assertEqual(late['rolled_back_at'], 5000.0)
        self.assertEqual(late['restored_value'], 'a')
        self.assertEqual(late['reverted_value'], 'b')
        self.assertEqual(
            store.get_change(TENANT_A, approved_change['change_id'])
            ['status'], 'rolled_back')

        # Strict tenant isolation: same config key/actors in tenant B are
        # independent; foreign/missing get/approve/deny/rollback never leak.
        clock.now = 6000.0
        b_change = store.propose_change(
            TENANT_B, 'pilot.fuel_threshold', {'enabled': False},
            {'enabled': True}, proposed_by=PROPOSER, expires_in_seconds=60)
        self.assertEqual(
            store.get_change(TENANT_B, change['change_id']), None)
        self.assertEqual(
            store.get_change(TENANT_A, b_change['change_id']), None)
        for action in ('approve', 'deny'):
            with self.assertRaises(ConfigChangeNotFoundError) as exc:
                if action == 'approve':
                    store.approve_change(
                        TENANT_B, change['change_id'], approver=APPROVER)
                else:
                    store.deny_change(
                        TENANT_B, change['change_id'], approver=APPROVER)
            self.assertEqual(str(exc.exception),
                             'Config change request not found')
        with self.assertRaises(ConfigChangeNotFoundError) as exc:
            store.approve_change(
                TENANT_B, 'chg_' + '0' * 24, approver=APPROVER)
        self.assertEqual(str(exc.exception),
                         'Config change request not found')
        self.assertEqual(
            store.get_change(TENANT_A, change['change_id'])['status'],
            'rolled_back')
        b_approved = store.approve_change(
            TENANT_B, b_change['change_id'], approver=APPROVER)
        self.assertEqual(b_approved['status'], 'approved')
        self.assertEqual(
            store.get_change(TENANT_A, pending['change_id'])['status'],
            'pending')
        self.assertEqual(
            [item['change_id'] for item in
             store.list_changes(TENANT_B)['items']], [b_change['change_id']])
        self.assertEqual(
            [item['change_id'] for item in
             store.list_events(TENANT_B)['items']
             if item['change_id'] == b_change['change_id']],
            [b_change['change_id'], b_change['change_id']])
        self.assertEqual(
            [item['tenant_id'] for item in
             store.list_events(TENANT_B)['items']],
            [TENANT_B, TENANT_B])
        self.assertEqual(
            store.list_rollbacks(TENANT_B),
            {'items': [], 'count': 0})
        self.assertEqual(
            store.list_changes(TENANT_MISSING),
            {'items': [], 'count': 0})
        self.assertEqual(
            store.list_events(TENANT_MISSING),
            {'items': [], 'count': 0})
        self.assertEqual(
            store.list_rollbacks(TENANT_MISSING),
            {'items': [], 'count': 0})
        # Rollback listing is tenant-filtered, newest-first and paginated.
        all_a_rollbacks = store.list_rollbacks(TENANT_A)
        self.assertEqual(all_a_rollbacks['count'], 2)
        self.assertEqual(
            [item['rolled_back_at'] for item in all_a_rollbacks['items']],
            [5000.0, 1005.0])
        page = store.list_rollbacks(TENANT_A, limit=1, offset=1)
        self.assertEqual(page['count'], 1)
        self.assertEqual(page['items'][0]['rollback_id'],
                         rollback['rollback_id'])
        self.assertEqual(
            [item['tenant_id'] for item in
             store.list_rollbacks(TENANT_A)['items']],
            [TENANT_A, TENANT_A])

    def test_secret_value_guards_redaction_and_no_storage_or_logging(self):
        store, clock, path = self.make_store(default_expiry_seconds=60)
        marker = SECRET_MARKER
        secret_payloads = (
            {'password': marker},
            {'nested': {'token': marker}},
            {'items': [{'cookie': marker}]},
            {'secret': 'x'},
            {'passwd': 'x'},
            {'passcode': 'x'},
            {'authorization': 'x'},
            {'credential': 'x'},
            {'api_key': 'x'},
            {'apikey': 'x'},
            {'private_key': 'x'},
            {'session': 'x'},
            {'session_id': 'x'},
            {'csrf': 'x'},
            {'otp': 'x'},
            {'bearer': 'x'},
            {'signature': 'x'},
            'password=' + marker,
            'Bearer ' + marker,
            'atlasiq_pilot_session=' + marker,
            'pbkdf2_sha256$1000$synthetic$digest',
            'whsec_synthetic_a329_secret_value',
            '-----BEGIN PRIVATE KEY-----\nsynthetic',
        )

        class SecretObject:
            def __repr__(self):
                return 'REPR_' + marker

        invalid_payloads = (
            SecretObject(), b'bytes', {1, 2},
            math.nan, math.inf, -math.inf, 1 << 1025,
            'x' * 2049, 'bad\nvalue',
            {'a': {'b': {'c': {'d': {'e': 'too-deep'}}}}},
            ['x'] * 101,
            {f'k{index}': 'v' for index in range(51)},
            {'x' * 101: 'v'}, {'bad\nkey': 'v'}, {1: 'key'},
        )
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            for payload in secret_payloads:
                with self.subTest(secret_payload=payload):
                    with self.assertRaises(ConfigChangeSecretError) as exc:
                        store.propose_change(
                            TENANT_A, 'pilot.safe_key', False, payload,
                            proposed_by=PROPOSER)
                    self.assertEqual(
                        str(exc.exception),
                        'config change values must not contain secret values')
                    self.assertNotIn(marker, str(exc.exception))
                    self.assertNotIn('password=', str(exc.exception))
                    self.assertNotIn('Bearer', str(exc.exception))
            with self.assertRaises(ConfigChangeSecretError) as exc:
                store.propose_change(
                    TENANT_A, 'pilot.safe_key', ('password=' + marker), True,
                    proposed_by=PROPOSER)
            self.assertNotIn(marker, str(exc.exception))
            for payload in invalid_payloads:
                with self.subTest(invalid_payload=type(payload).__name__):
                    with self.assertRaises(ConfigChangeValidationError) as exc:
                        store.propose_change(
                            TENANT_A, 'pilot.safe_key', False, payload,
                            proposed_by=PROPOSER)
                    self.assertNotIn(marker, str(exc.exception))
                    self.assertNotIn(repr(SecretObject()), str(exc.exception))
            for bad_key in ('', 'Upper', 'has space', 'x' * 129, None, 3, []):
                with self.assertRaises(ConfigChangeValidationError):
                    store.propose_change(
                        TENANT_A, bad_key, False, True, proposed_by=PROPOSER)
            for secret_key in (
                    'auth.secret_key', 'tenant.token', 'user.password',
                    'api_key.value', 'auth.secret_marker'):
                with self.assertRaises(ConfigChangeSecretError) as exc:
                    store.propose_change(
                        TENANT_A, secret_key, False, True,
                        proposed_by=PROPOSER)
                self.assertEqual(str(exc.exception),
                                 'config_key must not name a secret')
                self.assertNotIn(secret_key, str(exc.exception))
        self.assertEqual(out.getvalue() + err.getvalue(), '')
        self.assertEqual(
            store.list_changes(TENANT_A), {'items': [], 'count': 0})
        self.assertEqual(store.list_events(TENANT_A)['count'], 0)
        raw = path.read_bytes().decode('latin-1')
        self.assertNotIn(marker, raw)

        # Safe bounded values succeed; secret-like actors are redacted and
        # never stored/returned/logged, and redacted identities cannot decide
        # their own change because they compare equal.
        safe = store.propose_change(
            TENANT_A, 'pilot.safe_settings',
            {'mode': 'normal', 'threshold': 10, 'note': 'safe old value'},
            {'mode': 'conservative', 'threshold': 12,
             'note': 'safe new value', 'list': [1, None, True]},
            proposed_by=PROPOSER)
        self.assertNotIn(marker, json.dumps(safe))
        redacted = store.propose_change(
            TENANT_A, 'pilot.redacted_actor', 'old', 'new',
            proposed_by='password=' + marker)
        self.assertEqual(redacted['proposed_by'], '[REDACTED]')
        self.assertNotIn(marker, json.dumps(redacted))
        with self.assertRaises(ConfigChangeSeparationError) as exc:
            store.approve_change(
                TENANT_A, redacted['change_id'], approver='Bearer ' + marker)
        self.assertEqual(str(exc.exception),
                         'Proposer cannot approve their own change')
        self.assertNotIn(marker, str(exc.exception))
        approved = store.approve_change(
            TENANT_A, redacted['change_id'], approver=APPROVER)
        self.assertEqual(approved['status'], 'approved')
        self.assertEqual(approved['proposed_by'], '[REDACTED]')
        events = store.list_events(TENANT_A)
        self.assertEqual(
            [item['actor'] for item in events['items']],
            [PROPOSER, '[REDACTED]', APPROVER])
        everything = json.dumps({
            'safe': safe,
            'redacted': redacted,
            'approved': approved,
            'events': events,
            'rollbacks': store.list_rollbacks(TENANT_A),
            'list': store.list_changes(TENANT_A),
        })
        self.assertNotIn(marker, everything)
        self.assertNotIn(marker, repr(store))
        self.assertNotIn(marker, path.read_bytes().decode('latin-1'))
        self.assertNotIn(marker, str(store._db.execute(
            'SELECT * FROM pilot_config_change_requests').fetchall()))

    def test_audit_triggers_persistence_closed_storage_and_constructor(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path = Path(temp.name) / 'config_changes.sqlite3'
        clock = FakeClock(1000.0)
        ids = DeterministicIds()
        store = PilotConfigChangeStore(
            str(path), default_expiry_seconds=60, now=clock,
            id_generator=ids)
        self.addCleanup(store.close)
        change = store.propose_change(
            TENANT_A, 'pilot.audit_key', False, True,
            proposed_by=PROPOSER)
        store.approve_change(TENANT_A, change['change_id'], approver=APPROVER)
        rollback = store.rollback_change(
            TENANT_A, change['change_id'], rolled_back_by=ROLLBACK_ACTOR)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(sorted(p.name for p in path.parent.iterdir()),
                         ['config_changes.sqlite3'])
        original_change = store.get_change(TENANT_A, change['change_id'])
        original_events = store.list_events(TENANT_A)
        original_rollbacks = store.list_rollbacks(TENANT_A)
        store.close()
        store.close()  # idempotent close

        reopened = PilotConfigChangeStore(
            str(path), default_expiry_seconds=60, now=clock,
            id_generator=DeterministicIds())
        self.addCleanup(reopened.close)
        self.assertEqual(
            reopened.get_change(TENANT_A, change['change_id']),
            original_change)
        self.assertEqual(reopened.list_events(TENANT_A), original_events)
        self.assertEqual(reopened.list_rollbacks(TENANT_A),
                         original_rollbacks)
        self.assertEqual(
            reopened.get_rollback(TENANT_A, rollback['rollback_id']),
            rollback)

        # Append-only/immutable triggers reject direct tampering.
        for table in ('pilot_config_change_requests',
                      'pilot_config_change_rollbacks',
                      'pilot_config_change_events'):
            with self.assertRaises(sqlite3.DatabaseError):
                reopened._db.execute(f'DELETE FROM {table}')
            reopened._db.rollback()
        for query, params in (
                ('UPDATE pilot_config_change_events SET actor=? WHERE event_id=1',
                 ('tampered',)),
                ('UPDATE pilot_config_change_rollbacks SET rolled_back_by=?'
                 ' WHERE rollback_id=?', ('tampered', rollback['rollback_id'])),
                ('UPDATE pilot_config_change_requests SET state=?'
                 ' WHERE change_id=?', ('approved', change['change_id'])),
                ('UPDATE pilot_config_change_requests SET change_id=?'
                 ' WHERE change_id=?',
                 ('chg_' + 'f' * 24, change['change_id'])),
                ('UPDATE pilot_config_change_requests SET tenant_id=?'
                 ' WHERE change_id=?', (TENANT_B, change['change_id'])),
                ('UPDATE pilot_config_change_requests SET config_key=?'
                 ' WHERE change_id=?', ('pilot.tampered', change['change_id'])),
                ('UPDATE pilot_config_change_requests SET previous_value=?'
                 ' WHERE change_id=?', ('true', change['change_id'])),
                ('UPDATE pilot_config_change_requests SET proposed_value=?'
                 ' WHERE change_id=?', ('false', change['change_id'])),
                ('UPDATE pilot_config_change_requests SET proposed_by=?'
                 ' WHERE change_id=?', ('tampered', change['change_id'])),
                ('UPDATE pilot_config_change_requests SET proposed_at=?'
                 ' WHERE change_id=?', (1.0, change['change_id'])),
                ('UPDATE pilot_config_change_requests SET expires_at=?'
                 ' WHERE change_id=?', (999999.0, change['change_id']))):
            with self.subTest(query=query):
                with self.assertRaises(sqlite3.DatabaseError):
                    reopened._db.execute(query, params)
                reopened._db.rollback()
        denied = reopened.propose_change(
            TENANT_A, 'pilot.denied_state', 1, 2, proposed_by=PROPOSER)
        reopened.deny_change(
            TENANT_A, denied['change_id'], approver=APPROVER)
        approved2 = reopened.propose_change(
            TENANT_A, 'pilot.approved_state', 1, 2, proposed_by=PROPOSER)
        reopened.approve_change(
            TENANT_A, approved2['change_id'], approver=APPROVER)
        for change_id, state in (
                (denied['change_id'], 'pending'),
                (approved2['change_id'], 'pending'),
                (approved2['change_id'], 'denied')):
            with self.assertRaises(sqlite3.DatabaseError):
                reopened._db.execute(
                    'UPDATE pilot_config_change_requests SET state=?'
                    ' WHERE change_id=?', (state, change_id))
            reopened._db.rollback()
        self.assertEqual(
            reopened.get_change(TENANT_A, change['change_id']),
            original_change)
        self.assertEqual(reopened.list_events(TENANT_A)['count'], 7)

        # Closed store refuses every operation with fixed storage errors.
        closed = PilotConfigChangeStore(':memory:', now=FakeClock(0.0))
        closed.close()
        closed.close()
        cid = 'chg_' + '0' * 24
        rid = 'rbl_' + '0' * 24
        closed_calls = (
            lambda: closed.propose_change(
                TENANT_A, 'pilot.closed', False, True, proposed_by=PROPOSER),
            lambda: closed.get_change(TENANT_A, cid),
            lambda: closed.list_changes(TENANT_A),
            lambda: closed.approve_change(TENANT_A, cid, approver=APPROVER),
            lambda: closed.deny_change(TENANT_A, cid, approver=APPROVER),
            lambda: closed.rollback_change(
                TENANT_A, cid, rolled_back_by=ROLLBACK_ACTOR),
            lambda: closed.get_rollback(TENANT_A, rid),
            lambda: closed.list_rollbacks(TENANT_A),
            lambda: closed.list_events(TENANT_A),
        )
        for call in closed_calls:
            with self.assertRaises(ConfigChangeStorageError) as exc:
                call()
            self.assertEqual(str(exc.exception),
                             'Config change storage unavailable')
        with PilotConfigChangeStore(':memory:', now=FakeClock(0.0)) as cm:
            self.assertEqual(cm.list_changes(TENANT_A)['count'], 0)
        with self.assertRaises(ConfigChangeStorageError):
            cm.list_events(TENANT_A)

        # Constructor validation and safe storage errors never echo paths.
        for bad_expiry in (0, -1, True, 1.5, 30 * 24 * 3600 + 1, '60', None):
            with self.assertRaises(ConfigChangeValidationError):
                PilotConfigChangeStore(
                    ':memory:', default_expiry_seconds=bad_expiry)
        with self.assertRaises(ConfigChangeValidationError):
            PilotConfigChangeStore(':memory:', now='not-callable')
        with self.assertRaises(ConfigChangeValidationError):
            PilotConfigChangeStore(':memory:', id_generator=123)
        blocker = Path(temp.name) / 'not-a-directory'
        blocker.write_text('synthetic')
        with self.assertRaises(ConfigChangeStorageError) as exc:
            PilotConfigChangeStore(str(blocker / 'changes.sqlite3'))
        self.assertEqual(str(exc.exception),
                         'Config change storage unavailable')
        self.assertNotIn('not-a-directory', str(exc.exception))

    def test_deterministic_runs_clock_validation_and_id_generator(self):
        def run_once():
            clock = FakeClock(2000.0)
            store = PilotConfigChangeStore(
                ':memory:', default_expiry_seconds=30, now=clock,
                id_generator=DeterministicIds())
            try:
                p1 = store.propose_change(
                    TENANT_A, 'pilot.flag', False, True, proposed_by=PROPOSER,
                    expires_in_seconds=20)
                clock.now = 2005.0
                a1 = store.approve_change(
                    TENANT_A, p1['change_id'], approver=APPROVER)
                clock.now = 2010.0
                r1 = store.rollback_change(
                    TENANT_A, p1['change_id'], rolled_back_by=ROLLBACK_ACTOR)
                p2 = store.propose_change(
                    TENANT_A, 'pilot.other', {'x': 1}, {'x': 2},
                    proposed_by=PROPOSER)
                clock.now = 2015.0
                d2 = store.deny_change(
                    TENANT_A, p2['change_id'], approver=APPROVER)
                p3 = store.propose_change(
                    TENANT_A, 'pilot.expiring', 0, 1, proposed_by=PROPOSER,
                    expires_in_seconds=5)
                clock.now = 2020.0
                exp3 = store.get_change(TENANT_A, p3['change_id'])
                return {
                    'p1': p1, 'a1': a1, 'r1': r1, 'p2': p2, 'd2': d2,
                    'p3': p3, 'exp3': exp3,
                    'changes': store.list_changes(TENANT_A),
                    'rollbacks': store.list_rollbacks(TENANT_A),
                    'events': store.list_events(TENANT_A),
                    'clock_calls': clock.calls > 0,
                }
            finally:
                store.close()

        first = run_once()
        second = run_once()
        self.assertEqual(first, second)
        self.assertTrue(first['clock_calls'])
        self.assertEqual(first['p1']['change_id'],
                         'chg_' + f'{1:024x}')
        self.assertEqual(first['p1']['expires_at'], 2020.0)
        self.assertEqual(first['p1']['proposed_at'], 2000.0)
        self.assertEqual(first['r1']['rollback_id'],
                         'rbl_' + f'{1:024x}')
        self.assertEqual(first['r1']['rolled_back_at'], 2010.0)
        self.assertEqual(first['p2']['proposed_at'], 2010.0)
        self.assertEqual(first['p2']['expires_at'], 2040.0)
        self.assertEqual(first['p3']['proposed_at'], 2015.0)
        self.assertEqual(first['p3']['expires_at'], 2020.0)
        self.assertEqual(first['exp3']['status'], 'expired')
        self.assertEqual(
            [item['action'] for item in first['events']['items']],
            ['proposed', 'approved', 'rolled_back', 'proposed', 'denied',
             'proposed'])

        # Default constructor expiry is 24h; clock values must be finite
        # numeric (bool/string/None/nan/inf/exceptions rejected).
        default_store = PilotConfigChangeStore(
            ':memory:', now=FakeClock(0.0), id_generator=DeterministicIds())
        self.addCleanup(default_store.close)
        default_change = default_store.propose_change(
            TENANT_A, 'pilot.default_expiry', False, True,
            proposed_by=PROPOSER)
        self.assertEqual(default_change['proposed_at'], 0.0)
        self.assertEqual(default_change['expires_at'], 86400.0)
        random_store = PilotConfigChangeStore(
            ':memory:', now=FakeClock(0.0))
        self.addCleanup(random_store.close)
        random_change = random_store.propose_change(
            TENANT_B, 'pilot.random_id', False, True, proposed_by=PROPOSER)
        self.assertRegex(random_change['change_id'], r'^chg_[0-9a-f]{24}$')
        random_store.approve_change(
            TENANT_B, random_change['change_id'], approver=APPROVER)
        random_rollback = random_store.rollback_change(
            TENANT_B, random_change['change_id'],
            rolled_back_by=ROLLBACK_ACTOR)
        self.assertRegex(random_rollback['rollback_id'],
                         r'^rbl_[0-9a-f]{24}$')
        for bad_clock_value in (
                math.nan, math.inf, -math.inf, True, False, '1000', None, []):
            bad_clock = PilotConfigChangeStore(
                ':memory:', now=lambda value=bad_clock_value: value,
                id_generator=DeterministicIds())
            self.addCleanup(bad_clock.close)
            with self.assertRaises(ConfigChangeError) as exc:
                bad_clock.propose_change(
                    TENANT_A, 'pilot.bad_clock', False, True,
                    proposed_by=PROPOSER)
            self.assertEqual(str(exc.exception),
                             'Config change clock is invalid')
            self.assertEqual(bad_clock._db.execute(
                'SELECT COUNT(*) FROM pilot_config_change_requests'
            ).fetchone()[0], 0)
        def raising_clock():
            raise RuntimeError('clock failure ' + SECRET_MARKER)

        broken_clock = PilotConfigChangeStore(
            ':memory:', now=raising_clock, id_generator=DeterministicIds())
        self.addCleanup(broken_clock.close)
        with self.assertRaises(ConfigChangeError) as exc:
            broken_clock.propose_change(
                TENANT_A, 'pilot.broken_clock', False, True,
                proposed_by=PROPOSER)
        self.assertEqual(str(exc.exception), 'Config change clock is invalid')
        self.assertNotIn(SECRET_MARKER, str(exc.exception))

        # Invalid id generators fail fixed errors without secret echo or rows.
        bad_generators = (
            lambda prefix: 'bad',
            lambda prefix: prefix + 'A' * 24,
            lambda prefix: prefix + '0' * 23,
            lambda prefix: (_ for _ in ()).throw(
                RuntimeError('id failure ' + SECRET_MARKER)),
        )
        for generator in bad_generators:
            bad_ids = PilotConfigChangeStore(
                ':memory:', now=FakeClock(0.0), id_generator=generator)
            self.addCleanup(bad_ids.close)
            with self.assertRaises(ConfigChangeError) as exc:
                bad_ids.propose_change(
                    TENANT_A, 'pilot.bad_id', False, True,
                    proposed_by=PROPOSER)
            self.assertEqual(str(exc.exception),
                             'Config change id generator is invalid')
            self.assertNotIn(SECRET_MARKER, str(exc.exception))
            self.assertEqual(bad_ids.list_changes(TENANT_A)['count'], 0)

        class DuplicateChangeIds:
            def __call__(self, prefix):
                return 'chg_' + 'a' * 24

        dup_store = PilotConfigChangeStore(
            ':memory:', now=FakeClock(0.0),
            id_generator=DuplicateChangeIds())
        self.addCleanup(dup_store.close)
        dup_first = dup_store.propose_change(
            TENANT_A, 'pilot.dup_id', False, True, proposed_by=PROPOSER)
        self.assertEqual(dup_first['change_id'], 'chg_' + 'a' * 24)
        with self.assertRaises(ConfigChangeStorageError) as exc:
            dup_store.propose_change(
                TENANT_A, 'pilot.dup_id2', False, True, proposed_by=PROPOSER)
        self.assertEqual(str(exc.exception),
                         'Could not allocate config change id')
        self.assertEqual(dup_store.list_changes(TENANT_A)['count'], 1)
        self.assertEqual(dup_store.list_events(TENANT_A)['count'], 1)

        # Validation errors are fixed and do not echo inputs.
        store, clock, _path = self.make_store(default_expiry_seconds=60)
        cid = 'chg_' + '0' * 24
        bad_tenant = ' ' + SECRET_MARKER
        for call in (
                lambda: store.propose_change(
                    bad_tenant, 'pilot.k', False, True, proposed_by=PROPOSER),
                lambda: store.get_change(bad_tenant, cid),
                lambda: store.list_changes(bad_tenant),
                lambda: store.approve_change(
                    bad_tenant, cid, approver=APPROVER),
                lambda: store.deny_change(bad_tenant, cid, approver=APPROVER),
                lambda: store.rollback_change(
                    bad_tenant, cid, rolled_back_by=ROLLBACK_ACTOR),
                lambda: store.get_rollback(bad_tenant, 'rbl_' + '0' * 24),
                lambda: store.list_rollbacks(bad_tenant),
                lambda: store.list_events(bad_tenant)):
            with self.assertRaises(ConfigChangeValidationError) as exc:
                call()
            self.assertNotIn(SECRET_MARKER, str(exc.exception))
        for bad_tenant in (None, '', ' ten', 'ten ', 'x' * 201, 'ten\n', 42, []):
            with self.assertRaises(ConfigChangeValidationError):
                store.list_changes(bad_tenant)
        for bad_change_id in (
                None, '', 'chg_short', 'chg_' + 'G' * 24, 'x' * 28, 42, []):
            for call in (
                    lambda bad=bad_change_id: store.get_change(
                        TENANT_A, bad),
                    lambda bad=bad_change_id: store.approve_change(
                        TENANT_A, bad, approver=APPROVER),
                    lambda bad=bad_change_id: store.deny_change(
                        TENANT_A, bad, approver=APPROVER),
                    lambda bad=bad_change_id: store.rollback_change(
                        TENANT_A, bad, rolled_back_by=ROLLBACK_ACTOR)):
                with self.assertRaises(ConfigChangeValidationError):
                    call()
        for bad_rollback_id in (
                None, '', 'rbl_short', 'rbl_' + 'G' * 24, 'x' * 28, 42, []):
            with self.assertRaises(ConfigChangeValidationError):
                store.get_rollback(TENANT_A, bad_rollback_id)
        for bad_actor in (
                None, '', '   ', 'x' * 255, 'bad\n' + SECRET_MARKER, 42, []):
            for call in (
                    lambda bad=bad_actor: store.propose_change(
                        TENANT_A, 'pilot.k', False, True, proposed_by=bad),
                    lambda bad=bad_actor: store.approve_change(
                        TENANT_A, cid, approver=bad),
                    lambda bad=bad_actor: store.deny_change(
                        TENANT_A, cid, approver=bad),
                    lambda bad=bad_actor: store.rollback_change(
                        TENANT_A, cid, rolled_back_by=bad)):
                with self.assertRaises(ConfigChangeValidationError) as exc:
                    call()
                self.assertNotIn(SECRET_MARKER, str(exc.exception))
        for bad_key in ('', 'Upper', 'has space', 'x' * 129, None, 3, []):
            with self.assertRaises(ConfigChangeValidationError):
                store.propose_change(
                    TENANT_A, bad_key, False, True, proposed_by=PROPOSER)
            if bad_key is not None:
                with self.assertRaises(ConfigChangeValidationError):
                    store.list_changes(TENANT_A, config_key=bad_key)
        self.assertEqual(
            store.list_changes(TENANT_A, config_key=None)['count'], 0)
        with self.assertRaises(ConfigChangeSecretError):
            store.propose_change(
                TENANT_A, 'auth.secret_key', False, True,
                proposed_by=PROPOSER)
        for bad_status in ('bogus', '', 'APPROVED', 1, []):
            with self.assertRaises(ConfigChangeValidationError):
                store.list_changes(TENANT_A, status=bad_status)
        for bad_limit in (0, -1, 501, True, '1', None, 1.5):
            for call in (
                    lambda bad=bad_limit: store.list_changes(
                        TENANT_A, limit=bad),
                    lambda bad=bad_limit: store.list_rollbacks(
                        TENANT_A, limit=bad),
                    lambda bad=bad_limit: store.list_events(
                        TENANT_A, limit=bad)):
                with self.assertRaises(ConfigChangeValidationError):
                    call()
        for bad_offset in (-1, 100001, True, '0', None, 1.5):
            for call in (
                    lambda bad=bad_offset: store.list_changes(
                        TENANT_A, offset=bad),
                    lambda bad=bad_offset: store.list_rollbacks(
                        TENANT_A, offset=bad),
                    lambda bad=bad_offset: store.list_events(
                        TENANT_A, offset=bad)):
                with self.assertRaises(ConfigChangeValidationError):
                    call()

        # Missing/unknown valid ids are generic not-found; filters/pagination
        # work on own-tenant records only.
        self.assertIsNone(store.get_change(TENANT_A, cid))
        self.assertIsNone(store.get_rollback(TENANT_A, 'rbl_' + '0' * 24))
        with self.assertRaises(ConfigChangeNotFoundError):
            store.approve_change(TENANT_A, cid, approver=APPROVER)
        with self.assertRaises(ConfigChangeNotFoundError):
            store.deny_change(TENANT_A, cid, approver=APPROVER)
        with self.assertRaises(ConfigChangeNotFoundError):
            store.rollback_change(
                TENANT_A, cid, rolled_back_by=ROLLBACK_ACTOR)
        c1 = store.propose_change(
            TENANT_A, 'pilot.alpha', False, True, proposed_by=PROPOSER)
        store.approve_change(TENANT_A, c1['change_id'], approver=APPROVER)
        c2 = store.propose_change(
            TENANT_A, 'pilot.alpha', 1, 2, proposed_by=PROPOSER)
        store.deny_change(TENANT_A, c2['change_id'], approver=APPROVER)
        c3 = store.propose_change(
            TENANT_A, 'pilot.beta', False, True, proposed_by=PROPOSER)
        store.approve_change(TENANT_A, c3['change_id'], approver=APPROVER)
        store.rollback_change(
            TENANT_A, c3['change_id'], rolled_back_by=ROLLBACK_ACTOR)
        c4 = store.propose_change(
            TENANT_A, 'pilot.alpha', 2, 3, proposed_by=PROPOSER,
            expires_in_seconds=1)
        clock.advance(1)
        self.assertEqual(
            store.get_change(TENANT_A, c4['change_id'])['status'], 'expired')
        self.assertEqual(store.list_changes(
            TENANT_A, status='expired')['count'], 1)
        self.assertEqual(store.list_changes(
            TENANT_A, status='approved')['items'][0]['change_id'],
            c1['change_id'])
        alpha_items = store.list_changes(
            TENANT_A, config_key='pilot.alpha')['items']
        self.assertEqual(
            {item['change_id'] for item in alpha_items},
            {c1['change_id'], c2['change_id'], c4['change_id']})
        page = store.list_changes(TENANT_A, limit=2, offset=1)
        self.assertEqual((page['count'], len(page['items'])), (2, 2))
        self.assertEqual(
            store.list_changes(TENANT_MISSING, status='approved'),
            {'items': [], 'count': 0})
        self.assertEqual(
            store.list_rollbacks(TENANT_A, limit=1)['count'], 1)
        self.assertEqual(
            store.list_events(TENANT_A, limit=2, offset=1)['count'], 2)

    def test_concurrent_decisions_and_rollback_are_serialized(self):
        store = PilotConfigChangeStore(
            ':memory:', default_expiry_seconds=60,
            now=lambda: 5000.0, id_generator=DeterministicIds())
        self.addCleanup(store.close)
        change = store.propose_change(
            TENANT_A, 'pilot.concurrent', False, True,
            proposed_by=PROPOSER)

        def try_approve(actor):
            try:
                return ('ok', store.approve_change(
                    TENANT_A, change['change_id'], approver=actor)['status'])
            except ConfigChangeStateError as exc:
                return ('state', str(exc))

        actors = ('bob@example.invalid', 'carol@example.invalid',
                  'dave@example.invalid', 'erin@example.invalid')
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(try_approve, actors))
        self.assertEqual(sum(1 for kind, _ in results if kind == 'ok'), 1)
        self.assertEqual(sum(1 for kind, _ in results if kind == 'state'), 3)
        self.assertEqual(
            {message for kind, message in results if kind == 'state'},
            {'Config change request is not awaiting approval'})
        actions = self.actions_for(store, TENANT_A, change['change_id'])
        self.assertEqual(actions, ['proposed', 'approved'])
        self.assertEqual(
            store.get_change(TENANT_A, change['change_id'])['status'],
            'approved')

        def try_rollback(actor):
            return store.rollback_change(
                TENANT_A, change['change_id'], rolled_back_by=actor)

        with ThreadPoolExecutor(max_workers=4) as pool:
            rollbacks = list(pool.map(try_rollback, actors))
        self.assertEqual(len({item['rollback_id'] for item in rollbacks}), 1)
        self.assertEqual(len({item['rolled_back_by'] for item in rollbacks}), 1)
        self.assertEqual(len({item['rolled_back_at'] for item in rollbacks}), 1)
        self.assertEqual(len({item['restored_value'] for item in rollbacks}), 1)
        self.assertEqual(
            store.list_rollbacks(TENANT_A)['count'], 1)
        self.assertEqual(
            self.actions_for(store, TENANT_A, change['change_id']),
            ['proposed', 'approved', 'rolled_back'])
        self.assertEqual(
            store.get_change(TENANT_A, change['change_id'])['status'],
            'rolled_back')

        # Racing approve vs deny has exactly one winning decision/event.
        race = store.propose_change(
            TENANT_A, 'pilot.race', False, True, proposed_by=PROPOSER)
        tasks = [
            ('approve', 'bob@example.invalid'),
            ('deny', 'carol@example.invalid'),
            ('approve', 'dave@example.invalid'),
            ('deny', 'erin@example.invalid'),
        ]

        def decide(task):
            action, actor = task
            try:
                if action == 'approve':
                    record = store.approve_change(
                        TENANT_A, race['change_id'], approver=actor)
                else:
                    record = store.deny_change(
                        TENANT_A, race['change_id'], approver=actor)
                return ('ok', record['status'])
            except ConfigChangeStateError as exc:
                return ('state', str(exc))

        with ThreadPoolExecutor(max_workers=4) as pool:
            race_results = list(pool.map(decide, tasks))
        self.assertEqual(sum(1 for kind, _ in race_results if kind == 'ok'), 1)
        self.assertEqual(sum(1 for kind, _ in race_results if kind == 'state'), 3)
        winner = [status for kind, status in race_results if kind == 'ok'][0]
        self.assertIn(winner, ('approved', 'denied'))
        final = store.get_change(TENANT_A, race['change_id'])
        self.assertEqual(final['status'], winner)
        race_actions = self.actions_for(store, TENANT_A, race['change_id'])
        self.assertEqual(race_actions, ['proposed', winner])


if __name__ == '__main__':
    unittest.main()
