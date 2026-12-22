"""A37 drift guard: AtlasIQ CLI routes vs the published pilot OpenAPI contract.

This test ties the real CLI (`scripts/atlasiq`) to the published contract
(`docs/api/pilot-openapi.json`, 28 paths / 31 operations) in both directions:

- Every HTTP path literal the CLI source contains must be a documented OpenAPI
  path template, an explicitly listed dynamic-path prefix used by a mapped
  command, or the one justified non-API `/pilot` HTML CSRF *fallback* below (the
  primary CSRF bootstrap `GET /api/pilot/csrf` is a documented API operation).
- Every CLI command/subcommand discovered from the live argparse parser must map
  to one or more documented OpenAPI operations; adding a CLI command without
  updating this mapping fails.
- Explicitly non-API/local-only modes are justified in the test: `--help`
  (argparse exits before dispatch), `readings add --dry-run` and
  `import --dry-run` (return locally before constructing a network Client).
  `doctor` is NOT local-only: it calls documented `GET /api/health` and, when a
  session file exists, `GET /api/pilot/session`.

Legacy fallback handled honestly here: `scripts/atlasiq` `Client._csrf_token`
first calls the documented public JSON bootstrap `GET /api/pilot/csrf` and only
falls back to `GET /pilot` (embedded `atlasiq-token` meta tag) when the JSON
endpoint is unavailable on an older server. `/pilot` is a UI/HTML page route in
`corridor_lifeline/mining_server.py`, not an `/api/*` operation in
`docs/api/pilot-openapi.json`; the test allowlists only that GET fallback (and
checks it is not POST and sends no Cookie/auth headers), and `cli/SKILL.md`
documents the JSON primary, fallback and actual session requirements.

Synthetic/local only: this is a static source/spec/parser guard; it makes no
network requests, installs nothing and changes no backend route.
"""
import argparse
import ast
import importlib.machinery
import importlib.util
import json
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / 'scripts' / 'atlasiq'
SPEC = ROOT / 'docs' / 'api' / 'pilot-openapi.json'
SKILL = ROOT / 'cli' / 'SKILL.md'

HTTP_METHODS = {'get', 'post', 'put', 'patch', 'delete', 'head', 'options'}

EXPECTED_OPENAPI_PATHS = 28
EXPECTED_OPENAPI_OPERATIONS = 31

# Dynamic path prefixes used by CLI route construction (site id is URL-quoted
# and inserted between these literals). Only prefixes of documented paths are
# accepted.
DYNAMIC_PATH_PREFIXES = {'/api/pilot/sites/'}

# The one non-API HTML page the CLI may fetch as a CSRF fallback: public
# `/pilot` page meta token. `Client._csrf_token` uses GET, no credentials/cookie/
# auth; primary is the documented `GET /api/pilot/csrf` JSON bootstrap.
NON_API_CSRF_BOOTSTRAP = {
    ('GET', '/pilot'): (
        'public HTML page embedding the page CSRF meta token; fallback only '
        'when documented GET /api/pilot/csrf is unavailable; Client._csrf_token '
        'uses GET with no credentials/cookie/auth'
    )
}

# Local-only modes require explicit justification here. `doctor` is deliberately
# not in this table: it is a documented health (+ conditional session) command.
LOCAL_ONLY_JUSTIFICATIONS = {
    '--help': 'argparse help action prints usage and exits before command dispatch; no network',
    'readings add --dry-run': 'cmd_readings_add returns after local payload validation/printing before constructing Client; no network',
    'import --dry-run': 'cmd_import reads/summarises local CSV and returns before constructing Client; no network',
}

# Every leaf CLI command -> documented OpenAPI operations it can invoke.
COMMAND_OPERATIONS = {
    'health': {('GET', '/api/health')},
    'doctor': {('GET', '/api/health'), ('GET', '/api/pilot/session')},
    'login': {('POST', '/api/pilot/login'), ('GET', '/api/pilot/csrf')},
    'logout': {('POST', '/api/pilot/logout'), ('GET', '/api/pilot/csrf')},
    'sites': {('GET', '/api/pilot/sites')},
    'runway': {('GET', '/api/pilot/sites/{site_id}/runway')},
    'readings list': {('GET', '/api/pilot/readings')},
    'readings add': {('POST', '/api/pilot/readings'), ('GET', '/api/pilot/csrf')},
    'import': {('POST', '/api/pilot/readings/import'), ('GET', '/api/pilot/csrf')},
    'export': {('GET', '/api/pilot/export.csv'), ('GET', '/api/pilot/sites/{site_id}/export.csv')},
    'audit': {('GET', '/api/pilot/audit')},
    'agent-summary': {('GET', '/api/pilot/agents')},
    'operator-summary': {('GET', '/api/pilot/operator-summary')},
}

# Command handler -> route literals/markers that must appear in its function
# source, tying each mapping to the real handler rather than only a table.
COMMAND_SOURCE_MARKERS = {
    'health': ('cmd_health', ('/api/health',)),
    'doctor': ('cmd_doctor', ('/api/health', '/api/pilot/session')),
    'login': ('cmd_login', ('/api/pilot/login',)),
    'logout': ('cmd_logout', ('/api/pilot/logout',)),
    'sites': ('cmd_sites', ('/api/pilot/sites',)),
    'runway': ('cmd_runway', ('/api/pilot/sites/', '/runway')),
    'readings list': ('cmd_readings_list', ('/api/pilot/readings',)),
    'readings add': ('cmd_readings_add', ('/api/pilot/readings',)),
    'import': ('cmd_import', ('/api/pilot/readings/import',)),
    'export': ('cmd_export', ('/api/pilot/export.csv', '/api/pilot/sites/', '/export.csv')),
    'audit': ('cmd_audit', ('/api/pilot/audit',)),
    'agent-summary': ('cmd_agent_summary', ('/api/pilot/agents',)),
    'operator-summary': ('cmd_operator_summary', ('/api/pilot/operator-summary',)),
}

# Documented contract operations intentionally not exposed by the CLI (drift in
# either direction must be reviewed rather than silently ignored).
UNCOVERED_OPERATIONS_JUSTIFICATION = {
    ('GET', '/api/ready'): 'readiness probe added in A14; CLI has no dedicated ready command and is not changed in A37',
    ('GET', '/api/pilot/readings/{reading_id}'): 'CLI exposes collection listing, not single-reading fetch',
    ('DELETE', '/api/pilot/sites/{site_id}/readings'): 'CLI deliberately has no delete command (see cli/SKILL.md hard limits)',
    ('GET', '/api/pilot/feedback'): 'CLI deliberately has no feedback command; feedback dashboard backend increment (A290)',
    ('POST', '/api/pilot/feedback'): 'CLI deliberately has no feedback command; feedback dashboard backend increment (A290)',
    ('GET', '/api/pilot/feedback/summary'): 'CLI deliberately has no feedback command; feedback dashboard backend increment (A290)',
    ('POST', '/api/pilot/feedback/status'): 'CLI deliberately has no feedback command; feedback dashboard backend increment (A290)',
    ('GET', '/api/pilot/corridors'): 'CLI has no corridor summary command; read-only pilot route added in A438',
    ('GET', '/api/pilot/weather'): 'CLI has no weather summary command; read-only pilot route added in A438',
    ('GET', '/api/pilot/hazards'): 'CLI has no hazard summary command; read-only pilot route added in A438',
    ('GET', '/api/pilot/invites'): 'CLI has no invite command; backend-only admin invite route added in A448',
    ('POST', '/api/pilot/invites'): 'CLI has no invite command; backend-only admin invite route added in A448',
    ('POST', '/api/pilot/invites/{invite_id}/resend'): 'CLI has no invite command; backend-only admin invite route added in A448',
    ('POST', '/api/pilot/invites/{invite_id}/revoke'): 'CLI has no invite command; backend-only admin invite route added in A448',
    ('POST', '/api/pilot/password-resets'): 'CLI has no password-reset command; backend-only admin reset route added in A448',
    ('POST', '/api/pilot/password-resets/consume'): 'CLI has no password-reset command; backend-only admin reset route added in A448',
}


def _load_spec():
    return json.loads(SPEC.read_text(encoding='utf-8'))


def _spec_operations(spec):
    operations = set()
    for path, methods in spec['paths'].items():
        for method in methods:
            if method.lower() in HTTP_METHODS:
                operations.add((method.upper(), path))
    return operations


def _load_cli_module():
    loader = importlib.machinery.SourceFileLoader('atlasiq_cli_a37', str(CLI))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def _leaf_commands(parser, prefix=()):
    sub = next((action for action in parser._actions
                if isinstance(action, argparse._SubParsersAction)), None)
    if sub is None:
        return {prefix: parser}
    leaves = {}
    for name, child in sub.choices.items():
        leaves.update(_leaf_commands(child, prefix + (name,)))
    return leaves


def _function_node(tree, name):
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return node
    raise AssertionError(f'CLI function {name!r} not found')


def _function_source(source_text, tree, name):
    node = _function_node(tree, name)
    segment = ast.get_source_segment(source_text, node)
    if segment is None:
        raise AssertionError(f'could not read source for {name}')
    return segment


def _path_literals(tree):
    literals = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            value = node.value
            if value in ('/pilot', '/api') or value.startswith('/pilot/') or value.startswith('/api/'):
                literals.add(value)
    return literals


def _dry_run_returns_before_client(function_node):
    for node in ast.walk(function_node):
        if not isinstance(node, ast.If):
            continue
        test = node.test
        if not (isinstance(test, ast.Attribute) and test.attr == 'dry_run'
                and isinstance(test.value, ast.Name) and test.value.id == 'args'):
            continue
        has_ok_return = any(
            isinstance(child, ast.Return)
            and isinstance(child.value, ast.Name)
            and child.value.id == 'EXIT_OK'
            for statement in node.body
            for child in ast.walk(statement)
        )
        uses_client = any(
            isinstance(child, ast.Call) and isinstance(child.func, ast.Name)
            and child.func.id == 'Client'
            for statement in node.body
            for child in ast.walk(statement)
        )
        if has_ok_return and not uses_client:
            return True
    return False


class CliOpenApiCoverageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spec = _load_spec()
        cls.spec_operations = _spec_operations(cls.spec)
        cls.source_text = CLI.read_text(encoding='utf-8')
        cls.tree = ast.parse(cls.source_text)
        cls.cli_module = _load_cli_module()

    def test_published_openapi_contract_shape(self):
        self.assertEqual(len(self.spec['paths']), EXPECTED_OPENAPI_PATHS)
        self.assertEqual(len(self.spec_operations), EXPECTED_OPENAPI_OPERATIONS)
        # Spot-check the core operations the CLI is allowed to rely on.
        for operation in (
            ('GET', '/api/health'),
            ('GET', '/api/pilot/csrf'),
            ('POST', '/api/pilot/login'),
            ('POST', '/api/pilot/logout'),
            ('GET', '/api/pilot/session'),
            ('GET', '/api/pilot/sites'),
            ('GET', '/api/pilot/readings'),
            ('POST', '/api/pilot/readings'),
            ('POST', '/api/pilot/readings/import'),
            ('GET', '/api/pilot/sites/{site_id}/runway'),
            ('GET', '/api/pilot/export.csv'),
            ('GET', '/api/pilot/sites/{site_id}/export.csv'),
            ('GET', '/api/pilot/audit'),
        ):
            self.assertIn(operation, self.spec_operations)

    def test_every_cli_command_maps_to_documented_openapi_operation(self):
        leaves = _leaf_commands(self.cli_module.build_parser())
        commands = {' '.join(parts) for parts in leaves}
        self.assertEqual(commands, set(COMMAND_OPERATIONS),
                         'CLI command set changed; map every command to OpenAPI operations or justify local-only')

        all_mapped = set()
        for command, operations in COMMAND_OPERATIONS.items():
            with self.subTest(command=command):
                for operation in operations:
                    self.assertIn(
                        operation, self.spec_operations,
                        f'CLI command {command!r} maps to {operation!r}, absent from {SPEC.relative_to(ROOT)}')
                    all_mapped.add(operation)
                function_name, markers = COMMAND_SOURCE_MARKERS[command]
                source = _function_source(self.source_text, self.tree, function_name)
                for marker in markers:
                    self.assertIn(marker, source,
                                  f'{function_name} lost route marker {marker!r} for command {command!r}')

        self.assertEqual(self.spec_operations - all_mapped,
                         set(UNCOVERED_OPERATIONS_JUSTIFICATION),
                         'OpenAPI contract operations without CLI coverage must be explicitly justified')

    def test_cli_path_literals_are_documented_or_justified_bootstrap(self):
        spec_paths = set(self.spec['paths'])
        annotated_prefixes = {
            prefix for prefix in DYNAMIC_PATH_PREFIXES
            if any(path.startswith(prefix) for path in spec_paths)
        }
        self.assertEqual(annotated_prefixes, DYNAMIC_PATH_PREFIXES)
        path_literals = _path_literals(self.tree)
        self.assertIn('/pilot', path_literals)
        self.assertIn('/api/health', path_literals)
        for literal in sorted(path_literals):
            if literal in spec_paths:
                continue
            if literal in annotated_prefixes:
                continue
            if literal == '/pilot':
                self.assertIn(('GET', '/pilot'), NON_API_CSRF_BOOTSTRAP)
                continue
            self.fail(
                f'CLI path literal {literal!r} is not a documented path in {SPEC.relative_to(ROOT)} '
                'and is not an explicitly justified non-API/dynamic exception')

    def test_csrf_bootstrap_is_only_get_pilot_html_without_auth(self):
        # `/pilot` is allowed as a non-API page bootstrap only through the
        # dedicated GET helper; no other function should build a `/pilot` path.
        functions_with_pilot_literal = []
        for node in ast.walk(self.tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for child in ast.walk(node):
                if isinstance(child, ast.Constant) and child.value == '/pilot':
                    functions_with_pilot_literal.append(node.name)
                    break
        self.assertEqual(set(functions_with_pilot_literal), {'_csrf_token'})
        csrf_source = _function_source(self.source_text, self.tree, '_csrf_token')
        self.assertRegex(csrf_source, r"_perform\(\s*'GET',\s*'/api/pilot/csrf'")
        self.assertRegex(csrf_source, r"_perform\(\s*'GET',\s*'/pilot'")
        self.assertIn("'Accept': 'application/json'", csrf_source)
        self.assertIn("'Accept': 'text/html'", csrf_source)
        self.assertLess(csrf_source.index("'/api/pilot/csrf'"), csrf_source.index("'/pilot'"))
        self.assertNotIn("'POST'", csrf_source)
        self.assertNotIn('auth=True', csrf_source)
        self.assertNotIn('Cookie', csrf_source)
        self.assertNotIn('_auth_headers', csrf_source)

    def test_local_only_modes_are_justified_and_make_no_network(self):
        self.assertIn('--help', LOCAL_ONLY_JUSTIFICATIONS)
        root_parser = self.cli_module.build_parser()
        help_actions = [action for action in root_parser._actions
                        if '--help' in action.option_strings]
        self.assertTrue(help_actions, 'argparse --help action missing')

        for command in ('readings add', 'import'):
            key = f'{command} --dry-run'
            self.assertIn(key, LOCAL_ONLY_JUSTIFICATIONS)
            function_name, _markers = COMMAND_SOURCE_MARKERS[command]
            function_node = _function_node(self.tree, function_name)
            self.assertTrue(
                _dry_run_returns_before_client(function_node),
                f'{function_name} dry-run must return EXIT_OK locally without constructing Client')
        # `doctor` is intentionally mapped, not hidden as local-only.
        self.assertNotIn('doctor', LOCAL_ONLY_JUSTIFICATIONS)

    def test_skill_documents_non_api_csrf_bootstrap_and_session_rules(self):
        skill_text = SKILL.read_text(encoding='utf-8')
        skill_flat = re.sub(r'\s+', ' ', skill_text)
        self.assertIn('/pilot', skill_text)
        self.assertIn('not an API operation', skill_flat)
        self.assertIn('docs/api/pilot-openapi.json', skill_text)
        # Corrected stale wording from pre-A37 SKILL (health/doctor need no
        # session; logout is idempotent without one).
        self.assertNotIn('All commands except `login` and dry-runs require an existing session file.', skill_flat)
        self.assertIn('health', skill_text)
        self.assertIn('`doctor` checks `/api/pilot/session` only when a local session file exists', skill_flat)


if __name__ == '__main__':
    unittest.main()
