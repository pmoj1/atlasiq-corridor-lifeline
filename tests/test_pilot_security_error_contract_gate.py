"""A474 pilot security-header and structured-error contract gate tests.

Audit snapshot (2026-12-23): A474 claim was originally pushed by the prior
session at ``514380b`` (row 472 preserved); this takeover session only adds
this NEW gate test file. Existing coverage audited/not duplicated:
- ``tests/test_pilot_error_envelope.py`` (A302 pure catalog/request-id helper),
  ``tests/test_pilot_api_integration_a309.py`` (opt-in structured envelopes on
  selected pilot routes), ``tests/test_security_headers_logging.py`` (A8
  headers/log privacy), ``tests/test_pilot_http_error_contract.py`` (A61
  generic legacy errors), ``tests/test_pilot_ops_readiness_negative.py`` (A59
  corrupt-store ``/api/ready`` 503), and ``tests/test_pilot_contract_p0_gaps.py``
  + ``docs/agent-team/pilot-contract-p0-gaps.md`` (A467 documented ``Ready``
  503 exception: request_id + Ready properties, no ``error`` key/envelope).

This gate consolidates the contract proof over representative pilot routes:
- required security headers on public probes and pilot GET/POST/DELETE
  success/error surfaces, exact values for Cache-Control no-store,
  X-Content-Type-Options nosniff, Referrer-Policy no-referrer,
  Permissions-Policy, X-Frame-Options DENY and CSP default-src 'self'
  (frame-ancestors 'none' / base-uri 'none' / form-action 'self'), plus
  X-Request-ID parity, Server header privacy, HSTS only for HTTPS origins;
- opt-in ``X-AtlasIQ-Error-Envelope: structured`` four-field envelope
  (error_code/message/request_id/status) on representative 401/403/404/422/429
  pilot error responses, legacy default two-field shape when not opted in,
  safe client request-id preservation / unsafe replacement, and no secret or
  marker leakage in bodies, headers or captured structured logs;
- the documented ``/api/ready`` 503 exception from A467: healthy 200 Ready body
  and closing 503 body carry service/status/mode/checks (+ request_id on 503),
  never the structured four-field envelope even when the opt-in header is sent.

Synthetic loopback/temp SQLite only; no production module, route, OpenAPI,
frontend/UI/styles/templates or sibling edits. **NOT YET READY FOR PILOTS**
retained.
"""
from contextlib import redirect_stderr
import io
import json
import re
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline import pilot_error_envelope
from corridor_lifeline.mining_server import (
    PILOT_ERROR_ENVELOPE_HEADER,
    PILOT_ERROR_ENVELOPE_MODE,
    MiningService,
    pilot_envelope_category_for_status,
    pilot_structured_error_requested,
)

TOKEN = 'q' * 32
ADMIN_EMAIL = 'synthetic.a474.admin@example.invalid'
MEMBER_EMAIL = 'synthetic.a474.member@example.invalid'
ADMIN_PASSWORD = 'synthetic-a474-admin-password-1'
MEMBER_PASSWORD = 'synthetic-a474-member-password-2'
SITE_MARKER = 'synthetic-a474-site-marker'
BURN_MARKER = 'SYNTHETIC-A474-BURN-MARKER-DO-NOT-ECHO'
SECRET_QUERY = 'SYNTHETIC-A474-QUERY-MARKER'
SECRET_HEADER = 'SYNTHETIC-A474-HEADER-MARKER'
READING_ID_MARKER = 'rd_synthetic_a474_missing_marker'
SAFE_CLIENT_ID = 'synthetic-a474-client.request:01'
SAFE_CLIENT_ID_503 = 'synthetic-a474-ready-503'
HEX32 = re.compile(r'^[0-9a-f]{32}$')
SAFE_REQUEST_ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$')
ENVELOPE_KEYS = {'error_code', 'message', 'request_id', 'status'}
EXPECTED_PERMISSIONS = (
    'accelerometer=(), autoplay=(), camera=(), geolocation=(), '
    'gyroscope=(), magnetometer=(), microphone=(), payment=(), usb=()')
HSTS_VALUE = 'max-age=31536000; includeSubDomains'
LEAK_MARKERS = (
    'Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError',
    'secret-password', 'super-secret', '/private/var', 'SELECT * FROM',
)
ALL_SECRETS = (
    TOKEN, ADMIN_PASSWORD, MEMBER_PASSWORD, SITE_MARKER, BURN_MARKER,
    SECRET_QUERY, SECRET_HEADER, READING_ID_MARKER,
)


def first_reading_body(site_id, **overrides):
    body = {
        'site_id': site_id,
        'measured_at': (
            datetime.now(timezone.utc) - timedelta(hours=1)
        ).replace(microsecond=0).isoformat(),
        'tank_capacity_l': 500000,
        'fuel_level_l': 185000,
        'burn_lph': 4200,
        'reserve_l': 50000,
    }
    body.update(overrides)
    return body


class PilotSecurityErrorContractGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.service = MiningService(self.tmp.name, TOKEN,
                                     auth_iterations=1000)
        self.addCleanup(self.service.close)
        self.server = ThreadingHTTPServer(
            ('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True)
        self.thread.start()

        def stop():
            self.server.shutdown()
            self.server.server_close()
            self.thread.join(timeout=5)

        self.addCleanup(stop)
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.log_chunks = []
        self.tenant = self.service.auth.create_tenant(
            'Synthetic A474 Operator')
        self.service.auth.create_user(
            self.tenant, ADMIN_EMAIL, ADMIN_PASSWORD, 'admin')
        self.service.auth.create_user(
            self.tenant, MEMBER_EMAIL, MEMBER_PASSWORD, 'member')
        self.admin_cookie = self.login(ADMIN_EMAIL, ADMIN_PASSWORD)
        self.member_cookie = self.login(MEMBER_EMAIL, MEMBER_PASSWORD)

    def _request(self, method, path, *, body=None, cookie='', headers=None):
        request_headers = {
            'Origin': self.base,
            'X-AtlasIQ-Token': self.service.csrf,
        }
        if cookie:
            request_headers['Cookie'] = cookie
        request_headers.update(headers or {})
        data = None
        if body is not None:
            data = json.dumps(body).encode('utf-8')
            request_headers['Content-Type'] = 'application/json'
        elif method in ('POST', 'DELETE'):
            data = b''
        req = Request(self.base + path, data=data, headers=request_headers,
                      method=method)
        try:
            resp = urlopen(req, timeout=10)
        except HTTPError as exc:
            resp = exc
        raw = resp.read()
        content_type = resp.headers.get('Content-Type') or ''
        if raw and 'json' in content_type:
            payload = json.loads(raw.decode('utf-8'))
        else:
            payload = raw
        return resp.status, payload, resp.headers, raw

    def call(self, method, path, *, body=None, cookie='', headers=None):
        log = io.StringIO()
        with redirect_stderr(log):
            response = self._request(method, path, body=body, cookie=cookie,
                                     headers=headers)
        self.log_chunks.append(log.getvalue())
        return response

    def login(self, email, password):
        status, payload, headers, _raw = self.call(
            'POST', '/api/pilot/login',
            body={'email': email, 'password': password}, cookie='')
        self.assertEqual(status, 200, payload)
        return headers['Set-Cookie'].split(';', 1)[0]

    def assert_security_headers(self, headers, *, hsts=False,
                                request_id=None):
        self.assertEqual(headers.get('Cache-Control'), 'no-store')
        self.assertEqual(headers.get('X-Content-Type-Options'), 'nosniff')
        self.assertEqual(headers.get('Referrer-Policy'), 'no-referrer')
        self.assertEqual(headers.get('X-Frame-Options'), 'DENY')
        permissions = headers.get('Permissions-Policy') or ''
        self.assertEqual(permissions, EXPECTED_PERMISSIONS)
        csp = headers.get('Content-Security-Policy') or ''
        self.assertIn("default-src 'self'", csp)
        self.assertIn("script-src 'self'", csp)
        self.assertIn("style-src 'self'", csp)
        self.assertIn("frame-ancestors 'none'", csp)
        self.assertIn("base-uri 'none'", csp)
        self.assertIn("form-action 'self'", csp)
        self.assertNotIn('unsafe-inline', csp)
        self.assertNotIn('unsafe-eval', csp)
        self.assertIn('X-Request-ID', headers)
        value = headers.get('X-Request-ID') or ''
        if request_id is not None:
            self.assertEqual(value, request_id)
        else:
            self.assertRegex(value, HEX32)
        server = headers.get('Server') or ''
        self.assertEqual(server, 'AtlasIQ')
        self.assertNotIn('Python', server)
        self.assertNotIn('BaseHTTP', server)
        if hsts:
            self.assertEqual(headers.get('Strict-Transport-Security'),
                             HSTS_VALUE)
        else:
            self.assertIsNone(headers.get('Strict-Transport-Security'))

    def assert_no_leak(self, value, *extra):
        text = value if isinstance(value, str) else json.dumps(
            value, sort_keys=True, ensure_ascii=False, default=str)
        for marker in LEAK_MARKERS + ALL_SECRETS + tuple(extra):
            self.assertNotIn(marker, text)
        self.assertNotIn('secret-password', text.lower())
        self.assertNotIn('Traceback', text)

    def assert_envelope(self, response, *, status, error_code, message,
                        client_request_id=None, hsts=False,
                        secrets=()):
        code, payload, headers, raw = response
        self.assertEqual(code, status, payload)
        self.assertEqual(set(payload), ENVELOPE_KEYS)
        self.assertEqual(payload['status'], status)
        self.assertIs(type(payload['status']), int)
        self.assertEqual(payload['error_code'], error_code)
        self.assertEqual(payload['message'], message)
        self.assertEqual(payload['request_id'], headers.get('X-Request-ID'))
        if client_request_id is not None:
            self.assertEqual(payload['request_id'], client_request_id)
        else:
            self.assertRegex(payload['request_id'], HEX32)
        self.assertNotIn('Set-Cookie', headers)
        self.assert_security_headers(headers, hsts=hsts,
                                     request_id=payload['request_id'])
        self.assertTrue((headers.get('Content-Type') or '').startswith(
            'application/json'))
        self.assert_no_leak(payload, *secrets)
        self.assert_no_leak(raw.decode('utf-8'), *secrets)
        self.assert_no_leak(headers['X-Request-ID'], *secrets)
        return payload, headers

    def assert_legacy_error(self, response, *, status, message,
                            client_request_id=None):
        code, payload, headers, _raw = response
        self.assertEqual(code, status, payload)
        self.assertEqual(set(payload), {'error', 'request_id'})
        self.assertEqual(payload['error'], message)
        self.assertEqual(payload['request_id'], headers.get('X-Request-ID'))
        if client_request_id is not None:
            self.assertEqual(payload['request_id'], client_request_id)
        else:
            self.assertRegex(payload['request_id'], HEX32)
        self.assertNotIn('Set-Cookie', headers)
        self.assert_security_headers(headers,
                                     request_id=payload['request_id'])
        self.assert_no_leak(payload)
        return payload, headers

    def assert_logs_safe(self, *extra_secrets):
        joined = ''.join(self.log_chunks)
        self.assert_no_leak(joined, *extra_secrets)
        for line in joined.splitlines():
            if not line.strip():
                continue
            record = json.loads(line)
            self.assertEqual(
                set(record), {'request_id', 'route', 'status', 'error_class'})
            self.assertRegex(record['request_id'], SAFE_REQUEST_ID_RE)
            self.assertIsInstance(record['route'], str)
            self.assertTrue(record['route'].startswith('/'))
            self.assertIsInstance(record['status'], int)
            self.assertIsInstance(record['error_class'], str)

    def test_security_headers_on_representative_pilot_and_probe_routes(self):
        cases = [
            ('GET', '/api/health', {}, ''),
            ('GET', '/api/ready', {}, ''),
            ('GET', '/api/pilot/csrf', {}, ''),
            ('GET', '/api/pilot/session', {}, ''),
            ('POST', '/api/pilot/login',
             {'email': ADMIN_EMAIL, 'password': 'wrong-password-marker'}, ''),
            ('GET', '/api/pilot/session', {}, self.admin_cookie),
            ('GET', '/api/pilot/sites', {}, self.admin_cookie),
            ('POST', '/api/pilot/readings',
             first_reading_body(SITE_MARKER), self.admin_cookie),
            ('POST', '/api/pilot/readings',
             first_reading_body(SITE_MARKER, burn_lph=BURN_MARKER),
             self.admin_cookie),
            ('GET', '/api/pilot/invites', {}, self.admin_cookie),
            ('GET', '/api/pilot/invites', {}, self.member_cookie),
            ('GET', f'/api/pilot/readings/{READING_ID_MARKER}'
             f'?token={SECRET_QUERY}', {}, self.admin_cookie),
            ('DELETE', f'/api/pilot/sites/{SITE_MARKER}/readings',
             {'confirm': 'wrong-confirm'}, self.admin_cookie),
            ('DELETE', f'/api/pilot/sites/{SITE_MARKER}/readings',
             {'confirm': SITE_MARKER}, self.admin_cookie),
        ]
        statuses = (
            200, 200, 200, 401, 401, 200, 200, 201, 422, 200, 403, 404,
            422, 200,
        )
        for (method, path, body, cookie), expected_status in zip(
                cases, statuses):
            with self.subTest(method=method, path=path,
                              status=expected_status):
                response = self.call(method, path, body=body or None,
                                     cookie=cookie)
                code, payload, headers, raw = response
                self.assertEqual(code, expected_status, (code, payload))
                self.assertNotIn('Set-Cookie', headers)
                self.assert_security_headers(headers)
                self.assert_no_leak(headers.get('X-Request-ID') or '')
                if expected_status >= 400:
                    self.assertIsInstance(payload, dict)
                    self.assertTrue(payload.get('error'))
                    self.assert_no_leak(payload)
                if method == 'POST' and expected_status == 401:
                    self.assertNotIn('wrong-password-marker',
                                     raw.decode('utf-8', errors='replace'))
        self.assert_logs_safe('wrong-password-marker')

    def test_structured_error_envelopes_on_representative_pilot_routes(self):
        structured = {PILOT_ERROR_ENVELOPE_HEADER: PILOT_ERROR_ENVELOPE_MODE}
        with_id = {
            PILOT_ERROR_ENVELOPE_HEADER: PILOT_ERROR_ENVELOPE_MODE,
            'X-Request-ID': SAFE_CLIENT_ID,
        }
        with_upper_mode = {
            PILOT_ERROR_ENVELOPE_HEADER: ' Structured ',
            'X-Request-ID': SAFE_CLIENT_ID,
        }

        # 401 unauthenticated pilot GET.
        payload, headers = self.assert_envelope(
            self.call('GET', '/api/pilot/session', cookie='',
                      headers=structured),
            status=401, error_code='authentication_required',
            message='Authentication required.')
        self.assertEqual(payload['request_id'], headers['X-Request-ID'])

        # 401 invalid login, safe client request id preserved, no cookie/echo.
        payload, headers = self.assert_envelope(
            self.call('POST', '/api/pilot/login', cookie='',
                      body={'email': ADMIN_EMAIL,
                            'password': 'wrong-password-marker'},
                      headers=with_id),
            status=401, error_code='authentication_required',
            message='Authentication required.',
            client_request_id=SAFE_CLIENT_ID,
            secrets=('wrong-password-marker', ADMIN_EMAIL))
        self.assertEqual(payload['request_id'], SAFE_CLIENT_ID)

        # 403 forbidden on admin-only invite surface as member.
        self.assert_envelope(
            self.call('GET', '/api/pilot/invites', cookie=self.member_cookie,
                      headers=structured),
            status=403, error_code='forbidden', message='Not authorised.')

        # 404 not-found authenticated pilot read (query/marker not echoed).
        self.assert_envelope(
            self.call('GET', f'/api/pilot/readings/{READING_ID_MARKER}'
                      f'?token={SECRET_QUERY}', cookie=self.admin_cookie,
                      headers=structured),
            status=404, error_code='not_found',
            message='Resource not found.',
            secrets=(SECRET_QUERY,))

        # 422 validation error on pilot write; raw field values never echo.
        self.assert_envelope(
            self.call('POST', '/api/pilot/readings', cookie=self.admin_cookie,
                      body=first_reading_body(
                          SITE_MARKER,
                          fuel_level_l=-99,
                          burn_lph=BURN_MARKER),
                      headers=with_id),
            status=422, error_code='validation_error',
            message='Request validation failed.',
            client_request_id=SAFE_CLIENT_ID)

        # 422 validation error on pilot DELETE confirmation mismatch.
        self.assert_envelope(
            self.call('DELETE',
                      f'/api/pilot/sites/{SITE_MARKER}/readings',
                      cookie=self.admin_cookie, body={'confirm': 'wrong'},
                      headers=structured),
            status=422, error_code='validation_error',
            message='Request validation failed.')

        # 429 rate-limit envelope via password-reset cooldown; raw token and
        # account label never appear in error body, headers or logs.
        self.service.pilot_password_resets._now = lambda: 1_800_000_000.0
        status, requested, _headers, _raw = self.call(
            'POST', '/api/pilot/password-resets', cookie=self.admin_cookie,
            body={'account_label': 'Synthetic A474 Account'},
            headers=structured)
        self.assertEqual(status, 201, requested)
        raw_reset_token = requested['reset_token']
        self.assertRegex(raw_reset_token,
                         r'^atpr_[0-9a-f]{24}\.[A-Za-z0-9_-]{43}$')
        self.assertNotIn(raw_reset_token, ''.join(self.log_chunks))
        self.assert_envelope(
            self.call('POST', '/api/pilot/password-resets',
                      cookie=self.admin_cookie,
                      body={'account_label': 'Synthetic A474 Account'},
                      headers=structured),
            status=429, error_code='rate_limited',
            message='Too many requests; retry later.',
            secrets=(raw_reset_token, 'Synthetic A474 Account'))

        # Unsafe client request id is replaced by 32 lowercase hex everywhere.
        unsafe_id = 'bad request id with spaces'
        payload, headers = self.assert_envelope(
            self.call('GET', '/api/pilot/session', cookie='',
                      headers={PILOT_ERROR_ENVELOPE_HEADER:
                               PILOT_ERROR_ENVELOPE_MODE,
                               'X-Request-ID': unsafe_id}),
            status=401, error_code='authentication_required',
            message='Authentication required.')
        self.assertRegex(payload['request_id'], HEX32)
        self.assertEqual(payload['request_id'], headers['X-Request-ID'])
        self.assertNotIn(unsafe_id, json.dumps(payload))
        self.assertNotEqual(payload['request_id'], unsafe_id)

        # Safe client request id preserved with mixed-case opt-in header.
        self.assert_envelope(
            self.call('GET', '/api/pilot/session', cookie='',
                      headers=with_upper_mode),
            status=401, error_code='authentication_required',
            message='Authentication required.',
            client_request_id=SAFE_CLIENT_ID)

        # Without opt-in header the legacy two-field shape remains unchanged;
        # non-pilot routes never receive the structured pilot envelope.
        payload, _headers = self.assert_legacy_error(
            self.call('GET', '/api/pilot/session', cookie=''),
            status=401, message='Sign in with a pilot account to continue.')
        self.assertEqual(set(payload), {'error', 'request_id'})
        self.assert_legacy_error(
            self.call('GET', '/api/mining/history', cookie='',
                      headers=with_id),
            status=401, message='Enter the demo access token',
            client_request_id=SAFE_CLIENT_ID)
        self.assert_logs_safe(raw_reset_token, 'wrong-password-marker',
                              'Synthetic A474 Account')

    def test_ready_503_documented_exception_and_https_hsts_headers(self):
        # Use pilot mode so Ready contract is the documented pilot readiness
        # shape (auth_store/pilot_store/ledger not_checked).
        self.service.pilot_only = True
        ready_headers = {
            PILOT_ERROR_ENVELOPE_HEADER: PILOT_ERROR_ENVELOPE_MODE,
            'X-Request-ID': SAFE_CLIENT_ID,
        }
        status, payload, headers, raw = self.call(
            'GET', '/api/ready', cookie='', headers=ready_headers)
        self.assertEqual(status, 200, payload)
        self.assertEqual(
            set(payload), {'service', 'status', 'mode', 'checks'})
        self.assertEqual(payload['service'], 'AtlasIQ')
        self.assertEqual(payload['status'], 'ready')
        self.assertEqual(payload['mode'], 'pilot')
        self.assertEqual(payload['checks'], {
            'auth_store': 'ok', 'pilot_store': 'ok', 'ledger': 'not_checked'})
        self.assertNotIn('error', payload)
        self.assertNotIn('error_code', payload)
        self.assertNotIn('message', payload)
        self.assertNotIn('request_id', payload)
        self.assertNotIn('Set-Cookie', headers)
        self.assert_security_headers(headers, request_id=SAFE_CLIENT_ID)
        self.assert_no_leak(payload)

        # HTTPS public origin adds HSTS to public and pilot error responses.
        self.service.public_origin = 'https://app.atlasiqco.com'
        https_headers = {'Host': 'app.atlasiqco.com'}
        status, health, headers, raw = self.call(
            'GET', '/api/health', cookie='', headers=https_headers)
        self.assertEqual(status, 200, health)
        self.assertEqual(health['status'], 'ok')
        self.assert_security_headers(headers, hsts=True)
        https_structured = {
            'Host': 'app.atlasiqco.com',
            PILOT_ERROR_ENVELOPE_HEADER: PILOT_ERROR_ENVELOPE_MODE,
        }
        self.assert_envelope(
            self.call('GET', '/api/pilot/session', cookie='',
                      headers=https_structured),
            status=401, error_code='authentication_required',
            message='Authentication required.', hsts=True)

        # Closing store readiness -> 503 documented Ready exception (A467):
        # even with the structured opt-in header, the body remains the Ready
        # payload + request_id, never the four-field error envelope.
        self.log_chunks.clear()
        self.service.closing.set()
        status, payload, headers, raw = self.call(
            'GET', '/api/ready', cookie='',
            headers={PILOT_ERROR_ENVELOPE_HEADER: PILOT_ERROR_ENVELOPE_MODE,
                     'Host': 'app.atlasiqco.com',
                     'X-Request-ID': SAFE_CLIENT_ID_503})
        self.assertEqual(status, 503, payload)
        self.assertEqual(
            set(payload),
            {'service', 'status', 'mode', 'checks', 'request_id'})
        self.assertEqual(payload['service'], 'AtlasIQ')
        self.assertEqual(payload['status'], 'not_ready')
        self.assertEqual(payload['mode'], 'pilot')
        self.assertEqual(payload['checks'], {
            'auth_store': 'failed', 'pilot_store': 'failed',
            'ledger': 'not_checked'})
        self.assertEqual(payload['request_id'], SAFE_CLIENT_ID_503)
        self.assertEqual(payload['request_id'], headers.get('X-Request-ID'))
        for forbidden in ('error', 'error_code', 'message'):
            self.assertNotIn(forbidden, payload)
        self.assertNotIn('Set-Cookie', headers)
        self.assert_security_headers(headers, hsts=True,
                                     request_id=SAFE_CLIENT_ID_503)
        self.assert_no_leak(payload)
        self.assert_no_leak(raw.decode('utf-8'))
        # Structured log remains private fixed fields and route /api/ready.
        log_lines = [line for line in ''.join(self.log_chunks).splitlines()
                     if line.strip()]
        self.assertEqual(len(log_lines), 1, log_lines)
        record = json.loads(log_lines[0])
        self.assertEqual(record, {
            'request_id': SAFE_CLIENT_ID_503,
            'route': '/api/ready',
            'status': 503,
            'error_class': 'StorageUnavailable',
        })
        self.assert_no_leak(record)

    def test_structured_error_opt_in_trigger_scope_and_category_mapping(self):
        headers = {PILOT_ERROR_ENVELOPE_HEADER: PILOT_ERROR_ENVELOPE_MODE}
        self.assertTrue(pilot_structured_error_requested(
            headers, '/api/pilot/session'))
        self.assertTrue(pilot_structured_error_requested(
            {PILOT_ERROR_ENVELOPE_HEADER: ' Structured '},
            '/api/pilot/readings'))
        self.assertTrue(pilot_structured_error_requested(
            headers, '/api/pilot/'))
        for bad_headers in (None, {}, {PILOT_ERROR_ENVELOPE_HEADER: 'legacy'},
                            {PILOT_ERROR_ENVELOPE_HEADER: ''},
                            {PILOT_ERROR_ENVELOPE_HEADER: 1},
                            {PILOT_ERROR_ENVELOPE_HEADER: ['structured']},
                            {'X-Other': 'structured'}):
            self.assertFalse(pilot_structured_error_requested(
                bad_headers, '/api/pilot/session'), bad_headers)
        for path in ('/api/health', '/api/ready', '/api/mining/history',
                     '/api/pilot', '/api/pilotx', 'api/pilot/session', None,
                     42):
            self.assertFalse(pilot_structured_error_requested(
                headers, path), path)
        expected_categories = {
            400: 'validation', 401: 'authentication', 403: 'forbidden',
            404: 'not_found', 405: 'forbidden', 408: 'validation',
            409: 'conflict', 413: 'validation', 415: 'validation',
            422: 'validation', 429: 'rate_limit', 500: 'internal',
            501: 'forbidden', 503: 'storage_unavailable',
        }
        for status, category in expected_categories.items():
            with self.subTest(status=status):
                self.assertEqual(
                    pilot_envelope_category_for_status(status), category)
                envelope = pilot_error_envelope.build_error_envelope(
                    category=category, request_id=SAFE_CLIENT_ID)
                self.assertEqual(set(envelope), ENVELOPE_KEYS)
                self.assertEqual(envelope['request_id'], SAFE_CLIENT_ID)
                self.assertRegex(envelope['message'], r'[A-Za-z]')
                self.assertIs(type(envelope['status']), int)


if __name__ == '__main__':
    unittest.main()
