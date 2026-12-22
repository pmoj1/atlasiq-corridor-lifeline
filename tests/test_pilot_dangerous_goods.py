"""A389 deterministic synthetic tests for the pilot dangerous-goods registry.

Disposable temp SQLite files under the SSD TMPDIR, injected deterministic
clock/id generator and synthetic tenant/consignment/UN/class/packing-group/
quantity/unit/packaging labels only. No real dangerous-goods classifications,
regulatory advice, people, personal data, customers, prices, provider/network/
email/deployment calls or secrets are used.
"""
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from decimal import Decimal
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

from corridor_lifeline.pilot_dangerous_goods import (
    DECLARATIONS_TABLE,
    DECLARATION_ID_BYTES,
    DECLARATION_ID_PATTERN,
    DECLARATION_ID_PREFIX,
    DECLARATION_SOURCE,
    DEFAULT_LIST_LIMIT,
    DEFAULT_MAX_DECLARATIONS_PER_TENANT,
    EVENTS_TABLE,
    EVENT_ACTIONS,
    HARD_MAX_DECLARATIONS_PER_TENANT,
    LEGAL_TRANSITIONS,
    MAX_ACTOR_CHARS,
    MAX_DECIMAL_PLACES,
    MAX_LABEL_CHARS,
    MAX_LIST_LIMIT,
    MAX_LIST_OFFSET,
    MAX_QUANTITY,
    MAX_TENANT_ID_LENGTH,
    MAX_UNIT_CHARS,
    PACKING_GROUPS,
    PilotDangerousGoodsRegistry,
    REDACTED,
    STATUSES,
    DangerousGoodsConflictError,
    DangerousGoodsError,
    DangerousGoodsLimitError,
    DangerousGoodsNotFoundError,
    DangerousGoodsRegistry,
    DangerousGoodsSecretError,
    DangerousGoodsStateError,
    DangerousGoodsStorageError,
    DangerousGoodsStore,
    DangerousGoodsValidationError,
    PilotDangerousGoodsStore,
)

T0 = 1_800_000_000.0
TENANT_A = 'ten_a389_alpha'
TENANT_B = 'ten_a389_bravo'
TENANT_C = 'ten_a389_charlie'
DECLARATION_ID_ONE = 'dgd_' + '0' * 23 + '1'
DECLARATION_ID_TWO = 'dgd_' + '0' * 23 + '2'
SECRET_SENTINEL = 'SYNTHETIC-A389-SECRET-8f2c'
PII_EMAIL = 'synthetic.person@example.test'
PII_PHONE = '+61 400 000 000'
DECLARATION_RE = re.compile(DECLARATION_ID_PATTERN)
DECLARATION_KEYS = {
    'declaration_id', 'tenant_id', 'consignment_label', 'un_number',
    'un_class', 'packing_group', 'quantity', 'unit', 'packaging_label',
    'status', 'is_draft', 'is_declared', 'is_accepted', 'is_rejected',
    'is_closed', 'revision', 'created_by', 'created_at', 'updated_by',
    'updated_at', 'status_changed_by', 'status_changed_at', 'declared_at',
    'accepted_at', 'rejected_at', 'closed_at', 'record_source',
    'regulatory_advice_provided', 'classification_invented',
    'regulatory_validation_performed', 'external_calls',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'declaration_id', 'action', 'actor', 'at',
    'detail',
}
CREATED_DETAIL_KEYS = {
    'consignment_label', 'un_number', 'un_class', 'packing_group',
    'quantity', 'unit', 'packaging_label', 'status', 'revision',
}


def iso_from_epoch(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat(
        timespec='microseconds')


class DangerousGoodsBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / 'vault' / 'dangerous_goods.sqlite3'
        self.clock = [T0]
        self._sequence = 0

        def next_id(prefix):
            self._sequence += 1
            return prefix + '%024x' % self._sequence

        self.registry = PilotDangerousGoodsRegistry(
            self.path, now=lambda: self.clock[0], id_generator=next_id)
        self.addCleanup(self.registry.close)

    def advance(self, seconds):
        self.clock[0] += seconds

    def create(self, *, tenant=TENANT_A,
               consignment_label='consignment-synth-01',
               un_number='UN9999', un_class='9', packing_group='II',
               quantity='12.5', unit='kg',
               packaging_label='packaging-synth-drum-01',
               actor='tenant-admin-actor', declaration_id=None, at=None,
               **kwargs):
        params = {
            'consignment_label': consignment_label,
            'un_number': un_number,
            'un_class': un_class,
            'packing_group': packing_group,
            'quantity': quantity,
            'unit': unit,
            'packaging_label': packaging_label,
            'actor': actor,
            'declaration_id': declaration_id,
            'at': at,
        }
        params.update(kwargs)
        return self.registry.create_declaration(tenant, **params)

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


class DangerousGoodsCreationTests(DangerousGoodsBase):
    def test_create_declaration_fields_canonicalization_events_and_aliases(self):
        start = datetime.fromtimestamp(T0, timezone.utc)
        created = self.registry.create_declaration(
            TENANT_A,
            consignment_label='  Consignment-Synth-01  ',
            un_number='un1234',
            un_class='2.1',
            packing_group='ii',
            quantity=Decimal('12.5000'),
            unit='kg',
            packaging_label='  Packaging-Synth-Drum-01  ',
            actor='admin-actor-01',
            at=start)
        self.assertEqual(set(created), DECLARATION_KEYS)
        self.assertRegex(created['declaration_id'], DECLARATION_RE)
        self.assertEqual(created['declaration_id'], DECLARATION_ID_ONE)
        self.assertEqual(created['tenant_id'], TENANT_A)
        self.assertEqual(created['consignment_label'],
                         'Consignment-Synth-01')
        self.assertEqual(created['un_number'], 'UN1234')
        self.assertEqual(created['un_class'], '2.1')
        self.assertEqual(created['packing_group'], 'II')
        self.assertEqual(created['quantity'], '12.5')
        self.assertEqual(created['unit'], 'kg')
        self.assertEqual(created['packaging_label'],
                         'Packaging-Synth-Drum-01')
        self.assertEqual(created['status'], 'draft')
        self.assertTrue(created['is_draft'])
        for flag in ('is_declared', 'is_accepted', 'is_rejected',
                     'is_closed'):
            self.assertFalse(created[flag])
        self.assertEqual(created['revision'], 1)
        self.assertEqual(created['created_by'], 'admin-actor-01')
        self.assertEqual(created['created_at'], iso_from_epoch(T0))
        self.assertEqual(created['updated_by'], 'admin-actor-01')
        self.assertEqual(created['updated_at'], iso_from_epoch(T0))
        self.assertEqual(created['status_changed_by'], 'admin-actor-01')
        self.assertEqual(created['status_changed_at'], iso_from_epoch(T0))
        for key in ('declared_at', 'accepted_at', 'rejected_at',
                    'closed_at'):
            self.assertIsNone(created[key])
        self.assertEqual(created['record_source'], DECLARATION_SOURCE)
        self.assertFalse(created['regulatory_advice_provided'])
        self.assertFalse(created['classification_invented'])
        self.assertFalse(created['regulatory_validation_performed'])
        self.assertEqual(created['external_calls'], 0)
        self.assertEqual(self.registry.get_declaration(
            TENANT_A, DECLARATION_ID_ONE), created)
        self.assertEqual(self.registry.list_declarations(TENANT_A),
                         {'items': [created], 'count': 1})
        self.assertIsNone(self.registry.get_declaration(
            TENANT_A, 'dgd_' + 'f' * 24))
        events = self.events()
        self.assertEqual(events['count'], 1)
        event = events['items'][0]
        self.assertEqual(set(event), EVENT_KEYS)
        self.assertEqual(event['event_id'], 1)
        self.assertEqual(event['tenant_id'], TENANT_A)
        self.assertEqual(event['declaration_id'], DECLARATION_ID_ONE)
        self.assertEqual(event['action'], 'created')
        self.assertEqual(event['actor'], 'admin-actor-01')
        self.assertEqual(event['at'], iso_from_epoch(T0))
        self.assertEqual(set(event['detail']), CREATED_DETAIL_KEYS)
        self.assertEqual(event['detail'], {
            'consignment_label': 'Consignment-Synth-01',
            'un_number': 'UN1234',
            'un_class': '2.1',
            'packing_group': 'II',
            'quantity': '12.5',
            'unit': 'kg',
            'packaging_label': 'Packaging-Synth-Drum-01',
            'status': 'draft',
            'revision': 1,
        })
        for forbidden in ('price', 'currency', 'cost', 'customer', 'email',
                          'phone', 'address', 'password', 'token', 'cookie',
                          'licence', 'authority', 'deleted_at'):
            self.assertNotIn(forbidden, json.dumps(created).lower())
        self.assertEqual({path.name for path in self.path.parent.iterdir()},
                         {'dangerous_goods.sqlite3'})

        self.advance(30)
        defaults = self.create(
            consignment_label='consignment-synth-02',
            un_number='0007', un_class='9', packing_group='I',
            quantity=5, unit='L',
            packaging_label='packaging-synth-box-02', actor=None)
        self.assertEqual(defaults['declaration_id'], DECLARATION_ID_TWO)
        self.assertEqual(defaults['un_number'], 'UN0007')
        self.assertEqual(defaults['quantity'], '5')
        self.assertEqual(defaults['created_by'], 'system')
        self.assertEqual(defaults['created_at'], iso_from_epoch(T0 + 30))
        self.assertEqual(self.events()['count'], 2)
        explicit = self.create(
            consignment_label='consignment-synth-03',
            packaging_label='packaging-synth-box-03',
            quantity='0.000001', unit='mL',
            declaration_id='dgd_' + '0' * 23 + '9')
        self.assertEqual(explicit['declaration_id'],
                         'dgd_' + '0' * 23 + '9')
        self.assertEqual(explicit['quantity'], '0.000001')
        self.assertEqual(self.events()['count'], 3)
        self.assertEqual(STATUSES,
                         ('draft', 'declared', 'accepted', 'rejected',
                          'closed'))
        self.assertEqual(LEGAL_TRANSITIONS, {
            'draft': ('declared',),
            'declared': ('accepted', 'rejected'),
            'accepted': ('closed',),
            'rejected': ('closed',),
            'closed': (),
        })
        self.assertEqual(PACKING_GROUPS, ('I', 'II', 'III'))
        self.assertEqual(EVENT_ACTIONS, ('created', 'status_changed'))
        self.assertEqual(DECLARATION_ID_PREFIX, 'dgd_')
        self.assertEqual(DECLARATION_ID_BYTES, 12)
        self.assertEqual(DECLARATION_SOURCE,
                         'caller_supplied_synthetic')
        self.assertIs(DangerousGoodsRegistry, PilotDangerousGoodsRegistry)
        self.assertIs(PilotDangerousGoodsStore,
                      PilotDangerousGoodsRegistry)
        self.assertIs(DangerousGoodsStore, PilotDangerousGoodsRegistry)
        self.assertEqual(DEFAULT_LIST_LIMIT, 200)
        self.assertEqual(MAX_LIST_LIMIT, 500)
        self.assertEqual(MAX_LIST_OFFSET, 100000)
        self.assertEqual(DEFAULT_MAX_DECLARATIONS_PER_TENANT, 5000)
        self.assertEqual(HARD_MAX_DECLARATIONS_PER_TENANT, 20000)
        self.assertEqual(MAX_DECIMAL_PLACES, 6)
        self.assertEqual(MAX_QUANTITY, Decimal('1000000000'))
        self.assertTrue(issubclass(DangerousGoodsSecretError,
                                   DangerousGoodsValidationError))

    def test_explicit_duplicate_conflict_and_same_id_other_tenant(self):
        created = self.create(declaration_id=DECLARATION_ID_ONE)
        events_before = self.events()['count']
        with self.assertRaises(DangerousGoodsConflictError) as caught:
            self.create(declaration_id=DECLARATION_ID_ONE,
                        consignment_label='duplicate-' + SECRET_SENTINEL)
        self.assertEqual(
            str(caught.exception),
            'Dangerous goods declaration already exists')
        self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.events()['count'], events_before)
        other = self.create(
            tenant=TENANT_B, declaration_id=DECLARATION_ID_ONE,
            consignment_label='consignment-bravo-01',
            packaging_label='packaging-bravo-01')
        self.assertEqual(other['declaration_id'], DECLARATION_ID_ONE)
        self.assertEqual(other['tenant_id'], TENANT_B)
        self.assertEqual(self.registry.list_declarations(
            TENANT_A)['count'], 1)
        self.assertEqual(self.registry.list_declarations(
            TENANT_B)['count'], 1)
        self.assertEqual(self.events(TENANT_A)['count'], 1)
        self.assertEqual(self.events(TENANT_B)['count'], 1)
        self.assertEqual(created['status'], 'draft')

    def test_validation_secret_pii_free_no_mutation_and_extra_fields(self):
        baseline = self.create()
        dump_before = self.db_dump()
        events_before = self.events()['count']
        bad_calls = [
            {'tenant': None}, {'tenant': ''}, {'tenant': ' bad'},
            {'tenant': 'ten ant'}, {'tenant': 'x' * (MAX_TENANT_ID_LENGTH + 1)},
            {'tenant': 'token:abc'},
            {'consignment_label': None}, {'consignment_label': ''},
            {'consignment_label': '   '}, {'consignment_label': 42},
            {'consignment_label': 'x' * (MAX_LABEL_CHARS + 1)},
            {'consignment_label': 'bad\x00control'},
            {'consignment_label': 'bad\x1fcontrol'},
            {'consignment_label': 'bad\x7fcontrol'},
            {'consignment_label': 'password=' + SECRET_SENTINEL},
            {'consignment_label': 'Bearer ' + SECRET_SENTINEL},
            {'consignment_label': 'sk-' + 'A' * 24},
            {'consignment_label': PII_EMAIL},
            {'consignment_label': PII_PHONE},
            {'packaging_label': None}, {'packaging_label': ''},
            {'packaging_label': '   '}, {'packaging_label': 7},
            {'packaging_label': 'x' * (MAX_LABEL_CHARS + 1)},
            {'packaging_label': 'bad\ncontrol'},
            {'packaging_label': 'secret=' + SECRET_SENTINEL},
            {'packaging_label': PII_EMAIL},
            {'packaging_label': '+1 (555) 123-4567'},
            {'un_number': None}, {'un_number': ''}, {'un_number': 1234},
            {'un_number': True}, {'un_number': 'UN12'},
            {'un_number': 'UN12345'}, {'un_number': '12345'},
            {'un_number': 'AB1234'}, {'un_number': 'UN-1234'},
            {'un_number': ' UN1234'}, {'un_number': 'UN1234 '},
            {'un_number': 'token:' + SECRET_SENTINEL},
            {'un_class': None}, {'un_class': ''}, {'un_class': 9},
            {'un_class': '0'}, {'un_class': '10'}, {'un_class': '2.10'},
            {'un_class': 'class-9'}, {'un_class': '9 '},
            {'un_class': '9;drop'}, {'un_class': 'token:x'},
            {'packing_group': None}, {'packing_group': ''},
            {'packing_group': 2}, {'packing_group': 'IV'},
            {'packing_group': 'II '}, {'packing_group': 'IIII'},
            {'packing_group': 'secret:x'},
            {'quantity': None}, {'quantity': True}, {'quantity': 0},
            {'quantity': -1}, {'quantity': '-1'}, {'quantity': '0'},
            {'quantity': '0.0'}, {'quantity': '1e3'},
            {'quantity': '1.1234567'},
            {'quantity': '1000000000.000001'},
            {'quantity': float('nan')}, {'quantity': float('inf')},
            {'quantity': ''}, {'quantity': ' 1'}, {'quantity': []},
            {'unit': None}, {'unit': ''}, {'unit': ' k g'},
            {'unit': '1kg'}, {'unit': 'k' * (MAX_UNIT_CHARS + 1)},
            {'unit': 'token='}, {'unit': PII_EMAIL}, {'unit': 5},
            {'actor': 'bad actor\x00'}, {'actor': 7},
            {'actor': 'x' * (MAX_ACTOR_CHARS + 1)},
            {'actor': PII_EMAIL}, {'actor': PII_PHONE},
            {'declaration_id': 'bad-id'},
            {'at': '2027-01-15T08:00:00'},
            {'at': 'not-a-time'}, {'at': True},
        ]
        for call in bad_calls:
            params = dict(call)
            tenant = params.pop('tenant', TENANT_A)
            with self.subTest(call=call):
                if tenant != TENANT_A:
                    with self.assertRaises(DangerousGoodsValidationError
                                           ) as caught:
                        self.create(tenant=tenant)
                else:
                    with self.assertRaises(DangerousGoodsValidationError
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
        self.assertEqual(self.registry.get_declaration(
            TENANT_A, baseline['declaration_id']), baseline)
        with self.assertRaises(DangerousGoodsValidationError) as caught:
            self.create(customer_label='synthetic-customer')
        self.assertEqual(
            str(caught.exception), 'Unsupported fields are not accepted')
        self.assertNotIn('synthetic-customer', str(caught.exception))
        with self.assertRaises(DangerousGoodsValidationError) as caught:
            self.create(regulatory_advice='synthetic advice')
        self.assertEqual(
            str(caught.exception), 'Unsupported fields are not accepted')
        self.assertEqual(self.db_dump(), dump_before)
        self.assertNotIn(SECRET_SENTINEL, self.db_dump()[1])

        redacted = self.create(
            actor='password=' + SECRET_SENTINEL,
            declaration_id=DECLARATION_ID_TWO)
        self.assertEqual(redacted['created_by'], REDACTED)
        self.assertEqual(redacted['updated_by'], REDACTED)
        self.assertEqual(redacted['status_changed_by'], REDACTED)
        self.assertNotIn(SECRET_SENTINEL, self.db_dump()[1])
        self.assertEqual(self.events()['items'][-1]['actor'], REDACTED)


class DangerousGoodsLifecycleTests(DangerousGoodsBase):
    def test_lifecycle_accept_path_state_errors_timestamps_and_events(self):
        created = self.create(declaration_id=DECLARATION_ID_ONE)
        for target in ('accepted', 'rejected', 'closed', 'draft'):
            with self.assertRaises(DangerousGoodsStateError) as caught:
                self.registry.update_status(
                    TENANT_A, DECLARATION_ID_ONE, target)
            self.assertEqual(
                str(caught.exception),
                'Invalid dangerous goods declaration status transition '
                f'from draft to {target}')
            self.assertEqual(self.registry.get_declaration(
                TENANT_A, DECLARATION_ID_ONE), created)
            self.assertEqual(self.events()['count'], 1)
        with self.assertRaises(DangerousGoodsStateError) as caught:
            self.registry.declare_declaration(
                TENANT_A, DECLARATION_ID_ONE, at=T0 - 1)
        self.assertEqual(
            str(caught.exception),
            'Status change time cannot precede the previous status timestamp')
        self.assertEqual(self.registry.get_declaration(
            TENANT_A, DECLARATION_ID_ONE), created)

        self.advance(60)
        declared = self.registry.declare_declaration(
            TENANT_A, DECLARATION_ID_ONE, actor='declarant-actor')
        self.assertEqual(declared['status'], 'declared')
        self.assertTrue(declared['is_declared'])
        self.assertFalse(declared['is_draft'])
        self.assertEqual(declared['revision'], 2)
        self.assertEqual(declared['updated_by'], 'declarant-actor')
        self.assertEqual(declared['updated_at'], iso_from_epoch(T0 + 60))
        self.assertEqual(declared['status_changed_by'], 'declarant-actor')
        self.assertEqual(declared['status_changed_at'],
                         iso_from_epoch(T0 + 60))
        self.assertEqual(declared['declared_at'], iso_from_epoch(T0 + 60))
        self.assertIsNone(declared['accepted_at'])
        self.assertIsNone(declared['rejected_at'])
        self.assertIsNone(declared['closed_at'])
        events = self.events()
        self.assertEqual(events['count'], 2)
        self.assertEqual(events['items'][1], {
            'event_id': 2,
            'tenant_id': TENANT_A,
            'declaration_id': DECLARATION_ID_ONE,
            'action': 'status_changed',
            'actor': 'declarant-actor',
            'at': iso_from_epoch(T0 + 60),
            'detail': {
                'from_status': 'draft',
                'to_status': 'declared',
                'revision': 2,
            },
        })
        with self.assertRaises(DangerousGoodsStateError) as caught:
            self.registry.declare_declaration(TENANT_A, DECLARATION_ID_ONE)
        self.assertEqual(
            str(caught.exception),
            'Invalid dangerous goods declaration status transition '
            'from declared to declared')
        self.assertEqual(self.events()['count'], 2)

        self.advance(60)
        accepted = self.registry.accept_declaration(
            TENANT_A, DECLARATION_ID_ONE, actor='accept-actor')
        self.assertEqual(accepted['status'], 'accepted')
        self.assertTrue(accepted['is_accepted'])
        self.assertEqual(accepted['revision'], 3)
        self.assertEqual(accepted['declared_at'], iso_from_epoch(T0 + 60))
        self.assertEqual(accepted['accepted_at'], iso_from_epoch(T0 + 120))
        self.assertIsNone(accepted['rejected_at'])
        self.assertEqual(accepted['status_changed_by'], 'accept-actor')
        self.assertEqual(self.events()['count'], 3)
        self.assertEqual(self.events()['items'][2]['detail'], {
            'from_status': 'declared',
            'to_status': 'accepted',
            'revision': 3,
        })
        with self.assertRaises(DangerousGoodsStateError) as caught:
            self.registry.reject_declaration(TENANT_A, DECLARATION_ID_ONE)
        self.assertEqual(
            str(caught.exception),
            'Invalid dangerous goods declaration status transition '
            'from accepted to rejected')
        self.advance(60)
        closed = self.registry.close_declaration(
            TENANT_A, DECLARATION_ID_ONE, actor='close-actor')
        self.assertEqual(closed['status'], 'closed')
        self.assertTrue(closed['is_closed'])
        self.assertEqual(closed['revision'], 4)
        self.assertEqual(closed['declared_at'], iso_from_epoch(T0 + 60))
        self.assertEqual(closed['accepted_at'], iso_from_epoch(T0 + 120))
        self.assertEqual(closed['rejected_at'], None)
        self.assertEqual(closed['closed_at'], iso_from_epoch(T0 + 180))
        self.assertEqual(closed['status_changed_by'], 'close-actor')
        self.assertEqual(self.events()['count'], 4)
        for target in ('declared', 'accepted', 'rejected', 'closed'):
            with self.assertRaises(DangerousGoodsStateError) as caught:
                self.registry.update_status(
                    TENANT_A, DECLARATION_ID_ONE, target)
            self.assertEqual(
                str(caught.exception),
                'Invalid dangerous goods declaration status transition '
                f'from closed to {target}')
        self.assertEqual(self.registry.get_declaration(
            TENANT_A, DECLARATION_ID_ONE), closed)
        self.assertEqual(self.events()['count'], 4)
        self.assertEqual(self.registry.list_declarations(
            TENANT_A, status='closed')['items'], [closed])

    def test_reject_path_wrappers_aliases_and_time_order(self):
        created = self.create(
            consignment_label='consignment-reject-01',
            packaging_label='packaging-reject-01')
        self.advance(10)
        declared = self.registry.declare(
            TENANT_A, created['declaration_id'])
        self.advance(10)
        rejected = self.registry.reject(
            TENANT_A, created['declaration_id'], actor='reject-actor')
        self.assertEqual(rejected['status'], 'rejected')
        self.assertTrue(rejected['is_rejected'])
        self.assertEqual(rejected['declared_at'], iso_from_epoch(T0 + 10))
        self.assertEqual(rejected['rejected_at'], iso_from_epoch(T0 + 20))
        self.assertIsNone(rejected['accepted_at'])
        self.assertIsNone(rejected['closed_at'])
        self.assertEqual(rejected['revision'], 3)
        with self.assertRaises(DangerousGoodsStateError):
            self.registry.accept_declaration(
                TENANT_A, created['declaration_id'])
        with self.assertRaises(DangerousGoodsStateError) as caught:
            self.registry.close_declaration(
                TENANT_A, created['declaration_id'], at=T0 + 5)
        self.assertEqual(
            str(caught.exception),
            'Status change time cannot precede the previous status timestamp')
        self.assertEqual(self.registry.get_declaration(
            TENANT_A, created['declaration_id']), rejected)
        self.advance(10)
        closed = self.registry.close_declaration(
            TENANT_A, created['declaration_id'])
        self.assertEqual(closed['status'], 'closed')
        self.assertEqual(closed['declared_at'], iso_from_epoch(T0 + 10))
        self.assertEqual(closed['rejected_at'], iso_from_epoch(T0 + 20))
        self.assertEqual(closed['closed_at'], iso_from_epoch(T0 + 30))
        self.assertIsNone(closed['accepted_at'])
        self.assertEqual(self.events()['count'], 4)
        self.assertEqual([item['action'] for item in
                          self.events()['items']],
                         ['created', 'status_changed', 'status_changed',
                          'status_changed'])
        with self.assertRaises(DangerousGoodsValidationError) as caught:
            self.registry.update_status(
                TENANT_A, created['declaration_id'], 'declared',
                reason='synthetic extra')
        self.assertEqual(
            str(caught.exception), 'Unsupported fields are not accepted')
        self.assertNotIn('synthetic extra', str(caught.exception))

        missing = 'dgd_' + 'e' * 24
        for tenant in (TENANT_B, TENANT_C):
            with self.assertRaises(DangerousGoodsNotFoundError) as caught:
                self.registry.update_status(tenant, missing, 'declared')
            self.assertEqual(
                str(caught.exception),
                'Dangerous goods declaration not found')
            with self.assertRaises(DangerousGoodsNotFoundError):
                self.registry.declare_declaration(
                    tenant, created['declaration_id'])
            self.assertIsNone(self.registry.get_declaration(
                tenant, created['declaration_id']))
        self.assertEqual(self.events(TENANT_A)['count'], 4)
        self.assertEqual(self.events(TENANT_B)['count'], 0)


class DangerousGoodsListingTests(DangerousGoodsBase):
    def test_filters_ordering_pagination_events_and_validation(self):
        first = self.create(
            consignment_label='Consignment-Alpha', un_number='UN1001',
            un_class='3', packing_group='II', unit='kg',
            packaging_label='Packaging-Drum-A',
            declaration_id='dgd_' + '0' * 23 + 'a', at=T0)
        second = self.create(
            consignment_label='Consignment-Bravo', un_number='UN2002',
            un_class='8', packing_group='III', unit='L',
            packaging_label='Packaging-Box-B',
            declaration_id='dgd_' + '0' * 23 + 'b', at=T0)
        self.advance(10)
        third = self.create(
            consignment_label='Consignment-Alpha', un_number='UN3003',
            un_class='9', packing_group='I', unit='mL',
            packaging_label='Packaging-Drum-A',
            declaration_id='dgd_' + '0' * 23 + 'c', at=T0 + 20)
        other = self.create(
            tenant=TENANT_B, consignment_label='Consignment-Alpha',
            un_number='UN1001', un_class='3', packing_group='II',
            packaging_label='Packaging-Drum-A',
            declaration_id='dgd_' + '0' * 23 + 'd', at=T0)
        self.submit_declare(second['declaration_id'])
        self.submit_declare(first['declaration_id'])
        self.registry.accept_declaration(TENANT_A, first['declaration_id'])
        listing = self.registry.list_declarations(TENANT_A)
        self.assertEqual(listing['count'], 3)
        self.assertEqual([item['declaration_id'] for item in listing['items']],
                         [third['declaration_id'], first['declaration_id'],
                          second['declaration_id']])
        self.assertEqual(self.registry.list_declarations(
            TENANT_A, status='draft')['items'], [third])
        self.assertEqual(
            [item['declaration_id'] for item in
             self.registry.list_declarations(
                 TENANT_A, consignment_label=' consignment-alpha ')['items']],
            [third['declaration_id'], first['declaration_id']])
        self.assertEqual(
            [item['declaration_id'] for item in
             self.registry.list_declarations(
                 TENANT_A, un_number='1001')['items']],
            [first['declaration_id']])
        self.assertEqual(
            [item['declaration_id'] for item in
             self.registry.list_declarations(
                 TENANT_A, un_class='8')['items']],
            [second['declaration_id']])
        self.assertEqual(
            [item['declaration_id'] for item in
             self.registry.list_declarations(
                 TENANT_A, packing_group='ii')['items']],
            [first['declaration_id']])
        self.assertEqual(
            [item['declaration_id'] for item in
             self.registry.list_declarations(
                 TENANT_A, packaging_label='packaging-drum-a')['items']],
            [third['declaration_id'], first['declaration_id']])
        self.assertEqual(
            [item['declaration_id'] for item in
             self.registry.list_declarations(
                 TENANT_A, status='accepted',
                 consignment_label='Consignment-Alpha')['items']],
            [first['declaration_id']])
        page = self.registry.list_declarations(TENANT_A, limit=1, offset=1)
        self.assertEqual(page['count'], 1)
        self.assertEqual(page['items'][0]['declaration_id'],
                         first['declaration_id'])
        self.assertEqual(self.registry.list_declarations(
            TENANT_A, limit=2, offset=10), {'items': [], 'count': 0})
        self.assertEqual(self.registry.list_declarations(TENANT_C),
                         {'items': [], 'count': 0})
        self.assertEqual(other['tenant_id'], TENANT_B)
        for bad in (
                {'limit': 0}, {'limit': MAX_LIST_LIMIT + 1},
                {'limit': True}, {'limit': '1'}, {'offset': -1},
                {'offset': MAX_LIST_OFFSET + 1}, {'offset': True},
                {'status': 'Draft'}, {'status': 'unknown'},
                {'consignment_label': 'bad\x00label'},
                {'consignment_label': 'token=' + SECRET_SENTINEL},
                {'consignment_label': PII_EMAIL},
                {'un_number': 'bad'}, {'un_class': '0'},
                {'packing_group': 'IV'},
                {'packaging_label': ''}):
            with self.subTest(bad=bad):
                with self.assertRaises(DangerousGoodsValidationError) as caught:
                    self.registry.list_declarations(TENANT_A, **bad)
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
                self.assertNotIn(PII_EMAIL, str(caught.exception))

        events = self.events()
        self.assertEqual(events['count'], 6)
        self.assertEqual([item['event_id'] for item in events['items']],
                         sorted(item['event_id'] for item in events['items']))
        self.assertEqual([item['action'] for item in events['items']],
                         ['created', 'created', 'created', 'status_changed',
                          'status_changed', 'status_changed'])
        self.assertEqual(self.events(
            declaration_id=first['declaration_id'])['count'], 3)
        self.assertEqual(self.events(action='created')['count'], 3)
        self.assertEqual(self.events(
            action='status_changed')['items'][0]['declaration_id'],
            second['declaration_id'])
        self.assertEqual(self.events(limit=2, offset=1)['items'],
                         events['items'][1:3])
        self.assertEqual(self.events(limit=2, offset=99),
                         {'items': [], 'count': 0})
        self.assertEqual(self.events(TENANT_B)['count'], 1)
        self.assertEqual(self.events(TENANT_C), {'items': [], 'count': 0})
        for bad in (
                {'declaration_id': 'bad-id'}, {'action': 'deleted'},
                {'limit': 0}, {'limit': 501}, {'offset': -1}):
            with self.assertRaises(DangerousGoodsValidationError):
                self.events(**bad)
        self.assertEqual(self.events(TENANT_A)['count'], 6)
        self.assertEqual(self.registry.get_declaration(
            TENANT_A, first['declaration_id'])['status'], 'accepted')
        self.assertEqual(self.registry.get_declaration(
            TENANT_A, second['declaration_id'])['status'], 'declared')

    def submit_declare(self, declaration_id, *, tenant=TENANT_A):
        return self.registry.declare_declaration(tenant, declaration_id)


class DangerousGoodsIsolationStorageTests(DangerousGoodsBase):
    def test_tenant_isolation_same_ids_labels_independent_events(self):
        record_a = self.create(
            declaration_id=DECLARATION_ID_ONE,
            consignment_label='consignment-synth-shared',
            packaging_label='packaging-synth-shared')
        record_b = self.create(
            tenant=TENANT_B, declaration_id=DECLARATION_ID_ONE,
            consignment_label='consignment-synth-shared',
            packaging_label='packaging-synth-shared', at=T0 + 1)
        self.assertEqual(record_a['tenant_id'], TENANT_A)
        self.assertEqual(record_b['tenant_id'], TENANT_B)
        self.assertEqual(record_a['declaration_id'], record_b['declaration_id'])
        events_a = self.events(TENANT_A)
        events_b = self.events(TENANT_B)
        self.assertEqual(events_a['count'], 1)
        self.assertEqual(events_b['count'], 1)
        self.assertNotEqual(events_a['items'][0]['event_id'],
                            events_b['items'][0]['event_id'])
        self.advance(10)
        self.registry.declare_declaration(TENANT_A, DECLARATION_ID_ONE)
        self.registry.accept_declaration(TENANT_A, DECLARATION_ID_ONE)
        self.registry.close_declaration(TENANT_A, DECLARATION_ID_ONE)
        self.assertEqual(self.registry.get_declaration(
            TENANT_A, DECLARATION_ID_ONE)['status'], 'closed')
        still_b = self.registry.get_declaration(TENANT_B, DECLARATION_ID_ONE)
        self.assertEqual(still_b['status'], 'draft')
        self.assertIsNone(still_b['declared_at'])
        self.assertEqual(self.events(TENANT_A)['count'], 4)
        self.assertEqual(self.events(TENANT_B)['count'], 1)
        self.registry.declare_declaration(TENANT_B, DECLARATION_ID_ONE)
        self.assertEqual(self.registry.get_declaration(
            TENANT_B, DECLARATION_ID_ONE)['status'], 'declared')
        self.assertEqual(self.events(TENANT_B)['count'], 2)
        self.assertEqual(self.events(TENANT_A)['count'], 4)
        self.assertEqual(self.registry.list_declarations(
            TENANT_A, consignment_label='consignment-synth-shared'
        )['count'], 1)
        self.assertEqual(self.registry.list_declarations(
            TENANT_B, consignment_label='consignment-synth-shared'
        )['count'], 1)
        with self.assertRaises(DangerousGoodsNotFoundError):
            self.registry.declare_declaration(TENANT_C, DECLARATION_ID_ONE)
        self.assertIsNone(self.registry.get_declaration(
            TENANT_C, DECLARATION_ID_ONE))
        self.assertEqual(self.registry.list_declarations(TENANT_C)['items'], [])
        self.assertEqual(self.events(TENANT_C)['items'], [])

    def test_persistence_permissions_triggers_close_memory_caps_and_errors(self):
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(
            self.path.parent.stat().st_mode), 0o700)
        created = self.create(declaration_id=DECLARATION_ID_ONE)
        self.advance(10)
        declared = self.registry.declare_declaration(
            TENANT_A, DECLARATION_ID_ONE)
        self.advance(10)
        accepted = self.registry.accept_declaration(
            TENANT_A, DECLARATION_ID_ONE)
        self.advance(10)
        closed = self.registry.close_declaration(
            TENANT_A, DECLARATION_ID_ONE)
        events_before = self.events()
        self.registry.close()
        self.registry.close()
        for call in (
                lambda: self.registry.get_declaration(
                    TENANT_A, DECLARATION_ID_ONE),
                lambda: self.registry.list_declarations(TENANT_A),
                lambda: self.registry.list_events(TENANT_A),
                lambda: self.create(),
                lambda: self.registry.declare_declaration(
                    TENANT_A, DECLARATION_ID_ONE)):
            with self.assertRaises(DangerousGoodsStorageError) as caught:
                call()
            self.assertEqual(
                str(caught.exception),
                'Dangerous goods registry storage unavailable')

        reopened = PilotDangerousGoodsRegistry(
            self.path, now=lambda: self.clock[0])
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.get_declaration(
            TENANT_A, DECLARATION_ID_ONE), closed)
        self.assertEqual(reopened.list_events(TENANT_A), events_before)
        with sqlite3.connect(self.path) as db:
            tables = [row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name")]
            self.assertEqual(tables, [DECLARATIONS_TABLE, EVENTS_TABLE])
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute('DELETE FROM ' + DECLARATIONS_TABLE)
            db.rollback()
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    'UPDATE ' + DECLARATIONS_TABLE +
                    " SET un_number='UN1111' WHERE declaration_id=?",
                    (DECLARATION_ID_ONE,))
            db.rollback()
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    'UPDATE ' + DECLARATIONS_TABLE +
                    " SET status='draft' WHERE declaration_id=?",
                    (DECLARATION_ID_ONE,))
            db.rollback()
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    'UPDATE ' + DECLARATIONS_TABLE +
                    " SET revision=revision+2 WHERE declaration_id=?",
                    (DECLARATION_ID_ONE,))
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
                'SELECT COUNT(*) FROM ' + DECLARATIONS_TABLE).fetchone()[0],
                1)
            self.assertEqual(db.execute(
                'SELECT COUNT(*) FROM ' + EVENTS_TABLE).fetchone()[0], 4)
        self.assertEqual(reopened.get_declaration(
            TENANT_A, DECLARATION_ID_ONE), closed)
        self.assertEqual(created['status'], 'draft')
        self.assertEqual(declared['status'], 'declared')
        self.assertEqual(accepted['status'], 'accepted')

        with PilotDangerousGoodsRegistry(
                ':memory:', now=lambda: T0) as memory:
            record = memory.create_declaration(
                TENANT_A, consignment_label='consignment-mem-01',
                un_number='UN5555', un_class='9', packing_group='III',
                quantity='2', unit='kg',
                packaging_label='packaging-mem-01',
                declaration_id=DECLARATION_ID_ONE)
            self.assertEqual(record['declaration_id'], DECLARATION_ID_ONE)
        with self.assertRaises(DangerousGoodsStorageError):
            memory.list_declarations(TENANT_A)
        other_memory = PilotDangerousGoodsRegistry(':memory:')
        self.addCleanup(other_memory.close)
        self.assertIsNone(other_memory.get_declaration(
            TENANT_A, DECLARATION_ID_ONE))

        capped = PilotDangerousGoodsRegistry(
            ':memory:', now=lambda: T0, max_declarations_per_tenant=2)
        self.addCleanup(capped.close)
        for index in range(2):
            capped.create_declaration(
                TENANT_A, consignment_label=f'consignment-cap-{index}',
                un_number='UN8888', un_class='9', packing_group='II',
                quantity='1', unit='kg',
                packaging_label=f'packaging-cap-{index}')
        with self.assertRaises(DangerousGoodsLimitError) as caught:
            capped.create_declaration(
                TENANT_A, consignment_label='consignment-cap-3',
                un_number='UN8888', un_class='9', packing_group='II',
                quantity='1', unit='kg', packaging_label='packaging-cap-3')
        self.assertEqual(
            str(caught.exception),
            'Dangerous goods declaration limit reached')
        self.assertEqual(capped.list_declarations(TENANT_A)['count'], 2)
        self.assertEqual(capped.list_events(TENANT_A)['count'], 2)
        self.assertEqual(capped.list_declarations(TENANT_B)['count'], 0)

        bad_clock = PilotDangerousGoodsRegistry(
            ':memory:', now=lambda: 'not-a-clock')
        self.addCleanup(bad_clock.close)
        with self.assertRaises(DangerousGoodsValidationError) as caught:
            bad_clock.create_declaration(
                TENANT_A, consignment_label='consignment-clock-01',
                un_number='UN9999', un_class='9', packing_group='II',
                quantity='1', unit='kg',
                packaging_label='packaging-clock-01')
        self.assertEqual(
            str(caught.exception),
            'Dangerous goods registry clock is invalid')
        self.assertEqual(bad_clock.list_declarations(TENANT_A)['items'], [])
        bad_generator = PilotDangerousGoodsRegistry(
            ':memory:', now=lambda: T0,
            id_generator=lambda prefix: 'bad')
        self.addCleanup(bad_generator.close)
        with self.assertRaises(DangerousGoodsValidationError) as caught:
            bad_generator.create_declaration(
                TENANT_A, consignment_label='consignment-gen-01',
                un_number='UN9999', un_class='9', packing_group='II',
                quantity='1', unit='kg',
                packaging_label='packaging-gen-01')
        self.assertEqual(
            str(caught.exception),
            'Dangerous goods declaration id generator is invalid')
        fixed_id = 'dgd_' + 'a' * 24
        collision = PilotDangerousGoodsRegistry(
            ':memory:', now=lambda: T0,
            id_generator=lambda prefix: fixed_id)
        self.addCleanup(collision.close)
        first = collision.create_declaration(
            TENANT_A, consignment_label='consignment-col-01',
            un_number='UN9999', un_class='9', packing_group='II',
            quantity='1', unit='kg', packaging_label='packaging-col-01')
        self.assertEqual(first['declaration_id'], fixed_id)
        with self.assertRaises(DangerousGoodsStorageError) as caught:
            collision.create_declaration(
                TENANT_A, consignment_label='consignment-col-02',
                un_number='UN9999', un_class='9', packing_group='II',
                quantity='1', unit='kg',
                packaging_label='packaging-col-02')
        self.assertEqual(
            str(caught.exception),
            'Could not allocate dangerous goods declaration id')
        self.assertEqual(collision.list_declarations(TENANT_A)['count'], 1)
        self.assertEqual(collision.list_events(TENANT_A)['count'], 1)

        for settings in (
                {'max_declarations_per_tenant': 0},
                {'max_declarations_per_tenant': True},
                {'max_declarations_per_tenant':
                 HARD_MAX_DECLARATIONS_PER_TENANT + 1}):
            with self.assertRaises(DangerousGoodsValidationError):
                PilotDangerousGoodsRegistry(':memory:', **settings)
        with self.assertRaises(DangerousGoodsValidationError):
            PilotDangerousGoodsRegistry(None)
        with self.assertRaises(DangerousGoodsValidationError):
            PilotDangerousGoodsRegistry(':memory:', now='not-callable')
        with self.assertRaises(DangerousGoodsValidationError):
            PilotDangerousGoodsRegistry(':memory:', id_generator='no')
        symlink = self.root / 'symlink.sqlite3'
        symlink.symlink_to(self.path)
        with self.assertRaises(DangerousGoodsStorageError) as caught:
            PilotDangerousGoodsRegistry(symlink)
        self.assertEqual(
            str(caught.exception),
            'Dangerous goods registry storage unavailable')
        self.assertNotIn(str(self.root), str(caught.exception))


class DangerousGoodsSafetyTests(DangerousGoodsBase):
    def test_timezone_quantity_forms_and_strict_json(self):
        plus10 = timezone(timedelta(hours=10))
        start = datetime(2027, 1, 16, 6, 30, 15, 123456, tzinfo=plus10)
        record = self.registry.create_declaration(
            TENANT_A,
            consignment_label='  Consignment-NFKC-01  ',
            un_number='1234', un_class='2.1', packing_group='iii',
            quantity='1.230000', unit='mL',
            packaging_label='  Packaging-NFKC-01  ',
            actor='actor-01', at=start)
        self.assertEqual(record['un_number'], 'UN1234')
        self.assertEqual(record['packing_group'], 'III')
        self.assertEqual(record['quantity'], '1.23')
        self.assertEqual(record['consignment_label'], 'Consignment-NFKC-01')
        self.assertEqual(record['packaging_label'], 'Packaging-NFKC-01')
        self.assertEqual(record['created_at'],
                         '2027-01-15T20:30:15.123456+00:00')
        self.assertEqual(record['updated_at'],
                         '2027-01-15T20:30:15.123456+00:00')
        self.assertEqual(record['status_changed_at'],
                         '2027-01-15T20:30:15.123456+00:00')
        self.assertEqual(set(record), DECLARATION_KEYS)
        self.assertIsInstance(
            json.dumps(record, sort_keys=True, allow_nan=False), str)
        events = self.events()
        self.assertEqual(events['items'][0]['at'],
                         '2027-01-15T20:30:15.123456+00:00')
        self.assertEqual(
            json.dumps(events, sort_keys=True, allow_nan=False),
            json.dumps(events, sort_keys=True, allow_nan=False))

        self.advance(5)
        declared = self.registry.declare_declaration(
            TENANT_A, record['declaration_id'],
            at='2027-01-16T06:30:20.123456+10:00')
        self.assertEqual(declared['declared_at'],
                         '2027-01-15T20:30:20.123456+00:00')
        self.assertEqual(declared['created_at'],
                         '2027-01-15T20:30:15.123456+00:00')
        for index, (value, expected) in enumerate((
                (Decimal('5.000'), '5'),
                (7, '7'),
                (2.5, '2.5'),
                ('0.000001', '0.000001'),
                ('1000000000', '1000000000'))):
            item = self.create(
                consignment_label=f'consignment-qty-synth-{index}',
                packaging_label=f'packaging-qty-synth-{index}',
                quantity=value)
            self.assertEqual(item['quantity'], expected)
        with self.assertRaises(DangerousGoodsValidationError):
            self.create(quantity='0.0000001')
        with self.assertRaises(DangerousGoodsValidationError):
            self.create(quantity='1000000000.000001')
        with self.assertRaises(DangerousGoodsValidationError):
            self.create(quantity='1.1234567')
        with self.assertRaises(DangerousGoodsValidationError):
            self.create(quantity='1e3')

    def test_determinism_no_external_calls_logging_secrets_or_pii(self):
        def build():
            clock = [T0]
            sequence = [0]

            def next_id(prefix):
                sequence[0] += 1
                return prefix + '%024x' % sequence[0]

            registry = PilotDangerousGoodsRegistry(
                ':memory:', now=lambda: clock[0], id_generator=next_id)
            created = registry.create_declaration(
                TENANT_A, consignment_label='consignment-det-01',
                un_number='UN7777', un_class='9', packing_group='II',
                quantity='3.5', unit='kg',
                packaging_label='packaging-det-01', actor='det-actor')
            clock[0] += 60
            declared = registry.declare_declaration(
                TENANT_A, created['declaration_id'], actor='det-actor')
            clock[0] += 60
            accepted = registry.accept_declaration(
                TENANT_A, created['declaration_id'], actor='det-actor')
            clock[0] += 60
            closed = registry.close_declaration(
                TENANT_A, created['declaration_id'], actor='det-actor')
            return (created, declared, accepted, closed,
                    registry.list_events(TENANT_A),
                    registry.get_declaration(
                        TENANT_A, created['declaration_id']))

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
            self.registry.declare_declaration(
                TENANT_A, stored['declaration_id'])
            self.registry.accept_declaration(
                TENANT_A, stored['declaration_id'])
            self.registry.get_declaration(TENANT_A, stored['declaration_id'])
            self.registry.list_declarations(TENANT_A)
            self.events(TENANT_A)
        self.assertEqual(left, right)
        self.assertEqual(out.getvalue(), '')
        self.assertEqual(err.getvalue(), '')
        self.assertFalse(marker.exists())
        self.assertEqual(left[0]['status'], 'draft')
        self.assertEqual(left[1]['status'], 'declared')
        self.assertEqual(left[2]['status'], 'accepted')
        self.assertEqual(left[3]['status'], 'closed')
        self.assertEqual(left[4]['count'], 4)
        self.assertEqual(left[5], left[3])

        secret = 'password=' + SECRET_SENTINEL
        for call in (
                lambda: self.create(consignment_label=secret),
                lambda: self.create(packaging_label=secret),
                lambda: self.create(un_number=secret),
                lambda: self.create(un_class=secret),
                lambda: self.create(packing_group=secret),
                lambda: self.create(unit=secret),
                lambda: self.create(tenant=secret),
                lambda: self.create(consignment_label=PII_EMAIL),
                lambda: self.create(packaging_label=PII_PHONE),
                lambda: self.create(actor=PII_EMAIL),
                lambda: self.create(consignment_label='x\x00'),
                lambda: self.create(customer_email='x@y.test')):
            with self.assertRaises(DangerousGoodsError) as caught:
                call()
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
            self.assertNotIn(PII_EMAIL, str(caught.exception))
            self.assertNotIn(PII_PHONE, str(caught.exception))
            self.assertNotIn(str(self.root), str(caught.exception))
        tables, dump = self.db_dump()
        self.assertEqual(tables, [DECLARATIONS_TABLE, EVENTS_TABLE])
        self.assertNotIn(SECRET_SENTINEL, dump)
        self.assertNotIn(SECRET_SENTINEL.lower(), dump.lower())
        self.assertNotIn(PII_EMAIL, dump)
        self.assertNotIn(PII_PHONE, dump)
        self.assertIsInstance(
            json.dumps(left[3], sort_keys=True, allow_nan=False), str)
        self.assertFalse(left[3]['regulatory_advice_provided'])
        self.assertFalse(left[3]['classification_invented'])
        self.assertFalse(left[3]['regulatory_validation_performed'])
        self.assertEqual(left[3]['external_calls'], 0)


if __name__ == '__main__':
    unittest.main()
