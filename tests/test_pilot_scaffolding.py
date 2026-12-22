"""A406 deterministic synthetic tests for the pilot scaffolding registry.

Disposable temp SQLite files under the SSD TMPDIR, injected deterministic
clock/id generator and synthetic tenant/structure/site/type/status labels,
caller-supplied inspection-due dates and warning windows only. No real
scaffolding inspection, certification, compliance/regulatory claim, people,
personal data, customers, prices, secrets, provider/network/email/deployment
calls or external sources are used.
"""
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, datetime, timedelta, timezone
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

from corridor_lifeline.pilot_scaffolding import (
    DEFAULT_LIST_LIMIT,
    DEFAULT_MAX_SCAFFOLDS_PER_TENANT,
    DEFAULT_WARNING_WINDOW_DAYS,
    DUE_STATES,
    EVENTS_TABLE,
    EVENT_ACTIONS,
    HARD_MAX_SCAFFOLDS_PER_TENANT,
    LEGAL_TRANSITIONS,
    MAX_ACTOR_CHARS,
    MAX_LABEL_CHARS,
    MAX_LIST_LIMIT,
    MAX_LIST_OFFSET,
    MAX_TENANT_ID_LENGTH,
    MAX_WARNING_WINDOW_DAYS,
    RECORDS_TABLE,
    RECORD_SOURCE,
    REDACTED,
    SCAFFOLD_ID_BYTES,
    SCAFFOLD_ID_PATTERN,
    SCAFFOLD_ID_PREFIX,
    SCAFFOLD_STATUSES,
    PilotScaffoldingRegistry,
    ScaffoldingConflictError,
    ScaffoldingError,
    ScaffoldingLimitError,
    ScaffoldingNotFoundError,
    ScaffoldingRegistry,
    ScaffoldingSecretError,
    ScaffoldingStateError,
    ScaffoldingStorageError,
    ScaffoldingStore,
    ScaffoldingValidationError,
    PilotScaffoldingStore,
    evaluate_scaffolding_due,
)

T0 = 1_800_000_000.0
TENANT_A = 'ten_a406_alpha'
TENANT_B = 'ten_a406_bravo'
TENANT_C = 'ten_a406_charlie'
SCAFFOLD_ID_ONE = 'sca_' + '0' * 23 + '1'
SCAFFOLD_ID_TWO = 'sca_' + '0' * 23 + '2'
SECRET_SENTINEL = 'SYNTHETIC-A406-SECRET-7d2e'
PII_EMAIL = 'synthetic.person@example.test'
PII_PHONE = '+61 400 000 000'
SCAFFOLD_RE = re.compile(SCAFFOLD_ID_PATTERN)
SCAFFOLD_KEYS = {
    'scaffold_id', 'tenant_id', 'structure_label', 'site_label',
    'scaffold_type_label', 'inspection_due_date', 'warning_window_days',
    'status', 'is_erected', 'is_in_use', 'is_quarantined', 'is_dismantled',
    'days_until_due', 'is_due_soon', 'is_overdue', 'due_state',
    'evaluated_at', 'revision', 'created_by', 'created_at', 'updated_by',
    'updated_at', 'status_changed_by', 'status_changed_at', 'in_use_at',
    'quarantined_at', 'dismantled_at', 'record_source',
    'caller_supplied_only', 'real_inspection_verified',
    'certification_claimed', 'compliance_or_regulatory_claim',
    'external_calls',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'scaffold_id', 'action', 'actor', 'at', 'detail',
}
CREATED_DETAIL_KEYS = {
    'structure_label', 'site_label', 'scaffold_type_label',
    'inspection_due_date', 'warning_window_days', 'status', 'revision',
}


def iso_from_epoch(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat(
        timespec='microseconds')


class ScaffoldingBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / 'vault' / 'scaffolding.sqlite3'
        self.clock = [T0]
        self._sequence = 0

        def next_id(prefix):
            self._sequence += 1
            return prefix + '%024x' % self._sequence

        self.registry = PilotScaffoldingRegistry(
            self.path, now=lambda: self.clock[0], id_generator=next_id)
        self.addCleanup(self.registry.close)

    def advance(self, seconds):
        self.clock[0] += seconds

    def create(self, *, tenant=TENANT_A,
               structure_label='structure-synth-alpha-01',
               site_label='site-synth-north',
               scaffold_type_label='mobile-tower',
               inspection_due_date='2027-01-20', warning_window_days=7,
               status='erected', actor='tenant-admin-actor',
               scaffold_id=None, at=None, **kwargs):
        params = {
            'structure_label': structure_label,
            'site_label': site_label,
            'scaffold_type_label': scaffold_type_label,
            'inspection_due_date': inspection_due_date,
            'warning_window_days': warning_window_days,
            'status': status,
            'actor': actor,
            'scaffold_id': scaffold_id,
            'at': at,
        }
        params.update(kwargs)
        return self.registry.create_scaffold(tenant, **params)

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


class ScaffoldingCreationTests(ScaffoldingBase):
    def test_create_fields_defaults_events_aliases_and_constants(self):
        created = self.registry.create_scaffold(
            TENANT_A,
            structure_label='  Structure-Synth-01  ',
            site_label='  Site-Synth-North  ',
            scaffold_type_label='  Mobile-Tower  ',
            inspection_due_date='2027-01-20',
            warning_window_days=7,
            actor='admin-actor-01')
        self.assertEqual(set(created), SCAFFOLD_KEYS)
        self.assertRegex(created['scaffold_id'], SCAFFOLD_RE)
        self.assertEqual(created['scaffold_id'], SCAFFOLD_ID_ONE)
        self.assertEqual(created['tenant_id'], TENANT_A)
        self.assertEqual(created['structure_label'], 'Structure-Synth-01')
        self.assertEqual(created['site_label'], 'Site-Synth-North')
        self.assertEqual(created['scaffold_type_label'], 'Mobile-Tower')
        self.assertEqual(created['inspection_due_date'], '2027-01-20')
        self.assertEqual(created['warning_window_days'], 7)
        self.assertEqual(created['status'], 'erected')
        self.assertTrue(created['is_erected'])
        self.assertFalse(created['is_in_use'])
        self.assertFalse(created['is_quarantined'])
        self.assertFalse(created['is_dismantled'])
        self.assertEqual(created['days_until_due'], 5)
        self.assertTrue(created['is_due_soon'])
        self.assertFalse(created['is_overdue'])
        self.assertEqual(created['due_state'], 'due_soon')
        self.assertEqual(created['evaluated_at'], iso_from_epoch(T0))
        self.assertEqual(created['revision'], 1)
        self.assertEqual(created['created_by'], 'admin-actor-01')
        self.assertEqual(created['created_at'], iso_from_epoch(T0))
        self.assertEqual(created['updated_by'], 'admin-actor-01')
        self.assertEqual(created['updated_at'], iso_from_epoch(T0))
        self.assertEqual(created['status_changed_by'], 'admin-actor-01')
        self.assertEqual(created['status_changed_at'], iso_from_epoch(T0))
        for key in ('in_use_at', 'quarantined_at', 'dismantled_at'):
            self.assertIsNone(created[key])
        self.assertEqual(created['record_source'], RECORD_SOURCE)
        self.assertTrue(created['caller_supplied_only'])
        self.assertFalse(created['real_inspection_verified'])
        self.assertFalse(created['certification_claimed'])
        self.assertFalse(created['compliance_or_regulatory_claim'])
        self.assertEqual(created['external_calls'], 0)
        self.assertEqual(self.registry.get_scaffold(
            TENANT_A, SCAFFOLD_ID_ONE), created)
        self.assertEqual(self.registry.list_scaffolds(TENANT_A),
                         {'items': [created], 'count': 1,
                          'evaluated_at': iso_from_epoch(T0)})
        self.assertIsNone(self.registry.get_scaffold(
            TENANT_A, 'sca_' + 'f' * 24))
        events = self.events()
        self.assertEqual(events['count'], 1)
        event = events['items'][0]
        self.assertEqual(set(event), EVENT_KEYS)
        self.assertEqual(event['event_id'], 1)
        self.assertEqual(event['tenant_id'], TENANT_A)
        self.assertEqual(event['scaffold_id'], SCAFFOLD_ID_ONE)
        self.assertEqual(event['action'], 'created')
        self.assertEqual(event['actor'], 'admin-actor-01')
        self.assertEqual(event['at'], iso_from_epoch(T0))
        self.assertEqual(set(event['detail']), CREATED_DETAIL_KEYS)
        self.assertEqual(event['detail'], {
            'structure_label': 'Structure-Synth-01',
            'site_label': 'Site-Synth-North',
            'scaffold_type_label': 'Mobile-Tower',
            'inspection_due_date': '2027-01-20',
            'warning_window_days': 7,
            'status': 'erected',
            'revision': 1,
        })
        for forbidden in ('price', 'currency', 'cost', 'customer', 'email',
                          'phone', 'address', 'password', 'token', 'cookie',
                          'licence', 'certificate_number', 'deleted_at'):
            self.assertNotIn(forbidden, json.dumps(created).lower())
        self.assertEqual({path.name for path in self.path.parent.iterdir()},
                         {'scaffolding.sqlite3'})

        self.advance(30)
        defaults = self.create(
            structure_label='structure-synth-beta-02',
            site_label='site-synth-south',
            scaffold_type_label='frame-synth',
            inspection_due_date=date(2027, 2, 1), actor=None)
        self.assertEqual(defaults['scaffold_id'], SCAFFOLD_ID_TWO)
        self.assertEqual(defaults['warning_window_days'],
                         DEFAULT_WARNING_WINDOW_DAYS)
        self.assertEqual(defaults['days_until_due'], 17)
        self.assertEqual(defaults['due_state'], 'scheduled')
        self.assertFalse(defaults['is_due_soon'])
        self.assertFalse(defaults['is_overdue'])
        self.assertEqual(defaults['created_by'], 'system')
        self.assertEqual(defaults['evaluated_at'], iso_from_epoch(T0 + 30))
        self.assertEqual(self.events()['count'], 2)
        explicit = self.create(
            structure_label='structure-synth-charlie-03',
            inspection_due_date='2027-01-10', warning_window_days=0,
            status='in-use', scaffold_id='sca_' + '0' * 23 + '9')
        self.assertEqual(explicit['scaffold_id'], 'sca_' + '0' * 23 + '9')
        self.assertEqual(explicit['status'], 'in_use')
        self.assertTrue(explicit['is_in_use'])
        self.assertEqual(explicit['in_use_at'], explicit['created_at'])
        self.assertTrue(explicit['is_overdue'])
        self.assertEqual(explicit['days_until_due'], -5)
        self.assertEqual(explicit['due_state'], 'overdue')
        self.assertEqual(SCAFFOLD_STATUSES,
                         ('erected', 'in_use', 'quarantined', 'dismantled'))
        self.assertEqual(LEGAL_TRANSITIONS, {
            'erected': ('in_use', 'quarantined', 'dismantled'),
            'in_use': ('quarantined', 'dismantled'),
            'quarantined': ('in_use', 'dismantled'),
            'dismantled': (),
        })
        self.assertEqual(EVENT_ACTIONS, ('created', 'status_changed'))
        self.assertEqual(DUE_STATES,
                         ('scheduled', 'due_soon', 'overdue', 'dismantled'))
        self.assertEqual(SCAFFOLD_ID_PREFIX, 'sca_')
        self.assertEqual(SCAFFOLD_ID_BYTES, 12)
        self.assertEqual(RECORD_SOURCE, 'caller_supplied_synthetic')
        self.assertEqual(MAX_WARNING_WINDOW_DAYS, 3650)
        self.assertEqual(DEFAULT_LIST_LIMIT, 200)
        self.assertEqual(MAX_LIST_LIMIT, 500)
        self.assertEqual(MAX_LIST_OFFSET, 100000)
        self.assertEqual(DEFAULT_MAX_SCAFFOLDS_PER_TENANT, 5000)
        self.assertEqual(HARD_MAX_SCAFFOLDS_PER_TENANT, 20000)
        self.assertEqual(REDACTED, '[REDACTED]')
        self.assertIs(ScaffoldingRegistry, PilotScaffoldingRegistry)
        self.assertIs(PilotScaffoldingStore, PilotScaffoldingRegistry)
        self.assertIs(ScaffoldingStore, PilotScaffoldingRegistry)
        self.assertTrue(issubclass(ScaffoldingSecretError,
                                   ScaffoldingValidationError))
        self.assertEqual(ScaffoldingNotFoundError.status, 404)
        self.assertEqual(ScaffoldingStorageError.status, 503)

    def test_explicit_duplicate_and_same_id_other_tenant(self):
        created = self.create(scaffold_id=SCAFFOLD_ID_ONE)
        events_before = self.events()['count']
        with self.assertRaises(ScaffoldingConflictError) as caught:
            self.create(scaffold_id=SCAFFOLD_ID_ONE,
                        structure_label='duplicate-' + SECRET_SENTINEL)
        self.assertEqual(
            str(caught.exception), 'Scaffolding record already exists')
        self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.events()['count'], events_before)
        other = self.create(
            tenant=TENANT_B, scaffold_id=SCAFFOLD_ID_ONE,
            structure_label='structure-bravo-01',
            site_label='site-bravo-01')
        self.assertEqual(other['scaffold_id'], SCAFFOLD_ID_ONE)
        self.assertEqual(other['tenant_id'], TENANT_B)
        self.assertEqual(self.registry.list_scaffolds(TENANT_A)['count'], 1)
        self.assertEqual(self.registry.list_scaffolds(TENANT_B)['count'], 1)
        self.assertEqual(self.events(TENANT_A)['count'], 1)
        self.assertEqual(self.events(TENANT_B)['count'], 1)
        self.assertEqual(created['status'], 'erected')

    def test_validation_secret_pii_free_no_mutation_and_extra_fields(self):
        baseline = self.create()
        dump_before = self.db_dump()
        events_before = self.events()['count']
        bad_calls = [
            {'tenant': None}, {'tenant': ''}, {'tenant': ' bad'},
            {'tenant': 'ten ant'},
            {'tenant': 'x' * (MAX_TENANT_ID_LENGTH + 1)},
            {'tenant': 'token:abc'}, {'tenant': PII_EMAIL},
            {'structure_label': None}, {'structure_label': ''},
            {'structure_label': '   '}, {'structure_label': 42},
            {'structure_label': 'x' * (MAX_LABEL_CHARS + 1)},
            {'structure_label': 'bad\x00control'},
            {'structure_label': 'bad\x1fcontrol'},
            {'structure_label': 'bad\x7fcontrol'},
            {'structure_label': 'password=' + SECRET_SENTINEL},
            {'structure_label': 'Bearer ' + SECRET_SENTINEL},
            {'structure_label': 'sk-' + 'A' * 24},
            {'structure_label': PII_EMAIL}, {'structure_label': PII_PHONE},
            {'site_label': None}, {'site_label': ''}, {'site_label': '   '},
            {'site_label': 7}, {'site_label': 'x' * (MAX_LABEL_CHARS + 1)},
            {'site_label': 'bad\tcontrol'},
            {'site_label': 'secret=' + SECRET_SENTINEL},
            {'site_label': PII_EMAIL}, {'site_label': PII_PHONE},
            {'scaffold_type_label': None}, {'scaffold_type_label': ''},
            {'scaffold_type_label': '  '}, {'scaffold_type_label': 7},
            {'scaffold_type_label': 'x' * (MAX_LABEL_CHARS + 1)},
            {'scaffold_type_label': 'bad\ncontrol'},
            {'scaffold_type_label': 'token=' + SECRET_SENTINEL},
            {'scaffold_type_label': PII_EMAIL},
            {'inspection_due_date': None}, {'inspection_due_date': ''},
            {'inspection_due_date': 20270120},
            {'inspection_due_date': '2027-1-20'},
            {'inspection_due_date': '2027-02-30'},
            {'inspection_due_date': '2027-01-20 '},
            {'inspection_due_date': datetime(2027, 1, 20)},
            {'inspection_due_date': 'not-a-date'},
            {'warning_window_days': None},
            {'warning_window_days': -1},
            {'warning_window_days': MAX_WARNING_WINDOW_DAYS + 1},
            {'warning_window_days': True},
            {'warning_window_days': 7.0},
            {'warning_window_days': '7'},
            {'warning_window_days': 'secret:' + SECRET_SENTINEL},
            {'status': None}, {'status': ''}, {'status': 'active'},
            {'status': 'Dismantled'}, {'status': 3},
            {'status': 'in_use '}, {'status': 'in-use-x'},
            {'status': 'secret:' + SECRET_SENTINEL},
            {'actor': 7}, {'actor': ''}, {'actor': '   '},
            {'actor': 'bad\x00actor'},
            {'actor': 'x' * (MAX_ACTOR_CHARS + 1)},
            {'actor': 'password=' + SECRET_SENTINEL},
            {'actor': PII_EMAIL}, {'actor': PII_PHONE},
            {'scaffold_id': 'bad-id'}, {'scaffold_id': 'sca_xyz'},
            {'at': '2027-01-15T08:00:00'},
            {'at': 'not-a-time'}, {'at': True},
        ]
        for call in bad_calls:
            params = dict(call)
            tenant = params.pop('tenant', TENANT_A)
            with self.subTest(call=call):
                if tenant != TENANT_A:
                    with self.assertRaises(ScaffoldingValidationError
                                           ) as caught:
                        self.create(tenant=tenant)
                else:
                    with self.assertRaises(ScaffoldingValidationError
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
        self.assertEqual(self.registry.get_scaffold(
            TENANT_A, baseline['scaffold_id']), baseline)
        for extra in (
                {'customer_label': 'synthetic-customer'},
                {'certificate_number': 'SYNTH-CERT-01'},
                {'contact_email': 'x@y.test'},
                {'inspection_result': 'pass'},
                {'note': 'synthetic free-text'}):
            with self.subTest(extra=extra):
                with self.assertRaises(ScaffoldingValidationError) as caught:
                    self.create(**extra)
                self.assertEqual(
                    str(caught.exception),
                    'Unsupported fields are not accepted')
        self.assertEqual(self.db_dump(), dump_before)
        self.assertNotIn(SECRET_SENTINEL, self.db_dump()[1])


class ScaffoldingDueTests(ScaffoldingBase):
    def test_due_arithmetic_boundaries_clock_and_explicit_at(self):
        self.assertEqual(evaluate_scaffolding_due(
            '2027-01-20', 0, status='erected', today='2027-01-20')['due_state'],
            'due_soon')
        self.assertEqual(evaluate_scaffolding_due(
            '2027-01-21', 0, status='erected',
            today='2027-01-20')['due_state'], 'scheduled')
        self.assertEqual(evaluate_scaffolding_due(
            '2027-01-21', 1, status='erected',
            today='2027-01-20')['due_state'], 'due_soon')
        self.assertEqual(evaluate_scaffolding_due(
            '2027-01-22', 1, status='erected',
            today='2027-01-20')['due_state'], 'scheduled')
        overdue = evaluate_scaffolding_due(
            '2027-01-19', 0, status='erected', today='2027-01-20')
        self.assertEqual(overdue, {
            'days_until_due': -1,
            'is_due_soon': False,
            'is_overdue': True,
            'due_state': 'overdue',
        })
        dismantled = evaluate_scaffolding_due(
            '2027-01-19', 7, status='dismantled', today='2027-01-20')
        self.assertEqual(dismantled, {
            'days_until_due': -1,
            'is_due_soon': False,
            'is_overdue': False,
            'due_state': 'dismantled',
        })
        boundary = evaluate_scaffolding_due(
            '2027-01-23', 3, status='erected', today='2027-01-20')
        self.assertEqual(boundary['days_until_due'], 3)
        self.assertTrue(boundary['is_due_soon'])
        self.assertFalse(boundary['is_overdue'])
        with self.assertRaises(ScaffoldingValidationError):
            evaluate_scaffolding_due(
                '2027-01-20', -1, status='erected', today='2027-01-20')
        with self.assertRaises(ScaffoldingValidationError):
            evaluate_scaffolding_due(
                '2027-01-20', 7, status='unknown', today='2027-01-20')

        record = self.create(
            structure_label='structure-boundary-01',
            inspection_due_date='2027-01-20',
            warning_window_days=3, at=T0)
        self.assertEqual(record['days_until_due'], 5)
        self.assertEqual(record['due_state'], 'scheduled')
        self.assertFalse(record['is_due_soon'])
        at_scheduled = '2027-01-16T23:59:59.999999+00:00'
        got = self.registry.get_scaffold(
            TENANT_A, record['scaffold_id'], at=at_scheduled)
        self.assertEqual(got['days_until_due'], 4)
        self.assertEqual(got['due_state'], 'scheduled')
        self.assertEqual(got['evaluated_at'], at_scheduled)
        got = self.registry.get_scaffold(
            TENANT_A, record['scaffold_id'],
            at='2027-01-17T10:00:00+10:00')
        self.assertEqual(got['days_until_due'], 3)
        self.assertTrue(got['is_due_soon'])
        self.assertEqual(got['evaluated_at'],
                         '2027-01-17T00:00:00.000000+00:00')
        got = self.registry.get_scaffold(
            TENANT_A, record['scaffold_id'],
            at='2027-01-20T23:59:59+00:00')
        self.assertEqual(got['days_until_due'], 0)
        self.assertTrue(got['is_due_soon'])
        self.assertFalse(got['is_overdue'])
        got = self.registry.get_scaffold(
            TENANT_A, record['scaffold_id'],
            at='2027-01-21T00:00:00+00:00')
        self.assertEqual(got['days_until_due'], -1)
        self.assertFalse(got['is_due_soon'])
        self.assertTrue(got['is_overdue'])
        self.assertEqual(got['due_state'], 'overdue')
        with self.assertRaises(ScaffoldingValidationError):
            self.registry.get_scaffold(
                TENANT_A, record['scaffold_id'], at='2027-01-20')
        with self.assertRaises(ScaffoldingValidationError):
            self.registry.list_scaffolds(TENANT_A, due_state='invalid')
        with self.assertRaises(ScaffoldingValidationError):
            self.registry.list_scaffolds(TENANT_A, at='bad-time')

    def test_rollups_site_type_status_and_due_filters(self):
        a = self.create(
            structure_label='structure-r1', site_label='Site-North',
            scaffold_type_label='Tower-A', inspection_due_date='2027-01-17',
            warning_window_days=3, status='erected',
            scaffold_id='sca_' + '0' * 23 + 'a', at=T0)
        b = self.create(
            structure_label='structure-r2', site_label='Site-North',
            scaffold_type_label='Frame-B', inspection_due_date='2027-01-16',
            warning_window_days=1, status='in_use',
            scaffold_id='sca_' + '0' * 23 + 'b', at=T0)
        c = self.create(
            structure_label='structure-r3', site_label='Site-South',
            scaffold_type_label='Tower-A', inspection_due_date='2027-01-14',
            warning_window_days=7, status='dismantled',
            scaffold_id='sca_' + '0' * 23 + 'c', at=T0)
        listing = self.registry.list_scaffolds(TENANT_A)
        self.assertEqual(listing['count'], 3)
        self.assertEqual([item['scaffold_id'] for item in listing['items']],
                         [a['scaffold_id'], b['scaffold_id'], c['scaffold_id']])
        self.assertEqual(self.registry.list_scaffolds(
            TENANT_A, due_state='due_soon')['items'], [a, b])
        self.assertEqual(self.registry.list_scaffolds(
            TENANT_A, status='dismantled')['items'], [c])
        self.assertEqual(self.registry.list_scaffolds(
            TENANT_A, site_label=' site-north ')['count'], 2)
        self.assertEqual(self.registry.list_scaffolds(
            TENANT_A, scaffold_type_label='tower-a')['count'], 2)
        self.assertEqual(self.registry.list_scaffolds(
            TENANT_A, structure_label='STRUCTURE-R2')['items'], [b])
        due = self.registry.due_scaffolds(TENANT_A)
        self.assertEqual(due['count'], 2)
        self.assertEqual([item['scaffold_id'] for item in due['items']],
                         [b['scaffold_id'], a['scaffold_id']])
        self.assertEqual(due['overdue_total'], 0)
        self.assertEqual(due['due_soon_total'], 2)
        self.assertEqual(due['evaluated_at'], iso_from_epoch(T0))
        paged = self.registry.due_scaffolds(TENANT_A, limit=1, offset=1)
        self.assertEqual([item['scaffold_id'] for item in paged['items']],
                         [a['scaffold_id']])
        self.assertEqual(paged['overdue_total'], 0)
        self.assertEqual(paged['due_soon_total'], 2)
        overdue_later = self.registry.due_scaffolds(
            TENANT_A, at='2027-01-18T00:00:00+00:00')
        self.assertEqual([item['scaffold_id']
                          for item in overdue_later['items']],
                         [b['scaffold_id'], a['scaffold_id']])
        self.assertEqual(overdue_later['overdue_total'], 2)
        self.assertEqual(overdue_later['due_soon_total'], 0)
        rollup = self.registry.rollup(TENANT_A)
        self.assertEqual(rollup['tenant_id'], TENANT_A)
        self.assertEqual(rollup['evaluated_at'], iso_from_epoch(T0))
        self.assertEqual(rollup['total'], 3)
        self.assertEqual(rollup['status_counts'], {
            'erected': 1, 'in_use': 1, 'quarantined': 0, 'dismantled': 1})
        self.assertEqual(rollup['by_status'], rollup['status_counts'])
        self.assertEqual(rollup['due_soon_count'], 2)
        self.assertEqual(rollup['overdue_count'], 0)
        self.assertEqual(sorted(rollup['by_site']), ['Site-North', 'Site-South'])
        self.assertEqual(rollup['by_site']['Site-North']['scaffold_count'], 2)
        self.assertEqual(rollup['by_site']['Site-North']['due_soon_count'], 2)
        self.assertEqual(rollup['by_site']['Site-North']['status_counts'], {
            'erected': 1, 'in_use': 1, 'quarantined': 0, 'dismantled': 0})
        self.assertEqual(rollup['by_site']['Site-South']['scaffold_count'], 1)
        self.assertEqual(rollup['by_type']['Tower-A']['scaffold_count'], 2)
        self.assertEqual(rollup['by_type']['Frame-B']['scaffold_count'], 1)
        rollup_later = self.registry.summary(
            TENANT_A, at='2027-01-18T00:00:00+00:00')
        self.assertEqual(rollup_later['due_soon_count'], 0)
        self.assertEqual(rollup_later['overdue_count'], 2)
        self.assertEqual(self.registry.rollup(TENANT_B)['total'], 0)
        self.assertEqual(self.registry.rollup(TENANT_B)['by_site'], {})

    def test_lifecycle_transitions_events_errors_and_foreign_denial(self):
        created = self.create(scaffold_id=SCAFFOLD_ID_ONE)
        with self.assertRaises(ScaffoldingStateError) as caught:
            self.registry.update_status(TENANT_A, SCAFFOLD_ID_ONE, 'erected')
        self.assertEqual(
            str(caught.exception),
            'Invalid scaffolding status transition from erected to erected')
        with self.assertRaises(ScaffoldingValidationError):
            self.registry.update_status(TENANT_A, SCAFFOLD_ID_ONE, 'bogus')
        with self.assertRaises(ScaffoldingStateError) as caught:
            self.registry.mark_in_use(TENANT_A, SCAFFOLD_ID_ONE,
                                      at=T0 - 1)
        self.assertEqual(
            str(caught.exception),
            'Status change time cannot precede the previous status timestamp')
        self.advance(10)
        in_use = self.registry.mark_in_use(
            TENANT_A, SCAFFOLD_ID_ONE, actor='use-actor')
        self.assertEqual(in_use['status'], 'in_use')
        self.assertTrue(in_use['is_in_use'])
        self.assertFalse(in_use['is_erected'])
        self.assertEqual(in_use['revision'], 2)
        self.assertEqual(in_use['updated_by'], 'use-actor')
        self.assertEqual(in_use['updated_at'], iso_from_epoch(T0 + 10))
        self.assertEqual(in_use['status_changed_at'], iso_from_epoch(T0 + 10))
        self.assertEqual(in_use['in_use_at'], iso_from_epoch(T0 + 10))
        self.assertIsNone(in_use['quarantined_at'])
        self.assertIsNone(in_use['dismantled_at'])
        events = self.events()
        self.assertEqual(events['count'], 2)
        self.assertEqual(events['items'][1], {
            'event_id': 2,
            'tenant_id': TENANT_A,
            'scaffold_id': SCAFFOLD_ID_ONE,
            'action': 'status_changed',
            'actor': 'use-actor',
            'at': iso_from_epoch(T0 + 10),
            'detail': {
                'from_status': 'erected',
                'to_status': 'in_use',
                'revision': 2,
            },
        })
        with self.assertRaises(ScaffoldingStateError) as caught:
            self.registry.mark_in_use(TENANT_A, SCAFFOLD_ID_ONE)
        self.assertEqual(
            str(caught.exception),
            'Invalid scaffolding status transition from in_use to in_use')
        self.advance(10)
        quarantined = self.registry.mark_quarantined(
            TENANT_A, SCAFFOLD_ID_ONE, actor='quarantine-actor')
        self.assertEqual(quarantined['status'], 'quarantined')
        self.assertEqual(quarantined['revision'], 3)
        self.assertEqual(quarantined['in_use_at'], iso_from_epoch(T0 + 10))
        self.assertEqual(quarantined['quarantined_at'], iso_from_epoch(T0 + 20))
        self.assertIsNone(quarantined['dismantled_at'])
        self.advance(10)
        released = self.registry.start_use(
            TENANT_A, SCAFFOLD_ID_ONE, actor='release-actor')
        self.assertEqual(released['status'], 'in_use')
        self.assertEqual(released['revision'], 4)
        self.assertEqual(released['in_use_at'], iso_from_epoch(T0 + 30))
        self.assertEqual(released['quarantined_at'], iso_from_epoch(T0 + 20))
        self.advance(10)
        dismantled = self.registry.dismantle_scaffold(
            TENANT_A, SCAFFOLD_ID_ONE, actor='dismantle-actor')
        self.assertEqual(dismantled['status'], 'dismantled')
        self.assertTrue(dismantled['is_dismantled'])
        self.assertEqual(dismantled['revision'], 5)
        self.assertEqual(dismantled['dismantled_at'], iso_from_epoch(T0 + 40))
        self.assertEqual(dismantled['due_state'], 'dismantled')
        self.assertFalse(dismantled['is_due_soon'])
        self.assertFalse(dismantled['is_overdue'])
        self.assertEqual(self.events()['count'], 5)
        for target in ('in_use', 'quarantined', 'dismantled'):
            with self.assertRaises(ScaffoldingStateError) as caught:
                self.registry.update_status(
                    TENANT_A, SCAFFOLD_ID_ONE, target)
            self.assertEqual(
                str(caught.exception),
                'Invalid scaffolding status transition '
                f'from dismantled to {target}')
        self.assertEqual(self.registry.get_scaffold(
            TENANT_A, SCAFFOLD_ID_ONE), dismantled)
        self.assertEqual(self.events()['count'], 5)

        direct = self.create(
            structure_label='structure-direct-dismantle',
            scaffold_id='sca_' + '0' * 23 + 'd')
        self.registry.mark_dismantled(TENANT_A, direct['scaffold_id'])
        self.assertEqual(self.registry.get_scaffold(
            TENANT_A, direct['scaffold_id'])['status'], 'dismantled')
        q = self.create(
            structure_label='structure-quarantine-dismantle',
            status='quarantined', scaffold_id='sca_' + '0' * 23 + 'f')
        self.assertEqual(q['quarantined_at'], q['created_at'])
        self.assertIsNone(q['in_use_at'])
        q_closed = self.registry.mark_dismantled(
            TENANT_A, q['scaffold_id'])
        self.assertEqual(q_closed['status'], 'dismantled')
        self.assertEqual(q_closed['quarantined_at'], q['quarantined_at'])
        with self.assertRaises(ScaffoldingValidationError) as caught:
            self.registry.update_status(
                TENANT_A, direct['scaffold_id'], 'in_use',
                reason='synthetic extra')
        self.assertEqual(
            str(caught.exception), 'Unsupported fields are not accepted')
        self.assertNotIn('synthetic extra', str(caught.exception))

        missing = 'sca_' + 'e' * 24
        for tenant in (TENANT_B, TENANT_C):
            for method in (self.registry.mark_in_use,
                           self.registry.mark_quarantined,
                           self.registry.mark_dismantled):
                with self.assertRaises(ScaffoldingNotFoundError) as caught:
                    method(tenant, missing)
                self.assertEqual(
                    str(caught.exception), 'Scaffolding record not found')
            self.assertIsNone(self.registry.get_scaffold(
                tenant, dismantled['scaffold_id']))
        self.assertEqual(self.registry.list_scaffolds(TENANT_A)['count'], 3)


class ScaffoldingListingIsolationTests(ScaffoldingBase):
    def test_list_filters_pagination_events_history_and_validation(self):
        first = self.create(
            structure_label='Structure-A', site_label='Site-A',
            scaffold_type_label='Tower-A', inspection_due_date='2027-02-01',
            scaffold_id='sca_' + '0' * 23 + 'a', at=T0)
        second = self.create(
            structure_label='Structure-B', site_label='Site-A',
            scaffold_type_label='Frame-B', inspection_due_date='2027-01-20',
            scaffold_id='sca_' + '0' * 23 + 'b', at=T0)
        self.advance(10)
        third = self.create(
            structure_label='Structure-C', site_label='Site-B',
            scaffold_type_label='Tower-A', inspection_due_date='2027-01-10',
            scaffold_id='sca_' + '0' * 23 + 'c', at=T0 + 20)
        other = self.create(
            tenant=TENANT_B, structure_label='Structure-A',
            site_label='Site-A', scaffold_type_label='Tower-A',
            inspection_due_date='2027-01-20',
            scaffold_id='sca_' + '0' * 23 + 'd', at=T0)
        self.registry.mark_in_use(TENANT_A, second['scaffold_id'])
        self.registry.mark_in_use(TENANT_A, first['scaffold_id'])
        self.registry.mark_quarantined(TENANT_A, second['scaffold_id'])
        listing = self.registry.list_scaffolds(TENANT_A)
        self.assertEqual(listing['count'], 3)
        self.assertEqual([item['scaffold_id'] for item in listing['items']],
                         [third['scaffold_id'], first['scaffold_id'],
                          second['scaffold_id']])
        self.assertEqual(self.registry.list_scaffolds(
            TENANT_A, status='quarantined')['items'],
            [self.registry.get_scaffold(TENANT_A, second['scaffold_id'])])
        self.assertEqual([item['scaffold_id'] for item in
                          self.registry.list_scaffolds(
                              TENANT_A, site_label='site-a')['items']],
                         [first['scaffold_id'], second['scaffold_id']])
        self.assertEqual([item['scaffold_id'] for item in
                          self.registry.list_scaffolds(
                              TENANT_A, scaffold_type_label='tower-a')['items']],
                         [third['scaffold_id'], first['scaffold_id']])
        self.assertEqual([item['scaffold_id'] for item in
                          self.registry.list_scaffolds(
                              TENANT_A,
                              structure_label='structure-c')['items']],
                         [third['scaffold_id']])
        self.assertEqual([item['scaffold_id'] for item in
                          self.registry.list_scaffolds(
                              TENANT_A, due_state='overdue')['items']],
                         [third['scaffold_id']])
        page = self.registry.list_scaffolds(TENANT_A, limit=1, offset=1)
        self.assertEqual(page['count'], 1)
        self.assertEqual(page['items'][0]['scaffold_id'], first['scaffold_id'])
        self.assertEqual(self.registry.list_scaffolds(
            TENANT_A, limit=2, offset=10),
            {'items': [], 'count': 0,
             'evaluated_at': iso_from_epoch(T0 + 10)})
        self.assertEqual(self.registry.list_scaffolds(TENANT_C)[
            'items'], [])
        self.assertEqual(other['tenant_id'], TENANT_B)
        for bad in (
                {'limit': 0}, {'limit': MAX_LIST_LIMIT + 1},
                {'limit': True}, {'limit': '1'}, {'offset': -1},
                {'offset': MAX_LIST_OFFSET + 1}, {'offset': True},
                {'status': 'Erected'}, {'status': 'unknown'},
                {'site_label': 'bad\x00site'}, {'site_label': ''},
                {'site_label': 'token=' + SECRET_SENTINEL},
                {'site_label': PII_EMAIL},
                {'scaffold_type_label': '   '},
                {'structure_label': PII_PHONE},
                {'due_state': 'Overdue'}):
            with self.subTest(bad=bad):
                with self.assertRaises(ScaffoldingValidationError) as caught:
                    self.registry.list_scaffolds(TENANT_A, **bad)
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
            scaffold_id=second['scaffold_id'])['count'], 3)
        self.assertEqual(self.events(action='created')['count'], 3)
        self.assertEqual(self.events(
            action='status_changed')['items'][0]['scaffold_id'],
            second['scaffold_id'])
        self.assertEqual(self.events(limit=2, offset=1)['items'],
                         events['items'][1:3])
        self.assertEqual(self.events(limit=2, offset=99),
                         {'items': [], 'count': 0})
        self.assertEqual(self.events(TENANT_B)['count'], 1)
        self.assertEqual(self.events(TENANT_C), {'items': [], 'count': 0})
        self.assertEqual(self.registry.list_history(TENANT_A)['count'], 6)
        self.assertEqual(self.registry.list_audit(TENANT_A)['count'], 6)
        for bad in (
                {'scaffold_id': 'bad-id'}, {'action': 'deleted'},
                {'limit': 0}, {'limit': 501}, {'offset': -1}):
            with self.assertRaises(ScaffoldingValidationError):
                self.events(**bad)
        self.assertEqual(self.events(TENANT_A)['count'], 6)
        self.assertEqual(self.registry.get_scaffold(
            TENANT_A, first['scaffold_id'])['status'], 'in_use')
        self.assertEqual(self.registry.get_scaffold(
            TENANT_A, second['scaffold_id'])['status'], 'quarantined')

    def test_tenant_isolation_same_ids_labels_dates_and_rollups(self):
        record_a = self.create(
            scaffold_id=SCAFFOLD_ID_ONE, structure_label='Structure-Shared',
            site_label='Site-Shared', scaffold_type_label='Tower-Shared',
            inspection_due_date='2027-01-20')
        record_b = self.create(
            tenant=TENANT_B, scaffold_id=SCAFFOLD_ID_ONE,
            structure_label='Structure-Shared', site_label='Site-Shared',
            scaffold_type_label='Tower-Shared',
            inspection_due_date='2027-01-20', at=T0 + 1)
        self.assertEqual(record_a['tenant_id'], TENANT_A)
        self.assertEqual(record_b['tenant_id'], TENANT_B)
        self.assertEqual(record_a['scaffold_id'], record_b['scaffold_id'])
        events_a = self.events(TENANT_A)
        events_b = self.events(TENANT_B)
        self.assertEqual(events_a['count'], 1)
        self.assertEqual(events_b['count'], 1)
        self.assertNotEqual(events_a['items'][0]['event_id'],
                            events_b['items'][0]['event_id'])
        self.advance(10)
        self.registry.mark_in_use(TENANT_A, SCAFFOLD_ID_ONE)
        self.registry.mark_dismantled(TENANT_A, SCAFFOLD_ID_ONE)
        self.assertEqual(self.registry.get_scaffold(
            TENANT_A, SCAFFOLD_ID_ONE)['status'], 'dismantled')
        still_b = self.registry.get_scaffold(TENANT_B, SCAFFOLD_ID_ONE)
        self.assertEqual(still_b['status'], 'erected')
        self.assertIsNone(still_b['in_use_at'])
        self.assertEqual(self.events(TENANT_A)['count'], 3)
        self.assertEqual(self.events(TENANT_B)['count'], 1)
        self.registry.mark_quarantined(TENANT_B, SCAFFOLD_ID_ONE)
        self.assertEqual(self.registry.get_scaffold(
            TENANT_B, SCAFFOLD_ID_ONE)['status'], 'quarantined')
        self.assertEqual(self.events(TENANT_B)['count'], 2)
        self.assertEqual(self.events(TENANT_A)['count'], 3)
        self.assertEqual(self.registry.list_scaffolds(
            TENANT_A, structure_label='structure-shared')['count'], 1)
        self.assertEqual(self.registry.list_scaffolds(
            TENANT_B, structure_label='structure-shared')['count'], 1)
        self.assertEqual(self.registry.due_scaffolds(TENANT_A)['count'], 0)
        self.assertEqual(self.registry.due_scaffolds(TENANT_B)['count'], 1)
        self.assertEqual(self.registry.rollup(TENANT_A)['status_counts'], {
            'erected': 0, 'in_use': 0, 'quarantined': 0, 'dismantled': 1})
        self.assertEqual(self.registry.rollup(TENANT_B)['status_counts'], {
            'erected': 0, 'in_use': 0, 'quarantined': 1, 'dismantled': 0})
        with self.assertRaises(ScaffoldingNotFoundError):
            self.registry.mark_in_use(TENANT_C, SCAFFOLD_ID_ONE)
        self.assertIsNone(self.registry.get_scaffold(
            TENANT_C, SCAFFOLD_ID_ONE))
        self.assertEqual(self.registry.list_scaffolds(TENANT_C)['items'], [])
        self.assertEqual(self.registry.due_scaffolds(TENANT_C)['items'], [])
        self.assertEqual(self.registry.rollup(TENANT_C)['total'], 0)
        self.assertEqual(self.events(TENANT_C)['items'], [])

    def test_persistence_permissions_triggers_close_memory_caps_errors(self):
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(
            self.path.parent.stat().st_mode), 0o700)
        created = self.create(scaffold_id=SCAFFOLD_ID_ONE)
        self.advance(10)
        in_use = self.registry.mark_in_use(TENANT_A, SCAFFOLD_ID_ONE)
        self.advance(10)
        quarantined = self.registry.mark_quarantined(
            TENANT_A, SCAFFOLD_ID_ONE)
        self.advance(10)
        dismantled = self.registry.mark_dismantled(
            TENANT_A, SCAFFOLD_ID_ONE)
        events_before = self.events()
        self.registry.close()
        self.registry.close()
        for call in (
                lambda: self.registry.get_scaffold(TENANT_A, SCAFFOLD_ID_ONE),
                lambda: self.registry.list_scaffolds(TENANT_A),
                lambda: self.registry.due_scaffolds(TENANT_A),
                lambda: self.registry.rollup(TENANT_A),
                lambda: self.registry.list_events(TENANT_A),
                lambda: self.create(),
                lambda: self.registry.mark_in_use(TENANT_A, SCAFFOLD_ID_ONE)):
            with self.assertRaises(ScaffoldingStorageError) as caught:
                call()
            self.assertEqual(
                str(caught.exception),
                'Scaffolding registry storage unavailable')
        reopened = PilotScaffoldingRegistry(
            self.path, now=lambda: self.clock[0])
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.get_scaffold(TENANT_A, SCAFFOLD_ID_ONE),
                         dismantled)
        self.assertEqual(reopened.list_events(TENANT_A), events_before)
        with sqlite3.connect(self.path) as db:
            tables = [row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name")]
            self.assertEqual(tables, [EVENTS_TABLE, RECORDS_TABLE])
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute('DELETE FROM ' + RECORDS_TABLE)
            db.rollback()
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    'UPDATE ' + RECORDS_TABLE +
                    " SET inspection_due_date='2027-02-02' WHERE scaffold_id=?",
                    (SCAFFOLD_ID_ONE,))
            db.rollback()
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    'UPDATE ' + RECORDS_TABLE +
                    " SET structure_label='tampered' WHERE scaffold_id=?",
                    (SCAFFOLD_ID_ONE,))
            db.rollback()
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    'UPDATE ' + RECORDS_TABLE +
                    " SET status='erected' WHERE scaffold_id=?",
                    (SCAFFOLD_ID_ONE,))
            db.rollback()
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    'UPDATE ' + RECORDS_TABLE +
                    " SET revision=revision+2 WHERE scaffold_id=?",
                    (SCAFFOLD_ID_ONE,))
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
                'SELECT COUNT(*) FROM ' + RECORDS_TABLE).fetchone()[0], 1)
            self.assertEqual(db.execute(
                'SELECT COUNT(*) FROM ' + EVENTS_TABLE).fetchone()[0], 4)
        self.assertEqual(reopened.get_scaffold(TENANT_A, SCAFFOLD_ID_ONE),
                         dismantled)
        self.assertEqual(created['status'], 'erected')
        self.assertEqual(in_use['status'], 'in_use')
        self.assertEqual(quarantined['status'], 'quarantined')

        with PilotScaffoldingRegistry(
                ':memory:', now=lambda: T0) as memory:
            record = memory.create_scaffold(
                TENANT_A, structure_label='structure-memory-01',
                site_label='site-memory-01',
                scaffold_type_label='tower-memory',
                inspection_due_date='2027-01-20',
                scaffold_id=SCAFFOLD_ID_ONE)
            self.assertEqual(record['scaffold_id'], SCAFFOLD_ID_ONE)
        with self.assertRaises(ScaffoldingStorageError):
            memory.list_scaffolds(TENANT_A)
        other_memory = PilotScaffoldingRegistry(':memory:')
        self.addCleanup(other_memory.close)
        self.assertIsNone(other_memory.get_scaffold(TENANT_A, SCAFFOLD_ID_ONE))

        capped = PilotScaffoldingRegistry(
            ':memory:', now=lambda: T0, max_scaffolds_per_tenant=2)
        self.addCleanup(capped.close)
        for index in range(2):
            capped.create_scaffold(
                TENANT_A, structure_label=f'structure-cap-{index}',
                site_label='site-cap',
                scaffold_type_label='tower-cap',
                inspection_due_date='2027-01-20')
        with self.assertRaises(ScaffoldingLimitError) as caught:
            capped.create_scaffold(
                TENANT_A, structure_label='structure-cap-3',
                site_label='site-cap',
                scaffold_type_label='tower-cap',
                inspection_due_date='2027-01-20')
        self.assertEqual(
            str(caught.exception), 'Scaffolding record limit reached')
        self.assertEqual(capped.list_scaffolds(TENANT_A)['count'], 2)
        self.assertEqual(capped.list_events(TENANT_A)['count'], 2)
        self.assertEqual(capped.list_scaffolds(TENANT_B)['count'], 0)

        bad_clock = PilotScaffoldingRegistry(
            ':memory:', now=lambda: 'not-a-clock')
        self.addCleanup(bad_clock.close)
        with self.assertRaises(ScaffoldingValidationError) as caught:
            bad_clock.create_scaffold(
                TENANT_A, structure_label='structure-clock',
                site_label='site-clock',
                scaffold_type_label='tower-clock',
                inspection_due_date='2027-01-20')
        self.assertEqual(
            str(caught.exception), 'Scaffolding registry clock is invalid')
        self.assertEqual(bad_clock.list_scaffolds(
            TENANT_A, at=T0)['items'], [])
        bad_generator = PilotScaffoldingRegistry(
            ':memory:', now=lambda: T0,
            id_generator=lambda prefix: 'bad')
        self.addCleanup(bad_generator.close)
        with self.assertRaises(ScaffoldingValidationError) as caught:
            bad_generator.create_scaffold(
                TENANT_A, structure_label='structure-gen',
                site_label='site-gen', scaffold_type_label='tower-gen',
                inspection_due_date='2027-01-20')
        self.assertEqual(
            str(caught.exception), 'Scaffolding id generator is invalid')
        fixed_id = 'sca_' + 'a' * 24
        collision = PilotScaffoldingRegistry(
            ':memory:', now=lambda: T0,
            id_generator=lambda prefix: fixed_id)
        self.addCleanup(collision.close)
        first = collision.create_scaffold(
            TENANT_A, structure_label='structure-col', site_label='site-col',
            scaffold_type_label='tower-col',
            inspection_due_date='2027-01-20')
        self.assertEqual(first['scaffold_id'], fixed_id)
        with self.assertRaises(ScaffoldingStorageError) as caught:
            collision.create_scaffold(
                TENANT_A, structure_label='structure-col-2',
                site_label='site-col', scaffold_type_label='tower-col',
                inspection_due_date='2027-01-20')
        self.assertEqual(
            str(caught.exception), 'Could not allocate scaffolding id')
        self.assertEqual(collision.list_scaffolds(TENANT_A)['count'], 1)
        self.assertEqual(collision.list_events(TENANT_A)['count'], 1)

        for settings in (
                {'max_scaffolds_per_tenant': 0},
                {'max_scaffolds_per_tenant': True},
                {'max_scaffolds_per_tenant':
                 HARD_MAX_SCAFFOLDS_PER_TENANT + 1}):
            with self.assertRaises(ScaffoldingValidationError):
                PilotScaffoldingRegistry(':memory:', **settings)
        with self.assertRaises(ScaffoldingValidationError):
            PilotScaffoldingRegistry(None)
        with self.assertRaises(ScaffoldingValidationError):
            PilotScaffoldingRegistry(':memory:', now='not-callable')
        with self.assertRaises(ScaffoldingValidationError):
            PilotScaffoldingRegistry(':memory:', id_generator='no')
        symlink = self.root / 'symlink.sqlite3'
        symlink.symlink_to(self.path)
        with self.assertRaises(ScaffoldingStorageError) as caught:
            PilotScaffoldingRegistry(symlink)
        self.assertEqual(
            str(caught.exception),
            'Scaffolding registry storage unavailable')
        self.assertNotIn(str(self.root), str(caught.exception))


class ScaffoldingSafetyTests(ScaffoldingBase):
    def test_timezone_nfkc_dates_strict_json_and_dismantled_due(self):
        plus10 = timezone(timedelta(hours=10))
        start = datetime(2027, 1, 16, 6, 30, 15, 123456, tzinfo=plus10)
        record = self.registry.create_scaffold(
            TENANT_A,
            structure_label='  Structure-NFKC-01  ',
            site_label='  Site-NFKC-01  ',
            scaffold_type_label='  Tower-NFKC-01  ',
            inspection_due_date='2027-01-20', warning_window_days=0,
            actor='actor-01', at=start)
        self.assertEqual(record['structure_label'], 'Structure-NFKC-01')
        self.assertEqual(record['site_label'], 'Site-NFKC-01')
        self.assertEqual(record['scaffold_type_label'], 'Tower-NFKC-01')
        self.assertEqual(record['created_at'],
                         '2027-01-15T20:30:15.123456+00:00')
        self.assertEqual(record['evaluated_at'],
                         '2027-01-15T20:30:15.123456+00:00')
        self.assertEqual(record['status_changed_at'],
                         '2027-01-15T20:30:15.123456+00:00')
        self.assertEqual(record['days_until_due'], 5)
        self.assertEqual(record['due_state'], 'scheduled')
        self.assertEqual(set(record), SCAFFOLD_KEYS)
        self.assertIsInstance(
            json.dumps(record, sort_keys=True, allow_nan=False), str)
        events = self.events()
        self.assertEqual(events['items'][0]['at'],
                         '2027-01-15T20:30:15.123456+00:00')
        self.assertEqual(
            json.dumps(events, sort_keys=True, allow_nan=False),
            json.dumps(events, sort_keys=True, allow_nan=False))
        filtered = self.registry.list_scaffolds(
            TENANT_A, structure_label='  structure-nfkc-01  ',
            site_label='site-nfkc-01',
            scaffold_type_label='tower-nfkc-01')
        self.assertEqual(filtered['count'], 1)
        self.assertEqual(filtered['items'][0]['scaffold_id'],
                         record['scaffold_id'])
        self.assertEqual(self.registry.due_scaffolds(
            TENANT_A, at='2027-01-20T12:00:00+00:00')['count'], 1)
        self.assertEqual(self.registry.due_scaffolds(
            TENANT_A, at='2027-01-21T00:00:00+00:00')['items'][0]['due_state'],
            'overdue')
        self.advance(5)
        dismantled = self.registry.mark_dismantled(
            TENANT_A, record['scaffold_id'],
            at='2027-01-16T06:31:00+10:00')
        self.assertEqual(dismantled['status'], 'dismantled')
        self.assertEqual(dismantled['due_state'], 'dismantled')
        self.assertFalse(dismantled['is_due_soon'])
        self.assertFalse(dismantled['is_overdue'])
        self.assertEqual(self.registry.due_scaffolds(
            TENANT_A, at='2027-02-01T00:00:00+00:00')['count'], 0)
        self.assertEqual(self.registry.rollup(
            TENANT_A, at='2027-02-01T00:00:00+00:00')['overdue_count'], 0)
        for windows in (0, 1, 7, 3650):
            item = self.create(
                structure_label=f'structure-window-{windows}',
                site_label='site-window', scaffold_type_label='tower-window',
                inspection_due_date='2027-03-01',
                warning_window_days=windows)
            self.assertEqual(item['warning_window_days'], windows)

    def test_determinism_no_external_calls_logging_secrets_or_pii(self):
        def build():
            clock = [T0]
            sequence = [0]

            def next_id(prefix):
                sequence[0] += 1
                return prefix + '%024x' % sequence[0]

            registry = PilotScaffoldingRegistry(
                ':memory:', now=lambda: clock[0], id_generator=next_id)
            created = registry.create_scaffold(
                TENANT_A, structure_label='Structure-Det-01',
                site_label='Site-Det-01', scaffold_type_label='Tower-Det-01',
                inspection_due_date='2027-01-20', warning_window_days=3,
                actor='det-actor')
            clock[0] += 60
            in_use = registry.mark_in_use(
                TENANT_A, created['scaffold_id'], actor='det-actor')
            clock[0] += 60
            quarantined = registry.mark_quarantined(
                TENANT_A, created['scaffold_id'], actor='det-actor')
            clock[0] += 60
            dismantled = registry.mark_dismantled(
                TENANT_A, created['scaffold_id'], actor='det-actor')
            return (created, in_use, quarantined, dismantled,
                    registry.list_events(TENANT_A),
                    registry.get_scaffold(TENANT_A, created['scaffold_id']),
                    registry.rollup(TENANT_A))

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
            self.registry.mark_in_use(TENANT_A, stored['scaffold_id'])
            self.registry.mark_quarantined(TENANT_A, stored['scaffold_id'])
            self.registry.get_scaffold(TENANT_A, stored['scaffold_id'])
            self.registry.list_scaffolds(TENANT_A)
            self.registry.due_scaffolds(TENANT_A)
            self.registry.rollup(TENANT_A)
            self.events(TENANT_A)
        self.assertEqual(left, right)
        self.assertEqual(out.getvalue(), '')
        self.assertEqual(err.getvalue(), '')
        self.assertFalse(marker.exists())
        self.assertEqual(left[0]['status'], 'erected')
        self.assertEqual(left[1]['status'], 'in_use')
        self.assertEqual(left[2]['status'], 'quarantined')
        self.assertEqual(left[3]['status'], 'dismantled')
        self.assertEqual(left[4]['count'], 4)
        self.assertEqual(left[5], left[3])
        self.assertEqual(left[6]['total'], 1)
        self.assertEqual(left[6]['status_counts'], {
            'erected': 0, 'in_use': 0, 'quarantined': 0, 'dismantled': 1})

        secret = 'password=' + SECRET_SENTINEL
        for call in (
                lambda: self.create(structure_label=secret),
                lambda: self.create(site_label=secret),
                lambda: self.create(scaffold_type_label=secret),
                lambda: self.create(tenant=secret),
                lambda: self.create(actor=secret),
                lambda: self.create(structure_label=PII_EMAIL),
                lambda: self.create(site_label=PII_PHONE),
                lambda: self.create(scaffold_type_label='bad\x00'),
                lambda: self.create(inspection_due_date='secret:bad'),
                lambda: self.create(warning_window_days=3651),
                lambda: self.create(customer='synthetic-customer'),
                lambda: self.create(certificate_number='SYNTH-CERT')):
            with self.assertRaises(ScaffoldingError) as caught:
                call()
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
            self.assertNotIn(PII_EMAIL, str(caught.exception))
            self.assertNotIn(PII_PHONE, str(caught.exception))
            self.assertNotIn(str(self.root), str(caught.exception))
        tables, dump = self.db_dump()
        self.assertEqual(tables, [EVENTS_TABLE, RECORDS_TABLE])
        self.assertNotIn(SECRET_SENTINEL, dump)
        self.assertNotIn(SECRET_SENTINEL.lower(), dump.lower())
        self.assertNotIn(PII_EMAIL, dump)
        self.assertNotIn(PII_PHONE, dump)
        self.assertIsInstance(
            json.dumps(left[3], sort_keys=True, allow_nan=False), str)
        self.assertEqual(left[3]['record_source'], RECORD_SOURCE)
        self.assertTrue(left[3]['caller_supplied_only'])
        self.assertFalse(left[3]['real_inspection_verified'])
        self.assertFalse(left[3]['certification_claimed'])
        self.assertFalse(left[3]['compliance_or_regulatory_claim'])
        self.assertEqual(left[3]['external_calls'], 0)


if __name__ == '__main__':
    unittest.main()
