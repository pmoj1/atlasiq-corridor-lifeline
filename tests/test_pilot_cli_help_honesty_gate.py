"""A545 pilot CLI help honesty and determinism gate.

Subprocess-only synthetic gate against a closed loopback URL and disposable
temp HOME/session paths: every pilot subcommand `--help` exits 0, is
byte-stable across two runs, states its honest synthetic/read-only (or
write/auth) scope label, leaks no filesystem paths or secrets, and creates no
session/local files or network requests. Top-level help and unknown-command
help diagnostics remain deterministic and honest. No live backend, network,
frontend, real accounts, secrets or production edits.
"""
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[1]
CLI_SCRIPT = REPO / 'scripts' / 'atlasiq'
ENV_SECRET_MARKER = 'A545-SYNTHETIC-ENV-SECRET-MARKER'
ALLOWED_SECRET_ENV_MARKER = 'A545-SYNTHETIC-TOKEN-MARKER'
STACK_MARKERS = ('Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError')
INVENTED_CLAIM_WORDS = (
    'customer', 'licence', 'license', 'pricing', 'price', 'accuracy',
    'guaranteed', 'production ready', 'pilot ready', 'certified', 'verified',
)
SCOPE_PREFIX = 'Scope: synthetic pilot demo data only;'
NOT_READY = 'NOT YET READY FOR PILOTS'
DESCRIPTIONS = {
    ('doctor',): 'Check server reachability and local auth state',
    ('health',): 'Read /api/health (no login required)',
    ('login',): 'Sign in and store the session cookie in a 0600 file',
    ('logout',): 'Revoke the server session and remove the local session file',
    ('sites',): 'List own-tenant sites with ingested readings',
    ('runway',): 'Show the runway-first headline and options for one site',
    ('readings',): 'List or add pilot readings',
    ('readings', 'list'): 'List own-tenant readings',
    ('readings', 'add'): 'Add one manual reading',
    ('import',): 'Import a template CSV of readings',
    ('export',): 'Export own-tenant readings as CSV',
    ('audit',): 'Show own-tenant pilot and account audit events',
    ('agent-summary',): 'Read own-tenant synthetic agent summary (read-only)',
    ('operator-summary',): 'Read own-tenant synthetic operator summary (read-only)',
}
READ_ONLY_SUBCOMMANDS = (
    ('doctor',), ('health',), ('sites',), ('runway',),
    ('readings', 'list'), ('export',), ('audit',),
    ('agent-summary',), ('operator-summary',),
)
WRITE_SUBCOMMANDS = (
    ('login',), ('logout',), ('readings', 'add'), ('import',),
)
MIXED_SUBCOMMANDS = (('readings',),)


def closed_loopback_url():
    probe = socket.socket()
    probe.bind(('127.0.0.1', 0))
    port = probe.getsockname()[1]
    probe.close()
    return f'http://127.0.0.1:{port}'


class PilotCliHelpHonestyGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a545-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.home = self.root / 'home'
        self.sessions = self.root / 'sessions'
        self.home.mkdir(mode=0o700)
        self.sessions.mkdir(mode=0o700)
        self.session_path = self.sessions / 'session.json'
        self.url = closed_loopback_url()
        self.env = {
            'HOME': str(self.home),
            'LANG': 'C.UTF-8',
            'PYTHONDONTWRITEBYTECODE': '1',
            'PYTHONPATH': str(REPO),
            'OPENAI_API_KEY': ENV_SECRET_MARKER,
            'OPENAI_MODEL': '',
            'ATLASIQ_TOKEN': ALLOWED_SECRET_ENV_MARKER,
            'ATLASIQ_PASSWORD': 'A545-SYNTHETIC-PASSWORD-MARKER',
            'NO_PROXY': '*',
            'no_proxy': '*',
            'HTTP_PROXY': '',
            'HTTPS_PROXY': '',
            'ALL_PROXY': '',
            'ATLASIQ_URL': self.url,
            'ATLASIQ_SESSION_FILE': str(self.session_path),
        }

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, str(CLI_SCRIPT), *args],
            text=True, capture_output=True, env=self.env,
            cwd=str(REPO), timeout=20)

    @staticmethod
    def normalise(text):
        return re.sub(r'\s+', ' ', text).strip()

    def assert_no_leaks(self, text):
        for marker in (
                ENV_SECRET_MARKER, ALLOWED_SECRET_ENV_MARKER,
                str(self.home), str(self.sessions), str(self.session_path),
                str(REPO), '/Volumes/', *STACK_MARKERS,
                'password=', 'passwd=', 'secret=', 'token=', 'api_key=',
                'session_cookie', 'csrf=', 'pbkdf2', 'BEGIN PRIVATE KEY'):
            self.assertNotIn(marker, text)
        self.assertIsNone(
            re.search(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}', text))
        for word in INVENTED_CLAIM_WORDS:
            self.assertNotIn(word, text.lower())

    def assert_no_files_written(self):
        self.assertFalse(self.session_path.exists())
        self.assertEqual(list(self.home.iterdir()), [])
        self.assertEqual(list(self.sessions.iterdir()), [])

    def test_every_pilot_subcommand_help_has_honest_scope_label_and_is_stable(self):
        self.assertEqual(set(DESCRIPTIONS),
                         set(READ_ONLY_SUBCOMMANDS) | set(WRITE_SUBCOMMANDS)
                         | set(MIXED_SUBCOMMANDS))
        for args in DESCRIPTIONS:
            with self.subTest(subcommand=args):
                first = self.run_cli(*args, '--help')
                second = self.run_cli(*args, '--help')
                self.assertEqual(first.returncode, 0, first.stderr)
                self.assertEqual(second.returncode, 0, second.stderr)
                self.assertEqual(first.stderr, '')
                self.assertEqual(second.stderr, '')
                self.assertEqual(first.stdout, second.stdout)
                self.assert_no_leaks(first.stdout + first.stderr)
                text = self.normalise(first.stdout)
                self.assertIn(f'usage: atlasiq {" ".join(args)}', text)
                self.assertIn(DESCRIPTIONS[args], text)
                self.assertIn(SCOPE_PREFIX, text)
                self.assertIn(NOT_READY, text)
                if args in READ_ONLY_SUBCOMMANDS:
                    self.assertIn('read-only server access', text)
                    self.assertIn('no server mutation', text)
                    self.assertNotIn('not read-only', text)
                elif args in WRITE_SUBCOMMANDS:
                    self.assertIn('write/auth command', text)
                    self.assertIn('not read-only', text)
                    self.assertIn(
                        'changes server or local session data as described',
                        text)
                    self.assertNotIn('no server mutation', text)
                else:
                    self.assertIn('list is read-only', text)
                    self.assertIn('add writes data', text)
                self.assert_no_leaks(text)
                self.assert_no_files_written()

    def test_top_level_help_is_honest_deterministic_and_leak_free(self):
        first = self.run_cli('--help')
        second = self.run_cli('--help')
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(first.stderr, '')
        self.assertEqual(second.stderr, '')
        self.assertEqual(first.stdout, second.stdout)
        self.assert_no_leaks(first.stdout + first.stderr)
        text = self.normalise(first.stdout)
        for command in (
                'doctor', 'health', 'login', 'logout', 'sites', 'runway',
                'readings', 'import', 'export', 'audit', 'agent-summary',
                'operator-summary'):
            self.assertIn(command, text)
        self.assertIn('agent-summary Read own-tenant synthetic agent summary '
                      '(read-only)', text)
        self.assertIn('operator-summary Read own-tenant synthetic operator '
                      'summary (read-only)', text)
        self.assertIn('Exit codes: 0 ok, 1 error, 2 usage, 3 unreachable, '
                      '4 auth, 5 rejected/not found, 6 server/invalid response.',
                      text)
        self.assertNotIn('Scope: synthetic pilot demo data only;', text)
        self.assert_no_files_written()

    def test_unknown_command_help_and_diagnostics_stay_honest(self):
        first = self.run_cli('not-a-command', '--help')
        second = self.run_cli('not-a-command', '--help')
        self.assertEqual(first.returncode, 2, first.stderr)
        self.assertEqual(second.returncode, 2, second.stderr)
        self.assertEqual(first.stdout, '')
        self.assertEqual(second.stdout, '')
        self.assertEqual(first.stderr, second.stderr)
        self.assert_no_leaks(first.stdout + first.stderr)
        self.assertIn('usage: atlasiq', first.stderr)
        self.assertIn('invalid choice', first.stderr)
        self.assertNotIn('Scope:', first.stderr)
        self.assertNotIn('synthetic operator summary', first.stderr)
        self.assert_no_files_written()

        top_first = self.run_cli('--help', 'not-a-command')
        top_second = self.run_cli('--help', 'not-a-command')
        self.assertEqual(top_first.returncode, 0, top_first.stderr)
        self.assertEqual(top_second.returncode, 0, top_second.stderr)
        self.assertEqual(top_first.stderr, '')
        self.assertEqual(top_first.stdout, top_second.stdout)
        self.assert_no_leaks(top_first.stdout)
        self.assertNotIn('not-a-command', top_first.stdout)
        self.assertIn('agent-summary', top_first.stdout)
        self.assert_no_files_written()

        json_error = self.run_cli('not-a-command', '--json')
        self.assertEqual(json_error.returncode, 2, json_error.stderr)
        self.assertEqual(json_error.stdout, '')
        self.assert_no_leaks(json_error.stderr)
        self.assertEqual(
            json_error.stderr.strip(),
            '{"error": "argument COMMAND: invalid choice", "exit_code": 2}')
        self.assert_no_files_written()

        secret_unknown = self.run_cli(
            '--json', 'token=' + ENV_SECRET_MARKER)
        self.assertEqual(secret_unknown.returncode, 2, secret_unknown.stderr)
        self.assertEqual(secret_unknown.stdout, '')
        self.assert_no_leaks(secret_unknown.stderr)
        self.assertIn('invalid choice', secret_unknown.stderr)
        self.assert_no_files_written()


if __name__ == '__main__':
    unittest.main()
