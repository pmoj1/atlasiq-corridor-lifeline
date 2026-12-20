"""A152 proof: pilot READ rate-limit 429 response honesty and bucket policy.

A147 already proved the shared per-tenant read bucket, public CSRF peer bucket,
generic 429 body shape, tenant B independence, and +61 s recovery. This file
covers the unasserted honesty/policy gaps only:
- 429 headers/body completeness: exact JSON body/keys, Server/Content-Length/
  security headers, no Set-Cookie/Location/HSTS on plain HTTP, and documented
  absence of Retry-After / X-RateLimit-* headers (body says wait one minute,
  matching the fixed 60 s window);
- no path/stack/internal/secret leakage in 429 body or headers (read + CSRF);
- exact fixed-window boundary: still limited at +59.999 s, resets at +60.0 s,
  and resets again after a second exhausted window (+120.0 s);
- bucket policy isolation: tenant A read limit does not lock out tenant B,
  same-tenant writes, public CSRF bootstrap, or public health probes; public
  CSRF peer limit does not lock out authenticated tenant reads; the peer bucket
  key is per-client-address (separate peer key independent; real multi-IP
  loopback binding is unavailable on this OS).

Synthetic local loopback/temp SQLite only; no real data, secrets, deployment,
provider calls or package installs.
"""
from contextlib import redirect_stderr
from datetime import datetime, timedelta, timezone
import io
import json
import re
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline.mining_server import (
    MiningService, PERMISSIONS_POLICY, PILOT_READ_LIMIT, PILOT_READ_PEER_LIMIT)

TOKEN = 'h' * 32
PASSWORD_A = 'correct-horse-A1'
PASSWORD_B = 'correct-horse-B1'
EMAIL_A = 'synthetic-a152-a@example.invalid'
EMAIL_B = 'synthetic-a152-b@example.invalid'
REQUEST_ID = re.compile(r'^[0-9a-f]{32}$')


class PilotReadRateLimitHonestyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = MiningService(self.tmp.name, TOKEN, auth_iterations=1000)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.tenant_a = self.service.auth.create_tenant('Synthetic Honesty A')
        self.tenant_b = self.service.auth.create_tenant('Synthetic Honesty B')
        self.service.auth.create_user(self.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        self.service.auth.create_user(self.tenant_b, EMAIL_B, PASSWORD_B, 'admin')
        self.cookie_a = self.login(EMAIL_A, PASSWORD_A)
        self.cookie_b = self.login(EMAIL_B, PASSWORD_B)
        self.service.limits.clear()
        measured = (
            datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        status, created, _headers, _raw = self.request(
            '/api/pilot/readings',
            body={'site_id': 'site-a', 'measured_at': measured,
                  'tank_capacity_l': 500000, 'fuel_level_l': 185000,
                  'burn_lph': 4200, 'reserve_l': 50000},
            cookie=self.cookie_a)
        self.assertEqual(status, 201, created)
        self.reading_id = created['reading']['id']
        self.service.limits.clear()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.service.close()
        self.tmp.cleanup()

    def request(self, path, *, body=None, cookie=None):
        headers = {'Origin': self.base, 'X-AtlasIQ-Token': self.service.csrf}
        if cookie is None:
            cookie = self.cookie_a
        if cookie:
            headers['Cookie'] = cookie
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers['Content-Type'] = 'application/json'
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

    def assert_honest_429(self, response, *, expected_route, expected_log_output):
        status, payload, headers, raw = response
        self.assertEqual(status, 429, payload)
        # Exact JSON body and correlation shape.
        self.assertEqual(set(payload), {'error', 'request_id'})
        self.assertEqual(payload['error'],
                         'Too many pilot read requests; wait one minute')
        self.assertRegex(payload['request_id'], REQUEST_ID)
        self.assertEqual(payload['request_id'], headers.get('X-Request-ID'))
        self.assertEqual(headers.get('Content-Type'), 'application/json')
        self.assertEqual(headers.get('Content-Length'), str(len(raw)))
        self.assertEqual(headers.get('Server'), 'AtlasIQ')
        self.assertLess(len(raw), 512)
        # Security headers: no cookie, no redirect, no plain-HTTP HSTS.
        self.assertIsNone(headers.get('Set-Cookie'))
        self.assertIsNone(headers.get('Location'))
        self.assertIsNone(headers.get('Strict-Transport-Security'))
        self.assertEqual(headers.get('Cache-Control'), 'no-store')
        self.assertEqual(headers.get('X-Content-Type-Options'), 'nosniff')
        self.assertEqual(headers.get('Referrer-Policy'), 'no-referrer')
        self.assertEqual(headers.get('X-Frame-Options'), 'DENY')
        self.assertEqual(headers.get('Permissions-Policy'), PERMISSIONS_POLICY)
        csp = headers.get('Content-Security-Policy') or ''
        self.assertIn("default-src 'self'", csp)
        self.assertIn("frame-ancestors 'none'", csp)
        # Documented header absence: fixed 60s window message, no Retry-After or
        # X-RateLimit-* headers are emitted by this stdlib server.
        self.assertIsNone(headers.get('Retry-After'))
        header_names = {name.lower() for name in headers.keys()}
        self.assertFalse(any(name.startswith('x-ratelimit') for name in header_names))
        self.assertFalse(any('retry' in name for name in header_names))
        # No path/stack/internal/temp/secret/tenant/site/reading/cookie leak in body/headers.
        header_blob = '\n'.join(f'{key}: {value}' for key, value in headers.items())
        text = raw.decode('utf-8')
        leaks = (
            '/api/pilot', '/api/', '127.0.0.1', self.tmp.name, 'pilot.sqlite3',
            'auth.sqlite3', 'sqlite', 'Traceback', 'File "', 'Exception',
            'site-a', self.reading_id, self.tenant_a, self.tenant_b,
            EMAIL_A, EMAIL_B, PASSWORD_A, PASSWORD_B, self.cookie_a,
            self.cookie_b, self.service.csrf, 'csrf_token', 'principal',
        )
        for leak in leaks:
            if leak:
                self.assertNotIn(leak, text)
                self.assertNotIn(leak, header_blob)
        self.assertNotIn('csrf_token', payload)
        # Structured log: exactly four safe fields and matching request_id.
        lines = [line for line in expected_log_output.getvalue().splitlines()
                 if line.strip()]
        self.assertEqual(len(lines), 1)
        record = json.loads(lines[0])
        self.assertEqual(set(record),
                         {'request_id', 'route', 'status', 'error_class'})
        self.assertEqual(record['request_id'], payload['request_id'])
        self.assertEqual(record['route'], expected_route)
        self.assertEqual(record['status'], 429)
        self.assertEqual(record['error_class'], 'RateLimited')
        log_text = lines[0]
        for leak in (EMAIL_A, PASSWORD_A, self.cookie_a, self.service.csrf,
                     self.tmp.name, 'Traceback', 'File "', 'sqlite', 'site-a'):
            if leak:
                self.assertNotIn(leak, log_text)

    def test_read_and_csrf_429_response_headers_body_honest_no_leak(self):
        self.service.pilot_read_limit = 1
        self.service.limits.clear()
        status, payload, headers, _raw = self.request(
            '/api/pilot/sites/site-a/runway', cookie=self.cookie_a)
        self.assertEqual(status, 200, payload)
        output = io.StringIO()
        with redirect_stderr(output):
            limited = self.request('/api/pilot/sites/site-a/runway',
                                   cookie=self.cookie_a)
        self.assert_honest_429(
            limited, expected_route='/api/pilot/sites/{site_id}/runway',
            expected_log_output=output)

        # Public unauthenticated CSRF bootstrap 429 has the same header/body
        # honesty and never leaks the CSRF token in body/headers/log.
        self.service.pilot_read_peer_limit = 1
        self.service.limits.clear()
        status, csrf_payload, _headers, _raw = self.request(
            '/api/pilot/csrf', cookie='')
        self.assertEqual(status, 200)
        self.assertEqual(csrf_payload, {'csrf_token': self.service.csrf})
        output = io.StringIO()
        with redirect_stderr(output):
            limited_csrf = self.request('/api/pilot/csrf', cookie='')
        self.assert_honest_429(
            limited_csrf, expected_route='/api/pilot/csrf',
            expected_log_output=output)
        self.assertNotIn(self.service.csrf,
                         limited_csrf[3].decode('utf-8'))
        self.assertNotIn(self.service.csrf,
                         json.dumps(limited_csrf[1]))
        self.assertNotIn(self.service.csrf,
                         '\n'.join(f'{k}: {v}' for k, v in limited_csrf[2].items()))

    def test_fixed_window_boundary_resets_at_60_seconds_and_again_after(self):
        self.service.pilot_read_limit = 1
        self.service.limits.clear()
        # Use a deterministic binary-exact base, not the runtime monotonic
        # value. MiningService.limited() prunes with `now - since < 60`; an
        # arbitrary t0 plus 60.0 can round to 59.99999999999999 in IEEE-754
        # subtraction and behave as if still inside the first window. With
        # 1024.0 both t0 + 60.0 and t0 + 120.0 are exact and subtract to 60.0,
        # while 59.999/119.999 remain strictly inside their windows.
        t0 = 1024.0

        def at(offset):
            with patch('corridor_lifeline.mining_server.time.monotonic',
                       return_value=t0 + offset):
                return self.request('/api/pilot/session', cookie=self.cookie_a)[0]

        self.assertEqual(at(0.0), 200)          # first in window
        self.assertEqual(at(59.999), 429)       # still inside window
        self.assertEqual(at(60.0), 200)         # exactly 60s: old bucket pruned/reset
        self.assertEqual(at(60.0), 429)         # second read in new window
        self.assertEqual(at(119.999), 429)      # still inside second window
        self.assertEqual(at(120.0), 200)        # new window reset again

        # Same exact boundary policy for the public CSRF socket-peer bucket.
        self.service.pilot_read_limit = PILOT_READ_LIMIT
        self.service.pilot_read_peer_limit = 1
        self.service.limits.clear()

        def csrf_at(offset):
            with patch('corridor_lifeline.mining_server.time.monotonic',
                       return_value=t0 + offset):
                return self.request('/api/pilot/csrf', cookie='')[0]

        self.assertEqual(csrf_at(0.0), 200)
        self.assertEqual(csrf_at(59.999), 429)
        self.assertEqual(csrf_at(60.0), 200)
        self.assertEqual(csrf_at(60.0), 429)
        self.assertEqual(csrf_at(120.0), 200)

    def test_bucket_policy_isolation_no_cross_lockout(self):
        self.assertEqual(PILOT_READ_LIMIT, 600)
        self.assertEqual(PILOT_READ_PEER_LIMIT, 240)
        self.service.pilot_read_limit = 1
        self.service.pilot_read_peer_limit = 100
        self.service.limits.clear()
        # Exhaust tenant A's shared read bucket.
        self.assertEqual(self.request('/api/pilot/session',
                                      cookie=self.cookie_a)[0], 200)
        self.assertEqual(self.request('/api/pilot/session',
                                      cookie=self.cookie_a)[0], 429)
        # Tenant B has its own bucket; same-tenant writes, public CSRF the
        # same peer, and public health probes are different buckets/policy.
        self.assertEqual(self.request('/api/pilot/session',
                                      cookie=self.cookie_b)[0], 200)
        status, created, _headers, _raw = self.request(
            '/api/pilot/readings',
            body={'site_id': 'site-b-write', 'measured_at': (
                datetime.now(timezone.utc) - timedelta(hours=2)).isoformat(),
                'tank_capacity_l': 500000, 'fuel_level_l': 90000,
                'burn_lph': 4200, 'reserve_l': 50000},
            cookie=self.cookie_a)
        self.assertEqual(status, 201, created)
        self.assertEqual(self.request('/api/pilot/csrf', cookie='')[0], 200)
        self.assertEqual(self.request('/api/health', cookie='')[0], 200)
        self.assertEqual(self.request('/api/ready', cookie='')[0], 200)

        # Exhaust only the public CSRF peer bucket.
        self.service.pilot_read_peer_limit = 1
        self.service.limits.clear()
        self.assertEqual(self.request('/api/pilot/csrf', cookie='')[0], 200)
        self.assertEqual(self.request('/api/pilot/csrf', cookie='')[0], 429)
        # Authenticated tenant reads and probes are not locked out by that bucket.
        self.assertEqual(self.request('/api/pilot/session',
                                      cookie=self.cookie_a)[0], 200)
        self.assertEqual(self.request('/api/pilot/session',
                                      cookie=self.cookie_b)[0], 200)
        self.assertEqual(self.request('/api/health', cookie='')[0], 200)
        # Policy check at the existing bucket helper: a distinct peer key is
        # independent (loopback single-address environment cannot bind another
        # source IP here; the HTTP bucket key is client_address[0] per policy).
        self.assertFalse(self.service.limited(
            ('pilot-csrf-peer', '203.0.113.200'), self.service.pilot_read_peer_limit))
        self.assertTrue(self.service.limited(
            ('pilot-csrf-peer', '203.0.113.200'), self.service.pilot_read_peer_limit))
        self.assertTrue(self.service.limited(
            ('pilot-csrf-peer', '127.0.0.1'), self.service.pilot_read_peer_limit))


if __name__ == '__main__':
    unittest.main()
