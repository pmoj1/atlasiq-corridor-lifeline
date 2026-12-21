"""A338 focused deterministic tests: pilot notification-preference registry.

Synthetic SQLite + injected clock + synthetic user/tenant ids only; no actual
email, webhook, in-app delivery, network, provider or external calls. Covers
tenant-scoped user/channel toggles, severity floors, quiet-hours windows with
timezone labels, strict tenant isolation, revisions/persistence and secret-free
errors for ``corridor_lifeline/pilot_notification_prefs.py``.
"""
from datetime import date, datetime, timezone
import json
from pathlib import Path
import socket
import stat
import tempfile
import unittest
from unittest.mock import patch

from corridor_lifeline import pilot_notification_prefs as pnp

UTC = timezone.utc
TENANT_A = 'ten_a338'
TENANT_B = 'ten_b338'
USER_A = 'usr_a338_alice'
USER_B = 'usr_a338_bob'
ACTOR = 'synthetic-a338-operator@example.invalid'
ACTOR_2 = 'synthetic-a338-admin@example.invalid'
SECRET_MARKER = 'SYNTHETIC-A338-SECRET-MARKER-9f3a'
SECRET_TEXT = f'password={SECRET_MARKER}'


class NotificationPreferenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'notification-prefs.sqlite3'
        self.clock = [datetime(2026, 7, 1, 12, 0, tzinfo=UTC)]
        self.store = pnp.PilotNotificationPreferenceStore(
            self.path, now=lambda: self.clock[0])
        self.addCleanup(self.store.close)

    def set_prefs(self, tenant=TENANT_A, user=USER_A, *,
                  email=True, webhook=False, in_app=True,
                  severity='warning', quiet_start=None, quiet_end=None,
                  timezone_label='UTC', actor=ACTOR, now=None):
        return self.store.set_preferences(
            tenant, user, email_enabled=email, webhook_enabled=webhook,
            in_app_enabled=in_app, actor=actor, severity_floor=severity,
            quiet_hours_start=quiet_start, quiet_hours_end=quiet_end,
            quiet_hours_timezone=timezone_label, now=now)

    def test_set_get_list_update_revisions_and_persistence(self):
        created = self.set_prefs(
            quiet_start='22:00', quiet_end='7:00',
            timezone_label=' Australia/Perth ')
        self.assertEqual(created['tenant_id'], TENANT_A)
        self.assertEqual(created['user_id'], USER_A)
        self.assertEqual(created['channels'],
                         {'email': True, 'webhook': False, 'in_app': True})
        self.assertTrue(created['email_enabled'])
        self.assertFalse(created['webhook_enabled'])
        self.assertTrue(created['in_app_enabled'])
        self.assertEqual(created['severity_floor'], 'warning')
        self.assertEqual(created['quiet_hours'], {
            'start': '22:00', 'end': '07:00', 'timezone': 'Australia/Perth'})
        self.assertEqual(created['quiet_hours_start'], '22:00')
        self.assertEqual(created['quiet_hours_end'], '07:00')
        self.assertEqual(created['quiet_hours_timezone'], 'Australia/Perth')
        self.assertEqual(created['updated_by'], ACTOR)
        self.assertEqual(created['revision'], 1)
        self.assertEqual(created['created_at'], '2026-07-01T12:00:00+00:00')
        self.assertEqual(created['updated_at'], '2026-07-01T12:00:00+00:00')
        self.assertEqual(self.store.get_preferences(TENANT_A, USER_A), created)
        self.assertIsNone(self.store.get_preferences(TENANT_A, USER_B))
        self.assertIsNone(self.store.get_preferences(TENANT_B, USER_A))
        self.assertEqual(self.store.list_preferences(TENANT_A), [created])
        self.assertEqual(self.store.list_preferences(TENANT_B), [])
        self.assertEqual(
            self.set_prefs(user=USER_B, email=False, webhook=True,
                           in_app=False, severity='debug',
                           quiet_start='9:05', quiet_end='10:30',
                           timezone_label='UTC', actor=ACTOR_2,
                           now='2026-07-01T12:01:00Z')['quiet_hours'],
            {'start': '09:05', 'end': '10:30', 'timezone': 'UTC'})
        self.assertEqual(
            [item['user_id'] for item in self.store.list_preferences(TENANT_A)],
            [USER_A, USER_B])
        self.assertEqual(
            [item['user_id'] for item in
             self.store.list_preferences(TENANT_A, limit=1, offset=1)],
            [USER_B])

        updated = self.set_prefs(
            email=False, webhook=True, in_app=False, severity='info',
            quiet_start=None, quiet_end=None, timezone_label='UTC',
            actor=ACTOR_2, now='2026-07-01T13:00:00Z')
        self.assertEqual(updated['channels'],
                         {'email': False, 'webhook': True, 'in_app': False})
        self.assertEqual(updated['severity_floor'], 'info')
        self.assertEqual(updated['quiet_hours'],
                         {'start': None, 'end': None, 'timezone': 'UTC'})
        self.assertEqual(updated['updated_by'], ACTOR_2)
        self.assertEqual(updated['revision'], 2)
        self.assertEqual(updated['created_at'], '2026-07-01T12:00:00+00:00')
        self.assertEqual(updated['updated_at'], '2026-07-01T13:00:00+00:00')
        self.assertEqual(self.store.get_preferences(TENANT_A, USER_A), updated)

        self.store.close()
        self.store = pnp.PilotNotificationPreferenceStore(
            self.path, now=lambda: datetime(2026, 7, 1, 14, 0, tzinfo=UTC))
        self.addCleanup(self.store.close)
        self.assertEqual(self.store.get_preferences(TENANT_A, USER_A), updated)
        self.assertEqual(self.store.get_preferences(TENANT_A, USER_B)['revision'],
                         1)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)

        with pnp.PilotNotificationPreferenceStore(
                ':memory:', now=lambda: date(2026, 7, 1)) as memory:
            record = memory.set_preferences(
                TENANT_A, USER_A, email_enabled=True, webhook_enabled=False,
                in_app_enabled=False, actor=ACTOR)
            self.assertEqual(record['created_at'],
                             '2026-07-01T00:00:00+00:00')
            self.assertEqual(record['updated_at'],
                             '2026-07-01T00:00:00+00:00')
            self.assertEqual(memory.get_preferences(TENANT_A, USER_A), record)

    def test_evaluate_channel_toggles_severity_floor_and_defaults(self):
        absent = self.store.evaluate_notification(
            TENANT_A, USER_A, channel='email', severity='warning')
        self.assertFalse(absent['configured'])
        self.assertFalse(absent['channel_enabled'])
        self.assertEqual(absent['severity_floor'], 'info')
        self.assertTrue(absent['meets_severity_floor'])
        self.assertFalse(absent['quiet_hours_active'])
        self.assertIsNone(absent['deferred_until'])
        self.assertFalse(absent['eligible'])
        self.assertEqual(absent['reason'], 'channel_disabled')
        self.assertIsNone(absent['revision'])
        self.assertIsNone(absent['updated_by'])
        self.assertIsNone(absent['updated_at'])
        self.assertEqual(absent['evaluated_at'],
                         '2026-07-01T12:00:00+00:00')
        self.assertFalse(absent['sending_performed'])
        self.assertEqual(absent['external_calls'], 0)
        for channel in pnp.CHANNELS:
            result = self.store.evaluate_notification(
                TENANT_A, USER_A, channel=channel, severity='critical')
            self.assertEqual((result['eligible'], result['reason']),
                             (False, 'channel_disabled'))

        self.set_prefs(email=True, webhook=False, in_app=True,
                       severity='warning')
        allowed = self.store.evaluate_notification(
            TENANT_A, USER_A, channel='email', severity='warning',
            now='2026-07-01T12:05:00Z')
        self.assertTrue(allowed['configured'])
        self.assertTrue(allowed['channel_enabled'])
        self.assertTrue(allowed['meets_severity_floor'])
        self.assertTrue(allowed['eligible'])
        self.assertIsNone(allowed['reason'])
        self.assertEqual(allowed['severity_floor'], 'warning')
        self.assertEqual(allowed['revision'], 1)
        self.assertEqual(allowed['updated_by'], ACTOR)
        self.assertEqual(allowed['updated_at'], '2026-07-01T12:00:00+00:00')
        self.assertEqual(allowed['evaluated_at'],
                         '2026-07-01T12:05:00+00:00')
        self.assertFalse(allowed['sending_performed'])
        self.assertEqual(allowed['external_calls'], 0)
        self.assertTrue(self.store.evaluate_notification(
            TENANT_A, USER_A, channel='email', severity='critical')['eligible'])
        self.assertTrue(self.store.evaluate_notification(
            TENANT_A, USER_A, channel='in_app', severity='warning')['eligible'])
        below = self.store.evaluate_notification(
            TENANT_A, USER_A, channel='email', severity='info')
        self.assertTrue(below['channel_enabled'])
        self.assertFalse(below['meets_severity_floor'])
        self.assertFalse(below['eligible'])
        self.assertEqual(below['reason'], 'below_severity_floor')
        debug = self.store.evaluate_notification(
            TENANT_A, USER_A, channel='in_app', severity='debug')
        self.assertEqual((debug['eligible'], debug['reason']),
                         (False, 'below_severity_floor'))
        webhook_disabled = self.store.evaluate_notification(
            TENANT_A, USER_A, channel='webhook', severity='warning')
        self.assertFalse(webhook_disabled['channel_enabled'])
        self.assertTrue(webhook_disabled['meets_severity_floor'])
        self.assertFalse(webhook_disabled['eligible'])
        self.assertEqual(webhook_disabled['reason'], 'channel_disabled')

        # Update floor/channel and evaluate again; webhook works at debug floor.
        self.set_prefs(email=False, webhook=True, in_app=False,
                       severity='debug')
        for severity in pnp.SEVERITY_LEVELS:
            result = self.store.evaluate_notification(
                TENANT_A, USER_A, channel='webhook', severity=severity)
            self.assertTrue(result['eligible'], severity)
            self.assertTrue(result['meets_severity_floor'])
            self.assertIsNone(result['reason'])
        self.assertEqual(
            self.store.evaluate_notification(
                TENANT_A, USER_A, channel='email', severity='critical')['reason'],
            'channel_disabled')
        for bad_channel in ('sms', '', None, 123, SECRET_TEXT):
            with self.assertRaises(pnp.NotificationPreferenceValidationError) as caught:
                self.store.evaluate_notification(
                    TENANT_A, USER_A, channel=bad_channel, severity='warning')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_severity in ('fatal', 'WARNING', '', None, 2, SECRET_TEXT):
            with self.assertRaises(pnp.NotificationPreferenceValidationError) as caught:
                self.store.evaluate_notification(
                    TENANT_A, USER_A, channel='webhook', severity=bad_severity)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))

    def test_quiet_hours_state_timezone_windows_and_store_evaluation(self):
        def state(start, end, tz_label, now):
            return pnp.quiet_hours_state(start, end, tz_label, now=now)

        self.assertEqual(state('22:00', '07:00', 'UTC',
                               '2026-07-01T21:59:00Z'), {
            'active': False, 'timezone': 'UTC', 'start': '22:00',
            'end': '07:00', 'local_time': '21:59', 'deferred_until': None})
        self.assertEqual(state('22:00', '07:00', 'UTC',
                               '2026-07-01T22:00:00Z'), {
            'active': True, 'timezone': 'UTC', 'start': '22:00',
            'end': '07:00', 'local_time': '22:00',
            'deferred_until': '2026-07-02T07:00:00+00:00'})
        self.assertEqual(state('22:00', '07:00', 'UTC',
                               '2026-07-01T23:30:00Z')['deferred_until'],
                         '2026-07-02T07:00:00+00:00')
        self.assertEqual(state('22:00', '07:00', 'UTC',
                               '2026-07-02T06:59:00Z')['deferred_until'],
                         '2026-07-02T07:00:00+00:00')
        self.assertFalse(state('22:00', '07:00', 'UTC',
                               '2026-07-02T07:00:00Z')['active'])
        self.assertFalse(state('22:00', '07:00', 'UTC',
                               '2026-07-02T12:00:00Z')['active'])

        # Australia/Perth is UTC+8 in July; local timezone label drives window.
        self.assertFalse(state('22:00', '07:00', 'Australia/Perth',
                               '2026-07-01T13:59:00Z')['active'])
        perth_active = state('22:00', '07:00', 'Australia/Perth',
                             '2026-07-01T14:00:00Z')
        self.assertTrue(perth_active['active'])
        self.assertEqual(perth_active['local_time'], '22:00')
        self.assertEqual(perth_active['timezone'], 'Australia/Perth')
        self.assertEqual(perth_active['deferred_until'],
                         '2026-07-01T23:00:00+00:00')
        self.assertEqual(state('22:00', '07:00', 'Australia/Perth',
                               '2026-07-01T22:00:00Z')['local_time'], '06:00')
        self.assertEqual(state('22:00', '07:00', 'Australia/Perth',
                               '2026-07-01T22:00:00Z')['deferred_until'],
                         '2026-07-01T23:00:00+00:00')
        self.assertFalse(state('22:00', '07:00', 'Australia/Perth',
                               '2026-07-01T23:00:00Z')['active'])

        # Same-day window uses inclusive start / exclusive end.
        same_day = state('09:00', '17:00', 'UTC', '2026-07-01T08:59:59Z')
        self.assertFalse(same_day['active'])
        at_start = state('09:00', '17:00', 'UTC', '2026-07-01T09:00:00Z')
        self.assertTrue(at_start['active'])
        self.assertEqual(at_start['deferred_until'],
                         '2026-07-01T17:00:00+00:00')
        self.assertTrue(state('09:00', '17:00', 'UTC',
                              '2026-07-01T16:59:59Z')['active'])
        self.assertFalse(state('09:00', '17:00', 'UTC',
                               '2026-07-01T17:00:00Z')['active'])
        disabled = state(None, None, 'Australia/Perth',
                         '2026-07-01T14:00:00Z')
        self.assertFalse(disabled['active'])
        self.assertIsNone(disabled['deferred_until'])
        self.assertEqual(disabled['local_time'], '22:00')
        self.assertEqual(disabled['timezone'], 'Australia/Perth')

        for args, now in [
            (('22:00', None, 'UTC'), '2026-07-01T12:00:00Z'),
            ((None, '07:00', 'UTC'), '2026-07-01T12:00:00Z'),
            (('22:00', '22:00', 'UTC'), '2026-07-01T12:00:00Z'),
            (('22:00', '25:00', 'UTC'), '2026-07-01T12:00:00Z'),
            (('22:00', '07:00', 'Not/AZone'), '2026-07-01T12:00:00Z'),
            (('22:00', '07:00', 'UTC'), datetime(2026, 7, 1, 12, 0)),
            (('22:00', '07:00', 'UTC'), 'not-a-date'),
            (('22:00', '07:00', SECRET_TEXT), '2026-07-01T12:00:00Z'),
        ]:
            with self.subTest(args=args, now=now):
                with self.assertRaises(pnp.NotificationPreferenceValidationError) as caught:
                    pnp.quiet_hours_state(*args, now=now)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))

        # Store evaluation integrates quiet-hours state with injected clock.
        self.set_prefs(email=True, webhook=True, in_app=False,
                       severity='info', quiet_start='22:00', quiet_end='07:00',
                       timezone_label='Australia/Perth')
        self.clock[0] = datetime(2026, 7, 1, 14, 30, tzinfo=UTC)
        quiet = self.store.evaluate_notification(
            TENANT_A, USER_A, channel='email', severity='warning')
        self.assertTrue(quiet['quiet_hours_active'])
        self.assertFalse(quiet['eligible'])
        self.assertEqual(quiet['reason'], 'quiet_hours')
        self.assertEqual(quiet['quiet_hours'],
                         {'start': '22:00', 'end': '07:00',
                          'timezone': 'Australia/Perth'})
        self.assertEqual(quiet['quiet_hours_local_time'], '22:30')
        self.assertEqual(quiet['deferred_until'],
                         '2026-07-01T23:00:00+00:00')
        self.assertEqual(quiet['evaluated_at'],
                         '2026-07-01T14:30:00+00:00')
        self.assertFalse(quiet['sending_performed'])
        self.assertEqual(quiet['external_calls'], 0)
        # Explicit now overrides the injected clock.
        outside = self.store.evaluate_notification(
            TENANT_A, USER_A, channel='email', severity='warning',
            now='2026-07-01T23:30:00Z')
        self.assertFalse(outside['quiet_hours_active'])
        self.assertIsNone(outside['deferred_until'])
        self.assertTrue(outside['eligible'])
        self.assertIsNone(outside['reason'])
        self.assertEqual(outside['evaluated_at'],
                         '2026-07-01T23:30:00+00:00')
        self.clock[0] = datetime(2026, 7, 1, 23, 30, tzinfo=UTC)
        via_clock = self.store.evaluate_notification(
            TENANT_A, USER_A, channel='webhook', severity='critical')
        self.assertTrue(via_clock['eligible'])
        self.assertEqual(via_clock['evaluated_at'],
                         '2026-07-01T23:30:00+00:00')

    def test_tenant_isolation_revisions_and_update_validation(self):
        self.set_prefs(tenant=TENANT_A, user=USER_A, email=True, webhook=False,
                       in_app=False, severity='warning')
        self.set_prefs(tenant=TENANT_B, user=USER_A, email=False, webhook=True,
                       in_app=True, severity='critical',
                       quiet_start='22:00', quiet_end='07:00',
                       timezone_label='Australia/Perth', actor=ACTOR_2)
        a_record = self.store.get_preferences(TENANT_A, USER_A)
        b_record = self.store.get_preferences(TENANT_B, USER_A)
        self.assertNotEqual(a_record, b_record)
        self.assertEqual(a_record['channels'],
                         {'email': True, 'webhook': False, 'in_app': False})
        self.assertEqual(b_record['channels'],
                         {'email': False, 'webhook': True, 'in_app': True})
        self.assertEqual(b_record['quiet_hours']['timezone'], 'Australia/Perth')
        self.assertEqual(self.store.list_preferences(TENANT_A), [a_record])
        self.assertEqual(self.store.list_preferences(TENANT_B), [b_record])
        self.assertIsNone(self.store.get_preferences(TENANT_A, USER_B))
        default_b = self.store.evaluate_notification(
            TENANT_A, USER_B, channel='email', severity='warning')
        self.assertFalse(default_b['configured'])
        self.assertFalse(default_b['quiet_hours_active'])
        self.assertEqual(default_b['quiet_hours']['timezone'], 'UTC')

        # Updating tenant A user does not change tenant B/user defaults.
        updated = self.set_prefs(
            tenant=TENANT_A, user=USER_A, email=False, webhook=False,
            in_app=True, severity='debug', actor=ACTOR_2,
            now='2026-07-01T13:00:00Z')
        self.assertEqual(updated['revision'], 2)
        self.assertEqual(updated['created_at'], '2026-07-01T12:00:00+00:00')
        self.assertEqual(updated['updated_at'], '2026-07-01T13:00:00+00:00')
        self.assertEqual(self.store.get_preferences(TENANT_B, USER_A), b_record)

        # Invalid updates never mutate tenant A's existing record.
        bad_updates = [
            {'email_enabled': 1},
            {'webhook_enabled': 'yes'},
            {'in_app_enabled': None},
            {'severity_floor': 'fatal'},
            {'quiet_hours_start': '22:00'},
            {'quiet_hours_end': '07:00'},
            {'quiet_hours_start': '22:00', 'quiet_hours_end': '22:00'},
            {'quiet_hours_start': 'bad', 'quiet_hours_end': '07:00'},
            {'quiet_hours_timezone': 'Not/AZone'},
            {'quiet_hours_timezone': SECRET_TEXT},
            {'actor': SECRET_TEXT},
            {'actor': 'bad\nactor'},
            {'now': datetime(2026, 7, 1, 12, 0)},
        ]
        for changes in bad_updates:
            options = dict(
                tenant_id=TENANT_A, user_id=USER_A,
                email_enabled=True, webhook_enabled=True,
                in_app_enabled=True, actor=ACTOR,
                severity_floor='info', quiet_hours_start=None,
                quiet_hours_end=None, quiet_hours_timezone='UTC', now=None)
            options.update(changes)
            with self.subTest(changes=changes):
                with self.assertRaises(pnp.NotificationPreferenceValidationError) as caught:
                    self.store.set_preferences(
                        options.pop('tenant_id'), options.pop('user_id'),
                        **options)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(self.store.get_preferences(TENANT_A, USER_A), updated)
        self.assertEqual(self.store.get_preferences(TENANT_B, USER_A), b_record)

    def test_validation_secret_free_errors_clock_storage_and_categories(self):
        for bad_tenant in (None, '', ' ten', 'ten ', 'ten a', 'ten\x00',
                           'a' * 201, 123):
            with self.subTest(bad_tenant=bad_tenant):
                with self.assertRaises(pnp.NotificationPreferenceValidationError):
                    self.store.get_preferences(bad_tenant, USER_A)
                with self.assertRaises(pnp.NotificationPreferenceValidationError):
                    self.store.list_preferences(bad_tenant)
                with self.assertRaises(pnp.NotificationPreferenceValidationError):
                    self.set_prefs(tenant=bad_tenant)
        for bad_user in (None, '', ' user', 'user ', 'bad user', 'bad/u',
                         'x' * 129, 'user\x00', 123, SECRET_TEXT):
            with self.subTest(bad_user=bad_user):
                with self.assertRaises(pnp.NotificationPreferenceValidationError) as caught:
                    self.set_prefs(user=bad_user)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
                with self.assertRaises(pnp.NotificationPreferenceValidationError) as caught:
                    self.store.get_preferences(TENANT_A, bad_user)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_actor in ('', '  ', 'x' * 255, 'bad\nactor', SECRET_TEXT, 123):
            with self.assertRaises(pnp.NotificationPreferenceValidationError) as caught:
                self.set_prefs(actor=bad_actor)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_tz in ('', 'Aust ralia/Perth', 'Not/AZone', '/etc/passwd',
                       'A' * 65, SECRET_TEXT, 123):
            with self.subTest(bad_tz=bad_tz):
                with self.assertRaises(pnp.NotificationPreferenceValidationError) as caught:
                    self.set_prefs(timezone_label=bad_tz)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
        with self.assertRaises(pnp.NotificationPreferenceValidationError):
            pnp.PilotNotificationPreferenceStore(self.path, now='bad')
        bad_clocks = [
            lambda: datetime(2026, 7, 1),
            lambda: 'not-a-date',
            lambda: True,
            lambda: float('nan'),
            lambda: (_ for _ in ()).throw(RuntimeError(SECRET_TEXT)),
        ]
        for clock in bad_clocks:
            store = pnp.PilotNotificationPreferenceStore(':memory:', now=clock)
            self.addCleanup(store.close)
            with self.assertRaises(pnp.NotificationPreferenceValidationError) as caught:
                store.set_preferences(
                    TENANT_A, USER_A, email_enabled=True,
                    webhook_enabled=False, in_app_enabled=True, actor=ACTOR)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(self.store.get_preferences(TENANT_A, USER_A), None)
        self.assertEqual(self.store.list_preferences(TENANT_A), [])

        bad_path = Path(self.tmp.name) / 'not-a-db-file'
        bad_path.mkdir()
        with self.assertRaises(pnp.NotificationPreferenceStorageError) as caught:
            pnp.PilotNotificationPreferenceStore(bad_path).close()
        self.assertEqual(str(caught.exception),
                         'Notification preference storage unavailable')
        self.assertNotIn(self.tmp.name, str(caught.exception))
        closed = pnp.PilotNotificationPreferenceStore(
            ':memory:', now=lambda: datetime(2026, 7, 1, tzinfo=UTC))
        closed.close()
        with self.assertRaises(pnp.NotificationPreferenceStorageError):
            closed.get_preferences(TENANT_A, USER_A)

    def test_no_sending_no_external_calls_marker_untouched_and_determinism(self):
        marker = Path(self.tmp.name) / 'synthetic-mail-target.txt'
        marker.write_text('SYNTHETIC-A338-NO-SEND', encoding='utf-8')
        with patch.object(socket, 'socket',
                          side_effect=AssertionError('no network')), \
             patch('http.client.HTTPConnection',
                   side_effect=AssertionError('no network')), \
             patch('urllib.request.urlopen',
                   side_effect=AssertionError('no network')), \
             patch('smtplib.SMTP',
                   side_effect=AssertionError('no smtp')):
            record = self.set_prefs(
                email=True, webhook=True, in_app=True, severity='info',
                quiet_start='22:00', quiet_end='07:00',
                timezone_label='Australia/Perth')
            self.assertEqual(record['revision'], 1)
            first = self.store.evaluate_notification(
                TENANT_A, USER_A, channel='email', severity='warning',
                now='2026-07-01T14:00:00Z')
            second = self.store.evaluate_notification(
                TENANT_A, USER_A, channel='email', severity='warning',
                now='2026-07-01T14:00:00Z')
            self.assertEqual(first, second)
            self.assertTrue(first['quiet_hours_active'])
            self.assertFalse(first['eligible'])
            self.assertEqual(first['reason'], 'quiet_hours')
            self.assertFalse(first['sending_performed'])
            self.assertEqual(first['external_calls'], 0)
            allowed = self.store.evaluate_notification(
                TENANT_A, USER_A, channel='webhook', severity='critical',
                now='2026-07-01T23:00:00Z')
            self.assertTrue(allowed['eligible'])
            self.assertFalse(allowed['sending_performed'])
            self.assertEqual(allowed['external_calls'], 0)
            listed = self.store.list_preferences(TENANT_A)
            self.assertEqual(listed, [record])
            for value in (record, first, second, allowed, listed):
                json.dumps(value, allow_nan=False, sort_keys=True)
                blob = json.dumps(value, allow_nan=False, sort_keys=True)
                self.assertNotIn(SECRET_MARKER, blob)
                self.assertNotIn(self.tmp.name, blob)
        self.assertEqual(marker.read_text(encoding='utf-8'),
                         'SYNTHETIC-A338-NO-SEND')
        self.assertEqual(
            pnp.CHANNELS, ('email', 'webhook', 'in_app'))
        self.assertEqual(
            pnp.SEVERITY_LEVELS, ('debug', 'info', 'warning', 'critical'))


if __name__ == '__main__':
    unittest.main()
