"""A82: pilot OpenAPI full route-inventory and auth/CSRF parity proof.

Synthetic temp SQLite + loopback only. Audits `docs/api/pilot-openapi.json`
against the actual `/api/pilot/*` branches in `mining_server.py` Handler:
- every implemented pilot route+method is documented and every documented
  pilot route+method is implemented (no undocumented pilot mutation route);
- route-level cookieAuth/csrfHeader security declarations match live behavior
  for every documented pilot operation, including public CSRF bootstrap and
  no-cookie login/logout.
Stdlib-only local test; no network beyond loopback.
"""
import ast
import json
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline import fuel_ingestion
from corridor_lifeline.mining_server import MiningService

ROOT = Path(__file__).resolve().parents[1]
SPEC_PATH = ROOT / 'docs' / 'api' / 'pilot-openapi.json'
SERVER_PATH = ROOT / 'corridor_lifeline' / 'mining_server.py'
TOKEN = 'r' * 32
PASSWORD = 'synthetic-review-password-1'
EMAIL = 'synthetic.review@example.invalid'


def handler_class_ast():
    tree = ast.parse(SERVER_PATH.read_text(encoding='utf-8'))
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == 'Handler':
            return node
    raise AssertionError('mining_server Handler class not found')


def method_string_literals(handler, name):
    for node in handler.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return {item.value for item in ast.walk(node)
                    if isinstance(item, ast.Constant) and isinstance(item.value, str)
                    and item.value.startswith('/api/pilot')}
    raise AssertionError(f'Handler.{name} not found')


class PilotOpenApiRouteInventoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spec = json.loads(SPEC_PATH.read_text(encoding='utf-8'))
        cls.server_source = SERVER_PATH.read_text(encoding='utf-8')
        cls.handler = handler_class_ast()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.service = MiningService(self.tmp.name, TOKEN, auth_iterations=1000)
        self.addCleanup(self.service.close)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.tenant = self.service.auth.create_tenant('Synthetic Route Reviewer')
        self.service.auth.create_user(self.tenant, EMAIL, PASSWORD, 'admin')
        now = datetime.now(timezone.utc) - timedelta(minutes=10)
        self.measured_at = now.isoformat()
        stored = self.service.pilot_store.insert_readings(
            self.tenant,
            [{'site_id': 'site-a', 'measured_at': self.measured_at,
              'tank_capacity_l': 500000, 'fuel_level_l': 185000,
              'burn_lph': 4200, 'reserve_l': 50000}],
            actor=EMAIL, source='manual')
        self.reading_id = stored[0]['reading']['id']
        self.cookie = self.login()

    def _stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def request(self, method, path, body=None, raw=None, content_type='application/json',
                cookie='', csrf=True, origin=True):
        headers = {'Host': self.base.split('//', 1)[1]}
        if origin:
            headers['Origin'] = self.base
        if csrf:
            headers['X-AtlasIQ-Token'] = self.service.csrf
        if cookie:
            headers['Cookie'] = cookie
        data = None
        if raw is not None:
            data = raw
            if content_type:
                headers['Content-Type'] = content_type
        elif body is not None:
            data = json.dumps(body).encode()
            if content_type:
                headers['Content-Type'] = content_type
        elif method in ('POST', 'DELETE'):
            data = b''
        req = Request(self.base + path, data=data, headers=headers, method=method)
        try:
            resp = urlopen(req, timeout=5)
        except HTTPError as exc:
            resp = exc
        raw_resp = resp.read()
        if 'json' in (resp.headers.get('Content-Type') or ''):
            payload = json.loads(raw_resp)
        else:
            payload = raw_resp
        return resp.status, payload, resp.headers

    def login(self):
        status, payload, headers = self.request(
            'POST', '/api/pilot/login', {'email': EMAIL, 'password': PASSWORD}, cookie='')
        self.assertEqual(status, 200, payload)
        return headers['Set-Cookie'].split(';', 1)[0]

    def documented_pilot_operations(self):
        ops = {}
        for path, item in self.spec['paths'].items():
            if not path.startswith('/api/pilot/'):
                continue
            for method, operation in item.items():
                if method in ('get', 'post', 'put', 'patch', 'delete', 'head', 'options'):
                    ops[(method, path)] = operation
        return ops

    def test_static_handler_inventory_matches_documented_pilot_routes(self):
        handler = self.handler
        implemented_verbs = {node.name for node in handler.body
                             if isinstance(node, ast.FunctionDef) and node.name.startswith('do_')}
        self.assertEqual(implemented_verbs, {'do_GET', 'do_POST', 'do_DELETE'})
        self.assertFalse(any(name in implemented_verbs
                             for name in ('do_PUT', 'do_PATCH', 'do_OPTIONS', 'do_HEAD')))

        get_handler = method_string_literals(handler, '_handle_get')
        pilot_get = method_string_literals(handler, 'pilot_get')
        post_handler = method_string_literals(handler, '_handle_post')
        delete_handler = method_string_literals(handler, 'do_DELETE')
        self.assertEqual(get_handler, {'/api/pilot/csrf', '/api/pilot/'})
        self.assertEqual(pilot_get, {
            '/api/pilot/session', '/api/pilot/sites', '/api/pilot/feedback',
            '/api/pilot/feedback/summary', '/api/pilot/readings',
            '/api/pilot/readings/', '/api/pilot/audit', '/api/pilot/export.csv',
            '/api/pilot/corridors', '/api/pilot/weather', '/api/pilot/hazards',
            '/api/pilot/sites/', '/api/pilot/invites', '/api/pilot/agents',
            '/api/pilot/operator-summary',
        })
        self.assertEqual(post_handler, {
            '/api/pilot/login', '/api/pilot/logout', '/api/pilot/readings',
            '/api/pilot/feedback', '/api/pilot/feedback/status',
            '/api/pilot/readings/import', '/api/pilot/invites',
            '/api/pilot/invites/', '/api/pilot/password-resets',
            '/api/pilot/password-resets/consume', '/api/pilot/',
        })
        self.assertEqual(delete_handler, {'/api/pilot/', '/api/pilot/sites/'})

        # No other Handler method hides an additional /api/pilot path literal.
        for node in handler.body:
            if not isinstance(node, ast.FunctionDef):
                continue
            literals = {item.value for item in ast.walk(node)
                        if isinstance(item, ast.Constant) and isinstance(item.value, str)
                        and item.value.startswith('/api/pilot')}
            if node.name not in ('_handle_get', 'pilot_get', '_handle_post', 'do_DELETE'):
                self.assertEqual(literals, set(), node.name)

        # Derive the server pilot operation inventory from those handler literals
        # plus the explicit suffix guards in pilot_get/do_DELETE.
        self.assertIn("parts[1] in ('runway', 'export.csv')", self.server_source)
        self.assertIn("parts[1] != 'readings'", self.server_source)
        self.assertIn("rest[1] not in ('resend', 'revoke')", self.server_source)
        derived = set()
        for literal in get_handler | pilot_get:
            if literal in ('/api/pilot/',):
                continue
            if literal == '/api/pilot/readings/':
                derived.add(('get', '/api/pilot/readings/{reading_id}'))
            elif literal == '/api/pilot/sites/':
                derived.add(('get', '/api/pilot/sites/{site_id}/runway'))
                derived.add(('get', '/api/pilot/sites/{site_id}/export.csv'))
            elif literal.endswith('/'):
                raise AssertionError(f'unhandled GET prefix literal: {literal}')
            else:
                derived.add(('get', literal))
        for literal in post_handler:
            if literal == '/api/pilot/':
                continue
            if literal == '/api/pilot/invites/':
                derived.add(('post', '/api/pilot/invites/{invite_id}/resend'))
                derived.add(('post', '/api/pilot/invites/{invite_id}/revoke'))
                continue
            if literal.endswith('/'):
                raise AssertionError(f'unhandled POST prefix literal: {literal}')
            derived.add(('post', literal))
        self.assertIn('/api/pilot/sites/', delete_handler)
        derived.add(('delete', '/api/pilot/sites/{site_id}/readings'))

        documented = self.documented_pilot_operations()
        self.assertEqual(derived, set(documented))
        self.assertEqual(len(documented), 29)
        self.assertEqual(len({path for _method, path in documented}), 26)
        # Only GET/POST/DELETE pilots are documented, consistent with Handler verbs.
        self.assertEqual({method for method, _path in documented}, {'get', 'post', 'delete'})
        # Undocumented mutations on documented paths are not implemented routes.
        for method, path in (('POST', '/api/pilot/session'),
                             ('POST', '/api/pilot/sites/site-a/readings'),
                             ('POST', '/api/pilot/admin/users'),
                             ('DELETE', '/api/pilot/sites/site-a/runway'),
                             ('DELETE', '/api/pilot/readings')):
            self.assertNotIn((method.lower(), path), documented)

    def test_live_auth_csrf_behaviour_matches_documented_security_per_route(self):
        documented = self.documented_pilot_operations()
        now = datetime.now(timezone.utc) - timedelta(minutes=5)
        csv_text = (','.join(fuel_ingestion.TEMPLATE_HEADER) + '\n'
                    + f'site-review-import,{now.isoformat()},500000,185000,4200,50000,,,\n')
        valid_manual = {
            'site_id': 'site-review-readings', 'measured_at': now.isoformat(),
            'tank_capacity_l': 500000, 'fuel_level_l': 185000,
            'burn_lph': 4200, 'reserve_l': 50000,
        }
        # Pre-create pending invite/reset records so authenticated probes hit
        # their real success paths without relying on probe ordering.
        resend_id = self.service.pilot_invites.create_invite(
            self.tenant, role='member', actor=EMAIL, actor_role='admin'
        )['invite']['invite_id']
        revoke_id = self.service.pilot_invites.create_invite(
            self.tenant, role='member', actor=EMAIL, actor_role='admin'
        )['invite']['invite_id']
        consume_token = self.service.pilot_password_resets.request_reset(
            self.tenant, account_label='Synthetic Route Consume Account',
            actor=EMAIL)['reset_token']
        # Per-operation concrete request used to prove auth gates pass when valid.
        probes = {
            ('get', '/api/pilot/csrf'): ('/api/pilot/csrf', {}, 200),
            ('get', '/api/pilot/session'): ('/api/pilot/session', {}, 200),
            ('get', '/api/pilot/sites'): ('/api/pilot/sites', {}, 200),
            ('get', '/api/pilot/readings'): ('/api/pilot/readings', {}, 200),
            ('get', '/api/pilot/readings/{reading_id}'):
                (f'/api/pilot/readings/{self.reading_id}', {}, 200),
            ('get', '/api/pilot/audit'): ('/api/pilot/audit', {}, 200),
            ('get', '/api/pilot/agents'): ('/api/pilot/agents', {}, 200),
            ('get', '/api/pilot/operator-summary'): (
                '/api/pilot/operator-summary', {}, 200),
            ('get', '/api/pilot/export.csv'): ('/api/pilot/export.csv', {}, 200),
            ('get', '/api/pilot/sites/{site_id}/runway'):
                ('/api/pilot/sites/site-a/runway', {}, 200),
            ('get', '/api/pilot/sites/{site_id}/export.csv'):
                ('/api/pilot/sites/site-a/export.csv', {}, 200),
            ('post', '/api/pilot/login'):
                ('/api/pilot/login', {'body': {'email': EMAIL, 'password': PASSWORD}}, 200),
            ('post', '/api/pilot/logout'): ('/api/pilot/logout', {}, 200),
            ('post', '/api/pilot/readings'):
                ('/api/pilot/readings', {'body': valid_manual}, 201),
            ('post', '/api/pilot/readings/import'):
                ('/api/pilot/readings/import',
                 {'raw': csv_text.encode(), 'content_type': 'text/csv'}, 201),
            ('delete', '/api/pilot/sites/{site_id}/readings'):
                ('/api/pilot/sites/site-never/readings',
                 {'body': {'confirm': 'site-never'}}, 404),
            ('get', '/api/pilot/feedback'):
                ('/api/pilot/feedback', {}, 200),
            ('post', '/api/pilot/feedback'):
                ('/api/pilot/feedback',
                 {'body': {'category': 'bug',
                           'message': 'Synthetic route inventory feedback'}}, 201),
            ('get', '/api/pilot/feedback/summary'):
                ('/api/pilot/feedback/summary', {}, 200),
            ('get', '/api/pilot/corridors'): ('/api/pilot/corridors', {}, 200),
            ('get', '/api/pilot/weather'): ('/api/pilot/weather', {}, 200),
            ('get', '/api/pilot/hazards'): ('/api/pilot/hazards', {}, 200),
            ('post', '/api/pilot/feedback/status'):
                ('/api/pilot/feedback/status',
                 {'body': {'feedback_id': 'fb_missing_route_probe',
                           'status': 'triaged'}}, 404),
            ('get', '/api/pilot/invites'): ('/api/pilot/invites', {}, 200),
            ('post', '/api/pilot/invites'):
                ('/api/pilot/invites', {'body': {'role': 'member'}}, 201),
            ('post', '/api/pilot/invites/{invite_id}/resend'):
                (f'/api/pilot/invites/{resend_id}/resend',
                 {'body': {}}, 200),
            ('post', '/api/pilot/invites/{invite_id}/revoke'):
                (f'/api/pilot/invites/{revoke_id}/revoke',
                 {'body': {}}, 200),
            ('post', '/api/pilot/password-resets'):
                ('/api/pilot/password-resets',
                 {'body': {'account_label': 'Synthetic Route Request Account'}}, 201),
            ('post', '/api/pilot/password-resets/consume'):
                ('/api/pilot/password-resets/consume',
                 {'body': {'reset_token': consume_token}}, 200),
        }
        self.assertEqual(set(probes), set(documented))
        for key in sorted(documented):
            method, path = key
            operation = documented[key]
            security = operation.get('security')
            self.assertIsInstance(security, list)
            if security == []:
                cookie_required = csrf_required = False
            else:
                self.assertEqual(len(security), 1, key)
                requirement = security[0]
                self.assertIsInstance(requirement, dict)
                self.assertLessEqual(set(requirement), {'cookieAuth', 'csrfHeader'})
                cookie_required = 'cookieAuth' in requirement
                csrf_required = 'csrfHeader' in requirement
            concrete, kwargs, success_status = probes[key]
            with self.subTest(method=method, path=path, cookie=cookie_required, csrf=csrf_required):
                if not cookie_required and not csrf_required:
                    # Public: works without cookie, CSRF header or Origin (GET).
                    status, payload, _ = self.request(
                        method.upper(), concrete, cookie='', csrf=False, origin=False, **kwargs)
                    self.assertEqual(status, success_status, payload)
                    status, payload, _ = self.request(
                        method.upper(), concrete, cookie=self.cookie, csrf=True, origin=True, **kwargs)
                    self.assertEqual(status, success_status, payload)
                elif cookie_required and not csrf_required:
                    # GET pilot data routes: cookie required, no CSRF header required.
                    status, payload, _ = self.request(
                        method.upper(), concrete, cookie='', csrf=False, origin=False, **kwargs)
                    self.assertEqual(status, 401, payload)
                    status, payload, _ = self.request(
                        method.upper(), concrete, cookie='', csrf=True, origin=False, **kwargs)
                    self.assertEqual(status, 401, payload)
                    status, payload, _ = self.request(
                        method.upper(), concrete, cookie=self.cookie, csrf=False, origin=False, **kwargs)
                    self.assertEqual(status, success_status, payload)
                elif csrf_required and not cookie_required:
                    # POST login/logout: same-origin Origin + CSRF required, cookie optional.
                    status, payload, _ = self.request(
                        method.upper(), concrete, cookie='', csrf=False, origin=True, **kwargs)
                    self.assertEqual(status, 403, payload)
                    status, payload, _ = self.request(
                        method.upper(), concrete, cookie='', csrf=True, origin=False, **kwargs)
                    self.assertEqual(status, 403, payload)
                    status, payload, _ = self.request(
                        method.upper(), concrete, cookie='', csrf=True, origin=True, **kwargs)
                    self.assertEqual(status, success_status, payload)
                else:
                    # Mutations requiring both cookieAuth AND csrfHeader (Origin same-origin):
                    status, payload, _ = self.request(
                        method.upper(), concrete, cookie=self.cookie, csrf=False,
                        origin=True, **kwargs)
                    self.assertEqual(status, 403, payload)
                    status, payload, _ = self.request(
                        method.upper(), concrete, cookie=self.cookie, csrf=True,
                        origin=False, **kwargs)
                    self.assertEqual(status, 403, payload)
                    status, payload, _ = self.request(
                        method.upper(), concrete, cookie='', csrf=True,
                        origin=True, **kwargs)
                    self.assertEqual(status, 401, payload)
                    status, payload, _ = self.request(
                        method.upper(), concrete, cookie=self.cookie, csrf=True,
                        origin=True, **kwargs)
                    self.assertEqual(status, success_status, payload)

        # Undocumented mutation probes remain generic 404 after valid auth/CSRF.
        for method, path in (('POST', '/api/pilot/session'),
                             ('POST', '/api/pilot/sites/site-a/readings'),
                             ('POST', '/api/pilot/admin/users'),
                             ('DELETE', '/api/pilot/sites/site-a/runway'),
                             ('DELETE', '/api/pilot/readings')):
            status, payload, _ = self.request(
                method, path, body={}, cookie=self.cookie, csrf=True, origin=True)
            self.assertEqual(status, 404, (method, path, payload))


if __name__ == '__main__':
    unittest.main()
