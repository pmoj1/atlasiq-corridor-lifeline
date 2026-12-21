"""A321 tenant-scoped pilot incident registry/escalation backend tests.

Synthetic temp SQLite only. Covers allowlist/validation, severity timer tables,
deterministic read-only timer evaluation, acknowledgement/escalation/resolution
state machine, resolution notes, tenant isolation across registry/mutations/
timer application/audit, append-only audit metadata without free text/secrets,
private persistence/reopen, concurrency, and absence of external-call imports or
pricing fields. No network, email, provider, deployment or package actions.
"""
import ast
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline.pilot_incidents import (
    ACK_TIMEOUT_SECONDS, DEFAULT_LIST_LIMIT, ESCALATION_DELAY_SECONDS,
    INCIDENT_STATES, MAX_DESCRIPTION_LENGTH, MAX_NOTE_LENGTH,
    MAX_TITLE_LENGTH, PilotIncidentStore, PilotIncidents, REDACTED, SEVERITIES,
    IncidentConflict, IncidentError, IncidentNotFound, IncidentStateError,
    IncidentValidationError,
)

BASE_TIME = datetime(2026, 12, 21, 12, 0, 0, tzinfo=timezone.utc)
SECRET_ACTOR = 'operator token=SYNTHETIC-A321-SECRET-44 password=abc'
TITLE = 'Synthetic pilot incident'
DESCRIPTION = 'Synthetic synthetic-only incident description; no customer data.'
RESOLUTION = 'Synthetic resolution note: verified in isolated test only.'


def make_store(**kwargs):
    kwargs.setdefault('now', lambda: BASE_TIME)
    return PilotIncidentStore(':memory:', **kwargs)


class ValidationAndRegistryTests(unittest.TestCase):
    def test_constants_and_constructor_validation(self):
        self.assertEqual(SEVERITIES, ('low', 'medium', 'high', 'critical'))
        self.assertEqual(INCIDENT_STATES,
                         ('open', 'acknowledged', 'escalated', 'resolved'))
        self.assertEqual(set(ACK_TIMEOUT_SECONDS), set(SEVERITIES))
        self.assertEqual(set(ESCALATION_DELAY_SECONDS), set(SEVERITIES))
        for table in (ACK_TIMEOUT_SECONDS, ESCALATION_DELAY_SECONDS):
            for value in table.values():
                self.assertIs(type(value), int)
                self.assertGreater(value, 0)
        self.assertIs(PilotIncidents, PilotIncidentStore)
        for now in (42, 'clock', []):
            with self.assertRaises(IncidentValidationError):
                PilotIncidentStore(':memory:', now=now)

    def test_create_and_input_validation_rejects_without_writes(self):
        store = make_store()
        self.addCleanup(store.close)
        for tenant in (None, '', ' ten_a', 'ten_a ', 'ten a', 'ten\x00a',
                       't' * 201, 7):
            with self.assertRaises(IncidentValidationError):
                store.create_incident(tenant, TITLE)
        for title in (None, '', '   ', 'bad\ntitle', 'bad\x00title', 3,
                      't' * (MAX_TITLE_LENGTH + 1)):
            with self.assertRaises(IncidentValidationError):
                store.create_incident('ten_a', title)
        for severity in (None, '', 'urgent', 'HIGH', 1):
            with self.assertRaises(IncidentValidationError):
                store.create_incident('ten_a', TITLE, severity)
        for description in (None, 3, 'bad\x00description', 'd' * 4001):
            with self.assertRaises(IncidentValidationError):
                store.create_incident('ten_a', TITLE, description=description)
        for incident_id in ('', ' bad', 'bad id', 'bad/id', 'a' * 129, 7):
            with self.assertRaises(IncidentValidationError):
                store.create_incident('ten_a', TITLE, incident_id=incident_id)
        for actor in (123, [], '', '   ', 'bad\nactor', 'a' * 255):
            with self.assertRaises(IncidentValidationError):
                store.create_incident('ten_a', TITLE, actor=actor)
        for created_at in ('2026-12-21T12:00:00', 'not-a-date',
                           datetime(2026, 12, 21, 12, 0), True, []):
            with self.assertRaises(IncidentValidationError):
                store.create_incident('ten_a', TITLE, created_at=created_at)
        self.assertEqual(store.list_incidents('ten_a'), [])
        self.assertEqual(store.list_audit('ten_a'), [])

        created = store.create_incident(
            'ten_a', '  ' + TITLE + '  ', 'high',
            description='  ' + DESCRIPTION + '  ', incident_id='inc-fixed-1',
            actor='operator@example.invalid',
            created_at='2026-12-21T20:00:00+08:00')
        self.assertEqual(created['id'], 'inc-fixed-1')
        self.assertEqual(created['tenant_id'], 'ten_a')
        self.assertEqual(created['title'], TITLE)
        self.assertEqual(created['description'], DESCRIPTION)
        self.assertEqual(created['severity'], 'high')
        self.assertEqual(created['state'], 'open')
        self.assertEqual(created['created_at'], '2026-12-21T12:00:00.000000+00:00')
        self.assertEqual(created['updated_at'], created['created_at'])
        self.assertEqual(created['created_by'], 'operator@example.invalid')
        self.assertEqual(created['updated_by'], 'operator@example.invalid')
        self.assertEqual(created['acknowledgement_due_at'],
                         '2026-12-21T12:30:00.000000+00:00')
        self.assertEqual(created['escalation_due_at'],
                         '2026-12-21T12:30:00.000000+00:00')
        self.assertEqual(created['escalation_count'], 0)
        self.assertIsNone(created['acknowledged_at'])
        self.assertIsNone(created['resolved_at'])
        self.assertIsNone(created['resolution_note'])
        self.assertEqual(created['audit']['action'], 'incident_created')
        self.assertEqual(created['audit']['from_state'], None)
        self.assertEqual(created['audit']['to_state'], 'open')
        self.assertEqual(created['audit']['incident_id'], 'inc-fixed-1')

        with self.assertRaises(IncidentConflict):
            store.create_incident(
                'ten_a', 'Duplicate', incident_id='inc-fixed-1')
        # Same incident id is independent under another tenant.
        other = store.create_incident(
            'ten_b', 'Synthetic tenant B incident', 'low',
            incident_id='inc-fixed-1', created_at=BASE_TIME)
        self.assertEqual(other['tenant_id'], 'ten_b')
        self.assertEqual(other['severity'], 'low')

        auto = store.create_incident(
            'ten_a', 'Synthetic auto id incident', created_at=BASE_TIME)
        self.assertTrue(auto['id'].startswith('inc_'))
        self.assertGreater(len(auto['id']), 10)
        self.assertNotEqual(auto['id'], 'inc-fixed-1')
        self.assertEqual(len(store.list_incidents('ten_a')), 2)


class TimerEvaluationTests(unittest.TestCase):
    def test_severity_ack_deadlines_are_deterministic_and_side_effect_free(self):
        store = make_store()
        self.addCleanup(store.close)
        for severity in SEVERITIES:
            with self.subTest(severity=severity):
                created = store.create_incident(
                    'ten_a', f'Synthetic {severity} incident', severity,
                    incident_id=f'inc-{severity}', created_at=BASE_TIME)
                due = BASE_TIME + timedelta(seconds=ACK_TIMEOUT_SECONDS[severity])
                self.assertEqual(created['acknowledgement_due_at'],
                                 due.isoformat(timespec='microseconds'))
                self.assertEqual(created['escalation_due_at'],
                                 due.isoformat(timespec='microseconds'))
                before = due - timedelta(microseconds=1)
                evaluation = store.evaluate_incident(
                    'ten_a', f'inc-{severity}', at=before)
                self.assertEqual(evaluation['state'], 'open')
                self.assertEqual(evaluation['at'],
                                 before.isoformat(timespec='microseconds'))
                self.assertEqual(evaluation['acknowledgement_due_at'],
                                 due.isoformat(timespec='microseconds'))
                self.assertEqual(evaluation['escalation_due_at'],
                                 due.isoformat(timespec='microseconds'))
                self.assertFalse(evaluation['acknowledgement_overdue'])
                self.assertFalse(evaluation['escalation_due'])
                self.assertIsNone(evaluation['escalation_reason_if_due'])
                self.assertEqual(evaluation['next_action'], 'acknowledge')
                at_due = store.evaluate_incident(
                    'ten_a', f'inc-{severity}', at=due)
                self.assertTrue(at_due['acknowledgement_overdue'])
                self.assertTrue(at_due['escalation_due'])
                self.assertEqual(at_due['escalation_reason_if_due'],
                                 'acknowledgement_overdue')
                self.assertEqual(at_due['next_action'], 'escalate')
                # Repeated/time-zone-equivalent evaluation is identical and
                # writes no incident/audit changes.
                again = store.evaluate_incident(
                    'ten_a', f'inc-{severity}',
                    at=due.astimezone(timezone(timedelta(hours=8))).isoformat())
                self.assertEqual(again, at_due)
                self.assertEqual(store.get_incident(
                    'ten_a', f'inc-{severity}')['state'], 'open')
                self.assertEqual(store.list_audit('ten_a', limit=500).count(
                    next(item for item in store.list_audit('ten_a')
                         if item['action'] == 'incident_created')), 1)
        self.assertEqual(len(store.list_audit('ten_a')), len(SEVERITIES))

    def test_acknowledged_escalation_timer_uses_acknowledgement_time(self):
        store = make_store()
        self.addCleanup(store.close)
        created = store.create_incident(
            'ten_a', TITLE, 'medium', incident_id='inc-ack',
            created_at=BASE_TIME)
        acked_at = BASE_TIME + timedelta(seconds=60)
        acked = store.acknowledge(
            'ten_a', 'inc-ack', 'operator@example.invalid',
            note='Synthetic acknowledgement note', at=acked_at)
        self.assertTrue(acked['changed'])
        due = acked_at + timedelta(
            seconds=ESCALATION_DELAY_SECONDS['medium'])
        self.assertEqual(acked['incident']['acknowledgement_due_at'],
                         created['acknowledgement_due_at'])
        self.assertEqual(acked['incident']['escalation_due_at'],
                         due.isoformat(timespec='microseconds'))
        before = store.evaluate_incident(
            'ten_a', 'inc-ack', at=due - timedelta(microseconds=1))
        self.assertFalse(before['acknowledgement_overdue'])
        self.assertFalse(before['escalation_due'])
        self.assertEqual(before['next_action'], 'resolve')
        exact = store.evaluate_incident('ten_a', 'inc-ack', at=due)
        self.assertTrue(exact['escalation_due'])
        self.assertFalse(exact['acknowledgement_overdue'])
        self.assertEqual(exact['escalation_reason_if_due'],
                         'escalation_timer')
        self.assertEqual(exact['next_action'], 'escalate')

    def test_invalid_evaluation_inputs_and_missing_ids(self):
        store = make_store()
        self.addCleanup(store.close)
        store.create_incident('ten_a', TITLE, incident_id='inc-1')
        for bad_at in ('2026-12-21T12:00:00', 'bad', True, []):
            with self.assertRaises(IncidentValidationError):
                store.evaluate_incident('ten_a', 'inc-1', at=bad_at)
        for args in (('ten_a', 'inc-missing'), ('ten_b', 'inc-1')):
            with self.assertRaises(IncidentNotFound) as raised:
                store.evaluate_incident(*args, at=BASE_TIME)
            self.assertEqual(str(raised.exception), 'Incident not found')


class StateMachineTests(unittest.TestCase):
    def test_acknowledge_escalate_resolve_idempotence_and_resolution_note(self):
        store = make_store()
        self.addCleanup(store.close)
        store.create_incident(
            'ten_a', TITLE, 'critical', incident_id='inc-flow',
            created_at=BASE_TIME)
        ack = store.acknowledge(
            'ten_a', 'inc-flow', 'operator@example.invalid',
            note='Synthetic ack note', at=BASE_TIME + timedelta(seconds=15))
        self.assertTrue(ack['changed'])
        incident = ack['incident']
        self.assertEqual(incident['state'], 'acknowledged')
        self.assertEqual(incident['acknowledged_by'],
                         'operator@example.invalid')
        self.assertEqual(incident['acknowledgement_note'],
                         'Synthetic ack note')
        self.assertEqual(incident['acknowledged_at'],
                         '2026-12-21T12:00:15.000000+00:00')
        self.assertEqual(ack['audit']['action'], 'incident_acknowledged')
        self.assertEqual(ack['audit']['from_state'], 'open')
        self.assertEqual(ack['audit']['to_state'], 'acknowledged')
        again = store.acknowledge(
            'ten_a', 'inc-flow', 'other@example.invalid',
            note='Different note ignored', at=BASE_TIME + timedelta(seconds=20))
        self.assertFalse(again['changed'])
        self.assertIsNone(again['audit'])
        self.assertEqual(again['incident']['acknowledgement_note'],
                         'Synthetic ack note')
        self.assertEqual(len(store.list_audit('ten_a')), 2)

        escalated = store.escalate(
            'ten_a', 'inc-flow', 'operator@example.invalid',
            reason='Synthetic manual escalation', at=BASE_TIME + timedelta(seconds=30))
        self.assertTrue(escalated['changed'])
        self.assertEqual(escalated['incident']['state'], 'escalated')
        self.assertEqual(escalated['incident']['escalation_count'], 1)
        self.assertEqual(escalated['incident']['escalation_reason'],
                         'Synthetic manual escalation')
        self.assertEqual(escalated['incident']['escalated_by'],
                         'operator@example.invalid')
        self.assertEqual(escalated['audit']['action'], 'incident_escalated')
        self.assertEqual(escalated['audit']['from_state'], 'acknowledged')
        self.assertEqual(escalated['audit']['to_state'], 'escalated')
        repeat = store.escalate(
            'ten_a', 'inc-flow', 'operator@example.invalid',
            at=BASE_TIME + timedelta(seconds=31))
        self.assertFalse(repeat['changed'])
        self.assertIsNone(repeat['audit'])
        self.assertEqual(repeat['incident']['escalation_count'], 1)

        reack = store.acknowledge(
            'ten_a', 'inc-flow', 'operator@example.invalid',
            note='Re-acknowledged after escalation',
            at=BASE_TIME + timedelta(seconds=45))
        self.assertTrue(reack['changed'])
        self.assertEqual(reack['incident']['state'], 'acknowledged')
        self.assertEqual(reack['incident']['escalation_count'], 1)
        self.assertEqual(reack['audit']['from_state'], 'escalated')
        self.assertEqual(reack['audit']['to_state'], 'acknowledged')
        self.assertEqual(reack['incident']['escalation_due_at'],
                         (BASE_TIME + timedelta(
                             seconds=45 + ESCALATION_DELAY_SECONDS['critical'])
                          ).isoformat(timespec='microseconds'))

        before_resolve_audit = len(store.list_audit('ten_a'))
        for bad_note in (None, '', '   ', 3, 'bad\x00note', 'n' * 4001):
            with self.assertRaises(IncidentValidationError):
                store.resolve('ten_a', 'inc-flow', 'operator@example.invalid',
                              resolution_note=bad_note,
                              at=BASE_TIME + timedelta(seconds=50))
        self.assertEqual(len(store.list_audit('ten_a')), before_resolve_audit)
        self.assertEqual(
            store.get_incident('ten_a', 'inc-flow')['state'], 'acknowledged')

        resolved = store.resolve(
            'ten_a', 'inc-flow', 'operator@example.invalid',
            resolution_note='  ' + RESOLUTION + '  ',
            at=BASE_TIME + timedelta(minutes=2))
        self.assertTrue(resolved['changed'])
        self.assertEqual(resolved['incident']['state'], 'resolved')
        self.assertEqual(resolved['incident']['resolution_note'], RESOLUTION)
        self.assertEqual(resolved['incident']['resolved_by'],
                         'operator@example.invalid')
        self.assertEqual(resolved['incident']['resolved_at'],
                         '2026-12-21T12:02:00.000000+00:00')
        self.assertEqual(resolved['audit']['action'], 'incident_resolved')
        self.assertEqual(resolved['audit']['from_state'], 'acknowledged')
        self.assertEqual(resolved['audit']['to_state'], 'resolved')
        self.assertEqual(resolved['incident']['escalation_due_at'], None)

        for call in (
                lambda: store.resolve(
                    'ten_a', 'inc-flow', 'operator@example.invalid',
                    resolution_note=RESOLUTION, at=BASE_TIME),
                lambda: store.acknowledge(
                    'ten_a', 'inc-flow', 'operator@example.invalid',
                    at=BASE_TIME),
                lambda: store.escalate(
                    'ten_a', 'inc-flow', 'operator@example.invalid',
                    at=BASE_TIME)):
            with self.assertRaises(IncidentStateError):
                call()
        self.assertEqual(store.get_incident('ten_a', 'inc-flow')['state'],
                         'resolved')
        self.assertEqual(len(store.list_audit('ten_a')), before_resolve_audit + 1)

    def test_resolve_directly_from_open_and_missing_id_mutations(self):
        store = make_store()
        self.addCleanup(store.close)
        store.create_incident('ten_a', TITLE, incident_id='inc-open')
        resolved = store.resolve(
            'ten_a', 'inc-open', 'operator@example.invalid',
            resolution_note=RESOLUTION, at=BASE_TIME + timedelta(minutes=1))
        self.assertEqual(resolved['incident']['state'], 'resolved')
        self.assertIsNone(resolved['incident']['acknowledged_at'])
        self.assertEqual(resolved['audit']['from_state'], 'open')
        for operation in (
                lambda tenant, incident: store.acknowledge(tenant, incident),
                lambda tenant, incident: store.escalate(tenant, incident),
                lambda tenant, incident: store.resolve(
                    tenant, incident, resolution_note=RESOLUTION),
                lambda tenant, incident: store.evaluate_incident(tenant, incident)):
            for tenant, incident in (('ten_a', 'inc-missing'),
                                     ('ten_b', 'inc-open')):
                with self.subTest(tenant=tenant, incident=incident):
                    with self.assertRaises(IncidentNotFound):
                        operation(tenant, incident)
        self.assertEqual(store.get_incident('ten_b', 'inc-open'), None)
        self.assertEqual(
            store.get_incident('ten_a', 'inc-open')['state'], 'resolved')


class DeterministicTimerApplicationTests(unittest.TestCase):
    def test_apply_due_escalations_boundaries_only_tenant_and_idempotent(self):
        store = make_store()
        self.addCleanup(store.close)
        store.create_incident(
            'ten_a', 'Synthetic critical', 'critical', incident_id='inc-crit',
            created_at=BASE_TIME)
        store.create_incident(
            'ten_a', 'Synthetic low', 'low', incident_id='inc-low',
            created_at=BASE_TIME)
        store.create_incident(
            'ten_b', 'Synthetic other tenant', 'critical',
            incident_id='inc-b', created_at=BASE_TIME)
        ack_before_due = BASE_TIME + timedelta(seconds=60)
        store.acknowledge('ten_a', 'inc-low', 'operator@example.invalid',
                          at=ack_before_due)

        not_due = BASE_TIME + timedelta(seconds=10)
        result = store.apply_due_escalations('ten_a', at=not_due)
        self.assertEqual(result, {
            'tenant_id': 'ten_a', 'at': _iso(not_due),
            'checked': 2, 'escalated': [],
        })
        self.assertEqual(store.get_incident('ten_a', 'inc-crit')['state'], 'open')
        self.assertEqual(store.get_incident('ten_a', 'inc-low')['state'],
                         'acknowledged')

        # At critical ack deadline exactly, only the open critical incident
        # escalates; low acknowledged incident's escalation timer is later.
        due = BASE_TIME + timedelta(seconds=ACK_TIMEOUT_SECONDS['critical'])
        applied = store.apply_due_escalations('ten_a', at=due)
        self.assertEqual(applied['tenant_id'], 'ten_a')
        self.assertEqual(applied['at'], _iso(due))
        self.assertEqual(len(applied['escalated']), 1)
        escalated = applied['escalated'][0]
        self.assertEqual(escalated['reason'], 'acknowledgement_overdue')
        incident = escalated['incident']
        self.assertEqual(incident['id'], 'inc-crit')
        self.assertEqual(incident['state'], 'escalated')
        self.assertEqual(incident['escalation_count'], 1)
        self.assertEqual(incident['escalation_reason'],
                         'acknowledgement_overdue')
        self.assertEqual(incident['escalated_at'], _iso(due))
        self.assertEqual(incident['escalated_by'], 'system')
        self.assertEqual(escalated['audit']['action'], 'incident_escalated')
        self.assertEqual(escalated['audit']['actor'], 'system')
        self.assertEqual(escalated['audit']['from_state'], 'open')
        self.assertEqual(escalated['audit']['to_state'], 'escalated')
        # Other tenant is untouched; acknowledged incident not yet due.
        self.assertEqual(store.get_incident('ten_b', 'inc-b')['state'], 'open')
        self.assertEqual(store.get_incident('ten_a', 'inc-low')['state'],
                         'acknowledged')
        # Re-applying at the same time changes nothing.
        repeated = store.apply_due_escalations('ten_a', at=due)
        self.assertEqual(repeated['escalated'], [])
        self.assertEqual(store.get_incident('ten_a', 'inc-crit')[
            'escalation_count'], 1)

        # Acknowledged low incident escalates exactly at its escalation due.
        low_due = ack_before_due + timedelta(
            seconds=ESCALATION_DELAY_SECONDS['low'])
        early = store.apply_due_escalations(
            'ten_a', at=low_due - timedelta(microseconds=1))
        self.assertEqual(early['escalated'], [])
        low_applied = store.apply_due_escalations('ten_a', at=low_due)
        self.assertEqual(len(low_applied['escalated']), 1)
        low_incident = low_applied['escalated'][0]['incident']
        self.assertEqual(low_incident['id'], 'inc-low')
        self.assertEqual(low_incident['state'], 'escalated')
        self.assertEqual(low_incident['escalation_reason'], 'escalation_timer')
        self.assertEqual(
            low_applied['escalated'][0]['audit']['from_state'], 'acknowledged')
        # Tenant B is still untouched until its own apply call.
        self.assertEqual(store.get_incident('ten_b', 'inc-b')['state'], 'open')
        b_applied = store.apply_due_escalations('ten_b', at=due)
        self.assertEqual([item['incident']['id'] for item in b_applied['escalated']],
                         ['inc-b'])
        self.assertEqual(store.get_incident('ten_b', 'inc-b')['state'],
                         'escalated')

    def test_injected_clock_controls_create_evaluate_and_apply_defaults(self):
        current = [BASE_TIME]
        store = PilotIncidentStore(':memory:', now=lambda: current[0])
        self.addCleanup(store.close)
        created = store.create_incident(
            'ten_a', TITLE, 'high', incident_id='inc-clock')
        self.assertEqual(created['created_at'], _iso(BASE_TIME))
        due = BASE_TIME + timedelta(seconds=ACK_TIMEOUT_SECONDS['high'])
        current[0] = due - timedelta(microseconds=1)
        self.assertFalse(store.evaluate_incident(
            'ten_a', 'inc-clock')['escalation_due'])
        current[0] = due
        applied = store.apply_due_escalations('ten_a')
        self.assertEqual(applied['at'], _iso(due))
        self.assertEqual(len(applied['escalated']), 1)
        self.assertEqual(store.get_incident('ten_a', 'inc-clock')['state'],
                         'escalated')


class TenantIsolationAndAuditTests(unittest.TestCase):
    def test_registry_listing_filters_pagination_and_strict_tenant_isolation(self):
        store = make_store()
        self.addCleanup(store.close)
        a1 = store.create_incident(
            'ten_a', 'A one', 'low', incident_id='inc-shared',
            created_at=BASE_TIME)
        a2 = store.create_incident(
            'ten_a', 'A two', 'high', incident_id='inc-a2',
            created_at=BASE_TIME + timedelta(minutes=1))
        b1 = store.create_incident(
            'ten_b', 'B one', 'critical', incident_id='inc-shared',
            created_at=BASE_TIME + timedelta(minutes=2))
        self.assertNotEqual(a1['tenant_id'], b1['tenant_id'])
        store.acknowledge('ten_a', 'inc-a2', 'operator@example.invalid')
        store.acknowledge('ten_b', 'inc-shared', 'operator@example.invalid')

        a_items = store.list_incidents('ten_a')
        self.assertEqual([item['id'] for item in a_items], ['inc-a2', 'inc-shared'])
        self.assertTrue(all(item['tenant_id'] == 'ten_a' for item in a_items))
        b_items = store.list_incidents('ten_b')
        self.assertEqual([item['id'] for item in b_items], ['inc-shared'])
        self.assertEqual(b_items[0]['title'], 'B one')
        self.assertEqual(b_items[0]['severity'], 'critical')
        self.assertEqual(store.list_incidents('ten_unknown'), [])
        self.assertEqual(store.get_incident('ten_b', 'inc-a2'), None)
        self.assertEqual(store.get_incident('ten_unknown', 'inc-shared'), None)
        self.assertEqual(
            [item['id'] for item in store.list_incidents(
                'ten_a', severity='high')], ['inc-a2'])
        self.assertEqual(store.list_incidents('ten_a', severity='critical'), [])
        self.assertEqual(
            [item['id'] for item in store.list_incidents(
                'ten_a', state='acknowledged')], ['inc-a2'])
        self.assertEqual(
            [item['id'] for item in store.list_incidents(
                'ten_b', state='acknowledged')], ['inc-shared'])
        self.assertEqual(
            [item['id'] for item in store.list_incidents(
                'ten_a', limit=1, offset=0)], ['inc-a2'])
        self.assertEqual(
            [item['id'] for item in store.list_incidents(
                'ten_a', limit=1, offset=1)], ['inc-shared'])
        for bad in ('urgent', 'HIGH', '', 1):
            with self.assertRaises(IncidentValidationError):
                store.list_incidents('ten_a', severity=bad)
            with self.assertRaises(IncidentValidationError):
                store.list_incidents('ten_a', state=bad)

        # Foreign ids cannot be acknowledged/escalated/resolved/evaluated and
        # are indistinguishable from missing ids; prove with a B-only id.
        b_only = store.create_incident(
            'ten_b', 'B only', 'medium', incident_id='inc-b-only',
            created_at=BASE_TIME)
        for call in (
                lambda: store.acknowledge('ten_a', b_only['id'],
                                          'operator@example.invalid'),
                lambda: store.escalate('ten_a', b_only['id'],
                                       'operator@example.invalid'),
                lambda: store.resolve('ten_a', b_only['id'],
                                      resolution_note=RESOLUTION),
                lambda: store.evaluate_incident('ten_a', b_only['id'])):
            with self.assertRaises(IncidentNotFound):
                call()
        self.assertEqual(store.get_incident('ten_b', b_only['id'])['state'],
                         'open')
        # A2 vs B shared-id content never mixes.
        self.assertEqual(store.get_incident('ten_a', 'inc-shared')['title'],
                         'A one')
        self.assertEqual(store.get_incident('ten_b', 'inc-shared')['title'],
                         'B one')
        # Apply timers for A cannot touch B, and timers mutate only own tenant.
        store.apply_due_escalations(
            'ten_a', at=BASE_TIME + timedelta(days=2))
        self.assertEqual(store.get_incident('ten_b', 'inc-b-only')['state'],
                         'open')
        self.assertEqual(store.get_incident('ten_b', 'inc-shared')['state'],
                         'acknowledged')
        self.assertEqual(store.list_audit('ten_b', limit=500)[0]['tenant_id'],
                         'ten_b')
        self.assertTrue(all(item['tenant_id'] == 'ten_a'
                            for item in store.list_audit('ten_a', limit=500)))

    def test_audit_metadata_no_free_text_secret_redaction_pagination_and_append_only(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            data_dir = root / 'private-incidents'
            path = data_dir / 'pilot.sqlite3'
            store = PilotIncidentStore(path, now=lambda: BASE_TIME)
            try:
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
                self.assertEqual(stat.S_IMODE(data_dir.stat().st_mode), 0o700)
                created = store.create_incident(
                    'ten_a', TITLE, 'high', incident_id='inc-audit',
                    description=DESCRIPTION, actor=SECRET_ACTOR)
                self.assertEqual(created['created_by'], REDACTED)
                self.assertEqual(created['audit']['actor'], REDACTED)
                store.acknowledge(
                    'ten_a', 'inc-audit', 'operator@example.invalid',
                    note='Synthetic hidden acknowledgement note',
                    at=BASE_TIME + timedelta(seconds=10))
                store.escalate(
                    'ten_a', 'inc-audit', 'operator@example.invalid',
                    reason='Synthetic hidden escalation reason',
                    at=BASE_TIME + timedelta(seconds=20))
                resolved = store.resolve(
                    'ten_a', 'inc-audit', 'operator@example.invalid',
                    resolution_note=RESOLUTION,
                    at=BASE_TIME + timedelta(seconds=30))
                self.assertEqual(resolved['incident']['resolution_note'],
                                 RESOLUTION)
            finally:
                store.close()

            direct = sqlite3.connect(str(path))
            try:
                with self.assertRaises(sqlite3.IntegrityError):
                    direct.execute(
                        "UPDATE pilot_incident_audit SET actor='changed'")
                with self.assertRaises(sqlite3.IntegrityError):
                    direct.execute('DELETE FROM pilot_incident_audit')
                direct.rollback()
                self.assertEqual(direct.execute(
                    'SELECT COUNT(*) FROM pilot_incident_audit').fetchone()[0],
                    4)
            finally:
                direct.close()

            reopened = PilotIncidentStore(path, now=lambda: BASE_TIME)
            try:
                incident = reopened.get_incident('ten_a', 'inc-audit')
                self.assertEqual(incident['state'], 'resolved')
                self.assertEqual(incident['resolution_note'], RESOLUTION)
                audit = reopened.list_audit('ten_a')
                self.assertEqual(len(audit), 4)
                self.assertEqual(
                    [row['action'] for row in audit],
                    ['incident_resolved', 'incident_escalated',
                     'incident_acknowledged', 'incident_created'])
                expected_keys = {
                    'id', 'at', 'tenant_id', 'incident_id', 'actor', 'action',
                    'from_state', 'to_state'}
                for row in audit:
                    self.assertEqual(set(row), expected_keys)
                    self.assertEqual(row['tenant_id'], 'ten_a')
                    self.assertEqual(row['incident_id'], 'inc-audit')
                audit_blob = json.dumps(audit, sort_keys=True)
                for hidden in (TITLE, DESCRIPTION, RESOLUTION,
                               'Synthetic hidden acknowledgement note',
                               'Synthetic hidden escalation reason',
                               'SYNTHETIC-A321-SECRET-44', 'password=',
                               'token='):
                    self.assertNotIn(hidden, audit_blob)
                self.assertEqual(reopened.list_audit('ten_b'), [])
                self.assertEqual(reopened.list_audit(
                    'ten_a', incident_id='inc-other'), [])
                page = reopened.list_audit('ten_a', limit=1, offset=1)
                self.assertEqual(len(page), 1)
                self.assertEqual(page[0]['action'], 'incident_escalated')
                self.assertEqual(reopened.list_audit(
                    'ten_a', incident_id='inc-audit', limit=1, offset=0)[0][
                        'action'], 'incident_resolved')
                # Closed store refuses further operations; close is idempotent.
                reopened.close()
                reopened.close()
                for call in (
                        lambda: reopened.get_incident('ten_a', 'inc-audit'),
                        lambda: reopened.list_incidents('ten_a'),
                        lambda: reopened.list_audit('ten_a'),
                        lambda: reopened.evaluate_incident(
                            'ten_a', 'inc-audit'),
                        lambda: reopened.create_incident('ten_a', TITLE),
                        lambda: reopened.acknowledge('ten_a', 'inc-audit'),
                        lambda: reopened.escalate('ten_a', 'inc-audit'),
                        lambda: reopened.resolve(
                            'ten_a', 'inc-audit', resolution_note=RESOLUTION),
                        lambda: reopened.apply_due_escalations('ten_a')):
                    with self.assertRaises(IncidentError):
                        call()
            finally:
                reopened.close()

    def test_no_external_call_imports_or_pricing_fields(self):
        source = Path(__file__).resolve().parents[1] / 'corridor_lifeline' / 'pilot_incidents.py'
        tree = ast.parse(source.read_text(encoding='utf-8'))
        imports = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports.update(alias.name.split('.')[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imports.add(node.module.split('.')[0])
        for forbidden in ('urllib', 'http', 'socket', 'smtplib', 'requests',
                          'subprocess', 'ftplib', 'telnetlib', 'ssl'):
            self.assertNotIn(forbidden, imports)
        store = make_store()
        self.addCleanup(store.close)
        incident = store.create_incident('ten_a', TITLE, 'low',
                                         incident_id='inc-payload')
        result = store.acknowledge('ten_a', 'inc-payload',
                                   'operator@example.invalid')
        evaluation = store.evaluate_incident(
            'ten_a', 'inc-payload', at=BASE_TIME)
        applied = store.apply_due_escalations(
            'ten_a', at=BASE_TIME + timedelta(days=2))
        blob = json.dumps([incident, result, evaluation, applied],
                          sort_keys=True).lower()
        for marker in ('price', 'pricing', 'currency', 'billing', 'invoice',
                       'revenue', '$', 'usd'):
            self.assertNotIn(marker, blob)


class ConcurrencyTests(unittest.TestCase):
    def test_concurrent_mutations_and_timer_application_are_serialized(self):
        store = make_store()
        self.addCleanup(store.close)
        created = store.create_incident(
            'ten_a', TITLE, 'critical', incident_id='inc-concurrent')
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(
                lambda _: store.acknowledge(
                    'ten_a', 'inc-concurrent', 'operator@example.invalid'),
                range(12)))
        self.assertEqual(sum(1 for item in results if item['changed']), 1)
        self.assertEqual(
            sum(1 for item in results if item['audit'] is not None), 1)
        self.assertEqual(len(store.list_audit('ten_a')), 2)

        # Concurrent duplicate creation of the same incident id yields one win.
        with ThreadPoolExecutor(max_workers=6) as pool:
            futures = [pool.submit(
                store.create_incident, 'ten_a', 'Duplicate probe', 'low',
                incident_id='inc-race') for _ in range(8)]
            successes = 0
            conflicts = 0
            for future in futures:
                try:
                    future.result()
                    successes += 1
                except IncidentConflict:
                    conflicts += 1
        self.assertEqual((successes, conflicts), (1, 7))

        # Concurrent due-timer application escalates once.
        store2 = make_store()
        self.addCleanup(store2.close)
        store2.create_incident(
            'ten_a', 'Timer race', 'critical', incident_id='inc-timer',
            created_at=BASE_TIME)
        due = BASE_TIME + timedelta(seconds=ACK_TIMEOUT_SECONDS['critical'])
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(
                lambda _: store2.apply_due_escalations('ten_a', at=due),
                range(12)))
        self.assertEqual(
            sum(len(result['escalated']) for result in results), 1)
        self.assertEqual(
            store2.get_incident('ten_a', 'inc-timer')['escalation_count'], 1)
        self.assertEqual(
            len([row for row in store2.list_audit('ten_a')
                 if row['action'] == 'incident_escalated']), 1)
        self.assertIs(type(created['escalation_count']), int)


def _iso(instant):
    return instant.isoformat(timespec='microseconds')


if __name__ == '__main__':
    unittest.main()
