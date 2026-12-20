"""A167 synthetic proof: pilot tenant data-export completeness and isolation.

Audit summary (existing coverage cited, not duplicated):
- Export implementation is ``corridor_lifeline/pilot_data.py:475-485``
  (tenant + optional site filter, oldest-first UTC order) and
  ``corridor_lifeline/fuel_ingestion.py:365-385`` (template CSV writer with
  delivery fields); HTTP export routes/audit/404-empty behaviour are
  ``corridor_lifeline/mining_server.py:805-827,1160-1186``.
- A145 round-trip import/remap/duplicate/rejection proof already lives in
  ``tests/test_pilot_export_roundtrip_isolation.py:226-556``; this file does
  not repeat import round-trip, duplicate re-import or rejected-row tests.
- Existing export completeness/pagination/formula-neutralisation/auth posture
  are covered by ``tests/test_pilot_export_completeness.py:170-460``; existing
  deletion cascade and cross-tenant same-name deletion/export are covered by
  ``tests/test_pilot_http.py:927-978,1034-1098``; site create/update/rename/
  archive endpoints are absent per ``tests/test_pilot_site_lifecycle.py:108-148``
  and ``docs/pilot-api-wiring.md:185-188``.

Focused uncovered combination covered here only, over synthetic temp SQLite /
loopback HTTP:
- all-own-tenant and site-scoped CSV exports include every own row across
  multiple sites with the exact confirmed/unconfirmed/no delivery fields,
  while another tenant using the *same site ids and timestamps* never appears
  in any export or audit response;
- a fresh empty tenant exports honestly empty: all-sites and site-scoped export
  return the documented 404 with no row, no cross-tenant leakage and no export
  audit side effect, even while another tenant has a same-named site;
- pilot has no soft-delete/archive endpoint (archival attempt returns generic
  404 and mutates nothing); the documented site-readings DELETE hard-deletes
  only the requesting tenant's named site. Export after deletion matches
  ``docs/pilot-api-wiring.md:70-73,158-160,185-188`` and
  ``docs/agent-team/pilot-data-lifecycle-offboarding.md:55-57,80-88,261-300``:
  deleted site rows disappear from all/site export and 404, remaining own sites
  (and their deliveries) stay complete, prior reading audit snapshots and the
  new ``data_deletion`` audit row remain, another tenant's same-named site and
  export bytes stay untouched, and after deleting all own sites all-sites
  export returns honest 404 without adding an export audit row.

Synthetic/local only; 0 production changes unless a real defect is proven
failing-first; no frontend/UI, secrets, deployment, provider calls, package
installs or buyer contact.
"""
from datetime import datetime, timezone
from http.server import ThreadingHTTPServer
import json
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline import fuel_ingestion
from corridor_lifeline.fuel_ingestion import TEMPLATE_HEADER
from corridor_lifeline.mining_server import MiningService

TOKEN = 'p' * 32
PASSWORD_A = 'synthetic-pass-A167-a'
PASSWORD_B = 'synthetic-pass-A167-b'
PASSWORD_C = 'synthetic-pass-A167-c'
EMAIL_A = 'a167-tenant-a@example.invalid'
EMAIL_B = 'a167-tenant-b@example.invalid'
EMAIL_C = 'a167-tenant-c@example.invalid'
HEADER = ','.join(TEMPLATE_HEADER)

# Shared site names and timestamps across tenants make cross-tenant leakage
# observable; delivery values/levels differ per tenant.
PLAN_A = (
    ('shared', '2026-12-17T20:00:00+00:00', 230000, None, None, False),
    ('north', '2026-12-17T21:00:00+00:00', 91000, None, None, False),
    ('north', '2026-12-18T06:00:00+08:00', 185000,
     '2026-12-18T02:00:00+00:00', 120000, True),
    ('south', '2026-12-17T23:00:00+00:00', 140000,
     '2026-12-18T07:00:00+00:00', 75000, False),
    ('south', '2026-12-18T00:30:00+00:00', 150000,
     '2026-12-18T08:00:00+00:00', 90000, True),
)
PLAN_B = (
    ('shared', '2026-12-17T20:00:00+00:00', 441000, None, None, False),
    ('north', '2026-12-17T21:00:00+00:00', 411000,
     '2026-12-18T03:00:00+00:00', 333000, True),
    ('north', '2026-12-18T06:00:00+08:00', 421000,
     '2026-12-18T04:00:00+00:00', 222000, False),
    ('south', '2026-12-17T23:00:00+00:00', 431000, None, None, False),
)


def template_tuple(reading):
    """Comparable template columns, including confirmed delivery state."""
    has_delivery = (reading.get('next_delivery_at') not in (None, '')
                    and reading.get('next_delivery_l') is not None)
    next_l = reading.get('next_delivery_l')
    return (
        reading['site_id'], reading['measured_at'],
        float(reading['tank_capacity_l']), float(reading['fuel_level_l']),
        float(reading['burn_lph']), float(reading['reserve_l']),
        reading.get('next_delivery_at') or None,
        None if next_l in (None, '') else float(next_l),
        bool(reading.get('delivery_confirmed')) and has_delivery,
    )


def utc_measured(reading):
    return datetime.fromisoformat(
        str(reading['measured_at']).replace('Z', '+00:00')).astimezone(timezone.utc)


class PilotTenantExportIsolationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = MiningService(self.tmp.name, TOKEN, auth_iterations=1000)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.tenant_a = self.service.auth.create_tenant('Synthetic A167 Tenant A')
        self.tenant_b = self.service.auth.create_tenant('Synthetic A167 Tenant B')
        self.tenant_c = self.service.auth.create_tenant('Synthetic A167 Tenant C')
        self.service.auth.create_user(self.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        self.service.auth.create_user(self.tenant_b, EMAIL_B, PASSWORD_B, 'member')
        self.service.auth.create_user(self.tenant_c, EMAIL_C, PASSWORD_C, 'member')
        self.cookie_a = self.login(EMAIL_A, PASSWORD_A)
        self.cookie_b = self.login(EMAIL_B, PASSWORD_B)
        self.cookie_c = self.login(EMAIL_C, PASSWORD_C)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.service.close()
        self.tmp.cleanup()

    def request(self, method, path, *, cookie='', body=None):
        headers = {'Origin': self.base, 'X-AtlasIQ-Token': self.service.csrf}
        if cookie:
            headers['Cookie'] = cookie
        data = None
        if body is not None:
            data = json.dumps(body).encode('utf-8')
            headers['Content-Type'] = 'application/json'
        req = Request(self.base + path, data=data, headers=headers, method=method)
        try:
            resp = urlopen(req, timeout=5)
        except HTTPError as exc:
            resp = exc
        raw = resp.read()
        if 'json' in (resp.headers.get('Content-Type') or '') and raw:
            parsed = json.loads(raw.decode('utf-8'))
        else:
            parsed = raw
        return resp.status, parsed, resp.headers, raw

    def login(self, email, password):
        status, payload, headers, _raw = self.request(
            'POST', '/api/pilot/login', body={'email': email, 'password': password})
        self.assertEqual(status, 200, payload)
        return headers['Set-Cookie'].split(';', 1)[0]

    def reading_body(self, site, measured_at, level, delivery_at, delivery_l,
                     confirmed):
        body = {
            'site_id': site,
            'measured_at': measured_at,
            'tank_capacity_l': 500000,
            'fuel_level_l': level,
            'burn_lph': 4200,
            'reserve_l': 50000,
        }
        if delivery_at is not None:
            body.update({
                'next_delivery_at': delivery_at,
                'next_delivery_l': delivery_l,
                'delivery_confirmed': confirmed,
            })
        return body

    def seed(self, cookie, tenant, plan):
        ids_by_site = {}
        for site, measured_at, level, delivery_at, delivery_l, confirmed in plan:
            status, payload, headers, _raw = self.request(
                'POST', '/api/pilot/readings', cookie=cookie,
                body=self.reading_body(site, measured_at, level, delivery_at,
                                       delivery_l, confirmed))
            self.assertEqual(status, 201, payload)
            self.assertEqual(payload['reading']['tenant_id'], tenant)
            self.assertEqual(payload['reading']['site_id'], site)
            self.assertNotIn('Set-Cookie', headers)
            ids_by_site.setdefault(site, []).append(payload['reading']['id'])
        return ids_by_site

    def export_rows(self, cookie, expected_rows, site=None):
        path = '/api/pilot/export.csv' if site is None else f'/api/pilot/sites/{site}/export.csv'
        status, body, headers, raw = self.request('GET', path, cookie=cookie)
        self.assertEqual(status, 200, body)
        self.assertNotIn('Set-Cookie', headers)
        self.assertIn('text/csv', headers.get('Content-Type', ''))
        filename = ('atlasiq-all-sites-readings.csv' if site is None
                    else f'atlasiq-{site}-readings.csv')
        self.assertIn(f'filename="{filename}"',
                      headers.get('Content-Disposition', ''))
        text = raw.decode('utf-8')
        self.assertEqual(text.splitlines()[0], HEADER)
        parsed, errors = fuel_ingestion.parse_csv(text)
        self.assertEqual(errors, [])
        self.assertEqual(
            [template_tuple(row) for row in parsed],
            [template_tuple(row) for row in sorted(expected_rows, key=utc_measured)])
        return text, parsed

    def assert_empty_export_404(self, cookie, site=None):
        path = '/api/pilot/export.csv' if site is None else f'/api/pilot/sites/{site}/export.csv'
        status, payload, headers, _raw = self.request('GET', path, cookie=cookie)
        self.assertEqual(status, 404, payload)
        self.assertIsInstance(payload, dict)
        self.assertEqual(payload['error'], 'No ingested readings found for export')
        self.assertIn('request_id', payload)
        self.assertNotIn('csv', payload)
        self.assertNotIn('Set-Cookie', headers)
        return payload

    def test_export_completeness_and_isolation_across_sites_readings_deliveries(self):
        ids_a = self.seed(self.cookie_a, self.tenant_a, PLAN_A)
        ids_b = self.seed(self.cookie_b, self.tenant_b, PLAN_B)
        rows_a = self.service.pilot_store.export_readings(self.tenant_a)
        rows_b = self.service.pilot_store.export_readings(self.tenant_b)
        self.assertEqual(len(rows_a), 5)
        self.assertEqual(len(rows_b), 4)
        self.assertTrue({r['tenant_id'] for r in rows_a} == {self.tenant_a})
        self.assertTrue({r['tenant_id'] for r in rows_b} == {self.tenant_b})
        self.assertTrue({r['id'] for r in rows_a}.isdisjoint({r['id'] for r in rows_b}))

        text_a, parsed_a = self.export_rows(self.cookie_a, rows_a)
        self.assertEqual(len(parsed_a), 5)
        self.assertEqual({r['site_id'] for r in parsed_a}, {'north', 'south', 'shared'})
        self.assertEqual(
            [r['site_id'] for r in parsed_a],
            ['shared', 'north', 'north', 'south', 'south'])
        # Tenant A's confirmed/unconfirmed/no-delivery fields survive exactly.
        north_a = [r for r in parsed_a if r['site_id'] == 'north']
        self.assertEqual(
            [(r['next_delivery_at'], r['next_delivery_l'], r['delivery_confirmed'])
             for r in north_a],
            [(None, None, False),
             ('2026-12-18T02:00:00+00:00', 120000.0, True)])
        south_a = [r for r in parsed_a if r['site_id'] == 'south']
        self.assertEqual(
            [(r['next_delivery_at'], r['next_delivery_l'], r['delivery_confirmed'])
             for r in south_a],
            [('2026-12-18T07:00:00+00:00', 75000.0, False),
             ('2026-12-18T08:00:00+00:00', 90000.0, True)])
        shared_a = [r for r in parsed_a if r['site_id'] == 'shared']
        self.assertEqual(
            [(r['next_delivery_at'], r['next_delivery_l'], r['delivery_confirmed'])
             for r in shared_a],
            [(None, None, False)])
        # No tenant B ids, tenant/actor emails, levels or delivery litres leak.
        for marker in (EMAIL_B, self.tenant_b, *ids_b['north'], *ids_b['south'],
                       *ids_b['shared'], '411000', '421000', '431000', '441000',
                       '333000', '222000'):
            self.assertNotIn(marker, text_a)
        for marker in (EMAIL_A, self.tenant_a, 'tenant_id', 'reading_id'):
            self.assertNotIn(marker, text_a)

        # Site-scoped exports are complete for own site and never cross tenant.
        text_a_north, _parsed = self.export_rows(
            self.cookie_a, [r for r in rows_a if r['site_id'] == 'north'], site='north')
        for marker in ('south', 'shared', '140000', '150000', '230000',
                       *ids_b['north'], '411000', '421000', '333000', '222000'):
            self.assertNotIn(marker, text_a_north)
        text_b_north, parsed_b_north = self.export_rows(
            self.cookie_b, [r for r in rows_b if r['site_id'] == 'north'], site='north')
        self.assertEqual(len(parsed_b_north), 2)
        self.assertNotEqual(text_b_north, text_a_north)
        for marker in ('91000', '185000', '120000', *ids_a['north'], EMAIL_A):
            self.assertNotIn(marker, text_b_north)

        text_b, parsed_b = self.export_rows(self.cookie_b, rows_b)
        self.assertEqual(len(parsed_b), 4)
        self.assertEqual({r['site_id'] for r in parsed_b}, {'north', 'south', 'shared'})
        for marker in (EMAIL_A, self.tenant_a, *ids_a['north'], *ids_a['south'],
                       *ids_a['shared'], '91000', '185000', '140000', '150000',
                       '230000', '120000', '75000', '90000'):
            self.assertNotIn(marker, text_b)
        # Audit is tenant-scoped and records only this test's own export actions.
        audit_a = self.request('GET', '/api/pilot/audit', cookie=self.cookie_a)[1]['items']
        audit_b = self.request('GET', '/api/pilot/audit', cookie=self.cookie_b)[1]['items']
        actions_a = [i['action'] for i in audit_a]
        actions_b = [i['action'] for i in audit_b]
        self.assertEqual(actions_a.count('data_export_all'), 1)
        self.assertEqual(actions_a.count('data_export'), 1)
        self.assertEqual(actions_b.count('data_export_all'), 1)
        self.assertEqual(actions_b.count('data_export'), 1)
        self.assertNotIn(EMAIL_B, json.dumps(audit_a))
        self.assertNotIn(EMAIL_A, json.dumps(audit_b))

    def test_empty_tenant_exports_honestly_empty_without_leaking_other_tenant(self):
        # Another tenant has data under the same site name; empty C stays empty.
        ids_a = self.seed(self.cookie_a, self.tenant_a, PLAN_A[:2])
        rows_a_before = self.service.pilot_store.export_readings(self.tenant_a)
        self.assertEqual(self.service.pilot_store.export_readings(self.tenant_c), [])
        self.assertEqual(self.service.pilot_store.list_sites(self.tenant_c), [])

        self.assert_empty_export_404(self.cookie_c)
        self.assert_empty_export_404(self.cookie_c, site='north')
        self.assert_empty_export_404(self.cookie_c, site='never-seen')
        self.assertEqual(self.service.pilot_store.list_audit(self.tenant_c), [])
        self.assertEqual(self.service.pilot_store.export_readings(self.tenant_c), [])
        self.assertEqual(self.service.pilot_store.list_sites(self.tenant_c), [])

        # Failed empty exports did not disturb A's data or add A/C audit rows.
        text_a, _parsed = self.export_rows(self.cookie_a, rows_a_before)
        self.assertNotIn('No ingested readings found for export', text_a)
        audit_a = self.request('GET', '/api/pilot/audit', cookie=self.cookie_a)[1]['items']
        self.assertEqual([i['action'] for i in audit_a].count('data_export_all'), 1)
        self.assertEqual(self.service.pilot_store.list_audit(self.tenant_c), [])
        self.assertTrue({r['tenant_id'] for r in rows_a_before} == {self.tenant_a})
        self.assertIn('north', {r['site_id'] for r in rows_a_before})

    def test_export_after_documented_hard_delete_matches_behaviour_and_isolates(self):
        ids_a = self.seed(self.cookie_a, self.tenant_a, PLAN_A)
        ids_b = self.seed(self.cookie_b, self.tenant_b, PLAN_B)
        rows_a_before = self.service.pilot_store.export_readings(self.tenant_a)
        rows_b_before = self.service.pilot_store.export_readings(self.tenant_b)
        self.assertEqual(len(rows_a_before), 5)
        self.assertEqual(len(rows_b_before), 4)

        # No soft-delete/archive endpoint exists: archive attempt is generic 404
        # and mutates neither tenant's export rows.
        status, payload, headers, _raw = self.request(
            'POST', '/api/pilot/sites/south/archive', cookie=self.cookie_a,
            body={'archived': True})
        self.assertEqual(status, 404, payload)
        self.assertEqual(payload['error'], 'Not found')
        self.assertNotIn('Set-Cookie', headers)
        self.assertEqual(self.service.pilot_store.export_readings(self.tenant_a),
                         rows_a_before)
        self.assertEqual(self.service.pilot_store.export_readings(self.tenant_b),
                         rows_b_before)

        self.export_rows(self.cookie_a, rows_a_before)
        b_all_before, _ = self.export_rows(self.cookie_b, rows_b_before)
        b_north_before, _ = self.export_rows(
            self.cookie_b, [r for r in rows_b_before if r['site_id'] == 'north'], site='north')

        # Documented DELETE is a hard delete for only A's named site; two A rows
        # (including confirmed delivery) are removed, B's same-named site stays.
        status, payload, headers, _raw = self.request(
            'DELETE', '/api/pilot/sites/north/readings', cookie=self.cookie_a,
            body={'confirm': 'north'})
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload, {'status': 'deleted', 'site_id': 'north',
                                   'deleted_count': 2})
        self.assertNotIn('Set-Cookie', headers)
        self.assertIsNone(self.service.pilot_store.get_reading(ids_a['north'][0]))
        self.assertIsNone(self.service.pilot_store.get_reading(ids_a['north'][1]))
        self.assertEqual(self.service.pilot_store.export_readings(self.tenant_a, 'north'), [])
        self.assertEqual(len(self.service.pilot_store.export_readings(self.tenant_a)), 3)

        expected_remaining = [r for r in rows_a_before if r['site_id'] != 'north']
        text_after, parsed_after = self.export_rows(self.cookie_a, expected_remaining)
        self.assertEqual({r['site_id'] for r in parsed_after}, {'south', 'shared'})
        for marker in ('91000', '185000', '120000', *ids_a['north']):
            self.assertNotIn(marker, text_after)
        # South deliveries (unconfirmed + confirmed) remain complete after the
        # unrelated north site was deleted.
        south_after = [r for r in parsed_after if r['site_id'] == 'south']
        self.assertEqual(
            [(r['next_delivery_at'], r['next_delivery_l'], r['delivery_confirmed'])
             for r in south_after],
            [('2026-12-18T07:00:00+00:00', 75000.0, False),
             ('2026-12-18T08:00:00+00:00', 90000.0, True)])
        self.assert_empty_export_404(self.cookie_a, site='north')
        status, sites_a, _headers, _raw = self.request('GET', '/api/pilot/sites', cookie=self.cookie_a)
        self.assertEqual(status, 200)
        self.assertEqual([s['site_id'] for s in sites_a['items']], ['shared', 'south'])
        self.assertEqual({s['site_id']: s['reading_count'] for s in sites_a['items']},
                         {'shared': 1, 'south': 2})
        self.assertEqual(self.request('GET', '/api/pilot/sites/north/runway',
                                      cookie=self.cookie_a)[0], 404)
        self.assertEqual(self.request('GET', '/api/pilot/readings?site_id=north',
                                      cookie=self.cookie_a)[1]['count'], 0)

        # Documented audit behaviour: prior reading audit snapshots remain and
        # one data_deletion row is appended; failed 404 export adds no data_export.
        audit_a = self.request('GET', '/api/pilot/audit', cookie=self.cookie_a)[1]['items']
        self.assertIn(ids_a['north'][0], json.dumps(audit_a))
        self.assertIn(ids_a['north'][1], json.dumps(audit_a))
        deletions = [i for i in audit_a if i['action'] == 'data_deletion']
        self.assertEqual(len(deletions), 1)
        deletion = deletions[0]
        self.assertEqual(deletion['tenant_id'], self.tenant_a)
        self.assertEqual(deletion['actor'], EMAIL_A)
        self.assertEqual(deletion['entity_id'], 'north')
        self.assertEqual(deletion['detail']['site_id'], 'north')
        self.assertEqual(deletion['detail']['deleted_count'], 2)
        self.assertEqual(datetime.fromisoformat(deletion['detail']['deleted_at']),
                         datetime.fromisoformat(deletion['at']))
        self.assertEqual(
            [i for i in audit_a if i['action'] == 'data_export'
             and i['entity_id'] == 'north'], [])
        self.assertEqual([i['action'] for i in audit_a].count('data_export_all'), 2)

        # Tenant B is byte-for-byte untouched in all-site and same-named north
        # exports, and has no deletion audit row.
        b_all_after, _ = self.export_rows(self.cookie_b, rows_b_before)
        b_north_after, _ = self.export_rows(
            self.cookie_b, [r for r in rows_b_before if r['site_id'] == 'north'], site='north')
        self.assertEqual(b_all_after, b_all_before)
        self.assertEqual(b_north_after, b_north_before)
        self.assertEqual(self.service.pilot_store.export_readings(self.tenant_b),
                         rows_b_before)
        audit_b = self.request('GET', '/api/pilot/audit', cookie=self.cookie_b)[1]['items']
        self.assertEqual([i for i in audit_b if i['action'] == 'data_deletion'], [])

        # Delete A's remaining two sites: all-sites export becomes honest 404,
        # no export audit row is added, deletion/reading audit snapshots remain,
        # and B still exports normally.
        for site, count in (('south', 2), ('shared', 1)):
            status, payload, headers, _raw = self.request(
                'DELETE', f'/api/pilot/sites/{site}/readings', cookie=self.cookie_a,
                body={'confirm': site})
            self.assertEqual(status, 200, payload)
            self.assertEqual(payload, {'status': 'deleted', 'site_id': site,
                                       'deleted_count': count})
            self.assertNotIn('Set-Cookie', headers)
        self.assertEqual(self.service.pilot_store.export_readings(self.tenant_a), [])
        self.assertEqual(self.service.pilot_store.list_sites(self.tenant_a), [])
        self.assert_empty_export_404(self.cookie_a)
        self.assert_empty_export_404(self.cookie_a, site='south')
        self.assert_empty_export_404(self.cookie_a, site='shared')
        status, sites_a_empty, _headers, _raw = self.request(
            'GET', '/api/pilot/sites', cookie=self.cookie_a)
        self.assertEqual(status, 200)
        self.assertEqual(sites_a_empty, {'items': [], 'count': 0})

        audit_a_after = self.request('GET', '/api/pilot/audit', cookie=self.cookie_a)[1]['items']
        self.assertEqual([i['action'] for i in audit_a_after].count('data_export_all'), 2)
        deletions_after = [i for i in audit_a_after if i['action'] == 'data_deletion']
        self.assertEqual({i['entity_id']: i['detail']['deleted_count']
                          for i in deletions_after},
                         {'north': 2, 'south': 2, 'shared': 1})
        audit_blob_after = json.dumps(audit_a_after)
        for ids in ids_a.values():
            for reading_id in ids:
                self.assertIn(reading_id, audit_blob_after)
        self.assertTrue(self.service.pilot_store.verify_audit_chain()['ok'])

        b_all_final, _ = self.export_rows(self.cookie_b, rows_b_before)
        b_north_final, _ = self.export_rows(
            self.cookie_b, [r for r in rows_b_before if r['site_id'] == 'north'], site='north')
        self.assertEqual(b_all_final, b_all_before)
        self.assertEqual(b_north_final, b_north_before)
        self.assertEqual(self.service.pilot_store.export_readings(self.tenant_b),
                         rows_b_before)
        for ids in ids_b.values():
            for reading_id in ids:
                self.assertNotIn(reading_id, b_all_final)


if __name__ == '__main__':
    unittest.main()
