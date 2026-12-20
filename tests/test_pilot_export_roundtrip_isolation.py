"""A145 focused proof: pilot readings export/import round-trip and isolation.

Audit summary (existing coverage cited, not duplicated):
- Export implementation is ``corridor_lifeline/pilot_data.py:475-500``
  (tenant+site oldest-first UTC export) and ``corridor_lifeline/fuel_ingestion.py:362-382``
  (CSV template writer + spreadsheet-safe text); HTTP export routes/audit
  events are ``corridor_lifeline/mining_server.py:797-819,1148-1174``.
- Existing direct/HTTP export field round-trip and sanitized filenames are
  covered by ``tests/test_ingestion_runway_integrity.py:249-317``,
  ``tests/test_fuel_ingestion.py:50-56,114-118`` and
  ``tests/test_pilot_http.py:532-612`` (single/all-site parse/row values,
  filename, audit events, no secrets in audit).
- Existing tenant/site export completeness and isolation (including 230-row
  pagination completeness and formula neutralisation) are covered by
  ``tests/test_pilot_export_completeness.py:170-355,356-460``; cross-tenant
  export/readings/audit visibility by ``tests/test_auth_hardening.py:471-540``;
  export denial/error contracts by ``tests/test_backend_contract.py:574-680``,
  ``tests/test_pilot_http_error_contract.py:264-332`` and
  ``tests/test_auth_hardening.py:251-330``.
- Duplicate CSV re-import idempotency and cross-tenant duplicate isolation are
  covered by ``tests/test_csv_reimport_idempotency.py:58-290`` and
  ``tests/test_pilot_ingestion_idempotency.py:146-330``; row-error atomic
  rejection is covered by ``tests/test_pilot_csv_row_errors.py:148-250`` and
  ``tests/test_backend_contract.py:738-780``; CSV import auth/HTTPS/audit
  policy by ``tests/test_pilot_http.py:369-415`` and
  ``docs/pilot-api-wiring.md:68,134-148``.

Uncovered gap covered here only, over synthetic temp SQLite/loopback HTTP:
- export a real tenant A/site slice, re-import the exact exported CSV bytes
  into a fresh tenant B (fresh implicit site) and verify exact row counts,
  every template field value/float/timestamp/delivery flag and export bytes,
  exact runway/headline/options equivalence, source/destination isolation and
  no cross-tenant/site/actor/reading-id leakage;
- exact duplicate re-import into the destination skips every row with
  documented duplicate rows/existing ids and no reading/runway re-count, while
  a tampered exported batch with one rejected row returns the documented
  generic 422 atomic rejection and changes nothing;
- export remapped to a fresh target site id in a fresh tenant round-trips all
  counts/values/timestamps exactly under the new site id (including confirmed
  and unconfirmed delivery fields), with no source-site/tenant leakage and
  duplicate re-import idempotency.

Synthetic/local only; no production changes, secrets, deployment, provider
calls, package installs or buyer contact.
"""
import csv
from datetime import datetime, timezone
from http.server import ThreadingHTTPServer
import io
import json
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline.fuel_ingestion import TEMPLATE_HEADER, parse_csv
from corridor_lifeline.mining_server import MiningService

TOKEN = 'e' * 32
PASSWORD_A = 'correct-horse-A145-a'
PASSWORD_B = 'correct-horse-A145-b'
EMAIL_A = 'synthetic-a145-a@example.invalid'
EMAIL_B = 'synthetic-a145-b@example.invalid'
HEADER = ','.join(TEMPLATE_HEADER)


def template_tuple(reading, site_override=None):
    has_delivery = (reading.get('next_delivery_at') not in (None, '')
                    and reading.get('next_delivery_l') is not None)
    next_l = reading.get('next_delivery_l')
    return (
        site_override if site_override is not None else reading['site_id'],
        reading['measured_at'],
        float(reading['tank_capacity_l']),
        float(reading['fuel_level_l']),
        float(reading['burn_lph']),
        float(reading['reserve_l']),
        reading.get('next_delivery_at') or None,
        None if next_l in (None, '') else float(next_l),
        bool(reading.get('delivery_confirmed')) and has_delivery,
    )


class PilotExportRoundTripIsolationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = MiningService(self.tmp.name, TOKEN, auth_iterations=1000)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.tenant_a = self.service.auth.create_tenant('Synthetic A145 Source')
        self.tenant_b = self.service.auth.create_tenant('Synthetic A145 Destination')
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

    def reading_body(self, site_id, measured_at, *, capacity=500000,
                     level=185000, burn=4200, reserve=50000,
                     next_at='', next_l='', confirmed=False):
        body = {
            'site_id': site_id,
            'measured_at': measured_at,
            'tank_capacity_l': capacity,
            'fuel_level_l': level,
            'burn_lph': burn,
            'reserve_l': reserve,
        }
        if next_at:
            body.update({'next_delivery_at': next_at,
                         'next_delivery_l': next_l,
                         'delivery_confirmed': confirmed})
        return body

    def list_readings(self, cookie, site_id):
        status, payload, _headers, _raw = self.request(
            f'/api/pilot/readings?site_id={site_id}', cookie=cookie)
        self.assertEqual(status, 200, payload)
        return payload

    def sites(self, cookie):
        status, payload, _headers, _raw = self.request(
            '/api/pilot/sites', cookie=cookie)
        self.assertEqual(status, 200, payload)
        return payload

    def runway(self, cookie, site_id):
        status, payload, headers, raw = self.request(
            f'/api/pilot/sites/{site_id}/runway', cookie=cookie)
        return status, payload, headers, raw

    def site_export(self, cookie, site_id):
        return self.request(f'/api/pilot/sites/{site_id}/export.csv',
                            cookie=cookie)

    def seed_source(self):
        """Seed source tenant A/site with varied typings/deliveries/timestamps."""
        # Manual mid row with offset timestamp and no delivery.
        status, mid_manual, _headers, _raw = self.request(
            '/api/pilot/readings', cookie=self.cookie_a,
            body=self.reading_body(
                'source-site', '2026-12-18T06:00:00+08:00',
                capacity=500000, level=185000, burn=4200, reserve=50000))
        self.assertEqual(status, 201, mid_manual)
        # Manual newest row with microseconds + confirmed delivery.
        status, newest_manual, _headers, _raw = self.request(
            '/api/pilot/readings', cookie=self.cookie_a,
            body=self.reading_body(
                'source-site', '2026-12-18T05:00:00.123456+00:00',
                capacity=450000, level=150000, burn=3500, reserve=40000,
                next_at='2026-12-18T10:00:00+00:00', next_l=120000,
                confirmed=True))
        self.assertEqual(status, 201, newest_manual)
        # CSV oldest row (Z suffix normalized to +00:00) and mid row with
        # unconfirmed delivery (next_delivery fields retained, flag no).
        csv_rows = [
            HEADER,
            ','.join(['source-site', '2026-12-17T20:00:00Z', '500000',
                      '90000', '3600', '30000', '', '', '']),
            ','.join(['source-site', '2026-12-18T05:00:00+00:00', '500000',
                      '200000', '3000', '50000', '2026-12-18T10:00:00+00:00',
                      '80000', 'no']),
        ]
        status, csv_resp, _headers, _raw = self.request(
            '/api/pilot/readings/import', cookie=self.cookie_a,
            raw=('\n'.join(csv_rows) + '\n').encode('utf-8'),
            content_type='text/csv')
        self.assertEqual(status, 201, csv_resp)
        self.assertEqual(csv_resp['imported'], 2)
        # Another site in the same source tenant must never cross into site
        # export/re-import or destination tenant.
        status, other_site, _headers, _raw = self.request(
            '/api/pilot/readings', cookie=self.cookie_a,
            body=self.reading_body(
                'source-other-site', '2026-12-18T06:00:00+00:00',
                level=222000))
        self.assertEqual(status, 201, other_site)
        return {
            'mid_manual': mid_manual,
            'newest_manual': newest_manual,
            'csv_resp': csv_resp,
            'other_site': other_site,
        }

    def audit_for(self, tenant):
        return self.service.pilot_store.list_audit(tenant, limit=500)

    def test_site_export_reimport_into_fresh_tenant_exact_roundtrip_duplicates_rejections_isolation(self):
        self.seed_source()
        source_rows = self.service.pilot_store.export_readings(
            self.tenant_a, 'source-site')
        self.assertEqual(len(source_rows), 4)
        all_source_before = self.service.pilot_store.export_readings(self.tenant_a)
        source_ids = {item['id'] for item in all_source_before}
        source_runway_before = self.runway(self.cookie_a, 'source-site')
        self.assertEqual(source_runway_before[0], 200,
                         source_runway_before[1])
        source_tuples = [template_tuple(row) for row in source_rows]
        source_markers = (EMAIL_A, self.tenant_a, 'source-other-site', '222000',
                          *sorted(source_ids))

        status, raw_export, headers, _raw = self.site_export(
            self.cookie_a, 'source-site')
        self.assertEqual(status, 200)
        self.assertIn('text/csv', headers.get('Content-Type', ''))
        self.assertIn('atlasiq-source-site-readings.csv',
                      headers.get('Content-Disposition', ''))
        raw_text = raw_export.decode('utf-8')
        self.assertEqual(raw_text.splitlines()[0], HEADER)
        self.assertNotIn('source-other-site', raw_text)
        self.assertNotIn('222000', raw_text)
        parsed_export, errors = parse_csv(raw_text)
        self.assertEqual(errors, [])
        self.assertEqual(len(parsed_export), 4)
        self.assertEqual([template_tuple(row) for row in parsed_export],
                         source_tuples)

        # Fresh destination tenant B starts empty and cannot read A's site.
        self.assertEqual(self.request(
            '/api/pilot/export.csv', cookie=self.cookie_b)[0], 404)
        self.assertEqual(self.site_export(self.cookie_b, 'source-site')[0], 404)

        # Re-import exact exported bytes into fresh tenant B (fresh implicit site).
        status, imported, headers, raw = self.request(
            '/api/pilot/readings/import', cookie=self.cookie_b,
            raw=raw_export, content_type='text/csv')
        self.assertEqual(status, 201, imported)
        self.assertEqual(set(imported),
                         {'imported', 'sites', 'readings', 'row_errors',
                          'duplicates'})
        self.assertEqual(imported['imported'], 4)
        self.assertEqual(imported['sites'], ['source-site'])
        self.assertEqual(imported['row_errors'], [])
        self.assertEqual(imported['duplicates'], [])
        self.assertIsNone(headers.get('Set-Cookie'))
        self.assertEqual(len(imported['readings']), 4)
        for reading in imported['readings']:
            self.assertEqual(reading['tenant_id'], self.tenant_b)
            self.assertEqual(reading['actor'], EMAIL_B)
            self.assertEqual(reading['source'], 'csv_import')
        self.assertEqual([template_tuple(row) for row in imported['readings']],
                         source_tuples)
        b_ids = [row['id'] for row in imported['readings']]
        self.assertEqual(len(set(b_ids)), 4)
        self.assertTrue(set(b_ids).isdisjoint(source_ids))
        imported_text = json.dumps(imported) + raw.decode('utf-8')
        for marker in source_markers:
            self.assertNotIn(marker, imported_text)

        # List/sites/runway/export in B preserve exact counts, UTC order, values,
        # timestamps, delivery flags, and deterministic arithmetic.
        listing = self.list_readings(self.cookie_b, 'source-site')
        self.assertEqual(listing['count'], 4)
        self.assertEqual([row['id'] for row in listing['items']],
                         list(reversed(b_ids)))
        self.assertEqual([template_tuple(row) for row in listing['items']],
                         list(reversed(source_tuples)))
        b_sites = self.sites(self.cookie_b)
        self.assertEqual(b_sites['count'], 1)
        self.assertEqual(b_sites['items'][0]['site_id'], 'source-site')
        self.assertEqual(b_sites['items'][0]['reading_count'], 4)
        self.assertEqual(b_sites['items'][0]['latest_measured_at'],
                         source_rows[-1]['measured_at'])
        status, b_runway, _headers, _raw = self.runway(
            self.cookie_b, 'source-site')
        self.assertEqual(status, 200, b_runway)
        self.assertEqual(b_runway['tenant_id'], self.tenant_b)
        self.assertEqual(b_runway['reading_id'], b_ids[-1])
        self.assertEqual(b_runway['runway'],
                         source_runway_before[1]['runway'])
        self.assertEqual(b_runway['headline'],
                         source_runway_before[1]['headline'])
        self.assertEqual(b_runway['options'],
                         source_runway_before[1]['options'])
        self.assertTrue(b_runway['runway']['assumptions']
                        ['confirmed_delivery_counted'])
        status, b_export, headers, _raw = self.site_export(
            self.cookie_b, 'source-site')
        self.assertEqual(status, 200)
        self.assertEqual(b_export, raw_export)
        self.assertEqual(
            parse_csv(b_export.decode('utf-8'))[0][0]['site_id'], 'source-site')

        # Source tenant A remains unchanged and no B identifiers leak into A.
        self.assertEqual(self.service.pilot_store.export_readings(self.tenant_a),
                         all_source_before)
        status, source_after, _headers, _raw = self.runway(
            self.cookie_a, 'source-site')
        self.assertEqual(status, 200, source_after)
        self.assertEqual(
            {k: v for k, v in source_after.items() if k != 'as_of'},
            {k: v for k, v in source_runway_before[1].items() if k != 'as_of'})
        a_audit_blob = json.dumps(self.audit_for(self.tenant_a))
        for marker in (EMAIL_B, self.tenant_b, *b_ids):
            self.assertNotIn(marker, a_audit_blob)

        # Exact duplicate re-import into B skips all rows, preserving counts,
        # existing IDs, export bytes/runway and adding one skip summary audit.
        status, duplicate, headers, raw = self.request(
            '/api/pilot/readings/import', cookie=self.cookie_b,
            raw=raw_export, content_type='text/csv')
        self.assertEqual(status, 201, duplicate)
        self.assertEqual(duplicate['imported'], 0)
        self.assertEqual(duplicate['sites'], [])
        self.assertEqual(duplicate['readings'], [])
        self.assertEqual(duplicate['row_errors'], [])
        self.assertEqual(duplicate['duplicates'], [
            {'row': index + 2, 'site_id': 'source-site',
             'measured_at': row['measured_at'],
             'existing_reading_id': b_ids[index]}
            for index, row in enumerate(source_rows)
        ])
        duplicate_text = json.dumps(duplicate) + raw.decode('utf-8')
        for marker in source_markers:
            self.assertNotIn(marker, duplicate_text)
        self.assertEqual(self.list_readings(self.cookie_b, 'source-site'),
                         listing)
        self.assertEqual(self.site_export(self.cookie_b, 'source-site')[1],
                         raw_export)
        status, after_dup_runway, _headers, _raw = self.runway(
            self.cookie_b, 'source-site')
        self.assertEqual(status, 200)
        self.assertEqual(
            {k: v for k, v in after_dup_runway.items() if k != 'as_of'},
            {k: v for k, v in b_runway.items() if k != 'as_of'})
        b_audit = self.audit_for(self.tenant_b)
        b_actions = [item['action'] for item in b_audit]
        self.assertEqual(b_actions.count('reading_csv_import'), 4)
        self.assertEqual(b_actions.count('csv_import_duplicates_skipped'), 1)
        summary = next(item for item in b_audit
                       if item['action'] == 'csv_import_duplicates_skipped')
        self.assertEqual(summary['detail'], {
            'imported': 0, 'duplicates': 4,
            'duplicate_rows': duplicate['duplicates'],
        })

        # One tampered/rejected row in an otherwise valid exported batch is
        # rejected atomically with the documented generic 422 envelope; B state
        # is untouched and only a bounded rejection audit is appended.
        reader = csv.reader(io.StringIO(raw_export.decode('utf-8')))
        tampered_rows = list(reader)
        tampered_rows[3][1] = 'not-a-timestamp'  # third data row = file row 4
        out = io.StringIO()
        csv.writer(out, lineterminator='\n').writerows(tampered_rows)
        status, rejected, headers, raw = self.request(
            '/api/pilot/readings/import', cookie=self.cookie_b,
            raw=out.getvalue().encode('utf-8'), content_type='text/csv')
        self.assertEqual(status, 422, rejected)
        self.assertEqual(set(rejected),
                         {'error', 'row_errors', 'imported', 'request_id'})
        self.assertEqual(rejected['error'],
                         'CSV contains row errors; no rows imported')
        self.assertEqual(rejected['imported'], 0)
        self.assertEqual(rejected['request_id'], headers.get('X-Request-ID'))
        self.assertIsNone(headers.get('Set-Cookie'))
        self.assertEqual(rejected['row_errors'], [{
            'row': 4,
            'errors': ['measured_at is not a valid ISO timestamp'],
        }])
        rejected_text = raw.decode('utf-8')
        for marker in ('source-site', *source_markers, 'Traceback', 'sqlite'):
            self.assertNotIn(marker, rejected_text)
        self.assertEqual(self.list_readings(self.cookie_b, 'source-site'),
                         listing)
        self.assertEqual(self.site_export(self.cookie_b, 'source-site')[1],
                         raw_export)
        b_audit_after = self.audit_for(self.tenant_b)
        rejections = [item for item in b_audit_after
                      if item['action'] == 'csv_import_rejected']
        self.assertEqual(len(rejections), 1)
        self.assertEqual(rejections[0]['detail'],
                         {'reason': 'row_errors', 'count': 1})
        self.assertIsNone(rejections[0]['entity_id'])
        b_audit_blob = json.dumps(b_audit_after)
        for marker in source_markers:
            self.assertNotIn(marker, b_audit_blob)
        self.assertEqual(self.service.pilot_store.export_readings(self.tenant_a),
                         all_source_before)
        self.assertEqual(self.site_export(self.cookie_a, 'source-site')[1],
                         raw_export)
        self.assertTrue(self.service.pilot_store.verify_audit_chain()['ok'])

    def test_export_reimport_maps_to_fresh_target_site_exact_counts_values_timestamps(self):
        self.seed_source()
        source_rows = self.service.pilot_store.export_readings(
            self.tenant_a, 'source-site')
        source_tuples = [template_tuple(row) for row in source_rows]
        source_ids = {item['id'] for item in
                      self.service.pilot_store.export_readings(self.tenant_a)}
        source_markers = (EMAIL_A, self.tenant_a, 'source-other-site', '222000',
                          *sorted(source_ids))
        status, raw_export, _headers, _raw = self.site_export(
            self.cookie_a, 'source-site')
        self.assertEqual(status, 200)
        # Map only the site_id column to a fresh target site; every other field
        # and timestamp stays byte/string-identical through the CSV round-trip.
        rows = list(csv.reader(io.StringIO(raw_export.decode('utf-8'))))
        self.assertEqual(rows[0], TEMPLATE_HEADER)
        for row in rows[1:]:
            row[0] = 'fresh-target-site'
        out = io.StringIO()
        csv.writer(out, lineterminator='\r\n').writerows(rows)
        target_csv = out.getvalue().encode('utf-8')

        # Fresh tenant B has no source-site; import mapped slice as fresh target
        # site. Exact counts/values/timestamps incl confirmed+unconfirmed
        # delivery fields are preserved under the target site id.
        status, imported, headers, raw = self.request(
            '/api/pilot/readings/import', cookie=self.cookie_b,
            raw=target_csv, content_type='text/csv')
        self.assertEqual(status, 201, imported)
        self.assertEqual(imported['imported'], 4)
        self.assertEqual(imported['sites'], ['fresh-target-site'])
        self.assertEqual(imported['row_errors'], [])
        self.assertEqual(imported['duplicates'], [])
        self.assertIsNone(headers.get('Set-Cookie'))
        self.assertEqual(len(imported['readings']), 4)
        for reading in imported['readings']:
            self.assertEqual(reading['site_id'], 'fresh-target-site')
            self.assertEqual(reading['tenant_id'], self.tenant_b)
            self.assertEqual(reading['actor'], EMAIL_B)
            self.assertEqual(reading['source'], 'csv_import')
        self.assertEqual(
            [template_tuple(row, 'fresh-target-site')
             for row in imported['readings']],
            [template_tuple(row, 'fresh-target-site') for row in source_rows])
        b_ids = [row['id'] for row in imported['readings']]
        self.assertTrue(set(b_ids).isdisjoint(source_ids))
        imported_text = json.dumps(imported) + raw.decode('utf-8')
        for marker in source_markers:
            self.assertNotIn(marker, imported_text)
        # Confirmed and unconfirmed delivery fields round-tripped exactly.
        self.assertTrue(imported['readings'][-1]['delivery_confirmed'])
        self.assertEqual(imported['readings'][-1]['next_delivery_l'], 120000.0)
        self.assertFalse(imported['readings'][2]['delivery_confirmed'])
        self.assertEqual(imported['readings'][2]['next_delivery_l'], 80000.0)

        listing = self.list_readings(self.cookie_b, 'fresh-target-site')
        self.assertEqual(listing['count'], 4)
        self.assertEqual([row['id'] for row in listing['items']],
                         list(reversed(b_ids)))
        self.assertEqual(
            [template_tuple(row, 'fresh-target-site') for row in listing['items']],
            list(reversed([template_tuple(row, 'fresh-target-site')
                           for row in source_rows])))
        b_sites = self.sites(self.cookie_b)
        self.assertEqual(b_sites['count'], 1)
        self.assertEqual(b_sites['items'][0]['site_id'], 'fresh-target-site')
        self.assertEqual(b_sites['items'][0]['reading_count'], 4)
        self.assertEqual(b_sites['items'][0]['latest_measured_at'],
                         source_rows[-1]['measured_at'])
        status, source_runway, _headers, _raw = self.runway(
            self.cookie_a, 'source-site')
        self.assertEqual(status, 200, source_runway)
        status, b_runway, _headers, _raw = self.runway(
            self.cookie_b, 'fresh-target-site')
        self.assertEqual(status, 200, b_runway)
        self.assertEqual(b_runway['tenant_id'], self.tenant_b)
        self.assertEqual(b_runway['reading_id'], b_ids[-1])
        self.assertEqual(b_runway['runway'], source_runway['runway'])
        self.assertEqual(b_runway['headline'], source_runway['headline'])
        self.assertEqual(b_runway['options'], source_runway['options'])
        self.assertEqual(self.site_export(self.cookie_b, 'fresh-target-site')[1],
                         target_csv)
        self.assertNotIn('source-site',
                         self.site_export(self.cookie_b,
                                          'fresh-target-site')[1].decode('utf-8'))

        # Exact duplicate re-import of mapped target CSV skips all four rows.
        status, duplicate, headers, raw = self.request(
            '/api/pilot/readings/import', cookie=self.cookie_b,
            raw=target_csv, content_type='text/csv')
        self.assertEqual(status, 201, duplicate)
        self.assertEqual(duplicate['imported'], 0)
        self.assertEqual(duplicate['sites'], [])
        self.assertEqual(duplicate['readings'], [])
        self.assertEqual(duplicate['row_errors'], [])
        self.assertEqual(duplicate['duplicates'], [
            {'row': index + 2, 'site_id': 'fresh-target-site',
             'measured_at': row['measured_at'],
             'existing_reading_id': b_ids[index]}
            for index, row in enumerate(source_rows)
        ])
        self.assertEqual(self.list_readings(self.cookie_b, 'fresh-target-site'),
                         listing)
        self.assertEqual(self.site_export(self.cookie_b, 'fresh-target-site')[1],
                         target_csv)
        b_audit = self.audit_for(self.tenant_b)
        self.assertEqual([item['action'] for item in b_audit if item['action'] in (
            'reading_csv_import', 'csv_import_duplicates_skipped')].count(
                'reading_csv_import'), 4)
        self.assertEqual([item['action'] for item in b_audit].count(
            'csv_import_duplicates_skipped'), 1)
        for marker in source_markers:
            self.assertNotIn(marker, json.dumps(b_audit))
            self.assertNotIn(marker, json.dumps(imported))
        # Source A keeps only its own site/source bytes; never target/site B data.
        self.assertEqual(self.site_export(self.cookie_a, 'source-site')[1],
                         raw_export)
        self.assertNotIn('fresh-target-site',
                         self.site_export(self.cookie_a,
                                          'source-site')[1].decode('utf-8'))
        self.assertEqual(self.service.pilot_store.list_sites(self.tenant_a)[0]
                         ['site_id'], 'source-other-site')
        self.assertIn('source-site',
                      {row['site_id'] for row in
                       self.service.pilot_store.export_readings(self.tenant_a)})
        self.assertNotIn('fresh-target-site',
                         {row['site_id'] for row in
                          self.service.pilot_store.export_readings(self.tenant_a)})
        a_audit_blob = json.dumps(self.audit_for(self.tenant_a))
        for marker in (EMAIL_B, self.tenant_b, *b_ids):
            self.assertNotIn(marker, a_audit_blob)
        self.assertTrue(self.service.pilot_store.verify_audit_chain()['ok'])


if __name__ == '__main__':
    unittest.main()
