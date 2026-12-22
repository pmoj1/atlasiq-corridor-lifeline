"""A404 deterministic synthetic tests for tenant cold-chain temperature logs.

Temp SQLite/in-memory fixtures and injected clocks only; no real temperature
sensors, food/cold-chain shipments, people, customers, contacts, prices,
secrets, network, email, provider, deployment or external calls. Covers tenant
readings (asset/sensor/unit/period labels, signed bounded temperature value and
caller-supplied low/high warning+critical thresholds), inclusive deterministic
low/high excursion flags/directions, list/excursion filters, unit-safe
asset/sensor/period min/max rollups, append-only audit, strict tenant
isolation, immutable/no-delete triggers, private storage, clock/id/cap failure
paths, deterministic equality and caller-supplied/no-food-safety honesty flags.
"""
import ast
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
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

from corridor_lifeline import pilot_cold_chain_logs as ccl

UTC = timezone.utc
T0 = datetime(2026, 12, 22, 8, 0, tzinfo=UTC)
TENANT_A = 'ten_a404_alpha'
TENANT_B = 'ten_a404_beta'
ACTOR = 'synthetic-cold-chain-coordinator'
ACTOR_B = 'synthetic-cold-chain-supervisor'
SECRET_MARKER = 'SYNTHETIC-A404-SECRET-MARKER-9f3a'
SECRET_TEXT = 'token=' + SECRET_MARKER
EMAIL_FIXTURE = 'synthetic.person@example.test'
PHONE_FIXTURE = '+61 400 000 000'
URL_FIXTURE = 'https://example.test/synthetic'

READING_KEYS = {
    'reading_id', 'tenant_id', 'asset_label', 'sensor_label',
    'temperature_value', 'unit_label', 'period', 'low_critical_threshold',
    'low_warning_threshold', 'high_warning_threshold',
    'high_critical_threshold', 'excursion_level', 'excursion_direction',
    'has_excursion', 'is_normal', 'is_warning', 'is_critical',
    'threshold_exceeded', 'warning_exceeded', 'critical_exceeded',
    'low_warning_exceeded', 'low_critical_exceeded', 'high_warning_exceeded',
    'high_critical_exceeded', 'created_at', 'created_by', 'record_source',
    'caller_supplied_only', 'live_sensor_integration', 'sensor_verified',
    'food_safety_claimed', 'regulatory_compliance_claimed',
    'caller_supplied_notice', 'external_calls',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'reading_id', 'action', 'actor', 'at', 'detail',
}


def iso(value):
    return value.astimezone(UTC).isoformat(timespec='microseconds')


def generated_id(number):
    return ccl.READING_ID_PREFIX + format(number, '024x')


def next_id_generator():
    counter = [0]

    def generate(prefix):
        counter[0] += 1
        return prefix + format(counter[0], '024x')

    return generate


class PilotColdChainLogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'cold-chain-logs.sqlite3'
        self.clock = [T0]
        self.store = ccl.PilotColdChainLogRegistry(
            self.path, now=lambda: self.clock[0],
            id_generator=next_id_generator())
        self.addCleanup(self.store.close)

    def valid_kwargs(self, **overrides):
        kwargs = {
            'asset_label': 'Cold-Room-01',
            'sensor_label': 'Temp-Sensor-01',
            'temperature_value': '4',
            'unit_label': 'degC',
            'period': '2026-12-22T08',
            'low_critical_threshold': '-5',
            'low_warning_threshold': '2',
            'high_warning_threshold': '8',
            'high_critical_threshold': '12',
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
            'asset_label': 'Cold-Room-01',
            'sensor_label': 'Temp-Sensor-01',
            'temperature_value': '4',
            'unit_label': 'degC',
            'period': '2026-12-22T08',
            'low_critical_threshold': '-5',
            'low_warning_threshold': '2',
            'high_warning_threshold': '8',
            'high_critical_threshold': '12',
            'excursion_level': 'normal',
            'excursion_direction': 'normal',
            'has_excursion': False,
            'is_normal': True,
            'is_warning': False,
            'is_critical': False,
            'threshold_exceeded': False,
            'warning_exceeded': False,
            'critical_exceeded': False,
            'low_warning_exceeded': False,
            'low_critical_exceeded': False,
            'high_warning_exceeded': False,
            'high_critical_exceeded': False,
            'created_at': iso(T0),
            'created_by': ACTOR,
            'record_source': 'caller_supplied_synthetic',
            'caller_supplied_only': True,
            'live_sensor_integration': False,
            'sensor_verified': False,
            'food_safety_claimed': False,
            'regulatory_compliance_claimed': False,
            'caller_supplied_notice': ccl.CALLER_SUPPLIED_NOTICE,
            'external_calls': 0,
        }
        values.update(overrides)
        return values

    def test_create_reading_exact_fields_signed_boundaries_and_validation(self):
        created = self.create(
            asset_label='  Cold-Room-01  ', sensor_label='  Temp-Sensor-01  ',
            unit_label='  degC  ', temperature_value='4',
            low_critical_threshold='-5', low_warning_threshold='2',
            high_warning_threshold='8', high_critical_threshold='12',
            actor='  synthetic-cold-chain-coordinator  ',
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
            'event_id': 1, 'tenant_id': TENANT_A,
            'reading_id': generated_id(1), 'action': 'created',
            'actor': ACTOR, 'at': iso(T0),
            'detail': {
                'asset_label': 'Cold-Room-01',
                'sensor_label': 'Temp-Sensor-01',
                'temperature_value': '4', 'unit_label': 'degC',
                'period': '2026-12-22T08',
                'low_critical_threshold': '-5',
                'low_warning_threshold': '2',
                'high_warning_threshold': '8',
                'high_critical_threshold': '12',
                'excursion_level': 'normal',
                'excursion_direction': 'normal',
                'has_excursion': False,
                'warning_exceeded': False,
                'critical_exceeded': False,
                'record_source': 'caller_supplied_synthetic',
                'caller_supplied_only': True,
                'live_sensor_integration': False,
                'sensor_verified': False,
                'food_safety_claimed': False,
                'regulatory_compliance_claimed': False,
                'external_calls': 0,
            },
        })

        # Inclusive boundaries, negative values and critical precedence.
        normal = self.create(
            period='Boundary-Normal', temperature_value='7.999999')
        low_warn = self.create(
            period='Boundary-Low-Warning', temperature_value='2')
        low_crit = self.create(
            period='Boundary-Low-Critical', temperature_value='-5')
        below_low_crit = self.create(
            period='Below-Low-Critical', temperature_value='-5.000001')
        high_warn = self.create(
            period='Boundary-High-Warning', temperature_value='8')
        high_crit = self.create(
            period='Boundary-High-Critical', temperature_value='12')
        above_high_crit = self.create(
            period='Above-High-Critical', temperature_value='12.5')
        below_range = self.create(
            period='Below-Range-Normal', temperature_value='-4',
            low_critical_threshold='-10', low_warning_threshold='-6',
            high_warning_threshold='8', high_critical_threshold='12')
        collapsed = self.create(
            period='Collapsed-Low', temperature_value='0',
            low_critical_threshold='0', low_warning_threshold='0',
            high_warning_threshold='5', high_critical_threshold='10')
        self.assertEqual(normal['excursion_level'], 'normal')
        self.assertFalse(normal['has_excursion'])
        self.assertEqual(low_warn['excursion_level'], 'warning')
        self.assertEqual(low_warn['excursion_direction'], 'low')
        self.assertTrue(low_warn['low_warning_exceeded'])
        self.assertFalse(low_warn['low_critical_exceeded'])
        self.assertTrue(low_warn['warning_exceeded'])
        self.assertFalse(low_warn['critical_exceeded'])
        self.assertEqual(low_crit['excursion_level'], 'critical')
        self.assertEqual(low_crit['excursion_direction'], 'low')
        self.assertTrue(low_crit['low_warning_exceeded'])
        self.assertTrue(low_crit['low_critical_exceeded'])
        self.assertTrue(low_crit['warning_exceeded'])
        self.assertTrue(low_crit['critical_exceeded'])
        self.assertEqual(low_crit['temperature_value'], '-5')
        self.assertEqual(below_low_crit['excursion_level'], 'critical')
        self.assertEqual(below_low_crit['excursion_direction'], 'low')
        self.assertEqual(high_warn['excursion_level'], 'warning')
        self.assertEqual(high_warn['excursion_direction'], 'high')
        self.assertTrue(high_warn['high_warning_exceeded'])
        self.assertFalse(high_warn['high_critical_exceeded'])
        self.assertEqual(high_crit['excursion_level'], 'critical')
        self.assertEqual(high_crit['excursion_direction'], 'high')
        self.assertTrue(high_crit['high_warning_exceeded'])
        self.assertTrue(high_crit['high_critical_exceeded'])
        self.assertEqual(above_high_crit['excursion_level'], 'critical')
        self.assertEqual(above_high_crit['excursion_direction'], 'high')
        self.assertEqual(below_range['excursion_level'], 'normal')
        self.assertEqual(below_range['excursion_direction'], 'normal')
        self.assertEqual(below_range['temperature_value'], '-4')
        self.assertEqual(collapsed['excursion_level'], 'critical')
        self.assertEqual(collapsed['excursion_direction'], 'low')
        self.assertTrue(collapsed['low_critical_exceeded'])
        self.assertTrue(collapsed['low_warning_exceeded'])

        # Decimal/int/float/string canonicalization and default actor.
        canonical = self.create(
            period='Decimal-Canonical',
            temperature_value=Decimal('-05.500000'),
            low_critical_threshold=Decimal('-6.0'),
            low_warning_threshold=Decimal('-4.0'),
            high_warning_threshold=Decimal('+8.000'),
            high_critical_threshold=Decimal('1E+1'),
            unit_label='degF')
        self.assertEqual(canonical['temperature_value'], '-5.5')
        self.assertEqual(canonical['low_critical_threshold'], '-6')
        self.assertEqual(canonical['low_warning_threshold'], '-4')
        self.assertEqual(canonical['high_warning_threshold'], '8')
        self.assertEqual(canonical['high_critical_threshold'], '10')
        self.assertEqual(canonical['unit_label'], 'degF')
        self.assertEqual(canonical['excursion_level'], 'warning')
        self.assertEqual(canonical['excursion_direction'], 'low')
        default_actor = self.create(
            period='Default-Actor', actor=None, temperature_value=float('-2.5'))
        self.assertEqual(default_actor['created_by'], 'system')
        self.assertEqual(default_actor['temperature_value'], '-2.5')
        self.assertEqual(default_actor['excursion_level'], 'warning')
        self.assertEqual(default_actor['excursion_direction'], 'low')
        decimal_int = self.create(
            period='Int-Value', temperature_value=4)
        self.assertEqual(decimal_int['temperature_value'], '4')
        sensitive = self.create(
            period='Sensitive-Actor', actor=SECRET_TEXT)
        self.assertEqual(sensitive['created_by'], ccl.REDACTED)
        pii_actor = self.create(
            period='PII-Actor', actor=EMAIL_FIXTURE)
        self.assertEqual(pii_actor['created_by'], ccl.REDACTED)
        phone_actor = self.create(
            period='Phone-Actor', actor=PHONE_FIXTURE)
        self.assertEqual(phone_actor['created_by'], ccl.REDACTED)

        # Excursion events and exact structural details.
        low_warn_events = self.store.list_history(
            TENANT_A, low_warn['reading_id'])
        self.assertEqual([event['action'] for event in low_warn_events],
                         ['created', 'excursion_raised'])
        self.assertEqual(low_warn_events[1]['detail'], {
            'asset_label': 'Cold-Room-01',
            'sensor_label': 'Temp-Sensor-01',
            'temperature_value': '2',
            'unit_label': 'degC',
            'period': 'Boundary-Low-Warning',
            'excursion_level': 'warning',
            'excursion_direction': 'low',
            'low_warning_exceeded': True,
            'low_critical_exceeded': False,
            'high_warning_exceeded': False,
            'high_critical_exceeded': False,
            'low_critical_threshold': '-5',
            'low_warning_threshold': '2',
            'high_warning_threshold': '8',
            'high_critical_threshold': '12',
        })
        high_crit_events = self.store.list_history(
            TENANT_A, high_crit['reading_id'])
        self.assertEqual([event['action'] for event in high_crit_events],
                         ['created', 'excursion_raised'])
        self.assertEqual(
            high_crit_events[1]['detail']['excursion_level'], 'critical')
        self.assertEqual(
            high_crit_events[1]['detail']['excursion_direction'], 'high')
        self.assertEqual(
            len(self.store.list_history(TENANT_A, normal['reading_id'])), 1)

        # Explicit id and same-tenant duplicate conflict.
        explicit_id = ccl.READING_ID_PREFIX + 'a' * 24
        explicit = self.create(
            period='Explicit-Id', temperature_value='4',
            reading_id=explicit_id)
        self.assertEqual(explicit['reading_id'], explicit_id)
        before = self.store.list_readings(TENANT_A, limit=500)
        before_events = self.store.list_history(TENANT_A, limit=500)
        with self.assertRaises(ccl.ColdChainConflictError) as caught:
            self.create(period='Duplicate', reading_id=explicit_id)
        self.assertEqual(str(caught.exception),
                         'Cold-chain reading already exists')
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(caught.exception.code, 'cold_chain_conflict')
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
                with self.assertRaises(ccl.ColdChainValidationError) as caught:
                    self.store.create_reading(tenant, **self.valid_kwargs())
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        invalid_cases = [
            {'asset_label': ''}, {'asset_label': '   '},
            {'asset_label': None}, {'asset_label': 123},
            {'asset_label': 'bad\nlabel'}, {'asset_label': 'a' * 161},
            {'asset_label': SECRET_TEXT}, {'asset_label': EMAIL_FIXTURE},
            {'asset_label': PHONE_FIXTURE}, {'asset_label': URL_FIXTURE},
            {'sensor_label': ''}, {'sensor_label': 'bad\tlabel'},
            {'sensor_label': 's' * 161}, {'sensor_label': SECRET_TEXT},
            {'sensor_label': EMAIL_FIXTURE},
            {'sensor_label': PHONE_FIXTURE},
            {'unit_label': ''}, {'unit_label': '   '}, {'unit_label': 1},
            {'unit_label': 'u' * 65}, {'unit_label': 'bad\nunit'},
            {'unit_label': SECRET_TEXT}, {'unit_label': EMAIL_FIXTURE},
            {'unit_label': PHONE_FIXTURE}, {'unit_label': URL_FIXTURE},
            {'period': ''}, {'period': ' bad'},
            {'period': 'bad period'}, {'period': 'p' * 65},
            {'period': 'bad\nperiod'}, {'period': SECRET_TEXT},
            {'period': EMAIL_FIXTURE}, {'period': PHONE_FIXTURE},
            {'period': None},
            {'temperature_value': None}, {'temperature_value': True},
            {'temperature_value': '1e2'}, {'temperature_value': ' 1'},
            {'temperature_value': '1.1234567'},
            {'temperature_value': '1000000000.000001'},
            {'temperature_value': '-1000000000.000001'},
            {'temperature_value': float('nan')},
            {'temperature_value': float('inf')},
            {'temperature_value': 10 ** 400},
            {'temperature_value': SECRET_TEXT},
            {'low_critical_threshold': None},
            {'low_critical_threshold': True},
            {'low_critical_threshold': '1.1234567'},
            {'low_critical_threshold': float('nan')},
            {'low_critical_threshold': float('inf')},
            {'low_critical_threshold': SECRET_TEXT},
            {'low_warning_threshold': None},
            {'low_warning_threshold': SECRET_TEXT},
            {'high_warning_threshold': None},
            {'high_warning_threshold': SECRET_TEXT},
            {'high_critical_threshold': None},
            {'high_critical_threshold': SECRET_TEXT},
            {'low_critical_threshold': '3'},
            {'low_warning_threshold': '8'},
            {'high_warning_threshold': '1'},
            {'high_critical_threshold': '7'},
            {'actor': ''}, {'actor': '  '}, {'actor': 123},
            {'actor': 'a' * 255}, {'actor': 'bad\nactor'},
            {'at': 'bad'}, {'at': datetime(2026, 12, 22, 8, 0)},
            {'at': True}, {'at': date(2026, 12, 22)},
            {'at': float('nan')}, {'at': SECRET_TEXT},
            {'reading_id': 'bad'},
            {'reading_id': ccl.READING_ID_PREFIX + 'A' * 24},
            {'reading_id': ccl.READING_ID_PREFIX + 'a' * 23},
            {'reading_id': 123}, {'reading_id': SECRET_TEXT},
        ]
        for overrides in invalid_cases:
            with self.subTest(overrides=overrides):
                with self.assertRaises(ccl.ColdChainValidationError) as caught:
                    self.create(**overrides)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for extra_key, extra_value in (
            ('email', EMAIL_FIXTURE), ('price', 10),
            ('sensor_id', 'synthetic-sensor'), ('device_id', 'dev-1'),
            ('food_type', 'synthetic-food'), ('customer', 'synthetic'),
            ('notes', SECRET_TEXT),
        ):
            with self.subTest(extra_key=extra_key):
                kwargs = self.valid_kwargs()
                kwargs[extra_key] = extra_value
                with self.assertRaises(ccl.ColdChainValidationError) as caught:
                    self.store.create_reading(TENANT_A, **kwargs)
                self.assertEqual(str(caught.exception),
                                 'Unsupported fields are not accepted')
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(
            len(self.store.list_readings(TENANT_A, limit=500)['items']),
            base_count)
        self.assertEqual(
            self.store.list_history(TENANT_A, limit=500), base_events)

    def test_list_excursions_filters_order_pagination_history_and_validation(self):
        def make(period, asset, sensor, unit, value, minutes):
            return self.create(
                period=period, asset_label=asset, sensor_label=sensor,
                unit_label=unit, temperature_value=value,
                low_critical_threshold='-5', low_warning_threshold='2',
                high_warning_threshold='8', high_critical_threshold='12',
                at=T0 + timedelta(minutes=minutes))

        r1 = make('P1', 'Asset-A', 'Sensor-01', 'degC', '4', 0)
        r2 = make('P1', 'Asset-A', 'Sensor-01', 'degC', '1', 1)
        r3 = make('P2', 'Asset-B', 'Sensor-02', 'degF', '-6', 2)
        r4 = make('P1', 'Asset-B', 'Sensor-02', 'degC', '8', 3)
        r5 = make('P2', 'Asset-A', 'Sensor-02', 'degF', '13', 4)
        r6 = make('P2', 'Asset-A', 'Sensor-02', 'degF', '20', 4)
        self.assertEqual(r1['excursion_level'], 'normal')
        self.assertEqual(r2['excursion_level'], 'warning')
        self.assertEqual(r2['excursion_direction'], 'low')
        self.assertEqual(r3['excursion_level'], 'critical')
        self.assertEqual(r3['excursion_direction'], 'low')
        self.assertEqual(r4['excursion_level'], 'warning')
        self.assertEqual(r4['excursion_direction'], 'high')
        self.assertEqual(r5['excursion_level'], 'critical')
        self.assertEqual(r5['excursion_direction'], 'high')
        self.assertEqual(r6['excursion_level'], 'critical')

        def ids(result):
            return [item['reading_id'] for item in result['items']]

        self.assertEqual(
            ids(self.store.list_readings(TENANT_A)),
            [r5['reading_id'], r6['reading_id'], r4['reading_id'],
             r3['reading_id'], r2['reading_id'], r1['reading_id']])
        self.assertEqual(
            ids(self.store.list_readings(TENANT_A, excursion_level='normal')),
            [r1['reading_id']])
        self.assertEqual(
            ids(self.store.list_readings(TENANT_A, excursion_level='warning')),
            [r4['reading_id'], r2['reading_id']])
        self.assertEqual(
            ids(self.store.list_readings(TENANT_A, excursion_level='critical')),
            [r5['reading_id'], r6['reading_id'], r3['reading_id']])
        self.assertEqual(
            ids(self.store.list_readings(TENANT_A, excursion_direction='low')),
            [r3['reading_id'], r2['reading_id']])
        self.assertEqual(
            ids(self.store.list_readings(
                TENANT_A, excursion_direction='high')),
            [r5['reading_id'], r6['reading_id'], r4['reading_id']])
        self.assertEqual(
            ids(self.store.list_readings(
                TENANT_A, excursion_direction='normal')),
            [r1['reading_id']])
        self.assertEqual(
            ids(self.store.list_readings(TENANT_A, asset_label='  asset-a  ')),
            [r5['reading_id'], r6['reading_id'], r2['reading_id'],
             r1['reading_id']])
        self.assertEqual(
            ids(self.store.list_readings(
                TENANT_A, sensor_label='sensor-01')),
            [r2['reading_id'], r1['reading_id']])
        self.assertEqual(
            ids(self.store.list_readings(TENANT_A, period='p1')),
            [r4['reading_id'], r2['reading_id'], r1['reading_id']])
        self.assertEqual(
            ids(self.store.list_readings(TENANT_A, unit_label='  DEGC  ')),
            [r4['reading_id'], r2['reading_id'], r1['reading_id']])
        self.assertEqual(
            ids(self.store.list_readings(
                TENANT_A, asset_label='Asset-B', period='P1')),
            [r4['reading_id']])
        self.assertEqual(
            ids(self.store.list_readings(
                TENANT_A, asset_label='Asset-A', sensor_label='Sensor-02',
                excursion_level='critical')),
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
            TENANT_A, ccl.READING_ID_PREFIX + 'f' * 24))
        for kwargs in (
            {'excursion_level': 'high'}, {'excursion_level': SECRET_TEXT},
            {'excursion_direction': 'sideways'},
            {'excursion_direction': SECRET_TEXT},
            {'asset_label': ''}, {'asset_label': '   '},
            {'asset_label': SECRET_TEXT}, {'asset_label': EMAIL_FIXTURE},
            {'asset_label': PHONE_FIXTURE},
            {'sensor_label': ''}, {'sensor_label': SECRET_TEXT},
            {'sensor_label': PHONE_FIXTURE},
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
                with self.assertRaises(ccl.ColdChainValidationError) as caught:
                    self.store.list_readings(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))

        excursions = self.store.list_excursions(TENANT_A)
        self.assertEqual(
            ids(excursions),
            [r5['reading_id'], r6['reading_id'], r4['reading_id'],
             r3['reading_id'], r2['reading_id']])
        self.assertEqual(excursions['count'], 5)
        self.assertEqual(
            ids(self.store.list_excursions(TENANT_A, excursion_level='warning')),
            [r4['reading_id'], r2['reading_id']])
        self.assertEqual(
            ids(self.store.list_excursions(
                TENANT_A, excursion_level='critical')),
            [r5['reading_id'], r6['reading_id'], r3['reading_id']])
        self.assertEqual(
            ids(self.store.list_excursions(
                TENANT_A, excursion_direction='low')),
            [r3['reading_id'], r2['reading_id']])
        self.assertEqual(
            ids(self.store.list_excursions(
                TENANT_A, excursion_direction='high')),
            [r5['reading_id'], r6['reading_id'], r4['reading_id']])
        self.assertEqual(
            ids(self.store.list_excursions(
                TENANT_A, asset_label='Asset-A',
                excursion_level='critical')),
            [r5['reading_id'], r6['reading_id']])
        self.assertEqual(
            ids(self.store.list_excursions(TENANT_A, unit_label='degF')),
            [r5['reading_id'], r6['reading_id'], r3['reading_id']])
        self.assertEqual(
            ids(self.store.list_excursions(TENANT_A, limit=2, offset=1)),
            [r6['reading_id'], r4['reading_id']])
        self.assertEqual(
            self.store.list_excursions(TENANT_A, limit=2, offset=5),
            {'items': [], 'count': 0})
        for kwargs in (
            {'excursion_level': 'normal'}, {'excursion_level': 'high'},
            {'excursion_direction': 'normal'},
            {'excursion_level': SECRET_TEXT},
            {'excursion_direction': SECRET_TEXT},
            {'asset_label': SECRET_TEXT}, {'sensor_label': SECRET_TEXT},
            {'period': SECRET_TEXT}, {'unit_label': SECRET_TEXT},
            {'limit': 0}, {'limit': 501}, {'offset': -1},
            {'offset': 100001},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ccl.ColdChainValidationError) as caught:
                    self.store.list_excursions(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))

        events = self.store.list_history(TENANT_A)
        self.assertEqual(len(events), 11)
        self.assertEqual([event['event_id'] for event in events],
                         list(range(1, 12)))
        self.assertEqual([event['action'] for event in events], [
            'created', 'created', 'excursion_raised', 'created',
            'excursion_raised', 'created', 'excursion_raised', 'created',
            'excursion_raised', 'created', 'excursion_raised',
        ])
        self.assertEqual(
            [event['action'] for event in self.store.list_history(
                TENANT_A, reading_id=r2['reading_id'])],
            ['created', 'excursion_raised'])
        self.assertEqual(
            len(self.store.list_history(TENANT_A, action='created')), 6)
        self.assertEqual(
            len(self.store.list_history(TENANT_A, action='excursion_raised')),
            5)
        self.assertEqual(
            [event['event_id'] for event in self.store.list_history(
                TENANT_A, limit=2, offset=1)], [2, 3])
        self.assertEqual(
            self.store.list_history(TENANT_A, limit=2, offset=11), [])
        self.assertEqual(self.store.list_events(TENANT_A), events)
        self.assertEqual(self.store.list_audit(TENANT_A), events)
        self.assertEqual(self.store.cold_chain_history(TENANT_A), events)
        for kwargs in (
            {'action': 'updated'}, {'action': SECRET_TEXT},
            {'reading_id': 'bad'}, {'reading_id': SECRET_TEXT},
            {'limit': 0}, {'limit': 501}, {'limit': True},
            {'offset': -1}, {'offset': 100001}, {'offset': True},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ccl.ColdChainValidationError) as caught:
                    self.store.list_history(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))

    def test_rollups_by_period_asset_sensor_units_filters_and_validation(self):
        def make(period, asset, sensor, unit, value, minutes):
            return self.create(
                period=period, asset_label=asset, sensor_label=sensor,
                unit_label=unit, temperature_value=value,
                low_critical_threshold='-5', low_warning_threshold='2',
                high_warning_threshold='8', high_critical_threshold='12',
                at=T0 + timedelta(minutes=minutes))

        r1 = make('P1', 'Asset-A', 'Sensor-1', 'degC', '4', 0)
        r2 = make('P1', 'Asset-A', 'Sensor-1', 'degC', '2', 1)
        r3 = make('P2', 'Asset-A', 'Sensor-1', 'degC', '13', 2)
        r4 = make('P1', 'Asset-B', 'Sensor-2', 'degC', '8', 3)
        r5 = self.create(
            period='P1', asset_label='Asset-B', sensor_label='Sensor-2',
            unit_label='degF', temperature_value='-1.5',
            low_critical_threshold='-5', low_warning_threshold='0',
            high_warning_threshold='5', high_critical_threshold='10',
            at=T0 + timedelta(minutes=4))
        r6 = self.create(
            period='P2', asset_label='Asset-B', sensor_label='Sensor-2',
            unit_label='degF', temperature_value='12',
            low_critical_threshold='-5', low_warning_threshold='0',
            high_warning_threshold='5', high_critical_threshold='10',
            at=T0 + timedelta(minutes=5))
        r7 = self.create(
            period='P2', asset_label='Asset-A', sensor_label='Sensor-3',
            unit_label='degF', temperature_value='3',
            low_critical_threshold='-5', low_warning_threshold='0',
            high_warning_threshold='5', high_critical_threshold='10',
            at=T0 + timedelta(minutes=6))

        period = self.store.rollup_readings(TENANT_A, group_by='period')
        self.assertEqual(period, {
            'tenant_id': TENANT_A,
            'group_by': 'period',
            'groups': [
                {'group_key': 'p1', 'label': 'P1', 'unit_label': 'degC',
                 'reading_count': 3, 'min_temperature': '2',
                 'max_temperature': '8', 'normal_count': 1,
                 'warning_count': 2, 'critical_count': 0,
                 'excursion_count': 2, 'low_excursion_count': 1,
                 'high_excursion_count': 1},
                {'group_key': 'p1', 'label': 'P1', 'unit_label': 'degF',
                 'reading_count': 1, 'min_temperature': '-1.5',
                 'max_temperature': '-1.5', 'normal_count': 0,
                 'warning_count': 1, 'critical_count': 0,
                 'excursion_count': 1, 'low_excursion_count': 1,
                 'high_excursion_count': 0},
                {'group_key': 'p2', 'label': 'P2', 'unit_label': 'degC',
                 'reading_count': 1, 'min_temperature': '13',
                 'max_temperature': '13', 'normal_count': 0,
                 'warning_count': 0, 'critical_count': 1,
                 'excursion_count': 1, 'low_excursion_count': 0,
                 'high_excursion_count': 1},
                {'group_key': 'p2', 'label': 'P2', 'unit_label': 'degF',
                 'reading_count': 2, 'min_temperature': '3',
                 'max_temperature': '12', 'normal_count': 1,
                 'warning_count': 0, 'critical_count': 1,
                 'excursion_count': 1, 'low_excursion_count': 0,
                 'high_excursion_count': 1},
            ],
            'group_count': 4,
            'total_readings': 7,
            'normal_count': 2,
            'warning_count': 3,
            'critical_count': 2,
            'excursion_count': 5,
            'low_excursion_count': 2,
            'high_excursion_count': 3,
            'unit_totals': [
                {'unit_label': 'degC', 'reading_count': 4,
                 'min_temperature': '2', 'max_temperature': '13',
                 'normal_count': 1, 'warning_count': 2,
                 'critical_count': 1, 'excursion_count': 3,
                 'low_excursion_count': 1, 'high_excursion_count': 2},
                {'unit_label': 'degF', 'reading_count': 3,
                 'min_temperature': '-1.5', 'max_temperature': '12',
                 'normal_count': 1, 'warning_count': 1,
                 'critical_count': 1, 'excursion_count': 2,
                 'low_excursion_count': 1, 'high_excursion_count': 1},
            ],
            'mixed_units': True,
            'min_temperature': None,
            'max_temperature': None,
        })
        self.assertEqual(self.store.period_rollup(TENANT_A), period)
        asset = self.store.asset_rollup(TENANT_A)
        self.assertEqual(
            [(g['group_key'], g['unit_label'], g['reading_count'],
              g['min_temperature'], g['max_temperature'],
              g['normal_count'], g['warning_count'], g['critical_count'],
              g['excursion_count'], g['low_excursion_count'],
              g['high_excursion_count']) for g in asset['groups']],
            [('asset-a', 'degC', 3, '2', '13', 1, 1, 1, 2, 1, 1),
             ('asset-a', 'degF', 1, '3', '3', 1, 0, 0, 0, 0, 0),
             ('asset-b', 'degC', 1, '8', '8', 0, 1, 0, 1, 0, 1),
             ('asset-b', 'degF', 2, '-1.5', '12', 0, 1, 1, 2, 1, 1)])
        self.assertEqual(asset['group_count'], 4)
        self.assertEqual(asset['total_readings'], 7)
        self.assertEqual(asset['excursion_count'], 5)
        self.assertTrue(asset['mixed_units'])
        self.assertIsNone(asset['min_temperature'])
        sensor = self.store.sensor_rollup(TENANT_A)
        self.assertEqual(
            [(g['group_key'], g['unit_label'], g['reading_count'],
              g['min_temperature'], g['max_temperature'],
              g['normal_count'], g['warning_count'], g['critical_count'],
              g['excursion_count'], g['low_excursion_count'],
              g['high_excursion_count']) for g in sensor['groups']],
            [('sensor-1', 'degC', 3, '2', '13', 1, 1, 1, 2, 1, 1),
             ('sensor-2', 'degC', 1, '8', '8', 0, 1, 0, 1, 0, 1),
             ('sensor-2', 'degF', 2, '-1.5', '12', 0, 1, 1, 2, 1, 1),
             ('sensor-3', 'degF', 1, '3', '3', 1, 0, 0, 0, 0, 0)])
        self.assertEqual(sensor['group_count'], 4)

        single_unit = self.store.rollup_readings(
            TENANT_A, group_by='period', unit_label=' DEGC ')
        self.assertEqual(
            [(g['group_key'], g['unit_label'], g['reading_count'],
              g['min_temperature'], g['max_temperature']) for g in
             single_unit['groups']],
            [('p1', 'degC', 3, '2', '8'), ('p2', 'degC', 1, '13', '13')])
        self.assertEqual(single_unit['unit_totals'], [{
            'unit_label': 'degC', 'reading_count': 4,
            'min_temperature': '2', 'max_temperature': '13',
            'normal_count': 1, 'warning_count': 2, 'critical_count': 1,
            'excursion_count': 3, 'low_excursion_count': 1,
            'high_excursion_count': 2,
        }])
        self.assertFalse(single_unit['mixed_units'])
        self.assertEqual(single_unit['min_temperature'], '2')
        self.assertEqual(single_unit['max_temperature'], '13')
        self.assertEqual(single_unit['total_readings'], 4)
        self.assertEqual(single_unit['excursion_count'], 3)
        filtered = self.store.rollup_readings(
            TENANT_A, group_by='period', asset_label='Asset-B',
            excursion_direction='high')
        self.assertEqual(
            [(g['group_key'], g['unit_label'], g['reading_count'],
              g['normal_count'], g['warning_count'], g['critical_count'],
              g['excursion_count'], g['low_excursion_count'],
              g['high_excursion_count']) for g in filtered['groups']],
            [('p1', 'degC', 1, 0, 1, 0, 1, 0, 1),
             ('p2', 'degF', 1, 0, 0, 1, 1, 0, 1)])
        self.assertEqual(filtered['total_readings'], 2)
        self.assertEqual(filtered['excursion_count'], 2)
        self.assertTrue(filtered['mixed_units'])
        self.assertIsNone(filtered['min_temperature'])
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
            'excursion_count': 0,
            'low_excursion_count': 0,
            'high_excursion_count': 0,
            'unit_totals': [],
            'mixed_units': False,
            'min_temperature': None,
            'max_temperature': None,
        })
        for kwargs in (
            {'group_by': 'site'}, {'group_by': 'monitor'},
            {'group_by': SECRET_TEXT}, {'group_by': None},
            {'excursion_level': 'high'},
            {'excursion_level': SECRET_TEXT},
            {'excursion_direction': 'sideways'},
            {'excursion_direction': SECRET_TEXT},
            {'asset_label': SECRET_TEXT}, {'sensor_label': SECRET_TEXT},
            {'period': SECRET_TEXT}, {'unit_label': SECRET_TEXT},
            {'unit_label': EMAIL_FIXTURE},
            {'asset_label': ''}, {'period': 'bad period'},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ccl.ColdChainValidationError) as caught:
                    self.store.rollup_readings(TENANT_A, **kwargs)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))

    def test_strict_tenant_isolation_same_ids_labels_units_and_events(self):
        store = ccl.PilotColdChainLogRegistry(
            Path(self.tmp.name) / 'tenant-isolation.sqlite3',
            now=lambda: T0)
        self.addCleanup(store.close)
        shared_id = ccl.READING_ID_PREFIX + 'a' * 24
        b_only_id = ccl.READING_ID_PREFIX + 'b' * 24
        shared_kwargs = dict(
            asset_label='Shared Asset', sensor_label='Shared Sensor',
            unit_label='degC', period='P1',
            low_critical_threshold='-5', low_warning_threshold='2',
            high_warning_threshold='8', high_critical_threshold='12',
            at=T0)
        a = store.create_reading(
            TENANT_A, temperature_value='4', actor=ACTOR,
            reading_id=shared_id, **shared_kwargs)
        b = store.create_reading(
            TENANT_B, temperature_value='13', actor=ACTOR_B,
            reading_id=shared_id, **shared_kwargs)
        b_only = store.create_reading(
            TENANT_B, asset_label='B Only Asset',
            sensor_label='B Only Sensor', unit_label='degF', period='P2',
            temperature_value='1',
            low_critical_threshold='-5', low_warning_threshold='0',
            high_warning_threshold='5', high_critical_threshold='10',
            actor=ACTOR_B, at=T0, reading_id=b_only_id)
        self.assertEqual(a['tenant_id'], TENANT_A)
        self.assertEqual(b['tenant_id'], TENANT_B)
        self.assertEqual(a['reading_id'], b['reading_id'])
        self.assertEqual(a['excursion_level'], 'normal')
        self.assertEqual(b['excursion_level'], 'critical')
        self.assertEqual(b['excursion_direction'], 'high')
        self.assertEqual(b_only['excursion_level'], 'normal')
        self.assertEqual(store.get_reading(TENANT_A, shared_id), a)
        self.assertEqual(store.get_reading(TENANT_B, shared_id), b)
        self.assertEqual(store.get_reading(TENANT_B, b_only_id), b_only)
        self.assertIsNone(store.get_reading(TENANT_A, b_only_id))
        self.assertIsNone(store.get_reading(
            TENANT_A, ccl.READING_ID_PREFIX + 'f' * 24))
        self.assertEqual(
            [item['reading_id'] for item in store.list_readings(
                TENANT_A)['items']], [shared_id])
        self.assertEqual(
            [item['reading_id'] for item in store.list_readings(
                TENANT_B)['items']], [shared_id, b_only_id])
        self.assertEqual(
            [item['reading_id'] for item in store.list_excursions(
                TENANT_A)['items']], [])
        self.assertEqual(
            [item['reading_id'] for item in store.list_excursions(
                TENANT_B)['items']], [shared_id])
        self.assertEqual(store.list_readings(
            TENANT_A, asset_label='B Only Asset'), {'items': [], 'count': 0})
        summary_a = store.period_rollup(TENANT_A)
        self.assertEqual(summary_a['total_readings'], 1)
        self.assertEqual(summary_a['normal_count'], 1)
        self.assertEqual(summary_a['min_temperature'], '4')
        self.assertEqual(summary_a['max_temperature'], '4')
        summary_b = store.period_rollup(TENANT_B)
        self.assertEqual(summary_b['total_readings'], 2)
        self.assertEqual(summary_b['normal_count'], 1)
        self.assertEqual(summary_b['critical_count'], 1)
        self.assertTrue(summary_b['mixed_units'])
        self.assertIsNone(summary_b['min_temperature'])
        self.assertIsNone(summary_b['max_temperature'])
        events_a = store.list_history(TENANT_A)
        events_b = store.list_history(TENANT_B)
        self.assertEqual(len(events_a), 1)
        self.assertEqual(len(events_b), 3)
        self.assertEqual(events_a[0]['action'], 'created')
        self.assertEqual(events_a[0]['detail']['temperature_value'], '4')
        self.assertEqual([event['action'] for event in events_b],
                         ['created', 'excursion_raised', 'created'])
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
            store.list_history(TENANT_A, action='excursion_raised'), [])
        with self.assertRaises(ccl.ColdChainConflictError):
            store.create_reading(
                TENANT_A, temperature_value='4', actor=ACTOR,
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
                with self.assertRaises(ccl.ColdChainValidationError):
                    ccl.PilotColdChainLogRegistry(':memory:', **kwargs)

        for clock_value in (
            T0, iso(T0), '2026-12-22T08:00:00Z', T0.timestamp(),
        ):
            with self.subTest(clock_value=clock_value):
                with ccl.PilotColdChainLogRegistry(
                        ':memory:', now=lambda value=clock_value: value,
                        id_generator=next_id_generator()) as clock_store:
                    made = self.create(store=clock_store)
                    self.assertEqual(made['created_at'], iso(T0))
                    self.assertEqual(
                        clock_store.list_history(TENANT_A)[0]['at'], iso(T0))
        with ccl.PilotColdChainLogRegistry(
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

        bad_clock = ccl.PilotColdChainLogRegistry(
            ':memory:', now=lambda: (_ for _ in ()).throw(
                RuntimeError(SECRET_TEXT)))
        self.addCleanup(bad_clock.close)
        with self.assertRaises(ccl.ColdChainValidationError) as caught:
            self.create(store=bad_clock)
        self.assertEqual(str(caught.exception),
                         'Cold-chain registry clock is invalid')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for generator in (
            lambda prefix: 123,
            lambda prefix: 'bad',
            lambda prefix: (_ for _ in ()).throw(RuntimeError(SECRET_TEXT)),
        ):
            gen_store = ccl.PilotColdChainLogRegistry(
                ':memory:', now=lambda: T0, id_generator=generator)
            self.addCleanup(gen_store.close)
            with self.assertRaises(ccl.ColdChainValidationError) as caught:
                self.create(store=gen_store)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))

        calls = [0]

        def same_id(prefix):
            calls[0] += 1
            return ccl.READING_ID_PREFIX + 'a' * 24

        with ccl.PilotColdChainLogRegistry(
                ':memory:', now=lambda: T0,
                id_generator=same_id) as collision:
            first = self.create(store=collision)
            self.assertEqual(first['reading_id'],
                             ccl.READING_ID_PREFIX + 'a' * 24)
            calls_before = calls[0]
            with self.assertRaises(ccl.ColdChainStorageError) as caught:
                self.create(store=collision, period='Collision-Two')
            self.assertEqual(str(caught.exception),
                             'Could not allocate cold-chain reading id')
            self.assertEqual(calls[0],
                             calls_before + ccl.ID_ALLOCATION_ATTEMPTS)
            self.assertEqual(
                len(collision.list_readings(TENANT_A)['items']), 1)
            self.assertEqual(len(collision.list_history(TENANT_A)), 1)

        with ccl.PilotColdChainLogRegistry(
                ':memory:', now=lambda: T0,
                id_generator=next_id_generator(),
                max_readings_per_tenant=2) as quota:
            q1 = self.create(store=quota, period='Quota-One')
            q2 = self.create(store=quota, period='Quota-Two')
            with self.assertRaises(ccl.ColdChainLimitError) as caught:
                self.create(store=quota, period='Quota-Three')
            self.assertEqual(
                str(caught.exception),
                'Cold-chain reading limit reached for this tenant')
            self.assertEqual(caught.exception.status, 409)
            self.assertEqual(caught.exception.code, 'cold_chain_limit')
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
        with self.assertRaises(ccl.ColdChainStorageError) as caught:
            ccl.PilotColdChainLogRegistry(bad_dir)
        self.assertEqual(str(caught.exception),
                         'Cold-chain log registry storage unavailable')
        self.assertNotIn(self.tmp.name, str(caught.exception))
        real_path = Path(self.tmp.name) / 'real-target.sqlite3'
        real_path.write_bytes(b'')
        link_path = Path(self.tmp.name) / 'link.sqlite3'
        link_path.symlink_to(real_path)
        with self.assertRaises(ccl.ColdChainStorageError) as caught:
            ccl.PilotColdChainLogRegistry(link_path)
        self.assertNotIn(self.tmp.name, str(caught.exception))
        with self.assertRaises(ccl.ColdChainStorageError):
            ccl.PilotColdChainLogRegistry('')

        closed = ccl.PilotColdChainLogRegistry(':memory:', now=lambda: T0)
        closed.close()
        closed.close()
        for action in (
            lambda: self.create(store=closed),
            lambda: closed.get_reading(TENANT_A, generated_id(1)),
            lambda: closed.list_readings(TENANT_A),
            lambda: closed.list_excursions(TENANT_A),
            lambda: closed.rollup_readings(TENANT_A),
            lambda: closed.list_history(TENANT_A),
        ):
            with self.assertRaises(ccl.ColdChainStorageError):
                action()
        with ccl.PilotColdChainLogRegistry(
                ':memory:', now=lambda: T0,
                id_generator=next_id_generator()) as ctx_store:
            self.assertEqual(self.create(store=ctx_store)['reading_id'],
                             ccl.READING_ID_PREFIX + format(1, '024x'))

        with ccl.PilotColdChainLogRegistry(
                ':memory:', now=lambda: T0,
                id_generator=next_id_generator()) as concurrent:
            def worker(index):
                return concurrent.create_reading(
                    TENANT_A, asset_label='Asset-A',
                    sensor_label='Sensor-1', temperature_value='1',
                    unit_label='degC', period='P1',
                    low_critical_threshold='-5', low_warning_threshold='2',
                    high_warning_threshold='8',
                    high_critical_threshold='12', actor=ACTOR, at=T0)

            with ThreadPoolExecutor(max_workers=4) as pool:
                results = list(pool.map(worker, range(6)))
            self.assertEqual(len(results), 6)
            self.assertEqual(len({
                result['reading_id'] for result in results}), 6)
            self.assertTrue(all(
                result['excursion_level'] == 'warning'
                for result in results))
            self.assertEqual(
                len(concurrent.list_readings(TENANT_A, limit=500)['items']), 6)
            self.assertEqual(len(concurrent.list_history(TENANT_A)), 12)

    def test_persistence_private_perms_triggers_schema_and_ast_guard(self):
        first = self.create(period='P1', temperature_value='4')
        warning = self.create(period='P1', temperature_value='1')
        critical = self.create(
            period='P2', unit_label='degF', temperature_value='13')
        sensitive = self.create(
            period='Sensitive-Actor', temperature_value='4', actor=SECRET_TEXT)
        self.assertEqual(sensitive['created_by'], ccl.REDACTED)
        history = self.store.list_history(TENANT_A)
        self.assertEqual(len(history), 6)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.path.parent.stat().st_mode), 0o700)
        self.store.close()
        raw = self.path.read_bytes()
        self.assertNotIn(SECRET_MARKER.encode(), raw)
        self.assertNotIn(EMAIL_FIXTURE.encode(), raw)

        reopened = ccl.PilotColdChainLogRegistry(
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
                tables, {ccl.COLD_CHAIN_READINGS_TABLE,
                         ccl.COLD_CHAIN_EVENTS_TABLE})
            reading_columns = {
                row[1] for row in db.execute(
                    f'PRAGMA table_info({ccl.COLD_CHAIN_READINGS_TABLE})')}
            event_columns = {
                row[1] for row in db.execute(
                    f'PRAGMA table_info({ccl.COLD_CHAIN_EVENTS_TABLE})')}
            forbidden = {
                'email', 'phone', 'address', 'person_label', 'customer',
                'contact', 'price', 'cost', 'currency', 'licence',
                'license', 'password', 'secret', 'token', 'notes',
                'description', 'sensor_id', 'device_id', 'feed_url',
                'food_type',
            }
            self.assertFalse((reading_columns | event_columns) & forbidden)
            self.assertEqual(
                db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
            raw_bad = [
                (f'DELETE FROM {ccl.COLD_CHAIN_READINGS_TABLE}'
                 ' WHERE tenant_id=? AND reading_id=?',
                 (TENANT_A, first['reading_id'])),
                (f'UPDATE {ccl.COLD_CHAIN_READINGS_TABLE} SET asset_label=?'
                 ' WHERE tenant_id=? AND reading_id=?',
                 ('Tampered', TENANT_A, first['reading_id'])),
                (f'UPDATE {ccl.COLD_CHAIN_READINGS_TABLE} SET sensor_label=?'
                 ' WHERE tenant_id=? AND reading_id=?',
                 ('Tampered', TENANT_A, first['reading_id'])),
                (f'UPDATE {ccl.COLD_CHAIN_READINGS_TABLE} SET unit_label=?'
                 ' WHERE tenant_id=? AND reading_id=?',
                 ('degF', TENANT_A, first['reading_id'])),
                (f'UPDATE {ccl.COLD_CHAIN_READINGS_TABLE} SET temperature_value=?'
                 ' WHERE tenant_id=? AND reading_id=?',
                 ('99', TENANT_A, first['reading_id'])),
                (f'UPDATE {ccl.COLD_CHAIN_READINGS_TABLE} SET high_warning_threshold=?'
                 ' WHERE tenant_id=? AND reading_id=?',
                 ('99', TENANT_A, first['reading_id'])),
                (f'UPDATE {ccl.COLD_CHAIN_READINGS_TABLE} SET excursion_level=?'
                 ' WHERE tenant_id=? AND reading_id=?',
                 ('critical', TENANT_A, first['reading_id'])),
                (f'UPDATE {ccl.COLD_CHAIN_EVENTS_TABLE} SET actor=? WHERE event_id=1',
                 ('Tampered',)),
                (f'DELETE FROM {ccl.COLD_CHAIN_EVENTS_TABLE}', ()),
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

        source = Path(ccl.__file__).read_text(encoding='utf-8')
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
        self.assertEqual(ccl.EXCURSION_LEVELS,
                         ('normal', 'warning', 'critical'))
        self.assertEqual(ccl.EXCURSION_FILTER_LEVELS,
                         ('warning', 'critical'))
        self.assertEqual(ccl.EXCURSION_DIRECTIONS,
                         ('normal', 'low', 'high'))
        self.assertEqual(ccl.EVENT_ACTIONS,
                         ('created', 'excursion_raised'))
        self.assertEqual(ccl.GROUP_BYS, ('period', 'asset', 'sensor'))
        self.assertEqual(ccl.MIN_TEMPERATURE_VALUE, Decimal('-1000000000'))
        self.assertEqual(ccl.MAX_TEMPERATURE_VALUE, Decimal('1000000000'))
        self.assertEqual(ccl.MAX_DECIMAL_PLACES, 6)
        self.assertEqual(ccl.DEFAULT_MAX_READINGS_PER_TENANT, 5000)
        self.assertEqual(ccl.HARD_MAX_READINGS_PER_TENANT, 10000)
        self.assertEqual(ccl.MAX_LABEL_CHARS, 160)
        self.assertEqual(ccl.MAX_UNIT_CHARS, 64)
        self.assertEqual(ccl.MAX_PERIOD_CHARS, 64)
        self.assertEqual(ccl.MAX_LIST_LIMIT, 500)
        self.assertEqual(ccl.MAX_LIST_OFFSET, 100000)
        self.assertIs(ccl.ColdChainLogRegistry,
                      ccl.PilotColdChainLogRegistry)
        self.assertIs(ccl.PilotColdChainLogStore,
                      ccl.PilotColdChainLogRegistry)
        self.assertIs(ccl.ColdChainLogStore, ccl.PilotColdChainLogRegistry)

    def test_determinism_no_external_calls_and_no_secret_storage(self):
        marker = Path(self.tmp.name) / 'synthetic-a404-target.txt'
        marker.write_text('SYNTHETIC-A404-NO-EXTERNAL-CALLS', encoding='utf-8')
        stdout = io.StringIO()
        stderr = io.StringIO()

        def run(store):
            first = self.create(
                store=store, asset_label='  Asset-Det  ',
                unit_label='degC', temperature_value='4')
            second = self.create(
                store=store, asset_label='Asset-Det',
                unit_label='degC', temperature_value='1',
                at=T0 + timedelta(minutes=1))
            third = self.create(
                store=store, asset_label='Asset-Det',
                unit_label='degF', temperature_value='13',
                at=T0 + timedelta(minutes=2), actor=SECRET_TEXT)
            return (
                first, second, third,
                store.list_readings(TENANT_A),
                store.list_excursions(TENANT_A),
                store.rollup_readings(TENANT_A, group_by='period'),
                store.period_rollup(TENANT_A),
                store.asset_rollup(TENANT_A),
                store.sensor_rollup(TENANT_A),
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
            with ccl.PilotColdChainLogRegistry(
                    ':memory:', now=lambda: T0,
                    id_generator=next_id_generator()) as one, \
                 ccl.PilotColdChainLogRegistry(
                    ':memory:', now=lambda: T0,
                    id_generator=next_id_generator()) as two:
                result_one = run(one)
                result_two = run(two)
            self.assertEqual(result_one, result_two)
            self.assertEqual(result_one[0]['reading_id'], generated_id(1))
            self.assertEqual(result_one[1]['reading_id'], generated_id(2))
            self.assertEqual(result_one[2]['reading_id'], generated_id(3))
            self.assertEqual(result_one[0]['excursion_level'], 'normal')
            self.assertEqual(result_one[1]['excursion_level'], 'warning')
            self.assertEqual(result_one[1]['excursion_direction'], 'low')
            self.assertEqual(result_one[2]['excursion_level'], 'critical')
            self.assertEqual(result_one[2]['excursion_direction'], 'high')
            self.assertEqual(result_one[2]['created_by'], ccl.REDACTED)
            self.assertEqual(result_one[5], result_one[6])
            self.assertTrue(result_one[6]['mixed_units'])
            self.assertIsNone(result_one[6]['min_temperature'])
            self.assertIsNone(result_one[6]['max_temperature'])
            for record in result_one[:3]:
                self.assertTrue(record['caller_supplied_only'])
                self.assertFalse(record['live_sensor_integration'])
                self.assertFalse(record['sensor_verified'])
                self.assertFalse(record['food_safety_claimed'])
                self.assertFalse(record['regulatory_compliance_claimed'])
                self.assertEqual(record['external_calls'], 0)
                self.assertEqual(record['caller_supplied_notice'],
                                 ccl.CALLER_SUPPLIED_NOTICE)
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
            'SYNTHETIC-A404-NO-EXTERNAL-CALLS')
        self.assertTrue(os.path.exists(marker))


if __name__ == '__main__':
    unittest.main()
