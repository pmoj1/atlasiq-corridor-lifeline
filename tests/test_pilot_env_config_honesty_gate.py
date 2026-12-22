"""A550 pilot env/config honesty gate proof (static + synthetic env only).

Audit performed read-only before writing this gate:
- Code search over ``corridor_lifeline/*.py`` for environment reads found 14
  names (static AST scan below): ``ATLASIQ_ACCESS_TOKEN``,
  ``ATLASIQ_CLOUD_AUTO_AI``, ``ATLASIQ_CLOUD_DAILY_ATTEMPTS``,
  ``ATLASIQ_CLOUD_LOCAL_DEV``, ``ATLASIQ_CORS_DEV_ORIGINS``,
  ``ATLASIQ_DATA_DIR``, ``ATLASIQ_OPENAI_MODEL``, ``ATLASIQ_PILOT_ONLY``,
  ``ATLASIQ_PUBLIC_ORIGIN``, ``OPENAI_API_KEY``, ``OPENAI_MODEL``, ``PORT``,
  ``RENDER_EXTERNAL_URL`` and legacy demo-only ``WORLD_MONITOR_API_KEY``.
- Docs/config examples audited: ``README.md``, ``docs/platform-contracts.md``,
  ``docs/pilot-deployment-checklist.md``, ``docs/pilot-api-wiring.md``,
  ``docs/pilot-onboarding-backend-checklist.md``,
  ``docs/ops-monitoring-runbook.md``, ``docs/agent-team/founder-gates.md``,
  ``docs/agent-team/fly-pilot-runbook.md``,
  ``docs/agent-team/provider-rights-register.md``,
  ``docs/agent-team/dashboard-api-contract.md``,
  ``docs/agent-team/pilot-onboarding-rehearsal.md``, and deploy example files
  under ``deploy/``. They document 13 backend names; legacy
  ``WORLD_MONITOR_API_KEY`` (presence-only marker in ``context.py``) has no
  pilot deployment/config documentation and is explicitly allowlisted with
  reason below.
- Existing tests audited to avoid duplication: A486
  ``test_pilot_config_fail_closed_gate.py`` covers exhaustive value validation
  of ``cloud_server.load_config``/``main``; A343
  ``test_pilot_env_promotion.py`` covers environment-promotion approvals, not
  env vars; A160/A131 ``test_pilot_cli_config*.py`` cover CLI-only env
  (``ATLASIQ_URL``/``ATLASIQ_SESSION_FILE``) and are outside this backend
  gate. A544 ``test_pilot_fly_config_gate.py`` covers static Fly deploy files.

This new gate proves statically/synthetic-env only: every backend-read env var
is documented or explicitly allowlisted with reason; no sensitive env var has
a hardcoded non-empty default in backend code/config examples; missing/invalid
required config fails closed with fixed secret-free errors; and synthetic/
modelled/read-only honesty labels cannot be flipped to production-ready by env
vars alone. No real secret is read, no network/provider/LLM/deployment call is
made, synthetic temp fixtures only, **NOT YET READY FOR PILOTS** retained.
"""

import ast
from dataclasses import fields as dataclass_fields
import json
from pathlib import Path
import re
import sqlite3
import tempfile
import unittest

from corridor_lifeline import cloud_server
from corridor_lifeline import pilot_agent_facade as facade
from corridor_lifeline import pilot_deploy_preflight as preflight
from corridor_lifeline import pilot_deploy_smoke as smoke
from corridor_lifeline import pilot_readiness_checks as readiness
from corridor_lifeline import runtime_config
from corridor_lifeline.mining_server import parse_pilot_only, validate_local_config

ROOT = Path(__file__).resolve().parents[1]
CORRIDOR = ROOT / 'corridor_lifeline'

TOKEN = 'synthetic-a550-offline-token-' + 'x' * 32
SECRET_MARKER = 'SYNTHETIC-A550-SECRET-MARKER-4d7e'
FAKE_KEY = 'sk-synthetic-a550-not-real-' + 'k' * 16
FAKE_PASSWORD = 'password=' + SECRET_MARKER

EXPECTED_ENV_VARS = frozenset({
    'ATLASIQ_ACCESS_TOKEN',
    'ATLASIQ_CLOUD_AUTO_AI',
    'ATLASIQ_CLOUD_DAILY_ATTEMPTS',
    'ATLASIQ_CLOUD_LOCAL_DEV',
    'ATLASIQ_CORS_DEV_ORIGINS',
    'ATLASIQ_DATA_DIR',
    'ATLASIQ_OPENAI_MODEL',
    'ATLASIQ_PILOT_ONLY',
    'ATLASIQ_PUBLIC_ORIGIN',
    'OPENAI_API_KEY',
    'OPENAI_MODEL',
    'PORT',
    'RENDER_EXTERNAL_URL',
    'WORLD_MONITOR_API_KEY',
})
ALLOWLISTED_ENV_VARS = {
    'WORLD_MONITOR_API_KEY': (
        'Legacy/demo context.py presence-only marker for optional World '
        'Monitor hosted data; not used by pilot cloud/pilot deployment '
        'configuration, defaults empty, enables no authenticated/provider '
        'call, and is intentionally absent from pilot deployment docs.'),
}
SENSITIVE_ENV_RE = re.compile(r'(?i)(TOKEN|KEY|PASSWORD|SECRET)')
DOC_AND_CONFIG_SOURCES = (
    'README.md',
    'docs/platform-contracts.md',
    'docs/pilot-deployment-checklist.md',
    'docs/pilot-api-wiring.md',
    'docs/pilot-onboarding-backend-checklist.md',
    'docs/ops-monitoring-runbook.md',
    'docs/agent-team/founder-gates.md',
    'docs/agent-team/fly-pilot-runbook.md',
    'docs/agent-team/provider-rights-register.md',
    'docs/agent-team/dashboard-api-contract.md',
    'docs/agent-team/pilot-onboarding-rehearsal.md',
    'deploy/fly/fly.toml',
    'deploy/fly/Dockerfile',
    'deploy/fly/Dockerfile.dockerignore',
    'deploy/mining-demo/.env.example',
    'deploy/mining-demo/compose.yaml',
    'deploy/mining-demo/README.md',
    'deploy/render/render.yaml',
    'deploy/render/README.md',
    'deploy/workflows/compose.yaml',
    'deploy/workflows/README.md',
)
SECRET_LIKE_PATTERNS = (
    r'(?i)(?:sk-|ghp_|gho_|github_pat_|AKIA|whsec_|xox[baprs]-)'
    r'[A-Za-z0-9_-]{8,}',
    r'-----BEGIN [A-Z ]*PRIVATE KEY-----',
    r'(?i)pbkdf2_sha256\$[0-9]+\$[0-9a-f]+\$',
)


def _env_object(node):
    if isinstance(node, ast.Name) and node.id in ('env', 'environ'):
        return True
    if isinstance(node, ast.Attribute) and node.attr == 'environ':
        return True
    return False


def scan_env_accesses():
    """Return (names, accesses, dynamic_sites) for corridor_lifeline/*.py."""
    names = set()
    accesses = []
    dynamic_sites = []
    for path in sorted(CORRIDOR.glob('*.py')):
        tree = ast.parse(path.read_text(encoding='utf-8'))

        def walk(node, function=None):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                function = node.name
            if isinstance(node, ast.Call) and isinstance(
                    node.func, ast.Attribute):
                attr = node.func.attr
                if attr == 'getenv':
                    is_env = (isinstance(node.func.value, ast.Name)
                              and node.func.value.id == 'os')
                elif attr in ('get', 'setdefault'):
                    is_env = _env_object(node.func.value)
                else:
                    is_env = False
                if is_env:
                    if (not node.args
                            or not isinstance(node.args[0], ast.Constant)
                            or not isinstance(node.args[0].value, str)):
                        dynamic_sites.append((path.name, node.lineno, function))
                    else:
                        name = node.args[0].value
                        default_node = (
                            node.args[1] if len(node.args) > 1 else None)
                        names.add(name)
                        accesses.append({
                            'module': path.name,
                            'line': node.lineno,
                            'name': name,
                            'kind': attr,
                            'default': default_node,
                        })
            elif isinstance(node, ast.Subscript) and _env_object(node.value):
                sliced = node.slice
                if not (isinstance(sliced, ast.Constant)
                        and isinstance(sliced.value, str)):
                    dynamic_sites.append((path.name, node.lineno, function))
                else:
                    name = sliced.value
                    names.add(name)
                    accesses.append({
                        'module': path.name,
                        'line': node.lineno,
                        'name': name,
                        'kind': 'subscript',
                        'default': None,
                    })
            for child in ast.iter_child_nodes(node):
                walk(child, function)

        walk(tree)
    return names, accesses, dynamic_sites


def write_required_tables(path, tables):
    connection = sqlite3.connect(path)
    try:
        for table in tables:
            quoted = '"' + table.replace('"', '""') + '"'
            connection.execute(
                f'CREATE TABLE {quoted} (id INTEGER PRIMARY KEY, value TEXT)')
        connection.commit()
    finally:
        connection.close()


def make_synthetic_stores(directory):
    for name, tables in readiness.DEFAULT_REQUIRED_TABLES.items():
        write_required_tables(Path(directory) / name, tables)


def valid_cloud_env(**extra):
    env = {
        'ATLASIQ_PUBLIC_ORIGIN': 'https://app.atlasiqco.com',
        'ATLASIQ_ACCESS_TOKEN': TOKEN,
        'ATLASIQ_DATA_DIR': '/var/data/atlasiq',
        'ATLASIQ_PILOT_ONLY': 'true',
        'PORT': '10000',
        'ATLASIQ_CLOUD_AUTO_AI': 'false',
        'ATLASIQ_CLOUD_DAILY_ATTEMPTS': '8',
    }
    env.update(extra)
    return env


class PilotEnvConfigHonestyGateTests(unittest.TestCase):
    def assert_secret_free_error(self, error):
        text = str(error)
        for marker in (SECRET_MARKER, TOKEN, FAKE_KEY, FAKE_PASSWORD,
                       'Traceback', 'File "', 'sqlite3'):
            self.assertNotIn(marker, text)
        self.assertNotRegex(text, SECRET_LIKE_PATTERNS[0])
        self.assertNotRegex(text, SECRET_LIKE_PATTERNS[1])
        self.assertNotRegex(text, SECRET_LIKE_PATTERNS[2])

    def test_env_inventory_is_documented_or_explicitly_allowlisted(self):
        names, accesses, dynamic_sites = scan_env_accesses()
        # Dynamic env-mapping reads are allowed only in the readiness name-only
        # presence check, which iterates caller-supplied required/optional
        # variable names and never returns values.
        for module, _line, function in dynamic_sites:
            self.assertEqual(module, 'pilot_readiness_checks.py')
            self.assertIn(function, ('config_presence_check', 'missing'))
        self.assertEqual(names, EXPECTED_ENV_VARS)
        self.assertEqual(set(ALLOWLISTED_ENV_VARS), {'WORLD_MONITOR_API_KEY'})
        for reason in ALLOWLISTED_ENV_VARS.values():
            self.assertTrue(isinstance(reason, str) and len(reason) > 30)
        self.assertTrue(set(EXPECTED_ENV_VARS) >= set(preflight.REQUIRED_ENV_NAMES))
        self.assertTrue(set(EXPECTED_ENV_VARS) >= set(preflight.OPTIONAL_ENV_NAMES))

        source_texts = {}
        for relative in DOC_AND_CONFIG_SOURCES:
            path = ROOT / relative
            self.assertTrue(path.is_file(), relative)
            source_texts[relative] = path.read_text(
                encoding='utf-8', errors='replace')
        combined_docs = '\n'.join(source_texts.values())
        for name in sorted(EXPECTED_ENV_VARS):
            pattern = (r'(?<![A-Za-z0-9_])' + re.escape(name)
                       + r'(?![A-Za-z0-9_])')
            documented = re.search(pattern, combined_docs) is not None
            if name in ALLOWLISTED_ENV_VARS:
                self.assertFalse(documented, name)
            else:
                self.assertTrue(documented, name)

        # Docs/config examples audited for honesty claims: checklist is not a
        # report, Fly template is prep-only/not deployed, founder gates stay
        # NOT YET READY FOR PILOTS; nothing claims env config alone deploys.
        self.assertIn('not a report',
                      source_texts['docs/pilot-deployment-checklist.md'])
        self.assertIn('NOT DEPLOYED', source_texts['deploy/fly/fly.toml'])
        self.assertIn('PREP ONLY', source_texts['deploy/fly/fly.toml'])
        self.assertIn('NOT YET READY FOR PILOTS',
                      source_texts['docs/agent-team/founder-gates.md'])
        self.assertIn('NOT YET READY FOR PILOTS',
                      source_texts['docs/agent-team/fly-pilot-runbook.md'])
        for awkward in (
                'the service is production-ready',
                'approved for real pilot data',
                'live deployment verified'):
            self.assertNotIn(awkward, combined_docs.lower())

    def test_no_sensitive_env_var_has_hardcoded_nonempty_default(self):
        _, accesses, _ = scan_env_accesses()
        sensitive_accesses = [
            item for item in accesses
            if SENSITIVE_ENV_RE.search(item['name'])]
        self.assertGreater(len(sensitive_accesses), 0)
        for item in sensitive_accesses:
            default = item['default']
            if default is None:
                continue
            self.assertIsInstance(default, ast.Constant, item)
            self.assertIn(default.value, ('', None), item)
        # Static backend assignment check: no literal secret assigned to env.
        for path in sorted(CORRIDOR.glob('*.py')):
            text = path.read_text(encoding='utf-8')
            self.assertIsNone(
                re.search(
                    r"os\.environ\[['\"][A-Z0-9_]*(?:TOKEN|KEY|PASSWORD|"
                    r"SECRET)['\"]\]\s*=\s*['\"][^'\"]+['\"]", text),
                path.name)
            self.assertIsNone(
                re.search(
                    r"os\.environ\.setdefault\(\s*['\"][A-Z0-9_]*"
                    r"(?:TOKEN|KEY|PASSWORD|SECRET)['\"]\s*,\s*['\"][^'\"]+",
                    text), path.name)
            for pattern in SECRET_LIKE_PATTERNS:
                self.assertIsNone(re.search(pattern, text), (path.name, pattern))

        # Deploy/config examples never hardcode secret values.
        env_example = (ROOT / 'deploy/mining-demo/.env.example').read_text(
            encoding='utf-8')
        for line in env_example.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith('#'):
                continue
            if '=' not in stripped:
                continue
            key, value = stripped.split('=', 1)
            if SENSITIVE_ENV_RE.search(key):
                self.assertEqual(value.strip(), '', key)
            self.assertIsNone(
                re.search(SECRET_LIKE_PATTERNS[0], value), key)

        render = (ROOT / 'deploy/render/render.yaml').read_text(
            encoding='utf-8')
        lines = render.splitlines()
        for index, line in enumerate(lines):
            match = re.match(r'\s*- key: ([A-Z0-9_]+)\s*$', line)
            if not match or not SENSITIVE_ENV_RE.search(match.group(1)):
                continue
            following = '\n'.join(lines[index + 1:index + 3])
            self.assertTrue(
                'generateValue: true' in following
                or 'sync: false' in following,
                (match.group(1), following))

        for name in ('deploy/mining-demo/compose.yaml',
                     'deploy/workflows/compose.yaml'):
            text = (ROOT / name).read_text(encoding='utf-8')
            for line in text.splitlines():
                stripped = line.strip()
                if not stripped or stripped.startswith('#'):
                    continue
                match = re.match(
                    r'([A-Z0-9_]*(?:TOKEN|KEY|PASSWORD|SECRET)[A-Z0-9_]*):\s*(.*)$',
                    stripped)
                if not match:
                    continue
                value = match.group(2).strip()
                self.assertTrue(
                    value in ('""', "''", '')
                    or value.startswith('"${') or value.startswith('${'),
                    (name, stripped))

        fly = (ROOT / 'deploy/fly/fly.toml').read_text(encoding='utf-8')
        for line in fly.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith('#'):
                continue
            match = re.match(r'^([A-Z0-9_]+)\s*=', stripped)
            if match:
                self.assertIsNone(
                    SENSITIVE_ENV_RE.search(match.group(1)), stripped)
            self.assertIsNone(re.search(SECRET_LIKE_PATTERNS[0], stripped))

    def test_missing_or_invalid_required_config_fails_closed_secret_free(self):
        config = cloud_server.load_config(valid_cloud_env())
        self.assertEqual(config.origin, 'https://app.atlasiqco.com')
        self.assertEqual(config.port, 10000)
        self.assertTrue(config.pilot_only)
        self.assertFalse(config.auto_ai)

        missing_or_invalid = [
            {'ATLASIQ_PUBLIC_ORIGIN': None},
            {'ATLASIQ_PUBLIC_ORIGIN': ''},
            {'ATLASIQ_PUBLIC_ORIGIN': 'http://app.atlasiqco.com'},
            {'ATLASIQ_PUBLIC_ORIGIN':
                'https://user:' + SECRET_MARKER + '@app.atlasiqco.com'},
            {'ATLASIQ_PUBLIC_ORIGIN':
                'https://app.atlasiqco.com/?token=' + SECRET_MARKER},
            {'ATLASIQ_ACCESS_TOKEN': None},
            {'ATLASIQ_ACCESS_TOKEN': ''},
            {'ATLASIQ_ACCESS_TOKEN': SECRET_MARKER + ' '},
            {'ATLASIQ_ACCESS_TOKEN': 12345},
            {'PORT': '0'},
            {'PORT': '65536'},
            {'PORT': 'not-a-port-' + SECRET_MARKER},
            {'ATLASIQ_PILOT_ONLY': 'yes-' + SECRET_MARKER},
            {'ATLASIQ_CLOUD_AUTO_AI': 'true'},
            {'ATLASIQ_CLOUD_AUTO_AI': '1'},
            {'ATLASIQ_CLOUD_AUTO_AI': 'true',
             'OPENAI_API_KEY': SECRET_MARKER, 'OPENAI_MODEL': ''},
            {'ATLASIQ_CLOUD_DAILY_ATTEMPTS': '25'},
            {'ATLASIQ_CLOUD_DAILY_ATTEMPTS': '0'},
            {'ATLASIQ_CLOUD_LOCAL_DEV': 'TRUE'},
            {'ATLASIQ_DATA_DIR': 'relative/' + SECRET_MARKER},
            {'ATLASIQ_DATA_DIR': '/var/data/../' + SECRET_MARKER},
        ]
        for overrides in missing_or_invalid:
            with self.subTest(overrides=tuple(sorted(overrides))):
                env = valid_cloud_env()
                for key, value in overrides.items():
                    if value is None:
                        env.pop(key, None)
                    else:
                        env[key] = value
                try:
                    cloud_server.load_config(env)
                except ValueError as error:
                    self.assert_secret_free_error(error)
                else:
                    self.fail(
                        'invalid config did not fail closed: '
                        + repr(sorted(overrides)))

        # Local/nonloopback startup validation and strict flags fail closed.
        with self.assertRaises(ValueError) as caught:
            validate_local_config('0.0.0.0', '', '')
        self.assertEqual(
            str(caught.exception),
            'Nonloopback requires a 32-1024 character printable ATLASIQ_ACCESS_TOKEN')
        self.assert_secret_free_error(caught.exception)
        with self.assertRaises(ValueError) as caught:
            validate_local_config(
                '0.0.0.0', SECRET_MARKER + '\n',
                'https://app.atlasiqco.com')
        self.assert_secret_free_error(caught.exception)
        with self.assertRaises(ValueError) as caught:
            validate_local_config('0.0.0.0', TOKEN, 'http://' + SECRET_MARKER)
        self.assert_secret_free_error(caught.exception)
        with self.assertRaises(ValueError) as caught:
            parse_pilot_only('yes-' + SECRET_MARKER)
        self.assertEqual(str(caught.exception),
                         'ATLASIQ_PILOT_ONLY must be true or false')
        self.assert_secret_free_error(caught.exception)
        with self.assertRaises(ValueError) as caught:
            runtime_config.validate_public_origin(SECRET_MARKER)
        self.assert_secret_free_error(caught.exception)
        with self.assertRaises(ValueError) as caught:
            runtime_config.parse_dev_origins('*.' + SECRET_MARKER)
        self.assert_secret_free_error(caught.exception)

        # Preflight required-name presence fails closed for every missing
        # required variable name (name-only checks; no values echoed).
        with tempfile.TemporaryDirectory() as raw_tmp:
            data_dir = Path(raw_tmp) / 'synthetic-data'
            data_dir.mkdir(mode=0o700)
            make_synthetic_stores(data_dir)
            base_env = valid_cloud_env(OPENAI_API_KEY='', OPENAI_MODEL='')
            for missing_name in preflight.REQUIRED_ENV_NAMES:
                env = dict(base_env)
                env.pop(missing_name, None)
                report = preflight.run_deploy_preflight(
                    data_dir, environ=env)
                items = {item['item']: item for item in report['items']}
                self.assertNotEqual(
                    items['env_presence']['status'], 'pass', missing_name)
                self.assertEqual(report['overall_status'], 'fail')
                self.assertIn('env_presence', report['blocking_failures'])
                self.assert_secret_free_error(
                    json.dumps(report, sort_keys=True))

    def test_env_alone_cannot_flip_honesty_labels_to_production_ready(self):
        names, accesses, _ = scan_env_accesses()
        for name in names:
            for forbidden in ('PRODUCTION', 'READY', 'VERIFIED',
                              'REAL_DATA', 'SYNTHETIC', 'MODELLED',
                              'LIVE_MODE', 'LABEL'):
                self.assertNotIn(forbidden, name.upper(), name)
        # No config object field claims production/ready/verified labels.
        config_fields = {field.name for field in dataclass_fields(
            cloud_server.CloudConfig)}
        for field_name in config_fields:
            for forbidden in ('ready', 'production', 'verified', 'synthetic',
                              'modelled', 'label'):
                self.assertNotIn(forbidden, field_name.lower())

        minimal_env = valid_cloud_env()
        maximal_env = valid_cloud_env(
            ATLASIQ_CORS_DEV_ORIGINS='',
            ATLASIQ_CLOUD_AUTO_AI='true',
            ATLASIQ_CLOUD_DAILY_ATTEMPTS='24',
            ATLASIQ_CLOUD_LOCAL_DEV='true',
            OPENAI_API_KEY=FAKE_KEY,
            OPENAI_MODEL='synthetic-model',
            ATLASIQ_OPENAI_MODEL='synthetic-alt-model',
            RENDER_EXTERNAL_URL='https://ignored-render.example.invalid',
            WORLD_MONITOR_API_KEY=SECRET_MARKER,
            FLY_API_TOKEN=SECRET_MARKER,
            SMTP_HOST='synthetic-smtp.example.invalid',
            SMTP_PORT='587',
            SMTP_USERNAME='synthetic-smtp-user',
            SMTP_PASSWORD=SECRET_MARKER,
            SMTP_FROM='synthetic-from@example.invalid',
        )
        loaded = cloud_server.load_config(maximal_env)
        self.assertTrue(loaded.pilot_only)
        self.assertTrue(loaded.auto_ai)
        self.assertTrue(loaded.local_development)
        self.assertEqual(loaded.daily_attempts, 24)
        self.assertEqual(loaded.port, 10000)

        with tempfile.TemporaryDirectory() as raw_tmp:
            data_dir = Path(raw_tmp) / 'synthetic-data'
            data_dir.mkdir(mode=0o700)
            make_synthetic_stores(data_dir)
            minimal_report = preflight.run_deploy_preflight(
                data_dir, environ=minimal_env)
            maximal_report = preflight.run_deploy_preflight(
                data_dir, environ=maximal_env)
            # Values are never read into reports: same present names => same
            # deterministic report despite production-looking flag values.
            self.assertEqual(maximal_report, minimal_report)
            self.assertFalse(maximal_report['ready_for_deployment'])
            self.assertTrue(maximal_report['not_yet_ready_for_pilots'])
            self.assertTrue(maximal_report['founder_gates_open'])
            self.assertEqual(maximal_report['verdict'], 'not_ready')
            self.assertEqual(maximal_report['overall_status'], 'gap')
            self.assertEqual(
                set(maximal_report['founder_gates_awaiting_jaydeane']),
                set(preflight.FOUNDER_GATE_NAMES))
            for item in maximal_report['items']:
                if item['founder_gate']:
                    self.assertEqual(item['status'], 'gap')
                    self.assertEqual(item['awaiting'], 'Jaydeane')
            self.assertIn('NOT YET READY FOR PILOTS',
                          maximal_report['notice'])
            dumped = json.dumps(maximal_report, sort_keys=True)
            for marker in (SECRET_MARKER, FAKE_KEY, TOKEN):
                self.assertNotIn(marker, dumped)

        # Founder gates remain static gaps regardless of env; smoke and facade
        # honesty flags are fixed constants/fields, not env-derived.
        for item in preflight.founder_gate_items():
            self.assertEqual(item['status'], 'gap')
            self.assertTrue(item['founder_gate'])
            self.assertEqual(item['awaiting'], 'Jaydeane')
        self.assertTrue(smoke.NOTICE.endswith('NOT YET READY FOR PILOTS.'))
        self.assertEqual(smoke.DENIED_STATUSES, (401, 403))
        self.assertIn('NOT YET READY FOR PILOTS', smoke.NOTICE)
        with facade.PilotAgentFacade(':memory:') as summary:
            info = summary.facade_info()
            self.assertTrue(info['read_only'])
            self.assertFalse(info['mutation_performed'])
            self.assertFalse(info['network_used'])
            self.assertFalse(info['llm_used'])
            self.assertTrue(info['synthetic_only'])
            self.assertTrue(info['modelled_and_measured_labels_preserved'])
            self.assertTrue(info['not_yet_ready_for_pilots'])


if __name__ == '__main__':
    unittest.main()
