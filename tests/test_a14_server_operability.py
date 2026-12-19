"""A14 backend reliability: config fail-closed, readiness, graceful shutdown,
request size/time limits, structured log privacy and DB concurrency."""
from contextlib import redirect_stderr
import io
import json
import os
from pathlib import Path
import signal
import socket
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline import cloud_server, mining_server
from corridor_lifeline.cloud_server import CloudConfig, prepare_data_directory, run_cloud
from corridor_lifeline.mining_server import (
    GracefulHTTPServer, MiningService, validate_local_config, route_for_log,
    run_local_service,
)
from corridor_lifeline.runtime_config import validate_public_origin

PASSWORD = 'correct-horse-A1'


def _raw_exchange(port, payload, timeout=5.0, trickle=None):
    """Send raw bytes on a loopback connection and read until close."""
    started = time.monotonic()
    with socket.create_connection(('127.0.0.1', port), timeout=timeout) as sock:
        sock.settimeout(timeout)
        if trickle is None:
            sock.sendall(payload)
            sock.shutdown(socket.SHUT_WR)
        else:
            chunks, delay = trickle
            header, rest = payload.split(b'\r\n\r\n', 1)
            sock.sendall(header + b'\r\n\r\n' + rest)

            def send_chunks():
                for chunk in chunks:
                    time.sleep(delay)
                    try:
                        sock.sendall(chunk)
                    except OSError:
                        return

            threading.Thread(target=send_chunks, daemon=True).start()
        data = b''
        while True:
            try:
                chunk = sock.recv(4096)
            except socket.timeout:
                break
            if not chunk:
                break
            data += chunk
        elapsed = time.monotonic() - started
    head, _, body = data.partition(b'\r\n\r\n')
    return head, body, elapsed


class _HTTPBase(unittest.TestCase):
    def start_service(self, **kwargs):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        service = MiningService(tmp.name, 'x' * 32, auth_iterations=1000, **kwargs)
        self.addCleanup(service.close)
        server = ThreadingHTTPServer(('127.0.0.1', 0), service.handler())
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def stop():
            server.shutdown()
            server.server_close()
            thread.join()

        self.addCleanup(stop)
        self.tmp = tmp
        self.service = service
        self.server = server
        self.port = server.server_port
        self.base = f'http://127.0.0.1:{self.port}'
        return service, server, self.base

    def request(self, base, service, path, body=None, extra=None, cookie='', method=None):
        headers = {'Origin': base, 'X-AtlasIQ-Token': service.csrf}
        if cookie:
            headers['Cookie'] = cookie
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers['Content-Type'] = 'application/json'
        headers.update(extra or {})
        req = Request(base + path, data=data, headers=headers,
                      method=method or ('POST' if body is not None else 'GET'))
        try:
            response = urlopen(req, timeout=5)
        except HTTPError as exc:
            response = exc
        raw = response.read()
        content_type = response.headers.get('Content-Type') or ''
        payload = json.loads(raw) if 'json' in content_type else raw
        return response.status, payload, response.headers


class ConfigValidationTests(unittest.TestCase):
    def test_public_origin_and_local_config_are_strict_and_fail_closed(self):
        self.assertEqual(validate_public_origin('https://Example.COM:443/'), 'https://example.com')
        for bad in ('', 'http://example.com', 'https://user:pass@example.com',
                    'https://example.com/path', 'https://example.com?q=1',
                    'https://example.com#frag', 'https://localhost',
                    'https://127.0.0.1', 'https://demo.internal', 'https://example.test',
                    'https://bad_host.example.com', ' https://example.com',
                    'https://example.com:8443'):
            with self.subTest(origin=bad):
                with self.assertRaises(ValueError):
                    validate_public_origin(bad)
        token = 't' * 32
        self.assertEqual(validate_local_config('127.0.0.1', '', ''), '')
        self.assertEqual(validate_local_config('localhost', '', ''), '')
        self.assertEqual(validate_local_config('0.0.0.0', token, 'https://Pilot.Example.com/'),
                         'https://pilot.example.com')
        for host, bad_token, origin in (
                ('0.0.0.0', '', 'https://pilot.example.com'),
                ('0.0.0.0', 'short', 'https://pilot.example.com'),
                ('0.0.0.0', 't' * 31 + ' ', 'https://pilot.example.com'),
                ('0.0.0.0', token, ''),
                ('0.0.0.0', token, 'http://pilot.example.com'),
                ('0.0.0.0', token, 'https://:pass@pilot.example.com'),
                ('127.0.0.1', '', 'http://127.0.0.1:8780')):
            with self.subTest(host=host, origin=origin):
                with self.assertRaises(ValueError):
                    validate_local_config(host, bad_token, origin)

    def test_local_main_rejects_bad_config_before_constructing_service(self):
        class FakeService:
            created = False

            def __init__(self, *args, **kwargs):
                FakeService.created = True

        envs = (
            {'ATLASIQ_PILOT_ONLY': 'yes'},
            {'ATLASIQ_PUBLIC_ORIGIN': 'http://pilot.example.com'},
            {},
        )
        argvs = (['mining_server'], ['mining_server'], ['mining_server', '--host', '0.0.0.0'])
        for env, argv in zip(envs, argvs):
            with self.subTest(env=env, argv=argv):
                FakeService.created = False
                with patch.dict(os.environ, env, clear=True), \
                     patch.object(sys, 'argv', argv), \
                     patch.object(mining_server, 'MiningService', FakeService), \
                     redirect_stderr(io.StringIO()):
                    with self.assertRaises(SystemExit) as outcome:
                        mining_server.main()
                self.assertEqual(outcome.exception.code, 2)
                self.assertFalse(FakeService.created)

    def test_local_main_installs_sigterm_shutdown_and_closes_service(self):
        state = {}

        class Component:
            def start(self):
                state.setdefault('starts', []).append('start')

        class FakeService:
            def __init__(self, data_dir, token, origin, pilot_only=False):
                state['service_args'] = (data_dir, token, origin, pilot_only)
                self.chief = Component()
                self.live_agents = Component()
                self.chief_monitor = Component()
                self.closing = threading.Event()
                self.closed = 0

            def close(self):
                self.closed += 1
                state['closed'] = self.closed

        handlers = {}

        def fake_run(service, host, port, monitor, stop_event):
            state['run'] = (host, port, monitor, stop_event)
            self.assertFalse(stop_event.is_set())
            handlers[signal.SIGTERM](signal.SIGTERM, None)
            self.assertTrue(stop_event.is_set())
            return 0

        env = {
            'ATLASIQ_DATA_DIR': '/synthetic/data',
            'ATLASIQ_ACCESS_TOKEN': 't' * 32,
            'ATLASIQ_PUBLIC_ORIGIN': 'https://Pilot.Example.com/',
            'ATLASIQ_PILOT_ONLY': 'true',
        }
        with patch.dict(os.environ, env, clear=True), \
             patch.object(sys, 'argv', ['mining_server']), \
             patch.object(mining_server, 'MiningService', FakeService), \
             patch.object(mining_server, 'run_local_service', side_effect=fake_run), \
             patch('corridor_lifeline.mining_credentials.load_credentials'), \
             patch.object(signal, 'signal', side_effect=lambda sig, fn: handlers.update({sig: fn})):
            self.assertEqual(mining_server.main(), 0)
        self.assertEqual(state['service_args'],
                         ('/synthetic/data', 't' * 32, 'https://pilot.example.com', True))
        self.assertEqual(state['run'][:3], ('127.0.0.1', 8780, False))
        self.assertEqual(state['closed'], 1)
        self.assertIn(signal.SIGINT, handlers)
        self.assertIn(signal.SIGTERM, handlers)

    def test_cloud_data_directory_rejects_parent_traversal_and_nul(self):
        base = {'RENDER_EXTERNAL_URL': 'https://atlasiq-test.onrender.com',
                'ATLASIQ_ACCESS_TOKEN': 'x' * 32}
        for bad in ('/var/data/../atlasiq', '/var/data/atlasiq\x00x', 'relative/path'):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    cloud_server.load_config({**base, 'ATLASIQ_DATA_DIR': bad})
        with tempfile.TemporaryDirectory() as tmp:
            traversal = str(Path(tmp) / 'sub' / '..' / 'data')
            with patch.object(cloud_server.os, 'geteuid', return_value=0), \
                 patch.object(cloud_server.os, 'chown') as chown:
                with self.assertRaises(ValueError):
                    prepare_data_directory(traversal)
                chown.assert_not_called()

    def test_cloud_runtime_sets_closing_before_http_close(self):
        calls = []
        stop = threading.Event()

        class Component:
            def __init__(self, name):
                self.name = name

            def start(self):
                pass

            def configure(self, *args):
                pass

        service = SimpleNamespace(**{
            name: Component(name) for name in (
                'chief', 'live_agents', 'chief_monitor', 'monitor',
                'global_intelligence', 'hazard_intelligence', 'open_operations',
                'news_intelligence')})
        service.closing = threading.Event()
        service.handler = lambda: object()
        service.close = lambda: calls.append(('close', 'service', service.closing.is_set()))

        class Server:
            def __init__(self, address, handler):
                self.end = threading.Event()

            def serve_forever(self, **kwargs):
                self.end.wait(2)

            def shutdown(self):
                calls.append(('shutdown', 'http'))
                self.end.set()

            def server_close(self):
                calls.append(('close', 'http', service.closing.is_set()))

        def worker(*args, stop_event=None, **kwargs):
            stop.set()
            stop_event.wait(1)
            return 0

        with tempfile.TemporaryDirectory() as tmp:
            config = CloudConfig('https://demo.example.com', 'x' * 40, tmp, 10000, False, 8, True)
            self.assertEqual(run_cloud(config, stop, lambda *a: service, Server, worker), 0)
        self.assertIn(('close', 'http', True), calls)
        self.assertIn(('close', 'service', True), calls)
        self.assertFalse(GracefulHTTPServer.daemon_threads)


class ReadinessTests(_HTTPBase):
    def login_cookie(self, service, base, email, password):
        headers = {'Origin': base, 'X-AtlasIQ-Token': service.csrf,
                   'Content-Type': 'application/json'}
        req = Request(base + '/api/pilot/login',
                      data=json.dumps({'email': email, 'password': password}).encode(),
                      headers=headers, method='POST')
        with urlopen(req, timeout=5) as response:
            self.assertEqual(response.status, 200)
            return response.headers['Set-Cookie'].split(';')[0]

    def test_ready_is_read_only_and_distinct_from_liveness_in_both_modes(self):
        for pilot_only in (False, True):
            with self.subTest(pilot_only=pilot_only):
                service, server, base = self.start_service(pilot_only=pilot_only)
                before = {path.name: path.read_bytes()
                          for path in service.data_dir.iterdir() if path.is_file()}
                status, health, _ = self.request(base, service, '/api/health')
                self.assertEqual(status, 200)
                self.assertEqual(health, {'service': 'AtlasIQ mining demo',
                                          'status': 'ok', 'mode': 'synthetic'})
                status, ready, headers = self.request(base, service, '/api/ready')
                self.assertEqual(status, 200)
                self.assertEqual(ready['service'], 'AtlasIQ')
                self.assertEqual(ready['status'], 'ready')
                self.assertEqual(ready['mode'], 'pilot' if pilot_only else 'synthetic')
                self.assertEqual(ready['checks']['auth_store'], 'ok')
                self.assertEqual(ready['checks']['pilot_store'], 'ok')
                self.assertEqual(ready['checks']['ledger'],
                                 'not_checked' if pilot_only else 'ok')
                after = {path.name: path.read_bytes()
                         for path in service.data_dir.iterdir() if path.is_file()}
                self.assertEqual(before, after)
                if pilot_only:
                    status, payload, _ = self.request(base, service, '/api/v1/health/ready')
                    self.assertEqual(status, 404)
                    self.assertEqual({k: v for k, v in payload.items() if k != 'request_id'},
                                     {'error': 'Not found'})
                    self.assertEqual(self.request(base, service, '/api/pilot/session')[0], 401)

    def test_ready_fails_503_when_pilot_store_schema_missing_but_health_stays_200(self):
        service, server, base = self.start_service(pilot_only=True)
        output = io.StringIO()
        with redirect_stderr(output):
            with sqlite3.connect(str(service.data_dir / 'pilot.sqlite3')) as db:
                db.execute('DROP TABLE pilot_audit')
                db.commit()
            status, payload, headers = self.request(base, service, '/api/ready')
        self.assertEqual(status, 503)
        self.assertEqual(payload['status'], 'not_ready')
        self.assertEqual(payload['checks']['pilot_store'], 'failed')
        self.assertEqual(payload['request_id'], headers['X-Request-ID'])
        record = json.loads(output.getvalue().strip())
        self.assertEqual(record, {'request_id': headers['X-Request-ID'],
                                  'route': '/api/ready', 'status': 503,
                                  'error_class': 'StorageUnavailable'})
        status, health, _ = self.request(base, service, '/api/health')
        self.assertEqual(status, 200)
        self.assertEqual(health['status'], 'ok')

    def test_ready_is_503_while_closing_and_close_is_idempotent(self):
        service, server, base = self.start_service(pilot_only=False)
        service.closing.set()
        status, payload, _ = self.request(base, service, '/api/ready')
        self.assertEqual(status, 503)
        self.assertEqual(payload['status'], 'not_ready')
        service.close()
        service.close()
        self.assertTrue(service.closing.is_set())

    def test_pilot_only_readiness_ignores_incompatible_legacy_ledger(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'mining.sqlite3'
            with sqlite3.connect(path) as db:
                db.execute('CREATE TABLE assessments (id INTEGER PRIMARY KEY, payload TEXT NOT NULL)')
            service = MiningService(tmp, '', pilot_only=True, auth_iterations=1000)
            try:
                payload, status = service.readiness_status()
                self.assertEqual(status, 200)
                self.assertEqual(payload['checks']['ledger'], 'not_checked')
                service.pilot_only = False
                payload, status = service.readiness_status()
                self.assertEqual(status, 503)
                self.assertEqual(payload['checks']['ledger'], 'failed')
            finally:
                service.close()


class LocalShutdownTests(unittest.TestCase):
    def test_run_local_service_drains_closes_and_returns_zero_on_stop(self):
        calls = []
        service = SimpleNamespace(closing=threading.Event(), close=lambda: calls.append('service-close'))
        service.handler = lambda: object()
        stop = threading.Event()

        class Server:
            def __init__(self, address, handler):
                self.end = threading.Event()
                calls.append(('bind', address))

            def serve_forever(self, **kwargs):
                calls.append('serve')
                self.end.wait(2)

            def shutdown(self):
                calls.append('shutdown')
                self.end.set()

            def server_close(self):
                calls.append('http-close')

        threading.Timer(0.05, stop.set).start()
        self.assertEqual(run_local_service(service, '127.0.0.1', 0, stop_event=stop,
                                           server_factory=Server), 0)
        self.assertEqual(calls, [('bind', ('127.0.0.1', 0)), 'serve', 'shutdown',
                                 'http-close', 'service-close'])
        self.assertTrue(service.closing.is_set())

    def test_run_local_service_reports_unexpected_http_exit_and_closes(self):
        calls = []
        service = SimpleNamespace(closing=threading.Event(), close=lambda: calls.append('service-close'))
        service.handler = lambda: object()

        class FailingServer:
            def __init__(self, address, handler):
                pass

            def serve_forever(self, **kwargs):
                raise RuntimeError('synthetic-server-failure')

            def shutdown(self):
                calls.append('shutdown')

            def server_close(self):
                calls.append('http-close')

        self.assertEqual(run_local_service(service, '127.0.0.1', 0,
                                           server_factory=FailingServer), 1)
        self.assertEqual(calls, ['http-close', 'service-close'])
        self.assertTrue(service.closing.is_set())


class RequestLimitTests(_HTTPBase):
    def test_slow_trickling_body_hits_total_deadline_with_408_and_safe_log(self):
        service, server, base = self.start_service(pilot_only=True)
        service.request_timeout = 0.3
        output = io.StringIO()
        payload = (
            f'POST /api/pilot/readings HTTP/1.0\r\nHost: 127.0.0.1:{self.port}\r\n'
            f'Origin: {base}\r\nX-AtlasIQ-Token: {service.csrf}\r\n'
            'Content-Type: application/json\r\nContent-Length: 100\r\n\r\n{').encode()
        with redirect_stderr(output):
            head, body, elapsed = _raw_exchange(
                self.port, payload, timeout=5.0, trickle=([b' '] * 20, 0.1))
        self.assertEqual(head.split(b'\r\n')[0], b'HTTP/1.0 408 Request Timeout')
        self.assertLess(elapsed, 1.0)
        parsed = json.loads(body)
        self.assertEqual(parsed['error'], 'Request timed out')
        self.assertRegex(parsed['request_id'], r'^[0-9a-f]{32}$')
        record = json.loads(output.getvalue().strip())
        self.assertEqual(record, {'request_id': parsed['request_id'],
                                  'route': '/api/pilot/readings', 'status': 408,
                                  'error_class': 'RequestTimeout'})

    def test_incomplete_body_is_400_and_oversized_body_is_rejected_before_reading(self):
        service, server, base = self.start_service(pilot_only=True)
        headers = (f'POST /api/pilot/readings HTTP/1.0\r\nHost: 127.0.0.1:{self.port}\r\n'
                   f'Origin: {base}\r\nX-AtlasIQ-Token: {service.csrf}\r\n'
                   'Content-Type: application/json\r\n').encode()
        head, body, _ = _raw_exchange(
            self.port, headers + b'Content-Length: 50\r\n\r\n{"a":1}', timeout=5.0)
        self.assertIn(b'400', head.split(b'\r\n')[0])
        incomplete = json.loads(body)
        self.assertIn('error', incomplete)
        self.assertRegex(incomplete['request_id'], r'^[0-9a-f]{32}$')
        # Oversized declared body: server rejects immediately without reading it.
        oversized = headers + b'Content-Length: 100000\r\n\r\n' + b'{'
        head, body, elapsed = _raw_exchange(self.port, oversized, timeout=5.0)
        self.assertIn(b'400', head.split(b'\r\n')[0])
        self.assertLess(elapsed, 1.5)
        self.assertIn('error', json.loads(body))

    def test_normal_request_still_works_inside_limits(self):
        service, server, base = self.start_service(pilot_only=True)
        status, payload, _ = self.request(base, service, '/api/health')
        self.assertEqual(status, 200)
        self.assertEqual(payload['status'], 'ok')


class StructuredLogPrivacyTests(_HTTPBase):
    def test_route_templates_never_include_unknown_or_dynamic_values(self):
        self.assertEqual(route_for_log('/api/pilot/readings/import'), '/api/pilot/readings/import')
        self.assertEqual(route_for_log('/api/pilot/readings/rd_123'), '/api/pilot/readings/{reading_id}')
        self.assertEqual(route_for_log('/api/pilot/sites/SecretSite/runway'),
                         '/api/pilot/sites/{site_id}/runway')
        self.assertEqual(route_for_log('/api/ready'), '/api/ready')
        self.assertEqual(route_for_log('/api/v1/jobs/secret-job'), '/api/v1/{unmatched}')
        for raw, expected in (
                ('/customer.private@example.com/token/abc', '/{unmatched}'),
                ('/api/pilot/sites/SecretSite/unknown', '/api/pilot/sites/{site_id}/{unmatched}'),
                ('/api/v1/not-a-real-route/SecretSiteName', '/api/v1/{unmatched}'),
                ('/api/pilot/readings/a/b/c', '/api/pilot/readings/{unmatched}')):
            with self.subTest(raw=raw):
                self.assertEqual(route_for_log(raw), expected)

    def test_unknown_path_and_malformed_request_never_echo_or_log_customer_data(self):
        service, server, base = self.start_service(pilot_only=True)
        output = io.StringIO()
        secret_email = 'customer.private@example.com'
        secret_value = 'super-secret-query-value'
        with redirect_stderr(output):
            status, payload, headers = self.request(
                base, service, f'/{secret_email}/path?token={secret_value}')
        self.assertEqual(status, 401)
        self.assertEqual(payload['request_id'], headers['X-Request-ID'])
        raw_log = output.getvalue()
        self.assertNotIn(secret_email, raw_log)
        self.assertNotIn(secret_value, raw_log)
        records = [json.loads(line) for line in raw_log.splitlines() if line.strip()]
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]['route'], '/{unmatched}')

        output = io.StringIO()
        malformed = b'GARBAGE ' + secret_email.encode() + b'?token=' + secret_value.encode() + b'\r\n\r\n'
        with redirect_stderr(output):
            head, body, _ = _raw_exchange(self.port, malformed, timeout=5.0)
        self.assertIn(b'400 Bad Request', head.split(b'\r\n')[0])
        self.assertIn(b'Server: AtlasIQ', head)
        self.assertIn(b'X-Request-ID:', head)
        self.assertIn(b'X-Content-Type-Options: nosniff', head)
        self.assertEqual(json.loads(body), {
            'error': 'Bad request',
            'request_id': json.loads(body)['request_id'],
        })
        self.assertNotIn(secret_email.encode(), body)
        self.assertNotIn(secret_value.encode(), body)
        raw_log = output.getvalue()
        self.assertNotIn(secret_email, raw_log)
        self.assertNotIn(secret_value, raw_log)
        record = json.loads(raw_log.strip())
        self.assertEqual(record['route'], '/')
        self.assertEqual(record['status'], 400)
        self.assertEqual(record['error_class'], 'BadRequest')


class DatabaseConcurrencyTests(unittest.TestCase):
    def test_concurrent_pilot_writes_reads_and_deletes_are_serialized_without_lock_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            service = MiningService(tmp, '', auth_iterations=1000)
            try:
                tenant_a = service.auth.create_tenant('Operator A')
                tenant_b = service.auth.create_tenant('Operator B')
                service.auth.create_user(tenant_a, 'a@example.com', PASSWORD, 'admin')
                service.auth.create_user(tenant_b, 'b@example.com', PASSWORD, 'member')
                now = time.strftime('%Y-%m-%dT%H:%M:%S+00:00', time.gmtime(time.time() - 10))

                def worker(index):
                    tenant = tenant_a if index % 2 == 0 else tenant_b
                    actor = 'a@example.com' if index % 2 == 0 else 'b@example.com'
                    site = f'site-{(index // 2) % 2}'
                    result = service.pilot_store.insert_readings(
                        tenant, [{'site_id': site, 'measured_at': now,
                                  'tank_capacity_l': 500000, 'fuel_level_l': 185000,
                                  'burn_lph': 4200, 'reserve_l': 50000}],
                        actor=actor, source='manual')
                    listed = service.pilot_store.list_readings(tenant, site, 500)
                    return tenant, result[0]['reading']['id'], listed

                with ThreadPoolExecutor(max_workers=8) as pool:
                    outcomes = list(pool.map(worker, range(32)))
                for tenant, _, listed in outcomes:
                    self.assertTrue(listed)
                    self.assertTrue(all(row['tenant_id'] == tenant for row in listed))
                for tenant in (tenant_a, tenant_b):
                    self.assertTrue(service.pilot_store.list_readings(tenant, 'site-0'))
                    self.assertTrue(service.pilot_store.list_readings(tenant, 'site-1'))
                counts = []
                for tenant, site, actor in (
                        (tenant_a, 'site-0', 'a@example.com'),
                        (tenant_a, 'site-1', 'a@example.com'),
                        (tenant_b, 'site-0', 'b@example.com'),
                        (tenant_b, 'site-1', 'b@example.com')):
                    counts.append(service.pilot_store.delete_site_readings(
                        tenant, site, actor=actor))
                self.assertEqual(counts, [8, 8, 8, 8])
                for tenant in (tenant_a, tenant_b):
                    self.assertEqual(service.pilot_store.list_readings(tenant), [])
            finally:
                service.close()


if __name__ == '__main__':
    unittest.main()
