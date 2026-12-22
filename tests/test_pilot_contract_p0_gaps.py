"""A467: deterministic pilot API contract P0 gap audit guard.

Read-only static audit (no network, temp files, production edits or OpenAPI
edits). Derives the implemented pilot API operation inventory from the
`Handler` class in `corridor_lifeline/mining_server.py`, compares it with the
published contract `docs/api/pilot-openapi.json`, and asserts that the audit
document `docs/agent-team/pilot-contract-p0-gaps.md` matches the recomputed
reality:

- route inventory parity (no undocumented or documented-only/phantom routes);
- every documented operation has an explicit security declaration matching
  the actual handler/gateway requirement (cookieAuth and/or csrfHeader);
- every documented error response has a resolvable JSON error-shape schema
  requiring `error` + `request_id` (except the documented `/api/ready` 503
  `Ready` probe payload with `request_id` and no `error` key);
- the doc's embedded audit-facts JSON block equals the computed facts, so any
  new route/auth/error-shape change or P0 gap fails until the audit is updated.

Synthetic/local static checks only; no real data, customers, secrets, prices,
email, provider, deployment or package installs.
"""
import ast
import hashlib
import json
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / 'corridor_lifeline' / 'mining_server.py'
SPEC = ROOT / 'docs' / 'api' / 'pilot-openapi.json'
DOC = ROOT / 'docs' / 'agent-team' / 'pilot-contract-p0-gaps.md'
HTTP_METHODS = ('get', 'post', 'put', 'patch', 'delete', 'head', 'options')
FACTS_START = '<!-- A467-AUDIT-FACTS -->'
FACTS_END = '<!-- /A467-AUDIT-FACTS -->'
FACTS_RE = re.compile(
    re.escape(FACTS_START) + r'\s*```json\s*(\{.*?\})\s*```\s*' +
    re.escape(FACTS_END), re.S)


def _handler_node(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == 'Handler':
            return node
    raise AssertionError('Handler class not found in mining_server.py')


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


def _op_label(operation):
    method, path = operation
    return f'{method.upper()} {path}'


def _derive_actual_operations(server_source):
    """Return {(lower_method, path_template): expected_security_requirement}.

    Expected security mirrors the real gateway/principal checks: Host-only
    public health/ready/csrf routes need no cookie/CSRF; login/logout require
    same-origin CSRF only; all other pilot GETs require the pilot session
    cookie; all other pilot POST/DELETE routes require cookie + CSRF.
    """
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

    allowed_get_prefixes = {'/api/pilot/readings/', '/api/pilot/sites/'}
    for literal in sorted(pilot_get_literals):
        if literal in allowed_get_prefixes:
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
        actual[('get', '/api/pilot/sites/{site_id}/runway')] = [
            {'cookieAuth': []}]
        actual[('get', '/api/pilot/sites/{site_id}/export.csv')] = [
            {'cookieAuth': []}]

    for literal in sorted(post_literals):
        if literal == '/api/pilot/':
            continue
        if literal.endswith('/'):
            if literal != '/api/pilot/invites/':
                raise AssertionError(f'unhandled POST prefix literal: {literal}')
            if "rest[1] not in ('resend', 'revoke')" not in server_source:
                raise AssertionError('invite POST action suffix marker missing')
            actual[('post', '/api/pilot/invites/{invite_id}/resend')] = [
                {'cookieAuth': [], 'csrfHeader': []}]
            actual[('post', '/api/pilot/invites/{invite_id}/revoke')] = [
                {'cookieAuth': [], 'csrfHeader': []}]
            continue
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


def _documented_operations(spec):
    operations = {}
    for path, item in spec.get('paths', {}).items():
        if not isinstance(item, dict):
            continue
        for method, operation in item.items():
            if method.lower() in HTTP_METHODS and isinstance(operation, dict):
                operations[(method.lower(), path)] = operation
    return operations


def _resolve_schema(document, schema):
    seen = set()
    node = schema
    while isinstance(node, dict) and '$ref' in node:
        ref = node['$ref']
        if not isinstance(ref, str) or not ref.startswith('#/') or ref in seen:
            raise ValueError(f'unresolved or cyclic ref: {ref!r}')
        seen.add(ref)
        node = document
        for raw_part in ref[2:].split('/'):
            part = raw_part.replace('~1', '/').replace('~0', '~')
            if not isinstance(node, dict) or part not in node:
                raise ValueError(f'unresolved ref: {ref!r}')
            node = node[part]
    if not isinstance(node, dict):
        raise ValueError('schema is not an object')
    return node


def compute_audit_facts():
    server_source = SERVER.read_text(encoding='utf-8')
    spec = json.loads(SPEC.read_text(encoding='utf-8'))
    actual = _derive_actual_operations(server_source)
    documented = _documented_operations(spec)
    schemes = set(spec.get('components', {}).get('securitySchemes', {}))

    actual_labels = sorted(_op_label(key) for key in actual)
    documented_labels = sorted(_op_label(key) for key in documented)
    undocumented_routes = sorted(set(actual_labels) - set(documented_labels))
    documented_only_routes = sorted(
        set(documented_labels) - set(actual_labels))

    missing_auth_declarations = []
    auth_declaration_mismatches = []
    security_category_counts = {
        'cookie_and_csrf': 0, 'cookie_only': 0, 'csrf_only': 0,
        'other': 0, 'public_no_auth': 0,
    }
    for key, operation in sorted(documented.items()):
        label = _op_label(key)
        security = operation.get('security')
        valid = isinstance(security, list)
        if valid:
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
            missing_auth_declarations.append(label)
            security_category_counts['other'] += 1
            continue
        if security == []:
            category = 'public_no_auth'
        elif security == [{'csrfHeader': []}]:
            category = 'csrf_only'
        elif security == [{'cookieAuth': []}]:
            category = 'cookie_only'
        elif security == [{'cookieAuth': [], 'csrfHeader': []}]:
            category = 'cookie_and_csrf'
        else:
            category = 'other'
        security_category_counts[category] += 1
        if key in actual and security != actual[key]:
            auth_declaration_mismatches.append(label)
    missing_auth_declarations.sort()
    auth_declaration_mismatches.sort()

    admin_only_operations = sorted(
        _op_label(key) for key, operation in documented.items()
        if isinstance(operation.get('summary'), str)
        and operation['summary'].startswith('Admin-only'))

    missing_error_shapes = []
    error_envelope_counts = {}
    error_response_count = 0
    operations_with_error_responses = 0
    for key, operation in sorted(documented.items()):
        label = _op_label(key)
        responses = operation.get('responses')
        error_entries = []
        if not isinstance(responses, dict):
            missing_error_shapes.append(f'{label}: missing_responses_map')
            continue
        for status, response in responses.items():
            if not re.fullmatch(r'[1-5][0-9]{2}', str(status)):
                missing_error_shapes.append(f'{label} {status}: invalid_status')
                continue
            if int(status) >= 400:
                error_entries.append((str(status), response))
        if not error_entries:
            missing_error_shapes.append(
                f'{label}: no_documented_error_response')
            continue
        operations_with_error_responses += 1
        for status, response in sorted(error_entries, key=lambda item: int(item[0])):
            error_response_count += 1
            content = (response or {}).get('content') if isinstance(response, dict) else None
            media = content.get('application/json') if isinstance(content, dict) else None
            schema = media.get('schema') if isinstance(media, dict) else None
            if not isinstance(schema, dict) or not schema:
                missing_error_shapes.append(
                    f'{label} {status}: missing_json_error_schema')
                continue
            ref = schema.get('$ref')
            schema_name = (
                ref.rsplit('/', 1)[-1]
                if isinstance(ref, str) and ref.startswith('#/')
                else 'inline')
            error_envelope_counts[schema_name] = (
                error_envelope_counts.get(schema_name, 0) + 1)
            try:
                resolved = _resolve_schema(spec, schema)
            except ValueError:
                missing_error_shapes.append(
                    f'{label} {status}: unresolved_error_schema_ref')
                continue
            required = resolved.get('required')
            required_set = set(required) if isinstance(required, list) else set()
            properties = resolved.get('properties')
            properties = properties if isinstance(properties, dict) else {}
            if key == ('get', '/api/ready') and status == '503':
                if not (
                    schema_name == 'Ready'
                    and 'request_id' in properties
                    and 'error' not in properties
                ):
                    missing_error_shapes.append(
                        f'{label} {status}: invalid_ready_probe_exception')
            elif not {'error', 'request_id'} <= required_set:
                missing_error_shapes.append(
                    f'{label} {status}: missing_error_and_request_id_required')

    missing_error_shapes.sort()
    error_envelope_counts = {
        key: error_envelope_counts[key]
        for key in sorted(error_envelope_counts)
    }

    p0_gap_ids = []
    p0_gap_ids.extend(f'undocumented_route:{item}'
                      for item in undocumented_routes)
    p0_gap_ids.extend(f'documented_only_route:{item}'
                      for item in documented_only_routes)
    p0_gap_ids.extend(f'missing_auth_declaration:{item}'
                      for item in missing_auth_declarations)
    p0_gap_ids.extend(f'auth_declaration_mismatch:{item}'
                      for item in auth_declaration_mismatches)
    p0_gap_ids.extend(f'missing_error_shape:{item}'
                      for item in missing_error_shapes)
    p0_gap_ids = sorted(p0_gap_ids)

    actual_paths = sorted({path for _method, path in actual})
    documented_paths = sorted(spec.get('paths', {}))
    inventory_sha256 = hashlib.sha256(
        ''.join(f'{line}\n' for line in actual_labels).encode('utf-8')
    ).hexdigest()

    return {
        'schema': 'atlasiq-pilot-contract-p0-audit-v1',
        'app_paths': len(actual_paths),
        'app_operations': len(actual),
        'pilot_paths': len([p for p in actual_paths
                            if p.startswith('/api/pilot/')]),
        'pilot_operations': len([_method for _method, path in actual
                                 if path.startswith('/api/pilot/')]),
        'documented_paths': len(documented_paths),
        'documented_operations': len(documented),
        'documented_pilot_paths': len([p for p in documented_paths
                                       if p.startswith('/api/pilot/')]),
        'documented_pilot_operations': len(
            [1 for _method, path in documented
             if path.startswith('/api/pilot/')]),
        'inventory_sha256': inventory_sha256,
        'inventory_operations': actual_labels,
        'undocumented_routes': undocumented_routes,
        'documented_only_routes': documented_only_routes,
        'missing_auth_declarations': missing_auth_declarations,
        'auth_declaration_mismatches': auth_declaration_mismatches,
        'security_category_counts': security_category_counts,
        'admin_only_operations': admin_only_operations,
        'error_response_count': error_response_count,
        'operations_with_error_responses': operations_with_error_responses,
        'error_envelope_counts': error_envelope_counts,
        'missing_error_shapes': missing_error_shapes,
        'p0_gap_ids': p0_gap_ids,
    }


def load_doc_facts():
    text = DOC.read_text(encoding='utf-8')
    match = FACTS_RE.search(text)
    if not match:
        raise AssertionError('A467 audit facts JSON block missing from doc')
    return json.loads(match.group(1))


class PilotContractP0GapAuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.facts = compute_audit_facts()
        cls.doc_text = DOC.read_text(encoding='utf-8')

    def test_doc_audit_facts_match_server_and_openapi_inventory(self):
        self.assertEqual(load_doc_facts(), self.facts)
        self.assertEqual(self.facts['app_operations'], 31)
        self.assertEqual(self.facts['documented_operations'], 31)
        self.assertEqual(self.facts['app_paths'], 28)
        self.assertEqual(self.facts['documented_paths'], 28)
        self.assertEqual(self.facts['pilot_operations'], 29)
        self.assertEqual(self.facts['documented_pilot_operations'], 29)
        self.assertEqual(self.facts['pilot_paths'], 26)
        self.assertEqual(self.facts['documented_pilot_paths'], 26)
        self.assertEqual(self.facts['error_response_count'], 129)
        self.assertEqual(self.facts['operations_with_error_responses'], 31)
        self.assertEqual(self.facts['admin_only_operations'], [
            'GET /api/pilot/invites',
            'POST /api/pilot/invites',
            'POST /api/pilot/invites/{invite_id}/resend',
            'POST /api/pilot/invites/{invite_id}/revoke',
            'POST /api/pilot/password-resets',
            'POST /api/pilot/password-resets/consume',
        ])
        self.assertEqual(self.facts['security_category_counts'], {
            'public_no_auth': 3,
            'csrf_only': 2,
            'cookie_only': 16,
            'cookie_and_csrf': 10,
            'other': 0,
        })

    def test_p0_gap_documentation_covers_computed_gaps_or_proves_none(self):
        self.assertIn('| Severity | Category | Operation | Evidence |',
                      self.doc_text)
        self.assertIn('Undocumented route', self.doc_text)
        self.assertIn('Missing auth declaration', self.doc_text)
        self.assertIn('Missing error shape', self.doc_text)
        if self.facts['p0_gap_ids']:
            human_text = FACTS_RE.sub('', self.doc_text)
            for gap_id in self.facts['p0_gap_ids']:
                self.assertIn(gap_id, human_text)
        else:
            self.assertIn('P0 gaps: NONE (0)', self.doc_text)
            self.assertIn('None found', self.doc_text)
        # Internal consistency: every gap category is included in p0 ids.
        expected_prefixes = {
            'undocumented_route:', 'documented_only_route:',
            'missing_auth_declaration:', 'auth_declaration_mismatch:',
            'missing_error_shape:',
        }
        for gap_id in self.facts['p0_gap_ids']:
            self.assertTrue(
                any(gap_id.startswith(prefix) for prefix in expected_prefixes),
                gap_id)

    def test_doc_records_honest_scope_baseline_and_existing_evidence(self):
        for phrase in (
            'A467',
            'f7aa7d013581a58a2c35ff77c7306d9c4d28b409',
            '2221 tests OK skipped=1 at',
            '08de460',
            'NOT YET READY FOR PILOTS',
            'No production module, `mining_server.py` route, or OpenAPI change',
        ):
            self.assertIn(phrase, self.doc_text)
        for rel in (
            'corridor_lifeline/mining_server.py',
            'docs/api/pilot-openapi.json',
            'tests/test_pilot_openapi_route_inventory.py',
            'tests/test_pilot_openapi_schema_completeness.py',
            'tests/test_pilot_openapi_contract_consistency.py',
            'tests/test_pilot_http_error_contract.py',
            'tests/test_pilot_invite_reset_routes.py',
            'docs/agent-team/backend-commercial-readiness.md',
            'docs/agent-team/api-contract-evidence.md',
        ):
            self.assertIn(rel, self.doc_text)
            self.assertTrue((ROOT / rel).is_file(), rel)
        for forbidden in ('production-ready', 'guaranteed savings',
                          'real customers', 'certified compliant'):
            self.assertNotIn(forbidden, self.doc_text.lower())


if __name__ == '__main__':
    unittest.main()
