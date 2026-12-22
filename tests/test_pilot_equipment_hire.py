"""A394 deterministic synthetic tests for the pilot equipment hire registry.

Disposable temp SQLite files under the SSD TMPDIR, injected deterministic
clock/id generator and synthetic tenant/equipment/supplier labels, hire
windows and caller-supplied integer-minor-unit rate values only. No real
people, personal data, customers, suppliers, fetched/invented prices, licences,
provider/network/email/deployment calls or secrets are used.
"""
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
import io
import json
import os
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

from corridor_lifeline.pilot_equipment_hire import (
    CURRENCY_CODES,
    DEFAULT_LIST_LIMIT,
    DEFAULT_MAX_HIRES_PER_TENANT,
    EVENTS_TABLE,
    EVENT_ACTIONS,
    HARD_MAX_HIRES_PER_TENANT,
    HIRES_TABLE,
    HIRE_ID_BYTES,
    HIRE_ID_PATTERN,
    HIRE_ID_PREFIX,
    HIRE_SOURCE,
    HIRE_STATUSES,
    LEGAL_TRANSITIONS,
    MAX_ACTOR_CHARS,
    MAX_LABEL_CHARS,
    MAX_LIST_LIMIT,
    MAX_LIST_OFFSET,
    MAX_RATE_MINOR,
    MAX_TENANT_ID_LENGTH,
    PilotEquipmentHireRegistry,
    RATE_SOURCE,
    REDACTED,
    EquipmentHireConflictError,
    EquipmentHireError,
    EquipmentHireLimitError,
    EquipmentHireNotFoundError,
    EquipmentHireRegistry,
    EquipmentHireSecretError,
    EquipmentHireStateError,
    EquipmentHireStorageError,
    EquipmentHireStore,
    EquipmentHireValidationError,
    PilotEquipmentHireStore,
)

T0 = 1_800_000_000.0
H = 3600.0
TENANT_A = 'ten_a394_alpha'
TENANT_B = 'ten_a394_bravo'
TENANT_C = 'ten_a394_charlie'
HIRE_ID_ONE = 'eqh_' + '0' * 23 + '1'
HIRE_ID_TWO = 'eqh_' + '0' * 23 + '2'
SECRET_SENTINEL = 'SYNTHETIC-A394-SECRET-1f7a'
PII_EMAIL = 'synthetic.person@example.test'
PII_PHONE = '+61 400 000 000'
HIRE_RE = re.compile(HIRE_ID_PATTERN)
HIRE_KEYS = {
    'hire_id', 'tenant_id', 'equipment_label', 'supplier_label',
    'hire_start', 'hire_end', 'rate_minor', 'currency_code', 'status',
    'is_booked', 'is_on_hire', 'is_returned', 'is_overdue', 'is_closed',
    'revision', 'created_by', 'created_at', 'updated_by', 'updated_at',
    'status_changed_by', 'status_changed_at', 'on_hire_at', 'overdue_at',
    'returned_at', 'closed_at', 'record_source', 'rate_source',
    'price_fetched', 'rate_calculated', 'currency_conversion_performed',
    'external_calls',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'hire_id', 'action', 'actor', 'at', 'detail',
}
CREATED_DETAIL_KEYS = {
    'equipment_label', 'supplier_label', 'hire_start', 'hire_end',
    'rate_minor', 'currency_code', 'status', 'revision',
}


def iso_from_epoch(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat(
        timespec='microseconds')


class EquipmentHireBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / 'vault' / 'equipment_hire.sqlite3'
        self.clock = [T0]
        self._sequence = 0

        def next_id(prefix):
            self._sequence += 1
            return prefix + '%024x' % self._sequence

        self.registry = PilotEquipmentHireRegistry(
            self.path, now=lambda: self.clock[0], id_generator=next_id)
        self.addCleanup(self.registry.close)

    def advance(self, seconds):
        self.clock[0] += seconds

    def create(self, *, tenant=TENANT_A,
               equipment_label='excavator-synth-01',
               supplier_label='supplier-synth-01',
               hire_start=T0, hire_end=T0 + 24 * H,
               rate_minor=125000, currency_code='AUD',
               actor='tenant-admin-actor', hire_id=None, at=None,
               **kwargs):
        params = {
            'equipment_label': equipment_label,
            'supplier_label': supplier_label,
            'hire_start': hire_start,
            'hire_end': hire_end,
            'rate_minor': rate_minor,
            'currency_code': currency_code,
            'actor': actor,
            'hire_id': hire_id,
            'at': at,
        }
        params.update(kwargs)
        return self.registry.create_hire(tenant, **params)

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


class EquipmentHireCreationTests(EquipmentHireBase):
    def test_create_hire_fields_events_defaults_aliases_and_constants(self):
        start = datetime.fromtimestamp(T0, timezone.utc)
        created = self.registry.create_hire(
            TENANT_A,
            equipment_label='  Excavator-Synth-01  ',
            supplier_label='  Supplier-Synth-01  ',
            hire_start=start,
            hire_end=T0 + 24 * H,
            rate_minor=125000,
            currency_code='aud',
            actor='admin-actor-01')
        self.assertEqual(set(created), HIRE_KEYS)
        self.assertRegex(created['hire_id'], HIRE_RE)
        self.assertEqual(created['hire_id'], HIRE_ID_ONE)
        self.assertEqual(created['tenant_id'], TENANT_A)
        self.assertEqual(created['equipment_label'], 'Excavator-Synth-01')
        self.assertEqual(created['supplier_label'], 'Supplier-Synth-01')
        self.assertEqual(created['hire_start'], iso_from_epoch(T0))
        self.assertEqual(created['hire_end'], iso_from_epoch(T0 + 24 * H))
        self.assertEqual(created['rate_minor'], 125000)
        self.assertEqual(created['currency_code'], 'AUD')
        self.assertEqual(created['status'], 'booked')
        self.assertTrue(created['is_booked'])
        self.assertFalse(created['is_on_hire'])
        self.assertFalse(created['is_returned'])
        self.assertFalse(created['is_overdue'])
        self.assertFalse(created['is_closed'])
        self.assertEqual(created['revision'], 1)
        self.assertEqual(created['created_by'], 'admin-actor-01')
        self.assertEqual(created['created_at'], iso_from_epoch(T0))
        self.assertEqual(created['updated_by'], 'admin-actor-01')
        self.assertEqual(created['updated_at'], iso_from_epoch(T0))
        self.assertEqual(created['status_changed_by'], 'admin-actor-01')
        self.assertEqual(created['status_changed_at'], iso_from_epoch(T0))
        for key in ('on_hire_at', 'overdue_at', 'returned_at', 'closed_at'):
            self.assertIsNone(created[key])
        self.assertEqual(created['record_source'], HIRE_SOURCE)
        self.assertEqual(created['rate_source'], RATE_SOURCE)
        self.assertFalse(created['price_fetched'])
        self.assertFalse(created['rate_calculated'])
        self.assertFalse(created['currency_conversion_performed'])
        self.assertEqual(created['external_calls'], 0)
        self.assertEqual(self.registry.get_hire(
            TENANT_A, HIRE_ID_ONE), created)
        self.assertEqual(self.registry.list_hires(TENANT_A),
                         {'items': [created], 'count': 1})
        self.assertIsNone(self.registry.get_hire(
            TENANT_A, 'eqh_' + 'f' * 24))
        events = self.events()
        self.assertEqual(events['count'], 1)
        event = events['items'][0]
        self.assertEqual(set(event), EVENT_KEYS)
        self.assertEqual(event['event_id'], 1)
        self.assertEqual(event['tenant_id'], TENANT_A)
        self.assertEqual(event['hire_id'], HIRE_ID_ONE)
        self.assertEqual(event['action'], 'created')
        self.assertEqual(event['actor'], 'admin-actor-01')
        self.assertEqual(event['at'], iso_from_epoch(T0))
        self.assertEqual(set(event['detail']), CREATED_DETAIL_KEYS)
        self.assertEqual(event['detail'], {
            'equipment_label': 'Excavator-Synth-01',
            'supplier_label': 'Supplier-Synth-01',
            'hire_start': iso_from_epoch(T0),
            'hire_end': iso_from_epoch(T0 + 24 * H),
            'rate_minor': 125000,
            'currency_code': 'AUD',
            'status': 'booked',
            'revision': 1,
        })
        for forbidden in ('price_total', 'discount', 'tax', 'customer',
                          'email', 'phone', 'address', 'password', 'token',
                          'cookie', 'licence', 'deleted_at'):
            self.assertNotIn(forbidden, json.dumps(created).lower())
        self.assertEqual({path.name for path in self.path.parent.iterdir()},
                         {'equipment_hire.sqlite3'})

        self.advance(30)
        defaults = self.create(
            equipment_label='crane-synth-02',
            supplier_label='supplier-synth-02',
            rate_minor=0, currency_code=None, actor=None)
        self.assertEqual(defaults['hire_id'], HIRE_ID_TWO)
        self.assertEqual(defaults['rate_minor'], 0)
        self.assertIsNone(defaults['currency_code'])
        self.assertEqual(defaults['created_by'], 'system')
        self.assertEqual(defaults['created_at'], iso_from_epoch(T0 + 30))
        self.assertEqual(self.events()['count'], 2)
        explicit = self.create(
            equipment_label='generator-synth-03',
            supplier_label='supplier-synth-03',
            rate_minor=MAX_RATE_MINOR,
            hire_id='eqh_' + '0' * 23 + '9')
        self.assertEqual(explicit['hire_id'], 'eqh_' + '0' * 23 + '9')
        self.assertEqual(explicit['rate_minor'], MAX_RATE_MINOR)
        self.assertEqual(HIRE_STATUSES,
                         ('booked', 'on_hire', 'returned', 'overdue',
                          'closed'))
        self.assertEqual(LEGAL_TRANSITIONS, {
            'booked': ('on_hire',),
            'on_hire': ('returned', 'overdue'),
            'returned': ('closed',),
            'overdue': ('returned', 'closed'),
            'closed': (),
        })
        self.assertEqual(CURRENCY_CODES,
                         ('AUD', 'USD', 'NZD', 'GBP', 'EUR'))
        self.assertEqual(EVENT_ACTIONS, ('created', 'status_changed'))
        self.assertEqual(HIRE_ID_PREFIX, 'eqh_')
        self.assertEqual(HIRE_ID_BYTES, 12)
        self.assertEqual(HIRE_SOURCE, 'caller_supplied_synthetic')
        self.assertEqual(RATE_SOURCE,
                         'caller_supplied_integer_minor_units')
        self.assertEqual(MAX_RATE_MINOR, 1000000000000)
        self.assertEqual(DEFAULT_LIST_LIMIT, 200)
        self.assertEqual(MAX_LIST_LIMIT, 500)
        self.assertEqual(MAX_LIST_OFFSET, 100000)
        self.assertEqual(DEFAULT_MAX_HIRES_PER_TENANT, 5000)
        self.assertEqual(HARD_MAX_HIRES_PER_TENANT, 20000)
        self.assertEqual(REDACTED, '[REDACTED]')
        self.assertIs(EquipmentHireRegistry, PilotEquipmentHireRegistry)
        self.assertIs(PilotEquipmentHireStore, PilotEquipmentHireRegistry)
        self.assertIs(EquipmentHireStore, PilotEquipmentHireRegistry)
        self.assertTrue(issubclass(EquipmentHireSecretError,
                                   EquipmentHireValidationError))
        self.assertEqual(EquipmentHireNotFoundError.status, 404)
        self.assertEqual(EquipmentHireStorageError.status, 503)

    def test_explicit_duplicate_and_same_id_other_tenant(self):
        created = self.create(hire_id=HIRE_ID_ONE)
        events_before = self.events()['count']
        with self.assertRaises(EquipmentHireConflictError) as caught:
            self.create(hire_id=HIRE_ID_ONE,
                        equipment_label='duplicate-' + SECRET_SENTINEL)
        self.assertEqual(
            str(caught.exception), 'Equipment hire record already exists')
        self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.events()['count'], events_before)
        other = self.create(
            tenant=TENANT_B, hire_id=HIRE_ID_ONE,
            equipment_label='excavator-bravo-01',
            supplier_label='supplier-bravo-01')
        self.assertEqual(other['hire_id'], HIRE_ID_ONE)
        self.assertEqual(other['tenant_id'], TENANT_B)
        self.assertEqual(self.registry.list_hires(TENANT_A)['count'], 1)
        self.assertEqual(self.registry.list_hires(TENANT_B)['count'], 1)
        self.assertEqual(self.events(TENANT_A)['count'], 1)
        self.assertEqual(self.events(TENANT_B)['count'], 1)
        self.assertEqual(created['status'], 'booked')

    def test_validation_secret_pii_free_no_mutation_and_extra_fields(self):
        baseline = self.create()
        dump_before = self.db_dump()
        events_before = self.events()['count']
        bad_calls = [
            {'tenant': None}, {'tenant': ''}, {'tenant': ' bad'},
            {'tenant': 'ten ant'},
            {'tenant': 'x' * (MAX_TENANT_ID_LENGTH + 1)},
            {'tenant': 'token:abc'}, {'tenant': PII_EMAIL},
            {'equipment_label': None}, {'equipment_label': ''},
            {'equipment_label': '   '}, {'equipment_label': 42},
            {'equipment_label': 'x' * (MAX_LABEL_CHARS + 1)},
            {'equipment_label': 'bad\x00control'},
            {'equipment_label': 'bad\x1fcontrol'},
            {'equipment_label': 'bad\x7fcontrol'},
            {'equipment_label': 'password=' + SECRET_SENTINEL},
            {'equipment_label': 'Bearer ' + SECRET_SENTINEL},
            {'equipment_label': 'sk-' + 'A' * 24},
            {'equipment_label': PII_EMAIL}, {'equipment_label': PII_PHONE},
            {'supplier_label': None}, {'supplier_label': ''},
            {'supplier_label': '   '}, {'supplier_label': 7},
            {'supplier_label': 'x' * (MAX_LABEL_CHARS + 1)},
            {'supplier_label': 'bad\tcontrol'},
            {'supplier_label': 'secret=' + SECRET_SENTINEL},
            {'supplier_label': PII_EMAIL}, {'supplier_label': PII_PHONE},
            {'hire_start': datetime(2027, 1, 15, 8, 0, 0)},
            {'hire_start': '2027-01-15T08:00:00'},
            {'hire_start': True}, {'hire_start': float('nan')},
            {'hire_start': float('inf')}, {'hire_start': 'not-a-time'},
            {'hire_end': datetime(2027, 1, 15, 8, 0, 0)},
            {'hire_end': False}, {'hire_end': float('nan')},
            {'hire_end': 'bad'},
            {'hire_start': T0 + 10, 'hire_end': T0 + 10},
            {'hire_start': T0 + 10, 'hire_end': T0 + 5},
            {'rate_minor': None}, {'rate_minor': True},
            {'rate_minor': False}, {'rate_minor': 1.5},
            {'rate_minor': '125000'}, {'rate_minor': -1},
            {'rate_minor': MAX_RATE_MINOR + 1}, {'rate_minor': []},
            {'currency_code': ''}, {'currency_code': ' aud'},
            {'currency_code': 'aud '}, {'currency_code': 'XYZ'},
            {'currency_code': 'AU'}, {'currency_code': 'AUDD'},
            {'currency_code': 7}, {'currency_code': PII_EMAIL},
            {'actor': 7}, {'actor': ''}, {'actor': '   '},
            {'actor': 'bad\x00actor'},
            {'actor': 'x' * (MAX_ACTOR_CHARS + 1)},
            {'actor': 'password=' + SECRET_SENTINEL},
            {'actor': PII_EMAIL}, {'actor': PII_PHONE},
            {'hire_id': 'bad-id'}, {'hire_id': 'eqh_xyz'},
            {'at': '2027-01-15T08:00:00'},
            {'at': 'not-a-time'}, {'at': True},
        ]
        for call in bad_calls:
            params = dict(call)
            tenant = params.pop('tenant', TENANT_A)
            with self.subTest(call=call):
                if tenant != TENANT_A:
                    with self.assertRaises(EquipmentHireValidationError
                                           ) as caught:
                        self.create(tenant=tenant)
                else:
                    with self.assertRaises(EquipmentHireValidationError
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
        self.assertEqual(self.registry.get_hire(
            TENANT_A, baseline['hire_id']), baseline)
        for extra in (
                {'customer_label': 'synthetic-customer'},
                {'price_total': 1000},
                {'rate_decimal': '12.50'},
                {'contact_email': 'x@y.test'},
                {'note': 'synthetic free-text'}):
            with self.subTest(extra=extra):
                with self.assertRaises(EquipmentHireValidationError) as caught:
                    self.create(**extra)
                self.assertEqual(
                    str(caught.exception),
                    'Unsupported fields are not accepted')
        self.assertEqual(self.db_dump(), dump_before)
        self.assertNotIn(SECRET_SENTINEL, self.db_dump()[1])


class EquipmentHireLifecycleTests(EquipmentHireBase):
    def test_start_return_close_lifecycle_timestamps_events_state_errors(self):
        created = self.create(hire_id=HIRE_ID_ONE)
        for target in ('returned', 'overdue', 'closed', 'booked'):
            with self.assertRaises(EquipmentHireStateError) as caught:
                self.registry.update_status(TENANT_A, HIRE_ID_ONE, target)
            self.assertEqual(
                str(caught.exception),
                'Invalid equipment hire status transition '
                f'from booked to {target}')
            self.assertEqual(self.registry.get_hire(
                TENANT_A, HIRE_ID_ONE), created)
            self.assertEqual(self.events()['count'], 1)
        with self.assertRaises(EquipmentHireStateError) as caught:
            self.registry.start_hire(TENANT_A, HIRE_ID_ONE, at=T0 - 1)
        self.assertEqual(
            str(caught.exception),
            'Status change time cannot precede the previous status timestamp')
        self.assertEqual(self.registry.get_hire(
            TENANT_A, HIRE_ID_ONE), created)

        self.advance(60)
        on_hire = self.registry.start_hire(
            TENANT_A, HIRE_ID_ONE, actor='hire-actor')
        self.assertEqual(on_hire['status'], 'on_hire')
        self.assertTrue(on_hire['is_on_hire'])
        self.assertFalse(on_hire['is_booked'])
        self.assertEqual(on_hire['revision'], 2)
        self.assertEqual(on_hire['updated_by'], 'hire-actor')
        self.assertEqual(on_hire['updated_at'], iso_from_epoch(T0 + 60))
        self.assertEqual(on_hire['status_changed_by'], 'hire-actor')
        self.assertEqual(on_hire['status_changed_at'],
                         iso_from_epoch(T0 + 60))
        self.assertEqual(on_hire['on_hire_at'], iso_from_epoch(T0 + 60))
        self.assertIsNone(on_hire['overdue_at'])
        self.assertIsNone(on_hire['returned_at'])
        self.assertIsNone(on_hire['closed_at'])
        events = self.events()
        self.assertEqual(events['count'], 2)
        self.assertEqual(events['items'][1], {
            'event_id': 2,
            'tenant_id': TENANT_A,
            'hire_id': HIRE_ID_ONE,
            'action': 'status_changed',
            'actor': 'hire-actor',
            'at': iso_from_epoch(T0 + 60),
            'detail': {
                'from_status': 'booked',
                'to_status': 'on_hire',
                'revision': 2,
            },
        })
        with self.assertRaises(EquipmentHireStateError) as caught:
            self.registry.start_hire(TENANT_A, HIRE_ID_ONE)
        self.assertEqual(
            str(caught.exception),
            'Invalid equipment hire status transition from on_hire to on_hire')
        self.assertEqual(self.events()['count'], 2)

        self.advance(60)
        with self.assertRaises(EquipmentHireStateError) as caught:
            self.registry.mark_returned(TENANT_A, HIRE_ID_ONE, at=T0 + 59)
        self.assertEqual(
            str(caught.exception),
            'Status change time cannot precede the previous status timestamp')
        with self.assertRaises(EquipmentHireStateError) as caught:
            self.registry.mark_returned(TENANT_A, HIRE_ID_ONE, at=T0)
        self.assertEqual(
            str(caught.exception),
            'Status change time cannot precede the previous status timestamp')
        self.assertEqual(self.registry.get_hire(TENANT_A, HIRE_ID_ONE),
                         on_hire)
        self.advance(60)
        returned = self.registry.mark_returned(
            TENANT_A, HIRE_ID_ONE, actor='return-actor')
        self.assertEqual(returned['status'], 'returned')
        self.assertTrue(returned['is_returned'])
        self.assertEqual(returned['revision'], 3)
        self.assertEqual(returned['on_hire_at'], iso_from_epoch(T0 + 60))
        self.assertEqual(returned['returned_at'], iso_from_epoch(T0 + 180))
        self.assertIsNone(returned['overdue_at'])
        self.assertIsNone(returned['closed_at'])
        self.assertEqual(returned['status_changed_at'],
                         iso_from_epoch(T0 + 180))
        self.assertEqual(self.events()['count'], 3)
        self.assertEqual(self.events()['items'][2]['detail'], {
            'from_status': 'on_hire',
            'to_status': 'returned',
            'revision': 3,
        })
        with self.assertRaises(EquipmentHireStateError) as caught:
            self.registry.mark_overdue(TENANT_A, HIRE_ID_ONE)
        self.assertEqual(
            str(caught.exception),
            'Invalid equipment hire status transition '
            'from returned to overdue')
        self.advance(60)
        closed = self.registry.close_hire(
            TENANT_A, HIRE_ID_ONE, actor='close-actor')
        self.assertEqual(closed['status'], 'closed')
        self.assertTrue(closed['is_closed'])
        self.assertEqual(closed['revision'], 4)
        self.assertEqual(closed['on_hire_at'], iso_from_epoch(T0 + 60))
        self.assertEqual(closed['returned_at'], iso_from_epoch(T0 + 180))
        self.assertEqual(closed['closed_at'], iso_from_epoch(T0 + 240))
        self.assertEqual(closed['status_changed_at'],
                         iso_from_epoch(T0 + 240))
        self.assertEqual(self.events()['count'], 4)
        for target in ('on_hire', 'returned', 'overdue', 'closed', 'booked'):
            with self.assertRaises(EquipmentHireStateError) as caught:
                self.registry.update_status(TENANT_A, HIRE_ID_ONE, target)
            self.assertEqual(
                str(caught.exception),
                'Invalid equipment hire status transition '
                f'from closed to {target}')
        self.assertEqual(self.registry.get_hire(TENANT_A, HIRE_ID_ONE),
                         closed)
        self.assertEqual(self.events()['count'], 4)
        self.assertEqual(self.registry.list_hires(
            TENANT_A, status='closed')['items'], [closed])

    def test_overdue_paths_aliases_time_order_and_foreign_denial(self):
        direct = self.create(
            equipment_label='equipment-overdue-return',
            hire_id='eqh_' + '0' * 23 + 'a')
        self.advance(10)
        self.registry.mark_on_hire(TENANT_A, direct['hire_id'],
                                   actor='on-hire-actor')
        self.advance(10)
        with self.assertRaises(EquipmentHireStateError) as caught:
            self.registry.mark_overdue(TENANT_A, direct['hire_id'],
                                       at=T0 + 9)
        self.assertEqual(
            str(caught.exception),
            'Status change time cannot precede the previous status timestamp')
        self.advance(10)
        overdue = self.registry.mark_overdue(
            TENANT_A, direct['hire_id'], actor='overdue-actor')
        self.assertEqual(overdue['status'], 'overdue')
        self.assertTrue(overdue['is_overdue'])
        self.assertEqual(overdue['revision'], 3)
        self.assertEqual(overdue['on_hire_at'], iso_from_epoch(T0 + 10))
        self.assertEqual(overdue['overdue_at'], iso_from_epoch(T0 + 30))
        self.assertIsNone(overdue['returned_at'])
        self.assertIsNone(overdue['closed_at'])
        with self.assertRaises(EquipmentHireStateError) as caught:
            self.registry.mark_overdue(TENANT_A, direct['hire_id'])
        self.assertEqual(
            str(caught.exception),
            'Invalid equipment hire status transition '
            'from overdue to overdue')
        self.advance(10)
        returned = self.registry.return_equipment(
            TENANT_A, direct['hire_id'], actor='return-actor')
        self.assertEqual(returned['status'], 'returned')
        self.assertEqual(returned['revision'], 4)
        self.assertEqual(returned['on_hire_at'], iso_from_epoch(T0 + 10))
        self.assertEqual(returned['overdue_at'], iso_from_epoch(T0 + 30))
        self.assertEqual(returned['returned_at'], iso_from_epoch(T0 + 40))
        self.assertIsNone(returned['closed_at'])
        self.advance(10)
        closed = self.registry.close_hire(
            TENANT_A, direct['hire_id'], actor='close-actor')
        self.assertEqual(closed['status'], 'closed')
        self.assertEqual(closed['revision'], 5)
        self.assertEqual(closed['overdue_at'], iso_from_epoch(T0 + 30))
        self.assertEqual(closed['returned_at'], iso_from_epoch(T0 + 40))
        self.assertEqual(closed['closed_at'], iso_from_epoch(T0 + 50))
        self.assertEqual(self.events(hire_id=direct['hire_id'])['count'], 5)

        direct_close = self.create(
            equipment_label='equipment-overdue-close',
            hire_id='eqh_' + '0' * 23 + 'b')
        self.advance(10)
        self.registry.start_hire(TENANT_A, direct_close['hire_id'])
        self.advance(10)
        self.registry.mark_overdue(TENANT_A, direct_close['hire_id'])
        self.advance(10)
        closed_overdue = self.registry.close_hire(
            TENANT_A, direct_close['hire_id'])
        self.assertEqual(closed_overdue['status'], 'closed')
        self.assertEqual(closed_overdue['revision'], 4)
        self.assertEqual(closed_overdue['overdue_at'],
                         iso_from_epoch(T0 + 70))
        self.assertIsNone(closed_overdue['returned_at'])
        self.assertEqual(closed_overdue['closed_at'],
                         iso_from_epoch(T0 + 80))
        self.assertEqual(
            self.events(hire_id=direct_close['hire_id'])['count'], 4)

        with self.assertRaises(EquipmentHireValidationError) as caught:
            self.registry.update_status(
                TENANT_A, direct['hire_id'], 'closed',
                reason='synthetic extra')
        self.assertEqual(
            str(caught.exception), 'Unsupported fields are not accepted')
        self.assertNotIn('synthetic extra', str(caught.exception))

        missing = 'eqh_' + 'e' * 24
        for tenant in (TENANT_B, TENANT_C):
            for method in (self.registry.start_hire,
                           self.registry.mark_overdue,
                           self.registry.mark_returned,
                           self.registry.close_hire):
                with self.assertRaises(EquipmentHireNotFoundError) as caught:
                    method(tenant, missing)
                self.assertEqual(
                    str(caught.exception),
                    'Equipment hire record not found')
            with self.assertRaises(EquipmentHireNotFoundError):
                self.registry.start_hire(tenant, direct['hire_id'])
            self.assertIsNone(self.registry.get_hire(
                tenant, direct['hire_id']))
        self.assertEqual(self.events(TENANT_A)['count'], 9)
        self.assertEqual(self.events(TENANT_B)['count'], 0)


class EquipmentHireListingTests(EquipmentHireBase):
    def test_filters_ordering_pagination_events_and_validation(self):
        first = self.create(
            equipment_label='Equipment-Alpha', supplier_label='Supplier-One',
            rate_minor=1000, currency_code='AUD',
            hire_id='eqh_' + '0' * 23 + 'a', at=T0)
        second = self.create(
            equipment_label='Equipment-Bravo', supplier_label='Supplier-Two',
            rate_minor=2000, currency_code='USD',
            hire_id='eqh_' + '0' * 23 + 'b', at=T0)
        self.advance(10)
        third = self.create(
            equipment_label='Equipment-Alpha', supplier_label='Supplier-One',
            rate_minor=0, currency_code=None,
            hire_id='eqh_' + '0' * 23 + 'c', at=T0 + 20)
        other = self.create(
            tenant=TENANT_B, equipment_label='Equipment-Alpha',
            supplier_label='Supplier-One', rate_minor=1000,
            currency_code='AUD',
            hire_id='eqh_' + '0' * 23 + 'd', at=T0)
        self.registry.start_hire(TENANT_A, second['hire_id'])
        self.registry.start_hire(TENANT_A, first['hire_id'])
        self.registry.mark_overdue(TENANT_A, second['hire_id'])
        listing = self.registry.list_hires(TENANT_A)
        self.assertEqual(listing['count'], 3)
        self.assertEqual([item['hire_id'] for item in listing['items']],
                         [third['hire_id'], first['hire_id'],
                          second['hire_id']])
        self.assertEqual(self.registry.list_hires(
            TENANT_A, status='booked')['items'], [third])
        self.assertEqual(
            [item['hire_id'] for item in self.registry.list_hires(
                TENANT_A, equipment_label=' equipment-alpha ')['items']],
            [third['hire_id'], first['hire_id']])
        self.assertEqual(
            [item['hire_id'] for item in self.registry.list_hires(
                TENANT_A, supplier_label='supplier-two')['items']],
            [second['hire_id']])
        self.assertEqual(
            [item['hire_id'] for item in self.registry.list_hires(
                TENANT_A, status='overdue', equipment_label='Equipment-Bravo',
                supplier_label='Supplier-Two')['items']],
            [second['hire_id']])
        page = self.registry.list_hires(TENANT_A, limit=1, offset=1)
        self.assertEqual(page['count'], 1)
        self.assertEqual(page['items'][0]['hire_id'], first['hire_id'])
        self.assertEqual(self.registry.list_hires(
            TENANT_A, limit=2, offset=10), {'items': [], 'count': 0})
        self.assertEqual(self.registry.list_hires(TENANT_C),
                         {'items': [], 'count': 0})
        self.assertEqual(other['tenant_id'], TENANT_B)
        for bad in (
                {'limit': 0}, {'limit': MAX_LIST_LIMIT + 1},
                {'limit': True}, {'limit': '1'}, {'offset': -1},
                {'offset': MAX_LIST_OFFSET + 1}, {'offset': True},
                {'status': 'Booked'}, {'status': 'unknown'},
                {'equipment_label': 'bad\x00label'},
                {'equipment_label': 'token=' + SECRET_SENTINEL},
                {'equipment_label': PII_EMAIL},
                {'supplier_label': ''}, {'supplier_label': PII_PHONE},
                {'supplier_label': '   '}):
            with self.subTest(bad=bad):
                with self.assertRaises(EquipmentHireValidationError) as caught:
                    self.registry.list_hires(TENANT_A, **bad)
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
                self.assertNotIn(PII_EMAIL, str(caught.exception))
                self.assertNotIn(PII_PHONE, str(caught.exception))

        events = self.events()
        self.assertEqual(events['count'], 6)
        self.assertEqual([item['event_id'] for item in events['items']],
                         sorted(item['event_id'] for item in events['items']))
        self.assertEqual([item['action'] for item in events['items']],
                         ['created', 'created', 'created', 'status_changed',
                          'status_changed', 'status_changed'])
        self.assertEqual(self.events(
            hire_id=second['hire_id'])['count'], 3)
        self.assertEqual(self.events(action='created')['count'], 3)
        self.assertEqual(self.events(
            action='status_changed')['items'][0]['hire_id'],
            second['hire_id'])
        self.assertEqual(self.events(limit=2, offset=1)['items'],
                         events['items'][1:3])
        self.assertEqual(self.events(limit=2, offset=99),
                         {'items': [], 'count': 0})
        self.assertEqual(self.events(TENANT_B)['count'], 1)
        self.assertEqual(self.events(TENANT_C), {'items': [], 'count': 0})
        for bad in (
                {'hire_id': 'bad-id'}, {'action': 'deleted'},
                {'limit': 0}, {'limit': 501}, {'offset': -1}):
            with self.assertRaises(EquipmentHireValidationError):
                self.events(**bad)
        self.assertEqual(self.events(TENANT_A)['count'], 6)
        self.assertEqual(self.registry.get_hire(
            TENANT_A, first['hire_id'])['status'], 'on_hire')
        self.assertEqual(self.registry.get_hire(
            TENANT_A, second['hire_id'])['status'], 'overdue')
        self.assertEqual(self.registry.list_history(TENANT_A)['count'], 6)
        self.assertEqual(self.registry.list_audit(TENANT_A)['count'], 6)


class EquipmentHireIsolationStorageTests(EquipmentHireBase):
    def test_tenant_isolation_same_ids_labels_rates_independent_events(self):
        record_a = self.create(
            hire_id=HIRE_ID_ONE, equipment_label='Equipment-Shared',
            supplier_label='Supplier-Shared', rate_minor=5555,
            currency_code='AUD')
        record_b = self.create(
            tenant=TENANT_B, hire_id=HIRE_ID_ONE,
            equipment_label='Equipment-Shared',
            supplier_label='Supplier-Shared', rate_minor=5555,
            currency_code='AUD', at=T0 + 1)
        self.assertEqual(record_a['tenant_id'], TENANT_A)
        self.assertEqual(record_b['tenant_id'], TENANT_B)
        self.assertEqual(record_a['hire_id'], record_b['hire_id'])
        self.assertEqual(record_a['rate_minor'], record_b['rate_minor'])
        events_a = self.events(TENANT_A)
        events_b = self.events(TENANT_B)
        self.assertEqual(events_a['count'], 1)
        self.assertEqual(events_b['count'], 1)
        self.assertNotEqual(events_a['items'][0]['event_id'],
                            events_b['items'][0]['event_id'])
        self.advance(10)
        self.registry.start_hire(TENANT_A, HIRE_ID_ONE)
        self.registry.mark_returned(TENANT_A, HIRE_ID_ONE)
        self.registry.close_hire(TENANT_A, HIRE_ID_ONE)
        self.assertEqual(self.registry.get_hire(
            TENANT_A, HIRE_ID_ONE)['status'], 'closed')
        still_b = self.registry.get_hire(TENANT_B, HIRE_ID_ONE)
        self.assertEqual(still_b['status'], 'booked')
        self.assertIsNone(still_b['on_hire_at'])
        self.assertEqual(self.events(TENANT_A)['count'], 4)
        self.assertEqual(self.events(TENANT_B)['count'], 1)
        self.registry.start_hire(TENANT_B, HIRE_ID_ONE)
        self.assertEqual(self.registry.get_hire(
            TENANT_B, HIRE_ID_ONE)['status'], 'on_hire')
        self.assertEqual(self.events(TENANT_B)['count'], 2)
        self.assertEqual(self.events(TENANT_A)['count'], 4)
        self.assertEqual(self.registry.list_hires(
            TENANT_A, equipment_label='equipment-shared')['count'], 1)
        self.assertEqual(self.registry.list_hires(
            TENANT_B, equipment_label='equipment-shared')['count'], 1)
        with self.assertRaises(EquipmentHireNotFoundError):
            self.registry.start_hire(TENANT_C, HIRE_ID_ONE)
        self.assertIsNone(self.registry.get_hire(TENANT_C, HIRE_ID_ONE))
        self.assertEqual(self.registry.list_hires(TENANT_C)['items'], [])
        self.assertEqual(self.events(TENANT_C)['items'], [])

    def test_persistence_permissions_triggers_close_memory_caps_errors(self):
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(
            self.path.parent.stat().st_mode), 0o700)
        created = self.create(hire_id=HIRE_ID_ONE)
        self.advance(10)
        on_hire = self.registry.start_hire(TENANT_A, HIRE_ID_ONE)
        self.advance(10)
        returned = self.registry.mark_returned(TENANT_A, HIRE_ID_ONE)
        self.advance(10)
        closed = self.registry.close_hire(TENANT_A, HIRE_ID_ONE)
        events_before = self.events()
        self.registry.close()
        self.registry.close()
        for call in (
                lambda: self.registry.get_hire(TENANT_A, HIRE_ID_ONE),
                lambda: self.registry.list_hires(TENANT_A),
                lambda: self.registry.list_events(TENANT_A),
                lambda: self.create(),
                lambda: self.registry.start_hire(TENANT_A, HIRE_ID_ONE)):
            with self.assertRaises(EquipmentHireStorageError) as caught:
                call()
            self.assertEqual(
                str(caught.exception),
                'Equipment hire registry storage unavailable')
        reopened = PilotEquipmentHireRegistry(
            self.path, now=lambda: self.clock[0])
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.get_hire(TENANT_A, HIRE_ID_ONE), closed)
        self.assertEqual(reopened.list_events(TENANT_A), events_before)
        with sqlite3.connect(self.path) as db:
            tables = [row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name")]
            self.assertEqual(tables, [EVENTS_TABLE, HIRES_TABLE])
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute('DELETE FROM ' + HIRES_TABLE)
            db.rollback()
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    'UPDATE ' + HIRES_TABLE +
                    " SET rate_minor=1 WHERE hire_id=?", (HIRE_ID_ONE,))
            db.rollback()
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    'UPDATE ' + HIRES_TABLE +
                    " SET equipment_label='tampered' WHERE hire_id=?",
                    (HIRE_ID_ONE,))
            db.rollback()
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    'UPDATE ' + HIRES_TABLE +
                    " SET status='booked' WHERE hire_id=?", (HIRE_ID_ONE,))
            db.rollback()
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    'UPDATE ' + HIRES_TABLE +
                    " SET revision=revision+2 WHERE hire_id=?", (HIRE_ID_ONE,))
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
                'SELECT COUNT(*) FROM ' + HIRES_TABLE).fetchone()[0], 1)
            self.assertEqual(db.execute(
                'SELECT COUNT(*) FROM ' + EVENTS_TABLE).fetchone()[0], 4)
        self.assertEqual(reopened.get_hire(TENANT_A, HIRE_ID_ONE), closed)
        self.assertEqual(created['status'], 'booked')
        self.assertEqual(on_hire['status'], 'on_hire')
        self.assertEqual(returned['status'], 'returned')

        with PilotEquipmentHireRegistry(
                ':memory:', now=lambda: T0) as memory:
            record = memory.create_hire(
                TENANT_A, equipment_label='equipment-memory-01',
                supplier_label='supplier-memory-01', hire_start=T0,
                hire_end=T0 + H, rate_minor=100, currency_code='AUD',
                hire_id=HIRE_ID_ONE)
            self.assertEqual(record['hire_id'], HIRE_ID_ONE)
        with self.assertRaises(EquipmentHireStorageError):
            memory.list_hires(TENANT_A)
        other_memory = PilotEquipmentHireRegistry(':memory:')
        self.addCleanup(other_memory.close)
        self.assertIsNone(other_memory.get_hire(TENANT_A, HIRE_ID_ONE))

        capped = PilotEquipmentHireRegistry(
            ':memory:', now=lambda: T0, max_hires_per_tenant=2)
        self.addCleanup(capped.close)
        for index in range(2):
            capped.create_hire(
                TENANT_A, equipment_label=f'equipment-cap-{index}',
                supplier_label=f'supplier-cap-{index}', hire_start=T0,
                hire_end=T0 + H, rate_minor=100, currency_code='AUD')
        with self.assertRaises(EquipmentHireLimitError) as caught:
            capped.create_hire(
                TENANT_A, equipment_label='equipment-cap-3',
                supplier_label='supplier-cap-3', hire_start=T0,
                hire_end=T0 + H, rate_minor=100, currency_code='AUD')
        self.assertEqual(
            str(caught.exception), 'Equipment hire record limit reached')
        self.assertEqual(capped.list_hires(TENANT_A)['count'], 2)
        self.assertEqual(capped.list_events(TENANT_A)['count'], 2)
        self.assertEqual(capped.list_hires(TENANT_B)['count'], 0)

        bad_clock = PilotEquipmentHireRegistry(
            ':memory:', now=lambda: 'not-a-clock')
        self.addCleanup(bad_clock.close)
        with self.assertRaises(EquipmentHireValidationError) as caught:
            bad_clock.create_hire(
                TENANT_A, equipment_label='equipment-clock',
                supplier_label='supplier-clock', hire_start=T0,
                hire_end=T0 + H, rate_minor=100, currency_code='AUD')
        self.assertEqual(
            str(caught.exception), 'Equipment hire registry clock is invalid')
        self.assertEqual(bad_clock.list_hires(TENANT_A)['items'], [])
        bad_generator = PilotEquipmentHireRegistry(
            ':memory:', now=lambda: T0,
            id_generator=lambda prefix: 'bad')
        self.addCleanup(bad_generator.close)
        with self.assertRaises(EquipmentHireValidationError) as caught:
            bad_generator.create_hire(
                TENANT_A, equipment_label='equipment-gen',
                supplier_label='supplier-gen', hire_start=T0,
                hire_end=T0 + H, rate_minor=100, currency_code='AUD')
        self.assertEqual(
            str(caught.exception),
            'Equipment hire id generator is invalid')
        fixed_id = 'eqh_' + 'a' * 24
        collision = PilotEquipmentHireRegistry(
            ':memory:', now=lambda: T0,
            id_generator=lambda prefix: fixed_id)
        self.addCleanup(collision.close)
        first = collision.create_hire(
            TENANT_A, equipment_label='equipment-col',
            supplier_label='supplier-col', hire_start=T0,
            hire_end=T0 + H, rate_minor=100, currency_code='AUD')
        self.assertEqual(first['hire_id'], fixed_id)
        with self.assertRaises(EquipmentHireStorageError) as caught:
            collision.create_hire(
                TENANT_A, equipment_label='equipment-col-2',
                supplier_label='supplier-col-2', hire_start=T0,
                hire_end=T0 + H, rate_minor=100, currency_code='AUD')
        self.assertEqual(
            str(caught.exception),
            'Could not allocate equipment hire id')
        self.assertEqual(collision.list_hires(TENANT_A)['count'], 1)
        self.assertEqual(collision.list_events(TENANT_A)['count'], 1)

        for settings in (
                {'max_hires_per_tenant': 0},
                {'max_hires_per_tenant': True},
                {'max_hires_per_tenant': HARD_MAX_HIRES_PER_TENANT + 1}):
            with self.assertRaises(EquipmentHireValidationError):
                PilotEquipmentHireRegistry(':memory:', **settings)
        with self.assertRaises(EquipmentHireValidationError):
            PilotEquipmentHireRegistry(None)
        with self.assertRaises(EquipmentHireValidationError):
            PilotEquipmentHireRegistry(':memory:', now='not-callable')
        with self.assertRaises(EquipmentHireValidationError):
            PilotEquipmentHireRegistry(':memory:', id_generator='no')
        symlink = self.root / 'symlink.sqlite3'
        symlink.symlink_to(self.path)
        with self.assertRaises(EquipmentHireStorageError) as caught:
            PilotEquipmentHireRegistry(symlink)
        self.assertEqual(
            str(caught.exception),
            'Equipment hire registry storage unavailable')
        self.assertNotIn(str(self.root), str(caught.exception))


class EquipmentHireSafetyTests(EquipmentHireBase):
    def test_timezone_labels_rate_edges_and_strict_json(self):
        plus10 = timezone(timedelta(hours=10))
        start = datetime(2027, 1, 16, 6, 30, 15, 123456, tzinfo=plus10)
        end = '2027-01-16T10:30:15.223456+10:00'
        record = self.registry.create_hire(
            TENANT_A,
            equipment_label='  Equipment-NFKC-01  ',
            supplier_label='  Supplier-NFKC-01  ',
            hire_start=start, hire_end=end, rate_minor=0,
            currency_code='eur', actor='actor-01',
            at='2027-01-16T06:30:15.123456+10:00')
        self.assertEqual(record['equipment_label'], 'Equipment-NFKC-01')
        self.assertEqual(record['supplier_label'], 'Supplier-NFKC-01')
        self.assertEqual(record['hire_start'],
                         '2027-01-15T20:30:15.123456+00:00')
        self.assertEqual(record['hire_end'],
                         '2027-01-16T00:30:15.223456+00:00')
        self.assertEqual(record['created_at'],
                         '2027-01-15T20:30:15.123456+00:00')
        self.assertEqual(record['currency_code'], 'EUR')
        self.assertEqual(record['rate_minor'], 0)
        self.assertEqual(set(record), HIRE_KEYS)
        self.assertIsInstance(
            json.dumps(record, sort_keys=True, allow_nan=False), str)
        events = self.events()
        self.assertEqual(events['items'][0]['at'],
                         '2027-01-15T20:30:15.123456+00:00')
        self.assertEqual(
            json.dumps(events, sort_keys=True, allow_nan=False),
            json.dumps(events, sort_keys=True, allow_nan=False))
        self.advance(5)
        on_hire = self.registry.start_hire(
            TENANT_A, record['hire_id'],
            at='2027-01-16T06:30:20.123456+10:00')
        self.assertEqual(on_hire['on_hire_at'],
                         '2027-01-15T20:30:20.123456+00:00')
        self.assertEqual(self.registry.list_hires(
            TENANT_A, equipment_label='  equipment-nfkc-01  ',
            supplier_label='supplier-nfkc-01')['items'], [on_hire])
        for index, rate in enumerate((0, 1, 125000, MAX_RATE_MINOR)):
            item = self.create(
                equipment_label=f'equipment-rate-edge-{index}',
                supplier_label='supplier-rate-edge',
                rate_minor=rate, currency_code=None)
            self.assertEqual(item['rate_minor'], rate)
            self.assertIsNone(item['currency_code'])
        for currency in ('AUD', 'USD', 'NZD', 'GBP', 'EUR'):
            item = self.create(
                equipment_label=f'equipment-ccy-{currency}',
                supplier_label='supplier-ccy', rate_minor=1,
                currency_code=currency.lower())
            self.assertEqual(item['currency_code'], currency)

    def test_determinism_no_external_calls_logging_secrets_or_pii(self):
        def build():
            clock = [T0]
            sequence = [0]

            def next_id(prefix):
                sequence[0] += 1
                return prefix + '%024x' % sequence[0]

            registry = PilotEquipmentHireRegistry(
                ':memory:', now=lambda: clock[0], id_generator=next_id)
            created = registry.create_hire(
                TENANT_A, equipment_label='Equipment-Det-01',
                supplier_label='Supplier-Det-01', hire_start=T0,
                hire_end=T0 + 12 * H, rate_minor=4200,
                currency_code='AUD', actor='det-actor')
            clock[0] += 60
            on_hire = registry.start_hire(
                TENANT_A, created['hire_id'], actor='det-actor')
            clock[0] += 60
            overdue = registry.mark_overdue(
                TENANT_A, created['hire_id'], actor='det-actor')
            clock[0] += 60
            returned = registry.mark_returned(
                TENANT_A, created['hire_id'], actor='det-actor')
            clock[0] += 60
            closed = registry.close_hire(
                TENANT_A, created['hire_id'], actor='det-actor')
            return (created, on_hire, overdue, returned, closed,
                    registry.list_events(TENANT_A),
                    registry.get_hire(TENANT_A, created['hire_id']))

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
            self.registry.start_hire(TENANT_A, stored['hire_id'])
            self.registry.mark_returned(TENANT_A, stored['hire_id'])
            self.registry.get_hire(TENANT_A, stored['hire_id'])
            self.registry.list_hires(TENANT_A)
            self.events(TENANT_A)
        self.assertEqual(left, right)
        self.assertEqual(out.getvalue(), '')
        self.assertEqual(err.getvalue(), '')
        self.assertFalse(marker.exists())
        self.assertEqual(left[0]['status'], 'booked')
        self.assertEqual(left[1]['status'], 'on_hire')
        self.assertEqual(left[2]['status'], 'overdue')
        self.assertEqual(left[3]['status'], 'returned')
        self.assertEqual(left[4]['status'], 'closed')
        self.assertEqual(left[5]['count'], 5)
        self.assertEqual(left[6], left[4])

        secret = 'password=' + SECRET_SENTINEL
        for call in (
                lambda: self.create(equipment_label=secret),
                lambda: self.create(supplier_label=secret),
                lambda: self.create(tenant=secret),
                lambda: self.create(actor=secret),
                lambda: self.create(equipment_label=PII_EMAIL),
                lambda: self.create(supplier_label=PII_PHONE),
                lambda: self.create(equipment_label='bad\x00'),
                lambda: self.create(rate_minor='125000'),
                lambda: self.create(hire_start=T0 + H, hire_end=T0),
                lambda: self.create(customer='synthetic-customer'),
                lambda: self.create(price_total=1000)):
            with self.assertRaises(EquipmentHireError) as caught:
                call()
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
            self.assertNotIn(PII_EMAIL, str(caught.exception))
            self.assertNotIn(PII_PHONE, str(caught.exception))
            self.assertNotIn(str(self.root), str(caught.exception))
        tables, dump = self.db_dump()
        self.assertEqual(tables, [EVENTS_TABLE, HIRES_TABLE])
        self.assertNotIn(SECRET_SENTINEL, dump)
        self.assertNotIn(SECRET_SENTINEL.lower(), dump.lower())
        self.assertNotIn(PII_EMAIL, dump)
        self.assertNotIn(PII_PHONE, dump)
        self.assertIsInstance(
            json.dumps(left[4], sort_keys=True, allow_nan=False), str)
        self.assertEqual(left[4]['record_source'], HIRE_SOURCE)
        self.assertEqual(left[4]['rate_source'], RATE_SOURCE)
        self.assertFalse(left[4]['price_fetched'])
        self.assertFalse(left[4]['rate_calculated'])
        self.assertFalse(left[4]['currency_conversion_performed'])
        self.assertEqual(left[4]['external_calls'], 0)


if __name__ == '__main__':
    unittest.main()
