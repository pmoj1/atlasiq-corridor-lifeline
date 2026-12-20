"""A172 focused proof: pilot site create/update validation and tenant honesty.

Audit summary (existing coverage cited, not duplicated):
- Pilot has no separate sites table/create/update/rename/archive API: sites are
  implicit values validated on reading ingestion
  (``corridor_lifeline/fuel_ingestion.py:39-51,110-120``, manual create
  ``mining_server.py:665-694``, CSV import ``mining_server.py:694-737``) and
  listed/queried only within the session tenant (``pilot_data.py`` tenant
  filters; ``mining_server.py:774-803``). Site create/update absence and own
  site PUT/PATCH generic 501/no-side-effect behavior are already proven by A91
  ``tests/test_pilot_site_lifecycle.py:108-148``; invalid site-id strings on
  manual/mixed CSV ingestion are covered there at ``:150-245``. Unsupported
  methods on pilot API paths return generic 501 with no echo
  (``tests/test_pilot_http_error_contract.py:180-217``).
- Existing capacity/tank boundary validation (zero/negative/nonfinite/huge
  capacity, above capacity, reserve bounds) is proven at
  ``tests/test_pilot_capacity_tank_boundaries.py:154-463``; same-tenant site
  aggregation/site listing is covered at
  ``tests/test_backend_contract.py:241-290`` and
  ``tests/test_pilot_http.py:615-648``; cross-tenant same-name isolation and
  denial are covered at ``tests/test_pilot_http.py:417-529,927-983``,
  ``tests/test_backend_contract.py:567-680``,
  ``tests/test_auth_hardening.py:411-553``, and export/runway isolation in
  ``tests/test_pilot_export_roundtrip_isolation.py:226-490`` /
  ``tests/test_pilot_runway_stale_data.py:174``. Spoofed body tenant/actor
  fields ignored for manual writes are covered at
  ``tests/test_backend_contract.py:243-255,649-657``,
  ``tests/test_auth_hardening.py:411-553`` and A168
  ``tests/test_pilot_delivery_idempotency.py:251-347``; CSV extra tenant_id
  column rejection at ``tests/test_pilot_csv_format_variants.py:309-392`` and
  ``tests/test_pilot_bulk_import_atomicity.py:292-392``. Audit snapshots and
  bounded rejection audits are covered by A91 ``:224-245`` and A27 evidence.

Uncovered site validation/honesty gaps covered here only, temp SQLite/loopback:
- whitespace-only/NBSP/blank, non-scalar/boolean, oversized, formula-prefix
  and control-character site fields rejected with exact honest errors on
  manual and CSV paths, zero partial rows/sites, bounded rejection audits and
  no raw invalid/foreign/secret/stack leakage;
- whitespace-padded site names normalize to the same canonical site within one
  tenant (duplicate readings aggregate one site count) while the same canonical
  name in another tenant stays separate, with spoofed body
  tenant/actor/source/extra fields ignored;
- update attempts (PUT/PATCH) on a foreign-tenant site return the same generic
  501 response as own/missing sites, leak no path/site/body/tenant/email/stack,
  and leave both tenants' readings/sites/audits/raw SQLite bytes unchanged.

Synthetic/local only; no production changes, secrets, deployment, provider
calls, package installs or buyer contact.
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

TOKEN = 'v' * 32
PASSWORD_A = 'correct-horse-A172-a'
PASSWORD_B = 'correct-horse-A172-b'
EMAIL_A = 'synthetic-a172-a@example.invalid'
EMAIL_B = 'synthetic-a172-b@example.invalid'
HEADER = ','.join(TEMPLATE_HEADER)


class PilotSiteValidationHonestyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = MiningService(self.tmp.name, TOKEN, auth_iterations=1000)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.now = datetime.now(timezone.utc).replace(microsecond=0)
        self.older = (self.now - timedelta(hours=2)).isoformat()
        self.newer = (self.now - timedelta(hours=1)).isoformat()
        self.tenant_a = self.service.auth.create_tenant('Synthetic A172 Tenant A')
        self.tenant_b = self.service.auth.create_tenant('Synthetic A172 Tenant B')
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

    def request(self, method, path, *, body=None, raw=None, cookie='',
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
            resp = urlopen(req, timeout=5)
        except HTTPError as exc:
            resp = exc
        raw_body = resp.read()
        if 'json' in (resp.headers.get('Content-Type') or ''):
            return resp.status, json.loads(raw_body), resp.headers, raw_body
        return resp.status, raw_body, resp.headers, raw_body

    def login(self, email, password):
        status, payload, headers, _raw = self.request(
            'POST', '/api/pilot/login',
            body={'email': email, 'password': password}, cookie='')
        self.assertEqual(status, 200, payload)
        return headers['Set-Cookie'].split(';', 1)[0]

    def reading_body(self, site_id, measured_at=None, *, capacity=500000,
                     level=185000, burn=4200, reserve=50000):
        return {
            'site_id': site_id,
            'measured_at': measured_at or self.newer,
            'tank_capacity_l': capacity,
            'fuel_level_l': level,
            'burn_lph': burn,
            'reserve_l': reserve,
        }

    def add_manual(self, cookie, body):
        status, payload, _headers, _raw = self.request(
            'POST', '/api/pilot/readings', cookie=cookie, body=body)
        self.assertEqual(status, 201, payload)
        return payload

    def post_csv(self, cookie, text):
        return self.request('POST', '/api/pilot/readings/import',
                            cookie=cookie, raw=text.encode('utf-8'),
                            content_type='text/csv')

    @staticmethod
    def csv_row(site_id, measured_at, *, capacity=500000, level=185000,
                burn=4200, reserve=50000):
        return ','.join(str(value) for value in (
            site_id, measured_at, capacity, level, burn, reserve,
            '', '', ''))

    def snapshots(self, tenant):
        return {
            'readings': self.service.pilot_store.export_readings(tenant),
            'sites': self.service.pilot_store.list_sites(tenant),
            'audit': self.service.pilot_store.list_audit(tenant, limit=500),
        }

    def raw_db_bytes(self):
        directory = Path(self.tmp.name)
        return (
            (directory / 'pilot.sqlite3').read_bytes(),
            (directory / 'auth.sqlite3').read_bytes(),
        )

    def test_blank_whitespace_nonscalar_and_oversized_site_fields_rejected_honestly(self):
        secret_b = self.add_manual(
            self.cookie_b, self.reading_body('secret-b-site', level=222000))['reading']
        b_before = self.snapshots(self.tenant_b)

        base = self.reading_body('placeholder')
        secret_markers = (
            EMAIL_B, self.tenant_b, secret_b['id'], PASSWORD_A, PASSWORD_B,
            'secret-b-site', '222000', 'Traceback', 'sqlite', 'File "', '<',
        )
        oversized = 's' * 129
        validation_message = ('site_id must be at most 128 characters without '
                              'formula prefixes or control characters')
        manual_cases = [
            ('empty', '', ['site_id is missing'], 'validation_failed', None),
            ('spaces', '   ', ['site_id is missing'], 'validation_failed', None),
            ('nbsp_tab', '\u00a0\t', ['site_id is missing'], 'validation_failed', None),
            ('oversized', oversized, [validation_message], 'validation_failed',
             oversized),
            ('formula', '=SUM(A1)', [validation_message], 'validation_failed',
             '=SUM(A1)'),
            ('control', 'site\x7fdelete', [validation_message],
             'validation_failed', 'site\x7fdelete'),
            ('boolean', True, ['site_id must be a scalar reading value'],
             'scalar_value', None),
            ('object', {}, ['site_id must be a scalar reading value'],
             'scalar_value', None),
            ('list', [], ['site_id must be a scalar reading value'],
             'scalar_value', None),
        ]
        for label, bad_site, expected_errors, reason, echo_marker in manual_cases:
            with self.subTest(case=label):
                status, payload, headers, raw = self.request(
                    'POST', '/api/pilot/readings', cookie=self.cookie_a,
                    body={**base, 'site_id': bad_site})
                self.assertEqual(status, 422, payload)
                self.assertEqual(set(payload),
                                 {'error', 'errors', 'request_id'})
                self.assertEqual(payload['error'], 'Reading validation failed')
                self.assertEqual(payload['errors'], expected_errors)
                self.assertEqual(payload['request_id'],
                                 headers.get('X-Request-ID'))
                self.assertIsNone(headers.get('Set-Cookie'))
                raw_text = raw.decode('utf-8')
                self.assertLess(len(raw_text), 2048)
                for marker in (*secret_markers, 'placeholder'):
                    self.assertNotIn(marker, raw_text)
                if echo_marker:
                    self.assertNotIn(echo_marker, raw_text)
                self.assertEqual(reason in json.dumps(self.service.pilot_store
                                 .list_audit(self.tenant_a, limit=500)),
                                 True)
        self.assertEqual(self.service.pilot_store.export_readings(self.tenant_a), [])
        self.assertEqual(self.service.pilot_store.list_sites(self.tenant_a), [])
        audit_a = self.service.pilot_store.list_audit(self.tenant_a, limit=500)
        self.assertEqual(len(audit_a), len(manual_cases))
        self.assertEqual({item['action'] for item in audit_a}, {'reading_rejected'})
        for item, (label, _bad, _errors, reason, _echo) in zip(
                reversed(audit_a), manual_cases):
            self.assertEqual(item['tenant_id'], self.tenant_a)
            self.assertIsNone(item['entity_id'])
            self.assertEqual(item['detail']['reason'], reason)
            self.assertEqual(item['detail']['count'], 1)
        audit_blob = json.dumps(audit_a)
        for marker in (*secret_markers, oversized, '=SUM(A1)', 'placeholder'):
            self.assertNotIn(marker, audit_blob)

        # Mixed CSV with a valid leading row plus whitespace, oversized and
        # formula site rows reports exact per-row errors and stores nothing.
        rows = [
            HEADER,
            self.csv_row('site-csv-valid', self.newer),
            self.csv_row('   ', self.newer),
            self.csv_row(oversized, self.newer),
            self.csv_row('=SUM(A1)', self.newer),
        ]
        status, rejected, headers, raw = self.post_csv(
            self.cookie_a, '\n'.join(rows) + '\n')
        self.assertEqual(status, 422, rejected)
        self.assertEqual(set(rejected),
                         {'error', 'row_errors', 'imported', 'request_id'})
        self.assertEqual(rejected['error'],
                         'CSV contains row errors; no rows imported')
        self.assertEqual(rejected['imported'], 0)
        self.assertEqual(rejected['request_id'], headers.get('X-Request-ID'))
        self.assertIsNone(headers.get('Set-Cookie'))
        self.assertEqual([item['row'] for item in rejected['row_errors']],
                         [3, 4, 5])
        self.assertEqual([item['errors'] for item in rejected['row_errors']],
                         [['site_id is missing'],
                          [validation_message],
                          [validation_message]])
        rejected_text = raw.decode('utf-8')
        self.assertLess(len(rejected_text), 4096)
        for marker in (*secret_markers, 'site-csv-valid', oversized, '=SUM(A1)'):
            self.assertNotIn(marker, rejected_text)
        self.assertEqual(self.service.pilot_store.export_readings(self.tenant_a), [])
        self.assertEqual(self.service.pilot_store.list_sites(self.tenant_a), [])
        final_audit = self.service.pilot_store.list_audit(self.tenant_a, limit=500)
        self.assertEqual(final_audit[0]['action'], 'csv_import_rejected')
        self.assertEqual(final_audit[0]['detail'],
                         {'reason': 'row_errors', 'count': 3})
        self.assertEqual(self.snapshots(self.tenant_b), b_before)
        self.assertTrue(self.service.pilot_store.verify_audit_chain()['ok'])

    def test_padded_duplicate_site_within_tenant_vs_cross_tenant_and_spoof_ignored(self):
        # Spoofed body tenant/actor/source and extra fields are ignored; padded
        # site text normalizes to the canonical same site within tenant A.
        body = self.reading_body(
            '  shared-padded-site  ', measured_at=self.older,
            capacity=550000, level=200000)
        body.update({
            'tenant_id': self.tenant_b,
            'actor': EMAIL_B,
            'source': 'csv_import',
            'site_name': 'hijacked-name',
            'tank_id': 'evil-tank',
        })
        created = self.add_manual(self.cookie_a, body)
        reading_a1 = created['reading']
        self.assertEqual(reading_a1['site_id'], 'shared-padded-site')
        self.assertEqual(reading_a1['tenant_id'], self.tenant_a)
        self.assertEqual(reading_a1['actor'], EMAIL_A)
        self.assertEqual(reading_a1['source'], 'manual')
        self.assertEqual(reading_a1['tank_capacity_l'], 550000.0)
        self.assertEqual(reading_a1['fuel_level_l'], 200000.0)
        self.assertEqual(reading_a1['measured_at'], self.older)

        # CSV row with padded same site/time distinct row aggregates into the
        # same tenant A site (one site, reading_count 2), retaining session
        # tenant/actor/source.
        rows = [
            HEADER,
            self.csv_row(' shared-padded-site ', self.newer, level=180000),
        ]
        status, imported, _headers, _raw = self.post_csv(
            self.cookie_a, '\n'.join(rows) + '\n')
        self.assertEqual(status, 201, imported)
        self.assertEqual(imported['imported'], 1)
        self.assertEqual(imported['sites'], ['shared-padded-site'])
        reading_a2 = imported['readings'][0]
        self.assertEqual(reading_a2['site_id'], 'shared-padded-site')
        self.assertEqual(reading_a2['tenant_id'], self.tenant_a)
        self.assertEqual(reading_a2['actor'], EMAIL_A)
        self.assertEqual(reading_a2['source'], 'csv_import')
        a_sites = self.request('GET', '/api/pilot/sites',
                               cookie=self.cookie_a)[1]
        self.assertEqual(a_sites['count'], 1)
        self.assertEqual(a_sites['items'], [{
            'site_id': 'shared-padded-site',
            'reading_count': 2,
            'latest_measured_at': self.newer,
            'latest_imported_at': reading_a2['imported_at'],
        }])
        a_listing = self.request(
            'GET', '/api/pilot/readings?site_id=shared-padded-site',
            cookie=self.cookie_a)[1]
        self.assertEqual(a_listing['count'], 2)
        self.assertEqual({item['id'] for item in a_listing['items']},
                         {reading_a1['id'], reading_a2['id']})

        # Same canonical site name in tenant B is a separate fresh site and is
        # isolated despite identical padding/spoofed-body attempts.
        b_body = self.reading_body(' shared-padded-site ', measured_at=self.newer,
                                   level=222000)
        b_body.update({'tenant_id': self.tenant_a, 'actor': EMAIL_A})
        b_created = self.add_manual(self.cookie_b, b_body)
        reading_b = b_created['reading']
        self.assertEqual(reading_b['site_id'], 'shared-padded-site')
        self.assertEqual(reading_b['tenant_id'], self.tenant_b)
        self.assertEqual(reading_b['actor'], EMAIL_B)
        self.assertEqual(reading_b['source'], 'manual')
        b_sites = self.request('GET', '/api/pilot/sites',
                               cookie=self.cookie_b)[1]
        self.assertEqual(b_sites['count'], 1)
        self.assertEqual(b_sites['items'][0]['site_id'], 'shared-padded-site')
        self.assertEqual(b_sites['items'][0]['reading_count'], 1)
        self.assertEqual(b_sites['items'][0]['latest_measured_at'], self.newer)
        a_sites_after = self.request('GET', '/api/pilot/sites',
                                     cookie=self.cookie_a)[1]
        self.assertEqual(a_sites_after, a_sites)
        self.assertNotEqual(reading_b['id'], reading_a1['id'])
        self.assertNotEqual(reading_b['id'], reading_a2['id'])

        # Each tenant's runway uses its own latest reading/tenant and never the
        # other tenant's values; audit snapshots contain no spoofed foreign actor.
        a_runway = self.request(
            'GET', '/api/pilot/sites/shared-padded-site/runway',
            cookie=self.cookie_a)[1]
        self.assertEqual(a_runway['tenant_id'], self.tenant_a)
        self.assertEqual(a_runway['reading_id'], reading_a2['id'])
        self.assertEqual(a_runway['runway']['hours_to_reserve'], 30.95)
        self.assertEqual(a_runway['runway']['assumptions']['fuel_level_l'],
                         180000.0)
        b_runway = self.request(
            'GET', '/api/pilot/sites/shared-padded-site/runway',
            cookie=self.cookie_b)[1]
        self.assertEqual(b_runway['tenant_id'], self.tenant_b)
        self.assertEqual(b_runway['reading_id'], reading_b['id'])
        self.assertEqual(b_runway['runway']['hours_to_reserve'], 40.95)
        self.assertEqual(b_runway['runway']['assumptions']['fuel_level_l'],
                         222000.0)
        self.assertNotIn(self.tenant_b, json.dumps(a_runway))
        self.assertNotIn(EMAIL_B, json.dumps(a_runway))
        self.assertNotIn(reading_b['id'], json.dumps(a_runway))
        self.assertNotIn(self.tenant_a, json.dumps(b_runway))
        self.assertNotIn(EMAIL_A, json.dumps(b_runway))
        self.assertNotIn(reading_a1['id'], json.dumps(b_runway))
        self.assertNotIn(reading_a2['id'], json.dumps(b_runway))
        a_audit = json.dumps(self.service.pilot_store.list_audit(
            self.tenant_a, limit=500))
        b_audit = json.dumps(self.service.pilot_store.list_audit(
            self.tenant_b, limit=500))
        for marker in (self.tenant_b, EMAIL_B, reading_b['id']):
            self.assertNotIn(marker, a_audit)
        for marker in (self.tenant_a, EMAIL_A, reading_a1['id'], reading_a2['id']):
            self.assertNotIn(marker, b_audit)
        self.assertNotIn('site_name', reading_a1)
        self.assertNotIn('tank_id', reading_a1)

    def test_foreign_tenant_site_update_attempts_indistinguishable_no_leak_or_change(self):
        a_reading = self.add_manual(
            self.cookie_a, self.reading_body('a-site', level=150000))['reading']
        b_reading = self.add_manual(
            self.cookie_b, self.reading_body('b-site', level=222000))['reading']
        a_before = self.snapshots(self.tenant_a)
        b_before = self.snapshots(self.tenant_b)
        raw_before = self.raw_db_bytes()
        update_body = {
            'site_id': 'hijacked-site',
            'tank_capacity_l': 999999,
            'fuel_level_l': 1,
            'tenant_id': self.tenant_b,
            'actor': EMAIL_B,
            'note': 'secret-update-marker',
        }
        paths = (
            ('own', '/api/pilot/sites/a-site', 'a-site'),
            ('foreign', '/api/pilot/sites/b-site', 'b-site'),
            ('missing', '/api/pilot/sites/never-seen-site', 'never-seen-site'),
        )
        seen = []
        for method in ('PUT', 'PATCH'):
            for label, path, site_marker in paths:
                with self.subTest(method=method, path=label):
                    status, payload, headers, raw = self.request(
                        method, path, cookie=self.cookie_a, body=update_body)
                    self.assertEqual(status, 501, payload)
                    self.assertEqual(set(payload), {'error', 'request_id'})
                    self.assertEqual(payload['error'], 'Method not allowed')
                    self.assertEqual(payload['request_id'],
                                     headers.get('X-Request-ID'))
                    self.assertIsNone(headers.get('Set-Cookie'))
                    self.assertNotIn('Allow', headers)
                    raw_text = raw.decode('utf-8')
                    self.assertLess(len(raw_text), 1024)
                    for marker in (site_marker, 'hijacked-site',
                                   'secret-update-marker', '999999',
                                   self.tenant_b, EMAIL_B, PASSWORD_A,
                                   PASSWORD_B, 'Traceback', 'sqlite',
                                   'File "', '<'):
                        self.assertNotIn(marker, raw_text)
                    seen.append((status, payload['error']))
        self.assertEqual(seen, [(501, 'Method not allowed')] * 6)

        # Update attempts changed nothing in either tenant or raw SQLite bytes.
        self.assertEqual(self.snapshots(self.tenant_a), a_before)
        self.assertEqual(self.snapshots(self.tenant_b), b_before)
        self.assertEqual(self.raw_db_bytes(), raw_before)
        self.assertEqual(self.service.pilot_store.export_readings(
            self.tenant_a), [a_reading])
        self.assertEqual(self.service.pilot_store.export_readings(
            self.tenant_b), [b_reading])
        self.assertTrue(self.service.pilot_store.verify_audit_chain()['ok'])
        self.assertTrue(self.service.auth.verify_audit_chain()['ok'])

        # Foreign site still resolves only for its owner; A sees own site and
        # cannot distinguish foreign/missing site via GET.
        status, a_own, _headers, _raw = self.request(
            'GET', '/api/pilot/sites/a-site/runway', cookie=self.cookie_a)
        self.assertEqual(status, 200)
        self.assertEqual(a_own['tenant_id'], self.tenant_a)
        self.assertEqual(a_own['reading_id'], a_reading['id'])
        status, b_own, _headers, _raw = self.request(
            'GET', '/api/pilot/sites/b-site/runway', cookie=self.cookie_b)
        self.assertEqual(status, 200)
        self.assertEqual(b_own['tenant_id'], self.tenant_b)
        self.assertEqual(b_own['reading_id'], b_reading['id'])
        status, foreign_read, headers_f, raw_f = self.request(
            'GET', '/api/pilot/sites/b-site/runway', cookie=self.cookie_a)
        status_m, missing_read, headers_m, raw_m = self.request(
            'GET', '/api/pilot/sites/never-seen-site/runway',
            cookie=self.cookie_a)
        self.assertEqual((status, status_m), (404, 404))
        self.assertEqual({k: v for k, v in foreign_read.items()
                          if k != 'request_id'},
                         {'error': 'No ingested readings for this site'})
        self.assertEqual({k: v for k, v in foreign_read.items()
                          if k != 'request_id'},
                         {k: v for k, v in missing_read.items()
                          if k != 'request_id'})
        self.assertEqual(set(foreign_read), {'error', 'request_id'})
        self.assertNotIn('runway', foreign_read)
        self.assertNotIn('headline', foreign_read)
        for marker in ('b-site', self.tenant_b, EMAIL_B, b_reading['id']):
            self.assertNotIn(marker, raw_f.decode('utf-8'))


if __name__ == '__main__':
    unittest.main()
