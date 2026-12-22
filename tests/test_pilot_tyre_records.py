"""A403 deterministic synthetic tests for pilot tyre management registry.

Temp SQLite/in-memory fixtures and injected clocks only; no real TPMS,
telemetry, tyre sensors, vehicles, workshops, authorities, customers, prices,
contacts, network, email, provider or external calls. Covers caller-supplied
tenant tyre records (vehicle/wheel-position/tyre/unit labels, bounded
tread-depth and pressure values, fitted/spare/removed status, fitted/removed
dates, caller-supplied warning/critical tread thresholds and deterministic
alert flags), list/filter/pagination, alerts and history queries, deterministic
vehicle/position rollups, strict tenant isolation, private persistence,
immutable/no-delete triggers, id collisions/limits, clock formats, secret/
PII-free non-echoing errors and caller-supplied/no-real-telemetry honesty.
"""
import ast
from datetime import date, datetime, timezone
from decimal import Decimal
import json
import math
from pathlib import Path
import re
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline import pilot_tyre_records as tyre
from corridor_lifeline.pilot_tyre_records import (
    ALERT_FILTER_LEVELS,
    ALERT_LEVELS,
    CALLER_SUPPLIED_NOTICE,
    DEFAULT_LIST_LIMIT,
    DEFAULT_MAX_RECORDS_PER_TENANT,
    EVENT_ACTIONS,
    GROUP_BYS,
    HARD_MAX_RECORDS_PER_TENANT,
    ID_ALLOCATION_ATTEMPTS,
    MAX_ACTOR_CHARS,
    MAX_DECIMAL_PLACES,
    MAX_LABEL_CHARS,
    MAX_LIST_LIMIT,
    MAX_LIST_OFFSET,
    MAX_PRESSURE,
    MAX_TENANT_ID_LENGTH,
    MAX_TREAD_DEPTH,
    MAX_UNIT_CHARS,
    PilotTyreRecordRegistry,
    PilotTyreRecordStore,
    RECORD_ID_PATTERN,
    RECORD_ID_PREFIX,
    REDACTED,
    TYRE_EVENTS_TABLE,
    TYRE_RECORDS_TABLE,
    TYRE_STATUSES,
    TyreRecordConflictError,
    TyreRecordError,
    TyreRecordLimitError,
    TyreRecordNotFoundError,
    TyreRecordPIIError,
    TyreRecordRegistry,
    TyreRecordSecretError,
    TyreRecordStorageError,
    TyreRecordStore,
    TyreRecordValidationError,
)

T0 = 1_800_000_000.0
UTC = timezone.utc
SECRET_MARKER = 'SYNTHETIC_A403_SECRET_MARKER_DO_NOT_ECHO'
PUBLIC_FIELDS = {
    'tyre_record_id', 'tenant_id', 'vehicle_label', 'wheel_position_label',
    'tyre_label', 'tread_depth_value', 'tread_depth_unit_label',
    'pressure_value', 'pressure_unit_label', 'status_label', 'is_fitted',
    'is_spare', 'is_removed', 'fitted_date', 'removed_date',
    'warning_tread_threshold', 'critical_tread_threshold', 'alert_level',
    'is_normal', 'is_warning', 'is_critical', 'threshold_breached',
    'warning_breached', 'critical_breached', 'created_at', 'created_by',
    'record_source', 'caller_supplied_only', 'live_telemetry_integration',
    'sensor_verified', 'regulatory_compliance_claimed',
    'tyre_condition_verified', 'caller_supplied_notice', 'external_calls',
}
EVENT_FIELDS = {
    'event_id', 'tenant_id', 'tyre_record_id', 'action', 'actor', 'at',
    'detail',
}


def _iso(epoch):
    return datetime.fromtimestamp(epoch, UTC).isoformat(timespec='microseconds')


class PilotTyreRecordRegistryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.clock = [T0]
        self.ids = iter('tyr_%024x' % i for i in range(1, 100))
        self.store = PilotTyreRecordRegistry(
            self.root / 'pilot.sqlite3', now=lambda: self.clock[0],
            id_generator=lambda prefix: next(self.ids))

    def _create(self, tenant='ten_a', *, vehicle='Example Truck One',
                position='FL', tyre_label='Example Tyre One', tread='5',
                tread_unit='mm', pressure='100', pressure_unit='kPa',
                status='fitted', fitted='2026-01-01', removed=None,
                warning='3', critical='2', actor='admin@example.invalid',
                at=None, **extra):
        return self.store.create_record(
            tenant, vehicle_label=vehicle, wheel_position_label=position,
            tyre_label=tyre_label, tread_depth_value=tread,
            tread_depth_unit_label=tread_unit, pressure_value=pressure,
            pressure_unit_label=pressure_unit, status_label=status,
            fitted_date=fitted, removed_date=removed,
            warning_tread_threshold=warning,
            critical_tread_threshold=critical, actor=actor, at=at, **extra)

    def test_constants_constructor_storage_aliases_context_and_closed(self):
        self.assertEqual(TYRE_RECORDS_TABLE, 'pilot_tyre_records')
        self.assertEqual(TYRE_EVENTS_TABLE, 'pilot_tyre_record_events')
        self.assertEqual(RECORD_ID_PREFIX, 'tyr_')
        self.assertEqual(RECORD_ID_PATTERN, r'^tyr_[0-9a-f]{24}$')
        self.assertEqual(ALERT_LEVELS, ('normal', 'warning', 'critical'))
        self.assertEqual(ALERT_FILTER_LEVELS, ('warning', 'critical'))
        self.assertEqual(TYRE_STATUSES, ('fitted', 'spare', 'removed'))
        self.assertEqual(EVENT_ACTIONS, ('created', 'alert_raised'))
        self.assertEqual(GROUP_BYS, ('vehicle', 'position'))
        self.assertEqual(MAX_TREAD_DEPTH, Decimal('100'))
        self.assertEqual(MAX_PRESSURE, Decimal('1000'))
        self.assertEqual(MAX_DECIMAL_PLACES, 6)
        self.assertEqual(DEFAULT_MAX_RECORDS_PER_TENANT, 5000)
        self.assertEqual(HARD_MAX_RECORDS_PER_TENANT, 10000)
        self.assertEqual(DEFAULT_LIST_LIMIT, 200)
        self.assertEqual(MAX_LIST_LIMIT, 500)
        self.assertEqual(MAX_LIST_LIMIT, 500)
        self.assertEqual(MAX_LIST_OFFSET, 100000)
        self.assertIn('not a live TPMS', CALLER_SUPPLIED_NOTICE)
        self.assertIn('not authority/roadworthiness compliance evidence',
                      CALLER_SUPPLIED_NOTICE)
        self.assertIs(TyreRecordRegistry, PilotTyreRecordRegistry)
        self.assertIs(PilotTyreRecordStore, PilotTyreRecordRegistry)
        self.assertIs(TyreRecordStore, PilotTyreRecordRegistry)
        self.assertEqual(TyreRecordValidationError.status, 422)
        self.assertEqual(TyreRecordSecretError.code, 'tyre_record_secret_error')
        self.assertEqual(TyreRecordPIIError.code, 'tyre_record_pii_error')
        self.assertEqual(TyreRecordStorageError.status, 503)

        db_path = self.root / 'nested' / 'tyres.sqlite3'
        store = PilotTyreRecordRegistry(
            db_path, now=lambda: T0, max_records_per_tenant=3)
        try:
            self.assertEqual(stat.S_IMODE(db_path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(db_path.parent.stat().st_mode), 0o700)
            record = store.create_record(
                'ten_a', vehicle_label='Example Truck', wheel_position_label='FL',
                tyre_label='Example Tyre', tread_depth_value='5',
                tread_depth_unit_label='mm', pressure_value='100',
                pressure_unit_label='kPa', status_label='fitted',
                fitted_date='2026-01-01', warning_tread_threshold='3',
                critical_tread_threshold='2', actor='synthetic@example.invalid')
            self.assertRegex(record['tyre_record_id'], re.compile(RECORD_ID_PATTERN))
            with sqlite3.connect(db_path) as db:
                names = {row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'")}
                triggers = {row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='trigger'")}
            self.assertTrue({TYRE_RECORDS_TABLE, TYRE_EVENTS_TABLE} <= names)
            self.assertTrue({
                'trg_pilot_tyre_records_no_delete',
                'trg_pilot_tyre_records_no_update',
                'trg_pilot_tyre_events_no_update',
                'trg_pilot_tyre_events_no_delete',
            } <= triggers)
        finally:
            store.close()
            store.close()
        with self.assertRaises(TyreRecordStorageError) as ctx:
            store.list_records('ten_a')
        self.assertEqual((ctx.exception.status, ctx.exception.code),
                         (503, 'tyre_record_storage_unavailable'))
        self.assertEqual(str(ctx.exception),
                         'Tyre record registry storage unavailable')

        with PilotTyreRecordRegistry(':memory:', now=lambda: T0) as memory:
            memory.create_record(
                'ten_a', vehicle_label='Example Truck', wheel_position_label='FL',
                tyre_label='Example Tyre', tread_depth_value='5',
                tread_depth_unit_label='mm', pressure_value='100',
                pressure_unit_label='kPa', status_label='spare',
                fitted_date='2026-01-01', warning_tread_threshold='3',
                critical_tread_threshold='2', actor='synthetic@example.invalid')
        with self.assertRaises(TyreRecordStorageError):
            memory.list_records('ten_a')

        for bad_now in (1, 'now', True):
            with self.assertRaises(TyreRecordValidationError):
                PilotTyreRecordRegistry(':memory:', now=bad_now)
        for bad_gen in (1, 'gen', True):
            with self.assertRaises(TyreRecordValidationError):
                PilotTyreRecordRegistry(':memory:', id_generator=bad_gen)
        for bad_max in (0, -1, True, 10001, '5', None):
            with self.assertRaises(TyreRecordValidationError):
                PilotTyreRecordRegistry(
                    ':memory:', max_records_per_tenant=bad_max)
        for bad_path in ('', '   ', self.root):
            with self.assertRaises((TyreRecordStorageError,
                                    TyreRecordValidationError)):
                PilotTyreRecordRegistry(bad_path)
        link = self.root / 'link.sqlite3'
        try:
            link.symlink_to(self.root / 'pilot.sqlite3')
        except OSError:
            link = None
        if link is not None:
            with self.assertRaises(TyreRecordStorageError):
                PilotTyreRecordRegistry(link)

        limited = PilotTyreRecordRegistry(
            ':memory:', now=lambda: T0, max_records_per_tenant=1,
            id_generator=lambda prefix: next(self.ids))
        first = limited.create_record(
            'ten_limit', vehicle_label='Example Truck',
            wheel_position_label='FL', tyre_label='Example Tyre',
            tread_depth_value='5', tread_depth_unit_label='mm',
            pressure_value='100', pressure_unit_label='kPa',
            status_label='fitted', fitted_date='2026-01-01',
            warning_tread_threshold='3', critical_tread_threshold='2',
            actor='synthetic@example.invalid')
        self.assertRegex(first['tyre_record_id'], re.compile(RECORD_ID_PATTERN))
        with self.assertRaises(TyreRecordLimitError) as ctx:
            limited.create_record(
                'ten_limit', vehicle_label='Example Truck',
                wheel_position_label='FL', tyre_label='Example Tyre Two',
                tread_depth_value='5', tread_depth_unit_label='mm',
                pressure_value='100', pressure_unit_label='kPa',
                status_label='spare', fitted_date='2026-01-01',
                warning_tread_threshold='3', critical_tread_threshold='2',
                actor='synthetic@example.invalid')
        self.assertEqual((ctx.exception.status, ctx.exception.code),
                         (409, 'tyre_record_limit_reached'))
        self.assertEqual(str(ctx.exception),
                         'Tyre record limit reached for this tenant')
        other = limited.create_record(
            'ten_other', vehicle_label='Example Truck',
            wheel_position_label='FL', tyre_label='Example Tyre',
            tread_depth_value='5', tread_depth_unit_label='mm',
            pressure_value='100', pressure_unit_label='kPa',
            status_label='fitted', fitted_date='2026-01-01',
            warning_tread_threshold='3', critical_tread_threshold='2',
            actor='synthetic@example.invalid')
        self.assertEqual(other['tenant_id'], 'ten_other')
        self.assertFalse(hasattr(limited, 'delete_record'))
        self.assertFalse(hasattr(limited, 'update_record'))

    def test_create_validation_exact_fields_events_and_honesty(self):
        created = self._create(tread='2.5', at=T0)
        self.assertEqual(set(created), PUBLIC_FIELDS)
        record_id = created['tyre_record_id']
        self.assertRegex(record_id, re.compile(RECORD_ID_PATTERN))
        self.assertEqual(created, {
            'tyre_record_id': record_id,
            'tenant_id': 'ten_a',
            'vehicle_label': 'Example Truck One',
            'wheel_position_label': 'FL',
            'tyre_label': 'Example Tyre One',
            'tread_depth_value': '2.5',
            'tread_depth_unit_label': 'mm',
            'pressure_value': '100',
            'pressure_unit_label': 'kPa',
            'status_label': 'fitted',
            'is_fitted': True,
            'is_spare': False,
            'is_removed': False,
            'fitted_date': '2026-01-01',
            'removed_date': None,
            'warning_tread_threshold': '3',
            'critical_tread_threshold': '2',
            'alert_level': 'warning',
            'is_normal': False,
            'is_warning': True,
            'is_critical': False,
            'threshold_breached': True,
            'warning_breached': True,
            'critical_breached': False,
            'created_at': _iso(T0),
            'created_by': 'admin@example.invalid',
            'record_source': 'caller_supplied_synthetic',
            'caller_supplied_only': True,
            'live_telemetry_integration': False,
            'sensor_verified': False,
            'regulatory_compliance_claimed': False,
            'tyre_condition_verified': False,
            'caller_supplied_notice': CALLER_SUPPLIED_NOTICE,
            'external_calls': 0,
        })
        history = self.store.list_history('ten_a')
        self.assertEqual([row['action'] for row in history],
                         ['created', 'alert_raised'])
        self.assertEqual(set(history[0]), EVENT_FIELDS)
        self.assertEqual(history[0]['detail'], {
            'vehicle_label': 'Example Truck One',
            'wheel_position_label': 'FL',
            'tyre_label': 'Example Tyre One',
            'tread_depth_value': '2.5',
            'tread_depth_unit_label': 'mm',
            'pressure_value': '100',
            'pressure_unit_label': 'kPa',
            'status_label': 'fitted',
            'fitted_date': '2026-01-01',
            'removed_date': None,
            'warning_tread_threshold': '3',
            'critical_tread_threshold': '2',
            'alert_level': 'warning',
            'threshold_breached': True,
            'warning_breached': True,
            'critical_breached': False,
        })
        self.assertEqual(history[1]['detail'], {
            'alert_level': 'warning',
            'tread_depth_value': '2.5',
            'tread_depth_unit_label': 'mm',
            'warning_tread_threshold': '3',
            'critical_tread_threshold': '2',
        })
        normal = self._create(
            tenant='ten_normal', tread='5', warning='3', critical='2')
        self.assertEqual(
            (normal['alert_level'], normal['is_normal'],
             normal['threshold_breached']), ('normal', True, False))
        self.assertEqual([row['action'] for row in
                          self.store.list_history('ten_normal')], ['created'])
        spare = self._create(
            tenant='ten_spare', status='spare', tyre_label='Example Spare')
        self.assertEqual((spare['status_label'], spare['is_spare'],
                          spare['is_fitted'], spare['is_removed']),
                         ('spare', True, False, False))
        removed = self._create(
            tenant='ten_removed', status='removed', fitted='2026-01-01',
            removed='2026-02-01')
        self.assertEqual(
            (removed['status_label'], removed['is_removed'],
             removed['fitted_date'], removed['removed_date']),
            ('removed', True, '2026-01-01', '2026-02-01'))
        same_dates = self._create(
            tenant='ten_samedates', status='removed', fitted='2026-03-01',
            removed='2026-03-01')
        self.assertEqual(same_dates['removed_date'], '2026-03-01')
        date_obj = self._create(
            tenant='ten_dateobj', fitted=date(2026, 4, 1))
        self.assertEqual(date_obj['fitted_date'], '2026-04-01')

        # Validation: labels, units, periods, dates, status, secrets/PII.
        for kwargs in (
            {'vehicle': ''}, {'vehicle': 'bad\x00vehicle'},
            {'vehicle': 'x' * (MAX_LABEL_CHARS + 1)},
            {'position': ''}, {'position': 'bad\nposition'},
            {'tyre_label': ''}, {'tyre_label': 'y' * (MAX_LABEL_CHARS + 1)},
            {'tread_unit': ''}, {'tread_unit': 'u' * (MAX_UNIT_CHARS + 1)},
            {'pressure_unit': ''}, {'pressure_unit': 'p' * (MAX_UNIT_CHARS + 1)},
            {'status': 'unknown'}, {'status': ''}, {'status': None},
            {'fitted': ''}, {'fitted': '2026-1-1'}, {'fitted': '2026-02-30'},
            {'fitted': datetime(2026, 1, 1)},
            {'status': 'removed', 'fitted': '2026-01-01', 'removed': None},
            {'fitted': '2026-02-01', 'removed': '2026-01-31'},
        ):
            with self.assertRaises(TyreRecordValidationError):
                self._create(**kwargs)
        for kwargs, forbidden in (
            ({'vehicle': 'token=' + SECRET_MARKER}, SECRET_MARKER),
            ({'position': 'password=' + SECRET_MARKER}, SECRET_MARKER),
            ({'tyre_label': 'secret=' + SECRET_MARKER}, SECRET_MARKER),
            ({'tread_unit': 'token=abc123'}, 'token=abc123'),
            ({'pressure_unit': 'api_key=abc123'}, 'api_key=abc123'),
        ):
            with self.assertRaises(TyreRecordSecretError) as ctx:
                self._create(**kwargs)
            self.assertEqual((ctx.exception.status, ctx.exception.code),
                             (422, 'tyre_record_secret_error'))
            self.assertNotIn(forbidden, str(ctx.exception))
        for kwargs in (
            {'vehicle': 'contact synthetic@example.invalid'},
            {'position': 'call +61 400 123 456'},
            {'tyre_label': 'phone 0400 123 456'},
            {'tread_unit': 'email unit@example.invalid'},
            {'pressure_unit': '123456789'},
        ):
            with self.assertRaises(TyreRecordValidationError) as ctx:
                self._create(**kwargs)
            self.assertEqual((ctx.exception.status, ctx.exception.code),
                             (422, 'tyre_record_pii_error'))
        for bad_tenant in ('', ' ten', 'ten ', 'te n',
                           't' * (MAX_TENANT_ID_LENGTH + 1)):
            with self.assertRaises(TyreRecordValidationError):
                self._create(tenant=bad_tenant)
        for bad_actor in ('', 'bad\x00actor', 'a' * (MAX_ACTOR_CHARS + 1)):
            with self.assertRaises(TyreRecordValidationError):
                self._create(actor=bad_actor)
        for field, bad in (
            ('tread', True), ('tread', None), ('tread', -1),
            ('tread', ' 1'), ('tread', '1 '), ('tread', '1e1'),
            ('tread', 'NaN'), ('tread', math.inf), ('tread', '100.0001'),
            ('tread', '1.1234567'), ('tread', []),
            ('pressure', True), ('pressure', None), ('pressure', -1),
            ('pressure', ' 1'), ('pressure', 'NaN'), ('pressure', math.inf),
            ('pressure', '1000.0001'), ('pressure', '1.1234567'),
            ('warning', '100.0001'), ('warning', '-1'), ('warning', True),
        ):
            with self.assertRaises(TyreRecordValidationError):
                self._create(**{field: bad})
        with self.assertRaises(TyreRecordValidationError) as ctx:
            self._create(warning='2', critical='3')
        self.assertEqual(str(ctx.exception),
                         'critical_tread_threshold must be less than or equal '
                         'to warning_tread_threshold')
        with self.assertRaises(TyreRecordValidationError) as ctx:
            self._create(extra_field='synthetic')
        self.assertEqual(str(ctx.exception), 'Unsupported fields are not accepted')
        self.assertNotIn(SECRET_MARKER, str(ctx.exception))
        # Canonical decimal formatting, inclusive exact max bounds.
        maxed = self._create(
            tenant='ten_max', tread='100.000000', pressure='1000.000000',
            warning='100.000000', critical='0.000000')
        self.assertEqual(
            (maxed['tread_depth_value'], maxed['pressure_value'],
             maxed['warning_tread_threshold'], maxed['critical_tread_threshold'],
             maxed['alert_level']),
            ('100', '1000', '100', '0', 'warning'))
        # Secret-like actor is redacted, never echoed.
        redacted = self._create(
            tenant='ten_redacted', tread='2.5', actor='token=' + SECRET_MARKER)
        self.assertEqual((redacted['created_by'], redacted['alert_level']),
                         (REDACTED, 'warning'))
        self.assertNotIn(SECRET_MARKER, json.dumps(redacted))
        self.assertNotIn(SECRET_MARKER, json.dumps(
            self.store.list_history('ten_redacted')))

    def test_threshold_alert_boundaries_precedence_and_events(self):
        cases = (
            ('3.000001', '3', '2', 'normal', False, False, False),
            ('3', '3', '2', 'warning', True, True, False),
            ('2.000001', '3', '2', 'warning', True, True, False),
            ('2', '3', '2', 'critical', True, True, True),
            ('1.999999', '3', '2', 'critical', True, True, True),
            ('0', '3', '2', 'critical', True, True, True),
            ('0', '3', None, 'warning', True, True, False),
            ('3.000001', '3', None, 'normal', False, False, False),
            ('2', '2', '2', 'critical', True, True, True),
            ('100', '100', '100', 'critical', True, True, True),
        )
        for index, (tread, warning, critical, level, breached,
                    warning_breached, critical_breached) in enumerate(cases):
            record = self._create(
                tenant=f'ten_case_{index}', tread=tread, warning=warning,
                critical=critical, tyre_label=f'Example Tyre {index}')
            self.assertEqual(
                (record['alert_level'], record['is_normal'],
                 record['is_warning'], record['is_critical'],
                 record['threshold_breached'], record['warning_breached'],
                 record['critical_breached']),
                (level, level == 'normal', level == 'warning',
                 level == 'critical', breached, warning_breached,
                 critical_breached),
                (index, tread, warning, critical))
            events = self.store.list_history(f'ten_case_{index}')
            expected = (['created', 'alert_raised']
                        if level != 'normal' else ['created'])
            self.assertEqual([row['action'] for row in events], expected)
            if level != 'normal':
                self.assertEqual(events[1]['detail']['alert_level'], level)

    def test_list_filters_pagination_alerts_and_validation(self):
        a = self._create(
            tenant='ten_list', vehicle='Example Truck A', position='FL',
            tyre_label='Tyre A', tread='5', warning='3', critical='2',
            status='fitted', at=T0 + 1)
        b = self._create(
            tenant='ten_list', vehicle='Example Truck A', position='FR',
            tyre_label='Tyre B', tread='3', warning='3', critical='2',
            status='fitted', at=T0 + 2)
        c = self._create(
            tenant='ten_list', vehicle='Example Truck B', position='FL',
            tyre_label='Tyre C', tread='2', warning='3', critical='2',
            status='spare', at=T0 + 3)
        d = self._create(
            tenant='ten_list', vehicle='Example Truck B', position='RL',
            tyre_label='Tyre D', tread='1.5', warning='3', critical=None,
            status='removed', fitted='2026-01-01', removed='2026-02-01',
            at=T0 + 4)
        listed = self.store.list_records('ten_list')
        self.assertEqual(
            [row['tyre_record_id'] for row in listed['items']],
            [d['tyre_record_id'], c['tyre_record_id'], b['tyre_record_id'],
             a['tyre_record_id']])
        self.assertEqual(listed['count'], 4)
        self.assertEqual(set(listed['items'][0]), PUBLIC_FIELDS)
        self.assertEqual(
            self.store.list_records('ten_list', alert_level='normal')['items'][0]
            ['tyre_record_id'], a['tyre_record_id'])
        self.assertEqual(
            self.store.list_records('ten_list', alert_level='warning')['items'][0]
            ['tyre_record_id'], d['tyre_record_id'])
        self.assertEqual(
            self.store.list_records('ten_list', alert_level='critical')['items'][0]
            ['tyre_record_id'], c['tyre_record_id'])
        self.assertEqual(
            self.store.list_records('ten_list', vehicle_label=' example truck a')
            ['count'], 2)
        self.assertEqual(
            self.store.list_records('ten_list', wheel_position_label='fl')
            ['count'], 2)
        self.assertEqual(
            self.store.list_records('ten_list', tyre_label='tyre b')['count'], 1)
        self.assertEqual(
            self.store.list_records('ten_list', status_label='removed')['count'], 1)
        paged = self.store.list_records('ten_list', limit=2, offset=1)
        self.assertEqual(
            [row['tyre_record_id'] for row in paged['items']],
            [c['tyre_record_id'], b['tyre_record_id']])
        alerts = self.store.list_alerts('ten_list')
        self.assertEqual(
            [row['tyre_record_id'] for row in alerts['items']],
            [d['tyre_record_id'], c['tyre_record_id'], b['tyre_record_id']])
        self.assertEqual(alerts['count'], 3)
        warning_alerts = self.store.list_alerts('ten_list', alert_level='warning')
        self.assertEqual(
            [row['tyre_record_id'] for row in warning_alerts['items']],
            [d['tyre_record_id'], b['tyre_record_id']])
        critical_alerts = self.store.list_alerts(
            'ten_list', alert_level='critical', vehicle_label='Example Truck B')
        self.assertEqual(
            [row['tyre_record_id'] for row in critical_alerts['items']],
            [c['tyre_record_id']])
        self.assertEqual(
            self.store.list_alerts('ten_list', limit=1, offset=1)['items'][0]
            ['tyre_record_id'], c['tyre_record_id'])
        self.assertEqual(self.store.list_records('ten_other'), {
            'items': [], 'count': 0})
        for op in (
            lambda: self.store.list_records('ten_list', alert_level='bad'),
            lambda: self.store.list_alerts('ten_list', alert_level='normal'),
            lambda: self.store.list_records('ten_list', status_label='bad'),
            lambda: self.store.list_records('ten_list', limit=0),
            lambda: self.store.list_records('ten_list', limit=501),
            lambda: self.store.list_records('ten_list', offset=-1),
            lambda: self.store.list_alerts('ten_list', offset=100001),
            lambda: self.store.list_records('ten_list', vehicle_label=''),
        ):
            with self.assertRaises(TyreRecordValidationError):
                op()

    def test_rollups_vehicle_position_filters_and_empty(self):
        r1 = self._create(
            tenant='ten_roll', vehicle=' Example Truck A ', position='FL',
            tyre_label='Tyre 1', tread='3.5', tread_unit='mm',
            pressure='110', pressure_unit='kPa', status='fitted',
            fitted='2026-01-01', warning='3', critical='2', at=T0 + 1)
        r2 = self._create(
            tenant='ten_roll', vehicle='Example Truck A', position='FR',
            tyre_label='Tyre 2', tread='2', tread_unit='mm',
            pressure='105', pressure_unit='kPa', status='fitted',
            fitted='2026-01-01', warning='3', critical='2', at=T0 + 2)
        r3 = self._create(
            tenant='ten_roll', vehicle='Example Truck B', position='FL',
            tyre_label='Tyre 3', tread='3', tread_unit='mm',
            pressure='100', pressure_unit='psi', status='spare',
            fitted='2026-01-02', warning='3', critical=None, at=T0 + 3)
        r4 = self._create(
            tenant='ten_roll', vehicle='Example Truck A', position='FL',
            tyre_label='Tyre 4', tread='1.5', tread_unit='mm',
            pressure='115', pressure_unit='kPa', status='removed',
            fitted='2026-01-01', removed='2026-02-01', warning='2',
            critical=None, at=T0 + 4)
        r5 = self._create(
            tenant='ten_roll', vehicle='Example Truck A', position='FR',
            tyre_label='Tyre 5', tread='5', tread_unit='32nds',
            pressure='110', pressure_unit='kPa', status='fitted',
            fitted='2026-01-01', warning='3', critical='2', at=T0 + 5)

        vehicles = self.store.vehicle_rollup('ten_roll')
        self.assertEqual(
            (vehicles['tenant_id'], vehicles['group_by'],
             vehicles['group_count'], vehicles['total_records'],
             vehicles['total_tread_depth'], vehicles['min_tread_depth'],
             vehicles['max_tread_depth'], vehicles['tread_depth_unit_labels'],
             vehicles['pressure_unit_labels'], vehicles['normal_count'],
             vehicles['warning_count'], vehicles['critical_count'],
             vehicles['alert_count'], vehicles['fitted_count'],
             vehicles['spare_count'], vehicles['removed_count']),
            ('ten_roll', 'vehicle', 2, 5, '15', '1.5', '5',
             ['32nds', 'mm'], ['kPa', 'psi'], 2, 2, 1, 3, 3, 1, 1))
        self.assertEqual([row['group_key'] for row in vehicles['groups']],
                         ['example truck a', 'example truck b'])
        self.assertEqual(vehicles['groups'][0], {
            'group_key': 'example truck a',
            'label': 'Example Truck A',
            'record_count': 4,
            'total_tread_depth': '12',
            'min_tread_depth': '1.5',
            'max_tread_depth': '5',
            'tread_depth_unit_labels': ['32nds', 'mm'],
            'pressure_unit_labels': ['kPa'],
            'normal_count': 2,
            'warning_count': 1,
            'critical_count': 1,
            'alert_count': 2,
            'fitted_count': 3,
            'spare_count': 0,
            'removed_count': 1,
        })
        self.assertEqual(vehicles['groups'][1], {
            'group_key': 'example truck b',
            'label': 'Example Truck B',
            'record_count': 1,
            'total_tread_depth': '3',
            'min_tread_depth': '3',
            'max_tread_depth': '3',
            'tread_depth_unit_labels': ['mm'],
            'pressure_unit_labels': ['psi'],
            'normal_count': 0,
            'warning_count': 1,
            'critical_count': 0,
            'alert_count': 1,
            'fitted_count': 0,
            'spare_count': 1,
            'removed_count': 0,
        })
        positions = self.store.position_rollup('ten_roll')
        self.assertEqual(
            (positions['group_by'], positions['group_count'],
             positions['total_records'], positions['total_tread_depth'],
             positions['min_tread_depth'], positions['max_tread_depth']),
            ('position', 2, 5, '15', '1.5', '5'))
        self.assertEqual(
            [(row['group_key'], row['label'], row['record_count'],
              row['total_tread_depth'], row['min_tread_depth'],
              row['max_tread_depth'], row['tread_depth_unit_labels'],
              row['pressure_unit_labels'], row['normal_count'],
              row['warning_count'], row['critical_count'],
              row['fitted_count'], row['spare_count'], row['removed_count'])
             for row in positions['groups']],
            [('fl', 'FL', 3, '8', '1.5', '3.5', ['mm'], ['kPa', 'psi'], 1, 2,
              0, 1, 1, 1),
             ('fr', 'FR', 2, '7', '2', '5', ['32nds', 'mm'], ['kPa'], 1, 0,
              1, 2, 0, 0)])
        self.assertEqual(
            self.store.wheel_position_rollup(
                'ten_roll', alert_level='critical')['total_records'], 1)
        critical = self.store.vehicle_rollup('ten_roll', alert_level='critical')
        self.assertEqual(
            (critical['total_records'], critical['total_tread_depth'],
             critical['min_tread_depth'], critical['max_tread_depth'],
             critical['tread_depth_unit_labels'], critical['normal_count'],
             critical['warning_count'], critical['critical_count'],
             critical['alert_count'], critical['fitted_count'],
             critical['removed_count']),
            (1, '2', '2', '2', ['mm'], 0, 0, 1, 1, 1, 0))
        removed = self.store.position_rollup('ten_roll', status_label='removed')
        self.assertEqual(
            (removed['total_records'], removed['total_tread_depth'],
             removed['min_tread_depth'], removed['max_tread_depth'],
             removed['removed_count'], removed['alert_count']),
            (1, '1.5', '1.5', '1.5', 1, 1))
        empty = self.store.position_rollup('ten_empty')
        self.assertEqual(
            (empty['groups'], empty['group_count'], empty['total_records'],
             empty['total_tread_depth'], empty['min_tread_depth'],
             empty['max_tread_depth'], empty['tread_depth_unit_labels'],
             empty['pressure_unit_labels'], empty['normal_count'],
             empty['warning_count'], empty['critical_count'],
             empty['alert_count'], empty['fitted_count'], empty['spare_count'],
             empty['removed_count']),
            ([], 0, 0, '0', None, None, [], [], 0, 0, 0, 0, 0, 0, 0))
        for op in (
            lambda: self.store.rollup_records('ten_roll', group_by='bad'),
            lambda: self.store.rollup_records('ten_roll', alert_level='bad'),
            lambda: self.store.rollup_records('ten_roll', status_label='bad'),
        ):
            with self.assertRaises(TyreRecordValidationError):
                op()
        # Rollups never mutate or add events: 5 created + 3 alert events.
        self.assertEqual(len(self.store.list_history('ten_roll')), 8)

    def test_history_tenant_isolation_clock_persistence_triggers_and_hygiene(self):
        rec = self._create(
            tenant='ten_iso', vehicle='Example Shared Truck', position='FL',
            tyre_label='Example Shared Tyre', tread='1.5', warning='3',
            critical='2', actor='synthetic@example.invalid')
        other = self._create(
            tenant='ten_iso_b', vehicle='Example Shared Truck', position='FL',
            tyre_label='Example Shared Tyre', tread='5', warning='3',
            critical='2', actor='synthetic-b@example.invalid')
        self.assertNotEqual(rec['tyre_record_id'], other['tyre_record_id'])
        self.assertEqual(self.store.get_record('ten_iso', rec['tyre_record_id']), rec)
        self.assertIsNone(self.store.get_record('ten_iso_b', rec['tyre_record_id']))
        self.assertEqual(self.store.list_records('ten_iso_b')['items'], [other])
        self.assertEqual(self.store.list_alerts('ten_iso_b')['count'], 0)
        self.assertEqual(self.store.vehicle_rollup(
            'ten_iso_b', alert_level='critical')['total_records'], 0)
        self.assertEqual(self.store.list_history('ten_iso_b')[0]['tenant_id'],
                         'ten_iso_b')
        self.assertEqual(self.store.list_history('ten_iso_b', rec['tyre_record_id']),
                         [])
        self.assertEqual(self.store.list_history(
            'ten_iso', rec['tyre_record_id'], action='alert_raised')[0]['action'],
            'alert_raised')
        self.assertEqual(self.store.list_events(
            'ten_iso', rec['tyre_record_id'])[0]['action'], 'created')
        self.assertEqual(self.store.list_audit(
            'ten_iso', action='created')[0]['tyre_record_id'],
            rec['tyre_record_id'])
        self.assertEqual(self.store.tyre_history(
            'ten_iso', rec['tyre_record_id'], limit=1, offset=1)[0]['action'],
            'alert_raised')
        for op in (
            lambda: self.store.list_history('ten_iso', action='bad'),
            lambda: self.store.list_history('ten_iso', 'bad-id'),
            lambda: self.store.list_history('ten_iso', limit=0),
            lambda: self.store.get_record('ten_iso', 'bad-id'),
            lambda: self.store.get_record('ten_iso', 'tyr_' + '0' * 24 + 'x'),
        ):
            with self.assertRaises(TyreRecordValidationError):
                op()

        # Explicit duplicate id conflict same tenant; same id other tenant OK.
        explicit = self._create(
            tenant='ten_exp', record_id='tyr_' + 'a' * 24)
        self.assertEqual(explicit['tyre_record_id'], 'tyr_' + 'a' * 24)
        with self.assertRaises(TyreRecordConflictError) as ctx:
            self._create(tenant='ten_exp', record_id='tyr_' + 'a' * 24)
        self.assertEqual((ctx.exception.status, ctx.exception.code),
                         (409, 'tyre_record_conflict'))
        self.assertEqual(str(ctx.exception), 'Tyre record already exists')
        other_same = self._create(
            tenant='ten_exp_b', record_id='tyr_' + 'a' * 24)
        self.assertEqual(other_same['tyre_record_id'], 'tyr_' + 'a' * 24)

        # Clock formats: aware datetime, ISO string and epoch.
        for index, clock_value in enumerate((
                datetime.fromtimestamp(T0, UTC), _iso(T0), T0)):
            store = PilotTyreRecordRegistry(
                ':memory:', now=lambda v=clock_value: v,
                id_generator=lambda prefix: next(self.ids))
            record = store.create_record(
                f'ten_clock_{index}', vehicle_label='Example Truck',
                wheel_position_label='FL', tyre_label='Example Tyre',
                tread_depth_value='5', tread_depth_unit_label='mm',
                pressure_value='100', pressure_unit_label='kPa',
                status_label='fitted', fitted_date='2026-01-01',
                warning_tread_threshold='3', critical_tread_threshold='2',
                actor='synthetic@example.invalid')
            self.assertEqual(record['created_at'], _iso(T0))
        for bad_now in (lambda: datetime(2026, 1, 1), lambda: 'naive',
                        lambda: 1 / 0, lambda: float('nan')):
            store = PilotTyreRecordRegistry(':memory:', now=bad_now)
            with self.assertRaises(TyreRecordValidationError):
                store.create_record(
                    'ten_badclock', vehicle_label='Example Truck',
                    wheel_position_label='FL', tyre_label='Example Tyre',
                    tread_depth_value='5', tread_depth_unit_label='mm',
                    pressure_value='100', pressure_unit_label='kPa',
                    status_label='fitted', fitted_date='2026-01-01',
                    warning_tread_threshold='3', critical_tread_threshold='2',
                    actor='synthetic@example.invalid')
        bad_at_store = PilotTyreRecordRegistry(':memory:', now=lambda: T0)
        for bad_at in ('not-a-date', '2026-01-01T00:00:00', True, math.inf):
            with self.assertRaises(TyreRecordValidationError):
                bad_at_store.create_record(
                    'ten_badat', vehicle_label='Example Truck',
                    wheel_position_label='FL', tyre_label='Example Tyre',
                    tread_depth_value='5', tread_depth_unit_label='mm',
                    pressure_value='100', pressure_unit_label='kPa',
                    status_label='fitted', fitted_date='2026-01-01',
                    warning_tread_threshold='3', critical_tread_threshold='2',
                    actor='synthetic@example.invalid', at=bad_at)

        # Persistence/reopen, private permissions, schema privacy, triggers.
        raw_path = self.root / 'durable' / 'tyres.sqlite3'
        durable = PilotTyreRecordRegistry(
            raw_path, now=lambda: T0,
            id_generator=lambda prefix: next(self.ids))
        created = durable.create_record(
            'ten_dur', vehicle_label='Example Durable Truck',
            wheel_position_label='FR', tyre_label='Example Durable Tyre',
            tread_depth_value='2.5', tread_depth_unit_label='mm',
            pressure_value='120', pressure_unit_label='kPa',
            status_label='fitted', fitted_date='2026-01-01',
            warning_tread_threshold='3', critical_tread_threshold='2',
            actor='synthetic@example.invalid')
        durable.close()
        self.assertEqual(stat.S_IMODE(raw_path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(raw_path.parent.stat().st_mode), 0o700)
        with sqlite3.connect(raw_path) as db:
            columns = {row[1] for row in db.execute(
                f'PRAGMA table_info({TYRE_RECORDS_TABLE})')}
            event_columns = {row[1] for row in db.execute(
                f'PRAGMA table_info({TYRE_EVENTS_TABLE})')}
            raw_bytes = raw_path.read_bytes()
        self.assertTrue({
            'tyre_record_id', 'vehicle_label', 'vehicle_key',
            'wheel_position_label', 'wheel_position_key', 'tyre_label',
            'tyre_key', 'tread_depth_value', 'tread_depth_unit_label',
            'tread_depth_unit_key', 'pressure_value', 'pressure_unit_label',
            'pressure_unit_key', 'status_label', 'fitted_date',
            'removed_date', 'warning_tread_threshold',
            'critical_tread_threshold', 'alert_level', 'created_at',
            'created_by'} <= columns)
        self.assertIn('detail', event_columns)
        lowered = {column.lower() for column in columns | event_columns}
        for fragment in ('email', 'phone', 'address', 'person', 'name',
                         'customer', 'price', 'cost', 'currency', 'secret',
                         'token', 'password', 'sensor_id', 'device', 'tpms',
                         'authority', 'url'):
            self.assertFalse(any(fragment in column for column in lowered),
                             fragment)
        self.assertNotIn(SECRET_MARKER.encode(), raw_bytes)
        with sqlite3.connect(raw_path) as db:
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(f'DELETE FROM {TYRE_RECORDS_TABLE}')
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    f'UPDATE {TYRE_RECORDS_TABLE} SET tread_depth_value=?'
                    ' WHERE tyre_record_id=?', ('99', created['tyre_record_id']))
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(f'DELETE FROM {TYRE_EVENTS_TABLE}')
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    f'UPDATE {TYRE_EVENTS_TABLE} SET actor=?', ('x',))
        reopened = PilotTyreRecordRegistry(raw_path, now=lambda: T0)
        try:
            self.assertEqual(
                reopened.get_record('ten_dur', created['tyre_record_id']),
                created)
            self.assertEqual(
                [row['action'] for row in reopened.list_history('ten_dur')],
                ['created', 'alert_raised'])
        finally:
            reopened.close()

        # Bad id generator and exhaustion fail closed with fixed errors.
        bad_gen = PilotTyreRecordRegistry(
            ':memory:', now=lambda: T0,
            id_generator=lambda prefix: 'bad_' + '0' * 24)
        with self.assertRaises(TyreRecordValidationError):
            bad_gen.create_record(
                'ten_gen', vehicle_label='Example Truck',
                wheel_position_label='FL', tyre_label='Example Tyre',
                tread_depth_value='5', tread_depth_unit_label='mm',
                pressure_value='100', pressure_unit_label='kPa',
                status_label='fitted', fitted_date='2026-01-01',
                warning_tread_threshold='3', critical_tread_threshold='2',
                actor='synthetic@example.invalid')
        exhausted = PilotTyreRecordRegistry(
            ':memory:', now=lambda: T0,
            id_generator=lambda prefix: 'tyr_' + 'f' * 24)
        exhausted.create_record(
            'ten_ex', vehicle_label='Example Truck', wheel_position_label='FL',
            tyre_label='Example Tyre', tread_depth_value='5',
            tread_depth_unit_label='mm', pressure_value='100',
            pressure_unit_label='kPa', status_label='fitted',
            fitted_date='2026-01-01', warning_tread_threshold='3',
            critical_tread_threshold='2', actor='synthetic@example.invalid')
        with self.assertRaises(TyreRecordStorageError):
            exhausted.create_record(
                'ten_ex', vehicle_label='Example Truck',
                wheel_position_label='FL', tyre_label='Example Tyre Two',
                tread_depth_value='5', tread_depth_unit_label='mm',
                pressure_value='100', pressure_unit_label='kPa',
                status_label='spare', fitted_date='2026-01-01',
                warning_tread_threshold='3', critical_tread_threshold='2',
                actor='synthetic@example.invalid')

        # Pure-stdlib/SQLite imports only; no external hooks or real claims.
        source = Path(tyre.__file__).read_text(encoding='utf-8')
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
        self.assertIn('never talks to a tyre sensor', source)
        self.assertIn('tyre_condition_verified=False', source)


if __name__ == '__main__':
    unittest.main()
