"""A458 deterministic synthetic tests for pilot change-freeze registry backend.

Disposable temp SQLite/in-memory fixtures, injected clocks/id generators and
synthetic caller-supplied freeze start/end/reason labels only. No real change
freezes, deployments, releases, customers, emails, secrets, network or
providers are used. Proves record validation/redaction, label-only honesty,
scheduled/active/lifted lifecycle, per-tenant overlap detection, deterministic
is-frozen-at-instant queries from the injected clock, append-only audit events,
queries/filters/pagination, strict tenant isolation, private persistence/
triggers and fixed secret-free errors.
"""
import ast
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from corridor_lifeline import pilot_change_freeze as cf

BASE = datetime(2026, 12, 22, 12, 0, 0, tzinfo=timezone.utc)
TENANT_A = 'ten_a458_alpha'
TENANT_B = 'ten_a458_bravo'
TENANT_C = 'ten_a458_charlie'
ACTOR = 'synthetic-admin-a458'
ACTOR_TWO = 'synthetic-operator-a458'
SECRET_SENTINEL = 'SYNTHETIC-A458-SECRET-9c2e'
SECRET_LABEL = 'sk-SYNTHETICSECRET458b1f'
PII_LABEL = 'person.a458@example.invalid'
URL_LABEL = 'https://example.invalid/freeze'
RECORD_KEYS = {
    'freeze_id', 'tenant_id', 'start_at', 'end_at', 'reason_label', 'status',
    'is_scheduled', 'is_active', 'is_lifted', 'activated_at', 'activated_by',
    'lifted_at', 'lifted_by', 'created_at', 'created_by', 'updated_at',
    'updated_by', 'status_changed_at', 'revision', 'record_source',
    'labels_only', 'change_freeze_enforced', 'deployment_performed',
    'real_change_verified', 'external_calls',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'freeze_id', 'action', 'actor', 'at', 'detail',
}
RECORD_COLUMNS = {
    'tenant_id', 'freeze_id', 'start_at', 'end_at', 'reason_label',
    'reason_key', 'status', 'created_by', 'created_at', 'updated_by',
    'updated_at', 'status_changed_at', 'activated_by', 'activated_at',
    'lifted_by', 'lifted_at', 'revision',
}
EVENT_COLUMNS = {
    'event_id', 'tenant_id', 'freeze_id', 'action', 'actor', 'at', 'detail',
}
FORBIDDEN_COLUMNS = {
    'email', 'phone', 'contact', 'customer', 'address', 'password', 'token',
    'secret', 'price', 'cost', 'currency', 'licence', 'license', 'provider',
    'url', 'free_text', 'deployment_url',
}


class MutableClock:
    def __init__(self, now):
        self.now = now
        self.calls = 0

    def __call__(self):
        self.calls += 1
        return self.now


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat(timespec='microseconds')


def base_kwargs(**overrides):
    kwargs = {
        'start_at': BASE,
        'end_at': BASE + timedelta(minutes=60),
        'reason_label': 'synthetic freeze reason one',
        'actor': ACTOR,
        'at': None,
        'freeze_id': None,
    }
    kwargs.update(overrides)
    return kwargs


class ChangeFreezeBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / 'freezes.sqlite3'
        self.clock = MutableClock(BASE)
        self._sequence = 0

        def next_id(prefix):
            self._sequence += 1
            return prefix + '%024x' % self._sequence

        self.registry = cf.PilotChangeFreezeRegistry(
            self.path, now=self.clock, id_generator=next_id)
        self.addCleanup(self.registry.close)

    def advance(self, seconds=1):
        self.clock.now += timedelta(seconds=seconds)

    def create(self, tenant=TENANT_A, *, registry=None, start=0, end=60,
               **overrides):
        kwargs = base_kwargs(
            start_at=BASE + timedelta(minutes=start),
            end_at=BASE + timedelta(minutes=end))
        kwargs.update(overrides)
        return (registry or self.registry).create_freeze(tenant, **kwargs)


class ChangeFreezeCreationTests(ChangeFreezeBase):
    def test_create_fields_events_defaults_constants_aliases(self):
        self.assertEqual(cf.RECORDS_TABLE, 'pilot_change_freeze')
        self.assertEqual(cf.EVENTS_TABLE, 'pilot_change_freeze_events')
        self.assertEqual(cf.FREEZE_ID_PREFIX, 'cfz_')
        self.assertEqual(cf.FREEZE_ID_PATTERN, r'^cfz_[0-9a-f]{24}$')
        self.assertEqual(cf.STATUSES, ('scheduled', 'active', 'lifted'))
        self.assertEqual(cf.EVENT_ACTIONS, ('created', 'activated', 'lifted'))
        self.assertEqual(cf.LEGAL_TRANSITIONS, {
            'scheduled': ('active', 'lifted'),
            'active': ('lifted',),
            'lifted': (),
        })
        self.assertEqual(cf.RECORD_SOURCE, 'caller_supplied_synthetic')
        self.assertEqual(cf.REDACTED, '[REDACTED]')
        self.assertEqual(cf.DEFAULT_MAX_FREEZES_PER_TENANT, 5000)
        self.assertEqual(cf.HARD_MAX_FREEZES_PER_TENANT, 20000)
        self.assertIn('Synthetic caller-supplied', cf.LABEL_ONLY_NOTICE)
        self.assertIn('not a real', cf.LABEL_ONLY_NOTICE)
        self.assertIn('NOT YET READY FOR PILOTS', cf.__doc__)
        self.assertIn('labels only', cf.__doc__.lower())
        self.assertIs(cf.ChangeFreezeRegistry, cf.PilotChangeFreezeRegistry)
        self.assertIs(cf.PilotChangeFreezeStore, cf.PilotChangeFreezeRegistry)
        self.assertIs(cf.ChangeFreezeStore, cf.PilotChangeFreezeRegistry)
        for name in (
                'PilotChangeFreezeRegistry', 'ChangeFreezeRegistry',
                'PilotChangeFreezeStore', 'ChangeFreezeStore'):
            self.assertIn(name, cf.__all__)
        self.assertIn('freeze_windows_overlap', cf.__all__)

        record = self.registry.create_freeze(
            TENANT_A,
            start_at='2026-12-22T20:00:00+08:00',
            end_at='2026-12-22T13:00:00Z',
            reason_label='  synthetic freeze reason one  ')
        self.assertEqual(set(record), RECORD_KEYS)
        self.assertEqual(record, {
            'freeze_id': 'cfz_' + '0' * 23 + '1',
            'tenant_id': TENANT_A,
            'start_at': iso(BASE),
            'end_at': iso(BASE + timedelta(minutes=60)),
            'reason_label': 'synthetic freeze reason one',
            'status': 'scheduled',
            'is_scheduled': True,
            'is_active': False,
            'is_lifted': False,
            'activated_at': None,
            'activated_by': None,
            'lifted_at': None,
            'lifted_by': None,
            'created_at': iso(BASE),
            'created_by': 'system',
            'updated_at': iso(BASE),
            'updated_by': 'system',
            'status_changed_at': iso(BASE),
            'revision': 1,
            'record_source': cf.RECORD_SOURCE,
            'labels_only': True,
            'change_freeze_enforced': False,
            'deployment_performed': False,
            'real_change_verified': False,
            'external_calls': 0,
        })
        self.assertEqual(
            self.registry.get_freeze(TENANT_A, record['freeze_id']), record)
        events = self.registry.list_events(TENANT_A)
        self.assertEqual(events, {
            'items': [{
                'event_id': 1,
                'tenant_id': TENANT_A,
                'freeze_id': record['freeze_id'],
                'action': 'created',
                'actor': 'system',
                'at': iso(BASE),
                'detail': {
                    'start_at': iso(BASE),
                    'end_at': iso(BASE + timedelta(minutes=60)),
                    'reason_label': 'synthetic freeze reason one',
                    'status': 'scheduled',
                    'revision': 1,
                    'record_source': cf.RECORD_SOURCE,
                },
            }],
            'count': 1,
        })
        self.assertEqual(set(events['items'][0]), EVENT_KEYS)

        explicit = self.create(
            start=120, end=180, freeze_id='cfz_' + 'a' * 24,
            actor=ACTOR, at=BASE + timedelta(seconds=5))
        self.assertEqual(explicit['freeze_id'], 'cfz_' + 'a' * 24)
        self.assertEqual(explicit['created_by'], ACTOR)
        self.assertEqual(explicit['updated_by'], ACTOR)
        self.assertEqual(explicit['created_at'], iso(BASE + timedelta(seconds=5)))
        self.assertEqual(explicit['status'], 'scheduled')


class ChangeFreezeValidationTests(ChangeFreezeBase):
    def test_create_validation_redaction_errors_no_mutation(self):
        created = self.create()
        before_record = self.registry.get_freeze(
            TENANT_A, created['freeze_id'])
        before_list = self.registry.list_freezes(TENANT_A)
        before_events = self.registry.list_events(TENANT_A)

        for bad in (None, '', '   ', 3, ' bad', 'bad tenant',
                    'tenant\nname', 'x' * 201):
            with self.subTest(bad_tenant=bad):
                with self.assertRaises(cf.ChangeFreezeValidationError):
                    self.create(tenant=bad, start=120, end=180)
        for bad, exc_type in (
                ('token=abc123456', cf.ChangeFreezeSecretError),
                (SECRET_LABEL, cf.ChangeFreezeSecretError),
                (PII_LABEL, cf.ChangeFreezePIIError),
                (URL_LABEL, cf.ChangeFreezePIIError)):
            with self.subTest(bad_tenant_secret=bad):
                with self.assertRaises(exc_type) as caught:
                    self.create(tenant=bad, start=120, end=180)
                self.assertNotIn(bad, str(caught.exception))
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))

        for bad_start, bad_end, needle in (
                (datetime(2026, 12, 22, 12, 0, 0),
                 BASE + timedelta(minutes=60), 'start_at'),
                ('not-a-time', BASE + timedelta(minutes=60), 'start_at'),
                (None, BASE + timedelta(minutes=60), 'start_at'),
                (True, BASE + timedelta(minutes=60), 'start_at'),
                (object(), BASE + timedelta(minutes=60), 'start_at'),
                (BASE, datetime(2026, 12, 22, 13, 0, 0), 'end_at'),
                (BASE, 'not-a-time', 'end_at'),
                (BASE, None, 'end_at'),
                (BASE, False, 'end_at'),
                (BASE, BASE, 'end_at must be after start_at'),
                (BASE + timedelta(minutes=60), BASE,
                 'end_at must be after start_at')):
            with self.subTest(bad_window=(bad_start, bad_end)):
                with self.assertRaises(
                        cf.ChangeFreezeValidationError) as caught:
                    self.create(
                        start=240, end=300, start_at=bad_start,
                        end_at=bad_end)
                self.assertIn(needle, str(caught.exception))

        for bad in (None, '', '   ', 123, 'bad\nreason', 'x' * 161,
                    '\ud800'):
            with self.subTest(bad_reason=bad):
                with self.assertRaises(cf.ChangeFreezeValidationError) as caught:
                    self.create(start=240, end=300, reason_label=bad)
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad, exc_type in (
                ('token=' + SECRET_SENTINEL, cf.ChangeFreezeSecretError),
                (SECRET_LABEL, cf.ChangeFreezeSecretError),
                (PII_LABEL, cf.ChangeFreezePIIError),
                ('+61 400 000 000', cf.ChangeFreezePIIError),
                (URL_LABEL, cf.ChangeFreezePIIError)):
            with self.subTest(bad_reason_secret=bad):
                with self.assertRaises(exc_type) as caught:
                    self.create(start=240, end=300, reason_label=bad)
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
                self.assertNotIn(bad, str(caught.exception))

        for bad_actor in (3, 'bad\nactor', 'x' * 255, '\ud800'):
            with self.assertRaises(cf.ChangeFreezeValidationError):
                self.create(start=240, end=300, actor=bad_actor)
        for index, sensitive_actor in enumerate(
                (PII_LABEL, SECRET_LABEL, 'secret=' + SECRET_SENTINEL)):
            redacted = self.create(
                start=240 + index * 60, end=300 + index * 60,
                actor=sensitive_actor)
            self.assertEqual(redacted['created_by'], '[REDACTED]')
            self.assertEqual(redacted['updated_by'], '[REDACTED]')
            events = self.registry.list_events(
                TENANT_A, freeze_id=redacted['freeze_id'])['items']
            self.assertEqual(events[0]['actor'], '[REDACTED]')
            self.assertNotIn(sensitive_actor, json.dumps(events))

        for bad_id in ('', 'cfz_bad', 'cfz_' + 'g' * 24,
                       'cfz_' + '0' * 23, 3, True, SECRET_LABEL):
            with self.subTest(bad_id=bad_id):
                with self.assertRaises(cf.ChangeFreezeValidationError) as caught:
                    self.create(start=420, end=480, freeze_id=bad_id)
                self.assertNotIn(SECRET_LABEL, str(caught.exception))

        duplicate = self.create(start=420, end=480, freeze_id='cfz_' + 'b' * 24)
        with self.assertRaises(cf.ChangeFreezeConflictError) as caught:
            self.create(start=540, end=600, freeze_id=duplicate['freeze_id'])
        self.assertEqual(str(caught.exception),
                         'Change freeze window already exists')
        self.assertEqual(
            self.registry.get_freeze(TENANT_A, duplicate['freeze_id']),
            duplicate)
        self.assertEqual(
            self.registry.list_events(
                TENANT_A, freeze_id=duplicate['freeze_id'])['count'], 1)

        for bad_at in (datetime(2026, 12, 22, 12, 0, 0), 'not-a-time',
                       float('nan'), float('inf'), True, object()):
            with self.subTest(bad_at=bad_at):
                with self.assertRaises(
                        cf.ChangeFreezeValidationError) as caught:
                    self.create(start=660, end=720, at=bad_at)
                self.assertEqual(
                    str(caught.exception),
                    'at must be a timezone-aware timestamp')

        for bad_limit, bad_offset in ((0, 0), (501, 0), (True, 0),
                                      (1, -1), (1, 100001), (1.0, 0),
                                      ('1', 0), (1, True)):
            with self.assertRaises(cf.ChangeFreezeValidationError):
                self.registry.list_freezes(
                    TENANT_A, limit=bad_limit, offset=bad_offset)
        for bad_status in ('paused', 'Active', '', None, 1):
            if bad_status is None:
                continue
            with self.assertRaises(cf.ChangeFreezeValidationError):
                self.registry.list_freezes(TENANT_A, status=bad_status)
        for bad_action in ('closed', 'Created', '', None, 1):
            if bad_action is None:
                continue
            with self.assertRaises(cf.ChangeFreezeValidationError):
                self.registry.list_events(TENANT_A, action=bad_action)
        with self.assertRaises(cf.ChangeFreezeValidationError):
            self.registry.list_events(TENANT_A, freeze_id='bad')
        with self.assertRaises(cf.ChangeFreezeValidationError):
            self.registry.find_overlaps(
                TENANT_A, start_at=BASE, end_at=BASE)
        with self.assertRaises(cf.ChangeFreezeValidationError):
            self.registry.find_overlaps(
                TENANT_A, start_at=datetime(2026, 12, 22, 12, 0, 0),
                end_at=BASE + timedelta(minutes=1))
        with self.assertRaises(cf.ChangeFreezeValidationError):
            self.registry.is_frozen_at(TENANT_A, active_only=1)
        with self.assertRaises(cf.ChangeFreezeValidationError):
            self.registry.is_frozen_at(PII_LABEL)
        with self.assertRaises(cf.ChangeFreezeValidationError):
            self.registry.is_frozen_at(
                TENANT_A, at=datetime(2026, 12, 22, 12, 0, 0))

        for extra_method in (
                lambda: self.create(start=660, end=720,
                                    deployment_performed=True),
                lambda: self.registry.activate_freeze(
                    TENANT_A, created['freeze_id'], status='active'),
                lambda: self.registry.lift_freeze(
                    TENANT_A, created['freeze_id'], enforced=True)):
            with self.assertRaises(cf.ChangeFreezeValidationError) as caught:
                extra_method()
            self.assertEqual(str(caught.exception),
                             'Unsupported fields are not accepted')

        self.assertEqual(
            self.registry.get_freeze(TENANT_A, created['freeze_id']),
            before_record)
        self.assertEqual(self.registry.list_freezes(TENANT_A)['count'],
                         before_list['count'] + 4)
        self.assertEqual(
            self.registry.list_events(
                TENANT_A, freeze_id=created['freeze_id'])['count'],
            before_events['count'])

        for raise_clock in (
                lambda: (_ for _ in ()).throw(RuntimeError(SECRET_SENTINEL)),
                lambda: 'not-a-time',
                lambda: datetime(2026, 12, 22, 12, 0, 0)):
            bad_clock = cf.PilotChangeFreezeRegistry(
                ':memory:', now=raise_clock)
            try:
                with self.assertRaises(cf.ChangeFreezeError) as caught:
                    bad_clock.create_freeze(TENANT_A, **base_kwargs())
                self.assertEqual(str(caught.exception),
                                 'Change freeze clock is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
                explicit = bad_clock.create_freeze(
                    TENANT_A, **base_kwargs(at=BASE))
                self.assertEqual(explicit['created_at'], iso(BASE))
            finally:
                bad_clock.close()


class ChangeFreezeOverlapTests(ChangeFreezeBase):
    def _assert_rejected_overlap(self, start, end, tenant=TENANT_A):
        before_records = self.registry.list_freezes(TENANT_A)
        before_events = self.registry.list_events(TENANT_A)
        with self.assertRaises(cf.ChangeFreezeConflictError) as caught:
            self.create(tenant=tenant, start=start, end=end)
        self.assertEqual(
            str(caught.exception),
            'Change freeze window overlaps an existing window for this tenant')
        self.assertEqual(self.registry.list_freezes(TENANT_A), before_records)
        self.assertEqual(self.registry.list_events(TENANT_A), before_events)

    def test_overlap_rejection_touching_lifted_cross_tenant_and_helper(self):
        first = self.create(start=0, end=60)
        self.assertEqual(self.registry.find_overlaps(
            TENANT_A, start_at=BASE - timedelta(minutes=60),
            end_at=BASE)['items'], [])
        # Overlap probes against [BASE, BASE+60m): all rejected atomically.
        for bad_start, bad_end in ((30, 90), (-30, 30), (10, 20),
                                   (-10, 70), (0, 60), (59, 61)):
            with self.subTest(overlap=(bad_start, bad_end)):
                self._assert_rejected_overlap(bad_start, bad_end)
        self.assertEqual(self.registry.list_freezes(TENANT_A)['count'], 1)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 1)

        # Touching endpoints are allowed (half-open windows) both sides.
        before = self.create(start=-60, end=0)
        after = self.create(start=60, end=120)
        self.assertEqual(before['status'], 'scheduled')
        self.assertEqual(after['status'], 'scheduled')
        lifted = self.create(start=120, end=180)
        lifted = self.registry.lift_freeze(
            TENANT_A, lifted['freeze_id'], at=BASE + timedelta(seconds=1))
        self.assertEqual(lifted['status'], 'lifted')
        replacement = self.create(start=120, end=180)
        self.assertEqual(replacement['status'], 'scheduled')
        contender = self.create(start=180, end=240)
        self.assertEqual(contender['status'], 'scheduled')
        # Cross-tenant overlap is isolated and allowed.
        other = self.create(
            tenant=TENANT_B, start=0, end=60,
            reason_label='synthetic bravo freeze')
        self.assertEqual(other['tenant_id'], TENANT_B)

        overlaps = self.registry.find_overlaps(
            TENANT_A, start_at=BASE,
            end_at=BASE + timedelta(minutes=130))
        self.assertEqual(
            [item['freeze_id'] for item in overlaps['items']],
            [first['freeze_id'], after['freeze_id'],
             replacement['freeze_id']])
        self.assertEqual(overlaps['count'], 3)
        self.assertNotIn(lifted['freeze_id'],
                         [item['freeze_id'] for item in overlaps['items']])
        self.assertNotIn(other['freeze_id'],
                         [item['freeze_id'] for item in overlaps['items']])
        edge = self.registry.find_overlaps(
            TENANT_A, start_at=BASE - timedelta(minutes=60),
            end_at=BASE)
        self.assertEqual(
            [item['freeze_id'] for item in edge['items']],
            [before['freeze_id']])
        self.assertEqual(
            [item['freeze_id'] for item in self.registry.find_overlaps(
                TENANT_B, start_at=BASE, end_at=BASE + timedelta(minutes=1)
            )['items']],
            [other['freeze_id']])

        # Pure overlap helper mirrors store semantics and validation.
        a = self.create(start=600, end=660,
                        reason_label='synthetic pure helper a')
        b = self.create(start=660, end=720,
                        reason_label='synthetic pure helper b')
        self.assertFalse(cf.freeze_windows_overlap(a, b))
        self.assertFalse(cf.freeze_windows_overlap(a, dict(other)))
        lifted_copy = dict(a, status='lifted')
        self.assertFalse(cf.freeze_windows_overlap(lifted_copy, a))
        overlapping_copy = dict(a, start_at=iso(BASE + timedelta(minutes=630)))
        self.assertTrue(cf.freeze_windows_overlap(a, overlapping_copy))
        nested = dict(a, start_at=iso(BASE + timedelta(minutes=610)),
                      end_at=iso(BASE + timedelta(minutes=620)))
        self.assertTrue(cf.freeze_windows_overlap(a, nested))
        self.assertTrue(cf.freeze_windows_overlap(b, dict(
            b, start_at=iso(BASE + timedelta(minutes=650)),
            end_at=iso(BASE + timedelta(minutes=670)))))
        for bad in ('not-a-mapping', {}, dict(a, status='paused')):
            with self.assertRaises(cf.ChangeFreezeValidationError):
                cf.freeze_windows_overlap(a, bad)
        with self.assertRaises(cf.ChangeFreezeValidationError):
            cf.freeze_windows_overlap('bad', a)


class ChangeFreezeLifecycleTests(ChangeFreezeBase):
    def test_lifecycle_events_clock_errors_and_tenant_isolation(self):
        created = self.create(start=0, end=60)
        activated = self.registry.activate_freeze(
            TENANT_A, created['freeze_id'], actor=ACTOR_TWO,
            at=BASE + timedelta(seconds=30))
        self.assertEqual(activated, dict(
            created,
            status='active',
            is_scheduled=False,
            is_active=True,
            activated_at=iso(BASE + timedelta(seconds=30)),
            activated_by=ACTOR_TWO,
            updated_at=iso(BASE + timedelta(seconds=30)),
            updated_by=ACTOR_TWO,
            status_changed_at=iso(BASE + timedelta(seconds=30)),
            revision=2))
        self.assertEqual(self.registry.list_events(
            TENANT_A, freeze_id=created['freeze_id']), {
            'items': [
                {'event_id': 1, 'tenant_id': TENANT_A,
                 'freeze_id': created['freeze_id'], 'action': 'created',
                 'actor': ACTOR, 'at': iso(BASE),
                 'detail': {
                     'start_at': iso(BASE),
                     'end_at': iso(BASE + timedelta(minutes=60)),
                     'reason_label': 'synthetic freeze reason one',
                     'status': 'scheduled', 'revision': 1,
                     'record_source': cf.RECORD_SOURCE}},
                {'event_id': 2, 'tenant_id': TENANT_A,
                 'freeze_id': created['freeze_id'], 'action': 'activated',
                 'actor': ACTOR_TWO,
                 'at': iso(BASE + timedelta(seconds=30)),
                 'detail': {
                     'from_status': 'scheduled', 'to_status': 'active',
                     'revision': 2}},
            ],
            'count': 2,
        })

        lifted = self.registry.lift_freeze(
            TENANT_A, created['freeze_id'], actor=ACTOR,
            at=BASE + timedelta(seconds=120))
        self.assertEqual(lifted, dict(
            activated,
            status='lifted',
            is_active=False,
            is_lifted=True,
            lifted_at=iso(BASE + timedelta(seconds=120)),
            lifted_by=ACTOR,
            updated_at=iso(BASE + timedelta(seconds=120)),
            updated_by=ACTOR,
            status_changed_at=iso(BASE + timedelta(seconds=120)),
            revision=3))
        events = self.registry.list_events(
            TENANT_A, freeze_id=created['freeze_id'])
        self.assertEqual(events['count'], 3)
        self.assertEqual(events['items'][-1]['action'], 'lifted')
        self.assertEqual(events['items'][-1]['detail'], {
            'from_status': 'active', 'to_status': 'lifted', 'revision': 3})

        # Illegal same/terminal transitions fail without mutation.
        snapshot = self.registry.get_freeze(TENANT_A, created['freeze_id'])
        for action in (
                lambda: self.registry.activate_freeze(
                    TENANT_A, created['freeze_id']),
                lambda: self.registry.lift_freeze(
                    TENANT_A, created['freeze_id'])):
            with self.assertRaises(cf.ChangeFreezeStateError) as caught:
                action()
            self.assertEqual(str(caught.exception),
                             'Invalid change freeze status transition')
        self.assertEqual(self.registry.get_freeze(
            TENANT_A, created['freeze_id']), snapshot)
        self.assertEqual(self.registry.list_events(
            TENANT_A, freeze_id=created['freeze_id'])['count'], 3)

        active_window = self.create(start=120, end=180)
        active = self.registry.activate_freeze(
            TENANT_A, active_window['freeze_id'], at=BASE + timedelta(seconds=1))
        with self.assertRaises(cf.ChangeFreezeStateError):
            self.registry.activate_freeze(
                TENANT_A, active_window['freeze_id'],
                at=BASE + timedelta(seconds=2))
        self.assertEqual(self.registry.get_freeze(
            TENANT_A, active_window['freeze_id']), active)

        direct_lift_window = self.create(start=240, end=300)
        direct_lifted = self.registry.lift_freeze(
            TENANT_A, direct_lift_window['freeze_id'],
            at=BASE + timedelta(seconds=1))
        self.assertEqual(direct_lifted['status'], 'lifted')
        self.assertIsNone(direct_lifted['activated_at'])
        self.assertIsNone(direct_lifted['activated_by'])
        self.assertEqual(direct_lifted['revision'], 2)
        direct_events = self.registry.list_events(
            TENANT_A, freeze_id=direct_lift_window['freeze_id'])
        self.assertEqual(direct_events['items'][-1]['detail'], {
            'from_status': 'scheduled', 'to_status': 'lifted',
            'revision': 2})
        self.assertEqual(direct_events['count'], 2)

        # Monotonic clock rule rejects earlier timestamps without mutation.
        monotonic_window = self.create(start=360, end=420)
        for bad_at, method in (
                (BASE - timedelta(seconds=1),
                 self.registry.activate_freeze),
                (BASE - timedelta(seconds=1),
                 self.registry.lift_freeze)):
            with self.assertRaises(cf.ChangeFreezeStateError) as caught:
                method(TENANT_A, monotonic_window['freeze_id'], at=bad_at)
            self.assertEqual(
                str(caught.exception),
                'Change freeze update time cannot precede the previous update')
        self.assertEqual(self.registry.get_freeze(
            TENANT_A, monotonic_window['freeze_id']), monotonic_window)
        self.assertEqual(self.registry.list_events(
            TENANT_A, freeze_id=monotonic_window['freeze_id'])['count'], 1)
        same_time = self.registry.activate_freeze(
            TENANT_A, monotonic_window['freeze_id'], at=BASE)
        self.assertEqual(same_time['revision'], 2)
        same_time_lift = self.registry.lift_freeze(
            TENANT_A, monotonic_window['freeze_id'], at=BASE)
        self.assertEqual(same_time_lift['revision'], 3)

        # Missing/foreign ids are generic not-found and reveal no ownership.
        self.assertIsNone(self.registry.get_freeze(
            TENANT_B, created['freeze_id']))
        for method in (self.registry.activate_freeze,
                       self.registry.lift_freeze):
            with self.assertRaises(cf.ChangeFreezeNotFoundError) as caught:
                method(TENANT_B, active_window['freeze_id'])
            self.assertEqual(str(caught.exception),
                             'Change freeze window not found')
        missing_id = 'cfz_' + 'f' * 24
        with self.assertRaises(cf.ChangeFreezeNotFoundError):
            self.registry.lift_freeze(TENANT_A, missing_id)
        with self.assertRaises(cf.ChangeFreezeValidationError):
            self.registry.activate_freeze(TENANT_A, 'bad-id')


class ChangeFreezeFrozenQueryTests(ChangeFreezeBase):
    def test_is_frozen_at_deterministic_clock_boundaries_isolation(self):
        start = BASE + timedelta(minutes=60)
        end = BASE + timedelta(minutes=180)
        window = self.create(start=60, end=180)
        self.assertFalse(self.registry.is_frozen_at(
            TENANT_A, at=start - timedelta(microseconds=1)))
        self.assertFalse(self.registry.is_frozen_at(
            TENANT_A, at=BASE + timedelta(minutes=30)))
        self.assertTrue(self.registry.is_frozen_at(TENANT_A, at=start))
        self.assertTrue(self.registry.is_frozen_at(
            TENANT_A, at=start + timedelta(minutes=30)))
        self.assertTrue(self.registry.is_frozen_at(
            TENANT_A, at=end - timedelta(microseconds=1)))
        self.assertFalse(self.registry.is_frozen_at(TENANT_A, at=end))
        self.assertFalse(self.registry.is_frozen_at(
            TENANT_A, at=end + timedelta(minutes=1)))
        # Scheduled window matches interval but active_only excludes it.
        self.assertFalse(self.registry.is_frozen_at(
            TENANT_A, at=start, active_only=True))

        # Injected clock drives at=None deterministically.
        self.clock.now = start + timedelta(minutes=45)
        calls_before = self.clock.calls
        self.assertTrue(self.registry.is_frozen_at(TENANT_A))
        self.assertGreater(self.clock.calls, calls_before)
        # Explicit at overrides the injected clock.
        self.assertFalse(self.registry.is_frozen_at(
            TENANT_A, at=BASE + timedelta(minutes=10)))
        self.clock.now = end
        self.assertFalse(self.registry.is_frozen_at(TENANT_A))

        activated = self.registry.activate_freeze(
            TENANT_A, window['freeze_id'],
            at=BASE + timedelta(minutes=90))
        self.assertEqual(activated['status'], 'active')
        self.assertTrue(self.registry.is_frozen_at(
            TENANT_A, at=start, active_only=True))
        self.assertTrue(self.registry.is_frozen_at(
            TENANT_A, at=start + timedelta(minutes=30), active_only=True))
        self.assertFalse(self.registry.is_frozen_at(
            TENANT_A, at=start - timedelta(seconds=1), active_only=True))
        self.assertFalse(self.registry.is_frozen_at(
            TENANT_A, at=end, active_only=True))

        self.registry.lift_freeze(
            TENANT_A, window['freeze_id'],
            at=BASE + timedelta(minutes=150))
        self.assertFalse(self.registry.is_frozen_at(
            TENANT_A, at=start + timedelta(minutes=30)))
        self.assertFalse(self.registry.is_frozen_at(
            TENANT_A, at=start + timedelta(minutes=30), active_only=True))
        self.assertFalse(self.registry.is_frozen_at(TENANT_A, at=end))

        # Tenant isolation and half-open touching windows across tenants.
        bravo_first = self.create(
            tenant=TENANT_B, start=0, end=60,
            reason_label='synthetic bravo first')
        bravo_second = self.create(
            tenant=TENANT_B, start=60, end=120,
            reason_label='synthetic bravo second')
        self.assertFalse(self.registry.is_frozen_at(
            TENANT_A, at=BASE + timedelta(minutes=30)))
        self.assertTrue(self.registry.is_frozen_at(
            TENANT_B, at=BASE + timedelta(minutes=30)))
        self.assertTrue(self.registry.is_frozen_at(
            TENANT_B, at=BASE + timedelta(minutes=60)))
        self.assertTrue(self.registry.is_frozen_at(
            TENANT_B, at=BASE + timedelta(minutes=90)))
        self.assertFalse(self.registry.is_frozen_at(
            TENANT_B, at=BASE + timedelta(minutes=120)))
        self.assertFalse(self.registry.is_frozen_at(
            TENANT_B, at=BASE - timedelta(seconds=1)))
        self.assertFalse(self.registry.is_frozen_at(
            TENANT_C, at=BASE + timedelta(minutes=30)))
        self.assertTrue(bravo_first['is_scheduled'])
        self.assertTrue(bravo_second['is_scheduled'])

        # Explicit strings/datetimes/epoch seconds are accepted; naive fails.
        self.assertTrue(self.registry.is_frozen_at(
            TENANT_B, at='2026-12-22T12:30:00Z'))
        self.assertTrue(self.registry.is_frozen_at(
            TENANT_B, at=BASE + timedelta(minutes=30)))
        self.assertTrue(self.registry.is_frozen_at(
            TENANT_B, at=(BASE + timedelta(minutes=30)).timestamp()))
        with self.assertRaises(cf.ChangeFreezeValidationError):
            self.registry.is_frozen_at(
                TENANT_B, at=datetime(2026, 12, 22, 12, 30, 0))


class ChangeFreezeQueryTests(ChangeFreezeBase):
    def test_list_freezes_events_filters_pagination_isolation(self):
        # Deterministic windows for A: starts 0, 60, 120, 240; W3 lifted.
        w0 = self.create(start=0, end=60,
                         reason_label='synthetic window zero')
        w60 = self.create(start=60, end=120,
                          reason_label='synthetic window sixty')
        w120 = self.create(start=120, end=180,
                           reason_label='synthetic window one-twenty')
        self.registry.activate_freeze(
            TENANT_A, w60['freeze_id'], at=BASE + timedelta(seconds=1))
        self.registry.lift_freeze(
            TENANT_A, w60['freeze_id'], at=BASE + timedelta(seconds=2))
        w240 = self.create(start=240, end=300,
                           reason_label='synthetic window two-forty')
        w360 = self.create(start=360, end=420,
                           reason_label='synthetic window three-sixty')
        active = self.registry.activate_freeze(
            TENANT_A, w360['freeze_id'], at=BASE + timedelta(seconds=1))
        self.assertEqual(active['status'], 'active')
        self.assertTrue({w0['is_scheduled'], w60['is_lifted'],
                         w120['is_scheduled'], w240['is_scheduled']})

        listed = self.registry.list_freezes(TENANT_A)
        self.assertEqual(
            [item['freeze_id'] for item in listed['items']],
            [w0['freeze_id'], w60['freeze_id'], w120['freeze_id'],
             w240['freeze_id'], w360['freeze_id']])
        self.assertEqual(listed['count'], 5)
        self.assertEqual(
            [item['freeze_id'] for item in self.registry.list_freezes(
                TENANT_A, status='scheduled')['items']],
            [w0['freeze_id'], w120['freeze_id'], w240['freeze_id']])
        self.assertEqual(
            [item['freeze_id'] for item in self.registry.list_freezes(
                TENANT_A, status='active')['items']],
            [w360['freeze_id']])
        self.assertEqual(
            [item['freeze_id'] for item in self.registry.list_freezes(
                TENANT_A, status='lifted')['items']],
            [w60['freeze_id']])
        page_one = self.registry.list_freezes(TENANT_A, limit=2, offset=0)
        page_two = self.registry.list_freezes(TENANT_A, limit=2, offset=2)
        page_three = self.registry.list_freezes(TENANT_A, limit=2, offset=4)
        self.assertEqual(
            [item['freeze_id'] for item in page_one['items']],
            [w0['freeze_id'], w60['freeze_id']])
        self.assertEqual(
            [item['freeze_id'] for item in page_two['items']],
            [w120['freeze_id'], w240['freeze_id']])
        self.assertEqual(
            [item['freeze_id'] for item in page_three['items']],
            [w360['freeze_id']])
        self.assertEqual(
            self.registry.list_freezes(TENANT_A, limit=2, offset=99),
            {'items': [], 'count': 0})

        bravo = self.create(tenant=TENANT_B, start=0, end=60,
                            reason_label='synthetic bravo window')
        self.assertEqual(
            [item['freeze_id'] for item in self.registry.list_freezes(
                TENANT_B)['items']],
            [bravo['freeze_id']])

        events = self.registry.list_events(TENANT_A)
        self.assertEqual(events['count'], 8)
        self.assertEqual(
            [item['action'] for item in events['items']],
            ['created', 'created', 'created', 'activated', 'lifted',
             'created', 'created', 'activated'])
        self.assertEqual(
            [item['freeze_id'] for item in self.registry.list_events(
                TENANT_A, freeze_id=w60['freeze_id'])['items']],
            [w60['freeze_id']] * 3)
        self.assertEqual(
            [item['action'] for item in self.registry.list_events(
                TENANT_A, action='activated')['items']],
            ['activated', 'activated'])
        self.assertEqual(
            [item['freeze_id'] for item in self.registry.list_events(
                TENANT_A, action='lifted')['items']],
            [w60['freeze_id']])
        self.assertEqual(
            [item['event_id'] for item in self.registry.list_events(
                TENANT_A, limit=3, offset=1)['items']],
            [2, 3, 4])
        self.assertEqual(
            self.registry.list_events(TENANT_A, limit=3, offset=99),
            {'items': [], 'count': 0})
        self.assertEqual(self.registry.list_events(
            TENANT_B, freeze_id=bravo['freeze_id'])['count'], 1)
        self.assertEqual(self.registry.list_history(
            TENANT_A, freeze_id=w60['freeze_id']),
            self.registry.list_events(
                TENANT_A, freeze_id=w60['freeze_id']))
        self.assertEqual(self.registry.list_audit(TENANT_A),
                         self.registry.list_events(TENANT_A))
        for event in events['items']:
            self.assertEqual(set(event), EVENT_KEYS)
            self.assertNotIn('reason_key', json.dumps(event))
        self.assertEqual(
            self.registry.list_freezes(TENANT_A)['items'][0], w0)


class ChangeFreezePersistenceGuardTests(ChangeFreezeBase):
    def test_private_persistence_schema_triggers_memory_closed_ast(self):
        created = self.create(start=0, end=60)
        active = self.registry.activate_freeze(
            TENANT_A, created['freeze_id'], actor=ACTOR_TWO,
            at=BASE + timedelta(seconds=30))
        other = self.create(start=60, end=120)
        lifted = self.registry.lift_freeze(
            TENANT_A, other['freeze_id'], at=BASE + timedelta(seconds=40))
        self.assertEqual(oct(self.path.stat().st_mode & 0o777), '0o600')
        self.assertEqual(oct(self.path.parent.stat().st_mode & 0o777), '0o700')

        with sqlite3.connect(str(self.path)) as db:
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0],
                             'ok')
            tables = {row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertTrue({cf.RECORDS_TABLE, cf.EVENTS_TABLE} <= tables)
            columns = {row[1] for row in db.execute(
                'PRAGMA table_info(' + cf.RECORDS_TABLE + ')')}
            self.assertEqual(columns, RECORD_COLUMNS)
            event_columns = {row[1] for row in db.execute(
                'PRAGMA table_info(' + cf.EVENTS_TABLE + ')')}
            self.assertEqual(event_columns, EVENT_COLUMNS)
            self.assertFalse(columns & FORBIDDEN_COLUMNS)
            self.assertFalse(event_columns & FORBIDDEN_COLUMNS)
            triggers = {row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='trigger'")}
            self.assertEqual(triggers, {
                'trg_pilot_change_freeze_no_delete',
                'trg_pilot_change_freeze_lifecycle_only',
                'trg_pilot_change_freeze_events_no_update',
                'trg_pilot_change_freeze_events_no_delete',
            })
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute('DELETE FROM ' + cf.RECORDS_TABLE)
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    'UPDATE ' + cf.RECORDS_TABLE +
                    " SET reason_label='tamper'")
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    'UPDATE ' + cf.RECORDS_TABLE +
                    " SET tenant_id='ten_tamper'")
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    'UPDATE ' + cf.RECORDS_TABLE + " SET status='lifted'")
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute('DELETE FROM ' + cf.EVENTS_TABLE)
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    'UPDATE ' + cf.EVENTS_TABLE + " SET actor='tamper'")
            self.assertEqual(db.execute(
                'SELECT COUNT(*) FROM ' + cf.RECORDS_TABLE).fetchone()[0], 2)
            self.assertEqual(db.execute(
                'SELECT COUNT(*) FROM ' + cf.EVENTS_TABLE).fetchone()[0], 4)

        # Reopen private DB and verify persisted public state + legal lift.
        reopened = cf.PilotChangeFreezeRegistry(
            self.path, now=lambda: BASE + timedelta(minutes=5))
        try:
            fixed = reopened.get_freeze(TENANT_A, created['freeze_id'])
            self.assertEqual(fixed, active)
            self.assertEqual(reopened.list_events(TENANT_A)['count'], 4)
            self.assertEqual(reopened.get_freeze(
                TENANT_A, other['freeze_id']), lifted)
            lifted_reopened = reopened.lift_freeze(
                TENANT_A, created['freeze_id'],
                at=BASE + timedelta(seconds=60))
            self.assertEqual(lifted_reopened['status'], 'lifted')
            self.assertEqual(lifted_reopened['activated_at'],
                             active['activated_at'])
            self.assertEqual(lifted_reopened['revision'], 3)
            self.assertEqual(reopened.list_freezes(TENANT_A)['count'], 2)
        finally:
            reopened.close()

        # Mutable clock is used; explicit later at overrides cleanly.
        self.clock.now = BASE + timedelta(seconds=60)
        later = self.create(start=180, end=240,
                            freeze_id='cfz_' + 'd' * 24)
        self.assertEqual(later['created_at'],
                         iso(BASE + timedelta(seconds=60)))
        explicit_later = self.create(
            start=300, end=360, freeze_id='cfz_' + 'e' * 24,
            at=BASE + timedelta(seconds=300))
        self.assertEqual(explicit_later['created_at'],
                         iso(BASE + timedelta(seconds=300)))

        # In-memory store, idempotent close and closed-store refusal.
        with cf.PilotChangeFreezeRegistry(
                ':memory:', now=lambda: BASE.timestamp()) as memory:
            record = memory.create_freeze(TENANT_A, **base_kwargs())
            self.assertTrue(record['freeze_id'].startswith('cfz_'))
            memory.close()
            memory.close()
            for action in (
                    lambda: memory.get_freeze(
                        TENANT_A, record['freeze_id']),
                    lambda: memory.list_freezes(TENANT_A),
                    lambda: memory.find_overlaps(
                        TENANT_A, start_at=BASE,
                        end_at=BASE + timedelta(minutes=1)),
                    lambda: memory.is_frozen_at(TENANT_A, at=BASE),
                    lambda: memory.list_events(TENANT_A),
                    lambda: memory.create_freeze(
                        TENANT_A, **base_kwargs()),
                    lambda: memory.activate_freeze(
                        TENANT_A, record['freeze_id']),
                    lambda: memory.lift_freeze(
                        TENANT_A, record['freeze_id'])):
                with self.assertRaises(cf.ChangeFreezeStorageError) as caught:
                    action()
                self.assertEqual(
                    str(caught.exception),
                    'Change freeze registry storage unavailable')

        # Path/argument validation uses fixed secret-free storage errors.
        with self.assertRaises(cf.ChangeFreezeValidationError):
            cf.PilotChangeFreezeRegistry(123)
        with self.assertRaises(cf.ChangeFreezeValidationError):
            cf.PilotChangeFreezeRegistry(None)
        with self.assertRaises(cf.ChangeFreezeValidationError):
            cf.PilotChangeFreezeRegistry(self.path, now=3)
        with self.assertRaises(cf.ChangeFreezeValidationError):
            cf.PilotChangeFreezeRegistry(self.path, id_generator=3)
        with self.assertRaises(cf.ChangeFreezeValidationError):
            cf.PilotChangeFreezeRegistry(
                self.path, max_freezes_per_tenant=0)
        with self.assertRaises(cf.ChangeFreezeValidationError):
            cf.PilotChangeFreezeRegistry(
                self.path, max_freezes_per_tenant=20001)
        with self.assertRaises(cf.ChangeFreezeValidationError):
            cf.PilotChangeFreezeRegistry(
                self.path, max_freezes_per_tenant=True)
        for bad_path in (self.root, '', ):
            with self.assertRaises(cf.ChangeFreezeStorageError):
                cf.PilotChangeFreezeRegistry(bad_path)
        symlink = self.root / 'freeze-link.sqlite3'
        symlink.symlink_to(self.root / 'target.sqlite3')
        with self.assertRaises(cf.ChangeFreezeStorageError):
            cf.PilotChangeFreezeRegistry(symlink)
        real_dir = self.root / 'real-dir'
        real_dir.mkdir()
        link_dir = self.root / 'link-dir'
        link_dir.symlink_to(real_dir)
        with self.assertRaises(cf.ChangeFreezeStorageError):
            cf.PilotChangeFreezeRegistry(link_dir / 'nested.sqlite3')
        with self.assertRaises(cf.ChangeFreezeStorageError) as caught:
            cf.PilotChangeFreezeRegistry(
                self.root / 'freeze-link.sqlite3', now=lambda: BASE.timestamp())
        self.assertNotIn(str(self.root), str(caught.exception))

        # AST import guard: stdlib + existing tenant_auth only, no network,
        # provider, deployment or scheduler modules.
        source = Path(cf.__file__).read_text(encoding='utf-8')
        tree = ast.parse(source)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(
                    alias.name.split('.')[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split('.')[0])
        allowed = {
            'collections', 'datetime', 'json', 'math', 'os', 'pathlib', 're',
            'secrets', 'sqlite3', 'threading', 'time', 'unicodedata',
            '__future__', 'tenant_auth'}
        self.assertTrue(imported <= allowed, imported - allowed)
        self.assertIn('tenant_auth', imported)
        self.assertIn('prepare_private_sqlite', source)
        for forbidden in ('socket', 'http', 'urllib', 'requests',
                          'subprocess', 'smtplib', 'openai', 'fastapi',
                          'deploy', 'scheduler'):
            self.assertNotIn(forbidden, imported)


class ChangeFreezeLimitsAndErrorsTests(ChangeFreezeBase):
    def test_cap_id_generation_fixed_errors_and_no_secret_leak(self):
        capped = cf.PilotChangeFreezeRegistry(
            self.root / 'capped.sqlite3', now=self.clock,
            max_freezes_per_tenant=1)
        try:
            first = capped.create_freeze(TENANT_A, **base_kwargs())
            with self.assertRaises(cf.ChangeFreezeLimitError) as caught:
                capped.create_freeze(TENANT_A, **base_kwargs(
                    start_at=BASE + timedelta(minutes=60),
                    end_at=BASE + timedelta(minutes=120)))
            self.assertEqual(
                str(caught.exception),
                'Change freeze window limit reached for this tenant')
            self.assertEqual(capped.list_freezes(TENANT_A)['count'], 1)
            self.assertEqual(capped.get_freeze(
                TENANT_A, first['freeze_id']), first)
            self.assertEqual(capped.list_events(TENANT_A)['count'], 1)
            # Terminal lifted rows still count toward the tenant cap.
            capped.lift_freeze(
                TENANT_A, first['freeze_id'], at=BASE + timedelta(seconds=1))
            with self.assertRaises(cf.ChangeFreezeLimitError):
                capped.create_freeze(TENANT_A, **base_kwargs(
                    start_at=BASE + timedelta(minutes=60),
                    end_at=BASE + timedelta(minutes=120)))
            # Another tenant has its own quota.
            other = capped.create_freeze(TENANT_B, **base_kwargs())
            self.assertEqual(other['tenant_id'], TENANT_B)
        finally:
            capped.close()

        # Deterministic id-generator collision retry and atomic failure.
        sequence = iter([
            'cfz_' + 'a' * 24, 'cfz_' + 'a' * 24, 'cfz_' + 'b' * 24,
            'cfz_' + 'c' * 24,
        ])
        calls = []

        def colliding_generator(prefix):
            value = next(sequence)
            calls.append((prefix, value))
            return value

        retry_registry = cf.PilotChangeFreezeRegistry(
            ':memory:', now=self.clock, id_generator=colliding_generator)
        try:
            one = retry_registry.create_freeze(
                TENANT_A, **base_kwargs())
            two = retry_registry.create_freeze(
                TENANT_A, **base_kwargs(
                    start_at=BASE + timedelta(minutes=60),
                    end_at=BASE + timedelta(minutes=120)))
            self.assertEqual(one['freeze_id'], 'cfz_' + 'a' * 24)
            self.assertEqual(two['freeze_id'], 'cfz_' + 'b' * 24)
            self.assertEqual(len(calls), 3)
            self.assertEqual(retry_registry.list_freezes(
                TENANT_A)['count'], 2)
            self.assertEqual(retry_registry.list_events(
                TENANT_A)['count'], 2)
        finally:
            retry_registry.close()

        constant_registry = cf.PilotChangeFreezeRegistry(
            ':memory:', now=self.clock,
            id_generator=lambda prefix: prefix + '9' * 24)
        try:
            kept = constant_registry.create_freeze(
                TENANT_A, **base_kwargs())
            with self.assertRaises(cf.ChangeFreezeStorageError) as caught:
                constant_registry.create_freeze(
                    TENANT_A, **base_kwargs(
                        start_at=BASE + timedelta(minutes=60),
                        end_at=BASE + timedelta(minutes=120)))
            self.assertEqual(str(caught.exception),
                             'Could not allocate change freeze id')
            self.assertEqual(constant_registry.list_freezes(
                TENANT_A)['count'], 1)
            self.assertEqual(constant_registry.get_freeze(
                TENANT_A, kept['freeze_id']), kept)
            self.assertEqual(constant_registry.list_events(
                TENANT_A)['count'], 1)
        finally:
            constant_registry.close()

        for bad_generator in (
                lambda prefix: 'bad',
                lambda prefix: 'cfz_' + 'g' * 24,
                lambda prefix: 123,
                lambda prefix: (_ for _ in ()).throw(
                    RuntimeError(SECRET_SENTINEL))):
            registry = cf.PilotChangeFreezeRegistry(
                ':memory:', now=lambda: BASE.timestamp(),
                id_generator=bad_generator)
            try:
                with self.assertRaises(cf.ChangeFreezeError) as caught:
                    registry.create_freeze(TENANT_A, **base_kwargs())
                self.assertEqual(str(caught.exception),
                                 'Change freeze id generator is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
                self.assertEqual(registry.list_freezes(
                    TENANT_A)['count'], 0)
                self.assertEqual(registry.list_events(
                    TENANT_A)['count'], 0)
            finally:
                registry.close()

        # Error classes carry fixed codes/status and never echo raw inputs.
        expected_errors = (
            (cf.ChangeFreezeValidationError, 422,
             'change_freeze_validation_error'),
            (cf.ChangeFreezeSecretError, 422, 'change_freeze_secret_error'),
            (cf.ChangeFreezePIIError, 422, 'change_freeze_pii_error'),
            (cf.ChangeFreezeNotFoundError, 404, 'change_freeze_not_found'),
            (cf.ChangeFreezeConflictError, 409, 'change_freeze_conflict'),
            (cf.ChangeFreezeStateError, 409, 'change_freeze_state_error'),
            (cf.ChangeFreezeLimitError, 409, 'change_freeze_limit_error'),
            (cf.ChangeFreezeStorageError, 503,
             'change_freeze_storage_unavailable'),
        )
        for error_type, status, code in expected_errors:
            self.assertEqual(error_type.status, status)
            self.assertEqual(error_type.code, code)
            self.assertTrue(issubclass(error_type, cf.ChangeFreezeError))
        sensitive_values = (
            'token=' + SECRET_SENTINEL, SECRET_LABEL, PII_LABEL,
            URL_LABEL, 'bad tenant with password: ' + SECRET_SENTINEL)
        for bad in sensitive_values:
            with self.assertRaises(cf.ChangeFreezeValidationError) as caught:
                self.create(start=900, end=960, reason_label=bad)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
            self.assertNotIn(bad, str(caught.exception))
            self.assertNotIn(bad, repr(caught.exception))
        for bad in (PII_LABEL, SECRET_LABEL, URL_LABEL):
            with self.assertRaises(cf.ChangeFreezeValidationError) as caught:
                self.registry.is_frozen_at(bad)
            self.assertNotIn(bad, str(caught.exception))
        self.assertEqual(self.registry.list_freezes(TENANT_A)['count'], 0)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 0)


if __name__ == '__main__':
    unittest.main()
