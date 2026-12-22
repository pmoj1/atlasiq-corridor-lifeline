"""A579 pilot ingestion idempotency / replay gate.

Synthetic local in-process HTTP + temp private SQLite only. Proves replaying the
same synthetic CSV batch does not double-count readings or alter runway inputs,
partial replay imports only genuinely new rows, cross-tenant replay writes only
into the authenticated tenant and never touches/references the other tenant,
and malformed replays fail atomically with fixed secret-free errors. Honest
gaps documented in comments/DONE: manual POST is append-only history without
deduplication, and there is no HTTP Idempotency-Key support (same manual payload
plus same Idempotency-Key header still creates distinct rows; CSV exact-duplicate
skipping is payload-identity based, not key based). No production edits.
**NOT YET READY FOR PILOTS** retained.
"""
from collections import namedtuple
from copy import deepcopy
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import unittest

from corridor_lifeline.fuel_ingestion import TEMPLATE_HEADER
from corridor_lifeline.mining_server import MiningService

EMAIL_A = 'a579.synthetic.alpha@example.invalid'
EMAIL_B = 'a579.synthetic.bravo@example.invalid'
PASSWORD_A = 'synthetic-a579-alpha-password-1'
PASSWORD_B = 'synthetic-a579-bravo-password-2'
SENTINEL = 'A579-SYNTHETIC-REPLAY-MARKER-8d2f'
HEADER = ','.join(TEMPLATE_HEADER)
STACK_MARKERS = ('Traceback', 'File "', 'sqlite3', 'OperationalError',
                 'RuntimeError', 'SELECT ', 'INSERT ')
Response = namedtuple('Response', 'status payload headers raw text')


class PilotIngestionIdempotencyGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a579-')
        self.addCleanup(self.tmp.cleanup)
        data_dir = Path(self.tmp.name) / 'data'
        data_dir.mkdir(mode=0o700)
        self.service = MiningService(
            str(data_dir), 'm' * 32, pilot_only=True, auth_iterations=1000)
        self.addCleanup(self.service.close)
        self.tenant_a = self.service.auth.create_tenant('A579 Synthetic Alpha')
        self.tenant_b = self.service.auth.create_tenant('A579 Synthetic Bravo')
        self.service.auth.create_user(
            self.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        self.service.auth.create_user(
            self.tenant_b, EMAIL_B, PASSWORD_B, 'member')
        token_a, _ = self.service.pilot_login(EMAIL_A, PASSWORD_A)
        token_b, _ = self.service.pilot_login(EMAIL_B, PASSWORD_B)
        self.cookie_a = 'atlasiq_pilot_session=' + token_a
        self.cookie_b = 'atlasiq_pilot_session=' + token_b
        self.server = ThreadingHTTPServer(
            ('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_port
        self.base = f'http://127.0.0.1:{self.port}'
        self.addCleanup(self._stop_server)

    def _stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def request(self, method, path, *, cookie=None, raw=None, body=None,
                headers=None):
        connection = HTTPConnection('127.0.0.1', self.port, timeout=15)
        request_headers = {'Accept': 'application/json'}
        if cookie is not None:
            request_headers['Cookie'] = cookie
        if method == 'POST':
            request_headers['Origin'] = self.base
            request_headers['X-AtlasIQ-Token'] = self.service.csrf
        if headers:
            request_headers.update(headers)
        data = None
        if raw is not None:
            data = raw if isinstance(raw, bytes) else raw.encode('utf-8')
            request_headers.setdefault(
                'Content-Type', 'text/csv; charset=utf-8')
        elif body is not None:
            data = json.dumps(body).encode('utf-8')
            request_headers.setdefault('Content-Type', 'application/json')
        try:
            connection.request(
                method, path, body=data, headers=request_headers)
            response = connection.getresponse()
            content = response.read()
            status = response.status
            response_headers = dict(response.getheaders())
        finally:
            connection.close()
        text = content.decode('utf-8')
        try:
            payload = json.loads(text) if text else None
        except ValueError:
            payload = None
        return Response(status, payload, response_headers, content, text)

    def csv_text(self, rows):
        return '\n'.join([HEADER, *rows]) + '\n'

    @staticmethod
    def csv_row(site_id, measured_at, level=185000, capacity=500000,
                burn=4200, reserve=50000, next_at='', next_l='',
                confirmed=''):
        return ','.join(str(value) for value in (
            site_id, measured_at, capacity, level, burn, reserve,
            next_at, next_l, confirmed))

    def post_csv(self, text, cookie, headers=None):
        return self.request(
            'POST', '/api/pilot/readings/import', cookie=cookie, raw=text,
            headers=headers)

    def readings(self, tenant, site_id=None):
        return self.service.pilot_store.list_readings(
            tenant, site_id, limit=500)

    def audit(self, tenant):
        return self.service.pilot_store.list_audit(tenant, limit=500)

    def runway_http(self, cookie, site_id):
        response = self.request(
            'GET', f'/api/pilot/sites/{site_id}/runway', cookie=cookie)
        self.assertEqual(response.status, 200, response.text[:400])
        payload = deepcopy(response.payload)
        payload.pop('as_of', None)
        return payload

    def assert_fixed_error(self, response, status, error, *,
                           row_errors_expected=False):
        self.assertEqual(response.status, status,
                         (response.status, response.text[:500]))
        self.assertEqual(response.payload['error'], error)
        self.assertIn('request_id', response.payload)
        self.assertRegex(
            response.headers.get('X-Request-ID', ''), r'^[0-9a-f]{32}$')
        self.assertEqual(
            response.payload['request_id'],
            response.headers.get('X-Request-ID'))
        self.assertNotIn('Set-Cookie', response.headers)
        if row_errors_expected:
            self.assertTrue(response.payload.get('row_errors'))
            self.assertEqual(response.payload.get('imported'), 0)
        blob = response.text
        for marker in (
                SENTINEL, PASSWORD_A, PASSWORD_B, 'Traceback', 'File "',
                'sqlite3', 'OperationalError', 'RuntimeError', 'SELECT '):
            self.assertNotIn(marker, blob)
        self.assertNotIn('secret=', blob.lower())
        self.assertNotIn('token=', blob.lower())

    def test_same_csv_replay_skips_duplicates_and_preserves_runway_inputs(self):
        batch = self.csv_text([
            self.csv_row('site-replay', '2024-03-01T06:00:00+08:00',
                         level=185000),
            self.csv_row('site-replay', '2024-03-01T07:00:00+08:00',
                         level=175000),
        ])
        first = self.post_csv(batch, self.cookie_a)
        self.assertEqual(first.status, 201, first.text[:400])
        self.assertEqual(first.payload['imported'], 2)
        self.assertEqual(first.payload['duplicates'], [])
        self.assertEqual(first.payload['row_errors'], [])
        original_ids = [item['id'] for item in first.payload['readings']]
        original_readings = self.readings(self.tenant_a, 'site-replay')
        original_sites = self.service.pilot_store.list_sites(self.tenant_a)
        original_runway = self.runway_http(self.cookie_a, 'site-replay')
        self.assertEqual(original_runway['runway']['hours_to_reserve'], 29.76)
        self.assertEqual(
            original_runway['runway']['assumptions']['fuel_level_l'], 175000.0)
        self.assertEqual(
            original_runway['runway']['assumptions']['burn_lph'], 4200.0)
        self.assertEqual(
            original_runway['runway']['assumptions']['reserve_l'], 50000.0)
        original_audit_count = len(self.audit(self.tenant_a))

        # Exact replay of the same CSV batch inserts nothing and reports each
        # duplicate row with the original tenant-owned reading id.
        replay = self.post_csv(batch, self.cookie_a)
        self.assertEqual(replay.status, 201, replay.text[:400])
        self.assertEqual(replay.payload['imported'], 0)
        self.assertEqual(replay.payload['readings'], [])
        self.assertEqual(replay.payload['sites'], [])
        self.assertEqual(replay.payload['row_errors'], [])
        self.assertEqual([item['row'] for item in replay.payload['duplicates']],
                         [2, 3])
        self.assertEqual(
            [item['existing_reading_id']
             for item in replay.payload['duplicates']],
            original_ids)
        self.assertEqual(self.readings(self.tenant_a, 'site-replay'),
                         original_readings)
        self.assertEqual(
            self.service.pilot_store.list_sites(self.tenant_a), original_sites)
        self.assertEqual(
            self.runway_http(self.cookie_a, 'site-replay'), original_runway)
        self.assertEqual(len(self.audit(self.tenant_a)),
                         original_audit_count + 1)
        newest_audit = self.audit(self.tenant_a)[0]
        self.assertEqual(newest_audit['action'],
                         'csv_import_duplicates_skipped')
        self.assertEqual(newest_audit['detail'], {
            'imported': 0,
            'duplicates': 2,
            'duplicate_rows': replay.payload['duplicates'],
        })
        self.assertTrue(self.service.pilot_store.verify_audit_chain()['ok'])

        # Semantically equivalent replay (reordered rows, timezone/numeric
        # formatting differences) is still exact-identity duplicate skipped.
        equivalent = self.csv_text([
            self.csv_row('site-replay', '2024-03-01T07:00:00+08:00',
                         level='175000.0', burn='4200.0'),
            self.csv_row('site-replay', '2024-02-29T22:00:00Z',
                         level='185000.00'),
        ])
        equiv = self.post_csv(equivalent, self.cookie_a)
        self.assertEqual(equiv.status, 201, equiv.text[:400])
        self.assertEqual(equiv.payload['imported'], 0)
        self.assertEqual(len(equiv.payload['duplicates']), 2)
        self.assertEqual(
            {item['existing_reading_id']
             for item in equiv.payload['duplicates']},
            set(original_ids))
        self.assertEqual(self.readings(self.tenant_a, 'site-replay'),
                         original_readings)
        self.assertEqual(
            self.runway_http(self.cookie_a, 'site-replay'), original_runway)

        # A replay with one exact duplicate + one genuinely new row imports
        # only the new row; reading count grows by one and runway updates from
        # the new/latest reading, never from duplicate or summed rows.
        partial = self.csv_text([
            self.csv_row('site-replay', '2024-03-01T06:00:00+08:00',
                         level=185000),
            self.csv_row('site-replay', '2024-03-01T08:00:00+08:00',
                         level=160000),
        ])
        partial_result = self.post_csv(partial, self.cookie_a)
        self.assertEqual(partial_result.status, 201, partial_result.text[:400])
        self.assertEqual(partial_result.payload['imported'], 1)
        self.assertEqual(partial_result.payload['sites'], ['site-replay'])
        self.assertEqual(len(partial_result.payload['duplicates']), 1)
        self.assertEqual(
            partial_result.payload['duplicates'][0]['existing_reading_id'],
            original_ids[0])
        new_reading = partial_result.payload['readings'][0]
        self.assertEqual(new_reading['fuel_level_l'], 160000.0)
        after = self.readings(self.tenant_a, 'site-replay')
        self.assertEqual(len(after), 3)
        self.assertEqual({item['id'] for item in after},
                         set(original_ids) | {new_reading['id']})
        partial_runway = self.runway_http(self.cookie_a, 'site-replay')
        self.assertEqual(partial_runway['reading_id'], new_reading['id'])
        self.assertEqual(partial_runway['runway']['hours_to_reserve'], 26.19)
        self.assertEqual(
            partial_runway['runway']['assumptions']['fuel_level_l'], 160000.0)
        self.assertEqual(
            partial_runway['options']['baseline']['hours_to_reserve'], 26.19)
        self.assertTrue(self.service.pilot_store.verify_audit_chain()['ok'])

    def test_manual_replay_and_absent_idempotency_key_gap(self):
        reading_body = {
            'site_id': 'site-manual-replay',
            'measured_at': '2024-03-02T06:00:00+00:00',
            'tank_capacity_l': 500000,
            'fuel_level_l': 185000,
            'burn_lph': 4200,
            'reserve_l': 50000,
        }
        key_headers = {'Idempotency-Key': 'synthetic-a579-key-1'}
        first = self.request(
            'POST', '/api/pilot/readings', cookie=self.cookie_a,
            body=reading_body, headers=key_headers)
        self.assertEqual(first.status, 201, first.text[:400])
        first_reading = first.payload['reading']
        first_runway = self.runway_http(self.cookie_a, 'site-manual-replay')
        self.assertEqual(first_runway['runway']['hours_to_reserve'], 32.14)

        # Honest gap: no HTTP Idempotency-Key support on manual reads; the
        # same payload + same key still appends a second history row.
        second = self.request(
            'POST', '/api/pilot/readings', cookie=self.cookie_a,
            body=reading_body, headers=key_headers)
        self.assertEqual(second.status, 201, second.text[:400])
        second_reading = second.payload['reading']
        self.assertNotEqual(first_reading['id'], second_reading['id'])
        self.assertEqual(first_reading['tenant_id'], self.tenant_a)
        self.assertEqual(second_reading['tenant_id'], self.tenant_a)
        listed = self.readings(self.tenant_a, 'site-manual-replay')
        self.assertEqual(len(listed), 2)
        self.assertEqual({item['id'] for item in listed},
                         {first_reading['id'], second_reading['id']})
        self.assertEqual({item['fuel_level_l'] for item in listed}, {185000.0})

        # Replay must not corrupt runway inputs: runway uses one latest reading
        # (not summed/doubled 370000 L / 64.28 h).
        after_runway = self.runway_http(self.cookie_a, 'site-manual-replay')
        self.assertEqual(after_runway['runway']['hours_to_reserve'], 32.14)
        self.assertEqual(after_runway['runway']['hours_to_empty'], 44.05)
        self.assertEqual(
            after_runway['runway']['assumptions']['fuel_level_l'], 185000.0)
        self.assertEqual(
            after_runway['runway']['assumptions']['burn_lph'], 4200.0)
        self.assertEqual(
            after_runway['runway']['assumptions']['reserve_l'], 50000.0)
        self.assertEqual(
            after_runway['options']['baseline']['hours_to_reserve'], 32.14)
        topup = next(item for item in after_runway['options']['items']
                     if item['id'] == 'emergency_topup')
        self.assertEqual(topup['litres_needed_for_target'], 66600.0)
        self.assertNotIn('370000',
                         json.dumps(after_runway, ensure_ascii=False))
        self.assertEqual(
            [item['action'] for item in self.audit(self.tenant_a)
             if item['action'] == 'reading_manual'],
            ['reading_manual', 'reading_manual'])

        # CSV replay of the exact manual reading is skipped (identity-based,
        # not Idempotency-Key based) and does not alter manual history/runway.
        csv_text = self.csv_text([
            self.csv_row('site-manual-replay', '2024-03-02T06:00:00+00:00',
                         level=185000),
        ])
        csv_replay = self.post_csv(
            csv_text, self.cookie_a,
            headers={'Idempotency-Key': 'synthetic-a579-key-2'})
        self.assertEqual(csv_replay.status, 201, csv_replay.text[:400])
        self.assertEqual(csv_replay.payload['imported'], 0)
        self.assertEqual(len(csv_replay.payload['duplicates']), 1)
        self.assertIn(
            csv_replay.payload['duplicates'][0]['existing_reading_id'],
            {first_reading['id'], second_reading['id']})
        self.assertEqual(self.readings(self.tenant_a, 'site-manual-replay'),
                         listed)
        self.assertEqual(
            self.runway_http(self.cookie_a, 'site-manual-replay'),
            after_runway)

    def test_cross_tenant_replay_cannot_write_into_other_tenant(self):
        batch = self.csv_text([
            self.csv_row('shared-site', '2024-03-03T06:00:00+00:00',
                         level=185000),
            self.csv_row('shared-site', '2024-03-03T07:00:00+00:00',
                         level=175000),
        ])
        a_first = self.post_csv(batch, self.cookie_a)
        self.assertEqual(a_first.status, 201, a_first.text[:400])
        a_ids = {item['id'] for item in a_first.payload['readings']}
        a_readings = self.readings(self.tenant_a, 'shared-site')
        a_runway = self.runway_http(self.cookie_a, 'shared-site')
        a_audit_before = deepcopy(self.audit(self.tenant_a))

        # Tenant B replays the exact same CSV batch: it creates B's own rows
        # (tenant-local identity) and cannot write into/alter tenant A.
        b_first = self.post_csv(batch, self.cookie_b)
        self.assertEqual(b_first.status, 201, b_first.text[:400])
        self.assertEqual(b_first.payload['imported'], 2)
        self.assertEqual(b_first.payload['duplicates'], [])
        b_ids = {item['id'] for item in b_first.payload['readings']}
        self.assertEqual(len(b_ids), 2)
        self.assertTrue(b_ids.isdisjoint(a_ids))
        self.assertEqual(
            {item['tenant_id'] for item in b_first.payload['readings']},
            {self.tenant_b})
        self.assertEqual(self.readings(self.tenant_a, 'shared-site'), a_readings)
        self.assertEqual(len(a_readings), 2)
        self.assertEqual(
            self.runway_http(self.cookie_a, 'shared-site'), a_runway)
        self.assertEqual(self.audit(self.tenant_a), a_audit_before)
        self.assertEqual(
            {item['tenant_id']
             for item in self.audit(self.tenant_b)
             if item['action'] == 'reading_csv_import'},
            {self.tenant_b})

        # B replay duplicates only B's own rows and references only B ids; no
        # tenant A id/data leaks into B response or audit, and A audit stays
        # unchanged.
        b_replay = self.post_csv(batch, self.cookie_b)
        self.assertEqual(b_replay.status, 201, b_replay.text[:400])
        self.assertEqual(b_replay.payload['imported'], 0)
        self.assertEqual(
            {item['existing_reading_id']
             for item in b_replay.payload['duplicates']},
            b_ids)
        self.assertFalse(a_ids & {
            item['existing_reading_id']
            for item in b_replay.payload['duplicates']})
        self.assertNotIn(self.tenant_a, b_replay.text)
        for reading_id in a_ids:
            self.assertNotIn(reading_id, b_replay.text)
            for item in self.audit(self.tenant_b):
                self.assertNotIn(reading_id, repr(item))
        self.assertEqual(self.readings(self.tenant_a, 'shared-site'), a_readings)
        self.assertEqual(self.audit(self.tenant_a), a_audit_before)
        self.assertEqual(
            self.runway_http(self.cookie_a, 'shared-site'), a_runway)

        # Manual replay under B cookie with payload asking for tenant A still
        # writes only B's tenant; A reading count/runway unchanged.
        body = {
            'site_id': 'shared-manual-site',
            'measured_at': '2024-03-03T08:00:00+00:00',
            'tank_capacity_l': 500000,
            'fuel_level_l': 180000,
            'burn_lph': 4200,
            'reserve_l': 50000,
            'tenant_id': self.tenant_a,
        }
        manual_b = self.request(
            'POST', '/api/pilot/readings', cookie=self.cookie_b, body=body)
        self.assertEqual(manual_b.status, 201, manual_b.text[:400])
        self.assertEqual(manual_b.payload['reading']['tenant_id'],
                         self.tenant_b)
        self.assertEqual(manual_b.payload['reading']['site_id'],
                         'shared-manual-site')
        self.assertEqual(
            self.readings(self.tenant_a, 'shared-manual-site'), [])
        b_manual = self.readings(self.tenant_b, 'shared-manual-site')
        self.assertEqual(len(b_manual), 1)
        self.assertEqual(b_manual[0]['tenant_id'], self.tenant_b)
        self.assertTrue(self.service.pilot_store.verify_audit_chain()['ok'])

    def test_malformed_replay_fails_cleanly_atomically_and_secret_free(self):
        batch = self.csv_text([
            self.csv_row('site-malformed', '2024-03-04T06:00:00+00:00',
                         level=185000),
        ])
        first = self.post_csv(batch, self.cookie_a)
        self.assertEqual(first.status, 201, first.text[:400])
        before_readings = self.readings(self.tenant_a, 'site-malformed')
        before_sites = self.service.pilot_store.list_sites(self.tenant_a)
        before_runway = self.runway_http(self.cookie_a, 'site-malformed')
        before_audit = self.audit(self.tenant_a)
        before_audit_count = len(before_audit)

        # Replay existing valid row + malformed row: whole batch rejected
        # atomically; no partial import, no duplicate summary row, no reading/
        # runway mutation. Clean rejection records one bounded rejection audit
        # row only (fixed reason/count, no raw payload/site/sentinel).
        malformed_csv = self.csv_text([
            self.csv_row('site-malformed', '2024-03-04T06:00:00+00:00',
                         level=185000),
            self.csv_row(SENTINEL, 'not-a-timestamp', level=-5, burn=0),
        ])
        csv_error = self.post_csv(malformed_csv, self.cookie_a)
        self.assert_fixed_error(
            csv_error, 422, 'CSV contains row errors; no rows imported',
            row_errors_expected=True)
        self.assertEqual(csv_error.payload['row_errors'][0]['row'], 3)
        self.assertNotIn(SENTINEL, csv_error.text)
        self.assertEqual(self.readings(self.tenant_a, 'site-malformed'),
                         before_readings)
        self.assertEqual(
            self.service.pilot_store.list_sites(self.tenant_a), before_sites)
        self.assertEqual(
            self.runway_http(self.cookie_a, 'site-malformed'), before_runway)
        audit_after_csv = self.audit(self.tenant_a)
        self.assertEqual(len(audit_after_csv), before_audit_count + 1)
        self.assertEqual(audit_after_csv[0]['action'], 'csv_import_rejected')
        self.assertIsNone(audit_after_csv[0]['entity_id'])
        self.assertEqual(audit_after_csv[0]['detail'],
                         {'reason': 'row_errors', 'count': 1})
        self.assertEqual(audit_after_csv[1:], before_audit)
        self.assertNotIn(SENTINEL, repr(audit_after_csv[0]))
        self.assertTrue(self.service.pilot_store.verify_audit_chain()['ok'])

        # Unknown-column CSV and invalid UTF-8 malformed replays also fail
        # cleanly with fixed errors and zero reading/runway mutation.
        unknown_column = ('site_id,measured_at,tank_capacity_l,fuel_level_l,'
                          'burn_lph,reserve_l,next_delivery_at,'
                          'next_delivery_l,delivery_confirmed,extra\n'
                          'site-malformed,2024-03-04T06:00:00+00:00,500000,'
                          '185000,4200,50000,,,no,x\n')
        unknown = self.post_csv(unknown_column, self.cookie_a)
        self.assert_fixed_error(
            unknown, 422, 'CSV contains row errors; no rows imported',
            row_errors_expected=True)
        self.assertIn('unknown column', ' '.join(
            unknown.payload['row_errors'][0]['errors']).lower())
        invalid_utf8 = self.request(
            'POST', '/api/pilot/readings/import', cookie=self.cookie_a,
            raw=b'\xff\xfe' + HEADER.encode('utf-8'))
        self.assert_fixed_error(
            invalid_utf8, 400, 'CSV must be valid UTF-8')
        self.assertEqual(self.readings(self.tenant_a, 'site-malformed'),
                         before_readings)
        audit_after_three_rejects = self.audit(self.tenant_a)
        self.assertEqual(len(audit_after_three_rejects),
                         before_audit_count + 3)
        self.assertEqual(
            [item['action'] for item in audit_after_three_rejects[:3]],
            ['csv_import_rejected'] * 3)
        self.assertEqual(audit_after_three_rejects[3:], before_audit)
        self.assertTrue(all(item['entity_id'] is None
                            for item in audit_after_three_rejects[:3]))
        self.assertTrue(all(
            set(item['detail']) <= {'reason', 'count'}
            for item in audit_after_three_rejects[:3]))
        self.assertEqual(
            self.runway_http(self.cookie_a, 'site-malformed'), before_runway)

        # Malformed manual replay (same site/timestamp, invalid values):
        # fixed 422, no row added, runway unchanged, sentinel not echoed; clean
        # rejection records one bounded reading_rejected audit row only.
        manual_error = self.request(
            'POST', '/api/pilot/readings', cookie=self.cookie_a,
            body={
                'site_id': SENTINEL,
                'measured_at': '2024-03-04T06:00:00+00:00',
                'tank_capacity_l': 500000,
                'fuel_level_l': -5,
                'burn_lph': 0,
                'reserve_l': 50000,
            })
        self.assertEqual(manual_error.status, 422)
        self.assertEqual(manual_error.payload['error'],
                         'Reading validation failed')
        self.assertIn('errors', manual_error.payload)
        self.assertIn('request_id', manual_error.payload)
        self.assertRegex(
            manual_error.headers.get('X-Request-ID', ''), r'^[0-9a-f]{32}$')
        self.assertEqual(manual_error.payload['request_id'],
                         manual_error.headers.get('X-Request-ID'))
        self.assertNotIn('Set-Cookie', manual_error.headers)
        self.assertNotIn(SENTINEL, manual_error.text)
        for marker in (*STACK_MARKERS, 'secret=', 'token='):
            self.assertNotIn(marker, manual_error.text.lower())
        self.assertEqual(self.readings(self.tenant_a, 'site-malformed'),
                         before_readings)
        self.assertEqual(self.readings(self.tenant_a, SENTINEL), [])
        audit_after_manual = self.audit(self.tenant_a)
        self.assertEqual(len(audit_after_manual), before_audit_count + 4)
        self.assertEqual(audit_after_manual[0]['action'], 'reading_rejected')
        self.assertIsNone(audit_after_manual[0]['entity_id'])
        self.assertEqual(audit_after_manual[0]['detail'],
                         {'reason': 'validation_failed', 'count': 2})
        self.assertEqual(audit_after_manual[1:], audit_after_three_rejects)
        self.assertNotIn(SENTINEL, repr(audit_after_manual[0]))
        self.assertEqual(
            self.runway_http(self.cookie_a, 'site-malformed'), before_runway)
        self.assertTrue(self.service.pilot_store.verify_audit_chain()['ok'])

if __name__ == '__main__':
    unittest.main()
