"""A140 focused proof: pilot CLI session-file safety.

Audit first: existing tests already cover many session paths —
`tests/test_atlasiq_cli.py:329-376` (login creates 0600 session outside repo;
doctor uses it), `:424-432` (logout removes file), `:567-576` (session file
inside repo refused), `tests/test_pilot_cli_auth_errors.py:99-123,125-158`
(login 0600/no secret echo, expired session file not deleted), `:160-214`
(corrupt/array/wrong-cookie/blank-token/different-server local files exit 4
generic no token/password/cookie/stack), `:216-250` (failed login no file),
`tests/test_pilot_cli_session_lifecycle.py:121-138,150-273` (0600/no secret
echo; logout removes live file leaves stale; expired file kept),
`tests/test_pilot_cli_config_errors.py:140-163` (repo-inside path refused with
no path/secret echo, valid outside file unchanged),
`tests/test_pilot_cli_health_doctor.py:99-112,202-273` (login 0600/no secret
echo; unreachable synthetic session bytes unchanged). Code truth:
`scripts/atlasiq:117-141` save_session uses `tempfile.mkstemp`, `fchmod 0600`,
JSON write, `os.replace`, `chmod 0600`, temp cleanup on exception;
`read_session` `:144-157` handles unreadable/invalid/different-server;
`cmd_login` calls `save_session` `:395-437`; logout clears `:440-458`.

Uncovered real gaps: (1) failure to save the session file (e.g. session path
parent is a regular file / write or replace failure) escaped `save_session` as
raw OSError -> CLI printed a Python traceback instead of a clean generic error
(real defect, fixed failing-first minimally in `save_session`); (2) no proof
that successful save creates 0700 dir/0600 file, replaces existing file with
0600, and on failed `os.replace` preserves the existing session file and
cleans `.atlasiq-session-*` temp files; (3) truncated/empty/non-string-token
partial session files not specifically exercised beyond earlier corrupt JSON.

Synthetic local temp dirs/loopback only; no real data, deployment, DNS,
secrets, provider calls, package installs, buyer contact or spending.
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
TOKEN = 'j' * 32
EMAIL = 'a140-synthetic@example.invalid'
PASSWORD = 'correct-horse-A140-synthetic'
SECRET_TOKEN = 'a140-synthetic-session-token'
SECRET_MARKER = 'a140-SECRET-MARKER'
STACK_MARKERS = ('Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError')
SAVE_ERROR = ('Could not save the session file. Set ATLASIQ_SESSION_FILE '
              'to a writable private path outside the repository.')


def load_cli():
    loader = importlib.machinery.SourceFileLoader(
        'atlasiq_cli_a140', str(CLI_SCRIPT))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


class PilotCliSessionFileSafetyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server_tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a140-srv-')
        cls.service = MiningService(
            str(Path(cls.server_tmp.name) / 'data'), TOKEN,
            pilot_only=True, auth_iterations=1000)
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), cls.service.handler())
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f'http://127.0.0.1:{cls.server.server_port}'
        cls.tenant = cls.service.auth.create_tenant('A140 Synthetic Operator')
        cls.service.auth.create_user(cls.tenant, EMAIL, PASSWORD, 'admin')

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)
        cls.service.close()
        cls.server_tmp.cleanup()

    def run_login(self, session_path, *extra_args, human=False):
        env = {
            'HOME': str(Path(session_path).parent),
            'LANG': 'C.UTF-8',
            'PYTHONDONTWRITEBYTECODE': '1',
            'OPENAI_API_KEY': '', 'OPENAI_MODEL': '',
            'NO_PROXY': '*', 'no_proxy': '*',
            'ATLASIQ_URL': self.base,
            'ATLASIQ_SESSION_FILE': str(session_path),
        }
        args = ['login', '--email', EMAIL, '--password-stdin', *extra_args]
        if not human:
            args.append('--json')
        return subprocess.run(
            [sys.executable, str(CLI_SCRIPT), *args],
            input=PASSWORD + '\n', text=True, capture_output=True,
            env=env, cwd=str(ROOT), timeout=45)

    def assert_clean_error(self, text):
        for secret in (PASSWORD, SECRET_TOKEN, SECRET_MARKER, self.service.csrf,
                       'atlasiq_pilot_session', 'session_cookie', 'csrf'):
            self.assertNotIn(secret, text)
        for marker in STACK_MARKERS:
            self.assertNotIn(marker, text)

    def test_login_session_save_failure_clean_generic_no_traceback_no_partial_file(self):
        with tempfile.TemporaryDirectory(prefix='atlasiq-a140-bad-') as tmp:
            root = Path(tmp)
            blocker = root / ('not-a-directory-' + SECRET_MARKER)
            blocker.write_text('blocker-content', encoding='utf-8')
            session_path = blocker / 'session.json'

            # JSON mode: clean exit 1 generic JSON on stderr, no traceback/secrets.
            result = self.run_login(session_path)
            self.assertEqual(result.returncode, 1,
                             (result.returncode, result.stdout, result.stderr))
            self.assertEqual(result.stdout, '')
            self.assert_clean_error(result.stdout + result.stderr)
            error = json.loads(result.stderr)
            self.assertEqual(set(error), {'error', 'exit_code'})
            self.assertEqual(error['exit_code'], 1)
            self.assertEqual(error['error'], SAVE_ERROR)
            self.assertNotIn(str(blocker), result.stderr)
            self.assertEqual(blocker.read_text(encoding='utf-8'), 'blocker-content')
            self.assertFalse(session_path.exists())
            self.assertEqual(list(root.glob('.atlasiq-session-*')), [])

            # Human mode: clean exit 1 one-line error on stderr, no traceback/secrets.
            human = self.run_login(session_path, human=True)
            self.assertEqual(human.returncode, 1,
                             (human.returncode, human.stdout, human.stderr))
            self.assertEqual(human.stdout, '')
            self.assertEqual(human.stderr, f'error: {SAVE_ERROR}\n')
            self.assert_clean_error(human.stdout + human.stderr)
            self.assertNotIn(str(blocker), human.stderr)
            self.assertEqual(blocker.read_text(encoding='utf-8'), 'blocker-content')
            self.assertFalse(session_path.exists())
            self.assertEqual(list(root.glob('.atlasiq-session-*')), [])

    def test_session_save_permissions_atomic_replace_and_failed_replace_cleanup(self):
        cli = load_cli()
        with tempfile.TemporaryDirectory(prefix='atlasiq-a140-atomic-') as tmp:
            root = Path(tmp)
            session_path = (root / 'private' / 'nested' / 'session.json').resolve()
            with patch.dict(os.environ, {'ATLASIQ_SESSION_FILE': str(session_path)}):
                saved = cli.save_session(
                    'http://127.0.0.1:9', 'token-one',
                    {'tenant_id': 'ten_a140', 'email': EMAIL, 'role': 'admin'})
                self.assertEqual(saved, session_path)
                self.assertEqual(session_path.parent.stat().st_mode & 0o777, 0o700)
                self.assertEqual(session_path.stat().st_mode & 0o777, 0o600)
                payload = json.loads(session_path.read_text(encoding='utf-8'))
                self.assertEqual(payload['base_url'], 'http://127.0.0.1:9')
                self.assertEqual(payload['cookie_name'], 'atlasiq_pilot_session')
                self.assertEqual(payload['session_cookie'], 'token-one')
                self.assertEqual(payload['principal']['tenant_id'], 'ten_a140')
                self.assertIn('saved_at', payload)
                self.assertEqual(list(session_path.parent.glob('.atlasiq-session-*')), [])

                # Existing loose-mode session file is replaced atomically at 0600.
                session_path.chmod(0o644)
                cli.save_session(
                    'http://127.0.0.1:9', 'token-two',
                    {'tenant_id': 'ten_a140', 'email': EMAIL, 'role': 'admin'})
                self.assertEqual(session_path.stat().st_mode & 0o777, 0o600)
                payload = json.loads(session_path.read_text(encoding='utf-8'))
                self.assertEqual(payload['session_cookie'], 'token-two')
                self.assertEqual(list(session_path.parent.glob('.atlasiq-session-*')), [])

                # Failed replace leaves existing file untouched and cleans temp.
                before = session_path.read_bytes()
                with patch.object(cli.os, 'replace',
                                  side_effect=OSError('synthetic replace failure')):
                    with self.assertRaises(cli.CliError) as caught:
                        cli.save_session(
                            'http://127.0.0.1:9', 'token-three',
                            {'tenant_id': 'ten_a140', 'email': EMAIL, 'role': 'admin'})
                self.assertEqual(caught.exception.exit_code, cli.EXIT_ERROR)
                self.assertEqual(str(caught.exception), SAVE_ERROR)
                self.assertEqual(session_path.read_bytes(), before)
                self.assertEqual(session_path.stat().st_mode & 0o777, 0o600)
                self.assertEqual(list(session_path.parent.glob('.atlasiq-session-*')), [])
                self.assertNotIn('token-three',
                                 session_path.read_text(encoding='utf-8'))

    def test_corrupt_partial_session_files_cli_exit4_generic_no_secret_echo(self):
        with tempfile.TemporaryDirectory(prefix='atlasiq-a140-corrupt-') as tmp:
            root = Path(tmp)
            cases = (
                ('truncated.json',
                 '{"base_url":"http://127.0.0.1:9","cookie_name":"atlasiq_pilot_session",'
                 '"session_cookie":"' + SECRET_TOKEN + ' ' + PASSWORD + ' ' + SECRET_MARKER,
                 'local session file is unreadable; run login again'),
                ('empty.json', '', 'local session file is unreadable; run login again'),
                ('nonstring-token.json', json.dumps({
                    'base_url': 'http://127.0.0.1:9',
                    'cookie_name': 'atlasiq_pilot_session',
                    'session_cookie': 12345,
                    'principal': {'tenant_id': 'ten_a140'},
                }), 'local session file is invalid; run login again'),
            )
            for name, content, reason in cases:
                with self.subTest(file=name):
                    session_path = root / name
                    session_path.write_text(content, encoding='utf-8')
                    session_path.chmod(0o600)
                    before = session_path.read_bytes()
                    env = {
                        'HOME': str(root),
                        'LANG': 'C.UTF-8',
                        'PYTHONDONTWRITEBYTECODE': '1',
                        'OPENAI_API_KEY': '', 'OPENAI_MODEL': '',
                        'NO_PROXY': '*', 'no_proxy': '*',
                        'ATLASIQ_URL': 'http://127.0.0.1:9',
                        'ATLASIQ_SESSION_FILE': str(session_path),
                    }
                    result = subprocess.run(
                        [sys.executable, str(CLI_SCRIPT), 'readings', 'list', '--json'],
                        text=True, capture_output=True, env=env,
                        cwd=str(ROOT), timeout=45)
                    self.assertEqual(result.returncode, 4,
                                     (result.returncode, result.stdout, result.stderr))
                    self.assertEqual(result.stdout, '')
                    self.assert_clean_error(result.stdout + result.stderr)
                    error = json.loads(result.stderr)
                    self.assertEqual(set(error), {'error', 'exit_code'})
                    self.assertEqual(error['exit_code'], 4)
                    self.assertEqual(
                        error['error'],
                        f'Not signed in ({reason}). '
                        'Run: atlasiq login --email <email>')
                    self.assertEqual(session_path.read_bytes(), before)

            # Human mode on the truncated partial file: clean exit 4 stderr only.
            session_path = root / 'truncated.json'
            env['ATLASIQ_SESSION_FILE'] = str(session_path)
            human = subprocess.run(
                [sys.executable, str(CLI_SCRIPT), 'export'],
                text=True, capture_output=True, env=env,
                cwd=str(ROOT), timeout=45)
            self.assertEqual(human.returncode, 4)
            self.assertEqual(human.stdout, '')
            self.assertEqual(
                human.stderr,
                'error: Not signed in (local session file is unreadable; '
                'run login again). Run: atlasiq login --email <email>\n')
            self.assert_clean_error(human.stdout + human.stderr)


if __name__ == '__main__':
    unittest.main()
