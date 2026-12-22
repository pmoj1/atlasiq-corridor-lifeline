"""A576 pilot credential-storage hashing gate.

Synthetic credentials, temp private SQLite and loopback HTTP only. No real
accounts, customers, secrets, email, provider/LLM calls or network.

Audit-first evidence (read-only):
- ``tenant_auth._hash_password`` uses a fresh 16-byte random salt per call and
  PBKDF2-HMAC-SHA256; ``_verify_password`` validates the stored scheme/bounds
  and constant-time compares the digest.
- ``TenantAuthStore.authenticate`` accepts correct credentials and maps wrong,
  empty, non-string and oversized passwords to the fixed generic
  ``Invalid email or password`` without echoing input.
- Session tokens are stored only as SHA-256 ``token_hash``; reset/invite/API
  key credentials store only hashes and return raw values once.
- This gate asserts actual behaviour only; it edits no auth or backend code and
  records any reachable surface gap honestly in DONE rather than widening scope.
**NOT YET READY FOR PILOTS** retained.
"""
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline import tenant_auth
from corridor_lifeline.mining_server import MiningService
from corridor_lifeline.tenant_auth import AuthError, TenantAuthStore

TOKEN = 'c' * 32
T0 = 1_800_000_000.0
EMAIL_A1 = 'synthetic.a576.alpha.one@example.invalid'
EMAIL_A2 = 'synthetic.a576.alpha.two@example.invalid'
EMAIL_B1 = 'synthetic.a576.bravo.one@example.invalid'
PASSWORD_SAME = 'Synthetic-a576-shared-password-1'
PASSWORD_NEW = 'Synthetic-a576-new-password-2'
WRONG_PASSWORD = 'Synthetic-a576-wrong-password-3'
POLICY_ERROR = 'Password must be 12 characters or more and at most 4096 bytes'
AUTH_ERROR = 'Invalid email or password'


class PilotCredentialStorageGateTests(unittest.TestCase):
    def assert_fixed_auth_error(self, caught, forbidden):
        self.assertEqual(str(caught.exception), AUTH_ERROR)
        text = str(caught.exception)
        for marker in forbidden:
            self.assertNotIn(marker, text)

    def assert_no_markers(self, value, markers, label=''):
        text = value if isinstance(value, str) else json.dumps(
            value, sort_keys=True, default=str)
        for marker in markers:
            if marker:
                self.assertNotIn(
                    str(marker), text,
                    f'{label}: credential marker leaked')

    def test_salted_unique_password_hashes_and_verification_fail_closed(self):
        self.assertEqual(tenant_auth._DEFAULT_ITERATIONS, 600_000)
        with tempfile.TemporaryDirectory(prefix='a576-pass-') as tmp:
            path = Path(tmp) / 'auth.sqlite3'
            store = TenantAuthStore(str(path), now=lambda: T0)
            self.addCleanup(store.close)
            tenant_a = store.create_tenant('Synthetic A576 Alpha')
            tenant_b = store.create_tenant('Synthetic A576 Bravo')
            user_a1 = store.create_user(
                tenant_a, EMAIL_A1, PASSWORD_SAME, 'admin')
            user_a2 = store.create_user(
                tenant_a, EMAIL_A2, PASSWORD_SAME, 'member')
            user_b1 = store.create_user(
                tenant_b, EMAIL_B1, PASSWORD_SAME, 'admin')
            self.assertEqual(len({user_a1, user_a2, user_b1}), 3)

            # Same plaintext password for three different users/tenants yields
            # three distinct random salts and three distinct PBKDF2 digests.
            stored = {}
            for email in (EMAIL_A1, EMAIL_A2, EMAIL_B1):
                row = store._db.execute(
                    'SELECT password_hash FROM users WHERE email=?',
                    (email,)).fetchone()
                value = row['password_hash']
                self.assertNotIn(PASSWORD_SAME, value)
                parts = value.split('$')
                self.assertEqual(len(parts), 4)
                scheme, iterations, salt, digest = parts
                self.assertEqual(scheme, 'pbkdf2_sha256')
                self.assertEqual(iterations, '600000')
                self.assertRegex(salt, r'^[0-9a-f]{32}$')
                self.assertRegex(digest, r'^[0-9a-f]{64}$')
                stored[email] = (salt, digest)
            self.assertEqual(len({v[0] for v in stored.values()}), 3)
            self.assertEqual(len({v[1] for v in stored.values()}), 3)
            self.assertNotIn(PASSWORD_SAME, json.dumps(stored, sort_keys=True))

            raw_blob = path.read_bytes()
            self.assertNotIn(PASSWORD_SAME.encode('utf-8'), raw_blob)
            self.assertNotIn(PASSWORD_SAME, json.dumps([
                tuple(row) for row in store._db.execute(
                    'SELECT * FROM users ORDER BY email')
            ], default=str))
            audit_before = store.audit_for_tenant(tenant_a)
            self.assertNotIn(PASSWORD_SAME, json.dumps(audit_before))
            self.assertNotIn('pbkdf2_sha256', json.dumps(audit_before))

            # Correct verification works for each user and creates a session
            # whose raw token is absent from DB while its SHA-256 hash is stored.
            tokens = {}
            for email, expected_tenant in (
                    (EMAIL_A1, tenant_a), (EMAIL_A2, tenant_a),
                    (EMAIL_B1, tenant_b)):
                token, principal = store.authenticate(email, PASSWORD_SAME)
                self.assertTrue(token)
                self.assertEqual(principal['email'], email)
                self.assertEqual(principal['tenant_id'], expected_tenant)
                tokens[email] = token
                self.assertNotIn(token.encode('utf-8'), path.read_bytes())
                expected_hash = hashlib.sha256(token.encode('utf-8')).hexdigest()
                row = store._db.execute(
                    'SELECT token_hash FROM sessions WHERE token_hash=?',
                    (expected_hash,)).fetchone()
                self.assertIsNotNone(row)
                self.assertRegex(row['token_hash'], r'^[0-9a-f]{64}$')

            # Wrong, empty, non-string and oversized credentials all fail with
            # the same fixed secret-free error; no credential is echoed.
            bad_inputs = (WRONG_PASSWORD, '', 'x' * 4097)
            for index, bad in enumerate(bad_inputs):
                with self.subTest(bad=index):
                    with self.assertRaises(AuthError) as caught:
                        store.authenticate(EMAIL_A1, bad)
                    self.assert_fixed_auth_error(
                        caught, (PASSWORD_SAME, WRONG_PASSWORD,
                                 'x' * 32))
            # Separate user for non-string and multi-byte oversized examples
            # so the first account stays below the 5-failure lockout threshold.
            for bad in (None, 'é' * 3000):  # >4096 UTF-8 bytes despite <4096 chars
                with self.assertRaises(AuthError) as caught:
                    store.authenticate(EMAIL_A2, bad)
                self.assert_fixed_auth_error(
                    caught, (PASSWORD_SAME, WRONG_PASSWORD, 'é' * 10))
            # After three failures (not five) on A1, the correct password still
            # works and clears failure state; errors never leak submitted values.
            token_after, principal_after = store.authenticate(
                EMAIL_A1, PASSWORD_SAME)
            self.assertTrue(token_after)
            self.assertEqual(principal_after['email'], EMAIL_A1)
            row = store._db.execute(
                'SELECT failed_attempts, locked_until FROM users WHERE email=?',
                (EMAIL_A1,)).fetchone()
            self.assertEqual(row['failed_attempts'], 0)
            self.assertEqual(row['locked_until'], 0)

            # Create/replace policy also rejects weak and oversized new
            # passwords fixed secret-free without creating a user.
            users_before = store._db.execute(
                'SELECT COUNT(*) FROM users').fetchone()[0]
            audit_count_before = store._db.execute(
                'SELECT COUNT(*) FROM auth_audit').fetchone()[0]
            for index, bad in enumerate(('short', '', 'x' * 4097)):
                email = f'synthetic.a576.weak{index}@example.invalid'
                with self.subTest(create_bad=index):
                    with self.assertRaises(AuthError) as caught:
                        store.create_user(tenant_a, email, bad)
                    self.assertEqual(str(caught.exception), POLICY_ERROR)
                    if isinstance(bad, str) and bad:
                        self.assertNotIn(bad, str(caught.exception))
            self.assertEqual(store._db.execute(
                'SELECT COUNT(*) FROM users').fetchone()[0], users_before)
            self.assertEqual(store._db.execute(
                'SELECT COUNT(*) FROM auth_audit').fetchone()[0],
                audit_count_before)

            # Reset to a new password yields another fresh salt/digest; old
            # plaintext/hash never appears in DB bytes or audit text.
            old_hash = store._db.execute(
                'SELECT password_hash FROM users WHERE email=?',
                (EMAIL_A1,)).fetchone()['password_hash']
            reset = store.reset_password(tenant_a, EMAIL_A1, PASSWORD_NEW)
            self.assertEqual(reset['status'], 'password_reset')
            new_hash = store._db.execute(
                'SELECT password_hash FROM users WHERE email=?',
                (EMAIL_A1,)).fetchone()['password_hash']
            self.assertNotEqual(old_hash, new_hash)
            self.assertNotIn(PASSWORD_NEW, new_hash)
            self.assertNotIn(PASSWORD_NEW.encode('utf-8'), path.read_bytes())
            with self.assertRaises(AuthError) as caught:
                store.authenticate(EMAIL_A1, PASSWORD_SAME)
            self.assert_fixed_auth_error(
                caught, (PASSWORD_SAME, PASSWORD_NEW, old_hash, new_hash))
            new_token, new_principal = store.authenticate(EMAIL_A1, PASSWORD_NEW)
            self.assertTrue(new_token)
            self.assertEqual(new_principal['tenant_id'], tenant_a)
            for text in (
                    json.dumps(store.audit_for_tenant(tenant_a)),
                    json.dumps(store.audit_for_tenant(tenant_b))):
                for secret in (PASSWORD_SAME, PASSWORD_NEW,
                               old_hash, new_hash, 'pbkdf2_sha256'):
                    self.assertNotIn(secret, text)
            self.assertTrue(store.verify_audit_chain()['ok'])

    def test_no_credentials_in_reachable_audit_export_and_summary_surfaces(self):
        with tempfile.TemporaryDirectory(prefix='a576-surfaces-') as tmp:
            root = Path(tmp)
            service = MiningService(
                str(root), TOKEN, auth_iterations=1000)
            server = ThreadingHTTPServer(
                ('127.0.0.1', 0), service.handler())
            thread = threading.Thread(
                target=server.serve_forever, daemon=True)
            thread.start()
            self.addCleanup(self._close_service, service, server, thread)
            base = f'http://127.0.0.1:{server.server_port}'
            service.auth._now = lambda: T0
            service.credential_rotation._now = lambda: T0
            service.pilot_password_resets._now = lambda: T0
            tenant_a = service.auth.create_tenant('Synthetic A576 Surface A')
            tenant_b = service.auth.create_tenant('Synthetic A576 Surface B')
            service.auth.create_user(
                tenant_a, EMAIL_A1, PASSWORD_SAME, 'admin')
            service.auth.create_user(
                tenant_b, EMAIL_B1, PASSWORD_NEW, 'admin')

            def request(path, method='GET', body=None, cookie='', raw=None,
                        content_type='application/json'):
                headers = {
                    'Origin': base,
                    'X-AtlasIQ-Token': service.csrf,
                }
                if cookie:
                    headers['Cookie'] = cookie
                data = raw
                if data is None and body is not None:
                    data = json.dumps(body).encode('utf-8')
                    headers['Content-Type'] = content_type
                elif raw is not None and content_type:
                    headers['Content-Type'] = content_type
                req = Request(base + path, data=data, headers=headers,
                              method=method)
                try:
                    response = urlopen(req, timeout=10)
                except HTTPError as exc:
                    response = exc
                raw_body = response.read()
                ctype = response.headers.get('Content-Type') or ''
                payload = (json.loads(raw_body)
                           if 'json' in ctype and raw_body else raw_body)
                return response.status, payload, response.headers

            status, login_payload, login_headers = request(
                '/api/pilot/login', method='POST',
                body={'email': EMAIL_A1, 'password': PASSWORD_SAME})
            self.assertEqual(status, 200, login_payload)
            self.assertEqual(login_payload['status'], 'authenticated')
            cookie = login_headers['Set-Cookie'].split(';', 1)[0]
            raw_session_token = cookie.split('=', 1)[1]

            # Reading makes export.csv meaningful; it has no credential fields.
            measured_at = (
                datetime.now(timezone.utc) - timedelta(minutes=1)
            ).isoformat(timespec='seconds')
            status, reading_payload, _ = request(
                '/api/pilot/readings', method='POST', cookie=cookie,
                body={
                    'site_id': 'a576-surface-site',
                    'measured_at': measured_at,
                    'tank_capacity_l': 500000,
                    'fuel_level_l': 185000,
                    'burn_lph': 4200,
                    'reserve_l': 50000,
                })
            self.assertEqual(status, 201, reading_payload)

            principal = service.auth.resolve_session(raw_session_token)
            reset_result, reset_status = service.pilot_request_password_reset(
                principal, 'Synthetic A576 Reset Label')
            self.assertEqual(reset_status, 201, reset_result)
            raw_reset_token = reset_result['reset_token']
            invite_result, invite_status = service.pilot_create_invite(
                principal, 'member')
            self.assertEqual(invite_status, 201, invite_result)
            raw_invite_token = invite_result['invite_token']

            status, session_payload, _ = request(
                '/api/pilot/session', cookie=cookie)
            self.assertEqual(status, 200, session_payload)
            status, audit_payload, _ = request(
                '/api/pilot/audit', cookie=cookie)
            self.assertEqual(status, 200, audit_payload)
            status, export_raw, export_headers = request(
                '/api/pilot/export.csv', cookie=cookie)
            self.assertEqual(status, 200)
            self.assertIn('text/csv', export_headers.get('Content-Type', ''))
            status, agents_payload, _ = request(
                '/api/pilot/agents', cookie=cookie)
            self.assertEqual(status, 200, agents_payload)
            status, operator_payload, _ = request(
                '/api/pilot/operator-summary', cookie=cookie)
            self.assertEqual(status, 200, operator_payload)
            status, sites_payload, _ = request(
                '/api/pilot/sites', cookie=cookie)
            self.assertEqual(status, 200, sites_payload)
            status, readings_payload, _ = request(
                '/api/pilot/readings', cookie=cookie)
            self.assertEqual(status, 200, readings_payload)

            credential_markers = (
                PASSWORD_SAME, PASSWORD_NEW, WRONG_PASSWORD,
                raw_session_token, raw_reset_token, raw_invite_token,
                service.csrf, TOKEN,
                'pbkdf2_sha256$', 'password_hash', 'secret_hash',
                'token_hash',
            )
            for label, payload in (
                    ('login', login_payload),
                    ('session', session_payload),
                    ('audit', audit_payload),
                    ('export', export_raw),
                    ('agents', agents_payload),
                    ('operator-summary', operator_payload),
                    ('sites', sites_payload),
                    ('readings', readings_payload)):
                self.assert_no_markers(
                    payload, credential_markers, label)

            # Raw persisted DB bytes likewise contain no plaintext passwords
            # or raw session/reset/invite credentials; hashed forms remain.
            auth_bytes = (root / 'auth.sqlite3').read_bytes()
            pilot_bytes = (root / 'pilot.sqlite3').read_bytes()
            for marker in (PASSWORD_SAME, PASSWORD_NEW,
                           raw_session_token, raw_reset_token,
                           raw_invite_token, service.csrf, TOKEN):
                self.assertNotIn(marker.encode('utf-8'), auth_bytes)
                self.assertNotIn(marker.encode('utf-8'), pilot_bytes)
            self.assertIn(b'pbkdf2_sha256$1000$', auth_bytes)
            self.assertIn(
                hashlib.sha256(raw_session_token.encode()).hexdigest().encode(),
                auth_bytes)
            row = service.auth._db.execute(
                'SELECT password_hash FROM users WHERE email=?',
                (EMAIL_A1,)).fetchone()
            self.assertNotIn(PASSWORD_SAME, row['password_hash'])
            self.assertRegex(
                row['password_hash'],
                r'^pbkdf2_sha256\$1000\$[0-9a-f]{32}\$[0-9a-f]{64}$')

    @staticmethod
    def _close_service(service, server, thread):
        server.shutdown()
        server.server_close()
        thread.join(timeout=10)
        service.close()


if __name__ == '__main__':
    unittest.main()
