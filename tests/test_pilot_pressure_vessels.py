"""A412 deterministic synthetic tests for tenant pressure vessel registry.

Temp SQLite/in-memory fixtures and injected clocks only; no real pressure
vessels, inspections, certification, people, customers, contacts, prices,
secrets, network, email, provider, deployment or external calls. Covers tenant
pressure vessel records (asset/vessel-type/site/unit labels, positive bounded
design-pressure value, inspection-due date, warning window in days,
in-service/quarantined/retired lifecycle), inclusive deterministic due/overdue
flags, list/filter/pagination, due/overdue + history queries, deterministic
site/type/status rollups, strict tenant isolation, private storage, immutable/
no-delete triggers, clock/id/cap failure paths, deterministic equality and
caller-supplied/no-inspection-certification honesty flags.
"""
import ast
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import http.client
import io
import json
import math
import os
from pathlib import Path
from unittest.mock import patch
import smtplib
import socket
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline import pilot_pressure_vessels as pv

UTC = timezone.utc
T0 = datetime(2026, 12, 22, 8, 0, tzinfo=UTC)
TODAY = date(2026, 12, 22)
TENANT_A = 'ten_a412_alpha'
TENANT_B = 'ten_a412_beta'
ACTOR = 'synthetic-vessel-coordinator'
ACTOR_B = 'synthetic-vessel-supervisor'
SECRET_MARKER = 'SYNTHETIC-A412-SECRET-MARKER-6d1f'
SECRET_TEXT = 'token=' + SECRET_MARKER
EMAIL_FIXTURE = 'synthetic.person@example.test'
PHONE_FIXTURE = '+61 400 000 000'
URL_FIXTURE = 'https://example.test/synthetic'

VESSEL_KEYS = {
    'vessel_id', 'tenant_id', 'asset_label', 'vessel_type_label',
    'site_label', 'design_pressure_value', 'pressure_unit_label',
    'inspection_due_date', 'warning_days', 'status', 'is_in_service',
    'is_quarantined', 'is_retired', 'is_active', 'evaluated_at',
    'evaluated_date', 'days_until_due', 'is_in_warning_window',
    'is_due_soon', 'is_due_today', 'is_due', 'is_overdue', 'due_state',
    'created_at', 'created_by', 'updated_at', 'updated_by',
    'status_changed_at', 'quarantined_at', 'retired_at', 'revision',
    'record_source', 'caller_supplied_only', 'inspection_performed',
    'inspection_verified', 'real_certification_claimed',
    'regulatory_compliance_claimed', 'live_inspection_integration',
    'caller_supplied_notice', 'external_calls',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'vessel_id', 'action', 'actor', 'at', 'detail',
}


def iso(value):
    return value.astimezone(UTC).isoformat(timespec='microseconds')


def generated_id(number):
    return pv.VESSEL_ID_PREFIX + format(number, '024x')


def next_id_generator():
    counter = [0]

    def generate(prefix):
        counter[0] += 1
        return prefix + format(counter[0], '024x')

    return generate


class PilotPressureVesselTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'pressure-vessels.sqlite3'
        self.clock = [T0]
        self.store = pv.PilotPressureVesselRegistry(
            self.path, now=lambda: self.clock[0],
            id_generator=next_id_generator())
        self.addCleanup(self.store.close)

    def valid_kwargs(self, **overrides):
        kwargs = {
            'asset_label': 'Pressure-Vessel-01',
            'vessel_type_label': 'Air-Receiver',
            'site_label': 'Site-North',
            'design_pressure_value': '10.5',
            'pressure_unit_label': 'bar',
            'inspection_due_date': date(2027, 1, 5),
            'warning_days': 30,
            'actor': ACTOR,
            'at': None,
            'vessel_id': None,
        }
        kwargs.update(overrides)
        return kwargs

    def create(self, tenant=TENANT_A, store=None, **overrides):
        target = self.store if store is None else store
        return target.create_vessel(tenant, **self.valid_kwargs(**overrides))

    def expected_vessel(self, **overrides):
        values = {
            'vessel_id': generated_id(1),
            'tenant_id': TENANT_A,
            'asset_label': 'Pressure-Vessel-01',
            'vessel_type_label': 'Air-Receiver',
            'site_label': 'Site-North',
            'design_pressure_value': '10.5',
            'pressure_unit_label': 'bar',
            'inspection_due_date': '2027-01-05',
            'warning_days': 30,
            'status': 'in_service',
            'is_in_service': True,
            'is_quarantined': False,
            'is_retired': False,
            'is_active': True,
            'evaluated_at': iso(T0),
            'evaluated_date': '2026-12-22',
            'days_until_due': 14,
            'is_in_warning_window': True,
            'is_due_soon': True,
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
            'inspection_verified': False,
            'real_certification_claimed': False,
            'regulatory_compliance_claimed': False,
            'live_inspection_integration': False,
            'caller_supplied_notice': pv.CALLER_SUPPLIED_NOTICE,
            'external_calls': 0,
        }
        values.update(overrides)
        return values

    def test_create_exact_fields_due_states_and_validation(self):
        created = self.create(
            asset_label='  Pressure-Vessel-01  ',
            vessel_type_label='  Air-Receiver  ', site_label='  Site-North  ',
            design_pressure_value=Decimal('0010.500000'),
            pressure_unit_label='  bar  ', inspection_due_date='2027-01-05',
            actor='  synthetic-vessel-coordinator  ',
        )
        self.assertEqual(set(created), VESSEL_KEYS)
        expected = self.expected_vessel()
        self.assertEqual(created, expected)
        self.assertEqual(self.store.get_vessel(TENANT_A, created['vessel_id']),
                         expected)
        self.assertEqual(self.store.list_vessels(TENANT_A), {
            'items': [expected], 'count': 1,
            'evaluated_at': iso(T0), 'evaluated_date': '2026-12-22',
        })
        events = self.store.list_history(TENANT_A)
        self.assertEqual(len(events), 1)
        self.assertEqual(set(events[0]), EVENT_KEYS)
        self.assertEqual(events[0], {
            'event_id': 1,
            'tenant_id': TENANT_A,
            'vessel_id': generated_id(1),
            'action': 'created',
            'actor': ACTOR,
            'at': iso(T0),
            'detail': {
                'asset_label': 'Pressure-Vessel-01',
                'vessel_type_label': 'Air-Receiver',
                'site_label': 'Site-North',
                'design_pressure_value': '10.5',
                'pressure_unit_label': 'bar',
                'inspection_due_date': '2027-01-05',
                'warning_days': 30,
                'status': 'in_service',
                'revision': 1,
            },
        })

        # Deterministic due/overdue states and inclusive boundaries.
        due_today = self.create(
            asset_label='Due-Today', inspection_due_date=TODAY)
        due_tomorrow = self.create(
            asset_label='Due-Tomorrow', inspection_due_date='2026-12-23',
            warning_days=1)
        outside = self.create(
            asset_label='Just-Outside', inspection_due_date='2026-12-24',
            warning_days=1)
        boundary = self.create(
            asset_label='At-Warning-Exact', inspection_due_date='2027-01-21',
            warning_days=30)
        outside_warning = self.create(
            asset_label='Outside-Warning', inspection_due_date='2027-01-22',
            warning_days=30)
        overdue = self.create(
            asset_label='Overdue-One', inspection_due_date='2026-12-21',
            warning_days=30)
        zero_today = self.create(
            asset_label='Zero-Today', inspection_due_date=TODAY,
            warning_days=0)
        zero_tomorrow = self.create(
            asset_label='Zero-Tomorrow', inspection_due_date='2026-12-23',
            warning_days=0)
        self.assertEqual(due_today['days_until_due'], 0)
        self.assertTrue(due_today['is_due_today'])
        self.assertTrue(due_today['is_in_warning_window'])
        self.assertTrue(due_today['is_due_soon'])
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

        # Pressure canonicalization, default warning window and redaction.
        canonical = self.create(
            asset_label='Canonical-Pressure',
            design_pressure_value=Decimal('0012.500000'),
            pressure_unit_label='  psi  ', inspection_due_date=TODAY,
            warning_days=15)
        self.assertEqual(canonical['design_pressure_value'], '12.5')
        self.assertEqual(canonical['pressure_unit_label'], 'psi')
        self.assertEqual(canonical['warning_days'], 15)
        as_float = self.create(
            asset_label='Float-Pressure', design_pressure_value=12.5,
            inspection_due_date=TODAY, warning_days=15)
        self.assertEqual(as_float['design_pressure_value'], '12.5')
        as_int = self.create(
            asset_label='Int-Pressure', design_pressure_value=10,
            inspection_due_date=TODAY, warning_days=15)
        self.assertEqual(as_int['design_pressure_value'], '10')
        default_window = self.store.create_vessel(
            TENANT_A, asset_label='Default-Warning',
            vessel_type_label='Air-Receiver', site_label='Site-North',
            design_pressure_value='10.5', pressure_unit_label='bar',
            inspection_due_date=TODAY)
        self.assertEqual(default_window['warning_days'], 30)
        default_actor = self.create(
            asset_label='Default-Actor', actor=None)
        self.assertEqual(default_actor['created_by'], 'system')
        sensitive = self.create(
            asset_label='Sensitive-Actor', actor=SECRET_TEXT)
        self.assertEqual(sensitive['created_by'], pv.REDACTED)
        pii_actor = self.create(
            asset_label='PII-Actor', actor=EMAIL_FIXTURE)
        self.assertEqual(pii_actor['created_by'], pv.REDACTED)
        phone_actor = self.create(
            asset_label='Phone-Actor', actor=PHONE_FIXTURE)
        self.assertEqual(phone_actor['created_by'], pv.REDACTED)

        # Explicit deterministic id and duplicate asset/id conflicts.
        explicit_id = pv.VESSEL_ID_PREFIX + 'a' * 24
        explicit = self.create(
            asset_label='Explicit-Asset', vessel_id=explicit_id)
        self.assertEqual(explicit['vessel_id'], explicit_id)
        before = self.store.list_vessels(TENANT_A, limit=500)
        before_events = self.store.list_history(TENANT_A, limit=500)
        with self.assertRaises(pv.PressureVesselConflictError) as caught:
            self.create(asset_label='  pressure-vessel-01  ')
        self.assertEqual(str(caught.exception),
                         'Pressure vessel already exists')
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(caught.exception.code, 'pressure_vessel_conflict')
        with self.assertRaises(pv.PressureVesselConflictError):
            self.create(asset_label='Different-Asset', vessel_id=explicit_id)
        self.assertEqual(self.store.list_vessels(TENANT_A, limit=500), before)
        self.assertEqual(self.store.list_history(TENANT_A, limit=500),
                         before_events)

        base_count = len(before['items'])
        base_events = self.store.list_history(TENANT_A, limit=500)
        invalid_tenants = ('', '   ', ' bad', 'bad tenant', 'x' * 201,
                           None, 123, SECRET_TEXT, EMAIL_FIXTURE,
                           PHONE_FIXTURE)
        for tenant in invalid_tenants:
            with self.subTest(tenant=tenant):
                with self.assertRaises(pv.PressureVesselValidationError) as caught:
                    self.store.create_vessel(tenant, **self.valid_kwargs())
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        invalid_cases = [
            {'asset_label': ''}, {'asset_label': '   '},
            {'asset_label': None}, {'asset_label': 123},
            {'asset_label': 'bad\nlabel'}, {'asset_label': 'a' * 161},
            {'asset_label': SECRET_TEXT}, {'asset_label': EMAIL_FIXTURE},
            {'asset_label': PHONE_FIXTURE}, {'asset_label': URL_FIXTURE},
            {'vessel_type_label': ''}, {'vessel_type_label': 'bad\tlabel'},
            {'vessel_type_label': 'v' * 161},
            {'vessel_type_label': SECRET_TEXT},
            {'vessel_type_label': EMAIL_FIXTURE},
            {'site_label': ''}, {'site_label': 'bad\nsite'},
            {'site_label': 's' * 161}, {'site_label': SECRET_TEXT},
            {'site_label': PHONE_FIXTURE},
            {'design_pressure_value': None}, {'design_pressure_value': True},
            {'design_pressure_value': 0}, {'design_pressure_value': '0'},
            {'design_pressure_value': -1}, {'design_pressure_value': '-1'},
            {'design_pressure_value': '1e2'},
            {'design_pressure_value': ' 1'},
            {'design_pressure_value': '1.1234567'},
            {'design_pressure_value': '1000000000.000001'},
            {'design_pressure_value': float('nan')},
            {'design_pressure_value': float('inf')},
            {'design_pressure_value': 10 ** 400},
            {'design_pressure_value': SECRET_TEXT},
            {'pressure_unit_label': ''}, {'pressure_unit_label': '   '},
            {'pressure_unit_label': 123}, {'pressure_unit_label': 'u' * 41},
            {'pressure_unit_label': 'bad\nunit'},
            {'pressure_unit_label': SECRET_TEXT},
            {'pressure_unit_label': EMAIL_FIXTURE},
            {'pressure_unit_label': PHONE_FIXTURE},
            {'pressure_unit_label': URL_FIXTURE},
            {'inspection_due_date': None}, {'inspection_due_date': True},
            {'inspection_due_date': datetime(2026, 12, 22, 8, 0)},
            {'inspection_due_date': '2026-12-22T00:00:00Z'},
            {'inspection_due_date': ' 2026-12-22'},
            {'inspection_due_date': '2026-2-3'},
            {'inspection_due_date': '2026-02-30'},
            {'inspection_due_date': '22-12-2026'},
            {'inspection_due_date': SECRET_TEXT},
            {'inspection_due_date': 123},
            {'warning_days': -1}, {'warning_days': 3651},
            {'warning_days': True}, {'warning_days': 1.5},
            {'warning_days': '30'}, {'warning_days': None},
            {'warning_days': SECRET_TEXT},
            {'actor': ''}, {'actor': '  '}, {'actor': 123},
            {'actor': 'a' * 255}, {'actor': 'bad\nactor'},
            {'at': 'bad'}, {'at': datetime(2026, 12, 22, 8, 0)},
            {'at': True}, {'at': date(2026, 12, 22)},
            {'at': float('nan')}, {'at': SECRET_TEXT},
            {'vessel_id': 'bad'},
            {'vessel_id': pv.VESSEL_ID_PREFIX + 'A' * 24},
            {'vessel_id': pv.VESSEL_ID_PREFIX + 'a' * 23},
            {'vessel_id': 123}, {'vessel_id': SECRET_TEXT},
        ]
        for overrides in invalid_cases:
            with self.subTest(overrides=overrides):
                with self.assertRaises(pv.PressureVesselValidationError) as caught:
                    self.create(**overrides)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for extra_key, extra_value in (
            ('email', EMAIL_FIXTURE), ('price', 10),
            ('serial_number', 'synthetic-serial'),
            ('certificate', 'synthetic-cert'), ('inspector', 'Synthetic'),
            ('regulator', 'Synthetic-Regulator'),
            ('customer', 'Synthetic-Customer'), ('notes', SECRET_TEXT),
        ):
            with self.subTest(extra_key=extra_key):
                kwargs = self.valid_kwargs()
                kwargs[extra_key] = extra_value
                with self.assertRaises(pv.PressureVesselValidationError) as caught:
                    self.store.create_vessel(TENANT_A, **kwargs)
                self.assertEqual(str(caught.exception),
                                 'Unsupported fields are not accepted')
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(
            len(self.store.list_vessels(TENANT_A, limit=500)['items']),
            base_count)
        self.assertEqual(
            self.store.list_history(TENANT_A, limit=500), base_events)

    def test_status_lifecycle_idempotency_aliases_and_history(self):
        first = self.create(asset_label='Lifecycle-One')
        t1 = T0 + timedelta(hours=1)
        quarantined = self.store.quarantine_vessel(
            TENANT_A, first['vessel_id'], actor=ACTOR_B, at=t1)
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
            'vessel_id': first['vessel_id'], 'action': 'status_changed',
            'actor': ACTOR_B, 'at': iso(t1),
            'detail': {'from_status': 'in_service',
                       'to_status': 'quarantined', 'revision': 2},
        })

        # Same-status no-op has no event/revision/timestamp churn.
        t2 = T0 + timedelta(hours=2)
        noop = self.store.set_status(
            TENANT_A, first['vessel_id'], 'quarantined', actor=ACTOR, at=t2)
        self.assertEqual(noop['revision'], 2)
        self.assertEqual(noop['updated_by'], ACTOR_B)
        self.assertEqual(noop['updated_at'], iso(t1))
        self.assertEqual(noop['status_changed_at'], iso(t1))
        self.assertEqual(noop['quarantined_at'], iso(t1))
        self.assertEqual(len(self.store.list_history(TENANT_A)), 2)

        reinstated = self.store.reinstate_vessel(
            TENANT_A, first['vessel_id'], actor=ACTOR, at=t2)
        self.assertEqual(reinstated['status'], 'in_service')
        self.assertTrue(reinstated['is_in_service'])
        self.assertEqual(reinstated['revision'], 3)
        self.assertEqual(reinstated['quarantined_at'], iso(t1))
        self.assertIsNone(reinstated['retired_at'])
        self.assertEqual(reinstated['updated_by'], ACTOR)
        self.assertEqual(reinstated['updated_at'], iso(t2))

        t3 = T0 + timedelta(hours=3)
        retired = self.store.retire_vessel(
            TENANT_A, first['vessel_id'], actor=ACTOR_B, at=t3)
        self.assertEqual(retired['status'], 'retired')
        self.assertTrue(retired['is_retired'])
        self.assertFalse(retired['is_active'])
        self.assertEqual(retired['revision'], 4)
        self.assertEqual(retired['quarantined_at'], iso(t1))
        self.assertEqual(retired['retired_at'], iso(t3))
        self.assertFalse(retired['is_in_warning_window'])
        self.assertFalse(retired['is_due_soon'])
        self.assertFalse(retired['is_due_today'])
        self.assertFalse(retired['is_due'])
        self.assertFalse(retired['is_overdue'])
        self.assertEqual(retired['due_state'], 'inactive')
        self.assertEqual(retired['days_until_due'], 14)
        self.assertEqual(len(self.store.list_history(TENANT_A)), 4)

        # Retired is terminal; same status remains a no-op.
        same_retired = self.store.set_status(
            TENANT_A, first['vessel_id'], 'retired',
            actor=ACTOR, at=T0 + timedelta(hours=4))
        self.assertEqual(same_retired['revision'], 4)
        self.assertEqual(same_retired['updated_by'], ACTOR_B)
        self.assertEqual(len(self.store.list_history(TENANT_A)), 4)
        for target in ('in_service', 'quarantined'):
            with self.assertRaises(pv.PressureVesselStateError) as caught:
                self.store.set_status(
                    TENANT_A, first['vessel_id'], target,
                    at=T0 + timedelta(hours=5))
            self.assertEqual(str(caught.exception),
                             'Retired pressure vessel cannot change status')
            self.assertEqual(caught.exception.status, 409)
            self.assertEqual(caught.exception.code,
                             'pressure_vessel_state_error')
        self.assertEqual(
            self.store.get_vessel(
                TENANT_A, first['vessel_id'], at=T0 + timedelta(hours=3)),
            retired)

        # Direct quarantine -> retired preserves both timestamps.
        second = self.create(asset_label='Lifecycle-Two')
        self.store.quarantine_vessel(
            TENANT_A, second['vessel_id'], actor=ACTOR_B, at=t1)
        second_retired = self.store.set_status(
            TENANT_A, second['vessel_id'], 'retired', actor=ACTOR, at=t2)
        self.assertEqual(second_retired['revision'], 3)
        self.assertEqual(second_retired['quarantined_at'], iso(t1))
        self.assertEqual(second_retired['retired_at'], iso(t2))
        self.assertEqual(second_retired['status'], 'retired')

        # Return-to-service alias on a third vessel.
        third = self.create(asset_label='Lifecycle-Three')
        self.store.set_status(
            TENANT_A, third['vessel_id'], 'quarantined', at=t1)
        third_active = self.store.return_to_service(
            TENANT_A, third['vessel_id'], actor=ACTOR_B, at=t2)
        self.assertEqual(third_active['status'], 'in_service')
        self.assertEqual(third_active['quarantined_at'], iso(t1))
        self.assertIsNone(third_active['retired_at'])
        self.assertEqual(third_active['revision'], 3)

        with self.assertRaises(pv.PressureVesselValidationError):
            self.store.set_status(TENANT_A, third['vessel_id'], 'broken')
        missing = pv.VESSEL_ID_PREFIX + 'f' * 24
        for action in (
            lambda: self.store.set_status(TENANT_A, missing, 'quarantined'),
            lambda: self.store.quarantine_vessel(TENANT_A, missing),
            lambda: self.store.reinstate_vessel(TENANT_A, missing),
            lambda: self.store.retire_vessel(TENANT_A, missing),
        ):
            with self.assertRaises(pv.PressureVesselNotFoundError) as caught:
                action()
            self.assertEqual(str(caught.exception),
                             'Pressure vessel not found')
            self.assertEqual(caught.exception.status, 404)
        self.assertIsNone(self.store.get_vessel(TENANT_A, missing))

        history = self.store.list_history(TENANT_A)
        self.assertEqual([event['event_id'] for event in history],
                         list(range(1, 11)))
        self.assertEqual(
            len(self.store.list_history(TENANT_A, action='created')), 3)
        self.assertEqual(
            len(self.store.list_history(TENANT_A, action='status_changed')), 7)
        self.assertEqual(
            len(self.store.list_history(
                TENANT_A, vessel_id=first['vessel_id'])), 4)
        self.assertEqual(
            [event['event_id'] for event in self.store.list_history(
                TENANT_A, limit=2, offset=1)], [2, 3])
        self.assertEqual(self.store.list_history(TENANT_A, limit=2, offset=10),
                         [])
        self.assertEqual(self.store.list_events(TENANT_A), history)
        self.assertEqual(self.store.list_audit(TENANT_A), history)
        self.assertEqual(self.store.vessel_history(TENANT_A), history)

    def test_list_filters_due_overdue_queries_pagination_and_validation(self):
        v1 = self.create(
            asset_label='List-V1', vessel_type_label='Horizontal',
            site_label='Site-A', inspection_due_date='2027-01-05',
            at=T0)
        v2 = self.create(
            asset_label='List-V2', vessel_type_label='Vertical',
            site_label='Site-A', inspection_due_date=TODAY,
            at=T0 + timedelta(minutes=1))
        v3 = self.create(
            asset_label='List-V3', vessel_type_label='Horizontal',
            site_label='Site-B', inspection_due_date='2026-12-21',
            at=T0 + timedelta(minutes=2))
        v4 = self.create(
            asset_label='List-V4', vessel_type_label='Vertical',
            site_label='Site-B', inspection_due_date='2026-12-20',
            at=T0 + timedelta(minutes=3))
        self.store.retire_vessel(
            TENANT_A, v4['vessel_id'], actor=ACTOR_B,
            at=T0 + timedelta(minutes=4))
        v5 = self.create(
            asset_label='List-V5', vessel_type_label='Spherical',
            site_label='Site-A', inspection_due_date='2027-01-21',
            at=T0 + timedelta(minutes=4))
        v5_q = self.store.quarantine_vessel(
            TENANT_A, v5['vessel_id'], actor=ACTOR_B,
            at=T0 + timedelta(minutes=5))
        v6 = self.create(
            asset_label='List-V6', vessel_type_label='Vertical',
            site_label='Site-C', inspection_due_date='2027-01-22',
            at=T0 + timedelta(minutes=5))
        v7 = self.create(
            asset_label='List-V7', vessel_type_label='Horizontal',
            site_label='Site-A', inspection_due_date='2026-12-19',
            at=T0 + timedelta(minutes=6))
        self.store.retire_vessel(
            TENANT_A, v7['vessel_id'], actor=ACTOR_B,
            at=T0 + timedelta(minutes=7))

        def ids(result):
            return [item['vessel_id'] for item in result['items']]

        all_vessels = self.store.list_vessels(TENANT_A)
        self.assertEqual(ids(all_vessels), [
            v7['vessel_id'], v6['vessel_id'], v5['vessel_id'],
            v4['vessel_id'], v3['vessel_id'], v2['vessel_id'],
            v1['vessel_id'],
        ])
        self.assertEqual(all_vessels['count'], 7)
        self.assertEqual(all_vessels['evaluated_at'], iso(T0))
        self.assertEqual(all_vessels['evaluated_date'], '2026-12-22')
        self.assertEqual(
            ids(self.store.list_vessels(TENANT_A, status='in_service')),
            [v6['vessel_id'], v3['vessel_id'], v2['vessel_id'],
             v1['vessel_id']])
        self.assertEqual(
            ids(self.store.list_vessels(TENANT_A, status='quarantined')),
            [v5['vessel_id']])
        self.assertEqual(
            ids(self.store.list_vessels(TENANT_A, status='retired')),
            [v7['vessel_id'], v4['vessel_id']])
        self.assertEqual(
            ids(self.store.list_vessels(
                TENANT_A, vessel_type_label='  vertical  ')),
            [v6['vessel_id'], v4['vessel_id'], v2['vessel_id']])
        self.assertEqual(
            ids(self.store.list_vessels(TENANT_A, site_label='site-a')),
            [v7['vessel_id'], v5['vessel_id'], v2['vessel_id'],
             v1['vessel_id']])
        self.assertEqual(
            ids(self.store.list_vessels(
                TENANT_A, site_label='Site-B',
                vessel_type_label='Vertical')),
            [v4['vessel_id']])
        self.assertEqual(
            ids(self.store.list_vessels(TENANT_A, due=True)),
            [v5['vessel_id'], v3['vessel_id'], v2['vessel_id'],
             v1['vessel_id']])
        self.assertEqual(
            ids(self.store.list_vessels(TENANT_A, due=False)),
            [v7['vessel_id'], v6['vessel_id'], v4['vessel_id']])
        self.assertEqual(
            ids(self.store.list_vessels(TENANT_A, overdue=True)),
            [v3['vessel_id']])
        self.assertEqual(
            ids(self.store.list_vessels(
                TENANT_A, due=True, overdue=False)),
            [v5['vessel_id'], v2['vessel_id'], v1['vessel_id']])
        self.assertEqual(
            ids(self.store.list_vessels(TENANT_A, limit=2)),
            [v7['vessel_id'], v6['vessel_id']])
        self.assertEqual(
            ids(self.store.list_vessels(TENANT_A, limit=2, offset=2)),
            [v5['vessel_id'], v4['vessel_id']])
        self.assertEqual(
            ids(self.store.list_vessels(TENANT_A, limit=2, offset=6)),
            [v1['vessel_id']])
        self.assertEqual(
            self.store.list_vessels(TENANT_A, limit=2, offset=7),
            {'items': [], 'count': 0, 'evaluated_at': iso(T0),
             'evaluated_date': '2026-12-22'})
        self.assertEqual(
            self.store.get_vessel(
                TENANT_A, v5['vessel_id'], at=T0 + timedelta(minutes=5)),
            v5_q)

        due = self.store.list_due_vessels(TENANT_A)
        self.assertEqual(ids(due), [
            v3['vessel_id'], v2['vessel_id'], v1['vessel_id'],
            v5['vessel_id'],
        ])
        self.assertEqual(due['count'], 4)
        self.assertEqual(
            ids(self.store.list_due_vessels(
                TENANT_A, include_overdue=False)),
            [v2['vessel_id'], v1['vessel_id'], v5['vessel_id']])
        self.assertEqual(
            ids(self.store.list_due_vessels(
                TENANT_A, site_label='Site-A', include_overdue=False)),
            [v2['vessel_id'], v1['vessel_id'], v5['vessel_id']])
        self.assertEqual(
            ids(self.store.list_due_vessels(
                TENANT_A, vessel_type_label='Horizontal')),
            [v3['vessel_id'], v1['vessel_id']])
        self.assertEqual(
            ids(self.store.list_due_vessels(
                TENANT_A, status='quarantined')),
            [v5['vessel_id']])
        self.assertEqual(
            ids(self.store.list_due_vessels(
                TENANT_A, limit=2, offset=1)),
            [v2['vessel_id'], v1['vessel_id']])
        self.assertEqual(
            ids(self.store.list_overdue_vessels(TENANT_A)),
            [v3['vessel_id']])
        self.assertEqual(
            ids(self.store.list_overdue_vessels(
                TENANT_A, site_label='Site-B')),
            [v3['vessel_id']])
        self.assertEqual(
            self.store.list_overdue_vessels(TENANT_A, limit=1, offset=1),
            {'items': [], 'count': 0, 'evaluated_at': iso(T0),
             'evaluated_date': '2026-12-22'})
        self.assertEqual(self.store.due_vessels(TENANT_A), due)
        self.assertEqual(self.store.inspection_due(TENANT_A), due)
        self.assertEqual(
            self.store.overdue_vessels(TENANT_A),
            self.store.list_overdue_vessels(TENANT_A))

        for kwargs in (
            {'status': 'broken'}, {'status': SECRET_TEXT},
            {'due': 'yes'}, {'due': 1}, {'overdue': 'no'}, {'overdue': 0},
            {'vessel_type_label': ''}, {'vessel_type_label': SECRET_TEXT},
            {'site_label': '   '}, {'site_label': EMAIL_FIXTURE},
            {'limit': 0}, {'limit': 501}, {'limit': True},
            {'limit': '2'}, {'offset': -1}, {'offset': 100001},
            {'offset': True}, {'offset': '0'},
        ):
            with self.subTest(api='list', kwargs=kwargs):
                with self.assertRaises(pv.PressureVesselValidationError) as caught:
                    self.store.list_vessels(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for kwargs in (
            {'include_overdue': 'yes'}, {'include_overdue': 1},
            {'status': 'broken'}, {'status': SECRET_TEXT},
            {'vessel_type_label': SECRET_TEXT},
            {'site_label': PHONE_FIXTURE}, {'limit': 0}, {'limit': 501},
            {'offset': -1}, {'offset': 100001},
        ):
            with self.subTest(api='due', kwargs=kwargs):
                with self.assertRaises(pv.PressureVesselValidationError) as caught:
                    self.store.list_due_vessels(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for kwargs in (
            {'status': 'broken'}, {'vessel_type_label': SECRET_TEXT},
            {'site_label': EMAIL_FIXTURE}, {'limit': 0}, {'offset': -1},
        ):
            with self.subTest(api='overdue', kwargs=kwargs):
                with self.assertRaises(pv.PressureVesselValidationError) as caught:
                    self.store.list_overdue_vessels(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))

    def test_rollups_site_type_status_due_and_validation(self):
        a1 = self.create(
            asset_label='Roll-A1', vessel_type_label='Horizontal',
            site_label='Site-A', inspection_due_date='2027-01-05')
        a2 = self.create(
            asset_label='Roll-A2', vessel_type_label='Vertical',
            site_label='Site-A', inspection_due_date=TODAY)
        b1 = self.create(
            asset_label='Roll-B1', vessel_type_label='Horizontal',
            site_label='Site-B', inspection_due_date='2026-12-21')
        b2 = self.create(
            asset_label='Roll-B2', vessel_type_label='Vertical',
            site_label='Site-B', inspection_due_date='2026-12-20')
        self.store.retire_vessel(
            TENANT_A, b2['vessel_id'], actor=ACTOR_B,
            at=T0 + timedelta(minutes=1))
        a3 = self.create(
            asset_label='Roll-A3', vessel_type_label='Spherical',
            site_label='Site-A', inspection_due_date='2027-01-21')
        self.store.quarantine_vessel(
            TENANT_A, a3['vessel_id'], actor=ACTOR_B,
            at=T0 + timedelta(minutes=2))
        c1 = self.create(
            asset_label='Roll-C1', vessel_type_label='Vertical',
            site_label='Site-C', inspection_due_date='2027-01-22')

        site = self.store.rollup_vessels(TENANT_A, group_by='site')
        self.assertEqual(site, {
            'tenant_id': TENANT_A,
            'evaluated_at': iso(T0),
            'evaluated_date': '2026-12-22',
            'group_by': 'site',
            'groups': [
                {'group_key': 'site-a', 'label': 'Site-A',
                 'vessel_count': 3, 'in_service_count': 2,
                 'quarantined_count': 1, 'retired_count': 0,
                 'in_warning_window_count': 3, 'due_count': 3,
                 'overdue_count': 0},
                {'group_key': 'site-b', 'label': 'Site-B',
                 'vessel_count': 2, 'in_service_count': 1,
                 'quarantined_count': 0, 'retired_count': 1,
                 'in_warning_window_count': 0, 'due_count': 1,
                 'overdue_count': 1},
                {'group_key': 'site-c', 'label': 'Site-C',
                 'vessel_count': 1, 'in_service_count': 1,
                 'quarantined_count': 0, 'retired_count': 0,
                 'in_warning_window_count': 0, 'due_count': 0,
                 'overdue_count': 0},
            ],
            'group_count': 3,
            'total_vessels': 6,
            'in_service_count': 4,
            'quarantined_count': 1,
            'retired_count': 1,
            'in_warning_window_count': 3,
            'due_count': 4,
            'overdue_count': 1,
        })
        self.assertEqual(self.store.site_rollup(TENANT_A), site)
        type_result = self.store.type_rollup(TENANT_A)
        self.assertEqual(
            [(g['group_key'], g['label'], g['vessel_count'],
              g['in_service_count'], g['quarantined_count'],
              g['retired_count'], g['in_warning_window_count'],
              g['due_count'], g['overdue_count'])
             for g in type_result['groups']],
            [('horizontal', 'Horizontal', 2, 2, 0, 0, 1, 2, 1),
             ('spherical', 'Spherical', 1, 0, 1, 0, 1, 1, 0),
             ('vertical', 'Vertical', 3, 2, 0, 1, 1, 1, 0)])
        self.assertEqual(type_result['total_vessels'], 6)
        self.assertEqual(type_result['group_count'], 3)
        self.assertEqual(self.store.vessel_type_rollup(TENANT_A), type_result)
        status = self.store.status_rollup(TENANT_A)
        self.assertEqual(
            [(g['group_key'], g['label'], g['vessel_count'],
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
        self.assertEqual(filtered_site['total_vessels'], 3)
        self.assertEqual(filtered_site['due_count'], 3)
        filtered_type = self.store.type_rollup(
            TENANT_A, status='in_service', due=True)
        self.assertEqual(
            [(g['group_key'], g['vessel_count'], g['in_service_count'],
              g['in_warning_window_count'], g['due_count'],
              g['overdue_count']) for g in filtered_type['groups']],
            [('horizontal', 2, 2, 1, 2, 1),
             ('vertical', 1, 1, 1, 1, 0)])
        self.assertEqual(filtered_type['total_vessels'], 3)
        not_due = self.store.rollup_vessels(TENANT_A, due=False)
        self.assertEqual(
            [(g['group_key'], g['vessel_count'], g['in_service_count'],
              g['quarantined_count'], g['retired_count'],
              g['in_warning_window_count'], g['due_count'],
              g['overdue_count']) for g in not_due['groups']],
            [('site-b', 1, 0, 0, 1, 0, 0, 0),
             ('site-c', 1, 1, 0, 0, 0, 0, 0)])
        self.assertEqual(not_due['total_vessels'], 2)
        overdue = self.store.rollup_vessels(
            TENANT_A, group_by='site', overdue=True)
        self.assertEqual(
            [(g['group_key'], g['vessel_count'], g['in_service_count'],
              g['due_count'], g['overdue_count'])
             for g in overdue['groups']],
            [('site-b', 1, 1, 1, 1)])
        empty = self.store.rollup_vessels(
            TENANT_A, site_label='Site-Z')
        self.assertEqual(empty, {
            'tenant_id': TENANT_A,
            'evaluated_at': iso(T0),
            'evaluated_date': '2026-12-22',
            'group_by': 'site',
            'groups': [],
            'group_count': 0,
            'total_vessels': 0,
            'in_service_count': 0,
            'quarantined_count': 0,
            'retired_count': 0,
            'in_warning_window_count': 0,
            'due_count': 0,
            'overdue_count': 0,
        })
        for kwargs in (
            {'group_by': 'type'}, {'group_by': 'equipment_type'},
            {'group_by': None}, {'group_by': SECRET_TEXT},
            {'status': 'broken'}, {'status': SECRET_TEXT},
            {'due': 'yes'}, {'due': 1}, {'overdue': 'no'}, {'overdue': 0},
            {'vessel_type_label': SECRET_TEXT},
            {'site_label': PHONE_FIXTURE}, {'site_label': ''},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(pv.PressureVesselValidationError) as caught:
                    self.store.rollup_vessels(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))

    def test_strict_tenant_isolation_same_ids_labels_status_and_events(self):
        shared_id = pv.VESSEL_ID_PREFIX + 'a' * 24
        b_only_id = pv.VESSEL_ID_PREFIX + 'b' * 24
        shared_kwargs = dict(
            asset_label='Shared-Asset', vessel_type_label='Shared-Type',
            site_label='Shared-Site', design_pressure_value='10.5',
            pressure_unit_label='bar', inspection_due_date='2027-01-05',
            warning_days=30, at=T0)
        a = self.store.create_vessel(
            TENANT_A, actor=ACTOR, vessel_id=shared_id, **shared_kwargs)
        b = self.store.create_vessel(
            TENANT_B, actor=ACTOR_B, vessel_id=shared_id, **shared_kwargs)
        b_only = self.store.create_vessel(
            TENANT_B, asset_label='B-Only', vessel_type_label='B-Type',
            site_label='B-Site', design_pressure_value='5',
            pressure_unit_label='psi', inspection_due_date=TODAY,
            warning_days=0, actor=ACTOR_B, at=T0,
            vessel_id=b_only_id)
        self.assertEqual(a['tenant_id'], TENANT_A)
        self.assertEqual(b['tenant_id'], TENANT_B)
        self.assertEqual(a['vessel_id'], b['vessel_id'])
        self.assertEqual(a['status'], 'in_service')
        self.assertEqual(b['status'], 'in_service')
        self.assertEqual(self.store.get_vessel(TENANT_A, shared_id), a)
        self.assertEqual(self.store.get_vessel(TENANT_B, shared_id), b)
        self.assertEqual(self.store.get_vessel(TENANT_B, b_only_id), b_only)
        self.assertIsNone(self.store.get_vessel(TENANT_A, b_only_id))
        self.assertIsNone(self.store.get_vessel(
            TENANT_A, pv.VESSEL_ID_PREFIX + 'f' * 24))
        a_q = self.store.quarantine_vessel(
            TENANT_A, shared_id, actor=ACTOR_B, at=T0 + timedelta(hours=1))
        b_r = self.store.retire_vessel(
            TENANT_B, shared_id, actor=ACTOR, at=T0 + timedelta(hours=2))
        self.assertEqual(a_q['status'], 'quarantined')
        self.assertEqual(b_r['status'], 'retired')
        self.assertEqual(
            self.store.get_vessel(
                TENANT_A, shared_id, at=T0 + timedelta(hours=1)), a_q)
        self.assertEqual(
            self.store.get_vessel(
                TENANT_B, shared_id, at=T0 + timedelta(hours=2)), b_r)
        self.assertEqual(
            [item['vessel_id'] for item in self.store.list_vessels(
                TENANT_A)['items']], [shared_id])
        self.assertEqual(
            [item['vessel_id'] for item in self.store.list_vessels(
                TENANT_B)['items']], [shared_id, b_only_id])
        self.assertEqual(
            [item['vessel_id'] for item in self.store.list_due_vessels(
                TENANT_A)['items']], [shared_id])
        self.assertEqual(
            [item['vessel_id'] for item in self.store.list_due_vessels(
                TENANT_B)['items']], [b_only_id])
        self.assertEqual(self.store.list_overdue_vessels(TENANT_B)['items'],
                         [])
        self.assertEqual(self.store.list_vessels(
            TENANT_A, site_label='B-Site'), {
                'items': [], 'count': 0, 'evaluated_at': iso(T0),
                'evaluated_date': '2026-12-22'})
        summary_a = self.store.site_rollup(TENANT_A)
        self.assertEqual(summary_a['total_vessels'], 1)
        self.assertEqual(summary_a['in_service_count'], 0)
        self.assertEqual(summary_a['quarantined_count'], 1)
        self.assertEqual(summary_a['due_count'], 1)
        summary_b = self.store.site_rollup(TENANT_B)
        self.assertEqual(summary_b['total_vessels'], 2)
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
        self.assertEqual(self.store.list_history(TENANT_A, vessel_id=shared_id),
                         events_a)
        self.assertEqual(self.store.list_history(TENANT_B, vessel_id=shared_id),
                         [events_b[0], events_b[2]])
        self.assertEqual(self.store.list_history(
            TENANT_A, vessel_id=b_only_id), [])
        with self.assertRaises(pv.PressureVesselConflictError):
            self.store.create_vessel(
                TENANT_A, asset_label='Shared-Asset',
                vessel_type_label='Shared-Type', site_label='Shared-Site',
                design_pressure_value='10.5', pressure_unit_label='bar',
                inspection_due_date='2027-01-05', warning_days=30,
                at=T0)
        self.assertEqual(
            self.store.get_vessel(
                TENANT_A, shared_id, at=T0 + timedelta(hours=1)), a_q)
        self.assertEqual(
            self.store.get_vessel(
                TENANT_B, shared_id, at=T0 + timedelta(hours=2)), b_r)

    def test_clock_quota_id_generator_paths_closed_and_concurrency(self):
        for kwargs in (
            {'now': 'not-callable'}, {'id_generator': 'not-callable'},
            {'max_vessels_per_tenant': 0},
            {'max_vessels_per_tenant': 5001},
            {'max_vessels_per_tenant': True},
            {'max_vessels_per_tenant': '10'},
            {'max_vessels_per_tenant': None},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(pv.PressureVesselValidationError):
                    pv.PilotPressureVesselRegistry(':memory:', **kwargs)

        for clock_value in (
            T0, iso(T0), '2026-12-22T08:00:00Z', T0.timestamp(),
        ):
            with self.subTest(clock_value=clock_value):
                with pv.PilotPressureVesselRegistry(
                        ':memory:', now=lambda value=clock_value: value,
                        id_generator=next_id_generator()) as clock_store:
                    made = self.create(store=clock_store)
                    self.assertEqual(made['created_at'], iso(T0))
                    self.assertEqual(made['evaluated_at'], iso(T0))
                    self.assertEqual(
                        clock_store.list_history(TENANT_A)[0]['at'], iso(T0))
        with pv.PilotPressureVesselRegistry(
                ':memory:', now=lambda: T0,
                id_generator=next_id_generator()) as at_store:
            aware = self.create(
                store=at_store, asset_label='At-Datetime',
                at=T0 + timedelta(hours=2))
            offset_iso = self.create(
                store=at_store, asset_label='At-Offset',
                at='2026-12-22T12:30:00+02:00')
            epoch = self.create(
                store=at_store, asset_label='At-Epoch',
                at=datetime(2026, 12, 22, 11, 0, tzinfo=UTC).timestamp())
            self.assertEqual(aware['created_at'], iso(T0 + timedelta(hours=2)))
            self.assertEqual(offset_iso['created_at'],
                             iso(datetime(2026, 12, 22, 10, 30, tzinfo=UTC)))
            self.assertEqual(epoch['created_at'],
                             iso(datetime(2026, 12, 22, 11, 0, tzinfo=UTC)))
            timezone_boundary = self.create(
                store=at_store, asset_label='At-Timezone',
                inspection_due_date='2026-12-22',
                at='2026-12-23T00:30:00+10:00')
            self.assertEqual(timezone_boundary['evaluated_date'],
                             '2026-12-22')
            self.assertTrue(timezone_boundary['is_due_today'])

        bad_clock = pv.PilotPressureVesselRegistry(
            ':memory:', now=lambda: (_ for _ in ()).throw(
                RuntimeError(SECRET_TEXT)))
        self.addCleanup(bad_clock.close)
        with self.assertRaises(pv.PressureVesselValidationError) as caught:
            self.create(store=bad_clock)
        self.assertEqual(str(caught.exception),
                         'Pressure vessel registry clock is invalid')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for generator in (
            lambda prefix: 123,
            lambda prefix: 'bad',
            lambda prefix: (_ for _ in ()).throw(RuntimeError(SECRET_TEXT)),
        ):
            gen_store = pv.PilotPressureVesselRegistry(
                ':memory:', now=lambda: T0, id_generator=generator)
            self.addCleanup(gen_store.close)
            with self.assertRaises(pv.PressureVesselValidationError) as caught:
                self.create(store=gen_store)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))

        calls = [0]

        def same_id(prefix):
            calls[0] += 1
            return pv.VESSEL_ID_PREFIX + 'a' * 24

        with pv.PilotPressureVesselRegistry(
                ':memory:', now=lambda: T0,
                id_generator=same_id) as collision:
            first = self.create(store=collision)
            self.assertEqual(first['vessel_id'],
                             pv.VESSEL_ID_PREFIX + 'a' * 24)
            calls_before = calls[0]
            with self.assertRaises(pv.PressureVesselStorageError) as caught:
                self.create(store=collision, asset_label='Collision-Two')
            self.assertEqual(str(caught.exception),
                             'Could not allocate pressure vessel id')
            self.assertEqual(calls[0],
                             calls_before + pv.ID_ALLOCATION_ATTEMPTS)
            self.assertEqual(
                len(collision.list_vessels(TENANT_A)['items']), 1)
            self.assertEqual(len(collision.list_history(TENANT_A)), 1)

        with pv.PilotPressureVesselRegistry(
                ':memory:', now=lambda: T0,
                id_generator=next_id_generator(),
                max_vessels_per_tenant=2) as quota:
            q1 = self.create(store=quota, asset_label='Quota-One')
            q2 = self.create(store=quota, asset_label='Quota-Two')
            with self.assertRaises(pv.PressureVesselLimitError) as caught:
                self.create(store=quota, asset_label='Quota-Three')
            self.assertEqual(
                str(caught.exception),
                'Pressure vessel limit reached for this tenant')
            self.assertEqual(caught.exception.status, 409)
            self.assertEqual(caught.exception.code, 'pressure_vessel_limit')
            self.assertEqual(
                [item['vessel_id'] for item in quota.list_vessels(
                    TENANT_A)['items']],
                [q1['vessel_id'], q2['vessel_id']])
            self.assertEqual(len(quota.list_history(TENANT_A)), 2)
            other = self.create(
                tenant=TENANT_B, store=quota, asset_label='Quota-Tenant-B')
            self.assertEqual(other['tenant_id'], TENANT_B)
            self.assertEqual(len(quota.list_vessels(TENANT_B)['items']), 1)

        bad_dir = Path(self.tmp.name) / 'not-a-db'
        bad_dir.mkdir()
        with self.assertRaises(pv.PressureVesselStorageError) as caught:
            pv.PilotPressureVesselRegistry(bad_dir)
        self.assertEqual(str(caught.exception),
                         'Pressure vessel registry storage unavailable')
        self.assertNotIn(self.tmp.name, str(caught.exception))
        real_path = Path(self.tmp.name) / 'real-target.sqlite3'
        real_path.write_bytes(b'')
        link_path = Path(self.tmp.name) / 'link.sqlite3'
        link_path.symlink_to(real_path)
        with self.assertRaises(pv.PressureVesselStorageError) as caught:
            pv.PilotPressureVesselRegistry(link_path)
        self.assertNotIn(self.tmp.name, str(caught.exception))
        with self.assertRaises(pv.PressureVesselStorageError):
            pv.PilotPressureVesselRegistry('')

        closed = pv.PilotPressureVesselRegistry(':memory:', now=lambda: T0)
        closed.close()
        closed.close()
        for action in (
            lambda: self.create(store=closed),
            lambda: closed.get_vessel(TENANT_A, generated_id(1)),
            lambda: closed.list_vessels(TENANT_A),
            lambda: closed.list_due_vessels(TENANT_A),
            lambda: closed.list_overdue_vessels(TENANT_A),
            lambda: closed.rollup_vessels(TENANT_A),
            lambda: closed.list_history(TENANT_A),
            lambda: closed.set_status(
                TENANT_A, generated_id(1), 'quarantined'),
        ):
            with self.assertRaises(pv.PressureVesselStorageError):
                action()
        with pv.PilotPressureVesselRegistry(
                ':memory:', now=lambda: T0,
                id_generator=next_id_generator()) as ctx_store:
            self.assertEqual(self.create(store=ctx_store)['vessel_id'],
                             pv.VESSEL_ID_PREFIX + format(1, '024x'))

        with pv.PilotPressureVesselRegistry(
                ':memory:', now=lambda: T0,
                id_generator=next_id_generator()) as concurrent:
            def worker(index):
                return concurrent.create_vessel(
                    TENANT_A, asset_label=f'Concurrent-{index}',
                    vessel_type_label='Concurrent-Type',
                    site_label='Site-Concurrent',
                    design_pressure_value='10', pressure_unit_label='bar',
                    inspection_due_date='2027-01-05', warning_days=30,
                    actor=ACTOR, at=T0)

            with ThreadPoolExecutor(max_workers=4) as pool:
                results = list(pool.map(worker, range(6)))
            self.assertEqual(len(results), 6)
            self.assertEqual(len({
                result['vessel_id'] for result in results}), 6)
            self.assertEqual(
                len(concurrent.list_vessels(TENANT_A, limit=500)['items']), 6)
            self.assertEqual(len(concurrent.list_history(TENANT_A)), 6)

    def test_persistence_private_perms_triggers_schema_and_ast_guard(self):
        first = self.create(asset_label='Persist-One')
        second = self.create(asset_label='Persist-Two')
        quarantine = self.store.quarantine_vessel(
            TENANT_A, second['vessel_id'], actor=ACTOR_B,
            at=T0 + timedelta(hours=1))
        retired = self.store.retire_vessel(
            TENANT_A, first['vessel_id'], actor=ACTOR_B,
            at=T0 + timedelta(hours=2))
        sensitive = self.create(
            asset_label='Sensitive-Actor', actor=SECRET_TEXT)
        self.assertEqual(sensitive['created_by'], pv.REDACTED)
        history = self.store.list_history(TENANT_A)
        self.assertEqual(len(history), 5)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.path.parent.stat().st_mode), 0o700)
        self.store.close()
        raw = self.path.read_bytes()
        self.assertNotIn(SECRET_MARKER.encode(), raw)
        self.assertNotIn(EMAIL_FIXTURE.encode(), raw)

        reopened = pv.PilotPressureVesselRegistry(
            self.path, now=lambda: T0)
        self.addCleanup(reopened.close)
        self.assertEqual(
            reopened.get_vessel(
                TENANT_A, first['vessel_id'], at=T0 + timedelta(hours=2)),
            retired)
        self.assertEqual(
            reopened.get_vessel(
                TENANT_A, second['vessel_id'], at=T0 + timedelta(hours=1)),
            quarantine)
        self.assertEqual(
            reopened.get_vessel(TENANT_A, sensitive['vessel_id']),
            sensitive)
        self.assertEqual(reopened.list_history(TENANT_A), history)

        with sqlite3.connect(self.path) as db:
            tables = {
                row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'")
                if not row[0].startswith('sqlite_')}
            self.assertEqual(tables, {pv.VESSELS_TABLE, pv.EVENTS_TABLE})
            vessel_columns = {
                row[1] for row in db.execute(
                    f'PRAGMA table_info({pv.VESSELS_TABLE})')}
            event_columns = {
                row[1] for row in db.execute(
                    f'PRAGMA table_info({pv.EVENTS_TABLE})')}
            forbidden = {
                'email', 'phone', 'address', 'person_label', 'customer',
                'contact', 'price', 'cost', 'currency', 'licence',
                'license', 'password', 'secret', 'token', 'notes',
                'description', 'serial_number', 'certificate', 'inspector',
                'device_id', 'feed_url', 'regulator',
            }
            self.assertFalse((vessel_columns | event_columns) & forbidden)
            self.assertEqual(
                db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
            raw_bad = [
                (f'DELETE FROM {pv.VESSELS_TABLE}'
                 ' WHERE tenant_id=? AND vessel_id=?',
                 (TENANT_A, first['vessel_id'])),
                (f'UPDATE {pv.VESSELS_TABLE} SET asset_label=?'
                 ' WHERE tenant_id=? AND vessel_id=?',
                 ('Tampered', TENANT_A, first['vessel_id'])),
                (f'UPDATE {pv.VESSELS_TABLE} SET vessel_type_label=?'
                 ' WHERE tenant_id=? AND vessel_id=?',
                 ('Tampered', TENANT_A, first['vessel_id'])),
                (f'UPDATE {pv.VESSELS_TABLE} SET site_label=?'
                 ' WHERE tenant_id=? AND vessel_id=?',
                 ('Tampered', TENANT_A, first['vessel_id'])),
                (f'UPDATE {pv.VESSELS_TABLE} SET design_pressure_value=?'
                 ' WHERE tenant_id=? AND vessel_id=?',
                 ('999', TENANT_A, first['vessel_id'])),
                (f'UPDATE {pv.VESSELS_TABLE} SET pressure_unit_label=?'
                 ' WHERE tenant_id=? AND vessel_id=?',
                 ('psi', TENANT_A, first['vessel_id'])),
                (f'UPDATE {pv.VESSELS_TABLE} SET inspection_due_date=?'
                 ' WHERE tenant_id=? AND vessel_id=?',
                 ('2030-01-01', TENANT_A, first['vessel_id'])),
                (f'UPDATE {pv.VESSELS_TABLE} SET warning_days=warning_days+1'
                 ' WHERE tenant_id=? AND vessel_id=?',
                 (TENANT_A, first['vessel_id'])),
                (f'UPDATE {pv.VESSELS_TABLE} SET created_at=?'
                 ' WHERE tenant_id=? AND vessel_id=?',
                 ('2030-01-01T00:00:00.000000+00:00', TENANT_A,
                  first['vessel_id'])),
                (f'UPDATE {pv.VESSELS_TABLE} SET status=?'
                 ' WHERE tenant_id=? AND vessel_id=?',
                 ('in_service', TENANT_A, first['vessel_id'])),
                (f'UPDATE {pv.VESSELS_TABLE} SET status=?, revision=revision+1'
                 ' WHERE tenant_id=? AND vessel_id=?',
                 ('quarantined', TENANT_A, sensitive['vessel_id'])),
                (f'UPDATE {pv.EVENTS_TABLE} SET actor=? WHERE event_id=1',
                 ('Tampered',)),
                (f'DELETE FROM {pv.EVENTS_TABLE}', ()),
            ]
            for sql, params in raw_bad:
                with self.subTest(sql=sql, params=params):
                    with self.assertRaises(sqlite3.IntegrityError):
                        db.execute(sql, params)
        self.assertEqual(
            reopened.get_vessel(
                TENANT_A, first['vessel_id'], at=T0 + timedelta(hours=2)),
            retired)
        self.assertEqual(
            reopened.get_vessel(
                TENANT_A, second['vessel_id'], at=T0 + timedelta(hours=1)),
            quarantine)
        self.assertEqual(reopened.list_history(TENANT_A), history)

        source = Path(pv.__file__).read_text(encoding='utf-8')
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
            '__future__', 'datetime', 'decimal', 'json', 'math', 'pathlib',
            're', 'secrets', 'sqlite3', 'threading', 'time', 'unicodedata',
            '.tenant_auth',
        })
        for forbidden_import in (
            'socket', 'urllib', 'http', 'requests', 'httpx', 'aiohttp',
            'smtplib', 'subprocess', 'email',
        ):
            self.assertNotIn(forbidden_import, imports)
        self.assertEqual(pv.STATUSES,
                         ('in_service', 'quarantined', 'retired'))
        self.assertEqual(pv.ACTIVE_STATUSES,
                         ('in_service', 'quarantined'))
        self.assertEqual(pv.LEGAL_TRANSITIONS, {
            'in_service': ('quarantined', 'retired'),
            'quarantined': ('in_service', 'retired'),
            'retired': (),
        })
        self.assertEqual(pv.EVENT_ACTIONS, ('created', 'status_changed'))
        self.assertEqual(pv.GROUP_BYS, ('site', 'vessel_type', 'status'))
        self.assertEqual(pv.DUE_STATES,
                         ('inactive', 'not_due', 'due_soon', 'due_today',
                          'overdue'))
        self.assertEqual(pv.MAX_DESIGN_PRESSURE, Decimal('1000000000'))
        self.assertEqual(pv.MAX_DECIMAL_PLACES, 6)
        self.assertEqual(pv.DEFAULT_WARNING_DAYS, 30)
        self.assertEqual(pv.MAX_WARNING_DAYS, 3650)
        self.assertEqual(pv.DEFAULT_MAX_VESSELS_PER_TENANT, 2000)
        self.assertEqual(pv.HARD_MAX_VESSELS_PER_TENANT, 5000)
        self.assertEqual(pv.MAX_LABEL_CHARS, 160)
        self.assertEqual(pv.MAX_UNIT_LABEL_CHARS, 40)
        self.assertEqual(pv.MAX_LIST_LIMIT, 500)
        self.assertEqual(pv.MAX_LIST_OFFSET, 100000)
        self.assertIs(pv.PressureVesselRegistry,
                      pv.PilotPressureVesselRegistry)
        self.assertIs(pv.PilotPressureVesselStore,
                      pv.PilotPressureVesselRegistry)
        self.assertIs(pv.PressureVesselStore,
                      pv.PilotPressureVesselRegistry)

    def test_determinism_no_external_calls_and_no_secret_storage(self):
        marker = Path(self.tmp.name) / 'synthetic-a412-target.txt'
        marker.write_text('SYNTHETIC-A412-NO-EXTERNAL-CALLS', encoding='utf-8')
        stdout = io.StringIO()
        stderr = io.StringIO()

        def run(store):
            first = self.create(
                store=store, asset_label='  Asset-Det  ',
                design_pressure_value='10.5', pressure_unit_label='bar',
                inspection_due_date='2027-01-05', warning_days=30)
            second = self.create(
                store=store, asset_label='Asset-Seconds',
                vessel_type_label='Vertical', site_label='Site-Det',
                design_pressure_value=Decimal('10.500000'),
                pressure_unit_label='psi', inspection_due_date=TODAY,
                warning_days=15, actor=SECRET_TEXT)
            third = self.create(
                store=store, asset_label='Asset-Third',
                vessel_type_label='Horizontal', site_label='Site-Det',
                design_pressure_value=5, pressure_unit_label='bar',
                inspection_due_date='2026-12-21', warning_days=30)
            quarantined = store.quarantine_vessel(
                TENANT_A, second['vessel_id'], actor=ACTOR_B,
                at=T0 + timedelta(minutes=1))
            return (
                first, second, third, quarantined,
                store.list_vessels(TENANT_A),
                store.list_due_vessels(TENANT_A),
                store.list_overdue_vessels(TENANT_A),
                store.rollup_vessels(TENANT_A, group_by='site'),
                store.site_rollup(TENANT_A),
                store.type_rollup(TENANT_A),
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
            with pv.PilotPressureVesselRegistry(
                    ':memory:', now=lambda: T0,
                    id_generator=next_id_generator()) as one, \
                 pv.PilotPressureVesselRegistry(
                    ':memory:', now=lambda: T0,
                    id_generator=next_id_generator()) as two:
                result_one = run(one)
                result_two = run(two)
            self.assertEqual(result_one, result_two)
            self.assertEqual(result_one[0]['vessel_id'], generated_id(1))
            self.assertEqual(result_one[1]['vessel_id'], generated_id(2))
            self.assertEqual(result_one[2]['vessel_id'], generated_id(3))
            self.assertEqual(result_one[0]['due_state'], 'due_soon')
            self.assertEqual(result_one[1]['due_state'], 'due_today')
            self.assertEqual(result_one[2]['due_state'], 'overdue')
            self.assertEqual(result_one[1]['created_by'], pv.REDACTED)
            self.assertEqual(result_one[3]['status'], 'quarantined')
            self.assertEqual(result_one[3]['created_by'], pv.REDACTED)
            self.assertEqual(result_one[3]['updated_by'], ACTOR_B)
            self.assertEqual(result_one[7], result_one[8])
            self.assertEqual(result_one[7]['total_vessels'], 3)
            self.assertEqual(result_one[7]['in_warning_window_count'], 2)
            self.assertEqual(result_one[7]['overdue_count'], 1)
            self.assertEqual(result_one[7]['due_count'], 3)
            for record in result_one[:4]:
                self.assertTrue(record['caller_supplied_only'])
                self.assertFalse(record['inspection_performed'])
                self.assertFalse(record['inspection_verified'])
                self.assertFalse(record['real_certification_claimed'])
                self.assertFalse(record['regulatory_compliance_claimed'])
                self.assertFalse(record['live_inspection_integration'])
                self.assertEqual(record['external_calls'], 0)
                self.assertEqual(record['caller_supplied_notice'],
                                 pv.CALLER_SUPPLIED_NOTICE)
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
            'SYNTHETIC-A412-NO-EXTERNAL-CALLS')
        self.assertTrue(os.path.exists(marker))


if __name__ == '__main__':
    unittest.main()
