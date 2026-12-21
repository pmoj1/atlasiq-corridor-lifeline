"""A365 focused synthetic tests: pilot tenant storage tank registry backend.

Disposable SQLite, injected clocks, deterministic ids, synthetic sites/actors
and no actual fuel movement, tank measurement, delivery, network, email,
deployment or external calls. Covers tenant-scoped tank records (tank label,
site label, fuel grade allowlist, capacity litres, caller-supplied current
level litres, active/maintenance/decommissioned lifecycle), deterministic
ullage/percent-full calculations, level bounds, caller-supplied low-level
query threshold, strict tenant isolation, append-only history and secret-free
errors for ``corridor_lifeline/pilot_tank_registry.py``.
"""
from datetime import date, datetime, timezone
import json
from pathlib import Path
import socket
import sqlite3
import stat
import tempfile
import unittest
from unittest.mock import patch

from corridor_lifeline import pilot_tank_registry as ptr

UTC = timezone.utc
TENANT_A = 'ten_a365'
TENANT_B = 'ten_b365'
ACTOR = 'synthetic-a365-operator@example.invalid'
ACTOR_B = 'synthetic-a365-supervisor@example.invalid'
SECRET_MARKER = 'SYNTHETIC-A365-SECRET-MARKER-8b4c'
SECRET_TEXT = f'password={SECRET_MARKER}'
TANK = 'Tank 1'
SITE = 'Site North'
CAPACITY = 500000
LEVEL = 185000


class PilotTankRegistryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'tank-registry.sqlite3'
        self.counter = [0]

        def next_id(prefix):
            self.counter[0] += 1
            return prefix + format(self.counter[0], '024x')

        self.clock = [datetime(2026, 8, 1, 9, 0, tzinfo=UTC)]
        self.store = ptr.PilotTankRegistry(
            self.path, now=lambda: self.clock[0],
            id_generator=next_id)
        self.addCleanup(self.store.close)

    def create(self, tenant=TENANT_A, *, tank_label=TANK, site_label=SITE,
               fuel_grade='diesel', capacity=CAPACITY, level=LEVEL,
               actor=ACTOR, at=None):
        return self.store.create_tank(
            tenant, tank_label=tank_label, site_label=site_label,
            fuel_grade=fuel_grade, capacity_litres=capacity,
            current_level_litres=level, actor=actor, at=at)

    @staticmethod
    def snapshot(record):
        return {key: value for key, value in record.items()
                if key != 'audit_events'}

    def test_create_metrics_allowlist_and_input_validation(self):
        self.assertEqual(ptr.compute_tank_metrics(500000, 185000), {
            'capacity_litres': 500000.0,
            'current_level_litres': 185000.0,
            'ullage_litres': 315000.0,
            'percent_full': 37.0,
        })
        self.assertEqual(ptr.compute_tank_metrics(1000, 1000), {
            'capacity_litres': 1000.0,
            'current_level_litres': 1000.0,
            'ullage_litres': 0.0,
            'percent_full': 100.0,
        })
        self.assertEqual(ptr.compute_tank_metrics(1000, 0), {
            'capacity_litres': 1000.0,
            'current_level_litres': 0.0,
            'ullage_litres': 1000.0,
            'percent_full': 0.0,
        })
        self.assertEqual(ptr.compute_tank_metrics(3, 2), {
            'capacity_litres': 3.0,
            'current_level_litres': 2.0,
            'ullage_litres': 1.0,
            'percent_full': 66.666667,
        })
        self.assertEqual(ptr.compute_tank_metrics(1000, 333.333333), {
            'capacity_litres': 1000.0,
            'current_level_litres': 333.333333,
            'ullage_litres': 666.666667,
            'percent_full': 33.333333,
        })
        for capacity, level in (
            (0, 0), (-1, 0), (True, 0), ('1000', 0), (None, 0),
            (float('nan'), 0), (float('inf'), 0), (10 ** 400, 0),
            (ptr.MAX_LITRES + 1, 0), (1000, -1), (1000, True),
            (1000, '0'), (1000, None), (1000, float('nan')),
            (1000, float('inf')), (1000, 10 ** 400),
            (1000, ptr.MAX_LITRES + 1), (1000, 1000.000001),
            (1000, 1001), (SECRET_TEXT, 0), (1000, SECRET_TEXT),
        ):
            with self.subTest(capacity=capacity, level=level):
                with self.assertRaises(ptr.TankValidationError) as caught:
                    ptr.compute_tank_metrics(capacity, level)
                if capacity == 1000 and isinstance(level, (int, float)) \
                        and not isinstance(level, bool) \
                        and level > 1000 and level <= ptr.MAX_LITRES:
                    self.assertEqual(
                        str(caught.exception),
                        'current_level_litres cannot exceed capacity_litres')
                self.assertNotIn(SECRET_MARKER, str(caught.exception))

        created = self.create(
            tank_label='  Tank 1  ', site_label='  Site North  ',
            fuel_grade='DIESEL',
            actor='  synthetic-a365-operator@example.invalid  ')
        self.assertEqual(created['tank_id'], 'tnk_' + '0' * 23 + '1')
        self.assertEqual(created['tenant_id'], TENANT_A)
        self.assertEqual(created['tank_label'], 'Tank 1')
        self.assertEqual(created['site_label'], 'Site North')
        self.assertEqual(created['fuel_grade'], 'diesel')
        self.assertEqual(created['capacity_litres'], 500000.0)
        self.assertEqual(created['current_level_litres'], 185000.0)
        self.assertEqual(created['ullage_litres'], 315000.0)
        self.assertEqual(created['percent_full'], 37.0)
        self.assertEqual(created['status'], 'active')
        self.assertTrue(created['is_active'])
        self.assertFalse(created['is_maintenance'])
        self.assertFalse(created['is_decommissioned'])
        self.assertEqual(created['revision'], 1)
        self.assertEqual(created['created_by'], ACTOR)
        self.assertEqual(created['created_at'], '2026-08-01T09:00:00+00:00')
        self.assertEqual(created['updated_by'], ACTOR)
        self.assertEqual(created['updated_at'], '2026-08-01T09:00:00+00:00')
        self.assertIsNone(created['maintenance_started_by'])
        self.assertIsNone(created['maintenance_started_at'])
        self.assertIsNone(created['maintenance_ended_by'])
        self.assertIsNone(created['maintenance_ended_at'])
        self.assertIsNone(created['decommissioned_by'])
        self.assertIsNone(created['decommissioned_at'])
        self.assertFalse(created['fuel_movement_performed'])
        self.assertEqual(created['external_calls'], 0)
        self.assertEqual(len(created['audit_events']), 1)
        event = created['audit_events'][0]
        self.assertEqual(event['event_id'], 1)
        self.assertEqual(event['tenant_id'], TENANT_A)
        self.assertEqual(event['tank_id'], created['tank_id'])
        self.assertEqual(event['action'], 'created')
        self.assertEqual(event['actor'], ACTOR)
        self.assertEqual(event['at'], '2026-08-01T09:00:00+00:00')
        self.assertEqual(event['detail'], {'after': self.snapshot(created)})
        self.assertEqual(self.store.get_tank(TENANT_A, created['tank_id']),
                         created)
        self.assertEqual(self.store.list_tanks(TENANT_A), [created])
        history = self.store.list_history(TENANT_A)
        self.assertEqual(history, [event])
        self.assertEqual(self.store.list_audit(TENANT_A), history)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertTrue(self.store.get_history(
            TENANT_A, event['event_id']) == event)

        baseline_tanks = self.store.list_tanks(TENANT_A)
        baseline_history = self.store.list_history(TENANT_A)
        with self.assertRaises(ptr.TankConflictError) as caught:
            self.create(tank_label='  tank   1  ', site_label='SITE NORTH')
        self.assertEqual(str(caught.exception),
                         'Tank label already exists for this site in this tenant')
        self.assertEqual(self.store.list_tanks(TENANT_A), baseline_tanks)
        self.assertEqual(self.store.list_history(TENANT_A), baseline_history)
        # Same tank label is allowed at a different site or another tenant.
        other_site = self.create(site_label='Site South')
        self.assertEqual(other_site['tank_label'], 'Tank 1')
        self.assertEqual(other_site['site_label'], 'Site South')
        other_tenant = self.create(TENANT_B, site_label='site north')
        self.assertEqual(other_tenant['tenant_id'], TENANT_B)
        self.assertEqual(other_tenant['tank_label'], 'Tank 1')
        self.assertEqual(len(self.store.list_tanks(TENANT_A)), 2)
        self.assertEqual(len(self.store.list_tanks(TENANT_B)), 1)

        # Default and custom fuel-grade allowlists.
        self.assertEqual(self.store.allowed_fuel_grades,
                         ('avgas', 'diesel', 'jet_a1', 'other', 'petrol'))
        custom_path = Path(self.tmp.name) / 'custom-grades.sqlite3'
        custom = ptr.PilotTankRegistry(
            custom_path,
            allowed_fuel_grades=['Synthetic-Grade-B', 'synthetic-grade-a'],
            now=lambda: datetime(2026, 8, 1, 9, 0, tzinfo=UTC),
            id_generator=lambda prefix: prefix + '1' * 24)
        self.addCleanup(custom.close)
        self.assertEqual(custom.allowed_fuel_grades,
                         ('synthetic-grade-a', 'synthetic-grade-b'))
        custom_tank = custom.create_tank(
            TENANT_A, tank_label='Custom Tank', site_label='Custom Site',
            fuel_grade='SYNTHETIC-GRADE-A', capacity_litres=1000,
            current_level_litres=250, actor=ACTOR)
        self.assertEqual(custom_tank['fuel_grade'], 'synthetic-grade-a')
        with self.assertRaises(ptr.TankFuelGradeNotAllowedError) as caught:
            custom.create_tank(
                TENANT_A, tank_label='Custom Tank 2', site_label='Custom Site',
                fuel_grade='diesel', capacity_litres=1000,
                current_level_litres=0, actor=ACTOR)
        self.assertEqual(str(caught.exception),
                         'Fuel grade is not in the configured allowlist')

        baseline_tanks = self.store.list_tanks(TENANT_A)
        baseline_history = self.store.list_history(TENANT_A)
        for bad_grade in ('unknown', '=bad', 'bad grade', '', '   ',
                          None, 123, 'p' * 65, SECRET_TEXT):
            with self.subTest(grade=bad_grade):
                with self.assertRaises(ptr.TankValidationError) as caught:
                    self.create(tank_label='Bad Grade Tank',
                                site_label='Bad Grade Site',
                                fuel_grade=bad_grade)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_label in ('', '   ', None, 123, 'l' * 161,
                          'bad\nlabel', SECRET_TEXT):
            with self.subTest(tank_label=bad_label):
                with self.assertRaises(ptr.TankValidationError) as caught:
                    self.create(tank_label=bad_label, site_label='Bad Site')
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
            with self.subTest(site_label=bad_label):
                with self.assertRaises(ptr.TankValidationError) as caught:
                    self.create(tank_label='Bad Label Tank', site_label=bad_label)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_tenant in (None, '', ' ten', 'ten ', 'ten a', 'ten\x00',
                           't' * 201, 123):
            with self.assertRaises(ptr.TankValidationError):
                self.create(tenant=bad_tenant, tank_label='Bad Tenant Tank',
                            site_label='Bad Tenant Site')
        for bad_actor in ('', '   ', 123, 'a' * 255, 'bad\nactor',
                          SECRET_TEXT):
            with self.subTest(actor=bad_actor):
                with self.assertRaises(ptr.TankValidationError) as caught:
                    self.create(tank_label='Bad Actor Tank',
                                site_label='Bad Actor Site', actor=bad_actor)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_at in (True, 'not-a-date', datetime(2026, 8, 1),
                       float('nan'), SECRET_TEXT):
            with self.assertRaises(ptr.TankValidationError) as caught:
                self.create(tank_label='Bad At Tank', site_label='Bad At Site',
                            at=bad_at)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_cap, bad_level in ((0, 0), (-1, 0), (1000, -1),
                                   (1000, 1001), (float('nan'), 0),
                                   (SECRET_TEXT, 0), (1000, SECRET_TEXT)):
            with self.assertRaises(ptr.TankValidationError) as caught:
                self.create(tank_label='Bad Metric Tank',
                            site_label='Bad Metric Site',
                            capacity=bad_cap, level=bad_level)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(self.store.list_tanks(TENANT_A), baseline_tanks)
        self.assertEqual(self.store.list_history(TENANT_A), baseline_history)

    def test_update_metrics_uniqueness_level_bounds_and_noop(self):
        first = self.create(tank_label='Tank1', site_label='Site North',
                            capacity=500000, level=185000)
        second = self.create(tank_label='Tank2', site_label='Site North',
                             capacity=100000, level=80000, fuel_grade='petrol')
        third = self.create(tank_label='Tank1', site_label='Site South',
                            capacity=20000, level=5000, fuel_grade='avgas')

        full = self.store.update_tank(
            TENANT_A, first['tank_id'], actor=ACTOR_B,
            current_level_litres=500000, reason='Synthetic fill',
            at='2026-08-01T10:00:00Z')
        self.assertEqual(full['current_level_litres'], 500000.0)
        self.assertEqual(full['ullage_litres'], 0.0)
        self.assertEqual(full['percent_full'], 100.0)
        self.assertEqual(full['revision'], 2)
        self.assertEqual(full['created_by'], ACTOR)
        self.assertEqual(full['updated_by'], ACTOR_B)
        self.assertEqual(full['updated_at'], '2026-08-01T10:00:00+00:00')
        self.assertEqual([e['action'] for e in full['audit_events']],
                         ['created', 'updated'])
        self.assertEqual(full['audit_events'][1]['detail'], {
            'before': self.snapshot(first),
            'after': self.snapshot(full),
            'changes': {
                'current_level_litres': {'from': 185000.0, 'to': 500000.0}},
            'reason': 'Synthetic fill',
            'revision': 2,
        })
        self.assertEqual(self.store.get_tank(TENANT_A, first['tank_id']), full)

        empty = self.store.update_tank(
            TENANT_A, first['tank_id'], actor=ACTOR,
            current_level_litres=0, at='2026-08-01T10:05:00Z')
        self.assertEqual(empty['ullage_litres'], 500000.0)
        self.assertEqual(empty['percent_full'], 0.0)
        self.assertEqual(empty['revision'], 3)
        cap_up = self.store.update_tank(
            TENANT_A, first['tank_id'], actor=ACTOR,
            capacity_litres=600000, at='2026-08-01T10:10:00Z')
        self.assertEqual(cap_up['capacity_litres'], 600000.0)
        self.assertEqual(cap_up['ullage_litres'], 600000.0)
        self.assertEqual(cap_up['revision'], 4)
        cap_down = self.store.update_tank(
            TENANT_A, first['tank_id'], actor=ACTOR,
            capacity_litres=100000, at='2026-08-01T10:15:00Z')
        self.assertEqual(cap_down['capacity_litres'], 100000.0)
        self.assertEqual(cap_down['revision'], 5)
        grade = self.store.update_tank(
            TENANT_A, first['tank_id'], actor=ACTOR,
            fuel_grade='PETROL', at='2026-08-01T10:20:00Z')
        self.assertEqual(grade['fuel_grade'], 'petrol')
        self.assertEqual(grade['revision'], 6)

        combined = self.store.update_tank(
            TENANT_A, first['tank_id'], actor=ACTOR_B,
            tank_label='Tank One Renamed', site_label='Site North Renamed',
            capacity_litres=120000, current_level_litres=60000,
            reason='Synthetic rename and level', at='2026-08-01T10:30:00Z')
        self.assertEqual(combined['tank_label'], 'Tank One Renamed')
        self.assertEqual(combined['site_label'], 'Site North Renamed')
        self.assertEqual(combined['fuel_grade'], 'petrol')
        self.assertEqual(combined['capacity_litres'], 120000.0)
        self.assertEqual(combined['current_level_litres'], 60000.0)
        self.assertEqual(combined['ullage_litres'], 60000.0)
        self.assertEqual(combined['percent_full'], 50.0)
        self.assertEqual(combined['revision'], 7)
        self.assertEqual(combined['audit_events'][-1]['detail']['changes'], {
            'tank_label': {'from': 'Tank1', 'to': 'Tank One Renamed'},
            'site_label': {'from': 'Site North', 'to': 'Site North Renamed'},
            'capacity_litres': {'from': 100000.0, 'to': 120000.0},
            'current_level_litres': {'from': 0.0, 'to': 60000.0},
        })
        self.assertEqual(combined['audit_events'][-1]['detail']['reason'],
                         'Synthetic rename and level')
        reverted_site = self.store.update_tank(
            TENANT_A, first['tank_id'], actor=ACTOR,
            site_label='Site North', at='2026-08-01T10:35:00Z')
        self.assertEqual(reverted_site['site_label'], 'Site North')
        self.assertEqual(reverted_site['revision'], 8)
        self.assertEqual(self.store.get_tank(TENANT_A, second['tank_id']),
                         second)
        self.assertEqual(self.store.get_tank(TENANT_A, third['tank_id']),
                         third)

        before = self.store.get_tank(TENANT_A, first['tank_id'])
        history_before = self.store.list_history(TENANT_A)
        with self.assertRaises(ptr.TankValidationError) as caught:
            self.store.update_tank(
                TENANT_A, first['tank_id'], actor=ACTOR,
                current_level_litres=120000.01)
        self.assertEqual(
            str(caught.exception),
            'current_level_litres cannot exceed capacity_litres')
        with self.assertRaises(ptr.TankValidationError) as caught:
            self.store.update_tank(
                TENANT_A, first['tank_id'], actor=ACTOR,
                capacity_litres=59999.99)
        self.assertEqual(
            str(caught.exception),
            'current_level_litres cannot exceed capacity_litres')
        for kwargs in (
            {'current_level_litres': -1}, {'capacity_litres': 0},
            {'capacity_litres': '120000'}, {'current_level_litres': float('nan')},
            {'fuel_grade': 'unknown'}, {'fuel_grade': SECRET_TEXT},
            {'fuel_grade': '=bad'}, {'tank_label': ''},
            {'site_label': '   '}, {'tank_label': SECRET_TEXT},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ptr.TankValidationError) as caught:
                    self.store.update_tank(
                        TENANT_A, first['tank_id'], actor=ACTOR, **kwargs)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_actor in ('', '   ', 123, 'a' * 255, 'bad\nactor',
                          SECRET_TEXT):
            with self.assertRaises(ptr.TankValidationError) as caught:
                self.store.update_tank(
                    TENANT_A, first['tank_id'], actor=bad_actor,
                    current_level_litres=1)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_reason in (123, 'bad\nreason', SECRET_TEXT, 'r' * 501):
            with self.assertRaises(ptr.TankValidationError) as caught:
                self.store.update_tank(
                    TENANT_A, first['tank_id'], actor=ACTOR,
                    current_level_litres=1, reason=bad_reason)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_at in ('bad', datetime(2026, 8, 1), float('nan'), True,
                       SECRET_TEXT):
            with self.assertRaises(ptr.TankValidationError) as caught:
                self.store.update_tank(
                    TENANT_A, first['tank_id'], actor=ACTOR,
                    current_level_litres=1, at=bad_at)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))

        # Duplicate tenant/site/tank label on rename/move is rejected.
        with self.assertRaises(ptr.TankConflictError) as caught:
            self.store.update_tank(
                TENANT_A, first['tank_id'], actor=ACTOR,
                tank_label=' tank2 ')
        self.assertEqual(str(caught.exception),
                         'Tank label already exists for this site in this tenant')
        with self.assertRaises(ptr.TankConflictError):
            self.store.update_tank(
                TENANT_A, third['tank_id'], actor=ACTOR,
                tank_label=' tank2 ', site_label='site north')

        # No-op/empty updates and invalid ids are rejected without mutation.
        with self.assertRaises(ptr.TankValidationError) as caught:
            self.store.update_tank(TENANT_A, first['tank_id'], actor=ACTOR)
        self.assertEqual(str(caught.exception),
                         'Tank update must change at least one field')
        with self.assertRaises(ptr.TankValidationError) as caught:
            self.store.update_tank(
                TENANT_A, first['tank_id'], actor=ACTOR,
                tank_label=before['tank_label'], site_label=before['site_label'],
                fuel_grade=before['fuel_grade'],
                capacity_litres=before['capacity_litres'],
                current_level_litres=before['current_level_litres'])
        self.assertEqual(str(caught.exception),
                         'Tank update must change at least one field')
        missing = 'tnk_' + 'f' * 24
        with self.assertRaises(ptr.TankNotFoundError) as caught:
            self.store.update_tank(
                TENANT_A, missing, actor=ACTOR, current_level_litres=1)
        self.assertEqual(str(caught.exception), 'Tank not found')
        with self.assertRaises(ptr.TankValidationError):
            self.store.update_tank(
                TENANT_A, 'bad tank id', actor=ACTOR,
                current_level_litres=1)
        self.assertEqual(self.store.get_tank(TENANT_A, first['tank_id']),
                         before)
        self.assertEqual(self.store.list_history(TENANT_A), history_before)
        # Moving a tank to another site is allowed when its label is free there.
        moved = self.store.update_tank(
            TENANT_A, second['tank_id'], actor=ACTOR,
            site_label='Site South', at='2026-08-01T10:40:00Z')
        self.assertEqual(moved['site_label'], 'Site South')
        self.assertEqual(moved['revision'], 2)

    def test_lifecycle_maintenance_decommission_and_low_level_query(self):
        tank_a = self.create(tank_label='Tank A', site_label='Site North',
                             capacity=1000, level=100)
        tank_b = self.create(tank_label='Tank B', site_label='Site North',
                             capacity=1000, level=500, fuel_grade='petrol')
        tank_c = self.create(tank_label='Tank C', site_label='Site South',
                             capacity=2000, level=100)

        maintenance = self.store.start_maintenance(
            TENANT_A, tank_a['tank_id'], actor=ACTOR_B,
            reason='Synthetic pump service', at='2026-08-01T10:00:00Z')
        self.assertEqual(maintenance['status'], 'maintenance')
        self.assertTrue(maintenance['is_maintenance'])
        self.assertFalse(maintenance['is_active'])
        self.assertEqual(maintenance['revision'], 2)
        self.assertEqual(maintenance['maintenance_started_by'], ACTOR_B)
        self.assertEqual(maintenance['maintenance_started_at'],
                         '2026-08-01T10:00:00+00:00')
        self.assertIsNone(maintenance['maintenance_ended_by'])
        self.assertIsNone(maintenance['maintenance_ended_at'])
        self.assertEqual([e['action'] for e in maintenance['audit_events']],
                         ['created', 'maintenance_started'])
        self.assertEqual(maintenance['audit_events'][1]['detail'], {
            'before': self.snapshot(tank_a),
            'after': self.snapshot(maintenance),
            'reason': 'Synthetic pump service',
            'revision': 2,
        })
        before = self.store.get_tank(TENANT_A, tank_a['tank_id'])
        history_before = self.store.list_history(TENANT_A)
        with self.assertRaises(ptr.TankConflictError) as caught:
            self.store.start_maintenance(
                TENANT_A, tank_a['tank_id'], actor=ACTOR)
        self.assertEqual(str(caught.exception), 'Tank is already in maintenance')
        self.assertEqual(self.store.get_tank(TENANT_A, tank_a['tank_id']), before)
        self.assertEqual(self.store.list_history(TENANT_A), history_before)

        serviced = self.store.update_tank(
            TENANT_A, tank_a['tank_id'], actor=ACTOR,
            current_level_litres=200, reason='Synthetic service level check',
            at='2026-08-01T10:05:00Z')
        self.assertEqual(serviced['status'], 'maintenance')
        self.assertEqual(serviced['revision'], 3)
        self.assertEqual(serviced['percent_full'], 20.0)
        returned = self.store.end_maintenance(
            TENANT_A, tank_a['tank_id'], actor=ACTOR,
            reason='Synthetic service complete', at='2026-08-01T11:00:00Z')
        self.assertEqual(returned['status'], 'active')
        self.assertTrue(returned['is_active'])
        self.assertEqual(returned['revision'], 4)
        self.assertEqual(returned['maintenance_ended_by'], ACTOR)
        self.assertEqual(returned['maintenance_ended_at'],
                         '2026-08-01T11:00:00+00:00')
        self.assertEqual(returned['maintenance_started_by'], ACTOR_B)
        self.assertEqual([e['action'] for e in returned['audit_events']], [
            'created', 'maintenance_started', 'updated', 'maintenance_ended'])
        returned_before = self.store.get_tank(TENANT_A, tank_a['tank_id'])
        returned_history = self.store.list_history(TENANT_A)
        with self.assertRaises(ptr.TankConflictError) as caught:
            self.store.end_maintenance(
                TENANT_A, tank_a['tank_id'], actor=ACTOR)
        self.assertEqual(str(caught.exception), 'Tank is already active')
        self.assertEqual(self.store.get_tank(TENANT_A, tank_a['tank_id']),
                         returned_before)
        self.assertEqual(self.store.list_history(TENANT_A), returned_history)

        retired = self.store.decommission_tank(
            TENANT_A, tank_a['tank_id'], actor=ACTOR_B,
            reason='Synthetic end of life', at='2026-08-01T12:00:00Z')
        self.assertEqual(retired['status'], 'decommissioned')
        self.assertTrue(retired['is_decommissioned'])
        self.assertFalse(retired['is_active'])
        self.assertEqual(retired['revision'], 5)
        self.assertEqual(retired['decommissioned_by'], ACTOR_B)
        self.assertEqual(retired['decommissioned_at'],
                         '2026-08-01T12:00:00+00:00')
        self.assertEqual([e['action'] for e in retired['audit_events']], [
            'created', 'maintenance_started', 'updated', 'maintenance_ended',
            'decommissioned'])
        retired_before = self.store.get_tank(TENANT_A, tank_a['tank_id'])
        retired_history = self.store.list_history(TENANT_A)
        with self.assertRaises(ptr.TankConflictError) as caught:
            self.store.decommission_tank(
                TENANT_A, tank_a['tank_id'], actor=ACTOR_B)
        self.assertEqual(str(caught.exception), 'Tank is already decommissioned')
        with self.assertRaises(ptr.TankStateError) as caught:
            self.store.update_tank(
                TENANT_A, tank_a['tank_id'], actor=ACTOR,
                current_level_litres=0)
        self.assertEqual(str(caught.exception),
                         'Decommissioned tank cannot be updated')
        with self.assertRaises(ptr.TankStateError) as caught:
            self.store.start_maintenance(
                TENANT_A, tank_a['tank_id'], actor=ACTOR)
        self.assertEqual(str(caught.exception),
                         'Decommissioned tank cannot enter maintenance')
        with self.assertRaises(ptr.TankStateError) as caught:
            self.store.end_maintenance(
                TENANT_A, tank_a['tank_id'], actor=ACTOR)
        self.assertEqual(str(caught.exception),
                         'Decommissioned tank cannot return to service')
        self.assertEqual(self.store.get_tank(TENANT_A, tank_a['tank_id']),
                         retired_before)
        self.assertEqual(self.store.list_history(TENANT_A), retired_history)

        direct = self.store.decommission_tank(
            TENANT_A, tank_b['tank_id'], actor=ACTOR,
            at='2026-08-01T12:05:00Z')
        self.assertEqual(direct['status'], 'decommissioned')
        self.assertEqual(direct['revision'], 2)
        self.assertEqual([e['action'] for e in direct['audit_events']],
                         ['created', 'decommissioned'])
        self.store.start_maintenance(
            TENANT_A, tank_c['tank_id'], actor=ACTOR_B,
            at='2026-08-01T12:10:00Z')
        retired_maintenance = self.store.decommission_tank(
            TENANT_A, tank_c['tank_id'], actor=ACTOR,
            at='2026-08-01T12:15:00Z')
        self.assertEqual(retired_maintenance['status'], 'decommissioned')
        self.assertEqual(retired_maintenance['revision'], 3)
        self.assertEqual(
            [e['action'] for e in retired_maintenance['audit_events']],
            ['created', 'maintenance_started', 'decommissioned'])
        self.assertFalse(hasattr(self.store, 'delete_tank'))

        # Caller-supplied low-level threshold query is inclusive and ordered.
        low1 = self.create(tank_label='Low 1', site_label='Low Site',
                           capacity=1000, level=100)
        low2 = self.create(tank_label='Low 2', site_label='Low Site',
                           capacity=1000, level=250, fuel_grade='petrol')
        low3 = self.create(tank_label='Low 3', site_label='Low Site',
                           capacity=1000, level=250)
        low4 = self.create(tank_label='Low 4', site_label='Low Site',
                           capacity=1000, level=500)
        low5 = self.create(tank_label='Low 5', site_label='Low Site',
                           capacity=1000, level=0)
        low = self.store.list_low_level_tanks(
            TENANT_A, threshold_litres=250)
        low_ids = [item['tank_id'] for item in low if
                   item['site_label'] == 'Low Site']
        expected_low_ids = [
            low5['tank_id'], low1['tank_id'],
            *[record['tank_id'] for record in sorted(
                [low2, low3], key=lambda item: (item['current_level_litres'],
                                                 item['tank_id']))],
        ]
        self.assertEqual(low_ids, expected_low_ids)
        self.assertTrue(all(item['current_level_litres'] <= 250
                            for item in low))
        self.assertEqual(
            [item['tank_id'] for item in self.store.list_low_level_tanks(
                TENANT_A, threshold_litres=0)], [low5['tank_id']])
        self.assertEqual(
            [item['tank_id'] for item in self.store.list_low_level_tanks(
                TENANT_A, threshold_litres=100,
                site_label='  low   site  ')],
            [low5['tank_id'], low1['tank_id']])
        self.assertEqual(len(self.store.list_low_level_tanks(
            TENANT_A, threshold_litres=ptr.MAX_LITRES)), 8)
        self.assertEqual(
            [item['tank_id'] for item in self.store.list_low_level_tanks(
                TENANT_A, threshold_litres=250, site_label='Low Site',
                limit=2)],
            [low5['tank_id'], low1['tank_id']])
        self.assertEqual(
            [item['tank_id'] for item in self.store.list_low_level_tanks(
                TENANT_A, threshold_litres=250, site_label='Low Site',
                limit=2, offset=1)],
            [low1['tank_id'], expected_low_ids[2]])
        self.assertEqual(
            [item['tank_id'] for item in self.store.list_low_level_tanks(
                TENANT_A, threshold_litres=250, site_label='Low Site',
                limit=0)],
            [low5['tank_id']])
        self.assertEqual(self.store.list_low_level_tanks(
            TENANT_A, threshold_litres=250, offset=999), [])
        self.store.start_maintenance(
            TENANT_A, low3['tank_id'], actor=ACTOR,
            at='2026-08-01T13:00:00Z')
        self.assertEqual(
            [item['tank_id'] for item in self.store.list_low_level_tanks(
                TENANT_A, threshold_litres=250, status='maintenance')],
            [low3['tank_id']])
        active_low = self.store.list_low_level_tanks(
            TENANT_A, threshold_litres=250, site_label='Low Site',
            status='active')
        self.assertEqual([item['tank_id'] for item in active_low],
                         [low5['tank_id'], low1['tank_id'],
                          expected_low_ids[2]])
        for record in low:
            self.assertFalse(record['fuel_movement_performed'])
            self.assertEqual(record['external_calls'], 0)
        for bad_threshold in (-1, True, '100', None, float('nan'),
                              float('inf'), 10 ** 400,
                              ptr.MAX_LITRES + 1, SECRET_TEXT):
            with self.subTest(threshold=bad_threshold):
                with self.assertRaises(ptr.TankValidationError) as caught:
                    self.store.list_low_level_tanks(
                        TENANT_A, threshold_litres=bad_threshold)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_status in ('open', 'ACTIVE', '', 1):
            with self.assertRaises(ptr.TankValidationError):
                self.store.list_low_level_tanks(
                    TENANT_A, threshold_litres=250, status=bad_status)
        with self.assertRaises(ptr.TankValidationError) as caught:
            self.store.list_low_level_tanks(
                TENANT_A, threshold_litres=250, site_label=SECRET_TEXT)
        self.assertNotIn(SECRET_MARKER, str(caught.exception))

    def test_strict_tenant_isolation_same_ids_filters_and_history(self):
        isolated_path = Path(self.tmp.name) / 'tenant-isolation.sqlite3'
        ids = iter([
            'tnk_' + 'a' * 24,  # tenant A first
            'tnk_' + 'a' * 24,  # tenant B same id independent
            'tnk_' + 'b' * 24,  # tenant A second
            'tnk_' + 'c' * 24,  # tenant B second (foreign-only for A)
        ])
        store = ptr.PilotTankRegistry(
            isolated_path, now=lambda: datetime(2026, 8, 1, 9, 0, tzinfo=UTC),
            id_generator=lambda prefix: next(ids))
        self.addCleanup(store.close)
        a_first = store.create_tank(
            TENANT_A, tank_label='Tank1', site_label='Site Shared',
            fuel_grade='diesel', capacity_litres=1000,
            current_level_litres=100, actor=ACTOR)
        b_first = store.create_tank(
            TENANT_B, tank_label='Tank1', site_label='Site Shared',
            fuel_grade='diesel', capacity_litres=2000,
            current_level_litres=200, actor=ACTOR_B)
        a_second = store.create_tank(
            TENANT_A, tank_label='Tank2', site_label='Site Shared',
            fuel_grade='petrol', capacity_litres=1000,
            current_level_litres=300, actor=ACTOR)
        b_second = store.create_tank(
            TENANT_B, tank_label='Tank2', site_label='Site B Only',
            fuel_grade='diesel', capacity_litres=1000,
            current_level_litres=400, actor=ACTOR_B)
        self.assertEqual(a_first['tank_id'], b_first['tank_id'])
        self.assertEqual(
            [item['tank_id'] for item in store.list_tanks(TENANT_A)],
            [a_first['tank_id'], a_second['tank_id']])
        self.assertEqual(
            [item['tank_id'] for item in store.list_tanks(TENANT_B)],
            [b_second['tank_id'], b_first['tank_id']])
        self.assertEqual(
            [item['tank_id'] for item in store.list_tanks(
                TENANT_A, site_label='  SITE   SHARED  ')],
            [a_first['tank_id'], a_second['tank_id']])
        self.assertEqual(
            [item['tank_id'] for item in store.list_tanks(
                TENANT_A, fuel_grade='DIESEL')], [a_first['tank_id']])
        self.assertEqual(
            [item['tank_id'] for item in store.list_tanks(
                TENANT_B, fuel_grade='diesel')],
            [b_second['tank_id'], b_first['tank_id']])
        self.assertEqual(len(store.list_tanks(TENANT_A, status='active')), 2)
        self.assertEqual(store.list_tanks(TENANT_A, status='maintenance'), [])
        self.assertEqual(store.list_tanks(TENANT_A, limit=1),
                         [store.get_tank(TENANT_A, a_first['tank_id'])])
        self.assertEqual(
            store.list_tanks(TENANT_A, limit=1, offset=1),
            [store.get_tank(TENANT_A, a_second['tank_id'])])
        self.assertEqual(
            store.list_tanks(TENANT_A, limit=0),
            [store.get_tank(TENANT_A, a_first['tank_id'])])
        self.assertEqual(store.list_tanks(TENANT_A, offset=999), [])
        for bad_status in ('archived', 'ACTIVE', '', 1, None):
            if bad_status is None:
                continue
            with self.assertRaises(ptr.TankValidationError):
                store.list_tanks(TENANT_A, status=bad_status)
        with self.assertRaises(ptr.TankFuelGradeNotAllowedError):
            store.list_tanks(TENANT_A, fuel_grade='unknown')
        with self.assertRaises(ptr.TankValidationError) as caught:
            store.list_tanks(TENANT_A, fuel_grade=SECRET_TEXT)
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        with self.assertRaises(ptr.TankValidationError):
            store.list_tanks(TENANT_A, site_label='   ')

        # Caller threshold query is tenant-isolated and inclusive.
        self.assertEqual(
            [item['tank_id'] for item in store.list_low_level_tanks(
                TENANT_A, threshold_litres=150)], [a_first['tank_id']])
        self.assertEqual(
            store.list_low_level_tanks(TENANT_B, threshold_litres=150), [])
        self.assertEqual(
            [item['tank_id'] for item in store.list_low_level_tanks(
                TENANT_B, threshold_litres=200)], [b_first['tank_id']])

        # Same id/site/tank label across tenants is independent on mutation.
        updated_a = store.update_tank(
            TENANT_A, a_first['tank_id'], actor=ACTOR_B,
            current_level_litres=150, at='2026-08-01T09:10:00Z')
        self.assertEqual(updated_a['current_level_litres'], 150.0)
        self.assertEqual(store.get_tank(TENANT_B, b_first['tank_id']), b_first)
        b_maint = store.start_maintenance(
            TENANT_B, b_first['tank_id'], actor=ACTOR,
            at='2026-08-01T09:15:00Z')
        self.assertEqual(b_maint['status'], 'maintenance')
        self.assertEqual(store.get_tank(TENANT_A, a_first['tank_id']),
                         updated_a)
        self.assertEqual(store.get_tank(TENANT_A, b_second['tank_id']), None)
        self.assertEqual(store.get_tank(TENANT_B, a_second['tank_id']), None)
        missing_id = 'tnk_' + 'f' * 24

        # Foreign and missing ids are generic identical not-found, no writes.
        for tenant, target in ((TENANT_A, b_second['tank_id']),
                               (TENANT_A, missing_id),
                               (TENANT_B, a_second['tank_id'])):
            with self.subTest(tenant=tenant, target=target):
                tanks_a = store.list_tanks(TENANT_A)
                tanks_b = store.list_tanks(TENANT_B)
                history_a = store.list_history(TENANT_A)
                history_b = store.list_history(TENANT_B)
                with self.assertRaises(ptr.TankNotFoundError) as caught:
                    store.update_tank(
                        tenant, target, actor=ACTOR, current_level_litres=1)
                self.assertEqual(str(caught.exception), 'Tank not found')
                self.assertEqual(caught.exception.status, 404)
                self.assertEqual(caught.exception.code, 'tank_not_found')
                with self.assertRaises(ptr.TankNotFoundError):
                    store.start_maintenance(tenant, target, actor=ACTOR)
                with self.assertRaises(ptr.TankNotFoundError):
                    store.end_maintenance(tenant, target, actor=ACTOR)
                with self.assertRaises(ptr.TankNotFoundError):
                    store.decommission_tank(
                        tenant, target, actor=ACTOR, reason='No apply')
                self.assertEqual(store.list_tanks(TENANT_A), tanks_a)
                self.assertEqual(store.list_tanks(TENANT_B), tanks_b)
                self.assertEqual(store.list_history(TENANT_A), history_a)
                self.assertEqual(store.list_history(TENANT_B), history_b)

        # Histories are tenant-isolated despite shared tank ids/global event ids.
        events_a = store.list_history(TENANT_A)
        events_b = store.list_history(TENANT_B)
        self.assertEqual(len(events_a), 3)
        self.assertEqual(len(events_b), 3)
        shared_a = store.list_history(
            TENANT_A, tank_id=b_first['tank_id'])
        shared_b = store.list_history(
            TENANT_B, tank_id=b_first['tank_id'])
        self.assertEqual(len(shared_a), 2)
        self.assertEqual(len(shared_b), 2)
        self.assertTrue(all(e['tenant_id'] == TENANT_A for e in shared_a))
        self.assertTrue(all(e['tenant_id'] == TENANT_B for e in shared_b))
        self.assertEqual(store.list_history(
            TENANT_A, tank_id=b_second['tank_id']), [])
        self.assertIsNone(store.get_history(
            TENANT_A, events_b[-1]['event_id']))
        self.assertIsNone(store.get_history(
            TENANT_B, events_a[-1]['event_id']))
        self.assertEqual(store.list_history(TENANT_A, limit=1), events_a[:1])
        self.assertEqual(store.list_history(TENANT_A, limit=1, offset=1),
                         events_a[1:2])
        self.assertEqual(store.list_history(TENANT_A, limit=0), events_a[:1])
        self.assertEqual(store.list_history(TENANT_A, offset=999), [])
        self.assertEqual(store.list_audit(TENANT_A), events_a)
        self.assertEqual(store.get_history(TENANT_A, events_a[0]['event_id']),
                         events_a[0])
        self.assertIsNone(store.get_history(TENANT_B, 999999))
        for bad_event_id in (0, -1, True, '1', 1.0, None):
            with self.assertRaises(ptr.TankValidationError):
                store.get_history(TENANT_A, bad_event_id)
        for bad_tank_id in ('bad', '', ' tnk_' + 'a' * 24,
                            'tnk_' + 'G' * 24, 123, SECRET_TEXT):
            with self.assertRaises(ptr.TankValidationError) as caught:
                store.get_tank(TENANT_A, bad_tank_id)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))

    def test_history_persistence_reopen_and_sqlite_triggers(self):
        created = self.create(tank_label='Tank History',
                              site_label='Site History')
        updated = self.store.update_tank(
            TENANT_A, created['tank_id'], actor=ACTOR_B,
            current_level_litres=200000, reason='Synthetic level update',
            at='2026-08-01T10:00:00Z')
        maintenance = self.store.start_maintenance(
            TENANT_A, created['tank_id'], actor=ACTOR,
            reason='Synthetic maintenance', at='2026-08-01T11:00:00Z')
        returned = self.store.end_maintenance(
            TENANT_A, created['tank_id'], actor=ACTOR_B,
            reason='Synthetic complete', at='2026-08-01T12:00:00Z')
        retired = self.store.decommission_tank(
            TENANT_A, created['tank_id'], actor=ACTOR,
            reason='Synthetic retirement', at='2026-08-01T13:00:00Z')
        history = self.store.list_history(TENANT_A)
        self.assertEqual([e['action'] for e in history], [
            'created', 'updated', 'maintenance_started', 'maintenance_ended',
            'decommissioned'])
        self.assertEqual(history[0]['detail'], {'after': self.snapshot(created)})
        self.assertEqual(history[1]['detail'], {
            'before': self.snapshot(created),
            'after': self.snapshot(updated),
            'changes': {
                'current_level_litres': {'from': 185000.0, 'to': 200000.0}},
            'reason': 'Synthetic level update',
            'revision': 2,
        })
        self.assertEqual(history[2]['detail'], {
            'before': self.snapshot(updated),
            'after': self.snapshot(maintenance),
            'reason': 'Synthetic maintenance',
            'revision': 3,
        })
        self.assertEqual(history[3]['detail'], {
            'before': self.snapshot(maintenance),
            'after': self.snapshot(returned),
            'reason': 'Synthetic complete',
            'revision': 4,
        })
        self.assertEqual(history[4]['detail'], {
            'before': self.snapshot(returned),
            'after': self.snapshot(retired),
            'reason': 'Synthetic retirement',
            'revision': 5,
        })
        self.assertEqual(retired['status'], 'decommissioned')
        self.assertEqual(retired['percent_full'], 40.0)
        self.assertEqual(retired['ullage_litres'], 300000.0)
        self.assertEqual(self.store.get_tank(TENANT_A, created['tank_id']),
                         retired)
        self.assertEqual(self.store.list_history(
            TENANT_A, tank_id=created['tank_id']), history)
        self.assertEqual(self.store.list_audit(
            TENANT_A, tank_id=created['tank_id']), history)
        self.assertEqual(self.store.list_history(TENANT_A, limit=2, offset=1),
                         history[1:3])
        self.assertEqual(self.store.list_history(TENANT_A, limit=0), history[:1])
        self.assertEqual(self.store.list_history(TENANT_A, offset=999), [])
        self.assertEqual(
            self.store.get_history(TENANT_A, history[-1]['event_id']),
            history[-1])
        self.assertIsNone(
            self.store.get_history(TENANT_B, history[-1]['event_id']))
        self.assertIsNone(self.store.get_history(TENANT_A, 999999))
        self.store.close()

        reopened = ptr.PilotTankRegistry(
            self.path, now=lambda: datetime(2026, 8, 1, 15, 0, tzinfo=UTC))
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.get_tank(TENANT_A, created['tank_id']),
                         retired)
        self.assertEqual(reopened.list_tanks(TENANT_A), [retired])
        self.assertEqual(reopened.list_history(TENANT_A), history)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)

        raw = reopened.create_tank(
            TENANT_A, tank_label='Raw Active Tank', site_label='Raw Site',
            fuel_grade='diesel', capacity_litres=1000,
            current_level_litres=500, actor=ACTOR,
            at='2026-08-01T14:00:00Z')
        state_before = reopened.list_tanks(TENANT_A)
        history_before = reopened.list_history(TENANT_A)
        with sqlite3.connect(self.path) as db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(f'DELETE FROM {ptr.TANKS_TABLE}')
            for column, value in (
                ('tenant_id', 'tampered'),
                ('tank_id', 'tnk_' + 'e' * 24),
                ('created_by', 'tampered'),
                ('created_at', 1.0),
            ):
                with self.assertRaises(sqlite3.IntegrityError):
                    db.execute(
                        f'UPDATE {ptr.TANKS_TABLE} SET {column}=? '
                        'WHERE tenant_id=? AND tank_id=?',
                        (value, TENANT_A, raw['tank_id']))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    f'UPDATE {ptr.TANKS_TABLE} SET revision=1 '
                    'WHERE tenant_id=? AND tank_id=?',
                    (TENANT_A, raw['tank_id']))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    f'UPDATE {ptr.TANKS_TABLE} SET revision=2, status=? '
                    'WHERE tenant_id=? AND tank_id=?',
                    ('active', TENANT_A, raw['tank_id']))
            for column, value in (
                ('capacity_litres', 50.0), ('current_level_litres', -1.0),
                ('current_level_litres', 1001.0), ('ullage_litres', -1.0),
                ('percent_full', 101.0),
            ):
                with self.assertRaises(sqlite3.IntegrityError):
                    db.execute(
                        f'UPDATE {ptr.TANKS_TABLE} SET {column}=?, revision=2 '
                        'WHERE tenant_id=? AND tank_id=?',
                        (value, TENANT_A, raw['tank_id']))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    f'UPDATE {ptr.TANKS_TABLE} SET tank_label=? '
                    'WHERE tenant_id=? AND tank_id=?',
                    ('tampered', TENANT_A, retired['tank_id']))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    f'UPDATE {ptr.TANKS_TABLE} SET status=? '
                    'WHERE tenant_id=? AND tank_id=?',
                    ('active', TENANT_A, retired['tank_id']))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    f'UPDATE {ptr.EVENTS_TABLE} SET actor=? WHERE event_id=1',
                    ('tampered',))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(f'DELETE FROM {ptr.EVENTS_TABLE}')
        self.assertEqual(reopened.list_tanks(TENANT_A), state_before)
        self.assertEqual(reopened.list_history(TENANT_A), history_before)

    def test_no_external_determinism_memory_generator_collision_errors(self):
        marker = Path(self.tmp.name) / 'synthetic-tank-target.txt'
        marker.write_text('SYNTHETIC-A365-NO-EXTERNAL-CALLS', encoding='utf-8')
        with patch.object(socket, 'socket',
                          side_effect=AssertionError('no network')), \
             patch('http.client.HTTPConnection',
                   side_effect=AssertionError('no network')), \
             patch('urllib.request.urlopen',
                   side_effect=AssertionError('no network')), \
             patch('smtplib.SMTP',
                   side_effect=AssertionError('no smtp')):
            created = self.create(
                tank_label='Secure Tank', site_label='Secure Site',
                capacity=10000, level=2500, actor=ACTOR)
            updated = self.store.update_tank(
                TENANT_A, created['tank_id'], actor=ACTOR_B,
                current_level_litres=7500, at='2026-08-01T09:30:00Z')
            maintained = self.store.start_maintenance(
                TENANT_A, created['tank_id'], actor=ACTOR,
                at='2026-08-01T09:40:00Z')
            returned = self.store.end_maintenance(
                TENANT_A, created['tank_id'], actor=ACTOR_B,
                at='2026-08-01T09:50:00Z')
            low = self.store.list_low_level_tanks(
                TENANT_A, threshold_litres=7500)
            self.assertEqual(updated['revision'], 2)
            self.assertEqual(maintained['status'], 'maintenance')
            self.assertEqual(returned['status'], 'active')
            self.assertEqual([item['tank_id'] for item in low],
                             [created['tank_id']])
            for record in (created, updated, maintained, returned, low[0]):
                self.assertFalse(record['fuel_movement_performed'])
                self.assertEqual(record['external_calls'], 0)
                blob = json.dumps(record, allow_nan=False)
                self.assertNotIn(SECRET_MARKER, blob)
                self.assertNotIn(self.tmp.name, blob)
        self.assertEqual(marker.read_text(encoding='utf-8'),
                         'SYNTHETIC-A365-NO-EXTERNAL-CALLS')

        def fixed_id(prefix):
            return prefix + '9' * 24

        with ptr.PilotTankRegistry(
                ':memory:', now=lambda: date(2026, 8, 1),
                id_generator=fixed_id) as one, \
             ptr.PilotTankRegistry(
                ':memory:', now=lambda: date(2026, 8, 1),
                id_generator=fixed_id) as two:
            a = one.create_tank(
                TENANT_A, tank_label='Det Tank', site_label='Det Site',
                fuel_grade='diesel', capacity_litres=1000,
                current_level_litres=250, actor=ACTOR)
            b = two.create_tank(
                TENANT_A, tank_label='Det Tank', site_label='Det Site',
                fuel_grade='diesel', capacity_litres=1000,
                current_level_litres=250, actor=ACTOR)
            self.assertEqual(a, b)
            self.assertEqual(a['tank_id'], 'tnk_' + '9' * 24)
            self.assertEqual(a['created_at'], '2026-08-01T00:00:00+00:00')
            a2 = one.update_tank(
                TENANT_A, a['tank_id'], actor=ACTOR_B,
                current_level_litres=500, at='2026-08-01T00:10:00Z')
            b2 = two.update_tank(
                TENANT_A, b['tank_id'], actor=ACTOR_B,
                current_level_litres=500, at='2026-08-01T00:10:00Z')
            self.assertEqual(a2, b2)
            self.assertEqual(
                one.list_low_level_tanks(TENANT_A, threshold_litres=500),
                two.list_low_level_tanks(TENANT_A, threshold_litres=500))
            self.assertEqual(one.list_history(TENANT_A),
                             two.list_history(TENANT_A))
        with self.assertRaises(ptr.TankStorageError):
            one.get_tank(TENANT_A, a['tank_id'])

        collision = ptr.PilotTankRegistry(
            ':memory:', now=lambda: datetime(2026, 8, 1, tzinfo=UTC),
            id_generator=lambda prefix: prefix + 'a' * 24)
        self.addCleanup(collision.close)
        collision.create_tank(
            TENANT_A, tank_label='Collision Tank One',
            site_label='Collision Site', fuel_grade='diesel',
            capacity_litres=1000, current_level_litres=100, actor=ACTOR)
        with self.assertRaises(ptr.TankStorageError) as caught:
            collision.create_tank(
                TENANT_A, tank_label='Collision Tank Two',
                site_label='Collision Site', fuel_grade='diesel',
                capacity_litres=1000, current_level_litres=100, actor=ACTOR)
        self.assertEqual(str(caught.exception), 'Could not allocate tank id')
        self.assertEqual(len(collision.list_tanks(TENANT_A)), 1)
        self.assertEqual(len(collision.list_history(TENANT_A)), 1)

        # Constructor, clock, generator, storage, closed and secret-free errors.
        for kwargs in ({'now': 'not-callable'},
                       {'id_generator': 'not-callable'},
                       {'allowed_fuel_grades': []},
                       {'allowed_fuel_grades': 'diesel'},
                       {'allowed_fuel_grades': ['diesel', 'DIESEL']},
                       {'allowed_fuel_grades': ['bad grade']},
                       {'allowed_fuel_grades': [123]},
                       {'allowed_fuel_grades': ['g%02d' % i for i in range(65)]}):
            with self.assertRaises(ptr.TankValidationError):
                ptr.PilotTankRegistry(':memory:', **kwargs)
        bad_clock = ptr.PilotTankRegistry(
            ':memory:', now=lambda: (_ for _ in ()).throw(
                RuntimeError(SECRET_TEXT)))
        self.addCleanup(bad_clock.close)
        with self.assertRaises(ptr.TankValidationError) as caught:
            bad_clock.create_tank(
                TENANT_A, tank_label='Bad Clock', site_label='Bad Site',
                fuel_grade='diesel', capacity_litres=1000,
                current_level_litres=0, actor=ACTOR)
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for generator in (lambda prefix: 123,
                          lambda prefix: (_ for _ in ()).throw(
                              RuntimeError(SECRET_TEXT))):
            store = ptr.PilotTankRegistry(':memory:', id_generator=generator)
            self.addCleanup(store.close)
            with self.assertRaises(ptr.TankValidationError) as caught:
                store.create_tank(
                    TENANT_A, tank_label='Bad Generator',
                    site_label='Bad Site', fuel_grade='diesel',
                    capacity_litres=1000, current_level_litres=0,
                    actor=ACTOR)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_clock_value in (True, 'not-a-date', datetime(2026, 8, 1),
                                float('nan'), SECRET_TEXT):
            store = ptr.PilotTankRegistry(
                ':memory:', now=lambda: bad_clock_value)
            self.addCleanup(store.close)
            with self.assertRaises(ptr.TankValidationError) as caught:
                store.create_tank(
                    TENANT_A, tank_label='Bad Clock Value',
                    site_label='Bad Site', fuel_grade='diesel',
                    capacity_litres=1000, current_level_litres=0,
                    actor=ACTOR)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        bad_path = Path(self.tmp.name) / 'directory-not-a-db'
        bad_path.mkdir()
        with self.assertRaises(ptr.TankStorageError) as caught:
            ptr.PilotTankRegistry(bad_path).close()
        self.assertEqual(str(caught.exception),
                         'Tank registry storage unavailable')
        self.assertNotIn(self.tmp.name, str(caught.exception))
        closed = ptr.PilotTankRegistry(':memory:')
        closed.close()
        with self.assertRaises(ptr.TankStorageError):
            closed.get_tank(TENANT_A, created['tank_id'])
        with self.assertRaises(ptr.TankStorageError):
            closed.list_tanks(TENANT_A)
        with self.assertRaises(ptr.TankStorageError):
            closed.create_tank(
                TENANT_A, tank_label='Closed Tank', site_label='Closed Site',
                fuel_grade='diesel', capacity_litres=1000,
                current_level_litres=0, actor=ACTOR)

        probe = self.create(tank_label='Error Probe Tank',
                            site_label='Error Probe Site')
        bad_calls = [
            lambda: self.create(tank_label=SECRET_TEXT,
                                site_label='Error Site'),
            lambda: self.create(tank_label='Error Tank',
                                site_label=SECRET_TEXT),
            lambda: self.create(tank_label='Error Tank', site_label='Error Site',
                                fuel_grade=SECRET_TEXT),
            lambda: self.create(tank_label='Error Tank', site_label='Error Site',
                                actor=SECRET_TEXT),
            lambda: self.create(tank_label='Error Tank', site_label='Error Site',
                                at=SECRET_TEXT),
            lambda: self.create(tank_label='Error Tank', site_label='Error Site',
                                capacity=SECRET_TEXT),
            lambda: self.create(tank_label='Error Tank', site_label='Error Site',
                                level=SECRET_TEXT),
            lambda: self.store.update_tank(
                TENANT_A, probe['tank_id'], actor=SECRET_TEXT,
                current_level_litres=1),
            lambda: self.store.update_tank(
                TENANT_A, probe['tank_id'], actor=ACTOR,
                current_level_litres=1, reason=SECRET_TEXT),
            lambda: self.store.update_tank(
                TENANT_A, probe['tank_id'], actor=ACTOR,
                tank_label=SECRET_TEXT),
            lambda: self.store.update_tank(
                TENANT_A, probe['tank_id'], actor=ACTOR,
                site_label=SECRET_TEXT),
            lambda: self.store.update_tank(
                TENANT_A, probe['tank_id'], actor=ACTOR,
                fuel_grade=SECRET_TEXT),
            lambda: self.store.start_maintenance(
                TENANT_A, probe['tank_id'], actor=SECRET_TEXT),
            lambda: self.store.start_maintenance(
                TENANT_A, probe['tank_id'], actor=ACTOR,
                reason=SECRET_TEXT),
            lambda: self.store.end_maintenance(
                TENANT_A, probe['tank_id'], actor=SECRET_TEXT),
            lambda: self.store.end_maintenance(
                TENANT_A, probe['tank_id'], actor=ACTOR,
                reason=SECRET_TEXT),
            lambda: self.store.decommission_tank(
                TENANT_A, probe['tank_id'], actor=SECRET_TEXT),
            lambda: self.store.decommission_tank(
                TENANT_A, probe['tank_id'], actor=ACTOR,
                reason=SECRET_TEXT),
            lambda: self.store.list_low_level_tanks(
                TENANT_A, threshold_litres=SECRET_TEXT),
            lambda: self.store.get_tank(TENANT_A, SECRET_TEXT),
        ]
        for index, action in enumerate(bad_calls):
            with self.subTest(index=index):
                with self.assertRaises(ptr.TankValidationError) as caught:
                    action()
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
                self.assertNotIn(self.tmp.name, str(caught.exception))
        self.assertEqual(ptr.TANK_STATUSES,
                         ('active', 'maintenance', 'decommissioned'))
        self.assertEqual(ptr.EVENT_ACTIONS, (
            'created', 'updated', 'maintenance_started', 'maintenance_ended',
            'decommissioned'))


if __name__ == '__main__':
    unittest.main()
