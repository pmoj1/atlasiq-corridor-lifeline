"""A574: pilot concurrent session-revocation race gate.

Synthetic temp SQLite + real in-process loopback server only; no real users,
customers, secrets, provider/LLM calls, network, deployment or package installs.
**NOT YET READY FOR PILOTS** retained.

Deterministic concurrency proof using barriers/events and injected clocks (no
sleeps as proof): concurrent revoke calls serialize and audit once, revoked
sessions never resurrect, concurrent authenticated HTTP reads/writes waiting at
the request-auth boundary fail closed 401 after revocation with no DB mutation,
no cross-tenant leakage, and consistent auth audit/state. Revocation is
enforced at request-entry authentication (``TenantAuthStore.resolve_session``);
an HTTP handler already past authentication before revocation is not
retroactively cancelled (documented limit in A574 DONE).
"""
from datetime import datetime, timedelta, timezone
import hashlib
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

from corridor_lifeline.tenant_auth import AuthError, TenantAuthStore
from corridor_lifeline.mining_server import MiningService

UTC = timezone.utc
T0 = datetime(2026, 12, 23, 4, 50, tzinfo=UTC)
EMAIL_A = 'synthetic.a574.alpha@example.invalid'
EMAIL_B = 'synthetic.a574.bravo@example.invalid'
PASSWORD_A = 'synthetic-a574-alpha-password-1'
PASSWORD_B = 'synthetic-a574-bravo-password-2'
SITE_A = 'synthetic-a574-alpha-site'
SITE_B = 'synthetic-a574-bravo-site'
SITE_A_NEW = 'synthetic-a574-alpha-new-site'
TOKEN_RE = r'^[A-Za-z0-9_-]{43}$'
HEX32 = r'^[0-9a-f]{32}$'
FIXED_401 = 'Sign in with a pilot account to continue.'
PROTECTED_MESSAGE = FIXED_401


def iso(value):
    return value.astimezone(UTC).isoformat(timespec='microseconds')


def db_snapshot(directory):
    result = {}
    for name in ('auth.sqlite3', 'pilot.sqlite3'):
        path = Path(directory) / name
        if not path.exists():
            continue
        connection = sqlite3.connect(str(path))
        try:
            tables = [
                row[0] for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' "
                    "AND name NOT LIKE 'sqlite_%' ORDER BY name")
            ]
            result[name] = {
                table: connection.execute(
                    f'SELECT * FROM "{table}" ORDER BY 1').fetchall()
                for table in tables
            }
        finally:
            connection.close()
    return result


class PilotSessionStoreRaceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='a574-store-')
        self.addCleanup(self.tmp.cleanup)
        self.auth_path = Path(self.tmp.name) / 'auth.sqlite3'
        self.auth = TenantAuthStore(str(self.auth_path), iterations=1000)
        self.addCleanup(self.auth.close)
        self.clock = [T0.timestamp()]
        self.auth._now = lambda: self.clock[0]
        self.tenant_a = self.auth.create_tenant('Synthetic A574 Alpha')
        self.tenant_b = self.auth.create_tenant('Synthetic A574 Bravo')
        self.user_a = self.auth.create_user(
            self.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        self.user_b = self.auth.create_user(
            self.tenant_b, EMAIL_B, PASSWORD_B, 'admin')
        self.token_a, self.principal_a = self.auth.authenticate(
            EMAIL_A, PASSWORD_A)
        self.token_b, self.principal_b = self.auth.authenticate(
            EMAIL_B, PASSWORD_B)

    def test_concurrent_revoke_serializes_once_no_resurrection_audit_consistent(self):
        workers = 12
        barrier = threading.Barrier(workers)
        errors = []

        def revoke_worker():
            try:
                barrier.wait(timeout=5)
                self.auth.revoke_session(self.token_a)
            except BaseException as exc:
                errors.append(exc)

        threads = [threading.Thread(target=revoke_worker)
                   for _ in range(workers)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(errors, [])
        events = [row['event'] for row in
                  self.auth.audit_for_tenant(self.tenant_a)]
        self.assertEqual(events.count('session_revoked'), 1)
        self.assertTrue(self.auth.verify_audit_chain()['ok'])
        connection = sqlite3.connect(str(self.auth_path))
        try:
            row = connection.execute(
                'SELECT revoked FROM sessions WHERE token_hash=?',
                (hashlib.sha256(self.token_a.encode()).hexdigest(),)).fetchone()
        finally:
            connection.close()
        self.assertEqual(row, (1,))
        with self.assertRaises(AuthError):
            self.auth.resolve_session(self.token_a)

        # Concurrent post-revocation resolutions all fail closed.
        resolve_workers = 16
        resolve_barrier = threading.Barrier(resolve_workers)
        outcomes = []
        resolve_errors = []

        def resolve_worker():
            try:
                resolve_barrier.wait(timeout=5)
                try:
                    self.auth.resolve_session(self.token_a)
                    outcomes.append('resolved')
                except AuthError:
                    outcomes.append('denied')
            except BaseException as exc:
                resolve_errors.append(exc)

        resolve_threads = [threading.Thread(target=resolve_worker)
                           for _ in range(resolve_workers)]
        for thread in resolve_threads:
            thread.start()
        for thread in resolve_threads:
            thread.join(timeout=10)
        self.assertFalse(any(thread.is_alive() for thread in resolve_threads))
        self.assertEqual(resolve_errors, [])
        self.assertEqual(outcomes, ['denied'] * resolve_workers)
        # Duplicate revocation stays idempotent; other tenant unaffected.
        self.auth.revoke_session(self.token_a)
        self.assertEqual(
            [row['event'] for row in self.auth.audit_for_tenant(self.tenant_a)]
            .count('session_revoked'), 1)
        self.assertEqual(
            self.auth.resolve_session(self.token_b)['tenant_id'], self.tenant_b)
        self.assertEqual(
            self.auth.require_tenant(self.principal_b, self.tenant_b),
            self.principal_b)
        # Fresh login works; old token never resurrects.
        new_token, new_principal = self.auth.authenticate(EMAIL_A, PASSWORD_A)
        self.assertNotEqual(new_token, self.token_a)
        self.assertEqual(new_principal['tenant_id'], self.tenant_a)
        self.assertEqual(
            self.auth.resolve_session(new_token)['tenant_id'], self.tenant_a)
        with self.assertRaises(AuthError):
            self.auth.resolve_session(self.token_a)
        self.assertTrue(self.auth.verify_audit_chain()['ok'])

    def test_injected_clock_expiry_and_concurrent_resolutions_fail_closed(self):
        # Advance the injected clock beyond the fixed 12h TTL; concurrent
        # resolutions of both tenants fail without mutating sessions/audit.
        before = db_snapshot(self.tmp.name)
        self.clock[0] = T0.timestamp() + 12 * 3600 + 1
        workers = 16
        barrier = threading.Barrier(workers)
        outcomes = []
        errors = []

        def expired_resolver(index):
            try:
                barrier.wait(timeout=5)
                token = self.token_a if index % 2 == 0 else self.token_b
                try:
                    self.auth.resolve_session(token)
                    outcomes.append('resolved')
                except AuthError:
                    outcomes.append('denied')
            except BaseException as exc:
                errors.append(exc)

        threads = [threading.Thread(target=expired_resolver, args=(i,))
                   for i in range(workers)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(errors, [])
        self.assertEqual(outcomes, ['denied'] * workers)
        self.assertEqual(db_snapshot(self.tmp.name), before)
        # Revoking expired tokens is idempotent and cannot create resurrection.
        self.auth.revoke_session(self.token_a)
        self.auth.revoke_session(self.token_b)
        self.assertTrue(self.auth.verify_audit_chain()['ok'])
        with self.assertRaises(AuthError):
            self.auth.resolve_session(self.token_a)
        with self.assertRaises(AuthError):
            self.auth.resolve_session(self.token_b)


class PilotSessionHttpRaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='a574-http-')
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.service = MiningService(
            cls.tmp.name, 'x' * 32, pilot_only=True, auth_iterations=1000)
        cls.addClassCleanup(cls.service.close)
        cls.clock = [T0.timestamp()]
        cls.service.auth._now = lambda: cls.clock[0]
        cls.tenant_a = cls.service.auth.create_tenant('Synthetic A574 HTTP A')
        cls.tenant_b = cls.service.auth.create_tenant('Synthetic A574 HTTP B')
        cls.service.auth.create_user(cls.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        cls.service.auth.create_user(cls.tenant_b, EMAIL_B, PASSWORD_B, 'admin')
        cls.server = ThreadingHTTPServer(
            ('127.0.0.1', 0), cls.service.handler())
        cls.thread = threading.Thread(
            target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

        def stop():
            cls.server.shutdown()
            cls.server.server_close()
            cls.thread.join(timeout=5)

        cls.addClassCleanup(stop)
        cls.base = f'http://127.0.0.1:{cls.server.server_port}'

    def setUp(self):
        # Seed one own-tenant reading per tenant for read/write/delete race
        # targets; deterministic injected-clock auth only, real UTC timestamps
        # for pilot readings.
        measured = iso(datetime.now(UTC) - timedelta(minutes=10))
        for tenant, actor, site, level in (
                (self.tenant_a, EMAIL_A, SITE_A, 181000),
                (self.tenant_b, EMAIL_B, SITE_B, 219000)):
            self.service.pilot_store.insert_readings(
                tenant,
                [{'site_id': site, 'measured_at': measured,
                  'tank_capacity_l': 500000, 'fuel_level_l': level,
                  'burn_lph': 4200, 'reserve_l': 50000}],
                actor=actor, source='manual')
        self.cookie_a, self.token_a = self._login(EMAIL_A, PASSWORD_A)
        self.cookie_b, self.token_b = self._login(EMAIL_B, PASSWORD_B)

    def _request(self, method, path, *, body=None, cookie='', timeout=10):
        headers = {
            'Origin': self.base,
            'X-AtlasIQ-Token': self.service.csrf,
        }
        if cookie:
            headers['Cookie'] = cookie
        data = None
        if body is not None:
            data = json.dumps(body).encode('utf-8')
            headers['Content-Type'] = 'application/json'
        elif method in ('POST', 'DELETE'):
            data = b''
        request = Request(self.base + path, data=data, headers=headers,
                          method=method)
        opener = build_opener(ProxyHandler({}))
        try:
            response = opener.open(request, timeout=timeout)
        except HTTPError as exc:
            response = exc
        raw = response.read()
        content_type = response.headers.get('Content-Type') or ''
        if 'json' in content_type and raw:
            payload = json.loads(raw.decode('utf-8'))
        else:
            payload = raw
        return response.status, payload, response.headers, raw

    def _login(self, email, password):
        status, payload, headers, raw = self._request(
            'POST', '/api/pilot/login',
            body={'email': email, 'password': password})
        self.assertEqual(status, 200, raw[:200])
        header = headers.get('Set-Cookie') or ''
        self.assertIn('atlasiq_pilot_session=', header)
        cookie = header.split(';', 1)[0]
        token = cookie.split('=', 1)[1]
        self.assertRegex(token, TOKEN_RE)
        return cookie, token

    def _assert_fixed_401(self, result, forbidden=()):
        status, payload, headers, raw = result
        self.assertEqual(status, 401, (status, payload))
        self.assertIsInstance(payload, dict)
        self.assertEqual(set(payload), {'error', 'request_id'})
        self.assertEqual(payload['error'], FIXED_401)
        self.assertRegex(payload['request_id'], HEX32)
        self.assertEqual(headers.get('X-Request-ID'), payload['request_id'])
        self.assertIsNone(headers.get('Set-Cookie'))
        self.assertEqual(headers.get('Cache-Control'), 'no-store')
        self.assertEqual(headers.get('X-Content-Type-Options'), 'nosniff')
        text = raw.decode('utf-8', errors='replace')
        for marker in forbidden:
            self.assertNotIn(marker, text)
        self.assertNotIn('Traceback', text)
        self.assertNotIn('File "', text)

    def test_concurrent_http_reads_writes_fail_closed_after_revoke_no_leak(self):
        before_pilot = db_snapshot(self.tmp.name)['pilot.sqlite3']
        # Gate every pilot request at the request-auth boundary so all four
        # concurrent reads/writes are provably in flight when logout revokes.
        original_principal = self.service.pilot_principal
        arrived = threading.Event()
        release = threading.Event()
        count_lock = threading.Lock()
        arrived_count = [0]
        workers = 4

        def gated_principal(cookie_header):
            with count_lock:
                arrived_count[0] += 1
                if arrived_count[0] == workers:
                    arrived.set()
            release.wait(timeout=15)
            return original_principal(cookie_header)

        self.service.pilot_principal = gated_principal
        self.addCleanup(setattr, self.service, 'pilot_principal',
                        original_principal)
        results = [None] * workers
        errors = []
        measured_new = iso(datetime.now(UTC) - timedelta(minutes=5))

        def send_worker(index, method, path, body=None):
            try:
                if body is None:
                    results[index] = self._request(
                        method, path, cookie=self.cookie_a)
                else:
                    results[index] = self._request(
                        method, path, body=body, cookie=self.cookie_a)
            except BaseException as exc:
                errors.append(exc)

        specs = [
            ('GET', '/api/pilot/session', None),
            ('GET', '/api/pilot/readings', None),
            ('POST', '/api/pilot/readings', {
                'site_id': SITE_A_NEW, 'measured_at': measured_new,
                'tank_capacity_l': 500000, 'fuel_level_l': 199000,
                'burn_lph': 4200, 'reserve_l': 50000}),
            ('DELETE', f'/api/pilot/sites/{SITE_A}/readings',
             {'confirm': SITE_A}),
        ]
        threads = [
            threading.Thread(target=send_worker, args=(i, *spec))
            for i, spec in enumerate(specs)
        ]
        for thread in threads:
            thread.start()
        self.assertTrue(arrived.wait(timeout=15),
                        'concurrent requests did not reach auth boundary')
        with count_lock:
            self.assertEqual(arrived_count[0], workers)
        # Revoke via real same-origin logout while all four requests are
        # paused in flight at authentication. Logout itself does not call
        # pilot_principal and returns 200 signed_out.
        logout_status, logout_payload, logout_headers, logout_raw = \
            self._request('POST', '/api/pilot/logout', cookie=self.cookie_a)
        self.assertEqual(logout_status, 200, logout_raw[:200])
        self.assertEqual(logout_payload, {'status': 'signed_out'})
        self.assertIn('Max-Age=0', logout_headers.get('Set-Cookie', ''))
        after_logout = db_snapshot(self.tmp.name)
        release.set()
        for thread in threads:
            thread.join(timeout=15)
        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(errors, [])
        forbidden = (
            self.token_a, self.token_b, PASSWORD_A, PASSWORD_B,
            self.tenant_a, self.tenant_b, SITE_A, SITE_B, SITE_A_NEW,
        )
        for result in results:
            self.assertIsNotNone(result)
            self._assert_fixed_401(result, forbidden)
        # Failed closed requests made zero state/audit changes.
        self.assertEqual(db_snapshot(self.tmp.name), after_logout)
        self.assertEqual(
            db_snapshot(self.tmp.name)['pilot.sqlite3'], before_pilot)
        auth = self.service.auth
        events = [row['event'] for row in auth.audit_for_tenant(self.tenant_a)]
        self.assertEqual(events.count('session_revoked'), 1)
        self.assertTrue(auth.verify_audit_chain()['ok'])
        with self.assertRaises(AuthError):
            auth.resolve_session(self.token_a)
        # Tenant B is fully unaffected and cannot see A's data.
        status_b, payload_b, _, _ = self._request(
            'GET', '/api/pilot/session', cookie=self.cookie_b)
        self.assertEqual(status_b, 200, payload_b)
        self.assertEqual(payload_b['principal']['tenant_id'], self.tenant_b)
        status_b, payload_b, _, raw_b = self._request(
            'GET', '/api/pilot/readings', cookie=self.cookie_b)
        self.assertEqual(status_b, 200, payload_b)
        self.assertEqual(payload_b['count'], 1)
        self.assertEqual(payload_b['items'][0]['site_id'], SITE_B)
        self.assertNotIn(SITE_A, raw_b.decode('utf-8'))
        self.assertNotIn(self.tenant_a, raw_b.decode('utf-8'))
        # A's original reading still exists (delete was denied) and no
        # SITE_A_NEW was created; a fresh A login works but old token does not.
        a_readings = self.service.pilot_store.list_readings(
            self.tenant_a, limit=50)
        self.assertEqual([row['site_id'] for row in a_readings], [SITE_A])
        self.assertNotIn(SITE_A_NEW,
                         [row['site_id'] for row in a_readings])
        new_cookie, new_token = self._login(EMAIL_A, PASSWORD_A)
        self.assertNotEqual(new_token, self.token_a)
        with self.assertRaises(AuthError):
            auth.resolve_session(self.token_a)
        status_new, payload_new, _, _ = self._request(
            'GET', '/api/pilot/session', cookie=new_cookie)
        self.assertEqual(status_new, 200, payload_new)
        self.assertEqual(payload_new['principal']['tenant_id'], self.tenant_a)


if __name__ == '__main__':
    unittest.main()
