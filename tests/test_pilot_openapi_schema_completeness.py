"""A39 schema-completeness and security-requirement guard for the pilot OpenAPI.

This test treats `corridor_lifeline/mining_server.py` as server truth and checks
that `docs/api/pilot-openapi.json` is complete and honest:

- every documented operation exists with the method/route implemented by the
  server (exact 28-path / 31-operation contract; no invented operation), has
  summary/tags/responses, and has path parameters matching route placeholders;
- every requestBody has a media schema, every 2xx response that carries a body
  has a media schema, and every `$ref` in the document resolves internally;
- every error response (status >= 400) uses one of the documented error-envelope
  schemas (`Error`, `ReadingValidationError`, `CsvValidationError`,
  `DeleteConfirmationError`) requiring `error` + `request_id`; the documented
  `GET /api/ready` 503 readiness probe is the only exception (uses `Ready`,
  carries `request_id` and no `error` key);
- security requirements match the real route code:
  * public Host-validated probes/bootstrap `/api/health`, `/api/ready` and
    `GET /api/pilot/csrf`: no security;
  * GET pilot data/session routes: `cookieAuth`;
  * POST `/api/pilot/login` and `/api/pilot/logout`: `csrfHeader` required (and
    same-origin Origin enforced by the gateway), no session cookie required
    (logout is idempotent and revokes a supplied cookie when present);
  * POST `/api/pilot/readings`, POST `/api/pilot/readings/import` and DELETE
    `/api/pilot/sites/{site_id}/readings`: BOTH `cookieAuth` and `csrfHeader`
    required in the same OpenAPI security requirement object (AND, not OR).

The guard also spot-checks server-handler source markers so a documented route
cannot silently point at a route/method absent from `mining_server.py`. It is a
static stdlib-only test; no network, package installs, deployment, DNS, secrets,
spend, sign-up, provider calls, buyer contact or customer data are involved.
"""
import json
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT / 'docs' / 'api' / 'pilot-openapi.json'
SERVER = ROOT / 'corridor_lifeline' / 'mining_server.py'

HTTP_METHODS = {'get', 'post', 'put', 'patch', 'delete', 'head', 'options'}
STATUS_RE = re.compile(r'^[1-5][0-9][0-9]$')
ERROR_ENVELOPE_SCHEMAS = {
    'Error', 'ReadingValidationError', 'CsvValidationError', 'DeleteConfirmationError',
    'FeedbackValidationError',
}
# Documented, server-backed readiness exception: 503 carries Ready (checks +
# request_id, no error key), not the usual error envelope.
ERROR_ENVELOPE_EXCEPTIONS = {
    ('get', '/api/ready', '503'): 'Ready',
}

# Exact server-implemented route-method set, verified against mining_server.py:
# _handle_get (/api/health, /api/ready, pilot_get), pilot_get (/api/pilot/*),
# _handle_post (login/logout/readings/import), do_DELETE (site readings).
EXPECTED_OPERATIONS = {
    ('get', '/api/health'),
    ('get', '/api/ready'),
    ('get', '/api/pilot/csrf'),
    ('post', '/api/pilot/login'),
    ('post', '/api/pilot/logout'),
    ('get', '/api/pilot/session'),
    ('get', '/api/pilot/sites'),
    ('get', '/api/pilot/readings'),
    ('post', '/api/pilot/readings'),
    ('get', '/api/pilot/readings/{reading_id}'),
    ('post', '/api/pilot/readings/import'),
    ('get', '/api/pilot/sites/{site_id}/runway'),
    ('get', '/api/pilot/sites/{site_id}/export.csv'),
    ('get', '/api/pilot/export.csv'),
    ('get', '/api/pilot/audit'),
    ('delete', '/api/pilot/sites/{site_id}/readings'),
    ('get', '/api/pilot/feedback'),
    ('post', '/api/pilot/feedback'),
    ('get', '/api/pilot/feedback/summary'),
    ('post', '/api/pilot/feedback/status'),
    ('get', '/api/pilot/agents'),
    ('get', '/api/pilot/operator-summary'),
    ('get', '/api/pilot/corridors'),
    ('get', '/api/pilot/weather'),
    ('get', '/api/pilot/hazards'),
    ('get', '/api/pilot/invites'),
    ('post', '/api/pilot/invites'),
    ('post', '/api/pilot/invites/{invite_id}/resend'),
    ('post', '/api/pilot/invites/{invite_id}/revoke'),
    ('post', '/api/pilot/password-resets'),
    ('post', '/api/pilot/password-resets/consume'),
}

# Server truth security requirements. Each inner dict is one OpenAPI AND
# requirement; a single-entry list means exactly those scheme(s) are required.
EXPECTED_SECURITY = {
    ('get', '/api/health'): [],
    ('get', '/api/ready'): [],
    ('get', '/api/pilot/csrf'): [],
    ('post', '/api/pilot/login'): [{'csrfHeader': []}],
    ('post', '/api/pilot/logout'): [{'csrfHeader': []}],
    ('get', '/api/pilot/session'): [{'cookieAuth': []}],
    ('get', '/api/pilot/sites'): [{'cookieAuth': []}],
    ('get', '/api/pilot/readings'): [{'cookieAuth': []}],
    ('post', '/api/pilot/readings'): [{'cookieAuth': [], 'csrfHeader': []}],
    ('get', '/api/pilot/readings/{reading_id}'): [{'cookieAuth': []}],
    ('post', '/api/pilot/readings/import'): [{'cookieAuth': [], 'csrfHeader': []}],
    ('get', '/api/pilot/sites/{site_id}/runway'): [{'cookieAuth': []}],
    ('get', '/api/pilot/sites/{site_id}/export.csv'): [{'cookieAuth': []}],
    ('get', '/api/pilot/export.csv'): [{'cookieAuth': []}],
    ('get', '/api/pilot/audit'): [{'cookieAuth': []}],
    ('delete', '/api/pilot/sites/{site_id}/readings'): [{'cookieAuth': [], 'csrfHeader': []}],
    ('get', '/api/pilot/feedback'): [{'cookieAuth': []}],
    ('post', '/api/pilot/feedback'): [{'cookieAuth': [], 'csrfHeader': []}],
    ('get', '/api/pilot/feedback/summary'): [{'cookieAuth': []}],
    ('post', '/api/pilot/feedback/status'): [{'cookieAuth': [], 'csrfHeader': []}],
    ('get', '/api/pilot/agents'): [{'cookieAuth': []}],
    ('get', '/api/pilot/operator-summary'): [{'cookieAuth': []}],
    ('get', '/api/pilot/corridors'): [{'cookieAuth': []}],
    ('get', '/api/pilot/weather'): [{'cookieAuth': []}],
    ('get', '/api/pilot/hazards'): [{'cookieAuth': []}],
    ('get', '/api/pilot/invites'): [{'cookieAuth': []}],
    ('post', '/api/pilot/invites'): [{'cookieAuth': [], 'csrfHeader': []}],
    ('post', '/api/pilot/invites/{invite_id}/resend'): [{'cookieAuth': [], 'csrfHeader': []}],
    ('post', '/api/pilot/invites/{invite_id}/revoke'): [{'cookieAuth': [], 'csrfHeader': []}],
    ('post', '/api/pilot/password-resets'): [{'cookieAuth': [], 'csrfHeader': []}],
    ('post', '/api/pilot/password-resets/consume'): [{'cookieAuth': [], 'csrfHeader': []}],
}

# Route-handler source markers in mining_server.py tying each path/method to
# actual implemented route branches (verified against current handler code).
SERVER_ROUTE_MARKERS = {
    ('get', '/api/health'): ("path == '/api/health'",),
    ('get', '/api/ready'): ("path == '/api/ready'",),
    ('get', '/api/pilot/csrf'): ("path == '/api/pilot/csrf'",),
    ('post', '/api/pilot/login'): ("path == '/api/pilot/login'",),
    ('post', '/api/pilot/logout'): ("path == '/api/pilot/logout'",),
    ('get', '/api/pilot/session'): ("path == '/api/pilot/session'",),
    ('get', '/api/pilot/sites'): ("path == '/api/pilot/sites'",),
    ('get', '/api/pilot/readings'): ("path == '/api/pilot/readings'",),
    ('post', '/api/pilot/readings'): ("path == '/api/pilot/readings'",),
    ('get', '/api/pilot/readings/{reading_id}'): (
        "path.startswith('/api/pilot/readings/')",
    ),
    ('post', '/api/pilot/readings/import'): ("path == '/api/pilot/readings/import'",),
    ('get', '/api/pilot/sites/{site_id}/runway'): (
        "path.startswith('/api/pilot/sites/')",
        "parts[1] in ('runway', 'export.csv')",
    ),
    ('get', '/api/pilot/sites/{site_id}/export.csv'): (
        "path.startswith('/api/pilot/sites/')",
        "parts[1] in ('runway', 'export.csv')",
    ),
    ('get', '/api/pilot/export.csv'): ("path == '/api/pilot/export.csv'",),
    ('get', '/api/pilot/audit'): ("path == '/api/pilot/audit'",),
    ('delete', '/api/pilot/sites/{site_id}/readings'): (
        "def do_DELETE(self):",
        "path.startswith('/api/pilot/sites/')",
        "parts[1] != 'readings'",
    ),
    ('get', '/api/pilot/feedback'): ("path == '/api/pilot/feedback'",),
    ('post', '/api/pilot/feedback'): ("path == '/api/pilot/feedback'",),
    ('get', '/api/pilot/feedback/summary'): ("path == '/api/pilot/feedback/summary'",),
    ('post', '/api/pilot/feedback/status'): ("path == '/api/pilot/feedback/status'",),
    ('get', '/api/pilot/corridors'): ("path == '/api/pilot/corridors'",),
    ('get', '/api/pilot/weather'): ("path == '/api/pilot/weather'",),
    ('get', '/api/pilot/hazards'): ("path == '/api/pilot/hazards'",),
    ('get', '/api/pilot/invites'): ("path == '/api/pilot/invites'",),
    ('post', '/api/pilot/invites'): ("path == '/api/pilot/invites'",),
    ('post', '/api/pilot/invites/{invite_id}/resend'): (
        "path.startswith('/api/pilot/invites/')",
        "rest[1] not in ('resend', 'revoke')",
    ),
    ('post', '/api/pilot/invites/{invite_id}/revoke'): (
        "path.startswith('/api/pilot/invites/')",
        "rest[1] not in ('resend', 'revoke')",
    ),
    ('post', '/api/pilot/password-resets'): ("path == '/api/pilot/password-resets'",),
    ('post', '/api/pilot/password-resets/consume'): (
        "path == '/api/pilot/password-resets/consume'",
    ),
    ('get', '/api/pilot/agents'): ("path == '/api/pilot/agents'",),
    ('get', '/api/pilot/operator-summary'): (
        "path == '/api/pilot/operator-summary'",
    ),
}


def _resolve_ref(document, ref):
    if not isinstance(ref, str) or not ref.startswith('#/'):
        raise AssertionError(f'non-local or malformed $ref: {ref!r}')
    node = document
    for raw_part in ref[2:].split('/'):
        part = raw_part.replace('~1', '/').replace('~0', '~')
        if not isinstance(node, dict) or part not in node:
            raise AssertionError(f'unresolved $ref: {ref!r}')
        node = node[part]
    return node


def _schema_name_from_ref(schema):
    if not isinstance(schema, dict) or '$ref' not in schema:
        return None
    ref = schema['$ref']
    prefix = '#/components/schemas/'
    if not isinstance(ref, str) or not ref.startswith(prefix):
        return None
    return ref[len(prefix):]


def _iter_dict_nodes(node):
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _iter_dict_nodes(value)
    elif isinstance(node, list):
        for value in node:
            yield from _iter_dict_nodes(value)


def _operations(spec):
    for path, item in spec['paths'].items():
        if not isinstance(item, dict):
            continue
        for method, operation in item.items():
            if method.lower() in HTTP_METHODS and isinstance(operation, dict):
                yield method.lower(), path, operation


def _path_placeholders(path):
    return set(re.findall(r'\{([^{}]+)\}', path))


class PilotOpenApiSchemaCompletenessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spec = json.loads(SPEC.read_text(encoding='utf-8'))
        cls.server_source = SERVER.read_text(encoding='utf-8')

    def test_contract_operations_match_server_routes_and_methods(self):
        self.assertTrue(self.spec.get('openapi', '').startswith('3.1'))
        actual = {(method, path) for method, path, _op in _operations(self.spec)}
        self.assertEqual(actual, EXPECTED_OPERATIONS)
        self.assertEqual(len(self.spec['paths']), 28)
        self.assertEqual(len(actual), 31)
        # Every documented route/method has a corresponding server handler marker.
        for operation in sorted(actual):
            with self.subTest(operation=operation):
                for marker in SERVER_ROUTE_MARKERS[operation]:
                    self.assertIn(marker, self.server_source,
                                  f'{operation} marker {marker!r} absent from mining_server.py')
        # Only methods the stdlib handler implements for these routes are documented.
        self.assertLessEqual({method for method, _path in actual}, {'get', 'post', 'delete'})

    def test_every_operation_has_summary_tags_and_valid_parameters(self):
        for method, path, operation in _operations(self.spec):
            with self.subTest(method=method, path=path):
                self.assertTrue(operation.get('summary'), 'missing summary')
                self.assertIsInstance(operation.get('tags'), list)
                self.assertTrue(operation['tags'], 'missing tags')
                self.assertIsInstance(operation.get('responses'), dict)
                self.assertTrue(operation['responses'], 'missing responses')
                parameters = operation.get('parameters') or []
                self.assertIsInstance(parameters, list)
                seen = set()
                for parameter in parameters:
                    self.assertEqual(parameter.get('in') in ('query', 'path', 'header', 'cookie'), True)
                    self.assertIsInstance(parameter.get('name'), str)
                    self.assertIn('schema', parameter)
                    self.assertIsInstance(parameter['schema'], dict)
                    key = (parameter.get('in'), parameter.get('name'))
                    self.assertNotIn(key, seen)
                    seen.add(key)
                path_params = {name for where, name in seen if where == 'path'}
                self.assertEqual(path_params, _path_placeholders(path),
                                 f'path parameters must exactly match placeholders in {path}')
                for parameter in parameters:
                    if parameter.get('in') == 'path':
                        self.assertTrue(parameter.get('required'), 'path parameters must be required')

    def test_request_and_response_schemas_exist_wherever_a_body_exists(self):
        for method, path, operation in _operations(self.spec):
            with self.subTest(method=method, path=path):
                request_body = operation.get('requestBody')
                if request_body is not None:
                    self.assertIsInstance(request_body, dict)
                    self.assertIsInstance(request_body.get('required'), bool)
                    content = request_body.get('content')
                    self.assertIsInstance(content, dict)
                    self.assertTrue(content, 'requestBody must declare media content')
                    for media_type, media in content.items():
                        self.assertIsInstance(media_type, str)
                        self.assertIsInstance(media, dict)
                        self.assertIn('schema', media, f'{media_type} request body missing schema')
                        self.assertIsInstance(media['schema'], dict)
                        self.assertTrue(media['schema'], 'request schema must not be empty')
                if method in ('post', 'delete'):
                    self.assertIsNotNone(request_body, f'{method.upper()} route has a request body contract')
                if method == 'get':
                    self.assertIsNone(request_body, 'GET routes do not accept request bodies')

                for status, response in operation['responses'].items():
                    self.assertRegex(str(status), STATUS_RE)
                    self.assertTrue(response.get('description'))
                    content = response.get('content')
                    code = int(status)
                    if 200 <= code < 300:
                        self.assertIsInstance(content, dict, f'{status} success response missing content')
                        self.assertTrue(content, f'{status} success response must declare a body')
                        for media_type, media in content.items():
                            self.assertIsInstance(media_type, str)
                            self.assertIsInstance(media, dict)
                            self.assertIn('schema', media, f'{status} {media_type} response missing schema')
                            self.assertIsInstance(media['schema'], dict)
                            self.assertTrue(media['schema'], 'response schema must not be empty')
                    elif content is not None:
                        self.assertIsInstance(content, dict)
                        for media in content.values():
                            self.assertIsInstance(media, dict)
                            self.assertIn('schema', media)
                            self.assertIsInstance(media['schema'], dict)

    def test_all_refs_resolve_and_components_are_well_formed(self):
        ref_count = 0
        for node in _iter_dict_nodes(self.spec):
            if '$ref' in node:
                ref_count += 1
                self.assertIsInstance(node['$ref'], str)
                resolved = _resolve_ref(self.spec, node['$ref'])
                self.assertIsNotNone(resolved)
        self.assertGreater(ref_count, 0, 'contract should use component $ref schemas')
        schemas = self.spec['components']['schemas']
        self.assertIsInstance(schemas, dict)
        self.assertTrue(schemas)
        for name, schema in schemas.items():
            with self.subTest(schema=name):
                self.assertIsInstance(schema, dict)
                self.assertTrue(schema, f'schema {name} is empty')
                self.assertTrue('type' in schema or 'allOf' in schema or '$ref' in schema,
                                f'schema {name} lacks type/$ref/allOf')
                if schema.get('type') == 'object':
                    self.assertIsInstance(schema.get('properties'), dict)
        # Server-truth principal identifier is a string ('usr_...'), not integer.
        self.assertEqual(schemas['Principal']['properties']['user_id']['type'], 'string')

    def test_error_responses_use_documented_envelope_schemas(self):
        schemas = self.spec['components']['schemas']
        for name in sorted(ERROR_ENVELOPE_SCHEMAS):
            with self.subTest(envelope=name):
                envelope = schemas[name]
                self.assertEqual(envelope.get('type'), 'object')
                properties = envelope.get('properties', {})
                self.assertIn('error', properties)
                self.assertIn('request_id', properties)
                self.assertEqual(properties['error']['type'], 'string')
                self.assertEqual(properties['request_id']['type'], 'string')
                self.assertEqual(properties['request_id'].get('pattern'), '^[0-9a-f]{32}$')
                required = set(envelope.get('required', []))
                self.assertLessEqual({'error', 'request_id'}, required)

        for method, path, operation in _operations(self.spec):
            for status, response in operation['responses'].items():
                if int(status) < 400:
                    continue
                with self.subTest(method=method, path=path, status=status):
                    content = response.get('content') or {}
                    json_media = content.get('application/json')
                    self.assertIsInstance(json_media, dict, 'error response must be application/json')
                    schema_ref = _schema_name_from_ref(json_media.get('schema'))
                    self.assertIsNotNone(schema_ref)
                    exception = ERROR_ENVELOPE_EXCEPTIONS.get((method, path, status))
                    if exception:
                        self.assertEqual(schema_ref, exception)
                        self.assertNotIn('error', schemas[exception]['properties'])
                        self.assertIn('request_id', schemas[exception]['properties'])
                    else:
                        self.assertIn(schema_ref, ERROR_ENVELOPE_SCHEMAS,
                                      f'error response uses non-envelope schema {schema_ref!r}')

    def test_security_requirements_match_real_server_route_checks(self):
        security_schemes = self.spec['components']['securitySchemes']
        self.assertEqual(security_schemes['cookieAuth']['type'], 'apiKey')
        self.assertEqual(security_schemes['cookieAuth']['in'], 'cookie')
        self.assertEqual(security_schemes['cookieAuth']['name'], 'atlasiq_pilot_session')
        self.assertEqual(security_schemes['csrfHeader']['type'], 'apiKey')
        self.assertEqual(security_schemes['csrfHeader']['in'], 'header')
        self.assertEqual(security_schemes['csrfHeader']['name'], 'X-AtlasIQ-Token')

        actual_operations = {}
        for method, path, operation in _operations(self.spec):
            actual_operations[(method, path)] = operation
            with self.subTest(method=method, path=path):
                security = operation.get('security')
                self.assertIsInstance(security, list, 'every operation must declare security (including [])')
                for requirement in security:
                    self.assertIsInstance(requirement, dict)
                    for scheme, scopes in requirement.items():
                        self.assertIn(scheme, security_schemes)
                        self.assertEqual(scopes, [])
                self.assertEqual(
                    security,
                    EXPECTED_SECURITY[(method, path)],
                    f'security requirement mismatch for {method.upper()} {path}',
                )
                if method in ('post', 'delete'):
                    # Server gateway checks same-origin Origin + X-AtlasIQ-Token
                    # for every POST/DELETE (login/logout included).
                    self.assertTrue(security, f'{method.upper()} must require csrfHeader')
                    for requirement in security:
                        self.assertIn('csrfHeader', requirement)
                elif path in ('/api/health', '/api/ready', '/api/pilot/csrf'):
                    self.assertEqual(security, [])
                else:
                    self.assertTrue(any('cookieAuth' in requirement for requirement in security))
        # No operation is missing or extra relative to the server-derived map.
        self.assertEqual(set(actual_operations), set(EXPECTED_SECURITY))
        # Handler source implements the methods documented for the pilot namespace.
        for method in ('do_GET', 'do_POST', 'do_DELETE'):
            self.assertRegex(self.server_source, rf'def {method}\(self\):')


if __name__ == '__main__':
    unittest.main()
