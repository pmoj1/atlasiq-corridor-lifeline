"""Static and loopback checks for the prepared Fly.io pilot deployment template.

No flyctl, Docker daemon, DNS, secret manager, billing account, provider call or
deployment is used. The HTTP probe uses a disposable synthetic service only.
"""
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import re
import tempfile
import threading
import tomllib
import unittest
from urllib.parse import urlsplit

from corridor_lifeline.cloud_server import CloudConfig, _cloud_handler, load_config
from corridor_lifeline.mining_server import MiningService

ROOT = Path(__file__).resolve().parents[1]
FLY_TOML = ROOT / 'deploy/fly/fly.toml'
FLY_DOCKERFILE = ROOT / 'deploy/fly/Dockerfile'
FLY_DOCKERIGNORE = ROOT / 'deploy/fly/Dockerfile.dockerignore'
RUNBOOK = ROOT / 'docs/agent-team/fly-pilot-runbook.md'
RENDER_DOCKERFILE = ROOT / 'deploy/render/Dockerfile'

NON_SECRET_ENV = {
    'PORT': '10000',
    'ATLASIQ_DATA_DIR': '/var/data/atlasiq',
    'ATLASIQ_PUBLIC_ORIGIN': 'https://app.atlasiqco.com',
    'ATLASIQ_PILOT_ONLY': 'true',
    'ATLASIQ_CLOUD_AUTO_AI': 'false',
    'ATLASIQ_CLOUD_DAILY_ATTEMPTS': '8',
}
SECRET_ENV_NAMES = (
    'ATLASIQ_ACCESS_TOKEN',
    'OPENAI_API_KEY',
    'OPENAI_MODEL',
    'SMTP_HOST',
    'SMTP_PORT',
    'SMTP_USERNAME',
    'SMTP_PASSWORD',
    'SMTP_FROM',
)
VERIFIED_BASE = 'python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14'


class FlyDeployConfigTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = tomllib.loads(FLY_TOML.read_text(encoding='utf-8'))
        cls.runbook = RUNBOOK.read_text(encoding='utf-8')

    def test_fly_toml_matches_cloud_entrypoint_and_health_route(self):
        config = self.config
        self.assertTrue(config['app'])
        self.assertEqual(config['primary_region'], 'syd')
        self.assertEqual(config['build'], {'dockerfile': 'deploy/fly/Dockerfile'})
        self.assertEqual((ROOT / config['build']['dockerfile']).resolve(), FLY_DOCKERFILE.resolve())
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
        # Fly's private-network health check must send the exact Host enforced by
        # cloud_server._public_origin_handler.valid_host().
        self.assertEqual(check['headers'], {'Host': origin.netloc})

        self.assertEqual(len(config['mounts']), 1)
        mount = config['mounts'][0]
        self.assertEqual(mount['source'], 'atlasiq_data')
        self.assertEqual(mount['destination'], '/var/data')
        self.assertEqual(Path(config['env']['ATLASIQ_DATA_DIR']), Path(mount['destination']) / 'atlasiq')
        self.assertEqual(len(config['vm']), 1)
        self.assertEqual(config['vm'][0]['cpu_kind'], 'shared')
        self.assertEqual(config['vm'][0]['cpus'], 1)
        self.assertEqual(config['vm'][0]['memory'], '512mb')

        # The same non-secret env (plus a synthetic test-only token in memory)
        # is accepted by the real cloud entrypoint validator.
        loaded = load_config({**config['env'], 'ATLASIQ_ACCESS_TOKEN': 'offline-token-' + 'x' * 32})
        self.assertEqual(loaded.origin, 'https://app.atlasiqco.com')
        self.assertEqual(loaded.port, service['internal_port'])
        self.assertEqual(loaded.data_dir, config['env']['ATLASIQ_DATA_DIR'])
        self.assertTrue(loaded.pilot_only)
        self.assertFalse(loaded.auto_ai)
        self.assertEqual(loaded.daily_attempts, 8)

    def test_secret_values_are_absent_and_names_are_comment_only(self):
        text = FLY_TOML.read_text(encoding='utf-8')
        self.assertEqual(self.config['env'], NON_SECRET_ENV)
        for name in SECRET_ENV_NAMES:
            self.assertNotIn(name, self.config['env'])
            # No active assignment of a secret key (comments may document names).
            self.assertIsNone(re.search(rf'^\s*{re.escape(name)}\s*=', text, re.MULTILINE), name)
            self.assertIn(name, text)
        self.assertIsNone(re.search(r'(?:sk-|ghp_|github_pat_|AKIA)[A-Za-z0-9_-]{12,}', text))
        self.assertNotIn('SMTP_PASSWORD=', text)
        self.assertNotIn('ATLASIQ_ACCESS_TOKEN=', text)

    def test_dockerfile_reuses_cloud_pattern_pinned_lock_and_port(self):
        dockerfile = FLY_DOCKERFILE.read_text(encoding='utf-8')
        render = RENDER_DOCKERFILE.read_text(encoding='utf-8')
        froms = [line for line in dockerfile.splitlines() if line.startswith('FROM ')]
        self.assertEqual(froms, [f'FROM {VERIFIED_BASE}'])
        self.assertIn(f'FROM {VERIFIED_BASE}', render)
        self.assertIn('COPY requirements-platform.lock /app/requirements-platform.lock', dockerfile)
        self.assertIn('pip install --no-cache-dir -r /app/requirements-platform.lock', dockerfile)
        self.assertIn('COPY --chown=10001:10001 corridor_lifeline/ /app/corridor_lifeline/', dockerfile)
        self.assertIn('COPY --chown=10001:10001 config/locations.json /app/config/locations.json', dockerfile)
        self.assertIn('ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PORT=10000 ATLASIQ_DATA_DIR=/var/data/atlasiq', dockerfile)
        self.assertRegex(dockerfile, r'(?m)^USER root$')
        self.assertRegex(dockerfile, r'(?m)^EXPOSE 10000$')
        self.assertIn("HEALTHCHECK", dockerfile)
        self.assertIn('/api/health', dockerfile)
        self.assertIn("ATLASIQ_PUBLIC_ORIGIN", dockerfile)
        self.assertIn('CMD ["python", "-m", "corridor_lifeline.cloud_server"]', dockerfile)

        ignore = FLY_DOCKERIGNORE.read_text(encoding='utf-8').splitlines()
        for rule in ('*', '!requirements-platform.lock', '!corridor_lifeline/', '!corridor_lifeline/**',
                     '!config/locations.json'):
            self.assertIn(rule, [line.strip() for line in ignore])

    def test_real_pilot_only_cloud_handler_accepts_configured_health_check(self):
        origin = self.config['env']['ATLASIQ_PUBLIC_ORIGIN']
        host = urlsplit(origin).netloc
        check = self.config['http_service']['checks'][0]
        token = 'offline-token-' + 'x' * 40
        with tempfile.TemporaryDirectory() as tmp:
            service = MiningService(tmp, '', origin, pilot_only=True, auth_iterations=1000)
            config = CloudConfig(origin, token, tmp, 10000, False, 8, True)
            server = ThreadingHTTPServer(('127.0.0.1', 0), _cloud_handler(service, config))
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                def request(path, request_host):
                    connection = HTTPConnection('127.0.0.1', server.server_port, timeout=5)
                    try:
                        connection.putrequest('GET', path, skip_host=True)
                        connection.putheader('Host', request_host)
                        connection.endheaders()
                        response = connection.getresponse()
                        return response.status, json.loads(response.read())
                    finally:
                        connection.close()

                status, payload = request(check['path'], check['headers']['Host'])
                self.assertEqual(status, 200)
                self.assertEqual(payload, {'service': 'AtlasIQ mining demo', 'status': 'ok', 'mode': 'synthetic'})
                self.assertEqual(host, check['headers']['Host'])

                # The exact Host rule is real: a provider/internal hostname fails.
                status, payload = request('/api/health', 'atlasiq-pilot.fly.dev')
                self.assertEqual(status, 403)
                self.assertEqual(payload['error'], 'Host not allowed')

                status, payload = request('/api/ready', host)
                self.assertEqual(status, 200)
                self.assertEqual(payload['service'], 'AtlasIQ')
                self.assertEqual(payload['status'], 'ready')
                self.assertEqual(payload['mode'], 'pilot')
                self.assertEqual(payload['checks'], {'auth_store': 'ok', 'pilot_store': 'ok', 'ledger': 'not_checked'})
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)
                service.close()

    def test_runbook_required_founder_steps_links_and_limits(self):
        text = self.runbook
        for marker in (
            'PREP ONLY', 'NOT YET READY FOR PILOTS', '~A$10/month', 'A$10/month',
            'fly apps create', 'fly volumes create atlasiq_data --region syd --size 1',
            'app.atlasiqco.com', 'fly certs add app.atlasiqco.com',
            'fly secrets set', 'ATLASIQ_ACCESS_TOKEN', 'ATLASIQ_PILOT_ONLY',
            'SMTP_HOST', 'SMTP_PORT', 'SMTP_USERNAME', 'SMTP_PASSWORD', 'SMTP_FROM',
            'no SMTP client or outbound email sender', 'buyer outreach',
            'fly deploy --config deploy/fly/fly.toml --dockerfile deploy/fly/Dockerfile',
            'rollback', 'pilot_backup', 'ops_check.py', 'encrypted: false',
            'fly releases', 'https://app.atlasiqco.com',
            'Nothing in this pack has been deployed', 'not run by agents',
        ):
            with self.subTest(marker=marker):
                if marker in ('rollback', 'buyer outreach'):
                    self.assertIn(marker, text.lower())
                else:
                    self.assertIn(marker, text)
        # Every relative markdown link in the runbook must resolve on disk.
        for target in re.findall(r'\[[^\]]+\]\(([^)]+)\)', text):
            if target.startswith(('http://', 'https://', '#')):
                continue
            with self.subTest(link=target):
                self.assertTrue((RUNBOOK.parent / target).resolve().exists(), target)


if __name__ == '__main__':
    unittest.main()
