"""A401 deterministic synthetic tests for tenant dust monitoring registry.

Temp SQLite/in-memory fixtures and injected clocks only; no real dust sensors,
monitors, people, customers, contacts, prices, secrets, network, email,
provider, deployment or external calls. Covers tenant dust readings
(site/monitor/unit labels, period, bounded particulate value and caller
warning/critical thresholds), inclusive deterministic alert flags, list/alerts
filters, unit-safe deterministic rollups, append-only history, strict tenant
isolation, immutable/no-delete triggers, private storage, clock/id/cap failure
paths, deterministic equality and caller-supplied/no-compliance honesty flags.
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

from corridor_lifeline import pilot_dust_monitoring as dm

UTC = timezone.utc
T0 = datetime(2026, 12, 22, 8, 0, tzinfo=UTC)
TENANT_A = 'ten_a401_alpha'
TENANT_B = 'ten_a401_beta'
ACTOR = 'synthetic-dust-coordinator'
ACTOR_B = 'synthetic-supervisor'
SECRET_MARKER = 'SYNTHETIC-A401-SECRET-MARKER-7b2a'
SECRET_TEXT = 'token=' + SECRET_MARKER
EMAIL_FIXTURE = 'synthetic.person@example.test'
PHONE_FIXTURE = '+61 400 000 000'
URL_FIXTURE = 'https://example.test/synthetic'

READING_KEYS = {
    'reading_id', 'tenant_id', 'site_label', 'monitor_label', 'period',
    'unit_label', 'particulate_value', 'warning_threshold',
    'critical_threshold', 'alert_level', 'is_normal', 'is_warning',
    'is_critical', 'threshold_exceeded', 'warning_exceeded',
    'critical_exceeded', 'created_at', 'created_by', 'record_source',
    'caller_supplied_only', 'live_sensor_integration',
    'regulatory_compliance_claimed', 'caller_supplied_notice',
    'external_calls',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'reading_id', 'action', 'actor', 'at', 'detail',
}


def iso(value):
    return value.astimezone(UTC).isoformat(timespec='microseconds')


def generated_id(number):
    return dm.READING_ID_PREFIX + format(number, '024x')


def next_id_generator():
    counter = [0]

    def generate(prefix):
        counter[0] += 1
        return prefix + format(counter[0], '024x')

    return generate


class PilotDustMonitoringTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'dust-monitoring.sqlite3'
        self.clock = [T0]
        self.store = dm.PilotDustMonitoringRegistry(
            self.path, now=lambda: self.clock[0],
            id_generator=next_id_generator())
        self.addCleanup(self.store.close)

    def valid_kwargs(self, **overrides):
        kwargs = {
            'site_label': 'Site-North',
            'monitor_label': 'Dust-Monitor-01',
            'period': '2026-12-22T08',
            'unit_label': 'ug/m3',
            'particulate_value': '12.5',
            'warning_threshold': '50',
            'critical_threshold': '100',
            'actor': ACTOR,
            'at': None,
            'reading_id': None,
        }
        kwargs.update(overrides)
        return kwargs

    def create(self, tenant=TENANT_A, store=None, **overrides):
        target = self.store if store is None else store
        return target.create_reading(tenant, **self.valid_kwargs(**overrides))

    def expected_reading(self, **overrides):
        values = {
            'reading_id': generated_id(1),
            'tenant_id': TENANT_A,
            'site_label': 'Site-North',
            'monitor_label': 'Dust-Monitor-01',
            'period': '2026-12-22T08',
            'unit_label': 'ug/m3',
            'particulate_value': '12.5',
            'warning_threshold': '50',
            'critical_threshold': '100',
            'alert_level': 'normal',
            'is_normal': True,
            'is_warning': False,
            'is_critical': False,
            'threshold_exceeded': False,
            'warning_exceeded': False,
            'critical_exceeded': False,
            'created_at': iso(T0),
            'created_by': ACTOR,
            'record_source': 'caller_supplied_synthetic',
            'caller_supplied_only': True,
            'live_sensor_integration': False,
            'regulatory_compliance_claimed': False,
            'caller_supplied_notice': dm.CALLER_SUPPLIED_NOTICE,
            'external_calls': 0,
        }
        values.update(overrides)
        return values

    def test_create_reading_exact_fields_decimal_alert_boundaries_and_validation(self):
        created = self.create(
            site_label='  Site-North  ', monitor_label='  Dust-Monitor-01  ',
            unit_label='  ug/m3  ', period='2026-12-22T08',
            particulate_value='12.5', warning_threshold='50',
            critical_threshold='100', actor='  synthetic-dust-coordinator  ',
        )
        self.assertEqual(set(created), READING_KEYS)
        expected = self.expected_reading()
        self.assertEqual(created, expected)
        self.assertEqual(self.store.get_reading(TENANT_A, created['reading_id']),
                         expected)
        self.assertEqual(self.store.list_readings(TENANT_A),
                         {'items': [expected], 'count': 1})
        events = self.store.list_history(TENANT_A)
        self.assertEqual(len(events), 1)
        self.assertEqual(set(events[0]), EVENT_KEYS)
        self.assertEqual(events[0], {
            'event_id': 1,
            'tenant_id': TENANT_A,
            'reading_id': generated_id(1),
            'action': 'created',
            'actor': ACTOR,
            'at': iso(T0),
            'detail': {
                'site_label': 'Site-North',
                'monitor_label': 'Dust-Monitor-01',
                'period': '2026-12-22T08',
                'unit_label': 'ug/m3',
                'particulate_value': '12.5',
                'warning_threshold': '50',
                'critical_threshold': '100',
                'alert_level': 'normal',
                'threshold_exceeded': False,
                'warning_exceeded': False,
                'critical_exceeded': False,
                'record_source': 'caller_supplied_synthetic',
                'caller_supplied_only': True,
                'live_sensor_integration': False,
                'regulatory_compliance_claimed': False,
                'external_calls': 0,
            },
        })

        # Inclusive threshold boundaries and critical precedence.
        below = self.create(
            period='Boundary-Below', particulate_value='49.999999',
            warning_threshold='50', critical_threshold='100', at=iso(T0))
        warning_equal = self.create(
            period='Boundary-Warning', particulate_value=50,
            warning_threshold=50, critical_threshold=100)
        critical_equal = self.create(
            period='Boundary-Critical', particulate_value='100.0',
            warning_threshold=50, critical_threshold=100)
        critical_no_critical = self.create(
            period='No-Critical-Configured', particulate_value='999',
            warning_threshold='50', critical_threshold=None)
        zero_warning = self.create(
            period='Zero-Warning', particulate_value='0',
            warning_threshold='0')
        self.assertEqual(below['particulate_value'], '49.999999')
        self.assertEqual(below['alert_level'], 'normal')
        self.assertFalse(below['warning_exceeded'])
        self.assertEqual(warning_equal['particulate_value'], '50')
        self.assertEqual(warning_equal['alert_level'], 'warning')
        self.assertTrue(warning_equal['warning_exceeded'])
        self.assertFalse(warning_equal['critical_exceeded'])
        self.assertTrue(warning_equal['threshold_exceeded'])
        self.assertEqual(critical_equal['particulate_value'], '100')
        self.assertEqual(critical_equal['alert_level'], 'critical')
        self.assertTrue(critical_equal['warning_exceeded'])
        self.assertTrue(critical_equal['critical_exceeded'])
        self.assertTrue(critical_equal['is_critical'])
        self.assertFalse(critical_equal['is_warning'])
        self.assertIsNone(critical_no_critical['critical_threshold'])
        self.assertEqual(critical_no_critical['alert_level'], 'warning')
        self.assertFalse(critical_no_critical['critical_exceeded'])
        self.assertEqual(zero_warning['alert_level'], 'warning')
        self.assertTrue(zero_warning['warning_exceeded'])
        self.assertFalse(zero_warning['critical_exceeded'])

        # Decimal/int/float/string canonicalization and default actor/clock.
        decimal_value = self.create(
            period='Decimal-Canonical', particulate_value=Decimal('0012.500000'),
            warning_threshold=Decimal('50.0'), critical_threshold=Decimal('1E+2'),
            unit_label='mg/m3')
        self.assertEqual(decimal_value['particulate_value'], '12.5')
        self.assertEqual(decimal_value['warning_threshold'], '50')
        self.assertEqual(decimal_value['critical_threshold'], '100')
        self.assertEqual(decimal_value['unit_label'], 'mg/m3')
        default_actor = self.create(
            period='Default-Actor', actor=None,
            particulate_value=float('12.5'))
        self.assertEqual(default_actor['created_by'], 'system')
        self.assertEqual(default_actor['particulate_value'], '12.5')
        sensitive_actor = self.create(
            period='Sensitive-Actor', actor=SECRET_TEXT)
        self.assertEqual(sensitive_actor['created_by'], dm.REDACTED)
        pii_actor = self.create(
            period='PII-Actor', actor=EMAIL_FIXTURE)
        self.assertEqual(pii_actor['created_by'], dm.REDACTED)
        please_redact = self.create(
            period='Phone-Actor', actor=PHONE_FIXTURE)
        self.assertEqual(please_redact['created_by'], dm.REDACTED)

        # Warning/critical create extra alert_raised events atomically.
        warning_events = self.store.list_history(
            TENANT_A, warning_equal['reading_id'])
        self.assertEqual([event['action'] for event in warning_events],
                         ['created', 'alert_raised'])
        self.assertEqual(warning_events[1]['detail'], {
            'alert_level': 'warning',
            'site_label': 'Site-North',
            'monitor_label': 'Dust-Monitor-01',
            'period': 'Boundary-Warning',
            'unit_label': 'ug/m3',
            'particulate_value': '50',
            'warning_threshold': '50',
            'critical_threshold': '100',
        })
        critical_events = self.store.list_history(
            TENANT_A, critical_equal['reading_id'])
        self.assertEqual([event['action'] for event in critical_events],
                         ['created', 'alert_raised'])
        self.assertEqual(critical_events[1]['detail']['alert_level'],
                         'critical')
        self.assertEqual(
            len(self.store.list_history(TENANT_A, below['reading_id'])), 1)

        # Explicit deterministic id and same-tenant duplicate conflict.
        explicit_id = dm.READING_ID_PREFIX + 'a' * 24
        explicit = self.create(
            period='Explicit-Id', particulate_value='1',
            warning_threshold='5', reading_id=explicit_id)
        self.assertEqual(explicit['reading_id'], explicit_id)
        before = self.store.list_readings(TENANT_A, limit=500)
        before_events = self.store.list_history(TENANT_A, limit=500)
        with self.assertRaises(dm.DustMonitoringConflictError) as caught:
            self.create(period='Duplicate', particulate_value='1',
                        warning_threshold='5', reading_id=explicit_id)
        self.assertEqual(str(caught.exception),
                         'Dust monitoring reading already exists')
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(caught.exception.code, 'dust_monitoring_conflict')
        self.assertEqual(self.store.list_readings(TENANT_A, limit=500), before)
        self.assertEqual(self.store.list_history(TENANT_A, limit=500),
                         before_events)

        base_count = len(before['items'])
        base_events = self.store.list_history(TENANT_A, limit=500)
        invalid_tenants = ('', '   ', ' bad', 'bad tenant', 'x' * 201,
                           None, 123, SECRET_TEXT, EMAIL_FIXTURE,
                           PHONE_FIXTURE)
        for tenant in invalid_tenants:
            with self.subTest(tenant=tenant):
                with self.assertRaises(dm.DustMonitoringValidationError) as caught:
                    self.store.create_reading(
                        tenant, **self.valid_kwargs())
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        invalid_cases = [
            {'site_label': ''}, {'site_label': '   '},
            {'site_label': None}, {'site_label': 123},
            {'site_label': 'bad\nlabel'}, {'site_label': 's' * 161},
            {'site_label': SECRET_TEXT}, {'site_label': EMAIL_FIXTURE},
            {'site_label': PHONE_FIXTURE}, {'site_label': URL_FIXTURE},
            {'monitor_label': ''}, {'monitor_label': 'bad\tlabel'},
            {'monitor_label': 'm' * 161}, {'monitor_label': SECRET_TEXT},
            {'monitor_label': EMAIL_FIXTURE},
            {'monitor_label': PHONE_FIXTURE},
            {'period': ''}, {'period': ' bad'}, {'period': 'bad period'},
            {'period': 'p' * 65}, {'period': 'bad\nperiod'},
            {'period': SECRET_TEXT}, {'period': EMAIL_FIXTURE},
            {'period': PHONE_FIXTURE}, {'period': None},
            {'unit_label': ''}, {'unit_label': '   '}, {'unit_label': 1},
            {'unit_label': 'u' * 65}, {'unit_label': 'bad\nunit'},
            {'unit_label': SECRET_TEXT}, {'unit_label': EMAIL_FIXTURE},
            {'unit_label': PHONE_FIXTURE}, {'unit_label': URL_FIXTURE},
            {'particulate_value': None}, {'particulate_value': True},
            {'particulate_value': -1}, {'particulate_value': '-0.1'},
            {'particulate_value': '1e2'}, {'particulate_value': ' 1'},
            {'particulate_value': '1.1234567'},
            {'particulate_value': '1000000000.000001'},
            {'particulate_value': float('nan')},
            {'particulate_value': float('inf')},
            {'particulate_value': 10 ** 400},
            {'particulate_value': SECRET_TEXT},
            {'warning_threshold': None}, {'warning_threshold': True},
            {'warning_threshold': -1}, {'warning_threshold': '1.1234567'},
            {'warning_threshold': float('nan')},
            {'warning_threshold': float('inf')},
            {'warning_threshold': SECRET_TEXT},
            {'critical_threshold': -1}, {'critical_threshold': '1.1234567'},
            {'critical_threshold': float('inf')},
            {'critical_threshold': '49.999999'},
            {'critical_threshold': SECRET_TEXT},
            {'actor': ''}, {'actor': '  '}, {'actor': 123},
            {'actor': 'a' * 255}, {'actor': 'bad\nactor'},
            {'at': 'bad'}, {'at': datetime(2026, 12, 22, 8, 0)},
            {'at': True}, {'at': date(2026, 12, 22)},
            {'at': float('nan')}, {'at': SECRET_TEXT},
            {'reading_id': 'bad'},
            {'reading_id': dm.READING_ID_PREFIX + 'A' * 24},
            {'reading_id': dm.READING_ID_PREFIX + 'a' * 23},
            {'reading_id': 123}, {'reading_id': SECRET_TEXT},
        ]
        for overrides in invalid_cases:
            with self.subTest(overrides=overrides):
                with self.assertRaises(dm.DustMonitoringValidationError) as caught:
                    self.create(**overrides)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for extra_key, extra_value in (
            ('email', EMAIL_FIXTURE), ('price', 10),
            ('sensor_id', 'synthetic-sensor'), ('device_id', 'dev-1'),
            ('customer', 'synthetic-customer'), ('notes', SECRET_TEXT),
        ):
            with self.subTest(extra_key=extra_key):
                kwargs = self.valid_kwargs()
                kwargs[extra_key] = extra_value
                with self.assertRaises(dm.DustMonitoringValidationError) as caught:
                    self.store.create_reading(TENANT_A, **kwargs)
                self.assertEqual(str(caught.exception),
                                 'Unsupported fields are not accepted')
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(
            len(self.store.list_readings(TENANT_A, limit=500)['items']),
            base_count)
        self.assertEqual(
            self.store.list_history(TENANT_A, limit=500), base_events)

    def test_list_alerts_filters_order_pagination_history_and_validation(self):
        def make(period, site, monitor, unit, value, warning, critical,
                 minutes):
            return self.create(
                period=period, site_label=site, monitor_label=monitor,
                unit_label=unit, particulate_value=value,
                warning_threshold=warning, critical_threshold=critical,
                at=T0 + timedelta(minutes=minutes))

        r1 = make('P1', 'Site-A', 'Dust-Monitor-01', 'ug/m3', '10', '50',
                  '100', 0)
        r2 = make('P1', 'Site-A', 'Dust-Monitor-01', 'ug/m3', '60', '50',
                  '100', 1)
        r3 = make('P2', 'Site-B', 'Dust-Monitor-02', 'mg/m3', '150', '50',
                  '100', 2)
        r4 = make('P1', 'Site-B', 'Dust-Monitor-02', 'ug/m3', '20', '50',
                  '100', 3)
        r5 = make('P2', 'Site-A', 'Dust-Monitor-02', 'mg/m3', '200', '100',
                  '150', 4)
        r6 = make('P2', 'Site-A', 'Dust-Monitor-02', 'mg/m3', '200', '100',
                  '150', 4)
        self.assertEqual(r1['alert_level'], 'normal')
        self.assertEqual(r2['alert_level'], 'warning')
        self.assertEqual(r3['alert_level'], 'critical')
        self.assertEqual(r4['alert_level'], 'normal')
        self.assertEqual(r5['alert_level'], 'critical')
        self.assertEqual(r6['alert_level'], 'critical')

        def ids(result):
            return [item['reading_id'] for item in result['items']]

        all_readings = self.store.list_readings(TENANT_A)
        self.assertEqual(ids(all_readings),
                         [r5['reading_id'], r6['reading_id'], r4['reading_id'],
                          r3['reading_id'], r2['reading_id'], r1['reading_id']])
        self.assertEqual(all_readings['count'], 6)
        self.assertEqual(
            ids(self.store.list_readings(TENANT_A, alert_level='normal')),
            [r4['reading_id'], r1['reading_id']])
        self.assertEqual(
            ids(self.store.list_readings(TENANT_A, alert_level='warning')),
            [r2['reading_id']])
        self.assertEqual(
            ids(self.store.list_readings(TENANT_A, alert_level='critical')),
            [r5['reading_id'], r6['reading_id'], r3['reading_id']])
        self.assertEqual(
            ids(self.store.list_readings(TENANT_A, site_label='  site-a  ')),
            [r5['reading_id'], r6['reading_id'], r2['reading_id'],
             r1['reading_id']])
        self.assertEqual(
            ids(self.store.list_readings(
                TENANT_A, monitor_label='dust-monitor-01')),
            [r2['reading_id'], r1['reading_id']])
        self.assertEqual(
            ids(self.store.list_readings(TENANT_A, period='p1')),
            [r4['reading_id'], r2['reading_id'], r1['reading_id']])
        self.assertEqual(
            ids(self.store.list_readings(TENANT_A, unit_label='  UG/M3  ')),
            [r4['reading_id'], r2['reading_id'], r1['reading_id']])
        self.assertEqual(
            ids(self.store.list_readings(
                TENANT_A, site_label='Site-B', period='P1')),
            [r4['reading_id']])
        self.assertEqual(
            ids(self.store.list_readings(
                TENANT_A, site_label='Site-A', alert_level='critical')),
            [r5['reading_id'], r6['reading_id']])
        self.assertEqual(
            ids(self.store.list_readings(TENANT_A, limit=2)),
            [r5['reading_id'], r6['reading_id']])
        self.assertEqual(
            ids(self.store.list_readings(TENANT_A, limit=2, offset=2)),
            [r4['reading_id'], r3['reading_id']])
        self.assertEqual(
            ids(self.store.list_readings(TENANT_A, limit=2, offset=5)),
            [r1['reading_id']])
        self.assertEqual(
            self.store.list_readings(TENANT_A, limit=2, offset=6),
            {'items': [], 'count': 0})
        self.assertEqual(self.store.get_reading(TENANT_A, r2['reading_id']),
                         r2)
        self.assertIsNone(self.store.get_reading(
            TENANT_A, dm.READING_ID_PREFIX + 'f' * 24))
        for kwargs in (
            {'alert_level': 'high'}, {'alert_level': SECRET_TEXT},
            {'site_label': ''}, {'site_label': '   '},
            {'site_label': SECRET_TEXT}, {'site_label': EMAIL_FIXTURE},
            {'site_label': PHONE_FIXTURE},
            {'monitor_label': ''}, {'monitor_label': SECRET_TEXT},
            {'monitor_label': PHONE_FIXTURE},
            {'period': ''}, {'period': 'bad period'},
            {'period': SECRET_TEXT}, {'period': EMAIL_FIXTURE},
            {'unit_label': ''}, {'unit_label': 'u' * 65},
            {'unit_label': SECRET_TEXT}, {'unit_label': EMAIL_FIXTURE},
            {'unit_label': PHONE_FIXTURE},
            {'limit': 0}, {'limit': 501}, {'limit': True},
            {'limit': '2'}, {'offset': -1}, {'offset': 100001},
            {'offset': True}, {'offset': '0'},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(dm.DustMonitoringValidationError) as caught:
                    self.store.list_readings(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))

        alerts = self.store.list_alerts(TENANT_A)
        self.assertEqual(ids(alerts),
                         [r5['reading_id'], r6['reading_id'], r3['reading_id'],
                          r2['reading_id']])
        self.assertEqual(alerts['count'], 4)
        self.assertEqual(
            ids(self.store.list_alerts(TENANT_A, alert_level='warning')),
            [r2['reading_id']])
        self.assertEqual(
            ids(self.store.list_alerts(TENANT_A, alert_level='critical')),
            [r5['reading_id'], r6['reading_id'], r3['reading_id']])
        self.assertEqual(
            ids(self.store.list_alerts(TENANT_A, site_label='Site-A',
                                       alert_level='critical')),
            [r5['reading_id'], r6['reading_id']])
        self.assertEqual(
            ids(self.store.list_alerts(TENANT_A, unit_label='mg/m3')),
            [r5['reading_id'], r6['reading_id'], r3['reading_id']])
        self.assertEqual(
            ids(self.store.list_alerts(TENANT_A, limit=2, offset=1)),
            [r6['reading_id'], r3['reading_id']])
        self.assertEqual(
            self.store.list_alerts(TENANT_A, limit=2, offset=4),
            {'items': [], 'count': 0})
        for kwargs in (
            {'alert_level': 'normal'}, {'alert_level': 'high'},
            {'alert_level': SECRET_TEXT}, {'site_label': SECRET_TEXT},
            {'monitor_label': SECRET_TEXT}, {'period': SECRET_TEXT},
            {'unit_label': SECRET_TEXT}, {'limit': 0}, {'limit': 501},
            {'offset': -1}, {'offset': 100001},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(dm.DustMonitoringValidationError) as caught:
                    self.store.list_alerts(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))

        events = self.store.list_history(TENANT_A)
        self.assertEqual(len(events), 10)
        self.assertEqual([event['event_id'] for event in events],
                         list(range(1, 11)))
        self.assertEqual([event['action'] for event in events], [
            'created', 'created', 'alert_raised', 'created', 'alert_raised',
            'created', 'created', 'alert_raised', 'created', 'alert_raised',
        ])
        self.assertEqual(
            [event['action'] for event in self.store.list_history(
                TENANT_A, reading_id=r2['reading_id'])],
            ['created', 'alert_raised'])
        self.assertEqual(
            len(self.store.list_history(TENANT_A, action='created')), 6)
        self.assertEqual(
            len(self.store.list_history(TENANT_A, action='alert_raised')), 4)
        self.assertEqual(
            [event['event_id'] for event in self.store.list_history(
                TENANT_A, limit=2, offset=1)], [2, 3])
        self.assertEqual(
            self.store.list_history(TENANT_A, limit=2, offset=10), [])
        self.assertEqual(self.store.list_events(TENANT_A), events)
        self.assertEqual(self.store.list_audit(TENANT_A), events)
        self.assertEqual(self.store.dust_history(TENANT_A), events)
        for kwargs in (
            {'action': 'updated'}, {'action': SECRET_TEXT},
            {'reading_id': 'bad'}, {'reading_id': SECRET_TEXT},
            {'limit': 0}, {'limit': 501}, {'limit': True},
            {'offset': -1}, {'offset': 100001}, {'offset': True},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(dm.DustMonitoringValidationError) as caught:
                    self.store.list_history(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))

    def test_rollups_by_period_site_monitor_units_filters_and_validation(self):
        def make(period, site, monitor, unit, value, warning, critical,
                 minutes):
            return self.create(
                period=period, site_label=site, monitor_label=monitor,
                unit_label=unit, particulate_value=value,
                warning_threshold=warning, critical_threshold=critical,
                at=T0 + timedelta(minutes=minutes))

        r1 = make('P1', 'Site-A', 'M1', 'ug/m3', '10', '50', '100', 0)
        r2 = make('P1', 'Site-A', 'M1', 'ug/m3', '60', '50', '100', 1)
        r3 = make('P2', 'Site-A', 'M1', 'ug/m3', '110', '50', '100', 2)
        r4 = make('P1', 'Site-B', 'M2', 'ug/m3', '20', '50', '100', 3)
        r5 = make('P1', 'Site-B', 'M2', 'mg/m3', '1.5', '1', '2', 4)
        r6 = make('P2', 'Site-B', 'M2', 'mg/m3', '3', '1', '2', 5)
        r7 = make('P2', 'Site-A', 'M3', 'mg/m3', '0.5', '1', '2', 6)

        period = self.store.rollup_readings(TENANT_A, group_by='period')
        self.assertEqual(period, {
            'tenant_id': TENANT_A,
            'group_by': 'period',
            'groups': [
                {'group_key': 'p1', 'label': 'P1', 'unit_label': 'mg/m3',
                 'reading_count': 1, 'total_particulate_value': '1.5',
                 'normal_count': 0, 'warning_count': 1,
                 'critical_count': 0, 'alert_count': 1},
                {'group_key': 'p1', 'label': 'P1', 'unit_label': 'ug/m3',
                 'reading_count': 3, 'total_particulate_value': '90',
                 'normal_count': 2, 'warning_count': 1,
                 'critical_count': 0, 'alert_count': 1},
                {'group_key': 'p2', 'label': 'P2', 'unit_label': 'mg/m3',
                 'reading_count': 2, 'total_particulate_value': '3.5',
                 'normal_count': 1, 'warning_count': 0,
                 'critical_count': 1, 'alert_count': 1},
                {'group_key': 'p2', 'label': 'P2', 'unit_label': 'ug/m3',
                 'reading_count': 1, 'total_particulate_value': '110',
                 'normal_count': 0, 'warning_count': 0,
                 'critical_count': 1, 'alert_count': 1},
            ],
            'group_count': 4,
            'total_readings': 7,
            'normal_count': 3,
            'warning_count': 2,
            'critical_count': 2,
            'alert_count': 4,
            'unit_totals': [
                {'unit_label': 'mg/m3', 'reading_count': 3,
                 'total_particulate_value': '5'},
                {'unit_label': 'ug/m3', 'reading_count': 4,
                 'total_particulate_value': '200'},
            ],
            'mixed_units': True,
            'total_particulate_value': None,
        })
        self.assertEqual(self.store.period_rollup(TENANT_A), period)
        site = self.store.site_rollup(TENANT_A)
        self.assertEqual(
            [(group['group_key'], group['unit_label'],
              group['reading_count'], group['total_particulate_value'])
             for group in site['groups']],
            [('site-a', 'mg/m3', 1, '0.5'),
             ('site-a', 'ug/m3', 3, '180'),
             ('site-b', 'mg/m3', 2, '4.5'),
             ('site-b', 'ug/m3', 1, '20')])
        self.assertEqual(site['group_count'], 4)
        self.assertEqual(site['normal_count'], 3)
        self.assertEqual(site['warning_count'], 2)
        self.assertEqual(site['critical_count'], 2)
        self.assertEqual(site['alert_count'], 4)
        self.assertTrue(site['mixed_units'])
        self.assertIsNone(site['total_particulate_value'])
        monitor = self.store.monitor_rollup(TENANT_A)
        self.assertEqual(
            [(group['group_key'], group['unit_label'],
              group['reading_count'], group['total_particulate_value'])
             for group in monitor['groups']],
            [('m1', 'ug/m3', 3, '180'),
             ('m2', 'mg/m3', 2, '4.5'),
             ('m2', 'ug/m3', 1, '20'),
             ('m3', 'mg/m3', 1, '0.5')])
        self.assertEqual(monitor['group_count'], 4)

        single_unit = self.store.rollup_readings(
            TENANT_A, group_by='period', unit_label=' ug/m3 ')
        self.assertEqual(
            [(group['group_key'], group['unit_label'],
              group['reading_count'], group['total_particulate_value'])
             for group in single_unit['groups']],
            [('p1', 'ug/m3', 3, '90'), ('p2', 'ug/m3', 1, '110')])
        self.assertEqual(single_unit['unit_totals'], [{
            'unit_label': 'ug/m3', 'reading_count': 4,
            'total_particulate_value': '200',
        }])
        self.assertFalse(single_unit['mixed_units'])
        self.assertEqual(single_unit['total_particulate_value'], '200')
        self.assertEqual(single_unit['group_count'], 2)
        self.assertEqual(single_unit['total_readings'], 4)
        filtered = self.store.period_rollup(
            TENANT_A, site_label='Site-B', alert_level='warning')
        self.assertEqual(filtered['groups'], [{
            'group_key': 'p1', 'label': 'P1', 'unit_label': 'mg/m3',
            'reading_count': 1, 'total_particulate_value': '1.5',
            'normal_count': 0, 'warning_count': 1,
            'critical_count': 0, 'alert_count': 1,
        }])
        self.assertEqual(filtered['total_readings'], 1)
        self.assertEqual(filtered['unit_totals'], [{
            'unit_label': 'mg/m3', 'reading_count': 1,
            'total_particulate_value': '1.5',
        }])
        self.assertFalse(filtered['mixed_units'])
        self.assertEqual(filtered['total_particulate_value'], '1.5')
        empty = self.store.rollup_readings(TENANT_A, period='P9')
        self.assertEqual(empty, {
            'tenant_id': TENANT_A,
            'group_by': 'period',
            'groups': [],
            'group_count': 0,
            'total_readings': 0,
            'normal_count': 0,
            'warning_count': 0,
            'critical_count': 0,
            'alert_count': 0,
            'unit_totals': [],
            'mixed_units': False,
            'total_particulate_value': '0',
        })
        for kwargs in (
            {'group_by': 'unit'}, {'group_by': 'day'},
            {'group_by': SECRET_TEXT}, {'group_by': None},
            {'alert_level': 'high'}, {'alert_level': SECRET_TEXT},
            {'site_label': SECRET_TEXT}, {'monitor_label': SECRET_TEXT},
            {'period': SECRET_TEXT}, {'unit_label': SECRET_TEXT},
            {'unit_label': EMAIL_FIXTURE},
            {'site_label': ''}, {'period': 'bad period'},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(dm.DustMonitoringValidationError) as caught:
                    self.store.rollup_readings(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))

    def test_strict_tenant_isolation_same_ids_labels_units_and_events(self):
        store = dm.PilotDustMonitoringRegistry(
            Path(self.tmp.name) / 'tenant-isolation.sqlite3',
            now=lambda: T0)
        self.addCleanup(store.close)
        shared_id = dm.READING_ID_PREFIX + 'a' * 24
        b_only_id = dm.READING_ID_PREFIX + 'b' * 24
        shared_kwargs = dict(
            site_label='Shared Site', monitor_label='Shared Monitor',
            period='P1', unit_label='ug/m3', warning_threshold='50',
            critical_threshold='100', at=T0)
        a = store.create_reading(
            TENANT_A, particulate_value='10', actor=ACTOR,
            reading_id=shared_id, **shared_kwargs)
        b = store.create_reading(
            TENANT_B, particulate_value='150', actor=ACTOR_B,
            reading_id=shared_id, **shared_kwargs)
        b_only = store.create_reading(
            TENANT_B, site_label='B Only', monitor_label='B Monitor',
            period='P2', unit_label='mg/m3', particulate_value='0',
            warning_threshold='1', critical_threshold='2',
            actor=ACTOR_B, at=T0, reading_id=b_only_id)
        self.assertEqual(a['tenant_id'], TENANT_A)
        self.assertEqual(b['tenant_id'], TENANT_B)
        self.assertEqual(a['reading_id'], b['reading_id'])
        self.assertEqual(a['alert_level'], 'normal')
        self.assertEqual(b['alert_level'], 'critical')
        self.assertEqual(a['particulate_value'], '10')
        self.assertEqual(b['particulate_value'], '150')
        self.assertEqual(store.get_reading(TENANT_A, shared_id), a)
        self.assertEqual(store.get_reading(TENANT_B, shared_id), b)
        self.assertEqual(store.get_reading(TENANT_B, b_only_id), b_only)
        self.assertIsNone(store.get_reading(TENANT_A, b_only_id))
        self.assertIsNone(store.get_reading(
            TENANT_A, dm.READING_ID_PREFIX + 'f' * 24))
        self.assertEqual(
            [item['reading_id'] for item in store.list_readings(
                TENANT_A)['items']], [shared_id])
        self.assertEqual(
            [item['reading_id'] for item in store.list_readings(
                TENANT_B)['items']], [shared_id, b_only_id])
        self.assertEqual(
            [item['reading_id'] for item in store.list_alerts(
                TENANT_A)['items']], [])
        self.assertEqual(
            [item['reading_id'] for item in store.list_alerts(
                TENANT_B)['items']], [shared_id])
        self.assertEqual(store.list_readings(
            TENANT_A, site_label='B Only'), {'items': [], 'count': 0})
        summary_a = store.period_rollup(TENANT_A)
        self.assertEqual(summary_a['total_readings'], 1)
        self.assertEqual(summary_a['normal_count'], 1)
        self.assertEqual(
            summary_a['unit_totals'],
            [{'unit_label': 'ug/m3', 'reading_count': 1,
              'total_particulate_value': '10'}])
        summary_b = store.period_rollup(TENANT_B)
        self.assertEqual(summary_b['total_readings'], 2)
        self.assertEqual(summary_b['normal_count'], 1)
        self.assertEqual(summary_b['critical_count'], 1)
        self.assertTrue(summary_b['mixed_units'])
        self.assertIsNone(summary_b['total_particulate_value'])
        events_a = store.list_history(TENANT_A)
        events_b = store.list_history(TENANT_B)
        self.assertEqual(len(events_a), 1)
        self.assertEqual(len(events_b), 3)
        self.assertEqual(events_a[0]['action'], 'created')
        self.assertEqual(events_a[0]['detail']['particulate_value'], '10')
        self.assertEqual([event['action'] for event in events_b],
                         ['created', 'alert_raised', 'created'])
        self.assertEqual(events_a[0]['tenant_id'], TENANT_A)
        self.assertTrue(all(
            event['tenant_id'] == TENANT_B for event in events_b))
        self.assertEqual(store.list_history(TENANT_A, reading_id=shared_id),
                         events_a)
        self.assertEqual(store.list_history(TENANT_B, reading_id=shared_id),
                         events_b[:2])
        self.assertEqual(store.list_history(TENANT_A, reading_id=b_only_id),
                         [])
        self.assertEqual(
            store.list_history(TENANT_A, action='alert_raised'), [])
        with self.assertRaises(dm.DustMonitoringConflictError):
            store.create_reading(
                TENANT_A, particulate_value='10', actor=ACTOR,
                reading_id=shared_id, **shared_kwargs)
        self.assertEqual(store.get_reading(TENANT_A, shared_id), a)
        self.assertEqual(store.get_reading(TENANT_B, shared_id), b)
        self.assertEqual(store.get_reading(TENANT_B, b_only_id), b_only)

    def test_clock_forms_quota_id_generator_paths_closed_and_concurrency(self):
        for kwargs in (
            {'now': 'not-callable'}, {'id_generator': 'not-callable'},
            {'max_readings_per_tenant': 0},
            {'max_readings_per_tenant': 10001},
            {'max_readings_per_tenant': True},
            {'max_readings_per_tenant': '10'},
            {'max_readings_per_tenant': None},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(dm.DustMonitoringValidationError):
                    dm.PilotDustMonitoringRegistry(':memory:', **kwargs)

        for clock_value in (
            T0, iso(T0), '2026-12-22T08:00:00Z', T0.timestamp(),
        ):
            with self.subTest(clock_value=clock_value):
                with dm.PilotDustMonitoringRegistry(
                        ':memory:', now=lambda value=clock_value: value,
                        id_generator=next_id_generator()) as clock_store:
                    made = self.create(store=clock_store)
                    self.assertEqual(made['created_at'], iso(T0))
                    self.assertEqual(
                        clock_store.list_history(TENANT_A)[0]['at'], iso(T0))
        with dm.PilotDustMonitoringRegistry(
                ':memory:', now=lambda: T0,
                id_generator=next_id_generator()) as at_store:
            aware = self.create(
                store=at_store, period='Datetime-At',
                at=T0 + timedelta(hours=2))
            offset_iso = self.create(
                store=at_store, period='Offset-ISO-At',
                at='2026-12-22T12:30:00+02:00')
            epoch = self.create(
                store=at_store, period='Epoch-At',
                at=datetime(2026, 12, 22, 11, 0, tzinfo=UTC).timestamp())
            self.assertEqual(aware['created_at'], iso(T0 + timedelta(hours=2)))
            self.assertEqual(offset_iso['created_at'],
                             iso(datetime(2026, 12, 22, 10, 30, tzinfo=UTC)))
            self.assertEqual(epoch['created_at'],
                             iso(datetime(2026, 12, 22, 11, 0, tzinfo=UTC)))

        bad_clock = dm.PilotDustMonitoringRegistry(
            ':memory:', now=lambda: (_ for _ in ()).throw(
                RuntimeError(SECRET_TEXT)))
        self.addCleanup(bad_clock.close)
        with self.assertRaises(dm.DustMonitoringValidationError) as caught:
            self.create(store=bad_clock)
        self.assertEqual(str(caught.exception),
                         'Dust monitoring registry clock is invalid')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for generator in (
            lambda prefix: 123,
            lambda prefix: 'bad',
            lambda prefix: (_ for _ in ()).throw(RuntimeError(SECRET_TEXT)),
        ):
            gen_store = dm.PilotDustMonitoringRegistry(
                ':memory:', now=lambda: T0, id_generator=generator)
            self.addCleanup(gen_store.close)
            with self.assertRaises(dm.DustMonitoringValidationError) as caught:
                self.create(store=gen_store)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))

        calls = [0]

        def same_id(prefix):
            calls[0] += 1
            return dm.READING_ID_PREFIX + 'a' * 24

        with dm.PilotDustMonitoringRegistry(
                ':memory:', now=lambda: T0,
                id_generator=same_id) as collision:
            first = self.create(store=collision)
            self.assertEqual(first['reading_id'],
                             dm.READING_ID_PREFIX + 'a' * 24)
            calls_before = calls[0]
            with self.assertRaises(dm.DustMonitoringStorageError) as caught:
                self.create(store=collision, period='Collision-Two')
            self.assertEqual(str(caught.exception),
                             'Could not allocate dust monitoring reading id')
            self.assertEqual(calls[0],
                             calls_before + dm.ID_ALLOCATION_ATTEMPTS)
            self.assertEqual(
                len(collision.list_readings(TENANT_A)['items']), 1)
            self.assertEqual(len(collision.list_history(TENANT_A)), 1)

        with dm.PilotDustMonitoringRegistry(
                ':memory:', now=lambda: T0,
                id_generator=next_id_generator(),
                max_readings_per_tenant=2) as quota:
            q1 = self.create(store=quota, period='Quota-One')
            q2 = self.create(store=quota, period='Quota-Two')
            with self.assertRaises(dm.DustMonitoringLimitError) as caught:
                self.create(store=quota, period='Quota-Three')
            self.assertEqual(
                str(caught.exception),
                'Dust monitoring reading limit reached for this tenant')
            self.assertEqual(caught.exception.status, 409)
            self.assertEqual(caught.exception.code, 'dust_monitoring_limit')
            self.assertEqual(
                [item['reading_id'] for item in quota.list_readings(
                    TENANT_A)['items']],
                [q1['reading_id'], q2['reading_id']])
            self.assertEqual(len(quota.list_history(TENANT_A)), 2)
            other = self.create(
                tenant=TENANT_B, store=quota, period='Quota-Tenant-B')
            self.assertEqual(other['tenant_id'], TENANT_B)
            self.assertEqual(len(quota.list_readings(TENANT_B)['items']), 1)

        bad_dir = Path(self.tmp.name) / 'not-a-db'
        bad_dir.mkdir()
        with self.assertRaises(dm.DustMonitoringStorageError) as caught:
            dm.PilotDustMonitoringRegistry(bad_dir)
        self.assertEqual(str(caught.exception),
                         'Dust monitoring registry storage unavailable')
        self.assertNotIn(self.tmp.name, str(caught.exception))
        real_path = Path(self.tmp.name) / 'real-target.sqlite3'
        real_path.write_bytes(b'')
        link_path = Path(self.tmp.name) / 'link.sqlite3'
        link_path.symlink_to(real_path)
        with self.assertRaises(dm.DustMonitoringStorageError) as caught:
            dm.PilotDustMonitoringRegistry(link_path)
        self.assertNotIn(self.tmp.name, str(caught.exception))
        with self.assertRaises(dm.DustMonitoringStorageError):
            dm.PilotDustMonitoringRegistry('')

        closed = dm.PilotDustMonitoringRegistry(':memory:', now=lambda: T0)
        closed.close()
        closed.close()
        for action in (
            lambda: self.create(store=closed),
            lambda: closed.get_reading(TENANT_A, generated_id(1)),
            lambda: closed.list_readings(TENANT_A),
            lambda: closed.list_alerts(TENANT_A),
            lambda: closed.rollup_readings(TENANT_A),
            lambda: closed.list_history(TENANT_A),
        ):
            with self.assertRaises(dm.DustMonitoringStorageError):
                action()
        with dm.PilotDustMonitoringRegistry(
                ':memory:', now=lambda: T0,
                id_generator=next_id_generator()) as ctx_store:
            self.assertEqual(self.create(store=ctx_store)['reading_id'],
                             dm.READING_ID_PREFIX + format(1, '024x'))

        with dm.PilotDustMonitoringRegistry(
                ':memory:', now=lambda: T0,
                id_generator=next_id_generator()) as concurrent:
            def worker(index):
                return concurrent.create_reading(
                    TENANT_A, site_label='Site-A', monitor_label='M1',
                    period='P1', unit_label='ug/m3',
                    particulate_value='60', warning_threshold='50',
                    critical_threshold='100', actor=ACTOR, at=T0)

            with ThreadPoolExecutor(max_workers=4) as pool:
                results = list(pool.map(worker, range(6)))
            self.assertEqual(len(results), 6)
            self.assertEqual(len({
                result['reading_id'] for result in results}), 6)
            self.assertTrue(all(
                result['alert_level'] == 'warning'
                for result in results))
            self.assertEqual(
                len(concurrent.list_readings(TENANT_A, limit=500)['items']), 6)
            self.assertEqual(len(concurrent.list_history(TENANT_A)), 12)

    def test_persistence_private_perms_triggers_schema_and_ast_guard(self):
        first = self.create(period='P1', particulate_value='10')
        warning = self.create(period='P1', particulate_value='60')
        critical = self.create(period='P2', unit_label='mg/m3',
                               particulate_value='3', warning_threshold='1',
                               critical_threshold='2')
        sensitive = self.create(
            period='Sensitive-Actor', particulate_value='1',
            warning_threshold='5', actor=SECRET_TEXT)
        self.assertEqual(sensitive['created_by'], dm.REDACTED)
        history = self.store.list_history(TENANT_A)
        self.assertEqual(len(history), 6)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.path.parent.stat().st_mode), 0o700)
        self.store.close()
        raw = self.path.read_bytes()
        self.assertNotIn(SECRET_MARKER.encode(), raw)
        self.assertNotIn(EMAIL_FIXTURE.encode(), raw)

        reopened = dm.PilotDustMonitoringRegistry(
            self.path, now=lambda: T0 + timedelta(days=1))
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.get_reading(TENANT_A, first['reading_id']),
                         first)
        self.assertEqual(reopened.get_reading(TENANT_A, warning['reading_id']),
                         warning)
        self.assertEqual(
            reopened.get_reading(TENANT_A, critical['reading_id']), critical)
        self.assertEqual(
            reopened.get_reading(TENANT_A, sensitive['reading_id']),
            sensitive)
        self.assertEqual(reopened.list_history(TENANT_A), history)

        with sqlite3.connect(self.path) as db:
            tables = {
                row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'")
                if not row[0].startswith('sqlite_')}
            self.assertEqual(
                tables, {dm.DUST_READINGS_TABLE, dm.DUST_EVENTS_TABLE})
            reading_columns = {
                row[1] for row in db.execute(
                    f'PRAGMA table_info({dm.DUST_READINGS_TABLE})')}
            event_columns = {
                row[1] for row in db.execute(
                    f'PRAGMA table_info({dm.DUST_EVENTS_TABLE})')}
            forbidden = {
                'email', 'phone', 'address', 'person_label', 'customer',
                'contact', 'price', 'cost', 'currency', 'licence',
                'license', 'password', 'secret', 'token', 'notes',
                'description', 'sensor_id', 'device_id', 'feed_url',
            }
            self.assertFalse((reading_columns | event_columns) & forbidden)
            self.assertEqual(
                db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
            raw_bad = [
                (f'DELETE FROM {dm.DUST_READINGS_TABLE}'
                 ' WHERE tenant_id=? AND reading_id=?',
                 (TENANT_A, first['reading_id'])),
                (f'UPDATE {dm.DUST_READINGS_TABLE} SET site_label=?'
                 ' WHERE tenant_id=? AND reading_id=?',
                 ('Tampered', TENANT_A, first['reading_id'])),
                (f'UPDATE {dm.DUST_READINGS_TABLE} SET monitor_label=?'
                 ' WHERE tenant_id=? AND reading_id=?',
                 ('Tampered', TENANT_A, first['reading_id'])),
                (f'UPDATE {dm.DUST_READINGS_TABLE} SET unit_label=?'
                 ' WHERE tenant_id=? AND reading_id=?',
                 ('ppm', TENANT_A, first['reading_id'])),
                (f'UPDATE {dm.DUST_READINGS_TABLE} SET particulate_value=?'
                 ' WHERE tenant_id=? AND reading_id=?',
                 ('999', TENANT_A, first['reading_id'])),
                (f'UPDATE {dm.DUST_READINGS_TABLE} SET warning_threshold=?'
                 ' WHERE tenant_id=? AND reading_id=?',
                 ('999', TENANT_A, first['reading_id'])),
                (f'UPDATE {dm.DUST_READINGS_TABLE} SET alert_level=?'
                 ' WHERE tenant_id=? AND reading_id=?',
                 ('critical', TENANT_A, first['reading_id'])),
                (f'UPDATE {dm.DUST_EVENTS_TABLE} SET actor=? WHERE event_id=1',
                 ('Tampered',)),
                (f'DELETE FROM {dm.DUST_EVENTS_TABLE}', ()),
            ]
            for sql, params in raw_bad:
                with self.subTest(sql=sql, params=params):
                    with self.assertRaises(sqlite3.IntegrityError):
                        db.execute(sql, params)
        self.assertEqual(reopened.get_reading(TENANT_A, first['reading_id']),
                         first)
        self.assertEqual(
            reopened.get_reading(TENANT_A, critical['reading_id']), critical)
        self.assertEqual(reopened.list_history(TENANT_A), history)

        source = Path(dm.__file__).read_text(encoding='utf-8')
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
        self.assertEqual(dm.ALERT_LEVELS, ('normal', 'warning', 'critical'))
        self.assertEqual(dm.ALERT_FILTER_LEVELS, ('warning', 'critical'))
        self.assertEqual(dm.EVENT_ACTIONS, ('created', 'alert_raised'))
        self.assertEqual(dm.GROUP_BYS, ('period', 'site', 'monitor'))
        self.assertEqual(dm.MAX_PARTICULATE_VALUE, Decimal('1000000000'))
        self.assertEqual(dm.MAX_DECIMAL_PLACES, 6)
        self.assertEqual(dm.DEFAULT_MAX_READINGS_PER_TENANT, 5000)
        self.assertEqual(dm.HARD_MAX_READINGS_PER_TENANT, 10000)
        self.assertEqual(dm.MAX_LABEL_CHARS, 160)
        self.assertEqual(dm.MAX_UNIT_CHARS, 64)
        self.assertEqual(dm.MAX_PERIOD_CHARS, 64)
        self.assertEqual(dm.MAX_LIST_LIMIT, 500)
        self.assertEqual(dm.MAX_LIST_OFFSET, 100000)
        self.assertIs(dm.DustMonitoringRegistry,
                      dm.PilotDustMonitoringRegistry)
        self.assertIs(dm.PilotDustMonitoringStore,
                      dm.PilotDustMonitoringRegistry)
        self.assertIs(dm.DustMonitoringStore, dm.PilotDustMonitoringRegistry)

    def test_determinism_no_external_calls_and_no_secret_storage(self):
        marker = Path(self.tmp.name) / 'synthetic-a401-target.txt'
        marker.write_text('SYNTHETIC-A401-NO-EXTERNAL-CALLS', encoding='utf-8')
        stdout = io.StringIO()
        stderr = io.StringIO()

        def run(store):
            first = self.create(
                store=store, site_label='  Site-Det  ',
                unit_label='ug/m3', particulate_value='10',
                warning_threshold='50', critical_threshold='100')
            second = self.create(
                store=store, site_label='Site-Det',
                unit_label='ug/m3', particulate_value='60',
                warning_threshold='50', critical_threshold='100',
                at=T0 + timedelta(minutes=1))
            third = self.create(
                store=store, site_label='Site-Det',
                unit_label='mg/m3', particulate_value='3',
                warning_threshold='1', critical_threshold='2',
                at=T0 + timedelta(minutes=2), actor=SECRET_TEXT)
            return (
                first, second, third,
                store.list_readings(TENANT_A),
                store.list_alerts(TENANT_A),
                store.rollup_readings(TENANT_A, group_by='period'),
                store.period_rollup(TENANT_A),
                store.site_rollup(TENANT_A),
                store.monitor_rollup(TENANT_A),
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
            with dm.PilotDustMonitoringRegistry(
                    ':memory:', now=lambda: T0,
                    id_generator=next_id_generator()) as one, \
                 dm.PilotDustMonitoringRegistry(
                    ':memory:', now=lambda: T0,
                    id_generator=next_id_generator()) as two:
                result_one = run(one)
                result_two = run(two)
            self.assertEqual(result_one, result_two)
            self.assertEqual(result_one[0]['reading_id'], generated_id(1))
            self.assertEqual(result_one[1]['reading_id'], generated_id(2))
            self.assertEqual(result_one[2]['reading_id'], generated_id(3))
            self.assertEqual(result_one[0]['alert_level'], 'normal')
            self.assertEqual(result_one[1]['alert_level'], 'warning')
            self.assertEqual(result_one[2]['alert_level'], 'critical')
            self.assertEqual(result_one[2]['created_by'], dm.REDACTED)
            self.assertEqual(result_one[5], result_one[6])
            self.assertTrue(result_one[6]['mixed_units'])
            self.assertIsNone(result_one[6]['total_particulate_value'])
            for record in result_one[:3]:
                self.assertTrue(record['caller_supplied_only'])
                self.assertFalse(record['live_sensor_integration'])
                self.assertFalse(record['regulatory_compliance_claimed'])
                self.assertEqual(record['external_calls'], 0)
                self.assertEqual(record['caller_supplied_notice'],
                                 dm.CALLER_SUPPLIED_NOTICE)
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
            'SYNTHETIC-A401-NO-EXTERNAL-CALLS')
        self.assertTrue(os.path.exists(marker))


if __name__ == '__main__':
    unittest.main()
