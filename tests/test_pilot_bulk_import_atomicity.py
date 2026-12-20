"""A162 focused proof: pilot bulk readings import atomicity/partial-failure.

Audit summary (existing coverage cited, not duplicated):
- Bulk CSV policy is all-or-nothing: any row error rejects the entire upload
  with generic 422 ``imported:0`` and nothing stored
  (``docs/pilot-api-wiring.md:68,134-148``). Parser/validator row errors live
  in ``corridor_lifeline/fuel_ingestion.py:54-165,297-359``; HTTP import
  rejection/atomic insert path is ``corridor_lifeline/mining_server.py:694-737``
  and tenant-scoped duplicate handling is ``corridor_lifeline/pilot_data.py:282-385``.
- Existing focused coverage already proves mixed valid+invalid atomic rejection
  with row shape/no echo (``tests/test_pilot_csv_row_errors.py:148-250``),
  quoted-newline/physical row atomic rejection and spoofed tenant column
  rejection (``tests/test_pilot_csv_format_variants.py:252-307,309-392``),
  mixed invalid site ids (``tests/test_pilot_site_lifecycle.py:150-245``),
  row-error atomic/backend contract (``tests/test_backend_contract.py:738-780``),
  exact CSV re-import/duplicate/timezone equivalence/cross-tenant rows
  (``tests/test_csv_reimport_idempotency.py:58-290``,
  ``tests/test_pilot_ingestion_idempotency.py:146-330``), and A58 malformed/
  oversized/limits behavior.

Uncovered bulk-import focus covered here only, synthetic temp SQLite/loopback:
- one mixed batch of multiple valid rows plus one invalid row (in the middle)
  must reject atomically with exact per-row error reporting, imported0, zero
  new rows/sites/audit-acceptance, existing state/runway unchanged, no silent
  partial success;
- duplicate rows within one batch (same site and equivalent UTC instant,
  including +08:00 vs Z) must be reported honestly as a row error at the
  duplicate row with the whole batch rejected and zero partial rows;
- rows for site ids matching another tenant's existing sites write only to the
  session tenant, and an explicit spoofed ``tenant_id`` column is rejected at
  row 1 without writing to either tenant or leaking tenant data.

Synthetic/local only; no production changes, secrets, deployment, provider
calls, package installs or buyer contact.
"""
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
import json
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline.fuel_ingestion import TEMPLATE_HEADER
from corridor_lifeline.mining_server import MiningService

TOKEN = 'b' * 32
PASSWORD_A = 'correct-horse-A162-a'
PASSWORD_B = 'correct-horse-A162-b'
EMAIL_A = 'synthetic-a162-a@example.invalid'
EMAIL_B = 'synthetic-a162-b@example.invalid'
HEADER = ','.join(TEMPLATE_HEADER)


class PilotBulkImportAtomicityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = MiningService(self.tmp.name, TOKEN, auth_iterations=1000)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.now = datetime.now(timezone.utc).replace(microsecond=0)
        self.past = (self.now - timedelta(hours=2)).isoformat()
        self.newer = (self.now - timedelta(hours=1)).isoformat()
        self.tenant_a = self.service.auth.create_tenant('Synthetic A162 Tenant A')
        self.tenant_b = self.service.auth.create_tenant('Synthetic A162 Tenant B')
        self.service.auth.create_user(self.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        self.service.auth.create_user(self.tenant_b, EMAIL_B, PASSWORD_B, 'member')
        self.cookie_a = self.login(EMAIL_A, PASSWORD_A)
        self.cookie_b = self.login(EMAIL_B, PASSWORD_B)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.service.close()
        self.tmp.cleanup()

    def request(self, path, *, body=None, raw=None, cookie='', content_type=None):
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
        req = Request(self.base + path, data=data, headers=headers,
                      method='POST' if data is not None else 'GET')
        try:
            resp = urlopen(req, timeout=5)
        except HTTPError as exc:
            resp = exc
        raw_body = resp.read()
        if 'json' in (resp.headers.get('Content-Type') or ''):
            return resp.status, json.loads(raw_body), resp.headers, raw_body
        return resp.status, raw_body, resp.headers, raw_body

    def login(self, email, password):
        status, payload, headers, _raw = self.request(
            '/api/pilot/login', body={'email': email, 'password': password},
            cookie='')
        self.assertEqual(status, 200, payload)
        return headers['Set-Cookie'].split(';', 1)[0]

    def reading_body(self, site_id, measured_at, *, level=185000,
                     capacity=500000, burn=4200, reserve=50000):
        return {
            'site_id': site_id,
            'measured_at': measured_at,
            'tank_capacity_l': capacity,
            'fuel_level_l': level,
            'burn_lph': burn,
            'reserve_l': reserve,
        }

    def add_manual(self, cookie, site_id, measured_at, level=185000):
        status, payload, _headers, _raw = self.request(
            '/api/pilot/readings', cookie=cookie,
            body=self.reading_body(site_id, measured_at, level=level))
        self.assertEqual(status, 201, payload)
        return payload['reading']

    def post_csv(self, cookie, text):
        return self.request('/api/pilot/readings/import', cookie=cookie,
                            raw=text.encode('utf-8'), content_type='text/csv')

    @staticmethod
    def csv_row(site_id, measured_at, *, level=185000, capacity=500000,
                burn=4200, reserve=50000):
        return ','.join(str(value) for value in (
            site_id, measured_at, capacity, level, burn, reserve,
            '', '', ''))

    def list_readings(self, cookie):
        status, payload, _headers, _raw = self.request(
            '/api/pilot/readings?limit=500', cookie=cookie)
        self.assertEqual(status, 200, payload)
        return payload

    def runway(self, cookie, site_id):
        return self.request(f'/api/pilot/sites/{site_id}/runway', cookie=cookie)

    def test_one_invalid_row_in_multi_valid_batch_rejects_atomically_zero_partial_success(self):
        existing = self.add_manual(
            self.cookie_a, 'site-existing', self.past, level=150000)
        secret_b = self.add_manual(
            self.cookie_b, 'site-secret-b', self.past, level=222000)
        a_before = self.service.pilot_store.export_readings(self.tenant_a)
        b_before = self.service.pilot_store.export_readings(self.tenant_b)
        b_audit_before = self.service.pilot_store.list_audit(self.tenant_b, limit=500)
        a_runway_before = self.runway(self.cookie_a, 'site-existing')
        self.assertEqual(a_runway_before[0], 200)
        self.assertEqual(a_runway_before[1]['runway']['hours_to_reserve'], 23.81)
        a_audit_before = self.service.pilot_store.list_audit(self.tenant_a, limit=500)

        rows = [
            self.csv_row('site-new-one', self.newer, level=180000),
            self.csv_row('site-existing', self.newer, level=200000),
            self.csv_row('site-bad-middle', 'not-a-timestamp', level=185000),
            self.csv_row('site-new-two', self.newer, level=170000),
            self.csv_row('site-new-three', self.newer, level=160000),
        ]
        text = '\n'.join([HEADER, *rows]) + '\n'
        status, payload, headers, raw = self.post_csv(self.cookie_a, text)
        self.assertEqual(status, 422, payload)
        self.assertEqual(set(payload),
                         {'error', 'row_errors', 'imported', 'request_id'})
        self.assertEqual(payload['error'],
                         'CSV contains row errors; no rows imported')
        self.assertEqual(payload['imported'], 0)
        self.assertEqual(payload['request_id'], headers.get('X-Request-ID'))
        self.assertIsNone(headers.get('Set-Cookie'))
        # 5 data rows: 4 would-be-valid + 1 error row in the middle (row 4).
        self.assertEqual(len(rows), 5)
        self.assertEqual(payload['row_errors'], [{
            'row': 4,
            'errors': ['measured_at is not a valid ISO timestamp'],
        }])
        self.assertNotIn('readings', payload)
        self.assertNotIn('sites', payload)
        raw_text = raw.decode('utf-8')
        self.assertLess(len(raw_text), 2048)
        for marker in ('site-new-one', 'site-existing', 'site-bad-middle',
                       'site-new-two', 'site-new-three', 'site-secret-b',
                       '222000', EMAIL_B, self.tenant_b, secret_b['id'],
                       'Traceback', 'sqlite', 'File "', '<'):
            self.assertNotIn(marker, raw_text)

        # No silent partial success: none of the 4 valid rows or new sites were
        # stored, existing reading/runway/audit state is unchanged, B untouched.
        self.assertEqual(self.service.pilot_store.export_readings(self.tenant_a),
                         a_before)
        self.assertEqual(self.list_readings(self.cookie_a), {
            'items': [existing], 'count': 1})
        self.assertEqual(self.service.pilot_store.list_sites(self.tenant_a),
                         [{'site_id': 'site-existing', 'reading_count': 1,
                           'latest_measured_at': existing['measured_at'],
                           'latest_imported_at': existing['imported_at']}])
        status, missing, _headers, _raw = self.runway(
            self.cookie_a, 'site-new-one')
        self.assertEqual(status, 404)
        self.assertNotIn('runway', missing)
        status, after_runway, _headers, _raw = self.runway(
            self.cookie_a, 'site-existing')
        self.assertEqual(status, 200, after_runway)
        self.assertEqual(
            {k: v for k, v in after_runway.items() if k != 'as_of'},
            {k: v for k, v in a_runway_before[1].items() if k != 'as_of'})
        self.assertEqual(after_runway['runway']['hours_to_reserve'], 23.81)
        self.assertEqual(after_runway['reading_id'], existing['id'])

        a_audit_after = self.service.pilot_store.list_audit(self.tenant_a, limit=500)
        new_audit = a_audit_after[:len(a_audit_after) - len(a_audit_before)]
        self.assertEqual(len(new_audit), 1)
        self.assertEqual(new_audit[0]['action'], 'csv_import_rejected')
        self.assertIsNone(new_audit[0]['entity_id'])
        self.assertEqual(new_audit[0]['detail'],
                         {'reason': 'row_errors', 'count': 1})
        self.assertNotIn('reading_csv_import',
                         [item['action'] for item in new_audit])
        rejection_blob = json.dumps(new_audit)
        for marker in ('site-new-one', 'site-existing', 'site-bad-middle',
                       'site-new-two', 'site-new-three', 'site-secret-b',
                       '222000', EMAIL_B, self.tenant_b, secret_b['id']):
            self.assertNotIn(marker, rejection_blob)
        self.assertEqual(self.service.pilot_store.export_readings(self.tenant_b),
                         b_before)
        self.assertEqual(self.service.pilot_store.list_audit(self.tenant_b, limit=500),
                         b_audit_before)
        # Re-importing the same failed batch remains a zero-write rejection.
        status, again, _headers, _raw = self.post_csv(self.cookie_a, text)
        self.assertEqual(status, 422, again)
        self.assertEqual(again['imported'], 0)
        self.assertEqual(again['row_errors'], payload['row_errors'])
        self.assertEqual(self.service.pilot_store.export_readings(self.tenant_a),
                         a_before)
        self.assertEqual(self.service.pilot_store.export_readings(self.tenant_b),
                         b_before)
        self.assertTrue(self.service.pilot_store.verify_audit_chain()['ok'])

    def test_duplicate_rows_within_one_batch_rejected_honestly_atomically(self):
        rows = [
            self.csv_row('site-valid-before', self.newer, level=180000),
            self.csv_row('site-dup', '2026-12-18T06:00:00+08:00', level=185000),
            self.csv_row('site-dup', '2026-12-17T22:00:00Z', level=185000),
            self.csv_row('site-valid-after', self.newer, level=170000),
        ]
        text = '\n'.join([HEADER, *rows]) + '\n'
        status, payload, headers, raw = self.post_csv(self.cookie_a, text)
        self.assertEqual(status, 422, payload)
        self.assertEqual(set(payload),
                         {'error', 'row_errors', 'imported', 'request_id'})
        self.assertEqual(payload['error'],
                         'CSV contains row errors; no rows imported')
        self.assertEqual(payload['imported'], 0)
        self.assertEqual(payload['request_id'], headers.get('X-Request-ID'))
        self.assertIsNone(headers.get('Set-Cookie'))
        # Duplicate is reported at the second occurrence (file row 4, same UTC
        # instant expressed as +08:00 then Z); whole batch rejected.
        self.assertEqual(payload['row_errors'], [{
            'row': 4,
            'errors': ['duplicate site_id and measured_at in file'],
        }])
        raw_text = raw.decode('utf-8')
        for marker in ('site-valid-before', 'site-dup',
                       'site-valid-after', 'Traceback', 'sqlite', '<'):
            self.assertNotIn(marker, raw_text)
        self.assertEqual(self.service.pilot_store.export_readings(self.tenant_a), [])
        self.assertEqual(self.service.pilot_store.list_sites(self.tenant_a), [])
        self.assertEqual(self.list_readings(self.cookie_a),
                         {'items': [], 'count': 0})
        audit = self.service.pilot_store.list_audit(self.tenant_a, limit=500)
        self.assertEqual(len(audit), 1)
        self.assertEqual(audit[0]['action'], 'csv_import_rejected')
        self.assertEqual(audit[0]['detail'], {'reason': 'row_errors', 'count': 1})
        audit_blob = json.dumps(audit)
        for marker in ('site-valid-before', 'site-dup', 'site-valid-after'):
            self.assertNotIn(marker, audit_blob)
        # Re-import same duplicate-containing batch still rejects at row 4, 0 rows.
        status, again, _headers, _raw = self.post_csv(self.cookie_a, text)
        self.assertEqual(status, 422, again)
        self.assertEqual(again['imported'], 0)
        self.assertEqual(again['row_errors'], payload['row_errors'])
        self.assertEqual(self.service.pilot_store.export_readings(self.tenant_a), [])
        self.assertTrue(self.service.pilot_store.verify_audit_chain()['ok'])

    def test_cross_tenant_rows_and_spoofed_tenant_column_cannot_write_other_tenant(self):
        # Seed both tenants with same-named and unique sites + distinct values.
        a_existing = self.add_manual(
            self.cookie_a, 'site-shared', self.past, level=150000)
        b_shared = self.add_manual(
            self.cookie_b, 'site-shared', self.past, level=222000)
        b_only = self.add_manual(
            self.cookie_b, 'site-b-only', self.past, level=211000)
        a_before = self.service.pilot_store.export_readings(self.tenant_a)
        b_before = self.service.pilot_store.export_readings(self.tenant_b)
        b_audit_before = self.service.pilot_store.list_audit(self.tenant_b, limit=500)

        # Session A imports a valid batch using both its own site and B-only
        # site ids: rows must be created only in tenant A, never B.
        rows = [
            self.csv_row('site-shared', self.newer, level=140000),
            self.csv_row('site-b-only', self.newer, level=160000),
        ]
        text = '\n'.join([HEADER, *rows]) + '\n'
        status, imported, headers, raw = self.post_csv(self.cookie_a, text)
        self.assertEqual(status, 201, imported)
        self.assertEqual(imported['imported'], 2)
        self.assertEqual(imported['sites'], ['site-b-only', 'site-shared'])
        self.assertEqual(imported['row_errors'], [])
        self.assertEqual(imported['duplicates'], [])
        self.assertIsNone(headers.get('Set-Cookie'))
        self.assertEqual({row['tenant_id'] for row in imported['readings']},
                         {self.tenant_a})
        self.assertEqual({row['actor'] for row in imported['readings']}, {EMAIL_A})
        imported_ids = {row['id'] for row in imported['readings']}
        self.assertTrue(imported_ids.isdisjoint(
            {a_existing['id'], b_shared['id'], b_only['id']}))
        imported_text = json.dumps(imported) + raw.decode('utf-8')
        for marker in (EMAIL_B, self.tenant_b, b_shared['id'], b_only['id'],
                       '222000', '211000', 'Traceback', 'sqlite'):
            self.assertNotIn(marker, imported_text)
        a_after = self.service.pilot_store.export_readings(self.tenant_a)
        self.assertEqual({item['id'] for item in a_after},
                         {a_existing['id'], *imported_ids})
        self.assertEqual({item['tenant_id'] for item in a_after},
                         {self.tenant_a})
        # Tenant B snapshots remain byte/record-identical; A cannot write B.
        self.assertEqual(self.service.pilot_store.export_readings(self.tenant_b),
                         b_before)
        self.assertEqual(self.service.pilot_store.list_audit(self.tenant_b, limit=500),
                         b_audit_before)
        b_runway = self.runway(self.cookie_b, 'site-shared')
        self.assertEqual(b_runway[0], 200)
        self.assertEqual(b_runway[1]['tenant_id'], self.tenant_b)
        self.assertEqual(b_runway[1]['reading_id'], b_shared['id'])
        self.assertEqual(b_runway[1]['runway']['hours_to_reserve'], 40.95)
        a_b_only_runway = self.runway(self.cookie_a, 'site-b-only')
        self.assertEqual(a_b_only_runway[0], 200)
        self.assertEqual(a_b_only_runway[1]['tenant_id'], self.tenant_a)
        self.assertEqual(a_b_only_runway[1]['reading_id'],
                         next(row['id'] for row in imported['readings']
                              if row['site_id'] == 'site-b-only'))
        self.assertEqual(a_b_only_runway[1]['runway']['hours_to_reserve'], 26.19)
        a_audit_blob = json.dumps(self.service.pilot_store.list_audit(
            self.tenant_a, limit=500))
        for marker in (EMAIL_B, self.tenant_b, b_shared['id'], b_only['id']):
            self.assertNotIn(marker, a_audit_blob)

        # Explicit spoofed tenant_id column in a batch (even with otherwise
        # valid rows) is rejected at row 1; neither tenant gains rows.
        before_bad_a = self.service.pilot_store.export_readings(self.tenant_a)
        before_bad_b = self.service.pilot_store.export_readings(self.tenant_b)
        audit_a_before_bad = self.service.pilot_store.list_audit(
            self.tenant_a, limit=500)
        bad_text = '\n'.join([
            HEADER + ',tenant_id',
            self.csv_row('site-shared', self.now.isoformat(), level=170000)
            + ',' + self.tenant_b,
            self.csv_row('site-b-only', self.now.isoformat(), level=175000)
            + ',' + self.tenant_b,
        ]) + '\n'
        status, rejected, headers, raw = self.post_csv(self.cookie_a, bad_text)
        self.assertEqual(status, 422, rejected)
        self.assertEqual(set(rejected),
                         {'error', 'row_errors', 'imported', 'request_id'})
        self.assertEqual(rejected['error'],
                         'CSV contains row errors; no rows imported')
        self.assertEqual(rejected['imported'], 0)
        self.assertEqual(rejected['request_id'], headers.get('X-Request-ID'))
        self.assertIsNone(headers.get('Set-Cookie'))
        self.assertEqual(rejected['row_errors'], [{
            'row': 1,
            'errors': ['unknown column(s) — use the AtlasIQ template'],
        }])
        rejected_text = raw.decode('utf-8')
        for marker in ('tenant_id', self.tenant_b, 'site-b-only', 'site-shared',
                       'Traceback', 'sqlite', '<'):
            self.assertNotIn(marker, rejected_text)
        self.assertEqual(self.service.pilot_store.export_readings(self.tenant_a),
                         before_bad_a)
        self.assertEqual(self.service.pilot_store.export_readings(self.tenant_b),
                         before_bad_b)
        audit_after_bad = self.service.pilot_store.list_audit(
            self.tenant_a, limit=500)
        new_audit = audit_after_bad[:len(audit_after_bad) - len(audit_a_before_bad)]
        self.assertEqual(len(new_audit), 1)
        self.assertEqual(new_audit[0]['action'], 'csv_import_rejected')
        self.assertEqual(new_audit[0]['detail'],
                         {'reason': 'row_errors', 'count': 1})
        self.assertNotIn(self.tenant_b, json.dumps(new_audit))
        self.assertTrue(self.service.pilot_store.verify_audit_chain()['ok'])


if __name__ == '__main__':
    unittest.main()
