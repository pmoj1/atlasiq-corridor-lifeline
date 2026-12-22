"""A388 deterministic synthetic tests for tenant journey plan registry backend.

Disposable temp SQLite/in-memory fixtures, injected clocks/id generators and
synthetic caller-supplied opaque labels/times only. No live GPS/telematics,
dispatch, route calculation, real journeys, provider/network/email/deployment
calls, customers, contacts, prices or secrets are used. Proves journey plan
definitions (origin/destination site labels, planned departure/arrival
windows, route/driver/vehicle labels, rest-stop plan entries), draft->approved
->in_progress->completed/cancelled lifecycle with nondecreasing timestamps and
milestones, append-only audit events, query filters/pagination, strict tenant
isolation, private persistence/triggers and secret/PII-free validation.
"""
import ast
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline import pilot_journey_plans as jp

BASE = datetime(2026, 12, 22, 0, 0, 0, tzinfo=timezone.utc)
DEP_START = BASE + timedelta(hours=8)
DEP_END = BASE + timedelta(hours=9)
ARR_START = BASE + timedelta(hours=12)
ARR_END = BASE + timedelta(hours=14)
TENANT_A = 'ten_a388_alpha'
TENANT_B = 'ten_a388_bravo'
TENANT_C = 'ten_a388_charlie'
ACTOR = 'synthetic-admin-a388'
ACTOR_TWO = 'synthetic-operator-a388'
ACTOR_THREE = 'synthetic-auditor-a388'
SECRET_SENTINEL = 'SYNTHETIC-A388-SECRET-7a4c'
SECRET_LABEL = 'sk-SYNTHETICSECRET7a4c'
PLAN_KEYS = {
    'journey_plan_id', 'tenant_id', 'origin_site_label',
    'destination_site_label', 'route_label', 'driver_label', 'vehicle_label',
    'departure_window_start', 'departure_window_end', 'arrival_window_start',
    'arrival_window_end', 'rest_stop_plan', 'rest_stop_count', 'status',
    'is_draft', 'is_approved', 'is_in_progress', 'is_completed',
    'is_cancelled', 'created_at', 'created_by', 'updated_at', 'updated_by',
    'status_changed_at', 'approved_at', 'started_at', 'completed_at',
    'cancelled_at', 'revision', 'record_source', 'caller_supplied_only',
    'live_gps_feed', 'real_journey_verified', 'external_calls',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'journey_plan_id', 'action', 'actor', 'at',
    'detail',
}
REST_STOP_KEYS = {
    'location_label', 'planned_arrival_at', 'planned_departure_at',
}
RECORD_COLUMNS = {
    'tenant_id', 'journey_plan_id', 'origin_site_label', 'origin_site_key',
    'destination_site_label', 'destination_site_key', 'route_label',
    'driver_label', 'vehicle_label', 'departure_window_start',
    'departure_window_end', 'arrival_window_start', 'arrival_window_end',
    'rest_stop_plan', 'status', 'created_at', 'created_by', 'updated_at',
    'updated_by', 'status_changed_at', 'approved_at', 'started_at',
    'completed_at', 'cancelled_at', 'revision',
}
EVENT_COLUMNS = {
    'event_id', 'tenant_id', 'journey_plan_id', 'action', 'actor', 'at',
    'detail',
}
FORBIDDEN_KEYS = {
    'contact', 'email', 'phone', 'customer', 'compliance', 'price',
    'pricing', 'cost', 'currency', 'notes', 'description', 'title',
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


def rest_stop(location='rest_alpha', arrival=None, departure=None):
    return {
        'location_label': location,
        'planned_arrival_at': arrival if arrival is not None else BASE + timedelta(hours=10),
        'planned_departure_at': departure if departure is not None else BASE + timedelta(minutes=630),
    }


def all_dict_keys(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from all_dict_keys(item)
    elif isinstance(value, list):
        for item in value:
            yield from all_dict_keys(item)


def base_plan_kwargs(**overrides):
    kwargs = {
        'origin_site_label': 'site_alpha',
        'destination_site_label': 'site_bravo',
        'route_label': 'route_west',
        'driver_label': 'driver_alpha',
        'vehicle_label': 'vehicle_alpha',
        'departure_window_start': DEP_START,
        'departure_window_end': DEP_END,
        'arrival_window_start': ARR_START,
        'arrival_window_end': ARR_END,
        'rest_stop_plan': None,
        'actor': ACTOR,
        'at': None,
        'journey_plan_id': None,
    }
    kwargs.update(overrides)
    return kwargs


class JourneyPlanBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / 'journey_plans.sqlite3'
        self.clock = MutableClock(BASE)
        self._sequence = 0

        def next_id(prefix):
            self._sequence += 1
            return prefix + '%024x' % self._sequence

        self.registry = jp.PilotJourneyPlanRegistry(
            self.path, now=self.clock, id_generator=next_id)
        self.addCleanup(self.registry.close)

    def advance(self, seconds=1):
        self.clock.now += timedelta(seconds=seconds)

    def create(self, tenant=TENANT_A, *, registry=None, **overrides):
        return (registry or self.registry).create_plan(
            tenant, **base_plan_kwargs(**overrides))


class JourneyPlanCreationTests(JourneyPlanBase):
    def test_create_fields_rest_stops_events_aliases_defaults_conflict(self):
        stops = [
            {
                'location_label': 'rest_alpha',
                'planned_arrival_at': '2026-12-22T18:00:00+08:00',
                'planned_departure_at': '2026-12-22T18:30:00+08:00',
            },
            {
                'location_label': 'rest_bravo',
                'planned_arrival_at': BASE + timedelta(hours=11),
                'planned_departure_at': BASE + timedelta(hours=11, minutes=30),
            },
        ]
        plan = self.create(rest_stop_plan=stops)
        self.assertEqual(set(plan), PLAN_KEYS)
        self.assertEqual(plan, {
            'journey_plan_id': 'jpl_' + '0' * 23 + '1',
            'tenant_id': TENANT_A,
            'origin_site_label': 'site_alpha',
            'destination_site_label': 'site_bravo',
            'route_label': 'route_west',
            'driver_label': 'driver_alpha',
            'vehicle_label': 'vehicle_alpha',
            'departure_window_start': iso(DEP_START),
            'departure_window_end': iso(DEP_END),
            'arrival_window_start': iso(ARR_START),
            'arrival_window_end': iso(ARR_END),
            'rest_stop_plan': [
                {
                    'location_label': 'rest_alpha',
                    'planned_arrival_at': iso(BASE + timedelta(hours=10)),
                    'planned_departure_at': iso(
                        BASE + timedelta(hours=10, minutes=30)),
                },
                {
                    'location_label': 'rest_bravo',
                    'planned_arrival_at': iso(BASE + timedelta(hours=11)),
                    'planned_departure_at': iso(
                        BASE + timedelta(hours=11, minutes=30)),
                },
            ],
            'rest_stop_count': 2,
            'status': 'draft',
            'is_draft': True,
            'is_approved': False,
            'is_in_progress': False,
            'is_completed': False,
            'is_cancelled': False,
            'created_at': iso(BASE),
            'created_by': ACTOR,
            'updated_at': iso(BASE),
            'updated_by': ACTOR,
            'status_changed_at': iso(BASE),
            'approved_at': None,
            'started_at': None,
            'completed_at': None,
            'cancelled_at': None,
            'revision': 1,
            'record_source': jp.JOURNEY_PLAN_SOURCE,
            'caller_supplied_only': True,
            'live_gps_feed': False,
            'real_journey_verified': False,
            'external_calls': 0,
        })
        for stop in plan['rest_stop_plan']:
            self.assertEqual(set(stop), REST_STOP_KEYS)
        self.assertIs(plan['caller_supplied_only'], True)
        self.assertIs(plan['live_gps_feed'], False)
        self.assertIs(plan['real_journey_verified'], False)
        self.assertEqual(plan['external_calls'], 0)
        gid = plan['journey_plan_id']
        self.assertEqual(self.registry.get_plan(TENANT_A, gid), plan)
        self.assertEqual(self.registry.get_journey_plan(TENANT_A, gid), plan)
        self.assertIsNone(self.registry.get_plan(
            TENANT_A, 'jpl_' + 'f' * 24))
        self.assertEqual(self.registry.list_plans(TENANT_A),
                         {'items': [plan], 'count': 1})
        self.assertEqual(self.registry.list_journey_plans(TENANT_A),
                         {'items': [plan], 'count': 1})
        events = self.registry.list_events(TENANT_A)
        self.assertEqual(set(events), {'items', 'count'})
        self.assertEqual(events['count'], 1)
        event = events['items'][0]
        self.assertEqual(set(event), EVENT_KEYS)
        self.assertEqual(event['event_id'], 1)
        self.assertEqual(event['tenant_id'], TENANT_A)
        self.assertEqual(event['journey_plan_id'], gid)
        self.assertEqual(event['action'], 'created')
        self.assertEqual(event['actor'], ACTOR)
        self.assertEqual(event['at'], iso(BASE))
        self.assertEqual(event['detail'], {
            'origin_site_label': 'site_alpha',
            'destination_site_label': 'site_bravo',
            'route_label': 'route_west',
            'driver_label': 'driver_alpha',
            'vehicle_label': 'vehicle_alpha',
            'departure_window_start': iso(DEP_START),
            'departure_window_end': iso(DEP_END),
            'arrival_window_start': iso(ARR_START),
            'arrival_window_end': iso(ARR_END),
            'rest_stop_count': 2,
            'status': 'draft',
            'revision': 1,
            'record_source': jp.JOURNEY_PLAN_SOURCE,
        })
        self.assertEqual(self.registry.list_events(
            TENANT_A, journey_plan_id=gid), events)
        self.assertEqual(self.registry.list_events(
            TENANT_A, action='created'), events)
        self.assertEqual(self.registry.list_history(TENANT_A), events)
        self.assertEqual(self.registry.list_audit(TENANT_A), events)
        self.assertEqual(self.registry.list_events(
            TENANT_A, action='status_changed'), {'items': [], 'count': 0})
        # Defaults: system actor, empty rest stops, epoch timestamp and +08.
        self.advance(seconds=5)
        second = self.create(
            origin_site_label='site_charlie', destination_site_label='site_delta',
            actor=None,
            at=(BASE + timedelta(seconds=10)).timestamp(),
            rest_stop_plan=())
        self.assertEqual(second['journey_plan_id'], 'jpl_' + '0' * 23 + '2')
        self.assertEqual(second['created_by'], 'system')
        self.assertEqual(second['updated_by'], 'system')
        self.assertEqual(second['created_at'], iso(BASE + timedelta(seconds=10)))
        self.assertEqual(second['rest_stop_plan'], [])
        self.assertEqual(second['rest_stop_count'], 0)
        self.assertEqual(
            [item['journey_plan_id'] for item in self.registry.list_plans(
                TENANT_A)['items']],
            [second['journey_plan_id'], gid])
        explicit = self.create(
            tenant=TENANT_C, origin_site_label='site_echo',
            destination_site_label='site_foxtrot',
            journey_plan_id='jpl_' + 'a' * 24,
            at='2026-12-22T08:00:00+08:00')
        self.assertEqual(explicit['journey_plan_id'], 'jpl_' + 'a' * 24)
        self.assertEqual(explicit['created_at'], iso(BASE))
        # Duplicate explicit id conflict leaves state/event history unchanged.
        before_plans = self.registry.list_plans(TENANT_C)
        before_events = self.registry.list_events(TENANT_C)
        with self.assertRaises(jp.JourneyPlanConflictError) as caught:
            self.create(
                tenant=TENANT_C, origin_site_label='site_echo',
                destination_site_label='site_foxtrot',
                journey_plan_id='jpl_' + 'a' * 24)
        self.assertEqual(str(caught.exception), 'Journey plan already exists')
        self.assertEqual(self.registry.list_plans(TENANT_C), before_plans)
        self.assertEqual(self.registry.list_events(TENANT_C), before_events)
        # Unknown/extra fields rejected fixed before any state change.
        before_a = self.registry.list_events(TENANT_A)
        with self.assertRaises(jp.JourneyPlanValidationError) as caught:
            self.registry.create_plan(
                TENANT_A, **base_plan_kwargs(), customer_contact='x')
        self.assertEqual(
            str(caught.exception), 'Unsupported fields are not accepted')
        self.assertEqual(self.registry.list_events(TENANT_A), before_a)
        with self.assertRaises(jp.JourneyPlanValidationError) as caught:
            self.registry.update_status(
                TENANT_A, gid, 'approved', price=10)
        self.assertEqual(
            str(caught.exception), 'Unsupported fields are not accepted')
        self.assertEqual(self.registry.list_events(TENANT_A), before_a)
        self.assertEqual(self.registry.get_plan(TENANT_A, gid), plan)
        # Constants, aliases, notice and doc honesty.
        self.assertEqual(jp.JOURNEY_PLAN_FORMAT, 'atlasiq-pilot-journey-plan')
        self.assertEqual(jp.JOURNEY_PLAN_VERSION, 1)
        self.assertEqual(jp.JOURNEY_PLAN_ID_PREFIX, 'jpl_')
        self.assertEqual(
            jp.JOURNEY_PLAN_ID_PATTERN, r'^jpl_[0-9a-f]{24}$')
        self.assertEqual(jp.JOURNEY_PLAN_STATUSES, (
            'draft', 'approved', 'in_progress', 'completed', 'cancelled'))
        self.assertEqual(jp.LEGAL_TRANSITIONS, {
            'draft': ('approved', 'cancelled'),
            'approved': ('in_progress', 'cancelled'),
            'in_progress': ('completed', 'cancelled'),
            'completed': (),
            'cancelled': (),
        })
        self.assertEqual(jp.EVENT_ACTIONS, ('created', 'status_changed'))
        self.assertEqual(jp.JOURNEY_PLAN_SOURCE, 'caller_supplied_synthetic')
        self.assertEqual(jp.MAX_LABEL_LENGTH, 128)
        self.assertEqual(jp.MAX_REST_STOPS, 20)
        self.assertEqual(jp.DEFAULT_QUERY_LIMIT, 200)
        self.assertEqual(jp.MAX_QUERY_LIMIT, 500)
        self.assertEqual(jp.MAX_QUERY_OFFSET, 100000)
        self.assertIn('not live GPS', jp.CALLER_SUPPLIED_ONLY_NOTICE)
        self.assertIn('NOT YET READY FOR PILOTS', jp.__doc__)
        self.assertIs(jp.JourneyPlanRegistry, jp.PilotJourneyPlanRegistry)
        self.assertIs(jp.PilotJourneyPlanStore, jp.PilotJourneyPlanRegistry)
        self.assertIs(jp.JourneyPlanStore, jp.PilotJourneyPlanRegistry)
        self.assertIs(jp.PilotJourneyPlanRegistry.list_history,
                      jp.PilotJourneyPlanRegistry.list_events)
        self.assertIs(jp.PilotJourneyPlanRegistry.list_audit,
                      jp.PilotJourneyPlanRegistry.list_events)
        for name in (
                'PilotJourneyPlanRegistry', 'JourneyPlanRegistry',
                'PilotJourneyPlanStore', 'JourneyPlanStore',
                'JourneyPlanError', 'JourneyPlanValidationError',
                'JourneyPlanSecretError', 'JourneyPlanNotFoundError',
                'JourneyPlanConflictError', 'JourneyPlanStateError',
                'JourneyPlanStorageError', 'CALLER_SUPPLIED_ONLY_NOTICE'):
            self.assertIn(name, jp.__all__)


class JourneyPlanLifecycleTests(JourneyPlanBase):
    def test_legal_lifecycle_milestones_nondecreasing_times_audit_terminal(self):
        plan = self.create()
        gid = plan['journey_plan_id']
        # Approve at explicit time equal to created_at is nondecreasing.
        approved = self.registry.approve_plan(
            TENANT_A, gid, actor=ACTOR_TWO, at=BASE)
        self.assertEqual(approved['status'], 'approved')
        self.assertEqual(approved['revision'], 2)
        self.assertEqual(approved['created_at'], iso(BASE))
        self.assertEqual(approved['updated_at'], iso(BASE))
        self.assertEqual(approved['status_changed_at'], iso(BASE))
        self.assertEqual(approved['approved_at'], iso(BASE))
        self.assertEqual(approved['updated_by'], ACTOR_TWO)
        self.assertEqual(approved['created_by'], ACTOR)
        self.assertEqual(approved['started_at'], None)
        self.assertEqual(approved['completed_at'], None)
        self.assertEqual(approved['cancelled_at'], None)
        self.assertIs(approved['is_approved'], True)
        self.assertIs(approved['is_draft'], False)
        # Timestamp before previous update rejected with no mutation/event.
        before = self.registry.get_plan(TENANT_A, gid)
        before_events = self.registry.list_events(TENANT_A)
        with self.assertRaises(jp.JourneyPlanStateError) as caught:
            self.registry.start_plan(
                TENANT_A, gid, actor=ACTOR_TWO,
                at=BASE - timedelta(microseconds=1))
        self.assertEqual(
            str(caught.exception),
            'Journey plan update time cannot precede the previous update')
        self.assertEqual(self.registry.get_plan(TENANT_A, gid), before)
        self.assertEqual(self.registry.list_events(TENANT_A), before_events)
        # Start via injected clock at a later time.
        self.clock.now = BASE + timedelta(hours=1)
        started = self.registry.start(
            TENANT_A, gid, actor=ACTOR_THREE)
        self.assertEqual(started['status'], 'in_progress')
        self.assertEqual(started['revision'], 3)
        self.assertEqual(started['started_at'], iso(BASE + timedelta(hours=1)))
        self.assertEqual(started['updated_at'], iso(BASE + timedelta(hours=1)))
        self.assertEqual(started['approved_at'], iso(BASE))
        self.assertEqual(started['completed_at'], None)
        # Completion at same instant (nondecreasing) via convenience alias.
        self.clock.now = BASE + timedelta(hours=1)
        completed = self.registry.complete(
            TENANT_A, gid, actor=ACTOR_TWO)
        self.assertEqual(completed['status'], 'completed')
        self.assertEqual(completed['revision'], 4)
        self.assertEqual(completed['completed_at'],
                         iso(BASE + timedelta(hours=1)))
        self.assertEqual(completed['started_at'],
                         iso(BASE + timedelta(hours=1)))
        self.assertIs(completed['is_completed'], True)
        self.assertIs(completed['is_in_progress'], False)
        self.assertEqual(completed['rest_stop_plan'], [])
        self.assertEqual(completed['departure_window_start'], iso(DEP_START))
        # Audit events chronological with structural transition detail.
        events = self.registry.list_events(TENANT_A)
        self.assertEqual(events['count'], 4)
        self.assertEqual([item['event_id'] for item in events['items']],
                         [1, 2, 3, 4])
        self.assertEqual([item['action'] for item in events['items']], [
            'created', 'status_changed', 'status_changed', 'status_changed'])
        self.assertEqual([item['actor'] for item in events['items']], [
            ACTOR, ACTOR_TWO, ACTOR_THREE, ACTOR_TWO])
        self.assertEqual(events['items'][1]['detail'], {
            'from_status': 'draft', 'to_status': 'approved', 'revision': 2})
        self.assertEqual(events['items'][2]['detail'], {
            'from_status': 'approved', 'to_status': 'in_progress',
            'revision': 3})
        self.assertEqual(events['items'][3]['detail'], {
            'from_status': 'in_progress', 'to_status': 'completed',
            'revision': 4})
        # Terminal completed rejects every further transition/time.
        before = self.registry.get_plan(TENANT_A, gid)
        for target in jp.JOURNEY_PLAN_STATUSES:
            with self.subTest(target=target):
                with self.assertRaises(jp.JourneyPlanStateError) as caught:
                    self.registry.update_status(
                        TENANT_A, gid, target, actor=ACTOR,
                        at=BASE + timedelta(hours=2))
                self.assertEqual(
                    str(caught.exception),
                    'Invalid journey plan status transition')
        self.assertEqual(self.registry.get_plan(TENANT_A, gid), before)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 4)
        # Cancel paths from draft/approved/in_progress preserve milestones.
        self.clock.now = BASE
        draft_cancel = self.create(origin_site_label='site_c1',
                                   destination_site_label='site_c2')
        cancelled_draft = self.registry.cancel_plan(
            TENANT_A, draft_cancel['journey_plan_id'], actor=ACTOR_TWO,
            at=BASE)
        self.assertEqual(cancelled_draft['status'], 'cancelled')
        self.assertEqual(cancelled_draft['revision'], 2)
        self.assertEqual(cancelled_draft['cancelled_at'], iso(BASE))
        self.assertEqual(cancelled_draft['approved_at'], None)
        self.assertEqual(cancelled_draft['started_at'], None)
        self.assertEqual(cancelled_draft['completed_at'], None)
        approved_cancel = self.create(origin_site_label='site_d1',
                                      destination_site_label='site_d2')
        aid = approved_cancel['journey_plan_id']
        self.registry.update_status(TENANT_A, aid, 'approved', actor=ACTOR,
                                    at=BASE)
        cancelled_approved = self.registry.update_status(
            TENANT_A, aid, 'cancelled', actor=ACTOR,
            at=BASE + timedelta(minutes=1))
        self.assertEqual(cancelled_approved['approved_at'], iso(BASE))
        self.assertEqual(cancelled_approved['started_at'], None)
        self.assertEqual(cancelled_approved['completed_at'], None)
        self.assertEqual(cancelled_approved['cancelled_at'],
                         iso(BASE + timedelta(minutes=1)))
        active_cancel = self.create(origin_site_label='site_e1',
                                    destination_site_label='site_e2')
        bid = active_cancel['journey_plan_id']
        self.registry.update_status(TENANT_A, bid, 'approved', at=BASE)
        self.registry.update_status(TENANT_A, bid, 'in_progress', at=BASE)
        cancelled_active = self.registry.update_status(
            TENANT_A, bid, 'cancelled', at=BASE)
        self.assertEqual(cancelled_active['approved_at'], iso(BASE))
        self.assertEqual(cancelled_active['started_at'], iso(BASE))
        self.assertEqual(cancelled_active['completed_at'], None)
        self.assertEqual(cancelled_active['cancelled_at'], iso(BASE))
        # Terminal cancelled rejects transitions.
        for target in jp.JOURNEY_PLAN_STATUSES:
            with self.assertRaises(jp.JourneyPlanStateError):
                self.registry.update_status(TENANT_A, bid, target, at=BASE)
        # Illegal transitions from draft/approved/in_progress.
        p = self.create(origin_site_label='site_f1',
                        destination_site_label='site_f2')
        fid = p['journey_plan_id']
        for target in ('draft', 'in_progress', 'completed'):
            with self.assertRaises(jp.JourneyPlanStateError):
                self.registry.update_status(TENANT_A, fid, target, at=BASE)
        self.registry.update_status(TENANT_A, fid, 'approved', at=BASE)
        for target in ('draft', 'approved', 'completed'):
            with self.assertRaises(jp.JourneyPlanStateError):
                self.registry.update_status(TENANT_A, fid, target, at=BASE)
        self.registry.update_status(TENANT_A, fid, 'in_progress', at=BASE)
        for target in ('draft', 'approved', 'in_progress'):
            with self.assertRaises(jp.JourneyPlanStateError):
                self.registry.update_status(TENANT_A, fid, target, at=BASE)
        # Foreign/missing ids generic not-found, no mutation/event leak.
        missing = 'jpl_' + 'f' * 24
        for tenant, target in ((TENANT_A, missing), (TENANT_B, fid)):
            with self.assertRaises(jp.JourneyPlanNotFoundError) as caught:
                self.registry.update_status(
                    tenant, target, 'approved', at=BASE)
            self.assertEqual(str(caught.exception), 'Journey plan not found')
            with self.assertRaises(jp.JourneyPlanNotFoundError):
                self.registry.cancel_plan(tenant, target, at=BASE)
        self.assertEqual(self.registry.list_events(TENANT_A,
                         journey_plan_id=fid)['count'], 3)
        self.assertEqual(self.registry.list_events(TENANT_B)['count'], 0)
        # Invalid target/actor/time validation fixed and secret-free.
        for bad_status in (None, '', 'booked', 'APPROVED', 3, True,
                           SECRET_SENTINEL):
            with self.assertRaises(jp.JourneyPlanValidationError) as caught:
                self.registry.update_status(TENANT_A, fid, bad_status, at=BASE)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_actor in (3, [], '', 'bad actor', 'a' * 255, SECRET_LABEL):
            with self.assertRaises(jp.JourneyPlanValidationError) as caught:
                self.registry.cancel_plan(
                    TENANT_A, fid, actor=bad_actor, at=BASE)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_at in ('bad', True, [], datetime(2026, 12, 22, 0, 0),
                       SECRET_SENTINEL):
            with self.assertRaises(jp.JourneyPlanValidationError) as caught:
                self.registry.cancel_plan(TENANT_A, fid, at=bad_at)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.registry.get_plan(TENANT_A, fid)['status'],
                         'in_progress')


class JourneyPlanValidationTests(JourneyPlanBase):
    def test_labels_pii_secret_windows_rest_stops_bounds_no_mutation(self):
        valid = base_plan_kwargs()
        # Tenant/labels: opaque ASCII labels only; emails/spaces/PII rejected.
        bad_labels = (
            None, '', ' leading', 'trailing ', 'bad label', 'bad@email.test',
            'http://example.test', 'bad/label', '+61400000000', 'a' * 129,
            7, True, ['label'], {'label': 'x'}, 'bad\nlabel',
            SECRET_LABEL, 'token=' + SECRET_SENTINEL)
        for field in ('origin_site_label', 'destination_site_label',
                      'route_label', 'driver_label', 'vehicle_label'):
            for bad in bad_labels:
                with self.subTest(field=field, value=repr(bad)):
                    with self.assertRaises(
                            jp.JourneyPlanValidationError) as caught:
                        self.create(TENANT_C, **{field: bad})
                    self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        short_bad = tuple(bad for bad in bad_labels if bad != 'a' * 129)
        for bad in short_bad + ('a' * 201,):
            with self.assertRaises(jp.JourneyPlanValidationError) as caught:
                self.create(bad)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_actor in (short_bad + ('a' * 255,)):
            if bad_actor is None:
                continue
            with self.assertRaises(jp.JourneyPlanValidationError) as caught:
                self.create(TENANT_C, actor=bad_actor)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        with self.assertRaises(jp.JourneyPlanSecretError) as caught:
            self.create(TENANT_C, route_label=SECRET_LABEL)
        self.assertEqual(
            str(caught.exception),
            'route_label must not contain secret-like values')
        with self.assertRaises(jp.JourneyPlanValidationError) as caught:
            self.create(TENANT_C, origin_site_label='Site_Alpha',
                        destination_site_label='site_alpha')
        self.assertEqual(
            str(caught.exception),
            'origin_site_label and destination_site_label must differ')
        # Window types, awareness, ordering and boundaries.
        bad_instants = (
            None, '', 'bad', True, [], datetime(2026, 12, 22, 8, 0),
            float('nan'), float('inf'), SECRET_SENTINEL, 10 ** 20)
        for field in ('departure_window_start', 'departure_window_end',
                      'arrival_window_start', 'arrival_window_end'):
            for bad in bad_instants:
                with self.subTest(field=field, value=repr(bad)):
                    with self.assertRaises(
                            jp.JourneyPlanValidationError) as caught:
                        self.create(TENANT_C, **{field: bad})
                    self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        with self.assertRaises(jp.JourneyPlanValidationError) as caught:
            self.create(TENANT_C, departure_window_end=DEP_START)
        self.assertEqual(
            str(caught.exception),
            'departure_window_end must be after departure_window_start')
        with self.assertRaises(jp.JourneyPlanValidationError) as caught:
            self.create(TENANT_C, arrival_window_start=ARR_END,
                        arrival_window_end=ARR_END)
        self.assertEqual(
            str(caught.exception),
            'arrival_window_end must be after arrival_window_start')
        with self.assertRaises(jp.JourneyPlanValidationError) as caught:
            self.create(TENANT_C, arrival_window_start=(
                DEP_END - timedelta(microseconds=1)))
        self.assertEqual(
            str(caught.exception),
            'arrival_window_start must not be before departure_window_end')
        # Valid boundary: arrival_start == departure_end and all timestamp forms.
        boundary = self.create(
            tenant=TENANT_C,
            origin_site_label='site_boundary_a',
            destination_site_label='site_boundary_b',
            departure_window_start=DEP_START.timestamp(),
            departure_window_end=iso(DEP_END),
            arrival_window_start=iso(DEP_END),
            arrival_window_end=ARR_END)
        self.assertEqual(boundary['departure_window_start'], iso(DEP_START))
        self.assertEqual(boundary['arrival_window_start'], iso(DEP_END))
        self.assertEqual(boundary['arrival_window_end'], iso(ARR_END))
        self.assertEqual(self.registry.list_plans(TENANT_C)['count'], 1)
        self.assertEqual(self.registry.list_events(TENANT_C)['count'], 1)


class JourneyPlanRestStopAndQueryTests(JourneyPlanBase):
    def test_rest_stops_windows_queries_filters_pagination_events(self):
        # Valid boundary rest stops: start at departure_start, next starts at
        # previous departure, last ends at arrival_end; max 20 accepted.
        boundary_stops = [
            rest_stop('rest_one', DEP_START, DEP_START + timedelta(minutes=10)),
            rest_stop('rest_two', DEP_START + timedelta(minutes=10),
                      DEP_START + timedelta(minutes=20)),
            rest_stop('rest_three', ARR_END - timedelta(minutes=20), ARR_END),
        ]
        boundary = self.create(
            tenant=TENANT_C, origin_site_label='site_b1',
            destination_site_label='site_b2',
            departure_window_start=DEP_START.timestamp(),
            arrival_window_start=iso(DEP_END),
            arrival_window_end='2027-01-01T00:00:00+08:00',
            rest_stop_plan=boundary_stops)
        self.assertEqual(boundary['rest_stop_count'], 3)
        self.assertEqual(boundary['departure_window_start'], iso(DEP_START))
        self.assertEqual(boundary['arrival_window_end'],
                         iso(datetime(2026, 12, 31, 16, 0,
                                      tzinfo=timezone.utc)))
        # Max 20 entries accepted.
        twenty = [
            rest_stop('rest_%02d' % index,
                      DEP_START + timedelta(minutes=index * 10),
                      DEP_START + timedelta(minutes=index * 10 + 5))
            for index in range(20)
        ]
        maxed = self.create(
            tenant=TENANT_C, origin_site_label='site_m1',
            destination_site_label='site_m2', rest_stop_plan=twenty)
        self.assertEqual(maxed['rest_stop_count'], 20)
        # Invalid rest stop types/count/entries/windows/empty/secret.
        for bad in ('text', {'location_label': 'x'}, {1, 2}, 7):
            with self.assertRaises(jp.JourneyPlanValidationError) as caught:
                self.create(tenant=TENANT_C, origin_site_label='site_x1',
                            destination_site_label='site_x2',
                            rest_stop_plan=bad)
            self.assertEqual(
                str(caught.exception), 'rest_stop_plan must be a list or tuple')
        too_many = [
            rest_stop('rest_%02d' % index,
                      DEP_START + timedelta(minutes=index),
                      DEP_START + timedelta(minutes=index, seconds=30))
            for index in range(21)
        ]
        with self.assertRaises(jp.JourneyPlanValidationError) as caught:
            self.create(tenant=TENANT_C, origin_site_label='site_x1',
                        destination_site_label='site_x2',
                        rest_stop_plan=too_many)
        self.assertEqual(
            str(caught.exception),
            'rest_stop_plan must contain at most 20 entries')
        bad_entries = (
            'not-a-dict',
            {},
            {'location_label': 'rest_x'},
            {**rest_stop(), 'extra': 'x'},
            rest_stop('bad label'),
            rest_stop('rest_x', 'bad', 'bad'),
            rest_stop('rest_x', datetime(2026, 12, 22, 10, 0),
                      datetime(2026, 12, 22, 11, 0)),
            rest_stop('rest_x', SECRET_SENTINEL),
        )
        for bad in bad_entries:
            with self.subTest(entry=bad):
                with self.assertRaises(jp.JourneyPlanValidationError) as caught:
                    self.create(tenant=TENANT_C, origin_site_label='site_x1',
                                destination_site_label='site_x2',
                                rest_stop_plan=[bad])
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        with self.assertRaises(jp.JourneyPlanValidationError) as caught:
            self.create(tenant=TENANT_C, origin_site_label='site_x1',
                        destination_site_label='site_x2',
                        rest_stop_plan=[rest_stop(
                            'rest_x', DEP_START + timedelta(minutes=30),
                            DEP_START + timedelta(minutes=30))])
        self.assertEqual(
            str(caught.exception),
            'rest_stop_plan planned_departure_at must be after '
            'planned_arrival_at')
        for arrival, departure in (
                (DEP_START - timedelta(seconds=1), DEP_START),
                (ARR_END, ARR_END + timedelta(seconds=1))):
            with self.assertRaises(jp.JourneyPlanValidationError) as caught:
                self.create(tenant=TENANT_C, origin_site_label='site_x1',
                            destination_site_label='site_x2',
                            rest_stop_plan=[rest_stop('rest_x', arrival,
                                                      departure)])
            self.assertEqual(
                str(caught.exception),
                'rest_stop_plan entries must fall within the journey windows')
        with self.assertRaises(jp.JourneyPlanValidationError) as caught:
            self.create(
                tenant=TENANT_C, origin_site_label='site_x1',
                destination_site_label='site_x2',
                rest_stop_plan=[
                    rest_stop('rest_b', BASE + timedelta(hours=11),
                              BASE + timedelta(hours=11, minutes=30)),
                    rest_stop('rest_a', BASE + timedelta(hours=10),
                              BASE + timedelta(hours=10, minutes=30)),
                ])
        self.assertEqual(
            str(caught.exception),
            'rest_stop_plan entries must be chronological')
        with self.assertRaises(jp.JourneyPlanSecretError) as caught:
            self.create(tenant=TENANT_C, origin_site_label='site_x1',
                        destination_site_label='site_x2',
                        rest_stop_plan=[rest_stop(SECRET_LABEL)])
        self.assertEqual(
            str(caught.exception),
            'rest_stop location_label must not contain secret-like values')
        # No failed create wrote records/events beyond known boundary/maxed.
        self.assertEqual(self.registry.list_plans(TENANT_C)['count'], 2)
        self.assertEqual(self.registry.list_events(TENANT_C)['count'], 2)
        # Listing/order/filters/pagination on main tenant.
        self.clock.now = BASE
        first = self.create(
            journey_plan_id='jpl_' + '0' * 23 + 'b',
            origin_site_label='site_alpha', destination_site_label='site_bravo',
            route_label='route_west', driver_label='driver_alpha',
            vehicle_label='vehicle_alpha', actor=ACTOR)
        second = self.create(
            journey_plan_id='jpl_' + '0' * 23 + 'a',
            origin_site_label='site_alpha', destination_site_label='site_charlie',
            route_label='route_east', driver_label='driver_bravo',
            vehicle_label='vehicle_bravo', actor=ACTOR_TWO)
        self.clock.now = BASE + timedelta(seconds=5)
        third = self.create(
            origin_site_label='site_bravo', destination_site_label='site_alpha',
            route_label='route_north', driver_label='driver_alpha',
            vehicle_label='vehicle_alpha', actor=ACTOR)
        self.registry.update_status(
            TENANT_A, first['journey_plan_id'], 'approved', at=BASE)
        listed = self.registry.list_plans(TENANT_A)
        self.assertEqual(listed['count'], 3)
        self.assertEqual(
            [item['journey_plan_id'] for item in listed['items']],
            [third['journey_plan_id'], second['journey_plan_id'],
             first['journey_plan_id']])
        # Same created_at tie orders by journey_plan_id ASC (a before b).
        self.assertEqual(
            [item['journey_plan_id'] for item in self.registry.list_plans(
                TENANT_A, origin_site_label='site_alpha')['items']],
            [second['journey_plan_id'], first['journey_plan_id']])
        self.assertEqual(
            [item['journey_plan_id'] for item in self.registry.list_plans(
                TENANT_A, status='draft', limit=1)['items']],
            [third['journey_plan_id']])
        self.assertEqual(
            [item['journey_plan_id'] for item in self.registry.list_plans(
                TENANT_A, status='approved')['items']],
            [first['journey_plan_id']])
        self.assertEqual(self.registry.list_plans(
            TENANT_A, origin_site_label='SITE_ALPHA')['count'], 2)
        self.assertEqual(
            [item['journey_plan_id'] for item in self.registry.list_plans(
                TENANT_A, origin_site_label='site_alpha',
                destination_site_label='site_charlie')['items']],
            [second['journey_plan_id']])
        self.assertEqual(
            [item['journey_plan_id'] for item in self.registry.list_plans(
                TENANT_A, destination_site_label='site_alpha')['items']],
            [third['journey_plan_id']])
        self.assertEqual(
            [item['journey_plan_id'] for item in self.registry.list_plans(
                TENANT_A, route_label='route_west')['items']],
            [first['journey_plan_id']])
        self.assertEqual(
            [item['journey_plan_id'] for item in self.registry.list_plans(
                TENANT_A, driver_label='driver_alpha')['items']],
            [third['journey_plan_id'], first['journey_plan_id']])
        self.assertEqual(
            [item['journey_plan_id'] for item in self.registry.list_plans(
                TENANT_A, vehicle_label='vehicle_bravo')['items']],
            [second['journey_plan_id']])
        self.assertEqual(self.registry.list_plans(
            TENANT_A, driver_label='driver_missing')['count'], 0)
        self.assertEqual(
            [item['journey_plan_id'] for item in self.registry.list_plans(
                TENANT_A, limit=2, offset=0)['items']],
            [third['journey_plan_id'], second['journey_plan_id']])
        self.assertEqual(
            [item['journey_plan_id'] for item in self.registry.list_plans(
                TENANT_A, limit=2, offset=2)['items']],
            [first['journey_plan_id']])
        self.assertEqual(self.registry.list_plans(
            TENANT_A, limit=2, offset=10)['count'], 0)
        # Event filters/ordering/pagination and validation.
        self.registry.update_status(
            TENANT_A, third['journey_plan_id'], 'approved',
            at=BASE + timedelta(seconds=6))
        all_events = self.registry.list_events(TENANT_A)
        self.assertEqual(all_events['count'], 5)
        event_ids = [item['event_id'] for item in all_events['items']]
        self.assertEqual(len(set(event_ids)), 5)
        self.assertEqual(event_ids, sorted(event_ids))
        self.assertEqual([item['action'] for item in all_events['items']],
                         ['created', 'created', 'created', 'status_changed',
                          'status_changed'])
        self.assertEqual(self.registry.list_events(
            TENANT_A, journey_plan_id=first['journey_plan_id'])['count'], 2)
        self.assertEqual(self.registry.list_events(
            TENANT_A, action='status_changed')['count'], 2)
        self.assertEqual(
            [item['event_id'] for item in self.registry.list_events(
                TENANT_A, limit=2, offset=1)['items']],
            event_ids[1:3])
        self.assertEqual(self.registry.list_events(
            TENANT_A, journey_plan_id='jpl_' + 'f' * 24)['count'], 0)
        # Invalid query validation secret-free.
        secret_text = '@invalid ' + SECRET_SENTINEL
        for kwargs in (
                {'status': 'booked'}, {'status': True},
                {'origin_site_label': 'bad label'},
                {'destination_site_label': 'bad@email.test'},
                {'route_label': SECRET_LABEL},
                {'driver_label': ''}, {'vehicle_label': 'a' * 129},
                {'limit': 0}, {'limit': 501}, {'limit': True},
                {'limit': 1.5}, {'offset': -1}, {'offset': 100001},
                {'offset': True}):
            with self.subTest(query=kwargs):
                with self.assertRaises(jp.JourneyPlanValidationError) as caught:
                    self.registry.list_plans(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
                self.assertNotIn(secret_text, str(caught.exception))
        for kwargs in (
                {'journey_plan_id': 'bad id'},
                {'journey_plan_id': 'jpl_bad'},
                {'journey_plan_id': 'jpl_' + 'g' * 24},
                {'journey_plan_id': SECRET_SENTINEL},
                {'action': 'approved'}, {'action': 'created '},
                {'action': 3}, {'action': True},
                {'action': SECRET_SENTINEL},
                {'limit': 0}, {'limit': 501}, {'limit': True},
                {'offset': -1}, {'offset': 100001}, {'offset': True}):
            with self.subTest(events=kwargs):
                with self.assertRaises(jp.JourneyPlanValidationError) as caught:
                    self.registry.list_events(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_id in (None, '', ' jpl_x', 'jpl_bad', 'jpl_' + 'g' * 24,
                       3, True, SECRET_LABEL):
            with self.assertRaises(jp.JourneyPlanValidationError) as caught:
                self.registry.get_plan(TENANT_A, bad_id)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.registry.list_events(TENANT_A), all_events)
        # Unknown kwargs on read/update are rejected by signature/helper.
        with self.assertRaises(TypeError):
            self.registry.list_plans(TENANT_A, customer='x')
        with self.assertRaises(TypeError):
            self.registry.get_plan(TENANT_A, first['journey_plan_id'],
                                   live_gps=True)


class JourneyPlanIsolationPersistenceTests(JourneyPlanBase):
    def test_tenant_isolation_and_private_persistence_triggers_schema(self):
        # Strict tenant isolation with same explicit id/labels and independent
        # lifecycle/events.
        fixed_id = 'jpl_' + '1' * 24
        fence_a = self.create(
            TENANT_A, journey_plan_id=fixed_id, actor=ACTOR,
            rest_stop_plan=[rest_stop('rest_alpha')])
        fence_b = self.create(
            TENANT_B, journey_plan_id=fixed_id, actor=ACTOR_TWO,
            route_label='route_other',
            rest_stop_plan=[rest_stop('rest_bravo')])
        self.assertEqual(fence_a['journey_plan_id'], fixed_id)
        self.assertEqual(fence_b['journey_plan_id'], fixed_id)
        self.assertEqual(fence_a['tenant_id'], TENANT_A)
        self.assertEqual(fence_b['tenant_id'], TENANT_B)
        self.assertEqual(fence_a['route_label'], 'route_west')
        self.assertEqual(fence_b['route_label'], 'route_other')
        self.assertEqual(fence_a['created_by'], ACTOR)
        self.assertEqual(fence_b['created_by'], ACTOR_TWO)
        self.assertEqual(self.registry.get_plan(TENANT_A, fixed_id), fence_a)
        self.assertEqual(self.registry.get_plan(TENANT_B, fixed_id), fence_b)
        updated_a = self.registry.approve_plan(
            TENANT_A, fixed_id, actor=ACTOR, at=BASE)
        self.assertEqual(updated_a['status'], 'approved')
        self.assertEqual(self.registry.get_plan(TENANT_B, fixed_id)['status'],
                         'draft')
        self.assertEqual(self.registry.list_plans(TENANT_A)['count'], 1)
        self.assertEqual(self.registry.list_plans(TENANT_B)['count'], 1)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 2)
        self.assertEqual(self.registry.list_events(TENANT_B)['count'], 1)
        self.assertEqual(
            self.registry.list_events(TENANT_B)['items'][0]['action'],
            'created')
        self.assertEqual(self.registry.list_events(TENANT_B)['items'][0][
            'journey_plan_id'], fixed_id)
        # Foreign tenant C sees nothing and cannot mutate A/B.
        self.assertIsNone(self.registry.get_plan(TENANT_C, fixed_id))
        self.assertEqual(self.registry.list_plans(TENANT_C)['count'], 0)
        self.assertEqual(self.registry.list_events(TENANT_C)['count'], 0)
        for method in ('approve_plan', 'cancel_plan', 'start_plan'):
            with self.assertRaises(jp.JourneyPlanNotFoundError) as caught:
                getattr(self.registry, method)(TENANT_C, fixed_id, at=BASE)
            self.assertEqual(str(caught.exception), 'Journey plan not found')
        self.assertEqual(self.registry.get_plan(TENANT_A, fixed_id),
                         updated_a)
        self.assertEqual(self.registry.get_plan(TENANT_B, fixed_id), fence_b)
        # Duplicate explicit id within same tenant conflict no mutation.
        before_c = self.registry.list_events(TENANT_B)
        with self.assertRaises(jp.JourneyPlanConflictError) as caught:
            self.create(TENANT_B, journey_plan_id=fixed_id)
        self.assertEqual(str(caught.exception), 'Journey plan already exists')
        self.assertEqual(self.registry.list_events(TENANT_B), before_c)
        # Private nested path permissions 0600/0700, reopen/context/close.
        nested_dir = self.root / 'nested' / 'private'
        path = nested_dir / 'journey.sqlite3'
        clock = MutableClock(BASE)
        fixed = 'jpl_' + '2' * 24

        def fixed_generator(prefix):
            return fixed

        registry = jp.PilotJourneyPlanRegistry(
            path, now=clock, id_generator=fixed_generator)
        try:
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
            plan = registry.create_plan(TENANT_A, **base_plan_kwargs(
                journey_plan_id=None, rest_stop_plan=[rest_stop('rest_x')]))
            self.assertEqual(plan['journey_plan_id'], fixed)
            approved = registry.approve_plan(TENANT_A, fixed, at=BASE)
            self.assertEqual(approved['status'], 'approved')
            # Exhausted fixed generator retries then fails without writes.
            before_plans = registry.list_plans(TENANT_A)
            before_events = registry.list_events(TENANT_A)
            with self.assertRaises(jp.JourneyPlanStorageError) as caught:
                registry.create_plan(TENANT_A, **base_plan_kwargs())
            self.assertEqual(
                str(caught.exception), 'Could not allocate journey plan id')
            self.assertEqual(registry.list_plans(TENANT_A), before_plans)
            self.assertEqual(registry.list_events(TENANT_A), before_events)
        finally:
            registry.close()
        with jp.PilotJourneyPlanRegistry(path, now=lambda: BASE) as reopened:
            self.assertIsInstance(reopened, jp.JourneyPlanRegistry)
            self.assertIsInstance(reopened, jp.JourneyPlanStore)
            self.assertEqual(reopened.get_plan(TENANT_A, fixed), approved)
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
                        TENANT_A, fixed, 'cancelled', at=BASE)):
                with self.assertRaises(jp.JourneyPlanStorageError) as caught:
                    call()
                self.assertEqual(
                    str(caught.exception),
                    'Journey plan registry storage unavailable')
        # Schema columns, no extra tables, raw bytes, triggers.
        with sqlite3.connect(path) as db:
            tables = {row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
                " AND name NOT LIKE 'sqlite_%'")}
            self.assertEqual(tables, {
                jp.RECORDS_TABLE, jp.EVENTS_TABLE})
            columns = {
                table: {row[1] for row in db.execute(
                    'PRAGMA table_info(' + table + ')')}
                for table in tables
            }
            self.assertEqual(columns[jp.RECORDS_TABLE], RECORD_COLUMNS)
            self.assertEqual(columns[jp.EVENTS_TABLE], EVENT_COLUMNS)
            forbidden_columns = (
                'contact', 'email', 'phone', 'customer', 'compliance',
                'price', 'pricing', 'cost', 'currency', 'gps', 'telematics',
                'device', 'provider', 'url', 'tracking', 'notes',
                'description', 'title', 'free_text', 'password', 'secret',
                'token')
            for table_columns in columns.values():
                for column in table_columns:
                    lowered = column.lower()
                    for marker in forbidden_columns:
                        self.assertNotIn(marker, lowered)
            # Reject DELETE and immutable/illegal/tampered UPDATEs on record.
            update_base = (
                'UPDATE ' + jp.RECORDS_TABLE + ' SET ')
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute('DELETE FROM ' + jp.RECORDS_TABLE
                           + ' WHERE tenant_id=? AND journey_plan_id=?',
                           (TENANT_A, fixed))
            legal_lifecycle = (
                "status='in_progress', revision=revision+1,"
                " started_at='2026-12-22T00:10:00.000000+00:00',"
                " updated_at='2026-12-22T00:10:00.000000+00:00',"
                ' updated_by=updated_by,'
                " status_changed_at='2026-12-22T00:10:00.000000+00:00'")
            illegal_updates = (
                (update_base + "route_label='tamper',"
                 + legal_lifecycle
                 + ' WHERE tenant_id=? AND journey_plan_id=?'),
                (update_base + "rest_stop_plan='[]',"
                 + legal_lifecycle
                 + ' WHERE tenant_id=? AND journey_plan_id=?'),
                (update_base + "origin_site_key='tamper',"
                 + legal_lifecycle
                 + ' WHERE tenant_id=? AND journey_plan_id=?'),
                (update_base + "created_by='tamper',"
                 + legal_lifecycle
                 + ' WHERE tenant_id=? AND journey_plan_id=?'),
                (update_base + "status='cancelled', revision=revision+1,"
                 " updated_at='2026-12-22T00:00:00.000000+00:00',"
                 ' updated_by=updated_by,'
                 " status_changed_at='2026-12-22T00:00:00.000000+00:00'"
                 ' WHERE tenant_id=? AND journey_plan_id=?'),
                (update_base + "status='approved', revision=revision+2,"
                 ' approved_at=approved_at,'
                 ' updated_at=updated_at, updated_by=updated_by,'
                 ' status_changed_at=status_changed_at'
                 ' WHERE tenant_id=? AND journey_plan_id=?'),
                (update_base + "status='approved', revision=revision+1,"
                 " approved_at='2026-12-22T00:00:00.000000+00:00',"
                 " updated_at='2025-01-01T00:00:00.000000+00:00',"
                 ' updated_by=updated_by,'
                 " status_changed_at='2025-01-01T00:00:00.000000+00:00'"
                 ' WHERE tenant_id=? AND journey_plan_id=?'),
                (update_base
                 + "status='in_progress', revision=revision+1,"
                 " updated_at='2026-12-22T00:10:00.000000+00:00',"
                 ' updated_by=updated_by,'
                 " status_changed_at='2026-12-22T00:10:00.000000+00:00'"
                 ' WHERE tenant_id=? AND journey_plan_id=?'),
            )
            for statement in illegal_updates:
                with self.assertRaises(sqlite3.DatabaseError):
                    db.execute(statement, (TENANT_A, fixed))
            # Events append-only.
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute('DELETE FROM ' + jp.EVENTS_TABLE
                           + ' WHERE tenant_id=?', (TENANT_A,))
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute('UPDATE ' + jp.EVENTS_TABLE
                           + " SET actor='tamper' WHERE tenant_id=?",
                           (TENANT_A,))
            row = db.execute(
                'SELECT origin_site_label, destination_site_label,'
                ' route_label, driver_label, vehicle_label, status,'
                ' approved_at, revision, rest_stop_plan FROM '
                + jp.RECORDS_TABLE
                + ' WHERE tenant_id=? AND journey_plan_id=?',
                (TENANT_A, fixed)).fetchone()
            self.assertEqual(row[0], 'site_alpha')
            self.assertEqual(row[1], 'site_bravo')
            self.assertEqual(row[2], 'route_west')
            self.assertEqual(row[3], 'driver_alpha')
            self.assertEqual(row[4], 'vehicle_alpha')
            self.assertEqual(row[5], 'approved')
            self.assertEqual(row[6], iso(BASE))
            self.assertEqual(row[7], 2)
            self.assertEqual(json.loads(row[8])[0]['location_label'], 'rest_x')
            self.assertEqual(db.execute(
                'SELECT COUNT(*) FROM ' + jp.EVENTS_TABLE
                + ' WHERE tenant_id=?', (TENANT_A,)).fetchone()[0], 2)
        raw = path.read_bytes().lower()
        self.assertNotIn(SECRET_SENTINEL.lower().encode(), raw)
        for marker in (b'password', b'secret', b'contact', b'email',
                       b'price', b'customer', b'telematics',
                       b'free_text'):
            self.assertNotIn(marker, raw)
        # Memory context manager, aliases and closed-store refusals.
        with jp.PilotJourneyPlanRegistry(
                ':memory:', now=MutableClock(BASE)) as memory:
            self.assertIsInstance(memory, jp.JourneyPlanStore)
            created = memory.create_journey_plan(
                TENANT_A, **base_plan_kwargs())
            done = memory.cancel(
                TENANT_A, created['journey_plan_id'], at=BASE)
            self.assertEqual(done['status'], 'cancelled')
        for call in (
                lambda: memory.get_plan(TENANT_A, created['journey_plan_id']),
                lambda: memory.list_plans(TENANT_A),
                lambda: memory.list_events(TENANT_A),
                lambda: memory.create_plan(TENANT_A, **base_plan_kwargs()),
                lambda: memory.update_status(
                    TENANT_A, created['journey_plan_id'], 'approved',
                    at=BASE)):
            with self.assertRaises(jp.JourneyPlanStorageError) as caught:
                call()
            self.assertEqual(
                str(caught.exception),
                'Journey plan registry storage unavailable')


class JourneyPlanSafetyHygieneTests(JourneyPlanBase):
    def test_clock_generator_paths_imports_hygiene_and_honesty_fields(self):
        valid = base_plan_kwargs()
        for bad_now in (42, 'clock', []):
            with self.assertRaises(jp.JourneyPlanValidationError) as caught:
                jp.PilotJourneyPlanRegistry(':memory:', now=bad_now)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_gen in (42, 'gen', []):
            with self.assertRaises(jp.JourneyPlanValidationError) as caught:
                jp.PilotJourneyPlanRegistry(
                    ':memory:', now=lambda: BASE, id_generator=bad_gen)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        with self.assertRaises(jp.JourneyPlanValidationError) as caught:
            jp.PilotJourneyPlanRegistry(None)
        self.assertEqual(str(caught.exception), 'path is invalid')
        with self.assertRaises(jp.JourneyPlanValidationError) as caught:
            jp.PilotJourneyPlanRegistry(self.root / 'x' / 'y',
                                        now=lambda: BASE, id_generator=3)
        self.assertIn('id_generator', str(caught.exception))
        as_dir = self.root / 'as_dir'
        as_dir.mkdir(mode=0o700)
        with self.assertRaises(jp.JourneyPlanStorageError) as caught:
            jp.PilotJourneyPlanRegistry(as_dir)
        self.assertEqual(
            str(caught.exception),
            'Journey plan registry storage unavailable')
        link = self.root / 'link.sqlite3'
        link.symlink_to(self.root / 'target.sqlite3')
        with self.assertRaises(jp.JourneyPlanStorageError):
            jp.PilotJourneyPlanRegistry(link)
        # Runtime bad clocks fail closed fixed/secret-free.
        bad_clocks = (
            lambda: (_ for _ in ()).throw(RuntimeError(SECRET_SENTINEL)),
            lambda: datetime(2026, 12, 22, 0, 0),
            lambda: float('nan'),
            lambda: SECRET_SENTINEL,
            lambda: True,
            lambda: 10 ** 20,
        )
        for bad_clock in bad_clocks:
            registry = jp.PilotJourneyPlanRegistry(':memory:', now=bad_clock)
            try:
                with self.assertRaises(jp.JourneyPlanError) as caught:
                    registry.create_plan(TENANT_A, **valid)
                self.assertEqual(str(caught.exception),
                                 'Journey plan clock is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
            finally:
                registry.close()
        bad_generators = (
            lambda prefix: (_ for _ in ()).throw(
                RuntimeError(SECRET_SENTINEL)),
            lambda prefix: SECRET_SENTINEL,
            lambda prefix: SECRET_LABEL,
            lambda prefix: 'jpl_bad',
            lambda prefix: 'geo_' + '0' * 24,
            lambda prefix: 123,
            lambda prefix: None,
        )
        for bad_generator in bad_generators:
            registry = jp.PilotJourneyPlanRegistry(
                ':memory:', now=lambda: BASE, id_generator=bad_generator)
            try:
                with self.assertRaises(jp.JourneyPlanError) as caught:
                    registry.create_plan(TENANT_A, **valid)
                self.assertEqual(
                    str(caught.exception),
                    'Journey plan id generator is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
            finally:
                registry.close()
        # Import guard: stdlib + prepare_private_sqlite only, no sibling/network.
        source_path = Path(jp.__file__)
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
                'pilot_consignments', 'pilot_shift_handovers',
                'pilot_shift_roster', 'pilot_driver_registry',
                'pilot_vehicle_registry', 'pilot_route_registry',
                'pilot_inspections', 'pilot_permits'):
            self.assertNotIn(forbidden_module, imported)
        # Error hierarchy, codes/status and fixed messages.
        for error_type in (
                jp.JourneyPlanValidationError, jp.JourneyPlanSecretError,
                jp.JourneyPlanNotFoundError, jp.JourneyPlanConflictError,
                jp.JourneyPlanStateError, jp.JourneyPlanStorageError):
            self.assertTrue(issubclass(error_type, jp.JourneyPlanError))
            self.assertTrue(issubclass(error_type, ValueError))
            self.assertIsInstance(error_type.status, int)
            self.assertIsInstance(error_type.code, str)
        self.assertTrue(issubclass(jp.JourneyPlanSecretError,
                                   jp.JourneyPlanValidationError))
        # Public records/events carry no forbidden contact/price/secret keys.
        plan = self.create()
        gid = plan['journey_plan_id']
        approved = self.registry.approve_plan(TENANT_A, gid, at=BASE)
        for payload in (plan, approved, self.registry.list_plans(TENANT_A),
                        self.registry.list_events(TENANT_A)):
            keys = {key.lower() for key in all_dict_keys(payload)}
            self.assertFalse(keys & FORBIDDEN_KEYS, keys & FORBIDDEN_KEYS)
            self.assertNotIn(SECRET_SENTINEL,
                             json.dumps(payload, sort_keys=True))
        self.assertIs(plan['caller_supplied_only'], True)
        self.assertIs(plan['live_gps_feed'], False)
        self.assertIs(plan['real_journey_verified'], False)
        self.assertEqual(plan['external_calls'], 0)
        self.assertEqual(plan['record_source'],
                         'caller_supplied_synthetic')
        self.assertIn('NOT YET READY FOR PILOTS', jp.__doc__)
        self.assertIn('live GPS/telematics', jp.__doc__)
        self.assertIn('label-only', jp.__doc__)


if __name__ == '__main__':
    unittest.main()
