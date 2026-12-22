"""A453 deterministic synthetic tests for tenant/user device session registry.

No real devices, IP addresses, geolocation, fingerprints, customer data,
secrets, network, provider, deployment or email calls are involved.
"""
import ast
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

from corridor_lifeline import pilot_device_sessions as ds

T0 = datetime(2026, 12, 22, 0, 0, 0, tzinfo=timezone.utc)
SECOND = timedelta(seconds=1)
TENANT_A = 'tenant_alpha'
TENANT_B = 'tenant_beta'
USER_A1 = 'user_alpha_one'
USER_A2 = 'user_alpha_two'
USER_B1 = 'user_beta_one'
SECRET_MARKER = 'SYNTHETIC-A453-SECRET-MARKER-7b2e'
SECRET_ASSIGNMENT = 'token=' + SECRET_MARKER
EMAIL_FIXTURE = 'synthetic.person@example.test'
PHONE_FIXTURE = '+61 400 000 000'
URL_FIXTURE = 'https://example.test/synthetic-device'

PUBLIC_KEYS = {
    'session_ref', 'tenant_id', 'user_id', 'device_label', 'created_at',
    'created_by', 'last_seen_at', 'expires_at', 'idle_timeout_seconds',
    'idle_expires_at', 'status', 'is_active', 'is_idle_timeout',
    'is_expired', 'is_revoked', 'revoked_at', 'revoke_reason', 'revoked_by',
    'revision', 'evaluated_at', 'record_source',
    'session_id_stored_hashed_only', 'raw_session_id_stored',
    'session_id_hash_algorithm', 'ip_or_geolocation_collected',
    'real_device_identity_claimed', 'external_calls', 'notice',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'session_ref', 'user_id', 'action', 'actor',
    'at', 'detail',
}
LIST_KEYS = {'items', 'count', 'total', 'evaluated_at'}
REVOKE_ALL_KEYS = {
    'tenant_id', 'user_id', 'revoked_count', 'session_refs', 'evaluated_at',
}


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat(timespec='microseconds')


def raw_id(token_char='a', number=0):
    token = (token_char * 41) + f'{number:02d}'
    assert len(token) == 43
    return 'dss_' + token


def ref_for(raw):
    return 'dsr_' + hashlib.sha256(raw.encode('utf-8')).hexdigest()[:24]


class FakeClock:
    def __init__(self, values):
        self.values = (
            list(values) if isinstance(values, (list, tuple)) else [values])
        self.calls = 0

    def __call__(self):
        value = self.values[min(self.calls, len(self.values) - 1)]
        self.calls += 1
        return value


class DeviceSessionBase(unittest.TestCase):
    def make_store(self, **kwargs):
        kwargs.setdefault('now', FakeClock([T0]))
        kwargs.setdefault('absolute_ttl_seconds', 100)
        kwargs.setdefault('idle_timeout_seconds', 20)
        store = ds.PilotDeviceSessionRegistry(':memory:', **kwargs)
        self.addCleanup(store.close)
        return store

    def register(self, store, tenant=TENANT_A, user=USER_A1, **kwargs):
        kwargs.setdefault('at', T0)
        kwargs.setdefault('device_label', 'Synthetic Tablet A')
        return store.register_session(tenant, user, **kwargs)

    def assert_safe_error(self, operation, error_type=ds.DeviceSessionError,
                          *, status=None):
        with self.assertRaises(error_type) as caught:
            operation()
        error = caught.exception
        if status is not None:
            self.assertEqual(error.status, status)
        for marker in (SECRET_MARKER, SECRET_ASSIGNMENT, EMAIL_FIXTURE,
                       PHONE_FIXTURE, URL_FIXTURE):
            self.assertNotIn(marker, str(error))
        return error


class ConstructorStorageTests(DeviceSessionBase):
    def test_constants_aliases_constructor_private_storage_reopen_and_hygiene(self):
        self.assertEqual(ds.SESSIONS_TABLE, 'pilot_device_sessions')
        self.assertEqual(ds.EVENTS_TABLE, 'pilot_device_session_events')
        self.assertEqual(ds.SESSION_ID_PREFIX, 'dss_')
        self.assertEqual(ds.SESSION_REF_PREFIX, 'dsr_')
        self.assertEqual(ds.SESSION_STATUSES,
                         ('active', 'idle_timeout', 'expired', 'revoked'))
        self.assertEqual(ds.EVENT_ACTIONS,
                         ('registered', 'last_seen_updated', 'revoked'))
        self.assertEqual(ds.DEFAULT_ABSOLUTE_TTL_SECONDS, 43200.0)
        self.assertEqual(ds.DEFAULT_IDLE_TIMEOUT_SECONDS, 1800.0)
        self.assertEqual(ds.TOKEN_HASH_ALGORITHM, 'sha256')
        self.assertIs(ds.PilotDeviceSessionRegistry,
                      ds.PilotDeviceSessionStore)
        self.assertIs(ds.PilotDeviceSessionRegistry,
                      ds.DeviceSessionRegistry)
        self.assertIs(ds.PilotDeviceSessionRegistry, ds.DeviceSessionStore)
        self.assertIn('no real device', ds.SESSION_NOTICE.lower())
        self.assertIn('ip address', ds.SESSION_NOTICE.lower())
        for bad in (0, -1, True, False, math.nan, math.inf, '15'):
            self.assert_safe_error(
                lambda value=bad: ds.PilotDeviceSessionRegistry(
                    ':memory:', absolute_ttl_seconds=value),
                ds.DeviceSessionValidationError, status=422)
            self.assert_safe_error(
                lambda value=bad: ds.PilotDeviceSessionRegistry(
                    ':memory:', idle_timeout_seconds=value),
                ds.DeviceSessionValidationError, status=422)
        for bad_now in (42, 'clock', []):
            self.assert_safe_error(
                lambda value=bad_now: ds.PilotDeviceSessionRegistry(
                    ':memory:', now=value),
                ds.DeviceSessionValidationError, status=422)

        with tempfile.TemporaryDirectory() as tmp:
            private_dir = Path(tmp) / 'nested' / 'device-sessions'
            path = private_dir / 'device_sessions.sqlite3'
            with ds.PilotDeviceSessionRegistry(
                    path, absolute_ttl_seconds=100,
                    idle_timeout_seconds=20, now=FakeClock([T0])) as store:
                created = self.register(
                    store, session_id=raw_id('a', 1),
                    device_label='Synthetic Tablet A')
                store.validate_session(
                    created['session_id'], tenant_id=TENANT_A,
                    user_id=USER_A1, at=T0 + 5 * SECOND)
                store.revoke_session(
                    TENANT_A, created['session']['session_ref'],
                    actor='synthetic-revoker', reason='operator_revoke',
                    at=T0 + 6 * SECOND)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(private_dir.stat().st_mode & 0o777, 0o700)
            raw_bytes = path.read_bytes()
            self.assertNotIn(created['session_id'].encode(), raw_bytes)
            self.assertNotIn(SECRET_MARKER.encode(), raw_bytes)
            self.assertNotIn(EMAIL_FIXTURE.encode(), raw_bytes)
            with sqlite3.connect(path) as db:
                tables = {row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' "
                    "AND name NOT LIKE 'sqlite_%'")}
                self.assertEqual(tables, {
                    'pilot_device_sessions',
                    'pilot_device_session_events'})
                columns = {row[1] for row in db.execute(
                    'PRAGMA table_info(pilot_device_sessions)')}
                event_columns = {row[1] for row in db.execute(
                    'PRAGMA table_info(pilot_device_session_events)')}
                self.assertEqual(columns, {
                    'session_hash', 'tenant_id', 'user_id', 'device_label',
                    'device_key', 'created_at', 'created_by', 'last_seen_at',
                    'expires_at', 'idle_timeout_seconds', 'revoked_at',
                    'revoke_reason', 'revoked_by', 'revision'})
                self.assertTrue({
                    'event_id', 'tenant_id', 'session_ref', 'user_id',
                    'action', 'actor', 'at', 'detail'} <= event_columns)
                for forbidden in (
                        'session_id', 'raw_session_id', 'token', 'token_hash',
                        'ip', 'ip_address', 'ipaddr', 'remote_addr',
                        'geolocation', 'geo', 'latitude', 'longitude', 'lat',
                        'lon', 'gps', 'location', 'mac', 'imei', 'serial',
                        'fingerprint', 'user_agent', 'device_uuid', 'email',
                        'phone', 'contact', 'customer', 'address', 'price',
                        'cost', 'currency', 'licence', 'secret', 'password'):
                    self.assertNotIn(forbidden, columns)
                    self.assertNotIn(forbidden, event_columns)
            reopened = ds.PilotDeviceSessionRegistry(
                path, absolute_ttl_seconds=100,
                idle_timeout_seconds=20, now=FakeClock([T0 + 6 * SECOND]))
            self.addCleanup(reopened.close)
            final = reopened.get_session(
                TENANT_A, created['session']['session_ref'],
                at=T0 + 6 * SECOND)
            self.assertEqual(final['status'], 'revoked')
            self.assertEqual(final['revoked_by'], 'synthetic-revoker')
            self.assertEqual([event['action'] for event in
                              reopened.list_events(TENANT_A)],
                             ['registered', 'last_seen_updated', 'revoked'])

        closed = self.make_store()
        closed.close()
        closed.close()
        for operation in (
                lambda: closed.register_session(TENANT_A, USER_A1),
                lambda: closed.get_session(TENANT_A, raw_id()),
                lambda: closed.validate_session(raw_id()),
                lambda: closed.revoke_session(TENANT_A, raw_id()),
                lambda: closed.revoke_all_sessions(TENANT_A),
                lambda: closed.list_sessions(TENANT_A),
                lambda: closed.list_events(TENANT_A)):
            self.assert_safe_error(operation, ds.DeviceSessionStorageError,
                                   status=503)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / 'target'
            target.write_text('synthetic', encoding='utf-8')
            symlink = root / 'link'
            symlink.symlink_to(target)
            blocker = root / 'blocker'
            blocker.write_text('synthetic', encoding='utf-8')
            for bad_path in ('', root, symlink, blocker / 'dev.sqlite3'):
                self.assert_safe_error(
                    lambda value=bad_path: ds.PilotDeviceSessionRegistry(
                        value, now=FakeClock([T0])),
                    ds.DeviceSessionStorageError, status=503)


class RegisterListValidationTests(DeviceSessionBase):
    def test_register_returns_raw_id_once_hashed_storage_and_validation(self):
        store = self.make_store(
            now=FakeClock([T0]),
            absolute_ttl_seconds=100, idle_timeout_seconds=20)
        raw = raw_id('b', 1)
        created = store.register_session(
            TENANT_A, USER_A1, device_label='  Synthetic Tablet A  ',
            session_id=raw, actor='synthetic-operator', at=T0)
        self.assertEqual(set(created), {'session_id', 'session'})
        self.assertEqual(created['session_id'], raw)
        session = created['session']
        self.assertEqual(set(session), PUBLIC_KEYS)
        self.assertEqual(
            (session['session_ref'], session['tenant_id'], session['user_id'],
             session['device_label'], session['created_at'],
             session['created_by'], session['last_seen_at'],
             session['expires_at'], session['idle_timeout_seconds'],
             session['idle_expires_at'], session['status'],
             session['is_active'], session['is_idle_timeout'],
             session['is_expired'], session['is_revoked'],
             session['revoked_at'], session['revoke_reason'],
             session['revoked_by'], session['revision'],
             session['evaluated_at'], session['record_source'],
             session['session_id_stored_hashed_only'],
             session['raw_session_id_stored'],
             session['session_id_hash_algorithm'],
             session['ip_or_geolocation_collected'],
             session['real_device_identity_claimed'],
             session['external_calls']),
            (ref_for(raw), TENANT_A, USER_A1, 'Synthetic Tablet A', iso(T0),
             'synthetic-operator', iso(T0),
             iso(T0 + 100 * SECOND), 20.0, iso(T0 + 20 * SECOND), 'active',
             True, False, False, False, None, None, None, 1, iso(T0),
             'caller_supplied_synthetic', True, False, 'sha256', False,
             False, 0))
        self.assertNotIn('session_id', session)
        self.assertNotIn('session_hash', session)
        self.assertEqual(store.get_session(TENANT_A, raw), session)
        self.assertEqual(store.get_session(
            TENANT_A, session['session_ref']), session)
        self.assertIsNone(store.get_session(TENANT_B, raw))
        self.assertIsNone(store.get_session(TENANT_A, raw_id('z', 9)))
        events = store.list_events(TENANT_A)
        self.assertEqual(len(events), 1)
        self.assertEqual(set(events[0]), EVENT_KEYS)
        self.assertEqual(events[0]['action'], 'registered')
        self.assertEqual(events[0]['session_ref'], ref_for(raw))
        self.assertEqual(events[0]['actor'], 'synthetic-operator')
        self.assertEqual(events[0]['detail'], {
            'device_label': 'Synthetic Tablet A',
            'expires_at': iso(T0 + 100 * SECOND),
            'idle_timeout_seconds': 20.0,
            'revision': 1})
        self.assertNotIn(raw, json.dumps(created['session'], sort_keys=True))
        self.assertNotIn(raw, json.dumps(events, sort_keys=True))
        self.assertNotIn(SECRET_MARKER, json.dumps(events, sort_keys=True))
        # Duplicate explicit raw session id conflicts with no mutation/event.
        dup = raw_id('b', 2)
        store.register_session(TENANT_A, USER_A2, session_id=dup, at=T0)
        before_events = store.list_events(TENANT_A)
        self.assert_safe_error(
            lambda: store.register_session(
                TENANT_B, USER_B1, session_id=dup, at=T0),
            ds.DeviceSessionConflictError, status=409)
        self.assertEqual(store.list_events(TENANT_A), before_events)
        self.assertEqual(store.list_sessions(TENANT_B)['total'], 0)
        # Sensitive actor becomes redacted, but raw id/hash never exposed.
        raw_secret_actor = raw_id('s', 3)
        secret_actor = store.register_session(
            TENANT_A, USER_A1, device_label=None,
            session_id=raw_secret_actor, actor=SECRET_ASSIGNMENT, at=T0)
        self.assertIsNone(secret_actor['session']['device_label'])
        self.assertEqual(secret_actor['session']['created_by'], ds.REDACTED)
        self.assertEqual(store.list_events(
            TENANT_A, session_ref=secret_actor['session']['session_ref'])[0]
            ['actor'], ds.REDACTED)
        self.assertEqual(
            store.list_events(TENANT_A, action='registered')[-1]['actor'],
            ds.REDACTED)
        blob = json.dumps(store.list_sessions(TENANT_A), sort_keys=True)
        self.assertNotIn(raw, blob)
        self.assertNotIn(raw_secret_actor, blob)
        self.assertNotIn(SECRET_MARKER, blob)

        # Registration validation is fixed, secret-free and writes nothing.
        base_before = store.list_sessions(TENANT_A)['total']
        events_before = len(store.list_events(TENANT_A))
        for tenant in ('', ' tenant', 'ten ant', 123, None,
                       'x' * (ds.MAX_ID_LENGTH + 1),
                       SECRET_ASSIGNMENT, EMAIL_FIXTURE, URL_FIXTURE):
            self.assert_safe_error(
                lambda value=tenant: store.register_session(
                    value, USER_A1, at=T0),
                ds.DeviceSessionValidationError, status=422)
        for user in ('', ' user', 'us er', 123, None,
                     'x' * (ds.MAX_ID_LENGTH + 1),
                     SECRET_ASSIGNMENT, EMAIL_FIXTURE, URL_FIXTURE):
            self.assert_safe_error(
                lambda value=user: store.register_session(
                    TENANT_A, value, at=T0),
                ds.DeviceSessionValidationError, status=422)
        for label in ('', '   ', 123, 'bad\nlabel', 'bad\x00label',
                      'x' * (ds.MAX_DEVICE_LABEL_CHARS + 1),
                      SECRET_ASSIGNMENT, EMAIL_FIXTURE, PHONE_FIXTURE,
                      URL_FIXTURE, '\ud800'):
            self.assert_safe_error(
                lambda value=label: store.register_session(
                    TENANT_A, USER_A1, device_label=value, at=T0),
                ds.DeviceSessionValidationError, status=422)
        for actor in (123, '', '   ', 'bad\nactor', 'a' * (ds.MAX_ACTOR_CHARS + 1)):
            self.assert_safe_error(
                lambda value=actor: store.register_session(
                    TENANT_A, USER_A1, actor=value, at=T0),
                ds.DeviceSessionValidationError, status=422)
        for bad_id in ('', 'dss_short', 'bad_' + 'a' * 43, 123, True,
                       'DS' + raw_id()[1:]):
            self.assert_safe_error(
                lambda value=bad_id: store.register_session(
                    TENANT_A, USER_A1, session_id=value, at=T0),
                ds.DeviceSessionValidationError, status=422)
        for extra in (
                {'ip_address': '203.0.113.9'}, {'geolocation': '1,2'},
                {'ip': '127.0.0.1'}, {'device_fingerprint': 'fp'},
                {'user_agent': 'Agent'}, {'customer': 'x'},
                {'contact': 'x'}, {'email': EMAIL_FIXTURE},
                {'phone': PHONE_FIXTURE}, {'price': 10},
                {'cost': 1}, {'currency': 'AUD'}, {'licence': 'x'},
                {'notes': 'free text'}):
            self.assert_safe_error(
                lambda values=extra: store.register_session(
                    TENANT_A, USER_A1, at=T0, **values),
                ds.DeviceSessionValidationError, status=422)
        for bad_at in (None, 'bad', '2026-12-22T00:00:00',
                       datetime(2026, 12, 22), True, math.nan, math.inf):
            if bad_at is None:
                continue
            self.assert_safe_error(
                lambda value=bad_at: store.register_session(
                    TENANT_A, USER_A1, at=value),
                ds.DeviceSessionValidationError, status=422)
        self.assertEqual(store.list_sessions(TENANT_A)['total'], base_before)
        self.assertEqual(len(store.list_events(TENANT_A)), events_before)
        # Random opaque id generation is well-formed and unique.
        generated1 = store.register_session(TENANT_A, USER_A1, at=T0)
        generated2 = store.register_session(TENANT_A, USER_A1, at=T0)
        self.assertRegex(generated1['session_id'], ds.SESSION_ID_PATTERN)
        self.assertRegex(generated2['session_id'], ds.SESSION_ID_PATTERN)
        self.assertNotEqual(generated1['session_id'],
                            generated2['session_id'])
        self.assertEqual(
            generated1['session']['session_ref'],
            'dsr_' + ds.hash_session_id(generated1['session_id'])[:24])

    def test_list_filters_pagination_status_and_tenant_user_isolation(self):
        store = self.make_store(now=FakeClock([T0]))
        first = self.register(
            store, session_id=raw_id('1', 1),
            device_label='Synthetic Tablet A', at=T0)
        second = self.register(
            store, session_id=raw_id('2', 2),
            device_label='  synthetic tablet a ',
            at=T0 + SECOND)
        third = self.register(
            store, user=USER_A2, session_id=raw_id('3', 3),
            device_label='Synthetic Laptop B', at=T0 + 2 * SECOND)
        store.revoke_session(
            TENANT_A, second['session']['session_ref'], at=T0 + 5 * SECOND)
        other = store.register_session(
            TENANT_B, USER_B1, device_label='Synthetic Tablet A',
            session_id=raw_id('4', 4), at=T0)
        listing = store.list_sessions(TENANT_A, at=T0 + 5 * SECOND)
        self.assertEqual(set(listing), LIST_KEYS)
        self.assertEqual(
            (listing['count'], listing['total'],
             listing['evaluated_at']),
            (3, 3, iso(T0 + 5 * SECOND)))
        self.assertEqual(
            [item['session_ref'] for item in listing['items']],
            [third['session']['session_ref'],
             second['session']['session_ref'],
             first['session']['session_ref']])
        self.assertIs(listing['items'][1]['is_revoked'], True)
        self.assertEqual(
            [item['session_ref'] for item in store.list_sessions(
                TENANT_A, user_id=USER_A1)['items']],
            [second['session']['session_ref'],
             first['session']['session_ref']])
        self.assertEqual(
            [item['session_ref'] for item in store.list_sessions(
                TENANT_A, device_label='synthetic tablet a')['items']],
            [second['session']['session_ref'],
             first['session']['session_ref']])
        self.assertEqual(
            [item['session_ref'] for item in store.list_sessions(
                TENANT_A, status='revoked', at=T0 + 5 * SECOND)['items']],
            [second['session']['session_ref']])
        self.assertEqual(
            [item['session_ref'] for item in store.list_sessions(
                TENANT_A, status='active', at=T0 + 5 * SECOND)['items']],
            [third['session']['session_ref'],
             first['session']['session_ref']])
        page = store.list_sessions(
            TENANT_A, limit=1, offset=1, at=T0 + 5 * SECOND)
        self.assertEqual(page['count'], 1)
        self.assertEqual(page['total'], 3)
        self.assertEqual(page['items'][0]['session_ref'],
                         second['session']['session_ref'])
        self.assertEqual(store.list_sessions(
            TENANT_A, limit=1, offset=5)['items'], [])
        self.assertEqual(
            store.list_sessions(TENANT_B)['items'][0]['session_ref'],
            other['session']['session_ref'])
        self.assertEqual(store.list_sessions(TENANT_B)['total'], 1)
        self.assertIsNone(store.get_session(
            TENANT_A, other['session_id']))
        self.assertIsNone(store.get_session(
            TENANT_B, first['session_id']))
        for kwargs in (
                {'status': 'unknown'}, {'limit': 0}, {'limit': 501},
                {'limit': True}, {'offset': -1},
                {'offset': ds.MAX_LIST_OFFSET + 1},
                {'device_label': SECRET_ASSIGNMENT},
                {'user_id': 'bad user'}):
            self.assert_safe_error(
                lambda values=kwargs: store.list_sessions(
                    TENANT_A, **values),
                ds.DeviceSessionValidationError, status=422)


class ValidateExpiryAndLastSeenTests(DeviceSessionBase):
    def test_idle_absolute_boundaries_touch_monotonic_and_injected_clock(self):
        clock = FakeClock([T0])
        store = self.make_store(
            now=clock, absolute_ttl_seconds=100, idle_timeout_seconds=10)
        raw = raw_id('c', 1)
        created = store.register_session(
            TENANT_A, USER_A1, device_label='Synthetic Phone A',
            session_id=raw)
        ref = created['session']['session_ref']
        self.assertEqual(created['session']['last_seen_at'], iso(T0))
        # Earlier explicit touch cannot move last_seen backward or add event.
        early = store.validate_session(
            raw, tenant_id=TENANT_A, user_id=USER_A1, touch=True,
            at=T0 - SECOND)
        self.assertTrue(early['allowed'])
        self.assertEqual(early['session']['last_seen_at'], iso(T0))
        self.assertEqual(len(store.list_events(TENANT_A)), 1)
        # Equal timestamp is also non-mutating.
        equal = store.validate_session(
            raw, tenant_id=TENANT_A, user_id=USER_A1, touch=True, at=T0)
        self.assertEqual(equal['session']['last_seen_at'], iso(T0))
        self.assertEqual(len(store.list_events(TENANT_A)), 1)
        # Later touch advances last_seen and appends event.
        touched = store.validate_session(
            raw, tenant_id=TENANT_A, user_id=USER_A1, touch=True,
            at=T0 + 3 * SECOND)
        self.assertEqual(touched['status'], 'active')
        self.assertEqual(touched['session']['last_seen_at'],
                         iso(T0 + 3 * SECOND))
        self.assertEqual(touched['session']['revision'], 2)
        events = store.list_events(TENANT_A)
        self.assertEqual([item['action'] for item in events],
                         ['registered', 'last_seen_updated'])
        self.assertEqual(events[1]['detail'], {
            'previous_last_seen_at': iso(T0),
            'last_seen_at': iso(T0 + 3 * SECOND),
            'revision': 2})
        # Idle boundary: now - last_seen >= idle timeout is idle_timeout.
        idle = store.validate_session(
            raw, tenant_id=TENANT_A, user_id=USER_A1, touch=True,
            at=T0 + 13 * SECOND)
        self.assertEqual((idle['allowed'], idle['status']),
                         (False, 'idle_timeout'))
        self.assertEqual(idle['session']['is_idle_timeout'], True)
        self.assertEqual(idle['session']['last_seen_at'],
                         iso(T0 + 3 * SECOND))
        self.assertEqual(len(store.list_events(TENANT_A)), 2)
        # One second before idle boundary remains active and touches.
        before_idle = store.validate_session(
            raw, tenant_id=TENANT_A, user_id=USER_A1, touch=True,
            at=T0 + 12 * SECOND)
        self.assertEqual((before_idle['allowed'], before_idle['status']),
                         (True, 'active'))
        self.assertEqual(before_idle['session']['last_seen_at'],
                         iso(T0 + 12 * SECOND))
        # Absolute boundary at created_at + 100 is expired even when recently seen.
        expired = store.validate_session(
            raw, tenant_id=TENANT_A, user_id=USER_A1, touch=True,
            at=T0 + 100 * SECOND)
        self.assertEqual((expired['allowed'], expired['status']),
                         (False, 'expired'))
        self.assertEqual(expired['session']['last_seen_at'],
                         iso(T0 + 12 * SECOND))
        self.assertEqual(expired['session']['idle_expires_at'],
                         iso(T0 + 22 * SECOND))
        self.assert_safe_error(
            lambda: store.touch_session(raw, at=T0 + 100 * SECOND),
            ds.DeviceSessionStateError, status=409)
        # Injected clock drives validation with touch=False and touch=True.
        clock.values = [T0 + 14 * SECOND]
        clocked = store.validate_session(
            raw, tenant_id=TENANT_A, user_id=USER_A1, touch=False)
        self.assertEqual((clocked['allowed'], clocked['status'],
                          clocked['session']['last_seen_at']),
                         (True, 'active', iso(T0 + 12 * SECOND)))
        clocked_touch = store.touch_session(
            raw, tenant_id=TENANT_A, user_id=USER_A1)
        self.assertEqual(clocked_touch['last_seen_at'],
                         iso(T0 + 14 * SECOND))
        # Foreign tenant/user and malformed/unknown ids fail closed as unknown.
        for kwargs in ({'tenant_id': TENANT_B},
                       {'user_id': USER_A2},
                       {'tenant_id': TENANT_B, 'user_id': USER_B1}):
            result = store.validate_session(raw, at=T0 + 15 * SECOND, **kwargs)
            self.assertEqual(result,
                             {'allowed': False, 'status': 'unknown',
                              'session': None})
        for bad in ('', 'not-a-token', 'dss_short', 'dss_' + '!' * 43,
                    None, 123, True):
            result = store.validate_session(bad, touch=False)
            self.assertEqual(result,
                             {'allowed': False, 'status': 'unknown',
                              'session': None})
        for bad_at in ('bad', True, math.nan, math.inf,
                       datetime(2026, 12, 22)):
            self.assert_safe_error(
                lambda value=bad_at: store.validate_session(
                    raw, at=value),
                ds.DeviceSessionValidationError, status=422)
        self.assert_safe_error(
            lambda: store.validate_session(raw, touch='yes'),
            ds.DeviceSessionValidationError, status=422)
        # Injected clock can also be an ISO string or epoch seconds.
        for clock_value in (T0.isoformat(), T0.timestamp()):
            other = self.make_store(
                now=FakeClock([clock_value]), absolute_ttl_seconds=100,
                idle_timeout_seconds=20)
            record = self.register(
                other, session_id=raw_id('d', 1), at=None)
            self.assertEqual(record['session']['created_at'], iso(T0))
        raising = self.make_store(now=lambda: (_ for _ in ()).throw(
            RuntimeError('clock failed ' + SECRET_MARKER)))
        self.assert_safe_error(
            lambda: raising.register_session(TENANT_A, USER_A1),
            ds.DeviceSessionValidationError, status=422)
        explicit = raising.register_session(
            TENANT_A, USER_A1, session_id=raw_id('e', 1), at=T0)
        self.assertEqual(explicit['session']['created_at'], iso(T0))


class RevokeAndRevokeAllTests(DeviceSessionBase):
    def test_revoke_revoke_all_idempotence_events_isolation_and_validation(self):
        store = self.make_store(now=FakeClock([T0]))
        a1 = self.register(store, session_id=raw_id('1', 1), at=T0)
        a2 = self.register(store, session_id=raw_id('2', 2), at=T0 + SECOND)
        a3 = self.register(
            store, user=USER_A2, session_id=raw_id('3', 3),
            at=T0 + 2 * SECOND)
        b1 = store.register_session(
            TENANT_B, USER_B1, session_id=raw_id('4', 4), at=T0)
        # Revoke by raw id and check metadata/event once.
        revoked = store.revoke_session(
            TENANT_A, a1['session_id'], reason='manual_logout',
            actor='synthetic-actor', at=T0 + 5 * SECOND)
        self.assertEqual(
            (revoked['status'], revoked['is_revoked'],
             revoked['revoked_at'], revoked['revoke_reason'],
             revoked['revoked_by'], revoked['revision']),
            ('revoked', True, iso(T0 + 5 * SECOND), 'manual_logout',
             'synthetic-actor', 2))
        self.assertEqual(len(store.list_events(TENANT_A)), 4)
        replay = store.revoke_session(
            TENANT_A, a1['session']['session_ref'], reason='different',
            actor='other', at=T0 + 6 * SECOND)
        self.assertEqual(replay, {**revoked,
                                  'evaluated_at': iso(T0 + 6 * SECOND)})
        self.assertEqual(len(store.list_events(TENANT_A)), 4)
        # Missing/foreign/wrong-user are indistinguishable None, no mutation.
        for kwargs in ({'tenant': TENANT_B},
                       {'tenant': TENANT_A, 'user': USER_A2}):
            self.assertIsNone(store.revoke_session(
                kwargs['tenant'], a2['session']['session_ref'],
                user_id=kwargs.get('user'), at=T0 + 7 * SECOND))
        self.assertEqual(
            store.get_session(TENANT_A, a2['session_id'],
                              at=T0 + 7 * SECOND)['status'], 'active')
        self.assertEqual(len(store.list_events(TENANT_A)), 4)
        # Revoke all for user A1 removes only remaining a2.
        bulk = store.revoke_all_sessions(
            TENANT_A, USER_A1, reason='user_revoke_all',
            actor='synthetic-admin', at=T0 + 8 * SECOND)
        self.assertEqual(set(bulk), REVOKE_ALL_KEYS)
        self.assertEqual(
            (bulk['tenant_id'], bulk['user_id'], bulk['revoked_count'],
             bulk['session_refs'], bulk['evaluated_at']),
            (TENANT_A, USER_A1, 1, [a2['session']['session_ref']],
             iso(T0 + 8 * SECOND)))
        self.assertEqual(store.get_session(
            TENANT_A, a2['session_id'], at=T0 + 8 * SECOND)['status'],
            'revoked')
        self.assertEqual(store.get_session(
            TENANT_A, a3['session_id'], at=T0 + 8 * SECOND)['status'],
            'active')
        self.assertEqual(store.get_session(
            TENANT_B, b1['session_id'], at=T0 + 8 * SECOND)['status'],
            'active')
        # Revoke all tenant A removes a3 only; repeat is zero/no events.
        events_before = len(store.list_events(TENANT_A))
        tenant_bulk = store.revoke_all_sessions(
            TENANT_A, reason='tenant_revoke_all', at=T0 + 9 * SECOND)
        self.assertEqual(tenant_bulk['revoked_count'], 1)
        self.assertEqual(tenant_bulk['session_refs'],
                         [a3['session']['session_ref']])
        self.assertEqual(store.get_session(
            TENANT_A, a3['session_id'], at=T0 + 9 * SECOND)['status'],
            'revoked')
        self.assertEqual(len(store.list_events(TENANT_A)), events_before + 1)
        repeat = store.revoke_all_sessions(TENANT_A, at=T0 + 10 * SECOND)
        self.assertEqual(repeat['revoked_count'], 0)
        self.assertEqual(repeat['session_refs'], [])
        self.assertEqual(len(store.list_events(TENANT_A)), events_before + 1)
        self.assertEqual(store.get_session(
            TENANT_B, b1['session_id'], at=T0 + 10 * SECOND)['status'],
            'active')
        events = store.list_events(TENANT_A, action='revoked')
        self.assertEqual(len(events), 3)
        self.assertEqual(events[0]['detail'], {
            'reason': 'manual_logout', 'bulk': False, 'revision': 2})
        self.assertEqual(events[1]['detail'], {
            'reason': 'user_revoke_all', 'bulk': True, 'revision': 2})
        self.assertEqual(events[2]['detail'], {
            'reason': 'tenant_revoke_all', 'bulk': True, 'revision': 2})
        for event in events:
            self.assertNotIn(a1['session_id'], json.dumps(event))
            self.assertNotIn(SECRET_MARKER, json.dumps(event))
        # Invalid reason/actor/at and pagination/filter validation.
        for bad_reason in ('', 'Manual', 'bad reason', 'x' * 65,
                           SECRET_ASSIGNMENT, 123, None):
            self.assert_safe_error(
                lambda value=bad_reason: store.revoke_session(
                    TENANT_A, a1['session_id'], reason=value),
                ds.DeviceSessionValidationError, status=422)
        for bad_at in ('bad', True, math.nan):
            self.assert_safe_error(
                lambda value=bad_at: store.revoke_all_sessions(
                    TENANT_A, at=value),
                ds.DeviceSessionValidationError, status=422)
        for kwargs in ({'action': 'unknown'}, {'limit': 0},
                       {'limit': 501}, {'offset': -1},
                       {'session_ref': 'bad-ref'}, {'user_id': 'bad user'}):
            self.assert_safe_error(
                lambda values=kwargs: store.list_events(
                    TENANT_A, **values),
                ds.DeviceSessionValidationError, status=422)
        listed = store.list_events(TENANT_A, limit=2, offset=1)
        self.assertEqual(len(listed), 2)
        self.assertEqual([item['event_id'] for item in listed], [2, 3])
        self.assertEqual(store.list_events(
            TENANT_A, session_ref=a1['session']['session_ref'],
            action='revoked')[0]['action'], 'revoked')
        self.assertEqual(store.list_history(TENANT_A),
                         store.list_events(TENANT_A))
        self.assertEqual(store.list_audit(TENANT_A),
                         store.list_events(TENANT_A))


class PersistenceTriggerConcurrencyTests(DeviceSessionBase):
    def test_triggers_tamper_secret_hygiene_concurrency_and_ast_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'private' / 'device_sessions.sqlite3'
            store = ds.PilotDeviceSessionRegistry(
                path, absolute_ttl_seconds=100, idle_timeout_seconds=20,
                now=FakeClock([T0]))
            self.addCleanup(store.close)
            created = self.register(
                store, session_id=raw_id('a', 7),
                device_label='Synthetic Tablet A', at=T0)
            store.validate_session(
                created['session_id'], tenant_id=TENANT_A,
                user_id=USER_A1, at=T0 + 5 * SECOND)
            store.revoke_session(
                TENANT_A, created['session_id'], reason='manual',
                at=T0 + 6 * SECOND)
            session_hash = hashlib.sha256(
                created['session_id'].encode()).hexdigest()
            self.assertEqual(created['session']['session_ref'],
                             'dsr_' + session_hash[:24])
            tamper = (
                ('DELETE FROM pilot_device_sessions WHERE tenant_id=?',
                 (TENANT_A,)),
                ('UPDATE pilot_device_sessions SET tenant_id=? '
                 'WHERE session_hash=?', (TENANT_B, session_hash)),
                ('UPDATE pilot_device_sessions SET user_id=? '
                 'WHERE session_hash=?', (USER_A2, session_hash)),
                ('UPDATE pilot_device_sessions SET device_label=? '
                 'WHERE session_hash=?', ('tamper', session_hash)),
                ('UPDATE pilot_device_sessions SET created_by=? '
                 'WHERE session_hash=?', ('tamper', session_hash)),
                ('UPDATE pilot_device_sessions SET expires_at=? '
                 'WHERE session_hash=?', ('2099-01-01T00:00:00.000000+00:00',
                                          session_hash)),
                ('UPDATE pilot_device_sessions SET idle_timeout_seconds=? '
                 'WHERE session_hash=?', (1.0, session_hash)),
                ('UPDATE pilot_device_sessions SET last_seen_at=? '
                 'WHERE session_hash=?', (iso(T0 - SECOND), session_hash)),
                ('UPDATE pilot_device_sessions SET revision=revision+2 '
                 'WHERE session_hash=?', (session_hash,)),
                ('UPDATE pilot_device_sessions SET revision=revision+1 '
                 'WHERE session_hash=?', (session_hash,)),
                ('UPDATE pilot_device_sessions SET revoked_at=NULL '
                 'WHERE session_hash=?', (session_hash,)),
                ('UPDATE pilot_device_session_events SET actor=? '
                 'WHERE tenant_id=?', ('tamper', TENANT_A)),
                ('DELETE FROM pilot_device_session_events WHERE tenant_id=?',
                 (TENANT_A,)),
            )
            with sqlite3.connect(path) as db:
                for sql, params in tamper:
                    with self.assertRaises(sqlite3.DatabaseError):
                        db.execute(sql, params)
                db.rollback()
                row = db.execute(
                    'SELECT status_check FROM (SELECT CASE WHEN revoked_at '
                    'IS NOT NULL THEN \'revoked\' END AS status_check '
                    'FROM pilot_device_sessions WHERE session_hash=?)',
                    (session_hash,)).fetchone()
                self.assertEqual(row[0], 'revoked')
                self.assertEqual(db.execute(
                    'SELECT COUNT(*) FROM pilot_device_sessions').fetchone()[0],
                    1)
                self.assertEqual(db.execute(
                    'SELECT COUNT(*) FROM pilot_device_session_events'
                ).fetchone()[0], 3)
            # Secret marker in rejected inputs never reaches DB bytes.
            self.assert_safe_error(
                lambda: store.register_session(
                    TENANT_A, USER_A1, device_label=SECRET_ASSIGNMENT,
                    at=T0),
                ds.DeviceSessionValidationError, status=422)
            self.assertNotIn(SECRET_MARKER.encode(), path.read_bytes())
            self.assertNotIn(created['session_id'].encode(), path.read_bytes())

        # Concurrent registrations/touches are atomic; last_seen never moves back.
        concurrent = self.make_store(
            now=FakeClock([T0]), absolute_ttl_seconds=1000,
            idle_timeout_seconds=500)
        ids = [raw_id('c', index) for index in range(1, 9)]

        def register_one(raw_id_value):
            return concurrent.register_session(
                TENANT_A, USER_A1, device_label='Synthetic Shared Device',
                session_id=raw_id_value, at=T0)['session']['session_ref']

        with ThreadPoolExecutor(max_workers=4) as pool:
            refs = list(pool.map(register_one, ids))
        self.assertEqual(len(set(refs)), 8)
        target_raw = ids[0]
        times = [T0 + timedelta(seconds=value)
                 for value in (100, 50, 80, 70, 120, 60, 90, 110)]
        with ThreadPoolExecutor(max_workers=4) as pool:
            pool.map(lambda value: concurrent.validate_session(
                target_raw, tenant_id=TENANT_A, user_id=USER_A1,
                touch=True, at=value), times)
        final = concurrent.get_session(
            TENANT_A, target_raw, at=T0 + 120 * SECOND)
        self.assertEqual(final['last_seen_at'], iso(T0 + 120 * SECOND))
        seen_events = concurrent.list_events(
            TENANT_A, session_ref=ref_for(target_raw),
            action='last_seen_updated')
        timestamps = [event['at'] for event in seen_events]
        self.assertEqual(timestamps, sorted(timestamps))
        self.assertEqual(timestamps[-1], iso(T0 + 120 * SECOND))
        self.assertEqual(len(timestamps), len(set(timestamps)))

        source = Path(ds.__file__).read_text(encoding='utf-8')
        tree = ast.parse(source)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split('.')[0]
                                for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split('.')[0])
        self.assertLessEqual(imported, {
            '__future__', 'datetime', 'hashlib', 'json', 'math', 'os',
            'pathlib', 're', 'secrets', 'sqlite3', 'threading',
            'unicodedata', 'tenant_auth'})
        for forbidden in ('urllib', 'http', 'socket', 'ssl', 'smtplib',
                          'requests', 'subprocess', 'email'):
            self.assertNotIn(forbidden, imported)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func = node.func
                name = (func.id if isinstance(func, ast.Name)
                        else func.attr if isinstance(func, ast.Attribute)
                        else '')
                self.assertNotIn(name.lower(), {
                    'urlopen', 'request', 'getaddrinfo', 'create_connection',
                    'socket', 'sendmail', 'popen', 'system', 'run', 'eval',
                    'exec'})
        with patch('socket.socket', side_effect=AssertionError(
                'no network call')), patch('urllib.request.urlopen',
                side_effect=AssertionError('no provider call')):
            check = self.make_store()
            self.register(check, session_id=raw_id('9', 1), at=T0)
            check.validate_session(
                raw_id('9', 1), tenant_id=TENANT_A, user_id=USER_A1,
                at=T0 + SECOND)
            check.revoke_all_sessions(TENANT_A, at=T0 + 2 * SECOND)


class RouteishApiShapeTests(DeviceSessionBase):
    def test_exact_public_and_event_shapes_and_no_real_device_claims(self):
        store = self.make_store(now=FakeClock([T0]))
        raw = raw_id('f', 1)
        created = store.register_session(
            TENANT_A, USER_A1, device_label='Synthetic Label Only',
            session_id=raw, at=T0)
        public = created['session']
        self.assertEqual(set(public), PUBLIC_KEYS)
        self.assertEqual(public['record_source'], 'caller_supplied_synthetic')
        self.assertIs(public['session_id_stored_hashed_only'], True)
        self.assertIs(public['raw_session_id_stored'], False)
        self.assertEqual(public['session_id_hash_algorithm'], 'sha256')
        self.assertIs(public['ip_or_geolocation_collected'], False)
        self.assertIs(public['real_device_identity_claimed'], False)
        self.assertEqual(public['external_calls'], 0)
        self.assertIn('synthetic', public['notice'].lower())
        self.assertIn('no real device', public['notice'].lower())
        json.dumps(public, sort_keys=True, allow_nan=False)
        events = store.list_events(TENANT_A)
        self.assertEqual(set(events[0]), EVENT_KEYS)
        self.assertNotIn(raw, json.dumps(public, sort_keys=True))
        self.assertNotIn(raw, json.dumps(events, sort_keys=True))
        self.assertNotIn('session_hash',
                         json.dumps(public, sort_keys=True))
        self.assertNotIn(SECRET_MARKER, json.dumps(public, sort_keys=True))


if __name__ == '__main__':
    unittest.main()
