"""A371 deterministic synthetic tests for the pilot shift roster registry.

Disposable temp SQLite files, injected deterministic clock/id generator and
synthetic tenant/actor/driver/site/role labels and shift intervals only. No
real people, personal information, customers, prices, wages, provider/network/
email/deployment calls or secrets are used.
"""
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline.pilot_shift_roster import (
    EVENTS_TABLE,
    EVENT_ACTIONS,
    MAX_DRIVER_LABEL_LENGTH,
    MAX_QUERY_LIMIT,
    MAX_ROLE_LABEL_LENGTH,
    MAX_SITE_LABEL_LENGTH,
    SHIFTS_TABLE,
    SHIFT_ID_PATTERN,
    PilotShiftRosterRegistry,
    ShiftConflictError,
    ShiftOverlapError,
    ShiftRosterError,
    ShiftStorageError,
    ShiftValidationError,
)

T0 = 1_800_000_000.0
H = 3600.0
TENANT_A = 'ten_a371_alpha'
TENANT_B = 'ten_a371_bravo'
TENANT_C = 'ten_a371_charlie'
SHIFT_ID_ONE = 'shf_' + '0' * 23 + '1'
SECRET_SENTINEL = 'SYNTHETIC-A371-SECRET-3d19'
SHIFT_RE = re.compile(SHIFT_ID_PATTERN)
SHIFT_KEYS = {
    'shift_id', 'tenant_id', 'driver_label', 'site_label', 'role_label',
    'shift_start', 'shift_end', 'hours', 'created_at', 'created_by',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'shift_id', 'driver_label', 'action', 'actor',
    'at', 'detail',
}
HOURS_KEYS = {
    'tenant_id', 'driver_label', 'site_label', 'role_label', 'range_start',
    'range_end', 'shift_count', 'total_hours', 'items',
}
HOUR_ITEM_KEYS = {
    'shift_id', 'driver_label', 'site_label', 'role_label', 'shift_start',
    'shift_end', 'hours', 'counted_start', 'counted_end', 'counted_hours',
}
OVERLAP_KEYS = {'items', 'count'}


class ShiftRosterBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / 'shift_roster.sqlite3'
        self.clock = [T0]
        self._sequence = 0

        def next_id():
            self._sequence += 1
            return 'shf_%024x' % self._sequence

        self.registry = PilotShiftRosterRegistry(
            self.path, now=lambda: self.clock[0], id_generator=next_id)
        self.addCleanup(self.registry.close)

    def advance(self, seconds):
        self.clock[0] += seconds

    def create(self, driver='driver-alpha-01', *, tenant=TENANT_A,
               site='site_home_alpha', role='driver', start=T0,
               end=T0 + 8 * H, actor='tenant-admin-actor'):
        return self.registry.create_shift(
            tenant, driver, site_label=site, role_label=role,
            shift_start=start, shift_end=end, actor=actor)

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


class ShiftRosterLifecycleTests(ShiftRosterBase):
    def test_create_shift_fields_hours_events_and_exact_keys(self):
        created = self.create()
        self.assertEqual(set(created), SHIFT_KEYS)
        self.assertRegex(created['shift_id'], SHIFT_RE)
        self.assertEqual(created['shift_id'], SHIFT_ID_ONE)
        self.assertEqual(created['tenant_id'], TENANT_A)
        self.assertEqual(created['driver_label'], 'driver-alpha-01')
        self.assertEqual(created['site_label'], 'site_home_alpha')
        self.assertEqual(created['role_label'], 'driver')
        self.assertEqual(created['shift_start'], T0)
        self.assertEqual(created['shift_end'], T0 + 8 * H)
        self.assertEqual(created['hours'], 8.0)
        self.assertEqual(created['created_at'], T0)
        self.assertEqual(created['created_by'], 'tenant-admin-actor')
        for forbidden in ('price', 'currency', 'cost', 'wage', 'salary',
                          'billing', 'customer', 'secret', 'password',
                          'token', 'email', 'phone', 'address', 'dob',
                          'content', 'notes'):
            self.assertNotIn(forbidden, json.dumps(created).lower())
        self.assertEqual(self.registry.get_shift(TENANT_A, SHIFT_ID_ONE),
                         created)
        self.assertEqual(self.registry.list_shifts(TENANT_A),
                         {'items': [created], 'count': 1})
        self.assertIsNone(self.registry.get_shift(
            TENANT_A, 'shf_' + 'f' * 24))
        events = self.registry.list_events(TENANT_A)
        self.assertEqual(events['count'], 1)
        event = events['items'][0]
        self.assertEqual(set(event), EVENT_KEYS)
        self.assertEqual(event['event_id'], 1)
        self.assertEqual(event['tenant_id'], TENANT_A)
        self.assertEqual(event['shift_id'], SHIFT_ID_ONE)
        self.assertEqual(event['driver_label'], 'driver-alpha-01')
        self.assertEqual(event['action'], 'shift_created')
        self.assertEqual(event['actor'], 'tenant-admin-actor')
        self.assertEqual(event['at'], T0)
        self.assertEqual(event['detail'], {
            'site_label': 'site_home_alpha',
            'role_label': 'driver',
            'shift_start': T0,
            'shift_end': T0 + 8 * H,
            'hours': 8.0,
        })
        self.assertEqual({path.name for path in self.root.iterdir()},
                         {'shift_roster.sqlite3'})

        second = self.create(
            'driver-bravo-02', site='site_home_beta', role='relief_operator',
            start=T0 + H, end=T0 + 2.5 * H)
        self.assertEqual(second['shift_id'], 'shf_' + '0' * 23 + '2')
        self.assertEqual(second['hours'], 1.5)
        self.assertEqual(second['role_label'], 'relief_operator')
        listing = self.registry.list_shifts(TENANT_A)
        self.assertEqual(listing['count'], 2)
        self.assertEqual([item['shift_id'] for item in listing['items']],
                         [SHIFT_ID_ONE, second['shift_id']])
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 2)
        self.assertEqual(self.registry.list_shifts(TENANT_C),
                         {'items': [], 'count': 0})
        self.assertEqual(self.registry.list_events(TENANT_C),
                         {'items': [], 'count': 0})
        self.assertEqual(set(EVENT_ACTIONS), {'shift_created'})
        self.assertIsInstance(ShiftOverlapError('x'), ShiftConflictError)

    def test_overlap_detection_same_driver_casefold_touching_and_queries(self):
        base = self.create('Driver-Alpha', start=T0, end=T0 + 8 * H)
        events_before = self.registry.list_events(TENANT_A)['count']
        self.assertEqual(events_before, 1)
        overlap_calls = [
            ('Driver-Alpha', T0, T0 + 8 * H),
            ('Driver-Alpha', T0 + H, T0 + 9 * H),
            ('Driver-Alpha', T0 + 2 * H, T0 + 3 * H),
            ('Driver-Alpha', T0 - H, T0 + 9 * H),
            ('driver-alpha', T0 + 4 * H, T0 + 5 * H),
            ('DRIVER-ALPHA', T0 + 1, T0 + 2),
        ]
        for driver, start, end in overlap_calls:
            with self.assertRaises(ShiftOverlapError) as caught:
                self.create(driver, site='site_home_beta', role='operator',
                            start=start, end=end)
            message = str(caught.exception)
            self.assertEqual(
                message, 'Shift overlaps an existing shift for this driver')
            self.assertNotIn(driver, message)
            self.assertNotIn(TENANT_A, message)
            self.assertNotIn('site_home_beta', message)
        self.assertEqual(self.registry.list_shifts(TENANT_A)['count'], 1)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 1)

        after = self.create('Driver-Alpha', role='relief_driver',
                            start=T0 + 8 * H, end=T0 + 12 * H)
        before = self.create('Driver-Alpha', start=T0 - 2 * H, end=T0)
        for record in (after, before):
            self.assertRegex(record['shift_id'], SHIFT_RE)
        self.assertEqual(
            [item['shift_id'] for item in self.registry.list_shifts(
                TENANT_A, driver_label='driver-alpha')['items']],
            [before['shift_id'], base['shift_id'], after['shift_id']])
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 3)

        other_driver = self.create('driver-bravo', start=T0, end=T0 + 8 * H)
        self.assertRegex(other_driver['shift_id'], SHIFT_RE)
        with self.assertRaises(ShiftOverlapError) as caught:
            self.create('Driver-Alpha', site='site_home_beta',
                        role='operator', start=T0 + H, end=T0 + 2 * H)
        self.assertEqual(
            str(caught.exception),
            'Shift overlaps an existing shift for this driver')
        other_tenant = self.create('Driver-Alpha', tenant=TENANT_B,
                                   start=T0, end=T0 + 8 * H)
        self.assertRegex(other_tenant['shift_id'], SHIFT_RE)
        self.assertEqual(len({base['shift_id'], after['shift_id'],
                              before['shift_id'], other_driver['shift_id'],
                              other_tenant['shift_id']}), 5)
        self.assertEqual(self.registry.list_events(TENANT_B)['count'], 1)

        query = self.registry.overlapping_shifts(
            TENANT_A, 'DRIVER-ALPHA', shift_start=T0, shift_end=T0 + 9 * H)
        self.assertEqual(set(query), OVERLAP_KEYS)
        self.assertEqual(query['count'], 2)
        self.assertEqual([item['shift_id'] for item in query['items']],
                         [base['shift_id'], after['shift_id']])
        query_touch = self.registry.overlapping_shifts(
            TENANT_A, 'driver-alpha', shift_start=T0 + 8 * H,
            shift_end=T0 + 12 * H)
        self.assertEqual([item['shift_id'] for item in query_touch['items']],
                         [after['shift_id']])
        self.assertEqual(query_touch['count'], 1)
        self.assertEqual(self.registry.overlapping_shifts(
            TENANT_A, 'driver-alpha', shift_start=T0 + 12 * H,
            shift_end=T0 + 13 * H), {'items': [], 'count': 0})
        self.assertEqual(self.registry.overlapping_shifts(
            TENANT_A, 'driver-nobody', shift_start=T0, shift_end=T0 + 20 * H),
            {'items': [], 'count': 0})
        self.assertEqual(self.registry.overlapping_shifts(
            TENANT_C, 'Driver-Alpha', shift_start=T0, shift_end=T0 + 20 * H),
            {'items': [], 'count': 0})
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 4)
        self.assertEqual(self.registry.list_events(TENANT_B)['count'], 1)
        self.assertIsNone(self.registry.get_shift(TENANT_B, SHIFT_ID_ONE))
        self.assertEqual(self.registry.get_shift(TENANT_A, SHIFT_ID_ONE),
                         base)

    def test_hours_calculation_filters_range_clipping_and_validation(self):
        first = self.create('driver-alpha', site='site_alpha', role='driver',
                            start=T0, end=T0 + 8 * H)
        second = self.create('driver-alpha', site='site_alpha',
                             role='relief_driver', start=T0 + 8 * H,
                             end=T0 + 12 * H)
        third = self.create('driver-bravo', site='site_alpha', role='driver',
                            start=T0 + 2 * H, end=T0 + 5 * H)
        fourth = self.create('driver-alpha', site='site_beta', role='driver',
                             start=T0 + 12 * H, end=T0 + 13.5 * H)
        events_before = self.registry.list_events(TENANT_A)['count']
        self.assertEqual(events_before, 4)

        total = self.registry.calculate_hours(TENANT_A)
        self.assertEqual(set(total), HOURS_KEYS)
        self.assertEqual(total['tenant_id'], TENANT_A)
        self.assertIsNone(total['driver_label'])
        self.assertIsNone(total['site_label'])
        self.assertIsNone(total['role_label'])
        self.assertIsNone(total['range_start'])
        self.assertIsNone(total['range_end'])
        self.assertEqual(total['shift_count'], 4)
        self.assertEqual(total['total_hours'], 16.5)
        self.assertEqual(
            [item['shift_id'] for item in total['items']],
            [first['shift_id'], third['shift_id'], second['shift_id'],
             fourth['shift_id']])
        self.assertEqual([item['hours'] for item in total['items']],
                         [8.0, 3.0, 4.0, 1.5])
        self.assertEqual([item['counted_hours'] for item in total['items']],
                         [8.0, 3.0, 4.0, 1.5])
        for item in total['items']:
            self.assertEqual(set(item), HOUR_ITEM_KEYS)
            self.assertEqual(item['counted_start'], item['shift_start'])
            self.assertEqual(item['counted_end'], item['shift_end'])

        alpha = self.registry.calculate_hours(
            TENANT_A, driver_label='DRIVER-ALPHA')
        self.assertEqual(alpha['driver_label'], 'DRIVER-ALPHA')
        self.assertEqual(alpha['shift_count'], 3)
        self.assertEqual(alpha['total_hours'], 13.5)
        self.assertEqual([item['shift_id'] for item in alpha['items']],
                         [first['shift_id'], second['shift_id'],
                          fourth['shift_id']])
        site_alpha = self.registry.calculate_hours(
            TENANT_A, site_label='SITE_ALPHA')
        self.assertEqual(site_alpha['site_label'], 'SITE_ALPHA')
        self.assertEqual(site_alpha['shift_count'], 3)
        self.assertEqual(site_alpha['total_hours'], 15.0)
        self.assertEqual([item['shift_id'] for item in site_alpha['items']],
                         [first['shift_id'], third['shift_id'],
                          second['shift_id']])
        role = self.registry.calculate_hours(
            TENANT_A, role_label='driver')
        self.assertEqual(role['shift_count'], 3)
        self.assertEqual(role['total_hours'], 12.5)
        relief = self.registry.calculate_hours(
            TENANT_A, role_label='RELIEF_DRIVER')
        self.assertEqual(relief['shift_count'], 1)
        self.assertEqual(relief['total_hours'], 4.0)
        combined = self.registry.calculate_hours(
            TENANT_A, driver_label='driver-alpha', role_label='driver')
        self.assertEqual(combined['shift_count'], 2)
        self.assertEqual(combined['total_hours'], 9.5)
        self.assertEqual([item['shift_id'] for item in combined['items']],
                         [first['shift_id'], fourth['shift_id']])
        combined_site = self.registry.calculate_hours(
            TENANT_A, site_label='site_alpha', role_label='driver')
        self.assertEqual(combined_site['shift_count'], 2)
        self.assertEqual(combined_site['total_hours'], 11.0)
        empty = self.registry.calculate_hours(
            TENANT_A, driver_label='driver-nobody')
        self.assertEqual(empty['shift_count'], 0)
        self.assertEqual(empty['total_hours'], 0.0)
        self.assertEqual(empty['items'], [])

        clipped = self.registry.calculate_hours(
            TENANT_A, range_start=T0 + H, range_end=T0 + 9 * H)
        self.assertEqual(clipped['range_start'], T0 + H)
        self.assertEqual(clipped['range_end'], T0 + 9 * H)
        self.assertEqual(clipped['shift_count'], 3)
        self.assertEqual(clipped['total_hours'], 11.0)
        self.assertEqual([item['shift_id'] for item in clipped['items']],
                         [first['shift_id'], third['shift_id'],
                          second['shift_id']])
        self.assertEqual([item['counted_hours'] for item in clipped['items']],
                         [7.0, 3.0, 1.0])
        self.assertEqual([item['hours'] for item in clipped['items']],
                         [8.0, 3.0, 4.0])
        self.assertEqual(clipped['items'][0]['counted_start'], T0 + H)
        self.assertEqual(clipped['items'][0]['counted_end'], T0 + 8 * H)
        self.assertEqual(clipped['items'][1]['counted_start'], T0 + 2 * H)
        self.assertEqual(clipped['items'][1]['counted_end'], T0 + 5 * H)
        self.assertEqual(clipped['items'][2]['counted_start'], T0 + 8 * H)
        self.assertEqual(clipped['items'][2]['counted_end'], T0 + 9 * H)

        touch_range = self.registry.calculate_hours(
            TENANT_A, range_start=T0 + 8 * H, range_end=T0 + 12 * H)
        self.assertEqual(touch_range['shift_count'], 1)
        self.assertEqual(touch_range['total_hours'], 4.0)
        self.assertEqual([item['shift_id'] for item in touch_range['items']],
                         [second['shift_id']])
        self.assertEqual(touch_range['items'][0]['counted_start'], T0 + 8 * H)
        self.assertEqual(touch_range['items'][0]['counted_end'], T0 + 12 * H)
        self.assertEqual(touch_range['items'][0]['counted_hours'], 4.0)

        alpha_range = self.registry.calculate_hours(
            TENANT_A, driver_label='driver-alpha', range_start=T0 + 11 * H,
            range_end=T0 + 13 * H)
        self.assertEqual(alpha_range['shift_count'], 2)
        self.assertEqual(alpha_range['total_hours'], 2.0)
        self.assertEqual([item['shift_id'] for item in alpha_range['items']],
                         [second['shift_id'], fourth['shift_id']])
        self.assertEqual([item['counted_hours']
                          for item in alpha_range['items']], [1.0, 1.0])
        self.assertEqual(alpha_range['items'][0]['counted_start'],
                         T0 + 11 * H)
        self.assertEqual(alpha_range['items'][0]['counted_end'], T0 + 12 * H)
        self.assertEqual(alpha_range['items'][1]['counted_start'],
                         T0 + 12 * H)
        self.assertEqual(alpha_range['items'][1]['counted_end'], T0 + 13 * H)

        with self.assertRaises(ShiftValidationError) as caught:
            self.registry.calculate_hours(TENANT_A, range_start=T0)
        self.assertEqual(str(caught.exception),
                         'range_start and range_end must be provided together')
        with self.assertRaises(ShiftValidationError) as caught:
            self.registry.calculate_hours(TENANT_A, range_end=T0 + H)
        self.assertEqual(str(caught.exception),
                         'range_start and range_end must be provided together')
        for start, end, message in (
                (None, T0 + H, 'range_start and range_end must be provided together'),
                (T0, None, 'range_start and range_end must be provided together'),
                (True, T0 + H, 'range_start must be a finite number'),
                (T0, 'x', 'range_end must be a finite number'),
                (float('inf'), T0 + H, 'range_start must be a finite number'),
                (T0, float('nan'), 'range_end must be a finite number'),
                (T0 + 10, T0 + 10, 'range_end must be after range_start'),
                (T0 + 10, T0 + 5, 'range_end must be after range_start')):
            with self.assertRaises(ShiftValidationError) as caught:
                self.registry.calculate_hours(
                    TENANT_A, range_start=start, range_end=end)
            self.assertEqual(str(caught.exception), message)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'],
                         events_before)
        self.assertEqual(self.registry.list_shifts(TENANT_A)['count'], 4)

    def test_list_filters_pagination_ordering_events_and_validation(self):
        zeta = self.create('zeta-driver', site='site_b', role='driver',
                           start=T0, end=T0 + H)
        alpha = self.create('Alpha-Driver', site='site_a', role='relief',
                            start=T0 + 2 * H, end=T0 + 3 * H)
        beta = self.create('beta_driver', site='site_a', role='driver',
                           start=T0 + 4 * H, end=T0 + 5 * H)
        gamma = self.create('gamma-driver', site='site_b', role='operator',
                            start=T0 + 6 * H, end=T0 + 7 * H)

        listing = self.registry.list_shifts(TENANT_A)
        self.assertEqual(listing['count'], 4)
        self.assertEqual(
            [item['driver_label'] for item in listing['items']],
            ['zeta-driver', 'Alpha-Driver', 'beta_driver', 'gamma-driver'])
        self.assertEqual(
            [item['driver_label'] for item in self.registry.list_shifts(
                TENANT_A, driver_label='ALPHA-DRIVER')['items']],
            ['Alpha-Driver'])
        self.assertEqual(
            [item['driver_label'] for item in self.registry.list_shifts(
                TENANT_A, site_label='SITE_A')['items']],
            ['Alpha-Driver', 'beta_driver'])
        self.assertEqual(
            [item['driver_label'] for item in self.registry.list_shifts(
                TENANT_A, role_label='DRIVER')['items']],
            ['zeta-driver', 'beta_driver'])
        self.assertEqual(
            [item['driver_label'] for item in self.registry.list_shifts(
                TENANT_A, site_label='site_a', role_label='driver')['items']],
            ['beta_driver'])
        self.assertEqual(
            self.registry.list_shifts(
                TENANT_A, driver_label='beta_driver',
                role_label='relief')['count'], 0)
        page = self.registry.list_shifts(TENANT_A, limit=2, offset=1)
        self.assertEqual([item['driver_label'] for item in page['items']],
                         ['Alpha-Driver', 'beta_driver'])
        tail = self.registry.list_shifts(TENANT_A, limit=2, offset=2)
        self.assertEqual([item['driver_label'] for item in tail['items']],
                         ['beta_driver', 'gamma-driver'])
        self.assertEqual(
            self.registry.list_shifts(TENANT_A, offset=10)['count'], 0)
        self.assertEqual(
            self.registry.list_shifts(TENANT_A, limit=500)['count'], 4)
        self.assertEqual(self.registry.list_shifts(TENANT_C),
                         {'items': [], 'count': 0})
        self.assertEqual(self.registry.get_shift(TENANT_A, alpha['shift_id']),
                         alpha)
        self.assertIsNone(self.registry.get_shift(TENANT_B, alpha['shift_id']))

        events = self.registry.list_events(TENANT_A)
        self.assertEqual(events['count'], 4)
        self.assertEqual([item['action'] for item in events['items']],
                         ['shift_created'] * 4)
        self.assertEqual(
            [item['shift_id'] for item in self.registry.list_events(
                TENANT_A, driver_label='ALPHA-DRIVER')['items']],
            [alpha['shift_id']])
        self.assertEqual(
            [item['shift_id'] for item in self.registry.list_events(
                TENANT_A, shift_id=alpha['shift_id'])['items']],
            [alpha['shift_id']])
        self.assertEqual(
            self.registry.list_events(
                TENANT_A, shift_id=alpha['shift_id'],
                driver_label='zeta-driver')['count'], 0)
        event_page = self.registry.list_events(TENANT_A, limit=2, offset=1)
        self.assertEqual([item['shift_id'] for item in event_page['items']],
                         [alpha['shift_id'], beta['shift_id']])
        self.assertEqual(
            self.registry.list_events(TENANT_A, offset=4)['count'], 0)
        self.assertEqual(self.registry.list_events(TENANT_C),
                         {'items': [], 'count': 0})

        for bad in ('', 'bad driver', 'bad\n' + SECRET_SENTINEL,
                    SECRET_SENTINEL + ' ', 'x' * (MAX_DRIVER_LABEL_LENGTH + 1),
                    123, True):
            with self.assertRaises(ShiftValidationError) as caught:
                self.registry.list_shifts(TENANT_A, driver_label=bad)
            self.assertEqual(str(caught.exception), 'driver_label is invalid')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
            with self.assertRaises(ShiftValidationError) as caught:
                self.registry.list_events(TENANT_A, driver_label=bad)
            self.assertEqual(str(caught.exception), 'driver_label is invalid')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad in ('', 'bad site', 'bad\n' + SECRET_SENTINEL,
                    SECRET_SENTINEL + ' ', 'x' * (MAX_SITE_LABEL_LENGTH + 1),
                    123, True):
            with self.assertRaises(ShiftValidationError) as caught:
                self.registry.list_shifts(TENANT_A, site_label=bad)
            self.assertEqual(str(caught.exception), 'site_label is invalid')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad in ('', 'bad role', 'bad\n' + SECRET_SENTINEL,
                    SECRET_SENTINEL + ' ', 'x' * (MAX_ROLE_LABEL_LENGTH + 1),
                    123, True):
            with self.assertRaises(ShiftValidationError) as caught:
                self.registry.list_shifts(TENANT_A, role_label=bad)
            self.assertEqual(str(caught.exception), 'role_label is invalid')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad in ({'limit': 0}, {'limit': MAX_QUERY_LIMIT + 1},
                    {'limit': True}, {'limit': '1'}, {'offset': -1},
                    {'offset': 100001}, {'offset': False}):
            with self.assertRaises(ShiftValidationError) as caught:
                self.registry.list_shifts(TENANT_A, **bad)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
            with self.assertRaises(ShiftValidationError) as caught:
                self.registry.list_events(TENANT_A, **bad)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        bad_ids = ('bad', 'SHF_' + '0' * 24, 'shf_' + 'g' * 24,
                   'shf_' + '0' * 23, 'shf_' + '0' * 25,
                   SECRET_SENTINEL + ' ', None, 123)
        for bad_id in bad_ids:
            operations = [
                lambda: self.registry.get_shift(TENANT_A, bad_id),
            ]
            if bad_id is not None:
                operations.append(
                    lambda: self.registry.list_events(
                        TENANT_A, shift_id=bad_id))
            for operation in operations:
                with self.assertRaises(ShiftValidationError) as caught:
                    operation()
                self.assertEqual(str(caught.exception),
                                 'shift_id is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.registry.list_shifts(TENANT_A)['count'], 4)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 4)
        self.assertEqual(zeta['hours'], 1.0)
        self.assertEqual(gamma['hours'], 1.0)


class ShiftRosterIsolationValidationAndDurabilityTests(ShiftRosterBase):
    def test_tenant_isolation_same_labels_times_ids_hours_and_events(self):
        shift_a = self.create('shared-driver', tenant=TENANT_A,
                              site='site_a', role='driver',
                              start=T0, end=T0 + 8 * H, actor='a-actor')
        shift_b = self.create('shared-driver', tenant=TENANT_B,
                              site='site_b', role='operator',
                              start=T0, end=T0 + 8 * H, actor='b-actor')
        self.assertNotEqual(shift_a['shift_id'], shift_b['shift_id'])
        self.assertEqual(self.registry.get_shift(
            TENANT_A, shift_a['shift_id']), shift_a)
        self.assertEqual(self.registry.get_shift(
            TENANT_B, shift_b['shift_id']), shift_b)
        self.assertIsNone(self.registry.get_shift(
            TENANT_B, shift_a['shift_id']))
        self.assertIsNone(self.registry.get_shift(
            TENANT_A, shift_b['shift_id']))
        self.assertEqual(
            [item['shift_id'] for item in self.registry.list_shifts(
                TENANT_A)['items']], [shift_a['shift_id']])
        self.assertEqual(
            [item['shift_id'] for item in self.registry.list_shifts(
                TENANT_B)['items']], [shift_b['shift_id']])
        overlap_a = self.registry.overlapping_shifts(
            TENANT_A, 'SHARED-DRIVER', shift_start=T0, shift_end=T0 + 8 * H)
        overlap_b = self.registry.overlapping_shifts(
            TENANT_B, 'shared-driver', shift_start=T0, shift_end=T0 + 8 * H)
        self.assertEqual(overlap_a['count'], 1)
        self.assertEqual(overlap_a['items'][0]['tenant_id'], TENANT_A)
        self.assertEqual(overlap_b['count'], 1)
        self.assertEqual(overlap_b['items'][0]['tenant_id'], TENANT_B)
        self.assertEqual(
            self.registry.calculate_hours(TENANT_A)['total_hours'], 8.0)
        self.assertEqual(
            self.registry.calculate_hours(TENANT_B)['total_hours'], 8.0)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 1)
        self.assertEqual(self.registry.list_events(TENANT_B)['count'], 1)

        with self.assertRaises(ShiftOverlapError) as caught:
            self.create('SHARED-DRIVER', site='site_b', role='operator',
                        start=T0 + H, end=T0 + 2 * H)
        self.assertEqual(
            str(caught.exception),
            'Shift overlaps an existing shift for this driver')
        self.assertNotIn(TENANT_A, str(caught.exception))
        self.assertNotIn('SHARED-DRIVER', str(caught.exception))
        touching_a = self.create('shared-driver', start=T0 + 8 * H,
                                 end=T0 + 10 * H)
        self.assertEqual(touching_a['hours'], 2.0)
        self.assertEqual(
            self.registry.calculate_hours(TENANT_A)['total_hours'], 10.0)
        self.assertEqual(
            self.registry.calculate_hours(TENANT_B)['total_hours'], 8.0)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 2)
        self.assertEqual(self.registry.list_events(TENANT_B)['count'], 1)
        self.assertEqual(self.registry.overlapping_shifts(
            TENANT_B, 'SHARED-DRIVER', shift_start=T0,
            shift_end=T0 + 10 * H)['count'], 1)

        fixed_id = 'shf_' + 'c' * 24
        shared = PilotShiftRosterRegistry(
            self.path, now=lambda: self.clock[0], id_generator=lambda: fixed_id)
        self.addCleanup(shared.close)
        shared_a = shared.create_shift(
            TENANT_A, 'shared-id-a', site_label='site_a',
            role_label='driver', shift_start=T0, shift_end=T0 + 2 * H,
            actor='a-actor')
        shared_b = shared.create_shift(
            TENANT_B, 'shared-id-b', site_label='site_b',
            role_label='driver', shift_start=T0, shift_end=T0 + 2 * H,
            actor='b-actor')
        self.assertEqual(shared_a['shift_id'], fixed_id)
        self.assertEqual(shared_b['shift_id'], fixed_id)
        with self.assertRaises(ShiftOverlapError):
            shared.create_shift(
                TENANT_A, 'shared-id-a', site_label='site_a',
                role_label='driver', shift_start=T0 + H,
                shift_end=T0 + 3 * H, actor='a-actor')
        self.assertEqual(shared.get_shift(TENANT_A, fixed_id), shared_a)
        self.assertEqual(shared.get_shift(TENANT_B, fixed_id), shared_b)
        self.assertEqual(
            [item['action'] for item in shared.list_events(
                TENANT_A, shift_id=fixed_id)['items']], ['shift_created'])
        self.assertEqual(
            [item['action'] for item in shared.list_events(
                TENANT_B, shift_id=fixed_id)['items']], ['shift_created'])
        self.assertTrue(all(item['tenant_id'] == TENANT_A
                            for item in shared.list_events(TENANT_A)['items']))
        self.assertTrue(all(item['tenant_id'] == TENANT_B
                            for item in shared.list_events(TENANT_B)['items']))
        self.assertEqual(shared.get_shift(
            TENANT_A, shift_a['shift_id']), shift_a)
        self.assertEqual(shared.get_shift(
            TENANT_B, shift_b['shift_id']), shift_b)
        self.assertEqual(shared.calculate_hours(
            TENANT_A, driver_label='shared-id-a')['total_hours'], 2.0)
        self.assertEqual(shared.calculate_hours(
            TENANT_B, driver_label='shared-id-b')['total_hours'], 2.0)

    def test_validation_secret_free_errors_no_secret_storage_and_unknown_kwargs(self):
        valid_args = dict(
            site_label='site_validation_alpha', role_label='driver',
            shift_start=T0, shift_end=T0 + 8 * H, actor='tenant-admin-actor')
        bad_tenants = (
            None, '', 123, 'bad tenant ' + SECRET_SENTINEL,
            SECRET_SENTINEL + ' ', 'x' * 201, 'bad\t' + SECRET_SENTINEL)
        for bad in bad_tenants:
            with self.assertRaises(ShiftValidationError) as caught:
                self.registry.create_shift(bad, 'validation-driver',
                                           **valid_args)
            self.assertEqual(str(caught.exception), 'tenant_id is invalid')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        bad_drivers = (
            None, '', 123, True, 'bad driver', 'bad\n' + SECRET_SENTINEL,
            SECRET_SENTINEL + ' ', 'x' * (MAX_DRIVER_LABEL_LENGTH + 1))
        for bad in bad_drivers:
            with self.assertRaises(ShiftValidationError) as caught:
                self.registry.create_shift(
                    TENANT_A, bad, **valid_args)
            self.assertEqual(str(caught.exception), 'driver_label is invalid')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        bad_sites = (
            None, '', 123, True, 'bad site', 'bad\n' + SECRET_SENTINEL,
            SECRET_SENTINEL + ' ', 'x' * (MAX_SITE_LABEL_LENGTH + 1))
        for bad in bad_sites:
            kwargs = dict(valid_args)
            kwargs['site_label'] = bad
            with self.assertRaises(ShiftValidationError) as caught:
                self.registry.create_shift(
                    TENANT_A, 'validation-driver', **kwargs)
            self.assertEqual(str(caught.exception), 'site_label is invalid')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        bad_roles = (
            None, '', 123, True, 'bad role', 'bad\n' + SECRET_SENTINEL,
            SECRET_SENTINEL + ' ', 'x' * (MAX_ROLE_LABEL_LENGTH + 1))
        for bad in bad_roles:
            kwargs = dict(valid_args)
            kwargs['role_label'] = bad
            with self.assertRaises(ShiftValidationError) as caught:
                self.registry.create_shift(
                    TENANT_A, 'validation-driver', **kwargs)
            self.assertEqual(str(caught.exception), 'role_label is invalid')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        bad_actors = (
            None, '', 123, '   ', 'bad\n' + SECRET_SENTINEL,
            'y' * 255, SECRET_SENTINEL + ' ')
        for bad in bad_actors:
            kwargs = dict(valid_args)
            kwargs['actor'] = bad
            with self.assertRaises(ShiftValidationError) as caught:
                self.registry.create_shift(
                    TENANT_A, 'validation-driver', **kwargs)
            self.assertEqual(str(caught.exception), 'actor is invalid')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for label in ('shift_start', 'shift_end'):
            for bad in (None, True, False, '0', float('inf'), float('nan'),
                        [T0], SECRET_SENTINEL):
                kwargs = dict(valid_args)
                kwargs[label] = bad
                with self.assertRaises(ShiftValidationError) as caught:
                    self.registry.create_shift(
                        TENANT_A, 'validation-driver', **kwargs)
                self.assertEqual(str(caught.exception),
                                 label + ' must be a finite number')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for start, end in ((T0, T0), (T0 + 10, T0), (T0, T0 - 1)):
            kwargs = dict(valid_args)
            kwargs['shift_start'] = start
            kwargs['shift_end'] = end
            with self.assertRaises(ShiftValidationError) as caught:
                self.registry.create_shift(
                    TENANT_A, 'validation-driver', **kwargs)
            self.assertEqual(str(caught.exception),
                             'shift_end must be after shift_start')
        kwargs = dict(valid_args)
        kwargs['shift_start'] = -1e308
        kwargs['shift_end'] = 1e308
        with self.assertRaises(ShiftValidationError) as caught:
            self.registry.create_shift(TENANT_A, 'validation-driver', **kwargs)
        self.assertEqual(str(caught.exception),
                         'shift_start and shift_end are out of range')
        self.assertEqual(self.registry.list_shifts(TENANT_A),
                         {'items': [], 'count': 0})
        self.assertEqual(self.registry.list_events(TENANT_A),
                         {'items': [], 'count': 0})

        created = self.registry.create_shift(
            TENANT_A, 'validation-driver', **valid_args)
        shift_id = created['shift_id']
        for bad_tenant in bad_tenants:
            for operation in (
                    lambda: self.registry.get_shift(bad_tenant, shift_id),
                    lambda: self.registry.list_shifts(bad_tenant),
                    lambda: self.registry.overlapping_shifts(
                        bad_tenant, 'validation-driver', shift_start=T0,
                        shift_end=T0 + H),
                    lambda: self.registry.calculate_hours(bad_tenant),
                    lambda: self.registry.list_events(bad_tenant)):
                with self.assertRaises(ShiftValidationError) as caught:
                    operation()
                self.assertEqual(str(caught.exception), 'tenant_id is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad in bad_drivers:
            if bad is None:
                continue
            for operation in (
                    lambda: self.registry.list_shifts(
                        TENANT_A, driver_label=bad),
                    lambda: self.registry.overlapping_shifts(
                        TENANT_A, bad, shift_start=T0, shift_end=T0 + H),
                    lambda: self.registry.calculate_hours(
                        TENANT_A, driver_label=bad),
                    lambda: self.registry.list_events(
                        TENANT_A, driver_label=bad)):
                with self.assertRaises(ShiftValidationError) as caught:
                    operation()
                self.assertEqual(str(caught.exception),
                                 'driver_label is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad in bad_sites:
            if bad is None:
                continue
            for operation in (
                    lambda: self.registry.list_shifts(
                        TENANT_A, site_label=bad),
                    lambda: self.registry.calculate_hours(
                        TENANT_A, site_label=bad)):
                with self.assertRaises(ShiftValidationError) as caught:
                    operation()
                self.assertEqual(str(caught.exception),
                                 'site_label is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad in bad_roles:
            if bad is None:
                continue
            for operation in (
                    lambda: self.registry.list_shifts(
                        TENANT_A, role_label=bad),
                    lambda: self.registry.calculate_hours(
                        TENANT_A, role_label=bad)):
                with self.assertRaises(ShiftValidationError) as caught:
                    operation()
                self.assertEqual(str(caught.exception),
                                 'role_label is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_range in (
                {'range_start': None, 'range_end': T0 + H},
                {'range_start': T0, 'range_end': None},
                {'range_start': True, 'range_end': T0 + H},
                {'range_start': T0, 'range_end': 'x'},
                {'range_start': T0 + H, 'range_end': T0},
                {'range_start': T0 + H, 'range_end': T0 + H}):
            with self.assertRaises(ShiftValidationError) as caught:
                self.registry.calculate_hours(TENANT_A, **bad_range)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        bad_ids = ('bad', 'SHF_' + '0' * 24, 'shf_' + 'g' * 24,
                   'shf_' + '0' * 23, 'shf_' + '0' * 25,
                   SECRET_SENTINEL + ' ', None, 123)
        for bad_id in bad_ids:
            operations = [
                lambda: self.registry.get_shift(TENANT_A, bad_id),
            ]
            if bad_id is not None:
                operations.append(
                    lambda: self.registry.list_events(
                        TENANT_A, shift_id=bad_id))
            for operation in operations:
                with self.assertRaises(ShiftValidationError) as caught:
                    operation()
                self.assertEqual(str(caught.exception),
                                 'shift_id is invalid')
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad in ({'limit': 0}, {'limit': MAX_QUERY_LIMIT + 1},
                    {'limit': True}, {'limit': '1'}, {'offset': -1},
                    {'offset': 100001}, {'offset': False}):
            for operation in (
                    lambda: self.registry.list_shifts(TENANT_A, **bad),
                    lambda: self.registry.list_events(TENANT_A, **bad)):
                with self.assertRaises(ShiftValidationError) as caught:
                    operation()
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))

        with self.assertRaises(TypeError):
            self.registry.create_shift(
                TENANT_A, 'validation-driver-2', secret=SECRET_SENTINEL,
                **valid_args)
        with self.assertRaises(TypeError):
            kwargs = dict(valid_args)
            self.registry.create_shift(
                TENANT_A, 'validation-driver-2', notes=SECRET_SENTINEL,
                **kwargs)
        with self.assertRaises(TypeError):
            self.registry.get_shift(TENANT_A, shift_id,
                                    secret=SECRET_SENTINEL)
        with self.assertRaises(TypeError):
            self.registry.list_shifts(TENANT_A, secret=SECRET_SENTINEL)
        with self.assertRaises(TypeError):
            self.registry.overlapping_shifts(
                TENANT_A, 'validation-driver', shift_start=T0,
                shift_end=T0 + H, secret=SECRET_SENTINEL)
        with self.assertRaises(TypeError):
            self.registry.calculate_hours(TENANT_A, secret=SECRET_SENTINEL)
        with self.assertRaises(TypeError):
            self.registry.list_events(TENANT_A, secret=SECRET_SENTINEL)
        self.assertEqual(self.registry.get_shift(TENANT_A, shift_id), created)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 1)

        tables, raw = self.db_dump()
        self.assertEqual(set(tables), {SHIFTS_TABLE, EVENTS_TABLE})
        with sqlite3.connect(self.path) as db:
            columns = []
            for table in tables:
                columns.extend(row[1] for row in db.execute(
                    'PRAGMA table_info(' + table + ')'))
        forbidden_terms = (
            'secret', 'password', 'token', 'cookie', 'credential', 'api_key',
            'apikey', 'price', 'currency', 'cost', 'wage', 'salary',
            'billing', 'customer', 'tier', 'email', 'phone', 'address',
            'dob', 'note', 'reason', 'content', 'bytes')
        for forbidden in forbidden_terms:
            self.assertFalse(any(forbidden in column.lower()
                                 for column in columns))
        for forbidden in ('secret', 'password', 'token', 'cookie',
                          'credential', 'price', 'currency', 'billing',
                          'wage', 'customer', 'phone', 'email', 'notes'):
            self.assertNotIn(forbidden, raw)
        self.assertNotIn(SECRET_SENTINEL.lower(), raw)

    def test_bad_clock_id_generator_duplicate_closed_memory_storage(self):
        with self.assertRaises(ShiftValidationError) as caught:
            PilotShiftRosterRegistry(self.path, now='not-callable')
        self.assertEqual(str(caught.exception), 'now must be callable')
        with self.assertRaises(ShiftValidationError) as caught:
            PilotShiftRosterRegistry(self.path, id_generator='not-callable')
        self.assertEqual(str(caught.exception),
                         'id_generator must be callable')

        for bad_now in (None, True, '0', float('inf'), float('nan')):
            store = PilotShiftRosterRegistry(
                self.path, now=lambda value=bad_now: value)
            self.addCleanup(store.close)
            with self.assertRaises(ShiftRosterError) as caught:
                store.create_shift(
                    TENANT_A, 'clock-driver', site_label='site_home_alpha',
                    role_label='driver', shift_start=T0,
                    shift_end=T0 + H, actor='actor')
            self.assertEqual(str(caught.exception), 'Shift clock is invalid')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))

        def raising_clock():
            raise RuntimeError(SECRET_SENTINEL)

        raising_store = PilotShiftRosterRegistry(self.path, now=raising_clock)
        self.addCleanup(raising_store.close)
        with self.assertRaises(ShiftRosterError) as caught:
            raising_store.create_shift(
                TENANT_A, 'clock-driver', site_label='site_home_alpha',
                role_label='driver', shift_start=T0, shift_end=T0 + H,
                actor='actor')
        self.assertEqual(str(caught.exception), 'Shift clock is invalid')
        self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.registry.list_shifts(TENANT_A)['count'], 0)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 0)

        bad_generators = (
            lambda: SECRET_SENTINEL,
            lambda: 123,
            lambda: 'shf_short',
            lambda: 'SHF_' + 'a' * 24,
            lambda: 'shf_' + 'g' * 24,
            lambda: 'shf_' + 'a' * 23,
        )
        for generator in bad_generators:
            store = PilotShiftRosterRegistry(
                self.path, now=lambda: T0, id_generator=generator)
            self.addCleanup(store.close)
            with self.assertRaises(ShiftRosterError) as caught:
                store.create_shift(
                    TENANT_A, 'clock-driver', site_label='site_home_alpha',
                    role_label='driver', shift_start=T0,
                    shift_end=T0 + H, actor='actor')
            self.assertEqual(str(caught.exception),
                             'Shift id generator is invalid')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))

        def raising_generator():
            raise RuntimeError(SECRET_SENTINEL)

        raising_gen_store = PilotShiftRosterRegistry(
            self.path, now=lambda: T0, id_generator=raising_generator)
        self.addCleanup(raising_gen_store.close)
        with self.assertRaises(ShiftRosterError) as caught:
            raising_gen_store.create_shift(
                TENANT_A, 'clock-driver', site_label='site_home_alpha',
                role_label='driver', shift_start=T0, shift_end=T0 + H,
                actor='actor')
        self.assertEqual(str(caught.exception),
                         'Shift id generator is invalid')
        self.assertNotIn(SECRET_SENTINEL, str(caught.exception))

        duplicate_path = self.root / 'duplicate.sqlite3'
        duplicate = PilotShiftRosterRegistry(
            duplicate_path, now=lambda: self.clock[0],
            id_generator=lambda: 'shf_' + 'a' * 24)
        self.addCleanup(duplicate.close)
        first = duplicate.create_shift(
            TENANT_A, 'first-driver', site_label='site_home_alpha',
            role_label='driver', shift_start=T0, shift_end=T0 + H,
            actor='actor')
        self.assertEqual(first['shift_id'], 'shf_' + 'a' * 24)
        with self.assertRaises(ShiftStorageError) as caught:
            duplicate.create_shift(
                TENANT_A, 'second-driver', site_label='site_home_alpha',
                role_label='driver', shift_start=T0 + 2 * H,
                shift_end=T0 + 3 * H, actor='actor')
        self.assertEqual(str(caught.exception), 'Could not allocate shift id')
        self.assertEqual(duplicate.list_shifts(TENANT_A)['count'], 1)
        self.assertEqual(duplicate.list_events(TENANT_A)['count'], 1)
        self.assertIsNone(duplicate.get_shift(
            TENANT_A, 'shf_' + 'b' * 24))

        closed = PilotShiftRosterRegistry(
            self.root / 'closed.sqlite3', now=lambda: self.clock[0])
        closed.close()
        for operation in (
                lambda: closed.create_shift(
                    TENANT_A, 'closed-driver', site_label='site_home_alpha',
                    role_label='driver', shift_start=T0,
                    shift_end=T0 + H, actor='actor'),
                lambda: closed.get_shift(TENANT_A, SHIFT_ID_ONE),
                lambda: closed.list_shifts(TENANT_A),
                lambda: closed.overlapping_shifts(
                    TENANT_A, 'closed-driver', shift_start=T0,
                    shift_end=T0 + H),
                lambda: closed.calculate_hours(TENANT_A),
                lambda: closed.list_events(TENANT_A)):
            with self.assertRaises(ShiftStorageError) as caught:
                operation()
            self.assertEqual(str(caught.exception),
                             'Shift storage unavailable')

        with PilotShiftRosterRegistry(
                ':memory:', now=lambda: T0,
                id_generator=lambda: 'shf_' + 'b' * 24) as memory_store:
            stored = memory_store.create_shift(
                TENANT_A, 'memory-driver', site_label='site_home_alpha',
                role_label='driver', shift_start=T0, shift_end=T0 + 2 * H,
                actor='memory-actor')
            self.assertEqual(stored['shift_id'], 'shf_' + 'b' * 24)
            self.assertEqual(
                memory_store.get_shift(TENANT_A, stored['shift_id']),
                stored)
            self.assertEqual(memory_store.list_shifts(TENANT_A)['count'], 1)
            self.assertEqual(
                memory_store.overlapping_shifts(
                    TENANT_A, 'memory-driver', shift_start=T0 + H,
                    shift_end=T0 + 3 * H)['count'], 1)
            self.assertEqual(
                memory_store.calculate_hours(TENANT_A)['total_hours'], 2.0)
            self.assertEqual(memory_store.list_events(TENANT_A)['count'], 1)
        with self.assertRaises(ShiftStorageError):
            memory_store.list_shifts(TENANT_A)

    def test_persistence_reopen_permissions_triggers_and_restart_isolation(self):
        shift_a = self.create('alpha-driver', tenant=TENANT_A, site='site_a',
                              role='driver', start=T0, end=T0 + 8 * H,
                              actor='a-actor')
        shift_b = self.create('bravo-driver', tenant=TENANT_B, site='site_b',
                              role='operator', start=T0 + H,
                              end=T0 + 3 * H, actor='b-actor')
        self.advance(10)
        shift_a2 = self.create('charlie-driver', tenant=TENANT_A, site='site_a',
                               role='relief', start=T0 + 10 * H,
                               end=T0 + 12 * H, actor='a-actor')
        events_a_before = self.registry.list_events(TENANT_A)
        events_b_before = self.registry.list_events(TENANT_B)
        self.assertEqual(events_a_before['count'], 2)
        self.assertEqual(events_b_before['count'], 1)
        self.registry.close()

        self.advance(100)
        reopened = PilotShiftRosterRegistry(
            self.path, now=lambda: self.clock[0],
            id_generator=lambda: 'shf_' + 'b' * 24)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.get_shift(
            TENANT_A, shift_a['shift_id']), shift_a)
        self.assertEqual(reopened.get_shift(
            TENANT_A, shift_a2['shift_id']), shift_a2)
        self.assertEqual(reopened.get_shift(
            TENANT_B, shift_b['shift_id']), shift_b)
        self.assertIsNone(reopened.get_shift(
            TENANT_A, shift_b['shift_id']))
        self.assertEqual(reopened.list_shifts(TENANT_A)['count'], 2)
        self.assertEqual(reopened.list_shifts(TENANT_B)['count'], 1)
        self.assertEqual(reopened.list_events(TENANT_A), events_a_before)
        self.assertEqual(reopened.list_events(TENANT_B), events_b_before)
        self.assertEqual(
            reopened.calculate_hours(TENANT_A)['total_hours'], 10.0)
        self.assertEqual(
            reopened.calculate_hours(TENANT_B)['total_hours'], 2.0)
        self.assertEqual(reopened.overlapping_shifts(
            TENANT_A, 'alpha-driver', shift_start=T0 + 4 * H,
            shift_end=T0 + 6 * H)['count'], 1)

        fresh = reopened.create_shift(
            TENANT_A, 'alpha-driver', site_label='site_a', role_label='driver',
            shift_start=T0 + 8 * H, shift_end=T0 + 10 * H, actor='fresh-actor')
        self.assertEqual(fresh['shift_id'], 'shf_' + 'b' * 24)
        self.assertEqual(fresh['hours'], 2.0)
        self.assertEqual(fresh['created_at'], T0 + 110)
        self.assertEqual(reopened.list_shifts(TENANT_A)['count'], 3)
        self.assertEqual(reopened.list_shifts(TENANT_B)['count'], 1)
        self.assertEqual(reopened.list_events(TENANT_A)['count'], 3)
        self.assertEqual(reopened.list_events(TENANT_B)['count'], 1)
        alpha_hours = reopened.calculate_hours(
            TENANT_A, driver_label='ALPHA-DRIVER')
        self.assertEqual(alpha_hours['shift_count'], 2)
        self.assertEqual(alpha_hours['total_hours'], 10.0)
        self.assertEqual([item['shift_id'] for item in alpha_hours['items']],
                         [shift_a['shift_id'], fresh['shift_id']])
        with self.assertRaises(ShiftOverlapError):
            reopened.create_shift(
                TENANT_A, 'alpha-driver', site_label='site_b',
                role_label='operator', shift_start=T0 + 9 * H,
                shift_end=T0 + 11 * H, actor='fresh-actor')
        self.assertEqual(reopened.list_events(TENANT_A)['count'], 3)
        self.assertEqual(reopened.calculate_hours(
            TENANT_A)['total_hours'], 12.0)
        self.assertEqual(stat.S_IMODE(os.stat(self.root).st_mode) & 0o077, 0)
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode) & 0o077, 0)

        before_a = reopened.get_shift(TENANT_A, shift_a['shift_id'])
        before_a2 = reopened.get_shift(TENANT_A, shift_a2['shift_id'])
        before_b = reopened.get_shift(TENANT_B, shift_b['shift_id'])
        before_fresh = reopened.get_shift(TENANT_A, fresh['shift_id'])
        before_events_a = reopened.list_events(TENANT_A)
        before_events_b = reopened.list_events(TENANT_B)
        with sqlite3.connect(self.path) as db:
            for statement, params in (
                    ("UPDATE " + SHIFTS_TABLE +
                     " SET driver_label='tamper' WHERE tenant_id=? AND shift_id=?",
                     (TENANT_A, shift_a['shift_id'])),
                    ("UPDATE " + SHIFTS_TABLE +
                     " SET shift_end=shift_end+1 WHERE tenant_id=? AND shift_id=?",
                     (TENANT_A, shift_a['shift_id'])),
                    ("DELETE FROM " + SHIFTS_TABLE +
                     " WHERE tenant_id=? AND shift_id=?",
                     (TENANT_B, shift_b['shift_id'])),
                    ("UPDATE " + EVENTS_TABLE +
                     " SET actor='tamper' WHERE tenant_id=?",
                     (TENANT_A,)),
                    ("DELETE FROM " + EVENTS_TABLE +
                     " WHERE tenant_id=?", (TENANT_A,))):
                with self.assertRaises(sqlite3.DatabaseError):
                    db.execute(statement, params)
        self.assertEqual(
            reopened.get_shift(TENANT_A, shift_a['shift_id']), before_a)
        self.assertEqual(
            reopened.get_shift(TENANT_A, shift_a2['shift_id']), before_a2)
        self.assertEqual(
            reopened.get_shift(TENANT_B, shift_b['shift_id']), before_b)
        self.assertEqual(
            reopened.get_shift(TENANT_A, fresh['shift_id']), before_fresh)
        self.assertEqual(reopened.list_events(TENANT_A), before_events_a)
        self.assertEqual(reopened.list_events(TENANT_B), before_events_b)
        self.assertEqual(reopened.calculate_hours(
            TENANT_A)['total_hours'], 12.0)
        tables, raw = self.db_dump()
        self.assertEqual(set(tables), {SHIFTS_TABLE, EVENTS_TABLE})
        self.assertNotIn(SECRET_SENTINEL.lower(), raw)
        self.assertNotIn('password', raw)
        self.assertNotIn('token', raw)
        self.assertEqual({path.name for path in self.root.iterdir()},
                         {'shift_roster.sqlite3'})
        reopened.close()
        with self.assertRaises(ShiftStorageError):
            reopened.list_shifts(TENANT_A)


if __name__ == '__main__':
    unittest.main()
