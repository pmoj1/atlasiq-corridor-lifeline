"""A395 deterministic synthetic tests for tenant waste manifest registry.

Temp SQLite/in-memory fixtures and injected clocks only; no real waste
shipments, regulatory classification/advice, customer/contact personal data,
secrets, network, GPS/telematics, provider, deployment, email or external
calls. Proves caller-supplied labels, positive bounded quantity/unit values,
draft->dispatched->received->closed lifecycle, append-only events, tenant
isolation, private storage/trigger protections and fixed secret-free errors.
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

from corridor_lifeline import pilot_waste_manifests as wm

T0 = datetime(2026, 12, 22, 0, 0, 0, tzinfo=timezone.utc)
TENANT_A = 'ten_a395_alpha'
TENANT_B = 'ten_a395_beta'
SECRET_MARKER = 'SYNTHETIC-A395-SECRET-MARKER-4c1e'
SECRET_ASSIGNMENT = 'token=' + SECRET_MARKER
EMAIL_FIXTURE = 'synthetic.person@example.test'
PHONE_FIXTURE = '+61 400 000 000'
URL_FIXTURE = 'https://example.test/synthetic'
FIXED_ID_A = 'wmf_' + 'a' * 24
FIXED_ID_B = 'wmf_' + 'b' * 24
RECORD_KEYS = {
    'manifest_id', 'tenant_id', 'waste_category_label', 'quantity', 'unit',
    'transporter_label', 'status', 'is_draft', 'is_dispatched',
    'is_received', 'is_closed', 'created_at', 'created_by', 'updated_at',
    'updated_by', 'status_changed_at', 'dispatched_at', 'received_at',
    'closed_at', 'revision', 'record_source', 'labels_only',
    'regulatory_advice', 'regulatory_classification_claim',
    'waste_tracking_feed', 'external_calls',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'manifest_id', 'action', 'actor', 'at',
    'detail',
}


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat(timespec='microseconds')


class FakeClock:
    def __init__(self, values):
        self.values = (
            list(values) if isinstance(values, (list, tuple)) else [values])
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
        'waste_category_label': '  Synthetic Category Alpha  ',
        'quantity': 1250.5,
        'unit': 'kg',
        'transporter_label': '  Synthetic Transporter 01  ',
        'actor': '  synthetic-coordinator  ',
    }
    value.update(overrides)
    return value


class WasteManifestBase(unittest.TestCase):
    def make_store(self, **kwargs):
        kwargs.setdefault('now', FakeClock([T0]))
        store = wm.PilotWasteManifestRegistry(':memory:', **kwargs)
        self.addCleanup(store.close)
        return store

    def assert_safe_error(self, operation, error_type=wm.WasteManifestError,
                          *, status=None):
        with self.assertRaises(error_type) as caught:
            operation()
        error = caught.exception
        if status is not None:
            self.assertEqual(error.status, status)
        self.assertNotIn(SECRET_MARKER, str(error))
        self.assertNotIn(SECRET_ASSIGNMENT, str(error))
        self.assertNotIn(EMAIL_FIXTURE, str(error))
        self.assertNotIn(PHONE_FIXTURE, str(error))
        self.assertNotIn(URL_FIXTURE, str(error))
        return error


class CreateValidationTests(WasteManifestBase):
    def test_create_exact_keys_labels_units_quantity_redaction_events_and_validation(self):
        store = self.make_store(
            now=FakeClock([T0]), id_generator=DeterministicIds())
        created = store.create_manifest(TENANT_A, **valid_args())
        self.assertEqual(set(created), RECORD_KEYS)
        self.assertEqual(
            (created['tenant_id'], created['manifest_id'],
             created['waste_category_label'], created['quantity'],
             created['unit'], created['transporter_label'], created['status'],
             created['is_draft'], created['is_dispatched'],
             created['is_received'], created['is_closed'], created['created_at'],
             created['created_by'], created['updated_at'],
             created['updated_by'], created['status_changed_at'],
             created['dispatched_at'], created['received_at'],
             created['closed_at'], created['revision'],
             created['record_source'], created['labels_only'],
             created['regulatory_advice'],
             created['regulatory_classification_claim'],
             created['waste_tracking_feed'], created['external_calls']),
            (TENANT_A, 'wmf_' + '0' * 23 + '1', 'Synthetic Category Alpha',
             '1250.5', 'kg', 'Synthetic Transporter 01', 'draft', True, False,
             False, False, iso(T0), 'synthetic-coordinator', iso(T0),
             'synthetic-coordinator', iso(T0), None, None, None, 1,
             'caller_supplied_synthetic', True, False, False, False, 0))
        self.assertEqual(
            store.get_manifest(TENANT_A, created['manifest_id']), created)
        events = store.list_events(TENANT_A)
        self.assertEqual(len(events), 1)
        event = events[0]
        self.assertEqual(set(event), EVENT_KEYS)
        self.assertEqual(
            (event['event_id'], event['tenant_id'], event['manifest_id'],
             event['action'], event['actor'], event['at']),
            (1, TENANT_A, created['manifest_id'], 'created',
             'synthetic-coordinator', iso(T0)))
        self.assertEqual(event['detail'], {
            'waste_category_label': 'Synthetic Category Alpha',
            'quantity': '1250.5',
            'unit': 'kg',
            'transporter_label': 'Synthetic Transporter 01',
            'status': 'draft',
            'revision': 1,
            'record_source': 'caller_supplied_synthetic',
            'labels_only': True,
            'regulatory_advice': False,
            'regulatory_classification_claim': False,
            'waste_tracking_feed': False,
            'external_calls': 0,
        })

        # Decimal canonicalization, other units and sensitive actor redaction.
        second = store.create_manifest(
            TENANT_A, **valid_args(
                waste_category_label='Synthetic Category Beta',
                quantity=Decimal('0.000500'), unit='litre',
                transporter_label='Synthetic Transporter 02',
                actor=SECRET_ASSIGNMENT))
        self.assertEqual((second['quantity'], second['unit']),
                         ('0.0005', 'litre'))
        self.assertEqual(second['created_by'], wm.REDACTED)
        self.assertEqual(store.list_events(
            TENANT_A, manifest_id=second['manifest_id'])[0]['actor'],
            wm.REDACTED)
        dumped = json.dumps(store.list_events(TENANT_A), sort_keys=True)
        self.assertNotIn(SECRET_MARKER, dumped)
        self.assertNotIn(SECRET_ASSIGNMENT, dumped)

        base = valid_args()
        before_records = store.list_manifests(TENANT_A)['count']
        before_events = len(store.list_events(TENANT_A))
        for tenant in ('', ' ten', 'ten a', 'ten\nname', 123, None,
                       'x' * (wm.MAX_TENANT_ID_LENGTH + 1),
                       SECRET_ASSIGNMENT, EMAIL_FIXTURE, PHONE_FIXTURE,
                       URL_FIXTURE):
            self.assert_safe_error(
                lambda value=tenant: store.create_manifest(value, **base),
                wm.WasteManifestValidationError, status=422)
        for key in ('waste_category_label', 'transporter_label'):
            for bad in (None, 123, '', '   ', 'bad\nlabel', 'bad\x00label',
                        'x' * (wm.MAX_LABEL_CHARS + 1),
                        SECRET_ASSIGNMENT, EMAIL_FIXTURE, PHONE_FIXTURE,
                        URL_FIXTURE, '\ud800'):
                args = dict(base)
                args[key] = bad
                self.assert_safe_error(
                    lambda kwargs=args: store.create_manifest(
                        TENANT_A, **kwargs),
                    wm.WasteManifestValidationError, status=422)
        for bad_quantity in (
                None, True, False, 0, '0', '0.0', -1, '-1', '1e3', '+1',
                ' 1', 'NaN', math.nan, math.inf, -math.inf,
                wm.MAX_QUANTITY + Decimal('1'),
                Decimal('0.0000001'), '0.0000001', [], {}):
            self.assert_safe_error(
                lambda value=bad_quantity: store.create_manifest(
                    TENANT_A, **valid_args(quantity=value)),
                wm.WasteManifestValidationError, status=422)
        for bad_unit in (None, '', 'KG', 'kg ', 'tonnes', 'unknown', 123,
                         True):
            self.assert_safe_error(
                lambda value=bad_unit: store.create_manifest(
                    TENANT_A, **valid_args(unit=value)),
                wm.WasteManifestValidationError, status=422)
        for bad_actor in (123, '', '   ', 'bad\nactor', 'a\x00actor',
                          'a' * (wm.MAX_ACTOR_CHARS + 1)):
            self.assert_safe_error(
                lambda value=bad_actor: store.create_manifest(
                    TENANT_A, **valid_args(actor=value)),
                wm.WasteManifestValidationError, status=422)
        for bad_id in ('', 'wmf_1', 'WMF_' + 'a' * 24, 123):
            self.assert_safe_error(
                lambda value=bad_id: store.create_manifest(
                    TENANT_A, **base, manifest_id=value),
                wm.WasteManifestValidationError, status=422)
        for extra in (
                {'price': 100}, {'cost': '1'}, {'currency': 'AUD'},
                {'customer': 'x'}, {'contact': SECRET_ASSIGNMENT},
                {'email': EMAIL_FIXTURE}, {'phone': PHONE_FIXTURE},
                {'licence': 'x'}, {'regulator': 'x'},
                {'classification': 'hazardous'}, {'advice': 'dispose'},
                {'tracking_url': 'x'}, {'gps': '1,2'},
                {'manifest_note': 'x'}, {'hazardous': True}):
            self.assert_safe_error(
                lambda values=extra: store.create_manifest(
                    TENANT_A, **base, **values),
                wm.WasteManifestValidationError, status=422)
        self.assertEqual(store.list_manifests(TENANT_A)['count'],
                         before_records)
        self.assertEqual(len(store.list_events(TENANT_A)), before_events)
        self.assertEqual(store.list_manifests(TENANT_B)['items'], [])


class LifecycleTests(WasteManifestBase):
    def test_linear_lifecycle_illegal_transitions_events_and_terminal_closed(self):
        store = self.make_store(
            now=FakeClock([T0]), id_generator=DeterministicIds())
        first = store.create_manifest(TENANT_A, **valid_args())
        mid = first['manifest_id']
        for target in ('draft', 'received', 'closed'):
            self.assert_safe_error(
                lambda value=target: store.update_status(
                    TENANT_A, mid, value),
                wm.WasteManifestStateError, status=409)
        self.assertEqual(store.get_manifest(TENANT_A, mid), first)
        self.assertEqual(len(store.list_events(TENANT_A)), 1)

        dispatched = store.dispatch_manifest(
            TENANT_A, mid, actor='dispatcher', at=T0 + timedelta(hours=1))
        self.assertEqual(
            (dispatched['status'], dispatched['is_draft'],
             dispatched['is_dispatched'], dispatched['is_received'],
             dispatched['is_closed'], dispatched['dispatched_at'],
             dispatched['received_at'], dispatched['closed_at'],
             dispatched['revision'], dispatched['updated_by'],
             dispatched['updated_at'], dispatched['status_changed_at']),
            ('dispatched', False, True, False, False,
             iso(T0 + timedelta(hours=1)), None, None, 2, 'dispatcher',
             iso(T0 + timedelta(hours=1)), iso(T0 + timedelta(hours=1))))
        for target in ('draft', 'dispatched', 'closed'):
            self.assert_safe_error(
                lambda value=target: store.update_status(TENANT_A, mid, value),
                wm.WasteManifestStateError, status=409)
        received = store.receive_manifest(
            TENANT_A, mid, actor='receiver', at=T0 + timedelta(hours=2))
        self.assertEqual(
            (received['status'], received['is_received'],
             received['dispatched_at'], received['received_at'],
             received['closed_at'], received['revision'],
             received['updated_by']),
            ('received', True, iso(T0 + timedelta(hours=1)),
             iso(T0 + timedelta(hours=2)), None, 3, 'receiver'))
        for target in ('draft', 'dispatched', 'received'):
            self.assert_safe_error(
                lambda value=target: store.update_status(TENANT_A, mid, value),
                wm.WasteManifestStateError, status=409)
        closed = store.close_manifest(
            TENANT_A, mid, actor='closer', at=T0 + timedelta(hours=3))
        self.assertEqual(
            (closed['status'], closed['is_closed'], closed['is_received'],
             closed['dispatched_at'], closed['received_at'],
             closed['closed_at'], closed['revision'], closed['updated_by'],
             closed['updated_at'], closed['status_changed_at']),
            ('closed', True, False, iso(T0 + timedelta(hours=1)),
             iso(T0 + timedelta(hours=2)), iso(T0 + timedelta(hours=3)), 4,
             'closer', iso(T0 + timedelta(hours=3)),
             iso(T0 + timedelta(hours=3))))
        before_terminal = store.get_manifest(TENANT_A, mid)
        event_count = len(store.list_events(TENANT_A))
        for target in ('draft', 'dispatched', 'received', 'closed'):
            self.assert_safe_error(
                lambda value=target: store.update_status(TENANT_A, mid, value),
                wm.WasteManifestStateError, status=409)
        self.assertEqual(store.get_manifest(TENANT_A, mid), before_terminal)
        self.assertEqual(len(store.list_events(TENANT_A)), event_count)

        events = store.list_events(TENANT_A, manifest_id=mid)
        self.assertEqual(
            [item['action'] for item in events],
            ['created', 'status_changed', 'status_changed', 'status_changed'])
        self.assertEqual(events[1]['detail'], {
            'from_status': 'draft', 'to_status': 'dispatched', 'revision': 2})
        self.assertEqual(events[2]['detail'], {
            'from_status': 'dispatched', 'to_status': 'received',
            'revision': 3})
        self.assertEqual(events[3]['detail'], {
            'from_status': 'received', 'to_status': 'closed', 'revision': 4})
        self.assertEqual(
            [(item['actor'], item['at']) for item in events[1:]],
            [('dispatcher', iso(T0 + timedelta(hours=1))),
             ('receiver', iso(T0 + timedelta(hours=2))),
             ('closer', iso(T0 + timedelta(hours=3)))])
        self.assertEqual(
            store.list_events(TENANT_A, action='status_changed')[0]['detail'],
            {'from_status': 'draft', 'to_status': 'dispatched',
             'revision': 2})

        # Sensitive actor redaction on transition.
        second = store.create_manifest(
            TENANT_A, **valid_args(
                waste_category_label='Synthetic Category Beta'))
        moved = store.dispatch_manifest(
            TENANT_A, second['manifest_id'], actor=SECRET_ASSIGNMENT)
        self.assertEqual(moved['updated_by'], wm.REDACTED)
        self.assertEqual(store.list_events(
            TENANT_A,
            manifest_id=second['manifest_id'])[-1]['actor'], wm.REDACTED)
        self.assertNotIn(SECRET_MARKER, json.dumps(
            store.list_events(TENANT_A), sort_keys=True))
        for bad_status in (None, '', 'Draft', 'shipped', 123):
            self.assert_safe_error(
                lambda value=bad_status: store.update_status(
                    TENANT_A, second['manifest_id'], value),
                wm.WasteManifestValidationError, status=422)
        not_found = self.assert_safe_error(
            lambda: store.update_status(
                TENANT_A, 'wmf_' + 'f' * 24, 'dispatched'),
            wm.WasteManifestNotFoundError, status=404)
        self.assertEqual(str(not_found), 'Waste manifest not found')
        self.assert_safe_error(
            lambda: store.dispatch_manifest(TENANT_B, mid),
            wm.WasteManifestNotFoundError, status=404)


class QueryIsolationTests(WasteManifestBase):
    def test_listing_filters_order_summary_events_aliases_and_tenant_isolation(self):
        ids = DeterministicIds([
            FIXED_ID_A, FIXED_ID_B, 'wmf_' + 'c' * 24, 'wmf_' + 'd' * 24])
        store = self.make_store(now=FakeClock([T0]), id_generator=ids)
        m1 = store.create_manifest(
            TENANT_A, **valid_args(
                waste_category_label='Synthetic Category Alpha',
                transporter_label='Synthetic Transporter 01',
                quantity='10', unit='kg', at=T0 + timedelta(minutes=1)))
        m2 = store.create_manifest(
            TENANT_A, **valid_args(
                waste_category_label='Synthetic Category Beta',
                transporter_label='Synthetic Transporter 02',
                quantity='2.5', unit='tonne', at=T0 + timedelta(minutes=2)))
        store.dispatch_manifest(TENANT_A, m2['manifest_id'],
                                at=T0 + timedelta(minutes=3))
        m3 = store.create_manifest(
            TENANT_A, **valid_args(
                waste_category_label='Synthetic Category Alpha',
                transporter_label='Synthetic Transporter 03',
                quantity='7', unit='litre', at=T0 + timedelta(minutes=4)))
        store.dispatch_manifest(TENANT_A, m3['manifest_id'],
                                at=T0 + timedelta(minutes=5))
        store.receive_manifest(TENANT_A, m3['manifest_id'],
                               at=T0 + timedelta(minutes=6))
        m4 = store.create_manifest(
            TENANT_A, **valid_args(
                waste_category_label='Synthetic Category Gamma',
                transporter_label='Synthetic Transporter 01',
                quantity='9', unit='item', at=T0 + timedelta(minutes=7)))
        store.dispatch_manifest(TENANT_A, m4['manifest_id'],
                                at=T0 + timedelta(minutes=8))
        store.receive_manifest(TENANT_A, m4['manifest_id'],
                               at=T0 + timedelta(minutes=9))
        store.close_manifest(TENANT_A, m4['manifest_id'],
                             at=T0 + timedelta(minutes=10))
        self.assertEqual(
            (m1['manifest_id'], m2['manifest_id'], m3['manifest_id'],
             m4['manifest_id']),
            (FIXED_ID_A, FIXED_ID_B, 'wmf_' + 'c' * 24, 'wmf_' + 'd' * 24))

        listing = store.list_manifests(TENANT_A)
        self.assertEqual(set(listing), {'items', 'count'})
        self.assertEqual(listing['count'], 4)
        self.assertEqual(
            [item['manifest_id'] for item in listing['items']],
            [m4['manifest_id'], m3['manifest_id'], m2['manifest_id'],
             m1['manifest_id']])
        self.assertEqual(
            store.list_manifests(TENANT_A, status='dispatched')['items'],
            [store.get_manifest(TENANT_A, m2['manifest_id'])])
        self.assertEqual(
            store.list_manifests(TENANT_A, status='draft')['items'], [m1])
        self.assertEqual(
            store.list_manifests(TENANT_A, status='closed')['items'],
            [store.get_manifest(TENANT_A, m4['manifest_id'])])
        self.assertEqual(
            [item['manifest_id'] for item in store.list_manifests(
                TENANT_A, waste_category_label='  synthetic category alpha  '
            )['items']],
            [m3['manifest_id'], m1['manifest_id']])
        self.assertEqual(
            store.list_manifests(
                TENANT_A, waste_category_label='Synthetic Category Beta')[
                    'items'],
            [store.get_manifest(TENANT_A, m2['manifest_id'])])
        self.assertEqual(
            [item['manifest_id'] for item in store.list_manifests(
                TENANT_A, transporter_label='synthetic transporter 01')[
                    'items']],
            [m4['manifest_id'], m1['manifest_id']])
        self.assertEqual(
            store.list_manifests(TENANT_A, unit='kg')['items'], [m1])
        self.assertEqual(
            store.list_manifests(
                TENANT_A, status='dispatched', unit='tonne')['items'],
            [store.get_manifest(TENANT_A, m2['manifest_id'])])
        page = store.list_manifests(TENANT_A, limit=2, offset=1)
        self.assertEqual(
            [item['manifest_id'] for item in page['items']],
            [m3['manifest_id'], m2['manifest_id']])
        self.assertEqual(page['count'], 2)
        self.assertEqual(
            store.list_manifests(TENANT_A, limit=1, offset=5),
            {'items': [], 'count': 0})
        self.assertEqual(store.status_summary(TENANT_A), {
            'tenant_id': TENANT_A, 'total': 4, 'draft': 1,
            'dispatched': 1, 'received': 1, 'closed': 1})

        events = store.list_events(TENANT_A)
        self.assertEqual(len(events), 10)
        self.assertEqual(
            [item['event_id'] for item in events], list(range(1, 11)))
        self.assertEqual(
            [item['manifest_id'] for item in events],
            [m1['manifest_id'], m2['manifest_id'], m2['manifest_id'],
             m3['manifest_id'], m3['manifest_id'], m3['manifest_id'],
             m4['manifest_id'], m4['manifest_id'], m4['manifest_id'],
             m4['manifest_id']])
        self.assertEqual(len(store.list_events(TENANT_A, action='created')), 4)
        m3_events = store.list_events(TENANT_A, manifest_id=m3['manifest_id'])
        self.assertEqual(
            [item['action'] for item in m3_events],
            ['created', 'status_changed', 'status_changed'])
        self.assertEqual(
            [item['event_id'] for item in store.list_events(
                TENANT_A, limit=2, offset=3)],
            [4, 5])
        self.assertEqual(store.list_events(TENANT_A, action='created',
                                           limit=2, offset=1),
                         [events[1], events[3]])
        self.assertEqual(store.list_history(TENANT_A), events)
        self.assertEqual(store.list_audit(TENANT_A), events)

        # Strict tenant isolation, including same explicit id/labels/status.
        other = store.create_manifest(
            TENANT_B, **valid_args(
                manifest_id=FIXED_ID_A,
                waste_category_label='Synthetic Category Alpha',
                transporter_label='Synthetic Transporter 01',
                quantity='10', unit='kg', at=T0 + timedelta(minutes=11)))
        self.assertEqual(
            (other['tenant_id'], other['manifest_id'], other['status']),
            (TENANT_B, FIXED_ID_A, 'draft'))
        store.dispatch_manifest(
            TENANT_A, m1['manifest_id'], at=T0 + timedelta(minutes=12))
        self.assertEqual(store.get_manifest(
            TENANT_A, FIXED_ID_A)['status'], 'dispatched')
        self.assertEqual(store.get_manifest(
            TENANT_B, FIXED_ID_A), other)
        self.assertEqual(store.status_summary(TENANT_A)['dispatched'], 2)
        self.assertEqual(store.status_summary(TENANT_B), {
            'tenant_id': TENANT_B, 'total': 1, 'draft': 1,
            'dispatched': 0, 'received': 0, 'closed': 0})
        self.assertEqual(len(store.list_events(TENANT_A)), 11)
        self.assertEqual(len(store.list_events(TENANT_B)), 1)
        self.assertEqual(store.list_events(TENANT_B)[0]['tenant_id'], TENANT_B)
        self.assert_safe_error(
            lambda: store.close_manifest(TENANT_B, FIXED_ID_A),
            wm.WasteManifestStateError, status=409)
        self.assertEqual(store.get_manifest(TENANT_B, FIXED_ID_A), other)
        self.assertIsNone(store.get_manifest(TENANT_A, 'wmf_' + 'f' * 24))
        self.assert_safe_error(
            lambda: store.update_status(
                TENANT_B, 'wmf_' + 'f' * 24, 'dispatched'),
            wm.WasteManifestNotFoundError, status=404)
        self.assertEqual(store.list_manifests('ten_a395_unknown')['count'], 0)
        self.assertEqual(store.list_events('ten_a395_unknown'), [])
        self.assertEqual(store.status_summary('ten_a395_unknown'), {
            'tenant_id': 'ten_a395_unknown', 'total': 0, 'draft': 0,
            'dispatched': 0, 'received': 0, 'closed': 0})
        for kwargs in (
                {'status': 'loaded'}, {'limit': 0}, {'limit': True},
                {'offset': -1}, {'offset': wm.MAX_LIST_OFFSET + 1},
                {'waste_category_label': SECRET_ASSIGNMENT},
                {'transporter_label': ''}, {'transporter_label': EMAIL_FIXTURE},
                {'unit': 'KG'}):
            self.assert_safe_error(
                lambda values=kwargs: store.list_manifests(
                    TENANT_A, **values),
                wm.WasteManifestValidationError, status=422)
        for kwargs in (
                {'limit': 0}, {'offset': -1}, {'manifest_id': 'bad-id'},
                {'action': 'deleted'}):
            self.assert_safe_error(
                lambda values=kwargs: store.list_events(TENANT_A, **values),
                wm.WasteManifestValidationError, status=422)


class PersistenceTriggersTests(WasteManifestBase):
    def test_persistence_private_perms_triggers_schema_hygiene_and_ast_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            private_dir = Path(tmp) / 'nested' / 'waste-manifests'
            path = private_dir / 'waste_manifests.sqlite3'
            with wm.PilotWasteManifestRegistry(
                    path, now=FakeClock([T0]),
                    id_generator=DeterministicIds()) as store:
                created = store.create_manifest(
                    TENANT_A, **valid_args(
                        quantity='125.250000', actor=SECRET_ASSIGNMENT))
                self.assertEqual(created['created_by'], wm.REDACTED)
                store.dispatch_manifest(
                    TENANT_A, created['manifest_id'], actor='dispatcher',
                    at=T0 + timedelta(minutes=10))
                received = store.receive_manifest(
                    TENANT_A, created['manifest_id'], actor='receiver',
                    at=T0 + timedelta(minutes=20))
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(private_dir.stat().st_mode & 0o777, 0o700)
            raw_bytes = path.read_bytes()
            self.assertNotIn(SECRET_MARKER.encode('ascii'), raw_bytes)
            self.assertNotIn(SECRET_ASSIGNMENT.encode('ascii'), raw_bytes)
            self.assertNotIn(EMAIL_FIXTURE.encode('ascii'), raw_bytes)
            with sqlite3.connect(path) as db:
                tables = {row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' "
                    "AND name NOT LIKE 'sqlite_%'")}
                self.assertEqual(tables, {
                    'pilot_waste_manifests', 'pilot_waste_manifest_events'})
                columns = {row[1] for row in db.execute(
                    'PRAGMA table_info(pilot_waste_manifests)')}
                event_columns = {row[1] for row in db.execute(
                    'PRAGMA table_info(pilot_waste_manifest_events)')}
                self.assertTrue({
                    'tenant_id', 'manifest_id', 'waste_category_label',
                    'waste_category_key', 'quantity', 'unit',
                    'transporter_label', 'transporter_key', 'status',
                    'created_at', 'created_by', 'updated_at', 'updated_by',
                    'status_changed_at', 'dispatched_at', 'received_at',
                    'closed_at', 'revision'} <= columns)
                self.assertTrue({
                    'event_id', 'tenant_id', 'manifest_id', 'action',
                    'actor', 'at', 'detail'} <= event_columns)
                for forbidden in (
                        'price', 'cost', 'currency', 'customer', 'email',
                        'phone', 'contact', 'address', 'licence', 'license',
                        'recipient', 'message', 'note', 'notes', 'regulatory',
                        'classification', 'advice', 'waste_code', 'tracking_url',
                        'gps', 'telematics', 'secret', 'token', 'password'):
                    self.assertNotIn(forbidden, columns)
                    self.assertNotIn(forbidden, event_columns)
            reopened = wm.PilotWasteManifestRegistry(
                path, now=FakeClock([T0]))
            self.addCleanup(reopened.close)
            self.assertEqual(reopened.get_manifest(
                TENANT_A, created['manifest_id']), received)
            history = reopened.list_events(TENANT_A)
            self.assertEqual(
                [item['action'] for item in history],
                ['created', 'status_changed', 'status_changed'])
            self.assertEqual(history[0]['actor'], wm.REDACTED)
            self.assertEqual(reopened.list_history(TENANT_A), history)
            self.assertEqual(reopened.list_audit(TENANT_A), history)
            self.assertNotIn(SECRET_MARKER, json.dumps(
                [received, history], sort_keys=True, default=str))
            tamper = [
                ('DELETE FROM pilot_waste_manifests WHERE tenant_id=?',
                 (TENANT_A,)),
                ('UPDATE pilot_waste_manifests SET waste_category_label=? '
                 'WHERE tenant_id=?', ('tamper', TENANT_A)),
                ('UPDATE pilot_waste_manifests SET transporter_label=? '
                 'WHERE tenant_id=?', ('tamper', TENANT_A)),
                ('UPDATE pilot_waste_manifests SET quantity=? '
                 'WHERE tenant_id=?', ('999', TENANT_A)),
                ('UPDATE pilot_waste_manifests SET unit=? WHERE tenant_id=?',
                 ('item', TENANT_A)),
                ('UPDATE pilot_waste_manifests SET status=?, '
                 'revision=revision+1 WHERE tenant_id=?',
                 ('draft', TENANT_A)),
                ('UPDATE pilot_waste_manifests SET status=? '
                 'WHERE tenant_id=?', ('closed', TENANT_A)),
                ('UPDATE pilot_waste_manifests SET status=?, '
                 'revision=revision+1 WHERE tenant_id=?',
                 ('received', TENANT_A)),
                ('UPDATE pilot_waste_manifests SET revision=revision+1 '
                 'WHERE tenant_id=?', (TENANT_A,)),
                ('UPDATE pilot_waste_manifest_events SET actor=? '
                 'WHERE tenant_id=?', ('tamper', TENANT_A)),
                ('DELETE FROM pilot_waste_manifest_events WHERE tenant_id=?',
                 (TENANT_A,)),
            ]
            with sqlite3.connect(path) as db:
                for sql, params in tamper:
                    with self.assertRaises(sqlite3.DatabaseError):
                        db.execute(sql, params)
                db.rollback()
                self.assertEqual(db.execute(
                    'SELECT COUNT(*) FROM pilot_waste_manifests '
                    'WHERE tenant_id=?', (TENANT_A,)).fetchone()[0], 1)
                self.assertEqual(db.execute(
                    'SELECT COUNT(*) FROM pilot_waste_manifest_events '
                    'WHERE tenant_id=?', (TENANT_A,)).fetchone()[0], 3)
                row = db.execute(
                    'SELECT status, waste_category_label, quantity, unit, '
                    'revision FROM pilot_waste_manifests WHERE tenant_id=?',
                    (TENANT_A,)).fetchone()
                self.assertEqual(
                    tuple(row), ('received', 'Synthetic Category Alpha',
                                 '125.25', 'kg', 3))
            self.assertEqual(reopened.get_manifest(
                TENANT_A, created['manifest_id']), received)

        source = Path(wm.__file__).read_text(encoding='utf-8')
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
        self.assertEqual(wm.RECORD_SOURCE, 'caller_supplied_synthetic')
        self.assertEqual(wm.STATUSES,
                         ('draft', 'dispatched', 'received', 'closed'))
        self.assertEqual(wm.LEGAL_TRANSITIONS, {
            'draft': ('dispatched',), 'dispatched': ('received',),
            'received': ('closed',), 'closed': ()})
        self.assertEqual(wm.UNITS, ('kg', 'tonne', 'litre', 'm3', 'item'))
        self.assertIs(wm.PilotWasteManifestRegistry, wm.PilotWasteManifestStore)
        self.assertIs(wm.PilotWasteManifestRegistry, wm.WasteManifestRegistry)
        self.assertIs(wm.PilotWasteManifestRegistry, wm.WasteManifestStore)


class ClockQuotaStorageTests(WasteManifestBase):
    def test_clock_forms_explicit_at_quota_id_generator_paths_and_closed(self):
        for clock_value, label in (
                (T0, 'datetime'), (T0.timestamp(), 'epoch'),
                ('2026-12-22T00:00:00Z', 'iso')):
            store = wm.PilotWasteManifestRegistry(
                ':memory:', now=FakeClock([clock_value]),
                id_generator=DeterministicIds())
            self.addCleanup(store.close)
            record = store.create_manifest(TENANT_A, **valid_args())
            self.assertEqual(record['created_at'], iso(T0), label)
            self.assertEqual(record['updated_at'], iso(T0), label)
            self.assertEqual(record['status_changed_at'], iso(T0), label)
            self.assertEqual(store.list_events(TENANT_A)[0]['at'], iso(T0))
        explicit_tz = timezone(timedelta(hours=8))
        explicit = datetime(2026, 12, 22, 8, 0, 0, tzinfo=explicit_tz)
        for at_value in (explicit, explicit.isoformat(), explicit.timestamp()):
            store = self.make_store(now=lambda: (_ for _ in ()).throw(
                RuntimeError('bad clock')))
            record = store.create_manifest(
                TENANT_A, **valid_args(at=at_value))
            self.assertEqual(record['created_at'], iso(T0))
            self.assertEqual(record['status_changed_at'], iso(T0))
            moved = store.update_status(
                TENANT_A, record['manifest_id'], 'dispatched', at=at_value)
            self.assertEqual(moved['dispatched_at'], iso(T0))
            received = store.update_status(
                TENANT_A, record['manifest_id'], 'received', at=at_value)
            self.assertEqual(received['received_at'], iso(T0))
            closed = store.close_manifest(
                TENANT_A, record['manifest_id'], at=at_value)
            self.assertEqual(closed['closed_at'], iso(T0))
            self.assertEqual(closed['revision'], 4)
        for bad_value in (None, True, 'not-a-time', math.nan, math.inf,
                          T0.replace(tzinfo=None)):
            store = wm.PilotWasteManifestRegistry(
                ':memory:', now=FakeClock([bad_value]))
            self.addCleanup(store.close)
            self.assert_safe_error(
                lambda s=store: s.create_manifest(TENANT_A, **valid_args()),
                wm.WasteManifestValidationError, status=422)
            record = store.create_manifest(
                TENANT_A, **valid_args(at=T0))
            self.assertEqual(record['created_at'], iso(T0))
            self.assert_safe_error(
                lambda s=store: s.dispatch_manifest(
                    TENANT_A, record['manifest_id']),
                wm.WasteManifestValidationError, status=422)
        raising = wm.PilotWasteManifestRegistry(
            ':memory:', now=lambda: (_ for _ in ()).throw(RuntimeError('bad')))
        self.addCleanup(raising.close)
        self.assert_safe_error(
            lambda: raising.create_manifest(TENANT_A, **valid_args()),
            wm.WasteManifestValidationError, status=422)
        self.assertEqual(raising.list_manifests(TENANT_A)['count'], 0)
        record = raising.create_manifest(TENANT_A, **valid_args(at=T0))
        for bad_at in (True, 'not-a-time', T0.replace(tzinfo=None),
                       math.nan, math.inf):
            self.assert_safe_error(
                lambda value=bad_at: raising.update_status(
                    TENANT_A, record['manifest_id'], 'dispatched', at=value),
                wm.WasteManifestValidationError, status=422)
        self.assertEqual(raising.get_manifest(
            TENANT_A, record['manifest_id']), record)

        limited = self.make_store(
            now=FakeClock([T0]), id_generator=DeterministicIds(),
            max_manifests_per_tenant=2)
        first = limited.create_manifest(
            TENANT_A, **valid_args(waste_category_label='Synthetic One'))
        second = limited.create_manifest(
            TENANT_A, **valid_args(waste_category_label='Synthetic Two'))
        events_before = limited.list_events(TENANT_A)
        self.assert_safe_error(
            lambda: limited.create_manifest(
                TENANT_A, **valid_args(
                    waste_category_label='Synthetic Three')),
            wm.WasteManifestLimitError, status=409)
        self.assertEqual(limited.list_manifests(TENANT_A)['count'], 2)
        self.assertEqual(limited.list_events(TENANT_A), events_before)
        self.assertEqual(limited.get_manifest(
            TENANT_A, first['manifest_id']), first)
        self.assertEqual(limited.get_manifest(
            TENANT_A, second['manifest_id']), second)
        b_first = limited.create_manifest(TENANT_B, **valid_args())
        self.assertEqual(
            (b_first['tenant_id'], b_first['status']), (TENANT_B, 'draft'))

        duplicate_store = self.make_store(
            now=FakeClock([T0]), id_generator=DeterministicIds())
        duplicate_store.create_manifest(
            TENANT_A, **valid_args(), manifest_id=FIXED_ID_A)
        self.assert_safe_error(
            lambda: duplicate_store.create_manifest(
                TENANT_A, **valid_args(), manifest_id=FIXED_ID_A),
            wm.WasteManifestConflictError, status=409)
        self.assertEqual(
            duplicate_store.list_manifests(TENANT_A)['count'], 1)
        self.assertEqual(len(duplicate_store.list_events(TENANT_A)), 1)

        bad_gen = self.make_store(
            now=FakeClock([T0]),
            id_generator=lambda prefix: (
                _ for _ in ()).throw(RuntimeError('x')))
        self.assert_safe_error(
            lambda: bad_gen.create_manifest(TENANT_A, **valid_args()),
            wm.WasteManifestValidationError, status=422)
        self.assertEqual(bad_gen.list_manifests(TENANT_A)['count'], 0)
        wrong_prefix = self.make_store(
            now=FakeClock([T0]),
            id_generator=lambda prefix: 'wrong_' + 'b' * 24)
        self.assert_safe_error(
            lambda: wrong_prefix.create_manifest(TENANT_A, **valid_args()),
            wm.WasteManifestValidationError, status=422)
        self.assertEqual(wrong_prefix.list_manifests(TENANT_A)['count'], 0)
        collision = self.make_store(
            now=FakeClock([T0]),
            id_generator=DeterministicIds([FIXED_ID_A, FIXED_ID_A, FIXED_ID_B]))
        first_collision = collision.create_manifest(
            TENANT_A, **valid_args())
        self.assertEqual(first_collision['manifest_id'], FIXED_ID_A)
        second_collision = collision.create_manifest(
            TENANT_A, **valid_args(waste_category_label='Synthetic Collision'))
        self.assertEqual(second_collision['manifest_id'], FIXED_ID_B)
        always_duplicate = self.make_store(
            now=FakeClock([T0]), id_generator=lambda prefix: FIXED_ID_A)
        self.assertEqual(always_duplicate.create_manifest(
            TENANT_A, **valid_args())['manifest_id'], FIXED_ID_A)
        self.assert_safe_error(
            lambda: always_duplicate.create_manifest(
                TENANT_A, **valid_args(
                    waste_category_label='Synthetic Duplicate')),
            wm.WasteManifestStorageError, status=503)
        self.assertEqual(
            always_duplicate.list_manifests(TENANT_A)['count'], 1)

        closed = self.make_store(now=FakeClock([T0]))
        closed.close()
        closed.close()
        for operation in (
                lambda: closed.create_manifest(TENANT_A, **valid_args()),
                lambda: closed.get_manifest(TENANT_A, FIXED_ID_A),
                lambda: closed.list_manifests(TENANT_A),
                lambda: closed.status_summary(TENANT_A),
                lambda: closed.update_status(
                    TENANT_A, FIXED_ID_A, 'dispatched'),
                lambda: closed.dispatch_manifest(TENANT_A, FIXED_ID_A),
                lambda: closed.receive_manifest(TENANT_A, FIXED_ID_A),
                lambda: closed.close_manifest(TENANT_A, FIXED_ID_A),
                lambda: closed.list_events(TENANT_A)):
            self.assert_safe_error(operation, wm.WasteManifestStorageError,
                                   status=503)
        for kwargs in ({'now': 'x'}, {'id_generator': 'x'},
                       {'max_manifests_per_tenant': 0},
                       {'max_manifests_per_tenant': True},
                       {'max_manifests_per_tenant':
                        wm.HARD_MAX_MANIFESTS_PER_TENANT + 1}):
            self.assert_safe_error(
                lambda values=kwargs: wm.PilotWasteManifestRegistry(
                    ':memory:', **values), wm.WasteManifestError)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            symlink = root / 'wm-link'
            target = root / 'target'
            target.write_text('synthetic', encoding='utf-8')
            symlink.symlink_to(target)
            blocker = root / 'not-dir'
            blocker.write_text('synthetic', encoding='utf-8')
            for bad_path in ('', root, symlink, blocker / 'wm.sqlite3'):
                self.assert_safe_error(
                    lambda value=bad_path: wm.PilotWasteManifestRegistry(
                        value, now=FakeClock([T0])),
                    wm.WasteManifestStorageError, status=503)


if __name__ == '__main__':
    unittest.main()
