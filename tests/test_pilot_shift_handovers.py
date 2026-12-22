"""A382 deterministic synthetic tests for the pilot shift-handover registry.

Disposable temp SQLite files, injected deterministic clock/id generator and
synthetic tenant/operator/site labels and text only. No real people, personal
information, customers, prices, provider/network/email/deployment calls or
secrets are used.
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

from corridor_lifeline.pilot_shift_handovers import (
    DEFAULT_QUERY_LIMIT,
    EVENTS_TABLE,
    EVENT_ACTIONS,
    HANDOVER_ID_BYTES,
    HANDOVER_ID_PATTERN,
    HANDOVER_ID_PREFIX,
    HANDOVER_STATUSES,
    MAX_ACK_NOTE_LENGTH,
    MAX_ACTOR_LENGTH,
    MAX_FUEL_STATUS_NOTE_LENGTH,
    MAX_OPEN_RISKS,
    MAX_OPERATOR_LABEL_LENGTH,
    MAX_QUERY_LIMIT,
    MAX_QUERY_OFFSET,
    MAX_RISK_ITEM_LENGTH,
    MAX_SITE_LABEL_LENGTH,
    MAX_SUMMARY_LENGTH,
    MAX_TENANT_ID_LENGTH,
    PilotShiftHandoverRegistry,
    RECORDS_TABLE,
    SHIFT_HANDOVER_FORMAT,
    SHIFT_HANDOVER_VERSION,
    ShiftHandoverConflictError,
    ShiftHandoverError,
    ShiftHandoverNotFoundError,
    ShiftHandoverOperatorError,
    ShiftHandoverRegistry,
    ShiftHandoverStateError,
    ShiftHandoverStorageError,
    ShiftHandoverStore,
    ShiftHandoverValidationError,
)

T0 = 1_800_000_000.0
TENANT_A = 'ten_a382_alpha'
TENANT_B = 'ten_a382_bravo'
TENANT_C = 'ten_a382_charlie'
HANDOVER_ID_ONE = 'hov_' + '0' * 23 + '1'
HANDOVER_ID_TWO = 'hov_' + '0' * 23 + '2'
SECRET_SENTINEL = 'SYNTHETIC-A382-SECRET-6b41'
HANDOVER_RE = re.compile(HANDOVER_ID_PATTERN)
RECORD_KEYS = {
    'handover_id', 'tenant_id', 'outgoing_operator_label',
    'incoming_operator_label', 'site_label', 'shift_start', 'shift_end',
    'summary', 'open_risks', 'fuel_status_note', 'status', 'created_by',
    'created_at', 'submitted_by', 'submitted_at', 'acknowledged_by',
    'acknowledged_at', 'acknowledgement_note',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'handover_id', 'action', 'actor', 'at',
    'detail',
}
CREATED_DETAIL_KEYS = {
    'site_label', 'outgoing_operator_label', 'incoming_operator_label',
    'shift_start', 'shift_end', 'open_risks_count',
    'fuel_status_note_present',
}


def iso_from_epoch(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat(
        timespec='microseconds')


class ShiftHandoverBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / 'vault' / 'shift_handovers.sqlite3'
        self.clock = [T0]
        self._sequence = 0

        def next_id(prefix):
            self._sequence += 1
            return prefix + '%024x' % self._sequence

        self.registry = PilotShiftHandoverRegistry(
            self.path, now=lambda: self.clock[0], id_generator=next_id)
        self.addCleanup(self.registry.close)

    def advance(self, seconds):
        self.clock[0] += seconds

    def create(self, *, tenant=TENANT_A, outgoing='outgoing-op-alpha',
               incoming='incoming-op-alpha', site='site-alpha-01',
               start=T0, end=T0 + 8 * 3600,
               summary='Synthetic shift summary for handover.',
               open_risks=('Check generator fuel level.',),
               fuel_status_note='Fuel status: synthetic adequate note.',
               created_by='tenant-admin-actor', handover_id=None, at=None,
               **kwargs):
        params = {
            'outgoing_operator_label': outgoing,
            'incoming_operator_label': incoming,
            'site_label': site,
            'shift_start': start,
            'shift_end': end,
            'summary': summary,
            'open_risks': open_risks,
            'fuel_status_note': fuel_status_note,
            'created_by': created_by,
            'handover_id': handover_id,
            'at': at,
        }
        params.update(kwargs)
        return self.registry.create_draft(tenant, **params)

    def submit(self, handover_id, *, tenant=TENANT_A,
               submitted_by='outgoing-op-alpha', at=None):
        return self.registry.submit_handover(
            tenant, handover_id, submitted_by=submitted_by, at=at)

    def ack(self, handover_id, *, tenant=TENANT_A,
            acknowledged_by='incoming-op-alpha', note='Synthetic handover ack.',
            at=None):
        return self.registry.acknowledge_handover(
            tenant, handover_id, acknowledged_by=acknowledged_by, note=note,
            at=at)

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


class ShiftHandoverCreationTests(ShiftHandoverBase):
    def test_create_draft_fields_events_defaults_ids_and_aliases(self):
        start_dt = datetime.fromtimestamp(T0, timezone.utc)
        created = self.registry.create_draft(
            TENANT_A,
            outgoing_operator_label='Outgoing-Op-01',
            incoming_operator_label='Incoming-Op-01',
            site_label='site_home_alpha',
            shift_start=start_dt,
            shift_end=T0 + 8 * 3600,
            summary='  Synthetic shift summary\nwith second line.  ',
            open_risks=('  Risk one: synthetic pump watch.  ', 'Action two'),
            fuel_status_note='  Synthetic fuel note.  ',
            created_by='admin-actor-01')
        self.assertEqual(set(created), RECORD_KEYS)
        self.assertRegex(created['handover_id'], HANDOVER_RE)
        self.assertEqual(created['handover_id'], HANDOVER_ID_ONE)
        self.assertEqual(created['tenant_id'], TENANT_A)
        self.assertEqual(created['outgoing_operator_label'], 'Outgoing-Op-01')
        self.assertEqual(created['incoming_operator_label'], 'Incoming-Op-01')
        self.assertEqual(created['site_label'], 'site_home_alpha')
        self.assertEqual(created['shift_start'], iso_from_epoch(T0))
        self.assertEqual(created['shift_end'], iso_from_epoch(T0 + 8 * 3600))
        self.assertEqual(created['summary'],
                         'Synthetic shift summary\nwith second line.')
        self.assertEqual(created['open_risks'],
                         ['Risk one: synthetic pump watch.', 'Action two'])
        self.assertEqual(created['fuel_status_note'],
                         'Synthetic fuel note.')
        self.assertEqual(created['status'], 'draft')
        self.assertEqual(created['created_by'], 'admin-actor-01')
        self.assertEqual(created['created_at'], iso_from_epoch(T0))
        for key in ('submitted_by', 'submitted_at', 'acknowledged_by',
                    'acknowledged_at', 'acknowledgement_note'):
            self.assertIsNone(created[key])
        self.assertEqual(self.registry.get_handover(
            TENANT_A, HANDOVER_ID_ONE), created)
        self.assertEqual(self.registry.list_handovers(TENANT_A),
                         {'items': [created], 'count': 1})
        self.assertIsNone(self.registry.get_handover(
            TENANT_A, 'hov_' + 'f' * 24))
        events = self.events()
        self.assertEqual(events['count'], 1)
        event = events['items'][0]
        self.assertEqual(set(event), EVENT_KEYS)
        self.assertEqual(event['event_id'], 1)
        self.assertEqual(event['tenant_id'], TENANT_A)
        self.assertEqual(event['handover_id'], HANDOVER_ID_ONE)
        self.assertEqual(event['action'], 'handover_created')
        self.assertEqual(event['actor'], 'admin-actor-01')
        self.assertEqual(event['at'], iso_from_epoch(T0))
        self.assertEqual(set(event['detail']), CREATED_DETAIL_KEYS)
        self.assertEqual(event['detail'], {
            'site_label': 'site_home_alpha',
            'outgoing_operator_label': 'Outgoing-Op-01',
            'incoming_operator_label': 'Incoming-Op-01',
            'shift_start': iso_from_epoch(T0),
            'shift_end': iso_from_epoch(T0 + 8 * 3600),
            'open_risks_count': 2,
            'fuel_status_note_present': True,
        })
        self.assertNotIn('Synthetic shift summary',
                         json.dumps(event, sort_keys=True))
        self.assertNotIn('Synthetic fuel note',
                         json.dumps(event, sort_keys=True))
        for forbidden in ('price', 'currency', 'cost', 'wage', 'salary',
                          'billing', 'customer', 'email', 'phone', 'address',
                          'dob', 'password', 'token', 'cookie', 'deleted_at'):
            self.assertNotIn(forbidden, json.dumps(created).lower())
        self.assertEqual({path.name for path in self.path.parent.iterdir()},
                         {'shift_handovers.sqlite3'})

        self.advance(60)
        defaults = self.create(
            outgoing='outgoing-op-bravo', incoming='incoming-op-bravo',
            site='site-bravo-02', open_risks=None, fuel_status_note=None,
            created_by=None)
        self.assertEqual(defaults['handover_id'], HANDOVER_ID_TWO)
        self.assertEqual(defaults['open_risks'], [])
        self.assertIsNone(defaults['fuel_status_note'])
        self.assertEqual(defaults['created_by'], 'system')
        self.assertEqual(defaults['created_at'], iso_from_epoch(T0 + 60))
        self.assertEqual(self.events()['count'], 2)
        explicit_at = self.create(
            outgoing='outgoing-op-charlie',
            incoming='incoming-op-charlie',
            site='site-charlie-03', open_risks=(),
            fuel_status_note='Fuel note charlie.',
            created_by='admin-actor-02', handover_id=HANDOVER_ID_ONE[:-1] + '9',
            at=datetime.fromtimestamp(T0 + 120, timezone.utc))
        self.assertEqual(explicit_at['handover_id'], HANDOVER_ID_ONE[:-1] + '9')
        self.assertEqual(explicit_at['created_at'], iso_from_epoch(T0 + 120))
        self.assertEqual(explicit_at['open_risks'], [])
        self.assertEqual(self.events()['count'], 3)
        self.assertEqual(set(EVENT_ACTIONS),
                         {'handover_created', 'handover_submitted',
                          'handover_acknowledged'})
        self.assertEqual(HANDOVER_STATUSES,
                         ('draft', 'submitted', 'acknowledged'))
        self.assertEqual(SHIFT_HANDOVER_FORMAT,
                         'atlasiq-pilot-shift-handover')
        self.assertEqual(SHIFT_HANDOVER_VERSION, 1)
        self.assertEqual(HANDOVER_ID_BYTES, 12)
        self.assertTrue(HANDOVER_ID_PREFIX == 'hov_')
        self.assertIs(ShiftHandoverRegistry, PilotShiftHandoverRegistry)
        self.assertIs(ShiftHandoverStore, PilotShiftHandoverRegistry)
        self.assertEqual(DEFAULT_QUERY_LIMIT, 200)
        self.assertEqual(MAX_QUERY_LIMIT, 500)
        self.assertEqual(MAX_QUERY_OFFSET, 100000)
        self.assertTrue(issubclass(ShiftHandoverConflictError,
                                   ShiftHandoverError))
        self.assertTrue(issubclass(ShiftHandoverOperatorError,
                                   ShiftHandoverStateError))

    def test_explicit_duplicate_conflict_and_same_id_other_tenant(self):
        created = self.create(handover_id=HANDOVER_ID_ONE)
        self.assertEqual(created['handover_id'], HANDOVER_ID_ONE)
        events_before = self.events()['count']
        with self.assertRaises(ShiftHandoverConflictError) as caught:
            self.create(handover_id=HANDOVER_ID_ONE,
                        summary='duplicate should not store ' + SECRET_SENTINEL)
        self.assertEqual(str(caught.exception), 'Shift handover already exists')
        self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.registry.list_handovers(TENANT_A)['count'], 1)
        self.assertEqual(self.events()['count'], events_before)
        other = self.create(tenant=TENANT_B, handover_id=HANDOVER_ID_ONE,
                            outgoing='outgoing-op-bravo',
                            incoming='incoming-op-bravo',
                            site='site-bravo-02')
        self.assertEqual(other['handover_id'], HANDOVER_ID_ONE)
        self.assertEqual(other['tenant_id'], TENANT_B)
        self.assertEqual(self.registry.list_handovers(TENANT_A)['count'], 1)
        self.assertEqual(self.registry.list_handovers(TENANT_B)['count'], 1)
        self.assertEqual(self.events(TENANT_A)['count'], 1)
        self.assertEqual(self.events(TENANT_B)['count'], 1)

    def test_validation_secret_free_no_mutation_and_unknown_kwargs(self):
        baseline = self.create()
        dump_before = self.db_dump()
        events_before = self.events()['count']
        bad_calls = [
            {'tenant': None}, {'tenant': ''}, {'tenant': ' bad'},
            {'tenant': 'ten ant'}, {'tenant': 'x' * (MAX_TENANT_ID_LENGTH + 1)},
            {'tenant': 'token:abc'},
            {'outgoing': None}, {'outgoing': ''}, {'outgoing': '-bad'},
            {'outgoing': 'op space'}, {'outgoing': 'password=' + SECRET_SENTINEL},
            {'outgoing': 'x' * (MAX_OPERATOR_LABEL_LENGTH + 1)},
            {'incoming': 'op/child'}, {'incoming': 'bearer ' + SECRET_SENTINEL},
            {'incoming': 'x' * (MAX_OPERATOR_LABEL_LENGTH + 1)},
            {'site': None}, {'site': 'site with space'},
            {'site': 'x' * (MAX_SITE_LABEL_LENGTH + 1)},
            {'site': 'secret=' + SECRET_SENTINEL},
            {'start': datetime(2027, 1, 15, 8, 0, 0)},
            {'start': '2027-01-15T08:00:00'}, {'start': True},
            {'start': float('nan')}, {'start': float('inf')},
            {'start': 'not-a-time'},
            {'end': datetime(2027, 1, 15, 8, 0, 0)},
            {'end': False}, {'end': float('nan')}, {'end': 'bad'},
            {'start': T0 + 10, 'end': T0 + 10},
            {'start': T0 + 10, 'end': T0 + 5},
            {'summary': None}, {'summary': ''}, {'summary': '   '},
            {'summary': 123}, {'summary': 'x' * (MAX_SUMMARY_LENGTH + 1)},
            {'summary': 'bad\x00control'}, {'summary': 'bad\x1fcontrol'},
            {'summary': 'bad\x7fcontrol'},
            {'summary': 'api_key=' + SECRET_SENTINEL},
            {'summary': 'token: ' + SECRET_SENTINEL},
            {'summary': 'Bearer ' + SECRET_SENTINEL},
            {'summary': 'atlasiq_pilot_session=' + SECRET_SENTINEL},
            {'summary': 'pbkdf2_sha256$600000$salt$hash'},
            {'summary': 'ghp_' + 'A' * 24},
            {'summary': 'sk-' + 'A' * 24},
            {'open_risks': 'not-a-list'},
            {'open_risks': {'risk': 'x'}},
            {'open_risks': {'risk'}},
            {'open_risks': [1]},
            {'open_risks': ['']},
            {'open_risks': ['   ']},
            {'open_risks': ['x' * (MAX_RISK_ITEM_LENGTH + 1)]},
            {'open_risks': ['token=' + SECRET_SENTINEL]},
            {'open_risks': ['ok'] * (MAX_OPEN_RISKS + 1)},
            {'fuel_status_note': 42},
            {'fuel_status_note': ''},
            {'fuel_status_note': 'x' * (MAX_FUEL_STATUS_NOTE_LENGTH + 1)},
            {'fuel_status_note': 'secret=' + SECRET_SENTINEL},
            {'created_by': 'bad actor'},
            {'created_by': 'password=' + SECRET_SENTINEL},
            {'created_by': 'x' * (MAX_ACTOR_LENGTH + 1)},
            {'handover_id': 'bad-id'},
            {'at': '2027-01-15T08:00:00'},
            {'at': 'not-a-time'},
            {'at': True},
        ]
        for call in bad_calls:
            params = dict(call)
            tenant = params.pop('tenant', TENANT_A)
            with self.subTest(call=call):
                if tenant != TENANT_A:
                    with self.assertRaises(ShiftHandoverValidationError
                                           ) as caught:
                        self.create(tenant=tenant)
                else:
                    with self.assertRaises(ShiftHandoverValidationError
                                           ) as caught:
                        self.create(**params)
                message = str(caught.exception)
                self.assertNotIn(SECRET_SENTINEL, message)
                self.assertNotIn(TENANT_A, message)
                self.assertNotIn('site-', message)
                self.assertNotIn(str(self.root), message)
        self.assertEqual(self.db_dump(), dump_before)
        self.assertEqual(self.events()['count'], events_before)
        self.assertEqual(self.registry.get_handover(
            TENANT_A, baseline['handover_id']), baseline)
        self.assertNotIn(SECRET_SENTINEL, self.db_dump()[1])
        self.assertNotIn(SECRET_SENTINEL.lower(), self.db_dump()[1].lower())
        with self.assertRaises(TypeError):
            self.registry.create_draft(
                TENANT_A, outgoing_operator_label='a',
                incoming_operator_label='b', site_label='c',
                shift_start=T0, shift_end=T0 + 1, summary='d',
                unexpected=False)
        self.assertEqual(self.db_dump(), dump_before)


class ShiftHandoverLifecycleTests(ShiftHandoverBase):
    def test_submit_and_ack_lifecycle_operators_timestamps_and_events(self):
        created = self.create(
            outgoing='Outgoing-Operator-01', incoming='Incoming-Operator-01',
            handover_id=HANDOVER_ID_ONE)
        self.assertEqual(created['status'], 'draft')
        self.advance(60)
        with self.assertRaises(ShiftHandoverStateError) as caught:
            self.ack(HANDOVER_ID_ONE, acknowledged_by='Incoming-Operator-01')
        self.assertEqual(str(caught.exception),
                         'Handover must be submitted before it can be acknowledged')
        self.assertEqual(self.registry.get_handover(
            TENANT_A, HANDOVER_ID_ONE), created)
        self.assertEqual(self.events()['count'], 1)

        for bad_submitter in ('incoming-operator-01', 'Incoming-Operator-01',
                              'other-operator'):
            with self.assertRaises(ShiftHandoverOperatorError) as caught:
                self.submit(HANDOVER_ID_ONE, submitted_by=bad_submitter)
            self.assertEqual(
                str(caught.exception),
                'Submitting operator must match the outgoing operator')
            self.assertNotIn(bad_submitter, str(caught.exception))
        for bad in (None, '', 'bad actor', 'token=' + SECRET_SENTINEL,
                    'x' * (MAX_ACTOR_LENGTH + 1)):
            with self.assertRaises(ShiftHandoverValidationError):
                self.submit(HANDOVER_ID_ONE, submitted_by=bad)
        with self.assertRaises(ShiftHandoverStateError) as caught:
            self.submit(HANDOVER_ID_ONE, submitted_by='Outgoing-Operator-01',
                        at=T0 - 1)
        self.assertEqual(str(caught.exception),
                         'Submission time cannot precede created_at')
        self.assertEqual(self.registry.get_handover(
            TENANT_A, HANDOVER_ID_ONE), created)
        self.assertEqual(self.events()['count'], 1)

        self.advance(120)
        submitted = self.submit(
            HANDOVER_ID_ONE, submitted_by='outgoing-operator-01')
        self.assertEqual(submitted['status'], 'submitted')
        self.assertEqual(submitted['submitted_by'], 'outgoing-operator-01')
        self.assertEqual(submitted['submitted_at'], iso_from_epoch(T0 + 180))
        for key in ('acknowledged_by', 'acknowledged_at',
                    'acknowledgement_note'):
            self.assertIsNone(submitted[key])
        events = self.events()
        self.assertEqual(events['count'], 2)
        submit_event = events['items'][1]
        self.assertEqual(set(submit_event), EVENT_KEYS)
        self.assertEqual(submit_event['action'], 'handover_submitted')
        self.assertEqual(submit_event['actor'], 'outgoing-operator-01')
        self.assertEqual(submit_event['at'], iso_from_epoch(T0 + 180))
        self.assertEqual(submit_event['detail'], {
            'from_status': 'draft',
            'to_status': 'submitted',
            'submitted_by': 'outgoing-operator-01',
        })
        self.assertEqual(self.registry.list_handovers(
            TENANT_A, status='submitted')['items'], [submitted])
        self.assertEqual(self.registry.list_handovers(
            TENANT_A, status='draft')['items'], [])

        with self.assertRaises(ShiftHandoverStateError) as caught:
            self.submit(HANDOVER_ID_ONE, submitted_by='Outgoing-Operator-01')
        self.assertEqual(str(caught.exception),
                         'Handover has already been submitted')
        self.assertEqual(self.events()['count'], 2)

        for bad_acker in ('outgoing-operator-01', 'Outgoing-Operator-01',
                          'other-operator'):
            with self.assertRaises(ShiftHandoverOperatorError) as caught:
                self.ack(HANDOVER_ID_ONE, acknowledged_by=bad_acker)
            self.assertEqual(
                str(caught.exception),
                'Acknowledging operator must match the incoming operator')
            self.assertNotIn(bad_acker, str(caught.exception))
        for bad_note in ('', '   ', 42, 'x' * (MAX_ACK_NOTE_LENGTH + 1),
                         'password=' + SECRET_SENTINEL):
            with self.assertRaises(ShiftHandoverValidationError):
                self.ack(HANDOVER_ID_ONE,
                         acknowledged_by='Incoming-Operator-01', note=bad_note)
        for bad_acker in (None, '', 'bad actor', 'x' * (MAX_ACTOR_LENGTH + 1),
                          'secret=' + SECRET_SENTINEL):
            with self.assertRaises(ShiftHandoverValidationError):
                self.ack(HANDOVER_ID_ONE, acknowledged_by=bad_acker)
        with self.assertRaises(ShiftHandoverStateError) as caught:
            self.ack(HANDOVER_ID_ONE, acknowledged_by='Incoming-Operator-01',
                     at=T0 + 60)
        self.assertEqual(str(caught.exception),
                         'Acknowledgement time cannot precede submitted_at')
        self.assertEqual(self.registry.get_handover(
            TENANT_A, HANDOVER_ID_ONE), submitted)
        self.assertEqual(self.events()['count'], 2)

        self.advance(300)
        acknowledged = self.ack(
            HANDOVER_ID_ONE, acknowledged_by='INCOMING-OPERATOR-01',
            note='  Synthetic acknowledgement note.  ')
        self.assertEqual(acknowledged['status'], 'acknowledged')
        self.assertEqual(acknowledged['submitted_by'], 'outgoing-operator-01')
        self.assertEqual(acknowledged['submitted_at'], iso_from_epoch(T0 + 180))
        self.assertEqual(acknowledged['acknowledged_by'],
                         'INCOMING-OPERATOR-01')
        self.assertEqual(acknowledged['acknowledged_at'],
                         iso_from_epoch(T0 + 480))
        self.assertEqual(acknowledged['acknowledgement_note'],
                         'Synthetic acknowledgement note.')
        events = self.events()
        self.assertEqual(events['count'], 3)
        ack_event = events['items'][2]
        self.assertEqual(ack_event['action'], 'handover_acknowledged')
        self.assertEqual(ack_event['actor'], 'INCOMING-OPERATOR-01')
        self.assertEqual(ack_event['at'], iso_from_epoch(T0 + 480))
        self.assertEqual(ack_event['detail'], {
            'from_status': 'submitted',
            'to_status': 'acknowledged',
            'acknowledged_by': 'INCOMING-OPERATOR-01',
            'acknowledgement_note_present': True,
        })
        self.assertNotIn('Synthetic acknowledgement note',
                         json.dumps(ack_event, sort_keys=True))
        self.assertEqual(self.registry.list_handovers(
            TENANT_A, status='acknowledged')['items'], [acknowledged])

        with self.assertRaises(ShiftHandoverStateError) as caught:
            self.ack(HANDOVER_ID_ONE, acknowledged_by='Incoming-Operator-01')
        self.assertEqual(str(caught.exception),
                         'Handover has already been acknowledged')
        with self.assertRaises(ShiftHandoverStateError) as caught:
            self.submit(HANDOVER_ID_ONE, submitted_by='Outgoing-Operator-01')
        self.assertEqual(str(caught.exception),
                         'Acknowledged handovers cannot be submitted')
        self.assertEqual(self.registry.get_handover(
            TENANT_A, HANDOVER_ID_ONE), acknowledged)
        self.assertEqual(self.events()['count'], 3)

        second = self.create(
            outgoing='outgoing-op-bravo', incoming='incoming-op-bravo',
            site='site-bravo-02', open_risks=[])
        submitted_second = self.submit(
            second['handover_id'], submitted_by='outgoing-op-bravo')
        acked_second = self.ack(
            second['handover_id'], acknowledged_by='incoming-op-bravo',
            note=None)
        self.assertEqual(acked_second['status'], 'acknowledged')
        self.assertIsNone(acked_second['acknowledgement_note'])
        second_ack_event = self.events(handover_id=second['handover_id'],
                                       action='handover_acknowledged')['items']
        self.assertEqual(len(second_ack_event), 1)
        self.assertFalse(
            second_ack_event[0]['detail']['acknowledgement_note_present'])
        self.assertEqual(submitted_second['status'], 'submitted')
        self.assertEqual(acked_second['status'], 'acknowledged')

    def test_foreign_missing_denial_and_aliases(self):
        created = self.create(handover_id=HANDOVER_ID_ONE)
        before = self.db_dump()
        events_before = self.events(TENANT_A)['count']
        for tenant in (TENANT_B, TENANT_C):
            with self.assertRaises(ShiftHandoverNotFoundError) as caught:
                self.registry.submit_handover(
                    tenant, HANDOVER_ID_ONE,
                    submitted_by='outgoing-op-alpha')
            self.assertEqual(str(caught.exception),
                             'Shift handover not found')
            with self.assertRaises(ShiftHandoverNotFoundError) as caught:
                self.registry.acknowledge_handover(
                    tenant, HANDOVER_ID_ONE,
                    acknowledged_by='incoming-op-alpha')
            self.assertEqual(str(caught.exception),
                             'Shift handover not found')
            missing_id = 'hov_' + 'e' * 24
            with self.assertRaises(ShiftHandoverNotFoundError) as caught:
                self.registry.submit_handover(
                    tenant, missing_id, submitted_by='outgoing-op-alpha')
            self.assertEqual(str(caught.exception),
                             'Shift handover not found')
            with self.assertRaises(ShiftHandoverNotFoundError) as caught:
                self.registry.acknowledge_handover(
                    tenant, missing_id,
                    acknowledged_by='incoming-op-alpha')
            self.assertEqual(str(caught.exception),
                             'Shift handover not found')
        self.assertEqual(self.db_dump(), before)
        self.assertEqual(self.events(TENANT_A)['count'], events_before)
        self.assertEqual(self.events(TENANT_B)['count'], 0)
        self.assertEqual(self.registry.get_handover(
            TENANT_A, HANDOVER_ID_ONE), created)
        self.assertIsNone(self.registry.get_handover(
            TENANT_B, HANDOVER_ID_ONE))

        submitted = self.registry.submit_handover(
            TENANT_A, HANDOVER_ID_ONE, submitted_by='outgoing-op-alpha')
        acknowledged = self.registry.acknowledge_handover(
            TENANT_A, HANDOVER_ID_ONE,
            acknowledged_by='incoming-op-alpha')
        self.assertEqual(submitted['status'], 'submitted')
        self.assertEqual(acknowledged['status'], 'acknowledged')
        self.assertEqual(self.registry.list_history(TENANT_A)['count'], 3)
        self.assertEqual(self.registry.list_audit(TENANT_A)['count'], 3)


class ShiftHandoverListingTests(ShiftHandoverBase):
    def test_filters_ordering_pagination_events_and_validation(self):
        first = self.create(
            outgoing='outgoing-op-1', incoming='incoming-op-1',
            site='site-alpha-01', handover_id='hov_' + '0' * 23 + 'a',
            at=T0)
        second = self.create(
            outgoing='outgoing-op-2', incoming='incoming-op-2',
            site='site-alpha-01', handover_id='hov_' + '0' * 23 + 'b',
            at=T0)
        self.advance(10)
        third = self.create(
            outgoing='outgoing-op-1', incoming='incoming-op-3',
            site='site-bravo-02', handover_id='hov_' + '0' * 23 + 'c',
            at=T0 + 20)
        other_tenant = self.create(
            tenant=TENANT_B, outgoing='outgoing-op-1',
            incoming='incoming-op-1', site='site-alpha-01',
            handover_id='hov_' + '0' * 23 + 'd', at=T0)
        sub = self.submit(second['handover_id'], submitted_by='outgoing-op-2')
        self.submit(first['handover_id'], submitted_by='outgoing-op-1')
        acked = self.ack(first['handover_id'], acknowledged_by='incoming-op-1')

        listing = self.registry.list_handovers(TENANT_A)
        self.assertEqual(listing['count'], 3)
        self.assertEqual([item['handover_id'] for item in listing['items']],
                         [third['handover_id'], second['handover_id'],
                          first['handover_id']])
        self.assertEqual([item['handover_id'] for item in
                          self.registry.list_handovers(
                              TENANT_A, site_label='site-alpha-01')['items']],
                         [second['handover_id'], first['handover_id']])
        self.assertEqual([item['handover_id'] for item in
                          self.registry.list_handovers(
                              TENANT_A, status='draft')['items']],
                         [third['handover_id']])
        self.assertEqual([item['handover_id'] for item in
                          self.registry.list_handovers(
                              TENANT_A,
                              outgoing_operator_label='outgoing-op-1')['items']],
                         [third['handover_id'], first['handover_id']])
        self.assertEqual([item['handover_id'] for item in
                          self.registry.list_handovers(
                              TENANT_A,
                              incoming_operator_label='incoming-op-2')['items']],
                         [second['handover_id']])
        page = self.registry.list_handovers(TENANT_A, limit=1, offset=1)
        self.assertEqual(page['count'], 1)
        self.assertEqual(page['items'][0]['handover_id'],
                         second['handover_id'])
        self.assertEqual(self.registry.list_handovers(
            TENANT_A, limit=2, offset=10), {'items': [], 'count': 0})
        self.assertEqual(self.registry.list_handovers(
            TENANT_C), {'items': [], 'count': 0})
        self.assertEqual(listing['items'][1]['status'], 'submitted')
        self.assertEqual(listing['items'][2]['status'], 'acknowledged')
        self.assertEqual(other_tenant['tenant_id'], TENANT_B)

        for bad in (
                {'limit': 0}, {'limit': MAX_QUERY_LIMIT + 1},
                {'limit': True}, {'limit': '1'}, {'limit': None},
                {'offset': -1}, {'offset': MAX_QUERY_OFFSET + 1},
                {'offset': True}, {'offset': '0'},
                {'status': 'Draft'}, {'status': 'unknown'},
                {'site_label': 'bad site'}, {'site_label': 'token=' + SECRET_SENTINEL},
                {'outgoing_operator_label': ''},
                {'incoming_operator_label': '-bad'}):
            with self.subTest(bad=bad):
                with self.assertRaises(ShiftHandoverValidationError) as caught:
                    self.registry.list_handovers(TENANT_A, **bad)
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        with self.assertRaises(ShiftHandoverValidationError):
            self.registry.list_handovers('token:abc')

        events = self.events()
        self.assertEqual(events['count'], 6)
        self.assertEqual([item['action'] for item in events['items']],
                         ['handover_created', 'handover_created',
                          'handover_created', 'handover_submitted',
                          'handover_submitted', 'handover_acknowledged'])
        self.assertEqual([item['event_id'] for item in events['items']],
                         sorted(item['event_id'] for item in events['items']))
        self.assertEqual(self.events(handover_id=second['handover_id']
                                     )['count'], 2)
        self.assertEqual(self.events(handover_id=first['handover_id']
                                     )['count'], 3)
        self.assertEqual(self.events(action='handover_created')['count'], 3)
        self.assertEqual(self.events(
            action='handover_submitted')['items'][0]['handover_id'],
            second['handover_id'])
        self.assertEqual(self.events(limit=2, offset=1)['items'],
                         events['items'][1:3])
        self.assertEqual(self.events(limit=2, offset=99),
                         {'items': [], 'count': 0})
        self.assertEqual(self.events(TENANT_B)['count'], 1)
        self.assertEqual(self.events(TENANT_C), {'items': [], 'count': 0})
        self.assertEqual(self.registry.list_handovers(
            TENANT_A, limit=MAX_QUERY_LIMIT,
            offset=MAX_QUERY_OFFSET), {'items': [], 'count': 0})
        for bad in (
                {'handover_id': 'bad-id'}, {'action': 'deleted'},
                {'action': None, 'limit': 0},
                {'limit': 501}, {'offset': -1}):
            with self.assertRaises(ShiftHandoverValidationError):
                self.events(**bad)
        self.assertEqual(sub['handover_id'], second['handover_id'])
        self.assertEqual(acked['handover_id'], first['handover_id'])


class ShiftHandoverIsolationAndStorageTests(ShiftHandoverBase):
    def test_tenant_isolation_independent_same_ids_and_event_scope(self):
        record_a = self.create(handover_id=HANDOVER_ID_ONE,
                               summary='Tenant alpha synthetic summary.')
        record_b = self.create(tenant=TENANT_B, handover_id=HANDOVER_ID_ONE,
                               outgoing='outgoing-op-alpha',
                               incoming='incoming-op-alpha',
                               site='site-alpha-01',
                               summary='Tenant bravo synthetic summary.',
                               at=T0 + 1)
        self.assertNotEqual(record_a['tenant_id'], record_b['tenant_id'])
        self.assertEqual(record_a['handover_id'], record_b['handover_id'])
        self.assertEqual(self.events(TENANT_A)['count'], 1)
        self.assertEqual(self.events(TENANT_B)['count'], 1)
        event_a_id = self.events(TENANT_A)['items'][0]['event_id']
        event_b_id = self.events(TENANT_B)['items'][0]['event_id']
        self.assertNotEqual(event_a_id, event_b_id)
        self.assertEqual(self.registry.list_events(
            TENANT_A, handover_id=HANDOVER_ID_ONE)['items'][0]['tenant_id'],
            TENANT_A)
        self.assertEqual(self.registry.list_events(
            TENANT_B, handover_id=HANDOVER_ID_ONE)['items'][0]['tenant_id'],
            TENANT_B)

        self.advance(10)
        submitted_a = self.submit(HANDOVER_ID_ONE)
        acked_a = self.ack(HANDOVER_ID_ONE)
        self.assertEqual(acked_a['status'], 'acknowledged')
        self.assertEqual(submitted_a['status'], 'submitted')
        after_b = self.registry.get_handover(TENANT_B, HANDOVER_ID_ONE)
        self.assertEqual(after_b['status'], 'draft')
        self.assertEqual(after_b['summary'],
                         'Tenant bravo synthetic summary.')
        self.assertIsNone(after_b['submitted_by'])
        self.assertIsNone(after_b['acknowledged_by'])
        self.assertEqual(self.events(TENANT_A)['count'], 3)
        self.assertEqual(self.events(TENANT_B)['count'], 1)
        self.assertEqual(self.events(TENANT_B)['items'][0]['handover_id'],
                         HANDOVER_ID_ONE)
        self.assertEqual(self.registry.list_handovers(TENANT_A)['items'],
                         [acked_a])
        self.assertEqual(self.registry.list_handovers(TENANT_B)['items'],
                         [after_b])
        with self.assertRaises(ShiftHandoverNotFoundError):
            self.submit(HANDOVER_ID_ONE, tenant=TENANT_C)
        with self.assertRaises(ShiftHandoverNotFoundError):
            self.ack(HANDOVER_ID_ONE, tenant=TENANT_C)
        self.assertEqual(self.registry.list_handovers(TENANT_C)['items'], [])
        self.assertEqual(self.events(TENANT_C)['items'], [])
        self.assertIsNone(self.registry.get_handover(
            TENANT_C, HANDOVER_ID_ONE))
        submitted_b = self.submit(
            HANDOVER_ID_ONE, tenant=TENANT_B,
            submitted_by='outgoing-op-alpha', at=T0 + 20)
        self.assertEqual(submitted_b['tenant_id'], TENANT_B)
        self.assertEqual(submitted_b['status'], 'submitted')
        self.assertEqual(self.events(TENANT_B)['count'], 2)
        self.assertEqual(self.events(TENANT_A)['count'], 3)

    def test_persistence_permissions_triggers_close_memory_and_errors(self):
        self.assertEqual(stat.S_IMODE(
            self.path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(
            self.path.parent.stat().st_mode), 0o700)
        created = self.create(handover_id=HANDOVER_ID_ONE)
        submitted = self.submit(HANDOVER_ID_ONE)
        acked = self.ack(HANDOVER_ID_ONE)
        events_before = self.events()
        self.registry.close()
        self.registry.close()
        self.addCleanup(self.registry.close)
        for call in (
                lambda: self.registry.get_handover(TENANT_A, HANDOVER_ID_ONE),
                lambda: self.registry.list_handovers(TENANT_A),
                lambda: self.registry.list_events(TENANT_A),
                lambda: self.create(),
                lambda: self.submit(HANDOVER_ID_ONE),
                lambda: self.ack(HANDOVER_ID_ONE)):
            with self.assertRaises(ShiftHandoverStorageError) as caught:
                call()
            self.assertEqual(str(caught.exception),
                             'Shift handover storage unavailable')

        reopened = PilotShiftHandoverRegistry(
            self.path, now=lambda: self.clock[0])
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.get_handover(TENANT_A, HANDOVER_ID_ONE),
                         acked)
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
                    " SET summary='tampered' WHERE handover_id=?",
                    (HANDOVER_ID_ONE,))
            db.rollback()
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    'UPDATE ' + RECORDS_TABLE +
                    " SET status='draft' WHERE handover_id=?",
                    (HANDOVER_ID_ONE,))
            db.rollback()
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    'UPDATE ' + EVENTS_TABLE +
                    " SET action='handover_created' WHERE event_id=1")
            db.rollback()
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute('DELETE FROM ' + EVENTS_TABLE)
            db.rollback()
            self.assertEqual(db.execute(
                'SELECT COUNT(*) FROM ' + RECORDS_TABLE).fetchone()[0], 1)
            self.assertEqual(db.execute(
                'SELECT COUNT(*) FROM ' + EVENTS_TABLE).fetchone()[0], 3)
        self.assertEqual(reopened.get_handover(TENANT_A, HANDOVER_ID_ONE),
                         acked)
        self.assertEqual(reopened.list_events(TENANT_A)['count'], 3)
        self.assertEqual(created['status'], 'draft')
        self.assertEqual(submitted['status'], 'submitted')

        with PilotShiftHandoverRegistry(
                ':memory:', now=lambda: T0) as memory:
            record = memory.create_draft(
                TENANT_A,
                outgoing_operator_label='outgoing-mem',
                incoming_operator_label='incoming-mem',
                site_label='site-mem', shift_start=T0,
                shift_end=T0 + 3600, summary='Synthetic memory summary.',
                handover_id=HANDOVER_ID_ONE)
            self.assertEqual(record['handover_id'], HANDOVER_ID_ONE)
            self.assertEqual(memory.list_events(TENANT_A)['count'], 1)
        with self.assertRaises(ShiftHandoverStorageError):
            memory.list_handovers(TENANT_A)
        other_memory = PilotShiftHandoverRegistry(':memory:')
        self.addCleanup(other_memory.close)
        self.assertIsNone(other_memory.get_handover(
            TENANT_A, HANDOVER_ID_ONE))
        self.assertEqual(other_memory.list_handovers(TENANT_A)['count'], 0)

        bad_clock = PilotShiftHandoverRegistry(
            ':memory:', now=lambda: 'not-a-clock')
        self.addCleanup(bad_clock.close)
        with self.assertRaises(ShiftHandoverError) as caught:
            bad_clock.create_draft(
                TENANT_A, outgoing_operator_label='outgoing-op-alpha',
                incoming_operator_label='incoming-op-alpha',
                site_label='site-alpha-01', shift_start=T0,
                shift_end=T0 + 3600, summary='Synthetic summary.')
        self.assertEqual(str(caught.exception),
                         'Shift handover clock is invalid')
        self.assertEqual(bad_clock.list_handovers(TENANT_A)['items'], [])
        self.assertEqual(bad_clock.list_events(TENANT_A)['items'], [])
        bad_generator = PilotShiftHandoverRegistry(
            ':memory:', now=lambda: T0, id_generator=lambda prefix: 'bad')
        self.addCleanup(bad_generator.close)
        with self.assertRaises(ShiftHandoverError) as caught:
            bad_generator.create_draft(
                TENANT_A, outgoing_operator_label='outgoing-op-alpha',
                incoming_operator_label='incoming-op-alpha',
                site_label='site-alpha-01', shift_start=T0,
                shift_end=T0 + 3600, summary='Synthetic summary.')
        self.assertEqual(str(caught.exception),
                         'Shift handover id generator is invalid')
        with self.assertRaises(ShiftHandoverError) as caught:
            bad_generator.create_draft(
                TENANT_A, outgoing_operator_label='outgoing-op-alpha',
                incoming_operator_label='incoming-op-alpha',
                site_label='site-alpha-01', shift_start=T0,
                shift_end=T0 + 3600, summary='Synthetic summary.')
        self.assertEqual(str(caught.exception),
                         'Shift handover id generator is invalid')
        fixed_id = 'hov_' + 'a' * 24
        collision = PilotShiftHandoverRegistry(
            ':memory:', now=lambda: T0,
            id_generator=lambda prefix: fixed_id)
        self.addCleanup(collision.close)
        first = collision.create_draft(
            TENANT_A, outgoing_operator_label='outgoing-op-alpha',
            incoming_operator_label='incoming-op-alpha',
            site_label='site-alpha-01', shift_start=T0,
            shift_end=T0 + 3600, summary='Synthetic summary.')
        self.assertEqual(first['handover_id'], fixed_id)
        with self.assertRaises(ShiftHandoverStorageError) as caught:
            collision.create_draft(
                TENANT_A, outgoing_operator_label='outgoing-op-alpha',
                incoming_operator_label='incoming-op-alpha',
                site_label='site-alpha-01', shift_start=T0,
                shift_end=T0 + 3600, summary='Second synthetic summary.')
        self.assertEqual(str(caught.exception),
                         'Could not allocate handover id')
        self.assertEqual(collision.list_handovers(TENANT_A)['count'], 1)
        self.assertEqual(collision.list_events(TENANT_A)['count'], 1)

        with self.assertRaises(ShiftHandoverValidationError):
            PilotShiftHandoverRegistry(None)
        with self.assertRaises(ShiftHandoverValidationError):
            PilotShiftHandoverRegistry(':memory:', now='not-callable')
        with self.assertRaises(ShiftHandoverValidationError):
            PilotShiftHandoverRegistry(':memory:', id_generator='no')
        symlink = self.root / 'symlink.sqlite3'
        symlink.symlink_to(self.path)
        with self.assertRaises(ShiftHandoverStorageError) as caught:
            PilotShiftHandoverRegistry(symlink)
        self.assertEqual(str(caught.exception),
                         'Shift handover storage unavailable')
        self.assertNotIn(str(self.root), str(caught.exception))


class ShiftHandoverSafetyTests(ShiftHandoverBase):
    def test_timezone_text_rules_at_override_and_strict_json(self):
        plus10 = timezone(timedelta(hours=10))
        start_local = datetime(2027, 1, 16, 6, 30, 15, 123456, tzinfo=plus10)
        end_z = '2027-01-15T22:30:15.223456Z'
        created = self.registry.create_draft(
            TENANT_A,
            outgoing_operator_label='Operator-Out-01',
            incoming_operator_label='Operator-In-01',
            site_label='site_alpha-01',
            shift_start=start_local,
            shift_end=end_z,
            summary='  Line one\nLine two\tTabbed.  ',
            open_risks=(' First risk. ', 'Second risk.', 'First risk.'),
            fuel_status_note='  Fuel note line\nsecond line.  ',
            created_by='actor-01',
            at='2027-01-15T20:30:15.123456+10:00')
        self.assertEqual(created['shift_start'],
                         '2027-01-15T20:30:15.123456+00:00')
        self.assertEqual(created['shift_end'],
                         '2027-01-15T22:30:15.223456+00:00')
        self.assertEqual(created['created_at'],
                         '2027-01-15T10:30:15.123456+00:00')
        self.assertEqual(created['summary'],
                         'Line one\nLine two\tTabbed.')
        self.assertEqual(created['open_risks'],
                         ['First risk.', 'Second risk.', 'First risk.'])
        self.assertEqual(created['fuel_status_note'],
                         'Fuel note line\nsecond line.')
        self.assertEqual(created['outgoing_operator_label'],
                         'Operator-Out-01')
        self.assertEqual(created['site_label'], 'site_alpha-01')
        encoded = json.dumps(created, sort_keys=True, allow_nan=False)
        self.assertIsInstance(encoded, str)
        self.assertEqual(set(created), RECORD_KEYS)

        events = self.events()
        self.assertEqual(json.dumps(
            events, sort_keys=True, allow_nan=False),
            json.dumps(events, sort_keys=True, allow_nan=False))
        self.assertEqual(events['items'][0]['at'],
                         '2027-01-15T10:30:15.123456+00:00')
        for marker in ('token=', 'password=', 'Bearer ', 'ghp_', 'sk-',
                       'pbkdf2_sha256$', 'atlasiq_pilot_session='):
            if marker == 'ghp_':
                value = 'ghp_' + 'A' * 24
            elif marker == 'pbkdf2_sha256$':
                value = 'pbkdf2_sha256$600000$salt$hash'
            else:
                value = marker + SECRET_SENTINEL
            with self.assertRaises(ShiftHandoverValidationError) as caught:
                self.create(summary=value)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
            self.assertNotIn(value, str(caught.exception))

    def test_determinism_no_external_calls_logging_or_secret_storage(self):
        def build():
            clock = [T0]
            sequence = [0]

            def next_id(prefix):
                sequence[0] += 1
                return prefix + '%024x' % sequence[0]

            registry = PilotShiftHandoverRegistry(
                ':memory:', now=lambda: clock[0], id_generator=next_id)
            created = registry.create_draft(
                TENANT_A, outgoing_operator_label='outgoing-det-01',
                incoming_operator_label='incoming-det-01',
                site_label='site-det-01',
                shift_start=datetime.fromtimestamp(T0, timezone.utc),
                shift_end=T0 + 6 * 3600,
                summary='Synthetic deterministic summary.',
                open_risks=['Synthetic risk one.', 'Synthetic risk two.'],
                fuel_status_note='Synthetic fuel note.',
                created_by='det-actor')
            clock[0] += 60
            submitted = registry.submit_handover(
                TENANT_A, created['handover_id'],
                submitted_by='outgoing-det-01')
            clock[0] += 120
            acknowledged = registry.acknowledge_handover(
                TENANT_A, created['handover_id'],
                acknowledged_by='incoming-det-01',
                note='Synthetic deterministic ack.')
            return (created, submitted, acknowledged,
                    registry.list_events(TENANT_A),
                    registry.get_handover(TENANT_A, created['handover_id']))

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
            self.submit(stored['handover_id'])
            self.ack(stored['handover_id'])
            self.registry.get_handover(TENANT_A, stored['handover_id'])
            self.registry.list_handovers(TENANT_A)
            self.events(TENANT_A)
        self.assertEqual(left, right)
        self.assertEqual(out.getvalue(), '')
        self.assertEqual(err.getvalue(), '')
        self.assertFalse(marker.exists())
        self.assertEqual(left[0]['status'], 'draft')
        self.assertEqual(left[1]['status'], 'submitted')
        self.assertEqual(left[2]['status'], 'acknowledged')
        self.assertEqual(left[3]['count'], 3)
        self.assertEqual(left[4], left[2])

        secret = 'password=' + SECRET_SENTINEL
        for call in (
                lambda: self.create(summary=secret),
                lambda: self.create(open_risks=[secret]),
                lambda: self.create(fuel_status_note=secret),
                lambda: self.create(created_by=secret),
                lambda: self.create(tenant=secret),
                lambda: self.create(outgoing=secret),
                lambda: self.create(incoming=secret),
                lambda: self.create(site=secret),
                lambda: self.submit(stored['handover_id'],
                                    submitted_by=secret),
                lambda: self.ack(stored['handover_id'],
                                 acknowledged_by=secret)):
            with self.assertRaises(ShiftHandoverError) as caught:
                call()
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
            self.assertNotIn(str(self.root), str(caught.exception))
        tables, dump = self.db_dump()
        self.assertEqual(tables, [EVENTS_TABLE, RECORDS_TABLE])
        self.assertNotIn(SECRET_SENTINEL, dump)
        self.assertNotIn(SECRET_SENTINEL.lower(), dump.lower())
        self.assertNotIn('synthetic-a382-secret', dump.lower())
        self.assertIsInstance(json.dumps(
            left[4], sort_keys=True, allow_nan=False), str)
        self.assertNotIn('Synthetic deterministic summary',
                         json.dumps(left[3], sort_keys=True))


if __name__ == '__main__':
    unittest.main()
