"""Synthetic tests for tenant-scoped pilot session policy backend (A317).

Pure synthetic fixtures only: temp private SQLite files or :memory:, shared
fake clocks/explicit now values, deterministic opaque test tokens, no real
users, passwords, secrets, network, HTTP servers, sleeps or wall-clock timing.
Covers absolute expiry, sliding idle timeout, exact boundaries, per-tenant and
per-user concurrent-session caps (evict_oldest/reject), revocation lists,
tenant isolation, deterministic clock injection, no raw tokens stored/logged/
exposed by read APIs, append-only session triggers, persistence and
concurrent issuance.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
import math
from pathlib import Path
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline.pilot_session_policy import (
    PilotSessionPolicy,
    SessionCapError,
    SessionConflictError,
    SessionStorageError,
    SessionValidationError,
)

TENANT_A = 'ten_a317_alpha'
TENANT_B = 'ten_a317_beta'
TENANT_C = 'ten_a317_gamma'
TENANT_D = 'ten_a317_delta'
USER_A1 = 'usr_a317_alice'
USER_A2 = 'usr_a317_aaron'
USER_B1 = 'usr_a317_beth'
USER_SHARED = 'usr_a317_shared'


def make_token(label):
    prefix = 'SYNTHETIC_A317_RAW_TOKEN_'
    base = prefix + label
    assert len(base) <= 43 and base.isascii()
    return base + 'x' * (43 - len(base))


def make_tokens(count, label='TOK'):
    tokens = [make_token(f'{label}{index:02d}') for index in range(count)]
    assert len(set(tokens)) == count
    return tokens


class FakeClock:
    def __init__(self, now=1000.0):
        self.now = now
        self.calls = 0

    def __call__(self):
        self.calls += 1
        return self.now

    def advance(self, seconds):
        self.now += seconds


class SessionPolicyTests(unittest.TestCase):
    def make_store(self, *, path=None, clock=None, **kwargs):
        if path is None:
            temp = tempfile.TemporaryDirectory()
            self.addCleanup(temp.cleanup)
            path = Path(temp.name) / 'policy.sqlite3'
        if clock is None:
            clock = FakeClock(1000.0)
        now = kwargs.pop('now', clock)
        store = PilotSessionPolicy(str(path), now=now, **kwargs)
        self.addCleanup(store.close)
        return store, clock, Path(path)

    def test_issue_validate_expiry_and_idle_timeout_boundaries(self):
        tokens = make_tokens(4, 'BOUND')
        token_a, token_b, token_c, token_d = tokens
        clock = FakeClock(1000.0)
        store, _clock, path = self.make_store(
            clock=clock, absolute_ttl_seconds=100.0,
            idle_timeout_seconds=10.0)
        self.assertEqual(store.get_tenant_policy(TENANT_A), {
            'tenant_id': TENANT_A, 'absolute_ttl_seconds': 100.0,
            'idle_timeout_seconds': 10.0, 'max_sessions_per_tenant': None,
            'max_sessions_per_user': None, 'on_cap': 'evict_oldest'})
        issued = store.issue_session(TENANT_A, USER_A1, token=token_a)
        self.assertEqual(set(issued), {'token', 'session', 'evicted_sessions'})
        self.assertEqual(issued['token'], token_a)
        self.assertEqual(issued['evicted_sessions'], [])
        session = issued['session']
        self.assertEqual(set(session), {
            'session_id', 'tenant_id', 'user_id', 'created_at',
            'last_seen_at', 'expires_at', 'idle_timeout_seconds',
            'idle_expires_at', 'status', 'revoked_at', 'revoke_reason'})
        self.assertEqual(
            (session['tenant_id'], session['user_id'], session['created_at'],
             session['last_seen_at'], session['expires_at'],
             session['idle_timeout_seconds'], session['idle_expires_at'],
             session['status'], session['revoked_at'],
             session['revoke_reason']),
            (TENANT_A, USER_A1, 1000.0, 1000.0, 1100.0, 10.0, 1010.0,
             'active', None, None))
        self.assertRegex(session['session_id'], r'^ses_[0-9a-f]{24}$')
        # Private storage and token hashing only: raw token never stored.
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(sorted(p.name for p in path.parent.iterdir()),
                         ['policy.sqlite3'])
        self.assertNotIn(token_a.encode(), path.read_bytes())
        stored = store._db.execute(
            'SELECT token_hash, tenant_id, user_id, created_at, last_seen_at,'
            ' expires_at FROM pilot_sessions').fetchone()
        self.assertEqual(stored['token_hash'],
                         hashlib.sha256(token_a.encode()).hexdigest())
        self.assertEqual((stored['created_at'], stored['last_seen_at'],
                          stored['expires_at']), (1000.0, 1000.0, 1100.0))

        # Touch updates last_seen only on active sessions; explicit now
        # overrides the injected clock deterministically.
        touched = store.validate_session(token_a, touch=True, now=1001.0)
        self.assertEqual((touched['allowed'], touched['status']),
                         (True, 'active'))
        self.assertEqual(touched['session']['last_seen_at'], 1001.0)
        self.assertEqual(touched['session']['idle_expires_at'], 1011.0)
        self.assertEqual(clock.now, 1000.0)
        no_touch = store.validate_session(token_a, touch=False, now=1010.999)
        self.assertTrue(no_touch['allowed'])
        self.assertEqual(no_touch['session']['last_seen_at'], 1001.0)
        # Exact idle boundary rejects and never touches or revives.
        idle = store.validate_session(token_a, touch=True, now=1011.0)
        self.assertEqual((idle['allowed'], idle['status']),
                         (False, 'idle_timeout'))
        self.assertEqual(idle['session']['status'], 'idle_timeout')
        self.assertEqual(idle['session']['last_seen_at'], 1001.0)
        before_rows = [dict(row) for row in store._db.execute(
            'SELECT * FROM pilot_sessions ORDER BY token_hash')]
        for later in (1011.0, 1012.0, 1100.0, 2000.0):
            rejected = store.validate_session(token_a, touch=True, now=later)
            self.assertFalse(rejected['allowed'])
            self.assertEqual(rejected['session']['last_seen_at'], 1001.0)
        after_rows = [dict(row) for row in store._db.execute(
            'SELECT * FROM pilot_sessions ORDER BY token_hash')]
        self.assertEqual(after_rows, before_rows)
        self.assertEqual(len(after_rows), 1)
        self.assertEqual(store.list_sessions(TENANT_A, now=1011.0)[0]['status'],
                         'idle_timeout')

        # Sliding idle timeout: periodic touches reset idle deadline.
        store.issue_session(TENANT_A, USER_A1, token=token_b, now=1000.0)
        self.assertTrue(store.validate_session(
            token_b, now=1009.999)['allowed'])
        self.assertEqual(store.get_session(
            TENANT_A, store.validate_session(
                token_b, now=1009.999, touch=False)['session']['session_id'],
            now=1009.999)['last_seen_at'], 1009.999)
        touched_b = store.validate_session(token_b, now=1015.0)
        self.assertTrue(touched_b['allowed'])
        self.assertEqual(touched_b['session']['last_seen_at'], 1015.0)
        self.assertFalse(store.validate_session(
            token_b, now=1025.0)['allowed'])

        # Absolute TTL rejects at exact boundary even after recent touches.
        clock_abs = FakeClock(1000.0)
        store_abs, _, _ = self.make_store(
            clock=clock_abs, absolute_ttl_seconds=100.0,
            idle_timeout_seconds=1000.0)
        store_abs.issue_session(TENANT_A, USER_A1, token=token_c)
        at_edge = store_abs.validate_session(token_c, now=1099.999)
        self.assertTrue(at_edge['allowed'])
        self.assertEqual(at_edge['session']['last_seen_at'], 1099.999)
        at_expiry = store_abs.validate_session(token_c, now=1100.0)
        self.assertEqual((at_expiry['allowed'], at_expiry['status']),
                         (False, 'expired'))
        self.assertEqual(at_expiry['session']['last_seen_at'], 1099.999)
        for later in (1100.0, 1200.0):
            self.assertEqual(store_abs.validate_session(
                token_c, now=later)['status'], 'expired')
        fresh = store_abs.issue_session(
            TENANT_A, USER_A1, token=token_d, now=1100.0)
        self.assertEqual(fresh['session']['status'], 'active')
        self.assertEqual(store_abs.validate_session(
            token_c, now=1100.0)['status'], 'expired')
        self.assertTrue(store_abs.validate_session(
            token_d, now=1100.0)['allowed'])

        # Tenant/user filters and malformed/unknown tokens never leak state.
        for kwargs in (
                {'tenant_id': TENANT_B}, {'user_id': USER_A2},
                {'tenant_id': TENANT_B, 'user_id': USER_A2}):
            mismatch = store.validate_session(token_a, now=1001.0, **kwargs)
            self.assertEqual(mismatch, {
                'allowed': False, 'status': 'unknown', 'session': None})
        for bad_token in (
                None, '', 'short', 'x' * 42, 'x' * 44,
                ('SYNTHETIC_BAD\n' + 'x' * 40), 123, [],
                make_token('UNKNOWN')):
            result = store.validate_session(bad_token, now=1001.0)
            self.assertEqual(result, {
                'allowed': False, 'status': 'unknown', 'session': None})
        # touch=False does not update last_seen.
        issued_d = store.issue_session(
            TENANT_A, USER_A2, token=make_token('NO_TOUCH'))
        self.assertFalse(issued_d['session']['session_id'] is None)
        self.assertTrue(store.validate_session(
            make_token('NO_TOUCH'), touch=False, now=1005.0)['allowed'])
        self.assertEqual(store.validate_session(
            make_token('NO_TOUCH'), touch=False, now=1005.0)
            ['session']['last_seen_at'], 1000.0)
        touched_d = store.validate_session(
            make_token('NO_TOUCH'), touch=True, now=1006.0)
        self.assertEqual(touched_d['session']['last_seen_at'], 1006.0)

        # No raw token stored/returned/logged/repr; stdout/stderr stay empty.
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            store.validate_session(token_b, now=1015.0)
            store.list_sessions(TENANT_A, now=1015.0)
            store.list_revocations(TENANT_A, now=1015.0)
            store.get_session(TENANT_A, issued['session']['session_id'],
                              now=1015.0)
        self.assertEqual(out.getvalue() + err.getvalue(), '')
        issued_without_raw = {key: value for key, value in issued.items()
                              if key != 'token'}
        combined = '\n'.join((
            repr(store), repr(issued_without_raw), repr(touched), repr(idle),
            json.dumps(store.list_sessions(TENANT_A, now=1015.0)),
            json.dumps(store.list_revocations(TENANT_A, now=1015.0)),
            path.read_bytes().decode('latin-1')))
        for token in tokens:
            self.assertNotIn(token, combined)
        store.close()

    def test_concurrent_caps_eviction_rejection_and_policy_overrides(self):
        tokens = make_tokens(14, 'CAP')
        clock = FakeClock(1000.0)
        store, _clock, _path = self.make_store(
            clock=clock, absolute_ttl_seconds=100.0,
            idle_timeout_seconds=10.0)
        policy = store.set_tenant_policy(
            TENANT_A, absolute_ttl_seconds=100.0,
            idle_timeout_seconds=10.0, max_sessions_per_tenant=2,
            max_sessions_per_user=1, on_cap='evict_oldest')
        self.assertEqual(
            (policy['max_sessions_per_tenant'], policy['max_sessions_per_user'],
             policy['on_cap']), (2, 1, 'evict_oldest'))
        # Partial update preserves unspecified fields.
        partial = store.set_tenant_policy(TENANT_A, idle_timeout_seconds=10.0)
        self.assertEqual(partial, policy)

        s1 = store.issue_session(
            TENANT_A, USER_A1, token=tokens[0], now=1000.0)['session']
        issued2 = store.issue_session(
            TENANT_A, USER_A1, token=tokens[1], now=1001.0)
        self.assertEqual(len(issued2['evicted_sessions']), 1)
        evicted1 = issued2['evicted_sessions'][0]
        self.assertEqual(
            (evicted1['session_id'], evicted1['status'],
             evicted1['revoke_reason'], evicted1['revoked_at']),
            (s1['session_id'], 'revoked', 'evicted_user_cap', 1001.0))
        self.assertEqual(issued2['session']['status'], 'active')
        self.assertFalse(store.validate_session(
            tokens[0], now=1001.0)['allowed'])
        self.assertEqual(store.validate_session(
            tokens[0], now=1001.0)['status'], 'revoked')
        self.assertTrue(store.is_revoked(tokens[0]))
        self.assertFalse(store.is_revoked(tokens[1]))
        revocations = store.list_revocations(TENANT_A, now=1001.0)
        self.assertEqual(len(revocations), 1)
        self.assertEqual(
            (revocations[0]['session_id'], revocations[0]['revoke_reason']),
            (s1['session_id'], 'evicted_user_cap'))

        # Tenant cap applies across users (oldest active session evicted).
        issued3 = store.issue_session(
            TENANT_A, USER_A2, token=tokens[2], now=1002.0)
        self.assertEqual(issued3['evicted_sessions'], [])
        issued4 = store.issue_session(
            TENANT_A, USER_A2, token=tokens[3], now=1003.0)
        self.assertEqual(len(issued4['evicted_sessions']), 2)
        reasons = {item['session_id']: item['revoke_reason']
                   for item in issued4['evicted_sessions']}
        self.assertEqual(reasons, {
            issued2['session']['session_id']: 'evicted_tenant_cap',
            issued3['session']['session_id']: 'evicted_user_cap'})
        self.assertEqual(
            [item['status'] for item in store.list_sessions(
                TENANT_A, status='active', now=1003.0)], ['active'])
        self.assertEqual(len(store.list_revocations(TENANT_A, now=1003.0)), 3)
        self.assertEqual(
            len(store.list_revocations(
                TENANT_A, user_id=USER_A2, now=1003.0)), 1)
        self.assertTrue(store.validate_session(
            tokens[3], now=1003.0)['allowed'])

        # Reject mode: tenant-level and user-level caps create nothing.
        store.set_tenant_policy(
            TENANT_B, max_sessions_per_tenant=2, max_sessions_per_user=2,
            on_cap='reject')
        store.set_tenant_policy(
            TENANT_C, max_sessions_per_tenant=5, max_sessions_per_user=1,
            on_cap='reject')
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            b1 = store.issue_session(
                TENANT_B, USER_A1, token=tokens[4], now=1000.0)
            b2 = store.issue_session(
                TENANT_B, USER_A2, token=tokens[5], now=1001.0)
            self.assertEqual(b1['session']['status'], 'active')
            self.assertEqual(b2['session']['status'], 'active')
            with self.assertRaises(SessionCapError) as tenant_reject:
                store.issue_session(
                    TENANT_B, USER_B1, token=tokens[6], now=1002.0)
            self.assertEqual(str(tenant_reject.exception),
                             'Concurrent session limit reached')
            self.assertNotIn(tokens[6], str(tenant_reject.exception))
            with self.assertRaises(SessionCapError):
                store.issue_session(
                    TENANT_B, USER_A1, token=tokens[7], now=1002.0)
            c1 = store.issue_session(
                TENANT_C, USER_A1, token=tokens[8], now=1000.0)
            self.assertEqual(c1['session']['status'], 'active')
            with self.assertRaises(SessionCapError) as user_reject:
                store.issue_session(
                    TENANT_C, USER_A1, token=tokens[9], now=1001.0)
            self.assertEqual(str(user_reject.exception),
                             'Concurrent session limit reached')
            self.assertNotIn(tokens[9], str(user_reject.exception))
            self.assertTrue(store.issue_session(
                TENANT_C, USER_B1, token=tokens[10], now=1002.0)['session'])
        self.assertEqual(out.getvalue() + err.getvalue(), '')
        self.assertEqual(len(store.list_sessions(TENANT_B, now=1002.0)), 2)
        self.assertFalse(store.validate_session(tokens[6], now=1002.0)
                         ['allowed'])
        self.assertEqual(store.validate_session(tokens[6], now=1002.0)
                         ['status'], 'unknown')
        self.assertEqual(len(store.list_sessions(TENANT_C, now=1002.0)), 2)
        self.assertFalse(store.is_revoked(tokens[6]))
        # Tenant A sessions were untouched by tenant B/C policy/eviction.
        self.assertTrue(store.validate_session(tokens[3], now=1002.0)['allowed'])
        self.assertEqual(store.get_tenant_policy(TENANT_A)['on_cap'],
                         'evict_oldest')
        self.assertEqual(store.get_tenant_policy(TENANT_B)['on_cap'], 'reject')

        # Expired/idle sessions do not count toward caps and are not evicted.
        store.set_tenant_policy(
            TENANT_D, absolute_ttl_seconds=100.0, idle_timeout_seconds=5.0,
            max_sessions_per_tenant=1, max_sessions_per_user=1,
            on_cap='evict_oldest')
        store.issue_session(TENANT_D, USER_A1, token=tokens[11], now=1000.0)
        d2 = store.issue_session(
            TENANT_D, USER_A1, token=tokens[12], now=1005.0)
        self.assertEqual(d2['evicted_sessions'], [])
        self.assertEqual(store.validate_session(tokens[11], now=1005.0)
                         ['status'], 'idle_timeout')
        self.assertFalse(store.is_revoked(tokens[11]))
        self.assertEqual(len(store.list_sessions(TENANT_D, now=1005.0)), 2)
        self.assertEqual(len(store.list_revocations(TENANT_D, now=1005.0)), 0)
        self.assertTrue(store.validate_session(tokens[12], now=1005.0)
                        ['allowed'])

        # Duplicate explicit token conflicts atomically and rolls back any cap
        # eviction; existing session stays active and unchanged.
        store.set_tenant_policy(
            TENANT_D, absolute_ttl_seconds=100.0, idle_timeout_seconds=5.0,
            max_sessions_per_tenant=1, max_sessions_per_user=1,
            on_cap='evict_oldest')
        store.revoke_tenant_sessions(TENANT_D, now=1005.0)
        token_dup = tokens[13]
        store.issue_session(TENANT_D, USER_A1, token=token_dup, now=1006.0)
        revocations_before = len(store.list_revocations(
            TENANT_D, now=1006.0))
        with self.assertRaises(SessionConflictError) as conflict:
            store.issue_session(
                TENANT_D, USER_A1, token=token_dup, now=1007.0)
        self.assertEqual(str(conflict.exception), 'session already exists')
        self.assertNotIn(token_dup, str(conflict.exception))
        rows = store.list_sessions(TENANT_D, now=1007.0)
        self.assertEqual(
            [(row['status'], row['revoke_reason']) for row in rows
             if row['status'] == 'active'], [('active', None)])
        self.assertEqual(len(store.list_revocations(TENANT_D, now=1007.0)),
                         revocations_before)

        # Reset returns tenant to global defaults; invalid policies fail fixed.
        defaults = store.reset_tenant_policy(TENANT_A)
        self.assertEqual(
            (defaults['absolute_ttl_seconds'], defaults['idle_timeout_seconds'],
             defaults['max_sessions_per_tenant'],
             defaults['max_sessions_per_user'], defaults['on_cap']),
            (100.0, 10.0, None, None, 'evict_oldest'))
        store.set_tenant_policy(TENANT_A, max_sessions_per_user=3)
        for bad in (0, -1, math.nan, math.inf, True, '60', None):
            with self.assertRaises(SessionValidationError):
                store.set_tenant_policy(TENANT_A, absolute_ttl_seconds=bad)
            with self.assertRaises(SessionValidationError):
                store.set_tenant_policy(TENANT_A, idle_timeout_seconds=bad)
        for bad in (0, -1, True, 1.5, 100001, '2'):
            with self.assertRaises(SessionValidationError):
                store.set_tenant_policy(
                    TENANT_A, max_sessions_per_tenant=bad)
            with self.assertRaises(SessionValidationError):
                store.set_tenant_policy(
                    TENANT_A, max_sessions_per_user=bad)
        for bad in ('drop', None, 1, 'EVICT'):
            with self.assertRaises(SessionValidationError):
                store.set_tenant_policy(TENANT_A, on_cap=bad)
        # Failed updates rolled back; prior valid override remains.
        self.assertEqual(store.get_tenant_policy(TENANT_A)
                         ['max_sessions_per_user'], 3)

    def test_revocation_lists_user_tenant_filters_and_isolation(self):
        tokens = make_tokens(8, 'REV')
        (t1, t2, t3, t4, t5, t6, t7, t8) = tokens
        store, _clock, path = self.make_store(
            absolute_ttl_seconds=1000.0, idle_timeout_seconds=500.0)
        s1 = store.issue_session(
            TENANT_A, USER_A1, token=t1, now=1000.0)['session']
        s2 = store.issue_session(
            TENANT_A, USER_A1, token=t2, now=1000.0)['session']
        s3 = store.issue_session(
            TENANT_A, USER_A2, token=t3, now=1000.0)['session']
        s4 = store.issue_session(
            TENANT_B, USER_B1, token=t4, now=1000.0)['session']
        revoked1 = store.revoke_session(t1, reason='logout', now=1001.0)
        self.assertEqual(
            (revoked1['session_id'], revoked1['status'],
             revoked1['revoked_at'], revoked1['revoke_reason']),
            (s1['session_id'], 'revoked', 1001.0, 'logout'))
        replay = store.revoke_session(t1, reason='other_reason', now=1002.0)
        self.assertEqual(
            (replay['revoked_at'], replay['revoke_reason']),
            (1001.0, 'logout'))
        self.assertEqual(len(store.list_revocations(TENANT_A, now=1002.0)), 1)
        decision = store.validate_session(t1, now=1002.0)
        self.assertEqual((decision['allowed'], decision['status']),
                         (False, 'revoked'))
        self.assertTrue(store.is_revoked(t1))
        self.assertTrue(store.is_revoked(t1, tenant_id=TENANT_A))
        self.assertFalse(store.is_revoked(t1, tenant_id=TENANT_B))
        self.assertFalse(store.is_revoked(t2))
        for bad in (None, '', 'short', make_token('UNKNOWN'), 123, []):
            self.assertFalse(store.is_revoked(bad))
            self.assertIsNone(store.revoke_session(bad, now=1002.0))
            self.assertEqual(store.validate_session(bad, now=1002.0)
                             ['status'], 'unknown')
        with self.assertRaises(SessionValidationError):
            store.revoke_session(t2, reason='Bad', now=1002.0)
        with self.assertRaises(SessionValidationError):
            store.revoke_session(t2, reason='has space', now=1002.0)
        self.assertTrue(store.validate_session(t2, now=1002.0)['allowed'])

        # Session-id revocation is tenant-scoped; foreign tenant is a no-op.
        self.assertIsNone(store.revoke_session_by_id(
            TENANT_B, s2['session_id'], reason='admin', now=1003.0))
        self.assertTrue(store.validate_session(t2, now=1003.0)['allowed'])
        revoked2 = store.revoke_session_by_id(
            TENANT_A, s2['session_id'], reason='admin', now=1004.0)
        self.assertEqual((revoked2['revoke_reason'], revoked2['revoked_at']),
                         ('admin', 1004.0))
        self.assertIsNone(store.get_session(TENANT_B, s2['session_id'],
                                            now=1004.0))
        self.assertEqual(store.get_session(
            TENANT_A, s2['session_id'], now=1004.0)['status'], 'revoked')
        self.assertEqual(store.list_revocations(TENANT_B, now=1004.0), [])
        self.assertEqual(store.list_revocations('ten_missing', now=1004.0), [])

        # User revocation counts/effects only that tenant+user; same user id
        # in another tenant is isolated.
        s5 = store.issue_session(
            TENANT_A, USER_A1, token=t5, now=1005.0)['session']
        s6 = store.issue_session(
            TENANT_A, USER_A2, token=t6, now=1005.0)['session']
        s7 = store.issue_session(
            TENANT_A, USER_SHARED, token=t7, now=1005.0)['session']
        s8 = store.issue_session(
            TENANT_B, USER_SHARED, token=t8, now=1005.0)['session']
        self.assertEqual(store.revoke_user_sessions(
            TENANT_A, USER_A1, reason='password_reset', now=1006.0), 1)
        self.assertTrue(store.validate_session(t5, now=1006.0)['status'],
                        'revoked')
        self.assertTrue(store.validate_session(t6, now=1006.0)['allowed'])
        self.assertEqual(store.revoke_user_sessions(
            TENANT_A, USER_SHARED, reason='password_reset', now=1006.0), 1)
        self.assertTrue(store.validate_session(t7, now=1006.0)['status'],
                        'revoked')
        self.assertTrue(store.validate_session(t8, now=1006.0)['allowed'])
        self.assertEqual(store.revoke_user_sessions(
            TENANT_B, USER_A1, reason='user_policy', now=1006.0), 0)
        self.assertEqual(store.revoke_user_sessions(
            TENANT_A, 'usr_missing', reason='user_policy', now=1006.0), 0)
        self.assertEqual(store.revoke_tenant_sessions(
            TENANT_A, reason='tenant_policy', now=1007.0), 2)
        self.assertEqual(store.revoke_tenant_sessions(
            TENANT_A, reason='tenant_policy', now=1007.0), 0)
        self.assertTrue(store.validate_session(t3, now=1007.0)['status'],
                        'revoked')
        self.assertTrue(store.validate_session(t6, now=1007.0)['status'],
                        'revoked')
        self.assertTrue(store.validate_session(t4, now=1007.0)['allowed'])
        self.assertTrue(store.validate_session(t8, now=1007.0)['allowed'])
        revoked_t4 = store.revoke_session(t4, reason='logout', now=1008.0)
        self.assertEqual(revoked_t4['status'], 'revoked')
        self.assertTrue(store.validate_session(t8, now=1008.0)['allowed'])

        a_revocations = store.list_revocations(TENANT_A, now=1008.0)
        self.assertEqual(len(a_revocations), 6)
        self.assertEqual(
            {item['session_id'] for item in a_revocations},
            {s1['session_id'], s2['session_id'], s3['session_id'],
             s5['session_id'], s6['session_id'], s7['session_id']})
        self.assertEqual(
            [item['revoked_at'] for item in a_revocations],
            sorted([item['revoked_at'] for item in a_revocations], reverse=True))
        self.assertEqual(
            {item['session_id'] for item in store.list_revocations(
                TENANT_A, user_id=USER_A1, now=1008.0)},
            {s1['session_id'], s2['session_id'], s5['session_id']})
        self.assertEqual(
            {item['session_id'] for item in store.list_revocations(
                TENANT_A, user_id=USER_A2, now=1008.0)},
            {s3['session_id'], s6['session_id']})
        b_revocations = store.list_revocations(TENANT_B, now=1008.0)
        self.assertEqual([item['session_id'] for item in b_revocations],
                         [s4['session_id']])
        self.assertEqual(len(store.list_revocations(
            TENANT_A, limit=2, now=1008.0)), 2)
        self.assertEqual(len(store.list_revocations(
            TENANT_A, limit=2, offset=5, now=1008.0)), 1)
        self.assertEqual(store.list_sessions(
            TENANT_A, status='active', now=1008.0), [])
        self.assertEqual(len(store.list_sessions(
            TENANT_A, status='revoked', now=1008.0)), 6)
        self.assertEqual([item['session_id'] for item in store.list_sessions(
            TENANT_B, status='active', now=1008.0)], [s8['session_id']])
        self.assertEqual([item['session_id'] for item in store.list_sessions(
            TENANT_B, status='revoked', now=1008.0)], [s4['session_id']])
        with self.assertRaises(SessionValidationError):
            store.list_sessions(TENANT_A, status='bogus')
        self.assertEqual(len(store.list_sessions(TENANT_A, limit='bad',
                                                 offset=-5, now=1008.0)), 6)
        self.assertEqual(len(store.list_sessions(TENANT_A, limit=0,
                                                 offset=-5, now=1008.0)), 1)
        self.assertEqual(store.revoke_session_by_id(
            TENANT_B, 'ses_missing', now=1008.0), None)
        self.assertEqual(store.get_session(
            TENANT_A, 'ses_missing', now=1008.0), None)

        # Revocation/list/get outputs, errors and raw DB never contain tokens.
        blob = '\n'.join((
            repr(store), json.dumps(a_revocations),
            json.dumps(b_revocations),
            json.dumps(store.list_sessions(TENANT_A, now=1008.0)),
            path.read_bytes().decode('latin-1')))
        for token in tokens:
            self.assertNotIn(token, blob)

    def test_persistence_private_db_append_only_and_tamper_rejection(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path = Path(temp.name) / 'policy.sqlite3'
        clock = FakeClock(1000.0)
        tokens = make_tokens(2, 'PERSIST')
        store = PilotSessionPolicy(
            str(path), absolute_ttl_seconds=100.0,
            idle_timeout_seconds=10.0, now=clock)
        self.addCleanup(store.close)
        store.set_tenant_policy(
            TENANT_A, max_sessions_per_tenant=5,
            max_sessions_per_user=1, on_cap='evict_oldest')
        s1 = store.issue_session(
            TENANT_A, USER_A1, token=tokens[0], now=1000.0)['session']
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(sorted(p.name for p in path.parent.iterdir()),
                         ['policy.sqlite3'])
        store.close()
        store.close()  # idempotent close
        reopened = PilotSessionPolicy(
            str(path), absolute_ttl_seconds=100.0,
            idle_timeout_seconds=10.0, now=clock)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.get_tenant_policy(TENANT_A)[
            'max_sessions_per_user'], 1)
        validated = reopened.validate_session(tokens[0], now=1002.0)
        self.assertTrue(validated['allowed'])
        self.assertEqual(validated['session']['last_seen_at'], 1002.0)
        issued2 = reopened.issue_session(
            TENANT_A, USER_A1, token=tokens[1], now=1003.0)
        self.assertEqual(issued2['evicted_sessions'][0]['session_id'],
                         s1['session_id'])
        self.assertEqual(issued2['evicted_sessions'][0]['revoke_reason'],
                         'evicted_user_cap')
        reopened.close()

        final = PilotSessionPolicy(
            str(path), absolute_ttl_seconds=100.0,
            idle_timeout_seconds=10.0, now=clock)
        self.addCleanup(final.close)
        self.assertEqual(final.validate_session(tokens[0], now=1003.0)
                         ['status'], 'revoked')
        self.assertTrue(final.validate_session(tokens[1], now=1003.0)
                        ['allowed'])
        self.assertEqual(len(final.list_revocations(TENANT_A, now=1003.0)), 1)
        self.assertEqual(len(final.list_sessions(TENANT_A, now=1003.0)), 2)

        # Append-only retention and immutable fields are enforced at SQLite.
        with self.assertRaises(sqlite3.DatabaseError):
            final._db.execute('DELETE FROM pilot_sessions')
        final._db.rollback()
        row_before = dict(final._db.execute(
            'SELECT * FROM pilot_sessions WHERE session_id=?',
            (s1['session_id'],)).fetchone())
        immutable_updates = (
            ('UPDATE pilot_sessions SET token_hash=? WHERE session_id=?',
             ('f' * 64, s1['session_id'])),
            ('UPDATE pilot_sessions SET session_id=? WHERE session_id=?',
             ('ses_tampered', s1['session_id'])),
            ('UPDATE pilot_sessions SET tenant_id=? WHERE session_id=?',
             (TENANT_B, s1['session_id'])),
            ('UPDATE pilot_sessions SET user_id=? WHERE session_id=?',
             (USER_B1, s1['session_id'])),
            ('UPDATE pilot_sessions SET created_at=? WHERE session_id=?',
             (1.0, s1['session_id'])),
            ('UPDATE pilot_sessions SET expires_at=? WHERE session_id=?',
             (999999.0, s1['session_id'])),
            ('UPDATE pilot_sessions SET idle_timeout_seconds=?'
             ' WHERE session_id=?', (999999.0, s1['session_id'])),
            ('UPDATE pilot_sessions SET revoked_at=NULL WHERE session_id=?',
             (s1['session_id'],)),
            ("UPDATE pilot_sessions SET revoke_reason='changed'"
             ' WHERE session_id=?', (s1['session_id'],)),
        )
        for query, params in immutable_updates:
            with self.subTest(query=query):
                with self.assertRaises(sqlite3.DatabaseError):
                    final._db.execute(query, params)
                final._db.rollback()
        row_after = dict(final._db.execute(
            'SELECT * FROM pilot_sessions WHERE session_id=?',
            (s1['session_id'],)).fetchone())
        self.assertEqual(row_after, row_before)
        self.assertEqual(len(final.list_sessions(TENANT_A, now=1003.0)), 2)
        raw = path.read_bytes().decode('latin-1')
        self.assertEqual(sorted(p.name for p in path.parent.iterdir()),
                         ['policy.sqlite3'])
        for token in tokens:
            self.assertNotIn(token, raw)
        # Policy update persists; reset persists across another reopen.
        final.set_tenant_policy(TENANT_A, max_sessions_per_user=4)
        final.close()
        again = PilotSessionPolicy(
            str(path), absolute_ttl_seconds=100.0,
            idle_timeout_seconds=10.0, now=clock)
        self.addCleanup(again.close)
        self.assertEqual(again.get_tenant_policy(TENANT_A)[
            'max_sessions_per_user'], 4)
        reset = again.reset_tenant_policy(TENANT_A)
        self.assertEqual((reset['max_sessions_per_user'],
                          reset['idle_timeout_seconds']), (None, 10.0))
        again.close()
        defaults_again = PilotSessionPolicy(
            str(path), absolute_ttl_seconds=100.0,
            idle_timeout_seconds=10.0, now=clock)
        self.addCleanup(defaults_again.close)
        self.assertEqual(defaults_again.get_tenant_policy(TENANT_A)[
            'max_sessions_per_user'], None)

    def test_determinism_validation_no_logging_and_closed_store(self):
        def run_once():
            clock = FakeClock(2000.0)
            store = PilotSessionPolicy(
                ':memory:', absolute_ttl_seconds=30.0,
                idle_timeout_seconds=6.0, now=clock)
            try:
                store.set_tenant_policy(
                    TENANT_A, max_sessions_per_tenant=2,
                    max_sessions_per_user=1, on_cap='evict_oldest')
                t1, t2, t3 = make_tokens(3, 'DET')
                i1 = store.issue_session(TENANT_A, USER_A1, token=t1)
                clock.now = 2001.0
                i2 = store.issue_session(TENANT_A, USER_A1, token=t2)
                clock.now = 2003.0
                v1 = store.validate_session(t2)
                clock.now = 2009.0
                v_idle = store.validate_session(t2)
                revoked = store.validate_session(t1)
                i3 = store.issue_session(TENANT_A, USER_A2, token=t3)
                issued_sessions = []
                for item in (i1, i2, i3):
                    session = {k: v for k, v in item['session'].items()
                               if k != 'session_id'}
                    evicted = [
                        {k: v for k, v in row.items() if k != 'session_id'}
                        for row in item['evicted_sessions']]
                    issued_sessions.append((session, evicted))

                def strip(rows):
                    return [{k: v for k, v in row.items()
                             if k != 'session_id'} for row in rows]
                return {
                    'issued': issued_sessions,
                    'v1': (v1['allowed'], v1['status'],
                           v1['session']['last_seen_at'],
                           v1['session']['idle_expires_at']),
                    'v_idle': (v_idle['allowed'], v_idle['status']),
                    'revoked': (revoked['allowed'], revoked['status'],
                                revoked['session']['revoke_reason']),
                    'sessions': strip(store.list_sessions(
                        TENANT_A, now=2009.0)),
                    'revocations': strip(store.list_revocations(
                        TENANT_A, now=2009.0)),
                    'policy': store.get_tenant_policy(TENANT_A),
                    'clock_calls': clock.calls > 0,
                }
            finally:
                store.close()

        first = run_once()
        second = run_once()
        self.assertEqual(first, second)
        self.assertTrue(first['clock_calls'])
        self.assertEqual(first['v1'], (True, 'active', 2003.0, 2009.0))
        self.assertEqual(first['v_idle'], (False, 'idle_timeout'))
        self.assertEqual(first['revoked'], (False, 'revoked',
                                             'evicted_user_cap'))

        # Fresh defaults match existing 12h absolute policy plus 30m idle.
        defaults_store = PilotSessionPolicy(
            ':memory:', now=FakeClock(0.0))
        self.addCleanup(defaults_store.close)
        self.assertEqual(defaults_store.get_tenant_policy(TENANT_A), {
            'tenant_id': TENANT_A, 'absolute_ttl_seconds': 43200.0,
            'idle_timeout_seconds': 1800.0, 'max_sessions_per_tenant': None,
            'max_sessions_per_user': None, 'on_cap': 'evict_oldest'})

        # Constructor policy validation.
        for bad in (0, -1, math.nan, math.inf, True, '60', None):
            with self.assertRaises(SessionValidationError):
                PilotSessionPolicy(':memory:', absolute_ttl_seconds=bad)
            with self.assertRaises(SessionValidationError):
                PilotSessionPolicy(':memory:', idle_timeout_seconds=bad)
        for bad in (0, -1, True, 1.5, 100001, '2'):
            with self.assertRaises(SessionValidationError):
                PilotSessionPolicy(
                    ':memory:', max_sessions_per_tenant=bad)
            with self.assertRaises(SessionValidationError):
                PilotSessionPolicy(':memory:', max_sessions_per_user=bad)
        for bad in ('drop', None, 1, 'EVICT'):
            with self.assertRaises(SessionValidationError):
                PilotSessionPolicy(':memory:', on_cap=bad)
        with self.assertRaises(SessionValidationError):
            PilotSessionPolicy(':memory:', now='not-callable')

        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path = Path(temp.name) / 'policy.sqlite3'
        clock = FakeClock(3000.0)
        store = PilotSessionPolicy(
            str(path), absolute_ttl_seconds=100.0,
            idle_timeout_seconds=10.0, now=clock)
        self.addCleanup(store.close)
        token = make_token('VALID')
        sid = store.issue_session(TENANT_A, USER_A1, token=token)['session'][
            'session_id']
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            # Invalid identifiers are fixed errors and never echo input.
            bad_values = (None, '', ' ten', 'ten ', 'x' * 201, 'ten\n', 42, [])
            bad_non_none = tuple(value for value in bad_values
                                 if value is not None)
            for bad in bad_values:
                for call in (
                        lambda bad=bad: store.issue_session(
                            bad, USER_A1, token=make_token('BADTENANT')),
                        lambda bad=bad: store.get_tenant_policy(bad),
                        lambda bad=bad: store.set_tenant_policy(bad),
                        lambda bad=bad: store.reset_tenant_policy(bad),
                        lambda bad=bad: store.list_sessions(bad),
                        lambda bad=bad: store.list_revocations(bad),
                        lambda bad=bad: store.revoke_session_by_id(
                            bad, sid),
                        lambda bad=bad: store.revoke_user_sessions(
                            bad, USER_A1),
                        lambda bad=bad: store.revoke_tenant_sessions(bad),
                        lambda bad=bad: store.issue_session(
                            TENANT_A, bad, token=make_token('BADUSER')),
                        lambda bad=bad: store.revoke_user_sessions(
                            TENANT_A, bad)):
                    with self.assertRaises(SessionValidationError):
                        call()
            for bad in bad_non_none:
                for call in (
                        lambda bad=bad: store.is_revoked(
                            token, tenant_id=bad),
                        lambda bad=bad: store.validate_session(
                            token, tenant_id=bad),
                        lambda bad=bad: store.list_sessions(
                            TENANT_A, user_id=bad),
                        lambda bad=bad: store.list_revocations(
                            TENANT_A, user_id=bad),
                        lambda bad=bad: store.validate_session(
                            token, user_id=bad)):
                    with self.assertRaises(SessionValidationError):
                        call()
            # None for optional tenant/user filters means no filter.
            self.assertFalse(store.is_revoked(token, tenant_id=None))
            self.assertTrue(store.validate_session(
                token, tenant_id=None, touch=False)['allowed'])
            self.assertEqual(len(store.list_sessions(
                TENANT_A, user_id=None)), 1)
            self.assertEqual(len(store.list_revocations(
                TENANT_A, user_id=None)), 0)
            for bad_sid in (None, '', ' sid', 'sid ', 'x' * 65, 'sid\n', 3, []):
                with self.assertRaises(SessionValidationError):
                    store.get_session(TENANT_A, bad_sid)
                with self.assertRaises(SessionValidationError):
                    store.revoke_session_by_id(TENANT_A, bad_sid)
            # Invalid provided tokens never echo the marker.
            marker_token = 'SYNTHETIC_A317_BAD_TOKEN_MARKER\n' + 'x' * 10
            for bad_token in ('short', 'x' * 42, 'x' * 44, marker_token,
                              123, []):
                with self.assertRaises(SessionValidationError) as exc:
                    store.issue_session(
                        TENANT_A, USER_A1, token=bad_token)
                self.assertEqual(str(exc.exception), 'session token is invalid')
                self.assertNotIn('SYNTHETIC_A317_BAD_TOKEN_MARKER',
                                 str(exc.exception))
                self.assertEqual(store.validate_session(
                    bad_token), {'allowed': False, 'status': 'unknown',
                                 'session': None})
                self.assertIsNone(store.revoke_session(bad_token))
                self.assertFalse(store.is_revoked(bad_token))
            for bad_reason in ('', 'Upper', 'has space', 'x' * 65, 'a\n',
                               None, 3, []):
                with self.assertRaises(SessionValidationError) as exc:
                    store.revoke_session(
                        token, reason=bad_reason)
                self.assertNotIn('has space', str(exc.exception))
                self.assertNotIn('Upper', str(exc.exception))
            for bad_now in (math.nan, math.inf, -math.inf, True, '1000',
                            [], {}):
                with self.assertRaises(SessionStorageError) as exc:
                    store.issue_session(
                        TENANT_A, USER_A1, token=make_token('NOWBAD'),
                        now=bad_now)
                self.assertEqual(str(exc.exception), 'Session clock is invalid')
                self.assertNotIn(token, str(exc.exception))
                with self.assertRaises(SessionStorageError):
                    store.validate_session(token, now=bad_now)
                with self.assertRaises(SessionStorageError):
                    store.list_sessions(TENANT_A, now=bad_now)
                with self.assertRaises(SessionStorageError):
                    store.list_revocations(TENANT_A, now=bad_now)
        self.assertEqual(out.getvalue() + err.getvalue(), '')
        self.assertNotIn(token, repr(store))
        self.assertEqual(path.read_bytes().find(token.encode()), -1)

        # Invalid injected clock fails safely; explicit now still works.
        nan_store = PilotSessionPolicy(
            ':memory:', now=lambda: math.nan)
        self.addCleanup(nan_store.close)
        with self.assertRaises(SessionStorageError) as exc:
            nan_store.issue_session(
                TENANT_A, USER_A1, token=make_token('NAN'))
        self.assertEqual(str(exc.exception), 'Session clock is invalid')
        self.assertTrue(nan_store.issue_session(
            TENANT_A, USER_A1, token=make_token('EXPLICIT'),
            now=4000.0)['session']['status'] == 'active')
        # Rejected issue with bad now created no session.
        self.assertEqual(len(nan_store.list_sessions(
            TENANT_A, now=4000.0)), 1)

        # Closed store raises fixed storage errors and never echoes tokens.
        memory = PilotSessionPolicy(':memory:', now=FakeClock(0.0))
        memory_token = make_token('CLOSED')
        memory.issue_session(TENANT_A, USER_A1, token=memory_token)
        memory.close()
        memory.close()
        closed_calls = (
            lambda: memory.get_tenant_policy(TENANT_A),
            lambda: memory.set_tenant_policy(TENANT_A, on_cap='reject'),
            lambda: memory.reset_tenant_policy(TENANT_A),
            lambda: memory.issue_session(
                TENANT_A, USER_A1, token=make_token('CLOSED2')),
            lambda: memory.validate_session(memory_token),
            lambda: memory.get_session(TENANT_A, 'ses_missing'),
            lambda: memory.list_sessions(TENANT_A),
            lambda: memory.list_revocations(TENANT_A),
            lambda: memory.revoke_session(memory_token),
            lambda: memory.revoke_session_by_id(TENANT_A, 'ses_missing'),
            lambda: memory.revoke_user_sessions(TENANT_A, USER_A1),
            lambda: memory.revoke_tenant_sessions(TENANT_A),
            lambda: memory.is_revoked(memory_token),
        )
        for call in closed_calls:
            with self.assertRaises(SessionStorageError) as exc:
                call()
            self.assertEqual(str(exc.exception),
                             'Session policy storage unavailable')
            self.assertNotIn(memory_token, str(exc.exception))
        # Storage path errors fail safely; no token or path secret echoed.
        blocker = Path(temp.name) / 'not-a-directory'
        blocker.write_text('synthetic')
        with self.assertRaises(SessionStorageError) as exc:
            PilotSessionPolicy(str(blocker / 'policy.sqlite3'))
        self.assertEqual(str(exc.exception),
                         'Session policy storage unavailable')
        self.assertNotIn('not-a-directory', str(exc.exception))

    def test_concurrent_issue_enforces_caps_exactly(self):
        tokens_reject = make_tokens(8, 'CRJ')
        tokens_evict = make_tokens(8, 'CEV')
        temp_reject = tempfile.TemporaryDirectory()
        self.addCleanup(temp_reject.cleanup)
        reject_store = PilotSessionPolicy(
            str(Path(temp_reject.name) / 'reject.sqlite3'),
            absolute_ttl_seconds=1000.0, idle_timeout_seconds=500.0,
            max_sessions_per_tenant=2, max_sessions_per_user=2,
            on_cap='reject', now=lambda: 5000.0)
        self.addCleanup(reject_store.close)
        temp_evict = tempfile.TemporaryDirectory()
        self.addCleanup(temp_evict.cleanup)
        evict_store = PilotSessionPolicy(
            str(Path(temp_evict.name) / 'evict.sqlite3'),
            absolute_ttl_seconds=1000.0, idle_timeout_seconds=500.0,
            max_sessions_per_tenant=10, max_sessions_per_user=2,
            on_cap='evict_oldest', now=lambda: 5000.0)
        self.addCleanup(evict_store.close)

        def try_reject(token):
            try:
                return ('ok', reject_store.issue_session(
                    TENANT_A, USER_A1, token=token)['session']['status'])
            except SessionCapError as exc:
                return ('cap', str(exc))

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(try_reject, tokens_reject))
        self.assertEqual(sum(1 for kind, _ in results if kind == 'ok'), 2)
        self.assertEqual(sum(1 for kind, _ in results if kind == 'cap'), 6)
        self.assertEqual(
            {message for kind, message in results if kind == 'cap'},
            {'Concurrent session limit reached'})
        reject_sessions = reject_store.list_sessions(TENANT_A, now=5000.0)
        self.assertEqual(len(reject_sessions), 2)
        self.assertEqual({row['status'] for row in reject_sessions}, {'active'})
        self.assertEqual(reject_store.list_revocations(TENANT_A, now=5000.0), [])
        allowed_tokens = {
            token for token, (kind, _) in zip(tokens_reject, results)
            if kind == 'ok'}
        self.assertEqual(len(allowed_tokens), 2)
        for token in tokens_reject:
            decision = reject_store.validate_session(
                token, touch=False, now=5000.0)
            self.assertEqual(decision['allowed'], token in allowed_tokens)
        self.assertEqual(len(reject_store.validate_session(
            next(iter(allowed_tokens)), touch=False, now=5000.0)
            ['session']['session_id']), 28)

        def issue_evict(token):
            return evict_store.issue_session(
                TENANT_A, USER_A1, token=token, now=5000.0)['session'][
                    'status']

        with ThreadPoolExecutor(max_workers=8) as pool:
            evict_results = list(pool.map(issue_evict, tokens_evict))
        self.assertEqual(evict_results, ['active'] * 8)
        all_sessions = evict_store.list_sessions(TENANT_A, now=5000.0)
        active = [row for row in all_sessions if row['status'] == 'active']
        revoked = [row for row in all_sessions if row['status'] == 'revoked']
        self.assertEqual(len(active), 2)
        self.assertEqual(len(revoked), 6)
        self.assertEqual({row['revoke_reason'] for row in revoked},
                         {'evicted_user_cap'})
        self.assertEqual(len(evict_store.list_revocations(
            TENANT_A, now=5000.0)), 6)
        self.assertEqual(len(all_sessions), 8)
        # No raw tokens are stored/exposed in the concurrent paths.
        for store, tokens in ((reject_store, tokens_reject),
                              (evict_store, tokens_evict)):
            serialized = json.dumps({
                'sessions': store.list_sessions(TENANT_A, now=5000.0),
                'revocations': store.list_revocations(TENANT_A, now=5000.0),
                'policy': store.get_tenant_policy(TENANT_A),
            })
            for token in tokens:
                self.assertNotIn(token, serialized)


if __name__ == '__main__':
    unittest.main()
