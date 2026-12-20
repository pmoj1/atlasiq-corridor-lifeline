"""A153 focused proof: pilot CLI behaviour under server 429 read rate limit.

Audit first: existing tests cover CLI exit/error-channel contracts and 429
server behavior separately — `tests/test_pilot_cli_error_paths.py:287-323`
(unreachable reads JSON + human health), `tests/test_pilot_cli_auth_errors.py:125-250`
(expired/invalid session exit 4, unreachable login), `tests/test_pilot_cli_output_contract.py:142-313`
(success/exit-2/exit-4/exit-5/exit-3 stdout-vs-stderr and JSON purity matrix),
`tests/test_pilot_cli_export_file_safety.py:163-337` (export file path/overwrite/
round-trip and error handling), `tests/test_pilot_cli_health_doctor.py:122-273`
(health/doctor shapes + doctor unreachable stdout diagnostic), and A147
`tests/test_pilot_read_rate_limits.py:161-275` (server shared `pilot-read`
per-tenant bucket returns generic 429 `Too many pilot read requests; wait one
minute` with request_id/no secret leak/RateLimited log, recovery, tenant
isolation). Code truth: `scripts/atlasiq:184-193` maps 429 -> EXIT_REJECTED 5;
`:240-255` HTTPError reads server error/details and raises CliError with
status; `:327-341` emit_error puts JSON error on stderr with `status`/details
or one human stderr line; `:737-787` cmd_export performs HTTP request before
any output file write so 429 leaves no output/partial file; `:344-407`
cmd_health/cmd_doctor doctor catches EXIT_REJECTED session-check errors and
reports auth false + reason/status with exit 0.

Uncovered CLI gap: no test drives real CLI subprocesses against a real
pilot-only server whose pilot read endpoints (sites/readings/runway/audit/
export and doctor's session check) return 429, proving exit code/error honesty,
no secret/token/path/stack leak, no partial/corrupt output file left behind,
and session file untouched.

Synthetic local temp SQLite/loopback only; no real data, deployment, DNS,
secrets, provider calls, package installs, buyer contact or spending.
"""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from urllib.request import Request, urlopen

from corridor_lifeline.mining_server import MiningService

ROOT = Path(__file__).resolve().parents[1]
CLI_SCRIPT = ROOT / 'scripts' / 'atlasiq'
TOKEN = 'm' * 32
EMAIL = 'a153-synthetic@example.invalid'
PASSWORD = 'correct-horse-A153-synthetic'
SITE = 'a153-rate-site'
RATE_ERROR = 'Too many pilot read requests; wait one minute'
REQUEST_ID_RE = re.compile(r'^[0-9a-f]{32}$')
STACK_MARKERS = ('Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError')


class PilotCliRateLimitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server_tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a153-srv-')
        cls.service = MiningService(
            str(Path(cls.server_tmp.name) / 'data'), TOKEN,
            pilot_only=True, auth_iterations=1000)
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), cls.service.handler())
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f'http://127.0.0.1:{cls.server.server_port}'
        cls.tenant = cls.service.auth.create_tenant('A153 Synthetic Operator')
        cls.service.auth.create_user(cls.tenant, EMAIL, PASSWORD, 'admin')
        cls.service.pilot_store.insert_readings(
            cls.tenant, [{
                'site_id': SITE,
                'measured_at': '2024-01-01T00:00:00+00:00',
                'tank_capacity_l': 500000,
                'fuel_level_l': 185000,
                'burn_lph': 4200,
                'reserve_l': 50000,
            }], actor=EMAIL, source='manual')

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)
        cls.service.close()
        cls.server_tmp.cleanup()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a153-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.home = self.root / 'home'
        self.work = self.root / 'work'
        self.session_path = self.root / 'private' / 'session.json'
        self.home.mkdir(mode=0o700)
        self.work.mkdir(mode=0o700)
        self.env = {
            'HOME': str(self.home),
            'LANG': 'C.UTF-8',
            'PYTHONDONTWRITEBYTECODE': '1',
            'OPENAI_API_KEY': '', 'OPENAI_MODEL': '',
            'NO_PROXY': '*', 'no_proxy': '*',
            'ATLASIQ_URL': self.base,
            'ATLASIQ_SESSION_FILE': str(self.session_path),
        }
        orig_limit = self.service.pilot_read_limit
        self.addCleanup(setattr, self.service, 'pilot_read_limit', orig_limit)
        self.addCleanup(self.service.limits.clear)
        login = subprocess.run(
            [sys.executable, str(CLI_SCRIPT), 'login', '--email', EMAIL,
             '--password-stdin', '--json'],
            input=PASSWORD + '\n', text=True, capture_output=True,
            env=self.env, cwd=str(self.work), timeout=45)
        self.assertEqual(login.returncode, 0, login.stderr)
        self.assertEqual(login.stderr, '')
        self.assertNotIn(PASSWORD, login.stdout + login.stderr)
        self.assertTrue(self.session_path.is_file())
        session = json.loads(self.session_path.read_text(encoding='utf-8'))
        self.session_token = session['session_cookie']
        self.session_bytes = self.session_path.read_bytes()
        self.assertEqual(self.session_path.stat().st_mode & 0o777, 0o600)

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, str(CLI_SCRIPT), *args],
            text=True, capture_output=True, env=self.env,
            cwd=str(self.work), timeout=45)

    def prime_read_bucket(self):
        """Consume the single allowed pilot-read request so next GET is 429."""
        self.service.limits.clear()
        self.service.pilot_read_limit = 1
        req = Request(self.base + '/api/pilot/session', headers={
            'Cookie': f'atlasiq_pilot_session={self.session_token}',
            'Origin': self.base,
            'X-AtlasIQ-Token': self.service.csrf,
        })
        with urlopen(req, timeout=5) as response:
            self.assertEqual(response.status, 200)
            payload = json.loads(response.read().decode('utf-8'))
        self.assertEqual(payload['principal']['tenant_id'], self.tenant)

    def assert_clean(self, text):
        for secret in (PASSWORD, self.session_token, self.service.csrf,
                       'atlasiq_pilot_session', 'session_cookie', 'csrf'):
            self.assertNotIn(secret, text)
        for marker in STACK_MARKERS:
            self.assertNotIn(marker, text)

    def assert_session_and_readings_unchanged(self):
        self.assertEqual(self.session_path.read_bytes(), self.session_bytes)
        self.assertEqual(self.session_path.stat().st_mode & 0o777, 0o600)
        rows = self.service.pilot_store.list_readings(
            self.tenant, limit=500, offset=0)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['site_id'], SITE)

    def test_429_on_pilot_read_commands_json_human_exit5_no_leak_no_partial_or_session_change(self):
        # JSON mode: every read command exits 5 with generic 429 JSON on stderr,
        # empty stdout, no partial output file, session file untouched.
        json_commands = (
            ('sites', ('sites', '--json')),
            ('readings list', ('readings', 'list', '--json')),
            ('runway', ('runway', SITE, '--json')),
            ('audit', ('audit', '--json')),
            ('export all', ('export', '--json')),
        )
        for label, args in json_commands:
            with self.subTest(command=label):
                self.prime_read_bucket()
                result = self.run_cli(*args)
                self.assertEqual(result.returncode, 5,
                                 (result.returncode, result.stdout, result.stderr))
                self.assertEqual(result.stdout, '')
                self.assert_clean(result.stdout + result.stderr)
                error = json.loads(result.stderr.strip())
                self.assertEqual(set(error),
                                 {'error', 'exit_code', 'status', 'request_id'})
                self.assertEqual(error['exit_code'], 5)
                self.assertEqual(error['status'], 429)
                self.assertEqual(error['error'], RATE_ERROR)
                self.assertRegex(error['request_id'], REQUEST_ID_RE)
                self.assertEqual(list(self.work.iterdir()), [])
                self.assert_session_and_readings_unchanged()

        # JSON export -o: 429 leaves no new partial target, no temp, no work file.
        self.prime_read_bucket()
        target = self.root / 'out' / 'must-not-exist.csv'
        target.parent.mkdir(mode=0o700)
        json_export = self.run_cli(
            'export', '--site', SITE, '-o', str(target), '--json')
        self.assertEqual(json_export.returncode, 5,
                         (json_export.returncode, json_export.stderr))
        self.assertEqual(json_export.stdout, '')
        self.assert_clean(json_export.stdout + json_export.stderr)
        error = json.loads(json_export.stderr.strip())
        self.assertEqual((error['status'], error['error']), (429, RATE_ERROR))
        self.assertFalse(target.exists())
        self.assertEqual(list(target.parent.iterdir()), [])
        self.assertFalse(any(target.parent.glob('.atlasiq-export-*')))
        self.assert_session_and_readings_unchanged()

        # Human mode: clean one-line stderr exit 5; existing output file intact.
        existing = self.root / 'out' / 'existing.csv'
        existing.write_bytes(b'OPERATOR-EXISTING-EXPORT\n')
        existing.chmod(0o600)
        before = existing.read_bytes()
        for label, args in (
                ('human sites', ('sites',)),
                ('human export existing', ('export', '--site', SITE, '-o', str(existing)))):
            with self.subTest(command=label):
                self.prime_read_bucket()
                human = self.run_cli(*args)
                self.assertEqual(human.returncode, 5)
                self.assertEqual(human.stdout, '')
                self.assertEqual(human.stderr, f'error: {RATE_ERROR}\n')
                self.assert_clean(human.stdout + human.stderr)
                self.assertEqual(list(self.work.iterdir()), [])
                self.assert_session_and_readings_unchanged()
        self.assertEqual(existing.read_bytes(), before)
        self.assertEqual(list(self.root.glob('.atlasiq-export-*')), [])

    def test_429_doctor_reports_auth_rate_limit_honestly_and_session_untouched(self):
        self.prime_read_bucket()
        doctor_json = self.run_cli('doctor', '--json')
        # Server /api/health is up (doctor exits 0), but session check hit 429;
        # doctor reports auth false + honest reason/status, pure JSON on stdout.
        self.assertEqual(doctor_json.returncode, 0, doctor_json.stderr)
        self.assertEqual(doctor_json.stderr, '')
        self.assert_clean(doctor_json.stdout + doctor_json.stderr)
        report = json.loads(doctor_json.stdout.strip())
        self.assertEqual(set(report), {'base_url', 'server', 'auth'})
        self.assertEqual(report['base_url'], self.base)
        self.assertTrue(report['server']['reachable'])
        self.assertTrue(report['server']['ok'])
        self.assertEqual(report['auth'], {
            'authenticated': False,
            'reason': RATE_ERROR,
            'status': 429,
        })
        self.assert_session_and_readings_unchanged()

        self.prime_read_bucket()
        doctor_human = self.run_cli('doctor')
        self.assertEqual(doctor_human.returncode, 0, doctor_human.stderr)
        self.assertEqual(doctor_human.stderr, '')
        self.assert_clean(doctor_human.stdout + doctor_human.stderr)
        lines = doctor_human.stdout.splitlines()
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[0].startswith(
            f'server: reachable ({self.base}) — '))
        self.assertEqual(
            lines[1],
            f'auth: not signed in ({RATE_ERROR})')
        self.assert_session_and_readings_unchanged()

        # Health liveness endpoint is unaffected by pilot-read bucket; CLI reports it.
        health = self.run_cli('health', '--json')
        self.assertEqual(health.returncode, 0, health.stderr)
        self.assertEqual(health.stderr, '')
        self.assert_clean(health.stdout + health.stderr)
        self.assertEqual(json.loads(health.stdout.strip()), {
            'service': 'AtlasIQ mining demo', 'status': 'ok', 'mode': 'synthetic'})


if __name__ == '__main__':
    unittest.main()
