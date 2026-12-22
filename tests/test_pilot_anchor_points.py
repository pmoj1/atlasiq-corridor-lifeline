"""A421 deterministic synthetic tests for the pilot anchor point registry.

Disposable temp SQLite files under the SSD TMPDIR, injected deterministic
clock/id generator and synthetic tenant/anchor/type/site/location labels and
caller-supplied inspection-due date/warning values only. No real anchor,
inspection, certification, load test, safety/compliance/regulatory claim,
people, personal data, customers, prices, secrets, provider/network/email/
deployment calls or external sources are used.
"""
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, datetime, timedelta, timezone
import io
import json
from pathlib import Path
import re
import smtplib
import socket
import sqlite3
import stat
import tempfile
import unittest
from unittest import mock
import urllib.request

from corridor_lifeline.pilot_anchor_points import (
    ANCHOR_POINTS_TABLE,
    ANCHOR_POINT_ID_BYTES,
    ANCHOR_POINT_ID_PATTERN,
    ANCHOR_POINT_ID_PREFIX,
    ANCHOR_POINT_STATUSES,
    DEFAULT_LIST_LIMIT,
    DEFAULT_MAX_ANCHOR_POINTS_PER_TENANT,
    DEFAULT_WARNING_WINDOW_DAYS,
    DUE_STATES,
    EVENTS_TABLE,
    EVENT_ACTIONS,
    HARD_MAX_ANCHOR_POINTS_PER_TENANT,
    LEGAL_TRANSITIONS,
    MAX_ACTOR_CHARS,
    MAX_LABEL_CHARS,
    MAX_LIST_LIMIT,
    MAX_LIST_OFFSET,
    MAX_LOCATION_LABEL_CHARS,
    MAX_TENANT_ID_LENGTH,
    MAX_WARNING_WINDOW_DAYS,
    RECORD_SOURCE,
    REDACTED,
    PilotAnchorPointRegistry,
    AnchorPointConflictError,
    AnchorPointError,
    AnchorPointLimitError,
    AnchorPointNotFoundError,
    AnchorPointPIIError,
    AnchorPointRegistry,
    AnchorPointSecretError,
    AnchorPointStateError,
    AnchorPointStorageError,
    AnchorPointStore,
    AnchorPointValidationError,
    PilotAnchorPointStore,
    evaluate_anchor_point_due,
)

T0 = 1_800_000_000.0
TENANT_A = 'ten_a421_alpha'
TENANT_B = 'ten_a421_bravo'
TENANT_C = 'ten_a421_charlie'
ANCHOR_ID_ONE = 'anp_' + '0' * 23 + '1'
ANCHOR_ID_TWO = 'anp_' + '0' * 23 + '2'
SECRET_SENTINEL = 'SYNTHETIC-A421-SECRET-5b2c'
PII_EMAIL = 'synthetic.person@example.test'
PII_PHONE = '+61 400 000 000'
ANCHOR_RE = re.compile(ANCHOR_POINT_ID_PATTERN)
ANCHOR_KEYS = {
    'anchor_point_id', 'tenant_id', 'anchor_label', 'anchor_type_label',
    'site_label', 'location_label', 'inspection_due_date',
    'warning_window_days', 'status', 'is_in_service', 'is_quarantined',
    'is_retired', 'days_until_due', 'is_overdue', 'is_due_today',
    'is_due_soon', 'is_due_or_overdue', 'due_state', 'evaluated_at',
    'revision', 'created_by', 'created_at', 'updated_by', 'updated_at',
    'status_changed_by', 'status_changed_at', 'quarantined_at', 'retired_at',
    'record_source', 'caller_supplied_only', 'real_inspection_verified',
    'certification_claimed', 'compliance_or_regulatory_claim',
    'external_calls',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'anchor_point_id', 'action', 'actor', 'at',
    'detail',
}
CREATED_DETAIL_KEYS = {
    'anchor_label', 'anchor_type_label', 'site_label', 'location_label',
    'inspection_due_date', 'warning_window_days', 'status', 'revision',
}


def iso_from_epoch(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat(
        timespec='microseconds')


class AnchorPointBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / 'vault' / 'anchor_points.sqlite3'
        self.clock = [T0]
        self._sequence = 0

        def next_id(prefix):
            self._sequence += 1
            return prefix + '%024x' % self._sequence

        self.registry = PilotAnchorPointRegistry(
            self.path, now=lambda: self.clock[0], id_generator=next_id)
        self.addCleanup(self.registry.close)

    def advance(self, seconds):
        self.clock[0] += seconds

    def create(self, *, tenant=TENANT_A, anchor_label='anchor-synth-01',
               anchor_type_label='concrete-deadman-synth',
               site_label='site-synth-north',
               location_label='level-2-bay-a',
               inspection_due_date='2027-01-20', warning_window_days=7,
               status='in_service', actor='tenant-admin-actor',
               anchor_point_id=None, at=None, **kwargs):
        params = {
            'anchor_label': anchor_label,
            'anchor_type_label': anchor_type_label,
            'site_label': site_label,
            'location_label': location_label,
            'inspection_due_date': inspection_due_date,
            'warning_window_days': warning_window_days,
            'status': status,
            'actor': actor,
            'anchor_point_id': anchor_point_id,
            'at': at,
        }
        params.update(kwargs)
        return self.registry.create_anchor_point(tenant, **params)

    def events(self, tenant=TENANT_A, **kwargs):
        return self.registry.list_events(tenant, **kwargs)

    def db_dump(self):
        with sqlite3.connect(self.path) as db:
            tables = [row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name")]
            rows = {}
            for table in tables:
                rows[table] = db.execute(
                    'SELECT * FROM ' + table).fetchall()
        return tables, json.dumps(rows, sort_keys=True, default=str)


class AnchorPointCreationTests(AnchorPointBase):
    def test_create_anchor_point_fields_defaults_events_aliases_constants(self):
        created = self.registry.create_anchor_point(
            TENANT_A,
            anchor_label='  Anchor-Synth-01  ',
            anchor_type_label='  Concrete-Deadman-Synth  ',
            site_label='  Site-Synth-North  ',
            location_label='  Level-2-Bay-A  ',
            inspection_due_date=date(2027, 1, 20),
            warning_window_days=7, actor='admin-actor-01')
        self.assertEqual(set(created), ANCHOR_KEYS)
        self.assertRegex(created['anchor_point_id'], ANCHOR_RE)
        self.assertEqual(created['anchor_point_id'], ANCHOR_ID_ONE)
        self.assertEqual(created['tenant_id'], TENANT_A)
        self.assertEqual(created['anchor_label'], 'Anchor-Synth-01')
        self.assertEqual(created['anchor_type_label'],
                         'Concrete-Deadman-Synth')
        self.assertEqual(created['site_label'], 'Site-Synth-North')
        self.assertEqual(created['location_label'], 'Level-2-Bay-A')
        self.assertEqual(created['inspection_due_date'], '2027-01-20')
        self.assertEqual(created['warning_window_days'], 7)
        self.assertEqual(created['status'], 'in_service')
        self.assertTrue(created['is_in_service'])
        self.assertFalse(created['is_quarantined'])
        self.assertFalse(created['is_retired'])
        self.assertEqual(created['days_until_due'], 5)
        self.assertFalse(created['is_overdue'])
        self.assertFalse(created['is_due_today'])
        self.assertTrue(created['is_due_soon'])
        self.assertTrue(created['is_due_or_overdue'])
        self.assertEqual(created['due_state'], 'due_soon')
        self.assertEqual(created['evaluated_at'], iso_from_epoch(T0))
        self.assertEqual(created['revision'], 1)
        self.assertEqual(created['created_by'], 'admin-actor-01')
        self.assertEqual(created['created_at'], iso_from_epoch(T0))
        self.assertEqual(created['updated_by'], 'admin-actor-01')
        self.assertEqual(created['updated_at'], iso_from_epoch(T0))
        self.assertEqual(created['status_changed_by'], 'admin-actor-01')
        self.assertEqual(created['status_changed_at'], iso_from_epoch(T0))
        for key in ('quarantined_at', 'retired_at'):
            self.assertIsNone(created[key])
        self.assertEqual(created['record_source'], RECORD_SOURCE)
        self.assertTrue(created['caller_supplied_only'])
        self.assertFalse(created['real_inspection_verified'])
        self.assertFalse(created['certification_claimed'])
        self.assertFalse(created['compliance_or_regulatory_claim'])
        self.assertEqual(created['external_calls'], 0)
        self.assertEqual(self.registry.get_anchor_point(
            TENANT_A, ANCHOR_ID_ONE), created)
        self.assertEqual(self.registry.list_anchor_points(TENANT_A), {
            'items': [created], 'count': 1,
            'evaluated_at': iso_from_epoch(T0)})
        self.assertIsNone(self.registry.get_anchor_point(
            TENANT_A, 'anp_' + 'f' * 24))
        events = self.events()
        self.assertEqual(events['count'], 1)
        event = events['items'][0]
        self.assertEqual(set(event), EVENT_KEYS)
        self.assertEqual(event['event_id'], 1)
        self.assertEqual(event['tenant_id'], TENANT_A)
        self.assertEqual(event['anchor_point_id'], ANCHOR_ID_ONE)
        self.assertEqual(event['action'], 'created')
        self.assertEqual(event['actor'], 'admin-actor-01')
        self.assertEqual(event['at'], iso_from_epoch(T0))
        self.assertEqual(set(event['detail']), CREATED_DETAIL_KEYS)
        self.assertEqual(event['detail'], {
            'anchor_label': 'Anchor-Synth-01',
            'anchor_type_label': 'Concrete-Deadman-Synth',
            'site_label': 'Site-Synth-North',
            'location_label': 'Level-2-Bay-A',
            'inspection_due_date': '2027-01-20',
            'warning_window_days': 7,
            'status': 'in_service',
            'revision': 1,
        })
        for forbidden in ('price', 'currency', 'cost', 'customer', 'email',
                          'phone', 'address', 'password', 'token', 'cookie',
                          'licence', 'certificate', 'deleted_at'):
            self.assertNotIn(forbidden, json.dumps(created).lower())
        self.assertEqual({path.name for path in self.path.parent.iterdir()},
                         {'anchor_points.sqlite3'})

        self.advance(30)
        defaults = self.registry.create_anchor_point(
            TENANT_A, anchor_label='anchor-synth-02',
            anchor_type_label='beam-clamp-synth',
            site_label='site-synth-south', inspection_due_date='2027-03-01',
            actor=None)
        self.assertEqual(defaults['anchor_point_id'], ANCHOR_ID_TWO)
        self.assertIsNone(defaults['location_label'])
        self.assertEqual(defaults['warning_window_days'],
                         DEFAULT_WARNING_WINDOW_DAYS)
        self.assertEqual(defaults['days_until_due'], 45)
        self.assertEqual(defaults['due_state'], 'not_due')
        self.assertFalse(defaults['is_due_or_overdue'])
        self.assertEqual(defaults['created_by'], 'system')
        self.assertEqual(defaults['evaluated_at'], iso_from_epoch(T0 + 30))
        explicit = self.create(
            anchor_label='anchor-synth-03', inspection_due_date='2027-01-10',
            warning_window_days=0, anchor_point_id='anp_' + '0' * 23 + '9')
        self.assertEqual(explicit['anchor_point_id'],
                         'anp_' + '0' * 23 + '9')
        self.assertEqual(explicit['days_until_due'], -5)
        self.assertTrue(explicit['is_overdue'])
        self.assertEqual(explicit['due_state'], 'overdue')
        self.assertEqual(ANCHOR_POINT_STATUSES,
                         ('in_service', 'quarantined', 'retired'))
        self.assertEqual(LEGAL_TRANSITIONS, {
            'in_service': ('quarantined', 'retired'),
            'quarantined': ('in_service', 'retired'),
            'retired': (),
        })
        self.assertEqual(DUE_STATES,
                         ('not_due', 'due_soon', 'due_today', 'overdue'))
        self.assertEqual(EVENT_ACTIONS, ('created', 'status_changed'))
        self.assertEqual(ANCHOR_POINT_ID_PREFIX, 'anp_')
        self.assertEqual(ANCHOR_POINT_ID_BYTES, 12)
        self.assertEqual(RECORD_SOURCE, 'caller_supplied_synthetic')
        self.assertEqual(MAX_WARNING_WINDOW_DAYS, 3650)
        self.assertEqual(DEFAULT_LIST_LIMIT, 200)
        self.assertEqual(MAX_LIST_LIMIT, 500)
        self.assertEqual(MAX_LIST_OFFSET, 100000)
        self.assertEqual(DEFAULT_MAX_ANCHOR_POINTS_PER_TENANT, 5000)
        self.assertEqual(HARD_MAX_ANCHOR_POINTS_PER_TENANT, 20000)
        self.assertEqual(REDACTED, '[REDACTED]')
        self.assertIs(AnchorPointRegistry, PilotAnchorPointRegistry)
        self.assertIs(PilotAnchorPointStore, PilotAnchorPointRegistry)
        self.assertIs(AnchorPointStore, PilotAnchorPointRegistry)
        self.assertTrue(issubclass(AnchorPointSecretError,
                                   AnchorPointValidationError))
        self.assertTrue(issubclass(AnchorPointPIIError,
                                   AnchorPointValidationError))
        self.assertEqual(AnchorPointNotFoundError.status, 404)
        self.assertEqual(AnchorPointStorageError.status, 503)

    def test_explicit_duplicate_and_same_id_other_tenant(self):
        created = self.create(anchor_point_id=ANCHOR_ID_ONE)
        events_before = self.events()['count']
        with self.assertRaises(AnchorPointConflictError) as caught:
            self.create(anchor_point_id=ANCHOR_ID_ONE,
                        anchor_label='duplicate-' + SECRET_SENTINEL)
        self.assertEqual(
            str(caught.exception), 'Anchor point record already exists')
        self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.events()['count'], events_before)
        other = self.create(
            tenant=TENANT_B, anchor_point_id=ANCHOR_ID_ONE,
            anchor_label='anchor-synth-01', site_label='site-synth-north')
        self.assertEqual(other['anchor_point_id'], ANCHOR_ID_ONE)
        self.assertEqual(other['tenant_id'], TENANT_B)
        self.assertEqual(self.registry.list_anchor_points(
            TENANT_A)['count'], 1)
        self.assertEqual(self.registry.list_anchor_points(
            TENANT_B)['count'], 1)
        self.assertEqual(self.events(TENANT_A)['count'], 1)
        self.assertEqual(self.events(TENANT_B)['count'], 1)
        self.assertEqual(created['status'], 'in_service')

    def test_validation_secret_pii_free_no_mutation_and_extra_fields(self):
        baseline = self.create()
        dump_before = self.db_dump()
        events_before = self.events()['count']
        bad_calls = [
            {'tenant': None}, {'tenant': ''}, {'tenant': ' bad'},
            {'tenant': 'ten ant'},
            {'tenant': 'x' * (MAX_TENANT_ID_LENGTH + 1)},
            {'tenant': 'token:abc'}, {'tenant': PII_EMAIL},
            {'anchor_label': None}, {'anchor_label': ''},
            {'anchor_label': '   '}, {'anchor_label': 42},
            {'anchor_label': 'x' * (MAX_LABEL_CHARS + 1)},
            {'anchor_label': 'bad\x00control'},
            {'anchor_label': 'bad\x1fcontrol'},
            {'anchor_label': 'bad\x7fcontrol'},
            {'anchor_label': 'password=' + SECRET_SENTINEL},
            {'anchor_label': 'Bearer ' + SECRET_SENTINEL},
            {'anchor_label': 'sk-' + 'A' * 24},
            {'anchor_label': PII_EMAIL}, {'anchor_label': PII_PHONE},
            {'anchor_type_label': None}, {'anchor_type_label': ''},
            {'anchor_type_label': '   '}, {'anchor_type_label': 7},
            {'anchor_type_label': 'x' * (MAX_LABEL_CHARS + 1)},
            {'anchor_type_label': 'bad\ncontrol'},
            {'anchor_type_label': 'token=' + SECRET_SENTINEL},
            {'anchor_type_label': PII_EMAIL},
            {'anchor_type_label': PII_PHONE},
            {'site_label': None}, {'site_label': ''}, {'site_label': '   '},
            {'site_label': 7},
            {'site_label': 'x' * (MAX_LABEL_CHARS + 1)},
            {'site_label': 'bad\x00control'},
            {'site_label': 'secret=' + SECRET_SENTINEL},
            {'site_label': PII_EMAIL}, {'site_label': PII_PHONE},
            {'location_label': 7}, {'location_label': ''},
            {'location_label': '   '},
            {'location_label': 'x' * (MAX_LOCATION_LABEL_CHARS + 1)},
            {'location_label': 'bad\x00control'},
            {'location_label': 'password=' + SECRET_SENTINEL},
            {'location_label': PII_EMAIL}, {'location_label': PII_PHONE},
            {'inspection_due_date': None}, {'inspection_due_date': ''},
            {'inspection_due_date': 20270120},
            {'inspection_due_date': '2027-1-20'},
            {'inspection_due_date': '2027-02-30'},
            {'inspection_due_date': '2027-01-20 '},
            {'inspection_due_date': datetime(2027, 1, 20)},
            {'inspection_due_date': 'not-a-date'},
            {'warning_window_days': None}, {'warning_window_days': -1},
            {'warning_window_days': MAX_WARNING_WINDOW_DAYS + 1},
            {'warning_window_days': True}, {'warning_window_days': 7.0},
            {'warning_window_days': '7'},
            {'warning_window_days': 'secret:' + SECRET_SENTINEL},
            {'status': None}, {'status': ''}, {'status': 'active'},
            {'status': 'In_Service'}, {'status': 3},
            {'actor': 7}, {'actor': ''}, {'actor': '   '},
            {'actor': 'bad\x00actor'},
            {'actor': 'x' * (MAX_ACTOR_CHARS + 1)},
            {'actor': 'password=' + SECRET_SENTINEL},
            {'actor': PII_EMAIL}, {'actor': PII_PHONE},
            {'anchor_point_id': 'bad-id'}, {'anchor_point_id': 'anp_xyz'},
            {'at': '2027-01-15T08:00:00'},
            {'at': 'not-a-time'}, {'at': True},
        ]
        for call in bad_calls:
            params = dict(call)
            tenant = params.pop('tenant', TENANT_A)
            with self.subTest(call=call):
                if tenant != TENANT_A:
                    with self.assertRaises(AnchorPointValidationError
                                           ) as caught:
                        self.create(tenant=tenant)
                else:
                    with self.assertRaises(AnchorPointValidationError
                                           ) as caught:
                        self.create(**params)
                message = str(caught.exception)
                self.assertNotIn(SECRET_SENTINEL, message)
                self.assertNotIn(PII_EMAIL, message)
                self.assertNotIn(PII_PHONE, message)
                self.assertNotIn(TENANT_A, message)
                self.assertNotIn(str(self.root), message)
        self.assertEqual(self.db_dump(), dump_before)
        self.assertEqual(self.events()['count'], events_before)
        self.assertEqual(self.registry.get_anchor_point(
            TENANT_A, baseline['anchor_point_id']), baseline)
        for extra in (
                {'customer_label': 'synthetic-customer'},
                {'certificate_number': 'SYNTH-CERT-01'},
                {'load_test_result': 'synthetic'},
                {'contact_email': 'x@y.test'},
                {'price_total': 1000},
                {'note': 'synthetic free-text'}):
            with self.subTest(extra=extra):
                with self.assertRaises(AnchorPointValidationError) as caught:
                    self.create(**extra)
                self.assertEqual(
                    str(caught.exception),
                    'Unsupported fields are not accepted')
        self.assertEqual(self.db_dump(), dump_before)
        self.assertNotIn(SECRET_SENTINEL, self.db_dump()[1])


class AnchorPointDueLifecycleTests(AnchorPointBase):
    def test_due_arithmetic_boundaries_clock_and_explicit_at(self):
        self.assertEqual(evaluate_anchor_point_due(
            '2027-01-20', 3, today='2027-01-17'), {
                'days_until_due': 3,
                'is_overdue': False,
                'is_due_today': False,
                'is_due_soon': True,
                'is_due_or_overdue': True,
                'due_state': 'due_soon',
            })
        self.assertEqual(evaluate_anchor_point_due(
            '2027-01-20', 0, today='2027-01-20')['due_state'], 'due_today')
        self.assertEqual(evaluate_anchor_point_due(
            '2027-01-21', 0, today='2027-01-20')['due_state'], 'not_due')
        self.assertEqual(evaluate_anchor_point_due(
            '2027-01-21', 1, today='2027-01-20')['due_state'], 'due_soon')
        self.assertEqual(evaluate_anchor_point_due(
            '2027-01-22', 1, today='2027-01-20')['due_state'], 'not_due')
        overdue = evaluate_anchor_point_due(
            '2027-01-19', 7, today='2027-01-20')
        self.assertTrue(overdue['is_overdue'])
        self.assertTrue(overdue['is_due_or_overdue'])
        self.assertFalse(overdue['is_due_soon'])
        self.assertFalse(overdue['is_due_today'])
        self.assertEqual(overdue['days_until_due'], -1)
        with self.assertRaises(AnchorPointValidationError):
            evaluate_anchor_point_due(
                '2027-01-20', -1, today='2027-01-20')
        with self.assertRaises(AnchorPointValidationError):
            evaluate_anchor_point_due(
                '2027-01-20', 1, today=datetime(2027, 1, 20))

        record = self.create(
            anchor_label='anchor-boundary-01',
            inspection_due_date='2027-01-20', warning_window_days=3, at=T0)
        self.assertEqual(record['days_until_due'], 5)
        self.assertEqual(record['due_state'], 'not_due')
        self.assertFalse(record['is_due_or_overdue'])
        got = self.registry.get_anchor_point(
            TENANT_A, record['anchor_point_id'],
            at='2027-01-16T23:59:59.999999+00:00')
        self.assertEqual(got['days_until_due'], 4)
        self.assertEqual(got['due_state'], 'not_due')
        got = self.registry.get_anchor_point(
            TENANT_A, record['anchor_point_id'],
            at='2027-01-17T10:00:00+10:00')
        self.assertEqual(got['days_until_due'], 3)
        self.assertTrue(got['is_due_soon'])
        self.assertEqual(got['evaluated_at'],
                         '2027-01-17T00:00:00.000000+00:00')
        got = self.registry.get_anchor_point(
            TENANT_A, record['anchor_point_id'],
            at='2027-01-20T23:59:59+00:00')
        self.assertEqual(got['days_until_due'], 0)
        self.assertTrue(got['is_due_today'])
        self.assertTrue(got['is_due_soon'])
        self.assertFalse(got['is_overdue'])
        self.assertEqual(got['due_state'], 'due_today')
        got = self.registry.get_anchor_point(
            TENANT_A, record['anchor_point_id'],
            at='2027-01-21T00:00:00+00:00')
        self.assertEqual(got['days_until_due'], -1)
        self.assertTrue(got['is_overdue'])
        self.assertFalse(got['is_due_today'])
        self.assertFalse(got['is_due_soon'])
        self.assertEqual(got['due_state'], 'overdue')
        zero = self.create(
            anchor_label='anchor-zero-window',
            inspection_due_date='2027-01-15', warning_window_days=0, at=T0)
        self.assertTrue(zero['is_due_today'])
        self.assertTrue(zero['is_due_soon'])
        self.assertEqual(zero['due_state'], 'due_today')
        with self.assertRaises(AnchorPointValidationError):
            self.registry.get_anchor_point(
                TENANT_A, record['anchor_point_id'], at='2027-01-20')
        with self.assertRaises(AnchorPointValidationError):
            self.registry.list_anchor_points(TENANT_A, due='yes')

    def test_lifecycle_transitions_idempotence_events_errors_and_denial(self):
        created = self.create(anchor_point_id=ANCHOR_ID_ONE)
        with self.assertRaises(AnchorPointValidationError):
            self.registry.update_status(TENANT_A, ANCHOR_ID_ONE, 'active')
        with self.assertRaises(AnchorPointStateError) as caught:
            self.registry.update_status(
                TENANT_A, ANCHOR_ID_ONE, 'in_service')
        self.assertEqual(
            str(caught.exception),
            'Invalid anchor point status transition from '
            'in_service to in_service')
        with self.assertRaises(AnchorPointStateError) as caught:
            self.registry.quarantine_anchor_point(
                TENANT_A, ANCHOR_ID_ONE, at=T0 - 1)
        self.assertEqual(
            str(caught.exception),
            'Status change time cannot precede the previous status timestamp')
        self.assertEqual(self.events()['count'], 1)
        self.advance(10)
        quarantined = self.registry.quarantine_anchor_point(
            TENANT_A, ANCHOR_ID_ONE, actor='quarantine-actor')
        self.assertEqual(quarantined['status'], 'quarantined')
        self.assertTrue(quarantined['is_quarantined'])
        self.assertFalse(quarantined['is_in_service'])
        self.assertEqual(quarantined['revision'], 2)
        self.assertEqual(quarantined['updated_by'], 'quarantine-actor')
        self.assertEqual(quarantined['updated_at'], iso_from_epoch(T0 + 10))
        self.assertEqual(quarantined['status_changed_at'],
                         iso_from_epoch(T0 + 10))
        self.assertEqual(quarantined['quarantined_at'],
                         iso_from_epoch(T0 + 10))
        self.assertIsNone(quarantined['retired_at'])
        events = self.events()
        self.assertEqual(events['count'], 2)
        self.assertEqual(events['items'][1], {
            'event_id': 2,
            'tenant_id': TENANT_A,
            'anchor_point_id': ANCHOR_ID_ONE,
            'action': 'status_changed',
            'actor': 'quarantine-actor',
            'at': iso_from_epoch(T0 + 10),
            'detail': {
                'from_status': 'in_service',
                'to_status': 'quarantined',
                'revision': 2,
            },
        })
        self.advance(10)
        reinstated = self.registry.return_to_service(
            TENANT_A, ANCHOR_ID_ONE, actor='service-actor')
        self.assertEqual(reinstated['status'], 'in_service')
        self.assertEqual(reinstated['revision'], 3)
        self.assertEqual(reinstated['quarantined_at'],
                         iso_from_epoch(T0 + 10))
        self.assertEqual(reinstated['status_changed_at'],
                         iso_from_epoch(T0 + 20))
        with self.assertRaises(AnchorPointStateError) as caught:
            self.registry.quarantine(TENANT_A, ANCHOR_ID_ONE, at=T0 + 19)
        self.assertEqual(
            str(caught.exception),
            'Status change time cannot precede the previous status timestamp')
        self.advance(10)
        retired = self.registry.retire_anchor_point(
            TENANT_A, ANCHOR_ID_ONE, actor='retire-actor')
        self.assertEqual(retired['status'], 'retired')
        self.assertTrue(retired['is_retired'])
        self.assertEqual(retired['revision'], 4)
        self.assertEqual(retired['quarantined_at'],
                         iso_from_epoch(T0 + 10))
        self.assertEqual(retired['retired_at'], iso_from_epoch(T0 + 30))
        for target in ('in_service', 'quarantined', 'retired'):
            with self.assertRaises(AnchorPointStateError) as caught:
                self.registry.update_status(TENANT_A, ANCHOR_ID_ONE, target)
            self.assertEqual(
                str(caught.exception),
                'Invalid anchor point status transition from '
                f'retired to {target}')
        self.assertEqual(self.events()['count'], 4)

        initial_q = self.create(
            anchor_label='anchor-initial-quarantine', status='quarantined',
            anchor_point_id='anp_' + '0' * 23 + 'd')
        self.assertEqual(initial_q['status'], 'quarantined')
        self.assertEqual(initial_q['quarantined_at'],
                         initial_q['created_at'])
        self.assertIsNone(initial_q['retired_at'])
        initial_r = self.create(
            anchor_label='anchor-initial-retire', status='retired',
            anchor_point_id='anp_' + '0' * 23 + 'e')
        self.assertEqual(initial_r['status'], 'retired')
        self.assertEqual(initial_r['retired_at'],
                         initial_r['created_at'])
        with self.assertRaises(AnchorPointStateError) as caught:
            self.registry.quarantine_anchor_point(
                TENANT_A, initial_r['anchor_point_id'])
        self.assertEqual(
            str(caught.exception),
            'Invalid anchor point status transition from retired to quarantined')
        with self.assertRaises(AnchorPointValidationError) as caught:
            self.registry.update_status(
                TENANT_A, ANCHOR_ID_ONE, 'retired',
                reason='synthetic extra')
        self.assertEqual(
            str(caught.exception), 'Unsupported fields are not accepted')
        self.assertNotIn('synthetic extra', str(caught.exception))

        missing = 'anp_' + 'e' * 24
        for tenant in (TENANT_B, TENANT_C):
            for method in (self.registry.quarantine_anchor_point,
                           self.registry.reinstate_anchor_point,
                           self.registry.retire_anchor_point):
                with self.assertRaises(AnchorPointNotFoundError) as caught:
                    method(tenant, missing)
                self.assertEqual(
                    str(caught.exception), 'Anchor point record not found')
            self.assertIsNone(self.registry.get_anchor_point(
                tenant, ANCHOR_ID_ONE))
        self.assertEqual(self.events(TENANT_A)['count'], 6)
        self.assertEqual(self.events(TENANT_B)['count'], 0)


class AnchorPointListingRollupTests(AnchorPointBase):
    def test_list_filters_pagination_due_queries_and_events_history(self):
        first = self.create(
            anchor_label='Anchor-List-A', anchor_type_label='Deadman',
            site_label='Site-A', location_label='Bay-1',
            inspection_due_date='2027-01-17', warning_window_days=3,
            anchor_point_id='anp_' + '0' * 23 + 'a', at=T0)
        second = self.create(
            anchor_label='Anchor-List-B', anchor_type_label='Beam-Clamp',
            site_label='Site-A', location_label='Bay-2',
            inspection_due_date='2027-01-20', warning_window_days=7,
            anchor_point_id='anp_' + '0' * 23 + 'b', at=T0)
        self.advance(10)
        third = self.create(
            anchor_label='Anchor-List-C', anchor_type_label='Deadman',
            site_label='Site-B', location_label=None,
            inspection_due_date='2027-01-10', warning_window_days=7,
            anchor_point_id='anp_' + '0' * 23 + 'c', at=T0 + 20)
        other = self.create(
            tenant=TENANT_B, anchor_label='Anchor-List-A',
            anchor_type_label='Deadman', site_label='Site-A',
            location_label='Bay-1', inspection_due_date='2027-01-20',
            anchor_point_id='anp_' + '0' * 23 + 'd', at=T0)
        self.registry.quarantine_anchor_point(TENANT_A, second['anchor_point_id'])
        self.registry.retire_anchor_point(TENANT_A, first['anchor_point_id'])
        listing = self.registry.list_anchor_points(TENANT_A)
        self.assertEqual(listing['count'], 3)
        self.assertEqual([item['anchor_point_id'] for item in listing['items']],
                         [third['anchor_point_id'], first['anchor_point_id'],
                          second['anchor_point_id']])
        self.assertEqual(self.registry.list_anchor_points(
            TENANT_A, status='retired')['count'], 1)
        self.assertEqual(self.registry.list_anchor_points(
            TENANT_A, anchor_type_label=' beam-clamp ')['items'][0][
                'anchor_point_id'], second['anchor_point_id'])
        self.assertEqual(self.registry.list_anchor_points(
            TENANT_A, site_label='site-b')['items'][0]['anchor_point_id'],
            third['anchor_point_id'])
        self.assertEqual(self.registry.list_anchor_points(
            TENANT_A, anchor_label='anchor-list-b')['items'][0][
                'anchor_point_id'], second['anchor_point_id'])
        self.assertEqual(self.registry.list_anchor_points(
            TENANT_A, location_label='bay-2')['items'][0][
                'anchor_point_id'], second['anchor_point_id'])
        self.assertEqual(self.registry.list_anchor_points(
            TENANT_A, due=True)['count'], 3)
        self.assertEqual(self.registry.list_anchor_points(
            TENANT_A, due=False)['count'], 0)
        page = self.registry.list_anchor_points(TENANT_A, limit=1, offset=1)
        self.assertEqual(page['count'], 1)
        self.assertEqual(page['items'][0]['anchor_point_id'],
                         first['anchor_point_id'])
        self.assertEqual(self.registry.list_anchor_points(
            TENANT_A, limit=2, offset=10),
            {'items': [], 'count': 0,
             'evaluated_at': iso_from_epoch(T0 + 10)})
        self.assertEqual(self.registry.list_anchor_points(
            TENANT_C)['items'], [])
        self.assertEqual(other['tenant_id'], TENANT_B)
        due = self.registry.due_anchor_points(TENANT_A)
        self.assertEqual([item['anchor_point_id'] for item in due['items']],
                         [third['anchor_point_id'], second['anchor_point_id']])
        self.assertEqual(due['count'], 2)
        overdue = self.registry.due_anchor_points(
            TENANT_A, overdue_only=True)
        self.assertEqual([item['anchor_point_id'] for item in overdue['items']],
                         [third['anchor_point_id']])
        self.assertEqual(self.registry.list_overdue_anchor_points(
            TENANT_A)['count'], 1)
        with_retired = self.registry.due_anchor_points(
            TENANT_A, include_retired=True)
        self.assertEqual(with_retired['count'], 3)
        self.assertEqual(self.registry.inspection_due(
            TENANT_A, anchor_type_label='beam-clamp')['count'], 1)
        self.assertEqual(self.registry.list_due_anchor_points(
            TENANT_A, limit=1, offset=1)['items'][0]['anchor_point_id'],
            second['anchor_point_id'])
        for bad in (
                {'limit': 0}, {'limit': MAX_LIST_LIMIT + 1},
                {'limit': True}, {'status': 'active'}, {'due': 'yes'},
                {'offset': -1}, {'anchor_type_label': 'bad\x00label'},
                {'site_label': PII_EMAIL}, {'location_label': ''}):
            with self.assertRaises(AnchorPointValidationError):
                self.registry.list_anchor_points(TENANT_A, **bad)
        for bad in ({'overdue_only': 'yes'}, {'include_retired': 1},
                    {'limit': 0}, {'site_label': 'token=' + SECRET_SENTINEL}):
            with self.assertRaises(AnchorPointValidationError):
                self.registry.due_anchor_points(TENANT_A, **bad)

        events = self.events()
        self.assertEqual(events['count'], 5)
        self.assertEqual([item['event_id'] for item in events['items']],
                         sorted(item['event_id'] for item in events['items']))
        self.assertEqual([item['action'] for item in events['items']],
                         ['created', 'created', 'created', 'status_changed',
                          'status_changed'])
        self.assertEqual(self.events(
            anchor_point_id=second['anchor_point_id'])['count'], 2)
        self.assertEqual(self.events(action='created')['count'], 3)
        self.assertEqual(self.events(
            action='status_changed')['items'][0]['anchor_point_id'],
            second['anchor_point_id'])
        self.assertEqual(self.events(limit=2, offset=1)['items'],
                         events['items'][1:3])
        self.assertEqual(self.events(limit=2, offset=99),
                         {'items': [], 'count': 0})
        self.assertEqual(self.events(TENANT_B)['count'], 1)
        self.assertEqual(self.events(TENANT_C), {'items': [], 'count': 0})
        self.assertEqual(self.registry.list_history(TENANT_A)['count'], 5)
        self.assertEqual(self.registry.list_audit(TENANT_A)['count'], 5)
        for bad in ({'anchor_point_id': 'bad-id'}, {'action': 'deleted'},
                    {'limit': 0}, {'limit': 501}, {'offset': -1}):
            with self.assertRaises(AnchorPointValidationError):
                self.events(**bad)
        self.assertEqual(self.registry.get_anchor_point(
            TENANT_A, second['anchor_point_id'])['status'], 'quarantined')
        self.assertEqual(self.registry.get_anchor_point(
            TENANT_A, first['anchor_point_id'])['status'], 'retired')

    def test_rollups_site_type_status_filters_and_validation(self):
        a = self.create(
            anchor_label='Anchor-R1', anchor_type_label='Deadman',
            site_label='Site-North', inspection_due_date='2027-01-17',
            warning_window_days=3, anchor_point_id='anp_' + '0' * 23 + 'a',
            at=T0)
        b = self.create(
            anchor_label='Anchor-R2', anchor_type_label='Beam-Clamp',
            site_label='Site-North', inspection_due_date='2027-01-16',
            warning_window_days=1, anchor_point_id='anp_' + '0' * 23 + 'b',
            at=T0)
        c = self.create(
            anchor_label='Anchor-R3', anchor_type_label='Deadman',
            site_label='Site-South', inspection_due_date='2027-01-14',
            warning_window_days=7, anchor_point_id='anp_' + '0' * 23 + 'c',
            at=T0)
        self.registry.retire_anchor_point(TENANT_A, c['anchor_point_id'])
        self.registry.quarantine_anchor_point(TENANT_A, b['anchor_point_id'])
        site = self.registry.site_rollup(TENANT_A)
        self.assertEqual(site['tenant_id'], TENANT_A)
        self.assertEqual(site['evaluated_at'], iso_from_epoch(T0))
        self.assertEqual(site['group_by'], 'site')
        self.assertEqual(site['group_count'], 2)
        self.assertEqual(site['total_anchor_points'], 3)
        self.assertEqual(site['in_service_count'], 1)
        self.assertEqual(site['quarantined_count'], 1)
        self.assertEqual(site['retired_count'], 1)
        self.assertEqual(site['due_soon_count'], 2)
        self.assertEqual(site['due_today_count'], 0)
        self.assertEqual(site['overdue_count'], 1)
        self.assertEqual(site['due_count'], 3)
        self.assertEqual(site['groups'][0], {
            'group_key': 'site-north',
            'label': 'Site-North',
            'anchor_point_count': 2,
            'in_service_count': 1,
            'quarantined_count': 1,
            'retired_count': 0,
            'due_soon_count': 2,
            'due_today_count': 0,
            'overdue_count': 0,
            'due_count': 2,
        })
        self.assertEqual(site['groups'][1]['group_key'], 'site-south')
        self.assertEqual(site['groups'][1]['retired_count'], 1)
        self.assertEqual(site['groups'][1]['overdue_count'], 1)
        by_type = self.registry.type_rollup(TENANT_A)
        self.assertEqual(by_type['group_by'], 'anchor_type')
        self.assertEqual([group['group_key'] for group in by_type['groups']],
                         ['beam-clamp', 'deadman'])
        self.assertEqual(by_type['groups'][1]['anchor_point_count'], 2)
        by_status = self.registry.status_rollup(TENANT_A)
        self.assertEqual(by_status['group_by'], 'status')
        self.assertEqual([group['group_key'] for group in by_status['groups']],
                         ['in_service', 'quarantined', 'retired'])
        alias = self.registry.rollup(
            TENANT_A, group_by='anchor_type')
        self.assertEqual(alias['group_by'], 'anchor_type')
        filtered = self.registry.rollup_anchor_points(
            TENANT_A, group_by='anchor_type', status='in_service',
            site_label='Site-North')
        self.assertEqual(filtered['total_anchor_points'], 1)
        self.assertEqual(filtered['group_count'], 1)
        due_filtered = self.registry.summary(TENANT_A, due=True)
        self.assertEqual(due_filtered['total_anchor_points'], 3)
        later = self.registry.rollup_anchor_points(
            TENANT_A, group_by='site', at='2027-01-18T00:00:00+00:00')
        self.assertEqual(later['overdue_count'], 3)
        self.assertEqual(later['due_soon_count'], 0)
        self.assertEqual(later['due_today_count'], 0)
        self.assertEqual(self.registry.rollup_anchor_points(
            TENANT_B)['total_anchor_points'], 0)
        self.assertEqual(self.registry.rollup_anchor_points(
            TENANT_B)['groups'], [])
        for bad in ('equipment', None, 3, 'anchor_point'):
            with self.assertRaises(AnchorPointValidationError) as caught:
                self.registry.rollup_anchor_points(TENANT_A, group_by=bad)
            self.assertEqual(
                str(caught.exception),
                'group_by must be one of: site, anchor_type, status')
        self.assertEqual(a['status'], 'in_service')
        self.assertEqual(b['created_by'], 'tenant-admin-actor')

    def test_tenant_isolation_same_ids_labels_dates_and_history(self):
        record_a = self.create(
            anchor_point_id=ANCHOR_ID_ONE, anchor_label='Anchor-Shared',
            anchor_type_label='Deadman', site_label='Site-Shared',
            location_label='Bay-Shared')
        record_b = self.create(
            tenant=TENANT_B, anchor_point_id=ANCHOR_ID_ONE,
            anchor_label='Anchor-Shared', anchor_type_label='Deadman',
            site_label='Site-Shared', location_label='Bay-Shared',
            at=T0 + 1)
        self.assertEqual(record_a['tenant_id'], TENANT_A)
        self.assertEqual(record_b['tenant_id'], TENANT_B)
        self.assertEqual(record_a['anchor_point_id'], ANCHOR_ID_ONE)
        events_a = self.events(TENANT_A)
        events_b = self.events(TENANT_B)
        self.assertEqual(events_a['count'], 1)
        self.assertEqual(events_b['count'], 1)
        self.assertNotEqual(events_a['items'][0]['event_id'],
                            events_b['items'][0]['event_id'])
        self.advance(10)
        self.registry.quarantine_anchor_point(TENANT_A, ANCHOR_ID_ONE)
        self.registry.retire_anchor_point(TENANT_A, ANCHOR_ID_ONE)
        self.assertEqual(self.registry.get_anchor_point(
            TENANT_A, ANCHOR_ID_ONE)['status'], 'retired')
        still_b = self.registry.get_anchor_point(TENANT_B, ANCHOR_ID_ONE)
        self.assertEqual(still_b['status'], 'in_service')
        self.assertIsNone(still_b['quarantined_at'])
        self.assertEqual(self.events(TENANT_A)['count'], 3)
        self.assertEqual(self.events(TENANT_B)['count'], 1)
        self.registry.quarantine_anchor_point(TENANT_B, ANCHOR_ID_ONE)
        self.assertEqual(self.registry.get_anchor_point(
            TENANT_B, ANCHOR_ID_ONE)['status'], 'quarantined')
        self.assertEqual(self.events(TENANT_B)['count'], 2)
        self.assertEqual(self.events(TENANT_A)['count'], 3)
        self.assertEqual(self.registry.list_anchor_points(
            TENANT_A, site_label='site-shared')['count'], 1)
        self.assertEqual(self.registry.list_anchor_points(
            TENANT_B, site_label='site-shared')['count'], 1)
        self.assertEqual(self.registry.rollup_anchor_points(
            TENANT_A)['retired_count'], 1)
        self.assertEqual(self.registry.rollup_anchor_points(
            TENANT_B)['quarantined_count'], 1)
        with self.assertRaises(AnchorPointNotFoundError):
            self.registry.retire_anchor_point(TENANT_C, ANCHOR_ID_ONE)
        self.assertIsNone(self.registry.get_anchor_point(
            TENANT_C, ANCHOR_ID_ONE))
        self.assertEqual(self.registry.list_anchor_points(
            TENANT_C)['items'], [])
        self.assertEqual(self.registry.due_anchor_points(
            TENANT_C)['items'], [])
        self.assertEqual(self.registry.rollup_anchor_points(
            TENANT_C)['groups'], [])
        self.assertEqual(self.events(TENANT_C)['items'], [])

    def test_persistence_permissions_triggers_close_memory_caps_errors(self):
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(
            self.path.parent.stat().st_mode), 0o700)
        created = self.create(anchor_point_id=ANCHOR_ID_ONE)
        self.advance(10)
        quarantined = self.registry.quarantine_anchor_point(
            TENANT_A, ANCHOR_ID_ONE)
        self.advance(10)
        retired = self.registry.retire_anchor_point(TENANT_A, ANCHOR_ID_ONE)
        events_before = self.events()
        self.registry.close()
        self.registry.close()
        for call in (
                lambda: self.registry.get_anchor_point(TENANT_A, ANCHOR_ID_ONE),
                lambda: self.registry.list_anchor_points(TENANT_A),
                lambda: self.registry.due_anchor_points(TENANT_A),
                lambda: self.registry.rollup_anchor_points(TENANT_A),
                lambda: self.registry.list_events(TENANT_A),
                lambda: self.create(),
                lambda: self.registry.quarantine_anchor_point(
                    TENANT_A, ANCHOR_ID_ONE)):
            with self.assertRaises(AnchorPointStorageError) as caught:
                call()
            self.assertEqual(
                str(caught.exception),
                'Anchor point registry storage unavailable')
        reopened = PilotAnchorPointRegistry(
            self.path, now=lambda: self.clock[0])
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.get_anchor_point(
            TENANT_A, ANCHOR_ID_ONE), retired)
        self.assertEqual(reopened.list_events(TENANT_A), events_before)
        with sqlite3.connect(self.path) as db:
            tables = [row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name")]
            self.assertEqual(tables, [EVENTS_TABLE, ANCHOR_POINTS_TABLE])
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute('DELETE FROM ' + ANCHOR_POINTS_TABLE)
            db.rollback()
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    'UPDATE ' + ANCHOR_POINTS_TABLE +
                    " SET inspection_due_date='2027-02-02' "
                    'WHERE anchor_point_id=?', (ANCHOR_ID_ONE,))
            db.rollback()
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    'UPDATE ' + ANCHOR_POINTS_TABLE +
                    " SET anchor_label='tampered' WHERE anchor_point_id=?",
                    (ANCHOR_ID_ONE,))
            db.rollback()
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    'UPDATE ' + ANCHOR_POINTS_TABLE +
                    " SET status='in_service' WHERE anchor_point_id=?",
                    (ANCHOR_ID_ONE,))
            db.rollback()
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    'UPDATE ' + ANCHOR_POINTS_TABLE +
                    ' SET revision=revision+2 WHERE anchor_point_id=?',
                    (ANCHOR_ID_ONE,))
            db.rollback()
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    'UPDATE ' + EVENTS_TABLE +
                    " SET action='created' WHERE event_id=1")
            db.rollback()
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute('DELETE FROM ' + EVENTS_TABLE)
            db.rollback()
            self.assertEqual(db.execute(
                'SELECT COUNT(*) FROM ' + ANCHOR_POINTS_TABLE).fetchone()[0],
                1)
            self.assertEqual(db.execute(
                'SELECT COUNT(*) FROM ' + EVENTS_TABLE).fetchone()[0], 3)
        self.assertEqual(reopened.get_anchor_point(
            TENANT_A, ANCHOR_ID_ONE), retired)
        self.assertEqual(created['status'], 'in_service')
        self.assertEqual(quarantined['status'], 'quarantined')

        with PilotAnchorPointRegistry(
                ':memory:', now=lambda: T0) as memory:
            record = memory.create_anchor_point(
                TENANT_A, anchor_label='anchor-memory-01',
                anchor_type_label='deadman-memory',
                site_label='site-memory-01',
                inspection_due_date='2027-01-20',
                anchor_point_id=ANCHOR_ID_ONE)
            self.assertEqual(record['anchor_point_id'], ANCHOR_ID_ONE)
        with self.assertRaises(AnchorPointStorageError):
            memory.list_anchor_points(TENANT_A)
        other_memory = PilotAnchorPointRegistry(':memory:')
        self.addCleanup(other_memory.close)
        self.assertIsNone(other_memory.get_anchor_point(
            TENANT_A, ANCHOR_ID_ONE))

        capped = PilotAnchorPointRegistry(
            ':memory:', now=lambda: T0, max_anchor_points_per_tenant=2)
        self.addCleanup(capped.close)
        for index in range(2):
            capped.create_anchor_point(
                TENANT_A, anchor_label=f'anchor-cap-{index}',
                anchor_type_label='deadman-cap', site_label='site-cap',
                inspection_due_date='2027-01-20')
        with self.assertRaises(AnchorPointLimitError) as caught:
            capped.create_anchor_point(
                TENANT_A, anchor_label='anchor-cap-3',
                anchor_type_label='deadman-cap', site_label='site-cap',
                inspection_due_date='2027-01-20')
        self.assertEqual(
            str(caught.exception), 'Anchor point record limit reached')
        self.assertEqual(capped.list_anchor_points(TENANT_A)['count'], 2)
        self.assertEqual(capped.list_events(TENANT_A)['count'], 2)
        self.assertEqual(capped.list_anchor_points(TENANT_B)['count'], 0)

        bad_clock = PilotAnchorPointRegistry(
            ':memory:', now=lambda: 'not-a-clock')
        self.addCleanup(bad_clock.close)
        with self.assertRaises(AnchorPointValidationError) as caught:
            bad_clock.create_anchor_point(
                TENANT_A, anchor_label='anchor-clock',
                anchor_type_label='deadman-clock', site_label='site-clock',
                inspection_due_date='2027-01-20')
        self.assertEqual(
            str(caught.exception), 'Anchor point registry clock is invalid')
        self.assertEqual(bad_clock.list_anchor_points(
            TENANT_A, at=T0)['items'], [])
        bad_generator = PilotAnchorPointRegistry(
            ':memory:', now=lambda: T0,
            id_generator=lambda prefix: 'bad')
        self.addCleanup(bad_generator.close)
        with self.assertRaises(AnchorPointValidationError) as caught:
            bad_generator.create_anchor_point(
                TENANT_A, anchor_label='anchor-gen',
                anchor_type_label='deadman-gen', site_label='site-gen',
                inspection_due_date='2027-01-20')
        self.assertEqual(
            str(caught.exception), 'Anchor point id generator is invalid')
        fixed_id = 'anp_' + 'a' * 24
        collision = PilotAnchorPointRegistry(
            ':memory:', now=lambda: T0,
            id_generator=lambda prefix: fixed_id)
        self.addCleanup(collision.close)
        first = collision.create_anchor_point(
            TENANT_A, anchor_label='anchor-col-1',
            anchor_type_label='deadman-col', site_label='site-col',
            inspection_due_date='2027-01-20')
        self.assertEqual(first['anchor_point_id'], fixed_id)
        with self.assertRaises(AnchorPointStorageError) as caught:
            collision.create_anchor_point(
                TENANT_A, anchor_label='anchor-col-2',
                anchor_type_label='deadman-col', site_label='site-col',
                inspection_due_date='2027-01-20')
        self.assertEqual(
            str(caught.exception), 'Could not allocate anchor point id')
        self.assertEqual(collision.list_anchor_points(TENANT_A)['count'], 1)
        self.assertEqual(collision.list_events(TENANT_A)['count'], 1)

        for settings in (
                {'max_anchor_points_per_tenant': 0},
                {'max_anchor_points_per_tenant': True},
                {'max_anchor_points_per_tenant':
                 HARD_MAX_ANCHOR_POINTS_PER_TENANT + 1}):
            with self.assertRaises(AnchorPointValidationError):
                PilotAnchorPointRegistry(':memory:', **settings)
        with self.assertRaises(AnchorPointValidationError):
            PilotAnchorPointRegistry(None)
        with self.assertRaises(AnchorPointValidationError):
            PilotAnchorPointRegistry(':memory:', now='not-callable')
        with self.assertRaises(AnchorPointValidationError):
            PilotAnchorPointRegistry(':memory:', id_generator='no')
        symlink = self.root / 'symlink.sqlite3'
        symlink.symlink_to(self.path)
        with self.assertRaises(AnchorPointStorageError) as caught:
            PilotAnchorPointRegistry(symlink)
        self.assertEqual(
            str(caught.exception),
            'Anchor point registry storage unavailable')
        self.assertNotIn(str(self.root), str(caught.exception))


class AnchorPointSafetyTests(AnchorPointBase):
    def test_timezone_nfkc_location_optional_strict_json(self):
        plus10 = timezone(timedelta(hours=10))
        start = datetime(2027, 1, 16, 6, 30, 15, 123456, tzinfo=plus10)
        record = self.registry.create_anchor_point(
            TENANT_A, anchor_label='  Anchor-NFKC-01  ',
            anchor_type_label='  Deadman-NFKC-01  ',
            site_label='  Site-NFKC-01  ',
            location_label='  Location-NFKC-01  ',
            inspection_due_date='2027-01-20', warning_window_days=0,
            actor='actor-01', at=start)
        self.assertEqual(record['anchor_label'], 'Anchor-NFKC-01')
        self.assertEqual(record['anchor_type_label'], 'Deadman-NFKC-01')
        self.assertEqual(record['site_label'], 'Site-NFKC-01')
        self.assertEqual(record['location_label'], 'Location-NFKC-01')
        self.assertEqual(record['created_at'],
                         '2027-01-15T20:30:15.123456+00:00')
        self.assertEqual(record['evaluated_at'],
                         '2027-01-15T20:30:15.123456+00:00')
        self.assertEqual(set(record), ANCHOR_KEYS)
        self.assertIsInstance(
            json.dumps(record, sort_keys=True, allow_nan=False), str)
        events = self.events()
        self.assertEqual(events['items'][0]['at'],
                         '2027-01-15T20:30:15.123456+00:00')
        self.assertEqual(
            json.dumps(events, sort_keys=True, allow_nan=False),
            json.dumps(events, sort_keys=True, allow_nan=False))
        filtered = self.registry.list_anchor_points(
            TENANT_A, anchor_type_label='  deadman-nfkc-01  ',
            site_label='site-nfkc-01', location_label='location-nfkc-01')
        self.assertEqual(filtered['count'], 1)
        self.assertEqual(filtered['items'][0]['anchor_point_id'],
                         record['anchor_point_id'])
        for window in (0, 1, 30, MAX_WARNING_WINDOW_DAYS):
            item = self.create(
                anchor_label=f'anchor-window-{window}',
                inspection_due_date='2027-03-01',
                warning_window_days=window)
            self.assertEqual(item['warning_window_days'], window)
        no_loc = self.create(
            anchor_label='anchor-no-location', location_label=None)
        self.assertIsNone(no_loc['location_label'])

    def test_determinism_no_external_calls_logging_secrets_or_pii(self):
        def build():
            clock = [T0]
            sequence = [0]

            def next_id(prefix):
                sequence[0] += 1
                return prefix + '%024x' % sequence[0]

            registry = PilotAnchorPointRegistry(
                ':memory:', now=lambda: clock[0], id_generator=next_id)
            created = registry.create_anchor_point(
                TENANT_A, anchor_label='Anchor-Det-01',
                anchor_type_label='Deadman-Det-01',
                site_label='Site-Det-01', location_label='Bay-Det-01',
                inspection_due_date='2027-01-20', warning_window_days=3,
                actor='det-actor')
            clock[0] += 60
            quarantined = registry.quarantine_anchor_point(
                TENANT_A, created['anchor_point_id'], actor='det-actor')
            clock[0] += 60
            retired = registry.retire_anchor_point(
                TENANT_A, created['anchor_point_id'], actor='det-actor')
            return (created, quarantined, retired,
                    registry.list_events(TENANT_A),
                    registry.get_anchor_point(
                        TENANT_A, created['anchor_point_id']),
                    registry.site_rollup(TENANT_A),
                    registry.type_rollup(TENANT_A))

        def fail(*_a, **_k):
            raise AssertionError('external call attempted')

        marker = self.root / 'marker.txt'
        with mock.patch.object(socket, 'socket', fail), \
                mock.patch.object(socket, 'create_connection', fail), \
                mock.patch.object(urllib.request, 'urlopen', fail), \
                mock.patch.object(smtplib, 'SMTP', fail), \
                redirect_stdout(io.StringIO()) as out, \
                redirect_stderr(io.StringIO()) as err:
            left = build()
            right = build()
            stored = self.create()
            self.registry.quarantine_anchor_point(
                TENANT_A, stored['anchor_point_id'])
            self.registry.retire_anchor_point(
                TENANT_A, stored['anchor_point_id'])
            self.registry.get_anchor_point(TENANT_A, stored['anchor_point_id'])
            self.registry.list_anchor_points(TENANT_A)
            self.registry.due_anchor_points(TENANT_A)
            self.registry.rollup_anchor_points(TENANT_A)
            self.events(TENANT_A)
        self.assertEqual(left, right)
        self.assertEqual(out.getvalue(), '')
        self.assertEqual(err.getvalue(), '')
        self.assertFalse(marker.exists())
        self.assertEqual(left[0]['status'], 'in_service')
        self.assertEqual(left[1]['status'], 'quarantined')
        self.assertEqual(left[2]['status'], 'retired')
        self.assertEqual(left[3]['count'], 3)
        self.assertEqual(left[4], left[2])
        self.assertEqual(left[5]['total_anchor_points'], 1)
        self.assertEqual(left[5]['retired_count'], 1)
        self.assertEqual(left[6]['group_by'], 'anchor_type')

        secret = 'password=' + SECRET_SENTINEL
        for call in (
                lambda: self.create(anchor_label=secret),
                lambda: self.create(anchor_type_label=secret),
                lambda: self.create(site_label=secret),
                lambda: self.create(location_label=secret),
                lambda: self.create(tenant=secret),
                lambda: self.create(actor=secret),
                lambda: self.create(anchor_label=PII_EMAIL),
                lambda: self.create(site_label=PII_PHONE),
                lambda: self.create(location_label='bad\x00'),
                lambda: self.create(inspection_due_date='secret:bad'),
                lambda: self.create(warning_window_days=3651),
                lambda: self.create(customer='synthetic-customer'),
                lambda: self.create(certificate_number='SYNTH-CERT')):
            with self.assertRaises(AnchorPointError) as caught:
                call()
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
            self.assertNotIn(PII_EMAIL, str(caught.exception))
            self.assertNotIn(PII_PHONE, str(caught.exception))
            self.assertNotIn(str(self.root), str(caught.exception))
        tables, dump = self.db_dump()
        self.assertEqual(tables, [EVENTS_TABLE, ANCHOR_POINTS_TABLE])
        self.assertNotIn(SECRET_SENTINEL, dump)
        self.assertNotIn(SECRET_SENTINEL.lower(), dump.lower())
        self.assertNotIn(PII_EMAIL, dump)
        self.assertNotIn(PII_PHONE, dump)
        self.assertIsInstance(
            json.dumps(left[2], sort_keys=True, allow_nan=False), str)
        self.assertEqual(left[2]['record_source'], RECORD_SOURCE)
        self.assertTrue(left[2]['caller_supplied_only'])
        self.assertFalse(left[2]['real_inspection_verified'])
        self.assertFalse(left[2]['certification_claimed'])
        self.assertFalse(left[2]['compliance_or_regulatory_claim'])
        self.assertEqual(left[2]['external_calls'], 0)


if __name__ == '__main__':
    unittest.main()
