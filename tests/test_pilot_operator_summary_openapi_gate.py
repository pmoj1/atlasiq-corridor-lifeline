"""A530 contract gate for GET /api/pilot/operator-summary in pilot-openapi.json.

Static + synthetic loopback only: temp private SQLite, test-only local account,
deterministic synthetic watcher/mirror rows; no real customers, suppliers,
roads, contacts, secrets, email, provider/LLM/network calls, deployment or
external actions. Proves the A528 read-only operator-summary HTTP route is
documented with the exact observed response/error shape, cookieAuth-only
security, and no invented request/response fields; legacy docs/api/openapi.json
does not mirror pilot routes. **NOT YET READY FOR PILOTS** retained.
"""
from datetime import datetime, timezone
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import re
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline import pilot_tenant_audit_mirror as mirror
from corridor_lifeline.mining_server import MiningService

ROOT = Path(__file__).resolve().parents[1]
PILOT_SPEC = ROOT / 'docs' / 'api' / 'pilot-openapi.json'
LEGACY_SPEC = ROOT / 'docs' / 'api' / 'openapi.json'
PINNED_OPERATION = ('get', '/api/pilot/operator-summary')
PINNED_RESPONSE_CODES = {'200', '400', '401', '403', '404', '429', '503'}
EMAIL = 'synthetic.a530.summary@example.invalid'
PASSWORD = 'synthetic-a530-password-1'
PASSWORD_HASH_ITERATIONS = 1000
FIXED_NOW = datetime(2026, 12, 23, 3, 20, 0, tzinfo=timezone.utc)
TOP_LEVEL_KEYS = {
    'format', 'version', 'tenant_id', 'evaluated_at', 'scope',
    'overall_status', 'section_order', 'section_count', 'sections', 'counts',
    'labels', 'read_only', 'mutation_performed', 'external_calls',
    'network_used', 'llm_used', 'synthetic_only',
    'modelled_labels_preserved', 'pilot_ready', 'not_yet_ready_for_pilots',
    'notice',
}


def resolve_ref(spec, schema):
    seen = set()
    while isinstance(schema, dict) and '$ref' in schema:
        ref = schema['$ref']
        assert isinstance(ref, str) and ref.startswith('#/'), ref
        assert ref not in seen, ref
        seen.add(ref)
        node = spec
        for raw in ref[2:].split('/'):
            part = raw.replace('~1', '/').replace('~0', '~')
            assert isinstance(node, dict) and part in node, ref
            node = node[part]
        schema = node
    return schema


def type_matches(value, expected):
    if isinstance(expected, list):
        return any(type_matches(value, item) for item in expected)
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


class PilotOperatorSummaryOpenApiGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spec = json.loads(PILOT_SPEC.read_text(encoding='utf-8'))
        cls.legacy = json.loads(LEGACY_SPEC.read_text(encoding='utf-8'))

    def validate_schema(self, schema, value, path='$'):
        schema = resolve_ref(self.spec, schema)
        if 'anyOf' in schema:
            failures = []
            for option in schema['anyOf']:
                try:
                    self.validate_schema(option, value, path)
                    return
                except AssertionError as exc:
                    failures.append(str(exc))
            self.fail(f'{path}: value does not match anyOf: {failures[:2]}')
        if 'const' in schema:
            self.assertEqual(value, schema['const'], path)
        if 'enum' in schema:
            self.assertIn(value, schema['enum'], path)
        expected_type = schema.get('type')
        if expected_type is not None:
            self.assertTrue(type_matches(value, expected_type),
                            f'{path}: {value!r} does not match {expected_type}')
        if isinstance(value, dict):
            if 'properties' in schema:
                props = schema['properties']
                required = set(schema.get('required') or ())
                self.assertLessEqual(set(value), set(props),
                                     f'{path}: undocumented fields '
                                     f'{sorted(set(value) - set(props))}')
                self.assertLessEqual(required, set(value),
                                     f'{path}: missing required '
                                     f'{sorted(required - set(value))}')
                for key, item in value.items():
                    self.validate_schema(props[key], item, f'{path}.{key}')
        elif isinstance(value, list):
            if 'items' in schema:
                for index, item in enumerate(value):
                    self.validate_schema(schema['items'], item,
                                         f'{path}[{index}]')
        elif isinstance(value, str):
            if 'minLength' in schema:
                self.assertGreaterEqual(len(value), schema['minLength'], path)
            if schema.get('format') == 'date-time':
                parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
                self.assertIsNotNone(parsed.tzinfo, path)
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            if 'minimum' in schema:
                self.assertGreaterEqual(value, schema['minimum'], path)

    def test_contract_path_request_response_and_legacy_audit(self):
        pilot_paths = set(self.spec['paths'])
        legacy_paths = set(self.legacy['paths'])
        self.assertIn('/api/pilot/operator-summary', pilot_paths)
        self.assertFalse(any(path.startswith('/api/pilot/')
                             for path in legacy_paths))
        self.assertNotIn('/api/pilot/operator-summary', legacy_paths)
        item = self.spec['paths']['/api/pilot/operator-summary']
        self.assertEqual(set(item), {'get'})
        operation = item['get']
        self.assertNotIn('requestBody', operation)
        self.assertFalse(operation.get('parameters'))
        self.assertEqual(operation.get('security'), [{'cookieAuth': []}])
        self.assertEqual(operation.get('tags'), ['pilot-operator-summary'])
        self.assertTrue(operation.get('summary'))
        self.assertIn('authenticated pilot session',
                      operation.get('description', ''))
        self.assertIn('read-only', operation.get('description', '').lower())
        self.assertEqual(set(operation['responses']),
                         PINNED_RESPONSE_CODES)
        for code, response in operation['responses'].items():
            self.assertTrue(response.get('description'), code)
            media = response['content']['application/json']
            if code == '200':
                self.assertEqual(
                    media['schema']['$ref'],
                    '#/components/schemas/OperatorSummaryResponse')
            else:
                self.assertEqual(
                    media['schema']['$ref'], '#/components/schemas/Error')
        schema = self.spec['components']['schemas'][
            'OperatorSummaryResponse']
        self.assertEqual(schema['type'], 'object')
        self.assertEqual(schema['required'], list(schema['properties']))
        self.assertEqual(set(schema['properties']), TOP_LEVEL_KEYS)
        sections_schema = resolve_ref(
            self.spec, schema['properties']['sections'])
        self.assertEqual(
            set(sections_schema['properties']),
            {'agents', 'health', 'audit_integrity'})
        self.assertEqual(
            sections_schema['properties']['agents']['$ref'],
            '#/components/schemas/OperatorAgentsSection')
        self.assertEqual(
            sections_schema['properties']['health']['$ref'],
            '#/components/schemas/OperatorHealthSection')
        self.assertEqual(
            sections_schema['properties']['audit_integrity']['$ref'],
            '#/components/schemas/OperatorAuditIntegritySection')
        agents_section = resolve_ref(
            self.spec, sections_schema['properties']['agents'])
        agents_summary = agents_section['properties']['summary']['anyOf'][0]
        self.assertEqual(agents_summary['$ref'],
                         '#/components/schemas/AgentSummaryResponse')
        error = self.spec['components']['schemas']['Error']
        self.assertLessEqual({'error', 'request_id'},
                             set(error.get('required') or ()))

    def test_live_route_response_and_errors_match_documented_schema(self):
        with tempfile.TemporaryDirectory() as tmp:
            service = MiningService(
                tmp, '', auth_iterations=PASSWORD_HASH_ITERATIONS)
            self.addCleanup(service.close)
            service.operator_summary._now = lambda: FIXED_NOW
            tenant = service.auth.create_tenant('Synthetic A530 Operator')
            service.auth.create_user(tenant, EMAIL, PASSWORD, 'admin')
            pilot_path = Path(tmp, 'pilot.sqlite3')
            # Synthetic populated signal + audit mirror entry for this tenant.
            service.agent_facade.signal_watcher.ingest_deterministic(
                tenant, 'unstructured_notice', {
                    'source_id': 'SYNTHETIC-A530-1',
                    'title': 'Synthetic A530 escorted-only notice',
                    'corridor_label': 'Synthetic Corridor A530',
                    'text': 'Synthetic escorted-only fixture for A530.',
                }, corridor_labels=['Synthetic Corridor A530'],
                source_label='Synthetic A530 source',
                licence_label='Synthetic licence not verified')
            mirror_store = mirror.PilotTenantAuditMirror(
                str(pilot_path), now=lambda: FIXED_NOW.timestamp())
            try:
                mirror_store.append_event(
                    tenant, source_module='pilot_signal_watcher',
                    source_event_id='a530-1', action='state_changed',
                    actor='synthetic-a530', at=FIXED_NOW,
                    detail={'from_state': 'detected', 'to_state': 'active'})
            finally:
                mirror_store.close()
            server = ThreadingHTTPServer(
                ('127.0.0.1', 0), service.handler())
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            self.addCleanup(lambda: (server.shutdown(), server.server_close(),
                                     thread.join()))
            base = f'http://127.0.0.1:{server.server_port}'

            def request(path, *, cookie='', method='GET', host=None):
                headers = {'Origin': base, 'X-AtlasIQ-Token': service.csrf}
                if host:
                    headers['Host'] = host
                if cookie:
                    headers['Cookie'] = cookie
                req = Request(base + path, headers=headers, method=method)
                try:
                    response = urlopen(req, timeout=10)
                except HTTPError as exc:
                    response = exc
                raw = response.read()
                payload = json.loads(raw) if raw else None
                return response.status, payload, response.headers

            def post_login():
                body = json.dumps(
                    {'email': EMAIL, 'password': PASSWORD}).encode()
                headers = {
                    'Origin': base, 'X-AtlasIQ-Token': service.csrf,
                    'Content-Type': 'application/json',
                }
                req = Request(
                    base + '/api/pilot/login', data=body, headers=headers,
                    method='POST')
                try:
                    response = urlopen(req, timeout=10)
                except HTTPError as exc:
                    response = exc
                return (response.status, json.loads(response.read()),
                        response.headers)
            status, login, headers = post_login()
            self.assertEqual(status, 200, login)
            cookie = headers['Set-Cookie'].split(';', 1)[0]

            before = pilot_path.read_bytes()
            status, payload, headers = request(
                '/api/pilot/operator-summary', cookie=cookie)
            self.assertEqual(status, 200, payload)
            operation = self.spec['paths'][
                '/api/pilot/operator-summary']['get']
            self.validate_schema(
                operation['responses']['200']['content']['application/json'][
                    'schema'], payload, 'GET /api/pilot/operator-summary 200')
            self.assertEqual(payload['tenant_id'], tenant)
            self.assertEqual(payload['format'],
                             'atlasiq-pilot-operator-summary')
            self.assertEqual(payload['version'], 1)
            self.assertEqual(payload['scope'], 'tenant')
            self.assertIs(payload['read_only'], True)
            self.assertIs(payload['mutation_performed'], False)
            self.assertIs(payload['network_used'], False)
            self.assertIs(payload['llm_used'], False)
            self.assertEqual(payload['external_calls'], 0)
            self.assertIs(payload['pilot_ready'], False)
            self.assertIs(payload['not_yet_ready_for_pilots'], True)
            self.assertEqual(payload['section_order'], [
                'agents', 'health', 'audit_integrity'])
            self.assertEqual(payload['sections']['agents']['status'], 'ok')
            self.assertEqual(
                payload['sections']['audit_integrity']['status'], 'verified')
            self.assertTrue(headers.get('X-Request-ID'))
            self.assertEqual(headers.get('Cache-Control'), 'no-store')
            self.assertEqual(pilot_path.read_bytes(), before)

            # Tenant-confusion query params ignored; same authenticated tenant.
            status_q, payload_q, _ = request(
                '/api/pilot/operator-summary?tenant_id=other-tenant'
                '&principal_tenant=other-tenant', cookie=cookie)
            self.assertEqual(status_q, 200)
            self.assertEqual(payload_q['tenant_id'], tenant)
            self.assertEqual(payload_q, payload)
            self.validate_schema(
                operation['responses']['200']['content']['application/json'][
                    'schema'], payload_q,
                'GET /api/pilot/operator-summary query')

            # Unauthenticated 401 matches documented Error schema + headers.
            status_u, payload_u, headers_u = request(
                '/api/pilot/operator-summary')
            self.assertEqual(status_u, 401)
            self.validate_schema(
                operation['responses']['401']['content']['application/json'][
                    'schema'], payload_u,
                'GET /api/pilot/operator-summary 401')
            self.assertEqual(
                payload_u['error'],
                'Sign in with a pilot account to continue.')
            self.assertEqual(payload_u['request_id'],
                             headers_u.get('X-Request-ID'))

            # Bad Host 403 matches documented Error schema and leaks nothing.
            status_h, payload_h, headers_h = request(
                '/api/pilot/operator-summary', cookie=cookie,
                host='evil.invalid')
            self.assertEqual(status_h, 403)
            self.validate_schema(
                operation['responses']['403']['content']['application/json'][
                    'schema'], payload_h,
                'GET /api/pilot/operator-summary 403')
            self.assertEqual(payload_h['request_id'],
                             headers_h.get('X-Request-ID'))

            # Closed composer storage failure returns documented 503 Error.
            service.operator_summary.close()
            status_s, payload_s, headers_s = request(
                '/api/pilot/operator-summary', cookie=cookie)
            self.assertEqual(status_s, 503)
            self.validate_schema(
                operation['responses']['503']['content']['application/json'][
                    'schema'], payload_s,
                'GET /api/pilot/operator-summary 503')
            self.assertEqual(payload_s['error'], 'Storage unavailable')
            self.assertEqual(payload_s['request_id'],
                             headers_s.get('X-Request-ID'))
            self.assertNotIn(tmp, json.dumps(payload_s))
            self.assertIsNone(re.search(
                r'(?i)(?:Traceback|sqlite3|OperationalError|password)',
                json.dumps(payload_s)))


if __name__ == '__main__':
    unittest.main()
