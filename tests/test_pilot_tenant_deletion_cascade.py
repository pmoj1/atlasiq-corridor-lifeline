"""A186 focused proof: pilot tenant data-deletion cascade completeness.

Audit summary (existing coverage cited, not duplicated):
- The only deletion route is ``DELETE /api/pilot/sites/{site_id}/readings``
  (``corridor_lifeline/mining_server.py:1573-1646``): session/Host/Origin/CSRF
  gated, exact JSON ``{"confirm":"<site_id>"}`` required, tenant and actor come
  from the session, foreign/missing/already-deleted sites return the same
  generic 404, and invalid confirmation/body paths append bounded rejection
  audit rows. The store transaction ``PilotStore.delete_site_readings``
  (``corridor_lifeline/pilot_data.py:408-443``) deletes all readings for the
  session ``tenant_id`` + ``site_id`` only, appends one ``data_deletion`` audit
  row ``{site_id, deleted_count, deleted_at}`` in the same ``BEGIN IMMEDIATE``
  transaction, and rolls back deletion if audit/quota fails. No tenant-wide,
  bulk, account, audit-redaction or backup deletion exists
  (``docs/pilot-api-wiring.md:175-188``,
  ``docs/agent-team/pilot-data-lifecycle-offboarding.md:52-88``,
  ``docs/agent-team/pilot-retention-export-deletion-checklist.md:70-96,132-182``).
- Existing coverage already proves: delete cascade to readings/sites/runway/
  export, prior reading audit retention, spoofed body actor/tenant ignored and
  repeat 404 no audit change (``tests/test_pilot_http.py:927-983``);
  confirmation/auth/Host/Origin/CSRF gating (``:985-1032``); cross-tenant
  same-name isolation, foreign/missing indistinguishable 404 and B self-delete
  (``:1034-1098``); audit-insert failure rollback (``:1100-1124``); backend
  repeat deletion (``tests/test_backend_contract.py:369-417``); A167 CSV
  export/audit after hard delete and same-named other tenant export isolation
  (``tests/test_pilot_tenant_export_isolation.py:318-456``); A72 deletion
  response/audit/DB no token/CSRF/password/PBKDF2 leak
  (``tests/test_pilot_readings_deletion_proof.py:27-115``); A179 deletion audit
  detail/response leak proof (``tests/test_pilot_audit_export_isolation.py:
  475-633``); concurrent delete serialization
  (``tests/test_a14_server_operability.py:528-570``).
- Uncovered combined delivery-bearing deletion gap covered here only, over
  synthetic temp SQLite / loopback HTTP: no existing test proves post-deletion
  runway/options/headline continuity for delivery-bearing own remaining sites
  and same-named foreign tenants (A167 checks CSV bytes only), nor delivery-
  bearing CSV+manual cascade to empty own tenant with exact repeat-deletion
  no-audit honesty, retained account/session/auth-audit evidence, and raw
  secret/stack/foreign-marker checks across success/404/audit/export/runway
  responses.

Synthetic/local only; tests-only, no production changes unless a real defect
is proven failing-first; no frontend/UI, secrets, deployment, provider calls,
package installs or buyer contact.
"""
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
import json
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline.fuel_ingestion import TEMPLATE_HEADER, parse_csv
from corridor_lifeline.mining_server import MiningService

TOKEN = 'd' * 32
PASSWORD_A = 'synthetic-A186-pass-alpha'
PASSWORD_B = 'synthetic-A186-pass-beta'
EMAIL_A = 'a186-alpha@example.invalid'
EMAIL_B = 'a186-beta@example.invalid'
SHARED_SITE = 'a186-shared-site'
REMAIN_SITE = 'a186-a-remain-site'
CSV_SITE = 'a186-csv-site'
MANUAL_SITE = 'a186-manual-site'
B_ONLY_SITE = 'a186-b-only-site'
MISSING_SITE = 'a186-never-seen-site'
HEADER = ','.join(TEMPLATE_HEADER)
STACK_MARKERS = (
    'Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError',
    'prev_hash', 'entry_hash', 'password_hash', 'token_hash', 'pbkdf2',
)


class PilotTenantDeletionCascadeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = MiningService(self.tmp.name, TOKEN, auth_iterations=1000)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.now = datetime.now(timezone.utc).replace(microsecond=0)
        self.tenant_a = self.service.auth.create_tenant('Synthetic A186 Tenant A')
        self.tenant_b = self.service.auth.create_tenant('Synthetic A186 Tenant B')
        self.service.auth.create_user(self.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        self.service.auth.create_user(self.tenant_b, EMAIL_B, PASSWORD_B, 'member')
        self.cookie_a, self.token_a = self.login(EMAIL_A, PASSWORD_A)
        self.cookie_b, self.token_b = self.login(EMAIL_B, PASSWORD_B)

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
        return resp.status, parsed, resp.headers, raw_body.decode('utf-8')

    def login(self, email, password):
        status, payload, headers, _raw = self.request(
            'POST', '/api/pilot/login', cookie='',
            body={'email': email, 'password': password})
        self.assertEqual(status, 200, payload)
        cookie = headers['Set-Cookie'].split(';', 1)[0]
        return cookie, cookie.split('=', 1)[1]

    def iso(self, hours):
        return (self.now + timedelta(hours=hours)).isoformat()

    def reading_body(self, site, measured_at, level, *, capacity=500000,
                     burn=4200, reserve=50000, delivery_at=None,
                     delivery_l=None, confirmed=False):
        body = {
            'site_id': site,
            'measured_at': measured_at,
            'tank_capacity_l': capacity,
            'fuel_level_l': level,
            'burn_lph': burn,
            'reserve_l': reserve,
        }
        if delivery_at is not None:
            body.update({
                'next_delivery_at': delivery_at,
                'next_delivery_l': delivery_l,
                'delivery_confirmed': confirmed,
            })
        return body

    def add_reading(self, cookie, body):
        status, payload, headers, _raw = self.request(
            'POST', '/api/pilot/readings', cookie=cookie, body=body)
        self.assertEqual(status, 201, payload)
        self.assertNotIn('Set-Cookie', headers)
        return payload['reading']

    @staticmethod
    def csv_row(site, measured_at, capacity, level, burn, reserve,
                delivery_at='', delivery_l='', confirmed=''):
        return ','.join(str(value) for value in (
            site, measured_at, capacity, level, burn, reserve,
            delivery_at, delivery_l, confirmed))

    def import_csv(self, cookie, rows):
        status, payload, headers, _raw = self.request(
            'POST', '/api/pilot/readings/import', cookie=cookie,
            raw='\n'.join([HEADER, *rows]) + '\n',
            content_type='text/csv')
        self.assertEqual(status, 201, payload)
        self.assertNotIn('Set-Cookie', headers)
        return payload

    def get(self, cookie, path):
        return self.request('GET', path, cookie=cookie)

    def stable_runway(self, payload):
        return {key: value for key, value in payload.items() if key != 'as_of'}

    def option(self, payload, option_id):
        matches = [item for item in payload['options']['items']
                   if item['id'] == option_id]
        self.assertEqual(len(matches), 1, (option_id, matches))
        return matches[0]

    def delete_site(self, cookie, site, body=None):
        return self.request(
            'DELETE', f'/api/pilot/sites/{site}/readings', cookie=cookie,
            body={'confirm': site} if body is None else body)

    def assert_no_secret_or_stack(self, text, *, extra=()):
        secrets = (
            PASSWORD_A, PASSWORD_B, self.token_a, self.token_b,
            self.service.csrf, 'atlasiq_pilot_session', 'Set-Cookie',
            'session_cookie', 'csrf', *STACK_MARKERS, 'Traceback', 'sqlite',
            'OperationalError', 'File "', '<', *extra,
        )
        for secret in secrets:
            self.assertNotIn(secret, text)

    def assert_foreign_absent(self, text, markers):
        for marker in markers:
            self.assertNotIn(marker, text)

    def assert_audit_chain(self):
        self.assertTrue(self.service.pilot_store.verify_audit_chain()['ok'])
        self.assertTrue(self.service.auth.verify_audit_chain()['ok'])

    def foreign_b_markers(self, ids):
        return (EMAIL_B, self.tenant_b, B_ONLY_SITE, *ids)

    def test_delivery_bearing_delete_keeps_remaining_own_and_foreign_runway_options_export(self):
        a_shared_old = self.add_reading(self.cookie_a, self.reading_body(
            SHARED_SITE, self.iso(-4), 160000))
        a_shared_latest = self.add_reading(self.cookie_a, self.reading_body(
            SHARED_SITE, self.iso(-2), 185000,
            delivery_at=self.iso(8), delivery_l=120000, confirmed=True))
        a_remain_old = self.add_reading(self.cookie_a, self.reading_body(
            REMAIN_SITE, self.iso(-5), 205000, capacity=550000, burn=4000))
        a_remain_latest = self.add_reading(self.cookie_a, self.reading_body(
            REMAIN_SITE, self.iso(-3), 200000, capacity=550000, burn=4000,
            delivery_at=self.iso(9), delivery_l=150000, confirmed=True))
        b_shared_old = self.add_reading(self.cookie_b, self.reading_body(
            SHARED_SITE, self.iso(-4), 300000, capacity=600000, burn=5000,
            reserve=60000))
        b_shared_latest = self.add_reading(self.cookie_b, self.reading_body(
            SHARED_SITE, self.iso(-2), 260000, capacity=600000, burn=5000,
            reserve=60000, delivery_at=self.iso(12), delivery_l=220000,
            confirmed=True))
        b_only = self.add_reading(self.cookie_b, self.reading_body(
            B_ONLY_SITE, self.iso(-2), 170000, capacity=500000, burn=3000,
            reserve=40000, delivery_at=self.iso(6), delivery_l=90000,
            confirmed=False))
        a_ids = [a_shared_old['id'], a_shared_latest['id'],
                 a_remain_old['id'], a_remain_latest['id']]
        b_ids = [b_shared_old['id'], b_shared_latest['id'], b_only['id']]
        deleted_ids = [a_shared_old['id'], a_shared_latest['id']]
        b_markers = self.foreign_b_markers(b_ids)
        a_markers = (EMAIL_A, self.tenant_a, REMAIN_SITE, *a_ids)

        # Pre-delete CSV exports are the byte-level foreign baseline; own
        # remaining-site export is retained across deletion of a sibling site.
        status, a_all_before, _h, a_all_before_raw = self.get(
            self.cookie_a, '/api/pilot/export.csv')
        self.assertEqual(status, 200, a_all_before)
        status, a_remain_before, _h, a_remain_before_raw = self.get(
            self.cookie_a, f'/api/pilot/sites/{REMAIN_SITE}/export.csv')
        self.assertEqual(status, 200, a_remain_before)
        status, a_shared_before, _h, a_shared_before_raw = self.get(
            self.cookie_a, f'/api/pilot/sites/{SHARED_SITE}/export.csv')
        self.assertEqual(status, 200, a_shared_before)
        status, b_all_before, _h, b_all_before_raw = self.get(
            self.cookie_b, '/api/pilot/export.csv')
        self.assertEqual(status, 200, b_all_before)
        status, b_shared_before, _h, b_shared_before_raw = self.get(
            self.cookie_b, f'/api/pilot/sites/{SHARED_SITE}/export.csv')
        self.assertEqual(status, 200, b_shared_before)
        status, b_only_before, _h, b_only_before_raw = self.get(
            self.cookie_b, f'/api/pilot/sites/{B_ONLY_SITE}/export.csv')
        self.assertEqual(status, 200, b_only_before)
        self.assertEqual(parse_csv(a_all_before_raw)[1], [])
        self.assertEqual(
            {row['site_id'] for row in parse_csv(a_all_before_raw)[0]},
            {SHARED_SITE, REMAIN_SITE})
        self.assert_no_secret_or_stack(
            a_all_before_raw + a_remain_before_raw + a_shared_before_raw,
            extra=b_markers)
        self.assert_no_secret_or_stack(
            b_all_before_raw + b_shared_before_raw + b_only_before_raw,
            extra=a_markers)

        # Pre-delete runway/options snapshots: remaining own site and B's
        # same-named/b-only delivery sites all carry confirmed/unconfirmed
        # delivery fields in runway + options before A deletes its site.
        status, a_remain_runway_before, _h, raw = self.get(
            self.cookie_a, f'/api/pilot/sites/{REMAIN_SITE}/runway')
        self.assertEqual(status, 200, a_remain_runway_before)
        self.assert_no_secret_or_stack(raw, extra=b_markers)
        self.assertEqual(
            a_remain_runway_before['runway']['hours_to_reserve'], 37.5)
        self.assertEqual(
            a_remain_runway_before['runway']
            ['hours_to_reserve_with_confirmed_delivery'], 75.0)
        a_remain_bring = self.option(
            a_remain_runway_before, 'bring_delivery_forward')
        self.assertEqual(a_remain_bring['delivery_litres'], 150000.0)
        self.assertEqual(a_remain_bring['hours_to_reserve'], 75.0)
        self.assertEqual(a_remain_bring['hours_gained'], 37.5)
        self.assertIs(a_remain_bring['delivery_confirmed'], True)
        self.assertIs(a_remain_bring['conditional_on_unconfirmed_delivery'], False)
        a_remain_stable_before = self.stable_runway(a_remain_runway_before)

        status, a_shared_runway_before, _h, raw = self.get(
            self.cookie_a, f'/api/pilot/sites/{SHARED_SITE}/runway')
        self.assertEqual(status, 200, a_shared_runway_before)
        self.assertEqual(
            a_shared_runway_before['runway']['hours_to_reserve'], 32.14)
        self.assertEqual(
            a_shared_runway_before['runway']
            ['hours_to_reserve_with_confirmed_delivery'], 60.71)
        a_shared_bring = self.option(
            a_shared_runway_before, 'bring_delivery_forward')
        self.assertEqual(a_shared_bring['delivery_litres'], 120000.0)
        self.assertEqual(a_shared_bring['hours_to_reserve'], 60.71)
        self.assertEqual(a_shared_bring['hours_gained'], 28.57)

        status, b_shared_runway_before, _h, raw = self.get(
            self.cookie_b, f'/api/pilot/sites/{SHARED_SITE}/runway')
        self.assertEqual(status, 200, b_shared_runway_before)
        self.assert_no_secret_or_stack(raw, extra=a_markers)
        self.assertEqual(
            b_shared_runway_before['runway']['hours_to_reserve'], 40.0)
        self.assertEqual(
            b_shared_runway_before['runway']
            ['hours_to_reserve_with_confirmed_delivery'], 84.0)
        b_shared_bring = self.option(
            b_shared_runway_before, 'bring_delivery_forward')
        self.assertEqual(b_shared_bring['delivery_litres'], 220000.0)
        self.assertEqual(b_shared_bring['hours_to_reserve'], 84.0)
        self.assertEqual(b_shared_bring['hours_gained'], 44.0)
        self.assertIs(b_shared_bring['delivery_confirmed'], True)
        b_shared_stable_before = self.stable_runway(b_shared_runway_before)

        status, b_only_runway_before, _h, raw = self.get(
            self.cookie_b, f'/api/pilot/sites/{B_ONLY_SITE}/runway')
        self.assertEqual(status, 200, b_only_runway_before)
        self.assert_no_secret_or_stack(raw, extra=a_markers)
        b_only_bring = self.option(
            b_only_runway_before, 'bring_delivery_forward')
        self.assertEqual(b_only_bring['delivery_litres'], 90000.0)
        self.assertIs(b_only_bring['delivery_confirmed'], False)
        self.assertIs(b_only_bring['conditional_on_unconfirmed_delivery'], True)
        b_only_stable_before = self.stable_runway(b_only_runway_before)

        status, b_sites_before, _h, _raw = self.get(self.cookie_b, '/api/pilot/sites')
        self.assertEqual(status, 200)
        status, b_readings_before, _h, _raw = self.get(
            self.cookie_b, '/api/pilot/readings?limit=500')
        self.assertEqual(status, 200)
        status, b_audit_before, _h, _raw = self.get(self.cookie_b, '/api/pilot/audit')
        self.assertEqual(status, 200)
        status, a_audit_before, _h, a_audit_before_raw = self.get(
            self.cookie_a, '/api/pilot/audit')
        self.assertEqual(status, 200)

        # Delete only A's delivery-bearing same-named site; spoofed body
        # tenant/actor fields are ignored in favor of the session identity.
        status, deleted, headers, delete_raw = self.delete_site(
            self.cookie_a, SHARED_SITE,
            body={'confirm': SHARED_SITE, 'tenant_id': self.tenant_b,
                  'actor': EMAIL_B})
        self.assertEqual(status, 200, deleted)
        self.assertNotIn('Set-Cookie', headers)
        self.assertEqual(deleted, {'status': 'deleted', 'site_id': SHARED_SITE,
                                   'deleted_count': 2})
        self.assertLess(len(delete_raw), 1024)
        self.assert_no_secret_or_stack(delete_raw, extra=b_markers)

        # A's audit retains prior reading snapshots of deleted deliveries and
        # appends exactly one own-tenant data_deletion row; auth entries stay.
        status, a_audit_after, _h, a_audit_after_raw = self.get(
            self.cookie_a, '/api/pilot/audit')
        self.assertEqual(status, 200)
        self.assertEqual(a_audit_before.get('items'), a_audit_after['items'][1:])
        self.assertEqual(a_audit_after['auth_entries'],
                         a_audit_before['auth_entries'])
        deletion = a_audit_after['items'][0]
        self.assertEqual(deletion['action'], 'data_deletion')
        self.assertEqual(deletion['tenant_id'], self.tenant_a)
        self.assertEqual(deletion['actor'], EMAIL_A)
        self.assertEqual(deletion['entity_id'], SHARED_SITE)
        self.assertEqual(
            deletion['detail'],
            {'site_id': SHARED_SITE, 'deleted_count': 2,
             'deleted_at': deletion['at']})
        self.assertNotIn(EMAIL_B, json.dumps(deletion))
        audit_blob = json.dumps(a_audit_after['items'])
        for reading_id in deleted_ids:
            self.assertIn(reading_id, audit_blob)
        self.assert_no_secret_or_stack(a_audit_after_raw, extra=b_markers)

        # Deleted delivery-bearing site disappears from own readings/sites/
        # runway/options/export; deleted reading IDs are generic 404s.
        status, a_readings_after, _h, raw = self.get(
            self.cookie_a, '/api/pilot/readings?limit=500')
        self.assertEqual(status, 200)
        self.assertEqual({item['id'] for item in a_readings_after['items']},
                         {a_remain_old['id'], a_remain_latest['id']})
        self.assert_no_secret_or_stack(raw, extra=b_markers)
        status, filtered, _h, raw = self.get(
            self.cookie_a, f'/api/pilot/readings?site_id={SHARED_SITE}')
        self.assertEqual(status, 200)
        self.assertEqual(filtered, {'items': [], 'count': 0})
        self.assert_no_secret_or_stack(raw, extra=b_markers)
        status, a_sites_after, _h, raw = self.get(self.cookie_a, '/api/pilot/sites')
        self.assertEqual(status, 200)
        self.assertEqual(a_sites_after['items'], [{
            'site_id': REMAIN_SITE, 'reading_count': 2,
            'latest_measured_at': a_remain_latest['measured_at'],
            'latest_imported_at': a_remain_latest['imported_at'],
        }])
        self.assert_no_secret_or_stack(raw, extra=b_markers)
        for reading_id in deleted_ids:
            status, payload, _h, raw = self.get(
                self.cookie_a, '/api/pilot/readings/' + reading_id)
            self.assertEqual(status, 404)
            self.assertEqual(
                {k: v for k, v in payload.items() if k != 'request_id'},
                {'error': 'Reading not found'})
            self.assert_no_secret_or_stack(raw, extra=b_markers)
        status, deleted_runway, _h, raw = self.get(
            self.cookie_a, f'/api/pilot/sites/{SHARED_SITE}/runway')
        status_m, missing_runway, _h, raw_m = self.get(
            self.cookie_a, f'/api/pilot/sites/{MISSING_SITE}/runway')
        self.assertEqual((status, status_m), (404, 404))
        self.assertEqual(
            {k: v for k, v in deleted_runway.items() if k != 'request_id'},
            {'error': 'No ingested readings for this site'})
        self.assertEqual(
            {k: v for k, v in deleted_runway.items() if k != 'request_id'},
            {k: v for k, v in missing_runway.items() if k != 'request_id'})
        self.assertNotIn('runway', deleted_runway)
        self.assertNotIn('headline', deleted_runway)
        self.assertNotIn('options', deleted_runway)
        for raw_text in (raw, raw_m):
            self.assert_no_secret_or_stack(raw_text, extra=b_markers)
        status, deleted_export, _h, raw = self.get(
            self.cookie_a, f'/api/pilot/sites/{SHARED_SITE}/export.csv')
        self.assertEqual(status, 404)
        self.assertEqual(
            {k: v for k, v in deleted_export.items() if k != 'request_id'},
            {'error': 'No ingested readings found for export'})
        self.assert_no_secret_or_stack(raw, extra=b_markers)

        # Remaining own delivery-bearing site keeps exact pre-deletion
        # runway/options and site export; all-sites export has only its rows.
        status, a_remain_runway_after, _h, raw = self.get(
            self.cookie_a, f'/api/pilot/sites/{REMAIN_SITE}/runway')
        self.assertEqual(status, 200, a_remain_runway_after)
        self.assert_no_secret_or_stack(raw, extra=b_markers)
        self.assertEqual(self.stable_runway(a_remain_runway_after),
                         a_remain_stable_before)
        a_remain_bring_after = self.option(
            a_remain_runway_after, 'bring_delivery_forward')
        self.assertEqual(a_remain_bring_after['delivery_litres'], 150000.0)
        self.assertEqual(a_remain_bring_after['hours_to_reserve'], 75.0)
        status, a_remain_after, _h, a_remain_after_raw = self.get(
            self.cookie_a, f'/api/pilot/sites/{REMAIN_SITE}/export.csv')
        self.assertEqual(status, 200, a_remain_after)
        self.assertEqual(a_remain_after_raw, a_remain_before_raw)
        self.assert_no_secret_or_stack(a_remain_after_raw, extra=b_markers)
        status, a_all_after, _h, a_all_after_raw = self.get(
            self.cookie_a, '/api/pilot/export.csv')
        self.assertEqual(status, 200, a_all_after)
        parsed_a_after, errors = parse_csv(a_all_after_raw)
        self.assertEqual(errors, [])
        self.assertEqual(len(parsed_a_after), 2)
        self.assertEqual({row['site_id'] for row in parsed_a_after}, {REMAIN_SITE})
        self.assert_no_secret_or_stack(a_all_after_raw, extra=b_markers)

        # Exact repeat deletion is 404 generic with zero audit mutation and no
        # foreign/secret/stack leak; remaining own data stays intact.
        status, a_audit_before_repeat, _h, _raw = self.get(
            self.cookie_a, '/api/pilot/audit')
        self.assertEqual(status, 200)
        status, repeat, headers, repeat_raw = self.delete_site(
            self.cookie_a, SHARED_SITE)
        self.assertEqual(status, 404, repeat)
        self.assertNotIn('Set-Cookie', headers)
        self.assertEqual(
            {k: v for k, v in repeat.items() if k != 'request_id'},
            {'error': 'No ingested readings for this site'})
        self.assertLess(len(repeat_raw), 1024)
        self.assert_no_secret_or_stack(repeat_raw, extra=b_markers)
        status, a_audit_repeat, _h, _raw = self.get(
            self.cookie_a, '/api/pilot/audit')
        self.assertEqual(status, 200)
        self.assertEqual(a_audit_repeat, a_audit_before_repeat)
        status, a_remain_repeat, _h, _raw = self.get(
            self.cookie_a, '/api/pilot/readings?limit=500')
        self.assertEqual(status, 200)
        self.assertEqual(a_remain_repeat['items'], a_readings_after['items'])

        # Same-named foreign tenant B audit is untouched by A's delete and
        # exports/runway below never surface A data or add deletion rows.
        status, b_audit_after, _h, b_audit_after_raw = self.get(
            self.cookie_b, '/api/pilot/audit')
        self.assertEqual(status, 200)
        self.assertEqual(b_audit_after, b_audit_before)
        self.assertNotIn('data_deletion',
                         [item['action'] for item in b_audit_after['items']])
        self.assert_no_secret_or_stack(b_audit_after_raw, extra=a_markers)
        status, b_all_after, _h, b_all_after_raw = self.get(
            self.cookie_b, '/api/pilot/export.csv')
        self.assertEqual(status, 200, b_all_after)
        status, b_shared_after, _h, b_shared_after_raw = self.get(
            self.cookie_b, f'/api/pilot/sites/{SHARED_SITE}/export.csv')
        self.assertEqual(status, 200, b_shared_after)
        status, b_only_after, _h, b_only_after_raw = self.get(
            self.cookie_b, f'/api/pilot/sites/{B_ONLY_SITE}/export.csv')
        self.assertEqual(status, 200, b_only_after)
        self.assertEqual(b_all_after_raw, b_all_before_raw)
        self.assertEqual(b_shared_after_raw, b_shared_before_raw)
        self.assertEqual(b_only_after_raw, b_only_before_raw)
        for raw_text in (b_all_after_raw, b_shared_after_raw, b_only_after_raw):
            self.assert_no_secret_or_stack(raw_text, extra=a_markers)
        status, b_shared_runway_after, _h, raw = self.get(
            self.cookie_b, f'/api/pilot/sites/{SHARED_SITE}/runway')
        self.assertEqual(status, 200, b_shared_runway_after)
        self.assert_no_secret_or_stack(raw, extra=a_markers)
        self.assertEqual(self.stable_runway(b_shared_runway_after),
                         b_shared_stable_before)
        status, b_only_runway_after, _h, raw = self.get(
            self.cookie_b, f'/api/pilot/sites/{B_ONLY_SITE}/runway')
        self.assertEqual(status, 200, b_only_runway_after)
        self.assert_no_secret_or_stack(raw, extra=a_markers)
        self.assertEqual(self.stable_runway(b_only_runway_after),
                         b_only_stable_before)
        status, b_sites_after, _h, _raw = self.get(self.cookie_b, '/api/pilot/sites')
        status, b_readings_after, _h, _raw = self.get(
            self.cookie_b, '/api/pilot/readings?limit=500')
        self.assertEqual(status, 200)
        self.assertEqual(b_sites_after, b_sites_before)
        self.assertEqual(b_readings_after, b_readings_before)
        self.assertEqual({item['id'] for item in b_readings_after['items']},
                         set(b_ids))
        status, session_a, _h, _raw = self.get(self.cookie_a, '/api/pilot/session')
        status_b, session_b, _h, _raw = self.get(self.cookie_b, '/api/pilot/session')
        self.assertEqual((status, status_b), (200, 200))
        self.assertEqual(session_a['principal']['tenant_id'], self.tenant_a)
        self.assertEqual(session_b['principal']['tenant_id'], self.tenant_b)
        self.assert_audit_chain()

    def test_all_own_delivery_sites_deleted_csv_manual_cascade_repeat_and_honesty(self):
        csv_rows = [
            self.csv_row(CSV_SITE, self.iso(-4), 500000, 160000, 4200, 50000),
            self.csv_row(CSV_SITE, self.iso(-2), 500000, 180000, 4200, 50000,
                         self.iso(8), 110000, 'yes'),
        ]
        imported = self.import_csv(self.cookie_a, csv_rows)
        self.assertEqual(imported['imported'], 2)
        self.assertEqual(imported['sites'], [CSV_SITE])
        csv_ids = [item['id'] for item in imported['readings']]
        manual = self.add_reading(self.cookie_a, self.reading_body(
            MANUAL_SITE, self.iso(-3), 200000, capacity=550000, burn=4000,
            delivery_at=self.iso(9), delivery_l=150000, confirmed=True))
        a_ids = [*csv_ids, manual['id']]
        b_csv_same = self.add_reading(self.cookie_b, self.reading_body(
            CSV_SITE, self.iso(-2), 260000, capacity=600000, burn=5000,
            reserve=60000, delivery_at=self.iso(12), delivery_l=220000,
            confirmed=True))
        b_manual_same = self.add_reading(self.cookie_b, self.reading_body(
            MANUAL_SITE, self.iso(-2), 170000, capacity=500000, burn=3000,
            reserve=40000, delivery_at=self.iso(6), delivery_l=90000,
            confirmed=False))
        b_only = self.add_reading(self.cookie_b, self.reading_body(
            B_ONLY_SITE, self.iso(-1), 190000, capacity=500000, burn=4200,
            reserve=50000))
        b_ids = [b_csv_same['id'], b_manual_same['id'], b_only['id']]
        b_markers = self.foreign_b_markers(b_ids)
        a_markers = (EMAIL_A, self.tenant_a, *a_ids)

        # A pre-delete exports (append export audit rows) then baseline audit.
        status, a_csv_export_before, _h, a_csv_export_before_raw = self.get(
            self.cookie_a, f'/api/pilot/sites/{CSV_SITE}/export.csv')
        self.assertEqual(status, 200, a_csv_export_before)
        status, a_all_export_before, _h, _raw = self.get(
            self.cookie_a, '/api/pilot/export.csv')
        self.assertEqual(status, 200, a_all_export_before)
        status, a_csv_runway_before, _h, raw = self.get(
            self.cookie_a, f'/api/pilot/sites/{CSV_SITE}/runway')
        self.assertEqual(status, 200, a_csv_runway_before)
        self.assert_no_secret_or_stack(raw, extra=b_markers)
        self.assertEqual(
            a_csv_runway_before['runway']['hours_to_reserve'], 30.95)
        self.assertEqual(
            a_csv_runway_before['runway']
            ['hours_to_reserve_with_confirmed_delivery'], 57.14)
        csv_bring_before = self.option(
            a_csv_runway_before, 'bring_delivery_forward')
        self.assertEqual(csv_bring_before['delivery_litres'], 110000.0)
        self.assertEqual(csv_bring_before['hours_to_reserve'], 57.14)
        self.assertEqual(csv_bring_before['hours_gained'], 26.19)
        self.assertIs(csv_bring_before['delivery_confirmed'], True)
        a_csv_stable_before = self.stable_runway(a_csv_runway_before)
        status, a_manual_runway_before, _h, _raw = self.get(
            self.cookie_a, f'/api/pilot/sites/{MANUAL_SITE}/runway')
        self.assertEqual(status, 200, a_manual_runway_before)
        status, a_sites_before, _h, raw = self.get(self.cookie_a, '/api/pilot/sites')
        self.assertEqual(status, 200)
        self.assertEqual(
            {site['site_id']: site['reading_count'] for site in a_sites_before['items']},
            {CSV_SITE: 2, MANUAL_SITE: 1})
        self.assert_no_secret_or_stack(raw, extra=b_markers)
        status, a_readings_before, _h, _raw = self.get(
            self.cookie_a, '/api/pilot/readings?limit=500')
        self.assertEqual(status, 200)
        self.assertEqual({item['id'] for item in a_readings_before['items']},
                         set(a_ids))
        status, a_audit_before, _h, _raw = self.get(self.cookie_a, '/api/pilot/audit')
        self.assertEqual(status, 200)
        status, a_session_before, _h, _raw = self.get(
            self.cookie_a, '/api/pilot/session')
        self.assertEqual(status, 200)

        # B baseline before any A deletion.
        status, b_all_before, _h, b_all_before_raw = self.get(
            self.cookie_b, '/api/pilot/export.csv')
        self.assertEqual(status, 200)
        status, b_csv_before, _h, b_csv_before_raw = self.get(
            self.cookie_b, f'/api/pilot/sites/{CSV_SITE}/export.csv')
        self.assertEqual(status, 200)
        status, b_manual_before, _h, b_manual_before_raw = self.get(
            self.cookie_b, f'/api/pilot/sites/{MANUAL_SITE}/export.csv')
        self.assertEqual(status, 200)
        status, b_only_before, _h, b_only_before_raw = self.get(
            self.cookie_b, f'/api/pilot/sites/{B_ONLY_SITE}/export.csv')
        self.assertEqual(status, 200)
        for raw_text in (b_all_before_raw, b_csv_before_raw,
                         b_manual_before_raw, b_only_before_raw):
            self.assert_no_secret_or_stack(raw_text, extra=a_markers)
        status, b_csv_runway_before, _h, raw = self.get(
            self.cookie_b, f'/api/pilot/sites/{CSV_SITE}/runway')
        self.assertEqual(status, 200)
        self.assert_no_secret_or_stack(raw, extra=a_markers)
        status, b_manual_runway_before, _h, raw = self.get(
            self.cookie_b, f'/api/pilot/sites/{MANUAL_SITE}/runway')
        self.assertEqual(status, 200)
        self.assert_no_secret_or_stack(raw, extra=a_markers)
        status, b_only_runway_before, _h, raw = self.get(
            self.cookie_b, f'/api/pilot/sites/{B_ONLY_SITE}/runway')
        self.assertEqual(status, 200)
        self.assert_no_secret_or_stack(raw, extra=a_markers)
        status, b_sites_before, _h, _raw = self.get(self.cookie_b, '/api/pilot/sites')
        status, b_readings_before, _h, _raw = self.get(
            self.cookie_b, '/api/pilot/readings?limit=500')
        status, b_audit_before, _h, _raw = self.get(self.cookie_b, '/api/pilot/audit')
        self.assertEqual(status, 200)

        # First delete: A manual delivery site only; CSV delivery site remains
        # complete and its runway/options/export stay identical.
        status, deleted_one, headers, raw = self.delete_site(
            self.cookie_a, MANUAL_SITE)
        self.assertEqual(status, 200, deleted_one)
        self.assertNotIn('Set-Cookie', headers)
        self.assertEqual(deleted_one, {
            'status': 'deleted', 'site_id': MANUAL_SITE, 'deleted_count': 1})
        self.assert_no_secret_or_stack(raw, extra=b_markers)
        status, a_sites_mid, _h, _raw = self.get(self.cookie_a, '/api/pilot/sites')
        self.assertEqual(
            [(site['site_id'], site['reading_count']) for site in a_sites_mid['items']],
            [(CSV_SITE, 2)])
        status, a_csv_runway_mid, _h, raw = self.get(
            self.cookie_a, f'/api/pilot/sites/{CSV_SITE}/runway')
        self.assertEqual(status, 200)
        self.assert_no_secret_or_stack(raw, extra=b_markers)
        self.assertEqual(self.stable_runway(a_csv_runway_mid),
                         a_csv_stable_before)
        status, a_csv_mid, _h, a_csv_mid_raw = self.get(
            self.cookie_a, f'/api/pilot/sites/{CSV_SITE}/export.csv')
        self.assertEqual(status, 200)
        self.assertEqual(a_csv_mid_raw, a_csv_export_before_raw)
        self.assert_no_secret_or_stack(a_csv_mid_raw, extra=b_markers)
        status, manual_runway_mid, _h, raw = self.get(
            self.cookie_a, f'/api/pilot/sites/{MANUAL_SITE}/runway')
        self.assertEqual(status, 404)
        self.assertEqual(
            {k: v for k, v in manual_runway_mid.items() if k != 'request_id'},
            {'error': 'No ingested readings for this site'})
        self.assert_no_secret_or_stack(raw, extra=b_markers)

        # Second delete: A's remaining delivery-bearing CSV site; A is now
        # empty across readings/sites/runway/options/export.
        status, deleted_two, _h, raw = self.delete_site(
            self.cookie_a, CSV_SITE)
        self.assertEqual(status, 200, deleted_two)
        self.assertEqual(deleted_two, {
            'status': 'deleted', 'site_id': CSV_SITE, 'deleted_count': 2})
        self.assert_no_secret_or_stack(raw, extra=b_markers)
        status, a_sites_after, _h, _raw = self.get(self.cookie_a, '/api/pilot/sites')
        self.assertEqual(a_sites_after, {'items': [], 'count': 0})
        status, a_readings_after, _h, raw = self.get(
            self.cookie_a, '/api/pilot/readings?limit=500')
        self.assertEqual(a_readings_after, {'items': [], 'count': 0})
        self.assert_no_secret_or_stack(raw, extra=b_markers)
        for site in (CSV_SITE, MANUAL_SITE):
            status, payload, _h, raw = self.get(
                self.cookie_a, f'/api/pilot/sites/{site}/runway')
            self.assertEqual(status, 404)
            self.assertEqual(
                {k: v for k, v in payload.items() if k != 'request_id'},
                {'error': 'No ingested readings for this site'})
            self.assert_no_secret_or_stack(raw, extra=b_markers)
            status, payload, _h, raw = self.get(
                self.cookie_a, f'/api/pilot/sites/{site}/export.csv')
            self.assertEqual(status, 404)
            self.assertEqual(
                {k: v for k, v in payload.items() if k != 'request_id'},
                {'error': 'No ingested readings found for export'})
            self.assert_no_secret_or_stack(raw, extra=b_markers)
        status, all_export_empty, _h, raw = self.get(
            self.cookie_a, '/api/pilot/export.csv')
        self.assertEqual(status, 404)
        self.assertEqual(
            {k: v for k, v in all_export_empty.items() if k != 'request_id'},
            {'error': 'No ingested readings found for export'})
        self.assert_no_secret_or_stack(raw, extra=b_markers)

        # Audit trail retained: both data_deletion rows newest-first with own
        # actor/details; prior export/reading rows and snapshots of every
        # deleted reading stay; auth entries/session/tenant remain (no tenant
        # or account deletion exists in the documented deletion route).
        status, a_audit_after, _h, raw = self.get(self.cookie_a, '/api/pilot/audit')
        self.assertEqual(status, 200)
        self.assert_no_secret_or_stack(raw, extra=b_markers)
        self.assertEqual(
            [item['action'] for item in a_audit_after['items'][:3]],
            ['data_deletion', 'data_export', 'data_deletion'])
        first, mid_export, second = a_audit_after['items'][:3]
        self.assertEqual(mid_export['entity_id'], CSV_SITE)
        self.assertEqual(mid_export['tenant_id'], self.tenant_a)
        self.assertEqual(second['entity_id'], MANUAL_SITE)
        self.assertEqual(second['detail']['deleted_count'], 1)
        self.assertEqual(first['entity_id'], CSV_SITE)
        self.assertEqual(first['detail']['deleted_count'], 2)
        for entry in (first, second):
            self.assertEqual(entry['tenant_id'], self.tenant_a)
            self.assertEqual(entry['actor'], EMAIL_A)
            self.assertEqual(entry['detail']['deleted_at'], entry['at'])
        self.assertEqual(a_audit_after['items'][3:], a_audit_before['items'])
        self.assertEqual(a_audit_after['auth_entries'],
                         a_audit_before['auth_entries'])
        audit_blob = json.dumps(a_audit_after['items'])
        for reading_id in a_ids:
            self.assertIn(reading_id, audit_blob)
        self.assertEqual(
            [item['action'] for item in a_audit_after['items']].count(
                'data_export'), 2)
        self.assertEqual(
            [item['action'] for item in a_audit_after['items']].count(
                'data_export_all'), 1)
        status, a_session_after, _h, raw = self.get(
            self.cookie_a, '/api/pilot/session')
        self.assertEqual(status, 200)
        self.assertEqual(a_session_after, a_session_before)
        self.assert_no_secret_or_stack(raw, extra=b_markers)

        # Repeat deletion of both already-deleted sites is generic 404 with no
        # audit row, no partial success, and no secret/foreign leak.
        for site in (MANUAL_SITE, CSV_SITE):
            status, payload, headers, raw = self.delete_site(
                self.cookie_a, site)
            self.assertEqual(status, 404, payload)
            self.assertNotIn('Set-Cookie', headers)
            self.assertEqual(
                {k: v for k, v in payload.items() if k != 'request_id'},
                {'error': 'No ingested readings for this site'})
            self.assert_no_secret_or_stack(raw, extra=b_markers)
        status, a_audit_repeat, _h, _raw = self.get(
            self.cookie_a, '/api/pilot/audit')
        self.assertEqual(a_audit_repeat, a_audit_after)
        self.assertEqual(
            len([item for item in a_audit_repeat['items']
                 if item['action'] == 'data_deletion']), 2)

        # B audit is checked before B's own post-deletion export reads append
        # their export audit rows; A's cascade added no B side effect at all.
        status, b_audit_after, _h, b_audit_after_raw = self.get(
            self.cookie_b, '/api/pilot/audit')
        self.assertEqual(status, 200)
        self.assertEqual(b_audit_after, b_audit_before)
        self.assertNotIn('data_deletion',
                         [item['action'] for item in b_audit_after['items']])
        self.assert_no_secret_or_stack(b_audit_after_raw, extra=a_markers)

        # B (same-named CSV/manual delivery sites + b-only) is unchanged across
        # A's full deletion cascade in export bytes, runway/options snapshots,
        # sites/readings, and still has no data_deletion row.
        status, b_all_after, _h, raw = self.get(
            self.cookie_b, '/api/pilot/export.csv')
        self.assertEqual(status, 200)
        status, b_csv_after, _h, raw_csv = self.get(
            self.cookie_b, f'/api/pilot/sites/{CSV_SITE}/export.csv')
        self.assertEqual(status, 200)
        status, b_manual_after, _h, raw_manual = self.get(
            self.cookie_b, f'/api/pilot/sites/{MANUAL_SITE}/export.csv')
        self.assertEqual(status, 200)
        status, b_only_after, _h, raw_only = self.get(
            self.cookie_b, f'/api/pilot/sites/{B_ONLY_SITE}/export.csv')
        self.assertEqual(status, 200)
        self.assertEqual(raw, b_all_before_raw)
        self.assertEqual(raw_csv, b_csv_before_raw)
        self.assertEqual(raw_manual, b_manual_before_raw)
        self.assertEqual(raw_only, b_only_before_raw)
        for raw_text in (raw, raw_csv, raw_manual, raw_only):
            self.assert_no_secret_or_stack(raw_text, extra=a_markers)
        status, b_csv_runway_after, _h, raw = self.get(
            self.cookie_b, f'/api/pilot/sites/{CSV_SITE}/runway')
        self.assertEqual(status, 200)
        self.assert_no_secret_or_stack(raw, extra=a_markers)
        self.assertEqual(self.stable_runway(b_csv_runway_after),
                         self.stable_runway(b_csv_runway_before))
        status, b_manual_runway_after, _h, raw = self.get(
            self.cookie_b, f'/api/pilot/sites/{MANUAL_SITE}/runway')
        self.assertEqual(status, 200)
        self.assert_no_secret_or_stack(raw, extra=a_markers)
        self.assertEqual(self.stable_runway(b_manual_runway_after),
                         self.stable_runway(b_manual_runway_before))
        status, b_only_runway_after, _h, raw = self.get(
            self.cookie_b, f'/api/pilot/sites/{B_ONLY_SITE}/runway')
        self.assertEqual(status, 200)
        self.assert_no_secret_or_stack(raw, extra=a_markers)
        self.assertEqual(self.stable_runway(b_only_runway_after),
                         self.stable_runway(b_only_runway_before))
        status, b_sites_after, _h, _raw = self.get(self.cookie_b, '/api/pilot/sites')
        self.assertEqual(status, 200)
        status, b_readings_after, _h, _raw = self.get(
            self.cookie_b, '/api/pilot/readings?limit=500')
        self.assertEqual(status, 200)
        self.assertEqual(b_sites_after, b_sites_before)
        self.assertEqual(b_readings_after, b_readings_before)
        self.assert_audit_chain()


if __name__ == '__main__':
    unittest.main()
