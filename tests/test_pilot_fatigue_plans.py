"""A396 deterministic synthetic tests for tenant fatigue management plans.

Disposable temp SQLite/in-memory fixtures, injected clocks/id generators and
synthetic caller-supplied opaque labels/metadata only. No real people,
medical/legal/regulatory compliance certification, telematics, GPS, provider/
network/email/deployment calls, customers, prices or secrets are used. Proves
tenant fatigue plan definitions (plan/subject/site/rotation labels, subject
kind allowlist, caller-supplied review interval days, effective plan metadata),
draft->active->suspended->archived legal lifecycle with nondecreasing aware UTC
timestamps and milestones, append-only audit events, query filters/pagination,
strict tenant isolation, private persistence/triggers and secret/PII-free
validation.
"""
import ast
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline import pilot_fatigue_plans as fp

BASE = datetime(2026, 12, 22, 0, 0, 0, tzinfo=timezone.utc)
TENANT_A = 'ten_a396_alpha'
TENANT_B = 'ten_a396_bravo'
TENANT_C = 'ten_a396_charlie'
ACTOR = 'synthetic-admin-a396'
ACTOR_TWO = 'synthetic-operator-a396'
ACTOR_THREE = 'synthetic-auditor-a396'
SECRET_SENTINEL = 'SYNTHETIC-A396-SECRET-7a4c'
SECRET_LABEL = 'sk-SYNTHETICSECRET7a4c'
PLAN_KEYS = {
    'plan_id', 'tenant_id', 'plan_label', 'subject_label', 'site_label',
    'rotation_label', 'subject_kind', 'review_interval_days', 'status',
    'is_draft', 'is_active', 'is_suspended', 'is_archived', 'created_at',
    'created_by', 'updated_at', 'updated_by', 'status_changed_at',
    'activated_at', 'suspended_at', 'archived_at', 'revision',
    'record_source', 'caller_supplied_only',
    'legal_regulatory_compliance_claimed', 'telematics_data_used',
    'external_calls',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'plan_id', 'action', 'actor', 'at', 'detail',
}
RECORD_COLUMNS = {
    'tenant_id', 'plan_id', 'plan_label', 'plan_key', 'subject_label',
    'subject_key', 'site_label', 'site_key', 'rotation_label',
    'rotation_key', 'subject_kind', 'review_interval_days', 'status',
    'created_at', 'created_by', 'updated_at', 'updated_by',
    'status_changed_at', 'activated_at', 'suspended_at', 'archived_at',
    'revision',
}
EVENT_COLUMNS = {
    'event_id', 'tenant_id', 'plan_id', 'action', 'actor', 'at', 'detail',
}
FORBIDDEN_KEYS = {
    'contact', 'email', 'phone', 'customer', 'compliance', 'medical',
    'price', 'pricing', 'cost', 'currency', 'notes', 'description', 'title',
    'secret', 'password', 'token', 'gps', 'telematics', 'device_id',
    'provider', 'url', 'tracking', 'asset_id', 'free_text',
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


def base_plan_kwargs(**overrides):
    kwargs = {
        'plan_label': 'plan_alpha',
        'subject_label': 'driver_alpha',
        'site_label': 'site_alpha',
        'rotation_label': 'rotation_4on4',
        'subject_kind': 'driver',
        'review_interval_days': 14,
        'actor': ACTOR,
        'at': None,
        'plan_id': None,
    }
    kwargs.update(overrides)
    return kwargs


def all_dict_keys(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from all_dict_keys(item)
    elif isinstance(value, list):
        for item in value:
            yield from all_dict_keys(item)


class FatiguePlanBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / 'fatigue_plans.sqlite3'
        self.clock = MutableClock(BASE)
        self._sequence = 0

        def next_id(prefix):
            self._sequence += 1
            return prefix + '%024x' % self._sequence

        self.registry = fp.PilotFatiguePlanRegistry(
            self.path, now=self.clock, id_generator=next_id)
        self.addCleanup(self.registry.close)

    def advance(self, seconds=1):
        self.clock.now += timedelta(seconds=seconds)

    def create(self, tenant=TENANT_A, *, registry=None, **overrides):
        return (registry or self.registry).create_plan(
            tenant, **base_plan_kwargs(**overrides))


class FatiguePlanCreationTests(FatiguePlanBase):
    def test_create_fields_events_defaults_conflict_extra_constants(self):
        plan = self.create()
        self.assertEqual(set(plan), PLAN_KEYS)
        self.assertEqual(plan, {
            'plan_id': 'fpl_' + '0' * 23 + '1',
            'tenant_id': TENANT_A,
            'plan_label': 'plan_alpha',
            'subject_label': 'driver_alpha',
            'site_label': 'site_alpha',
            'rotation_label': 'rotation_4on4',
            'subject_kind': 'driver',
            'review_interval_days': 14,
            'status': 'draft',
            'is_draft': True,
            'is_active': False,
            'is_suspended': False,
            'is_archived': False,
            'created_at': iso(BASE),
            'created_by': ACTOR,
            'updated_at': iso(BASE),
            'updated_by': ACTOR,
            'status_changed_at': iso(BASE),
            'activated_at': None,
            'suspended_at': None,
            'archived_at': None,
            'revision': 1,
            'record_source': fp.FATIGUE_PLAN_SOURCE,
            'caller_supplied_only': True,
            'legal_regulatory_compliance_claimed': False,
            'telematics_data_used': False,
            'external_calls': 0,
        })
        self.assertIsInstance(plan['review_interval_days'], int)
        self.assertNotIsInstance(plan['review_interval_days'], bool)
        self.assertIs(plan['caller_supplied_only'], True)
        self.assertIs(plan['legal_regulatory_compliance_claimed'], False)
        self.assertIs(plan['telematics_data_used'], False)
        self.assertEqual(plan['external_calls'], 0)
        pid = plan['plan_id']
        self.assertEqual(self.registry.get_plan(TENANT_A, pid), plan)
        self.assertEqual(self.registry.get_fatigue_plan(TENANT_A, pid), plan)
        self.assertIsNone(self.registry.get_plan(TENANT_A, 'fpl_' + 'f' * 24))
        self.assertEqual(self.registry.list_plans(TENANT_A),
                         {'items': [plan], 'count': 1})
        self.assertEqual(self.registry.list_fatigue_plans(TENANT_A),
                         {'items': [plan], 'count': 1})
        events = self.registry.list_events(TENANT_A)
        self.assertEqual(set(events), {'items', 'count'})
        self.assertEqual(events['count'], 1)
        event = events['items'][0]
        self.assertEqual(set(event), EVENT_KEYS)
        self.assertEqual(event['event_id'], 1)
        self.assertEqual(event['tenant_id'], TENANT_A)
        self.assertEqual(event['plan_id'], pid)
        self.assertEqual(event['action'], 'plan_created')
        self.assertEqual(event['actor'], ACTOR)
        self.assertEqual(event['at'], iso(BASE))
        self.assertEqual(event['detail'], {
            'plan_label': 'plan_alpha',
            'subject_label': 'driver_alpha',
            'site_label': 'site_alpha',
            'rotation_label': 'rotation_4on4',
            'subject_kind': 'driver',
            'review_interval_days': 14,
            'status': 'draft',
            'revision': 1,
            'record_source': fp.FATIGUE_PLAN_SOURCE,
        })
        self.assertEqual(self.registry.list_events(
            TENANT_A, plan_id=pid), events)
        self.assertEqual(self.registry.list_events(
            TENANT_A, action='plan_created'), events)
        self.assertEqual(self.registry.list_history(TENANT_A), events)
        self.assertEqual(self.registry.list_audit(TENANT_A), events)
        self.assertEqual(self.registry.list_events(
            TENANT_A, action='status_changed'), {'items': [], 'count': 0})
        # Defaults, explicit id, epoch timestamp, offset normalization.
        self.advance(seconds=5)
        second = self.create(
            plan_label='plan_bravo', subject_label='driver_bravo',
            site_label='site_bravo', rotation_label='rotation_2on2',
            subject_kind='crew', review_interval_days=1, actor=None,
            at=(BASE + timedelta(seconds=10)).timestamp(),
            plan_id='fpl_' + 'a' * 24)
        self.assertEqual(second['plan_id'], 'fpl_' + 'a' * 24)
        self.assertEqual(second['created_by'], 'system')
        self.assertEqual(second['updated_by'], 'system')
        self.assertEqual(second['review_interval_days'], 1)
        self.assertEqual(second['created_at'],
                         iso(BASE + timedelta(seconds=10)))
        self.assertEqual(
            [item['plan_id'] for item in self.registry.list_plans(
                TENANT_A)['items']],
            [second['plan_id'], pid])
        third = self.create(
            tenant=TENANT_C, plan_label='plan_charlie',
            subject_label='operator_charlie', site_label='site_charlie',
            rotation_label='rotation_relief', subject_kind='operator',
            review_interval_days=365,
            at='2026-12-22T08:00:00+08:00')
        self.assertEqual(third['created_at'], iso(BASE))
        self.assertEqual(third['review_interval_days'], 365)
        # Explicit duplicate id conflict leaves state/events unchanged.
        before_plans = self.registry.list_plans(TENANT_C)
        before_events = self.registry.list_events(TENANT_C)
        with self.assertRaises(fp.FatiguePlanConflictError) as caught:
            self.create(tenant=TENANT_C, plan_id=third['plan_id'])
        self.assertEqual(str(caught.exception), 'Fatigue plan already exists')
        self.assertEqual(self.registry.list_plans(TENANT_C), before_plans)
        self.assertEqual(self.registry.list_events(TENANT_C), before_events)
        # Same labels/kinds/intervals allowed under another id in same tenant.
        same_labels = self.create(
            tenant=TENANT_C, plan_label='plan_charlie',
            subject_label='operator_charlie', site_label='site_charlie',
            rotation_label='rotation_relief', subject_kind='operator',
            review_interval_days=30)
        self.assertNotEqual(same_labels['plan_id'], third['plan_id'])
        self.assertEqual(self.registry.list_plans(TENANT_C)['count'], 2)
        # Unknown/extra fields rejected fixed before any state change.
        before_a_events = self.registry.list_events(TENANT_A)
        with self.assertRaises(fp.FatiguePlanValidationError) as caught:
            self.registry.create_plan(
                TENANT_A, **base_plan_kwargs(), legal_advice='x')
        self.assertEqual(
            str(caught.exception), 'Unsupported fields are not accepted')
        self.assertEqual(self.registry.list_events(TENANT_A), before_a_events)
        with self.assertRaises(fp.FatiguePlanValidationError) as caught:
            self.registry.update_status(
                TENANT_A, pid, 'active', medical_clearance=True)
        self.assertEqual(
            str(caught.exception), 'Unsupported fields are not accepted')
        self.assertEqual(self.registry.list_events(TENANT_A), before_a_events)
        self.assertEqual(self.registry.get_plan(TENANT_A, pid), plan)
        # Constants, aliases, notice and doc honesty.
        self.assertEqual(fp.FATIGUE_PLAN_FORMAT, 'atlasiq-pilot-fatigue-plan')
        self.assertEqual(fp.FATIGUE_PLAN_VERSION, 1)
        self.assertEqual(fp.FATIGUE_PLAN_ID_PREFIX, 'fpl_')
        self.assertEqual(
            fp.FATIGUE_PLAN_ID_PATTERN, r'^fpl_[0-9a-f]{24}$')
        self.assertEqual(fp.FATIGUE_PLAN_STATUSES, (
            'draft', 'active', 'suspended', 'archived'))
        self.assertEqual(fp.LEGAL_TRANSITIONS, {
            'draft': ('active', 'archived'),
            'active': ('suspended', 'archived'),
            'suspended': ('active', 'archived'),
            'archived': (),
        })
        self.assertEqual(fp.SUBJECT_KINDS, (
            'driver', 'operator', 'crew', 'roster', 'other'))
        self.assertEqual(fp.EVENT_ACTIONS, (
            'plan_created', 'status_changed'))
        self.assertEqual(fp.FATIGUE_PLAN_SOURCE, 'caller_supplied_synthetic')
        self.assertEqual(fp.MIN_REVIEW_INTERVAL_DAYS, 1)
        self.assertEqual(fp.MAX_REVIEW_INTERVAL_DAYS, 365)
        self.assertEqual(fp.MAX_LABEL_LENGTH, 128)
        self.assertEqual(fp.DEFAULT_QUERY_LIMIT, 200)
        self.assertEqual(fp.MAX_QUERY_LIMIT, 500)
        self.assertEqual(fp.MAX_QUERY_OFFSET, 100000)
        self.assertIn('not medical, legal or regulatory compliance',
                      fp.CALLER_SUPPLIED_ONLY_NOTICE)
        self.assertIn('NOT YET READY FOR PILOTS', fp.__doc__)
        self.assertIn('medical', fp.__doc__)
        self.assertIn('telematics', fp.__doc__)
        self.assertIs(fp.FatiguePlanRegistry, fp.PilotFatiguePlanRegistry)
        self.assertIs(fp.PilotFatiguePlanStore, fp.PilotFatiguePlanRegistry)
        self.assertIs(fp.FatiguePlanStore, fp.PilotFatiguePlanRegistry)
        self.assertIs(fp.PilotFatiguePlanRegistry.list_history,
                      fp.PilotFatiguePlanRegistry.list_events)
        self.assertIs(fp.PilotFatiguePlanRegistry.list_audit,
                      fp.PilotFatiguePlanRegistry.list_events)
        for name in (
                'PilotFatiguePlanRegistry', 'FatiguePlanRegistry',
                'PilotFatiguePlanStore', 'FatiguePlanStore',
                'FatiguePlanError', 'FatiguePlanValidationError',
                'FatiguePlanSecretError', 'FatiguePlanNotFoundError',
                'FatiguePlanConflictError', 'FatiguePlanStateError',
                'FatiguePlanStorageError', 'CALLER_SUPPLIED_ONLY_NOTICE'):
            self.assertIn(name, fp.__all__)


class FatiguePlanLifecycleTests(FatiguePlanBase):
    def test_legal_lifecycle_milestones_timestamps_audit_terminal_denials(self):
        plan = self.create()
        pid = plan['plan_id']
        active = self.registry.activate_plan(
            TENANT_A, pid, actor=ACTOR_TWO, at=BASE)
        self.assertEqual(active['status'], 'active')
        self.assertEqual(active['revision'], 2)
        self.assertIs(active['is_active'], True)
        self.assertIs(active['is_draft'], False)
        self.assertEqual(active['activated_at'], iso(BASE))
        self.assertEqual(active['suspended_at'], None)
        self.assertEqual(active['archived_at'], None)
        self.assertEqual(active['updated_at'], iso(BASE))
        self.assertEqual(active['updated_by'], ACTOR_TWO)
        self.assertEqual(active['created_by'], ACTOR)
        self.assertEqual(active['plan_label'], 'plan_alpha')
        self.assertEqual(active['subject_kind'], 'driver')
        self.assertEqual(active['review_interval_days'], 14)
        # Timestamp before prior update rejected no mutation/event.
        before = self.registry.get_plan(TENANT_A, pid)
        before_events = self.registry.list_events(TENANT_A)
        with self.assertRaises(fp.FatiguePlanStateError) as caught:
            self.registry.suspend_plan(
                TENANT_A, pid, actor=ACTOR_TWO,
                at=BASE - timedelta(microseconds=1))
        self.assertEqual(
            str(caught.exception),
            'Fatigue plan update time cannot precede the previous update')
        self.assertEqual(self.registry.get_plan(TENANT_A, pid), before)
        self.assertEqual(self.registry.list_events(TENANT_A), before_events)
        # Suspend via explicit time, then reactivate via injected clock.
        self.clock.now = BASE + timedelta(hours=1)
        suspended = self.registry.suspend(
            TENANT_A, pid, actor=ACTOR_THREE)
        self.assertEqual(suspended['status'], 'suspended')
        self.assertEqual(suspended['revision'], 3)
        self.assertIs(suspended['is_suspended'], True)
        self.assertEqual(suspended['suspended_at'],
                         iso(BASE + timedelta(hours=1)))
        self.assertEqual(suspended['activated_at'], iso(BASE))
        self.assertEqual(suspended['updated_at'], iso(BASE + timedelta(hours=1)))
        self.clock.now = BASE + timedelta(hours=1)
        reactivated = self.registry.reactivate_plan(
            TENANT_A, pid, actor=ACTOR_TWO)
        self.assertEqual(reactivated['status'], 'active')
        self.assertEqual(reactivated['revision'], 4)
        self.assertEqual(reactivated['activated_at'],
                         iso(BASE + timedelta(hours=1)))
        self.assertEqual(reactivated['suspended_at'],
                         iso(BASE + timedelta(hours=1)))
        self.assertEqual(reactivated['archived_at'], None)
        # Archive via update_status explicit later time.
        archived = self.registry.update_status(
            TENANT_A, pid, 'archived', actor=ACTOR_THREE,
            at=BASE + timedelta(hours=2))
        self.assertEqual(archived['status'], 'archived')
        self.assertEqual(archived['revision'], 5)
        self.assertIs(archived['is_archived'], True)
        self.assertEqual(archived['archived_at'],
                         iso(BASE + timedelta(hours=2)))
        self.assertEqual(archived['activated_at'],
                         iso(BASE + timedelta(hours=1)))
        self.assertEqual(archived['suspended_at'],
                         iso(BASE + timedelta(hours=1)))
        # Audit chronological with structural details.
        events = self.registry.list_events(TENANT_A)
        self.assertEqual(events['count'], 5)
        self.assertEqual([item['event_id'] for item in events['items']],
                         [1, 2, 3, 4, 5])
        self.assertEqual([item['action'] for item in events['items']], [
            'plan_created', 'status_changed', 'status_changed',
            'status_changed', 'status_changed'])
        self.assertEqual([item['actor'] for item in events['items']], [
            ACTOR, ACTOR_TWO, ACTOR_THREE, ACTOR_TWO, ACTOR_THREE])
        self.assertEqual(events['items'][1]['detail'], {
            'from_status': 'draft', 'to_status': 'active', 'revision': 2})
        self.assertEqual(events['items'][2]['detail'], {
            'from_status': 'active', 'to_status': 'suspended', 'revision': 3})
        self.assertEqual(events['items'][3]['detail'], {
            'from_status': 'suspended', 'to_status': 'active', 'revision': 4})
        self.assertEqual(events['items'][4]['detail'], {
            'from_status': 'active', 'to_status': 'archived', 'revision': 5})
        # Archived terminal rejects every status.
        before = self.registry.get_plan(TENANT_A, pid)
        for target in fp.FATIGUE_PLAN_STATUSES:
            with self.subTest(target=target):
                with self.assertRaises(fp.FatiguePlanStateError) as caught:
                    self.registry.update_status(
                        TENANT_A, pid, target, actor=ACTOR,
                        at=BASE + timedelta(hours=3))
                self.assertEqual(
                    str(caught.exception),
                    'Invalid fatigue plan status transition')
        self.assertEqual(self.registry.get_plan(TENANT_A, pid), before)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 5)
        # Draft -> archived direct; active -> archived; suspended -> archived.
        self.clock.now = BASE
        draft_archived = self.create(
            plan_label='plan_d1', subject_label='subject_d1',
            site_label='site_d1', rotation_label='rotation_d1')
        d1 = draft_archived['plan_id']
        picked = self.registry.archive_plan(TENANT_A, d1, at=BASE)
        self.assertEqual(picked['status'], 'archived')
        self.assertEqual(picked['revision'], 2)
        self.assertEqual(picked['activated_at'], None)
        self.assertEqual(picked['suspended_at'], None)
        self.assertEqual(picked['archived_at'], iso(BASE))
        active_archived = self.create(
            plan_label='plan_d2', subject_label='subject_d2',
            site_label='site_d2', rotation_label='rotation_d2')
        d2 = active_archived['plan_id']
        self.registry.update_status(TENANT_A, d2, 'active', at=BASE)
        picked2 = self.registry.update_status(
            TENANT_A, d2, 'archived', at=BASE)
        self.assertEqual(picked2['activated_at'], iso(BASE))
        self.assertEqual(picked2['archived_at'], iso(BASE))
        suspended_archived = self.create(
            plan_label='plan_d3', subject_label='subject_d3',
            site_label='site_d3', rotation_label='rotation_d3')
        d3 = suspended_archived['plan_id']
        self.registry.update_status(TENANT_A, d3, 'active', at=BASE)
        self.registry.update_status(TENANT_A, d3, 'suspended', at=BASE)
        picked3 = self.registry.update_status(
            TENANT_A, d3, 'archived', at=BASE)
        self.assertEqual(picked3['activated_at'], iso(BASE))
        self.assertEqual(picked3['suspended_at'], iso(BASE))
        self.assertEqual(picked3['archived_at'], iso(BASE))
        # Illegal transitions from draft/active/suspended.
        p = self.create(
            plan_label='plan_f', subject_label='subject_f',
            site_label='site_f', rotation_label='rotation_f')
        fid = p['plan_id']
        for target in ('draft', 'suspended'):
            with self.assertRaises(fp.FatiguePlanStateError):
                self.registry.update_status(TENANT_A, fid, target, at=BASE)
        self.registry.update_status(TENANT_A, fid, 'active', at=BASE)
        for target in ('draft', 'active'):
            with self.assertRaises(fp.FatiguePlanStateError):
                self.registry.update_status(TENANT_A, fid, target, at=BASE)
        self.registry.update_status(TENANT_A, fid, 'suspended', at=BASE)
        for target in ('draft', 'suspended'):
            with self.assertRaises(fp.FatiguePlanStateError):
                self.registry.update_status(TENANT_A, fid, target, at=BASE)
        # Foreign/missing ids generic not-found, no mutation/event leak.
        missing = 'fpl_' + 'f' * 24
        for tenant, target in ((TENANT_A, missing), (TENANT_B, fid)):
            with self.assertRaises(fp.FatiguePlanNotFoundError) as caught:
                self.registry.update_status(
                    tenant, target, 'active', at=BASE)
            self.assertEqual(str(caught.exception), 'Fatigue plan not found')
            with self.assertRaises(fp.FatiguePlanNotFoundError):
                self.registry.archive_plan(tenant, target, at=BASE)
        self.assertEqual(self.registry.list_events(
            TENANT_A, plan_id=fid)['count'], 3)
        self.assertEqual(self.registry.list_events(TENANT_B)['count'], 0)
        # Invalid status/actor/time/extra validation fixed and secret-free.
        for bad_status in (None, '', 'closed', 'ACTIVE', 3, True,
                           SECRET_SENTINEL):
            with self.assertRaises(fp.FatiguePlanValidationError) as caught:
                self.registry.update_status(TENANT_A, fid, bad_status, at=BASE)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_actor in (3, [], '', 'bad actor', 'a' * 255, SECRET_LABEL):
            with self.assertRaises(fp.FatiguePlanValidationError) as caught:
                self.registry.archive_plan(
                    TENANT_A, fid, actor=bad_actor, at=BASE)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_at in ('bad', True, [], datetime(2026, 12, 22, 0, 0),
                       SECRET_SENTINEL):
            with self.assertRaises(fp.FatiguePlanValidationError) as caught:
                self.registry.archive_plan(TENANT_A, fid, at=bad_at)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.registry.get_plan(TENANT_A, fid)['status'],
                         'suspended')


class FatiguePlanValidationTests(FatiguePlanBase):
    def test_labels_pii_secret_kind_interval_actor_bounds_no_mutation(self):
        valid = base_plan_kwargs()
        bad_labels = (
            None, '', ' leading', 'trailing ', 'bad label',
            'bad@email.test', 'http://example.test', 'bad/label',
            '+61400000000', 'a' * 129, 7, True, ['label'],
            {'label': 'x'}, 'bad\nlabel', SECRET_LABEL,
            'token=' + SECRET_SENTINEL)
        for field in ('plan_label', 'subject_label', 'site_label',
                      'rotation_label'):
            for bad in bad_labels:
                with self.subTest(field=field, value=repr(bad)):
                    with self.assertRaises(
                            fp.FatiguePlanValidationError) as caught:
                        self.create(TENANT_C, **{field: bad})
                    self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        short_bad = tuple(bad for bad in bad_labels if bad != 'a' * 129)
        for bad in short_bad + ('a' * 201,):
            with self.assertRaises(fp.FatiguePlanValidationError) as caught:
                self.create(bad)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_actor in short_bad + ('a' * 255,):
            if bad_actor is None:
                continue
            with self.assertRaises(fp.FatiguePlanValidationError) as caught:
                self.create(TENANT_C, actor=bad_actor)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        with self.assertRaises(fp.FatiguePlanSecretError) as caught:
            self.create(TENANT_C, site_label=SECRET_LABEL)
        self.assertEqual(
            str(caught.exception),
            'site_label must not contain secret-like values')
        # Subject kind allowlist strict.
        for bad_kind in (None, '', 'DRIVER', 'driver ', 'person', 'customer',
                         3, True, [], SECRET_SENTINEL):
            with self.subTest(kind=repr(bad_kind)):
                with self.assertRaises(fp.FatiguePlanValidationError) as caught:
                    self.create(TENANT_C, subject_kind=bad_kind)
                self.assertIn('subject_kind must be one of', str(caught.exception))
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        # Review interval strict int bounds.
        for bad_interval in (None, 0, -1, 366, 1.0, 14.0, True, False, '14',
                             [], float('nan'), SECRET_SENTINEL):
            with self.subTest(interval=repr(bad_interval)):
                with self.assertRaises(fp.FatiguePlanValidationError) as caught:
                    self.create(TENANT_C, review_interval_days=bad_interval)
                self.assertEqual(
                    str(caught.exception),
                    'review_interval_days must be an integer from 1 to 365')
        for bad_at in ('bad', True, [], datetime(2026, 12, 22, 0, 0),
                       float('nan'), SECRET_SENTINEL):
            with self.assertRaises(fp.FatiguePlanValidationError) as caught:
                self.create(TENANT_C, at=bad_at)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_id in ('', ' fpl_x', 'fpl_bad', 'fpl_' + 'g' * 24,
                       'fpl_' + '0' * 23, 3, True, SECRET_LABEL):
            with self.assertRaises(fp.FatiguePlanValidationError) as caught:
                self.create(TENANT_C, plan_id=bad_id)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.registry.list_plans(TENANT_C)['count'], 0)
        self.assertEqual(self.registry.list_events(TENANT_C)['count'], 0)
        # Boundary labels/actor/interval/id/epoch accepted.
        boundary = self.create(
            tenant=TENANT_C, plan_label='P' * 128,
            subject_label='S' * 128, site_label='site_' + 'T' * 100,
            rotation_label='rotation_' + 'R' * 100, subject_kind='other',
            review_interval_days=365, actor='a' * 254,
            plan_id='fpl_' + 'a' * 24, at=BASE.timestamp())
        self.assertEqual(boundary['plan_label'], 'P' * 128)
        self.assertEqual(boundary['subject_label'], 'S' * 128)
        self.assertEqual(boundary['review_interval_days'], 365)
        self.assertEqual(boundary['created_by'], 'a' * 254)
        self.assertEqual(boundary['plan_id'], 'fpl_' + 'a' * 24)
        self.assertEqual(boundary['created_at'], iso(BASE))
        self.assertEqual(self.registry.list_plans(TENANT_C)['count'], 1)
        self.assertEqual(self.registry.list_events(TENANT_C)['count'], 1)
        # All valid subject kinds accepted across tenants (own business scope).
        for kind in fp.SUBJECT_KINDS:
            with self.subTest(kind=kind):
                made = self.create(
                    TENANT_C, plan_label='plan_' + kind,
                    subject_label='subject_' + kind, site_label='site_kind',
                    rotation_label='rotation_kind', subject_kind=kind,
                    review_interval_days=1 if kind == 'driver' else 2)
                self.assertEqual(made['subject_kind'], kind)
        # Unknown kwargs rejected by signature/helper with no mutation.
        fence = self.create(TENANT_A)
        fid = fence['plan_id']
        before_events = self.registry.list_events(TENANT_A)
        for call in (
                lambda: self.registry.create_plan(
                    TENANT_A, **valid, telematics_feed='x'),
                lambda: self.registry.update_status(
                    TENANT_A, fid, 'active', medical_certificate=True)):
            with self.assertRaises(fp.FatiguePlanValidationError) as caught:
                call()
            self.assertEqual(
                str(caught.exception), 'Unsupported fields are not accepted')
        with self.assertRaises(TypeError):
            self.registry.get_plan(TENANT_A, fid, live_gps=True)
        self.assertEqual(self.registry.list_events(TENANT_A), before_events)


class FatiguePlanQueryAndIsolationTests(FatiguePlanBase):
    def test_list_filters_ordering_pagination_events_validation(self):
        self.clock.now = BASE
        first = self.create(
            plan_label='plan_beta', subject_label='driver_beta',
            site_label='site_alpha', rotation_label='rotation_north',
            subject_kind='driver', review_interval_days=7,
            plan_id='fpl_' + '0' * 23 + 'b')
        second = self.create(
            plan_label='plan_alpha', subject_label='driver_alpha',
            site_label='site_alpha', rotation_label='rotation_south',
            subject_kind='driver', review_interval_days=14,
            plan_id='fpl_' + '0' * 23 + 'a', actor=ACTOR_TWO)
        self.clock.now = BASE + timedelta(seconds=5)
        third = self.create(
            plan_label='plan_gamma', subject_label='crew_gamma',
            site_label='site_bravo', rotation_label='rotation_north',
            subject_kind='crew', review_interval_days=30)
        self.registry.activate_plan(
            TENANT_A, first['plan_id'], at=BASE)
        listed = self.registry.list_plans(TENANT_A)
        self.assertEqual(listed['count'], 3)
        self.assertEqual(
            [item['plan_id'] for item in listed['items']],
            [third['plan_id'], second['plan_id'], first['plan_id']])
        # Tie at same created_at orders plan_id ASC (a before b).
        self.assertEqual(
            [item['plan_id'] for item in self.registry.list_plans(
                TENANT_A, plan_label='PLAN_ALPHA',
                subject_label='Driver_Alpha',
                site_label='SITE_ALPHA')['items']],
            [second['plan_id']])
        self.assertEqual(
            [item['plan_id'] for item in self.registry.list_plans(
                TENANT_A, status='draft', limit=1)['items']],
            [third['plan_id']])
        self.assertEqual(
            [item['plan_id'] for item in self.registry.list_plans(
                TENANT_A, subject_kind='driver')['items']],
            [second['plan_id'], first['plan_id']])
        self.assertEqual(
            [item['plan_id'] for item in self.registry.list_plans(
                TENANT_A, site_label='site_bravo')['items']],
            [third['plan_id']])
        self.assertEqual(
            [item['plan_id'] for item in self.registry.list_plans(
                TENANT_A, rotation_label='rotation_north')['items']],
            [third['plan_id'], first['plan_id']])
        self.assertEqual(
            [item['plan_id'] for item in self.registry.list_plans(
                TENANT_A, status='active')['items']],
            [first['plan_id']])
        self.assertEqual(self.registry.list_plans(
            TENANT_A, subject_kind='roster')['count'], 0)
        self.assertEqual(
            [item['plan_id'] for item in self.registry.list_plans(
                TENANT_A, limit=2, offset=0)['items']],
            [third['plan_id'], second['plan_id']])
        self.assertEqual(
            [item['plan_id'] for item in self.registry.list_plans(
                TENANT_A, limit=2, offset=2)['items']],
            [first['plan_id']])
        self.assertEqual(self.registry.list_plans(
            TENANT_A, limit=2, offset=10)['count'], 0)
        # Events chronological/filter/pagination.
        self.registry.suspend_plan(
            TENANT_A, first['plan_id'], at=BASE + timedelta(seconds=6))
        all_events = self.registry.list_events(TENANT_A)
        self.assertEqual(all_events['count'], 5)
        event_ids = [item['event_id'] for item in all_events['items']]
        self.assertEqual(len(set(event_ids)), 5)
        self.assertEqual(event_ids, sorted(event_ids))
        self.assertEqual([item['action'] for item in all_events['items']], [
            'plan_created', 'plan_created', 'plan_created', 'status_changed',
            'status_changed'])
        self.assertEqual(self.registry.list_events(
            TENANT_A, plan_id=first['plan_id'])['count'], 3)
        self.assertEqual(self.registry.list_events(
            TENANT_A, action='status_changed')['count'], 2)
        self.assertEqual(
            [item['event_id'] for item in self.registry.list_events(
                TENANT_A, limit=2, offset=1)['items']],
            event_ids[1:3])
        self.assertEqual(self.registry.list_events(
            TENANT_A, plan_id='fpl_' + 'f' * 24)['count'], 0)
        # Invalid query validation secret-free.
        for kwargs in (
                {'status': 'closed'}, {'status': True},
                {'subject_kind': 'person'}, {'subject_kind': 'DRIVER'},
                {'plan_label': 'bad label'},
                {'subject_label': 'bad@email.test'},
                {'site_label': SECRET_LABEL}, {'rotation_label': ''},
                {'limit': 0}, {'limit': 501}, {'limit': True},
                {'limit': 1.5}, {'offset': -1}, {'offset': 100001},
                {'offset': True}):
            with self.subTest(query=kwargs):
                with self.assertRaises(fp.FatiguePlanValidationError) as caught:
                    self.registry.list_plans(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for kwargs in (
                {'plan_id': 'bad id'}, {'plan_id': 'fpl_bad'},
                {'plan_id': 'fpl_' + 'g' * 24},
                {'plan_id': SECRET_SENTINEL},
                {'action': 'created'}, {'action': 'plan_created '},
                {'action': 3}, {'action': True},
                {'action': SECRET_SENTINEL},
                {'limit': 0}, {'limit': 501}, {'limit': True},
                {'offset': -1}, {'offset': 100001}, {'offset': True}):
            with self.subTest(events=kwargs):
                with self.assertRaises(fp.FatiguePlanValidationError) as caught:
                    self.registry.list_events(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_id in (None, '', ' fpl_x', 'fpl_bad', 'fpl_' + 'g' * 24,
                       3, True, SECRET_LABEL):
            with self.assertRaises(fp.FatiguePlanValidationError) as caught:
                self.registry.get_plan(TENANT_A, bad_id)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.registry.list_events(TENANT_A), all_events)

    def test_strict_tenant_isolation_same_ids_labels_and_events(self):
        fixed_id = 'fpl_' + '1' * 24
        plan_a = self.create(
            TENANT_A, plan_id=fixed_id, actor=ACTOR,
            review_interval_days=14)
        plan_b = self.create(
            TENANT_B, plan_id=fixed_id, actor=ACTOR_TWO,
            review_interval_days=90, subject_kind='crew',
            plan_label='plan_alpha', site_label='site_alpha',
            rotation_label='rotation_4on4')
        self.assertEqual(plan_a['plan_id'], fixed_id)
        self.assertEqual(plan_b['plan_id'], fixed_id)
        self.assertEqual(plan_a['tenant_id'], TENANT_A)
        self.assertEqual(plan_b['tenant_id'], TENANT_B)
        self.assertEqual(plan_a['review_interval_days'], 14)
        self.assertEqual(plan_b['review_interval_days'], 90)
        self.assertEqual(plan_a['subject_kind'], 'driver')
        self.assertEqual(plan_b['subject_kind'], 'crew')
        self.assertEqual(self.registry.get_plan(TENANT_A, fixed_id), plan_a)
        self.assertEqual(self.registry.get_plan(TENANT_B, fixed_id), plan_b)
        updated_a = self.registry.activate_plan(
            TENANT_A, fixed_id, actor=ACTOR, at=BASE)
        self.assertEqual(updated_a['status'], 'active')
        self.assertEqual(self.registry.get_plan(TENANT_B, fixed_id)['status'],
                         'draft')
        self.assertEqual(self.registry.list_plans(TENANT_A)['count'], 1)
        self.assertEqual(self.registry.list_plans(TENANT_B)['count'], 1)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 2)
        self.assertEqual(self.registry.list_events(TENANT_B)['count'], 1)
        self.assertEqual(
            self.registry.list_events(TENANT_B)['items'][0]['action'],
            'plan_created')
        self.assertEqual(
            self.registry.list_events(TENANT_B)['items'][0]['plan_id'],
            fixed_id)
        # Foreign tenant C sees nothing and cannot mutate A/B.
        self.assertIsNone(self.registry.get_plan(TENANT_C, fixed_id))
        self.assertEqual(self.registry.list_plans(TENANT_C)['count'], 0)
        self.assertEqual(self.registry.list_events(TENANT_C)['count'], 0)
        for method in ('activate_plan', 'suspend_plan', 'archive_plan'):
            with self.assertRaises(fp.FatiguePlanNotFoundError) as caught:
                getattr(self.registry, method)(TENANT_C, fixed_id, at=BASE)
            self.assertEqual(str(caught.exception), 'Fatigue plan not found')
        self.assertEqual(self.registry.get_plan(TENANT_A, fixed_id),
                         updated_a)
        self.assertEqual(self.registry.get_plan(TENANT_B, fixed_id), plan_b)
        # Duplicate explicit id within same tenant conflict no mutation.
        before_c = self.registry.list_events(TENANT_B)
        with self.assertRaises(fp.FatiguePlanConflictError) as caught:
            self.create(TENANT_B, plan_id=fixed_id)
        self.assertEqual(str(caught.exception), 'Fatigue plan already exists')
        self.assertEqual(self.registry.list_events(TENANT_B), before_c)


class FatiguePlanPersistenceSafetyTests(FatiguePlanBase):
    def test_private_persistence_triggers_schema_memory_clock_generator_ast(self):
        # Private nested path permissions 0600/0700, persist/reopen.
        nested_dir = self.root / 'nested' / 'private'
        path = nested_dir / 'fatigue_plans.sqlite3'
        clock = MutableClock(BASE)
        fixed = 'fpl_' + '2' * 24

        def fixed_generator(prefix):
            return fixed

        registry = fp.PilotFatiguePlanRegistry(
            path, now=clock, id_generator=fixed_generator)
        try:
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
            plan = registry.create_plan(TENANT_A, **base_plan_kwargs())
            self.assertEqual(plan['plan_id'], fixed)
            active = registry.activate_plan(TENANT_A, fixed, at=BASE)
            self.assertEqual(active['status'], 'active')
            # Exhausted fixed generator retries then fails without writes.
            before_plans = registry.list_plans(TENANT_A)
            before_events = registry.list_events(TENANT_A)
            with self.assertRaises(fp.FatiguePlanStorageError) as caught:
                registry.create_plan(
                    TENANT_A, **base_plan_kwargs(plan_label='plan_second'))
            self.assertEqual(
                str(caught.exception), 'Could not allocate fatigue plan id')
            self.assertEqual(registry.list_plans(TENANT_A), before_plans)
            self.assertEqual(registry.list_events(TENANT_A), before_events)
        finally:
            registry.close()
        with fp.PilotFatiguePlanRegistry(path, now=lambda: BASE) as reopened:
            self.assertIsInstance(reopened, fp.FatiguePlanRegistry)
            self.assertIsInstance(reopened, fp.FatiguePlanStore)
            self.assertEqual(reopened.get_plan(TENANT_A, fixed), active)
            self.assertEqual(reopened.list_plans(TENANT_A)['count'], 1)
            self.assertEqual(reopened.list_events(TENANT_A)['count'], 2)
            reopened.close()
            reopened.close()
            for call in (
                    lambda: reopened.get_plan(TENANT_A, fixed),
                    lambda: reopened.list_plans(TENANT_A),
                    lambda: reopened.list_events(TENANT_A),
                    lambda: reopened.create_plan(
                        TENANT_A, **base_plan_kwargs()),
                    lambda: reopened.update_status(
                        TENANT_A, fixed, 'suspended', at=BASE)):
                with self.assertRaises(fp.FatiguePlanStorageError) as caught:
                    call()
                self.assertEqual(
                    str(caught.exception),
                    'Fatigue plan registry storage unavailable')
        # Schema columns, no extra tables, raw bytes, triggers.
        with sqlite3.connect(path) as db:
            tables = {row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
                " AND name NOT LIKE 'sqlite_%'")}
            self.assertEqual(tables, {
                fp.RECORDS_TABLE, fp.EVENTS_TABLE})
            columns = {
                table: {row[1] for row in db.execute(
                    'PRAGMA table_info(' + table + ')')}
                for table in tables
            }
            self.assertEqual(columns[fp.RECORDS_TABLE], RECORD_COLUMNS)
            self.assertEqual(columns[fp.EVENTS_TABLE], EVENT_COLUMNS)
            forbidden_columns = (
                'contact', 'email', 'phone', 'customer', 'name', 'medical',
                'compliance', 'certificate', 'price', 'pricing', 'cost',
                'currency', 'gps', 'telematics', 'device', 'provider', 'url',
                'tracking', 'notes', 'description', 'title', 'free_text',
                'password', 'secret', 'token')
            for table_columns in columns.values():
                for column in table_columns:
                    lowered = column.lower()
                    for marker in forbidden_columns:
                        self.assertNotIn(marker, lowered)
            # Reject DELETE and immutable/illegal/tampered UPDATEs on plan.
            update_base = 'UPDATE ' + fp.RECORDS_TABLE + ' SET '
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute('DELETE FROM ' + fp.RECORDS_TABLE
                           + ' WHERE tenant_id=? AND plan_id=?',
                           (TENANT_A, fixed))
            legal_lifecycle = (
                "status='suspended', revision=revision+1,"
                " suspended_at='2026-12-22T01:00:00.000000+00:00',"
                " updated_at='2026-12-22T01:00:00.000000+00:00',"
                ' updated_by=updated_by,'
                " status_changed_at='2026-12-22T01:00:00.000000+00:00'")
            illegal_updates = (
                (update_base + "plan_label='tamper',"
                 + legal_lifecycle
                 + ' WHERE tenant_id=? AND plan_id=?'),
                (update_base + "plan_key='tamper',"
                 + legal_lifecycle
                 + ' WHERE tenant_id=? AND plan_id=?'),
                (update_base + "site_key='tamper',"
                 + legal_lifecycle
                 + ' WHERE tenant_id=? AND plan_id=?'),
                (update_base + "created_by='tamper',"
                 + legal_lifecycle
                 + ' WHERE tenant_id=? AND plan_id=?'),
                (update_base + "subject_kind='crew',"
                 + legal_lifecycle
                 + ' WHERE tenant_id=? AND plan_id=?'),
                (update_base + 'review_interval_days=30,'
                 + legal_lifecycle
                 + ' WHERE tenant_id=? AND plan_id=?'),
                (update_base + "status='active', revision=revision+1,"
                 " updated_at='2026-12-22T01:00:00.000000+00:00',"
                 ' updated_by=updated_by,'
                 " status_changed_at='2026-12-22T01:00:00.000000+00:00'"
                 ' WHERE tenant_id=? AND plan_id=?'),
                (update_base + "status='suspended', revision=revision+2,"
                 " suspended_at='2026-12-22T01:00:00.000000+00:00',"
                 " updated_at='2026-12-22T01:00:00.000000+00:00',"
                 ' updated_by=updated_by,'
                 " status_changed_at='2026-12-22T01:00:00.000000+00:00'"
                 ' WHERE tenant_id=? AND plan_id=?'),
                (update_base + "status='suspended', revision=revision+1,"
                 " suspended_at='2026-12-22T01:00:00.000000+00:00',"
                 " updated_at='2025-01-01T00:00:00.000000+00:00',"
                 ' updated_by=updated_by,'
                 " status_changed_at='2025-01-01T00:00:00.000000+00:00'"
                 ' WHERE tenant_id=? AND plan_id=?'),
                (update_base + "status='suspended', revision=revision+1,"
                 " updated_at='2026-12-22T01:00:00.000000+00:00',"
                 ' updated_by=updated_by,'
                 " status_changed_at='2026-12-22T01:00:00.000000+00:00'"
                 ' WHERE tenant_id=? AND plan_id=?'),
            )
            for statement in illegal_updates:
                with self.assertRaises(sqlite3.DatabaseError):
                    db.execute(statement, (TENANT_A, fixed))
            # Events append-only.
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute('DELETE FROM ' + fp.EVENTS_TABLE
                           + ' WHERE tenant_id=?', (TENANT_A,))
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute('UPDATE ' + fp.EVENTS_TABLE
                           + " SET actor='tamper' WHERE tenant_id=?",
                           (TENANT_A,))
            row = db.execute(
                'SELECT plan_label, subject_label, site_label,'
                ' rotation_label, subject_kind, review_interval_days,'
                ' status, activated_at, revision FROM '
                + fp.RECORDS_TABLE
                + ' WHERE tenant_id=? AND plan_id=?',
                (TENANT_A, fixed)).fetchone()
            self.assertEqual(row[0], 'plan_alpha')
            self.assertEqual(row[1], 'driver_alpha')
            self.assertEqual(row[2], 'site_alpha')
            self.assertEqual(row[3], 'rotation_4on4')
            self.assertEqual(row[4], 'driver')
            self.assertEqual(row[5], 14)
            self.assertEqual(row[6], 'active')
            self.assertEqual(row[7], iso(BASE))
            self.assertEqual(row[8], 2)
            self.assertEqual(db.execute(
                'SELECT COUNT(*) FROM ' + fp.EVENTS_TABLE
                + ' WHERE tenant_id=?', (TENANT_A,)).fetchone()[0], 2)
        raw = path.read_bytes().lower()
        self.assertNotIn(SECRET_SENTINEL.lower().encode(), raw)
        for marker in (b'password', b'secret', b'contact', b'email',
                       b'phone', b'price', b'customer', b'telematics',
                       b'medical', b'compliance', b'free_text'):
            self.assertNotIn(marker, raw)
        # Memory context manager, aliases and closed-store refusals.
        with fp.PilotFatiguePlanRegistry(
                ':memory:', now=MutableClock(BASE)) as memory:
            self.assertIsInstance(memory, fp.FatiguePlanStore)
            created = memory.create_fatigue_plan(
                TENANT_A, **base_plan_kwargs())
            done = memory.archive(
                TENANT_A, created['plan_id'], at=BASE)
            self.assertEqual(done['status'], 'archived')
        for call in (
                lambda: memory.get_plan(TENANT_A, created['plan_id']),
                lambda: memory.list_plans(TENANT_A),
                lambda: memory.list_events(TENANT_A),
                lambda: memory.create_plan(TENANT_A, **base_plan_kwargs()),
                lambda: memory.update_status(
                    TENANT_A, created['plan_id'], 'active', at=BASE)):
            with self.assertRaises(fp.FatiguePlanStorageError) as caught:
                call()
            self.assertEqual(
                str(caught.exception),
                'Fatigue plan registry storage unavailable')
        # Init/runtime clock, generator and path failures.
        for bad_now in (42, 'clock', []):
            with self.assertRaises(fp.FatiguePlanValidationError) as caught:
                fp.PilotFatiguePlanRegistry(':memory:', now=bad_now)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_gen in (42, 'gen', []):
            with self.assertRaises(fp.FatiguePlanValidationError) as caught:
                fp.PilotFatiguePlanRegistry(
                    ':memory:', now=lambda: BASE, id_generator=bad_gen)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        with self.assertRaises(fp.FatiguePlanValidationError) as caught:
            fp.PilotFatiguePlanRegistry(None)
        self.assertEqual(str(caught.exception), 'path is invalid')
        with self.assertRaises(fp.FatiguePlanValidationError) as caught:
            fp.PilotFatiguePlanRegistry(self.root / 'x' / 'y',
                                        now=lambda: BASE, id_generator=3)
        self.assertIn('id_generator', str(caught.exception))
        as_dir = self.root / 'as_dir'
        as_dir.mkdir(mode=0o700)
        with self.assertRaises(fp.FatiguePlanStorageError) as caught:
            fp.PilotFatiguePlanRegistry(as_dir)
        self.assertEqual(
            str(caught.exception),
            'Fatigue plan registry storage unavailable')
        link = self.root / 'link.sqlite3'
        link.symlink_to(self.root / 'target.sqlite3')
        with self.assertRaises(fp.FatiguePlanStorageError):
            fp.PilotFatiguePlanRegistry(link)
        bad_clocks = (
            lambda: (_ for _ in ()).throw(RuntimeError(SECRET_SENTINEL)),
            lambda: datetime(2026, 12, 22, 0, 0),
            lambda: float('nan'),
            lambda: SECRET_SENTINEL,
            lambda: True,
            lambda: 10 ** 20,
        )
        for bad_clock in bad_clocks:
            reg = fp.PilotFatiguePlanRegistry(':memory:', now=bad_clock)
            try:
                with self.assertRaises(fp.FatiguePlanError) as caught:
                    reg.create_plan(TENANT_A, **base_plan_kwargs())
                self.assertEqual(str(caught.exception),
                                 'Fatigue plan clock is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
            finally:
                reg.close()
        bad_generators = (
            lambda prefix: (_ for _ in ()).throw(
                RuntimeError(SECRET_SENTINEL)),
            lambda prefix: SECRET_SENTINEL,
            lambda prefix: SECRET_LABEL,
            lambda prefix: 'fpl_bad',
            lambda prefix: 'geo_' + '0' * 24,
            lambda prefix: 123,
            lambda prefix: None,
        )
        for bad_generator in bad_generators:
            reg = fp.PilotFatiguePlanRegistry(
                ':memory:', now=lambda: BASE, id_generator=bad_generator)
            try:
                with self.assertRaises(fp.FatiguePlanError) as caught:
                    reg.create_plan(TENANT_A, **base_plan_kwargs())
                self.assertEqual(
                    str(caught.exception),
                    'Fatigue plan id generator is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
            finally:
                reg.close()
        # Import guard: stdlib + prepare_private_sqlite only, no sibling import.
        source_path = Path(fp.__file__)
        tree = ast.parse(source_path.read_text(encoding='utf-8'))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(
                    alias.name.split('.')[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split('.')[0])
        allowed = {
            '__future__', 'datetime', 'json', 'math', 'os', 'pathlib', 're',
            'secrets', 'sqlite3', 'threading', 'time', 'tenant_auth',
        }
        self.assertLessEqual(imported, allowed, imported - allowed)
        self.assertIn('tenant_auth', imported)
        for forbidden_module in (
                'weather', 'urllib', 'http', 'requests', 'socket',
                'subprocess', 'geospatial', 'mapped_route',
                'pilot_fatigue_records', 'pilot_shift_roster',
                'pilot_shift_handovers', 'pilot_driver_registry',
                'pilot_vehicle_registry', 'pilot_permits',
                'pilot_inspections'):
            self.assertNotIn(forbidden_module, imported)
        # Error hierarchy/status/code and public honesty/forbidden key scan.
        for error_type in (
                fp.FatiguePlanValidationError, fp.FatiguePlanSecretError,
                fp.FatiguePlanNotFoundError, fp.FatiguePlanConflictError,
                fp.FatiguePlanStateError, fp.FatiguePlanStorageError):
            self.assertTrue(issubclass(error_type, fp.FatiguePlanError))
            self.assertTrue(issubclass(error_type, ValueError))
            self.assertIsInstance(error_type.status, int)
            self.assertIsInstance(error_type.code, str)
        self.assertTrue(issubclass(fp.FatiguePlanSecretError,
                                   fp.FatiguePlanValidationError))
        public_plan = self.create()
        pid = public_plan['plan_id']
        active_plan = self.registry.activate_plan(TENANT_A, pid, at=BASE)
        for payload in (public_plan, active_plan,
                        self.registry.list_plans(TENANT_A),
                        self.registry.list_events(TENANT_A)):
            keys = {key.lower() for key in all_dict_keys(payload)}
            self.assertFalse(keys & FORBIDDEN_KEYS, keys & FORBIDDEN_KEYS)
            self.assertNotIn(SECRET_SENTINEL,
                             json.dumps(payload, sort_keys=True))
        self.assertIs(public_plan['caller_supplied_only'], True)
        self.assertIs(
            public_plan['legal_regulatory_compliance_claimed'], False)
        self.assertIs(public_plan['telematics_data_used'], False)
        self.assertEqual(public_plan['external_calls'], 0)
        self.assertEqual(public_plan['record_source'],
                         'caller_supplied_synthetic')
        self.assertIn('NOT YET READY FOR PILOTS', fp.__doc__)
        self.assertIn('legal/regulatory compliance', fp.__doc__)
        self.assertIn('telematics', fp.__doc__)


if __name__ == '__main__':
    unittest.main()
