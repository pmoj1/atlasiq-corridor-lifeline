"""A425 deterministic synthetic tests for tenant SDS registry backend.

Temp SQLite/in-memory fixtures and injected clocks only; no real safety data
sheet content, chemical hazard classification, suppliers, customers, contacts,
prices, secrets, network, email, provider, deployment or external calls.
Covers tenant SDS records (chemical/supplier/site labels, caller-supplied
revision/review-due dates, warning window days), inclusive deterministic due/
overdue flags, active/superseded/archived lifecycle, list/filter/pagination,
due/review + history queries, deterministic site/supplier/status rollups,
strict tenant isolation, private storage, immutable/no-delete triggers, clock/
id/cap failure paths, deterministic equality and caller-supplied/no-chemical-
safety/regulatory honesty flags.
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

from corridor_lifeline import pilot_sds_registry as sds

UTC = timezone.utc
T0 = datetime(2026, 12, 22, 8, 0, tzinfo=UTC)
TODAY = date(2026, 12, 22)
REVISION = date(2026, 6, 1)
TENANT_A = 'ten_a425_alpha'
TENANT_B = 'ten_a425_beta'
ACTOR = 'synthetic-sds-coordinator'
ACTOR_B = 'synthetic-sds-supervisor'
SECRET_MARKER = 'SYNTHETIC-A425-SECRET-MARKER-7a2d'
SECRET_TEXT = 'token=' + SECRET_MARKER
EMAIL_FIXTURE = 'synthetic.person@example.test'
PHONE_FIXTURE = '+61 400 000 000'
URL_FIXTURE = 'https://example.test/synthetic'

SDS_KEYS = {
    'sds_id', 'tenant_id', 'chemical_label', 'supplier_label', 'site_label',
    'revision_date', 'review_due_date', 'warning_window_days', 'status',
    'is_active', 'is_superseded', 'is_archived', 'evaluated_at',
    'evaluated_date', 'days_until_due', 'is_in_warning_window',
    'is_due_today', 'is_due', 'is_overdue', 'due_state', 'created_at',
    'created_by', 'updated_at', 'updated_by', 'status_changed_at',
    'superseded_at', 'archived_at', 'revision', 'record_source',
    'caller_supplied_only', 'real_sds_content_retrieved',
    'chemical_hazard_classification_performed', 'safety_advice_provided',
    'regulatory_compliance_claimed', 'certification_claimed',
    'live_document_feed', 'caller_supplied_notice', 'external_calls',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'sds_id', 'action', 'actor', 'at', 'detail',
}


def iso(value):
    return value.astimezone(UTC).isoformat(timespec='microseconds')


def generated_id(number):
    return sds.SDS_ID_PREFIX + format(number, '024x')


def next_id_generator():
    counter = [0]

    def generate(prefix):
        counter[0] += 1
        return prefix + format(counter[0], '024x')

    return generate


class PilotSdsRegistryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'sds-registry.sqlite3'
        self.clock = [T0]
        self.store = sds.PilotSdsRegistry(
            self.path, now=lambda: self.clock[0],
            id_generator=next_id_generator())
        self.addCleanup(self.store.close)

    def valid_kwargs(self, **overrides):
        kwargs = {
            'chemical_label': 'Synthetic-Solvent-A',
            'supplier_label': 'Synthetic-Supplier-01',
            'site_label': 'Site-North',
            'revision_date': REVISION,
            'review_due_date': date(2027, 1, 5),
            'warning_window_days': 30,
            'actor': ACTOR,
            'at': None,
            'sds_id': None,
        }
        kwargs.update(overrides)
        return kwargs

    def create(self, tenant=TENANT_A, store=None, **overrides):
        target = self.store if store is None else store
        return target.create_sds(tenant, **self.valid_kwargs(**overrides))

    def expected_sds(self, **overrides):
        values = {
            'sds_id': generated_id(1),
            'tenant_id': TENANT_A,
            'chemical_label': 'Synthetic-Solvent-A',
            'supplier_label': 'Synthetic-Supplier-01',
            'site_label': 'Site-North',
            'revision_date': '2026-06-01',
            'review_due_date': '2027-01-05',
            'warning_window_days': 30,
            'status': 'active',
            'is_active': True,
            'is_superseded': False,
            'is_archived': False,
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
            'superseded_at': None,
            'archived_at': None,
            'revision': 1,
            'record_source': 'caller_supplied_synthetic',
            'caller_supplied_only': True,
            'real_sds_content_retrieved': False,
            'chemical_hazard_classification_performed': False,
            'safety_advice_provided': False,
            'regulatory_compliance_claimed': False,
            'certification_claimed': False,
            'live_document_feed': False,
            'caller_supplied_notice': sds.CALLER_SUPPLIED_NOTICE,
            'external_calls': 0,
        }
        values.update(overrides)
        return values

    def test_create_exact_fields_due_states_and_validation(self):
        created = self.create(
            chemical_label='  Synthetic-Solvent-A  ',
            supplier_label='  Synthetic-Supplier-01  ',
            site_label='  Site-North  ',
            revision_date='2026-06-01', review_due_date='2027-01-05',
            actor='  synthetic-sds-coordinator  ',
        )
        self.assertEqual(set(created), SDS_KEYS)
        expected = self.expected_sds()
        self.assertEqual(created, expected)
        self.assertEqual(self.store.get_sds(TENANT_A, created['sds_id']),
                         expected)
        self.assertEqual(self.store.list_sds(TENANT_A), {
            'items': [expected], 'count': 1,
            'evaluated_at': iso(T0), 'evaluated_date': '2026-12-22',
        })
        events = self.store.list_history(TENANT_A)
        self.assertEqual(len(events), 1)
        self.assertEqual(set(events[0]), EVENT_KEYS)
        self.assertEqual(events[0], {
            'event_id': 1,
            'tenant_id': TENANT_A,
            'sds_id': generated_id(1),
            'action': 'created',
            'actor': ACTOR,
            'at': iso(T0),
            'detail': {
                'chemical_label': 'Synthetic-Solvent-A',
                'supplier_label': 'Synthetic-Supplier-01',
                'site_label': 'Site-North',
                'revision_date': '2026-06-01',
                'review_due_date': '2027-01-05',
                'warning_window_days': 30,
                'status': 'active',
                'revision': 1,
            },
        })

        due_today = self.create(
            chemical_label='Due-Today', review_due_date=TODAY)
        due_tomorrow = self.create(
            chemical_label='Due-Tomorrow', review_due_date='2026-12-23',
            warning_window_days=1)
        outside = self.create(
            chemical_label='Just-Outside', review_due_date='2026-12-24',
            warning_window_days=1)
        boundary = self.create(
            chemical_label='At-Warning-Exact', review_due_date='2027-01-21',
            warning_window_days=30)
        outside_warning = self.create(
            chemical_label='Outside-Warning', review_due_date='2027-01-22',
            warning_window_days=30)
        overdue = self.create(
            chemical_label='Overdue-One', review_due_date='2026-12-21',
            warning_window_days=30)
        zero_today = self.create(
            chemical_label='Zero-Today', review_due_date=TODAY,
            warning_window_days=0)
        zero_tomorrow = self.create(
            chemical_label='Zero-Tomorrow', review_due_date='2026-12-23',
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

        default_window = self.store.create_sds(
            TENANT_A, chemical_label='Default-Window',
            supplier_label='Synthetic-Supplier-01', site_label='Site-North',
            revision_date=REVISION, review_due_date=TODAY)
        self.assertEqual(default_window['warning_window_days'], 30)
        equal_dates = self.create(
            chemical_label='Equal-Dates', revision_date=TODAY,
            review_due_date=TODAY)
        self.assertEqual(equal_dates['review_due_date'], '2026-12-22')
        self.assertEqual(equal_dates['days_until_due'], 0)
        default_actor = self.create(
            chemical_label='Default-Actor', actor=None)
        self.assertEqual(default_actor['created_by'], 'system')
        sensitive = self.create(
            chemical_label='Sensitive-Actor', actor=SECRET_TEXT)
        self.assertEqual(sensitive['created_by'], sds.REDACTED)
        pii_actor = self.create(
            chemical_label='PII-Actor', actor=EMAIL_FIXTURE)
        self.assertEqual(pii_actor['created_by'], sds.REDACTED)
        phone_actor = self.create(
            chemical_label='Phone-Actor', actor=PHONE_FIXTURE)
        self.assertEqual(phone_actor['created_by'], sds.REDACTED)

        explicit_id = sds.SDS_ID_PREFIX + 'a' * 24
        explicit = self.create(
            chemical_label='Explicit-SDS', sds_id=explicit_id)
        self.assertEqual(explicit['sds_id'], explicit_id)
        before = self.store.list_sds(TENANT_A, limit=500)
        before_events = self.store.list_history(TENANT_A, limit=500)
        with self.assertRaises(sds.SdsConflictError) as caught:
            self.create(chemical_label='Duplicate-Id', sds_id=explicit_id)
        self.assertEqual(str(caught.exception), 'SDS record already exists')
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(caught.exception.code, 'sds_conflict')
        self.assertEqual(self.store.list_sds(TENANT_A, limit=500), before)
        self.assertEqual(self.store.list_history(TENANT_A, limit=500),
                         before_events)

        base_count = len(before['items'])
        base_events = self.store.list_history(TENANT_A, limit=500)
        invalid_tenants = ('', '   ', ' bad', 'bad tenant', 'x' * 201,
                           None, 123, SECRET_TEXT, EMAIL_FIXTURE,
                           PHONE_FIXTURE)
        for tenant in invalid_tenants:
            with self.subTest(tenant=tenant):
                with self.assertRaises(sds.SdsValidationError) as caught:
                    self.store.create_sds(tenant, **self.valid_kwargs())
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        invalid_cases = [
            {'chemical_label': ''}, {'chemical_label': '   '},
            {'chemical_label': None}, {'chemical_label': 123},
            {'chemical_label': 'bad\nlabel'},
            {'chemical_label': 'c' * 161},
            {'chemical_label': SECRET_TEXT},
            {'chemical_label': EMAIL_FIXTURE},
            {'chemical_label': PHONE_FIXTURE},
            {'chemical_label': URL_FIXTURE},
            {'supplier_label': ''}, {'supplier_label': 'bad\tlabel'},
            {'supplier_label': 's' * 161},
            {'supplier_label': SECRET_TEXT},
            {'supplier_label': EMAIL_FIXTURE},
            {'site_label': ''}, {'site_label': 'bad\nsite'},
            {'site_label': 's' * 161}, {'site_label': SECRET_TEXT},
            {'site_label': PHONE_FIXTURE},
            {'revision_date': None}, {'revision_date': True},
            {'revision_date': datetime(2026, 6, 1, 8, 0)},
            {'revision_date': '2026-06-01T00:00:00Z'},
            {'revision_date': ' 2026-06-01'},
            {'revision_date': '2026-6-1'},
            {'revision_date': '2026-02-30'},
            {'revision_date': '01-06-2026'},
            {'revision_date': SECRET_TEXT},
            {'revision_date': 123},
            {'review_due_date': None}, {'review_due_date': True},
            {'review_due_date': datetime(2027, 1, 5, 8, 0)},
            {'review_due_date': '2027-01-05T00:00:00Z'},
            {'review_due_date': ' 2027-01-05'},
            {'review_due_date': '2027-1-5'},
            {'review_due_date': '2027-02-30'},
            {'review_due_date': SECRET_TEXT},
            {'review_due_date': 123},
            {'revision_date': '2026-12-22',
             'review_due_date': '2026-12-21'},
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
            {'sds_id': 'bad'}, {'sds_id': sds.SDS_ID_PREFIX + 'A' * 24},
            {'sds_id': sds.SDS_ID_PREFIX + 'a' * 23},
            {'sds_id': 123}, {'sds_id': SECRET_TEXT},
        ]
        for overrides in invalid_cases:
            with self.subTest(overrides=overrides):
                with self.assertRaises(sds.SdsValidationError) as caught:
                    self.create(**overrides)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for extra_key, extra_value in (
            ('email', EMAIL_FIXTURE), ('price', 10),
            ('customer', 'Synthetic-Customer'), ('contact', 'Synthetic'),
            ('sds_body', 'Synthetic body'), ('hazard_class', 'Synthetic'),
            ('ghs_pictogram', 'Synthetic'), ('chemical_formula', 'C1H4'),
            ('supplier_contact', 'Synthetic Contact'),
            ('certificate', 'synthetic-cert'), ('notes', SECRET_TEXT),
        ):
            with self.subTest(extra_key=extra_key):
                kwargs = self.valid_kwargs()
                kwargs[extra_key] = extra_value
                with self.assertRaises(sds.SdsValidationError) as caught:
                    self.store.create_sds(TENANT_A, **kwargs)
                self.assertEqual(str(caught.exception),
                                 'Unsupported fields are not accepted')
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(
            len(self.store.list_sds(TENANT_A, limit=500)['items']),
            base_count)
        self.assertEqual(self.store.list_history(TENANT_A, limit=500),
                         base_events)

    def test_status_lifecycle_idempotency_aliases_and_history(self):
        first = self.create(chemical_label='Lifecycle-One')
        t1 = T0 + timedelta(hours=1)
        superseded = self.store.supersede_sds(
            TENANT_A, first['sds_id'], actor=ACTOR_B, at=t1)
        self.assertEqual(superseded['status'], 'superseded')
        self.assertTrue(superseded['is_superseded'])
        self.assertFalse(superseded['is_active'])
        self.assertEqual(superseded['revision'], 2)
        self.assertEqual(superseded['superseded_at'], iso(t1))
        self.assertIsNone(superseded['archived_at'])
        self.assertEqual(superseded['updated_by'], ACTOR_B)
        self.assertEqual(superseded['updated_at'], iso(t1))
        self.assertEqual(superseded['status_changed_at'], iso(t1))
        self.assertEqual(superseded['created_at'], iso(T0))
        self.assertFalse(superseded['is_in_warning_window'])
        self.assertFalse(superseded['is_due_today'])
        self.assertFalse(superseded['is_due'])
        self.assertFalse(superseded['is_overdue'])
        self.assertEqual(superseded['due_state'], 'inactive')
        self.assertEqual(superseded['days_until_due'], 14)
        events = self.store.list_history(TENANT_A)
        self.assertEqual(len(events), 2)
        self.assertEqual(events[1], {
            'event_id': 2, 'tenant_id': TENANT_A, 'sds_id': first['sds_id'],
            'action': 'status_changed', 'actor': ACTOR_B, 'at': iso(t1),
            'detail': {'from_status': 'active', 'to_status': 'superseded',
                       'revision': 2},
        })

        t2 = T0 + timedelta(hours=2)
        noop = self.store.set_status(
            TENANT_A, first['sds_id'], 'superseded', actor=ACTOR, at=t2)
        self.assertEqual(noop['revision'], 2)
        self.assertEqual(noop['updated_by'], ACTOR_B)
        self.assertEqual(noop['updated_at'], iso(t1))
        self.assertEqual(noop['superseded_at'], iso(t1))
        self.assertEqual(len(self.store.list_history(TENANT_A)), 2)

        archived = self.store.archive_sds(
            TENANT_A, first['sds_id'], actor=ACTOR, at=t2)
        self.assertEqual(archived['status'], 'archived')
        self.assertTrue(archived['is_archived'])
        self.assertFalse(archived['is_active'])
        self.assertEqual(archived['revision'], 3)
        self.assertEqual(archived['superseded_at'], iso(t1))
        self.assertEqual(archived['archived_at'], iso(t2))
        self.assertEqual(archived['updated_by'], ACTOR)
        self.assertEqual(archived['updated_at'], iso(t2))
        self.assertEqual(len(self.store.list_history(TENANT_A)), 3)
        self.assertEqual(
            self.store.get_sds(TENANT_A, first['sds_id'], at=t2), archived)

        same_archived = self.store.update_status(
            TENANT_A, first['sds_id'], 'archived',
            actor=ACTOR_B, at=T0 + timedelta(hours=4))
        self.assertEqual(same_archived['revision'], 3)
        self.assertEqual(same_archived['updated_by'], ACTOR)
        self.assertEqual(len(self.store.list_history(TENANT_A)), 3)
        for target in ('active', 'superseded'):
            with self.assertRaises(sds.SdsStateError) as caught:
                self.store.set_status(
                    TENANT_A, first['sds_id'], target,
                    at=T0 + timedelta(hours=5))
            self.assertEqual(str(caught.exception),
                             'Archived SDS record cannot change status')
            self.assertEqual(caught.exception.status, 409)
            self.assertEqual(caught.exception.code, 'sds_state_error')
        self.assertEqual(
            self.store.get_sds(TENANT_A, first['sds_id'], at=t2), archived)

        second = self.create(chemical_label='Lifecycle-Two')
        second_archived = self.store.set_status(
            TENANT_A, second['sds_id'], 'archived', actor=ACTOR_B, at=t1)
        self.assertEqual(second_archived['revision'], 2)
        self.assertIsNone(second_archived['superseded_at'])
        self.assertEqual(second_archived['archived_at'], iso(t1))
        self.assertEqual(second_archived['status'], 'archived')

        third = self.create(chemical_label='Lifecycle-Three')
        self.store.supersede_sds(TENANT_A, third['sds_id'], at=t1)
        third_archived = self.store.archive_sds(
            TENANT_A, third['sds_id'], actor=ACTOR_B, at=t2)
        self.assertEqual(third_archived['status'], 'archived')
        self.assertEqual(third_archived['revision'], 3)
        self.assertEqual(third_archived['superseded_at'], iso(t1))
        self.assertEqual(third_archived['archived_at'], iso(t2))
        self.assertEqual(
            self.store.get_sds(TENANT_A, third['sds_id'], at=t2),
            third_archived)

        with self.assertRaises(sds.SdsValidationError):
            self.store.set_status(TENANT_A, third['sds_id'], 'broken')
        missing = sds.SDS_ID_PREFIX + 'f' * 24
        for action in (
            lambda: self.store.set_status(TENANT_A, missing, 'superseded'),
            lambda: self.store.supersede_sds(TENANT_A, missing),
            lambda: self.store.archive_sds(TENANT_A, missing),
        ):
            with self.assertRaises(sds.SdsNotFoundError) as caught:
                action()
            self.assertEqual(str(caught.exception), 'SDS record not found')
            self.assertEqual(caught.exception.status, 404)
        self.assertIsNone(self.store.get_sds(TENANT_A, missing))

        history = self.store.list_history(TENANT_A)
        self.assertEqual([event['event_id'] for event in history],
                         list(range(1, 9)))
        self.assertEqual(
            len(self.store.list_history(TENANT_A, action='created')), 3)
        self.assertEqual(
            len(self.store.list_history(TENANT_A, action='status_changed')), 5)
        self.assertEqual(
            len(self.store.list_history(TENANT_A, sds_id=first['sds_id'])), 3)
        self.assertEqual(
            [event['event_id'] for event in self.store.list_history(
                TENANT_A, limit=2, offset=1)], [2, 3])
        self.assertEqual(self.store.list_history(TENANT_A, limit=2, offset=8),
                         [])
        self.assertEqual(self.store.list_events(TENANT_A), history)
        self.assertEqual(self.store.list_audit(TENANT_A), history)
        self.assertEqual(self.store.sds_history(TENANT_A), history)
        self.assertEqual(self.store.record_history(TENANT_A), history)

    def test_list_filters_due_overdue_queries_pagination_and_validation(self):
        v1 = self.create(
            chemical_label='List-V1', supplier_label='Absorbent',
            site_label='Site-A', review_due_date='2027-01-05', at=T0)
        v2 = self.create(
            chemical_label='List-V2', supplier_label='Containment',
            site_label='Site-A', review_due_date=TODAY,
            at=T0 + timedelta(minutes=1))
        v3 = self.create(
            chemical_label='List-V3', supplier_label='Absorbent',
            site_label='Site-B', review_due_date='2026-12-21',
            at=T0 + timedelta(minutes=2))
        v4 = self.create(
            chemical_label='List-V4', supplier_label='Containment',
            site_label='Site-B', review_due_date='2026-12-20',
            at=T0 + timedelta(minutes=3))
        self.store.archive_sds(
            TENANT_A, v4['sds_id'], actor=ACTOR_B,
            at=T0 + timedelta(minutes=4))
        v5 = self.create(
            chemical_label='List-V5', supplier_label='Neutralizer',
            site_label='Site-A', review_due_date='2027-01-21',
            at=T0 + timedelta(minutes=4))
        v5_s = self.store.supersede_sds(
            TENANT_A, v5['sds_id'], actor=ACTOR_B,
            at=T0 + timedelta(minutes=5))
        v6 = self.create(
            chemical_label='List-V6', supplier_label='Containment',
            site_label='Site-C', review_due_date='2027-01-22',
            at=T0 + timedelta(minutes=5))
        v7 = self.create(
            chemical_label='List-V7', supplier_label='Absorbent',
            site_label='Site-A', review_due_date='2026-12-19',
            at=T0 + timedelta(minutes=6))
        self.store.archive_sds(
            TENANT_A, v7['sds_id'], actor=ACTOR_B,
            at=T0 + timedelta(minutes=7))

        def ids(result):
            return [item['sds_id'] for item in result['items']]

        all_sds = self.store.list_sds(TENANT_A)
        self.assertEqual(ids(all_sds), [
            v7['sds_id'], v6['sds_id'], v5['sds_id'], v4['sds_id'],
            v3['sds_id'], v2['sds_id'], v1['sds_id'],
        ])
        self.assertEqual(all_sds['count'], 7)
        self.assertEqual(all_sds['evaluated_at'], iso(T0))
        self.assertEqual(all_sds['evaluated_date'], '2026-12-22')
        self.assertEqual(
            ids(self.store.list_sds(TENANT_A, status='active')),
            [v6['sds_id'], v3['sds_id'], v2['sds_id'], v1['sds_id']])
        self.assertEqual(
            ids(self.store.list_sds(TENANT_A, status='superseded')),
            [v5['sds_id']])
        self.assertEqual(
            ids(self.store.list_sds(TENANT_A, status='archived')),
            [v7['sds_id'], v4['sds_id']])
        self.assertEqual(
            ids(self.store.list_sds(TENANT_A, supplier_label=' containment ')),
            [v6['sds_id'], v4['sds_id'], v2['sds_id']])
        self.assertEqual(
            ids(self.store.list_sds(TENANT_A, site_label='site-a')),
            [v7['sds_id'], v5['sds_id'], v2['sds_id'], v1['sds_id']])
        self.assertEqual(
            ids(self.store.list_sds(TENANT_A, chemical_label=' list-v3 ')),
            [v3['sds_id']])
        self.assertEqual(
            ids(self.store.list_sds(
                TENANT_A, site_label='Site-B', supplier_label='Containment')),
            [v4['sds_id']])
        self.assertEqual(
            ids(self.store.list_sds(TENANT_A, due=True)),
            [v3['sds_id'], v2['sds_id'], v1['sds_id']])
        self.assertEqual(
            ids(self.store.list_sds(TENANT_A, due=False)),
            [v7['sds_id'], v6['sds_id'], v5['sds_id'], v4['sds_id']])
        self.assertEqual(
            ids(self.store.list_sds(TENANT_A, overdue=True)),
            [v3['sds_id']])
        self.assertEqual(
            ids(self.store.list_sds(TENANT_A, due=True, overdue=False)),
            [v2['sds_id'], v1['sds_id']])
        self.assertEqual(
            ids(self.store.list_sds(TENANT_A, limit=2)),
            [v7['sds_id'], v6['sds_id']])
        self.assertEqual(
            ids(self.store.list_sds(TENANT_A, limit=2, offset=2)),
            [v5['sds_id'], v4['sds_id']])
        self.assertEqual(
            ids(self.store.list_sds(TENANT_A, limit=2, offset=6)),
            [v1['sds_id']])
        self.assertEqual(
            self.store.list_sds(TENANT_A, limit=2, offset=7),
            {'items': [], 'count': 0, 'evaluated_at': iso(T0),
             'evaluated_date': '2026-12-22'})
        self.assertEqual(
            self.store.get_sds(
                TENANT_A, v5['sds_id'], at=T0 + timedelta(minutes=5)),
            v5_s)
        self.assertEqual(self.store.list_sds(TENANT_A), self.store.list_records(
            TENANT_A))

        due = self.store.due_sds(TENANT_A)
        self.assertEqual(ids(due), [v3['sds_id'], v2['sds_id'], v1['sds_id']])
        self.assertEqual(due['count'], 3)
        self.assertEqual(
            ids(self.store.due_sds(TENANT_A, include_overdue=False)),
            [v2['sds_id'], v1['sds_id']])
        self.assertEqual(
            ids(self.store.due_sds(
                TENANT_A, site_label='Site-A', include_overdue=False)),
            [v2['sds_id'], v1['sds_id']])
        self.assertEqual(
            ids(self.store.due_sds(TENANT_A, supplier_label='Absorbent')),
            [v3['sds_id'], v1['sds_id']])
        self.assertEqual(
            ids(self.store.due_sds(TENANT_A, status='superseded')), [])
        self.assertEqual(
            ids(self.store.due_sds(TENANT_A, limit=2, offset=1)),
            [v2['sds_id'], v1['sds_id']])
        self.assertEqual(
            ids(self.store.overdue_sds(TENANT_A)), [v3['sds_id']])
        self.assertEqual(
            ids(self.store.overdue_sds(TENANT_A, site_label='Site-B')),
            [v3['sds_id']])
        self.assertEqual(
            self.store.overdue_sds(TENANT_A, limit=1, offset=1),
            {'items': [], 'count': 0, 'evaluated_at': iso(T0),
             'evaluated_date': '2026-12-22'})
        self.assertEqual(self.store.list_due_sds(TENANT_A), due)
        self.assertEqual(self.store.review_due(TENANT_A), due)
        self.assertEqual(
            self.store.list_overdue_sds(TENANT_A),
            self.store.overdue_sds(TENANT_A))

        for kwargs in (
            {'status': 'broken'}, {'status': SECRET_TEXT},
            {'due': 'yes'}, {'due': 1}, {'overdue': 'no'}, {'overdue': 0},
            {'chemical_label': ''}, {'chemical_label': SECRET_TEXT},
            {'supplier_label': ''}, {'supplier_label': SECRET_TEXT},
            {'site_label': '   '}, {'site_label': EMAIL_FIXTURE},
            {'limit': 0}, {'limit': 501}, {'limit': True},
            {'limit': '2'}, {'offset': -1}, {'offset': 100001},
            {'offset': True}, {'offset': '0'},
        ):
            with self.subTest(api='list', kwargs=kwargs):
                with self.assertRaises(sds.SdsValidationError) as caught:
                    self.store.list_sds(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for kwargs in (
            {'include_overdue': 'yes'}, {'include_overdue': 1},
            {'status': 'broken'}, {'status': SECRET_TEXT},
            {'chemical_label': SECRET_TEXT},
            {'supplier_label': SECRET_TEXT},
            {'site_label': PHONE_FIXTURE}, {'limit': 0}, {'limit': 501},
            {'offset': -1}, {'offset': 100001},
        ):
            with self.subTest(api='due', kwargs=kwargs):
                with self.assertRaises(sds.SdsValidationError) as caught:
                    self.store.due_sds(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for kwargs in (
            {'status': 'broken'}, {'chemical_label': SECRET_TEXT},
            {'supplier_label': SECRET_TEXT},
            {'site_label': EMAIL_FIXTURE}, {'limit': 0}, {'offset': -1},
        ):
            with self.subTest(api='overdue', kwargs=kwargs):
                with self.assertRaises(sds.SdsValidationError) as caught:
                    self.store.overdue_sds(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))

    def test_rollups_site_supplier_status_due_and_validation(self):
        a1 = self.create(
            chemical_label='Roll-A1', supplier_label='Absorbent',
            site_label='Site-A', review_due_date='2027-01-05')
        a2 = self.create(
            chemical_label='Roll-A2', supplier_label='Containment',
            site_label='Site-A', review_due_date=TODAY)
        b1 = self.create(
            chemical_label='Roll-B1', supplier_label='Absorbent',
            site_label='Site-B', review_due_date='2026-12-21')
        b2 = self.create(
            chemical_label='Roll-B2', supplier_label='Containment',
            site_label='Site-B', review_due_date='2026-12-20')
        self.store.archive_sds(
            TENANT_A, b2['sds_id'], actor=ACTOR_B,
            at=T0 + timedelta(minutes=1))
        a3 = self.create(
            chemical_label='Roll-A3', supplier_label='Neutralizer',
            site_label='Site-A', review_due_date='2027-01-21')
        self.store.supersede_sds(
            TENANT_A, a3['sds_id'], actor=ACTOR_B,
            at=T0 + timedelta(minutes=2))
        self.create(
            chemical_label='Roll-C1', supplier_label='Containment',
            site_label='Site-C', review_due_date='2027-01-22')

        site = self.store.rollup_sds(TENANT_A, group_by='site')
        self.assertEqual(site, {
            'tenant_id': TENANT_A,
            'evaluated_at': iso(T0),
            'evaluated_date': '2026-12-22',
            'group_by': 'site',
            'groups': [
                {'group_key': 'site-a', 'label': 'Site-A',
                 'sds_count': 3, 'active_count': 2,
                 'superseded_count': 1, 'archived_count': 0,
                 'in_warning_window_count': 2, 'due_count': 2,
                 'overdue_count': 0},
                {'group_key': 'site-b', 'label': 'Site-B',
                 'sds_count': 2, 'active_count': 1,
                 'superseded_count': 0, 'archived_count': 1,
                 'in_warning_window_count': 0, 'due_count': 1,
                 'overdue_count': 1},
                {'group_key': 'site-c', 'label': 'Site-C',
                 'sds_count': 1, 'active_count': 1,
                 'superseded_count': 0, 'archived_count': 0,
                 'in_warning_window_count': 0, 'due_count': 0,
                 'overdue_count': 0},
            ],
            'group_count': 3,
            'total_sds': 6,
            'active_count': 4,
            'superseded_count': 1,
            'archived_count': 1,
            'in_warning_window_count': 2,
            'due_count': 3,
            'overdue_count': 1,
        })
        self.assertEqual(self.store.site_rollup(TENANT_A), site)
        supplier = self.store.supplier_rollup(TENANT_A)
        self.assertEqual(
            [(g['group_key'], g['label'], g['sds_count'],
              g['active_count'], g['superseded_count'], g['archived_count'],
              g['in_warning_window_count'], g['due_count'],
              g['overdue_count']) for g in supplier['groups']],
            [('absorbent', 'Absorbent', 2, 2, 0, 0, 1, 2, 1),
             ('containment', 'Containment', 3, 2, 0, 1, 1, 1, 0),
             ('neutralizer', 'Neutralizer', 1, 0, 1, 0, 0, 0, 0)])
        self.assertEqual(supplier['total_sds'], 6)
        self.assertEqual(supplier['group_count'], 3)
        status = self.store.status_rollup(TENANT_A)
        self.assertEqual(
            [(g['group_key'], g['label'], g['sds_count'],
              g['active_count'], g['superseded_count'], g['archived_count'],
              g['in_warning_window_count'], g['due_count'],
              g['overdue_count']) for g in status['groups']],
            [('active', 'active', 4, 4, 0, 0, 2, 3, 1),
             ('archived', 'archived', 1, 0, 0, 1, 0, 0, 0),
             ('superseded', 'superseded', 1, 0, 1, 0, 0, 0, 0)])
        self.assertEqual(status['group_count'], 3)
        filtered_site = self.store.site_rollup(
            TENANT_A, site_label='Site-A')
        self.assertEqual(filtered_site['groups'], site['groups'][:1])
        self.assertEqual(filtered_site['total_sds'], 3)
        self.assertEqual(filtered_site['due_count'], 2)
        filtered_supplier = self.store.supplier_rollup(
            TENANT_A, status='active', due=True)
        self.assertEqual(
            [(g['group_key'], g['sds_count'], g['active_count'],
              g['in_warning_window_count'], g['due_count'],
              g['overdue_count']) for g in filtered_supplier['groups']],
            [('absorbent', 2, 2, 1, 2, 1),
             ('containment', 1, 1, 1, 1, 0)])
        self.assertEqual(filtered_supplier['total_sds'], 3)
        not_due = self.store.rollup_sds(TENANT_A, due=False)
        self.assertEqual(
            [(g['group_key'], g['sds_count'], g['active_count'],
              g['superseded_count'], g['archived_count'],
              g['in_warning_window_count'], g['due_count'],
              g['overdue_count']) for g in not_due['groups']],
            [('site-a', 1, 0, 1, 0, 0, 0, 0),
             ('site-b', 1, 0, 0, 1, 0, 0, 0),
             ('site-c', 1, 1, 0, 0, 0, 0, 0)])
        self.assertEqual(not_due['total_sds'], 3)
        overdue = self.store.rollup_sds(
            TENANT_A, group_by='site', overdue=True)
        self.assertEqual(
            [(g['group_key'], g['sds_count'], g['active_count'],
              g['due_count'], g['overdue_count'])
             for g in overdue['groups']],
            [('site-b', 1, 1, 1, 1)])
        empty = self.store.rollup_sds(TENANT_A, site_label='Site-Z')
        self.assertEqual(empty, {
            'tenant_id': TENANT_A,
            'evaluated_at': iso(T0),
            'evaluated_date': '2026-12-22',
            'group_by': 'site',
            'groups': [],
            'group_count': 0,
            'total_sds': 0,
            'active_count': 0,
            'superseded_count': 0,
            'archived_count': 0,
            'in_warning_window_count': 0,
            'due_count': 0,
            'overdue_count': 0,
        })
        for kwargs in (
            {'group_by': 'type'}, {'group_by': 'chemical'},
            {'group_by': None}, {'group_by': SECRET_TEXT},
            {'status': 'broken'}, {'status': SECRET_TEXT},
            {'due': 'yes'}, {'due': 1}, {'overdue': 'no'}, {'overdue': 0},
            {'chemical_label': SECRET_TEXT},
            {'supplier_label': SECRET_TEXT},
            {'site_label': PHONE_FIXTURE}, {'site_label': ''},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(sds.SdsValidationError) as caught:
                    self.store.rollup_sds(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))

    def test_strict_tenant_isolation_same_ids_labels_status_and_events(self):
        shared_id = sds.SDS_ID_PREFIX + 'a' * 24
        b_only_id = sds.SDS_ID_PREFIX + 'b' * 24
        shared_kwargs = dict(
            chemical_label='Shared-Chemical', supplier_label='Shared-Supplier',
            site_label='Shared-Site', revision_date=REVISION,
            review_due_date='2027-01-05', warning_window_days=30, at=T0)
        a = self.store.create_sds(
            TENANT_A, actor=ACTOR, sds_id=shared_id, **shared_kwargs)
        b = self.store.create_sds(
            TENANT_B, actor=ACTOR_B, sds_id=shared_id, **shared_kwargs)
        b_only = self.store.create_sds(
            TENANT_B, chemical_label='B-Only', supplier_label='B-Supplier',
            site_label='B-Site', revision_date=REVISION,
            review_due_date=TODAY, warning_window_days=0, actor=ACTOR_B,
            at=T0, sds_id=b_only_id)
        self.assertEqual(a['tenant_id'], TENANT_A)
        self.assertEqual(b['tenant_id'], TENANT_B)
        self.assertEqual(a['sds_id'], b['sds_id'])
        self.assertEqual(a['status'], 'active')
        self.assertEqual(b['status'], 'active')
        self.assertEqual(self.store.get_sds(TENANT_A, shared_id), a)
        self.assertEqual(self.store.get_sds(TENANT_B, shared_id), b)
        self.assertEqual(self.store.get_sds(TENANT_B, b_only_id), b_only)
        self.assertIsNone(self.store.get_sds(TENANT_A, b_only_id))
        self.assertIsNone(self.store.get_sds(
            TENANT_A, sds.SDS_ID_PREFIX + 'f' * 24))
        a_s = self.store.supersede_sds(
            TENANT_A, shared_id, actor=ACTOR_B, at=T0 + timedelta(hours=1))
        b_a = self.store.archive_sds(
            TENANT_B, shared_id, actor=ACTOR, at=T0 + timedelta(hours=2))
        self.assertEqual(a_s['status'], 'superseded')
        self.assertEqual(b_a['status'], 'archived')
        self.assertEqual(
            self.store.get_sds(
                TENANT_A, shared_id, at=T0 + timedelta(hours=1)), a_s)
        self.assertEqual(
            self.store.get_sds(
                TENANT_B, shared_id, at=T0 + timedelta(hours=2)), b_a)
        self.assertEqual(
            [item['sds_id'] for item in self.store.list_sds(
                TENANT_A)['items']], [shared_id])
        self.assertEqual(
            [item['sds_id'] for item in self.store.list_sds(
                TENANT_B)['items']], [shared_id, b_only_id])
        self.assertEqual(self.store.due_sds(TENANT_A)['items'], [])
        self.assertEqual(
            [item['sds_id'] for item in self.store.due_sds(
                TENANT_B)['items']], [b_only_id])
        self.assertEqual(self.store.overdue_sds(TENANT_B)['items'], [])
        self.assertEqual(self.store.list_sds(
            TENANT_A, site_label='B-Site'), {
                'items': [], 'count': 0, 'evaluated_at': iso(T0),
                'evaluated_date': '2026-12-22'})
        summary_a = self.store.site_rollup(TENANT_A)
        self.assertEqual(summary_a['total_sds'], 1)
        self.assertEqual(summary_a['superseded_count'], 1)
        self.assertEqual(summary_a['due_count'], 0)
        summary_b = self.store.site_rollup(TENANT_B)
        self.assertEqual(summary_b['total_sds'], 2)
        self.assertEqual(summary_b['active_count'], 1)
        self.assertEqual(summary_b['archived_count'], 1)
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
            'from_status': 'active', 'to_status': 'superseded',
            'revision': 2})
        self.assertEqual(events_b[2]['detail'], {
            'from_status': 'active', 'to_status': 'archived',
            'revision': 2})
        self.assertEqual(
            self.store.list_history(TENANT_A, sds_id=shared_id), events_a)
        self.assertEqual(
            self.store.list_history(TENANT_B, sds_id=shared_id),
            [events_b[0], events_b[2]])
        self.assertEqual(
            self.store.list_history(TENANT_A, sds_id=b_only_id), [])
        with self.assertRaises(sds.SdsConflictError):
            self.store.create_sds(
                TENANT_A, chemical_label='Shared-Chemical',
                supplier_label='Shared-Supplier', site_label='Shared-Site',
                revision_date=REVISION, review_due_date='2027-01-05',
                warning_window_days=30, at=T0, sds_id=shared_id)
        self.assertEqual(
            self.store.get_sds(
                TENANT_A, shared_id, at=T0 + timedelta(hours=1)), a_s)
        self.assertEqual(
            self.store.get_sds(
                TENANT_B, shared_id, at=T0 + timedelta(hours=2)), b_a)

    def test_clock_quota_id_generator_paths_closed_and_concurrency(self):
        for kwargs in (
            {'now': 'not-callable'}, {'id_generator': 'not-callable'},
            {'max_sds_per_tenant': 0}, {'max_sds_per_tenant': 5001},
            {'max_sds_per_tenant': True}, {'max_sds_per_tenant': '10'},
            {'max_sds_per_tenant': None},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(sds.SdsValidationError):
                    sds.PilotSdsRegistry(':memory:', **kwargs)

        for clock_value in (
            T0, iso(T0), '2026-12-22T08:00:00Z', T0.timestamp(),
        ):
            with self.subTest(clock_value=clock_value):
                with sds.PilotSdsRegistry(
                        ':memory:', now=lambda value=clock_value: value,
                        id_generator=next_id_generator()) as clock_store:
                    made = self.create(store=clock_store)
                    self.assertEqual(made['created_at'], iso(T0))
                    self.assertEqual(made['evaluated_at'], iso(T0))
                    self.assertEqual(
                        clock_store.list_history(TENANT_A)[0]['at'], iso(T0))
        with sds.PilotSdsRegistry(
                ':memory:', now=lambda: T0,
                id_generator=next_id_generator()) as at_store:
            aware = self.create(
                store=at_store, chemical_label='At-Datetime',
                at=T0 + timedelta(hours=2))
            offset_iso = self.create(
                store=at_store, chemical_label='At-Offset',
                at='2026-12-22T12:30:00+02:00')
            epoch = self.create(
                store=at_store, chemical_label='At-Epoch',
                at=datetime(2026, 12, 22, 11, 0, tzinfo=UTC).timestamp())
            self.assertEqual(aware['created_at'], iso(T0 + timedelta(hours=2)))
            self.assertEqual(offset_iso['created_at'],
                             iso(datetime(2026, 12, 22, 10, 30, tzinfo=UTC)))
            self.assertEqual(epoch['created_at'],
                             iso(datetime(2026, 12, 22, 11, 0, tzinfo=UTC)))
            timezone_boundary = self.create(
                store=at_store, chemical_label='At-Timezone',
                review_due_date='2026-12-22',
                at='2026-12-23T00:30:00+10:00')
            self.assertEqual(timezone_boundary['evaluated_date'],
                             '2026-12-22')
            self.assertTrue(timezone_boundary['is_due_today'])

        bad_clock = sds.PilotSdsRegistry(
            ':memory:', now=lambda: (_ for _ in ()).throw(
                RuntimeError(SECRET_TEXT)))
        self.addCleanup(bad_clock.close)
        with self.assertRaises(sds.SdsValidationError) as caught:
            self.create(store=bad_clock)
        self.assertEqual(str(caught.exception),
                         'SDS registry clock is invalid')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for generator in (
            lambda prefix: 123,
            lambda prefix: 'bad',
            lambda prefix: (_ for _ in ()).throw(RuntimeError(SECRET_TEXT)),
        ):
            gen_store = sds.PilotSdsRegistry(
                ':memory:', now=lambda: T0, id_generator=generator)
            self.addCleanup(gen_store.close)
            with self.assertRaises(sds.SdsValidationError) as caught:
                self.create(store=gen_store)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))

        calls = [0]

        def same_id(prefix):
            calls[0] += 1
            return sds.SDS_ID_PREFIX + 'a' * 24

        with sds.PilotSdsRegistry(
                ':memory:', now=lambda: T0,
                id_generator=same_id) as collision:
            first = self.create(store=collision)
            self.assertEqual(first['sds_id'], sds.SDS_ID_PREFIX + 'a' * 24)
            calls_before = calls[0]
            with self.assertRaises(sds.SdsStorageError) as caught:
                self.create(store=collision, chemical_label='Collision-Two')
            self.assertEqual(str(caught.exception),
                             'Could not allocate SDS id')
            self.assertEqual(calls[0],
                             calls_before + sds.ID_ALLOCATION_ATTEMPTS)
            self.assertEqual(len(collision.list_sds(TENANT_A)['items']), 1)
            self.assertEqual(len(collision.list_history(TENANT_A)), 1)

        with sds.PilotSdsRegistry(
                ':memory:', now=lambda: T0,
                id_generator=next_id_generator(),
                max_sds_per_tenant=2) as quota:
            q1 = self.create(store=quota, chemical_label='Quota-One')
            q2 = self.create(store=quota, chemical_label='Quota-Two')
            with self.assertRaises(sds.SdsLimitError) as caught:
                self.create(store=quota, chemical_label='Quota-Three')
            self.assertEqual(
                str(caught.exception),
                'SDS record limit reached for this tenant')
            self.assertEqual(caught.exception.status, 409)
            self.assertEqual(caught.exception.code, 'sds_limit')
            self.assertEqual(
                [item['sds_id'] for item in quota.list_sds(
                    TENANT_A)['items']],
                [q1['sds_id'], q2['sds_id']])
            self.assertEqual(len(quota.list_history(TENANT_A)), 2)
            other = self.create(
                tenant=TENANT_B, store=quota, chemical_label='Quota-Tenant-B')
            self.assertEqual(other['tenant_id'], TENANT_B)
            self.assertEqual(len(quota.list_sds(TENANT_B)['items']), 1)

        bad_dir = Path(self.tmp.name) / 'not-a-db'
        bad_dir.mkdir()
        with self.assertRaises(sds.SdsStorageError) as caught:
            sds.PilotSdsRegistry(bad_dir)
        self.assertEqual(str(caught.exception),
                         'SDS registry storage unavailable')
        self.assertNotIn(self.tmp.name, str(caught.exception))
        real_path = Path(self.tmp.name) / 'real-target.sqlite3'
        real_path.write_bytes(b'')
        link_path = Path(self.tmp.name) / 'link.sqlite3'
        link_path.symlink_to(real_path)
        with self.assertRaises(sds.SdsStorageError) as caught:
            sds.PilotSdsRegistry(link_path)
        self.assertNotIn(self.tmp.name, str(caught.exception))
        with self.assertRaises(sds.SdsStorageError):
            sds.PilotSdsRegistry('')

        closed = sds.PilotSdsRegistry(':memory:', now=lambda: T0)
        closed.close()
        closed.close()
        for action in (
            lambda: self.create(store=closed),
            lambda: closed.get_sds(TENANT_A, generated_id(1)),
            lambda: closed.list_sds(TENANT_A),
            lambda: closed.due_sds(TENANT_A),
            lambda: closed.overdue_sds(TENANT_A),
            lambda: closed.rollup_sds(TENANT_A),
            lambda: closed.list_history(TENANT_A),
            lambda: closed.set_status(
                TENANT_A, generated_id(1), 'superseded'),
        ):
            with self.assertRaises(sds.SdsStorageError):
                action()
        with sds.PilotSdsRegistry(
                ':memory:', now=lambda: T0,
                id_generator=next_id_generator()) as ctx_store:
            self.assertEqual(self.create(store=ctx_store)['sds_id'],
                             sds.SDS_ID_PREFIX + format(1, '024x'))

        with sds.PilotSdsRegistry(
                ':memory:', now=lambda: T0,
                id_generator=next_id_generator()) as concurrent:
            def worker(index):
                return concurrent.create_sds(
                    TENANT_A, chemical_label=f'Concurrent-{index}',
                    supplier_label='Concurrent-Supplier',
                    site_label='Site-Concurrent', revision_date=REVISION,
                    review_due_date='2027-01-05', warning_window_days=30,
                    actor=ACTOR, at=T0)

            with ThreadPoolExecutor(max_workers=4) as pool:
                results = list(pool.map(worker, range(6)))
            self.assertEqual(len(results), 6)
            self.assertEqual(len({result['sds_id'] for result in results}), 6)
            self.assertEqual(
                len(concurrent.list_sds(TENANT_A, limit=500)['items']), 6)
            self.assertEqual(len(concurrent.list_history(TENANT_A)), 6)

    def test_persistence_private_perms_triggers_schema_and_ast_guard(self):
        first = self.create(chemical_label='Persist-One')
        second = self.create(chemical_label='Persist-Two')
        superseded = self.store.supersede_sds(
            TENANT_A, second['sds_id'], actor=ACTOR_B,
            at=T0 + timedelta(hours=1))
        archived = self.store.archive_sds(
            TENANT_A, first['sds_id'], actor=ACTOR_B,
            at=T0 + timedelta(hours=2))
        sensitive = self.create(
            chemical_label='Sensitive-Actor', actor=SECRET_TEXT)
        self.assertEqual(sensitive['created_by'], sds.REDACTED)
        history = self.store.list_history(TENANT_A)
        self.assertEqual(len(history), 5)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.path.parent.stat().st_mode), 0o700)
        self.store.close()
        raw = self.path.read_bytes()
        self.assertNotIn(SECRET_MARKER.encode(), raw)
        self.assertNotIn(EMAIL_FIXTURE.encode(), raw)

        reopened = sds.PilotSdsRegistry(self.path, now=lambda: T0)
        self.addCleanup(reopened.close)
        self.assertEqual(
            reopened.get_sds(
                TENANT_A, first['sds_id'], at=T0 + timedelta(hours=2)),
            archived)
        self.assertEqual(
            reopened.get_sds(
                TENANT_A, second['sds_id'], at=T0 + timedelta(hours=1)),
            superseded)
        self.assertEqual(
            reopened.get_sds(TENANT_A, sensitive['sds_id']), sensitive)
        self.assertEqual(reopened.list_history(TENANT_A), history)

        with sqlite3.connect(self.path) as db:
            tables = {
                row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'")
                if not row[0].startswith('sqlite_')}
            self.assertEqual(
                tables, {sds.SDS_RECORDS_TABLE, sds.SDS_EVENTS_TABLE})
            record_columns = {
                row[1] for row in db.execute(
                    f'PRAGMA table_info({sds.SDS_RECORDS_TABLE})')}
            event_columns = {
                row[1] for row in db.execute(
                    f'PRAGMA table_info({sds.SDS_EVENTS_TABLE})')}
            forbidden = {
                'email', 'phone', 'address', 'person_label', 'customer',
                'contact', 'price', 'cost', 'currency', 'licence',
                'license', 'password', 'secret', 'token', 'notes',
                'description', 'sds_body', 'body', 'attachment',
                'hazard_class', 'ghs_classification', 'chemical_formula',
                'supplier_contact', 'certificate', 'device_id', 'feed_url',
            }
            self.assertFalse(
                (record_columns | event_columns) & forbidden)
            self.assertEqual(
                db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
            raw_bad = [
                (f'DELETE FROM {sds.SDS_RECORDS_TABLE}'
                 ' WHERE tenant_id=? AND sds_id=?',
                 (TENANT_A, first['sds_id'])),
                (f'UPDATE {sds.SDS_RECORDS_TABLE} SET chemical_label=?'
                 ' WHERE tenant_id=? AND sds_id=?',
                 ('Tampered', TENANT_A, first['sds_id'])),
                (f'UPDATE {sds.SDS_RECORDS_TABLE} SET supplier_label=?'
                 ' WHERE tenant_id=? AND sds_id=?',
                 ('Tampered', TENANT_A, first['sds_id'])),
                (f'UPDATE {sds.SDS_RECORDS_TABLE} SET site_label=?'
                 ' WHERE tenant_id=? AND sds_id=?',
                 ('Tampered', TENANT_A, first['sds_id'])),
                (f'UPDATE {sds.SDS_RECORDS_TABLE} SET revision_date=?'
                 ' WHERE tenant_id=? AND sds_id=?',
                 ('2030-01-01', TENANT_A, first['sds_id'])),
                (f'UPDATE {sds.SDS_RECORDS_TABLE} SET review_due_date=?'
                 ' WHERE tenant_id=? AND sds_id=?',
                 ('2030-01-01', TENANT_A, first['sds_id'])),
                (f'UPDATE {sds.SDS_RECORDS_TABLE} SET warning_window_days=warning_window_days+1'
                 ' WHERE tenant_id=? AND sds_id=?',
                 (TENANT_A, first['sds_id'])),
                (f'UPDATE {sds.SDS_RECORDS_TABLE} SET created_at=?'
                 ' WHERE tenant_id=? AND sds_id=?',
                 ('2030-01-01T00:00:00.000000+00:00', TENANT_A,
                  first['sds_id'])),
                (f'UPDATE {sds.SDS_RECORDS_TABLE} SET status=?'
                 ' WHERE tenant_id=? AND sds_id=?',
                 ('active', TENANT_A, first['sds_id'])),
                (f'UPDATE {sds.SDS_RECORDS_TABLE} SET status=?, revision=revision+1'
                 ' WHERE tenant_id=? AND sds_id=?',
                 ('superseded', TENANT_A, sensitive['sds_id'])),
                (f'UPDATE {sds.SDS_EVENTS_TABLE} SET actor=? WHERE event_id=1',
                 ('Tampered',)),
                (f'DELETE FROM {sds.SDS_EVENTS_TABLE}', ()),
            ]
            for sql, params in raw_bad:
                with self.subTest(sql=sql, params=params):
                    with self.assertRaises(sqlite3.IntegrityError):
                        db.execute(sql, params)
        self.assertEqual(
            reopened.get_sds(
                TENANT_A, first['sds_id'], at=T0 + timedelta(hours=2)),
            archived)
        self.assertEqual(
            reopened.get_sds(
                TENANT_A, second['sds_id'], at=T0 + timedelta(hours=1)),
            superseded)
        self.assertEqual(reopened.list_history(TENANT_A), history)

        source = Path(sds.__file__).read_text(encoding='utf-8')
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
        self.assertEqual(sds.STATUSES,
                         ('active', 'superseded', 'archived'))
        self.assertEqual(sds.ACTIVE_STATUSES, ('active',))
        self.assertEqual(sds.LEGAL_TRANSITIONS, {
            'active': ('superseded', 'archived'),
            'superseded': ('archived',),
            'archived': (),
        })
        self.assertEqual(sds.EVENT_ACTIONS, ('created', 'status_changed'))
        self.assertEqual(sds.GROUP_BYS, ('site', 'supplier', 'status'))
        self.assertEqual(sds.DUE_STATES,
                         ('inactive', 'not_due', 'due_soon', 'due_today',
                          'overdue'))
        self.assertEqual(sds.DEFAULT_WARNING_WINDOW_DAYS, 30)
        self.assertEqual(sds.MAX_WARNING_WINDOW_DAYS, 3650)
        self.assertEqual(sds.DEFAULT_MAX_SDS_PER_TENANT, 2000)
        self.assertEqual(sds.HARD_MAX_SDS_PER_TENANT, 5000)
        self.assertEqual(sds.MAX_LABEL_CHARS, 160)
        self.assertEqual(sds.MAX_LIST_LIMIT, 500)
        self.assertEqual(sds.MAX_LIST_OFFSET, 100000)
        self.assertIs(sds.SdsRegistry, sds.PilotSdsRegistry)
        self.assertIs(sds.PilotSdsStore, sds.PilotSdsRegistry)
        self.assertIs(sds.SdsStore, sds.PilotSdsRegistry)

    def test_determinism_no_external_calls_and_no_secret_storage(self):
        marker = Path(self.tmp.name) / 'synthetic-a425-target.txt'
        marker.write_text('SYNTHETIC-A425-NO-EXTERNAL-CALLS', encoding='utf-8')
        stdout = io.StringIO()
        stderr = io.StringIO()

        def run(store):
            first = self.create(
                store=store, chemical_label='  Chem-Det  ',
                supplier_label='Absorbent', site_label='Site-Det',
                review_due_date='2027-01-05', warning_window_days=30)
            second = self.create(
                store=store, chemical_label='Chem-Second',
                supplier_label='Containment', site_label='Site-Det',
                review_due_date=TODAY, warning_window_days=15,
                actor=SECRET_TEXT)
            third = self.create(
                store=store, chemical_label='Chem-Third',
                supplier_label='Neutralizer', site_label='Site-Det',
                review_due_date='2026-12-21', warning_window_days=30)
            superseded = store.supersede_sds(
                TENANT_A, second['sds_id'], actor=ACTOR_B,
                at=T0 + timedelta(minutes=1))
            return (
                first, second, third, superseded,
                store.list_sds(TENANT_A),
                store.due_sds(TENANT_A),
                store.overdue_sds(TENANT_A),
                store.rollup_sds(TENANT_A, group_by='site'),
                store.site_rollup(TENANT_A),
                store.supplier_rollup(TENANT_A),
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
            with sds.PilotSdsRegistry(
                    ':memory:', now=lambda: T0,
                    id_generator=next_id_generator()) as one, \
                 sds.PilotSdsRegistry(
                    ':memory:', now=lambda: T0,
                    id_generator=next_id_generator()) as two:
                result_one = run(one)
                result_two = run(two)
            self.assertEqual(result_one, result_two)
            self.assertEqual(result_one[0]['sds_id'], generated_id(1))
            self.assertEqual(result_one[1]['sds_id'], generated_id(2))
            self.assertEqual(result_one[2]['sds_id'], generated_id(3))
            self.assertEqual(result_one[0]['due_state'], 'due_soon')
            self.assertEqual(result_one[1]['due_state'], 'due_today')
            self.assertEqual(result_one[2]['due_state'], 'overdue')
            self.assertEqual(result_one[1]['created_by'], sds.REDACTED)
            self.assertEqual(result_one[3]['status'], 'superseded')
            self.assertEqual(result_one[3]['due_state'], 'inactive')
            self.assertEqual(result_one[3]['created_by'], sds.REDACTED)
            self.assertEqual(result_one[3]['updated_by'], ACTOR_B)
            self.assertEqual(result_one[7], result_one[8])
            self.assertEqual(result_one[7]['total_sds'], 3)
            self.assertEqual(result_one[7]['active_count'], 2)
            self.assertEqual(result_one[7]['superseded_count'], 1)
            self.assertEqual(result_one[7]['in_warning_window_count'], 1)
            self.assertEqual(result_one[7]['due_count'], 2)
            self.assertEqual(result_one[7]['overdue_count'], 1)
            for record in result_one[:4]:
                self.assertTrue(record['caller_supplied_only'])
                self.assertFalse(record['real_sds_content_retrieved'])
                self.assertFalse(
                    record['chemical_hazard_classification_performed'])
                self.assertFalse(record['safety_advice_provided'])
                self.assertFalse(record['regulatory_compliance_claimed'])
                self.assertFalse(record['certification_claimed'])
                self.assertFalse(record['live_document_feed'])
                self.assertEqual(record['external_calls'], 0)
                self.assertEqual(record['caller_supplied_notice'],
                                 sds.CALLER_SUPPLIED_NOTICE)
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
            'SYNTHETIC-A425-NO-EXTERNAL-CALLS')
        self.assertTrue(os.path.exists(marker))


if __name__ == '__main__':
    unittest.main()
