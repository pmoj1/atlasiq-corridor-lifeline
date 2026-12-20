"""A59 synthetic ops/readiness negative-path proof.

Synthetic/local temp directories only. Focused on negative pilot DB states
not fully covered by existing A14/A7 tests: corrupt or missing pilot.sqlite3
through /api/ready and scripts/ops_check.py, generic/no-leak output, and
read-only byte preservation. Healthy ready/ok controls are included.
"""
from contextlib import redirect_stderr
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline.mining_server import MiningService

REPO = Path(__file__).resolve().parents[1]
OPS_SCRIPT = REPO / 'scripts' / 'ops_check.py'
SYNTHETIC_TOKEN = 'synthetic-a59-token-DO-NOT-LEAK-9f3a'
SYNTHETIC_EMAIL = 'a59-operator@example.invalid'
SYNTHETIC_PASSWORD = 'synthetic-pass-A59-not-real'
SYNTHETIC_LEVEL = 185123
CORRUPT_BYTES = b'not a sqlite database SYNTHETIC-CORRUPT-PAYLOAD-A59-DO-NOT-LEAK'
READING = {
    'site_id': 'synthetic-a59-site',
    'measured_at': '2024-01-01T00:00:00+00:00',
    'tank_capacity_l': 500000,
    'fuel_level_l': SYNTHETIC_LEVEL,
    'burn_lph': 4200,
    'reserve_l': 50000,
}
FORBIDDEN_OUTPUT = (
    SYNTHETIC_TOKEN,
    SYNTHETIC_EMAIL,
    SYNTHETIC_PASSWORD,
    str(SYNTHETIC_LEVEL),
    'SYNTHETIC-CORRUPT-PAYLOAD-A59-DO-NOT-LEAK',
    'Traceback',
    'File "',
    'corridor_lifeline/',
    'scripts/ops_check.py',
)


class PilotOpsReadinessNegativeTests(unittest.TestCase):
    def seed_and_start(self, *, corrupt=False, missing=False):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        data_dir = Path(tmp.name)
        service = MiningService(str(data_dir), SYNTHETIC_TOKEN, pilot_only=True,
                                auth_iterations=1000)
        self.addCleanup(service.close)
        tenant = service.auth.create_tenant('Synthetic A59 Operator')
        service.auth.create_user(tenant, SYNTHETIC_EMAIL, SYNTHETIC_PASSWORD, 'member')
        service.pilot_store.insert_readings(
            tenant, [READING], actor=SYNTHETIC_EMAIL, source='manual')
        server = ThreadingHTTPServer(('127.0.0.1', 0), service.handler())
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def stop():
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

        self.addCleanup(stop)
        base = f'http://127.0.0.1:{server.server_port}'
        pilot_path = data_dir / 'pilot.sqlite3'
        if corrupt:
            pilot_path.write_bytes(CORRUPT_BYTES)
        elif missing:
            pilot_path.unlink()
        return data_dir, service, base, pilot_path

    def request_ready(self, base):
        request = Request(base + '/api/ready', method='GET')
        try:
            response = urlopen(request, timeout=10)
        except HTTPError as exc:
            response = exc
        try:
            raw = response.read()
            headers = response.headers
            status = response.status
        finally:
            response.close()
        payload = json.loads(raw.decode('utf-8'))
        return status, payload, headers, raw

    def assert_no_output_leak(self, text, *, data_dir=None, allow_db_names=False):
        for forbidden in FORBIDDEN_OUTPUT:
            self.assertNotIn(forbidden, text)
        if data_dir is not None:
            self.assertNotIn(str(data_dir), text)
        if not allow_db_names:
            self.assertNotIn('pilot.sqlite3', text)
            self.assertNotIn('auth.sqlite3', text)
            self.assertNotIn('mining.sqlite3', text)

    def test_ready_healthy_control_and_corrupt_pilot_db_generic_no_leak_no_mutation(self):
        data_dir, service, base, pilot_path = self.seed_and_start()

        # Healthy synthetic DB control: ready/ok and byte-for-byte read-only.
        before_healthy = {p.name: p.read_bytes() for p in data_dir.iterdir() if p.is_file()}
        status, payload, headers, raw = self.request_ready(base)
        self.assertEqual(status, 200, payload)
        self.assertEqual(set(payload), {'service', 'status', 'mode', 'checks'})
        self.assertEqual(payload['service'], 'AtlasIQ')
        self.assertEqual(payload['status'], 'ready')
        self.assertEqual(payload['mode'], 'pilot')
        self.assertEqual(payload['checks'], {
            'auth_store': 'ok', 'pilot_store': 'ok', 'ledger': 'not_checked'})
        self.assertNotIn('Set-Cookie', headers)
        body_text = raw.decode('utf-8')
        self.assert_no_output_leak(body_text, data_dir=data_dir)
        self.assert_no_output_leak(json.dumps(dict(headers)), data_dir=data_dir)
        after_healthy = {p.name: p.read_bytes() for p in data_dir.iterdir() if p.is_file()}
        self.assertEqual(before_healthy, after_healthy)

        # Corrupt pilot.sqlite3: 503 not_ready generic body + exact safe structured
        # log; no secrets/temp paths/file paths/exception text/traceback/stack.
        pilot_path.write_bytes(CORRUPT_BYTES)
        before_corrupt = {p.name: p.read_bytes() for p in data_dir.iterdir() if p.is_file()}
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            status, payload, headers, raw = self.request_ready(base)
        self.assertEqual(status, 503, payload)
        self.assertEqual(set(payload), {'service', 'status', 'mode', 'checks', 'request_id'})
        self.assertEqual(payload['service'], 'AtlasIQ')
        self.assertEqual(payload['status'], 'not_ready')
        self.assertEqual(payload['mode'], 'pilot')
        self.assertEqual(payload['checks'], {
            'auth_store': 'ok', 'pilot_store': 'failed', 'ledger': 'not_checked'})
        self.assertEqual(payload['request_id'], headers['X-Request-ID'])
        self.assertNotIn('Set-Cookie', headers)
        log_lines = [line for line in stderr.getvalue().splitlines() if line.strip()]
        self.assertEqual(len(log_lines), 1, stderr.getvalue())
        log_record = json.loads(log_lines[0])
        self.assertEqual(log_record, {
            'request_id': headers['X-Request-ID'],
            'route': '/api/ready',
            'status': 503,
            'error_class': 'StorageUnavailable',
        })
        combined = raw.decode('utf-8') + '\n' + stderr.getvalue() + '\n' + json.dumps(dict(headers))
        self.assert_no_output_leak(combined, data_dir=data_dir)
        self.assertNotIn('sqlite', combined.lower())
        self.assertNotIn('DatabaseError', combined)
        self.assertNotIn('Exception', combined)
        # /api/ready must not mutate the corrupt file or directory contents.
        after_corrupt = {p.name: p.read_bytes() for p in data_dir.iterdir() if p.is_file()}
        self.assertEqual(before_corrupt, after_corrupt)
        self.assertEqual(pilot_path.read_bytes(), CORRUPT_BYTES)
        # Liveness remains independent of store readiness.
        with urlopen(Request(base + '/api/health', method='GET'), timeout=10) as health:
            self.assertEqual(health.status, 200)

    def test_ready_missing_pilot_db_not_ready_generic_no_leak_not_recreated(self):
        data_dir, service, base, pilot_path = self.seed_and_start(missing=True)
        before = {p.name: p.read_bytes() for p in data_dir.iterdir() if p.is_file()}
        self.assertFalse(pilot_path.exists())
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            status, payload, headers, raw = self.request_ready(base)
        self.assertEqual(status, 503, payload)
        self.assertEqual(set(payload), {'service', 'status', 'mode', 'checks', 'request_id'})
        self.assertEqual(payload['service'], 'AtlasIQ')
        self.assertEqual(payload['status'], 'not_ready')
        self.assertEqual(payload['mode'], 'pilot')
        self.assertEqual(payload['checks'], {
            'auth_store': 'ok', 'pilot_store': 'failed', 'ledger': 'not_checked'})
        self.assertEqual(payload['request_id'], headers['X-Request-ID'])
        log_lines = [line for line in stderr.getvalue().splitlines() if line.strip()]
        self.assertEqual(len(log_lines), 1, stderr.getvalue())
        self.assertEqual(json.loads(log_lines[0]), {
            'request_id': headers['X-Request-ID'],
            'route': '/api/ready',
            'status': 503,
            'error_class': 'StorageUnavailable',
        })
        combined = raw.decode('utf-8') + '\n' + stderr.getvalue() + '\n' + json.dumps(dict(headers))
        self.assert_no_output_leak(combined, data_dir=data_dir)
        # Readiness never recreates the missing DB or mutates remaining files.
        self.assertFalse(pilot_path.exists())
        after = {p.name: p.read_bytes() for p in data_dir.iterdir() if p.is_file()}
        self.assertEqual(before, after)

    def test_ops_check_corrupt_and_missing_pilot_db_generic_no_leak_bytes_unchanged(self):
        def seed_ops_dir(mode):
            tmp = tempfile.TemporaryDirectory()
            self.addCleanup(tmp.cleanup)
            directory = Path(tmp.name)
            service = MiningService(str(directory), SYNTHETIC_TOKEN, pilot_only=True,
                                    auth_iterations=1000)
            try:
                tenant = service.auth.create_tenant('Synthetic A59 Operator')
                service.auth.create_user(
                    tenant, SYNTHETIC_EMAIL, SYNTHETIC_PASSWORD, 'member')
                service.pilot_store.insert_readings(
                    tenant, [READING], actor=SYNTHETIC_EMAIL, source='manual')
            finally:
                service.close()
            pilot_path = directory / 'pilot.sqlite3'
            if mode == 'corrupt':
                pilot_path.write_bytes(CORRUPT_BYTES)
            elif mode == 'missing':
                pilot_path.unlink()
            return directory, pilot_path

        env = {
            'PATH': str(Path(sys.executable).parent) + ':/usr/bin:/bin',
            'HOME': str(Path(tempfile.gettempdir())),
            'LANG': 'C.UTF-8',
            'PYTHONDONTWRITEBYTECODE': '1',
            'ATLASIQ_PILOT_ONLY': 'true',
            'ATLASIQ_CLOUD_AUTO_AI': 'false',
        }

        def run_ops(directory):
            return subprocess.run(
                [sys.executable, str(OPS_SCRIPT), '--data-dir', str(directory), '--limit', '5'],
                cwd=str(REPO), env=env, capture_output=True, text=True, timeout=30)

        # Healthy control: exit 0, healthy true, integrity ok, exact bytes unchanged.
        directory, pilot_path = seed_ops_dir('healthy')
        before = {p.name: p.read_bytes() for p in directory.iterdir() if p.is_file()}
        result = run_ops(directory)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertTrue(report['healthy'])
        self.assertEqual(report['databases']['pilot.sqlite3']['integrity'], 'ok')
        self.assertEqual(result.stderr, '')
        after = {p.name: p.read_bytes() for p in directory.iterdir() if p.is_file()}
        self.assertEqual(before, after)

        # Corrupt pilot.sqlite3: generic unhealthy failure, no secret/path/stack
        # leakage, exact bytes/files unchanged (including the corrupt bytes).
        directory, pilot_path = seed_ops_dir('corrupt')
        before = {p.name: p.read_bytes() for p in directory.iterdir() if p.is_file()}
        result = run_ops(directory)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr, '')
        report = json.loads(result.stdout)
        self.assertFalse(report['healthy'])
        self.assertEqual(report['data_dir'], str(directory))
        pilot = report['databases']['pilot.sqlite3']
        self.assertTrue(pilot['exists'])
        self.assertEqual(pilot['integrity'], 'unreadable')
        self.assertEqual(pilot['error'], 'DatabaseError')
        # Only the operator-supplied data_dir may contain the temp path; no
        # traceback, exception text, secret, email/password/reading, or stack.
        self.assertEqual(result.stdout.count(str(directory)), 1)
        rest = json.dumps({k: v for k, v in report.items() if k != 'data_dir'})
        self.assertNotIn(str(directory), rest)
        self.assert_no_output_leak(result.stdout, data_dir=None, allow_db_names=True)
        self.assertNotIn('sqlite3.OperationalError', result.stdout)
        self.assertNotIn('sqlite3.DatabaseError', result.stdout)
        after = {p.name: p.read_bytes() for p in directory.iterdir() if p.is_file()}
        self.assertEqual(before, after)
        self.assertEqual(pilot_path.read_bytes(), CORRUPT_BYTES)

        # Missing pilot.sqlite3: documented ops_check contract reports the file
        # as missing (not created), exit 0 healthy true; no leak; nothing written.
        directory, pilot_path = seed_ops_dir('missing')
        before = {p.name: p.read_bytes() for p in directory.iterdir() if p.is_file()}
        result = run_ops(directory)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, '')
        report = json.loads(result.stdout)
        self.assertTrue(report['healthy'])
        self.assertEqual(report['data_dir'], str(directory))
        self.assertEqual(report['databases']['pilot.sqlite3'],
                         {'exists': False, 'integrity': 'missing'})
        self.assertEqual(result.stdout.count(str(directory)), 1)
        rest = json.dumps({k: v for k, v in report.items() if k != 'data_dir'})
        self.assertNotIn(str(directory), rest)
        self.assert_no_output_leak(result.stdout, data_dir=None, allow_db_names=True)
        self.assertFalse(pilot_path.exists())
        after = {p.name: p.read_bytes() for p in directory.iterdir() if p.is_file()}
        self.assertEqual(before, after)


if __name__ == '__main__':
    unittest.main()
