"""A427 deterministic synthetic tests for tenant gas cylinder registry backend.

Temp SQLite/in-memory fixtures and injected clocks only; no real gas
cylinders, inspections, hydrostatic tests, certification, people, customers,
contacts, prices, secrets, network, email, provider, deployment or external
calls. Covers tenant gas cylinder records (cylinder/site/gas-type/optional
location labels, caller-supplied test-due date, warning window days), inclusive
deterministic due/overdue flags, in-service/quarantined/retired lifecycle,
list/filter/pagination, due/history queries, deterministic site/gas-type/status
rollups, strict tenant isolation, private storage, immutable/no-delete
triggers, clock/id/cap failure paths, deterministic equality and caller-
supplied/no-certification/safety honesty flags.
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
import unittest

from corridor_lifeline import pilot_gas_cylinders as gc

UTC = timezone.utc
T0 = datetime(2026, 12, 22, 8, 0, tzinfo=UTC)
TODAY = date(2026, 12, 22)
TENANT_A = 'ten_a427_alpha'
TENANT_B = 'ten_a427_beta'
ACTOR = 'synthetic-cylinder-coordinator'
ACTOR_B = 'synthetic-cylinder-supervisor'
SECRET_MARKER = 'SYNTHETIC-A427-SECRET-MARKER-5c8b'
SECRET_TEXT = 'token=' + SECRET_MARKER
EMAIL_FIXTURE = 'synthetic.person@example.test'
PHONE_FIXTURE = '+61 400 000 000'
URL_FIXTURE = 'https://example.test/synthetic'

CYLINDER_KEYS = {
    'cylinder_id', 'tenant_id', 'cylinder_label', 'site_label',
    'gas_type_label', 'location_label', 'test_due_date',
    'inspection_due_date', 'warning_window_days', 'status',
    'is_in_service', 'is_quarantined', 'is_retired', 'is_active',
    'evaluated_at', 'evaluated_date', 'days_until_due',
    'is_in_warning_window', 'is_due_today', 'is_due', 'is_overdue',
    'due_state', 'created_at', 'created_by', 'updated_at', 'updated_by',
    'status_changed_at', 'quarantined_at', 'retired_at', 'revision',
    'record_source', 'caller_supplied_only', 'inspection_performed',
    'hydrostatic_test_performed', 'certification_claimed',
    'safety_compliance_claimed', 'regulatory_compliance_claimed',
    'live_asset_feed', 'caller_supplied_notice', 'external_calls',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'cylinder_id', 'action', 'actor', 'at',
    'detail',
}


def iso(value):
    return value.astimezone(UTC).isoformat(timespec='microseconds')


def generated_id(number):
    return gc.CYLINDER_ID_PREFIX + format(number, '024x')


def next_id_generator():
    counter = [0]

    def generate(prefix):
        counter[0] += 1
        return prefix + format(counter[0], '024x')

    return generate


class PilotGasCylinderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'gas-cylinders.sqlite3'
        self.clock = [T0]
        self.store = gc.PilotGasCylinderRegistry(
            self.path, now=lambda: self.clock[0],
            id_generator=next_id_generator())
        self.addCleanup(self.store.close)

    def valid_kwargs(self, **overrides):
        kwargs = {
            'cylinder_label': 'Gas-Cylinder-01',
            'site_label': 'Site-North',
            'gas_type_label': 'Nitrogen',
            'location_label': 'Bay-3',
            'test_due_date': date(2027, 1, 5),
            'inspection_due_date': None,
            'warning_window_days': 30,
            'actor': ACTOR,
            'at': None,
            'cylinder_id': None,
        }
        kwargs.update(overrides)
        return kwargs

    def create(self, tenant=TENANT_A, store=None, **overrides):
        target = self.store if store is None else store
        return target.create_cylinder(tenant, **self.valid_kwargs(**overrides))

    def expected_cylinder(self, **overrides):
        values = {
            'cylinder_id': generated_id(1),
            'tenant_id': TENANT_A,
            'cylinder_label': 'Gas-Cylinder-01',
            'site_label': 'Site-North',
            'gas_type_label': 'Nitrogen',
            'location_label': 'Bay-3',
            'test_due_date': '2027-01-05',
            'inspection_due_date': '2027-01-05',
            'warning_window_days': 30,
            'status': 'in_service',
            'is_in_service': True,
            'is_quarantined': False,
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
            'quarantined_at': None,
            'retired_at': None,
            'revision': 1,
            'record_source': 'caller_supplied_synthetic',
            'caller_supplied_only': True,
            'inspection_performed': False,
            'hydrostatic_test_performed': False,
            'certification_claimed': False,
            'safety_compliance_claimed': False,
            'regulatory_compliance_claimed': False,
            'live_asset_feed': False,
            'caller_supplied_notice': gc.CALLER_SUPPLIED_NOTICE,
            'external_calls': 0,
        }
        values.update(overrides)
        return values

    def test_create_exact_fields_due_states_and_validation(self):
        created = self.create(
            cylinder_label='  Gas-Cylinder-01  ', site_label='  Site-North  ',
            gas_type_label='  Nitrogen  ', location_label='  Bay-3  ',
            test_due_date='2027-01-05',
            actor='  synthetic-cylinder-coordinator  ',
        )
        self.assertEqual(set(created), CYLINDER_KEYS)
        expected = self.expected_cylinder()
        self.assertEqual(created, expected)
        self.assertEqual(
            self.store.get_cylinder(TENANT_A, created['cylinder_id']),
            expected)
        self.assertEqual(self.store.list_cylinders(TENANT_A), {
            'items': [expected], 'count': 1,
            'evaluated_at': iso(T0), 'evaluated_date': '2026-12-22',
        })
        events = self.store.list_history(TENANT_A)
        self.assertEqual(len(events), 1)
        self.assertEqual(set(events[0]), EVENT_KEYS)
        self.assertEqual(events[0], {
            'event_id': 1,
            'tenant_id': TENANT_A,
            'cylinder_id': generated_id(1),
            'action': 'created',
            'actor': ACTOR,
            'at': iso(T0),
            'detail': {
                'cylinder_label': 'Gas-Cylinder-01',
                'site_label': 'Site-North',
                'gas_type_label': 'Nitrogen',
                'location_label': 'Bay-3',
                'test_due_date': '2027-01-05',
                'inspection_due_date': '2027-01-05',
                'warning_window_days': 30,
                'status': 'in_service',
                'revision': 1,
            },
        })

        due_today = self.create(
            cylinder_label='Due-Today', test_due_date=TODAY)
        due_tomorrow = self.create(
            cylinder_label='Due-Tomorrow', test_due_date='2026-12-23',
            warning_window_days=1)
        outside = self.create(
            cylinder_label='Just-Outside', test_due_date='2026-12-24',
            warning_window_days=1)
        boundary = self.create(
            cylinder_label='At-Warning-Exact',
            test_due_date='2027-01-21', warning_window_days=30)
        outside_warning = self.create(
            cylinder_label='Outside-Warning',
            test_due_date='2027-01-22', warning_window_days=30)
        overdue = self.create(
            cylinder_label='Overdue-One', test_due_date='2026-12-21',
            warning_window_days=30)
        zero_today = self.create(
            cylinder_label='Zero-Today', test_due_date=TODAY,
            warning_window_days=0)
        zero_tomorrow = self.create(
            cylinder_label='Zero-Tomorrow', test_due_date='2026-12-23',
            warning_window_days=0)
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

        # Optional location and inspection_due_date alias/defaults.
        default_window = self.store.create_cylinder(
            TENANT_A, cylinder_label='Default-Window',
            site_label='Site-North', gas_type_label='Oxygen',
            test_due_date=TODAY)
        self.assertEqual(default_window['warning_window_days'], 30)
        self.assertIsNone(default_window['location_label'])
        alias_due = self.store.create_cylinder(
            TENANT_A, cylinder_label='Alias-Due', site_label='Site-North',
            gas_type_label='Oxygen', inspection_due_date='2027-01-05')
        self.assertEqual(alias_due['test_due_date'], '2027-01-05')
        self.assertEqual(alias_due['inspection_due_date'], '2027-01-05')
        default_actor = self.create(
            cylinder_label='Default-Actor', actor=None)
        self.assertEqual(default_actor['created_by'], 'system')
        sensitive = self.create(
            cylinder_label='Sensitive-Actor', actor=SECRET_TEXT)
        self.assertEqual(sensitive['created_by'], gc.REDACTED)
        pii_actor = self.create(
            cylinder_label='PII-Actor', actor=EMAIL_FIXTURE)
        self.assertEqual(pii_actor['created_by'], gc.REDACTED)
        phone_actor = self.create(
            cylinder_label='Phone-Actor', actor=PHONE_FIXTURE)
        self.assertEqual(phone_actor['created_by'], gc.REDACTED)

        explicit_id = gc.CYLINDER_ID_PREFIX + 'a' * 24
        explicit = self.create(
            cylinder_label='Explicit-Cylinder', cylinder_id=explicit_id)
        self.assertEqual(explicit['cylinder_id'], explicit_id)
        before = self.store.list_cylinders(TENANT_A, limit=500)
        before_events = self.store.list_history(TENANT_A, limit=500)
        with self.assertRaises(gc.GasCylinderConflictError) as caught:
            self.create(cylinder_label='Duplicate-Id', cylinder_id=explicit_id)
        self.assertEqual(str(caught.exception), 'Gas cylinder already exists')
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(caught.exception.code, 'gas_cylinder_conflict')
        self.assertEqual(self.store.list_cylinders(TENANT_A, limit=500),
                         before)
        self.assertEqual(self.store.list_history(TENANT_A, limit=500),
                         before_events)

        base_count = len(before['items'])
        base_events = self.store.list_history(TENANT_A, limit=500)
        invalid_tenants = ('', '   ', ' bad', 'bad tenant', 'x' * 201,
                           None, 123, SECRET_TEXT, EMAIL_FIXTURE,
                           PHONE_FIXTURE)
        for tenant in invalid_tenants:
            with self.subTest(tenant=tenant):
                with self.assertRaises(gc.GasCylinderValidationError) as caught:
                    self.store.create_cylinder(tenant, **self.valid_kwargs())
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        invalid_cases = [
            {'cylinder_label': ''}, {'cylinder_label': '   '},
            {'cylinder_label': None}, {'cylinder_label': 123},
            {'cylinder_label': 'bad\nlabel'},
            {'cylinder_label': 'c' * 161},
            {'cylinder_label': SECRET_TEXT},
            {'cylinder_label': EMAIL_FIXTURE},
            {'cylinder_label': PHONE_FIXTURE},
            {'cylinder_label': URL_FIXTURE},
            {'site_label': ''}, {'site_label': 'bad\tlabel'},
            {'site_label': 's' * 161}, {'site_label': SECRET_TEXT},
            {'site_label': PHONE_FIXTURE},
            {'gas_type_label': ''}, {'gas_type_label': 'bad\nlabel'},
            {'gas_type_label': 'g' * 161},
            {'gas_type_label': SECRET_TEXT},
            {'gas_type_label': EMAIL_FIXTURE},
            {'location_label': ''}, {'location_label': '   '},
            {'location_label': 123}, {'location_label': 'bad\nlocation'},
            {'location_label': 'l' * 161},
            {'location_label': SECRET_TEXT},
            {'location_label': PHONE_FIXTURE},
            {'test_due_date': None},
            {'test_due_date': None, 'inspection_due_date': 'bad'},
            {'inspection_due_date': '2027-01-06'},
            {'test_due_date': True}, {'test_due_date': 123},
            {'test_due_date': datetime(2027, 1, 5, 8, 0)},
            {'test_due_date': '2027-01-05T00:00:00Z'},
            {'test_due_date': ' 2027-01-05'},
            {'test_due_date': '2027-1-5'},
            {'test_due_date': '2027-02-30'},
            {'test_due_date': '05-01-2027'},
            {'test_due_date': SECRET_TEXT},
            {'warning_window_days': -1},
            {'warning_window_days': 3651},
            {'warning_window_days': True},
            {'warning_window_days': 1.5},
            {'warning_window_days': '30'},
            {'warning_window_days': None},
            {'warning_window_days': SECRET_TEXT},
            {'actor': ''}, {'actor': '  '}, {'actor': 123},
            {'actor': 'a' * 255}, {'actor': 'bad\nactor'},
            {'at': 'bad'}, {'at': datetime(2026, 12, 22, 8, 0)},
            {'at': True}, {'at': date(2026, 12, 22)},
            {'at': float('nan')}, {'at': SECRET_TEXT},
            {'cylinder_id': 'bad'},
            {'cylinder_id': gc.CYLINDER_ID_PREFIX + 'A' * 24},
            {'cylinder_id': gc.CYLINDER_ID_PREFIX + 'a' * 23},
            {'cylinder_id': 123}, {'cylinder_id': SECRET_TEXT},
        ]
        for overrides in invalid_cases:
            with self.subTest(overrides=overrides):
                with self.assertRaises(gc.GasCylinderValidationError) as caught:
                    self.create(**overrides)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for extra_key, extra_value in (
            ('email', EMAIL_FIXTURE), ('price', 10),
            ('customer', 'Synthetic-Customer'), ('contact', 'Synthetic'),
            ('serial_number', 'synthetic-serial'),
            ('pressure_rating', '200 bar'), ('gas_quantity', '50 kg'),
            ('certificate', 'synthetic-cert'), ('notes', SECRET_TEXT),
        ):
            with self.subTest(extra_key=extra_key):
                kwargs = self.valid_kwargs()
                kwargs[extra_key] = extra_value
                with self.assertRaises(gc.GasCylinderValidationError) as caught:
                    self.store.create_cylinder(TENANT_A, **kwargs)
                self.assertEqual(str(caught.exception),
                                 'Unsupported fields are not accepted')
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(
            len(self.store.list_cylinders(TENANT_A, limit=500)['items']),
            base_count)
        self.assertEqual(self.store.list_history(TENANT_A, limit=500),
                         base_events)

    def test_status_lifecycle_idempotency_aliases_and_history(self):
        first = self.create(cylinder_label='Lifecycle-One')
        t1 = T0 + timedelta(hours=1)
        quarantined = self.store.quarantine_cylinder(
            TENANT_A, first['cylinder_id'], actor=ACTOR_B, at=t1)
        self.assertEqual(quarantined['status'], 'quarantined')
        self.assertTrue(quarantined['is_quarantined'])
        self.assertTrue(quarantined['is_active'])
        self.assertEqual(quarantined['revision'], 2)
        self.assertEqual(quarantined['quarantined_at'], iso(t1))
        self.assertIsNone(quarantined['retired_at'])
        self.assertEqual(quarantined['updated_by'], ACTOR_B)
        self.assertEqual(quarantined['updated_at'], iso(t1))
        self.assertEqual(quarantined['status_changed_at'], iso(t1))
        self.assertEqual(quarantined['created_at'], iso(T0))
        events = self.store.list_history(TENANT_A)
        self.assertEqual(len(events), 2)
        self.assertEqual(events[1], {
            'event_id': 2, 'tenant_id': TENANT_A,
            'cylinder_id': first['cylinder_id'], 'action': 'status_changed',
            'actor': ACTOR_B, 'at': iso(t1),
            'detail': {'from_status': 'in_service',
                       'to_status': 'quarantined', 'revision': 2},
        })

        t2 = T0 + timedelta(hours=2)
        noop = self.store.set_status(
            TENANT_A, first['cylinder_id'], 'quarantined', actor=ACTOR,
            at=t2)
        self.assertEqual(noop['revision'], 2)
        self.assertEqual(noop['updated_by'], ACTOR_B)
        self.assertEqual(noop['updated_at'], iso(t1))
        self.assertEqual(noop['status_changed_at'], iso(t1))
        self.assertEqual(noop['quarantined_at'], iso(t1))
        self.assertEqual(len(self.store.list_history(TENANT_A)), 2)

        reinstated = self.store.reinstate_cylinder(
            TENANT_A, first['cylinder_id'], actor=ACTOR, at=t2)
        self.assertEqual(reinstated['status'], 'in_service')
        self.assertTrue(reinstated['is_in_service'])
        self.assertEqual(reinstated['revision'], 3)
        self.assertEqual(reinstated['quarantined_at'], iso(t1))
        self.assertIsNone(reinstated['retired_at'])
        self.assertEqual(reinstated['updated_by'], ACTOR)
        self.assertEqual(reinstated['updated_at'], iso(t2))

        t3 = T0 + timedelta(hours=3)
        retired = self.store.retire_cylinder(
            TENANT_A, first['cylinder_id'], actor=ACTOR_B, at=t3)
        self.assertEqual(retired['status'], 'retired')
        self.assertTrue(retired['is_retired'])
        self.assertFalse(retired['is_active'])
        self.assertEqual(retired['revision'], 4)
        self.assertEqual(retired['quarantined_at'], iso(t1))
        self.assertEqual(retired['retired_at'], iso(t3))
        self.assertFalse(retired['is_in_warning_window'])
        self.assertFalse(retired['is_due_today'])
        self.assertFalse(retired['is_due'])
        self.assertFalse(retired['is_overdue'])
        self.assertEqual(retired['due_state'], 'inactive')
        self.assertEqual(retired['days_until_due'], 14)
        self.assertEqual(len(self.store.list_history(TENANT_A)), 4)
        self.assertEqual(
            self.store.get_cylinder(TENANT_A, first['cylinder_id'], at=t3),
            retired)

        same_retired = self.store.update_status(
            TENANT_A, first['cylinder_id'], 'retired', actor=ACTOR,
            at=T0 + timedelta(hours=4))
        self.assertEqual(same_retired['revision'], 4)
        self.assertEqual(same_retired['updated_by'], ACTOR_B)
        self.assertEqual(len(self.store.list_history(TENANT_A)), 4)
        for target in ('in_service', 'quarantined'):
            with self.assertRaises(gc.GasCylinderStateError) as caught:
                self.store.set_status(
                    TENANT_A, first['cylinder_id'], target,
                    at=T0 + timedelta(hours=5))
            self.assertEqual(str(caught.exception),
                             'Retired gas cylinder cannot change status')
            self.assertEqual(caught.exception.status, 409)
            self.assertEqual(caught.exception.code, 'gas_cylinder_state_error')
        self.assertEqual(
            self.store.get_cylinder(TENANT_A, first['cylinder_id'], at=t3),
            retired)

        second = self.create(cylinder_label='Lifecycle-Two')
        self.store.quarantine_cylinder(
            TENANT_A, second['cylinder_id'], actor=ACTOR_B, at=t1)
        second_retired = self.store.set_status(
            TENANT_A, second['cylinder_id'], 'retired', actor=ACTOR, at=t2)
        self.assertEqual(second_retired['revision'], 3)
        self.assertEqual(second_retired['quarantined_at'], iso(t1))
        self.assertEqual(second_retired['retired_at'], iso(t2))
        self.assertEqual(second_retired['status'], 'retired')

        third = self.create(cylinder_label='Lifecycle-Three')
        self.store.set_status(
            TENANT_A, third['cylinder_id'], 'quarantined', at=t1)
        third_active = self.store.return_to_service(
            TENANT_A, third['cylinder_id'], actor=ACTOR_B, at=t2)
        self.assertEqual(third_active['status'], 'in_service')
        self.assertEqual(third_active['quarantined_at'], iso(t1))
        self.assertIsNone(third_active['retired_at'])
        self.assertEqual(third_active['revision'], 3)
        self.assertEqual(
            self.store.get_cylinder(TENANT_A, third['cylinder_id'], at=t2),
            third_active)

        with self.assertRaises(gc.GasCylinderValidationError):
            self.store.set_status(TENANT_A, third['cylinder_id'], 'broken')
        missing = gc.CYLINDER_ID_PREFIX + 'f' * 24
        for action in (
            lambda: self.store.set_status(
                TENANT_A, missing, 'quarantined'),
            lambda: self.store.quarantine_cylinder(TENANT_A, missing),
            lambda: self.store.reinstate_cylinder(TENANT_A, missing),
            lambda: self.store.retire_cylinder(TENANT_A, missing),
        ):
            with self.assertRaises(gc.GasCylinderNotFoundError) as caught:
                action()
            self.assertEqual(str(caught.exception), 'Gas cylinder not found')
            self.assertEqual(caught.exception.status, 404)
        self.assertIsNone(self.store.get_cylinder(TENANT_A, missing))

        history = self.store.list_history(TENANT_A)
        self.assertEqual([event['event_id'] for event in history],
                         list(range(1, 11)))
        self.assertEqual(
            len(self.store.list_history(TENANT_A, action='created')), 3)
        self.assertEqual(
            len(self.store.list_history(TENANT_A, action='status_changed')), 7)
        self.assertEqual(
            len(self.store.list_history(
                TENANT_A, cylinder_id=first['cylinder_id'])), 4)
        self.assertEqual(
            [event['event_id'] for event in self.store.list_history(
                TENANT_A, limit=2, offset=1)], [2, 3])
        self.assertEqual(self.store.list_history(TENANT_A, limit=2, offset=10),
                         [])
        self.assertEqual(self.store.list_events(TENANT_A), history)
        self.assertEqual(self.store.list_audit(TENANT_A), history)
        self.assertEqual(self.store.cylinder_history(TENANT_A), history)
        self.assertEqual(self.store.gas_cylinder_history(TENANT_A), history)

    def test_list_filters_due_overdue_queries_pagination_and_validation(self):
        v1 = self.create(
            cylinder_label='List-V1', gas_type_label='Inert',
            location_label='Bay-A', site_label='Site-A',
            test_due_date='2027-01-05', at=T0)
        v2 = self.create(
            cylinder_label='List-V2', gas_type_label='Oxidizer',
            location_label='Bay-A', site_label='Site-A',
            test_due_date=TODAY, at=T0 + timedelta(minutes=1))
        v3 = self.create(
            cylinder_label='List-V3', gas_type_label='Inert',
            location_label='Bay-B', site_label='Site-B',
            test_due_date='2026-12-21', at=T0 + timedelta(minutes=2))
        v4 = self.create(
            cylinder_label='List-V4', gas_type_label='Oxidizer',
            location_label='Bay-B', site_label='Site-B',
            test_due_date='2026-12-20', at=T0 + timedelta(minutes=3))
        self.store.retire_cylinder(
            TENANT_A, v4['cylinder_id'], actor=ACTOR_B,
            at=T0 + timedelta(minutes=4))
        v5 = self.create(
            cylinder_label='List-V5', gas_type_label='FuelGas',
            location_label='Bay-C', site_label='Site-A',
            test_due_date='2027-01-21', at=T0 + timedelta(minutes=4))
        v5_q = self.store.quarantine_cylinder(
            TENANT_A, v5['cylinder_id'], actor=ACTOR_B,
            at=T0 + timedelta(minutes=5))
        v6 = self.create(
            cylinder_label='List-V6', gas_type_label='Oxidizer',
            location_label='Bay-A', site_label='Site-C',
            test_due_date='2027-01-22', at=T0 + timedelta(minutes=5))
        v7 = self.create(
            cylinder_label='List-V7', gas_type_label='Inert',
            location_label='Bay-B', site_label='Site-A',
            test_due_date='2026-12-19', at=T0 + timedelta(minutes=6))
        self.store.retire_cylinder(
            TENANT_A, v7['cylinder_id'], actor=ACTOR_B,
            at=T0 + timedelta(minutes=7))

        def ids(result):
            return [item['cylinder_id'] for item in result['items']]

        all_cylinders = self.store.list_cylinders(TENANT_A)
        self.assertEqual(ids(all_cylinders), [
            v7['cylinder_id'], v6['cylinder_id'], v5['cylinder_id'],
            v4['cylinder_id'], v3['cylinder_id'], v2['cylinder_id'],
            v1['cylinder_id'],
        ])
        self.assertEqual(all_cylinders['count'], 7)
        self.assertEqual(all_cylinders['evaluated_at'], iso(T0))
        self.assertEqual(all_cylinders['evaluated_date'], '2026-12-22')
        self.assertEqual(
            ids(self.store.list_cylinders(TENANT_A, status='in_service')),
            [v6['cylinder_id'], v3['cylinder_id'], v2['cylinder_id'],
             v1['cylinder_id']])
        self.assertEqual(
            ids(self.store.list_cylinders(TENANT_A, status='quarantined')),
            [v5['cylinder_id']])
        self.assertEqual(
            ids(self.store.list_cylinders(TENANT_A, status='retired')),
            [v7['cylinder_id'], v4['cylinder_id']])
        self.assertEqual(
            ids(self.store.list_cylinders(
                TENANT_A, gas_type_label='  inert  ', status='in_service')),
            [v3['cylinder_id'], v1['cylinder_id']])
        self.assertEqual(
            ids(self.store.list_cylinders(TENANT_A, site_label='site-a')),
            [v7['cylinder_id'], v5['cylinder_id'], v2['cylinder_id'],
             v1['cylinder_id']])
        self.assertEqual(
            ids(self.store.list_cylinders(TENANT_A, location_label=' bay-a ')),
            [v6['cylinder_id'], v2['cylinder_id'], v1['cylinder_id']])
        self.assertEqual(
            ids(self.store.list_cylinders(
                TENANT_A, site_label='Site-B', gas_type_label='Oxidizer')),
            [v4['cylinder_id']])
        self.assertEqual(
            ids(self.store.list_cylinders(
                TENANT_A, gas_type_label='Inert',
                location_label='Bay-B')),
            [v7['cylinder_id'], v3['cylinder_id']])
        self.assertEqual(
            ids(self.store.list_cylinders(TENANT_A, due=True)),
            [v5['cylinder_id'], v3['cylinder_id'], v2['cylinder_id'],
             v1['cylinder_id']])
        self.assertEqual(
            ids(self.store.list_cylinders(TENANT_A, due=False)),
            [v7['cylinder_id'], v6['cylinder_id'], v4['cylinder_id']])
        self.assertEqual(
            ids(self.store.list_cylinders(TENANT_A, overdue=True)),
            [v3['cylinder_id']])
        self.assertEqual(
            ids(self.store.list_cylinders(
                TENANT_A, due=True, overdue=False)),
            [v5['cylinder_id'], v2['cylinder_id'], v1['cylinder_id']])
        self.assertEqual(
            ids(self.store.list_cylinders(TENANT_A, limit=2)),
            [v7['cylinder_id'], v6['cylinder_id']])
        self.assertEqual(
            ids(self.store.list_cylinders(TENANT_A, limit=2, offset=2)),
            [v5['cylinder_id'], v4['cylinder_id']])
        self.assertEqual(
            ids(self.store.list_cylinders(TENANT_A, limit=2, offset=6)),
            [v1['cylinder_id']])
        self.assertEqual(
            self.store.list_cylinders(TENANT_A, limit=2, offset=7),
            {'items': [], 'count': 0, 'evaluated_at': iso(T0),
             'evaluated_date': '2026-12-22'})
        self.assertEqual(
            self.store.get_cylinder(
                TENANT_A, v5['cylinder_id'], at=T0 + timedelta(minutes=5)),
            v5_q)

        due = self.store.due_cylinders(TENANT_A)
        self.assertEqual(ids(due), [
            v3['cylinder_id'], v2['cylinder_id'], v1['cylinder_id'],
            v5['cylinder_id'],
        ])
        self.assertEqual(due['count'], 4)
        self.assertEqual(
            ids(self.store.due_cylinders(TENANT_A, include_overdue=False)),
            [v2['cylinder_id'], v1['cylinder_id'], v5['cylinder_id']])
        self.assertEqual(
            ids(self.store.due_cylinders(
                TENANT_A, site_label='Site-A', include_overdue=False)),
            [v2['cylinder_id'], v1['cylinder_id'], v5['cylinder_id']])
        self.assertEqual(
            ids(self.store.due_cylinders(
                TENANT_A, gas_type_label='Inert')),
            [v3['cylinder_id'], v1['cylinder_id']])
        self.assertEqual(
            ids(self.store.due_cylinders(
                TENANT_A, location_label='Bay-A')),
            [v2['cylinder_id'], v1['cylinder_id']])
        self.assertEqual(
            ids(self.store.due_cylinders(
                TENANT_A, status='quarantined')),
            [v5['cylinder_id']])
        self.assertEqual(
            ids(self.store.due_cylinders(TENANT_A, limit=2, offset=1)),
            [v2['cylinder_id'], v1['cylinder_id']])
        self.assertEqual(
            ids(self.store.overdue_cylinders(TENANT_A)), [v3['cylinder_id']])
        self.assertEqual(
            ids(self.store.overdue_cylinders(
                TENANT_A, site_label='Site-B')),
            [v3['cylinder_id']])
        self.assertEqual(
            self.store.overdue_cylinders(TENANT_A, limit=1, offset=1),
            {'items': [], 'count': 0, 'evaluated_at': iso(T0),
             'evaluated_date': '2026-12-22'})
        self.assertEqual(self.store.list_due_cylinders(TENANT_A), due)
        self.assertEqual(self.store.test_due(TENANT_A), due)
        self.assertEqual(
            self.store.list_overdue_cylinders(TENANT_A),
            self.store.overdue_cylinders(TENANT_A))

        for kwargs in (
            {'status': 'broken'}, {'status': SECRET_TEXT},
            {'due': 'yes'}, {'due': 1}, {'overdue': 'no'}, {'overdue': 0},
            {'cylinder_label': ''}, {'cylinder_label': SECRET_TEXT},
            {'site_label': '   '}, {'site_label': EMAIL_FIXTURE},
            {'gas_type_label': ''}, {'gas_type_label': SECRET_TEXT},
            {'location_label': ''}, {'location_label': PHONE_FIXTURE},
            {'limit': 0}, {'limit': 501}, {'limit': True},
            {'limit': '2'}, {'offset': -1}, {'offset': 100001},
            {'offset': True}, {'offset': '0'},
        ):
            with self.subTest(api='list', kwargs=kwargs):
                with self.assertRaises(gc.GasCylinderValidationError) as caught:
                    self.store.list_cylinders(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for kwargs in (
            {'include_overdue': 'yes'}, {'include_overdue': 1},
            {'status': 'broken'}, {'status': SECRET_TEXT},
            {'cylinder_label': SECRET_TEXT},
            {'site_label': PHONE_FIXTURE},
            {'gas_type_label': SECRET_TEXT},
            {'location_label': SECRET_TEXT},
            {'limit': 0}, {'limit': 501}, {'offset': -1},
            {'offset': 100001},
        ):
            with self.subTest(api='due', kwargs=kwargs):
                with self.assertRaises(gc.GasCylinderValidationError) as caught:
                    self.store.due_cylinders(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for kwargs in (
            {'status': 'broken'}, {'cylinder_label': SECRET_TEXT},
            {'site_label': EMAIL_FIXTURE}, {'gas_type_label': SECRET_TEXT},
            {'location_label': SECRET_TEXT}, {'limit': 0}, {'offset': -1},
        ):
            with self.subTest(api='overdue', kwargs=kwargs):
                with self.assertRaises(gc.GasCylinderValidationError) as caught:
                    self.store.overdue_cylinders(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))

    def test_rollups_site_type_status_due_and_validation(self):
        a1 = self.create(
            cylinder_label='Roll-A1', gas_type_label='Inert',
            site_label='Site-A', test_due_date='2027-01-05')
        a2 = self.create(
            cylinder_label='Roll-A2', gas_type_label='Oxidizer',
            site_label='Site-A', test_due_date=TODAY)
        b1 = self.create(
            cylinder_label='Roll-B1', gas_type_label='Inert',
            site_label='Site-B', test_due_date='2026-12-21')
        b2 = self.create(
            cylinder_label='Roll-B2', gas_type_label='Oxidizer',
            site_label='Site-B', test_due_date='2026-12-20')
        self.store.retire_cylinder(
            TENANT_A, b2['cylinder_id'], actor=ACTOR_B,
            at=T0 + timedelta(minutes=1))
        a3 = self.create(
            cylinder_label='Roll-A3', gas_type_label='FuelGas',
            site_label='Site-A', test_due_date='2027-01-21')
        self.store.quarantine_cylinder(
            TENANT_A, a3['cylinder_id'], actor=ACTOR_B,
            at=T0 + timedelta(minutes=2))
        self.create(
            cylinder_label='Roll-C1', gas_type_label='Oxidizer',
            site_label='Site-C', test_due_date='2027-01-22')

        site = self.store.rollup_cylinders(TENANT_A, group_by='site')
        self.assertEqual(site, {
            'tenant_id': TENANT_A,
            'evaluated_at': iso(T0),
            'evaluated_date': '2026-12-22',
            'group_by': 'site',
            'groups': [
                {'group_key': 'site-a', 'label': 'Site-A',
                 'cylinder_count': 3, 'in_service_count': 2,
                 'quarantined_count': 1, 'retired_count': 0,
                 'in_warning_window_count': 3, 'due_count': 3,
                 'overdue_count': 0},
                {'group_key': 'site-b', 'label': 'Site-B',
                 'cylinder_count': 2, 'in_service_count': 1,
                 'quarantined_count': 0, 'retired_count': 1,
                 'in_warning_window_count': 0, 'due_count': 1,
                 'overdue_count': 1},
                {'group_key': 'site-c', 'label': 'Site-C',
                 'cylinder_count': 1, 'in_service_count': 1,
                 'quarantined_count': 0, 'retired_count': 0,
                 'in_warning_window_count': 0, 'due_count': 0,
                 'overdue_count': 0},
            ],
            'group_count': 3,
            'total_cylinders': 6,
            'in_service_count': 4,
            'quarantined_count': 1,
            'retired_count': 1,
            'in_warning_window_count': 3,
            'due_count': 4,
            'overdue_count': 1,
        })
        self.assertEqual(self.store.site_rollup(TENANT_A), site)
        type_result = self.store.gas_type_rollup(TENANT_A)
        self.assertEqual(
            [(g['group_key'], g['label'], g['cylinder_count'],
              g['in_service_count'], g['quarantined_count'],
              g['retired_count'], g['in_warning_window_count'],
              g['due_count'], g['overdue_count'])
             for g in type_result['groups']],
            [('fuelgas', 'FuelGas', 1, 0, 1, 0, 1, 1, 0),
             ('inert', 'Inert', 2, 2, 0, 0, 1, 2, 1),
             ('oxidizer', 'Oxidizer', 3, 2, 0, 1, 1, 1, 0)])
        self.assertEqual(type_result['total_cylinders'], 6)
        self.assertEqual(type_result['group_count'], 3)
        self.assertEqual(self.store.type_rollup(TENANT_A), type_result)
        status = self.store.status_rollup(TENANT_A)
        self.assertEqual(
            [(g['group_key'], g['label'], g['cylinder_count'],
              g['in_service_count'], g['quarantined_count'],
              g['retired_count'], g['in_warning_window_count'],
              g['due_count'], g['overdue_count'])
             for g in status['groups']],
            [('in_service', 'in_service', 4, 4, 0, 0, 2, 3, 1),
             ('quarantined', 'quarantined', 1, 0, 1, 0, 1, 1, 0),
             ('retired', 'retired', 1, 0, 0, 1, 0, 0, 0)])
        self.assertEqual(status['group_count'], 3)
        filtered_site = self.store.site_rollup(
            TENANT_A, site_label='Site-A')
        self.assertEqual(filtered_site['groups'], site['groups'][:1])
        self.assertEqual(filtered_site['total_cylinders'], 3)
        self.assertEqual(filtered_site['due_count'], 3)
        filtered_type = self.store.gas_type_rollup(
            TENANT_A, status='in_service', due=True)
        self.assertEqual(
            [(g['group_key'], g['cylinder_count'], g['in_service_count'],
              g['in_warning_window_count'], g['due_count'],
              g['overdue_count']) for g in filtered_type['groups']],
            [('inert', 2, 2, 1, 2, 1),
             ('oxidizer', 1, 1, 1, 1, 0)])
        self.assertEqual(filtered_type['total_cylinders'], 3)
        not_due = self.store.rollup_cylinders(TENANT_A, due=False)
        self.assertEqual(
            [(g['group_key'], g['cylinder_count'], g['in_service_count'],
              g['quarantined_count'], g['retired_count'],
              g['in_warning_window_count'], g['due_count'],
              g['overdue_count']) for g in not_due['groups']],
            [('site-b', 1, 0, 0, 1, 0, 0, 0),
             ('site-c', 1, 1, 0, 0, 0, 0, 0)])
        self.assertEqual(not_due['total_cylinders'], 2)
        overdue = self.store.rollup_cylinders(
            TENANT_A, group_by='site', overdue=True)
        self.assertEqual(
            [(g['group_key'], g['cylinder_count'], g['in_service_count'],
              g['due_count'], g['overdue_count'])
             for g in overdue['groups']],
            [('site-b', 1, 1, 1, 1)])
        empty = self.store.rollup_cylinders(TENANT_A, site_label='Site-Z')
        self.assertEqual(empty, {
            'tenant_id': TENANT_A,
            'evaluated_at': iso(T0),
            'evaluated_date': '2026-12-22',
            'group_by': 'site',
            'groups': [],
            'group_count': 0,
            'total_cylinders': 0,
            'in_service_count': 0,
            'quarantined_count': 0,
            'retired_count': 0,
            'in_warning_window_count': 0,
            'due_count': 0,
            'overdue_count': 0,
        })
        for kwargs in (
            {'group_by': 'type'}, {'group_by': 'supplier'},
            {'group_by': None}, {'group_by': SECRET_TEXT},
            {'status': 'broken'}, {'status': SECRET_TEXT},
            {'due': 'yes'}, {'due': 1}, {'overdue': 'no'}, {'overdue': 0},
            {'cylinder_label': SECRET_TEXT},
            {'gas_type_label': SECRET_TEXT},
            {'location_label': SECRET_TEXT},
            {'site_label': PHONE_FIXTURE}, {'site_label': ''},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(gc.GasCylinderValidationError) as caught:
                    self.store.rollup_cylinders(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))

    def test_strict_tenant_isolation_same_ids_labels_status_and_events(self):
        shared_id = gc.CYLINDER_ID_PREFIX + 'a' * 24
        b_only_id = gc.CYLINDER_ID_PREFIX + 'b' * 24
        shared_kwargs = dict(
            cylinder_label='Shared-Cylinder', site_label='Shared-Site',
            gas_type_label='Shared-Gas', location_label='Shared-Location',
            test_due_date='2027-01-05', warning_window_days=30, at=T0)
        a = self.store.create_cylinder(
            TENANT_A, actor=ACTOR, cylinder_id=shared_id, **shared_kwargs)
        b = self.store.create_cylinder(
            TENANT_B, actor=ACTOR_B, cylinder_id=shared_id, **shared_kwargs)
        b_only = self.store.create_cylinder(
            TENANT_B, cylinder_label='B-Only', site_label='B-Site',
            gas_type_label='B-Gas', location_label='B-Location',
            test_due_date=TODAY, warning_window_days=0, actor=ACTOR_B,
            at=T0, cylinder_id=b_only_id)
        self.assertEqual(a['tenant_id'], TENANT_A)
        self.assertEqual(b['tenant_id'], TENANT_B)
        self.assertEqual(a['cylinder_id'], b['cylinder_id'])
        self.assertEqual(a['status'], 'in_service')
        self.assertEqual(b['status'], 'in_service')
        self.assertEqual(self.store.get_cylinder(TENANT_A, shared_id), a)
        self.assertEqual(self.store.get_cylinder(TENANT_B, shared_id), b)
        self.assertEqual(
            self.store.get_cylinder(TENANT_B, b_only_id), b_only)
        self.assertIsNone(self.store.get_cylinder(TENANT_A, b_only_id))
        self.assertIsNone(self.store.get_cylinder(
            TENANT_A, gc.CYLINDER_ID_PREFIX + 'f' * 24))
        a_q = self.store.quarantine_cylinder(
            TENANT_A, shared_id, actor=ACTOR_B, at=T0 + timedelta(hours=1))
        b_r = self.store.retire_cylinder(
            TENANT_B, shared_id, actor=ACTOR, at=T0 + timedelta(hours=2))
        self.assertEqual(a_q['status'], 'quarantined')
        self.assertEqual(b_r['status'], 'retired')
        self.assertEqual(
            self.store.get_cylinder(
                TENANT_A, shared_id, at=T0 + timedelta(hours=1)), a_q)
        self.assertEqual(
            self.store.get_cylinder(
                TENANT_B, shared_id, at=T0 + timedelta(hours=2)), b_r)
        self.assertEqual(
            [item['cylinder_id'] for item in self.store.list_cylinders(
                TENANT_A)['items']], [shared_id])
        self.assertEqual(
            [item['cylinder_id'] for item in self.store.list_cylinders(
                TENANT_B)['items']], [shared_id, b_only_id])
        self.assertEqual(
            [item['cylinder_id'] for item in self.store.due_cylinders(
                TENANT_A)['items']], [shared_id])
        self.assertEqual(
            [item['cylinder_id'] for item in self.store.due_cylinders(
                TENANT_B)['items']], [b_only_id])
        self.assertEqual(self.store.overdue_cylinders(TENANT_B)['items'], [])
        self.assertEqual(self.store.list_cylinders(
            TENANT_A, site_label='B-Site'), {
                'items': [], 'count': 0, 'evaluated_at': iso(T0),
                'evaluated_date': '2026-12-22'})
        summary_a = self.store.site_rollup(TENANT_A)
        self.assertEqual(summary_a['total_cylinders'], 1)
        self.assertEqual(summary_a['in_service_count'], 0)
        self.assertEqual(summary_a['quarantined_count'], 1)
        self.assertEqual(summary_a['due_count'], 1)
        summary_b = self.store.site_rollup(TENANT_B)
        self.assertEqual(summary_b['total_cylinders'], 2)
        self.assertEqual(summary_b['in_service_count'], 1)
        self.assertEqual(summary_b['retired_count'], 1)
        self.assertEqual(summary_b['due_count'], 1)
        events_a = self.store.list_history(TENANT_A)
        events_b = self.store.list_history(TENANT_B)
        self.assertEqual(len(events_a), 2)
        self.assertEqual(len(events_b), 3)
        self.assertEqual([event['tenant_id'] for event in events_a],
                         [TENANT_A, TENANT_A])
        self.assertEqual([event['tenant_id'] for event in events_b],
                         [TENANT_B, TENANT_B, TENANT_B])
        self.assertEqual(events_a[1]['detail'], {
            'from_status': 'in_service', 'to_status': 'quarantined',
            'revision': 2})
        self.assertEqual(events_b[2]['detail'], {
            'from_status': 'in_service', 'to_status': 'retired',
            'revision': 2})
        self.assertEqual(
            self.store.list_history(TENANT_A, cylinder_id=shared_id),
            events_a)
        self.assertEqual(
            self.store.list_history(TENANT_B, cylinder_id=shared_id),
            [events_b[0], events_b[2]])
        self.assertEqual(
            self.store.list_history(TENANT_A, cylinder_id=b_only_id), [])
        with self.assertRaises(gc.GasCylinderConflictError):
            self.store.create_cylinder(
                TENANT_A, cylinder_label='Shared-Cylinder',
                site_label='Shared-Site', gas_type_label='Shared-Gas',
                location_label='Shared-Location',
                test_due_date='2027-01-05', warning_window_days=30,
                at=T0, cylinder_id=shared_id)
        self.assertEqual(
            self.store.get_cylinder(
                TENANT_A, shared_id, at=T0 + timedelta(hours=1)), a_q)
        self.assertEqual(
            self.store.get_cylinder(
                TENANT_B, shared_id, at=T0 + timedelta(hours=2)), b_r)

    def test_clock_quota_id_generator_paths_closed_and_concurrency(self):
        for kwargs in (
            {'now': 'not-callable'}, {'id_generator': 'not-callable'},
            {'max_cylinders_per_tenant': 0},
            {'max_cylinders_per_tenant': 5001},
            {'max_cylinders_per_tenant': True},
            {'max_cylinders_per_tenant': '10'},
            {'max_cylinders_per_tenant': None},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(gc.GasCylinderValidationError):
                    gc.PilotGasCylinderRegistry(':memory:', **kwargs)

        for clock_value in (
            T0, iso(T0), '2026-12-22T08:00:00Z', T0.timestamp(),
        ):
            with self.subTest(clock_value=clock_value):
                with gc.PilotGasCylinderRegistry(
                        ':memory:', now=lambda value=clock_value: value,
                        id_generator=next_id_generator()) as clock_store:
                    made = self.create(store=clock_store)
                    self.assertEqual(made['created_at'], iso(T0))
                    self.assertEqual(made['evaluated_at'], iso(T0))
                    self.assertEqual(
                        clock_store.list_history(TENANT_A)[0]['at'], iso(T0))
        with gc.PilotGasCylinderRegistry(
                ':memory:', now=lambda: T0,
                id_generator=next_id_generator()) as at_store:
            aware = self.create(
                store=at_store, cylinder_label='At-Datetime',
                at=T0 + timedelta(hours=2))
            offset_iso = self.create(
                store=at_store, cylinder_label='At-Offset',
                at='2026-12-22T12:30:00+02:00')
            epoch = self.create(
                store=at_store, cylinder_label='At-Epoch',
                at=datetime(2026, 12, 22, 11, 0, tzinfo=UTC).timestamp())
            self.assertEqual(aware['created_at'], iso(T0 + timedelta(hours=2)))
            self.assertEqual(offset_iso['created_at'],
                             iso(datetime(2026, 12, 22, 10, 30, tzinfo=UTC)))
            self.assertEqual(epoch['created_at'],
                             iso(datetime(2026, 12, 22, 11, 0, tzinfo=UTC)))
            timezone_boundary = self.create(
                store=at_store, cylinder_label='At-Timezone',
                test_due_date='2026-12-22',
                at='2026-12-23T00:30:00+10:00')
            self.assertEqual(timezone_boundary['evaluated_date'],
                             '2026-12-22')
            self.assertTrue(timezone_boundary['is_due_today'])

        bad_clock = gc.PilotGasCylinderRegistry(
            ':memory:', now=lambda: (_ for _ in ()).throw(
                RuntimeError(SECRET_TEXT)))
        self.addCleanup(bad_clock.close)
        with self.assertRaises(gc.GasCylinderValidationError) as caught:
            self.create(store=bad_clock)
        self.assertEqual(str(caught.exception),
                         'Gas cylinder registry clock is invalid')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for generator in (
            lambda prefix: 123,
            lambda prefix: 'bad',
            lambda prefix: (_ for _ in ()).throw(RuntimeError(SECRET_TEXT)),
        ):
            gen_store = gc.PilotGasCylinderRegistry(
                ':memory:', now=lambda: T0, id_generator=generator)
            self.addCleanup(gen_store.close)
            with self.assertRaises(gc.GasCylinderValidationError) as caught:
                self.create(store=gen_store)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))

        calls = [0]

        def same_id(prefix):
            calls[0] += 1
            return gc.CYLINDER_ID_PREFIX + 'a' * 24

        with gc.PilotGasCylinderRegistry(
                ':memory:', now=lambda: T0,
                id_generator=same_id) as collision:
            first = self.create(store=collision)
            self.assertEqual(
                first['cylinder_id'], gc.CYLINDER_ID_PREFIX + 'a' * 24)
            calls_before = calls[0]
            with self.assertRaises(gc.GasCylinderStorageError) as caught:
                self.create(store=collision, cylinder_label='Collision-Two')
            self.assertEqual(str(caught.exception),
                             'Could not allocate gas cylinder id')
            self.assertEqual(calls[0],
                             calls_before + gc.ID_ALLOCATION_ATTEMPTS)
            self.assertEqual(
                len(collision.list_cylinders(TENANT_A)['items']), 1)
            self.assertEqual(len(collision.list_history(TENANT_A)), 1)

        with gc.PilotGasCylinderRegistry(
                ':memory:', now=lambda: T0,
                id_generator=next_id_generator(),
                max_cylinders_per_tenant=2) as quota:
            q1 = self.create(store=quota, cylinder_label='Quota-One')
            q2 = self.create(store=quota, cylinder_label='Quota-Two')
            with self.assertRaises(gc.GasCylinderLimitError) as caught:
                self.create(store=quota, cylinder_label='Quota-Three')
            self.assertEqual(
                str(caught.exception),
                'Gas cylinder limit reached for this tenant')
            self.assertEqual(caught.exception.status, 409)
            self.assertEqual(caught.exception.code, 'gas_cylinder_limit')
            self.assertEqual(
                [item['cylinder_id'] for item in quota.list_cylinders(
                    TENANT_A)['items']],
                [q1['cylinder_id'], q2['cylinder_id']])
            self.assertEqual(len(quota.list_history(TENANT_A)), 2)
            other = self.create(
                tenant=TENANT_B, store=quota,
                cylinder_label='Quota-Tenant-B')
            self.assertEqual(other['tenant_id'], TENANT_B)
            self.assertEqual(len(quota.list_cylinders(TENANT_B)['items']), 1)

        bad_dir = Path(self.tmp.name) / 'not-a-db'
        bad_dir.mkdir()
        with self.assertRaises(gc.GasCylinderStorageError) as caught:
            gc.PilotGasCylinderRegistry(bad_dir)
        self.assertEqual(str(caught.exception),
                         'Gas cylinder registry storage unavailable')
        self.assertNotIn(self.tmp.name, str(caught.exception))
        real_path = Path(self.tmp.name) / 'real-target.sqlite3'
        real_path.write_bytes(b'')
        link_path = Path(self.tmp.name) / 'link.sqlite3'
        link_path.symlink_to(real_path)
        with self.assertRaises(gc.GasCylinderStorageError) as caught:
            gc.PilotGasCylinderRegistry(link_path)
        self.assertNotIn(self.tmp.name, str(caught.exception))
        with self.assertRaises(gc.GasCylinderStorageError):
            gc.PilotGasCylinderRegistry('')

        closed = gc.PilotGasCylinderRegistry(':memory:', now=lambda: T0)
        closed.close()
        closed.close()
        for action in (
            lambda: self.create(store=closed),
            lambda: closed.get_cylinder(TENANT_A, generated_id(1)),
            lambda: closed.list_cylinders(TENANT_A),
            lambda: closed.due_cylinders(TENANT_A),
            lambda: closed.overdue_cylinders(TENANT_A),
            lambda: closed.rollup_cylinders(TENANT_A),
            lambda: closed.list_history(TENANT_A),
            lambda: closed.set_status(
                TENANT_A, generated_id(1), 'quarantined'),
        ):
            with self.assertRaises(gc.GasCylinderStorageError):
                action()
        with gc.PilotGasCylinderRegistry(
                ':memory:', now=lambda: T0,
                id_generator=next_id_generator()) as ctx_store:
            self.assertEqual(self.create(store=ctx_store)['cylinder_id'],
                             gc.CYLINDER_ID_PREFIX + format(1, '024x'))

        with gc.PilotGasCylinderRegistry(
                ':memory:', now=lambda: T0,
                id_generator=next_id_generator()) as concurrent:
            def worker(index):
                return concurrent.create_cylinder(
                    TENANT_A, cylinder_label=f'Concurrent-{index}',
                    site_label='Site-Concurrent',
                    gas_type_label='Concurrent-Gas',
                    location_label='Concurrent-Bay',
                    test_due_date='2027-01-05', warning_window_days=30,
                    actor=ACTOR, at=T0)

            with ThreadPoolExecutor(max_workers=4) as pool:
                results = list(pool.map(worker, range(6)))
            self.assertEqual(len(results), 6)
            self.assertEqual(len({
                result['cylinder_id'] for result in results}), 6)
            self.assertEqual(
                len(concurrent.list_cylinders(TENANT_A, limit=500)['items']),
                6)
            self.assertEqual(len(concurrent.list_history(TENANT_A)), 6)

    def test_persistence_private_perms_triggers_schema_and_ast_guard(self):
        first = self.create(cylinder_label='Persist-One')
        second = self.create(cylinder_label='Persist-Two')
        quarantine = self.store.quarantine_cylinder(
            TENANT_A, second['cylinder_id'], actor=ACTOR_B,
            at=T0 + timedelta(hours=1))
        retired = self.store.retire_cylinder(
            TENANT_A, first['cylinder_id'], actor=ACTOR_B,
            at=T0 + timedelta(hours=2))
        sensitive = self.create(
            cylinder_label='Sensitive-Actor', actor=SECRET_TEXT)
        self.assertEqual(sensitive['created_by'], gc.REDACTED)
        history = self.store.list_history(TENANT_A)
        self.assertEqual(len(history), 5)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.path.parent.stat().st_mode), 0o700)
        self.store.close()
        raw = self.path.read_bytes()
        self.assertNotIn(SECRET_MARKER.encode(), raw)
        self.assertNotIn(EMAIL_FIXTURE.encode(), raw)

        reopened = gc.PilotGasCylinderRegistry(self.path, now=lambda: T0)
        self.addCleanup(reopened.close)
        self.assertEqual(
            reopened.get_cylinder(
                TENANT_A, first['cylinder_id'], at=T0 + timedelta(hours=2)),
            retired)
        self.assertEqual(
            reopened.get_cylinder(
                TENANT_A, second['cylinder_id'], at=T0 + timedelta(hours=1)),
            quarantine)
        self.assertEqual(
            reopened.get_cylinder(TENANT_A, sensitive['cylinder_id']),
            sensitive)
        self.assertEqual(reopened.list_history(TENANT_A), history)

        with sqlite3.connect(self.path) as db:
            tables = {
                row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'")
                if not row[0].startswith('sqlite_')}
            self.assertEqual(tables, {gc.CYLINDERS_TABLE, gc.EVENTS_TABLE})
            cylinder_columns = {
                row[1] for row in db.execute(
                    f'PRAGMA table_info({gc.CYLINDERS_TABLE})')}
            event_columns = {
                row[1] for row in db.execute(
                    f'PRAGMA table_info({gc.EVENTS_TABLE})')}
            forbidden = {
                'email', 'phone', 'address', 'person_label', 'customer',
                'contact', 'price', 'cost', 'currency', 'licence',
                'license', 'password', 'secret', 'token', 'notes',
                'description', 'serial_number', 'certificate',
                'pressure_rating', 'gas_quantity', 'device_id',
                'feed_url',
            }
            self.assertFalse(
                (cylinder_columns | event_columns) & forbidden)
            self.assertEqual(
                db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
            raw_bad = [
                (f'DELETE FROM {gc.CYLINDERS_TABLE}'
                 ' WHERE tenant_id=? AND cylinder_id=?',
                 (TENANT_A, first['cylinder_id'])),
                (f'UPDATE {gc.CYLINDERS_TABLE} SET cylinder_label=?'
                 ' WHERE tenant_id=? AND cylinder_id=?',
                 ('Tampered', TENANT_A, first['cylinder_id'])),
                (f'UPDATE {gc.CYLINDERS_TABLE} SET site_label=?'
                 ' WHERE tenant_id=? AND cylinder_id=?',
                 ('Tampered', TENANT_A, first['cylinder_id'])),
                (f'UPDATE {gc.CYLINDERS_TABLE} SET gas_type_label=?'
                 ' WHERE tenant_id=? AND cylinder_id=?',
                 ('Tampered', TENANT_A, first['cylinder_id'])),
                (f'UPDATE {gc.CYLINDERS_TABLE} SET location_label=?'
                 ' WHERE tenant_id=? AND cylinder_id=?',
                 ('Tampered', TENANT_A, first['cylinder_id'])),
                (f'UPDATE {gc.CYLINDERS_TABLE} SET test_due_date=?'
                 ' WHERE tenant_id=? AND cylinder_id=?',
                 ('2030-01-01', TENANT_A, first['cylinder_id'])),
                (f'UPDATE {gc.CYLINDERS_TABLE} SET warning_window_days=warning_window_days+1'
                 ' WHERE tenant_id=? AND cylinder_id=?',
                 (TENANT_A, first['cylinder_id'])),
                (f'UPDATE {gc.CYLINDERS_TABLE} SET created_at=?'
                 ' WHERE tenant_id=? AND cylinder_id=?',
                 ('2030-01-01T00:00:00.000000+00:00', TENANT_A,
                  first['cylinder_id'])),
                (f'UPDATE {gc.CYLINDERS_TABLE} SET status=?'
                 ' WHERE tenant_id=? AND cylinder_id=?',
                 ('in_service', TENANT_A, first['cylinder_id'])),
                (f'UPDATE {gc.CYLINDERS_TABLE} SET status=?, revision=revision+1'
                 ' WHERE tenant_id=? AND cylinder_id=?',
                 ('quarantined', TENANT_A, sensitive['cylinder_id'])),
                (f'UPDATE {gc.EVENTS_TABLE} SET actor=? WHERE event_id=1',
                 ('Tampered',)),
                (f'DELETE FROM {gc.EVENTS_TABLE}', ()),
            ]
            for sql, params in raw_bad:
                with self.subTest(sql=sql, params=params):
                    with self.assertRaises(sqlite3.IntegrityError):
                        db.execute(sql, params)
        self.assertEqual(
            reopened.get_cylinder(
                TENANT_A, first['cylinder_id'], at=T0 + timedelta(hours=2)),
            retired)
        self.assertEqual(
            reopened.get_cylinder(
                TENANT_A, second['cylinder_id'], at=T0 + timedelta(hours=1)),
            quarantine)
        self.assertEqual(reopened.list_history(TENANT_A), history)

        source = Path(gc.__file__).read_text(encoding='utf-8')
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
        self.assertEqual(gc.STATUSES,
                         ('in_service', 'quarantined', 'retired'))
        self.assertEqual(gc.ACTIVE_STATUSES,
                         ('in_service', 'quarantined'))
        self.assertEqual(gc.LEGAL_TRANSITIONS, {
            'in_service': ('quarantined', 'retired'),
            'quarantined': ('in_service', 'retired'),
            'retired': (),
        })
        self.assertEqual(gc.EVENT_ACTIONS, ('created', 'status_changed'))
        self.assertEqual(gc.GROUP_BYS, ('site', 'gas_type', 'status'))
        self.assertEqual(gc.DUE_STATES,
                         ('inactive', 'not_due', 'due_soon', 'due_today',
                          'overdue'))
        self.assertEqual(gc.DEFAULT_WARNING_WINDOW_DAYS, 30)
        self.assertEqual(gc.MAX_WARNING_WINDOW_DAYS, 3650)
        self.assertEqual(gc.DEFAULT_MAX_CYLINDERS_PER_TENANT, 2000)
        self.assertEqual(gc.HARD_MAX_CYLINDERS_PER_TENANT, 5000)
        self.assertEqual(gc.MAX_LABEL_CHARS, 160)
        self.assertEqual(gc.MAX_LIST_LIMIT, 500)
        self.assertEqual(gc.MAX_LIST_OFFSET, 100000)
        self.assertIs(gc.GasCylinderRegistry, gc.PilotGasCylinderRegistry)
        self.assertIs(gc.PilotGasCylinderStore, gc.PilotGasCylinderRegistry)
        self.assertIs(gc.GasCylinderStore, gc.PilotGasCylinderRegistry)

    def test_determinism_no_external_calls_and_no_secret_storage(self):
        marker = Path(self.tmp.name) / 'synthetic-a427-target.txt'
        marker.write_text('SYNTHETIC-A427-NO-EXTERNAL-CALLS', encoding='utf-8')
        stdout = io.StringIO()
        stderr = io.StringIO()

        def run(store):
            first = self.create(
                store=store, cylinder_label='  Cyl-Det  ',
                site_label='Site-Det', gas_type_label='Inert',
                location_label='Bay-Det', test_due_date='2027-01-05',
                warning_window_days=30)
            second = self.create(
                store=store, cylinder_label='Cyl-Second',
                site_label='Site-Det', gas_type_label='Oxidizer',
                location_label='Bay-Det', test_due_date=TODAY,
                warning_window_days=15, actor=SECRET_TEXT)
            third = self.create(
                store=store, cylinder_label='Cyl-Third',
                site_label='Site-Det', gas_type_label='FuelGas',
                location_label='Bay-Det', test_due_date='2026-12-21',
                warning_window_days=30)
            quarantined = store.quarantine_cylinder(
                TENANT_A, second['cylinder_id'], actor=ACTOR_B,
                at=T0 + timedelta(minutes=1))
            return (
                first, second, third, quarantined,
                store.list_cylinders(TENANT_A),
                store.due_cylinders(TENANT_A),
                store.overdue_cylinders(TENANT_A),
                store.rollup_cylinders(TENANT_A, group_by='site'),
                store.site_rollup(TENANT_A),
                store.gas_type_rollup(TENANT_A),
                store.status_rollup(TENANT_A),
                store.list_history(TENANT_A),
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
            with gc.PilotGasCylinderRegistry(
                    ':memory:', now=lambda: T0,
                    id_generator=next_id_generator()) as one, \
                 gc.PilotGasCylinderRegistry(
                    ':memory:', now=lambda: T0,
                    id_generator=next_id_generator()) as two:
                result_one = run(one)
                result_two = run(two)
            self.assertEqual(result_one, result_two)
            self.assertEqual(
                result_one[0]['cylinder_id'], generated_id(1))
            self.assertEqual(
                result_one[1]['cylinder_id'], generated_id(2))
            self.assertEqual(
                result_one[2]['cylinder_id'], generated_id(3))
            self.assertEqual(result_one[0]['due_state'], 'due_soon')
            self.assertEqual(result_one[1]['due_state'], 'due_today')
            self.assertEqual(result_one[2]['due_state'], 'overdue')
            self.assertEqual(result_one[1]['created_by'], gc.REDACTED)
            self.assertEqual(result_one[3]['status'], 'quarantined')
            self.assertEqual(result_one[3]['created_by'], gc.REDACTED)
            self.assertEqual(result_one[3]['updated_by'], ACTOR_B)
            self.assertEqual(result_one[7], result_one[8])
            self.assertEqual(result_one[7]['total_cylinders'], 3)
            self.assertEqual(result_one[7]['in_warning_window_count'], 2)
            self.assertEqual(result_one[7]['overdue_count'], 1)
            self.assertEqual(result_one[7]['due_count'], 3)
            for record in result_one[:4]:
                self.assertTrue(record['caller_supplied_only'])
                self.assertFalse(record['inspection_performed'])
                self.assertFalse(record['hydrostatic_test_performed'])
                self.assertFalse(record['certification_claimed'])
                self.assertFalse(record['safety_compliance_claimed'])
                self.assertFalse(record['regulatory_compliance_claimed'])
                self.assertFalse(record['live_asset_feed'])
                self.assertEqual(record['external_calls'], 0)
                self.assertEqual(record['caller_supplied_notice'],
                                 gc.CALLER_SUPPLIED_NOTICE)
                self.assertEqual(record['record_source'],
                                 'caller_supplied_synthetic')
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
            'SYNTHETIC-A427-NO-EXTERNAL-CALLS')
        self.assertTrue(os.path.exists(marker))


if __name__ == '__main__':
    unittest.main()
