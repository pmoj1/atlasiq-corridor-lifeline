"""A416 deterministic synthetic tests for the pilot PPE issue registry.

Disposable temp SQLite files under the SSD TMPDIR, injected deterministic
clock/id generator and synthetic tenant/PPE/holder/site/size labels, integer
quantities and aware timestamps only. No real people, personal data, medical
or fit-test data, certificates, customers, prices, secrets, provider/network/
email/deployment calls or external sources are used.
"""
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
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

from corridor_lifeline.pilot_ppe_issues import (
    DEFAULT_LIST_LIMIT,
    DEFAULT_MAX_ISSUES_PER_TENANT,
    EVENTS_TABLE,
    EVENT_ACTIONS,
    HARD_MAX_ISSUES_PER_TENANT,
    ISSUES_TABLE,
    ISSUE_ID_BYTES,
    ISSUE_ID_PATTERN,
    ISSUE_ID_PREFIX,
    ISSUE_SOURCE,
    LEGAL_TRANSITIONS,
    MAX_ACTOR_CHARS,
    MAX_LABEL_CHARS,
    MAX_LIST_LIMIT,
    MAX_LIST_OFFSET,
    MAX_QUANTITY,
    MAX_SIZE_LABEL_CHARS,
    MAX_TENANT_ID_LENGTH,
    MIN_QUANTITY,
    PPE_ISSUE_STATUSES,
    PilotPPEIssueRegistry,
    REDACTED,
    PPEIssueConflictError,
    PPEIssueError,
    PPEIssueLimitError,
    PPEIssueNotFoundError,
    PPEIssuePIIError,
    PPEIssueRegistry,
    PPEIssueSecretError,
    PPEIssueStateError,
    PPEIssueStorageError,
    PPEIssueStore,
    PPEIssueValidationError,
    PilotPPEIssueStore,
)

T0 = 1_800_000_000.0
TENANT_A = 'ten_a416_alpha'
TENANT_B = 'ten_a416_bravo'
TENANT_C = 'ten_a416_charlie'
ISSUE_ID_ONE = 'ppe_' + '0' * 23 + '1'
ISSUE_ID_TWO = 'ppe_' + '0' * 23 + '2'
SECRET_SENTINEL = 'SYNTHETIC-A416-SECRET-3e8d'
PII_EMAIL = 'synthetic.person@example.test'
PII_PHONE = '+61 400 000 000'
ISSUE_RE = re.compile(ISSUE_ID_PATTERN)
ISSUE_KEYS = {
    'issue_id', 'tenant_id', 'ppe_label', 'holder_label', 'site_label',
    'size_label', 'quantity', 'status', 'is_issued', 'is_returned',
    'is_damaged', 'is_retired', 'revision', 'issued_at', 'issued_by',
    'created_at', 'created_by', 'updated_at', 'updated_by',
    'status_changed_at', 'status_changed_by', 'returned_at', 'damaged_at',
    'retired_at', 'record_source', 'caller_supplied_only',
    'real_ppe_certification_verified', 'fit_test_or_medical_claim',
    'compliance_or_regulatory_claim', 'external_calls',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'issue_id', 'action', 'actor', 'at', 'detail',
}
CREATED_DETAIL_KEYS = {
    'ppe_label', 'holder_label', 'site_label', 'size_label', 'quantity',
    'issued_at', 'status', 'revision',
}


def iso_from_epoch(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat(
        timespec='microseconds')


class PPEIssueBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / 'vault' / 'ppe_issues.sqlite3'
        self.clock = [T0]
        self._sequence = 0

        def next_id(prefix):
            self._sequence += 1
            return prefix + '%024x' % self._sequence

        self.registry = PilotPPEIssueRegistry(
            self.path, now=lambda: self.clock[0], id_generator=next_id)
        self.addCleanup(self.registry.close)

    def advance(self, seconds):
        self.clock[0] += seconds

    def create(self, *, tenant=TENANT_A, ppe_label='ppe-harness-synth-01',
               holder_label='holder-synth-01', site_label='site-synth-north',
               size_label='size-synth-m', quantity=2, issued_at=None,
               actor='tenant-admin-actor', issue_id=None, at=None, **kwargs):
        params = {
            'ppe_label': ppe_label,
            'holder_label': holder_label,
            'site_label': site_label,
            'size_label': size_label,
            'quantity': quantity,
            'issued_at': issued_at,
            'actor': actor,
            'issue_id': issue_id,
            'at': at,
        }
        params.update(kwargs)
        return self.registry.create_issue(tenant, **params)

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


class PPEIssueCreationTests(PPEIssueBase):
    def test_create_issue_fields_defaults_events_aliases_and_constants(self):
        created = self.registry.create_issue(
            TENANT_A,
            ppe_label='  PPE-Harness-Synth-01  ',
            holder_label='  Holder-Synth-01  ',
            site_label='  Site-Synth-North  ',
            size_label='  Size-Synth-M  ',
            quantity=2, actor='admin-actor-01')
        self.assertEqual(set(created), ISSUE_KEYS)
        self.assertRegex(created['issue_id'], ISSUE_RE)
        self.assertEqual(created['issue_id'], ISSUE_ID_ONE)
        self.assertEqual(created['tenant_id'], TENANT_A)
        self.assertEqual(created['ppe_label'], 'PPE-Harness-Synth-01')
        self.assertEqual(created['holder_label'], 'Holder-Synth-01')
        self.assertEqual(created['site_label'], 'Site-Synth-North')
        self.assertEqual(created['size_label'], 'Size-Synth-M')
        self.assertEqual(created['quantity'], 2)
        self.assertEqual(created['status'], 'issued')
        self.assertTrue(created['is_issued'])
        self.assertFalse(created['is_returned'])
        self.assertFalse(created['is_damaged'])
        self.assertFalse(created['is_retired'])
        self.assertEqual(created['revision'], 1)
        self.assertEqual(created['issued_at'], iso_from_epoch(T0))
        self.assertEqual(created['issued_by'], 'admin-actor-01')
        self.assertEqual(created['created_at'], iso_from_epoch(T0))
        self.assertEqual(created['created_by'], 'admin-actor-01')
        self.assertEqual(created['updated_at'], iso_from_epoch(T0))
        self.assertEqual(created['updated_by'], 'admin-actor-01')
        self.assertEqual(created['status_changed_at'], iso_from_epoch(T0))
        self.assertEqual(created['status_changed_by'], 'admin-actor-01')
        for key in ('returned_at', 'damaged_at', 'retired_at'):
            self.assertIsNone(created[key])
        self.assertEqual(created['record_source'], ISSUE_SOURCE)
        self.assertTrue(created['caller_supplied_only'])
        self.assertFalse(created['real_ppe_certification_verified'])
        self.assertFalse(created['fit_test_or_medical_claim'])
        self.assertFalse(created['compliance_or_regulatory_claim'])
        self.assertEqual(created['external_calls'], 0)
        self.assertEqual(self.registry.get_issue(
            TENANT_A, ISSUE_ID_ONE), created)
        self.assertEqual(self.registry.list_issues(TENANT_A),
                         {'items': [created], 'count': 1})
        self.assertIsNone(self.registry.get_issue(
            TENANT_A, 'ppe_' + 'f' * 24))
        events = self.events()
        self.assertEqual(events['count'], 1)
        event = events['items'][0]
        self.assertEqual(set(event), EVENT_KEYS)
        self.assertEqual(event['event_id'], 1)
        self.assertEqual(event['tenant_id'], TENANT_A)
        self.assertEqual(event['issue_id'], ISSUE_ID_ONE)
        self.assertEqual(event['action'], 'created')
        self.assertEqual(event['actor'], 'admin-actor-01')
        self.assertEqual(event['at'], iso_from_epoch(T0))
        self.assertEqual(set(event['detail']), CREATED_DETAIL_KEYS)
        self.assertEqual(event['detail'], {
            'ppe_label': 'PPE-Harness-Synth-01',
            'holder_label': 'Holder-Synth-01',
            'site_label': 'Site-Synth-North',
            'size_label': 'Size-Synth-M',
            'quantity': 2,
            'issued_at': iso_from_epoch(T0),
            'status': 'issued',
            'revision': 1,
        })
        for forbidden in ('price', 'currency', 'cost', 'customer', 'email',
                          'phone', 'address', 'password', 'token', 'cookie',
                          'licence', 'certificate', 'deleted_at'):
            self.assertNotIn(forbidden, json.dumps(created).lower())
        self.assertEqual({path.name for path in self.path.parent.iterdir()},
                         {'ppe_issues.sqlite3'})

        self.advance(30)
        defaults = self.create(
            ppe_label='ppe-gloves-synth-02', holder_label='holder-synth-02',
            site_label='site-synth-south', size_label=None, quantity=1,
            actor=None)
        self.assertEqual(defaults['issue_id'], ISSUE_ID_TWO)
        self.assertIsNone(defaults['size_label'])
        self.assertEqual(defaults['quantity'], 1)
        self.assertEqual(defaults['created_by'], 'system')
        self.assertEqual(defaults['created_at'], iso_from_epoch(T0 + 30))
        self.assertEqual(self.events()['count'], 2)
        explicit = self.create(
            ppe_label='ppe-glasses-synth-03', holder_label='holder-synth-03',
            site_label='site-synth-east', size_label='one-size',
            quantity=MAX_QUANTITY, issue_id='ppe_' + '0' * 23 + '9')
        self.assertEqual(explicit['issue_id'], 'ppe_' + '0' * 23 + '9')
        self.assertEqual(explicit['quantity'], MAX_QUANTITY)
        self.assertEqual(PPE_ISSUE_STATUSES,
                         ('issued', 'returned', 'damaged', 'retired'))
        self.assertEqual(LEGAL_TRANSITIONS, {
            'issued': ('returned', 'damaged', 'retired'),
            'damaged': ('retired',),
            'returned': (),
            'retired': (),
        })
        self.assertEqual(EVENT_ACTIONS, ('created', 'status_changed'))
        self.assertEqual(ISSUE_ID_PREFIX, 'ppe_')
        self.assertEqual(ISSUE_ID_BYTES, 12)
        self.assertEqual(ISSUE_SOURCE, 'caller_supplied_synthetic')
        self.assertEqual(MIN_QUANTITY, 1)
        self.assertEqual(MAX_QUANTITY, 1000)
        self.assertEqual(DEFAULT_MAX_ISSUES_PER_TENANT, 5000)
        self.assertEqual(HARD_MAX_ISSUES_PER_TENANT, 20000)
        self.assertEqual(DEFAULT_LIST_LIMIT, 200)
        self.assertEqual(MAX_LIST_LIMIT, 500)
        self.assertEqual(MAX_LIST_OFFSET, 100000)
        self.assertEqual(REDACTED, '[REDACTED]')
        self.assertIs(PPEIssueRegistry, PilotPPEIssueRegistry)
        self.assertIs(PilotPPEIssueStore, PilotPPEIssueRegistry)
        self.assertIs(PPEIssueStore, PilotPPEIssueRegistry)
        self.assertTrue(issubclass(PPEIssueSecretError,
                                   PPEIssueValidationError))
        self.assertTrue(issubclass(PPEIssuePIIError,
                                   PPEIssueValidationError))
        self.assertEqual(PPEIssueNotFoundError.status, 404)
        self.assertEqual(PPEIssueStorageError.status, 503)

    def test_explicit_duplicate_and_same_id_other_tenant(self):
        created = self.create(issue_id=ISSUE_ID_ONE)
        events_before = self.events()['count']
        with self.assertRaises(PPEIssueConflictError) as caught:
            self.create(issue_id=ISSUE_ID_ONE,
                        ppe_label='duplicate-' + SECRET_SENTINEL)
        self.assertEqual(
            str(caught.exception), 'PPE issue record already exists')
        self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.events()['count'], events_before)
        other = self.create(
            tenant=TENANT_B, issue_id=ISSUE_ID_ONE,
            ppe_label='ppe-harness-synth-01', holder_label='holder-synth-01',
            site_label='site-synth-north', size_label='size-synth-m',
            quantity=2)
        self.assertEqual(other['issue_id'], ISSUE_ID_ONE)
        self.assertEqual(other['tenant_id'], TENANT_B)
        self.assertEqual(self.registry.list_issues(TENANT_A)['count'], 1)
        self.assertEqual(self.registry.list_issues(TENANT_B)['count'], 1)
        self.assertEqual(self.events(TENANT_A)['count'], 1)
        self.assertEqual(self.events(TENANT_B)['count'], 1)
        self.assertEqual(created['status'], 'issued')

    def test_validation_secret_pii_free_no_mutation_and_extra_fields(self):
        baseline = self.create()
        dump_before = self.db_dump()
        events_before = self.events()['count']
        bad_calls = [
            {'tenant': None}, {'tenant': ''}, {'tenant': ' bad'},
            {'tenant': 'ten ant'},
            {'tenant': 'x' * (MAX_TENANT_ID_LENGTH + 1)},
            {'tenant': 'token:abc'}, {'tenant': PII_EMAIL},
            {'ppe_label': None}, {'ppe_label': ''}, {'ppe_label': '   '},
            {'ppe_label': 42},
            {'ppe_label': 'x' * (MAX_LABEL_CHARS + 1)},
            {'ppe_label': 'bad\x00control'},
            {'ppe_label': 'bad\x1fcontrol'},
            {'ppe_label': 'bad\x7fcontrol'},
            {'ppe_label': 'password=' + SECRET_SENTINEL},
            {'ppe_label': 'Bearer ' + SECRET_SENTINEL},
            {'ppe_label': 'sk-' + 'A' * 24},
            {'ppe_label': PII_EMAIL}, {'ppe_label': PII_PHONE},
            {'holder_label': None}, {'holder_label': ''},
            {'holder_label': '   '}, {'holder_label': 7},
            {'holder_label': 'x' * (MAX_LABEL_CHARS + 1)},
            {'holder_label': 'bad\ncontrol'},
            {'holder_label': 'secret=' + SECRET_SENTINEL},
            {'holder_label': PII_EMAIL}, {'holder_label': PII_PHONE},
            {'site_label': None}, {'site_label': ''}, {'site_label': '   '},
            {'site_label': 7},
            {'site_label': 'x' * (MAX_LABEL_CHARS + 1)},
            {'site_label': 'bad\x00control'},
            {'site_label': 'token=' + SECRET_SENTINEL},
            {'site_label': PII_EMAIL}, {'site_label': PII_PHONE},
            {'size_label': 7}, {'size_label': ''}, {'size_label': '   '},
            {'size_label': 'x' * (MAX_SIZE_LABEL_CHARS + 1)},
            {'size_label': 'bad\x00control'},
            {'size_label': 'password=' + SECRET_SENTINEL},
            {'size_label': PII_PHONE},
            {'quantity': None}, {'quantity': True}, {'quantity': 0},
            {'quantity': -1}, {'quantity': MAX_QUANTITY + 1},
            {'quantity': 1.0}, {'quantity': '2'}, {'quantity': []},
            {'actor': 7}, {'actor': ''}, {'actor': '   '},
            {'actor': 'bad\x00actor'},
            {'actor': 'x' * (MAX_ACTOR_CHARS + 1)},
            {'actor': 'password=' + SECRET_SENTINEL},
            {'actor': PII_EMAIL}, {'actor': PII_PHONE},
            {'issued_at': '2027-01-15T08:00:00'},
            {'issued_at': 'not-a-time'}, {'issued_at': True},
            {'issued_at': T0 + 1},
            {'issue_id': 'bad-id'}, {'issue_id': 'ppe_xyz'},
            {'at': '2027-01-15T08:00:00'},
            {'at': 'not-a-time'}, {'at': True},
        ]
        for call in bad_calls:
            params = dict(call)
            tenant = params.pop('tenant', TENANT_A)
            with self.subTest(call=call):
                if tenant != TENANT_A:
                    with self.assertRaises(PPEIssueValidationError) as caught:
                        self.create(tenant=tenant)
                else:
                    with self.assertRaises(PPEIssueValidationError) as caught:
                        self.create(**params)
                message = str(caught.exception)
                self.assertNotIn(SECRET_SENTINEL, message)
                self.assertNotIn(PII_EMAIL, message)
                self.assertNotIn(PII_PHONE, message)
                self.assertNotIn(TENANT_A, message)
                self.assertNotIn(str(self.root), message)
        self.assertEqual(self.db_dump(), dump_before)
        self.assertEqual(self.events()['count'], events_before)
        self.assertEqual(self.registry.get_issue(
            TENANT_A, baseline['issue_id']), baseline)
        for extra in (
                {'medical_clearance': 'synthetic'},
                {'fit_test_label': 'synthetic'},
                {'certificate_number': 'SYNTH-CERT-01'},
                {'customer_label': 'synthetic-customer'},
                {'contact_email': 'x@y.test'},
                {'price_total': 1000},
                {'note': 'synthetic free-text'}):
            with self.subTest(extra=extra):
                with self.assertRaises(PPEIssueValidationError) as caught:
                    self.create(**extra)
                self.assertEqual(
                    str(caught.exception),
                    'Unsupported fields are not accepted')
        self.assertEqual(self.db_dump(), dump_before)
        self.assertNotIn(SECRET_SENTINEL, self.db_dump()[1])


class PPEIssueLifecycleTests(PPEIssueBase):
    def test_return_and_damage_lifecycle_timestamps_events_and_state_errors(self):
        created = self.create(issue_id=ISSUE_ID_ONE)
        with self.assertRaises(PPEIssueValidationError):
            self.registry.update_status(TENANT_A, ISSUE_ID_ONE, 'active')
        for target in ('issued',):
            with self.assertRaises(PPEIssueStateError) as caught:
                self.registry.update_status(TENANT_A, ISSUE_ID_ONE, target)
            self.assertEqual(
                str(caught.exception),
                'Invalid PPE issue status transition from '
                f'{created["status"]} to {target}')
            self.assertEqual(self.registry.get_issue(
                TENANT_A, ISSUE_ID_ONE), created)
            self.assertEqual(self.events()['count'], 1)
        with self.assertRaises(PPEIssueStateError) as caught:
            self.registry.mark_returned(TENANT_A, ISSUE_ID_ONE, at=T0 - 1)
        self.assertEqual(
            str(caught.exception),
            'Status change time cannot precede the previous status timestamp')
        self.advance(10)
        returned = self.registry.return_ppe(
            TENANT_A, ISSUE_ID_ONE, actor='return-actor')
        self.assertEqual(returned['status'], 'returned')
        self.assertTrue(returned['is_returned'])
        self.assertFalse(returned['is_issued'])
        self.assertEqual(returned['revision'], 2)
        self.assertEqual(returned['updated_by'], 'return-actor')
        self.assertEqual(returned['updated_at'], iso_from_epoch(T0 + 10))
        self.assertEqual(returned['status_changed_at'],
                         iso_from_epoch(T0 + 10))
        self.assertEqual(returned['returned_at'], iso_from_epoch(T0 + 10))
        self.assertIsNone(returned['damaged_at'])
        self.assertIsNone(returned['retired_at'])
        events = self.events()
        self.assertEqual(events['count'], 2)
        self.assertEqual(events['items'][1], {
            'event_id': 2,
            'tenant_id': TENANT_A,
            'issue_id': ISSUE_ID_ONE,
            'action': 'status_changed',
            'actor': 'return-actor',
            'at': iso_from_epoch(T0 + 10),
            'detail': {
                'from_status': 'issued',
                'to_status': 'returned',
                'revision': 2,
            },
        })
        for target in ('issued', 'returned', 'damaged', 'retired'):
            with self.assertRaises(PPEIssueStateError) as caught:
                self.registry.update_status(TENANT_A, ISSUE_ID_ONE, target)
            self.assertEqual(
                str(caught.exception),
                'Invalid PPE issue status transition from '
                f'returned to {target}')
        self.assertEqual(self.events()['count'], 2)

        damaged_record = self.create(
            ppe_label='ppe-respirator-synth-02',
            holder_label='holder-synth-02', site_label='site-synth-south',
            size_label=None, quantity=1, actor='damage-issuer',
            issue_id='ppe_' + '0' * 23 + 'd')
        self.advance(10)
        damaged = self.registry.report_damage(
            TENANT_A, damaged_record['issue_id'], actor='damage-actor')
        self.assertEqual(damaged['status'], 'damaged')
        self.assertTrue(damaged['is_damaged'])
        self.assertEqual(damaged['revision'], 2)
        self.assertEqual(damaged['damaged_at'], iso_from_epoch(T0 + 20))
        self.assertIsNone(damaged['returned_at'])
        self.assertIsNone(damaged['retired_at'])
        with self.assertRaises(PPEIssueStateError) as caught:
            self.registry.mark_returned(TENANT_A, damaged_record['issue_id'])
        self.assertEqual(
            str(caught.exception),
            'Invalid PPE issue status transition from damaged to returned')
        self.advance(10)
        retired = self.registry.retire_ppe(
            TENANT_A, damaged_record['issue_id'], actor='retire-actor')
        self.assertEqual(retired['status'], 'retired')
        self.assertTrue(retired['is_retired'])
        self.assertEqual(retired['revision'], 3)
        self.assertEqual(retired['damaged_at'], iso_from_epoch(T0 + 20))
        self.assertEqual(retired['retired_at'], iso_from_epoch(T0 + 30))
        self.assertIsNone(retired['returned_at'])
        with self.assertRaises(PPEIssueStateError) as caught:
            self.registry.mark_retired(TENANT_A, damaged_record['issue_id'])
        self.assertEqual(
            str(caught.exception),
            'Invalid PPE issue status transition from retired to retired')

        direct = self.create(
            ppe_label='ppe-boots-synth-03', holder_label='holder-synth-03',
            site_label='site-synth-east', quantity=1,
            issue_id='ppe_' + '0' * 23 + 'e')
        retired_direct = self.registry.mark_retired(
            TENANT_A, direct['issue_id'], actor='retire-direct')
        self.assertEqual(retired_direct['status'], 'retired')
        self.assertEqual(retired_direct['retired_at'],
                         retired_direct['status_changed_at'])
        self.assertIsNone(retired_direct['returned_at'])
        self.assertIsNone(retired_direct['damaged_at'])
        with self.assertRaises(PPEIssueValidationError) as caught:
            self.registry.update_status(
                TENANT_A, direct['issue_id'], 'retired',
                reason='synthetic extra')
        self.assertEqual(
            str(caught.exception), 'Unsupported fields are not accepted')
        self.assertNotIn('synthetic extra', str(caught.exception))

        missing = 'ppe_' + 'e' * 24
        for tenant in (TENANT_B, TENANT_C):
            for method in (self.registry.mark_returned,
                           self.registry.mark_damaged,
                           self.registry.mark_retired):
                with self.assertRaises(PPEIssueNotFoundError) as caught:
                    method(tenant, missing)
                self.assertEqual(
                    str(caught.exception), 'PPE issue record not found')
            self.assertIsNone(self.registry.get_issue(tenant, ISSUE_ID_ONE))
        self.assertEqual(self.events(TENANT_A)['count'], 7)
        self.assertEqual(self.events(
            issue_id=damaged_record['issue_id'])['count'], 3)
        self.assertEqual(self.events(
            issue_id=direct['issue_id'])['count'], 2)


class PPEIssueListingSummaryTests(PPEIssueBase):
    def test_list_filters_ordering_pagination_events_and_validation(self):
        first = self.create(
            ppe_label='PPE-Helmet', holder_label='Holder-Alpha',
            site_label='Site-North', size_label='M', quantity=1,
            issue_id='ppe_' + '0' * 23 + 'a', at=T0)
        second = self.create(
            ppe_label='PPE-Gloves', holder_label='Holder-Bravo',
            site_label='Site-North', size_label='L', quantity=3,
            issue_id='ppe_' + '0' * 23 + 'b', at=T0)
        self.advance(10)
        third = self.create(
            ppe_label='PPE-Helmet', holder_label='Holder-Charlie',
            site_label='Site-South', size_label=None, quantity=2,
            issue_id='ppe_' + '0' * 23 + 'c', at=T0 + 20)
        other = self.create(
            tenant=TENANT_B, ppe_label='PPE-Helmet',
            holder_label='Holder-Alpha', site_label='Site-North',
            size_label='M', quantity=1,
            issue_id='ppe_' + '0' * 23 + 'd', at=T0)
        self.registry.mark_returned(TENANT_A, second['issue_id'])
        self.registry.mark_damaged(TENANT_A, first['issue_id'])
        listing = self.registry.list_issues(TENANT_A)
        self.assertEqual(listing['count'], 3)
        self.assertEqual([item['issue_id'] for item in listing['items']],
                         [third['issue_id'], first['issue_id'],
                          second['issue_id']])
        self.assertEqual(self.registry.list_issues(
            TENANT_A, status='damaged')['items'],
            [self.registry.get_issue(TENANT_A, first['issue_id'])])
        self.assertEqual([item['issue_id'] for item in
                          self.registry.list_issues(
                              TENANT_A, ppe_label=' ppe-helmet ')['items']],
                         [third['issue_id'], first['issue_id']])
        self.assertEqual([item['issue_id'] for item in
                          self.registry.list_issues(
                              TENANT_A, holder_label='holder-bravo')['items']],
                         [second['issue_id']])
        self.assertEqual([item['issue_id'] for item in
                          self.registry.list_issues(
                              TENANT_A, site_label='site-north')['items']],
                         [first['issue_id'], second['issue_id']])
        page = self.registry.list_issues(TENANT_A, limit=1, offset=1)
        self.assertEqual(page['count'], 1)
        self.assertEqual(page['items'][0]['issue_id'], first['issue_id'])
        self.assertEqual(self.registry.list_issues(
            TENANT_A, limit=2, offset=10), {'items': [], 'count': 0})
        self.assertEqual(self.registry.list_issues(TENANT_C),
                         {'items': [], 'count': 0})
        self.assertEqual(other['tenant_id'], TENANT_B)
        for bad in (
                {'limit': 0}, {'limit': MAX_LIST_LIMIT + 1},
                {'limit': True}, {'limit': '1'}, {'offset': -1},
                {'offset': MAX_LIST_OFFSET + 1}, {'offset': True},
                {'status': 'Issued'}, {'status': 'active'},
                {'ppe_label': 'bad\x00label'},
                {'ppe_label': 'token=' + SECRET_SENTINEL},
                {'ppe_label': PII_EMAIL}, {'holder_label': PII_PHONE},
                {'holder_label': ''}, {'site_label': '   '}):
            with self.subTest(bad=bad):
                with self.assertRaises(PPEIssueValidationError) as caught:
                    self.registry.list_issues(TENANT_A, **bad)
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
                self.assertNotIn(PII_EMAIL, str(caught.exception))
                self.assertNotIn(PII_PHONE, str(caught.exception))

        events = self.events()
        self.assertEqual(events['count'], 5)
        self.assertEqual([item['event_id'] for item in events['items']],
                         sorted(item['event_id'] for item in events['items']))
        self.assertEqual([item['action'] for item in events['items']],
                         ['created', 'created', 'created', 'status_changed',
                          'status_changed'])
        self.assertEqual(self.events(issue_id=second['issue_id'])['count'], 2)
        self.assertEqual(self.events(action='created')['count'], 3)
        self.assertEqual(self.events(
            action='status_changed')['items'][0]['issue_id'],
            second['issue_id'])
        self.assertEqual(self.events(limit=2, offset=1)['items'],
                         events['items'][1:3])
        self.assertEqual(self.events(limit=2, offset=99),
                         {'items': [], 'count': 0})
        self.assertEqual(self.events(TENANT_B)['count'], 1)
        self.assertEqual(self.events(TENANT_C), {'items': [], 'count': 0})
        self.assertEqual(self.registry.list_history(TENANT_A)['count'], 5)
        self.assertEqual(self.registry.list_audit(TENANT_A)['count'], 5)
        for bad in ({'issue_id': 'bad-id'}, {'action': 'deleted'},
                    {'limit': 0}, {'limit': 501}, {'offset': -1}):
            with self.assertRaises(PPEIssueValidationError):
                self.events(**bad)

    def test_summary_rollups_and_status_quantity_filters(self):
        a = self.create(
            ppe_label='PPE-Helmet', holder_label='H1', site_label='Site-North',
            size_label='M', quantity=2, issue_id='ppe_' + '0' * 23 + 'a')
        b = self.create(
            ppe_label='PPE-Gloves', holder_label='H2', site_label='Site-North',
            size_label='L', quantity=5, issue_id='ppe_' + '0' * 23 + 'b')
        c = self.create(
            ppe_label='PPE-Helmet', holder_label='H3', site_label='Site-South',
            size_label='L', quantity=1, issue_id='ppe_' + '0' * 23 + 'c')
        self.registry.mark_returned(TENANT_A, b['issue_id'])
        self.registry.mark_damaged(TENANT_A, a['issue_id'])
        summary = self.registry.summary(TENANT_A)
        self.assertEqual(summary['tenant_id'], TENANT_A)
        self.assertEqual(summary['total'], 3)
        self.assertEqual(summary['quantity_total'], 8)
        self.assertEqual(summary['status_counts'], {
            'issued': 1, 'returned': 1, 'damaged': 1, 'retired': 0})
        self.assertEqual(sorted(summary['by_site']),
                         ['Site-North', 'Site-South'])
        self.assertEqual(summary['by_site']['Site-North'], {
            'issue_count': 2,
            'quantity_total': 7,
            'status_counts': {
                'issued': 0, 'returned': 1, 'damaged': 1, 'retired': 0},
        })
        self.assertEqual(summary['by_site']['Site-South'], {
            'issue_count': 1,
            'quantity_total': 1,
            'status_counts': {
                'issued': 1, 'returned': 0, 'damaged': 0, 'retired': 0},
        })
        self.assertEqual(sorted(summary['by_ppe']),
                         ['PPE-Gloves', 'PPE-Helmet'])
        self.assertEqual(summary['by_ppe']['PPE-Helmet'], {
            'issue_count': 2,
            'quantity_total': 3,
            'status_counts': {
                'issued': 1, 'returned': 0, 'damaged': 1, 'retired': 0},
        })
        self.assertEqual(self.registry.summary(TENANT_B)['total'], 0)
        self.assertEqual(self.registry.summary(TENANT_B)['by_site'], {})
        self.assertEqual(self.registry.list_issues(
            TENANT_A, status='damaged')['count'], 1)
        self.assertEqual(a['status'], 'issued')
        self.assertEqual(b['status'], 'issued')
        self.assertEqual(c['status'], 'issued')


class PPEIssueIsolationStorageTests(PPEIssueBase):
    def test_tenant_isolation_same_ids_labels_quantities_and_history(self):
        record_a = self.create(
            issue_id=ISSUE_ID_ONE, ppe_label='PPE-Shared',
            holder_label='Holder-Shared', site_label='Site-Shared',
            size_label='M', quantity=4)
        record_b = self.create(
            tenant=TENANT_B, issue_id=ISSUE_ID_ONE, ppe_label='PPE-Shared',
            holder_label='Holder-Shared', site_label='Site-Shared',
            size_label='M', quantity=4, at=T0 + 1)
        self.assertEqual(record_a['tenant_id'], TENANT_A)
        self.assertEqual(record_b['tenant_id'], TENANT_B)
        self.assertEqual(record_a['issue_id'], record_b['issue_id'])
        events_a = self.events(TENANT_A)
        events_b = self.events(TENANT_B)
        self.assertEqual(events_a['count'], 1)
        self.assertEqual(events_b['count'], 1)
        self.assertNotEqual(events_a['items'][0]['event_id'],
                            events_b['items'][0]['event_id'])
        self.advance(10)
        self.registry.mark_returned(TENANT_A, ISSUE_ID_ONE)
        self.assertEqual(self.registry.get_issue(
            TENANT_A, ISSUE_ID_ONE)['status'], 'returned')
        still_b = self.registry.get_issue(TENANT_B, ISSUE_ID_ONE)
        self.assertEqual(still_b['status'], 'issued')
        self.assertIsNone(still_b['returned_at'])
        self.assertEqual(self.events(TENANT_A)['count'], 2)
        self.assertEqual(self.events(TENANT_B)['count'], 1)
        self.registry.mark_damaged(TENANT_B, ISSUE_ID_ONE)
        self.assertEqual(self.registry.get_issue(
            TENANT_B, ISSUE_ID_ONE)['status'], 'damaged')
        self.assertEqual(self.events(TENANT_B)['count'], 2)
        self.assertEqual(self.events(TENANT_A)['count'], 2)
        self.assertEqual(self.registry.list_issues(
            TENANT_A, ppe_label='ppe-shared')['count'], 1)
        self.assertEqual(self.registry.list_issues(
            TENANT_B, ppe_label='ppe-shared')['count'], 1)
        self.assertEqual(self.registry.summary(TENANT_A)['status_counts'], {
            'issued': 0, 'returned': 1, 'damaged': 0, 'retired': 0})
        self.assertEqual(self.registry.summary(TENANT_B)['status_counts'], {
            'issued': 0, 'returned': 0, 'damaged': 1, 'retired': 0})
        with self.assertRaises(PPEIssueNotFoundError):
            self.registry.mark_returned(TENANT_C, ISSUE_ID_ONE)
        self.assertIsNone(self.registry.get_issue(TENANT_C, ISSUE_ID_ONE))
        self.assertEqual(self.registry.list_issues(TENANT_C)['items'], [])
        self.assertEqual(self.registry.summary(TENANT_C)['total'], 0)
        self.assertEqual(self.events(TENANT_C)['items'], [])

    def test_persistence_permissions_triggers_close_memory_caps_errors(self):
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(
            self.path.parent.stat().st_mode), 0o700)
        created = self.create(issue_id=ISSUE_ID_ONE)
        self.advance(10)
        returned = self.registry.mark_returned(TENANT_A, ISSUE_ID_ONE)
        events_before = self.events()
        self.registry.close()
        self.registry.close()
        for call in (
                lambda: self.registry.get_issue(TENANT_A, ISSUE_ID_ONE),
                lambda: self.registry.list_issues(TENANT_A),
                lambda: self.registry.summary(TENANT_A),
                lambda: self.registry.list_events(TENANT_A),
                lambda: self.create(),
                lambda: self.registry.mark_returned(TENANT_A, ISSUE_ID_ONE)):
            with self.assertRaises(PPEIssueStorageError) as caught:
                call()
            self.assertEqual(
                str(caught.exception),
                'PPE issue registry storage unavailable')
        reopened = PilotPPEIssueRegistry(
            self.path, now=lambda: self.clock[0])
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.get_issue(TENANT_A, ISSUE_ID_ONE), returned)
        self.assertEqual(reopened.list_events(TENANT_A), events_before)
        with sqlite3.connect(self.path) as db:
            tables = [row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name")]
            self.assertEqual(tables, [EVENTS_TABLE, ISSUES_TABLE])
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute('DELETE FROM ' + ISSUES_TABLE)
            db.rollback()
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    'UPDATE ' + ISSUES_TABLE +
                    " SET ppe_label='tampered' WHERE issue_id=?",
                    (ISSUE_ID_ONE,))
            db.rollback()
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    'UPDATE ' + ISSUES_TABLE +
                    " SET quantity=99 WHERE issue_id=?", (ISSUE_ID_ONE,))
            db.rollback()
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    'UPDATE ' + ISSUES_TABLE +
                    " SET status='issued' WHERE issue_id=?", (ISSUE_ID_ONE,))
            db.rollback()
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    'UPDATE ' + ISSUES_TABLE +
                    ' SET revision=revision+2 WHERE issue_id=?', (ISSUE_ID_ONE,))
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
                'SELECT COUNT(*) FROM ' + ISSUES_TABLE).fetchone()[0], 1)
            self.assertEqual(db.execute(
                'SELECT COUNT(*) FROM ' + EVENTS_TABLE).fetchone()[0], 2)
        self.assertEqual(reopened.get_issue(TENANT_A, ISSUE_ID_ONE), returned)
        self.assertEqual(created['status'], 'issued')

        with PilotPPEIssueRegistry(':memory:', now=lambda: T0) as memory:
            record = memory.create_issue(
                TENANT_A, ppe_label='ppe-memory-01',
                holder_label='holder-memory-01',
                site_label='site-memory-01', size_label=None, quantity=1,
                issue_id=ISSUE_ID_ONE)
            self.assertEqual(record['issue_id'], ISSUE_ID_ONE)
        with self.assertRaises(PPEIssueStorageError):
            memory.list_issues(TENANT_A)
        other_memory = PilotPPEIssueRegistry(':memory:')
        self.addCleanup(other_memory.close)
        self.assertIsNone(other_memory.get_issue(TENANT_A, ISSUE_ID_ONE))

        capped = PilotPPEIssueRegistry(
            ':memory:', now=lambda: T0, max_issues_per_tenant=2)
        self.addCleanup(capped.close)
        for index in range(2):
            capped.create_issue(
                TENANT_A, ppe_label=f'ppe-cap-{index}',
                holder_label=f'holder-cap-{index}',
                site_label='site-cap', quantity=1)
        with self.assertRaises(PPEIssueLimitError) as caught:
            capped.create_issue(
                TENANT_A, ppe_label='ppe-cap-3', holder_label='holder-cap-3',
                site_label='site-cap', quantity=1)
        self.assertEqual(
            str(caught.exception), 'PPE issue record limit reached')
        self.assertEqual(capped.list_issues(TENANT_A)['count'], 2)
        self.assertEqual(capped.list_events(TENANT_A)['count'], 2)
        self.assertEqual(capped.list_issues(TENANT_B)['count'], 0)

        bad_clock = PilotPPEIssueRegistry(
            ':memory:', now=lambda: 'not-a-clock')
        self.addCleanup(bad_clock.close)
        with self.assertRaises(PPEIssueValidationError) as caught:
            bad_clock.create_issue(
                TENANT_A, ppe_label='ppe-clock', holder_label='holder-clock',
                site_label='site-clock')
        self.assertEqual(
            str(caught.exception), 'PPE issue registry clock is invalid')
        self.assertEqual(bad_clock.list_issues(TENANT_A)['items'], [])
        bad_generator = PilotPPEIssueRegistry(
            ':memory:', now=lambda: T0,
            id_generator=lambda prefix: 'bad')
        self.addCleanup(bad_generator.close)
        with self.assertRaises(PPEIssueValidationError) as caught:
            bad_generator.create_issue(
                TENANT_A, ppe_label='ppe-gen', holder_label='holder-gen',
                site_label='site-gen')
        self.assertEqual(
            str(caught.exception), 'PPE issue id generator is invalid')
        fixed_id = 'ppe_' + 'a' * 24
        collision = PilotPPEIssueRegistry(
            ':memory:', now=lambda: T0,
            id_generator=lambda prefix: fixed_id)
        self.addCleanup(collision.close)
        first = collision.create_issue(
            TENANT_A, ppe_label='ppe-col-1', holder_label='holder-col-1',
            site_label='site-col')
        self.assertEqual(first['issue_id'], fixed_id)
        with self.assertRaises(PPEIssueStorageError) as caught:
            collision.create_issue(
                TENANT_A, ppe_label='ppe-col-2', holder_label='holder-col-2',
                site_label='site-col')
        self.assertEqual(
            str(caught.exception), 'Could not allocate PPE issue id')
        self.assertEqual(collision.list_issues(TENANT_A)['count'], 1)
        self.assertEqual(collision.list_events(TENANT_A)['count'], 1)

        for settings in (
                {'max_issues_per_tenant': 0},
                {'max_issues_per_tenant': True},
                {'max_issues_per_tenant': HARD_MAX_ISSUES_PER_TENANT + 1}):
            with self.assertRaises(PPEIssueValidationError):
                PilotPPEIssueRegistry(':memory:', **settings)
        with self.assertRaises(PPEIssueValidationError):
            PilotPPEIssueRegistry(None)
        with self.assertRaises(PPEIssueValidationError):
            PilotPPEIssueRegistry(':memory:', now='not-callable')
        with self.assertRaises(PPEIssueValidationError):
            PilotPPEIssueRegistry(':memory:', id_generator='no')
        symlink = self.root / 'symlink.sqlite3'
        symlink.symlink_to(self.path)
        with self.assertRaises(PPEIssueStorageError) as caught:
            PilotPPEIssueRegistry(symlink)
        self.assertEqual(
            str(caught.exception),
            'PPE issue registry storage unavailable')
        self.assertNotIn(str(self.root), str(caught.exception))


class PPEIssueSafetyTests(PPEIssueBase):
    def test_timezone_nfkc_issued_at_quantity_strict_json(self):
        plus10 = timezone(timedelta(hours=10))
        start = datetime(2027, 1, 16, 6, 30, 15, 123456, tzinfo=plus10)
        issued_earlier = datetime(2027, 1, 15, 18, 0, 0, tzinfo=plus10)
        record = self.registry.create_issue(
            TENANT_A,
            ppe_label='  PPE-NFKC-01  ', holder_label='  Holder-NFKC-01  ',
            site_label='  Site-NFKC-01  ', size_label='  Size-NFKC-01  ',
            quantity=3, issued_at=issued_earlier, actor='actor-01', at=start)
        self.assertEqual(record['ppe_label'], 'PPE-NFKC-01')
        self.assertEqual(record['holder_label'], 'Holder-NFKC-01')
        self.assertEqual(record['site_label'], 'Site-NFKC-01')
        self.assertEqual(record['size_label'], 'Size-NFKC-01')
        self.assertEqual(record['issued_at'],
                         '2027-01-15T08:00:00.000000+00:00')
        self.assertEqual(record['created_at'],
                         '2027-01-15T20:30:15.123456+00:00')
        self.assertEqual(record['evaluated_at'] if 'evaluated_at' in record
                         else record['updated_at'],
                         '2027-01-15T20:30:15.123456+00:00')
        self.assertEqual(set(record), ISSUE_KEYS)
        self.assertIsInstance(
            json.dumps(record, sort_keys=True, allow_nan=False), str)
        events = self.events()
        self.assertEqual(events['items'][0]['at'],
                         '2027-01-15T20:30:15.123456+00:00')
        self.assertEqual(
            json.dumps(events, sort_keys=True, allow_nan=False),
            json.dumps(events, sort_keys=True, allow_nan=False))
        filtered = self.registry.list_issues(
            TENANT_A, ppe_label='  ppe-nfkc-01  ',
            holder_label='holder-nfkc-01', site_label='site-nfkc-01')
        self.assertEqual(filtered['count'], 1)
        self.assertEqual(filtered['items'][0]['issue_id'], record['issue_id'])
        for index, quantity in enumerate(range(1, 6)):
            item = self.create(
                ppe_label=f'ppe-qty-{index}', holder_label='holder-qty',
                site_label='site-qty', quantity=quantity)
            self.assertEqual(item['quantity'], quantity)
        item = self.create(
            ppe_label='ppe-qty-max', holder_label='holder-qty',
            site_label='site-qty', quantity=MAX_QUANTITY)
        self.assertEqual(item['quantity'], MAX_QUANTITY)

    def test_determinism_no_external_calls_logging_secrets_or_pii(self):
        def build():
            clock = [T0]
            sequence = [0]

            def next_id(prefix):
                sequence[0] += 1
                return prefix + '%024x' % sequence[0]

            registry = PilotPPEIssueRegistry(
                ':memory:', now=lambda: clock[0], id_generator=next_id)
            created = registry.create_issue(
                TENANT_A, ppe_label='PPE-Det-01',
                holder_label='Holder-Det-01', site_label='Site-Det-01',
                size_label='M', quantity=2, actor='det-actor')
            clock[0] += 60
            returned = registry.mark_returned(
                TENANT_A, created['issue_id'], actor='det-actor')
            return (created, returned, registry.list_events(TENANT_A),
                    registry.get_issue(TENANT_A, created['issue_id']),
                    registry.summary(TENANT_A))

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
            self.registry.mark_damaged(TENANT_A, stored['issue_id'])
            self.registry.mark_retired(TENANT_A, stored['issue_id'])
            self.registry.get_issue(TENANT_A, stored['issue_id'])
            self.registry.list_issues(TENANT_A)
            self.registry.summary(TENANT_A)
            self.events(TENANT_A)
        self.assertEqual(left, right)
        self.assertEqual(out.getvalue(), '')
        self.assertEqual(err.getvalue(), '')
        self.assertFalse(marker.exists())
        self.assertEqual(left[0]['status'], 'issued')
        self.assertEqual(left[1]['status'], 'returned')
        self.assertEqual(left[2]['count'], 2)
        self.assertEqual(left[3], left[1])
        self.assertEqual(left[4]['status_counts'], {
            'issued': 0, 'returned': 1, 'damaged': 0, 'retired': 0})

        secret = 'password=' + SECRET_SENTINEL
        for call in (
                lambda: self.create(ppe_label=secret),
                lambda: self.create(holder_label=secret),
                lambda: self.create(site_label=secret),
                lambda: self.create(size_label=secret),
                lambda: self.create(tenant=secret),
                lambda: self.create(actor=secret),
                lambda: self.create(ppe_label=PII_EMAIL),
                lambda: self.create(holder_label=PII_PHONE),
                lambda: self.create(site_label='bad\x00'),
                lambda: self.create(quantity=True),
                lambda: self.create(quantity=1001),
                lambda: self.create(medical_clearance='synthetic'),
                lambda: self.create(customer='synthetic-customer')):
            with self.assertRaises(PPEIssueError) as caught:
                call()
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
            self.assertNotIn(PII_EMAIL, str(caught.exception))
            self.assertNotIn(PII_PHONE, str(caught.exception))
            self.assertNotIn(str(self.root), str(caught.exception))
        tables, dump = self.db_dump()
        self.assertEqual(tables, [EVENTS_TABLE, ISSUES_TABLE])
        self.assertNotIn(SECRET_SENTINEL, dump)
        self.assertNotIn(SECRET_SENTINEL.lower(), dump.lower())
        self.assertNotIn(PII_EMAIL, dump)
        self.assertNotIn(PII_PHONE, dump)
        self.assertIsInstance(
            json.dumps(left[1], sort_keys=True, allow_nan=False), str)
        self.assertEqual(left[1]['record_source'], ISSUE_SOURCE)
        self.assertTrue(left[1]['caller_supplied_only'])
        self.assertFalse(left[1]['real_ppe_certification_verified'])
        self.assertFalse(left[1]['fit_test_or_medical_claim'])
        self.assertFalse(left[1]['compliance_or_regulatory_claim'])
        self.assertEqual(left[1]['external_calls'], 0)


if __name__ == '__main__':
    unittest.main()
