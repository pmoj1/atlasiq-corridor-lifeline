"""A497 pilot HTTP method and content-type contract gate proof.

PILOT-GATE backend tests only; no production module, ``mining_server.py`` or
OpenAPI change was needed. Synthetic local SQLite + loopback HTTP fixtures in
temp dirs only; no real customer data, secrets, network, deployment, DNS,
provider calls, package installs, email or buyer contact. **NOT YET READY FOR
PILOTS** retained.

Audit first (read-only; coverage not duplicated):
- ``tests/test_pilot_route_auth_matrix.py`` (A469/A297): static 27-operation
  pilot inventory, anonymous/forged/cross-tenant auth matrix and no mutation
  for denied requests.
- ``tests/test_pilot_security_error_contract_gate.py`` (A474):
  security headers, structured error opt-in envelope and status mapping,
  including 405 on known routes (501 only on unknown routes).
- ``tests/test_pilot_http_error_contract.py`` (A61), ``test_backend_contract.
  py`` (unknown routes/trailing collection slash), ``test_pilot_openapi_
  contract_consistency.py`` (all documented operations live), and
  ``test_pilot_json_request_guards.py`` (A70 missing/wrong JSON content type
  on four JSON mutation routes plus malformed/primitive JSON).
- Existing handler contract: only ``do_GET``, ``do_POST`` and ``do_DELETE``
  exist (``test_pilot_openapi_route_inventory.py`` asserts no PUT/PATCH/
  OPTIONS/HEAD handlers). Unsupported verbs on known pilot routes use the
  fixed generic 405 ``Method not allowed`` shape with an exact ``Allow``
  header (A608); unknown routes keep the fixed generic 501 shape;
  supported-verb wrong routes use fixed 404 ``Not found`` (or reading lookup
  ``Reading not found`` for the collection slash branch). No redirect/alias
  for trailing slashes; anonymous calls are rejected before route matching.

New gate proof in this file:
- Wrong-method matrix across real pilot GET/POST/DELETE routes (cross-verb
  and unsupported verbs) returns the fixed 404/405 shape, no state change and
  no secret/path/body/cookie echo in bodies, headers or structured 4-field
  logs.
- Non-JSON content-type on every pilot JSON POST route (including nested
  invite/reset/status routes) returns fixed 400 ``Send a bounded JSON body``
  with no mutation; ``application/json; charset=utf-8`` remains accepted
  (media-type parser contract). JSON DELETE wrong content type is already
  covered by A70 ``test_pilot_json_request_guards.py``.
- Every documented pilot GET route returns 200 twice with byte-identical
  bodies under a frozen response/invite clock. Ordinary GET routes leave every
  SQLite/auth/pilot/audit/usage table, session and CSRF state unchanged; the
  two CSV export GETs preserve all domain tables and byte-identical CSV while
  appending only their documented one count-only export audit row and usage
  meter event/counter side effects per existing A167/A179/A190 contract.
- HEAD and OPTIONS (default and dev-CORS preflight/denial paths) never echo
  tenant site/query/header markers, never set cookies/redirects and never
  mutate data.
- Trailing-slash variants across all route families behave as unknown pilot
  paths per existing contract (anonymous 401, authenticated 404, fixed shape,
  no redirect/Location alias, no mutation).
"""
from contextlib import redirect_stderr
from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import re
import socket
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline import mining_server
from corridor_lifeline.mining_server import MiningService
from corridor_lifeline.runtime_config import parse_dev_origins

TOKEN = 'h' * 32
EMAIL_A = 'synthetic-a497-alpha@example.invalid'
EMAIL_B = 'synthetic-a497-bravo@example.invalid'
PASSWORD_A = 'synthetic-a497-alpha-password-1'
PASSWORD_B = 'synthetic-a497-bravo-password-2'
SITE_A = 'synthetic-a497-alpha-site'
SITE_B = 'synthetic-a497-bravo-site'
SECRET_SITE = 'SECRET-A497-SITE-71f3'
SECRET_QUERY = 'SECRET-A497-QUERY-71f3'
SECRET_BODY = 'SECRET-A497-BODY-71f3'
SECRET_HEADER = 'SECRET-A497-HEADER-71f3'
DEV_ORIGIN = 'http://localhost:5173'
HEX32_RE = re.compile(r'^[0-9a-f]{32}$')
LEAK_MARKERS = ('Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError')
BOUNDED_JSON_ERROR = 'Send a bounded JSON body'


class PilotHTTPMethodContractGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.now = datetime.now(timezone.utc).replace(microsecond=0)
        self.service = MiningService(self.tmp.name, TOKEN, auth_iterations=1000)
        self.addCleanup(self.service.close)
        self.server = __import__(
            'http.server', fromlist=['ThreadingHTTPServer']).ThreadingHTTPServer(
                ('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.host = self.base.split('//', 1)[1]
        self.tenant_a = self.service.auth.create_tenant(
            'Synthetic A497 Alpha Operator')
        self.tenant_b = self.service.auth.create_tenant(
            'Synthetic A497 Bravo Operator')
        self.service.auth.create_user(self.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        self.service.auth.create_user(self.tenant_b, EMAIL_B, PASSWORD_B, 'admin')
        self._seed_data()
        self.cookie_a = self._login(EMAIL_A, PASSWORD_A, self.tenant_a)
        self.cookie_b = self._login(EMAIL_B, PASSWORD_B, self.tenant_b)

    def _stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def _reading_body(self, site_id, measured_at, level=185000):
        return {
            'site_id': site_id,
            'measured_at': measured_at,
            'tank_capacity_l': 500000,
            'fuel_level_l': level,
            'burn_lph': 4200,
            'reserve_l': 50000,
        }

    def _seed_data(self):
        measured_a = self.now - timedelta(minutes=10)
        measured_b = self.now - timedelta(minutes=20)
        stored_a = self.service.pilot_store.insert_readings(
            self.tenant_a,
            [self._reading_body(SITE_A, measured_a.isoformat(), 185000)],
            actor=EMAIL_A, source='manual')
        stored_b = self.service.pilot_store.insert_readings(
            self.tenant_b,
            [self._reading_body(SITE_B, measured_b.isoformat(), 220000)],
            actor=EMAIL_B, source='manual')
        self.reading_a = stored_a[0]['reading']['id']
        self.reading_b = stored_b[0]['reading']['id']
        self.measured_a = measured_a.isoformat()
        feedback_a = self.service.feedback_store.create_feedback(
            self.tenant_a,
            {'category': 'bug', 'title': 'Synthetic A497 Alpha Feedback',
             'message': 'synthetic a497 alpha feedback body'},
            actor=EMAIL_A)
        feedback_b = self.service.feedback_store.create_feedback(
            self.tenant_b,
            {'category': 'feature', 'title': 'Synthetic A497 Bravo Feedback',
             'message': 'synthetic a497 bravo feedback body'},
            actor=EMAIL_B)
        self.feedback_a = feedback_a['id']
        self.feedback_b = feedback_b['id']
        alias_a = self.service._pilot_module_tenant_key(self.tenant_a)
        alias_b = self.service._pilot_module_tenant_key(self.tenant_b)
        self.alias_a = alias_a
        self.alias_b = alias_b
        self.invite_a = self.service.pilot_invites.create_invite(
            alias_a, role='member', actor=EMAIL_A,
            actor_role='admin')['invite']['invite_id']
        self.invite_b = self.service.pilot_invites.create_invite(
            alias_b, role='member', actor=EMAIL_B,
            actor_role='admin')['invite']['invite_id']

    def _request(self, method, path, *, body=None, raw=None, content_type=None,
                 cookie=None, headers=None, origin=True, csrf=True):
        req_headers = {'Host': self.host}
        if origin:
            req_headers['Origin'] = self.base
        if csrf:
            req_headers['X-AtlasIQ-Token'] = self.service.csrf
        if cookie:
            req_headers['Cookie'] = cookie
        data = None
        if raw is not None:
            data = raw
            if content_type is not None:
                req_headers['Content-Type'] = content_type
        elif body is not None:
            data = json.dumps(body).encode('utf-8')
            req_headers['Content-Type'] = content_type or 'application/json'
        req_headers.update(headers or {})
        request = Request(self.base + path, data=data, headers=req_headers,
                          method=method)
        try:
            response = urlopen(request, timeout=10)
        except HTTPError as exc:
            response = exc
        raw_body = response.read()
        ctype = response.headers.get('Content-Type') or ''
        if raw_body and 'json' in ctype:
            payload = json.loads(raw_body.decode('utf-8'))
        else:
            payload = raw_body
        return response.status, payload, response.headers, raw_body

    def _login(self, email, password, expected_tenant):
        status, payload, headers, _raw = self._request(
            'POST', '/api/pilot/login',
            body={'email': email, 'password': password}, cookie='')
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload['principal']['tenant_id'], expected_tenant)
        return headers['Set-Cookie'].split(';', 1)[0]

    def _secret_markers(self, extra=()):
        return (
            PASSWORD_A, PASSWORD_B, EMAIL_A, EMAIL_B,
            self.cookie_a.split('=', 1)[1],
            self.cookie_b.split('=', 1)[1],
            self.service.csrf, SECRET_SITE, SECRET_QUERY, SECRET_BODY,
            SECRET_HEADER, *extra,
        )

    def _assert_no_secret_leak(self, value, extra=()):
        text = value if isinstance(value, str) else json.dumps(
            value, sort_keys=True, default=str)
        for marker in self._secret_markers(extra) + LEAK_MARKERS:
            self.assertNotIn(marker, text)

    def _assert_fixed_error(self, response, *, status, error, request_id=None,
                            extra_secrets=(), allow=None):
        code, payload, headers, raw = response
        self.assertEqual(code, status, payload)
        self.assertIsInstance(payload, dict, payload)
        self.assertEqual(set(payload), {'error', 'request_id'}, payload)
        self.assertEqual(payload['error'], error)
        self.assertEqual(payload['request_id'], headers.get('X-Request-ID'))
        if request_id is None:
            self.assertRegex(payload['request_id'], HEX32_RE)
        else:
            self.assertEqual(payload['request_id'], request_id)
        self.assertEqual(headers.get('X-Content-Type-Options'), 'nosniff')
        self.assertEqual(headers.get('Cache-Control'), 'no-store')
        self.assertEqual(headers.get('Referrer-Policy'), 'no-referrer')
        self.assertEqual(headers.get('X-Frame-Options'), 'DENY')
        self.assertEqual(headers.get('Server'), 'AtlasIQ')
        self.assertTrue((headers.get('Content-Type') or '').startswith(
            'application/json'))
        self.assertNotIn('Set-Cookie', headers)
        if allow is None:
            self.assertNotIn('Allow', headers)
        else:
            self.assertEqual(headers.get('Allow'), allow)
        self.assertNotIn('Location', headers)
        self.assertNotIn('Access-Control-Allow-Origin', headers)
        self.assertLess(len(raw), 1024)
        self._assert_no_secret_leak(
            raw.decode('utf-8', errors='replace'), extra_secrets)
        self._assert_no_secret_leak(payload, extra_secrets)
        return payload, headers

    def _assert_logs_safe(self, raw_log, expected):
        lines = [line for line in raw_log.splitlines() if line.strip()]
        self.assertEqual(len(lines), len(expected), raw_log)
        for line, (status, route) in zip(lines, expected):
            record = json.loads(line)
            self.assertEqual(set(record), {
                'request_id', 'route', 'status', 'error_class'})
            self.assertEqual(record['status'], status)
            self.assertEqual(record['route'], route)
            self.assertRegex(record['request_id'], HEX32_RE)
            self.assertIsInstance(record['error_class'], str)
            self.assertTrue(record['error_class'])
            self._assert_no_secret_leak(record)

    def _sqlite_snapshot(self):
        result = {}
        for path in sorted(Path(self.tmp.name).glob('*.sqlite3')):
            connection = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
            try:
                tables = [row[0] for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' "
                    'ORDER BY name')]
                data = {}
                for table in tables:
                    if table == 'sqlite_sequence':
                        continue  # SQLite AUTOINCREMENT bookkeeping, not data
                    data[table] = connection.execute(
                        f'SELECT * FROM "{table}" ORDER BY rowid').fetchall()
            finally:
                connection.close()
            result[path.name] = data
        return result

    def _state_snapshot(self):
        return {
            'databases': self._sqlite_snapshot(),
            'csrf': self.service.csrf,
            'demo_sessions': sorted(self.service.sessions.items()),
        }

    @staticmethod
    def _changed_tables(before, after):
        changed = set()
        for db_name in set(before['databases']) | set(after['databases']):
            before_tables = before['databases'].get(db_name, {})
            after_tables = after['databases'].get(db_name, {})
            for table in set(before_tables) | set(after_tables):
                if before_tables.get(table) != after_tables.get(table):
                    changed.add((db_name, table))
        if before['csrf'] != after['csrf'] or before['demo_sessions'] != after['demo_sessions']:
            changed.add(('__state__', 'csrf_or_sessions'))
        return changed

    @staticmethod
    def _new_rows(before, after, db_name, table):
        old = before['databases'][db_name][table]
        new = after['databases'][db_name][table]
        return new[len(old):]

    def _raw_http(self, method, path, *, headers=None, body=b''):
        request_headers = {'Host': self.host, 'Connection': 'close'}
        request_headers.update(headers or {})
        if body and 'Content-Length' not in request_headers:
            request_headers['Content-Length'] = str(len(body))
        lines = [f'{method} {path} HTTP/1.1']
        lines.extend(f'{key}: {value}' for key, value in request_headers.items())
        raw_request = ('\r\n'.join(lines) + '\r\n\r\n').encode('latin-1') + body
        sock = socket.create_connection(
            ('127.0.0.1', self.server.server_port), timeout=5)
        chunks = []
        try:
            sock.sendall(raw_request)
            while True:
                try:
                    chunk = sock.recv(65536)
                except socket.timeout:
                    break
                if not chunk:
                    break
                chunks.append(chunk)
        finally:
            sock.close()
        raw = b''.join(chunks)
        head, _sep, raw_body = raw.partition(b'\r\n\r\n')
        header_lines = head.decode('latin-1').split('\r\n')
        status = int(header_lines[0].split()[1])
        parsed_headers = {}
        for line in header_lines[1:]:
            if ':' in line:
                key, value = line.split(':', 1)
                parsed_headers[key.strip().lower()] = value.strip()
        return status, parsed_headers, raw_body, raw

    # ---- wrong method contract -----------------------------------------
    def test_wrong_method_matrix_fixed_shape_no_mutation_no_secret_leak(self):
        before = self._state_snapshot()
        cases = (
            # Supported-verb cross-method requests hit fixed generic 404.
            ('GET', f'/api/pilot/login?token={SECRET_QUERY}', None, 404,
             'Not found', '/api/pilot/login'),
            ('POST', f'/api/pilot/session?token={SECRET_QUERY}',
             {'payload': SECRET_BODY}, 404, 'Not found', '/api/pilot/session'),
            ('POST', f'/api/pilot/sites/{SECRET_SITE}/runway?token={SECRET_QUERY}',
             {'payload': SECRET_BODY}, 404, 'Not found',
             '/api/pilot/sites/{site_id}/runway'),
            ('POST', f'/api/pilot/sites/{SECRET_SITE}/readings?token={SECRET_QUERY}',
             {'confirm': SECRET_SITE, 'payload': SECRET_BODY}, 404,
             'Not found', '/api/pilot/sites/{site_id}/readings'),
            ('GET', f'/api/pilot/invites/{self.invite_a}/resend?token={SECRET_QUERY}',
             None, 404, 'Not found',
             '/api/pilot/invites/{invite_id}/resend'),
            ('DELETE', f'/api/pilot/session?token={SECRET_QUERY}', None, 404,
             'Not found', '/api/pilot/session'),
            ('DELETE', f'/api/pilot/readings?token={SECRET_QUERY}', None, 404,
             'Not found', '/api/pilot/readings'),
            ('GET', f'/api/pilot/sites/{SECRET_SITE}/readings?token={SECRET_QUERY}',
             None, 404, 'Not found', '/api/pilot/sites/{site_id}/readings'),
            # Unsupported verbs on known routes: fixed 405 + exact Allow (A608).
            ('PUT', f'/api/pilot/session?token={SECRET_QUERY}', None, 405,
             'Method not allowed', '/api/pilot/session'),
            ('PATCH', f'/api/pilot/readings?token={SECRET_QUERY}', None, 405,
             'Method not allowed', '/api/pilot/readings'),
            ('TRACE', f'/api/pilot/invites/{self.invite_a}/resend?token={SECRET_QUERY}',
             None, 405, 'Method not allowed',
             '/api/pilot/invites/{invite_id}/resend'),
            ('PUT', f'/api/pilot/sites/{SECRET_SITE}/runway?token={SECRET_QUERY}',
             None, 405, 'Method not allowed',
             '/api/pilot/sites/{site_id}/runway'),
            ('PATCH', f'/api/pilot/invites/{self.invite_a}/revoke?token={SECRET_QUERY}',
             None, 405, 'Method not allowed',
             '/api/pilot/invites/{invite_id}/revoke'),
        )
        allow_by_route = {
            '/api/pilot/session': 'GET',
            '/api/pilot/readings': 'GET, POST',
            '/api/pilot/invites/{invite_id}/resend': 'POST',
            '/api/pilot/sites/{site_id}/runway': 'GET',
            '/api/pilot/invites/{invite_id}/revoke': 'POST',
        }
        for method, path, body, status, error, route in cases:
            with self.subTest(method=method, path=path):
                output = io.StringIO()
                with redirect_stderr(output):
                    response = self._request(
                        method, path, body=body, cookie=self.cookie_a)
                self._assert_fixed_error(
                    response, status=status, error=error,
                    extra_secrets=(SECRET_SITE, SECRET_QUERY, SECRET_BODY),
                    allow=allow_by_route[route] if status == 405 else None)
                self._assert_logs_safe(output.getvalue(), [(status, route)])
        self.assertEqual(self._state_snapshot(), before)
        # Owner session and seeded data remain usable after all rejected verbs.
        status, payload, _headers, _raw = self._request(
            'GET', '/api/pilot/session', cookie=self.cookie_a)
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload['principal']['tenant_id'], self.tenant_a)
        self.assertEqual(len(self.service.pilot_store.export_readings(
            self.tenant_a, SITE_A)), 1)

    # ---- content-type contract -----------------------------------------
    def test_non_json_content_type_rejected_fixed_shape_all_json_routes(self):
        before = self._state_snapshot()
        routes = (
            ('login', 'POST', '/api/pilot/login', '',
             {'email': EMAIL_A, 'password': PASSWORD_A}, '/api/pilot/login'),
            ('logout', 'POST', '/api/pilot/logout', self.cookie_a,
             {'pad': SECRET_BODY}, '/api/pilot/logout'),
            ('reading', 'POST', '/api/pilot/readings', self.cookie_a,
             self._reading_body(SECRET_SITE, self.measured_a),
             '/api/pilot/readings'),
            ('feedback', 'POST', '/api/pilot/feedback', self.cookie_a,
             {'category': 'bug', 'title': 'Synthetic A497 rejected',
              'message': SECRET_BODY}, '/api/pilot/feedback'),
            ('feedback_status', 'POST', '/api/pilot/feedback/status',
             self.cookie_a,
             {'feedback_id': self.feedback_a, 'status': 'triaged'},
             '/api/pilot/feedback/status'),
            ('invite', 'POST', '/api/pilot/invites', self.cookie_a,
             {'role': 'member'}, '/api/pilot/invites'),
            ('invite_resend', 'POST',
             f'/api/pilot/invites/{self.invite_a}/resend', self.cookie_a,
             {'pad': SECRET_BODY},
             '/api/pilot/invites/{invite_id}/resend'),
            ('invite_revoke', 'POST',
             f'/api/pilot/invites/{self.invite_a}/revoke', self.cookie_a,
             {'pad': SECRET_BODY},
             '/api/pilot/invites/{invite_id}/revoke'),
            ('password_reset', 'POST', '/api/pilot/password-resets',
             self.cookie_a, {'account_label': SECRET_BODY},
             '/api/pilot/password-resets'),
            ('password_consume', 'POST',
             '/api/pilot/password-resets/consume', self.cookie_a,
             {'reset_token': SECRET_BODY},
             '/api/pilot/password-resets/consume'),
        )
        content_types = (
            'text/plain',
            'application/x-www-form-urlencoded',
            'multipart/form-data; boundary=----a497',
            'application/vnd.atlasiq+json',
        )
        expected_logs = []
        output = io.StringIO()
        with redirect_stderr(output):
            for name, method, path, cookie, body, route in routes:
                raw = json.dumps(body).encode('utf-8')
                for content_type in content_types:
                    with self.subTest(route=name, content_type=content_type):
                        response = self._request(
                            method, path, raw=raw, content_type=content_type,
                            cookie=cookie)
                        self._assert_fixed_error(
                            response, status=400, error=BOUNDED_JSON_ERROR,
                            extra_secrets=(SECRET_BODY,))
                        expected_logs.append((400, route))
        self._assert_logs_safe(output.getvalue(), expected_logs)
        self.assertEqual(self._state_snapshot(), before)
        # Rejected logout did not revoke the session; rejected reading add did
        # not create data; rejected login created no extra session.
        status, session, _headers, _raw = self._request(
            'GET', '/api/pilot/session', cookie=self.cookie_a)
        self.assertEqual(status, 200, session)
        self.assertEqual(session['principal']['tenant_id'], self.tenant_a)
        self.assertEqual(len(self.service.pilot_store.export_readings(
            self.tenant_a, SITE_A)), 1)
        self.assertEqual(self.service.feedback_store.get_feedback(
            self.tenant_a, self.feedback_a)['status'], 'new')
        self.assertEqual(len(self.service.feedback_store.list_feedback(
            self.tenant_b, limit=500)), 1)
        self.assertEqual(len(self.service.pilot_invites.list_invites(
            self.alias_b)['items']), 1)
        # Media-type params remain accepted by the existing JSON parser.
        status, payload, headers, _raw = self._request(
            'POST', '/api/pilot/feedback',
            body={'category': 'feature', 'title': 'Synthetic A497 charset',
                  'message': 'synthetic charset control'},
            content_type='application/json; charset=utf-8',
            cookie=self.cookie_a)
        self.assertEqual(status, 201, payload)
        self.assertEqual(payload['feedback']['tenant_id'], self.tenant_a)
        self.assertNotIn('Set-Cookie', headers)

    # ---- GET read-only contract ----------------------------------------
    def test_get_routes_repeat_identical_and_do_not_mutate_state(self):
        frozen_now = self.now
        request_cookie = self.cookie_a

        class FrozenDateTime(datetime):
            @classmethod
            def now(cls, tz=None):
                return cls.fromtimestamp(frozen_now.timestamp(), tz)

        routes = (
            ('csrf', '/api/pilot/csrf', ''),
            ('session', '/api/pilot/session', request_cookie),
            ('sites', '/api/pilot/sites', request_cookie),
            ('site_runway', f'/api/pilot/sites/{SITE_A}/runway', request_cookie),
            ('site_export', f'/api/pilot/sites/{SITE_A}/export.csv',
             request_cookie),
            ('readings', '/api/pilot/readings', request_cookie),
            ('reading', f'/api/pilot/readings/{self.reading_a}', request_cookie),
            ('export', '/api/pilot/export.csv', request_cookie),
            ('audit', '/api/pilot/audit', request_cookie),
            ('feedback', '/api/pilot/feedback', request_cookie),
            ('feedback_summary', '/api/pilot/feedback/summary', request_cookie),
            ('invites', '/api/pilot/invites', request_cookie),
            ('corridors', '/api/pilot/corridors', request_cookie),
            ('weather', '/api/pilot/weather', request_cookie),
            ('hazards', '/api/pilot/hazards', request_cookie),
        )
        self.assertEqual(len(routes), 15)
        export_routes = {'site_export', 'export'}
        allowed_export_changes = {
            ('pilot.sqlite3', 'pilot_audit'),
            ('pilot.sqlite3', 'pilot_usage_counters'),
            ('pilot.sqlite3', 'pilot_usage_events'),
        }
        original_invite_clock = self.service.pilot_invites._now
        self.service.pilot_invites._now = lambda: frozen_now.timestamp()
        try:
            with patch.object(mining_server, 'datetime', FrozenDateTime):
                for name, path, cookie in routes:
                    with self.subTest(route=name, path=path):
                        before = self._state_snapshot()
                        output = io.StringIO()
                        with redirect_stderr(output):
                            first = self._request('GET', path, cookie=cookie)
                            after_first = self._state_snapshot()
                            second = self._request('GET', path, cookie=cookie)
                            after_second = self._state_snapshot()
                        self.assertEqual(output.getvalue(), '')
                        self.assertEqual(first[0], 200, first[1])
                        self.assertEqual(second[0], 200, second[1])
                        self.assertNotIn('Set-Cookie', first[2])
                        self.assertNotIn('Set-Cookie', second[2])
                        self.assertEqual(
                            first[2].get('Content-Type'),
                            second[2].get('Content-Type'))
                        self.assertEqual(first[3], second[3],
                                         f'{name} repeated GET body changed')
                        if name not in export_routes:
                            # Every ordinary GET is fully read-only, including
                            # audit/usage tables, sessions, CSRF and demo state.
                            self.assertEqual(after_first, before,
                                             f'{name} first GET mutated state')
                            self.assertEqual(after_second, before,
                                             f'{name} second GET mutated state')
                        else:
                            # Existing documented contract: successful CSV
                            # export appends one count-only export audit row
                            # and usage-meter events/counters; no tenant
                            # readings/feedback/invites/auth/session row or
                            # any other table may change.
                            self.assertEqual(
                                self._changed_tables(before, after_first),
                                allowed_export_changes, name)
                            self.assertEqual(
                                self._changed_tables(after_first, after_second),
                                allowed_export_changes, name)
                            action = ('data_export_all'
                                      if name == 'export' else 'data_export')
                            for old_state, new_state in (
                                    (before, after_first),
                                    (after_first, after_second)):
                                audit_rows = self._new_rows(
                                    old_state, new_state, 'pilot.sqlite3',
                                    'pilot_audit')
                                self.assertEqual(len(audit_rows), 1)
                                audit_row = self.service.pilot_store.list_audit(
                                    self.tenant_a, limit=500)[0]
                                self.assertEqual(audit_row['action'], action)
                                self.assertEqual(audit_row['tenant_id'],
                                                 self.tenant_a)
                                self.assertEqual(audit_row['actor'], EMAIL_A)
                                self.assertEqual(
                                    audit_row['detail']['format'], 'csv')
                                self.assertEqual(
                                    audit_row['detail']['row_count'], 1)
                                usage_rows = self._new_rows(
                                    old_state, new_state, 'pilot.sqlite3',
                                    'pilot_usage_events')
                                self.assertEqual(len(usage_rows), 2)
                                self.assertEqual(
                                    sorted(row[2] for row in usage_rows),
                                    ['api_calls', 'exports'])
                            self.assertEqual(
                                self._new_rows(before, after_first,
                                               'pilot.sqlite3',
                                               'pilot_audit')[0][0] + 1,
                                self._new_rows(after_first, after_second,
                                               'pilot.sqlite3',
                                               'pilot_audit')[0][0])
        finally:
            self.service.pilot_invites._now = original_invite_clock

    # ---- HEAD / OPTIONS privacy ----------------------------------------
    def test_head_and_options_do_not_leak_tenant_data_or_mutate(self):
        before = self._state_snapshot()
        secret_path = (f'/api/pilot/sites/{SECRET_SITE}/runway'
                       f'?token={SECRET_QUERY}')
        unsafe_request_id = f'{SECRET_HEADER} unsafe request id value'
        default_headers = {
            'Cookie': self.cookie_a,
            'X-Request-ID': unsafe_request_id,
            'Origin': self.base,
        }
        raw_log = io.StringIO()
        error_count = 0
        with redirect_stderr(raw_log):
            for method, path, allow in (
                    ('HEAD', '/api/pilot/session', 'GET'),
                    ('HEAD', secret_path, 'GET'),
                    ('HEAD', f'/api/pilot/readings/{self.reading_a}', 'GET'),
                    ('OPTIONS', '/api/pilot/session', 'GET'),
                    ('OPTIONS', secret_path, 'GET'),
                    ('OPTIONS', f'/api/pilot/invites/{self.invite_a}/resend',
                     'POST')):
                with self.subTest(method=method, path=path):
                    status, headers, body, raw = self._raw_http(
                        method, path, headers=default_headers)
                    # Known routes, no dev CORS: exact 405 + Allow (A608).
                    self.assertEqual(status, 405, raw[:200])
                    self.assertEqual(headers.get('allow'), allow)
                    error_count += 1
                    self.assertRegex(headers.get('x-request-id', ''), HEX32_RE)
                    self.assertNotEqual(headers.get('x-request-id'),
                                        unsafe_request_id)
                    self.assertNotIn(SECRET_HEADER,
                                     headers.get('x-request-id', ''))
                    self.assertNotIn('set-cookie', headers)
                    self.assertNotIn('location', headers)
                    self.assertEqual(headers.get('x-content-type-options'),
                                     'nosniff')
                    self.assertNotIn('access-control-allow-origin', headers)
                    text = raw.decode('utf-8', errors='replace')
                    self._assert_no_secret_leak(text)
                    if body:
                        payload = json.loads(body.decode('utf-8'))
                        self.assertEqual(set(payload), {'error', 'request_id'})
                        self.assertEqual(payload['request_id'],
                                         headers.get('x-request-id'))
                        self.assertEqual(payload['error'],
                                         'Method not allowed')
                    else:
                        self.assertEqual(status, 405)

            # Explicit dev CORS is opt-in: allowed preflight has empty 204 and
            # denied preflight is fixed 403; neither echoes tenant markers.
            self.service.cors_dev_origins = parse_dev_origins(DEV_ORIGIN)
            preflight_headers = {
                'Origin': DEV_ORIGIN,
                'Cookie': self.cookie_a,
                'X-Request-ID': unsafe_request_id,
                'Access-Control-Request-Method': 'GET',
                'Access-Control-Request-Headers': 'content-type, x-atlasiq-token',
            }
            status, headers, body, raw = self._raw_http(
                'OPTIONS', secret_path, headers=preflight_headers)
            self.assertEqual(status, 204)
            self.assertEqual(body, b'')
            self.assertEqual(headers.get('access-control-allow-origin'),
                             DEV_ORIGIN)
            self.assertEqual(headers.get('access-control-allow-methods'),
                             'GET, POST, DELETE')
            self.assertEqual(headers.get('content-length'), '0')
            self.assertRegex(headers.get('x-request-id', ''), HEX32_RE)
            self.assertNotEqual(headers.get('x-request-id'),
                                unsafe_request_id)
            self.assertNotIn(SECRET_HEADER,
                             headers.get('x-request-id', ''))
            self.assertNotIn('set-cookie', headers)
            self._assert_no_secret_leak(raw.decode('utf-8', errors='replace'))

            denied_cases = (
                ({'Origin': 'https://evil.test',
                  'Access-Control-Request-Method': 'GET'},
                 'CORS origin not allowed'),
                ({'Origin': DEV_ORIGIN,
                  'Access-Control-Request-Method': 'PUT'},
                 'CORS method not allowed'),
                ({'Origin': DEV_ORIGIN,
                  'Access-Control-Request-Method': 'POST',
                  'Access-Control-Request-Headers':
                      f'authorization, X-Request-ID, {SECRET_HEADER}'},
                 'CORS header not allowed'),
            )
            for extra_headers, error in denied_cases:
                with self.subTest(denied=error, headers=extra_headers):
                    headers_in = {
                        'Cookie': self.cookie_a,
                        'X-Request-ID': unsafe_request_id,
                        **extra_headers,
                    }
                    status, headers, body, raw = self._raw_http(
                        'OPTIONS', secret_path, headers=headers_in)
                    error_count += 1
                    self.assertEqual(status, 403)
                    self.assertTrue((headers.get('content-type') or '').startswith(
                        'application/json'))
                    payload = json.loads(body.decode('utf-8'))
                    self.assertEqual(set(payload), {'error', 'request_id'})
                    self.assertEqual(payload['error'], error)
                    self.assertEqual(payload['request_id'],
                                     headers.get('x-request-id'))
                    self.assertRegex(headers.get('x-request-id', ''), HEX32_RE)
                    self.assertNotEqual(headers.get('x-request-id'),
                                        unsafe_request_id)
                    self.assertNotIn(SECRET_HEADER,
                                     headers.get('x-request-id', ''))
                    self.assertNotIn('set-cookie', headers)
                    self.assertNotIn('location', headers)
                    self._assert_no_secret_leak(
                        raw.decode('utf-8', errors='replace'))
        log_lines = [line for line in raw_log.getvalue().splitlines()
                     if line.strip()]
        self.assertEqual(len(log_lines), error_count)
        for line in log_lines:
            record = json.loads(line)
            self.assertEqual(set(record), {
                'request_id', 'route', 'status', 'error_class'})
            self.assertRegex(record['request_id'], HEX32_RE)
            self._assert_no_secret_leak(record)
        self.assertEqual(self._state_snapshot(), before)

    # ---- trailing slash contract ---------------------------------------
    def test_trailing_slash_variants_are_unknown_routes_no_alias_no_mutation(self):
        before = self._state_snapshot()
        cases = (
            ('GET', '/api/pilot/session/', None, self.cookie_a, 404,
             'Not found', '/api/pilot/{unmatched}'),
            ('GET', '/api/pilot/readings/', None, self.cookie_a, 404,
             'Reading not found', '/api/pilot/readings/{unmatched}'),
            ('GET', '/api/pilot/sites/', None, self.cookie_a, 404,
             'Not found', '/api/pilot/sites/{unmatched}'),
            ('GET', '/api/pilot/export.csv/', None, self.cookie_a, 404,
             'Not found', '/api/pilot/{unmatched}'),
            ('GET', f'/api/pilot/sites/{SITE_A}/runway/', None, self.cookie_a,
             404, 'Not found', '/api/pilot/sites/{site_id}/{unmatched}'),
            ('GET', f'/api/pilot/readings/{self.reading_a}/', None,
             self.cookie_a, 404, 'Reading not found',
             '/api/pilot/readings/{unmatched}'),
            ('GET', '/api/pilot/csrf/', None, '', 401,
             'Sign in with a pilot account to continue.',
             '/api/pilot/{unmatched}'),
            ('GET', '/api/pilot/csrf/', None, self.cookie_a, 404,
             'Not found', '/api/pilot/{unmatched}'),
            ('POST', '/api/pilot/login/', {'email': EMAIL_A,
                                           'password': PASSWORD_A}, '', 401,
             'Sign in with a pilot account to continue.',
             '/api/pilot/{unmatched}'),
            ('POST', '/api/pilot/logout/', {}, self.cookie_a, 404,
             'Not found', '/api/pilot/{unmatched}'),
            ('POST', '/api/pilot/readings/',
             self._reading_body(SECRET_SITE, self.measured_a), self.cookie_a,
             404, 'Not found', '/api/pilot/readings/{unmatched}'),
            ('POST', '/api/pilot/invites/', {'role': 'member'},
             self.cookie_a, 404, 'Not found',
             '/api/pilot/invites/{unmatched}'),
            ('POST', f'/api/pilot/invites/{self.invite_a}/resend/', {},
             self.cookie_a, 404, 'Not found',
             '/api/pilot/invites/{unmatched}'),
            ('POST', '/api/pilot/feedback/status/',
             {'feedback_id': self.feedback_a, 'status': 'triaged'},
             self.cookie_a, 404, 'Not found', '/api/pilot/{unmatched}'),
            ('POST', '/api/pilot/password-resets/',
             {'account_label': SECRET_BODY}, self.cookie_a, 404,
             'Not found', '/api/pilot/{unmatched}'),
            ('POST', '/api/pilot/password-resets/consume/',
             {'reset_token': SECRET_BODY}, self.cookie_a, 404,
             'Not found', '/api/pilot/{unmatched}'),
            ('DELETE', f'/api/pilot/sites/{SITE_A}/readings/', None,
             self.cookie_a, 404, 'Not found',
             '/api/pilot/sites/{site_id}/{unmatched}'),
            ('DELETE', '/api/pilot/readings/', None, self.cookie_a, 404,
             'Not found', '/api/pilot/readings/{unmatched}'),
        )
        for method, path, body, cookie, status, error, route in cases:
            with self.subTest(method=method, path=path, cookie=bool(cookie)):
                output = io.StringIO()
                with redirect_stderr(output):
                    response = self._request(
                        method, path, body=body, cookie=cookie)
                self._assert_fixed_error(
                    response, status=status, error=error,
                    extra_secrets=(SECRET_SITE, SECRET_BODY))
                self._assert_logs_safe(output.getvalue(), [(status, route)])
        self.assertEqual(self._state_snapshot(), before)
        status, payload, _headers, _raw = self._request(
            'GET', '/api/pilot/session', cookie=self.cookie_a)
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload['principal']['tenant_id'], self.tenant_a)


if __name__ == '__main__':
    unittest.main()
