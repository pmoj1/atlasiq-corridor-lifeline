"""A324 deterministic synthetic tests for tenant-scoped support-access grants.

Temp SQLite ``auth.sqlite3`` files, injected deterministic clock/id generator
and synthetic tenant/operator identifiers only; no real credentials, secrets,
network, provider, deployment or email/webhook sending.
"""
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline import pilot_support_access
from corridor_lifeline.pilot_support_access import (
    EVENTS_TABLE,
    GRANTS_TABLE,
    GRANT_ID_PATTERN,
    MAX_GRANT_DURATION_SECONDS,
    SCOPES,
    STATUS_VALUES,
    SupportAccessDeniedError,
    SupportAccessError,
    SupportAccessNotFoundError,
    SupportAccessStateError,
    SupportAccessStorageError,
    SupportAccessStore,
    SupportAccessValidationError,
    scope_allows,
)
from corridor_lifeline.tenant_auth import TenantAuthStore

T0 = 1_800_000_000.0
GRANT_RE = re.compile(GRANT_ID_PATTERN)
SECRET_SENTINEL = 'SYNTHETIC-SUPPORT-SECRET-VALUE-9f2c'


class SupportAccessBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.auth_path = self.root / 'auth.sqlite3'
        self.auth = TenantAuthStore(self.auth_path, iterations=1000)
        self.addCleanup(self.auth.close)
        self.tenant_a = self.auth.create_tenant('A324 Synthetic Alpha')
        self.tenant_b = self.auth.create_tenant('A324 Synthetic Bravo')
        self.clock = [T0]
        self._sequence = 0

        def next_id():
            self._sequence += 1
            return 'sag_%024x' % self._sequence

        self.store = SupportAccessStore(
            self.root, now=lambda: self.clock[0], id_generator=next_id)
        self.addCleanup(self.store.close)

    def advance(self, seconds):
        self.clock[0] += seconds

    def request(self, tenant=None, *, scope='read_only', duration=3600,
                operator='support-op-1', requested_by='tenant-admin-requester'):
        return self.store.request_grant(
            tenant or self.tenant_a, operator_id=operator, scope=scope,
            requested_by=requested_by, duration_seconds=duration)

    def approve(self, grant_id, *, tenant=None, approver='tenant-admin-approver'):
        return self.store.approve_grant(
            tenant or self.tenant_a, grant_id, approver=approver)


class LifecycleAndScopeTests(SupportAccessBase):
    def test_request_shape_scope_matrix_and_no_secret_fields(self):
        grant = self.request(scope='read_only', duration=1800,
                             operator='support-op-read')
        self.assertRegex(grant['grant_id'], GRANT_RE)
        self.assertEqual(grant['grant_id'], 'sag_000000000000000000000001')
        self.assertEqual(grant['tenant_id'], self.tenant_a)
        self.assertEqual(grant['operator_id'], 'support-op-read')
        self.assertEqual(grant['scope'], 'read_only')
        self.assertEqual(grant['status'], 'requested')
        self.assertFalse(grant['is_active'])
        self.assertIsNone(grant['active_scope'])
        self.assertEqual(grant['requested_by'], 'tenant-admin-requester')
        self.assertEqual(grant['duration_seconds'], 1800)
        self.assertEqual(grant['requested_at'], T0)
        for field in ('approved_at', 'expires_at', 'denied_at', 'decided_by',
                      'revoked_at', 'revoked_by'):
            self.assertIsNone(grant[field], field)
        for forbidden in ('secret', 'password', 'token', 'cookie', 'credential',
                          'credential_hash', 'invite_token'):
            self.assertNotIn(forbidden, grant)
            self.assertNotIn(forbidden, json.dumps(grant))

        events = self.store.list_events(self.tenant_a)
        self.assertEqual(events['count'], 1)
        event = events['items'][0]
        self.assertEqual(event['action'], 'requested')
        self.assertEqual(event['actor'], 'tenant-admin-requester')
        self.assertEqual(event['at'], T0)
        self.assertEqual(event['detail'], {'scope': 'read_only', 'duration_seconds': 1800})

        self.assertTrue(scope_allows('read_only', 'read_only'))
        self.assertFalse(scope_allows('read_only', 'write'))
        self.assertTrue(scope_allows('write', 'read_only'))
        self.assertTrue(scope_allows('write', 'write'))
        for grant_scope, required in (
                ('admin', 'read_only'), ('read_only', 'admin'), (None, 'read_only'),
                ('read_only', None), (True, 'write')):
            with self.assertRaises(SupportAccessValidationError):
                scope_allows(grant_scope, required)

    def test_approve_active_expiry_boundary_and_require_active_grant(self):
        read_grant = self.request(scope='read_only', duration=1800)
        write_grant = self.request(scope='write', duration=1800,
                                   operator='support-op-write')
        self.advance(100)
        approved_read = self.approve(read_grant['grant_id'])
        approved_write = self.approve(write_grant['grant_id'])
        for record in (approved_read, approved_write):
            self.assertEqual(record['status'], 'active')
            self.assertTrue(record['is_active'])
            self.assertEqual(record['active_scope'], record['scope'])
            self.assertEqual(record['approved_at'], T0 + 100)
            self.assertEqual(record['expires_at'], T0 + 100 + 1800)
            self.assertEqual(record['decided_by'], 'tenant-admin-approver')
            self.assertEqual(record['requested_at'], T0)

        checked = self.store.require_active_grant(
            self.tenant_a, read_grant['grant_id'], required_scope='read_only',
            operator_id='support-op-1')
        self.assertEqual(checked['grant_id'], read_grant['grant_id'])
        with self.assertRaises(SupportAccessDeniedError) as caught:
            self.store.require_active_grant(
                self.tenant_a, read_grant['grant_id'], required_scope='write')
        self.assertEqual(str(caught.exception), 'Support access grant is not active')
        with self.assertRaises(SupportAccessDeniedError):
            self.store.require_active_grant(
                self.tenant_a, read_grant['grant_id'], required_scope='read_only',
                operator_id='support-op-other')
        with self.assertRaises(SupportAccessDeniedError):
            self.store.require_active_grant(
                self.tenant_b, read_grant['grant_id'], required_scope='read_only')
        self.assertEqual(
            self.store.require_active_grant(
                self.tenant_a, write_grant['grant_id'], required_scope='read_only',
                operator_id='support-op-write')['grant_id'],
            write_grant['grant_id'])
        self.assertEqual(
            self.store.require_active_grant(
                self.tenant_a, write_grant['grant_id'], required_scope='write',
                operator_id='support-op-write')['grant_id'],
            write_grant['grant_id'])
        with self.assertRaises(SupportAccessValidationError):
            self.store.require_active_grant(
                self.tenant_a, write_grant['grant_id'], required_scope='admin')

        # Active one millisecond before expiry, expired exactly at expires_at.
        self.clock[0] = T0 + 100 + 1800 - 0.001
        active = self.store.get_grant(self.tenant_a, read_grant['grant_id'])
        self.assertEqual(active['status'], 'active')
        self.assertTrue(active['is_active'])
        self.assertEqual(
            self.store.require_active_grant(
                self.tenant_a, read_grant['grant_id'], required_scope='read_only')['status'],
            'active')
        self.clock[0] = T0 + 100 + 1800
        expired = self.store.get_grant(self.tenant_a, read_grant['grant_id'])
        self.assertEqual(expired['status'], 'expired')
        self.assertFalse(expired['is_active'])
        self.assertIsNone(expired['active_scope'])
        with self.assertRaises(SupportAccessDeniedError) as expired_caught:
            self.store.require_active_grant(
                self.tenant_a, read_grant['grant_id'], required_scope='read_only')
        self.assertEqual(str(expired_caught.exception),
                         'Support access grant is not active')
        self.assertEqual(
            self.store.list_grants(self.tenant_a, status='expired')['count'], 2)

    def test_approve_deny_state_rules_self_approval_and_tenant_active(self):
        grant = self.request()
        with self.assertRaises(SupportAccessStateError) as caught:
            self.approve(grant['grant_id'],
                         approver='tenant-admin-requester')
        self.assertEqual(str(caught.exception),
                         'Support access grant must be approved by a different actor')
        self.assertEqual(
            self.store.get_grant(self.tenant_a, grant['grant_id'])['status'], 'requested')
        denied = self.store.deny_grant(
            self.tenant_a, grant['grant_id'], approver='tenant-admin-denier')
        self.assertEqual(denied['status'], 'denied')
        self.assertEqual(denied['denied_at'], T0)
        self.assertEqual(denied['decided_by'], 'tenant-admin-denier')
        self.assertFalse(denied['is_active'])
        with self.assertRaises(SupportAccessStateError):
            self.approve(grant['grant_id'])
        with self.assertRaises(SupportAccessStateError):
            self.store.deny_grant(self.tenant_a, grant['grant_id'], approver='other')
        with self.assertRaises(SupportAccessStateError):
            self.store.revoke_grant(self.tenant_a, grant['grant_id'], actor='other')
        with self.assertRaises(SupportAccessDeniedError):
            self.store.require_active_grant(
                self.tenant_a, grant['grant_id'], required_scope='read_only')

        approved = self.request()
        self.approve(approved['grant_id'])
        with self.assertRaises(SupportAccessStateError):
            self.approve(approved['grant_id'])
        with self.assertRaises(SupportAccessStateError):
            self.store.deny_grant(self.tenant_a, approved['grant_id'], approver='other')

        # Disabled tenant cannot request or approve, and state stays unchanged.
        disabled_tenant = self.auth.create_tenant('A324 Synthetic Disabled')
        with sqlite3.connect(self.auth_path) as db:
            db.execute(
                'CREATE TABLE IF NOT EXISTS tenant_access_state('
                'tenant_id TEXT PRIMARY KEY, status TEXT, updated_at REAL, disabled_at REAL)')
            db.execute(
                "INSERT INTO tenant_access_state VALUES(?, 'disabled', ?, ?)",
                (disabled_tenant, T0, T0))
            db.commit()
        with self.assertRaises(SupportAccessError) as disabled_caught:
            self.request(disabled_tenant)
        self.assertEqual(str(disabled_caught.exception), 'Tenant is not active')
        pending_tenant = self.auth.create_tenant('A324 Synthetic Pending')
        pending = self.request(pending_tenant)
        with sqlite3.connect(self.auth_path) as db:
            db.execute(
                "INSERT INTO tenant_access_state VALUES(?, 'disabled', ?, ?)",
                (pending_tenant, T0 + 1, T0 + 1))
            db.commit()
        with self.assertRaises(SupportAccessError) as approve_disabled:
            self.approve(pending['grant_id'], tenant=pending_tenant)
        self.assertEqual(str(approve_disabled.exception), 'Tenant is not active')
        self.assertEqual(
            self.store.get_grant(pending_tenant, pending['grant_id'])['status'],
            'requested')

    def test_revoke_requested_active_expired_idempotent_and_audit_chain(self):
        requested = self.request()
        revoked_requested = self.store.revoke_grant(
            self.tenant_a, requested['grant_id'], actor='tenant-admin-revoker')
        self.assertEqual(revoked_requested['status'], 'revoked')
        self.assertEqual(revoked_requested['revoked_at'], T0)
        self.assertEqual(revoked_requested['revoked_by'], 'tenant-admin-revoker')
        repeated = self.store.revoke_grant(
            self.tenant_a, requested['grant_id'], actor='different-actor')
        self.assertEqual(repeated, revoked_requested)
        self.assertEqual(self.store.list_events(self.tenant_a)['count'], 2)

        active = self.request(scope='write', duration=600,
                              operator='support-op-active')
        self.advance(10)
        self.approve(active['grant_id'])
        self.advance(5)
        revoked_active = self.store.revoke_grant(
            self.tenant_a, active['grant_id'], actor='tenant-admin-revoker')
        self.assertEqual(revoked_active['status'], 'revoked')
        self.assertEqual(revoked_active['revoked_at'], T0 + 15)
        with self.assertRaises(SupportAccessDeniedError):
            self.store.require_active_grant(
                self.tenant_a, active['grant_id'], required_scope='read_only')

        expired = self.request(duration=60)
        self.approve(expired['grant_id'])
        self.advance(60)
        self.assertEqual(
            self.store.get_grant(self.tenant_a, expired['grant_id'])['status'],
            'expired')
        revoked_expired = self.store.revoke_grant(
            self.tenant_a, expired['grant_id'], actor='tenant-admin-revoker')
        self.assertEqual(revoked_expired['status'], 'revoked')

        events = self.store.list_events(self.tenant_a)
        self.assertEqual([item['action'] for item in events['items']],
                         ['requested', 'revoked',
                          'requested', 'approved', 'revoked',
                          'requested', 'approved', 'revoked'])
        for item in events['items']:
            self.assertEqual(item['tenant_id'], self.tenant_a)
            self.assertNotIn('secret', json.dumps(item).lower())

        # Append-only trigger refuses direct update/delete of audit events.
        before = self.store.list_events(self.tenant_a)
        with sqlite3.connect(self.auth_path) as db:
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute("UPDATE " + EVENTS_TABLE + " SET actor='tamper'")
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute("DELETE FROM " + EVENTS_TABLE)
        self.assertEqual(self.store.list_events(self.tenant_a), before)

    def test_list_filters_pagination_ordering_and_events_window(self):
        first = self.request(scope='read_only', duration=60,
                             operator='op-1')
        self.advance(1)
        second = self.request(scope='write', duration=60,
                              operator='op-2')
        self.advance(1)
        self.approve(second['grant_id'])
        third = self.request(scope='read_only', duration=60,
                             operator='op-3')
        self.advance(1)
        self.store.deny_grant(self.tenant_a, third['grant_id'], approver='denier')
        all_grants = self.store.list_grants(self.tenant_a)
        self.assertEqual(all_grants['count'], 3)
        self.assertEqual([item['grant_id'] for item in all_grants['items']],
                         [third['grant_id'], second['grant_id'], first['grant_id']])
        self.assertEqual(
            [item['grant_id'] for item in self.store.list_grants(
                self.tenant_a, status='active')['items']],
            [second['grant_id']])
        self.assertEqual(
            [item['grant_id'] for item in self.store.list_grants(
                self.tenant_a, status='requested')['items']],
            [first['grant_id']])
        self.assertEqual(
            [item['grant_id'] for item in self.store.list_grants(
                self.tenant_a, scope='write')['items']],
            [second['grant_id']])
        page = self.store.list_grants(self.tenant_a, limit=1, offset=1)
        self.assertEqual(page['count'], 1)
        self.assertEqual(page['items'][0]['grant_id'], second['grant_id'])
        self.assertEqual(self.store.list_grants(self.tenant_a, offset=10)['count'], 0)
        events = self.store.list_events(self.tenant_a, limit=2, offset=1)
        self.assertEqual(events['count'], 2)
        self.assertEqual([item['action'] for item in events['items']],
                         ['requested', 'approved'])
        for bad in (
                {'status': 'unknown'}, {'scope': 'admin'}, {'limit': 0},
                {'limit': 501}, {'limit': True}, {'offset': -1},
                {'offset': 100001}, {'offset': False}):
            with self.assertRaises(SupportAccessValidationError):
                self.store.list_grants(self.tenant_a, **bad)
        for bad in ({'limit': 0}, {'limit': True}, {'limit': '1'}, {'offset': -1}):
            with self.assertRaises(SupportAccessValidationError):
                self.store.list_events(self.tenant_a, **bad)


class IsolationValidationAndDurabilityTests(SupportAccessBase):
    def test_tenant_isolation_reads_mutations_require_and_audit_events(self):
        grant_a = self.request(self.tenant_a, scope='write')
        approved_a = self.approve(grant_a['grant_id'])
        grant_b = self.request(self.tenant_b, scope='read_only',
                               operator='support-op-b')
        self.approve(grant_b['grant_id'], tenant=self.tenant_b,
                     approver='tenant-b-approver')

        self.assertIsNone(self.store.get_grant(self.tenant_b, grant_a['grant_id']))
        self.assertIsNone(self.store.get_grant(self.tenant_a, 'sag_' + 'f' * 24))
        self.assertEqual(self.store.list_grants(self.tenant_b)['items'],
                         [self.store.get_grant(self.tenant_b, grant_b['grant_id'])])
        self.assertEqual(self.store.list_events(self.tenant_b)['count'], 2)
        self.assertTrue(all(item['tenant_id'] == self.tenant_b
                            for item in self.store.list_events(self.tenant_b)['items']))

        missing = 'sag_' + 'e' * 24
        for operation in (
                lambda: self.store.approve_grant(
                    self.tenant_b, grant_a['grant_id'], approver='b-approver'),
                lambda: self.store.deny_grant(
                    self.tenant_b, grant_a['grant_id'], approver='b-approver'),
                lambda: self.store.revoke_grant(
                    self.tenant_b, grant_a['grant_id'], actor='b-revoker'),
                lambda: self.store.approve_grant(
                    self.tenant_b, missing, approver='b-approver'),
                lambda: self.store.deny_grant(
                    self.tenant_b, missing, approver='b-approver'),
                lambda: self.store.revoke_grant(
                    self.tenant_b, missing, actor='b-revoker')):
            with self.assertRaises(SupportAccessNotFoundError) as caught:
                operation()
            self.assertEqual(str(caught.exception),
                             'Support access grant not found')
            self.assertNotIn(grant_a['grant_id'], str(caught.exception))
            self.assertNotIn(grant_a['operator_id'], str(caught.exception))
            self.assertNotIn(self.tenant_a, str(caught.exception))

        for operation in (
                lambda: self.store.require_active_grant(
                    self.tenant_b, grant_a['grant_id'], required_scope='read_only'),
                lambda: self.store.require_active_grant(
                    self.tenant_b, missing, required_scope='read_only'),
                lambda: self.store.require_active_grant(
                    self.tenant_b, grant_a['grant_id'], required_scope='write',
                    operator_id=grant_a['operator_id'])):
            with self.assertRaises(SupportAccessDeniedError) as caught:
                operation()
            self.assertEqual(str(caught.exception),
                             'Support access grant is not active')
            self.assertNotIn(grant_a['grant_id'], str(caught.exception))
        self.assertEqual(
            self.store.get_grant(self.tenant_a, grant_a['grant_id'])['status'],
            'active')
        self.assertEqual(self.store.get_grant(self.tenant_a, grant_a['grant_id']),
                         approved_a)
        self.assertEqual(self.store.list_events(self.tenant_a)['count'], 2)
        self.assertTrue(all(item['tenant_id'] == self.tenant_a
                            for item in self.store.list_events(self.tenant_a)['items']))
        self.assertEqual(self.store.list_grants(self.tenant_b, status='active')['count'],
                         1)

    def test_validation_clear_errors_and_no_secret_values_echoed_or_stored(self):
        bad_requests = [
            {'tenant_id': None},
            {'tenant_id': 'bad tenant SECRET'},
            {'tenant_id': 'x' * 201},
            {'operator_id': ''},
            {'operator_id': 123},
            {'operator_id': 'bad\tSECRET'},
            {'requested_by': ''},
            {'requested_by': 'bad\nSECRET'},
            {'scope': 'admin'},
            {'scope': True},
            {'duration_seconds': 0},
            {'duration_seconds': -5},
            {'duration_seconds': True},
            {'duration_seconds': 1.5},
            {'duration_seconds': '60'},
            {'duration_seconds': MAX_GRANT_DURATION_SECONDS + 1},
        ]
        for kwargs in bad_requests:
            arguments = {'tenant_id': self.tenant_a, 'operator_id': 'support-op-1',
                         'scope': 'read_only', 'requested_by': 'req',
                         'duration_seconds': 60}
            arguments.update(kwargs)
            with self.assertRaises(SupportAccessValidationError) as caught:
                self.store.request_grant(
                    arguments.pop('tenant_id'), **arguments)
            self.assertNotIn('SECRET', str(caught.exception))
            self.assertNotIn('123', str(caught.exception))
        unknown_tenant = 'ten_synthetic_missing'
        with self.assertRaises(SupportAccessError) as caught:
            self.request(unknown_tenant)
        self.assertEqual(str(caught.exception), 'Tenant not found')
        self.assertNotIn(unknown_tenant, str(caught.exception))

        grant = self.request()
        valid_id = grant['grant_id']
        for bad_id in ('bad', 'SAG_' + '0' * 24, 'sag_' + 'g' * 24,
                       'sag_' + '0' * 23, SECRET_SENTINEL):
            with self.assertRaises(SupportAccessValidationError) as caught:
                self.store.get_grant(self.tenant_a, bad_id)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
            with self.assertRaises(SupportAccessValidationError):
                self.store.approve_grant(self.tenant_a, bad_id, approver='approver')
            with self.assertRaises(SupportAccessValidationError):
                self.store.deny_grant(self.tenant_a, bad_id, approver='approver')
            with self.assertRaises(SupportAccessValidationError):
                self.store.revoke_grant(self.tenant_a, bad_id, actor='revoker')
            with self.assertRaises(SupportAccessValidationError):
                self.store.require_active_grant(
                    self.tenant_a, bad_id, required_scope='read_only')
        for bad_actor in ('', '   ', 123, 'bad\nactor-SECRET'):
            with self.assertRaises(SupportAccessValidationError) as caught:
                self.store.approve_grant(self.tenant_a, valid_id, approver=bad_actor)
            self.assertNotIn('SECRET', str(caught.exception))
            with self.assertRaises(SupportAccessValidationError):
                self.store.deny_grant(self.tenant_a, valid_id, approver=bad_actor)
            with self.assertRaises(SupportAccessValidationError):
                self.store.revoke_grant(self.tenant_a, valid_id, actor=bad_actor)
        with self.assertRaises(SupportAccessValidationError):
            self.store.require_active_grant(
                self.tenant_a, valid_id, required_scope='read_only',
                operator_id='bad\nSECRET')

        # Unexpected secret kwarg is rejected by the API and never persisted.
        with self.assertRaises(TypeError):
            self.store.request_grant(
                self.tenant_a, operator_id='support-op-1', scope='read_only',
                requested_by='req', duration_seconds=60, secret=SECRET_SENTINEL)
        with sqlite3.connect(self.auth_path) as db:
            grant_columns = {row[1] for row in db.execute(
                "PRAGMA table_info(" + GRANTS_TABLE + ")")}
            event_columns = {row[1] for row in db.execute(
                "PRAGMA table_info(" + EVENTS_TABLE + ")")}
            grant_rows = db.execute("SELECT * FROM " + GRANTS_TABLE).fetchall()
            event_rows = db.execute("SELECT * FROM " + EVENTS_TABLE).fetchall()
        for forbidden in ('secret', 'password', 'token', 'cookie', 'credential'):
            self.assertFalse(any(forbidden in col.lower() for col in grant_columns))
            self.assertFalse(any(forbidden in col.lower() for col in event_columns))
        raw = (json.dumps(grant_rows) + json.dumps(event_rows)).lower()
        self.assertNotIn(SECRET_SENTINEL.lower(), raw)
        self.assertNotIn('password', raw)
        self.assertNotIn('token', raw)

    def test_bad_clock_bad_id_generator_closed_store_and_persistence_reopen(self):
        # Bad clocks fail closed without creating grants/events.
        bad_clock_store = SupportAccessStore(self.root, now=lambda: None)
        self.addCleanup(bad_clock_store.close)
        with self.assertRaises(SupportAccessError) as caught:
            bad_clock_store.request_grant(
                self.tenant_a, operator_id='support-op-1', scope='read_only',
                requested_by='req', duration_seconds=60)
        self.assertEqual(str(caught.exception), 'Support access clock is invalid')
        self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.store.list_grants(self.tenant_a)['count'], 0)
        self.assertEqual(self.store.list_events(self.tenant_a)['count'], 0)
        raising_clock = SupportAccessStore(
            self.root, now=lambda: (_ for _ in ()).throw(
                RuntimeError(SECRET_SENTINEL)))
        self.addCleanup(raising_clock.close)
        with self.assertRaises(SupportAccessError) as caught:
            raising_clock.list_grants(self.tenant_a)
        self.assertEqual(str(caught.exception), 'Support access clock is invalid')
        self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_now in (True, '0', float('inf'), float('nan')):
            bad_store = SupportAccessStore(self.root, now=lambda value=bad_now: value)
            self.addCleanup(bad_store.close)
            with self.assertRaises(SupportAccessError):
                bad_store.list_grants(self.tenant_a)

        with self.assertRaises(ValueError):
            SupportAccessStore(self.root, now='not-callable')
        with self.assertRaises(ValueError):
            SupportAccessStore(self.root, id_generator='not-callable')

        invalid_gen = SupportAccessStore(
            self.root, now=lambda: self.clock[0], id_generator=lambda: SECRET_SENTINEL)
        self.addCleanup(invalid_gen.close)
        with self.assertRaises(SupportAccessError) as caught:
            invalid_gen.request_grant(
                self.tenant_a, operator_id='op', scope='read_only',
                requested_by='req', duration_seconds=60)
        self.assertEqual(str(caught.exception),
                         'Support access grant id generator is invalid')
        self.assertNotIn(SECRET_SENTINEL, str(caught.exception))

        duplicate = SupportAccessStore(
            self.root, now=lambda: self.clock[0],
            id_generator=lambda: 'sag_' + 'a' * 24)
        self.addCleanup(duplicate.close)
        first = duplicate.request_grant(
            self.tenant_a, operator_id='op', scope='read_only',
            requested_by='req', duration_seconds=60)
        self.assertEqual(first['status'], 'requested')
        with self.assertRaises(SupportAccessStorageError) as caught:
            duplicate.request_grant(
                self.tenant_a, operator_id='op', scope='read_only',
                requested_by='req', duration_seconds=60)
        self.assertEqual(str(caught.exception),
                         'Could not allocate support access grant id')
        self.assertEqual(duplicate.list_grants(self.tenant_a)['count'], 1)
        self.assertEqual(duplicate.list_events(self.tenant_a)['count'], 1)

        # Closed store refuses all operations safely.
        closed = SupportAccessStore(self.root, now=lambda: self.clock[0])
        closed.close()
        for operation in (
                lambda: closed.list_grants(self.tenant_a),
                lambda: closed.list_events(self.tenant_a),
                lambda: closed.get_grant(self.tenant_a, first['grant_id']),
                lambda: closed.request_grant(
                    self.tenant_a, operator_id='op', scope='read_only',
                    requested_by='req', duration_seconds=60)):
            with self.assertRaises(SupportAccessStorageError) as caught:
                operation()
            self.assertEqual(str(caught.exception), 'Support access storage unavailable')

        # Persistence across reopen + private permissions + tenant_auth intact.
        self.assertEqual(stat.S_IMODE(os.stat(self.root).st_mode) & 0o077, 0)
        self.assertEqual(stat.S_IMODE(os.stat(self.auth_path).st_mode) & 0o077, 0)
        created = self.request(scope='write', duration=120,
                               operator='support-op-persist')
        self.approve(created['grant_id'])
        self.store.close()
        self.clock[0] += 120
        reopened = SupportAccessStore(
            self.root, now=lambda: self.clock[0],
            id_generator=lambda: 'sag_' + 'b' * 24)
        self.addCleanup(reopened.close)
        persisted = reopened.get_grant(self.tenant_a, created['grant_id'])
        self.assertEqual(persisted['status'], 'expired')
        self.assertEqual(reopened.list_events(self.tenant_a)['count'], 3)
        self.assertEqual(reopened.get_grant(self.tenant_a, first['grant_id']),
                         first)
        fresh = reopened.request_grant(
            self.tenant_a, operator_id='op', scope='read_only',
            requested_by='req', duration_seconds=60)
        self.assertEqual(fresh['grant_id'], 'sag_' + 'b' * 24)
        self.assertEqual({p.name for p in self.root.iterdir()}, {'auth.sqlite3'})
        auth_check = TenantAuthStore(self.auth_path, iterations=1000)
        try:
            self.assertEqual(auth_check.create_user(
                self.tenant_a, 'synthetic.support@example.invalid',
                'synthetic-support-password-1').split('_')[0], 'usr')
        finally:
            auth_check.close()


if __name__ == '__main__':
    unittest.main()
