"""A439 deterministic synthetic tests for tenant invite backend.

Temp SQLite/in-memory fixtures and injected clocks only; no real users,
emails, mail transport, customers, prices, network, provider, deployment or
package calls. Covers admin-created role invites, raw token returned once and
stored SHA-256-hashed only, exact 7-day expiry via injected clock/explicit
aware UTC at, resend token rotation and expiry extension, revoke, atomic
exactly-once accept, verify read-only, strict tenant isolation, list/filter/
pagination/summary/history, append-only triggers, private persistence/perms,
bounded concurrency, fixed secret-free errors and no-plaintext/no-email honesty.
"""
import ast
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
from pathlib import Path
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline import pilot_invites as invites

BASE = datetime(2026, 12, 22, 0, 0, 0, tzinfo=timezone.utc)
SECOND = timedelta(seconds=1)
HOUR = timedelta(hours=1)
DAY = timedelta(days=1)
TTL = timedelta(days=7)
MICRO = timedelta(microseconds=1)
SECRET_MARKER = 'SYNTHETIC-A439-SECRET-MARKER-73'
PII_MARKER = 'synthetic.person@example.invalid'
TENANT_A = 'tenant_alpha'
TENANT_B = 'tenant_beta'
TENANT_C = 'tenant_gamma'
INV_A = 'inv_' + 'a' * 24
INV_B = 'inv_' + 'b' * 24


def token_for(index):
    return 'ati_' + f'{index:024x}' + '.' + 'A' * 42 + 'B'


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


class DeterministicTokens:
    def __init__(self, values=None):
        self._values = list(values) if values is not None else None
        self._index = 0

    def __call__(self):
        if self._values is not None:
            value = self._values[self._index]
            self._index += 1
            return value
        value = token_for(self._index)
        self._index += 1
        return value


def iso(instant):
    return instant.isoformat(timespec='microseconds')


INVITE_KEYS = {
    'invite_id', 'tenant_id', 'role', 'status', 'is_active', 'is_expired',
    'is_accepted', 'is_revoked', 'expires_at', 'created_at', 'created_by',
    'updated_at', 'updated_by', 'accepted_at', 'accepted_by', 'revoked_at',
    'revoked_by', 'resend_count', 'last_resent_at', 'evaluated_at',
    'revision', 'token_plaintext_stored', 'token_hash_algorithm',
    'email_sent', 'external_calls',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'invite_id', 'action', 'actor', 'at', 'detail',
}


class ConstructorStorageTests(unittest.TestCase):
    def test_constants_constructor_private_storage_aliases_bounds(self):
        self.assertEqual(invites.INVITES_TABLE, 'pilot_invites')
        self.assertEqual(invites.EVENTS_TABLE, 'pilot_invite_events')
        self.assertEqual(invites.INVITE_ID_PREFIX, 'inv_')
        self.assertEqual(invites.INVITE_ID_PATTERN, r'^inv_[0-9a-f]{24}$')
        self.assertEqual(invites.TOKEN_PREFIX, 'ati_')
        self.assertEqual(invites.INVITE_ROLES, ('admin', 'member'))
        self.assertEqual(invites.INVITE_STATUSES,
                         ('active', 'expired', 'accepted', 'revoked'))
        self.assertEqual(invites.EVENT_ACTIONS,
                         ('created', 'resent', 'revoked', 'accepted'))
        self.assertEqual(invites.INVITE_TOKEN_TTL_DAYS, 7)
        self.assertEqual(invites.INVITE_TOKEN_TTL_SECONDS, 604800)
        self.assertEqual(invites.TOKEN_HASH_ALGORITHM, 'sha256')
        self.assertEqual(invites.DEFAULT_MAX_INVITES_PER_TENANT, 5000)
        self.assertEqual(invites.HARD_MAX_INVITES_PER_TENANT, 20000)
        self.assertEqual(invites.MAX_LIST_LIMIT, 500)
        self.assertEqual(invites.MAX_LIST_OFFSET, 100000)
        self.assertEqual(invites.REDACTED, '[REDACTED]')
        self.assertEqual(invites.INVALID_TOKEN_MESSAGE,
                         'Invalid or expired invite')
        self.assertIs(invites.TenantInviteRegistry,
                      invites.PilotInviteRegistry)
        self.assertIs(invites.PilotInviteStore,
                      invites.PilotInviteRegistry)
        self.assertIs(invites.TenantInviteStore,
                      invites.PilotInviteRegistry)
        self.assertEqual(invites.TenantInviteValidationError.status, 422)
        self.assertEqual(invites.TenantInviteAuthorizationError.status, 403)
        self.assertEqual(invites.TenantInviteTokenError.status, 401)
        self.assertEqual(invites.TenantInviteStorageError.status, 503)

        for bad_now in (42, 'clock', []):
            with self.assertRaises(
                    invites.TenantInviteValidationError):
                invites.PilotInviteRegistry(':memory:', now=bad_now)
        for kw in ('id_generator', 'token_generator'):
            for bad_gen in (42, 'ids', []):
                with self.assertRaises(
                        invites.TenantInviteValidationError):
                    invites.PilotInviteRegistry(
                        ':memory:', **{kw: bad_gen})
        for bad_max in (None, 0, -1, True, 1.5, '2', 20001):
            with self.assertRaises(
                    invites.TenantInviteValidationError) as caught:
                invites.PilotInviteRegistry(
                    ':memory:', max_invites_per_tenant=bad_max)
            self.assertIn('max_invites_per_tenant', str(caught.exception))

        limited = invites.PilotInviteRegistry(
            ':memory:', now=FakeClock(BASE), max_invites_per_tenant=1,
            id_generator=DeterministicIds(),
            token_generator=DeterministicTokens())
        self.addCleanup(limited.close)
        first = limited.create_invite(TENANT_A, role='member')
        self.assertEqual(first['invite']['invite_id'], 'inv_' + '0' * 24)
        self.assertEqual(first['invite_token'], token_for(0))
        with self.assertRaises(invites.TenantInviteLimitError) as caught:
            limited.create_invite(TENANT_A, role='member')
        self.assertEqual(
            str(caught.exception), 'Invite limit reached for this tenant')
        other = limited.create_invite(TENANT_B, role='admin')
        self.assertEqual(other['invite']['tenant_id'], TENANT_B)
        self.assertEqual(len(limited.list_events(TENANT_A)), 1)

        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            real = root / 'real.sqlite3'
            real.write_bytes(b'')
            link = root / 'link.sqlite3'
            link.symlink_to(real)
            for bad_path in (root, link, '', None, 123):
                with self.assertRaises(
                        invites.TenantInviteStorageError) as caught:
                    invites.PilotInviteRegistry(bad_path)
                self.assertEqual(
                    str(caught.exception),
                    'Invite registry storage unavailable')

        with invites.PilotInviteRegistry(
                ':memory:', now=FakeClock(BASE),
                id_generator=DeterministicIds(),
                token_generator=DeterministicTokens()) as store:
            created = store.create_invite(TENANT_A, role='member')
            self.assertEqual(created['invite']['invite_id'],
                             'inv_' + '0' * 24)
            self.assertEqual(created['invite_token'], token_for(0))
            self.assertEqual(store.get_invite(
                TENANT_A, created['invite']['invite_id']),
                created['invite'])
        store.close()
        store.close()
        with self.assertRaises(invites.TenantInviteStorageError) as caught:
            store.list_invites(TENANT_A)
        self.assertEqual(str(caught.exception),
                         'Invite registry storage unavailable')

        bad_id_output = invites.PilotInviteRegistry(
            ':memory:', now=FakeClock(BASE),
            id_generator=lambda prefix: 'bad_' + '0' * 24,
            token_generator=DeterministicTokens())
        self.addCleanup(bad_id_output.close)
        with self.assertRaises(invites.TenantInviteValidationError) as caught:
            bad_id_output.create_invite(TENANT_A, role='member')
        self.assertEqual(str(caught.exception),
                         'Invite id generator is invalid')
        self.assertEqual(bad_id_output.list_invites(TENANT_A)['items'], [])
        self.assertEqual(bad_id_output.list_events(TENANT_A), [])

        bad_token_output = invites.PilotInviteRegistry(
            ':memory:', now=FakeClock(BASE),
            id_generator=DeterministicIds(),
            token_generator=lambda: 'not-a-valid-token')
        self.addCleanup(bad_token_output.close)
        with self.assertRaises(invites.TenantInviteValidationError) as caught:
            bad_token_output.create_invite(TENANT_A, role='member')
        self.assertEqual(str(caught.exception),
                         'Invite token generator is invalid')
        self.assertEqual(bad_token_output.list_invites(TENANT_A)['items'], [])

        def raising_generator():
            raise RuntimeError('token generator failed ' + SECRET_MARKER)

        raising = invites.PilotInviteRegistry(
            ':memory:', now=FakeClock(BASE),
            id_generator=DeterministicIds(),
            token_generator=raising_generator)
        self.addCleanup(raising.close)
        with self.assertRaises(invites.TenantInviteValidationError) as caught:
            raising.create_invite(TENANT_A, role='member')
        self.assertEqual(str(caught.exception),
                         'Invite token generator is invalid')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(raising.list_events(TENANT_A), [])

        # Colliding token generator retries existing hash then succeeds.
        tokens = DeterministicTokens([token_for(0), token_for(0), token_for(1)])
        retry = invites.PilotInviteRegistry(
            ':memory:', now=FakeClock(BASE), id_generator=DeterministicIds(),
            token_generator=tokens)
        self.addCleanup(retry.close)
        one = retry.create_invite(TENANT_A, role='member')
        two = retry.create_invite(TENANT_A, role='admin')
        self.assertEqual(one['invite_token'], token_for(0))
        self.assertEqual(two['invite_token'], token_for(1))

        exhausted = invites.PilotInviteRegistry(
            ':memory:', now=FakeClock(BASE), id_generator=DeterministicIds(),
            token_generator=lambda: token_for(0))
        self.addCleanup(exhausted.close)
        exhausted.create_invite(TENANT_A, role='member')
        with self.assertRaises(invites.TenantInviteStorageError) as caught:
            exhausted.create_invite(TENANT_A, role='admin')
        self.assertEqual(str(caught.exception),
                         'Could not allocate invite token')
        self.assertEqual(len(exhausted.list_invites(TENANT_A)['items']), 1)
        self.assertEqual(len(exhausted.list_events(TENANT_A)), 1)


class CreateValidationTests(unittest.TestCase):
    def test_create_keys_labels_admin_auth_token_hash_and_validation(self):
        store = invites.PilotInviteRegistry(
            ':memory:', now=FakeClock(BASE), id_generator=DeterministicIds(),
            token_generator=DeterministicTokens())
        self.addCleanup(store.close)
        created = store.create_invite(
            TENANT_A, role='member', actor='  ops-admin  ')
        self.assertEqual(set(created), {'invite_token', 'invite'})
        self.assertEqual(set(created['invite']), INVITE_KEYS)
        raw = created['invite_token']
        self.assertEqual(raw, token_for(0))
        public = created['invite']
        self.assertEqual(public['invite_id'], 'inv_' + '0' * 24)
        self.assertEqual(public['tenant_id'], TENANT_A)
        self.assertEqual(public['role'], 'member')
        self.assertEqual(public['status'], 'active')
        self.assertIs(public['is_active'], True)
        self.assertIs(public['is_expired'], False)
        self.assertIs(public['is_accepted'], False)
        self.assertIs(public['is_revoked'], False)
        self.assertEqual(public['created_at'], iso(BASE))
        self.assertEqual(public['expires_at'], iso(BASE + TTL))
        self.assertEqual(public['evaluated_at'], iso(BASE))
        self.assertEqual(public['created_by'], 'ops-admin')
        self.assertEqual(public['updated_at'], iso(BASE))
        self.assertEqual(public['updated_by'], 'ops-admin')
        self.assertIsNone(public['accepted_at'])
        self.assertIsNone(public['accepted_by'])
        self.assertIsNone(public['revoked_at'])
        self.assertIsNone(public['revoked_by'])
        self.assertEqual(public['resend_count'], 0)
        self.assertIsNone(public['last_resent_at'])
        self.assertEqual(public['revision'], 1)
        self.assertIs(public['token_plaintext_stored'], False)
        self.assertEqual(public['token_hash_algorithm'], 'sha256')
        self.assertIs(public['email_sent'], False)
        self.assertEqual(public['external_calls'], 0)
        self.assertNotIn('token', public)
        self.assertNotIn('token_hash', public)
        self.assertNotIn(raw, json.dumps(public, sort_keys=True))
        self.assertEqual(
            invites.hash_invite_token(raw),
            hashlib.sha256(raw.encode('ascii')).hexdigest())
        row = store._db.execute(
            'SELECT token_hash FROM pilot_invites WHERE invite_id=?',
            (public['invite_id'],)).fetchone()
        self.assertEqual(row['token_hash'],
                         hashlib.sha256(raw.encode('ascii')).hexdigest())
        events = store.list_events(TENANT_A, limit=500)
        self.assertEqual(len(events), 1)
        self.assertEqual(set(events[0]), EVENT_KEYS)
        self.assertEqual(events[0]['action'], 'created')
        self.assertEqual(events[0]['detail'], {
            'role': 'member',
            'expires_at': iso(BASE + TTL),
            'ttl_days': 7,
            'revision': 1,
        })
        self.assertNotIn(raw, json.dumps(events, sort_keys=True))
        self.assertNotIn(row['token_hash'], json.dumps(events, sort_keys=True))

        admin_invite = store.create_invite(
            TENANT_A, role='admin', at=BASE + SECOND)
        self.assertEqual(admin_invite['invite']['role'], 'admin')
        self.assertEqual(admin_invite['invite']['created_at'],
                         iso(BASE + SECOND))
        self.assertEqual(admin_invite['invite']['expires_at'],
                         iso(BASE + SECOND + TTL))
        self.assertEqual(admin_invite['invite']['expires_at'],
                         iso(BASE + SECOND + TTL))

        for bad_actor_role in ('member', 'owner', '', None, 123,
                               ['admin']):
            with self.assertRaises(
                    invites.TenantInviteError) as caught:
                store.create_invite(
                    TENANT_A, role='member', actor_role=bad_actor_role)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        with self.assertRaises(invites.TenantInviteAuthorizationError) as caught:
            store.create_invite(
                TENANT_A, role='member', actor_role='member')
        self.assertEqual(str(caught.exception), 'Admin role is required')
        self.assertEqual(caught.exception.status, 403)
        with self.assertRaises(invites.TenantInviteValidationError) as caught:
            store.create_invite(
                TENANT_A, role='member', actor_role='owner')
        self.assertEqual(str(caught.exception),
                         'actor_role must be one of: admin, member')

        for bad_tenant in (None, 123, '', ' tenant', 'tenant ', 'a b',
                           'a\tb', 't' * 201, ['tenant'],
                           'token=' + SECRET_MARKER):
            with self.assertRaises(
                    invites.TenantInviteValidationError) as caught:
                store.create_invite(bad_tenant, role='member')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_role in (None, 123, '', 'owner', 'Admin', 'MEMBER', []):
            with self.assertRaises(
                    invites.TenantInviteValidationError) as caught:
                store.create_invite(TENANT_A, role=bad_role)
            self.assertEqual(str(caught.exception),
                             'role must be one of: admin, member')

        for bad_actor in ('', '   ', 'bad\x00actor', 123, ['ops'],
                          'a' * 255, '\ud800'):
            with self.assertRaises(
                    invites.TenantInviteValidationError) as caught:
                store.create_invite(
                    TENANT_A, role='member', actor=bad_actor)
            self.assertEqual(str(caught.exception), 'actor is invalid')
        redacted = store.create_invite(
            TENANT_A, role='member', actor='token=' + SECRET_MARKER)
        self.assertEqual(redacted['invite']['created_by'], invites.REDACTED)
        self.assertEqual(redacted['invite']['updated_by'], invites.REDACTED)
        self.assertNotIn(SECRET_MARKER, json.dumps(
            store.list_invites(TENANT_A)['items'], sort_keys=True))
        pii_actor = store.create_invite(
            TENANT_A, role='member', actor=PII_MARKER)
        self.assertEqual(pii_actor['invite']['created_by'], invites.REDACTED)
        self.assertNotIn(PII_MARKER, json.dumps(
            store.list_invites(TENANT_A)['items'], sort_keys=True))

        for extra in (
                {'email': PII_MARKER}, {'send_email': True},
                {'mail_transport': 'synthetic'}, {'price': 10},
                {'customer': SECRET_MARKER}, {'token': SECRET_MARKER},
                {'password': SECRET_MARKER}, {'notes': 'Synthetic note'}):
            with self.assertRaises(
                    invites.TenantInviteValidationError) as caught:
                store.create_invite(
                    TENANT_A, role='member', **extra)
            self.assertEqual(str(caught.exception),
                             'Unsupported fields are not accepted')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            self.assertNotIn(PII_MARKER, str(caught.exception))

        for bad_id in ('', 'inv_', 'inv_123', 'INV_' + 'a' * 24,
                       'pmt_' + 'a' * 24, 'inv_' + 'G' * 24,
                       'inv_' + 'a' * 25, 123, [], '\ud800'):
            with self.assertRaises(
                    invites.TenantInviteValidationError) as caught:
                store.create_invite(
                    TENANT_A, role='member', invite_id=bad_id)
            self.assertEqual(str(caught.exception), 'invite_id is invalid')

        explicit = store.create_invite(
            TENANT_A, role='admin', invite_id=INV_A)
        self.assertEqual(explicit['invite']['invite_id'], INV_A)
        with self.assertRaises(invites.TenantInviteConflictError) as caught:
            store.create_invite(TENANT_A, role='admin', invite_id=INV_A)
        self.assertEqual(str(caught.exception), 'Invite already exists')
        tenant_b = store.create_invite(
            TENANT_B, role='admin', invite_id=INV_A)
        self.assertEqual(tenant_b['invite']['tenant_id'], TENANT_B)
        self.assertEqual(tenant_b['invite']['invite_id'], INV_A)
        self.assertEqual(store.get_invite(TENANT_B, INV_A)['invite_id'],
                         INV_A)
        tenant_a_matches = [
            item for item in store.list_invites(TENANT_A)['items']
            if item['invite_id'] == INV_A]
        self.assertEqual(len(tenant_a_matches), 1)
        self.assertEqual(tenant_a_matches[0]['tenant_id'], TENANT_A)
        self.assertEqual(
            [item['tenant_id'] for item in store.list_invites(
                TENANT_B)['items']], [TENANT_B])


class ExpiryLifecycleTests(unittest.TestCase):
    def test_expiry_exact_boundary_clock_explicit_at_verify_and_errors(self):
        clock = FakeClock(BASE)
        store = invites.PilotInviteRegistry(
            ':memory:', now=clock, id_generator=DeterministicIds(),
            token_generator=DeterministicTokens())
        self.addCleanup(store.close)
        created = store.create_invite(TENANT_A, role='member')
        raw = created['invite_token']
        eid = created['invite']['invite_id']
        self.assertEqual(created['invite']['expires_at'], iso(BASE + TTL))

        clock.value = BASE + TTL - MICRO
        just_before = store.get_invite(TENANT_A, eid)
        self.assertEqual(just_before['status'], 'active')
        self.assertIs(just_before['is_active'], True)
        self.assertIs(just_before['is_expired'], False)
        verified = store.verify_invite(raw)
        self.assertEqual(verified['status'], 'active')
        self.assertEqual(verified['evaluated_at'], iso(BASE + TTL - MICRO))
        # verify is read-only and does not consume.
        self.assertEqual(store.get_invite(TENANT_A, eid)['status'], 'active')

        clock.value = BASE + TTL
        exact = store.get_invite(TENANT_A, eid)
        self.assertEqual(exact['status'], 'expired')
        self.assertIs(exact['is_expired'], True)
        self.assertIs(exact['is_active'], False)
        with self.assertRaises(invites.TenantInviteTokenError) as caught:
            store.verify_invite(raw)
        self.assertEqual(str(caught.exception),
                         'Invalid or expired invite')
        self.assertNotIn(raw, str(caught.exception))
        with self.assertRaises(invites.TenantInviteTokenError) as caught:
            store.accept_invite(raw)
        self.assertEqual(str(caught.exception),
                         'Invalid or expired invite')
        self.assertNotIn(raw, str(caught.exception))
        self.assertEqual(store.get_invite(TENANT_A, eid)['revision'], 1)
        self.assertEqual(store.list_events(TENANT_A)[-1]['action'], 'created')

        # Explicit aware at overrides clock/timezone and evaluates same flags.
        plus8 = timezone(timedelta(hours=8))
        override = store.get_invite(
            TENANT_A, eid,
            at=(BASE + TTL - MICRO).astimezone(plus8))
        self.assertEqual(override['status'], 'active')
        expired_at = store.list_invites(
            TENANT_A, status='expired',
            at=(BASE + TTL).astimezone(plus8))
        self.assertEqual(expired_at['count'], 1)
        self.assertEqual(expired_at['evaluated_at'], iso(BASE + TTL))

        for bad_at in ('bad', datetime(2026, 12, 22), True, [],
                       SECRET_MARKER, '2026-12-22T00:00:00', 'x' * 100):
            with self.assertRaises(
                    invites.TenantInviteValidationError) as caught:
                store.get_invite(TENANT_A, eid, at=bad_at)
            self.assertEqual(str(caught.exception),
                             'at must be a timezone-aware timestamp')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_clock in (math.nan, math.inf, -math.inf, True, False,
                          '1000', None, [], datetime(2026, 12, 22)):
            bad_store = invites.PilotInviteRegistry(
                ':memory:', now=FakeClock(bad_clock),
                id_generator=DeterministicIds(),
                token_generator=DeterministicTokens())
            self.addCleanup(bad_store.close)
            with self.assertRaises(
                    invites.TenantInviteValidationError) as caught:
                bad_store.create_invite(TENANT_A, role='member')
            self.assertEqual(str(caught.exception),
                             'Invite registry clock is invalid')
            self.assertEqual(
                bad_store.list_invites(TENANT_A, at=BASE)['items'], [])
            with self.assertRaises(
                    invites.TenantInviteValidationError) as caught:
                bad_store.list_invites(TENANT_A)
            self.assertEqual(str(caught.exception),
                             'Invite registry clock is invalid')
            self.assertEqual(bad_store.list_events(TENANT_A), [])

        def raising_clock():
            raise RuntimeError('clock failed ' + SECRET_MARKER)

        raising = invites.PilotInviteRegistry(
            ':memory:', now=raising_clock)
        self.addCleanup(raising.close)
        with self.assertRaises(invites.TenantInviteValidationError) as caught:
            raising.create_invite(TENANT_A, role='member')
        self.assertEqual(str(caught.exception),
                         'Invite registry clock is invalid')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))

        # Resend after expiry reactivates with new token and 7-day expiry.
        clock.value = BASE + TTL + 5 * SECOND
        resent = store.resend_invite(TENANT_A, eid, actor='ops')
        new_token = resent['invite_token']
        self.assertNotEqual(new_token, raw)
        self.assertEqual(new_token, token_for(1))
        self.assertEqual(resent['invite']['status'], 'active')
        self.assertEqual(resent['invite']['resend_count'], 1)
        self.assertEqual(resent['invite']['expires_at'],
                         iso(BASE + TTL + 5 * SECOND + TTL))
        self.assertEqual(resent['invite']['last_resent_at'],
                         iso(BASE + TTL + 5 * SECOND))
        with self.assertRaises(invites.TenantInviteTokenError):
            store.verify_invite(raw)
        self.assertEqual(store.verify_invite(new_token)['invite_id'], eid)

    def test_resend_revoke_accept_exactly_once_atomic_and_events(self):
        clock = FakeClock(BASE)
        store = invites.PilotInviteRegistry(
            ':memory:', now=clock, id_generator=DeterministicIds(),
            token_generator=DeterministicTokens())
        self.addCleanup(store.close)
        created = store.create_invite(
            TENANT_A, role='admin', actor='admin-one')
        eid = created['invite']['invite_id']
        token1 = created['invite_token']
        clock.value = BASE + HOUR
        resent = store.resend_invite(
            TENANT_A, eid, actor='admin-two')
        token2 = resent['invite_token']
        self.assertEqual(token2, token_for(1))
        self.assertEqual(resent['invite']['role'], 'admin')
        self.assertEqual(resent['invite']['resend_count'], 1)
        self.assertEqual(resent['invite']['revision'], 2)
        self.assertEqual(resent['invite']['expires_at'], iso(BASE + HOUR + TTL))
        self.assertEqual(resent['invite']['updated_by'], 'admin-two')
        with self.assertRaises(invites.TenantInviteTokenError):
            store.accept_invite(token1, actor='acceptor')
        self.assertEqual(store.list_events(TENANT_A)[-1]['action'], 'resent')
        rotated = store.rotate_invite_token(TENANT_A, eid, actor='admin-three')
        token3 = rotated['invite_token']
        self.assertEqual(token3, token_for(2))
        self.assertEqual(rotated['invite']['resend_count'], 2)
        self.assertEqual(rotated['invite']['revision'], 3)

        clock.value = BASE + 2 * HOUR
        accepted = store.accept_invite(
            token3, actor='token=' + SECRET_MARKER)
        self.assertEqual(accepted['status'], 'accepted')
        self.assertIs(accepted['is_accepted'], True)
        self.assertIs(accepted['is_active'], False)
        self.assertEqual(accepted['accepted_at'], iso(BASE + 2 * HOUR))
        self.assertEqual(accepted['accepted_by'], invites.REDACTED)
        self.assertEqual(accepted['revision'], 4)
        self.assertEqual(accepted['updated_at'], iso(BASE + 2 * HOUR))
        self.assertEqual(accepted['updated_by'], invites.REDACTED)
        self.assertEqual(accepted['role'], 'admin')
        for _attempt in range(2):
            with self.assertRaises(invites.TenantInviteTokenError) as caught:
                store.accept_invite(token3, actor='replayer')
            self.assertEqual(str(caught.exception),
                             'Invalid or expired invite')
            self.assertNotIn(token3, str(caught.exception))
        with self.assertRaises(invites.TenantInviteTokenError):
            store.verify_invite(token3)
        with self.assertRaises(invites.TenantInviteStateError) as caught:
            store.resend_invite(TENANT_A, eid, actor='admin-four')
        self.assertEqual(str(caught.exception),
                         'Accepted invite cannot be resent')
        with self.assertRaises(invites.TenantInviteStateError) as caught:
            store.revoke_invite(TENANT_A, eid, actor='admin-four')
        self.assertEqual(str(caught.exception),
                         'Accepted invite cannot be revoked')
        self.assertEqual(store.get_invite(TENANT_A, eid), accepted)

        # Revoke path, idempotent repeat, resend/accept refusal, events.
        clock.value = BASE + 3 * HOUR
        second = store.create_invite(TENANT_A, role='member')
        second_token = second['invite_token']
        second_id = second['invite']['invite_id']
        self.assertEqual(second_token, token_for(3))
        clock.value = BASE + 4 * HOUR
        revoked = store.revoke_invite(
            TENANT_A, second_id, actor='revoke-admin')
        self.assertEqual(revoked['status'], 'revoked')
        self.assertIs(revoked['is_revoked'], True)
        self.assertEqual(revoked['revoked_at'], iso(BASE + 4 * HOUR))
        self.assertEqual(revoked['revoked_by'], 'revoke-admin')
        self.assertEqual(revoked['revision'], 2)
        events_before_repeat = store.list_events(TENANT_A, limit=500)
        clock.value = BASE + 5 * HOUR
        repeated = store.revoke_invite(
            TENANT_A, second_id, actor='other-admin')
        self.assertEqual(repeated['status'], 'revoked')
        self.assertEqual(repeated['revision'], 2)
        self.assertEqual(repeated['revoked_at'], iso(BASE + 4 * HOUR))
        self.assertEqual(repeated['revoked_by'], 'revoke-admin')
        self.assertEqual(repeated['evaluated_at'], iso(BASE + 5 * HOUR))
        self.assertEqual(store.list_events(TENANT_A, limit=500),
                         events_before_repeat)
        with self.assertRaises(invites.TenantInviteStateError) as caught:
            store.resend_invite(TENANT_A, second_id)
        self.assertEqual(str(caught.exception),
                         'Revoked invite cannot be resent')
        with self.assertRaises(invites.TenantInviteTokenError):
            store.accept_invite(second_token)
        with self.assertRaises(invites.TenantInviteTokenError):
            store.verify_invite(second_token)

        events = store.list_events(TENANT_A, limit=500)
        self.assertEqual(
            [row['action'] for row in events],
            ['created', 'resent', 'resent', 'accepted',
             'created', 'revoked'])
        self.assertEqual(events[1]['detail'], {
            'resend_count': 1,
            'expires_at': iso(BASE + HOUR + TTL),
            'revision': 2,
        })
        self.assertEqual(events[3]['detail'], {
            'role': 'admin',
            'revision': 4,
        })
        self.assertEqual(events[5]['detail'], {
            'revoked_by': 'revoke-admin',
            'revision': 2,
        })
        serialized = json.dumps(events, sort_keys=True)
        for token in (token1, token2, token3, second_token):
            self.assertNotIn(token, serialized)
            self.assertNotIn(token, json.dumps(
                store.list_invites(TENANT_A, limit=500), sort_keys=True))

        # Validation / authorization / not-found errors never echo tokens.
        for token in ('bad', 'ati_' + '0' * 24 + '.short',
                      token_for(999), 123, None, [],
                      token3 + 'x'):
            with self.assertRaises(invites.TenantInviteTokenError) as caught:
                store.accept_invite(token)
            self.assertEqual(str(caught.exception),
                             'Invalid or expired invite')
            self.assertNotIn(str(token), str(caught.exception))
            with self.assertRaises(invites.TenantInviteTokenError) as caught:
                store.verify_invite(token)
            self.assertEqual(str(caught.exception),
                             'Invalid or expired invite')
        with self.assertRaises(invites.TenantInviteAuthorizationError) as caught:
            store.resend_invite(
                TENANT_A, second_id, actor_role='member')
        self.assertEqual(str(caught.exception), 'Admin role is required')
        with self.assertRaises(invites.TenantInviteAuthorizationError) as caught:
            store.revoke_invite(
                TENANT_A, second_id, actor_role='member')
        self.assertEqual(str(caught.exception), 'Admin role is required')
        with self.assertRaises(invites.TenantInviteNotFoundError) as caught:
            store.resend_invite(TENANT_A, INV_B)
        self.assertEqual(str(caught.exception), 'Invite not found')
        with self.assertRaises(invites.TenantInviteNotFoundError) as caught:
            store.revoke_invite(TENANT_B, second_id)
        self.assertEqual(str(caught.exception), 'Invite not found')
        with self.assertRaises(invites.TenantInviteValidationError) as caught:
            store.resend_invite(TENANT_A, 'bad')
        self.assertEqual(str(caught.exception), 'invite_id is invalid')

        # Concurrent accepts of one active token: exactly one winner.
        race = store.create_invite(TENANT_A, role='member')
        race_token = race['invite_token']
        race_id = race['invite']['invite_id']

        def attempt(index):
            try:
                return store.accept_invite(
                    race_token, actor=f'acceptor-{index}')
            except invites.TenantInviteTokenError as exc:
                return exc

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(attempt, range(8)))
        winners = [item for item in results if isinstance(item, dict)]
        failures = [item for item in results
                    if isinstance(item, invites.TenantInviteTokenError)]
        self.assertEqual(len(winners), 1)
        self.assertEqual(len(failures), 7)
        self.assertEqual(winners[0]['invite_id'], race_id)
        self.assertEqual(winners[0]['status'], 'accepted')
        race_events = store.list_events(TENANT_A, race_id, limit=500)
        self.assertEqual([row['action'] for row in race_events],
                         ['created', 'accepted'])
        self.assertEqual(store.get_invite(
            TENANT_A, race_id)['accepted_by'],
            winners[0]['accepted_by'])


class ListingPersistenceHygieneTests(unittest.TestCase):
    def test_list_filters_pagination_summary_isolation_and_history(self):
        clock = FakeClock(BASE)
        store = invites.PilotInviteRegistry(
            ':memory:', now=clock, id_generator=DeterministicIds(),
            token_generator=DeterministicTokens())
        self.addCleanup(store.close)
        specs = (
            ('admin', BASE, 'a0'),
            ('member', BASE - 2 * DAY, 'a1'),
            ('admin', BASE - 8 * DAY, 'a2'),
            ('member', BASE - DAY, 'a3'),
            ('admin', BASE - 4 * DAY, 'a4'),
        )
        created = {}
        for role, at, tag in specs:
            result = store.create_invite(
                TENANT_A, role=role, actor='admin-' + tag, at=at)
            created[tag] = result
        eid_a3 = created['a3']['invite']['invite_id']
        eid_a4 = created['a4']['invite']['invite_id']
        store.accept_invite(
            created['a3']['invite_token'], actor='accept-admin',
            at=BASE + HOUR)
        store.revoke_invite(
            TENANT_A, eid_a4, actor='revoke-admin', at=BASE + 2 * HOUR)
        tenant_b = store.create_invite(
            TENANT_B, role='member', actor='admin-b', at=BASE - 3 * DAY)
        eval_at = BASE + DAY
        expected_order = [created[tag]['invite']['invite_id']
                          for tag in ('a0', 'a3', 'a1', 'a4', 'a2')]
        listed = store.list_invites(TENANT_A, limit=500, at=eval_at)
        self.assertEqual(listed['count'], 5)
        self.assertEqual(listed['evaluated_at'], iso(eval_at))
        self.assertEqual([item['invite_id'] for item in listed['items']],
                         expected_order)
        by_id = {item['invite_id']: item for item in listed['items']}
        statuses = [by_id[created[tag]['invite']['invite_id']]['status']
                    for tag in ('a0', 'a3', 'a1', 'a4', 'a2')]
        self.assertEqual(statuses,
                         ['active', 'accepted', 'active', 'revoked', 'expired'])
        self.assertEqual(store.list_invites(
            TENANT_B, at=BASE - 3 * DAY)['items'], [tenant_b['invite']])
        self.assertEqual(
            store.get_invite(TENANT_A, eid_a3, at=eval_at),
            by_id[eid_a3])
        self.assertIsNone(store.get_invite(
            TENANT_A, tenant_b['invite']['invite_id'], at=eval_at))
        self.assertIsNone(store.get_invite(TENANT_C, eid_a3, at=eval_at))
        self.assertEqual(store.list_invites(TENANT_C)['items'], [])

        def listed_ids(**kwargs):
            return [item['invite_id'] for item in store.list_invites(
                TENANT_A, limit=500, at=eval_at, **kwargs)['items']]

        self.assertEqual(listed_ids(status='active'),
                         [created['a0']['invite']['invite_id'],
                          created['a1']['invite']['invite_id']])
        self.assertEqual(listed_ids(status='expired'),
                         [created['a2']['invite']['invite_id']])
        self.assertEqual(listed_ids(status='accepted'), [eid_a3])
        self.assertEqual(listed_ids(status='revoked'), [eid_a4])
        self.assertEqual(
            listed_ids(role='admin'),
            [created[tag]['invite']['invite_id']
             for tag in ('a0', 'a4', 'a2')])
        self.assertEqual(
            listed_ids(role='member'),
            [eid_a3, created['a1']['invite']['invite_id']])
        self.assertEqual(
            listed_ids(role='admin', status='active'),
            [created['a0']['invite']['invite_id']])
        for offset in range(len(expected_order) + 2):
            page = store.list_invites(
                TENANT_A, limit=1, offset=offset, at=eval_at)
            self.assertEqual([item['invite_id'] for item in page['items']],
                             expected_order[offset:offset + 1])
        self.assertEqual(
            store.list_invites(TENANT_A, limit=500, offset=100000, at=eval_at),
            {'items': [], 'count': 0, 'evaluated_at': iso(eval_at)})
        for bad_limit in (0, -1, 501, True, '2', 1.0, None):
            with self.assertRaises(
                    invites.TenantInviteValidationError) as caught:
                store.list_invites(TENANT_A, limit=bad_limit)
            self.assertEqual(str(caught.exception),
                             'limit must be an integer from 1 to 500')
        for bad_offset in (-1, 100001, True, '0', 1.0):
            with self.assertRaises(
                    invites.TenantInviteValidationError) as caught:
                store.list_invites(TENANT_A, offset=bad_offset)
            self.assertEqual(str(caught.exception),
                             'offset must be an integer from 0 to 100000')
        with self.assertRaises(
                invites.TenantInviteValidationError) as caught:
            store.list_invites(TENANT_A, status='pending')
        self.assertEqual(str(caught.exception),
                         'status must be one of: active, expired, accepted, revoked')
        with self.assertRaises(
                invites.TenantInviteValidationError) as caught:
            store.list_invites(TENANT_A, role='owner')
        self.assertEqual(str(caught.exception),
                         'role must be one of: admin, member')
        for bad_id in ('', 'inv_', 'inv_123', 'INV_' + 'a' * 24,
                       'inv_' + 'G' * 24, 123, None, []):
            with self.assertRaises(
                    invites.TenantInviteValidationError) as caught:
                store.get_invite(TENANT_A, bad_id)
            self.assertEqual(str(caught.exception), 'invite_id is invalid')

        self.assertEqual(store.status_summary(TENANT_A, at=eval_at), {
            'tenant_id': TENANT_A,
            'evaluated_at': iso(eval_at),
            'total': 5,
            'active': 2,
            'expired': 1,
            'accepted': 1,
            'revoked': 1,
        })
        self.assertEqual(store.status_summary(TENANT_B, at=eval_at), {
            'tenant_id': TENANT_B,
            'evaluated_at': iso(eval_at),
            'total': 1,
            'active': 1,
            'expired': 0,
            'accepted': 0,
            'revoked': 0,
        })
        self.assertEqual(store.status_summary(TENANT_C, at=eval_at)['total'], 0)

        history_a = store.list_events(TENANT_A, limit=500)
        self.assertEqual(len(history_a), 7)
        self.assertEqual([row['event_id'] for row in history_a],
                         sorted(row['event_id'] for row in history_a))
        self.assertTrue(all(row['tenant_id'] == TENANT_A
                            for row in history_a))
        self.assertEqual([row['action'] for row in history_a],
                         ['created'] * 5 + ['accepted', 'revoked'])
        self.assertEqual(
            [row['invite_id'] for row in history_a[:5]],
            [created[tag]['invite']['invite_id']
             for tag in ('a0', 'a1', 'a2', 'a3', 'a4')])
        self.assertEqual([row['invite_id'] for row in history_a[5:]],
                         [eid_a3, eid_a4])
        self.assertEqual(
            [row['action'] for row in store.list_events(TENANT_A, eid_a3)],
            ['created', 'accepted'])
        self.assertEqual(
            len(store.list_events(TENANT_A, action='created', limit=500)), 5)
        self.assertEqual(
            [row['invite_id'] for row in store.list_events(
                TENANT_A, action='accepted', limit=500)], [eid_a3])
        self.assertEqual(
            [row['invite_id'] for row in store.list_events(
                TENANT_A, action='revoked', limit=500)], [eid_a4])
        self.assertEqual(
            [row['invite_id'] for row in store.list_events(
                TENANT_A, action='resent', limit=500)], [])
        for offset in range(len(history_a) + 2):
            page = store.list_events(TENANT_A, limit=2, offset=offset)
            self.assertEqual(page, history_a[offset:offset + 2])
        self.assertEqual(store.list_events(
            TENANT_A, limit=500, offset=100000), [])
        self.assertEqual(store.list_history(TENANT_A, limit=500), history_a)
        self.assertEqual(store.list_audit(TENANT_A, limit=500), history_a)
        self.assertEqual(store.invite_history(TENANT_A, limit=500), history_a)
        history_b = store.list_events(TENANT_B, limit=500)
        self.assertEqual(len(history_b), 1)
        self.assertEqual(history_b[0]['tenant_id'], TENANT_B)
        self.assertEqual(history_b[0]['action'], 'created')
        self.assertEqual(store.list_events(TENANT_C), [])
        with self.assertRaises(
                invites.TenantInviteValidationError) as caught:
            store.list_events(TENANT_A, action='deleted')
        self.assertEqual(str(caught.exception),
                         'action must be one of: created, resent, revoked, accepted')
        with self.assertRaises(
                invites.TenantInviteValidationError) as caught:
            store.list_events(TENANT_A, 'bad')
        self.assertEqual(str(caught.exception), 'invite_id is invalid')
        for bad_limit in (0, 501, True, '2'):
            with self.assertRaises(
                    invites.TenantInviteValidationError) as caught:
                store.list_events(TENANT_A, limit=bad_limit)
            self.assertEqual(str(caught.exception),
                             'limit must be an integer from 1 to 500')
        for bad_offset in (-1, 100001, True, '0'):
            with self.assertRaises(
                    invites.TenantInviteValidationError) as caught:
                store.list_events(TENANT_A, offset=bad_offset)
            self.assertEqual(str(caught.exception),
                             'offset must be an integer from 0 to 100000')
        tokens = [value['invite_token'] for value in created.values()]
        tokens.append(tenant_b['invite_token'])
        serialized = json.dumps(
            listed['items'] + history_a + history_b, sort_keys=True)
        for token in tokens:
            self.assertNotIn(token, serialized)
        self.assertNotIn(SECRET_MARKER, serialized)
        self.assertNotIn(PII_MARKER, serialized)

    def test_persistence_perms_schema_raw_bytes_triggers_and_closed(self):
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            path = root / 'private-invites' / 'pilot.sqlite3'
            clock = FakeClock(BASE)
            store = invites.PilotInviteRegistry(
                path, now=clock, id_generator=DeterministicIds(),
                token_generator=DeterministicTokens())
            self.addCleanup(store.close)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
            created = store.create_invite(
                TENANT_A, role='member', actor='ops')
            raw1 = created['invite_token']
            eid = created['invite']['invite_id']
            clock.value = BASE + HOUR
            resent = store.resend_invite(TENANT_A, eid, actor='ops')
            raw2 = resent['invite_token']
            self.assertEqual(raw2, token_for(1))
            accepted = store.accept_invite(raw2, actor='ops')
            self.assertEqual(accepted['status'], 'accepted')
            history_before = store.list_events(TENANT_A, limit=500)
            self.assertEqual([row['action'] for row in history_before],
                             ['created', 'resent', 'accepted'])
            self.assertNotIn(raw1, json.dumps(history_before, sort_keys=True))
            self.assertNotIn(raw2, json.dumps(history_before, sort_keys=True))

            second = store.create_invite(
                TENANT_A, role='admin', actor='ops')
            raw3 = second['invite_token']
            third = store.create_invite(
                TENANT_A, role='member', actor='ops')
            raw4 = third['invite_token']
            for raw in (raw1, raw2, raw3, raw4):
                self.assertNotIn(raw.encode('ascii'), path.read_bytes())
            self.assertNotIn(SECRET_MARKER.encode('utf-8'), path.read_bytes())
            self.assertNotIn(PII_MARKER.encode('utf-8'), path.read_bytes())

            columns = set()
            for table in (invites.INVITES_TABLE, invites.EVENTS_TABLE):
                columns.update(
                    row[1] for row in store._db.execute(
                        f'PRAGMA table_info({table})'))
            for forbidden in (
                    'plaintext', 'raw_token', 'invite_token', 'secret',
                    'password', 'email', 'phone', 'address', 'customer',
                    'contact', 'price', 'cost', 'currency', 'authority',
                    'notes', 'token_plain'):
                self.assertFalse(any(forbidden in column.lower()
                                     for column in columns), columns)
            self.assertEqual(columns, {
                'tenant_id', 'invite_id', 'role', 'token_hash',
                'resend_count', 'created_at', 'created_by', 'updated_at',
                'updated_by', 'expires_at', 'last_resent_at', 'accepted_at',
                'accepted_by', 'revoked_at', 'revoked_by', 'revision',
                'event_id', 'action', 'actor', 'at', 'detail',
            })
            self.assertEqual(len(columns), 21)
            token_hashes = {
                row['token_hash'] for row in store._db.execute(
                    'SELECT token_hash FROM pilot_invites')}
            self.assertEqual(token_hashes, {
                invites.hash_invite_token(token)
                for token in (raw2, raw3, raw4)
            })

            # Reopen persistence.
            store.close()
            store.close()
            reopened = invites.PilotInviteRegistry(
                path, now=lambda: BASE + 2 * HOUR)
            self.addCleanup(reopened.close)
            self.assertEqual(
                reopened.get_invite(TENANT_A, eid, at=BASE + HOUR),
                accepted)
            self.assertEqual(
                reopened.get_invite(
                    TENANT_A, second['invite']['invite_id'],
                    at=BASE + HOUR),
                second['invite'])
            reopened_history = reopened.list_events(TENANT_A, limit=500)
            self.assertEqual(
                [row['action'] for row in reopened_history],
                ['created', 'resent', 'accepted', 'created', 'created'])
            self.assertEqual(reopened_history[:3], history_before)

            # Triggers: retain invites, immutable identity/terminal updates,
            # revision/resend/token integrity and append-only events.
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'DELETE FROM pilot_invites WHERE invite_id=?', (eid,))
            reopened._db.rollback()
            for column, value in (
                    ('tenant_id', TENANT_B),
                    ('invite_id', INV_B),
                    ('role', 'admin'),
                    ('created_at', iso(BASE + DAY)),
                    ('created_by', 'mallory')):
                with self.assertRaises(sqlite3.Error):
                    reopened._db.execute(
                        'UPDATE pilot_invites SET '
                        f'{column}=?, revision=revision+1'
                        ' WHERE invite_id=?', (value, eid))
                reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'UPDATE pilot_invites SET revision=1 WHERE invite_id=?',
                    (second['invite']['invite_id'],))
            reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'UPDATE pilot_invites SET token_hash=?, revision=revision+1'
                    ' WHERE invite_id=?',
                    (hashlib.sha256(b'tampered').hexdigest(), eid))
            reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'UPDATE pilot_invites SET resend_count=resend_count+2,'
                    ' revision=revision+1 WHERE invite_id=?',
                    (second['invite']['invite_id'],))
            reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    "UPDATE pilot_invites SET accepted_at=?, accepted_by=?,"
                    " revoked_at=?, revoked_by=?, revision=revision+1"
                    ' WHERE invite_id=?',
                    (iso(BASE), 'x', iso(BASE), 'y',
                     second['invite']['invite_id']))
            reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'UPDATE pilot_invites SET token_hash=?, revision=revision+1'
                    ' WHERE invite_id=?',
                    (hashlib.sha256(b'new').hexdigest(),
                     second['invite']['invite_id']))
            reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'UPDATE pilot_invite_events SET actor=? WHERE event_id=1',
                    ('mallory',))
            reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'DELETE FROM pilot_invite_events WHERE event_id=1')
            reopened._db.rollback()
            self.assertEqual(reopened.list_events(TENANT_A, limit=500),
                             reopened_history)
            reopened.close()
            for raw in (raw1, raw2, raw3, raw4):
                self.assertNotIn(raw.encode('ascii'), path.read_bytes())

        closed = invites.PilotInviteRegistry(
            ':memory:', now=FakeClock(BASE), id_generator=DeterministicIds(),
            token_generator=DeterministicTokens())
        entry = closed.create_invite(TENANT_A, role='member')
        entry_id = entry['invite']['invite_id']
        entry_token = entry['invite_token']
        closed.close()
        closed.close()
        calls = (
            lambda: closed.create_invite(TENANT_A, role='member'),
            lambda: closed.get_invite(TENANT_A, entry_id),
            lambda: closed.list_invites(TENANT_A),
            lambda: closed.status_summary(TENANT_A),
            lambda: closed.resend_invite(TENANT_A, entry_id),
            lambda: closed.revoke_invite(TENANT_A, entry_id),
            lambda: closed.accept_invite(entry_token),
            lambda: closed.verify_invite(entry_token),
            lambda: closed.list_events(TENANT_A),
            lambda: closed.list_audit(TENANT_A),
        )
        for call in calls:
            with self.assertRaises(invites.TenantInviteStorageError) as caught:
                call()
            self.assertEqual(str(caught.exception),
                             'Invite registry storage unavailable')

    def test_clock_formats_import_ast_and_honesty_hygiene(self):
        plus8 = timezone(timedelta(hours=8))
        aware = invites.PilotInviteRegistry(
            ':memory:', now=lambda: BASE.astimezone(plus8),
            id_generator=DeterministicIds(),
            token_generator=DeterministicTokens())
        self.addCleanup(aware.close)
        aware_created = aware.create_invite(TENANT_A, role='admin')
        self.assertEqual(aware_created['invite']['created_at'], iso(BASE))
        self.assertEqual(aware_created['invite']['expires_at'],
                         iso(BASE + TTL))
        epoch = invites.PilotInviteRegistry(
            ':memory:', now=lambda: BASE.timestamp(),
            id_generator=DeterministicIds(),
            token_generator=DeterministicTokens())
        self.addCleanup(epoch.close)
        self.assertEqual(epoch.create_invite(
            TENANT_A, role='member')['invite']['created_at'], iso(BASE))
        iso_clock = invites.PilotInviteRegistry(
            ':memory:', now=lambda: '2026-12-22T08:00:00+08:00',
            id_generator=DeterministicIds(),
            token_generator=DeterministicTokens())
        self.addCleanup(iso_clock.close)
        self.assertEqual(iso_clock.create_invite(
            TENANT_A, role='member')['invite']['created_at'], iso(BASE))

        override = invites.PilotInviteRegistry(
            ':memory:', now=FakeClock('bad clock value'),
            id_generator=DeterministicIds(),
            token_generator=DeterministicTokens())
        self.addCleanup(override.close)
        explicit = override.create_invite(
            TENANT_A, role='member',
            at=(BASE + 5 * SECOND).astimezone(plus8))
        self.assertEqual(explicit['invite']['created_at'], iso(BASE + 5 * SECOND))
        self.assertEqual(explicit['invite']['expires_at'],
                         iso(BASE + 5 * SECOND + TTL))
        self.assertEqual(explicit['invite']['evaluated_at'],
                         iso(BASE + 5 * SECOND))

        source = Path(invites.__file__).read_text(encoding='utf-8')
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
            '__future__', 'datetime', 'hashlib', 'json', 'math', 'pathlib',
            're', 'secrets', 'sqlite3', 'threading', 'time', 'tenant_auth',
        }, imported)
        self.assertTrue(imported.isdisjoint({
            'urllib', 'requests', 'http', 'socket', 'smtplib', 'subprocess',
            'ftplib', 'ssl', 'asyncio', 'aiohttp', 'httpx', 'email', 'os',
            'shutil', 'pickle', 'marshal', 'ctypes',
        }), imported)
        for forbidden_call in (
                'urlopen', 'requests.', 'smtplib', 'subprocess', 'socket.',
                'os.system', 'os.popen', 'eval(', 'exec('):
            self.assertNotIn(forbidden_call, source)

        self.assertIn('NOT YET READY FOR PILOTS', invites.__doc__)
        self.assertIn('email_sent=False', invites.__doc__)
        self.assertIn('raw exactly once', invites.__doc__)
        self.assertIn("'token_plaintext_stored': False", source)
        self.assertIn("'email_sent': False", source)
        self.assertIn("'external_calls': 0", source)
        for payload in (aware_created['invite'],):
            self.assertIs(payload['token_plaintext_stored'], False)
            self.assertEqual(payload['token_hash_algorithm'], 'sha256')
            self.assertIs(payload['email_sent'], False)
            self.assertEqual(payload['external_calls'], 0)
            self.assertNotIn('token', payload)
            self.assertNotIn('token_hash', payload)
        self.assertNotIn(SECRET_MARKER, json.dumps(
            [aware_created['invite'],
             aware.list_events(TENANT_A)], sort_keys=True))
        self.assertNotIn(PII_MARKER, json.dumps(
            [aware_created['invite'],
             aware.list_events(TENANT_A)], sort_keys=True))


if __name__ == '__main__':
    unittest.main()
