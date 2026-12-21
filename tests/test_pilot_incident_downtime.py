"""A376 deterministic synthetic tests for tenant incident/downtime registry.

Disposable temp SQLite/in-memory fixtures, injected clocks/id generators and
synthetic labels only. No real incidents, customers, compliance claims,
network/provider/email/deployment calls, prices or secrets are used. Proves
label-only tenant records (site/asset/category/severity/root-cause/action),
opened/acknowledged/resolved/closed lifecycle timestamps, computed downtime
minutes, open-incident and downtime-by-site summaries, A321 severity
composition, strict tenant isolation, append-only audit history, private
persistence/triggers and secret-free errors.
"""
import ast
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline import pilot_incident_downtime as itd
from corridor_lifeline import pilot_incidents as existing_incidents

BASE = datetime(2026, 12, 21, 0, 0, 0, tzinfo=timezone.utc)
TENANT_A = 'ten_a376_alpha'
TENANT_B = 'ten_a376_bravo'
TENANT_C = 'ten_a376_charlie'
ACTOR = 'synthetic-admin-a376@example.invalid'
ACTOR_TWO = 'synthetic-operator-a376@example.invalid'
ACTOR_THREE = 'synthetic-closer-a376@example.invalid'
SECRET_SENTINEL = 'SYNTHETIC-A376-SECRET-8e2b'
RECORD_KEYS = {
    'incident_id', 'tenant_id', 'site_label', 'asset_label',
    'category_label', 'severity', 'status', 'opened_at',
    'acknowledged_at', 'resolved_at', 'closed_at', 'root_cause_label',
    'action_label', 'downtime_minutes', 'created_by', 'updated_by',
    'updated_at',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'incident_id', 'action', 'actor', 'at',
    'detail',
}
RECORD_COLUMNS = {
    'tenant_id', 'incident_id', 'site_label', 'asset_label',
    'category_label', 'severity', 'status', 'opened_at',
    'acknowledged_at', 'resolved_at', 'closed_at', 'root_cause_label',
    'action_label', 'created_by', 'updated_by', 'updated_at',
}
EVENT_COLUMNS = {
    'event_id', 'tenant_id', 'incident_id', 'action', 'actor', 'at',
    'detail',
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


def all_dict_keys(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from all_dict_keys(item)
    elif isinstance(value, list):
        for item in value:
            yield from all_dict_keys(item)


class IncidentBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / 'incidents.sqlite3'
        self.clock = MutableClock(BASE)
        self._sequence = 0

        def next_id(prefix):
            self._sequence += 1
            return prefix + '%024x' % self._sequence

        self.registry = itd.PilotIncidentDowntimeRegistry(
            self.path, now=self.clock, id_generator=next_id)
        self.addCleanup(self.registry.close)

    def advance(self, seconds=1):
        self.clock.now += timedelta(seconds=seconds)

    def create(self, tenant=TENANT_A, *, site_label='site_alpha',
               asset_label='pump_01', category_label='power',
               severity='medium', opened_at=None, root_cause_label=None,
               action_label=None, actor=ACTOR, incident_id=None,
               registry=None):
        return (registry or self.registry).create_incident(
            tenant, site_label=site_label, asset_label=asset_label,
            category_label=category_label, severity=severity,
            opened_at=opened_at, root_cause_label=root_cause_label,
            action_label=action_label, actor=actor,
            incident_id=incident_id)


class IncidentCreationTests(IncidentBase):
    def test_create_get_list_events_duplicates_aliases_and_composition(self):
        first = self.create()
        self.assertEqual(set(first), RECORD_KEYS)
        self.assertEqual(first, {
            'incident_id': 'ind_' + '0' * 23 + '1',
            'tenant_id': TENANT_A,
            'site_label': 'site_alpha',
            'asset_label': 'pump_01',
            'category_label': 'power',
            'severity': 'medium',
            'status': 'open',
            'opened_at': iso(BASE),
            'acknowledged_at': None,
            'resolved_at': None,
            'closed_at': None,
            'root_cause_label': None,
            'action_label': None,
            'downtime_minutes': 0,
            'created_by': ACTOR,
            'updated_by': ACTOR,
            'updated_at': iso(BASE),
        })
        self.assertIsInstance(first['downtime_minutes'], int)
        self.assertNotIsInstance(first['downtime_minutes'], bool)
        self.assertEqual(self.registry.get_incident(
            TENANT_A, first['incident_id']), first)
        self.assertIsNone(self.registry.get_incident(
            TENANT_A, 'ind_' + 'f' * 24))
        self.assertEqual(self.registry.list_incidents(TENANT_A),
                         {'items': [first], 'count': 1})
        events = self.registry.list_events(TENANT_A)
        self.assertEqual(events['count'], 1)
        event = events['items'][0]
        self.assertEqual(set(event), EVENT_KEYS)
        self.assertEqual(event['event_id'], 1)
        self.assertEqual(event['tenant_id'], TENANT_A)
        self.assertEqual(event['incident_id'], first['incident_id'])
        self.assertEqual(event['action'], 'incident_created')
        self.assertEqual(event['actor'], ACTOR)
        self.assertEqual(event['at'], iso(BASE))
        self.assertEqual(event['detail'], {
            'site_label': 'site_alpha',
            'asset_label': 'pump_01',
            'category_label': 'power',
            'severity': 'medium',
        })
        self.assertEqual(self.registry.list_events(
            TENANT_A, incident_id=first['incident_id']), events)
        self.assertEqual(self.registry.list_history(
            TENANT_A, incident_id=first['incident_id']), events)
        self.assertEqual(self.registry.list_events(
            TENANT_A, action='incident_created'), events)
        self.assertEqual(self.registry.list_events(
            TENANT_A, action='incident_closed'), {'items': [], 'count': 0})
        # Historical opened_at plus optional root-cause/action labels at create.
        historical = BASE - timedelta(minutes=90)
        second = self.create(
            site_label='site_bravo', asset_label='generator_02',
            category_label='network', severity='high',
            opened_at=historical, root_cause_label='root_cause_label_1',
            action_label='action_label_1', actor=ACTOR_TWO)
        self.assertEqual(second['incident_id'], 'ind_' + '0' * 23 + '2')
        self.assertEqual(second['opened_at'], iso(historical))
        self.assertEqual(second['root_cause_label'], 'root_cause_label_1')
        self.assertEqual(second['action_label'], 'action_label_1')
        self.assertEqual(second['downtime_minutes'], 90)
        self.assertEqual(second['created_by'], ACTOR_TWO)
        self.assertEqual(second['updated_by'], ACTOR_TWO)
        self.assertEqual(second['updated_at'], iso(historical))
        listed = self.registry.list_incidents(TENANT_A)
        self.assertEqual(listed['count'], 2)
        self.assertEqual([item['incident_id'] for item in listed['items']],
                         [first['incident_id'], second['incident_id']])
        # Open downtime is computed at explicit read reference or injected clock.
        self.assertEqual(self.registry.get_incident(
            TENANT_A, second['incident_id'],
            at=BASE + timedelta(minutes=30))['downtime_minutes'], 120)
        self.advance(seconds=60)
        self.assertEqual(self.registry.get_incident(
            TENANT_A, second['incident_id'])['downtime_minutes'], 91)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 2)
        # Duplicate explicit incident id conflicts per tenant without writes.
        before_events = self.registry.list_events(TENANT_A)
        with self.assertRaises(itd.IncidentDowntimeConflictError) as caught:
            self.create(incident_id=second['incident_id'])
        self.assertEqual(str(caught.exception), 'Incident already exists')
        self.assertEqual(self.registry.list_events(TENANT_A), before_events)
        self.assertEqual(self.registry.list_incidents(TENANT_A)['count'], 2)
        # Same incident id and labels are independent in another tenant.
        foreign = self.create(
            TENANT_B, site_label='site_alpha', asset_label='pump_01',
            category_label='power', severity='low',
            incident_id=second['incident_id'])
        self.assertEqual(foreign['incident_id'], second['incident_id'])
        self.assertEqual(foreign['tenant_id'], TENANT_B)
        self.assertEqual(foreign['severity'], 'low')
        self.assertEqual(self.registry.get_incident(
            TENANT_A, second['incident_id'], at=BASE), second)
        self.assertEqual(self.registry.list_incidents(TENANT_A)['count'], 2)
        self.assertEqual(self.registry.list_incidents(TENANT_B)['count'], 1)
        self.assertEqual(self.registry.list_events(TENANT_B)['count'], 1)
        self.assertEqual(self.registry.list_incidents(TENANT_C)['count'], 0)
        # Constants, severity composition with A321, aliases and notice.
        self.assertEqual(itd.SEVERITIES, existing_incidents.SEVERITIES)
        self.assertEqual(itd.SEVERITIES,
                         ('low', 'medium', 'high', 'critical'))
        self.assertEqual(itd.INCIDENT_STATUSES,
                         ('open', 'acknowledged', 'resolved', 'closed'))
        self.assertEqual(itd.OPEN_INCIDENT_STATUSES,
                         ('open', 'acknowledged', 'resolved'))
        self.assertEqual(itd.EVENT_ACTIONS, (
            'incident_created', 'incident_acknowledged',
            'incident_resolved', 'incident_closed'))
        self.assertEqual(itd.INCIDENT_FORMAT,
                         'atlasiq-pilot-incident-downtime')
        self.assertEqual(itd.INCIDENT_VERSION, 1)
        self.assertEqual(itd.INCIDENT_ID_PREFIX, 'ind_')
        self.assertIs(itd.IncidentDowntimeRegistry,
                      itd.PilotIncidentDowntimeRegistry)
        self.assertIs(itd.IncidentDowntimeStore,
                      itd.PilotIncidentDowntimeRegistry)
        self.assertIs(itd.PilotIncidentDowntimeRegistry.acknowledge,
                      itd.PilotIncidentDowntimeRegistry.acknowledge_incident)
        self.assertIs(itd.PilotIncidentDowntimeRegistry.resolve,
                      itd.PilotIncidentDowntimeRegistry.resolve_incident)
        self.assertIs(itd.PilotIncidentDowntimeRegistry.list_history,
                      itd.PilotIncidentDowntimeRegistry.list_events)
        self.assertIn('NOT YET READY FOR PILOTS', itd.__doc__)
        for name in ('PilotIncidentDowntimeRegistry',
                     'IncidentDowntimeRegistry', 'IncidentDowntimeStore',
                     'IncidentDowntimeError',
                     'IncidentDowntimeValidationError',
                     'IncidentDowntimeNotFoundError',
                     'IncidentDowntimeConflictError',
                     'IncidentDowntimeStateError',
                     'IncidentDowntimeStorageError', 'SEVERITIES',
                     'INCIDENT_STATUSES', 'OPEN_INCIDENT_STATUSES',
                     'compute_downtime_minutes'):
            self.assertIn(name, itd.__all__)


class IncidentLifecycleTests(IncidentBase):
    def test_lifecycle_timestamps_downtime_illegal_transitions_and_events(self):
        first = self.create(
            opened_at=BASE - timedelta(minutes=60), severity='high')
        inc1 = first['incident_id']
        self.assertEqual(first['downtime_minutes'], 60)
        self.advance(seconds=5 * 60)
        ack_time = self.clock.now
        acknowledged = self.registry.acknowledge_incident(
            TENANT_A, inc1, actor=ACTOR_TWO)
        self.assertEqual(acknowledged['status'], 'acknowledged')
        self.assertEqual(acknowledged['acknowledged_at'], iso(ack_time))
        self.assertIsNone(acknowledged['resolved_at'])
        self.assertIsNone(acknowledged['closed_at'])
        self.assertEqual(acknowledged['downtime_minutes'], 65)
        self.assertEqual(acknowledged['created_by'], ACTOR)
        self.assertEqual(acknowledged['updated_by'], ACTOR_TWO)
        self.assertEqual(acknowledged['updated_at'], iso(ack_time))
        events = self.registry.list_events(TENANT_A, incident_id=inc1)['items']
        self.assertEqual([item['action'] for item in events],
                         ['incident_created', 'incident_acknowledged'])
        self.assertEqual(events[1]['actor'], ACTOR_TWO)
        self.assertEqual(events[1]['at'], iso(ack_time))
        self.assertEqual(events[1]['detail'], {
            'from_status': 'open',
            'to_status': 'acknowledged',
        })
        self.advance(seconds=10 * 60)
        self.assertEqual(self.registry.get_incident(
            TENANT_A, inc1)['downtime_minutes'], 75)
        resolve_time = self.clock.now
        resolved = self.registry.resolve_incident(
            TENANT_A, inc1, root_cause_label='root_cause_power_feed',
            action_label='action_replace_fuse', actor=ACTOR_TWO)
        self.assertEqual(resolved['status'], 'resolved')
        self.assertEqual(resolved['resolved_at'], iso(resolve_time))
        self.assertEqual(resolved['root_cause_label'], 'root_cause_power_feed')
        self.assertEqual(resolved['action_label'], 'action_replace_fuse')
        self.assertIsNone(resolved['closed_at'])
        self.assertEqual(resolved['downtime_minutes'], 75)
        events = self.registry.list_events(TENANT_A, incident_id=inc1)['items']
        self.assertEqual([item['action'] for item in events], [
            'incident_created', 'incident_acknowledged', 'incident_resolved'])
        self.assertEqual(events[2]['detail'], {
            'from_status': 'acknowledged',
            'to_status': 'resolved',
            'root_cause_label': 'root_cause_power_feed',
            'action_label': 'action_replace_fuse',
        })
        self.advance(seconds=30 * 60)
        self.assertEqual(self.registry.get_incident(
            TENANT_A, inc1)['downtime_minutes'], 75)
        close_time = self.clock.now
        closed = self.registry.close_incident(TENANT_A, inc1, actor=ACTOR_THREE)
        self.assertEqual(closed['status'], 'closed')
        self.assertEqual(closed['closed_at'], iso(close_time))
        self.assertEqual(closed['downtime_minutes'], 105)
        self.assertEqual(closed['root_cause_label'], 'root_cause_power_feed')
        self.assertEqual(closed['action_label'], 'action_replace_fuse')
        self.assertEqual(closed['updated_by'], ACTOR_THREE)
        events = self.registry.list_events(TENANT_A, incident_id=inc1)['items']
        self.assertEqual([item['action'] for item in events], [
            'incident_created', 'incident_acknowledged', 'incident_resolved',
            'incident_closed'])
        self.assertEqual(events[3]['detail'], {
            'from_status': 'resolved',
            'to_status': 'closed',
        })
        self.advance(seconds=60 * 60)
        self.assertEqual(self.registry.get_incident(
            TENANT_A, inc1)['downtime_minutes'], 105)
        before = self.registry.get_incident(TENANT_A, inc1)
        before_events = self.registry.list_events(TENANT_A, incident_id=inc1)
        for method, message in (
                (self.registry.acknowledge_incident,
                 'Closed incidents cannot be acknowledged'),
                (self.registry.resolve_incident,
                 'Closed incidents cannot be resolved'),
                (self.registry.close_incident,
                 'Incident is already closed')):
            with self.assertRaises(itd.IncidentDowntimeStateError) as caught:
                method(TENANT_A, inc1, actor=ACTOR_TWO)
            self.assertEqual(str(caught.exception), message)
            self.assertEqual(self.registry.get_incident(TENANT_A, inc1),
                             before)
            self.assertEqual(self.registry.list_events(
                TENANT_A, incident_id=inc1), before_events)
        # Second incident: close requires resolution; ack/resolve repeats fail;
        # explicit at timestamps govern durations.
        second = self.create(opened_at=BASE, severity='low')
        inc2 = second['incident_id']
        with self.assertRaises(itd.IncidentDowntimeStateError) as caught:
            self.registry.close_incident(
                TENANT_A, inc2, actor=ACTOR_TWO, at=BASE + timedelta(minutes=5))
        self.assertEqual(str(caught.exception),
                         'Incident must be resolved before it can be closed')
        acked2 = self.registry.acknowledge_incident(
            TENANT_A, inc2, actor=ACTOR_TWO, at=BASE + timedelta(minutes=10))
        self.assertEqual(acked2['acknowledged_at'],
                         iso(BASE + timedelta(minutes=10)))
        before2 = self.registry.get_incident(
            TENANT_A, inc2, at=BASE + timedelta(minutes=20))
        before2_events = self.registry.list_events(TENANT_A, incident_id=inc2)
        with self.assertRaises(itd.IncidentDowntimeStateError) as caught:
            self.registry.acknowledge_incident(
                TENANT_A, inc2, actor=ACTOR_TWO, at=BASE + timedelta(minutes=15))
        self.assertEqual(str(caught.exception),
                         'Incident is already acknowledged')
        self.assertEqual(self.registry.get_incident(
            TENANT_A, inc2, at=BASE + timedelta(minutes=20)), before2)
        with self.assertRaises(itd.IncidentDowntimeStateError) as caught:
            self.registry.close_incident(
                TENANT_A, inc2, actor=ACTOR_TWO, at=BASE + timedelta(minutes=15))
        self.assertEqual(str(caught.exception),
                         'Incident must be resolved before it can be closed')
        resolved2 = self.registry.resolve_incident(
            TENANT_A, inc2, actor=ACTOR_TWO, at=BASE + timedelta(minutes=30))
        self.assertEqual(resolved2['status'], 'resolved')
        self.assertIsNone(resolved2['root_cause_label'])
        self.assertIsNone(resolved2['action_label'])
        self.assertEqual(resolved2['downtime_minutes'], 30)
        before2_events = self.registry.list_events(TENANT_A, incident_id=inc2)
        with self.assertRaises(itd.IncidentDowntimeStateError) as caught:
            self.registry.acknowledge_incident(
                TENANT_A, inc2, actor=ACTOR_TWO, at=BASE + timedelta(minutes=31))
        self.assertEqual(str(caught.exception),
                         'Resolved incidents cannot be acknowledged')
        with self.assertRaises(itd.IncidentDowntimeStateError) as caught:
            self.registry.resolve_incident(
                TENANT_A, inc2, actor=ACTOR_TWO, at=BASE + timedelta(minutes=31))
        self.assertEqual(str(caught.exception), 'Incident is already resolved')
        self.assertEqual(self.registry.list_events(TENANT_A, incident_id=inc2),
                         before2_events)
        closed2 = self.registry.close_incident(
            TENANT_A, inc2, actor=ACTOR_TWO, at=BASE + timedelta(minutes=40))
        self.assertEqual(closed2['closed_at'], iso(BASE + timedelta(minutes=40)))
        self.assertEqual(closed2['downtime_minutes'], 40)
        with self.assertRaises(itd.IncidentDowntimeStateError) as caught:
            self.registry.close_incident(
                TENANT_A, inc2, actor=ACTOR_TWO, at=BASE + timedelta(minutes=41))
        self.assertEqual(str(caught.exception), 'Incident is already closed')
        # Third incident: direct open -> resolved is allowed with optional
        # labels supplied at resolution; ack/close state rules still apply.
        third = self.create(opened_at=BASE - timedelta(minutes=20))
        inc3 = third['incident_id']
        resolved3 = self.registry.resolve_incident(
            TENANT_A, inc3, root_cause_label='root_cause_network',
            action_label='action_reroute', actor=ACTOR_TWO, at=BASE)
        self.assertEqual(resolved3['status'], 'resolved')
        self.assertIsNone(resolved3['acknowledged_at'])
        self.assertEqual(resolved3['resolved_at'], iso(BASE))
        self.assertEqual(resolved3['downtime_minutes'], 20)
        closed3 = self.registry.close_incident(
            TENANT_A, inc3, actor=ACTOR_THREE, at=BASE + timedelta(minutes=5))
        self.assertEqual(closed3['status'], 'closed')
        self.assertEqual(closed3['downtime_minutes'], 25)
        # Fourth incident: timestamp ordering errors do not mutate or append.
        fourth = self.create(opened_at=BASE, severity='critical')
        inc4 = fourth['incident_id']
        before4 = self.registry.get_incident(TENANT_A, inc4)
        before4_events = self.registry.list_events(TENANT_A, incident_id=inc4)
        for method, at, message in (
                (self.registry.acknowledge_incident,
                 BASE - timedelta(seconds=1),
                 'Acknowledgement time cannot precede opened_at'),
                (self.registry.resolve_incident,
                 BASE - timedelta(seconds=1),
                 'Resolution time cannot precede opened_at')):
            with self.assertRaises(itd.IncidentDowntimeStateError) as caught:
                method(TENANT_A, inc4, actor=ACTOR_TWO, at=at)
            self.assertEqual(str(caught.exception), message)
            self.assertEqual(self.registry.get_incident(TENANT_A, inc4),
                             before4)
            self.assertEqual(self.registry.list_events(
                TENANT_A, incident_id=inc4), before4_events)
        self.registry.acknowledge_incident(
            TENANT_A, inc4, actor=ACTOR_TWO, at=BASE + timedelta(minutes=10))
        with self.assertRaises(itd.IncidentDowntimeStateError) as caught:
            self.registry.resolve_incident(
                TENANT_A, inc4, actor=ACTOR_TWO,
                at=BASE + timedelta(minutes=9))
        self.assertEqual(str(caught.exception),
                         'Resolution time cannot precede acknowledged_at')
        self.registry.resolve_incident(
            TENANT_A, inc4, actor=ACTOR_TWO, at=BASE + timedelta(minutes=20))
        before4 = self.registry.get_incident(TENANT_A, inc4)
        before4_events = self.registry.list_events(TENANT_A, incident_id=inc4)
        with self.assertRaises(itd.IncidentDowntimeStateError) as caught:
            self.registry.close_incident(
                TENANT_A, inc4, actor=ACTOR_TWO,
                at=BASE + timedelta(minutes=19))
        self.assertEqual(str(caught.exception),
                         'Close time cannot precede resolved_at')
        self.assertEqual(self.registry.get_incident(TENANT_A, inc4), before4)
        self.assertEqual(self.registry.list_events(TENANT_A, incident_id=inc4),
                         before4_events)
        # Missing/foreign ids are generic not-found without any mutation.
        unknown = 'ind_' + 'f' * 24
        self.assertIsNone(self.registry.get_incident(TENANT_A, unknown))
        before_events = self.registry.list_events(TENANT_A)
        for method in (self.registry.acknowledge_incident,
                       self.registry.resolve_incident,
                       self.registry.close_incident):
            for tenant, target in ((TENANT_A, unknown), (TENANT_B, inc1)):
                with self.assertRaises(
                        itd.IncidentDowntimeNotFoundError) as caught:
                    method(tenant, target, actor=ACTOR_TWO, at=BASE)
                self.assertEqual(str(caught.exception),
                                 'Incident not found')
        self.assertEqual(self.registry.list_events(TENANT_A), before_events)
        self.assertEqual(self.registry.list_events(TENANT_B)['count'], 0)
        # Pure timestamp-based downtime helper floors whole minutes.
        self.assertEqual(itd.compute_downtime_minutes(BASE, BASE), 0)
        self.assertEqual(itd.compute_downtime_minutes(
            BASE, BASE + timedelta(seconds=59)), 0)
        self.assertEqual(itd.compute_downtime_minutes(
            BASE, BASE + timedelta(seconds=60)), 1)
        self.assertEqual(itd.compute_downtime_minutes(
            BASE, BASE + timedelta(seconds=119)), 1)
        self.assertEqual(itd.compute_downtime_minutes(
            BASE, BASE + timedelta(seconds=120)), 2)
        self.assertEqual(itd.compute_downtime_minutes(
            BASE, BASE + timedelta(days=1, minutes=1, seconds=59)), 1441)
        with self.assertRaises(itd.IncidentDowntimeValidationError) as caught:
            itd.compute_downtime_minutes(
                BASE, BASE - timedelta(seconds=1))
        self.assertEqual(str(caught.exception),
                         'end_at must not precede opened_at')


class IncidentSummaryTests(IncidentBase):
    def test_open_and_downtime_by_site_summaries_clock_and_tenant_scope(self):
        ref = BASE + timedelta(hours=2)
        # site_alpha: open, acknowledged, resolved, closed.
        a1 = self.create(
            site_label='site_alpha', asset_label='pump_01',
            category_label='power', severity='high', opened_at=BASE)
        a2 = self.create(
            site_label='site_alpha', asset_label='pump_02',
            category_label='network', severity='medium', opened_at=BASE)
        self.registry.acknowledge_incident(
            TENANT_A, a2['incident_id'], actor=ACTOR_TWO,
            at=BASE + timedelta(minutes=15))
        a3 = self.create(
            site_label='site_alpha', asset_label='valve_01',
            category_label='fuel', severity='low', opened_at=BASE)
        self.registry.resolve_incident(
            TENANT_A, a3['incident_id'],
            root_cause_label='root_cause_leak', action_label='action_repair',
            actor=ACTOR_TWO, at=BASE + timedelta(minutes=50))
        a4 = self.create(
            site_label='site_alpha', asset_label='pump_03',
            category_label='power', severity='critical', opened_at=BASE)
        self.registry.resolve_incident(
            TENANT_A, a4['incident_id'], actor=ACTOR_TWO,
            at=BASE + timedelta(minutes=30))
        self.registry.close_incident(
            TENANT_A, a4['incident_id'], actor=ACTOR_THREE,
            at=BASE + timedelta(minutes=90))
        # site_bravo: open historical and closed.
        b1 = self.create(
            site_label='site_bravo', asset_label='generator_01',
            category_label='power', severity='low',
            opened_at=BASE - timedelta(minutes=30))
        b2 = self.create(
            site_label='site_bravo', asset_label='generator_02',
            category_label='network', severity='high', opened_at=BASE)
        self.registry.resolve_incident(
            TENANT_A, b2['incident_id'], actor=ACTOR_TWO,
            at=BASE + timedelta(minutes=20))
        self.registry.close_incident(
            TENANT_A, b2['incident_id'], actor=ACTOR_THREE,
            at=BASE + timedelta(minutes=45))
        # site_charlie: acknowledged critical.
        c1 = self.create(
            site_label='site_charlie', asset_label='sensor_01',
            category_label='network', severity='critical', opened_at=BASE)
        self.registry.acknowledge_incident(
            TENANT_A, c1['incident_id'], actor=ACTOR_TWO,
            at=BASE + timedelta(minutes=5))
        # Evaluate summaries at explicit at and at injected clock.
        self.clock.now = ref
        open_summary = self.registry.open_incident_summary(
            TENANT_A, at=ref)
        self.assertEqual(open_summary, {
            'tenant_id': TENANT_A,
            'evaluated_at': iso(ref),
            'open_statuses': ['open', 'acknowledged', 'resolved'],
            'open_incident_count': 5,
            'status_counts': {
                'open': 2, 'acknowledged': 2, 'resolved': 1,
            },
            'severity_counts': {
                'low': 2, 'medium': 1, 'high': 1, 'critical': 1,
            },
            'site_counts': {
                'site_alpha': {
                    'incident_count': 3,
                    'status_counts': {
                        'open': 1, 'acknowledged': 1, 'resolved': 1,
                    },
                    'severity_counts': {
                        'low': 1, 'medium': 1, 'high': 1, 'critical': 0,
                    },
                },
                'site_bravo': {
                    'incident_count': 1,
                    'status_counts': {
                        'open': 1, 'acknowledged': 0, 'resolved': 0,
                    },
                    'severity_counts': {
                        'low': 1, 'medium': 0, 'high': 0, 'critical': 0,
                    },
                },
                'site_charlie': {
                    'incident_count': 1,
                    'status_counts': {
                        'open': 0, 'acknowledged': 1, 'resolved': 0,
                    },
                    'severity_counts': {
                        'low': 0, 'medium': 0, 'high': 0, 'critical': 1,
                    },
                },
            },
        })
        self.assertEqual(list(open_summary['site_counts']),
                         ['site_alpha', 'site_bravo', 'site_charlie'])
        self.assertEqual(self.registry.open_incident_summary(TENANT_A),
                         open_summary)
        downtime_summary = self.registry.downtime_by_site_summary(
            TENANT_A, at=ref)
        self.assertEqual(downtime_summary, {
            'tenant_id': TENANT_A,
            'evaluated_at': iso(ref),
            'total_incident_count': 7,
            'total_downtime_minutes': 695,
            'sites': {
                'site_alpha': {
                    'incident_count': 4,
                    'open_incident_count': 3,
                    'status_counts': {
                        'open': 1, 'acknowledged': 1, 'resolved': 1,
                        'closed': 1,
                    },
                    'downtime_minutes': 380,
                    'downtime_minutes_by_status': {
                        'open': 120, 'acknowledged': 120, 'resolved': 50,
                        'closed': 90,
                    },
                },
                'site_bravo': {
                    'incident_count': 2,
                    'open_incident_count': 1,
                    'status_counts': {
                        'open': 1, 'acknowledged': 0, 'resolved': 0,
                        'closed': 1,
                    },
                    'downtime_minutes': 195,
                    'downtime_minutes_by_status': {
                        'open': 150, 'acknowledged': 0, 'resolved': 0,
                        'closed': 45,
                    },
                },
                'site_charlie': {
                    'incident_count': 1,
                    'open_incident_count': 1,
                    'status_counts': {
                        'open': 0, 'acknowledged': 1, 'resolved': 0,
                        'closed': 0,
                    },
                    'downtime_minutes': 120,
                    'downtime_minutes_by_status': {
                        'open': 0, 'acknowledged': 120, 'resolved': 0,
                        'closed': 0,
                    },
                },
            },
        })
        self.assertEqual(list(downtime_summary['sites']),
                         ['site_alpha', 'site_bravo', 'site_charlie'])
        self.assertEqual(self.registry.downtime_by_site_summary(TENANT_A),
                         downtime_summary)
        # Moving the injected clock extends open/acknowledged downtime only;
        # explicit at stays deterministic and closed/resolved remain fixed.
        self.advance(seconds=60 * 60)
        later_open = self.registry.open_incident_summary(TENANT_A)
        self.assertEqual(later_open['evaluated_at'], iso(ref + timedelta(hours=1)))
        self.assertEqual(later_open['open_incident_count'], 5)
        self.assertEqual(later_open['status_counts'],
                         open_summary['status_counts'])
        later_downtime = self.registry.downtime_by_site_summary(TENANT_A)
        self.assertEqual(later_downtime['evaluated_at'],
                         iso(ref + timedelta(hours=1)))
        self.assertEqual(later_downtime['total_downtime_minutes'], 935)
        self.assertEqual(later_downtime['sites']['site_alpha']
                         ['downtime_minutes_by_status'],
                         {'open': 180, 'acknowledged': 180, 'resolved': 50,
                          'closed': 90})
        self.assertEqual(later_downtime['sites']['site_bravo']
                         ['downtime_minutes_by_status'],
                         {'open': 210, 'acknowledged': 0, 'resolved': 0,
                          'closed': 45})
        self.assertEqual(self.registry.downtime_by_site_summary(
            TENANT_A, at=ref), downtime_summary)
        # Earlier explicit reference before some openings clamps open time to 0.
        early = BASE - timedelta(hours=1)
        early_dt = self.registry.downtime_by_site_summary(TENANT_A, at=early)
        self.assertEqual(early_dt['sites']['site_alpha']
                         ['downtime_minutes_by_status']['open'], 0)
        self.assertEqual(early_dt['sites']['site_alpha']
                         ['downtime_minutes_by_status']['closed'], 90)
        # Empty/foreign tenants get deterministic zero summaries.
        for tenant in (TENANT_B, TENANT_C):
            self.assertEqual(self.registry.open_incident_summary(
                tenant, at=ref), {
                    'tenant_id': tenant,
                    'evaluated_at': iso(ref),
                    'open_statuses': ['open', 'acknowledged', 'resolved'],
                    'open_incident_count': 0,
                    'status_counts': {
                        'open': 0, 'acknowledged': 0, 'resolved': 0,
                    },
                    'severity_counts': {
                        'low': 0, 'medium': 0, 'high': 0, 'critical': 0,
                    },
                    'site_counts': {},
                })
            self.assertEqual(self.registry.downtime_by_site_summary(
                tenant, at=ref), {
                    'tenant_id': tenant,
                    'evaluated_at': iso(ref),
                    'total_incident_count': 0,
                    'total_downtime_minutes': 0,
                    'sites': {},
                })


class IncidentQueryValidationTests(IncidentBase):
    def test_list_filters_pagination_events_validation_secret_free_imports(self):
        c1 = self.create(
            site_label='site_alpha', asset_label='asset_pump_1',
            category_label='power', severity='high',
            opened_at=BASE - timedelta(minutes=50))
        c2 = self.create(
            site_label='site_alpha', asset_label='asset_pump_2',
            category_label='network', severity='low',
            opened_at=BASE - timedelta(minutes=40))
        self.registry.acknowledge_incident(
            TENANT_A, c2['incident_id'], actor=ACTOR_TWO,
            at=BASE - timedelta(minutes=30))
        c3 = self.create(
            site_label='site_bravo', asset_label='asset_gen_1',
            category_label='fuel', severity='critical',
            opened_at=BASE - timedelta(minutes=30))
        self.registry.resolve_incident(
            TENANT_A, c3['incident_id'], root_cause_label='root_cause_fuel',
            action_label='action_refill', actor=ACTOR_TWO,
            at=BASE - timedelta(minutes=20))
        c4 = self.create(
            site_label='site_bravo', asset_label='asset_gen_2',
            category_label='power', severity='medium',
            opened_at=BASE - timedelta(minutes=20))
        self.registry.resolve_incident(
            TENANT_A, c4['incident_id'], actor=ACTOR_TWO,
            at=BASE - timedelta(minutes=15))
        self.registry.close_incident(
            TENANT_A, c4['incident_id'], actor=ACTOR_THREE,
            at=BASE - timedelta(minutes=5))
        c5 = self.create(
            site_label='site_charlie', asset_label='asset_valve_1',
            category_label='network', severity='high',
            opened_at=BASE - timedelta(minutes=10))
        self.registry.acknowledge_incident(
            TENANT_A, c5['incident_id'], actor=ACTOR_TWO,
            at=BASE - timedelta(minutes=9))
        self.registry.resolve_incident(
            TENANT_A, c5['incident_id'], actor=ACTOR_TWO,
            at=BASE - timedelta(minutes=8))
        ids = [item['incident_id'] for item in (c1, c2, c3, c4, c5)]
        # Newest opening first; exact public record equality and page metadata.
        listed = self.registry.list_incidents(TENANT_A)
        self.assertEqual(listed['count'], 5)
        self.assertEqual([item['incident_id'] for item in listed['items']],
                         [ids[4], ids[3], ids[2], ids[1], ids[0]])
        self.assertEqual(listed['items'], [
            self.registry.get_incident(TENANT_A, i)
            for i in (ids[4], ids[3], ids[2], ids[1], ids[0])])

        def listed_ids(**kwargs):
            return [item['incident_id']
                    for item in self.registry.list_incidents(
                        TENANT_A, **kwargs)['items']]

        self.assertEqual(listed_ids(site_label='site_alpha'), [ids[1], ids[0]])
        self.assertEqual(listed_ids(site_label='site_bravo'), [ids[3], ids[2]])
        self.assertEqual(listed_ids(asset_label='asset_pump_1'), [ids[0]])
        self.assertEqual(listed_ids(category_label='power'), [ids[3], ids[0]])
        self.assertEqual(listed_ids(severity='high'), [ids[4], ids[0]])
        self.assertEqual(listed_ids(status='open'), [ids[0]])
        self.assertEqual(listed_ids(status='acknowledged'), [ids[1]])
        self.assertEqual(listed_ids(status='resolved'), [ids[4], ids[2]])
        self.assertEqual(listed_ids(status='closed'), [ids[3]])
        self.assertEqual(listed_ids(site_label='site_bravo', severity='medium'),
                         [ids[3]])
        self.assertEqual(listed_ids(site_label='site_alpha', status='closed'), [])
        self.assertEqual(listed_ids(limit=2, offset=0), [ids[4], ids[3]])
        self.assertEqual(listed_ids(limit=2, offset=2), [ids[2], ids[1]])
        self.assertEqual(listed_ids(limit=2, offset=4), [ids[0]])
        self.assertEqual(listed_ids(limit=2, offset=10), [])
        self.assertEqual(listed_ids(limit=1, offset=1), [ids[3]])
        # Explicit at controls active downtime while fixed statuses do not.
        later = self.registry.get_incident(
            TENANT_A, ids[0], at=BASE + timedelta(hours=1))
        self.assertEqual(later['downtime_minutes'], 110)
        early = self.registry.get_incident(
            TENANT_A, ids[0], at=BASE - timedelta(hours=2))
        self.assertEqual(early['downtime_minutes'], 0)
        self.assertEqual(self.registry.list_incidents(
            TENANT_A, status='open',
            at=BASE + timedelta(hours=1))['items'][0]['downtime_minutes'],
            110)
        # Events: chronological, filtered and paginated own-tenant rows.
        all_events = self.registry.list_events(TENANT_A)
        self.assertEqual(all_events['count'], 11)
        self.assertEqual([item['event_id'] for item in all_events['items']],
                         list(range(1, 12)))
        self.assertEqual(self.registry.list_events(
            TENANT_A, action='incident_created')['count'], 5)
        self.assertEqual(self.registry.list_events(
            TENANT_A, action='incident_acknowledged')['count'], 2)
        self.assertEqual(self.registry.list_events(
            TENANT_A, action='incident_resolved')['count'], 3)
        self.assertEqual(self.registry.list_events(
            TENANT_A, action='incident_closed')['count'], 1)
        c4_events = self.registry.list_events(
            TENANT_A, incident_id=ids[3])['items']
        self.assertEqual([item['action'] for item in c4_events],
                         ['incident_created', 'incident_resolved',
                          'incident_closed'])
        self.assertEqual(self.registry.list_events(
            TENANT_A, incident_id=ids[3],
            action='incident_closed')['items'], [c4_events[2]])
        self.assertEqual([item['event_id'] for item in self.registry.list_events(
            TENANT_A, limit=2, offset=1)['items']], [2, 3])
        self.assertEqual(self.registry.list_events(
            TENANT_A, incident_id=ids[3], limit=1, offset=5)['count'], 0)
        self.assertEqual(self.registry.list_events(TENANT_B)['count'], 0)
        # Invalid query filters/inputs fail fixed without echoing secrets.
        for kwargs in (
                {'site_label': ''}, {'site_label': 'bad site'},
                {'site_label': 'bad site ' + SECRET_SENTINEL},
                {'asset_label': ''}, {'asset_label': 'bad/asset'},
                {'category_label': ''}, {'severity': 'urgent'},
                {'severity': 1}, {'status': 'pending'}, {'status': 'OPEN'},
                {'limit': 0}, {'limit': 501}, {'limit': True},
                {'limit': 1.5}, {'offset': -1}, {'offset': 100001},
                {'offset': True}):
            with self.subTest(query=kwargs):
                with self.assertRaises(
                        itd.IncidentDowntimeValidationError) as caught:
                    self.registry.list_incidents(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for kwargs in (
                {'incident_id': 'bad id'}, {'incident_id': 'ind_bad'},
                {'action': 'created'}, {'action': 3},
                {'action': SECRET_SENTINEL}, {'limit': 0},
                {'limit': 501}, {'limit': True}, {'offset': -1},
                {'offset': 100001}, {'offset': True}):
            with self.subTest(event_query=kwargs):
                with self.assertRaises(
                        itd.IncidentDowntimeValidationError) as caught:
                    self.registry.list_events(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_id in (None, '', ' ind_x', 'ind_' + 'g' * 24, 'bad id', 3,
                       True, SECRET_SENTINEL):
            with self.assertRaises(
                    itd.IncidentDowntimeValidationError) as caught:
                self.registry.get_incident(TENANT_A, bad_id)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for tenant in (None, '', ' ten', 'te n', 't' * 201, 7, True,
                       ' ' + SECRET_SENTINEL + ' '):
            for call in (
                    lambda t=tenant: self.registry.list_incidents(t),
                    lambda t=tenant: self.registry.list_events(t),
                    lambda t=tenant: self.registry.open_incident_summary(t),
                    lambda t=tenant: self.registry.downtime_by_site_summary(t)):
                with self.assertRaises(
                        itd.IncidentDowntimeValidationError) as caught:
                    call()
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_at in (datetime(2026, 12, 21, 0, 0), 'not-a-time', True, [],
                       SECRET_SENTINEL):
            for call in (
                    lambda a=bad_at: self.registry.get_incident(
                        TENANT_A, ids[0], at=a),
                    lambda a=bad_at: self.registry.list_incidents(
                        TENANT_A, at=a),
                    lambda a=bad_at: self.registry.open_incident_summary(
                        TENANT_A, at=a),
                    lambda a=bad_at: self.registry.downtime_by_site_summary(
                        TENANT_A, at=a)):
                with self.assertRaises(
                        itd.IncidentDowntimeValidationError) as caught:
                    call()
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        # Import guard, error hierarchy and forbidden commercial/text keys.
        path = Path(itd.__file__)
        tree = ast.parse(path.read_text(encoding='utf-8'))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(
                    alias.name.split('.')[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split('.')[0])
        allowed = {
            '__future__', 'datetime', 'json', 'math', 'pathlib', 're',
            'secrets', 'sqlite3', 'threading', 'time', 'pilot_incidents',
            'tenant_auth',
        }
        self.assertLessEqual(imported, allowed, imported - allowed)
        for error_type in (
                itd.IncidentDowntimeValidationError,
                itd.IncidentDowntimeNotFoundError,
                itd.IncidentDowntimeConflictError,
                itd.IncidentDowntimeStateError,
                itd.IncidentDowntimeStorageError):
            self.assertTrue(issubclass(error_type, itd.IncidentDowntimeError))
            self.assertTrue(issubclass(error_type, ValueError))
        forbidden = {
            'title', 'description', 'note', 'notes', 'customer',
            'customer_name', 'compliance', 'price', 'pricing', 'cost',
            'contact', 'email', 'phone', 'address', 'secret', 'password',
            'token', 'tax', 'rate', 'discount', 'fx', 'conversion',
        }
        payloads = (
            listed,
            all_events,
            self.registry.open_incident_summary(TENANT_A),
            self.registry.downtime_by_site_summary(TENANT_A),
        )
        for payload in payloads:
            lowered_keys = {key.lower() for key in all_dict_keys(payload)}
            self.assertFalse(lowered_keys & forbidden,
                             lowered_keys & forbidden)
        self.assertNotIn(SECRET_SENTINEL, json.dumps(
            payloads, sort_keys=True))


class IncidentValidationTests(IncidentBase):
    def test_validation_secret_free_errors_clock_generator_unknown_kwargs(self):
        for bad_now in (42, 'clock', []):
            with self.assertRaises(itd.IncidentDowntimeValidationError):
                itd.PilotIncidentDowntimeRegistry(':memory:', now=bad_now)
        for bad_gen in (42, 'gen', []):
            with self.assertRaises(itd.IncidentDowntimeValidationError):
                itd.PilotIncidentDowntimeRegistry(
                    ':memory:', now=lambda: BASE, id_generator=bad_gen)
        with self.assertRaises(itd.IncidentDowntimeValidationError):
            itd.PilotIncidentDowntimeRegistry(None)
        bad_dir = self.root / 'as_directory'
        bad_dir.mkdir(mode=0o700)
        with self.assertRaises(itd.IncidentDowntimeStorageError):
            itd.PilotIncidentDowntimeRegistry(bad_dir)
        # Creation validation never writes rows/events or echoes raw secrets.
        valid = dict(site_label='site_valid', asset_label='asset_valid',
                     category_label='power')
        for tenant in (None, '', ' ten', 'ten ', 'te n', 'te\x00n',
                       't' * 201, 7, True, ['ten'],
                       ' ' + SECRET_SENTINEL + ' ',
                       'token=' + SECRET_SENTINEL):
            with self.assertRaises(
                    itd.IncidentDowntimeValidationError) as caught:
                self.create(tenant, **valid)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for actor in (123, [], '', '   ', ' actor', 'actor ', 'a b',
                      'a\x00b', 'a' * 255, 'actor ' + SECRET_SENTINEL,
                      'token=' + SECRET_SENTINEL):
            with self.assertRaises(
                    itd.IncidentDowntimeValidationError) as caught:
                self.create(TENANT_C, actor=actor, **valid)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        bad_labels = (
            None, '', ' label', 'label ', 'bad label', 'bad/label',
            'a' * 129, 7, True, ['label'],
            'label ' + SECRET_SENTINEL, 'token:' + SECRET_SENTINEL)
        for field in ('site_label', 'asset_label', 'category_label'):
            for bad_label in bad_labels:
                kwargs = dict(valid)
                kwargs[field] = bad_label
                with self.subTest(field=field, label=repr(bad_label)):
                    with self.assertRaises(
                            itd.IncidentDowntimeValidationError) as caught:
                        self.create(TENANT_C, **kwargs)
                    self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for field in ('root_cause_label', 'action_label'):
            for bad_label in bad_labels[1:]:
                kwargs = dict(valid)
                kwargs[field] = bad_label
                with self.subTest(field=field, label=repr(bad_label)):
                    with self.assertRaises(
                            itd.IncidentDowntimeValidationError) as caught:
                        self.create(TENANT_C, **kwargs)
                    self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for severity in (None, '', 'urgent', 'HIGH', 1, True, ['high']):
            with self.assertRaises(
                    itd.IncidentDowntimeValidationError):
                self.create(TENANT_C, severity=severity, **valid)
        for opened_at in ('2026-12-21T00:00:00',
                          datetime(2026, 12, 21, 0, 0), 'not-a-time', True,
                          [], SECRET_SENTINEL):
            with self.assertRaises(
                    itd.IncidentDowntimeValidationError) as caught:
                self.create(TENANT_C, opened_at=opened_at, **valid)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for incident_id in ('', ' bad', 'ind_bad', 'ind_' + 'g' * 24,
                            'bad id', 3, True, SECRET_SENTINEL):
            with self.assertRaises(
                    itd.IncidentDowntimeValidationError) as caught:
                self.create(TENANT_C, incident_id=incident_id, **valid)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.registry.list_incidents(
            TENANT_C)['count'], 0)
        self.assertEqual(self.registry.list_events(TENANT_C)['count'], 0)
        # Bad runtime clocks and id generators fail closed secret-free.
        valid_centre_args = dict(
            site_label='site_clock', asset_label='asset_clock',
            category_label='power', severity='medium', actor=ACTOR)
        bad_clocks = (
            lambda: (_ for _ in ()).throw(RuntimeError(SECRET_SENTINEL)),
            lambda: datetime(2026, 12, 21, 0, 0),
            lambda: float('nan'),
            lambda: SECRET_SENTINEL,
            lambda: True,
        )
        for bad_clock in bad_clocks:
            registry = itd.PilotIncidentDowntimeRegistry(
                ':memory:', now=bad_clock)
            try:
                with self.assertRaises(itd.IncidentDowntimeError) as caught:
                    registry.create_incident(TENANT_A, **valid_centre_args)
                self.assertEqual(str(caught.exception),
                                 'Incident clock is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
            finally:
                registry.close()
        bad_generators = (
            lambda prefix: (_ for _ in ()).throw(
                RuntimeError(SECRET_SENTINEL)),
            lambda prefix: SECRET_SENTINEL,
            lambda prefix: 'ind_bad',
            lambda prefix: 'inc_' + '0' * 24,
            lambda prefix: 123,
            lambda prefix: None,
        )
        for bad_generator in bad_generators:
            registry = itd.PilotIncidentDowntimeRegistry(
                ':memory:', now=lambda: BASE, id_generator=bad_generator)
            try:
                with self.assertRaises(itd.IncidentDowntimeError) as caught:
                    registry.create_incident(TENANT_A, **valid_centre_args)
                self.assertEqual(str(caught.exception),
                                 'Incident id generator is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
            finally:
                registry.close()
        # Boundary labels/ids and default system actor are accepted.
        boundary = self.create(
            TENANT_C, site_label='S' * 128, asset_label='asset_max_1',
            category_label='network', severity='low', actor=None,
            incident_id='ind_' + 'a' * 24)
        self.assertEqual(len(boundary['site_label']), 128)
        self.assertEqual(boundary['incident_id'], 'ind_' + 'a' * 24)
        self.assertEqual(boundary['created_by'], 'system')
        # Transition validation on a clean tenant-A incident.
        centre = self.create(TENANT_A)
        centre_id = centre['incident_id']
        before_events = self.registry.list_events(TENANT_A)
        for bad_id in (None, '', ' ind', 'ind_' + 'g' * 24, 'bad id', 3,
                       True, SECRET_SENTINEL):
            for method in (self.registry.acknowledge_incident,
                           self.registry.resolve_incident,
                           self.registry.close_incident):
                with self.assertRaises(
                        itd.IncidentDowntimeValidationError) as caught:
                    method(TENANT_A, bad_id, actor=ACTOR)
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_actor in (123, [], '', ' actor', 'a b', 'a\x00b',
                          'a' * 255, 'actor ' + SECRET_SENTINEL,
                          'token=' + SECRET_SENTINEL):
            for method in (self.registry.acknowledge_incident,
                           self.registry.resolve_incident,
                           self.registry.close_incident):
                with self.assertRaises(
                        itd.IncidentDowntimeValidationError) as caught:
                    method(TENANT_A, centre_id, actor=bad_actor)
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_label in ('', 'bad label', 'bad/label',
                          'label ' + SECRET_SENTINEL,
                          'token:' + SECRET_SENTINEL):
            with self.assertRaises(
                    itd.IncidentDowntimeValidationError) as caught:
                self.registry.resolve_incident(
                    TENANT_A, centre_id, root_cause_label=bad_label,
                    actor=ACTOR)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
            with self.assertRaises(
                    itd.IncidentDowntimeValidationError) as caught:
                self.registry.resolve_incident(
                    TENANT_A, centre_id, action_label=bad_label,
                    actor=ACTOR)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_at in (datetime(2026, 12, 21, 0, 0), 'not-a-time', True, [],
                       SECRET_SENTINEL):
            for method in (self.registry.acknowledge_incident,
                           self.registry.resolve_incident,
                           self.registry.close_incident):
                with self.assertRaises(
                        itd.IncidentDowntimeValidationError) as caught:
                    method(TENANT_A, centre_id, actor=ACTOR, at=bad_at)
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.registry.list_events(TENANT_A), before_events)
        # Missing valid ids are generic not-found for every transition.
        for method in (self.registry.acknowledge_incident,
                       self.registry.resolve_incident,
                       self.registry.close_incident):
            with self.assertRaises(
                    itd.IncidentDowntimeNotFoundError) as caught:
                method(TENANT_A, 'ind_' + 'f' * 24, actor=ACTOR)
            self.assertEqual(str(caught.exception), 'Incident not found')
        # Unknown keyword arguments are rejected by Python signatures.
        for call in (
                lambda: self.registry.create_incident(
                    TENANT_A, **valid_centre_args, title='not accepted'),
                lambda: self.registry.acknowledge_incident(
                    TENANT_A, centre_id, actor=ACTOR, note='not accepted'),
                lambda: self.registry.resolve_incident(
                    TENANT_A, centre_id, actor=ACTOR, description='x'),
                lambda: self.registry.close_incident(
                    TENANT_A, centre_id, actor=ACTOR, reason='x'),
                lambda: self.registry.open_incident_summary(
                    TENANT_A, customer='x')):
            with self.assertRaises(TypeError):
                call()
        self.assertEqual(self.registry.list_events(TENANT_A), before_events)


class IncidentIsolationPersistenceTests(IncidentBase):
    def test_tenant_isolation_same_ids_private_persistence_triggers_schema(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'nested' / 'incidents.sqlite3'
            clock = MutableClock(BASE)
            fixed_id = 'ind_' + '1' * 24

            def fixed_generator(prefix):
                return fixed_id

            registry = itd.PilotIncidentDowntimeRegistry(
                path, now=clock, id_generator=fixed_generator)
            try:
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
                self.assertEqual(
                    stat.S_IMODE(path.parent.stat().st_mode), 0o700)
                centre_a = registry.create_incident(
                    TENANT_A, site_label='site_alpha', asset_label='asset_a',
                    category_label='power', severity='high',
                    opened_at=BASE, actor=ACTOR)
                centre_b = registry.create_incident(
                    TENANT_B, site_label='site_bravo', asset_label='asset_b',
                    category_label='network', severity='low',
                    opened_at=BASE, actor=ACTOR_TWO)
                self.assertEqual(centre_a['incident_id'], fixed_id)
                self.assertEqual(centre_b['incident_id'], fixed_id)
                self.assertEqual(centre_a['tenant_id'], TENANT_A)
                self.assertEqual(centre_b['tenant_id'], TENANT_B)
                self.assertEqual(registry.get_incident(
                    TENANT_A, fixed_id), centre_a)
                self.assertEqual(registry.get_incident(
                    TENANT_B, fixed_id), centre_b)
                self.assertEqual([item['tenant_id']
                                  for item in registry.list_incidents(
                                      TENANT_A)['items']], [TENANT_A])
                self.assertEqual([item['tenant_id']
                                  for item in registry.list_incidents(
                                      TENANT_B)['items']], [TENANT_B])
                ack_a = registry.acknowledge_incident(
                    TENANT_A, fixed_id, actor=ACTOR,
                    at=BASE + timedelta(minutes=10))
                self.assertEqual(ack_a['status'], 'acknowledged')
                self.assertEqual(registry.get_incident(
                    TENANT_B, fixed_id)['status'], 'open')
                resolved_a = registry.resolve_incident(
                    TENANT_A, fixed_id, root_cause_label='root_cause_power',
                    action_label='action_fix', actor=ACTOR,
                    at=BASE + timedelta(minutes=20))
                closed_a = registry.close_incident(
                    TENANT_A, fixed_id, actor=ACTOR,
                    at=BASE + timedelta(minutes=30))
                self.assertEqual(resolved_a['downtime_minutes'], 20)
                self.assertEqual(closed_a['downtime_minutes'], 30)
                self.assertEqual(registry.get_incident(
                    TENANT_B, fixed_id)['status'], 'open')
                self.assertEqual([item['action'] for item in registry.list_events(
                    TENANT_A)['items']], [
                        'incident_created', 'incident_acknowledged',
                        'incident_resolved', 'incident_closed'])
                self.assertEqual(registry.list_events(TENANT_B)['count'], 1)
                self.assertEqual(registry.open_incident_summary(
                    TENANT_A, at=BASE + timedelta(minutes=20))
                    ['open_incident_count'], 0)
                self.assertEqual(registry.open_incident_summary(
                    TENANT_B, at=BASE + timedelta(minutes=20))
                    ['open_incident_count'], 1)
                self.assertEqual(registry.downtime_by_site_summary(
                    TENANT_A, at=BASE + timedelta(minutes=40))
                    ['total_downtime_minutes'], 30)
                self.assertEqual(registry.downtime_by_site_summary(
                    TENANT_B, at=BASE + timedelta(minutes=40))
                    ['total_downtime_minutes'], 40)
                # Foreign tenant C cannot read/mutate A/B rows or summaries.
                self.assertIsNone(registry.get_incident(TENANT_C, fixed_id))
                for method in (registry.acknowledge_incident,
                               registry.resolve_incident,
                               registry.close_incident):
                    with self.assertRaises(
                            itd.IncidentDowntimeNotFoundError) as caught:
                        method(TENANT_C, fixed_id, actor=ACTOR, at=BASE)
                    self.assertEqual(str(caught.exception),
                                     'Incident not found')
                self.assertEqual(registry.list_incidents(TENANT_C)['count'], 0)
                self.assertEqual(registry.list_events(TENANT_C)['count'], 0)
                self.assertEqual(registry.open_incident_summary(
                    TENANT_C)['open_incident_count'], 0)
                self.assertEqual(registry.downtime_by_site_summary(
                    TENANT_C)['total_downtime_minutes'], 0)
                self.assertEqual(registry.get_incident(
                    TENANT_A, fixed_id)['status'], 'closed')
                self.assertEqual(registry.get_incident(
                    TENANT_B, fixed_id)['status'], 'open')
                # Exhausted id generator is safe: no extra rows/events.
                before_a_records = registry.list_incidents(TENANT_A)
                before_a_events = registry.list_events(TENANT_A)
                with self.assertRaises(
                        itd.IncidentDowntimeStorageError) as caught:
                    registry.create_incident(
                        TENANT_A, site_label='site_alpha',
                        asset_label='asset_second', category_label='power',
                        severity='low', actor=ACTOR)
                self.assertEqual(str(caught.exception),
                                 'Could not allocate incident id')
                self.assertEqual(registry.list_incidents(TENANT_A),
                                 before_a_records)
                self.assertEqual(registry.list_events(TENANT_A),
                                 before_a_events)
                # Explicit duplicate id conflicts without mutating.
                with self.assertRaises(
                        itd.IncidentDowntimeConflictError) as caught:
                    registry.create_incident(
                        TENANT_A, site_label='site_alpha',
                        asset_label='asset_duplicate', category_label='power',
                        severity='low', actor=ACTOR, incident_id=fixed_id)
                self.assertEqual(str(caught.exception),
                                 'Incident already exists')
                self.assertEqual(registry.list_incidents(TENANT_A)['count'], 1)
            finally:
                registry.close()
            # Private persistence across reopen and idempotent close.
            with itd.PilotIncidentDowntimeRegistry(
                    path, now=lambda: BASE) as reopened:
                self.assertIsInstance(reopened, itd.IncidentDowntimeRegistry)
                self.assertIsInstance(reopened, itd.IncidentDowntimeStore)
                self.assertEqual(reopened.get_incident(
                    TENANT_A, fixed_id)['status'], 'closed')
                self.assertEqual(reopened.get_incident(
                    TENANT_B, fixed_id)['status'], 'open')
                self.assertEqual(reopened.list_events(TENANT_A)['count'], 4)
                self.assertEqual(reopened.list_events(TENANT_B)['count'], 1)
                self.assertEqual(reopened.downtime_by_site_summary(
                    TENANT_A)['total_downtime_minutes'], 30)
                reopened.close()
                reopened.close()
                for call in (
                        lambda: reopened.get_incident(TENANT_A, fixed_id),
                        lambda: reopened.list_incidents(TENANT_A),
                        lambda: reopened.list_events(TENANT_A),
                        lambda: reopened.create_incident(
                            TENANT_A, site_label='site_alpha',
                            asset_label='asset_after', category_label='power',
                            severity='low', actor=ACTOR),
                        lambda: reopened.acknowledge_incident(
                            TENANT_A, fixed_id, actor=ACTOR),
                        lambda: reopened.open_incident_summary(TENANT_A),
                        lambda: reopened.downtime_by_site_summary(TENANT_A)):
                    with self.assertRaises(
                            itd.IncidentDowntimeStorageError) as caught:
                        call()
                    self.assertEqual(str(caught.exception),
                                     'Incident downtime storage unavailable')
            # Schema columns, no extra tables, raw bytes and append-only triggers.
            with sqlite3.connect(path) as db:
                tables = {row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                    " AND name NOT LIKE 'sqlite_%'")}
                self.assertEqual(tables, {
                    itd.RECORDS_TABLE, itd.EVENTS_TABLE,
                })
                columns = {
                    table: {row[1] for row in db.execute(
                        'PRAGMA table_info(' + table + ')')}
                    for table in tables
                }
                self.assertEqual(columns[itd.RECORDS_TABLE], RECORD_COLUMNS)
                self.assertEqual(columns[itd.EVENTS_TABLE], EVENT_COLUMNS)
                forbidden_columns = (
                    'title', 'description', 'note', 'customer', 'compliance',
                    'contact', 'email', 'phone', 'address', 'price', 'cost',
                    'tax', 'rate', 'password', 'secret', 'token')
                for table_columns in columns.values():
                    for column in table_columns:
                        lowered = column.lower()
                        for marker in forbidden_columns:
                            self.assertNotIn(marker, lowered)
                for statement, params in (
                        ('DELETE FROM ' + itd.RECORDS_TABLE
                         + ' WHERE tenant_id=? AND incident_id=?',
                         (TENANT_A, fixed_id)),
                        ('UPDATE ' + itd.RECORDS_TABLE
                         + " SET site_label='tamper'"
                         ' WHERE tenant_id=? AND incident_id=?',
                         (TENANT_A, fixed_id)),
                        ('UPDATE ' + itd.RECORDS_TABLE
                         + " SET severity='low'"
                         ' WHERE tenant_id=? AND incident_id=?',
                         (TENANT_A, fixed_id)),
                        ('UPDATE ' + itd.RECORDS_TABLE
                         + " SET status='open'"
                         ' WHERE tenant_id=? AND incident_id=?',
                         (TENANT_A, fixed_id)),
                        ('UPDATE ' + itd.RECORDS_TABLE
                         + " SET root_cause_label='tamper'"
                         ' WHERE tenant_id=? AND incident_id=?',
                         (TENANT_A, fixed_id)),
                        ('DELETE FROM ' + itd.EVENTS_TABLE
                         + ' WHERE tenant_id=?', (TENANT_A,)),
                        ('UPDATE ' + itd.EVENTS_TABLE
                         + " SET actor='tamper' WHERE tenant_id=?",
                         (TENANT_A,))):
                    with self.assertRaises(sqlite3.DatabaseError):
                        db.execute(statement, params)
                self.assertEqual(db.execute(
                    'SELECT status, site_label, severity, root_cause_label,'
                    ' action_label FROM ' + itd.RECORDS_TABLE +
                    ' WHERE tenant_id=? AND incident_id=?',
                    (TENANT_A, fixed_id)).fetchone(),
                    ('closed', 'site_alpha', 'high', 'root_cause_power',
                     'action_fix'))
                self.assertEqual(db.execute(
                    'SELECT COUNT(*) FROM ' + itd.EVENTS_TABLE
                    + ' WHERE tenant_id=?', (TENANT_A,)).fetchone()[0], 4)
            raw = path.read_bytes().lower()
            self.assertNotIn(SECRET_SENTINEL.lower().encode(), raw)
            for marker in (b'password', b'secret', b'contact_email',
                           b'compliance', b'price'):
                self.assertNotIn(marker, raw)
        # In-memory context manager, aliases and closed-store failures.
        with itd.PilotIncidentDowntimeRegistry(
                ':memory:', now=MutableClock(BASE)) as memory:
            self.assertIsInstance(memory, itd.IncidentDowntimeStore)
            incident = memory.create_incident(
                TENANT_A, site_label='site_memory',
                asset_label='asset_memory', category_label='power',
                severity='medium', actor=ACTOR)
            ack = memory.acknowledge_incident(
                TENANT_A, incident['incident_id'], actor=ACTOR,
                at=BASE + timedelta(minutes=5))
            self.assertEqual(ack['acknowledged_at'],
                             iso(BASE + timedelta(minutes=5)))
            self.assertEqual(memory.get_incident(
                TENANT_A, incident['incident_id'],
                at=BASE + timedelta(minutes=10))['downtime_minutes'], 10)
        for call in (
                lambda: memory.get_incident(TENANT_A, incident['incident_id']),
                lambda: memory.list_incidents(TENANT_A),
                lambda: memory.open_incident_summary(TENANT_A),
                lambda: memory.downtime_by_site_summary(TENANT_A),
                lambda: memory.list_events(TENANT_A),
                lambda: memory.acknowledge_incident(
                    TENANT_A, incident['incident_id'], actor=ACTOR)):
            with self.assertRaises(
                    itd.IncidentDowntimeStorageError) as caught:
                call()
            self.assertEqual(str(caught.exception),
                             'Incident downtime storage unavailable')


if __name__ == '__main__':
    unittest.main()
