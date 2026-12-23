"""A190 focused proof: pilot audit-log immutability and documented audit lifecycle.

Audit first — existing coverage cited (not duplicated):
- Pilot audit rows live in ``pilot_audit`` with local SHA-256 hash chain
  (``corridor_lifeline/pilot_data.py:139-197,387-406``); account audit rows
  live in ``auth_audit`` (``corridor_lifeline/tenant_auth.py:207-268``).
  ``PilotStore.list_audit`` ``pilot_data.py:502-515`` and
  ``TenantAuthStore.audit_for_tenant`` ``tenant_auth.py:557-566`` are
  read-only tenant-scoped queries; the only audit read/export surface is
  ``GET /api/pilot/audit`` (``mining_server.py:844-848,1110-1159``), with
  CLI ``scripts/atlasiq audit`` ``:817-832``. No audit write, update, delete,
  purge, redaction, tenant-deletion or audit-file export route/command exists:
  HTTP ``_handle_post`` known pilot mutation routing ``mining_server.py:
  1340-1493`` only login/logout/readings/import; ``do_DELETE`` ``:1573-1646``
  only ``/api/pilot/sites/{site}/readings``; unsupported methods hit
  ``send_error`` ``:972-1000`` generic fixed errors. ``COMMANDS``/parser
  ``scripts/atlasiq:848-933`` expose read-only commands only; ``pilot_admin``
  ``corridor_lifeline/pilot_admin.py:43-96`` exposes only tenant/user creation
  and reset/disable/enable (no delete/closure/purge).
- Existing tamper coverage A56 ``tests/test_pilot_audit_chain_tamper.py:
  63-196`` and A27 ``tests/test_a27_security_p2_hardening.py:693-728`` proves
  direct SQLite UPDATE/DELETE/reorder is detected by hash-chain verification
  without leaking values; A179 ``tests/test_pilot_audit_export_isolation.py:
  227-695`` proves own-tenant audit GET completeness/pagination up to 507 rows,
  fixed latest-100 auth entries, mixed action/auth export, read GET appends no
  rows, both chains stay ok, no secret/raw-value leak, and cross-tenant audit
  export isolation; A183 ``tests/test_pilot_cli_audit_export_flags.py:
  268-477`` proves CLI audit export pagination/empty pages and unsupported
  audit/export flags; A167 ``tests/test_pilot_tenant_export_isolation.py:
  220-456`` proves CSV export/deletion audit retention and same-named tenant
  export isolation; A186 ``tests/test_pilot_tenant_deletion_cascade.py:
  214-828`` proves delivery-bearing site deletion cascade, repeat deletion
  no-audit honesty, retained reading/auth audit evidence and tenant isolation;
  A72 ``tests/test_pilot_readings_deletion_proof.py:27-115`` proves deletion
  response/audit/DB contains no token/CSRF/password/hash material; A120
  ``tests/test_pilot_cli_tenant_isolation.py:170-225`` and
  ``tests/test_auth_hardening.py:471-540`` prove cross-tenant CLI/HTTP audit
  read isolation; documented audit retention/deletion/export behaviour is in
  ``docs/pilot-api-wiring.md:154-164,175-188``,
  ``docs/agent-team/pilot-retention-export-deletion-checklist.md:68-96,
  108-162`` and ``docs/agent-team/pilot-data-lifecycle-offboarding.md:
  55-88,183-212,261-300`` (audit rows appended only; no audit purge/redaction/
  expiry/tenant deletion; site delete leaves prior audit snapshots and appends
  data_deletion; CSV export appends data_export_all; GET audit read-only).

Uncovered combined audit-immutability gaps covered here only, synthetic temp
SQLite/loopback HTTP + real CLI:
(1) no existing test attempts backend write/update/delete methods against
``/api/pilot/audit``, ``/api/pilot/audit/{id}``, audit export-like paths or
tenant-deletion paths to prove generic rejection with byte-stable
``pilot_audit``/``auth_audit`` rows, hashes and chain; nor mutates a returned
audit-export JSON copy to prove the server copy is independent;
(2) no real-CLI proof that write/delete/purge/redact/audit-export commands and
``pilot_admin`` delete/purge commands fail cleanly exit2 with zero requests/
state changes, while CLI audit output is a read-only copy;
(3) no combined post-deletion export proof that documented site-readings DELETE
leaves prior reading/export audit snapshots and auth_audit intact, appends one
data_deletion row, keeps captured CSV/audit JSON copies unchanged, retains no
tenant/audit purge route, and denies unauthenticated/shared-cookie and
cross-tenant audit access/mutation without foreign-row leakage.

Synthetic/local only; tests-only, no production changes unless a real defect
is proven failing-first; no frontend/UI, secrets, deployment, DNS, provider
calls, package installs or buyer contact.
"""
import copy
from datetime import datetime, timezone
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline.mining_server import MiningService

ROOT = Path(__file__).resolve().parents[1]
CLI_SCRIPT = ROOT / 'scripts' / 'atlasiq'
TOKEN = 'm' * 32
PASSWORD_A = 'synthetic-A190-pass-alpha'
PASSWORD_B = 'synthetic-A190-pass-beta'
EMAIL_A = 'a190-alpha@example.invalid'
EMAIL_B = 'a190-beta@example.invalid'
SITE_A = 'a190-alpha-site'
SITE_B = 'a190-beta-site'
STACK_MARKERS = ('Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError')


class PilotAuditImmutabilityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a190-')
        self.root = Path(self.tmp.name)
        self.service = MiningService(
            str(self.root), TOKEN, auth_iterations=1000)
        self.tenant_a = self.service.auth.create_tenant('A190 Synthetic Alpha')
        self.tenant_b = self.service.auth.create_tenant('A190 Synthetic Beta')
        self.service.auth.create_user(self.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        self.service.auth.create_user(self.tenant_b, EMAIL_B, PASSWORD_B, 'admin')
        self.paths = []
        outer = self
        base_handler = self.service.handler()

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
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.cookie_a, self.principal_a = self.login(EMAIL_A, PASSWORD_A)
        self.cookie_b, self.principal_b = self.login(EMAIL_B, PASSWORD_B)
        self.token_a = self.cookie_a.split('=', 1)[1]
        self.token_b = self.cookie_b.split('=', 1)[1]
        self.paths.clear()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.service.close()
        self.tmp.cleanup()

    def request(self, method, path, *, cookie='', body=None, origin=True, csrf=True):
        headers = {}
        if origin:
            headers['Origin'] = self.base
        if csrf:
            headers['X-AtlasIQ-Token'] = self.service.csrf
        if cookie:
            headers['Cookie'] = cookie
        data = None
        if body is not None:
            data = json.dumps(body).encode('utf-8')
            headers['Content-Type'] = 'application/json'
        req = Request(self.base + path, data=data, headers=headers, method=method)
        try:
            resp = urlopen(req, timeout=10)
        except HTTPError as exc:
            resp = exc
        raw = resp.read()
        ctype = resp.headers.get('Content-Type') or ''
        if 'json' in ctype and raw:
            parsed = json.loads(raw.decode('utf-8'))
        else:
            parsed = raw
        return resp.status, parsed, resp.headers, raw.decode('utf-8', 'replace')

    def login(self, email, password):
        status, payload, headers, _raw = self.request(
            'POST', '/api/pilot/login', body={'email': email, 'password': password})
        self.assertEqual(status, 200, payload)
        return headers['Set-Cookie'].split(';', 1)[0], payload['principal']

    def audit_get(self, cookie, query=''):
        return self.request('GET', '/api/pilot/audit' + query, cookie=cookie)

    def seed_reading(self, cookie, site_id, measured_at, level):
        status, payload, headers, _raw = self.request(
            'POST', '/api/pilot/readings', cookie=cookie, body={
                'site_id': site_id,
                'measured_at': measured_at,
                'tank_capacity_l': 500000,
                'fuel_level_l': level,
                'burn_lph': 4200,
                'reserve_l': 50000,
            })
        self.assertEqual(status, 201, payload)
        self.assertNotIn('Set-Cookie', headers)
        return payload['reading']

    def table_snapshot(self):
        pilot = sqlite3.connect(str(self.root / 'pilot.sqlite3'))
        auth = sqlite3.connect(str(self.root / 'auth.sqlite3'))
        try:
            pilot_rows = [tuple(row) for row in pilot.execute(
                'SELECT id, at, tenant_id, actor, action, entity_id, detail,'
                ' prev_hash, entry_hash FROM pilot_audit ORDER BY id')]
            auth_rows = [tuple(row) for row in auth.execute(
                'SELECT id, at, event, user_id, tenant_id, detail, prev_hash,'
                ' entry_hash FROM auth_audit ORDER BY id')]
        finally:
            pilot.close()
            auth.close()
        return pilot_rows, auth_rows

    def audit_state(self):
        pilot_rows, auth_rows = self.table_snapshot()
        pilot_ok = self.service.pilot_store.verify_audit_chain()
        auth_ok = self.service.auth.verify_audit_chain()
        self.assertTrue(pilot_ok['ok'], pilot_ok)
        self.assertTrue(auth_ok['ok'], auth_ok)
        return pilot_rows, auth_rows

    def assert_clean(self, text, *extra):
        for secret in (PASSWORD_A, PASSWORD_B, self.token_a, self.token_b,
                       self.service.csrf, 'atlasiq_pilot_session',
                       'session_cookie', 'csrf', *extra):
            self.assertNotIn(secret, text)
        for marker in STACK_MARKERS:
            self.assertNotIn(marker, text)

    def foreign_a_markers(self):
        return (EMAIL_B, self.tenant_b, SITE_B, '280000', 'A190_BETA_ONLY_MARKER')

    def run_cli(self, *args, session_path, input_text=None):
        env = {
            'HOME': str(self.root),
            'LANG': 'C.UTF-8',
            'PYTHONDONTWRITEBYTECODE': '1',
            'OPENAI_API_KEY': '', 'OPENAI_MODEL': '',
            'NO_PROXY': '*', 'no_proxy': '*',
            'ATLASIQ_URL': self.base,
            'ATLASIQ_SESSION_FILE': str(session_path),
        }
        return subprocess.run(
            [sys.executable, str(CLI_SCRIPT), *args],
            input=input_text, text=True, capture_output=True,
            env=env, cwd=str(ROOT), timeout=45)

    def run_admin(self, *args):
        env = {
            'HOME': str(self.root),
            'LANG': 'C.UTF-8',
            'PYTHONDONTWRITEBYTECODE': '1',
            'OPENAI_API_KEY': '', 'OPENAI_MODEL': '',
            'NO_PROXY': '*', 'no_proxy': '*',
        }
        return subprocess.run(
            [sys.executable, '-m', 'corridor_lifeline.pilot_admin',
             '--data-dir', str(self.root), *args],
            text=True, capture_output=True, env=env, cwd=str(ROOT), timeout=45)

    def test_backend_audit_routes_reject_modify_delete_and_export_is_readonly_copy(self):
        reading_a = self.seed_reading(
            self.cookie_a, SITE_A, '2024-01-01T00:00:00+00:00', 180000)
        reading_b = self.seed_reading(
            self.cookie_b, SITE_B, '2024-01-01T00:00:00+00:00', 280000)
        status, audit_a, headers, raw_a = self.audit_get(self.cookie_a)
        self.assertEqual(status, 200, audit_a)
        self.assertNotIn('Set-Cookie', headers)
        status, audit_b, _headers, raw_b = self.audit_get(self.cookie_b)
        self.assertEqual(status, 200, audit_b)
        self.assertEqual([i['action'] for i in audit_a['items']], ['reading_manual'])
        self.assertTrue(audit_a['auth_entries'])
        self.assertTrue(all(e['tenant_id'] == self.tenant_a
                            for e in audit_a['auth_entries']))
        self.assertTrue(all(e['tenant_id'] == self.tenant_b
                            for e in audit_b['auth_entries']))
        baseline_state = self.audit_state()

        # GET /api/pilot/audit is a serialized copy: mutating the returned
        # object or deleting/forging its entries changes neither the server
        # copy nor the stored rows/hashes; repeated GET is byte-stable.
        exported_copy = copy.deepcopy(audit_a)
        exported_copy['items'][0]['action'] = 'tampered_action'
        exported_copy['items'][0]['actor'] = EMAIL_B
        exported_copy['items'][0]['detail'] = {'forged': 'A190_TAMPER_MARKER'}
        exported_copy['items'].append({'id': 999, 'action': 'forged'})
        exported_copy['auth_entries'][0]['event'] = 'forged_event'
        exported_copy['auth_entries'].clear()
        status, audit_a_again, _headers, _raw = self.audit_get(self.cookie_a)
        self.assertEqual(status, 200)
        self.assertEqual(audit_a_again, audit_a)
        self.assertEqual(self.audit_state(), baseline_state)
        self.assertNotIn('A190_TAMPER_MARKER', json.dumps(audit_a_again))
        self.assertNotIn('forged_event', json.dumps(audit_a_again))

        # Backend mutation attempts on audit/tenant paths must be generic
        # rejections and leave both audit tables and hash chains byte-stable.
        marker = 'SYNTHETIC_A190_AUDIT_TAMPER'
        body = {
            'action': 'tampered', 'actor': EMAIL_B, 'tenant_id': self.tenant_b,
            'confirm': 'delete', 'detail': marker, 'id': 1, 'delete_all': True,
        }
        auth_cases = (
            ('POST', '/api/pilot/audit', 404, 'Not found'),
            ('POST', '/api/pilot/audit/1', 404, 'Not found'),
            ('POST', '/api/pilot/audit/export', 404, 'Not found'),
            ('POST', '/api/pilot/audit/purge', 404, 'Not found'),
            ('POST', '/api/pilot/audit/redact', 404, 'Not found'),
            ('POST', '/api/pilot/audit/delete', 404, 'Not found'),
            ('POST', '/api/pilot/tenants/' + self.tenant_a + '/delete', 404, 'Not found'),
            ('DELETE', '/api/pilot/audit', 404, 'Not found'),
            ('DELETE', '/api/pilot/audit/1', 404, 'Not found'),
            ('DELETE', '/api/pilot/audit/export', 404, 'Not found'),
            ('DELETE', '/api/pilot/tenants/' + self.tenant_a, 404, 'Not found'),
            ('DELETE', '/api/pilot/tenants/' + self.tenant_b, 404, 'Not found'),
            ('PUT', '/api/pilot/audit', 405, 'Method not allowed'),
            ('PATCH', '/api/pilot/audit', 405, 'Method not allowed'),
            ('PUT', '/api/pilot/audit/1', 501, 'Method not allowed'),
            ('PATCH', '/api/pilot/audit/1', 501, 'Method not allowed'),
            ('PUT', '/api/pilot/audit/export', 501, 'Method not allowed'),
            ('PATCH', '/api/pilot/audit/export.csv', 501, 'Method not allowed'),
        )
        for method, path, expected_status, expected_error in auth_cases:
            with self.subTest(method=method, path=path):
                self.paths.clear()
                status, payload, headers, raw_text = self.request(
                    method, path, cookie=self.cookie_a, body=body)
                self.assertEqual(status, expected_status, (method, path, payload))
                self.assertIsInstance(payload, dict)
                self.assertEqual(payload.get('error'), expected_error)
                self.assertIn('request_id', payload)
                self.assertNotIn('Set-Cookie', headers)
                # A608: Allow only on known-route 405; unknown-subpath
                # 501 and 404 carry no Allow header.
                self.assertEqual(headers.get('Allow'),
                                 'GET' if expected_status == 405 else None)
                self.assertNotIn('items', payload)
                self.assertNotIn('auth_entries', payload)
                self.assert_clean(
                    raw_text, *self.foreign_a_markers(), marker,
                    reading_b['id'], reading_a['id'])
                self.assertEqual(self.audit_state(), baseline_state)
        # Missing cookie / CSRF gating also cannot mutate audit or leak data.
        for method, expected_status, expected_error, cookie, origin, csrf in (
                ('POST', 401, 'Sign in with a pilot account to continue.', '', True, True),
                ('DELETE', 401, 'Sign in with a pilot account to continue.', '', True, True),
                ('POST', 403, 'Same-origin authorization required. Reload the page.',
                 self.cookie_a, True, False),
                ('DELETE', 403, 'Same-origin authorization required. Reload the page.',
                 self.cookie_a, False, True)):
            with self.subTest(noauth=method, status=expected_status):
                self.paths.clear()
                status, payload, headers, raw_text = self.request(
                    method, '/api/pilot/audit', cookie=cookie, body=body,
                    origin=origin, csrf=csrf)
                self.assertEqual(status, expected_status, payload)
                self.assertEqual(payload.get('error'), expected_error)
                self.assertIn('request_id', payload)
                self.assertNotIn('Set-Cookie', headers)
                self.assert_clean(raw_text, *self.foreign_a_markers(), marker)
                self.assertEqual(self.audit_state(), baseline_state)

        # Cross-tenant query tampering is ignored; no foreign audit rows leak;
        # cross-tenant audit mutation attempt by A cannot touch B.
        status, tampered_a, _headers, tampered_raw = self.audit_get(
            self.cookie_a,
            f'?tenant_id={self.tenant_b}&actor={EMAIL_B}&action=data_deletion'
            f'&entity_id={SITE_B}&limit=500&offset=0')
        self.assertEqual(status, 200)
        self.assertEqual(tampered_a, audit_a)
        self.assert_clean(tampered_raw, *self.foreign_a_markers(),
                          reading_b['id'], self.tenant_b, EMAIL_B)
        status, tampered_b, _headers, b_raw = self.audit_get(
            self.cookie_b,
            f'?tenant_id={self.tenant_a}&actor={EMAIL_A}&limit=500')
        self.assertEqual(status, 200)
        self.assertEqual(tampered_b, audit_b)
        self.assert_clean(b_raw, EMAIL_A, self.tenant_a, SITE_A,
                          reading_a['id'], self.tenant_a)
        status, foreign_delete, headers, outer_raw = self.request(
            'DELETE', '/api/pilot/sites/' + SITE_B + '/readings',
            cookie=self.cookie_a, body={'confirm': SITE_B})
        self.assertEqual(status, 404, foreign_delete)
        self.assertEqual(foreign_delete.get('error'),
                         'No ingested readings for this site')
        self.assertNotIn('Set-Cookie', headers)
        self.assert_clean(outer_raw, EMAIL_B, self.tenant_b,
                          reading_b['id'], reading_b['id'])
        self.assertEqual(self.audit_state(), baseline_state)

        # Unauthenticated and shared-demo-cookie access to the audit export is
        # denied generically with no rows/foreign data/secret leakage.
        status, no_cookie, headers, no_raw = self.request(
            'GET', '/api/pilot/audit', cookie='', origin=False, csrf=False)
        self.assertEqual(status, 401)
        self.assertEqual(no_cookie.get('error'),
                         'Sign in with a pilot account to continue.')
        self.assertNotIn('Set-Cookie', headers)
        self.assertNotIn('items', no_cookie)
        self.assert_clean(no_raw, *self.foreign_a_markers(), reading_a['id'],
                          reading_b['id'])
        status, shared_login, headers, shared_raw = self.request(
            'POST', '/api/login', body={'token': TOKEN})
        self.assertEqual(status, 200, shared_login)
        self.assertNotIn(TOKEN, shared_raw)
        shared_cookie = headers['Set-Cookie'].split(';', 1)[0]
        status, shared_denied, headers, shared_raw = self.request(
            'GET', '/api/pilot/audit', cookie=shared_cookie, origin=False, csrf=False)
        self.assertEqual(status, 401, shared_denied)
        self.assertEqual(shared_denied.get('error'),
                         'Sign in with a pilot account to continue.')
        self.assertNotIn('Set-Cookie', headers)
        self.assertNotIn('items', shared_denied)
        self.assert_clean(shared_raw, *self.foreign_a_markers(),
                          reading_a['id'], reading_b['id'])
        self.assertEqual(self.audit_state(), baseline_state)

    def test_cli_has_no_audit_write_delete_commands_and_audit_output_is_readonly_copy(self):
        reading_a = self.seed_reading(
            self.cookie_a, SITE_A, '2024-01-01T00:00:00+00:00', 180000)
        reading_b = self.seed_reading(
            self.cookie_b, SITE_B, '2024-01-01T00:00:00+00:00', 280000)
        session_path = self.root / 'a190-session.json'
        session_path.write_text(json.dumps({
            'base_url': self.base,
            'cookie_name': 'atlasiq_pilot_session',
            'session_cookie': self.token_a,
            'principal': self.principal_a,
        }), encoding='utf-8')
        session_path.chmod(0o600)
        session_bytes = session_path.read_bytes()
        before = self.audit_state()

        self.paths.clear()
        first = self.run_cli('audit', '--json', session_path=session_path)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(first.stderr, '')
        self.assert_clean(first.stdout + first.stderr,
                          *self.foreign_a_markers(), reading_b['id'])
        self.assertEqual(self.paths, [('GET', '/api/pilot/audit')])
        cli_payload = json.loads(first.stdout.strip())
        status, http_payload, _headers, _raw = self.audit_get(self.cookie_a)
        self.assertEqual(status, 200)
        self.assertEqual(cli_payload, http_payload)
        self.assertNotIn('prev_hash', first.stdout)
        self.assertNotIn('entry_hash', first.stdout)
        self.assertNotIn('session_cookie', first.stdout)
        # The JSON output file is only a client copy; mutating it locally is
        # invisible to the server and repeated CLI audit output is unchanged.
        local_copy = copy.deepcopy(cli_payload)
        temp_copy = self.root / 'a190-audit-copy.json'
        local_copy['items'].append({'id': 999, 'action': 'forged'})
        local_copy['auth_entries'].clear()
        temp_copy.write_text(json.dumps(local_copy), encoding='utf-8')
        temp_copy.chmod(0o600)
        self.paths.clear()
        second = self.run_cli(
            'audit', '--limit', '500', '--json', session_path=session_path)
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(second.stderr, '')
        self.assert_clean(second.stdout + second.stderr,
                          *self.foreign_a_markers(), reading_b['id'])
        self.assertEqual(self.paths, [('GET', '/api/pilot/audit?limit=500')])
        self.assertEqual(json.loads(second.stdout.strip()), cli_payload)
        self.assertEqual(session_path.read_bytes(), session_bytes)
        self.assertEqual(session_path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.audit_state(), before)

        # CLI has no audit write/delete/redact/purge/export verbs or flags;
        # every attempt fails locally exit2 with no request or state change.
        json_cases = (
            ('audit', 'delete', '--json'),
            ('audit', 'purge', '--json'),
            ('audit', 'clear', '--json'),
            ('audit', 'redact', '--json'),
            ('audit', 'modify', '--json'),
            ('audit', 'export', '--json'),
            ('audit', '--delete', '--json'),
            ('audit', '--redact', '--json'),
            ('audit', '--purge', '--json'),
            ('delete', 'audit', '--json'),
            ('delete', 'site', '--json'),
        )
        for args in json_cases:
            with self.subTest(json_args=args):
                self.paths.clear()
                result = self.run_cli(*args, session_path=session_path)
                self.assertEqual(result.returncode, 2,
                                 (args, result.returncode, result.stdout, result.stderr))
                self.assertEqual(result.stdout, '')
                self.assert_clean(result.stdout + result.stderr,
                                  *self.foreign_a_markers(), reading_b['id'])
                error = json.loads(result.stderr)
                self.assertEqual(set(error), {'error', 'exit_code'})
                self.assertEqual(error['exit_code'], 2)
                self.assertEqual(self.paths, [])
                self.assertEqual(self.audit_state(), before)
        for args in (
                ('audit', 'delete'),
                ('audit', 'purge'),
                ('audit', 'redact'),
                ('audit', '--delete'),
                ('delete', 'audit')):
            with self.subTest(human_args=args):
                self.paths.clear()
                result = self.run_cli(*args, session_path=session_path)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, '')
                self.assert_clean(result.stdout + result.stderr,
                                  *self.foreign_a_markers(), reading_b['id'])
                self.assertIn('usage:', result.stderr)
                self.assertIn('error:', result.stderr)
                self.assertEqual(self.paths, [])
                self.assertEqual(self.audit_state(), before)

        # pilot_admin has no tenant/user deletion or audit purge/clear command;
        # unknown commands fail at argparse exit2 without changing audit data.
        for args in (
                ('delete-tenant', '--tenant-id', self.tenant_a),
                ('delete-user', '--tenant-id', self.tenant_a, '--email', EMAIL_A),
                ('clear-audit',),
                ('purge-audit',),
                ('delete-audit', '--all')):
            with self.subTest(admin_args=args):
                result = self.run_admin(*args)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, '')
                self.assert_clean(result.stdout + result.stderr,
                                  *self.foreign_a_markers(), reading_b['id'])
                self.assertIn('usage:', result.stderr)
                self.assertIn('error:', result.stderr)
                self.assertEqual(self.audit_state(), before)
        self.assertEqual(session_path.read_bytes(), session_bytes)
        self.assertEqual(session_path.stat().st_mode & 0o777, 0o600)

    def test_documented_deletion_export_audit_retention_and_cross_tenant_denial(self):
        reading_a = self.seed_reading(
            self.cookie_a, SITE_A, '2024-01-01T00:00:00+00:00', 180000)
        reading_b = self.seed_reading(
            self.cookie_b, SITE_B, '2024-01-01T00:00:00+00:00', 280000)
        status, baseline_a, _headers, raw_a = self.audit_get(self.cookie_a)
        self.assertEqual(status, 200, baseline_a)
        status, baseline_b, _headers, raw_b = self.audit_get(self.cookie_b)
        self.assertEqual(status, 200, baseline_b)
        self.assert_clean(raw_a, *self.foreign_a_markers(), reading_b['id'],
                          reading_b['id'])
        self.assert_clean(raw_b, EMAIL_A, self.tenant_a, SITE_A, reading_a['id'])
        before_export_state = self.audit_state()

        # Documented CSV export appends one data_export_all audit row; it
        # leaves prior reading audit rows/auth_audit/other tenant unchanged.
        status, csv_body, headers, csv_raw = self.request(
            'GET', '/api/pilot/export.csv', cookie=self.cookie_a)
        self.assertEqual(status, 200, csv_raw)
        self.assertIn('text/csv', headers.get('Content-Type', ''))
        self.assertNotIn('Set-Cookie', headers)
        csv_copy = csv_body.decode('utf-8')
        self.assertIn(SITE_A, csv_copy)
        self.assertNotIn(SITE_B, csv_copy)
        status, after_export_a, _headers, _raw = self.audit_get(self.cookie_a)
        self.assertEqual(status, 200, after_export_a)
        self.assertEqual([i['action'] for i in after_export_a['items']],
                         ['data_export_all', 'reading_manual'])
        self.assertEqual(after_export_a['items'][1], baseline_a['items'][0])
        self.assertEqual(after_export_a['auth_entries'], baseline_a['auth_entries'])
        self.assertEqual(after_export_a['items'][0]['tenant_id'], self.tenant_a)
        self.assertEqual(after_export_a['items'][0]['actor'], EMAIL_A)
        self.assertEqual(after_export_a['items'][0]['entity_id'], 'all')
        status, b_after_export, _headers, _raw = self.audit_get(self.cookie_b)
        self.assertEqual(status, 200)
        self.assertEqual(b_after_export, baseline_b)
        export_state = self.audit_state()
        self.assertEqual(export_state[1], before_export_state[1])  # auth rows
        self.assertEqual(export_state[0][:-1], before_export_state[0])  # old pilot rows intact
        self.assertEqual(len(export_state[0]), len(before_export_state[0]) + 1)
        # Mutating the audit export copy locally does not mutate stored rows.
        copy_export = copy.deepcopy(after_export_a)
        copy_export['items'][0]['action'] = 'tampered'
        copy_export['items'].clear()
        status, after_copy_a, _headers, _raw = self.audit_get(self.cookie_a)
        self.assertEqual(status, 200)
        self.assertEqual(after_copy_a, after_export_a)
        self.assertEqual(self.audit_state(), export_state)

        # Documented site-readings DELETE hard-deletes readings, appends one
        # data_deletion row, and retains prior reading/export audit snapshots,
        # auth_audit rows and the captured CSV/audit copies unchanged.
        status, deleted, headers, _raw = self.request(
            'DELETE', '/api/pilot/sites/' + SITE_A + '/readings',
            cookie=self.cookie_a, body={'confirm': SITE_A})
        self.assertEqual(status, 200, deleted)
        self.assertEqual(deleted, {'status': 'deleted', 'site_id': SITE_A,
                                   'deleted_count': 1})
        self.assertNotIn('Set-Cookie', headers)
        status, after_delete_a, _headers, raw_a_after = self.audit_get(self.cookie_a)
        self.assertEqual(status, 200, after_delete_a)
        self.assertEqual([i['action'] for i in after_delete_a['items']],
                         ['data_deletion', 'data_export_all', 'reading_manual'])
        deletion = after_delete_a['items'][0]
        self.assertEqual(deletion['tenant_id'], self.tenant_a)
        self.assertEqual(deletion['actor'], EMAIL_A)
        self.assertEqual(deletion['entity_id'], SITE_A)
        self.assertEqual(deletion['detail']['site_id'], SITE_A)
        self.assertEqual(deletion['detail']['deleted_count'], 1)
        self.assertEqual(datetime.fromisoformat(deletion['detail']['deleted_at']),
                         datetime.fromisoformat(deletion['at']))
        self.assertEqual(after_delete_a['items'][1:], after_export_a['items'])
        self.assertEqual(after_delete_a['auth_entries'], baseline_a['auth_entries'])
        self.assertEqual(csv_copy, csv_body.decode('utf-8'))
        self.assertIn(SITE_A, csv_copy)
        self.assertEqual(after_delete_a['items'][2], baseline_a['items'][0])
        after_delete_state = self.audit_state()
        self.assertEqual(after_delete_state[1], export_state[1])
        self.assertEqual(after_delete_state[0][:-1], export_state[0])
        self.assertEqual(len(after_delete_state[0]), len(export_state[0]) + 1)
        self.assert_clean(raw_a_after, *self.foreign_a_markers(),
                          reading_b['id'])
        status, readings_after, _headers, _raw = self.request(
            'GET', '/api/pilot/readings?site_id=' + SITE_A, cookie=self.cookie_a)
        self.assertEqual(status, 200)
        self.assertEqual(readings_after, {'items': [], 'count': 0})
        self.assertEqual(self.request(
            'GET', '/api/pilot/sites/' + SITE_A + '/export.csv',
            cookie=self.cookie_a)[0], 404)

        # Tenant B audit/readings are untouched by A's export + deletion;
        # cross-tenant read/query attempts deny or stay own-tenant with no leak.
        status, after_b, _headers, raw_b_after = self.audit_get(self.cookie_b)
        self.assertEqual(status, 200)
        self.assertEqual(after_b, baseline_b)
        self.assert_clean(raw_b_after, EMAIL_A, self.tenant_a, SITE_A,
                          reading_a['id'])
        status, b_readings, _headers, _raw = self.request(
            'GET', '/api/pilot/readings?site_id=' + SITE_B, cookie=self.cookie_b)
        self.assertEqual(status, 200)
        self.assertEqual([r['id'] for r in b_readings['items']], [reading_b['id']])
        status, tampered_a, _headers, tampered_raw = self.audit_get(
            self.cookie_a,
            f'?tenant_id={self.tenant_b}&actor={EMAIL_B}&site_id={SITE_B}'
            f'&action=data_deletion&limit=500&offset=0')
        self.assertEqual(status, 200)
        self.assertEqual(tampered_a, after_delete_a)
        self.assert_clean(tampered_raw, *self.foreign_a_markers(), reading_b['id'])
        status, tampered_b, _headers, _raw = self.audit_get(
            self.cookie_b,
            f'?tenant_id={self.tenant_a}&actor={EMAIL_A}&site_id={SITE_A}&limit=500')
        self.assertEqual(status, 200)
        self.assertEqual(tampered_b, baseline_b)
        self.assert_clean(json.dumps(tampered_b), EMAIL_A, self.tenant_a,
                          SITE_A, reading_a['id'])

        # Unauthenticated, shared-demo-cookie and foreign mutations are denied
        # without mutating either tenant's audit rows or leaking foreign data.
        status, no_auth, headers, no_raw = self.request(
            'GET', '/api/pilot/audit', cookie='', origin=False, csrf=False)
        self.assertEqual(status, 401)
        self.assertEqual(no_auth.get('error'),
                         'Sign in with a pilot account to continue.')
        self.assertNotIn('Set-Cookie', headers)
        self.assertNotIn('items', no_auth)
        self.assert_clean(no_raw, *self.foreign_a_markers(), reading_a['id'],
                          reading_b['id'])
        status, shared_login, headers, _raw = self.request(
            'POST', '/api/login', body={'token': TOKEN})
        self.assertEqual(status, 200, shared_login)
        shared_cookie = headers['Set-Cookie'].split(';', 1)[0]
        status, shared_denied, _headers, shared_raw = self.request(
            'GET', '/api/pilot/audit', cookie=shared_cookie, origin=False, csrf=False)
        self.assertEqual(status, 401)
        self.assertEqual(shared_denied.get('error'),
                         'Sign in with a pilot account to continue.')
        self.assertNotIn('items', shared_denied)
        self.assert_clean(shared_raw, *self.foreign_a_markers(), reading_a['id'],
                          reading_b['id'])
        # A cannot delete B's site or tenant; B's audit/readings stay untouched.
        status, foreign_delete, _headers, foreign_raw = self.request(
            'DELETE', '/api/pilot/sites/' + SITE_B + '/readings',
            cookie=self.cookie_a, body={'confirm': SITE_B})
        self.assertEqual(status, 404, foreign_delete)
        self.assertEqual(foreign_delete.get('error'),
                         'No ingested readings for this site')
        self.assert_clean(foreign_raw, EMAIL_B, self.tenant_b,
                          reading_b['id'])
        status, foreign_tenant, _headers, tenant_raw = self.request(
            'DELETE', '/api/pilot/tenants/' + self.tenant_b,
            cookie=self.cookie_a, body={'confirm': self.tenant_b})
        self.assertEqual(status, 404, foreign_tenant)
        self.assertEqual(foreign_tenant.get('error'), 'Not found')
        self.assert_clean(tenant_raw, EMAIL_B, reading_b['id'])
        self.assertEqual(self.audit_state(), after_delete_state)
        status, after_b_final, _headers, _raw = self.audit_get(self.cookie_b)
        self.assertEqual(status, 200)
        self.assertEqual(after_b_final, baseline_b)


if __name__ == '__main__':
    unittest.main()
