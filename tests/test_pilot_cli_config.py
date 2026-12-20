"""A160 focused proof: pilot CLI config/environment precedence and unsafe-config rejection.

Audit first — existing coverage cited: A131
`tests/test_pilot_cli_config_errors.py:107-139` validates malformed `ATLASIQ_URL`
shapes (scheme, embedded credentials, path/query/fragment, missing host) with
exact generic exit-2 JSON/human errors and no secret/stack echo; `:140-163`
covers inside-repo `ATLASIQ_SESSION_FILE` refusal; `:164-210` covers missing or
unknown arguments. A84 `tests/test_pilot_cli_auth_errors.py:160-214` covers
corrupt/array/wrong-cookie/blank-token/different-server local session files;
A140 `tests/test_pilot_cli_session_file_safety.py:196-261` covers truncated,
empty and non-string-token session files; A136
`tests/test_pilot_cli_output_contract.py:142-313` covers JSON/human output
channels and exit codes; A125 `tests/test_pilot_cli_health_doctor.py:122-273`
covers health/doctor shapes; A62/A84/A148/A153/A154 cover operator, auth,
export, rate-limit and audit CLI errors. Code truth `scripts/atlasiq:8-9,30-32`
documents only `ATLASIQ_URL`/`ATLASIQ_SESSION_FILE` plus defaults (`:91-141`
`base_url_from_env`/`session_file_path`), `:186-199` `read_session` requires
the cached base URL and cookie name match; there is **no CLI config-file
loader and no URL/session override flag** (only `--json` global flag and
command flags), so actual precedence is env var > built-in default. Session
JSON is the only on-disk data file; unknown extra keys are ignored by
`read_session`, while corrupt session files already produce exit-4 generic
errors in A84/A140.

Uncovered gaps proven here: (1) malformed URL authority values such as an
invalid/non-numeric port, unclosed IPv6 host, missing host, empty port or
embedded whitespace/percent encoding crash with raw Python traceback exit 1
instead of clean generic usage exit 2 — real defect, fixed minimally in
`base_url_from_env`; (2) non-HTTPS remote/wildcard `http://` origins were
accepted syntactically while only loopback HTTP is appropriate for the local
default, so non-loopback origins are now rejected with a clean generic usage
error (https or loopback-only http); (3) no proof of actual default/env
precedence, absence of config-file/flags layer (malformed/unknown files in
`~/.config/atlasiq/` and unknown env vars ignored), unknown session-file keys
handled without echo, or credentials never echoed across these config paths.

Synthetic local temp SQLite/loopback server + real CLI subprocesses only; no
real data, deployment, DNS, secrets, provider calls, package installs, buyer
contact or spending.
"""
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest.mock import patch

from corridor_lifeline.mining_server import MiningService

ROOT = Path(__file__).resolve().parents[1]
CLI_SCRIPT = ROOT / 'scripts' / 'atlasiq'
TOKEN = 'k' * 32
EMAIL = 'a160-synthetic@example.invalid'
PASSWORD = 'correct-horse-A160-synthetic'
SECRET_TOKEN = 'a160-synthetic-unknown-session-token'
SECRET_MARKER = 'a160-SECRET-CONFIG-MARKER'
INVALID_URL = ('Invalid ATLASIQ_URL value. Expected an origin such as '
               'http://127.0.0.1:8780.')
REMOTE_HTTP = 'Invalid ATLASIQ_URL value. Use https:// for non-loopback hosts.'
STACK_MARKERS = ('Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError')


def load_cli():
    loader = importlib.machinery.SourceFileLoader(
        'atlasiq_cli_a160', str(CLI_SCRIPT))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


class PilotCliConfigTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server_tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a160-srv-')
        cls.service = MiningService(
            str(Path(cls.server_tmp.name) / 'data'), TOKEN,
            pilot_only=True, auth_iterations=1000)
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), cls.service.handler())
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f'http://127.0.0.1:{cls.server.server_port}'
        cls.tenant = cls.service.auth.create_tenant('A160 Synthetic Operator')
        cls.service.auth.create_user(cls.tenant, EMAIL, PASSWORD, 'admin')

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)
        cls.service.close()
        cls.server_tmp.cleanup()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a160-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.home = self.root / 'home'
        self.sessions = self.root / 'sessions'
        self.home.mkdir(mode=0o700)
        self.sessions.mkdir(mode=0o700)

    def run_cli(self, *args, env_extra=None, input_text=None):
        env = {
            'HOME': str(self.home),
            'LANG': 'C.UTF-8',
            'PYTHONDONTWRITEBYTECODE': '1',
            'OPENAI_API_KEY': '', 'OPENAI_MODEL': '',
            'NO_PROXY': '*', 'no_proxy': '*',
        }
        for key, value in (env_extra or {}).items():
            if value is None:
                env.pop(key, None)
            else:
                env[key] = value
        return subprocess.run(
            [sys.executable, str(CLI_SCRIPT), *args],
            input=input_text, text=True, capture_output=True,
            env=env, cwd=str(self.root), timeout=45)

    def assert_clean(self, text, *extra):
        for secret in (PASSWORD, TOKEN, self.service.csrf, SECRET_TOKEN,
                       SECRET_MARKER, 'atlasiq_pilot_session',
                       'session_cookie', 'csrf', *extra):
            self.assertNotIn(secret, text)
        for marker in STACK_MARKERS:
            self.assertNotIn(marker, text)

    def assert_usage_error(self, result, expected):
        self.assertEqual(result.returncode, 2,
                         (result.returncode, result.stdout, result.stderr))
        self.assertEqual(result.stdout, '')
        self.assert_clean(result.stdout + result.stderr)
        error = json.loads(result.stderr)
        self.assertEqual(set(error), {'error', 'exit_code'})
        self.assertEqual(error['exit_code'], 2)
        self.assertEqual(error['error'], expected)

    def test_actual_precedence_env_overrides_defaults_no_config_file_or_flags(self):
        cli = load_cli()
        default_session = (self.home / '.config' / 'atlasiq' / 'session.json').resolve()
        custom_session = (self.sessions / 'custom.json').resolve()

        # Actual implemented precedence is env > built-in default: no CLI URL
        # or session flag and no config-file layer exists.
        with patch.dict(os.environ, {'HOME': str(self.home)}, clear=True):
            self.assertEqual(cli.base_url_from_env(), cli.DEFAULT_URL)
            self.assertEqual(cli.session_file_path(), default_session)
        with patch.dict(os.environ, {
                'HOME': str(self.home), 'ATLASIQ_URL': '',
                'ATLASIQ_SESSION_FILE': ''}, clear=True):
            self.assertEqual(cli.base_url_from_env(), cli.DEFAULT_URL)
            self.assertEqual(cli.session_file_path(), default_session)
        with patch.dict(os.environ, {
                'HOME': str(self.home),
                'ATLASIQ_URL': 'http://127.0.0.1:8780/',
                'ATLASIQ_SESSION_FILE': str(custom_session)}, clear=True):
            self.assertEqual(cli.base_url_from_env(), 'http://127.0.0.1:8780')
            self.assertEqual(cli.session_file_path(), custom_session)

        # There is no --url/--session-file flag; parser rejects them before I/O.
        for args in (
                ('health', '--url', self.base, '--json'),
                ('sites', '--session-file', str(custom_session), '--json')):
            result = self.run_cli(
                *args, env_extra={'ATLASIQ_URL': self.base,
                                  'ATLASIQ_SESSION_FILE': str(custom_session)})
            self.assertEqual(result.returncode, 2,
                             (result.returncode, result.stdout, result.stderr))
            self.assertEqual(result.stdout, '')
            self.assert_clean(result.stdout + result.stderr)
            error = json.loads(result.stderr)
            self.assertEqual(set(error), {'error', 'exit_code'})
            self.assertEqual(error['exit_code'], 2)

        # Malformed/unknown files in the conventional config dir and unknown
        # config env vars are ignored: no config-file loader reads them.
        config_dir = self.home / '.config' / 'atlasiq'
        config_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        bad_json = config_dir / 'config.json'
        bad_json.write_text(
            '{not-json ' + SECRET_MARKER + ' ' + PASSWORD, encoding='utf-8')
        bad_json.chmod(0o600)
        unknown_json = config_dir / 'config.toml'
        unknown_json.write_text(
            'unknown_key = "' + SECRET_MARKER + '"\n', encoding='utf-8')
        unknown_json.chmod(0o600)
        bad_json_before = bad_json.read_bytes()
        unknown_json_before = unknown_json.read_bytes()
        common_env = {
            'ATLASIQ_URL': self.base,
            'ATLASIQ_CONFIG': str(bad_json),
            'ATLASIQ_UNKNOWN_OPTION': SECRET_MARKER,
        }

        health = self.run_cli('health', '--json', env_extra=common_env)
        self.assertEqual(health.returncode, 0, health.stderr)
        self.assertEqual(health.stderr, '')
        self.assert_clean(health.stdout + health.stderr)
        self.assertEqual(json.loads(health.stdout.strip()), {
            'service': 'AtlasIQ mining demo', 'status': 'ok', 'mode': 'synthetic'})

        # Default session path applies when env override is absent; malformed
        # config files stay untouched and are never echoed.
        login = self.run_cli(
            'login', '--email', EMAIL, '--password-stdin', '--json',
            env_extra=common_env, input_text=PASSWORD + '\n')
        self.assertEqual(login.returncode, 0, login.stderr)
        self.assertEqual(login.stderr, '')
        self.assert_clean(login.stdout + login.stderr)
        payload = json.loads(login.stdout.strip())
        self.assertEqual(payload['status'], 'authenticated')
        self.assertEqual(payload['base_url'], self.base)
        self.assertEqual(payload['session_file'], str(default_session))
        self.assertTrue(default_session.is_file())
        self.assertEqual(default_session.stat().st_mode & 0o777, 0o600)
        self.assertEqual(bad_json.read_bytes(), bad_json_before)
        self.assertEqual(unknown_json.read_bytes(), unknown_json_before)
        logout = self.run_cli('logout', '--json', env_extra=common_env)
        self.assertEqual(logout.returncode, 0, logout.stderr)
        self.assertEqual(logout.stderr, '')
        self.assertFalse(default_session.exists())

        # Explicit ATLASIQ_SESSION_FILE overrides the default path.
        override_env = dict(common_env)
        override_env['ATLASIQ_SESSION_FILE'] = str(custom_session)
        override_login = self.run_cli(
            'login', '--email', EMAIL, '--password-stdin', '--json',
            env_extra=override_env, input_text=PASSWORD + '\n')
        self.assertEqual(override_login.returncode, 0, override_login.stderr)
        self.assertEqual(override_login.stderr, '')
        self.assert_clean(override_login.stdout + override_login.stderr)
        override_payload = json.loads(override_login.stdout.strip())
        self.assertEqual(override_payload['session_file'], str(custom_session))
        self.assertTrue(custom_session.is_file())
        self.assertEqual(custom_session.stat().st_mode & 0o777, 0o600)
        self.assertFalse(default_session.exists())
        self.assertEqual(bad_json.read_bytes(), bad_json_before)
        self.assertEqual(unknown_json.read_bytes(), unknown_json_before)

    def test_unsafe_urls_rejected_generic_no_stack_secret_echo_json_human(self):
        malformed_urls = (
            'http://127.0.0.1:notaport-' + SECRET_MARKER,
            'http://127.0.0.1:8780:90',
            'http://127.0.0.1:65536',
            'http://[::1',
            'http://exa mple.invalid',
            'http://exa%20mple.invalid',
            'http://:8780',
            'http://127.0.0.1:',
            'http://127.0.0.1:87\t80',
            'https://user:' + PASSWORD + '@example.invalid',
        )
        for value in malformed_urls:
            with self.subTest(url=value):
                result = self.run_cli(
                    'health', '--json', env_extra={'ATLASIQ_URL': value})
                self.assert_usage_error(result, INVALID_URL)

        malformed_human = self.run_cli(
            'health', env_extra={'ATLASIQ_URL': malformed_urls[0]})
        self.assertEqual(malformed_human.returncode, 2)
        self.assertEqual(malformed_human.stdout, '')
        self.assertEqual(malformed_human.stderr, f'error: {INVALID_URL}\n')
        self.assert_clean(malformed_human.stdout + malformed_human.stderr)

        # Non-HTTPS remote/wildcard origins are rejected before any request.
        cli = load_cli()
        for remote in ('http://example.invalid', 'http://192.0.2.10:8780',
                       'http://[2001:db8::1]:8780', 'http://0.0.0.0:8780'):
            with patch.dict(os.environ, {'ATLASIQ_URL': remote}, clear=True):
                with self.assertRaises(cli.CliError) as caught:
                    cli.base_url_from_env()
                self.assertEqual(caught.exception.exit_code, cli.EXIT_USAGE)
                self.assertEqual(str(caught.exception), REMOTE_HTTP)
        with patch.dict(os.environ, {
                'ATLASIQ_URL': 'https://pilot.example.invalid/'}, clear=True):
            self.assertEqual(cli.base_url_from_env(),
                             'https://pilot.example.invalid')
        with patch.dict(os.environ, {
                'ATLASIQ_URL': 'http://[::1]:8780/'}, clear=True):
            self.assertEqual(cli.base_url_from_env(), 'http://[::1]:8780')
        with patch.dict(os.environ, {
                'ATLASIQ_URL': 'http://localhost:8780'}, clear=True):
            self.assertEqual(cli.base_url_from_env(), 'http://localhost:8780')

        # Subprocess proof uses the local wildcard address/closed port so the
        # rejection happens before any remote network contact.
        wildcard = f'http://0.0.0.0:{self.server.server_port}'
        remote_json = self.run_cli(
            'health', '--json', env_extra={'ATLASIQ_URL': wildcard})
        self.assert_usage_error(remote_json, REMOTE_HTTP)
        remote_human = self.run_cli(
            'health', env_extra={'ATLASIQ_URL': wildcard})
        self.assertEqual(remote_human.returncode, 2)
        self.assertEqual(remote_human.stdout, '')
        self.assertEqual(remote_human.stderr, f'error: {REMOTE_HTTP}\n')
        self.assert_clean(remote_human.stdout + remote_human.stderr)

    def test_credentials_and_unknown_session_keys_not_echoed(self):
        session_path = self.sessions / 'unknown-keys.json'
        env = {'ATLASIQ_URL': self.base,
               'ATLASIQ_SESSION_FILE': str(session_path)}
        login = self.run_cli(
            'login', '--email', EMAIL, '--password-stdin', '--json',
            env_extra=env, input_text=PASSWORD + '\n')
        self.assertEqual(login.returncode, 0, login.stderr)
        self.assertEqual(login.stderr, '')
        self.assert_clean(login.stdout + login.stderr)
        session = json.loads(session_path.read_text(encoding='utf-8'))
        real_token = session['session_cookie']
        self.assertTrue(real_token)

        # Unknown extra session-file keys are tolerated/ignored, never echoed
        # or rewritten by a read-only command.
        session['unknown_future_option'] = SECRET_MARKER
        session['unknown_nested'] = {'token': SECRET_TOKEN, 'mode': 'future'}
        session_path.write_text(
            json.dumps(session, indent=2) + '\n', encoding='utf-8')
        session_path.chmod(0o600)
        before = session_path.read_bytes()

        doctor = self.run_cli('doctor', '--json', env_extra=env)
        self.assertEqual(doctor.returncode, 0, doctor.stderr)
        self.assertEqual(doctor.stderr, '')
        self.assert_clean(doctor.stdout + doctor.stderr, real_token)
        report = json.loads(doctor.stdout.strip())
        self.assertEqual(set(report), {'base_url', 'server', 'auth'})
        self.assertEqual(report['base_url'], self.base)
        self.assertTrue(report['server']['reachable'])
        self.assertTrue(report['server']['ok'])
        self.assertTrue(report['auth']['authenticated'])
        self.assertEqual(report['auth']['principal']['email'], EMAIL)

        sites = self.run_cli('sites', '--json', env_extra=env)
        self.assertEqual(sites.returncode, 0, sites.stderr)
        self.assertEqual(sites.stderr, '')
        self.assert_clean(sites.stdout + sites.stderr, real_token)
        self.assertEqual(json.loads(sites.stdout.strip()),
                         {'items': [], 'count': 0})
        human = self.run_cli('sites', env_extra=env)
        self.assertEqual(human.returncode, 0, human.stderr)
        self.assertEqual(human.stderr, '')
        self.assert_clean(human.stdout + human.stderr, real_token)
        self.assertEqual(human.stdout, 'No sites with ingested readings.\n')
        self.assertEqual(session_path.read_bytes(), before)
        self.assertEqual(session_path.stat().st_mode & 0o777, 0o600)


if __name__ == '__main__':
    unittest.main()
