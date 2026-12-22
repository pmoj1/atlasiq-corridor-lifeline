"""A538: deterministic pilot API contract P0-gap audit gate.

Read-only static audit of `docs/api/pilot-openapi.json` against the implemented
`Handler` routes in `corridor_lifeline/mining_server.py`. Synthetic/local files
only: no temp databases, network, provider/LLM calls, secrets, email, buyer
contact, deployment or package installs. **NOT YET READY FOR PILOTS** retained.

The audit checks every documented operation for:
- an explicit valid OpenAPI `security` declaration matching handler/gateway
  auth behavior (public probes, CSRF-only login/logout, cookie-only GETs,
  cookie+CSRF mutations);
- a tenant-scoping note (tenant-data routes), public note (public probes), or
  auth/session scope note (login/logout/session lifecycle);
- synthetic/modelled labelling in operation prose or successful response
  schemas (and pins the exact literal unlabelled list, reported honestly as an
  open contract-labelling gap instead of pretending every route has label text);
- fixed JSON error envelope shapes on every error response, with the single
  documented `/api/ready` 503 `Ready` probe exception.

It also derives the actual implemented route inventory and pins the open
undocumented-route gap (`GET /api/pilot/operator-summary` at this audit
snapshot) so route/auth/label/error drift fails the gate until updated.
"""
import ast
import json
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / 'corridor_lifeline' / 'mining_server.py'
SPEC = ROOT / 'docs' / 'api' / 'pilot-openapi.json'
HTTP_METHODS = ('get', 'post', 'put', 'patch', 'delete', 'head', 'options')
ERROR_ENVELOPE_SCHEMAS = {
    'Error',
    'ReadingValidationError',
    'CsvValidationError',
    'DeleteConfirmationError',
    'FeedbackValidationError',
}
ERROR_ENVELOPE_EXCEPTIONS = {
    ('get', '/api/ready', '503'): 'Ready',
}
PUBLIC_OPERATIONS = {
    ('get', '/api/health'),
    ('get', '/api/ready'),
    ('get', '/api/pilot/csrf'),
}
AUTH_SCOPE_OPERATIONS = {
    ('post', '/api/pilot/login'),
    ('post', '/api/pilot/logout'),
    ('get', '/api/pilot/session'),
}
# Strict literal synthetic/modelled/provenance label terms checked in operation
# summary/description, 2xx response descriptions and 2xx response schemas.
LABEL_TERMS = (
    'synthetic', 'modelled', 'fictional', 'schematic', 'provenance',
    'stale', 'unavailable', 'cached', 'deterministic', 'forecast',
    'not_yet_ready_for_pilots', 'label_notice',
)
REQUIRED_LABELLED_OPERATIONS = {
    'GET /api/health',
    'GET /api/ready',
    'GET /api/pilot/agents',
    'GET /api/pilot/corridors',
    'GET /api/pilot/hazards',
    'GET /api/pilot/sites/{site_id}/runway',
    'GET /api/pilot/weather',
}

# Pinned audit snapshot. Gaps are reported honestly in A538 DONE rather than
# hidden by editing OpenAPI outside this lane's allowed scope (tests only +
# claim/DONE/docs/own row). Concurrent A530 may document operator-summary;
# the operator-summary route gap below is conditional on that route being
# present in the OpenAPI snapshot, while any other gap still fails the gate.
EXPECTED_ACTUAL_PATHS = 28
EXPECTED_ACTUAL_OPERATIONS = 31
EXPECTED_UNDOCUMENTED_OPERATOR_SUMMARY = 'GET /api/pilot/operator-summary'
EXPECTED_LABELLED_BASE_OPERATIONS = [
    'GET /api/health',
    'GET /api/pilot/agents',
    'GET /api/pilot/corridors',
    'GET /api/pilot/hazards',
    'GET /api/pilot/sites/{site_id}/runway',
    'GET /api/pilot/weather',
    'GET /api/ready',
]
EXPECTED_UNLABELLED_OPERATIONS = [
    'DELETE /api/pilot/sites/{site_id}/readings',
    'GET /api/pilot/audit',
    'GET /api/pilot/csrf',
    'GET /api/pilot/export.csv',
    'GET /api/pilot/feedback',
    'GET /api/pilot/feedback/summary',
    'GET /api/pilot/invites',
    'GET /api/pilot/readings',
    'GET /api/pilot/readings/{reading_id}',
    'GET /api/pilot/session',
    'GET /api/pilot/sites',
    'GET /api/pilot/sites/{site_id}/export.csv',
    'POST /api/pilot/feedback',
    'POST /api/pilot/feedback/status',
    'POST /api/pilot/invites',
    'POST /api/pilot/invites/{invite_id}/resend',
    'POST /api/pilot/invites/{invite_id}/revoke',
    'POST /api/pilot/login',
    'POST /api/pilot/logout',
    'POST /api/pilot/password-resets',
    'POST /api/pilot/password-resets/consume',
    'POST /api/pilot/readings',
    'POST /api/pilot/readings/import',
]


def _op_key(key):
    method, path = key
    return method.lower(), path


def _op_label(key):
    method, path = key
    return f'{method.upper()} {path}'


def _documented_operations(spec):
    operations = {}
    for path, item in spec.get('paths', {}).items():
        if not isinstance(item, dict):
            continue
        for method, operation in item.items():
            if method.lower() in HTTP_METHODS and isinstance(operation, dict):
                operations[_op_key((method, path))] = operation
    return operations


def _handler_node(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == 'Handler':
            return node
    raise AssertionError('mining_server Handler class not found')


def _method_literals(handler, method_name, prefixes):
    for node in handler.body:
        if (isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name == method_name):
            return {
                item.value
                for item in ast.walk(node)
                if isinstance(item, ast.Constant)
                and isinstance(item.value, str)
                and any(item.value.startswith(prefix) for prefix in prefixes)
            }
    raise AssertionError(f'Handler.{method_name} not found')


def _derive_actual_operations(server_source):
    """Return {(lower_method, path_template): expected_security} from source."""
    tree = ast.parse(server_source)
    handler = _handler_node(tree)
    implemented_verbs = {
        node.name for node in handler.body
        if isinstance(node, ast.FunctionDef) and node.name.startswith('do_')
    }
    if implemented_verbs != {'do_GET', 'do_POST', 'do_DELETE'}:
        raise AssertionError(
            f'unexpected Handler verbs: {sorted(implemented_verbs)}')

    known_methods = {'_handle_get', 'pilot_get', '_handle_post', 'do_DELETE'}
    for node in handler.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if node.name in known_methods:
            continue
        hidden = {
            item.value for item in ast.walk(node)
            if isinstance(item, ast.Constant) and isinstance(item.value, str)
            and item.value.startswith('/api/pilot')
        }
        if hidden:
            raise AssertionError(
                f'Handler.{node.name} hides /api/pilot literals: {sorted(hidden)}')

    get_literals = _method_literals(
        handler, '_handle_get', ('/api/pilot', '/api/health', '/api/ready'))
    pilot_get_literals = _method_literals(handler, 'pilot_get', ('/api/pilot',))
    post_literals = _method_literals(handler, '_handle_post', ('/api/pilot',))
    delete_literals = _method_literals(handler, 'do_DELETE', ('/api/pilot',))

    actual = {}
    expected_get_direct = {
        '/api/health', '/api/ready', '/api/pilot/csrf', '/api/pilot/'}
    unexpected = get_literals - expected_get_direct
    if unexpected:
        raise AssertionError(
            f'unexpected _handle_get pilot literals: {sorted(unexpected)}')
    for path in ('/api/health', '/api/ready', '/api/pilot/csrf'):
        if path in get_literals:
            actual[('get', path)] = []
    # `/api/pilot/csrf` is also matched by the `/api/pilot/` dispatch guard;
    # CSRF-only login/logout are POST routes below, all other pilot GETs are
    # cookieAuth-only.
    for literal in sorted(pilot_get_literals):
        if literal in {'/api/pilot/readings/', '/api/pilot/sites/'}:
            continue
        if literal == '/api/pilot/':
            continue
        if literal.endswith('/'):
            raise AssertionError(f'unhandled GET prefix literal: {literal}')
        actual[('get', literal)] = [{'cookieAuth': []}]
    if '/api/pilot/readings/' in pilot_get_literals:
        if "path.startswith('/api/pilot/readings/')" not in server_source:
            raise AssertionError('reading-id GET prefix marker missing')
        actual[('get', '/api/pilot/readings/{reading_id}')] = [
            {'cookieAuth': []}]
    if '/api/pilot/sites/' in pilot_get_literals:
        if "parts[1] in ('runway', 'export.csv')" not in server_source:
            raise AssertionError('site GET suffix marker missing')
        for suffix in ('runway', 'export.csv'):
            actual[('get', f'/api/pilot/sites/{{site_id}}/{suffix}')] = [
                {'cookieAuth': []}]

    for literal in sorted(post_literals):
        if literal == '/api/pilot/':
            continue
        if literal == '/api/pilot/invites/':
            if "rest[1] not in ('resend', 'revoke')" not in server_source:
                raise AssertionError('invite POST action suffix marker missing')
            for suffix in ('resend', 'revoke'):
                actual[('post', f'/api/pilot/invites/{{invite_id}}/{suffix}')] = [
                    {'cookieAuth': [], 'csrfHeader': []}]
            continue
        if literal.endswith('/'):
            raise AssertionError(f'unhandled POST prefix literal: {literal}')
        security = ([{'csrfHeader': []}]
                    if literal in ('/api/pilot/login', '/api/pilot/logout')
                    else [{'cookieAuth': [], 'csrfHeader': []}])
        actual[('post', literal)] = security

    if delete_literals - {'/api/pilot/', '/api/pilot/sites/'}:
        raise AssertionError(
            f'unexpected do_DELETE pilot literals: '
            f'{sorted(delete_literals - {"/api/pilot/", "/api/pilot/sites/"})}')
    if '/api/pilot/sites/' in delete_literals:
        if "parts[1] != 'readings'" not in server_source:
            raise AssertionError('site DELETE readings suffix marker missing')
        actual[('delete', '/api/pilot/sites/{site_id}/readings')] = [
            {'cookieAuth': [], 'csrfHeader': []}]
    return actual


def _expected_security(method, path):
    key = (method.lower(), path)
    if key in PUBLIC_OPERATIONS:
        return []
    if key in {('post', '/api/pilot/login'), ('post', '/api/pilot/logout')}:
        return [{'csrfHeader': []}]
    if key[1].startswith('/api/pilot/') and key[0] == 'get':
        return [{'cookieAuth': []}]
    if key[1].startswith('/api/pilot/') and key[0] in ('post', 'delete'):
        return [{'cookieAuth': [], 'csrfHeader': []}]
    raise AssertionError(f'unclassified pilot contract operation: {key}')


def _resolve_schema(spec, schema):
    node = schema
    while isinstance(node, dict) and '$ref' in node:
        ref = node['$ref']
        if not isinstance(ref, str) or not ref.startswith('#/'):
            raise ValueError(f'unresolved schema ref: {ref!r}')
        node = spec
        for raw_part in ref[2:].split('/'):
            part = raw_part.replace('~1', '/').replace('~0', '~')
            if not isinstance(node, dict) or part not in node:
                raise ValueError(f'unresolved schema ref: {ref!r}')
            node = node[part]
    if not isinstance(node, dict):
        raise ValueError('schema is not an object')
    return node


def _schema_blob(spec, schema, depth=0, seen=None):
    """Collect lower-case successful-schema keys/consts/descriptions."""
    seen = set() if seen is None else seen
    if depth > 8 or not isinstance(schema, dict):
        return ''
    if '$ref' in schema:
        ref = schema['$ref']
        if ref in seen:
            return ''
        seen = seen | {ref}
        schema = _resolve_schema(spec, schema)
    parts = []
    for key in ('const', 'enum', 'description'):
        if key not in schema:
            continue
        value = schema[key]
        if isinstance(value, list):
            parts.extend(str(item) for item in value)
        elif value is not None:
            parts.append(str(value))
    for name, subschema in (schema.get('properties') or {}).items():
        parts.append(name)
        parts.append(_schema_blob(spec, subschema, depth + 1, seen))
    if isinstance(schema.get('items'), dict):
        parts.append(_schema_blob(spec, schema['items'], depth + 1, seen))
    for key in ('oneOf', 'anyOf', 'allOf'):
        for subschema in schema.get(key) or []:
            parts.append(_schema_blob(spec, subschema, depth + 1, seen))
    return ' '.join(parts)


def _operation_blob(spec, operation):
    """Collect operation prose + 2xx response descriptions/schemas."""
    parts = [operation.get('summary') or '', operation.get('description') or '']
    for code, response in (operation.get('responses') or {}).items():
        if not isinstance(response, dict):
            continue
        if not re.fullmatch(r'2\d\d', str(code)):
            continue
        parts.append(response.get('description') or '')
        for media in (response.get('content') or {}).values():
            if isinstance(media, dict) and isinstance(media.get('schema'), dict):
                parts.append(_schema_blob(spec, media['schema']))
    return ' '.join(parts).lower()


def _label_evidence(spec, operation):
    blob = _operation_blob(spec, operation)
    return [term for term in LABEL_TERMS if term in blob]


def _tenant_scope_note_missing(spec, key, operation):
    method, path = key
    if key in PUBLIC_OPERATIONS:
        text = ' '.join((
            operation.get('summary') or '',
            operation.get('description') or '',
        )).lower()
        return 'public' not in text
    if key in AUTH_SCOPE_OPERATIONS:
        text = ' '.join((
            operation.get('summary') or '',
            operation.get('description') or '',
        )).lower()
        return not re.search(
            r'\b(sign in|sign-in|sign out|sign-out|principal|session)\b', text)
    tag_descriptions = {
        tag.get('name'): tag.get('description') or ''
        for tag in spec.get('tags', [])
        if isinstance(tag, dict)
    }
    parts = [
        operation.get('summary') or '',
        operation.get('description') or '',
    ]
    for tag in operation.get('tags') or []:
        parts.append(tag_descriptions.get(tag, ''))
    for parameter in operation.get('parameters') or []:
        if isinstance(parameter, dict):
            parts.append(parameter.get('description') or '')
    for response in (operation.get('responses') or {}).values():
        if isinstance(response, dict):
            parts.append(response.get('description') or '')
    blob = ' '.join(parts).lower()
    return not re.search(
        r'\b(tenant|own-tenant|tenant-scoped|cross-tenant|tenant_id)\b', blob)


def _error_shape_failures(spec, operations):
    failures = []
    error_count = 0
    envelope_counts = {}
    for key, operation in sorted(operations.items()):
        label = _op_label(key)
        responses = operation.get('responses')
        if not isinstance(responses, dict) or not responses:
            failures.append(f'{label}: missing_responses')
            continue
        seen_error = False
        for status, response in responses.items():
            if not re.fullmatch(r'[1-5]\d\d', str(status)):
                failures.append(f'{label} {status}: invalid_status')
                continue
            if int(status) < 400:
                continue
            seen_error = True
            error_count += 1
            if not isinstance(response, dict):
                failures.append(f'{label} {status}: response_not_object')
                continue
            media = (response.get('content') or {}).get('application/json')
            if not isinstance(media, dict):
                failures.append(f'{label} {status}: non_json_error_response')
                continue
            schema = media.get('schema')
            ref = schema.get('$ref') if isinstance(schema, dict) else None
            if (not isinstance(ref, str)
                    or not ref.startswith('#/components/schemas/')):
                failures.append(f'{label} {status}: missing_schema_ref')
                continue
            schema_name = ref.rsplit('/', 1)[-1]
            envelope_counts[schema_name] = envelope_counts.get(schema_name, 0) + 1
            try:
                resolved = _resolve_schema(spec, schema)
            except ValueError:
                failures.append(f'{label} {status}: unresolved_error_schema')
                continue
            properties = resolved.get('properties')
            properties = properties if isinstance(properties, dict) else {}
            required = resolved.get('required')
            required = set(required) if isinstance(required, list) else set()
            if (key, status) == (('get', '/api/ready'), '503'):
                if schema_name != 'Ready':
                    failures.append(f'{label} {status}: ready_exception_wrong_schema')
                if 'error' in properties or 'request_id' not in properties:
                    failures.append(f'{label} {status}: invalid_ready_exception')
                if properties.get('request_id', {}).get('pattern') != '^[0-9a-f]{32}$':
                    failures.append(f'{label} {status}: ready_request_id_shape')
            else:
                if schema_name not in ERROR_ENVELOPE_SCHEMAS:
                    failures.append(
                        f'{label} {status}: non_envelope_schema:{schema_name}')
                if not {'error', 'request_id'} <= required:
                    failures.append(
                        f'{label} {status}: missing_required_error_request_id')
                if properties.get('error', {}).get('type') != 'string':
                    failures.append(f'{label} {status}: non_string_error')
                if properties.get('request_id', {}).get('pattern') != '^[0-9a-f]{32}$':
                    failures.append(f'{label} {status}: request_id_pattern')
        if not seen_error:
            failures.append(f'{label}: no_error_response')
    return failures, error_count, envelope_counts


class PilotApiContractP0AuditGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spec = json.loads(SPEC.read_text(encoding='utf-8'))
        cls.server_source = SERVER.read_text(encoding='utf-8')
        cls.actual = _derive_actual_operations(cls.server_source)
        cls.documented = _documented_operations(cls.spec)

    def _operator_summary_documented(self):
        return ('get', '/api/pilot/operator-summary') in self.documented

    def test_route_inventory_pins_exact_undocumented_route_gap(self):
        actual_labels = sorted(_op_label(key) for key in self.actual)
        documented_labels = sorted(_op_label(key) for key in self.documented)
        undocumented = sorted(set(actual_labels) - set(documented_labels))
        documented_only = sorted(set(documented_labels) - set(actual_labels))
        operator_documented = self._operator_summary_documented()
        expected_undocumented = (
            [] if operator_documented
            else [EXPECTED_UNDOCUMENTED_OPERATOR_SUMMARY])
        self.assertEqual(len({path for _m, path in self.actual}),
                         EXPECTED_ACTUAL_PATHS)
        self.assertEqual(len(self.actual), EXPECTED_ACTUAL_OPERATIONS)
        self.assertEqual(
            len(self.spec['paths']),
            EXPECTED_ACTUAL_PATHS if operator_documented else EXPECTED_ACTUAL_PATHS - 1)
        self.assertEqual(
            len(self.documented),
            EXPECTED_ACTUAL_OPERATIONS if operator_documented else EXPECTED_ACTUAL_OPERATIONS - 1)
        self.assertEqual(undocumented, expected_undocumented)
        self.assertEqual(documented_only, [])
        # The operator-summary route is genuinely implemented and classified
        # cookieAuth-only in the server-derived map.
        self.assertIn(('get', '/api/pilot/operator-summary'), self.actual)
        self.assertEqual(
            self.actual[('get', '/api/pilot/operator-summary')],
            [{'cookieAuth': []}])

    def test_every_documented_operation_has_explicit_matching_security(self):
        schemes = self.spec.get('components', {}).get('securitySchemes', {})
        self.assertIn('cookieAuth', schemes)
        self.assertIn('csrfHeader', schemes)
        failures = []
        category_counts = {
            'public_no_auth': 0,
            'csrf_only': 0,
            'cookie_only': 0,
            'cookie_and_csrf': 0,
        }
        for key, operation in sorted(self.documented.items()):
            security = operation.get('security')
            if not isinstance(security, list):
                failures.append(f'{_op_label(key)}: missing_explicit_security')
                continue
            valid = True
            for requirement in security:
                if not isinstance(requirement, dict):
                    valid = False
                    break
                for scheme, scopes in requirement.items():
                    if scheme not in schemes or scopes != []:
                        valid = False
                        break
                if not valid:
                    break
            if not valid:
                failures.append(f'{_op_label(key)}: invalid_security_syntax')
                continue
            expected = _expected_security(*key)
            if security != expected:
                failures.append(f'{_op_label(key)}: security_mismatch')
            if security == []:
                category_counts['public_no_auth'] += 1
            elif security == [{'csrfHeader': []}]:
                category_counts['csrf_only'] += 1
            elif security == [{'cookieAuth': []}]:
                category_counts['cookie_only'] += 1
            elif security == [{'cookieAuth': [], 'csrfHeader': []}]:
                category_counts['cookie_and_csrf'] += 1
        self.assertEqual(failures, [])
        self.assertEqual(category_counts, {
            'public_no_auth': 3,
            'csrf_only': 2,
            'cookie_only': 16 if self._operator_summary_documented() else 15,
            'cookie_and_csrf': 10,
        })

    def test_every_documented_operation_has_scoping_or_public_or_auth_note(self):
        missing = []
        counts = {'public': 0, 'auth_scope': 0, 'tenant_scope': 0}
        for key, operation in sorted(self.documented.items()):
            if _tenant_scope_note_missing(self.spec, key, operation):
                missing.append(_op_label(key))
            if key in PUBLIC_OPERATIONS:
                counts['public'] += 1
            elif key in AUTH_SCOPE_OPERATIONS:
                counts['auth_scope'] += 1
            else:
                counts['tenant_scope'] += 1
        self.assertEqual(missing, [])
        self.assertEqual(counts, {
            'public': 3,
            'auth_scope': 3,
            'tenant_scope': len(self.documented) - 6,
        })

    def test_synthetic_modelled_labelling_and_open_literal_gap_ledger(self):
        labelled = []
        unlabelled = []
        for key, operation in sorted(self.documented.items()):
            label = _op_label(key)
            if _label_evidence(self.spec, operation):
                labelled.append(label)
            else:
                unlabelled.append(label)
        labelled.sort()
        unlabelled.sort()
        operator_documented = self._operator_summary_documented()
        required = set(REQUIRED_LABELLED_OPERATIONS)
        expected_labelled = list(EXPECTED_LABELLED_BASE_OPERATIONS)
        if operator_documented:
            required.add('GET /api/pilot/operator-summary')
            expected_labelled.append('GET /api/pilot/operator-summary')
        self.assertEqual(sorted(required - set(labelled)), [])
        self.assertEqual(labelled, sorted(expected_labelled))
        self.assertEqual(unlabelled, sorted(EXPECTED_UNLABELLED_OPERATIONS))
        # Every modelled/cached/synthetic-output route has label evidence, while
        # the literal unlabelled routes are pinned honestly above and in DONE.

    def test_every_documented_error_response_has_fixed_json_envelope_shape(self):
        failures, error_count, envelope_counts = _error_shape_failures(
            self.spec, self.documented)
        self.assertEqual(failures, [])
        self.assertGreaterEqual(error_count, 123)
        self.assertEqual(sum(envelope_counts.values()), error_count)
        self.assertGreaterEqual(envelope_counts['Error'], 117)
        self.assertEqual(envelope_counts['CsvValidationError'], 1)
        self.assertEqual(envelope_counts['DeleteConfirmationError'], 1)
        self.assertEqual(envelope_counts['FeedbackValidationError'], 2)
        self.assertEqual(envelope_counts['Ready'], 1)
        self.assertEqual(envelope_counts['ReadingValidationError'], 1)
        error_schema = self.spec['components']['schemas']['Error']
        self.assertEqual(error_schema['required'], ['error', 'request_id'])
        self.assertEqual(
            error_schema['properties']['request_id']['pattern'],
            '^[0-9a-f]{32}$')

    def test_p0_gap_ledger_is_exact_and_not_silently_papered_over(self):
        actual_labels = {_op_label(key) for key in self.actual}
        documented_labels = {_op_label(key) for key in self.documented}
        missing_tenant = sorted(
            _op_label(key) for key, operation in self.documented.items()
            if _tenant_scope_note_missing(self.spec, key, operation))
        auth_failures = sorted(
            _op_label(key) for key, operation in self.documented.items()
            if operation.get('security') != _expected_security(*key))
        unlabelled = sorted(
            _op_label(key) for key, operation in self.documented.items()
            if not _label_evidence(self.spec, operation))
        error_failures, _count, _envelopes = _error_shape_failures(
            self.spec, self.documented)
        ledger = {
            'undocumented_routes': sorted(actual_labels - documented_labels),
            'documented_only_routes': sorted(documented_labels - actual_labels),
            'auth_gaps': auth_failures,
            'missing_tenant_scope_notes': missing_tenant,
            'strict_unlabelled_operations': unlabelled,
            'missing_error_shapes': error_failures,
        }
        operator_documented = self._operator_summary_documented()
        expected_undocumented = (
            [] if operator_documented
            else [EXPECTED_UNDOCUMENTED_OPERATOR_SUMMARY])
        expected = {
            'undocumented_routes': sorted(expected_undocumented),
            'documented_only_routes': [],
            'auth_gaps': [],
            'missing_tenant_scope_notes': [],
            'strict_unlabelled_operations': sorted(EXPECTED_UNLABELLED_OPERATIONS),
            'missing_error_shapes': [],
        }
        self.assertEqual(ledger, expected)
        # Open gaps must stay visible in this test file and DONE: the
        # operator-summary route gap until documented (A530) plus 23 strict
        # literal unlabelled documented operations.
        self.assertEqual(
            len(ledger['undocumented_routes']),
            0 if operator_documented else 1)
        self.assertEqual(len(ledger['strict_unlabelled_operations']), 23)


if __name__ == '__main__':
    unittest.main()
