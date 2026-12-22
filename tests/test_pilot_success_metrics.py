"""A451 deterministic synthetic tests for tenant pilot success metrics backend.

Temp SQLite/in-memory fixtures and injected clocks only; no real customers,
pilots, production data, credentials, secrets, network, email, deployment or
external calls. Covers tenant-scoped pilot health metrics snapshots from
caller-supplied labelled records + imported usage/runway/ticket primitives:
active days, runway checks, alerts acknowledged, data freshness, support
tickets open/closed; deterministic caller-policy scoring with no invented
benchmarks/customer claims; unavailable labels; strict tenant isolation;
private SQLite 0600/0700 persistence; immutable snapshots/append-only events;
fixed secret-free errors; clock/id/quota/path/closed/concurrency handling;
determinism/no-external-calls/no-secret-storage guards.
"""
import ast
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, datetime, timedelta, timezone
import hashlib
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
import threading
import time
import unittest

from corridor_lifeline import pilot_success_metrics as sm

UTC = timezone.utc
T0 = datetime(2026, 12, 22, 8, 0, tzinfo=UTC)
TENANT_A = 'ten_a451_alpha'
TENANT_B = 'ten_a451_beta'
ACTOR = 'synthetic-success-coordinator'
SECRET_MARKER = 'SYNTHETIC-A451-SECRET-MARKER-4b7c'
SECRET_TEXT = 'token=' + SECRET_MARKER
EMAIL_FIXTURE = 'synthetic.person@example.test'
PHONE_FIXTURE = '+61 400 000 000'
URL_FIXTURE = 'https://example.test/synthetic'

SNAPSHOT_KEYS = {
    'snapshot_id', 'tenant_id', 'window_start', 'window_end',
    'evaluated_at', 'created_at', 'created_by', 'components',
    'input_labels', 'input_coverage', 'policy', 'score', 'score_status',
    'score_basis', 'score_components', 'unscored_components',
    'record_source', 'caller_supplied_only', 'no_invented_benchmarks',
    'customer_claims_made', 'external_calls', 'notice',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'snapshot_id', 'action', 'actor', 'at', 'detail',
}


def iso(value):
    return value.astimezone(UTC).isoformat(timespec='microseconds')


def generated_id(number):
    return sm.SNAPSHOT_ID_PREFIX + format(number, '024x')


def next_id_generator():
    counter = [0]

    def generate(prefix):
        counter[0] += 1
        return prefix + format(counter[0], '024x')

    return generate


class PilotSuccessMetricsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'success-metrics.sqlite3'
        self.clock = [T0]
        self.store = sm.PilotSuccessMetricsRegistry(
            self.path, now=lambda: self.clock[0],
            id_generator=next_id_generator())
        self.addCleanup(self.store.close)

    def valid_records(self):
        return {
            'active_days': {
                'source': 'observed',
                'items': ['2026-12-01', '2026-12-02T23:30:00-02:00'],
            },
            'runway_checks': {
                'source': 'observed',
                'items': [
                    {
                        'fuel_level_l': 185000, 'burn_lph': 4200,
                        'reserve_l': 50000, 'tank_capacity_l': 500000,
                        'measured_at': '2026-12-22T06:00:00+00:00',
                        'delivery_confirmed': False,
                    },
                    {
                        'fuel_level_l': 1, 'burn_lph': 0,
                        'reserve_l': 50000,
                        'measured_at': '2026-12-22T06:00:00+00:00',
                    },
                ],
            },
            'alerts_acknowledged': {
                'source': 'synthetic',
                'items': [
                    {'acknowledged': True, 'metric': 'api_calls',
                     'level': 'warning'},
                    {'acknowledged': False},
                ],
            },
            'data_freshness': {
                'source': 'observed',
                'items': [{'observed_at': '2026-12-22T07:00:00+00:00'}],
            },
            'support_tickets': {
                'source': 'observed',
                'items': [
                    {'status': 'open'}, {'status': 'resolved'},
                    {'status': 'closed'},
                ],
            },
        }

    def full_policy(self):
        return {
            'active_days': {
                'weight': 2, 'target': 4, 'direction': 'higher_better'},
            'runway_checks': {
                'weight': 1, 'target': 2, 'direction': 'higher_better'},
            'alerts_acknowledged': {
                'weight': 1, 'target': 2, 'direction': 'higher_better'},
            'data_freshness': {
                'weight': 1, 'target': 3600, 'direction': 'lower_better'},
            'support_tickets': {
                'weight': 1, 'target': 0, 'direction': 'lower_better'},
        }

    def create(self, tenant=TENANT_A, store=None, **overrides):
        target = self.store if store is None else store
        kwargs = {
            'records': self.valid_records(),
            'window_start': '2026-12-01',
            'window_end': '2026-12-31',
            'policy': self.full_policy(),
            'actor': ACTOR,
            'at': None,
            'snapshot_id': None,
        }
        kwargs.update(overrides)
        return target.create_snapshot(tenant, **kwargs)

    def expected_components(self):
        return {
            'active_days': {
                'label': 'observed', 'available': True, 'value': 2,
                'detail': {'record_count': 2},
            },
            'runway_checks': {
                'label': 'observed', 'available': True, 'value': 2,
                'detail': {'known_checks': 1, 'unknown_checks': 1},
            },
            'alerts_acknowledged': {
                'label': 'synthetic', 'available': True, 'value': 1,
                'detail': {'total_alerts': 2, 'unacknowledged_count': 1},
            },
            'data_freshness': {
                'label': 'observed', 'available': True, 'value': 3600.0,
                'detail': {
                    'latest_observed_at': iso(
                        datetime(2026, 12, 22, 7, 0, tzinfo=UTC)),
                    'observation_count': 1,
                },
            },
            'support_tickets': {
                'label': 'observed', 'available': True, 'value': 1,
                'detail': {
                    'open_count': 1, 'closed_count': 2, 'total_count': 3,
                },
            },
        }

    def test_create_exact_fields_labels_values_scoring_and_events(self):
        snapshot = self.create()
        self.assertEqual(set(snapshot), SNAPSHOT_KEYS)
        self.assertEqual(snapshot['snapshot_id'], generated_id(1))
        self.assertEqual(snapshot['tenant_id'], TENANT_A)
        self.assertEqual(snapshot['window_start'], '2026-12-01')
        self.assertEqual(snapshot['window_end'], '2026-12-31')
        self.assertEqual(snapshot['evaluated_at'], iso(T0))
        self.assertEqual(snapshot['created_at'], iso(T0))
        self.assertEqual(snapshot['created_by'], ACTOR)
        self.assertEqual(snapshot['components'], self.expected_components())
        self.assertEqual(snapshot['input_labels'], {
            'active_days': 'observed',
            'runway_checks': 'observed',
            'alerts_acknowledged': 'synthetic',
            'data_freshness': 'observed',
            'support_tickets': 'observed',
        })
        self.assertEqual(snapshot['input_coverage'], 'complete')
        self.assertEqual(snapshot['policy'], self.full_policy())
        self.assertEqual(snapshot['score'], 58.33)
        self.assertEqual(snapshot['score_status'], 'complete')
        self.assertEqual(snapshot['score_basis'], 'caller_supplied_policy')
        self.assertEqual(snapshot['score_components'], [
            {'component': 'active_days', 'label': 'observed', 'value': 2,
             'weight': 2, 'target': 4, 'direction': 'higher_better',
             'ratio': 0.5, 'contribution': 1.0},
            {'component': 'runway_checks', 'label': 'observed', 'value': 2,
             'weight': 1, 'target': 2, 'direction': 'higher_better',
             'ratio': 1.0, 'contribution': 1.0},
            {'component': 'alerts_acknowledged', 'label': 'synthetic',
             'value': 1, 'weight': 1, 'target': 2,
             'direction': 'higher_better', 'ratio': 0.5,
             'contribution': 0.5},
            {'component': 'data_freshness', 'label': 'observed',
             'value': 3600.0, 'weight': 1, 'target': 3600,
             'direction': 'lower_better', 'ratio': 1.0,
             'contribution': 1.0},
            {'component': 'support_tickets', 'label': 'observed',
             'value': 1, 'weight': 1, 'target': 0,
             'direction': 'lower_better', 'ratio': 0.0,
             'contribution': 0.0},
        ])
        self.assertEqual(snapshot['unscored_components'], {})
        self.assertEqual(snapshot['record_source'], 'caller_supplied_records')
        self.assertTrue(snapshot['caller_supplied_only'])
        self.assertTrue(snapshot['no_invented_benchmarks'])
        self.assertFalse(snapshot['customer_claims_made'])
        self.assertEqual(snapshot['external_calls'], 0)
        self.assertEqual(snapshot['notice'], sm.SUCCESS_METRICS_NOTICE)

        self.assertEqual(
            self.store.get_snapshot(TENANT_A, snapshot['snapshot_id']),
            snapshot)
        self.assertEqual(
            self.store.get(TENANT_A, snapshot['snapshot_id']), snapshot)
        self.assertEqual(self.store.list_snapshots(TENANT_A), {
            'items': [snapshot], 'count': 1,
        })
        self.assertEqual(self.store.latest_snapshot(TENANT_A), snapshot)
        self.assertEqual(self.store.latest(TENANT_A), snapshot)

        events = self.store.list_events(TENANT_A)
        self.assertEqual(len(events), 1)
        self.assertEqual(set(events[0]), EVENT_KEYS)
        self.assertEqual(events[0], {
            'event_id': 1,
            'tenant_id': TENANT_A,
            'snapshot_id': snapshot['snapshot_id'],
            'action': 'snapshot_created',
            'actor': ACTOR,
            'at': iso(T0),
            'detail': {
                'window_start': '2026-12-01',
                'window_end': '2026-12-31',
                'input_coverage': 'complete',
                'input_labels': snapshot['input_labels'],
                'score': 58.33,
                'score_status': 'complete',
            },
        })
        self.assertEqual(self.store.list_history(TENANT_A), events)
        self.assertEqual(self.store.list_audit(TENANT_A), events)

    def test_metric_derivations_and_unavailable_labeling(self):
        # active_days uses imported UTC period_bucket and distinct UTC dates.
        active_days = {
            'source': 'observed',
            'items': [
                '2026-12-01', date(2026, 12, 2),
                '2026-12-02T23:30:00-02:00',
                datetime(2026, 12, 3, 12, 0,
                         tzinfo=timezone(timedelta(hours=8))),
                '2026-12-04T00:30:00+00:00', '2026-12-01',
            ],
        }
        basic = {
            'fuel_level_l': 185000, 'burn_lph': 4200,
            'reserve_l': 50000, 'tank_capacity_l': 500000,
            'measured_at': '2026-12-22T06:00:00+00:00',
            'delivery_confirmed': False,
        }
        confirmed = {
            'fuel_level_l': 185000, 'burn_lph': 4200,
            'reserve_l': 50000, 'tank_capacity_l': 500000,
            'measured_at': '2026-12-22T06:00:00+00:00',
            'next_delivery_at': '2026-12-22T10:00:00+00:00',
            'next_delivery_l': 50000, 'delivery_confirmed': True,
        }
        runway_checks = {
            'source': 'observed',
            'items': [
                basic, confirmed, {},
                {'fuel_level_l': 1, 'burn_lph': 0, 'reserve_l': 50000,
                 'measured_at': '2026-12-22T06:00:00+00:00'},
            ],
        }
        alerts = {
            'source': 'synthetic',
            'items': [
                {'acknowledged': True, 'metric': 'api_calls',
                 'level': 'warning',
                 'acknowledged_at': '2026-12-22T07:00:00+00:00'},
                {'acknowledged': False},
                {'acknowledged': True, 'metric': 'documents',
                 'level': 'critical'},
                {'acknowledged': True, 'acknowledged_at': None},
            ],
        }
        freshness = {
            'source': 'observed',
            'items': [
                {'observed_at': '2026-12-22T05:00:00+00:00'},
                {'observed_at': '2026-12-22T07:30:00+00:00'},
            ],
        }
        tickets = {
            'source': 'observed',
            'items': [{'status': status}
                      for status in sm.SUPPORT_TICKET_STATUSES],
        }
        snapshot = self.create(records={
            'active_days': active_days,
            'runway_checks': runway_checks,
            'alerts_acknowledged': alerts,
            'data_freshness': freshness,
            'support_tickets': tickets,
        }, window_end='2026-12-05', policy=None)
        components = snapshot['components']
        self.assertEqual(components['active_days'], {
            'label': 'observed', 'available': True, 'value': 4,
            'detail': {'record_count': 6},
        })
        self.assertEqual(components['runway_checks'], {
            'label': 'observed', 'available': True, 'value': 4,
            'detail': {'known_checks': 2, 'unknown_checks': 2},
        })
        self.assertEqual(components['alerts_acknowledged'], {
            'label': 'synthetic', 'available': True, 'value': 3,
            'detail': {'total_alerts': 4, 'unacknowledged_count': 1},
        })
        self.assertEqual(components['data_freshness'], {
            'label': 'observed', 'available': True, 'value': 1800.0,
            'detail': {
                'latest_observed_at': iso(
                    datetime(2026, 12, 22, 7, 30, tzinfo=UTC)),
                'observation_count': 2,
            },
        })
        self.assertEqual(components['support_tickets'], {
            'label': 'observed', 'available': True, 'value': 4,
            'detail': {
                'open_count': 4, 'closed_count': 2, 'total_count': 6,
            },
        })
        self.assertEqual(snapshot['input_coverage'], 'complete')
        self.assertIsNone(snapshot['score'])
        self.assertEqual(snapshot['score_status'], 'unavailable')
        self.assertEqual(snapshot['score_basis'], 'none')
        self.assertEqual(snapshot['unscored_components'], {
            name: 'policy_missing' for name in sm.COMPONENT_NAMES})
        self.assertEqual(sm.TICKET_OPEN_STATUSES,
                         ('open', 'triaged', 'in_progress', 'waiting'))
        self.assertEqual(sm.TICKET_CLOSED_STATUSES, ('resolved', 'closed'))

        # Partial/unavailable labels, policy subset, and explicit unavailable.
        partial = self.create(
            records={
                'active_days': None,
                'runway_checks': {
                    'source': 'observed',
                    'items': [basic],
                },
                'alerts_acknowledged': {
                    'source': 'unavailable', 'items': [],
                },
            },
            policy={
                'runway_checks': {
                    'weight': 1, 'target': 2, 'direction': 'higher_better'},
                'active_days': {
                    'weight': 1, 'target': 2, 'direction': 'higher_better'},
            },
        )
        self.assertEqual(partial['input_labels'], {
            'active_days': 'unavailable',
            'runway_checks': 'observed',
            'alerts_acknowledged': 'unavailable',
            'data_freshness': 'unavailable',
            'support_tickets': 'unavailable',
        })
        self.assertEqual(partial['input_coverage'], 'partial')
        self.assertEqual(partial['components']['active_days'], {
            'label': 'unavailable', 'available': False, 'value': None,
            'detail': {},
        })
        self.assertEqual(partial['components']['alerts_acknowledged'], {
            'label': 'unavailable', 'available': False, 'value': None,
            'detail': {},
        })
        self.assertEqual(partial['score'], 50.0)
        self.assertEqual(partial['score_status'], 'partial')
        self.assertEqual(partial['score_basis'], 'caller_supplied_policy')
        self.assertEqual(partial['score_components'], [{
            'component': 'runway_checks', 'label': 'observed', 'value': 1,
            'weight': 1, 'target': 2, 'direction': 'higher_better',
            'ratio': 0.5, 'contribution': 0.5,
        }])
        self.assertEqual(partial['unscored_components'], {
            'active_days': 'input_unavailable',
            'alerts_acknowledged': 'input_unavailable',
            'data_freshness': 'input_unavailable',
            'support_tickets': 'input_unavailable',
        })

        # Missing records all unavailable; full policy but no available input.
        empty = self.create(records={})
        self.assertEqual(empty['input_coverage'], 'unavailable')
        self.assertEqual(empty['input_labels'], {
            name: 'unavailable' for name in sm.COMPONENT_NAMES})
        self.assertIsNone(empty['score'])
        self.assertEqual(empty['score_status'], 'unavailable')
        self.assertEqual(empty['score_basis'], 'caller_supplied_policy')
        self.assertEqual(empty['unscored_components'], {
            name: 'input_unavailable' for name in sm.COMPONENT_NAMES})
        self.assertEqual(empty['score_components'], [])
        for name in sm.COMPONENT_NAMES:
            self.assertEqual(empty['components'][name], {
                'label': 'unavailable', 'available': False, 'value': None,
                'detail': {},
            })

    def test_scoring_boundaries_weights_rounding_and_policy_validation(self):
        def days(count):
            return [f'2026-12-{day:02d}' for day in range(1, count + 1)]

        # higher_better ratio 0.5, score 50.0.
        snap = self.create(
            records={'active_days': {
                'source': 'observed', 'items': days(5)}},
            policy={'active_days': {
                'weight': 1, 'target': 10, 'direction': 'higher_better'}})
        self.assertEqual(snap['components']['active_days']['value'], 5)
        self.assertEqual(snap['score'], 50.0)
        self.assertEqual(snap['score_status'], 'partial')
        self.assertEqual(snap['score_components'][0]['ratio'], 0.5)
        self.assertEqual(snap['score_components'][0]['contribution'], 0.5)

        # higher_better zero value -> ratio 0.0 / score 0.0.
        zero = self.create(
            records={'alerts_acknowledged': {
                'source': 'observed',
                'items': [{'acknowledged': False}]}},
            policy={'alerts_acknowledged': {
                'weight': 1, 'target': 2, 'direction': 'higher_better'}})
        self.assertEqual(zero['score'], 0.0)
        self.assertEqual(zero['score_components'][0]['ratio'], 0.0)

        # higher_better above target caps at 1.0 / score 100.0.
        capped = self.create(
            records={'active_days': {
                'source': 'observed', 'items': days(10)}},
            policy={'active_days': {
                'weight': 1, 'target': 4, 'direction': 'higher_better'}})
        self.assertEqual(capped['score'], 100.0)
        self.assertEqual(capped['score_components'][0]['ratio'], 1.0)

        # lower_better: target 3600, age 7200 -> ratio 0.5.
        older = self.create(
            records={'data_freshness': {
                'source': 'observed',
                'items': [{'observed_at': iso(T0 - timedelta(hours=2))}]}},
            policy={'data_freshness': {
                'weight': 1, 'target': 3600, 'direction': 'lower_better'}})
        self.assertEqual(older['components']['data_freshness']['value'],
                         7200.0)
        self.assertEqual(older['score'], 50.0)
        self.assertEqual(older['score_components'][0]['ratio'], 0.5)

        # lower_better target 0: value 0.0 -> 1.0, value 5.0 -> 0.0.
        fresh_zero = self.create(
            records={'data_freshness': {
                'source': 'observed',
                'items': [{'observed_at': iso(T0)}]}},
            policy={'data_freshness': {
                'weight': 1, 'target': 0, 'direction': 'lower_better'}})
        self.assertEqual(fresh_zero['score'], 100.0)
        stale_zero = self.create(
            records={'data_freshness': {
                'source': 'observed',
                'items': [{'observed_at': iso(T0 - timedelta(seconds=5))}]}},
            policy={'data_freshness': {
                'weight': 1, 'target': 0, 'direction': 'lower_better'}})
        self.assertEqual(stale_zero['score'], 0.0)
        self.assertEqual(stale_zero['score_components'][0]['ratio'], 0.0)

        # Weighted combination and partial score_status.
        weighted = self.create(
            records={
                'active_days': {
                    'source': 'observed',
                    'items': ['2026-12-01', '2026-12-02']},
                'alerts_acknowledged': {
                    'source': 'observed',
                    'items': [{'acknowledged': True}]},
            },
            policy={
                'active_days': {
                    'weight': 3, 'target': 4, 'direction': 'higher_better'},
                'alerts_acknowledged': {
                    'weight': 1, 'target': 1, 'direction': 'higher_better'},
            })
        self.assertEqual(weighted['score'], 62.5)
        self.assertEqual(weighted['score_status'], 'partial')
        self.assertEqual(
            [c['contribution'] for c in weighted['score_components']],
            [1.5, 1.0])
        self.assertEqual(weighted['unscored_components'], {
            'data_freshness': 'input_unavailable',
            'runway_checks': 'input_unavailable',
            'support_tickets': 'input_unavailable',
        })

        # Ratio/score rounding to six/two decimals.
        rounded = self.create(
            records={'active_days': {
                'source': 'observed', 'items': ['2026-12-01']}},
            policy={'active_days': {
                'weight': 1, 'target': 3, 'direction': 'higher_better'}})
        self.assertEqual(rounded['score'], 33.33)
        self.assertEqual(rounded['score_components'][0]['ratio'], 0.333333)

        before = self.store.list_snapshots(TENANT_A, limit=500)
        before_events = self.store.list_events(TENANT_A, limit=500)
        valid_policy = {'active_days': {
            'weight': 1, 'target': 1, 'direction': 'higher_better'}}
        invalid_policies = [
            (), {}, 'policy', {'unknown': valid_policy['active_days']},
            {'active_days': []},
            {'active_days': {'weight': 1, 'target': 1}},
            {'active_days': {'weight': 1, 'target': 1,
                             'direction': 'higher_better', 'extra': 1}},
            {'active_days': {'weight': 0, 'target': 1,
                             'direction': 'higher_better'}},
            {'active_days': {'weight': -1, 'target': 1,
                             'direction': 'higher_better'}},
            {'active_days': {'weight': True, 'target': 1,
                             'direction': 'higher_better'}},
            {'active_days': {'weight': '1', 'target': 1,
                             'direction': 'higher_better'}},
            {'active_days': {'weight': float('nan'), 'target': 1,
                             'direction': 'higher_better'}},
            {'active_days': {'weight': float('inf'), 'target': 1,
                             'direction': 'higher_better'}},
            {'active_days': {'weight': 1001, 'target': 1,
                             'direction': 'higher_better'}},
            {'active_days': {'weight': 1, 'target': -1,
                             'direction': 'higher_better'}},
            {'active_days': {'weight': 1, 'target': True,
                             'direction': 'higher_better'}},
            {'active_days': {'weight': 1, 'target': '1',
                             'direction': 'higher_better'}},
            {'active_days': {'weight': 1, 'target': float('nan'),
                             'direction': 'higher_better'}},
            {'active_days': {'weight': 1, 'target': float('inf'),
                             'direction': 'higher_better'}},
            {'active_days': {'weight': 1, 'target': 0,
                             'direction': 'higher_better'}},
            {'active_days': {'weight': 1, 'target': 1,
                             'direction': 'up'}},
            {'active_days': {'weight': 1, 'target': 1,
                             'direction': SECRET_TEXT}},
        ]
        for policy in invalid_policies:
            with self.subTest(policy=policy):
                with self.assertRaises(
                        sm.SuccessMetricsValidationError) as caught:
                    self.create(policy=policy)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(
            self.store.list_snapshots(TENANT_A, limit=500), before)
        self.assertEqual(
            self.store.list_events(TENANT_A, limit=500), before_events)

    def test_window_and_input_validation_secret_free_failures(self):
        snapshot = self.create()
        before = self.store.list_snapshots(TENANT_A, limit=500)
        before_events = self.store.list_events(TENANT_A, limit=500)
        self.assertEqual(len(before['items']), 1)
        self.assertEqual(len(before_events), 1)
        base_kwargs = dict(
            records=self.valid_records(),
            window_start='2026-12-01', window_end='2026-12-31',
            policy=self.full_policy(), actor=ACTOR, at=None,
            snapshot_id=None)

        def check_error(overrides, *, extra=None, tenant=TENANT_A):
            kwargs = dict(base_kwargs)
            kwargs['records'] = self.valid_records()
            kwargs.update(overrides)
            if extra:
                kwargs.update(extra)
            with self.assertRaises(
                    sm.SuccessMetricsValidationError) as caught:
                self.store.create_snapshot(tenant, **kwargs)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            self.assertNotIn(SECRET_MARKER, str(caught.exception))

        invalid_tenants = (
            '', '   ', ' bad', 'bad tenant', 'x' * 201, None, 123,
            SECRET_TEXT, EMAIL_FIXTURE, PHONE_FIXTURE, True,
        )
        for tenant in invalid_tenants:
            with self.subTest(tenant=tenant):
                check_error({}, tenant=tenant)

        invalid_windows = [
            {'window_start': ''}, {'window_start': None},
            {'window_start': True}, {'window_start': 20261201},
            {'window_start': '2026-13-01'},
            {'window_start': '2026-02-30'},
            {'window_start': '2026-1-1'},
            {'window_start': datetime(2026, 12, 1)},
            {'window_start': '2026-12-31', 'window_end': '2026-12-01'},
            {'window_start': '2020-01-01', 'window_end': '2031-01-02'},
            {'window_end': SECRET_TEXT},
        ]
        for overrides in invalid_windows:
            with self.subTest(window=overrides):
                check_error(overrides)

        invalid_records = [
            {'records': None}, {'records': []}, {'records': 'records'},
            {'records': {'unknown': None}},
            {'records': {'active_days': []}},
            {'records': {'active_days': {}}},
            {'records': {'active_days': {
                'source': 'observed', 'items': ['2026-12-01'],
                'extra': SECRET_TEXT}}},
            {'records': {'active_days': {
                'source': 'observed', 'items': '2026-12-01'}}},
            {'records': {'active_days': {
                'source': 'unavailable', 'items': ['2026-12-01']}}},
            {'records': {'active_days': {
                'source': 'observed', 'items': []}}},
            {'records': {'active_days': {
                'source': 'synthetic', 'items': []}}},
            {'records': {'active_days': {
                'source': 'unknown', 'items': ['2026-12-01']}}},
            {'records': {'active_days': {
                'source': SECRET_TEXT, 'items': ['2026-12-01']}}},
            {'records': {'active_days': {
                'source': 'observed',
                'items': ['2026-12-01'] * (sm.MAX_RECORDS_PER_COMPONENT + 1)}}},
        ]
        for overrides in invalid_records:
            with self.subTest(records=overrides):
                check_error(overrides)

        def component_record(component, items, source='observed'):
            records = self.valid_records()
            records[component] = {'source': source, 'items': items}
            return {'records': records}

        invalid_active_days = ['', 'not-a-date', '2026-02-30',
                               '2026-12-01T00:00:00',
                               SECRET_TEXT, True, [], 123,
                               '2026-11-30', '2027-01-01',
                               datetime(2026, 12, 1)]
        for item in invalid_active_days:
            with self.subTest(active_day=item):
                check_error(component_record('active_days', [item]))
        for item in (SECRET_TEXT, b'bytes', 1.5):
            with self.subTest(runway_item=item):
                check_error(component_record('runway_checks', [item]))
        check_error(component_record('runway_checks', [{
            'fuel_level_l': 1, 'extra': SECRET_TEXT}]))

        invalid_alerts = [
            SECRET_TEXT,
            {},
            {'acknowledged': 'true'},
            {'acknowledged': 1},
            {'acknowledged': True, 'extra': SECRET_TEXT},
            {'acknowledged': True, 'acknowledged_at':
                datetime(2026, 12, 22, 7, 0)},
            {'acknowledged': False, 'acknowledged_at': iso(T0)},
            {'acknowledged': True, 'metric': 'unknown'},
            {'acknowledged': True, 'metric': SECRET_TEXT},
            {'acknowledged': True, 'level': 'info'},
            {'acknowledged': True, 'level': SECRET_TEXT},
        ]
        for item in invalid_alerts:
            with self.subTest(alert=item):
                check_error(component_record('alerts_acknowledged', [item]))

        invalid_freshness = [
            SECRET_TEXT, {}, {'observed_at': 'bad'},
            {'observed_at': datetime(2026, 12, 22, 7, 0)},
            {'observed_at': iso(T0 + timedelta(seconds=1))},
            {'observed_at': iso(T0), 'extra': SECRET_TEXT},
            {'observed_at': SECRET_TEXT},
        ]
        for item in invalid_freshness:
            with self.subTest(freshness=item):
                check_error(component_record('data_freshness', [item]))

        invalid_tickets = [
            SECRET_TEXT, {}, {'status': 'unknown'},
            {'status': SECRET_TEXT}, {'status': True},
            {'status': 'open', 'email': EMAIL_FIXTURE},
            {'status': 'open', 'secret': SECRET_TEXT},
        ]
        for item in invalid_tickets:
            with self.subTest(ticket=item):
                check_error(component_record('support_tickets', [item]))

        for overrides in (
            {'actor': ''}, {'actor': '   '}, {'actor': 123},
            {'actor': 'a' * 255}, {'actor': 'bad\nactor'},
            {'actor': True},
            {'snapshot_id': 'bad'},
            {'snapshot_id': sm.SNAPSHOT_ID_PREFIX + 'A' * 24},
            {'snapshot_id': sm.SNAPSHOT_ID_PREFIX + 'a' * 23},
            {'snapshot_id': 123}, {'snapshot_id': SECRET_TEXT},
        ):
            with self.subTest(overrides=overrides):
                check_error(overrides)

        for extra_key, extra_value in (
            ('email', EMAIL_FIXTURE), ('price', 10),
            ('customer', 'Synthetic-Customer'), ('contact', 'Synthetic'),
            ('secret', SECRET_TEXT), ('notes', SECRET_TEXT),
            ('raw_records', {}),
        ):
            with self.subTest(extra_key=extra_key):
                kwargs = dict(base_kwargs)
                kwargs['records'] = self.valid_records()
                kwargs[extra_key] = extra_value
                with self.assertRaises(
                        sm.SuccessMetricsValidationError) as caught:
                    self.store.create_snapshot(TENANT_A, **kwargs)
                self.assertEqual(str(caught.exception),
                                 'Unsupported fields are not accepted')
                self.assertNotIn(SECRET_MARKER, str(caught.exception))

        self.assertEqual(
            self.store.list_snapshots(TENANT_A, limit=500), before)
        self.assertEqual(
            self.store.list_events(TENANT_A, limit=500), before_events)

        # Date objects are accepted for window bounds.
        date_window = self.create(
            records={}, policy=None, window_start=date(2026, 12, 1),
            window_end=date(2026, 12, 31))
        self.assertEqual(date_window['window_start'], '2026-12-01')
        self.assertEqual(date_window['window_end'], '2026-12-31')
        self.assertEqual(snapshot['components']['active_days']['value'], 2)

    def test_tenant_isolation_same_ids_queries_filters_and_conflicts(self):
        shared_id = sm.SNAPSHOT_ID_PREFIX + 'a' * 24
        b_only_id = sm.SNAPSHOT_ID_PREFIX + 'b' * 24
        a1 = self.create(
            snapshot_id=shared_id, at=T0, actor=ACTOR)
        b1 = self.create(
            tenant=TENANT_B, snapshot_id=shared_id, at=T0,
            actor='synthetic-b-coordinator',
            records={
                'active_days': {
                    'source': 'observed',
                    'items': ['2026-12-01', '2026-12-02',
                              '2026-12-03', '2026-12-04'],
                },
            },
            policy={'active_days': {
                'weight': 1, 'target': 4, 'direction': 'higher_better'}})
        a2 = self.create(
            records={}, policy=None, window_start='2027-01-01',
            window_end='2027-01-31', at=T0 + timedelta(hours=1))
        b_only = self.create(
            tenant=TENANT_B, snapshot_id=b_only_id, records={},
            policy=None, at=T0 + timedelta(hours=2))

        self.assertEqual(a1['snapshot_id'], shared_id)
        self.assertEqual(b1['snapshot_id'], shared_id)
        self.assertEqual(a1['tenant_id'], TENANT_A)
        self.assertEqual(b1['tenant_id'], TENANT_B)
        self.assertNotEqual(a1['components'], b1['components'])
        self.assertEqual(a1['input_coverage'], 'complete')
        self.assertEqual(b1['input_coverage'], 'partial')
        self.assertEqual(a1['score'], 58.33)
        self.assertEqual(b1['score'], 100.0)
        self.assertEqual(self.store.get_snapshot(TENANT_A, shared_id), a1)
        self.assertEqual(self.store.get_snapshot(TENANT_B, shared_id), b1)
        self.assertEqual(
            self.store.get_snapshot(TENANT_B, b_only_id), b_only)
        self.assertIsNone(self.store.get_snapshot(TENANT_A, b_only_id))
        self.assertIsNone(self.store.get_snapshot(TENANT_B, a2['snapshot_id']))
        self.assertIsNone(self.store.get_snapshot(
            TENANT_A, sm.SNAPSHOT_ID_PREFIX + 'f' * 24))

        self.assertEqual(self.store.list_snapshots(TENANT_A), {
            'items': [a2, a1], 'count': 2,
        })
        self.assertEqual(self.store.list_snapshots(TENANT_B), {
            'items': [b_only, b1], 'count': 2,
        })
        self.assertEqual(
            self.store.list_snapshots(
                TENANT_A, window_start='2026-12-01')['items'], [a1])
        self.assertEqual(
            self.store.list_snapshots(
                TENANT_A, window_end='2026-12-31')['items'], [a1])
        self.assertEqual(
            self.store.list_snapshots(
                TENANT_A, score_status='complete')['items'], [a1])
        self.assertEqual(
            self.store.list_snapshots(
                TENANT_A, score_status='unavailable')['items'], [a2])
        self.assertEqual(
            self.store.list_snapshots(
                TENANT_A, input_coverage='complete')['items'], [a1])
        self.assertEqual(
            self.store.list_snapshots(
                TENANT_A, input_coverage='unavailable')['items'], [a2])
        self.assertEqual(
            self.store.list_snapshots(
                TENANT_A, limit=1)['items'], [a2])
        self.assertEqual(
            self.store.list_snapshots(
                TENANT_A, limit=1, offset=1)['items'], [a1])
        self.assertEqual(
            self.store.list_snapshots(
                TENANT_A, limit=1, offset=2),
            {'items': [], 'count': 0})
        self.assertEqual(self.store.latest_snapshot(TENANT_A), a2)
        self.assertEqual(self.store.latest_snapshot(TENANT_B), b_only)

        events_a = self.store.list_events(TENANT_A)
        events_b = self.store.list_events(TENANT_B)
        self.assertEqual(
            [event['tenant_id'] for event in events_a],
            [TENANT_A, TENANT_A])
        self.assertEqual(
            [event['snapshot_id'] for event in events_a],
            [shared_id, a2['snapshot_id']])
        self.assertEqual(
            [event['tenant_id'] for event in events_b],
            [TENANT_B, TENANT_B])
        self.assertEqual(
            [event['snapshot_id'] for event in events_b],
            [shared_id, b_only_id])
        self.assertEqual(
            self.store.list_events(TENANT_A, snapshot_id=shared_id),
            [events_a[0]])
        self.assertEqual(
            self.store.list_events(TENANT_B, snapshot_id=shared_id),
            [events_b[0]])
        self.assertEqual(
            self.store.list_events(TENANT_A, snapshot_id=b_only_id), [])
        self.assertEqual(
            self.store.list_events(TENANT_A, action='snapshot_created'),
            events_a)
        self.assertEqual(
            self.store.list_events(TENANT_A, limit=1, offset=1),
            [events_a[1]])
        self.assertEqual(
            self.store.list_history(TENANT_A), events_a)
        self.assertEqual(
            self.store.list_audit(TENANT_A), events_a)

        before_a = self.store.list_snapshots(TENANT_A, limit=500)
        before_events_a = self.store.list_events(TENANT_A, limit=500)
        with self.assertRaises(sm.SuccessMetricsConflictError) as caught:
            self.create(snapshot_id=shared_id)
        self.assertEqual(
            str(caught.exception),
            'Success metrics snapshot already exists')
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(caught.exception.code, 'success_metrics_conflict')
        self.assertEqual(
            self.store.list_snapshots(TENANT_A, limit=500), before_a)
        self.assertEqual(
            self.store.list_events(TENANT_A, limit=500), before_events_a)
        self.assertEqual(self.store.get_snapshot(TENANT_A, shared_id), a1)
        self.assertEqual(self.store.get_snapshot(TENANT_B, shared_id), b1)

        for kwargs in (
            {'window_start': ''}, {'window_start': SECRET_TEXT},
            {'window_end': 'bad'}, {'score_status': 'great'},
            {'score_status': SECRET_TEXT},
            {'input_coverage': 'full'},
            {'input_coverage': SECRET_TEXT},
            {'limit': 0}, {'limit': 501}, {'limit': True},
            {'limit': '2'}, {'offset': -1}, {'offset': 100001},
            {'offset': True}, {'offset': '0'},
        ):
            with self.subTest(list_snapshots=kwargs):
                with self.assertRaises(
                        sm.SuccessMetricsValidationError) as caught:
                    self.store.list_snapshots(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for kwargs in (
            {'snapshot_id': 'bad'}, {'snapshot_id': SECRET_TEXT},
            {'action': 'deleted'}, {'action': SECRET_TEXT},
            {'limit': 0}, {'limit': 501}, {'limit': True},
            {'limit': '2'}, {'offset': -1}, {'offset': 100001},
            {'offset': True}, {'offset': '0'},
        ):
            with self.subTest(list_events=kwargs):
                with self.assertRaises(
                        sm.SuccessMetricsValidationError) as caught:
                    self.store.list_events(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))

    def test_private_sqlite_perms_persistence_triggers_schema_ast_guard(self):
        first = self.create()
        second = self.create(
            records={}, policy=None, actor=SECRET_TEXT,
            at=T0 + timedelta(hours=1))
        third = self.create(
            records={}, policy=None, actor=EMAIL_FIXTURE,
            at=T0 + timedelta(hours=2))
        fourth = self.create(
            records={}, policy=None, actor=PHONE_FIXTURE,
            at=T0 + timedelta(hours=3))
        self.assertEqual(second['created_by'], sm.REDACTED)
        self.assertEqual(third['created_by'], sm.REDACTED)
        self.assertEqual(fourth['created_by'], sm.REDACTED)
        history = self.store.list_events(TENANT_A)
        self.assertEqual(len(history), 4)
        self.assertEqual(
            [event['actor'] for event in history],
            [ACTOR, sm.REDACTED, sm.REDACTED, sm.REDACTED])
        snapshots = self.store.list_snapshots(TENANT_A)
        self.assertEqual(snapshots['count'], 4)
        self.assertEqual(
            stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(
            stat.S_IMODE(self.path.parent.stat().st_mode), 0o700)
        self.store.close()
        raw = self.path.read_bytes()
        self.assertNotIn(SECRET_MARKER.encode(), raw)
        self.assertNotIn(EMAIL_FIXTURE.encode(), raw)
        self.assertNotIn(PHONE_FIXTURE.encode(), raw)

        reopened = sm.PilotSuccessMetricsRegistry(self.path, now=lambda: T0)
        self.addCleanup(reopened.close)
        self.assertEqual(
            reopened.get_snapshot(TENANT_A, first['snapshot_id']), first)
        self.assertEqual(
            reopened.get_snapshot(TENANT_A, second['snapshot_id']), second)
        self.assertEqual(
            reopened.get_snapshot(TENANT_A, third['snapshot_id']), third)
        self.assertEqual(
            reopened.get_snapshot(TENANT_A, fourth['snapshot_id']), fourth)
        self.assertEqual(reopened.list_snapshots(TENANT_A), snapshots)
        self.assertEqual(reopened.list_events(TENANT_A), history)

        with sqlite3.connect(self.path) as db:
            tables = {
                row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'")
                if not row[0].startswith('sqlite_')}
            self.assertEqual(tables, {
                sm.SNAPSHOTS_TABLE, sm.EVENTS_TABLE})
            trigger_names = {
                row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='trigger'")}
            self.assertEqual(trigger_names, {
                'trg_pilot_success_metrics_snapshots_no_delete',
                'trg_pilot_success_metrics_snapshots_immutable',
                'trg_pilot_success_metrics_events_no_update',
                'trg_pilot_success_metrics_events_no_delete',
            })
            snapshot_columns = {
                row[1] for row in db.execute(
                    f'PRAGMA table_info({sm.SNAPSHOTS_TABLE})')}
            event_columns = {
                row[1] for row in db.execute(
                    f'PRAGMA table_info({sm.EVENTS_TABLE})')}
            self.assertEqual(snapshot_columns, {
                'tenant_id', 'snapshot_id', 'window_start', 'window_end',
                'evaluated_at', 'created_at', 'created_by', 'score',
                'score_status', 'input_coverage', 'payload_json',
            })
            self.assertEqual(event_columns, {
                'event_id', 'tenant_id', 'snapshot_id', 'action', 'actor',
                'at', 'detail',
            })
            forbidden = {
                'email', 'phone', 'address', 'person_label', 'customer',
                'contact', 'price', 'cost', 'currency', 'licence',
                'license', 'password', 'secret', 'token', 'notes',
                'description', 'serial_number', 'raw_records', 'raw_inputs',
            }
            self.assertFalse(
                (snapshot_columns | event_columns) & forbidden)
            self.assertEqual(
                db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
            raw_bad = [
                (f'DELETE FROM {sm.SNAPSHOTS_TABLE}'
                 ' WHERE tenant_id=? AND snapshot_id=?',
                 (TENANT_A, first['snapshot_id'])),
                (f'UPDATE {sm.SNAPSHOTS_TABLE} SET payload_json=?'
                 ' WHERE tenant_id=? AND snapshot_id=?',
                 ('{}', TENANT_A, first['snapshot_id'])),
                (f'UPDATE {sm.SNAPSHOTS_TABLE} SET score=?'
                 ' WHERE tenant_id=? AND snapshot_id=?',
                 (0.0, TENANT_A, first['snapshot_id'])),
                (f'UPDATE {sm.SNAPSHOTS_TABLE} SET tenant_id=?'
                 ' WHERE tenant_id=? AND snapshot_id=?',
                 (TENANT_B, TENANT_A, first['snapshot_id'])),
                (f'UPDATE {sm.EVENTS_TABLE} SET actor=? WHERE event_id=1',
                 ('Tampered',)),
                (f'UPDATE {sm.EVENTS_TABLE} SET detail=? WHERE event_id=1',
                 ('{}',)),
                (f'DELETE FROM {sm.EVENTS_TABLE}', ()),
            ]
            for sql, params in raw_bad:
                with self.subTest(sql=sql, params=params):
                    with self.assertRaises(sqlite3.IntegrityError):
                        db.execute(sql, params)
        self.assertEqual(reopened.list_snapshots(TENANT_A), snapshots)
        self.assertEqual(reopened.list_events(TENANT_A), history)

        source = Path(sm.__file__).read_text(encoding='utf-8')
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
            'secrets', 'sqlite3', 'threading', 'time',
            '.fuel_ingestion', '.pilot_support_tickets',
            '.pilot_usage_alerts', '.pilot_usage_metering', '.tenant_auth',
        })
        for forbidden_module in (
            'socket', 'urllib', 'http', 'requests', 'httpx', 'aiohttp',
            'smtplib', 'subprocess', 'email',
        ):
            self.assertNotIn(forbidden_module, imports)
        self.assertEqual(sm.COMPONENT_NAMES, (
            'active_days', 'runway_checks', 'alerts_acknowledged',
            'data_freshness', 'support_tickets'))
        self.assertEqual(sm.METRIC_NAMES, sm.COMPONENT_NAMES)
        self.assertEqual(sm.INPUT_LABELS,
                         ('synthetic', 'observed', 'unavailable'))
        self.assertEqual(sm.SCORE_DIRECTIONS,
                         ('higher_better', 'lower_better'))
        self.assertEqual(sm.SCORE_STATUSES,
                         ('complete', 'partial', 'unavailable'))
        self.assertEqual(sm.INPUT_COVERAGES,
                         ('complete', 'partial', 'unavailable'))
        self.assertEqual(sm.SNAPSHOTS_TABLE,
                         'pilot_success_metrics_snapshots')
        self.assertEqual(sm.EVENTS_TABLE,
                         'pilot_success_metrics_events')
        self.assertEqual(sm.SNAPSHOT_ID_PREFIX, 'psm_')
        self.assertEqual(sm.SNAPSHOT_ID_PATTERN,
                         r'^psm_[0-9a-f]{24}$')
        self.assertEqual(sm.EVENT_ACTIONS, ('snapshot_created',))
        self.assertEqual(sm.TICKET_CLOSED_STATUSES,
                         ('resolved', 'closed'))
        self.assertEqual(sm.TICKET_OPEN_STATUSES,
                         ('open', 'triaged', 'in_progress', 'waiting'))
        self.assertEqual(sm.SUPPORT_TICKET_STATUSES, (
            'open', 'triaged', 'in_progress', 'waiting', 'resolved',
            'closed'))
        self.assertEqual(sm.USAGE_METRICS,
                         ('api_calls', 'documents', 'exports'))
        self.assertEqual(sm.ALERT_LEVELS, ('warning', 'critical'))
        self.assertEqual(sm.DEFAULT_MAX_SNAPSHOTS_PER_TENANT, 1000)
        self.assertEqual(sm.HARD_MAX_SNAPSHOTS_PER_TENANT, 5000)
        self.assertEqual(sm.MAX_TENANT_ID_LENGTH, 200)
        self.assertEqual(sm.MAX_ACTOR_CHARS, 254)
        self.assertEqual(sm.MAX_RECORDS_PER_COMPONENT, 5000)
        self.assertEqual(sm.MAX_WINDOW_DAYS, 3660)
        self.assertEqual(sm.MAX_POLICY_WEIGHT, 1000)
        self.assertEqual(sm.DEFAULT_LIST_LIMIT, 200)
        self.assertEqual(sm.MAX_LIST_LIMIT, 500)
        self.assertEqual(sm.MAX_LIST_OFFSET, 100000)
        self.assertEqual(sm.ID_ALLOCATION_ATTEMPTS, 8)
        self.assertEqual(sm.REDACTED, '[REDACTED]')
        self.assertIn('caller-supplied',
                      sm.SUCCESS_METRICS_NOTICE.lower())
        self.assertIn('no benchmark',
                      sm.SUCCESS_METRICS_NOTICE.lower())
        self.assertEqual(sm.SuccessMetricsStorageError.status, 503)
        self.assertEqual(sm.SuccessMetricsStorageError.code,
                         'success_metrics_storage_unavailable')
        self.assertEqual(sm.SuccessMetricsLimitError.status, 409)
        self.assertEqual(sm.SuccessMetricsLimitError.code,
                         'success_metrics_limit')
        self.assertEqual(sm.SuccessMetricsConflictError.status, 409)
        self.assertEqual(sm.SuccessMetricsConflictError.code,
                         'success_metrics_conflict')
        self.assertEqual(sm.SuccessMetricsNotFoundError.status, 404)
        self.assertEqual(sm.SuccessMetricsNotFoundError.code,
                         'success_metrics_not_found')
        self.assertEqual(sm.SuccessMetricsValidationError.status, 422)
        self.assertEqual(sm.SuccessMetricsValidationError.code,
                         'success_metrics_validation_error')
        self.assertIs(sm.SuccessMetricsRegistry,
                      sm.PilotSuccessMetricsRegistry)
        self.assertIs(sm.PilotSuccessMetricsStore,
                      sm.PilotSuccessMetricsRegistry)
        self.assertIs(sm.SuccessMetricsStore,
                      sm.PilotSuccessMetricsRegistry)

    def test_clock_ids_quota_paths_closed_and_concurrency(self):
        for kwargs in (
            {'now': 'not-callable'}, {'id_generator': 'not-callable'},
            {'max_snapshots_per_tenant': 0},
            {'max_snapshots_per_tenant': 5001},
            {'max_snapshots_per_tenant': True},
            {'max_snapshots_per_tenant': '10'},
            {'max_snapshots_per_tenant': None},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(sm.SuccessMetricsValidationError):
                    sm.PilotSuccessMetricsRegistry(':memory:', **kwargs)

        for clock_value in (
            T0, iso(T0), '2026-12-22T08:00:00Z', T0.timestamp(),
        ):
            with self.subTest(clock_value=clock_value):
                with sm.PilotSuccessMetricsRegistry(
                        ':memory:', now=lambda value=clock_value: value,
                        id_generator=next_id_generator()) as clock_store:
                    made = self.create(
                        store=clock_store, records={}, policy=None,
                        actor=None)
                    self.assertEqual(made['snapshot_id'], generated_id(1))
                    self.assertEqual(made['evaluated_at'], iso(T0))
                    self.assertEqual(made['created_at'], iso(T0))
                    self.assertEqual(made['created_by'], 'system')
                    self.assertEqual(
                        clock_store.list_events(TENANT_A)[0]['at'], iso(T0))

        with sm.PilotSuccessMetricsRegistry(
                ':memory:', now=lambda: T0,
                id_generator=next_id_generator()) as at_store:
            aware = self.create(
                store=at_store, records={}, policy=None,
                at=T0 + timedelta(hours=2))
            offset = self.create(
                store=at_store, records={}, policy=None,
                at='2026-12-22T12:30:00+02:00')
            epoch = self.create(
                store=at_store, records={}, policy=None,
                at=datetime(2027, 1, 1, 0, 0,
                            tzinfo=UTC).timestamp())
            offset_fresh = self.create(
                store=at_store,
                records={'data_freshness': {
                    'source': 'observed',
                    'items': [{'observed_at': iso(T0 - timedelta(hours=1))}],
                }},
                policy=None, at='2026-12-22T12:30:00+02:00')
            self.assertEqual(aware['evaluated_at'],
                             iso(T0 + timedelta(hours=2)))
            self.assertEqual(offset['evaluated_at'],
                             iso(datetime(2026, 12, 22, 10, 30,
                                          tzinfo=UTC)))
            self.assertEqual(epoch['evaluated_at'],
                             iso(datetime(2027, 1, 1, 0, 0, tzinfo=UTC)))
            self.assertEqual(
                offset_fresh['components']['data_freshness']['value'],
                12600.0)

        bad_clock = sm.PilotSuccessMetricsRegistry(
            ':memory:', now=lambda: (_ for _ in ()).throw(
                RuntimeError(SECRET_TEXT)))
        self.addCleanup(bad_clock.close)
        with self.assertRaises(sm.SuccessMetricsValidationError) as caught:
            self.create(store=bad_clock, records={}, policy=None)
        self.assertEqual(
            str(caught.exception),
            'Success metrics registry clock is invalid')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(bad_clock.list_events(TENANT_A), [])

        for generator in (
            lambda prefix: 123,
            lambda prefix: 'bad',
            lambda prefix: (_ for _ in ()).throw(
                RuntimeError(SECRET_TEXT)),
        ):
            gen_store = sm.PilotSuccessMetricsRegistry(
                ':memory:', now=lambda: T0, id_generator=generator)
            self.addCleanup(gen_store.close)
            with self.assertRaises(sm.SuccessMetricsValidationError) as caught:
                self.create(store=gen_store, records={}, policy=None)
            self.assertEqual(
                str(caught.exception),
                'Success metrics id generator is invalid')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            self.assertEqual(
                gen_store.list_snapshots(TENANT_A)['items'], [])
            self.assertEqual(gen_store.list_events(TENANT_A), [])

        seen_prefixes = []

        def prefix_generator(prefix):
            seen_prefixes.append(prefix)
            return prefix + 'b' * 24

        with sm.PilotSuccessMetricsRegistry(
                ':memory:', now=lambda: T0,
                id_generator=prefix_generator) as prefix_store:
            prefixed = self.create(
                store=prefix_store, records={}, policy=None)
        self.assertEqual(seen_prefixes, [sm.SNAPSHOT_ID_PREFIX])
        self.assertEqual(
            prefixed['snapshot_id'], sm.SNAPSHOT_ID_PREFIX + 'b' * 24)

        calls = [0]

        def same_id(prefix):
            calls[0] += 1
            return sm.SNAPSHOT_ID_PREFIX + 'a' * 24

        with sm.PilotSuccessMetricsRegistry(
                ':memory:', now=lambda: T0,
                id_generator=same_id) as collision:
            first_collision = self.create(
                store=collision, records={}, policy=None)
            self.assertEqual(
                first_collision['snapshot_id'],
                sm.SNAPSHOT_ID_PREFIX + 'a' * 24)
            calls_before = calls[0]
            with self.assertRaises(sm.SuccessMetricsStorageError) as caught:
                self.create(store=collision, records={}, policy=None)
            self.assertEqual(
                str(caught.exception),
                'Could not allocate success metrics snapshot id')
            self.assertEqual(caught.exception.status, 503)
            self.assertEqual(caught.exception.code,
                             'success_metrics_storage_unavailable')
            self.assertEqual(
                calls[0], calls_before + sm.ID_ALLOCATION_ATTEMPTS)
            self.assertEqual(
                collision.list_snapshots(TENANT_A)['count'], 1)
            self.assertEqual(len(collision.list_events(TENANT_A)), 1)

        with sm.PilotSuccessMetricsRegistry(
                ':memory:', now=lambda: T0,
                id_generator=next_id_generator(),
                max_snapshots_per_tenant=2) as quota:
            q1 = self.create(store=quota, records={}, policy=None)
            q2 = self.create(store=quota, records={}, policy=None)
            with self.assertRaises(sm.SuccessMetricsLimitError) as caught:
                self.create(store=quota, records={}, policy=None)
            self.assertEqual(
                str(caught.exception),
                'Success metrics snapshot limit reached for this tenant')
            self.assertEqual(caught.exception.status, 409)
            self.assertEqual(caught.exception.code, 'success_metrics_limit')
            self.assertEqual(
                [item['snapshot_id'] for item in quota.list_snapshots(
                    TENANT_A)['items']],
                [q1['snapshot_id'], q2['snapshot_id']])
            self.assertEqual(len(quota.list_events(TENANT_A)), 2)
            other = self.create(
                tenant=TENANT_B, store=quota, records={}, policy=None)
            self.assertEqual(other['tenant_id'], TENANT_B)
            self.assertEqual(other['snapshot_id'], generated_id(3))
            self.assertEqual(
                quota.list_snapshots(TENANT_B)['count'], 1)
            self.assertEqual(len(quota.list_events(TENANT_B)), 1)

        bad_dir = Path(self.tmp.name) / 'not-a-db'
        bad_dir.mkdir()
        for bad_path in (bad_dir, None, ''):
            with self.subTest(bad_path=bad_path):
                with self.assertRaises(
                        sm.SuccessMetricsStorageError) as caught:
                    sm.PilotSuccessMetricsRegistry(bad_path)
                self.assertEqual(
                    str(caught.exception),
                    'Success metrics registry storage unavailable')
                self.assertNotIn(self.tmp.name, str(caught.exception))
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        real_path = Path(self.tmp.name) / 'real-target.sqlite3'
        real_path.write_bytes(b'')
        link_path = Path(self.tmp.name) / 'link.sqlite3'
        link_path.symlink_to(real_path)
        with self.assertRaises(sm.SuccessMetricsStorageError) as caught:
            sm.PilotSuccessMetricsRegistry(link_path)
        self.assertEqual(
            str(caught.exception),
            'Success metrics registry storage unavailable')
        self.assertNotIn(self.tmp.name, str(caught.exception))
        self.assertEqual(real_path.read_bytes(), b'')

        closed = sm.PilotSuccessMetricsRegistry(':memory:', now=lambda: T0)
        closed.close()
        closed.close()
        for action in (
            lambda: self.create(store=closed, records={}, policy=None),
            lambda: closed.get_snapshot(TENANT_A, generated_id(1)),
            lambda: closed.list_snapshots(TENANT_A),
            lambda: closed.latest_snapshot(TENANT_A),
            lambda: closed.list_events(TENANT_A),
        ):
            with self.assertRaises(sm.SuccessMetricsStorageError) as caught:
                action()
            self.assertEqual(
                str(caught.exception),
                'Success metrics registry storage unavailable')
        with sm.PilotSuccessMetricsRegistry(
                ':memory:', now=lambda: T0,
                id_generator=next_id_generator()) as ctx_store:
            made_ctx = self.create(
                store=ctx_store, records={}, policy=None)
            self.assertEqual(
                made_ctx['snapshot_id'], generated_id(1))
        with self.assertRaises(sm.SuccessMetricsStorageError):
            ctx_store.list_snapshots(TENANT_A)

        lock = threading.Lock()
        counter = [0]

        def thread_safe_generator(prefix):
            with lock:
                counter[0] += 1
                return prefix + format(counter[0], '024x')

        with sm.PilotSuccessMetricsRegistry(
                ':memory:', now=lambda: T0,
                id_generator=thread_safe_generator) as concurrent:
            def worker(_index):
                return concurrent.create_snapshot(
                    TENANT_A, records={},
                    window_start='2026-12-01', window_end='2026-12-31',
                    policy=None, actor=ACTOR, at=T0)

            with ThreadPoolExecutor(max_workers=4) as pool:
                results = list(pool.map(worker, range(6)))
            self.assertEqual(len(results), 6)
            self.assertEqual(len({
                result['snapshot_id'] for result in results}), 6)
            self.assertTrue(all(
                result['snapshot_id'].startswith(sm.SNAPSHOT_ID_PREFIX)
                for result in results))
            self.assertEqual(
                concurrent.list_snapshots(TENANT_A, limit=500)['count'], 6)
            self.assertEqual(
                len(concurrent.list_events(TENANT_A, limit=500)), 6)

    def test_determinism_no_external_calls_and_no_secret_storage(self):
        marker = Path(self.tmp.name) / 'synthetic-a451-target.txt'
        marker.write_text('SYNTHETIC-A451-NO-EXTERNAL-CALLS',
                          encoding='utf-8')
        stdout = io.StringIO()
        stderr = io.StringIO()

        def run(store):
            first = self.create(
                store=store, records=self.valid_records(),
                policy=self.full_policy(), at=T0)
            second = self.create(
                store=store,
                records={'active_days': {
                    'source': 'observed',
                    'items': ['2026-12-01', '2026-12-02']}},
                policy={'active_days': {
                    'weight': 1, 'target': 2,
                    'direction': 'higher_better'}},
                actor=SECRET_TEXT, at=T0 + timedelta(minutes=5))
            return (
                first, second,
                store.list_snapshots(TENANT_A),
                store.latest_snapshot(TENANT_A),
                store.list_events(TENANT_A),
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
            with sm.PilotSuccessMetricsRegistry(
                    ':memory:', now=lambda: T0,
                    id_generator=next_id_generator()) as one, \
                 sm.PilotSuccessMetricsRegistry(
                    ':memory:', now=lambda: T0,
                    id_generator=next_id_generator()) as two:
                result_one = run(one)
                result_two = run(two)
            self.assertEqual(result_one, result_two)
            first, second, listed, latest, events = result_one
            self.assertEqual(first['snapshot_id'], generated_id(1))
            self.assertEqual(second['snapshot_id'], generated_id(2))
            self.assertEqual(first['score'], 58.33)
            self.assertEqual(second['score'], 100.0)
            self.assertEqual(second['score_status'], 'partial')
            self.assertEqual(second['created_by'], sm.REDACTED)
            self.assertEqual(events[1]['actor'], sm.REDACTED)
            self.assertEqual(latest, second)
            self.assertEqual(listed['items'], [second, first])
            self.assertEqual(len(events), 2)
            self.assertTrue(first['caller_supplied_only'])
            self.assertTrue(first['no_invented_benchmarks'])
            self.assertFalse(first['customer_claims_made'])
            self.assertEqual(first['external_calls'], 0)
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
            'SYNTHETIC-A451-NO-EXTERNAL-CALLS')
        self.assertTrue(os.path.exists(marker))


if __name__ == '__main__':
    unittest.main()
