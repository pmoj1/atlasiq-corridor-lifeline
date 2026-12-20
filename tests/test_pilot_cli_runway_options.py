"""A78 focused proof: pilot CLI runway options flags.

Audit first: existing A68 coverage in `tests/test_pilot_options.py:617-685`
already prints the runway-first headline for human output, forwards valid
flags to the server, and checks `--burn-reduction-pct 0` in JSON mode; API
bounds are covered by `tests/test_pilot_options.py:480-550` and server
`parse_options_query`. Real gaps covered here:

1. No CLI test proves every option flag (`--delivery-advance-hours`,
   `--safety-buffer-hours`, `--topup-litres`, `--target-runway-hours`,
   `--burn-reduction-pct`) rejects invalid/out-of-bound/malformed values with
   a non-zero exit, clear generic message, bounded error shape, no stack and
   no secret/raw-value echo in both `--json` and human modes.
2. Existing valid-flag CLI test only asserts two of the five forwarded
   parameters in `options.parameters` and does not assert every flag affects
   the human output; `--json` top-level `headline`+`options` carry-through is
   only partially asserted.
3. No CLI test checks the server's structured log line for rejected option
   flags stays query-free (no sentinel/secret) and request-id matched.

Synthetic local temp SQLite + loopback server only; no real data, network,
deployment, DNS, secrets, spend, signups, provider calls or buyer contact.
"""
import contextlib
from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import os
import re
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline.mining_server import MiningService

ROOT = Path(__file__).resolve().parents[1]
TOKEN = 'w' * 32              # synthetic local CSRF token
EMAIL = 'runway-flags@example.invalid'
PASSWORD = 'correct-horse-A78'
SITE_ID = 'synthetic-runway-cli'
SECRET_MARKER = 'A78-SECRET-FLAG-VALUE'
REQUEST_ID_RE = re.compile(r'^[0-9a-f]{32}$')
LEAK_MARKERS = ('Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError')
OPTION_FLAGS = (
    ('--delivery-advance-hours', 'delivery_advance_hours', '0', '720',
     ('-1', '721', SECRET_MARKER)),
    ('--safety-buffer-hours', 'safety_buffer_hours', '0', '168',
     ('-1', '169', SECRET_MARKER)),
    ('--topup-litres', 'topup_litres', '1', '10000000',
     ('0', '10000001', SECRET_MARKER)),
    ('--target-runway-hours', 'target_runway_hours', '1', '8760',
     ('0', '8761', SECRET_MARKER)),
    ('--burn-reduction-pct', 'burn_reduction_pct', '1', '90',
     ('0', '91', SECRET_MARKER)),
)


class PilotCliRunwayOptionsTests(unittest.TestCase):
    """Real loopback pilot route + CLI subprocess over synthetic temp SQLite."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = MiningService(self.tmp.name, TOKEN, auth_iterations=1000)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        tenant = self.service.auth.create_tenant('Operator A78')
        self.service.auth.create_user(tenant, EMAIL, PASSWORD, 'admin')
        self.cookie = self.login()
        self.session_token = self.cookie.split('=', 1)[1]
        self.session_file = Path(self.tmp.name) / 'private' / 'session.json'
        self.session_file.parent.mkdir(parents=True, exist_ok=True)
        self.session_file.write_text(json.dumps({
            'base_url': self.base,
            'cookie_name': 'atlasiq_pilot_session',
            'session_cookie': self.session_token,
            'principal': {'tenant_id': tenant, 'email': EMAIL, 'role': 'admin'},
        }), encoding='utf-8')
        os.chmod(self.session_file, 0o600)
        self.add_reading()
        self.env = dict(os.environ)
        self.env.update({
            'ATLASIQ_URL': self.base,
            'ATLASIQ_SESSION_FILE': str(self.session_file),
            'PYTHONDONTWRITEBYTECODE': '1',
            'OPENAI_API_KEY': '', 'OPENAI_MODEL': '',
            'NO_PROXY': '*', 'no_proxy': '*',
        })

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.service.close()
        self.tmp.cleanup()

    def request(self, path, body=None, cookie=None):
        headers = {'Origin': self.base, 'X-AtlasIQ-Token': self.service.csrf}
        if cookie:
            headers['Cookie'] = cookie
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers['Content-Type'] = 'application/json'
        req = Request(self.base + path, data=data, headers=headers,
                      method='POST' if data is not None else 'GET')
        try:
            resp = urlopen(req, timeout=5)
        except HTTPError as exc:
            resp = exc
        raw = resp.read()
        if 'json' in (resp.headers.get('Content-Type') or ''):
            return resp.status, json.loads(raw), resp.headers
        return resp.status, raw, resp.headers

    def login(self):
        status, payload, headers = self.request(
            '/api/pilot/login', {'email': EMAIL, 'password': PASSWORD}, cookie='')
        self.assertEqual(status, 200, payload)
        return headers['Set-Cookie'].split(';', 1)[0]

    def add_reading(self):
        now = datetime.now(timezone.utc)
        body = {
            'site_id': SITE_ID,
            'measured_at': now.isoformat(),
            'tank_capacity_l': 500000,
            'fuel_level_l': 185000,
            'burn_lph': 4200,
            'reserve_l': 50000,
            'next_delivery_at': (now + timedelta(hours=20)).isoformat(),
            'next_delivery_l': 120000,
            'delivery_confirmed': True,
        }
        status, payload, _headers = self.request(
            '/api/pilot/readings', body, cookie=self.cookie)
        self.assertEqual(status, 201, payload)

    def run_cli(self, *args):
        # Capture parent-process server structured logs too; subprocess stderr
        # is captured separately in `result`.
        server_log = io.StringIO()
        with contextlib.redirect_stderr(server_log):
            result = subprocess.run(
                [sys.executable, str(ROOT / 'scripts' / 'atlasiq'), *args],
                env=self.env, capture_output=True, text=True, timeout=30)
        return result, server_log.getvalue()

    def assert_no_leak(self, text):
        for secret in (PASSWORD, self.session_token, self.service.csrf, SECRET_MARKER):
            self.assertNotIn(secret, text)
        for marker in LEAK_MARKERS:
            self.assertNotIn(marker, text)

    def assert_server_rejection_log(self, raw_log, request_id):
        lines = [line for line in raw_log.splitlines() if line.strip()]
        self.assertEqual(len(lines), 1, raw_log)
        record = json.loads(lines[0])
        self.assertEqual(set(record), {'request_id', 'route', 'status', 'error_class'})
        self.assertEqual(record['request_id'], request_id)
        self.assertRegex(record['request_id'], REQUEST_ID_RE)
        self.assertEqual(record['route'], '/api/pilot/sites/{site_id}/runway')
        self.assertEqual(record['status'], 422)
        self.assertEqual(record['error_class'], 'ValidationError')
        self.assertNotIn(SECRET_MARKER, lines[0])
        self.assertNotIn(PASSWORD, lines[0])
        self.assertNotIn(self.session_token, lines[0])

    def test_invalid_and_out_of_bound_flags_json_fail_generic_no_leak(self):
        for flag, name, low, high, bad_values in OPTION_FLAGS:
            expected = f'Invalid {name}; use a number from {low} to {high}'
            for value in bad_values:
                with self.subTest(flag=flag, value=value):
                    result, server_log = self.run_cli(
                        'runway', SITE_ID, flag, value, '--json')
                    self.assertEqual(result.returncode, 5,
                                     (result.returncode, result.stdout, result.stderr))
                    self.assertEqual(result.stdout, '')
                    self.assert_no_leak(result.stdout + result.stderr)
                    error = json.loads(result.stderr)
                    self.assertEqual(set(error),
                                     {'error', 'exit_code', 'status', 'request_id'})
                    self.assertEqual(error['exit_code'], 5)
                    self.assertEqual(error['status'], 422)
                    self.assertEqual(error['error'], expected)
                    self.assertRegex(error['request_id'], REQUEST_ID_RE)
                    self.assert_server_rejection_log(server_log, error['request_id'])

    def test_invalid_flags_human_mode_clear_generic_no_stack_or_secrets(self):
        for flag, name, low, high, bad_values in OPTION_FLAGS:
            value = bad_values[1]  # high out-of-bound bound
            with self.subTest(flag=flag, value=value):
                result, server_log = self.run_cli('runway', SITE_ID, flag, value)
                self.assertEqual(result.returncode, 5,
                                 (result.returncode, result.stdout, result.stderr))
                self.assertEqual(result.stdout, '')
                self.assertEqual(
                    result.stderr,
                    f'error: Invalid {name}; use a number from {low} to {high}\n')
                self.assert_no_leak(result.stdout + result.stderr)
                lines = [line for line in server_log.splitlines() if line.strip()]
                self.assertEqual(len(lines), 1, server_log)
                record = json.loads(lines[0])
                self.assertEqual(record['status'], 422)
                self.assertEqual(record['route'],
                                 '/api/pilot/sites/{site_id}/runway')
                self.assertRegex(record['request_id'], REQUEST_ID_RE)

    def test_valid_flags_forward_all_headline_first_and_json_carries_both(self):
        flags = [
            '--delivery-advance-hours', '4',
            '--safety-buffer-hours', '8',
            '--topup-litres', '50000',
            '--target-runway-hours', '60',
            '--burn-reduction-pct', '25',
        ]
        json_run, json_log = self.run_cli(
            'runway', SITE_ID, *flags, '--json')
        self.assertEqual(json_run.returncode, 0, json_run.stderr)
        self.assertEqual(json_run.stderr, '')
        self.assertEqual(json_log, '')
        self.assert_no_leak(json_run.stdout + json_run.stderr)
        payload = json.loads(json_run.stdout)
        self.assertIn('headline', payload)
        self.assertIn('options', payload)
        self.assertTrue(payload['headline'].startswith(
            '32.1 hours of fuel left before reserve'))
        self.assertIn('Options: ', payload['headline'])
        self.assertEqual(payload['options']['parameters'], {
            'delivery_advance_hours': 4.0,
            'safety_buffer_hours': 8.0,
            'topup_litres': 50000.0,
            'target_runway_hours': 60.0,
            'burn_reduction_pct': 25.0,
        })
        self.assertEqual(
            [item['id'] for item in payload['options']['items']],
            ['do_nothing', 'bring_delivery_forward', 'emergency_topup',
             'reduce_burn', 'combined_delivery_and_burn_reduction'])
        self.assertEqual(payload['options']['cost_feasibility_note'],
                         'cost/feasibility not modelled — operator to confirm')

        human, human_log = self.run_cli('runway', SITE_ID, *flags)
        self.assertEqual(human.returncode, 0, human.stderr)
        self.assertEqual(human.stderr, '')
        self.assertEqual(human_log, '')
        self.assert_no_leak(human.stdout + human.stderr)
        lines = human.stdout.splitlines()
        self.assertEqual(lines[0], payload['headline'])
        self.assertIn('Options: ', lines[0])
        self.assertLess(lines[0].index('hours of fuel left before reserve'),
                        human.stdout.index(f'Site: {SITE_ID}'))
        self.assertIn('Options detail:', human.stdout)
        self.assertIn('bring delivery forward 4 h:', human.stdout)
        self.assertIn('top up 50000 L:', human.stdout)
        self.assertIn('reduce burn by 25%:', human.stdout)
        self.assertIn('Data still needed:', human.stdout)
        self.assertIn('cost/feasibility not modelled — operator to confirm',
                      human.stdout)
        self.assertNotIn('score', human.stdout.lower())


if __name__ == '__main__':
    unittest.main()
