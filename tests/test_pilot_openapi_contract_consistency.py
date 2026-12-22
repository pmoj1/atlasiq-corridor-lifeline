"""A132: live pilot API response/error consistency with docs/api/pilot-openapi.json.

Audits existing static OpenAPI guards first: A39 schema completeness
(test_pilot_openapi_schema_completeness.py) checks every documented operation
exists/refs/security/error-envelope shapes; A82 route inventory
(test_pilot_openapi_route_inventory.py) checks Handler AST literals and live
auth/CSRF statuses; A61 error contract checks generic status/header/no-leak
errors; A77 validates live runway option responses. Uncovered gap: no focused
live test validates the documented success/error JSON schema and status for
every documented /api/pilot/* operation on synthetic loopback requests.

Synthetic temp SQLite + loopback only; stdlib-only local test.
"""
from datetime import datetime, timedelta, timezone
import json
import re
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline import fuel_ingestion
from corridor_lifeline.mining_server import MiningService

ROOT = Path(__file__).resolve().parents[1]
SPEC_PATH = ROOT / 'docs' / 'api' / 'pilot-openapi.json'
EMAIL = 'synthetic.contract@example.invalid'
PASSWORD = 'synthetic-contract-password-1'
SECRET_SITE = 'SECRET-INVALID-SITE-9137'
SECRET_CSV_SITE = 'SECRET-CSV-SITE-9137'
SECRET_MARKERS = ('SECRET-INVALID-SITE-9137', 'SECRET-CSV-SITE-9137',
                  'synthetic-contract-password-1', 'synthetic.contract@example.invalid')
LEAK_MARKERS = ('Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError')


def resolve_ref(spec, schema):
    seen = set()
    while isinstance(schema, dict) and '$ref' in schema:
        ref = schema['$ref']
        assert ref.startswith('#/') and ref not in seen, ref
        seen.add(ref)
        node = spec
        for part in ref[2:].split('/'):
            part = part.replace('~1', '/').replace('~0', '~')
            assert isinstance(node, dict) and part in node, ref
            node = node[part]
        schema = node
    return schema


def json_type_matches(value, expected):
    if expected == 'null':
        return value is None
    if expected == 'boolean':
        return isinstance(value, bool)
    if expected == 'integer':
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == 'number':
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == 'string':
        return isinstance(value, str)
    if expected == 'array':
        return isinstance(value, list)
    if expected == 'object':
        return isinstance(value, dict)
    raise AssertionError(f'unsupported schema type {expected!r}')


class PilotOpenApiContractConsistencyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spec = json.loads(SPEC_PATH.read_text(encoding='utf-8'))
        cls.documented = {}
        for path, item in cls.spec['paths'].items():
            if not path.startswith('/api/pilot/'):
                continue
            for method, operation in item.items():
                if method in ('get', 'post', 'put', 'patch', 'delete', 'head', 'options'):
                    cls.documented[(method, path)] = operation

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.service = MiningService(self.tmp.name, '', auth_iterations=1000)
        self.addCleanup(self.service.close)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.tenant = self.service.auth.create_tenant('Synthetic Contract Operator')
        self.service.auth.create_user(self.tenant, EMAIL, PASSWORD, 'admin')

    def _stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def request(self, method, path, *, body=None, raw=None, content_type=None,
                cookie='', csrf=True, origin=True, extra=None):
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
            data = json.dumps(body).encode('utf-8')
            headers['Content-Type'] = content_type or 'application/json'
        headers.update(extra or {})
        req = Request(self.base + path, data=data, headers=headers, method=method)
        try:
            resp = urlopen(req, timeout=5)
        except HTTPError as exc:
            resp = exc
        raw_body = resp.read()
        ctype = resp.headers.get('Content-Type') or ''
        if 'json' in ctype:
            payload = json.loads(raw_body) if raw_body else None
        else:
            payload = raw_body
        return resp.status, payload, resp.headers

    def login(self):
        status, payload, headers = self.request(
            'POST', '/api/pilot/login', body={'email': EMAIL, 'password': PASSWORD},
            cookie='')
        self.assertEqual(status, 200, payload)
        return headers['Set-Cookie'].split(';', 1)[0]

    def assert_schema(self, schema, value, path='$'):
        schema = resolve_ref(self.spec, schema)
        if 'const' in schema:
            self.assertEqual(value, schema['const'], path)
        if 'enum' in schema:
            self.assertIn(value, schema['enum'], path)
        expected_type = schema.get('type')
        if expected_type is not None:
            allowed = expected_type if isinstance(expected_type, list) else [expected_type]
            self.assertTrue(any(json_type_matches(value, item) for item in allowed),
                            f'{path}: {value!r} is not {allowed}')
        if isinstance(value, dict):
            if 'properties' in schema:
                properties = schema['properties']
                self.assertLessEqual(set(value), set(properties),
                                     f'{path}: undocumented fields {sorted(set(value) - set(properties))}')
                for required in schema.get('required', []):
                    self.assertIn(required, value, f'{path}: missing required {required}')
                for key, item in value.items():
                    self.assert_schema(properties[key], item, f'{path}.{key}')
            elif schema.get('type') == 'object' and schema.get('additionalProperties') is False:
                self.assertEqual(value, {}, path)
        elif isinstance(value, list):
            if 'items' in schema:
                for index, item in enumerate(value):
                    self.assert_schema(schema['items'], item, f'{path}[{index}]')
        elif isinstance(value, str):
            if 'minLength' in schema:
                self.assertGreaterEqual(len(value), schema['minLength'], path)
            if 'pattern' in schema:
                self.assertRegex(value, schema['pattern'], path)
            if schema.get('format') == 'date-time':
                parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
                self.assertIsNotNone(parsed.tzinfo, path)
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            if 'minimum' in schema:
                self.assertGreaterEqual(value, schema['minimum'], path)
            if 'maximum' in schema:
                self.assertLessEqual(value, schema['maximum'], path)

    def response_schema(self, operation, status):
        response = operation['responses'][str(status)]
        content = response.get('content') or {}
        media = content.get('application/json') or content.get('text/csv')
        self.assertIsInstance(media, dict, f'missing documented content for {status}')
        self.assertIn('schema', media)
        return media['schema'], ('json' if 'application/json' in content else 'text/csv')

    def assert_error_response(self, response, operation, expected_status):
        status, payload, headers = response
        self.assertEqual(status, expected_status, payload)
        self.assertIn(str(expected_status), operation['responses'])
        schema, kind = self.response_schema(operation, expected_status)
        self.assertEqual(kind, 'json')
        self.assertIsInstance(payload, dict)
        self.assert_schema(schema, payload, 'error')
        self.assertTrue(headers.get('Content-Type', '').startswith('application/json'))
        self.assertIn('error', payload)
        self.assertEqual(payload.get('request_id'), headers.get('X-Request-ID'))
        self.assertRegex(payload.get('request_id') or '', r'^[0-9a-f]{32}$')
        blob = json.dumps(payload)
        for marker in LEAK_MARKERS:
            self.assertNotIn(marker, blob)
        for secret in SECRET_MARKERS + (self.service.csrf,):
            self.assertNotIn(secret, blob)
        return payload

    def test_every_documented_pilot_operation_valid_response_matches_openapi(self):
        self.assertEqual(len(self.documented), 29)
        visited = set()

        def call(method, path, expected_status, *, doc_path=None, **kwargs):
            key = (method, doc_path or path)
            op = self.documented[key]
            status, payload, headers = self.request(method.upper(), path, **kwargs)
            self.assertEqual(status, expected_status, payload)
            self.assertIn(str(expected_status), op['responses'])
            schema, kind = self.response_schema(op, expected_status)
            if kind == 'json':
                self.assertIn('application/json', headers.get('Content-Type', ''))
                self.assert_schema(schema, payload, f'{method} {path}')
            else:
                self.assertIn('text/csv', headers.get('Content-Type', ''))
                csv_text = payload.decode('utf-8') if isinstance(payload, bytes) else payload
                self.assert_schema(schema, csv_text, f'{method} {path}')
            visited.add(key)
            return payload, headers

        # 1) Public CSRF bootstrap (no cookie/CSRF required).
        csrf_payload, _ = call('get', '/api/pilot/csrf', 200, cookie='', csrf=False, origin=False)
        self.assertEqual(csrf_payload['csrf_token'], self.service.csrf)

        # 2) Login (CSRF required, no cookie) and capture session cookie.
        login_payload, login_headers = call(
            'post', '/api/pilot/login', 200,
            body={'email': EMAIL, 'password': PASSWORD}, cookie='')
        cookie = login_headers['Set-Cookie'].split(';', 1)[0]
        self.assertEqual(login_payload['principal']['tenant_id'], self.tenant)

        # 3) Session, then create readings for all read/export/delete paths.
        session_payload, _ = call('get', '/api/pilot/session', 200, cookie=cookie)
        self.assertEqual(session_payload['principal']['email'], EMAIL)
        agent_payload, _ = call('get', '/api/pilot/agents', 200, cookie=cookie)
        self.assertEqual(agent_payload['tenant_id'], self.tenant)
        operator_payload, _ = call('get', '/api/pilot/operator-summary', 200, cookie=cookie)
        self.assertEqual(operator_payload['tenant_id'], self.tenant)
        measured = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
        created, _ = call('post', '/api/pilot/readings', 201, cookie=cookie, body={
            'site_id': 'site-main', 'measured_at': measured,
            'tank_capacity_l': 500000, 'fuel_level_l': 185000,
            'burn_lph': 4200, 'reserve_l': 50000,
        })
        reading_id = created['reading']['id']
        self.assertEqual(created['reading']['tenant_id'], self.tenant)

        csv_text = (','.join(fuel_ingestion.TEMPLATE_HEADER) + '\n'
                    + f'site-import,{measured},500000,185000,4200,50000,,,\n')
        imported, _ = call('post', '/api/pilot/readings/import', 201, cookie=cookie,
                           raw=csv_text.encode('utf-8'), content_type='text/csv')
        self.assertEqual(imported['imported'], 1)
        self.assertEqual(imported['row_errors'], [])
        self.assertEqual(imported['duplicates'], [])

        feedback_created, _ = call(
            'post', '/api/pilot/feedback', 201, cookie=cookie,
            body={'category': 'bug', 'message': 'Synthetic contract feedback message',
                  'title': 'Synthetic contract title'})
        feedback_id = feedback_created['feedback']['id']
        feedback_updated, _ = call(
            'post', '/api/pilot/feedback/status', 200, cookie=cookie,
            body={'feedback_id': feedback_id, 'status': 'triaged'})
        self.assertEqual(feedback_updated['feedback']['status'], 'triaged')
        feedback_list, _ = call('get', '/api/pilot/feedback', 200, cookie=cookie)
        self.assertGreaterEqual(feedback_list['count'], 1)
        feedback_summary, _ = call('get', '/api/pilot/feedback/summary', 200, cookie=cookie)
        self.assertEqual(feedback_summary['total'], 1)

        readings, _ = call('get', '/api/pilot/readings', 200, cookie=cookie)
        self.assertGreaterEqual(readings['count'], 2)
        reading, _ = call('get', f'/api/pilot/readings/{reading_id}', 200, doc_path='/api/pilot/readings/{reading_id}', cookie=cookie)
        self.assertEqual(reading['id'], reading_id)
        runway_payload, _ = call('get', '/api/pilot/sites/site-main/runway', 200, doc_path='/api/pilot/sites/{site_id}/runway', cookie=cookie)
        self.assertEqual(runway_payload['site_id'], 'site-main')
        sites, _ = call('get', '/api/pilot/sites', 200, cookie=cookie)
        self.assertEqual({item['site_id'] for item in sites['items']}, {'site-main', 'site-import'})
        corridors, _ = call('get', '/api/pilot/corridors', 200, cookie=cookie)
        self.assertEqual(corridors['route'], 'corridors')
        self.assertEqual(corridors['tenant_id'], self.tenant)
        self.assertIn('provenance', corridors)
        self.assertIn('stale', corridors)
        weather, _ = call('get', '/api/pilot/weather', 200, cookie=cookie)
        self.assertEqual(weather['route'], 'weather')
        self.assertEqual(weather['tenant_id'], self.tenant)
        self.assertIn('datasets', weather)
        hazards, _ = call('get', '/api/pilot/hazards', 200, cookie=cookie)
        self.assertEqual(hazards['route'], 'hazards')
        self.assertEqual(hazards['tenant_id'], self.tenant)
        self.assertIn('layers', hazards)

        for path, doc_path in (
                ('/api/pilot/sites/site-main/export.csv', '/api/pilot/sites/{site_id}/export.csv'),
                ('/api/pilot/export.csv', '/api/pilot/export.csv')):
            csv_payload, _ = call('get', path, 200, doc_path=doc_path, cookie=cookie)
            rows, errors = fuel_ingestion.parse_csv(
                csv_payload.decode('utf-8') if isinstance(csv_payload, bytes) else csv_payload)
            self.assertEqual(errors, [])
            self.assertTrue(rows)

        audit_payload, _ = call('get', '/api/pilot/audit', 200, cookie=cookie)
        self.assertTrue(audit_payload['items'])
        self.assertTrue(audit_payload['auth_entries'])

        invite_created, _ = call(
            'post', '/api/pilot/invites', 201, cookie=cookie,
            body={'role': 'member'})
        self.assertIs(invite_created['email_sent'], False)
        self.assertEqual(invite_created['delivery_status'], 'not_sent')
        invite_id = invite_created['invite']['invite_id']
        invite_list, _ = call(
            'get', '/api/pilot/invites', 200, cookie=cookie)
        self.assertGreaterEqual(invite_list['count'], 1)
        invite_resent, _ = call(
            'post', f'/api/pilot/invites/{invite_id}/resend', 200,
            doc_path='/api/pilot/invites/{invite_id}/resend', cookie=cookie,
            body={})
        self.assertNotEqual(invite_resent['invite_token'],
                            invite_created['invite_token'])
        invite_revoked, _ = call(
            'post', f'/api/pilot/invites/{invite_id}/revoke', 200,
            doc_path='/api/pilot/invites/{invite_id}/revoke', cookie=cookie,
            body={})
        self.assertEqual(invite_revoked['invite']['status'], 'revoked')
        reset_requested, _ = call(
            'post', '/api/pilot/password-resets', 201, cookie=cookie,
            body={'account_label': 'Synthetic Contract Account'})
        self.assertIs(reset_requested['account_lookup_performed'], False)
        reset_consumed, _ = call(
            'post', '/api/pilot/password-resets/consume', 200, cookie=cookie,
            body={'reset_token': reset_requested['reset_token']})
        self.assertEqual(reset_consumed['reset']['status'], 'consumed')

        deleted, _ = call('delete', '/api/pilot/sites/site-import/readings', 200,
                          doc_path='/api/pilot/sites/{site_id}/readings',
                          cookie=cookie, body={'confirm': 'site-import'})
        self.assertEqual(deleted['status'], 'deleted')
        self.assertEqual(deleted['deleted_count'], 1)

        logout_payload, logout_headers = call(
            'post', '/api/pilot/logout', 200, cookie=cookie, body={})
        self.assertEqual(logout_payload['status'], 'signed_out')
        self.assertIn('Max-Age=0', logout_headers.get('Set-Cookie', ''))

        self.assertEqual(visited, set(self.documented))
        self.assertEqual({method for method, _path in visited}, {'get', 'post', 'delete'})

    def test_every_documented_pilot_operation_invalid_request_matches_error_schema_and_no_leak(self):
        self.assertEqual(len(self.documented), 29)
        measured = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
        cookie = self.login()
        # Requests are deliberately invalid and must not create readings/data.
        cases = {
            ('get', '/api/pilot/csrf'): (
                '/api/pilot/csrf', 403,
                dict(cookie='', csrf=False, origin=False, extra={'Host': 'evil.test'})),
            ('post', '/api/pilot/login'): (
                '/api/pilot/login', 401,
                dict(cookie='', body={'email': EMAIL, 'password': 'wrong-synthetic-password'})),
            ('post', '/api/pilot/logout'): (
                '/api/pilot/logout', 400,
                dict(cookie='', raw=b'not-json', content_type='application/json')),
            ('get', '/api/pilot/session'): (
                '/api/pilot/session', 401, dict(cookie='')),
            ('get', '/api/pilot/agents'): (
                '/api/pilot/agents', 401, dict(cookie='')),
            ('get', '/api/pilot/operator-summary'): (
                '/api/pilot/operator-summary', 401, dict(cookie='')),
            ('get', '/api/pilot/sites'): (
                '/api/pilot/sites', 401, dict(cookie='')),
            ('get', '/api/pilot/readings'): (
                '/api/pilot/readings?limit=0', 422, dict(cookie=cookie)),
            ('post', '/api/pilot/readings'): (
                '/api/pilot/readings', 422,
                dict(cookie=cookie, body={
                    'site_id': SECRET_SITE, 'measured_at': measured,
                    'tank_capacity_l': 500000, 'fuel_level_l': 185000,
                    'burn_lph': 0, 'reserve_l': 50000})),
            ('post', '/api/pilot/readings/import'): (
                '/api/pilot/readings/import', 422,
                dict(cookie=cookie, content_type='text/csv', raw=(
                    ','.join(fuel_ingestion.TEMPLATE_HEADER) + '\n'
                    + f'{SECRET_CSV_SITE},{measured},500000,185000,0,50000,,,\n'
                ).encode('utf-8'))),
            ('get', '/api/pilot/readings/{reading_id}'): (
                '/api/pilot/readings/rd_' + '0' * 24, 404, dict(cookie=cookie)),
            ('get', '/api/pilot/audit'): (
                '/api/pilot/audit?limit=0', 422, dict(cookie=cookie)),
            ('get', '/api/pilot/export.csv'): (
                '/api/pilot/export.csv', 404, dict(cookie=cookie)),
            ('delete', '/api/pilot/sites/{site_id}/readings'): (
                '/api/pilot/sites/site-never/readings', 422,
                dict(cookie=cookie, body={})),
            ('get', '/api/pilot/sites/{site_id}/runway'): (
                '/api/pilot/sites/site-never/runway?burn_reduction_pct=0', 422,
                dict(cookie=cookie)),
            ('get', '/api/pilot/sites/{site_id}/export.csv'): (
                '/api/pilot/sites/site-never/export.csv', 404, dict(cookie=cookie)),
            ('get', '/api/pilot/feedback'): (
                '/api/pilot/feedback?status=unknown', 422, dict(cookie=cookie)),
            ('post', '/api/pilot/feedback'): (
                '/api/pilot/feedback', 422,
                dict(cookie=cookie, body={'category': 'unknown-category',
                                          'message': 'Synthetic invalid feedback'})),
            ('get', '/api/pilot/feedback/summary'): (
                '/api/pilot/feedback/summary', 401, dict(cookie='')),
            ('post', '/api/pilot/feedback/status'): (
                '/api/pilot/feedback/status', 422,
                dict(cookie=cookie, body={'feedback_id': 'fb_missing_contract',
                                          'status': 'unknown-status'})),
            ('get', '/api/pilot/corridors'): (
                '/api/pilot/corridors', 401, dict(cookie='')),
            ('get', '/api/pilot/weather'): (
                '/api/pilot/weather', 401, dict(cookie='')),
            ('get', '/api/pilot/hazards'): (
                '/api/pilot/hazards', 401, dict(cookie='')),
            ('get', '/api/pilot/invites'): (
                '/api/pilot/invites?limit=0', 422, dict(cookie=cookie)),
            ('post', '/api/pilot/invites'): (
                '/api/pilot/invites', 422,
                dict(cookie=cookie, body={'role': 'unknown-role'})),
            ('post', '/api/pilot/invites/{invite_id}/resend'): (
                '/api/pilot/invites/inv_' + '0' * 24 + '/resend', 404,
                dict(cookie=cookie, body={})),
            ('post', '/api/pilot/invites/{invite_id}/revoke'): (
                '/api/pilot/invites/inv_' + '0' * 24 + '/revoke', 404,
                dict(cookie=cookie, body={})),
            ('post', '/api/pilot/password-resets'): (
                '/api/pilot/password-resets', 422,
                dict(cookie=cookie, body={'account_label': ''})),
            ('post', '/api/pilot/password-resets/consume'): (
                '/api/pilot/password-resets/consume', 401,
                dict(cookie=cookie, body={'reset_token': 'not-a-valid-token'})),
        }
        self.assertEqual(set(cases), set(self.documented))
        for key in sorted(cases):
            with self.subTest(operation=key):
                concrete, status, kwargs = cases[key]
                operation = self.documented[key]
                response = self.request(key[0].upper(), concrete, **kwargs)
                self.assert_error_response(response, operation, status)
        # Invalid requests created no reading and logged no secret values in errors.
        status, payload, _ = self.request(
            'GET', '/api/pilot/readings', cookie=cookie)
        self.assertEqual(status, 200)
        self.assertEqual(payload['count'], 0)


if __name__ == '__main__':
    unittest.main()
