"""A418 deterministic synthetic tests for tenant spill kit registry backend.

Temp SQLite/in-memory fixtures and injected clocks only; no real spills,
spill response, inspections, certification, people, customers, contacts,
prices, secrets, network, email, provider, deployment or external calls.
Covers tenant spill kit records (kit/site/kit-type labels, inspection-due
date, warning window days), inclusive deterministic due/overdue flags,
in-service/quarantined/retired lifecycle, list/filter/pagination, due and
history queries, deterministic site/type/status rollups, strict tenant
isolation, private storage, immutable/no-delete triggers, clock/id/cap failure
paths, deterministic equality and caller-supplied/no-compliance honesty flags.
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

from corridor_lifeline import pilot_spill_kits as sk

UTC = timezone.utc
T0 = datetime(2026, 12, 22, 8, 0, tzinfo=UTC)
TODAY = date(2026, 12, 22)
TENANT_A = 'ten_a418_alpha'
TENANT_B = 'ten_a418_beta'
ACTOR = 'synthetic-spill-coordinator'
ACTOR_B = 'synthetic-spill-supervisor'
SECRET_MARKER = 'SYNTHETIC-A418-SECRET-MARKER-3e9c'
SECRET_TEXT = 'token=' + SECRET_MARKER
EMAIL_FIXTURE = 'synthetic.person@example.test'
PHONE_FIXTURE = '+61 400 000 000'
URL_FIXTURE = 'https://example.test/synthetic'

KIT_KEYS = {
    'kit_id', 'tenant_id', 'kit_label', 'site_label', 'kit_type_label',
    'inspection_due_date', 'warning_window_days', 'status',
    'is_in_service', 'is_quarantined', 'is_retired', 'is_active',
    'evaluated_at', 'evaluated_date', 'days_until_due',
    'is_in_warning_window', 'is_due_today', 'is_due', 'is_overdue',
    'due_state', 'created_at', 'created_by', 'updated_at', 'updated_by',
    'status_changed_at', 'quarantined_at', 'retired_at', 'revision',
    'record_source', 'caller_supplied_only', 'inspection_performed',
    'spill_response_performed', 'real_certification_claimed',
    'safety_compliance_claimed', 'regulatory_compliance_claimed',
    'live_inventory_integration', 'caller_supplied_notice',
    'external_calls',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'kit_id', 'action', 'actor', 'at', 'detail',
}


def iso(value):
    return value.astimezone(UTC).isoformat(timespec='microseconds')


def generated_id(number):
    return sk.KIT_ID_PREFIX + format(number, '024x')


def next_id_generator():
    counter = [0]

    def generate(prefix):
        counter[0] += 1
        return prefix + format(counter[0], '024x')

    return generate


class PilotSpillKitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'spill-kits.sqlite3'
        self.clock = [T0]
        self.store = sk.PilotSpillKitRegistry(
            self.path, now=lambda: self.clock[0],
            id_generator=next_id_generator())
        self.addCleanup(self.store.close)

    def valid_kwargs(self, **overrides):
        kwargs = {
            'kit_label': 'Spill-Kit-01',
            'site_label': 'Site-North',
            'kit_type_label': 'Oil-Absorbent',
            'inspection_due_date': date(2027, 1, 5),
            'warning_window_days': 30,
            'actor': ACTOR,
            'at': None,
            'kit_id': None,
        }
        kwargs.update(overrides)
        return kwargs

    def create(self, tenant=TENANT_A, store=None, **overrides):
        target = self.store if store is None else store
        return target.create_kit(tenant, **self.valid_kwargs(**overrides))

    def expected_kit(self, **overrides):
        values = {
            'kit_id': generated_id(1),
            'tenant_id': TENANT_A,
            'kit_label': 'Spill-Kit-01',
            'site_label': 'Site-North',
            'kit_type_label': 'Oil-Absorbent',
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
            'spill_response_performed': False,
            'real_certification_claimed': False,
            'safety_compliance_claimed': False,
            'regulatory_compliance_claimed': False,
            'live_inventory_integration': False,
            'caller_supplied_notice': sk.CALLER_SUPPLIED_NOTICE,
            'external_calls': 0,
        }
        values.update(overrides)
        return values

    def test_create_exact_fields_due_states_and_validation(self):
        created = self.create(
            kit_label='  Spill-Kit-01  ', site_label='  Site-North  ',
            kit_type_label='  Oil-Absorbent  ',
            inspection_due_date='2027-01-05',
            actor='  synthetic-spill-coordinator  ',
        )
        self.assertEqual(set(created), KIT_KEYS)
        expected = self.expected_kit()
        self.assertEqual(created, expected)
        self.assertEqual(self.store.get_kit(TENANT_A, created['kit_id']),
                         expected)
        self.assertEqual(self.store.list_kits(TENANT_A), {
            'items': [expected], 'count': 1,
            'evaluated_at': iso(T0), 'evaluated_date': '2026-12-22',
        })
        events = self.store.list_history(TENANT_A)
        self.assertEqual(len(events), 1)
        self.assertEqual(set(events[0]), EVENT_KEYS)
        self.assertEqual(events[0], {
            'event_id': 1,
            'tenant_id': TENANT_A,
            'kit_id': generated_id(1),
            'action': 'created',
            'actor': ACTOR,
            'at': iso(T0),
            'detail': {
                'kit_label': 'Spill-Kit-01',
                'site_label': 'Site-North',
                'kit_type_label': 'Oil-Absorbent',
                'inspection_due_date': '2027-01-05',
                'warning_window_days': 30,
                'status': 'in_service',
                'revision': 1,
            },
        })

        # Deterministic due/overdue states and inclusive boundaries.
        due_today = self.create(
            kit_label='Due-Today', inspection_due_date=TODAY)
        due_tomorrow = self.create(
            kit_label='Due-Tomorrow', inspection_due_date='2026-12-23',
            warning_window_days=1)
        outside = self.create(
            kit_label='Just-Outside', inspection_due_date='2026-12-24',
            warning_window_days=1)
        boundary = self.create(
            kit_label='At-Warning-Exact', inspection_due_date='2027-01-21',
            warning_window_days=30)
        outside_warning = self.create(
            kit_label='Outside-Warning', inspection_due_date='2027-01-22',
            warning_window_days=30)
        overdue = self.create(
            kit_label='Overdue-One', inspection_due_date='2026-12-21',
            warning_window_days=30)
        zero_today = self.create(
            kit_label='Zero-Today', inspection_due_date=TODAY,
            warning_window_days=0)
        zero_tomorrow = self.create(
            kit_label='Zero-Tomorrow', inspection_due_date='2026-12-23',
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

        # Default window 30 days and actor default/redaction.
        default_window = self.store.create_kit(
            TENANT_A, kit_label='Default-Window', site_label='Site-North',
            kit_type_label='Oil-Absorbent', inspection_due_date=TODAY)
        self.assertEqual(default_window['warning_window_days'], 30)
        default_actor = self.create(kit_label='Default-Actor', actor=None)
        self.assertEqual(default_actor['created_by'], 'system')
        sensitive = self.create(kit_label='Sensitive-Actor', actor=SECRET_TEXT)
        self.assertEqual(sensitive['created_by'], sk.REDACTED)
        pii_actor = self.create(kit_label='PII-Actor', actor=EMAIL_FIXTURE)
        self.assertEqual(pii_actor['created_by'], sk.REDACTED)
        phone_actor = self.create(kit_label='Phone-Actor', actor=PHONE_FIXTURE)
        self.assertEqual(phone_actor['created_by'], sk.REDACTED)

        # Explicit deterministic id and same-tenant duplicate conflict.
        explicit_id = sk.KIT_ID_PREFIX + 'a' * 24
        explicit = self.create(kit_label='Explicit-Kit', kit_id=explicit_id)
        self.assertEqual(explicit['kit_id'], explicit_id)
        before = self.store.list_kits(TENANT_A, limit=500)
        before_events = self.store.list_history(TENANT_A, limit=500)
        with self.assertRaises(sk.SpillKitConflictError) as caught:
            self.create(kit_label='Duplicate-Id', kit_id=explicit_id)
        self.assertEqual(str(caught.exception), 'Spill kit already exists')
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(caught.exception.code, 'spill_kit_conflict')
        self.assertEqual(self.store.list_kits(TENANT_A, limit=500), before)
        self.assertEqual(self.store.list_history(TENANT_A, limit=500),
                         before_events)

        base_count = len(before['items'])
        base_events = self.store.list_history(TENANT_A, limit=500)
        invalid_tenants = ('', '   ', ' bad', 'bad tenant', 'x' * 201,
                           None, 123, SECRET_TEXT, EMAIL_FIXTURE,
                           PHONE_FIXTURE)
        for tenant in invalid_tenants:
            with self.subTest(tenant=tenant):
                with self.assertRaises(sk.SpillKitValidationError) as caught:
                    self.store.create_kit(tenant, **self.valid_kwargs())
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        invalid_cases = [
            {'kit_label': ''}, {'kit_label': '   '}, {'kit_label': None},
            {'kit_label': 123}, {'kit_label': 'bad\nlabel'},
            {'kit_label': 'k' * 161}, {'kit_label': SECRET_TEXT},
            {'kit_label': EMAIL_FIXTURE}, {'kit_label': PHONE_FIXTURE},
            {'kit_label': URL_FIXTURE},
            {'site_label': ''}, {'site_label': 'bad\tlabel'},
            {'site_label': 's' * 161}, {'site_label': SECRET_TEXT},
            {'site_label': EMAIL_FIXTURE}, {'site_label': PHONE_FIXTURE},
            {'kit_type_label': ''}, {'kit_type_label': 'bad\nlabel'},
            {'kit_type_label': 't' * 161},
            {'kit_type_label': SECRET_TEXT},
            {'kit_type_label': PHONE_FIXTURE},
            {'inspection_due_date': None}, {'inspection_due_date': True},
            {'inspection_due_date': datetime(2026, 12, 22, 8, 0)},
            {'inspection_due_date': '2026-12-22T00:00:00Z'},
            {'inspection_due_date': ' 2026-12-22'},
            {'inspection_due_date': '2026-2-3'},
            {'inspection_due_date': '2026-02-30'},
            {'inspection_due_date': '22-12-2026'},
            {'inspection_due_date': SECRET_TEXT},
            {'inspection_due_date': 123},
            {'warning_window_days': -1}, {'warning_window_days': 3651},
            {'warning_window_days': True}, {'warning_window_days': 1.5},
            {'warning_window_days': '30'}, {'warning_window_days': None},
            {'warning_window_days': SECRET_TEXT},
            {'actor': ''}, {'actor': '  '}, {'actor': 123},
            {'actor': 'a' * 255}, {'actor': 'bad\nactor'},
            {'at': 'bad'}, {'at': datetime(2026, 12, 22, 8, 0)},
            {'at': True}, {'at': date(2026, 12, 22)},
            {'at': float('nan')}, {'at': SECRET_TEXT},
            {'kit_id': 'bad'}, {'kit_id': sk.KIT_ID_PREFIX + 'A' * 24},
            {'kit_id': sk.KIT_ID_PREFIX + 'a' * 23},
            {'kit_id': 123}, {'kit_id': SECRET_TEXT},
        ]
        for overrides in invalid_cases:
            with self.subTest(overrides=overrides):
                with self.assertRaises(sk.SpillKitValidationError) as caught:
                    self.create(**overrides)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for extra_key, extra_value in (
            ('email', EMAIL_FIXTURE), ('price', 10),
            ('customer', 'Synthetic-Customer'), ('contact', 'Synthetic'),
            ('serial_number', 'synthetic-serial'),
            ('certificate', 'synthetic-cert'),
            ('chemical', 'synthetic-chemical'),
            ('spill_response', True), ('notes', SECRET_TEXT),
        ):
            with self.subTest(extra_key=extra_key):
                kwargs = self.valid_kwargs()
                kwargs[extra_key] = extra_value
                with self.assertRaises(sk.SpillKitValidationError) as caught:
                    self.store.create_kit(TENANT_A, **kwargs)
                self.assertEqual(str(caught.exception),
                                 'Unsupported fields are not accepted')
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(
            len(self.store.list_kits(TENANT_A, limit=500)['items']),
            base_count)
        self.assertEqual(self.store.list_history(TENANT_A, limit=500),
                         base_events)

    def test_status_lifecycle_idempotency_aliases_and_history(self):
        first = self.create(kit_label='Lifecycle-One')
        t1 = T0 + timedelta(hours=1)
        quarantined = self.store.quarantine_kit(
            TENANT_A, first['kit_id'], actor=ACTOR_B, at=t1)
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
            'event_id': 2, 'tenant_id': TENANT_A, 'kit_id': first['kit_id'],
            'action': 'status_changed', 'actor': ACTOR_B, 'at': iso(t1),
            'detail': {'from_status': 'in_service',
                       'to_status': 'quarantined', 'revision': 2},
        })

        t2 = T0 + timedelta(hours=2)
        noop = self.store.set_status(
            TENANT_A, first['kit_id'], 'quarantined', actor=ACTOR, at=t2)
        self.assertEqual(noop['revision'], 2)
        self.assertEqual(noop['updated_by'], ACTOR_B)
        self.assertEqual(noop['updated_at'], iso(t1))
        self.assertEqual(noop['status_changed_at'], iso(t1))
        self.assertEqual(noop['quarantined_at'], iso(t1))
        self.assertEqual(len(self.store.list_history(TENANT_A)), 2)

        reinstated = self.store.reinstate_kit(
            TENANT_A, first['kit_id'], actor=ACTOR, at=t2)
        self.assertEqual(reinstated['status'], 'in_service')
        self.assertTrue(reinstated['is_in_service'])
        self.assertEqual(reinstated['revision'], 3)
        self.assertEqual(reinstated['quarantined_at'], iso(t1))
        self.assertIsNone(reinstated['retired_at'])
        self.assertEqual(reinstated['updated_by'], ACTOR)
        self.assertEqual(reinstated['updated_at'], iso(t2))

        t3 = T0 + timedelta(hours=3)
        retired = self.store.retire_kit(
            TENANT_A, first['kit_id'], actor=ACTOR_B, at=t3)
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
            self.store.get_kit(TENANT_A, first['kit_id'], at=t3), retired)

        same_retired = self.store.update_status(
            TENANT_A, first['kit_id'], 'retired',
            actor=ACTOR, at=T0 + timedelta(hours=4))
        self.assertEqual(same_retired['revision'], 4)
        self.assertEqual(same_retired['updated_by'], ACTOR_B)
        self.assertEqual(len(self.store.list_history(TENANT_A)), 4)
        for target in ('in_service', 'quarantined'):
            with self.assertRaises(sk.SpillKitStateError) as caught:
                self.store.set_status(
                    TENANT_A, first['kit_id'], target,
                    at=T0 + timedelta(hours=5))
            self.assertEqual(str(caught.exception),
                             'Retired spill kit cannot change status')
            self.assertEqual(caught.exception.status, 409)
            self.assertEqual(caught.exception.code, 'spill_kit_state_error')
        self.assertEqual(
            self.store.get_kit(TENANT_A, first['kit_id'], at=t3), retired)

        second = self.create(kit_label='Lifecycle-Two')
        self.store.quarantine_kit(
            TENANT_A, second['kit_id'], actor=ACTOR_B, at=t1)
        second_retired = self.store.set_status(
            TENANT_A, second['kit_id'], 'retired', actor=ACTOR, at=t2)
        self.assertEqual(second_retired['revision'], 3)
        self.assertEqual(second_retired['quarantined_at'], iso(t1))
        self.assertEqual(second_retired['retired_at'], iso(t2))
        self.assertEqual(second_retired['status'], 'retired')

        third = self.create(kit_label='Lifecycle-Three')
        self.store.set_status(
            TENANT_A, third['kit_id'], 'quarantined', at=t1)
        third_active = self.store.return_to_service(
            TENANT_A, third['kit_id'], actor=ACTOR_B, at=t2)
        self.assertEqual(third_active['status'], 'in_service')
        self.assertEqual(third_active['quarantined_at'], iso(t1))
        self.assertIsNone(third_active['retired_at'])
        self.assertEqual(third_active['revision'], 3)
        self.assertEqual(
            self.store.get_kit(TENANT_A, third['kit_id'], at=t2),
            third_active)

        with self.assertRaises(sk.SpillKitValidationError):
            self.store.set_status(TENANT_A, third['kit_id'], 'broken')
        missing = sk.KIT_ID_PREFIX + 'f' * 24
        for action in (
            lambda: self.store.set_status(TENANT_A, missing, 'quarantined'),
            lambda: self.store.quarantine_kit(TENANT_A, missing),
            lambda: self.store.reinstate_kit(TENANT_A, missing),
            lambda: self.store.retire_kit(TENANT_A, missing),
        ):
            with self.assertRaises(sk.SpillKitNotFoundError) as caught:
                action()
            self.assertEqual(str(caught.exception), 'Spill kit not found')
            self.assertEqual(caught.exception.status, 404)
        self.assertIsNone(self.store.get_kit(TENANT_A, missing))

        history = self.store.list_history(TENANT_A)
        self.assertEqual([event['event_id'] for event in history],
                         list(range(1, 11)))
        self.assertEqual(
            len(self.store.list_history(TENANT_A, action='created')), 3)
        self.assertEqual(
            len(self.store.list_history(TENANT_A, action='status_changed')), 7)
        self.assertEqual(
            len(self.store.list_history(
                TENANT_A, kit_id=first['kit_id'])), 4)
        self.assertEqual(
            [event['event_id'] for event in self.store.list_history(
                TENANT_A, limit=2, offset=1)], [2, 3])
        self.assertEqual(self.store.list_history(TENANT_A, limit=2, offset=10),
                         [])
        self.assertEqual(self.store.list_events(TENANT_A), history)
        self.assertEqual(self.store.list_audit(TENANT_A), history)
        self.assertEqual(self.store.kit_history(TENANT_A), history)
        self.assertEqual(self.store.spill_kit_history(TENANT_A), history)

    def test_list_filters_due_overdue_queries_pagination_and_validation(self):
        v1 = self.create(
            kit_label='List-V1', kit_type_label='Absorbent',
            site_label='Site-A', inspection_due_date='2027-01-05', at=T0)
        v2 = self.create(
            kit_label='List-V2', kit_type_label='Containment',
            site_label='Site-A', inspection_due_date=TODAY,
            at=T0 + timedelta(minutes=1))
        v3 = self.create(
            kit_label='List-V3', kit_type_label='Absorbent',
            site_label='Site-B', inspection_due_date='2026-12-21',
            at=T0 + timedelta(minutes=2))
        v4 = self.create(
            kit_label='List-V4', kit_type_label='Containment',
            site_label='Site-B', inspection_due_date='2026-12-20',
            at=T0 + timedelta(minutes=3))
        self.store.retire_kit(
            TENANT_A, v4['kit_id'], actor=ACTOR_B,
            at=T0 + timedelta(minutes=4))
        v5 = self.create(
            kit_label='List-V5', kit_type_label='Neutralizer',
            site_label='Site-A', inspection_due_date='2027-01-21',
            at=T0 + timedelta(minutes=4))
        v5_q = self.store.quarantine_kit(
            TENANT_A, v5['kit_id'], actor=ACTOR_B,
            at=T0 + timedelta(minutes=5))
        v6 = self.create(
            kit_label='List-V6', kit_type_label='Containment',
            site_label='Site-C', inspection_due_date='2027-01-22',
            at=T0 + timedelta(minutes=5))
        v7 = self.create(
            kit_label='List-V7', kit_type_label='Absorbent',
            site_label='Site-A', inspection_due_date='2026-12-19',
            at=T0 + timedelta(minutes=6))
        self.store.retire_kit(
            TENANT_A, v7['kit_id'], actor=ACTOR_B,
            at=T0 + timedelta(minutes=7))

        def ids(result):
            return [item['kit_id'] for item in result['items']]

        all_kits = self.store.list_kits(TENANT_A)
        self.assertEqual(ids(all_kits), [
            v7['kit_id'], v6['kit_id'], v5['kit_id'], v4['kit_id'],
            v3['kit_id'], v2['kit_id'], v1['kit_id'],
        ])
        self.assertEqual(all_kits['count'], 7)
        self.assertEqual(all_kits['evaluated_at'], iso(T0))
        self.assertEqual(all_kits['evaluated_date'], '2026-12-22')
        self.assertEqual(
            ids(self.store.list_kits(TENANT_A, status='in_service')),
            [v6['kit_id'], v3['kit_id'], v2['kit_id'], v1['kit_id']])
        self.assertEqual(
            ids(self.store.list_kits(TENANT_A, status='quarantined')),
            [v5['kit_id']])
        self.assertEqual(
            ids(self.store.list_kits(TENANT_A, status='retired')),
            [v7['kit_id'], v4['kit_id']])
        self.assertEqual(
            ids(self.store.list_kits(
                TENANT_A, kit_type_label='  containment  ')),
            [v6['kit_id'], v4['kit_id'], v2['kit_id']])
        self.assertEqual(
            ids(self.store.list_kits(TENANT_A, site_label='site-a')),
            [v7['kit_id'], v5['kit_id'], v2['kit_id'], v1['kit_id']])
        self.assertEqual(
            ids(self.store.list_kits(
                TENANT_A, site_label='Site-B',
                kit_type_label='Containment')),
            [v4['kit_id']])
        self.assertEqual(
            ids(self.store.list_kits(TENANT_A, due=True)),
            [v5['kit_id'], v3['kit_id'], v2['kit_id'], v1['kit_id']])
        self.assertEqual(
            ids(self.store.list_kits(TENANT_A, due=False)),
            [v7['kit_id'], v6['kit_id'], v4['kit_id']])
        self.assertEqual(
            ids(self.store.list_kits(TENANT_A, overdue=True)),
            [v3['kit_id']])
        self.assertEqual(
            ids(self.store.list_kits(TENANT_A, due=True, overdue=False)),
            [v5['kit_id'], v2['kit_id'], v1['kit_id']])
        self.assertEqual(
            ids(self.store.list_kits(TENANT_A, limit=2)),
            [v7['kit_id'], v6['kit_id']])
        self.assertEqual(
            ids(self.store.list_kits(TENANT_A, limit=2, offset=2)),
            [v5['kit_id'], v4['kit_id']])
        self.assertEqual(
            ids(self.store.list_kits(TENANT_A, limit=2, offset=6)),
            [v1['kit_id']])
        self.assertEqual(
            self.store.list_kits(TENANT_A, limit=2, offset=7),
            {'items': [], 'count': 0, 'evaluated_at': iso(T0),
             'evaluated_date': '2026-12-22'})
        self.assertEqual(
            self.store.get_kit(
                TENANT_A, v5['kit_id'], at=T0 + timedelta(minutes=5)),
            v5_q)

        due = self.store.due_kits(TENANT_A)
        self.assertEqual(ids(due), [
            v3['kit_id'], v2['kit_id'], v1['kit_id'], v5['kit_id'],
        ])
        self.assertEqual(due['count'], 4)
        self.assertEqual(
            ids(self.store.due_kits(TENANT_A, include_overdue=False)),
            [v2['kit_id'], v1['kit_id'], v5['kit_id']])
        self.assertEqual(
            ids(self.store.due_kits(
                TENANT_A, site_label='Site-A', include_overdue=False)),
            [v2['kit_id'], v1['kit_id'], v5['kit_id']])
        self.assertEqual(
            ids(self.store.due_kits(
                TENANT_A, kit_type_label='Absorbent')),
            [v3['kit_id'], v1['kit_id']])
        self.assertEqual(
            ids(self.store.due_kits(TENANT_A, status='quarantined')),
            [v5['kit_id']])
        self.assertEqual(
            ids(self.store.due_kits(TENANT_A, limit=2, offset=1)),
            [v2['kit_id'], v1['kit_id']])
        self.assertEqual(
            ids(self.store.overdue_kits(TENANT_A)), [v3['kit_id']])
        self.assertEqual(
            ids(self.store.overdue_kits(TENANT_A, site_label='Site-B')),
            [v3['kit_id']])
        self.assertEqual(
            self.store.overdue_kits(TENANT_A, limit=1, offset=1),
            {'items': [], 'count': 0, 'evaluated_at': iso(T0),
             'evaluated_date': '2026-12-22'})
        self.assertEqual(self.store.list_due_kits(TENANT_A), due)
        self.assertEqual(self.store.inspection_due(TENANT_A), due)
        self.assertEqual(
            self.store.list_overdue_kits(TENANT_A),
            self.store.overdue_kits(TENANT_A))

        for kwargs in (
            {'status': 'broken'}, {'status': SECRET_TEXT},
            {'due': 'yes'}, {'due': 1}, {'overdue': 'no'}, {'overdue': 0},
            {'kit_type_label': ''}, {'kit_type_label': SECRET_TEXT},
            {'site_label': '   '}, {'site_label': EMAIL_FIXTURE},
            {'limit': 0}, {'limit': 501}, {'limit': True},
            {'limit': '2'}, {'offset': -1}, {'offset': 100001},
            {'offset': True}, {'offset': '0'},
        ):
            with self.subTest(api='list', kwargs=kwargs):
                with self.assertRaises(sk.SpillKitValidationError) as caught:
                    self.store.list_kits(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for kwargs in (
            {'include_overdue': 'yes'}, {'include_overdue': 1},
            {'status': 'broken'}, {'status': SECRET_TEXT},
            {'kit_type_label': SECRET_TEXT},
            {'site_label': PHONE_FIXTURE}, {'limit': 0}, {'limit': 501},
            {'offset': -1}, {'offset': 100001},
        ):
            with self.subTest(api='due', kwargs=kwargs):
                with self.assertRaises(sk.SpillKitValidationError) as caught:
                    self.store.due_kits(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for kwargs in (
            {'status': 'broken'}, {'kit_type_label': SECRET_TEXT},
            {'site_label': EMAIL_FIXTURE}, {'limit': 0}, {'offset': -1},
        ):
            with self.subTest(api='overdue', kwargs=kwargs):
                with self.assertRaises(sk.SpillKitValidationError) as caught:
                    self.store.overdue_kits(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))

    def test_rollups_site_type_status_due_and_validation(self):
        a1 = self.create(
            kit_label='Roll-A1', kit_type_label='Absorbent',
            site_label='Site-A', inspection_due_date='2027-01-05')
        a2 = self.create(
            kit_label='Roll-A2', kit_type_label='Containment',
            site_label='Site-A', inspection_due_date=TODAY)
        b1 = self.create(
            kit_label='Roll-B1', kit_type_label='Absorbent',
            site_label='Site-B', inspection_due_date='2026-12-21')
        b2 = self.create(
            kit_label='Roll-B2', kit_type_label='Containment',
            site_label='Site-B', inspection_due_date='2026-12-20')
        self.store.retire_kit(
            TENANT_A, b2['kit_id'], actor=ACTOR_B,
            at=T0 + timedelta(minutes=1))
        a3 = self.create(
            kit_label='Roll-A3', kit_type_label='Neutralizer',
            site_label='Site-A', inspection_due_date='2027-01-21')
        self.store.quarantine_kit(
            TENANT_A, a3['kit_id'], actor=ACTOR_B,
            at=T0 + timedelta(minutes=2))
        self.create(
            kit_label='Roll-C1', kit_type_label='Containment',
            site_label='Site-C', inspection_due_date='2027-01-22')

        site = self.store.rollup_kits(TENANT_A, group_by='site')
        self.assertEqual(site, {
            'tenant_id': TENANT_A,
            'evaluated_at': iso(T0),
            'evaluated_date': '2026-12-22',
            'group_by': 'site',
            'groups': [
                {'group_key': 'site-a', 'label': 'Site-A',
                 'kit_count': 3, 'in_service_count': 2,
                 'quarantined_count': 1, 'retired_count': 0,
                 'in_warning_window_count': 3, 'due_count': 3,
                 'overdue_count': 0},
                {'group_key': 'site-b', 'label': 'Site-B',
                 'kit_count': 2, 'in_service_count': 1,
                 'quarantined_count': 0, 'retired_count': 1,
                 'in_warning_window_count': 0, 'due_count': 1,
                 'overdue_count': 1},
                {'group_key': 'site-c', 'label': 'Site-C',
                 'kit_count': 1, 'in_service_count': 1,
                 'quarantined_count': 0, 'retired_count': 0,
                 'in_warning_window_count': 0, 'due_count': 0,
                 'overdue_count': 0},
            ],
            'group_count': 3,
            'total_kits': 6,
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
            [(g['group_key'], g['label'], g['kit_count'],
              g['in_service_count'], g['quarantined_count'],
              g['retired_count'], g['in_warning_window_count'],
              g['due_count'], g['overdue_count'])
             for g in type_result['groups']],
            [('absorbent', 'Absorbent', 2, 2, 0, 0, 1, 2, 1),
             ('containment', 'Containment', 3, 2, 0, 1, 1, 1, 0),
             ('neutralizer', 'Neutralizer', 1, 0, 1, 0, 1, 1, 0)])
        self.assertEqual(type_result['total_kits'], 6)
        self.assertEqual(type_result['group_count'], 3)
        self.assertEqual(self.store.kit_type_rollup(TENANT_A), type_result)
        status = self.store.status_rollup(TENANT_A)
        self.assertEqual(
            [(g['group_key'], g['label'], g['kit_count'],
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
        self.assertEqual(filtered_site['total_kits'], 3)
        self.assertEqual(filtered_site['due_count'], 3)
        filtered_type = self.store.type_rollup(
            TENANT_A, status='in_service', due=True)
        self.assertEqual(
            [(g['group_key'], g['kit_count'], g['in_service_count'],
              g['in_warning_window_count'], g['due_count'],
              g['overdue_count']) for g in filtered_type['groups']],
            [('absorbent', 2, 2, 1, 2, 1),
             ('containment', 1, 1, 1, 1, 0)])
        self.assertEqual(filtered_type['total_kits'], 3)
        not_due = self.store.rollup_kits(TENANT_A, due=False)
        self.assertEqual(
            [(g['group_key'], g['kit_count'], g['in_service_count'],
              g['quarantined_count'], g['retired_count'],
              g['in_warning_window_count'], g['due_count'],
              g['overdue_count']) for g in not_due['groups']],
            [('site-b', 1, 0, 0, 1, 0, 0, 0),
             ('site-c', 1, 1, 0, 0, 0, 0, 0)])
        self.assertEqual(not_due['total_kits'], 2)
        overdue = self.store.rollup_kits(
            TENANT_A, group_by='site', overdue=True)
        self.assertEqual(
            [(g['group_key'], g['kit_count'], g['in_service_count'],
              g['due_count'], g['overdue_count'])
             for g in overdue['groups']],
            [('site-b', 1, 1, 1, 1)])
        empty = self.store.rollup_kits(TENANT_A, site_label='Site-Z')
        self.assertEqual(empty, {
            'tenant_id': TENANT_A,
            'evaluated_at': iso(T0),
            'evaluated_date': '2026-12-22',
            'group_by': 'site',
            'groups': [],
            'group_count': 0,
            'total_kits': 0,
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
            {'kit_type_label': SECRET_TEXT},
            {'site_label': PHONE_FIXTURE}, {'site_label': ''},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(sk.SpillKitValidationError) as caught:
                    self.store.rollup_kits(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))

    def test_strict_tenant_isolation_same_ids_labels_status_and_events(self):
        shared_id = sk.KIT_ID_PREFIX + 'a' * 24
        b_only_id = sk.KIT_ID_PREFIX + 'b' * 24
        shared_kwargs = dict(
            kit_label='Shared-Kit', site_label='Shared-Site',
            kit_type_label='Shared-Type', inspection_due_date='2027-01-05',
            warning_window_days=30, at=T0)
        a = self.store.create_kit(
            TENANT_A, actor=ACTOR, kit_id=shared_id, **shared_kwargs)
        b = self.store.create_kit(
            TENANT_B, actor=ACTOR_B, kit_id=shared_id, **shared_kwargs)
        b_only = self.store.create_kit(
            TENANT_B, kit_label='B-Only', site_label='B-Site',
            kit_type_label='B-Type', inspection_due_date=TODAY,
            warning_window_days=0, actor=ACTOR_B, at=T0, kit_id=b_only_id)
        self.assertEqual(a['tenant_id'], TENANT_A)
        self.assertEqual(b['tenant_id'], TENANT_B)
        self.assertEqual(a['kit_id'], b['kit_id'])
        self.assertEqual(a['status'], 'in_service')
        self.assertEqual(b['status'], 'in_service')
        self.assertEqual(self.store.get_kit(TENANT_A, shared_id), a)
        self.assertEqual(self.store.get_kit(TENANT_B, shared_id), b)
        self.assertEqual(self.store.get_kit(TENANT_B, b_only_id), b_only)
        self.assertIsNone(self.store.get_kit(TENANT_A, b_only_id))
        self.assertIsNone(self.store.get_kit(
            TENANT_A, sk.KIT_ID_PREFIX + 'f' * 24))
        a_q = self.store.quarantine_kit(
            TENANT_A, shared_id, actor=ACTOR_B, at=T0 + timedelta(hours=1))
        b_r = self.store.retire_kit(
            TENANT_B, shared_id, actor=ACTOR, at=T0 + timedelta(hours=2))
        self.assertEqual(a_q['status'], 'quarantined')
        self.assertEqual(b_r['status'], 'retired')
        self.assertEqual(
            self.store.get_kit(
                TENANT_A, shared_id, at=T0 + timedelta(hours=1)), a_q)
        self.assertEqual(
            self.store.get_kit(
                TENANT_B, shared_id, at=T0 + timedelta(hours=2)), b_r)
        self.assertEqual(
            [item['kit_id'] for item in self.store.list_kits(
                TENANT_A)['items']], [shared_id])
        self.assertEqual(
            [item['kit_id'] for item in self.store.list_kits(
                TENANT_B)['items']], [shared_id, b_only_id])
        self.assertEqual(
            [item['kit_id'] for item in self.store.due_kits(
                TENANT_A)['items']], [shared_id])
        self.assertEqual(
            [item['kit_id'] for item in self.store.due_kits(
                TENANT_B)['items']], [b_only_id])
        self.assertEqual(self.store.overdue_kits(TENANT_B)['items'], [])
        self.assertEqual(self.store.list_kits(
            TENANT_A, site_label='B-Site'), {
                'items': [], 'count': 0, 'evaluated_at': iso(T0),
                'evaluated_date': '2026-12-22'})
        summary_a = self.store.site_rollup(TENANT_A)
        self.assertEqual(summary_a['total_kits'], 1)
        self.assertEqual(summary_a['in_service_count'], 0)
        self.assertEqual(summary_a['quarantined_count'], 1)
        self.assertEqual(summary_a['due_count'], 1)
        summary_b = self.store.site_rollup(TENANT_B)
        self.assertEqual(summary_b['total_kits'], 2)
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
            self.store.list_history(TENANT_A, kit_id=shared_id), events_a)
        self.assertEqual(
            self.store.list_history(TENANT_B, kit_id=shared_id),
            [events_b[0], events_b[2]])
        self.assertEqual(
            self.store.list_history(TENANT_A, kit_id=b_only_id), [])
        with self.assertRaises(sk.SpillKitConflictError):
            self.store.create_kit(
                TENANT_A, kit_label='Shared-Kit', site_label='Shared-Site',
                kit_type_label='Shared-Type',
                inspection_due_date='2027-01-05', warning_window_days=30,
                at=T0, kit_id=shared_id)
        self.assertEqual(
            self.store.get_kit(
                TENANT_A, shared_id, at=T0 + timedelta(hours=1)), a_q)
        self.assertEqual(
            self.store.get_kit(
                TENANT_B, shared_id, at=T0 + timedelta(hours=2)), b_r)

    def test_clock_quota_id_generator_paths_closed_and_concurrency(self):
        for kwargs in (
            {'now': 'not-callable'}, {'id_generator': 'not-callable'},
            {'max_kits_per_tenant': 0}, {'max_kits_per_tenant': 20001},
            {'max_kits_per_tenant': True}, {'max_kits_per_tenant': '10'},
            {'max_kits_per_tenant': None},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(sk.SpillKitValidationError):
                    sk.PilotSpillKitRegistry(':memory:', **kwargs)

        for clock_value in (
            T0, iso(T0), '2026-12-22T08:00:00Z', T0.timestamp(),
        ):
            with self.subTest(clock_value=clock_value):
                with sk.PilotSpillKitRegistry(
                        ':memory:', now=lambda value=clock_value: value,
                        id_generator=next_id_generator()) as clock_store:
                    made = self.create(store=clock_store)
                    self.assertEqual(made['created_at'], iso(T0))
                    self.assertEqual(made['evaluated_at'], iso(T0))
                    self.assertEqual(
                        clock_store.list_history(TENANT_A)[0]['at'], iso(T0))
        with sk.PilotSpillKitRegistry(
                ':memory:', now=lambda: T0,
                id_generator=next_id_generator()) as at_store:
            aware = self.create(
                store=at_store, kit_label='At-Datetime',
                at=T0 + timedelta(hours=2))
            offset_iso = self.create(
                store=at_store, kit_label='At-Offset',
                at='2026-12-22T12:30:00+02:00')
            epoch = self.create(
                store=at_store, kit_label='At-Epoch',
                at=datetime(2026, 12, 22, 11, 0, tzinfo=UTC).timestamp())
            self.assertEqual(aware['created_at'], iso(T0 + timedelta(hours=2)))
            self.assertEqual(offset_iso['created_at'],
                             iso(datetime(2026, 12, 22, 10, 30, tzinfo=UTC)))
            self.assertEqual(epoch['created_at'],
                             iso(datetime(2026, 12, 22, 11, 0, tzinfo=UTC)))
            timezone_boundary = self.create(
                store=at_store, kit_label='At-Timezone',
                inspection_due_date='2026-12-22',
                at='2026-12-23T00:30:00+10:00')
            self.assertEqual(timezone_boundary['evaluated_date'],
                             '2026-12-22')
            self.assertTrue(timezone_boundary['is_due_today'])

        bad_clock = sk.PilotSpillKitRegistry(
            ':memory:', now=lambda: (_ for _ in ()).throw(
                RuntimeError(SECRET_TEXT)))
        self.addCleanup(bad_clock.close)
        with self.assertRaises(sk.SpillKitValidationError) as caught:
            self.create(store=bad_clock)
        self.assertEqual(str(caught.exception),
                         'Spill kit registry clock is invalid')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for generator in (
            lambda prefix: 123,
            lambda prefix: 'bad',
            lambda prefix: (_ for _ in ()).throw(RuntimeError(SECRET_TEXT)),
        ):
            gen_store = sk.PilotSpillKitRegistry(
                ':memory:', now=lambda: T0, id_generator=generator)
            self.addCleanup(gen_store.close)
            with self.assertRaises(sk.SpillKitValidationError) as caught:
                self.create(store=gen_store)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))

        calls = [0]

        def same_id(prefix):
            calls[0] += 1
            return sk.KIT_ID_PREFIX + 'a' * 24

        with sk.PilotSpillKitRegistry(
                ':memory:', now=lambda: T0,
                id_generator=same_id) as collision:
            first = self.create(store=collision)
            self.assertEqual(first['kit_id'], sk.KIT_ID_PREFIX + 'a' * 24)
            calls_before = calls[0]
            with self.assertRaises(sk.SpillKitStorageError) as caught:
                self.create(store=collision, kit_label='Collision-Two')
            self.assertEqual(str(caught.exception),
                             'Could not allocate spill kit id')
            self.assertEqual(calls[0],
                             calls_before + sk.ID_ALLOCATION_ATTEMPTS)
            self.assertEqual(len(collision.list_kits(TENANT_A)['items']), 1)
            self.assertEqual(len(collision.list_history(TENANT_A)), 1)

        with sk.PilotSpillKitRegistry(
                ':memory:', now=lambda: T0,
                id_generator=next_id_generator(),
                max_kits_per_tenant=2) as quota:
            q1 = self.create(store=quota, kit_label='Quota-One')
            q2 = self.create(store=quota, kit_label='Quota-Two')
            with self.assertRaises(sk.SpillKitLimitError) as caught:
                self.create(store=quota, kit_label='Quota-Three')
            self.assertEqual(
                str(caught.exception),
                'Spill kit limit reached for this tenant')
            self.assertEqual(caught.exception.status, 409)
            self.assertEqual(caught.exception.code, 'spill_kit_limit')
            self.assertEqual(
                [item['kit_id'] for item in quota.list_kits(
                    TENANT_A)['items']],
                [q1['kit_id'], q2['kit_id']])
            self.assertEqual(len(quota.list_history(TENANT_A)), 2)
            other = self.create(
                tenant=TENANT_B, store=quota, kit_label='Quota-Tenant-B')
            self.assertEqual(other['tenant_id'], TENANT_B)
            self.assertEqual(len(quota.list_kits(TENANT_B)['items']), 1)

        bad_dir = Path(self.tmp.name) / 'not-a-db'
        bad_dir.mkdir()
        with self.assertRaises(sk.SpillKitStorageError) as caught:
            sk.PilotSpillKitRegistry(bad_dir)
        self.assertEqual(str(caught.exception),
                         'Spill kit registry storage unavailable')
        self.assertNotIn(self.tmp.name, str(caught.exception))
        real_path = Path(self.tmp.name) / 'real-target.sqlite3'
        real_path.write_bytes(b'')
        link_path = Path(self.tmp.name) / 'link.sqlite3'
        link_path.symlink_to(real_path)
        with self.assertRaises(sk.SpillKitStorageError) as caught:
            sk.PilotSpillKitRegistry(link_path)
        self.assertNotIn(self.tmp.name, str(caught.exception))
        with self.assertRaises(sk.SpillKitStorageError):
            sk.PilotSpillKitRegistry('')

        closed = sk.PilotSpillKitRegistry(':memory:', now=lambda: T0)
        closed.close()
        closed.close()
        for action in (
            lambda: self.create(store=closed),
            lambda: closed.get_kit(TENANT_A, generated_id(1)),
            lambda: closed.list_kits(TENANT_A),
            lambda: closed.due_kits(TENANT_A),
            lambda: closed.overdue_kits(TENANT_A),
            lambda: closed.rollup_kits(TENANT_A),
            lambda: closed.list_history(TENANT_A),
            lambda: closed.set_status(
                TENANT_A, generated_id(1), 'quarantined'),
        ):
            with self.assertRaises(sk.SpillKitStorageError):
                action()
        with sk.PilotSpillKitRegistry(
                ':memory:', now=lambda: T0,
                id_generator=next_id_generator()) as ctx_store:
            self.assertEqual(self.create(store=ctx_store)['kit_id'],
                             sk.KIT_ID_PREFIX + format(1, '024x'))

        with sk.PilotSpillKitRegistry(
                ':memory:', now=lambda: T0,
                id_generator=next_id_generator()) as concurrent:
            def worker(index):
                return concurrent.create_kit(
                    TENANT_A, kit_label=f'Concurrent-{index}',
                    site_label='Site-Concurrent',
                    kit_type_label='Concurrent-Type',
                    inspection_due_date='2027-01-05',
                    warning_window_days=30, actor=ACTOR, at=T0)

            with ThreadPoolExecutor(max_workers=4) as pool:
                results = list(pool.map(worker, range(6)))
            self.assertEqual(len(results), 6)
            self.assertEqual(len({result['kit_id'] for result in results}), 6)
            self.assertEqual(
                len(concurrent.list_kits(TENANT_A, limit=500)['items']), 6)
            self.assertEqual(len(concurrent.list_history(TENANT_A)), 6)

    def test_persistence_private_perms_triggers_schema_and_ast_guard(self):
        first = self.create(kit_label='Persist-One')
        second = self.create(kit_label='Persist-Two')
        quarantine = self.store.quarantine_kit(
            TENANT_A, second['kit_id'], actor=ACTOR_B,
            at=T0 + timedelta(hours=1))
        retired = self.store.retire_kit(
            TENANT_A, first['kit_id'], actor=ACTOR_B,
            at=T0 + timedelta(hours=2))
        sensitive = self.create(
            kit_label='Sensitive-Actor', actor=SECRET_TEXT)
        self.assertEqual(sensitive['created_by'], sk.REDACTED)
        history = self.store.list_history(TENANT_A)
        self.assertEqual(len(history), 5)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.path.parent.stat().st_mode), 0o700)
        self.store.close()
        raw = self.path.read_bytes()
        self.assertNotIn(SECRET_MARKER.encode(), raw)
        self.assertNotIn(EMAIL_FIXTURE.encode(), raw)

        reopened = sk.PilotSpillKitRegistry(self.path, now=lambda: T0)
        self.addCleanup(reopened.close)
        self.assertEqual(
            reopened.get_kit(
                TENANT_A, first['kit_id'], at=T0 + timedelta(hours=2)),
            retired)
        self.assertEqual(
            reopened.get_kit(
                TENANT_A, second['kit_id'], at=T0 + timedelta(hours=1)),
            quarantine)
        self.assertEqual(
            reopened.get_kit(TENANT_A, sensitive['kit_id']), sensitive)
        self.assertEqual(reopened.list_history(TENANT_A), history)

        with sqlite3.connect(self.path) as db:
            tables = {
                row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'")
                if not row[0].startswith('sqlite_')}
            self.assertEqual(tables, {sk.KITS_TABLE, sk.EVENTS_TABLE})
            kit_columns = {
                row[1] for row in db.execute(
                    f'PRAGMA table_info({sk.KITS_TABLE})')}
            event_columns = {
                row[1] for row in db.execute(
                    f'PRAGMA table_info({sk.EVENTS_TABLE})')}
            forbidden = {
                'email', 'phone', 'address', 'person_label', 'customer',
                'contact', 'price', 'cost', 'currency', 'licence',
                'license', 'password', 'secret', 'token', 'notes',
                'description', 'serial_number', 'certificate', 'chemical',
                'hazard', 'device_id', 'feed_url',
            }
            self.assertFalse((kit_columns | event_columns) & forbidden)
            self.assertEqual(
                db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
            raw_bad = [
                (f'DELETE FROM {sk.KITS_TABLE}'
                 ' WHERE tenant_id=? AND kit_id=?',
                 (TENANT_A, first['kit_id'])),
                (f'UPDATE {sk.KITS_TABLE} SET kit_label=?'
                 ' WHERE tenant_id=? AND kit_id=?',
                 ('Tampered', TENANT_A, first['kit_id'])),
                (f'UPDATE {sk.KITS_TABLE} SET site_label=?'
                 ' WHERE tenant_id=? AND kit_id=?',
                 ('Tampered', TENANT_A, first['kit_id'])),
                (f'UPDATE {sk.KITS_TABLE} SET kit_type_label=?'
                 ' WHERE tenant_id=? AND kit_id=?',
                 ('Tampered', TENANT_A, first['kit_id'])),
                (f'UPDATE {sk.KITS_TABLE} SET inspection_due_date=?'
                 ' WHERE tenant_id=? AND kit_id=?',
                 ('2030-01-01', TENANT_A, first['kit_id'])),
                (f'UPDATE {sk.KITS_TABLE} SET warning_window_days=warning_window_days+1'
                 ' WHERE tenant_id=? AND kit_id=?',
                 (TENANT_A, first['kit_id'])),
                (f'UPDATE {sk.KITS_TABLE} SET created_at=?'
                 ' WHERE tenant_id=? AND kit_id=?',
                 ('2030-01-01T00:00:00.000000+00:00', TENANT_A,
                  first['kit_id'])),
                (f'UPDATE {sk.KITS_TABLE} SET status=?'
                 ' WHERE tenant_id=? AND kit_id=?',
                 ('in_service', TENANT_A, first['kit_id'])),
                (f'UPDATE {sk.KITS_TABLE} SET status=?, revision=revision+1'
                 ' WHERE tenant_id=? AND kit_id=?',
                 ('quarantined', TENANT_A, sensitive['kit_id'])),
                (f'UPDATE {sk.EVENTS_TABLE} SET actor=? WHERE event_id=1',
                 ('Tampered',)),
                (f'DELETE FROM {sk.EVENTS_TABLE}', ()),
            ]
            for sql, params in raw_bad:
                with self.subTest(sql=sql, params=params):
                    with self.assertRaises(sqlite3.IntegrityError):
                        db.execute(sql, params)
        self.assertEqual(
            reopened.get_kit(
                TENANT_A, first['kit_id'], at=T0 + timedelta(hours=2)),
            retired)
        self.assertEqual(
            reopened.get_kit(
                TENANT_A, second['kit_id'], at=T0 + timedelta(hours=1)),
            quarantine)
        self.assertEqual(reopened.list_history(TENANT_A), history)

        source = Path(sk.__file__).read_text(encoding='utf-8')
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
        self.assertEqual(sk.STATUSES,
                         ('in_service', 'quarantined', 'retired'))
        self.assertEqual(sk.ACTIVE_STATUSES,
                         ('in_service', 'quarantined'))
        self.assertEqual(sk.LEGAL_TRANSITIONS, {
            'in_service': ('quarantined', 'retired'),
            'quarantined': ('in_service', 'retired'),
            'retired': (),
        })
        self.assertEqual(sk.EVENT_ACTIONS, ('created', 'status_changed'))
        self.assertEqual(sk.GROUP_BYS, ('site', 'kit_type', 'status'))
        self.assertEqual(sk.DUE_STATES,
                         ('inactive', 'not_due', 'due_soon', 'due_today',
                          'overdue'))
        self.assertEqual(sk.DEFAULT_WARNING_WINDOW_DAYS, 30)
        self.assertEqual(sk.MAX_WARNING_WINDOW_DAYS, 3650)
        self.assertEqual(sk.DEFAULT_MAX_KITS_PER_TENANT, 5000)
        self.assertEqual(sk.HARD_MAX_KITS_PER_TENANT, 20000)
        self.assertEqual(sk.MAX_LABEL_CHARS, 160)
        self.assertEqual(sk.MAX_LIST_LIMIT, 500)
        self.assertEqual(sk.MAX_LIST_OFFSET, 100000)
        self.assertIs(sk.SpillKitRegistry, sk.PilotSpillKitRegistry)
        self.assertIs(sk.PilotSpillKitStore, sk.PilotSpillKitRegistry)
        self.assertIs(sk.SpillKitStore, sk.PilotSpillKitRegistry)

    def test_determinism_no_external_calls_and_no_secret_storage(self):
        marker = Path(self.tmp.name) / 'synthetic-a418-target.txt'
        marker.write_text('SYNTHETIC-A418-NO-EXTERNAL-CALLS', encoding='utf-8')
        stdout = io.StringIO()
        stderr = io.StringIO()

        def run(store):
            first = self.create(
                store=store, kit_label='  Kit-Det  ', site_label='Site-Det',
                kit_type_label='Absorbent', inspection_due_date='2027-01-05',
                warning_window_days=30)
            second = self.create(
                store=store, kit_label='Kit-Second', site_label='Site-Det',
                kit_type_label='Containment', inspection_due_date=TODAY,
                warning_window_days=15, actor=SECRET_TEXT)
            third = self.create(
                store=store, kit_label='Kit-Third', site_label='Site-Det',
                kit_type_label='Neutralizer',
                inspection_due_date='2026-12-21', warning_window_days=30)
            quarantined = store.quarantine_kit(
                TENANT_A, second['kit_id'], actor=ACTOR_B,
                at=T0 + timedelta(minutes=1))
            return (
                first, second, third, quarantined,
                store.list_kits(TENANT_A),
                store.due_kits(TENANT_A),
                store.overdue_kits(TENANT_A),
                store.rollup_kits(TENANT_A, group_by='site'),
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
            with sk.PilotSpillKitRegistry(
                    ':memory:', now=lambda: T0,
                    id_generator=next_id_generator()) as one, \
                 sk.PilotSpillKitRegistry(
                    ':memory:', now=lambda: T0,
                    id_generator=next_id_generator()) as two:
                result_one = run(one)
                result_two = run(two)
            self.assertEqual(result_one, result_two)
            self.assertEqual(result_one[0]['kit_id'], generated_id(1))
            self.assertEqual(result_one[1]['kit_id'], generated_id(2))
            self.assertEqual(result_one[2]['kit_id'], generated_id(3))
            self.assertEqual(result_one[0]['due_state'], 'due_soon')
            self.assertEqual(result_one[1]['due_state'], 'due_today')
            self.assertEqual(result_one[2]['due_state'], 'overdue')
            self.assertEqual(result_one[1]['created_by'], sk.REDACTED)
            self.assertEqual(result_one[3]['status'], 'quarantined')
            self.assertEqual(result_one[3]['created_by'], sk.REDACTED)
            self.assertEqual(result_one[3]['updated_by'], ACTOR_B)
            self.assertEqual(result_one[7], result_one[8])
            self.assertEqual(result_one[7]['total_kits'], 3)
            self.assertEqual(result_one[7]['in_warning_window_count'], 2)
            self.assertEqual(result_one[7]['overdue_count'], 1)
            self.assertEqual(result_one[7]['due_count'], 3)
            for record in result_one[:4]:
                self.assertTrue(record['caller_supplied_only'])
                self.assertFalse(record['inspection_performed'])
                self.assertFalse(record['spill_response_performed'])
                self.assertFalse(record['real_certification_claimed'])
                self.assertFalse(record['safety_compliance_claimed'])
                self.assertFalse(record['regulatory_compliance_claimed'])
                self.assertFalse(record['live_inventory_integration'])
                self.assertEqual(record['external_calls'], 0)
                self.assertEqual(record['caller_supplied_notice'],
                                 sk.CALLER_SUPPLIED_NOTICE)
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
            'SYNTHETIC-A418-NO-EXTERNAL-CALLS')
        self.assertTrue(os.path.exists(marker))


if __name__ == '__main__':
    unittest.main()
