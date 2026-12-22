"""A494 pilot timezone and timestamp-normalisation gate proof.

Deterministic synthetic/local loopback and pure-function tests only: disposable
private SQLite in a temp directory, real in-process MiningService, fixed
synthetic fixtures. No real customer data, secrets, email/SMTP, deployment,
provider calls, package installs or network beyond loopback.

Audit of existing related coverage first (not duplicated):
- A470 unknown-data/ingestion gate tests prove missing/nonfinite inputs,
  reserve/capacity boundaries, stale/future flags and atomic rejection.
- A128/A90 freshness/stale tests prove the exact 24 h boundary, tolerated
  near-future future+stale flags and strict 5-minute future rejection.
- A121 determinism and A134 timestamp-boundary tests prove repeated runway/options
  identity, fixed-offset ordering/provenance and atomic naive CSV rejection.
This file adds the focused timezone contract proof:
- +08:00, +00:00/Z, negative offsets and half-hour negative offsets representing
  the same instant normalise to one sortable UTC instant for list/runway/export
  ordering and identical runway arithmetic;
- naive measured_at/next_delivery_at are rejected with explicit timezone errors
  (HTTP manual + CSV atomic) or return explicit unknown runway/options, never
  silently assumed local;
- Australia/Sydney DST-transition-adjacent +10:00/+11:00 fixed offsets do not
  shift fuel-runway hours, while confirmed-delivery elapsed time uses the real
  UTC difference (no wall-clock
  invention);
- future/stale flags use the normalised UTC instant at exact 24 h boundaries and
  tolerated near-future skew equivalently across offsets;
- exported CSV timestamps all carry explicit UTC offsets (or +00:00 for Z),
  parse to the expected UTC instants and follow UTC order; existing provenance
  preservation (original fixed offset) is honest and unambiguous, never naive.
- runway option breach timestamps are explicit UTC Z instants computed from the
  normalised reading instant.

No production change is implied unless a real gap is proven.
"""
import csv
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import io
import json
import re
import tempfile
import threading
import unittest
from unittest.mock import patch

from corridor_lifeline import fuel_ingestion, pilot_data, pilot_options
from corridor_lifeline.mining_server import MiningService

TOKEN = 'z' * 32
EMAIL = 'synthetic.a494.operator@example.invalid'
PASSWORD = 'synthetic-a494-password-1'
TENANT_NAME = 'Synthetic A494 Timezone Operator'
REQUEST_ID_RE = re.compile(r'^[0-9a-f]{32}$')
OFFSET_SUFFIX_RE = re.compile(r'(?:Z|[+-]\d{2}:\d{2})$')
CSV_HEADER = None  # set from TEMPLATE_HEADER in setUpClass via helper


def offset_iso(dt, hours, minutes=0):
    return dt.astimezone(timezone(timedelta(hours=hours, minutes=minutes))).isoformat()


def parse_utc(value):
    parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise AssertionError('naive timestamp: ' + value)
    return parsed.astimezone(timezone.utc)


def reading_row(site_id, measured_at, *, level=185000, capacity=500000,
                burn=4200, reserve=50000, next_at=None, next_l=None,
                confirmed=None):
    return {
        'site_id': site_id,
        'measured_at': measured_at,
        'tank_capacity_l': capacity,
        'fuel_level_l': level,
        'burn_lph': burn,
        'reserve_l': reserve,
        'next_delivery_at': next_at,
        'next_delivery_l': next_l,
        'delivery_confirmed': confirmed if next_at is not None else False,
    }


class PilotTimezoneTimestampGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.service = MiningService(
            self.tmp.name, TOKEN, auth_iterations=1000)
        self.addCleanup(self.service.close)
        self.server = ThreadingHTTPServer(
            ('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True)
        self.thread.start()

        def stop():
            self.server.shutdown()
            self.server.server_close()
            self.thread.join(timeout=5)

        self.addCleanup(stop)
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.tenant = self.service.auth.create_tenant(TENANT_NAME)
        self.service.auth.create_user(
            self.tenant, EMAIL, PASSWORD, 'admin')
        status, payload, headers, _raw = self.request(
            'POST', '/api/pilot/login',
            body={'email': EMAIL, 'password': PASSWORD})
        self.assertEqual(status, 200, payload)
        self.cookie = headers['set-cookie'].split(';', 1)[0]

    def request(self, method, path, *, body=None, raw=None, content_type=None):
        headers = {'Origin': self.base,
                   'X-AtlasIQ-Token': self.service.csrf}
        cookie = getattr(self, 'cookie', '')
        if cookie:
            headers['Cookie'] = cookie
        data = None
        if raw is not None:
            data = raw.encode('utf-8') if isinstance(raw, str) else raw
            headers['Content-Type'] = content_type or 'text/csv; charset=utf-8'
        elif body is not None:
            data = json.dumps(body).encode('utf-8')
            headers['Content-Type'] = 'application/json'
        connection = HTTPConnection('127.0.0.1', self.server.server_port,
                                    timeout=30)
        try:
            connection.request(method, path, body=data, headers=headers)
            response = connection.getresponse()
            raw_body = response.read()
            status = response.status
            response_headers = {
                key.lower(): value for key, value in response.getheaders()}
        finally:
            connection.close()
        if 'json' in response_headers.get('content-type', '') and raw_body:
            payload = json.loads(raw_body.decode('utf-8'))
        else:
            payload = raw_body.decode('utf-8', 'replace') if raw_body else ''
        return status, payload, response_headers, raw_body

    def add_reading(self, site_id, measured_at, **overrides):
        status, payload, headers, raw = self.request(
            'POST', '/api/pilot/readings',
            body=reading_row(site_id, measured_at, **overrides))
        self.assertEqual(status, 201, payload)
        self.assertIsNone(headers.get('set-cookie'))
        return payload['reading']

    def runway(self, site_id, *, frozen_datetime=None):
        if frozen_datetime is None:
            status, payload, headers, raw = self.request(
                'GET', f'/api/pilot/sites/{site_id}/runway')
        else:
            with patch('corridor_lifeline.mining_server.datetime',
                       frozen_datetime):
                status, payload, headers, raw = self.request(
                    'GET', f'/api/pilot/sites/{site_id}/runway')
        return status, payload, headers, raw

    def list_readings(self, site_id):
        status, payload, _headers, _raw = self.request(
            'GET', f'/api/pilot/readings?site_id={site_id}')
        self.assertEqual(status, 200, payload)
        return payload

    def export_rows(self, path):
        status, text, headers, raw = self.request('GET', path)
        self.assertEqual(status, 200, text)
        self.assertIsNone(headers.get('set-cookie'))
        self.assertIn('text/csv', headers.get('content-type', ''))
        rows = list(csv.DictReader(io.StringIO(text)))
        return rows, text

    def assert_explicit_utc_timestamp(self, value, expected_utc):
        self.assertRegex(value, OFFSET_SUFFIX_RE)
        parsed = parse_utc(value)
        self.assertIsNotNone(parsed.utcoffset())
        self.assertEqual(parsed, expected_utc)
        return parsed

    def test_offset_timestamps_equivalent_utc_order_runway_and_export(self):
        # Same instant represented with positive, zero/Z, negative and
        # half-hour negative offsets: one normalised UTC instant and runway.
        instant = datetime(2026, 12, 18, 5, 0, 0, tzinfo=timezone.utc)
        equivalent = [
            '2026-12-18T13:00:00+08:00',
            '2026-12-18T05:00:00+00:00',
            '2026-12-18T05:00:00Z',
            '2026-12-18T00:00:00-05:00',
            '2026-12-17T23:30:00-05:30',
        ]
        expected_instant = '2026-12-18T05:00:00.000000+00:00'
        validated = []
        for raw_ts in equivalent:
            with self.subTest(equivalent=raw_ts):
                row = reading_row('synthetic-a494-equivalent', raw_ts)
                reading, errors = fuel_ingestion.validate_reading(row)
                self.assertEqual(errors, [])
                expected_stored = (
                    '2026-12-18T05:00:00+00:00' if raw_ts.endswith('Z')
                    else raw_ts)
                self.assertEqual(reading['measured_at'], expected_stored)
                self.assertEqual(
                    pilot_data.utc_instant(reading['measured_at']),
                    expected_instant)
                self.assert_explicit_utc_timestamp(
                    reading['measured_at'], instant)
                self.assertEqual(reading['runway']['hours_to_reserve'], 32.14)
                self.assertEqual(reading['runway']['hours_to_empty'], 44.05)
                self.assertFalse(reading['runway'].get('unknown', False))
                validated.append(reading)
        # Z normalises to +00:00; fixed offset provenance is preserved; every
        # representation has identical runway hours (no offset/DST adjustment).
        self.assertEqual(validated[2]['measured_at'],
                         '2026-12-18T05:00:00+00:00')
        self.assertEqual(validated[0]['measured_at'], equivalent[0])
        self.assertEqual(validated[3]['measured_at'], equivalent[3])
        self.assertEqual(
            {item['runway']['hours_to_reserve'] for item in validated},
            {32.14})
        self.assertEqual(
            {item['runway']['hours_to_empty'] for item in validated},
            {44.05})
        # Options breach timestamps use the normalised UTC instant, as Z text.
        expected_breach = (
            instant + timedelta(hours=(185000 - 50000) / 4200)
        ).isoformat().replace('+00:00', 'Z')
        for reading in validated:
            options = pilot_options.build_runway_options(reading)
            baseline = options['options']['baseline']
            self.assertEqual(baseline['reserve_breach_at'],
                             expected_breach)
            self.assertTrue(baseline['reserve_breach_at'].endswith('Z'))

        # HTTP readings/runway/export ordering: same site, out of row order and
        # wall-clock text order; UTC order must win everywhere.
        site = 'synthetic-a494-order'
        oldest = '2026-12-18T13:00:00+08:00'   # 05:00Z (looks latest on wall)
        middle = '2026-12-18T05:30:00Z'        # 05:30Z (stored +00:00)
        newest = '2026-12-18T01:00:00-05:00'   # 06:00Z
        delivery = '2026-12-18T08:00:00-05:00'  # 13:00Z (aware in export)
        oldest_created = self.add_reading(
            site, oldest, level=180000, next_at=delivery, next_l=120000,
            confirmed=True)
        self.add_reading(site, middle, level=185000)
        newest_created = self.add_reading(site, newest, level=190000)
        self.assertEqual(oldest_created['measured_at'], oldest)
        self.assertEqual(newest_created['measured_at'], newest)
        listing = self.list_readings(site)
        self.assertEqual(listing['count'], 3)
        self.assertEqual(
            [item['measured_at'] for item in listing['items']],
            [newest, '2026-12-18T05:30:00+00:00', oldest])
        self.assertEqual(
            [pilot_data.utc_instant(item['measured_at'])
             for item in listing['items']],
            ['2026-12-18T06:00:00.000000+00:00',
             '2026-12-18T05:30:00.000000+00:00',
             '2026-12-18T05:00:00.000000+00:00'])
        status, payload, headers, raw = self.runway(site)
        self.assertEqual(status, 200, payload)
        self.assertIsNone(headers.get('set-cookie'))
        self.assertEqual(payload['reading_id'], newest_created['id'])
        self.assertEqual(payload['measured_at'], newest)
        self.assertEqual(payload['runway']['hours_to_reserve'], 33.33)
        self.assertEqual(payload['runway']['hours_to_empty'], 45.24)
        self.assertEqual(payload['options']['baseline']['hours_to_reserve'],
                         33.33)
        expected_latest_breach = (
            parse_utc(newest) + timedelta(hours=(190000 - 50000) / 4200)
        ).isoformat().replace('+00:00', 'Z')
        self.assertEqual(
            payload['options']['baseline']['reserve_breach_at'],
            expected_latest_breach)
        self.assertTrue(
            payload['options']['baseline']['reserve_breach_at'].endswith('Z'))
        # CSV export is oldest-first by UTC, every timestamp explicit-offset
        # and unambiguous UTC; Z input was stored as +00:00 (never naive).
        for path in (f'/api/pilot/sites/{site}/export.csv',
                     '/api/pilot/export.csv'):
            rows, text = self.export_rows(path)
            with self.subTest(export=path):
                relevant = [row for row in rows
                            if row['site_id'] == site]
                self.assertEqual(
                    [row['measured_at'] for row in relevant],
                    [oldest, '2026-12-18T05:30:00+00:00', newest])
                self.assertEqual(
                    [self.assert_explicit_utc_timestamp(
                        row['measured_at'], expected).isoformat()
                     for row, expected in zip(relevant, (
                         datetime(2026, 12, 18, 5, 0, tzinfo=timezone.utc),
                         datetime(2026, 12, 18, 5, 30, tzinfo=timezone.utc),
                         datetime(2026, 12, 18, 6, 0, tzinfo=timezone.utc)))],
                    ['2026-12-18T05:00:00+00:00',
                     '2026-12-18T05:30:00+00:00',
                     '2026-12-18T06:00:00+00:00'])
                self.assertEqual(relevant[0]['next_delivery_at'], delivery)
                self.assert_explicit_utc_timestamp(
                    relevant[0]['next_delivery_at'],
                    datetime(2026, 12, 18, 13, 0, tzinfo=timezone.utc))
                for row in relevant:
                    self.assertNotEqual(row['measured_at'],
                                        '2026-12-18T05:30:00')
                self.assertNotIn('2026-12-18T05:30:00\n', text)

    def test_naive_timestamps_rejected_or_explicitly_unknown_never_local(self):
        row = reading_row('synthetic-a494-naive', '2026-12-18T05:00:00')
        reading, errors = fuel_ingestion.validate_reading(row)
        self.assertIsNone(reading)
        self.assertEqual(
            errors,
            ['measured_at must include a timezone (e.g. +08:00 for Perth)'])
        # A naive delivery timestamp is rejected independently, never assumed
        # local or UTC.
        row = reading_row(
            'synthetic-a494-naive', '2026-12-18T05:00:00+00:00',
            next_at='2026-12-18T08:00:00', next_l=120000, confirmed=True)
        reading, errors = fuel_ingestion.validate_reading(row)
        self.assertIsNone(reading)
        self.assertEqual(
            errors,
            ['next_delivery_at must include a timezone (e.g. +08:00 for Perth)'])
        # Pure runway/options degrade to explicit unknown, never a number.
        naive = reading_row('synthetic-a494-naive', '2026-12-18T05:00:00')
        runway = fuel_ingestion.runway(naive)
        self.assertTrue(runway.get('unknown'))
        self.assertIsNone(runway.get('hours_to_reserve'))
        self.assertIsNone(runway.get('hours_to_empty'))
        self.assertIn('timestamp', runway.get('reason', '').lower())
        options = pilot_options.build_runway_options(naive)
        self.assertTrue(options['options']['unknown'])
        self.assertEqual(options['options']['items'], [])
        self.assertNotIn('baseline', options['options'])
        self.assertIn('unavailable', options['headline'].lower())
        self.assertIsNone(pilot_data.utc_instant('2026-12-18T05:00:00'))
        self.assertIsNone(pilot_data.utc_instant('2026-12-18'))
        # HTTP manual ingestion rejects naive timestamps 422 and writes nothing.
        status, payload, headers, raw = self.request(
            'POST', '/api/pilot/readings',
            body=reading_row('synthetic-a494-naive-http',
                             '2026-12-18T05:00:00'))
        self.assertEqual(status, 422, payload)
        self.assertEqual(payload['error'], 'Reading validation failed')
        self.assertIn(
            'measured_at must include a timezone (e.g. +08:00 for Perth)',
            json.dumps(payload))
        self.assertIsNone(headers.get('set-cookie'))
        self.assertEqual(self.list_readings('synthetic-a494-naive-http')['count'], 0)

        # CSV rows with naive measured_at or naive next_delivery_at are atomic
        # row errors with exact timezone messages; no valid sibling row imports.
        header = ','.join(fuel_ingestion.TEMPLATE_HEADER)
        valid = ('site-valid,2026-12-18T05:00:00Z,500000,185000,4200,50000,,,')
        naive_measured = ('site-naive,2026-12-18T05:00:00,500000,185000,'
                          '4200,50000,,,')
        naive_delivery = ('site-naive-delivery,2026-12-18T05:00:00+00:00,'
                          '500000,185000,4200,50000,2026-12-18T08:00:00,'
                          '120000,yes')
        csv_text = '\n'.join([header, valid, naive_measured, naive_delivery]) + '\n'
        status, payload, headers, raw = self.request(
            'POST', '/api/pilot/readings/import', raw=csv_text)
        self.assertEqual(status, 422, payload)
        self.assertEqual(payload['error'],
                         'CSV contains row errors; no rows imported')
        self.assertEqual(payload['imported'], 0)
        self.assertEqual([item['row'] for item in payload['row_errors']], [3, 4])
        self.assertEqual(
            [item['errors'] for item in payload['row_errors']],
            [['measured_at must include a timezone (e.g. +08:00 for Perth)'],
             ['next_delivery_at must include a timezone (e.g. +08:00 for Perth)']])
        self.assertIsNone(headers.get('set-cookie'))
        self.assertEqual(self.service.pilot_store.export_readings(self.tenant), [])
        self.assertEqual(self.list_readings('site-valid')['count'], 0)
        # An aware Z row is accepted and stored as explicit +00:00 UTC.
        created = self.add_reading(
            'synthetic-a494-z-accepted', '2026-12-18T05:00:00Z')
        self.assertEqual(created['measured_at'],
                         '2026-12-18T05:00:00+00:00')
        status, runway_payload, _, _ = self.runway(
            'synthetic-a494-z-accepted')
        self.assertEqual(status, 200, runway_payload)
        self.assertEqual(runway_payload['runway']['hours_to_reserve'], 32.14)
        self.assertFalse(runway_payload['runway'].get('unknown', False))

    def test_dst_adjacent_offsets_do_not_shift_runway_hours(self):
        # Same wall-clock text with +11:00 and +10:00 is one real UTC hour
        # apart (spring-forward and fall-back adjacent fixed offsets), yet
        # runway hours depend on fuel/burn quantities only and must not shift.
        for older, newer in (
                ('2026-10-04T02:30:00+11:00', '2026-10-04T02:30:00+10:00'),
                ('2026-04-05T02:30:00+11:00', '2026-04-05T02:30:00+10:00')):
            with self.subTest(older=older, newer=newer):
                first, errors = fuel_ingestion.validate_reading(
                    reading_row('synthetic-a494-dst', older))
                second, errors2 = fuel_ingestion.validate_reading(
                    reading_row('synthetic-a494-dst', newer))
                self.assertEqual((errors, errors2), ([], []))
                self.assertEqual(first['runway']['hours_to_reserve'],
                                 second['runway']['hours_to_reserve'])
                self.assertEqual(first['runway']['hours_to_reserve'], 32.14)
                self.assertEqual(first['runway']['hours_to_empty'], 44.05)
                self.assertEqual(second['runway']['hours_to_empty'], 44.05)
                self.assertEqual(
                    (parse_utc(newer) - parse_utc(older)).total_seconds(),
                    3600.0)
                self.assertEqual(pilot_data.utc_instant(older),
                                 parse_utc(older).isoformat(timespec='microseconds'))
                self.assertEqual(pilot_data.utc_instant(newer),
                                 parse_utc(newer).isoformat(timespec='microseconds'))
                opts_first = pilot_options.build_runway_options(first)
                opts_second = pilot_options.build_runway_options(second)
                breach_first = opts_first['options']['baseline'][
                    'reserve_breach_at']
                breach_second = opts_second['options']['baseline'][
                    'reserve_breach_at']
                self.assertTrue(breach_first.endswith('Z'))
                self.assertTrue(breach_second.endswith('Z'))
                self.assertEqual(
                    (parse_utc(breach_second) - parse_utc(breach_first)
                     ).total_seconds(), 3600.0)
        # Confirmed delivery elapsed hours use real UTC difference (4 h), not
        # naive wall-clock subtraction across adjacent fixed offsets (3 h).
        spring_reading, errors = fuel_ingestion.validate_reading(
            reading_row(
                'synthetic-a494-dst-delivery',
                '2026-10-04T02:30:00+11:00',   # 2026-10-03T15:30Z
                level=185000, capacity=200000,
                next_at='2026-10-04T05:30:00+10:00',  # 2026-10-03T19:30Z
                next_l=100000, confirmed=True))
        self.assertEqual(errors, [])
        self.assertEqual(
            (parse_utc('2026-10-04T05:30:00+10:00')
             - parse_utc('2026-10-04T02:30:00+11:00')).total_seconds(),
            4 * 3600)
        self.assertEqual(
            spring_reading['runway']['hours_to_reserve_with_confirmed_delivery'],
            39.71)
        self.assertTrue(
            spring_reading['runway']['assumptions']['confirmed_delivery_counted'])
        self.assertNotEqual(
            spring_reading['runway']['hours_to_reserve_with_confirmed_delivery'],
            round(3 + (200000 - 50000) / 4200, 2))
        # HTTP ingestion/runway with DST-adjacent offsets preserves hours.
        plus11 = self.add_reading(
            'synthetic-a494-dst-http-plus11', '2026-10-04T02:30:00+11:00')
        plus10 = self.add_reading(
            'synthetic-a494-dst-http-plus10', '2026-10-04T02:30:00+10:00')
        self.assertEqual(plus11['measured_at'], '2026-10-04T02:30:00+11:00')
        self.assertEqual(plus10['measured_at'], '2026-10-04T02:30:00+10:00')
        for site, expected_measured in (
                ('synthetic-a494-dst-http-plus11',
                 '2026-10-04T02:30:00+11:00'),
                ('synthetic-a494-dst-http-plus10',
                 '2026-10-04T02:30:00+10:00')):
            status, payload, headers, _raw = self.runway(site)
            self.assertEqual(status, 200, payload)
            self.assertIsNone(headers.get('set-cookie'))
            self.assertEqual(payload['measured_at'], expected_measured)
            self.assertEqual(payload['runway']['hours_to_reserve'], 32.14)
            self.assertEqual(payload['runway']['hours_to_empty'], 44.05)
            self.assertEqual(
                payload['options']['baseline']['hours_to_reserve'], 32.14)

    def test_future_and_stale_flags_use_normalised_instant(self):
        now = datetime.now(timezone.utc).replace(microsecond=0)

        class FrozenDateTime(datetime):
            @classmethod
            def now(cls, tz=None):
                return now if tz is not None else now.replace(tzinfo=None)

        exact = now - timedelta(hours=24)
        beyond = exact - timedelta(seconds=1)
        future = now + timedelta(seconds=60)
        cases = [
            ('exact-plus08', offset_iso(exact, 8), False, False),
            ('exact-minus05', offset_iso(exact, -5), False, False),
            ('exact-utc', exact.isoformat(), False, False),
            ('beyond-plus08', offset_iso(beyond, 8), True, False),
            ('beyond-minus05', offset_iso(beyond, -5), True, False),
            ('future-plus08', offset_iso(future, 8), True, True),
            ('future-minus05', offset_iso(future, -5), True, True),
        ]
        payloads = {}
        for label, measured_at, expected_stale, expected_future in cases:
            site = 'synthetic-a494-flag-' + label
            with self.subTest(case=label):
                created = self.add_reading(site, measured_at)
                status, payload, headers, _raw = self.runway(
                    site, frozen_datetime=FrozenDateTime)
                self.assertEqual(status, 200, payload)
                self.assertIsNone(headers.get('set-cookie'))
                self.assertEqual(payload['measured_at'],
                                 created['measured_at'])
                self.assertEqual(payload['stale'], expected_stale)
                self.assertEqual(payload['future_clock_skew'], expected_future)
                self.assertEqual(payload['runway']['hours_to_reserve'], 32.14)
                self.assertEqual(payload['runway']['hours_to_empty'], 44.05)
                self.assertEqual(
                    payload['options']['reading']['stale'],
                    expected_stale or expected_future)
                self.assertEqual(
                    payload['options']['reading']['future_clock_skew'],
                    expected_future)
                self.assertEqual(
                    payload['options']['baseline']['hours_to_reserve'], 32.14)
                if expected_future:
                    self.assertIn('future', payload['headline'].lower())
                    baseline_item = payload['options']['items'][0]
                    self.assertEqual(baseline_item['id'], 'do_nothing')
                    self.assertTrue(any(
                        'verify the reading timestamp' in item.lower()
                        for item in baseline_item['data_still_needed']))
                elif expected_stale:
                    self.assertIn('stale', payload['headline'].lower())
                else:
                    self.assertNotIn('stale reading', payload['headline'])
                    self.assertNotIn('future', payload['headline'].lower())
                self.assert_explicit_utc_timestamp(
                    payload['measured_at'], parse_utc(measured_at))
                payloads[label] = payload
        # Equivalent offsets give identical normalised flags and runway hours.
        for group in (('exact-plus08', 'exact-minus05', 'exact-utc'),
                      ('beyond-plus08', 'beyond-minus05'),
                      ('future-plus08', 'future-minus05')):
            with self.subTest(group=group):
                selected = [payloads[label] for label in group]
                self.assertEqual(
                    {(item['stale'], item['future_clock_skew'])
                     for item in selected},
                    {(selected[0]['stale'], selected[0]['future_clock_skew'])})
                self.assertEqual(
                    {item['runway']['hours_to_reserve'] for item in selected},
                    {32.14})
                self.assertEqual(
                    {item['options']['baseline']['reserve_breach_at']
                     for item in selected},
                    {selected[0]['options']['baseline']['reserve_breach_at']})
        self.assertEqual((payloads['exact-plus08']['stale'],
                          payloads['exact-plus08']['future_clock_skew']),
                         (False, False))
        self.assertEqual((payloads['beyond-plus08']['stale'],
                          payloads['beyond-plus08']['future_clock_skew']),
                         (True, False))
        self.assertEqual((payloads['future-plus08']['stale'],
                          payloads['future-plus08']['future_clock_skew']),
                         (True, True))


if __name__ == '__main__':
    unittest.main()
