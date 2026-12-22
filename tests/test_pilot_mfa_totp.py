"""A445 deterministic synthetic tests for pilot MFA TOTP enrolment backend.

Temp SQLite/in-memory fixtures, synthetic secrets/codes and injected clocks
only; no real credentials, emails, customers, prices, network, provider,
deployment or package calls. Covers RFC 6238 SHA-1 vectors, server-side secret
generation/storage boundary, enrol/confirm/disable/re-enrol lifecycle, bounded
verification window, atomic replay protection, single-use hashed recovery
codes, strict tenant+user isolation, append-only audit triggers, private
storage permissions, fixed secret-free errors and stdlib-only imports.
"""
import ast
import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import math
from pathlib import Path
import sqlite3
import stat
import sys
import tempfile
import unittest

from corridor_lifeline import pilot_mfa_totp as mfa

BASE = datetime(2026, 12, 22, 0, 0, 0, tzinfo=timezone.utc)
STEP = timedelta(seconds=30)
SECOND = timedelta(seconds=1)
RFC_SECRET = 'GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ'
SECRET_MARKER = 'SYNTHETIC-A445-SECRET-MARKER-73'
CODE_MARKER = '123456-' + SECRET_MARKER
RECOVERY_MARKER = 'AAAA-BBBB-CCCC-' + 'DDDD'
TENANT_A = 'tenant_alpha'
TENANT_B = 'tenant_beta'
TENANT_C = 'tenant_gamma'
USER_1 = 'usr_alpha_one'
USER_2 = 'usr_alpha_two'
USER_3 = 'usr_beta_one'

ENROLMENT_KEYS = {
    'tenant_id', 'user_id', 'status', 'is_pending', 'is_active',
    'is_disabled', 'algorithm', 'digits', 'period_seconds', 'window_steps',
    'created_at', 'created_by', 'updated_at', 'updated_by', 'confirmed_at',
    'confirmed_by', 'disabled_at', 'disabled_by', 'last_accepted_counter',
    'recovery_codes_remaining', 'revision', 'secret_material_included',
    'secret_storage', 'recovery_code_hash_algorithm', 'external_calls',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'user_id', 'action', 'actor', 'at', 'detail',
}


class FakeClock:
    def __init__(self, value):
        self.value = value

    def __call__(self):
        return self.value


class DeterministicSecrets:
    def __init__(self, values=None):
        self._values = list(values) if values is not None else None
        self._index = 0

    def __call__(self):
        if self._values is not None:
            value = self._values[self._index]
            self._index += 1
            return value
        value = synthetic_secret(self._index)
        self._index += 1
        return value


class DeterministicRecoveryCodes:
    def __init__(self, values=None):
        self._values = list(values) if values is not None else None
        self._index = 0

    def __call__(self):
        if self._values is not None:
            value = self._values[self._index]
            self._index += 1
            return value
        value = recovery_code_for(self._index)
        self._index += 1
        return value


def synthetic_secret(index):
    raw = f'A445 synthetic test secret {index:03d}'.encode('ascii')
    return base64.b32encode(raw).decode('ascii').rstrip('=')


def recovery_code_for(index):
    raw = f'{index:016X}'
    return '-'.join(raw[offset:offset + 4] for offset in range(0, 16, 4))


def counter_for(at, offset=0):
    return int(at.timestamp()) // 30 + offset


def code_for(secret, at, offset=0):
    key = base64.b32decode(
        secret + '=' * ((8 - len(secret) % 8) % 8))
    counter = counter_for(at, offset)
    digest = hmac.new(key, counter.to_bytes(8, 'big'), hashlib.sha1).digest()
    start = digest[-1] & 0x0F
    value = int.from_bytes(digest[start:start + 4], 'big') & 0x7FFFFFFF
    return f'{value % 1000000:06d}'


def make_store(testcase, *, path=':memory:', clock_value=BASE, **kwargs):
    kwargs.setdefault('now', FakeClock(clock_value))
    kwargs.setdefault('secret_generator', DeterministicSecrets())
    kwargs.setdefault('recovery_code_generator', DeterministicRecoveryCodes())
    store = mfa.PilotMFATOTPStore(path, **kwargs)
    testcase.addCleanup(store.close)
    return store


def enrol_and_confirm(store, tenant_id=TENANT_A, user_id=USER_1, *, at=BASE):
    enrolled = store.enrol(tenant_id, user_id, at=at)
    confirmed = store.confirm_enrolment(
        tenant_id, user_id, code_for(enrolled['secret'], at), at=at)
    return enrolled, confirmed


class ConstructorStorageAndRfcTests(unittest.TestCase):
    def test_constants_aliases_constructor_validation_and_generators(self):
        self.assertEqual(mfa.ENROLMENTS_TABLE, 'pilot_mfa_totp')
        self.assertEqual(mfa.RECOVERY_CODES_TABLE,
                         'pilot_mfa_recovery_codes')
        self.assertEqual(mfa.EVENTS_TABLE, 'pilot_mfa_events')
        self.assertEqual(mfa.ENROLMENT_STATUSES,
                         ('pending', 'active', 'disabled'))
        self.assertEqual(mfa.EVENT_ACTIONS, (
            'enrolment_started', 'enrolment_confirmed',
            'enrolment_disabled', 'totp_verified', 'recovery_code_used'))
        self.assertEqual(mfa.TOTP_ALGORITHM, 'SHA1')
        self.assertEqual(mfa.TOTP_DIGITS, 6)
        self.assertEqual(mfa.TOTP_PERIOD_SECONDS, 30)
        self.assertEqual(mfa.TOTP_SECRET_BYTES, 20)
        self.assertEqual(mfa.DEFAULT_WINDOW_STEPS, 1)
        self.assertEqual(mfa.MAX_WINDOW_STEPS, 2)
        self.assertEqual(mfa.DEFAULT_RECOVERY_CODE_COUNT, 10)
        self.assertEqual(mfa.MAX_RECOVERY_CODE_COUNT, 20)
        self.assertEqual(mfa.DEFAULT_MAX_ENROLMENTS_PER_TENANT, 5000)
        self.assertEqual(mfa.HARD_MAX_ENROLMENTS_PER_TENANT, 20000)
        self.assertEqual(mfa.MAX_LIST_LIMIT, 500)
        self.assertEqual(mfa.MAX_LIST_OFFSET, 100000)
        self.assertEqual(mfa.REDACTED, '[REDACTED]')
        self.assertEqual(mfa.INVALID_CODE_MESSAGE,
                         'Invalid or expired verification code')
        self.assertIs(mfa.TenantMFATOTPStore, mfa.PilotMFATOTPStore)
        self.assertIs(mfa.PilotMFATOTPRegistry, mfa.PilotMFATOTPStore)
        self.assertEqual(mfa.MFATOTPValidationError.status, 422)
        self.assertEqual(mfa.MFATOTPConflictError.status, 409)
        self.assertEqual(mfa.MFATOTPNotFoundError.status, 404)
        self.assertEqual(mfa.MFATOTPStateError.status, 409)
        self.assertEqual(mfa.MFATOTPVerificationError.status, 401)
        self.assertEqual(mfa.MFATOTPLimitError.status, 409)
        self.assertEqual(mfa.MFATOTPStorageError.status, 503)

        for bad_now in (42, 'clock', []):
            with self.assertRaises(mfa.MFATOTPValidationError):
                mfa.PilotMFATOTPStore(':memory:', now=bad_now)
        for bad_window in (-1, 3, True, 1.0, '1', None):
            with self.assertRaises(mfa.MFATOTPValidationError) as caught:
                mfa.PilotMFATOTPStore(':memory:', window_steps=bad_window)
            self.assertIn('window_steps', str(caught.exception))
        for bad_count in (0, -1, 21, True, 1.5, '10'):
            with self.assertRaises(mfa.MFATOTPValidationError) as caught:
                mfa.PilotMFATOTPStore(
                    ':memory:', recovery_code_count=bad_count)
            self.assertIn('recovery_code_count', str(caught.exception))
        for bad_max in (None, 0, -1, True, 1.5, '2', 20001):
            with self.assertRaises(mfa.MFATOTPValidationError) as caught:
                mfa.PilotMFATOTPStore(
                    ':memory:', max_enrolments_per_tenant=bad_max)
            self.assertIn('max_enrolments_per_tenant',
                          str(caught.exception))
        for kw in ('secret_generator', 'recovery_code_generator'):
            for bad_gen in (42, 'ids', []):
                with self.assertRaises(mfa.MFATOTPValidationError):
                    mfa.PilotMFATOTPStore(':memory:', **{kw: bad_gen})

        # Invalid/raising secret generator never writes a row/event or echoes.
        for generator in (
                lambda: 'not-a-valid-secret',
                lambda: SECRET_MARKER,
                lambda: (_ for _ in ()).throw(
                    RuntimeError('generator failed ' + SECRET_MARKER))):
            store = mfa.PilotMFATOTPStore(
                ':memory:', now=FakeClock(BASE),
                secret_generator=generator)
            self.addCleanup(store.close)
            with self.assertRaises(
                    mfa.MFATOTPValidationError) as caught:
                store.enrol(TENANT_A, USER_1)
            self.assertEqual(
                str(caught.exception), 'MFA secret generator is invalid')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            self.assertIsNone(store.get_enrolment(TENANT_A, USER_1))
            self.assertEqual(store.list_events(TENANT_A), [])

        # Invalid/raising recovery generator rolls back confirmation.
        for generator in (
                lambda: 'BAD-CODE',
                lambda: 'aaaa-bbbb-cccc-dddd',
                lambda: SECRET_MARKER,
                lambda: (_ for _ in ()).throw(
                    RuntimeError('generator failed ' + SECRET_MARKER))):
            store = mfa.PilotMFATOTPStore(
                ':memory:', now=FakeClock(BASE),
                secret_generator=DeterministicSecrets([synthetic_secret(0)]),
                recovery_code_generator=generator)
            self.addCleanup(store.close)
            secret = store.enrol(TENANT_A, USER_1)['secret']
            with self.assertRaises(
                    mfa.MFATOTPValidationError) as caught:
                store.confirm_enrolment(
                    TENANT_A, USER_1, code_for(secret, BASE))
            self.assertEqual(
                str(caught.exception),
                'MFA recovery code generator is invalid')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            pending = store.get_enrolment(TENANT_A, USER_1)
            self.assertEqual(pending['status'], 'pending')
            self.assertEqual(pending['revision'], 1)
            self.assertIsNone(pending['last_accepted_counter'])
            self.assertEqual(pending['recovery_codes_remaining'], 0)
            self.assertEqual(
                [event['action'] for event in store.list_events(TENANT_A)],
                ['enrolment_started'])
            raw = store._db.execute(
                'SELECT COUNT(*) FROM pilot_mfa_recovery_codes').fetchone()[0]
            self.assertEqual(raw, 0)

        # Exhausted recovery-code collisions fail safely and roll back.
        colliding = mfa.PilotMFATOTPStore(
            ':memory:', now=FakeClock(BASE),
            recovery_code_count=2,
            secret_generator=DeterministicSecrets([synthetic_secret(0)]),
            recovery_code_generator=lambda: recovery_code_for(0))
        self.addCleanup(colliding.close)
        secret = colliding.enrol(TENANT_A, USER_1)['secret']
        with self.assertRaises(mfa.MFATOTPStorageError) as caught:
            colliding.confirm_enrolment(
                TENANT_A, USER_1, code_for(secret, BASE))
        self.assertEqual(str(caught.exception),
                         'Could not allocate recovery codes')
        self.assertEqual(
            colliding.get_enrolment(TENANT_A, USER_1)['status'], 'pending')

    def test_private_storage_permissions_paths_persistence_and_close(self):
        with tempfile.TemporaryDirectory() as raw_tmp:
            root = Path(raw_tmp) / 'private'
            db_path = root / 'pilot.sqlite3'
            store = mfa.PilotMFATOTPStore(
                db_path, now=FakeClock(BASE),
                secret_generator=DeterministicSecrets(),
                recovery_code_generator=DeterministicRecoveryCodes())
            self.assertEqual(stat.S_IMODE(root.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(db_path.stat().st_mode), 0o600)
            enrolled = store.enrol(TENANT_A, USER_1)
            confirmed = store.confirm_enrolment(
                TENANT_A, USER_1, code_for(enrolled['secret'], BASE))
            raw_row = store._db.execute(
                'SELECT totp_secret FROM pilot_mfa_totp WHERE tenant_id=?'
                ' AND user_id=?', (TENANT_A, USER_1)).fetchone()
            self.assertEqual(raw_row['totp_secret'], enrolled['secret'])
            raw_recovery = store._db.execute(
                'SELECT code_hash FROM pilot_mfa_recovery_codes'
                ' WHERE tenant_id=? AND user_id=? ORDER BY code_index',
                (TENANT_A, USER_1)).fetchall()
            self.assertEqual(
                [row['code_hash'] for row in raw_recovery],
                [hashlib.sha256(code.encode('ascii')).hexdigest()
                 for code in confirmed['recovery_codes']])
            store.close()
            store.close()

            reopened = mfa.PilotMFATOTPStore(
                db_path, now=FakeClock(BASE),
                secret_generator=DeterministicSecrets(),
                recovery_code_generator=DeterministicRecoveryCodes())
            self.addCleanup(reopened.close)
            record = reopened.get_enrolment(TENANT_A, USER_1)
            self.assertEqual(record['status'], 'active')
            self.assertEqual(record['recovery_codes_remaining'], 10)
            self.assertNotIn(enrolled['secret'], json.dumps(record))
            with self.assertRaises(mfa.MFATOTPStorageError) as caught:
                store.get_enrolment(TENANT_A, USER_1)
            self.assertEqual(str(caught.exception),
                             'MFA TOTP storage unavailable')

            real = Path(raw_tmp) / 'real.sqlite3'
            real.write_bytes(b'')
            link = Path(raw_tmp) / 'link.sqlite3'
            link.symlink_to(real)
            for bad_path in (
                    Path(raw_tmp), link, '', None, 123):
                with self.assertRaises(
                        mfa.MFATOTPStorageError) as caught:
                    mfa.PilotMFATOTPStore(bad_path)
                self.assertEqual(str(caught.exception),
                                 'MFA TOTP storage unavailable')

        with mfa.PilotMFATOTPStore(
                ':memory:', now=FakeClock(BASE),
                secret_generator=DeterministicSecrets(),
                recovery_code_generator=DeterministicRecoveryCodes()) as store:
            enrolled = store.enrol(TENANT_A, USER_1)
            self.assertEqual(enrolled['enrolment']['status'], 'pending')
        with self.assertRaises(mfa.MFATOTPStorageError):
            store.list_enrolments(TENANT_A)

    def test_rfc6238_sha1_vectors_helper_validation_and_default_secret(self):
        self.assertEqual(
            base64.b32decode(RFC_SECRET).decode('ascii'),
            '12345678901234567890')
        vectors = {
            59: '287082',
            1111111109: '081804',
            1111111111: '050471',
            1234567890: '005924',
            2000000000: '279037',
            20000000000: '353130',
        }
        for epoch, expected in vectors.items():
            moment = datetime.fromtimestamp(epoch, timezone.utc)
            self.assertEqual(mfa.totp_code(RFC_SECRET, moment), expected)
            self.assertEqual(code_for(RFC_SECRET, moment), expected)
        self.assertEqual(
            mfa.totp_code(
                RFC_SECRET, datetime.fromtimestamp(59, timezone.utc)),
            mfa.totp_code(
                RFC_SECRET, datetime.fromtimestamp(59, timezone.utc)))
        plus8 = timezone(timedelta(hours=8))
        self.assertEqual(
            mfa.totp_code(RFC_SECRET, BASE.astimezone(plus8)),
            code_for(RFC_SECRET, BASE))
        self.assertEqual(
            mfa.totp_code(RFC_SECRET, BASE.timestamp()),
            code_for(RFC_SECRET, BASE))

        for bad_secret in (
                '', 'abc', 'not-base32!', RFC_SECRET.lower(),
                SECRET_MARKER, None, 123, 'A' * 15):
            with self.assertRaises(mfa.MFATOTPValidationError) as caught:
                mfa.totp_code(bad_secret, BASE)
            self.assertEqual(str(caught.exception),
                             'TOTP secret is invalid')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_at in (
                'bad', datetime(2026, 12, 22), True, [], None,
                SECRET_MARKER, '2026-12-22T00:00:00', math.nan):
            with self.assertRaises(mfa.MFATOTPValidationError) as caught:
                mfa.totp_code(RFC_SECRET, bad_at)
            self.assertEqual(
                str(caught.exception),
                'at must be a timezone-aware timestamp')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        with self.assertRaises(mfa.MFATOTPValidationError) as caught:
            mfa.totp_code(
                RFC_SECRET, datetime(1960, 1, 1, tzinfo=timezone.utc))
        self.assertEqual(str(caught.exception),
                         'at must be after the Unix epoch')

        generated = make_store(self, secret_generator=None)
        one = generated.enrol(TENANT_A, USER_1)
        two = generated.enrol(TENANT_A, USER_2)
        for secret in (one['secret'], two['secret']):
            self.assertEqual(len(secret), 32)
            self.assertIsNotNone(mfa._SECRET_RE.fullmatch(secret))
            self.assertEqual(base64.b32decode(secret), base64.b32decode(secret))
        self.assertNotEqual(one['secret'], two['secret'])
        self.assertEqual(
            mfa.totp_code(one['secret'], BASE), code_for(one['secret'], BASE))

    def test_module_is_stdlib_only_and_has_no_logging_or_network_imports(self):
        source = Path(mfa.__file__).read_text(encoding='utf-8')
        tree = ast.parse(source)
        imports = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imports.add(alias.name.split('.')[0])
            elif isinstance(node, ast.ImportFrom):
                if node.level == 0 and node.module:
                    imports.add(node.module.split('.')[0])
        allowed = set(sys.stdlib_module_names) | {'__future__'}
        self.assertEqual(imports - allowed, set())
        forbidden = {
            'requests', 'urllib', 'http', 'socket', 'smtplib', 'logging',
            'subprocess', 'ssl', 'ftplib', 'telnetlib', 'asyncio',
        }
        self.assertEqual(imports & forbidden, set())
        self.assertNotIn('.print(', source)
        self.assertNotIn('print(', source)


class LifecycleTests(unittest.TestCase):
    def test_enrol_confirm_disable_re_enrol_secret_and_audit_boundary(self):
        store = make_store(self)
        enrolled = store.enrol(
            TENANT_A, USER_1, actor='  ops-admin  ')
        self.assertEqual(set(enrolled), {'secret', 'enrolment'})
        secret = enrolled['secret']
        public = enrolled['enrolment']
        self.assertEqual(set(public), ENROLMENT_KEYS)
        self.assertEqual(public['tenant_id'], TENANT_A)
        self.assertEqual(public['user_id'], USER_1)
        self.assertEqual(public['status'], 'pending')
        self.assertIs(public['is_pending'], True)
        self.assertIs(public['is_active'], False)
        self.assertIs(public['is_disabled'], False)
        self.assertEqual(public['algorithm'], 'SHA1')
        self.assertEqual(public['digits'], 6)
        self.assertEqual(public['period_seconds'], 30)
        self.assertEqual(public['window_steps'], 1)
        self.assertEqual(public['created_at'],
                         BASE.isoformat(timespec='microseconds'))
        self.assertEqual(public['created_by'], 'ops-admin')
        self.assertEqual(public['updated_at'], public['created_at'])
        self.assertEqual(public['updated_by'], 'ops-admin')
        self.assertIsNone(public['confirmed_at'])
        self.assertIsNone(public['confirmed_by'])
        self.assertIsNone(public['disabled_at'])
        self.assertIsNone(public['disabled_by'])
        self.assertIsNone(public['last_accepted_counter'])
        self.assertEqual(public['recovery_codes_remaining'], 0)
        self.assertEqual(public['revision'], 1)
        self.assertIs(public['secret_material_included'], False)
        self.assertEqual(public['secret_storage'], 'private_sqlite')
        self.assertEqual(public['recovery_code_hash_algorithm'], 'sha256')
        self.assertEqual(public['external_calls'], 0)
        self.assertNotIn(secret, json.dumps(public, sort_keys=True))
        self.assertNotIn('totp_secret', public)
        self.assertNotIn('recovery_codes', public)

        events = store.list_events(TENANT_A)
        self.assertEqual(len(events), 1)
        self.assertEqual(set(events[0]), EVENT_KEYS)
        self.assertEqual(events[0]['action'], 'enrolment_started')
        self.assertEqual(events[0]['detail'], {
            'revision': 1, 'status': 'pending', 're_enrolment': False,
        })
        self.assertNotIn(secret, json.dumps(events, sort_keys=True))
        raw = store._db.execute(
            'SELECT totp_secret FROM pilot_mfa_totp WHERE tenant_id=?'
            ' AND user_id=?', (TENANT_A, USER_1)).fetchone()
        self.assertEqual(raw['totp_secret'], secret)

        with self.assertRaises(mfa.MFATOTPConflictError) as caught:
            store.enrol(TENANT_A, USER_1)
        self.assertEqual(str(caught.exception),
                         'MFA enrolment already pending')
        self.assertEqual(len(store.list_events(TENANT_A)), 1)

        wrong_code = '000000' if (
            code_for(secret, BASE) != '000000') else '111111'
        for bad_code in (
                code_for(secret, BASE, 2), wrong_code,
                '', '12345', '1234567', 'abcdef', 123456, None,
                CODE_MARKER):
            with self.assertRaises(
                    mfa.MFATOTPVerificationError) as caught:
                store.confirm_enrolment(TENANT_A, USER_1, bad_code)
            self.assertEqual(str(caught.exception),
                             mfa.INVALID_CODE_MESSAGE)
            self.assertNotIn(secret, str(caught.exception))
            self.assertNotIn(CODE_MARKER, str(caught.exception))
        still_pending = store.get_enrolment(TENANT_A, USER_1)
        self.assertEqual(still_pending['status'], 'pending')
        self.assertEqual(still_pending['revision'], 1)
        self.assertIsNone(still_pending['last_accepted_counter'])
        self.assertEqual(len(store.list_events(TENANT_A)), 1)

        confirm_code = code_for(secret, BASE)
        confirmed = store.confirm_enrolment(
            TENANT_A, USER_1, confirm_code, actor='ops-confirm')
        self.assertEqual(set(confirmed), {'enrolment', 'recovery_codes'})
        active = confirmed['enrolment']
        recovery_codes = confirmed['recovery_codes']
        self.assertEqual(set(active), ENROLMENT_KEYS)
        self.assertEqual(active['status'], 'active')
        self.assertIs(active['is_active'], True)
        self.assertEqual(active['confirmed_at'],
                         BASE.isoformat(timespec='microseconds'))
        self.assertEqual(active['confirmed_by'], 'ops-confirm')
        self.assertEqual(active['updated_by'], 'ops-confirm')
        self.assertEqual(active['last_accepted_counter'], counter_for(BASE))
        self.assertEqual(active['recovery_codes_remaining'], 10)
        self.assertEqual(active['revision'], 2)
        self.assertEqual(len(recovery_codes), 10)
        self.assertEqual(len(set(recovery_codes)), 10)
        for code in recovery_codes:
            self.assertIsNotNone(mfa._RECOVERY_CODE_RE.fullmatch(code))
        self.assertNotIn(secret, json.dumps(active, sort_keys=True))
        self.assertNotIn(confirm_code, json.dumps(active, sort_keys=True))
        for code in recovery_codes:
            self.assertNotIn(code, json.dumps(active, sort_keys=True))
        events = store.list_events(TENANT_A)
        self.assertEqual(
            [event['action'] for event in events],
            ['enrolment_started', 'enrolment_confirmed'])
        self.assertEqual(events[1]['detail'], {
            'revision': 2, 'recovery_codes_issued': 10, 'window_steps': 1,
        })
        events_text = json.dumps(events, sort_keys=True)
        self.assertNotIn(secret, events_text)
        self.assertNotIn(confirm_code, events_text)
        for code in recovery_codes:
            self.assertNotIn(code, events_text)
            self.assertNotIn(
                hashlib.sha256(code.encode('ascii')).hexdigest(), events_text)
        raw_codes = store._db.execute(
            'SELECT code_index, code_hash, used_at FROM '
            'pilot_mfa_recovery_codes WHERE tenant_id=? AND user_id=?'
            ' ORDER BY code_index', (TENANT_A, USER_1)).fetchall()
        self.assertEqual(len(raw_codes), 10)
        for index, row in enumerate(raw_codes):
            self.assertEqual(row['code_index'], index)
            self.assertEqual(
                row['code_hash'],
                hashlib.sha256(
                    recovery_codes[index].encode('ascii')).hexdigest())
            self.assertIsNone(row['used_at'])

        with self.assertRaises(mfa.MFATOTPStateError) as caught:
            store.confirm_enrolment(TENANT_A, USER_1, confirm_code)
        self.assertEqual(str(caught.exception),
                         'MFA enrolment is not pending')
        with self.assertRaises(mfa.MFATOTPConflictError) as caught:
            store.enrol(TENANT_A, USER_1)
        self.assertEqual(str(caught.exception),
                         'MFA enrolment already active')

        # Confirmation consumed the counter: same code cannot replay.
        with self.assertRaises(mfa.MFATOTPVerificationError) as caught:
            store.verify_totp(TENANT_A, USER_1, confirm_code, at=BASE)
        self.assertEqual(str(caught.exception), mfa.INVALID_CODE_MESSAGE)
        unchanged = store.get_enrolment(TENANT_A, USER_1)
        self.assertEqual(unchanged['last_accepted_counter'],
                         counter_for(BASE))
        self.assertEqual(len(store.list_events(TENANT_A)), 2)
        next_at = BASE + STEP
        verified = store.verify_totp(
            TENANT_A, USER_1, code_for(secret, next_at), at=next_at,
            actor='ops-verify')
        self.assertEqual(verified['status'], 'active')
        self.assertEqual(verified['last_accepted_counter'],
                         counter_for(BASE, 1))
        self.assertEqual(verified['revision'], 3)
        self.assertEqual(verified['updated_by'], 'ops-verify')
        self.assertEqual(store.list_events(TENANT_A)[-1]['action'],
                         'totp_verified')
        self.assertEqual(store.list_events(TENANT_A)[-1]['detail'],
                         {'revision': 3})

        disabled_at = BASE + STEP + SECOND
        disabled = store.disable_enrolment(
            TENANT_A, USER_1, at=disabled_at, actor='ops-disable')
        self.assertEqual(disabled['status'], 'disabled')
        self.assertIs(disabled['is_disabled'], True)
        self.assertEqual(disabled['disabled_at'],
                         disabled_at.isoformat(timespec='microseconds'))
        self.assertEqual(disabled['disabled_by'], 'ops-disable')
        self.assertEqual(disabled['recovery_codes_remaining'], 0)
        self.assertEqual(disabled['revision'], 4)
        disabled_event = store.list_events(TENANT_A)[-1]
        self.assertEqual(disabled_event['action'], 'enrolment_disabled')
        self.assertEqual(disabled_event['detail'], {
            'revision': 4, 'previous_status': 'active',
        })
        again = store.disable_enrolment(
            TENANT_A, USER_1, at=disabled_at + STEP, actor='ops-other')
        self.assertEqual(again, disabled)
        self.assertEqual(len(store.list_events(TENANT_A)), 4)
        with self.assertRaises(mfa.MFATOTPVerificationError):
            store.verify_totp(
                TENANT_A, USER_1, code_for(secret, disabled_at),
                at=disabled_at)
        with self.assertRaises(mfa.MFATOTPVerificationError):
            store.verify_recovery_code(
                TENANT_A, USER_1, recovery_codes[0], at=disabled_at)

        # Re-enrol after disable: new secret, old recovery code invalid.
        re_enrolled = store.enrol(
            TENANT_A, USER_1, at=BASE + 3 * STEP, actor='ops-reenrol')
        new_secret = re_enrolled['secret']
        self.assertNotEqual(new_secret, secret)
        pending_again = re_enrolled['enrolment']
        self.assertEqual(pending_again['status'], 'pending')
        self.assertEqual(pending_again['revision'], 5)
        self.assertIsNone(pending_again['confirmed_at'])
        self.assertIsNone(pending_again['disabled_at'])
        self.assertIsNone(pending_again['last_accepted_counter'])
        self.assertEqual(pending_again['recovery_codes_remaining'], 0)
        self.assertEqual(store.list_events(TENANT_A)[-1]['detail'], {
            'revision': 5, 'status': 'pending', 're_enrolment': True,
        })
        confirm_again_at = BASE + 4 * STEP
        reconfirmed = store.confirm_enrolment(
            TENANT_A, USER_1, code_for(new_secret, confirm_again_at),
            at=confirm_again_at, actor='ops-reenrol')
        self.assertEqual(reconfirmed['enrolment']['status'], 'active')
        self.assertEqual(reconfirmed['enrolment']['revision'], 6)
        self.assertEqual(reconfirmed['enrolment']['recovery_codes_remaining'],
                         10)
        new_codes = reconfirmed['recovery_codes']
        self.assertTrue(set(new_codes).isdisjoint(set(recovery_codes)))
        with self.assertRaises(mfa.MFATOTPVerificationError):
            store.verify_recovery_code(
                TENANT_A, USER_1, recovery_codes[0], at=confirm_again_at)
        used_new = store.verify_recovery_code(
            TENANT_A, USER_1, new_codes[0], at=confirm_again_at)
        self.assertEqual(used_new['recovery_codes_remaining'], 9)
        self.assertNotIn(new_secret, json.dumps(
            store.list_events(TENANT_A), sort_keys=True))
        self.assertNotIn(new_secret, json.dumps(
            store.list_enrolments(TENANT_A), sort_keys=True))

    def test_disable_pending_missing_limits_validation_and_actor_redaction(self):
        store = make_store(self, max_enrolments_per_tenant=1)
        with self.assertRaises(mfa.MFATOTPNotFoundError) as caught:
            store.disable_enrolment(TENANT_A, USER_1)
        self.assertEqual(str(caught.exception), 'MFA enrolment not found')
        self.assertEqual(store.list_events(TENANT_A), [])

        for extra in (
                {'secret': SECRET_MARKER}, {'totp_secret': SECRET_MARKER},
                {'email': 'synthetic.person@example.invalid'},
                {'send_email': True}, {'price': 10},
                {'customer': SECRET_MARKER}, {'notes': 'Synthetic note'}):
            with self.assertRaises(mfa.MFATOTPValidationError) as caught:
                store.enrol(TENANT_A, USER_1, **extra)
            self.assertEqual(str(caught.exception),
                             'Unsupported fields are not accepted')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertIsNone(store.get_enrolment(TENANT_A, USER_1))

        for bad_tenant in (
                None, 123, '', ' tenant', 'tenant ', 'a b', 'a\tb',
                't' * 201, ['tenant'], 'token=' + SECRET_MARKER):
            with self.assertRaises(
                    mfa.MFATOTPValidationError) as caught:
                store.enrol(bad_tenant, USER_1)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_user in (
                None, 123, '', ' user', 'user ', 'a b', 'a/b', '@user',
                'u' * 129, ['user']):
            with self.assertRaises(
                    mfa.MFATOTPValidationError) as caught:
                store.enrol(TENANT_A, bad_user)
            self.assertEqual(str(caught.exception), 'User id is invalid')
        for bad_actor in ('', '   ', 'bad\x00actor', 123, ['ops'],
                          'a' * 255, '\ud800'):
            with self.assertRaises(
                    mfa.MFATOTPValidationError) as caught:
                store.enrol(TENANT_A, USER_1, actor=bad_actor)
            self.assertEqual(str(caught.exception), 'actor is invalid')

        redacted = store.enrol(
            TENANT_A, USER_1, actor='token=' + SECRET_MARKER)
        self.assertEqual(redacted['enrolment']['created_by'],
                         mfa.REDACTED)
        pii_actor = 'synthetic.person@example.invalid'
        # A second tenant is allowed by the per-tenant limit and redacts PII.
        store_b = mfa.PilotMFATOTPStore(
            ':memory:', now=FakeClock(BASE),
            secret_generator=DeterministicSecrets(),
            recovery_code_generator=DeterministicRecoveryCodes())
        self.addCleanup(store_b.close)
        redacted_b = store_b.enrol(
            TENANT_B, USER_3, actor=pii_actor)
        self.assertEqual(redacted_b['enrolment']['created_by'],
                         mfa.REDACTED)
        self.assertNotIn(pii_actor, json.dumps(
            store_b.list_enrolments(TENANT_B), sort_keys=True))
        self.assertNotIn(SECRET_MARKER, json.dumps(
            store.list_enrolments(TENANT_A), sort_keys=True))

        with self.assertRaises(mfa.MFATOTPLimitError) as caught:
            store.enrol(TENANT_A, USER_2)
        self.assertEqual(
            str(caught.exception),
            'MFA enrolment limit reached for this tenant')
        self.assertIsNone(store.get_enrolment(TENANT_A, USER_2))
        self.assertEqual(store.status_summary(TENANT_A)['total'], 1)

        pending_disabled = store.disable_enrolment(
            TENANT_A, USER_1, actor='ops-disable')
        self.assertEqual(pending_disabled['status'], 'disabled')
        self.assertIsNone(pending_disabled['confirmed_at'])
        self.assertEqual(
            store.list_events(TENANT_A)[-1]['detail'],
            {'revision': 2, 'previous_status': 'pending'})
        # Re-enrolment of the same user does not increase tenant count.
        re_enrolled = store.enrol(TENANT_A, USER_1)
        self.assertEqual(re_enrolled['enrolment']['status'], 'pending')
        self.assertEqual(re_enrolled['enrolment']['revision'], 3)
        with self.assertRaises(mfa.MFATOTPLimitError):
            store.enrol(TENANT_A, USER_2)


class VerificationWindowReplayTests(unittest.TestCase):
    def test_bounded_window_offsets_clock_and_replay_protection(self):
        store = make_store(self)
        enrolled, confirmed = enrol_and_confirm(store)
        secret = enrolled['secret']
        base_counter = counter_for(BASE)
        self.assertEqual(confirmed['enrolment']['last_accepted_counter'],
                         base_counter)

        # Window default +/-1: +1 accepted once, replay/current +2 rejected.
        with self.assertRaises(mfa.MFATOTPVerificationError):
            store.verify_totp(
                TENANT_A, USER_1, code_for(secret, BASE, 2), at=BASE)
        with self.assertRaises(mfa.MFATOTPVerificationError):
            store.verify_totp(
                TENANT_A, USER_1, code_for(secret, BASE), at=BASE)
        future_code = code_for(secret, BASE, 1)
        verified = store.verify_totp(
            TENANT_A, USER_1, future_code, at=BASE)
        self.assertEqual(verified['last_accepted_counter'], base_counter + 1)
        with self.assertRaises(mfa.MFATOTPVerificationError) as caught:
            store.verify_totp(TENANT_A, USER_1, future_code, at=BASE)
        self.assertEqual(str(caught.exception), mfa.INVALID_CODE_MESSAGE)
        self.assertEqual(
            store.get_enrolment(TENANT_A, USER_1)['last_accepted_counter'],
            base_counter + 1)
        after_reject = store.get_enrolment(TENANT_A, USER_1)
        self.assertEqual(after_reject['revision'], 3)
        self.assertEqual(len(store.list_events(TENANT_A)), 3)

        # Next step: the previous +1 counter is consumed; the fresh +2 step
        # is accepted while the just-used code is rejected as replay.
        at_next = BASE + STEP
        accepted = store.verify_totp(
            TENANT_A, USER_1, code_for(secret, BASE, 2), at=at_next)
        self.assertEqual(accepted['last_accepted_counter'], base_counter + 2)
        with self.assertRaises(mfa.MFATOTPVerificationError):
            store.verify_totp(
                TENANT_A, USER_1, future_code, at=at_next)

        # Lower window edge during confirm with no previous accepted counter.
        lower = make_store(self, secret_generator=DeterministicSecrets(
            [synthetic_secret(41)]))
        low_enrolled = lower.enrol(TENANT_A, USER_1)
        low_secret = low_enrolled['secret']
        low_confirm = lower.confirm_enrolment(
            TENANT_A, USER_1, code_for(low_secret, BASE, -1), at=BASE)
        self.assertEqual(
            low_confirm['enrolment']['last_accepted_counter'],
            base_counter - 1)
        with self.assertRaises(mfa.MFATOTPVerificationError):
            lower.verify_totp(
                TENANT_A, USER_1, code_for(low_secret, BASE, 2), at=BASE)
        now_ok = lower.verify_totp(
            TENANT_A, USER_1, code_for(low_secret, BASE), at=BASE)
        self.assertEqual(now_ok['last_accepted_counter'], base_counter)
        with self.assertRaises(mfa.MFATOTPVerificationError):
            lower.verify_totp(
                TENANT_A, USER_1, code_for(low_secret, BASE, -1), at=BASE)

        # window_steps=0 rejects adjacent steps, accepts only current step.
        zero = make_store(self, window_steps=0)
        zero_enrolled, zero_confirmed = enrol_and_confirm(zero)
        zero_secret = zero_enrolled['secret']
        self.assertEqual(zero_confirmed['enrolment']['window_steps'], 0)
        with self.assertRaises(mfa.MFATOTPVerificationError):
            zero.verify_totp(TENANT_A, USER_1, code_for(
                zero_secret, BASE, 1), at=BASE)
        with self.assertRaises(mfa.MFATOTPVerificationError):
            zero.verify_totp(TENANT_A, USER_1, code_for(
                zero_secret, BASE, -1), at=BASE)
        accepted_next = zero.verify_totp(
            TENANT_A, USER_1, code_for(zero_secret, BASE + STEP),
            at=BASE + STEP)
        self.assertEqual(accepted_next['last_accepted_counter'],
                         counter_for(BASE, 1))

        # Hard-bounded maximum window 2 accepts +2 but not +3.
        two = make_store(self, window_steps=2)
        two_enrolled, _two_confirmed = enrol_and_confirm(two)
        two_secret = two_enrolled['secret']
        accepted_two = two.verify_totp(
            TENANT_A, USER_1, code_for(two_secret, BASE, 2), at=BASE)
        self.assertEqual(accepted_two['last_accepted_counter'],
                         counter_for(BASE, 2))
        with self.assertRaises(mfa.MFATOTPVerificationError):
            two.verify_totp(
                TENANT_A, USER_1, code_for(two_secret, BASE, 3), at=BASE)

        # Explicit aware timezone override and numeric epoch are equivalent.
        plus8 = timezone(timedelta(hours=8))
        tz_store = make_store(self, secret_generator=DeterministicSecrets(
            [synthetic_secret(51)]))
        tz_enrolled, _ = enrol_and_confirm(tz_store)
        tz_secret = tz_enrolled['secret']
        tz_ok = tz_store.verify_totp(
            TENANT_A, USER_1, code_for(tz_secret, BASE, 1),
            at=(BASE + STEP).astimezone(plus8))
        self.assertEqual(tz_ok['last_accepted_counter'], counter_for(BASE, 1))

        for bad_at in ('bad', '2026-12-22T00:00:00', True, [],
                       SECRET_MARKER):
            with self.assertRaises(mfa.MFATOTPValidationError) as caught:
                store.verify_totp(
                    TENANT_A, USER_1, future_code, at=bad_at)
            self.assertEqual(
                str(caught.exception),
                'at must be a timezone-aware timestamp')
            self.assertNotIn(SECRET_MARKER, str(caught.exception))

        for bad_clock in (math.nan, math.inf, True, '1000', None,
                          datetime(2026, 12, 22)):
            bad_store = mfa.PilotMFATOTPStore(
                ':memory:', now=FakeClock(bad_clock),
                secret_generator=DeterministicSecrets(),
                recovery_code_generator=DeterministicRecoveryCodes())
            self.addCleanup(bad_store.close)
            with self.assertRaises(
                    mfa.MFATOTPValidationError) as caught:
                bad_store.enrol(TENANT_A, USER_1)
            self.assertEqual(str(caught.exception),
                             'MFA TOTP clock is invalid')
            self.assertIsNone(bad_store.get_enrolment(TENANT_A, USER_1))

    def test_concurrent_totp_replay_accepts_exactly_once(self):
        store = make_store(self)
        enrolled, _confirmed = enrol_and_confirm(store)
        secret = enrolled['secret']
        code = code_for(secret, BASE, 1)
        before = len(store.list_events(TENANT_A))

        def attempt():
            try:
                store.verify_totp(TENANT_A, USER_1, code, at=BASE)
                return 'ok'
            except mfa.MFATOTPVerificationError:
                return 'rejected'

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda _i: attempt(), range(8)))
        self.assertEqual(results.count('ok'), 1)
        self.assertEqual(results.count('rejected'), 7)
        record = store.get_enrolment(TENANT_A, USER_1)
        self.assertEqual(record['last_accepted_counter'],
                         counter_for(BASE, 1))
        events = store.list_events(TENANT_A)
        self.assertEqual(len(events), before + 1)
        self.assertEqual(events[-1]['action'], 'totp_verified')


class RecoveryCodeTests(unittest.TestCase):
    def test_recovery_codes_single_use_hashed_isolated_and_batched(self):
        store = make_store(self)
        enrolled_a, confirmed_a = enrol_and_confirm(
            store, TENANT_A, USER_1)
        enrolled_b, confirmed_b = enrol_and_confirm(
            store, TENANT_A, USER_2)
        enrolled_c, confirmed_c = enrol_and_confirm(
            store, TENANT_B, USER_1)
        codes_a = confirmed_a['recovery_codes']
        codes_b = confirmed_b['recovery_codes']
        codes_c = confirmed_c['recovery_codes']
        for codes in (codes_a, codes_b, codes_c):
            self.assertEqual(len(codes), 10)
            self.assertEqual(len(set(codes)), 10)
        all_codes = codes_a + codes_b + codes_c
        self.assertEqual(len(set(all_codes)), 30)
        secrets = (enrolled_a['secret'], enrolled_b['secret'],
                   enrolled_c['secret'])
        self.assertEqual(len(set(secrets)), 3)

        # Raw storage has only hashes, never recovery plaintext.
        raw_rows = store._db.execute(
            'SELECT tenant_id, user_id, code_hash, used_at FROM '
            'pilot_mfa_recovery_codes ORDER BY code_id').fetchall()
        self.assertEqual(len(raw_rows), 30)
        for code in all_codes:
            digest = hashlib.sha256(code.encode('ascii')).hexdigest()
            self.assertEqual(sum(1 for row in raw_rows
                                 if row['code_hash'] == digest), 1)
            self.assertNotIn(code, ''.join(
                str(tuple(row)) for row in raw_rows))
            self.assertIsNone(next(row['used_at'] for row in raw_rows
                                   if row['code_hash'] == digest))
        public_text = json.dumps({
            'a': store.get_enrolment(TENANT_A, USER_1),
            'b': store.get_enrolment(TENANT_A, USER_2),
            'c': store.get_enrolment(TENANT_B, USER_1),
            'events': store.list_events(TENANT_A) + store.list_events(TENANT_B),
        }, sort_keys=True)
        for code in all_codes:
            self.assertNotIn(code, public_text)
            self.assertNotIn(
                hashlib.sha256(code.encode('ascii')).hexdigest(), public_text)
        for secret in secrets:
            self.assertNotIn(secret, public_text)

        # Exact code once; lowercase + whitespace normalized; replay rejected.
        first = codes_a[0]
        normalized = '  ' + first.lower() + '\n'
        used = store.verify_recovery_code(
            TENANT_A, USER_1, normalized, at=BASE + STEP, actor='ops')
        self.assertEqual(used['recovery_codes_remaining'], 9)
        self.assertEqual(used['status'], 'active')
        with self.assertRaises(mfa.MFATOTPVerificationError) as caught:
            store.verify_recovery_code(TENANT_A, USER_1, first, at=BASE + STEP)
        self.assertEqual(str(caught.exception), mfa.INVALID_CODE_MESSAGE)
        self.assertNotIn(first, str(caught.exception))
        self.assertEqual(
            store.get_enrolment(TENANT_A, USER_1)[
                'recovery_codes_remaining'], 9)
        latest_event = store.list_events(TENANT_A, USER_1)[-1]
        self.assertEqual(latest_event['action'], 'recovery_code_used')
        self.assertEqual(latest_event['actor'], 'ops')
        self.assertEqual(latest_event['detail']['code_index'], 0)
        self.assertNotIn(
            first, json.dumps(latest_event, sort_keys=True))
        self.assertNotIn(
            hashlib.sha256(first.encode('ascii')).hexdigest(),
            json.dumps(latest_event, sort_keys=True))

        # Wrong user/tenant/malformed codes all fail with the same fixed error.
        for tenant_id, user_id, code in (
                (TENANT_A, USER_1, codes_b[0]),
                (TENANT_A, USER_2, codes_a[1]),
                (TENANT_B, USER_1, codes_a[1]),
                (TENANT_A, USER_1, codes_c[1]),
                (TENANT_C, USER_1, codes_a[1]),
                (TENANT_A, USER_1, ''),
                (TENANT_A, USER_1, 'bad'),
                (TENANT_A, USER_1, RECOVERY_MARKER.replace('DDDD', '!!!!')),
                (TENANT_A, USER_1, None),
                (TENANT_A, USER_1, 123456),
                (TENANT_A, USER_1, CODE_MARKER)):
            with self.assertRaises(
                    mfa.MFATOTPVerificationError) as caught:
                store.verify_recovery_code(
                    tenant_id, user_id, code, at=BASE + STEP)
            self.assertEqual(str(caught.exception),
                             mfa.INVALID_CODE_MESSAGE)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            self.assertNotIn(CODE_MARKER, str(caught.exception))

        # Consume all remaining codes for user A once, then none remain.
        for index, code in enumerate(codes_a[1:], start=1):
            record = store.verify_recovery_code(
                TENANT_A, USER_1, code, at=BASE + STEP + timedelta(
                    seconds=index))
            self.assertEqual(record['recovery_codes_remaining'],
                             9 - index)
        self.assertEqual(
            store.get_enrolment(TENANT_A, USER_1)[
                'recovery_codes_remaining'], 0)
        with self.assertRaises(mfa.MFATOTPVerificationError):
            store.verify_recovery_code(
                TENANT_A, USER_1, codes_a[0], at=BASE + 20 * STEP)
        events_a = store.list_events(TENANT_A, USER_1)
        self.assertEqual(
            sum(1 for event in events_a
                if event['action'] == 'recovery_code_used'), 10)
        self.assertEqual(
            [event['detail']['code_index'] for event in events_a
             if event['action'] == 'recovery_code_used'], list(range(10)))

        # Disable + re-enrol + confirm invalidates the old batch.
        store.disable_enrolment(
            TENANT_A, USER_2, at=BASE + STEP, actor='ops')
        re_enrolled = store.enrol(TENANT_A, USER_2, at=BASE + STEP)
        new_secret = re_enrolled['secret']
        self.assertNotEqual(new_secret, enrolled_b['secret'])
        reconfirmed = store.confirm_enrolment(
            TENANT_A, USER_2, code_for(new_secret, BASE + STEP),
            at=BASE + STEP, actor='ops')
        new_codes = reconfirmed['recovery_codes']
        with self.assertRaises(mfa.MFATOTPVerificationError):
            store.verify_recovery_code(
                TENANT_A, USER_2, codes_b[1], at=BASE + STEP)
        self.assertEqual(
            store.verify_recovery_code(
                TENANT_A, USER_2, new_codes[0],
                at=BASE + STEP)['recovery_codes_remaining'], 9)
        with self.assertRaises(mfa.MFATOTPVerificationError):
            store.verify_recovery_code(
                TENANT_B, USER_1, codes_a[0], at=BASE + STEP)

    def test_recovery_codes_hashed_at_rest_file_and_concurrent_single_use(self):
        with tempfile.TemporaryDirectory() as raw_tmp:
            db_path = Path(raw_tmp) / 'pilot.sqlite3'
            store = mfa.PilotMFATOTPStore(
                db_path, now=FakeClock(BASE),
                secret_generator=DeterministicSecrets(),
                recovery_code_generator=DeterministicRecoveryCodes())
            self.addCleanup(store.close)
            enrolled, confirmed = enrol_and_confirm(store)
            code = confirmed['recovery_codes'][0]
            raw_bytes = db_path.read_bytes()
            self.assertNotIn(code.encode('ascii'), raw_bytes)
            self.assertIn(
                hashlib.sha256(code.encode('ascii')).hexdigest().encode(
                    'ascii'), raw_bytes)
            self.assertIn(enrolled['secret'].encode('ascii'), raw_bytes)

        store = make_store(self)
        enrolled, confirmed = enrol_and_confirm(store)
        code = confirmed['recovery_codes'][0]

        def attempt():
            try:
                store.verify_recovery_code(
                    TENANT_A, USER_1, code, at=BASE + STEP)
                return 'ok'
            except mfa.MFATOTPVerificationError:
                return 'rejected'

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda _i: attempt(), range(8)))
        self.assertEqual(results.count('ok'), 1)
        self.assertEqual(results.count('rejected'), 7)
        record = store.get_enrolment(TENANT_A, USER_1)
        self.assertEqual(record['recovery_codes_remaining'], 9)
        used_events = [
            event for event in store.list_events(TENANT_A)
            if event['action'] == 'recovery_code_used']
        self.assertEqual(len(used_events), 1)


class IsolationAuditAndErrorTests(unittest.TestCase):
    def test_strict_tenant_user_isolation_lists_summary_and_events(self):
        store = make_store(self)
        enrolled_a1, confirmed_a1 = enrol_and_confirm(
            store, TENANT_A, USER_1)
        enrolled_a2 = store.enrol(TENANT_A, USER_2, at=BASE + SECOND)
        enrolled_b1, confirmed_b1 = enrol_and_confirm(
            store, TENANT_B, USER_1, at=BASE + STEP)

        self.assertEqual(
            store.get_enrolment(TENANT_A, USER_1)['tenant_id'], TENANT_A)
        self.assertEqual(
            store.get_enrolment(TENANT_B, USER_1)['tenant_id'], TENANT_B)
        self.assertIsNone(store.get_enrolment(TENANT_A, USER_3))
        self.assertIsNone(store.get_enrolment(TENANT_B, USER_2))
        self.assertIsNone(store.get_enrolment(TENANT_C, USER_1))

        listing_a = store.list_enrolments(TENANT_A)
        self.assertEqual(set(listing_a), {'items', 'count'})
        self.assertEqual(listing_a['count'], 2)
        self.assertEqual(
            {item['user_id'] for item in listing_a['items']},
            {USER_1, USER_2})
        self.assertEqual(
            {item['tenant_id'] for item in listing_a['items']}, {TENANT_A})
        for item in listing_a['items']:
            self.assertEqual(set(item), ENROLMENT_KEYS)
        self.assertEqual(store.list_enrolments(TENANT_B)['count'], 1)
        self.assertEqual(
            store.list_enrolments(TENANT_B)['items'][0]['user_id'], USER_1)
        self.assertEqual(store.list_enrolments(TENANT_C),
                         {'items': [], 'count': 0})
        active_a = store.list_enrolments(TENANT_A, status='active')
        self.assertEqual(active_a['count'], 1)
        self.assertEqual(active_a['items'][0]['user_id'], USER_1)
        pending_a = store.list_enrolments(TENANT_A, status='pending')
        self.assertEqual(pending_a['count'], 1)
        self.assertEqual(pending_a['items'][0]['user_id'], USER_2)
        self.assertEqual(
            store.list_enrolments(
                TENANT_A, limit=1, offset=1)['count'], 1)
        for bad_status in ('owner', '', 123):
            with self.assertRaises(mfa.MFATOTPValidationError) as caught:
                store.list_enrolments(TENANT_A, status=bad_status)
            self.assertIn('status must be one of', str(caught.exception))
        for bad_limit in (0, 501, True, 1.5, '1'):
            with self.assertRaises(mfa.MFATOTPValidationError):
                store.list_enrolments(TENANT_A, limit=bad_limit)
        for bad_offset in (-1, 100001, True, 1.5, '0'):
            with self.assertRaises(mfa.MFATOTPValidationError):
                store.list_enrolments(TENANT_A, offset=bad_offset)

        self.assertEqual(store.status_summary(TENANT_A), {
            'tenant_id': TENANT_A, 'total': 2, 'pending': 1,
            'active': 1, 'disabled': 0,
        })
        self.assertEqual(store.status_summary(TENANT_B), {
            'tenant_id': TENANT_B, 'total': 1, 'pending': 0,
            'active': 1, 'disabled': 0,
        })
        self.assertEqual(store.status_summary(TENANT_C), {
            'tenant_id': TENANT_C, 'total': 0, 'pending': 0,
            'active': 0, 'disabled': 0,
        })
        summary_text = json.dumps([
            store.status_summary(TENANT_A), store.status_summary(TENANT_B),
            listing_a, store.list_enrolments(TENANT_B),
        ], sort_keys=True)
        for secret in (enrolled_a1['secret'], enrolled_b1['secret'],
                       enrolled_a2['secret']):
            self.assertNotIn(secret, summary_text)
        for code in (confirmed_a1['recovery_codes']
                     + confirmed_b1['recovery_codes']):
            self.assertNotIn(code, summary_text)

        events_a = store.list_events(TENANT_A)
        self.assertEqual(
            [event['action'] for event in events_a],
            ['enrolment_started', 'enrolment_confirmed',
             'enrolment_started'])
        self.assertEqual(
            {event['tenant_id'] for event in events_a}, {TENANT_A})
        self.assertEqual(
            [event['event_id'] for event in events_a],
            sorted(event['event_id'] for event in events_a))
        events_a1 = store.list_events(TENANT_A, USER_1)
        self.assertEqual(len(events_a1), 2)
        self.assertEqual({event['user_id'] for event in events_a1}, {USER_1})
        events_a2 = store.list_events(TENANT_A, USER_2)
        self.assertEqual(len(events_a2), 1)
        self.assertEqual(
            store.list_events(TENANT_A, action='enrolment_confirmed')[0][
                'user_id'], USER_1)
        events_b = store.list_events(TENANT_B)
        self.assertEqual(len(events_b), 2)
        self.assertEqual(
            {event['tenant_id'] for event in events_b}, {TENANT_B})
        self.assertEqual(store.list_events(TENANT_C), [])
        self.assertEqual(
            len(store.list_events(TENANT_A, limit=1, offset=1)), 1)
        for bad_action in ('updated', '', 123):
            with self.assertRaises(mfa.MFATOTPValidationError) as caught:
                store.list_events(TENANT_A, action=bad_action)
            self.assertIn('action must be one of', str(caught.exception))
        with self.assertRaises(mfa.MFATOTPValidationError):
            store.list_events(TENANT_A, 'bad user')
        for event in events_a + events_b:
            self.assertEqual(set(event), EVENT_KEYS)

        # Cross-tenant and cross-user verification cannot consume a code.
        live_a1 = code_for(enrolled_a1['secret'], BASE + 2 * STEP)
        with self.assertRaises(mfa.MFATOTPVerificationError):
            store.verify_totp(
                TENANT_B, USER_1, live_a1, at=BASE + 2 * STEP)
        with self.assertRaises(mfa.MFATOTPVerificationError):
            store.verify_totp(
                TENANT_A, USER_2, live_a1, at=BASE + 2 * STEP)
        verified = store.verify_totp(
            TENANT_A, USER_1, live_a1, at=BASE + 2 * STEP)
        self.assertEqual(verified['tenant_id'], TENANT_A)
        self.assertEqual(verified['last_accepted_counter'],
                         counter_for(BASE, 2))
        self.assertEqual(
            store.get_enrolment(TENANT_B, USER_1)[
                'last_accepted_counter'], counter_for(BASE, 1))

    def test_append_only_triggers_and_fixed_secret_free_errors(self):
        store = make_store(self)
        enrolled, confirmed = enrol_and_confirm(store)
        store.verify_recovery_code(
            TENANT_A, USER_1, confirmed['recovery_codes'][0], at=BASE + STEP)
        events_before = store.list_events(TENANT_A)
        recovery_before = store._db.execute(
            'SELECT code_id, used_at FROM pilot_mfa_recovery_codes'
            ' ORDER BY code_id').fetchall()

        with self.assertRaises(sqlite3.IntegrityError):
            store._db.execute(
                "UPDATE pilot_mfa_events SET detail='{}' WHERE event_id=1")
        with self.assertRaises(sqlite3.IntegrityError):
            store._db.execute('DELETE FROM pilot_mfa_events WHERE event_id=1')
        with self.assertRaises(sqlite3.IntegrityError):
            store._db.execute('DELETE FROM pilot_mfa_totp')
        with self.assertRaises(sqlite3.IntegrityError):
            store._db.execute(
                "UPDATE pilot_mfa_totp SET tenant_id='other'")
        with self.assertRaises(sqlite3.IntegrityError):
            store._db.execute(
                'UPDATE pilot_mfa_totp SET revision=revision+5')
        with self.assertRaises(sqlite3.IntegrityError):
            store._db.execute(
                "UPDATE pilot_mfa_totp SET status='pending',"
                ' revision=revision+1')
        with self.assertRaises(sqlite3.IntegrityError):
            store._db.execute('UPDATE pilot_mfa_totp SET totp_secret=?',
                              (SECRET_MARKER,))
        store._db.rollback()
        self.assertEqual(store.list_events(TENANT_A), events_before)

        with self.assertRaises(sqlite3.IntegrityError):
            store._db.execute(
                'DELETE FROM pilot_mfa_recovery_codes WHERE code_id=1')
        with self.assertRaises(sqlite3.IntegrityError):
            store._db.execute(
                "UPDATE pilot_mfa_recovery_codes SET code_hash='x'"
                ' WHERE code_id=1')
        with self.assertRaises(sqlite3.IntegrityError):
            store._db.execute(
                "UPDATE pilot_mfa_recovery_codes SET used_at='changed'"
                ' WHERE code_id=1')
        with self.assertRaises(sqlite3.IntegrityError):
            store._db.execute(
                'UPDATE pilot_mfa_recovery_codes SET used_at=NULL'
                ' WHERE code_id=2')
        # Trigger checks reject changes; module remains usable.
        store._db.rollback()
        self.assertEqual(
            [tuple(row) for row in store._db.execute(
                'SELECT code_id, used_at FROM pilot_mfa_recovery_codes'
                ' ORDER BY code_id').fetchall()],
            [tuple(row) for row in recovery_before])
        self.assertEqual(
            store.verify_recovery_code(
                TENANT_A, USER_1, confirmed['recovery_codes'][1],
                at=BASE + 2 * STEP)['recovery_codes_remaining'], 8)
        self.assertEqual(store.list_events(TENANT_A)[-1]['action'],
                         'recovery_code_used')

        # Fixed messages never echo the secret, code, recovery or hash.
        bad_secret_input = 'token=' + SECRET_MARKER
        for operation in (
                lambda: store.enrol(bad_secret_input, USER_1),
                lambda: store.enrol(TENANT_A, 'bad user'),
                lambda: store.confirm_enrolment(
                    TENANT_A, USER_1, CODE_MARKER),
                lambda: store.verify_totp(
                    TENANT_A, USER_1, enrolled['secret']),
                lambda: store.verify_recovery_code(
                    TENANT_A, USER_1, CODE_MARKER),
                lambda: store.disable_enrolment(TENANT_C, USER_1)):
            with self.assertRaises(mfa.MFATOTPError) as caught:
                operation()
            text = str(caught.exception)
            for marker in (
                    SECRET_MARKER, CODE_MARKER, enrolled['secret'],
                    confirmed['recovery_codes'][0]):
                self.assertNotIn(marker, text)
            self.assertTrue(hasattr(caught.exception, 'status'))
            self.assertTrue(hasattr(caught.exception, 'code'))

        # All public/audit/error surfaces remain free of secret material.
        all_text = json.dumps({
            'enrolment': store.get_enrolment(TENANT_A, USER_1),
            'list': store.list_enrolments(TENANT_A),
            'events': store.list_events(TENANT_A),
            'summary': store.status_summary(TENANT_A),
        }, sort_keys=True)
        self.assertNotIn(enrolled['secret'], all_text)
        for code in confirmed['recovery_codes']:
            self.assertNotIn(code, all_text)
            self.assertNotIn(
                hashlib.sha256(code.encode('ascii')).hexdigest(), all_text)


if __name__ == '__main__':
    unittest.main()
