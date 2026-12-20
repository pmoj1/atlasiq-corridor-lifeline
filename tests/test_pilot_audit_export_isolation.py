"""A179 focused proof: pilot audit-log extract completeness and tenant isolation.

Audit summary (existing coverage cited, not duplicated):
- Pilot audit rows are stored per tenant in ``pilot_audit`` with a local SHA-256
  hash chain (``corridor_lifeline/pilot_data.py:139-197,387-406``); account
  audit rows live in ``auth_audit`` (``corridor_lifeline/tenant_auth.py:207-268``).
  The only audit export surface is ``GET /api/pilot/audit``: own-tenant
  ``items`` ordered newest-first (id desc) with limit 1-500 default 200 and
  offset 0-100000, plus own-tenant ``auth_entries`` fixed latest 100 newest
  first and not paginated (``pilot_data.py:502-515``,
  ``tenant_auth.py:557-566``, ``mining_server.py:844-848,1147-1159``; also
  ``docs/api/pilot-openapi.json`` ``/api/pilot/audit`` and
  ``docs/pilot-retention-export-deletion-checklist.md`` line 116). There is no
  audit CSV route; CLI audit wraps this API unchanged (``scripts/atlasiq:
  817-832``). Rejected writes append bounded reason/count-only rows
  (``mining_server.py:658-668,684-692,709-732,1405-1424,1602-1634``).
- Existing coverage already proves: CSV/readings/audit pagination completeness
  to 232 rows with tenant isolation (A55 ``tests/test_pilot_export_completeness.py:
  170-355``); audit default/cap/offset ordering, fixed unpaginated auth_entries
  and small cross-tenant denials (A45 ``tests/test_a45_pilot_pagination.py:
  151-220,259-310``); tenant CSV export and deletion/reading audit retention
  (A167 ``tests/test_pilot_tenant_export_isolation.py:220-456``); CLI audit
  JSON/human contract and no token/password/CSRF/stack leak (A154
  ``tests/test_pilot_cli_audit.py:151-199``, A110/A120 integration); deletion
  audit response/database no session/CSRF/password/PBKDF2 (A72
  ``tests/test_pilot_readings_deletion_proof.py:100-115``); auth audit no
  plaintext/hash material (A64 ``tests/test_pilot_credential_storage.py:105-120``);
  generic cross-tenant audit/denial visibility (``tests/test_auth_hardening.py:
  499-513``, ``tests/test_tenant_auth.py:106-113``); and CLI audit paging
  (A110/A154/A169 coverage).

Uncovered combined audit-extract gaps covered here only, synthetic temp SQLite /
loopback HTTP:
- complete own-tenant pilot audit export beyond the hard maximum page (507 own
  rows across >500 boundary, with newer foreign rows interleaved/added after
  A's last action): default 200 is incomplete, limit=500 page 1 + offset=500
  page 2 reconstruct every own row exactly once newest-first by id, every page
  disjoint, A/B/C own extracts exact and no foreign event/audit id/reading id/
  user id/tenant id/email/site/level appears;
- mixed real HTTP/action audit export: manual+CSV duplicate-skipped readings,
  reading rejected, CSV rejected, site/all exports, deletion rejected, valid
  deletion, foreign-read auth denial, logout/session revoke, member lockout/
  reset/disable/enable and >100 own auth events interleaved with foreign ones:
  every own pilot action appears exactly once in honest newest-first order with
  expected bounded detail; own ``auth_entries`` equals latest 100 own auth rows
  newest-first, older own events (tenant_created/user_created) are honestly
  absent (documented fixed 100 limit, not paginated), while B/C auth histories
  under 100 are complete; newest global auth row is foreign/null-tenant and
  never displaces own latest 100; no password, new password, wrong/unknown
  credential, session token, CSRF token, cookie label, hash-chain field, PBKDF2
  marker, stack/sqlite detail, or raw rejected site/confirm value leaks in any
  JSON response; audit GET reads append no rows and both chains remain ok.

Synthetic/local only; tests-only, no production changes unless a real defect
is proven failing-first; no frontend/UI, secrets, deployment, provider calls,
package installs or buyer contact.
"""
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline.fuel_ingestion import TEMPLATE_HEADER
from corridor_lifeline.mining_server import MiningService
from corridor_lifeline.tenant_auth import AuthError

TOKEN = 'a' * 32
PASSWORD_A = 'synthetic-A179-pass-alpha'
PASSWORD_A_MEMBER = 'synthetic-A179-pass-member'
NEW_PASSWORD_A_MEMBER = 'synthetic-A179-new-member-pass'
WRONG_SECRET_PASSWORD = 'Synthetic-A179-Wrong-Secret-DoNotLeak-9f3a'
PASSWORD_B = 'synthetic-A179-pass-beta'
PASSWORD_C = 'synthetic-A179-pass-gamma'
EMAIL_A = 'a179-alpha@example.invalid'
EMAIL_A_MEMBER = 'a179-alpha-member@example.invalid'
EMAIL_B = 'a179-beta@example.invalid'
EMAIL_C = 'a179-gamma@example.invalid'
UNKNOWN_EMAIL = 'a179-unknown-secret@example.invalid'
SITE_A = 'a179-audit-site'
B_SITE = 'a179-b-private-site'
C_SITE = 'a179-c-private-site'
REJECTED_SITE = 'SECRET-REJECTED-SITE-A179'
REJECTED_CSV_SITE = 'SECRET-CSV-SITE-A179'
REJECTED_CONFIRM = 'SECRET-CONFIRM-A179'
HEADER = ','.join(TEMPLATE_HEADER)
STACK_MARKERS = (
    'Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError',
    'prev_hash', 'entry_hash', 'password_hash', 'token_hash', 'pbkdf2',
)


class PilotAuditExportIsolationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = MiningService(self.tmp.name, TOKEN, auth_iterations=1000)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.tenant_a = self.service.auth.create_tenant('Synthetic A179 Tenant A')
        self.tenant_b = self.service.auth.create_tenant('Synthetic A179 Tenant B')
        self.tenant_c = self.service.auth.create_tenant('Synthetic A179 Tenant C')
        self.user_a = self.service.auth.create_user(
            self.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        self.user_b = self.service.auth.create_user(
            self.tenant_b, EMAIL_B, PASSWORD_B, 'member')
        self.user_c = self.service.auth.create_user(
            self.tenant_c, EMAIL_C, PASSWORD_C, 'member')
        self.cookie_a, self.token_a = self.login(EMAIL_A, PASSWORD_A)
        self.cookie_b, self.token_b = self.login(EMAIL_B, PASSWORD_B)
        self.cookie_c, self.token_c = self.login(EMAIL_C, PASSWORD_C)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.service.close()
        self.tmp.cleanup()

    def request(self, method, path, *, cookie='', body=None, raw=None,
                content_type=None):
        headers = {'Origin': self.base, 'X-AtlasIQ-Token': self.service.csrf}
        if cookie:
            headers['Cookie'] = cookie
        data = None
        if raw is not None:
            data = raw if isinstance(raw, bytes) else raw.encode('utf-8')
            headers['Content-Type'] = content_type or 'text/csv; charset=utf-8'
        elif body is not None:
            data = json.dumps(body).encode('utf-8')
            headers['Content-Type'] = 'application/json'
        req = Request(self.base + path, data=data, headers=headers, method=method)
        try:
            resp = urlopen(req, timeout=10)
        except HTTPError as exc:
            resp = exc
        raw_body = resp.read()
        ctype = resp.headers.get('Content-Type') or ''
        if 'json' in ctype and raw_body:
            parsed = json.loads(raw_body.decode('utf-8'))
        else:
            parsed = raw_body
        return resp.status, parsed, resp.headers, raw_body

    def login(self, email, password):
        status, payload, headers, _raw = self.request(
            'POST', '/api/pilot/login', cookie='',
            body={'email': email, 'password': password})
        self.assertEqual(status, 200, payload)
        cookie = headers['Set-Cookie'].split(';', 1)[0]
        return cookie, cookie.split('=', 1)[1]

    def reading_body(self, site, measured_at, level):
        return {
            'site_id': site,
            'measured_at': measured_at,
            'tank_capacity_l': 500000,
            'fuel_level_l': level,
            'burn_lph': 4200,
            'reserve_l': 50000,
        }

    @staticmethod
    def csv_row(site, measured_at, level):
        return ','.join((site, measured_at, '500000', str(level),
                         '4200', '50000', '', '', ''))

    def pilot_rows_from_db(self, tenant):
        rows = self.service.pilot_store._db.execute(
            "SELECT id, at, tenant_id, actor, action, entity_id, detail"
            " FROM pilot_audit WHERE tenant_id=? ORDER BY id DESC",
            (tenant,)).fetchall()
        return [{
            'id': row['id'], 'at': row['at'], 'tenant_id': row['tenant_id'],
            'actor': row['actor'], 'action': row['action'],
            'entity_id': row['entity_id'], 'detail': json.loads(row['detail']),
        } for row in rows]

    def auth_rows_from_db(self, tenant, limit=None):
        sql = ("SELECT at, event, user_id, tenant_id, detail FROM auth_audit"
               " WHERE tenant_id=? ORDER BY id DESC")
        params = [tenant]
        if limit is not None:
            sql += " LIMIT ?"
            params.append(limit)
        rows = self.service.auth._db.execute(sql, params).fetchall()
        return [{
            'at': row['at'], 'event': row['event'], 'user_id': row['user_id'],
            'tenant_id': row['tenant_id'], 'detail': row['detail'],
        } for row in rows]

    def audit(self, cookie, query=''):
        status, payload, headers, raw = self.request(
            'GET', '/api/pilot/audit' + query, cookie=cookie)
        self.assertEqual(status, 200, payload)
        self.assertNotIn('Set-Cookie', headers)
        self.assertEqual(set(payload), {'items', 'auth_entries'})
        return payload, raw.decode('utf-8')

    def assert_item_shapes(self, payload, tenant):
        for item in payload['items']:
            self.assertEqual(
                set(item),
                {'id', 'at', 'tenant_id', 'actor', 'action', 'entity_id', 'detail'})
            self.assertEqual(item['tenant_id'], tenant)
        for entry in payload['auth_entries']:
            self.assertEqual(
                set(entry), {'at', 'event', 'user_id', 'tenant_id', 'detail'})
            self.assertEqual(entry['tenant_id'], tenant)

    def assert_no_secret_leak(self, text, tokens):
        secrets = (
            PASSWORD_A, PASSWORD_A_MEMBER, NEW_PASSWORD_A_MEMBER,
            WRONG_SECRET_PASSWORD, PASSWORD_B, PASSWORD_C, self.service.csrf,
            'atlasiq_pilot_session=', 'Set-Cookie', 'session_cookie', 'csrf',
            REJECTED_SITE, REJECTED_CSV_SITE, REJECTED_CONFIRM, UNKNOWN_EMAIL,
            *tokens, *STACK_MARKERS,
        )
        for secret in secrets:
            self.assertNotIn(secret, text)

    def test_audit_export_beyond_500_pilot_items_complete_ordered_and_isolated(self):
        # Seed >500 own pilot audit rows in interleaved chunks with B/C rows so
        # global ids alternate tenants; then add one HTTP export per tenant,
        # with B/C exports after A so newest global rows are foreign.
        readings_a = []
        readings_b = []
        readings_c = []
        base = datetime(2024, 1, 1, tzinfo=timezone.utc)
        for chunk in range(11):
            for offset in range(46):
                index = chunk * 46 + offset
                readings_a.append({
                    'site_id': f'a179-a-site-{index % 2}',
                    'measured_at': (base + timedelta(seconds=index + 1)).isoformat(),
                    'tank_capacity_l': 500000,
                    'fuel_level_l': 150000 + index,
                    'burn_lph': 4200,
                    'reserve_l': 50000,
                    'next_delivery_at': None,
                    'next_delivery_l': None,
                    'delivery_confirmed': False,
                })
            stored = self.service.pilot_store.insert_readings(
                self.tenant_a, readings_a, actor=EMAIL_A, source='manual')
            self.assertEqual(len(stored), len(readings_a))
            readings_a = []
            b_batch = [{
                'site_id': B_SITE,
                'measured_at': (base + timedelta(days=1, seconds=chunk * 3 + i)).isoformat(),
                'tank_capacity_l': 500000,
                'fuel_level_l': 411111 + chunk * 3 + i,
                'burn_lph': 4200,
                'reserve_l': 50000,
                'next_delivery_at': None,
                'next_delivery_l': None,
                'delivery_confirmed': False,
            } for i in range(3)]
            readings_b.extend(b_batch)
            b_stored = self.service.pilot_store.insert_readings(
                self.tenant_b, b_batch, actor=EMAIL_B, source='manual')
            self.assertEqual(len(b_stored), 3)
            c_batch = [{
                'site_id': C_SITE,
                'measured_at': (base + timedelta(days=2, seconds=chunk * 2 + i)).isoformat(),
                'tank_capacity_l': 500000,
                'fuel_level_l': 422222 + chunk * 2 + i,
                'burn_lph': 4200,
                'reserve_l': 50000,
                'next_delivery_at': None,
                'next_delivery_l': None,
                'delivery_confirmed': False,
            } for i in range(2)]
            readings_c.extend(c_batch)
            c_stored = self.service.pilot_store.insert_readings(
                self.tenant_c, c_batch, actor=EMAIL_C, source='manual')
            self.assertEqual(len(c_stored), 2)

        status, body_a, _headers, _raw = self.request(
            'GET', '/api/pilot/export.csv', cookie=self.cookie_a)
        self.assertEqual(status, 200, body_a)
        status, body_b, _headers, _raw = self.request(
            'GET', '/api/pilot/export.csv', cookie=self.cookie_b)
        self.assertEqual(status, 200, body_b)
        status, body_c, _headers, _raw = self.request(
            'GET', '/api/pilot/export.csv', cookie=self.cookie_c)
        self.assertEqual(status, 200, body_c)

        expected_a = self.pilot_rows_from_db(self.tenant_a)
        expected_b = self.pilot_rows_from_db(self.tenant_b)
        expected_c = self.pilot_rows_from_db(self.tenant_c)
        self.assertEqual(len(expected_a), 507)
        self.assertEqual(len(expected_b), 34)
        self.assertEqual(len(expected_c), 23)
        self.assertEqual(
            [row['action'] for row in expected_a].count('data_export_all'), 1)
        self.assertTrue(all(row['tenant_id'] == self.tenant_a for row in expected_a))
        a_ids = {row['id'] for row in expected_a}
        b_ids = {row['id'] for row in expected_b}
        c_ids = {row['id'] for row in expected_c}
        self.assertTrue(a_ids.isdisjoint(b_ids) and a_ids.isdisjoint(c_ids))
        self.assertGreater(max(b_ids), max(a_ids))
        self.assertGreater(max(c_ids), max(a_ids))
        b_reading_ids = {
            row['id'] for row in self.service.pilot_store.export_readings(self.tenant_b)}
        c_reading_ids = {
            row['id'] for row in self.service.pilot_store.export_readings(self.tenant_c)}
        self.assertEqual(len(b_reading_ids), 33)
        self.assertEqual(len(c_reading_ids), 22)
        expected_auth_a = self.auth_rows_from_db(self.tenant_a, 100)
        expected_auth_b = self.auth_rows_from_db(self.tenant_b)
        expected_auth_c = self.auth_rows_from_db(self.tenant_c)
        counts_before = {
            tenant: (
                len(self.pilot_rows_from_db(tenant)), len(self.auth_rows_from_db(tenant)))
            for tenant in (self.tenant_a, self.tenant_b, self.tenant_c)}
        tokens = [self.token_a, self.token_b, self.token_c]

        # Default limit 200 is honest but incomplete; two max-size pages cover
        # every own row exactly once, newest-first by id, with newer foreign rows
        # present globally but never displacing own rows.
        default_payload, raw_default = self.audit(self.cookie_a)
        self.assertEqual(len(default_payload['items']), 200)
        self.assertEqual(default_payload['items'], expected_a[:200])
        self.assertEqual(default_payload['auth_entries'], expected_auth_a)
        page1, raw1 = self.audit(self.cookie_a, '?limit=500&offset=0')
        page2, raw2 = self.audit(self.cookie_a, '?limit=500&offset=500')
        beyond, raw_beyond = self.audit(self.cookie_a, '?limit=500&offset=1000')
        self.assertEqual(len(page1['items']), 500)
        self.assertEqual(page1['items'], expected_a[:500])
        self.assertEqual(len(page2['items']), 7)
        self.assertEqual(page2['items'], expected_a[500:])
        self.assertEqual(beyond['items'], [])
        complete_a = page1['items'] + page2['items']
        self.assertEqual(len(complete_a), 507)
        self.assertEqual(
            len({item['id'] for item in complete_a}), len(complete_a))
        self.assertEqual(complete_a, expected_a)
        self.assertEqual([item['id'] for item in complete_a],
                         sorted((item['id'] for item in complete_a), reverse=True))
        self.assertTrue(all(item['actor'] == EMAIL_A for item in complete_a))
        for payload in (default_payload, page1, page2, beyond):
            self.assert_item_shapes(payload, self.tenant_a)
            self.assertEqual(payload['auth_entries'], expected_auth_a)
        self.assertEqual(page1['auth_entries'], page2['auth_entries'])

        # B and C exact complete extracts under the cap; no A rows.
        b_payload, raw_b = self.audit(self.cookie_b, '?limit=500')
        c_payload, raw_c = self.audit(self.cookie_c, '?limit=500')
        self.assertEqual(b_payload['items'], expected_b)
        self.assertEqual(c_payload['items'], expected_c)
        self.assertEqual(b_payload['auth_entries'], expected_auth_b)
        self.assertEqual(c_payload['auth_entries'], expected_auth_c)
        for payload, tenant in ((b_payload, self.tenant_b),
                                (c_payload, self.tenant_c)):
            self.assert_item_shapes(payload, tenant)
            self.assertEqual(len(payload['auth_entries']), len(
                self.auth_rows_from_db(tenant)))

        # No foreign tenant events/ids/emails/sites/levels or secrets in A's
        # raw JSON pages; no A data in B/C raw JSON; shapes exclude chain fields.
        a_texts = (raw_default, raw1, raw2, raw_beyond)
        for text in a_texts:
            self.assert_no_secret_leak(text, tokens)
            for marker in (
                    EMAIL_B, EMAIL_C, self.tenant_b, self.tenant_c,
                    self.user_b, self.user_c, B_SITE, C_SITE,
                    *b_reading_ids, *c_reading_ids):
                self.assertNotIn(marker, text)
        for text in (raw_b, raw_c):
            self.assert_no_secret_leak(text, tokens)
            for marker in (
                    EMAIL_A, self.tenant_a, self.user_a, SITE_A,
                    'a179-a-site-0'):
                self.assertNotIn(marker, text)
            # Neither B nor C contains the other's private marker.
            other = C_SITE if text is raw_b else B_SITE
            other_tenant = self.tenant_c if text is raw_b else self.tenant_b
            other_email = EMAIL_C if text is raw_b else EMAIL_B
            for marker in (other, other_tenant, other_email):
                self.assertNotIn(marker, text)
        for reading_id in self.service.pilot_store._db.execute(
                "SELECT id FROM pilot_readings WHERE tenant_id=?", (self.tenant_a,)):
            self.assertNotIn(reading_id['id'], raw_b)
            self.assertNotIn(reading_id['id'], raw_c)

        counts_after = {
            tenant: (
                len(self.pilot_rows_from_db(tenant)), len(self.auth_rows_from_db(tenant)))
            for tenant in (self.tenant_a, self.tenant_b, self.tenant_c)}
        self.assertEqual(counts_after, counts_before)
        self.assertTrue(self.service.pilot_store.verify_audit_chain()['ok'])
        self.assertTrue(self.service.auth.verify_audit_chain()['ok'])

    def test_mixed_audit_export_completeness_latest_100_auth_ordering_no_leak(self):
        member_user_id = self.service.auth.create_user(
            self.tenant_a, EMAIL_A_MEMBER, PASSWORD_A_MEMBER, 'member')
        all_tokens = [self.token_a, self.token_b, self.token_c]

        # More than 100 own auth events, interleaved with foreign tenant events,
        # without tripping the HTTP login peer/account fixed window.
        for index in range(104):
            token, _principal = self.service.auth.authenticate(EMAIL_A, PASSWORD_A)
            all_tokens.append(token)
            if index % 2 == 0:
                token_b, _ = self.service.auth.authenticate(EMAIL_B, PASSWORD_B)
                all_tokens.append(token_b)
            if index % 3 == 0:
                token_c, _ = self.service.auth.authenticate(EMAIL_C, PASSWORD_C)
                all_tokens.append(token_c)

        # A member failures, lockout, reset/disable/enable: recent own auth rows.
        for _ in range(5):
            with self.assertRaises(AuthError):
                self.service.auth.authenticate(EMAIL_A_MEMBER, WRONG_SECRET_PASSWORD)
        with self.assertRaises(AuthError):
            self.service.auth.authenticate(EMAIL_A_MEMBER, PASSWORD_A_MEMBER)
        reset = self.service.auth.reset_password(
            self.tenant_a, EMAIL_A_MEMBER, NEW_PASSWORD_A_MEMBER)
        self.assertEqual(reset['status'], 'password_reset')
        disabled = self.service.auth.disable_user(self.tenant_a, EMAIL_A_MEMBER)
        self.assertEqual(disabled['status'], 'disabled')
        enabled = self.service.auth.enable_user(self.tenant_a, EMAIL_A_MEMBER)
        self.assertEqual(enabled['status'], 'enabled')

        # A mixed HTTP actions: reading manual, CSV import, duplicate skip,
        # rejected manual/CSV/delete, site+all exports, valid deletion.
        status, manual, _headers, _raw = self.request(
            'POST', '/api/pilot/readings', cookie=self.cookie_a,
            body=self.reading_body(SITE_A, '2024-01-01T00:00:00+00:00', 185000))
        self.assertEqual(status, 201, manual)
        a_manual_id = manual['reading']['id']
        csv_first = (HEADER + '\n' + self.csv_row(
            SITE_A, '2024-01-01T01:00:00+00:00', 180000) + '\n').encode('utf-8')
        status, imported, _headers, _raw = self.request(
            'POST', '/api/pilot/readings/import', cookie=self.cookie_a,
            raw=csv_first, content_type='text/csv')
        self.assertEqual(status, 201, imported)
        self.assertEqual(imported['imported'], 1)
        a_csv_id = imported['readings'][0]['id']
        status, duplicate, _headers, _raw = self.request(
            'POST', '/api/pilot/readings/import', cookie=self.cookie_a,
            raw=csv_first, content_type='text/csv')
        self.assertEqual(status, 201, duplicate)
        self.assertEqual(duplicate['imported'], 0)
        self.assertEqual(len(duplicate['duplicates']), 1)
        self.assertEqual(
            duplicate['duplicates'][0]['existing_reading_id'], a_csv_id)
        invalid_manual = self.reading_body(
            REJECTED_SITE, '2024-01-01T02:00:00+00:00', 185000)
        invalid_manual['fuel_level_l'] = -1
        status, rejected_manual, _headers, _raw = self.request(
            'POST', '/api/pilot/readings', cookie=self.cookie_a,
            body=invalid_manual)
        self.assertEqual(status, 422, rejected_manual)
        invalid_csv = (HEADER + '\n' + self.csv_row(
            REJECTED_CSV_SITE, '2024-01-01T02:00:00+00:00', -5) + '\n')
        status, rejected_csv, _headers, _raw = self.request(
            'POST', '/api/pilot/readings/import', cookie=self.cookie_a,
            raw=invalid_csv, content_type='text/csv')
        self.assertEqual(status, 422, rejected_csv)
        self.assertEqual(rejected_csv['imported'], 0)
        status, export_site, _headers, _raw = self.request(
            'GET', f'/api/pilot/sites/{SITE_A}/export.csv', cookie=self.cookie_a)
        self.assertEqual(status, 200, export_site)
        status, export_all, _headers, _raw = self.request(
            'GET', '/api/pilot/export.csv', cookie=self.cookie_a)
        self.assertEqual(status, 200, export_all)
        status, rejected_delete, _headers, _raw = self.request(
            'DELETE', f'/api/pilot/sites/{SITE_A}/readings', cookie=self.cookie_a,
            body={'confirm': REJECTED_CONFIRM})
        self.assertEqual(status, 422, rejected_delete)

        # B and C real pilot rows before A's foreign-read denial and after A's
        # newest pilot action, so interleaved/newer foreign pilot rows exist.
        status, b_first, _headers, _raw = self.request(
            'POST', '/api/pilot/readings', cookie=self.cookie_b,
            body=self.reading_body(B_SITE, '2024-01-01T00:00:00+00:00', 411111))
        self.assertEqual(status, 201, b_first)
        b_reading_id = b_first['reading']['id']
        status, c_first, _headers, _raw = self.request(
            'POST', '/api/pilot/readings', cookie=self.cookie_c,
            body=self.reading_body(C_SITE, '2024-01-01T00:00:00+00:00', 422222))
        self.assertEqual(status, 201, c_first)
        c_reading_id = c_first['reading']['id']
        status, denied, _headers, _raw = self.request(
            'GET', '/api/pilot/readings/' + b_reading_id, cookie=self.cookie_a)
        self.assertEqual(status, 404, denied)
        status, deleted, _headers, _raw = self.request(
            'DELETE', f'/api/pilot/sites/{SITE_A}/readings', cookie=self.cookie_a,
            body={'confirm': SITE_A})
        self.assertEqual(status, 200, deleted)
        self.assertEqual(deleted['deleted_count'], 2)
        for cookie, site, level, measured in (
                (self.cookie_b, B_SITE, 411112, '2024-01-01T01:00:00+00:00'),
                (self.cookie_c, C_SITE, 422223, '2024-01-01T01:00:00+00:00')):
            status, payload, _headers, _raw = self.request(
                'POST', '/api/pilot/readings', cookie=cookie,
                body=self.reading_body(site, measured, level))
            self.assertEqual(status, 201, payload)

        # A logout logs session_revoked; re-login logs login_succeeded and yields
        # the live cookie for reading its own extract.
        status, logout, _headers, _raw = self.request(
            'POST', '/api/pilot/logout', cookie=self.cookie_a)
        self.assertEqual(status, 200, logout)
        cookie_a2, token_a2 = self.login(EMAIL_A, PASSWORD_A)
        all_tokens.append(token_a2)

        # B/C foreign auth events newer than A's latest own auth event; then an
        # unknown-email null-tenant event becomes globally newest.
        for index in range(6):
            token_b, _ = self.service.auth.authenticate(EMAIL_B, PASSWORD_B)
            token_c, _ = self.service.auth.authenticate(EMAIL_C, PASSWORD_C)
            all_tokens.extend((token_b, token_c))
        with self.assertRaises(AuthError):
            self.service.auth.authenticate(UNKNOWN_EMAIL, WRONG_SECRET_PASSWORD)

        expected_items_a = self.pilot_rows_from_db(self.tenant_a)
        expected_items_b = self.pilot_rows_from_db(self.tenant_b)
        expected_items_c = self.pilot_rows_from_db(self.tenant_c)
        expected_auth_a_all = self.auth_rows_from_db(self.tenant_a)
        expected_auth_a = self.auth_rows_from_db(self.tenant_a, 100)
        expected_auth_b = self.auth_rows_from_db(self.tenant_b)
        expected_auth_c = self.auth_rows_from_db(self.tenant_c)
        self.assertGreater(len(expected_auth_a_all), 100)
        self.assertTrue(all(len(rows) < 100 for rows in
                            (expected_auth_b, expected_auth_c)))
        self.assertEqual(
            [item['action'] for item in expected_items_a],
            ['data_deletion', 'data_deletion_rejected', 'data_export_all',
             'data_export', 'csv_import_rejected', 'reading_rejected',
             'csv_import_duplicates_skipped', 'reading_csv_import',
             'reading_manual'])
        self.assertEqual(len(expected_items_b), 2)
        self.assertEqual(len(expected_items_c), 2)
        counts_before = {
            tenant: (
                len(self.pilot_rows_from_db(tenant)), len(self.auth_rows_from_db(tenant)))
            for tenant in (self.tenant_a, self.tenant_b, self.tenant_c)}

        # Default and paged A extracts: items exact newest-first own pilot rows;
        # auth_entries fixed latest 100 own rows, identical across pages, older
        # own events honestly absent (fixed documented 100 not paginated).
        default_payload, raw_default = self.audit(cookie_a2)
        page, raw_page = self.audit(cookie_a2, '?limit=3&offset=2')
        full_payload, raw_full = self.audit(cookie_a2, '?limit=500')
        self.assertEqual(default_payload['items'], expected_items_a)
        self.assertEqual(page['items'], expected_items_a[2:5])
        self.assertEqual(full_payload['items'], expected_items_a)
        self.assertEqual(len(expected_items_a), 9)
        for payload in (default_payload, page, full_payload):
            self.assert_item_shapes(payload, self.tenant_a)
            self.assertEqual(payload['auth_entries'], expected_auth_a)
        self.assertEqual(len(full_payload['auth_entries']), 100)
        self.assertEqual(expected_auth_a, expected_auth_a_all[:100])
        older_auth_events = [row['event'] for row in expected_auth_a_all[100:]]
        self.assertIn('tenant_created', older_auth_events)
        self.assertNotIn(
            'tenant_created',
            [entry['event'] for entry in full_payload['auth_entries']])
        self.assertEqual(
            [entry['event'] for entry in full_payload['auth_entries'][:12]],
            ['login_succeeded', 'session_revoked', 'tenant_access_denied',
             'user_enabled', 'user_disabled', 'password_reset', 'login_locked',
             'login_failed', 'login_failed', 'login_failed', 'login_failed',
             'login_failed'])
        events = [entry['event'] for entry in full_payload['auth_entries']]
        for event in ('tenant_access_denied', 'session_revoked', 'password_reset',
                      'user_disabled', 'user_enabled', 'login_locked', 'login_failed'):
            self.assertIn(event, events)
        self.assertEqual(events.count('tenant_access_denied'), 1)
        self.assertEqual(events.count('session_revoked'), 1)
        self.assertEqual(events.count('password_reset'), 1)
        self.assertEqual(events.count('user_disabled'), 1)
        self.assertEqual(events.count('user_enabled'), 1)
        self.assertEqual(events.count('login_locked'), 1)
        self.assertEqual(events.count('login_failed'), 5)
        for entry in full_payload['auth_entries']:
            self.assertEqual(entry['user_id'], self.user_a
                             if entry['event'] in (
                                 'login_succeeded', 'session_revoked',
                                 'tenant_access_denied')
                             else member_user_id)
        # Newest global auth row is the unknown-email null-tenant event and is
        # absent from every tenant extract (A still starts with own latest).
        newest_global = self.service.auth._db.execute(
            "SELECT event, tenant_id FROM auth_audit ORDER BY id DESC LIMIT 1"
        ).fetchone()
        self.assertIsNone(newest_global['tenant_id'])
        self.assertEqual(newest_global['event'], 'login_failed')
        self.assertEqual(expected_auth_a[0]['event'], 'login_succeeded')
        self.assertEqual(expected_auth_a[0]['user_id'], self.user_a)
        # Exact detail expectations for bounded rejection/duplicate/export/delete.
        by_action = {item['action']: item for item in full_payload['items']}
        self.assertEqual(by_action['reading_manual']['entity_id'], a_manual_id)
        self.assertEqual(by_action['reading_csv_import']['entity_id'], a_csv_id)
        self.assertEqual(
            set(by_action['csv_import_duplicates_skipped']['detail']),
            {'imported', 'duplicates', 'duplicate_rows'})
        self.assertEqual(
            by_action['csv_import_duplicates_skipped']['detail']['imported'], 0)
        self.assertEqual(
            by_action['csv_import_duplicates_skipped']['detail']['duplicates'], 1)
        self.assertEqual(
            by_action['csv_import_duplicates_skipped']['detail']
            ['duplicate_rows'][0]['existing_reading_id'], a_csv_id)
        self.assertEqual(
            by_action['reading_rejected']['detail'],
            {'reason': 'validation_failed', 'count': 1})
        self.assertEqual(
            by_action['csv_import_rejected']['detail'],
            {'reason': 'row_errors', 'count': 1})
        self.assertEqual(
            by_action['data_export']['detail'],
            {'format': 'csv', 'row_count': 2, 'site_id': SITE_A})
        self.assertEqual(
            by_action['data_export_all']['detail'],
            {'format': 'csv', 'row_count': 2, 'site_id': None})
        self.assertEqual(
            by_action['data_deletion_rejected']['detail'],
            {'reason': 'confirmation_mismatch'})
        self.assertEqual(
            set(by_action['data_deletion']['detail']),
            {'site_id', 'deleted_count', 'deleted_at'})
        self.assertEqual(by_action['data_deletion']['detail']['deleted_count'], 2)
        self.assertEqual(by_action['data_deletion']['detail']['deleted_at'],
                         by_action['data_deletion']['at'])

        # B/C exact complete own extracts (pilot items + auth under 100).
        b_payload, raw_b = self.audit(self.cookie_b, '?limit=500')
        c_payload, raw_c = self.audit(self.cookie_c, '?limit=500')
        self.assertEqual(b_payload['items'], expected_items_b)
        self.assertEqual(c_payload['items'], expected_items_c)
        self.assertEqual(b_payload['auth_entries'], expected_auth_b)
        self.assertEqual(c_payload['auth_entries'], expected_auth_c)
        for payload, tenant in ((b_payload, self.tenant_b),
                                (c_payload, self.tenant_c)):
            self.assert_item_shapes(payload, tenant)
        self.assertEqual(
            [item['action'] for item in b_payload['items']],
            ['reading_manual', 'reading_manual'])
        self.assertEqual(
            [item['action'] for item in c_payload['items']],
            ['reading_manual', 'reading_manual'])

        # No secret/token/password/CSRF/stack/sqlite/hash-chain/raw rejected
        # value leaks in any raw audit response; no foreign markers/ids/emails.
        a_texts = (raw_default, raw_page, raw_full)
        for text in a_texts:
            self.assert_no_secret_leak(text, all_tokens)
            self.assertLess(len(text), 200000)
            for marker in (
                    EMAIL_A_MEMBER, EMAIL_B, EMAIL_C, self.tenant_b, self.tenant_c,
                    self.user_b, self.user_c, B_SITE, C_SITE,
                    b_reading_id, c_reading_id):
                self.assertNotIn(marker, text)
        for text in (raw_b, raw_c):
            self.assert_no_secret_leak(text, all_tokens)
            for marker in (
                    EMAIL_A, EMAIL_A_MEMBER, self.tenant_a, self.user_a,
                    member_user_id, SITE_A, a_manual_id, a_csv_id,
                    REJECTED_SITE, REJECTED_CSV_SITE, REJECTED_CONFIRM):
                self.assertNotIn(marker, text)
        self.assertNotIn(member_user_id, raw_b)
        self.assertNotIn(member_user_id, raw_c)
        self.assertNotIn(EMAIL_A_MEMBER, raw_b)
        self.assertNotIn(EMAIL_A_MEMBER, raw_c)
        # Newest-100 own auth raw response contains no foreign user ids/emails/
        # tenant ids; B/C full auth extracts contain only own (newest global
        # null-tenant event absent everywhere).
        self.assertNotIn(EMAIL_B, raw_full)
        self.assertNotIn(EMAIL_C, raw_full)
        self.assertNotIn(EMAIL_A, raw_b)
        self.assertNotIn(EMAIL_A, raw_c)
        self.assertNotIn(UNKNOWN_EMAIL, raw_default + raw_page + raw_full)
        self.assertNotIn(UNKNOWN_EMAIL, raw_b + raw_c)
        self.assertNotIn(WRONG_SECRET_PASSWORD, raw_default + raw_page + raw_full)

        counts_after = {
            tenant: (
                len(self.pilot_rows_from_db(tenant)), len(self.auth_rows_from_db(tenant)))
            for tenant in (self.tenant_a, self.tenant_b, self.tenant_c)}
        self.assertEqual(counts_after, counts_before)
        self.assertTrue(self.service.pilot_store.verify_audit_chain()['ok'])
        self.assertTrue(self.service.auth.verify_audit_chain()['ok'])


if __name__ == '__main__':
    unittest.main()
