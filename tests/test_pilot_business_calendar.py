"""A378 deterministic synthetic tests for pilot business calendar registry.

Temp SQLite/in-memory fixtures and injected clocks only; no real holidays,
authoritative holiday feeds, authorities, jurisdictions, customers, prices,
fees, network, email, provider, deployment, secrets or package calls. Covers
caller-supplied tenant-scoped calendar entries (region/date/entry-type/name
labels), deletion with append-only audit history, strict tenant/region
isolation, weekend + registered non-working business-day calculations, next
business-day and business-days-between queries, bounded lists/counts,
secret-free non-echoing errors, private persistence/reopen, concurrency, and
import/schema/caller-supplied honesty hygiene.
"""
import ast
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
import json
import math
from pathlib import Path
import sqlite3
import stat
import tempfile
import unittest
from unittest import mock

from corridor_lifeline import pilot_business_calendar as calendar

BASE = datetime(2026, 12, 21, 0, 0, 0, tzinfo=timezone.utc)
SECOND = timedelta(seconds=1)
SECRET_MARKER = 'SYNTHETIC-A378-SECRET-MARKER-47'
TENANT_A = 'tenant_alpha'
TENANT_B = 'tenant_beta'
TENANT_C = 'tenant_gamma'
CAL_A = 'cal_' + 'a' * 24
CAL_B = 'cal_' + 'b' * 24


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


def entry_payload(**overrides):
    value = {
        'region_label': 'Perth Metro',
        'date': '2026-12-25',
        'entry_type_label': 'public-holiday',
        'name_label': 'Synthetic Holiday A',
    }
    value.update(overrides)
    return value


class ConstructorStorageValidationTests(unittest.TestCase):
    def test_constants_constructor_private_storage_context_aliases_bounds(self):
        self.assertEqual(calendar.ENTRY_ID_PREFIX, 'cal_')
        self.assertEqual(calendar.EVENT_ACTIONS, ('created', 'deleted'))
        self.assertEqual(calendar.WEEKEND_DAYS, (5, 6))
        self.assertEqual(calendar.DEFAULT_MAX_ENTRIES_PER_TENANT, 1000)
        self.assertEqual(calendar.HARD_MAX_ENTRIES_PER_TENANT, 10000)
        self.assertEqual(calendar.MAX_SEARCH_DAYS, 3660)
        self.assertEqual(calendar.MAX_DATE_RANGE_DAYS, 36600)
        self.assertEqual(calendar.DEFAULT_LIST_LIMIT, 200)
        self.assertEqual(calendar.MAX_LIST_LIMIT, 500)
        self.assertEqual(calendar.MAX_LIST_OFFSET, 100000)
        self.assertIn('Caller-supplied', calendar.CALLER_SUPPLIED_NOTICE)
        self.assertIn('not an authoritative holiday feed',
                      calendar.CALLER_SUPPLIED_NOTICE)
        self.assertIs(calendar.BusinessCalendarRegistry,
                      calendar.PilotBusinessCalendarRegistry)
        self.assertIs(calendar.PilotBusinessCalendarStore,
                      calendar.PilotBusinessCalendarRegistry)

        for bad_now in (42, 'clock', []):
            with self.assertRaises(calendar.BusinessCalendarValidationError):
                calendar.PilotBusinessCalendarRegistry(':memory:', now=bad_now)
        for bad_generator in (42, 'ids', []):
            with self.assertRaises(calendar.BusinessCalendarValidationError):
                calendar.PilotBusinessCalendarRegistry(
                    ':memory:', id_generator=bad_generator)
        for bad_max in (None, 0, -1, True, 1.5, '2', 10001):
            with self.assertRaises(
                    calendar.BusinessCalendarValidationError) as caught:
                calendar.PilotBusinessCalendarRegistry(
                    ':memory:', max_entries_per_tenant=bad_max)
            self.assertIn('max_entries_per_tenant', str(caught.exception))

        limited = calendar.PilotBusinessCalendarRegistry(
            ':memory:', now=FakeClock(BASE), max_entries_per_tenant=1)
        self.addCleanup(limited.close)
        self.assertEqual(limited.max_entries_per_tenant, 1)
        first = limited.create_entry(TENANT_A, **entry_payload())
        self.assertEqual(first['entry_id'][:4], 'cal_')
        self.assertEqual(len(first['entry_id']), 28)
        with self.assertRaises(calendar.BusinessCalendarLimitError) as caught:
            limited.create_entry(
                TENANT_A, **entry_payload(name_label='Synthetic Limit B'))
        self.assertEqual(
            str(caught.exception),
            'Business calendar entry limit reached for this tenant')
        self.assertEqual(len(limited.list_entries(TENANT_A)), 1)
        other = limited.create_entry(
            TENANT_B, **entry_payload(name_label='Synthetic Limit C'))
        self.assertEqual(other['tenant_id'], TENANT_B)
        self.assertEqual(len(limited.list_history(TENANT_A)), 1)

        # Invalid/fake storage paths fail closed with static errors.
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            real = root / 'real.sqlite3'
            real.write_bytes(b'')
            link = root / 'link.sqlite3'
            link.symlink_to(real)
            for bad_path in (root, link, '', None, 123):
                with self.assertRaises(
                        calendar.BusinessCalendarStorageError) as caught:
                    calendar.PilotBusinessCalendarRegistry(bad_path)
                self.assertEqual(str(caught.exception),
                                 'Business calendar storage unavailable')

        # In-memory context manager, deterministic ids and idempotent close.
        with calendar.PilotBusinessCalendarRegistry(
                ':memory:', now=FakeClock(BASE),
                id_generator=DeterministicIds()) as store:
            created = store.create_entry(TENANT_A, **entry_payload())
            self.assertEqual(created['entry_id'], 'cal_' + '0' * 24)
            self.assertEqual(store.get_entry(
                TENANT_A, created['entry_id']), created)
        store.close()
        store.close()
        with self.assertRaises(calendar.BusinessCalendarStorageError) as caught:
            store.list_entries(TENANT_A)
        self.assertEqual(str(caught.exception),
                         'Business calendar storage is closed')

        bad_output = calendar.PilotBusinessCalendarRegistry(
            ':memory:', now=FakeClock(BASE),
            id_generator=lambda prefix: 'bad_' + '0' * 24)
        self.addCleanup(bad_output.close)
        with self.assertRaises(
                calendar.BusinessCalendarValidationError) as caught:
            bad_output.create_entry(TENANT_A, **entry_payload())
        self.assertEqual(str(caught.exception),
                         'Business calendar id generator is invalid')
        self.assertEqual(bad_output.list_entries(TENANT_A), [])
        self.assertEqual(bad_output.list_history(TENANT_A), [])

        def raising_generator(prefix):
            raise RuntimeError('generator failed ' + SECRET_MARKER)

        raising = calendar.PilotBusinessCalendarRegistry(
            ':memory:', now=FakeClock(BASE),
            id_generator=raising_generator)
        self.addCleanup(raising.close)
        with self.assertRaises(
                calendar.BusinessCalendarValidationError) as caught:
            raising.create_entry(TENANT_A, **entry_payload())
        self.assertEqual(str(caught.exception),
                         'Business calendar id generator is invalid')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(raising.list_entries(TENANT_A), [])

    def test_create_validation_secret_free_errors_and_extra_fields(self):
        store = calendar.PilotBusinessCalendarRegistry(
            ':memory:', now=FakeClock(BASE), id_generator=DeterministicIds())
        self.addCleanup(store.close)

        first = store.create_entry(
            TENANT_A, **entry_payload(date=date(2026, 12, 25)))
        self.assertEqual(first['created_by'], 'system')
        self.assertEqual(first['created_at'], iso(BASE))
        self.assertTrue(first['caller_supplied_only'])
        self.assertIs(first['authoritative_holiday_feed'], False)
        self.assertEqual(first['caller_supplied_notice'],
                         calendar.CALLER_SUPPLIED_NOTICE)
        self.assertEqual(first['external_calls'], 0)
        self.assertEqual(first['weekday'], 4)
        self.assertIs(first['is_weekend'], False)
        leap = store.create_entry(
            TENANT_A, **entry_payload(
                region_label='Regional WA', date='2028-02-29',
                name_label='Synthetic Leap Day'))
        self.assertEqual(leap['date'], '2028-02-29')
        entries_before = store.list_entries(TENANT_A)
        history_before = store.list_history(TENANT_A)

        for bad_tenant in (None, 123, '', ' tenant', 'tenant ', 'a b',
                           'a\tb', 'x\n', 't' * 201, ['tenant']):
            with self.assertRaises(
                    calendar.BusinessCalendarValidationError) as caught:
                store.create_entry(
                    bad_tenant, **entry_payload(
                        date='2027-01-04', name_label='Synthetic Bad Tenant'))
            self.assertEqual(str(caught.exception),
                             'A valid tenant_id is required')

        label_fields = (
            ('region_label', 'Region label'),
            ('entry_type_label', 'Entry type label'),
            ('name_label', 'Name label'),
        )
        for field, display in label_fields:
            for bad_value in (None, 123, '', '   ', 'bad\nvalue',
                              'bad\x00value', '\ud800', 'x' * 161):
                with self.assertRaises(
                        calendar.BusinessCalendarValidationError) as caught:
                    store.create_entry(
                        TENANT_A, **entry_payload(
                            date='2027-01-04', **{field: bad_value}))
                message = str(caught.exception)
                self.assertTrue(message.startswith(display), message)
                self.assertNotIn(SECRET_MARKER, message)
            for secret_value in (
                    'token=' + SECRET_MARKER,
                    'Bearer SYNTHETICSECRET',
                    'sk-' + 'a' * 12,
                    'password: ' + SECRET_MARKER):
                with self.assertRaises(
                        calendar.BusinessCalendarSecretError) as caught:
                    store.create_entry(
                        TENANT_A, **entry_payload(
                            date='2027-01-04', **{field: secret_value}))
                self.assertEqual(
                    str(caught.exception),
                    display + ' must not contain secret-like values')
                self.assertNotIn(SECRET_MARKER, str(caught.exception))

        for bad_date in ('2026-13-01', '2026-02-30', '2026-2-3', '20261221',
                         datetime(2026, 12, 25, tzinfo=timezone.utc),
                         None, 20261225, ['2026-12-25']):
            with self.assertRaises(
                    calendar.BusinessCalendarValidationError) as caught:
                store.create_entry(
                    TENANT_A, **entry_payload(
                        date=bad_date, name_label='Synthetic Bad Date'))
            self.assertEqual(str(caught.exception),
                             'date must be a valid YYYY-MM-DD date')

        for bad_actor in ('', '   ', 'bad\x00actor', 123, ['ops'],
                          'a' * 255, '\ud800'):
            with self.assertRaises(
                    calendar.BusinessCalendarValidationError) as caught:
                store.create_entry(
                    TENANT_A, **entry_payload(
                        date='2027-01-04', name_label='Synthetic Bad Actor',
                        actor=bad_actor))
            self.assertEqual(str(caught.exception), 'Actor is invalid')
        redacted = store.create_entry(
            TENANT_A, **entry_payload(
                date='2027-01-04', name_label='Synthetic Redacted Actor',
                actor='token=' + SECRET_MARKER))
        self.assertEqual(redacted['created_by'], calendar.REDACTED)
        self.assertEqual(store.list_history(TENANT_A)[-1]['actor'],
                         calendar.REDACTED)
        self.assertNotIn(SECRET_MARKER,
                         json.dumps(store.list_history(TENANT_A),
                                    sort_keys=True))

        # Extra authority/feed/commercial/contact fields are refused with a
        # fixed static message that never echoes raw values.
        for extra in (
                {'authority': SECRET_MARKER},
                {'holiday_feed_url': 'https://example.invalid'},
                {'source_url': 'synthetic'},
                {'country_code': 'AU'},
                {'jurisdiction': 'Synthetic'},
                {'fee': 10},
                {'price': 10},
                {'cost': 10},
                {'currency': 'AUD'},
                {'customer': 'Synthetic Customer'},
                {'contact': 'Synthetic Contact'},
                {'email': 'synthetic@example.invalid'},
                {'phone': '000'},
                {'token': SECRET_MARKER},
                {'notes': 'Synthetic note'}):
            with self.assertRaises(
                    calendar.BusinessCalendarValidationError) as caught:
                store.create_entry(
                    TENANT_A, **entry_payload(
                        date='2027-01-05', name_label='Synthetic Extra',
                        **extra))
            self.assertEqual(str(caught.exception),
                             'Unsupported fields are not accepted')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))

        # Duplicate normalized tuple conflicts without creating rows/history
        # and without echoing labels.
        normalized_before = store.list_entries(TENANT_A)
        normalized_history = store.list_history(TENANT_A)
        with self.assertRaises(
                calendar.BusinessCalendarConflictError) as caught:
            store.create_entry(
                TENANT_A, **entry_payload(
                    region_label='  PERTH   METRO  ',
                    entry_type_label='PUBLIC-HOLIDAY',
                    name_label='  synthetic holiday a  '))
        self.assertEqual(str(caught.exception),
                         'Calendar entry already exists')
        self.assertEqual(store.list_entries(TENANT_A), normalized_before)
        self.assertEqual(store.list_history(TENANT_A), normalized_history)
        other_day = store.create_entry(
            TENANT_A, **entry_payload(
                date='2026-12-28', name_label='Synthetic Holiday A'))
        self.assertNotEqual(other_day['entry_id'], first['entry_id'])
        self.assertEqual(store.list_history(TENANT_A)[-1]['action'],
                         'created')

        # The same deterministic entry id may exist independently per tenant.
        shared = calendar.PilotBusinessCalendarRegistry(
            ':memory:', now=FakeClock(BASE),
            id_generator=DeterministicIds(values=[CAL_A, CAL_A]))
        self.addCleanup(shared.close)
        tenant_one = shared.create_entry(
            TENANT_A, **entry_payload(date='2027-01-06'))
        tenant_two = shared.create_entry(
            TENANT_B, **entry_payload(date='2027-01-06'))
        self.assertEqual(tenant_one['entry_id'], CAL_A)
        self.assertEqual(tenant_two['entry_id'], CAL_A)
        self.assertEqual(shared.list_entries(TENANT_A), [tenant_one])
        self.assertEqual(shared.list_entries(TENANT_B), [tenant_two])
        self.assertNotIn(SECRET_MARKER,
                         json.dumps(entries_before + normalized_before,
                                    sort_keys=True))
        self.assertNotIn(SECRET_MARKER,
                         json.dumps(history_before + normalized_history,
                                    sort_keys=True))


class BusinessDayCalculationTests(unittest.TestCase):
    def _seed_store(self):
        clock = FakeClock(BASE)
        store = calendar.PilotBusinessCalendarRegistry(
            ':memory:', now=clock, id_generator=DeterministicIds())
        self.addCleanup(store.close)
        store.create_entry(
            TENANT_A, **entry_payload(
                region_label='Perth Metro', date='2026-12-25',
                entry_type_label='public-holiday',
                name_label='Synthetic Holiday A'))
        store.create_entry(
            TENANT_A, **entry_payload(
                region_label='Perth Metro', date='2026-12-28',
                entry_type_label='shutdown',
                name_label='Synthetic Shutdown A'))
        store.create_entry(
            TENANT_A, **entry_payload(
                region_label='Perth Metro', date='2026-12-26',
                entry_type_label='maintenance-day',
                name_label='Synthetic Weekend Entry'))
        store.create_entry(
            TENANT_A, **entry_payload(
                region_label='Perth Metro', date='2026-12-25',
                entry_type_label='shutdown',
                name_label='Synthetic Second Holiday A'))
        store.create_entry(
            TENANT_A, **entry_payload(
                region_label='Regional WA', date='2026-12-25',
                entry_type_label='public-holiday',
                name_label='Synthetic Holiday B'))
        store.create_entry(
            TENANT_B, **entry_payload(
                region_label='Perth Metro', date='2026-12-25',
                entry_type_label='public-holiday',
                name_label='Synthetic Tenant B Holiday'))
        return store, clock

    def test_business_day_status_regions_weekend_precedence_and_clock(self):
        store, clock = self._seed_store()
        history_before = (store.list_history(TENANT_A),
                          store.list_history(TENANT_B))
        entries_before = (store.list_entries(TENANT_A),
                          store.list_entries(TENANT_B))

        friday = store.business_day_status(
            TENANT_A, '2026-12-25', region_label='Perth Metro')
        self.assertEqual(friday['tenant_id'], TENANT_A)
        self.assertEqual(friday['region_label'], 'Perth Metro')
        self.assertEqual(friday['date'], '2026-12-25')
        self.assertEqual(friday['weekday'], 4)
        self.assertIs(friday['is_weekend'], False)
        self.assertIs(friday['is_non_working_entry'], True)
        self.assertIs(friday['is_business_day'], False)
        self.assertEqual(friday['reason'], 'registered_non_working')
        self.assertEqual(
            [item['entry_type_label'] for item in friday['entries']],
            ['public-holiday', 'shutdown'])
        self.assertEqual(friday['entries'][0]['name_label'],
                         'Synthetic Holiday A')
        self.assertEqual(friday['entries'][1]['name_label'],
                         'Synthetic Second Holiday A')
        for entry in friday['entries']:
            self.assertIs(entry['caller_supplied_only'], True)
            self.assertIs(entry['authoritative_holiday_feed'], False)
            self.assertEqual(entry['caller_supplied_notice'],
                             calendar.CALLER_SUPPLIED_NOTICE)
            self.assertEqual(entry['external_calls'], 0)
        self.assertIs(friday['caller_supplied_only'], True)
        self.assertIs(friday['authoritative_holiday_feed'], False)
        self.assertEqual(friday['caller_supplied_notice'],
                         calendar.CALLER_SUPPLIED_NOTICE)
        self.assertEqual(friday['external_calls'], 0)

        # Weekend precedence holds even when a weekend entry is registered.
        saturday = store.business_day_status(
            TENANT_A, date(2026, 12, 26), region_label='Perth Metro')
        self.assertEqual(saturday['weekday'], 5)
        self.assertIs(saturday['is_weekend'], True)
        self.assertIs(saturday['is_non_working_entry'], True)
        self.assertIs(saturday['is_business_day'], False)
        self.assertEqual(saturday['reason'], 'weekend')
        self.assertEqual(len(saturday['entries']), 1)
        self.assertEqual(saturday['entries'][0]['entry_type_label'],
                         'maintenance-day')

        sunday = store.business_day_status(
            TENANT_A, '2026-12-27', region_label='Perth Metro')
        self.assertEqual(sunday['weekday'], 6)
        self.assertIs(sunday['is_weekend'], True)
        self.assertIs(sunday['is_non_working_entry'], False)
        self.assertIs(sunday['is_business_day'], False)
        self.assertEqual(sunday['reason'], 'weekend')
        self.assertEqual(sunday['entries'], [])

        monday = store.business_day_status(
            TENANT_A, '2026-12-28', region_label='Perth Metro')
        self.assertEqual(monday['weekday'], 0)
        self.assertIs(monday['is_weekend'], False)
        self.assertIs(monday['is_non_working_entry'], True)
        self.assertIs(monday['is_business_day'], False)
        self.assertEqual(monday['reason'], 'registered_non_working')
        self.assertEqual([item['entry_type_label']
                          for item in monday['entries']], ['shutdown'])

        tuesday = store.business_day_status(
            TENANT_A, '2026-12-29', region_label='Perth Metro')
        self.assertEqual(tuesday['weekday'], 1)
        self.assertIs(tuesday['is_weekend'], False)
        self.assertIs(tuesday['is_non_working_entry'], False)
        self.assertIs(tuesday['is_business_day'], True)
        self.assertEqual(tuesday['reason'], 'business_day')
        self.assertEqual(tuesday['entries'], [])

        regional = store.business_day_status(
            TENANT_A, '2026-12-25', region_label='Regional WA')
        self.assertIs(regional['is_business_day'], False)
        self.assertEqual(regional['reason'], 'registered_non_working')
        self.assertEqual(
            [item['name_label'] for item in regional['entries']],
            ['Synthetic Holiday B'])

        # Case/whitespace/width-insensitive region matching on normalized keys.
        alias = store.business_day_status(
            TENANT_A, '2026-12-25', region_label='  PERTH   METRO  ')
        self.assertEqual(alias['region_label'], 'PERTH   METRO')
        self.assertEqual(len(alias['entries']), 2)
        self.assertIs(alias['is_business_day'], False)
        width = store.business_day_status(
            TENANT_A, '2026-12-25', region_label='Ｐｅｒｔｈ Metro')
        self.assertEqual(len(width['entries']), 2)
        self.assertIs(width['is_business_day'], False)

        # Region and tenant isolation: empty regions/other tenants are simply
        # business days with no registered entries (no authoritative claim).
        empty_region = store.business_day_status(
            TENANT_A, '2026-12-25', region_label='Other Region')
        self.assertIs(empty_region['is_business_day'], True)
        self.assertEqual(empty_region['reason'], 'business_day')
        self.assertEqual(empty_region['entries'], [])
        other_tenant = store.business_day_status(
            TENANT_C, '2026-12-25', region_label='Perth Metro')
        self.assertIs(other_tenant['is_business_day'], True)
        self.assertEqual(other_tenant['entries'], [])
        tenant_b = store.business_day_status(
            TENANT_B, '2026-12-25', region_label='Perth Metro')
        self.assertIs(tenant_b['is_business_day'], False)
        self.assertEqual(
            [item['name_label'] for item in tenant_b['entries']],
            ['Synthetic Tenant B Holiday'])
        tenant_b_regional = store.business_day_status(
            TENANT_B, '2026-12-25', region_label='Regional WA')
        self.assertIs(tenant_b_regional['is_business_day'], True)
        self.assertEqual(tenant_b_regional['entries'], [])

        # Injected clock default date and explicit aware at override.
        clock.value = datetime(2026, 12, 25, 23, 59, tzinfo=timezone.utc)
        default_day = store.business_day_status(
            TENANT_A, region_label='Perth Metro')
        self.assertEqual(default_day['date'], '2026-12-25')
        self.assertIs(default_day['is_business_day'], False)
        explicit_next = store.business_day_status(
            TENANT_A, region_label='Perth Metro',
            at=datetime(2026, 12, 29, 0, 0, tzinfo=timezone.utc))
        self.assertEqual(explicit_next['date'], '2026-12-29')
        self.assertIs(explicit_next['is_business_day'], True)
        plus8 = timezone(timedelta(hours=8))
        boundary_before = store.business_day_status(
            TENANT_A, region_label='Perth Metro',
            at=datetime(2026, 12, 26, 7, 59, tzinfo=plus8))
        self.assertEqual(boundary_before['date'], '2026-12-25')
        boundary_after = store.business_day_status(
            TENANT_A, region_label='Perth Metro',
            at=datetime(2026, 12, 26, 8, 0, tzinfo=plus8))
        self.assertEqual(boundary_after['date'], '2026-12-26')
        self.assertEqual(boundary_after['reason'], 'weekend')

        self.assertIs(store.is_business_day(
            TENANT_A, '2026-12-29', region_label='Perth Metro'), True)
        self.assertIs(store.is_business_day(
            TENANT_A, '2026-12-25', region_label='Perth Metro'), False)
        self.assertIs(store.is_business_day(
            TENANT_A, '2026-12-28', region_label='Perth Metro'), False)
        self.assertIs(store.is_business_day(
            TENANT_A, '2026-12-26', region_label='Perth Metro'), False)

        for bad_tenant in (None, 'bad tenant'):
            with self.assertRaises(
                    calendar.BusinessCalendarValidationError) as caught:
                store.business_day_status(
                    bad_tenant, '2026-12-25', region_label='Perth Metro')
            self.assertEqual(str(caught.exception),
                             'A valid tenant_id is required')
        with self.assertRaises(calendar.BusinessCalendarValidationError) as caught:
            store.business_day_status(
                TENANT_A, '2026-13-01', region_label='Perth Metro')
        self.assertEqual(str(caught.exception),
                         'date must be a valid YYYY-MM-DD date')
        with self.assertRaises(calendar.BusinessCalendarSecretError) as caught:
            store.business_day_status(
                TENANT_A, '2026-12-25',
                region_label='token=' + SECRET_MARKER)
        self.assertEqual(str(caught.exception),
                         'Region label must not contain secret-like values')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        with self.assertRaises(calendar.BusinessCalendarValidationError) as caught:
            store.business_day_status(
                TENANT_A, region_label='Perth Metro',
                at=datetime(2026, 12, 25))
        self.assertEqual(str(caught.exception),
                         'at must be a timezone-aware timestamp')

        # Calculations are read-only: no entries or audit rows change.
        self.assertEqual(store.list_history(TENANT_A), history_before[0])
        self.assertEqual(store.list_history(TENANT_B), history_before[1])
        self.assertEqual(store.list_entries(TENANT_A), entries_before[0])
        self.assertEqual(store.list_entries(TENANT_B), entries_before[1])

    def test_next_business_day_include_start_regions_horizon_and_clock(self):
        clock = FakeClock(datetime(2026, 12, 25, 12, 0, 0,
                                   tzinfo=timezone.utc))
        store = calendar.PilotBusinessCalendarRegistry(
            ':memory:', now=clock, id_generator=DeterministicIds())
        self.addCleanup(store.close)
        store.create_entry(
            TENANT_A, **entry_payload(
                region_label='Perth Metro', date='2026-12-25',
                entry_type_label='public-holiday',
                name_label='Synthetic Holiday A'))
        store.create_entry(
            TENANT_A, **entry_payload(
                region_label='Perth Metro', date='2026-12-28',
                entry_type_label='shutdown',
                name_label='Synthetic Shutdown A'))
        store.create_entry(
            TENANT_A, **entry_payload(
                region_label='Perth Metro', date='2026-12-26',
                entry_type_label='maintenance-day',
                name_label='Synthetic Weekend Entry'))
        store.create_entry(
            TENANT_A, **entry_payload(
                region_label='Regional WA', date='2026-12-25',
                entry_type_label='public-holiday',
                name_label='Synthetic Holiday B'))
        history_before = store.list_history(TENANT_A)

        result = store.next_business_day(
            TENANT_A, region_label='Perth Metro')
        self.assertEqual(result, {
            'tenant_id': TENANT_A,
            'region_label': 'Perth Metro',
            'from_date': '2026-12-25',
            'include_start': False,
            'next_business_date': '2026-12-29',
            'weekday': 1,
            'days_advanced': 4,
            'checked_at': iso(clock.value),
            'caller_supplied_only': True,
            'authoritative_holiday_feed': False,
            'caller_supplied_notice': calendar.CALLER_SUPPLIED_NOTICE,
            'external_calls': 0,
        })
        inclusive = store.next_business_day(
            TENANT_A, region_label='Perth Metro', include_start=True)
        self.assertEqual(inclusive['from_date'], '2026-12-25')
        self.assertEqual(inclusive['include_start'], True)
        self.assertEqual(inclusive['next_business_date'], '2026-12-29')
        self.assertEqual(inclusive['days_advanced'], 4)

        same_day = store.next_business_day(
            TENANT_A, region_label='Perth Metro', from_date='2026-12-29',
            include_start=True)
        self.assertEqual(same_day['next_business_date'], '2026-12-29')
        self.assertEqual(same_day['days_advanced'], 0)
        next_day = store.next_business_day(
            TENANT_A, region_label='Perth Metro',
            from_date=date(2026, 12, 29), include_start=False)
        self.assertEqual(next_day['from_date'], '2026-12-29')
        self.assertEqual(next_day['next_business_date'], '2026-12-30')
        self.assertEqual(next_day['days_advanced'], 1)
        weekend_anchor = store.next_business_day(
            TENANT_A, region_label='Perth Metro', from_date='2026-12-26',
            include_start=True)
        self.assertEqual(weekend_anchor['next_business_date'], '2026-12-29')
        self.assertEqual(weekend_anchor['days_advanced'], 3)

        # Region/tenant scoping: Monday 28 is only non-working in Perth Metro.
        regional = store.next_business_day(
            TENANT_A, region_label='Regional WA', from_date='2026-12-25')
        self.assertEqual(regional['next_business_date'], '2026-12-28')
        self.assertEqual(regional['days_advanced'], 3)
        empty = store.next_business_day(
            TENANT_A, region_label='Empty Region', from_date='2026-12-25')
        self.assertEqual(empty['next_business_date'], '2026-12-28')
        self.assertEqual(empty['days_advanced'], 3)
        other_tenant = store.next_business_day(
            TENANT_C, region_label='Perth Metro', from_date='2026-12-25')
        self.assertEqual(other_tenant['next_business_date'], '2026-12-28')
        self.assertEqual(other_tenant['days_advanced'], 3)
        alias = store.next_business_day(
            TENANT_A, region_label='  PERTH   METRO  ',
            from_date='2026-12-25')
        self.assertEqual(alias['region_label'], 'PERTH   METRO')
        self.assertEqual(alias['next_business_date'], '2026-12-29')

        # Explicit aware at provides the anchor when from_date is omitted.
        explicit = store.next_business_day(
            TENANT_A, region_label='Perth Metro',
            at=datetime(2026, 12, 27, 5, 0, tzinfo=timezone.utc))
        self.assertEqual(explicit['from_date'], '2026-12-27')
        self.assertEqual(explicit['next_business_date'], '2026-12-29')
        self.assertEqual(explicit['days_advanced'], 2)
        self.assertEqual(explicit['checked_at'],
                         iso(datetime(2026, 12, 27, 5, 0,
                                      tzinfo=timezone.utc)))
        plus8 = timezone(timedelta(hours=8))
        shifted = store.next_business_day(
            TENANT_A, region_label='Perth Metro',
            at=datetime(2026, 12, 25, 9, 0, tzinfo=plus8))
        self.assertEqual(shifted['checked_at'],
                         iso(datetime(2026, 12, 25, 1, 0,
                                      tzinfo=timezone.utc)))
        self.assertEqual(shifted['from_date'], '2026-12-25')

        for bad in ('yes', 1, 0, None, []):
            with self.assertRaises(
                    calendar.BusinessCalendarValidationError) as caught:
                store.next_business_day(
                    TENANT_A, region_label='Perth Metro',
                    include_start=bad)
            self.assertEqual(str(caught.exception),
                             'include_start must be a boolean')
        with self.assertRaises(calendar.BusinessCalendarValidationError) as caught:
            store.next_business_day(
                TENANT_A, region_label='Perth Metro', from_date='2026-2-3')
        self.assertEqual(str(caught.exception),
                         'from_date must be a valid YYYY-MM-DD date')
        with self.assertRaises(calendar.BusinessCalendarSecretError) as caught:
            store.next_business_day(
                TENANT_A, region_label='password=' + SECRET_MARKER)
        self.assertEqual(str(caught.exception),
                         'Region label must not contain secret-like values')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_at in ('bad', datetime(2026, 12, 25), True, [],
                       SECRET_MARKER):
            with self.assertRaises(
                    calendar.BusinessCalendarValidationError) as caught:
                store.next_business_day(
                    TENANT_A, region_label='Perth Metro', at=bad_at)
            self.assertEqual(str(caught.exception),
                             'at must be a timezone-aware timestamp')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))

        # Bounded search horizon raises a fixed error without writes.
        with mock.patch.object(calendar, 'MAX_SEARCH_DAYS', 3):
            with self.assertRaises(
                    calendar.BusinessCalendarHorizonError) as caught:
                store.next_business_day(
                    TENANT_A, region_label='Perth Metro',
                    from_date='2026-12-25')
            self.assertEqual(
                str(caught.exception),
                'No business day found within the search horizon')
        with mock.patch.object(calendar, 'MAX_SEARCH_DAYS', 4):
            found = store.next_business_day(
                TENANT_A, region_label='Perth Metro',
                from_date='2026-12-25')
            self.assertEqual(found['next_business_date'], '2026-12-29')

        self.assertEqual(store.list_history(TENANT_A), history_before)

    def test_business_days_between_half_open_counts_and_validation(self):
        store, _clock = self._seed_store()
        history_before = (store.list_history(TENANT_A),
                          store.list_history(TENANT_B))
        entries_before = (store.list_entries(TENANT_A),
                          store.list_entries(TENANT_B))

        perth = store.business_days_between(
            TENANT_A, '2026-12-21', '2026-12-29',
            region_label='Perth Metro')
        self.assertEqual(perth, {
            'tenant_id': TENANT_A,
            'region_label': 'Perth Metro',
            'start_date': '2026-12-21',
            'end_date': '2026-12-29',
            'calendar_days': 8,
            'weekend_days': 2,
            'registered_non_working_days': 2,
            'business_days': 4,
            'caller_supplied_only': True,
            'authoritative_holiday_feed': False,
            'caller_supplied_notice': calendar.CALLER_SUPPLIED_NOTICE,
            'external_calls': 0,
        })
        regional = store.business_days_between(
            TENANT_A, '2026-12-21', '2026-12-29',
            region_label='Regional WA')
        self.assertEqual(regional['calendar_days'], 8)
        self.assertEqual(regional['weekend_days'], 2)
        self.assertEqual(regional['registered_non_working_days'], 1)
        self.assertEqual(regional['business_days'], 5)
        empty = store.business_days_between(
            TENANT_A, '2026-12-21', '2026-12-29',
            region_label='Empty Region')
        self.assertEqual(empty['calendar_days'], 8)
        self.assertEqual(empty['weekend_days'], 2)
        self.assertEqual(empty['registered_non_working_days'], 0)
        self.assertEqual(empty['business_days'], 6)
        other_tenant = store.business_days_between(
            TENANT_C, '2026-12-21', '2026-12-29',
            region_label='Perth Metro')
        self.assertEqual(other_tenant['business_days'], 6)
        self.assertEqual(other_tenant['registered_non_working_days'], 0)
        tenant_b = store.business_days_between(
            TENANT_B, '2026-12-21', '2026-12-29',
            region_label='Perth Metro')
        self.assertEqual(tenant_b['registered_non_working_days'], 1)
        self.assertEqual(tenant_b['business_days'], 5)
        alias = store.business_days_between(
            TENANT_A, '2026-12-21', '2026-12-29',
            region_label='  PERTH   METRO  ')
        self.assertEqual(alias['region_label'], 'PERTH   METRO')
        self.assertEqual(alias['business_days'], 4)
        date_objects = store.business_days_between(
            TENANT_A, date(2026, 12, 21), date(2026, 12, 29),
            region_label='Perth Metro')
        self.assertEqual(date_objects, perth)

        # Half-open [start, end): same day is empty; end-exclusive boundary.
        same_day = store.business_days_between(
            TENANT_A, '2026-12-29', '2026-12-29',
            region_label='Perth Metro')
        self.assertEqual(same_day['calendar_days'], 0)
        self.assertEqual(same_day['weekend_days'], 0)
        self.assertEqual(same_day['registered_non_working_days'], 0)
        self.assertEqual(same_day['business_days'], 0)
        friday_saturday = store.business_days_between(
            TENANT_A, '2026-12-25', '2026-12-26',
            region_label='Perth Metro')
        self.assertEqual(friday_saturday['calendar_days'], 1)
        self.assertEqual(friday_saturday['weekend_days'], 0)
        self.assertEqual(friday_saturday['registered_non_working_days'], 1)
        self.assertEqual(friday_saturday['business_days'], 0)
        friday_sunday = store.business_days_between(
            TENANT_A, '2026-12-25', '2026-12-27',
            region_label='Perth Metro')
        self.assertEqual(friday_sunday['calendar_days'], 2)
        self.assertEqual(friday_sunday['weekend_days'], 1)
        self.assertEqual(friday_sunday['registered_non_working_days'], 1)
        self.assertEqual(friday_sunday['business_days'], 0)
        year_crossing = store.business_days_between(
            TENANT_A, '2026-12-31', '2027-01-04',
            region_label='Perth Metro')
        self.assertEqual(year_crossing['calendar_days'], 4)
        self.assertEqual(year_crossing['weekend_days'], 2)
        self.assertEqual(year_crossing['registered_non_working_days'], 0)
        self.assertEqual(year_crossing['business_days'], 2)

        with self.assertRaises(
                calendar.BusinessCalendarValidationError) as caught:
            store.business_days_between(
                TENANT_A, '2026-12-29', '2026-12-21',
                region_label='Perth Metro')
        self.assertEqual(str(caught.exception),
                         'end_date must not be before start_date')
        with self.assertRaises(
                calendar.BusinessCalendarValidationError) as caught:
            store.business_days_between(
                TENANT_A, '2026-13-01', '2026-12-29',
                region_label='Perth Metro')
        self.assertEqual(str(caught.exception),
                         'start_date must be a valid YYYY-MM-DD date')
        with self.assertRaises(
                calendar.BusinessCalendarValidationError) as caught:
            store.business_days_between(
                TENANT_A, '2026-12-21', '2026-12-32',
                region_label='Perth Metro')
        self.assertEqual(str(caught.exception),
                         'end_date must be a valid YYYY-MM-DD date')
        with self.assertRaises(
                calendar.BusinessCalendarValidationError) as caught:
            store.business_days_between(
                'bad tenant', '2026-12-21', '2026-12-29',
                region_label='Perth Metro')
        self.assertEqual(str(caught.exception),
                         'A valid tenant_id is required')
        with self.assertRaises(calendar.BusinessCalendarSecretError) as caught:
            store.business_days_between(
                TENANT_A, '2026-12-21', '2026-12-29',
                region_label='secret=' + SECRET_MARKER)
        self.assertEqual(str(caught.exception),
                         'Region label must not contain secret-like values')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        with self.assertRaises(
                calendar.BusinessCalendarHorizonError) as caught:
            store.business_days_between(
                TENANT_A, '2000-01-01', '2200-01-01',
                region_label='Perth Metro')
        self.assertEqual(str(caught.exception),
                         'Date range exceeds the supported horizon')
        # Exactly MAX_DATE_RANGE_DAYS is accepted and invariants hold.
        far_start = date(2026, 1, 1)
        far_end = far_start + timedelta(
            days=calendar.MAX_DATE_RANGE_DAYS)
        far = store.business_days_between(
            TENANT_A, far_start, far_end, region_label='Empty Region')
        self.assertEqual(far['calendar_days'],
                         calendar.MAX_DATE_RANGE_DAYS)
        self.assertEqual(far['registered_non_working_days'], 0)
        self.assertEqual(
            far['weekend_days'] + far['business_days'],
            calendar.MAX_DATE_RANGE_DAYS)
        self.assertGreater(far['business_days'], 0)

        self.assertEqual(store.list_history(TENANT_A), history_before[0])
        self.assertEqual(store.list_history(TENANT_B), history_before[1])
        self.assertEqual(store.list_entries(TENANT_A), entries_before[0])
        self.assertEqual(store.list_entries(TENANT_B), entries_before[1])


class IsolationPersistenceHygieneTests(unittest.TestCase):
    def test_tenant_isolation_listing_delete_history_filters_and_redaction(self):
        clock = FakeClock(BASE)
        store = calendar.PilotBusinessCalendarRegistry(
            ':memory:', now=clock, id_generator=DeterministicIds())
        self.addCleanup(store.close)
        first = store.create_entry(
            TENANT_A, **entry_payload(
                region_label='Perth Metro', date='2026-12-28',
                entry_type_label='shutdown',
                name_label='Synthetic A1'))
        regional = store.create_entry(
            TENANT_A, **entry_payload(
                region_label='Regional WA', date='2026-12-25',
                entry_type_label='public-holiday',
                name_label='Synthetic A2'))
        lower = store.create_entry(
            TENANT_A, **entry_payload(
                region_label='perth metro', date='2026-12-25',
                entry_type_label='maintenance-day',
                name_label='Synthetic A3'))
        secret_actor = store.create_entry(
            TENANT_A, **entry_payload(
                region_label='Perth Metro', date='2026-12-25',
                entry_type_label='public-holiday',
                name_label='Synthetic A4',
                actor='token=' + SECRET_MARKER))
        tenant_b_entry = store.create_entry(
            TENANT_B, **entry_payload(
                region_label='Perth Metro', date='2026-12-25',
                entry_type_label='public-holiday',
                name_label='Synthetic B1'))
        self.assertEqual(
            [first['entry_id'], regional['entry_id'], lower['entry_id'],
             secret_actor['entry_id'], tenant_b_entry['entry_id']],
            ['cal_' + f'{index:024x}' for index in range(5)])
        self.assertEqual(secret_actor['created_by'], calendar.REDACTED)

        # Deterministic order: date ASC, region_key ASC, entry_id ASC.
        listed = store.list_entries(TENANT_A)
        self.assertEqual(
            [item['entry_id'] for item in listed],
            [lower['entry_id'], secret_actor['entry_id'],
             regional['entry_id'], first['entry_id']])
        self.assertEqual(len(store.list_entries(TENANT_B)), 1)
        self.assertEqual(store.list_entries(TENANT_B)[0]['entry_id'],
                         tenant_b_entry['entry_id'])
        self.assertEqual(store.list_entries(TENANT_B)[0]['tenant_id'],
                         TENANT_B)
        self.assertEqual(store.get_entry(
            TENANT_A, secret_actor['entry_id']), secret_actor)
        self.assertIsNone(store.get_entry(
            TENANT_A, tenant_b_entry['entry_id']))
        self.assertEqual(store.get_entry(
            TENANT_B, tenant_b_entry['entry_id']), tenant_b_entry)
        self.assertIsNone(store.get_entry(TENANT_C, first['entry_id']))

        # Normalized region/type filters, inclusive dates, pagination.
        perth = store.list_entries(
            TENANT_A, region_label='  PERTH   METRO  ')
        self.assertEqual(
            [item['entry_id'] for item in perth],
            [lower['entry_id'], secret_actor['entry_id'],
             first['entry_id']])
        self.assertEqual(
            [item['entry_id'] for item in store.list_entries(
                TENANT_A, region_label='Ｐｅｒｔｈ Metro')],
            [lower['entry_id'], secret_actor['entry_id'],
             first['entry_id']])
        public = store.list_entries(
            TENANT_A, entry_type_label='PUBLIC-HOLIDAY')
        self.assertEqual(
            [item['entry_id'] for item in public],
            [secret_actor['entry_id'], regional['entry_id']])
        self.assertEqual(
            [item['entry_id'] for item in store.list_entries(
                TENANT_A, start_date='2026-12-26')],
            [first['entry_id']])
        self.assertEqual(
            [item['entry_id'] for item in store.list_entries(
                TENANT_A, end_date='2026-12-25')],
            [lower['entry_id'], secret_actor['entry_id'],
             regional['entry_id']])
        self.assertEqual(
            [item['entry_id'] for item in store.list_entries(
                TENANT_A, start_date='2026-12-25',
                end_date='2026-12-25')],
            [lower['entry_id'], secret_actor['entry_id'],
             regional['entry_id']])
        combined = store.list_entries(
            TENANT_A, region_label='Perth Metro',
            entry_type_label='public-holiday',
            start_date=date(2026, 12, 25), end_date=date(2026, 12, 25))
        self.assertEqual([item['entry_id'] for item in combined],
                         [secret_actor['entry_id']])
        full_ids = [item['entry_id'] for item in listed]
        for offset in range(len(full_ids) + 2):
            page = store.list_entries(
                TENANT_A, limit=1, offset=offset)
            self.assertEqual([item['entry_id'] for item in page],
                             full_ids[offset:offset + 1])
        self.assertEqual(store.list_entries(
            TENANT_A, limit=500, offset=100000), [])

        for bad_limit in (0, -1, 501, True, '2', 1.0, None):
            with self.assertRaises(
                    calendar.BusinessCalendarValidationError) as caught:
                store.list_entries(TENANT_A, limit=bad_limit)
            self.assertEqual(str(caught.exception),
                             'limit must be an integer from 1 to 500')
        for bad_offset in (-1, 100001, True, '0', 1.0, None):
            with self.assertRaises(
                    calendar.BusinessCalendarValidationError) as caught:
                store.list_entries(TENANT_A, offset=bad_offset)
            self.assertEqual(str(caught.exception),
                             'offset must be an integer from 0 to 100000')
        with self.assertRaises(
                calendar.BusinessCalendarValidationError) as caught:
            store.list_entries(
                TENANT_A, start_date='2026-12-26', end_date='2026-12-25')
        self.assertEqual(str(caught.exception),
                         'start_date must not be later than end_date')
        with self.assertRaises(calendar.BusinessCalendarSecretError) as caught:
            store.list_entries(
                TENANT_A, region_label='token=' + SECRET_MARKER)
        self.assertEqual(str(caught.exception),
                         'Region label must not contain secret-like values')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        with self.assertRaises(calendar.BusinessCalendarSecretError) as caught:
            store.list_entries(
                TENANT_A, entry_type_label='token=' + SECRET_MARKER)
        self.assertEqual(str(caught.exception),
                         'Entry type label must not contain secret-like values')
        with self.assertRaises(
                calendar.BusinessCalendarValidationError) as caught:
            store.list_entries(TENANT_A, start_date='2026-13-01')
        self.assertEqual(str(caught.exception),
                         'start_date must be a valid YYYY-MM-DD date')
        with self.assertRaises(
                calendar.BusinessCalendarValidationError) as caught:
            store.list_entries(TENANT_A, end_date='2026-13-01')
        self.assertEqual(str(caught.exception),
                         'end_date must be a valid YYYY-MM-DD date')

        for bad_id in ('', 'cal_', 'cal_123', 'CAL_' + 'a' * 24,
                       'pmt_' + 'a' * 24, 'cal_' + 'G' * 24, 123, None,
                       'cal_' + 'a' * 25):
            with self.assertRaises(
                    calendar.BusinessCalendarValidationError) as caught:
                store.get_entry(TENANT_A, bad_id)
            self.assertEqual(str(caught.exception),
                             'Calendar entry id is invalid')
        for bad_tenant in (None, '', 'bad tenant'):
            with self.assertRaises(
                    calendar.BusinessCalendarValidationError) as caught:
                store.list_entries(bad_tenant)
            self.assertEqual(str(caught.exception),
                             'A valid tenant_id is required')

        # Initial history is tenant-scoped, chronological and append-only.
        history_a = store.list_history(TENANT_A)
        self.assertEqual(len(history_a), 4)
        self.assertEqual([row['event_id'] for row in history_a],
                         sorted(row['event_id'] for row in history_a))
        self.assertTrue(all(row['tenant_id'] == TENANT_A
                            for row in history_a))
        self.assertEqual([row['action'] for row in history_a],
                         ['created'] * 4)
        self.assertEqual([row['actor'] for row in history_a],
                         ['system', 'system', 'system',
                          calendar.REDACTED])
        self.assertTrue(all(row['at'] == iso(BASE) for row in history_a))
        self.assertEqual(history_a[3]['detail'], {
            'region_label': 'Perth Metro',
            'date': '2026-12-25',
            'entry_type_label': 'public-holiday',
            'name_label': 'Synthetic A4',
            'weekday': 4,
            'is_weekend': False,
        })
        self.assertEqual(history_a[0]['detail']['date'], '2026-12-28')
        self.assertEqual(history_a[0]['detail']['weekday'], 0)
        self.assertIs(history_a[0]['detail']['is_weekend'], False)
        history_b = store.list_history(TENANT_B)
        self.assertEqual(len(history_b), 1)
        self.assertEqual(history_b[0]['tenant_id'], TENANT_B)
        self.assertEqual(history_b[0]['entry_id'],
                         tenant_b_entry['entry_id'])
        self.assertEqual(history_b[0]['actor'], 'system')
        self.assertNotIn(SECRET_MARKER, json.dumps(
            history_a + history_b, sort_keys=True))

        # Delete failures do not mutate entries/history and never echo inputs.
        before_delete_a = store.list_entries(TENANT_A)
        before_delete_history = store.list_history(TENANT_A)
        with self.assertRaises(
                calendar.BusinessCalendarNotFoundError) as caught:
            store.delete_entry(TENANT_A, tenant_b_entry['entry_id'])
        self.assertEqual(str(caught.exception),
                         'Calendar entry not found')
        with self.assertRaises(
                calendar.BusinessCalendarNotFoundError) as caught:
            store.delete_entry(TENANT_A, CAL_B)
        self.assertEqual(str(caught.exception),
                         'Calendar entry not found')
        with self.assertRaises(
                calendar.BusinessCalendarValidationError) as caught:
            store.delete_entry(TENANT_A, 'cal_short')
        self.assertEqual(str(caught.exception),
                         'Calendar entry id is invalid')
        with self.assertRaises(
                calendar.BusinessCalendarValidationError) as caught:
            store.delete_entry(
                TENANT_A, first['entry_id'],
                reason='token=' + SECRET_MARKER)
        self.assertEqual(str(caught.exception), 'Reason is invalid')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_reason in (123, 'bad\x00reason', 'x' * 501, '\ud800'):
            with self.assertRaises(
                    calendar.BusinessCalendarValidationError) as caught:
                store.delete_entry(
                    TENANT_A, first['entry_id'], reason=bad_reason)
            self.assertEqual(str(caught.exception), 'Reason is invalid')
        with self.assertRaises(
                calendar.BusinessCalendarValidationError) as caught:
            store.delete_entry(TENANT_A, first['entry_id'], actor='bad\x00')
        self.assertEqual(str(caught.exception), 'Actor is invalid')
        self.assertEqual(store.list_entries(TENANT_A), before_delete_a)
        self.assertEqual(store.list_history(TENANT_A),
                         before_delete_history)
        self.assertEqual(store.get_entry(TENANT_B,
                                          tenant_b_entry['entry_id']),
                         tenant_b_entry)

        # Successful delete appends a deleted snapshot with redacted actor.
        clock.value = BASE + 5 * SECOND
        removed = store.delete_entry(
            TENANT_A, first['entry_id'],
            actor='token=' + SECRET_MARKER,
            reason='Synthetic duplicate cleanup')
        self.assertEqual(removed, first)
        self.assertIsNone(store.get_entry(TENANT_A, first['entry_id']))
        self.assertEqual(
            [item['entry_id'] for item in store.list_entries(TENANT_A)],
            [lower['entry_id'], secret_actor['entry_id'],
             regional['entry_id']])
        history_a = store.list_history(TENANT_A)
        self.assertEqual(len(history_a), 5)
        deleted = history_a[-1]
        self.assertEqual(deleted['action'], 'deleted')
        self.assertEqual(deleted['entry_id'], first['entry_id'])
        self.assertEqual(deleted['actor'], calendar.REDACTED)
        self.assertEqual(deleted['at'], iso(BASE + 5 * SECOND))
        self.assertEqual(deleted['detail'], {
            'region_label': 'Perth Metro',
            'date': '2026-12-28',
            'entry_type_label': 'shutdown',
            'name_label': 'Synthetic A1',
            'weekday': 0,
            'is_weekend': False,
            'reason': 'Synthetic duplicate cleanup',
        })
        self.assertNotIn(SECRET_MARKER, json.dumps(
            history_a + store.list_history(TENANT_B), sort_keys=True))
        with self.assertRaises(
                calendar.BusinessCalendarNotFoundError) as caught:
            store.delete_entry(
                TENANT_A, first['entry_id'], actor='ops')
        self.assertEqual(str(caught.exception),
                         'Calendar entry not found')
        self.assertEqual(store.list_history(TENANT_A), history_a)

        # Deleted tuple may be re-registered as a fresh entry + created event.
        clock.value = BASE + 10 * SECOND
        recreated = store.create_entry(
            TENANT_A, **entry_payload(
                region_label='Perth Metro', date='2026-12-28',
                entry_type_label='shutdown',
                name_label='Synthetic A1'),
            actor='ops')
        self.assertEqual(recreated['entry_id'], 'cal_' + f'{5:024x}')
        history_a = store.list_history(TENANT_A)
        self.assertEqual(len(history_a), 6)
        self.assertEqual(history_a[-1]['action'], 'created')
        self.assertEqual(history_a[-1]['entry_id'], recreated['entry_id'])
        self.assertEqual(history_a[-1]['actor'], 'ops')
        self.assertEqual(history_a[-1]['at'], iso(BASE + 10 * SECOND))
        self.assertEqual(
            [item['entry_id'] for item in store.list_entries(TENANT_A)],
            [lower['entry_id'], secret_actor['entry_id'],
             regional['entry_id'], recreated['entry_id']])

        # History filters, pagination, audit alias and tenant isolation.
        by_entry = store.list_history(
            TENANT_A, first['entry_id'])
        self.assertEqual([row['action'] for row in by_entry],
                         ['created', 'deleted'])
        self.assertEqual(
            [row['entry_id'] for row in store.list_history(
                TENANT_A, action='deleted')],
            [first['entry_id']])
        self.assertEqual(
            len(store.list_history(TENANT_A, action='created')), 5)
        combined_events = store.list_history(
            TENANT_A, first['entry_id'], action='deleted')
        self.assertEqual([row['action'] for row in combined_events],
                         ['deleted'])
        for offset in range(len(history_a) + 2):
            page = store.list_history(
                TENANT_A, limit=2, offset=offset)
            self.assertEqual(page, history_a[offset:offset + 2])
        self.assertEqual(store.list_history(
            TENANT_A, limit=500, offset=100000), [])
        self.assertEqual(store.list_audit(TENANT_A), history_a)
        self.assertEqual(
            store.list_audit(TENANT_A, action='deleted'),
            [row for row in history_a if row['action'] == 'deleted'])
        with self.assertRaises(
                calendar.BusinessCalendarValidationError) as caught:
            store.list_history(TENANT_A, action='updated')
        self.assertEqual(str(caught.exception),
                         'action must be one of: created, deleted')
        with self.assertRaises(
                calendar.BusinessCalendarValidationError) as caught:
            store.list_history(TENANT_A, entry_id='bad_id')
        self.assertEqual(str(caught.exception),
                         'Calendar entry id is invalid')
        for bad_limit in (0, 501, True, '2'):
            with self.assertRaises(
                    calendar.BusinessCalendarValidationError) as caught:
                store.list_history(TENANT_A, limit=bad_limit)
            self.assertEqual(str(caught.exception),
                             'limit must be an integer from 1 to 500')
        for bad_offset in (-1, 100001, True, '0'):
            with self.assertRaises(
                    calendar.BusinessCalendarValidationError) as caught:
                store.list_history(TENANT_A, offset=bad_offset)
            self.assertEqual(str(caught.exception),
                             'offset must be an integer from 0 to 100000')
        self.assertEqual(len(store.list_history(TENANT_B)), 1)
        self.assertEqual(len(store.list_entries(TENANT_B)), 1)

    def test_persistence_reopen_schema_raw_bytes_closed_and_triggers(self):
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            path = root / 'private-calendar' / 'pilot.sqlite3'
            clock = FakeClock(BASE)
            store = calendar.PilotBusinessCalendarRegistry(
                path, now=clock, id_generator=DeterministicIds())
            self.addCleanup(store.close)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
            first = store.create_entry(
                TENANT_A, **entry_payload(
                    region_label='Perth Metro', date='2026-12-25',
                    entry_type_label='public-holiday',
                    name_label='Synthetic Holiday A',
                    actor='token=' + SECRET_MARKER))
            self.assertEqual(first['created_by'], calendar.REDACTED)
            second = store.create_entry(
                TENANT_A, **entry_payload(
                    region_label='Perth Metro', date='2026-12-28',
                    entry_type_label='shutdown',
                    name_label='Synthetic Shutdown A',
                    actor='ops'))
            history_before = store.list_history(TENANT_A)
            self.assertEqual(len(history_before), 2)
            self.assertEqual(
                [row['actor'] for row in history_before],
                [calendar.REDACTED, 'ops'])
            self.assertNotIn(SECRET_MARKER,
                             json.dumps(history_before, sort_keys=True))

            # Rejected secret/commercial inputs leave no marker in DB bytes.
            with self.assertRaises(
                    calendar.BusinessCalendarSecretError) as caught:
                store.create_entry(
                    TENANT_A, **entry_payload(
                        date='2027-01-04',
                        name_label='token=' + SECRET_MARKER))
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            with self.assertRaises(
                    calendar.BusinessCalendarValidationError) as caught:
                store.create_entry(
                    TENANT_A, **entry_payload(
                        date='2027-01-04',
                        authority=SECRET_MARKER))
            self.assertEqual(str(caught.exception),
                             'Unsupported fields are not accepted')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            with self.assertRaises(
                    calendar.BusinessCalendarValidationError) as caught:
                store.delete_entry(
                    TENANT_A, second['entry_id'],
                    reason='token=' + SECRET_MARKER)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            self.assertEqual(store.list_history(TENANT_A), history_before)

            columns = set()
            for table in (calendar.ENTRIES_TABLE, calendar.EVENTS_TABLE):
                columns.update(
                    row[1] for row in store._db.execute(
                        f'PRAGMA table_info({table})'))
            for forbidden in (
                    'price', 'cost', 'currency', 'customer', 'fee',
                    'invoice', 'payment', 'email', 'phone', 'address',
                    'contact', 'secret', 'credential', 'password',
                    'token', 'cookie', 'authorization', 'api_key',
                    'authority', 'jurisdiction', 'feed', 'source_url',
                    'holiday_source', 'country', 'notes'):
                self.assertFalse(any(forbidden in column.lower()
                                     for column in columns), columns)
            self.assertEqual(columns, {
                'tenant_id', 'entry_id', 'region_label', 'region_key',
                'entry_date', 'entry_type_label', 'entry_type_key',
                'name_label', 'name_key', 'weekday', 'created_by',
                'created_at', 'event_id', 'action', 'actor', 'at', 'detail',
            })
            self.assertNotIn(SECRET_MARKER.encode('utf-8'),
                             path.read_bytes())

            store.close()
            store.close()
            reopened = calendar.PilotBusinessCalendarRegistry(
                path, now=lambda: BASE + 20 * SECOND)
            self.addCleanup(reopened.close)
            self.assertEqual(reopened.get_entry(
                TENANT_A, first['entry_id']), first)
            self.assertEqual(reopened.get_entry(
                TENANT_A, second['entry_id']), second)
            self.assertEqual(reopened.list_history(TENANT_A),
                             history_before)
            self.assertIs(reopened.is_business_day(
                TENANT_A, '2026-12-25', region_label='Perth Metro'), False)
            self.assertEqual(reopened.next_business_day(
                TENANT_A, region_label='Perth Metro',
                from_date='2026-12-25')['next_business_date'],
                '2026-12-29')
            between = reopened.business_days_between(
                TENANT_A, '2026-12-21', '2026-12-29',
                region_label='Perth Metro')
            self.assertEqual(between['registered_non_working_days'], 2)
            self.assertEqual(between['business_days'], 4)

            # Deletion persists and updates later business-day calculations.
            removed = reopened.delete_entry(
                TENANT_A, second['entry_id'], actor='ops',
                reason='Synthetic persisted cleanup')
            self.assertEqual(removed, second)
            self.assertIsNone(reopened.get_entry(
                TENANT_A, second['entry_id']))
            self.assertEqual(reopened.next_business_day(
                TENANT_A, region_label='Perth Metro',
                from_date='2026-12-25')['next_business_date'],
                '2026-12-28')
            history_after = reopened.list_history(TENANT_A)
            self.assertEqual(len(history_after), 3)
            self.assertEqual(history_after[-1]['action'], 'deleted')
            self.assertEqual(history_after[-1]['at'],
                             iso(BASE + 20 * SECOND))
            self.assertEqual(history_after[-1]['detail']['reason'],
                             'Synthetic persisted cleanup')
            self.assertEqual(history_after[:2], history_before)

            # SQLite triggers persist: entries immutable, events append-only.
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'UPDATE pilot_business_calendar_entries'
                    ' SET name_label=? WHERE tenant_id=? AND entry_id=?',
                    ('Tampered', TENANT_A, first['entry_id']))
            reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'UPDATE pilot_business_calendar_events'
                    ' SET actor=? WHERE event_id=1', ('mallory',))
            reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'DELETE FROM pilot_business_calendar_events'
                    ' WHERE event_id=1')
            reopened._db.rollback()
            self.assertEqual(reopened.list_history(TENANT_A),
                             history_after)
            self.assertEqual(reopened.get_entry(
                TENANT_A, first['entry_id']), first)
            reopened.close()
            self.assertNotIn(SECRET_MARKER.encode('utf-8'),
                             path.read_bytes())

        # Closed stores refuse every operation with one fixed static error.
        closed = calendar.PilotBusinessCalendarRegistry(
            ':memory:', now=FakeClock(BASE), id_generator=DeterministicIds())
        entry = closed.create_entry(TENANT_A, **entry_payload())
        closed.close()
        closed.close()
        calls = (
            lambda: closed.create_entry(TENANT_A, **entry_payload()),
            lambda: closed.get_entry(TENANT_A, entry['entry_id']),
            lambda: closed.delete_entry(TENANT_A, entry['entry_id']),
            lambda: closed.list_entries(TENANT_A),
            lambda: closed.business_day_status(
                TENANT_A, '2026-12-25', region_label='Perth Metro'),
            lambda: closed.is_business_day(
                TENANT_A, '2026-12-25', region_label='Perth Metro'),
            lambda: closed.next_business_day(
                TENANT_A, region_label='Perth Metro'),
            lambda: closed.business_days_between(
                TENANT_A, '2026-12-21', '2026-12-29',
                region_label='Perth Metro'),
            lambda: closed.list_history(TENANT_A),
            lambda: closed.list_audit(TENANT_A),
        )
        for call in calls:
            with self.assertRaises(
                    calendar.BusinessCalendarStorageError) as caught:
                call()
            self.assertEqual(str(caught.exception),
                             'Business calendar storage is closed')

    def test_concurrent_limit_collision_retry_and_id_generator(self):
        # Threaded creates never exceed max_entries_per_tenant and serialize
        # limit/audit writes atomically.
        limited = calendar.PilotBusinessCalendarRegistry(
            ':memory:', now=FakeClock(BASE), max_entries_per_tenant=5)
        self.addCleanup(limited.close)

        def attempt_unique(index):
            try:
                return limited.create_entry(
                    TENANT_A, **entry_payload(
                        date=f'2026-12-{index + 1:02d}',
                        name_label=f'Synthetic Limited {index}'))
            except calendar.BusinessCalendarLimitError as exc:
                return exc

        with ThreadPoolExecutor(max_workers=12) as pool:
            results = list(pool.map(attempt_unique, range(12)))
        succeeded = [item for item in results if isinstance(item, dict)]
        limited_errors = [item for item in results
                          if isinstance(item,
                                        calendar.BusinessCalendarLimitError)]
        self.assertEqual(len(succeeded), 5)
        self.assertEqual(len(limited_errors), 7)
        self.assertTrue(all(
            str(item) == 'Business calendar entry limit reached for this tenant'
            for item in limited_errors))
        self.assertEqual(len(limited.list_entries(TENANT_A, limit=500)), 5)
        self.assertEqual(
            len(limited.list_history(
                TENANT_A, action='created', limit=500)), 5)
        other = limited.create_entry(TENANT_B, **entry_payload())
        self.assertEqual(other['tenant_id'], TENANT_B)
        self.assertEqual(len(limited.list_entries(TENANT_A, limit=500)), 5)

        # Concurrent normalized duplicates: exactly one winner, one event.
        raced = calendar.PilotBusinessCalendarRegistry(
            ':memory:', now=FakeClock(BASE), max_entries_per_tenant=50)
        self.addCleanup(raced.close)

        def attempt_duplicate(index):
            try:
                return raced.create_entry(
                    TENANT_A, **entry_payload(
                        region_label=('Perth Metro',
                                      '  PERTH   METRO  ')[index % 2],
                        entry_type_label=('public-holiday',
                                          'PUBLIC-HOLIDAY')[index % 2],
                        name_label=('Synthetic Holiday A',
                                    '  synthetic holiday a  ')[index % 2]))
            except calendar.BusinessCalendarConflictError as exc:
                return exc

        with ThreadPoolExecutor(max_workers=8) as pool:
            race_results = list(pool.map(attempt_duplicate, range(8)))
        winners = [item for item in race_results
                   if isinstance(item, dict)]
        conflicts = [item for item in race_results
                     if isinstance(item,
                                   calendar.BusinessCalendarConflictError)]
        self.assertEqual(len(winners), 1)
        self.assertEqual(len(conflicts), 7)
        self.assertTrue(all(
            str(item) == 'Calendar entry already exists'
            for item in conflicts))
        self.assertEqual(len(raced.list_entries(TENANT_A)), 1)
        self.assertEqual(len(raced.list_history(TENANT_A)), 1)
        self.assertEqual(raced.list_history(TENANT_A)[0]['action'],
                         'created')

        # Deterministic id-collision retry then exhaustion/rollback.
        colliding_values = iter([
            'cal_' + '0' * 23 + '1',
            'cal_' + '0' * 23 + '1',
            'cal_' + '0' * 23 + '2',
        ])

        def colliding_generator(prefix):
            self.assertEqual(prefix, 'cal_')
            return next(colliding_values)

        retry = calendar.PilotBusinessCalendarRegistry(
            ':memory:', now=FakeClock(BASE),
            id_generator=colliding_generator)
        self.addCleanup(retry.close)
        retry_first = retry.create_entry(
            TENANT_A, **entry_payload(name_label='Synthetic Retry One'))
        retry_second = retry.create_entry(
            TENANT_A, **entry_payload(name_label='Synthetic Retry Two'))
        self.assertEqual(retry_first['entry_id'], 'cal_' + '0' * 23 + '1')
        self.assertEqual(retry_second['entry_id'], 'cal_' + '0' * 23 + '2')
        self.assertEqual(len(retry.list_history(TENANT_A)), 2)

        constant_id = 'cal_' + 'a' * 24
        exhausted = calendar.PilotBusinessCalendarRegistry(
            ':memory:', now=FakeClock(BASE),
            id_generator=lambda prefix: constant_id)
        self.addCleanup(exhausted.close)
        exhausted.create_entry(
            TENANT_A, **entry_payload(name_label='Synthetic Exhausted One'))
        with self.assertRaises(
                calendar.BusinessCalendarStorageError) as caught:
            exhausted.create_entry(
                TENANT_A, **entry_payload(
                    name_label='Synthetic Exhausted Two'))
        self.assertEqual(str(caught.exception),
                         'Could not allocate calendar entry id')
        self.assertEqual(len(exhausted.list_entries(TENANT_A)), 1)
        self.assertEqual(len(exhausted.list_history(TENANT_A)), 1)

    def test_clock_formats_explicit_at_import_schema_and_caller_supplied_hygiene(
            self):
        plus8 = timezone(timedelta(hours=8))
        aware = calendar.PilotBusinessCalendarRegistry(
            ':memory:', now=lambda: BASE.astimezone(plus8))
        self.addCleanup(aware.close)
        aware_entry = aware.create_entry(TENANT_A, **entry_payload())
        self.assertEqual(aware_entry['created_at'], iso(BASE))
        self.assertEqual(aware.list_history(TENANT_A)[0]['at'], iso(BASE))
        epoch = calendar.PilotBusinessCalendarRegistry(
            ':memory:', now=lambda: BASE.timestamp())
        self.addCleanup(epoch.close)
        self.assertEqual(epoch.create_entry(
            TENANT_A, **entry_payload())['created_at'], iso(BASE))
        iso_clock = calendar.PilotBusinessCalendarRegistry(
            ':memory:', now=lambda: '2026-12-21T08:00:00+08:00')
        self.addCleanup(iso_clock.close)
        self.assertEqual(iso_clock.create_entry(
            TENANT_A, **entry_payload())['created_at'], iso(BASE))

        bad_clock_values = (
            math.nan, math.inf, -math.inf, True, False, '1000', None, [],
            datetime(2026, 12, 21),
        )
        for bad_clock_value in bad_clock_values:
            bad_store = calendar.PilotBusinessCalendarRegistry(
                ':memory:', now=FakeClock(bad_clock_value))
            self.addCleanup(bad_store.close)
            with self.assertRaises(
                    calendar.BusinessCalendarValidationError) as caught:
                bad_store.create_entry(TENANT_A, **entry_payload())
            self.assertEqual(str(caught.exception),
                             'Business calendar clock is invalid')
            self.assertEqual(bad_store.list_entries(TENANT_A), [])
            self.assertEqual(bad_store.list_history(TENANT_A), [])
            with self.assertRaises(
                    calendar.BusinessCalendarValidationError) as caught:
                bad_store.business_day_status(
                    TENANT_A, region_label='Perth Metro')
            self.assertEqual(str(caught.exception),
                             'Business calendar clock is invalid')
            with self.assertRaises(
                    calendar.BusinessCalendarValidationError) as caught:
                bad_store.next_business_day(
                    TENANT_A, region_label='Perth Metro')
            self.assertEqual(str(caught.exception),
                             'Business calendar clock is invalid')

        def raising_clock():
            raise RuntimeError('clock failed ' + SECRET_MARKER)

        raising = calendar.PilotBusinessCalendarRegistry(
            ':memory:', now=raising_clock)
        self.addCleanup(raising.close)
        with self.assertRaises(
                calendar.BusinessCalendarValidationError) as caught:
            raising.create_entry(TENANT_A, **entry_payload())
        self.assertEqual(str(caught.exception),
                         'Business calendar clock is invalid')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(raising.list_history(TENANT_A), [])

        # Explicit aware at overrides a bad clock; malformed/naive at fails
        # cleanly without mutation/history.
        override = calendar.PilotBusinessCalendarRegistry(
            ':memory:', now=FakeClock(BASE))
        self.addCleanup(override.close)
        override.create_entry(
            TENANT_A, **entry_payload(
                date='2026-12-28', name_label='Synthetic First Clock'))
        override._now = FakeClock('bad clock value')
        second_at = BASE + 5 * SECOND
        second = override.create_entry(
            TENANT_A, **entry_payload(
                date='2026-12-29', name_label='Synthetic Second Clock'),
            at=second_at.astimezone(plus8))
        self.assertEqual(second['created_at'], iso(second_at))
        history_before = override.list_history(TENANT_A)
        for bad_at in ('bad', datetime(2026, 12, 21), True, [], SECRET_MARKER,
                       '2026-12-21T00:00:00', 'x' * 100):
            with self.assertRaises(
                    calendar.BusinessCalendarValidationError) as caught:
                override.create_entry(
                    TENANT_A, **entry_payload(
                        date='2026-12-30',
                        name_label='Synthetic Bad Explicit At'),
                    at=bad_at)
            self.assertEqual(str(caught.exception),
                             'at must be a timezone-aware timestamp')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(override.list_history(TENANT_A), history_before)
        status = override.business_day_status(
            TENANT_A, region_label='Perth Metro',
            at=second_at.astimezone(plus8))
        self.assertEqual(status['date'], '2026-12-21')
        self.assertIs(status['is_business_day'], True)
        with self.assertRaises(
                calendar.BusinessCalendarValidationError) as caught:
            override.business_day_status(
                TENANT_A, region_label='Perth Metro',
                at='not-a-timestamp')
        self.assertEqual(str(caught.exception),
                         'at must be a timezone-aware timestamp')
        next_day = override.next_business_day(
            TENANT_A, region_label='Perth Metro',
            at=second_at.astimezone(plus8))
        self.assertEqual(next_day['from_date'], '2026-12-21')
        self.assertEqual(next_day['checked_at'], iso(second_at))
        self.assertEqual(next_day['next_business_date'], '2026-12-22')

        source = Path(calendar.__file__).read_text(encoding='utf-8')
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
            '__future__', 'datetime', 'json', 'math', 'pathlib', 're',
            'secrets', 'sqlite3', 'threading', 'time', 'unicodedata',
            'tenant_auth',
        }, imported)
        self.assertTrue(imported.isdisjoint({
            'urllib', 'requests', 'http', 'socket', 'smtplib', 'subprocess',
            'ftplib', 'ssl', 'asyncio', 'aiohttp', 'httpx', 'email',
            'os', 'shutil', 'pickle', 'marshal', 'ctypes',
        }), imported)
        for forbidden_call in (
                'urlopen', 'requests.', 'smtplib', 'subprocess', 'socket.',
                'os.system', 'os.popen', 'eval(', 'exec('):
            self.assertNotIn(forbidden_call, source)

        # Caller-supplied honesty: no authoritative holiday feed claim, fixed
        # label-only notice on every response and zero external calls.
        self.assertIn('NOT YET READY FOR PILOTS', calendar.__doc__)
        self.assertIn('Caller-supplied', calendar.CALLER_SUPPLIED_NOTICE)
        self.assertIn('not an authoritative holiday feed',
                      calendar.CALLER_SUPPLIED_NOTICE)
        self.assertIn("'caller_supplied_only': True", source)
        self.assertIn("'authoritative_holiday_feed': False", source)
        self.assertIn("'external_calls': 0", source)
        self.assertIn('caller-supplied', calendar.__doc__.lower())
        public_results = [
            aware_entry,
            status,
            next_day,
            override.business_days_between(
                TENANT_A, '2026-12-21', '2026-12-29',
                region_label='Perth Metro'),
        ]
        for payload in public_results:
            self.assertIs(payload['caller_supplied_only'], True)
            self.assertIs(payload['authoritative_holiday_feed'], False)
            self.assertEqual(payload['caller_supplied_notice'],
                             calendar.CALLER_SUPPLIED_NOTICE)
            self.assertEqual(payload['external_calls'], 0)
        self.assertNotIn(SECRET_MARKER, json.dumps(
            [aware_entry, status, next_day,
             override.list_history(TENANT_A)], sort_keys=True))


if __name__ == '__main__':
    unittest.main()
