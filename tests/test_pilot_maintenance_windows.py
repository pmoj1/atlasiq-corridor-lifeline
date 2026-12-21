"""A340 deterministic synthetic tests for maintenance-window policy backend.

Synthetic temp SQLite/in-memory fixtures and injected clocks only; no real
customer data, secrets, network, provider, deployment, signing, email or job
execution calls. Covers recurring/one-off UTC windows, weekday/minute/wrap
boundaries, is-in-maintenance/next-window evaluation, overlap detection,
audit-ready immutable change history, tenant isolation/bounds, private
persistence and static secret-free validation errors.
"""
import ast
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from corridor_lifeline import pilot_maintenance_windows as pmw

BASE = datetime(2026, 12, 21, 0, 0, 0, tzinfo=timezone.utc)  # Monday UTC
TENANT_A = 'ten_synthetic_alpha_a340'
TENANT_B = 'ten_synthetic_beta_a340'
SECRET_MARKER = 'SYNTHETIC-A340-SECRET-MARKER-9f3a'
SECRET_ASSIGNMENT = 'token=' + SECRET_MARKER
WINDOW_KEYS = {
    'window_id', 'tenant_id', 'kind', 'weekday', 'window_date',
    'start_minute', 'end_minute', 'label', 'enabled', 'created_at',
    'updated_at', 'created_by_role', 'created_by_id', 'updated_by_role',
    'updated_by_id',
}
HISTORY_KEYS = {
    'history_id', 'tenant_id', 'window_id', 'action', 'changed_at',
    'actor_role', 'actor_id', 'before', 'after',
}


class FakeClock:
    def __init__(self, values):
        self.values = list(values)
        self.calls = 0

    def __call__(self):
        value = self.values[min(self.calls, len(self.values) - 1)]
        self.calls += 1
        return value


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat(timespec='microseconds')


def make_registry(**kwargs):
    kwargs.setdefault('now', FakeClock([BASE]))
    return pmw.PilotMaintenanceWindowRegistry(':memory:', **kwargs)


def create_recurring(registry, *, tenant=TENANT_A, weekday=0,
                     start_minute=60, end_minute=120, label='Weekly backup',
                     **overrides):
    options = dict(
        actor_role='admin', actor_id='usr_admin', at=BASE,
    )
    options.update(overrides)
    return registry.create_window(
        tenant, kind='recurring', label=label, start_minute=start_minute,
        end_minute=end_minute, weekday=weekday, **options)


def create_one_off(registry, *, tenant=TENANT_A, window_date='2026-12-25',
                   start_minute=1380, end_minute=60,
                   label='Holiday maintenance', **overrides):
    options = dict(actor_role='admin', actor_id='usr_admin', at=BASE)
    options.update(overrides)
    return registry.create_window(
        tenant, kind='one_off', label=label, start_minute=start_minute,
        end_minute=end_minute, window_date=window_date, **options)


class EvaluationTests(unittest.TestCase):
    def test_recurring_window_lookup_boundaries_clock_and_next_week(self):
        clock = FakeClock([BASE])
        registry = make_registry(now=clock)
        self.addCleanup(registry.close)
        window = create_recurring(registry)
        self.assertEqual(set(window), WINDOW_KEYS)
        self.assertEqual(window['tenant_id'], TENANT_A)
        self.assertEqual(window['kind'], 'recurring')
        self.assertEqual(window['weekday'], 0)
        self.assertIsNone(window['window_date'])
        self.assertEqual(window['start_minute'], 60)
        self.assertEqual(window['end_minute'], 120)
        self.assertEqual(window['label'], 'Weekly backup')
        self.assertTrue(window['enabled'])
        self.assertEqual(window['created_at'], iso(BASE))
        self.assertEqual(window['created_by_role'], 'admin')
        self.assertEqual(window['created_by_id'], 'usr_admin')
        self.assertEqual(registry.get_window(TENANT_A, window['window_id']),
                         window)
        self.assertEqual(registry.list_windows(TENANT_A), [window])
        # Half-open UTC interval [01:00, 02:00) on Monday.
        for at, expected in (
                (BASE + timedelta(minutes=59), False),
                (BASE + timedelta(minutes=60), True),
                (BASE + timedelta(minutes=90), True),
                (BASE + timedelta(minutes=120), False),
                (BASE + timedelta(days=7, minutes=90), True),
                (BASE + timedelta(days=6, minutes=90), False)):
            with self.subTest(at=at):
                self.assertEqual(registry.is_in_maintenance(TENANT_A, at=at),
                                 expected)
        plus8 = timezone(timedelta(hours=8))
        equivalent = (BASE + timedelta(minutes=90)).astimezone(plus8)
        self.assertTrue(registry.is_in_maintenance(TENANT_A, at=equivalent))
        self.assertEqual(registry.active_window(
            TENANT_A, at=BASE + timedelta(minutes=90))['window_id'],
            window['window_id'])
        self.assertEqual(registry.active_windows(
            TENANT_A, at=BASE + timedelta(minutes=120)), [])
        next_from_sunday = registry.next_window(
            TENANT_A, at=BASE + timedelta(days=6, minutes=1000))
        self.assertEqual(next_from_sunday, {
            'window_id': window['window_id'], 'tenant_id': TENANT_A,
            'kind': 'recurring', 'weekday': 0, 'window_date': None,
            'label': 'Weekly backup', 'enabled': True,
            'start': iso(BASE + timedelta(days=7, hours=1)),
            'end': iso(BASE + timedelta(days=7, hours=2)),
            'starts_in_seconds': 30000,
        })
        # At exact start, next_window reports current occurrence start now;
        # at end it advances to next week.
        at_start = registry.next_window(
            TENANT_A, at=BASE + timedelta(minutes=60))
        self.assertEqual(at_start['start'], iso(BASE + timedelta(minutes=60)))
        self.assertEqual(at_start['starts_in_seconds'], 0)
        at_end = registry.next_window(
            TENANT_A, at=BASE + timedelta(minutes=120))
        self.assertEqual(at_end['start'], iso(BASE + timedelta(days=7, minutes=60)))
        # Disabled windows do not evaluate; no enabled windows -> None.
        registry.set_enabled(
            TENANT_A, window['window_id'], False, actor_role='admin',
            actor_id='usr_admin', at=BASE + timedelta(hours=1))
        self.assertFalse(registry.is_in_maintenance(
            TENANT_A, at=BASE + timedelta(minutes=90)))
        self.assertEqual(registry.active_windows(
            TENANT_A, at=BASE + timedelta(minutes=90)), [])
        self.assertIsNone(registry.next_window(TENANT_A, at=BASE))
        self.assertIsNone(registry.next_window('ten_empty', at=BASE))

    def test_one_off_and_overnight_wrap_recurring_evaluation(self):
        registry = make_registry()
        self.addCleanup(registry.close)
        # 2026-12-25 is Friday; 23:00-01:00 UTC wraps to Saturday 01:00.
        one = create_one_off(registry)
        self.assertEqual(one['kind'], 'one_off')
        self.assertEqual(one['window_date'], '2026-12-25')
        self.assertEqual(one['weekday'], 4)
        start = datetime(2026, 12, 25, 23, 0, tzinfo=timezone.utc)
        end = datetime(2026, 12, 26, 1, 0, tzinfo=timezone.utc)
        for at, expected in (
                (start - timedelta(seconds=1), False),
                (start, True),
                (end - timedelta(seconds=1), True),
                (end, False),
                (end + timedelta(days=1), False)):
            self.assertEqual(registry.is_in_maintenance(TENANT_A, at=at),
                             expected)
        nxt = registry.next_window(
            TENANT_A, at=datetime(2026, 12, 25, 22, 0, tzinfo=timezone.utc))
        self.assertEqual(nxt['start'], iso(start))
        self.assertEqual(nxt['end'], iso(end))
        self.assertEqual(nxt['starts_in_seconds'], 3600)
        self.assertIsNone(registry.next_window(
            TENANT_A, at=datetime(2026, 12, 25, 23, 30, tzinfo=timezone.utc)))
        self.assertIsNone(registry.next_window(
            TENANT_A, at=datetime(2026, 12, 26, 0, 30, tzinfo=timezone.utc)))
        # Recurring Sunday 23:00-01:00 UTC is active into Monday 01:00 UTC.
        overnight = create_recurring(
            registry, weekday=6, start_minute=1380, end_minute=60,
            label='Sunday overnight', window_id='mw-overnight')
        sunday_start = BASE + timedelta(days=6, hours=23)  # Sunday 23:00
        monday_end = sunday_start + timedelta(hours=2)
        self.assertFalse(registry.is_in_maintenance(
            TENANT_A, at=sunday_start - timedelta(microseconds=1)))
        self.assertTrue(registry.is_in_maintenance(TENANT_A, at=sunday_start))
        self.assertTrue(registry.is_in_maintenance(
            TENANT_A, at=monday_end - timedelta(microseconds=1)))
        self.assertFalse(registry.is_in_maintenance(TENANT_A, at=monday_end))
        self.assertTrue(registry.is_in_maintenance(
            TENANT_A, at=BASE + timedelta(days=7, hours=0, minutes=30)))
        self.assertEqual(registry.next_window(
            TENANT_A, at=monday_end)['window_id'], overnight['window_id'])
        self.assertEqual(registry.next_window(
            TENANT_A, at=monday_end)['start'], iso(sunday_start + timedelta(days=7)))
        # Full-day one-off 00:00-24:00 and end-minute=1440 handling.
        full_day = create_one_off(
            registry, window_date='2026-12-24', start_minute=0,
            end_minute=1440, label='Full day', window_id='mw-fullday')
        day = datetime(2026, 12, 24, 0, 0, tzinfo=timezone.utc)
        self.assertTrue(registry.is_in_maintenance(TENANT_A, at=day))
        self.assertTrue(registry.is_in_maintenance(
            TENANT_A, at=day + timedelta(hours=23, minutes=59, seconds=59)))
        self.assertFalse(registry.is_in_maintenance(
            TENANT_A, at=day + timedelta(days=1)))
        self.assertEqual(registry.next_window(
            TENANT_A, at=day - timedelta(minutes=1))['window_id'],
            full_day['window_id'])

    def test_injected_clock_sequences_explicit_at_bypass_and_errors(self):
        plus8 = timezone(timedelta(hours=8))
        clock = FakeClock([
            BASE,
            (BASE + timedelta(seconds=1)).timestamp(),
            (BASE + timedelta(seconds=2)).astimezone(plus8).isoformat(),
        ])
        registry = make_registry(now=clock)
        self.addCleanup(registry.close)
        window = registry.create_window(
            TENANT_A, kind='recurring', label='Clock test',
            start_minute=60, end_minute=120, weekday=0,
            actor_role='admin', actor_id='usr_admin')
        self.assertEqual(window['created_at'], iso(BASE))
        self.assertEqual(window['updated_at'], iso(BASE))
        updated = registry.update_window(
            TENANT_A, window['window_id'], label='Clock updated',
            actor_role='admin', actor_id='usr_admin')
        self.assertEqual(updated['updated_at'],
                         iso(BASE + timedelta(seconds=1)))
        # Explicit at bypasses clock and clock raises if evaluated.
        explicit = registry.update_window(
            TENANT_A, window['window_id'], label='Explicit at',
            actor_role='admin', actor_id='usr_admin',
            at=BASE + timedelta(seconds=30))
        self.assertEqual(explicit['updated_at'], iso(BASE + timedelta(seconds=30)))
        self.assertEqual(clock.calls, 2)

        class BadClock:
            def __init__(self, error=None, value=None):
                self.error = error
                self.value = value

            def __call__(self):
                if self.error is not None:
                    raise self.error
                return self.value

        for bad_now in (42, 'clock', []):
            with self.assertRaises(pmw.MaintenanceWindowValidationError):
                pmw.PilotMaintenanceWindowRegistry(':memory:', now=bad_now)
        for bad_clock in (
                BadClock(error=RuntimeError(SECRET_MARKER)),
                BadClock(value=datetime(2026, 12, 21, 0, 0)),
                BadClock(value=float('nan')),
                BadClock(value=SECRET_MARKER)):
            bad = pmw.PilotMaintenanceWindowRegistry(':memory:', now=bad_clock)
            try:
                with self.assertRaises(pmw.MaintenanceWindowError) as caught:
                    bad.create_window(
                        TENANT_A, kind='recurring', label='Bad clock',
                        start_minute=0, end_minute=60, weekday=0,
                        actor_role='admin', actor_id='usr_admin')
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
            finally:
                bad.close()


class OverlapDetectionTests(unittest.TestCase):
    def test_pure_windows_overlap_recurring_one_off_touch_wrap_tenants(self):
        def rec(weekday, start, end, **extra):
            value = {'kind': 'recurring', 'weekday': weekday,
                     'start_minute': start, 'end_minute': end}
            value.update(extra)
            return value

        def one(day, start, end, **extra):
            value = {'kind': 'one_off', 'window_date': day,
                     'start_minute': start, 'end_minute': end}
            value.update(extra)
            return value

        self.assertTrue(pmw.windows_overlap(rec(0, 60, 120), rec(0, 90, 150)))
        self.assertFalse(pmw.windows_overlap(rec(0, 60, 120), rec(0, 120, 180)))
        self.assertFalse(pmw.windows_overlap(rec(0, 60, 120), rec(1, 60, 120)))
        self.assertTrue(pmw.windows_overlap(rec(0, 0, 1440), rec(0, 60, 120)))
        self.assertFalse(pmw.windows_overlap(rec(0, 0, 1440), rec(3, 60, 120)))
        # Friday 23:00-01:00 crosses into Saturday and overlaps Saturday 00:30.
        self.assertTrue(pmw.windows_overlap(rec(4, 1380, 60), rec(5, 30, 120)))
        self.assertFalse(pmw.windows_overlap(rec(4, 1380, 60), rec(5, 60, 120)))
        # One-off vs one-off including midnight wrap and touching.
        self.assertTrue(pmw.windows_overlap(
            one('2026-12-25', 1380, 60), one('2026-12-26', 30, 120)))
        self.assertFalse(pmw.windows_overlap(
            one('2026-12-25', 1380, 60), one('2026-12-26', 60, 120)))
        self.assertFalse(pmw.windows_overlap(
            one('2026-12-25', 60, 120), one('2026-12-26', 60, 120)))
        # One-off vs recurring overlaps across preceding/following weekday.
        self.assertTrue(pmw.windows_overlap(
            one('2026-12-21', 30, 120), rec(0, 60, 120)))
        self.assertTrue(pmw.windows_overlap(
            one('2026-12-20', 1380, 120), rec(0, 30, 90)))
        self.assertTrue(pmw.windows_overlap(
            one('2026-12-27', 1380, 120), rec(6, 1380, 60)))
        self.assertFalse(pmw.windows_overlap(
            one('2026-12-21', 120, 180), rec(0, 60, 120)))
        # Different tenant-tagged windows are never treated as overlapping.
        self.assertFalse(pmw.windows_overlap(
            rec(0, 60, 120, tenant_id=TENANT_A),
            rec(0, 60, 120, tenant_id=TENANT_B)))
        self.assertTrue(pmw.windows_overlap(
            rec(0, 60, 120, tenant_id=TENANT_A),
            rec(0, 90, 150, tenant_id=TENANT_A)))

    def test_store_overlap_rejection_detection_update_and_isolation(self):
        clock = FakeClock([BASE])
        registry = make_registry(now=clock)
        self.addCleanup(registry.close)
        first = create_recurring(
            registry, window_id='mw-first',
            actor_role='admin', actor_id='usr_admin')
        with self.assertRaises(pmw.MaintenanceWindowOverlapError):
            create_recurring(
                registry, start_minute=90, end_minute=150, label='Overlapping',
                window_id='mw-overlap', actor_role='admin',
                actor_id='usr_admin', at=BASE + timedelta(minutes=1))
        self.assertIsNone(registry.get_window(TENANT_A, 'mw-overlap'))
        self.assertEqual(len(registry.list_history(TENANT_A)), 1)
        # Touching endpoint does not overlap; disabled window may overlap.
        touching = create_recurring(
            registry, start_minute=120, end_minute=180,
            label='Touching', window_id='mw-touch',
            actor_role='admin', actor_id='usr_admin',
            at=BASE + timedelta(minutes=2))
        disabled = create_recurring(
            registry, start_minute=90, end_minute=150, label='Disabled overlap',
            window_id='mw-disabled', enabled=False,
            actor_role='admin', actor_id='usr_admin',
            at=BASE + timedelta(minutes=3))
        self.assertFalse(disabled['enabled'])
        with self.assertRaises(pmw.MaintenanceWindowOverlapError):
            registry.set_enabled(
                TENANT_A, 'mw-disabled', True, actor_role='admin',
                actor_id='usr_admin', at=BASE + timedelta(minutes=4))
        self.assertFalse(registry.get_window(TENANT_A, 'mw-disabled')['enabled'])
        # allow_overlap permits recording and detect_overlaps finds the pair.
        allowed = create_recurring(
            registry, start_minute=90, end_minute=150, label='Allowed overlap',
            window_id='mw-allowed', allow_overlap=True,
            actor_role='admin', actor_id='usr_admin',
            at=BASE + timedelta(minutes=5))
        self.assertTrue(allowed['enabled'])
        overlaps = registry.detect_overlaps(TENANT_A)
        ids = [(item['window_a']['window_id'], item['window_b']['window_id'])
               for item in overlaps]
        self.assertIn(('mw-allowed', 'mw-first'), ids)
        self.assertNotIn(('mw-first', 'mw-touch'), ids)
        self.assertFalse(any('mw-disabled' in pair for pair in ids))
        all_ids = [(item['window_a']['window_id'], item['window_b']['window_id'])
                   for item in registry.detect_overlaps(
                       TENANT_A, include_disabled=True)]
        self.assertTrue(set(ids) < set(all_ids))
        self.assertTrue(any('mw-disabled' in pair for pair in all_ids))
        # Updating another window to overlap is rejected; updating itself by
        # moving but not overlapping itself succeeds.
        with self.assertRaises(pmw.MaintenanceWindowOverlapError):
            registry.update_window(
                TENANT_A, 'mw-touch', start_minute=100, end_minute=130,
                actor_role='admin', actor_id='usr_admin',
                at=BASE + timedelta(minutes=6))
        self.assertEqual(registry.get_window(TENANT_A, 'mw-touch')
                         ['start_minute'], 120)
        moved = registry.update_window(
            TENANT_A, 'mw-first', start_minute=0, end_minute=60,
            label='Moved label', actor_role='admin', actor_id='usr_admin',
            at=BASE + timedelta(minutes=7))
        self.assertEqual(moved['start_minute'], 0)
        self.assertEqual(moved['end_minute'], 60)
        self.assertEqual(moved['label'], 'Moved label')
        # Same schedule under another tenant is independent (no overlap/conflict).
        other = create_recurring(
            registry, tenant=TENANT_B, window_id='mw-first',
            label='Other tenant', actor_role='admin',
            actor_id='usr_admin_b', at=BASE)
        self.assertEqual(other['tenant_id'], TENANT_B)
        self.assertEqual(registry.detect_overlaps(TENANT_B), [])
        self.assertTrue(registry.is_in_maintenance(
            TENANT_B, at=BASE + timedelta(minutes=90)))
        self.assertEqual(
            [item['window_id'] for item in registry.list_windows(TENANT_A)],
            ['mw-first', 'mw-allowed', 'mw-disabled', 'mw-touch'])


class LifecycleAuditAndBoundsTests(unittest.TestCase):
    def test_change_history_snapshots_immutability_delete_and_reuse(self):
        clock = FakeClock([
            BASE, BASE + timedelta(minutes=1), BASE + timedelta(minutes=2),
            BASE + timedelta(minutes=3), BASE + timedelta(minutes=4),
            BASE + timedelta(minutes=5), BASE + timedelta(minutes=6),
        ])
        registry = make_registry(now=clock)
        self.addCleanup(registry.close)
        created = create_recurring(
            registry, window_id='mw-life', actor_role='admin',
            actor_id='usr_admin')
        self.assertEqual(created['created_at'], iso(BASE))
        updated = registry.update_window(
            TENANT_A, 'mw-life', label='Updated label', start_minute=30,
            end_minute=90, actor_role='member', actor_id='usr_member',
            at=BASE + timedelta(minutes=1))
        self.assertEqual(updated['label'], 'Updated label')
        self.assertEqual(updated['start_minute'], 30)
        self.assertEqual(updated['end_minute'], 90)
        self.assertEqual(updated['updated_at'], iso(BASE + timedelta(minutes=1)))
        self.assertEqual(updated['updated_by_role'], 'member')
        self.assertEqual(updated['updated_by_id'], 'usr_member')
        # No-op update returns unchanged window and writes no extra history.
        same = registry.update_window(
            TENANT_A, 'mw-life', label='Updated label',
            actor_role='admin', actor_id='usr_admin',
            at=BASE + timedelta(minutes=2))
        self.assertEqual(same, updated)
        self.assertEqual(len(registry.list_history(TENANT_A)), 2)
        disabled = registry.set_enabled(
            TENANT_A, 'mw-life', False, actor_role='admin',
            actor_id='usr_admin', at=BASE + timedelta(minutes=3))
        self.assertFalse(disabled['enabled'])
        enabled = registry.set_enabled(
            TENANT_A, 'mw-life', True, actor_role='admin',
            actor_id='usr_admin', at=BASE + timedelta(minutes=4))
        self.assertTrue(enabled['enabled'])
        deleted = registry.delete_window(
            TENANT_A, 'mw-life', actor_role='admin', actor_id='usr_admin',
            at=BASE + timedelta(minutes=5))
        self.assertTrue(deleted['deleted'])
        self.assertEqual(deleted['window']['window_id'], 'mw-life')
        self.assertEqual(deleted['history']['action'], 'deleted')
        self.assertIsNone(registry.get_window(TENANT_A, 'mw-life'))
        self.assertEqual(registry.list_windows(TENANT_A), [])
        history = registry.list_history(TENANT_A)
        self.assertEqual(len(history), 5)
        self.assertEqual([item['action'] for item in history],
                         ['created', 'updated', 'updated', 'updated',
                          'deleted'])
        self.assertEqual([item['changed_at'] for item in history],
                         [iso(BASE + timedelta(minutes=minute))
                          for minute in (0, 1, 3, 4, 5)])
        self.assertEqual([item['actor_role'] for item in history],
                         ['admin', 'member', 'admin', 'admin', 'admin'])
        for item in history:
            self.assertEqual(set(item), HISTORY_KEYS)
            self.assertEqual(item['tenant_id'], TENANT_A)
            self.assertEqual(item['window_id'], 'mw-life')
        self.assertIsNone(history[0]['before'])
        self.assertEqual(history[0]['after'], created)
        self.assertEqual(history[1]['before'], created)
        self.assertEqual(history[1]['after'], updated)
        self.assertFalse(history[2]['after']['enabled'])
        self.assertTrue(history[3]['after']['enabled'])
        self.assertEqual(history[4]['before'], enabled)
        self.assertIsNone(history[4]['after'])
        # get_history and window filter/pagination are tenant scoped.
        self.assertEqual(registry.get_history(TENANT_A, history[0]['history_id']),
                         history[0])
        self.assertEqual(registry.list_change_history(
            TENANT_A, window_id='mw-life', limit=2, offset=1),
            history[1:3])
        self.assertIsNone(registry.get_history(TENANT_B, history[0]['history_id']))
        self.assertEqual(registry.list_history(TENANT_B), [])
        # Deleted window ids are not reusable in this tenant even though the
        # active row is gone; history retains the immutable audit record.
        with self.assertRaises(pmw.MaintenanceWindowConflict):
            create_recurring(registry, window_id='mw-life',
                             actor_role='admin', actor_id='usr_admin')
        self.assertEqual(len(registry.list_history(TENANT_A)), 5)
        # History table append-only triggers abort UPDATE/DELETE.
        with registry._lock:
            for statement, params in (
                    ('UPDATE pilot_maintenance_window_history SET actor_id=?'
                     ' WHERE tenant_id=? AND history_id=?',
                     ('tamper', TENANT_A, history[0]['history_id'])),
                    ('DELETE FROM pilot_maintenance_window_history'
                     ' WHERE tenant_id=? AND history_id=?',
                     (TENANT_A, history[0]['history_id']))):
                with self.assertRaises(sqlite3.DatabaseError):
                    registry._db.execute(statement, params)
                registry._db.rollback()
        origin_history = registry.list_history(TENANT_A)
        self.assertEqual(origin_history, history)
        self.assertEqual(origin_history[0]['actor_id'], 'usr_admin')

    def test_bounds_quota_history_cap_and_tenant_isolation_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'maintenance_windows.sqlite3'
            registry = pmw.PilotMaintenanceWindowRegistry(
                path, now=FakeClock([BASE]), max_windows_per_tenant=2,
                max_history_per_tenant=2)
            try:
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                first = create_recurring(
                    registry, window_id='mw-1', actor_role='admin',
                    actor_id='usr_admin')
                second = create_recurring(
                    registry, start_minute=180, end_minute=240, window_id='mw-2',
                    actor_role='admin', actor_id='usr_admin')
                with self.assertRaises(pmw.MaintenanceWindowQuotaExceeded):
                    create_recurring(
                        registry, start_minute=300, end_minute=360,
                        window_id='mw-3', actor_role='admin',
                        actor_id='usr_admin')
                self.assertEqual(len(registry.list_windows(TENANT_A)), 2)
                self.assertEqual(len(registry.list_history(TENANT_A)), 2)
                # History cap (2) blocks a third mutation atomically.
                with self.assertRaises(pmw.MaintenanceWindowQuotaExceeded):
                    registry.update_window(
                        TENANT_A, 'mw-1', label='Blocked',
                        actor_role='admin', actor_id='usr_admin')
                self.assertEqual(registry.get_window(TENANT_A, 'mw-1'), first)
                with self.assertRaises(pmw.MaintenanceWindowQuotaExceeded):
                    registry.delete_window(
                        TENANT_A, 'mw-1', actor_role='admin',
                        actor_id='usr_admin')
                self.assertEqual(registry.get_window(TENANT_A, 'mw-1'), first)
                # Separate tenant has independent caps/windows/history.
                other = create_recurring(
                    registry, tenant=TENANT_B, window_id='mw-1',
                    actor_role='admin', actor_id='usr_admin_b')
                self.assertEqual(other['tenant_id'], TENANT_B)
                self.assertEqual(len(registry.list_windows(TENANT_B)), 1)
                self.assertEqual(len(registry.list_history(TENANT_B)), 1)
                self.assertIsNone(registry.get_window(TENANT_B, 'mw-2'))
                self.assertIsNone(registry.get_window(TENANT_A, 'missing'))
                with self.assertRaises(pmw.MaintenanceWindowNotFound):
                    registry.update_window(
                        TENANT_B, 'mw-2', label='Foreign',
                        actor_role='admin', actor_id='usr_admin_b')
                with self.assertRaises(pmw.MaintenanceWindowNotFound):
                    registry.delete_window(
                        TENANT_B, 'mw-2', actor_role='admin',
                        actor_id='usr_admin_b')
                self.assertIsNotNone(registry.get_window(TENANT_A, 'mw-2'))
                self.assertEqual(registry.get_window(TENANT_A, 'mw-2'), second)
            finally:
                registry.close()
            reopened = pmw.PilotMaintenanceWindowRegistry(path)
            try:
                self.assertEqual(len(reopened.list_windows(TENANT_A)), 2)
                self.assertEqual(len(reopened.list_history(TENANT_A)), 2)
                self.assertEqual(reopened.get_window(TENANT_A, 'mw-1'),
                                 first)
            finally:
                reopened.close()

    def test_validation_static_errors_secret_non_echo_and_no_writes(self):
        registry = make_registry()
        self.addCleanup(registry.close)
        for caps in ({'max_windows_per_tenant': 0},
                     {'max_windows_per_tenant': True},
                     {'max_history_per_tenant': 0},
                     {'max_history_per_tenant': -1},
                     {'max_history_per_tenant': 1.5}):
            with self.assertRaises(pmw.MaintenanceWindowValidationError):
                pmw.PilotMaintenanceWindowRegistry(':memory:', **caps)
        valid_create = dict(
            kind='recurring', label='Valid', start_minute=60, end_minute=120,
            weekday=0, actor_role='admin', actor_id='usr_admin', at=BASE)
        for tenant in (None, '', ' ten', 'ten ', 'te n', 'te\x00n',
                       't' * 201, 7, True, ['ten']):
            with self.assertRaises(pmw.MaintenanceWindowValidationError):
                registry.create_window(tenant, **valid_create)
            with self.assertRaises(pmw.MaintenanceWindowValidationError):
                registry.list_windows(tenant)
            with self.assertRaises(pmw.MaintenanceWindowValidationError):
                registry.is_in_maintenance(tenant, at=BASE)
        bad_create_cases = [
            dict(valid_create, kind='daily'),
            dict(valid_create, label=None),
            dict(valid_create, label=''),
            dict(valid_create, label=' label'),
            dict(valid_create, label='l' * 121),
            dict(valid_create, label='bad\x00label'),
            dict(valid_create, start_minute=-1),
            dict(valid_create, start_minute=1440),
            dict(valid_create, start_minute=True),
            dict(valid_create, end_minute=-1),
            dict(valid_create, end_minute=1441),
            dict(valid_create, end_minute=1.5),
            dict(valid_create, end_minute=60),
            dict(valid_create, weekday=None),
            dict(valid_create, weekday=7),
            dict(valid_create, weekday=-1),
            dict(valid_create, weekday=True),
            dict(valid_create, window_date='2026-12-21'),
            dict(valid_create, kind='one_off', weekday=0),
            dict(valid_create, kind='one_off', weekday=0,
                 window_date='2026-13-01'),
            dict(valid_create, kind='one_off', weekday=1,
                 window_date='2026-12-25'),
            dict(valid_create, kind='one_off', weekday=0,
                 window_date='2026-12-25'),
            dict(valid_create, enabled='yes'),
            dict(valid_create, allow_overlap=1),
            dict(valid_create, window_id='bad id'),
            dict(valid_create, window_id='w' * 129),
            dict(valid_create, actor_role='owner'),
            dict(valid_create, actor_id=' usr'),
            dict(valid_create, actor_id='u' * 201),
            dict(valid_create, actor_id='u\x00s'),
            dict(valid_create, actor_id=SECRET_ASSIGNMENT),
            dict(valid_create, at='not-a-time'),
            dict(valid_create, at=datetime(2026, 12, 21, 0, 0)),
            dict(valid_create, at=True),
            dict(valid_create, at=float('nan')),
        ]
        for call_kwargs in bad_create_cases:
            with self.subTest(case=str(sorted(call_kwargs.items()))[:90]):
                with self.assertRaises(pmw.MaintenanceWindowError):
                    registry.create_window(TENANT_A, **call_kwargs)
        # Secret-like invalid labels/tenant/ids never appear in error text.
        for call in (
                lambda: registry.create_window(
                    ' ' + SECRET_MARKER + ' ', **valid_create),
                lambda: registry.create_window(
                    TENANT_A, **dict(valid_create, label=SECRET_ASSIGNMENT)),
                lambda: registry.create_window(
                    TENANT_A, **dict(valid_create, label=SECRET_MARKER,
                                     start_minute=9999)),
                lambda: registry.create_window(
                    TENANT_A, **dict(valid_create,
                                     window_id='bad id ' + SECRET_MARKER)),
                lambda: registry.get_window(TENANT_A, 'bad id ' + SECRET_MARKER),
                lambda: registry.get_history(TENANT_A, 'bad id ' + SECRET_MARKER)):
            with self.assertRaises(pmw.MaintenanceWindowError) as caught:
                call()
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(registry.list_windows(TENANT_A), [])
        self.assertEqual(registry.list_history(TENANT_A), [])
        # Valid window then creation/query/update validation and aliases.
        window = create_recurring(
            registry, window_id='mw-valid', actor_role='admin',
            actor_id='usr_admin')
        self.assertEqual(window['window_id'], 'mw-valid')
        for bad_query in ({'limit': 0}, {'limit': 501}, {'limit': True},
                          {'offset': -1}, {'offset': 100001},
                          {'enabled': 'yes'}, {'kind': 'daily'}):
            with self.assertRaises(pmw.MaintenanceWindowValidationError):
                registry.list_windows(TENANT_A, **bad_query)
        for bad_history_query in ({'limit': 0}, {'limit': 501},
                                  {'offset': -1}, {'window_id': 'bad id'}):
            with self.assertRaises(pmw.MaintenanceWindowValidationError):
                registry.list_history(TENANT_A, **bad_history_query)
        with self.assertRaises(pmw.MaintenanceWindowValidationError):
            registry.update_window(
                TENANT_A, 'mw-valid', weekday=None, window_date=None,
                actor_role='admin', actor_id='usr_admin')
        with self.assertRaises(pmw.MaintenanceWindowValidationError):
            registry.update_window(
                TENANT_A, 'mw-valid', label='bad\x00', actor_role='admin',
                actor_id='usr_admin')
        with self.assertRaises(pmw.MaintenanceWindowValidationError):
            registry.update_window(
                TENANT_A, 'mw-valid', enabled='no', actor_role='admin',
                actor_id='usr_admin')
        with self.assertRaises(pmw.MaintenanceWindowValidationError):
            registry.update_window(
                TENANT_A, 'mw-valid', actor_role='owner',
                actor_id='usr_admin')
        with self.assertRaises(pmw.MaintenanceWindowValidationError):
            registry.update_window(
                TENANT_A, 'mw-valid', actor_role='admin',
                actor_id=SECRET_ASSIGNMENT)
        self.assertEqual(registry.get_window(TENANT_A, 'mw-valid'), window)
        self.assertEqual(len(registry.list_history(TENANT_A)), 1)

    def test_persistence_context_manager_aliases_and_stdlib_only_imports(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'maintenance_windows.sqlite3'
            with pmw.PilotMaintenanceWindowRegistry(
                    path, now=FakeClock([BASE.timestamp()])) as registry:
                self.assertIsInstance(registry, pmw.PilotMaintenanceWindowStore)
                self.assertIsInstance(registry, pmw.MaintenanceWindowRegistry)
                create_recurring(
                    registry, window_id='mw-persist',
                    actor_role='admin', actor_id='usr_admin')
                self.assertEqual(registry.get_window(
                    TENANT_A, 'mw-persist')['created_at'], iso(BASE))
            with self.assertRaises(pmw.MaintenanceWindowError):
                registry.get_window(TENANT_A, 'mw-persist')
            reopened = pmw.PilotMaintenanceWindowRegistry(
                path, now=FakeClock([BASE + timedelta(hours=4)]))
            try:
                self.assertEqual(
                    reopened.get_window(TENANT_A, 'mw-persist')['label'],
                    'Weekly backup')
                self.assertEqual(len(reopened.list_history(TENANT_A)), 1)
                self.assertFalse(reopened.is_in_maintenance(
                    TENANT_A, at=BASE + timedelta(hours=4)))
            finally:
                reopened.close()
        # Module imports only stdlib + tenant_auth private-SQLite helper;
        # it does not import maintenance-job execution or network/email libs.
        path = Path(pmw.__file__)
        tree = ast.parse(path.read_text(encoding='utf-8'))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split('.')[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split('.')[0])
        allowed = {
            '__future__', 'collections', 'datetime', 'json', 'math', 'pathlib',
            're', 'secrets', 'sqlite3', 'threading', 'time', 'tenant_auth',
        }
        self.assertLessEqual(imported, allowed, imported - allowed)
        self.assertNotIn('pilot_maintenance_jobs', imported)
        self.assertEqual(pmw.MAINTENANCE_WINDOW_FORMAT,
                         'atlasiq-pilot-maintenance-window-policy')
        self.assertEqual(pmw.MAINTENANCE_WINDOW_VERSION, 1)
        self.assertEqual(pmw.WINDOW_KINDS, ('recurring', 'one_off'))
        self.assertEqual(pmw.WEEKDAYS, (0, 1, 2, 3, 4, 5, 6))
        self.assertEqual(pmw.HISTORY_ACTIONS, ('created', 'updated', 'deleted'))
        self.assertIs(pmw.PilotMaintenanceWindowStore,
                      pmw.PilotMaintenanceWindowRegistry)
        self.assertIs(pmw.MaintenanceWindowRegistry,
                      pmw.PilotMaintenanceWindowRegistry)
        self.assertIs(pmw.PilotMaintenanceWindowRegistry.list_change_history,
                      pmw.PilotMaintenanceWindowRegistry.list_history)
        for name in ('PilotMaintenanceWindowRegistry',
                     'PilotMaintenanceWindowStore', 'MaintenanceWindowRegistry',
                     'windows_overlap', 'MaintenanceWindowError',
                     'MaintenanceWindowValidationError',
                     'MaintenanceWindowNotFound', 'MaintenanceWindowConflict',
                     'MaintenanceWindowOverlapError',
                     'MaintenanceWindowQuotaExceeded', 'WINDOW_KINDS',
                     'WEEKDAYS', 'HISTORY_ACTIONS'):
            self.assertIn(name, pmw.__all__)


if __name__ == '__main__':
    unittest.main()
