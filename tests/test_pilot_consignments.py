"""A384 deterministic synthetic tests for tenant consignment/load registry.

Temp SQLite/in-memory fixtures and injected clocks only; no real freight
tracking, customer/carrier data, secrets, network, GPS/telematics, provider,
deployment, email or external calls. Proves caller-supplied labels/values,
bounded mass/volume Decimals, legal booked/in_transit/delivered/cancelled
transitions, computed status/overdue queries, private storage/triggers and
secret-free errors.
"""
import ast
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import math
from pathlib import Path
import sqlite3
import tempfile
import unittest

from corridor_lifeline import pilot_consignments as cons

T0 = datetime(2026, 12, 22, 0, 0, 0, tzinfo=timezone.utc)
TENANT_A = 'ten_a384_alpha'
TENANT_B = 'ten_a384_beta'
SECRET_MARKER = 'SYNTHETIC-A384-SECRET-MARKER-7b3c'
SECRET_ASSIGNMENT = 'token=' + SECRET_MARKER
FIXED_ID_A = 'cgn_' + 'a' * 24
FIXED_ID_B = 'cgn_' + 'b' * 24
RECORD_KEYS = {
    'consignment_id', 'tenant_id', 'consignment_label', 'origin_site_label',
    'destination_site_label', 'cargo_label', 'mass_kg', 'volume_litres',
    'status', 'is_booked', 'is_in_transit', 'is_delivered', 'is_cancelled',
    'is_overdue', 'carrier_label', 'vehicle_label', 'due_at', 'created_at',
    'created_by', 'updated_at', 'updated_by', 'status_changed_at',
    'delivered_at', 'cancelled_at', 'revision', 'record_source',
    'live_tracking_feed', 'external_calls',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'consignment_id', 'action', 'actor', 'at',
    'detail',
}


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat(timespec='microseconds')


class FakeClock:
    def __init__(self, values):
        self.values = list(values) if isinstance(values, (list, tuple)) else [values]
        self.calls = 0

    def __call__(self):
        value = self.values[min(self.calls, len(self.values) - 1)]
        self.calls += 1
        return value


class DeterministicIds:
    def __init__(self, values=None):
        self._values = list(values) if values is not None else None
        self._index = 0
        self._fallback = 0

    def __call__(self, prefix):
        if self._values is not None and self._index < len(self._values):
            value = self._values[self._index]
            self._index += 1
            assert value.startswith(prefix)
            return value
        self._fallback += 1
        value = prefix + format(self._fallback, '024x')
        self._index += 1
        return value


def valid_args(**overrides):
    value = {
        'consignment_label': '  Synthetic Consignment 001  ',
        'origin_site_label': '  Synthetic Site Alpha  ',
        'destination_site_label': '  Synthetic Site Beta  ',
        'cargo_label': '  Synthetic Cargo  ',
        'mass_kg': 12500.5,
        'volume_litres': '42000.25',
        'carrier_label': 'carrier_alpha_01',
        'vehicle_label': 'veh_synthetic_001',
        'due_at': T0 + timedelta(hours=4),
        'actor': '  synthetic-planner  ',
    }
    value.update(overrides)
    return value


class ConsignmentBase(unittest.TestCase):
    def make_store(self, **kwargs):
        kwargs.setdefault('now', FakeClock([T0]))
        store = cons.PilotConsignmentRegistry(':memory:', **kwargs)
        self.addCleanup(store.close)
        return store

    def assert_safe_error(self, operation, error_type=cons.ConsignmentError,
                          *, status=None):
        with self.assertRaises(error_type) as caught:
            operation()
        error = caught.exception
        if status is not None:
            self.assertEqual(error.status, status)
        self.assertNotIn(SECRET_MARKER, str(error))
        self.assertNotIn(SECRET_ASSIGNMENT, str(error))
        return error


class CreateValidationTests(ConsignmentBase):
    def test_create_fields_exact_keys_validation_secret_non_echo_and_redaction(self):
        store = self.make_store(
            now=FakeClock([T0]), id_generator=DeterministicIds())
        created = store.create_consignment(TENANT_A, **valid_args())
        self.assertEqual(set(created), RECORD_KEYS)
        self.assertEqual(
            (created['tenant_id'], created['consignment_id'],
             created['consignment_label'], created['origin_site_label'],
             created['destination_site_label'], created['cargo_label'],
             created['mass_kg'], created['volume_litres'], created['status'],
             created['is_booked'], created['is_in_transit'],
             created['is_delivered'], created['is_cancelled'],
             created['is_overdue'], created['carrier_label'],
             created['vehicle_label'], created['due_at'], created['created_at'],
             created['created_by'], created['updated_at'],
             created['updated_by'], created['status_changed_at'],
             created['delivered_at'], created['cancelled_at'],
             created['revision'], created['record_source'],
             created['live_tracking_feed'], created['external_calls']),
            (TENANT_A, 'cgn_' + '0' * 23 + '1', 'Synthetic Consignment 001',
             'Synthetic Site Alpha', 'Synthetic Site Beta', 'Synthetic Cargo',
             '12500.5', '42000.25', 'booked', True, False, False, False, False,
             'carrier_alpha_01', 'veh_synthetic_001', iso(T0 + timedelta(hours=4)),
             iso(T0), 'synthetic-planner', iso(T0), 'synthetic-planner', iso(T0),
             None, None, 1, 'caller_supplied_synthetic', False, 0))
        self.assertEqual(
            store.get_consignment(TENANT_A, created['consignment_id']), created)
        history = store.list_events(TENANT_A)
        self.assertEqual(len(history), 1)
        event = history[0]
        self.assertEqual(set(event), EVENT_KEYS)
        self.assertEqual(
            (event['event_id'], event['tenant_id'],
             event['consignment_id'], event['action'], event['actor'],
             event['at']),
            (1, TENANT_A, created['consignment_id'], 'created',
             'synthetic-planner', iso(T0)))
        self.assertEqual(event['detail']['status'], 'booked')
        self.assertEqual(event['detail']['record_source'],
                         'caller_supplied_synthetic')
        self.assertIs(event['detail']['live_tracking_feed'], False)
        self.assertEqual(event['detail']['external_calls'], 0)
        self.assertEqual(event['detail']['mass_kg'], '12500.5')

        # Decimal canonicalization and secret actor redaction.
        second = store.create_consignment(
            TENANT_A, **valid_args(
                cargo_label='Synthetic Cargo Two',
                mass_kg=Decimal('0.000500'),
                volume_litres=0,
                actor=SECRET_ASSIGNMENT,
                due_at=T0 + timedelta(hours=8)))
        self.assertEqual((second['mass_kg'], second['volume_litres']),
                         ('0.0005', '0'))
        self.assertEqual(second['created_by'], cons.REDACTED)
        self.assertEqual(store.list_events(
            TENANT_A, consignment_id=second['consignment_id'])[0]['actor'],
            cons.REDACTED)
        dumped = json.dumps(store.list_events(TENANT_A), sort_keys=True)
        self.assertNotIn(SECRET_MARKER, dumped)
        self.assertNotIn(SECRET_ASSIGNMENT, dumped)

        base = valid_args()
        before_records = len(store.list_consignments(TENANT_A)['items'])
        before_events = len(store.list_events(TENANT_A))
        for tenant in ('', ' ten', 'ten a', 'ten\nname', 123, None,
                       'x' * 201, SECRET_ASSIGNMENT):
            self.assert_safe_error(
                lambda value=tenant: store.create_consignment(value, **base),
                cons.ConsignmentValidationError, status=422)
        for key in ('consignment_label', 'origin_site_label',
                    'destination_site_label', 'cargo_label'):
            for bad in (None, 123, '', '   ', 'bad\nlabel',
                        'x' * (cons.MAX_LABEL_CHARS + 1),
                        SECRET_ASSIGNMENT, '\ud800'):
                args = dict(base)
                args[key] = bad
                self.assert_safe_error(
                    lambda kwargs=args: store.create_consignment(
                        TENANT_A, **kwargs),
                    cons.ConsignmentError, status=422)
        self.assert_safe_error(
            lambda: store.create_consignment(
                TENANT_A, **valid_args(
                    origin_site_label='Synthetic Site Beta',
                    destination_site_label='  synthetic site beta  ')),
            cons.ConsignmentValidationError, status=422)
        for key, max_value in (('mass_kg', cons.MAX_MASS_KG),
                               ('volume_litres', cons.MAX_VOLUME_LITRES)):
            for bad in (None, True, False, -1, '-1', '1e3', '+1', ' 1',
                        'NaN', math.nan, math.inf, max_value + Decimal('1'),
                        Decimal('0.0000001'), '0.0000001', [], {}):
                args = dict(base)
                args[key] = bad
                self.assert_safe_error(
                    lambda kwargs=args: store.create_consignment(
                        TENANT_A, **kwargs),
                    cons.ConsignmentValidationError, status=422)
        self.assert_safe_error(
            lambda: store.create_consignment(
                TENANT_A, **valid_args(mass_kg=0, volume_litres=0)),
            cons.ConsignmentValidationError, status=422)
        for key in ('carrier_label', 'vehicle_label'):
            for bad in (None, 123, '', 'has space', '-bad', '+bad',
                        'x' * 65, 'token=' + SECRET_MARKER):
                args = dict(base)
                args[key] = bad
                self.assert_safe_error(
                    lambda kwargs=args: store.create_consignment(
                        TENANT_A, **kwargs),
                    cons.ConsignmentError, status=422)
        for bad_due in (None, T0.replace(tzinfo=None), 'not-a-time',
                        '2026-12-22T00:00:00', True, math.nan, math.inf):
            self.assert_safe_error(
                lambda value=bad_due: store.create_consignment(
                    TENANT_A, **valid_args(due_at=value)),
                cons.ConsignmentValidationError, status=422)
        for bad_actor in (123, '', '   ', 'bad\nactor',
                          'a' * (cons.MAX_ACTOR_CHARS + 1)):
            self.assert_safe_error(
                lambda value=bad_actor: store.create_consignment(
                    TENANT_A, **valid_args(actor=value)),
                cons.ConsignmentValidationError, status=422)
        for extra in ({'price': 100}, {'cost': '1'}, {'customer': 'x'},
                      {'contact': SECRET_ASSIGNMENT}, {'tracking_url': 'x'},
                      {'gps': '1,2'}):
            self.assert_safe_error(
                lambda values=extra: store.create_consignment(
                    TENANT_A, **base, **values),
                cons.ConsignmentValidationError, status=422)
        for bad_id in ('', 'cgn_1', 'CGN_' + 'a' * 24, 'cgn_' + 'g' * 24,
                       123, None):
            if bad_id is None:
                continue
            self.assert_safe_error(
                lambda value=bad_id: store.create_consignment(
                    TENANT_A, **base, consignment_id=value),
                cons.ConsignmentValidationError, status=422)
        self.assertEqual(
            len(store.list_consignments(TENANT_A)['items']), before_records)
        self.assertEqual(len(store.list_events(TENANT_A)), before_events)
        self.assertEqual(store.list_consignments(TENANT_B)['items'], [])


class LifecycleTests(ConsignmentBase):
    def test_legal_transitions_illegal_state_events_and_terminal(self):
        store = self.make_store(
            now=FakeClock([T0]), id_generator=DeterministicIds())
        first = store.create_consignment(TENANT_A, **valid_args())
        cid = first['consignment_id']
        with self.assertRaises(cons.ConsignmentStateError) as caught:
            store.update_status(TENANT_A, cid, 'delivered')
        self.assertEqual((caught.exception.status, str(caught.exception)),
                         (409, 'Invalid consignment status transition'))
        self.assertEqual(store.list_events(TENANT_A)[-1]['action'], 'created')

        in_transit = store.mark_in_transit(
            TENANT_A, cid, actor='dispatcher', at=T0 + timedelta(hours=1))
        self.assertEqual(
            (in_transit['status'], in_transit['is_in_transit'],
             in_transit['revision'], in_transit['updated_by'],
             in_transit['updated_at'], in_transit['status_changed_at'],
             in_transit['delivered_at'], in_transit['cancelled_at']),
            ('in_transit', True, 2, 'dispatcher',
             iso(T0 + timedelta(hours=1)), iso(T0 + timedelta(hours=1)),
             None, None))
        delivered = store.mark_delivered(
            TENANT_A, cid, actor='receiver', at=T0 + timedelta(hours=2))
        self.assertEqual(
            (delivered['status'], delivered['is_delivered'],
             delivered['is_overdue'], delivered['revision'],
             delivered['delivered_at'], delivered['cancelled_at']),
            ('delivered', True, False, 3, iso(T0 + timedelta(hours=2)), None))
        before = store.get_consignment(TENANT_A, cid)
        event_count = len(store.list_events(TENANT_A))
        for terminal in ('booked', 'in_transit', 'delivered', 'cancelled'):
            self.assert_safe_error(
                lambda value=terminal: store.update_status(
                    TENANT_A, cid, value),
                cons.ConsignmentStateError, status=409)
        self.assertEqual(store.get_consignment(TENANT_A, cid), before)
        self.assertEqual(len(store.list_events(TENANT_A)), event_count)

        second = store.create_consignment(
            TENANT_A, **valid_args(cargo_label='Synthetic Cargo Cancel'))
        second_id = second['consignment_id']
        cancelled = store.cancel_consignment(
            TENANT_A, second_id, actor='dispatcher',
            at=T0 + timedelta(minutes=30))
        self.assertEqual(
            (cancelled['status'], cancelled['is_cancelled'],
             cancelled['cancelled_at'], cancelled['delivered_at'],
             cancelled['revision']),
            ('cancelled', True, iso(T0 + timedelta(minutes=30)), None, 2))
        before_second = store.get_consignment(TENANT_A, second_id)
        for terminal in ('booked', 'in_transit', 'delivered', 'cancelled'):
            self.assert_safe_error(
                lambda value=terminal: store.update_status(
                    TENANT_A, second_id, value),
                cons.ConsignmentStateError, status=409)
        self.assertEqual(store.get_consignment(TENANT_A, second_id),
                         before_second)
        events = store.list_events(TENANT_A, consignment_id=cid)
        self.assertEqual(
            [item['action'] for item in events],
            ['created', 'status_changed', 'status_changed'])
        self.assertEqual(events[1]['detail'], {
            'from_status': 'booked', 'to_status': 'in_transit', 'revision': 2})
        self.assertEqual(events[2]['detail'], {
            'from_status': 'in_transit', 'to_status': 'delivered',
            'revision': 3})
        self.assertEqual(events[1]['actor'], 'dispatcher')
        self.assertEqual(store.list_events(
            TENANT_A, action='status_changed')[0]['event_id'], 2)
        for bad_status in (None, '', 'Booked', 'loaded', 123):
            self.assert_safe_error(
                lambda value=bad_status: store.update_status(
                    TENANT_A, second_id, value),
                cons.ConsignmentValidationError, status=422)
        self.assert_safe_error(
            lambda: store.update_status(
                TENANT_A, 'cgn_' + 'f' * 24, 'cancelled'),
            cons.ConsignmentNotFoundError, status=404)
        self.assert_safe_error(
            lambda: store.update_status(TENANT_B, cid, 'cancelled'),
            cons.ConsignmentNotFoundError, status=404)


class OverdueAndQueryTests(ConsignmentBase):
    def test_status_overdue_boundaries_filters_summary_and_clock(self):
        clock = FakeClock([T0])
        store = self.make_store(now=clock, id_generator=DeterministicIds())
        booked = store.create_consignment(TENANT_A, **valid_args(
            consignment_label='Synthetic Booked',
            due_at=T0 + timedelta(hours=2)))
        transit = store.create_consignment(TENANT_A, **valid_args(
            consignment_label='Synthetic Transit',
            origin_site_label='Synthetic Site Gamma',
            destination_site_label='Synthetic Site Delta',
            cargo_label='Synthetic Cargo Transit',
            carrier_label='carrier_beta_02',
            vehicle_label='veh_synthetic_002',
            due_at=T0 + timedelta(hours=2)))
        store.mark_in_transit(TENANT_A, transit['consignment_id'],
                              at=T0 + timedelta(minutes=30))
        cancelled = store.create_consignment(TENANT_A, **valid_args(
            consignment_label='Synthetic Cancelled',
            origin_site_label='Synthetic Site Alpha',
            destination_site_label='Synthetic Site Gamma',
            cargo_label='Synthetic Cargo Cancelled',
            due_at=T0 - timedelta(hours=1)))
        store.cancel_consignment(TENANT_A, cancelled['consignment_id'],
                                 at=T0)
        delivered = store.create_consignment(TENANT_A, **valid_args(
            consignment_label='Synthetic Delivered',
            origin_site_label='Synthetic Site Beta',
            destination_site_label='Synthetic Site Alpha',
            cargo_label='Synthetic Cargo Delivered',
            due_at=T0 - timedelta(hours=1)))
        store.mark_in_transit(TENANT_A, delivered['consignment_id'], at=T0)
        store.mark_delivered(TENANT_A, delivered['consignment_id'], at=T0)

        exact = store.get_consignment(
            TENANT_A, booked['consignment_id'],
            at=T0 + timedelta(hours=2))
        self.assertIs(exact['is_overdue'], False)
        after = store.get_consignment(
            TENANT_A, booked['consignment_id'],
            at=T0 + timedelta(hours=2, seconds=1))
        self.assertIs(after['is_overdue'], True)
        transit_after = store.get_consignment(
            TENANT_A, transit['consignment_id'],
            at=T0 + timedelta(hours=2, seconds=1))
        self.assertIs(transit_after['is_overdue'], True)
        self.assertIs(store.get_consignment(
            TENANT_A, cancelled['consignment_id'],
            at=T0 + timedelta(days=1))['is_overdue'], False)
        self.assertIs(store.get_consignment(
            TENANT_A, delivered['consignment_id'],
            at=T0 + timedelta(days=1))['is_overdue'], False)

        listing = store.list_consignments(
            TENANT_A, at=T0 + timedelta(hours=2, seconds=1))
        self.assertEqual(set(listing), {'items', 'count', 'evaluated_at'})
        self.assertEqual(listing['count'], 4)
        self.assertEqual(listing['evaluated_at'],
                         iso(T0 + timedelta(hours=2, seconds=1)))
        self.assertEqual(
            [item['consignment_label'] for item in listing['items']],
            ['Synthetic Booked', 'Synthetic Transit',
             'Synthetic Cancelled', 'Synthetic Delivered'])
        overdue_list = store.overdue_consignments(
            TENANT_A, at=T0 + timedelta(hours=2, seconds=1))
        self.assertEqual(overdue_list['count'], 2)
        self.assertEqual(
            {item['consignment_id'] for item in overdue_list['items']},
            {booked['consignment_id'], transit['consignment_id']})
        self.assertEqual(store.overdue_consignments(
            TENANT_A, at=T0 + timedelta(hours=2))['count'], 0)
        self.assertEqual(
            store.list_consignments(TENANT_A, status='in_transit',
                                    at=T0)['count'], 1)
        self.assertEqual(
            store.list_consignments(TENANT_A, status='booked',
                                    overdue=False, at=T0)['count'], 1)
        self.assertEqual(
            store.list_consignments(
                TENANT_A, origin_site_label='  synthetic site gamma  ',
                at=T0)['count'], 1)
        self.assertEqual(
            store.list_consignments(
                TENANT_A, cargo_label='Synthetic Cargo Transit',
                carrier_label='carrier_beta_02',
                vehicle_label='veh_synthetic_002', at=T0)['count'], 1)
        self.assertEqual(
            store.list_consignments(
                TENANT_A, limit=1, offset=1, at=T0)['count'], 1)
        summary = store.status_summary(
            TENANT_A, at=T0 + timedelta(hours=2, seconds=1))
        self.assertEqual(summary, {
            'tenant_id': TENANT_A,
            'evaluated_at': iso(T0 + timedelta(hours=2, seconds=1)),
            'total': 4, 'booked': 1, 'in_transit': 1, 'delivered': 1,
            'cancelled': 1, 'overdue': 2})
        # Injected clock drives overdue/default evaluation.
        clock.values = [T0 + timedelta(hours=2, seconds=1)]
        self.assertIs(store.get_consignment(
            TENANT_A, booked['consignment_id'])['is_overdue'], True)
        self.assertEqual(store.status_summary(TENANT_A)['overdue'], 2)
        self.assertEqual(store.overdue_consignments(TENANT_A)['count'], 2)
        # Explicit at bypasses failing clock.
        store._now = lambda: (_ for _ in ()).throw(RuntimeError('bad clock'))
        self.assertIs(store.get_consignment(
            TENANT_A, booked['consignment_id'],
            at=T0 + timedelta(hours=1))['is_overdue'], False)
        self.assertEqual(store.status_summary(
            TENANT_A, at=T0 + timedelta(hours=1))['overdue'], 0)
        self.assert_safe_error(
            lambda: store.get_consignment(TENANT_A, booked['consignment_id']),
            cons.ConsignmentValidationError, status=422)

        for kwargs in (
                {'status': 'loaded'}, {'overdue': 'yes'}, {'overdue': 1},
                {'limit': 0}, {'limit': True}, {'offset': -1},
                {'origin_site_label': SECRET_ASSIGNMENT},
                {'carrier_label': 'has space'}):
            self.assert_safe_error(
                lambda values=kwargs: store.list_consignments(
                    TENANT_A, at=T0, **values),
                cons.ConsignmentValidationError, status=422)
        for kwargs in (
                {'limit': 0}, {'offset': -1},
                {'consignment_id': 'bad-id'}, {'action': 'deleted'}):
            self.assert_safe_error(
                lambda values=kwargs: store.list_events(TENANT_A, **values),
                cons.ConsignmentValidationError, status=422)


class TenantIsolationTests(ConsignmentBase):
    def test_strict_tenant_isolation_same_ids_labels_and_statuses(self):
        ids = DeterministicIds([FIXED_ID_A, FIXED_ID_A])
        store = self.make_store(now=FakeClock([T0]), id_generator=ids)
        a = store.create_consignment(TENANT_A, **valid_args())
        b = store.create_consignment(TENANT_B, **valid_args())
        self.assertEqual(a['consignment_id'], FIXED_ID_A)
        self.assertEqual(b['consignment_id'], FIXED_ID_A)
        self.assertEqual((a['tenant_id'], b['tenant_id']),
                         (TENANT_A, TENANT_B))
        self.assertEqual(store.get_consignment(TENANT_A, FIXED_ID_A), a)
        self.assertEqual(store.get_consignment(TENANT_B, FIXED_ID_A), b)
        self.assertEqual(store.list_consignments(TENANT_A)['count'], 1)
        self.assertEqual(store.list_consignments(TENANT_B)['count'], 1)
        store.mark_in_transit(TENANT_A, FIXED_ID_A, at=T0)
        self.assertEqual(store.get_consignment(
            TENANT_A, FIXED_ID_A)['status'], 'in_transit')
        self.assertEqual(store.get_consignment(
            TENANT_B, FIXED_ID_A)['status'], 'booked')
        self.assert_safe_error(
            lambda: store.update_status(TENANT_B, FIXED_ID_A, 'delivered'),
            cons.ConsignmentStateError, status=409)
        store.mark_delivered(TENANT_A, FIXED_ID_A, at=T0)
        self.assertEqual(store.get_consignment(
            TENANT_B, FIXED_ID_A)['status'], 'booked')
        self.assertEqual(store.list_events(TENANT_A)[0]['tenant_id'], TENANT_A)
        self.assertEqual(store.list_events(TENANT_B)[0]['tenant_id'], TENANT_B)
        self.assertEqual(len(store.list_events(TENANT_A)), 3)
        self.assertEqual(len(store.list_events(TENANT_B)), 1)
        self.assertEqual(store.status_summary(TENANT_A)['delivered'], 1)
        self.assertEqual(store.status_summary(TENANT_B)['booked'], 1)
        self.assert_safe_error(
            lambda: store.update_status(TENANT_B, 'cgn_' + 'f' * 24,
                                        'cancelled'),
            cons.ConsignmentNotFoundError, status=404)
        self.assertIsNone(store.get_consignment(
            TENANT_A, 'cgn_' + 'f' * 24))
        self.assertEqual(store.list_consignments('ten_a384_unknown')['count'], 0)
        self.assertEqual(store.list_events('ten_a384_unknown'), [])
        self.assertEqual(store.status_summary('ten_a384_unknown')['total'], 0)


class PersistenceTriggersTests(ConsignmentBase):
    def test_persistence_private_triggers_schema_hygiene_and_ast_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            private_dir = Path(tmp) / 'nested' / 'consignments'
            path = private_dir / 'consignments.sqlite3'
            with cons.PilotConsignmentRegistry(
                    path, now=FakeClock([T0]),
                    id_generator=DeterministicIds()) as store:
                created = store.create_consignment(
                    TENANT_A, **valid_args(actor=SECRET_ASSIGNMENT))
                moved = store.mark_in_transit(
                    TENANT_A, created['consignment_id'], actor='dispatcher',
                    at=T0 + timedelta(minutes=10))
                self.assertEqual(created['created_by'], cons.REDACTED)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(private_dir.stat().st_mode & 0o777, 0o700)
            raw_bytes = path.read_bytes()
            self.assertNotIn(SECRET_MARKER.encode('ascii'), raw_bytes)
            self.assertNotIn(SECRET_ASSIGNMENT.encode('ascii'), raw_bytes)
            with sqlite3.connect(path) as db:
                tables = {row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' "
                    "AND name NOT LIKE 'sqlite_%'")}
                self.assertEqual(tables, {'pilot_consignments',
                                           'pilot_consignment_events'})
                columns = {row[1] for row in db.execute(
                    'PRAGMA table_info(pilot_consignments)')}
                event_columns = {row[1] for row in db.execute(
                    'PRAGMA table_info(pilot_consignment_events)')}
                self.assertTrue({
                    'tenant_id', 'consignment_id', 'consignment_label',
                    'origin_site_label', 'destination_site_label',
                    'cargo_label', 'mass_kg', 'volume_litres',
                    'carrier_label', 'vehicle_label', 'status', 'due_at',
                    'created_at', 'created_by', 'updated_at', 'updated_by',
                    'status_changed_at', 'delivered_at', 'cancelled_at',
                    'revision'} <= columns)
                self.assertTrue({
                    'event_id', 'tenant_id', 'consignment_id', 'action',
                    'actor', 'at', 'detail'} <= event_columns)
                for forbidden in (
                        'price', 'cost', 'currency', 'customer', 'email',
                        'phone', 'contact', 'recipient', 'message', 'note',
                        'tracking_url', 'gps', 'telematics', 'secret',
                        'token', 'password'):
                    self.assertNotIn(forbidden, columns)
                    self.assertNotIn(forbidden, event_columns)
            reopened = cons.PilotConsignmentRegistry(
                path, now=FakeClock([T0]))
            self.addCleanup(reopened.close)
            self.assertEqual(reopened.get_consignment(
                TENANT_A, created['consignment_id']), moved)
            history = reopened.list_events(TENANT_A)
            self.assertEqual([item['action'] for item in history],
                             ['created', 'status_changed'])
            self.assertEqual(history[0]['actor'], cons.REDACTED)
            self.assertEqual(reopened.list_history(TENANT_A), history)
            self.assertEqual(reopened.list_audit(TENANT_A), history)
            self.assertEqual(reopened.consignment_history(TENANT_A), history)
            self.assertNotIn(SECRET_MARKER, json.dumps(
                [moved, history], sort_keys=True, default=str))
            tamper = [
                ('DELETE FROM pilot_consignments WHERE tenant_id=?',
                 (TENANT_A,)),
                ('UPDATE pilot_consignments SET mass_kg=? WHERE tenant_id=?',
                 ('1', TENANT_A)),
                ('UPDATE pilot_consignments SET status=? WHERE tenant_id=?',
                 ('delivered', TENANT_A)),
                ('UPDATE pilot_consignments SET status=?, revision=revision+1 '
                 'WHERE tenant_id=?', ('booked', TENANT_A)),
                ('UPDATE pilot_consignment_events SET actor=? WHERE tenant_id=?',
                 ('tamper', TENANT_A)),
                ('DELETE FROM pilot_consignment_events WHERE tenant_id=?',
                 (TENANT_A,)),
            ]
            with sqlite3.connect(path) as db:
                for sql, params in tamper:
                    with self.assertRaises(sqlite3.DatabaseError):
                        db.execute(sql, params)
                db.rollback()
                self.assertEqual(db.execute(
                    'SELECT COUNT(*) FROM pilot_consignments WHERE tenant_id=?',
                    (TENANT_A,)).fetchone()[0], 1)
                self.assertEqual(db.execute(
                    'SELECT COUNT(*) FROM pilot_consignment_events '
                    'WHERE tenant_id=?', (TENANT_A,)).fetchone()[0], 2)
                row = db.execute(
                    'SELECT status, mass_kg, revision FROM pilot_consignments '
                    'WHERE tenant_id=?', (TENANT_A,)).fetchone()
                self.assertEqual(tuple(row), ('in_transit', '12500.5', 2))
            self.assertEqual(reopened.get_consignment(
                TENANT_A, created['consignment_id']), moved)

        source = Path(cons.__file__).read_text(encoding='utf-8')
        tree = ast.parse(source)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split('.')[0]
                                for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split('.')[0])
        self.assertLessEqual(imported, {
            '__future__', 'datetime', 'decimal', 'json', 'math', 'os',
            'pathlib', 're', 'secrets', 'sqlite3', 'threading', 'time',
            'unicodedata', 'tenant_auth'})
        for forbidden in ('urllib', 'requests', 'socket', 'httpx', 'aiohttp'):
            self.assertNotIn(forbidden, source)
        self.assertEqual(cons.CONSIGNMENT_SOURCE,
                         'caller_supplied_synthetic')


class ClockQuotaStorageTests(ConsignmentBase):
    def test_clock_forms_explicit_at_quota_generator_paths_and_closed(self):
        for clock_value, label in (
                (T0, 'datetime'), (T0.timestamp(), 'epoch'),
                ('2026-12-22T00:00:00Z', 'iso')):
            store = cons.PilotConsignmentRegistry(
                ':memory:', now=FakeClock([clock_value]),
                id_generator=DeterministicIds())
            self.addCleanup(store.close)
            record = store.create_consignment(TENANT_A, **valid_args())
            self.assertEqual(record['created_at'], iso(T0), label)
            self.assertEqual(record['updated_at'], iso(T0), label)
            self.assertEqual(record['status_changed_at'], iso(T0), label)
            self.assertEqual(store.list_events(TENANT_A)[0]['at'], iso(T0))
        explicit_tz = timezone(timedelta(hours=8))
        explicit = datetime(2026, 12, 22, 8, 0, 0, tzinfo=explicit_tz)
        for at_value in (explicit, explicit.isoformat(), explicit.timestamp()):
            store = self.make_store(now=lambda: (_ for _ in ()).throw(
                RuntimeError('bad clock')))
            record = store.create_consignment(
                TENANT_A, **valid_args(at=at_value))
            self.assertEqual(record['created_at'], iso(T0))
            self.assertEqual(store.get_consignment(
                TENANT_A, record['consignment_id'], at=at_value), record)
            moved = store.update_status(
                TENANT_A, record['consignment_id'], 'in_transit',
                at=at_value)
            self.assertEqual(moved['status_changed_at'], iso(T0))
        for bad_value in (None, True, 'not-a-time', math.nan, math.inf,
                          T0.replace(tzinfo=None)):
            store = cons.PilotConsignmentRegistry(
                ':memory:', now=FakeClock([bad_value]))
            self.addCleanup(store.close)
            self.assert_safe_error(
                lambda s=store: s.create_consignment(TENANT_A, **valid_args()),
                cons.ConsignmentValidationError, status=422)
            record = store.create_consignment(
                TENANT_A, **valid_args(at=T0))
            self.assertEqual(record['created_at'], iso(T0))
            self.assert_safe_error(
                lambda s=store: s.get_consignment(
                    TENANT_A, record['consignment_id']),
                cons.ConsignmentValidationError, status=422)
        raising = cons.PilotConsignmentRegistry(
            ':memory:', now=lambda: (_ for _ in ()).throw(RuntimeError('bad')))
        self.addCleanup(raising.close)
        self.assert_safe_error(
            lambda: raising.create_consignment(TENANT_A, **valid_args()),
            cons.ConsignmentValidationError, status=422)
        self.assertEqual(raising.list_consignments(
            TENANT_A, at=T0)['count'], 0)

        limited = self.make_store(
            now=FakeClock([T0]), id_generator=DeterministicIds(),
            max_consignments_per_tenant=2)
        first = limited.create_consignment(TENANT_A, **valid_args())
        second = limited.create_consignment(
            TENANT_A, **valid_args(cargo_label='Synthetic Cargo Two'))
        events_before = limited.list_events(TENANT_A)
        self.assert_safe_error(
            lambda: limited.create_consignment(
                TENANT_A, **valid_args(cargo_label='Synthetic Cargo Three')),
            cons.ConsignmentLimitError, status=409)
        self.assertEqual(limited.list_consignments(TENANT_A, at=T0)['count'], 2)
        self.assertEqual(limited.list_events(TENANT_A), events_before)
        self.assertEqual(limited.get_consignment(
            TENANT_A, first['consignment_id']), first)
        self.assertEqual(limited.get_consignment(
            TENANT_A, second['consignment_id']), second)
        b_first = limited.create_consignment(TENANT_B, **valid_args())
        self.assertEqual((b_first['tenant_id'], b_first['status']),
                         (TENANT_B, 'booked'))
        duplicate_store = self.make_store(
            now=FakeClock([T0]), id_generator=DeterministicIds())
        dup_first = duplicate_store.create_consignment(
            TENANT_A, **valid_args())
        self.assert_safe_error(
            lambda: duplicate_store.create_consignment(
                TENANT_A, **valid_args(),
                consignment_id=dup_first['consignment_id']),
            cons.ConsignmentConflictError, status=409)
        self.assertEqual(
            len(duplicate_store.list_consignments(TENANT_A, at=T0)['items']), 1)
        bad_gen = self.make_store(
            now=FakeClock([T0]),
            id_generator=lambda prefix: (_ for _ in ()).throw(RuntimeError('x')))
        self.assert_safe_error(
            lambda: bad_gen.create_consignment(TENANT_A, **valid_args()),
            cons.ConsignmentValidationError, status=422)
        self.assertEqual(bad_gen.list_consignments(TENANT_A, at=T0)['count'], 0)
        wrong_prefix = self.make_store(
            now=FakeClock([T0]),
            id_generator=lambda prefix: 'wrong_' + 'b' * 24)
        self.assert_safe_error(
            lambda: wrong_prefix.create_consignment(TENANT_A, **valid_args()),
            cons.ConsignmentValidationError, status=422)
        collision = self.make_store(
            now=FakeClock([T0]),
            id_generator=DeterministicIds([FIXED_ID_A, FIXED_ID_A, FIXED_ID_B]))
        first_collision = collision.create_consignment(TENANT_A, **valid_args())
        self.assertEqual(first_collision['consignment_id'], FIXED_ID_A)
        second_collision = collision.create_consignment(
            TENANT_A, **valid_args(cargo_label='Synthetic Cargo Collision'))
        self.assertEqual(second_collision['consignment_id'], FIXED_ID_B)
        always_duplicate = self.make_store(
            now=FakeClock([T0]), id_generator=lambda prefix: FIXED_ID_A)
        self.assertEqual(always_duplicate.create_consignment(
            TENANT_A, **valid_args())['consignment_id'], FIXED_ID_A)
        self.assert_safe_error(
            lambda: always_duplicate.create_consignment(
                TENANT_A, **valid_args(cargo_label='Synthetic Duplicate')),
            cons.ConsignmentStorageError, status=503)
        self.assertEqual(always_duplicate.list_consignments(
            TENANT_A, at=T0)['count'], 1)

        closed = self.make_store(now=FakeClock([T0]))
        closed.close()
        closed.close()
        for operation in (
                lambda: closed.create_consignment(TENANT_A, **valid_args()),
                lambda: closed.get_consignment(TENANT_A, FIXED_ID_A),
                lambda: closed.list_consignments(TENANT_A, at=T0),
                lambda: closed.overdue_consignments(TENANT_A, at=T0),
                lambda: closed.status_summary(TENANT_A, at=T0),
                lambda: closed.update_status(TENANT_A, FIXED_ID_A, 'cancelled'),
                lambda: closed.list_events(TENANT_A)):
            self.assert_safe_error(operation, cons.ConsignmentStorageError,
                                   status=503)
        for kwargs in ({'now': 'x'}, {'id_generator': 'x'},
                       {'max_consignments_per_tenant': 0},
                       {'max_consignments_per_tenant': True},
                       {'max_consignments_per_tenant':
                        cons.HARD_MAX_CONSIGNMENTS_PER_TENANT + 1}):
            self.assert_safe_error(
                lambda values=kwargs: cons.PilotConsignmentRegistry(
                    ':memory:', **values), cons.ConsignmentError)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            symlink = root / 'cons-link'
            target = root / 'target'
            target.write_text('synthetic', encoding='utf-8')
            symlink.symlink_to(target)
            blocker = root / 'not-dir'
            blocker.write_text('synthetic', encoding='utf-8')
            for bad_path in ('', root, symlink, blocker / 'c.sqlite3'):
                self.assert_safe_error(
                    lambda value=bad_path: cons.PilotConsignmentRegistry(
                        value, now=FakeClock([T0])),
                    cons.ConsignmentStorageError, status=503)


if __name__ == '__main__':
    unittest.main()
