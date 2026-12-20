"""A131 focused proof: pilot CLI configuration and invalid-input error contract.

Audit first: existing tests partially cover bad usage/errors — bad command,
missing readings action and bad limit JSON (`tests/test_atlasiq_cli.py:550-565`),
session file inside repo JSON refusal (`tests/test_atlasiq_cli.py:567-576`),
missing CSV path exit 2 (`tests/test_atlasiq_cli.py:578-581`), invalid CLI
limit/offset flags (`tests/test_pilot_cli_pagination_flags.py:166-208`,
`tests/test_pilot_cli_pagination_integration.py:277-328`) and invalid runway
flags (`tests/test_pilot_cli_runway_options.py:176-214`). Uncovered gap: no
focused contract proof for invalid `ATLASIQ_URL` values (including embedded
credentials/path/query/fragment secrets), inside-repo `ATLASIQ_SESSION_FILE`
error in JSON+human with no path/secret echo, and missing/unknown CLI arguments
across commands with stable exit 2 JSON/human shape, no stack trace, and no
secret env/session values echoed.

Synthetic local temp data only; no network calls are made by these local
parser/config failures (default URL points to a closed loopback port). No real
data, deployment, DNS, secrets, provider calls, package installs, buyer contact
or spending.
"""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CLI_SCRIPT = ROOT / 'scripts' / 'atlasiq'
EMAIL = 'a131-synthetic@example.invalid'
SECRET_TOKEN = 'a131-synthetic-session-token'
SECRET_PASSWORD = 'a131-synthetic-password'
SECRET_MARKER = 'a131-SECRET-MARKER'
STACK_MARKERS = ('Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError')


def closed_loopback_url():
    probe = socket.socket()
    probe.bind(('127.0.0.1', 0))
    port = probe.getsockname()[1]
    probe.close()
    return f'http://127.0.0.1:{port}'


class PilotCliConfigErrorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a131-')
        self.root = Path(self.tmp.name)
        self.home = self.root / 'home'
        self.sessions = self.root / 'sessions'
        self.home.mkdir(mode=0o700)
        self.sessions.mkdir(mode=0o700)
        self.session_name = 'a131.json'
        self.session_path = self.sessions / self.session_name
        self.session_path.write_text(json.dumps({
            'base_url': 'http://127.0.0.1:1',
            'cookie_name': 'atlasiq_pilot_session',
            'session_cookie': SECRET_TOKEN,
            'principal': {'tenant_id': 'ten_a131', 'email': EMAIL, 'role': 'admin'},
        }), encoding='utf-8')
        self.session_path.chmod(0o600)
        self.closed_url = closed_loopback_url()
        self.env = {
            'HOME': str(self.home),
            'LANG': 'C.UTF-8',
            'PYTHONDONTWRITEBYTECODE': '1',
            'OPENAI_API_KEY': '', 'OPENAI_MODEL': '',
            'NO_PROXY': '*', 'no_proxy': '*',
            'ATLASIQ_URL': self.closed_url,
            'ATLASIQ_SESSION_FILE': str(self.session_path),
        }

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *args, env_extra=None, input_text=None):
        env = dict(self.env)
        env.update(env_extra or {})
        return subprocess.run(
            [sys.executable, str(CLI_SCRIPT), *args],
            input=input_text, text=True, capture_output=True,
            env=env, cwd=str(ROOT), timeout=45)

    def assert_no_leak(self, text, *extra):
        for secret in (SECRET_TOKEN, SECRET_PASSWORD, SECRET_MARKER,
                       'atlasiq_pilot_session', 'session_cookie', 'csrf', *extra):
            self.assertNotIn(secret, text)
        for marker in STACK_MARKERS:
            self.assertNotIn(marker, text)

    def assert_usage_json(self, result, expected_error=None):
        self.assertEqual(result.returncode, 2,
                         (result.returncode, result.stdout, result.stderr))
        self.assertEqual(result.stdout, '')
        self.assert_no_leak(result.stdout + result.stderr)
        error = json.loads(result.stderr)
        self.assertEqual(set(error), {'error', 'exit_code'})
        self.assertEqual(error['exit_code'], 2)
        self.assertIsInstance(error['error'], str)
        self.assertTrue(error['error'])
        if expected_error is not None:
            self.assertEqual(error['error'], expected_error)
        return error

    def test_invalid_url_config_exits_2_generic_no_secret_echo_json_human(self):
        expected = ('Invalid ATLASIQ_URL value. Expected an origin such as '
                    'http://127.0.0.1:8780.')
        invalid_urls = (
            'ftp://user:' + SECRET_PASSWORD + '@example.invalid:21',
            'http://user:' + SECRET_PASSWORD + '@127.0.0.1:8780',
            'http://127.0.0.1:8780/private?token=' + SECRET_TOKEN,
            'http://127.0.0.1:8780#fragment-' + SECRET_MARKER,
            'not-a-url-' + SECRET_MARKER,
            '   ',
            'https://',
            'http:///missing-host',
        )
        for value in invalid_urls:
            with self.subTest(url=value):
                result = self.run_cli(
                    'health', '--json',
                    env_extra={'ATLASIQ_URL': value})
                self.assert_usage_json(result, expected)
                self.assert_no_leak(result.stdout + result.stderr)

        # Human mode uses the same stable exit code and one-line error, no secrets.
        human = self.run_cli(
            'health', env_extra={'ATLASIQ_URL': invalid_urls[0]})
        self.assertEqual(human.returncode, 2)
        self.assertEqual(human.stdout, '')
        self.assertEqual(human.stderr, f'error: {expected}\n')
        self.assert_no_leak(human.stdout + human.stderr)
        # Other commands share base_url_from_env validation before any request.
        sites = self.run_cli(
            'sites', '--json', env_extra={'ATLASIQ_URL': invalid_urls[2]})
        self.assert_usage_json(sites, expected)

    def test_invalid_session_file_config_exits_2_generic_no_path_or_secret_echo(self):
        inside_repo = ROOT / 'tests' / f'.{SECRET_MARKER}-session.json'
        self.assertFalse(inside_repo.exists())
        expected = ('The session file must be outside the repository. '
                    'Set ATLASIQ_SESSION_FILE to a private path outside this repo.')
        result = self.run_cli(
            'health', '--json',
            env_extra={'ATLASIQ_SESSION_FILE': str(inside_repo)})
        self.assert_usage_json(result, expected)
        self.assert_no_leak(result.stdout + result.stderr, str(inside_repo))
        self.assertFalse(inside_repo.exists())

        human = self.run_cli(
            'doctor', env_extra={'ATLASIQ_SESSION_FILE': str(inside_repo)})
        self.assertEqual(human.returncode, 2)
        self.assertEqual(human.stdout, '')
        self.assertEqual(human.stderr, f'error: {expected}\n')
        self.assert_no_leak(human.stdout + human.stderr, str(inside_repo))
        self.assertFalse(inside_repo.exists())
        # Valid outside-repo session file still exists unchanged (config error
        # never deletes or rewrites the operator's session file).
        self.assertTrue(self.session_path.is_file())
        self.assertIn(SECRET_TOKEN, self.session_path.read_text(encoding='utf-8'))

    def test_bad_arguments_stable_exit_2_json_human_no_stack_or_secret_echo(self):
        json_cases = (
            ('no command', ()),
            ('unknown command', ('not-a-command-a131',)),
            ('login missing --email', ('login',)),
            ('login option missing value', ('login', '--email')),
            ('runway missing site', ('runway',)),
            ('readings add missing required fields', ('readings', 'add')),
            ('import missing CSV path', ('import',)),
            ('unknown option', ('health', '--bogus-option')),
        )
        for label, args in json_cases:
            with self.subTest(case=label):
                result = self.run_cli(*args, '--json')
                self.assert_usage_json(result)
                # Parser failures never initialize a Client or echo env secrets.
                self.assertNotIn(SECRET_PASSWORD, result.stdout + result.stderr)
                self.assertNotIn(SECRET_TOKEN, result.stdout + result.stderr)
        # Stable error envelope has no stack/secret echo even with env secrets set.
        no_command = self.run_cli('--json', env_extra={
            'OPENAI_API_KEY': SECRET_PASSWORD,
            'ATLASIQ_TOKEN': SECRET_TOKEN,
        })
        self.assert_usage_json(no_command)

        human_cases = (
            ('no command', ()),
            ('login missing --email', ('login',)),
            ('runway missing site', ('runway',)),
            ('readings add missing required fields', ('readings', 'add')),
            ('import missing CSV path', ('import',)),
            ('unknown option', ('health', '--bogus-option')),
        )
        for label, args in human_cases:
            with self.subTest(human_case=label):
                result = self.run_cli(*args)
                self.assertEqual(result.returncode, 2,
                                 (result.returncode, result.stdout, result.stderr))
                self.assertEqual(result.stdout, '')
                self.assert_no_leak(result.stdout + result.stderr)
                self.assertIn('usage:', result.stderr)
                self.assertIn('error:', result.stderr)
                self.assertEqual(len(result.stderr.splitlines()) >= 2, True)


if __name__ == '__main__':
    unittest.main()
