"""A402 deterministic synthetic tests for pilot vibration monitoring registry.

Temp SQLite/in-memory fixtures and injected clocks only; no real vibration
monitors, sensors, structural measurements, authorities, customers, prices,
contacts, network, email, provider or external calls. Covers caller-supplied
tenant vibration readings (site/monitor/unit/period labels, bounded ppv),
caller-supplied warning/critical thresholds and deterministic alert flags,
alerts/list filters/pagination, history queries, deterministic period/site/
monitor rollups, strict tenant isolation, immutable/no-delete triggers,
private persistence, id collisions/limits, clock formats, secret/PII-free
non-echoing errors and caller-supplied/no-real-sensor honesty hygiene.
"""
import ast
from datetime import datetime, timezone
from decimal import Decimal
import json
import math
from pathlib import Path
import re
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline import pilot_vibration_monitoring as vib
from corridor_lifeline.pilot_vibration_monitoring import (
    ALERT_FILTER_LEVELS,
    ALERT_LEVELS,
    CALLER_SUPPLIED_NOTICE,
    DEFAULT_LIST_LIMIT,
    DEFAULT_MAX_READINGS_PER_TENANT,
    EVENT_ACTIONS,
    GROUP_BYS,
    HARD_MAX_READINGS_PER_TENANT,
    ID_ALLOCATION_ATTEMPTS,
    MAX_DECIMAL_PLACES,
    MAX_LABEL_CHARS,
    MAX_LIST_LIMIT,
    MAX_LIST_OFFSET,
    MAX_PERIOD_CHARS,
    MAX_PPV,
    MAX_UNIT_CHARS,
    PilotVibrationMonitoringRegistry,
    PilotVibrationMonitoringStore,
    READING_ID_PATTERN,
    READING_ID_PREFIX,
    REDACTED,
    VIBRATION_EVENTS_TABLE,
    VIBRATION_READINGS_TABLE,
    VibrationMonitoringConflictError,
    VibrationMonitoringError,
    VibrationMonitoringLimitError,
    VibrationMonitoringNotFoundError,
    VibrationMonitoringPIIError,
    VibrationMonitoringRegistry,
    VibrationMonitoringSecretError,
    VibrationMonitoringStorageError,
    VibrationMonitoringStore,
    VibrationMonitoringValidationError,
)

T0 = 1_800_000_000.0
UTC = timezone.utc
SECRET_MARKER = 'SYNTHETIC_A402_SECRET_MARKER_DO_NOT_ECHO'
PUBLIC_FIELDS = {
    'reading_id', 'tenant_id', 'site_label', 'monitor_label', 'unit_label',
    'period', 'reading_ppv', 'warning_threshold_ppv',
    'critical_threshold_ppv', 'alert_level', 'is_normal', 'is_warning',
    'is_critical', 'threshold_exceeded', 'warning_exceeded',
    'critical_exceeded', 'created_at', 'created_by', 'record_source',
    'caller_supplied_only', 'live_sensor_integration', 'sensor_verified',
    'regulatory_compliance_claimed', 'caller_supplied_notice',
    'external_calls',
}
EVENT_FIELDS = {
    'event_id', 'tenant_id', 'reading_id', 'action', 'actor', 'at', 'detail',
}


def _iso(epoch):
    return datetime.fromtimestamp(epoch, UTC).isoformat(timespec='microseconds')


class PilotVibrationMonitoringRegistryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.clock = [T0]
        self.ids = iter('vib_%024x' % i for i in range(1, 90))
        self.store = PilotVibrationMonitoringRegistry(
            self.root / 'pilot.sqlite3', now=lambda: self.clock[0],
            id_generator=lambda prefix: next(self.ids))

    def _create(self, tenant='ten_a', *, site='Example Vibration Site One',
                monitor='Example Monitor One', unit='mm/s',
                period='2026-12', reading='12.5', warning='10',
                critical='20', actor='admin@example.invalid', at=None,
                **extra):
        return self.store.create_reading(
            tenant, site_label=site, monitor_label=monitor, unit_label=unit,
            period=period, reading_ppv=reading, warning_threshold_ppv=warning,
            critical_threshold_ppv=critical, actor=actor, at=at, **extra)

    def test_constants_constructor_storage_aliases_context_and_closed(self):
        self.assertEqual(VIBRATION_READINGS_TABLE,
                         'pilot_vibration_monitoring_readings')
        self.assertEqual(VIBRATION_EVENTS_TABLE,
                         'pilot_vibration_monitoring_events')
        self.assertEqual(READING_ID_PREFIX, 'vib_')
        self.assertEqual(READING_ID_PATTERN, r'^vib_[0-9a-f]{24}$')
        self.assertEqual(ALERT_LEVELS, ('normal', 'warning', 'critical'))
        self.assertEqual(ALERT_FILTER_LEVELS, ('warning', 'critical'))
        self.assertEqual(EVENT_ACTIONS, ('created', 'alert_raised'))
        self.assertEqual(GROUP_BYS, ('period', 'site', 'monitor'))
        self.assertEqual(MAX_PPV, Decimal('500'))
        self.assertEqual(MAX_DECIMAL_PLACES, 6)
        self.assertEqual(DEFAULT_MAX_READINGS_PER_TENANT, 5000)
        self.assertEqual(HARD_MAX_READINGS_PER_TENANT, 10000)
        self.assertEqual(DEFAULT_LIST_LIMIT, 200)
        self.assertEqual(MAX_LIST_LIMIT, 500)
        self.assertEqual(MAX_LIST_OFFSET, 100000)
        self.assertIn('not a live vibration sensor', CALLER_SUPPLIED_NOTICE)
        self.assertIn('not authority compliance evidence', CALLER_SUPPLIED_NOTICE)
        self.assertIs(VibrationMonitoringRegistry,
                      PilotVibrationMonitoringRegistry)
        self.assertIs(PilotVibrationMonitoringStore,
                      PilotVibrationMonitoringRegistry)
        self.assertIs(VibrationMonitoringStore,
                      PilotVibrationMonitoringRegistry)
        self.assertEqual(VibrationMonitoringValidationError.status, 422)
        self.assertEqual(VibrationMonitoringSecretError.code,
                         'vibration_monitoring_secret_error')
        self.assertEqual(VibrationMonitoringPIIError.code,
                         'vibration_monitoring_pii_error')
        self.assertEqual(VibrationMonitoringStorageError.status, 503)

        db_path = self.root / 'nested' / 'vibration.sqlite3'
        store = PilotVibrationMonitoringRegistry(
            db_path, now=lambda: T0, max_readings_per_tenant=3)
        try:
            self.assertEqual(stat.S_IMODE(db_path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(db_path.parent.stat().st_mode), 0o700)
            record = store.create_reading(
                'ten_a', site_label='Example Site', monitor_label='Example Monitor',
                unit_label='mm/s', period='2026-12', reading_ppv='1',
                warning_threshold_ppv='2', critical_threshold_ppv='3',
                actor='synthetic@example.invalid')
            self.assertRegex(record['reading_id'], re.compile(READING_ID_PATTERN))
            with sqlite3.connect(db_path) as db:
                names = {row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'")}
                triggers = {row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='trigger'")}
            self.assertTrue({VIBRATION_READINGS_TABLE,
                             VIBRATION_EVENTS_TABLE} <= names)
            self.assertTrue({
                'trg_pilot_vibration_readings_no_delete',
                'trg_pilot_vibration_readings_no_update',
                'trg_pilot_vibration_events_no_update',
                'trg_pilot_vibration_events_no_delete',
            } <= triggers)
        finally:
            store.close()
            store.close()
        with self.assertRaises(VibrationMonitoringStorageError) as ctx:
            store.list_readings('ten_a')
        self.assertEqual((ctx.exception.status, ctx.exception.code),
                         (503, 'vibration_monitoring_storage_unavailable'))
        self.assertEqual(str(ctx.exception),
                         'Vibration monitoring registry storage unavailable')

        with PilotVibrationMonitoringRegistry(
                ':memory:', now=lambda: T0) as memory:
            memory.create_reading(
                'ten_a', site_label='Example Site', monitor_label='Example Monitor',
                unit_label='mm/s', period='2026-12', reading_ppv='1',
                warning_threshold_ppv='2', actor='synthetic@example.invalid')
        with self.assertRaises(VibrationMonitoringStorageError):
            memory.list_readings('ten_a')

        for bad_now in (1, 'now', True):
            with self.assertRaises(VibrationMonitoringValidationError):
                PilotVibrationMonitoringRegistry(':memory:', now=bad_now)
        for bad_gen in (1, 'gen', True):
            with self.assertRaises(VibrationMonitoringValidationError):
                PilotVibrationMonitoringRegistry(':memory:', id_generator=bad_gen)
        for bad_max in (0, -1, True, 10001, '5', None):
            with self.assertRaises(VibrationMonitoringValidationError):
                PilotVibrationMonitoringRegistry(
                    ':memory:', max_readings_per_tenant=bad_max)
        for bad_path in ('', '   ', self.root):
            with self.assertRaises((VibrationMonitoringStorageError,
                                    VibrationMonitoringValidationError)):
                PilotVibrationMonitoringRegistry(bad_path)
        link = self.root / 'link.sqlite3'
        try:
            link.symlink_to(self.root / 'pilot.sqlite3')
        except OSError:
            link = None
        if link is not None:
            with self.assertRaises(VibrationMonitoringStorageError):
                PilotVibrationMonitoringRegistry(link)

        limited = PilotVibrationMonitoringRegistry(
            ':memory:', now=lambda: T0, max_readings_per_tenant=1,
            id_generator=lambda prefix: next(self.ids))
        first = limited.create_reading(
            'ten_limit', site_label='Example Site', monitor_label='Example Monitor',
            unit_label='mm/s', period='2026-12', reading_ppv='1',
            warning_threshold_ppv='2', actor='synthetic@example.invalid')
        self.assertRegex(first['reading_id'], re.compile(READING_ID_PATTERN))
        with self.assertRaises(VibrationMonitoringLimitError) as ctx:
            limited.create_reading(
                'ten_limit', site_label='Example Site', monitor_label='Example Monitor',
                unit_label='mm/s', period='2026-12', reading_ppv='1',
                warning_threshold_ppv='2', actor='synthetic@example.invalid')
        self.assertEqual((ctx.exception.status, ctx.exception.code),
                         (409, 'vibration_monitoring_limit_reached'))
        self.assertEqual(str(ctx.exception),
                         'Vibration monitoring reading limit reached for this tenant')
        other = limited.create_reading(
            'ten_other', site_label='Example Site', monitor_label='Example Monitor',
            unit_label='mm/s', period='2026-12', reading_ppv='1',
            warning_threshold_ppv='2', actor='synthetic@example.invalid')
        self.assertEqual(other['tenant_id'], 'ten_other')
        self.assertFalse(hasattr(limited, 'delete_reading'))
        self.assertFalse(hasattr(limited, 'update_reading'))

    def test_create_validation_exact_fields_events_and_honesty(self):
        created = self._create(at=T0)
        self.assertEqual(set(created), PUBLIC_FIELDS)
        reading_id = created['reading_id']
        self.assertRegex(reading_id, re.compile(READING_ID_PATTERN))
        self.assertEqual(created, {
            'reading_id': reading_id,
            'tenant_id': 'ten_a',
            'site_label': 'Example Vibration Site One',
            'monitor_label': 'Example Monitor One',
            'unit_label': 'mm/s',
            'period': '2026-12',
            'reading_ppv': '12.5',
            'warning_threshold_ppv': '10',
            'critical_threshold_ppv': '20',
            'alert_level': 'warning',
            'is_normal': False,
            'is_warning': True,
            'is_critical': False,
            'threshold_exceeded': True,
            'warning_exceeded': True,
            'critical_exceeded': False,
            'created_at': _iso(T0),
            'created_by': 'admin@example.invalid',
            'record_source': 'caller_supplied_synthetic',
            'caller_supplied_only': True,
            'live_sensor_integration': False,
            'sensor_verified': False,
            'regulatory_compliance_claimed': False,
            'caller_supplied_notice': CALLER_SUPPLIED_NOTICE,
            'external_calls': 0,
        })
        history = self.store.list_history('ten_a')
        self.assertEqual([row['action'] for row in history],
                         ['created', 'alert_raised'])
        self.assertEqual(set(history[0]), EVENT_FIELDS)
        self.assertEqual(history[0]['detail'], {
            'site_label': 'Example Vibration Site One',
            'monitor_label': 'Example Monitor One',
            'unit_label': 'mm/s',
            'period': '2026-12',
            'reading_ppv': '12.5',
            'warning_threshold_ppv': '10',
            'critical_threshold_ppv': '20',
            'alert_level': 'warning',
            'threshold_exceeded': True,
            'warning_exceeded': True,
            'critical_exceeded': False,
        })
        self.assertEqual(history[1]['detail'], {
            'alert_level': 'warning',
            'reading_ppv': '12.5',
            'unit_label': 'mm/s',
            'warning_threshold_ppv': '10',
            'critical_threshold_ppv': '20',
        })
        normal = self._create(
            tenant='ten_normal', site='Example Site', monitor='Example Monitor',
            unit='in/s', period='2026-12', reading='1', warning='10',
            critical=None)
        self.assertEqual(
            (normal['alert_level'], normal['is_normal'],
             normal['threshold_exceeded'], normal['critical_threshold_ppv']),
            ('normal', True, False, None))
        self.assertEqual([row['action'] for row in
                          self.store.list_history('ten_normal')], ['created'])

        # Validation: labels, unit label, period, secrets/PII, extra fields.
        for kwargs in (
            {'site': ''}, {'site': 'bad\x00site'},
            {'site': 'x' * (MAX_LABEL_CHARS + 1)},
            {'monitor': ''}, {'monitor': 'bad\nmonitor'},
            {'monitor': 'y' * (MAX_LABEL_CHARS + 1)},
            {'unit': ''}, {'unit': 'bad\x00unit'},
            {'unit': 'u' * (MAX_UNIT_CHARS + 1)},
            {'period': ''}, {'period': 'bad period'}, {'period': 'bad/period'},
            {'period': 'p' * (MAX_PERIOD_CHARS + 1)},
        ):
            with self.assertRaises(VibrationMonitoringValidationError):
                self._create(**kwargs)
        for kwargs, forbidden in (
            ({'site': 'token=' + SECRET_MARKER}, SECRET_MARKER),
            ({'monitor': 'password=' + SECRET_MARKER}, SECRET_MARKER),
            ({'unit': 'token=abc123'}, 'token=abc123'),
            ({'period': 'api_key=abc123'}, 'api_key=abc123'),
        ):
            with self.assertRaises(VibrationMonitoringSecretError) as ctx:
                self._create(**kwargs)
            self.assertEqual((ctx.exception.status, ctx.exception.code),
                             (422, 'vibration_monitoring_secret_error'))
            self.assertNotIn(forbidden, str(ctx.exception))
        for kwargs in (
            {'site': 'contact synthetic@example.invalid'},
            {'monitor': 'call +61 400 123 456'},
            {'unit': 'phone 0400 123 456'},
            {'period': '123456789'},
        ):
            with self.assertRaises(VibrationMonitoringValidationError) as ctx:
                self._create(**kwargs)
            self.assertEqual((ctx.exception.status, ctx.exception.code),
                             (422, 'vibration_monitoring_pii_error'))
        for bad_tenant in ('', ' ten', 'ten ', 'te n',
                           't' * (vib.MAX_TENANT_ID_LENGTH + 1)):
            with self.assertRaises(VibrationMonitoringValidationError):
                self._create(tenant=bad_tenant)
        for bad_actor in ('', 'bad\x00actor',
                          'a' * (vib.MAX_ACTOR_CHARS + 1)):
            with self.assertRaises(VibrationMonitoringValidationError):
                self._create(actor=bad_actor)
        for bad_value in (
            True, None, -1, Decimal('-0.1'), ' 1', '1 ', '1e2', 'NaN',
            math.inf, math.nan, 500.0001, '500.0001', '1.1234567',
            '0' * 81, [], {},
        ):
            with self.assertRaises(VibrationMonitoringValidationError):
                self._create(reading=bad_value)
        with self.assertRaises(VibrationMonitoringValidationError) as ctx:
            self._create(reading='1', warning='20', critical='19.999')
        self.assertEqual(str(ctx.exception),
                         'critical_threshold_ppv must be greater than or equal '
                         'to warning_threshold_ppv')
        with self.assertRaises(VibrationMonitoringValidationError) as ctx:
            self._create(extra_field='synthetic')
        self.assertEqual(str(ctx.exception), 'Unsupported fields are not accepted')
        self.assertNotIn(SECRET_MARKER, str(ctx.exception))
        # Canonical decimal formatting and inclusive exact bounds.
        boundaries = self._create(
            tenant='ten_bound', site='Example Site', monitor='Example Monitor',
            unit='mm/s', period='2026-12', reading='10.000000',
            warning='10', critical='20.000000')
        self.assertEqual(
            (boundaries['reading_ppv'], boundaries['warning_threshold_ppv'],
             boundaries['critical_threshold_ppv'], boundaries['alert_level']),
            ('10', '10', '20', 'warning'))
        # Secret-like actor is redacted, never echoed.
        redacted = self._create(
            tenant='ten_redacted', actor='token=' + SECRET_MARKER)
        self.assertEqual((redacted['created_by'], redacted['alert_level']),
                         (REDACTED, 'warning'))
        self.assertNotIn(SECRET_MARKER, json.dumps(redacted))
        self.assertNotIn(SECRET_MARKER, json.dumps(
            self.store.list_history('ten_redacted')))

    def test_threshold_alert_boundaries_precedence_and_events(self):
        cases = (
            ('0', '10', '20', 'normal', False, False, False),
            ('9.999999', '10', '20', 'normal', False, False, False),
            ('10', '10', '20', 'warning', True, True, False),
            ('19.999999', '10', '20', 'warning', True, True, False),
            ('20', '10', '20', 'critical', True, True, True),
            ('25', '10', '20', 'critical', True, True, True),
            ('25', '25', '25', 'critical', True, True, True),
            ('25', '25', None, 'warning', True, True, False),
            ('500', '499.999999', '500', 'critical', True, True, True),
        )
        for index, (reading, warning, critical, level, exceeded,
                    warn_ex, crit_ex) in enumerate(cases):
            record = self.store.create_reading(
                f'ten_case_{index}', site_label='Example Site',
                monitor_label='Example Monitor', unit_label='mm/s',
                period='2026-12', reading_ppv=reading,
                warning_threshold_ppv=warning,
                critical_threshold_ppv=critical,
                actor='synthetic@example.invalid')
            self.assertEqual(
                (record['alert_level'], record['is_normal'],
                 record['is_warning'], record['is_critical'],
                 record['threshold_exceeded'], record['warning_exceeded'],
                 record['critical_exceeded']),
                (level, level == 'normal', level == 'warning',
                 level == 'critical', exceeded, warn_ex, crit_ex),
                (index, reading, warning, critical))
            events = self.store.list_history(f'ten_case_{index}')
            expected_actions = (
                ['created', 'alert_raised'] if level != 'normal' else ['created'])
            self.assertEqual([row['action'] for row in events],
                             expected_actions)
            if level != 'normal':
                self.assertEqual(events[1]['detail']['alert_level'], level)

    def test_list_filters_pagination_alerts_and_validation(self):
        a = self._create(
            tenant='ten_list', site='Example Site A', monitor='MON-1',
            unit='mm/s', period='2026-01', reading='5', warning='10',
            critical='20', at=T0 + 1)
        b = self._create(
            tenant='ten_list', site='Example Site A', monitor='MON-1',
            unit='mm/s', period='2026-01', reading='12', warning='10',
            critical='20', at=T0 + 2)
        c = self._create(
            tenant='ten_list', site='Example Site B', monitor='MON-2',
            unit='in/s', period='2026-02', reading='25', warning='10',
            critical='20', at=T0 + 3)
        d = self._create(
            tenant='ten_list', site='Example Site B', monitor='MON-2',
            unit='in/s', period='2026-02', reading='15', warning='10',
            critical=None, at=T0 + 4)
        listed = self.store.list_readings('ten_list')
        self.assertEqual(
            [row['reading_id'] for row in listed['items']],
            [d['reading_id'], c['reading_id'], b['reading_id'], a['reading_id']])
        self.assertEqual(listed['count'], 4)
        self.assertEqual(set(listed['items'][0]), PUBLIC_FIELDS)
        self.assertEqual(
            self.store.list_readings('ten_list', alert_level='critical')['items'][0]
            ['reading_id'], c['reading_id'])
        self.assertEqual(
            self.store.list_readings('ten_list', alert_level='normal')['items'][0]
            ['reading_id'], a['reading_id'])
        self.assertEqual(
            self.store.list_readings('ten_list', site_label=' example site a')
            ['count'], 2)
        self.assertEqual(
            self.store.list_readings('ten_list', monitor_label='mon-1')['count'], 2)
        self.assertEqual(
            self.store.list_readings('ten_list', unit_label='MM/S')['count'], 2)
        self.assertEqual(
            self.store.list_readings('ten_list', period='2026-02')['count'], 2)
        paged = self.store.list_readings('ten_list', limit=2, offset=1)
        self.assertEqual(
            [row['reading_id'] for row in paged['items']],
            [c['reading_id'], b['reading_id']])
        self.assertEqual(paged['count'], 2)
        alerts = self.store.list_alerts('ten_list')
        self.assertEqual(
            [row['reading_id'] for row in alerts['items']],
            [d['reading_id'], c['reading_id'], b['reading_id']])
        self.assertEqual(alerts['count'], 3)
        warning_alerts = self.store.list_alerts('ten_list', alert_level='warning')
        self.assertEqual(
            [row['reading_id'] for row in warning_alerts['items']],
            [d['reading_id'], b['reading_id']])
        critical_alerts = self.store.list_alerts(
            'ten_list', alert_level='critical', site_label='Example Site B')
        self.assertEqual(
            [row['reading_id'] for row in critical_alerts['items']],
            [c['reading_id']])
        self.assertEqual(
            self.store.list_alerts('ten_list', limit=1, offset=1)['items'][0]
            ['reading_id'], c['reading_id'])
        self.assertEqual(self.store.list_readings('ten_other'), {
            'items': [], 'count': 0})
        for op in (
            lambda: self.store.list_readings('ten_list', alert_level='bad'),
            lambda: self.store.list_alerts('ten_list', alert_level='normal'),
            lambda: self.store.list_readings('ten_list', limit=0),
            lambda: self.store.list_readings('ten_list', limit=501),
            lambda: self.store.list_readings('ten_list', offset=-1),
            lambda: self.store.list_alerts('ten_list', offset=100001),
            lambda: self.store.list_readings('ten_list', unit_label=''),
            lambda: self.store.list_readings('ten_list', period='bad period'),
        ):
            with self.assertRaises(VibrationMonitoringValidationError):
                op()

    def test_rollups_deterministic_period_site_monitor_and_filters(self):
        # Same period/site/monitor records at different times and units.
        r1 = self._create(
            tenant='ten_roll', site=' Example Site A ', monitor='MON-A',
            unit='mm/s', period='2026-01', reading='10', warning='8',
            critical='20', at=T0 + 1)
        r2 = self._create(
            tenant='ten_roll', site='Example Site A', monitor='MON-A',
            unit='in/s', period='2026-01', reading='20', warning='10',
            critical='15', at=T0 + 2)
        r3 = self._create(
            tenant='ten_roll', site='Example Site B', monitor='MON-A',
            unit='mm/s', period='2026-02', reading='5', warning='10',
            critical='20', at=T0 + 3)
        r4 = self._create(
            tenant='ten_roll', site='Example Site A', monitor='MON-B',
            unit='mm/s', period='2026-02', reading='9.999999', warning='10',
            critical='20', at=T0 + 4)
        period = self.store.period_rollup('ten_roll')
        self.assertEqual(
            (period['tenant_id'], period['group_by'], period['group_count'],
             period['total_readings'], period['total_ppv'],
             period['unit_labels'], period['normal_count'],
             period['warning_count'], period['critical_count'],
             period['alert_count']),
            ('ten_roll', 'period', 2, 4, '44.999999', ['in/s', 'mm/s'], 2, 1,
             1, 2))
        self.assertEqual(
            [row['group_key'] for row in period['groups']],
            ['2026-01', '2026-02'])
        self.assertEqual(period['groups'][0], {
            'group_key': '2026-01',
            'label': '2026-01',
            'reading_count': 2,
            'total_ppv': '30',
            'unit_labels': ['in/s', 'mm/s'],
            'normal_count': 0,
            'warning_count': 1,
            'critical_count': 1,
            'alert_count': 2,
        })
        self.assertEqual(period['groups'][1], {
            'group_key': '2026-02',
            'label': '2026-02',
            'reading_count': 2,
            'total_ppv': '14.999999',
            'unit_labels': ['mm/s'],
            'normal_count': 2,
            'warning_count': 0,
            'critical_count': 0,
            'alert_count': 0,
        })
        site = self.store.site_rollup('ten_roll')
        self.assertEqual(
            [(row['group_key'], row['label'], row['reading_count'],
              row['total_ppv'], row['warning_count'], row['critical_count'])
             for row in site['groups']],
            [('example site a', 'Example Site A', 3, '39.999999', 1, 1),
             ('example site b', 'Example Site B', 1, '5', 0, 0)])
        monitor = self.store.monitor_rollup('ten_roll')
        self.assertEqual(
            [(row['group_key'], row['label'], row['reading_count'],
              row['total_ppv']) for row in monitor['groups']],
            [('mon-a', 'MON-A', 3, '35'), ('mon-b', 'MON-B', 1, '9.999999')])
        filtered = self.store.rollup_readings(
            'ten_roll', group_by='site', alert_level='warning')
        self.assertEqual(
            (filtered['total_readings'], filtered['total_ppv'],
             filtered['normal_count'], filtered['warning_count'],
             filtered['critical_count'], filtered['alert_count']),
            (1, '10', 0, 1, 0, 1))
        critical = self.store.site_rollup(
            'ten_roll', alert_level='critical', unit_label='in/s')
        self.assertEqual(
            (critical['total_readings'], critical['total_ppv'],
             critical['unit_labels']), (1, '20', ['in/s']))
        empty = self.store.monitor_rollup('ten_roll', site_label='No Such Site')
        self.assertEqual(
            (empty['groups'], empty['group_count'], empty['total_readings'],
             empty['total_ppv'], empty['unit_labels'], empty['alert_count']),
            ([], 0, 0, '0', [], 0))
        self.assertEqual(self.store.rollup_readings(
            'ten_other', group_by='period')['total_readings'], 0)
        for op in (
            lambda: self.store.rollup_readings('ten_roll', group_by='bad'),
            lambda: self.store.rollup_readings(
                'ten_roll', alert_level='bad'),
            lambda: self.store.list_readings('ten_roll', alert_level='bad'),
        ):
            with self.assertRaises(VibrationMonitoringValidationError):
                op()
        # Rollup reads never mutate or add events.
        self.assertEqual(len(self.store.list_history('ten_roll')), 6)

    def test_history_aliases_tenant_isolation_clock_persistence_and_triggers(self):
        rec = self._create(
            tenant='ten_iso', site='Example Shared Site', monitor='MON-1',
            unit='mm/s', period='2026-12', reading='25', warning='10',
            critical='20', actor='synthetic@example.invalid')
        other = self._create(
            tenant='ten_iso_b', site='Example Shared Site', monitor='MON-1',
            unit='mm/s', period='2026-12', reading='5', warning='10',
            critical='20', actor='synthetic-b@example.invalid')
        self.assertNotEqual(rec['reading_id'], other['reading_id'])
        self.assertEqual(
            self.store.get_reading('ten_iso', rec['reading_id']), rec)
        self.assertIsNone(self.store.get_reading('ten_iso_b', rec['reading_id']))
        self.assertEqual(self.store.list_readings('ten_iso_b')['items'], [other])
        self.assertEqual(self.store.list_alerts('ten_iso_b')['count'], 0)
        self.assertEqual(self.store.site_rollup(
            'ten_iso_b', alert_level='critical')['total_readings'], 0)
        self.assertEqual(self.store.list_history('ten_iso_b')[0]['tenant_id'],
                         'ten_iso_b')
        self.assertEqual(self.store.list_history('ten_iso_b', rec['reading_id']),
                         [])
        self.assertEqual(self.store.list_history(
            'ten_iso', rec['reading_id'], action='alert_raised')[0]['action'],
            'alert_raised')
        self.assertEqual(self.store.list_events(
            'ten_iso', rec['reading_id'])[0]['action'], 'created')
        self.assertEqual(self.store.list_audit(
            'ten_iso', action='created')[0]['reading_id'], rec['reading_id'])
        self.assertEqual(self.store.vibration_history(
            'ten_iso', rec['reading_id'], limit=1, offset=1)[0]['action'],
            'alert_raised')
        for op in (
            lambda: self.store.list_history('ten_iso', action='bad'),
            lambda: self.store.list_history('ten_iso', 'bad-id'),
            lambda: self.store.list_history('ten_iso', limit=0),
            lambda: self.store.get_reading('ten_iso', 'bad-id'),
            lambda: self.store.get_reading('ten_iso', 'vib_' + '0' * 24 + 'x'),
        ):
            with self.assertRaises(VibrationMonitoringValidationError):
                op()

        # Explicit duplicate id conflict same tenant; same id other tenant OK.
        explicit = self._create(
            tenant='ten_exp', reading_id='vib_' + 'a' * 24,
            reading='5', warning='10', critical='20')
        self.assertEqual(explicit['reading_id'], 'vib_' + 'a' * 24)
        with self.assertRaises(VibrationMonitoringConflictError) as ctx:
            self._create(tenant='ten_exp', reading_id='vib_' + 'a' * 24)
        self.assertEqual((ctx.exception.status, ctx.exception.code),
                         (409, 'vibration_monitoring_conflict'))
        self.assertEqual(str(ctx.exception),
                         'Vibration monitoring reading already exists')
        other_same = self._create(
            tenant='ten_exp_b', reading_id='vib_' + 'a' * 24,
            reading='1', warning='2', critical=None)
        self.assertEqual(other_same['reading_id'], 'vib_' + 'a' * 24)

        # Clock formats: aware datetime, ISO string and epoch.
        for index, clock_value in enumerate((
                datetime.fromtimestamp(T0, UTC), _iso(T0), T0)):
            store = PilotVibrationMonitoringRegistry(
                ':memory:', now=lambda v=clock_value: v,
                id_generator=lambda prefix: next(self.ids))
            record = store.create_reading(
                f'ten_clock_{index}', site_label='Example Site',
                monitor_label='Example Monitor', unit_label='mm/s',
                period='2026-12', reading_ppv='1', warning_threshold_ppv='2',
                actor='synthetic@example.invalid')
            self.assertEqual(record['created_at'], _iso(T0))
        for bad_now in (lambda: datetime(2026, 1, 1), lambda: 'naive',
                        lambda: 1 / 0, lambda: float('nan')):
            store = PilotVibrationMonitoringRegistry(':memory:', now=bad_now)
            with self.assertRaises(VibrationMonitoringValidationError):
                store.create_reading(
                    'ten_badclock', site_label='Example Site',
                    monitor_label='Example Monitor', unit_label='mm/s',
                    period='2026-12', reading_ppv='1',
                    warning_threshold_ppv='2',
                    actor='synthetic@example.invalid')
        bad_at_store = PilotVibrationMonitoringRegistry(
            ':memory:', now=lambda: T0)
        for bad_at in ('not-a-date', '2026-01-01T00:00:00', True, math.inf):
            with self.assertRaises(VibrationMonitoringValidationError):
                bad_at_store.create_reading(
                    'ten_badat', site_label='Example Site',
                    monitor_label='Example Monitor', unit_label='mm/s',
                    period='2026-12', reading_ppv='1',
                    warning_threshold_ppv='2', at=bad_at,
                    actor='synthetic@example.invalid')

        # Persistence/reopen, private permissions, schema privacy, triggers.
        raw_path = self.root / 'durable' / 'vibration.sqlite3'
        durable = PilotVibrationMonitoringRegistry(
            raw_path, now=lambda: T0,
            id_generator=lambda prefix: next(self.ids))
        created = durable.create_reading(
            'ten_dur', site_label='Example Durable Site',
            monitor_label='Example Durable Monitor', unit_label='mm/s',
            period='2026-12', reading_ppv='15', warning_threshold_ppv='10',
            critical_threshold_ppv='20', actor='synthetic@example.invalid')
        durable.close()
        self.assertEqual(stat.S_IMODE(raw_path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(raw_path.parent.stat().st_mode), 0o700)
        with sqlite3.connect(raw_path) as db:
            columns = {row[1] for row in db.execute(
                f'PRAGMA table_info({VIBRATION_READINGS_TABLE})')}
            event_columns = {row[1] for row in db.execute(
                f'PRAGMA table_info({VIBRATION_EVENTS_TABLE})')}
            raw_bytes = raw_path.read_bytes()
        self.assertTrue({
            'reading_id', 'site_label', 'site_key', 'monitor_label',
            'monitor_key', 'unit_label', 'unit_key', 'period_label',
            'period_key', 'reading_ppv', 'warning_threshold_ppv',
            'critical_threshold_ppv', 'alert_level', 'created_at',
            'created_by'} <= columns)
        self.assertIn('detail', event_columns)
        lowered = {column.lower() for column in columns | event_columns}
        for fragment in ('email', 'phone', 'address', 'person', 'name',
                         'customer', 'price', 'cost', 'currency', 'secret',
                         'token', 'password', 'sensor_id', 'device',
                         'authority', 'url'):
            self.assertFalse(any(fragment in column for column in lowered),
                             fragment)
        self.assertNotIn(SECRET_MARKER.encode(), raw_bytes)
        with sqlite3.connect(raw_path) as db:
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(f'DELETE FROM {VIBRATION_READINGS_TABLE}')
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    f'UPDATE {VIBRATION_READINGS_TABLE} SET reading_ppv=?'
                    ' WHERE reading_id=?', ('99', created['reading_id']))
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(f'DELETE FROM {VIBRATION_EVENTS_TABLE}')
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    f'UPDATE {VIBRATION_EVENTS_TABLE} SET actor=?', ('x',))
        reopened = PilotVibrationMonitoringRegistry(raw_path, now=lambda: T0)
        try:
            self.assertEqual(
                reopened.get_reading('ten_dur', created['reading_id']), created)
            self.assertEqual(
                [row['action'] for row in reopened.list_history('ten_dur')],
                ['created', 'alert_raised'])
        finally:
            reopened.close()

        # Bad id generator and exhaustion fail with fixed storage error.
        bad_gen = PilotVibrationMonitoringRegistry(
            ':memory:', now=lambda: T0,
            id_generator=lambda prefix: 'bad_' + '0' * 24)
        with self.assertRaises(VibrationMonitoringValidationError):
            bad_gen.create_reading(
                'ten_gen', site_label='Example Site',
                monitor_label='Example Monitor', unit_label='mm/s',
                period='2026-12', reading_ppv='1', warning_threshold_ppv='2',
                actor='synthetic@example.invalid')
        exhausted = PilotVibrationMonitoringRegistry(
            ':memory:', now=lambda: T0,
            id_generator=lambda prefix: 'vib_' + 'f' * 24)
        exhausted.create_reading(
            'ten_ex', site_label='Example Site', monitor_label='Example Monitor',
            unit_label='mm/s', period='2026-12', reading_ppv='1',
            warning_threshold_ppv='2', actor='synthetic@example.invalid')
        with self.assertRaises(VibrationMonitoringStorageError):
            exhausted.create_reading(
                'ten_ex', site_label='Example Site',
                monitor_label='Example Monitor', unit_label='mm/s',
                period='2026-12', reading_ppv='1', warning_threshold_ppv='2',
                actor='synthetic@example.invalid')

        # Pure-stdlib/SQLite imports only; no external hooks or live claim.
        source = Path(vib.__file__).read_text(encoding='utf-8')
        tree = ast.parse(source)
        imports = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports.update(alias.name.split('.')[0]
                               for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imports.add(node.module.split('.')[0])
        self.assertTrue(imports <= {
            '__future__', 'datetime', 'decimal', 'json', 'math', 'pathlib',
            're', 'secrets', 'sqlite3', 'threading', 'time', 'unicodedata',
            'tenant_auth'}, imports)
        for forbidden in ('socket', 'urllib', 'http', 'smtplib', 'requests',
                          'email', 'subprocess'):
            self.assertNotIn(forbidden, imports)
        self.assertIn('never talks to a vibration monitor', source)
        self.assertIn('regulatory_compliance_claimed=False', source)


if __name__ == '__main__':
    unittest.main()
