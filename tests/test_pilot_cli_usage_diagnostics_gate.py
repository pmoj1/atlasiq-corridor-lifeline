"""A541: PILOT-GATE CLI usage-diagnostics regression gate for A524 fix c568fa8.

Synthetic local subprocess/loopback checks only: no real accounts, customers,
secrets, files outside temp SSD dirs, backend DB, provider/LLM calls, deployment,
email, buyer contact or external network. **NOT YET READY FOR PILOTS** retained.

Proves the allowlisted CLI vocabulary repair in ``scripts/atlasiq``:
- rejected known pilot flags are still named in sanitised usage errors across
  several pilot subcommands/flag families;
- caller-supplied values, file paths, secret-like tokens and unknown flag
  values are never echoed in stdout/stderr, human or ``--json`` mode;
- usage failures exit 2 with deterministic fixed stderr shapes and empty
  stdout;
- parser failures create no session file, write no temp files and send zero
  requests to a loopback spy backend.
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import unittest

REPO = Path(__file__).resolve().parents[1]
CLI = REPO / 'scripts' / 'atlasiq'
EXIT_USAGE = 2
SECRET_VALUE = 'SYNTHETIC-A541-VALUE-MARKER-7c2'
SECRET_TOKEN = 'SYNTHETIC-A541-TOKEN-MARKER-9f4'
SECRET_PATH = '/synthetic/a541/private/secret-export.csv'
SECRET_EMAIL = 'a541.synthetic.private@example.invalid'
SITE_MARKER = 'SYNTHETIC-A541-SITE-MARKER'
LEAK_MARKERS = (
    SECRET_VALUE, SECRET_TOKEN, SECRET_PATH, SECRET_EMAIL, SITE_MARKER,
    'token=', 'SYNTHETIC-A541',
)
STACK_MARKERS = (
    'Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError',
)

KNOWN_FLAG_CASES = (
    ('sites-delete',
     ('sites', '--delete', SECRET_PATH), '--delete'),
    ('sites-site-id-equals',
     ('sites', '--site-id=' + SECRET_PATH), '--site-id'),
    ('readings-list-sort',
     ('readings', 'list', '--sort', SECRET_TOKEN), '--sort'),
    ('audit-format',
     ('audit', '--format', SECRET_VALUE), '--format'),
    ('runway-force',
     ('runway', SITE_MARKER, '--force', SECRET_PATH), '--force'),
    ('export-limit',
     ('export', '--limit', SECRET_VALUE), '--limit'),
    ('health-email-equals',
     ('health', '--email=' + SECRET_EMAIL), '--email'),
)

UNKNOWN_CASES = (
    ('unknown-flag-equals',
     ('health', '--totally-unknown-flag=' + SECRET_TOKEN),
     'unrecognized arguments', ('--totally-unknown-flag',)),
    ('unknown-flag-space-path',
     ('health', '--unknown-flag', SECRET_PATH),
     'unrecognized arguments', ('--unknown-flag',)),
    ('unknown-positional-value',
     ('sites', 'unknownword', SECRET_VALUE),
     'unrecognized arguments', ('unknownword',)),
    ('unknown-token-argument',
     ('health', 'token=' + SECRET_TOKEN),
     'unrecognized arguments', ('token=',)),
    ('unknown-action',
     ('readings', 'token=' + SECRET_TOKEN),
     'argument ACTION: invalid choice', ('token=',)),
    ('unknown-command',
     ('not-a-command', SECRET_TOKEN),
     'argument COMMAND: invalid choice', ('not-a-command',)),
    ('allowlisted-safe-word',
     ('deliveries',),
     'argument COMMAND: invalid choice: deliveries', ()),
)


class _SpyHandler(BaseHTTPRequestHandler):
    requests = []

    def _record(self):
        type(self).requests.append(
            (self.command, self.path, dict(self.headers)))
        body = b'{"status":"ok"}'
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = _record
    do_POST = _record
    do_PUT = _record
    do_PATCH = _record
    do_DELETE = _record
    do_HEAD = _record

    def log_message(self, *args):
        pass


class PilotCliUsageDiagnosticsGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spy = ThreadingHTTPServer(('127.0.0.1', 0), _SpyHandler)
        cls.spy_thread = threading.Thread(
            target=cls.spy.serve_forever, daemon=True)
        cls.spy_thread.start()
        cls.base_url = f'http://127.0.0.1:{cls.spy.server_port}'

    @classmethod
    def tearDownClass(cls):
        cls.spy.shutdown()
        cls.spy.server_close()
        cls.spy_thread.join(timeout=5)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a541-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.home = self.root / 'home'
        self.sessions = self.root / 'sessions'
        self.tmpdir = self.root / 'tmp'
        for directory in (self.home, self.sessions, self.tmpdir):
            directory.mkdir(mode=0o700)
        self.session_path = self.sessions / 'session.json'
        self.env = {
            'HOME': str(self.home),
            'TMPDIR': str(self.tmpdir),
            'LANG': 'C.UTF-8',
            'LC_ALL': 'C.UTF-8',
            'PYTHONDONTWRITEBYTECODE': '1',
            'PYTHONPATH': str(REPO),
            'OPENAI_API_KEY': '',
            'OPENAI_MODEL': '',
            'ATLASIQ_URL': self.base_url,
            'ATLASIQ_SESSION_FILE': str(self.session_path),
            'NO_PROXY': '*',
            'no_proxy': '*',
            'HTTP_PROXY': '',
            'HTTPS_PROXY': '',
            'ALL_PROXY': '',
        }
        _SpyHandler.requests.clear()
        self.snapshot_before = self.directory_snapshot()
        self.addCleanup(self.assert_no_side_effects)

    def directory_snapshot(self):
        entries = []
        for path in sorted(self.root.rglob('*')):
            relative = str(path.relative_to(self.root))
            if path.is_dir():
                entries.append((relative, 'dir'))
            elif path.is_symlink():
                entries.append((relative, 'symlink', os.readlink(path)))
            elif path.is_file():
                entries.append((
                    relative,
                    hashlib.sha256(path.read_bytes()).hexdigest(),
                ))
            else:
                entries.append((relative, 'other'))
        return entries

    def assert_no_side_effects(self):
        self.assertFalse(self.session_path.exists(),
                         'usage failure created a session file')
        self.assertEqual(_SpyHandler.requests, [],
                         'usage failure reached a backend HTTP endpoint')
        self.assertEqual(self.directory_snapshot(), self.snapshot_before,
                         'usage failure created or changed local files')

    def run_cli(self, *args):
        result = subprocess.run(
            [sys.executable, str(CLI), *args],
            capture_output=True, text=True, env=self.env,
            cwd=str(REPO), timeout=20)
        self.assertEqual(_SpyHandler.requests, [],
                         (args, _SpyHandler.requests))
        return result

    def assert_no_leak(self, result, forbidden_extra=()):
        blob = result.stdout + result.stderr
        for marker in (*LEAK_MARKERS, *forbidden_extra, *STACK_MARKERS):
            self.assertNotIn(marker, blob, f'{marker!r} leaked in {blob!r}')

    def assert_usage_case(self, args, expected_error, *,
                          forbidden_extra=()):
        # Each mode is run twice to prove deterministic exit code and stderr.
        json_first = self.run_cli('--json', *args)
        json_second = self.run_cli('--json', *args)
        self.assertEqual(
            (json_first.returncode, json_first.stdout, json_first.stderr),
            (json_second.returncode, json_second.stdout, json_second.stderr))
        self.assertEqual(json_first.returncode, EXIT_USAGE)
        self.assertEqual(json_first.stdout, '')
        self.assert_no_leak(json_first, forbidden_extra)
        self.assertEqual(json_first.stderr.count('\n'), 1)
        payload = json.loads(json_first.stderr)
        self.assertEqual(set(payload), {'error', 'exit_code'})
        self.assertEqual(payload, {'error': expected_error,
                                   'exit_code': EXIT_USAGE})
        self.assertEqual(
            json_first.stderr,
            json.dumps({'error': expected_error, 'exit_code': EXIT_USAGE}) + '\n')

        human_first = self.run_cli(*args)
        human_second = self.run_cli(*args)
        self.assertEqual(
            (human_first.returncode, human_first.stdout, human_first.stderr),
            (human_second.returncode, human_second.stdout, human_second.stderr))
        self.assertEqual(human_first.returncode, EXIT_USAGE)
        self.assertEqual(human_first.stdout, '')
        self.assert_no_leak(human_first, forbidden_extra)
        self.assertEqual(human_first.stderr.count('\n'), 2)
        lines = human_first.stderr.splitlines()
        self.assertRegex(
            lines[0],
            r'^usage: atlasiq(?: readings)? \[-h\] \[--json\] '
            r'(?:COMMAND|ACTION) \.\.\.$')
        self.assertRegex(
            lines[1],
            r'^atlasiq(?: readings)?: error: ' +
            re.escape(expected_error) + r'$')

    def test_known_rejected_flags_are_named_across_pilot_subcommands(self):
        for label, args, flag in KNOWN_FLAG_CASES:
            with self.subTest(label=label, args=args):
                self.assert_usage_case(
                    args, f'unrecognized arguments: {flag}')

    def test_known_flag_values_paths_tokens_and_emails_are_never_echoed(self):
        sensitive_cases = (
            (('sites', '--delete', SECRET_PATH), '--delete'),
            (('sites', '--site-id=' + SECRET_TOKEN), '--site-id'),
            (('readings', 'list', '--sort', SECRET_PATH), '--sort'),
            (('readings', 'list', '--delete=' + SECRET_VALUE), '--delete'),
            (('audit', '--format', SECRET_EMAIL), '--format'),
            (('runway', SITE_MARKER, '--force', SECRET_PATH), '--force'),
            (('export', '--limit', SECRET_PATH), '--limit'),
            (('health', '--email=' + SECRET_EMAIL), '--email'),
        )
        for args, flag in sensitive_cases:
            with self.subTest(args=args):
                self.assert_usage_case(
                    args, f'unrecognized arguments: {flag}')

    def test_unknown_flags_and_unknown_commands_are_sanitised(self):
        for label, args, expected_error, forbidden in UNKNOWN_CASES:
            with self.subTest(label=label, args=args):
                self.assert_usage_case(
                    args, expected_error, forbidden_extra=forbidden)

    def test_exit_codes_stderr_shape_repeatability_and_zero_side_effects(self):
        # Re-run a representative matrix once more in one test-level snapshot
        # check: all parser failures stay exit 2, secret-free, deterministic,
        # and leave no session/temp/backend state behind.
        representative = (
            ('sites', '--delete', SECRET_PATH),
            ('readings', 'list', '--sort', SECRET_TOKEN),
            ('audit', '--format', SECRET_VALUE),
            ('health', '--unknown-flag=' + SECRET_TOKEN),
        )
        for args in representative:
            with self.subTest(args=args):
                first = self.run_cli('--json', *args)
                second = self.run_cli('--json', *args)
                self.assertEqual(first.returncode, EXIT_USAGE)
                self.assertEqual(second.returncode, EXIT_USAGE)
                self.assertEqual(first.stdout, '')
                self.assertEqual(second.stdout, '')
                self.assertEqual(first.stderr, second.stderr)
                self.assert_no_leak(first)
                self.assert_no_leak(second)
        self.assert_no_side_effects()
        self.assertEqual(sorted(p.name for p in self.sessions.iterdir()), [])
        self.assertEqual(sorted(p.name for p in self.home.iterdir()), [])
        self.assertEqual(sorted(p.name for p in self.tmpdir.iterdir()), [])
        self.assertEqual(_SpyHandler.requests, [])


if __name__ == '__main__':
    unittest.main()
