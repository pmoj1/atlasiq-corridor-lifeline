"""A147 proof: bounded pilot READ endpoint rate limits (per tenant + public CSRF peer).

Existing rate-limit coverage: login peer/account + lockout
(tests/test_auth_hardening.py:350-395; test_backend_contract.py:453-495;
test_a27_security_p2_hardening.py:485-530), per-tenant write/row/export/lookup
limits (tests/test_a27_security_p2_hardening.py:268-445), and A141's documented
gap that authenticated READ endpoints had no rate limiter. This file proves the
new shared per-tenant read bucket and public CSRF peer bucket:
- every authenticated pilot GET read route consumes the shared bucket and
  returns generic 429 + request_id/no Set-Cookie/no data/secret leak/RateLimited
  structured log;
- tenant B reads are independent of tenant A's bucket;
- the 60s window recovers (patched monotonic clock);
- public unauthenticated GET /api/pilot/csrf has a socket-peer bucket, generic
  429 without leaking the token, and recovers after the window;
- normal reads still pass under the bounded default limits.

Synthetic local loopback/temp SQLite only; no real data, secrets, deployment,
provider calls or package installs.
"""
from contextlib import redirect_stderr
from datetime import datetime, timedelta, timezone
import io
import json
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline.mining_server import (
    MiningService, PILOT_READ_LIMIT, PILOT_READ_PEER_LIMIT)

TOKEN = 'r' * 32
PASSWORD_A = 'correct-horse-A1'
PASSWORD_B = 'correct-horse-B1'
EMAIL_A = 'synthetic-a147-a@example.invalid'
EMAIL_B = 'synthetic-a147-b@example.invalid'


class PilotReadRateLimitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = MiningService(self.tmp.name, TOKEN, auth_iterations=1000)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.tenant_a = self.service.auth.create_tenant('Synthetic Read A')
        self.tenant_b = self.service.auth.create_tenant('Synthetic Read B')
        self.service.auth.create_user(self.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        self.service.auth.create_user(self.tenant_b, EMAIL_B, PASSWORD_B, 'admin')
        self.cookie_a = self.login(EMAIL_A, PASSWORD_A)
        self.cookie_b = self.login(EMAIL_B, PASSWORD_B)
        self.service.limits.clear()
        measured = (
            datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        status, created_a, _headers, _raw = self.request(
            '/api/pilot/readings',
            body={'site_id': 'site-a', 'measured_at': measured,
                  'tank_capacity_l': 500000, 'fuel_level_l': 185000,
                  'burn_lph': 4200, 'reserve_l': 50000},
            cookie=self.cookie_a)
        self.assertEqual(status, 201, created_a)
        self.reading_a = created_a['reading']['id']
        status, created_b, _headers, _raw = self.request(
            '/api/pilot/readings',
            body={'site_id': 'site-b', 'measured_at': measured,
                  'tank_capacity_l': 500000, 'fuel_level_l': 100000,
                  'burn_lph': 4200, 'reserve_l': 50000},
            cookie=self.cookie_b)
        self.assertEqual(status, 201, created_b)
        self.service.limits.clear()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.service.close()
        self.tmp.cleanup()

    def request(self, path, *, body=None, cookie=None, extra=None):
        headers = {'Origin': self.base, 'X-AtlasIQ-Token': self.service.csrf}
        if cookie is None:
            cookie = self.cookie_a
        if cookie:
            headers['Cookie'] = cookie
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers['Content-Type'] = 'application/json'
        headers.update(extra or {})
        req = Request(self.base + path, data=data, headers=headers,
                      method='POST' if data is not None else 'GET')
        try:
            resp = urlopen(req, timeout=5)
        except HTTPError as exc:
            resp = exc
        raw = resp.read()
        if 'json' in (resp.headers.get('Content-Type') or ''):
            return resp.status, json.loads(raw), resp.headers, raw
        return resp.status, raw, resp.headers, raw

    def login(self, email, password):
        status, payload, headers, _raw = self.request(
            '/api/pilot/login', body={'email': email, 'password': password},
            cookie='')
        self.assertEqual(status, 200, payload)
        return headers['Set-Cookie'].split(';', 1)[0]

    def assert_generic_read_429(self, response, expected_route):
        status, payload, headers, raw = response
        self.assertEqual(status, 429, payload)
        self.assertEqual(set(payload), {'error', 'request_id'})
        self.assertEqual(payload['error'],
                         'Too many pilot read requests; wait one minute')
        self.assertEqual(payload['request_id'], headers['X-Request-ID'])
        self.assertIsNone(headers.get('Set-Cookie'))
        self.assertIn('no-store', headers.get('Cache-Control', ''))
        self.assertEqual(headers.get('X-Content-Type-Options'), 'nosniff')
        self.assertEqual(headers.get('Referrer-Policy'), 'no-referrer')
        self.assertEqual(headers.get('X-Frame-Options'), 'DENY')
        self.assertTrue(headers.get('Content-Security-Policy'))
        text = raw.decode('utf-8')
        for forbidden in ('site-a', 'site-b', 'synthetic', 'principal',
                          'csrf_token', 'headline', 'options', 'runway',
                          '185000', '100000', PASSWORD_A, PASSWORD_B,
                          self.cookie_a, self.cookie_b, self.service.csrf,
                          'Traceback', 'File "', 'sqlite'):
            if forbidden:
                self.assertNotIn(forbidden, text)
        self.assertLess(len(raw), 512)
        return payload, headers['X-Request-ID']

    def test_default_limits_bounded_above_load_harness_and_normal_reads_pass(self):
        self.assertEqual(PILOT_READ_LIMIT, 600)
        self.assertEqual(PILOT_READ_PEER_LIMIT, 240)
        self.assertEqual(self.service.pilot_read_limit, PILOT_READ_LIMIT)
        self.assertEqual(self.service.pilot_read_peer_limit,
                         PILOT_READ_PEER_LIMIT)
        normal_paths = (
            '/api/pilot/session', '/api/pilot/sites',
            '/api/pilot/readings', f'/api/pilot/readings/{self.reading_a}',
            '/api/pilot/sites/site-a/runway', '/api/pilot/audit',
        )
        for path in normal_paths:
            with self.subTest(path=path):
                status, payload, headers, _raw = self.request(
                    path, cookie=self.cookie_a)
                self.assertEqual(status, 200, payload)
                self.assertIsNone(headers.get('Set-Cookie'))
        # Public CSRF bootstrap under default peer bucket still works.
        status, payload, _headers, _raw = self.request(
            '/api/pilot/csrf', cookie='')
        self.assertEqual(status, 200)
        self.assertEqual(payload, {'csrf_token': self.service.csrf})

    def test_every_read_route_shares_per_tenant_bucket_and_429_is_generic(self):
        self.service.pilot_read_limit = 1
        read_paths = [
            '/api/pilot/session',
            '/api/pilot/sites',
            '/api/pilot/readings',
            f'/api/pilot/readings/{self.reading_a}',
            '/api/pilot/sites/site-a/runway',
            '/api/pilot/audit',
            '/api/pilot/export.csv',
            '/api/pilot/sites/site-a/export.csv',
        ]
        for path in read_paths:
            with self.subTest(path=path):
                self.service.limits.clear()
                status, payload, headers, _raw = self.request(
                    path, cookie=self.cookie_a)
                self.assertEqual(status, 200, payload)
                self.assertIsNone(headers.get('Set-Cookie'))
                with redirect_stderr(io.StringIO()):
                    limited = self.request(path, cookie=self.cookie_a)
                payload_429, request_id = self.assert_generic_read_429(
                    limited, path)
                self.assertNotIn('csrf_token', payload_429)
                self.assertEqual(request_id, limited[2]['X-Request-ID'])
                self.service.limits.clear()

    def test_shared_bucket_429_log_shape_tenant_isolation_and_recovery(self):
        self.service.pilot_read_limit = 3
        self.service.limits.clear()
        output = io.StringIO()
        with redirect_stderr(output):
            # Three reads across different endpoints exhaust tenant A's bucket.
            for path in ('/api/pilot/session', '/api/pilot/sites',
                         '/api/pilot/sites/site-a/runway'):
                status, payload, headers, _raw = self.request(
                    path, cookie=self.cookie_a)
                self.assertEqual(status, 200, payload)
                self.assertIsNone(headers.get('Set-Cookie'))
            # 4th read on another endpoint is shared-bucket 429 with generic shape/log.
            limited = self.request('/api/pilot/readings', cookie=self.cookie_a)
            self.assert_generic_read_429(limited, '/api/pilot/readings')
            # 5th read (audit) also 429 without touching store.
            limited_audit = self.request('/api/pilot/audit', cookie=self.cookie_a)
            self.assert_generic_read_429(limited_audit, '/api/pilot/audit')
        raw_log = output.getvalue()
        lines = [line for line in raw_log.splitlines() if line.strip()]
        self.assertEqual(len(lines), 2)
        records = [json.loads(line) for line in lines]
        for record in records:
            self.assertEqual(set(record),
                             {'request_id', 'route', 'status', 'error_class'})
            self.assertEqual(record['status'], 429)
            self.assertEqual(record['error_class'], 'RateLimited')
        self.assertEqual({record['route'] for record in records},
                         {'/api/pilot/readings', '/api/pilot/audit'})
        for secret in (PASSWORD_A, PASSWORD_B, self.cookie_a, self.cookie_b,
                       self.service.csrf, 'site-a', 'synthetic', 'Traceback',
                       'File "', 'sqlite'):
            if secret:
                self.assertNotIn(secret, raw_log)

        # Tenant B has an independent bucket and can still read its own site.
        status, b_session, headers, _raw = self.request(
            '/api/pilot/session', cookie=self.cookie_b)
        self.assertEqual(status, 200, b_session)
        self.assertEqual(b_session['principal']['tenant_id'], self.tenant_b)
        status, b_runway, _headers, _raw = self.request(
            '/api/pilot/sites/site-b/runway', cookie=self.cookie_b)
        self.assertEqual(status, 200, b_runway)
        self.assertEqual(b_runway['site_id'], 'site-b')
        self.assertEqual(b_runway['tenant_id'], self.tenant_b)
        self.assertIsNone(headers.get('Set-Cookie'))

        # 60-second fixed window recovers tenant A reads (patched monotonic clock).
        with patch('corridor_lifeline.mining_server.time.monotonic',
                   return_value=time.monotonic() + 61):
            status, recovered, _headers, _raw = self.request(
                '/api/pilot/session', cookie=self.cookie_a)
            self.assertEqual(status, 200, recovered)
            self.assertEqual(recovered['principal']['tenant_id'], self.tenant_a)
            status, recovered_sites, _headers, _raw = self.request(
                '/api/pilot/sites', cookie=self.cookie_a)
            self.assertEqual(status, 200, recovered_sites)

    def test_public_csrf_peer_bucket_generic_no_token_leak_and_recovery(self):
        self.service.pilot_read_peer_limit = 2
        self.service.limits.clear()
        for _ in range(2):
            status, payload, headers, _raw = self.request(
                '/api/pilot/csrf', cookie='')
            self.assertEqual(status, 200, payload)
            self.assertEqual(payload, {'csrf_token': self.service.csrf})
            self.assertIsNone(headers.get('Set-Cookie'))
        with redirect_stderr(io.StringIO()) as output:
            limited = self.request('/api/pilot/csrf', cookie='')
        payload_429, request_id = self.assert_generic_read_429(
            limited, '/api/pilot/csrf')
        self.assertNotIn(self.service.csrf, json.dumps(payload_429))
        raw_log = output.getvalue()
        lines = [line for line in raw_log.splitlines() if line.strip()]
        self.assertEqual(len(lines), 1)
        record = json.loads(lines[0])
        self.assertEqual(record, {
            'request_id': request_id, 'route': '/api/pilot/csrf',
            'status': 429, 'error_class': 'RateLimited'})
        self.assertNotIn(self.service.csrf, raw_log)

        # Authenticated tenant reads use the per-tenant bucket, not the public
        # peer bucket, so they still work while peer bucket is exhausted.
        status, session_a, _headers, _raw = self.request(
            '/api/pilot/session', cookie=self.cookie_a)
        self.assertEqual(status, 200, session_a)
        self.assertEqual(session_a['principal']['tenant_id'], self.tenant_a)

        # Peer bucket recovers after the 60s fixed window.
        with patch('corridor_lifeline.mining_server.time.monotonic',
                   return_value=time.monotonic() + 61):
            status, recovered, _headers, _raw = self.request(
                '/api/pilot/csrf', cookie='')
            self.assertEqual(status, 200, recovered)
            self.assertEqual(recovered, {'csrf_token': self.service.csrf})


if __name__ == '__main__':
    unittest.main()
