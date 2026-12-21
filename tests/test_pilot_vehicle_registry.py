"""A358 deterministic synthetic tests for the pilot tanker/vehicle registry.

Disposable temp SQLite files, injected deterministic clock/id generator and
synthetic tenant/actor/registration/capacity/compartment/home-site/fixtures only.
No real tankers, customers, owners, drivers, prices, telematics/provider/email/
deployment calls or secrets are used.
"""
from datetime import date, datetime, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline.pilot_vehicle_registry import (
    EVENTS_TABLE,
    EVENT_ACTIONS,
    MAX_COMPARTMENT_COUNT,
    MAX_MAINTENANCE_WINDOWS,
    REGISTRATION_PATTERN,
    VEHICLES_TABLE,
    VEHICLE_ID_PATTERN,
    VEHICLE_STATUSES,
    PilotVehicleRegistry,
    VehicleConflictError,
    VehicleNotFoundError,
    VehicleRegistryError,
    VehicleStateError,
    VehicleStorageError,
    VehicleValidationError,
)

T0 = 1_800_000_000.0
TENANT_A = 'ten_a358_alpha'
TENANT_B = 'ten_a358_bravo'
TENANT_C = 'ten_a358_charlie'
VEHICLE_ID_ONE = 'veh_' + '0' * 23 + '1'
SECRET_SENTINEL = 'SYNTHETIC-A358-SECRET-7f24'
VEHICLE_RE = re.compile(VEHICLE_ID_PATTERN)
VEHICLE_KEYS = {
    'vehicle_id', 'tenant_id', 'registration_label', 'capacity_litres',
    'compartment_count', 'litres_per_compartment', 'home_site_label',
    'status', 'created_at', 'created_by', 'updated_at', 'updated_by',
    'status_changed_at', 'status_changed_by',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'vehicle_id', 'action', 'actor', 'at',
    'detail',
}
AVAILABILITY_KEYS = {
    'tenant_id', 'date', 'day_start', 'day_end', 'checked_at',
    'maintenance_window_count', 'total_count', 'available_count',
    'unavailable_count', 'available_vehicles', 'unavailable_vehicles',
    'maintenance_window_vehicle_ids',
}
UNAVAILABLE_KEYS = {'vehicle', 'reasons'}
DAY0 = datetime(2026, 12, 21, tzinfo=timezone.utc).timestamp()
DAY1 = DAY0 + 86400.0


class VehicleBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / 'vehicles.sqlite3'
        self.clock = [T0]
        self._sequence = 0

        def next_id():
            self._sequence += 1
            return 'veh_%024x' % self._sequence

        self.registry = PilotVehicleRegistry(
            self.path, now=lambda: self.clock[0], id_generator=next_id)
        self.addCleanup(self.registry.close)

    def advance(self, seconds):
        self.clock[0] += seconds

    def create(self, registration='tanker-alpha-01', *, tenant=TENANT_A,
               capacity=45000, compartments=3, home_site='site_home_alpha',
               actor='tenant-admin-actor'):
        return self.registry.create_vehicle(
            tenant, registration, capacity_litres=capacity,
            compartment_count=compartments, home_site_label=home_site,
            actor=actor)

    def set_status(self, vehicle_id, status, *, tenant=TENANT_A,
                   actor='tenant-admin-actor'):
        return self.registry.set_status(
            tenant, vehicle_id, status, actor=actor)

    def db_dump(self):
        with sqlite3.connect(self.path) as db:
            tables = [row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%'")]
            rows = {}
            for table in tables:
                rows[table] = db.execute(
                    'SELECT * FROM ' + table).fetchall()
        return tables, json.dumps(rows).lower()


class VehicleLifecycleTests(VehicleBase):
    def test_create_vehicle_fields_uniqueness_capacity_and_exact_events(self):
        created = self.create()
        self.assertEqual(set(created), VEHICLE_KEYS)
        self.assertRegex(created['vehicle_id'], VEHICLE_RE)
        self.assertEqual(created['vehicle_id'], VEHICLE_ID_ONE)
        self.assertEqual(created['tenant_id'], TENANT_A)
        self.assertEqual(created['registration_label'], 'tanker-alpha-01')
        self.assertEqual(created['capacity_litres'], 45000.0)
        self.assertEqual(created['compartment_count'], 3)
        self.assertEqual(created['litres_per_compartment'], 15000.0)
        self.assertEqual(created['home_site_label'], 'site_home_alpha')
        self.assertEqual(created['status'], 'active')
        self.assertEqual(created['created_at'], T0)
        self.assertEqual(created['created_by'], 'tenant-admin-actor')
        self.assertEqual(created['updated_at'], T0)
        self.assertEqual(created['updated_by'], 'tenant-admin-actor')
        self.assertIsNone(created['status_changed_at'])
        self.assertIsNone(created['status_changed_by'])
        for forbidden in ('price', 'currency', 'cost', 'billing', 'customer',
                          'secret', 'password', 'token', 'driver',
                          'document_bytes', 'content'):
            self.assertNotIn(forbidden, json.dumps(created).lower())
        self.assertEqual(self.registry.get_vehicle(
            TENANT_A, VEHICLE_ID_ONE), created)
        self.assertEqual(self.registry.list_vehicles(TENANT_A),
                         {'items': [created], 'count': 1})
        self.assertIsNone(self.registry.get_vehicle(
            TENANT_A, 'veh_' + 'f' * 24))
        events = self.registry.list_events(TENANT_A)
        self.assertEqual(events['count'], 1)
        event = events['items'][0]
        self.assertEqual(set(event), EVENT_KEYS)
        self.assertEqual(event['event_id'], 1)
        self.assertEqual(event['tenant_id'], TENANT_A)
        self.assertEqual(event['vehicle_id'], VEHICLE_ID_ONE)
        self.assertEqual(event['action'], 'vehicle_created')
        self.assertEqual(event['actor'], 'tenant-admin-actor')
        self.assertEqual(event['at'], T0)
        self.assertEqual(event['detail'], {
            'capacity_litres': 45000.0,
            'compartment_count': 3,
            'home_site_label': 'site_home_alpha',
        })
        self.assertEqual({path.name for path in self.root.iterdir()},
                         {'vehicles.sqlite3'})

        with self.assertRaises(VehicleConflictError) as caught:
            self.create()
        self.assertEqual(
            str(caught.exception),
            'Registration label already exists for this tenant')
        self.assertNotIn('tanker-alpha-01', str(caught.exception))
        with self.assertRaises(VehicleConflictError) as caught:
            self.create('TANKER-ALPHA-01')
        self.assertEqual(
            str(caught.exception),
            'Registration label already exists for this tenant')
        self.assertNotIn('TANKER-ALPHA-01', str(caught.exception))
        self.assertEqual(self.registry.list_vehicles(TENANT_A)['count'], 1)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 1)

        # Same registration label is independent in another tenant.
        other = self.create(
            'tanker-alpha-01', tenant=TENANT_B, capacity=30000,
            compartments=2, home_site='site_home_beta', actor='b-actor')
        self.assertEqual(other['vehicle_id'], 'veh_' + '0' * 23 + '2')
        self.assertEqual(other['tenant_id'], TENANT_B)
        self.assertEqual(other['capacity_litres'], 30000.0)
        self.assertEqual(self.registry.get_vehicle(TENANT_A, VEHICLE_ID_ONE),
                         created)
        self.assertEqual(self.registry.get_vehicle(
            TENANT_B, other['vehicle_id']), other)
        self.assertEqual(self.registry.list_vehicles(TENANT_A)['count'], 1)
        self.assertEqual(self.registry.list_vehicles(TENANT_B)['count'], 1)
        self.assertEqual(self.registry.list_events(TENANT_B)['count'], 1)

        small = self.create(
            'tanker-small', capacity=100.5, compartments=1,
            home_site='site_home_gamma')
        self.assertEqual(small['vehicle_id'], 'veh_' + '0' * 23 + '3')
        self.assertEqual(small['capacity_litres'], 100.5)
        self.assertEqual(small['litres_per_compartment'], 100.5)
        for bad_capacity in (
                None, True, False, 0, 0.0, -1, -0.5, '30000',
                float('inf'), float('nan'), [100], 10 ** 400):
            with self.assertRaises(VehicleValidationError) as caught:
                self.create('bad-caption', capacity=bad_capacity)
            self.assertEqual(
                str(caught.exception),
                'capacity_litres must be a positive finite number')
        for bad_compartments in (
                None, True, False, 0, -1, 1.5, '3', 1001, [2],
                SECRET_SENTINEL):
            with self.assertRaises(VehicleValidationError) as caught:
                self.create('bad-compartment', compartments=bad_compartments)
            self.assertEqual(
                str(caught.exception),
                'compartment_count must be an integer from 1 to %d'
                % MAX_COMPARTMENT_COUNT)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_home in (
                None, '', 123, '   ', True, 'bad site', 'bad\n' + SECRET_SENTINEL,
                SECRET_SENTINEL + ' ', 'x' * 129):
            with self.assertRaises(VehicleValidationError) as caught:
                self.create('bad-home', home_site=bad_home)
            self.assertEqual(str(caught.exception), 'home_site_label is invalid')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_registration in (
                None, '', 123, 'bad label', 'bad\n' + SECRET_SENTINEL,
                SECRET_SENTINEL + ' ', 'x' * 65, 'bad/slash'):
            with self.assertRaises(VehicleValidationError) as caught:
                self.create(bad_registration)
            self.assertEqual(str(caught.exception),
                             'registration_label is invalid')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.registry.list_vehicles(TENANT_A)['count'], 2)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 2)
        self.assertEqual(self.registry.list_vehicles(TENANT_C),
                         {'items': [], 'count': 0})
        self.assertEqual(self.registry.list_events(TENANT_C),
                         {'items': [], 'count': 0})
        self.assertEqual(set(VEHICLE_STATUSES),
                         {'active', 'maintenance', 'retired'})
        self.assertEqual(set(EVENT_ACTIONS),
                         {'vehicle_created', 'status_changed'})
        self.assertTrue(re.fullmatch(REGISTRATION_PATTERN, 'tanker-alpha-01'))

    def test_status_lifecycle_active_maintenance_retired_idempotent_and_errors(self):
        first = self.create('status-alpha', capacity=30000, compartments=2)
        vehicle_id = first['vehicle_id']
        self.advance(10)
        maintenance = self.set_status(vehicle_id, 'maintenance',
                                      actor='maint-actor')
        self.assertEqual(maintenance['status'], 'maintenance')
        self.assertEqual(maintenance['updated_at'], T0 + 10)
        self.assertEqual(maintenance['updated_by'], 'maint-actor')
        self.assertEqual(maintenance['status_changed_at'], T0 + 10)
        self.assertEqual(maintenance['status_changed_by'], 'maint-actor')
        self.assertEqual(maintenance['created_at'], T0)
        self.assertEqual(maintenance['created_by'], 'tenant-admin-actor')
        events = self.registry.list_events(TENANT_A)
        self.assertEqual([item['action'] for item in events['items']],
                         ['vehicle_created', 'status_changed'])
        self.assertEqual(events['items'][1]['detail'],
                         {'previous_status': 'active',
                          'status': 'maintenance'})
        self.assertEqual(events['items'][1]['actor'], 'maint-actor')
        self.assertEqual(events['items'][1]['at'], T0 + 10)

        self.advance(10)
        repeated = self.set_status(vehicle_id, 'maintenance',
                                   actor='different-actor')
        self.assertEqual(repeated, maintenance)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 2)

        self.advance(10)
        restored = self.set_status(vehicle_id, 'active', actor='restore-actor')
        self.assertEqual(restored['status'], 'active')
        self.assertEqual(restored['updated_at'], T0 + 30)
        self.assertEqual(restored['updated_by'], 'restore-actor')
        self.assertEqual(restored['status_changed_at'], T0 + 30)
        self.assertEqual(restored['status_changed_by'], 'restore-actor')
        self.assertEqual(restored['created_at'], T0)
        events = self.registry.list_events(TENANT_A)
        self.assertEqual(events['count'], 3)
        self.assertEqual(events['items'][2]['detail'],
                         {'previous_status': 'maintenance', 'status': 'active'})
        self.assertEqual(events['items'][2]['at'], T0 + 30)

        self.advance(10)
        retired = self.set_status(vehicle_id, 'retired', actor='retire-actor')
        self.assertEqual(retired['status'], 'retired')
        self.assertEqual(retired['updated_at'], T0 + 40)
        self.assertEqual(retired['updated_by'], 'retire-actor')
        self.assertEqual(retired['status_changed_at'], T0 + 40)
        self.assertEqual(retired['status_changed_by'], 'retire-actor')
        events = self.registry.list_events(TENANT_A)
        self.assertEqual(events['count'], 4)
        self.assertEqual(events['items'][3]['detail'],
                         {'previous_status': 'active', 'status': 'retired'})
        self.advance(10)
        repeated_retired = self.set_status(vehicle_id, 'retired',
                                           actor='other-actor')
        self.assertEqual(repeated_retired, retired)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 4)
        for forbidden_status in ('active', 'maintenance'):
            with self.assertRaises(VehicleStateError) as caught:
                self.set_status(vehicle_id, forbidden_status)
            self.assertEqual(str(caught.exception),
                             'Retired vehicle cannot change status')
            self.assertNotIn(vehicle_id, str(caught.exception))
            self.assertNotIn(TENANT_A, str(caught.exception))
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 4)
        self.assertEqual(self.registry.get_vehicle(TENANT_A, vehicle_id),
                         retired)

        second = self.create('status-bravo', capacity=10000, compartments=1)
        self.set_status(second['vehicle_id'], 'maintenance', actor='maint-2')
        direct_retire = self.set_status(second['vehicle_id'], 'retired',
                                        actor='retire-2')
        self.assertEqual(direct_retire['status'], 'retired')
        second_events = self.registry.list_events(
            TENANT_A, vehicle_id=second['vehicle_id'])
        self.assertEqual([item['action'] for item in second_events['items']],
                         ['vehicle_created', 'status_changed',
                          'status_changed'])
        self.assertEqual(second_events['items'][2]['detail'],
                         {'previous_status': 'maintenance',
                          'status': 'retired'})

        with self.assertRaises(VehicleNotFoundError) as caught:
            self.set_status('veh_' + 'f' * 24, 'maintenance')
        self.assertEqual(str(caught.exception), 'Vehicle not found')
        self.assertNotIn('veh_' + 'f' * 24, str(caught.exception))
        with self.assertRaises(VehicleNotFoundError) as caught:
            self.set_status(vehicle_id, 'maintenance', tenant=TENANT_B,
                            actor='b-actor')
        self.assertEqual(str(caught.exception), 'Vehicle not found')
        self.assertNotIn(vehicle_id, str(caught.exception))
        self.assertNotIn(TENANT_A, str(caught.exception))
        self.assertNotIn('b-actor', str(caught.exception))
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 7)
        self.assertEqual(self.registry.list_events(TENANT_B)['count'], 0)

        with self.assertRaises(VehicleValidationError) as caught:
            self.set_status(second['vehicle_id'], 'broken', actor='actor')
        self.assertEqual(str(caught.exception),
                         'status must be one of: active, maintenance, retired')
        self.assertEqual(
            self.registry.list_events(
                TENANT_A, vehicle_id=second['vehicle_id'])['count'], 3)

    def test_availability_for_date_excludes_maintenance_windows_and_boundaries(self):
        active = self.create('avail-alpha', capacity=30000, compartments=2,
                             home_site='site_home_alpha')
        maintenance = self.create('avail-bravo', capacity=30000, compartments=2,
                                  home_site='site_home_alpha')
        self.set_status(maintenance['vehicle_id'], 'maintenance',
                        actor='maint-actor')
        retired = self.create('avail-charlie', capacity=30000, compartments=2,
                              home_site='site_home_beta')
        self.set_status(retired['vehicle_id'], 'retired', actor='retire-actor')
        window_vehicle = self.create('avail-delta', capacity=30000,
                                     compartments=3, home_site='site_home_beta')
        future = self.create('avail-echo', capacity=30000, compartments=2,
                             home_site='site_home_alpha')
        unknown_id = 'veh_' + 'f' * 24
        windows = [
            {'vehicle_id': window_vehicle['vehicle_id'],
             'start_at': DAY0 + 3600, 'end_at': DAY0 + 7200},
            {'vehicle_id': maintenance['vehicle_id'],
             'start_at': DAY0 + 10, 'end_at': DAY0 + 20},
            {'vehicle_id': future['vehicle_id'],
             'start_at': DAY0 - 3600, 'end_at': DAY0},
            {'vehicle_id': active['vehicle_id'],
             'start_at': DAY1, 'end_at': DAY1 + 3600},
            {'vehicle_id': unknown_id, 'start_at': DAY0, 'end_at': DAY1},
        ]
        events_before = self.registry.list_events(TENANT_A)['count']
        self.assertEqual(events_before, 7)
        result = self.registry.availability_for_date(
            TENANT_A, '2026-12-21', maintenance_windows=windows)
        self.assertEqual(set(result), AVAILABILITY_KEYS)
        self.assertEqual(result['tenant_id'], TENANT_A)
        self.assertEqual(result['date'], '2026-12-21')
        self.assertEqual(result['day_start'], DAY0)
        self.assertEqual(result['day_end'], DAY1)
        self.assertEqual(result['checked_at'], T0)
        self.assertEqual(result['maintenance_window_count'], 5)
        self.assertEqual(result['total_count'], 5)
        self.assertEqual(result['available_count'], 2)
        self.assertEqual(result['unavailable_count'], 3)
        self.assertEqual(
            [item['registration_label'] for item in result['available_vehicles']],
            ['avail-alpha', 'avail-echo'])
        self.assertEqual(
            [item['vehicle']['registration_label']
             for item in result['unavailable_vehicles']],
            ['avail-bravo', 'avail-charlie', 'avail-delta'])
        self.assertEqual(
            [item['reasons'] for item in result['unavailable_vehicles']],
            [['maintenance_status', 'maintenance_window'],
             ['retired'],
             ['maintenance_window']])
        for item in result['unavailable_vehicles']:
            self.assertEqual(set(item), UNAVAILABLE_KEYS)
            self.assertEqual(set(item['vehicle']), VEHICLE_KEYS)
        self.assertEqual(result['maintenance_window_vehicle_ids'],
                         sorted([maintenance['vehicle_id'],
                                 window_vehicle['vehicle_id']]))
        self.assertEqual(self.registry.list_events(TENANT_A)['count'],
                         events_before)

        self.advance(50)
        date_object_result = self.registry.availability_for_date(
            TENANT_A, date(2026, 12, 21), maintenance_windows=windows)
        self.assertEqual(date_object_result['checked_at'], T0 + 50)
        self.assertEqual(date_object_result['date'], '2026-12-21')
        self.assertEqual(date_object_result['available_count'], 2)
        self.assertEqual(date_object_result['unavailable_count'], 3)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'],
                         events_before)

        without_windows = self.registry.availability_for_date(
            TENANT_A, '2026-12-21')
        self.assertEqual(without_windows['checked_at'], T0 + 50)
        self.assertEqual(without_windows['maintenance_window_count'], 0)
        self.assertEqual(without_windows['total_count'], 5)
        self.assertEqual(without_windows['available_count'], 3)
        self.assertEqual(without_windows['unavailable_count'], 2)
        self.assertEqual(
            [item['registration_label']
             for item in without_windows['available_vehicles']],
            ['avail-alpha', 'avail-delta', 'avail-echo'])
        self.assertEqual(
            [item['vehicle']['registration_label']
             for item in without_windows['unavailable_vehicles']],
            ['avail-bravo', 'avail-charlie'])
        self.assertEqual(
            [item['reasons']
             for item in without_windows['unavailable_vehicles']],
            [['maintenance_status'], ['retired']])
        self.assertEqual(without_windows['maintenance_window_vehicle_ids'], [])

        next_day = self.registry.availability_for_date(
            TENANT_A, '2026-12-22', maintenance_windows=windows)
        self.assertEqual(next_day['date'], '2026-12-22')
        self.assertEqual(next_day['day_start'], DAY1)
        self.assertEqual(next_day['day_end'], DAY1 + 86400.0)
        self.assertEqual(next_day['available_count'], 2)
        self.assertEqual(next_day['unavailable_count'], 3)
        self.assertEqual(
            [item['registration_label'] for item in next_day['available_vehicles']],
            ['avail-delta', 'avail-echo'])
        self.assertEqual(
            [item['vehicle']['registration_label']
             for item in next_day['unavailable_vehicles']],
            ['avail-alpha', 'avail-bravo', 'avail-charlie'])
        self.assertEqual(
            [item['reasons'] for item in next_day['unavailable_vehicles']],
            [['maintenance_window'], ['maintenance_status'], ['retired']])
        self.assertEqual(next_day['maintenance_window_vehicle_ids'],
                         [active['vehicle_id']])
        self.assertEqual(self.registry.list_events(TENANT_A)['count'],
                         events_before)
        self.assertEqual(self.registry.list_vehicles(TENANT_A)['count'], 5)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'],
                         events_before)

        empty = self.registry.availability_for_date(
            TENANT_C, '2026-12-21', maintenance_windows=windows)
        self.assertEqual(empty['tenant_id'], TENANT_C)
        self.assertEqual(empty['total_count'], 0)
        self.assertEqual(empty['available_count'], 0)
        self.assertEqual(empty['unavailable_count'], 0)
        self.assertEqual(empty['available_vehicles'], [])
        self.assertEqual(empty['unavailable_vehicles'], [])
        self.assertEqual(empty['maintenance_window_vehicle_ids'], [])
        self.assertEqual(empty['maintenance_window_count'], 5)
        tables, raw = self.db_dump()
        self.assertEqual(set(tables), {VEHICLES_TABLE, EVENTS_TABLE})
        self.assertNotIn('veh_' + 'f' * 24, raw)
        self.assertNotIn(str(int(DAY0 + 3600)), raw)
        self.assertNotIn(str(int(DAY0 + 7200)), raw)
        self.assertEqual({path.name for path in self.root.iterdir()},
                         {'vehicles.sqlite3'})

    def test_list_filters_pagination_ordering_and_validation(self):
        zeta = self.create('zeta-truck', capacity=100, compartments=1,
                           home_site='site_home_alpha')
        self.advance(1)
        alpha = self.create('Alpha-Truck', capacity=200, compartments=2,
                            home_site='site_home_beta')
        self.advance(1)
        beta = self.create('beta_truck', capacity=300, compartments=3,
                           home_site='site_home_alpha')
        self.set_status(beta['vehicle_id'], 'maintenance', actor='maint-actor')
        self.advance(1)
        delta = self.create('delta.truck', capacity=400, compartments=4,
                            home_site='site_home_alpha')
        self.set_status(delta['vehicle_id'], 'retired', actor='retire-actor')

        listing = self.registry.list_vehicles(TENANT_A)
        self.assertEqual(listing['count'], 4)
        self.assertEqual(
            [item['registration_label'] for item in listing['items']],
            ['Alpha-Truck', 'beta_truck', 'delta.truck', 'zeta-truck'])
        self.assertEqual([item['status'] for item in listing['items']],
                         ['active', 'maintenance', 'retired', 'active'])
        self.assertEqual(
            [item['registration_label'] for item in self.registry.list_vehicles(
                TENANT_A, status='active')['items']],
            ['Alpha-Truck', 'zeta-truck'])
        self.assertEqual(
            [item['registration_label'] for item in self.registry.list_vehicles(
                TENANT_A, status='maintenance')['items']],
            ['beta_truck'])
        self.assertEqual(
            [item['registration_label'] for item in self.registry.list_vehicles(
                TENANT_A, status='retired')['items']],
            ['delta.truck'])
        self.assertEqual(
            [item['registration_label'] for item in self.registry.list_vehicles(
                TENANT_A, home_site_label='site_home_alpha')['items']],
            ['beta_truck', 'delta.truck', 'zeta-truck'])
        self.assertEqual(
            [item['registration_label'] for item in self.registry.list_vehicles(
                TENANT_A, status='active',
                home_site_label='site_home_alpha')['items']],
            ['zeta-truck'])
        self.assertEqual(
            [item['registration_label'] for item in self.registry.list_vehicles(
                TENANT_A, home_site_label='site_home_beta')['items']],
            ['Alpha-Truck'])
        self.assertEqual(
            [item['registration_label'] for item in self.registry.list_vehicles(
                TENANT_A, status='maintenance',
                home_site_label='site_home_beta')['items']], [])
        page = self.registry.list_vehicles(TENANT_A, limit=2, offset=1)
        self.assertEqual([item['registration_label'] for item in page['items']],
                         ['beta_truck', 'delta.truck'])
        tail = self.registry.list_vehicles(TENANT_A, limit=2, offset=2)
        self.assertEqual([item['registration_label'] for item in tail['items']],
                         ['delta.truck', 'zeta-truck'])
        self.assertEqual(
            self.registry.list_vehicles(TENANT_A, offset=10)['count'], 0)
        self.assertEqual(
            self.registry.list_vehicles(TENANT_A, limit=500)['count'], 4)
        self.assertEqual(self.registry.list_vehicles(TENANT_C),
                         {'items': [], 'count': 0})

        events = self.registry.list_events(TENANT_A)
        self.assertEqual(events['count'], 6)
        self.assertEqual([item['action'] for item in events['items']],
                         ['vehicle_created', 'vehicle_created',
                          'vehicle_created', 'status_changed',
                          'vehicle_created', 'status_changed'])
        self.assertEqual(
            [item['action'] for item in self.registry.list_events(
                TENANT_A, vehicle_id=alpha['vehicle_id'])['items']],
            ['vehicle_created'])
        self.assertEqual(
            [item['action'] for item in self.registry.list_events(
                TENANT_A, vehicle_id=beta['vehicle_id'])['items']],
            ['vehicle_created', 'status_changed'])
        self.assertEqual(
            [item['action'] for item in self.registry.list_events(
                TENANT_A, vehicle_id=delta['vehicle_id'])['items']],
            ['vehicle_created', 'status_changed'])
        event_page = self.registry.list_events(TENANT_A, limit=3, offset=2)
        self.assertEqual(event_page['count'], 3)
        self.assertEqual([item['action'] for item in event_page['items']],
                         ['vehicle_created', 'status_changed',
                          'vehicle_created'])
        self.assertEqual(
            {item['vehicle_id'] for item in event_page['items'][:2]},
            {beta['vehicle_id']})
        event_tail = self.registry.list_events(TENANT_A, limit=2, offset=5)
        self.assertEqual(event_tail['count'], 1)
        self.assertEqual(event_tail['items'][0]['vehicle_id'],
                         delta['vehicle_id'])
        self.assertEqual(
            self.registry.list_events(TENANT_A, offset=100)['count'], 0)
        self.assertEqual(
            self.registry.list_events(
                TENANT_A, vehicle_id='veh_' + 'e' * 24)['count'], 0)
        self.assertEqual(self.registry.list_events(TENANT_C),
                         {'items': [], 'count': 0})

        for bad in ('unknown', SECRET_SENTINEL, True, 123, ''):
            with self.assertRaises(VehicleValidationError) as caught:
                self.registry.list_vehicles(TENANT_A, status=bad)
            self.assertEqual(str(caught.exception),
                             'status must be one of: active, maintenance, '
                             'retired')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad in ('', 123, '   ', True, 'bad site',
                    'bad\n' + SECRET_SENTINEL, SECRET_SENTINEL + ' ',
                    'x' * 129):
            with self.assertRaises(VehicleValidationError) as caught:
                self.registry.list_vehicles(TENANT_A, home_site_label=bad)
            self.assertEqual(str(caught.exception), 'home_site_label is invalid')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad in ({'limit': 0}, {'limit': 501}, {'limit': True},
                    {'limit': '1'}, {'offset': -1}, {'offset': 100001},
                    {'offset': False}):
            with self.assertRaises(VehicleValidationError) as caught:
                self.registry.list_vehicles(TENANT_A, **bad)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
            with self.assertRaises(VehicleValidationError) as caught:
                self.registry.list_events(TENANT_A, **bad)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        bad_ids = ('bad', 'VEH_' + '0' * 24, 'veh_' + 'g' * 24,
                   'veh_' + '0' * 23, 'veh_' + '0' * 25,
                   SECRET_SENTINEL + ' ', None, 123)
        for bad_id in bad_ids:
            operations = [
                lambda: self.registry.get_vehicle(TENANT_A, bad_id),
                lambda: self.registry.set_status(
                    TENANT_A, bad_id, 'maintenance', actor='actor'),
            ]
            if bad_id is not None:
                operations.append(
                    lambda: self.registry.list_events(
                        TENANT_A, vehicle_id=bad_id))
            for operation in operations:
                with self.assertRaises(VehicleValidationError) as caught:
                    operation()
                self.assertEqual(str(caught.exception),
                                 'vehicle_id is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.registry.list_vehicles(TENANT_A)['count'], 4)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 6)


class VehicleIsolationValidationAndDurabilityTests(VehicleBase):
    def test_tenant_isolation_same_registrations_ids_events_generic_not_found(self):
        truck_a = self.create(
            'shared-truck', tenant=TENANT_A, capacity=100, compartments=1,
            home_site='site_home_alpha', actor='a-actor')
        truck_b = self.create(
            'shared-truck', tenant=TENANT_B, capacity=200, compartments=2,
            home_site='site_home_beta', actor='b-actor')
        self.assertNotEqual(truck_a['vehicle_id'], truck_b['vehicle_id'])
        self.assertEqual(self.registry.get_vehicle(
            TENANT_A, truck_a['vehicle_id']), truck_a)
        self.assertEqual(self.registry.get_vehicle(
            TENANT_B, truck_b['vehicle_id']), truck_b)
        self.assertIsNone(self.registry.get_vehicle(
            TENANT_B, truck_a['vehicle_id']))
        self.assertIsNone(self.registry.get_vehicle(
            TENANT_A, truck_b['vehicle_id']))
        self.assertEqual(
            [item['vehicle_id'] for item in self.registry.list_vehicles(
                TENANT_A)['items']], [truck_a['vehicle_id']])
        self.assertEqual(
            [item['vehicle_id'] for item in self.registry.list_vehicles(
                TENANT_B)['items']], [truck_b['vehicle_id']])
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 1)
        self.assertEqual(self.registry.list_events(TENANT_B)['count'], 1)

        updated_a = self.set_status(truck_a['vehicle_id'], 'maintenance',
                                    tenant=TENANT_A, actor='a-actor')
        self.assertEqual(updated_a['status'], 'maintenance')
        self.assertEqual(self.registry.get_vehicle(
            TENANT_B, truck_b['vehicle_id']), truck_b)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 2)
        self.assertEqual(self.registry.list_events(TENANT_B)['count'], 1)

        for operation in (
                lambda: self.registry.set_status(
                    TENANT_B, truck_a['vehicle_id'], 'retired',
                    actor='b-actor'),
                lambda: self.registry.set_status(
                    TENANT_A, 'veh_' + 'f' * 24, 'retired', actor='a-actor'),
                lambda: self.registry.set_status(
                    TENANT_B, 'veh_' + 'f' * 24, 'maintenance',
                    actor='b-actor')):
            with self.assertRaises(VehicleNotFoundError) as caught:
                operation()
            message = str(caught.exception)
            self.assertEqual(message, 'Vehicle not found')
            for forbidden in (truck_a['vehicle_id'], truck_b['vehicle_id'],
                              'veh_' + 'f' * 24, TENANT_A, TENANT_B,
                              'a-actor', 'b-actor'):
                self.assertNotIn(forbidden, message)
        self.assertEqual(
            self.registry.get_vehicle(TENANT_A, truck_a['vehicle_id']),
            updated_a)
        self.assertEqual(self.registry.get_vehicle(
            TENANT_B, truck_b['vehicle_id']), truck_b)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 2)
        self.assertEqual(self.registry.list_events(TENANT_B)['count'], 1)

        fixed_id = 'veh_' + 'c' * 24
        shared = PilotVehicleRegistry(
            self.path, now=lambda: self.clock[0], id_generator=lambda: fixed_id)
        self.addCleanup(shared.close)
        shared_a = shared.create_vehicle(
            TENANT_A, 'shared-id-alpha', capacity_litres=300,
            compartment_count=2, home_site_label='site_home_alpha',
            actor='a-actor')
        shared_b = shared.create_vehicle(
            TENANT_B, 'shared-id-bravo', capacity_litres=400,
            compartment_count=4, home_site_label='site_home_beta',
            actor='b-actor')
        self.assertEqual(shared_a['vehicle_id'], fixed_id)
        self.assertEqual(shared_b['vehicle_id'], fixed_id)
        shared.set_status(TENANT_A, fixed_id, 'maintenance', actor='a-actor')
        self.assertEqual(shared.get_vehicle(TENANT_A, fixed_id)['status'],
                         'maintenance')
        self.assertEqual(shared.get_vehicle(TENANT_B, fixed_id)['status'],
                         'active')
        shared.set_status(TENANT_A, fixed_id, 'retired', actor='a-actor')
        self.assertEqual(shared.get_vehicle(TENANT_A, fixed_id)['status'],
                         'retired')
        self.assertEqual(shared.get_vehicle(TENANT_B, fixed_id)['status'],
                         'active')
        self.assertEqual(shared.get_vehicle(TENANT_B, fixed_id), shared_b)
        self.assertEqual(
            [item['action'] for item in shared.list_events(
                TENANT_A, vehicle_id=fixed_id)['items']],
            ['vehicle_created', 'status_changed', 'status_changed'])
        self.assertEqual(
            [item['action'] for item in shared.list_events(
                TENANT_B, vehicle_id=fixed_id)['items']],
            ['vehicle_created'])
        self.assertTrue(all(item['tenant_id'] == TENANT_A
                            for item in shared.list_events(TENANT_A)['items']))
        self.assertTrue(all(item['tenant_id'] == TENANT_B
                            for item in shared.list_events(TENANT_B)['items']))
        self.assertEqual(shared.get_vehicle(
            TENANT_A, truck_a['vehicle_id']), updated_a)
        self.assertEqual(shared.get_vehicle(
            TENANT_B, truck_b['vehicle_id']), truck_b)

    def test_validation_secret_free_errors_no_secret_storage_and_unknown_kwargs(self):
        valid_registration = 'validation-truck'
        valid_args = dict(
            capacity_litres=30000, compartment_count=3,
            home_site_label='site_validation_alpha', actor='tenant-admin-actor')
        bad_tenants = (
            None, '', 123, 'bad tenant ' + SECRET_SENTINEL,
            SECRET_SENTINEL + ' ', 'x' * 201, 'bad\t' + SECRET_SENTINEL)
        for bad in bad_tenants:
            with self.assertRaises(VehicleValidationError) as caught:
                self.registry.create_vehicle(bad, valid_registration,
                                             **valid_args)
            self.assertEqual(str(caught.exception), 'tenant_id is invalid')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        bad_registrations = (
            None, '', 123, 'bad label', 'bad\n' + SECRET_SENTINEL,
            SECRET_SENTINEL + ' ', 'x' * 65, 'bad/slash', True)
        for bad in bad_registrations:
            with self.assertRaises(VehicleValidationError) as caught:
                self.create(bad)
            self.assertEqual(str(caught.exception),
                             'registration_label is invalid')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        bad_capacities = (
            None, True, False, 0, 0.0, -1, -0.5, '30000', float('inf'),
            float('nan'), [100], 10 ** 400, SECRET_SENTINEL)
        for bad in bad_capacities:
            with self.assertRaises(VehicleValidationError) as caught:
                self.create('bad-capacity', capacity=bad)
            self.assertEqual(
                str(caught.exception),
                'capacity_litres must be a positive finite number')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        bad_compartments = (
            None, True, False, 0, -1, 1.5, '3', 1001, [2],
            SECRET_SENTINEL)
        for bad in bad_compartments:
            with self.assertRaises(VehicleValidationError) as caught:
                self.create('bad-compartments', compartments=bad)
            self.assertEqual(
                str(caught.exception),
                'compartment_count must be an integer from 1 to %d'
                % MAX_COMPARTMENT_COUNT)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        bad_home_sites = (
            None, '', 123, '   ', True, 'bad site', 'bad\n' + SECRET_SENTINEL,
            SECRET_SENTINEL + ' ', 'x' * 129)
        for bad in bad_home_sites:
            with self.assertRaises(VehicleValidationError) as caught:
                self.create('bad-home-site', home_site=bad)
            self.assertEqual(str(caught.exception), 'home_site_label is invalid')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        bad_actors = (
            None, '', 123, '   ', 'bad\n' + SECRET_SENTINEL,
            'y' * 255, SECRET_SENTINEL + ' ')
        for bad in bad_actors:
            with self.assertRaises(VehicleValidationError) as caught:
                self.create('bad-actor', actor=bad)
            self.assertEqual(str(caught.exception), 'actor is invalid')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.registry.list_vehicles(TENANT_A),
                         {'items': [], 'count': 0})
        self.assertEqual(self.registry.list_events(TENANT_A),
                         {'items': [], 'count': 0})

        created = self.create(valid_registration)
        vehicle_id = created['vehicle_id']
        for bad_tenant in bad_tenants:
            for operation in (
                    lambda: self.registry.get_vehicle(bad_tenant, vehicle_id),
                    lambda: self.registry.list_vehicles(bad_tenant),
                    lambda: self.registry.set_status(
                        bad_tenant, vehicle_id, 'maintenance', actor='actor'),
                    lambda: self.registry.availability_for_date(
                        bad_tenant, '2026-12-21'),
                    lambda: self.registry.list_events(bad_tenant)):
                with self.assertRaises(VehicleValidationError) as caught:
                    operation()
                self.assertEqual(str(caught.exception), 'tenant_id is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_status in ('broken', 'ACTIVE', '', True, None, 123,
                           SECRET_SENTINEL, 'active '):
            with self.assertRaises(VehicleValidationError) as caught:
                self.set_status(vehicle_id, bad_status, actor='actor')
            self.assertEqual(str(caught.exception),
                             'status must be one of: active, maintenance, '
                             'retired')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad in bad_actors:
            with self.assertRaises(VehicleValidationError) as caught:
                self.registry.set_status(
                    TENANT_A, vehicle_id, 'maintenance', actor=bad)
            self.assertEqual(str(caught.exception), 'actor is invalid')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))

        bad_dates = (
            None, '', '2026-13-01', '2026-02-30', '21-12-2026',
            '2026-1-01', '2026-12-21T00:00:00', True, 123,
            datetime(2026, 12, 21), SECRET_SENTINEL)
        for bad_date in bad_dates:
            with self.assertRaises(VehicleValidationError) as caught:
                self.registry.availability_for_date(TENANT_A, bad_date)
            self.assertEqual(str(caught.exception),
                             'date must be a valid YYYY-MM-DD date')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        good_vid = 'veh_' + 'a' * 24
        for bad_windows in ('windows', {'vehicle_id': good_vid}, 123):
            with self.assertRaises(VehicleValidationError) as caught:
                self.registry.availability_for_date(
                    TENANT_A, '2026-12-21', maintenance_windows=bad_windows)
            self.assertEqual(str(caught.exception),
                             'maintenance_windows must be a list of window objects')
        too_many_windows = [
            {'vehicle_id': good_vid, 'start_at': DAY0,
             'end_at': DAY0 + 1} for _ in range(MAX_MAINTENANCE_WINDOWS + 1)]
        with self.assertRaises(VehicleValidationError) as caught:
            self.registry.availability_for_date(
                TENANT_A, '2026-12-21',
                maintenance_windows=too_many_windows)
        self.assertEqual(str(caught.exception),
                         'maintenance_windows contains too many entries')
        bad_window_entries = [
            ([None], 'maintenance window entries must contain only vehicle_id, '
                     'start_at and end_at'),
            ([{'vehicle_id': good_vid, 'start_at': DAY0}],
             'maintenance window entries must contain only vehicle_id, '
             'start_at and end_at'),
            ([{'vehicle_id': good_vid, 'start_at': DAY0, 'end_at': DAY0 + 1,
               'extra': 'x'}],
             'maintenance window entries must contain only vehicle_id, '
             'start_at and end_at'),
            ([{'vehicle_id': 'bad', 'start_at': DAY0, 'end_at': DAY0 + 1}],
             'vehicle_id is invalid'),
            ([{'vehicle_id': SECRET_SENTINEL + ' ', 'start_at': DAY0,
               'end_at': DAY0 + 1}], 'vehicle_id is invalid'),
            ([{'vehicle_id': good_vid, 'start_at': None,
               'end_at': DAY0 + 1}],
             'maintenance window start_at must be a finite number'),
            ([{'vehicle_id': good_vid, 'start_at': DAY0,
               'end_at': True}],
             'maintenance window end_at must be a finite number'),
            ([{'vehicle_id': good_vid, 'start_at': DAY0,
               'end_at': float('inf')}],
             'maintenance window end_at must be a finite number'),
            ([{'vehicle_id': good_vid, 'start_at': DAY0,
               'end_at': DAY0}],
             'maintenance window end_at must be after start_at'),
            ([{'vehicle_id': good_vid, 'start_at': DAY0 + 1,
               'end_at': DAY0}],
             'maintenance window end_at must be after start_at'),
        ]
        for windows, expected in bad_window_entries:
            with self.assertRaises(VehicleValidationError) as caught:
                self.registry.availability_for_date(
                    TENANT_A, '2026-12-21', maintenance_windows=windows)
            self.assertEqual(str(caught.exception), expected)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))

        with self.assertRaises(TypeError):
            self.registry.create_vehicle(
                TENANT_A, valid_registration, secret=SECRET_SENTINEL,
                **valid_args)
        with self.assertRaises(TypeError):
            self.registry.create_vehicle(
                TENANT_A, 'unknown-kwarg-truck', capacity_litres=100,
                compartment_count=1, home_site_label='site_home_alpha',
                actor='actor', document_content=SECRET_SENTINEL)
        with self.assertRaises(TypeError):
            self.registry.get_vehicle(TENANT_A, vehicle_id,
                                      secret=SECRET_SENTINEL)
        with self.assertRaises(TypeError):
            self.registry.list_vehicles(TENANT_A, secret=SECRET_SENTINEL)
        with self.assertRaises(TypeError):
            self.registry.set_status(TENANT_A, vehicle_id, 'maintenance',
                                     actor='actor', secret=SECRET_SENTINEL)
        with self.assertRaises(TypeError):
            self.registry.availability_for_date(
                TENANT_A, '2026-12-21', secret=SECRET_SENTINEL)
        with self.assertRaises(TypeError):
            self.registry.list_events(TENANT_A, secret=SECRET_SENTINEL)
        self.assertEqual(self.registry.get_vehicle(TENANT_A, vehicle_id),
                         created)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 1)

        tables, raw = self.db_dump()
        self.assertEqual(set(tables), {VEHICLES_TABLE, EVENTS_TABLE})
        with sqlite3.connect(self.path) as db:
            columns = []
            for table in tables:
                columns.extend(row[1] for row in db.execute(
                    'PRAGMA table_info(' + table + ')'))
        forbidden_terms = (
            'secret', 'password', 'token', 'cookie', 'credential', 'api_key',
            'apikey', 'price', 'currency', 'cost', 'billing', 'customer',
            'tier', 'email', 'note', 'reason', 'content', 'bytes', 'driver',
            'owner')
        for forbidden in forbidden_terms:
            self.assertFalse(any(forbidden in column.lower()
                                 for column in columns))
        for forbidden in ('secret', 'password', 'token', 'cookie',
                          'credential', 'price', 'currency', 'billing',
                          'customer'):
            self.assertNotIn(forbidden, raw)
        self.assertNotIn(SECRET_SENTINEL.lower(), raw)
        self.assertNotIn('document_content', raw)
        self.assertNotIn('veh_' + 'a' * 24, raw)

    def test_bad_clock_id_generator_duplicate_closed_memory_storage(self):
        with self.assertRaises(VehicleValidationError) as caught:
            PilotVehicleRegistry(self.path, now='not-callable')
        self.assertEqual(str(caught.exception), 'now must be callable')
        with self.assertRaises(VehicleValidationError) as caught:
            PilotVehicleRegistry(self.path, id_generator='not-callable')
        self.assertEqual(str(caught.exception),
                         'id_generator must be callable')

        for bad_now in (None, True, '0', float('inf'), float('nan')):
            store = PilotVehicleRegistry(
                self.path, now=lambda value=bad_now: value)
            self.addCleanup(store.close)
            for operation in (
                    lambda: store.create_vehicle(
                        TENANT_A, 'clock-truck', capacity_litres=100,
                        compartment_count=1,
                        home_site_label='site_home_alpha', actor='actor'),
                    lambda: store.set_status(
                        TENANT_A, VEHICLE_ID_ONE, 'maintenance', actor='actor'),
                    lambda: store.availability_for_date(
                        TENANT_A, '2026-12-21')):
                with self.assertRaises(VehicleRegistryError) as caught:
                    operation()
                self.assertEqual(str(caught.exception),
                                 'Vehicle clock is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))

        def raising_clock():
            raise RuntimeError(SECRET_SENTINEL)

        raising_store = PilotVehicleRegistry(self.path, now=raising_clock)
        self.addCleanup(raising_store.close)
        with self.assertRaises(VehicleRegistryError) as caught:
            raising_store.create_vehicle(
                TENANT_A, 'clock-truck', capacity_litres=100,
                compartment_count=1, home_site_label='site_home_alpha',
                actor='actor')
        self.assertEqual(str(caught.exception), 'Vehicle clock is invalid')
        self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.registry.list_vehicles(TENANT_A)['count'], 0)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 0)

        bad_generators = (
            lambda: SECRET_SENTINEL,
            lambda: 123,
            lambda: 'veh_short',
            lambda: 'VEH_' + 'a' * 24,
            lambda: 'veh_' + 'g' * 24,
            lambda: 'veh_' + 'a' * 23,
        )
        for generator in bad_generators:
            store = PilotVehicleRegistry(
                self.path, now=lambda: T0, id_generator=generator)
            self.addCleanup(store.close)
            with self.assertRaises(VehicleRegistryError) as caught:
                store.create_vehicle(
                    TENANT_A, 'clock-truck', capacity_litres=100,
                    compartment_count=1, home_site_label='site_home_alpha',
                    actor='actor')
            self.assertEqual(str(caught.exception),
                             'Vehicle id generator is invalid')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))

        def raising_generator():
            raise RuntimeError(SECRET_SENTINEL)

        raising_gen_store = PilotVehicleRegistry(
            self.path, now=lambda: T0, id_generator=raising_generator)
        self.addCleanup(raising_gen_store.close)
        with self.assertRaises(VehicleRegistryError) as caught:
            raising_gen_store.create_vehicle(
                TENANT_A, 'clock-truck', capacity_litres=100,
                compartment_count=1, home_site_label='site_home_alpha',
                actor='actor')
        self.assertEqual(str(caught.exception),
                         'Vehicle id generator is invalid')
        self.assertNotIn(SECRET_SENTINEL, str(caught.exception))

        duplicate_path = self.root / 'duplicate.sqlite3'
        duplicate = PilotVehicleRegistry(
            duplicate_path, now=lambda: self.clock[0],
            id_generator=lambda: 'veh_' + 'a' * 24)
        self.addCleanup(duplicate.close)
        first = duplicate.create_vehicle(
            TENANT_A, 'first-truck', capacity_litres=100,
            compartment_count=1, home_site_label='site_home_alpha',
            actor='actor')
        self.assertEqual(first['vehicle_id'], 'veh_' + 'a' * 24)
        with self.assertRaises(VehicleStorageError) as caught:
            duplicate.create_vehicle(
                TENANT_A, 'second-truck', capacity_litres=100,
                compartment_count=1, home_site_label='site_home_alpha',
                actor='actor')
        self.assertEqual(str(caught.exception),
                         'Could not allocate vehicle id')
        self.assertEqual(duplicate.list_vehicles(TENANT_A)['count'], 1)
        self.assertEqual(duplicate.list_events(TENANT_A)['count'], 1)
        self.assertIsNone(duplicate.get_vehicle(
            TENANT_A, 'veh_' + 'b' * 24))
        updated = duplicate.set_status(
            TENANT_A, 'veh_' + 'a' * 24, 'maintenance', actor='updater')
        self.assertEqual(updated['status'], 'maintenance')
        self.assertEqual(duplicate.list_events(TENANT_A)['count'], 2)

        closed = PilotVehicleRegistry(
            self.root / 'closed.sqlite3', now=lambda: self.clock[0])
        closed.close()
        for operation in (
                lambda: closed.create_vehicle(
                    TENANT_A, 'closed-truck', capacity_litres=100,
                    compartment_count=1, home_site_label='site_home_alpha',
                    actor='actor'),
                lambda: closed.get_vehicle(TENANT_A, VEHICLE_ID_ONE),
                lambda: closed.list_vehicles(TENANT_A),
                lambda: closed.set_status(
                    TENANT_A, VEHICLE_ID_ONE, 'maintenance', actor='actor'),
                lambda: closed.availability_for_date(
                    TENANT_A, '2026-12-21'),
                lambda: closed.list_events(TENANT_A)):
            with self.assertRaises(VehicleStorageError) as caught:
                operation()
            self.assertEqual(str(caught.exception),
                             'Vehicle storage unavailable')

        with PilotVehicleRegistry(
                ':memory:', now=lambda: T0,
                id_generator=lambda: 'veh_' + 'b' * 24) as memory_store:
            stored = memory_store.create_vehicle(
                TENANT_A, 'memory-truck', capacity_litres=100,
                compartment_count=1, home_site_label='site_home_alpha',
                actor='memory-actor')
            self.assertEqual(stored['vehicle_id'], 'veh_' + 'b' * 24)
            self.assertEqual(
                memory_store.get_vehicle(TENANT_A, stored['vehicle_id']),
                stored)
            self.assertEqual(
                memory_store.list_vehicles(TENANT_A)['count'], 1)
            maintained = memory_store.set_status(
                TENANT_A, stored['vehicle_id'], 'maintenance',
                actor='memory-actor')
            self.assertEqual(maintained['status'], 'maintenance')
            available = memory_store.availability_for_date(
                TENANT_A, '2026-12-21')
            self.assertEqual(available['available_count'], 0)
            self.assertEqual(available['unavailable_count'], 1)
            self.assertEqual(memory_store.list_events(TENANT_A)['count'], 2)
        with self.assertRaises(VehicleStorageError):
            memory_store.list_vehicles(TENANT_A)

    def test_persistence_reopen_permissions_triggers_and_restart_isolation(self):
        truck_a = self.create(
            'alpha-truck', tenant=TENANT_A, capacity=45000, compartments=3,
            home_site='site_home_alpha', actor='a-actor')
        truck_b = self.create(
            'bravo-truck', tenant=TENANT_B, capacity=30000, compartments=2,
            home_site='site_home_beta', actor='b-actor')
        self.advance(5)
        a_maintenance = self.set_status(
            truck_a['vehicle_id'], 'maintenance', tenant=TENANT_A,
            actor='a-maint')
        b_retired = self.set_status(
            truck_b['vehicle_id'], 'retired', tenant=TENANT_B,
            actor='b-retire')
        events_a_before = self.registry.list_events(TENANT_A)
        events_b_before = self.registry.list_events(TENANT_B)
        self.assertEqual(events_a_before['count'], 2)
        self.assertEqual(events_b_before['count'], 2)
        self.registry.close()

        self.advance(100)
        reopened = PilotVehicleRegistry(
            self.path, now=lambda: self.clock[0],
            id_generator=lambda: 'veh_' + 'b' * 24)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.get_vehicle(
            TENANT_A, truck_a['vehicle_id']), a_maintenance)
        self.assertEqual(reopened.get_vehicle(
            TENANT_B, truck_b['vehicle_id']), b_retired)
        self.assertIsNone(reopened.get_vehicle(
            TENANT_A, truck_b['vehicle_id']))
        self.assertEqual(reopened.list_events(TENANT_A), events_a_before)
        self.assertEqual(reopened.list_events(TENANT_B), events_b_before)
        with self.assertRaises(VehicleStateError) as caught:
            reopened.set_status(TENANT_B, truck_b['vehicle_id'], 'active',
                                actor='b-actor')
        self.assertEqual(str(caught.exception),
                         'Retired vehicle cannot change status')
        self.assertEqual(reopened.get_vehicle(
            TENANT_A, truck_a['vehicle_id']), a_maintenance)

        stale_availability = reopened.availability_for_date(
            TENANT_A, '2026-12-21')
        self.assertEqual(stale_availability['checked_at'], T0 + 105)
        self.assertEqual(stale_availability['total_count'], 1)
        self.assertEqual(stale_availability['available_count'], 0)
        self.assertEqual(stale_availability['unavailable_count'], 1)
        self.assertEqual(
            stale_availability['unavailable_vehicles'][0]['reasons'],
            ['maintenance_status'])

        fresh = reopened.create_vehicle(
            TENANT_A, 'fresh-truck', capacity_litres=10000,
            compartment_count=2, home_site_label='site_home_alpha',
            actor='fresh-actor')
        self.assertEqual(fresh['vehicle_id'], 'veh_' + 'b' * 24)
        self.assertEqual(fresh['status'], 'active')
        self.assertEqual(reopened.list_vehicles(TENANT_A)['count'], 2)
        self.assertEqual(reopened.list_vehicles(TENANT_B)['count'], 1)
        self.assertEqual(reopened.list_events(TENANT_A)['count'], 3)
        self.assertEqual(reopened.list_events(TENANT_B)['count'], 2)
        after_availability = reopened.availability_for_date(
            TENANT_A, '2026-12-21',
            maintenance_windows=[{
                'vehicle_id': fresh['vehicle_id'],
                'start_at': DAY0 + 10, 'end_at': DAY0 + 20,
            }])
        self.assertEqual(after_availability['checked_at'], T0 + 105)
        self.assertEqual(after_availability['total_count'], 2)
        self.assertEqual(after_availability['available_count'], 0)
        self.assertEqual(after_availability['unavailable_count'], 2)
        self.assertEqual(
            after_availability['maintenance_window_vehicle_ids'],
            [fresh['vehicle_id']])
        self.assertEqual(stat.S_IMODE(os.stat(self.root).st_mode) & 0o077, 0)
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode) & 0o077, 0)

        before_a = reopened.get_vehicle(TENANT_A, truck_a['vehicle_id'])
        before_b = reopened.get_vehicle(TENANT_B, truck_b['vehicle_id'])
        before_fresh = reopened.get_vehicle(TENANT_A, fresh['vehicle_id'])
        before_events_a = reopened.list_events(TENANT_A)
        before_events_b = reopened.list_events(TENANT_B)
        statements = (
            "UPDATE " + EVENTS_TABLE + " SET actor='tamper'",
            'DELETE FROM ' + EVENTS_TABLE,
            'DELETE FROM ' + VEHICLES_TABLE,
            "UPDATE " + VEHICLES_TABLE +
            " SET registration_label='tamper' WHERE tenant_id=? AND vehicle_id=?",
            "UPDATE " + VEHICLES_TABLE +
            " SET capacity_litres=1 WHERE tenant_id=? AND vehicle_id=?",
            "UPDATE " + VEHICLES_TABLE +
            " SET compartment_count=99 WHERE tenant_id=? AND vehicle_id=?",
            "UPDATE " + VEHICLES_TABLE +
            " SET status_changed_by='tamper' WHERE tenant_id=? AND vehicle_id=?",
            "UPDATE " + VEHICLES_TABLE +
            " SET raw_status='active' WHERE tenant_id=? AND vehicle_id=?",
            "UPDATE " + VEHICLES_TABLE +
            " SET raw_status='retired' WHERE tenant_id=? AND vehicle_id=?",
        )
        with sqlite3.connect(self.path) as db:
            for index, statement in enumerate(statements):
                params = ()
                if 'tenant_id=?' in statement:
                    if index == 7:
                        params = (TENANT_B, truck_b['vehicle_id'])
                    elif index == 8:
                        params = (TENANT_A, fresh['vehicle_id'])
                    else:
                        params = (TENANT_A, truck_a['vehicle_id'])
                with self.assertRaises(sqlite3.DatabaseError):
                    db.execute(statement, params)
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(
                    "UPDATE " + VEHICLES_TABLE +
                    " SET raw_status='active', updated_at=?, updated_by='tamper',"
                    " status_changed_at=?, status_changed_by='tamper'"
                    " WHERE tenant_id=? AND vehicle_id=?",
                    (T0 + 200, T0 + 200, TENANT_B, truck_b['vehicle_id']))
        self.assertEqual(
            reopened.get_vehicle(TENANT_A, truck_a['vehicle_id']), before_a)
        self.assertEqual(
            reopened.get_vehicle(TENANT_B, truck_b['vehicle_id']), before_b)
        self.assertEqual(
            reopened.get_vehicle(TENANT_A, fresh['vehicle_id']), before_fresh)
        self.assertEqual(reopened.list_events(TENANT_A), before_events_a)
        self.assertEqual(reopened.list_events(TENANT_B), before_events_b)
        after_tamper_availability = reopened.availability_for_date(
            TENANT_A, '2026-12-21')
        self.assertEqual(after_tamper_availability['available_count'], 1)
        self.assertEqual(
            after_tamper_availability['available_vehicles'][0]['vehicle_id'],
            fresh['vehicle_id'])
        tables, raw = self.db_dump()
        self.assertEqual(set(tables), {VEHICLES_TABLE, EVENTS_TABLE})
        self.assertNotIn(SECRET_SENTINEL.lower(), raw)
        self.assertNotIn('password', raw)
        self.assertNotIn('token', raw)
        self.assertEqual({path.name for path in self.root.iterdir()},
                         {'vehicles.sqlite3'})
        reopened.close()
        with self.assertRaises(VehicleStorageError):
            reopened.list_vehicles(TENANT_A)
        self.assertEqual(truck_a['tenant_id'], TENANT_A)
        self.assertEqual(truck_b['tenant_id'], TENANT_B)


if __name__ == '__main__':
    unittest.main()
