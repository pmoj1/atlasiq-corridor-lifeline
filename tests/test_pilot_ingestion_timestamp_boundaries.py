"""A134 focused proof: pilot ingestion timestamp/timezone boundaries.

Audit summary (existing coverage cited, not duplicated):
- Timestamp parsing/validation is in ``corridor_lifeline/fuel_ingestion.py:86-107,110-165``
  (requires ISO ``T``, replaces ``Z`` with ``+00:00``, rejects naive timestamps,
  checks UTC range, preserves supplied offset in stored isoformat), with
  UTC ordering/cutoff helpers in ``corridor_lifeline/pilot_data.py:38-51,457-500``
  and HTTP future checks in ``corridor_lifeline/mining_server.py:665-737``.
- Direct unit coverage: naive measured_at rejection + timezone message
  ``tests/test_fuel_ingestion.py:34-38``; invalid date/boundary values
  ``:101-106``; naive runway unknown ``tests/test_ingestion_runway_integrity.py:64-89``;
  ``Z`` delivery equivalence and exact measured/delivery order ``:171-190``;
  CSV duplicate across ``+08:00`` vs ``Z`` ``:192-202`` and
  ``tests/test_fuel_ingestion.py:129-135``; ``utc_instant`` naive None
  ``tests/test_ingestion_runway_integrity.py:468-476``; out-of-order mixed
  timezone store select/export ``:354-373``; future legacy data excluded
  ``:375-391``.
- HTTP manual-route coverage: naive measured_at 422 in
  ``tests/test_pilot_http.py:345-365`` / ``tests/test_pilot_http_wiring.py:291-303``
  / ``tests/test_backend_contract.py:688-711``; Z-suffix/offset-seconds/
  microsecond ordering across routes ``tests/test_pilot_http.py:671-698``;
  offsets/UTC ordering ``:860-876`` and ``tests/test_pilot_http_wiring.py:634-657``;
  future observations rejected/legacy not latest/near-future flagged
  ``tests/test_pilot_http.py:700-733``; exact 5-minute cutoff equal accepted /
  +1 microsecond rejected, near-future future+stale flags, stale 24 h boundary
  ``tests/test_pilot_runway_freshness.py:120-229``; future CSV row rejection
  ``tests/test_backend_contract.py:753-758`` and
  ``tests/test_pilot_http.py:700-713``.

Uncovered gaps covered here only, over synthetic temp SQLite/loopback HTTP:
- CSV import naive measured_at and naive next_delivery_at row errors with exact
  timezone messages and atomic zero rows;
- CSV import out-of-order mixed rows using Z suffix, DST-adjacent fixed offsets
  (-04:00/-05:00 and +10:00/+11:00), and offset-normalized storage/provenance:
  list/latest/runway/export order by UTC instant, not input row or wall-clock
  text order, with exact runway/delivery arithmetic;
- CSV import strict 5-minute future cutoff boundary with equivalent offsets:
  equal-cutoff offset timestamp accepted and explicitly future+stale, +1
  microsecond beyond cutoff in another offset rejected atomically with row
  error/imported 0/no partial valid row.

Synthetic/local only; no production changes, secrets, deployment, provider
calls, package installs or buyer contact.
"""
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
import json
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline.fuel_ingestion import TEMPLATE_HEADER
from corridor_lifeline.mining_server import MiningService
from corridor_lifeline.pilot_data import utc_instant

TOKEN = 't' * 32
PASSWORD = 'correct-horse-A134'
EMAIL = 'synthetic-a134@example.invalid'
HEADER = ','.join(TEMPLATE_HEADER)


class PilotIngestionTimestampBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = MiningService(self.tmp.name, TOKEN, auth_iterations=1000)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.now = datetime.now(timezone.utc).replace(microsecond=0)
        self.past = (self.now - timedelta(hours=1)).isoformat()
        self.tenant = self.service.auth.create_tenant('Synthetic A134 Operator')
        self.service.auth.create_user(self.tenant, EMAIL, PASSWORD, 'admin')
        status, payload, headers, _raw = self.request(
            '/api/pilot/login', body={'email': EMAIL, 'password': PASSWORD},
            cookie='')
        self.assertEqual(status, 200, payload)
        self.cookie = headers['Set-Cookie'].split(';', 1)[0]

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.service.close()
        self.tmp.cleanup()

    def request(self, path, *, body=None, raw=None, cookie=''):
        headers = {'Origin': self.base, 'X-AtlasIQ-Token': self.service.csrf}
        if cookie:
            headers['Cookie'] = cookie
        data = None
        if raw is not None:
            data = raw if isinstance(raw, bytes) else raw.encode('utf-8')
            headers['Content-Type'] = 'text/csv; charset=utf-8'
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

    def post_csv(self, rows):
        text = '\n'.join([HEADER, *rows]) + '\n'
        return self.request('/api/pilot/readings/import', raw=text,
                            cookie=self.cookie)

    def list_readings(self, site_id):
        status, payload, _headers, _raw = self.request(
            f'/api/pilot/readings?site_id={site_id}', cookie=self.cookie)
        self.assertEqual(status, 200, payload)
        return payload

    def runway(self, site_id):
        status, payload, _headers, raw = self.request(
            f'/api/pilot/sites/{site_id}/runway', cookie=self.cookie)
        return status, payload, raw

    @staticmethod
    def csv_row(site_id, measured_at, *, level=185000, capacity=500000,
                burn=4200, reserve=50000, next_at='', next_l='',
                confirmed=''):
        return ','.join(str(value) for value in (
            site_id, measured_at, capacity, level, burn, reserve,
            next_at, next_l, confirmed))

    def test_csv_naive_timestamps_rejected_atomic_with_exact_timezone_errors(self):
        rows = [
            self.csv_row('site-naive-valid', '2026-12-18T05:00:00Z'),
            self.csv_row('site-naive-measured', '2026-12-18T06:00:00'),
            self.csv_row('site-naive-delivery', '2026-12-18T06:00:00+00:00',
                         next_at='2026-12-18T07:00:00', next_l='120000',
                         confirmed='yes'),
        ]
        status, payload, headers, raw = self.post_csv(rows)
        self.assertEqual(status, 422, payload)
        self.assertEqual(set(payload),
                         {'error', 'row_errors', 'imported', 'request_id'})
        self.assertEqual(payload['error'],
                         'CSV contains row errors; no rows imported')
        self.assertEqual(payload['imported'], 0)
        self.assertEqual(payload['request_id'], headers.get('X-Request-ID'))
        self.assertIsNone(headers.get('Set-Cookie'))
        self.assertEqual([item['row'] for item in payload['row_errors']],
                         [3, 4])
        self.assertEqual(
            payload['row_errors'][0]['errors'],
            ['measured_at must include a timezone (e.g. +08:00 for Perth)'])
        self.assertEqual(
            payload['row_errors'][1]['errors'],
            ['next_delivery_at must include a timezone (e.g. +08:00 for Perth)'])
        raw_text = raw.decode('utf-8')
        for marker in ('site-naive-valid', 'site-naive-measured',
                       'site-naive-delivery', 'Traceback', 'sqlite', '<'):
            self.assertNotIn(marker, raw_text)
        self.assertEqual(self.service.pilot_store.export_readings(self.tenant), [])
        self.assertEqual(self.service.pilot_store.list_sites(self.tenant), [])
        audit = self.service.pilot_store.list_audit(self.tenant, limit=500)
        self.assertEqual(len(audit), 1)
        self.assertEqual(audit[0]['action'], 'csv_import_rejected')
        self.assertEqual(audit[0]['detail'], {'reason': 'row_errors', 'count': 2})
        audit_blob = json.dumps(audit)
        for marker in ('site-naive-valid', 'site-naive-measured',
                       'site-naive-delivery'):
            self.assertNotIn(marker, audit_blob)

    def test_csv_out_of_order_dst_adjacent_offsets_and_z_suffix_use_utc_order(self):
        # Fall-back adjacent offsets: same wall clock 01:30 with -05:00 is one
        # hour later in UTC than -04:00. Put the newer row first (reverse input).
        fall_newer = '2026-11-01T01:30:00-05:00'
        fall_older = '2026-11-01T01:30:00-04:00'
        # Spring-forward adjacent offsets: same wall clock 02:30 with +10:00 is
        # one hour later in UTC than +11:00. Put older first (ascending input).
        spring_older = '2026-10-04T02:30:00+11:00'
        spring_newer = '2026-10-04T02:30:00+10:00'
        # Z suffix measured + Z delivery vs +08:00 older row, newer first.
        z_newer = '2026-12-18T05:00:00Z'
        z_older = '2026-12-18T10:00:00+08:00'
        rows = [
            self.csv_row('site-dst-fall', fall_newer, level=120000),
            self.csv_row('site-dst-fall', fall_older, level=110000),
            self.csv_row('site-dst-spring', spring_older, level=100000),
            self.csv_row('site-dst-spring', spring_newer, level=130000),
            self.csv_row('site-z', z_newer, level=150000,
                         next_at='2026-12-18T10:00:00Z', next_l='100000',
                         confirmed='yes'),
            self.csv_row('site-z', z_older, level=140000),
        ]
        status, payload, headers, raw = self.post_csv(rows)
        self.assertEqual(status, 201, payload)
        self.assertEqual(set(payload),
                         {'imported', 'sites', 'readings', 'row_errors',
                          'duplicates'})
        self.assertEqual(payload['imported'], 6)
        self.assertEqual(payload['sites'],
                         ['site-dst-fall', 'site-dst-spring', 'site-z'])
        self.assertEqual(payload['row_errors'], [])
        self.assertEqual(payload['duplicates'], [])
        self.assertIsNone(headers.get('Set-Cookie'))
        by_site = {}
        for reading in payload['readings']:
            by_site.setdefault(reading['site_id'], []).append(reading)
        self.assertEqual(len(payload['readings']), 6)

        # Stored provenance: offsets preserved; Z normalizes to +00:00; instants
        # follow the supplied fixed offsets, with no invented DST conversion.
        fall_rows = by_site['site-dst-fall']
        self.assertEqual([row['measured_at'] for row in fall_rows],
                         [fall_newer, fall_older])
        self.assertEqual({row['measured_at'] for row in fall_rows},
                         {fall_newer, fall_older})
        self.assertLess(utc_instant(fall_older), utc_instant(fall_newer))
        self.assertEqual(utc_instant(fall_newer),
                         '2026-11-01T06:30:00.000000+00:00')
        self.assertEqual(utc_instant(fall_older),
                         '2026-11-01T05:30:00.000000+00:00')

        spring_rows = by_site['site-dst-spring']
        self.assertEqual([row['measured_at'] for row in spring_rows],
                         [spring_older, spring_newer])
        self.assertLess(utc_instant(spring_older), utc_instant(spring_newer))
        self.assertEqual(utc_instant(spring_older),
                         '2026-10-03T15:30:00.000000+00:00')
        self.assertEqual(utc_instant(spring_newer),
                         '2026-10-03T16:30:00.000000+00:00')

        z_rows = {row['fuel_level_l']: row for row in by_site['site-z']}
        self.assertEqual(z_rows[150000]['measured_at'],
                         '2026-12-18T05:00:00+00:00')
        self.assertEqual(z_rows[150000]['next_delivery_at'],
                         '2026-12-18T10:00:00+00:00')
        self.assertTrue(z_rows[150000]['delivery_confirmed'])
        self.assertTrue(z_rows[150000]['runway']['assumptions']
                        ['confirmed_delivery_counted'])
        self.assertEqual(z_rows[150000]['runway']
                         ['hours_to_reserve_with_confirmed_delivery'], 47.62)
        self.assertEqual(z_rows[140000]['measured_at'], z_older)
        self.assertEqual(utc_instant(z_rows[140000]['measured_at']),
                         '2026-12-18T02:00:00.000000+00:00')
        self.assertEqual(utc_instant(z_rows[150000]['measured_at']),
                         '2026-12-18T05:00:00.000000+00:00')

        # Every route selects/orders by UTC instant, not row input or wall text:
        # newest-first list/runway and oldest-first site export.
        expected = [
            ('site-dst-fall', 16.67, [fall_newer, fall_older],
             [fall_older, fall_newer], 120000.0, fall_newer),
            ('site-dst-spring', 19.05, [spring_newer, spring_older],
             [spring_older, spring_newer], 130000.0, spring_newer),
            ('site-z', 23.81, ['2026-12-18T05:00:00+00:00', z_older],
             [z_older, '2026-12-18T05:00:00+00:00'], 150000.0,
             '2026-12-18T05:00:00+00:00'),
        ]
        for site_id, expected_hours, list_order, export_order, level, latest_at in expected:
            with self.subTest(site=site_id):
                listing = self.list_readings(site_id)
                self.assertEqual(listing['count'], 2)
                self.assertEqual([item['measured_at'] for item in listing['items']],
                                 list_order)
                self.assertEqual({item['fuel_level_l'] for item in listing['items']},
                                 {120000.0, 110000.0} if site_id == 'site-dst-fall'
                                 else ({100000.0, 130000.0} if site_id == 'site-dst-spring'
                                       else {150000.0, 140000.0}))
                status, runway, raw_runway = self.runway(site_id)
                self.assertEqual(status, 200, runway)
                self.assertEqual(runway['measured_at'], latest_at)
                self.assertEqual(runway['runway']['hours_to_reserve'],
                                 expected_hours)
                self.assertEqual(runway['runway']['assumptions']['fuel_level_l'],
                                 level)
                self.assertEqual(runway['options']['baseline']['hours_to_reserve'],
                                 expected_hours)
                self.assertNotIn('Infinity', raw_runway.decode('utf-8'))
                exported = self.request(
                    f'/api/pilot/sites/{site_id}/export.csv', cookie=self.cookie)[1]
                lines = exported.decode('utf-8').splitlines()[1:]
                exported_at = [line.split(',')[1] for line in lines]
                self.assertEqual(exported_at, export_order)
        # Site list also reflects each site's UTC-newest measured_at provenance.
        sites = self.request('/api/pilot/sites', cookie=self.cookie)[1]
        latest_by_site = {item['site_id']: item['latest_measured_at']
                          for item in sites['items']}
        self.assertEqual(latest_by_site, {
            'site-dst-fall': fall_newer,
            'site-dst-spring': spring_newer,
            'site-z': '2026-12-18T05:00:00+00:00',
        })

    def test_csv_future_cutoff_boundary_with_offsets_and_atomic_rejection(self):
        cutoff_dt = self.now + timedelta(seconds=120)
        cutoff = cutoff_dt.isoformat(timespec='microseconds')
        # Equivalent instant expressed at a DST-adjacent half-hour offset.
        equal_offset = cutoff_dt.astimezone(
            timezone(timedelta(hours=9, minutes=30))).isoformat()
        self.assertEqual(utc_instant(equal_offset), utc_instant(cutoff))
        with patch('corridor_lifeline.mining_server.observation_cutoff',
                   return_value=cutoff):
            status, accepted, headers, _raw = self.post_csv([
                self.csv_row('site-cutoff-equal', equal_offset)])
            self.assertEqual(status, 201, accepted)
            self.assertEqual(accepted['imported'], 1)
            self.assertEqual(accepted['sites'], ['site-cutoff-equal'])
            self.assertEqual(accepted['readings'][0]['measured_at'],
                             cutoff_dt.astimezone(
                                 timezone(timedelta(hours=9, minutes=30))
                             ).isoformat())
            self.assertEqual(accepted['row_errors'], [])
            self.assertIsNone(headers.get('Set-Cookie'))

            # One microsecond beyond the strict cutoff expressed in a
            # DST-adjacent negative offset; mixed with a valid past row it must
            # reject atomically and store nothing.
            beyond = (cutoff_dt + timedelta(microseconds=1)).astimezone(
                timezone(timedelta(hours=-5))).isoformat()
            self.assertEqual(utc_instant(beyond),
                             utc_instant((cutoff_dt + timedelta(microseconds=1)).isoformat()))
            status, rejected, headers, raw = self.post_csv([
                self.csv_row('site-cutoff-valid-but-rejected', self.past),
                self.csv_row('site-cutoff-beyond', beyond),
            ])
            self.assertEqual(status, 422, rejected)
            self.assertEqual(set(rejected),
                             {'error', 'row_errors', 'imported', 'request_id'})
            self.assertEqual(rejected['error'],
                             'CSV contains row errors; no rows imported')
            self.assertEqual(rejected['imported'], 0)
            self.assertEqual(rejected['request_id'],
                             headers.get('X-Request-ID'))
            self.assertEqual([item['row'] for item in rejected['row_errors']],
                             [3])
            self.assertEqual(
                rejected['row_errors'][0]['errors'],
                ['measured_at cannot be more than 5 minutes in the future'])
            raw_text = raw.decode('utf-8')
            for marker in ('site-cutoff-valid-but-rejected', 'site-cutoff-beyond',
                           'Traceback', 'sqlite', '<'):
                self.assertNotIn(marker, raw_text)
            self.assertEqual(
                [item['site_id'] for item in
                 self.service.pilot_store.list_sites(self.tenant)],
                ['site-cutoff-equal'])
            self.assertEqual(len(self.service.pilot_store.export_readings(
                self.tenant)), 1)
            audit = self.service.pilot_store.list_audit(self.tenant, limit=500)
            self.assertEqual(audit[0]['action'], 'csv_import_rejected')
            self.assertEqual(audit[0]['detail'], {'reason': 'future_timestamp',
                                                  'count': 1})

        # Equal-cutoff row is stored and explicitly flagged future+stale, never
        # presented as fresh/all-clear.
        status, runway, _raw = self.runway('site-cutoff-equal')
        self.assertEqual(status, 200, runway)
        self.assertTrue(runway['future_clock_skew'])
        self.assertTrue(runway['stale'])
        self.assertIn('reading timestamp is in the future — verify the timestamp',
                      runway['headline'])
        self.assertEqual(runway['runway']['hours_to_reserve'], 32.14)


if __name__ == '__main__':
    unittest.main()
