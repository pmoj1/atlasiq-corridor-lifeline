"""A588 (assignment A587) pilot graceful shutdown / restart-durability gate.

Read-only audit first of shutdown/close paths:
- ``mining_server.MiningService.close`` sets ``closing`` and closes each
  component/store once behind ``_close_lock``; repeated calls return safely.
- ``mining_server.run_local_service`` installs a cooperative stop event,
  calls ``server.shutdown()``/``server.server_close()`` before
  ``service.close()``; ``mining_server.main`` wires SIGTERM/SIGINT to that
  stop event.
- ``mining_server.GracefulHTTPServer`` sets ``daemon_threads = False`` and
  ``cloud_server.run_cloud`` sets ``closing`` then closes HTTP before the
  service; ``cloud_server.main`` wires SIGTERM/SIGINT to stop.
- Stores (``PilotStore``/``TenantAuthStore``/``TenantAuditLog``) close their
  SQLite connections; committed pilot/auth/audit rows live in temp SQLite
  files. No server code is edited here; any gaps are documented honestly in
  DONE instead of changing production code.

Synthetic loopback/temp SQLite only; no real data, secrets, network/provider/
LLM/email/deployment calls. **NOT YET READY FOR PILOTS** retained.
"""
import io
import json
from pathlib import Path
import socket
import sqlite3
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from http.server import ThreadingHTTPServer
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline.cloud_server import CloudConfig, run_cloud
from corridor_lifeline.mining_server import (
    GracefulHTTPServer,
    MiningService,
    run_local_service,
)
from corridor_lifeline.pilot_data import PilotStore
from corridor_lifeline.tenant_audit import TenantAuditLog
from corridor_lifeline.tenant_auth import AuthError, TenantAuthStore

TOKEN = 'x' * 32
TENANT_NAME = 'Synthetic A588 Operator'
EMAIL = 'a588.operator@example.invalid'
PASSWORD = 'Synthetic-A588-Password-1'
NEW_PASSWORD = 'Synthetic-A588-New-Password-2'
SITE = 'synthetic-a588-site'
PARTIAL_MARKER = 'SYNTHETIC-A588-PARTIAL-SECRET@example.invalid'
STACK_MARKERS = ('Traceback', 'File "', 'OperationalError', 'RuntimeError')


def request(base, method, path, *, cookie='', body=None, csrf=None, raw=None,
            origin=True, headers_extra=None):
    headers = dict(headers_extra or {})
    if origin:
        headers['Origin'] = base
    if csrf:
        headers['X-AtlasIQ-Token'] = csrf
    if cookie:
        headers['Cookie'] = cookie
    data = raw
    if body is not None:
        data = json.dumps(body).encode('utf-8')
        headers['Content-Type'] = 'application/json'
    req = Request(base + path, data=data, headers=headers, method=method)
    try:
        response = urlopen(req, timeout=5)
    except HTTPError as exc:
        response = exc
    raw_bytes = response.read()
    raw_text = raw_bytes.decode('utf-8', 'replace')
    content_type = response.headers.get('Content-Type') or ''
    if 'json' in content_type and raw_text:
        payload = json.loads(raw_text)
    else:
        payload = raw_text
    return response.status, payload, response.headers, raw_text


def login(base, csrf, email=EMAIL, password=PASSWORD):
    status, payload, headers, raw = request(
        base, 'POST', '/api/pilot/login', csrf=csrf,
        body={'email': email, 'password': password})
    if status != 200:
        raise AssertionError((status, payload, raw))
    cookie = headers['Set-Cookie'].split(';', 1)[0]
    return cookie, payload['principal']


def reading_body(site_id=SITE, measured_at='2024-01-01T00:00:00+00:00'):
    return {
        'site_id': site_id,
        'measured_at': measured_at,
        'tank_capacity_l': 500000,
        'fuel_level_l': 185000,
        'burn_lph': 4200,
        'reserve_l': 50000,
    }


def start_server(service, handler_class=None):
    server = ThreadingHTTPServer(
        ('127.0.0.1', 0), handler_class or service.handler())
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread, f'http://127.0.0.1:{server.server_port}'


def stop_server(server, thread):
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)
    if thread.is_alive():
        raise AssertionError('synthetic server thread did not stop')


class PilotGracefulShutdownGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a588-')
        self.root = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def test_clean_loopback_shutdown_reopen_persists_data_audit_and_sessions(self):
        service = MiningService(str(self.root), TOKEN, pilot_only=False,
                                auth_iterations=1000)
        server = thread = None
        try:
            tenant = service.auth.create_tenant(TENANT_NAME)
            service.auth.create_user(tenant, EMAIL, PASSWORD, 'admin')
            server, thread, base = start_server(service)
            cookie_one, principal = login(base, service.csrf)
            cookie_two, _ = login(base, service.csrf)
            status, _p, shared_headers, _raw = request(
                base, 'POST', '/api/login', csrf=service.csrf,
                body={'token': TOKEN})
            self.assertEqual(status, 200)
            shared_cookie = shared_headers['Set-Cookie'].split(';', 1)[0]
            status, _p, _h, _raw = request(
                base, 'GET', '/api/mining/demo', cookie=shared_cookie)
            self.assertEqual(status, 200)
            status, payload, _h, _raw = request(
                base, 'POST', '/api/pilot/logout', cookie=cookie_two,
                csrf=service.csrf)
            self.assertEqual(status, 200)
            self.assertEqual(payload.get('status'), 'signed_out')
            status, payload, _h, _raw = request(
                base, 'POST', '/api/pilot/readings', cookie=cookie_one,
                csrf=service.csrf, body=reading_body())
            self.assertEqual(status, 201, payload)
            status, payload, _h, _raw = request(
                base, 'GET', '/api/pilot/audit', cookie=cookie_one)
            self.assertEqual(status, 200)
            self.assertEqual([item['action'] for item in payload['items']],
                             ['reading_manual'])
            self.assertTrue(service.pilot_store.verify_audit_chain()['ok'])
            self.assertTrue(service.auth.verify_audit_chain()['ok'])
            self.assertEqual(principal['tenant_id'], tenant)

            stop_server(server, thread)
            server = thread = None
            service.close()
            self.assertTrue(service.closing.is_set())
            self.assertTrue(service._closed)
        finally:
            if server is not None:
                stop_server(server, thread)
            service.close()

        reopened = MiningService(str(self.root), TOKEN, pilot_only=False,
                                 auth_iterations=1000)
        server2 = thread2 = None
        try:
            server2, thread2, base2 = start_server(reopened)
            status, payload, _h, _raw = request(
                base2, 'GET', '/api/pilot/session', cookie=cookie_one)
            self.assertEqual(status, 200, payload)
            self.assertEqual(payload['principal']['tenant_id'], tenant)
            status, payload, _h, _raw = request(
                base2, 'GET', '/api/pilot/session', cookie=cookie_two)
            self.assertEqual(status, 401)
            status, _p, _h, _raw = request(
                base2, 'GET', '/api/mining/demo', cookie=shared_cookie)
            self.assertEqual(status, 401)
            status, payload, _h, _raw = request(
                base2, 'GET', '/api/pilot/readings?limit=500',
                cookie=cookie_one)
            self.assertEqual(status, 200)
            self.assertEqual(payload['count'], 1)
            self.assertEqual(payload['items'][0]['site_id'], SITE)
            status, payload, _h, _raw = request(
                base2, 'GET', '/api/pilot/audit?integrity=1',
                cookie=cookie_one)
            self.assertEqual(status, 200)
            self.assertEqual([item['action'] for item in payload['items']],
                             ['reading_manual'])
            self.assertTrue(payload['stored_chain_ok'])
            self.assertIs(payload['integrity']['ok'], True)
            self.assertIsNone(payload['integrity']['broken_at'])
            self.assertIsNone(payload['integrity']['reason'])
            self.assertEqual(
                payload['integrity_sources']['pilot_audit']['checked'], 1)
            status, payload, _h, _raw = request(
                base2, 'GET', '/api/ready')
            self.assertEqual(status, 200)
            self.assertEqual(payload['status'], 'ready')

            # New shared demo login works after restart; post-restart pilot
            # append continues the persisted chain.
            status, payload, headers, _raw = request(
                base2, 'POST', '/api/login', csrf=reopened.csrf,
                body={'token': TOKEN})
            self.assertEqual(status, 200)
            new_shared = headers['Set-Cookie'].split(';', 1)[0]
            self.assertNotEqual(new_shared, shared_cookie)
            status, _p, _h, _raw = request(
                base2, 'GET', '/api/mining/demo', cookie=new_shared)
            self.assertEqual(status, 200)
            status, payload, _h, _raw = request(
                base2, 'POST', '/api/pilot/readings', cookie=cookie_one,
                csrf=reopened.csrf,
                body=reading_body('synthetic-a588-site-2',
                                  '2024-01-01T01:00:00+00:00'))
            self.assertEqual(status, 201, payload)
            self.assertEqual(reopened.pilot_store.verify_audit_chain(), {
                'ok': True, 'checked': 2, 'broken_at': None, 'reason': None})
            self.assertTrue(reopened.auth.verify_audit_chain()['ok'])
            stop_server(server2, thread2)
            server2 = thread2 = None
            reopened.close()
        finally:
            if server2 is not None:
                stop_server(server2, thread2)
            reopened.close()

    def test_session_ttl_expiry_revocation_and_lifecycle_survive_reopen(self):
        auth_path = self.root / 'ttl-auth.sqlite3'
        base = 1_800_000_000.0
        auth = TenantAuthStore(str(auth_path), iterations=1000,
                               now=lambda: base)
        try:
            tenant = auth.create_tenant(TENANT_NAME)
            auth.create_user(tenant, EMAIL, PASSWORD, 'admin')
            token, principal = auth.authenticate(EMAIL, PASSWORD)
            self.assertEqual(principal['tenant_id'], tenant)
        finally:
            auth.close()

        before = TenantAuthStore(str(auth_path), iterations=1000,
                                 now=lambda: base + 12 * 3600 - 1)
        try:
            self.assertEqual(before.resolve_session(token)['tenant_id'], tenant)
        finally:
            before.close()
        expired = TenantAuthStore(str(auth_path), iterations=1000,
                                  now=lambda: base + 12 * 3600 + 1)
        try:
            with self.assertRaises(AuthError):
                expired.resolve_session(token)
        finally:
            expired.close()

        # Revocation persists across close/reopen; another token stays valid.
        auth2 = TenantAuthStore(str(auth_path), iterations=1000,
                                now=lambda: base + 2.0)
        try:
            self.assertEqual(auth2.resolve_session(token)['tenant_id'], tenant)
            token_two, _principal = auth2.authenticate(EMAIL, PASSWORD)
            auth2.revoke_session(token_two)
        finally:
            auth2.close()
        auth3 = TenantAuthStore(str(auth_path), iterations=1000,
                                now=lambda: base + 3.0)
        try:
            with self.assertRaises(AuthError):
                auth3.resolve_session(token_two)
            self.assertEqual(auth3.resolve_session(token)['tenant_id'], tenant)
            reset = auth3.reset_password(tenant, EMAIL, NEW_PASSWORD)
            self.assertEqual(reset['status'], 'password_reset')
            disabled = auth3.disable_user(tenant, EMAIL)
            self.assertEqual(disabled['status'], 'disabled')
        finally:
            auth3.close()
        auth4 = TenantAuthStore(str(auth_path), iterations=1000,
                                now=lambda: base + 4.0)
        try:
            with self.assertRaises(AuthError):
                auth4.resolve_session(token)
            with self.assertRaises(AuthError):
                auth4.authenticate(EMAIL, PASSWORD)
            with self.assertRaises(AuthError):
                auth4.authenticate(EMAIL, NEW_PASSWORD)
            auth4.enable_user(tenant, EMAIL)
            final_token, final_principal = auth4.authenticate(EMAIL, NEW_PASSWORD)
            self.assertEqual(final_principal['tenant_id'], tenant)
            self.assertIsNotNone(final_token)
            self.assertTrue(auth4.verify_audit_chain()['ok'])
            events = [row['event'] for row in auth4.audit_for_tenant(tenant, 500)]
            self.assertIn('password_reset', events)
            self.assertIn('user_disabled', events)
            self.assertIn('user_enabled', events)
        finally:
            auth4.close()
        file_blob = auth_path.read_bytes().decode('latin-1')
        for secret in (token, token_two, PASSWORD, NEW_PASSWORD):
            self.assertNotIn(secret, file_blob)

    def test_double_close_is_safe_for_service_and_stores(self):
        stores_dir = self.root / 'stores'
        stores_dir.mkdir(mode=0o700)
        pilot = PilotStore(str(stores_dir / 'pilot.sqlite3'))
        auth = TenantAuthStore(str(stores_dir / 'auth.sqlite3'),
                               iterations=1000)
        tenant_audit = TenantAuditLog(str(stores_dir / 'tenant-audit.sqlite3'))
        tenant = auth.create_tenant(TENANT_NAME)
        auth.create_user(tenant, EMAIL, PASSWORD, 'admin')
        pilot.add_audit(tenant, EMAIL, 'synthetic_action',
                        detail={'safe': 'value'})
        tenant_audit.append(tenant, EMAIL, 'synthetic_action',
                            detail={'safe': 'value'})
        pilot.close()
        pilot.close()
        auth.close()
        auth.close()
        tenant_audit.close()
        tenant_audit.close()
        reopened_pilot = PilotStore(str(stores_dir / 'pilot.sqlite3'))
        self.addCleanup(reopened_pilot.close)
        self.assertTrue(reopened_pilot.verify_audit_chain()['ok'])
        reopened_auth = TenantAuthStore(str(stores_dir / 'auth.sqlite3'),
                                        iterations=1000)
        self.addCleanup(reopened_auth.close)
        self.assertTrue(reopened_auth.verify_audit_chain()['ok'])

        service_dir = self.root / 'service'
        service = MiningService(str(service_dir), TOKEN, pilot_only=True,
                                auth_iterations=1000)
        service.auth.create_tenant(TENANT_NAME)
        service.close()
        self.assertTrue(service.closing.is_set())
        self.assertTrue(service._closed)
        service.close()
        self.assertTrue(service.closing.is_set())
        payload, status = service.readiness_status()
        self.assertEqual(status, 503)
        self.assertEqual(payload['status'], 'not_ready')
        self.assertEqual(payload['mode'], 'pilot')
        reopened_auth2 = TenantAuthStore(
            str(service_dir / 'auth.sqlite3'), iterations=1000)
        self.addCleanup(reopened_auth2.close)
        self.assertTrue(reopened_auth2.verify_audit_chain()['ok'])
        reopened_pilot2 = PilotStore(str(service_dir / 'pilot.sqlite3'))
        self.addCleanup(reopened_pilot2.close)
        self.assertTrue(reopened_pilot2.verify_audit_chain()['ok'])

    def test_graceful_server_waits_for_inflight_partial_request_then_no_partial_data(self):
        self.assertIs(GracefulHTTPServer.daemon_threads, False)
        self.assertIs(ThreadingHTTPServer.daemon_threads, True)
        service = MiningService(str(self.root), TOKEN, pilot_only=True,
                                auth_iterations=1000)
        service.request_timeout = 0.8
        server = thread = None
        try:
            tenant = service.auth.create_tenant(TENANT_NAME)
            service.auth.create_user(tenant, EMAIL, PASSWORD, 'admin')
            token, _principal = service.auth.authenticate(EMAIL, PASSWORD)
            cookie = 'atlasiq_pilot_session=' + token
            pilot_path = self.root / 'pilot.sqlite3'
            auth_path = self.root / 'auth.sqlite3'
            with sqlite3.connect(str(pilot_path)) as db:
                before_readings = db.execute(
                    'SELECT COUNT(*) FROM pilot_readings').fetchone()[0]
                before_audit = db.execute(
                    'SELECT COUNT(*) FROM pilot_audit').fetchone()[0]
            with sqlite3.connect(str(auth_path)) as db:
                before_auth = db.execute(
                    'SELECT COUNT(*) FROM auth_audit').fetchone()[0]

            started = threading.Event()
            finished = threading.Event()
            base_handler = service.handler()

            class RecordingHandler(base_handler):
                def handle_one_request(self):
                    started.set()
                    return super().handle_one_request()

                def finish(self):
                    try:
                        return super().finish()
                    finally:
                        finished.set()

            server = GracefulHTTPServer(('127.0.0.1', 0), RecordingHandler)
            port = server.server_port
            thread = threading.Thread(
                target=server.serve_forever, kwargs={'poll_interval': 0.05},
                daemon=True)
            thread.start()
            result = {}

            def client():
                try:
                    conn = socket.create_connection(('127.0.0.1', port), timeout=5)
                    try:
                        prefix = (
                            f'POST /api/pilot/readings HTTP/1.1\r\n'
                            f'Host: 127.0.0.1:{port}\r\n'
                            f'Origin: http://127.0.0.1:{port}\r\n'
                            f'X-AtlasIQ-Token: {service.csrf}\r\n'
                            f'Cookie: {cookie}\r\n'
                            f'Content-Type: application/json\r\n'
                            f'Content-Length: 100\r\n'
                            f'Connection: close\r\n\r\n'
                            f'{{"site_id":"{PARTIAL_MARKER}"').encode('utf-8')
                        conn.sendall(prefix)
                        chunks = []
                        while True:
                            chunk = conn.recv(4096)
                            if not chunk:
                                break
                            chunks.append(chunk)
                        result['raw'] = b''.join(chunks).decode(
                            'utf-8', 'replace')
                    finally:
                        conn.close()
                except Exception as exc:  # pragma: no cover - diagnostic path
                    result['error'] = repr(exc)

            client_thread = threading.Thread(target=client, daemon=True)
            client_thread.start()
            self.assertTrue(started.wait(3), 'synthetic handler did not start')
            time.sleep(0.05)
            self.assertFalse(finished.is_set())
            log_text = io.StringIO()
            started_close = time.monotonic()
            with redirect_stderr(log_text):
                server.shutdown()
                server.server_close()
            close_elapsed = time.monotonic() - started_close
            self.assertTrue(
                finished.is_set(),
                'server_close returned before in-flight handler finished')
            self.assertLess(close_elapsed, 5)
            client_thread.join(timeout=5)
            self.assertFalse(client_thread.is_alive())
            self.assertNotIn('error', result)
            raw = result['raw']
            self.assertTrue(raw.startswith('HTTP/1.0 408'), raw[:120])
            header, body = raw.split('\r\n\r\n', 1)
            payload = json.loads(body)
            self.assertEqual(set(payload), {'error', 'request_id'})
            self.assertIn('Request timed out', payload['error'])
            self.assertNotIn(PARTIAL_MARKER, raw)
            self.assertNotIn(PARTIAL_MARKER, log_text.getvalue())
            for marker in STACK_MARKERS:
                self.assertNotIn(marker, raw)
                self.assertNotIn(marker, log_text.getvalue())
            self.assertIn('RequestTimeout', log_text.getvalue())
            server = thread = None
            service.close()

            # No partial reading/audit row was committed by the timed-out
            # in-flight request; existing auth audit rows are unchanged.
            with sqlite3.connect(str(pilot_path)) as db:
                self.assertEqual(
                    db.execute('SELECT COUNT(*) FROM pilot_readings').fetchone()[0],
                    before_readings)
                self.assertEqual(
                    db.execute('SELECT COUNT(*) FROM pilot_audit').fetchone()[0],
                    before_audit)
                self.assertEqual(
                    db.execute(
                        'SELECT COUNT(*) FROM pilot_readings WHERE site_id=?',
                        (PARTIAL_MARKER,)).fetchone()[0], 0)
                self.assertEqual(
                    db.execute(
                        "SELECT COUNT(*) FROM pilot_audit WHERE detail LIKE ?",
                        ('%' + PARTIAL_MARKER + '%',)).fetchone()[0], 0)
            with sqlite3.connect(str(auth_path)) as db:
                self.assertEqual(
                    db.execute('SELECT COUNT(*) FROM auth_audit').fetchone()[0],
                    before_auth)

            # An externally opened uncommitted SQLite transaction is rolled
            # back on close, so reopening sees no partial reading/audit rows.
            raw_db = sqlite3.connect(str(pilot_path))
            try:
                raw_db.execute('BEGIN IMMEDIATE')
                raw_db.execute(
                    'INSERT INTO pilot_readings VALUES(?,?,?,?,?,?,?,?)',
                    ('rd_synthetic_a588_uncommitted', tenant, PARTIAL_MARKER,
                     '2024-01-01T00:00:00+00:00', '2024-01-01T00:00:00+00:00',
                     EMAIL, 'manual', json.dumps(reading_body(PARTIAL_MARKER))))
                raw_db.execute(
                    'INSERT INTO pilot_audit(id,at,tenant_id,actor,action,'
                    'entity_id,detail,prev_hash,entry_hash) '
                    'VALUES(?,?,?,?,?,?,?,?,?)',
                    (999, '2024-01-01T00:00:00+00:00', tenant, EMAIL,
                     'uncommitted', 'rd_synthetic_a588_uncommitted',
                     json.dumps({'marker': PARTIAL_MARKER}), 'x' * 64, 'y' * 64))
            finally:
                raw_db.close()
            reopened_pilot = PilotStore(str(pilot_path))
            self.addCleanup(reopened_pilot.close)
            reopened_auth = TenantAuthStore(str(auth_path), iterations=1000)
            self.addCleanup(reopened_auth.close)
            self.assertTrue(reopened_pilot.verify_audit_chain()['ok'])
            self.assertTrue(reopened_auth.verify_audit_chain()['ok'])
            self.assertEqual(reopened_pilot._db.execute(
                'SELECT COUNT(*) FROM pilot_readings').fetchone()[0],
                before_readings)
            self.assertEqual(reopened_pilot._db.execute(
                'SELECT COUNT(*) FROM pilot_audit').fetchone()[0],
                before_audit)
            self.assertNotIn(
                PARTIAL_MARKER,
                json.dumps(reopened_pilot.list_audit(tenant, 500)))
        finally:
            if server is not None:
                server.shutdown()
                server.server_close()
            if thread is not None:
                thread.join(timeout=5)
            service.close()

    def test_run_local_service_clean_stop_and_cloud_runtime_close_order(self):
        service_dir = self.root / 'local-run'
        service = MiningService(str(service_dir), TOKEN, pilot_only=True,
                                auth_iterations=1000)
        tenant = service.auth.create_tenant(TENANT_NAME)
        service.auth.create_user(tenant, EMAIL, PASSWORD, 'admin')
        service.pilot_store.insert_readings(
            tenant, [reading_body()], actor=EMAIL, source='manual')
        captured = {}

        class RecordingServer(GracefulHTTPServer):
            def __init__(self, address, handler):
                super().__init__(address, handler)
                captured['server'] = self
                captured['port'] = self.server_port

        stop = threading.Event()

        def runner():
            try:
                with redirect_stdout(io.StringIO()):
                    captured['rc'] = run_local_service(
                        service, '127.0.0.1', 0, stop_event=stop,
                        server_factory=RecordingServer)
            except Exception as exc:  # pragma: no cover - diagnostic path
                captured['error'] = repr(exc)

        runner_thread = threading.Thread(target=runner, daemon=True)
        runner_thread.start()
        try:
            deadline = time.monotonic() + 5
            while 'port' not in captured and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertIn('port', captured)
            base = f"http://127.0.0.1:{captured['port']}"
            status, payload, _headers, _raw = request(base, 'GET', '/api/health')
            self.assertEqual(status, 200)
            self.assertEqual(payload['status'], 'ok')
            status, payload, _headers, _raw = request(base, 'GET', '/api/ready')
            self.assertEqual(status, 200)
            self.assertEqual(payload['status'], 'ready')
            stop.set()
            runner_thread.join(timeout=10)
            self.assertFalse(runner_thread.is_alive())
            self.assertNotIn('error', captured)
            self.assertEqual(captured.get('rc'), 0)
            self.assertTrue(service.closing.is_set())
            self.assertTrue(service._closed)
            self.assertEqual(captured['server'].socket.fileno(), -1)
            service.close()
        finally:
            stop.set()
            runner_thread.join(timeout=10)
            service.close()

        reopened_pilot = PilotStore(str(service_dir / 'pilot.sqlite3'))
        self.addCleanup(reopened_pilot.close)
        reopened_auth = TenantAuthStore(str(service_dir / 'auth.sqlite3'),
                                        iterations=1000)
        self.addCleanup(reopened_auth.close)
        self.assertTrue(reopened_pilot.verify_audit_chain()['ok'])
        self.assertTrue(reopened_auth.verify_audit_chain()['ok'])
        self.assertEqual(reopened_pilot._db.execute(
            'SELECT COUNT(*) FROM pilot_readings').fetchone()[0], 1)

        # cloud_server.run_cloud sets closing before HTTP shutdown/close and
        # closes the service once after HTTP close.
        events = []
        cloud_stop = threading.Event()

        class Component:
            def __init__(self, name):
                self.name = name

            def start(self):
                events.append(('start', self.name))

            def configure(self, *args):
                events.append(('configure', self.name))

        fake_service = SimpleNamespace(**{
            name: Component(name) for name in (
                'chief', 'live_agents', 'chief_monitor', 'monitor',
                'global_intelligence', 'hazard_intelligence', 'open_operations',
                'news_intelligence')})
        fake_service.closing = threading.Event()
        fake_service.handler = lambda: object()

        def fake_close():
            events.append(('service_close', fake_service.closing.is_set()))

        fake_service.close = fake_close

        class FakeServer:
            def __init__(self, address, handler):
                self.end = threading.Event()
                events.append(('bind', address))

            def serve_forever(self, **kwargs):
                events.append(('serve',))
                self.end.wait(2)

            def shutdown(self):
                events.append(('http_shutdown', fake_service.closing.is_set()))
                self.end.set()

            def server_close(self):
                events.append(('http_close', fake_service.closing.is_set()))

        def fake_worker(*args, stop_event=None, **kwargs):
            cloud_stop.set()
            stop_event.wait(1)
            return 0

        cloud_config = CloudConfig(
            'https://demo.example.com', 'x' * 40, str(self.root / 'cloud'),
            10000, False, 8, True)
        (self.root / 'cloud').mkdir(mode=0o700)
        self.assertEqual(
            run_cloud(cloud_config, cloud_stop,
                      lambda *a: fake_service, FakeServer, fake_worker), 0)
        self.assertTrue(fake_service.closing.is_set())
        names = [event[0] for event in events]
        self.assertIn('http_shutdown', names)
        self.assertIn('http_close', names)
        self.assertIn('service_close', names)
        self.assertLess(names.index('http_shutdown'), names.index('http_close'))
        self.assertLess(names.index('http_close'), names.index('service_close'))
        self.assertIn(('http_shutdown', True), events)
        self.assertIn(('http_close', True), events)
        self.assertEqual(events.count(('service_close', True)), 1)
        self.assertIs(GracefulHTTPServer.daemon_threads, False)


if __name__ == '__main__':
    unittest.main()
