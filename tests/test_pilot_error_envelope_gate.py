"""A582: pilot API error-envelope / no-leak gate.

Audits existing pilot error handling read-only. Real in-process pilot-only
server with synthetic tenants A/B and disposable temp SQLite on SSD; no real
users, secrets, provider/LLM calls, network, deployment or package installs.
**NOT YET READY FOR PILOTS** retained.

Proves representative pilot 4xx/5xx responses use JSON error bodies with a
non-empty ``error`` string and matching 32-hex ``request_id``/``X-Request-ID``
(default opt-in-off envelope), correct status codes, allowed documented extra
fields only (for example ``errors``), and never expose stack traces, file
paths, SQL, secrets or other-tenant identifiers in body or structured logs.
Documented shape variances (opt-in structured envelope and the ``/api/ready``
503 Ready exception) are pinned honestly instead of claimed uniform.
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
from http.server import ThreadingHTTPServer
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

from corridor_lifeline import pilot_agent_facade as facade
from corridor_lifeline.mining_server import (
    PILOT_ERROR_ENVELOPE_HEADER,
    PILOT_ERROR_ENVELOPE_MODE,
    MiningService,
)

UTC = timezone.utc
EMAIL_A = 'synthetic.a582.alpha@example.invalid'
EMAIL_B = 'synthetic.a582.bravo@example.invalid'
PASSWORD_A = 'synthetic-a582-alpha-password-1'
PASSWORD_B = 'synthetic-a582-bravo-password-2'
SITE_A = 'synthetic-a582-alpha-site'
SITE_B = 'synthetic-a582-bravo-site'
SECRET_MARKER = 'SYNTHETIC-A582-SECRET-MARKER'
SECRET_PATH = '/synthetic/a582/private-pilot.sqlite3'
SQL_MARKER = 'SELECT * FROM users WHERE password_hash = synthetic'
SENSITIVE_ERROR = f'{SECRET_MARKER} {SECRET_PATH} {SQL_MARKER}'
HEX32 = re.compile(r'^[0-9a-f]{32}$')
STACK_MARKERS = ('Traceback', 'File "', 'OperationalError', 'sqlite3')
ALLOWED_EXTRA_KEYS = {'errors', 'row_errors', 'imported', 'duplicates', 'detail'}
STRUCTURED_KEYS = {'error_code', 'message', 'request_id', 'status'}


def iso(value):
    return value.astimezone(UTC).isoformat(timespec='microseconds')


class PilotErrorEnvelopeGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a582-')
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.service = MiningService(
            cls.tmp.name, 'x' * 32, pilot_only=True, auth_iterations=1000)
        cls.addClassCleanup(cls.service.close)
        cls.tenant_a = cls.service.auth.create_tenant('Synthetic A582 Alpha')
        cls.tenant_b = cls.service.auth.create_tenant('Synthetic A582 Bravo')
        cls.service.auth.create_user(cls.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        cls.service.auth.create_user(cls.tenant_b, EMAIL_B, PASSWORD_B, 'admin')
        measured = iso(datetime.now(UTC) - timedelta(minutes=10))
        stored_a = cls.service.pilot_store.insert_readings(
            cls.tenant_a,
            [{'site_id': SITE_A, 'measured_at': measured,
              'tank_capacity_l': 500000, 'fuel_level_l': 181000,
              'burn_lph': 4200, 'reserve_l': 50000}],
            actor=EMAIL_A, source='manual')
        stored_b = cls.service.pilot_store.insert_readings(
            cls.tenant_b,
            [{'site_id': SITE_B, 'measured_at': measured,
              'tank_capacity_l': 500000, 'fuel_level_l': 219000,
              'burn_lph': 4200, 'reserve_l': 50000}],
            actor=EMAIL_B, source='manual')
        cls.reading_a = stored_a[0]['reading']['id']
        cls.reading_b = stored_b[0]['reading']['id']
        cls.token_a, cls.principal_a = cls.service.pilot_login(
            EMAIL_A, PASSWORD_A)
        cls.token_b, cls.principal_b = cls.service.pilot_login(
            EMAIL_B, PASSWORD_B)
        cls.cookie_a = 'atlasiq_pilot_session=' + cls.token_a
        cls.cookie_b = 'atlasiq_pilot_session=' + cls.token_b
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
        cls.leak_markers = (
            SECRET_MARKER, SECRET_PATH, SQL_MARKER, PASSWORD_A, PASSWORD_B,
            cls.token_a, cls.token_b, cls.tenant_a, cls.tenant_b, EMAIL_A,
            EMAIL_B, cls.reading_b,
        )

    def _raw_request(self, method, path, *, body=None, raw=None, cookie='',
                     headers=None, csrf=True):
        request_headers = {
            'Origin': self.base,
        }
        if csrf:
            request_headers['X-AtlasIQ-Token'] = self.service.csrf
        if cookie:
            request_headers['Cookie'] = cookie
        request_headers.update(headers or {})
        data = None
        if raw is not None:
            data = raw
            request_headers.setdefault('Content-Type', 'application/json')
        elif body is not None:
            data = json.dumps(body).encode('utf-8')
            request_headers.setdefault('Content-Type', 'application/json')
        elif method in ('POST', 'DELETE'):
            data = b''
        request = Request(
            self.base + path, data=data, headers=request_headers,
            method=method)
        try:
            response = build_opener(ProxyHandler({})).open(
                request, timeout=10)
        except HTTPError as exc:
            response = exc
        raw_bytes = response.read()
        content_type = response.headers.get('Content-Type') or ''
        if 'json' in content_type and raw_bytes:
            payload = json.loads(raw_bytes.decode('utf-8'))
        else:
            payload = raw_bytes
        return response.status, payload, response.headers, raw_bytes

    def call(self, method, path, **kwargs):
        log = io.StringIO()
        with redirect_stderr(log):
            result = self._raw_request(method, path, **kwargs)
        return result, log.getvalue()

    def assert_json_error(self, result, log_text, *, status, forbidden_extra=(),
                          allow=None):
        actual_status, payload, headers, raw = result
        self.assertEqual(actual_status, status, payload)
        self.assertIsInstance(payload, dict)
        self.assertIn('error', payload)
        self.assertIn('request_id', payload)
        self.assertTrue(set(payload) <= ({'error', 'request_id'} | ALLOWED_EXTRA_KEYS))
        self.assertIsInstance(payload['error'], str)
        self.assertTrue(payload['error'])
        self.assertRegex(payload['request_id'], HEX32)
        self.assertEqual(payload['request_id'], headers.get('X-Request-ID'))
        self.assertTrue((headers.get('Content-Type') or '').startswith(
            'application/json'))
        self.assertEqual(headers.get('Cache-Control'), 'no-store')
        self.assertEqual(headers.get('X-Content-Type-Options'), 'nosniff')
        self.assertIsNone(headers.get('Set-Cookie'))
        self.assertEqual(headers.get('Allow'), allow)
        body_text = raw.decode('utf-8', errors='replace')
        combined = body_text + '\n' + '\n'.join(
            f'{key}: {value}' for key, value in headers.items())
        for marker in (*self.leak_markers, *forbidden_extra,
                       *STACK_MARKERS):
            self.assertNotIn(marker, combined, marker)
        for line in log_text.splitlines():
            if not line.strip():
                continue
            record = json.loads(line)
            self.assertEqual(set(record), {
                'request_id', 'route', 'status', 'error_class'})
            self.assertEqual(record['status'], status)
            self.assertEqual(record['request_id'], payload['request_id'])
            self.assertRegex(record['request_id'], HEX32)
            self.assertTrue(record['route'].startswith('/api/'))
            self.assertNotIn(SECRET_MARKER, line)
            self.assertNotIn(SECRET_PATH, line)
            self.assertNotIn(SQL_MARKER, line)
            for marker in self.leak_markers:
                self.assertNotIn(marker, line, marker)
        return payload

    def test_representative_pilot_error_matrix_shape_status_and_no_leak(self):
        measured = iso(datetime.now(UTC) - timedelta(minutes=5))
        cases = (
            ('unauth_get', 'GET', '/api/pilot/readings', {}, 401,
             ('Sign in with a pilot account to continue.',)),
            ('bad_host', 'GET', '/api/pilot/readings',
             {'cookie': self.cookie_a,
              'headers': {'Host': 'evil.invalid'}}, 403,
             ('Host not allowed',)),
            ('missing_csrf', 'POST', '/api/pilot/readings',
             {'cookie': self.cookie_a, 'csrf': False,
              'body': {'site_id': SITE_A, 'measured_at': measured,
                       'tank_capacity_l': 500000, 'fuel_level_l': 180000,
                       'burn_lph': 4200, 'reserve_l': 50000}}, 403,
             ('Same-origin authorization required.',)),
            ('malformed_json', 'POST', '/api/pilot/readings',
             {'cookie': self.cookie_a,
              'raw': b'{"site_id": "' + SECRET_MARKER.encode() +
                     b' ' + SECRET_PATH.encode() + b'"'}, 400, ()),
            ('invalid_query', 'GET',
             f'/api/pilot/readings?limit=0&probe={SECRET_MARKER}', {
                 'cookie': self.cookie_a}, 422, ()),
            ('validation_error', 'POST', '/api/pilot/readings',
             {'cookie': self.cookie_a,
              'body': {'site_id': SITE_A, 'measured_at': measured,
                       'tank_capacity_l': 500000, 'fuel_level_l': -1,
                       'burn_lph': 0, 'reserve_l': 50000}}, 422,
             ('Reading validation failed',)),
            ('foreign_reading', 'GET',
             f'/api/pilot/readings/{self.reading_b}', {
                 'cookie': self.cookie_a}, 404, ('Reading not found',)),
            ('foreign_site_runway', 'GET',
             f'/api/pilot/sites/{SITE_B}/runway', {
                 'cookie': self.cookie_a}, 404, ()),
            ('unknown_route', 'GET',
             f'/api/pilot/a582-{SECRET_MARKER}', {
                 'cookie': self.cookie_a}, 404, ('Not found',)),
            ('unsupported_method', 'PUT', '/api/pilot/readings', {}, 405,
             ('Method not allowed',)),
        )
        observed = []
        for label, method, path, kwargs, status, expected_errors in cases:
            with self.subTest(label=label):
                result, log = self.call(method, path, **kwargs)
                payload = self.assert_json_error(
                    result, log, status=status,
                    allow='GET, POST' if label == 'unsupported_method'
                    else None)
                for expected in expected_errors:
                    self.assertIn(expected, payload['error'])
                if 'errors' in payload:
                    self.assertIsInstance(payload['errors'], list)
                observed.append((label, status, set(payload)))
        self.assertEqual(len(observed), len(cases))
        # Validation error has the documented route-specific error list; all
        # default generic errors carry only {error, request_id}.
        self.assertIn(('validation_error', 422, {
            'error', 'request_id', 'errors'}), observed)
        for label, _status, keys in observed:
            if label == 'validation_error':
                continue
            self.assertEqual(keys, {'error', 'request_id'}, label)

        # 429 read-rate limit through real route gate (restore limiter state).
        saved_limit = self.service.pilot_read_limit
        saved_limits = dict(self.service.limits)
        self.service.pilot_read_limit = 0
        try:
            result, log = self.call(
                'GET', '/api/pilot/readings', cookie=self.cookie_a)
            payload = self.assert_json_error(result, log, status=429)
            self.assertIn('Too many pilot read requests', payload['error'])
        finally:
            self.service.pilot_read_limit = saved_limit
            self.service.limits = saved_limits

    def test_injected_internal_and_storage_failures_do_not_leak_exception(self):
        with patch.object(
                self.service.pilot_store, 'list_readings',
                side_effect=RuntimeError(SENSITIVE_ERROR)):
            result, log = self.call(
                'GET', '/api/pilot/readings', cookie=self.cookie_a)
            payload = self.assert_json_error(result, log, status=500)
            self.assertEqual(payload['error'], 'Internal server error')
            self.assertNotIn('RuntimeError', json.dumps(payload))

        with patch.object(
                self.service.agent_facade, 'tenant_summary',
                side_effect=facade.AgentFacadeStorageError(SENSITIVE_ERROR)):
            result, log = self.call(
                'GET', '/api/pilot/agents', cookie=self.cookie_a)
            payload = self.assert_json_error(result, log, status=503)
            self.assertEqual(payload['error'], 'Storage unavailable')
            self.assertNotIn('AgentFacadeStorageError',
                             json.dumps(payload))

    def test_documented_shape_variances_ready_503_opt_in_and_validation_fields(self):
        # 1) Opt-in structured envelope changes the shape by explicit request
        # header (existing documented server contract; not the default shape).
        result, log = self.call(
            'GET', '/api/pilot/readings?limit=0', cookie=self.cookie_a,
            headers={PILOT_ERROR_ENVELOPE_HEADER: PILOT_ERROR_ENVELOPE_MODE})
        status, payload, headers, raw = result
        self.assertEqual(status, 422)
        self.assertEqual(set(payload), STRUCTURED_KEYS)
        self.assertEqual(payload['status'], 422)
        self.assertEqual(payload['request_id'], headers.get('X-Request-ID'))
        self.assertRegex(payload['request_id'], HEX32)
        for marker in (*self.leak_markers, *STACK_MARKERS):
            self.assertNotIn(marker, raw.decode('utf-8'), marker)
            self.assertNotIn(marker, log, marker)

        # 2) The documented /api/ready 503 readiness probe exception has
        # service/status/mode/checks (+ request_id added on >=400), no error.
        self.service.closing.set()
        try:
            result, log = self.call('GET', '/api/ready')
        finally:
            self.service.closing.clear()
        status, payload, headers, raw = result
        self.assertEqual(status, 503)
        self.assertEqual(set(payload),
                         {'service', 'status', 'mode', 'checks', 'request_id'})
        self.assertEqual(payload['service'], 'AtlasIQ')
        self.assertEqual(payload['status'], 'not_ready')
        self.assertEqual(payload['mode'], 'pilot')
        self.assertEqual(payload['request_id'], headers.get('X-Request-ID'))
        self.assertNotIn('error', payload)
        self.assertEqual(headers.get('Cache-Control'), 'no-store')
        for marker in (*self.leak_markers, *STACK_MARKERS):
            self.assertNotIn(marker, raw.decode('utf-8'), marker)
            self.assertNotIn(marker, log, marker)

        # 3) Validation-error shape keeps the base envelope plus documented
        # `errors` list; still no stack/path/SQL/secret/foreign identifiers.
        measured = iso(datetime.now(UTC) - timedelta(minutes=5))
        result, log = self.call(
            'POST', '/api/pilot/readings', cookie=self.cookie_a,
            body={'site_id': SITE_A, 'measured_at': measured,
                  'tank_capacity_l': 500000, 'fuel_level_l': -1,
                  'burn_lph': 0, 'reserve_l': 50000})
        status, payload, headers, raw = result
        self.assertEqual(status, 422)
        self.assertEqual(set(payload), {'error', 'request_id', 'errors'})
        self.assertIsInstance(payload['errors'], list)
        self.assertTrue(payload['errors'])
        for marker in (*self.leak_markers, *STACK_MARKERS):
            self.assertNotIn(marker, raw.decode('utf-8'), marker)
            self.assertNotIn(marker, log, marker)


if __name__ == '__main__':
    unittest.main()
