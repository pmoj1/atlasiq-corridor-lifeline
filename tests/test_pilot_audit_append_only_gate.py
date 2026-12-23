"""A570 pilot audit-log append-only gate.

Read-only audit first of existing audit stores and exposed surfaces:
- ``corridor_lifeline/pilot_data.py``: append-only ``pilot_audit`` rows with
  local SHA-256 hash chain, ``add_audit`` secret/PII-sanitised detail via
  ``tenant_audit.sanitize_audit_detail``, tenant-scoped ``list_audit``,
  ``verify_audit_chain`` and per-tenant quotas.
- ``corridor_lifeline/tenant_auth.py``: append-only hash-chained
  ``auth_audit`` rows and tenant-scoped ``audit_for_tenant``.
- ``corridor_lifeline/tenant_audit.py``: append-only ``tenant_audit_log`` with
  no-update/no-delete SQLite triggers and redacted detail.
- ``corridor_lifeline/mining_server.py``: the only audit HTTP resource is
  read-only ``GET /api/pilot/audit`` (own-tenant ``items`` + latest 100
  ``auth_entries`` + optional own-tenant ``integrity=1`` verification).
  No audit write/update/delete/redact/purge HTTP route is registered;
  unsupported PUT/PATCH/OPTIONS on the known audit route get 405 + Allow: GET
  (A608), unsupported verbs on unknown audit subpaths get generic 501,
  unknown POST/DELETE audit paths get
  generic 404, and no response/state changes on rejected attempts.
- ``scripts/atlasiq``: only read-only ``audit`` CLI command; ``pilot_admin``
  and ``pilot_tenant_provisioning`` expose no audit mutation commands.

This gate uses synthetic tenants and local temp SQLite/loopback only to prove:
audit entries cannot be edited/deleted through exposed API/CLI surfaces,
append-only ordering/timestamps stay monotonic, entries carry no password/
token/CSRF/cookie/PII secrets, and cross-tenant audit reads are denied.
No production/backend/audit code, docs or existing tests are edited; any gap
is recorded honestly in the DONE record. **NOT YET READY FOR PILOTS** retained.
"""
import copy
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline.mining_server import MiningService
from corridor_lifeline.pilot_data import PilotStore
from corridor_lifeline.tenant_auth import AuthError, TenantAuthStore

ROOT = Path(__file__).resolve().parents[1]
CLI_SCRIPT = ROOT / 'scripts' / 'atlasiq'
OPENAPI_PATH = ROOT / 'docs' / 'api' / 'pilot-openapi.json'
TOKEN = 'm' * 32
TENANT_A_NAME = 'Synthetic A570 Alpha'
TENANT_B_NAME = 'Synthetic A570 Bravo'
EMAIL_A = 'a570.alpha@example.invalid'
EMAIL_B = 'a570.bravo@example.invalid'
PASSWORD_A = 'Synthetic-A570-Alpha-Password-1'
PASSWORD_B = 'Synthetic-A570-Bravo-Password-2'
SITE_A = 'synthetic-a570-alpha-site'
SITE_B = 'synthetic-a570-bravo-site'
SITE_A_CSV = 'synthetic-a570-alpha-csv-site'
PASSWORD_SENTINEL = 'Synthetic-A570-Password-Sentinel-9f3a'
TOKEN_SENTINEL = 'Synthetic-A570-Token-Sentinel-8e2b'
COOKIE_SENTINEL = 'Synthetic-A570-Cookie-Sentinel-7c1d'
CSRF_SENTINEL = 'Synthetic-A570-CSRF-Sentinel-6b0e'
PII_EMAIL_SENTINEL = 'sentinel.a570.person@example.invalid'
PII_PHONE_SENTINEL = '+61 400 570 570'
PII_URL_SENTINEL = 'https://example.invalid/a570-private'
TAMPER_MARKER = 'SYNTHETIC-A570-TAMPER-MARKER'
SECRET_MARKERS = (
    PASSWORD_SENTINEL, TOKEN_SENTINEL, COOKIE_SENTINEL, CSRF_SENTINEL,
    PII_EMAIL_SENTINEL, PII_PHONE_SENTINEL, PII_URL_SENTINEL, TAMPER_MARKER,
)
STACK_MARKERS = ('Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError')
CSV_HEADER = (
    'site_id,measured_at,tank_capacity_l,fuel_level_l,burn_lph,reserve_l,'
    'next_delivery_at,next_delivery_l,delivery_confirmed'
)


class SequenceClock:
    def __init__(self, start, step=1.0):
        self.current = float(start)
        self.step = float(step)

    def __call__(self):
        value = self.current
        self.current += self.step
        return value


def reading(site_id, *, measured_at='2024-01-01T00:00:00+00:00', level=180000):
    return {
        'site_id': site_id,
        'measured_at': measured_at,
        'tank_capacity_l': 500000,
        'fuel_level_l': level,
        'burn_lph': 4200,
        'reserve_l': 50000,
    }


def table_rows(store, table):
    with store._lock:
        cursor = store._db.execute(
            f'SELECT * FROM "{table}" ORDER BY id ASC')
        columns = [description[0] for description in cursor.description]
        rows = [dict(zip(columns, tuple(row))) for row in cursor.fetchall()]
    return columns, rows


class PilotAuditAppendOnlyGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a570-')
        self.root = Path(self.tmp.name)
        self.service = MiningService(str(self.root), TOKEN, auth_iterations=1000)
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(self.service.close)

        self.clock = SequenceClock(1_800_000_000.0, 1.0)
        self.service.auth._now = self.clock
        self.tenant_a = self.service.auth.create_tenant(TENANT_A_NAME)
        self.tenant_b = self.service.auth.create_tenant(TENANT_B_NAME)
        self.service.auth.create_user(
            self.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        self.service.auth.create_user(
            self.tenant_b, EMAIL_B, PASSWORD_B, 'member')

        self.paths = []
        base_handler = self.service.handler()
        outer = self

        class RecordingHandler(base_handler):
            def do_GET(self):
                outer.paths.append(('GET', self.path))
                return super().do_GET()

            def do_POST(self):
                outer.paths.append(('POST', self.path))
                return super().do_POST()

            def do_DELETE(self):
                outer.paths.append(('DELETE', self.path))
                return super().do_DELETE()

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), RecordingHandler)
        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.addCleanup(self._stop_server)

        self.cookie_a, self.principal_a = self.login(EMAIL_A, PASSWORD_A)
        self.cookie_b, self.principal_b = self.login(EMAIL_B, PASSWORD_B)
        self.token_a = self.cookie_a.split('=', 1)[1]
        self.token_b = self.cookie_b.split('=', 1)[1]
        self.paths.clear()

    def _stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def request(self, method, path, *, cookie='', body=None, raw=None,
                origin=True, csrf=True, extra_headers=None):
        headers = dict(extra_headers or {})
        if origin:
            headers['Origin'] = self.base
        if csrf:
            headers['X-AtlasIQ-Token'] = self.service.csrf
        if cookie:
            headers['Cookie'] = cookie
        data = raw
        if body is not None:
            data = json.dumps(body).encode('utf-8')
            headers['Content-Type'] = 'application/json'
        request = Request(self.base + path, data=data, headers=headers,
                          method=method)
        try:
            response = urlopen(request, timeout=10)
        except HTTPError as exc:
            response = exc
        raw_bytes = response.read()
        raw_text = raw_bytes.decode('utf-8', 'replace')
        content_type = response.headers.get('Content-Type') or ''
        if 'json' in content_type and raw_text:
            payload = json.loads(raw_text)
        else:
            payload = raw_text
        return response.status, payload, response.headers, raw_text

    def login(self, email, password):
        status, payload, headers, _raw = self.request(
            'POST', '/api/pilot/login',
            body={'email': email, 'password': password})
        self.assertEqual(status, 200, payload)
        return headers['Set-Cookie'].split(';', 1)[0], payload['principal']

    def audit_get(self, cookie, query=''):
        status, payload, headers, raw = self.request(
            'GET', '/api/pilot/audit' + query, cookie=cookie)
        self.assertEqual(status, 200, (query, payload))
        self.assertNotIn('Set-Cookie', headers)
        return payload, raw

    def audit_state(self):
        state = {}
        for name, store, table in (
                ('pilot_audit', self.service.pilot_store, 'pilot_audit'),
                ('auth_audit', self.service.auth, 'auth_audit'),
                ('tenant_audit_log', self.service.tenant_audit,
                 'tenant_audit_log')):
            with store._lock:
                cursor = store._db.execute(
                    f'SELECT * FROM "{table}" ORDER BY id ASC')
                columns = [description[0] for description in cursor.description]
                rows = [tuple(row) for row in cursor.fetchall()]
            state[name] = {'columns': columns, 'rows': rows}
        pilot_chain = self.service.pilot_store.verify_audit_chain()
        auth_chain = self.service.auth.verify_audit_chain()
        tenant_chain = self.service.tenant_audit.verify_chain()
        self.assertTrue(pilot_chain['ok'], pilot_chain)
        self.assertTrue(auth_chain['ok'], auth_chain)
        self.assertTrue(tenant_chain['ok'], tenant_chain)
        return state

    def assert_safe_text(self, text, *, extra=()):
        for marker in (
                PASSWORD_A, PASSWORD_B, PASSWORD_SENTINEL, TOKEN_SENTINEL,
                COOKIE_SENTINEL, CSRF_SENTINEL, PII_EMAIL_SENTINEL,
                PII_PHONE_SENTINEL, PII_URL_SENTINEL, TAMPER_MARKER,
                self.token_a, self.token_b, self.service.csrf, TOKEN,
                'session_cookie', 'atlasiq_pilot_session',
                *STACK_MARKERS, *extra):
            self.assertNotIn(marker, text)

    def foreign_markers_for_a(self):
        return (EMAIL_B, self.tenant_b, SITE_B, PASSWORD_B, self.token_b)

    def foreign_markers_for_b(self):
        return (EMAIL_A, self.tenant_a, SITE_A, PASSWORD_A, self.token_a)

    def write_session_file(self, name, token, principal):
        path = self.root / name
        path.write_text(json.dumps({
            'base_url': self.base,
            'cookie_name': 'atlasiq_pilot_session',
            'session_cookie': token,
            'principal': principal,
        }), encoding='utf-8')
        path.chmod(0o600)
        return path

    def cli_env(self, session_path):
        env = {
            'HOME': str(self.root),
            'LANG': 'C.UTF-8',
            'PYTHONDONTWRITEBYTECODE': '1',
            'OPENAI_API_KEY': '',
            'OPENAI_MODEL': '',
            'NO_PROXY': '*',
            'no_proxy': '*',
            'ATLASIQ_URL': self.base,
            'ATLASIQ_SESSION_FILE': str(session_path),
        }
        if os.environ.get('TMPDIR'):
            env['TMPDIR'] = os.environ['TMPDIR']
        return env

    def run_cli(self, *args, session_path):
        return subprocess.run(
            [sys.executable, str(CLI_SCRIPT), *args],
            text=True, capture_output=True,
            env=self.cli_env(session_path), cwd=str(ROOT), timeout=45)

    def run_module(self, module, *args):
        env = {
            'HOME': str(self.root),
            'LANG': 'C.UTF-8',
            'PYTHONDONTWRITEBYTECODE': '1',
            'OPENAI_API_KEY': '',
            'OPENAI_MODEL': '',
            'NO_PROXY': '*',
            'no_proxy': '*',
        }
        if os.environ.get('TMPDIR'):
            env['TMPDIR'] = os.environ['TMPDIR']
        return subprocess.run(
            [sys.executable, '-m', module, *args],
            text=True, capture_output=True, env=env,
            cwd=str(ROOT), timeout=45)

    def seed_reading(self, cookie, site_id, *,
                     measured_at='2024-01-01T00:00:00+00:00', level=180000):
        status, payload, _headers, _raw = self.request(
            'POST', '/api/pilot/readings', cookie=cookie,
            body=reading(site_id, measured_at=measured_at, level=level))
        self.assertEqual(status, 201, payload)
        return payload

    def test_exposed_http_and_cli_surfaces_reject_edit_delete_attempts(self):
        self.seed_reading(self.cookie_a, SITE_A)
        self.seed_reading(self.cookie_b, SITE_B, level=280000)
        baseline = self.audit_state()
        baseline_a, baseline_a_raw = self.audit_get(self.cookie_a, '?limit=500')

        # OpenAPI declares only the read-only GET audit operation and no
        # audit write/update/delete/redact/purge route.
        spec = json.loads(OPENAPI_PATH.read_text(encoding='utf-8'))
        audit_ops = []
        http_methods = {'get', 'post', 'put', 'patch', 'delete', 'head', 'options'}
        for path, item in spec['paths'].items():
            if 'audit' not in path.lower():
                continue
            for method, operation in item.items():
                if method.lower() in http_methods and isinstance(operation, dict):
                    audit_ops.append((method.lower(), path))
        self.assertEqual(audit_ops, [('get', '/api/pilot/audit')])

        body = {
            'action': 'tampered', 'actor': EMAIL_B,
            'tenant_id': self.tenant_b, 'confirm': 'delete',
            'detail': TAMPER_MARKER, 'id': 1, 'delete_all': True,
            'site_id': SITE_B, 'email': EMAIL_B,
            'password': PASSWORD_SENTINEL, 'token': TOKEN_SENTINEL,
            'cookie': COOKIE_SENTINEL, 'csrf': CSRF_SENTINEL,
        }
        http_cases = (
            ('POST', '/api/pilot/audit', 404, 'Not found'),
            ('POST', '/api/pilot/audit/1', 404, 'Not found'),
            ('POST', '/api/pilot/audit/export', 404, 'Not found'),
            ('POST', '/api/pilot/audit/purge', 404, 'Not found'),
            ('POST', '/api/pilot/audit/redact', 404, 'Not found'),
            ('POST', '/api/pilot/audit/delete', 404, 'Not found'),
            ('POST', '/api/pilot/audit-integrity', 404, 'Not found'),
            ('POST', '/api/pilot/auth-audit', 404, 'Not found'),
            ('POST', '/api/pilot/audit?integrity=1', 404, 'Not found'),
            ('POST', '/api/pilot/tenant-audit', 404, 'Not found'),
            ('DELETE', '/api/pilot/audit', 404, 'Not found'),
            ('DELETE', '/api/pilot/audit/1', 404, 'Not found'),
            ('DELETE', '/api/pilot/audit/export', 404, 'Not found'),
            ('DELETE', '/api/pilot/audit/purge', 404, 'Not found'),
            ('DELETE', '/api/pilot/audit/redact', 404, 'Not found'),
            ('DELETE', '/api/pilot/tenants/' + self.tenant_a, 404, 'Not found'),
            ('PUT', '/api/pilot/audit', 405, 'Method not allowed'),
            ('PATCH', '/api/pilot/audit', 405, 'Method not allowed'),
            ('PUT', '/api/pilot/audit/1', 501, 'Method not allowed'),
            ('PATCH', '/api/pilot/audit/1', 501, 'Method not allowed'),
            ('PUT', '/api/pilot/audit/export', 501, 'Method not allowed'),
            ('PATCH', '/api/pilot/audit/export.csv', 501, 'Method not allowed'),
            ('OPTIONS', '/api/pilot/audit', 405, 'Method not allowed'),
        )
        for method, path, expected_status, expected_error in http_cases:
            with self.subTest(method=method, path=path):
                status, payload, headers, raw_text = self.request(
                    method, path, cookie=self.cookie_a, body=body)
                self.assertEqual(status, expected_status, (method, path, payload))
                self.assertIsInstance(payload, dict)
                self.assertEqual(payload.get('error'), expected_error)
                self.assertEqual(set(payload), {'error', 'request_id'})
                self.assertNotIn('Set-Cookie', headers)
                # Allow only on the known-route 405; 404/501 carry none.
                self.assertEqual(headers.get('Allow'),
                                 'GET' if expected_status == 405 else None)
                self.assertNotIn('items', payload)
                self.assertNotIn('auth_entries', payload)
                self.assert_safe_text(
                    raw_text, extra=self.foreign_markers_for_a())
                self.assertEqual(self.audit_state(), baseline)

        # Auth/Origin/CSRF gating also blocks mutation attempts with fixed
        # secret-free errors and no audit state change.
        for method, expected_status, expected_error, cookie, origin, csrf in (
                ('POST', 401, 'Sign in with a pilot account to continue.',
                 '', True, True),
                ('DELETE', 401, 'Sign in with a pilot account to continue.',
                 '', True, True),
                ('POST', 403, 'Same-origin authorization required. Reload the page.',
                 self.cookie_a, True, False),
                ('POST', 403, 'Same-origin authorization required. Reload the page.',
                 self.cookie_a, False, True),
                ('DELETE', 403, 'Same-origin authorization required. Reload the page.',
                 self.cookie_a, True, False),
                ('DELETE', 403, 'Same-origin authorization required. Reload the page.',
                 self.cookie_a, False, True)):
            with self.subTest(gate=method, status=expected_status, origin=origin,
                              csrf=csrf):
                status, payload, headers, raw_text = self.request(
                    method, '/api/pilot/audit', cookie=cookie, body=body,
                    origin=origin, csrf=csrf)
                self.assertEqual(status, expected_status, payload)
                self.assertEqual(payload.get('error'), expected_error)
                self.assertEqual(set(payload), {'error', 'request_id'})
                self.assertNotIn('Set-Cookie', headers)
                self.assert_safe_text(
                    raw_text, extra=self.foreign_markers_for_a())
                self.assertEqual(self.audit_state(), baseline)

        # Read GET with tampering query parameters stays own-tenant, byte-stable
        # and read-only; invalid pagination/integrity flags fail closed 422.
        tampered, tampered_raw = self.audit_get(
            self.cookie_a,
            f'?tenant_id={self.tenant_b}&actor={EMAIL_B}&action=data_deletion'
            f'&site_id={SITE_B}&id=1&delete=1&purge=1&limit=500')
        self.assertEqual(tampered, baseline_a)
        self.assert_safe_text(tampered_raw)
        self.assert_safe_text(
            tampered_raw, extra=self.foreign_markers_for_a())
        for query in ('?limit=0', '?limit=501', '?offset=-1', '?integrity=0',
                      '?integrity=true&verify=1'):
            with self.subTest(query=query):
                status, payload, headers, raw_text = self.request(
                    'GET', '/api/pilot/audit' + query, cookie=self.cookie_a)
                self.assertEqual(status, 422, (query, payload))
                self.assertEqual(set(payload), {'error', 'request_id'})
                self.assertNotIn('Set-Cookie', headers)
                self.assert_safe_text(
                    raw_text, extra=self.foreign_markers_for_a())
                self.assertEqual(self.audit_state(), baseline)
        integrity, integrity_raw = self.audit_get(
            self.cookie_a, '?integrity=1&limit=500')
        self.assertEqual(integrity['items'], baseline_a['items'])
        self.assertEqual(integrity['auth_entries'], baseline_a['auth_entries'])
        self.assertIs(integrity['integrity']['ok'], True)
        self.assertIs(integrity['stored_chain_ok'], True)
        self.assertEqual(set(integrity['stored_chains']),
                         {'pilot_audit', 'tenant_audit', 'auth_audit'})
        self.assertTrue(all(integrity['stored_chains'].values()))
        self.assert_safe_text(integrity_raw)
        self.assert_safe_text(integrity_raw, extra=self.foreign_markers_for_a())
        self.assertEqual(self.audit_state(), baseline)

        # Unsupported CLI audit write/delete/redact/purge attempts fail locally
        # exit 2 with no HTTP request, no state change and no secret echo.
        session_a = self.write_session_file(
            'a570-session-a.json', self.token_a, self.principal_a)
        session_bytes = session_a.read_bytes()
        cli_cases = (
            ('audit', 'delete', '--json'),
            ('audit', 'purge', '--json'),
            ('audit', 'redact', '--json'),
            ('audit', 'modify', '--json'),
            ('audit', 'export', '--json'),
            ('audit', '--delete', '--json'),
            ('audit', '--redact', '--json'),
            ('audit', '--purge', '--json'),
            ('delete', 'audit', '--json'),
            ('delete', 'site', '--json'),
            ('audit', f'--tenant-id={self.tenant_b}', '--json'),
        )
        for args in cli_cases:
            with self.subTest(cli_args=args):
                self.paths.clear()
                result = self.run_cli(*args, session_path=session_a)
                self.assertEqual(result.returncode, 2, (args, result.stderr))
                self.assertEqual(self.paths, [])
                self.assert_safe_text(result.stdout + result.stderr)
                self.assert_safe_text(
                    result.stdout + result.stderr,
                    extra=self.foreign_markers_for_a())
                self.assertEqual(self.audit_state(), baseline)
                self.assertEqual(session_a.read_bytes(), session_bytes)

        # Account/tenant provisioning CLIs expose no audit write/delete verb.
        for module in ('corridor_lifeline.pilot_admin',
                       'corridor_lifeline.pilot_tenant_provisioning'):
            with self.subTest(module=module):
                help_result = self.run_module(module, '--help')
                self.assertEqual(help_result.returncode, 0, help_result.stderr)
                self.assertNotIn('audit', help_result.stdout.lower())
                attempt = self.run_module(
                    module, '--data-dir', str(self.root),
                    'audit', 'delete', '--json')
                self.assertNotEqual(attempt.returncode, 0)
                self.assert_safe_text(attempt.stdout + attempt.stderr)
                self.assertEqual(self.audit_state(), baseline)

    def test_valid_mutating_surfaces_only_append_and_preserve_prior_audit_rows(self):
        baseline = self.audit_state()

        def assert_append_only(before, after, *expected_actions):
            self.assertEqual(before['auth_audit']['columns'],
                             after['auth_audit']['columns'])
            self.assertEqual(before['auth_audit']['rows'],
                             after['auth_audit']['rows'])
            self.assertEqual(before['tenant_audit_log']['columns'],
                             after['tenant_audit_log']['columns'])
            for table in ('pilot_audit', 'auth_audit', 'tenant_audit_log'):
                self.assertEqual(before[table]['columns'],
                                 after[table]['columns'])
                before_rows = before[table]['rows']
                after_rows = after[table]['rows']
                self.assertEqual(after_rows[:len(before_rows)], before_rows)
                old_ids = [row[0] for row in before_rows]
                new_ids = [row[0] for row in after_rows[len(before_rows):]]
                if old_ids:
                    self.assertTrue(all(i > max(old_ids) for i in new_ids))
                    self.assertEqual(
                        new_ids,
                        list(range(max(old_ids) + 1, max(old_ids) + 1 + len(new_ids))))
                self.assertEqual(after_rows, sorted(
                    after_rows, key=lambda row: row[0]))
            if expected_actions:
                columns = after['pilot_audit']['columns']
                action_index = columns.index('action')
                tenant_index = columns.index('tenant_id')
                new_rows = after['pilot_audit']['rows'][
                    len(before['pilot_audit']['rows']):]
                self.assertEqual(
                    [row[action_index] for row in new_rows],
                    list(expected_actions))
                self.assertTrue(all(row[tenant_index] == self.tenant_a
                                    for row in new_rows))

        # Valid manual reading append: adds exactly one reading_manual row.
        self.seed_reading(self.cookie_a, SITE_A)
        after_manual = self.audit_state()
        self.assertEqual(len(after_manual['pilot_audit']['rows']),
                         len(baseline['pilot_audit']['rows']) + 1)
        assert_append_only(baseline, after_manual, 'reading_manual')

        # Valid CSV import append: adds one reading_csv_import row.
        csv_text = (
            CSV_HEADER + '\n' +
            f'{SITE_A_CSV},2024-01-01T01:00:00+00:00,500000,190000,4200,50000,,,\n'
        )
        status, payload, _headers, _raw = self.request(
            'POST', '/api/pilot/readings/import',
            cookie=self.cookie_a, raw=csv_text.encode('utf-8'),
            extra_headers={'Content-Type': 'text/csv; charset=utf-8'})
        self.assertIn(status, (200, 201), payload)
        after_import = self.audit_state()
        assert_append_only(after_manual, after_import, 'reading_csv_import')

        # CSV export append: adds one data_export_all row; output leaks nothing.
        status, payload, headers, raw_text = self.request(
            'GET', '/api/pilot/export.csv', cookie=self.cookie_a)
        self.assertEqual(status, 200, raw_text[:200])
        self.assertIn('text/csv', headers.get('Content-Type', ''))
        self.assert_safe_text(raw_text)
        self.assert_safe_text(raw_text, extra=self.foreign_markers_for_a())
        after_export = self.audit_state()
        assert_append_only(after_import, after_export, 'data_export_all')

        # Exposed site-reading DELETE appends data_deletion and leaves all
        # earlier reading/import/export audit rows and B rows byte-identical.
        state_before_delete = self.audit_state()
        status, payload, headers, raw_text = self.request(
            'DELETE', f'/api/pilot/sites/{SITE_A}/readings',
            cookie=self.cookie_a, body={'confirm': SITE_A})
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload.get('status'), 'deleted')
        self.assertEqual(payload.get('deleted_count'), 1)
        self.assertNotIn('Set-Cookie', headers)
        self.assert_safe_text(raw_text, extra=self.foreign_markers_for_a())
        after_delete = self.audit_state()
        assert_append_only(state_before_delete, after_delete, 'data_deletion')
        self.assertEqual(
            after_delete['pilot_audit']['rows'][
                :len(after_export['pilot_audit']['rows'])],
            after_export['pilot_audit']['rows'])

        # Rejected reading appends only reading_rejected; no prior row changes.
        status, payload, _headers, raw_text = self.request(
            'POST', '/api/pilot/readings', cookie=self.cookie_a,
            body=reading(SITE_A, level=-1))
        self.assertEqual(status, 422, payload)
        self.assert_safe_text(raw_text, extra=self.foreign_markers_for_a())
        after_rejected = self.audit_state()
        assert_append_only(after_delete, after_rejected, 'reading_rejected')

        # Repeating deletion of now-empty site appends no audit row and leaves
        # prior rows/hash chains/foreign tenant data unchanged.
        status, payload, _headers, _raw = self.request(
            'DELETE', f'/api/pilot/sites/{SITE_A}/readings',
            cookie=self.cookie_a, body={'confirm': SITE_A})
        self.assertEqual(status, 404, payload)
        self.assertEqual(payload.get('error'),
                         'No ingested readings for this site')
        after_repeat = self.audit_state()
        self.assertEqual(after_repeat, after_rejected)

        # API audit output is a serialized copy: mutating returned rows does
        # not change server state or repeated reads.
        payload_a, raw_a = self.audit_get(self.cookie_a, '?limit=500')
        tampered_copy = copy.deepcopy(payload_a)
        tampered_copy['items'][0]['action'] = 'forged'
        tampered_copy['items'][0]['detail'] = {'forged': TAMPER_MARKER}
        tampered_copy['items'].append({'id': 999, 'action': 'forged'})
        tampered_copy['auth_entries'][0]['event'] = 'forged_event'
        payload_a2, raw_a2 = self.audit_get(self.cookie_a, '?limit=500')
        self.assertEqual(payload_a2, payload_a)
        self.assertEqual(raw_a2, raw_a)
        self.assertEqual(self.audit_state(), after_repeat)
        self.assert_safe_text(raw_a, extra=self.foreign_markers_for_a())

        # Failed login and rejected input with synthetic secret/PII sentinels
        # never leak into responses, API output or audit rows.
        status, _payload, headers, raw_text = self.request(
            'POST', '/api/pilot/login',
            body={'email': EMAIL_A, 'password': PASSWORD_SENTINEL})
        self.assertEqual(status, 401)
        self.assertNotIn('Set-Cookie', headers)
        self.assert_safe_text(raw_text)
        status, _payload, _headers, raw_text = self.request(
            'POST', '/api/pilot/readings', cookie=self.cookie_a,
            body=reading(PII_EMAIL_SENTINEL, level=-1))
        self.assertEqual(status, 422)
        self.assert_safe_text(raw_text)
        after_secret = self.audit_state()
        for table in ('pilot_audit', 'auth_audit', 'tenant_audit_log'):
            old = after_repeat[table]
            new = after_secret[table]
            self.assertEqual(new['columns'], old['columns'])
            self.assertEqual(new['rows'][:len(old['rows'])], old['rows'])
        self.assert_safe_text(
            json.dumps(after_secret, sort_keys=True, default=str))
        payload_a, raw_a = self.audit_get(
            self.cookie_a, '?limit=500&integrity=1')
        self.assert_safe_text(raw_a)
        self.assert_safe_text(raw_a, extra=self.foreign_markers_for_a())
        self.assertIs(payload_a['stored_chain_ok'], True)
        self.assertIs(payload_a['integrity']['ok'], True)
        self.assertTrue(payload_a['items'])
        self.assertEqual(
            [item['id'] for item in payload_a['items']],
            sorted((item['id'] for item in payload_a['items']), reverse=True))
        self.assertEqual(
            [item['at'] for item in payload_a['items']],
            sorted((item['at'] for item in payload_a['items']), reverse=True))
        self.assertTrue(payload_a['auth_entries'])
        self.assertEqual(
            [entry['at'] for entry in payload_a['auth_entries']],
            sorted((entry['at'] for entry in payload_a['auth_entries']),
                   reverse=True))
        self.assertEqual(payload_a['auth_entries'],
                         self.service.auth.audit_for_tenant(self.tenant_a, 100))
        self.assertEqual(self.audit_state(), after_secret)

    def test_cross_tenant_audit_reads_are_denied_and_isolated_over_http_and_cli(self):
        self.seed_reading(self.cookie_a, SITE_A)
        self.seed_reading(self.cookie_b, SITE_B, level=280000)
        status, payload, _headers, _raw = self.request(
            'GET', '/api/pilot/export.csv', cookie=self.cookie_a)
        self.assertEqual(status, 200, payload)
        baseline = self.audit_state()

        payload_a, raw_a = self.audit_get(self.cookie_a, '?limit=500')
        self.assertTrue(payload_a['items'])
        self.assertTrue(payload_a['auth_entries'])
        self.assertTrue(all(item['tenant_id'] == self.tenant_a
                            for item in payload_a['items']))
        self.assertTrue(all(entry['tenant_id'] == self.tenant_a
                            for entry in payload_a['auth_entries']))
        self.assertEqual(
            [item['id'] for item in payload_a['items']],
            sorted((item['id'] for item in payload_a['items']), reverse=True))
        self.assertEqual(payload_a['auth_entries'],
                         self.service.auth.audit_for_tenant(self.tenant_a, 100))
        actions_a = {item['action'] for item in payload_a['items']}
        self.assertTrue({'reading_manual', 'data_export_all'} <= actions_a)
        self.assert_safe_text(raw_a, extra=self.foreign_markers_for_a())
        for marker in self.foreign_markers_for_a():
            self.assertNotIn(marker, raw_a)

        payload_b, raw_b = self.audit_get(self.cookie_b, '?limit=500')
        self.assertTrue(payload_b['items'])
        self.assertTrue(payload_b['auth_entries'])
        self.assertTrue(all(item['tenant_id'] == self.tenant_b
                            for item in payload_b['items']))
        self.assertTrue(all(entry['tenant_id'] == self.tenant_b
                            for entry in payload_b['auth_entries']))
        self.assertEqual(payload_b['auth_entries'],
                         self.service.auth.audit_for_tenant(self.tenant_b, 100))
        self.assertEqual({item['action'] for item in payload_b['items']},
                         {'reading_manual'})
        self.assert_safe_text(raw_b, extra=self.foreign_markers_for_b())
        for marker in self.foreign_markers_for_b():
            self.assertNotIn(marker, raw_b)

        # Cross-tenant query tampering is ignored; no foreign rows or markers.
        tampered_a, tampered_a_raw = self.audit_get(
            self.cookie_a,
            f'?tenant_id={self.tenant_b}&actor={EMAIL_B}&action=data_deletion'
            f'&site_id={SITE_B}&limit=500')
        self.assertEqual(tampered_a, payload_a)
        self.assertEqual(tampered_a_raw, raw_a)
        tampered_b, tampered_b_raw = self.audit_get(
            self.cookie_b,
            f'?tenant_id={self.tenant_a}&actor={EMAIL_A}&action=data_export_all'
            f'&site_id={SITE_A}&limit=500')
        self.assertEqual(tampered_b, payload_b)
        self.assertEqual(tampered_b_raw, raw_b)

        # Unauthenticated and shared-demo cookie reads are denied generically
        # without rows, cookies or foreign/synthetic secret markers.
        for cookie, origin, csrf, label in (
                ('', False, False, 'no-cookie'),
                ('', True, True, 'no-cookie-headers')):
            with self.subTest(case=label):
                status, denied, headers, raw = self.request(
                    'GET', '/api/pilot/audit', cookie=cookie,
                    origin=origin, csrf=csrf)
                self.assertEqual(status, 401, denied)
                self.assertEqual(denied.get('error'),
                                 'Sign in with a pilot account to continue.')
                self.assertEqual(set(denied), {'error', 'request_id'})
                self.assertNotIn('Set-Cookie', headers)
                self.assertNotIn('items', denied)
                self.assertNotIn('auth_entries', denied)
                self.assert_safe_text(raw)
                self.assert_safe_text(
                    raw, extra=self.foreign_markers_for_b())
                self.assertEqual(self.audit_state(), baseline)
        status, shared_login, headers, _raw = self.request(
            'POST', '/api/login', body={'token': TOKEN})
        self.assertEqual(status, 200, shared_login)
        shared_cookie = headers['Set-Cookie'].split(';', 1)[0]
        status, denied, headers, raw = self.request(
            'GET', '/api/pilot/audit', cookie=shared_cookie)
        self.assertEqual(status, 401, denied)
        self.assertEqual(denied.get('error'),
                         'Sign in with a pilot account to continue.')
        self.assertNotIn('Set-Cookie', headers)
        self.assert_safe_text(raw)
        self.assertEqual(self.audit_state(), baseline)

        # Cross-tenant deletion attempt by A against B's site is a generic 404
        # with no B rows/markers leaked and B's audits/readings untouched.
        status, denied, headers, raw = self.request(
            'DELETE', f'/api/pilot/sites/{SITE_B}/readings',
            cookie=self.cookie_a, body={'confirm': SITE_B})
        self.assertEqual(status, 404, denied)
        self.assertEqual(denied.get('error'),
                         'No ingested readings for this site')
        self.assertNotIn('Set-Cookie', headers)
        self.assert_safe_text(raw, extra=self.foreign_markers_for_a())
        self.assertEqual(self.audit_state(), baseline)
        status, readings_b, _headers, raw_b_readings = self.request(
            'GET', f'/api/pilot/readings?site_id={SITE_B}&limit=500',
            cookie=self.cookie_b)
        self.assertEqual(status, 200, readings_b)
        self.assertEqual(readings_b.get('count'), 1)
        self.assert_safe_text(raw_b_readings, extra=self.foreign_markers_for_b())

        # CLI audit reads are scoped to the session tenant only, read-only,
        # and no cross-tenant flag/option exists.
        session_a = self.write_session_file(
            'a570-session-a-cli.json', self.token_a, self.principal_a)
        session_b = self.write_session_file(
            'a570-session-b-cli.json', self.token_b, self.principal_b)
        self.paths.clear()
        result_a = self.run_cli(
            'audit', '--limit', '500', '--json', session_path=session_a)
        self.assertEqual(result_a.returncode, 0, result_a.stderr)
        self.assertEqual(result_a.stderr, '')
        self.assertEqual(self.paths, [('GET', '/api/pilot/audit?limit=500')])
        self.assertEqual(json.loads(result_a.stdout.strip()), payload_a)
        self.assert_safe_text(result_a.stdout + result_a.stderr)
        for marker in self.foreign_markers_for_a():
            self.assertNotIn(marker, result_a.stdout)
        self.assertNotIn('prev_hash', result_a.stdout)
        self.assertNotIn('entry_hash', result_a.stdout)
        self.assertEqual(self.audit_state(), baseline)

        self.paths.clear()
        result_b = self.run_cli(
            'audit', '--limit', '500', '--json', session_path=session_b)
        self.assertEqual(result_b.returncode, 0, result_b.stderr)
        self.assertEqual(result_b.stderr, '')
        self.assertEqual(self.paths, [('GET', '/api/pilot/audit?limit=500')])
        self.assertEqual(json.loads(result_b.stdout.strip()), payload_b)
        self.assert_safe_text(result_b.stdout + result_b.stderr)
        for marker in self.foreign_markers_for_b():
            self.assertNotIn(marker, result_b.stdout)
        self.assertEqual(self.audit_state(), baseline)

        for args in (('audit', f'--tenant-id={self.tenant_b}', '--json'),
                     ('audit', '--limit', '501', '--json'),
                     ('audit', '--offset', '-1', '--json')):
            with self.subTest(cross_cli=args):
                self.paths.clear()
                result = self.run_cli(*args, session_path=session_a)
                self.assertEqual(result.returncode, 2, (args, result.stderr))
                self.assertEqual(self.paths, [])
                self.assert_safe_text(result.stdout + result.stderr)
                self.assertEqual(self.audit_state(), baseline)


class AuditStoreOrderingSecretsGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a570-direct-')
        self.root = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def test_audit_ordering_timestamps_secret_redaction_and_no_secrets(self):
        # Deterministic pilot audit timestamps: manual appends with injected
        # monotonic clock, plus sanitisation of secret/PII detail fields.
        direct = self.root / 'direct'
        direct.mkdir(mode=0o700)
        pilot = PilotStore(str(direct / 'pilot-direct.sqlite3'))
        self.addCleanup(pilot.close)
        stamps = [
            '2026-12-23T00:00:01.000001+00:00',
            '2026-12-23T00:00:02.000002+00:00',
            '2026-12-23T00:00:03.000003+00:00',
        ]
        from unittest import mock
        with mock.patch('corridor_lifeline.pilot_data._stamp',
                        side_effect=stamps):
            pilot.add_audit('tenant-a570-a', 'synthetic-operator', 'action_one',
                            detail={'safe': 'one'})
            pilot.add_audit('tenant-a570-a', 'synthetic-operator', 'action_two',
                            detail={'safe': 'two', 'password': PASSWORD_SENTINEL,
                                    'token': TOKEN_SENTINEL,
                                    'cookie': COOKIE_SENTINEL,
                                    'csrf': CSRF_SENTINEL})
            pilot.add_audit('tenant-a570-a', 'synthetic-operator', 'action_three',
                            detail={
                                'safe': 'three',
                                'email': PII_EMAIL_SENTINEL,
                                'phone': PII_PHONE_SENTINEL,
                                'contact': PII_URL_SENTINEL,
                                'nested': {'token': TOKEN_SENTINEL,
                                           'safe_nested': 'kept'},
                                'note': (f'password={PASSWORD_SENTINEL}; '
                                         f'{PII_EMAIL_SENTINEL}'),
                            })
        columns, raw_rows = table_rows(pilot, 'pilot_audit')
        self.assertEqual([row['id'] for row in raw_rows], [1, 2, 3])
        self.assertEqual([row['at'] for row in raw_rows], stamps)
        self.assertEqual(
            [row['at'] for row in raw_rows],
            sorted(row['at'] for row in raw_rows))
        self.assertEqual([row['action'] for row in raw_rows],
                         ['action_one', 'action_two', 'action_three'])
        listed = pilot.list_audit('tenant-a570-a', limit=500)
        self.assertEqual([row['id'] for row in listed], [3, 2, 1])
        self.assertEqual([row['at'] for row in listed], list(reversed(stamps)))
        self.assertEqual([row['at'] for row in listed],
                         sorted((row['at'] for row in listed), reverse=True))
        details = {row['action']: row['detail'] for row in listed}
        self.assertEqual(details['action_one']['safe'], 'one')
        for key in ('password', 'token', 'cookie', 'csrf'):
            self.assertEqual(details['action_two'][key], '[REDACTED]')
        for key in ('email', 'phone', 'contact', 'note'):
            self.assertEqual(details['action_three'][key], '[REDACTED]')
        self.assertEqual(details['action_three']['nested'],
                         {'token': '[REDACTED]', 'safe_nested': 'kept'})
        self.assertTrue(pilot.verify_audit_chain()['ok'])
        raw_blob = json.dumps(raw_rows, sort_keys=True, default=str)
        listed_blob = json.dumps(listed, sort_keys=True, default=str)
        file_blob = (direct / 'pilot-direct.sqlite3').read_bytes().decode('latin-1')
        for blob in (raw_blob, listed_blob, file_blob):
            for marker in SECRET_MARKERS + STACK_MARKERS:
                self.assertNotIn(marker, blob)
        self.assertEqual(pilot.list_audit('tenant-a570-b', limit=500), [])

        # Deterministic auth audit timestamps and no raw credentials/PII in
        # auth_audit rows or password plaintext in the SQLite file.
        auth_clock = SequenceClock(1_800_100_000.0, 2.0)
        auth = TenantAuthStore(str(direct / 'auth-direct.sqlite3'),
                               iterations=1000, now=auth_clock)
        self.addCleanup(auth.close)
        direct_email = 'a570.direct@example.invalid'
        direct_password = 'Synthetic-A570-Direct-Password-1'
        tenant = auth.create_tenant('Synthetic A570 Direct')
        auth.create_user(tenant, direct_email, direct_password, 'admin')
        token, principal = auth.authenticate(direct_email, direct_password)
        self.assertTrue(token)
        self.assertEqual(principal['tenant_id'], tenant)
        for _ in range(2):
            with self.assertRaises(AuthError):
                auth.authenticate(direct_email, PASSWORD_SENTINEL)
        with self.assertRaises(AuthError):
            auth.authenticate(PII_EMAIL_SENTINEL, PASSWORD_SENTINEL)
        columns, auth_rows = table_rows(auth, 'auth_audit')
        ids = [row['id'] for row in auth_rows]
        self.assertEqual(ids, list(range(1, len(ids) + 1)))
        timestamps = [row['at'] for row in auth_rows]
        self.assertTrue(all(isinstance(value, (int, float))
                            for value in timestamps))
        self.assertEqual(timestamps, sorted(timestamps))
        self.assertGreater(len(set(timestamps)), 1)
        self.assertTrue(auth.verify_audit_chain()['ok'])
        auth_list = auth.audit_for_tenant(tenant, 500)
        own_auth_rows = [row for row in auth_rows
                         if row['tenant_id'] == tenant]
        self.assertEqual([row['event'] for row in auth_list],
                         [row['event'] for row in reversed(own_auth_rows)])
        self.assertEqual(len(auth_rows), len(own_auth_rows) + 1)
        self.assertTrue(any(row['tenant_id'] is None for row in auth_rows))
        auth_times = [row['at'] for row in auth_list]
        self.assertEqual(auth_times, sorted(auth_times, reverse=True))
        self.assertTrue(all(row['tenant_id'] == tenant for row in auth_list))
        self.assertEqual(auth.audit_for_tenant('tenant-a570-other', 500), [])
        auth_blob = json.dumps(auth_rows, sort_keys=True, default=str)
        auth_list_blob = json.dumps(auth_list, sort_keys=True, default=str)
        auth_file_blob = (direct / 'auth-direct.sqlite3').read_bytes().decode(
            'latin-1')
        for marker in (*SECRET_MARKERS, PASSWORD_SENTINEL, direct_email,
                       direct_password, *STACK_MARKERS):
            self.assertNotIn(marker, auth_blob)
            self.assertNotIn(marker, auth_list_blob)
        for marker in (PASSWORD_SENTINEL, direct_password, *STACK_MARKERS):
            self.assertNotIn(marker, auth_file_blob)



if __name__ == '__main__':
    unittest.main()
