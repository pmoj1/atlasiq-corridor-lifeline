"""A363 deterministic synthetic tests for the pilot driver/operator registry.

Disposable temp SQLite files, injected deterministic clock/id generator and
synthetic tenant/actor/name/licence/class/expiry/home-site fixtures only. No
real people, personal information, prices, customers, network/provider/email/
deployment calls or secrets are used.
"""
from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline.pilot_driver_registry import (
    DEFAULT_WARNING_DAYS,
    DRIVERS_TABLE,
    DRIVER_ID_PATTERN,
    DRIVER_STATUSES,
    EVENTS_TABLE,
    EVENT_ACTIONS,
    MAX_WARNING_DAYS,
    PilotDriverRegistry,
    DriverConflictError,
    DriverNotFoundError,
    DriverRegistryError,
    DriverStorageError,
    DriverValidationError,
)

T0 = 1_797_811_200.0  # 2026-12-21T00:00:00Z
TODAY = date(2026, 12, 21)
TENANT_A = 'ten_a363_alpha'
TENANT_B = 'ten_a363_bravo'
TENANT_C = 'ten_a363_charlie'
DRIVER_ID_ONE = 'drv_' + '0' * 23 + '1'
SECRET_SENTINEL = 'SYNTHETIC-A363-SECRET-9c42'
DRIVER_RE = re.compile(DRIVER_ID_PATTERN)
DRIVER_KEYS = {
    'driver_id', 'tenant_id', 'name_label', 'licence_label',
    'licence_class_label', 'licence_expiry_date', 'home_site_label',
    'status', 'created_at', 'created_by', 'updated_at', 'updated_by',
    'status_changed_at', 'status_changed_by',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'driver_id', 'action', 'actor', 'at',
    'detail',
}
WARNING_RESULT_KEYS = {
    'tenant_id', 'as_of_date', 'horizon_date', 'warning_days', 'checked_at',
    'include_non_active', 'considered_count', 'total_warnings',
    'expired_count', 'expiring_soon_count', 'items', 'count',
}
WARNING_ITEM_KEYS = {'driver', 'days_until_expiry', 'is_expired', 'warning'}


def day_offset(days):
    return (TODAY + timedelta(days=days)).isoformat()


class DriverBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / 'drivers.sqlite3'
        self.clock = [T0]
        self._sequence = 0

        def next_id():
            self._sequence += 1
            return 'drv_%024x' % self._sequence

        self.registry = PilotDriverRegistry(
            self.path, now=lambda: self.clock[0], id_generator=next_id)
        self.addCleanup(self.registry.close)

    def advance(self, seconds):
        self.clock[0] += seconds

    def create(self, name='driver-alpha-01', *, tenant=TENANT_A,
               licence='licence-synthetic-001',
               licence_class='class_hc_synthetic', expiry='2027-01-15',
               home_site='site_home_alpha', actor='tenant-admin-actor'):
        return self.registry.create_driver(
            tenant, name, licence_label=licence,
            licence_class_label=licence_class,
            licence_expiry_date=expiry, home_site_label=home_site,
            actor=actor)

    def set_status(self, driver_id, status, *, tenant=TENANT_A,
                   actor='tenant-admin-actor'):
        return self.registry.set_status(
            tenant, driver_id, status, actor=actor)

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


class DriverLifecycleTests(DriverBase):
    def test_create_driver_fields_uniqueness_dates_and_exact_events(self):
        created = self.create()
        self.assertEqual(set(created), DRIVER_KEYS)
        self.assertRegex(created['driver_id'], DRIVER_RE)
        self.assertEqual(created['driver_id'], DRIVER_ID_ONE)
        self.assertEqual(created['tenant_id'], TENANT_A)
        self.assertEqual(created['name_label'], 'driver-alpha-01')
        self.assertEqual(created['licence_label'], 'licence-synthetic-001')
        self.assertEqual(created['licence_class_label'],
                         'class_hc_synthetic')
        self.assertEqual(created['licence_expiry_date'], '2027-01-15')
        self.assertEqual(created['home_site_label'], 'site_home_alpha')
        self.assertEqual(created['status'], 'active')
        self.assertEqual(created['created_at'], T0)
        self.assertEqual(created['created_by'], 'tenant-admin-actor')
        self.assertEqual(created['updated_at'], T0)
        self.assertEqual(created['updated_by'], 'tenant-admin-actor')
        self.assertIsNone(created['status_changed_at'])
        self.assertIsNone(created['status_changed_by'])
        for forbidden in ('price', 'currency', 'cost', 'billing', 'customer',
                          'secret', 'password', 'token', 'email', 'phone',
                          'address', 'dob', 'date_of_birth', 'content'):
            self.assertNotIn(forbidden, json.dumps(created).lower())
        self.assertEqual(self.registry.get_driver(
            TENANT_A, DRIVER_ID_ONE), created)
        self.assertEqual(self.registry.list_drivers(TENANT_A),
                         {'items': [created], 'count': 1})
        self.assertIsNone(self.registry.get_driver(
            TENANT_A, 'drv_' + 'f' * 24))
        events = self.registry.list_events(TENANT_A)
        self.assertEqual(events['count'], 1)
        event = events['items'][0]
        self.assertEqual(set(event), EVENT_KEYS)
        self.assertEqual(event['event_id'], 1)
        self.assertEqual(event['tenant_id'], TENANT_A)
        self.assertEqual(event['driver_id'], DRIVER_ID_ONE)
        self.assertEqual(event['action'], 'driver_created')
        self.assertEqual(event['actor'], 'tenant-admin-actor')
        self.assertEqual(event['at'], T0)
        self.assertEqual(event['detail'], {
            'licence_class_label': 'class_hc_synthetic',
            'licence_expiry_date': '2027-01-15',
            'home_site_label': 'site_home_alpha',
        })
        self.assertEqual({path.name for path in self.root.iterdir()},
                         {'drivers.sqlite3'})

        with self.assertRaises(DriverConflictError) as caught:
            self.create()
        self.assertEqual(str(caught.exception),
                         'Licence label already exists for this tenant')
        self.assertNotIn('licence-synthetic-001', str(caught.exception))
        with self.assertRaises(DriverConflictError) as caught:
            self.create('driver-other', licence='LICENCE-SYNTHETIC-001')
        self.assertEqual(str(caught.exception),
                         'Licence label already exists for this tenant')
        self.assertNotIn('LICENCE-SYNTHETIC-001', str(caught.exception))
        self.assertEqual(self.registry.list_drivers(TENANT_A)['count'], 1)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 1)

        # Same licence label is independent in another tenant.
        other = self.create(
            'driver-bravo', tenant=TENANT_B, licence='licence-synthetic-001',
            licence_class='class_mc_synthetic', expiry='2027-02-01',
            home_site='site_home_beta', actor='b-actor')
        self.assertEqual(other['driver_id'], 'drv_' + '0' * 23 + '2')
        self.assertEqual(other['tenant_id'], TENANT_B)
        self.assertEqual(self.registry.get_driver(TENANT_A, DRIVER_ID_ONE),
                         created)
        self.assertEqual(self.registry.get_driver(
            TENANT_B, other['driver_id']), other)
        self.assertEqual(self.registry.list_drivers(TENANT_A)['count'], 1)
        self.assertEqual(self.registry.list_drivers(TENANT_B)['count'], 1)
        self.assertEqual(self.registry.list_events(TENANT_B)['count'], 1)

        # datetime.date expiry input is normalized to canonical YYYY-MM-DD.
        date_input = self.create(
            'driver-date-object', licence='licence-date-object',
            licence_class='class-hc', expiry=date(2027, 3, 15),
            home_site='site_home_gamma')
        self.assertEqual(date_input['driver_id'], 'drv_' + '0' * 23 + '3')
        self.assertEqual(date_input['licence_expiry_date'], '2027-03-15')
        for bad_expiry in (
                None, '', '2027-13-01', '2027-02-30', '15-01-2027',
                '2027-1-15', '2027-01-15T00:00:00', True, 123,
                datetime(2027, 1, 15), SECRET_SENTINEL):
            with self.assertRaises(DriverValidationError) as caught:
                self.create('bad-expiry', licence='licence-bad-expiry',
                            expiry=bad_expiry)
            self.assertEqual(
                str(caught.exception),
                'licence_expiry_date must be a valid YYYY-MM-DD date')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.registry.list_drivers(TENANT_A)['count'], 2)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 2)
        self.assertEqual(self.registry.list_drivers(TENANT_C),
                         {'items': [], 'count': 0})
        self.assertEqual(self.registry.list_events(TENANT_C),
                         {'items': [], 'count': 0})
        self.assertEqual(set(DRIVER_STATUSES),
                         {'active', 'suspended', 'inactive'})
        self.assertEqual(set(EVENT_ACTIONS),
                         {'driver_created', 'status_changed'})
        self.assertEqual(DEFAULT_WARNING_DAYS, 30)

    def test_status_lifecycle_active_suspended_inactive_idempotent_and_errors(self):
        first = self.create('status-alpha')
        driver_id = first['driver_id']
        self.advance(10)
        suspended = self.set_status(driver_id, 'suspended',
                                    actor='suspend-actor')
        self.assertEqual(suspended['status'], 'suspended')
        self.assertEqual(suspended['updated_at'], T0 + 10)
        self.assertEqual(suspended['updated_by'], 'suspend-actor')
        self.assertEqual(suspended['status_changed_at'], T0 + 10)
        self.assertEqual(suspended['status_changed_by'], 'suspend-actor')
        self.assertEqual(suspended['created_at'], T0)
        self.assertEqual(suspended['created_by'], 'tenant-admin-actor')
        events = self.registry.list_events(TENANT_A)
        self.assertEqual([item['action'] for item in events['items']],
                         ['driver_created', 'status_changed'])
        self.assertEqual(events['items'][1]['detail'],
                         {'previous_status': 'active',
                          'status': 'suspended'})
        self.assertEqual(events['items'][1]['actor'], 'suspend-actor')
        self.assertEqual(events['items'][1]['at'], T0 + 10)

        self.advance(10)
        repeated = self.set_status(driver_id, 'suspended',
                                   actor='different-actor')
        self.assertEqual(repeated, suspended)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 2)

        self.advance(10)
        restored = self.set_status(driver_id, 'active', actor='restore-actor')
        self.assertEqual(restored['status'], 'active')
        self.assertEqual(restored['updated_at'], T0 + 30)
        self.assertEqual(restored['updated_by'], 'restore-actor')
        self.assertEqual(restored['status_changed_at'], T0 + 30)
        self.assertEqual(restored['status_changed_by'], 'restore-actor')
        events = self.registry.list_events(TENANT_A)
        self.assertEqual(events['count'], 3)
        self.assertEqual(events['items'][2]['detail'],
                         {'previous_status': 'suspended', 'status': 'active'})

        self.advance(10)
        inactive = self.set_status(driver_id, 'inactive',
                                   actor='inactive-actor')
        self.assertEqual(inactive['status'], 'inactive')
        self.assertEqual(inactive['updated_at'], T0 + 40)
        self.assertEqual(inactive['updated_by'], 'inactive-actor')
        self.assertEqual(inactive['status_changed_at'], T0 + 40)
        events = self.registry.list_events(TENANT_A)
        self.assertEqual(events['count'], 4)
        self.assertEqual(events['items'][3]['detail'],
                         {'previous_status': 'active', 'status': 'inactive'})
        repeated_inactive = self.set_status(driver_id, 'inactive',
                                           actor='other-actor')
        self.assertEqual(repeated_inactive, inactive)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 4)

        self.advance(10)
        resuspended = self.set_status(driver_id, 'suspended',
                                      actor='suspend-2')
        self.assertEqual(resuspended['status'], 'suspended')
        self.assertEqual(resuspended['updated_at'], T0 + 50)
        events = self.registry.list_events(TENANT_A)
        self.assertEqual(events['count'], 5)
        self.assertEqual(events['items'][4]['detail'],
                         {'previous_status': 'inactive',
                          'status': 'suspended'})
        self.advance(10)
        reactivated = self.set_status(driver_id, 'active',
                                      actor='restore-2')
        self.assertEqual(reactivated['status'], 'active')
        self.assertEqual(reactivated['updated_at'], T0 + 60)
        events = self.registry.list_events(TENANT_A)
        self.assertEqual(events['count'], 6)
        self.assertEqual(events['items'][5]['detail'],
                         {'previous_status': 'suspended',
                          'status': 'active'})
        self.assertEqual(self.registry.get_driver(TENANT_A, driver_id),
                         reactivated)

        with self.assertRaises(DriverNotFoundError) as caught:
            self.set_status('drv_' + 'f' * 24, 'suspended')
        self.assertEqual(str(caught.exception), 'Driver not found')
        self.assertNotIn('drv_' + 'f' * 24, str(caught.exception))
        with self.assertRaises(DriverNotFoundError) as caught:
            self.set_status(driver_id, 'suspended', tenant=TENANT_B,
                            actor='b-actor')
        self.assertEqual(str(caught.exception), 'Driver not found')
        self.assertNotIn(driver_id, str(caught.exception))
        self.assertNotIn(TENANT_A, str(caught.exception))
        self.assertNotIn('b-actor', str(caught.exception))
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 6)
        self.assertEqual(self.registry.list_events(TENANT_B)['count'], 0)

        for bad_status in ('broken', 'ACTIVE', '', True, None, 123,
                           SECRET_SENTINEL, 'active '):
            with self.assertRaises(DriverValidationError) as caught:
                self.set_status(driver_id, bad_status, actor='actor')
            self.assertEqual(str(caught.exception),
                             'status must be one of: active, suspended, '
                             'inactive')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        with self.assertRaises(DriverValidationError) as caught:
            self.set_status(driver_id, 'suspended', actor='bad\n' + SECRET_SENTINEL)
        self.assertEqual(str(caught.exception), 'actor is invalid')
        self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 6)
        self.assertEqual(self.registry.get_driver(TENANT_A, driver_id),
                         reactivated)

    def test_expiry_warnings_with_injected_clock_boundaries_statuses_and_order(self):
        expired = self.create(
            'driver-expired', licence='licence-expired',
            licence_class='class_hc', expiry=day_offset(-5),
            home_site='site_home_alpha')
        today_driver = self.create(
            'driver-today', licence='licence-today',
            licence_class='class_hc', expiry=day_offset(0),
            home_site='site_home_alpha')
        horizon = self.create(
            'driver-horizon', licence='licence-horizon',
            licence_class='class_mc', expiry=day_offset(30),
            home_site='site_home_beta')
        beyond = self.create(
            'driver-beyond', licence='licence-beyond',
            licence_class='class_mc', expiry=day_offset(31),
            home_site='site_home_beta')
        suspended = self.create(
            'driver-suspended', licence='licence-suspended',
            licence_class='class_hc', expiry=day_offset(1),
            home_site='site_home_alpha')
        self.set_status(suspended['driver_id'], 'suspended',
                        actor='suspend-actor')
        inactive = self.create(
            'driver-inactive', licence='licence-inactive',
            licence_class='class_hc', expiry=day_offset(-100),
            home_site='site_home_beta')
        self.set_status(inactive['driver_id'], 'inactive',
                        actor='inactive-actor')
        events_before = self.registry.list_events(TENANT_A)['count']
        self.assertEqual(events_before, 8)

        result = self.registry.expiry_warnings(TENANT_A)
        self.assertEqual(set(result), WARNING_RESULT_KEYS)
        self.assertEqual(result['tenant_id'], TENANT_A)
        self.assertEqual(result['as_of_date'], '2026-12-21')
        self.assertEqual(result['horizon_date'], day_offset(30))
        self.assertEqual(result['warning_days'], 30)
        self.assertEqual(result['checked_at'], T0)
        self.assertIs(result['include_non_active'], False)
        self.assertEqual(result['considered_count'], 4)
        self.assertEqual(result['total_warnings'], 3)
        self.assertEqual(result['expired_count'], 1)
        self.assertEqual(result['expiring_soon_count'], 2)
        self.assertEqual(result['count'], 3)
        self.assertEqual(
            [item['driver']['name_label'] for item in result['items']],
            ['driver-expired', 'driver-today', 'driver-horizon'])
        self.assertEqual([item['days_until_expiry'] for item in result['items']],
                         [-5, 0, 30])
        self.assertEqual([item['is_expired'] for item in result['items']],
                         [True, False, False])
        self.assertEqual([item['warning'] for item in result['items']],
                         ['expired', 'expiring_soon', 'expiring_soon'])
        for item in result['items']:
            self.assertEqual(set(item), WARNING_ITEM_KEYS)
            self.assertEqual(set(item['driver']), DRIVER_KEYS)
        self.assertEqual(result['items'][0]['driver'], expired)
        self.assertEqual(result['items'][1]['driver'], today_driver)
        self.assertEqual(result['items'][2]['driver'], horizon)

        non_active = self.registry.expiry_warnings(
            TENANT_A, include_non_active=True)
        self.assertIs(non_active['include_non_active'], True)
        self.assertEqual(non_active['considered_count'], 6)
        self.assertEqual(non_active['total_warnings'], 5)
        self.assertEqual(non_active['expired_count'], 2)
        self.assertEqual(non_active['expiring_soon_count'], 3)
        self.assertEqual(
            [item['driver']['name_label'] for item in non_active['items']],
            ['driver-inactive', 'driver-expired', 'driver-today',
             'driver-suspended', 'driver-horizon'])
        self.assertEqual(
            [item['days_until_expiry'] for item in non_active['items']],
            [-100, -5, 0, 1, 30])
        self.assertEqual(
            [item['warning'] for item in non_active['items']],
            ['expired', 'expired', 'expiring_soon', 'expiring_soon',
             'expiring_soon'])

        zero_days = self.registry.expiry_warnings(TENANT_A, warning_days=0)
        self.assertEqual(zero_days['horizon_date'], '2026-12-21')
        self.assertEqual(zero_days['considered_count'], 4)
        self.assertEqual(zero_days['total_warnings'], 2)
        self.assertEqual(zero_days['expired_count'], 1)
        self.assertEqual(zero_days['expiring_soon_count'], 1)
        self.assertEqual(
            [item['driver']['name_label'] for item in zero_days['items']],
            ['driver-expired', 'driver-today'])

        wide = self.registry.expiry_warnings(TENANT_A, warning_days=31)
        self.assertEqual(wide['horizon_date'], day_offset(31))
        self.assertEqual(wide['total_warnings'], 4)
        self.assertEqual(wide['expired_count'], 1)
        self.assertEqual(wide['expiring_soon_count'], 3)
        self.assertEqual(
            [item['driver']['name_label'] for item in wide['items']],
            ['driver-expired', 'driver-today', 'driver-horizon',
             'driver-beyond'])
        self.assertEqual(wide['items'][3]['days_until_expiry'], 31)
        self.assertEqual(wide['items'][3]['driver'], beyond)

        page = self.registry.expiry_warnings(TENANT_A, limit=1, offset=1)
        self.assertEqual(page['count'], 1)
        self.assertEqual(page['items'][0]['driver']['name_label'],
                         'driver-today')
        self.assertEqual(page['total_warnings'], 3)
        self.assertEqual(page['expired_count'], 1)
        self.assertEqual(page['expiring_soon_count'], 2)
        self.assertEqual(page['considered_count'], 4)

        self.advance(2 * 86400)
        later = self.registry.expiry_warnings(TENANT_A)
        self.assertEqual(later['checked_at'], T0 + 2 * 86400)
        self.assertEqual(later['as_of_date'], (TODAY + timedelta(days=2)).isoformat())
        self.assertEqual(later['horizon_date'],
                         (TODAY + timedelta(days=32)).isoformat())
        self.assertEqual(later['considered_count'], 4)
        self.assertEqual(later['total_warnings'], 4)
        self.assertEqual(later['expired_count'], 2)
        self.assertEqual(later['expiring_soon_count'], 2)
        self.assertEqual(
            [item['driver']['name_label'] for item in later['items']],
            ['driver-expired', 'driver-today', 'driver-horizon',
             'driver-beyond'])
        self.assertEqual([item['days_until_expiry'] for item in later['items']],
                         [-7, -2, 28, 29])
        self.assertEqual([item['is_expired'] for item in later['items']],
                         [True, True, False, False])

        empty = self.registry.expiry_warnings(TENANT_C)
        self.assertEqual(set(empty), WARNING_RESULT_KEYS)
        self.assertEqual(empty['tenant_id'], TENANT_C)
        self.assertEqual(empty['checked_at'], T0 + 2 * 86400)
        self.assertEqual(empty['considered_count'], 0)
        self.assertEqual(empty['total_warnings'], 0)
        self.assertEqual(empty['expired_count'], 0)
        self.assertEqual(empty['expiring_soon_count'], 0)
        self.assertEqual(empty['items'], [])
        self.assertEqual(empty['count'], 0)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'],
                         events_before)
        self.assertEqual(self.registry.list_drivers(TENANT_A)['count'], 6)
        tables, _ = self.db_dump()
        self.assertEqual(set(tables), {DRIVERS_TABLE, EVENTS_TABLE})

    def test_list_filters_pagination_ordering_and_validation(self):
        zeta = self.create(
            'zeta-driver', licence='licence-zeta', licence_class='class-hc',
            expiry='2027-06-30', home_site='site_home_alpha')
        self.advance(1)
        alpha = self.create(
            'Alpha-Driver', licence='licence-alpha', licence_class='class-mc',
            expiry='2027-05-01', home_site='site_home_beta')
        self.advance(1)
        beta = self.create(
            'beta_driver', licence='licence-beta', licence_class='class-hc',
            expiry='2027-04-01', home_site='site_home_alpha')
        self.set_status(beta['driver_id'], 'suspended', actor='suspend-actor')
        self.advance(1)
        delta = self.create(
            'delta.driver', licence='licence-delta', licence_class='class-mc',
            expiry='2027-03-01', home_site='site_home_alpha')
        self.set_status(delta['driver_id'], 'inactive', actor='inactive-actor')

        listing = self.registry.list_drivers(TENANT_A)
        self.assertEqual(listing['count'], 4)
        self.assertEqual(
            [item['name_label'] for item in listing['items']],
            ['Alpha-Driver', 'beta_driver', 'delta.driver', 'zeta-driver'])
        self.assertEqual([item['status'] for item in listing['items']],
                         ['active', 'suspended', 'inactive', 'active'])
        self.assertEqual(
            [item['name_label'] for item in self.registry.list_drivers(
                TENANT_A, status='active')['items']],
            ['Alpha-Driver', 'zeta-driver'])
        self.assertEqual(
            [item['name_label'] for item in self.registry.list_drivers(
                TENANT_A, status='suspended')['items']],
            ['beta_driver'])
        self.assertEqual(
            [item['name_label'] for item in self.registry.list_drivers(
                TENANT_A, status='inactive')['items']],
            ['delta.driver'])
        self.assertEqual(
            [item['name_label'] for item in self.registry.list_drivers(
                TENANT_A, home_site_label='site_home_alpha')['items']],
            ['beta_driver', 'delta.driver', 'zeta-driver'])
        self.assertEqual(
            [item['name_label'] for item in self.registry.list_drivers(
                TENANT_A, licence_class_label='class-hc')['items']],
            ['beta_driver', 'zeta-driver'])
        self.assertEqual(
            [item['name_label'] for item in self.registry.list_drivers(
                TENANT_A, licence_class_label='class-mc')['items']],
            ['Alpha-Driver', 'delta.driver'])
        self.assertEqual(
            [item['name_label'] for item in self.registry.list_drivers(
                TENANT_A, status='active', licence_class_label='class-hc',
                home_site_label='site_home_alpha')['items']],
            ['zeta-driver'])
        self.assertEqual(
            [item['name_label'] for item in self.registry.list_drivers(
                TENANT_A, status='active',
                home_site_label='site_home_beta')['items']],
            ['Alpha-Driver'])
        self.assertEqual(
            [item['name_label'] for item in self.registry.list_drivers(
                TENANT_A, licence_class_label='class-mc',
                home_site_label='site_home_alpha')['items']],
            ['delta.driver'])
        page = self.registry.list_drivers(TENANT_A, limit=2, offset=1)
        self.assertEqual([item['name_label'] for item in page['items']],
                         ['beta_driver', 'delta.driver'])
        tail = self.registry.list_drivers(TENANT_A, limit=2, offset=2)
        self.assertEqual([item['name_label'] for item in tail['items']],
                         ['delta.driver', 'zeta-driver'])
        self.assertEqual(
            self.registry.list_drivers(TENANT_A, offset=10)['count'], 0)
        self.assertEqual(
            self.registry.list_drivers(TENANT_A, limit=500)['count'], 4)
        self.assertEqual(self.registry.list_drivers(TENANT_C),
                         {'items': [], 'count': 0})

        events = self.registry.list_events(TENANT_A)
        self.assertEqual(events['count'], 6)
        self.assertEqual([item['action'] for item in events['items']],
                         ['driver_created', 'driver_created',
                          'driver_created', 'status_changed',
                          'driver_created', 'status_changed'])
        self.assertEqual(
            [item['action'] for item in self.registry.list_events(
                TENANT_A, driver_id=alpha['driver_id'])['items']],
            ['driver_created'])
        self.assertEqual(
            [item['action'] for item in self.registry.list_events(
                TENANT_A, driver_id=beta['driver_id'])['items']],
            ['driver_created', 'status_changed'])
        self.assertEqual(
            [item['action'] for item in self.registry.list_events(
                TENANT_A, driver_id=delta['driver_id'])['items']],
            ['driver_created', 'status_changed'])
        event_page = self.registry.list_events(TENANT_A, limit=3, offset=2)
        self.assertEqual(event_page['count'], 3)
        self.assertEqual([item['action'] for item in event_page['items']],
                         ['driver_created', 'status_changed',
                          'driver_created'])
        self.assertEqual(
            {item['driver_id'] for item in event_page['items'][:2]},
            {beta['driver_id']})
        event_tail = self.registry.list_events(TENANT_A, limit=2, offset=5)
        self.assertEqual(event_tail['count'], 1)
        self.assertEqual(event_tail['items'][0]['driver_id'],
                         delta['driver_id'])
        self.assertEqual(
            self.registry.list_events(TENANT_A, offset=100)['count'], 0)
        self.assertEqual(
            self.registry.list_events(
                TENANT_A, driver_id='drv_' + 'e' * 24)['count'], 0)
        self.assertEqual(self.registry.list_events(TENANT_C),
                         {'items': [], 'count': 0})

        for bad_status in ('unknown', SECRET_SENTINEL, True, 123, ''):
            with self.assertRaises(DriverValidationError) as caught:
                self.registry.list_drivers(TENANT_A, status=bad_status)
            self.assertEqual(str(caught.exception),
                             'status must be one of: active, suspended, '
                             'inactive')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_label in ('', 'bad label', 'bad\n' + SECRET_SENTINEL,
                          SECRET_SENTINEL + ' ', 'x' * 129, 123, True):
            with self.assertRaises(DriverValidationError) as caught:
                self.registry.list_drivers(
                    TENANT_A, home_site_label=bad_label)
            self.assertEqual(str(caught.exception), 'home_site_label is invalid')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
            with self.assertRaises(DriverValidationError) as caught:
                self.registry.list_drivers(
                    TENANT_A, licence_class_label=bad_label)
            self.assertEqual(str(caught.exception),
                             'licence_class_label is invalid')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad in ({'limit': 0}, {'limit': 501}, {'limit': True},
                    {'limit': '1'}, {'offset': -1}, {'offset': 100001},
                    {'offset': False}):
            with self.assertRaises(DriverValidationError) as caught:
                self.registry.list_drivers(TENANT_A, **bad)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
            with self.assertRaises(DriverValidationError) as caught:
                self.registry.list_events(TENANT_A, **bad)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        bad_ids = ('bad', 'DRV_' + '0' * 24, 'drv_' + 'g' * 24,
                   'drv_' + '0' * 23, 'drv_' + '0' * 25,
                   SECRET_SENTINEL + ' ', None, 123)
        for bad_id in bad_ids:
            operations = [
                lambda: self.registry.get_driver(TENANT_A, bad_id),
                lambda: self.registry.set_status(
                    TENANT_A, bad_id, 'suspended', actor='actor'),
            ]
            if bad_id is not None:
                operations.append(
                    lambda: self.registry.list_events(
                        TENANT_A, driver_id=bad_id))
            for operation in operations:
                with self.assertRaises(DriverValidationError) as caught:
                    operation()
                self.assertEqual(str(caught.exception),
                                 'driver_id is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.registry.list_drivers(TENANT_A)['count'], 4)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 6)


class DriverIsolationValidationAndDurabilityTests(DriverBase):
    def test_tenant_isolation_same_licence_labels_ids_events_and_warnings(self):
        driver_a = self.create(
            'driver-a', tenant=TENANT_A, licence='shared-licence',
            licence_class='class-hc', expiry=day_offset(5),
            home_site='site_home_alpha', actor='a-actor')
        driver_b = self.create(
            'driver-b', tenant=TENANT_B, licence='shared-licence',
            licence_class='class-mc', expiry=day_offset(-10),
            home_site='site_home_beta', actor='b-actor')
        self.assertNotEqual(driver_a['driver_id'], driver_b['driver_id'])
        self.assertEqual(self.registry.get_driver(
            TENANT_A, driver_a['driver_id']), driver_a)
        self.assertEqual(self.registry.get_driver(
            TENANT_B, driver_b['driver_id']), driver_b)
        self.assertIsNone(self.registry.get_driver(
            TENANT_B, driver_a['driver_id']))
        self.assertIsNone(self.registry.get_driver(
            TENANT_A, driver_b['driver_id']))
        self.assertEqual(
            [item['driver_id'] for item in self.registry.list_drivers(
                TENANT_A)['items']], [driver_a['driver_id']])
        self.assertEqual(
            [item['driver_id'] for item in self.registry.list_drivers(
                TENANT_B)['items']], [driver_b['driver_id']])
        warnings_a = self.registry.expiry_warnings(TENANT_A)
        warnings_b = self.registry.expiry_warnings(TENANT_B)
        self.assertEqual(warnings_a['total_warnings'], 1)
        self.assertEqual(warnings_a['items'][0]['driver'], driver_a)
        self.assertEqual(warnings_a['items'][0]['days_until_expiry'], 5)
        self.assertEqual(warnings_b['total_warnings'], 1)
        self.assertEqual(warnings_b['items'][0]['driver'], driver_b)
        self.assertEqual(warnings_b['items'][0]['days_until_expiry'], -10)
        self.assertTrue(all(item['driver']['tenant_id'] == TENANT_A
                            for item in warnings_a['items']))
        self.assertTrue(all(item['driver']['tenant_id'] == TENANT_B
                            for item in warnings_b['items']))
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 1)
        self.assertEqual(self.registry.list_events(TENANT_B)['count'], 1)

        updated_a = self.set_status(driver_a['driver_id'], 'suspended',
                                    tenant=TENANT_A, actor='a-actor')
        self.assertEqual(updated_a['status'], 'suspended')
        self.assertEqual(self.registry.get_driver(
            TENANT_B, driver_b['driver_id']), driver_b)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 2)
        self.assertEqual(self.registry.list_events(TENANT_B)['count'], 1)
        self.assertEqual(
            self.registry.expiry_warnings(TENANT_A)['considered_count'], 0)
        self.assertEqual(
            self.registry.expiry_warnings(TENANT_A)['total_warnings'], 0)
        self.assertEqual(
            self.registry.expiry_warnings(
                TENANT_A, include_non_active=True)['total_warnings'], 1)

        for operation in (
                lambda: self.registry.set_status(
                    TENANT_B, driver_a['driver_id'], 'inactive',
                    actor='b-actor'),
                lambda: self.registry.set_status(
                    TENANT_A, 'drv_' + 'f' * 24, 'inactive', actor='a-actor'),
                lambda: self.registry.set_status(
                    TENANT_B, 'drv_' + 'f' * 24, 'suspended',
                    actor='b-actor')):
            with self.assertRaises(DriverNotFoundError) as caught:
                operation()
            message = str(caught.exception)
            self.assertEqual(message, 'Driver not found')
            for forbidden in (driver_a['driver_id'], driver_b['driver_id'],
                              'drv_' + 'f' * 24, TENANT_A, TENANT_B,
                              'a-actor', 'b-actor'):
                self.assertNotIn(forbidden, message)
        self.assertEqual(
            self.registry.get_driver(TENANT_A, driver_a['driver_id']),
            updated_a)
        self.assertEqual(self.registry.get_driver(
            TENANT_B, driver_b['driver_id']), driver_b)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 2)
        self.assertEqual(self.registry.list_events(TENANT_B)['count'], 1)

        fixed_id = 'drv_' + 'c' * 24
        shared = PilotDriverRegistry(
            self.path, now=lambda: self.clock[0], id_generator=lambda: fixed_id)
        self.addCleanup(shared.close)
        shared_a = shared.create_driver(
            TENANT_A, 'shared-id-driver-a', licence_label='shared-id-licence-a',
            licence_class_label='class-hc', licence_expiry_date='2027-01-15',
            home_site_label='site_home_alpha', actor='a-actor')
        shared_b = shared.create_driver(
            TENANT_B, 'shared-id-driver-b', licence_label='shared-id-licence-b',
            licence_class_label='class-mc', licence_expiry_date='2027-02-15',
            home_site_label='site_home_beta', actor='b-actor')
        self.assertEqual(shared_a['driver_id'], fixed_id)
        self.assertEqual(shared_b['driver_id'], fixed_id)
        shared.set_status(TENANT_A, fixed_id, 'suspended', actor='a-actor')
        self.assertEqual(shared.get_driver(TENANT_A, fixed_id)['status'],
                         'suspended')
        self.assertEqual(shared.get_driver(TENANT_B, fixed_id)['status'],
                         'active')
        shared.set_status(TENANT_A, fixed_id, 'inactive', actor='a-actor')
        self.assertEqual(shared.get_driver(TENANT_A, fixed_id)['status'],
                         'inactive')
        self.assertEqual(shared.get_driver(TENANT_B, fixed_id)['status'],
                         'active')
        self.assertEqual(shared.get_driver(TENANT_B, fixed_id), shared_b)
        self.assertEqual(
            [item['action'] for item in shared.list_events(
                TENANT_A, driver_id=fixed_id)['items']],
            ['driver_created', 'status_changed', 'status_changed'])
        self.assertEqual(
            [item['action'] for item in shared.list_events(
                TENANT_B, driver_id=fixed_id)['items']],
            ['driver_created'])
        self.assertTrue(all(item['tenant_id'] == TENANT_A
                            for item in shared.list_events(TENANT_A)['items']))
        self.assertTrue(all(item['tenant_id'] == TENANT_B
                            for item in shared.list_events(TENANT_B)['items']))
        self.assertEqual(shared.get_driver(
            TENANT_A, driver_a['driver_id']), updated_a)
        self.assertEqual(shared.get_driver(
            TENANT_B, driver_b['driver_id']), driver_b)

    def test_validation_secret_free_errors_no_secret_storage_and_unknown_kwargs(self):
        valid_args = dict(
            licence_label='validation-licence',
            licence_class_label='class-validation',
            licence_expiry_date='2027-01-15',
            home_site_label='site_validation_alpha',
            actor='tenant-admin-actor')
        bad_tenants = (
            None, '', 123, 'bad tenant ' + SECRET_SENTINEL,
            SECRET_SENTINEL + ' ', 'x' * 201, 'bad\t' + SECRET_SENTINEL)
        for bad in bad_tenants:
            with self.assertRaises(DriverValidationError) as caught:
                self.registry.create_driver(bad, 'validation-driver',
                                            **valid_args)
            self.assertEqual(str(caught.exception), 'tenant_id is invalid')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        bad_names = (
            None, '', 123, True, 'bad name', 'bad\n' + SECRET_SENTINEL,
            SECRET_SENTINEL + ' ', 'x' * 161)
        for bad in bad_names:
            with self.assertRaises(DriverValidationError) as caught:
                self.registry.create_driver(
                    TENANT_A, bad, **valid_args)
            self.assertEqual(str(caught.exception), 'name_label is invalid')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        bad_licences = (
            None, '', 123, True, 'bad licence', 'bad\n' + SECRET_SENTINEL,
            SECRET_SENTINEL + ' ', 'x' * 65)
        for bad in bad_licences:
            kwargs = dict(valid_args)
            kwargs['licence_label'] = bad
            with self.assertRaises(DriverValidationError) as caught:
                self.registry.create_driver(
                    TENANT_A, 'validation-driver', **kwargs)
            self.assertEqual(str(caught.exception), 'licence_label is invalid')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad in bad_licences:
            kwargs = dict(valid_args)
            kwargs['licence_class_label'] = bad
            with self.assertRaises(DriverValidationError) as caught:
                self.registry.create_driver(
                    TENANT_A, 'validation-driver', **kwargs)
            self.assertEqual(str(caught.exception),
                             'licence_class_label is invalid')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad in (None, '', '2027-13-01', '2027-02-30', '15-01-2027',
                    '2027-1-15', '2027-01-15T00:00:00', True, 123,
                    datetime(2027, 1, 15), SECRET_SENTINEL):
            kwargs = dict(valid_args)
            kwargs['licence_expiry_date'] = bad
            with self.assertRaises(DriverValidationError) as caught:
                self.registry.create_driver(
                    TENANT_A, 'validation-driver', **kwargs)
            self.assertEqual(
                str(caught.exception),
                'licence_expiry_date must be a valid YYYY-MM-DD date')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad in (None, '', 123, '   ', True, 'bad site',
                    'bad\n' + SECRET_SENTINEL, SECRET_SENTINEL + ' ',
                    'x' * 129):
            kwargs = dict(valid_args)
            kwargs['home_site_label'] = bad
            with self.assertRaises(DriverValidationError) as caught:
                self.registry.create_driver(
                    TENANT_A, 'validation-driver', **kwargs)
            self.assertEqual(str(caught.exception), 'home_site_label is invalid')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        bad_actors = (
            None, '', 123, '   ', 'bad\n' + SECRET_SENTINEL,
            'y' * 255, SECRET_SENTINEL + ' ')
        for bad in bad_actors:
            kwargs = dict(valid_args)
            kwargs['actor'] = bad
            with self.assertRaises(DriverValidationError) as caught:
                self.registry.create_driver(
                    TENANT_A, 'validation-driver', **kwargs)
            self.assertEqual(str(caught.exception), 'actor is invalid')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.registry.list_drivers(TENANT_A),
                         {'items': [], 'count': 0})
        self.assertEqual(self.registry.list_events(TENANT_A),
                         {'items': [], 'count': 0})

        created = self.registry.create_driver(
            TENANT_A, 'validation-driver', **valid_args)
        driver_id = created['driver_id']
        for bad_tenant in bad_tenants:
            for operation in (
                    lambda: self.registry.get_driver(bad_tenant, driver_id),
                    lambda: self.registry.list_drivers(bad_tenant),
                    lambda: self.registry.set_status(
                        bad_tenant, driver_id, 'suspended', actor='actor'),
                    lambda: self.registry.expiry_warnings(bad_tenant),
                    lambda: self.registry.list_events(bad_tenant)):
                with self.assertRaises(DriverValidationError) as caught:
                    operation()
                self.assertEqual(str(caught.exception), 'tenant_id is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_status in ('broken', 'ACTIVE', '', True, None, 123,
                           SECRET_SENTINEL, 'active '):
            with self.assertRaises(DriverValidationError) as caught:
                self.set_status(driver_id, bad_status, actor='actor')
            self.assertEqual(str(caught.exception),
                             'status must be one of: active, suspended, '
                             'inactive')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad in bad_actors:
            with self.assertRaises(DriverValidationError) as caught:
                self.registry.set_status(
                    TENANT_A, driver_id, 'suspended', actor=bad)
            self.assertEqual(str(caught.exception), 'actor is invalid')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_days in (
                None, True, False, -1, 1.5, '30', MAX_WARNING_DAYS + 1,
                [1], SECRET_SENTINEL):
            with self.assertRaises(DriverValidationError) as caught:
                self.registry.expiry_warnings(
                    TENANT_A, warning_days=bad_days)
            self.assertEqual(
                str(caught.exception),
                'warning_days must be an integer from 0 to %d'
                % MAX_WARNING_DAYS)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_flag in ('true', 'false', 1, 0, [], {}, SECRET_SENTINEL):
            with self.assertRaises(DriverValidationError) as caught:
                self.registry.expiry_warnings(
                    TENANT_A, include_non_active=bad_flag)
            self.assertEqual(str(caught.exception),
                             'include_non_active must be a boolean')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        bad_ids = ('bad', 'DRV_' + '0' * 24, 'drv_' + 'g' * 24,
                   'drv_' + '0' * 23, 'drv_' + '0' * 25,
                   SECRET_SENTINEL + ' ', None, 123)
        for bad_id in bad_ids:
            operations = [
                lambda: self.registry.get_driver(TENANT_A, bad_id),
                lambda: self.registry.set_status(
                    TENANT_A, bad_id, 'suspended', actor='actor'),
            ]
            if bad_id is not None:
                operations.append(
                    lambda: self.registry.list_events(
                        TENANT_A, driver_id=bad_id))
            for operation in operations:
                with self.assertRaises(DriverValidationError) as caught:
                    operation()
                self.assertEqual(str(caught.exception),
                                 'driver_id is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad in ({'limit': 0}, {'limit': 501}, {'limit': True},
                    {'limit': '1'}, {'offset': -1}, {'offset': 100001},
                    {'offset': False}):
            with self.assertRaises(DriverValidationError) as caught:
                self.registry.list_drivers(TENANT_A, **bad)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
            with self.assertRaises(DriverValidationError) as caught:
                self.registry.expiry_warnings(TENANT_A, **bad)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
            with self.assertRaises(DriverValidationError) as caught:
                self.registry.list_events(TENANT_A, **bad)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))

        with self.assertRaises(TypeError):
            self.registry.create_driver(
                TENANT_A, 'validation-driver-2', secret=SECRET_SENTINEL,
                **valid_args)
        with self.assertRaises(TypeError):
            kwargs = dict(valid_args)
            kwargs['licence_label'] = 'validation-licence-2'
            self.registry.create_driver(
                TENANT_A, 'validation-driver-2',
                phone=SECRET_SENTINEL, **kwargs)
        with self.assertRaises(TypeError):
            self.registry.get_driver(TENANT_A, driver_id,
                                     secret=SECRET_SENTINEL)
        with self.assertRaises(TypeError):
            self.registry.list_drivers(TENANT_A, secret=SECRET_SENTINEL)
        with self.assertRaises(TypeError):
            self.registry.set_status(TENANT_A, driver_id, 'suspended',
                                     actor='actor', secret=SECRET_SENTINEL)
        with self.assertRaises(TypeError):
            self.registry.expiry_warnings(TENANT_A, secret=SECRET_SENTINEL)
        with self.assertRaises(TypeError):
            self.registry.list_events(TENANT_A, secret=SECRET_SENTINEL)
        self.assertEqual(self.registry.get_driver(TENANT_A, driver_id),
                         created)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 1)

        tables, raw = self.db_dump()
        self.assertEqual(set(tables), {DRIVERS_TABLE, EVENTS_TABLE})
        with sqlite3.connect(self.path) as db:
            columns = []
            for table in tables:
                columns.extend(row[1] for row in db.execute(
                    'PRAGMA table_info(' + table + ')'))
        forbidden_terms = (
            'secret', 'password', 'token', 'cookie', 'credential', 'api_key',
            'apikey', 'price', 'currency', 'cost', 'billing', 'customer',
            'tier', 'email', 'phone', 'address', 'dob', 'content', 'bytes',
            'note', 'reason')
        for forbidden in forbidden_terms:
            self.assertFalse(any(forbidden in column.lower()
                                 for column in columns))
        for forbidden in ('secret', 'password', 'token', 'cookie',
                          'credential', 'price', 'currency', 'billing',
                          'customer', 'phone', 'email'):
            self.assertNotIn(forbidden, raw)
        self.assertNotIn(SECRET_SENTINEL.lower(), raw)

    def test_bad_clock_id_generator_duplicate_closed_memory_storage(self):
        with self.assertRaises(DriverValidationError) as caught:
            PilotDriverRegistry(self.path, now='not-callable')
        self.assertEqual(str(caught.exception), 'now must be callable')
        with self.assertRaises(DriverValidationError) as caught:
            PilotDriverRegistry(self.path, id_generator='not-callable')
        self.assertEqual(str(caught.exception),
                         'id_generator must be callable')

        for bad_now in (None, True, '0', float('inf'), float('nan')):
            store = PilotDriverRegistry(
                self.path, now=lambda value=bad_now: value)
            self.addCleanup(store.close)
            for operation in (
                    lambda: store.create_driver(
                        TENANT_A, 'clock-driver', licence_label='clock-licence',
                        licence_class_label='class-hc',
                        licence_expiry_date='2027-01-15',
                        home_site_label='site_home_alpha', actor='actor'),
                    lambda: store.set_status(
                        TENANT_A, DRIVER_ID_ONE, 'suspended', actor='actor'),
                    lambda: store.expiry_warnings(TENANT_A)):
                with self.assertRaises(DriverRegistryError) as caught:
                    operation()
                self.assertEqual(str(caught.exception),
                                 'Driver clock is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))

        def raising_clock():
            raise RuntimeError(SECRET_SENTINEL)

        raising_store = PilotDriverRegistry(self.path, now=raising_clock)
        self.addCleanup(raising_store.close)
        with self.assertRaises(DriverRegistryError) as caught:
            raising_store.create_driver(
                TENANT_A, 'clock-driver', licence_label='clock-licence',
                licence_class_label='class-hc',
                licence_expiry_date='2027-01-15',
                home_site_label='site_home_alpha', actor='actor')
        self.assertEqual(str(caught.exception), 'Driver clock is invalid')
        self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.registry.list_drivers(TENANT_A)['count'], 0)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 0)

        bad_generators = (
            lambda: SECRET_SENTINEL,
            lambda: 123,
            lambda: 'drv_short',
            lambda: 'DRV_' + 'a' * 24,
            lambda: 'drv_' + 'g' * 24,
            lambda: 'drv_' + 'a' * 23,
        )
        for generator in bad_generators:
            store = PilotDriverRegistry(
                self.path, now=lambda: T0, id_generator=generator)
            self.addCleanup(store.close)
            with self.assertRaises(DriverRegistryError) as caught:
                store.create_driver(
                    TENANT_A, 'clock-driver', licence_label='clock-licence',
                    licence_class_label='class-hc',
                    licence_expiry_date='2027-01-15',
                    home_site_label='site_home_alpha', actor='actor')
            self.assertEqual(str(caught.exception),
                             'Driver id generator is invalid')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))

        def raising_generator():
            raise RuntimeError(SECRET_SENTINEL)

        raising_gen_store = PilotDriverRegistry(
            self.path, now=lambda: T0, id_generator=raising_generator)
        self.addCleanup(raising_gen_store.close)
        with self.assertRaises(DriverRegistryError) as caught:
            raising_gen_store.create_driver(
                TENANT_A, 'clock-driver', licence_label='clock-licence',
                licence_class_label='class-hc',
                licence_expiry_date='2027-01-15',
                home_site_label='site_home_alpha', actor='actor')
        self.assertEqual(str(caught.exception),
                         'Driver id generator is invalid')
        self.assertNotIn(SECRET_SENTINEL, str(caught.exception))

        duplicate_path = self.root / 'duplicate.sqlite3'
        duplicate = PilotDriverRegistry(
            duplicate_path, now=lambda: self.clock[0],
            id_generator=lambda: 'drv_' + 'a' * 24)
        self.addCleanup(duplicate.close)
        first = duplicate.create_driver(
            TENANT_A, 'first-driver', licence_label='first-licence',
            licence_class_label='class-hc', licence_expiry_date='2027-01-15',
            home_site_label='site_home_alpha', actor='actor')
        self.assertEqual(first['driver_id'], 'drv_' + 'a' * 24)
        with self.assertRaises(DriverStorageError) as caught:
            duplicate.create_driver(
                TENANT_A, 'second-driver', licence_label='second-licence',
                licence_class_label='class-hc', licence_expiry_date='2027-01-15',
                home_site_label='site_home_alpha', actor='actor')
        self.assertEqual(str(caught.exception), 'Could not allocate driver id')
        self.assertEqual(duplicate.list_drivers(TENANT_A)['count'], 1)
        self.assertEqual(duplicate.list_events(TENANT_A)['count'], 1)
        self.assertIsNone(duplicate.get_driver(
            TENANT_A, 'drv_' + 'b' * 24))
        updated = duplicate.set_status(
            TENANT_A, 'drv_' + 'a' * 24, 'suspended', actor='updater')
        self.assertEqual(updated['status'], 'suspended')
        self.assertEqual(duplicate.list_events(TENANT_A)['count'], 2)

        closed = PilotDriverRegistry(
            self.root / 'closed.sqlite3', now=lambda: self.clock[0])
        closed.close()
        for operation in (
                lambda: closed.create_driver(
                    TENANT_A, 'closed-driver', licence_label='closed-licence',
                    licence_class_label='class-hc',
                    licence_expiry_date='2027-01-15',
                    home_site_label='site_home_alpha', actor='actor'),
                lambda: closed.get_driver(TENANT_A, DRIVER_ID_ONE),
                lambda: closed.list_drivers(TENANT_A),
                lambda: closed.set_status(
                    TENANT_A, DRIVER_ID_ONE, 'suspended', actor='actor'),
                lambda: closed.expiry_warnings(TENANT_A),
                lambda: closed.list_events(TENANT_A)):
            with self.assertRaises(DriverStorageError) as caught:
                operation()
            self.assertEqual(str(caught.exception),
                             'Driver storage unavailable')

        with PilotDriverRegistry(
                ':memory:', now=lambda: T0,
                id_generator=lambda: 'drv_' + 'b' * 24) as memory_store:
            stored = memory_store.create_driver(
                TENANT_A, 'memory-driver', licence_label='memory-licence',
                licence_class_label='class-hc', licence_expiry_date='2027-01-15',
                home_site_label='site_home_alpha', actor='memory-actor')
            self.assertEqual(stored['driver_id'], 'drv_' + 'b' * 24)
            self.assertEqual(
                memory_store.get_driver(TENANT_A, stored['driver_id']),
                stored)
            self.assertEqual(memory_store.list_drivers(TENANT_A)['count'], 1)
            suspended = memory_store.set_status(
                TENANT_A, stored['driver_id'], 'suspended',
                actor='memory-actor')
            self.assertEqual(suspended['status'], 'suspended')
            warnings = memory_store.expiry_warnings(TENANT_A)
            self.assertEqual(warnings['considered_count'], 0)
            self.assertEqual(
                memory_store.expiry_warnings(
                    TENANT_A, include_non_active=True)['total_warnings'], 1)
            self.assertEqual(memory_store.list_events(TENANT_A)['count'], 2)
        with self.assertRaises(DriverStorageError):
            memory_store.list_drivers(TENANT_A)

    def test_persistence_reopen_permissions_triggers_and_restart_isolation(self):
        driver_a = self.create(
            'alpha-driver', tenant=TENANT_A, licence='licence-alpha',
            licence_class='class-hc', expiry=day_offset(5),
            home_site='site_home_alpha', actor='a-actor')
        driver_b = self.create(
            'bravo-driver', tenant=TENANT_B, licence='licence-bravo',
            licence_class='class-mc', expiry=day_offset(40),
            home_site='site_home_beta', actor='b-actor')
        self.advance(10)
        a_suspended = self.set_status(
            driver_a['driver_id'], 'suspended', tenant=TENANT_A,
            actor='a-suspend')
        b_inactive = self.set_status(
            driver_b['driver_id'], 'inactive', tenant=TENANT_B,
            actor='b-inactive')
        events_a_before = self.registry.list_events(TENANT_A)
        events_b_before = self.registry.list_events(TENANT_B)
        self.assertEqual(events_a_before['count'], 2)
        self.assertEqual(events_b_before['count'], 2)
        self.registry.close()

        self.advance(20 * 86400)
        reopened = PilotDriverRegistry(
            self.path, now=lambda: self.clock[0],
            id_generator=lambda: 'drv_' + 'b' * 24)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.get_driver(
            TENANT_A, driver_a['driver_id']), a_suspended)
        self.assertEqual(reopened.get_driver(
            TENANT_B, driver_b['driver_id']), b_inactive)
        self.assertIsNone(reopened.get_driver(
            TENANT_A, driver_b['driver_id']))
        self.assertEqual(reopened.list_events(TENANT_A), events_a_before)
        self.assertEqual(reopened.list_events(TENANT_B), events_b_before)
        as_of = TODAY + timedelta(days=20)
        default_warnings = reopened.expiry_warnings(TENANT_A)
        self.assertEqual(default_warnings['as_of_date'], as_of.isoformat())
        self.assertEqual(default_warnings['checked_at'],
                         T0 + 10 + 20 * 86400)
        self.assertEqual(default_warnings['considered_count'], 0)
        self.assertEqual(default_warnings['total_warnings'], 0)
        non_active = reopened.expiry_warnings(
            TENANT_A, include_non_active=True)
        self.assertEqual(non_active['as_of_date'], as_of.isoformat())
        self.assertEqual(non_active['horizon_date'],
                         (as_of + timedelta(days=30)).isoformat())
        self.assertEqual(non_active['considered_count'], 1)
        self.assertEqual(non_active['total_warnings'], 1)
        self.assertEqual(non_active['expired_count'], 1)
        self.assertEqual(non_active['expiring_soon_count'], 0)
        self.assertEqual(non_active['items'][0]['driver'], a_suspended)
        self.assertEqual(non_active['items'][0]['days_until_expiry'], -15)
        self.assertIs(non_active['items'][0]['is_expired'], True)
        b_warnings = reopened.expiry_warnings(
            TENANT_B, include_non_active=True)
        self.assertEqual(b_warnings['considered_count'], 1)
        self.assertEqual(b_warnings['total_warnings'], 1)
        self.assertEqual(b_warnings['expired_count'], 0)
        self.assertEqual(b_warnings['expiring_soon_count'], 1)
        self.assertEqual(b_warnings['items'][0]['driver'], b_inactive)
        self.assertEqual(b_warnings['items'][0]['days_until_expiry'], 20)

        fresh = reopened.create_driver(
            TENANT_A, 'fresh-driver', licence_label='licence-fresh',
            licence_class_label='class-hc', licence_expiry_date=day_offset(100),
            home_site_label='site_home_alpha', actor='fresh-actor')
        self.assertEqual(fresh['driver_id'], 'drv_' + 'b' * 24)
        self.assertEqual(fresh['status'], 'active')
        self.assertEqual(reopened.list_drivers(TENANT_A)['count'], 2)
        self.assertEqual(reopened.list_drivers(TENANT_B)['count'], 1)
        self.assertEqual(reopened.list_events(TENANT_A)['count'], 3)
        self.assertEqual(reopened.list_events(TENANT_B)['count'], 2)
        after_warnings = reopened.expiry_warnings(TENANT_A)
        self.assertEqual(after_warnings['considered_count'], 1)
        self.assertEqual(after_warnings['total_warnings'], 0)
        all_warnings = reopened.expiry_warnings(
            TENANT_A, include_non_active=True)
        self.assertEqual(all_warnings['considered_count'], 2)
        self.assertEqual(all_warnings['total_warnings'], 1)
        self.assertEqual(all_warnings['items'][0]['driver'], a_suspended)
        self.assertEqual(stat.S_IMODE(os.stat(self.root).st_mode) & 0o077, 0)
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode) & 0o077, 0)

        before_a = reopened.get_driver(TENANT_A, driver_a['driver_id'])
        before_b = reopened.get_driver(TENANT_B, driver_b['driver_id'])
        before_fresh = reopened.get_driver(TENANT_A, fresh['driver_id'])
        before_events_a = reopened.list_events(TENANT_A)
        before_events_b = reopened.list_events(TENANT_B)
        statements = (
            "UPDATE " + EVENTS_TABLE + " SET actor='tamper'",
            'DELETE FROM ' + EVENTS_TABLE,
            'DELETE FROM ' + DRIVERS_TABLE,
            "UPDATE " + DRIVERS_TABLE +
            " SET name_label='tamper' WHERE tenant_id=? AND driver_id=?",
            "UPDATE " + DRIVERS_TABLE +
            " SET licence_label='tamper' WHERE tenant_id=? AND driver_id=?",
            "UPDATE " + DRIVERS_TABLE +
            " SET licence_expiry_date='2030-01-01' WHERE tenant_id=? AND driver_id=?",
            "UPDATE " + DRIVERS_TABLE +
            " SET updated_by='tamper' WHERE tenant_id=? AND driver_id=?",
            "UPDATE " + DRIVERS_TABLE +
            " SET raw_status='suspended' WHERE tenant_id=? AND driver_id=?",
            "UPDATE " + DRIVERS_TABLE +
            " SET raw_status='bogus' WHERE tenant_id=? AND driver_id=?",
        )
        with sqlite3.connect(self.path) as db:
            for index, statement in enumerate(statements):
                params = ()
                if 'tenant_id=?' in statement:
                    if index == 7:
                        params = (TENANT_A, fresh['driver_id'])
                    elif index == 8:
                        params = (TENANT_B, driver_b['driver_id'])
                    else:
                        params = (TENANT_A, driver_a['driver_id'])
                with self.assertRaises(sqlite3.DatabaseError):
                    db.execute(statement, params)
        self.assertEqual(
            reopened.get_driver(TENANT_A, driver_a['driver_id']), before_a)
        self.assertEqual(
            reopened.get_driver(TENANT_B, driver_b['driver_id']), before_b)
        self.assertEqual(
            reopened.get_driver(TENANT_A, fresh['driver_id']), before_fresh)
        self.assertEqual(reopened.list_events(TENANT_A), before_events_a)
        self.assertEqual(reopened.list_events(TENANT_B), before_events_b)
        after_tamper = reopened.expiry_warnings(TENANT_A)
        self.assertEqual(after_tamper['considered_count'], 1)
        self.assertEqual(after_tamper['total_warnings'], 0)
        tables, raw = self.db_dump()
        self.assertEqual(set(tables), {DRIVERS_TABLE, EVENTS_TABLE})
        self.assertNotIn(SECRET_SENTINEL.lower(), raw)
        self.assertNotIn('password', raw)
        self.assertNotIn('token', raw)
        self.assertEqual({path.name for path in self.root.iterdir()},
                         {'drivers.sqlite3'})
        reopened.close()
        with self.assertRaises(DriverStorageError):
            reopened.list_drivers(TENANT_A)


if __name__ == '__main__':
    unittest.main()
