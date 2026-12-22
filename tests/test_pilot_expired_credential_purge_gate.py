"""A571 pilot expired-credential purge gate proof.

Audit first (read-only; no auth/backend code changed by this lane):
- ``tenant_auth.py`` stores SHA-256 session token hashes in ``sessions``
  with fixed 12-hour TTL (``_SESSION_TTL``), a ``revoked`` flag and an
  ``expires_at`` predicate in ``resolve_session``. There is no purge/delete
  API or scheduler for expired session rows: they stay stored and are inert
  (rejected) once ``now >= expires_at``. ``revoke_session``, ``reset_password``
  and ``disable_user`` only revoke rows; they do not remove them.
- ``tenant_auth.py`` also stores PBKDF2-hashed 6-digit codes in ``auth_codes``
  with 10-minute TTL (``_CODE_TTL_SECONDS``), per-user/purpose supersession and
  attempt limits. Expired-code verification fails with the fixed generic
  message, marks ``invalidated_at`` and leaves the row retained; there is no
  delete/purge API for code rows.
- ``pilot_password_resets.py`` (15-minute TTL, ``RESET_TOKEN_TTL_SECONDS=900``)
  and ``pilot_invites.py`` (7-day TTL, ``INVITE_TOKEN_TTL_SECONDS=604800``)
  compute ``expired`` at exact expiry boundaries and reject malformed/unknown/
  expired/consumed/revoked/accepted raw tokens with fixed generic errors.
  Both schemas define BEFORE DELETE triggers that reject row deletion; expired
  records are retained and inert, with no purge/delete API or scheduler.
- Existing tests audited to avoid duplication (not edited): A81
  ``test_pilot_session_expiry.py``, A482
  ``test_pilot_session_expiry_revocation_gate.py``, A439/A444
  ``test_pilot_invites.py``/``test_pilot_password_resets.py``,
  ``test_pilot_invite_reset_routes.py``, ``test_tenant_auth.py``,
  ``test_auth_hardening.py``, A492 ``test_pilot_data_retention_gate.py``,
  A317 ``test_pilot_session_policy.py``/``test_pilot_device_sessions.py``.
  This gate adds independent proof that expired credentials are inert and
  retained, unexpired ones still work, and the available tenant-scoped purge
  (retention execution) touches only the requesting tenant's expired data and
  leaves all credentials untouched.

Honest gaps documented in DONE: no expired-credential purge API, cleanup job
or scheduler exists for sessions, auth codes, reset tokens or invite tokens;
expiry changes authentication/validation results only and rows remain stored
(reset/invite tables forbid DELETE). There is therefore no credential-purge
operation to run; this file proves the actual inert/retained behaviour and
uses the existing tenant-scoped retention purge for cross-tenant purge
isolation. All fixtures are synthetic, local temp SQLite with injected clocks;
no real people/credentials, network, email sending, provider calls or secrets
in logs. **NOT YET READY FOR PILOTS** retained.
"""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from corridor_lifeline import pilot_retention as retention
from corridor_lifeline.pilot_data import PilotStore
from corridor_lifeline.pilot_invites import (
    INVITE_TOKEN_TTL_SECONDS,
    PilotInviteRegistry,
    TenantInviteNotFoundError,
    TenantInviteTokenError,
)
from corridor_lifeline.pilot_password_resets import (
    RESET_TOKEN_TTL_SECONDS,
    PasswordResetNotFoundError,
    PasswordResetTokenError,
    PilotPasswordResetRegistry,
)
from corridor_lifeline.tenant_auth import (
    AuthError,
    MailSender,
    TenantAuthStore,
    _CODE_TTL_SECONDS,
    _SESSION_TTL,
)

TENANT_A = 'ten_a571_alpha'
TENANT_B = 'ten_a571_bravo'
ACCOUNT_A = 'synthetic-a571-account-alpha'
ACCOUNT_B = 'synthetic-a571-account-bravo'
ACTOR = 'synthetic-a571-admin'
BASE_DT = datetime(2026, 12, 23, 12, 0, 0, tzinfo=timezone.utc)


class SyntheticMailSender(MailSender):
    """In-memory synthetic sender; captures codes without any network/send."""

    def __init__(self):
        self.messages = []

    def send_code(self, *, to_email, code, purpose, expires_at):
        self.messages.append({
            'to_email': to_email,
            'code': code,
            'purpose': purpose,
            'expires_at': expires_at,
        })


class SequenceIds:
    def __init__(self):
        self.counts = {}

    def __call__(self, prefix):
        index = self.counts.get(prefix, 0)
        self.counts[prefix] = index + 1
        return prefix + '%024x' % index


class SequenceTokens:
    def __init__(self, prefix):
        self.prefix = prefix
        self.index = 0

    def __call__(self):
        value = self.prefix + '%024x' % self.index + '.' + 'A' * 42 + 'B'
        self.index += 1
        return value


def _iso(moment):
    return moment.astimezone(timezone.utc).isoformat(timespec='microseconds')


class ExpiredCredentialPurgeGateTests(unittest.TestCase):
    def _auth_store(self, root):
        mail = SyntheticMailSender()
        clock = [1_000_000.0]
        store = TenantAuthStore(
            str(Path(root) / 'auth.sqlite3'),
            iterations=1000,
            now=lambda: clock[0],
            mail_sender=mail,
        )
        self.addCleanup(store.close)
        return store, mail, clock

    def _session_rows(self, store):
        return [dict(row) for row in store._db.execute(
            'SELECT token_hash, user_id, expires_at, revoked FROM sessions '
            'ORDER BY user_id, token_hash').fetchall()]

    def _code_rows(self, store):
        return [dict(row) for row in store._db.execute(
            'SELECT id, user_id, purpose, attempts, consumed_at, invalidated_at, '
            'expires_at FROM auth_codes ORDER BY id').fetchall()]

    def _table_count(self, registry, table):
        return int(registry._db.execute(
            f'SELECT COUNT(*) FROM {table}').fetchone()[0])

    def test_expired_sessions_inert_retained_and_other_tenant_isolated(self):
        with tempfile.TemporaryDirectory(prefix='a571-sessions-') as root:
            store, _mail, clock = self._auth_store(root)
            tenant_a = store.create_tenant('A571 Synthetic Tenant A')
            tenant_b = store.create_tenant('A571 Synthetic Tenant B')
            email_a = 'synthetic.a571.alpha@example.invalid'
            email_b = 'synthetic.a571.bravo@example.invalid'
            password_a = 'Synthetic-A571-Password-Alpha-1'
            password_b = 'Synthetic-A571-Password-Bravo-1'
            new_password_a = 'Synthetic-A571-Password-Alpha-New-2'
            user_a = store.create_user(
                tenant_a, email_a, password_a, 'admin')
            user_b = store.create_user(
                tenant_b, email_b, password_b, 'member')
            t0 = clock[0]
            token_a, principal_a = store.authenticate(email_a, password_a)
            clock[0] = t0 + 3600.0
            token_b, principal_b = store.authenticate(email_b, password_b)

            self.assertEqual(store.resolve_session(token_a), principal_a)
            self.assertEqual(store.resolve_session(token_b), principal_b)
            before = self._session_rows(store)
            self.assertEqual(len(before), 2)

            # At A's exact 12h expiry boundary A is inert; B (issued 1h later)
            # is still live and its row/session is untouched by repeated A use.
            clock[0] = t0 + _SESSION_TTL
            for _ in range(3):
                with self.assertRaises(AuthError) as raised:
                    store.resolve_session(token_a)
                self.assertEqual(
                    str(raised.exception), 'Session expired or revoked')
                self.assertNotIn(token_a, str(raised.exception))
            self.assertEqual(store.resolve_session(token_b), principal_b)
            self.assertEqual(self._session_rows(store), before,
                             'expired session rows are retained inert, not purged')

            # A fresh A login works; expired token stays inert and retained.
            token_a2, principal_a2 = store.authenticate(email_a, password_a)
            self.assertEqual(principal_a2, principal_a)
            self.assertNotEqual(token_a2, token_a)
            with self.assertRaises(AuthError):
                store.resolve_session(token_a)
            self.assertEqual(store.resolve_session(token_a2), principal_a)
            self.assertEqual(len(self._session_rows(store)), 3)

            # Tenant-scoped password reset revokes only A's sessions (including
            # its expired retained row) and leaves B's session working.
            result = store.reset_password(tenant_a, email_a, new_password_a)
            self.assertEqual(result['sessions_revoked'], 2)
            with self.assertRaises(AuthError):
                store.resolve_session(token_a2)
            self.assertEqual(store.resolve_session(token_b), principal_b)
            rows = self._session_rows(store)
            self.assertEqual(len(rows), 3)
            for row in rows:
                if row['user_id'] == user_a:
                    self.assertEqual(row['revoked'], 1)
                else:
                    self.assertEqual(row['user_id'], user_b)
                    self.assertEqual(row['revoked'], 0)
            with self.assertRaises(AuthError):
                store.authenticate(email_a, password_a)
            token_a3, _principal = store.authenticate(email_a, new_password_a)
            self.assertEqual(store.resolve_session(token_a3), principal_a)
            self.assertEqual(store.resolve_session(token_b), principal_b)

    def test_expired_reset_codes_inert_retained_and_other_tenant_works(self):
        with tempfile.TemporaryDirectory(prefix='a571-codes-') as root:
            store, mail, clock = self._auth_store(root)
            tenant_a = store.create_tenant('A571 Synthetic Tenant A')
            tenant_b = store.create_tenant('A571 Synthetic Tenant B')
            email_a = 'synthetic.a571.alpha@example.invalid'
            email_b = 'synthetic.a571.bravo@example.invalid'
            password_a = 'Synthetic-A571-Password-Alpha-1'
            password_b = 'Synthetic-A571-Password-Bravo-1'
            new_password_a = 'Synthetic-A571-Password-Alpha-New-2'
            new_password_b = 'Synthetic-A571-Password-Bravo-New-2'
            user_a = store.create_user(
                tenant_a, email_a, password_a, 'admin')
            user_b = store.create_user(
                tenant_b, email_b, password_b, 'member')
            t0 = clock[0]

            store.request_password_reset_code(email_a)
            first = mail.messages[-1]
            self.assertEqual(first['purpose'], 'password_reset')
            self.assertEqual(first['expires_at'], t0 + _CODE_TTL_SECONDS)

            # Unexpired code works and is consumed; old password no longer logs in.
            clock[0] = t0 + _CODE_TTL_SECONDS - 1
            result = store.confirm_password_reset_code(
                email_a, first['code'], new_password_a)
            self.assertEqual(result['status'], 'password_reset')
            with self.assertRaises(AuthError):
                store.authenticate(email_a, password_a)
            token_a, principal_a = store.authenticate(email_a, new_password_a)

            # Issue A2 and a later B code so A expires before B.
            t1 = t0 + 1000.0
            clock[0] = t1
            store.request_password_reset_code(email_a)
            a2 = mail.messages[-1]
            expires_a2 = a2['expires_at']
            self.assertEqual(expires_a2, t1 + _CODE_TTL_SECONDS)
            clock[0] = t1 + 200.0
            store.request_password_reset_code(email_b)
            b1 = mail.messages[-1]
            expires_b = b1['expires_at']
            self.assertEqual(expires_b, t1 + 200.0 + _CODE_TTL_SECONDS)

            # At A's exact expiry the code is rejected generically, the row is
            # retained and invalidated, and A's password/session are unchanged.
            clock[0] = expires_a2
            for _ in range(2):
                with self.assertRaises(AuthError) as raised:
                    store.confirm_password_reset_code(
                        email_a, a2['code'],
                        'Synthetic-A571-Unused-Password-A-9')
                self.assertEqual(
                    str(raised.exception),
                    'Invalid or expired password reset code')
                self.assertNotIn(a2['code'], str(raised.exception))
            rows = self._code_rows(store)
            a_rows = [row for row in rows if row['user_id'] == user_a]
            self.assertEqual(len(a_rows), 2)
            expired_row = a_rows[-1]
            self.assertEqual(expired_row['expires_at'], expires_a2)
            self.assertEqual(expired_row['invalidated_at'], expires_a2)
            self.assertIsNone(expired_row['consumed_at'])
            self.assertEqual(expired_row['attempts'], 0)
            self.assertEqual(self._code_rows(store), rows)
            self.assertEqual(store.resolve_session(token_a), principal_a)

            # Cross-tenant attempt with B's unexpired code does not touch B's
            # code row; B's code still works at the same injected clock.
            with self.assertRaises(AuthError):
                store.confirm_password_reset_code(
                    email_b, b1['code'],
                    'Synthetic-A571-Unused-Password-B-9',
                    tenant_id=tenant_a)
            b_row = next(row for row in self._code_rows(store)
                         if row['user_id'] == user_b)
            self.assertIsNone(b_row['consumed_at'])
            self.assertIsNone(b_row['invalidated_at'])
            self.assertEqual(b_row['attempts'], 0)
            self.assertGreater(expires_b, clock[0])
            result_b = store.confirm_password_reset_code(
                email_b, b1['code'], new_password_b, tenant_id=tenant_b)
            self.assertEqual(result_b['status'], 'password_reset')
            with self.assertRaises(AuthError):
                store.authenticate(email_b, password_b)
            token_b, principal_b = store.authenticate(email_b, new_password_b)
            self.assertEqual(store.resolve_session(token_a), principal_a)
            self.assertEqual(store.resolve_session(token_b), principal_b)
            self.assertEqual(len(self._code_rows(store)), 3,
                             'consumed/expired code rows are retained')

    def test_expired_reset_tokens_inert_retained_and_tenant_scoped_revoke(self):
        with tempfile.TemporaryDirectory(prefix='a571-resets-') as root:
            clock = [BASE_DT]
            registry = PilotPasswordResetRegistry(
                str(Path(root) / 'pilot.sqlite3'),
                now=lambda: clock[0],
                id_generator=SequenceIds(),
                token_generator=SequenceTokens('atpr_'),
            )
            self.addCleanup(registry.close)

            a1 = registry.request_reset(
                TENANT_A, account_label=ACCOUNT_A, actor=ACTOR)
            token_a1 = a1['reset_token']
            id_a1 = a1['reset']['reset_id']
            self.assertEqual(a1['reset']['status'], 'active')
            self.assertEqual(
                a1['reset']['expires_at'],
                _iso(BASE_DT + timedelta(seconds=RESET_TOKEN_TTL_SECONDS)))
            clock[0] = BASE_DT + timedelta(seconds=300)
            b1 = registry.request_reset(
                TENANT_B, account_label=ACCOUNT_B, actor=ACTOR)
            token_b1 = b1['reset_token']
            id_b1 = b1['reset']['reset_id']
            self.assertEqual(b1['reset']['status'], 'active')

            clock[0] = BASE_DT + timedelta(seconds=RESET_TOKEN_TTL_SECONDS - 1)
            self.assertEqual(registry.verify_reset(token_a1)['status'], 'active')
            self.assertEqual(registry.verify_reset(token_b1)['status'], 'active')

            # Exact 15-minute boundary: A is inert/expired; B still active.
            clock[0] = BASE_DT + timedelta(seconds=RESET_TOKEN_TTL_SECONDS)
            for _ in range(2):
                with self.assertRaises(PasswordResetTokenError) as raised:
                    registry.verify_reset(token_a1)
                self.assertEqual(
                    str(raised.exception), 'Invalid or expired reset token')
                self.assertNotIn(token_a1, str(raised.exception))
                with self.assertRaises(PasswordResetTokenError):
                    registry.consume_reset(token_a1)
            a1_public = registry.get_reset(TENANT_A, id_a1)
            self.assertEqual(a1_public['status'], 'expired')
            self.assertTrue(a1_public['is_expired'])
            self.assertFalse(a1_public['is_active'])
            self.assertEqual(a1_public['revision'], 1)
            self.assertEqual(self._table_count(
                registry, 'pilot_password_resets'), 2)
            with self.assertRaises(sqlite3.DatabaseError):
                registry._db.execute(
                    'DELETE FROM pilot_password_resets WHERE tenant_id=?',
                    (TENANT_A,))
            registry._db.rollback()
            self.assertEqual(self._table_count(
                registry, 'pilot_password_resets'), 2,
                'reset rows are retained; delete trigger forbids purge')

            # B unexpired token still works after A expiry and consumes once.
            self.assertEqual(registry.verify_reset(token_b1)['status'], 'active')
            consumed_b = registry.consume_reset(token_b1, actor=ACTOR)
            self.assertEqual(consumed_b['status'], 'consumed')
            with self.assertRaises(PasswordResetTokenError):
                registry.consume_reset(token_b1)

            # Fresh A request supersedes the expired pending row; fresh B token
            # stays active; tenant-scoped revoke isolates A from B.
            clock[0] = BASE_DT + timedelta(seconds=1000)
            a2 = registry.request_reset(
                TENANT_A, account_label=ACCOUNT_A, actor=ACTOR)
            token_a2 = a2['reset_token']
            id_a2 = a2['reset']['reset_id']
            superseded = registry.get_reset(TENANT_A, id_a1)
            self.assertEqual(superseded['status'], 'revoked')
            self.assertEqual(superseded['revision'], 2)
            b2 = registry.request_reset(
                TENANT_B, account_label=ACCOUNT_B, actor=ACTOR)
            token_b2 = b2['reset_token']
            id_b2 = b2['reset']['reset_id']
            self.assertEqual(registry.verify_reset(token_b2)['status'], 'active')

            revoked = registry.revoke_reset(
                TENANT_A, id_a2, actor=ACTOR, actor_role='admin')
            self.assertEqual(revoked['status'], 'revoked')
            with self.assertRaises(PasswordResetNotFoundError):
                registry.revoke_reset(
                    TENANT_A, id_b2, actor=ACTOR, actor_role='admin')
            self.assertIsNone(registry.get_reset(TENANT_A, id_b2))
            with self.assertRaises(PasswordResetTokenError):
                registry.verify_reset(token_a2)
            self.assertEqual(registry.verify_reset(token_b2)['status'], 'active')
            self.assertEqual(
                registry.consume_reset(token_b2)['status'], 'consumed')

            self.assertEqual(self._table_count(
                registry, 'pilot_password_resets'), 4)
            self.assertEqual(self._table_count(
                registry, 'pilot_password_reset_events'), 8)
            raw = Path(registry.path).read_bytes()
            for token in (token_a1, token_b1, token_a2, token_b2):
                self.assertNotIn(token.encode(), raw)

    def test_expired_invite_tokens_inert_retained_and_tenant_scoped_revoke(self):
        with tempfile.TemporaryDirectory(prefix='a571-invites-') as root:
            clock = [BASE_DT]
            registry = PilotInviteRegistry(
                str(Path(root) / 'pilot.sqlite3'),
                now=lambda: clock[0],
                id_generator=SequenceIds(),
                token_generator=SequenceTokens('ati_'),
            )
            self.addCleanup(registry.close)

            a1 = registry.create_invite(
                TENANT_A, role='member', actor=ACTOR)
            token_a1 = a1['invite_token']
            id_a1 = a1['invite']['invite_id']
            self.assertEqual(a1['invite']['status'], 'active')
            self.assertEqual(
                a1['invite']['expires_at'],
                _iso(BASE_DT + timedelta(seconds=INVITE_TOKEN_TTL_SECONDS)))
            clock[0] = BASE_DT + timedelta(days=3)
            b1 = registry.create_invite(
                TENANT_B, role='member', actor=ACTOR)
            token_b1 = b1['invite_token']
            id_b1 = b1['invite']['invite_id']
            self.assertEqual(b1['invite']['status'], 'active')

            # Exact 7-day boundary: A is inert/expired; B still active.
            clock[0] = BASE_DT + timedelta(days=7)
            for _ in range(2):
                with self.assertRaises(TenantInviteTokenError) as raised:
                    registry.verify_invite(token_a1)
                self.assertEqual(
                    str(raised.exception), 'Invalid or expired invite')
                self.assertNotIn(token_a1, str(raised.exception))
                with self.assertRaises(TenantInviteTokenError):
                    registry.accept_invite(token_a1, actor=ACTOR)
            a1_public = registry.get_invite(TENANT_A, id_a1)
            self.assertEqual(a1_public['status'], 'expired')
            self.assertTrue(a1_public['is_expired'])
            self.assertFalse(a1_public['is_active'])
            self.assertEqual(a1_public['revision'], 1)
            self.assertEqual(self._table_count(registry, 'pilot_invites'), 2)
            with self.assertRaises(sqlite3.DatabaseError):
                registry._db.execute(
                    'DELETE FROM pilot_invites WHERE tenant_id=?', (TENANT_A,))
            registry._db.rollback()
            self.assertEqual(self._table_count(registry, 'pilot_invites'), 2,
                             'invite rows are retained; delete trigger forbids purge')

            # B unexpired invite still accepts once after A expiry.
            self.assertEqual(registry.verify_invite(token_b1)['status'], 'active')
            accepted_b = registry.accept_invite(token_b1, actor=ACTOR)
            self.assertEqual(accepted_b['status'], 'accepted')
            with self.assertRaises(TenantInviteTokenError):
                registry.accept_invite(token_b1, actor=ACTOR)

            # Resending the expired A invite issues a new token/expiry and
            # immediately invalidates the old token; B is unaffected.
            resent = registry.resend_invite(
                TENANT_A, id_a1, actor=ACTOR, actor_role='admin')
            token_a2 = resent['invite_token']
            self.assertEqual(resent['invite']['status'], 'active')
            self.assertEqual(
                resent['invite']['expires_at'],
                _iso(BASE_DT + timedelta(days=14)))
            with self.assertRaises(TenantInviteTokenError):
                registry.verify_invite(token_a1)
            with self.assertRaises(TenantInviteTokenError):
                registry.accept_invite(token_a1, actor=ACTOR)
            self.assertEqual(registry.verify_invite(token_a2)['status'], 'active')
            self.assertEqual(
                registry.accept_invite(token_a2, actor=ACTOR)['status'],
                'accepted')

            # Tenant-scoped revoke of a fresh A invite leaves a fresh B invite
            # active; cross-tenant revoke fails generically.
            a3 = registry.create_invite(TENANT_A, role='admin', actor=ACTOR)
            token_a3 = a3['invite_token']
            id_a3 = a3['invite']['invite_id']
            b2 = registry.create_invite(TENANT_B, role='member', actor=ACTOR)
            token_b2 = b2['invite_token']
            id_b2 = b2['invite']['invite_id']
            self.assertEqual(
                registry.revoke_invite(
                    TENANT_A, id_a3, actor=ACTOR, actor_role='admin')['status'],
                'revoked')
            with self.assertRaises(TenantInviteNotFoundError):
                registry.revoke_invite(
                    TENANT_A, id_b2, actor=ACTOR, actor_role='admin')
            self.assertIsNone(registry.get_invite(TENANT_A, id_b2))
            with self.assertRaises(TenantInviteTokenError):
                registry.verify_invite(token_a3)
            self.assertEqual(registry.verify_invite(token_b2)['status'], 'active')
            self.assertEqual(
                registry.accept_invite(token_b2, actor=ACTOR)['status'],
                'accepted')

            self.assertEqual(self._table_count(registry, 'pilot_invites'), 4)
            self.assertEqual(self._table_count(registry, 'pilot_invite_events'), 9)
            raw = Path(registry.path).read_bytes()
            for token in (token_a1, token_b1, token_a2, token_a3, token_b2):
                self.assertNotIn(token.encode(), raw)

    def test_tenant_scoped_retention_purge_keeps_all_expired_credentials_inert(self):
        with tempfile.TemporaryDirectory(prefix='a571-purge-') as root:
            root = Path(root)
            base_epoch = BASE_DT.timestamp()
            eval_dt = BASE_DT + timedelta(hours=12, minutes=30)
            eval_epoch = eval_dt.timestamp()
            auth_clock = [base_epoch]
            mail = SyntheticMailSender()
            auth = TenantAuthStore(
                str(root / 'auth.sqlite3'),
                iterations=1000,
                now=lambda: auth_clock[0],
                mail_sender=mail,
            )
            self.addCleanup(auth.close)
            tenant_a = auth.create_tenant('A571 Synthetic Tenant A')
            tenant_b = auth.create_tenant('A571 Synthetic Tenant B')
            email_a = 'synthetic.a571.retention.alpha@example.invalid'
            email_b = 'synthetic.a571.retention.bravo@example.invalid'
            password_a = 'Synthetic-A571-Retention-Alpha-1'
            password_b = 'Synthetic-A571-Retention-Bravo-1'
            new_password_b = 'Synthetic-A571-Retention-Bravo-New-2'
            auth.create_user(tenant_a, email_a, password_a, 'admin')
            auth.create_user(tenant_b, email_b, password_b, 'member')

            token_a, principal_a = auth.authenticate(email_a, password_a)
            auth_clock[0] = base_epoch + 3600.0
            token_b, principal_b = auth.authenticate(email_b, password_b)

            # Issue an expired A code and an unexpired B code at eval time.
            auth_clock[0] = eval_epoch - 601.0
            auth.request_password_reset_code(email_a)
            code_a = mail.messages[-1]['code']
            self.assertEqual(mail.messages[-1]['expires_at'], eval_epoch - 1.0)
            auth_clock[0] = eval_epoch - 300.0
            auth.request_password_reset_code(email_b)
            code_b = mail.messages[-1]['code']
            self.assertEqual(mail.messages[-1]['expires_at'], eval_epoch + 300.0)
            auth_clock[0] = eval_epoch

            dt_clock = [eval_dt]
            resets = PilotPasswordResetRegistry(
                str(root / 'pilot.sqlite3'),
                now=lambda: dt_clock[0],
                id_generator=SequenceIds(),
                token_generator=SequenceTokens('atpr_'),
            )
            self.addCleanup(resets.close)
            invites = PilotInviteRegistry(
                str(root / 'pilot.sqlite3'),
                now=lambda: dt_clock[0],
                id_generator=SequenceIds(),
                token_generator=SequenceTokens('ati_'),
            )
            self.addCleanup(invites.close)
            pilot = PilotStore(root / 'pilot.sqlite3')
            self.addCleanup(pilot.close)

            a_reset = resets.request_reset(
                tenant_a, account_label=ACCOUNT_A, actor=ACTOR,
                at=eval_dt - timedelta(seconds=RESET_TOKEN_TTL_SECONDS + 1))
            b_reset = resets.request_reset(
                tenant_b, account_label=ACCOUNT_B, actor=ACTOR,
                at=eval_dt - timedelta(seconds=300))
            token_a_reset = a_reset['reset_token']
            token_b_reset = b_reset['reset_token']
            a_invite = invites.create_invite(
                tenant_a, role='member', actor=ACTOR,
                at=eval_dt - timedelta(days=8))
            b_invite = invites.create_invite(
                tenant_b, role='member', actor=ACTOR,
                at=eval_dt - timedelta(days=1))
            token_a_invite = a_invite['invite_token']
            token_b_invite = b_invite['invite_token']

            shared_site = 'a571-shared-retention-site'
            for tenant_id, email, measured_at, level in (
                    (tenant_a, email_a, eval_dt - timedelta(days=40), 185000),
                    (tenant_b, email_b, eval_dt - timedelta(days=50), 195000)):
                pilot.insert_readings(tenant_id, [{
                    'site_id': shared_site,
                    'measured_at': _iso(measured_at),
                    'tank_capacity_l': 500000,
                    'fuel_level_l': level,
                    'burn_lph': 4200,
                    'reserve_l': 50000,
                    'next_delivery_at': None,
                    'next_delivery_l': None,
                    'delivery_confirmed': False,
                }], actor=email, source='manual')

            def snapshot():
                sessions = [tuple(row) for row in auth._db.execute(
                    'SELECT user_id, expires_at, revoked FROM sessions '
                    'ORDER BY user_id, token_hash').fetchall()]
                codes = [tuple(row) for row in auth._db.execute(
                    'SELECT user_id, purpose, attempts, consumed_at, '
                    'invalidated_at FROM auth_codes ORDER BY id').fetchall()]
                reset_rows = [
                    (item['tenant_id'], item['reset_id'], item['status'],
                     item['revision'])
                    for tenant_id in (tenant_a, tenant_b)
                    for item in resets.list_resets(
                        tenant_id, at=eval_dt)['items']]
                invite_rows = [
                    (item['tenant_id'], item['invite_id'], item['status'],
                     item['revision'])
                    for tenant_id in (tenant_a, tenant_b)
                    for item in invites.list_invites(
                        tenant_id, at=eval_dt)['items']]
                return sessions, codes, sorted(reset_rows), sorted(invite_rows)

            before = snapshot()
            self.assertEqual(len(before[0]), 2)
            self.assertEqual(len(before[1]), 2)
            self.assertEqual(len(before[2]), 2)
            self.assertEqual(len(before[3]), 2)

            # Expired A credentials are inert; unexpired B credentials work.
            with self.assertRaises(AuthError):
                auth.resolve_session(token_a)
            self.assertEqual(auth.resolve_session(token_b), principal_b)
            with self.assertRaises(PasswordResetTokenError):
                resets.verify_reset(token_a_reset)
            self.assertEqual(resets.verify_reset(token_b_reset)['status'], 'active')
            with self.assertRaises(TenantInviteTokenError):
                invites.verify_invite(token_a_invite)
            self.assertEqual(invites.verify_invite(token_b_invite)['status'], 'active')
            self.assertEqual(snapshot(), before)

            # Existing tenant-scoped retention purge deletes only A's expired
            # reading; it does not purge credentials or touch B.
            policy = retention.RetentionPolicy(
                readings_days=30, policy_id='a571-credential-purge-gate')
            plan = retention.build_retention_plan(
                principal_a, auth=auth, policy=policy, pilot_store=pilot,
                now=eval_dt)
            self.assertEqual(plan['tenant_id'], tenant_a)
            self.assertTrue(plan['dry_run'])
            self.assertEqual(plan['counts']['planned_records'], 1)
            self.assertIn(
                {'category': 'accounts_sessions',
                 'reason': 'account_closure_not_supported'},
                plan['protected_categories'])
            receipt = retention.execute_retention_plan(
                plan, principal_a, auth=auth, pilot_store=pilot, now=eval_dt)
            self.assertEqual(receipt['deleted']['readings'], 1)
            self.assertEqual(pilot.export_readings(tenant_a, shared_site), [])
            self.assertEqual(
                len(pilot.export_readings(tenant_b, shared_site)), 1)
            self.assertEqual(snapshot(), before,
                             'retention purge leaves all auth/reset/invite rows untouched')

            # Expired A credentials remain inert after purge; unexpired B work.
            with self.assertRaises(AuthError):
                auth.resolve_session(token_a)
            self.assertEqual(auth.resolve_session(token_b), principal_b)
            with self.assertRaises(PasswordResetTokenError):
                resets.verify_reset(token_a_reset)
            self.assertEqual(resets.verify_reset(token_b_reset)['status'], 'active')
            with self.assertRaises(TenantInviteTokenError):
                invites.verify_invite(token_a_invite)
            self.assertEqual(invites.verify_invite(token_b_invite)['status'], 'active')

            # Expired A 6-digit code is rejected and retained invalidated;
            # A's password is unchanged. B's unexpired code still resets.
            with self.assertRaises(AuthError) as raised:
                auth.confirm_password_reset_code(
                    email_a, code_a, 'Synthetic-A571-Unused-A-99')
            self.assertEqual(
                str(raised.exception), 'Invalid or expired password reset code')
            self.assertNotIn(code_a, str(raised.exception))
            self.assertEqual(
                auth.authenticate(email_a, password_a)[1]['tenant_id'], tenant_a)
            result_b = auth.confirm_password_reset_code(
                email_b, code_b, new_password_b)
            self.assertEqual(result_b['status'], 'password_reset')
            with self.assertRaises(AuthError):
                auth.authenticate(email_b, password_b)
            self.assertEqual(
                resets.consume_reset(token_b_reset, at=eval_dt)['status'],
                'consumed')
            self.assertEqual(
                invites.accept_invite(
                    token_b_invite, at=eval_dt, actor=ACTOR)['status'],
                'accepted')
            with self.assertRaises(PasswordResetTokenError):
                resets.verify_reset(token_a_reset)
            with self.assertRaises(TenantInviteTokenError):
                invites.verify_invite(token_a_invite)
            self.assertEqual(self._table_count(resets, 'pilot_password_resets'), 2)
            self.assertEqual(self._table_count(invites, 'pilot_invites'), 2)
            code_rows = self._code_rows(auth)
            self.assertEqual(len(code_rows), 2)
            self.assertIsNotNone(code_rows[0]['invalidated_at'])
            self.assertIsNone(code_rows[0]['consumed_at'])
            self.assertIsNotNone(code_rows[1]['consumed_at'])
            receipt_text = json.dumps(receipt, default=str)
            for marker in (
                    token_a, token_b, token_a_reset, token_b_reset,
                    token_a_invite, token_b_invite, code_a, code_b,
                    password_a, password_b, email_a, email_b):
                self.assertNotIn(marker, receipt_text)


if __name__ == '__main__':
    unittest.main()
