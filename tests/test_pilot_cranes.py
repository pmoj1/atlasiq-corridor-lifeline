"""A410 deterministic synthetic tests for the composed pilot crane registry.

Disposable temp SQLite files under the SSD TMPDIR, injected deterministic
clock/id generator, synthetic tenant/asset/crane-type/site/unit/status labels
and caller-supplied capacity/due-date/warning values only. No real crane,
inspection, certification, load test, compliance/regulatory claim, people,
personal data, customers, prices, secrets, provider/network/email/deployment
calls or external sources are used.
"""
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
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

from corridor_lifeline.pilot_cranes import (
    CALLER_SUPPLIED_NOTICE,
    CRANE_DUE_STATES,
    CRANE_EVENTS_TABLE,
    CRANE_GROUP_BYS,
    CRANE_ID_PATTERN,
    CRANE_ID_PREFIX,
    CRANE_LEGAL_TRANSITIONS,
    CRANE_STATUSES,
    CRANE_TABLE,
    DEFAULT_LIST_LIMIT,
    DEFAULT_MAX_CRANES_PER_TENANT,
    DEFAULT_WARNING_DAYS,
    HARD_MAX_CRANES_PER_TENANT,
    MAX_ACTOR_CHARS,
    MAX_DECIMAL_PLACES,
    MAX_LABEL_CHARS,
    MAX_LIST_LIMIT,
    MAX_LIST_OFFSET,
    MAX_RATED_CAPACITY,
    MAX_TENANT_ID_LENGTH,
    MAX_UNIT_LABEL_CHARS,
    MAX_WARNING_DAYS,
    PilotCraneRegistry,
    REDACTED,
    CraneConflictError,
    CraneError,
    CraneLimitError,
    CraneNotFoundError,
    CranePIIError,
    CraneRegistry,
    CraneSecretError,
    CraneStateError,
    CraneStorageError,
    CraneStore,
    CraneValidationError,
    PilotCraneStore,
)

T0 = 1_800_000_000.0
H = 3600.0
TENANT_A = 'ten_a410_alpha'
TENANT_B = 'ten_a410_bravo'
TENANT_C = 'ten_a410_charlie'
CRANE_ID_ONE = 'lft_' + '0' * 23 + '1'
CRANE_ID_TWO = 'lft_' + '0' * 23 + '2'
SECRET_SENTINEL = 'SYNTHETIC-A410-SECRET-9a3b'
PII_EMAIL = 'synthetic.person@example.test'
PII_PHONE = '+61 400 000 000'
CRANE_RE = re.compile(CRANE_ID_PATTERN)
CRANE_KEYS = {
    'crane_id', 'tenant_id', 'asset_label', 'crane_type_label',
    'site_label', 'rated_capacity_value', 'capacity_unit_label',
    'inspection_due_date', 'warning_days', 'status', 'is_in_service',
    'is_quarantined', 'is_retired', 'days_until_due', 'is_overdue',
    'is_due_today', 'is_due_soon', 'is_due_or_overdue', 'due_state',
    'evaluated_at', 'created_at', 'created_by', 'updated_at', 'updated_by',
    'status_changed_at', 'quarantined_at', 'retired_at', 'revision',
    'record_source', 'caller_supplied_only', 'real_inspection_verified',
    'live_equipment_integration', 'caller_supplied_notice',
    'external_calls',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'crane_id', 'action', 'actor', 'at', 'detail',
}
CREATED_DETAIL_KEYS = {
    'asset_label', 'crane_type_label', 'site_label',
    'rated_capacity_value', 'capacity_unit_label', 'inspection_due_date',
    'warning_days', 'status', 'revision',
}


def iso_from_epoch(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat(
        timespec='microseconds')


class CraneBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / 'vault' / 'cranes.sqlite3'
        self.clock = [T0]
        self._sequence = 0

        def next_id(prefix):
            self._sequence += 1
            return prefix + '%024x' % self._sequence

        self.registry = PilotCraneRegistry(
            self.path, now=lambda: self.clock[0], id_generator=next_id)
        self.addCleanup(self.registry.close)

    def advance(self, seconds):
        self.clock[0] += seconds

    def create(self, *, tenant=TENANT_A,
               asset_label='crane-asset-synth-01',
               crane_type_label='mobile-crane-synth',
               site_label='site-synth-north',
               rated_capacity_value='25.5',
               capacity_unit_label='tonne',
               inspection_due_date='2027-01-20',
               warning_days=DEFAULT_WARNING_DAYS,
               actor='tenant-admin-actor', crane_id=None, at=None,
               **kwargs):
        params = {
            'asset_label': asset_label,
            'crane_type_label': crane_type_label,
            'site_label': site_label,
            'rated_capacity_value': rated_capacity_value,
            'capacity_unit_label': capacity_unit_label,
            'inspection_due_date': inspection_due_date,
            'warning_days': warning_days,
            'actor': actor,
            'crane_id': crane_id,
            'at': at,
        }
        params.update(kwargs)
        return self.registry.create_crane(tenant, **params)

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


class CraneCreationTests(CraneBase):
    def test_create_crane_fields_defaults_events_aliases_and_constants(self):
        created = self.registry.create_crane(
            TENANT_A,
            asset_label='  Crane-Asset-Synth-01  ',
            crane_type_label='  Mobile-Crane-Synth  ',
            site_label='  Site-Synth-North  ',
            rated_capacity_value=Decimal('25.5000'),
            capacity_unit_label='  tonne  ',
            inspection_due_date=date(2027, 1, 20),
            warning_days=7,
            actor='admin-actor-01')
        self.assertEqual(set(created), CRANE_KEYS)
        self.assertRegex(created['crane_id'], CRANE_RE)
        self.assertEqual(created['crane_id'], CRANE_ID_ONE)
        self.assertEqual(created['tenant_id'], TENANT_A)
        self.assertEqual(created['asset_label'], 'Crane-Asset-Synth-01')
        self.assertEqual(created['crane_type_label'], 'Mobile-Crane-Synth')
        self.assertEqual(created['site_label'], 'Site-Synth-North')
        self.assertEqual(created['rated_capacity_value'], '25.5')
        self.assertEqual(created['capacity_unit_label'], 'tonne')
        self.assertEqual(created['inspection_due_date'], '2027-01-20')
        self.assertEqual(created['warning_days'], 7)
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
        self.assertEqual(created['created_at'], iso_from_epoch(T0))
        self.assertEqual(created['created_by'], 'admin-actor-01')
        self.assertEqual(created['updated_at'], iso_from_epoch(T0))
        self.assertEqual(created['updated_by'], 'admin-actor-01')
        self.assertEqual(created['status_changed_at'], iso_from_epoch(T0))
        self.assertIsNone(created['quarantined_at'])
        self.assertIsNone(created['retired_at'])
        self.assertEqual(created['revision'], 1)
        self.assertEqual(created['record_source'],
                         'caller_supplied_synthetic')
        self.assertTrue(created['caller_supplied_only'])
        self.assertFalse(created['real_inspection_verified'])
        self.assertFalse(created['live_equipment_integration'])
        self.assertEqual(created['caller_supplied_notice'],
                         CALLER_SUPPLIED_NOTICE)
        self.assertEqual(created['external_calls'], 0)
        self.assertNotIn('equipment_id', created)
        self.assertNotIn('equipment_type_label', created)
        self.assertEqual(self.registry.get_crane(
            TENANT_A, CRANE_ID_ONE), created)
        listing = self.registry.list_cranes(TENANT_A)
        self.assertEqual(listing, {
            'items': [created], 'count': 1,
            'evaluated_at': iso_from_epoch(T0)})
        self.assertIsNone(self.registry.get_crane(
            TENANT_A, 'lft_' + 'f' * 24))
        events = self.events()
        self.assertEqual(events['count'], 1)
        event = events['items'][0]
        self.assertEqual(set(event), EVENT_KEYS)
        self.assertEqual(event['event_id'], 1)
        self.assertEqual(event['tenant_id'], TENANT_A)
        self.assertEqual(event['crane_id'], CRANE_ID_ONE)
        self.assertEqual(event['action'], 'created')
        self.assertEqual(event['actor'], 'admin-actor-01')
        self.assertEqual(event['at'], iso_from_epoch(T0))
        self.assertEqual(set(event['detail']), CREATED_DETAIL_KEYS)
        self.assertEqual(event['detail'], {
            'asset_label': 'Crane-Asset-Synth-01',
            'crane_type_label': 'Mobile-Crane-Synth',
            'site_label': 'Site-Synth-North',
            'rated_capacity_value': '25.5',
            'capacity_unit_label': 'tonne',
            'inspection_due_date': '2027-01-20',
            'warning_days': 7,
            'status': 'in_service',
            'revision': 1,
        })
        for forbidden in ('price', 'currency', 'cost', 'customer', 'email',
                          'phone', 'address', 'password', 'token', 'cookie',
                          'licence', 'certificate', 'deleted_at'):
            self.assertNotIn(forbidden, json.dumps(created).lower())
        self.assertEqual({path.name for path in self.path.parent.iterdir()},
                         {'cranes.sqlite3'})

        self.advance(30)
        defaults = self.registry.create_crane(
            TENANT_A, asset_label='crane-asset-synth-02',
            crane_type_label='tower-crane-synth',
            site_label='site-synth-south',
            rated_capacity_value=5,
            capacity_unit_label='t', inspection_due_date='2027-03-01',
            actor=None)
        self.assertEqual(defaults['crane_id'], CRANE_ID_TWO)
        self.assertEqual(defaults['rated_capacity_value'], '5')
        self.assertEqual(defaults['warning_days'], DEFAULT_WARNING_DAYS)
        self.assertEqual(defaults['days_until_due'], 45)
        self.assertEqual(defaults['due_state'], 'not_due')
        self.assertFalse(defaults['is_due_or_overdue'])
        self.assertEqual(defaults['created_by'], 'system')
        self.assertEqual(defaults['evaluated_at'],
                         iso_from_epoch(T0 + 30))
        self.assertEqual(self.events()['count'], 2)
        explicit = self.create(
            asset_label='crane-asset-synth-03',
            inspection_due_date='2027-01-10', warning_days=0,
            crane_id='lft_' + '0' * 23 + '9')
        self.assertEqual(explicit['crane_id'], 'lft_' + '0' * 23 + '9')
        self.assertEqual(explicit['days_until_due'], -5)
        self.assertTrue(explicit['is_overdue'])
        self.assertTrue(explicit['is_due_or_overdue'])
        self.assertEqual(explicit['due_state'], 'overdue')
        self.assertEqual(CRANE_STATUSES,
                         ('in_service', 'quarantined', 'retired'))
        self.assertEqual(CRANE_LEGAL_TRANSITIONS, {
            'in_service': ('quarantined', 'retired'),
            'quarantined': ('in_service', 'retired'),
            'retired': (),
        })
        self.assertEqual(CRANE_DUE_STATES,
                         ('not_due', 'due_soon', 'due_today', 'overdue'))
        self.assertEqual(CRANE_GROUP_BYS, ('site', 'crane_type', 'status'))
        self.assertEqual(CRANE_ID_PREFIX, 'lft_')
        self.assertEqual(CRANE_TABLE, 'pilot_lifting_equipment')
        self.assertEqual(CRANE_EVENTS_TABLE,
                         'pilot_lifting_equipment_events')
        self.assertEqual(MAX_RATED_CAPACITY, Decimal('1000000000'))
        self.assertEqual(MAX_DECIMAL_PLACES, 6)
        self.assertEqual(MAX_WARNING_DAYS, 3650)
        self.assertEqual(DEFAULT_MAX_CRANES_PER_TENANT, 2000)
        self.assertEqual(HARD_MAX_CRANES_PER_TENANT, 5000)
        self.assertEqual(DEFAULT_LIST_LIMIT, 200)
        self.assertEqual(MAX_LIST_LIMIT, 500)
        self.assertEqual(MAX_LIST_OFFSET, 100000)
        self.assertEqual(REDACTED, '[REDACTED]')
        self.assertIs(CraneRegistry, PilotCraneRegistry)
        self.assertIs(PilotCraneStore, PilotCraneRegistry)
        self.assertIs(CraneStore, PilotCraneRegistry)
        self.assertIs(CraneError, CraneValidationError.__mro__[1])
        self.assertTrue(issubclass(CraneSecretError, CraneValidationError))
        self.assertEqual(CraneNotFoundError.status, 404)
        self.assertEqual(CraneStorageError.status, 503)

    def test_duplicate_asset_id_and_cross_tenant_same_values(self):
        created = self.create(crane_id=CRANE_ID_ONE)
        events_before = self.events()['count']
        with self.assertRaises(CraneConflictError) as caught:
            self.create(asset_label='  CRANE-ASSET-SYNTH-01  ')
        self.assertEqual(str(caught.exception),
                         'Lifting equipment already exists')
        self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.events()['count'], events_before)
        with self.assertRaises(CraneConflictError) as caught:
            self.create(asset_label='crane-asset-other',
                        crane_id=CRANE_ID_ONE)
        self.assertEqual(str(caught.exception),
                         'Lifting equipment already exists')
        other = self.create(
            tenant=TENANT_B, asset_label='crane-asset-synth-01',
            crane_id=CRANE_ID_ONE)
        self.assertEqual(other['crane_id'], CRANE_ID_ONE)
        self.assertEqual(other['tenant_id'], TENANT_B)
        self.assertEqual(other['asset_label'], 'crane-asset-synth-01')
        self.assertEqual(other['rated_capacity_value'], '25.5')
        self.assertEqual(self.registry.list_cranes(TENANT_A)['count'], 1)
        self.assertEqual(self.registry.list_cranes(TENANT_B)['count'], 1)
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
            {'tenant': 'token:abc'},
            {'asset_label': None}, {'asset_label': ''},
            {'asset_label': '   '}, {'asset_label': 42},
            {'asset_label': 'x' * (MAX_LABEL_CHARS + 1)},
            {'asset_label': 'bad\x00control'},
            {'asset_label': 'bad\x1fcontrol'},
            {'asset_label': 'bad\x7fcontrol'},
            {'asset_label': 'password=' + SECRET_SENTINEL},
            {'asset_label': 'Bearer ' + SECRET_SENTINEL},
            {'asset_label': 'sk-' + 'A' * 24},
            {'asset_label': PII_EMAIL}, {'asset_label': PII_PHONE},
            {'crane_type_label': None}, {'crane_type_label': ''},
            {'crane_type_label': '   '}, {'crane_type_label': 7},
            {'crane_type_label': 'x' * (MAX_LABEL_CHARS + 1)},
            {'crane_type_label': 'bad\ncontrol'},
            {'crane_type_label': 'token=' + SECRET_SENTINEL},
            {'crane_type_label': PII_EMAIL},
            {'crane_type_label': PII_PHONE},
            {'site_label': None}, {'site_label': ''},
            {'site_label': '   '}, {'site_label': 7},
            {'site_label': 'x' * (MAX_LABEL_CHARS + 1)},
            {'site_label': 'bad\x00control'},
            {'site_label': 'secret=' + SECRET_SENTINEL},
            {'site_label': PII_EMAIL}, {'site_label': PII_PHONE},
            {'rated_capacity_value': None},
            {'rated_capacity_value': True},
            {'rated_capacity_value': 0},
            {'rated_capacity_value': -1},
            {'rated_capacity_value': '-1'},
            {'rated_capacity_value': '1e3'},
            {'rated_capacity_value': '1.1234567'},
            {'rated_capacity_value': '1000000000.000001'},
            {'rated_capacity_value': float('nan')},
            {'rated_capacity_value': float('inf')},
            {'rated_capacity_value': ''},
            {'rated_capacity_value': ' 1'},
            {'rated_capacity_value': []},
            {'capacity_unit_label': None},
            {'capacity_unit_label': ''},
            {'capacity_unit_label': '   '},
            {'capacity_unit_label': 7},
            {'capacity_unit_label': 'x' * (MAX_UNIT_LABEL_CHARS + 1)},
            {'capacity_unit_label': 'bad\x00control'},
            {'capacity_unit_label': 'password=' + SECRET_SENTINEL},
            {'capacity_unit_label': PII_EMAIL},
            {'capacity_unit_label': PII_PHONE},
            {'inspection_due_date': None},
            {'inspection_due_date': ''},
            {'inspection_due_date': 20270120},
            {'inspection_due_date': '2027-1-20'},
            {'inspection_due_date': '2027-02-30'},
            {'inspection_due_date': '2027-01-20 '},
            {'inspection_due_date': datetime(2027, 1, 20)},
            {'inspection_due_date': 'not-a-date'},
            {'warning_days': None}, {'warning_days': -1},
            {'warning_days': MAX_WARNING_DAYS + 1},
            {'warning_days': True}, {'warning_days': 7.0},
            {'warning_days': '7'},
            {'warning_days': 'secret:' + SECRET_SENTINEL},
            {'actor': 7}, {'actor': ''}, {'actor': '   '},
            {'actor': 'bad\x00actor'},
            {'actor': 'x' * (MAX_ACTOR_CHARS + 1)},
            {'crane_id': 'bad-id'}, {'crane_id': 'crn_' + '0' * 24},
            {'at': '2027-01-15T08:00:00'},
            {'at': 'not-a-time'}, {'at': True},
        ]
        for call in bad_calls:
            params = dict(call)
            tenant = params.pop('tenant', TENANT_A)
            with self.subTest(call=call):
                if tenant != TENANT_A:
                    with self.assertRaises(CraneValidationError) as caught:
                        self.create(tenant=tenant)
                else:
                    with self.assertRaises(CraneValidationError) as caught:
                        self.create(**params)
                message = str(caught.exception)
                self.assertNotIn(SECRET_SENTINEL, message)
                self.assertNotIn(PII_EMAIL, message)
                self.assertNotIn(PII_PHONE, message)
                self.assertNotIn(TENANT_A, message)
                self.assertNotIn(str(self.root), message)
        self.assertEqual(self.db_dump(), dump_before)
        self.assertEqual(self.events()['count'], events_before)
        self.assertEqual(self.registry.get_crane(
            TENANT_A, baseline['crane_id']), baseline)
        for extra in (
                {'customer_label': 'synthetic-customer'},
                {'certificate_number': 'SYNTH-CERT-01'},
                {'price_total': 1000},
                {'contact_email': 'x@y.test'},
                {'note': 'synthetic free-text'}):
            with self.subTest(extra=extra):
                with self.assertRaises(CraneValidationError) as caught:
                    self.create(**extra)
                self.assertEqual(
                    str(caught.exception),
                    'Unsupported fields are not accepted')
        self.assertEqual(self.db_dump(), dump_before)
        self.assertNotIn(SECRET_SENTINEL, self.db_dump()[1])


class CraneDueTests(CraneBase):
    def test_due_arithmetic_warning_boundaries_clock_and_explicit_at(self):
        record = self.create(
            asset_label='crane-boundary-01',
            inspection_due_date='2027-01-20', warning_days=3, at=T0)
        self.assertEqual(record['days_until_due'], 5)
        self.assertEqual(record['due_state'], 'not_due')
        self.assertFalse(record['is_due_soon'])
        self.assertFalse(record['is_due_or_overdue'])
        got = self.registry.get_crane(
            TENANT_A, record['crane_id'],
            at='2027-01-16T23:59:59.999999+00:00')
        self.assertEqual(got['days_until_due'], 4)
        self.assertEqual(got['due_state'], 'not_due')
        got = self.registry.get_crane(
            TENANT_A, record['crane_id'],
            at='2027-01-17T10:00:00+10:00')
        self.assertEqual(got['days_until_due'], 3)
        self.assertTrue(got['is_due_soon'])
        self.assertEqual(got['due_state'], 'due_soon')
        self.assertEqual(got['evaluated_at'],
                         '2027-01-17T00:00:00.000000+00:00')
        got = self.registry.get_crane(
            TENANT_A, record['crane_id'],
            at='2027-01-20T23:59:59+00:00')
        self.assertEqual(got['days_until_due'], 0)
        self.assertTrue(got['is_due_today'])
        self.assertTrue(got['is_due_soon'])
        self.assertFalse(got['is_overdue'])
        self.assertEqual(got['due_state'], 'due_today')
        got = self.registry.get_crane(
            TENANT_A, record['crane_id'],
            at='2027-01-21T00:00:00+00:00')
        self.assertEqual(got['days_until_due'], -1)
        self.assertFalse(got['is_due_today'])
        self.assertFalse(got['is_due_soon'])
        self.assertTrue(got['is_overdue'])
        self.assertTrue(got['is_due_or_overdue'])
        self.assertEqual(got['due_state'], 'overdue')
        zero = self.create(
            asset_label='crane-zero-window',
            inspection_due_date='2027-01-15', warning_days=0, at=T0)
        self.assertTrue(zero['is_due_today'])
        self.assertTrue(zero['is_due_soon'])
        self.assertFalse(zero['is_overdue'])
        self.assertEqual(zero['due_state'], 'due_today')
        with self.assertRaises(CraneValidationError):
            self.registry.get_crane(
                TENANT_A, record['crane_id'], at='2027-01-20')
        with self.assertRaises(CraneValidationError):
            self.registry.list_cranes(TENANT_A, at='bad-time')
        with self.assertRaises(CraneValidationError):
            self.registry.list_cranes(TENANT_A, due='yes')

    def test_lifecycle_transitions_idempotence_timestamps_events_and_denial(self):
        created = self.create(crane_id=CRANE_ID_ONE)
        with self.assertRaises(CraneValidationError):
            self.registry.update_status(TENANT_A, CRANE_ID_ONE, 'active')
        same = self.registry.update_status(TENANT_A, CRANE_ID_ONE,
                                           'in_service')
        self.assertEqual(same, created)
        self.assertEqual(self.events()['count'], 1)
        self.advance(10)
        quarantined = self.registry.quarantine_crane(
            TENANT_A, CRANE_ID_ONE, actor='quarantine-actor')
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
            'crane_id': CRANE_ID_ONE,
            'action': 'status_changed',
            'actor': 'quarantine-actor',
            'at': iso_from_epoch(T0 + 10),
            'detail': {
                'from_status': 'in_service',
                'to_status': 'quarantined',
                'revision': 2,
            },
        })
        same = self.registry.update_status(TENANT_A, CRANE_ID_ONE,
                                           'quarantined')
        self.assertEqual(same, quarantined)
        self.assertEqual(self.events()['count'], 2)
        self.advance(10)
        reinstated = self.registry.return_to_service(
            TENANT_A, CRANE_ID_ONE, actor='service-actor')
        self.assertEqual(reinstated['status'], 'in_service')
        self.assertEqual(reinstated['revision'], 3)
        self.assertEqual(reinstated['quarantined_at'],
                         iso_from_epoch(T0 + 10))
        self.assertEqual(reinstated['status_changed_at'],
                         iso_from_epoch(T0 + 20))
        self.advance(10)
        retired = self.registry.retire_crane(
            TENANT_A, CRANE_ID_ONE, actor='retire-actor')
        self.assertEqual(retired['status'], 'retired')
        self.assertTrue(retired['is_retired'])
        self.assertEqual(retired['revision'], 4)
        self.assertEqual(retired['quarantined_at'],
                         iso_from_epoch(T0 + 10))
        self.assertEqual(retired['retired_at'], iso_from_epoch(T0 + 30))
        for target in ('in_service', 'quarantined'):
            with self.assertRaises(CraneStateError) as caught:
                self.registry.update_status(
                    TENANT_A, CRANE_ID_ONE, target)
            self.assertEqual(
                str(caught.exception),
                'Retired lifting equipment cannot change status')
        same_retired = self.registry.update_status(
            TENANT_A, CRANE_ID_ONE, 'retired')
        self.assertEqual(same_retired, retired)
        self.assertEqual(self.events()['count'], 4)

        direct = self.create(
            asset_label='crane-direct-retire', crane_id='lft_' + '0' * 23 + 'd')
        retired_direct = self.registry.update_status(
            TENANT_A, direct['crane_id'], 'retired')
        self.assertEqual(retired_direct['status'], 'retired')
        self.assertEqual(retired_direct['retired_at'],
                         retired_direct['status_changed_at'])
        with self.assertRaises(CraneStateError) as caught:
            self.registry.quarantine_crane(TENANT_A, direct['crane_id'])
        self.assertEqual(str(caught.exception),
                         'Retired lifting equipment cannot change status')
        self.assertIsInstance(caught.exception, CraneStateError)
        with self.assertRaises(CraneValidationError) as caught:
            self.registry.update_status(
                TENANT_A, direct['crane_id'], 'retired',
                reason='synthetic extra')
        self.assertEqual(str(caught.exception),
                         'Unsupported fields are not accepted')
        self.assertNotIn('synthetic extra', str(caught.exception))
        missing = 'lft_' + 'e' * 24
        for tenant in (TENANT_B, TENANT_C):
            for method in (self.registry.quarantine_crane,
                           self.registry.reinstate_crane,
                           self.registry.retire_crane):
                with self.assertRaises(CraneNotFoundError) as caught:
                    method(tenant, missing)
                self.assertEqual(str(caught.exception),
                                 'Lifting equipment not found')
            self.assertIsNone(self.registry.get_crane(tenant, CRANE_ID_ONE))
            with self.assertRaises(CraneNotFoundError):
                self.registry.quarantine_crane(tenant, CRANE_ID_ONE)
        self.assertEqual(self.events(TENANT_A)['count'], 6)
        self.assertEqual(self.events(TENANT_B)['count'], 0)


class CraneListingRollupTests(CraneBase):
    def test_list_filters_pagination_due_queries_and_events_history(self):
        first = self.create(
            asset_label='Crane-List-A', crane_type_label='Tower-Crane',
            site_label='Site-A', inspection_due_date='2027-01-17',
            rated_capacity_value='10', crane_id='lft_' + '0' * 23 + 'a',
            at=T0)
        second = self.create(
            asset_label='Crane-List-B', crane_type_label='Mobile-Crane',
            site_label='Site-A', inspection_due_date='2027-01-20',
            rated_capacity_value='20', crane_id='lft_' + '0' * 23 + 'b',
            at=T0)
        self.advance(10)
        third = self.create(
            asset_label='Crane-List-C', crane_type_label='Tower-Crane',
            site_label='Site-B', inspection_due_date='2027-01-10',
            rated_capacity_value='30', crane_id='lft_' + '0' * 23 + 'c',
            at=T0 + 20)
        other = self.create(
            tenant=TENANT_B, asset_label='Crane-List-A',
            crane_type_label='Tower-Crane', site_label='Site-A',
            inspection_due_date='2027-01-20',
            crane_id='lft_' + '0' * 23 + 'd', at=T0)
        self.registry.quarantine_crane(TENANT_A, second['crane_id'])
        self.registry.retire_crane(TENANT_A, first['crane_id'])
        listing = self.registry.list_cranes(TENANT_A)
        self.assertEqual(listing['count'], 3)
        self.assertEqual([item['crane_id'] for item in listing['items']],
                         [third['crane_id'], first['crane_id'],
                          second['crane_id']])
        self.assertEqual(self.registry.list_cranes(
            TENANT_A, status='retired')['count'], 1)
        self.assertEqual(self.registry.list_cranes(
            TENANT_A, crane_type_label=' mobile-crane ')['items'][0][
                'crane_id'], second['crane_id'])
        self.assertEqual(self.registry.list_cranes(
            TENANT_A, site_label='site-b')['items'][0]['crane_id'],
            third['crane_id'])
        self.assertEqual(self.registry.list_cranes(
            TENANT_A, due=True)['count'], 3)
        self.assertEqual(self.registry.list_cranes(
            TENANT_A, due=False)['count'], 0)
        page = self.registry.list_cranes(TENANT_A, limit=1, offset=1)
        self.assertEqual(page['count'], 1)
        self.assertEqual(page['items'][0]['crane_id'], first['crane_id'])
        self.assertEqual(self.registry.list_cranes(
            TENANT_A, limit=2, offset=10),
            {'items': [], 'count': 0,
             'evaluated_at': iso_from_epoch(T0 + 10)})
        self.assertEqual(self.registry.list_cranes(TENANT_C)['items'], [])
        self.assertEqual(other['tenant_id'], TENANT_B)
        due = self.registry.list_due_cranes(TENANT_A)
        self.assertEqual([item['crane_id'] for item in due['items']],
                         [third['crane_id'], second['crane_id']])
        self.assertEqual(due['count'], 2)
        overdue = self.registry.list_due_cranes(
            TENANT_A, overdue_only=True)
        self.assertEqual([item['crane_id'] for item in overdue['items']],
                         [third['crane_id']])
        with_retired = self.registry.list_due_cranes(
            TENANT_A, include_retired=True)
        self.assertEqual(with_retired['count'], 3)
        self.assertEqual(self.registry.due_cranes(
            TENANT_A, crane_type_label='mobile-crane')['count'], 1)
        self.assertEqual(self.registry.inspection_due(
            TENANT_A, limit=1, offset=1)['items'][0]['crane_id'],
            second['crane_id'])
        for bad in (
                {'limit': 0}, {'limit': MAX_LIST_LIMIT + 1},
                {'limit': True}, {'status': 'active'},
                {'due': 'yes'}, {'offset': -1},
                {'crane_type_label': 'bad\x00label'},
                {'site_label': PII_EMAIL}):
            with self.assertRaises(CraneValidationError):
                self.registry.list_cranes(TENANT_A, **bad)
        for bad in ({'overdue_only': 'yes'}, {'include_retired': 1},
                    {'limit': 0}, {'crane_type_label': 'token=' + SECRET_SENTINEL}):
            with self.assertRaises(CraneValidationError):
                self.registry.list_due_cranes(TENANT_A, **bad)

        events = self.events()
        self.assertEqual(events['count'], 5)
        self.assertEqual([item['event_id'] for item in events['items']],
                         sorted(item['event_id'] for item in events['items']))
        self.assertEqual([item['action'] for item in events['items']],
                         ['created', 'created', 'created', 'status_changed',
                          'status_changed'])
        self.assertEqual(self.events(crane_id=second['crane_id'])['count'], 2)
        self.assertEqual(self.events(action='created')['count'], 3)
        self.assertEqual(self.events(
            action='status_changed')['items'][0]['crane_id'],
            second['crane_id'])
        self.assertEqual(self.events(limit=2, offset=1)['items'],
                         events['items'][1:3])
        self.assertEqual(self.events(limit=2, offset=99),
                         {'items': [], 'count': 0})
        self.assertEqual(self.events(TENANT_B)['count'], 1)
        self.assertEqual(self.events(TENANT_C), {'items': [], 'count': 0})
        self.assertEqual(self.registry.list_history(TENANT_A)['count'], 5)
        self.assertEqual(self.registry.list_audit(TENANT_A)['count'], 5)
        for bad in ({'crane_id': 'bad-id'}, {'action': 'deleted'},
                    {'limit': 0}, {'limit': 501}, {'offset': -1}):
            with self.assertRaises(CraneValidationError):
                self.events(**bad)

    def test_rollups_site_type_status_filters_and_validation(self):
        a = self.create(
            asset_label='Crane-R1', crane_type_label='Tower-Crane',
            site_label='Site-North', inspection_due_date='2027-01-17',
            warning_days=3, crane_id='lft_' + '0' * 23 + 'a', at=T0)
        b = self.create(
            asset_label='Crane-R2', crane_type_label='Mobile-Crane',
            site_label='Site-North', inspection_due_date='2027-01-16',
            warning_days=1, crane_id='lft_' + '0' * 23 + 'b', at=T0)
        c = self.create(
            asset_label='Crane-R3', crane_type_label='Tower-Crane',
            site_label='Site-South', inspection_due_date='2027-01-14',
            warning_days=7, crane_id='lft_' + '0' * 23 + 'c', at=T0)
        self.registry.retire_crane(TENANT_A, c['crane_id'])
        site = self.registry.site_rollup(TENANT_A)
        self.assertEqual(site['tenant_id'], TENANT_A)
        self.assertEqual(site['evaluated_at'], iso_from_epoch(T0))
        self.assertEqual(site['group_by'], 'site')
        self.assertEqual(site['group_count'], 2)
        self.assertEqual(site['total_cranes'], 3)
        self.assertEqual(site['in_service_count'], 2)
        self.assertEqual(site['quarantined_count'], 0)
        self.assertEqual(site['retired_count'], 1)
        self.assertEqual(site['due_soon_count'], 2)
        self.assertEqual(site['overdue_count'], 1)
        self.assertEqual(site['due_count'], 3)
        self.assertEqual(site['groups'][0], {
            'group_key': 'site-north',
            'label': 'Site-North',
            'crane_count': 2,
            'in_service_count': 2,
            'quarantined_count': 0,
            'retired_count': 0,
            'due_soon_count': 2,
            'overdue_count': 0,
            'due_count': 2,
        })
        self.assertEqual(site['groups'][1]['group_key'], 'site-south')
        self.assertEqual(site['groups'][1]['crane_count'], 1)
        self.assertEqual(site['groups'][1]['retired_count'], 1)
        self.assertEqual(site['groups'][1]['overdue_count'], 1)
        self.assertEqual(site['groups'][1]['due_count'], 1)
        by_type = self.registry.type_rollup(TENANT_A)
        self.assertEqual(by_type['group_by'], 'crane_type')
        self.assertEqual([group['group_key'] for group in by_type['groups']],
                         ['mobile-crane', 'tower-crane'])
        self.assertEqual(by_type['groups'][1]['crane_count'], 2)
        by_status = self.registry.status_rollup(TENANT_A)
        self.assertEqual(by_status['group_by'], 'status')
        self.assertEqual([group['group_key'] for group in by_status['groups']],
                         ['in_service', 'retired'])
        self.assertEqual(by_status['groups'][0]['crane_count'], 2)
        self.assertEqual(by_status['groups'][1]['crane_count'], 1)
        alias = self.registry.rollup_cranes(
            TENANT_A, group_by='type')
        self.assertEqual(alias['group_by'], 'crane_type')
        filtered = self.registry.rollup(
            TENANT_A, group_by='crane_type', status='in_service',
            site_label='Site-North')
        self.assertEqual(filtered['total_cranes'], 2)
        self.assertEqual(filtered['group_count'], 2)
        due_filtered = self.registry.summary(TENANT_A, due=True)
        self.assertEqual(due_filtered['total_cranes'], 3)
        overdue = self.registry.rollup_cranes(
            TENANT_A, group_by='site', at='2027-01-18T00:00:00+00:00')
        self.assertEqual(overdue['overdue_count'], 3)
        self.assertEqual(overdue['due_soon_count'], 0)
        for bad in ('equipment', None, 3, 'crane-type'):
            with self.assertRaises(CraneValidationError) as caught:
                self.registry.rollup_cranes(TENANT_A, group_by=bad)
            self.assertEqual(
                str(caught.exception),
                'group_by must be one of: site, crane_type, status')
        self.assertEqual(self.registry.rollup_cranes(TENANT_B)['total_cranes'],
                         0)
        self.assertEqual(self.registry.rollup_cranes(TENANT_B)['groups'], [])
        self.assertEqual(a['status'], 'in_service')
        self.assertEqual(b['status'], 'in_service')

    def test_tenant_isolation_same_ids_labels_capacities_and_history(self):
        record_a = self.create(
            crane_id=CRANE_ID_ONE, asset_label='Crane-Shared',
            crane_type_label='Tower-Crane', site_label='Site-Shared',
            rated_capacity_value='50', capacity_unit_label='tonne')
        record_b = self.create(
            tenant=TENANT_B, crane_id=CRANE_ID_ONE,
            asset_label='Crane-Shared', crane_type_label='Tower-Crane',
            site_label='Site-Shared', rated_capacity_value='50',
            capacity_unit_label='tonne', at=T0 + 1)
        self.assertEqual(record_a['tenant_id'], TENANT_A)
        self.assertEqual(record_b['tenant_id'], TENANT_B)
        self.assertEqual(record_a['crane_id'], record_b['crane_id'])
        events_a = self.events(TENANT_A)
        events_b = self.events(TENANT_B)
        self.assertEqual(events_a['count'], 1)
        self.assertEqual(events_b['count'], 1)
        self.assertNotEqual(events_a['items'][0]['event_id'],
                            events_b['items'][0]['event_id'])
        self.advance(10)
        self.registry.quarantine_crane(TENANT_A, CRANE_ID_ONE)
        self.registry.retire_crane(TENANT_A, CRANE_ID_ONE)
        self.assertEqual(self.registry.get_crane(
            TENANT_A, CRANE_ID_ONE)['status'], 'retired')
        still_b = self.registry.get_crane(TENANT_B, CRANE_ID_ONE)
        self.assertEqual(still_b['status'], 'in_service')
        self.assertIsNone(still_b['quarantined_at'])
        self.assertEqual(self.events(TENANT_A)['count'], 3)
        self.assertEqual(self.events(TENANT_B)['count'], 1)
        self.registry.quarantine_crane(TENANT_B, CRANE_ID_ONE)
        self.assertEqual(self.registry.get_crane(
            TENANT_B, CRANE_ID_ONE)['status'], 'quarantined')
        self.assertEqual(self.events(TENANT_B)['count'], 2)
        self.assertEqual(self.events(TENANT_A)['count'], 3)
        self.assertEqual(self.registry.list_cranes(
            TENANT_A, crane_type_label='tower-crane')['count'], 1)
        self.assertEqual(self.registry.list_cranes(
            TENANT_B, crane_type_label='tower-crane')['count'], 1)
        self.assertEqual(self.registry.rollup_cranes(TENANT_A)[
            'in_service_count'], 0)
        self.assertEqual(self.registry.rollup_cranes(TENANT_B)[
            'in_service_count'], 0)
        self.assertEqual(self.registry.rollup_cranes(TENANT_B)[
            'quarantined_count'], 1)
        with self.assertRaises(CraneNotFoundError):
            self.registry.quarantine_crane(TENANT_C, CRANE_ID_ONE)
        self.assertIsNone(self.registry.get_crane(TENANT_C, CRANE_ID_ONE))
        self.assertEqual(self.registry.list_cranes(TENANT_C)['items'], [])
        self.assertEqual(self.registry.list_due_cranes(TENANT_C)['items'], [])
        self.assertEqual(self.registry.rollup_cranes(TENANT_C)['groups'], [])
        self.assertEqual(self.events(TENANT_C)['items'], [])

    def test_persistence_permissions_triggers_close_memory_caps_errors(self):
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(
            self.path.parent.stat().st_mode), 0o700)
        created = self.create(crane_id=CRANE_ID_ONE)
        self.advance(10)
        quarantined = self.registry.quarantine_crane(
            TENANT_A, CRANE_ID_ONE)
        self.advance(10)
        retired = self.registry.retire_crane(TENANT_A, CRANE_ID_ONE)
        events_before = self.events()
        self.registry.close()
        self.registry.close()
        for call in (
                lambda: self.registry.get_crane(TENANT_A, CRANE_ID_ONE),
                lambda: self.registry.list_cranes(TENANT_A),
                lambda: self.registry.list_due_cranes(TENANT_A),
                lambda: self.registry.rollup_cranes(TENANT_A),
                lambda: self.registry.list_events(TENANT_A),
                lambda: self.create(),
                lambda: self.registry.quarantine_crane(
                    TENANT_A, CRANE_ID_ONE)):
            with self.assertRaises(CraneStorageError) as caught:
                call()
            self.assertEqual(
                str(caught.exception),
                'Lifting equipment registry storage unavailable')
        reopened = PilotCraneRegistry(self.path, now=lambda: self.clock[0])
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.get_crane(TENANT_A, CRANE_ID_ONE), retired)
        self.assertEqual(reopened.list_events(TENANT_A), events_before)
        with sqlite3.connect(self.path) as db:
            tables = [row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name")]
            self.assertEqual(tables, [CRANE_TABLE, CRANE_EVENTS_TABLE])
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute('DELETE FROM ' + CRANE_TABLE)
            db.rollback()
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    'UPDATE ' + CRANE_TABLE +
                    " SET inspection_due_date='2027-02-02' "
                    'WHERE equipment_id=?', (CRANE_ID_ONE,))
            db.rollback()
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    'UPDATE ' + CRANE_TABLE +
                    " SET asset_label='tampered' WHERE equipment_id=?",
                    (CRANE_ID_ONE,))
            db.rollback()
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    'UPDATE ' + CRANE_TABLE +
                    " SET raw_status='in_service' WHERE equipment_id=?",
                    (CRANE_ID_ONE,))
            db.rollback()
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    'UPDATE ' + CRANE_TABLE +
                    ' SET revision=revision+2 WHERE equipment_id=?',
                    (CRANE_ID_ONE,))
            db.rollback()
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    'UPDATE ' + CRANE_EVENTS_TABLE +
                    " SET action='created' WHERE event_id=1")
            db.rollback()
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute('DELETE FROM ' + CRANE_EVENTS_TABLE)
            db.rollback()
            self.assertEqual(db.execute(
                'SELECT COUNT(*) FROM ' + CRANE_TABLE).fetchone()[0], 1)
            self.assertEqual(db.execute(
                'SELECT COUNT(*) FROM ' + CRANE_EVENTS_TABLE).fetchone()[0], 3)
        self.assertEqual(reopened.get_crane(TENANT_A, CRANE_ID_ONE), retired)
        self.assertEqual(created['status'], 'in_service')
        self.assertEqual(quarantined['status'], 'quarantined')

        with PilotCraneRegistry(':memory:', now=lambda: T0) as memory:
            record = memory.create_crane(
                TENANT_A, asset_label='crane-memory-01',
                crane_type_label='tower-memory', site_label='site-memory',
                rated_capacity_value='10', capacity_unit_label='tonne',
                inspection_due_date='2027-01-20', crane_id=CRANE_ID_ONE)
            self.assertEqual(record['crane_id'], CRANE_ID_ONE)
        with self.assertRaises(CraneStorageError):
            memory.list_cranes(TENANT_A)
        other_memory = PilotCraneRegistry(':memory:')
        self.addCleanup(other_memory.close)
        self.assertIsNone(other_memory.get_crane(TENANT_A, CRANE_ID_ONE))

        capped = PilotCraneRegistry(
            ':memory:', now=lambda: T0, max_cranes_per_tenant=2)
        self.addCleanup(capped.close)
        for index in range(2):
            capped.create_crane(
                TENANT_A, asset_label=f'crane-cap-{index}',
                crane_type_label='tower-cap', site_label='site-cap',
                rated_capacity_value='10', capacity_unit_label='tonne',
                inspection_due_date='2027-01-20')
        with self.assertRaises(CraneLimitError) as caught:
            capped.create_crane(
                TENANT_A, asset_label='crane-cap-3',
                crane_type_label='tower-cap', site_label='site-cap',
                rated_capacity_value='10', capacity_unit_label='tonne',
                inspection_due_date='2027-01-20')
        self.assertEqual(
            str(caught.exception),
            'Lifting equipment limit reached for this tenant')
        self.assertEqual(capped.list_cranes(TENANT_A)['count'], 2)
        self.assertEqual(capped.list_events(TENANT_A)['count'], 2)
        self.assertEqual(capped.list_cranes(TENANT_B)['count'], 0)

        bad_clock = PilotCraneRegistry(
            ':memory:', now=lambda: 'not-a-clock')
        self.addCleanup(bad_clock.close)
        with self.assertRaises(CraneValidationError) as caught:
            bad_clock.create_crane(
                TENANT_A, asset_label='crane-clock',
                crane_type_label='tower-clock', site_label='site-clock',
                rated_capacity_value='10', capacity_unit_label='tonne',
                inspection_due_date='2027-01-20')
        self.assertEqual(
            str(caught.exception),
            'Lifting equipment registry clock is invalid')
        bad_generator = PilotCraneRegistry(
            ':memory:', now=lambda: T0,
            id_generator=lambda prefix: 'bad')
        self.addCleanup(bad_generator.close)
        with self.assertRaises(CraneValidationError) as caught:
            bad_generator.create_crane(
                TENANT_A, asset_label='crane-gen',
                crane_type_label='tower-gen', site_label='site-gen',
                rated_capacity_value='10', capacity_unit_label='tonne',
                inspection_due_date='2027-01-20')
        self.assertEqual(
            str(caught.exception),
            'Lifting equipment id generator is invalid')
        fixed_id = 'lft_' + 'a' * 24
        collision = PilotCraneRegistry(
            ':memory:', now=lambda: T0,
            id_generator=lambda prefix: fixed_id)
        self.addCleanup(collision.close)
        first = collision.create_crane(
            TENANT_A, asset_label='crane-col-1',
            crane_type_label='tower-col', site_label='site-col',
            rated_capacity_value='10', capacity_unit_label='tonne',
            inspection_due_date='2027-01-20')
        self.assertEqual(first['crane_id'], fixed_id)
        with self.assertRaises(CraneStorageError) as caught:
            collision.create_crane(
                TENANT_A, asset_label='crane-col-2',
                crane_type_label='tower-col', site_label='site-col',
                rated_capacity_value='10', capacity_unit_label='tonne',
                inspection_due_date='2027-01-20')
        self.assertEqual(
            str(caught.exception),
            'Could not allocate lifting equipment id')
        self.assertEqual(collision.list_cranes(TENANT_A)['count'], 1)
        self.assertEqual(collision.list_events(TENANT_A)['count'], 1)

        for settings in (
                {'max_cranes_per_tenant': 0},
                {'max_cranes_per_tenant': True},
                {'max_cranes_per_tenant': HARD_MAX_CRANES_PER_TENANT + 1}):
            with self.assertRaises(CraneValidationError):
                PilotCraneRegistry(':memory:', **settings)
        with self.assertRaises(CraneValidationError):
            PilotCraneRegistry(':memory:', now='not-callable')
        with self.assertRaises(CraneValidationError):
            PilotCraneRegistry(':memory:', id_generator='no')
        symlink = self.root / 'symlink.sqlite3'
        symlink.symlink_to(self.path)
        with self.assertRaises(CraneStorageError) as caught:
            PilotCraneRegistry(symlink)
        self.assertEqual(
            str(caught.exception),
            'Lifting equipment registry storage unavailable')
        self.assertNotIn(str(self.root), str(caught.exception))


class CraneSafetyTests(CraneBase):
    def test_timezone_nfkc_strict_json_and_actor_redaction(self):
        plus10 = timezone(timedelta(hours=10))
        start = datetime(2027, 1, 16, 6, 30, 15, 123456, tzinfo=plus10)
        record = self.registry.create_crane(
            TENANT_A,
            asset_label='  Crane-NFKC-01  ',
            crane_type_label='  Tower-NFKC-01  ',
            site_label='  Site-NFKC-01  ',
            rated_capacity_value='12.5000', capacity_unit_label='  tonne  ',
            inspection_due_date='2027-01-20', warning_days=0,
            actor='actor-01', at=start)
        self.assertEqual(record['asset_label'], 'Crane-NFKC-01')
        self.assertEqual(record['crane_type_label'], 'Tower-NFKC-01')
        self.assertEqual(record['site_label'], 'Site-NFKC-01')
        self.assertEqual(record['rated_capacity_value'], '12.5')
        self.assertEqual(record['created_at'],
                         '2027-01-15T20:30:15.123456+00:00')
        self.assertEqual(record['evaluated_at'],
                         '2027-01-15T20:30:15.123456+00:00')
        self.assertEqual(set(record), CRANE_KEYS)
        self.assertIsInstance(
            json.dumps(record, sort_keys=True, allow_nan=False), str)
        events = self.events()
        self.assertEqual(events['items'][0]['at'],
                         '2027-01-15T20:30:15.123456+00:00')
        self.assertEqual(
            json.dumps(events, sort_keys=True, allow_nan=False),
            json.dumps(events, sort_keys=True, allow_nan=False))
        filtered = self.registry.list_cranes(
            TENANT_A, crane_type_label='  tower-nfkc-01  ',
            site_label='site-nfkc-01')
        self.assertEqual(filtered['count'], 1)
        self.assertEqual(filtered['items'][0]['crane_id'],
                         record['crane_id'])
        redacted = self.create(
            asset_label='crane-actor-secret', actor='password=' +
            SECRET_SENTINEL)
        self.assertEqual(redacted['created_by'], REDACTED)
        for index, capacity in enumerate(('1', '0.000001', '1000000000', 5,
                                          2.5, Decimal('3.2500'))):
            item = self.create(
                asset_label=f'crane-cap-{index}',
                rated_capacity_value=capacity, capacity_unit_label='kg',
                inspection_due_date='2027-03-01')
            self.assertGreater(Decimal(item['rated_capacity_value']),
                               Decimal('0'))

    def test_determinism_no_external_calls_logging_secrets_or_pii(self):
        def build():
            clock = [T0]
            sequence = [0]

            def next_id(prefix):
                sequence[0] += 1
                return prefix + '%024x' % sequence[0]

            registry = PilotCraneRegistry(
                ':memory:', now=lambda: clock[0], id_generator=next_id)
            created = registry.create_crane(
                TENANT_A, asset_label='Crane-Det-01',
                crane_type_label='Tower-Det-01', site_label='Site-Det-01',
                rated_capacity_value='25', capacity_unit_label='tonne',
                inspection_due_date='2027-01-20', warning_days=3,
                actor='det-actor')
            clock[0] += 60
            quarantined = registry.quarantine_crane(
                TENANT_A, created['crane_id'], actor='det-actor')
            clock[0] += 60
            retired = registry.retire_crane(
                TENANT_A, created['crane_id'], actor='det-actor')
            return (created, quarantined, retired,
                    registry.list_events(TENANT_A),
                    registry.get_crane(TENANT_A, created['crane_id']),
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
            self.registry.quarantine_crane(TENANT_A, stored['crane_id'])
            self.registry.retire_crane(TENANT_A, stored['crane_id'])
            self.registry.get_crane(TENANT_A, stored['crane_id'])
            self.registry.list_cranes(TENANT_A)
            self.registry.list_due_cranes(TENANT_A)
            self.registry.rollup_cranes(TENANT_A)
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
        self.assertEqual(left[5]['total_cranes'], 1)
        self.assertEqual(left[5]['retired_count'], 1)
        self.assertEqual(left[6]['group_by'], 'crane_type')

        secret = 'password=' + SECRET_SENTINEL
        for call in (
                lambda: self.create(asset_label=secret),
                lambda: self.create(crane_type_label=secret),
                lambda: self.create(site_label=secret),
                lambda: self.create(capacity_unit_label=secret),
                lambda: self.create(tenant=secret),
                lambda: self.create(asset_label=PII_EMAIL),
                lambda: self.create(crane_type_label=PII_PHONE),
                lambda: self.create(site_label='bad\x00'),
                lambda: self.create(inspection_due_date='secret:bad'),
                lambda: self.create(warning_days=3651),
                lambda: self.create(customer='synthetic-customer'),
                lambda: self.create(certificate_number='SYNTH-CERT')):
            with self.assertRaises(CraneError) as caught:
                call()
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
            self.assertNotIn(PII_EMAIL, str(caught.exception))
            self.assertNotIn(PII_PHONE, str(caught.exception))
            self.assertNotIn(str(self.root), str(caught.exception))
        tables, dump = self.db_dump()
        self.assertEqual(tables, [CRANE_TABLE, CRANE_EVENTS_TABLE])
        self.assertNotIn(SECRET_SENTINEL, dump)
        self.assertNotIn(SECRET_SENTINEL.lower(), dump.lower())
        self.assertNotIn(PII_EMAIL, dump)
        self.assertNotIn(PII_PHONE, dump)
        self.assertIsInstance(
            json.dumps(left[2], sort_keys=True, allow_nan=False), str)
        self.assertEqual(left[2]['record_source'],
                         'caller_supplied_synthetic')
        self.assertTrue(left[2]['caller_supplied_only'])
        self.assertFalse(left[2]['real_inspection_verified'])
        self.assertFalse(left[2]['live_equipment_integration'])
        self.assertEqual(left[2]['external_calls'], 0)


if __name__ == '__main__':
    unittest.main()
