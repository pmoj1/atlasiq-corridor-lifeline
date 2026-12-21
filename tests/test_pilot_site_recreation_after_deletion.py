"""A196 focused proof: pilot site re-creation after deletion honesty.

Audit summary (existing coverage cited, not duplicated):
- Pilot sites are implicit from validated reading ``site_id`` values (no site
  create/update/rename/archive API; A91 ``tests/test_pilot_site_lifecycle.py:
  108-148``, A172 ``tests/test_pilot_site_validation_honesty.py:168-477``).
  Delivery fields are optional per-reading snapshot fields with no standalone
  delivery record/delete API (A168 ``tests/test_pilot_delivery_idempotency.py:
  163-347``; A192 evidence-only DONE; ``pilot_data.py:132-146``).
- The only deletion route is exact-confirm ``DELETE /api/pilot/sites/{site_id}/
  readings`` (``mining_server.py:1573-1646``), backed by tenant+site-scoped
  ``PilotStore.delete_site_readings`` (``pilot_data.py:408-443``) which deletes
  all readings for one session tenant/site and appends one own-tenant
  ``data_deletion`` audit row. A184 ``tests/test_pilot_cli_readings_deletion_flags.py:
  243-518`` proves CLI has no delete command and post-deletion CLI reads are
  honest; A186 ``tests/test_pilot_tenant_deletion_cascade.py:214-828`` proves
  delivery-bearing deletion cascade, remaining own/foreign runway/options/export
  continuity, generic foreign/missing/repeat 404s, retained audit snapshots and
  no secret/foreign leak; A72 ``tests/test_pilot_readings_deletion_proof.py:
  27-115``, A167 ``tests/test_pilot_tenant_export_isolation.py:318-456`` and
  A179 ``tests/test_pilot_audit_export_isolation.py:475-633`` cover deletion
  audit/export isolation and leak safety; A190 audit immutability proves audit
  GET is a read-only copy.
- Uncovered combined re-creation gap covered here only, synthetic temp SQLite /
  loopback HTTP: no existing test deletes a site (including its delivery-bearing
  readings), then **creates the same site id again** (manual and CSV) and proves
  the site is clean with only the new reading/delivery, no old reading IDs or old
  deleted delivery values resurrected into readings/sites/runway/options/export,
  CSV duplicate identity treats exact old rows as fresh new rows with distinct
  IDs, audit remains append-only (old reading snapshots + data_deletion + new
  reading rows; no duplicate/confused deletion), same-named other tenant stays
  untouched, unknown/foreign/repeat deletion attempts are honest generic 404s,
  and all JSON responses are strict finite (no NaN/Infinity/secret/stack/foreign
  leak).

Synthetic/local only; tests-only unless a real defect is proven failing-first;
no frontend/UI, secrets, deployment, provider calls, package installs or buyer
contact.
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

TOKEN = 'r' * 32
PASSWORD_A = 'synthetic-A196-pass-alpha'
PASSWORD_B = 'synthetic-A196-pass-beta'
EMAIL_A = 'a196-alpha@example.invalid'
EMAIL_B = 'a196-beta@example.invalid'
RECREATE_SITE = 'a196-recreated-site'
KEEP_SITE = 'a196-keep-site'
PRIVATE_A_SITE = 'a196-private-a-site'
B_ONLY_SITE = 'a196-b-only-site'
CSV_SITE = 'a196-csv-recreated-site'
UNKNOWN_SITE = 'a196-never-seen-site'
HEADER = ','.join(TEMPLATE_HEADER)
STACK_MARKERS = (
    'Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError',
    'prev_hash', 'entry_hash', 'password_hash', 'token_hash', 'pbkdf2',
    'NaN', 'Infinity', '-Infinity',
)


def strict_json_loads(text):
    return json.loads(
        text, parse_constant=lambda value: (_ for _ in ()).throw(
            ValueError('Non-finite JSON constant: ' + value)))


class PilotSiteRecreationAfterDeletionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = MiningService(self.tmp.name, TOKEN, auth_iterations=1000)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.now = datetime.now(timezone.utc).replace(microsecond=0)
        self.tenant_a = self.service.auth.create_tenant('Synthetic A196 Tenant A')
        self.tenant_b = self.service.auth.create_tenant('Synthetic A196 Tenant B')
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
        text = raw_body.decode('utf-8')
        ctype = resp.headers.get('Content-Type') or ''
        if 'json' in ctype and raw_body:
            parsed = strict_json_loads(text)
            self.assertTrue(json.dumps(parsed, allow_nan=False))
        else:
            parsed = raw_body
        return resp.status, parsed, resp.headers, text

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

    @staticmethod
    def csv_row(site, measured_at, capacity, level, burn, reserve,
                delivery_at='', delivery_l='', confirmed=''):
        return ','.join(str(value) for value in (
            site, measured_at, capacity, level, burn, reserve,
            delivery_at, delivery_l, confirmed))

    def import_csv(self, cookie, rows):
        status, payload, headers, raw = self.request(
            'POST', '/api/pilot/readings/import', cookie=cookie,
            raw='\n'.join([HEADER, *rows]) + '\n',
            content_type='text/csv')
        self.assertEqual(status, 201, payload)
        self.assertNotIn('Set-Cookie', headers)
        self.assert_no_secret(raw)
        return payload

    def add_manual(self, cookie, body):
        status, payload, headers, raw = self.request(
            'POST', '/api/pilot/readings', cookie=cookie, body=body)
        self.assertEqual(status, 201, payload)
        self.assertNotIn('Set-Cookie', headers)
        self.assert_no_secret(raw)
        return payload

    def get(self, cookie, path):
        return self.request('GET', path, cookie=cookie)

    def delete_site(self, cookie, site, *, body=None, raw=None):
        return self.request(
            'DELETE', f'/api/pilot/sites/{site}/readings', cookie=cookie,
            body=({'confirm': site} if body is None and raw is None else body),
            raw=raw)

    def option(self, payload, option_id):
        matches = [item for item in payload['options']['items']
                   if item['id'] == option_id]
        self.assertEqual(len(matches), 1, (option_id, matches))
        return matches[0]

    def stable(self, payload):
        return {key: value for key, value in payload.items() if key != 'as_of'}

    def assert_no_secret(self, text, extra=()):
        for marker in (
                PASSWORD_A, PASSWORD_B, self.token_a, self.token_b,
                self.service.csrf, 'atlasiq_pilot_session', 'Set-Cookie',
                'session_cookie', 'csrf', *STACK_MARKERS, '<', *extra):
            self.assertNotIn(marker, text)

    def assert_generic_404(self, response, error, *, extra=()):
        status, payload, headers, raw = response
        self.assertEqual(status, 404, payload)
        self.assertNotIn('Set-Cookie', headers)
        self.assertEqual(set(payload), {'error', 'request_id'})
        self.assertEqual(payload['error'], error)
        self.assertLess(len(raw), 1024)
        self.assert_no_secret(raw, extra)
        return payload

    def snapshot_tenant(self, cookie, tenant):
        return {
            'sites': self.get(cookie, '/api/pilot/sites')[1],
            'readings': self.get(cookie, '/api/pilot/readings?limit=500')[1],
            'audit': self.get(cookie, '/api/pilot/audit')[1],
            'session': self.get(cookie, '/api/pilot/session')[1],
        }

    def test_manual_recreation_after_delete_is_clean_no_resurrection_or_foreign_leak(self):
        a_old_no_delivery = self.add_manual(self.cookie_a, self.reading_body(
            RECREATE_SITE, self.iso(-5), 170000))['reading']
        a_old_delivery = self.add_manual(self.cookie_a, self.reading_body(
            RECREATE_SITE, self.iso(-3), 185000,
            delivery_at=self.iso(7), delivery_l=120000,
            confirmed=True))['reading']
        a_keep = self.add_manual(self.cookie_a, self.reading_body(
            KEEP_SITE, self.iso(-3), 200000, capacity=550000, burn=4000,
            delivery_at=self.iso(9), delivery_l=150000,
            confirmed=True))['reading']
        b_same_old = self.add_manual(self.cookie_b, self.reading_body(
            RECREATE_SITE, self.iso(-4), 300000, capacity=600000, burn=5000,
            reserve=60000))['reading']
        b_same = self.add_manual(self.cookie_b, self.reading_body(
            RECREATE_SITE, self.iso(-2), 260000, capacity=600000, burn=5000,
            reserve=60000, delivery_at=self.iso(12), delivery_l=220000,
            confirmed=True))['reading']
        b_only = self.add_manual(self.cookie_b, self.reading_body(
            B_ONLY_SITE, self.iso(-2), 170000, capacity=500000, burn=3000,
            reserve=40000, delivery_at=self.iso(6), delivery_l=90000,
            confirmed=False))['reading']
        old_ids = [a_old_no_delivery['id'], a_old_delivery['id']]
        b_ids = [b_same_old['id'], b_same['id'], b_only['id']]
        b_markers = (EMAIL_B, self.tenant_b, B_ONLY_SITE, *b_ids)

        # Baseline foreign B and A keep-site runway/options + exports/audit.
        status, b_export_before, _h, b_export_before_raw = self.get(
            self.cookie_b, '/api/pilot/export.csv')
        self.assertEqual(status, 200)
        self.assert_no_secret(b_export_before_raw)
        b_before = self.snapshot_tenant(self.cookie_b, self.tenant_b)
        status, b_runway_before, _h, raw = self.get(
            self.cookie_b, f'/api/pilot/sites/{RECREATE_SITE}/runway')
        self.assertEqual(status, 200)
        self.assert_no_secret(raw, (EMAIL_A, self.tenant_a, *old_ids))
        b_stable_before = self.stable(b_runway_before)
        status, a_keep_runway_before, _h, raw = self.get(
            self.cookie_a, f'/api/pilot/sites/{KEEP_SITE}/runway')
        self.assertEqual(status, 200)
        self.assert_no_secret(raw, b_markers)
        a_keep_stable_before = self.stable(a_keep_runway_before)

        # Delete A's delivery-bearing recreated-site (2 readings); both IDs are
        # gone, old snapshots stay in audit, and A/B other data is unaffected.
        status, deleted, headers, raw = self.delete_site(
            self.cookie_a, RECREATE_SITE)
        self.assertEqual(status, 200, deleted)
        self.assertNotIn('Set-Cookie', headers)
        self.assertEqual(deleted, {'status': 'deleted', 'site_id': RECREATE_SITE,
                                   'deleted_count': 2})
        self.assert_no_secret(raw, b_markers)
        for old_id in old_ids:
            response = self.get(self.cookie_a, '/api/pilot/readings/' + old_id)
            self.assertEqual(self.assert_generic_404(
                response, 'Reading not found', extra=b_markers)['error'],
                'Reading not found')
        deleted_runway = self.assert_generic_404(
            self.get(self.cookie_a, f'/api/pilot/sites/{RECREATE_SITE}/runway'),
            'No ingested readings for this site', extra=b_markers)
        unknown_runway = self.assert_generic_404(
            self.get(self.cookie_a, f'/api/pilot/sites/{UNKNOWN_SITE}/runway'),
            'No ingested readings for this site', extra=b_markers)
        self.assertEqual(
            {k: v for k, v in deleted_runway.items() if k != 'request_id'},
            {k: v for k, v in unknown_runway.items() if k != 'request_id'})
        self.assert_generic_404(
            self.get(self.cookie_a, f'/api/pilot/sites/{RECREATE_SITE}/export.csv'),
            'No ingested readings found for export', extra=b_markers)
        # Repeat deletion before re-creation is generic 404 with audit unchanged.
        status, a_audit_deleted, _h, _raw = self.get(
            self.cookie_a, '/api/pilot/audit')
        self.assertEqual(status, 200)
        repeat_deleted = self.assert_generic_404(
            self.delete_site(self.cookie_a, RECREATE_SITE),
            'No ingested readings for this site', extra=b_markers)
        unknown_deleted = self.assert_generic_404(
            self.delete_site(self.cookie_a, UNKNOWN_SITE),
            'No ingested readings for this site', extra=b_markers)
        self.assertEqual(
            {k: v for k, v in repeat_deleted.items() if k != 'request_id'},
            {k: v for k, v in unknown_deleted.items() if k != 'request_id'})
        status, a_audit_after_repeat, _h, _raw = self.get(
            self.cookie_a, '/api/pilot/audit')
        self.assertEqual(a_audit_after_repeat, a_audit_deleted)
        deletions = [item for item in a_audit_deleted['items']
                     if item['action'] == 'data_deletion']
        self.assertEqual(len(deletions), 1)
        self.assertEqual(deletions[0]['entity_id'], RECREATE_SITE)
        self.assertEqual(deletions[0]['detail']['deleted_count'], 2)
        for old_id in old_ids:
            self.assertIn(old_id, json.dumps(a_audit_deleted['items']))
        status, b_audit_during, _h, b_audit_during_raw = self.get(
            self.cookie_b, '/api/pilot/audit')
        self.assertEqual(status, 200)
        self.assertEqual(b_audit_during, b_before['audit'])
        self.assert_not_in_foreign(b_audit_during_raw, (EMAIL_A, self.tenant_a, *old_ids))
        # Recreate same site id via manual reading with no delivery; only the
        # new reading exists and no old deleted delivery or count survives.
        recreated = self.add_manual(self.cookie_a, self.reading_body(
            RECREATE_SITE, self.iso(-1), 200000, capacity=500000, burn=4000,
            reserve=50000))['reading']
        new_id = recreated['id']
        self.assertNotIn(new_id, old_ids)
        self.assertEqual(recreated['site_id'], RECREATE_SITE)
        self.assertEqual(recreated['tenant_id'], self.tenant_a)
        self.assertIsNone(recreated['next_delivery_at'])
        self.assertIsNone(recreated['next_delivery_l'])
        self.assertIs(recreated['delivery_confirmed'], False)
        status, sites_after, _h, raw = self.get(self.cookie_a, '/api/pilot/sites')
        self.assertEqual(status, 200)
        self.assert_no_secret(raw, b_markers)
        by_site = {item['site_id']: item for item in sites_after['items']}
        self.assertEqual(
            {site: item['reading_count'] for site, item in by_site.items()},
            {KEEP_SITE: 1, RECREATE_SITE: 1})
        status, readings_after, _h, raw = self.get(
            self.cookie_a, '/api/pilot/readings?limit=500')
        self.assertEqual(status, 200)
        self.assert_no_secret(raw, b_markers)
        self.assertEqual({item['id'] for item in readings_after['items']},
                         {a_keep['id'], new_id})
        for old_id in old_ids:
            self.assertEqual(self.assert_generic_404(
                self.get(self.cookie_a, '/api/pilot/readings/' + old_id),
                'Reading not found', extra=b_markers)['error'], 'Reading not found')
        # Runway/options reflect only the fresh reading (baseline 37.5h, no
        # old 120000L confirmed delivery extension/bring values resurrected).
        status, new_runway, _h, raw = self.get(
            self.cookie_a, f'/api/pilot/sites/{RECREATE_SITE}/runway')
        self.assertEqual(status, 200, new_runway)
        self.assert_no_secret(raw, b_markers)
        self.assertTrue(json.dumps(new_runway, allow_nan=False))
        self.assertEqual(new_runway['reading_id'], new_id)
        self.assertEqual(new_runway['runway']['hours_to_reserve'], 37.5)
        self.assertNotIn('hours_to_reserve_with_confirmed_delivery',
                         new_runway['runway'])
        self.assertNotIn('120000', json.dumps(new_runway))
        self.assertNotIn('60.71', json.dumps(new_runway))
        bring = self.option(new_runway, 'bring_delivery_forward')
        self.assertEqual(bring['status'], 'unavailable_missing_delivery')
        self.assertIs(bring['available'], False)
        status, new_export, _h, new_export_raw = self.get(
            self.cookie_a, f'/api/pilot/sites/{RECREATE_SITE}/export.csv')
        self.assertEqual(status, 200)
        parsed_new, errors = parse_csv(new_export_raw)
        self.assertEqual(errors, [])
        self.assertEqual(len(parsed_new), 1)
        self.assertEqual(parsed_new[0]['site_id'], RECREATE_SITE)
        self.assertEqual(parsed_new[0]['fuel_level_l'], 200000.0)
        for old_id in old_ids:
            self.assertNotIn(old_id, new_export_raw)
        self.assert_no_secret(new_export_raw, b_markers)
        # Audit remains append-only and coherent: old reading snapshots + one
        # data_deletion remain, new reading_manual is newest, no extra deletion.
        status, a_audit_recreated, _h, a_audit_recreated_raw = self.get(
            self.cookie_a, '/api/pilot/audit')
        self.assertEqual(status, 200)
        self.assert_no_secret(a_audit_recreated_raw, b_markers)
        items = a_audit_recreated['items']
        self.assertEqual(items[0]['action'], 'data_export')
        self.assertEqual(items[0]['entity_id'], RECREATE_SITE)
        self.assertEqual(items[0]['tenant_id'], self.tenant_a)
        self.assertEqual(items[1]['action'], 'reading_manual')
        self.assertEqual(items[1]['entity_id'], new_id)
        self.assertEqual(items[1]['tenant_id'], self.tenant_a)
        self.assertEqual(
            [item['action'] for item in items].count('data_deletion'), 1)
        items_blob = json.dumps(items)
        for old_id in old_ids:
            self.assertIn(old_id, items_blob)
        self.assertIn(new_id, items_blob)
        self.assertEqual(len([item for item in items
                              if item['action'] == 'reading_manual'
                              and item['entity_id'] in old_ids]), 2)
        # Re-deleting the recreated site removes only the one fresh reading;
        # old deleted snapshots are not counted/deleted again.
        status, deleted_again, _h, raw = self.delete_site(
            self.cookie_a, RECREATE_SITE)
        self.assertEqual(status, 200, deleted_again)
        self.assertEqual(deleted_again, {
            'status': 'deleted', 'site_id': RECREATE_SITE, 'deleted_count': 1})
        self.assert_no_secret(raw, b_markers)
        status, a_audit_final, _h, _raw = self.get(self.cookie_a, '/api/pilot/audit')
        self.assertEqual(status, 200)
        final_deletions = [item for item in a_audit_final['items']
                           if item['action'] == 'data_deletion']
        self.assertEqual([item['detail']['deleted_count'] for item in final_deletions],
                         [1, 2])
        status, repeat_after, _h, raw = self.delete_site(
            self.cookie_a, RECREATE_SITE)
        self.assertEqual(status, 404, repeat_after)
        self.assert_generic_404(
            (status, repeat_after, _h, raw), 'No ingested readings for this site',
            extra=b_markers)
        status, a_audit_repeat2, _h, _raw = self.get(
            self.cookie_a, '/api/pilot/audit')
        self.assertEqual(a_audit_repeat2, a_audit_final)
        # Remaining own delivery-bearing site and foreign B stay untouched;
        # audit chains remain valid and all responses stay strict finite.
        status, a_keep_runway_after, _h, raw = self.get(
            self.cookie_a, f'/api/pilot/sites/{KEEP_SITE}/runway')
        self.assertEqual(status, 200)
        self.assert_no_secret(raw, b_markers)
        self.assertEqual(self.stable(a_keep_runway_after),
                         a_keep_stable_before)
        self.assertEqual(
            self.option(a_keep_runway_after, 'bring_delivery_forward')
            ['delivery_litres'], 150000.0)
        status, b_runway_after, _h, raw = self.get(
            self.cookie_b, f'/api/pilot/sites/{RECREATE_SITE}/runway')
        self.assertEqual(status, 200)
        self.assert_no_secret(raw, (EMAIL_A, self.tenant_a, *old_ids))
        self.assertEqual(self.stable(b_runway_after), b_stable_before)
        b_after = self.snapshot_tenant(self.cookie_b, self.tenant_b)
        # B audit was equal before any B GET reads; reads do not mutate B.
        self.assertEqual(b_after['sites'], b_before['sites'])
        self.assertEqual(b_after['readings'], b_before['readings'])
        self.assertEqual(b_after['session'], b_before['session'])
        self.assertEqual(b_after['audit'], b_before['audit'])
        status, b_export_after, _h, b_export_after_raw = self.get(
            self.cookie_b, '/api/pilot/export.csv')
        self.assertEqual(status, 200)
        self.assertEqual(b_export_after_raw, b_export_before_raw)
        self.assert_no_secret(b_export_after_raw, (EMAIL_A, self.tenant_a, *old_ids))
        self.assertTrue(self.service.pilot_store.verify_audit_chain()['ok'])
        self.assertTrue(self.service.auth.verify_audit_chain()['ok'])

    def test_csv_reimport_after_delete_recreates_clean_and_foreign_repeat_strict_json(self):
        rows = [
            self.csv_row(CSV_SITE, self.iso(-4), 500000, 160000, 4200, 50000),
            self.csv_row(CSV_SITE, self.iso(-2), 500000, 180000, 4200, 50000,
                         self.iso(8), 110000, 'yes'),
        ]
        old_import = self.import_csv(self.cookie_a, rows)
        self.assertEqual(old_import['imported'], 2)
        old_ids = [item['id'] for item in old_import['readings']]
        private = self.add_manual(self.cookie_a, self.reading_body(
            PRIVATE_A_SITE, self.iso(-2), 190000, capacity=500000, burn=4200,
            reserve=50000, delivery_at=self.iso(6), delivery_l=80000,
            confirmed=True))['reading']
        b_csv = self.import_csv(self.cookie_b, [
            self.csv_row(CSV_SITE, self.iso(-2), 600000, 260000, 5000, 60000,
                         self.iso(12), 220000, 'yes')])
        b_same_id = b_csv['readings'][0]['id']
        b_only = self.add_manual(self.cookie_b, self.reading_body(
            B_ONLY_SITE, self.iso(-2), 170000, capacity=500000, burn=3000,
            reserve=40000, delivery_at=self.iso(6), delivery_l=90000,
            confirmed=False))['reading']
        b_ids = [b_same_id, b_only['id']]
        b_markers = (EMAIL_B, self.tenant_b, B_ONLY_SITE, *b_ids)
        a_foreign_markers = (EMAIL_A, self.tenant_a, PRIVATE_A_SITE, *old_ids)

        # B baseline before any A activity.
        status, b_export_before, _h, b_export_before_raw = self.get(
            self.cookie_b, '/api/pilot/export.csv')
        self.assertEqual(status, 200)
        self.assert_no_secret(b_export_before_raw)
        b_before = self.snapshot_tenant(self.cookie_b, self.tenant_b)
        status, b_runway_before, _h, raw = self.get(
            self.cookie_b, f'/api/pilot/sites/{CSV_SITE}/runway')
        self.assertEqual(status, 200)
        self.assert_no_secret(raw, a_foreign_markers)
        b_stable_before = self.stable(b_runway_before)

        # Delete A's CSV delivery site, then repeat delete + unknown delete are
        # honest generic 404s with audit unchanged before re-import.
        status, deleted, _h, raw = self.delete_site(self.cookie_a, CSV_SITE)
        self.assertEqual(status, 200, deleted)
        self.assertEqual(deleted['deleted_count'], 2)
        self.assert_no_secret(raw, b_markers)
        status, audit_deleted, _h, _raw = self.get(self.cookie_a, '/api/pilot/audit')
        self.assertEqual(status, 200)
        repeat_before_reimport = self.assert_generic_404(
            self.delete_site(self.cookie_a, CSV_SITE),
            'No ingested readings for this site', extra=b_markers)
        unknown = self.assert_generic_404(
            self.delete_site(self.cookie_a, UNKNOWN_SITE),
            'No ingested readings for this site', extra=b_markers)
        self.assertEqual(
            {k: v for k, v in repeat_before_reimport.items() if k != 'request_id'},
            {k: v for k, v in unknown.items() if k != 'request_id'})
        status, audit_before_reimport, _h, _raw = self.get(
            self.cookie_a, '/api/pilot/audit')
        self.assertEqual(audit_before_reimport, audit_deleted)

        # Exact re-import of the old CSV after deletion is fresh clean data:
        # two new distinct IDs, no stale duplicate skip, no old rows resurrected.
        new_import = self.import_csv(self.cookie_a, rows)
        self.assertEqual(new_import['imported'], 2)
        self.assertEqual(new_import['sites'], [CSV_SITE])
        self.assertEqual(new_import['duplicates'], [])
        self.assertEqual(new_import['row_errors'], [])
        new_ids = [item['id'] for item in new_import['readings']]
        self.assertTrue(set(new_ids).isdisjoint(old_ids))
        self.assertEqual({item['tenant_id'] for item in new_import['readings']},
                         {self.tenant_a})
        self.assertEqual({item['site_id'] for item in new_import['readings']},
                         {CSV_SITE})
        status, sites_after, _h, raw = self.get(self.cookie_a, '/api/pilot/sites')
        self.assertEqual(status, 200)
        self.assert_no_secret(raw, b_markers)
        self.assertEqual(
            {item['site_id']: item['reading_count'] for item in sites_after['items']},
            {CSV_SITE: 2, PRIVATE_A_SITE: 1})
        status, readings_after, _h, raw = self.get(
            self.cookie_a, '/api/pilot/readings?limit=500')
        self.assertEqual(status, 200)
        self.assert_no_secret(raw, b_markers)
        self.assertEqual({item['id'] for item in readings_after['items']},
                         {*new_ids, private['id']})
        for old_id in old_ids:
            self.assertEqual(self.assert_generic_404(
                self.get(self.cookie_a, '/api/pilot/readings/' + old_id),
                'Reading not found', extra=b_markers)['error'], 'Reading not found')
        # Runway/options recompute from the new CSV reading; strict finite JSON.
        status, runway_new, _h, raw = self.get(
            self.cookie_a, f'/api/pilot/sites/{CSV_SITE}/runway')
        self.assertEqual(status, 200, runway_new)
        self.assert_no_secret(raw, b_markers)
        self.assertIn(runway_new['reading_id'], new_ids)
        self.assertEqual(runway_new['runway']['hours_to_reserve'], 30.95)
        self.assertEqual(
            runway_new['runway']['hours_to_reserve_with_confirmed_delivery'],
            57.14)
        bring = self.option(runway_new, 'bring_delivery_forward')
        self.assertEqual(bring['delivery_litres'], 110000.0)
        self.assertEqual(bring['hours_to_reserve'], 57.14)
        self.assertEqual(bring['hours_gained'], 26.19)
        status, export_new, _h, export_new_raw = self.get(
            self.cookie_a, f'/api/pilot/sites/{CSV_SITE}/export.csv')
        self.assertEqual(status, 200)
        parsed_new, errors = parse_csv(export_new_raw)
        self.assertEqual(errors, [])
        self.assertEqual(len(parsed_new), 2)
        self.assertEqual({row['site_id'] for row in parsed_new}, {CSV_SITE})
        for old_id in old_ids:
            self.assertNotIn(old_id, export_new_raw)
        self.assert_no_secret(export_new_raw, b_markers)
        # Audit remains append-only: prior old reading snapshots + data_deletion
        # now followed by new reading_csv_import rows for new IDs only.
        status, audit_recreated, _h, raw = self.get(self.cookie_a, '/api/pilot/audit')
        self.assertEqual(status, 200)
        self.assert_no_secret(raw, b_markers)
        items = audit_recreated['items']
        self.assertEqual(items[0]['action'], 'data_export')
        self.assertEqual(items[0]['entity_id'], CSV_SITE)
        self.assertEqual([item['action'] for item in items[1:3]],
                         ['reading_csv_import', 'reading_csv_import'])
        self.assertEqual({item['entity_id'] for item in items[1:3]}, set(new_ids))
        self.assertEqual(
            [item['action'] for item in items].count('data_deletion'), 1)
        old_aliases = [item['entity_id'] for item in items
                       if item['action'] == 'reading_csv_import'
                       and item['entity_id'] in old_ids]
        self.assertEqual(sorted(old_aliases), sorted(old_ids))
        self.assertEqual(
            [item['action'] for item in items].count(
                'csv_import_duplicates_skipped'), 0)

        # Foreign deletion attempts are generic 404 equal to unknown, mutate
        # nothing and leak no foreign markers/secrets/stacks:
        # B cannot delete A-only private site; A cannot delete B-only site.
        b_foreign_delete = self.assert_generic_404(
            self.delete_site(self.cookie_b, PRIVATE_A_SITE),
            'No ingested readings for this site', extra=a_foreign_markers)
        b_unknown_delete = self.assert_generic_404(
            self.delete_site(self.cookie_b, UNKNOWN_SITE),
            'No ingested readings for this site', extra=a_foreign_markers)
        self.assertEqual(
            {k: v for k, v in b_foreign_delete.items() if k != 'request_id'},
            {k: v for k, v in b_unknown_delete.items() if k != 'request_id'})
        a_foreign_delete = self.assert_generic_404(
            self.delete_site(self.cookie_a, B_ONLY_SITE),
            'No ingested readings for this site', extra=b_markers)
        a_unknown_delete = self.assert_generic_404(
            self.delete_site(self.cookie_a, UNKNOWN_SITE),
            'No ingested readings for this site', extra=b_markers)
        self.assertEqual(
            {k: v for k, v in a_foreign_delete.items() if k != 'request_id'},
            {k: v for k, v in a_unknown_delete.items() if k != 'request_id'})
        # A private reading remains; B audit/sites/readings/runway/export intact.
        status, private_after, _h, _raw = self.get(
            self.cookie_a, f'/api/pilot/sites/{PRIVATE_A_SITE}/runway')
        self.assertEqual(status, 200)
        self.assertEqual(private_after['reading_id'], private['id'])
        status, b_audit_during, _h, b_audit_during_raw = self.get(
            self.cookie_b, '/api/pilot/audit')
        self.assertEqual(status, 200)
        self.assertEqual(b_audit_during, b_before['audit'])
        self.assert_no_secret(b_audit_during_raw, a_foreign_markers)
        status, b_runway_during, _h, raw = self.get(
            self.cookie_b, f'/api/pilot/sites/{CSV_SITE}/runway')
        self.assertEqual(status, 200)
        self.assert_no_secret(raw, a_foreign_markers)
        self.assertEqual(self.stable(b_runway_during), b_stable_before)
        b_after = self.snapshot_tenant(self.cookie_b, self.tenant_b)
        self.assertEqual(b_after['sites'], b_before['sites'])
        self.assertEqual(b_after['readings'], b_before['readings'])
        self.assertEqual(b_after['session'], b_before['session'])
        self.assertEqual(b_after['audit'], b_before['audit'])
        status, b_export_after, _h, b_export_after_raw = self.get(
            self.cookie_b, '/api/pilot/export.csv')
        self.assertEqual(status, 200)
        self.assertEqual(b_export_after_raw, b_export_before_raw)
        self.assert_no_secret(b_export_after_raw, a_foreign_markers)

        # Re-delete recreated CSV site removes only its two fresh readings; repeat
        # deletion is honest 404 with no audit change, and strict finite JSON holds.
        status, deleted_again, _h, raw = self.delete_site(self.cookie_a, CSV_SITE)
        self.assertEqual(status, 200, deleted_again)
        self.assertEqual(deleted_again, {
            'status': 'deleted', 'site_id': CSV_SITE, 'deleted_count': 2})
        self.assert_no_secret(raw, b_markers)
        status, audit_final, _h, raw = self.get(self.cookie_a, '/api/pilot/audit')
        self.assertEqual(status, 200)
        self.assert_no_secret(raw, b_markers)
        self.assertTrue(json.dumps(audit_final, allow_nan=False))
        deletion_rows = [item for item in audit_final['items']
                         if item['action'] == 'data_deletion']
        self.assertEqual([item['detail']['deleted_count'] for item in deletion_rows],
                         [2, 2])
        repeat_final = self.assert_generic_404(
            self.delete_site(self.cookie_a, CSV_SITE),
            'No ingested readings for this site', extra=b_markers)
        self.assertEqual(set(repeat_final), {'error', 'request_id'})
        status, audit_repeat, _h, _raw = self.get(self.cookie_a, '/api/pilot/audit')
        self.assertEqual(audit_repeat, audit_final)
        # Explicit final empty/remaining read check for recreated site and A keep.
        self.assert_generic_404(
            self.get(self.cookie_a, f'/api/pilot/sites/{CSV_SITE}/runway'),
            'No ingested readings for this site', extra=b_markers)
        self.assert_generic_404(
            self.get(self.cookie_a, f'/api/pilot/sites/{CSV_SITE}/export.csv'),
            'No ingested readings found for export', extra=b_markers)
        status, a_sites_final, _h, raw = self.get(self.cookie_a, '/api/pilot/sites')
        self.assertEqual(status, 200)
        self.assertEqual(
            [item['site_id'] for item in a_sites_final['items']],
            [PRIVATE_A_SITE])
        self.assert_no_secret(raw, b_markers)
        self.assertTrue(self.service.pilot_store.verify_audit_chain()['ok'])
        self.assertTrue(self.service.auth.verify_audit_chain()['ok'])

    def assert_not_in_foreign(self, text, foreign):
        self.assert_no_secret(text)
        for marker in foreign:
            self.assertNotIn(marker, text)


if __name__ == '__main__':
    unittest.main()
