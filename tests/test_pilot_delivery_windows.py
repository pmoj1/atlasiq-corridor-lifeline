"""A352 focused synthetic tests: pilot tenant/site delivery-window scheduling.

Disposable SQLite, injected clocks, deterministic ids, synthetic sites/actors
and no actual delivery, sending, network, email, deployment or external calls.
Covers recurring weekday allowlists, canonical local start/end times (including
overnight), IANA timezone validation, blackout dates, next-window computation
with injected clock and blackout/DST handling, weekly overlap rejection,
per-site timezone consistency, strict tenant/site isolation, append-only
audit-ready history, secret-free errors and deterministic synthetic behavior
for ``corridor_lifeline/pilot_delivery_windows.py``.
"""
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import socket
import sqlite3
import stat
import tempfile
import unittest
from unittest.mock import patch

from corridor_lifeline import pilot_delivery_windows as pdw

UTC = timezone.utc
TENANT_A = 'ten_a352'
TENANT_B = 'ten_b352'
SITE = 'site-delivery-a'
ACTOR = 'synthetic-a352-operator@example.invalid'
ACTOR_B = 'synthetic-a352-planner@example.invalid'
SECRET_MARKER = 'SYNTHETIC-A352-SECRET-MARKER-5e7b'
SECRET_TEXT = f'password={SECRET_MARKER}'
WEEKDAYS = (0, 1, 2, 3, 4)
START = '09:00'
END = '17:00'
TIMEZONE = 'Australia/Perth'


class PilotDeliveryWindowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'delivery-windows.sqlite3'
        self.counter = [0]

        def next_id(prefix):
            self.counter[0] += 1
            return prefix + format(self.counter[0], '024x')

        self.clock = [datetime(2026, 8, 1, 9, 0, tzinfo=UTC)]
        self.store = pdw.PilotDeliveryWindowStore(
            self.path, now=lambda: self.clock[0],
            id_generator=next_id)
        self.addCleanup(self.store.close)

    def create(self, tenant=TENANT_A, *, site=SITE, weekdays=WEEKDAYS,
               start_time=START, end_time=END, tz=TIMEZONE,
               blackout_dates=(), label=None, actor=ACTOR, at=None):
        return self.store.create_window(
            tenant, site_id=site, weekdays=weekdays, start_time=start_time,
            end_time=end_time, timezone=tz, blackout_dates=blackout_dates,
            label=label, actor=actor, at=at)

    def test_create_canonical_fields_and_input_validation(self):
        created = self.create(
            weekdays={4, 0, 2}, start_time='8:00', end_time='17:30',
            blackout_dates=['2026-12-25', '2026-01-01'],
            label='  Synthetic Receiving Window  ',
            actor='  synthetic-a352-operator@example.invalid  ')
        self.assertEqual(created['window_id'], 'dwin_' + '0' * 23 + '1')
        self.assertEqual(created['tenant_id'], TENANT_A)
        self.assertEqual(created['site_id'], SITE)
        self.assertEqual(created['weekdays'], [0, 2, 4])
        self.assertEqual(created['start_time'], '08:00')
        self.assertEqual(created['end_time'], '17:30')
        self.assertEqual(created['timezone'], TIMEZONE)
        self.assertEqual(created['blackout_dates'],
                         ['2026-01-01', '2026-12-25'])
        self.assertEqual(created['label'], 'Synthetic Receiving Window')
        self.assertEqual(created['duration_minutes'], 570)
        self.assertFalse(created['overnight'])
        self.assertEqual(created['revision'], 1)
        self.assertEqual(created['created_by'], ACTOR)
        self.assertEqual(created['created_at'], '2026-08-01T09:00:00+00:00')
        self.assertEqual(created['updated_by'], ACTOR)
        self.assertEqual(created['updated_at'], '2026-08-01T09:00:00+00:00')
        self.assertEqual(created['external_calls'], 0)
        self.assertEqual(self.store.get_window(TENANT_A, created['window_id']),
                         created)
        self.assertEqual(self.store.list_windows(TENANT_A), [created])
        history = self.store.list_history(TENANT_A)
        self.assertEqual(len(history), 1)
        event = history[0]
        self.assertEqual(event['event_id'], 1)
        self.assertEqual(event['tenant_id'], TENANT_A)
        self.assertEqual(event['window_id'], created['window_id'])
        self.assertEqual(event['site_id'], SITE)
        self.assertEqual(event['action'], 'created')
        self.assertEqual(event['actor'], ACTOR)
        self.assertEqual(event['at'], '2026-08-01T09:00:00+00:00')
        self.assertEqual(event['detail'], {'after': created})
        self.assertEqual(self.store.list_audit(TENANT_A), history)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)

        overnight = self.create(
            site='site-overnight-create', weekdays=(4,),
            start_time='22:00', end_time='06:00', blackout_dates=[],
            label='   ')
        self.assertEqual(overnight['duration_minutes'], 480)
        self.assertTrue(overnight['overnight'])
        self.assertIsNone(overnight['label'])
        self.assertEqual(overnight['blackout_dates'], [])

        baseline_sites = self.store.list_windows(TENANT_A)
        baseline_history = self.store.list_history(TENANT_A)
        bad_weekdays = [
            [], [7], [-1], [True], ['Mon'], '0', [0, 0], None,
            {0: True}, [1.0], (x for x in ()),
        ]
        for weekdays in bad_weekdays:
            with self.subTest(weekdays=weekdays):
                with self.assertRaises(pdw.DeliveryWindowValidationError):
                    self.create(weekdays=weekdays)
        bad_time_pairs = [
            ('24:00', '08:00'), ('09:60', '10:00'), ('9', '10:00'),
            ('09:00:00', '10:00'), ('', '10:00'), ('09:00\n', '10:00'),
            (None, '10:00'), (900, '10:00'), ('09:00', '9:00'),
            ('09:00', '09:00'), (' 09:00 ', '09:00'),
            (SECRET_TEXT, '10:00'),
        ]
        for start, end in bad_time_pairs:
            with self.subTest(start=start, end=end):
                with self.assertRaises(pdw.DeliveryWindowValidationError) as caught:
                    self.create(start_time=start, end_time=end)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for tz in ('Mars/Olympus', 'UTC+8', '', '   ', 'A' * 65,
                   'Australia/Perth\n', None, 123, SECRET_TEXT):
            with self.subTest(timezone=tz):
                with self.assertRaises(pdw.DeliveryWindowValidationError) as caught:
                    self.create(tz=tz)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        bad_blackouts = [
            None, '2026-01-01', ['2026-02-30'], ['2026-1-1'], [20260101],
            ['2026-01-01', '2026-01-01'], ['2026-01-01', 'bad'],
            [f'2026-{i:04d}' for i in range(1)],
        ]
        for value in bad_blackouts:
            with self.subTest(blackout=value):
                with self.assertRaises(pdw.DeliveryWindowValidationError):
                    self.create(blackout_dates=value)
        too_many = [(date(2024, 1, 1) + timedelta(days=i)).isoformat()
                    for i in range(pdw.MAX_BLACKOUT_DATES + 1)]
        with self.assertRaises(pdw.DeliveryWindowValidationError):
            self.create(blackout_dates=too_many)
        for bad_label in (123, True, 'x' * 121, 'bad\nlabel', SECRET_TEXT):
            with self.subTest(label=bad_label):
                with self.assertRaises(pdw.DeliveryWindowValidationError) as caught:
                    self.create(label=bad_label)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        bad_actors = ('', '   ', 123, 'a' * 255, 'bad\nactor', SECRET_TEXT)
        for actor in bad_actors:
            with self.subTest(actor=actor):
                with self.assertRaises(pdw.DeliveryWindowValidationError) as caught:
                    self.create(actor=actor)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_tenant in (None, '', ' ten', 'ten ', 'ten a', 'ten\x00',
                           't' * 201, 123):
            with self.assertRaises(pdw.DeliveryWindowValidationError):
                self.create(tenant=bad_tenant)
        for bad_site in (None, '', '   ', 's' * 129, '=SITE', '+SITE',
                         '-SITE', '@SITE', "'SITE", 'site\nname', 123,
                         SECRET_TEXT):
            with self.subTest(site=bad_site):
                with self.assertRaises(pdw.DeliveryWindowValidationError) as caught:
                    self.create(site=bad_site)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(self.store.list_windows(TENANT_A), baseline_sites)
        self.assertEqual(self.store.list_history(TENANT_A), baseline_history)

        # Constructor/clock/id-generator/storage/closed-store validation.
        for kwargs in ({'now': 'not-callable'},
                       {'id_generator': 'not-callable'}):
            with self.assertRaises(pdw.DeliveryWindowValidationError):
                pdw.PilotDeliveryWindowStore(':memory:', **kwargs)
        bad_clock_store = pdw.PilotDeliveryWindowStore(
            ':memory:', now=lambda: (_ for _ in ()).throw(
                RuntimeError(SECRET_TEXT)))
        self.addCleanup(bad_clock_store.close)
        with self.assertRaises(pdw.DeliveryWindowValidationError) as caught:
            bad_clock_store.create_window(
                TENANT_A, site_id=SITE, weekdays=WEEKDAYS, start_time=START,
                end_time=END, timezone=TIMEZONE, actor=ACTOR)
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_at in (None, True, 'not-a-date', datetime(2026, 8, 1),
                       float('nan'), SECRET_TEXT):
            if bad_at is None:
                continue
            with self.assertRaises(pdw.DeliveryWindowValidationError) as caught:
                self.create(site='site-bad-at', at=bad_at)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for generator in (lambda prefix: 123,
                          lambda prefix: (_ for _ in ()).throw(
                              RuntimeError(SECRET_TEXT))):
            store = pdw.PilotDeliveryWindowStore(
                ':memory:', id_generator=generator)
            self.addCleanup(store.close)
            with self.assertRaises(pdw.DeliveryWindowValidationError) as caught:
                store.create_window(
                    TENANT_A, site_id=SITE, weekdays=WEEKDAYS,
                    start_time=START, end_time=END, timezone=TIMEZONE,
                    actor=ACTOR)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        bad_path = Path(self.tmp.name) / 'directory-not-a-db'
        bad_path.mkdir()
        with self.assertRaises(pdw.DeliveryWindowStorageError) as caught:
            pdw.PilotDeliveryWindowStore(bad_path).close()
        self.assertEqual(str(caught.exception),
                         'Delivery window storage unavailable')
        self.assertNotIn(self.tmp.name, str(caught.exception))
        closed = pdw.PilotDeliveryWindowStore(':memory:')
        closed.close()
        with self.assertRaises(pdw.DeliveryWindowStorageError):
            closed.get_window(TENANT_A, created['window_id'])
        with self.assertRaises(pdw.DeliveryWindowStorageError):
            closed.list_windows(TENANT_A)
        with self.assertRaises(pdw.DeliveryWindowStorageError):
            closed.create_window(
                TENANT_A, site_id=SITE, weekdays=WEEKDAYS, start_time=START,
                end_time=END, timezone=TIMEZONE, actor=ACTOR)

    def test_overlap_rejection_timezone_consistency_and_pure_overlap(self):
        base = self.create(site='site-overlap', weekdays=(0, 1))
        before_windows = self.store.list_windows(TENANT_A)
        before_history = self.store.list_history(TENANT_A)
        overlap_cases = [
            ((0, 1), '16:00', '18:00'),
            ((0, 1), '10:00', '11:00'),
            ((0, 2), '08:00', '10:00'),
            ((0,), '09:00', '17:00'),
        ]
        for weekdays, start, end in overlap_cases:
            with self.subTest(weekdays=weekdays, start=start, end=end):
                with self.assertRaises(pdw.DeliveryWindowOverlapError) as caught:
                    self.create(site='site-overlap', weekdays=weekdays,
                                start_time=start, end_time=end)
                self.assertEqual(
                    str(caught.exception),
                    'Delivery window overlaps an existing window for this site')
        self.assertEqual(self.store.list_windows(TENANT_A), before_windows)
        self.assertEqual(self.store.list_history(TENANT_A), before_history)
        # Touching endpoints and disjoint weekdays are allowed.
        adjacent = self.create(
            site='site-overlap', weekdays=(0, 1), start_time='17:00',
            end_time='18:00')
        self.assertEqual(adjacent['revision'], 1)
        disjoint_weekdays = self.create(
            site='site-overlap', weekdays=(2, 3), start_time='09:00',
            end_time='17:00')
        self.assertEqual(disjoint_weekdays['weekdays'], [2, 3])
        before_week = self.create(
            site='site-overlap', weekdays=(0, 1), start_time='08:00',
            end_time='09:00')
        self.assertEqual(before_week['end_time'], '09:00')

        # Overnight windows overlap the next local day; touching endpoints do not.
        night = self.create(
            site='site-night', weekdays=(0,), start_time='22:00',
            end_time='06:00')
        self.assertTrue(night['overnight'])
        with self.assertRaises(pdw.DeliveryWindowOverlapError):
            self.create(
                site='site-night', weekdays=(1,), start_time='05:00',
                end_time='07:00')
        after_night = self.create(
            site='site-night', weekdays=(1,), start_time='06:00',
            end_time='07:00')
        self.assertEqual(after_night['start_time'], '06:00')
        sunday_wrap = self.create(
            site='site-night', weekdays=(6,), start_time='22:00',
            end_time='06:00')
        self.assertTrue(sunday_wrap['overnight'])
        with self.assertRaises(pdw.DeliveryWindowOverlapError):
            self.create(
                site='site-night', weekdays=(0,), start_time='05:00',
                end_time='07:00')
        sunday_before = self.create(
            site='site-night', weekdays=(0,), start_time='06:00',
            end_time='07:00')
        self.assertEqual(sunday_before['start_time'], '06:00')

        # Different site in same tenant can reuse identical schedule.
        other_site = self.create(site='site-overlap-other')
        self.assertEqual(other_site['weekdays'], [0, 1, 2, 3, 4])

        # Per-site timezone consistency.
        tz_first = self.create(
            site='site-tz', weekdays=(0,), start_time='09:00',
            end_time='10:00', tz='Australia/Perth')
        tz_before = self.store.list_windows(TENANT_A, site_id='site-tz')
        tz_history_before = self.store.list_history(
            TENANT_A, window_id=tz_first['window_id'])
        with self.assertRaises(pdw.DeliveryWindowConflictError) as caught:
            self.create(
                site='site-tz', weekdays=(1,), start_time='09:00',
                end_time='10:00', tz='UTC')
        self.assertEqual(
            str(caught.exception),
            'All delivery windows for a site must use the same timezone')
        self.assertEqual(self.store.list_windows(TENANT_A, site_id='site-tz'),
                         tz_before)
        self.assertEqual(self.store.list_history(
            TENANT_A, window_id=tz_first['window_id']), tz_history_before)
        tz_other_site = self.create(
            site='site-tz-other', weekdays=(0,), start_time='09:00',
            end_time='10:00', tz='UTC')
        self.assertEqual(tz_other_site['timezone'], 'UTC')
        # A second window may use the same timezone; changing one of two windows
        # to another timezone is rejected.
        tz_second = self.create(
            site='site-tz', weekdays=(1,), start_time='10:00',
            end_time='11:00', tz='Australia/Perth')
        tz_pair_before = self.store.list_windows(TENANT_A, site_id='site-tz')
        with self.assertRaises(pdw.DeliveryWindowConflictError):
            self.store.update_window(
                TENANT_A, tz_second['window_id'], actor=ACTOR, timezone='UTC')
        self.assertEqual(self.store.list_windows(TENANT_A, site_id='site-tz'),
                         tz_pair_before)
        # A sole window may change timezone.
        sole = self.create(
            site='site-tz-sole', weekdays=(0,), start_time='09:00',
            end_time='10:00', tz='Australia/Perth')
        changed = self.store.update_window(
            TENANT_A, sole['window_id'], actor=ACTOR, timezone='UTC',
            at='2026-08-01T10:00:00Z')
        self.assertEqual(changed['timezone'], 'UTC')
        self.assertEqual(changed['revision'], 2)

        # Update overlap checks exclude self but catch overlap with another row.
        upd_a = self.create(
            site='site-update', weekdays=(0,), start_time='09:00',
            end_time='12:00')
        upd_b = self.create(
            site='site-update', weekdays=(0,), start_time='13:00',
            end_time='15:00')
        snapshot_b = self.store.get_window(TENANT_A, upd_b['window_id'])
        events_before = self.store.list_history(TENANT_A)
        with self.assertRaises(pdw.DeliveryWindowOverlapError):
            self.store.update_window(
                TENANT_A, upd_b['window_id'], actor=ACTOR,
                start_time='11:00', end_time='14:00')
        self.assertEqual(self.store.get_window(TENANT_A, upd_b['window_id']),
                         snapshot_b)
        self.assertEqual(self.store.list_history(TENANT_A), events_before)
        boundary = self.store.update_window(
            TENANT_A, upd_b['window_id'], actor=ACTOR_B,
            start_time='12:00', end_time='14:00',
            at='2026-08-01T10:00:00Z')
        self.assertEqual(boundary['start_time'], '12:00')
        self.assertEqual(boundary['revision'], 2)
        with self.assertRaises(pdw.DeliveryWindowOverlapError):
            self.store.update_window(
                TENANT_A, upd_a['window_id'], actor=ACTOR, end_time='13:00')
        unchanged_a = self.store.get_window(TENANT_A, upd_a['window_id'])
        self.assertEqual(unchanged_a['end_time'], '12:00')
        self.assertEqual(unchanged_a['revision'], 1)
        with self.assertRaises(pdw.DeliveryWindowValidationError):
            self.store.update_window(TENANT_A, upd_a['window_id'], actor=ACTOR)
        with self.assertRaises(pdw.DeliveryWindowValidationError):
            self.store.update_window(
                TENANT_A, upd_a['window_id'], actor=ACTOR, weekdays=(0,),
                start_time='09:00', end_time='12:00', timezone=TIMEZONE,
                blackout_dates=(), label=None)

        # Pure overlap helper: touching false, overlap true, overnight/wrap,
        # different tenants/sites false, different same-site timezones rejected.
        a = {'tenant_id': TENANT_A, 'site_id': SITE, 'timezone': TIMEZONE,
             'weekdays': [0, 1], 'start_time': '09:00', 'end_time': '17:00'}
        self.assertTrue(pdw.delivery_windows_overlap(
            a, {**a, 'start_time': '16:00', 'end_time': '18:00'}))
        self.assertFalse(pdw.delivery_windows_overlap(
            a, {**a, 'start_time': '17:00', 'end_time': '18:00'}))
        self.assertFalse(pdw.delivery_windows_overlap(
            a, {**a, 'start_time': '08:00', 'end_time': '09:00'}))
        self.assertFalse(pdw.delivery_windows_overlap(
            a, {**a, 'weekdays': [2, 3]}))
        night_spec = {'tenant_id': TENANT_A, 'site_id': SITE,
                      'timezone': TIMEZONE, 'weekdays': [0],
                      'start_time': '22:00', 'end_time': '06:00'}
        self.assertTrue(pdw.delivery_windows_overlap(
            night_spec, {**night_spec, 'weekdays': [1],
                         'start_time': '05:00', 'end_time': '07:00'}))
        self.assertFalse(pdw.delivery_windows_overlap(
            night_spec, {**night_spec, 'weekdays': [1],
                         'start_time': '06:00', 'end_time': '07:00'}))
        sunday_spec = {**night_spec, 'weekdays': [6]}
        self.assertTrue(pdw.delivery_windows_overlap(
            sunday_spec, {**night_spec, 'weekdays': [0],
                          'start_time': '05:00', 'end_time': '07:00'}))
        self.assertFalse(pdw.delivery_windows_overlap(
            a, {**a, 'tenant_id': TENANT_B}))
        self.assertFalse(pdw.delivery_windows_overlap(
            a, {**a, 'site_id': 'site-other'}))
        with self.assertRaises(pdw.DeliveryWindowValidationError) as caught:
            pdw.delivery_windows_overlap(a, {**a, 'timezone': 'UTC'})
        self.assertEqual(
            str(caught.exception),
            'Delivery windows for the same site must use the same timezone')
        for bad in (None, [], 'window', {**a, 'weekdays': []},
                    {**a, 'start_time': '09:00', 'end_time': '09:00'},
                    {**a, 'weekdays': [9]}):
            with self.assertRaises(pdw.DeliveryWindowValidationError):
                pdw.delivery_windows_overlap(bad, a)

    def test_next_window_timezone_blackout_overnight_dst_and_clock(self):
        site = 'site-next'
        first = self.create(
            site=site, weekdays=(0, 2), start_time='09:00', end_time='11:00',
            blackout_dates=['2026-08-03'], label='Synthetic Monday/Wednesday')
        # Clock Sunday 2026-08-02 23:00 Australia/Perth (15:00 UTC). Monday
        # 2026-08-03 is blacked out, so next is Wednesday 2026-08-05 09:00 local.
        self.clock[0] = datetime(2026, 8, 2, 15, 0, tzinfo=UTC)
        occurrence = self.store.next_window(TENANT_A, site)
        self.assertEqual(occurrence, {
            'window_id': first['window_id'],
            'tenant_id': TENANT_A,
            'site_id': site,
            'timezone': 'Australia/Perth',
            'label': 'Synthetic Monday/Wednesday',
            'weekday': 2,
            'local_date': '2026-08-05',
            'local_start_time': '09:00',
            'local_end_date': '2026-08-05',
            'local_end_time': '11:00',
            'start_at': '2026-08-05T01:00:00+00:00',
            'end_at': '2026-08-05T03:00:00+00:00',
            'duration_minutes': 120,
            'overnight': False,
            'revision': 1,
            'external_calls': 0,
            'starts_in_seconds': 208800,
        })
        # Exact start boundary is start-inclusive and returns 0 seconds.
        at_start = '2026-08-05T01:00:00Z'
        current = self.store.next_window(TENANT_A, site, at=at_start)
        self.assertEqual(current['start_at'], '2026-08-05T01:00:00+00:00')
        self.assertEqual(current['starts_in_seconds'], 0)
        # Once start has passed, next occurrence is Monday 2026-08-10.
        after_start = self.store.next_window(
            TENANT_A, site, at='2026-08-05T01:00:01Z')
        self.assertEqual(after_start['local_date'], '2026-08-10')
        self.assertEqual(after_start['start_at'],
                         '2026-08-10T01:00:00+00:00')
        self.assertEqual(after_start['end_at'],
                         '2026-08-10T03:00:00+00:00')
        self.assertEqual(after_start['starts_in_seconds'], 431999)
        # At exact end instant the just-ended occurrence is not returned.
        at_end = '2026-08-05T03:00:00Z'
        next_after = self.store.next_window(TENANT_A, site, at=at_end)
        self.assertEqual(next_after['local_date'], '2026-08-10')
        self.assertEqual(next_after['starts_in_seconds'], 424800)
        # Blackout start date skips Monday 2026-08-03.
        blackout = self.store.next_window(
            TENANT_A, site, at='2026-08-03T00:00:00Z')
        self.assertEqual(blackout['local_date'], '2026-08-05')
        self.assertEqual(blackout['starts_in_seconds'], 176400)
        # Explicit datetime, date/clock string and epoch forms all resolve.
        self.assertEqual(
            self.store.next_window(
                TENANT_A, site,
                at=datetime(2026, 8, 5, 3, 0, tzinfo=UTC)),
            next_after)
        self.assertEqual(
            self.store.next_window(
                TENANT_A, site,
                at=datetime(2026, 8, 5, 3, 0, tzinfo=UTC).timestamp()),
            next_after)
        for bad_at in ('2026-08-05T03:00:00', datetime(2026, 8, 5, 3, 0),
                       'bad', float('nan'), True):
            with self.assertRaises(pdw.DeliveryWindowValidationError):
                self.store.next_window(TENANT_A, site, at=bad_at)
        self.assertIsNone(self.store.next_window(TENANT_A, 'site-no-windows'))
        self.assertIsNone(self.store.next_window(TENANT_B, site))
        with self.assertRaises(pdw.DeliveryWindowValidationError):
            self.store.next_window(TENANT_A, 'bad\nsite')

        # Overnight window: local end date blackout skips the Monday occurrence.
        overnight = self.create(
            site='site-next-night', weekdays=(0,), start_time='22:00',
            end_time='06:00', blackout_dates=['2026-08-11'])
        self.assertTrue(overnight['overnight'])
        night_occ = self.store.next_window(
            TENANT_A, 'site-next-night', at='2026-08-10T13:59:00Z')
        self.assertEqual(night_occ, {
            'window_id': overnight['window_id'],
            'tenant_id': TENANT_A,
            'site_id': 'site-next-night',
            'timezone': 'Australia/Perth',
            'label': None,
            'weekday': 0,
            'local_date': '2026-08-17',
            'local_start_time': '22:00',
            'local_end_date': '2026-08-18',
            'local_end_time': '06:00',
            'start_at': '2026-08-17T14:00:00+00:00',
            'end_at': '2026-08-17T22:00:00+00:00',
            'duration_minutes': 480,
            'overnight': True,
            'revision': 1,
            'external_calls': 0,
            'starts_in_seconds': 604860,
        })

        # DST spring-forward local window conversion through ZoneInfo.
        dst = self.create(
            site='site-next-dst', weekdays=(6,), start_time='01:30',
            end_time='03:30', tz='America/New_York')
        dst_occ = self.store.next_window(
            TENANT_A, 'site-next-dst', at='2026-03-08T00:00:00Z')
        self.assertEqual(dst_occ['window_id'], dst['window_id'])
        self.assertEqual(dst_occ['local_date'], '2026-03-08')
        self.assertEqual(dst_occ['start_at'], '2026-03-08T06:30:00+00:00')
        self.assertEqual(dst_occ['end_at'], '2026-03-08T07:30:00+00:00')
        self.assertEqual(dst_occ['duration_minutes'], 120)
        self.assertEqual(dst_occ['starts_in_seconds'], 23400)

        # Multiple non-overlapping windows: earliest upcoming start wins.
        multi_a = self.create(
            site='site-next-multi', weekdays=(0,), start_time='08:00',
            end_time='10:00')
        multi_b = self.create(
            site='site-next-multi', weekdays=(0,), start_time='12:00',
            end_time='14:00')
        at_monday_9 = self.store.next_window(
            TENANT_A, 'site-next-multi', at='2026-08-03T01:00:00Z')
        self.assertEqual(at_monday_9['window_id'], multi_b['window_id'])
        self.assertEqual(at_monday_9['start_at'],
                         '2026-08-03T04:00:00+00:00')
        before_monday = self.store.next_window(
            TENANT_A, 'site-next-multi', at='2026-08-02T23:00:00Z')
        self.assertEqual(before_monday['window_id'], multi_a['window_id'])
        self.assertEqual(before_monday['start_at'],
                         '2026-08-03T00:00:00+00:00')
        self.assertEqual(before_monday['starts_in_seconds'], 3600)

    def test_strict_tenant_site_isolation_same_ids_and_filters(self):
        isolated_path = Path(self.tmp.name) / 'tenant-isolation.sqlite3'
        ids = iter([
            'dwin_' + 'a' * 24,  # tenant A first
            'dwin_' + 'a' * 24,  # tenant B same id allowed independently
            'dwin_' + 'b' * 24,  # tenant A second
            'dwin_' + 'c' * 24,  # tenant B second
        ])
        store = pdw.PilotDeliveryWindowStore(
            isolated_path, now=lambda: datetime(2026, 8, 1, 9, 0, tzinfo=UTC),
            id_generator=lambda prefix: next(ids))
        self.addCleanup(store.close)
        a_first = store.create_window(
            TENANT_A, site_id=SITE, weekdays=(0,), start_time='09:00',
            end_time='10:00', timezone='Australia/Perth', actor=ACTOR,
            label='Synthetic A first')
        b_first = store.create_window(
            TENANT_B, site_id=SITE, weekdays=(0,), start_time='09:00',
            end_time='10:00', timezone='UTC', actor=ACTOR_B,
            label='Synthetic B first')
        a_second = store.create_window(
            TENANT_A, site_id=SITE, weekdays=(1,), start_time='10:00',
            end_time='11:00', timezone='Australia/Perth', actor=ACTOR,
            label='Synthetic A second')
        b_second = store.create_window(
            TENANT_B, site_id='site-b-only', weekdays=(2,), start_time='12:00',
            end_time='13:00', timezone='UTC', actor=ACTOR_B,
            label='Synthetic B only')
        self.assertEqual(a_first['window_id'], b_first['window_id'])
        self.assertEqual(a_first['timezone'], 'Australia/Perth')
        self.assertEqual(b_first['timezone'], 'UTC')
        self.assertEqual(
            [item['window_id'] for item in store.list_windows(TENANT_A)],
            [a_first['window_id'], a_second['window_id']])
        self.assertEqual(
            [item['window_id'] for item in store.list_windows(TENANT_B)],
            [b_second['window_id'], b_first['window_id']])
        self.assertEqual(len(store.list_windows(TENANT_A, site_id=SITE)), 2)
        self.assertEqual(store.list_windows(TENANT_A, site_id='site-b-only'), [])
        self.assertEqual(
            [item['window_id'] for item in store.list_windows(
                TENANT_A, weekday=0)], [a_first['window_id']])
        self.assertEqual(
            [item['window_id'] for item in store.list_windows(
                TENANT_A, weekday=1)], [a_second['window_id']])
        self.assertEqual(store.list_windows(TENANT_A, weekday=6), [])
        self.assertEqual(store.list_windows(TENANT_A, limit=1),
                         [a_first])
        self.assertEqual(store.list_windows(TENANT_A, limit=1, offset=1),
                         [a_second])
        self.assertEqual(store.list_windows(TENANT_A, limit=0), [a_first])
        self.assertEqual(store.list_windows(TENANT_A, offset=999), [])
        for bad_weekday in (-1, 7, True, '0', 1.0):
            with self.assertRaises(pdw.DeliveryWindowValidationError):
                store.list_windows(TENANT_A, weekday=bad_weekday)

        # Same tenant/site has independent timezone from other tenant, and
        # next-window calculations are isolated.
        occ_a = store.next_window(
            TENANT_A, SITE, at='2026-08-03T00:00:00Z')
        occ_b = store.next_window(
            TENANT_B, SITE, at='2026-08-03T00:00:00Z')
        self.assertEqual(occ_a['start_at'], '2026-08-03T01:00:00+00:00')
        self.assertEqual(occ_b['start_at'], '2026-08-03T09:00:00+00:00')
        self.assertEqual(store.next_window(
            TENANT_A, 'site-b-only', at='2026-08-03T00:00:00Z'), None)

        # Mutating tenant A's shared id never changes tenant B's same-id row.
        updated_a = store.update_window(
            TENANT_A, a_first['window_id'], actor=ACTOR_B,
            label='Synthetic A updated', at='2026-08-01T09:10:00Z')
        self.assertEqual(updated_a['revision'], 2)
        self.assertEqual(store.get_window(TENANT_B, b_first['window_id']),
                         b_first)
        deleted_b = store.delete_window(
            TENANT_B, b_second['window_id'], actor=ACTOR,
            at='2026-08-01T09:20:00Z')
        self.assertEqual(deleted_b['window_id'], b_second['window_id'])
        self.assertIsNone(store.get_window(TENANT_B, b_second['window_id']))
        self.assertEqual(store.get_window(TENANT_A, a_second['window_id']),
                         a_second)
        self.assertEqual(store.get_window(TENANT_A, b_second['window_id']), None)
        self.assertEqual(store.get_window(TENANT_B, a_second['window_id']), None)
        missing_id = 'dwin_' + 'f' * 24

        # Foreign and missing ids are generic identical not-found with no write.
        for tenant, target in ((TENANT_A, b_second['window_id']),
                               (TENANT_A, missing_id),
                               (TENANT_B, a_second['window_id'])):
            with self.subTest(tenant=tenant, target=target):
                before_a = store.list_windows(TENANT_A)
                before_b = store.list_windows(TENANT_B)
                history_a = store.list_history(TENANT_A)
                history_b = store.list_history(TENANT_B)
                with self.assertRaises(pdw.DeliveryWindowNotFoundError) as caught:
                    store.update_window(
                        tenant, target, actor=ACTOR, label='No apply')
                self.assertEqual(str(caught.exception),
                                 'Delivery window not found')
                self.assertEqual(caught.exception.status, 404)
                self.assertEqual(caught.exception.code,
                                 'delivery_window_not_found')
                with self.assertRaises(pdw.DeliveryWindowNotFoundError):
                    store.delete_window(tenant, target, actor=ACTOR)
                self.assertEqual(store.list_windows(TENANT_A), before_a)
                self.assertEqual(store.list_windows(TENANT_B), before_b)
                self.assertEqual(store.list_history(TENANT_A), history_a)
                self.assertEqual(store.list_history(TENANT_B), history_b)

        # History and get_history are tenant-isolated despite global event ids.
        events_a = store.list_history(TENANT_A)
        events_b = store.list_history(TENANT_B)
        self.assertEqual(len(events_a), 3)
        self.assertEqual(len(events_b), 3)
        self.assertIsNone(store.get_history(TENANT_A, events_b[-1]['event_id']))
        self.assertIsNone(store.get_history(TENANT_B, events_a[-1]['event_id']))
        shared_history_a = store.list_history(
            TENANT_A, window_id=b_first['window_id'])
        self.assertTrue(shared_history_a)
        self.assertTrue(all(
            event['tenant_id'] == TENANT_A for event in shared_history_a))
        self.assertEqual(store.list_history(
            TENANT_A, window_id=b_second['window_id']), [])
        self.assertEqual(store.list_history(
            TENANT_B, window_id=b_second['window_id'])[-1]['action'], 'deleted')
        self.assertEqual(store.list_history(TENANT_A, limit=1),
                         events_a[:1])
        self.assertEqual(store.list_history(TENANT_A, limit=1, offset=1),
                         events_a[1:2])
        self.assertEqual(store.list_history(TENANT_A, limit=0),
                         events_a[:1])
        self.assertEqual(store.list_history(TENANT_A, offset=999), [])
        self.assertEqual(store.list_audit(TENANT_A), events_a)
        self.assertEqual(store.get_history(TENANT_A, events_a[0]['event_id']),
                         events_a[0])
        for bad_event_id in (0, -1, True, '1', 1.0, None):
            with self.assertRaises(pdw.DeliveryWindowValidationError):
                store.get_history(TENANT_A, bad_event_id)
        for bad_window_id in ('bad', '', ' dwin_' + 'a' * 24,
                              'dwin_' + 'G' * 24, 123):
            with self.assertRaises(pdw.DeliveryWindowValidationError) as caught:
                store.get_window(TENANT_A, bad_window_id)
            self.assertNotIn('bad', str(caught.exception))

    def test_update_delete_history_persistence_triggers_and_recreate(self):
        created = self.create(
            site='site-history', weekdays=(0,), start_time='09:00',
            end_time='10:00', label='Initial synthetic window')
        updated = self.store.update_window(
            TENANT_A, created['window_id'], actor=ACTOR_B,
            weekdays=(0, 2, 4), start_time='08:30', end_time='11:00',
            timezone='UTC', blackout_dates=['2026-12-25'],
            label='Updated synthetic window', at='2026-08-01T10:00:00Z')
        self.assertEqual(updated['weekdays'], [0, 2, 4])
        self.assertEqual(updated['start_time'], '08:30')
        self.assertEqual(updated['end_time'], '11:00')
        self.assertEqual(updated['timezone'], 'UTC')
        self.assertEqual(updated['blackout_dates'], ['2026-12-25'])
        self.assertEqual(updated['label'], 'Updated synthetic window')
        self.assertEqual(updated['revision'], 2)
        self.assertEqual(updated['created_by'], ACTOR)
        self.assertEqual(updated['created_at'], '2026-08-01T09:00:00+00:00')
        self.assertEqual(updated['updated_by'], ACTOR_B)
        self.assertEqual(updated['updated_at'], '2026-08-01T10:00:00+00:00')
        self.assertEqual(updated['duration_minutes'], 150)
        self.assertFalse(updated['overnight'])
        history = self.store.list_history(TENANT_A)
        self.assertEqual([event['action'] for event in history],
                         ['created', 'updated'])
        self.assertEqual(history[0]['detail']['after'], created)
        update_event = history[1]
        self.assertEqual(update_event['actor'], ACTOR_B)
        self.assertEqual(update_event['at'], '2026-08-01T10:00:00+00:00')
        self.assertEqual(update_event['detail']['before'], created)
        self.assertEqual(update_event['detail']['after'], updated)
        self.assertEqual(update_event['detail']['revision'], 2)
        self.assertEqual(update_event['detail']['changes'], {
            'weekdays': {'from': [0], 'to': [0, 2, 4]},
            'start_time': {'from': '09:00', 'to': '08:30'},
            'end_time': {'from': '10:00', 'to': '11:00'},
            'timezone': {'from': TIMEZONE, 'to': 'UTC'},
            'blackout_dates': {'from': [], 'to': ['2026-12-25']},
            'label': {'from': 'Initial synthetic window',
                      'to': 'Updated synthetic window'},
        })
        # No-op update rejected without mutation/history.
        with self.assertRaises(pdw.DeliveryWindowValidationError) as caught:
            self.store.update_window(
                TENANT_A, created['window_id'], actor=ACTOR_B,
                weekdays=(0, 2, 4), start_time='08:30', end_time='11:00',
                timezone='UTC', blackout_dates=['2026-12-25'],
                label='Updated synthetic window')
        self.assertEqual(str(caught.exception),
                         'Delivery window update must change at least one field')
        self.assertEqual(self.store.get_window(TENANT_A, created['window_id']),
                         updated)
        self.assertEqual(self.store.list_history(TENANT_A), history)

        # Delete removes active row, retains before snapshot in history.
        deleted = self.store.delete_window(
            TENANT_A, created['window_id'], actor=ACTOR_B,
            at='2026-08-01T11:00:00Z')
        self.assertEqual(deleted, updated)
        self.assertIsNone(self.store.get_window(TENANT_A, created['window_id']))
        self.assertEqual(self.store.list_windows(TENANT_A), [])
        history = self.store.list_history(TENANT_A)
        self.assertEqual([event['action'] for event in history],
                         ['created', 'updated', 'deleted'])
        self.assertEqual(history[-1]['detail'], {
            'before': updated, 'deleted': True})
        self.assertEqual(history[-1]['actor'], ACTOR_B)
        self.assertEqual(history[-1]['at'], '2026-08-01T11:00:00+00:00')
        with self.assertRaises(pdw.DeliveryWindowNotFoundError):
            self.store.delete_window(
                TENANT_A, created['window_id'], actor=ACTOR_B)
        self.assertEqual(self.store.list_history(TENANT_A), history)

        # Recreating same site/schedule after delete is allowed with a new id.
        recreated = self.create(
            site='site-history', weekdays=(0, 2, 4),
            start_time='08:30', end_time='11:00', tz='UTC',
            blackout_dates=['2026-12-25'],
            label='Recreated synthetic window', at='2026-08-01T12:00:00Z')
        self.assertNotEqual(recreated['window_id'], created['window_id'])
        self.assertEqual(recreated['revision'], 1)
        self.assertEqual(self.store.list_windows(TENANT_A), [recreated])
        self.assertEqual(
            [event['action'] for event in self.store.list_history(
                TENANT_A, window_id=created['window_id'])],
            ['created', 'updated', 'deleted'])
        self.assertEqual(
            [event['action'] for event in self.store.list_history(
                TENANT_A, window_id=recreated['window_id'])],
            ['created'])
        events_before_reopen = self.store.list_history(TENANT_A)
        self.store.close()

        reopened = pdw.PilotDeliveryWindowStore(
            self.path, now=lambda: datetime(2026, 8, 1, 13, 0, tzinfo=UTC))
        self.addCleanup(reopened.close)
        self.assertEqual(
            reopened.get_window(TENANT_A, recreated['window_id']), recreated)
        self.assertEqual(reopened.list_windows(TENANT_A), [recreated])
        self.assertEqual(reopened.list_history(TENANT_A),
                         events_before_reopen)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)

        # SQLite triggers protect immutable fields/revision and append-only
        # history rows.
        with sqlite3.connect(self.path) as db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    f'UPDATE {pdw.WINDOWS_TABLE} SET tenant_id=? '
                    'WHERE tenant_id=? AND window_id=?',
                    ('tampered', TENANT_A, recreated['window_id']))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    f'UPDATE {pdw.WINDOWS_TABLE} SET window_id=? '
                    'WHERE tenant_id=? AND window_id=?',
                    ('dwin_' + 'e' * 24, TENANT_A, recreated['window_id']))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    f'UPDATE {pdw.WINDOWS_TABLE} SET created_by=? '
                    'WHERE tenant_id=? AND window_id=?',
                    ('tampered', TENANT_A, recreated['window_id']))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(
                    f'UPDATE {pdw.WINDOWS_TABLE} SET revision=? '
                    'WHERE tenant_id=? AND window_id=?',
                    (1, TENANT_A, recreated['window_id']))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(f'UPDATE {pdw.HISTORY_TABLE} SET actor=? '
                           'WHERE event_id=1', ('tampered',))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(f'DELETE FROM {pdw.HISTORY_TABLE}')
        self.assertEqual(
            reopened.get_window(TENANT_A, recreated['window_id']), recreated)
        self.assertEqual(reopened.list_history(TENANT_A),
                         events_before_reopen)

    def test_no_external_calls_determinism_memory_generator_collision_errors(self):
        marker = Path(self.tmp.name) / 'synthetic-delivery-target.txt'
        marker.write_text('SYNTHETIC-A352-NO-EXTERNAL-CALLS', encoding='utf-8')
        with patch.object(socket, 'socket',
                          side_effect=AssertionError('no network')), \
             patch('http.client.HTTPConnection',
                   side_effect=AssertionError('no network')), \
             patch('urllib.request.urlopen',
                   side_effect=AssertionError('no network')), \
             patch('smtplib.SMTP',
                   side_effect=AssertionError('no smtp')):
            created = self.create(
                site='site-secure', weekdays=(0,), start_time='09:00',
                end_time='10:00', actor=ACTOR, label='Synthetic secure')
            updated = self.store.update_window(
                TENANT_A, created['window_id'], actor=ACTOR_B,
                label='Synthetic secure updated',
                at='2026-08-01T09:30:00Z')
            occurrence = self.store.next_window(
                TENANT_A, 'site-secure', at='2026-08-02T00:00:00Z')
            deleted = self.store.delete_window(
                TENANT_A, created['window_id'], actor=ACTOR_B,
                at='2026-08-01T10:00:00Z')
            self.assertEqual(updated['revision'], 2)
            self.assertIsNotNone(occurrence)
            self.assertEqual(occurrence['external_calls'], 0)
            self.assertEqual(deleted['window_id'], created['window_id'])
            for record in (created, updated, occurrence, deleted):
                self.assertEqual(record['external_calls'], 0)
                blob = json.dumps(record, allow_nan=False)
                self.assertNotIn(SECRET_MARKER, blob)
                self.assertNotIn(self.tmp.name, blob)
        self.assertEqual(marker.read_text(encoding='utf-8'),
                         'SYNTHETIC-A352-NO-EXTERNAL-CALLS')

        # Identical deterministic inputs/date clocks produce identical outputs.
        def fixed_id(prefix):
            return prefix + '9' * 24

        with pdw.PilotDeliveryWindowStore(
                ':memory:', now=lambda: date(2026, 8, 1),
                id_generator=fixed_id) as one, \
             pdw.PilotDeliveryWindowStore(
                ':memory:', now=lambda: date(2026, 8, 1),
                id_generator=fixed_id) as two:
            a = one.create_window(
                TENANT_A, site_id='site-det', weekdays=(0,),
                start_time='09:00', end_time='10:00', timezone='UTC',
                actor=ACTOR)
            b = two.create_window(
                TENANT_A, site_id='site-det', weekdays=(0,),
                start_time='09:00', end_time='10:00', timezone='UTC',
                actor=ACTOR)
            self.assertEqual(a, b)
            self.assertEqual(a['window_id'], 'dwin_' + '9' * 24)
            self.assertEqual(a['created_at'], '2026-08-01T00:00:00+00:00')
            self.assertEqual(
                one.next_window(TENANT_A, 'site-det'),
                two.next_window(TENANT_A, 'site-det'))
            self.assertEqual(
                one.next_window(TENANT_A, 'site-det')['start_at'],
                '2026-08-03T09:00:00+00:00')
            a2 = one.update_window(
                TENANT_A, a['window_id'], actor=ACTOR_B, label='Det',
                at='2026-08-01T00:10:00Z')
            b2 = two.update_window(
                TENANT_A, b['window_id'], actor=ACTOR_B, label='Det',
                at='2026-08-01T00:10:00Z')
            self.assertEqual(a2, b2)
            self.assertEqual(one.list_history(TENANT_A),
                             two.list_history(TENANT_A))
        with self.assertRaises(pdw.DeliveryWindowStorageError):
            one.get_window(TENANT_A, a['window_id'])

        # Id generator collision exhausts retries with no second row/history.
        collision = pdw.PilotDeliveryWindowStore(
            ':memory:', now=lambda: datetime(2026, 8, 1, tzinfo=UTC),
            id_generator=lambda prefix: prefix + 'a' * 24)
        self.addCleanup(collision.close)
        collision.create_window(
            TENANT_A, site_id='site-collision-one', weekdays=(0,),
            start_time='09:00', end_time='10:00', timezone='UTC', actor=ACTOR)
        with self.assertRaises(pdw.DeliveryWindowStorageError) as caught:
            collision.create_window(
                TENANT_A, site_id='site-collision-two', weekdays=(1,),
                start_time='09:00', end_time='10:00', timezone='UTC',
                actor=ACTOR)
        self.assertEqual(str(caught.exception),
                         'Could not allocate delivery window id')
        self.assertEqual(len(collision.list_windows(TENANT_A)), 1)
        self.assertEqual(len(collision.list_history(TENANT_A)), 1)

        # Secret-free errors never echo markers/input values/storage paths.
        bad_calls = [
            lambda: self.create(
                site='site-error', label=SECRET_TEXT),
            lambda: self.create(
                site='site-error', actor=SECRET_TEXT),
            lambda: self.create(
                site=SECRET_TEXT),
            lambda: self.create(
                site='site-error', tz=SECRET_TEXT),
            lambda: self.store.update_window(
                TENANT_A, 'dwin_' + '9' * 24, actor=SECRET_TEXT,
                label='No'),
            lambda: self.store.update_window(
                TENANT_A, 'dwin_' + '9' * 24, actor=ACTOR,
                label=SECRET_TEXT),
            lambda: self.store.delete_window(
                TENANT_A, 'dwin_' + '9' * 24, actor=SECRET_TEXT),
            lambda: self.store.next_window(
                TENANT_A, 'site-error', at=SECRET_TEXT),
        ]
        for index, action in enumerate(bad_calls):
            with self.subTest(index=index):
                with self.assertRaises(pdw.DeliveryWindowValidationError) as caught:
                    action()
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
                self.assertNotIn(self.tmp.name, str(caught.exception))
        # Malformed schedule fields also never echo arbitrary secret-looking text.
        for kwargs in (
            {'start_time': SECRET_TEXT}, {'end_time': SECRET_TEXT},
            {'weekdays': SECRET_TEXT}, {'blackout_dates': SECRET_TEXT},
            {'label': 'password=' + SECRET_MARKER},
        ):
            with self.assertRaises(pdw.DeliveryWindowValidationError) as caught:
                self.create(site='site-error-2', **kwargs)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(pdw.WEEKDAYS, (0, 1, 2, 3, 4, 5, 6))
        self.assertEqual(pdw.HISTORY_ACTIONS,
                         ('created', 'updated', 'deleted'))


if __name__ == '__main__':
    unittest.main()
