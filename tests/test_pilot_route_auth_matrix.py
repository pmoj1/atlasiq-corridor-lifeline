"""A469: pilot route auth-matrix gate (unauthenticated + cross-tenant).

PILOT-GATE backend tests only; no production module, ``mining_server.py`` or
OpenAPI changes. Synthetic local SQLite + loopback HTTP only; no real people,
customers, email, provider calls, deployment, secrets or external network.

The test reuses the A467 app/OpenAPI inventory derivation (``_derive_actual_operations``
and ``_documented_operations``) against the current Handler AST and
``docs/api/pilot-openapi.json``. It computes the 29 pilot operations across 26
``/api/pilot/*`` paths and proves, in-process:

- every session-protected pilot operation denies missing and forged session
  cookies with HTTP 401 and fixed generic errors, without mutating data;
- the three public/CSRF-only pilot operations are explicitly classified (not
  silently skipped): ``GET /api/pilot/csrf`` is the public CSRF bootstrap,
  ``POST /api/pilot/login`` rejects bad credentials with 401, and
  ``POST /api/pilot/logout`` is same-origin CSRF-gated idempotent logout;
- every tenant-scoped pilot operation works for its own tenant and rejects or
  excludes a second synthetic tenant, including ID/site/invite/feedback/reset
  resource lookups and mutations (cross-tenant returns 404/401 or own-tenant
  lists/summaries only; no foreign markers leak);
- any newly added/removed pilot operation fails the inventory/matrix coverage
  assertions instead of being silently skipped.

Tendai-verified baseline cited honestly in the DONE entry: 2266 tests OK
skipped=1 at d2420f5 (full suite not rerun here). **NOT YET READY FOR PILOTS**
retained.
"""
from datetime import datetime, timedelta, timezone
import json
from http.server import ThreadingHTTPServer
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline import fuel_ingestion
from corridor_lifeline.mining_server import MiningService
from tests.test_pilot_contract_p0_gaps import (
    HTTP_METHODS,
    _derive_actual_operations,
    _documented_operations,
)

ROOT = Path(__file__).resolve().parents[1]
SPEC_PATH = ROOT / 'docs' / 'api' / 'pilot-openapi.json'
SERVER_PATH = ROOT / 'corridor_lifeline' / 'mining_server.py'
ACCESS_TOKEN = 'r' * 32

SITE_A = 'synthetic-a469-alpha-site'
SITE_B = 'synthetic-a469-bravo-site'
SITE_SHARED = 'synthetic-a469-shared-site'
SITE_A_POST = 'synthetic-a469-alpha-post-site'
SITE_A_CSV = 'synthetic-a469-alpha-csv-site'
SITE_B_DELETE = 'synthetic-a469-bravo-delete-only-site'

EMAIL_A = 'synthetic.a469.alpha@example.invalid'
EMAIL_B = 'synthetic.a469.bravo@example.invalid'
PASSWORD_A = 'synthetic-a469-alpha-password-1'
PASSWORD_B = 'synthetic-a469-bravo-password-2'
ACTOR_A = 'synthetic-a469-alpha-actor'
ACTOR_B = 'synthetic-a469-bravo-actor'

MSG_FB_A = 'synthetic-a469-alpha-feedback'
MSG_FB_B1 = 'synthetic-a469-bravo-feedback-one'
MSG_FB_B2 = 'synthetic-a469-bravo-feedback-two'
MSG_FB_POST = 'synthetic-a469-alpha-post-feedback'
ACCOUNT_A = 'Synthetic A469 Alpha Account'
ACCOUNT_B = 'Synthetic A469 Bravo Account'
ACCOUNT_POST = 'Synthetic A469 Post Account'

PROTECTED_MESSAGE = 'Sign in with a pilot account to continue.'
PUBLIC_PILOT_OPS = frozenset({
    ('get', '/api/pilot/csrf'),
    ('post', '/api/pilot/login'),
    ('post', '/api/pilot/logout'),
})


def _pilot_inventory():
    """Return (app_actual, openapi_documented) pilot operation mappings."""
    spec = json.loads(SPEC_PATH.read_text(encoding='utf-8'))
    documented = {
        key: operation
        for key, operation in _documented_operations(spec).items()
        if key[1].startswith('/api/pilot/')
    }
    actual = {
        key: security
        for key, security in _derive_actual_operations(
            SERVER_PATH.read_text(encoding='utf-8')).items()
        if key[1].startswith('/api/pilot/')
    }
    if set(actual) != set(documented):
        raise AssertionError(
            'pilot route inventory mismatch: '
            f'undocumented={sorted(set(actual) - set(documented))}, '
            f'documented_only={sorted(set(documented) - set(actual))}')
    return actual, documented


def _op_label(operation):
    method, path = operation
    return f'{method.upper()} {path}'


def _brief(value):
    if isinstance(value, dict):
        return {key: value[key] for key in ('error', 'status') if key in value}
    return type(value).__name__


class PilotRouteAuthMatrixTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.service = MiningService(self.tmp.name, ACCESS_TOKEN,
                                     auth_iterations=1000)
        self.addCleanup(self.service.close)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0),
                                          self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.host = self.base.split('//', 1)[1]
        self.world = self._seed_world()
        self.cookie_a = self._login(EMAIL_A, PASSWORD_A,
                                    self.world['tenant_a'])
        self.cookie_b = self._login(EMAIL_B, PASSWORD_B,
                                    self.world['tenant_b'])

    def _stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def _seed_world(self):
        service = self.service
        tenant_a = service.auth.create_tenant(
            'Synthetic A469 Alpha Operator')
        tenant_b = service.auth.create_tenant(
            'Synthetic A469 Bravo Operator')
        service.auth.create_user(tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        service.auth.create_user(tenant_b, EMAIL_B, PASSWORD_B, 'admin')

        measured_at = (
            datetime.now(timezone.utc) - timedelta(minutes=10)
        ).isoformat()

        def reading(site_id, fuel_level_l):
            return {
                'site_id': site_id,
                'measured_at': measured_at,
                'tank_capacity_l': 500000,
                'fuel_level_l': fuel_level_l,
                'burn_lph': 4200,
                'reserve_l': 50000,
            }

        stored_a = service.pilot_store.insert_readings(
            tenant_a,
            [reading(SITE_A, 185000), reading(SITE_SHARED, 181000)],
            actor=EMAIL_A, source='manual')
        stored_b = service.pilot_store.insert_readings(
            tenant_b,
            [reading(SITE_B, 220000), reading(SITE_SHARED, 219000)],
            actor=EMAIL_B, source='manual')

        feedback_a = service.feedback_store.create_feedback(
            tenant_a,
            {'category': 'bug', 'title': 'Synthetic A469 Alpha Feedback',
             'message': MSG_FB_A},
            actor=EMAIL_A)['id']
        feedback_b = service.feedback_store.create_feedback(
            tenant_b,
            {'category': 'feature', 'title': 'Synthetic A469 Bravo Feedback 1',
             'message': MSG_FB_B1},
            actor=EMAIL_B)['id']
        feedback_b2 = service.feedback_store.create_feedback(
            tenant_b,
            {'category': 'improvement',
             'title': 'Synthetic A469 Bravo Feedback 2',
             'message': MSG_FB_B2},
            actor=EMAIL_B)['id']

        alias_a = service._pilot_module_tenant_key(tenant_a)
        alias_b = service._pilot_module_tenant_key(tenant_b)
        invite_a = service.pilot_invites.create_invite(
            alias_a, role='member', actor=EMAIL_A, actor_role='admin'
        )['invite']['invite_id']
        invite_b_resend = service.pilot_invites.create_invite(
            alias_b, role='member', actor=EMAIL_B, actor_role='admin'
        )['invite']['invite_id']
        invite_b_revoke = service.pilot_invites.create_invite(
            alias_b, role='member', actor=EMAIL_B, actor_role='admin'
        )['invite']['invite_id']

        reset_a = service.pilot_password_resets.request_reset(
            alias_a, account_label=ACCOUNT_A, actor=EMAIL_A)['reset_token']
        reset_b = service.pilot_password_resets.request_reset(
            alias_b, account_label=ACCOUNT_B, actor=EMAIL_B)['reset_token']

        csv_text = (
            ','.join(fuel_ingestion.TEMPLATE_HEADER) + '\n'
            + f'{SITE_A_CSV},{measured_at},500000,183000,4200,50000,,,\n'
        )
        return {
            'tenant_a': tenant_a,
            'tenant_b': tenant_b,
            'alias_a': alias_a,
            'alias_b': alias_b,
            'email_a': EMAIL_A,
            'email_b': EMAIL_B,
            'password_a': PASSWORD_A,
            'password_b': PASSWORD_B,
            'measured_at': measured_at,
            'reading_a': stored_a[0]['reading']['id'],
            'reading_shared_a': stored_a[1]['reading']['id'],
            'reading_b': stored_b[0]['reading']['id'],
            'reading_shared_b': stored_b[1]['reading']['id'],
            'feedback_a': feedback_a,
            'feedback_b': feedback_b,
            'feedback_b2': feedback_b2,
            'invite_a': invite_a,
            'invite_b_resend': invite_b_resend,
            'invite_b_revoke': invite_b_revoke,
            'reset_a': reset_a,
            'reset_b': reset_b,
            'csv_text': csv_text,
        }

    def _markers_a(self):
        w = self.world
        return (
            w['tenant_a'], w['email_a'], SITE_A, SITE_A_POST, SITE_A_CSV,
            w['reading_a'], w['reading_shared_a'], w['feedback_a'],
            w['invite_a'], MSG_FB_A, MSG_FB_POST,
        )

    def _markers_b(self):
        w = self.world
        return (
            w['tenant_b'], w['email_b'], SITE_B, SITE_B_DELETE,
            w['reading_b'], w['reading_shared_b'], w['feedback_b'],
            w['feedback_b2'], w['invite_b_resend'], w['invite_b_revoke'],
            MSG_FB_B1, MSG_FB_B2,
        )

    def _assert_absent(self, value, markers):
        if isinstance(markers, str):
            markers = (markers,)
        text = value if isinstance(value, str) else json.dumps(
            value, sort_keys=True, default=str)
        for marker in markers:
            self.assertNotIn(marker, text)

    def _request(self, method, path, *, body=None, raw=None,
                 content_type='application/json', cookie='', csrf=True,
                 origin=True):
        headers = {'Host': self.host}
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
            data = json.dumps(body).encode('utf-8')
            if content_type:
                headers['Content-Type'] = content_type
        elif method in ('POST', 'DELETE'):
            data = b''
        request = Request(self.base + path, data=data, headers=headers,
                          method=method)
        try:
            response = urlopen(request, timeout=10)
        except HTTPError as exc:
            response = exc
        raw_response = response.read()
        if 'json' in (response.headers.get('Content-Type') or ''):
            payload = json.loads(raw_response)
        else:
            payload = raw_response.decode('utf-8')
        return response.status, payload, response.headers

    def _login(self, email, password, expected_tenant):
        status, payload, headers = self._request(
            'POST', '/api/pilot/login',
            body={'email': email, 'password': password}, cookie='')
        self.assertEqual(status, 200, _brief(payload))
        self.assertEqual(payload['principal']['tenant_id'], expected_tenant)
        return headers['Set-Cookie'].split(';', 1)[0]

    def _reading_body(self, site_id, fuel_level_l):
        return {
            'site_id': site_id,
            'measured_at': self.world['measured_at'],
            'tank_capacity_l': 500000,
            'fuel_level_l': fuel_level_l,
            'burn_lph': 4200,
            'reserve_l': 50000,
        }

    def _concrete_probe(self, operation):
        """Build one syntactically valid concrete request for an operation."""
        method, path = operation
        w = self.world
        if operation == ('get', '/api/pilot/readings/{reading_id}'):
            return 'GET', f'/api/pilot/readings/{w["reading_b"]}', {}
        if operation in {('get', '/api/pilot/sites/{site_id}/runway'),
                         ('get', '/api/pilot/sites/{site_id}/export.csv')}:
            return 'GET', path.replace('{site_id}', SITE_B), {}
        if operation == ('post', '/api/pilot/login'):
            return 'POST', path, {
                'body': {'email': EMAIL_A, 'password': 'wrong-a469-password'}}
        if operation == ('post', '/api/pilot/logout'):
            return 'POST', path, {'body': {}}
        if operation == ('post', '/api/pilot/readings'):
            return 'POST', path, {
                'body': self._reading_body(SITE_A_POST, 184000)}
        if operation == ('post', '/api/pilot/readings/import'):
            return 'POST', path, {
                'raw': w['csv_text'].encode('utf-8'),
                'content_type': 'text/csv'}
        if operation == ('post', '/api/pilot/feedback'):
            return 'POST', path, {
                'body': {'category': 'bug',
                         'message': MSG_FB_POST}}
        if operation == ('post', '/api/pilot/feedback/status'):
            return 'POST', path, {
                'body': {'feedback_id': w['feedback_b'],
                         'status': 'triaged'}}
        if operation == ('post', '/api/pilot/invites'):
            return 'POST', path, {'body': {'role': 'member'}}
        if operation == ('post', '/api/pilot/invites/{invite_id}/resend'):
            return 'POST', path.replace(
                '{invite_id}', w['invite_b_resend']), {'body': {}}
        if operation == ('post', '/api/pilot/invites/{invite_id}/revoke'):
            return 'POST', path.replace(
                '{invite_id}', w['invite_b_revoke']), {'body': {}}
        if operation == ('post', '/api/pilot/password-resets'):
            return 'POST', path, {
                'body': {'account_label': ACCOUNT_POST}}
        if operation == ('post', '/api/pilot/password-resets/consume'):
            return 'POST', path, {
                'body': {'reset_token': w['reset_b']}}
        if operation == ('delete', '/api/pilot/sites/{site_id}/readings'):
            return 'DELETE', path.replace('{site_id}', SITE_B), {
                'body': {'confirm': SITE_B}}
        return method.upper(), path, {}

    def test_static_inventory_matches_app_and_openapi_and_security_classes(self):
        actual, documented = _pilot_inventory()
        self.assertEqual(set(actual), set(documented))
        self.assertEqual(len(actual), 29)
        self.assertEqual(len({path for _method, path in actual}), 26)
        self.assertEqual({method for method, _path in actual},
                         {'get', 'post', 'delete'})
        self.assertLessEqual({method for method, _path in actual},
                             set(HTTP_METHODS))
        public = {
            op for op, security in actual.items()
            if not any('cookieAuth' in requirement
                       for requirement in security)
        }
        self.assertEqual(public, PUBLIC_PILOT_OPS)
        protected = set(actual) - public
        self.assertEqual(len(protected), 26)
        counts = {'public': 0, 'csrf_only': 0, 'cookie_only': 0,
                  'cookie_and_csrf': 0}
        for security in actual.values():
            if security == []:
                counts['public'] += 1
            elif security == [{'csrfHeader': []}]:
                counts['csrf_only'] += 1
            elif security == [{'cookieAuth': []}]:
                counts['cookie_only'] += 1
            elif security == [{'cookieAuth': [], 'csrfHeader': []}]:
                counts['cookie_and_csrf'] += 1
            else:
                self.fail(f'unexpected security declaration: {security!r}')
        self.assertEqual(counts, {
            'public': 1, 'csrf_only': 2,
            'cookie_only': 16, 'cookie_and_csrf': 10,
        })

    def test_unauthenticated_and_forged_sessions_denied_on_every_protected_route(self):
        actual, _documented = _pilot_inventory()
        probes = {op: self._concrete_probe(op) for op in actual}
        self.assertEqual(set(probes), set(actual))
        protected = sorted(set(actual) - PUBLIC_PILOT_OPS)
        self.assertEqual(len(protected), 26)
        forged = 'atlasiq_pilot_session=forged-a469-session-token'

        for operation in sorted(actual):
            method, path, kwargs = probes[operation]
            label = _op_label(operation)
            with self.subTest(operation=label, case='no_cookie'):
                status, payload, headers = self._request(
                    method, path, cookie='', **kwargs)
                if operation == ('get', '/api/pilot/csrf'):
                    self.assertEqual(status, 200, _brief(payload))
                    self.assertEqual(payload, {'csrf_token': self.service.csrf})
                elif operation == ('post', '/api/pilot/login'):
                    self.assertEqual(status, 401, _brief(payload))
                    self.assertEqual(payload['error'],
                                     'Invalid email or password')
                    self.assertIn('request_id', payload)
                elif operation == ('post', '/api/pilot/logout'):
                    self.assertEqual(status, 200, _brief(payload))
                    self.assertEqual(payload['status'], 'signed_out')
                    self.assertIn('atlasiq_pilot_session=;',
                                  headers.get('Set-Cookie', ''))
                else:
                    self.assertEqual(status, 401, _brief(payload))
                    self.assertEqual(payload['error'], PROTECTED_MESSAGE)
                    self.assertIn('request_id', payload)
                    self._assert_absent(payload, self._markers_a())
                    self._assert_absent(payload, self._markers_b())
                    self.assertNotIn(PASSWORD_A, json.dumps(payload))
                    self.assertNotIn(PASSWORD_B, json.dumps(payload))

            if operation in PUBLIC_PILOT_OPS:
                continue
            with self.subTest(operation=label, case='forged_cookie'):
                status, payload, _headers = self._request(
                    method, path, cookie=forged, **kwargs)
                self.assertEqual(status, 401, _brief(payload))
                self.assertEqual(payload['error'], PROTECTED_MESSAGE)
                self.assertIn('request_id', payload)
                self._assert_absent(payload, self._markers_a())
                self._assert_absent(payload, self._markers_b())

        # No unauthenticated/forged denied probe mutated either tenant.
        w = self.world
        self.assertEqual(len(self.service.pilot_store.list_readings(
            w['tenant_a'])), 2)
        self.assertEqual(len(self.service.pilot_store.list_readings(
            w['tenant_b'])), 2)
        self.assertEqual(self.service.feedback_store.summary(
            w['tenant_a'])['total'], 1)
        self.assertEqual(self.service.feedback_store.summary(
            w['tenant_b'])['total'], 2)
        self.assertEqual(self.service.feedback_store.get_feedback(
            w['tenant_b'], w['feedback_b'])['status'], 'new')
        self.assertEqual(len(self.service.pilot_invites.list_invites(
            w['alias_a'])['items']), 1)
        self.assertEqual(len(self.service.pilot_invites.list_invites(
            w['alias_b'])['items']), 2)
        self.assertEqual(self.service.pilot_password_resets.verify_reset(
            w['reset_a'])['tenant_id'], w['alias_a'])
        self.assertEqual(self.service.pilot_password_resets.verify_reset(
            w['reset_b'])['tenant_id'], w['alias_b'])

    def test_cross_tenant_auth_matrix_for_every_pilot_operation(self):
        actual, _documented = _pilot_inventory()
        w = self.world
        cookie_a, cookie_b = self.cookie_a, self.cookie_b
        checks = {}

        def register(operation):
            def decorator(function):
                if operation in checks:
                    raise AssertionError(f'duplicate check: {operation}')
                checks[operation] = function
                return function
            return decorator

        @register(('get', '/api/pilot/audit'))
        def check_audit():
            status, payload, _ = self._request('GET', '/api/pilot/audit',
                                               cookie=cookie_a)
            self.assertEqual(status, 200, _brief(payload))
            self.assertTrue(payload['items'])
            self.assertTrue(all(item['tenant_id'] == w['tenant_a']
                                for item in payload['items']))
            self.assertTrue(all(item['tenant_id'] == w['tenant_a']
                                for item in payload['auth_entries']))
            self._assert_absent(payload, self._markers_b())
            status, payload_b, _ = self._request(
                'GET', '/api/pilot/audit', cookie=cookie_b)
            self.assertEqual(status, 200, _brief(payload_b))
            self.assertTrue(payload_b['items'])
            self.assertTrue(all(item['tenant_id'] == w['tenant_b']
                                for item in payload_b['items']))
            self.assertTrue(all(item['tenant_id'] == w['tenant_b']
                                for item in payload_b['auth_entries']))
            self._assert_absent(payload_b, self._markers_a())

        def summary_check(route, expected_route):
            status, payload, _ = self._request(
                'GET', route, cookie=cookie_a)
            self.assertEqual(status, 200, _brief(payload))
            self.assertEqual(payload['route'], expected_route)
            self.assertEqual(payload['tenant_id'], w['tenant_a'])
            self._assert_absent(payload, self._markers_b())
            status, payload_b, _ = self._request(
                'GET', route, cookie=cookie_b)
            self.assertEqual(status, 200, _brief(payload_b))
            self.assertEqual(payload_b['route'], expected_route)
            self.assertEqual(payload_b['tenant_id'], w['tenant_b'])
            self._assert_absent(payload_b, self._markers_a())

        register(('get', '/api/pilot/corridors'))(
            lambda: summary_check('/api/pilot/corridors', 'corridors'))
        register(('get', '/api/pilot/weather'))(
            lambda: summary_check('/api/pilot/weather', 'weather'))
        register(('get', '/api/pilot/hazards'))(
            lambda: summary_check('/api/pilot/hazards', 'hazards'))

        @register(('get', '/api/pilot/csrf'))
        def check_csrf():
            status, payload, _ = self._request(
                'GET', '/api/pilot/csrf', cookie='')
            self.assertEqual(status, 200, _brief(payload))
            self.assertEqual(payload['csrf_token'], self.service.csrf)
            self._assert_absent(payload, self._markers_a())
            self._assert_absent(payload, self._markers_b())
            status, payload_cookie, _ = self._request(
                'GET', '/api/pilot/csrf', cookie=cookie_b)
            self.assertEqual(status, 200)
            self.assertEqual(payload_cookie, payload)

        @register(('get', '/api/pilot/export.csv'))
        def check_export_all():
            status, csv_a, _ = self._request(
                'GET', '/api/pilot/export.csv', cookie=cookie_a)
            self.assertEqual(status, 200)
            self.assertIsInstance(csv_a, str)
            self.assertIn(SITE_A, csv_a)
            self.assertIn(SITE_SHARED, csv_a)
            self.assertIn('185000', csv_a)
            self.assertIn('181000', csv_a)
            self._assert_absent(csv_a, self._markers_b())
            self.assertNotIn('220000', csv_a)
            self.assertNotIn('219000', csv_a)
            status, csv_b, _ = self._request(
                'GET', '/api/pilot/export.csv', cookie=cookie_b)
            self.assertEqual(status, 200)
            self.assertIn(SITE_B, csv_b)
            self.assertIn(SITE_SHARED, csv_b)
            self.assertIn('220000', csv_b)
            self.assertIn('219000', csv_b)
            self._assert_absent(csv_b, self._markers_a())
            self.assertNotIn('185000', csv_b)
            self.assertNotIn('181000', csv_b)

        @register(('get', '/api/pilot/feedback'))
        def check_feedback_list():
            status, payload_a, _ = self._request(
                'GET', '/api/pilot/feedback', cookie=cookie_a)
            self.assertEqual(status, 200, _brief(payload_a))
            ids_a = {item['id'] for item in payload_a['items']}
            self.assertIn(w['feedback_a'], ids_a)
            self.assertNotIn(w['feedback_b'], ids_a)
            self.assertNotIn(w['feedback_b2'], ids_a)
            self.assertTrue(all(item['tenant_id'] == w['tenant_a']
                                for item in payload_a['items']))
            self._assert_absent(payload_a, self._markers_b())
            status, payload_b, _ = self._request(
                'GET', '/api/pilot/feedback', cookie=cookie_b)
            self.assertEqual(status, 200, _brief(payload_b))
            ids_b = {item['id'] for item in payload_b['items']}
            self.assertIn(w['feedback_b'], ids_b)
            self.assertIn(w['feedback_b2'], ids_b)
            self.assertNotIn(w['feedback_a'], ids_b)
            self.assertTrue(all(item['tenant_id'] == w['tenant_b']
                                for item in payload_b['items']))
            self._assert_absent(payload_b, self._markers_a())

        @register(('get', '/api/pilot/feedback/summary'))
        def check_feedback_summary():
            status, payload_a, _ = self._request(
                'GET', '/api/pilot/feedback/summary', cookie=cookie_a)
            self.assertEqual(status, 200, _brief(payload_a))
            self.assertEqual(payload_a,
                             self.service.feedback_store.summary(
                                 w['tenant_a']))
            self.assertEqual(payload_a['total'], 1)
            self._assert_absent(payload_a, self._markers_b())
            status, payload_b, _ = self._request(
                'GET', '/api/pilot/feedback/summary', cookie=cookie_b)
            self.assertEqual(status, 200, _brief(payload_b))
            self.assertEqual(payload_b,
                             self.service.feedback_store.summary(
                                 w['tenant_b']))
            self.assertEqual(payload_b['total'], 2)
            self.assertEqual(payload_b['by_category']['feature'], 1)
            self.assertEqual(payload_b['by_category']['improvement'], 1)
            self._assert_absent(payload_b, self._markers_a())

        @register(('get', '/api/pilot/invites'))
        def check_invites_list():
            status, payload_a, _ = self._request(
                'GET', '/api/pilot/invites', cookie=cookie_a)
            self.assertEqual(status, 200, _brief(payload_a))
            ids_a = {item['invite_id'] for item in payload_a['items']}
            self.assertIn(w['invite_a'], ids_a)
            self.assertNotIn(w['invite_b_resend'], ids_a)
            self.assertNotIn(w['invite_b_revoke'], ids_a)
            self.assertTrue(all(item['tenant_id'] == w['tenant_a']
                                for item in payload_a['items']))
            self._assert_absent(payload_a, self._markers_b())
            status, payload_b, _ = self._request(
                'GET', '/api/pilot/invites', cookie=cookie_b)
            self.assertEqual(status, 200, _brief(payload_b))
            ids_b = {item['invite_id'] for item in payload_b['items']}
            self.assertIn(w['invite_b_resend'], ids_b)
            self.assertIn(w['invite_b_revoke'], ids_b)
            self.assertNotIn(w['invite_a'], ids_b)
            self.assertTrue(all(item['tenant_id'] == w['tenant_b']
                                for item in payload_b['items']))
            self._assert_absent(payload_b, self._markers_a())

        @register(('get', '/api/pilot/readings'))
        def check_readings_list():
            status, payload_a, _ = self._request(
                'GET', '/api/pilot/readings', cookie=cookie_a)
            self.assertEqual(status, 200, _brief(payload_a))
            ids_a = {item['id'] for item in payload_a['items']}
            self.assertIn(w['reading_a'], ids_a)
            self.assertIn(w['reading_shared_a'], ids_a)
            self.assertNotIn(w['reading_b'], ids_a)
            self.assertNotIn(w['reading_shared_b'], ids_a)
            self.assertTrue(all(item['tenant_id'] == w['tenant_a']
                                for item in payload_a['items']))
            self._assert_absent(payload_a, self._markers_b())
            # Cross-tenant site filter returns no B rows, including a shared
            # site label that exists in both tenants.
            status, filtered, _ = self._request(
                'GET', f'/api/pilot/readings?site_id={SITE_B}',
                cookie=cookie_a)
            self.assertEqual(status, 200, _brief(filtered))
            self.assertEqual(filtered['count'], 0)
            self.assertEqual(filtered['items'], [])
            status, shared_a, _ = self._request(
                'GET', f'/api/pilot/readings?site_id={SITE_SHARED}',
                cookie=cookie_a)
            self.assertEqual(status, 200, _brief(shared_a))
            self.assertEqual([item['id'] for item in shared_a['items']],
                             [w['reading_shared_a']])
            self.assertTrue(all(item['tenant_id'] == w['tenant_a']
                                for item in shared_a['items']))
            status, own_b, _ = self._request(
                'GET', f'/api/pilot/readings?site_id={SITE_B}',
                cookie=cookie_b)
            self.assertEqual(status, 200, _brief(own_b))
            self.assertEqual([item['id'] for item in own_b['items']],
                             [w['reading_b']])
            status, shared_b, _ = self._request(
                'GET', f'/api/pilot/readings?site_id={SITE_SHARED}',
                cookie=cookie_b)
            self.assertEqual([item['id'] for item in shared_b['items']],
                             [w['reading_shared_b']])

        @register(('get', '/api/pilot/readings/{reading_id}'))
        def check_reading_by_id():
            status, payload, _ = self._request(
                'GET', f'/api/pilot/readings/{w["reading_b"]}',
                cookie=cookie_a)
            self.assertEqual(status, 404, _brief(payload))
            self.assertEqual(payload['error'], 'Reading not found')
            self._assert_absent(payload, self._markers_b())
            status, payload, _ = self._request(
                'GET', f'/api/pilot/readings/{w["reading_a"]}',
                cookie=cookie_b)
            self.assertEqual(status, 404, _brief(payload))
            self.assertEqual(payload['error'], 'Reading not found')
            self._assert_absent(payload, self._markers_a())
            status, own, _ = self._request(
                'GET', f'/api/pilot/readings/{w["reading_a"]}',
                cookie=cookie_a)
            self.assertEqual(status, 200, _brief(own))
            self.assertEqual(own['id'], w['reading_a'])
            self.assertEqual(own['tenant_id'], w['tenant_a'])
            self._assert_absent(own, self._markers_b())
            status, own_b, _ = self._request(
                'GET', f'/api/pilot/readings/{w["reading_b"]}',
                cookie=cookie_b)
            self.assertEqual(status, 200, _brief(own_b))
            self.assertEqual(own_b['id'], w['reading_b'])
            self.assertEqual(own_b['tenant_id'], w['tenant_b'])
            self._assert_absent(own_b, self._markers_a())

        @register(('get', '/api/pilot/session'))
        def check_session():
            status, payload_a, _ = self._request(
                'GET', '/api/pilot/session', cookie=cookie_a)
            self.assertEqual(status, 200, _brief(payload_a))
            principal_a = payload_a['principal']
            self.assertEqual(principal_a['tenant_id'], w['tenant_a'])
            self.assertEqual(principal_a['email'], w['email_a'])
            self.assertEqual(principal_a['role'], 'admin')
            self._assert_absent(payload_a, self._markers_b())
            status, payload_b, _ = self._request(
                'GET', '/api/pilot/session', cookie=cookie_b)
            self.assertEqual(status, 200, _brief(payload_b))
            principal_b = payload_b['principal']
            self.assertEqual(principal_b['tenant_id'], w['tenant_b'])
            self.assertEqual(principal_b['email'], w['email_b'])
            self.assertEqual(principal_b['role'], 'admin')
            self._assert_absent(payload_b, self._markers_a())

        @register(('get', '/api/pilot/agents'))
        def check_agents():
            status, payload, _ = self._request(
                'GET', '/api/pilot/agents', cookie=cookie_a)
            self.assertEqual(status, 200, _brief(payload))
            self.assertEqual(payload['tenant_id'], w['tenant_a'])
            self._assert_absent(payload, self._markers_b())
            status_b, payload_b, _ = self._request(
                'GET', '/api/pilot/agents', cookie=cookie_b)
            self.assertEqual(status_b, 200, _brief(payload_b))
            self.assertEqual(payload_b['tenant_id'], w['tenant_b'])
            self._assert_absent(payload_b, self._markers_a())

        @register(('get', '/api/pilot/operator-summary'))
        def check_operator_summary():
            status, payload, _ = self._request(
                'GET', '/api/pilot/operator-summary', cookie=cookie_a)
            self.assertEqual(status, 200, _brief(payload))
            self.assertEqual(payload['tenant_id'], w['tenant_a'])
            self.assertEqual(payload['format'],
                             'atlasiq-pilot-operator-summary')
            self.assertIs(payload['read_only'], True)
            self.assertIs(payload['mutation_performed'], False)
            self._assert_absent(payload, self._markers_b())
            status_b, payload_b, _ = self._request(
                'GET', '/api/pilot/operator-summary', cookie=cookie_b)
            self.assertEqual(status_b, 200, _brief(payload_b))
            self.assertEqual(payload_b['tenant_id'], w['tenant_b'])
            self._assert_absent(payload_b, self._markers_a())

        @register(('get', '/api/pilot/sites'))
        def check_sites():
            status, payload_a, _ = self._request(
                'GET', '/api/pilot/sites', cookie=cookie_a)
            self.assertEqual(status, 200, _brief(payload_a))
            self.assertEqual({item['site_id'] for item in payload_a['items']},
                             {SITE_A, SITE_SHARED})
            self._assert_absent(payload_a, self._markers_b())
            status, payload_b, _ = self._request(
                'GET', '/api/pilot/sites', cookie=cookie_b)
            self.assertEqual(status, 200, _brief(payload_b))
            self.assertEqual({item['site_id'] for item in payload_b['items']},
                             {SITE_B, SITE_SHARED})
            self._assert_absent(payload_b, self._markers_a())

        @register(('get', '/api/pilot/sites/{site_id}/export.csv'))
        def check_site_export():
            status, payload, _ = self._request(
                'GET', f'/api/pilot/sites/{SITE_B}/export.csv',
                cookie=cookie_a)
            self.assertEqual(status, 404, _brief(payload))
            self.assertEqual(payload['error'],
                             'No ingested readings found for export')
            self._assert_absent(payload, self._markers_b())
            status, csv_b, _ = self._request(
                'GET', f'/api/pilot/sites/{SITE_B}/export.csv',
                cookie=cookie_b)
            self.assertEqual(status, 200)
            self.assertIn(SITE_B, csv_b)
            self.assertIn('220000', csv_b)
            self._assert_absent(csv_b, self._markers_a())
            status, shared_a, _ = self._request(
                'GET', f'/api/pilot/sites/{SITE_SHARED}/export.csv',
                cookie=cookie_a)
            self.assertEqual(status, 200)
            self.assertIn('181000', shared_a)
            self.assertNotIn('219000', shared_a)
            self._assert_absent(shared_a, self._markers_b())
            status, shared_b, _ = self._request(
                'GET', f'/api/pilot/sites/{SITE_SHARED}/export.csv',
                cookie=cookie_b)
            self.assertEqual(status, 200)
            self.assertIn('219000', shared_b)
            self.assertNotIn('181000', shared_b)
            self._assert_absent(shared_b, self._markers_a())

        @register(('get', '/api/pilot/sites/{site_id}/runway'))
        def check_site_runway():
            status, payload, _ = self._request(
                'GET', f'/api/pilot/sites/{SITE_B}/runway',
                cookie=cookie_a)
            self.assertEqual(status, 404, _brief(payload))
            self.assertEqual(payload['error'],
                             'No ingested readings for this site')
            self._assert_absent(payload, self._markers_b())
            status, own_b, _ = self._request(
                'GET', f'/api/pilot/sites/{SITE_B}/runway',
                cookie=cookie_b)
            self.assertEqual(status, 200, _brief(own_b))
            self.assertEqual(own_b['tenant_id'], w['tenant_b'])
            self.assertEqual(own_b['site_id'], SITE_B)
            self.assertEqual(own_b['reading_id'], w['reading_b'])
            self._assert_absent(own_b, self._markers_a())
            status, shared_a, _ = self._request(
                'GET', f'/api/pilot/sites/{SITE_SHARED}/runway',
                cookie=cookie_a)
            self.assertEqual(status, 200, _brief(shared_a))
            self.assertEqual(shared_a['tenant_id'], w['tenant_a'])
            self.assertEqual(shared_a['reading_id'], w['reading_shared_a'])
            status, shared_b, _ = self._request(
                'GET', f'/api/pilot/sites/{SITE_SHARED}/runway',
                cookie=cookie_b)
            self.assertEqual(status, 200, _brief(shared_b))
            self.assertEqual(shared_b['tenant_id'], w['tenant_b'])
            self.assertEqual(shared_b['reading_id'], w['reading_shared_b'])

        @register(('delete', '/api/pilot/sites/{site_id}/readings'))
        def check_delete_readings():
            before_b = self.service.pilot_store.list_readings(w['tenant_b'])
            self.assertEqual({item['site_id'] for item in before_b},
                             {SITE_B, SITE_SHARED})
            status, payload, _ = self._request(
                'DELETE', f'/api/pilot/sites/{SITE_B}/readings',
                body={'confirm': SITE_B}, cookie=cookie_a)
            self.assertEqual(status, 404, _brief(payload))
            self.assertEqual(payload['error'],
                             'No ingested readings for this site')
            self._assert_absent(payload, self._markers_b())
            after_denied = self.service.pilot_store.list_readings(
                w['tenant_b'])
            self.assertEqual(after_denied, before_b)
            # Own-tenant delete works for a dedicated synthetic site only.
            self.service.pilot_store.insert_readings(
                w['tenant_b'], [self._reading_body(SITE_B_DELETE, 218000)],
                actor=EMAIL_B, source='manual')
            status, deleted, _ = self._request(
                'DELETE', f'/api/pilot/sites/{SITE_B_DELETE}/readings',
                body={'confirm': SITE_B_DELETE}, cookie=cookie_b)
            self.assertEqual(status, 200, _brief(deleted))
            self.assertEqual(deleted['status'], 'deleted')
            self.assertEqual(deleted['site_id'], SITE_B_DELETE)
            self.assertEqual(deleted['deleted_count'], 1)
            self._assert_absent(deleted, self._markers_a())
            remaining_b = self.service.pilot_store.list_readings(
                w['tenant_b'])
            self.assertEqual({item['site_id'] for item in remaining_b},
                             {SITE_B, SITE_SHARED})
            self.assertEqual(len(self.service.pilot_store.list_readings(
                w['tenant_a'])), 2)

        @register(('post', '/api/pilot/feedback'))
        def check_create_feedback():
            status, payload, _ = self._request(
                'POST', '/api/pilot/feedback',
                body={'category': 'bug',
                      'title': 'Synthetic A469 Alpha Post Feedback',
                      'message': MSG_FB_POST,
                      'tenant_id': w['tenant_b'], 'actor': EMAIL_B},
                cookie=cookie_a)
            self.assertEqual(status, 201, _brief(payload))
            record = payload['feedback']
            self.assertEqual(record['tenant_id'], w['tenant_a'])
            self.assertEqual(record['message'], MSG_FB_POST)
            self._assert_absent(payload, self._markers_b())
            self.assertIsNone(self.service.feedback_store.get_feedback(
                w['tenant_b'], record['id']))
            self.assertIsNotNone(self.service.feedback_store.get_feedback(
                w['tenant_a'], record['id']))
            status, listed_b, _ = self._request(
                'GET', '/api/pilot/feedback', cookie=cookie_b)
            self.assertEqual(status, 200)
            ids_b = {item['id'] for item in listed_b['items']}
            self.assertNotIn(record['id'], ids_b)
            self._assert_absent(listed_b, MSG_FB_POST)

        @register(('post', '/api/pilot/feedback/status'))
        def check_feedback_status():
            status, payload, _ = self._request(
                'POST', '/api/pilot/feedback/status',
                body={'feedback_id': w['feedback_b'], 'status': 'triaged'},
                cookie=cookie_a)
            self.assertEqual(status, 404, _brief(payload))
            self.assertEqual(payload['error'], 'Feedback not found')
            self._assert_absent(payload, self._markers_b())
            self.assertEqual(self.service.feedback_store.get_feedback(
                w['tenant_b'], w['feedback_b'])['status'], 'new')
            status, own_b, _ = self._request(
                'POST', '/api/pilot/feedback/status',
                body={'feedback_id': w['feedback_b'], 'status': 'triaged'},
                cookie=cookie_b)
            self.assertEqual(status, 200, _brief(own_b))
            self.assertEqual(own_b['feedback']['tenant_id'], w['tenant_b'])
            self.assertEqual(own_b['feedback']['status'], 'triaged')
            self._assert_absent(own_b, self._markers_a())
            status, own_a, _ = self._request(
                'POST', '/api/pilot/feedback/status',
                body={'feedback_id': w['feedback_a'], 'status': 'triaged'},
                cookie=cookie_a)
            self.assertEqual(status, 200, _brief(own_a))
            self.assertEqual(own_a['feedback']['tenant_id'], w['tenant_a'])
            self.assertEqual(own_a['feedback']['status'], 'triaged')
            self._assert_absent(own_a, self._markers_b())
            self.assertEqual(self.service.feedback_store.get_feedback(
                w['tenant_b'], w['feedback_b'])['status'], 'triaged')
            self.assertEqual(self.service.feedback_store.get_feedback(
                w['tenant_a'], w['feedback_a'])['status'], 'triaged')

        @register(('post', '/api/pilot/invites'))
        def check_create_invite():
            status, payload, _ = self._request(
                'POST', '/api/pilot/invites', body={'role': 'member'},
                cookie=cookie_a)
            self.assertEqual(status, 201, _brief(payload))
            invite = payload['invite']
            self.assertEqual(invite['tenant_id'], w['tenant_a'])
            self._assert_absent(payload, self._markers_b())
            status, listed_b, _ = self._request(
                'GET', '/api/pilot/invites', cookie=cookie_b)
            self.assertEqual(status, 200)
            ids_b = {item['invite_id'] for item in listed_b['items']}
            self.assertNotIn(invite['invite_id'], ids_b)
            self._assert_absent(listed_b, invite['invite_id'])
            status, listed_a, _ = self._request(
                'GET', '/api/pilot/invites', cookie=cookie_a)
            ids_a = {item['invite_id'] for item in listed_a['items']}
            self.assertIn(invite['invite_id'], ids_a)
            before_b_invites = len(self.service.pilot_invites.list_invites(
                w['alias_b'])['items'])
            status, rejected, _ = self._request(
                'POST', '/api/pilot/invites',
                body={'role': 'member', 'tenant_id': w['tenant_b']},
                cookie=cookie_a)
            self.assertEqual(status, 422, _brief(rejected))
            self.assertEqual(rejected['error'],
                             'Unsupported fields are not accepted')
            self.assertEqual(len(self.service.pilot_invites.list_invites(
                w['alias_b'])['items']), before_b_invites)

        @register(('post', '/api/pilot/invites/{invite_id}/resend'))
        def check_resend_invite():
            status, payload, _ = self._request(
                'POST', f'/api/pilot/invites/{w["invite_b_resend"]}/resend',
                body={}, cookie=cookie_a)
            self.assertEqual(status, 404, _brief(payload))
            self._assert_absent(payload, self._markers_b())
            record = self.service.pilot_invites.get_invite(
                w['alias_b'], w['invite_b_resend'])
            self.assertEqual(record['resend_count'], 0)
            self.assertEqual(record['status'], 'active')
            status, own_b, _ = self._request(
                'POST', f'/api/pilot/invites/{w["invite_b_resend"]}/resend',
                body={}, cookie=cookie_b)
            self.assertEqual(status, 200, _brief(own_b))
            self.assertEqual(own_b['invite']['tenant_id'], w['tenant_b'])
            self.assertEqual(own_b['invite']['resend_count'], 1)
            self._assert_absent(own_b, self._markers_a())
            self.assertEqual(self.service.pilot_invites.get_invite(
                w['alias_a'], w['invite_a'])['resend_count'], 0)

        @register(('post', '/api/pilot/invites/{invite_id}/revoke'))
        def check_revoke_invite():
            status, payload, _ = self._request(
                'POST', f'/api/pilot/invites/{w["invite_b_revoke"]}/revoke',
                body={}, cookie=cookie_a)
            self.assertEqual(status, 404, _brief(payload))
            self._assert_absent(payload, self._markers_b())
            record = self.service.pilot_invites.get_invite(
                w['alias_b'], w['invite_b_revoke'])
            self.assertEqual(record['status'], 'active')
            self.assertFalse(record['is_revoked'])
            status, own_b, _ = self._request(
                'POST', f'/api/pilot/invites/{w["invite_b_revoke"]}/revoke',
                body={}, cookie=cookie_b)
            self.assertEqual(status, 200, _brief(own_b))
            self.assertEqual(own_b['invite']['tenant_id'], w['tenant_b'])
            self.assertEqual(own_b['invite']['status'], 'revoked')
            self.assertTrue(own_b['invite']['is_revoked'])
            self._assert_absent(own_b, self._markers_a())
            self.assertEqual(self.service.pilot_invites.get_invite(
                w['alias_a'], w['invite_a'])['status'], 'active')

        @register(('post', '/api/pilot/login'))
        def check_login():
            status, payload, _ = self._request(
                'POST', '/api/pilot/login',
                body={'email': EMAIL_A, 'password': 'wrong-a469-password'},
                cookie='')
            self.assertEqual(status, 401, _brief(payload))
            self.assertEqual(payload['error'], 'Invalid email or password')
            self.assertNotIn(EMAIL_A, json.dumps(payload))
            status, payload_a, headers_a = self._request(
                'POST', '/api/pilot/login',
                body={'email': EMAIL_A, 'password': PASSWORD_A,
                      'tenant_id': w['tenant_b']}, cookie='')
            self.assertEqual(status, 200, _brief(payload_a))
            self.assertEqual(payload_a['principal']['tenant_id'],
                             w['tenant_a'])
            self.assertEqual(payload_a['principal']['email'], EMAIL_A)
            self._assert_absent(payload_a, self._markers_b())
            self.assertIn('Set-Cookie', headers_a)
            status, payload_b, headers_b = self._request(
                'POST', '/api/pilot/login',
                body={'email': EMAIL_B, 'password': PASSWORD_B}, cookie='')
            self.assertEqual(status, 200, _brief(payload_b))
            self.assertEqual(payload_b['principal']['tenant_id'],
                             w['tenant_b'])
            self._assert_absent(payload_b, self._markers_a())
            self.assertIn('Set-Cookie', headers_b)
            fresh_a = headers_a['Set-Cookie'].split(';', 1)[0]
            status, session_a, _ = self._request(
                'GET', '/api/pilot/session', cookie=fresh_a)
            self.assertEqual(status, 200, _brief(session_a))
            self.assertEqual(session_a['principal']['tenant_id'],
                             w['tenant_a'])

        @register(('post', '/api/pilot/logout'))
        def check_logout():
            extra_cookie_a = self._login(EMAIL_A, PASSWORD_A,
                                         w['tenant_a'])
            self.assertNotEqual(extra_cookie_a, cookie_a)
            status, payload, headers = self._request(
                'POST', '/api/pilot/logout', body={},
                cookie=extra_cookie_a)
            self.assertEqual(status, 200, _brief(payload))
            self.assertEqual(payload['status'], 'signed_out')
            self.assertIn('atlasiq_pilot_session=;',
                          headers.get('Set-Cookie', ''))
            status, denied, _ = self._request(
                'GET', '/api/pilot/session', cookie=extra_cookie_a)
            self.assertEqual(status, 401, _brief(denied))
            self.assertEqual(denied['error'], PROTECTED_MESSAGE)
            # Logout is session-local, not tenant-wide: other sessions work.
            status, still_a, _ = self._request(
                'GET', '/api/pilot/session', cookie=cookie_a)
            self.assertEqual(status, 200, _brief(still_a))
            self.assertEqual(still_a['principal']['tenant_id'], w['tenant_a'])
            status, still_b, _ = self._request(
                'GET', '/api/pilot/session', cookie=cookie_b)
            self.assertEqual(status, 200, _brief(still_b))
            self.assertEqual(still_b['principal']['tenant_id'], w['tenant_b'])

        @register(('post', '/api/pilot/password-resets'))
        def check_request_reset():
            status, payload, _ = self._request(
                'POST', '/api/pilot/password-resets',
                body={'account_label': ACCOUNT_POST}, cookie=cookie_a)
            self.assertEqual(status, 201, _brief(payload))
            self.assertEqual(payload['reset']['tenant_id'], w['tenant_a'])
            self.assertTrue(isinstance(payload['reset_token'], str)
                            and payload['reset_token'])
            self.assertFalse(payload['email_sent'])
            self.assertFalse(payload['notification_sent'])
            self.assertEqual(payload['external_calls'], 0)
            self._assert_absent(payload, self._markers_b())
            before_b = len(self.service.pilot_password_resets.list_resets(
                w['alias_b'])['items'])
            status, rejected, _ = self._request(
                'POST', '/api/pilot/password-resets',
                body={'account_label': ACCOUNT_POST,
                      'tenant_id': w['tenant_b']}, cookie=cookie_a)
            self.assertEqual(status, 422, _brief(rejected))
            self.assertEqual(rejected['error'],
                             'Unsupported fields are not accepted')
            self.assertEqual(len(self.service.pilot_password_resets.list_resets(
                w['alias_b'])['items']), before_b)

        @register(('post', '/api/pilot/password-resets/consume'))
        def check_consume_reset():
            status, payload, _ = self._request(
                'POST', '/api/pilot/password-resets/consume',
                body={'reset_token': w['reset_b']}, cookie=cookie_a)
            self.assertEqual(status, 401, _brief(payload))
            self.assertEqual(payload['error'],
                             'Invalid or expired reset token')
            self._assert_absent(payload, self._markers_b())
            self.assertEqual(self.service.pilot_password_resets.verify_reset(
                w['reset_b'])['tenant_id'], w['alias_b'])
            status, own_b, _ = self._request(
                'POST', '/api/pilot/password-resets/consume',
                body={'reset_token': w['reset_b']}, cookie=cookie_b)
            self.assertEqual(status, 200, _brief(own_b))
            self.assertEqual(own_b['reset']['tenant_id'], w['tenant_b'])
            self._assert_absent(own_b, self._markers_a())
            status, replay, _ = self._request(
                'POST', '/api/pilot/password-resets/consume',
                body={'reset_token': w['reset_b']}, cookie=cookie_b)
            self.assertEqual(status, 401, _brief(replay))
            status, own_a, _ = self._request(
                'POST', '/api/pilot/password-resets/consume',
                body={'reset_token': w['reset_a']}, cookie=cookie_a)
            self.assertEqual(status, 200, _brief(own_a))
            self.assertEqual(own_a['reset']['tenant_id'], w['tenant_a'])

        @register(('post', '/api/pilot/readings'))
        def check_add_reading():
            status, payload, _ = self._request(
                'POST', '/api/pilot/readings',
                body={**self._reading_body(SITE_A_POST, 184000),
                      'tenant_id': w['tenant_b'], 'actor': EMAIL_B},
                cookie=cookie_a)
            self.assertEqual(status, 201, _brief(payload))
            record = payload['reading']
            self.assertEqual(record['tenant_id'], w['tenant_a'])
            self.assertEqual(record['actor'], EMAIL_A)
            self.assertEqual(record['site_id'], SITE_A_POST)
            self._assert_absent(payload, self._markers_b())
            self.assertEqual(self.service.pilot_store.list_readings(
                w['tenant_b'], SITE_A_POST), [])
            self.assertEqual(len(self.service.pilot_store.list_readings(
                w['tenant_a'], SITE_A_POST)), 1)

        @register(('post', '/api/pilot/readings/import'))
        def check_import_readings():
            status, payload, _ = self._request(
                'POST', '/api/pilot/readings/import',
                raw=w['csv_text'].encode('utf-8'),
                content_type='text/csv', cookie=cookie_a)
            self.assertEqual(status, 201, _brief(payload))
            self.assertEqual(payload['imported'], 1)
            self.assertEqual(payload['sites'], [SITE_A_CSV])
            self.assertEqual(len(payload['readings']), 1)
            self.assertEqual(payload['readings'][0]['tenant_id'],
                             w['tenant_a'])
            self._assert_absent(payload, self._markers_b())
            self.assertEqual(self.service.pilot_store.list_readings(
                w['tenant_b'], SITE_A_CSV), [])
            self.assertEqual(len(self.service.pilot_store.list_readings(
                w['tenant_a'], SITE_A_CSV)), 1)

        self.assertEqual(set(checks), set(actual),
                         'every pilot operation needs an explicit check')
        self.assertEqual(len(checks), 29)
        for operation in sorted(checks):
            with self.subTest(operation=_op_label(operation)):
                checks[operation]()


if __name__ == '__main__':
    unittest.main()
