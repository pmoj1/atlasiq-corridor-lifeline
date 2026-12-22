"""A544 static Fly.io deployment-config gate proof (no network/flyctl/docker).

Synthetic/local only: reads committed config/source text, parses fly.toml with
stdlib tomllib, runs the read-only preflight checker against disposable temp
SQLite fixtures, and uses offline config validators. No flyctl, Docker build,
network/DNS/provider/SMTP/deployment call, secret value or customer data is
used. **NOT YET READY FOR PILOTS** retained.
"""

import ast
import json
import re
from pathlib import Path
import sqlite3
import tempfile
import tomllib
import unittest
from urllib.parse import urlsplit

from corridor_lifeline import cloud_server
from corridor_lifeline import pilot_deploy_preflight as preflight
from corridor_lifeline import pilot_deploy_smoke as smoke
from corridor_lifeline import pilot_readiness_checks as readiness

ROOT = Path(__file__).resolve().parents[1]
FLY_TOML_PATH = ROOT / 'deploy' / 'fly' / 'fly.toml'
FLY_DOCKERFILE_PATH = ROOT / 'deploy' / 'fly' / 'Dockerfile'
FLY_IGNORE_PATH = ROOT / 'deploy' / 'fly' / 'Dockerfile.dockerignore'
CLOUD_SERVER_PATH = ROOT / 'corridor_lifeline' / 'cloud_server.py'
MINING_SERVER_PATH = ROOT / 'corridor_lifeline' / 'mining_server.py'

SECRET_ENV_NAMES = (
    'ATLASIQ_ACCESS_TOKEN', 'OPENAI_API_KEY', 'OPENAI_MODEL', 'SMTP_HOST',
    'SMTP_PORT', 'SMTP_USERNAME', 'SMTP_PASSWORD', 'SMTP_FROM',
)
NON_SECRET_ENV = {
    'PORT': '10000',
    'ATLASIQ_DATA_DIR': '/var/data/atlasiq',
    'ATLASIQ_PUBLIC_ORIGIN': 'https://app.atlasiqco.com',
    'ATLASIQ_PILOT_ONLY': 'true',
    'ATLASIQ_CLOUD_AUTO_AI': 'false',
    'ATLASIQ_CLOUD_DAILY_ATTEMPTS': '8',
}
SYNTHETIC_TOKEN = 'synthetic-a544-offline-token-' + 'x' * 32
SYNTHETIC_SECRET_MARKER = 'SYNTHETIC-A544-MARKER-7ad1'
FORBIDDEN_ARTEFACT_NAMES = (
    '.env', 'secrets', 'data/', 'tests/', 'artifacts/', '.git',
    'pilot.sqlite3', 'auth.sqlite3', 'mining.sqlite3',
)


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


def directory_snapshot(directory):
    return {
        str(path.relative_to(directory)): path.read_bytes()
        for path in sorted(Path(directory).rglob('*')) if path.is_file()
    }


class PilotFlyConfigGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.toml_text = FLY_TOML_PATH.read_text(encoding='utf-8')
        cls.config = tomllib.loads(cls.toml_text)
        cls.dockerfile = FLY_DOCKERFILE_PATH.read_text(encoding='utf-8')
        cls.dockerignore = FLY_IGNORE_PATH.read_text(encoding='utf-8')
        cls.cloud_source = CLOUD_SERVER_PATH.read_text(encoding='utf-8')
        cls.server_source = MINING_SERVER_PATH.read_text(encoding='utf-8')

    def test_fly_toml_parses_and_matches_dockerfile_server_bind_and_health(self):
        config = self.config
        self.assertEqual(config['app'], 'atlasiq-pilot')
        self.assertEqual(config['primary_region'], 'syd')
        self.assertEqual(config['build'], {'dockerfile': 'deploy/fly/Dockerfile'})
        self.assertEqual(
            (ROOT / config['build']['dockerfile']).resolve(),
            FLY_DOCKERFILE_PATH.resolve())
        self.assertEqual(config['env'], NON_SECRET_ENV)

        service = config['http_service']
        self.assertEqual(service['internal_port'], 10000)
        self.assertEqual(service['internal_port'], int(config['env']['PORT']))
        self.assertTrue(service['force_https'])
        self.assertEqual(service['auto_stop_machines'], 'off')
        self.assertFalse(service['auto_start_machines'])
        self.assertEqual(service['min_machines_running'], 1)
        self.assertEqual(service['processes'], ['app'])
        self.assertEqual(len(service['checks']), 1)
        check = service['checks'][0]
        self.assertEqual(check['method'], 'GET')
        self.assertEqual(check['path'], '/api/health')
        for field in ('grace_period', 'interval', 'timeout'):
            self.assertRegex(check[field], r'^[0-9]+(?:ms|s|m)$')
        origin = urlsplit(config['env']['ATLASIQ_PUBLIC_ORIGIN'])
        self.assertEqual(origin.scheme, 'https')
        self.assertEqual(origin.netloc, 'app.atlasiqco.com')
        # Fly's private health check must carry the exact public Host that
        # cloud_server enforces on every request.
        self.assertEqual(check['headers'], {'Host': origin.netloc})
        self.assertEqual(check['path'], smoke.HEALTH_PATH)

        mount = config['mounts'][0]
        self.assertEqual(len(config['mounts']), 1)
        self.assertEqual(mount, {
            'source': 'atlasiq_data', 'destination': '/var/data'})
        self.assertEqual(
            Path(config['env']['ATLASIQ_DATA_DIR']),
            Path(mount['destination']) / 'atlasiq')
        vm = config['vm'][0]
        self.assertEqual(len(config['vm']), 1)
        self.assertEqual(vm['cpu_kind'], 'shared')
        self.assertEqual(vm['cpus'], 1)
        self.assertEqual(vm['memory'], '512mb')

        # Dockerfile and server bind/health match the toml values.
        self.assertIn(
            'ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PORT=10000 '
            'ATLASIQ_DATA_DIR=/var/data/atlasiq', self.dockerfile)
        self.assertRegex(self.dockerfile, r'(?m)^EXPOSE 10000$')
        self.assertIn(
            'CMD ["python", "-m", "corridor_lifeline.cloud_server"]',
            self.dockerfile)
        self.assertIn("HEALTHCHECK", self.dockerfile)
        self.assertIn('/api/health', self.dockerfile)
        self.assertRegex(
            self.cloud_source,
            r"server_factory\(\('0\.0\.0\.0', config\.port\)")
        self.assertIn('port: int = 10000', self.cloud_source)
        self.assertIn("raw_port = env.get('PORT', '10000')", self.cloud_source)
        self.assertRegex(
            self.cloud_source,
            r"self\.headers\.get\('Host'\) == allowed_host")
        self.assertRegex(
            self.server_source,
            r"if path == '/api/health':\s*\n\s*return self\.reply\(")

        # Offline real config validator accepts the committed non-secret env
        # plus a synthetic in-memory token (no secret read/network call).
        loaded = cloud_server.load_config({
            **config['env'],
            'ATLASIQ_ACCESS_TOKEN': SYNTHETIC_TOKEN,
        })
        self.assertEqual(loaded.origin, config['env']['ATLASIQ_PUBLIC_ORIGIN'])
        self.assertEqual(loaded.port, service['internal_port'])
        self.assertEqual(loaded.data_dir, config['env']['ATLASIQ_DATA_DIR'])
        self.assertTrue(loaded.pilot_only)
        self.assertFalse(loaded.auto_ai)
        self.assertEqual(loaded.daily_attempts, 8)
        self.assertFalse(loaded.local_development)

    def test_no_secrets_or_secret_looking_values_in_fly_config_and_dockerfile(self):
        config = self.config
        self.assertEqual(set(config['env']), set(NON_SECRET_ENV))
        for name in SECRET_ENV_NAMES:
            self.assertNotIn(name, config['env'])
            # Secret names may be documented only in comments, never active
            # config assignments.
            self.assertIsNone(
                re.search(rf'(?m)^\s*{re.escape(name)}\s*=', self.toml_text),
                name)
            self.assertIn(name, self.toml_text)
        secret_patterns = (
            r'(?i)(?:sk-|ghp_|gho_|github_pat_|AKIA|whsec_|xox[baprs]-)'
            r'[A-Za-z0-9_-]{8,}',
            r'-----BEGIN [A-Z ]*PRIVATE KEY-----',
            r'(?im)^\s*(?:password|passwd|secret|token|api[_-]?key)\s*[:=]\s*\S+',
            r'(?i)pbkdf2_sha256\$[0-9]+\$[0-9a-f]+\$',
            r'(?i)\b(?:ATLASIQ_ACCESS_TOKEN|SMTP_PASSWORD|OPENAI_API_KEY)\s*=\s*\S+',
        )
        for name, text in (
                ('fly.toml', self.toml_text),
                ('Dockerfile', self.dockerfile),
                ('dockerignore', self.dockerignore)):
            for pattern in secret_patterns:
                self.assertIsNone(re.search(pattern, text), (name, pattern))
        for value in config['env'].values():
            self.assertNotIn(SYNTHETIC_SECRET_MARKER, value)
            self.assertNotRegex(
                value,
                r'(?i)(?:sk-|ghp_|gho_|github_pat_|AKIA|whsec_|'
                r'password=|token=|secret=)')
        # Dockerfile only references base digest and lock/source copies; no
        # secret env values or ARG secrets are baked in.
        self.assertNotRegex(self.dockerfile, r'(?m)^\s*ARG\s+.*(?:TOKEN|KEY|SECRET|PASSWORD)')
        self.assertNotRegex(self.dockerfile, r'(?m)^\s*ENV\s+.*(?:TOKEN|KEY|SECRET|PASSWORD)')
        self.assertIn('/var/data/atlasiq', self.dockerfile)

    def test_dockerignore_allowlist_excludes_data_secrets_tests_and_artefacts(self):
        rules = [
            line.strip() for line in self.dockerignore.splitlines()
            if line.strip() and not line.strip().startswith('#')
        ]
        self.assertEqual(rules[0], '*')
        negations = [line for line in rules if line.startswith('!')]
        self.assertEqual(negations, [
            '!requirements-platform.lock',
            '!corridor_lifeline/',
            '!corridor_lifeline/**',
            '!config/',
            '!config/locations.json',
        ])
        self.assertEqual(
            [line for line in rules if not line.startswith('!')],
            ['*', '**/__pycache__/', '**/*.pyc'])
        for rule in rules:
            if rule.startswith('!'):
                for forbidden in FORBIDDEN_ARTEFACT_NAMES:
                    self.assertNotIn(forbidden, rule)
                self.assertNotIn('tests', rule)
                self.assertNotIn('artifacts', rule)
                self.assertNotIn('deploy', rule)
        # Dockerfile COPY sources are strictly within the allowlist.
        copies = [line.strip() for line in self.dockerfile.splitlines()
                  if line.startswith('COPY ')]
        self.assertEqual(copies, [
            'COPY requirements-platform.lock /app/requirements-platform.lock',
            'COPY --chown=10001:10001 corridor_lifeline/ /app/corridor_lifeline/',
            'COPY --chown=10001:10001 config/locations.json /app/config/locations.json',
        ])
        for line in copies:
            source = line.split()[1]
            if source.startswith('--chown='):
                source = line.split()[2]
            self.assertTrue(
                source.startswith(('requirements-platform.lock',
                                   'corridor_lifeline/', 'config/locations.json')),
                source)
            for forbidden in FORBIDDEN_ARTEFACT_NAMES:
                self.assertNotIn(forbidden, source)

    def test_root_bootstrap_is_documented_and_cloud_server_drops_to_uid_10001(self):
        # Honest documentation: image intentionally starts as root only to
        # create/chown the mounted data directory, then cloud_server drops to
        # UID/GID 10001 before service/listener/worker start.
        self.assertRegex(self.dockerfile, r'(?m)^USER root$')
        self.assertNotRegex(self.dockerfile, r'(?m)^USER\s+(?!root\b)')
        self.assertIn('groupadd --gid 10001 atlasiq', self.dockerfile)
        self.assertIn('useradd --uid 10001 --gid 10001', self.dockerfile)
        self.assertIn('chown 10001:10001 /var/data/atlasiq', self.dockerfile)
        self.assertRegex(self.dockerfile, r'(?i)bootstraps.*drops|drops.*10001')
        self.assertIn('os.setgroups([])', self.cloud_source)
        self.assertIn('os.setgid(10001)', self.cloud_source)
        self.assertIn('os.setuid(10001)', self.cloud_source)
        self.assertRegex(
            self.cloud_source,
            r"if str\(directory\) != '/var/data/atlasiq':")
        self.assertRegex(
            self.cloud_source,
            r"prepare_data_directory\(config\.data_dir\)")
        self.assertRegex(
            self.cloud_source,
            r"def main\(\):(?s:.*?)prepare_data_directory\(config\.data_dir\)"
            r"(?s:.*?)run_cloud\(")

    def test_preflight_checker_agrees_with_committed_config_and_keeps_secrets_out(self):
        # Static name agreement: fly.toml env keys are exactly the preflight
        # non-secret required+optional names; the only missing required name is
        # the documented secret ATLASIQ_ACCESS_TOKEN set via Fly secrets.
        fly_env_keys = set(self.config['env'])
        required = set(preflight.REQUIRED_ENV_NAMES)
        optional = set(preflight.OPTIONAL_ENV_NAMES)
        self.assertEqual(fly_env_keys, (required | optional) - {'ATLASIQ_ACCESS_TOKEN'})
        self.assertEqual(required - fly_env_keys, {'ATLASIQ_ACCESS_TOKEN'})
        self.assertIn('ATLASIQ_ACCESS_TOKEN', self.toml_text)
        self.assertEqual(optional, {
            'PORT', 'ATLASIQ_CLOUD_AUTO_AI', 'ATLASIQ_CLOUD_DAILY_ATTEMPTS'})
        for name in preflight.REQUIRED_ENV_NAMES + preflight.OPTIONAL_ENV_NAMES:
            self.assertIn(name, fly_env_keys | {'ATLASIQ_ACCESS_TOKEN'})

        with tempfile.TemporaryDirectory() as raw_tmp:
            data_dir = Path(raw_tmp) / 'synthetic-data'
            data_dir.mkdir(mode=0o700)
            make_synthetic_stores(data_dir)
            before = directory_snapshot(data_dir)
            synthetic_env = {
                **self.config['env'],
                'ATLASIQ_ACCESS_TOKEN': SYNTHETIC_TOKEN,
                'FLY_API_TOKEN': SYNTHETIC_SECRET_MARKER,
                'SMTP_PASSWORD': SYNTHETIC_SECRET_MARKER,
                'OPENAI_API_KEY': SYNTHETIC_SECRET_MARKER,
            }
            report = preflight.run_deploy_preflight(
                data_dir, environ=synthetic_env)
            self.assertEqual(directory_snapshot(data_dir), before)
            self.assertEqual(
                sorted(path.name for path in data_dir.iterdir()),
                sorted(readiness.DEFAULT_REQUIRED_TABLES))
            self.assertFalse(any(
                path.name.startswith(preflight.PROBE_PREFIX)
                for path in data_dir.iterdir()))
            items = {item['item']: item for item in report['items']}
            self.assertEqual(set(items), {
                'env_presence', 'data_dir_writable', 'sqlite_integrity',
                'founder_fly_token', 'founder_dns', 'founder_smtp',
                'founder_pricing'})
            for name in ('env_presence', 'data_dir_writable',
                         'sqlite_integrity'):
                self.assertEqual(items[name]['status'], 'pass', name)
            for name in preflight.FOUNDER_GATE_NAMES:
                self.assertEqual(items[name]['status'], 'gap')
                self.assertTrue(items[name]['founder_gate'])
                self.assertEqual(items[name]['awaiting'], 'Jaydeane')
            self.assertTrue(report['preparation_only'])
            self.assertTrue(report['read_only'])
            self.assertFalse(report['deployment_performed'])
            self.assertEqual(report['network_calls'], 0)
            self.assertEqual(report['external_calls'], 0)
            self.assertEqual(report['persistent_mutations'], 0)
            self.assertTrue(report['ephemeral_probe_removed'])
            self.assertFalse(report['secret_values_in_output'])
            self.assertFalse(report['secret_values_logged'])
            self.assertFalse(report['ready_for_deployment'])
            self.assertTrue(report['not_yet_ready_for_pilots'])
            self.assertTrue(report['founder_gates_open'])
            self.assertEqual(report['verdict'], 'not_ready')
            self.assertEqual(report['overall_status'], 'gap')
            self.assertEqual(report['blocking_failures'], [])
            self.assertEqual(report['counts'], {
                'total': 7, 'pass': 3, 'fail': 0, 'gap': 4})
            dumped = json.dumps(report, sort_keys=True)
            self.assertNotIn(SYNTHETIC_SECRET_MARKER, dumped)
            self.assertNotIn(SYNTHETIC_TOKEN, dumped)
            self.assertNotIn(str(data_dir), dumped)

            # Missing the secret name in the environment fails closed (name
            # presence only; no secret value is read or echoed).
            missing = preflight.run_deploy_preflight(
                data_dir, environ=dict(self.config['env']))
            missing_items = {
                item['item']: item for item in missing['items']}
            self.assertNotEqual(
                missing_items['env_presence']['status'], 'pass')
            self.assertEqual(missing['overall_status'], 'fail')
            self.assertIn('env_presence', missing['blocking_failures'])

    def test_smoke_and_preflight_static_surfaces_match_committed_routes(self):
        self.assertEqual(smoke.HEALTH_PATH, '/api/health')
        self.assertEqual(smoke.DENIED_STATUSES, (401, 403))
        self.assertIn("if path == '/api/health'", self.server_source)
        for path in smoke.LEGACY_DEMO_PATHS:
            # Every legacy/demo probe path is either an exact blocked route or
            # under a blocked prefix in mining_server.
            self.assertTrue(
                path in self.server_source or path.startswith('/api/mining'),
                path)
        for path in smoke.PROTECTED_PILOT_PATHS:
            self.assertTrue(path.startswith('/api/pilot/'), path)
            self.assertIn(path, self.server_source)
        # Modules remain read-only/network-free statically (no network import).
        forbidden_modules = {
            'socket', 'ssl', 'http', 'http.client', 'urllib.request',
            'urllib.error', 'requests', 'httpx', 'smtplib', 'subprocess',
        }
        for path in (
                ROOT / 'corridor_lifeline' / 'pilot_deploy_preflight.py',
                ROOT / 'corridor_lifeline' / 'pilot_deploy_smoke.py'):
            tree = ast.parse(path.read_text(encoding='utf-8'))
            imported = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    imported.update(alias.name for alias in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    imported.add(node.module)
            self.assertFalse(imported & forbidden_modules,
                             (path.name, imported))


if __name__ == '__main__':
    unittest.main()
