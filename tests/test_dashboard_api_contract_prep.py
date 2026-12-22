"""A423 dashboard API client prep: dev-origin CORS config + pilot health/ready checks.

Synthetic/local loopback tests only. No frontend files are edited.
"""
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from contextlib import redirect_stderr
import io
import json
import os
from pathlib import Path
import signal
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from corridor_lifeline import mining_server
from corridor_lifeline.cloud_server import load_config
from corridor_lifeline.mining_server import MiningService
from corridor_lifeline.runtime_config import parse_dev_origins

TOKEN = 'x' * 32
PASSWORD = 'correct-horse-A423'
DEV_ORIGIN = 'http://localhost:5173'


class DevOriginConfigTests(unittest.TestCase):
    def test_parse_dev_origins_accepts_only_explicit_loopback_origins(self):
        self.assertEqual(parse_dev_origins(''), ())
        self.assertEqual(parse_dev_origins(None), ())
        self.assertEqual(parse_dev_origins(
            'http://localhost:5173,http://127.0.0.1:5173,https://[::1]:8443'),
            ('http://localhost:5173', 'http://127.0.0.1:5173',
             'https://[::1]:8443'))
        self.assertEqual(parse_dev_origins(('http://localhost:5173',)),
                         ('http://localhost:5173',))
        bad_values = (
            '*', 'http://*:5173', 'http://localhost', 'http://localhost/',
            'http://localhost:5173/path', 'http://localhost:5173?x=1',
            'http://localhost:5173#frag', 'https://user@localhost:5173',
            'https://user:pass@localhost:5173', 'http://localhost:0',
            'http://localhost:65536', 'http://127.0.0.2:5173',
            'http://example.com:5173', 'http://localhost:5173,',
            'http://localhost:5173,http://localhost:5173',
            'http://localhost:5173,http://localhost:5174,http://localhost:5175,'
            'http://localhost:5176,http://localhost:5177,http://localhost:5178,'
            'http://localhost:5179,http://localhost:5180,http://localhost:5181',
            'ftp://localhost:5173', 'http://localhost:5173\x00',
            ' http://localhost:5173', 123, ['http://localhost:5173', 1],
        )
        for value in bad_values:
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    parse_dev_origins(value)

    def test_service_and_cloud_reject_dev_origins_in_public_or_invalid_modes(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                MiningService(tmp, TOKEN,
                              public_origin='https://pilot.example.test',
                              cors_dev_origins=(DEV_ORIGIN,), auth_iterations=1000)
            with self.assertRaises(ValueError):
                MiningService(tmp, TOKEN, cors_dev_origins=('https://evil.test',),
                              auth_iterations=1000)
            self.assertEqual(list(Path(tmp).iterdir()), [])
        env = {
            'RENDER_EXTERNAL_URL': 'https://atlasiq-test.onrender.com',
            'ATLASIQ_ACCESS_TOKEN': TOKEN,
            'ATLASIQ_CORS_DEV_ORIGINS': DEV_ORIGIN,
        }
        with self.assertRaises(ValueError):
            load_config(env)

    def test_local_main_validates_and_forwards_dev_origins(self):
        state = {}

        class Component:
            def start(self):
                pass

        class FakeService:
            def __init__(self, data_dir, token, origin, **kwargs):
                state['args'] = (data_dir, token, origin)
                state['kwargs'] = kwargs
                self.chief = Component()
                self.live_agents = Component()
                self.chief_monitor = Component()
                self.closing = threading.Event()

            def close(self):
                pass

        def fake_run(service, host, port, monitor, stop):
            return 0

        env = {'ATLASIQ_DATA_DIR': '/synthetic/a423',
               'ATLASIQ_CORS_DEV_ORIGINS': DEV_ORIGIN}
        with patch.dict(os.environ, env, clear=True), \
             patch.object(sys, 'argv', ['mining_server']), \
             patch.object(mining_server, 'MiningService', FakeService), \
             patch.object(mining_server, 'run_local_service', side_effect=fake_run), \
             patch('corridor_lifeline.mining_credentials.load_credentials'), \
             patch.object(signal, 'signal'):
            self.assertEqual(mining_server.main(), 0)
        self.assertEqual(state['args'], ('/synthetic/a423', '', ''))
        self.assertEqual(state['kwargs'], {
            'pilot_only': False, 'cors_dev_origins': (DEV_ORIGIN,)})
        bad_env = {
            'ATLASIQ_DATA_DIR': '/synthetic/a423',
            'ATLASIQ_PUBLIC_ORIGIN': 'https://pilot.example.test',
            'ATLASIQ_CORS_DEV_ORIGINS': DEV_ORIGIN,
        }
        with patch.dict(os.environ, bad_env, clear=True), \
             patch.object(sys, 'argv', ['mining_server']), \
             patch.object(mining_server, 'MiningService', FakeService), \
             patch.object(mining_server, 'run_local_service', side_effect=fake_run), \
             patch('corridor_lifeline.mining_credentials.load_credentials'), \
             patch.object(signal, 'signal'), redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as outcome:
                mining_server.main()
            self.assertEqual(outcome.exception.code, 2)


class _HTTPBase(unittest.TestCase):
    def start(self, *, pilot_only=False, cors_dev_origins=()):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.service = MiningService(
            self.tmp.name, TOKEN, pilot_only=pilot_only,
            cors_dev_origins=cors_dev_origins, auth_iterations=1000)
        self.addCleanup(self.service.close)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()

        def stop():
            self.server.shutdown()
            self.server.server_close()
            thread.join(timeout=5)

        self.addCleanup(stop)
        self.port = self.server.server_port
        self.base = f'http://127.0.0.1:{self.port}'

    def request(self, method, path, *, body=None, raw=None, headers=None):
        merged = {'Origin': self.base, 'X-AtlasIQ-Token': self.service.csrf}
        payload = raw
        if body is not None:
            payload = json.dumps(body).encode('utf-8')
            merged['Content-Type'] = 'application/json'
        merged.update(headers or {})
        connection = HTTPConnection('127.0.0.1', self.port, timeout=10)
        try:
            connection.request(method, path, body=payload, headers=merged)
            response = connection.getresponse()
            data = response.read()
            status = response.status
            response_headers = dict(response.getheaders())
        finally:
            connection.close()
        ctype = response_headers.get('Content-Type', '')
        if data and 'json' in ctype:
            parsed = json.loads(data.decode('utf-8'))
        elif data:
            parsed = data.decode('utf-8', 'replace')
        else:
            parsed = None
        return status, parsed, response_headers

    def add_account(self):
        tenant = self.service.auth.create_tenant('Synthetic A423 Tenant')
        self.service.auth.create_user(
            tenant, 'operator-a423@example.invalid', PASSWORD, 'admin')
        return tenant

    def login(self):
        status, payload, headers = self.request(
            'POST', '/api/pilot/login',
            body={'email': 'operator-a423@example.invalid', 'password': PASSWORD},
            headers={'Origin': self.base, 'X-AtlasIQ-Token': self.service.csrf})
        self.assertEqual(status, 200, payload)
        self.assertIn('atlasiq_pilot_session=', headers['Set-Cookie'])
        return headers['Set-Cookie'].split(';', 1)[0]

    def assert_security_headers(self, headers):
        self.assertEqual(headers.get('X-Content-Type-Options'), 'nosniff')
        self.assertEqual(headers.get('Referrer-Policy'), 'no-referrer')
        self.assertEqual(headers.get('Cache-Control'), 'no-store')
        self.assertIn('camera=()', headers.get('Permissions-Policy', ''))
        self.assertIn("default-src 'self'",
                      headers.get('Content-Security-Policy', ''))
        self.assertEqual(headers.get('X-Frame-Options'), 'DENY')
        self.assertRegex(headers.get('X-Request-ID', ''), r'^[0-9a-f]{32}$')
        self.assertIsNone(headers.get('Strict-Transport-Security'))
        self.assertIsNone(headers.get('Cross-Origin-Opener-Policy'))
        self.assertIsNone(headers.get('Cross-Origin-Embedder-Policy'))
        self.assertIsNone(headers.get('Cross-Origin-Resource-Policy'))


class DevCorsHTTPTests(_HTTPBase):
    def test_cors_is_disabled_by_default_and_exact_for_allowlisted_dev_origin(self):
        self.start()
        status, payload, headers = self.request(
            'GET', '/api/health', headers={'Origin': DEV_ORIGIN})
        self.assertEqual(status, 200)
        self.assertEqual(payload['status'], 'ok')
        self.assertNotIn('Access-Control-Allow-Origin', headers)
        self.assertNotIn('Access-Control-Allow-Credentials', headers)
        self.assertIsNone(headers.get('Vary'))
        self.assert_security_headers(headers)

        self.service.cors_dev_origins = parse_dev_origins(DEV_ORIGIN)
        status, payload, headers = self.request(
            'GET', '/api/health', headers={'Origin': DEV_ORIGIN})
        self.assertEqual(status, 200)
        self.assertEqual(headers.get('Access-Control-Allow-Origin'), DEV_ORIGIN)
        self.assertEqual(headers.get('Access-Control-Allow-Credentials'), 'true')
        self.assertEqual(headers.get('Vary'), 'Origin')
        self.assert_security_headers(headers)
        status, payload, headers = self.request(
            'GET', '/api/health', headers={'Origin': 'https://evil.test'})
        self.assertEqual(status, 200)
        self.assertNotIn('Access-Control-Allow-Origin', headers)
        self.assertNotIn('Access-Control-Allow-Credentials', headers)
        self.assertEqual(headers.get('Vary'), 'Origin')

        status, payload, headers = self.request(
            'OPTIONS', '/api/pilot/readings',
            headers={'Origin': DEV_ORIGIN,
                     'Access-Control-Request-Method': 'POST',
                     'Access-Control-Request-Headers': 'content-type, x-atlasiq-token'})
        self.assertEqual(status, 204)
        self.assertIsNone(payload)
        self.assertEqual(headers.get('Access-Control-Allow-Origin'), DEV_ORIGIN)
        self.assertEqual(headers.get('Access-Control-Allow-Credentials'), 'true')
        self.assertEqual(headers.get('Access-Control-Allow-Methods'), 'GET, POST, DELETE')
        self.assertIn('X-AtlasIQ-Token', headers.get('Access-Control-Allow-Headers', ''))
        self.assertEqual(headers.get('Access-Control-Max-Age'), '600')
        self.assert_security_headers(headers)

        for headers_in in (
                {'Origin': 'https://evil.test',
                 'Access-Control-Request-Method': 'POST'},
                {'Origin': DEV_ORIGIN,
                 'Access-Control-Request-Method': 'PUT'},
                {'Origin': DEV_ORIGIN,
                 'Access-Control-Request-Method': 'POST',
                 'Access-Control-Request-Headers': 'authorization'}):
            status, payload, headers = self.request(
                'OPTIONS', '/api/pilot/readings', headers=headers_in)
            self.assertEqual(status, 403, headers_in)
            if headers_in.get('Origin') == DEV_ORIGIN:
                self.assertEqual(headers.get('Access-Control-Allow-Origin'), DEV_ORIGIN)
            else:
                self.assertNotIn('Access-Control-Allow-Origin', headers)
            self.assertIn('error', payload)
        status, payload, headers = self.request(
            'OPTIONS', '/pilot', headers={'Origin': DEV_ORIGIN,
                                          'Access-Control-Request-Method': 'GET'})
        self.assertEqual(status, 403)
        self.assertNotIn('Access-Control-Allow-Origin', headers)

    def test_dev_origin_cors_keeps_csrf_session_and_pilot_only_boundaries(self):
        self.start(cors_dev_origins=(DEV_ORIGIN,))
        tenant = self.add_account()
        # Login still requires the CSRF token and exact allowlisted Origin.
        status, payload, _ = self.request(
            'POST', '/api/pilot/login',
            body={'email': 'operator-a423@example.invalid', 'password': PASSWORD},
            headers={'Origin': DEV_ORIGIN, 'X-AtlasIQ-Token': ''})
        self.assertEqual(status, 403)
        status, payload, _ = self.request(
            'POST', '/api/pilot/login',
            body={'email': 'operator-a423@example.invalid', 'password': PASSWORD},
            headers={'Origin': 'https://evil.test',
                     'X-AtlasIQ-Token': self.service.csrf})
        self.assertEqual(status, 403)
        cookie = self.login()
        status, payload, headers = self.request(
            'GET', '/api/pilot/session',
            headers={'Cookie': cookie, 'Origin': DEV_ORIGIN})
        self.assertEqual(status, 200)
        self.assertEqual(payload['principal']['tenant_id'], tenant)
        self.assertEqual(headers.get('Access-Control-Allow-Origin'), DEV_ORIGIN)
        # A dev-origin write still requires both CSRF header and tenant cookie.
        reading = {
            'site_id': 'synthetic-a423-site',
            'measured_at': '2024-01-01T00:00:00+00:00',
            'tank_capacity_l': 500000, 'fuel_level_l': 185000,
            'burn_lph': 4200, 'reserve_l': 50000,
        }
        status, payload, headers = self.request(
            'POST', '/api/pilot/readings', body=reading,
            headers={'Cookie': cookie, 'Origin': DEV_ORIGIN,
                     'X-AtlasIQ-Token': self.service.csrf})
        self.assertEqual(status, 201, payload)
        self.assertEqual(payload['reading']['tenant_id'], tenant)
        self.assertEqual(headers.get('Access-Control-Allow-Origin'), DEV_ORIGIN)
        status, payload, headers = self.request(
            'POST', '/api/pilot/readings', body=reading,
            headers={'Cookie': cookie, 'Origin': DEV_ORIGIN,
                     'X-AtlasIQ-Token': ''})
        self.assertEqual(status, 403)
        self.assertEqual(headers.get('Access-Control-Allow-Origin'), DEV_ORIGIN)
        status, payload, headers = self.request(
            'POST', '/api/pilot/readings', body=reading,
            headers={'Cookie': cookie, 'Origin': 'https://evil.test',
                     'X-AtlasIQ-Token': self.service.csrf})
        self.assertEqual(status, 403)
        self.assertNotIn('Access-Control-Allow-Origin', headers)
        status, payload, headers = self.request(
            'GET', '/api/pilot/sites',
            headers={'Cookie': cookie, 'Origin': DEV_ORIGIN})
        self.assertEqual(status, 200)
        self.assertEqual(payload['count'], 1)

    def test_pilot_only_gate_precedes_cors_preflight_for_blocked_legacy_paths(self):
        self.start(pilot_only=True, cors_dev_origins=(DEV_ORIGIN,))
        for path in ('/api/v1/sites', '/api/mining/demo', '/office/',
                     '/api/login'):
            status, payload, headers = self.request(
                'OPTIONS', path,
                headers={'Origin': DEV_ORIGIN,
                         'Access-Control-Request-Method': 'GET'})
            self.assertEqual(status, 404, path)
            self.assertEqual(payload['error'], 'Not found')
            self.assertEqual(payload['request_id'], headers['X-Request-ID'])
        status, payload, headers = self.request(
            'OPTIONS', '/api/pilot/session',
            headers={'Origin': DEV_ORIGIN,
                     'Access-Control-Request-Method': 'GET'})
        self.assertEqual(status, 204)
        self.assertEqual(headers.get('Access-Control-Allow-Origin'), DEV_ORIGIN)


class HealthReadinessPilotTests(_HTTPBase):
    def test_health_and_ready_are_public_host_validated_and_synthetic_labelled(self):
        self.start(pilot_only=True)
        before = {path.name: path.read_bytes()
                  for path in Path(self.tmp.name).iterdir() if path.is_file()}
        status, health, headers = self.request('GET', '/api/health', headers={})
        self.assertEqual(status, 200)
        self.assertEqual(health, {'service': 'AtlasIQ mining demo',
                                  'status': 'ok', 'mode': 'synthetic'})
        self.assertNotIn('Set-Cookie', headers)
        self.assertNotIn('request_id', health)
        self.assert_security_headers(headers)

        status, ready, headers = self.request('GET', '/api/ready', headers={})
        self.assertEqual(status, 200, ready)
        self.assertEqual(ready, {
            'service': 'AtlasIQ', 'status': 'ready', 'mode': 'pilot',
            'checks': {'auth_store': 'ok', 'pilot_store': 'ok',
                       'ledger': 'not_checked'}})
        self.assertNotIn('Set-Cookie', headers)
        self.assertNotIn('request_id', ready)
        self.assert_security_headers(headers)
        after = {path.name: path.read_bytes()
                 for path in Path(self.tmp.name).iterdir() if path.is_file()}
        self.assertEqual(before, after)
        for path in ('/api/health', '/api/ready'):
            status, payload, headers = self.request(
                'GET', path, headers={'Host': 'evil.test'})
            self.assertEqual(status, 403, path)
            self.assertEqual(payload['error'], 'Host not allowed')
            self.assertEqual(payload['request_id'], headers['X-Request-ID'])
        # Legacy typed probes remain blocked in pilot-only mode.
        for path in ('/api/v1/health/ready', '/api/mining/monitor'):
            status, payload, _ = self.request('GET', path, headers={})
            self.assertEqual(status, 404, path)
            self.assertEqual(payload['error'], 'Not found')

    def test_ready_reports_not_ready_while_closing_and_health_stays_live(self):
        self.start(pilot_only=True)
        self.service.closing.set()
        status, ready, headers = self.request('GET', '/api/ready', headers={})
        self.assertEqual(status, 503)
        self.assertEqual(ready['service'], 'AtlasIQ')
        self.assertEqual(ready['status'], 'not_ready')
        self.assertEqual(ready['mode'], 'pilot')
        self.assertEqual(ready['checks'], {
            'auth_store': 'failed', 'pilot_store': 'failed',
            'ledger': 'not_checked'})
        self.assertEqual(ready['request_id'], headers['X-Request-ID'])
        self.assertNotIn('error', ready)
        self.assert_security_headers(headers)
        status, health, _ = self.request('GET', '/api/health', headers={})
        self.assertEqual(status, 200)
        self.assertEqual(health['status'], 'ok')
        status, payload, _ = self.request('GET', '/api/pilot/session', headers={})
        self.assertEqual(status, 401)
        self.assertEqual(payload['error'],
                         'Sign in with a pilot account to continue.')


if __name__ == '__main__':
    unittest.main()
