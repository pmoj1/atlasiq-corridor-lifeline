"""A312 focused synthetic tests: live pilot API wiring for A305/A307/A308.

Loopback HTTP + disposable temp SQLite only; no real credentials, customer
data, network/provider calls or frontend changes. Proves:
- A305 deterministic-clock per-tenant/per-route limiter is wired into live
  authenticated pilot routes with Retry-After/X-RateLimit headers on new
  denials, tenant isolation, route isolation, safe structured logs, and the
  legacy fixed-window 429 body/header contract is preserved;
- A307 tenant-scoped usage ledger/counters share pilot.sqlite3 (no extra DB),
  record successful authenticated pilot mutations/login/exports, keep GET
  reads byte-for-byte side-effect free, enforce configurable operational
  api_calls/export quotas with tenant isolation, and expose no pricing or
  secret fields;
- A308 store/ledger readiness checks run through the composable runner with
  the pinned /api/ready contract preserved, plus service-level disk/config
  diagnostics that never leak paths or secret values.
"""
from contextlib import redirect_stderr
from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import re
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from http.server import ThreadingHTTPServer

from corridor_lifeline import pilot_rate_limit, pilot_readiness_checks
from corridor_lifeline.mining_server import MiningService

TOKEN = 'a312-token-synthetic-do-not-leak-0001'
PASSWORD_A = 'synthetic-A312-password-alpha-9f3a'
PASSWORD_B = 'synthetic-A312-password-beta-8e2b'
EMAIL_A = 'synthetic-a312-alpha@example.invalid'
EMAIL_B = 'synthetic-a312-beta@example.invalid'
HEX32 = re.compile(r'^[0-9a-f]{32}$')
FIXED_TIME = datetime(2026, 12, 21, 5, 0, tzinfo=timezone.utc)


class FakeClock:
    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now


class PilotIntegrationA312Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = MiningService(self.tmp.name, TOKEN, auth_iterations=1000)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.tenant_a = self.service.auth.create_tenant('Synthetic A312 Tenant A')
        self.tenant_b = self.service.auth.create_tenant('Synthetic A312 Tenant B')
        self.service.auth.create_user(self.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        self.service.auth.create_user(self.tenant_b, EMAIL_B, PASSWORD_B, 'member')
        self.cookie_a = None
        self.cookie_b = None

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.service.close()
        self.tmp.cleanup()

    def request(self, method, path, *, body=None, cookie=None, headers=None,
                raw=None, content_type=None):
        request_headers = {
            'Host': self.base.split('//', 1)[1],
            'Origin': self.base,
            'X-AtlasIQ-Token': self.service.csrf,
        }
        if cookie:
            request_headers['Cookie'] = cookie
        data = raw
        if raw is not None:
            request_headers['Content-Type'] = content_type or 'application/json'
        elif body is not None:
            data = json.dumps(body).encode('utf-8')
            request_headers['Content-Type'] = 'application/json'
        elif method in ('POST', 'DELETE'):
            data = b''
        request_headers.update(headers or {})
        request = Request(self.base + path, data=data,
                          headers=request_headers, method=method)
        try:
            response = urlopen(request, timeout=10)
        except HTTPError as exc:
            response = exc
        raw_response = response.read()
        content_type = response.headers.get('Content-Type') or ''
        if 'json' in content_type and raw_response:
            payload = json.loads(raw_response.decode('utf-8'))
        else:
            payload = raw_response
        return response.status, payload, response.headers, raw_response

    def login_raw(self, email, password, *, headers=None):
        return self.request('POST', '/api/pilot/login',
                            body={'email': email, 'password': password},
                            cookie='', headers=headers)

    def login(self, email, password, *, headers=None):
        status, payload, response_headers, _raw = self.login_raw(
            email, password, headers=headers)
        self.assertEqual(status, 200, payload)
        cookie = response_headers['Set-Cookie'].split(';', 1)[0]
        return payload['principal'], cookie

    def ensure_cookies(self):
        if not self.cookie_a:
            self.principal_a, self.cookie_a = self.login(EMAIL_A, PASSWORD_A)
        if not self.cookie_b:
            self.principal_b, self.cookie_b = self.login(EMAIL_B, PASSWORD_B)

    @staticmethod
    def reading_body(site_id='site-a312-a', measured_at='2024-01-01T06:00:00+00:00'):
        return {
            'site_id': site_id,
            'measured_at': measured_at,
            'tank_capacity_l': 500000,
            'fuel_level_l': 185000,
            'burn_lph': 4200,
            'reserve_l': 50000,
        }

    def unlimited_usage(self):
        self.service.pilot_usage_limits = {
            'api_calls': None, 'documents': None, 'exports': None}

    def usage(self, tenant_id, at=FIXED_TIME):
        return self.service.usage_metering.get_usage(tenant_id, at=at)

    def assert_no_secret_text(self, value, *, extras=(), allow_db_name=False):
        text = value if isinstance(value, str) else json.dumps(
            value, sort_keys=True, default=str)
        secrets = (TOKEN, PASSWORD_A, PASSWORD_B, self.service.csrf,
                   self.tmp.name, *extras)
        for secret in secrets:
            if secret:
                self.assertNotIn(secret, text)
        for marker in ('Traceback', 'File "', 'sqlite3', 'OperationalError'):
            if allow_db_name and marker == 'sqlite3':
                continue
            self.assertNotIn(marker, text)

    def assert_log_safe(self, output, *, expected_route, expected_status):
        lines = [line for line in output.splitlines() if line.strip()]
        self.assertEqual(len(lines), 1, output)
        record = json.loads(lines[0])
        self.assertEqual(set(record),
                         {'request_id', 'route', 'status', 'error_class'})
        self.assertRegex(record['request_id'], HEX32)
        self.assertEqual(record['route'], expected_route)
        self.assertEqual(record['status'], expected_status)
        self.assertEqual(record['error_class'], 'RateLimited')
        self.assert_no_secret_text(lines[0])
        return record


class RateLimitWiringTests(PilotIntegrationA312Case):
    def test_live_limiter_headers_tenant_route_isolation_and_safe_logs(self):
        self.ensure_cookies()
        self.unlimited_usage()
        clock = FakeClock(1000.0)
        self.service.pilot_rate_limiter = pilot_rate_limit.PilotRateLimiter(
            tenant_policy=pilot_rate_limit.SlidingWindowPolicy(
                limit=2, window_seconds=60),
            route_policies={
                'api/pilot/readings': pilot_rate_limit.SlidingWindowPolicy(
                    limit=1, window_seconds=60),
            },
            clock=clock)

        # Allowed responses keep the legacy body shape and add no rate headers.
        for _ in range(2):
            status, payload, headers, _raw = self.request(
                'GET', '/api/pilot/session', cookie=self.cookie_a)
            self.assertEqual(status, 200, payload)
            self.assertIsNone(headers.get('Retry-After'))
            self.assertFalse(any(name.lower().startswith('x-ratelimit')
                                 for name in headers.keys()))

        # Third tenant-A read is denied by the A305 limiter with deterministic
        # retry header, generic no-leak body and safe structured log.
        output = io.StringIO()
        with redirect_stderr(output):
            status, payload, headers, raw = self.request(
                'GET', '/api/pilot/session', cookie=self.cookie_a)
        self.assertEqual(status, 429, payload)
        self.assertEqual(set(payload), {'error', 'request_id'})
        self.assertEqual(payload['error'],
                         'Too many pilot requests; wait and retry')
        self.assertRegex(payload['request_id'], HEX32)
        self.assertEqual(payload['request_id'], headers['X-Request-ID'])
        self.assertEqual(headers.get('X-RateLimit-Limit'), '2')
        self.assertEqual(headers.get('X-RateLimit-Remaining'), '0')
        self.assertEqual(headers.get('Retry-After'), '60')
        self.assertIsNone(headers.get('Set-Cookie'))
        record = self.assert_log_safe(
            output.getvalue(), expected_route='/api/pilot/session',
            expected_status=429)
        self.assertEqual(record['request_id'], payload['request_id'])
        for secret in (self.cookie_a, self.cookie_b, EMAIL_A, EMAIL_B,
                       self.tenant_a, self.tenant_b):
            self.assertNotIn(secret, raw.decode('utf-8'))
            self.assertNotIn(secret, json.dumps(dict(headers)))
        self.assert_no_secret_text(raw.decode('utf-8'))

        # Tenant B has an independent tenant bucket while A is exhausted.
        status, payload, _headers, _raw = self.request(
            'GET', '/api/pilot/session', cookie=self.cookie_b)
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload['principal']['tenant_id'], self.tenant_b)

        # Sliding window expires deterministically after exactly 60 seconds.
        clock.now += 60.0
        status, payload, _headers, _raw = self.request(
            'GET', '/api/pilot/session', cookie=self.cookie_a)
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload['principal']['tenant_id'], self.tenant_a)

        # Route bucket is independent per tenant and denial does not consume
        # the tenant bucket (tenant A can still read; B can still write).
        clock.now = 2000.0
        self.service.pilot_rate_limiter = pilot_rate_limit.PilotRateLimiter(
            tenant_policy=pilot_rate_limit.SlidingWindowPolicy(
                limit=10, window_seconds=60),
            route_policies={
                'api/pilot/readings': pilot_rate_limit.SlidingWindowPolicy(
                    limit=1, window_seconds=60),
            },
            clock=clock)
        status, created, _headers, _raw = self.request(
            'POST', '/api/pilot/readings', cookie=self.cookie_a,
            body=self.reading_body('site-a312-route', '2024-01-01T06:00:00+00:00'))
        self.assertEqual(status, 201, created)
        status, denied, headers, raw = self.request(
            'POST', '/api/pilot/readings', cookie=self.cookie_a,
            body=self.reading_body('site-a312-route', '2024-01-01T07:00:00+00:00'))
        self.assertEqual(status, 429, denied)
        self.assertEqual(denied['error'],
                         'Too many pilot requests; wait and retry')
        self.assertEqual(headers.get('X-RateLimit-Limit'), '1')
        self.assertEqual(headers.get('X-RateLimit-Remaining'), '0')
        self.assertEqual(headers.get('Retry-After'), '60')
        self.assert_no_secret_text(raw.decode('utf-8'),
                                   extras=('site-a312-route',))
        status, payload, _headers, _raw = self.request(
            'GET', '/api/pilot/session', cookie=self.cookie_a)
        self.assertEqual(status, 200, payload)
        status, created_b, _headers, _raw = self.request(
            'POST', '/api/pilot/readings', cookie=self.cookie_b,
            body=self.reading_body('site-b312-route', '2024-01-01T06:00:00+00:00'))
        self.assertEqual(status, 201, created_b)
        self.assertEqual(created_b['reading']['tenant_id'], self.tenant_b)

    def test_legacy_fixed_window_429_contract_preserved(self):
        self.ensure_cookies()
        self.unlimited_usage()
        self.service.pilot_read_limit = 1
        self.service.limits.clear()
        status, payload, _headers, _raw = self.request(
            'GET', '/api/pilot/session', cookie=self.cookie_a)
        self.assertEqual(status, 200, payload)
        status, payload, headers, _raw = self.request(
            'GET', '/api/pilot/session', cookie=self.cookie_a)
        self.assertEqual(status, 429, payload)
        self.assertEqual(set(payload), {'error', 'request_id'})
        self.assertEqual(payload['error'],
                         'Too many pilot read requests; wait one minute')
        self.assertIsNone(headers.get('Retry-After'))
        self.assertFalse(any(name.lower().startswith('x-ratelimit')
                             for name in headers.keys()))


class UsageAndQuotaWiringTests(PilotIntegrationA312Case):
    def test_usage_records_successful_calls_exports_isolated_reads_side_effect_free(self):
        self.service.usage_metering._now = lambda: FIXED_TIME.timestamp()
        self.ensure_cookies()
        self.unlimited_usage()
        # Fixture logins each record one api_calls event on their own tenant.
        usage_a = self.usage(self.tenant_a)
        usage_b = self.usage(self.tenant_b)
        self.assertEqual(usage_a['counters'],
                         {'api_calls': 1, 'documents': 0, 'exports': 0})
        self.assertEqual(usage_b['counters'],
                         {'api_calls': 1, 'documents': 0, 'exports': 0})

        # Usage tables live in existing pilot.sqlite3 (no extra database file).
        data_dir = Path(self.tmp.name)
        self.assertFalse((data_dir / 'usage.sqlite3').exists())
        with sqlite3.connect(data_dir / 'pilot.sqlite3') as db:
            tables = {row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertTrue({'pilot_usage_events', 'pilot_usage_counters',
                         'pilot_readings', 'pilot_audit'} <= tables)

        # GET reads remain byte-for-byte side-effect free on both databases.
        for store in (self.service.pilot_store, self.service.tenant_audit,
                      self.service.usage_metering):
            store._db.commit()
        self.service.auth._db.commit()
        pilot_path = data_dir / 'pilot.sqlite3'
        auth_path = data_dir / 'auth.sqlite3'
        pilot_before = pilot_path.read_bytes()
        auth_before = auth_path.read_bytes()
        for path in ('/api/pilot/session', '/api/pilot/readings',
                     '/api/pilot/sites'):
            status, payload, _headers, _raw = self.request(
                'GET', path, cookie=self.cookie_a)
            self.assertEqual(status, 200, payload)
        self.assertEqual(pilot_path.read_bytes(), pilot_before)
        self.assertEqual(auth_path.read_bytes(), auth_before)
        self.assertEqual(self.usage(self.tenant_a)['counters']['api_calls'], 1)

        # Successful manual write records one api_calls event; rejected write
        # returns 422 and does not increment usage.
        status, created, _headers, _raw = self.request(
            'POST', '/api/pilot/readings', cookie=self.cookie_a,
            body=self.reading_body('site-a312-usage', '2024-01-01T06:00:00+00:00'))
        self.assertEqual(status, 201, created)
        self.assertEqual(self.usage(self.tenant_a)['counters']['api_calls'], 2)
        with redirect_stderr(io.StringIO()):
            status, rejected, _headers, _raw = self.request(
                'POST', '/api/pilot/readings', cookie=self.cookie_a,
                body=self.reading_body('site-a312-bad', '2024-01-01T07:00:00+00:00')
                | {'fuel_level_l': -1})
        self.assertEqual(status, 422, rejected)
        self.assertEqual(self.usage(self.tenant_a)['counters']['api_calls'], 2)

        # Reusing a client request id later is a conflicting distinct request;
        # it must still succeed (fallback event id) and count once.
        self.service.usage_metering._now = lambda: (
            FIXED_TIME + timedelta(seconds=1)).timestamp()
        second_time = FIXED_TIME + timedelta(seconds=1)
        headers = {'X-Request-ID': 'synthetic-a312-reused-id'}
        status, first_created, _h, _r = self.request(
            'POST', '/api/pilot/readings', cookie=self.cookie_a,
            body=self.reading_body('site-a312-usage', '2024-01-01T08:00:00+00:00'),
            headers=headers)
        # The earlier created reading was recorded at FIXED_TIME; this is the
        # first reuse at second_time, so it records a new event normally.
        self.assertEqual(status, 201, first_created)
        self.assertEqual(self.usage(self.tenant_a, at=second_time)
                         ['counters']['api_calls'], 3)
        # A second reuse at yet another instant hits conflict/fallback and
        # increments without failing the request.
        self.service.usage_metering._now = lambda: (
            FIXED_TIME + timedelta(seconds=2)).timestamp()
        third_time = FIXED_TIME + timedelta(seconds=2)
        status, second_created, _h, _r = self.request(
            'POST', '/api/pilot/readings', cookie=self.cookie_a,
            body=self.reading_body('site-a312-usage', '2024-01-01T09:00:00+00:00'),
            headers=headers)
        self.assertEqual(status, 201, second_created)
        self.assertEqual(self.usage(self.tenant_a, at=third_time)
                         ['counters']['api_calls'], 4)

        # Successful export records one export unit and one api_calls event.
        status, export_raw, headers, _raw = self.request(
            'GET', '/api/pilot/export.csv', cookie=self.cookie_a)
        self.assertEqual(status, 200, export_raw)
        self.assertIn('text/csv', headers.get('Content-Type', ''))
        self.assertIn(b'site-a312-usage', export_raw)
        counters_a = self.usage(self.tenant_a, at=third_time)['counters']
        self.assertEqual(counters_a['exports'], 1)
        self.assertEqual(counters_a['api_calls'], 5)
        # Tenant B remains isolated: only its own login call is recorded.
        self.assertEqual(self.usage(self.tenant_b, at=third_time)['counters'],
                         {'api_calls': 1, 'documents': 0, 'exports': 0})
        self.assertEqual(self.usage(self.tenant_b, at=third_time)['tenant_id'],
                         self.tenant_b)

        # Service-level tenant status/quota methods expose own-tenant counters
        # and no pricing/billing/cost fields.
        usage_service = self.service.pilot_usage_status(
            self.principal_a, at=third_time)
        self.assertEqual(usage_service['counters'], counters_a)
        quota = self.service.pilot_quota_status(
            self.principal_a, at=third_time)
        self.assertEqual(quota['tenant_id'], self.tenant_a)
        self.assertEqual(quota['quotas']['exports']['used'], 1)
        quota_text = json.dumps(quota, sort_keys=True).lower()
        for forbidden in ('price', 'cost', 'currency', 'billing', 'invoice',
                          'payment', 'revenue', 'usd', 'charge'):
            self.assertNotIn(forbidden, quota_text)
        self.assert_no_secret_text(quota)
        self.assert_no_secret_text(usage_service)

        # Usage ledger rows are tenant-scoped and never store raw credentials.
        rows = self.service.usage_metering._db.execute(
            'SELECT DISTINCT tenant_id FROM pilot_usage_events'
            ' ORDER BY tenant_id').fetchall()
        self.assertEqual([row[0] for row in rows],
                         sorted([self.tenant_a, self.tenant_b]))
        self.service.usage_metering._db.commit()
        raw_db = pilot_path.read_bytes()
        for secret in (TOKEN, PASSWORD_A, PASSWORD_B, self.service.csrf,
                       self.cookie_a.split('=', 1)[1],
                       self.cookie_b.split('=', 1)[1]):
            self.assertNotIn(secret.encode('utf-8'), raw_db)

    def test_quota_exceeded_blocks_tenant_requests_and_exports_safely(self):
        fixed_epoch = FIXED_TIME.timestamp()
        self.service.usage_metering._now = lambda: fixed_epoch
        self.service.pilot_usage_limits = {
            'api_calls': 2, 'documents': None, 'exports': 1}
        self.service.pilot_usage_warning_percent = 50
        self.principal_a, self.cookie_a = self.login(EMAIL_A, PASSWORD_A)
        self.assertEqual(self.usage(self.tenant_a)['counters']['api_calls'], 1)
        warning = self.service.pilot_quota_status(
            self.principal_a, at=FIXED_TIME)
        self.assertEqual(warning['status'], 'warning')
        self.assertEqual(warning['quotas']['api_calls']['state'], 'warning')
        self.assertEqual(warning['quotas']['api_calls']['remaining'], 1)

        # Second successful call (manual reading) is allowed and records usage.
        status, payload, _h, _r = self.request(
            'GET', '/api/pilot/session', cookie=self.cookie_a)
        self.assertEqual(status, 200, payload)
        status, created, _h, _r = self.request(
            'POST', '/api/pilot/readings', cookie=self.cookie_a,
            body=self.reading_body('site-a312-quota', '2024-01-01T06:00:00+00:00'))
        self.assertEqual(status, 201, created)
        self.assertEqual(self.usage(self.tenant_a)['counters']['api_calls'], 2)

        # api_calls quota now exceeded -> authenticated GET/POST denied 429
        # with generic no-leak body/log before storage mutation.
        output = io.StringIO()
        with redirect_stderr(output):
            status, denied, headers, raw = self.request(
                'GET', '/api/pilot/session', cookie=self.cookie_a)
        self.assertEqual(status, 429, denied)
        self.assertEqual(set(denied), {'error', 'request_id'})
        self.assertEqual(denied['error'],
                         'Pilot usage quota reached; request not processed')
        self.assertRegex(denied['request_id'], HEX32)
        self.assertEqual(denied['request_id'], headers['X-Request-ID'])
        self.assertIsNone(headers.get('Set-Cookie'))
        self.assertIsNone(headers.get('Retry-After'))
        record = self.assert_log_safe(
            output.getvalue(), expected_route='/api/pilot/session',
            expected_status=429)
        self.assertEqual(record['request_id'], denied['request_id'])
        self.assert_no_secret_text(raw.decode('utf-8'))
        for secret in (self.cookie_a, EMAIL_A, self.tenant_a):
            self.assertNotIn(secret, raw.decode('utf-8'))

        with redirect_stderr(io.StringIO()):
            status, denied_write, _headers, raw_write = self.request(
                'POST', '/api/pilot/readings', cookie=self.cookie_a,
                body=self.reading_body('site-a312-quota', '2024-01-01T07:00:00+00:00'))
        self.assertEqual(status, 429, denied_write)
        self.assertEqual(denied_write['error'],
                         'Pilot usage quota reached; request not processed')
        self.assert_no_secret_text(raw_write.decode('utf-8'),
                                   extras=('site-a312-quota',))
        self.assertEqual(self.usage(self.tenant_a)['counters']['api_calls'], 2)
        self.assertEqual(len(self.service.pilot_store.export_readings(
            self.tenant_a, 'site-a312-quota')), 1)

        # Tenant B is unaffected by A's exhausted quota.
        self.principal_b, self.cookie_b = self.login(EMAIL_B, PASSWORD_B)
        status, session_b, _h, _r = self.request(
            'GET', '/api/pilot/session', cookie=self.cookie_b)
        self.assertEqual(status, 200, session_b)
        self.assertEqual(session_b['principal']['tenant_id'], self.tenant_b)
        status, created_b, _h, _r = self.request(
            'POST', '/api/pilot/readings', cookie=self.cookie_b,
            body=self.reading_body('site-b312-quota', '2024-01-01T06:00:00+00:00'))
        self.assertEqual(status, 201, created_b)
        self.assertEqual(created_b['reading']['tenant_id'], self.tenant_b)
        self.assertEqual(self.usage(self.tenant_b)['counters']['api_calls'], 2)

        # Export quota: first A export allowed/audited; second blocked before
        # reading/audit with no CSV and unchanged audit count.
        self.service.pilot_usage_limits = {
            'api_calls': None, 'documents': None, 'exports': 1}
        status, first_csv, headers, _raw = self.request(
            'GET', '/api/pilot/export.csv', cookie=self.cookie_a)
        self.assertEqual(status, 200, first_csv)
        self.assertIn('text/csv', headers.get('Content-Type', ''))
        self.assertEqual(self.usage(self.tenant_a)['counters']['exports'], 1)
        audit_after_first = self.service.pilot_store.list_audit(
            self.tenant_a, limit=500)
        status, denied_export, headers, raw = self.request(
            'GET', '/api/pilot/export.csv', cookie=self.cookie_a)
        self.assertEqual(status, 429, denied_export)
        self.assertEqual(denied_export['error'],
                         'Pilot export quota reached; no export written')
        self.assertEqual(set(denied_export), {'error', 'request_id'})
        self.assertNotIn('text/csv', headers.get('Content-Type', ''))
        self.assert_no_secret_text(raw.decode('utf-8'),
                                   extras=('site-a312-quota',))
        self.assertEqual(self.service.pilot_store.list_audit(
            self.tenant_a, limit=500), audit_after_first)
        self.assertEqual(self.usage(self.tenant_a)['counters']['exports'], 1)
        # B's independent export counter is still available.
        status, b_csv, _headers, _raw = self.request(
            'GET', '/api/pilot/export.csv', cookie=self.cookie_b)
        self.assertEqual(status, 200, b_csv)
        self.assertIn(b'site-b312-quota', b_csv)
        self.assertEqual(self.usage(self.tenant_b)['counters']['exports'], 1)


class ReadinessWiringTests(PilotIntegrationA312Case):
    def test_readiness_runs_a308_checks_keeps_legacy_contract_and_no_leaks(self):
        # HTTP /api/ready keeps the pinned legacy 4-key 200 body.
        status, payload, headers, raw = self.request(
            'GET', '/api/ready', cookie='')
        self.assertEqual(status, 200, payload)
        self.assertEqual(set(payload), {'service', 'status', 'mode', 'checks'})
        self.assertEqual(payload['service'], 'AtlasIQ')
        self.assertEqual(payload['status'], 'ready')
        self.assertEqual(payload['mode'], 'synthetic')
        self.assertEqual(payload['checks'], {
            'auth_store': 'ok', 'pilot_store': 'ok', 'ledger': 'ok'})
        self.assertIsNone(headers.get('Set-Cookie'))
        self.assert_no_secret_text(raw.decode('utf-8'))

        # Prove the live method routes through A308 store_check and runner.
        with patch('corridor_lifeline.pilot_readiness_checks.store_check',
                   wraps=pilot_readiness_checks.store_check) as store_spy, \
             patch('corridor_lifeline.pilot_readiness_checks.run_readiness_checks',
                   wraps=pilot_readiness_checks.run_readiness_checks) as run_spy:
            result, code = self.service.readiness_status()
        self.assertEqual(code, 200)
        self.assertEqual(result['checks'], {
            'auth_store': 'ok', 'pilot_store': 'ok', 'ledger': 'ok'})
        self.assertEqual(run_spy.call_count, 1)
        self.assertGreaterEqual(store_spy.call_count, 2)

        # Service-level diagnostics compose store/ledger plus optional config
        # and disk checks; forced low disk yields degraded verdict, with only
        # byte counts/names and no path/secret values in the report.
        self.service.pilot_min_free_bytes = 10 ** 18
        report = self.service.pilot_readiness_diagnostics()
        self.assertEqual(report['service'], 'AtlasIQ')
        self.assertEqual(report['mode'], 'synthetic')
        self.assertEqual(report['verdict'], 'degraded')
        names = [item['name'] for item in report['checks']]
        self.assertEqual(names, ['auth_store', 'pilot_store', 'ledger',
                                 'config', 'disk_space'])
        by_name = {item['name']: item for item in report['checks']}
        self.assertEqual(by_name['auth_store']['status'], 'ok')
        self.assertEqual(by_name['pilot_store']['status'], 'ok')
        self.assertEqual(by_name['ledger']['status'], 'ok')
        self.assertEqual(by_name['disk_space']['status'], 'failed')
        self.assertIn('free_bytes=', by_name['disk_space']['detail'])
        self.assertIn('minimum_free_bytes=', by_name['disk_space']['detail'])
        self.assert_no_secret_text(
            report, extras=(self.service.access_token, EMAIL_A, EMAIL_B))

        # Corrupt DB on a separate synthetic service: legacy status 503 and
        # diagnostics not_ready, read-only/no path/secret leak, no mutation.
        with tempfile.TemporaryDirectory() as other_tmp:
            other = MiningService(other_tmp, TOKEN, pilot_only=True,
                                  auth_iterations=1000)
            try:
                payload, code = other.readiness_status()
                self.assertEqual(code, 200, payload)
                self.assertEqual(payload['mode'], 'pilot')
                self.assertEqual(payload['checks'], {
                    'auth_store': 'ok', 'pilot_store': 'ok',
                    'ledger': 'not_checked'})
                pilot_path = Path(other_tmp) / 'pilot.sqlite3'
                corrupt = b'not sqlite synthetic-a312-corrupt-payload'
                pilot_path.write_bytes(corrupt)
                before = {p.name: p.read_bytes()
                          for p in Path(other_tmp).iterdir() if p.is_file()}
                payload, code = other.readiness_status()
                self.assertEqual(code, 503, payload)
                self.assertEqual(set(payload),
                                 {'service', 'status', 'mode', 'checks'})
                self.assertEqual(payload['status'], 'not_ready')
                self.assertEqual(payload['mode'], 'pilot')
                self.assertEqual(payload['checks'], {
                    'auth_store': 'ok', 'pilot_store': 'failed',
                    'ledger': 'not_checked'})
                self.assert_no_secret_text(payload,
                                           extras=(TOKEN, other_tmp))
                self.assertNotIn('pilot.sqlite3', json.dumps(payload))
                diag = other.pilot_readiness_diagnostics()
                self.assertEqual(diag['verdict'], 'not_ready')
                # A308 store_check failure detail may name the database file
                # (not a full path, secret or value) as part of its contract.
                self.assert_no_secret_text(
                    diag, extras=(TOKEN, other_tmp), allow_db_name=True)
                after = {p.name: p.read_bytes()
                         for p in Path(other_tmp).iterdir() if p.is_file()}
                self.assertEqual(after, before)
                self.assertEqual(pilot_path.read_bytes(), corrupt)
            finally:
                other.close()


if __name__ == '__main__':
    unittest.main()
