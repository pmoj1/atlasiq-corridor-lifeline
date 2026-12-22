"""A400 deterministic synthetic tests for pilot noise monitoring registry backend.

Temp SQLite/in-memory fixtures and injected clocks only; no real noise monitors,
sensors, utilities, customers, prices, contacts, network, email, provider,
deployment, secrets or package calls. Covers caller-supplied tenant noise
readings (site/monitor labels, period identifier, bounded dB),
warning/critical threshold alert levels/flags, list filters/pagination,
alerts query, deterministic period/site/monitor rollups, history queries,
strict tenant isolation, immutable/no-delete triggers, private persistence,
concurrency/id collisions, clock formats, secret/PII-free non-echoing errors,
and caller-supplied/no-live-sensor honesty hygiene.
"""
import ast
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import math
from pathlib import Path
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline import pilot_noise_monitoring as noise

BASE = datetime(2026, 12, 22, 0, 0, 0, tzinfo=timezone.utc)
SECOND = timedelta(seconds=1)
SECRET_MARKER = 'SYNTHETIC-A400-SECRET-MARKER-58'
PII_MARKER = 'synthetic.operator@example.invalid'
TENANT_A = 'tenant_alpha'
TENANT_B = 'tenant_beta'
TENANT_C = 'tenant_gamma'
NOI_A = 'noi_' + 'a' * 24
NOI_B = 'noi_' + 'b' * 24


class FakeClock:
    def __init__(self, value):
        self.value = value

    def __call__(self):
        return self.value


class DeterministicIds:
    def __init__(self, values=None):
        self._values = list(values) if values is not None else None
        self._index = 0
        self._counts = {}

    def __call__(self, prefix):
        if self._values is not None:
            value = self._values[self._index]
            self._index += 1
            assert value.startswith(prefix)
            return value
        index = self._counts.get(prefix, 0)
        self._counts[prefix] = index + 1
        return prefix + f'{index:024x}'


def iso(instant):
    return instant.isoformat(timespec='microseconds')


def reading_payload(**overrides):
    value = {
        'site_label': 'Synthetic Noise Site A',
        'monitor_label': 'NOISE-MONITOR-01',
        'period': '2026-12',
        'reading_db': '120.5',
        'warning_threshold_db': '100',
        'critical_threshold_db': '150',
    }
    value.update(overrides)
    return value


class ConstructorStorageTests(unittest.TestCase):
    def test_constants_constructor_private_storage_aliases_bounds(self):
        self.assertEqual(noise.NOISE_READINGS_TABLE,
                         'pilot_noise_monitoring_readings')
        self.assertEqual(noise.NOISE_EVENTS_TABLE,
                         'pilot_noise_monitoring_events')
        self.assertEqual(noise.READING_ID_PREFIX, 'noi_')
        self.assertEqual(noise.READING_ID_PATTERN, r'^noi_[0-9a-f]{24}$')
        self.assertEqual(noise.ALERT_LEVELS,
                         ('normal', 'warning', 'critical'))
        self.assertEqual(noise.ALERT_FILTER_LEVELS, ('warning', 'critical'))
        self.assertEqual(noise.EVENT_ACTIONS, ('created', 'alert_raised'))
        self.assertEqual(noise.GROUP_BYS, ('period', 'site', 'monitor'))
        self.assertEqual(noise.MAX_NOISE_DB, Decimal('200'))
        self.assertEqual(noise.MAX_DECIMAL_PLACES, 6)
        self.assertEqual(noise.DEFAULT_MAX_READINGS_PER_TENANT, 5000)
        self.assertEqual(noise.HARD_MAX_READINGS_PER_TENANT, 10000)
        self.assertEqual(noise.MAX_LIST_LIMIT, 500)
        self.assertEqual(noise.MAX_LIST_OFFSET, 100000)
        self.assertIn('sound-level meter',
                      noise.CALLER_SUPPLIED_NOTICE)
        self.assertIs(noise.NoiseMonitoringRegistry,
                      noise.PilotNoiseMonitoringRegistry)
        self.assertIs(noise.PilotNoiseMonitoringStore,
                      noise.PilotNoiseMonitoringRegistry)
        self.assertIs(noise.NoiseMonitoringStore, noise.PilotNoiseMonitoringRegistry)
        self.assertEqual(noise.NoiseMonitoringValidationError.status, 422)
        self.assertEqual(noise.NoiseMonitoringSecretError.code,
                         'noise_monitoring_secret_error')
        self.assertEqual(noise.NoiseMonitoringPIIError.code,
                         'noise_monitoring_pii_error')
        self.assertEqual(noise.NoiseMonitoringStorageError.status, 503)

        for bad_now in (42, 'clock', []):
            with self.assertRaises(noise.NoiseMonitoringValidationError):
                noise.PilotNoiseMonitoringRegistry(':memory:', now=bad_now)
        for bad_generator in (42, 'ids', []):
            with self.assertRaises(noise.NoiseMonitoringValidationError):
                noise.PilotNoiseMonitoringRegistry(
                    ':memory:', id_generator=bad_generator)
        for bad_max in (None, 0, -1, True, 1.5, '2', 10001):
            with self.assertRaises(
                    noise.NoiseMonitoringValidationError) as caught:
                noise.PilotNoiseMonitoringRegistry(
                    ':memory:', max_readings_per_tenant=bad_max)
            self.assertIn('max_readings_per_tenant', str(caught.exception))

        limited = noise.PilotNoiseMonitoringRegistry(
            ':memory:', now=FakeClock(BASE), max_readings_per_tenant=1,
            id_generator=DeterministicIds())
        self.addCleanup(limited.close)
        first = limited.create_reading(TENANT_A, **reading_payload())
        self.assertEqual(first['reading_id'], 'noi_' + '0' * 24)
        with self.assertRaises(noise.NoiseMonitoringLimitError) as caught:
            limited.create_reading(
                TENANT_A, **reading_payload(monitor_label='NOISE-MONITOR-02'))
        self.assertEqual(
            str(caught.exception),
            'Noise monitoring reading limit reached for this tenant')
        other = limited.create_reading(
            TENANT_B, **reading_payload(monitor_label='NOISE-MONITOR-03'))
        self.assertEqual(other['tenant_id'], TENANT_B)
        self.assertEqual(len(limited.list_history(TENANT_A)), 2)
        self.assertFalse(hasattr(limited, 'delete_reading'))
        self.assertFalse(hasattr(limited, 'update_reading'))

        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            real = root / 'real.sqlite3'
            real.write_bytes(b'')
            link = root / 'link.sqlite3'
            link.symlink_to(real)
            for bad_path in (root, link, '', None, 123):
                with self.assertRaises(
                        noise.NoiseMonitoringStorageError) as caught:
                    noise.PilotNoiseMonitoringRegistry(bad_path)
                self.assertEqual(
                    str(caught.exception),
                    'Noise monitoring registry storage unavailable')

        with noise.PilotNoiseMonitoringRegistry(
                ':memory:', now=FakeClock(BASE),
                id_generator=DeterministicIds()) as store:
            created = store.create_reading(TENANT_A, **reading_payload())
            self.assertEqual(created['reading_id'], 'noi_' + '0' * 24)
            self.assertEqual(store.get_reading(
                TENANT_A, created['reading_id']), created)
            self.assertIsNone(store.get_reading(TENANT_B,
                                                 created['reading_id']))
        store.close()
        store.close()
        with self.assertRaises(noise.NoiseMonitoringStorageError) as caught:
            store.list_readings(TENANT_A)
        self.assertEqual(
            str(caught.exception),
            'Noise monitoring registry storage unavailable')

        bad_output = noise.PilotNoiseMonitoringRegistry(
            ':memory:', now=FakeClock(BASE),
            id_generator=lambda prefix: 'bad_' + '0' * 24)
        self.addCleanup(bad_output.close)
        with self.assertRaises(noise.NoiseMonitoringValidationError) as caught:
            bad_output.create_reading(TENANT_A, **reading_payload())
        self.assertEqual(
            str(caught.exception), 'Noise monitoring id generator is invalid')
        self.assertEqual(bad_output.list_readings(TENANT_A)['items'], [])
        self.assertEqual(bad_output.list_history(TENANT_A), [])

        def raising_generator(prefix):
            raise RuntimeError('generator failed ' + SECRET_MARKER)

        raising = noise.PilotNoiseMonitoringRegistry(
            ':memory:', now=FakeClock(BASE),
            id_generator=raising_generator)
        self.addCleanup(raising.close)
        with self.assertRaises(noise.NoiseMonitoringValidationError) as caught:
            raising.create_reading(TENANT_A, **reading_payload())
        self.assertEqual(
            str(caught.exception), 'Noise monitoring id generator is invalid')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(raising.list_readings(TENANT_A)['items'], [])


class CreateValidationTests(unittest.TestCase):
    def test_create_validation_labels_pii_secrets_period_db_extra_fields(self):
        store = noise.PilotNoiseMonitoringRegistry(
            ':memory:', now=FakeClock(BASE), id_generator=DeterministicIds())
        self.addCleanup(store.close)
        first = store.create_reading(TENANT_A, **reading_payload())
        self.assertEqual(first['reading_id'], 'noi_' + '0' * 24)
        self.assertEqual(first['tenant_id'], TENANT_A)
        self.assertEqual(first['site_label'], 'Synthetic Noise Site A')
        self.assertEqual(first['monitor_label'], 'NOISE-MONITOR-01')
        self.assertEqual(first['period'], '2026-12')
        self.assertEqual(first['reading_db'], '120.5')
        self.assertEqual(first['warning_threshold_db'], '100')
        self.assertEqual(first['critical_threshold_db'], '150')
        self.assertEqual(first['alert_level'], 'warning')
        self.assertIs(first['is_normal'], False)
        self.assertIs(first['is_warning'], True)
        self.assertIs(first['is_critical'], False)
        self.assertIs(first['threshold_exceeded'], True)
        self.assertIs(first['warning_exceeded'], True)
        self.assertIs(first['critical_exceeded'], False)
        self.assertEqual(first['created_at'], iso(BASE))
        self.assertEqual(first['created_by'], 'system')
        self.assertEqual(first['record_source'],
                         'caller_supplied_synthetic')
        self.assertIs(first['caller_supplied_only'], True)
        self.assertIs(first['live_sensor_integration'], False)
        self.assertEqual(first['caller_supplied_notice'],
                         noise.CALLER_SUPPLIED_NOTICE)
        self.assertEqual(first['external_calls'], 0)
        history = store.list_history(TENANT_A, first['reading_id'], limit=500)
        self.assertEqual([row['action'] for row in history],
                         ['created', 'alert_raised'])
        self.assertEqual(history[1]['detail'], {
            'alert_level': 'warning',
            'reading_db': '120.5',
            'warning_threshold_db': '100',
            'critical_threshold_db': '150',
        })

        plus8 = timezone(timedelta(hours=8))
        canonical = store.create_reading(
            TENANT_A, **reading_payload(
                site_label='  Synthetic   Noise Site B  ',
                monitor_label='NOISE-MONITOR-02',
                period='2026-W51',
                reading_db=Decimal('55.5000000'),
                warning_threshold_db=60,
                critical_threshold_db='80.0',
                actor='  ops  ',
                at=(BASE + 5 * SECOND).astimezone(plus8)))
        self.assertEqual(canonical['site_label'], 'Synthetic   Noise Site B')
        self.assertEqual(canonical['monitor_label'], 'NOISE-MONITOR-02')
        self.assertEqual(canonical['period'], '2026-W51')
        self.assertEqual(canonical['reading_db'], '55.5')
        self.assertEqual(canonical['warning_threshold_db'], '60')
        self.assertEqual(canonical['critical_threshold_db'], '80')
        self.assertEqual(canonical['alert_level'], 'normal')
        self.assertEqual(canonical['created_by'], 'ops')
        self.assertEqual(canonical['created_at'], iso(BASE + 5 * SECOND))
        zero = store.create_reading(
            TENANT_A, **reading_payload(
                monitor_label='NOISE-MONITOR-03', reading_db=0,
                warning_threshold_db=10,
                critical_threshold_db=None))
        self.assertEqual(zero['reading_db'], '0')
        self.assertIsNone(zero['critical_threshold_db'])
        self.assertEqual(zero['alert_level'], 'normal')
        self.assertEqual(len(store.list_history(TENANT_A, zero['reading_id'])),
                         1)

        entries_before = store.list_readings(TENANT_A, limit=500)['items']
        history_before = store.list_history(TENANT_A, limit=500)

        for bad_tenant in (None, 123, '', ' tenant', 'tenant ', 'a b',
                           'a\tb', 'x\n', 't' * 201, ['tenant']):
            with self.assertRaises(
                    noise.NoiseMonitoringValidationError) as caught:
                store.create_reading(bad_tenant, **reading_payload(
                    monitor_label='NOISE-MONITOR-BAD-TENANT'))
            self.assertEqual(
                str(caught.exception), 'A valid tenant_id is required')

        for field, label in (('site_label', 'site_label'),
                             ('monitor_label', 'monitor_label')):
            for bad_label in (None, 123, '', '   ', 'bad\nlabel',
                              'bad\x00label', '\ud800', 'x' * 161):
                payload = reading_payload()
                payload[field] = bad_label
                with self.assertRaises(
                        noise.NoiseMonitoringValidationError) as caught:
                    store.create_reading(TENANT_A, **payload)
                message = str(caught.exception)
                self.assertTrue(message.startswith(label), message)
                self.assertNotIn(SECRET_MARKER, message)
            for secret_label in (
                    'token=' + SECRET_MARKER, 'Bearer SYNTHETICTOKEN',
                    'sk-' + 'a' * 12, 'password: ' + SECRET_MARKER):
                payload = reading_payload()
                payload[field] = secret_label
                with self.assertRaises(noise.NoiseMonitoringSecretError) as caught:
                    store.create_reading(TENANT_A, **payload)
                self.assertEqual(
                    str(caught.exception),
                    label + ' must not contain secret-like values')
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
            for pii_label in (PII_MARKER, '+61 400 123 456', '123456789',
                              'operator 987654321'):
                payload = reading_payload()
                payload[field] = pii_label
                with self.assertRaises(noise.NoiseMonitoringPIIError) as caught:
                    store.create_reading(TENANT_A, **payload)
                self.assertEqual(
                    str(caught.exception),
                    label + ' must not contain personal data')
                self.assertNotIn(PII_MARKER, str(caught.exception))
                self.assertNotIn('987654321', str(caught.exception))

        for bad_period in (None, 123, '', ' bad', 'bad period', 'bad/period',
                           'period@bad', 'x' * 65, ['2026-12']):
            with self.assertRaises(
                    noise.NoiseMonitoringValidationError) as caught:
                store.create_reading(
                    TENANT_A, **reading_payload(period=bad_period))
            self.assertEqual(str(caught.exception), 'period is invalid')
        for secret_period in ('token=' + SECRET_MARKER, 'sk-' + 'a' * 12,
                              'password: ' + SECRET_MARKER):
            with self.assertRaises(noise.NoiseMonitoringSecretError) as caught:
                store.create_reading(
                    TENANT_A, **reading_payload(period=secret_period))
            self.assertEqual(
                str(caught.exception),
                'period must not contain secret-like values')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))

        for field in (
                'reading_db', 'warning_threshold_db',
                'critical_threshold_db'):
            for bad_value in (None, True, False, [], {}, ' 10', '10 ',
                              '1e3', 'abc', '-1', math.nan, math.inf,
                              -math.inf, Decimal('NaN'), 10 ** 12,
                              '1000000000.000001', '1.1234567'):
                if (field == 'critical_threshold_db'
                        and bad_value is None):
                    continue
                payload = reading_payload()
                payload[field] = bad_value
                with self.assertRaises(
                        noise.NoiseMonitoringValidationError) as caught:
                    store.create_reading(TENANT_A, **payload)
                message = str(caught.exception)
                self.assertTrue(message.startswith(field), message)
                self.assertNotIn(SECRET_MARKER, message)
            for negative in (-1, Decimal('-0.5'), -1.5):
                payload = reading_payload()
                payload[field] = negative
                with self.assertRaises(
                        noise.NoiseMonitoringValidationError) as caught:
                    store.create_reading(TENANT_A, **payload)
                self.assertEqual(
                    str(caught.exception),
                    field + ' must be a zero-or-more bounded decimal')
        with self.assertRaises(noise.NoiseMonitoringValidationError) as caught:
            store.create_reading(
                TENANT_A, **reading_payload(
                    warning_threshold_db='150',
                    critical_threshold_db='100'))
        self.assertEqual(
            str(caught.exception),
            'critical_threshold_db must be greater than or equal to '
            'warning_threshold_db')
        equal_thresholds = store.create_reading(
            TENANT_A, **reading_payload(
                site_label='Synthetic Equal Thresholds',
                monitor_label='NOISE-MONITOR-04', reading_db='100',
                warning_threshold_db='100',
                critical_threshold_db='100'))
        self.assertEqual(equal_thresholds['alert_level'], 'critical')

        for bad_actor in ('', '   ', 'bad\x00actor', 123, ['ops'],
                          'a' * 255, '\ud800'):
            with self.assertRaises(
                    noise.NoiseMonitoringValidationError) as caught:
                store.create_reading(
                    TENANT_A, **reading_payload(
                        monitor_label='NOISE-MONITOR-BAD-ACTOR',
                        actor=bad_actor))
            self.assertEqual(str(caught.exception), 'actor is invalid')
        redacted = store.create_reading(
            TENANT_A, **reading_payload(
                monitor_label='NOISE-MONITOR-REDACTED',
                actor='token=' + SECRET_MARKER))
        self.assertEqual(redacted['created_by'], noise.REDACTED)
        self.assertEqual(
            store.list_history(TENANT_A, limit=500)[-1]['actor'],
            noise.REDACTED)
        self.assertEqual(
            store.list_history(TENANT_A, limit=500)[-2]['actor'],
            noise.REDACTED)

        for bad_id in ('', 'noi_', 'noi_123', 'NOI_' + 'a' * 24,
                       'pmt_' + 'a' * 24, 'noi_' + 'G' * 24,
                       'noi_' + 'a' * 25, 123, [], '\ud800'):
            with self.assertRaises(
                    noise.NoiseMonitoringValidationError) as caught:
                store.create_reading(
                    TENANT_A, **reading_payload(
                        monitor_label='NOISE-MONITOR-BAD-ID'),
                    reading_id=bad_id)
            self.assertEqual(str(caught.exception), 'reading_id is invalid')

        for extra in (
                {'price': 10}, {'cost': 10}, {'currency': 'AUD'},
                {'customer': SECRET_MARKER}, {'contact': 'Synthetic'},
                {'email': PII_MARKER}, {'phone': '+61 400 123 456'},
                {'address': 'Synthetic Address'}, {'authority': SECRET_MARKER},
                {'sensor_id': 'LIVE-MONITOR-1'}, {'utility': 'Synthetic Utility'},
                {'bill_number': 'SYNTH-BILL'}, {'token': SECRET_MARKER},
                {'notes': 'Synthetic note'}):
            with self.assertRaises(
                    noise.NoiseMonitoringValidationError) as caught:
                store.create_reading(
                    TENANT_A, **reading_payload(
                        monitor_label='NOISE-MONITOR-EXTRA', **extra))
            self.assertEqual(
                str(caught.exception),
                'Unsupported fields are not accepted')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            self.assertNotIn(PII_MARKER, str(caught.exception))

        entries_before = store.list_readings(TENANT_A, limit=500)['items']
        history_before = store.list_history(TENANT_A, limit=500)
        explicit = store.create_reading(
            TENANT_A, **reading_payload(
                monitor_label='NOISE-MONITOR-EXPLICIT'), reading_id=NOI_A)
        self.assertEqual(explicit['reading_id'], NOI_A)
        with self.assertRaises(noise.NoiseMonitoringConflictError) as caught:
            store.create_reading(
                TENANT_A, **reading_payload(
                    monitor_label='NOISE-MONITOR-DUPLICATE'),
                reading_id=NOI_A)
        self.assertEqual(
            str(caught.exception), 'Noise monitoring reading already exists')
        tenant_b = store.create_reading(
            TENANT_B, **reading_payload(
                monitor_label='NOISE-MONITOR-EXPLICIT'), reading_id=NOI_A)
        self.assertEqual(tenant_b['tenant_id'], TENANT_B)
        self.assertEqual(tenant_b['reading_id'], NOI_A)
        self.assertEqual(store.list_readings(TENANT_B)['items'], [tenant_b])
        self.assertEqual(store.get_reading(TENANT_A, NOI_A), explicit)
        multiple = store.create_reading(
            TENANT_A, **reading_payload(
                monitor_label='NOISE-MONITOR-EXPLICIT',
                reading_db='121'))
        self.assertNotEqual(multiple['reading_id'], explicit['reading_id'])
        self.assertEqual(multiple['period'], explicit['period'])
        self.assertNotIn(SECRET_MARKER, json.dumps(
            entries_before + history_before, sort_keys=True))
        self.assertNotIn(PII_MARKER, json.dumps(
            entries_before + history_before, sort_keys=True))


class AlertThresholdTests(unittest.TestCase):
    def test_threshold_alert_boundaries_precedence_and_events(self):
        store = noise.PilotNoiseMonitoringRegistry(
            ':memory:', now=FakeClock(BASE), id_generator=DeterministicIds())
        self.addCleanup(store.close)

        def add(monitor, reading, warning, critical='MISSING', **overrides):
            kwargs = reading_payload(
                site_label='Synthetic Alert Site',
                monitor_label=monitor, reading_db=reading,
                warning_threshold_db=warning)
            if critical != 'MISSING':
                kwargs['critical_threshold_db'] = critical
            kwargs.update(overrides)
            return store.create_reading(TENANT_A, **kwargs)

        warning = add('NOISE-MONITOR-W1', '100', '100', '150')
        self.assertEqual(warning['alert_level'], 'warning')
        self.assertIs(warning['is_warning'], True)
        self.assertIs(warning['is_normal'], False)
        self.assertIs(warning['is_critical'], False)
        self.assertIs(warning['threshold_exceeded'], True)
        self.assertIs(warning['warning_exceeded'], True)
        self.assertIs(warning['critical_exceeded'], False)
        self.assertEqual(warning['reading_db'], '100')
        hist = store.list_history(TENANT_A, warning['reading_id'], limit=500)
        self.assertEqual([row['action'] for row in hist],
                         ['created', 'alert_raised'])
        self.assertEqual(hist[1]['detail']['alert_level'], 'warning')

        below_critical = add('NOISE-MONITOR-W2', '149.999999', '100', '150')
        self.assertEqual(below_critical['alert_level'], 'warning')
        self.assertIs(below_critical['critical_exceeded'], False)
        self.assertEqual(below_critical['reading_db'], '149.999999')
        boundary_critical = add('NOISE-MONITOR-C1', '150', '100', '150')
        self.assertEqual(boundary_critical['alert_level'], 'critical')
        self.assertIs(boundary_critical['is_critical'], True)
        self.assertIs(boundary_critical['is_warning'], False)
        self.assertIs(boundary_critical['warning_exceeded'], True)
        self.assertIs(boundary_critical['critical_exceeded'], True)
        self.assertIs(boundary_critical['threshold_exceeded'], True)
        above_critical = add('NOISE-MONITOR-C2', '150.000001', '100', '150')
        self.assertEqual(above_critical['alert_level'], 'critical')
        self.assertIs(above_critical['is_critical'], True)
        normal = add('NOISE-MONITOR-N1', '99.999999', '100', '150')
        self.assertEqual(normal['alert_level'], 'normal')
        self.assertIs(normal['is_normal'], True)
        self.assertIs(normal['threshold_exceeded'], False)
        self.assertIs(normal['warning_exceeded'], False)
        self.assertIs(normal['critical_exceeded'], False)
        self.assertEqual(
            store.list_history(TENANT_A, normal['reading_id']),
            [store.list_history(TENANT_A, normal['reading_id'])[0]])
        normal_history = store.list_history(
            TENANT_A, normal['reading_id'])
        self.assertEqual([row['action'] for row in normal_history],
                         ['created'])
        no_critical_warning = add(
            'NOISE-MONITOR-NC1', '100', '100', None)
        self.assertEqual(no_critical_warning['alert_level'], 'warning')
        self.assertIsNone(no_critical_warning['critical_threshold_db'])
        self.assertIs(no_critical_warning['critical_exceeded'], False)
        self.assertIs(no_critical_warning['warning_exceeded'], True)
        no_critical_normal = add(
            'NOISE-MONITOR-NC2', '99', '100', None)
        self.assertEqual(no_critical_normal['alert_level'], 'normal')
        no_critical_high = add(
            'NOISE-MONITOR-NC3', '200', '100', None)
        self.assertEqual(no_critical_high['alert_level'], 'warning')
        self.assertIs(no_critical_high['is_critical'], False)
        equal_thresholds = add('NOISE-MONITOR-EQ', '100', '100', '100')
        self.assertEqual(equal_thresholds['alert_level'], 'critical')
        self.assertIs(equal_thresholds['warning_exceeded'], True)
        self.assertIs(equal_thresholds['critical_exceeded'], True)
        zero_warning = add('NOISE-MONITOR-Z1', '0', '0', None)
        self.assertEqual(zero_warning['alert_level'], 'warning')
        zero_both = add('NOISE-MONITOR-Z2', '0', '0', '0')
        self.assertEqual(zero_both['alert_level'], 'critical')
        canonical = add(
            'NOISE-MONITOR-CANON', '100.500000', '100.000', '100.5000')
        self.assertEqual(canonical['reading_db'], '100.5')
        self.assertEqual(canonical['warning_threshold_db'], '100')
        self.assertEqual(canonical['critical_threshold_db'], '100.5')
        self.assertEqual(canonical['alert_level'], 'critical')
        for item in (warning, boundary_critical, normal):
            flags = [item['is_normal'], item['is_warning'],
                     item['is_critical']]
            self.assertEqual(sum(1 for flag in flags if flag), 1)


class ListingRollupHistoryTests(unittest.TestCase):
    def test_list_alerts_rollups_pagination_isolation_and_history(self):
        clock = FakeClock(BASE)
        store = noise.PilotNoiseMonitoringRegistry(
            ':memory:', now=clock, id_generator=DeterministicIds())
        self.addCleanup(store.close)
        specs = (
            ('Synthetic Site A', 'MONITOR-01', '2026-11', '50', '100', '150'),
            ('Synthetic Site A', 'MONITOR-01', '2026-12', '120', '100', '150'),
            ('Synthetic Site A', 'MONITOR-02', '2026-12', '160', '100', '150'),
            ('Synthetic Site B', 'MONITOR-01', '2026-11', '10.25', '20', None),
            ('Synthetic Site B', 'MONITOR-01', '2026-12', '25.5', '20', '30'),
        )
        ids = []
        for index, (site, monitor, period, reading, warning, critical) in enumerate(specs):
            clock.value = BASE + index * SECOND
            item = store.create_reading(
                TENANT_A, **reading_payload(
                    site_label=site, monitor_label=monitor, period=period,
                    reading_db=reading,
                    warning_threshold_db=warning,
                    critical_threshold_db=critical))
            ids.append(item['reading_id'])
        clock.value = BASE + 5 * SECOND
        tenant_b = store.create_reading(
            TENANT_B, **reading_payload(
                site_label='Synthetic Site A', monitor_label='MONITOR-01',
                period='2026-12', reading_db='200',
                warning_threshold_db='100',
                critical_threshold_db='150'), reading_id=NOI_A)
        clock.value = BASE + 6 * SECOND

        listed = store.list_readings(TENANT_A, limit=500)
        self.assertEqual(listed['count'], 5)
        self.assertEqual(
            [item['reading_id'] for item in listed['items']],
            [ids[4], ids[3], ids[2], ids[1], ids[0]])
        self.assertEqual(
            [item['created_at'] for item in listed['items']],
            [iso(BASE + index * SECOND) for index in (4, 3, 2, 1, 0)])
        by_id = {item['reading_id']: item for item in listed['items']}
        self.assertEqual(by_id[ids[0]]['alert_level'], 'normal')
        self.assertEqual(by_id[ids[1]]['alert_level'], 'warning')
        self.assertEqual(by_id[ids[2]]['alert_level'], 'critical')
        self.assertEqual(by_id[ids[3]]['alert_level'], 'normal')
        self.assertEqual(by_id[ids[4]]['alert_level'], 'warning')

        self.assertEqual(store.list_readings(TENANT_B)['items'], [tenant_b])
        self.assertEqual(store.get_reading(TENANT_A, ids[0]), by_id[ids[0]])
        self.assertIsNone(store.get_reading(TENANT_A, NOI_A))
        self.assertEqual(store.get_reading(TENANT_B, NOI_A), tenant_b)
        self.assertIsNone(store.get_reading(TENANT_C, ids[0]))
        self.assertEqual(store.list_readings(TENANT_C)['items'], [])

        def listed_ids(**kwargs):
            page = store.list_readings(TENANT_A, limit=500, **kwargs)
            return [item['reading_id'] for item in page['items']]

        self.assertEqual(listed_ids(alert_level='normal'), [ids[3], ids[0]])
        self.assertEqual(listed_ids(alert_level='warning'), [ids[4], ids[1]])
        self.assertEqual(listed_ids(alert_level='critical'), [ids[2]])
        self.assertEqual(listed_ids(site_label='  SYNTHETIC   SITE A  '),
                         [ids[2], ids[1], ids[0]])
        self.assertEqual(listed_ids(monitor_label='monitor-01'),
                         [ids[4], ids[3], ids[1], ids[0]])
        self.assertEqual(listed_ids(period='2026-12'),
                         [ids[4], ids[2], ids[1]])
        self.assertEqual(listed_ids(site_label='Synthetic Site A',
                                    period='2026-12'), [ids[2], ids[1]])
        self.assertEqual(listed_ids(site_label='Synthetic Site A',
                                    monitor_label='MONITOR-01', period='2026-12',
                                    alert_level='warning'), [ids[1]])

        full = [ids[4], ids[3], ids[2], ids[1], ids[0]]
        for offset in range(len(full) + 2):
            page = store.list_readings(TENANT_A, limit=1, offset=offset)
            self.assertEqual(page['count'], len(page['items']))
            self.assertEqual([item['reading_id'] for item in page['items']],
                             full[offset:offset + 1])
        self.assertEqual(
            [item['reading_id'] for item in store.list_readings(
                TENANT_A, limit=2, offset=1)['items']],
            [ids[3], ids[2]])
        self.assertEqual(store.list_readings(
            TENANT_A, limit=500, offset=100000), {'items': [], 'count': 0})

        alerts = store.list_alerts(TENANT_A, limit=500)
        self.assertEqual(alerts['count'], 3)
        self.assertEqual([item['reading_id'] for item in alerts['items']],
                         [ids[4], ids[2], ids[1]])
        self.assertEqual(
            [item['reading_id'] for item in store.list_alerts(
                TENANT_A, alert_level='warning')['items']],
            [ids[4], ids[1]])
        self.assertEqual(
            [item['reading_id'] for item in store.list_alerts(
                TENANT_A, alert_level='critical')['items']],
            [ids[2]])
        self.assertEqual(
            [item['reading_id'] for item in store.list_alerts(
                TENANT_A, site_label='Synthetic Site A')['items']],
            [ids[2], ids[1]])
        self.assertEqual(
            [item['reading_id'] for item in store.list_alerts(
                TENANT_A, period='2026-12')['items']],
            [ids[4], ids[2], ids[1]])
        self.assertEqual(len(store.list_alerts(TENANT_B)['items']), 1)
        self.assertEqual(store.list_alerts(TENANT_B)['items'][0]['reading_id'],
                         NOI_A)
        self.assertEqual(store.list_alerts(TENANT_C)['items'], [])
        for offset in range(5):
            page = store.list_alerts(TENANT_A, limit=1, offset=offset)
            self.assertEqual(page['items'],
                             alerts['items'][offset:offset + 1])

        for bad_limit in (0, -1, 501, True, '2', 1.0, None):
            with self.assertRaises(
                    noise.NoiseMonitoringValidationError) as caught:
                store.list_readings(TENANT_A, limit=bad_limit)
            self.assertEqual(
                str(caught.exception),
                'limit must be an integer from 1 to 500')
            with self.assertRaises(
                    noise.NoiseMonitoringValidationError) as caught:
                store.list_alerts(TENANT_A, limit=bad_limit)
            self.assertEqual(
                str(caught.exception),
                'limit must be an integer from 1 to 500')
        for bad_offset in (-1, 100001, True, '0', 1.0):
            with self.assertRaises(
                    noise.NoiseMonitoringValidationError) as caught:
                store.list_readings(TENANT_A, offset=bad_offset)
            self.assertEqual(
                str(caught.exception),
                'offset must be an integer from 0 to 100000')
            with self.assertRaises(
                    noise.NoiseMonitoringValidationError) as caught:
                store.list_alerts(TENANT_A, offset=bad_offset)
            self.assertEqual(
                str(caught.exception),
                'offset must be an integer from 0 to 100000')
        with self.assertRaises(noise.NoiseMonitoringValidationError) as caught:
            store.list_readings(TENANT_A, alert_level='urgent')
        self.assertEqual(
            str(caught.exception),
            'alert_level must be one of: normal, warning, critical')
        for bad_alert in ('normal', 'urgent', None):
            if bad_alert is None:
                continue
            with self.assertRaises(
                    noise.NoiseMonitoringValidationError) as caught:
                store.list_alerts(TENANT_A, alert_level=bad_alert)
            self.assertEqual(
                str(caught.exception),
                'alert_level must be one of: warning, critical')
        with self.assertRaises(noise.NoiseMonitoringSecretError) as caught:
            store.list_readings(TENANT_A, site_label='token=' + SECRET_MARKER)
        self.assertEqual(
            str(caught.exception),
            'site_label must not contain secret-like values')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        with self.assertRaises(noise.NoiseMonitoringPIIError) as caught:
            store.list_readings(TENANT_A, monitor_label=PII_MARKER)
        self.assertEqual(
            str(caught.exception),
            'monitor_label must not contain personal data')
        self.assertNotIn(PII_MARKER, str(caught.exception))
        with self.assertRaises(noise.NoiseMonitoringValidationError) as caught:
            store.list_readings(TENANT_A, period='bad period')
        self.assertEqual(str(caught.exception), 'period is invalid')
        with self.assertRaises(noise.NoiseMonitoringSecretError) as caught:
            store.list_readings(TENANT_A, period='sk-' + 'a' * 12)
        self.assertEqual(
            str(caught.exception),
            'period must not contain secret-like values')

        period_rollup = store.period_rollup(TENANT_A)
        self.assertEqual(period_rollup, {
            'tenant_id': TENANT_A,
            'group_by': 'period',
            'groups': [
                {
                    'group_key': '2026-11',
                    'label': '2026-11',
                    'reading_count': 2,
                    'total_db': '60.25',
                    'normal_count': 2,
                    'warning_count': 0,
                    'critical_count': 0,
                    'alert_count': 0,
                },
                {
                    'group_key': '2026-12',
                    'label': '2026-12',
                    'reading_count': 3,
                    'total_db': '305.5',
                    'normal_count': 0,
                    'warning_count': 2,
                    'critical_count': 1,
                    'alert_count': 3,
                },
            ],
            'group_count': 2,
            'total_readings': 5,
            'total_db': '365.75',
            'normal_count': 2,
            'warning_count': 2,
            'critical_count': 1,
            'alert_count': 3,
        })
        site_rollup = store.site_rollup(TENANT_A)
        self.assertEqual(
            [group['group_key'] for group in site_rollup['groups']],
            ['synthetic site a', 'synthetic site b'])
        self.assertEqual(site_rollup['groups'][0], {
            'group_key': 'synthetic site a',
            'label': 'Synthetic Site A',
            'reading_count': 3,
            'total_db': '330',
            'normal_count': 1,
            'warning_count': 1,
            'critical_count': 1,
            'alert_count': 2,
        })
        self.assertEqual(site_rollup['groups'][1], {
            'group_key': 'synthetic site b',
            'label': 'Synthetic Site B',
            'reading_count': 2,
            'total_db': '35.75',
            'normal_count': 1,
            'warning_count': 1,
            'critical_count': 0,
            'alert_count': 1,
        })
        self.assertEqual(site_rollup['total_readings'], 5)
        self.assertEqual(site_rollup['total_db'], '365.75')
        monitor_rollup = store.monitor_rollup(TENANT_A)
        self.assertEqual(
            [group['group_key'] for group in monitor_rollup['groups']],
            ['monitor-01', 'monitor-02'])
        self.assertEqual(monitor_rollup['groups'][0], {
            'group_key': 'monitor-01',
            'label': 'MONITOR-01',
            'reading_count': 4,
            'total_db': '205.75',
            'normal_count': 2,
            'warning_count': 2,
            'critical_count': 0,
            'alert_count': 2,
        })
        self.assertEqual(monitor_rollup['groups'][1], {
            'group_key': 'monitor-02',
            'label': 'MONITOR-02',
            'reading_count': 1,
            'total_db': '160',
            'normal_count': 0,
            'warning_count': 0,
            'critical_count': 1,
            'alert_count': 1,
        })
        self.assertEqual(store.rollup_readings(
            TENANT_A, group_by='period'), period_rollup)
        self.assertEqual(store.rollup_readings(
            TENANT_A, group_by='site'), site_rollup)
        self.assertEqual(store.rollup_readings(
            TENANT_A, group_by='monitor'), monitor_rollup)

        filtered_rollup = store.rollup_readings(
            TENANT_A, group_by='period', site_label='Synthetic Site A',
            period='2026-12')
        self.assertEqual(filtered_rollup['group_count'], 1)
        self.assertEqual(filtered_rollup['total_readings'], 2)
        self.assertEqual(filtered_rollup['total_db'], '280')
        self.assertEqual(filtered_rollup['warning_count'], 1)
        self.assertEqual(filtered_rollup['critical_count'], 1)
        self.assertEqual(filtered_rollup['alert_count'], 2)
        critical_rollup = store.rollup_readings(
            TENANT_A, group_by='site', alert_level='critical')
        self.assertEqual(critical_rollup['total_readings'], 1)
        self.assertEqual(critical_rollup['total_db'], '160')
        self.assertEqual(critical_rollup['groups'][0]['label'],
                         'Synthetic Site A')
        monitor_filtered = store.monitor_rollup(
            TENANT_A, monitor_label='MONITOR-01', period='2026-12')
        self.assertEqual(monitor_filtered['total_readings'], 2)
        self.assertEqual(monitor_filtered['total_db'], '145.5')
        self.assertEqual(monitor_filtered['groups'], [{
            'group_key': 'monitor-01',
            'label': 'MONITOR-01',
            'reading_count': 2,
            'total_db': '145.5',
            'normal_count': 0,
            'warning_count': 2,
            'critical_count': 0,
            'alert_count': 2,
        }])
        empty_rollup = store.period_rollup(TENANT_C)
        self.assertEqual(empty_rollup, {
            'tenant_id': TENANT_C,
            'group_by': 'period',
            'groups': [],
            'group_count': 0,
            'total_readings': 0,
            'total_db': '0',
            'normal_count': 0,
            'warning_count': 0,
            'critical_count': 0,
            'alert_count': 0,
        })
        with self.assertRaises(noise.NoiseMonitoringValidationError) as caught:
            store.rollup_readings(TENANT_A, group_by='day')
        self.assertEqual(
            str(caught.exception),
            'group_by must be one of: period, site, monitor')
        with self.assertRaises(noise.NoiseMonitoringValidationError) as caught:
            store.rollup_readings(TENANT_A, alert_level='urgent')
        self.assertEqual(
            str(caught.exception),
            'alert_level must be one of: normal, warning, critical')
        with self.assertRaises(noise.NoiseMonitoringValidationError) as caught:
            store.rollup_readings('bad tenant')
        self.assertEqual(
            str(caught.exception), 'A valid tenant_id is required')

        for bad_id in ('', 'noi_', 'noi_123', 'NOI_' + 'a' * 24,
                       'pmt_' + 'a' * 24, 'noi_' + 'G' * 24,
                       'noi_' + 'a' * 25, 123, None, []):
            with self.assertRaises(noise.NoiseMonitoringValidationError) as caught:
                store.get_reading(TENANT_A, bad_id)
            self.assertEqual(str(caught.exception), 'reading_id is invalid')

        history_a = store.list_history(TENANT_A, limit=500)
        self.assertEqual(len(history_a), 8)
        self.assertEqual([row['event_id'] for row in history_a],
                         sorted(row['event_id'] for row in history_a))
        self.assertTrue(all(row['tenant_id'] == TENANT_A
                            for row in history_a))
        self.assertEqual(
            [row['action'] for row in history_a],
            ['created', 'created', 'alert_raised', 'created',
             'alert_raised', 'created', 'created', 'alert_raised'])
        self.assertEqual(
            [row['reading_id'] for row in history_a],
            [ids[0], ids[1], ids[1], ids[2], ids[2], ids[3], ids[4], ids[4]])
        self.assertEqual(
            [row['action'] for row in store.list_history(
                TENANT_A, ids[2])],
            ['created', 'alert_raised'])
        self.assertEqual(
            [row['reading_id'] for row in store.list_history(
                TENANT_A, action='created', limit=500)],
            ids)
        self.assertEqual(
            [row['reading_id'] for row in store.list_history(
                TENANT_A, action='alert_raised', limit=500)],
            [ids[1], ids[2], ids[4]])
        for offset in range(len(history_a) + 2):
            page = store.list_history(TENANT_A, limit=2, offset=offset)
            self.assertEqual(page, history_a[offset:offset + 2])
        self.assertEqual(store.list_history(
            TENANT_A, limit=500, offset=100000), [])
        self.assertEqual(store.list_audit(TENANT_A, limit=500), history_a)
        self.assertEqual(store.list_events(TENANT_A, limit=500), history_a)
        self.assertEqual(store.noise_history(TENANT_A, limit=500), history_a)
        history_b = store.list_history(TENANT_B, limit=500)
        self.assertEqual(len(history_b), 2)
        self.assertTrue(all(row['tenant_id'] == TENANT_B
                            for row in history_b))
        self.assertEqual([row['action'] for row in history_b],
                         ['created', 'alert_raised'])
        self.assertEqual(store.list_history(TENANT_C), [])
        with self.assertRaises(noise.NoiseMonitoringValidationError) as caught:
            store.list_history(TENANT_A, action='deleted')
        self.assertEqual(
            str(caught.exception),
            'action must be one of: created, alert_raised')
        with self.assertRaises(noise.NoiseMonitoringValidationError) as caught:
            store.list_history(TENANT_A, 'bad')
        self.assertEqual(str(caught.exception), 'reading_id is invalid')
        for bad_limit in (0, 501, True, '2'):
            with self.assertRaises(
                    noise.NoiseMonitoringValidationError) as caught:
                store.list_history(TENANT_A, limit=bad_limit)
            self.assertEqual(
                str(caught.exception),
                'limit must be an integer from 1 to 500')
        for bad_offset in (-1, 100001, True, '0'):
            with self.assertRaises(
                    noise.NoiseMonitoringValidationError) as caught:
                store.list_history(TENANT_A, offset=bad_offset)
            self.assertEqual(
                str(caught.exception),
                'offset must be an integer from 0 to 100000')
        self.assertEqual(store.list_history(TENANT_A, limit=500), history_a)
        self.assertEqual(len(store.list_readings(TENANT_A, limit=500)['items']),
                         5)
        self.assertNotIn(SECRET_MARKER, json.dumps(
            history_a + history_b, sort_keys=True))
        self.assertNotIn(PII_MARKER, json.dumps(
            history_a + history_b + [tenant_b], sort_keys=True))


class PersistenceConcurrencyHygieneTests(unittest.TestCase):
    def test_persistence_reopen_schema_raw_bytes_no_delete_triggers_closed(self):
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            path = root / 'private-noise' / 'pilot.sqlite3'
            clock = FakeClock(BASE)
            store = noise.PilotNoiseMonitoringRegistry(
                path, now=clock, id_generator=DeterministicIds())
            self.addCleanup(store.close)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
            first = store.create_reading(
                TENANT_A, **reading_payload(
                    site_label='Synthetic Persisted One',
                    actor='token=' + SECRET_MARKER))
            self.assertEqual(first['created_by'], noise.REDACTED)
            second = store.create_reading(
                TENANT_A, **reading_payload(
                    site_label='Synthetic Persisted Two',
                    monitor_label='NOISE-MONITOR-02', period='2026-W51',
                    reading_db='175', warning_threshold_db='100',
                    critical_threshold_db='150', actor='ops'))
            self.assertEqual(second['alert_level'], 'critical')
            history_before = store.list_history(TENANT_A, limit=500)
            self.assertEqual(len(history_before), 4)
            self.assertEqual(
                [row['action'] for row in history_before],
                ['created', 'alert_raised', 'created', 'alert_raised'])
            self.assertEqual(
                [row['actor'] for row in history_before],
                [noise.REDACTED, noise.REDACTED, 'ops', 'ops'])
            self.assertNotIn(SECRET_MARKER, json.dumps(
                history_before, sort_keys=True))

            with self.assertRaises(noise.NoiseMonitoringSecretError) as caught:
                store.create_reading(
                    TENANT_A, **reading_payload(
                        monitor_label='NOISE-MONITOR-SECRET',
                        site_label='token=' + SECRET_MARKER))
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            with self.assertRaises(noise.NoiseMonitoringPIIError) as caught:
                store.create_reading(
                    TENANT_A, **reading_payload(
                        monitor_label='NOISE-MONITOR-PII',
                        site_label=PII_MARKER))
            self.assertNotIn(PII_MARKER, str(caught.exception))
            with self.assertRaises(noise.NoiseMonitoringValidationError) as caught:
                store.create_reading(
                    TENANT_A, **reading_payload(
                        monitor_label='NOISE-MONITOR-EXTRA',
                        token=SECRET_MARKER))
            self.assertEqual(
                str(caught.exception),
                'Unsupported fields are not accepted')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            self.assertEqual(store.list_history(TENANT_A, limit=500),
                             history_before)

            columns = set()
            for table in (noise.NOISE_READINGS_TABLE,
                          noise.NOISE_EVENTS_TABLE):
                columns.update(
                    row[1] for row in store._db.execute(
                        f'PRAGMA table_info({table})'))
            for forbidden in (
                    'price', 'cost', 'currency', 'customer', 'contact',
                    'email', 'phone', 'address', 'person', 'name',
                    'secret', 'credential', 'password', 'token', 'cookie',
                    'authorization', 'api_key', 'notes', 'authority', 'feed',
                    'sensor_id', 'device_id', 'utility', 'bill', 'invoice',
                    'payment'):
                self.assertFalse(any(forbidden in column.lower()
                                     for column in columns), columns)
            self.assertEqual(columns, {
                'tenant_id', 'reading_id', 'site_label', 'site_key',
                'monitor_label', 'monitor_key', 'period_label', 'period_key',
                'reading_db', 'warning_threshold_db',
                'critical_threshold_db', 'alert_level', 'created_at',
                'created_by', 'event_id', 'action', 'actor', 'at', 'detail',
            })
            self.assertEqual(len(columns), 19)
            self.assertNotIn(SECRET_MARKER.encode('utf-8'),
                             path.read_bytes())
            self.assertNotIn(PII_MARKER.encode('utf-8'), path.read_bytes())

            store.close()
            store.close()
            reopened = noise.PilotNoiseMonitoringRegistry(
                path, now=lambda: BASE + 20 * SECOND)
            self.addCleanup(reopened.close)
            self.assertEqual(reopened.get_reading(
                TENANT_A, first['reading_id']), first)
            self.assertEqual(reopened.get_reading(
                TENANT_A, second['reading_id']), second)
            self.assertEqual(reopened.list_history(TENANT_A, limit=500),
                             history_before)
            self.assertEqual(reopened.list_readings(TENANT_A, limit=500),
                             {'items': [first, second], 'count': 2})
            self.assertEqual(reopened.period_rollup(TENANT_A), {
                'tenant_id': TENANT_A,
                'group_by': 'period',
                'groups': [
                    {
                        'group_key': '2026-12',
                        'label': '2026-12',
                        'reading_count': 1,
                        'total_db': '120.5',
                        'normal_count': 0,
                        'warning_count': 1,
                        'critical_count': 0,
                        'alert_count': 1,
                    },
                    {
                        'group_key': '2026-w51',
                        'label': '2026-W51',
                        'reading_count': 1,
                        'total_db': '175',
                        'normal_count': 0,
                        'warning_count': 0,
                        'critical_count': 1,
                        'alert_count': 1,
                    },
                ],
                'group_count': 2,
                'total_readings': 2,
                'total_db': '295.5',
                'normal_count': 0,
                'warning_count': 1,
                'critical_count': 1,
                'alert_count': 2,
            })

            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'DELETE FROM pilot_noise_monitoring_readings'
                    ' WHERE tenant_id=? AND reading_id=?',
                    (TENANT_A, first['reading_id']))
            reopened._db.rollback()
            for column, value in (
                    ('site_label', 'Tampered Site'),
                    ('reading_db', '1'),
                    ('warning_threshold_db', '1'),
                    ('critical_threshold_db', '1'),
                    ('alert_level', 'normal'),
                    ('created_at', iso(BASE + timedelta(days=1))),
                    ('created_by', 'mallory')):
                with self.assertRaises(sqlite3.Error):
                    reopened._db.execute(
                        'UPDATE pilot_noise_monitoring_readings SET '
                        f'{column}=? WHERE tenant_id=? AND reading_id=?',
                        (value, TENANT_A, first['reading_id']))
                reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'UPDATE pilot_noise_monitoring_events SET actor=?'
                    ' WHERE event_id=1', ('mallory',))
            reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'DELETE FROM pilot_noise_monitoring_events WHERE event_id=1')
            reopened._db.rollback()
            self.assertEqual(reopened.list_history(TENANT_A, limit=500),
                             history_before)
            self.assertEqual(reopened.get_reading(
                TENANT_A, first['reading_id']), first)
            reopened.close()
            self.assertNotIn(SECRET_MARKER.encode('utf-8'),
                             path.read_bytes())
            self.assertNotIn(PII_MARKER.encode('utf-8'), path.read_bytes())

        closed = noise.PilotNoiseMonitoringRegistry(
            ':memory:', now=FakeClock(BASE), id_generator=DeterministicIds())
        entry = closed.create_reading(TENANT_A, **reading_payload())
        closed.close()
        closed.close()
        calls = (
            lambda: closed.create_reading(TENANT_A, **reading_payload()),
            lambda: closed.get_reading(TENANT_A, entry['reading_id']),
            lambda: closed.list_readings(TENANT_A),
            lambda: closed.list_alerts(TENANT_A),
            lambda: closed.rollup_readings(TENANT_A),
            lambda: closed.period_rollup(TENANT_A),
            lambda: closed.site_rollup(TENANT_A),
            lambda: closed.monitor_rollup(TENANT_A),
            lambda: closed.list_history(TENANT_A),
            lambda: closed.list_audit(TENANT_A),
        )
        for call in calls:
            with self.assertRaises(noise.NoiseMonitoringStorageError) as caught:
                call()
            self.assertEqual(
                str(caught.exception),
                'Noise monitoring registry storage unavailable')

    def test_concurrent_limit_duplicate_ids_retry_and_generator(self):
        limited = noise.PilotNoiseMonitoringRegistry(
            ':memory:', now=FakeClock(BASE), max_readings_per_tenant=5)
        self.addCleanup(limited.close)

        def attempt_unique(index):
            try:
                return limited.create_reading(
                    TENANT_A, **reading_payload(
                        monitor_label=f'NOISE-MONITOR-LIMIT-{index}',
                        reading_db=10,
                        warning_threshold_db=100,
                        critical_threshold_db=150))
            except noise.NoiseMonitoringLimitError as exc:
                return exc

        with ThreadPoolExecutor(max_workers=12) as pool:
            results = list(pool.map(attempt_unique, range(12)))
        succeeded = [item for item in results if isinstance(item, dict)]
        limited_errors = [item for item in results
                          if isinstance(item, noise.NoiseMonitoringLimitError)]
        self.assertEqual(len(succeeded), 5)
        self.assertEqual(len(limited_errors), 7)
        self.assertTrue(all(
            str(item) == 'Noise monitoring reading limit reached for this tenant'
            for item in limited_errors))
        self.assertEqual(len(limited.list_readings(
            TENANT_A, limit=500)['items']), 5)
        self.assertEqual(len(limited.list_history(
            TENANT_A, action='created', limit=500)), 5)
        other = limited.create_reading(TENANT_B, **reading_payload())
        self.assertEqual(other['tenant_id'], TENANT_B)
        self.assertEqual(len(limited.list_readings(
            TENANT_A, limit=500)['items']), 5)

        dup_store = noise.PilotNoiseMonitoringRegistry(
            ':memory:', now=FakeClock(BASE), max_readings_per_tenant=50)
        self.addCleanup(dup_store.close)

        def attempt_duplicate_id(index):
            try:
                return dup_store.create_reading(
                    TENANT_A, **reading_payload(
                        monitor_label=f'NOISE-MONITOR-DUP-{index}',
                        reading_db=10,
                        warning_threshold_db=100,
                        critical_threshold_db=150),
                    reading_id=NOI_A)
            except noise.NoiseMonitoringConflictError as exc:
                return exc

        with ThreadPoolExecutor(max_workers=8) as pool:
            dup_results = list(pool.map(attempt_duplicate_id, range(8)))
        dup_winners = [item for item in dup_results
                       if isinstance(item, dict)]
        dup_conflicts = [item for item in dup_results
                         if isinstance(item, noise.NoiseMonitoringConflictError)]
        self.assertEqual(len(dup_winners), 1)
        self.assertEqual(len(dup_conflicts), 7)
        self.assertEqual(len(dup_store.list_readings(
            TENANT_A, limit=500)['items']), 1)
        self.assertEqual(len(dup_store.list_history(TENANT_A)), 1)

        colliding_values = iter([
            'noi_' + '0' * 23 + '1',
            'noi_' + '0' * 23 + '1',
            'noi_' + '0' * 23 + '2',
        ])

        def colliding_generator(prefix):
            self.assertEqual(prefix, 'noi_')
            return next(colliding_values)

        retry = noise.PilotNoiseMonitoringRegistry(
            ':memory:', now=FakeClock(BASE),
            id_generator=colliding_generator)
        self.addCleanup(retry.close)
        retry_first = retry.create_reading(
            TENANT_A, **reading_payload(monitor_label='NOISE-MONITOR-RETRY-1'))
        retry_second = retry.create_reading(
            TENANT_A, **reading_payload(monitor_label='NOISE-MONITOR-RETRY-2'))
        self.assertEqual(retry_first['reading_id'], 'noi_' + '0' * 23 + '1')
        self.assertEqual(retry_second['reading_id'], 'noi_' + '0' * 23 + '2')
        self.assertEqual(len(retry.list_history(TENANT_A)), 4)

        constant_id = 'noi_' + 'a' * 24
        exhausted = noise.PilotNoiseMonitoringRegistry(
            ':memory:', now=FakeClock(BASE),
            id_generator=lambda prefix: constant_id)
        self.addCleanup(exhausted.close)
        exhausted.create_reading(
            TENANT_A, **reading_payload(monitor_label='NOISE-MONITOR-EXHAUST-1'))
        with self.assertRaises(noise.NoiseMonitoringStorageError) as caught:
            exhausted.create_reading(
                TENANT_A, **reading_payload(
                    monitor_label='NOISE-MONITOR-EXHAUST-2'))
        self.assertEqual(
            str(caught.exception),
            'Could not allocate noise monitoring reading id')
        self.assertEqual(len(exhausted.list_readings(
            TENANT_A, limit=500)['items']), 1)
        self.assertEqual(len(exhausted.list_history(TENANT_A)), 2)

    def test_clock_formats_explicit_at_import_schema_and_honesty_hygiene(self):
        plus8 = timezone(timedelta(hours=8))
        aware = noise.PilotNoiseMonitoringRegistry(
            ':memory:', now=lambda: BASE.astimezone(plus8))
        self.addCleanup(aware.close)
        aware_reading = aware.create_reading(TENANT_A, **reading_payload())
        self.assertEqual(aware_reading['created_at'], iso(BASE))
        self.assertEqual(aware.list_history(TENANT_A)[0]['at'], iso(BASE))
        self.assertEqual(len(aware.list_history(TENANT_A)), 2)
        epoch = noise.PilotNoiseMonitoringRegistry(
            ':memory:', now=lambda: BASE.timestamp())
        self.addCleanup(epoch.close)
        self.assertEqual(epoch.create_reading(
            TENANT_A, **reading_payload())['created_at'], iso(BASE))
        iso_clock = noise.PilotNoiseMonitoringRegistry(
            ':memory:', now=lambda: '2026-12-22T08:00:00+08:00')
        self.addCleanup(iso_clock.close)
        self.assertEqual(iso_clock.create_reading(
            TENANT_A, **reading_payload())['created_at'], iso(BASE))

        bad_clock_values = (
            math.nan, math.inf, -math.inf, True, False, '1000', None, [],
            datetime(2026, 12, 22),
        )
        for bad_clock_value in bad_clock_values:
            bad_store = noise.PilotNoiseMonitoringRegistry(
                ':memory:', now=FakeClock(bad_clock_value))
            self.addCleanup(bad_store.close)
            with self.assertRaises(noise.NoiseMonitoringValidationError) as caught:
                bad_store.create_reading(TENANT_A, **reading_payload())
            self.assertEqual(
                str(caught.exception),
                'Noise monitoring registry clock is invalid')
            self.assertEqual(bad_store.list_readings(TENANT_A)['items'], [])
            self.assertEqual(bad_store.list_history(TENANT_A), [])
            self.assertEqual(bad_store.period_rollup(TENANT_A)['groups'], [])

        def raising_clock():
            raise RuntimeError('clock failed ' + SECRET_MARKER)

        raising = noise.PilotNoiseMonitoringRegistry(
            ':memory:', now=raising_clock)
        self.addCleanup(raising.close)
        with self.assertRaises(noise.NoiseMonitoringValidationError) as caught:
            raising.create_reading(TENANT_A, **reading_payload())
        self.assertEqual(
            str(caught.exception), 'Noise monitoring registry clock is invalid')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(raising.list_history(TENANT_A), [])

        override = noise.PilotNoiseMonitoringRegistry(
            ':memory:', now=FakeClock(BASE), id_generator=DeterministicIds())
        self.addCleanup(override.close)
        override.create_reading(
            TENANT_A, **reading_payload(monitor_label='NOISE-MONITOR-CLOCK-1'))
        override._now = FakeClock('bad clock value')
        moment = BASE + 5 * SECOND
        second = override.create_reading(
            TENANT_A, **reading_payload(monitor_label='NOISE-MONITOR-CLOCK-2'),
            at=moment.astimezone(plus8))
        self.assertEqual(second['created_at'], iso(moment))
        self.assertEqual(override.list_history(TENANT_A)[-1]['at'],
                         iso(moment))
        self.assertEqual(len(override.list_history(TENANT_A)), 4)
        history_before = override.list_history(TENANT_A, limit=500)
        for bad_at in ('bad', datetime(2026, 12, 22), True, [], SECRET_MARKER,
                       '2026-12-22T00:00:00', 'x' * 100):
            with self.assertRaises(
                    noise.NoiseMonitoringValidationError) as caught:
                override.create_reading(
                    TENANT_A, **reading_payload(
                        monitor_label='NOISE-MONITOR-BAD-TIME'), at=bad_at)
            self.assertEqual(
                str(caught.exception),
                'at must be a timezone-aware timestamp')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(override.list_history(TENANT_A, limit=500),
                         history_before)
        self.assertEqual(
            [item['monitor_label']
             for item in override.list_readings(TENANT_A, limit=500)['items']],
            ['NOISE-MONITOR-CLOCK-2', 'NOISE-MONITOR-CLOCK-1'])

        source = Path(noise.__file__).read_text(encoding='utf-8')
        tree = ast.parse(source)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported.add(alias.name.split('.')[0])
            elif isinstance(node, ast.ImportFrom):
                if node.level == 0 and node.module:
                    imported.add(node.module.split('.')[0])
                else:
                    imported.add(node.module or '')
        self.assertTrue(imported <= {
            '__future__', 'datetime', 'decimal', 'json', 'math', 'pathlib',
            're', 'secrets', 'sqlite3', 'threading', 'time', 'unicodedata',
            'tenant_auth',
        }, imported)
        self.assertTrue(imported.isdisjoint({
            'urllib', 'requests', 'http', 'socket', 'smtplib', 'subprocess',
            'ftplib', 'ssl', 'asyncio', 'aiohttp', 'httpx', 'email', 'os',
            'shutil', 'pickle', 'marshal', 'ctypes',
        }), imported)
        for forbidden_call in (
                'urlopen', 'requests.', 'smtplib', 'subprocess', 'socket.',
                'os.system', 'os.popen', 'eval(', 'exec('):
            self.assertNotIn(forbidden_call, source)

        self.assertIn('NOT YET READY FOR PILOTS', noise.__doc__)
        self.assertIn('caller-supplied', noise.__doc__.lower())
        self.assertIn('noise monitor', noise.__doc__.lower())
        self.assertIn("'caller_supplied_only': True", source)
        self.assertIn("'live_sensor_integration': False", source)
        self.assertIn("'external_calls': 0", source)
        for payload in (aware_reading, second):
            self.assertEqual(payload['record_source'],
                             'caller_supplied_synthetic')
            self.assertIs(payload['caller_supplied_only'], True)
            self.assertIs(payload['live_sensor_integration'], False)
            self.assertEqual(payload['caller_supplied_notice'],
                             noise.CALLER_SUPPLIED_NOTICE)
            self.assertEqual(payload['external_calls'], 0)
        self.assertNotIn(SECRET_MARKER, json.dumps(
            [aware_reading, second,
             override.list_history(TENANT_A, limit=500)], sort_keys=True))
        self.assertNotIn(PII_MARKER, json.dumps(
            [aware_reading, second,
             override.list_history(TENANT_A, limit=500)], sort_keys=True))


if __name__ == '__main__':
    unittest.main()
