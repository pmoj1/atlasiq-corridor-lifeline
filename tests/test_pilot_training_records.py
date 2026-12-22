"""Synthetic tests for tenant-scoped pilot training/certification registry (A383).

Temp private SQLite files / in-memory databases, injected deterministic clocks
and synthetic labels only. No real personal data, customer data, network,
email, provider, deployment or external verification calls. Proves:
- constructor/private storage/context-manager/closed/invalid-path/alias/max
  bounds and id allocator retry/exhaustion;
- create validation, exact public fields, duplicate prevention per tenant,
  synthetic-label honesty flags, secret-free fixed errors and non-echo;
- computed active/expired status boundaries, days-until-expiry, listing/filter/
  order/pagination and strict query validation;
- expiring-soon and expired reports with day boundaries, include_suspended,
  revoked exclusion, explicit `at`/clock overrides, pagination and validation;
- renewal extending expiry with revision/renewal counters/history and atomic
  rollback on invalid/earlier/equal/missing/foreign/revoked/extra-field input;
- status lifecycle active/suspended/revoked, idempotent raw no-op, derived
  expired refusal, computed-expired terminal status but renewable, revoked
  terminal, reason/actor handling;
- strict tenant isolation across records/queries/renewal/status/history and
  same labels/ids across tenants;
- history/audit aliases/filtering/pagination and SQLite persistence/triggers/
  schema privacy/no-secret storage, plus pure-stdlib/no-external-call hygiene.
"""
import ast
from datetime import date, datetime, timedelta, timezone
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline import pilot_training_records as training_mod
from corridor_lifeline.pilot_training_records import (
    DEFAULT_LIST_LIMIT,
    DEFAULT_MAX_RECORDS_PER_TENANT,
    DEFAULT_WARNING_DAYS,
    EVENT_ACTIONS,
    HARD_MAX_RECORDS_PER_TENANT,
    LABEL_ONLY_NOTICE,
    MAX_ACTOR_CHARS,
    MAX_ID_LENGTH,
    MAX_LABEL_CHARS,
    MAX_LIST_LIMIT,
    MAX_LIST_OFFSET,
    MAX_REASON_CHARS,
    MAX_TENANT_ID_LENGTH,
    MAX_WARNING_DAYS,
    RAW_STATUSES,
    RAW_TRANSITIONS,
    REDACTED,
    STATUSES,
    TRAINING_EVENTS_TABLE,
    TRAINING_RECORD_ID_PATTERN,
    TRAINING_RECORD_ID_PREFIX,
    TRAINING_RECORDS_TABLE,
    PilotTrainingRecordRegistry,
    PilotTrainingRecordStore,
    TrainingRecordConflictError,
    TrainingRecordLimitError,
    TrainingRecordNotFoundError,
    TrainingRecordRegistry,
    TrainingRecordRegistryError,
    TrainingRecordSecretError,
    TrainingRecordStateError,
    TrainingRecordStorageError,
    TrainingRecordStore,
    TrainingRecordTransitionError,
    TrainingRecordValidationError,
)

T0 = 1_800_000_000.0
UTC = timezone.utc
BASE_DATE = datetime.fromtimestamp(T0, UTC).date()
SECRET_MARKER = 'SYNTHETIC_A383_SECRET_MARKER_DO_NOT_ECHO'
PUBLIC_FIELDS = {
    'tenant_id', 'training_record_id', 'person_label', 'course_type_label',
    'issuer_label', 'issued_date', 'expiry_date', 'status', 'is_active',
    'is_suspended', 'is_expired', 'is_revoked', 'days_until_expiry',
    'evaluated_at', 'revision', 'created_by', 'created_at', 'updated_by',
    'updated_at', 'status_changed_by', 'status_changed_at', 'renewal_count',
    'last_renewed_by', 'last_renewed_at', 'synthetic_labels_only',
    'real_certification_verified', 'label_only_notice', 'external_calls',
}
EVENT_FIELDS = {
    'event_id', 'tenant_id', 'training_record_id', 'action', 'actor', 'at',
    'detail',
}


def _iso(epoch):
    return datetime.fromtimestamp(epoch, UTC).isoformat(timespec='microseconds')


def _d(offset):
    return (BASE_DATE + timedelta(days=offset)).isoformat()


class PilotTrainingRecordRegistryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.clock = [T0]
        self.ids = iter('trn_%024x' % index for index in range(1, 50))
        self.store = PilotTrainingRecordRegistry(
            self.root / 'pilot.sqlite3', now=lambda: self.clock[0],
            id_generator=lambda prefix: next(self.ids))

    def _create(self, tenant='ten_a', *, person='Example Operator One',
                course='Example Course Alpha', issuer='Example Issuer One',
                issued=None, expiry=None, actor='admin@example.invalid',
                at=None, **extra):
        return self.store.create_record(
            tenant, person_label=person, course_type_label=course,
            issuer_label=issuer, issued_date=issued if issued is not None else _d(-30),
            expiry_date=expiry if expiry is not None else _d(30),
            actor=actor, at=at, **extra)

    def test_constants_constructor_storage_aliases_context_and_closed(self):
        self.assertEqual(TRAINING_RECORD_ID_PREFIX, 'trn_')
        self.assertEqual(RAW_STATUSES, ('active', 'suspended', 'revoked'))
        self.assertEqual(STATUSES, ('active', 'suspended', 'expired', 'revoked'))
        self.assertEqual(EVENT_ACTIONS, ('created', 'status_changed', 'renewed'))
        self.assertEqual(DEFAULT_MAX_RECORDS_PER_TENANT, 500)
        self.assertEqual(HARD_MAX_RECORDS_PER_TENANT, 1000)
        self.assertEqual(DEFAULT_WARNING_DAYS, 30)
        self.assertEqual(DEFAULT_LIST_LIMIT, 200)
        self.assertEqual(MAX_LIST_LIMIT, 500)
        self.assertEqual(MAX_LIST_OFFSET, 100000)
        self.assertIn('not evidence', LABEL_ONLY_NOTICE)
        self.assertIs(PilotTrainingRecordStore, PilotTrainingRecordRegistry)
        self.assertIs(TrainingRecordRegistry, PilotTrainingRecordRegistry)
        self.assertIs(TrainingRecordStore, PilotTrainingRecordRegistry)

        db_path = self.root / 'nested' / 'training.sqlite3'
        store = PilotTrainingRecordRegistry(
            db_path, now=lambda: T0, max_records_per_tenant=3)
        try:
            self.assertEqual(stat.S_IMODE(db_path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(db_path.parent.stat().st_mode), 0o700)
            record = store.create_record(
                'ten_a', person_label='Example Person', course_type_label='Example Course',
                issuer_label='Example Issuer', issued_date=_d(-1),
                expiry_date=_d(1), actor='synthetic@example.invalid')
            self.assertRegex(record['training_record_id'], TRAINING_RECORD_ID_PATTERN)
            with sqlite3.connect(db_path) as db:
                names = {row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertTrue({TRAINING_RECORDS_TABLE, TRAINING_EVENTS_TABLE} <= names)
        finally:
            store.close()
            store.close()
        with self.assertRaises(TrainingRecordStorageError) as ctx:
            store.list_records('ten_a')
        self.assertEqual((ctx.exception.status, ctx.exception.code),
                         (503, 'training_record_storage_unavailable'))
        self.assertEqual(str(ctx.exception), 'Training record registry storage is closed')

        with PilotTrainingRecordRegistry(':memory:', now=lambda: T0) as memory:
            memory.create_record(
                'ten_a', person_label='Example Person', course_type_label='Example Course',
                issuer_label='Example Issuer', issued_date=_d(0), expiry_date=_d(10),
                actor='synthetic@example.invalid')
        with self.assertRaises(TrainingRecordStorageError):
            memory.list_records('ten_a')

        for bad_max in (0, -1, True, 1001, '5', None):
            with self.assertRaises(TrainingRecordValidationError):
                PilotTrainingRecordRegistry(
                    ':memory:', max_records_per_tenant=bad_max)
        for bad_now in (1, 'now', True):
            with self.assertRaises(TrainingRecordValidationError):
                PilotTrainingRecordRegistry(':memory:', now=bad_now)
        for bad_gen in (1, 'gen', True):
            with self.assertRaises(TrainingRecordValidationError):
                PilotTrainingRecordRegistry(':memory:', id_generator=bad_gen)
        for bad_path in ('', '   ', self.root):
            with self.assertRaises((TrainingRecordStorageError,
                                    TrainingRecordValidationError)):
                PilotTrainingRecordRegistry(bad_path)
        link = self.root / 'link.sqlite3'
        try:
            link.symlink_to(self.root / 'pilot.sqlite3')
        except OSError:
            link = None
        if link is not None:
            with self.assertRaises(TrainingRecordStorageError):
                PilotTrainingRecordRegistry(link)

    def test_create_validation_exact_fields_duplicates_and_honesty(self):
        created = self._create(at=T0)
        self.assertEqual(set(created), PUBLIC_FIELDS)
        record_id = created['training_record_id']
        self.assertRegex(record_id, re.compile(TRAINING_RECORD_ID_PATTERN))
        self.assertEqual(created, {
            'tenant_id': 'ten_a',
            'training_record_id': record_id,
            'person_label': 'Example Operator One',
            'course_type_label': 'Example Course Alpha',
            'issuer_label': 'Example Issuer One',
            'issued_date': _d(-30),
            'expiry_date': _d(30),
            'status': 'active',
            'is_active': True,
            'is_suspended': False,
            'is_expired': False,
            'is_revoked': False,
            'days_until_expiry': 30,
            'evaluated_at': _iso(T0),
            'revision': 1,
            'created_by': 'admin@example.invalid',
            'created_at': _iso(T0),
            'updated_by': 'admin@example.invalid',
            'updated_at': _iso(T0),
            'status_changed_by': None,
            'status_changed_at': None,
            'renewal_count': 0,
            'last_renewed_by': None,
            'last_renewed_at': None,
            'synthetic_labels_only': True,
            'real_certification_verified': False,
            'label_only_notice': LABEL_ONLY_NOTICE,
            'external_calls': 0,
        })
        history = self.store.list_history('ten_a')
        self.assertEqual(history, [{
            'event_id': 1,
            'tenant_id': 'ten_a',
            'training_record_id': record_id,
            'action': 'created',
            'actor': 'admin@example.invalid',
            'at': _iso(T0),
            'detail': {
                'person_label': 'Example Operator One',
                'course_type_label': 'Example Course Alpha',
                'issuer_label': 'Example Issuer One',
                'issued_date': _d(-30),
                'expiry_date': _d(30),
                'status': 'active',
                'revision': 1,
            },
        }])
        self.assertEqual(set(history[0]), EVENT_FIELDS)

        # Duplicate per normalized person/course/issuer within tenant.
        with self.assertRaises(TrainingRecordConflictError) as ctx:
            self._create(person='  example   operator one  ',
                         course='EXAMPLE COURSE ALPHA',
                         issuer='example issuer one')
        self.assertEqual((ctx.exception.status, ctx.exception.code),
                         (409, 'training_record_conflict'))
        self.assertEqual(str(ctx.exception),
                         'Training record already exists for this person, '
                         'course type and issuer')
        self.assertEqual(len(self.store.list_records('ten_a')), 1)
        self.assertEqual(len(self.store.list_history('ten_a')), 1)
        # Same person/course with a different issuer is allowed.
        other_issuer = self._create(issuer='Example Issuer Two')
        self.assertNotEqual(other_issuer['training_record_id'], record_id)
        # Different tenant may reuse labels independently.
        other_tenant = self._create(tenant='ten_b')
        self.assertEqual(other_tenant['tenant_id'], 'ten_b')
        self.assertNotEqual(other_tenant['training_record_id'], record_id)

        # Secret-like labels/reason/extra fields reject fixed non-echo errors.
        for kwargs, expected in (
            ({'person': 'token=' + SECRET_MARKER}, 'Person label must not '
             'contain secret-like values'),
            ({'course': 'secret=' + SECRET_MARKER}, 'Course type label must '
             'not contain secret-like values'),
            ({'issuer': 'api_key=' + SECRET_MARKER}, 'Issuer label must not '
             'contain secret-like values'),
        ):
            with self.assertRaises(TrainingRecordSecretError) as ctx:
                self._create(**kwargs)
            self.assertEqual((ctx.exception.status, ctx.exception.code), (422, 'training_record_secret_error'))
            self.assertEqual(str(ctx.exception), expected)
            self.assertNotIn(SECRET_MARKER, str(ctx.exception))
        with self.assertRaises(TrainingRecordValidationError) as ctx:
            self._create(issued=_d(5), expiry=_d(4))
        self.assertEqual(str(ctx.exception),
                         'expiry_date must not be before issued_date')
        equal_dates = self.store.create_record(
            'ten_c', person_label='Example Person Equal', course_type_label='Example Course Equal',
            issuer_label='Example Issuer Equal', issued_date=_d(5), expiry_date=_d(5),
            actor='synthetic@example.invalid')
        self.assertEqual((equal_dates['issued_date'], equal_dates['expiry_date']),
                         (_d(5), _d(5)))
        with self.assertRaises(TrainingRecordValidationError) as ctx:
            self._create(extra_field='synthetic')
        self.assertEqual(str(ctx.exception), 'Unsupported fields are not accepted')
        self.assertNotIn(SECRET_MARKER, str(ctx.exception))
        for bad_person in ('', '   ', 'bad\x00person', 'x' * (MAX_LABEL_CHARS + 1)):
            with self.assertRaises(TrainingRecordValidationError):
                self._create(person=bad_person)
        for bad_tenant in ('', ' ten', 'ten ', 'te n', 't' * (MAX_TENANT_ID_LENGTH + 1)):
            with self.assertRaises(TrainingRecordValidationError):
                self._create(tenant=bad_tenant)
        for bad_date in ('2026-1-1', '2026-02-30', datetime(2026, 1, 1), 'not-date'):
            with self.assertRaises(TrainingRecordValidationError):
                self._create(issued=bad_date)
        with self.assertRaises(TrainingRecordValidationError):
            self._create(actor='bad\x00actor')
        with self.assertRaises(TrainingRecordValidationError):
            self._create(actor='')
        # Secret-like actor is redacted, not echoed.
        redacted = self._create(
            tenant='ten_redacted', person='Example Person Redacted',
            course='Example Course Redacted', issuer='Example Issuer Redacted',
            actor='token=' + SECRET_MARKER)
        self.assertEqual(redacted['created_by'], REDACTED)
        self.assertNotIn(SECRET_MARKER, json.dumps(redacted))

    def test_expiry_queries_boundaries_reports_and_validation(self):
        at_day = _d(0)

        def create(label, expiry, *, tenant='ten_a', issued=None):
            return self.store.create_record(
                tenant, person_label=f'Example Person {label}',
                course_type_label=f'Example Course {label}',
                issuer_label='Example Issuer',
                issued_date=issued if issued is not None else _d(-90),
                expiry_date=expiry, actor='synthetic@example.invalid')

        expired_yesterday = create('ExpiredYesterday', _d(-1))
        expiry_today = create('ExpiryToday', _d(0))
        within_zero = create('WithinZero', _d(0))
        within_30 = create('Within30', _d(30))
        soon_31 = create('Soon31', _d(31))
        far = create('Far', _d(365))
        suspended_soon = create('SuspendedSoon', _d(10))
        revoked_soon = create('RevokedSoon', _d(10))
        self.store.suspend_record('ten_a', suspended_soon['training_record_id'],
                                  actor='synthetic@example.invalid')
        self.store.revoke_record('ten_a', revoked_soon['training_record_id'],
                                 actor='synthetic@example.invalid')

        # Exact expiry boundary: expiry day is active, next day expired.
        self.assertEqual(expiry_today['status'], 'active')
        self.assertEqual(expiry_today['days_until_expiry'], 0)
        self.assertEqual(self.store.get_record(
            'ten_a', expiry_today['training_record_id'], at=T0 + 86400)['status'],
            'expired')
        expired_yesterday_view = self.store.get_record(
            'ten_a', expired_yesterday['training_record_id'])
        self.assertEqual(
            (expired_yesterday_view['status'], expired_yesterday_view['is_expired'],
             expired_yesterday_view['days_until_expiry']),
            ('expired', True, -1))

        report = self.store.expiring_soon('ten_a', within_days=30)
        self.assertEqual(set(report), {
            'tenant_id', 'as_of_date', 'horizon_date', 'within_days',
            'checked_at', 'include_suspended', 'considered_count',
            'total_expiring', 'items', 'count'})
        self.assertEqual(
            (report['tenant_id'], report['as_of_date'], report['horizon_date'],
             report['within_days'], report['include_suspended'],
             report['considered_count'], report['total_expiring'],
             report['count']),
            ('ten_a', at_day, _d(30), 30, False, 6, 3, 3))
        self.assertEqual(
            [(item['record']['training_record_id'], item['days_until_expiry'],
              item['is_expired_expiry']) for item in report['items']],
            [(expiry_today['training_record_id'], 0, False),
             (within_zero['training_record_id'], 0, False),
             (within_30['training_record_id'], 30, False)])
        self.assertEqual(self.store.expiring_within(
            'ten_a', within_days=0)['items'][0]['record']['training_record_id'],
            expiry_today['training_record_id'])
        self.assertEqual(self.store.expiring_soon(
            'ten_a', within_days=30)['total_expiring'], 3)
        with_suspended = self.store.expiring_soon(
            'ten_a', within_days=30, include_suspended=True)
        self.assertEqual(
            (with_suspended['considered_count'], with_suspended['total_expiring'],
             with_suspended['count']), (7, 4, 4))
        self.assertIn(suspended_soon['training_record_id'],
                      [item['record']['training_record_id']
                       for item in with_suspended['items']])
        self.assertNotIn(revoked_soon['training_record_id'],
                         [item['record']['training_record_id']
                          for item in with_suspended['items']])
        paged = self.store.expiring_soon('ten_a', within_days=30, limit=2, offset=1)
        self.assertEqual((paged['total_expiring'], paged['count'],
                          [i['record']['training_record_id'] for i in paged['items']]),
                         (3, 2, [within_zero['training_record_id'],
                                 within_30['training_record_id']]))
        later = self.store.expiring_soon(
            'ten_a', within_days=30, at=T0 + 32 * 86400)
        self.assertEqual((later['as_of_date'], later['total_expiring']),
                         (_d(32), 0))

        expired = self.store.expired_records('ten_a')
        self.assertEqual(set(expired), {
            'tenant_id', 'as_of_date', 'checked_at', 'include_suspended',
            'considered_count', 'total_expired', 'items', 'count'})
        self.assertEqual(
            (expired['tenant_id'], expired['as_of_date'],
             expired['include_suspended'], expired['considered_count'],
             expired['total_expired'], expired['count']),
            ('ten_a', at_day, False, 6, 1, 1))
        self.assertEqual(
            (expired['items'][0]['record']['training_record_id'],
             expired['items'][0]['days_until_expiry'],
             expired['items'][0]['days_expired'],
             expired['items'][0]['is_expired_expiry']),
            (expired_yesterday['training_record_id'], -1, 1, True))
        self.assertEqual(expired['items'][0]['record']['status'], 'expired')
        suspended_past = self.store.create_record(
            'ten_a', person_label='Example Person SuspendedPast',
            course_type_label='Example Course SuspendedPast',
            issuer_label='Example Issuer', issued_date=_d(-90),
            expiry_date=_d(-1), actor='synthetic@example.invalid',
            at=T0 - 10 * 86400)
        self.store.suspend_record(
            'ten_a', suspended_past['training_record_id'],
            actor='synthetic@example.invalid', at=T0 - 9 * 86400)
        expired_default = self.store.expired_records('ten_a')
        self.assertEqual(expired_default['total_expired'], 1)
        expired_with_suspended = self.store.expired_records(
            'ten_a', include_suspended=True)
        self.assertEqual(
            (expired_with_suspended['considered_count'],
             expired_with_suspended['total_expired'],
             [item['record']['training_record_id']
              for item in expired_with_suspended['items']]),
            (8, 2, [expired_yesterday['training_record_id'],
                    suspended_past['training_record_id']]))
        expired_page = self.store.list_expired(
            'ten_a', include_suspended=True, limit=1, offset=1)
        self.assertEqual((expired_page['total_expired'], expired_page['count'],
                          expired_page['items'][0]['record']['training_record_id']),
                         (2, 1, suspended_past['training_record_id']))
        self.assertEqual(self.store.expired_records(
            'ten_a', at=T0 + 31 * 86400)['total_expired'], 4)

        for op in (
                lambda: self.store.expiring_soon('ten_a', within_days=-1),
                lambda: self.store.expiring_soon('ten_a', within_days=3651),
                lambda: self.store.expiring_soon('ten_a', include_suspended='yes'),
                lambda: self.store.expired_records('ten_a', include_suspended=1),
                lambda: self.store.expiring_soon('ten_a', limit=0),
                lambda: self.store.expired_records('ten_a', offset=-1),
                lambda: self.store.list_records('ten_a', status='bad'),
                lambda: self.store.list_records('ten_a', limit=501),
                lambda: self.store.list_records('ten_a', offset=100001),
        ):
            with self.assertRaises(TrainingRecordValidationError):
                op()

    def test_list_filters_order_pagination_and_clock_forms(self):
        a = self._create(person='Example Alpha', course='Example Course One',
                         issuer='Example Issuer One', expiry=_d(20))
        b = self._create(person='Example Beta', course='Example Course Two',
                         issuer='Example Issuer Two', expiry=_d(5))
        c = self._create(person='Example Gamma', course='Example Course One',
                         issuer='Example Issuer One', expiry=_d(-5))
        listed = self.store.list_records('ten_a')
        self.assertEqual([row['training_record_id'] for row in listed],
                         [c['training_record_id'], b['training_record_id'],
                          a['training_record_id']])
        self.assertEqual(set(listed[0]), PUBLIC_FIELDS)
        self.assertEqual([row['status'] for row in listed],
                         ['expired', 'active', 'active'])
        self.assertEqual(self.store.list_records(
            'ten_a', status='active')[0]['training_record_id'],
            b['training_record_id'])
        self.assertEqual(self.store.list_records(
            'ten_a', status='expired')[0]['training_record_id'],
            c['training_record_id'])
        self.assertEqual(self.store.list_records(
            'ten_a', person_label='example alpha')[0]['training_record_id'],
            a['training_record_id'])
        self.assertEqual(self.store.list_records(
            'ten_a', course_type_label='EXAMPLE COURSE ONE',
            issuer_label='example issuer one')[0]['training_record_id'],
            c['training_record_id'])
        paged = self.store.list_records('ten_a', limit=1, offset=1)
        self.assertEqual([row['training_record_id'] for row in paged],
                         [b['training_record_id']])
        later = self.store.list_records('ten_a', at=T0 + 21 * 86400)
        self.assertTrue(all(row['status'] == 'expired' for row in later))
        self.assertEqual(self.store.list_records('ten_b'), [])

        # Clock formats: aware datetime, ISO string and epoch seconds.
        for clock_value in (datetime.fromtimestamp(T0, UTC), _iso(T0), T0):
            store = PilotTrainingRecordRegistry(
                ':memory:', now=lambda v=clock_value: v,
                id_generator=lambda prefix: next(self.ids))
            record = store.create_record(
                'ten_x', person_label='Example Clock Person',
                course_type_label='Example Clock Course',
                issuer_label='Example Clock Issuer', issued_date=_d(-1),
                expiry_date=_d(1), actor='synthetic@example.invalid')
            self.assertEqual(record['created_at'], _iso(T0))
        for bad_now in (lambda: datetime(2026, 1, 1), lambda: 'naive',
                        lambda: 1 / 0, lambda: float('nan')):
            store = PilotTrainingRecordRegistry(':memory:', now=bad_now)
            with self.assertRaises(TrainingRecordValidationError):
                store.create_record(
                    'ten_x', person_label='Example Bad Clock',
                    course_type_label='Example Course',
                    issuer_label='Example Issuer', issued_date=_d(-1),
                    expiry_date=_d(1), actor='synthetic@example.invalid')
        bad_at = PilotTrainingRecordRegistry(':memory:', now=lambda: T0)
        for bad in ('not-a-date', '2026-01-01T00:00:00', True, math.inf):
            with self.assertRaises(TrainingRecordValidationError):
                bad_at.list_records('ten_x', at=bad)
        self.assertIsNone(
            PilotTrainingRecordRegistry(':memory:').get_record(
                'ten_x', 'trn_' + '0' * 24))

    def test_renewal_updates_expiry_history_and_rejects_failures_atomically(self):
        record = self._create(issued=_d(-30), expiry=_d(5))
        record_id = record['training_record_id']
        renewed = self.store.renew_record(
            'ten_a', record_id, new_expiry_date=_d(40),
            actor='renewer@example.invalid', at=T0 + 100)
        self.assertEqual(
            (renewed['training_record_id'], renewed['issued_date'],
             renewed['expiry_date'], renewed['status'], renewed['is_active'],
             renewed['revision'], renewed['renewal_count'],
             renewed['last_renewed_by'], renewed['last_renewed_at'],
             renewed['updated_by'], renewed['updated_at'],
             renewed['created_at'], renewed['created_by']),
            (record_id, _d(-30), _d(40), 'active', True, 2, 1,
             'renewer@example.invalid', _iso(T0 + 100),
             'renewer@example.invalid', _iso(T0 + 100),
             _iso(T0), 'admin@example.invalid'))
        self.assertEqual(self.store.get_record('ten_a', record_id, at=T0 + 100),
                         renewed)
        history = self.store.get_history('ten_a', record_id)
        self.assertEqual([row['action'] for row in history],
                         ['created', 'renewed'])
        self.assertEqual(history[1]['detail'], {
            'previous_expiry_date': _d(5),
            'expiry_date': _d(40),
            'renewal_count': 1,
            'revision': 2,
        })
        # Equal or earlier expiry rejected, extra fields rejected.
        for bad_date in (_d(40), _d(39), 'not-a-date', None):
            with self.assertRaises(TrainingRecordValidationError):
                self.store.renew_record(
                    'ten_a', record_id, new_expiry_date=bad_date,
                    actor='renewer@example.invalid')
        with self.assertRaises(TrainingRecordValidationError):
            self.store.renew_record(
                'ten_a', record_id, new_expiry_date=_d(60),
                actor='renewer@example.invalid', extra_field='x')
        with self.assertRaises(TrainingRecordValidationError):
            self.store.renew_record(
                'ten_a', record_id, new_expiry_date=_d(60), actor='bad\x00actor')
        self.assertEqual(self.store.get_record('ten_a', record_id)['renewal_count'], 1)
        self.assertEqual(len(self.store.get_history('ten_a', record_id)), 2)

        # Second renewal updates count/expiry and keeps created metadata.
        second = self.store.renew(
            'ten_a', record_id, new_expiry_date=_d(90),
            actor='token=' + SECRET_MARKER, at=T0 + 200)
        self.assertEqual(second['renewal_count'], 2)
        self.assertEqual(second['last_renewed_by'], REDACTED)
        self.assertEqual(second['created_by'], 'admin@example.invalid')
        self.assertEqual(second['revision'], 3)

        # Suspended record can renew but remains suspended; revoked cannot.
        suspended = self._create(person='Example Suspended Person',
                                 course='Example Suspended Course',
                                 expiry=_d(5))
        self.store.suspend_record('ten_a', suspended['training_record_id'],
                                  actor='synthetic@example.invalid')
        renewed_suspended = self.store.renew_record(
            'ten_a', suspended['training_record_id'],
            new_expiry_date=_d(30), actor='synthetic@example.invalid')
        self.assertEqual((renewed_suspended['status'],
                          renewed_suspended['is_suspended'],
                          renewed_suspended['expiry_date']),
                         ('suspended', True, _d(30)))
        revoked = self._create(person='Example Revoked Person',
                               course='Example Revoked Course', expiry=_d(5))
        self.store.revoke_record('ten_a', revoked['training_record_id'],
                                 actor='synthetic@example.invalid')
        with self.assertRaises(TrainingRecordTransitionError) as ctx:
            self.store.renew_record(
                'ten_a', revoked['training_record_id'],
                new_expiry_date=_d(50), actor='synthetic@example.invalid')
        self.assertEqual(str(ctx.exception),
                         'Revoked training record cannot be renewed')
        self.assertEqual(len(self.store.get_history(
            'ten_a', revoked['training_record_id'])), 2)

        # Missing/foreign ids raise generic not-found without cross-tenant write.
        with self.assertRaises(TrainingRecordNotFoundError) as ctx:
            self.store.renew_record(
                'ten_b', record_id, new_expiry_date=_d(120),
                actor='synthetic@example.invalid')
        self.assertEqual((ctx.exception.status, ctx.exception.code),
                         (404, 'training_record_not_found'))
        self.assertEqual(str(ctx.exception), 'Training record not found')
        with self.assertRaises(TrainingRecordNotFoundError):
            self.store.renew_record(
                'ten_a', 'trn_' + '0' * 24, new_expiry_date=_d(120),
                actor='synthetic@example.invalid')

    def test_status_lifecycle_expired_terminal_and_idempotent_noops(self):
        record = self._create(issued=_d(-30), expiry=_d(5))
        record_id = record['training_record_id']
        suspended = self.store.suspend_record(
            'ten_a', record_id, actor='moderator@example.invalid',
            reason='Synthetic review hold')
        self.assertEqual(
            (suspended['status'], suspended['is_suspended'],
             suspended['status_changed_by'], suspended['revision']),
            ('suspended', True, 'moderator@example.invalid', 2))
        again = self.store.suspend_record('ten_a', record_id)
        self.assertEqual(
            (again['status'], again['revision'], again['updated_at']),
            ('suspended', 2, suspended['updated_at']))
        activated = self.store.activate_record(
            'ten_a', record_id, actor='moderator@example.invalid')
        self.assertEqual(
            (activated['status'], activated['is_active'],
             activated['revision']), ('active', True, 3))
        revoked = self.store.revoke_record(
            'ten_a', record_id, actor='moderator@example.invalid',
            reason='Synthetic revocation')
        self.assertEqual(
            (revoked['status'], revoked['is_revoked'], revoked['revision']),
            ('revoked', True, 4))
        revoked_again = self.store.revoke_record('ten_a', record_id)
        self.assertEqual((revoked_again['status'], revoked_again['revision']),
                         ('revoked', 4))
        for op, message in (
                (lambda: self.store.activate_record('ten_a', record_id),
                 'Revoked training record cannot change status'),
                (lambda: self.store.suspend_record('ten_a', record_id),
                 'Revoked training record cannot change status'),
                (lambda: self.store.set_status(
                    'ten_a', record_id, 'expired'),
                 'Expired status is derived from expiry date'),
        ):
            with self.assertRaises(TrainingRecordTransitionError) as ctx:
                op()
            self.assertEqual(str(ctx.exception), message)
        history = self.store.get_history('ten_a', record_id)
        self.assertEqual([row['action'] for row in history],
                         ['created', 'status_changed', 'status_changed',
                          'status_changed'])
        self.assertEqual(history[-1]['detail']['reason'], 'Synthetic revocation')
        self.assertEqual(history[2]['detail']['reason'], None)
        self.assertEqual(self.store.get_history(
            'ten_a', record_id, action='renewed'), [])

        # Computed-expired raw-active records refuse status changes but renew.
        expired = self._create(person='Example Expired Person',
                               course='Example Expired Course',
                               issued=_d(-60), expiry=_d(-1))
        expired_id = expired['training_record_id']
        self.assertEqual(expired['status'], 'expired')
        for op in (
                lambda: self.store.suspend_record('ten_a', expired_id),
                lambda: self.store.revoke_record('ten_a', expired_id),
        ):
            with self.assertRaises(TrainingRecordTransitionError) as ctx:
                op()
            self.assertEqual(str(ctx.exception),
                             'Expired training record cannot change status')
        activate_expired = self.store.activate_record('ten_a', expired_id)
        self.assertEqual(
            (activate_expired['status'], activate_expired['revision']),
            ('expired', 1))
        renewed = self.store.renew_record(
            'ten_a', expired_id, new_expiry_date=_d(30),
            actor='synthetic@example.invalid')
        self.assertEqual((renewed['status'], renewed['is_active'],
                          renewed['revision'], renewed['renewal_count']),
                         ('active', True, 2, 1))
        # Suspended record past expiry cannot be reactivated.
        susp_expired = self._create(person='Example Suspended Expired',
                                    course='Example Suspended Expired Course',
                                    issued=_d(-60), expiry=_d(5))
        self.store.suspend_record('ten_a', susp_expired['training_record_id'],
                                  actor='synthetic@example.invalid')
        with self.assertRaises(TrainingRecordTransitionError) as ctx:
            self.store.activate_record(
                'ten_a', susp_expired['training_record_id'],
                at=T0 + 10 * 86400)
        self.assertEqual(str(ctx.exception),
                         'Expired training record cannot be reactivated')
        self.assertEqual(self.store.get_record(
            'ten_a', susp_expired['training_record_id'])['status'], 'suspended')

        # Invalid status/actor/reason/extra validation and no side effects.
        for bad_status in ('bad', 'completed', '', None):
            with self.assertRaises(TrainingRecordValidationError):
                self.store.set_status('ten_a', record_id, bad_status)
        with self.assertRaises(TrainingRecordValidationError):
            self.store.set_status(
                'ten_a', record_id, 'suspended', reason='token=' + SECRET_MARKER)
        with self.assertRaises(TrainingRecordValidationError):
            self.store.set_status(
                'ten_a', record_id, 'suspended', actor='bad\x00actor')
        with self.assertRaises(TrainingRecordValidationError):
            self.store.set_status(
                'ten_a', record_id, 'suspended', extra_field='x')
        with self.assertRaises(TrainingRecordNotFoundError):
            self.store.suspend_record('ten_b', record_id)
        with self.assertRaises(TrainingRecordNotFoundError):
            self.store.set_status('ten_a', 'trn_' + '0' * 24, 'suspended')
        # Secret-like reason is rejected before any mutation.
        self.assertEqual(self.store.get_record('ten_a', record_id)['revision'], 4)

    def test_tenant_isolation_history_filters_and_limit_max(self):
        record_a = self._create(tenant='ten_a', person='Example Shared Person',
                                course='Example Shared Course',
                                issuer='Example Shared Issuer')
        # Same labels in another tenant are independent.
        record_b = self.store.create_record(
            'ten_b', person_label='Example Shared Person',
            course_type_label='Example Shared Course',
            issuer_label='Example Shared Issuer', issued_date=_d(-5),
            expiry_date=_d(10), actor='synthetic-b@example.invalid')
        record_id_a = record_a['training_record_id']
        record_id_b = record_b['training_record_id']
        self.assertNotEqual(record_id_a, record_id_b)
        self.assertEqual(self.store.get_record('ten_b', record_id_b)['tenant_id'], 'ten_b')
        self.assertIsNone(self.store.get_record('ten_b', record_id_a))
        self.assertEqual(self.store.list_records('ten_b'), [record_b])
        self.assertEqual(self.store.list_records('ten_b', person_label='example shared person'),
                         [record_b])
        self.assertEqual(self.store.expiring_soon('ten_b')['total_expiring'], 1)
        self.assertEqual(self.store.expiring_soon('ten_b')['items'][0]['record']['training_record_id'],
                         record_id_b)
        self.assertEqual(self.store.expired_records('ten_b')['total_expired'], 0)
        self.assertEqual(self.store.list_history('ten_b')[0]['tenant_id'], 'ten_b')
        self.assertEqual(self.store.list_history('ten_b', record_id_a), [])
        self.assertEqual(self.store.get_history('ten_b', record_id_a), [])
        for op in (
                lambda: self.store.renew_record(
                    'ten_b', record_id_a, new_expiry_date=_d(30),
                    actor='synthetic@example.invalid'),
                lambda: self.store.suspend_record('ten_b', record_id_a),
                lambda: self.store.set_status('ten_b', record_id_a, 'revoked'),
        ):
            with self.assertRaises(TrainingRecordNotFoundError):
                op()
        self.assertEqual(self.store.get_record('ten_a', record_id_a)['revision'], 1)
        self.assertEqual(self.store.get_record('ten_a', record_id_a)['expiry_date'], _d(30))

        # History filters/pagination/aliases validation.
        self.store.renew_record('ten_a', record_id_a, new_expiry_date=_d(60),
                                actor='synthetic@example.invalid')
        self.store.suspend_record('ten_a', record_id_a,
                                  actor='synthetic@example.invalid')
        history = self.store.list_history('ten_a')
        self.assertEqual([row['action'] for row in history],
                         ['created', 'renewed', 'status_changed'])
        self.assertEqual(self.store.list_events(
            'ten_a', record_id_a, action='renewed')[0]['action'], 'renewed')
        self.assertEqual(self.store.list_audit(
            'ten_a', record_id_a, limit=1, offset=1)[0]['action'], 'renewed')
        self.assertEqual(self.store.get_history(
            'ten_a', record_id_a, action='status_changed')[0]['detail']['status'],
            'suspended')
        for op in (
                lambda: self.store.list_history('ten_a', action='bad'),
                lambda: self.store.list_history('ten_a', limit=0),
                lambda: self.store.list_history('ten_a', offset=-1),
                lambda: self.store.list_history('ten_a', 'bad-id'),
        ):
            with self.assertRaises(TrainingRecordValidationError):
                op()

        # Per-tenant limit is enforced with no partial row/event.
        limited = PilotTrainingRecordRegistry(
            ':memory:', now=lambda: T0, max_records_per_tenant=1,
            id_generator=lambda prefix: next(self.ids))
        limited.create_record(
            'ten_limit', person_label='Example Limit One',
            course_type_label='Example Limit Course',
            issuer_label='Example Limit Issuer', issued_date=_d(-1),
            expiry_date=_d(1), actor='synthetic@example.invalid')
        with self.assertRaises(TrainingRecordLimitError) as ctx:
            limited.create_record(
                'ten_limit', person_label='Example Limit Two',
                course_type_label='Example Limit Course',
                issuer_label='Example Limit Issuer', issued_date=_d(-1),
                expiry_date=_d(1), actor='synthetic@example.invalid')
        self.assertEqual((ctx.exception.status, ctx.exception.code),
                         (409, 'training_record_limit_reached'))
        self.assertEqual(str(ctx.exception),
                         'Training record limit reached for this tenant')
        self.assertEqual(len(limited.list_records('ten_limit')), 1)
        self.assertEqual(len(limited.list_history('ten_limit')), 1)

    def test_persistence_reopen_triggers_schema_and_pure_import_hygiene(self):
        raw_path = self.root / 'durable' / 'training.sqlite3'
        store = PilotTrainingRecordRegistry(
            raw_path, now=lambda: T0,
            id_generator=lambda prefix: next(self.ids))
        created = store.create_record(
            'ten_a', person_label='Example Durable Person',
            course_type_label='Example Durable Course',
            issuer_label='Example Durable Issuer', issued_date=_d(-10),
            expiry_date=_d(10), actor='synthetic@example.invalid')
        record_id = created['training_record_id']
        renewed = store.renew_record(
            'ten_a', record_id, new_expiry_date=_d(40),
            actor='synthetic@example.invalid', at=T0 + 10)
        store.suspend_record('ten_a', record_id,
                             actor='synthetic@example.invalid', at=T0 + 20)
        revoked_extra = store.create_record(
            'ten_b', person_label='Example Durable Revoked',
            course_type_label='Example Durable Course',
            issuer_label='Example Durable Issuer', issued_date=_d(-10),
            expiry_date=_d(10), actor='synthetic@example.invalid')
        store.revoke_record('ten_b', revoked_extra['training_record_id'],
                            actor='synthetic@example.invalid', at=T0 + 20)
        store.close()
        self.assertEqual(stat.S_IMODE(raw_path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(raw_path.parent.stat().st_mode), 0o700)
        with sqlite3.connect(raw_path) as db:
            columns = {row[1] for row in db.execute(
                f'PRAGMA table_info({TRAINING_RECORDS_TABLE})')}
            event_columns = {row[1] for row in db.execute(
                f'PRAGMA table_info({TRAINING_EVENTS_TABLE})')}
            triggers = {row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='trigger'")}
            raw_bytes = raw_path.read_bytes()
        self.assertIn('person_key', columns)
        self.assertIn('course_type_key', columns)
        self.assertIn('issuer_key', columns)
        self.assertIn('renewal_count', columns)
        self.assertIn('detail', event_columns)
        self.assertTrue({
            'trg_pilot_training_records_no_delete',
            'trg_pilot_training_records_immutable',
            'trg_pilot_training_records_revoked_terminal',
            'trg_pilot_training_records_status_transition',
            'trg_pilot_training_records_expiry_renewal',
            'trg_pilot_training_records_status_metadata',
            'trg_pilot_training_records_renewal_metadata',
            'trg_pilot_training_events_no_update',
            'trg_pilot_training_events_no_delete',
        } <= triggers)
        forbidden_column_fragments = (
            'email', 'phone', 'address', 'password', 'token', 'secret',
            'pan', 'card', 'payment', 'customer', 'price', 'cost', 'license',
            'licence_number', 'national', 'birth', 'passport')
        lowered = {column.lower() for column in columns | event_columns}
        for fragment in forbidden_column_fragments:
            self.assertFalse(any(fragment in column for column in lowered),
                             fragment)
        self.assertNotIn(SECRET_MARKER.encode(), raw_bytes)

        # SQLite triggers enforce immutability/append-only/legal transitions.
        with sqlite3.connect(raw_path) as db:
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(f'DELETE FROM {TRAINING_RECORDS_TABLE}')
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    f'UPDATE {TRAINING_RECORDS_TABLE} SET person_label=?'
                    ' WHERE training_record_id=?', ('Tampered', record_id))
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    f'UPDATE {TRAINING_RECORDS_TABLE} SET expiry_date=?'
                    ' WHERE training_record_id=?', (_d(1), record_id))
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    f'UPDATE {TRAINING_RECORDS_TABLE} SET raw_status=?'
                    ' WHERE training_record_id=?', ('revoked', record_id))
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    f'UPDATE {TRAINING_RECORDS_TABLE} SET raw_status=?,'
                    ' revision=revision+1, status_changed_by=?,'
                    ' status_changed_at=? WHERE training_record_id=?',
                    ('active', 'x', _iso(T0),
                     revoked_extra['training_record_id']))
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(f'DELETE FROM {TRAINING_EVENTS_TABLE}')
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    f'UPDATE {TRAINING_EVENTS_TABLE} SET actor=?', ('x',))

        reopened = PilotTrainingRecordRegistry(raw_path, now=lambda: T0)
        try:
            got = reopened.get_record('ten_a', record_id)
            self.assertEqual((got['renewal_count'], got['expiry_date'],
                              got['status'], got['revision']),
                             (1, _d(40), 'suspended', 3))
            self.assertEqual([row['action'] for row in reopened.list_history('ten_a')],
                             ['created', 'renewed', 'status_changed'])
            # Same id allocation collision retries then succeeds.
            collision_ids = iter([record_id, record_id, 'trn_' + 'a' * 24])
            colliding = PilotTrainingRecordRegistry(
                ':memory:', now=lambda: T0,
                id_generator=lambda prefix: next(collision_ids))
            first = colliding.create_record(
                'ten_c', person_label='Example Collision One',
                course_type_label='Example Collision Course',
                issuer_label='Example Collision Issuer', issued_date=_d(-1),
                expiry_date=_d(1), actor='synthetic@example.invalid')
            # Force next id to be a used id then a fresh id by generator;
            # because tenant differs, same id is allowed independently.
            second = colliding.create_record(
                'ten_c', person_label='Example Collision Two',
                course_type_label='Example Collision Course',
                issuer_label='Example Collision Issuer', issued_date=_d(-1),
                expiry_date=_d(1), actor='synthetic@example.invalid')
            self.assertNotEqual(first['training_record_id'],
                                second['training_record_id'])
            exhausted = PilotTrainingRecordRegistry(
                ':memory:', now=lambda: T0,
                id_generator=lambda prefix: 'trn_' + 'f' * 24)
            exhausted.create_record(
                'ten_e', person_label='Example Exhausted One',
                course_type_label='Example Course', issuer_label='Example Issuer',
                issued_date=_d(-1), expiry_date=_d(1),
                actor='synthetic@example.invalid')
            with self.assertRaises(TrainingRecordStorageError):
                exhausted.create_record(
                    'ten_e', person_label='Example Exhausted Two',
                    course_type_label='Example Course', issuer_label='Example Issuer',
                    issued_date=_d(-1), expiry_date=_d(1),
                    actor='synthetic@example.invalid')
            # Bad generator fails closed with fixed validation error.
            bad_gen = PilotTrainingRecordRegistry(
                ':memory:', now=lambda: T0,
                id_generator=lambda prefix: 'bad-id')
            with self.assertRaises(TrainingRecordValidationError):
                bad_gen.create_record(
                    'ten_e', person_label='Example Bad Gen',
                    course_type_label='Example Course', issuer_label='Example Issuer',
                    issued_date=_d(-1), expiry_date=_d(1),
                    actor='synthetic@example.invalid')
            bad_clock = PilotTrainingRecordRegistry(
                ':memory:', id_generator=lambda prefix: 'trn_' + 'b' * 24)
            bad_clock._now = lambda: 1 / 0
            with self.assertRaises(TrainingRecordValidationError):
                bad_clock.create_record(
                    'ten_e', person_label='Example Bad Clock Write',
                    course_type_label='Example Course', issuer_label='Example Issuer',
                    issued_date=_d(-1), expiry_date=_d(1),
                    actor='synthetic@example.invalid')
            bad_clock._now = lambda: T0
            with self.assertRaises(TrainingRecordValidationError):
                bad_clock.list_records('ten_e', at='bad-at')
        finally:
            reopened.close()

        # Pure-stdlib/SQLite imports only; no network/email/provider hooks.
        source = Path(training_mod.__file__).read_text(encoding='utf-8')
        tree = ast.parse(source)
        imports = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports.update(alias.name.split('.')[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imports.add(node.module.split('.')[0])
        self.assertTrue(imports <= {
            '__future__', 'datetime', 'json', 'math', 'pathlib', 're', 'secrets',
            'sqlite3', 'threading', 'time', 'unicodedata', 'tenant_auth'},
            imports)
        for forbidden in ('socket', 'urllib', 'http', 'smtplib', 'requests',
                          'email'):
            self.assertNotIn(forbidden, imports)
        self.assertNotIn('os.system', source)
        self.assertNotIn('subprocess', source)


if __name__ == '__main__':
    unittest.main()
