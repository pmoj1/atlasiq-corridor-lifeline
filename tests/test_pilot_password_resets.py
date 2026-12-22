"""A444 deterministic synthetic tests for pilot password-reset token backend.

Temp SQLite/in-memory fixtures and injected clocks only; no real accounts,
users, emails, mail transport, customers, prices, network, provider,
deployment or package calls. Covers request/consume/revoke lifecycle, raw
token returned exactly once and stored SHA-256-hashed only, fixed 15-minute
expiry via injected clock/explicit aware UTC at, exactly-once atomic consume,
rate bounds per tenant+account label (window+cooldown), no account-existence
lookup/leak, generic token errors, strict tenant isolation, list/filter/
pagination/summary/history, append-only triggers, private persistence/perms
and no-email honesty hygiene.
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

from corridor_lifeline import pilot_password_resets as resets

BASE = datetime(2026, 12, 22, 0, 0, 0, tzinfo=timezone.utc)
SECOND = timedelta(seconds=1)
MINUTE = timedelta(minutes=1)
TTL = timedelta(seconds=resets.RESET_TOKEN_TTL_SECONDS)
MICRO = timedelta(microseconds=1)
SECRET_MARKER = 'SYNTHETIC-A444-SECRET-MARKER-81'
PII_MARKER = 'synthetic.person@example.invalid'
URL_MARKER = 'https://example.invalid/synthetic-reset'
TENANT_A = 'tenant_alpha'
TENANT_B = 'tenant_beta'
TENANT_C = 'tenant_gamma'
INV_A = 'rst_' + 'a' * 24
INV_B = 'rst_' + 'b' * 24


def token_for(index):
    return 'atpr_' + f'{index:024x}' + '.' + 'A' * 42 + 'B'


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


RESET_KEYS = {
    'reset_id', 'tenant_id', 'account_label', 'status', 'is_active',
    'is_expired', 'is_consumed', 'is_revoked', 'expires_at', 'created_at',
    'created_by', 'updated_at', 'updated_by', 'consumed_at', 'consumed_by',
    'revoked_at', 'revoked_by', 'revision', 'evaluated_at',
    'token_plaintext_stored', 'token_hash_algorithm', 'email_sent',
    'account_lookup_performed', 'external_calls',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'reset_id', 'action', 'actor', 'at', 'detail',
}


class ConstructorStorageTests(unittest.TestCase):
    def test_constants_constructor_private_storage_aliases_bounds(self):
        self.assertEqual(resets.RESETS_TABLE, 'pilot_password_resets')
        self.assertEqual(resets.EVENTS_TABLE,
                         'pilot_password_reset_events')
        self.assertEqual(resets.RESET_ID_PREFIX, 'rst_')
        self.assertEqual(resets.RESET_ID_PATTERN, r'^rst_[0-9a-f]{24}$')
        self.assertEqual(resets.RESET_TOKEN_PREFIX, 'atpr_')
        self.assertEqual(
            resets.RESET_TOKEN_PATTERN,
            r'^atpr_[0-9a-f]{24}\.[A-Za-z0-9_-]{43}$')
        self.assertEqual(resets.RESET_STATUSES,
                         ('active', 'expired', 'consumed', 'revoked'))
        self.assertEqual(resets.EVENT_ACTIONS,
                         ('requested', 'consumed', 'revoked'))
        self.assertEqual(resets.RESET_TOKEN_TTL_SECONDS, 900)
        self.assertEqual(resets.RESET_TOKEN_TTL_MINUTES, 15)
        self.assertEqual(resets.TOKEN_HASH_ALGORITHM, 'sha256')
        self.assertEqual(resets.RATE_LIMIT_WINDOW_SECONDS, 900)
        self.assertEqual(resets.MAX_REQUESTS_PER_WINDOW, 3)
        self.assertEqual(resets.REQUEST_COOLDOWN_SECONDS, 60)
        self.assertEqual(resets.DEFAULT_MAX_RESETS_PER_TENANT, 5000)
        self.assertEqual(resets.HARD_MAX_RESETS_PER_TENANT, 20000)
        self.assertEqual(resets.MAX_LIST_LIMIT, 500)
        self.assertEqual(resets.MAX_LIST_OFFSET, 100000)
        self.assertEqual(resets.INVALID_TOKEN_MESSAGE,
                         'Invalid or expired reset token')
        self.assertEqual(resets.REDACTED, '[REDACTED]')
        self.assertIs(resets.PasswordResetRegistry,
                      resets.PilotPasswordResetRegistry)
        self.assertIs(resets.PilotPasswordResetStore,
                      resets.PilotPasswordResetRegistry)
        self.assertIs(resets.PasswordResetStore,
                      resets.PilotPasswordResetRegistry)
        self.assertEqual(resets.PasswordResetValidationError.status, 422)
        self.assertEqual(resets.PasswordResetRateLimitError.status, 429)
        self.assertEqual(resets.PasswordResetTokenError.status, 401)
        self.assertEqual(resets.PasswordResetStorageError.status, 503)

        for bad_now in (42, 'clock', []):
            with self.assertRaises(resets.PasswordResetValidationError):
                resets.PilotPasswordResetRegistry(':memory:', now=bad_now)
        for kw in ('id_generator', 'token_generator'):
            for bad_gen in (42, 'ids', []):
                with self.assertRaises(
                        resets.PasswordResetValidationError):
                    resets.PilotPasswordResetRegistry(
                        ':memory:', **{kw: bad_gen})
        for bad_max in (None, 0, -1, True, 1.5, '2', 20001):
            with self.assertRaises(
                    resets.PasswordResetValidationError) as caught:
                resets.PilotPasswordResetRegistry(
                    ':memory:', max_resets_per_tenant=bad_max)
            self.assertIn('max_resets_per_tenant', str(caught.exception))

        limited = resets.PilotPasswordResetRegistry(
            ':memory:', now=FakeClock(BASE), max_resets_per_tenant=1,
            id_generator=DeterministicIds(),
            token_generator=DeterministicTokens())
        self.addCleanup(limited.close)
        first = limited.request_reset(
            TENANT_A, account_label='Synthetic Account A')
        self.assertEqual(first['reset']['reset_id'], 'rst_' + '0' * 24)
        self.assertEqual(first['reset_token'], token_for(0))
        with self.assertRaises(resets.PasswordResetLimitError) as caught:
            limited.request_reset(
                TENANT_A, account_label='Synthetic Account B')
        self.assertEqual(
            str(caught.exception),
            'Password reset request limit reached for this tenant')
        other = limited.request_reset(
            TENANT_B, account_label='Synthetic Account A')
        self.assertEqual(other['reset']['tenant_id'], TENANT_B)
        self.assertEqual(len(limited.list_events(TENANT_A)), 1)

        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            real = root / 'real.sqlite3'
            real.write_bytes(b'')
            link = root / 'link.sqlite3'
            link.symlink_to(real)
            for bad_path in (root, link, '', None, 123):
                with self.assertRaises(
                        resets.PasswordResetStorageError) as caught:
                    resets.PilotPasswordResetRegistry(bad_path)
                self.assertEqual(
                    str(caught.exception),
                    'Password reset registry storage unavailable')

        with resets.PilotPasswordResetRegistry(
                ':memory:', now=FakeClock(BASE),
                id_generator=DeterministicIds(),
                token_generator=DeterministicTokens()) as store:
            created = store.request_reset(
                TENANT_A, account_label='Synthetic Account A')
            self.assertEqual(created['reset']['reset_id'], 'rst_' + '0' * 24)
            self.assertEqual(created['reset_token'], token_for(0))
            self.assertEqual(store.get_reset(
                TENANT_A, created['reset']['reset_id']),
                created['reset'])
        store.close()
        store.close()
        with self.assertRaises(resets.PasswordResetStorageError) as caught:
            store.list_resets(TENANT_A)
        self.assertEqual(str(caught.exception),
                         'Password reset registry storage unavailable')

        bad_id_output = resets.PilotPasswordResetRegistry(
            ':memory:', now=FakeClock(BASE),
            id_generator=lambda prefix: 'bad_' + '0' * 24,
            token_generator=DeterministicTokens())
        self.addCleanup(bad_id_output.close)
        with self.assertRaises(resets.PasswordResetValidationError) as caught:
            bad_id_output.request_reset(
                TENANT_A, account_label='Synthetic Account A')
        self.assertEqual(str(caught.exception),
                         'Password reset id generator is invalid')
        self.assertEqual(bad_id_output.list_resets(TENANT_A)['items'], [])

        bad_token_output = resets.PilotPasswordResetRegistry(
            ':memory:', now=FakeClock(BASE),
            id_generator=DeterministicIds(),
            token_generator=lambda: 'not-a-valid-token')
        self.addCleanup(bad_token_output.close)
        with self.assertRaises(resets.PasswordResetValidationError) as caught:
            bad_token_output.request_reset(
                TENANT_A, account_label='Synthetic Account A')
        self.assertEqual(str(caught.exception),
                         'Password reset token generator is invalid')
        self.assertEqual(bad_token_output.list_events(TENANT_A), [])

        def raising_generator():
            raise RuntimeError('generator failed ' + SECRET_MARKER)

        raising = resets.PilotPasswordResetRegistry(
            ':memory:', now=FakeClock(BASE),
            id_generator=DeterministicIds(),
            token_generator=raising_generator)
        self.addCleanup(raising.close)
        with self.assertRaises(resets.PasswordResetValidationError) as caught:
            raising.request_reset(
                TENANT_A, account_label='Synthetic Account A')
        self.assertEqual(str(caught.exception),
                         'Password reset token generator is invalid')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(raising.list_events(TENANT_A), [])

        tokens = DeterministicTokens([
            token_for(0), token_for(0), token_for(1)])
        retry = resets.PilotPasswordResetRegistry(
            ':memory:', now=FakeClock(BASE), id_generator=DeterministicIds(),
            token_generator=tokens)
        self.addCleanup(retry.close)
        one = retry.request_reset(
            TENANT_A, account_label='Synthetic Account One')
        two = retry.request_reset(
            TENANT_A, account_label='Synthetic Account Two')
        self.assertEqual(one['reset_token'], token_for(0))
        self.assertEqual(two['reset_token'], token_for(1))

        exhausted = resets.PilotPasswordResetRegistry(
            ':memory:', now=FakeClock(BASE), id_generator=DeterministicIds(),
            token_generator=lambda: token_for(0))
        self.addCleanup(exhausted.close)
        exhausted.request_reset(
            TENANT_A, account_label='Synthetic Account One')
        with self.assertRaises(resets.PasswordResetStorageError) as caught:
            exhausted.request_reset(
                TENANT_A, account_label='Synthetic Account Two')
        self.assertEqual(str(caught.exception),
                         'Could not allocate reset token')
        self.assertEqual(len(exhausted.list_resets(TENANT_A)['items']), 1)
        self.assertEqual(len(exhausted.list_events(TENANT_A)), 1)


class RequestValidationTests(unittest.TestCase):
    def test_request_keys_labels_token_hash_validation_extra_and_redaction(self):
        store = resets.PilotPasswordResetRegistry(
            ':memory:', now=FakeClock(BASE), id_generator=DeterministicIds(),
            token_generator=DeterministicTokens())
        self.addCleanup(store.close)
        created = store.request_reset(
            TENANT_A, account_label='  Synthetic   Account A  ',
            actor='  ops  ')
        self.assertEqual(set(created), {'reset_token', 'reset'})
        self.assertEqual(set(created['reset']), RESET_KEYS)
        raw = created['reset_token']
        self.assertEqual(raw, token_for(0))
        public = created['reset']
        self.assertEqual(public['reset_id'], 'rst_' + '0' * 24)
        self.assertEqual(public['tenant_id'], TENANT_A)
        self.assertEqual(public['account_label'], 'Synthetic   Account A')
        self.assertEqual(public['status'], 'active')
        self.assertIs(public['is_active'], True)
        self.assertIs(public['is_expired'], False)
        self.assertIs(public['is_consumed'], False)
        self.assertIs(public['is_revoked'], False)
        self.assertEqual(public['created_at'], iso(BASE))
        self.assertEqual(public['expires_at'], iso(BASE + TTL))
        self.assertEqual(public['evaluated_at'], iso(BASE))
        self.assertEqual(public['created_by'], 'ops')
        self.assertEqual(public['updated_at'], iso(BASE))
        self.assertEqual(public['updated_by'], 'ops')
        self.assertIsNone(public['consumed_at'])
        self.assertIsNone(public['consumed_by'])
        self.assertIsNone(public['revoked_at'])
        self.assertIsNone(public['revoked_by'])
        self.assertEqual(public['revision'], 1)
        self.assertIs(public['token_plaintext_stored'], False)
        self.assertEqual(public['token_hash_algorithm'], 'sha256')
        self.assertIs(public['email_sent'], False)
        self.assertIs(public['account_lookup_performed'], False)
        self.assertEqual(public['external_calls'], 0)
        self.assertNotIn('token', public)
        self.assertNotIn('token_hash', public)
        self.assertNotIn(raw, json.dumps(public, sort_keys=True))
        self.assertEqual(
            resets.hash_reset_token(raw),
            hashlib.sha256(raw.encode('ascii')).hexdigest())
        row = store._db.execute(
            'SELECT token_hash FROM pilot_password_resets WHERE reset_id=?',
            (public['reset_id'],)).fetchone()
        self.assertEqual(row['token_hash'],
                         hashlib.sha256(raw.encode('ascii')).hexdigest())
        events = store.list_events(TENANT_A, limit=500)
        self.assertEqual(len(events), 1)
        self.assertEqual(set(events[0]), EVENT_KEYS)
        self.assertEqual(events[0]['action'], 'requested')
        self.assertEqual(events[0]['detail'], {
            'expires_at': iso(BASE + TTL),
            'ttl_seconds': 900,
            'revision': 1,
        })
        self.assertNotIn(raw, json.dumps(events, sort_keys=True))
        self.assertNotIn(row['token_hash'], json.dumps(events, sort_keys=True))

        # No account existence lookup: two arbitrary labels share the same
        # response shape/token path; validation errors never echo labels.
        other = store.request_reset(
            TENANT_A, account_label='Synthetic Account B',
            at=BASE + SECOND)
        self.assertEqual(set(other['reset']), RESET_KEYS)
        self.assertEqual(other['reset']['account_label'],
                         'Synthetic Account B')
        self.assertEqual(other['reset']['expires_at'],
                         iso(BASE + SECOND + TTL))
        self.assertEqual(other['reset_token'], token_for(1))

        for bad_tenant in (None, 123, '', ' tenant', 'tenant ', 'a b',
                           'a\tb', 't' * 201, ['tenant'],
                           'token=' + SECRET_MARKER):
            with self.assertRaises(
                    resets.PasswordResetValidationError) as caught:
                store.request_reset(
                    bad_tenant, account_label='Synthetic Account A')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_label in (None, 123, '', '   ', 'bad\nlabel',
                          'bad\x00label', '\ud800', 'x' * 161):
            with self.assertRaises(
                    resets.PasswordResetValidationError) as caught:
                store.request_reset(TENANT_A, account_label=bad_label)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for sensitive_label in (
                'token=' + SECRET_MARKER, PII_MARKER, '+61 400 123 456',
                '123456789', URL_MARKER, 'sk-' + 'a' * 12):
            with self.assertRaises(
                    resets.PasswordResetValidationError) as caught:
                store.request_reset(
                    TENANT_A, account_label=sensitive_label)
            self.assertEqual(
                str(caught.exception),
                'account_label must not contain secret or personal data')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            self.assertNotIn(PII_MARKER, str(caught.exception))

        for bad_actor in ('', '   ', 'bad\x00actor', 123, ['ops'],
                          'a' * 255, '\ud800'):
            with self.assertRaises(
                    resets.PasswordResetValidationError) as caught:
                store.request_reset(
                    TENANT_A, account_label='Synthetic Bad Actor',
                    actor=bad_actor)
            self.assertEqual(str(caught.exception), 'actor is invalid')
        redacted = store.request_reset(
            TENANT_A, account_label='Synthetic Redacted Actor',
            actor='token=' + SECRET_MARKER, at=BASE + 2 * SECOND)
        self.assertEqual(redacted['reset']['created_by'], resets.REDACTED)
        self.assertEqual(redacted['reset']['updated_by'], resets.REDACTED)
        pii_actor = store.request_reset(
            TENANT_A, account_label='Synthetic PII Actor',
            actor=PII_MARKER, at=BASE + 3 * SECOND)
        self.assertEqual(pii_actor['reset']['created_by'], resets.REDACTED)
        self.assertNotIn(SECRET_MARKER, json.dumps(
            store.list_resets(TENANT_A, limit=500), sort_keys=True))
        self.assertNotIn(PII_MARKER, json.dumps(
            store.list_resets(TENANT_A, limit=500), sort_keys=True))

        for extra in (
                {'email': PII_MARKER}, {'send_email': True},
                {'mail_transport': 'synthetic'}, {'price': 10},
                {'customer': SECRET_MARKER}, {'token': SECRET_MARKER},
                {'password': SECRET_MARKER}, {'notes': 'Synthetic note'}):
            with self.assertRaises(
                    resets.PasswordResetValidationError) as caught:
                store.request_reset(
                    TENANT_A, account_label='Synthetic Extra', **extra)
            self.assertEqual(str(caught.exception),
                             'Unsupported fields are not accepted')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            self.assertNotIn(PII_MARKER, str(caught.exception))

        for bad_id in ('', 'rst_', 'rst_123', 'RST_' + 'a' * 24,
                       'pmt_' + 'a' * 24, 'rst_' + 'G' * 24,
                       'rst_' + 'a' * 25, 123, [], '\ud800'):
            with self.assertRaises(
                    resets.PasswordResetValidationError) as caught:
                store.request_reset(
                    TENANT_A, account_label='Synthetic Bad Id',
                    reset_id=bad_id)
            self.assertEqual(str(caught.exception), 'reset_id is invalid')

        explicit = store.request_reset(
            TENANT_A, account_label='Synthetic Explicit', reset_id=INV_A,
            at=BASE + 4 * SECOND)
        self.assertEqual(explicit['reset']['reset_id'], INV_A)
        with self.assertRaises(resets.PasswordResetConflictError) as caught:
            store.request_reset(
                TENANT_A, account_label='Synthetic Duplicate Id',
                reset_id=INV_A, at=BASE + 5 * SECOND)
        self.assertEqual(str(caught.exception),
                         'Reset request already exists')
        tenant_b = store.request_reset(
            TENANT_B, account_label='Synthetic Explicit', reset_id=INV_A,
            at=BASE + 6 * SECOND)
        self.assertEqual(tenant_b['reset']['tenant_id'], TENANT_B)
        self.assertEqual(tenant_b['reset']['reset_id'], INV_A)
        self.assertEqual(store.get_reset(
            TENANT_B, INV_A, at=BASE + 6 * SECOND), tenant_b['reset'])
        self.assertTrue(all(
            item['tenant_id'] == TENANT_A
            for item in store.list_resets(TENANT_A, at=BASE + 6 * SECOND)['items']))


class ExpiryRateLifecycleTests(unittest.TestCase):
    def test_expiry_exact_boundary_clock_explicit_at_verify_and_errors(self):
        clock = FakeClock(BASE)
        store = resets.PilotPasswordResetRegistry(
            ':memory:', now=clock, id_generator=DeterministicIds(),
            token_generator=DeterministicTokens())
        self.addCleanup(store.close)
        created = store.request_reset(
            TENANT_A, account_label='Synthetic Expiry Account')
        raw = created['reset_token']
        rid = created['reset']['reset_id']
        self.assertEqual(created['reset']['expires_at'], iso(BASE + TTL))

        clock.value = BASE + TTL - MICRO
        just_before = store.get_reset(TENANT_A, rid)
        self.assertEqual(just_before['status'], 'active')
        verified = store.verify_reset(raw)
        self.assertEqual(verified['status'], 'active')
        self.assertEqual(verified['evaluated_at'], iso(BASE + TTL - MICRO))
        self.assertEqual(store.get_reset(TENANT_A, rid)['status'], 'active')

        clock.value = BASE + TTL
        exact = store.get_reset(TENANT_A, rid)
        self.assertEqual(exact['status'], 'expired')
        self.assertIs(exact['is_expired'], True)
        self.assertIs(exact['is_active'], False)
        with self.assertRaises(resets.PasswordResetTokenError) as caught:
            store.verify_reset(raw)
        self.assertEqual(str(caught.exception),
                         'Invalid or expired reset token')
        self.assertNotIn(raw, str(caught.exception))
        with self.assertRaises(resets.PasswordResetTokenError) as caught:
            store.consume_reset(raw)
        self.assertEqual(str(caught.exception),
                         'Invalid or expired reset token')
        self.assertNotIn(raw, str(caught.exception))
        self.assertEqual(store.get_reset(TENANT_A, rid)['revision'], 1)
        self.assertEqual(store.list_events(TENANT_A)[-1]['action'],
                         'requested')

        plus8 = timezone(timedelta(hours=8))
        override = store.get_reset(
            TENANT_A, rid,
            at=(BASE + TTL - MICRO).astimezone(plus8))
        self.assertEqual(override['status'], 'active')
        expired_list = store.list_resets(
            TENANT_A, status='expired',
            at=(BASE + TTL).astimezone(plus8))
        self.assertEqual(expired_list['count'], 1)
        self.assertEqual(expired_list['evaluated_at'], iso(BASE + TTL))

        for bad_at in ('bad', datetime(2026, 12, 22), True, [],
                       SECRET_MARKER, '2026-12-22T00:00:00', 'x' * 100):
            with self.assertRaises(
                    resets.PasswordResetValidationError) as caught:
                store.get_reset(TENANT_A, rid, at=bad_at)
            self.assertEqual(str(caught.exception),
                             'at must be a timezone-aware timestamp')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))

        for bad_clock in (math.nan, math.inf, -math.inf, True, False,
                          '1000', None, [], datetime(2026, 12, 22)):
            bad_store = resets.PilotPasswordResetRegistry(
                ':memory:', now=FakeClock(bad_clock),
                id_generator=DeterministicIds(),
                token_generator=DeterministicTokens())
            self.addCleanup(bad_store.close)
            with self.assertRaises(
                    resets.PasswordResetValidationError) as caught:
                bad_store.request_reset(
                    TENANT_A, account_label='Synthetic Account')
            self.assertEqual(str(caught.exception),
                             'Password reset registry clock is invalid')
            self.assertEqual(bad_store.list_resets(
                TENANT_A, at=BASE)['items'], [])
            self.assertEqual(bad_store.list_events(TENANT_A), [])

        def raising_clock():
            raise RuntimeError('clock failed ' + SECRET_MARKER)

        raising = resets.PilotPasswordResetRegistry(
            ':memory:', now=raising_clock)
        self.addCleanup(raising.close)
        with self.assertRaises(resets.PasswordResetValidationError) as caught:
            raising.request_reset(
                TENANT_A, account_label='Synthetic Account')
        self.assertEqual(str(caught.exception),
                         'Password reset registry clock is invalid')
        self.assertNotIn(SECRET_MARKER, str(caught.exception))

    def test_rate_bounds_supersede_window_cooldown_and_no_mutation(self):
        clock = FakeClock(BASE)
        store = resets.PilotPasswordResetRegistry(
            ':memory:', now=clock, id_generator=DeterministicIds(),
            token_generator=DeterministicTokens())
        self.addCleanup(store.close)
        first = store.request_reset(
            TENANT_A, account_label='Synthetic Rate Account')
        token0 = first['reset_token']
        rid0 = first['reset']['reset_id']
        self.assertEqual(token0, token_for(0))

        clock.value = BASE + 59 * SECOND
        rows_before = store.list_resets(TENANT_A, limit=500)
        events_before = store.list_events(TENANT_A, limit=500)
        with self.assertRaises(resets.PasswordResetRateLimitError) as caught:
            store.request_reset(
                TENANT_A, account_label='Synthetic Rate Account')
        self.assertEqual(str(caught.exception),
                         'Too many reset requests; try again later')
        self.assertNotIn(token0, str(caught.exception))
        self.assertEqual(store.list_resets(TENANT_A, limit=500), rows_before)
        self.assertEqual(store.list_events(TENANT_A, limit=500),
                         events_before)
        self.assertEqual(store.verify_reset(token0)['reset_id'], rid0)

        # Exact 60s cooldown boundary is allowed; old token is superseded.
        clock.value = BASE + 60 * SECOND
        second = store.request_reset(
            TENANT_A, account_label='  synthetic   rate account  ')
        token1 = second['reset_token']
        self.assertEqual(token1, token_for(1))
        self.assertNotEqual(token1, token0)
        self.assertEqual(second['reset']['account_label'],
                         'synthetic   rate account')
        old_row = store.get_reset(TENANT_A, rid0)
        self.assertEqual(old_row['status'], 'revoked')
        self.assertEqual(old_row['revoked_at'], iso(BASE + 60 * SECOND))
        self.assertEqual(old_row['revoked_by'], 'system')
        with self.assertRaises(resets.PasswordResetTokenError):
            store.verify_reset(token0)
        with self.assertRaises(resets.PasswordResetTokenError):
            store.consume_reset(token0)
        self.assertEqual(store.verify_reset(token1)['reset_id'],
                         second['reset']['reset_id'])
        events_now = store.list_events(TENANT_A, limit=500)
        self.assertEqual([row['action'] for row in events_now],
                         ['requested', 'revoked', 'requested'])
        self.assertEqual(events_now[1]['detail'], {
            'reason': 'superseded',
            'revision': 2,
        })

        # Different tenant/account labels have independent rate buckets.
        other_account = store.request_reset(
            TENANT_A, account_label='Synthetic Other Account')
        tenant_b = store.request_reset(
            TENANT_B, account_label='Synthetic Rate Account')
        self.assertEqual(other_account['reset']['tenant_id'], TENANT_A)
        self.assertEqual(tenant_b['reset']['tenant_id'], TENANT_B)
        self.assertEqual(store.verify_reset(token1)['status'], 'active')

        # Third request in window allowed after cooldown.
        clock.value = BASE + 121 * SECOND
        third = store.request_reset(
            TENANT_A, account_label='Synthetic Rate Account')
        token2 = third['reset_token']
        self.assertEqual(token2, token_for(4))
        # Old token1 superseded by third.
        with self.assertRaises(resets.PasswordResetTokenError):
            store.verify_reset(token1)
        self.assertEqual(store.verify_reset(token2)['reset_id'],
                         third['reset']['reset_id'])

        # Fourth request after cooldown but still inside 900s window blocked.
        clock.value = BASE + 182 * SECOND
        with self.assertRaises(resets.PasswordResetRateLimitError):
            store.request_reset(
                TENANT_A, account_label='Synthetic Rate Account')
        self.assertEqual(store.verify_reset(token2)['status'], 'active')

        # At exact window cutoff (now=+900), oldest at 0 is excluded.
        clock.value = BASE + 900 * SECOND
        fourth = store.request_reset(
            TENANT_A, account_label='Synthetic Rate Account')
        token3 = fourth['reset_token']
        self.assertEqual(store.verify_reset(token3)['reset_id'],
                         fourth['reset']['reset_id'])
        with self.assertRaises(resets.PasswordResetTokenError):
            store.verify_reset(token2)

        # Unknown/expired/revoked tokens all give same generic fixed error.
        for bad_token in ('bad', 'atpr_' + '0' * 24 + '.short',
                          token_for(999), 123, None, [],
                          token3 + 'x', token0, token1):
            with self.assertRaises(resets.PasswordResetTokenError) as caught:
                store.consume_reset(bad_token)
            self.assertEqual(str(caught.exception),
                             'Invalid or expired reset token')
            self.assertNotIn(str(bad_token), str(caught.exception))
            with self.assertRaises(resets.PasswordResetTokenError) as caught:
                store.verify_reset(bad_token)
            self.assertEqual(str(caught.exception),
                             'Invalid or expired reset token')

    def test_consume_revoke_exactly_once_atomic_admin_errors_and_events(self):
        clock = FakeClock(BASE)
        store = resets.PilotPasswordResetRegistry(
            ':memory:', now=clock, id_generator=DeterministicIds(),
            token_generator=DeterministicTokens())
        self.addCleanup(store.close)
        created = store.request_reset(
            TENANT_A, account_label='Synthetic Consume Account')
        raw = created['reset_token']
        rid = created['reset']['reset_id']
        clock.value = BASE + 30 * SECOND
        verified = store.verify_reset(raw)
        self.assertEqual(verified['status'], 'active')
        self.assertEqual(verified['revision'], 1)
        consumed = store.consume_reset(
            raw, actor='token=' + SECRET_MARKER)
        self.assertEqual(consumed['status'], 'consumed')
        self.assertIs(consumed['is_consumed'], True)
        self.assertIs(consumed['is_active'], False)
        self.assertEqual(consumed['consumed_at'], iso(BASE + 30 * SECOND))
        self.assertEqual(consumed['consumed_by'], resets.REDACTED)
        self.assertEqual(consumed['revision'], 2)
        self.assertEqual(consumed['updated_at'], iso(BASE + 30 * SECOND))
        self.assertEqual(consumed['updated_by'], resets.REDACTED)
        for _attempt in range(2):
            with self.assertRaises(resets.PasswordResetTokenError) as caught:
                store.consume_reset(raw, actor='replayer')
            self.assertEqual(str(caught.exception),
                             'Invalid or expired reset token')
            self.assertNotIn(raw, str(caught.exception))
        with self.assertRaises(resets.PasswordResetTokenError):
            store.verify_reset(raw)
        with self.assertRaises(resets.PasswordResetStateError) as caught:
            store.revoke_reset(TENANT_A, rid, actor='admin')
        self.assertEqual(str(caught.exception),
                         'Consumed reset cannot be revoked')

        clock.value = BASE + 120 * SECOND
        second = store.request_reset(
            TENANT_A, account_label='Synthetic Revoke Account')
        second_raw = second['reset_token']
        second_id = second['reset']['reset_id']
        with self.assertRaises(resets.PasswordResetAuthorizationError) as caught:
            store.revoke_reset(
                TENANT_A, second_id, actor='member', actor_role='member')
        self.assertEqual(str(caught.exception), 'Admin role is required')
        self.assertEqual(second['reset_token'], token_for(1))
        clock.value = BASE + 180 * SECOND
        revoked = store.revoke_reset(
            TENANT_A, second_id, actor='revoke-admin')
        self.assertEqual(revoked['status'], 'revoked')
        self.assertIs(revoked['is_revoked'], True)
        self.assertEqual(revoked['revoked_at'], iso(BASE + 180 * SECOND))
        self.assertEqual(revoked['revoked_by'], 'revoke-admin')
        self.assertEqual(revoked['revision'], 2)
        with self.assertRaises(resets.PasswordResetTokenError):
            store.consume_reset(second_raw)
        with self.assertRaises(resets.PasswordResetTokenError):
            store.verify_reset(second_raw)
        events_before_repeat = store.list_events(TENANT_A, limit=500)
        clock.value = BASE + 240 * SECOND
        repeated = store.revoke_reset(
            TENANT_A, second_id, actor='other-admin')
        self.assertEqual(repeated['status'], 'revoked')
        self.assertEqual(repeated['revision'], 2)
        self.assertEqual(repeated['revoked_at'], iso(BASE + 180 * SECOND))
        self.assertEqual(repeated['evaluated_at'], iso(BASE + 240 * SECOND))
        self.assertEqual(store.list_events(TENANT_A, limit=500),
                         events_before_repeat)
        with self.assertRaises(resets.PasswordResetNotFoundError) as caught:
            store.revoke_reset(TENANT_A, INV_B, actor='admin')
        self.assertEqual(str(caught.exception), 'Reset request not found')
        with self.assertRaises(resets.PasswordResetNotFoundError) as caught:
            store.revoke_reset(TENANT_B, second_id, actor='admin')
        self.assertEqual(str(caught.exception), 'Reset request not found')
        with self.assertRaises(resets.PasswordResetValidationError) as caught:
            store.revoke_reset(TENANT_A, second_id, actor='admin',
                               actor_role='owner')
        self.assertEqual(str(caught.exception),
                         'actor_role must be one of: admin, member')
        with self.assertRaises(resets.PasswordResetValidationError) as caught:
            store.revoke_reset(TENANT_A, second_id, actor='bad\x00actor')
        self.assertEqual(str(caught.exception), 'actor is invalid')
        with self.assertRaises(resets.PasswordResetValidationError) as caught:
            store.revoke_reset(TENANT_A, 'bad', actor='admin')
        self.assertEqual(str(caught.exception), 'reset_id is invalid')

        events = store.list_events(TENANT_A, limit=500)
        self.assertEqual(
            [row['action'] for row in events],
            ['requested', 'consumed', 'requested', 'revoked'])
        self.assertEqual(events[1]['detail'], {'revision': 2})
        self.assertEqual(events[3]['detail'], {
            'reason': 'manual',
            'revision': 2,
        })
        self.assertNotIn(raw, json.dumps(events, sort_keys=True))
        self.assertNotIn(second_raw, json.dumps(events, sort_keys=True))

        # Concurrent consume: exactly one winner, one consumed event.
        race = store.request_reset(
            TENANT_A, account_label='Synthetic Race Account',
            at=BASE + 300 * SECOND)
        race_token = race['reset_token']
        race_id = race['reset']['reset_id']

        def attempt(index):
            try:
                return store.consume_reset(
                    race_token, actor=f'acceptor-{index}',
                    at=BASE + 300 * SECOND)
            except resets.PasswordResetTokenError as exc:
                return exc

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(attempt, range(8)))
        winners = [item for item in results if isinstance(item, dict)]
        failures = [item for item in results
                    if isinstance(item, resets.PasswordResetTokenError)]
        self.assertEqual(len(winners), 1)
        self.assertEqual(len(failures), 7)
        self.assertEqual(winners[0]['reset_id'], race_id)
        race_events = store.list_events(TENANT_A, race_id, limit=500)
        self.assertEqual([row['action'] for row in race_events],
                         ['requested', 'consumed'])
        self.assertEqual(len(store.list_events(
            TENANT_A, action='consumed', limit=500)), 2)


class ListingPersistenceHygieneTests(unittest.TestCase):
    def test_list_filters_pagination_summary_isolation_and_history(self):
        clock = FakeClock(BASE)
        store = resets.PilotPasswordResetRegistry(
            ':memory:', now=clock, id_generator=DeterministicIds(),
            token_generator=DeterministicTokens())
        self.addCleanup(store.close)
        times = (BASE, BASE - 1000 * SECOND, BASE - 200 * SECOND,
                 BASE + 100 * SECOND, BASE + 200 * SECOND)
        created = []
        for index, at in enumerate(times):
            result = store.request_reset(
                TENANT_A, account_label=f'Synthetic Account {index}',
                actor=f'actor-{index}', at=at)
            created.append(result)
        store.consume_reset(
            created[2]['reset_token'], actor='consumer', at=BASE)
        store.revoke_reset(
            TENANT_A, created[3]['reset']['reset_id'],
            actor='revoke-admin', at=BASE + 200 * SECOND)
        tenant_b = store.request_reset(
            TENANT_B, account_label='Synthetic Account 0', actor='actor-b',
            at=BASE - 300 * SECOND)
        eval_at = BASE + 500 * SECOND
        expected_order = [
            created[index]['reset']['reset_id']
            for index in (4, 3, 0, 2, 1)]
        listed = store.list_resets(TENANT_A, limit=500, at=eval_at)
        self.assertEqual(listed['count'], 5)
        self.assertEqual(listed['evaluated_at'], iso(eval_at))
        self.assertEqual([item['reset_id'] for item in listed['items']],
                         expected_order)
        by_id = {item['reset_id']: item for item in listed['items']}
        statuses = [by_id[created[index]['reset']['reset_id']]['status']
                    for index in (4, 3, 0, 2, 1)]
        self.assertEqual(statuses,
                         ['active', 'revoked', 'active', 'consumed',
                          'expired'])
        self.assertEqual(store.list_resets(
            TENANT_B, at=BASE - 300 * SECOND)['items'],
            [tenant_b['reset']])
        self.assertEqual(store.get_reset(
            TENANT_A, created[0]['reset']['reset_id'], at=eval_at),
            by_id[created[0]['reset']['reset_id']])
        self.assertIsNone(store.get_reset(
            TENANT_A, tenant_b['reset']['reset_id'], at=eval_at))
        self.assertIsNone(store.get_reset(TENANT_C, created[0]['reset']['reset_id']))
        self.assertEqual(store.list_resets(TENANT_C)['items'], [])

        def listed_ids(**kwargs):
            return [item['reset_id'] for item in store.list_resets(
                TENANT_A, limit=500, at=eval_at, **kwargs)['items']]

        self.assertEqual(listed_ids(status='active'),
                         [created[4]['reset']['reset_id'],
                          created[0]['reset']['reset_id']])
        self.assertEqual(listed_ids(status='expired'),
                         [created[1]['reset']['reset_id']])
        self.assertEqual(listed_ids(status='consumed'),
                         [created[2]['reset']['reset_id']])
        self.assertEqual(listed_ids(status='revoked'),
                         [created[3]['reset']['reset_id']])
        self.assertEqual(
            listed_ids(account_label='  SYNTHETIC   ACCOUNT 0  '),
            [created[0]['reset']['reset_id']])
        self.assertEqual(
            listed_ids(account_label='synthetic account 4', status='active'),
            [created[4]['reset']['reset_id']])
        for offset in range(len(expected_order) + 2):
            page = store.list_resets(
                TENANT_A, limit=1, offset=offset, at=eval_at)
            self.assertEqual([item['reset_id'] for item in page['items']],
                             expected_order[offset:offset + 1])
        self.assertEqual(
            store.list_resets(TENANT_A, limit=500, offset=100000, at=eval_at),
            {'items': [], 'count': 0, 'evaluated_at': iso(eval_at)})
        for bad_limit in (0, -1, 501, True, '2', 1.0, None):
            with self.assertRaises(
                    resets.PasswordResetValidationError) as caught:
                store.list_resets(TENANT_A, limit=bad_limit)
            self.assertEqual(str(caught.exception),
                             'limit must be an integer from 1 to 500')
        for bad_offset in (-1, 100001, True, '0', 1.0):
            with self.assertRaises(
                    resets.PasswordResetValidationError) as caught:
                store.list_resets(TENANT_A, offset=bad_offset)
            self.assertEqual(str(caught.exception),
                             'offset must be an integer from 0 to 100000')
        with self.assertRaises(resets.PasswordResetValidationError) as caught:
            store.list_resets(TENANT_A, status='revoked_old')
        self.assertEqual(
            str(caught.exception),
            'status must be one of: active, expired, consumed, revoked')
        with self.assertRaises(resets.PasswordResetValidationError) as caught:
            store.list_resets(TENANT_A, account_label=PII_MARKER)
        self.assertEqual(
            str(caught.exception),
            'account_label must not contain secret or personal data')
        for bad_id in ('', 'rst_', 'rst_123', 'RST_' + 'a' * 24,
                       'rst_' + 'G' * 24, 123, None, []):
            with self.assertRaises(
                    resets.PasswordResetValidationError) as caught:
                store.get_reset(TENANT_A, bad_id)
            self.assertEqual(str(caught.exception), 'reset_id is invalid')
        for bad_tenant in (None, '', 'bad tenant'):
            with self.assertRaises(
                    resets.PasswordResetValidationError) as caught:
                store.list_resets(bad_tenant)
            self.assertEqual(str(caught.exception),
                             'A valid tenant_id is required')

        self.assertEqual(store.status_summary(TENANT_A, at=eval_at), {
            'tenant_id': TENANT_A,
            'evaluated_at': iso(eval_at),
            'total': 5,
            'active': 2,
            'expired': 1,
            'consumed': 1,
            'revoked': 1,
        })
        self.assertEqual(store.status_summary(TENANT_B, at=BASE)['total'], 1)
        self.assertEqual(store.status_summary(TENANT_C, at=eval_at)['total'], 0)

        history_a = store.list_events(TENANT_A, limit=500)
        self.assertEqual(len(history_a), 7)
        self.assertEqual([row['event_id'] for row in history_a],
                         sorted(row['event_id'] for row in history_a))
        self.assertTrue(all(row['tenant_id'] == TENANT_A
                            for row in history_a))
        self.assertEqual([row['action'] for row in history_a],
                         ['requested'] * 5 + ['consumed', 'revoked'])
        self.assertEqual(
            [row['reset_id'] for row in history_a[:5]],
            [created[index]['reset']['reset_id'] for index in range(5)])
        self.assertEqual(
            [row['action'] for row in store.list_events(
                TENANT_A, created[2]['reset']['reset_id'])],
            ['requested', 'consumed'])
        self.assertEqual(
            len(store.list_events(TENANT_A, action='requested', limit=500)),
            5)
        self.assertEqual(
            [row['reset_id'] for row in store.list_events(
                TENANT_A, action='consumed', limit=500)],
            [created[2]['reset']['reset_id']])
        self.assertEqual(
            [row['reset_id'] for row in store.list_events(
                TENANT_A, action='revoked', limit=500)],
            [created[3]['reset']['reset_id']])
        for offset in range(len(history_a) + 2):
            page = store.list_events(TENANT_A, limit=2, offset=offset)
            self.assertEqual(page, history_a[offset:offset + 2])
        self.assertEqual(store.list_events(
            TENANT_A, limit=500, offset=100000), [])
        self.assertEqual(store.list_history(TENANT_A, limit=500), history_a)
        self.assertEqual(store.list_audit(TENANT_A, limit=500), history_a)
        self.assertEqual(store.reset_history(TENANT_A, limit=500), history_a)
        history_b = store.list_events(TENANT_B, limit=500)
        self.assertEqual(len(history_b), 1)
        self.assertEqual(history_b[0]['tenant_id'], TENANT_B)
        self.assertEqual(store.list_events(TENANT_C), [])
        with self.assertRaises(resets.PasswordResetValidationError) as caught:
            store.list_events(TENANT_A, action='accepted')
        self.assertEqual(str(caught.exception),
                         'action must be one of: requested, consumed, revoked')
        with self.assertRaises(resets.PasswordResetValidationError) as caught:
            store.list_events(TENANT_A, 'bad')
        self.assertEqual(str(caught.exception), 'reset_id is invalid')
        for bad_limit in (0, 501, True, '2'):
            with self.assertRaises(
                    resets.PasswordResetValidationError) as caught:
                store.list_events(TENANT_A, limit=bad_limit)
            self.assertEqual(str(caught.exception),
                             'limit must be an integer from 1 to 500')
        for bad_offset in (-1, 100001, True, '0'):
            with self.assertRaises(
                    resets.PasswordResetValidationError) as caught:
                store.list_events(TENANT_A, offset=bad_offset)
            self.assertEqual(str(caught.exception),
                             'offset must be an integer from 0 to 100000')
        tokens = [value['reset_token'] for value in created]
        tokens.append(tenant_b['reset_token'])
        serialized = json.dumps(
            listed['items'] + history_a + history_b, sort_keys=True)
        for token in tokens:
            self.assertNotIn(token, serialized)
        self.assertNotIn(SECRET_MARKER, serialized)
        self.assertNotIn(PII_MARKER, serialized)

    def test_persistence_perms_schema_raw_bytes_triggers_and_closed(self):
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp)
            path = root / 'private-resets' / 'pilot.sqlite3'
            clock = FakeClock(BASE)
            store = resets.PilotPasswordResetRegistry(
                path, now=clock, id_generator=DeterministicIds(),
                token_generator=DeterministicTokens())
            self.addCleanup(store.close)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
            first = store.request_reset(
                TENANT_A, account_label='Synthetic Persisted One', actor='ops')
            raw1 = first['reset_token']
            eid1 = first['reset']['reset_id']
            second = store.request_reset(
                TENANT_A, account_label='Synthetic Persisted Two', actor='ops',
                at=BASE + 61 * SECOND)
            raw2 = second['reset_token']
            eid2 = second['reset']['reset_id']
            consumed = store.consume_reset(
                raw2, actor='ops', at=BASE + 62 * SECOND)
            self.assertEqual(consumed['status'], 'consumed')
            history_before = store.list_events(TENANT_A, limit=500)
            self.assertEqual([row['action'] for row in history_before],
                             ['requested', 'requested', 'consumed'])
            self.assertNotIn(raw1, json.dumps(history_before, sort_keys=True))
            self.assertNotIn(raw2, json.dumps(history_before, sort_keys=True))
            for raw in (raw1, raw2):
                self.assertNotIn(raw.encode('ascii'), path.read_bytes())
            self.assertNotIn(SECRET_MARKER.encode('utf-8'), path.read_bytes())
            self.assertNotIn(PII_MARKER.encode('utf-8'), path.read_bytes())

            columns = set()
            for table in (resets.RESETS_TABLE, resets.EVENTS_TABLE):
                columns.update(
                    row[1] for row in store._db.execute(
                        f'PRAGMA table_info({table})'))
            for forbidden in (
                    'plaintext', 'raw_token', 'reset_token', 'token_plain',
                    'secret', 'password', 'email', 'phone', 'address',
                    'customer', 'contact', 'price', 'cost', 'currency',
                    'authority', 'notes'):
                self.assertFalse(any(forbidden in column.lower()
                                     for column in columns), columns)
            self.assertEqual(columns, {
                'tenant_id', 'reset_id', 'account_label',
                'account_label_key', 'token_hash', 'created_at',
                'created_by', 'updated_at', 'updated_by', 'expires_at',
                'consumed_at', 'consumed_by', 'revoked_at', 'revoked_by',
                'revision', 'event_id', 'action', 'actor', 'at', 'detail',
            })
            self.assertEqual(len(columns), 20)
            token_hashes = {
                row['token_hash'] for row in store._db.execute(
                    'SELECT token_hash FROM pilot_password_resets')}
            self.assertEqual(token_hashes, {
                hashlib.sha256(raw1.encode('ascii')).hexdigest(),
                hashlib.sha256(raw2.encode('ascii')).hexdigest(),
            })

            store.close()
            store.close()
            reopened = resets.PilotPasswordResetRegistry(
                path, now=lambda: BASE + 62 * SECOND)
            self.addCleanup(reopened.close)
            self.assertEqual(
                reopened.get_reset(TENANT_A, eid1, at=BASE),
                first['reset'])
            self.assertEqual(
                reopened.get_reset(TENANT_A, eid2, at=BASE + 62 * SECOND),
                consumed)
            reopened_history = reopened.list_events(TENANT_A, limit=500)
            self.assertEqual(reopened_history, history_before)

            # Triggers: retain resets, protect immutable/terminal fields and
            # append-only events.
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'DELETE FROM pilot_password_resets WHERE reset_id=?',
                    (eid1,))
            reopened._db.rollback()
            for column, value in (
                    ('tenant_id', TENANT_B),
                    ('reset_id', INV_B),
                    ('account_label', 'Tampered Account'),
                    ('account_label_key', 'tampered account'),
                    ('created_at', iso(BASE + SECOND)),
                    ('created_by', 'mallory'),
                    ('expires_at', iso(BASE + TTL + TTL))):
                with self.assertRaises(sqlite3.Error):
                    reopened._db.execute(
                        'UPDATE pilot_password_resets SET '
                        f'{column}=?, revision=revision+1'
                        ' WHERE reset_id=?', (value, eid1))
                reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'UPDATE pilot_password_resets SET token_hash=?,'
                    ' revision=revision+1 WHERE reset_id=?',
                    (hashlib.sha256(b'tampered').hexdigest(), eid1))
            reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'UPDATE pilot_password_resets SET revision=1'
                    ' WHERE reset_id=?', (eid1,))
            reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'UPDATE pilot_password_resets SET consumed_at=?,'
                    ' consumed_by=?, revoked_at=?, revoked_by=?,'
                    ' revision=revision+1 WHERE reset_id=?',
                    (iso(BASE), 'x', iso(BASE), 'y', eid1))
            reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'UPDATE pilot_password_resets SET updated_at=?,'
                    ' revision=revision+1 WHERE reset_id=?',
                    (iso(BASE + SECOND), eid2))
            reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'UPDATE pilot_password_reset_events SET actor=?'
                    ' WHERE event_id=1', ('mallory',))
            reopened._db.rollback()
            with self.assertRaises(sqlite3.Error):
                reopened._db.execute(
                    'DELETE FROM pilot_password_reset_events'
                    ' WHERE event_id=1')
            reopened._db.rollback()
            self.assertEqual(reopened.list_events(TENANT_A, limit=500),
                             history_before)
            reopened.close()
            for raw in (raw1, raw2):
                self.assertNotIn(raw.encode('ascii'), path.read_bytes())

        closed = resets.PilotPasswordResetRegistry(
            ':memory:', now=FakeClock(BASE), id_generator=DeterministicIds(),
            token_generator=DeterministicTokens())
        entry = closed.request_reset(
            TENANT_A, account_label='Synthetic Closed Account')
        entry_id = entry['reset']['reset_id']
        entry_token = entry['reset_token']
        closed.close()
        closed.close()
        calls = (
            lambda: closed.request_reset(
                TENANT_A, account_label='Synthetic Closed Account'),
            lambda: closed.get_reset(TENANT_A, entry_id),
            lambda: closed.list_resets(TENANT_A),
            lambda: closed.status_summary(TENANT_A),
            lambda: closed.consume_reset(entry_token),
            lambda: closed.verify_reset(entry_token),
            lambda: closed.revoke_reset(TENANT_A, entry_id),
            lambda: closed.list_events(TENANT_A),
            lambda: closed.list_audit(TENANT_A),
        )
        for call in calls:
            with self.assertRaises(resets.PasswordResetStorageError) as caught:
                call()
            self.assertEqual(str(caught.exception),
                             'Password reset registry storage unavailable')

    def test_clock_formats_import_ast_and_honesty_hygiene(self):
        plus8 = timezone(timedelta(hours=8))
        aware = resets.PilotPasswordResetRegistry(
            ':memory:', now=lambda: BASE.astimezone(plus8),
            id_generator=DeterministicIds(),
            token_generator=DeterministicTokens())
        self.addCleanup(aware.close)
        aware_created = aware.request_reset(
            TENANT_A, account_label='Synthetic Clock Account')
        self.assertEqual(aware_created['reset']['created_at'], iso(BASE))
        self.assertEqual(aware_created['reset']['expires_at'],
                         iso(BASE + TTL))
        epoch = resets.PilotPasswordResetRegistry(
            ':memory:', now=lambda: BASE.timestamp(),
            id_generator=DeterministicIds(),
            token_generator=DeterministicTokens())
        self.addCleanup(epoch.close)
        self.assertEqual(epoch.request_reset(
            TENANT_A, account_label='Synthetic Clock Account'
        )['reset']['created_at'], iso(BASE))
        iso_clock = resets.PilotPasswordResetRegistry(
            ':memory:', now=lambda: '2026-12-22T08:00:00+08:00',
            id_generator=DeterministicIds(),
            token_generator=DeterministicTokens())
        self.addCleanup(iso_clock.close)
        self.assertEqual(iso_clock.request_reset(
            TENANT_A, account_label='Synthetic Clock Account'
        )['reset']['created_at'], iso(BASE))

        override = resets.PilotPasswordResetRegistry(
            ':memory:', now=FakeClock('bad clock value'),
            id_generator=DeterministicIds(),
            token_generator=DeterministicTokens())
        self.addCleanup(override.close)
        explicit = override.request_reset(
            TENANT_A, account_label='Synthetic Explicit Clock',
            at=(BASE + 5 * SECOND).astimezone(plus8))
        self.assertEqual(explicit['reset']['created_at'],
                         iso(BASE + 5 * SECOND))
        self.assertEqual(explicit['reset']['expires_at'],
                         iso(BASE + 5 * SECOND + TTL))
        self.assertEqual(explicit['reset']['evaluated_at'],
                         iso(BASE + 5 * SECOND))

        source = Path(resets.__file__).read_text(encoding='utf-8')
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
            're', 'secrets', 'sqlite3', 'threading', 'time', 'unicodedata',
            'tenant_auth',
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

        self.assertIn('NOT YET READY FOR PILOTS', resets.__doc__)
        self.assertIn('email_sent=False', resets.__doc__)
        self.assertIn('account_lookup_performed=False', resets.__doc__)
        self.assertIn("'token_plaintext_stored': False", source)
        self.assertIn("'email_sent': False", source)
        self.assertIn("'account_lookup_performed': False", source)
        self.assertIn("'external_calls': 0", source)
        payload = aware_created['reset']
        self.assertIs(payload['token_plaintext_stored'], False)
        self.assertEqual(payload['token_hash_algorithm'], 'sha256')
        self.assertIs(payload['email_sent'], False)
        self.assertIs(payload['account_lookup_performed'], False)
        self.assertEqual(payload['external_calls'], 0)
        self.assertNotIn('token', payload)
        self.assertNotIn('token_hash', payload)
        self.assertNotIn(SECRET_MARKER, json.dumps(
            [payload, aware.list_events(TENANT_A)], sort_keys=True))
        self.assertNotIn(PII_MARKER, json.dumps(
            [payload, aware.list_events(TENANT_A)], sort_keys=True))


if __name__ == '__main__':
    unittest.main()
