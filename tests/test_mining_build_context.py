"""Offline checks for the current Docker COPY inputs and ignore rules.

The matcher covers this repository's literal, *, ** and last-match ! patterns.
It is a deliberately bounded Docker-context approximation, not a Docker build
or a complete implementation of moby/patternmatcher. A real container smoke
check remains required on a host with Docker.
"""
import ast
import importlib.util
import fnmatch
import json
import os
from pathlib import Path
import shlex
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from urllib.request import ProxyHandler, build_opener

ROOT = Path(__file__).resolve().parents[1]
DOCKERFILE = ROOT / 'deploy/mining-demo/Dockerfile'
IGNORE = ROOT / 'deploy/mining-demo/Dockerfile.dockerignore'
# Generous bounded waits so parallel-lane Mac load cannot cause false startup
# failures; a real startup hang still fails once the bound expires.
STARTUP_TIMEOUT_SECONDS = 120
SHUTDOWN_TIMEOUT_SECONDS = 30
HEALTH_REQUEST_TIMEOUT_SECONDS = 10
POLL_INTERVAL_SECONDS = 0.05


def ignored(relative):
    """Match only the bounded pattern forms actually used by this package."""
    relative = Path(relative).as_posix().strip('/')
    parts = relative.split('/')
    prefixes = ['/'.join(parts[:end]) for end in range(1, len(parts) + 1)]
    excluded = False
    for raw in IGNORE.read_text().splitlines():
        pattern = raw.strip()
        if not pattern or pattern.startswith('#'):
            continue
        include = pattern.startswith('!')
        pattern = pattern.removeprefix('!').strip('/')
        variants = [pattern]
        if pattern.startswith('**/'):
            variants.append(pattern[3:])  # ** also matches zero directories.
        if any(fnmatch.fnmatchcase(candidate, variant)
               for candidate in prefixes for variant in variants):
            excluded = not include
    return excluded


def copied_paths(context):
    """Resolve current shell-form COPY sources, failing on unsupported syntax."""
    selected = set()
    for raw in DOCKERFILE.read_text().splitlines():
        if not raw.startswith('COPY '):
            continue
        tokens = shlex.split(raw)[1:]
        tokens = [token for token in tokens if not token.startswith('--')]
        if len(tokens) < 2 or tokens[0].startswith('['):
            raise AssertionError('Extend the context check for the new COPY syntax')
        for source in tokens[:-1]:
            matches = list(context.glob(source.rstrip('/')))
            if not matches:
                raise AssertionError('COPY source missing: ' + source)
            for match in matches:
                files = match.rglob('*') if match.is_dir() else [match]
                selected.update(path.relative_to(context).as_posix() for path in files
                                if path.is_file() and not ignored(path.relative_to(context)))
    return selected


def materialize(destination):
    for relative in copied_paths(ROOT):
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((ROOT / relative).read_bytes())


def entrypoint_modules(context):
    """Include every static relative import reachable from the deployed entrypoint.

    Function-local imports are included. Original Australia-only modules are
    shipped as source but are not an enabled service in this mining image.
    """
    modules = {p.stem: p for p in (context / 'corridor_lifeline').glob('*.py')}
    pending, seen = ['mining_server'], set()
    while pending:
        name = pending.pop()
        if name in seen:
            continue
        seen.add(name)
        for node in ast.walk(ast.parse(modules[name].read_text())):
            if isinstance(node, ast.ImportFrom) and node.level:
                names = [node.module.split('.')[0]] if node.module else [a.name for a in node.names]
                pending.extend(value for value in names if value in modules and value not in seen)
    return sorted(seen)


class MiningBuildContextTests(unittest.TestCase):
    def test_all_runtime_python_sources_survive_current_copy_and_exclusions(self):
        copied = copied_paths(ROOT)
        required = {p.relative_to(ROOT).as_posix()
                    for p in (ROOT / 'corridor_lifeline').rglob('*.py')}
        self.assertTrue(required)
        self.assertFalse(required - copied, 'Required source excluded: ' + str(required - copied))
        self.assertIn('corridor_lifeline/mining_credentials.py', copied)
        self.assertIn('config/locations.json', copied)
        self.assertIn('requirements-platform.lock', copied)

    def test_saved_credentials_environment_and_generated_data_stay_excluded(self):
        with tempfile.TemporaryDirectory() as tmp:
            context = Path(tmp)
            materialize(context)
            fake_files = ['.env', '.env.production', 'output/mining.sqlite3',
                          'corridor_lifeline/credentials.json',
                          'corridor_lifeline/private-credentials-backup.json',
                          'corridor_lifeline/nested/.env',
                          'corridor_lifeline/nested/runtime-secret.json',
                          'corridor_lifeline/__pycache__/temporary.pyc']
            for relative in fake_files:
                path = context / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text('AUDIT FIXTURE ONLY - NOT A CREDENTIAL')
                self.assertTrue(ignored(relative), relative)
            copied = copied_paths(context)
            self.assertFalse(set(fake_files) & copied)
            self.assertIn('corridor_lifeline/mining_credentials.py', copied)

    # Importing every entrypoint-reachable module includes the typed API
    # (api_v1), which needs FastAPI from the documented project environment
    # installed in the Docker image from requirements-platform.lock.
    @unittest.skipUnless(importlib.util.find_spec('fastapi'), 'Typed API requires the documented project environment')
    def test_filtered_sources_import_and_cli_starts_without_private_keys_or_network(self):
        with tempfile.TemporaryDirectory() as tmp:
            context = Path(tmp) / 'context'
            context.mkdir()
            materialize(context)
            marker = Path(tmp) / 'bound-port.json'
            modules = entrypoint_modules(context)
            script = r'''
import importlib, json, os, socket, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
original_connect = socket.socket.connect

def loopback_only(sock, address):
    if isinstance(address, tuple) and address[0] not in ('127.0.0.1', '::1', 'localhost'):
        raise AssertionError('Unexpected outbound network during startup')
    return original_connect(sock, address)

socket.socket.connect = loopback_only
marker_path = Path(sys.argv[2])
module_names = json.loads(sys.argv[3])
for name in module_names:
    importlib.import_module('corridor_lifeline.' + name)
from corridor_lifeline import mining_server, mining_credentials
assert mining_credentials.public_status()['configured']
def forbidden_private_path(*args, **kwargs):
    raise AssertionError('Private credential path accessed during offline startup')
mining_credentials.credential_path = forbidden_private_path
original_server = mining_server.ThreadingHTTPServer

class RecordingServer(original_server):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        marker_path.write_text(json.dumps({'port': self.server_port, 'imports': len(module_names)}))

mining_server.ThreadingHTTPServer = RecordingServer
sys.argv = ['mining_server', '--host', '127.0.0.1', '--port', '0']
mining_server.main()
'''
            env = os.environ.copy()
            for key in ('OPENAI_API_KEY', 'OPENAI_MODEL', 'ATLASIQ_ACCESS_TOKEN',
                        'ATLASIQ_PUBLIC_ORIGIN', 'WORLD_MONITOR_API_KEY'):
                env.pop(key, None)
            env.update(OPENAI_API_KEY='injected-offline-no-network', OPENAI_MODEL='injected-offline',
                       ATLASIQ_DATA_DIR=str(Path(tmp) / 'data'),
                       PYTHONDONTWRITEBYTECODE='1', PYTHONPATH=str(context))
            command = [sys.executable, '-u', '-c', script, str(context), str(marker), json.dumps(modules)]
            process = subprocess.Popen(command, cwd=context, env=env,
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            try:
                startup_deadline = time.monotonic() + STARTUP_TIMEOUT_SECONDS
                info = None
                while process.poll() is None and time.monotonic() < startup_deadline:
                    try:
                        info = json.loads(marker.read_text())
                        break
                    except (OSError, ValueError):
                        time.sleep(POLL_INTERVAL_SECONDS)
                if info is None:
                    if process.poll() is not None:
                        stdout, stderr = process.communicate(timeout=SHUTDOWN_TIMEOUT_SECONDS)
                        self.fail('Filtered startup failed: ' + stdout + stderr)
                    self.fail('Filtered startup did not bind within deadline')
                self.assertEqual(info['imports'], len(modules))
                opener = build_opener(ProxyHandler({}))
                health = None
                while process.poll() is None and time.monotonic() < startup_deadline:
                    remaining = startup_deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    try:
                        with opener.open(
                                f"http://127.0.0.1:{info['port']}/api/health",
                                timeout=min(HEALTH_REQUEST_TIMEOUT_SECONDS, remaining)) as response:
                            health = (response.status,
                                      json.loads(response.read())['service'])
                            break
                    except (OSError, ValueError):
                        time.sleep(POLL_INTERVAL_SECONDS)
                if health is None:
                    if process.poll() is not None:
                        stdout, stderr = process.communicate(timeout=SHUTDOWN_TIMEOUT_SECONDS)
                        self.fail('Filtered startup exited before serving /api/health: '
                                  + stdout + stderr)
                    self.fail('Filtered startup did not serve /api/health within deadline')
                self.assertEqual(health[0], 200)
                self.assertEqual(health[1], 'AtlasIQ mining demo')
                process.send_signal(signal.SIGINT)
                stdout, stderr = process.communicate(timeout=SHUTDOWN_TIMEOUT_SECONDS)
                self.assertEqual(process.returncode, 0, stdout + stderr)
                self.assertNotIn('ModuleNotFoundError', stderr)
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.communicate(timeout=SHUTDOWN_TIMEOUT_SECONDS)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.communicate()


if __name__ == '__main__':
    unittest.main()
