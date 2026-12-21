"""A381 deterministic synthetic tests for tenant escalation policy registry.

Disposable temp SQLite/in-memory fixtures, injected clocks/id generators and
synthetic labels only. No real paging, notification delivery, email, webhook,
customer/customer contact, pricing, network or provider calls are used. Proves
label-only tenant escalation policies (trigger label, A338 severity threshold
label, ordered role/delay steps, enabled/disabled lifecycle), deterministic
next-step-due calculation from caller-supplied opened_at + injected clock,
strict tenant isolation, append-only audit history, secret-free errors and
private persistence/triggers.
"""
import ast
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline import pilot_escalation_policies as ep
from corridor_lifeline import pilot_notification_prefs as prefs

BASE = datetime(2026, 12, 21, 0, 0, 0, tzinfo=timezone.utc)
TENANT_A = 'ten_a381_alpha'
TENANT_B = 'ten_a381_bravo'
TENANT_C = 'ten_a381_charlie'
ACTOR = 'synthetic-admin-a381@example.invalid'
ACTOR_TWO = 'synthetic-operator-a381@example.invalid'
ACTOR_THREE = 'synthetic-manager-a381@example.invalid'
SECRET_SENTINEL = 'SYNTHETIC-A381-SECRET-6d2f'
DEFAULT_STEPS = (
    {'role_label': 'operations', 'delay_minutes': 0},
    {'role_label': 'team_lead', 'delay_minutes': 15},
    {'role_label': 'manager', 'delay_minutes': 60},
)
POLICY_KEYS = {
    'policy_id', 'tenant_id', 'trigger_label', 'severity_threshold_label',
    'enabled', 'revision', 'step_count', 'steps', 'created_at',
    'created_by', 'updated_at', 'updated_by',
}
STEP_KEYS = {'step_order', 'role_label', 'delay_minutes'}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'policy_id', 'action', 'actor', 'at',
    'detail',
}
SCHEDULE_KEYS = {
    'tenant_id', 'policy_id', 'trigger_label', 'severity_threshold_label',
    'enabled', 'opened_at', 'evaluated_at', 'steps', 'current_step',
    'next_step', 'next_step_due_at', 'minutes_until_next_step',
    'due_step_count', 'total_step_count', 'all_steps_due',
}
SCHEDULE_STEP_KEYS = {
    'step_order', 'role_label', 'delay_minutes', 'due_at', 'is_due',
    'minutes_until_due',
}
POLICY_COLUMNS = {
    'tenant_id', 'policy_id', 'trigger_label', 'trigger_label_key',
    'severity_threshold', 'enabled', 'revision', 'created_at',
    'created_by', 'updated_at', 'updated_by',
}
STEP_COLUMNS = {
    'tenant_id', 'policy_id', 'step_order', 'role_label', 'delay_minutes',
}
EVENT_COLUMNS = {
    'event_id', 'tenant_id', 'policy_id', 'action', 'actor', 'at',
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


class EscalationBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / 'escalation.sqlite3'
        self.clock = MutableClock(BASE)
        self._sequence = 0

        def next_id(prefix):
            self._sequence += 1
            return prefix + '%024x' % self._sequence

        self.registry = ep.PilotEscalationPolicyRegistry(
            self.path, now=self.clock, id_generator=next_id)
        self.addCleanup(self.registry.close)

    def advance(self, seconds=1):
        self.clock.now += timedelta(seconds=seconds)

    def create(self, tenant=TENANT_A, *, trigger_label='incident_opened',
               severity_threshold_label='warning', steps=DEFAULT_STEPS,
               enabled=True, actor=ACTOR, at=None, policy_id=None,
               registry=None):
        return (registry or self.registry).create_policy(
            tenant, trigger_label=trigger_label,
            severity_threshold_label=severity_threshold_label,
            steps=steps, enabled=enabled, actor=actor, policy_id=policy_id,
            at=at)

    @staticmethod
    def steps_list(steps):
        return [
            {'step_order': index + 1,
             'role_label': item['role_label'],
             'delay_minutes': item['delay_minutes']}
            for index, item in enumerate(steps)
        ]


class EscalationCreationTests(EscalationBase):
    def test_create_get_list_events_composition_and_conflicts(self):
        first = self.create()
        self.assertEqual(set(first), POLICY_KEYS)
        clean_steps = self.steps_list(DEFAULT_STEPS)
        self.assertEqual(first, {
            'policy_id': 'esp_' + '0' * 23 + '1',
            'tenant_id': TENANT_A,
            'trigger_label': 'incident_opened',
            'severity_threshold_label': 'warning',
            'enabled': True,
            'revision': 1,
            'step_count': 3,
            'steps': clean_steps,
            'created_at': iso(BASE),
            'created_by': ACTOR,
            'updated_at': iso(BASE),
            'updated_by': ACTOR,
        })
        self.assertIsInstance(first['revision'], int)
        self.assertNotIsInstance(first['revision'], bool)
        self.assertIsInstance(first['enabled'], bool)
        self.assertEqual(self.registry.get_policy(
            TENANT_A, first['policy_id']), first)
        self.assertIsNone(self.registry.get_policy(
            TENANT_A, 'esp_' + 'f' * 24))
        self.assertEqual(self.registry.list_policies(TENANT_A),
                         {'items': [first], 'count': 1})
        events = self.registry.list_events(TENANT_A)
        self.assertEqual(events['count'], 1)
        event = events['items'][0]
        self.assertEqual(set(event), EVENT_KEYS)
        self.assertEqual(event['event_id'], 1)
        self.assertEqual(event['tenant_id'], TENANT_A)
        self.assertEqual(event['policy_id'], first['policy_id'])
        self.assertEqual(event['action'], 'policy_created')
        self.assertEqual(event['actor'], ACTOR)
        self.assertEqual(event['at'], iso(BASE))
        self.assertEqual(event['detail'], {
            'trigger_label': 'incident_opened',
            'severity_threshold_label': 'warning',
            'enabled': True,
            'revision': 1,
            'step_count': 3,
            'steps': clean_steps,
        })
        self.assertEqual(self.registry.list_events(
            TENANT_A, policy_id=first['policy_id']), events)
        self.assertEqual(self.registry.list_history(
            TENANT_A, policy_id=first['policy_id']), events)
        self.assertEqual(self.registry.list_events(
            TENANT_A, action='policy_created'), events)
        self.assertEqual(self.registry.list_events(
            TENANT_A, action='policy_disabled'), {'items': [], 'count': 0})
        # Second policy: duplicate role labels allowed, initial disabled.
        self.advance(seconds=5)
        second = self.create(
            trigger_label='service_alert',
            severity_threshold_label='critical',
            steps=(
                {'role_label': 'operations', 'delay_minutes': 0},
                {'role_label': 'operations', 'delay_minutes': 30},
            ),
            enabled=False, actor=ACTOR_TWO)
        self.assertEqual(second['policy_id'], 'esp_' + '0' * 23 + '2')
        self.assertIs(second['enabled'], False)
        self.assertEqual(second['created_at'], iso(self.clock.now))
        self.assertEqual(second['created_by'], ACTOR_TWO)
        self.assertEqual(second['updated_at'], iso(self.clock.now))
        self.assertEqual(second['updated_by'], ACTOR_TWO)
        self.assertEqual(second['steps'], [
            {'step_order': 1, 'role_label': 'operations',
             'delay_minutes': 0},
            {'step_order': 2, 'role_label': 'operations',
             'delay_minutes': 30},
        ])
        third = self.create(
            trigger_label='service_alert',
            severity_threshold_label='info',
            steps=({'role_label': 'dispatch', 'delay_minutes': 5},),
            enabled=True)
        self.assertEqual(third['policy_id'], 'esp_' + '0' * 23 + '3')
        listed = self.registry.list_policies(TENANT_A)
        self.assertEqual(listed['count'], 3)
        self.assertEqual([item['policy_id'] for item in listed['items']],
                         [first['policy_id'], second['policy_id'],
                          third['policy_id']])
        self.assertEqual([item['severity_threshold_label']
                          for item in listed['items']],
                         ['warning', 'critical', 'info'])
        # Natural trigger+severity uniqueness is casefolded per tenant.
        before_events = self.registry.list_events(TENANT_A)
        for duplicate in ('incident_opened', 'INCIDENT_OPENED'):
            with self.subTest(duplicate=duplicate):
                with self.assertRaises(
                        ep.EscalationPolicyConflictError) as caught:
                    self.create(trigger_label=duplicate)
                self.assertEqual(
                    str(caught.exception),
                    'An escalation policy already exists for this trigger and severity threshold')
        # Explicit duplicate id conflicts when the natural key is new.
        with self.assertRaises(ep.EscalationPolicyConflictError) as caught:
            self.create(trigger_label='third_trigger',
                        policy_id=first['policy_id'])
        self.assertEqual(str(caught.exception),
                         'Escalation policy already exists')
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 3)
        self.assertEqual(self.registry.list_policies(TENANT_A)['count'], 3)
        # Same id/labels are independent in another tenant.
        foreign = self.create(
            TENANT_B, trigger_label='incident_opened',
            severity_threshold_label='warning',
            steps=({'role_label': 'site_ops', 'delay_minutes': 3},),
            enabled=False, actor=ACTOR_TWO, policy_id=first['policy_id'])
        self.assertEqual(foreign['policy_id'], first['policy_id'])
        self.assertEqual(foreign['tenant_id'], TENANT_B)
        self.assertEqual(foreign['step_count'], 1)
        self.assertEqual(self.registry.get_policy(
            TENANT_A, first['policy_id']), first)
        self.assertEqual(self.registry.list_policies(TENANT_A)['count'], 3)
        self.assertEqual(self.registry.list_policies(TENANT_B)['count'], 1)
        self.assertEqual(self.registry.list_events(TENANT_B)['count'], 1)
        self.assertEqual(self.registry.list_policies(TENANT_C)['count'], 0)
        # Constants, A338 severity composition, aliases and notice.
        self.assertEqual(ep.SEVERITY_THRESHOLD_LABELS, prefs.SEVERITY_LEVELS)
        self.assertEqual(ep.SEVERITY_THRESHOLD_LABELS,
                         ('debug', 'info', 'warning', 'critical'))
        self.assertEqual(ep.EVENT_ACTIONS,
                         ('policy_created', 'policy_enabled',
                          'policy_disabled'))
        self.assertEqual(ep.ESCALATION_POLICY_FORMAT,
                         'atlasiq-pilot-escalation-policy')
        self.assertEqual(ep.ESCALATION_POLICY_VERSION, 1)
        self.assertEqual(ep.POLICY_ID_PREFIX, 'esp_')
        self.assertEqual(ep.MAX_STEPS, 20)
        self.assertEqual(ep.MAX_DELAY_MINUTES, 43200)
        self.assertIs(ep.EscalationPolicyRegistry,
                      ep.PilotEscalationPolicyRegistry)
        self.assertIs(ep.EscalationPolicyStore,
                      ep.PilotEscalationPolicyRegistry)
        self.assertIs(ep.PilotEscalationPolicyRegistry.evaluate_policy_schedule,
                      ep.PilotEscalationPolicyRegistry.next_step_due)
        self.assertIs(ep.PilotEscalationPolicyRegistry.list_history,
                      ep.PilotEscalationPolicyRegistry.list_events)
        self.assertIn('NOT YET READY FOR PILOTS', ep.__doc__)
        for name in ('PilotEscalationPolicyRegistry',
                     'EscalationPolicyRegistry', 'EscalationPolicyStore',
                     'EscalationPolicyError',
                     'EscalationPolicyValidationError',
                     'EscalationPolicyNotFoundError',
                     'EscalationPolicyConflictError',
                     'EscalationPolicyStorageError',
                     'SEVERITY_THRESHOLD_LABELS', 'EVENT_ACTIONS',
                     'MAX_STEPS', 'MAX_DELAY_MINUTES'):
            self.assertIn(name, ep.__all__)
        forbidden = {
            'email', 'phone', 'contact', 'recipient', 'message', 'note',
            'notes', 'title', 'description', 'payload', 'paging', 'delivery',
            'customer', 'compliance', 'price', 'pricing', 'cost', 'secret',
            'password', 'token',
        }
        for payload in (listed, self.registry.list_events(TENANT_A)):
            keys = {key.lower() for key in all_dict_keys(payload)}
            self.assertFalse(keys & forbidden, keys & forbidden)


class EscalationScheduleTests(EscalationBase):
    def test_next_step_due_from_opened_at_injected_clock_and_disabled(self):
        policy = self.create()
        pid = policy['policy_id']
        schedule = self.registry.next_step_due(
            TENANT_A, pid, BASE, at=BASE)
        self.assertEqual(set(schedule), SCHEDULE_KEYS)
        self.assertEqual(schedule, {
            'tenant_id': TENANT_A,
            'policy_id': pid,
            'trigger_label': 'incident_opened',
            'severity_threshold_label': 'warning',
            'enabled': True,
            'opened_at': iso(BASE),
            'evaluated_at': iso(BASE),
            'steps': [
                {'step_order': 1, 'role_label': 'operations',
                 'delay_minutes': 0, 'due_at': iso(BASE),
                 'is_due': True, 'minutes_until_due': 0},
                {'step_order': 2, 'role_label': 'team_lead',
                 'delay_minutes': 15,
                 'due_at': iso(BASE + timedelta(minutes=15)),
                 'is_due': False, 'minutes_until_due': 15},
                {'step_order': 3, 'role_label': 'manager',
                 'delay_minutes': 60,
                 'due_at': iso(BASE + timedelta(minutes=60)),
                 'is_due': False, 'minutes_until_due': 60},
            ],
            'current_step': {
                'step_order': 1, 'role_label': 'operations',
                'delay_minutes': 0, 'due_at': iso(BASE),
                'is_due': True, 'minutes_until_due': 0,
            },
            'next_step': {
                'step_order': 2, 'role_label': 'team_lead',
                'delay_minutes': 15,
                'due_at': iso(BASE + timedelta(minutes=15)),
                'is_due': False, 'minutes_until_due': 15,
            },
            'next_step_due_at': iso(BASE + timedelta(minutes=15)),
            'minutes_until_next_step': 15,
            'due_step_count': 1,
            'total_step_count': 3,
            'all_steps_due': False,
        })
        for item in schedule['steps']:
            self.assertEqual(set(item), SCHEDULE_STEP_KEYS)
        # Before opening: no due step; first step is next with ceil minutes.
        before = self.registry.next_step_due(
            TENANT_A, pid, BASE, at=BASE - timedelta(minutes=5))
        self.assertEqual(before['due_step_count'], 0)
        self.assertIsNone(before['current_step'])
        self.assertEqual(before['next_step']['step_order'], 1)
        self.assertEqual(before['next_step_due_at'], iso(BASE))
        self.assertEqual(before['minutes_until_next_step'], 5)
        self.assertEqual(before['steps'][0]['minutes_until_due'], 5)
        self.assertIs(before['steps'][0]['is_due'], False)
        self.assertIs(before['all_steps_due'], False)
        # Partial minute ceilings and exact boundaries.
        half = self.registry.next_step_due(
            TENANT_A, pid, BASE,
            at=BASE + timedelta(minutes=14, seconds=30))
        self.assertEqual(half['due_step_count'], 1)
        self.assertEqual(half['current_step']['step_order'], 1)
        self.assertEqual(half['next_step']['step_order'], 2)
        self.assertEqual(half['next_step_due_at'],
                         iso(BASE + timedelta(minutes=15)))
        self.assertEqual(half['minutes_until_next_step'], 1)
        self.assertEqual(half['steps'][1]['minutes_until_due'], 1)
        second = self.registry.next_step_due(
            TENANT_A, pid, BASE, at=BASE + timedelta(minutes=15))
        self.assertEqual(second['due_step_count'], 2)
        self.assertEqual(second['current_step']['step_order'], 2)
        self.assertEqual(second['next_step']['step_order'], 3)
        self.assertEqual(second['minutes_until_next_step'], 45)
        self.assertEqual(second['next_step_due_at'],
                         iso(BASE + timedelta(minutes=60)))
        self.assertIs(second['steps'][1]['is_due'], True)
        self.assertEqual(second['steps'][1]['minutes_until_due'], 0)
        all_due = self.registry.next_step_due(
            TENANT_A, pid, BASE, at=BASE + timedelta(minutes=60))
        self.assertEqual(all_due['due_step_count'], 3)
        self.assertEqual(all_due['current_step']['step_order'], 3)
        self.assertIsNone(all_due['next_step'])
        self.assertIsNone(all_due['next_step_due_at'])
        self.assertIsNone(all_due['minutes_until_next_step'])
        self.assertIs(all_due['all_steps_due'], True)
        later = self.registry.next_step_due(
            TENANT_A, pid, BASE, at=BASE + timedelta(minutes=120))
        self.assertEqual(later['due_step_count'], 3)
        self.assertEqual(later['current_step']['step_order'], 3)
        self.assertIs(later['all_steps_due'], True)
        # Opened-at accepts timezone-aware ISO/epoch and normalizes UTC.
        from_iso = self.registry.next_step_due(
            TENANT_A, pid, '2026-12-21T08:00:00+08:00',
            at=BASE.timestamp())
        self.assertEqual(from_iso['opened_at'], iso(BASE))
        self.assertEqual(from_iso['evaluated_at'], iso(BASE))
        self.assertEqual(from_iso['steps'][0]['due_at'], iso(BASE))
        from_epoch = self.registry.evaluate_policy_schedule(
            TENANT_A, pid, BASE.timestamp(),
            at=BASE + timedelta(minutes=15))
        self.assertEqual(from_epoch['current_step']['step_order'], 2)
        self.assertEqual(from_epoch['next_step']['step_order'], 3)
        # Injected clock controls omitted at; explicit at bypasses clock.
        self.clock.now = BASE + timedelta(minutes=20)
        clocked = self.registry.next_step_due(TENANT_A, pid, BASE)
        self.assertEqual(clocked['evaluated_at'],
                         iso(BASE + timedelta(minutes=20)))
        self.assertEqual(clocked['current_step']['step_order'], 2)
        self.assertEqual(clocked['minutes_until_next_step'], 40)
        pinned = self.registry.next_step_due(
            TENANT_A, pid, BASE, at=BASE)
        self.assertEqual(pinned['evaluated_at'], iso(BASE))
        self.assertEqual(pinned['current_step']['step_order'], 1)
        # Disabled policy computes due_at only but activates no due/next step.
        disabled = self.create(
            trigger_label='service_alert',
            severity_threshold_label='critical',
            steps=DEFAULT_STEPS, enabled=False)
        dpid = disabled['policy_id']
        paused = self.registry.next_step_due(
            TENANT_A, dpid, BASE, at=BASE + timedelta(minutes=120))
        self.assertIs(paused['enabled'], False)
        self.assertEqual(paused['steps'][0]['due_at'], iso(BASE))
        for item in paused['steps']:
            self.assertIs(item['is_due'], False)
            self.assertIsNone(item['minutes_until_due'])
        self.assertIsNone(paused['current_step'])
        self.assertIsNone(paused['next_step'])
        self.assertIsNone(paused['next_step_due_at'])
        self.assertIsNone(paused['minutes_until_next_step'])
        self.assertEqual(paused['due_step_count'], 0)
        self.assertEqual(paused['total_step_count'], 3)
        self.assertIs(paused['all_steps_due'], False)
        self.registry.enable_policy(TENANT_A, dpid, actor=ACTOR, at=BASE)
        active = self.registry.next_step_due(
            TENANT_A, dpid, BASE, at=BASE + timedelta(minutes=120))
        self.assertIs(active['enabled'], True)
        self.assertIs(active['all_steps_due'], True)
        self.assertEqual(active['current_step']['step_order'], 3)
        # Missing/foreign policy and invalid timestamps fail fixed/secret-free.
        unknown = 'esp_' + 'f' * 24
        for tenant, target in ((TENANT_A, unknown), (TENANT_B, pid)):
            with self.assertRaises(ep.EscalationPolicyNotFoundError) as caught:
                self.registry.next_step_due(tenant, target, BASE)
            self.assertEqual(str(caught.exception),
                             'Escalation policy not found')
        for bad_open in (None, 'bad', datetime(2026, 12, 21, 0, 0), True, [],
                         SECRET_SENTINEL):
            with self.assertRaises(
                    ep.EscalationPolicyValidationError) as caught:
                self.registry.next_step_due(TENANT_A, pid, bad_open)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_at in ('bad', datetime(2026, 12, 21, 0, 0), True, [],
                       SECRET_SENTINEL):
            with self.assertRaises(
                    ep.EscalationPolicyValidationError) as caught:
                self.registry.next_step_due(TENANT_A, pid, BASE, at=bad_at)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        with self.assertRaises(ep.EscalationPolicyValidationError) as caught:
            self.registry.next_step_due(
                TENANT_A, pid, datetime.max.replace(tzinfo=timezone.utc))
        self.assertEqual(str(caught.exception), 'opened_at is out of range')


class EscalationLifecycleTests(EscalationBase):
    def test_enabled_disabled_lifecycle_idempotence_events_and_notfound(self):
        policy = self.create()
        pid = policy['policy_id']
        disabled = self.registry.set_policy_enabled(
            TENANT_A, pid, False, actor=ACTOR_TWO,
            at=BASE + timedelta(minutes=5))
        self.assertEqual(set(disabled), {'policy', 'changed', 'event'})
        self.assertIs(disabled['changed'], True)
        self.assertIs(disabled['policy']['enabled'], False)
        self.assertEqual(disabled['policy']['revision'], 2)
        self.assertEqual(disabled['policy']['created_at'], iso(BASE))
        self.assertEqual(disabled['policy']['created_by'], ACTOR)
        self.assertEqual(disabled['policy']['updated_at'],
                         iso(BASE + timedelta(minutes=5)))
        self.assertEqual(disabled['policy']['updated_by'], ACTOR_TWO)
        self.assertEqual(disabled['policy']['steps'], policy['steps'])
        event = disabled['event']
        self.assertEqual(set(event), EVENT_KEYS)
        self.assertEqual(event['event_id'], 2)
        self.assertEqual(event['tenant_id'], TENANT_A)
        self.assertEqual(event['policy_id'], pid)
        self.assertEqual(event['action'], 'policy_disabled')
        self.assertEqual(event['actor'], ACTOR_TWO)
        self.assertEqual(event['at'], iso(BASE + timedelta(minutes=5)))
        self.assertEqual(event['detail'], {'enabled': False, 'revision': 2})
        self.assertEqual(self.registry.get_policy(TENANT_A, pid),
                         disabled['policy'])
        events = self.registry.list_events(TENANT_A, policy_id=pid)['items']
        self.assertEqual([item['action'] for item in events],
                         ['policy_created', 'policy_disabled'])
        # Same-state toggles are idempotent no-ops with no event/time change.
        for result in (
                self.registry.disable_policy(
                    TENANT_A, pid, actor=ACTOR_THREE,
                    at=BASE + timedelta(minutes=10)),
                self.registry.set_policy_enabled(
                    TENANT_A, pid, False, actor=ACTOR_THREE,
                    at=BASE + timedelta(minutes=12))):
            self.assertIs(result['changed'], False)
            self.assertIsNone(result['event'])
            self.assertEqual(result['policy'], disabled['policy'])
        self.assertEqual(self.registry.list_events(
            TENANT_A, policy_id=pid)['count'], 2)
        enabled = self.registry.enable_policy(
            TENANT_A, pid, actor=ACTOR, at=BASE + timedelta(minutes=15))
        self.assertIs(enabled['changed'], True)
        self.assertIs(enabled['policy']['enabled'], True)
        self.assertEqual(enabled['policy']['revision'], 3)
        self.assertEqual(enabled['policy']['updated_at'],
                         iso(BASE + timedelta(minutes=15)))
        self.assertEqual(enabled['policy']['updated_by'], ACTOR)
        self.assertEqual(enabled['event']['action'], 'policy_enabled')
        self.assertEqual(enabled['event']['detail'],
                         {'enabled': True, 'revision': 3})
        self.assertEqual(enabled['event']['at'],
                         iso(BASE + timedelta(minutes=15)))
        noop = self.registry.set_policy_enabled(
            TENANT_A, pid, True, actor=ACTOR_TWO,
            at=BASE + timedelta(minutes=20))
        self.assertIs(noop['changed'], False)
        self.assertIsNone(noop['event'])
        self.assertEqual(noop['policy'], enabled['policy'])
        events = self.registry.list_events(TENANT_A, policy_id=pid)['items']
        self.assertEqual([item['action'] for item in events],
                         ['policy_created', 'policy_disabled',
                          'policy_enabled'])
        # Initially-disabled policy creation and explicit aware 'at'.
        second = self.create(
            trigger_label='service_alert',
            severity_threshold_label='critical',
            steps=({'role_label': 'operations', 'delay_minutes': 5},),
            enabled=False, actor=ACTOR_TWO,
            at=BASE + timedelta(hours=1))
        self.assertIs(second['enabled'], False)
        self.assertEqual(second['revision'], 1)
        self.assertEqual(second['created_at'], iso(BASE + timedelta(hours=1)))
        self.assertEqual(second['updated_by'], ACTOR_TWO)
        second_enabled = self.registry.enable_policy(
            TENANT_A, second['policy_id'], actor=ACTOR_THREE,
            at='2026-12-21T09:00:00+08:00')
        self.assertIs(second_enabled['changed'], True)
        self.assertEqual(second_enabled['policy']['revision'], 2)
        self.assertEqual(second_enabled['event']['at'],
                         iso(BASE + timedelta(hours=1)))
        # Missing/foreign policy ids are generic not-found without mutation.
        unknown = 'esp_' + 'f' * 24
        before_a = self.registry.get_policy(TENANT_A, pid)
        before_events = self.registry.list_events(TENANT_A)
        for tenant, target in ((TENANT_A, unknown), (TENANT_B, pid)):
            for method in (self.registry.enable_policy,
                           self.registry.disable_policy):
                with self.assertRaises(
                        ep.EscalationPolicyNotFoundError) as caught:
                    method(tenant, target, actor=ACTOR, at=BASE)
                self.assertEqual(str(caught.exception),
                                 'Escalation policy not found')
        self.assertEqual(self.registry.get_policy(TENANT_A, pid), before_a)
        self.assertEqual(self.registry.list_events(TENANT_A), before_events)
        self.assertEqual(self.registry.list_policies(TENANT_B)['count'], 0)
        self.assertEqual(self.registry.list_events(TENANT_B)['count'], 0)


class EscalationListTests(EscalationBase):
    def test_list_filters_pagination_and_event_filters(self):
        p1 = self.create(
            trigger_label='alpha_alert', severity_threshold_label='warning',
            steps=DEFAULT_STEPS, enabled=True)
        p2 = self.create(
            trigger_label='Bravo_Alert', severity_threshold_label='critical',
            steps=({'role_label': 'site_ops', 'delay_minutes': 5},),
            enabled=False)
        p3 = self.create(
            trigger_label='charlie_alert', severity_threshold_label='info',
            steps=(
                {'role_label': 'dispatch', 'delay_minutes': 0},
                {'role_label': 'manager', 'delay_minutes': 30},
            ),
            enabled=True)
        p4 = self.create(
            trigger_label='delta_alert', severity_threshold_label='warning',
            steps=({'role_label': 'operations', 'delay_minutes': 10},),
            enabled=True)
        p5 = self.create(
            trigger_label='echo_alert', severity_threshold_label='debug',
            steps=({'role_label': 'operations', 'delay_minutes': 0},),
            enabled=False)
        p1_disabled = self.registry.disable_policy(
            TENANT_A, p1['policy_id'], actor=ACTOR_TWO,
            at=BASE + timedelta(minutes=10))
        self.assertIs(p1_disabled['changed'], True)
        listed = self.registry.list_policies(TENANT_A)
        self.assertEqual(listed['count'], 5)
        self.assertEqual([item['policy_id'] for item in listed['items']],
                         [p1['policy_id'], p2['policy_id'], p3['policy_id'],
                          p4['policy_id'], p5['policy_id']])
        self.assertEqual(listed['items'], [
            self.registry.get_policy(TENANT_A, item['policy_id'])
            for item in (p1, p2, p3, p4, p5)])

        def listed_ids(**kwargs):
            return [item['policy_id']
                    for item in self.registry.list_policies(
                        TENANT_A, **kwargs)['items']]

        self.assertEqual(listed_ids(trigger_label='alpha_alert'),
                         [p1['policy_id']])
        self.assertEqual(listed_ids(trigger_label='ALPHA_ALERT'),
                         [p1['policy_id']])
        self.assertEqual(listed_ids(trigger_label='BRAVO_ALERT'),
                         [p2['policy_id']])
        self.assertEqual(listed_ids(trigger_label='missing_trigger'), [])
        self.assertEqual(listed_ids(severity_threshold_label='warning'),
                         [p1['policy_id'], p4['policy_id']])
        self.assertEqual(listed_ids(severity_threshold_label='debug'),
                         [p5['policy_id']])
        self.assertEqual(listed_ids(enabled=True),
                         [p3['policy_id'], p4['policy_id']])
        self.assertEqual(listed_ids(enabled=False),
                         [p1['policy_id'], p2['policy_id'], p5['policy_id']])
        self.assertEqual(listed_ids(trigger_label='delta_alert',
                                    severity_threshold_label='warning',
                                    enabled=True),
                         [p4['policy_id']])
        self.assertEqual(listed_ids(trigger_label='alpha_alert',
                                    enabled=True), [])
        self.assertEqual(listed_ids(limit=2, offset=0),
                         [p1['policy_id'], p2['policy_id']])
        self.assertEqual(listed_ids(limit=2, offset=2),
                         [p3['policy_id'], p4['policy_id']])
        self.assertEqual(listed_ids(limit=2, offset=4), [p5['policy_id']])
        self.assertEqual(listed_ids(limit=2, offset=10), [])
        self.assertEqual(listed_ids(limit=1, offset=1), [p2['policy_id']])
        # Event chronological filters/pagination.
        events = self.registry.list_events(TENANT_A)
        self.assertEqual(events['count'], 6)
        self.assertEqual([item['event_id'] for item in events['items']],
                         [1, 2, 3, 4, 5, 6])
        self.assertEqual(self.registry.list_events(
            TENANT_A, action='policy_created')['count'], 5)
        disabled_events = self.registry.list_events(
            TENANT_A, action='policy_disabled')['items']
        self.assertEqual(len(disabled_events), 1)
        self.assertEqual(disabled_events[0]['policy_id'], p1['policy_id'])
        p1_events = self.registry.list_events(
            TENANT_A, policy_id=p1['policy_id'])['items']
        self.assertEqual([item['action'] for item in p1_events],
                         ['policy_created', 'policy_disabled'])
        self.assertEqual([item['event_id'] for item in self.registry.list_events(
            TENANT_A, limit=2, offset=1)['items']], [2, 3])
        self.assertEqual(self.registry.list_events(
            TENANT_A, policy_id=p1['policy_id'], action='policy_created'
        )['items'], [p1_events[0]])
        self.assertEqual(self.registry.list_events(
            TENANT_A, limit=1, offset=5)['items'], [events['items'][5]])
        self.assertEqual(self.registry.list_events(
            TENANT_A, limit=2, offset=10)['count'], 0)
        self.assertEqual(self.registry.list_events(TENANT_B)['count'], 0)
        # Invalid list/event filters fail validation without echoing secrets.
        for kwargs in (
                {'trigger_label': ''}, {'trigger_label': 'bad label'},
                {'trigger_label': 'bad/trigger'},
                {'trigger_label': 'bad ' + SECRET_SENTINEL},
                {'severity_threshold_label': 'urgent'},
                {'severity_threshold_label': 'WARNING'},
                {'severity_threshold_label': 1},
                {'enabled': 1}, {'enabled': 'true'}, {'enabled': 0},
                {'limit': 0}, {'limit': 501}, {'limit': True},
                {'limit': 1.5}, {'offset': -1}, {'offset': 100001},
                {'offset': True}):
            with self.subTest(query=kwargs):
                with self.assertRaises(
                        ep.EscalationPolicyValidationError) as caught:
                    self.registry.list_policies(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for kwargs in (
                {'policy_id': ''}, {'policy_id': 'bad id'},
                {'policy_id': 'esp_' + 'g' * 24},
                {'policy_id': 'inc_' + '0' * 24},
                {'action': 'created'}, {'action': 3}, {'action': True},
                {'action': SECRET_SENTINEL},
                {'limit': 0}, {'limit': 501}, {'limit': True},
                {'offset': -1}, {'offset': 100001}, {'offset': True}):
            with self.subTest(event_query=kwargs):
                with self.assertRaises(
                        ep.EscalationPolicyValidationError) as caught:
                    self.registry.list_events(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))


class EscalationValidationTests(EscalationBase):
    def test_validation_secret_free_errors_clock_generator_imports(self):
        for bad_now in (42, 'clock', []):
            with self.assertRaises(ep.EscalationPolicyValidationError):
                ep.PilotEscalationPolicyRegistry(':memory:', now=bad_now)
        for bad_gen in (42, 'gen', []):
            with self.assertRaises(ep.EscalationPolicyValidationError):
                ep.PilotEscalationPolicyRegistry(
                    ':memory:', now=lambda: BASE, id_generator=bad_gen)
        with self.assertRaises(ep.EscalationPolicyValidationError):
            ep.PilotEscalationPolicyRegistry(None)
        bad_dir = self.root / 'as_directory'
        bad_dir.mkdir(mode=0o700)
        with self.assertRaises(ep.EscalationPolicyStorageError):
            ep.PilotEscalationPolicyRegistry(bad_dir)
        # Creation validation never writes rows/events or echoes secrets.
        valid = dict(trigger_label='incident_opened',
                     severity_threshold_label='warning',
                     steps=DEFAULT_STEPS, enabled=True, actor=ACTOR)
        for tenant in (None, '', ' ten', 'ten ', 'te n', 'te\x00n',
                       't' * 201, 7, True, ['ten'],
                       ' ' + SECRET_SENTINEL + ' ',
                       'token=' + SECRET_SENTINEL):
            with self.assertRaises(
                    ep.EscalationPolicyValidationError) as caught:
                self.create(tenant, **valid)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for actor in (123, [], '', '   ', ' actor', 'actor ', 'a b',
                      'a\x00b', 'a' * 255, 'actor ' + SECRET_SENTINEL,
                      'token=' + SECRET_SENTINEL):
            with self.assertRaises(
                    ep.EscalationPolicyValidationError) as caught:
                self.create(TENANT_C, **{**valid, 'actor': actor})
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        bad_labels = (
            None, '', ' label', 'label ', 'bad label', 'bad/label',
            'a' * 129, 7, True, ['label'],
            'label ' + SECRET_SENTINEL, 'token:' + SECRET_SENTINEL)
        for bad_label in bad_labels:
            with self.subTest(trigger=repr(bad_label)):
                with self.assertRaises(
                        ep.EscalationPolicyValidationError) as caught:
                    self.create(TENANT_C, **{**valid,
                                            'trigger_label': bad_label})
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for severity in (None, '', 'urgent', 'WARNING', 1, True, ['info'],
                         SECRET_SENTINEL):
            with self.assertRaises(
                    ep.EscalationPolicyValidationError) as caught:
                self.create(TENANT_C, **{
                    **valid, 'severity_threshold_label': severity})
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for enabled in (None, 1, 0, 'true', [], SECRET_SENTINEL):
            with self.assertRaises(
                    ep.EscalationPolicyValidationError) as caught:
                self.create(TENANT_C, **{**valid, 'enabled': enabled})
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for at in (datetime(2026, 12, 21, 0, 0), 'not-a-time', True, [],
                   SECRET_SENTINEL):
            with self.assertRaises(
                    ep.EscalationPolicyValidationError) as caught:
                self.create(TENANT_C, **{**valid, 'at': at})
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for policy_id in ('', ' esp_', 'esp_bad', 'esp_' + 'g' * 24,
                          'inc_' + '0' * 24, 3, True, SECRET_SENTINEL):
            with self.assertRaises(
                    ep.EscalationPolicyValidationError) as caught:
                self.create(TENANT_C, **{**valid, 'policy_id': policy_id})
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        bad_steps = (
            None, [], {}, 'x', [{'role_label': 'operations',
                                 'delay_minutes': 0}] * 21,
            ['not-a-step'],
            [{'role_label': 'operations'}],
            [{'role_label': 'operations', 'delay_minutes': 0, 'note': 'x'}],
            [{'role_label': 'operations', 'delay_minutes': 0,
              'note': SECRET_SENTINEL}],
            [{'role_label': 'bad role', 'delay_minutes': 0}],
            [{'role_label': 'operations', 'delay_minutes': -1}],
            [{'role_label': 'operations', 'delay_minutes': True}],
            [{'role_label': 'operations', 'delay_minutes': 1.5}],
            [{'role_label': 'operations', 'delay_minutes': '5'}],
            [{'role_label': 'operations',
              'delay_minutes': ep.MAX_DELAY_MINUTES + 1}],
            [{'role_label': 'operations', 'delay_minutes': 15},
             {'role_label': 'manager', 'delay_minutes': 0}],
        )
        for steps in bad_steps:
            with self.subTest(steps=repr(steps)[:80]):
                with self.assertRaises(
                        ep.EscalationPolicyValidationError) as caught:
                    self.create(TENANT_C, **{**valid, 'steps': steps})
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.registry.list_policies(TENANT_C)['count'], 0)
        self.assertEqual(self.registry.list_events(TENANT_C)['count'], 0)
        # Accepted boundaries: 20 steps, max delay, max label, system actor,
        # explicit policy id and aware timezone-offset at.
        boundary_steps = [
            {'role_label': 'role_%02d' % index,
             'delay_minutes': ep.MAX_DELAY_MINUTES}
            for index in range(ep.MAX_STEPS)
        ]
        boundary = self.create(
            TENANT_C, trigger_label='S' * 128,
            severity_threshold_label='debug', steps=boundary_steps,
            enabled=False, actor=None, policy_id='esp_' + 'a' * 24,
            at='2026-12-21T08:00:00+08:00')
        self.assertEqual(boundary['policy_id'], 'esp_' + 'a' * 24)
        self.assertEqual(boundary['step_count'], ep.MAX_STEPS)
        self.assertEqual(boundary['created_by'], 'system')
        self.assertEqual(boundary['created_at'], iso(BASE))
        self.assertEqual(boundary['steps'][-1]['delay_minutes'],
                         ep.MAX_DELAY_MINUTES)
        self.assertEqual(self.registry.list_events(TENANT_C)['count'], 1)
        # Runtime bad clocks/id generators fail closed secret-free.
        valid_args = dict(trigger_label='clock_trigger',
                          severity_threshold_label='warning',
                          steps=({'role_label': 'operations',
                                  'delay_minutes': 0},),
                          enabled=True, actor=ACTOR)
        bad_clocks = (
            lambda: (_ for _ in ()).throw(RuntimeError(SECRET_SENTINEL)),
            lambda: datetime(2026, 12, 21, 0, 0),
            lambda: float('nan'),
            lambda: SECRET_SENTINEL,
            lambda: True,
        )
        for bad_clock in bad_clocks:
            registry = ep.PilotEscalationPolicyRegistry(
                ':memory:', now=bad_clock)
            try:
                with self.assertRaises(ep.EscalationPolicyError) as caught:
                    registry.create_policy(TENANT_A, **valid_args)
                self.assertEqual(str(caught.exception),
                                 'Escalation policy clock is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
            finally:
                registry.close()
        bad_generators = (
            lambda prefix: (_ for _ in ()).throw(
                RuntimeError(SECRET_SENTINEL)),
            lambda prefix: SECRET_SENTINEL,
            lambda prefix: 'esp_bad',
            lambda prefix: 'inc_' + '0' * 24,
            lambda prefix: 123,
            lambda prefix: None,
        )
        for bad_generator in bad_generators:
            registry = ep.PilotEscalationPolicyRegistry(
                ':memory:', now=lambda: BASE, id_generator=bad_generator)
            try:
                with self.assertRaises(ep.EscalationPolicyError) as caught:
                    registry.create_policy(TENANT_A, **valid_args)
                self.assertEqual(str(caught.exception),
                                 'Escalation policy id generator is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
            finally:
                registry.close()
        # Query/toggle/schedule validation on a clean tenant-A policy.
        policy = self.create(TENANT_A)
        pid = policy['policy_id']
        before_policy = self.registry.get_policy(TENANT_A, pid)
        before_events = self.registry.list_events(TENANT_A)
        for bad_id in (None, '', ' esp', 'esp_bad', 'esp_' + 'g' * 24,
                       'inc_' + '0' * 24, 3, True, SECRET_SENTINEL):
            for call in (
                    lambda i=bad_id: self.registry.get_policy(TENANT_A, i),
                    lambda i=bad_id: self.registry.set_policy_enabled(
                        TENANT_A, i, False, actor=ACTOR),
                    lambda i=bad_id: self.registry.next_step_due(
                        TENANT_A, i, BASE)):
                with self.assertRaises(
                        ep.EscalationPolicyValidationError) as caught:
                    call()
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_enabled in (None, 1, 0, 'true', [], SECRET_SENTINEL):
            with self.assertRaises(
                    ep.EscalationPolicyValidationError) as caught:
                self.registry.set_policy_enabled(
                    TENANT_A, pid, bad_enabled, actor=ACTOR)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_actor in (123, [], '', ' actor', 'a b', 'a\x00b',
                          'a' * 255, 'actor ' + SECRET_SENTINEL,
                          'token=' + SECRET_SENTINEL):
            with self.assertRaises(
                    ep.EscalationPolicyValidationError) as caught:
                self.registry.set_policy_enabled(
                    TENANT_A, pid, False, actor=bad_actor)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for tenant in (None, '', ' ten', 'te n', 't' * 201, 7, True,
                       ' ' + SECRET_SENTINEL + ' '):
            for call in (
                    lambda t=tenant: self.registry.list_policies(t),
                    lambda t=tenant: self.registry.list_events(t),
                    lambda t=tenant: self.registry.get_policy(t, pid),
                    lambda t=tenant: self.registry.set_policy_enabled(
                        t, pid, False, actor=ACTOR),
                    lambda t=tenant: self.registry.next_step_due(t, pid, BASE)):
                with self.assertRaises(
                        ep.EscalationPolicyValidationError) as caught:
                    call()
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_at in (datetime(2026, 12, 21, 0, 0), 'bad', True, [],
                       SECRET_SENTINEL):
            for call in (
                    lambda a=bad_at: self.registry.set_policy_enabled(
                        TENANT_A, pid, False, actor=ACTOR, at=a),
                    lambda a=bad_at: self.registry.next_step_due(
                        TENANT_A, pid, BASE, at=a)):
                with self.assertRaises(
                        ep.EscalationPolicyValidationError) as caught:
                    call()
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.registry.get_policy(TENANT_A, pid),
                         before_policy)
        self.assertEqual(self.registry.list_events(TENANT_A), before_events)
        # Missing valid id on toggle/schedule is generic not-found.
        for call in (
                lambda: self.registry.set_policy_enabled(
                    TENANT_A, 'esp_' + 'f' * 24, False, actor=ACTOR),
                lambda: self.registry.next_step_due(
                    TENANT_A, 'esp_' + 'f' * 24, BASE)):
            with self.assertRaises(ep.EscalationPolicyNotFoundError) as caught:
                call()
            self.assertEqual(str(caught.exception),
                             'Escalation policy not found')
        # Unknown keyword arguments are rejected by Python signatures.
        for call in (
                lambda: self.registry.create_policy(
                    TENANT_A, **valid_args, note='not accepted'),
                lambda: self.registry.set_policy_enabled(
                    TENANT_A, pid, False, actor=ACTOR, reason='not accepted'),
                lambda: self.registry.next_step_due(
                    TENANT_A, pid, BASE, duration='not accepted'),
                lambda: self.registry.list_policies(TENANT_A, paging='x')):
            with self.assertRaises(TypeError):
                call()
        self.assertEqual(self.registry.get_policy(TENANT_A, pid),
                         before_policy)
        self.assertEqual(self.registry.list_events(TENANT_A), before_events)
        # Import guard, error hierarchy and forbidden commercial/text keys.
        path = Path(ep.__file__)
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
            'secrets', 'sqlite3', 'threading', 'time',
            'pilot_notification_prefs', 'tenant_auth',
        }
        self.assertLessEqual(imported, allowed, imported - allowed)
        for error_type in (
                ep.EscalationPolicyValidationError,
                ep.EscalationPolicyNotFoundError,
                ep.EscalationPolicyConflictError,
                ep.EscalationPolicyStorageError):
            self.assertTrue(issubclass(error_type, ep.EscalationPolicyError))
            self.assertTrue(issubclass(error_type, ValueError))
        forbidden = {
            'email', 'phone', 'contact', 'recipient', 'message', 'note',
            'notes', 'title', 'description', 'payload', 'paging', 'delivery',
            'customer', 'compliance', 'price', 'pricing', 'cost', 'secret',
            'password', 'token',
        }
        payloads = (
            before_policy,
            before_events,
            self.registry.next_step_due(TENANT_A, pid, BASE, at=BASE),
        )
        for payload in payloads:
            keys = {key.lower() for key in all_dict_keys(payload)}
            self.assertFalse(keys & forbidden, keys & forbidden)
        self.assertNotIn(SECRET_SENTINEL, json.dumps(payloads, sort_keys=True))


class EscalationIsolationPersistenceTests(EscalationBase):
    def test_tenant_isolation_private_persistence_triggers_schema(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'nested' / 'escalation.sqlite3'
            clock = MutableClock(BASE)
            fixed_id = 'esp_' + '1' * 24

            def fixed_generator(prefix):
                return fixed_id

            registry = ep.PilotEscalationPolicyRegistry(
                path, now=clock, id_generator=fixed_generator)
            try:
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
                self.assertEqual(
                    stat.S_IMODE(path.parent.stat().st_mode), 0o700)
                policy_a = registry.create_policy(
                    TENANT_A, trigger_label='incident_opened',
                    severity_threshold_label='warning', steps=DEFAULT_STEPS,
                    enabled=True, actor=ACTOR)
                policy_b = registry.create_policy(
                    TENANT_B, trigger_label='incident_opened',
                    severity_threshold_label='warning',
                    steps=({'role_label': 'site_ops', 'delay_minutes': 5},),
                    enabled=False, actor=ACTOR_TWO)
                self.assertEqual(policy_a['policy_id'], fixed_id)
                self.assertEqual(policy_b['policy_id'], fixed_id)
                self.assertEqual(policy_a['tenant_id'], TENANT_A)
                self.assertEqual(policy_b['tenant_id'], TENANT_B)
                self.assertEqual(policy_a['step_count'], 3)
                self.assertEqual(policy_b['step_count'], 1)
                self.assertEqual(registry.get_policy(TENANT_A, fixed_id),
                                 policy_a)
                self.assertEqual(registry.get_policy(TENANT_B, fixed_id),
                                 policy_b)
                self.assertEqual([item['tenant_id']
                                  for item in registry.list_policies(
                                      TENANT_A)['items']], [TENANT_A])
                self.assertEqual([item['tenant_id']
                                  for item in registry.list_policies(
                                      TENANT_B)['items']], [TENANT_B])
                disabled_a = registry.disable_policy(
                    TENANT_A, fixed_id, actor=ACTOR_TWO,
                    at=BASE + timedelta(minutes=10))
                self.assertIs(disabled_a['changed'], True)
                self.assertEqual(disabled_a['policy']['revision'], 2)
                self.assertEqual(registry.get_policy(
                    TENANT_B, fixed_id)['revision'], 1)
                self.assertIs(registry.get_policy(
                    TENANT_B, fixed_id)['enabled'], False)
                schedule_a = registry.next_step_due(
                    TENANT_A, fixed_id, BASE, at=BASE + timedelta(minutes=20))
                schedule_b = registry.next_step_due(
                    TENANT_B, fixed_id, BASE, at=BASE + timedelta(minutes=20))
                self.assertIs(schedule_a['enabled'], False)
                self.assertEqual(schedule_a['due_step_count'], 0)
                self.assertIs(schedule_b['enabled'], False)
                self.assertEqual(schedule_b['total_step_count'], 1)
                self.assertEqual([item['action']
                                  for item in registry.list_events(
                                      TENANT_A)['items']],
                                 ['policy_created', 'policy_disabled'])
                self.assertEqual(registry.list_events(TENANT_B)['count'], 1)
                # Foreign tenant C reads/toggles/schedules nothing.
                self.assertIsNone(registry.get_policy(TENANT_C, fixed_id))
                for call in (
                        lambda: registry.disable_policy(
                            TENANT_C, fixed_id, actor=ACTOR),
                        lambda: registry.next_step_due(
                            TENANT_C, fixed_id, BASE)):
                    with self.assertRaises(
                            ep.EscalationPolicyNotFoundError) as caught:
                        call()
                    self.assertEqual(str(caught.exception),
                                     'Escalation policy not found')
                self.assertEqual(registry.list_policies(TENANT_C)['count'], 0)
                self.assertEqual(registry.list_events(TENANT_C)['count'], 0)
                # Exhausted id generator and duplicate natural/id conflicts.
                before_a = registry.list_policies(TENANT_A)
                before_a_events = registry.list_events(TENANT_A)
                with self.assertRaises(
                        ep.EscalationPolicyStorageError) as caught:
                    registry.create_policy(
                        TENANT_A, trigger_label='other_trigger',
                        severity_threshold_label='warning',
                        steps=({'role_label': 'operations',
                                'delay_minutes': 0},),
                        enabled=True, actor=ACTOR)
                self.assertEqual(str(caught.exception),
                                 'Could not allocate escalation policy id')
                self.assertEqual(registry.list_policies(TENANT_A), before_a)
                self.assertEqual(registry.list_events(TENANT_A),
                                 before_a_events)
                with self.assertRaises(
                        ep.EscalationPolicyConflictError) as caught:
                    registry.create_policy(
                        TENANT_A, trigger_label='incident_opened',
                        severity_threshold_label='warning', steps=DEFAULT_STEPS,
                        enabled=True, actor=ACTOR)
                self.assertEqual(
                    str(caught.exception),
                    'An escalation policy already exists for this trigger and severity threshold')
                with self.assertRaises(
                        ep.EscalationPolicyConflictError) as caught:
                    registry.create_policy(
                        TENANT_A, trigger_label='explicit_duplicate',
                        severity_threshold_label='warning',
                        steps=({'role_label': 'operations',
                                'delay_minutes': 0},),
                        enabled=True, actor=ACTOR, policy_id=fixed_id)
                self.assertEqual(str(caught.exception),
                                 'Escalation policy already exists')
                self.assertEqual(registry.list_policies(TENANT_A), before_a)
                self.assertEqual(registry.list_events(TENANT_A),
                                 before_a_events)
            finally:
                registry.close()
            # Private persistence/reopen/context/idempotent close.
            with ep.PilotEscalationPolicyRegistry(
                    path, now=lambda: BASE) as reopened:
                self.assertIsInstance(reopened, ep.EscalationPolicyRegistry)
                self.assertIsInstance(reopened, ep.EscalationPolicyStore)
                self.assertEqual(reopened.get_policy(
                    TENANT_A, fixed_id)['revision'], 2)
                self.assertEqual(reopened.get_policy(
                    TENANT_B, fixed_id)['revision'], 1)
                self.assertEqual(reopened.list_events(TENANT_A)['count'], 2)
                self.assertEqual(reopened.list_events(TENANT_B)['count'], 1)
                schedule = reopened.next_step_due(
                    TENANT_A, fixed_id, BASE)
                self.assertIs(schedule['enabled'], False)
                reopened.close()
                reopened.close()
                for call in (
                        lambda: reopened.get_policy(TENANT_A, fixed_id),
                        lambda: reopened.list_policies(TENANT_A),
                        lambda: reopened.list_events(TENANT_A),
                        lambda: reopened.create_policy(
                            TENANT_A, trigger_label='after_close',
                            severity_threshold_label='warning',
                            steps=DEFAULT_STEPS, enabled=True, actor=ACTOR),
                        lambda: reopened.set_policy_enabled(
                            TENANT_A, fixed_id, True, actor=ACTOR),
                        lambda: reopened.next_step_due(
                            TENANT_A, fixed_id, BASE)):
                    with self.assertRaises(
                            ep.EscalationPolicyStorageError) as caught:
                        call()
                    self.assertEqual(str(caught.exception),
                                     'Escalation policy storage unavailable')
            # Schema columns, no extra tables, raw bytes and triggers.
            with sqlite3.connect(path) as db:
                tables = {row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                    " AND name NOT LIKE 'sqlite_%'")}
                self.assertEqual(tables, {
                    ep.POLICIES_TABLE, ep.STEPS_TABLE, ep.EVENTS_TABLE,
                })
                columns = {
                    table: {row[1] for row in db.execute(
                        'PRAGMA table_info(' + table + ')')}
                    for table in tables
                }
                self.assertEqual(columns[ep.POLICIES_TABLE], POLICY_COLUMNS)
                self.assertEqual(columns[ep.STEPS_TABLE], STEP_COLUMNS)
                self.assertEqual(columns[ep.EVENTS_TABLE], EVENT_COLUMNS)
                forbidden_columns = (
                    'email', 'phone', 'contact', 'recipient', 'message',
                    'note', 'title', 'description', 'customer', 'compliance',
                    'price', 'cost', 'tax', 'password', 'secret', 'token')
                for table_columns in columns.values():
                    for column in table_columns:
                        lowered = column.lower()
                        for marker in forbidden_columns:
                            self.assertNotIn(marker, lowered)
                for statement, params in (
                        ('DELETE FROM ' + ep.POLICIES_TABLE
                         + ' WHERE tenant_id=? AND policy_id=?',
                         (TENANT_A, fixed_id)),
                        ('UPDATE ' + ep.POLICIES_TABLE
                         + " SET trigger_label='tamper'"
                         ' WHERE tenant_id=? AND policy_id=?',
                         (TENANT_A, fixed_id)),
                        ('UPDATE ' + ep.POLICIES_TABLE
                         + " SET severity_threshold='critical'"
                         ' WHERE tenant_id=? AND policy_id=?',
                         (TENANT_A, fixed_id)),
                        ('UPDATE ' + ep.POLICIES_TABLE
                         + ' SET enabled=1 WHERE tenant_id=? AND policy_id=?',
                         (TENANT_A, fixed_id)),
                        ('UPDATE ' + ep.POLICIES_TABLE
                         + " SET created_by='tamper', enabled=1,"
                         ' revision=revision+1'
                         ' WHERE tenant_id=? AND policy_id=?',
                         (TENANT_A, fixed_id)),
                        ('DELETE FROM ' + ep.STEPS_TABLE
                         + ' WHERE tenant_id=? AND policy_id=?',
                         (TENANT_A, fixed_id)),
                        ('UPDATE ' + ep.STEPS_TABLE
                         + " SET role_label='tamper'"
                         ' WHERE tenant_id=? AND policy_id=?',
                         (TENANT_A, fixed_id)),
                        ('UPDATE ' + ep.STEPS_TABLE
                         + ' SET delay_minutes=0'
                         ' WHERE tenant_id=? AND policy_id=?',
                         (TENANT_A, fixed_id)),
                        ('DELETE FROM ' + ep.EVENTS_TABLE
                         + ' WHERE tenant_id=?', (TENANT_A,)),
                        ('UPDATE ' + ep.EVENTS_TABLE
                         + " SET actor='tamper' WHERE tenant_id=?",
                         (TENANT_A,))):
                    with self.assertRaises(sqlite3.DatabaseError):
                        db.execute(statement, params)
                self.assertEqual(db.execute(
                    'SELECT trigger_label, severity_threshold, enabled,'
                    ' revision, created_by FROM ' + ep.POLICIES_TABLE +
                    ' WHERE tenant_id=? AND policy_id=?',
                    (TENANT_A, fixed_id)).fetchone(),
                    ('incident_opened', 'warning', 0, 2, ACTOR))
                self.assertEqual(db.execute(
                    'SELECT COUNT(*) FROM ' + ep.STEPS_TABLE
                    + ' WHERE tenant_id=? AND policy_id=?',
                    (TENANT_A, fixed_id)).fetchone()[0], 3)
                self.assertEqual(db.execute(
                    'SELECT COUNT(*) FROM ' + ep.EVENTS_TABLE
                    + ' WHERE tenant_id=?', (TENANT_A,)).fetchone()[0], 2)
            raw = path.read_bytes().lower()
            self.assertNotIn(SECRET_SENTINEL.lower().encode(), raw)
            for marker in (b'password', b'secret', b'contact_email',
                           b'compliance', b'price', b'recipient'):
                self.assertNotIn(marker, raw)
        # In-memory context manager, aliases and closed-store failures.
        with ep.PilotEscalationPolicyRegistry(
                ':memory:', now=MutableClock(BASE)) as memory:
            self.assertIsInstance(memory, ep.EscalationPolicyStore)
            policy = memory.create_policy(
                TENANT_A, trigger_label='memory_trigger',
                severity_threshold_label='info', steps=DEFAULT_STEPS,
                enabled=True, actor=ACTOR)
            disabled = memory.disable_policy(
                TENANT_A, policy['policy_id'], actor=ACTOR,
                at=BASE + timedelta(minutes=1))
            self.assertIs(disabled['changed'], True)
            self.assertIs(disabled['policy']['enabled'], False)
            self.assertEqual(memory.next_step_due(
                TENANT_A, policy['policy_id'], BASE,
                at=BASE + timedelta(minutes=10))['due_step_count'], 0)
        for call in (
                lambda: memory.get_policy(TENANT_A, policy['policy_id']),
                lambda: memory.list_policies(TENANT_A),
                lambda: memory.list_events(TENANT_A),
                lambda: memory.disable_policy(
                    TENANT_A, policy['policy_id'], actor=ACTOR),
                lambda: memory.next_step_due(
                    TENANT_A, policy['policy_id'], BASE)):
            with self.assertRaises(ep.EscalationPolicyStorageError) as caught:
                call()
            self.assertEqual(str(caught.exception),
                             'Escalation policy storage unavailable')


if __name__ == '__main__':
    unittest.main()
