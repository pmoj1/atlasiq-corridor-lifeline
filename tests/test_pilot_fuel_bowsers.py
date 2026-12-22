"""A435 deterministic synthetic tests for tenant fuel bowser registry backend.

Temp SQLite/in-memory fixtures and injected clocks only; no real fuel bowsers,
inspections, fuel measurements, live telemetry, certification, people,
customers, contacts, prices, secrets, network, email, provider, deployment or
external calls. Covers tenant fuel bowser records (bowser/site/capacity labels,
caller-supplied inspection-due date, warning window days), inclusive
deterministic due/overdue flags, in-service/maintenance/retired lifecycle,
caller-supplied level-label history (labels only, no telemetry claim),
list/filter/pagination, due/overdue/history queries, deterministic
site/status/capacity rollups, strict tenant isolation, private storage,
immutable/no-delete triggers, clock/id/cap failure paths, deterministic
equality and caller-supplied/no-inspection/no-measurement/no-telemetry
honesty flags.
"""
import ast
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, datetime, timedelta, timezone
import http.client
import io
import json
import os
from pathlib import Path
from unittest.mock import patch
import smtplib
import socket
import sqlite3
import stat
import tempfile
import threading
import unittest

from corridor_lifeline import pilot_fuel_bowsers as fb

UTC = timezone.utc
T0 = datetime(2026, 12, 22, 8, 0, tzinfo=UTC)
TODAY = date(2026, 12, 22)
TENANT_A = 'ten_a435_alpha'
TENANT_B = 'ten_a435_beta'
ACTOR = 'synthetic-fuel-bowser-coordinator'
ACTOR_B = 'synthetic-fuel-bowser-supervisor'
SECRET_MARKER = 'SYNTHETIC-A435-SECRET-MARKER-7d2e'
SECRET_TEXT = 'token=' + SECRET_MARKER
EMAIL_FIXTURE = 'synthetic.person@example.test'
PHONE_FIXTURE = '+61 400 000 000'
URL_FIXTURE = 'https://example.test/synthetic'

BOWSER_KEYS = {
    'bowser_id', 'tenant_id', 'bowser_label', 'site_label',
    'capacity_label', 'inspection_due_date', 'warning_window_days', 'status',
    'is_in_service', 'is_in_maintenance', 'is_retired', 'is_active',
    'evaluated_at', 'evaluated_date', 'days_until_due',
    'is_in_warning_window', 'is_due_today', 'is_due', 'is_overdue',
    'due_state', 'created_at', 'created_by', 'updated_at', 'updated_by',
    'status_changed_at', 'maintenance_at', 'retired_at', 'revision',
    'record_source', 'caller_supplied_only', 'inspection_performed',
    'fuel_measurement_performed', 'live_telemetry_connected',
    'level_labels_only', 'certification_claimed',
    'safety_compliance_claimed', 'regulatory_compliance_claimed',
    'caller_supplied_notice', 'external_calls',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'bowser_id', 'action', 'actor', 'at', 'detail',
}
LEVEL_KEYS = {
    'event_id', 'tenant_id', 'bowser_id', 'level_label', 'recorded_at',
    'recorded_by', 'level_source', 'live_telemetry_connected',
    'level_labels_only', 'external_calls',
}


def iso(value):
    return value.astimezone(UTC).isoformat(timespec='microseconds')


def generated_id(number):
    return fb.BOWSER_ID_PREFIX + format(number, '024x')


def next_id_generator():
    counter = [0]

    def generate(prefix):
        counter[0] += 1
        return prefix + format(counter[0], '024x')

    return generate


class PilotFuelBowserTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'fuel-bowsers.sqlite3'
        self.clock = [T0]
        self.store = fb.PilotFuelBowserRegistry(
            self.path, now=lambda: self.clock[0],
            id_generator=next_id_generator())
        self.addCleanup(self.store.close)

    def valid_kwargs(self, **overrides):
        kwargs = {
            'bowser_label': 'Bowser-01',
            'site_label': 'Site-North',
            'capacity_label': 'Capacity-1000L',
            'inspection_due_date': date(2027, 1, 5),
            'warning_window_days': 30,
            'actor': ACTOR,
            'at': None,
            'bowser_id': None,
        }
        kwargs.update(overrides)
        return kwargs

    def create(self, tenant=TENANT_A, store=None, **overrides):
        target = self.store if store is None else store
        return target.create_bowser(tenant, **self.valid_kwargs(**overrides))

    def expected_bowser(self, **overrides):
        values = {
            'bowser_id': generated_id(1),
            'tenant_id': TENANT_A,
            'bowser_label': 'Bowser-01',
            'site_label': 'Site-North',
            'capacity_label': 'Capacity-1000L',
            'inspection_due_date': '2027-01-05',
            'warning_window_days': 30,
            'status': 'in_service',
            'is_in_service': True,
            'is_in_maintenance': False,
            'is_retired': False,
            'is_active': True,
            'evaluated_at': iso(T0),
            'evaluated_date': '2026-12-22',
            'days_until_due': 14,
            'is_in_warning_window': True,
            'is_due_today': False,
            'is_due': True,
            'is_overdue': False,
            'due_state': 'due_soon',
            'created_at': iso(T0),
            'created_by': ACTOR,
            'updated_at': iso(T0),
            'updated_by': ACTOR,
            'status_changed_at': iso(T0),
            'maintenance_at': None,
            'retired_at': None,
            'revision': 1,
            'record_source': 'caller_supplied_synthetic',
            'caller_supplied_only': True,
            'inspection_performed': False,
            'fuel_measurement_performed': False,
            'live_telemetry_connected': False,
            'level_labels_only': True,
            'certification_claimed': False,
            'safety_compliance_claimed': False,
            'regulatory_compliance_claimed': False,
            'caller_supplied_notice': fb.CALLER_SUPPLIED_NOTICE,
            'external_calls': 0,
        }
        values.update(overrides)
        return values

    def test_create_exact_fields_due_states_and_validation(self):
        created = self.create(
            bowser_label='  Bowser-01  ', site_label='  Site-North  ',
            capacity_label='  Capacity-1000L  ',
            inspection_due_date='2027-01-05',
            actor='  synthetic-fuel-bowser-coordinator  ',
        )
        self.assertEqual(set(created), BOWSER_KEYS)
        self.assertEqual(len(created), 39)
        expected = self.expected_bowser()
        self.assertEqual(created, expected)
        self.assertEqual(
            self.store.get_bowser(TENANT_A, created['bowser_id']),
            expected)
        self.assertEqual(
            self.store.get_record(TENANT_A, created['bowser_id']),
            expected)
        self.assertEqual(self.store.list_bowsers(TENANT_A), {
            'items': [expected], 'count': 1,
            'evaluated_at': iso(T0), 'evaluated_date': '2026-12-22',
        })
        self.assertEqual(self.store.list_records(TENANT_A),
                         self.store.list_bowsers(TENANT_A))
        events = self.store.list_history(TENANT_A)
        self.assertEqual(len(events), 1)
        self.assertEqual(set(events[0]), EVENT_KEYS)
        self.assertEqual(events[0], {
            'event_id': 1,
            'tenant_id': TENANT_A,
            'bowser_id': generated_id(1),
            'action': 'created',
            'actor': ACTOR,
            'at': iso(T0),
            'detail': {
                'bowser_label': 'Bowser-01',
                'site_label': 'Site-North',
                'capacity_label': 'Capacity-1000L',
                'inspection_due_date': '2027-01-05',
                'warning_window_days': 30,
                'status': 'in_service',
                'revision': 1,
            },
        })

        due_today = self.create(
            bowser_label='Due-Today', inspection_due_date=TODAY)
        due_tomorrow = self.create(
            bowser_label='Due-Tomorrow', inspection_due_date='2026-12-23',
            warning_window_days=1)
        outside = self.create(
            bowser_label='Just-Outside', inspection_due_date='2026-12-24',
            warning_window_days=1)
        boundary = self.create(
            bowser_label='At-Warning-Exact',
            inspection_due_date='2027-01-21', warning_window_days=30)
        outside_warning = self.create(
            bowser_label='Outside-Warning',
            inspection_due_date='2027-01-22', warning_window_days=30)
        overdue = self.create(
            bowser_label='Overdue-One', inspection_due_date='2026-12-21',
            warning_window_days=30)
        zero_today = self.create(
            bowser_label='Zero-Today', inspection_due_date=TODAY,
            warning_window_days=0)
        zero_tomorrow = self.create(
            bowser_label='Zero-Tomorrow',
            inspection_due_date='2026-12-23', warning_window_days=0)
        self.assertEqual(due_today['inspection_due_date'], '2026-12-22')
        self.assertEqual(due_today['days_until_due'], 0)
        self.assertTrue(due_today['is_due_today'])
        self.assertTrue(due_today['is_in_warning_window'])
        self.assertTrue(due_today['is_due'])
        self.assertFalse(due_today['is_overdue'])
        self.assertEqual(due_today['due_state'], 'due_today')
        self.assertEqual(due_tomorrow['days_until_due'], 1)
        self.assertTrue(due_tomorrow['is_in_warning_window'])
        self.assertFalse(due_tomorrow['is_due_today'])
        self.assertEqual(due_tomorrow['due_state'], 'due_soon')
        self.assertFalse(outside['is_in_warning_window'])
        self.assertFalse(outside['is_due'])
        self.assertEqual(outside['due_state'], 'not_due')
        self.assertTrue(boundary['is_in_warning_window'])
        self.assertEqual(boundary['days_until_due'], 30)
        self.assertEqual(boundary['due_state'], 'due_soon')
        self.assertFalse(outside_warning['is_in_warning_window'])
        self.assertFalse(outside_warning['is_due'])
        self.assertEqual(outside_warning['due_state'], 'not_due')
        self.assertEqual(overdue['days_until_due'], -1)
        self.assertTrue(overdue['is_overdue'])
        self.assertTrue(overdue['is_due'])
        self.assertFalse(overdue['is_in_warning_window'])
        self.assertEqual(overdue['due_state'], 'overdue')
        self.assertTrue(zero_today['is_due_today'])
        self.assertTrue(zero_today['is_in_warning_window'])
        self.assertTrue(zero_today['is_due'])
        self.assertEqual(zero_today['due_state'], 'due_today')
        self.assertFalse(zero_tomorrow['is_in_warning_window'])
        self.assertFalse(zero_tomorrow['is_due'])
        self.assertEqual(zero_tomorrow['due_state'], 'not_due')

        default_window = self.store.create_bowser(
            TENANT_A, bowser_label='Default-Window',
            site_label='Site-North', capacity_label='Capacity-1000L',
            inspection_due_date=TODAY)
        self.assertEqual(default_window['warning_window_days'], 30)
        self.assertEqual(default_window['created_by'], 'system')
        default_actor = self.create(
            bowser_label='Default-Actor', actor=None)
        self.assertEqual(default_actor['created_by'], 'system')
        sensitive = self.create(
            bowser_label='Sensitive-Actor', actor=SECRET_TEXT)
        self.assertEqual(sensitive['created_by'], fb.REDACTED)
        pii_actor = self.create(
            bowser_label='PII-Actor', actor=EMAIL_FIXTURE)
        self.assertEqual(pii_actor['created_by'], fb.REDACTED)
        phone_actor = self.create(
            bowser_label='Phone-Actor', actor=PHONE_FIXTURE)
        self.assertEqual(phone_actor['created_by'], fb.REDACTED)

        explicit_id = fb.BOWSER_ID_PREFIX + 'a' * 24
        explicit = self.create(
            bowser_label='Explicit-Bowser', bowser_id=explicit_id)
        self.assertEqual(explicit['bowser_id'], explicit_id)
        before = self.store.list_bowsers(TENANT_A, limit=500)
        before_events = self.store.list_history(TENANT_A, limit=500)
        with self.assertRaises(fb.FuelBowserConflictError) as caught:
            self.create(
                bowser_label='Duplicate-Id', bowser_id=explicit_id)
        self.assertEqual(str(caught.exception), 'Fuel bowser already exists')
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(caught.exception.code, 'fuel_bowser_conflict')
        self.assertEqual(self.store.list_bowsers(TENANT_A, limit=500),
                         before)
        self.assertEqual(self.store.list_history(TENANT_A, limit=500),
                         before_events)

        with self.assertRaises(fb.FuelBowserValidationError) as caught:
            self.store.get_bowser(TENANT_A, 'bad')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        with self.assertRaises(fb.FuelBowserValidationError) as caught:
            self.store.get_bowser(SECRET_TEXT, generated_id(1))
        self.assertNotIn(SECRET_MARKER, str(caught.exception))

        invalid_tenants = ('', '   ', ' bad', 'bad tenant', 'x' * 201,
                           None, 123, SECRET_TEXT, EMAIL_FIXTURE,
                           PHONE_FIXTURE)
        for tenant in invalid_tenants:
            with self.subTest(tenant=tenant):
                with self.assertRaises(
                        fb.FuelBowserValidationError) as caught:
                    self.store.create_bowser(
                        tenant, **self.valid_kwargs())
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        invalid_cases = [
            {'bowser_label': ''}, {'bowser_label': '   '},
            {'bowser_label': None}, {'bowser_label': 123},
            {'bowser_label': 'bad\nlabel'},
            {'bowser_label': 'c' * 161},
            {'bowser_label': SECRET_TEXT},
            {'bowser_label': EMAIL_FIXTURE},
            {'bowser_label': PHONE_FIXTURE},
            {'bowser_label': URL_FIXTURE},
            {'site_label': ''}, {'site_label': 'bad\tlabel'},
            {'site_label': 's' * 161}, {'site_label': SECRET_TEXT},
            {'site_label': PHONE_FIXTURE},
            {'capacity_label': ''}, {'capacity_label': '   '},
            {'capacity_label': None}, {'capacity_label': 123},
            {'capacity_label': 'bad\nlabel'},
            {'capacity_label': 'p' * 161},
            {'capacity_label': SECRET_TEXT},
            {'capacity_label': EMAIL_FIXTURE},
            {'inspection_due_date': None},
            {'inspection_due_date': True},
            {'inspection_due_date': 123},
            {'inspection_due_date': datetime(2027, 1, 5, 8, 0)},
            {'inspection_due_date': '2027-01-05T00:00:00Z'},
            {'inspection_due_date': ' 2027-01-05'},
            {'inspection_due_date': '2027-1-5'},
            {'inspection_due_date': '2027-02-30'},
            {'inspection_due_date': '05-01-2027'},
            {'inspection_due_date': SECRET_TEXT},
            {'warning_window_days': -1},
            {'warning_window_days': 3651},
            {'warning_window_days': True},
            {'warning_window_days': 1.5},
            {'warning_window_days': '30'},
            {'warning_window_days': None},
            {'warning_window_days': SECRET_TEXT},
            {'actor': ''}, {'actor': '  '}, {'actor': 123},
            {'actor': 'a' * 255}, {'actor': 'bad\nactor'},
            {'actor': True},
            {'at': 'bad'}, {'at': datetime(2026, 12, 22, 8, 0)},
            {'at': True}, {'at': date(2026, 12, 22)},
            {'at': float('nan')}, {'at': SECRET_TEXT},
            {'bowser_id': 'bad'},
            {'bowser_id': fb.BOWSER_ID_PREFIX + 'A' * 24},
            {'bowser_id': fb.BOWSER_ID_PREFIX + 'a' * 23},
            {'bowser_id': 123}, {'bowser_id': SECRET_TEXT},
        ]
        for overrides in invalid_cases:
            with self.subTest(overrides=overrides):
                with self.assertRaises(
                        fb.FuelBowserValidationError) as caught:
                    self.create(**overrides)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for extra_key, extra_value in (
            ('email', EMAIL_FIXTURE), ('price', 10),
            ('customer', 'Synthetic-Customer'), ('contact', 'Synthetic'),
            ('serial_number', 'synthetic-serial'),
            ('capacity_litres', 1000), ('fuel_level', '50%'),
            ('level_label', 'Level-Label-In-Create'),
            ('notes', SECRET_TEXT), ('telemetry_payload', 'synthetic'),
            ('gauge_label', 'Gauge'), ('licence', 'synthetic-licence'),
            ('litres', 100),
        ):
            with self.subTest(extra_key=extra_key):
                kwargs = self.valid_kwargs()
                kwargs[extra_key] = extra_value
                with self.assertRaises(
                        fb.FuelBowserValidationError) as caught:
                    self.store.create_bowser(TENANT_A, **kwargs)
                self.assertEqual(str(caught.exception),
                                 'Unsupported fields are not accepted')
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(
            self.store.list_bowsers(TENANT_A, limit=500), before)
        self.assertEqual(
            self.store.list_history(TENANT_A, limit=500), before_events)

    def test_status_lifecycle_idempotency_aliases_and_history(self):
        first = self.create(bowser_label='Lifecycle-One')
        t1 = T0 + timedelta(hours=1)
        maintained = self.store.start_maintenance(
            TENANT_A, first['bowser_id'], actor=ACTOR_B, at=t1)
        self.assertEqual(maintained['status'], 'maintenance')
        self.assertTrue(maintained['is_in_maintenance'])
        self.assertFalse(maintained['is_in_service'])
        self.assertTrue(maintained['is_active'])
        self.assertEqual(maintained['revision'], 2)
        self.assertEqual(maintained['maintenance_at'], iso(t1))
        self.assertIsNone(maintained['retired_at'])
        self.assertEqual(maintained['updated_by'], ACTOR_B)
        self.assertEqual(maintained['updated_at'], iso(t1))
        self.assertEqual(maintained['status_changed_at'], iso(t1))
        self.assertEqual(maintained['created_at'], iso(T0))
        self.assertEqual(maintained['due_state'], 'due_soon')
        events = self.store.list_history(TENANT_A)
        self.assertEqual(len(events), 2)
        self.assertEqual(events[1], {
            'event_id': 2, 'tenant_id': TENANT_A,
            'bowser_id': first['bowser_id'], 'action': 'status_changed',
            'actor': ACTOR_B, 'at': iso(t1),
            'detail': {'from_status': 'in_service',
                       'to_status': 'maintenance', 'revision': 2},
        })

        t2 = T0 + timedelta(hours=2)
        noop = self.store.set_status(
            TENANT_A, first['bowser_id'], 'maintenance', actor=ACTOR,
            at=t2)
        self.assertEqual(noop['revision'], 2)
        self.assertEqual(noop['updated_by'], ACTOR_B)
        self.assertEqual(noop['updated_at'], iso(t1))
        self.assertEqual(noop['status_changed_at'], iso(t1))
        self.assertEqual(noop['maintenance_at'], iso(t1))
        self.assertEqual(len(self.store.list_history(TENANT_A)), 2)

        reinstated = self.store.end_maintenance(
            TENANT_A, first['bowser_id'], actor=ACTOR, at=t2)
        self.assertEqual(reinstated['status'], 'in_service')
        self.assertTrue(reinstated['is_in_service'])
        self.assertFalse(reinstated['is_in_maintenance'])
        self.assertEqual(reinstated['revision'], 3)
        self.assertEqual(reinstated['maintenance_at'], iso(t1))
        self.assertIsNone(reinstated['retired_at'])
        self.assertEqual(reinstated['updated_by'], ACTOR)
        self.assertEqual(reinstated['updated_at'], iso(t2))
        self.assertEqual(reinstated['status_changed_at'], iso(t2))

        t3 = T0 + timedelta(hours=3)
        retired = self.store.retire_bowser(
            TENANT_A, first['bowser_id'], actor=ACTOR_B, at=t3)
        self.assertEqual(retired['status'], 'retired')
        self.assertTrue(retired['is_retired'])
        self.assertFalse(retired['is_active'])
        self.assertEqual(retired['revision'], 4)
        self.assertEqual(retired['maintenance_at'], iso(t1))
        self.assertEqual(retired['retired_at'], iso(t3))
        self.assertFalse(retired['is_in_warning_window'])
        self.assertFalse(retired['is_due_today'])
        self.assertFalse(retired['is_due'])
        self.assertFalse(retired['is_overdue'])
        self.assertEqual(retired['due_state'], 'inactive')
        self.assertEqual(retired['days_until_due'], 14)
        self.assertEqual(len(self.store.list_history(TENANT_A)), 4)
        self.assertEqual(
            self.store.get_bowser(TENANT_A, first['bowser_id'], at=t3),
            retired)

        same_retired = self.store.update_status(
            TENANT_A, first['bowser_id'], 'retired', actor=ACTOR,
            at=T0 + timedelta(hours=4))
        self.assertEqual(same_retired['revision'], 4)
        self.assertEqual(same_retired['updated_by'], ACTOR_B)
        self.assertEqual(same_retired['updated_at'], iso(t3))
        self.assertEqual(same_retired['status_changed_at'], iso(t3))
        self.assertEqual(same_retired['retired_at'], iso(t3))
        self.assertEqual(len(self.store.list_history(TENANT_A)), 4)
        for target in ('in_service', 'maintenance'):
            with self.assertRaises(fb.FuelBowserStateError) as caught:
                self.store.set_status(
                    TENANT_A, first['bowser_id'], target,
                    at=T0 + timedelta(hours=5))
            self.assertEqual(str(caught.exception),
                             'Retired fuel bowser cannot change status')
            self.assertEqual(caught.exception.status, 409)
            self.assertEqual(caught.exception.code,
                             'fuel_bowser_state_error')
        for action in (
            lambda: self.store.start_maintenance(
                TENANT_A, first['bowser_id']),
            lambda: self.store.end_maintenance(
                TENANT_A, first['bowser_id']),
        ):
            with self.assertRaises(fb.FuelBowserStateError) as caught:
                action()
            self.assertEqual(str(caught.exception),
                             'Retired fuel bowser cannot change status')
        self.assertEqual(
            self.store.get_bowser(TENANT_A, first['bowser_id'], at=t3),
            retired)

        second = self.create(bowser_label='Lifecycle-Two')
        self.store.start_maintenance(
            TENANT_A, second['bowser_id'], actor=ACTOR_B, at=t1)
        second_retired = self.store.set_status(
            TENANT_A, second['bowser_id'], 'retired', actor=ACTOR, at=t2)
        self.assertEqual(second_retired['revision'], 3)
        self.assertEqual(second_retired['maintenance_at'], iso(t1))
        self.assertEqual(second_retired['retired_at'], iso(t2))
        self.assertEqual(second_retired['status'], 'retired')

        third = self.create(bowser_label='Lifecycle-Three')
        self.store.set_status(
            TENANT_A, third['bowser_id'], 'maintenance', at=t1)
        third_active = self.store.return_to_service(
            TENANT_A, third['bowser_id'], actor=ACTOR_B, at=t2)
        self.assertEqual(third_active['status'], 'in_service')
        self.assertEqual(third_active['maintenance_at'], iso(t1))
        self.assertIsNone(third_active['retired_at'])
        self.assertEqual(third_active['revision'], 3)
        self.assertEqual(
            self.store.get_bowser(
                TENANT_A, third['bowser_id'], at=t2),
            third_active)

        for bad_status in ('broken', SECRET_TEXT):
            with self.assertRaises(fb.FuelBowserValidationError) as caught:
                self.store.set_status(
                    TENANT_A, third['bowser_id'], bad_status)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        missing = fb.BOWSER_ID_PREFIX + 'f' * 24
        for action in (
            lambda: self.store.set_status(
                TENANT_A, missing, 'maintenance'),
            lambda: self.store.start_maintenance(TENANT_A, missing),
            lambda: self.store.end_maintenance(TENANT_A, missing),
            lambda: self.store.retire_bowser(TENANT_A, missing),
        ):
            with self.assertRaises(fb.FuelBowserNotFoundError) as caught:
                action()
            self.assertEqual(str(caught.exception),
                             'Fuel bowser not found')
            self.assertEqual(caught.exception.status, 404)
            self.assertEqual(caught.exception.code,
                             'fuel_bowser_not_found')
        self.assertIsNone(self.store.get_bowser(TENANT_A, missing))
        self.assertIsNone(self.store.get_record(TENANT_A, missing))

        history = self.store.list_history(TENANT_A)
        self.assertEqual([event['event_id'] for event in history],
                         list(range(1, 11)))
        self.assertEqual(
            len(self.store.list_history(TENANT_A, action='created')), 3)
        self.assertEqual(
            len(self.store.list_history(
                TENANT_A, action='status_changed')), 7)
        self.assertEqual(
            self.store.list_history(TENANT_A, action='level_recorded'), [])
        self.assertEqual(
            len(self.store.list_history(
                TENANT_A, bowser_id=first['bowser_id'])), 4)
        self.assertEqual(
            [event['event_id'] for event in self.store.list_history(
                TENANT_A, limit=2, offset=1)], [2, 3])
        self.assertEqual(self.store.list_history(
            TENANT_A, limit=2, offset=10), [])
        self.assertEqual(self.store.list_audit(TENANT_A), history)
        self.assertEqual(self.store.list_events(TENANT_A), history)
        self.assertEqual(self.store.bowser_history(TENANT_A), history)
        self.assertEqual(self.store.fuel_bowser_history(TENANT_A), history)

    def test_level_label_history_labels_only_and_validation(self):
        b1 = self.create(bowser_label='Level-Bowser-One')
        b2 = self.create(bowser_label='Level-Bowser-Two')
        self.store.start_maintenance(
            TENANT_A, b2['bowser_id'], actor=ACTOR_B,
            at=T0 + timedelta(minutes=30))
        t1 = T0 + timedelta(hours=1)
        lvl1 = self.store.record_level_label(
            TENANT_A, b1['bowser_id'], '  Level-Full-Label  ',
            actor=ACTOR, at=t1)
        self.assertEqual(set(lvl1), LEVEL_KEYS)
        self.assertEqual(lvl1, {
            'event_id': 4,
            'tenant_id': TENANT_A,
            'bowser_id': b1['bowser_id'],
            'level_label': 'Level-Full-Label',
            'recorded_at': iso(t1),
            'recorded_by': ACTOR,
            'level_source': 'caller_supplied_label',
            'live_telemetry_connected': False,
            'level_labels_only': True,
            'external_calls': 0,
        })
        t2 = T0 + timedelta(hours=2)
        lvl2 = self.store.record_level_label(
            TENANT_A, b1['bowser_id'], 'Level-Half-Label',
            actor=ACTOR_B, at=t2)
        self.assertEqual(lvl2, {
            'event_id': 5,
            'tenant_id': TENANT_A,
            'bowser_id': b1['bowser_id'],
            'level_label': 'Level-Half-Label',
            'recorded_at': iso(t2),
            'recorded_by': ACTOR_B,
            'level_source': 'caller_supplied_label',
            'live_telemetry_connected': False,
            'level_labels_only': True,
            'external_calls': 0,
        })
        t3 = T0 + timedelta(hours=2, minutes=30)
        lvl3 = self.store.record_level_label(
            TENANT_A, b2['bowser_id'], 'Level-Low-Label',
            actor=ACTOR, at=t3)
        self.assertEqual(lvl3, {
            'event_id': 6,
            'tenant_id': TENANT_A,
            'bowser_id': b2['bowser_id'],
            'level_label': 'Level-Low-Label',
            'recorded_at': iso(t3),
            'recorded_by': ACTOR,
            'level_source': 'caller_supplied_label',
            'live_telemetry_connected': False,
            'level_labels_only': True,
            'external_calls': 0,
        })

        self.assertEqual(
            self.store.get_bowser(TENANT_A, b1['bowser_id']), b1)
        after_b2 = self.store.get_bowser(TENANT_A, b2['bowser_id'])
        self.assertEqual(after_b2['status'], 'maintenance')
        self.assertEqual(after_b2['revision'], 2)
        self.assertEqual(after_b2['maintenance_at'],
                         iso(T0 + timedelta(minutes=30)))
        self.assertEqual(after_b2['updated_at'],
                         iso(T0 + timedelta(minutes=30)))
        self.assertEqual(after_b2['status_changed_at'],
                         iso(T0 + timedelta(minutes=30)))

        self.assertEqual(self.store.list_level_history(TENANT_A),
                         [lvl1, lvl2, lvl3])
        self.assertEqual(
            self.store.list_level_history(TENANT_A, b1['bowser_id']),
            [lvl1, lvl2])
        self.assertEqual(
            self.store.list_level_history(TENANT_A, b2['bowser_id']),
            [lvl3])
        self.assertEqual(
            self.store.list_level_history(
                TENANT_A, b1['bowser_id'], limit=1, offset=1), [lvl2])
        self.assertEqual(
            self.store.list_level_history(
                TENANT_A, b1['bowser_id'], limit=1, offset=2), [])
        self.assertEqual(
            self.store.list_level_history(
                TENANT_A, limit=1, offset=2), [lvl3])
        level_events = self.store.list_history(
            TENANT_A, action='level_recorded')
        self.assertEqual(len(level_events), 3)
        for event in level_events:
            self.assertEqual(set(event['detail']), {
                'level_label', 'level_source',
                'live_telemetry_connected', 'level_labels_only',
                'external_calls',
            })
            self.assertEqual(event['detail']['level_source'],
                             'caller_supplied_label')
            self.assertFalse(
                event['detail']['live_telemetry_connected'])
            self.assertTrue(event['detail']['level_labels_only'])
            self.assertEqual(event['detail']['external_calls'], 0)
        self.assertEqual(
            [event['detail']['level_label'] for event in level_events],
            ['Level-Full-Label', 'Level-Half-Label', 'Level-Low-Label'])

        other = self.store.create_bowser(
            TENANT_B, bowser_label='Other-Bowser', site_label='Site-B',
            capacity_label='Capacity-B', inspection_due_date='2027-01-05',
            actor=ACTOR)
        other_level = self.store.record_level_label(
            TENANT_B, other['bowser_id'], 'Other-Level',
            actor=ACTOR_B, at=t3)
        self.assertEqual(self.store.list_level_history(TENANT_A),
                         [lvl1, lvl2, lvl3])
        self.assertEqual(self.store.list_level_history(TENANT_B),
                         [other_level])
        self.assertEqual(
            self.store.list_level_history(
                TENANT_A, other['bowser_id']), [])
        with self.assertRaises(fb.FuelBowserNotFoundError) as caught:
            self.store.record_level_label(
                TENANT_B, b1['bowser_id'], 'Cross-Tenant-Level')
        self.assertEqual(str(caught.exception), 'Fuel bowser not found')
        self.assertEqual(caught.exception.status, 404)

        t4 = T0 + timedelta(hours=3)
        self.store.retire_bowser(
            TENANT_A, b1['bowser_id'], actor=ACTOR_B, at=t4)
        with self.assertRaises(fb.FuelBowserStateError) as caught:
            self.store.record_level_label(
                TENANT_A, b1['bowser_id'], 'After-Retire', at=t4)
        self.assertEqual(
            str(caught.exception),
            'Retired fuel bowser cannot record level labels')
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(caught.exception.code, 'fuel_bowser_state_error')
        missing = fb.BOWSER_ID_PREFIX + 'f' * 24
        with self.assertRaises(fb.FuelBowserNotFoundError) as caught:
            self.store.record_level_label(
                TENANT_A, missing, 'Missing-Level')
        self.assertEqual(str(caught.exception), 'Fuel bowser not found')

        snapshot = self.store.list_level_history(TENANT_A)
        self.assertEqual(snapshot, [lvl1, lvl2, lvl3])
        for bad_label in (
            '', '   ', None, 123, 'bad\nlabel', 'l' * 161,
            SECRET_TEXT, EMAIL_FIXTURE, PHONE_FIXTURE, URL_FIXTURE,
        ):
            with self.subTest(bad_label=bad_label):
                with self.assertRaises(
                        fb.FuelBowserValidationError) as caught:
                    self.store.record_level_label(
                        TENANT_A, b2['bowser_id'], bad_label)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for extra_key, extra_value in (
            ('litres', 100), ('percent', 50), ('numeric_level', 0.5),
            ('gauge', 'reading'), ('sensor_id', 'sensor-1'),
            ('telemetry', 'payload'), ('notes', SECRET_TEXT),
            ('recorded_by', 'someone'), ('fuel_amount', 10),
        ):
            with self.subTest(extra_key=extra_key):
                with self.assertRaises(
                        fb.FuelBowserValidationError) as caught:
                    self.store.record_level_label(
                        TENANT_A, b2['bowser_id'], 'Level-But-Extra',
                        **{extra_key: extra_value})
                self.assertEqual(str(caught.exception),
                                 'Unsupported fields are not accepted')
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(self.store.list_level_history(TENANT_A), snapshot)
        self.assertEqual(
            self.store.list_history(TENANT_A, action='level_recorded'),
            level_events)
        invalid_history_calls = [
            lambda: self.store.list_level_history(''),
            lambda: self.store.list_level_history(SECRET_TEXT),
            lambda: self.store.list_level_history(TENANT_A, 'bad'),
            lambda: self.store.list_level_history(
                TENANT_A, b1['bowser_id'], limit=0),
            lambda: self.store.list_level_history(
                TENANT_A, b1['bowser_id'], limit=501),
            lambda: self.store.list_level_history(
                TENANT_A, b1['bowser_id'], limit=True),
            lambda: self.store.list_level_history(
                TENANT_A, b1['bowser_id'], limit='1'),
            lambda: self.store.list_level_history(
                TENANT_A, b1['bowser_id'], offset=-1),
            lambda: self.store.list_level_history(
                TENANT_A, b1['bowser_id'], offset=100001),
            lambda: self.store.list_level_history(
                TENANT_A, b1['bowser_id'], offset=True),
            lambda: self.store.list_level_history(
                TENANT_A, b1['bowser_id'], offset='0'),
        ]
        for action in invalid_history_calls:
            with self.assertRaises(
                    fb.FuelBowserValidationError) as caught:
                action()
            self.assertNotIn(SECRET_MARKER, str(caught.exception))

    def test_list_filters_due_overdue_queries_pagination_and_validation(self):
        v1 = self.create(
            bowser_label='List-V1', site_label='Site-A',
            capacity_label='Capacity-A', inspection_due_date='2027-01-05',
            at=T0)
        v2 = self.create(
            bowser_label='List-V2', site_label='Site-A',
            capacity_label='Capacity-B', inspection_due_date=TODAY,
            at=T0 + timedelta(minutes=1))
        v3 = self.create(
            bowser_label='List-V3', site_label='Site-B',
            capacity_label='Capacity-A', inspection_due_date='2026-12-21',
            at=T0 + timedelta(minutes=2))
        v4 = self.create(
            bowser_label='List-V4', site_label='Site-B',
            capacity_label='Capacity-B', inspection_due_date='2026-12-20',
            at=T0 + timedelta(minutes=3))
        self.store.retire_bowser(
            TENANT_A, v4['bowser_id'], actor=ACTOR_B,
            at=T0 + timedelta(minutes=4))
        v5 = self.create(
            bowser_label='List-V5', site_label='Site-A',
            capacity_label='Capacity-C', inspection_due_date='2027-01-21',
            at=T0 + timedelta(minutes=4))
        self.store.start_maintenance(
            TENANT_A, v5['bowser_id'], actor=ACTOR_B,
            at=T0 + timedelta(minutes=5))
        v6 = self.create(
            bowser_label='List-V6', site_label='Site-C',
            capacity_label='Capacity-C', inspection_due_date='2027-01-22',
            at=T0 + timedelta(minutes=5))
        v7 = self.create(
            bowser_label='List-V7', site_label='Site-A',
            capacity_label='Capacity-B', inspection_due_date='2026-12-19',
            at=T0 + timedelta(minutes=6))
        self.store.retire_bowser(
            TENANT_A, v7['bowser_id'], actor=ACTOR_B,
            at=T0 + timedelta(minutes=7))

        def ids(result):
            return [item['bowser_id'] for item in result['items']]

        all_bowsers = self.store.list_bowsers(TENANT_A)
        self.assertEqual(ids(all_bowsers), [
            v7['bowser_id'], v6['bowser_id'], v5['bowser_id'],
            v4['bowser_id'], v3['bowser_id'], v2['bowser_id'],
            v1['bowser_id'],
        ])
        self.assertEqual(all_bowsers['count'], 7)
        self.assertEqual(all_bowsers['evaluated_at'], iso(T0))
        self.assertEqual(all_bowsers['evaluated_date'], '2026-12-22')
        self.assertEqual(
            ids(self.store.list_bowsers(TENANT_A, status='in_service')),
            [v6['bowser_id'], v3['bowser_id'], v2['bowser_id'],
             v1['bowser_id']])
        self.assertEqual(
            ids(self.store.list_bowsers(TENANT_A, status='maintenance')),
            [v5['bowser_id']])
        self.assertEqual(
            ids(self.store.list_bowsers(TENANT_A, status='retired')),
            [v7['bowser_id'], v4['bowser_id']])
        self.assertEqual(
            ids(self.store.list_bowsers(
                TENANT_A, capacity_label='  capacity-a  ',
                status='in_service')),
            [v3['bowser_id'], v1['bowser_id']])
        self.assertEqual(
            ids(self.store.list_bowsers(TENANT_A, site_label='site-a')),
            [v7['bowser_id'], v5['bowser_id'], v2['bowser_id'],
             v1['bowser_id']])
        self.assertEqual(
            ids(self.store.list_bowsers(
                TENANT_A, site_label='Site-B', capacity_label='Capacity-B')),
            [v4['bowser_id']])
        self.assertEqual(
            ids(self.store.list_bowsers(
                TENANT_A, site_label='Site-A', capacity_label='Capacity-B')),
            [v7['bowser_id'], v2['bowser_id']])
        self.assertEqual(
            ids(self.store.list_bowsers(TENANT_A, due=True)),
            [v5['bowser_id'], v3['bowser_id'], v2['bowser_id'],
             v1['bowser_id']])
        self.assertEqual(
            ids(self.store.list_bowsers(TENANT_A, due=False)),
            [v7['bowser_id'], v6['bowser_id'], v4['bowser_id']])
        self.assertEqual(
            ids(self.store.list_bowsers(TENANT_A, overdue=True)),
            [v3['bowser_id']])
        self.assertEqual(
            ids(self.store.list_bowsers(TENANT_A, overdue=False)),
            [v7['bowser_id'], v6['bowser_id'], v5['bowser_id'],
             v4['bowser_id'], v2['bowser_id'], v1['bowser_id']])
        self.assertEqual(
            ids(self.store.list_bowsers(
                TENANT_A, due=True, overdue=False)),
            [v5['bowser_id'], v2['bowser_id'], v1['bowser_id']])
        self.assertEqual(
            ids(self.store.list_bowsers(TENANT_A, limit=2)),
            [v7['bowser_id'], v6['bowser_id']])
        self.assertEqual(
            ids(self.store.list_bowsers(TENANT_A, limit=2, offset=2)),
            [v5['bowser_id'], v4['bowser_id']])
        self.assertEqual(
            ids(self.store.list_bowsers(TENANT_A, limit=2, offset=6)),
            [v1['bowser_id']])
        self.assertEqual(
            self.store.list_bowsers(TENANT_A, limit=2, offset=7),
            {'items': [], 'count': 0, 'evaluated_at': iso(T0),
             'evaluated_date': '2026-12-22'})
        self.assertEqual(
            self.store.get_bowser(
                TENANT_A, v5['bowser_id'],
                at=T0 + timedelta(minutes=5)),
            {
                **v5, 'status': 'maintenance', 'is_in_service': False,
                'is_in_maintenance': True, 'updated_by': ACTOR_B,
                'updated_at': iso(T0 + timedelta(minutes=5)),
                'status_changed_at': iso(T0 + timedelta(minutes=5)),
                'maintenance_at': iso(T0 + timedelta(minutes=5)),
                'revision': 2,
                'evaluated_at': iso(T0 + timedelta(minutes=5)),
            })

        due = self.store.due_bowsers(TENANT_A)
        self.assertEqual(ids(due), [
            v3['bowser_id'], v2['bowser_id'], v1['bowser_id'],
            v5['bowser_id'],
        ])
        self.assertEqual(due['count'], 4)
        self.assertEqual(
            ids(self.store.due_bowsers(
                TENANT_A, include_overdue=False)),
            [v2['bowser_id'], v1['bowser_id'], v5['bowser_id']])
        self.assertEqual(
            ids(self.store.due_bowsers(
                TENANT_A, site_label='Site-A', include_overdue=False)),
            [v2['bowser_id'], v1['bowser_id'], v5['bowser_id']])
        self.assertEqual(
            ids(self.store.due_bowsers(
                TENANT_A, capacity_label='Capacity-A')),
            [v3['bowser_id'], v1['bowser_id']])
        self.assertEqual(
            ids(self.store.due_bowsers(
                TENANT_A, capacity_label='Capacity-C')),
            [v5['bowser_id']])
        self.assertEqual(
            ids(self.store.due_bowsers(TENANT_A, status='maintenance')),
            [v5['bowser_id']])
        self.assertEqual(
            ids(self.store.due_bowsers(
                TENANT_A, limit=2, offset=1)),
            [v2['bowser_id'], v1['bowser_id']])
        overdue = self.store.overdue_bowsers(TENANT_A)
        self.assertEqual(ids(overdue), [v3['bowser_id']])
        self.assertEqual(
            ids(self.store.overdue_bowsers(TENANT_A, site_label='Site-B')),
            [v3['bowser_id']])
        self.assertEqual(
            self.store.overdue_bowsers(TENANT_A, limit=1, offset=1),
            {'items': [], 'count': 0, 'evaluated_at': iso(T0),
             'evaluated_date': '2026-12-22'})
        self.assertEqual(self.store.list_due_bowsers(TENANT_A), due)
        self.assertEqual(self.store.inspection_due(TENANT_A), due)
        self.assertEqual(
            self.store.list_overdue_bowsers(TENANT_A), overdue)

        for kwargs in (
            {'status': 'broken'}, {'status': SECRET_TEXT},
            {'due': 'yes'}, {'due': 1}, {'overdue': 'no'}, {'overdue': 0},
            {'bowser_label': ''}, {'bowser_label': SECRET_TEXT},
            {'site_label': '   '}, {'site_label': EMAIL_FIXTURE},
            {'capacity_label': ''}, {'capacity_label': SECRET_TEXT},
            {'capacity_label': PHONE_FIXTURE},
            {'limit': 0}, {'limit': 501}, {'limit': True},
            {'limit': '2'}, {'offset': -1}, {'offset': 100001},
            {'offset': True}, {'offset': '0'},
        ):
            with self.subTest(api='list', kwargs=kwargs):
                with self.assertRaises(
                        fb.FuelBowserValidationError) as caught:
                    self.store.list_bowsers(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for kwargs in (
            {'include_overdue': 'yes'}, {'include_overdue': 1},
            {'status': 'broken'}, {'status': SECRET_TEXT},
            {'bowser_label': SECRET_TEXT},
            {'site_label': PHONE_FIXTURE},
            {'capacity_label': SECRET_TEXT},
            {'limit': 0}, {'limit': 501}, {'limit': True},
            {'offset': -1}, {'offset': 100001},
        ):
            with self.subTest(api='due', kwargs=kwargs):
                with self.assertRaises(
                        fb.FuelBowserValidationError) as caught:
                    self.store.due_bowsers(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for kwargs in (
            {'status': 'broken'}, {'status': SECRET_TEXT},
            {'bowser_label': SECRET_TEXT},
            {'site_label': EMAIL_FIXTURE},
            {'capacity_label': SECRET_TEXT},
            {'limit': 0}, {'offset': -1},
        ):
            with self.subTest(api='overdue', kwargs=kwargs):
                with self.assertRaises(
                        fb.FuelBowserValidationError) as caught:
                    self.store.overdue_bowsers(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))

    def test_rollups_site_capacity_status_due_and_validation(self):
        r1 = self.create(
            bowser_label='Roll-A1', site_label='Site-A',
            capacity_label='Capacity-A', inspection_due_date='2027-01-05',
            at=T0)
        r2 = self.create(
            bowser_label='Roll-A2', site_label='Site-A',
            capacity_label='Capacity-B', inspection_due_date=TODAY,
            at=T0 + timedelta(minutes=1))
        r3 = self.create(
            bowser_label='Roll-B1', site_label='Site-B',
            capacity_label='Capacity-A', inspection_due_date='2026-12-21',
            at=T0 + timedelta(minutes=2))
        r4 = self.create(
            bowser_label='Roll-B2', site_label='Site-B',
            capacity_label='Capacity-B', inspection_due_date='2026-12-20',
            at=T0 + timedelta(minutes=3))
        self.store.retire_bowser(
            TENANT_A, r4['bowser_id'], actor=ACTOR_B,
            at=T0 + timedelta(minutes=4))
        r5 = self.create(
            bowser_label='Roll-A3', site_label='Site-A',
            capacity_label='Capacity-C', inspection_due_date='2027-01-21',
            at=T0 + timedelta(minutes=5))
        self.store.start_maintenance(
            TENANT_A, r5['bowser_id'], actor=ACTOR_B,
            at=T0 + timedelta(minutes=6))
        r6 = self.create(
            bowser_label='Roll-C1', site_label='Site-C',
            capacity_label='Capacity-C', inspection_due_date='2027-01-22',
            at=T0 + timedelta(minutes=7))

        site = self.store.rollup_bowsers(TENANT_A, group_by='site')
        self.assertEqual(site, {
            'tenant_id': TENANT_A,
            'evaluated_at': iso(T0),
            'evaluated_date': '2026-12-22',
            'group_by': 'site',
            'groups': [
                {'group_key': 'site-a', 'label': 'Site-A',
                 'bowser_count': 3, 'in_service_count': 2,
                 'maintenance_count': 1, 'retired_count': 0,
                 'in_warning_window_count': 3, 'due_count': 3,
                 'overdue_count': 0},
                {'group_key': 'site-b', 'label': 'Site-B',
                 'bowser_count': 2, 'in_service_count': 1,
                 'maintenance_count': 0, 'retired_count': 1,
                 'in_warning_window_count': 0, 'due_count': 1,
                 'overdue_count': 1},
                {'group_key': 'site-c', 'label': 'Site-C',
                 'bowser_count': 1, 'in_service_count': 1,
                 'maintenance_count': 0, 'retired_count': 0,
                 'in_warning_window_count': 0, 'due_count': 0,
                 'overdue_count': 0},
            ],
            'group_count': 3,
            'total_bowsers': 6,
            'in_service_count': 4,
            'maintenance_count': 1,
            'retired_count': 1,
            'in_warning_window_count': 3,
            'due_count': 4,
            'overdue_count': 1,
        })
        self.assertEqual(self.store.site_rollup(TENANT_A), site)
        self.assertEqual(
            self.store.rollup_bowsers(TENANT_A, group_by='site'), site)

        capacity_result = self.store.capacity_rollup(TENANT_A)
        self.assertEqual(
            [(g['group_key'], g['label'], g['bowser_count'],
              g['in_service_count'], g['maintenance_count'],
              g['retired_count'], g['in_warning_window_count'],
              g['due_count'], g['overdue_count'])
             for g in capacity_result['groups']],
            [('capacity-a', 'Capacity-A', 2, 2, 0, 0, 1, 2, 1),
             ('capacity-b', 'Capacity-B', 2, 1, 0, 1, 1, 1, 0),
             ('capacity-c', 'Capacity-C', 2, 1, 1, 0, 1, 1, 0)])
        self.assertEqual(capacity_result['total_bowsers'], 6)
        self.assertEqual(capacity_result['group_count'], 3)
        self.assertEqual(capacity_result['in_service_count'], 4)
        self.assertEqual(capacity_result['maintenance_count'], 1)
        self.assertEqual(capacity_result['retired_count'], 1)
        self.assertEqual(
            capacity_result['in_warning_window_count'], 3)
        self.assertEqual(capacity_result['due_count'], 4)
        self.assertEqual(capacity_result['overdue_count'], 1)
        self.assertEqual(
            self.store.rollup_bowsers(TENANT_A, group_by='capacity'),
            capacity_result)

        status_result = self.store.status_rollup(TENANT_A)
        self.assertEqual(
            [(g['group_key'], g['label'], g['bowser_count'],
              g['in_service_count'], g['maintenance_count'],
              g['retired_count'], g['in_warning_window_count'],
              g['due_count'], g['overdue_count'])
             for g in status_result['groups']],
            [('in_service', 'in_service', 4, 4, 0, 0, 2, 3, 1),
             ('maintenance', 'maintenance', 1, 0, 1, 0, 1, 1, 0),
             ('retired', 'retired', 1, 0, 0, 1, 0, 0, 0)])
        self.assertEqual(status_result['group_count'], 3)
        self.assertEqual(status_result['total_bowsers'], 6)
        self.assertEqual(status_result['in_warning_window_count'], 3)
        self.assertEqual(status_result['due_count'], 4)
        self.assertEqual(status_result['overdue_count'], 1)
        self.assertEqual(
            self.store.rollup_bowsers(TENANT_A, group_by='status'),
            status_result)

        filtered_site = self.store.site_rollup(
            TENANT_A, site_label='Site-A')
        self.assertEqual(filtered_site['groups'], site['groups'][:1])
        self.assertEqual(filtered_site['total_bowsers'], 3)
        self.assertEqual(filtered_site['in_service_count'], 2)
        self.assertEqual(filtered_site['maintenance_count'], 1)
        self.assertEqual(filtered_site['retired_count'], 0)
        self.assertEqual(filtered_site['in_warning_window_count'], 3)
        self.assertEqual(filtered_site['due_count'], 3)
        self.assertEqual(filtered_site['overdue_count'], 0)
        self.assertEqual(filtered_site['group_count'], 1)
        filtered_capacity = self.store.capacity_rollup(
            TENANT_A, status='in_service', due=True)
        self.assertEqual(
            [(g['group_key'], g['bowser_count'],
              g['in_service_count'], g['maintenance_count'],
              g['retired_count'], g['in_warning_window_count'],
              g['due_count'], g['overdue_count'])
             for g in filtered_capacity['groups']],
            [('capacity-a', 2, 2, 0, 0, 1, 2, 1),
             ('capacity-b', 1, 1, 0, 0, 1, 1, 0)])
        self.assertEqual(filtered_capacity['total_bowsers'], 3)
        self.assertEqual(filtered_capacity['in_service_count'], 3)
        self.assertEqual(filtered_capacity['maintenance_count'], 0)
        self.assertEqual(filtered_capacity['retired_count'], 0)
        self.assertEqual(
            filtered_capacity['in_warning_window_count'], 2)
        self.assertEqual(filtered_capacity['due_count'], 3)
        self.assertEqual(filtered_capacity['overdue_count'], 1)
        self.assertEqual(filtered_capacity['group_count'], 2)

        not_due = self.store.rollup_bowsers(TENANT_A, due=False)
        self.assertEqual(
            [(g['group_key'], g['bowser_count'],
              g['in_service_count'], g['maintenance_count'],
              g['retired_count'], g['in_warning_window_count'],
              g['due_count'], g['overdue_count'])
             for g in not_due['groups']],
            [('site-b', 1, 0, 0, 1, 0, 0, 0),
             ('site-c', 1, 1, 0, 0, 0, 0, 0)])
        self.assertEqual(not_due['total_bowsers'], 2)
        self.assertEqual(not_due['in_service_count'], 1)
        self.assertEqual(not_due['maintenance_count'], 0)
        self.assertEqual(not_due['retired_count'], 1)
        self.assertEqual(not_due['in_warning_window_count'], 0)
        self.assertEqual(not_due['due_count'], 0)
        self.assertEqual(not_due['overdue_count'], 0)
        self.assertEqual(not_due['group_count'], 2)
        overdue_rollup = self.store.rollup_bowsers(
            TENANT_A, group_by='site', overdue=True)
        self.assertEqual(
            [(g['group_key'], g['bowser_count'],
              g['in_service_count'], g['maintenance_count'],
              g['retired_count'], g['in_warning_window_count'],
              g['due_count'], g['overdue_count'])
             for g in overdue_rollup['groups']],
            [('site-b', 1, 1, 0, 0, 0, 1, 1)])
        self.assertEqual(overdue_rollup['total_bowsers'], 1)
        self.assertEqual(overdue_rollup['in_service_count'], 1)
        self.assertEqual(overdue_rollup['maintenance_count'], 0)
        self.assertEqual(overdue_rollup['retired_count'], 0)
        self.assertEqual(
            overdue_rollup['in_warning_window_count'], 0)
        self.assertEqual(overdue_rollup['due_count'], 1)
        self.assertEqual(overdue_rollup['overdue_count'], 1)
        self.assertEqual(overdue_rollup['group_count'], 1)
        empty = self.store.rollup_bowsers(TENANT_A, site_label='Site-Z')
        self.assertEqual(empty, {
            'tenant_id': TENANT_A,
            'evaluated_at': iso(T0),
            'evaluated_date': '2026-12-22',
            'group_by': 'site',
            'groups': [],
            'group_count': 0,
            'total_bowsers': 0,
            'in_service_count': 0,
            'maintenance_count': 0,
            'retired_count': 0,
            'in_warning_window_count': 0,
            'due_count': 0,
            'overdue_count': 0,
        })
        for kwargs in (
            {'group_by': 'type'}, {'group_by': 'supplier'},
            {'group_by': None}, {'group_by': SECRET_TEXT},
            {'status': 'broken'}, {'status': SECRET_TEXT},
            {'due': 'yes'}, {'due': 1}, {'overdue': 'no'},
            {'overdue': 0},
            {'bowser_label': SECRET_TEXT},
            {'capacity_label': SECRET_TEXT},
            {'site_label': PHONE_FIXTURE}, {'site_label': ''},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(
                        fb.FuelBowserValidationError) as caught:
                    self.store.rollup_bowsers(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))

        with fb.PilotFuelBowserRegistry(
                ':memory:', now=lambda: T0,
                id_generator=next_id_generator()) as normalize:
            first_norm = normalize.create_bowser(
                TENANT_A, bowser_label='Norm-1', site_label='  Site-Q  ',
                capacity_label='  Capacity-Q  ',
                inspection_due_date='2027-01-05', at=T0)
            normalize.create_bowser(
                TENANT_A, bowser_label='Norm-2', site_label='site-q',
                capacity_label='CAPACITY-Q',
                inspection_due_date='2027-01-05',
                at=T0 + timedelta(minutes=1))
            norm_rollup = normalize.site_rollup(TENANT_A)
            self.assertEqual(len(norm_rollup['groups']), 1)
            group = norm_rollup['groups'][0]
            self.assertEqual(group['group_key'], 'site-q')
            self.assertEqual(group['label'], 'Site-Q')
            self.assertEqual(group['bowser_count'], 2)
            self.assertEqual(first_norm['site_label'], 'Site-Q')

    def test_strict_tenant_isolation_same_ids_labels_status_and_events(self):
        shared_id = fb.BOWSER_ID_PREFIX + 'a' * 24
        b_only_id = fb.BOWSER_ID_PREFIX + 'b' * 24
        shared_kwargs = dict(
            bowser_label='Shared-Bowser', site_label='Shared-Site',
            capacity_label='Shared-Capacity',
            inspection_due_date='2027-01-05', warning_window_days=30,
            at=T0)
        a = self.store.create_bowser(
            TENANT_A, actor=ACTOR, bowser_id=shared_id, **shared_kwargs)
        b = self.store.create_bowser(
            TENANT_B, actor=ACTOR_B, bowser_id=shared_id, **shared_kwargs)
        b_only = self.store.create_bowser(
            TENANT_B, bowser_label='B-Only', site_label='B-Site',
            capacity_label='B-Capacity', inspection_due_date=TODAY,
            warning_window_days=0, actor=ACTOR_B, at=T0,
            bowser_id=b_only_id)
        self.assertEqual(a['tenant_id'], TENANT_A)
        self.assertEqual(b['tenant_id'], TENANT_B)
        self.assertEqual(a['bowser_id'], b['bowser_id'])
        self.assertEqual(a['status'], 'in_service')
        self.assertEqual(b['status'], 'in_service')
        self.assertEqual(self.store.get_bowser(TENANT_A, shared_id), a)
        self.assertEqual(self.store.get_bowser(TENANT_B, shared_id), b)
        self.assertEqual(
            self.store.get_bowser(TENANT_B, b_only_id), b_only)
        self.assertIsNone(self.store.get_bowser(TENANT_A, b_only_id))
        self.assertIsNone(self.store.get_bowser(
            TENANT_A, fb.BOWSER_ID_PREFIX + 'f' * 24))
        t1 = T0 + timedelta(hours=1)
        t2 = T0 + timedelta(hours=2)
        a_m = self.store.start_maintenance(
            TENANT_A, shared_id, actor=ACTOR_B, at=t1)
        b_r = self.store.retire_bowser(
            TENANT_B, shared_id, actor=ACTOR, at=t2)
        self.assertEqual(a_m['status'], 'maintenance')
        self.assertEqual(b_r['status'], 'retired')
        self.assertEqual(
            self.store.get_bowser(TENANT_A, shared_id, at=t1), a_m)
        self.assertEqual(
            self.store.get_bowser(TENANT_B, shared_id, at=t2), b_r)
        self.assertEqual(
            [item['bowser_id'] for item in self.store.list_bowsers(
                TENANT_A)['items']], [shared_id])
        self.assertEqual(
            [item['bowser_id'] for item in self.store.list_bowsers(
                TENANT_B)['items']], [shared_id, b_only_id])
        self.assertEqual(
            [item['bowser_id'] for item in self.store.due_bowsers(
                TENANT_A)['items']], [shared_id])
        self.assertEqual(
            [item['bowser_id'] for item in self.store.due_bowsers(
                TENANT_B)['items']], [b_only_id])
        self.assertEqual(
            self.store.overdue_bowsers(TENANT_A)['items'], [])
        self.assertEqual(
            self.store.overdue_bowsers(TENANT_B)['items'], [])
        self.assertEqual(
            self.store.list_bowsers(TENANT_A, site_label='B-Site'), {
                'items': [], 'count': 0, 'evaluated_at': iso(T0),
                'evaluated_date': '2026-12-22'})
        summary_a = self.store.site_rollup(TENANT_A)
        self.assertEqual(summary_a['total_bowsers'], 1)
        self.assertEqual(summary_a['in_service_count'], 0)
        self.assertEqual(summary_a['maintenance_count'], 1)
        self.assertEqual(summary_a['retired_count'], 0)
        self.assertEqual(summary_a['in_warning_window_count'], 1)
        self.assertEqual(summary_a['due_count'], 1)
        self.assertEqual(summary_a['overdue_count'], 0)
        summary_b = self.store.site_rollup(TENANT_B)
        self.assertEqual(summary_b['total_bowsers'], 2)
        self.assertEqual(summary_b['in_service_count'], 1)
        self.assertEqual(summary_b['maintenance_count'], 0)
        self.assertEqual(summary_b['retired_count'], 1)
        self.assertEqual(summary_b['in_warning_window_count'], 1)
        self.assertEqual(summary_b['due_count'], 1)
        self.assertEqual(summary_b['overdue_count'], 0)
        events_a = self.store.list_history(TENANT_A)
        events_b = self.store.list_history(TENANT_B)
        self.assertEqual(len(events_a), 2)
        self.assertEqual(len(events_b), 3)
        self.assertEqual([event['tenant_id'] for event in events_a],
                         [TENANT_A, TENANT_A])
        self.assertEqual([event['tenant_id'] for event in events_b],
                         [TENANT_B, TENANT_B, TENANT_B])
        self.assertEqual(events_a[1]['detail'], {
            'from_status': 'in_service', 'to_status': 'maintenance',
            'revision': 2})
        self.assertEqual(events_b[2]['detail'], {
            'from_status': 'in_service', 'to_status': 'retired',
            'revision': 2})
        self.assertEqual(
            self.store.list_history(TENANT_A, bowser_id=shared_id),
            events_a)
        self.assertEqual(
            self.store.list_history(TENANT_B, bowser_id=shared_id),
            [events_b[0], events_b[2]])
        self.assertEqual(
            self.store.list_history(TENANT_A, bowser_id=b_only_id), [])
        with self.assertRaises(fb.FuelBowserConflictError) as caught:
            self.store.create_bowser(
                TENANT_A, bowser_label='Shared-Bowser',
                site_label='Shared-Site', capacity_label='Shared-Capacity',
                inspection_due_date='2027-01-05', warning_window_days=30,
                at=T0, bowser_id=shared_id)
        self.assertEqual(str(caught.exception), 'Fuel bowser already exists')
        self.assertEqual(
            self.store.get_bowser(TENANT_A, shared_id, at=t1), a_m)
        self.assertEqual(
            self.store.get_bowser(TENANT_B, shared_id, at=t2), b_r)

        t3 = T0 + timedelta(hours=3)
        a_level = self.store.record_level_label(
            TENANT_A, shared_id, 'Tenant-A-Level',
            actor=ACTOR, at=t3)
        b_level = self.store.record_level_label(
            TENANT_B, b_only_id, 'Tenant-B-Level',
            actor=ACTOR_B, at=t3)
        self.assertEqual(self.store.list_level_history(TENANT_A),
                         [a_level])
        self.assertEqual(self.store.list_level_history(TENANT_B),
                         [b_level])
        self.assertEqual(
            self.store.list_level_history(TENANT_A, shared_id),
            [a_level])
        self.assertEqual(
            self.store.list_level_history(TENANT_A, b_only_id), [])
        self.assertEqual(
            self.store.list_level_history(TENANT_B, shared_id), [])
        self.assertEqual(
            self.store.list_level_history(TENANT_B, b_only_id),
            [b_level])
        self.assertEqual(len(self.store.list_history(TENANT_A)), 3)
        self.assertEqual(len(self.store.list_history(TENANT_B)), 4)
        self.assertEqual(
            self.store.list_history(TENANT_A, bowser_id=b_only_id), [])
        with self.assertRaises(fb.FuelBowserNotFoundError) as caught:
            self.store.record_level_label(
                TENANT_A, b_only_id, 'Cross-Tenant-Level')
        self.assertEqual(str(caught.exception), 'Fuel bowser not found')
        with self.assertRaises(fb.FuelBowserStateError) as caught:
            self.store.record_level_label(
                TENANT_B, shared_id, 'Retired-Level')
        self.assertEqual(
            str(caught.exception),
            'Retired fuel bowser cannot record level labels')
        self.assertEqual(
            self.store.get_bowser(TENANT_A, shared_id, at=t1), a_m)
        self.assertEqual(
            self.store.get_bowser(TENANT_B, shared_id, at=t2), b_r)

    def test_clock_quota_id_generator_paths_closed_and_concurrency(self):
        for kwargs in (
            {'now': 'not-callable'}, {'id_generator': 'not-callable'},
            {'max_bowsers_per_tenant': 0},
            {'max_bowsers_per_tenant': 5001},
            {'max_bowsers_per_tenant': True},
            {'max_bowsers_per_tenant': '10'},
            {'max_bowsers_per_tenant': None},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(fb.FuelBowserValidationError):
                    fb.PilotFuelBowserRegistry(':memory:', **kwargs)

        for clock_value in (
            T0, iso(T0), '2026-12-22T08:00:00Z', T0.timestamp(),
        ):
            with self.subTest(clock_value=clock_value):
                with fb.PilotFuelBowserRegistry(
                        ':memory:', now=lambda value=clock_value: value,
                        id_generator=next_id_generator()) as clock_store:
                    made = self.create(store=clock_store)
                    self.assertEqual(made['created_at'], iso(T0))
                    self.assertEqual(made['evaluated_at'], iso(T0))
                    self.assertEqual(
                        clock_store.list_history(TENANT_A)[0]['at'],
                        iso(T0))
        with fb.PilotFuelBowserRegistry(
                ':memory:', now=lambda: T0,
                id_generator=next_id_generator()) as at_store:
            aware = self.create(
                store=at_store, bowser_label='At-Datetime',
                at=T0 + timedelta(hours=2))
            offset_iso = self.create(
                store=at_store, bowser_label='At-Offset',
                at='2026-12-22T12:30:00+02:00')
            epoch = self.create(
                store=at_store, bowser_label='At-Epoch',
                at=datetime(2026, 12, 22, 11, 0, tzinfo=UTC).timestamp())
            boundary = self.create(
                store=at_store, bowser_label='At-Timezone',
                inspection_due_date='2026-12-22',
                at='2026-12-23T00:30:00+10:00')
            self.assertEqual(aware['created_at'], iso(T0 + timedelta(hours=2)))
            self.assertEqual(
                offset_iso['created_at'],
                iso(datetime(2026, 12, 22, 10, 30, tzinfo=UTC)))
            self.assertEqual(
                epoch['created_at'],
                iso(datetime(2026, 12, 22, 11, 0, tzinfo=UTC)))
            self.assertEqual(boundary['evaluated_date'], '2026-12-22')
            self.assertTrue(boundary['is_due_today'])
            self.assertEqual(boundary['days_until_due'], 0)

        bad_clock = fb.PilotFuelBowserRegistry(
            ':memory:', now=lambda: (_ for _ in ()).throw(
                RuntimeError(SECRET_TEXT)))
        self.addCleanup(bad_clock.close)
        with self.assertRaises(fb.FuelBowserValidationError) as caught:
            self.create(store=bad_clock)
        self.assertEqual(
            str(caught.exception),
            'Fuel bowser registry clock is invalid')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for generator in (
            lambda prefix: 123,
            lambda prefix: 'bad',
            lambda prefix: (_ for _ in ()).throw(
                RuntimeError(SECRET_TEXT)),
        ):
            gen_store = fb.PilotFuelBowserRegistry(
                ':memory:', now=lambda: T0, id_generator=generator)
            self.addCleanup(gen_store.close)
            with self.assertRaises(fb.FuelBowserValidationError) as caught:
                self.create(store=gen_store)
            self.assertEqual(str(caught.exception),
                             'Fuel bowser id generator is invalid')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            self.assertEqual(gen_store.list_history(TENANT_A), [])

        seen_prefixes = []

        def prefix_generator(prefix):
            seen_prefixes.append(prefix)
            return prefix + 'b' * 24

        with fb.PilotFuelBowserRegistry(
                ':memory:', now=lambda: T0,
                id_generator=prefix_generator) as prefix_store:
            prefixed = self.create(store=prefix_store)
        self.assertEqual(seen_prefixes, [fb.BOWSER_ID_PREFIX])
        self.assertEqual(
            prefixed['bowser_id'], fb.BOWSER_ID_PREFIX + 'b' * 24)

        calls = [0]

        def same_id(prefix):
            calls[0] += 1
            return fb.BOWSER_ID_PREFIX + 'a' * 24

        with fb.PilotFuelBowserRegistry(
                ':memory:', now=lambda: T0,
                id_generator=same_id) as collision:
            first_collision = self.create(store=collision)
            self.assertEqual(
                first_collision['bowser_id'],
                fb.BOWSER_ID_PREFIX + 'a' * 24)
            calls_before = calls[0]
            with self.assertRaises(fb.FuelBowserStorageError) as caught:
                self.create(store=collision, bowser_label='Collision-Two')
            self.assertEqual(str(caught.exception),
                             'Could not allocate fuel bowser id')
            self.assertEqual(caught.exception.status, 503)
            self.assertEqual(caught.exception.code,
                             'fuel_bowser_storage_unavailable')
            self.assertEqual(
                calls[0], calls_before + fb.ID_ALLOCATION_ATTEMPTS)
            self.assertEqual(
                len(collision.list_bowsers(TENANT_A)['items']), 1)
            self.assertEqual(len(collision.list_history(TENANT_A)), 1)

        with fb.PilotFuelBowserRegistry(
                ':memory:', now=lambda: T0,
                id_generator=next_id_generator(),
                max_bowsers_per_tenant=2) as quota:
            q1 = self.create(store=quota, bowser_label='Quota-One')
            q2 = self.create(store=quota, bowser_label='Quota-Two')
            with self.assertRaises(fb.FuelBowserLimitError) as caught:
                self.create(store=quota, bowser_label='Quota-Three')
            self.assertEqual(
                str(caught.exception),
                'Fuel bowser limit reached for this tenant')
            self.assertEqual(caught.exception.status, 409)
            self.assertEqual(caught.exception.code, 'fuel_bowser_limit')
            self.assertEqual(
                [item['bowser_id'] for item in quota.list_bowsers(
                    TENANT_A)['items']],
                [q1['bowser_id'], q2['bowser_id']])
            self.assertEqual(len(quota.list_history(TENANT_A)), 2)
            other = self.create(
                tenant=TENANT_B, store=quota,
                bowser_label='Quota-Tenant-B')
            self.assertEqual(other['tenant_id'], TENANT_B)
            self.assertEqual(
                len(quota.list_bowsers(TENANT_B)['items']), 1)
            self.assertEqual(len(quota.list_history(TENANT_B)), 1)

        bad_dir = Path(self.tmp.name) / 'not-a-db'
        bad_dir.mkdir()
        with self.assertRaises(fb.FuelBowserStorageError) as caught:
            fb.PilotFuelBowserRegistry(bad_dir)
        self.assertEqual(
            str(caught.exception),
            'Fuel bowser registry storage unavailable')
        self.assertNotIn(self.tmp.name, str(caught.exception))
        real_path = Path(self.tmp.name) / 'real-target.sqlite3'
        real_path.write_bytes(b'')
        link_path = Path(self.tmp.name) / 'link.sqlite3'
        link_path.symlink_to(real_path)
        with self.assertRaises(fb.FuelBowserStorageError) as caught:
            fb.PilotFuelBowserRegistry(link_path)
        self.assertEqual(
            str(caught.exception),
            'Fuel bowser registry storage unavailable')
        self.assertNotIn(self.tmp.name, str(caught.exception))
        self.assertEqual(real_path.read_bytes(), b'')
        with self.assertRaises(fb.FuelBowserStorageError):
            fb.PilotFuelBowserRegistry('')

        closed = fb.PilotFuelBowserRegistry(':memory:', now=lambda: T0)
        closed.close()
        closed.close()
        for action in (
            lambda: self.create(store=closed),
            lambda: closed.get_bowser(TENANT_A, generated_id(1)),
            lambda: closed.list_bowsers(TENANT_A),
            lambda: closed.due_bowsers(TENANT_A),
            lambda: closed.overdue_bowsers(TENANT_A),
            lambda: closed.rollup_bowsers(TENANT_A),
            lambda: closed.list_history(TENANT_A),
            lambda: closed.list_level_history(TENANT_A),
            lambda: closed.set_status(
                TENANT_A, generated_id(1), 'maintenance'),
            lambda: closed.record_level_label(
                TENANT_A, generated_id(1), 'Closed-Level'),
        ):
            with self.assertRaises(fb.FuelBowserStorageError) as caught:
                action()
            self.assertEqual(
                str(caught.exception),
                'Fuel bowser registry storage unavailable')
        with fb.PilotFuelBowserRegistry(
                ':memory:', now=lambda: T0,
                id_generator=next_id_generator()) as ctx_store:
            made_ctx = self.create(store=ctx_store)
            self.assertEqual(
                made_ctx['bowser_id'],
                fb.BOWSER_ID_PREFIX + format(1, '024x'))
        with self.assertRaises(fb.FuelBowserStorageError):
            ctx_store.list_bowsers(TENANT_A)

        lock = threading.Lock()
        counter = [0]

        def thread_safe_generator(prefix):
            with lock:
                counter[0] += 1
                return prefix + format(counter[0], '024x')

        with fb.PilotFuelBowserRegistry(
                ':memory:', now=lambda: T0,
                id_generator=thread_safe_generator) as concurrent:
            def worker(index):
                return concurrent.create_bowser(
                    TENANT_A, bowser_label=f'Concurrent-{index}',
                    site_label='Site-Concurrent',
                    capacity_label='Capacity-Concurrent',
                    inspection_due_date='2027-01-05',
                    warning_window_days=30, actor=ACTOR, at=T0)

            with ThreadPoolExecutor(max_workers=4) as pool:
                results = list(pool.map(worker, range(6)))
            self.assertEqual(len(results), 6)
            self.assertEqual(len({
                result['bowser_id'] for result in results}), 6)
            self.assertTrue(all(
                result['bowser_id'].startswith(fb.BOWSER_ID_PREFIX)
                for result in results))
            self.assertEqual(
                len(concurrent.list_bowsers(
                    TENANT_A, limit=500)['items']), 6)
            self.assertEqual(
                len(concurrent.list_history(TENANT_A, limit=500)), 6)

    def test_persistence_private_perms_triggers_schema_and_ast_guard(self):
        first = self.create(bowser_label='Persist-One')
        second = self.create(bowser_label='Persist-Two')
        sensitive = self.create(
            bowser_label='Sensitive-Actor', actor=SECRET_TEXT)
        email_actor = self.create(
            bowser_label='Email-Actor', actor=EMAIL_FIXTURE)
        self.assertEqual(sensitive['created_by'], fb.REDACTED)
        self.assertEqual(email_actor['created_by'], fb.REDACTED)
        t1 = T0 + timedelta(hours=1)
        t2 = T0 + timedelta(hours=2)
        maintained = self.store.start_maintenance(
            TENANT_A, second['bowser_id'], actor=ACTOR_B, at=t1)
        retired = self.store.retire_bowser(
            TENANT_A, first['bowser_id'], actor=ACTOR_B, at=t2)
        level = self.store.record_level_label(
            TENANT_A, second['bowser_id'], 'Persist-Level',
            actor=SECRET_TEXT, at=t2)
        self.assertEqual(level['recorded_by'], fb.REDACTED)
        history = self.store.list_history(TENANT_A)
        self.assertEqual(len(history), 7)
        self.assertEqual(
            stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(
            stat.S_IMODE(self.path.parent.stat().st_mode), 0o700)
        self.store.close()
        raw = self.path.read_bytes()
        self.assertNotIn(SECRET_MARKER.encode(), raw)
        self.assertNotIn(EMAIL_FIXTURE.encode(), raw)

        reopened = fb.PilotFuelBowserRegistry(self.path, now=lambda: T0)
        self.addCleanup(reopened.close)
        self.assertEqual(
            reopened.get_bowser(TENANT_A, first['bowser_id'], at=t2),
            retired)
        self.assertEqual(
            reopened.get_bowser(TENANT_A, second['bowser_id'], at=t1),
            maintained)
        self.assertEqual(
            reopened.get_bowser(TENANT_A, sensitive['bowser_id']),
            sensitive)
        self.assertEqual(
            reopened.get_bowser(TENANT_A, email_actor['bowser_id']),
            email_actor)
        self.assertEqual(reopened.list_history(TENANT_A), history)
        self.assertEqual(reopened.list_level_history(TENANT_A), [level])

        with sqlite3.connect(self.path) as db:
            tables = {
                row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'")
                if not row[0].startswith('sqlite_')}
            self.assertEqual(tables, {
                fb.BOWSERS_TABLE, fb.EVENTS_TABLE})
            trigger_names = {
                row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='trigger'")}
            self.assertEqual(trigger_names, {
                'trg_pilot_fuel_bowsers_no_delete',
                'trg_pilot_fuel_bowsers_immutable',
                'trg_pilot_fuel_bowsers_status_transition',
                'trg_pilot_fuel_bowser_events_no_update',
                'trg_pilot_fuel_bowser_events_no_delete',
            })
            bowser_columns = {
                row[1] for row in db.execute(
                    f'PRAGMA table_info({fb.BOWSERS_TABLE})')}
            event_columns = {
                row[1] for row in db.execute(
                    f'PRAGMA table_info({fb.EVENTS_TABLE})')}
            forbidden = {
                'email', 'phone', 'address', 'person_label', 'customer',
                'contact', 'price', 'cost', 'currency', 'licence',
                'license', 'password', 'secret', 'token', 'notes',
                'description', 'serial_number', 'certificate',
                'gauge', 'gauge_label', 'sensor', 'sensor_id', 'telemetry',
                'telemetry_payload', 'litres', 'capacity_litres',
                'fuel_level', 'live_feed', 'feed_url', 'level_label',
                'level_history',
            }
            self.assertFalse(
                (bowser_columns | event_columns) & forbidden)
            self.assertEqual(
                db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
            raw_bad = [
                (f'DELETE FROM {fb.BOWSERS_TABLE}'
                 ' WHERE tenant_id=? AND bowser_id=?',
                 (TENANT_A, first['bowser_id'])),
                (f'UPDATE {fb.BOWSERS_TABLE} SET bowser_label=?'
                 ' WHERE tenant_id=? AND bowser_id=?',
                 ('Tampered', TENANT_A, first['bowser_id'])),
                (f'UPDATE {fb.BOWSERS_TABLE} SET site_label=?'
                 ' WHERE tenant_id=? AND bowser_id=?',
                 ('Tampered', TENANT_A, first['bowser_id'])),
                (f'UPDATE {fb.BOWSERS_TABLE} SET capacity_label=?'
                 ' WHERE tenant_id=? AND bowser_id=?',
                 ('Tampered', TENANT_A, first['bowser_id'])),
                (f'UPDATE {fb.BOWSERS_TABLE} SET inspection_due_date=?'
                 ' WHERE tenant_id=? AND bowser_id=?',
                 ('2030-01-01', TENANT_A, first['bowser_id'])),
                (f'UPDATE {fb.BOWSERS_TABLE}'
                 ' SET warning_window_days=warning_window_days+1'
                 ' WHERE tenant_id=? AND bowser_id=?',
                 (TENANT_A, first['bowser_id'])),
                (f'UPDATE {fb.BOWSERS_TABLE} SET created_at=?'
                 ' WHERE tenant_id=? AND bowser_id=?',
                 ('2030-01-01T00:00:00.000000+00:00', TENANT_A,
                  first['bowser_id'])),
                (f'UPDATE {fb.BOWSERS_TABLE} SET created_by=?'
                 ' WHERE tenant_id=? AND bowser_id=?',
                 ('Tampered', TENANT_A, first['bowser_id'])),
                (f'UPDATE {fb.BOWSERS_TABLE} SET revision=revision+1'
                 ' WHERE tenant_id=? AND bowser_id=?',
                 (TENANT_A, first['bowser_id'])),
                (f'UPDATE {fb.BOWSERS_TABLE} SET status=?'
                 ' WHERE tenant_id=? AND bowser_id=?',
                 ('in_service', TENANT_A, first['bowser_id'])),
                (f'UPDATE {fb.BOWSERS_TABLE}'
                 ' SET status=?, revision=revision+1'
                 ' WHERE tenant_id=? AND bowser_id=?',
                 ('maintenance', TENANT_A, sensitive['bowser_id'])),
                (f'UPDATE {fb.BOWSERS_TABLE}'
                 ' SET status=?, revision=revision+1'
                 ' WHERE tenant_id=? AND bowser_id=?',
                 ('retired', TENANT_A, sensitive['bowser_id'])),
                (f'UPDATE {fb.BOWSERS_TABLE} SET maintenance_at=?'
                 ' WHERE tenant_id=? AND bowser_id=?',
                 ('2030-01-01T00:00:00.000000+00:00', TENANT_A,
                  sensitive['bowser_id'])),
                (f'UPDATE {fb.BOWSERS_TABLE} SET status_changed_at=?'
                 ' WHERE tenant_id=? AND bowser_id=?',
                 ('2030-01-01T00:00:00.000000+00:00', TENANT_A,
                  sensitive['bowser_id'])),
                (f'UPDATE {fb.EVENTS_TABLE} SET actor=? WHERE event_id=1',
                 ('Tampered',)),
                (f'UPDATE {fb.EVENTS_TABLE} SET detail=? WHERE event_id=1',
                 ('{}',)),
                (f'DELETE FROM {fb.EVENTS_TABLE}', ()),
            ]
            for sql, params in raw_bad:
                with self.subTest(sql=sql, params=params):
                    with self.assertRaises(sqlite3.IntegrityError):
                        db.execute(sql, params)
        self.assertEqual(
            reopened.get_bowser(TENANT_A, first['bowser_id'], at=t2),
            retired)
        self.assertEqual(
            reopened.get_bowser(TENANT_A, second['bowser_id'], at=t1),
            maintained)
        self.assertEqual(reopened.list_history(TENANT_A), history)
        self.assertEqual(reopened.list_level_history(TENANT_A), [level])

        source = Path(fb.__file__).read_text(encoding='utf-8')
        tree = ast.parse(source)
        imports = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imports.add(alias.name.split('.')[0])
            elif isinstance(node, ast.ImportFrom):
                if node.level == 0 and node.module:
                    imports.add(node.module.split('.')[0])
                elif node.level == 1 and node.module:
                    imports.add('.' + node.module.split('.')[0])
        self.assertEqual(imports, {
            '__future__', 'datetime', 'json', 'math', 'pathlib', 're',
            'secrets', 'sqlite3', 'threading', 'time', 'unicodedata',
            '.tenant_auth',
        })
        for forbidden_import in (
            'socket', 'urllib', 'http', 'requests', 'httpx', 'aiohttp',
            'smtplib', 'subprocess', 'email',
        ):
            self.assertNotIn(forbidden_import, imports)
        self.assertEqual(fb.BOWSERS_TABLE, 'pilot_fuel_bowsers')
        self.assertEqual(fb.EVENTS_TABLE, 'pilot_fuel_bowser_events')
        self.assertEqual(fb.BOWSER_ID_PREFIX, 'fbw_')
        self.assertEqual(fb.BOWSER_ID_PATTERN, r'^fbw_[0-9a-f]{24}$')
        self.assertEqual(fb.STATUSES,
                         ('in_service', 'maintenance', 'retired'))
        self.assertEqual(fb.ACTIVE_STATUSES,
                         ('in_service', 'maintenance'))
        self.assertEqual(fb.LEGAL_TRANSITIONS, {
            'in_service': ('maintenance', 'retired'),
            'maintenance': ('in_service', 'retired'),
            'retired': (),
        })
        self.assertEqual(fb.EVENT_ACTIONS,
                         ('created', 'status_changed', 'level_recorded'))
        self.assertEqual(fb.GROUP_BYS, ('site', 'status', 'capacity'))
        self.assertEqual(fb.DUE_STATES,
                         ('inactive', 'not_due', 'due_soon', 'due_today',
                          'overdue'))
        self.assertEqual(fb.DEFAULT_WARNING_WINDOW_DAYS, 30)
        self.assertEqual(fb.MAX_WARNING_WINDOW_DAYS, 3650)
        self.assertEqual(fb.DEFAULT_MAX_BOWSERS_PER_TENANT, 2000)
        self.assertEqual(fb.HARD_MAX_BOWSERS_PER_TENANT, 5000)
        self.assertEqual(fb.MAX_TENANT_ID_LENGTH, 200)
        self.assertEqual(fb.MAX_LABEL_CHARS, 160)
        self.assertEqual(fb.MAX_ACTOR_CHARS, 254)
        self.assertEqual(fb.DEFAULT_LIST_LIMIT, 200)
        self.assertEqual(fb.MAX_LIST_LIMIT, 500)
        self.assertEqual(fb.MAX_LIST_OFFSET, 100000)
        self.assertEqual(fb.ID_ALLOCATION_ATTEMPTS, 8)
        self.assertEqual(fb.REDACTED, '[REDACTED]')
        self.assertIn('Caller-supplied', fb.CALLER_SUPPLIED_NOTICE)
        self.assertIn('not a real inspection', fb.CALLER_SUPPLIED_NOTICE)
        self.assertEqual(fb.FuelBowserStorageError.status, 503)
        self.assertEqual(fb.FuelBowserStorageError.code,
                         'fuel_bowser_storage_unavailable')
        self.assertEqual(fb.FuelBowserLimitError.status, 409)
        self.assertEqual(fb.FuelBowserLimitError.code,
                         'fuel_bowser_limit')
        self.assertEqual(fb.FuelBowserStateError.status, 409)
        self.assertEqual(fb.FuelBowserStateError.code,
                         'fuel_bowser_state_error')
        self.assertEqual(fb.FuelBowserConflictError.status, 409)
        self.assertEqual(fb.FuelBowserConflictError.code,
                         'fuel_bowser_conflict')
        self.assertEqual(fb.FuelBowserNotFoundError.status, 404)
        self.assertEqual(fb.FuelBowserNotFoundError.code,
                         'fuel_bowser_not_found')
        self.assertEqual(fb.FuelBowserSecretError.code,
                         'fuel_bowser_secret_error')
        self.assertEqual(fb.FuelBowserPIIError.code,
                         'fuel_bowser_pii_error')
        self.assertIs(fb.FuelBowserRegistry, fb.PilotFuelBowserRegistry)
        self.assertIs(fb.PilotFuelBowserStore, fb.PilotFuelBowserRegistry)
        self.assertIs(fb.FuelBowserStore, fb.PilotFuelBowserRegistry)

    def test_determinism_no_external_calls_and_no_secret_storage(self):
        marker = Path(self.tmp.name) / 'synthetic-a435-target.txt'
        marker.write_text('SYNTHETIC-A435-NO-EXTERNAL-CALLS',
                          encoding='utf-8')
        stdout = io.StringIO()
        stderr = io.StringIO()

        def run(store):
            first = self.create(
                store=store, bowser_label='  Bowser-Det  ',
                site_label='Site-Det', capacity_label='Capacity-Det',
                inspection_due_date='2027-01-05', warning_window_days=30)
            second = self.create(
                store=store, bowser_label='Bowser-Second',
                site_label='Site-Det', capacity_label='Capacity-Det',
                inspection_due_date=TODAY, warning_window_days=15,
                actor=SECRET_TEXT)
            third = self.create(
                store=store, bowser_label='Bowser-Third',
                site_label='Site-Det', capacity_label='Capacity-Det',
                inspection_due_date='2026-12-21', warning_window_days=30)
            maintained = store.start_maintenance(
                TENANT_A, second['bowser_id'], actor=ACTOR_B,
                at=T0 + timedelta(minutes=1))
            level = store.record_level_label(
                TENANT_A, second['bowser_id'], '  Level-Half-Label  ',
                actor=ACTOR_B, at=T0 + timedelta(minutes=2))
            return (
                first, second, third, maintained, level,
                store.list_bowsers(TENANT_A),
                store.due_bowsers(TENANT_A),
                store.overdue_bowsers(TENANT_A),
                store.rollup_bowsers(TENANT_A, group_by='site'),
                store.site_rollup(TENANT_A),
                store.capacity_rollup(TENANT_A),
                store.status_rollup(TENANT_A),
                store.list_history(TENANT_A),
                store.list_level_history(TENANT_A),
            )

        with patch.object(socket, 'socket',
                          side_effect=AssertionError('no network')), \
             patch.object(socket, 'create_connection',
                          side_effect=AssertionError('no network')), \
             patch.object(http.client, 'HTTPConnection',
                          side_effect=AssertionError('no network')), \
             patch('urllib.request.urlopen',
                   side_effect=AssertionError('no network')), \
             patch.object(smtplib, 'SMTP',
                          side_effect=AssertionError('no smtp')), \
             redirect_stdout(stdout), redirect_stderr(stderr):
            with fb.PilotFuelBowserRegistry(
                    ':memory:', now=lambda: T0,
                    id_generator=next_id_generator()) as one, \
                 fb.PilotFuelBowserRegistry(
                    ':memory:', now=lambda: T0,
                    id_generator=next_id_generator()) as two:
                result_one = run(one)
                result_two = run(two)
            self.assertEqual(result_one, result_two)
            (
                first, second, third, maintained, level, listed, due,
                overdue, rollup, site, capacity, status, history, levels,
            ) = result_one
            self.assertEqual(first['bowser_id'], generated_id(1))
            self.assertEqual(second['bowser_id'], generated_id(2))
            self.assertEqual(third['bowser_id'], generated_id(3))
            self.assertEqual(first['due_state'], 'due_soon')
            self.assertEqual(second['due_state'], 'due_today')
            self.assertEqual(third['due_state'], 'overdue')
            self.assertEqual(maintained['status'], 'maintenance')
            self.assertEqual(maintained['due_state'], 'due_today')
            self.assertEqual(maintained['updated_by'], ACTOR_B)
            self.assertEqual(second['created_by'], fb.REDACTED)
            self.assertEqual(level['level_label'], 'Level-Half-Label')
            self.assertEqual(level['recorded_by'], ACTOR_B)
            self.assertEqual(level['level_source'],
                             'caller_supplied_label')
            self.assertFalse(level['live_telemetry_connected'])
            self.assertTrue(level['level_labels_only'])
            self.assertEqual(level['external_calls'], 0)
            self.assertEqual(site, rollup)
            self.assertEqual(rollup['total_bowsers'], 3)
            self.assertEqual(rollup['in_service_count'], 2)
            self.assertEqual(rollup['maintenance_count'], 1)
            self.assertEqual(rollup['retired_count'], 0)
            self.assertEqual(rollup['in_warning_window_count'], 2)
            self.assertEqual(rollup['due_count'], 3)
            self.assertEqual(rollup['overdue_count'], 1)
            self.assertEqual(site['group_count'], 1)
            self.assertEqual(capacity['total_bowsers'], 3)
            self.assertEqual(status['in_service_count'], 2)
            self.assertEqual(status['maintenance_count'], 1)
            self.assertEqual(
                [item['bowser_id'] for item in listed['items']],
                [first['bowser_id'], second['bowser_id'],
                 third['bowser_id']])
            self.assertEqual(
                [item['bowser_id'] for item in due['items']],
                [third['bowser_id'], second['bowser_id'],
                 first['bowser_id']])
            self.assertEqual(
                [item['bowser_id'] for item in overdue['items']],
                [third['bowser_id']])
            self.assertEqual(len(history), 5)
            self.assertEqual(len(levels), 1)
            for record in (
                (first, second, third, maintained)
                + tuple(listed['items'])
                + tuple(due['items'])
                + tuple(overdue['items'])
            ):
                self.assertTrue(record['caller_supplied_only'])
                self.assertFalse(record['inspection_performed'])
                self.assertFalse(record['fuel_measurement_performed'])
                self.assertFalse(record['live_telemetry_connected'])
                self.assertTrue(record['level_labels_only'])
                self.assertFalse(record['certification_claimed'])
                self.assertFalse(record['safety_compliance_claimed'])
                self.assertFalse(record['regulatory_compliance_claimed'])
                self.assertEqual(record['record_source'],
                                 'caller_supplied_synthetic')
                self.assertEqual(record['external_calls'], 0)
                self.assertEqual(record['caller_supplied_notice'],
                                 fb.CALLER_SUPPLIED_NOTICE)
            blob = json.dumps(
                result_one, allow_nan=False, ensure_ascii=False)
            self.assertNotIn(SECRET_MARKER, blob)
            self.assertNotIn(EMAIL_FIXTURE, blob)
            self.assertNotIn(PHONE_FIXTURE, blob)
            self.assertNotIn(self.tmp.name, blob)
        self.assertEqual(stdout.getvalue(), '')
        self.assertEqual(stderr.getvalue(), '')
        self.assertEqual(
            marker.read_text(encoding='utf-8'),
            'SYNTHETIC-A435-NO-EXTERNAL-CALLS')
        self.assertTrue(os.path.exists(marker))


if __name__ == '__main__':
    unittest.main()
