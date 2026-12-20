"""A55 synthetic export completeness and tenant-isolation proof.

Synthetic/local loopback + temp SQLite only. Proves:
- CSV export and bounded readings/audit JSON pagination together retrieve every
  synthetic reading and pilot-audit row for a tenant, walking pagination to
  exhaustion beyond default limits (no silent truncation at defaults);
- another tenant's rows never appear in export, readings, or audit responses;
- formula-injection neutralization still applies on export;
- export auth/Host posture and mutation CSRF/Origin posture are unchanged.
"""
import csv
import io
import json
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

from corridor_lifeline import fuel_ingestion
from corridor_lifeline.mining_server import MiningService

TOKEN = 'x' * 32
PASSWORD_A = 'synthetic-pass-A55-a'
PASSWORD_B = 'synthetic-pass-A55-b'
EMAIL_A = 'a55-tenant-a@example.invalid'
EMAIL_B = 'a55-tenant-b@example.invalid'
BASE_TIME = datetime(2024, 1, 1, tzinfo=timezone.utc)
SITE_A = 'site-a'
SITE_B = 'site-b'
SITE_SHARED = 'shared-site'
SITE_C = 'site-c'


def make_reading(site_id, measured_at, level, *, delivery=False):
    base = datetime.fromisoformat(measured_at)
    return {
        'site_id': site_id,
        'measured_at': measured_at,
        'tank_capacity_l': 500000,
        'fuel_level_l': level,
        'burn_lph': 4200,
        'reserve_l': 50000,
        'next_delivery_at': (base + timedelta(hours=1)).isoformat() if delivery else None,
        'next_delivery_l': 120000 if delivery else None,
        'delivery_confirmed': True if delivery else False,
    }


def export_tuple(reading):
    """Comparable template fields as returned by CSV export/parse."""
    has_delivery = (reading.get('next_delivery_at') not in (None, '')
                    and reading.get('next_delivery_l') is not None)
    next_l = reading.get('next_delivery_l')
    return (
        reading['site_id'],
        reading['measured_at'],
        float(reading['tank_capacity_l']),
        float(reading['fuel_level_l']),
        float(reading['burn_lph']),
        float(reading['reserve_l']),
        reading.get('next_delivery_at') or None,
        None if next_l in (None, '') else float(next_l),
        bool(reading.get('delivery_confirmed')) and has_delivery,
    )


class PilotExportCompletenessTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.service = MiningService(self.tmp.name, TOKEN, auth_iterations=1000)
        self.addCleanup(self.service.close)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()

        def stop():
            self.server.shutdown()
            self.server.server_close()
            thread.join(timeout=5)

        self.addCleanup(stop)
        self.port = self.server.server_port
        self.base = f'http://127.0.0.1:{self.port}'
        self.tenant_a = self.service.auth.create_tenant('Synthetic A55 Tenant A')
        self.tenant_b = self.service.auth.create_tenant('Synthetic A55 Tenant B')
        self.service.auth.create_user(self.tenant_a, EMAIL_A, PASSWORD_A, 'member')
        self.service.auth.create_user(self.tenant_b, EMAIL_B, PASSWORD_B, 'member')

    def request(self, method, path, *, cookie='', body=None, raw=None, extra=None,
                origin=True, csrf=True, content_type=None):
        headers = {}
        if origin:
            headers['Origin'] = self.base
        if csrf:
            headers['X-AtlasIQ-Token'] = self.service.csrf
        if cookie:
            headers['Cookie'] = cookie
        payload = None
        if raw is not None:
            payload = raw
            if content_type:
                headers['Content-Type'] = content_type
        elif body is not None:
            payload = json.dumps(body).encode('utf-8')
            headers['Content-Type'] = 'application/json'
        headers.update(extra or {})
        req = Request(self.base + path, data=payload, headers=headers, method=method)
        try:
            resp = urlopen(req, timeout=10)
        except HTTPError as exc:
            resp = exc
        data = resp.read()
        response_headers = resp.headers
        ctype = response_headers.get('Content-Type') or ''
        if 'json' in ctype and data:
            parsed = json.loads(data.decode('utf-8'))
        else:
            parsed = data
        return resp.status, parsed, response_headers

    def login(self, email, password):
        status, payload, headers = self.request(
            'POST', '/api/pilot/login', body={'email': email, 'password': password})
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload['status'], 'authenticated')
        return headers['Set-Cookie'].split(';', 1)[0]

    def shared_cookie(self):
        status, payload, headers = self.request(
            'POST', '/api/login', body={'token': TOKEN})
        self.assertEqual(status, 200, payload)
        return headers['Set-Cookie'].split(';', 1)[0]

    def seed(self, tenant, readings, *, actor, source='manual'):
        stored = self.service.pilot_store.insert_readings(
            tenant, readings, actor=actor, source=source)
        return stored, {item['reading']['id']: item['reading'] for item in stored}

    def collect_pages(self, path, cookie, page_size, *, total_expected,
                      expect_count=False):
        items = []
        offset = 0
        pages = 0
        max_pages = total_expected // page_size + 4
        sep = '&' if '?' in path else '?'
        while True:
            status, payload, _headers = self.request(
                'GET', f'{path}{sep}limit={page_size}&offset={offset}', cookie=cookie)
            self.assertEqual(status, 200, payload)
            self.assertIsInstance(payload, dict)
            page_items = payload.get('items')
            self.assertIsInstance(page_items, list)
            if expect_count:
                self.assertEqual(payload.get('count'), len(page_items))
            self.assertLessEqual(len(page_items), page_size)
            if not page_items:
                break
            pages += 1
            self.assertLessEqual(pages, max_pages,
                                 'pagination did not reach exhaustion')
            items.extend(page_items)
            offset += page_size
        return items, pages

    def test_csv_export_and_readings_audit_pagination_are_complete_and_isolated(self):
        cookie_a = self.login(EMAIL_A, PASSWORD_A)
        cookie_b = self.login(EMAIL_B, PASSWORD_B)

        # Tenant A: 230 synthetic readings across 3 sites (mix of manual/CSV
        # source, a few with confirmed delivery) so BOTH default limits
        # (readings=100, pilot audit=200) are exceeded.
        a_readings = []
        for index in range(230):
            site = (SITE_A, SITE_B, SITE_SHARED)[index % 3]
            measured = (BASE_TIME + timedelta(seconds=index)).isoformat()
            a_readings.append(make_reading(
                site, measured, 150000 + index, delivery=(index % 17 == 0)))
        stored_a_manual, map_a_manual = self.seed(
            self.tenant_a, a_readings[:90], actor=EMAIL_A, source='manual')
        stored_a_csv, map_a_csv = self.seed(
            self.tenant_a, a_readings[90:], actor=EMAIL_A, source='csv_import')
        self.assertEqual(len(stored_a_manual) + len(stored_a_csv), 230)
        expected_a = {**map_a_manual, **map_a_csv}
        expected_a_ids = set(expected_a)

        # Tenant B: 19 synthetic readings deliberately reuse site names and
        # distinct timestamps/levels so any leakage is observable.
        b_readings = []
        for index in range(19):
            site = (SITE_A, SITE_SHARED, SITE_C)[index % 3]
            measured = (BASE_TIME + timedelta(seconds=10000 + index)).isoformat()
            b_readings.append(make_reading(site, measured, 200000 + index))
        stored_b, map_b = self.seed(
            self.tenant_b, b_readings, actor=EMAIL_B, source='manual')
        self.assertEqual(len(stored_b), 19)
        expected_b = {**map_b}
        expected_b_ids = set(expected_b)
        b_levels = {float(200000 + index) for index in range(19)}
        self.assertFalse(expected_a_ids & expected_b_ids)

        # --- CSV export: every tenant A row, ordered by UTC measured_at,
        # exact template fields, no tenant B rows ---
        status, raw_a, headers_a = self.request(
            'GET', '/api/pilot/export.csv', cookie=cookie_a)
        self.assertEqual(status, 200)
        self.assertIn('text/csv', headers_a.get('Content-Type', ''))
        self.assertIn('atlasiq-all-sites-readings.csv',
                      headers_a.get('Content-Disposition', ''))
        parsed_a, errors = fuel_ingestion.parse_csv(raw_a.decode('utf-8'))
        self.assertEqual(errors, [])
        self.assertEqual(len(parsed_a), 230)
        expected_a_order = sorted(
            expected_a.values(),
            key=lambda r: datetime.fromisoformat(r['measured_at']).astimezone(timezone.utc))
        self.assertEqual([export_tuple(r) for r in parsed_a],
                         [export_tuple(r) for r in expected_a_order])
        self.assertFalse({r['fuel_level_l'] for r in parsed_a} & b_levels)
        self.assertEqual({r['site_id'] for r in parsed_a},
                         {SITE_A, SITE_B, SITE_SHARED})

        # One-site export is a complete own-site slice and still hides B.
        status, raw_site_b, _headers = self.request(
            'GET', f'/api/pilot/sites/{SITE_B}/export.csv', cookie=cookie_a)
        self.assertEqual(status, 200)
        parsed_site_b, errors = fuel_ingestion.parse_csv(raw_site_b.decode('utf-8'))
        self.assertEqual(errors, [])
        expected_site_b = sorted(
            [r for r in expected_a.values() if r['site_id'] == SITE_B],
            key=lambda r: datetime.fromisoformat(r['measured_at']).astimezone(timezone.utc))
        self.assertEqual([export_tuple(r) for r in parsed_site_b],
                         [export_tuple(r) for r in expected_site_b])
        self.assertFalse({r['fuel_level_l'] for r in parsed_site_b} & b_levels)

        # --- Readings JSON: default queried slice is 100 (not full 230), and
        # bounded pagination walks to exhaustion collecting every A row. ---
        status, default_readings, _ = self.request(
            'GET', '/api/pilot/readings', cookie=cookie_a)
        self.assertEqual(status, 200)
        self.assertEqual(default_readings['count'], 100)
        self.assertEqual(len(default_readings['items']), 100)
        default_ids = [item['id'] for item in default_readings['items']]
        expected_newest = sorted(
            expected_a.values(),
            key=lambda r: datetime.fromisoformat(r['measured_at']).astimezone(timezone.utc),
            reverse=True)
        self.assertEqual(default_ids, [r['id'] for r in expected_newest[:100]])
        self.assertFalse(set(default_ids) & expected_b_ids)
        self.assertLess(len(default_ids), len(expected_a_ids))

        read_items, pages = self.collect_pages(
            '/api/pilot/readings', cookie_a, 37,
            total_expected=len(expected_a_ids), expect_count=True)
        self.assertGreater(pages, 1)
        self.assertEqual(len(read_items), 230)
        read_ids = [item['id'] for item in read_items]
        self.assertEqual(len(read_ids), len(set(read_ids)))
        self.assertEqual(set(read_ids), expected_a_ids)
        self.assertFalse(set(read_ids) & expected_b_ids)
        self.assertTrue(set(default_ids) < set(read_ids))
        for item in read_items:
            self.assertEqual(item['tenant_id'], self.tenant_a)
            self.assertEqual(item['actor'], EMAIL_A)
            self.assertNotEqual(item['tenant_id'], self.tenant_b)
        # Site-filtered pagination is complete for that own-tenant site.
        site_b_expected_ids = {
            rid for rid, reading in expected_a.items() if reading['site_id'] == SITE_B}
        site_b_items, _ = self.collect_pages(
            f'/api/pilot/readings?site_id={SITE_B}', cookie_a, 29,
            total_expected=len(site_b_expected_ids), expect_count=True)
        self.assertEqual({item['id'] for item in site_b_items}, site_b_expected_ids)
        self.assertEqual(len(site_b_items), len(site_b_expected_ids))

        # --- Audit JSON: 230 reading audit rows + all-sites + site-b export
        # rows = 232; default limit 200 is incomplete, pagination gets all. ---
        expected_audit = self.service.pilot_store.list_audit(self.tenant_a, limit=500)
        self.assertEqual(len(expected_audit), 232)
        self.assertGreater(len(expected_audit), 200)
        expected_audit_ids = [item['id'] for item in expected_audit]
        expected_auth_a = self.service.auth.audit_for_tenant(self.tenant_a, 100)
        self.assertTrue(expected_auth_a)
        self.assertTrue(all(entry['tenant_id'] == self.tenant_a
                            for entry in expected_auth_a))

        status, default_audit, _ = self.request(
            'GET', '/api/pilot/audit', cookie=cookie_a)
        self.assertEqual(status, 200)
        self.assertEqual(len(default_audit['items']), 200)
        self.assertEqual([item['id'] for item in default_audit['items']],
                         expected_audit_ids[:200])
        self.assertEqual(default_audit['auth_entries'], expected_auth_a)
        self.assertLess(len(default_audit['items']), len(expected_audit_ids))

        audit_items, _audit_pages = self.collect_pages(
            '/api/pilot/audit', cookie_a, 43,
            total_expected=len(expected_audit_ids))
        self.assertEqual(len(audit_items), 232)
        audit_ids = [item['id'] for item in audit_items]
        self.assertEqual(len(audit_ids), len(set(audit_ids)))
        self.assertEqual(audit_ids, expected_audit_ids)
        actions = [item['action'] for item in audit_items]
        self.assertGreaterEqual(actions.count('reading_csv_import'), 140)
        self.assertGreaterEqual(actions.count('reading_manual'), 90)
        self.assertEqual(actions.count('data_export_all'), 1)
        self.assertEqual(actions.count('data_export'), 1)
        for item in audit_items:
            self.assertEqual(item['tenant_id'], self.tenant_a)
            self.assertEqual(item['actor'], EMAIL_A)
            self.assertNotEqual(item['tenant_id'], self.tenant_b)
        audit_blob = json.dumps(audit_items)
        for foreign_id in expected_b_ids:
            self.assertNotIn(foreign_id, audit_blob)
        self.assertNotIn(EMAIL_B, audit_blob)
        self.assertNotIn(self.tenant_b, audit_blob)

        # --- Tenant B gets exactly its own export/readings/audit, never A's. ---
        status, raw_b, _ = self.request(
            'GET', '/api/pilot/export.csv', cookie=cookie_b)
        self.assertEqual(status, 200)
        parsed_b, errors = fuel_ingestion.parse_csv(raw_b.decode('utf-8'))
        self.assertEqual(errors, [])
        self.assertEqual(len(parsed_b), 19)
        expected_b_order = sorted(
            expected_b.values(),
            key=lambda r: datetime.fromisoformat(r['measured_at']).astimezone(timezone.utc))
        self.assertEqual([export_tuple(r) for r in parsed_b],
                         [export_tuple(r) for r in expected_b_order])
        self.assertFalse({r['fuel_level_l'] for r in parsed_b}
                         & {float(150000 + i) for i in range(230)})
        status, b_readings, _ = self.request(
            'GET', '/api/pilot/readings?limit=500', cookie=cookie_b)
        self.assertEqual(status, 200)
        self.assertEqual({item['id'] for item in b_readings['items']}, expected_b_ids)
        for item in b_readings['items']:
            self.assertEqual(item['tenant_id'], self.tenant_b)
            self.assertEqual(item['actor'], EMAIL_B)
        status, b_audit, _ = self.request(
            'GET', '/api/pilot/audit?limit=500', cookie=cookie_b)
        self.assertEqual(status, 200)
        self.assertEqual(len(b_audit['items']), 20)  # 19 readings + B's export row
        b_audit_blob = json.dumps(b_audit['items'])
        for own_id in expected_a_ids:
            self.assertNotIn(own_id, b_audit_blob)
        self.assertNotIn(EMAIL_A, b_audit_blob)
        self.assertNotIn(self.tenant_a, b_audit_blob)
        for item in b_audit['items']:
            self.assertEqual(item['tenant_id'], self.tenant_b)
            self.assertEqual(item['actor'], EMAIL_B)
        for entry in b_audit['auth_entries']:
            self.assertEqual(entry['tenant_id'], self.tenant_b)

    def test_export_neutralises_formula_cells_for_synthetic_legacy_rows(self):
        cookie_a = self.login(EMAIL_A, PASSWORD_A)
        # Normal HTTP validation rejects formula site ids; these rows simulate
        # legacy/synthetic stored values to prove the export path still applies
        # spreadsheet-formula neutralization to every text cell.
        synthetic_rows = [
            make_reading('=1+1', '2026-01-01T00:00:00+00:00', 185000),
            make_reading('\ufeff=1+1', '2026-01-01T00:01:00+00:00', 180000),
            make_reading(SITE_A, '2026-01-01T00:02:00+00:00', 175000),
        ]
        synthetic_rows[2]['next_delivery_at'] = '@SUM(1)'
        synthetic_rows[2]['next_delivery_l'] = 120000
        synthetic_rows[2]['delivery_confirmed'] = 'yes'
        self.seed(self.tenant_a, synthetic_rows, actor=EMAIL_A, source='manual')

        # Ingestion validation still rejects formula-prefixed site ids.
        before = len(self.service.pilot_store.list_readings(self.tenant_a, limit=500))
        status, payload, _ = self.request(
            'POST', '/api/pilot/readings', cookie=cookie_a,
            body=make_reading('=2+2', '2026-01-01T00:03:00+00:00', 170000))
        self.assertEqual(status, 422, payload)
        self.assertEqual(payload.get('error'), 'Reading validation failed')
        self.assertEqual(
            len(self.service.pilot_store.list_readings(self.tenant_a, limit=500)),
            before)

        status, raw_all, _ = self.request(
            'GET', '/api/pilot/export.csv', cookie=cookie_a)
        self.assertEqual(status, 200)
        exported = list(csv.DictReader(io.StringIO(raw_all.decode('utf-8'))))
        self.assertEqual(len(exported), 3)
        by_site = {row['site_id']: row for row in exported}
        self.assertIn("'=1+1", by_site)
        self.assertIn("'\ufeff=1+1", by_site)
        self.assertIn(SITE_A, by_site)
        self.assertEqual(by_site[SITE_A]['next_delivery_at'], "'@SUM(1)")
        self.assertEqual(by_site[SITE_A]['delivery_confirmed'], 'yes')
        self.assertNotIn('=1+1', by_site)
        self.assertNotIn('\ufeff=1+1', by_site)

        # Single-site export applies the same neutralization and only includes
        # the requested own-tenant site.
        status, raw_site, _ = self.request(
            'GET', f'/api/pilot/sites/{SITE_A}/export.csv', cookie=cookie_a)
        self.assertEqual(status, 200)
        site_rows = list(csv.DictReader(io.StringIO(raw_site.decode('utf-8'))))
        self.assertEqual(len(site_rows), 1)
        self.assertEqual(site_rows[0]['site_id'], SITE_A)
        self.assertEqual(site_rows[0]['next_delivery_at'], "'@SUM(1)")

        # A formula site id is still addressable with URL quoting and is
        # neutralized in the one-site export too.
        status, raw_formula, _ = self.request(
            'GET', f'/api/pilot/sites/{quote("=1+1", safe="")}/export.csv',
            cookie=cookie_a)
        self.assertEqual(status, 200)
        formula_rows = list(csv.DictReader(io.StringIO(raw_formula.decode('utf-8'))))
        self.assertEqual(len(formula_rows), 1)
        self.assertEqual(formula_rows[0]['site_id'], "'=1+1")

    def test_export_auth_host_and_mutation_csrf_posture_unchanged(self):
        cookie_a = self.login(EMAIL_A, PASSWORD_A)
        self.seed(self.tenant_a,
                  [make_reading(SITE_A, '2026-01-01T00:00:00+00:00', 185000)],
                  actor=EMAIL_A)
        shared = self.shared_cookie()
        export_paths = ('/api/pilot/export.csv',
                        f'/api/pilot/sites/{SITE_A}/export.csv')

        def audit_count():
            return len(self.service.pilot_store.list_audit(self.tenant_a, limit=500))

        before = audit_count()
        # Auth posture: no cookie, shared demo cookie, and invalid pilot cookie
        # are all rejected with 401 and no export audit side effect.
        for path in export_paths:
            for cookie in ('', shared, 'atlasiq_pilot_session=invalid'):
                status, payload, headers = self.request('GET', path, cookie=cookie)
                self.assertEqual(status, 401, (path, cookie, payload))
                self.assertEqual(payload.get('error'),
                                 'Sign in with a pilot account to continue.')
                self.assertNotIn('Set-Cookie', headers)
                self.assertEqual(audit_count(), before)
        # Host posture: valid cookie but disallowed Host is 403 with no effect.
        for path in export_paths:
            status, payload, headers = self.request(
                'GET', path, cookie=cookie_a, extra={'Host': 'evil.example.test'})
            self.assertEqual(status, 403, payload)
            self.assertEqual(payload.get('error'), 'Host not allowed')
            self.assertNotIn('Set-Cookie', headers)
            self.assertEqual(audit_count(), before)

        # Current GET contract: valid auth + Host is enough (GET is not a
        # CSRF-protected mutation); explicitly omit Origin/CSRF to prove the
        # posture is unchanged and no new accidental requirement was added.
        status, raw, headers = self.request(
            'GET', '/api/pilot/export.csv', cookie=cookie_a,
            origin=False, csrf=False)
        self.assertEqual(status, 200)
        self.assertIn('text/csv', headers.get('Content-Type', ''))
        self.assertEqual(audit_count(), before + 1)
        # Wrong/absent Origin/CSRF on a mutating route is still rejected 403
        # with no reading/audit side effect.
        reading_body = make_reading(SITE_B, '2026-01-01T00:01:00+00:00', 180000)
        for kwargs in ({'origin': False, 'csrf': False},
                       {'origin': False, 'csrf': True},
                       {'origin': True, 'csrf': False}):
            status, payload, headers = self.request(
                'POST', '/api/pilot/readings', cookie=cookie_a,
                body=reading_body, **kwargs)
            self.assertEqual(status, 403, (kwargs, payload))
            self.assertNotIn('Set-Cookie', headers)
        self.assertEqual(
            len(self.service.pilot_store.list_readings(self.tenant_a, limit=500)),
            1)
        self.assertEqual(audit_count(), before + 1)
        # A wrong/non-ASCII CSRF value on DELETE is still 403 and deletes nothing.
        status, payload, _ = self.request(
            'DELETE', f'/api/pilot/sites/{SITE_A}/readings', cookie=cookie_a,
            extra={'X-AtlasIQ-Token': 'wrong-token'}, body={'confirm': SITE_A})
        self.assertEqual(status, 403, payload)
        self.assertEqual(
            len(self.service.pilot_store.list_readings(self.tenant_a, limit=500)),
            1)


if __name__ == '__main__':
    unittest.main()
