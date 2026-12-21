"""Synthetic tests for tenant/site delivery confirmation backend (A347).

Temp private SQLite files/in-memory databases and injected deterministic clocks
only; no real tenant data, secrets, network, email, provider, deployment or
supplier calls. Proves:
- expected delivery scheduling validation (tenant/site ids, timezone-aware
  ordered scheduled windows, positive expected litres, nonnegative tolerance,
  bounded secret-free actor/delivery id, optional generated public id),
  duplicate/id conflicts, cross-tenant independence, deterministic listing
  order/filters/clamped pagination and append-only fixed audit rows/triggers;
- explicit confirmation with confirmed litres, signed variance rounded to six
  decimals, variance flag only beyond absolute tolerance (exact tolerance and
  floating boundary within tolerance), idempotent replay with same payload/key
  returning unchanged record/no audit/no moved confirmed timestamp, differing
  payload or key conflicts/state errors with no mutation, non-null idempotency
  key reuse refusal across deliveries, missing/foreign generic errors and
  secret-free validation;
- read-only injected-clock/explicit-`at` timing detection across pending
  scheduled/awaiting_confirmation/missed and confirmed early/on_time/late states
  with inclusive window boundaries, no audit writes/state mutation from reads,
  status/site filters and late-vs-missed flag semantics;
- strict tenant A/B isolation, persistence over reopen including audit
  triggers, `:memory:`/context-manager/closed-store storage errors, explicit
  aware datetime/ISO/epoch `at` normalization even with a raising clock,
  invalid/raising clocks, private file/directory permissions, secret marker
  absence, allowlist exports and pure stdlib/SQLite AST import guard with no
  external/send/email hooks.
"""
import ast
from datetime import datetime, timezone
import math
import os
from pathlib import Path
import re
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline import pilot_delivery_confirmations as delivery_conf
from corridor_lifeline.pilot_delivery_confirmations import (
    DEFAULT_AUDIT_LIMIT,
    DEFAULT_LIST_LIMIT,
    DELIVERY_STATUSES,
    MAX_ACTOR_LENGTH,
    MAX_AUDIT_LIMIT,
    MAX_AUDIT_OFFSET,
    MAX_CONFIRMATION_KEY_LENGTH,
    MAX_DELIVERY_ID_LENGTH,
    MAX_LIST_LIMIT,
    MAX_LIST_OFFSET,
    MAX_LITRES,
    MAX_SITE_ID_LENGTH,
    MAX_TENANT_ID_LENGTH,
    TIMING_STATES,
    DeliveryConflict,
    DeliveryConfirmationError,
    DeliveryNotFound,
    DeliveryStateError,
    DeliveryStorageError,
    DeliveryValidationError,
    PilotDeliveryConfirmationStore,
)

T0 = 1_800_000_000.0
UTC = timezone.utc
DELIVERY_FIELDS = {
    'delivery_id', 'tenant_id', 'site_id', 'scheduled_window_start',
    'scheduled_window_end', 'expected_litres', 'tolerance_litres', 'status',
    'confirmed_litres', 'confirmed_at', 'confirmed_by', 'confirmation_key',
    'variance_litres', 'variance_flag', 'timing_state', 'late_flag',
    'missed_flag', 'created_at', 'created_by',
}
AUDIT_FIELDS = {
    'id', 'at', 'tenant_id', 'delivery_id', 'site_id', 'actor', 'action',
    'scheduled_window_start', 'scheduled_window_end', 'expected_litres',
    'tolerance_litres', 'confirmed_litres', 'confirmed_at',
    'confirmation_key', 'variance_litres', 'variance_flag', 'timing_state',
}


def _iso(epoch):
    return datetime.fromtimestamp(epoch, UTC).isoformat(timespec='microseconds')


def _dt(epoch):
    return datetime.fromtimestamp(epoch, UTC)


def _conv(value):
    if type(value) in (int, float) and math.isfinite(value):
        return _dt(value)
    return value


class PilotDeliveryConfirmationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.store_path = self.root / 'pilot.sqlite3'
        self.clock = [T0]
        self.store = PilotDeliveryConfirmationStore(
            self.store_path, now=lambda: self.clock[0])
        self.addCleanup(self.store.close)

    def _schedule(self, tenant_id='ten_a', delivery_id='del-1', *, site_id='site-a',
                  window_start=T0 + 3600, window_end=T0 + 7200,
                  expected_litres=120000, tolerance_litres=500,
                  actor='planner@example.invalid', at=None):
        return self.store.schedule_delivery(
            tenant_id, site_id=site_id,
            scheduled_window_start=_conv(window_start),
            scheduled_window_end=_conv(window_end),
            expected_litres=expected_litres, tolerance_litres=tolerance_litres,
            delivery_id=delivery_id, actor=actor, at=_conv(at))

    def _confirm(self, tenant_id='ten_a', delivery_id='del-1', *,
                 confirmed_litres, actor='confirmer@example.invalid', at=None,
                 idempotency_key=None):
        return self.store.confirm_delivery(
            tenant_id, delivery_id, confirmed_litres=confirmed_litres,
            actor=actor, at=_conv(at), idempotency_key=idempotency_key)

    def test_schedule_validation_generated_ids_listing_audit_and_isolation(self):
        scheduled = self._schedule(actor='planner@example.invalid')
        self.assertEqual(scheduled['delivery'], {
            'delivery_id': 'del-1',
            'tenant_id': 'ten_a',
            'site_id': 'site-a',
            'scheduled_window_start': _iso(T0 + 3600),
            'scheduled_window_end': _iso(T0 + 7200),
            'expected_litres': 120000.0,
            'tolerance_litres': 500.0,
            'status': 'pending',
            'confirmed_litres': None,
            'confirmed_at': None,
            'confirmed_by': None,
            'confirmation_key': None,
            'variance_litres': None,
            'variance_flag': None,
            'timing_state': 'scheduled',
            'late_flag': False,
            'missed_flag': False,
            'created_at': _iso(T0),
            'created_by': 'planner@example.invalid',
        })
        self.assertEqual(set(scheduled['delivery']), DELIVERY_FIELDS)
        self.assertEqual(scheduled['audit'], {
            'id': 1,
            'at': _iso(T0),
            'tenant_id': 'ten_a',
            'delivery_id': 'del-1',
            'site_id': 'site-a',
            'actor': 'planner@example.invalid',
            'action': 'expected_delivery_scheduled',
            'scheduled_window_start': _iso(T0 + 3600),
            'scheduled_window_end': _iso(T0 + 7200),
            'expected_litres': 120000.0,
            'tolerance_litres': 500.0,
            'confirmed_litres': None,
            'confirmed_at': None,
            'confirmation_key': None,
            'variance_litres': None,
            'variance_flag': None,
            'timing_state': 'scheduled',
        })
        self.assertEqual(set(scheduled['audit']), AUDIT_FIELDS)

        # Generated public ids, default clock/actor system, tolerance None->0.
        self.clock[0] = T0 + 30
        gen_one = self._schedule(
            'ten_gen', None, window_start=T0 + 100, window_end=T0 + 200,
            expected_litres=100, tolerance_litres=None, actor=None)
        gen_two = self._schedule(
            'ten_gen', None, window_start=T0 + 300, window_end=T0 + 400,
            expected_litres=200, tolerance_litres=0)
        for generated in (gen_one, gen_two):
            delivery_id = generated['delivery']['delivery_id']
            self.assertRegex(delivery_id, r'^dlv_[0-9a-f]{16}$')
            self.assertEqual(len(delivery_id), 20)
        self.assertNotEqual(gen_one['delivery']['delivery_id'],
                            gen_two['delivery']['delivery_id'])
        self.assertEqual(gen_one['delivery']['created_at'], _iso(T0 + 30))
        self.assertEqual(gen_one['delivery']['created_by'], 'system')
        self.assertEqual(gen_one['delivery']['tolerance_litres'], 0.0)
        self.assertEqual(gen_one['audit']['actor'], 'system')

        # Listing order scheduled_window_start DESC, delivery_id ASC.
        self.clock[0] = T0 + 20
        placed_c = self._schedule(
            'ten_a', 'del-c', site_id='site-a', window_start=T0 + 10800,
            window_end=T0 + 14400, expected_litres=50000,
            tolerance_litres=0, actor=None)
        placed_b = self._schedule(
            'ten_a', 'del-b', site_id='site-b', window_start=T0 + 10800,
            window_end=T0 + 14400, expected_litres=60000,
            tolerance_litres=100, actor='planner-b@example.invalid')
        self.assertEqual(placed_c['delivery']['created_by'], 'system')
        self.assertEqual(placed_c['delivery']['tolerance_litres'], 0.0)
        self.assertEqual(placed_b['delivery']['created_at'], _iso(T0 + 20))
        listed_a = self.store.list_deliveries('ten_a')
        self.assertEqual([row['delivery_id'] for row in listed_a],
                         ['del-b', 'del-c', 'del-1'])
        self.assertTrue(all(set(row) == DELIVERY_FIELDS for row in listed_a))
        self.assertTrue(all(row['timing_state'] == 'scheduled'
                            and row['status'] == 'pending'
                            and row['tenant_id'] == 'ten_a'
                            for row in listed_a))
        self.assertEqual(
            [row['delivery_id'] for row in self.store.list_deliveries(
                'ten_a', site_id='site-a')], ['del-c', 'del-1'])
        self.assertEqual(
            [row['delivery_id'] for row in self.store.list_deliveries(
                'ten_a', site_id='site-b')], ['del-b'])
        self.assertEqual(
            len(self.store.list_deliveries('ten_a', status='pending')), 3)
        self.assertEqual(
            self.store.list_deliveries('ten_a', status='confirmed'), [])
        self.assertEqual(
            [row['delivery_id'] for row in self.store.list_deliveries(
                'ten_a', limit=1, offset=1)], ['del-c'])
        self.assertEqual(
            [row['delivery_id'] for row in self.store.list_deliveries(
                'ten_a', limit=0)], ['del-b'])
        self.assertEqual(
            self.store.list_deliveries('ten_a', offset=10**9), [])
        self.assertEqual(
            [row['delivery_id'] for row in self.store.list_deliveries(
                'ten_a', limit=10000, offset=-5)], ['del-b', 'del-c', 'del-1'])
        self.assertEqual(
            self.store.get_delivery('ten_a', 'del-1'),
            scheduled['delivery'])
        self.assertIsNone(self.store.get_delivery('ten_a', 'missing'))
        self.assertIsNone(self.store.get_delivery('ten_c', 'del-1'))
        self.assertEqual(self.store.list_deliveries('ten_other'), [])
        self.assertEqual(self.store.list_audit('ten_other'), [])

        # Duplicate own-tenant id conflicts without writes; other tenant may
        # reuse the same delivery id/site independently.
        ten_a_audit_before = self.store.list_audit('ten_a')
        self.assertEqual(len(ten_a_audit_before), 3)
        with self.assertRaises(DeliveryConflict) as caught:
            self._schedule('ten_a', 'del-1')
        self.assertEqual(str(caught.exception), 'Delivery already exists')
        self.assertEqual(self.store.list_audit('ten_a'), ten_a_audit_before)
        self.assertEqual(len(self.store.list_deliveries('ten_a')), 3)
        placed_other = self._schedule(
            'ten_b', 'del-1', site_id='site-a', window_start=T0 + 3600,
            window_end=T0 + 7200, expected_litres=90000,
            tolerance_litres=0, actor='other-planner@example.invalid',
            at=T0 + 15)
        self.assertEqual(placed_other['delivery']['tenant_id'], 'ten_b')
        self.assertEqual(placed_other['delivery']['expected_litres'], 90000.0)
        self.assertEqual(
            [row['tenant_id'] for row in self.store.list_audit('ten_b')],
            ['ten_b'])
        self.assertEqual(self.store.list_audit('ten_a'), ten_a_audit_before)
        self.assertEqual(
            [row['delivery_id'] for row in self.store.list_deliveries('ten_b')],
            ['del-1'])

        # Audit history newest first, fixed fields, filter/pagination, tenants.
        self.assertEqual(
            [row['delivery_id'] for row in ten_a_audit_before],
            ['del-b', 'del-c', 'del-1'])
        self.assertTrue(all(row['action'] == 'expected_delivery_scheduled'
                            and row['tenant_id'] == 'ten_a'
                            and row['confirmed_litres'] is None
                            and row['confirmed_at'] is None
                            and row['confirmation_key'] is None
                            and row['variance_litres'] is None
                            and row['variance_flag'] is None
                            for row in ten_a_audit_before))
        self.assertTrue(all(set(row) == AUDIT_FIELDS
                            for row in ten_a_audit_before))
        self.assertEqual(
            [row['delivery_id'] for row in self.store.list_audit(
                'ten_a', delivery_id='del-1')], ['del-1'])
        self.assertEqual(
            [row['delivery_id'] for row in self.store.list_audit(
                'ten_a', limit=2, offset=1)], ['del-c', 'del-1'])
        self.assertEqual(
            self.store.list_audit('ten_a', limit='bad', offset='bad'),
            ten_a_audit_before)
        self.assertEqual(
            self.store.list_audit('ten_a', delivery_id='absent'), [])

        # Append-only audit triggers reject direct UPDATE/DELETE.
        connection = sqlite3.connect(self.store_path)
        try:
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    'UPDATE pilot_delivery_confirmation_audit SET actor=? '
                    'WHERE id=1', ('tampered',))
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    'DELETE FROM pilot_delivery_confirmation_audit WHERE id=1')
            self.assertEqual(
                connection.execute(
                    'SELECT actor FROM pilot_delivery_confirmation_audit '
                    'WHERE id=1').fetchone()[0], 'planner@example.invalid')
        finally:
            connection.close()

        # Validation/secret-like rejection: fixed errors, no writes/raw leak.
        secret_marker = 'SYNTHETIC-A347-SCHEDULE-SECRET-MARKER-7d2a'
        bad_schedule_kwargs = [
            {'site_id': None}, {'site_id': ''}, {'site_id': '   '},
            {'site_id': 'x' * 129}, {'site_id': '=site'},
            {'site_id': '+site'}, {'site_id': "'site"},
            {'site_id': 'bad\nsite'}, {'site_id': 'bad\x7fsite'},
            {'site_id': 12}, {'site_id': f'password={secret_marker}'},
            {'window_start': None}, {'window_start': ''},
            {'window_start': 'bad-time'},
            {'window_start': '2026-01-01T00:00:00'},
            {'window_start': datetime(2026, 1, 1)},
            {'window_start': True}, {'window_start': float('nan')},
            {'window_start': float('inf')}, {'window_start': object()},
            {'window_end': None}, {'window_end': 'bad-time'},
            {'window_end': '2026-01-01T00:00:00'},
            {'window_end': datetime(2026, 1, 1)},
            {'window_end': False}, {'window_end': float('nan')},
            {'window_end': object()},
            {'window_start': T0 + 7200, 'window_end': T0 + 3600},
            {'expected_litres': None}, {'expected_litres': '100'},
            {'expected_litres': True}, {'expected_litres': 0},
            {'expected_litres': -1}, {'expected_litres': float('nan')},
            {'expected_litres': float('inf')},
            {'expected_litres': MAX_LITRES + 1},
            {'expected_litres': 10**500},
            {'tolerance_litres': -1}, {'tolerance_litres': 'x'},
            {'tolerance_litres': True}, {'tolerance_litres': float('nan')},
            {'tolerance_litres': float('inf')},
            {'tolerance_litres': MAX_LITRES + 1},
            {'actor': ''}, {'actor': '   '}, {'actor': 'x' * 255},
            {'actor': 'bad\nactor'}, {'actor': 'bad\x7factor'},
            {'actor': 12}, {'actor': f'token={secret_marker}'},
            {'actor': f'password={secret_marker}'},
            {'actor': f'Bearer {secret_marker}'},
            {'actor': f'api_key={secret_marker}'},
            {'actor': f'atlasiq_pilot_session={secret_marker}'},
            {'delivery_id': ''}, {'delivery_id': '.bad'},
            {'delivery_id': 'bad id'}, {'delivery_id': 'x' * 129},
            {'delivery_id': 12}, {'delivery_id': f'password={secret_marker}'},
            {'at': datetime(2026, 1, 1)},
            {'at': '2026-01-01T00:00:00'}, {'at': 'bad-time'},
            {'at': True}, {'at': float('nan')}, {'at': float('inf')},
            {'at': object()},
        ]
        for bad_kwargs in bad_schedule_kwargs:
            with self.subTest(bad_kwargs=str(bad_kwargs)[:90]):
                call_kwargs = {'tenant_id': 'ten_bad', 'delivery_id': 'valid-del'}
                call_kwargs.update(bad_kwargs)
                with self.assertRaises(DeliveryValidationError) as caught:
                    self._schedule(**call_kwargs)
                self.assertNotIn(secret_marker, str(caught.exception))
        for bad_tenant in ('', None, ' ten', 'ten ', 'bad id', 'bad\nid',
                           'bad\tid', 'x' * 201, 12,
                           f'token={secret_marker}'):
            with self.assertRaises(DeliveryValidationError) as caught:
                self._schedule(tenant_id=bad_tenant)
            self.assertNotIn(secret_marker, str(caught.exception))
        for bad_tenant, bad_status in ((None, None), ('ten_a', 'done'),
                                       ('ten_a', 'pending ')):
            with self.assertRaises(DeliveryValidationError):
                self.store.list_deliveries(
                    bad_tenant, status=bad_status)
        with self.assertRaises(DeliveryValidationError) as caught:
            self.store.list_deliveries('ten_a', status='done')
        self.assertEqual(str(caught.exception),
                         'status must be one of: pending, confirmed')
        for bad_site in ('', 'bad\nsite', 12, f'password={secret_marker}'):
            with self.assertRaises(DeliveryValidationError) as caught:
                self.store.list_deliveries('ten_a', site_id=bad_site)
            self.assertNotIn(secret_marker, str(caught.exception))
        for bad_tenant in ('', None, 'bad id', 'x' * 201, 12):
            with self.assertRaises(DeliveryValidationError):
                self.store.list_deliveries(bad_tenant)
            with self.assertRaises(DeliveryValidationError):
                self.store.list_audit(bad_tenant)
            with self.assertRaises(DeliveryValidationError):
                self.store.get_delivery(bad_tenant, 'del-1')
        for bad_delivery_id in ('', '.bad', 'bad id', 'x' * 129, 12):
            with self.assertRaises(DeliveryValidationError):
                self.store.get_delivery('ten_a', bad_delivery_id)
            with self.assertRaises(DeliveryValidationError):
                self.store.list_audit('ten_a', delivery_id=bad_delivery_id)
        with self.assertRaises(DeliveryValidationError):
            self.store.get_delivery('ten_a', None)
        self.assertEqual(self.store.list_deliveries('ten_bad'), [])
        self.assertEqual(self.store.list_audit('ten_bad'), [])
        self.assertIsNone(self.store.get_delivery('ten_bad', 'valid-del'))
        self.assertNotIn(secret_marker.encode('utf-8'),
                         self.store_path.read_bytes())

    def test_confirm_variance_tolerance_idempotency_conflicts_and_audit(self):
        self.clock[0] = T0
        expected_specs = [
            ('d-exact', 120000, 500),
            ('d-short', 80000, 100),
            ('d-over', 50000, 1000),
            ('d-bound-high', 60000, 500),
            ('d-bound-low', 60000, 500),
            ('d-float', 120000.1, 0.1),
            ('d-dup-key', 10000, 0),
            ('d-val', 10000, 0),
        ]
        for delivery_id, expected_litres, tolerance in expected_specs:
            self._schedule(
                'ten_a', delivery_id, expected_litres=expected_litres,
                tolerance_litres=tolerance)

        confirmed = self._confirm(
            'ten_a', 'd-exact', confirmed_litres=120000,
            actor='confirmer@example.invalid', at=T0 + 5000,
            idempotency_key='conf-key-1')
        self.assertEqual(confirmed['delivery'], {
            'delivery_id': 'd-exact',
            'tenant_id': 'ten_a',
            'site_id': 'site-a',
            'scheduled_window_start': _iso(T0 + 3600),
            'scheduled_window_end': _iso(T0 + 7200),
            'expected_litres': 120000.0,
            'tolerance_litres': 500.0,
            'status': 'confirmed',
            'confirmed_litres': 120000.0,
            'confirmed_at': _iso(T0 + 5000),
            'confirmed_by': 'confirmer@example.invalid',
            'confirmation_key': 'conf-key-1',
            'variance_litres': 0.0,
            'variance_flag': False,
            'timing_state': 'on_time',
            'late_flag': False,
            'missed_flag': False,
            'created_at': _iso(T0),
            'created_by': 'planner@example.invalid',
        })
        self.assertIs(confirmed['changed'], True)
        self.assertEqual(confirmed['audit'], {
            'id': 9,
            'at': _iso(T0 + 5000),
            'tenant_id': 'ten_a',
            'delivery_id': 'd-exact',
            'site_id': 'site-a',
            'actor': 'confirmer@example.invalid',
            'action': 'delivery_confirmed',
            'scheduled_window_start': _iso(T0 + 3600),
            'scheduled_window_end': _iso(T0 + 7200),
            'expected_litres': 120000.0,
            'tolerance_litres': 500.0,
            'confirmed_litres': 120000.0,
            'confirmed_at': _iso(T0 + 5000),
            'confirmation_key': 'conf-key-1',
            'variance_litres': 0.0,
            'variance_flag': False,
            'timing_state': 'on_time',
        })
        self.assertEqual(set(confirmed['audit']), AUDIT_FIELDS)
        audit_after_confirm = self.store.list_audit('ten_a')
        self.assertEqual(len(audit_after_confirm), 9)

        # Idempotent replays (same litres; matching or omitted key) do not
        # mutate, re-audit or move confirmed_at even when evaluated later.
        for at_value, key in ((T0 + 9000, 'conf-key-1'), (T0 + 6000, None)):
            replay = self._confirm(
                'ten_a', 'd-exact', confirmed_litres=120000,
                actor='other-confirmer@example.invalid', at=at_value,
                idempotency_key=key)
            self.assertIs(replay['changed'], False)
            self.assertIsNone(replay['audit'])
            self.assertEqual(replay['delivery'], confirmed['delivery'])
        self.assertEqual(self.store.get_delivery(
            'ten_a', 'd-exact', at=_dt(T0 + 9000)), confirmed['delivery'])
        self.assertEqual(self.store.list_audit('ten_a'), audit_after_confirm)

        # Different key / different litres on confirmed record conflict safely.
        with self.assertRaises(DeliveryConflict) as caught:
            self._confirm('ten_a', 'd-exact', confirmed_litres=120000,
                          at=T0 + 5000, idempotency_key='other-key')
        self.assertEqual(
            str(caught.exception),
            'Delivery is already confirmed with a different confirmation key')
        with self.assertRaises(DeliveryStateError) as caught:
            self._confirm('ten_a', 'd-exact', confirmed_litres=119999,
                          at=T0 + 5000)
        self.assertEqual(str(caught.exception),
                         'Delivery is already confirmed with different litres')
        with self.assertRaises(DeliveryStateError):
            self._confirm('ten_a', 'd-exact', confirmed_litres=119999,
                          at=T0 + 5000, idempotency_key='conf-key-1')
        self.assertEqual(self.store.get_delivery('ten_a', 'd-exact'),
                         confirmed['delivery'])
        self.assertEqual(self.store.list_audit('ten_a'), audit_after_confirm)

        # Short and over variance beyond tolerance both flag by absolute delta.
        self.clock[0] = T0 + 4000
        short = self._confirm(
            'ten_a', 'd-short', confirmed_litres=79500, actor=None)
        self.assertIs(short['changed'], True)
        self.assertEqual(short['delivery']['confirmed_at'], _iso(T0 + 4000))
        self.assertEqual(short['delivery']['confirmed_by'], 'system')
        self.assertEqual(short['delivery']['variance_litres'], -500.0)
        self.assertIs(short['delivery']['variance_flag'], True)
        self.assertIs(short['delivery']['late_flag'], False)
        self.assertIs(short['delivery']['missed_flag'], False)
        self.assertEqual(short['delivery']['timing_state'], 'on_time')
        self.assertEqual(short['delivery']['confirmation_key'], None)
        self.assertEqual(short['audit']['actor'], 'system')
        self.assertEqual(short['audit']['variance_litres'], -500.0)
        self.assertIs(short['audit']['variance_flag'], True)
        self.assertEqual(short['audit']['timing_state'], 'on_time')
        self.assertEqual(short['audit']['confirmed_at'], _iso(T0 + 4000))
        self.assertEqual(short['audit']['confirmation_key'], None)

        over = self._confirm(
            'ten_a', 'd-over', confirmed_litres=52000, at=T0 + 4000)
        self.assertEqual(over['delivery']['variance_litres'], 2000.0)
        self.assertIs(over['delivery']['variance_flag'], True)
        self.assertEqual(over['audit']['variance_litres'], 2000.0)
        self.assertIs(over['audit']['variance_flag'], True)

        # Exactly at tolerance (both directions) is within tolerance; floating
        # 120000.0 vs 120000.1 at tolerance 0.1 is also within tolerance.
        for delivery_id, litres, variance in (
                ('d-bound-high', 60500, 500.0),
                ('d-bound-low', 59500, -500.0),
                ('d-float', 120000, -0.1)):
            result = self._confirm(
                'ten_a', delivery_id, confirmed_litres=litres, at=T0 + 4000)
            self.assertEqual(result['delivery']['variance_litres'], variance)
            self.assertIs(result['delivery']['variance_flag'], False)
            self.assertEqual(result['audit']['variance_litres'], variance)
            self.assertIs(result['audit']['variance_flag'], False)

        # Non-null idempotency key is unique per tenant across deliveries;
        # conflict leaves pending record untouched and still confirmable.
        audit_before_dup_key = self.store.list_audit('ten_a')
        with self.assertRaises(DeliveryConflict) as caught:
            self._confirm('ten_a', 'd-dup-key', confirmed_litres=10000,
                          at=T0 + 4500, idempotency_key='conf-key-1')
        self.assertEqual(str(caught.exception), 'Confirmation key already used')
        self.assertEqual(self.store.list_audit('ten_a'), audit_before_dup_key)
        pending_dup = self.store.get_delivery('ten_a', 'd-dup-key')
        self.assertEqual(pending_dup['status'], 'pending')
        self.assertIsNone(pending_dup['confirmed_litres'])
        confirmed_dup = self._confirm(
            'ten_a', 'd-dup-key', confirmed_litres=10000, at=T0 + 4500)
        self.assertIs(confirmed_dup['changed'], True)
        self.assertEqual(confirmed_dup['delivery']['status'], 'confirmed')
        self.assertEqual(confirmed_dup['delivery']['variance_litres'], 0.0)
        self.assertIs(confirmed_dup['delivery']['variance_flag'], False)
        self.assertEqual(confirmed_dup['delivery']['confirmation_key'], None)
        # Explicit key on a record confirmed without a stored key conflicts.
        with self.assertRaises(DeliveryConflict) as caught:
            self._confirm('ten_a', 'd-dup-key', confirmed_litres=10000,
                          at=T0 + 4600, idempotency_key='fresh-key')
        self.assertEqual(
            str(caught.exception),
            'Delivery is already confirmed with a different confirmation key')

        # Missing/foreign/unknown-tenant confirmations are generic not-found.
        self._schedule('ten_b', 'd-b', expected_litres=5000, tolerance_litres=0,
                       at=T0 + 10)
        ten_a_audit = self.store.list_audit('ten_a')
        ten_b_audit = self.store.list_audit('ten_b')
        for tenant_id, delivery_id in (('ten_a', 'missing'), ('ten_a', 'd-b'),
                                       ('ten_b', 'd-exact'),
                                       ('ten_x', 'd-exact')):
            with self.subTest(tenant=tenant_id, delivery=delivery_id):
                with self.assertRaises(DeliveryNotFound) as caught:
                    self._confirm(tenant_id, delivery_id, confirmed_litres=1000,
                                  at=T0 + 5000)
                self.assertEqual(str(caught.exception),
                                 'Delivery not found')
        self.assertEqual(self.store.list_audit('ten_a'), ten_a_audit)
        self.assertEqual(self.store.list_audit('ten_b'), ten_b_audit)
        self.assertEqual(self.store.get_delivery('ten_b', 'd-b')['status'],
                         'pending')

        # Confirmation validation/secret rejection leaves state/audit untouched.
        secret_marker = 'SYNTHETIC-A347-CONFIRM-SECRET-MARKER-2e8c'
        audit_before_bad = self.store.list_audit('ten_a')
        for bad_litres in (None, '100', True, -1, float('nan'),
                           float('inf'), MAX_LITRES + 1, 10**500):
            with self.assertRaises(DeliveryValidationError):
                self._confirm('ten_a', 'd-val', confirmed_litres=bad_litres,
                              at=T0 + 4000)
        for bad_actor in (f'token={secret_marker}',
                          f'password={secret_marker}',
                          f'Bearer {secret_marker}', 'bad\nactor',
                          'x' * 255, '', 12):
            with self.assertRaises(DeliveryValidationError) as caught:
                self._confirm('ten_a', 'd-val', confirmed_litres=10000,
                              actor=bad_actor, at=T0 + 4000)
            self.assertNotIn(secret_marker, str(caught.exception))
        for bad_key in ('', 12, 'bad key', 'x' * 129,
                        f'token={secret_marker}',
                        f'password={secret_marker}'):
            with self.assertRaises(DeliveryValidationError) as caught:
                self._confirm('ten_a', 'd-val', confirmed_litres=10000,
                              at=T0 + 4000, idempotency_key=bad_key)
            self.assertNotIn(secret_marker, str(caught.exception))
        for bad_at in (datetime(2026, 1, 1), '2026-01-01T00:00:00',
                       'bad-time', True, float('nan'), object()):
            with self.assertRaises(DeliveryValidationError) as caught:
                self._confirm('ten_a', 'd-val', confirmed_litres=10000,
                              at=bad_at)
            self.assertEqual(str(caught.exception),
                             'at must be a timezone-aware timestamp')
        for bad_tenant in ('', None, 'bad id', 'x' * 201, 12):
            with self.assertRaises(DeliveryValidationError):
                self._confirm(bad_tenant, 'd-val', confirmed_litres=10000,
                              at=T0 + 4000)
        for bad_delivery_id in ('', 'bad id', 'x' * 129, 12, None):
            with self.assertRaises(DeliveryValidationError):
                self._confirm('ten_a', bad_delivery_id, confirmed_litres=10000,
                              at=T0 + 4000)
        self.assertEqual(self.store.get_delivery('ten_a', 'd-val')['status'],
                         'pending')
        self.assertEqual(self.store.list_audit('ten_a'), audit_before_bad)
        self.assertNotIn(secret_marker.encode('utf-8'),
                         self.store_path.read_bytes())

        # Audit history for a confirmed delivery: newest confirm then schedule.
        history = self.store.list_audit('ten_a', delivery_id='d-exact')
        self.assertEqual([row['action'] for row in history],
                         ['delivery_confirmed',
                          'expected_delivery_scheduled'])
        self.assertEqual(history[0], confirmed['audit'])
        self.assertEqual(history[1]['id'], 1)
        self.assertEqual(history[1]['confirmed_litres'], None)
        self.assertEqual(history[1]['variance_litres'], None)
        self.assertIsNone(history[1]['variance_flag'])
        self.assertEqual(history[1]['timing_state'], 'scheduled')
        self.assertEqual(history[1]['actor'], 'planner@example.invalid')

    def test_timing_late_missed_boundaries_clock_override_and_readonly_views(self):
        self.clock[0] = T0
        for delivery_id, site_id in (
                ('t-early', 'site-a'), ('t-end', 'site-a'),
                ('t-late', 'site-a'), ('t-sched', 'site-a'),
                ('t-start', 'site-a')):
            self._schedule(
                'ten_a', delivery_id, site_id=site_id, window_start=T0 + 100,
                window_end=T0 + 200, expected_litres=50000, tolerance_litres=0)
        self._schedule(
            'ten_a', 't-pending', site_id='site-b', window_start=T0 + 1000,
            window_end=T0 + 2000, expected_litres=1000, tolerance_litres=0)
        initial_audit = self.store.list_audit('ten_a')
        self.assertEqual(len(initial_audit), 6)
        self.assertTrue(all(row['timing_state'] == 'scheduled'
                            for row in initial_audit))

        # Read-only timing matrix for a pending record with clock/explicit at.
        for instant, expected_state, missed in (
                (T0, 'scheduled', False),
                (T0 + 99, 'scheduled', False),
                (T0 + 100, 'awaiting_confirmation', False),
                (T0 + 200, 'awaiting_confirmation', False),
                (T0 + 201, 'missed', True),
                (T0 + 5000, 'missed', True)):
            view = self.store.get_delivery(
                'ten_a', 't-sched', at=_dt(instant))
            self.assertEqual(view['status'], 'pending')
            self.assertEqual(view['timing_state'], expected_state)
            self.assertIs(view['missed_flag'], missed)
            self.assertIs(view['late_flag'], False)
            self.assertIsNone(view['confirmed_litres'])
            self.assertIsNone(view['variance_litres'])
            self.assertIsNone(view['variance_flag'])
        # Injected clock drives default view; explicit `at` still overrides.
        self.clock[0] = T0 + 201
        self.assertEqual(
            self.store.get_delivery('ten_a', 't-sched')['timing_state'],
            'missed')
        explicit = self.store.get_delivery(
            'ten_a', 't-sched', at=_dt(T0 + 100))
        self.assertEqual(explicit['timing_state'], 'awaiting_confirmation')
        self.assertIs(explicit['missed_flag'], False)
        self.clock[0] = T0 + 50
        self.assertEqual(
            self.store.get_delivery('ten_a', 't-sched')['timing_state'],
            'scheduled')
        self.assertEqual(
            self.store.get_delivery('ten_a', 't-sched',
                                    at=_dt(T0 + 300))['timing_state'],
            'missed')
        # Detection never writes audit rows or changes pending state.
        self.assertEqual(self.store.list_audit('ten_a'), initial_audit)
        self.assertEqual(self.store.get_delivery(
            'ten_a', 't-pending')['status'], 'pending')

        # Late confirmed delivery: unconfirmed overdue would be missed, but
        # once confirmed after window end it is confirmed/late, not missed.
        self.assertEqual(
            self.store.get_delivery(
                'ten_a', 't-late', at=_dt(T0 + 201))['timing_state'], 'missed')
        late = self._confirm(
            'ten_a', 't-late', confirmed_litres=50000, at=T0 + 201)
        self.assertEqual(late['delivery']['status'], 'confirmed')
        self.assertEqual(late['delivery']['timing_state'], 'late')
        self.assertIs(late['delivery']['late_flag'], True)
        self.assertIs(late['delivery']['missed_flag'], False)
        self.assertEqual(late['delivery']['confirmed_at'], _iso(T0 + 201))
        self.assertEqual(late['delivery']['variance_litres'], 0.0)
        self.assertIs(late['delivery']['variance_flag'], False)
        self.assertEqual(late['audit']['timing_state'], 'late')
        self.assertIs(late['delivery']['confirmation_key'], None)

        # Early confirmation and inclusive window boundaries: start/end exact.
        early = self._confirm(
            'ten_a', 't-early', confirmed_litres=50000, at=T0 + 50)
        self.assertEqual(early['delivery']['timing_state'], 'early')
        self.assertIs(early['delivery']['late_flag'], False)
        self.assertIs(early['delivery']['missed_flag'], False)
        self.assertEqual(early['audit']['timing_state'], 'early')
        start = self._confirm(
            'ten_a', 't-start', confirmed_litres=50000, at=T0 + 100)
        self.assertEqual(start['delivery']['timing_state'], 'on_time')
        self.assertIs(start['delivery']['late_flag'], False)
        end = self._confirm(
            'ten_a', 't-end', confirmed_litres=50000, at=T0 + 200)
        self.assertEqual(end['delivery']['timing_state'], 'on_time')
        self.assertIs(end['delivery']['late_flag'], False)
        self.assertEqual(end['audit']['timing_state'], 'on_time')

        # Pending record read at each timing phase remains pending with no
        # audit writes; late missed delivery can still be confirmed later
        # (counted as late, not missed) with variance flagged.
        for instant, state, missed in (
                (T0 + 400, 'scheduled', False),
                (T0 + 1500, 'awaiting_confirmation', False),
                (T0 + 2000, 'awaiting_confirmation', False),
                (T0 + 2001, 'missed', True)):
            pending_view = self.store.get_delivery(
                'ten_a', 't-pending', at=_dt(instant))
            self.assertEqual(pending_view['status'], 'pending')
            self.assertEqual(pending_view['timing_state'], state)
            self.assertIs(pending_view['missed_flag'], missed)
            self.assertIs(pending_view['late_flag'], False)
        self.assertEqual(
            len(self.store.list_audit('ten_a', delivery_id='t-pending')), 1)
        self.assertEqual(
            self.store.get_delivery(
                'ten_a', 't-pending', at=_dt(T0 + 2001))['timing_state'],
            'missed')
        self.clock[0] = T0 + 2001
        self.assertEqual(
            self.store.get_delivery('ten_a', 't-pending')['timing_state'],
            'missed')
        confirmed_sched = self._confirm(
            'ten_a', 't-sched', confirmed_litres=49000, at=T0 + 300)
        self.assertEqual(confirmed_sched['delivery']['timing_state'], 'late')
        self.assertIs(confirmed_sched['delivery']['late_flag'], True)
        self.assertIs(confirmed_sched['delivery']['missed_flag'], False)
        self.assertEqual(confirmed_sched['delivery']['variance_litres'],
                         -1000.0)
        self.assertIs(confirmed_sched['delivery']['variance_flag'], True)
        self.assertEqual(confirmed_sched['audit']['timing_state'], 'late')
        self.assertEqual(confirmed_sched['audit']['variance_litres'], -1000.0)
        self.assertIs(confirmed_sched['audit']['variance_flag'], True)

        # List filters/evaluation at a single instant; all reads remain
        # read-only and do not append audit rows.
        audit_before_lists = self.store.list_audit('ten_a')
        self.assertEqual(
            [row['delivery_id'] for row in self.store.list_deliveries(
                'ten_a', status='pending', at=_dt(T0 + 2001))],
            ['t-pending'])
        pending_at_miss = self.store.list_deliveries(
            'ten_a', status='pending', at=_dt(T0 + 2001))[0]
        self.assertEqual(pending_at_miss['timing_state'], 'missed')
        self.assertIs(pending_at_miss['missed_flag'], True)
        self.assertEqual(
            [row['delivery_id'] for row in self.store.list_deliveries(
                'ten_a', site_id='site-b')], ['t-pending'])
        confirmed_rows = self.store.list_deliveries(
            'ten_a', status='confirmed', at=_dt(T0 + 400))
        self.assertEqual([row['delivery_id'] for row in confirmed_rows],
                         ['t-early', 't-end', 't-late', 't-sched', 't-start'])
        self.assertTrue(all(row['status'] == 'confirmed'
                            and row['late_flag'] in (True, False)
                            and row['missed_flag'] is False
                            and row['timing_state'] in
                            ('early', 'on_time', 'late')
                            for row in confirmed_rows))
        self.assertEqual(
            self.store.list_deliveries(
                'ten_a', site_id='site-b', status='confirmed'), [])
        self.assertEqual(self.store.list_audit('ten_a'), audit_before_lists)
        self.assertEqual(self.store.get_delivery(
            'ten_a', 't-pending', at=_dt(T0 + 2001))['status'], 'pending')

    def test_clock_tenant_isolation_persistence_memory_privacy_and_pure_imports(self):
        # Strict tenant isolation with same id/site and foreign confirmation.
        self._schedule('ten_a', 'shared-del', site_id='site-shared')
        self._schedule('ten_b', 'shared-del', site_id='site-shared',
                       expected_litres=100000, tolerance_litres=1000,
                       at=T0 + 5)
        self._schedule('ten_a', 'only-a', expected_litres=5000,
                       tolerance_litres=0, at=T0 + 10)
        self._schedule('ten_b', 'only-b', expected_litres=6000,
                       tolerance_litres=0, at=T0 + 10)
        self._confirm('ten_a', 'shared-del', confirmed_litres=120000,
                      at=T0 + 5000)
        self.assertEqual(
            self.store.get_delivery('ten_a', 'shared-del')['status'],
            'confirmed')
        self.assertEqual(
            self.store.get_delivery('ten_b', 'shared-del')['status'],
            'pending')
        self.assertEqual(
            len(self.store.get_delivery('ten_b', 'shared-del')
                ['confirmed_by'] or ''), 0)
        audit_b = self.store.list_audit('ten_b')
        with self.assertRaises(DeliveryNotFound) as caught:
            self._confirm('ten_a', 'only-b', confirmed_litres=1000,
                          at=T0 + 5000)
        self.assertEqual(str(caught.exception), 'Delivery not found')
        with self.assertRaises(DeliveryNotFound):
            self._confirm('ten_b', 'only-a', confirmed_litres=1000,
                          at=T0 + 5000)
        self.assertEqual(self.store.list_audit('ten_b'), audit_b)
        self.assertEqual(
            [row['delivery_id'] for row in self.store.list_deliveries('ten_a')],
            ['only-a', 'shared-del'])
        self.assertEqual(
            [row['delivery_id'] for row in self.store.list_deliveries('ten_b')],
            ['only-b', 'shared-del'])
        self.assertTrue(all(row['tenant_id'] == 'ten_a'
                            for row in self.store.list_audit('ten_a')))
        self.assertTrue(all(row['tenant_id'] == 'ten_b'
                            for row in self.store.list_audit('ten_b')))
        self.assertIsNone(self.store.get_delivery('ten_c', 'shared-del'))
        self.assertIsNone(self.store.get_delivery('ten_a', 'only-b'))
        confirmed_b = self._confirm(
            'ten_b', 'shared-del', confirmed_litres=99000, at=T0 + 5000)
        self.assertEqual(confirmed_b['delivery']['variance_litres'], -1000.0)
        self.assertIs(confirmed_b['delivery']['variance_flag'], False)
        self.assertEqual(
            self.store.get_delivery('ten_a', 'shared-del')
            ['confirmed_litres'], 120000.0)

        # File privacy, persistence over reopen, audit triggers remain intact.
        self.assertEqual(stat.S_IMODE(os.stat(self.store_path).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(self.root).st_mode), 0o700)
        self.store.close()
        self.store.close()  # idempotent
        reopened = PilotDeliveryConfirmationStore(
            self.store_path, now=lambda: self.clock[0])
        self.addCleanup(reopened.close)
        self.store = reopened
        self.assertEqual(
            reopened.get_delivery('ten_a', 'shared-del')['status'],
            'confirmed')
        self.assertEqual(
            reopened.get_delivery('ten_b', 'only-b')['status'], 'pending')
        self.assertEqual(
            [row['delivery_id'] for row in reopened.list_deliveries('ten_a')],
            ['only-a', 'shared-del'])
        self.assertTrue(all(row['tenant_id'] == 'ten_a'
                            for row in reopened.list_audit('ten_a')))
        with self.assertRaises(DeliveryConflict):
            reopened.schedule_delivery(
                'ten_a', site_id='site-a',
                scheduled_window_start=_dt(T0 + 3600),
                scheduled_window_end=_dt(T0 + 7200),
                expected_litres=1, delivery_id='shared-del',
                at=_dt(T0 + 20))
        continued = reopened.confirm_delivery(
            'ten_b', 'only-b', confirmed_litres=6000, at=_dt(T0 + 5200))
        self.assertIs(continued['changed'], True)
        connection = sqlite3.connect(self.store_path)
        try:
            self.assertEqual(
                connection.execute(
                    'SELECT COUNT(*) FROM pilot_delivery_confirmation_audit'
                ).fetchone()[0],
                len(reopened.list_audit('ten_a'))
                + len(reopened.list_audit('ten_b')))
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    'UPDATE pilot_delivery_confirmation_audit SET actor=? '
                    'WHERE id=1', ('tampered',))
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    'DELETE FROM pilot_delivery_confirmation_audit WHERE id=1')
            self.assertEqual(
                connection.execute(
                    'SELECT actor FROM pilot_delivery_confirmation_audit '
                    'WHERE id=1').fetchone()[0], 'planner@example.invalid')
        finally:
            connection.close()

        # :memory: store, context manager and closed-store storage errors.
        memory = PilotDeliveryConfirmationStore(
            ':memory:', now=lambda: _dt(T0))
        self.addCleanup(memory.close)
        mem_scheduled = memory.schedule_delivery(
            'ten_mem', site_id='site-mem',
            scheduled_window_start=_dt(T0 + 100),
            scheduled_window_end=_dt(T0 + 200), expected_litres=5000,
            tolerance_litres=100, delivery_id='mem-del', actor=None)
        self.assertEqual(mem_scheduled['delivery']['created_at'], _iso(T0))
        mem_confirmed = memory.confirm_delivery(
            'ten_mem', 'mem-del', confirmed_litres=5050, at=_dt(T0 + 150))
        self.assertIs(mem_confirmed['changed'], True)
        self.assertEqual(mem_confirmed['delivery']['variance_litres'], 50.0)
        self.assertIs(mem_confirmed['delivery']['variance_flag'], False)
        self.assertEqual(len(memory.list_audit('ten_mem')), 2)
        self.assertEqual(memory.list_deliveries('ten_mem')[0]['delivery_id'],
                         'mem-del')
        self.assertIsNone(memory.get_delivery('ten_mem', 'absent'))
        with PilotDeliveryConfirmationStore(
                ':memory:', now=lambda: T0) as scoped:
            scoped.schedule_delivery(
                'ten_scoped', site_id='site-scoped',
                scheduled_window_start=_dt(T0 + 100),
                scheduled_window_end=_dt(T0 + 200),
                expected_litres=1000, delivery_id='scoped-del')
        with self.assertRaises(DeliveryStorageError):
            scoped.get_delivery('ten_scoped', 'scoped-del')
        memory.close()
        for operation in (
                lambda: memory.schedule_delivery(
                    'ten_mem', site_id='site-mem',
                    scheduled_window_start=_dt(T0 + 100),
                    scheduled_window_end=_dt(T0 + 200),
                    expected_litres=1000),
                lambda: memory.confirm_delivery(
                    'ten_mem', 'mem-del', confirmed_litres=5050),
                lambda: memory.get_delivery('ten_mem', 'mem-del'),
                lambda: memory.list_deliveries('ten_mem'),
                lambda: memory.list_audit('ten_mem')):
            with self.assertRaises(DeliveryStorageError) as caught:
                operation()
            self.assertEqual(str(caught.exception),
                             'Delivery confirmation storage unavailable')

        # Explicit aware datetime/ISO/epoch timestamps normalize to UTC even
        # when the injected clock would raise; default clock usage fails safe.
        aware = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
        expected = '2026-01-02T03:04:05.000000+00:00'
        self.assertEqual(_iso(aware.timestamp()), expected)

        def _boom():
            raise RuntimeError('clock boom')

        clock_store = PilotDeliveryConfirmationStore(
            self.root / 'clock.sqlite3', now=_boom)
        self.addCleanup(clock_store.close)
        scheduled_time = clock_store.schedule_delivery(
            'ten_times', site_id='site-time',
            scheduled_window_start=aware,
            scheduled_window_end='2026-01-02T11:04:05+08:00',
            expected_litres=2000, tolerance_litres=0,
            delivery_id='time-del', at=aware.timestamp())
        self.assertEqual(scheduled_time['delivery']['scheduled_window_start'],
                         expected)
        self.assertEqual(scheduled_time['delivery']['scheduled_window_end'],
                         expected)
        self.assertEqual(scheduled_time['delivery']['created_at'], expected)
        confirmed_time = clock_store.confirm_delivery(
            'ten_times', 'time-del', confirmed_litres=2000,
            at='2026-01-02T03:04:05Z')
        self.assertIs(confirmed_time['changed'], True)
        self.assertEqual(confirmed_time['delivery']['confirmed_at'], expected)
        self.assertEqual(confirmed_time['delivery']['timing_state'], 'on_time')
        replay = clock_store.confirm_delivery(
            'ten_times', 'time-del', confirmed_litres=2000,
            at=aware.timestamp())
        self.assertIs(replay['changed'], False)
        self.assertIsNone(replay['audit'])
        self.assertEqual(clock_store.get_delivery(
            'ten_times', 'time-del', at=aware), confirmed_time['delivery'])
        self.assertEqual(clock_store.list_deliveries(
            'ten_times', at='2026-01-02T03:04:05+00:00'),
            [confirmed_time['delivery']])
        for operation in (
                lambda: clock_store.schedule_delivery(
                    'ten_times', site_id='site-time',
                    scheduled_window_start=_dt(T0 + 100),
                    scheduled_window_end=_dt(T0 + 200),
                    expected_litres=1000),
                lambda: clock_store.confirm_delivery(
                    'ten_times', 'time-del', confirmed_litres=2000),
                lambda: clock_store.get_delivery('ten_times', 'time-del'),
                lambda: clock_store.list_deliveries('ten_times')):
            with self.assertRaises(DeliveryValidationError) as caught:
                operation()
            self.assertEqual(str(caught.exception),
                             'Delivery confirmation clock is invalid')
        # Read-only audit works without a clock.
        self.assertEqual(
            len(clock_store.list_audit('ten_times')), 2)

        bad_clocks = (
            lambda: datetime(2026, 1, 1),
            lambda: '2026-01-01T00:00:00',
            lambda: 'bad-time',
            lambda: float('nan'),
            lambda: float('inf'),
            lambda: True,
            lambda: object(),
            _boom,
        )
        for index, bad_clock in enumerate(bad_clocks):
            bad_store = PilotDeliveryConfirmationStore(
                self.root / f'bad-clock-{index}.sqlite3', now=bad_clock)
            self.addCleanup(bad_store.close)
            for operation in (
                    lambda: bad_store.schedule_delivery(
                        'ten_bad_clock', site_id='site-x',
                        scheduled_window_start=_dt(T0 + 100),
                        scheduled_window_end=_dt(T0 + 200),
                        expected_litres=1000),
                    lambda: bad_store.get_delivery('ten_bad_clock', 'x'),
                    lambda: bad_store.list_deliveries('ten_bad_clock')):
                with self.assertRaises(DeliveryValidationError) as caught:
                    operation()
                self.assertEqual(str(caught.exception),
                                 'Delivery confirmation clock is invalid')
            explicit = bad_store.schedule_delivery(
                'ten_bad_clock', site_id='site-x',
                scheduled_window_start=_dt(T0 + 100),
                scheduled_window_end=_dt(T0 + 200), expected_litres=1000,
                delivery_id='explicit', at=aware)
            self.assertEqual(explicit['delivery']['created_at'], expected)
            self.assertEqual(
                bad_store.get_delivery(
                    'ten_bad_clock', 'explicit', at=aware)['delivery_id'],
                'explicit')
        for bad_now in ('not-callable', 0, []):
            with self.assertRaises(ValueError) as caught:
                PilotDeliveryConfirmationStore(self.store_path, now=bad_now)
            self.assertEqual(str(caught.exception), 'now must be callable')

        # Pure public surface: allowlists/constants/exports, no external hooks.
        self.assertEqual(DELIVERY_STATUSES, ('pending', 'confirmed'))
        self.assertEqual(TIMING_STATES, (
            'scheduled', 'awaiting_confirmation', 'missed', 'early', 'on_time',
            'late'))
        for name in ('DeliveryConfirmationError', 'DeliveryValidationError',
                     'DeliveryNotFound', 'DeliveryConflict',
                     'DeliveryStateError', 'DeliveryStorageError',
                     'PilotDeliveryConfirmationStore'):
            self.assertTrue(hasattr(delivery_conf, name), name)
        for constant in (MAX_TENANT_ID_LENGTH, MAX_SITE_ID_LENGTH,
                         MAX_DELIVERY_ID_LENGTH,
                         MAX_CONFIRMATION_KEY_LENGTH, MAX_ACTOR_LENGTH,
                         MAX_LITRES, DEFAULT_LIST_LIMIT, MAX_LIST_LIMIT,
                         MAX_LIST_OFFSET, DEFAULT_AUDIT_LIMIT,
                         MAX_AUDIT_LIMIT, MAX_AUDIT_OFFSET):
            self.assertIsInstance(constant, (int, float))
        source = Path(delivery_conf.__file__).read_text(encoding='utf-8')
        tree = ast.parse(source)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split('.')[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split('.')[0])
        self.assertEqual(imported, {
            '__future__', 'datetime', 'math', 'os', 'pathlib', 're',
            'secrets', 'sqlite3', 'threading', 'time', 'tenant_auth',
        })
        for forbidden in ('send', 'notify', 'deliver', 'smtp', 'webhook',
                          'request', 'email'):
            self.assertFalse(hasattr(delivery_conf, forbidden), forbidden)
        self.assertIsInstance(
            re.fullmatch(r'dlv_[0-9a-f]{16}', 'dlv_0123456789abcdef'), re.Match)


if __name__ == '__main__':
    unittest.main()
