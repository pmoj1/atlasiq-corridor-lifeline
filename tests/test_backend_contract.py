"""Commercial backend API contract tests for the pilot namespace (A15).

These tests exercise every `/api/pilot/*` route the way a paying pilot's
integration would: happy paths, authentication/same-origin failures, input
validation, cross-tenant denial, malformed JSON/CSV, oversized payloads and
unknown routes/methods. They assert status codes and the stable JSON error
envelope (`error` plus a per-request `request_id` matching `X-Request-ID`).

Synthetic local data only: disposable temporary databases, loopback server and
test-only accounts/credentials created inside each test.
"""
import json
import re
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline import fuel_ingestion
from corridor_lifeline.mining_server import MiningService

TOKEN = 'x' * 32
PASSWORD_A = 'correct-horse-A1'
PASSWORD_B = 'correct-horse-B1'
REQUEST_ID = re.compile(r'^[0-9a-f]{32}$')
UNSET = object()
JSON_ERROR_KEYS = {'error', 'request_id'}
PILOT_BAD_JSON = 'Invalid request. Check required fields and send one bounded JSON object.'


def past_iso(minutes=10):
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat()


class PilotAPIContractTests(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = MiningService(self.tmp.name, TOKEN, auth_iterations=1000)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.cookie = ''
        self.tenant_a = self.service.auth.create_tenant('Operator A')
        self.tenant_b = self.service.auth.create_tenant('Operator B')
        self.user_a = self.service.auth.create_user(
            self.tenant_a, 'a@example.com', PASSWORD_A, 'admin')
        self.user_b = self.service.auth.create_user(
            self.tenant_b, 'b@example.com', PASSWORD_B, 'member')

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.service.close()
        self.tmp.cleanup()

    # ---- HTTP helpers ----
    def request(self, method, path, *, body=None, raw=None, headers=None,
                cookie=UNSET, csrf=True, origin=True):
        h = {}
        if origin:
            h['Origin'] = self.base
        if csrf:
            h['X-AtlasIQ-Token'] = self.service.csrf
        if cookie is UNSET:
            cookie = self.cookie
        if cookie:
            h['Cookie'] = cookie
        data = None
        if raw is not None:
            data = raw
        elif body is not None:
            data = json.dumps(body).encode('utf-8')
            h.setdefault('Content-Type', 'application/json')
        h.update(headers or {})
        req = Request(self.base + path, data=data, headers=h, method=method)
        try:
            resp = urlopen(req, timeout=10)
        except HTTPError as exc:
            resp = exc
        raw_resp = resp.read()
        ctype = resp.headers.get('Content-Type') or ''
        if 'json' in ctype:
            payload = json.loads(raw_resp) if raw_resp else None
        else:
            payload = raw_resp
        return resp.status, payload, resp.headers

    def login(self, email='a@example.com', password=PASSWORD_A, **extra):
        body = {'email': email, 'password': password, **extra}
        status, payload, headers = self.request(
            'POST', '/api/pilot/login', body=body, cookie='')
        self.assertEqual(status, 200, payload)
        self.cookie = headers['Set-Cookie'].split(';')[0]
        return payload, headers

    def shared_login(self):
        status, payload, headers = self.request(
            'POST', '/api/login', body={'token': TOKEN}, cookie='')
        self.assertEqual(status, 200, payload)
        return headers['Set-Cookie'].split(';')[0]

    def reading_body(self, site_id='site-a', measured_at=None,
                     fuel_level_l=185000, **overrides):
        body = {
            'site_id': site_id,
            'measured_at': measured_at or past_iso(30),
            'tank_capacity_l': 500000,
            'fuel_level_l': fuel_level_l,
            'burn_lph': 4200,
            'reserve_l': 50000,
        }
        body.update(overrides)
        return body

    def csv_row(self, site_id, measured_at=None, level=185000, capacity=500000,
                burn=4200, reserve=50000, next_at='', next_l='', confirmed=''):
        return [site_id, measured_at or past_iso(10), capacity, level, burn,
                reserve, next_at, next_l, confirmed]

    def csv_bytes(self, rows):
        lines = [','.join(fuel_ingestion.TEMPLATE_HEADER)]
        lines.extend(','.join(str(value) for value in row) for row in rows)
        return ('\n'.join(lines) + '\n').encode('utf-8')

    def valid_csv(self):
        return self.csv_bytes([self.csv_row('csv-site')])

    def post_csv(self, raw, *, headers=None, cookie=UNSET):
        h = {'Content-Type': 'text/csv'}
        h.update(headers or {})
        return self.request('POST', '/api/pilot/readings/import', raw=raw,
                            headers=h, cookie=cookie)

    def add_reading(self, site_id='site-a', **overrides):
        status, payload, _ = self.request(
            'POST', '/api/pilot/readings',
            body=self.reading_body(site_id=site_id, **overrides))
        self.assertEqual(status, 201, payload)
        return payload

    # ---- assertion helpers ----
    def assert_json_success(self, response, status, *, keys=None, exact_keys=None):
        got_status, payload, headers = response
        self.assertEqual(got_status, status, payload)
        self.assertIsInstance(payload, dict, payload)
        self.assertIn('application/json', headers.get('Content-Type', ''))
        self.assertNotIn('request_id', payload)
        self.assertRegex(headers.get('X-Request-ID', ''), REQUEST_ID)
        if exact_keys is not None:
            self.assertEqual(set(payload), set(exact_keys))
        if keys is not None:
            self.assertTrue(set(keys) <= set(payload), set(keys) - set(payload))
        return payload

    def assert_error(self, response, status, *, error=None, keys=None, allow_cookie=False):
        got_status, payload, headers = response
        self.assertEqual(got_status, status, payload)
        self.assertIsInstance(payload, dict, payload)
        self.assertIn('application/json', headers.get('Content-Type', ''))
        self.assertIsInstance(payload.get('error'), str, payload)
        self.assertTrue(payload['error'], payload)
        if error is not None:
            self.assertEqual(payload['error'], error, payload)
        rid = headers.get('X-Request-ID')
        self.assertRegex(rid or '', REQUEST_ID)
        self.assertEqual(payload.get('request_id'), rid)
        if keys is not None:
            self.assertEqual(set(payload), set(keys), payload)
        if not allow_cookie:
            self.assertNotIn('Set-Cookie', headers)
        return payload

    # ---- happy paths ----
    def test_health_endpoint_contract(self):
        status, payload, headers = self.request('GET', '/api/health', cookie='')
        self.assertEqual(status, 200)
        self.assertEqual(payload, {'service': 'AtlasIQ mining demo',
                                    'status': 'ok', 'mode': 'synthetic'})
        self.assertIn('application/json', headers['Content-Type'])
        self.assertRegex(headers.get('X-Request-ID', ''), REQUEST_ID)
        self.assertEqual(headers.get('Server'), 'AtlasIQ')
        self.assertNotIn('request_id', payload)
        self.assert_error(self.request('GET', '/api/health', cookie='',
                                       headers={'Host': 'evil.test'}),
                          403, error='Host not allowed', keys=JSON_ERROR_KEYS)

    def test_login_session_logout_happy_path(self):
        status, payload, headers = self.request(
            'POST', '/api/pilot/login',
            body={'email': 'A@EXAMPLE.COM', 'password': PASSWORD_A,
                  'tenant_id': self.tenant_b}, cookie='')
        self.assertEqual(status, 200)
        self.assertEqual(payload, {
            'status': 'authenticated',
            'principal': {'user_id': self.user_a, 'tenant_id': self.tenant_a,
                          'email': 'a@example.com', 'role': 'admin'}})
        self.assertNotIn('request_id', payload)
        set_cookie = headers['Set-Cookie']
        self.assertTrue(set_cookie.startswith('atlasiq_pilot_session='))
        self.assertIn('HttpOnly', set_cookie)
        self.assertIn('SameSite=Strict', set_cookie)
        self.assertIn('Path=/;', set_cookie)
        self.assertIn('Max-Age=43200', set_cookie)
        self.assertNotIn('Secure', set_cookie)  # loopback HTTP fixture only
        self.cookie = set_cookie.split(';')[0]

        status, session, headers = self.request('GET', '/api/pilot/session')
        self.assert_json_success((status, session, headers), 200,
                                 exact_keys={'principal'})
        self.assertEqual(session['principal'], payload['principal'])

        status, logout, headers = self.request('POST', '/api/pilot/logout', body={})
        self.assert_json_success((status, logout, headers), 200,
                                 exact_keys={'status'})
        self.assertEqual(logout, {'status': 'signed_out'})
        self.assertIn('atlasiq_pilot_session=;', headers['Set-Cookie'])
        self.assertIn('Max-Age=0', headers['Set-Cookie'])
        revoked_cookie = self.cookie
        self.assertEqual(self.assert_error(
            self.request('GET', '/api/pilot/session', cookie=revoked_cookie),
            401, error='Sign in with a pilot account to continue.',
            keys=JSON_ERROR_KEYS)['error'], 'Sign in with a pilot account to continue.')

        # Logout is intentionally idempotent when no valid session is present.
        for cookie in ('', 'atlasiq_pilot_session=invalid'):
            status, logout, headers = self.request(
                'POST', '/api/pilot/logout', body={}, cookie=cookie)
            self.assertEqual(status, 200)
            self.assertEqual(logout, {'status': 'signed_out'})
            self.assertIn('atlasiq_pilot_session=;', headers['Set-Cookie'])
            self.assertIn('Max-Age=0', headers['Set-Cookie'])

    def test_full_pilot_data_journey_happy_path(self):
        self.login()
        # Manual reading: session-derived tenant/actor, spoofed fields ignored.
        manual = self.add_reading(site_id='site-a', actor='spoofed@evil.test',
                                  tenant_id=self.tenant_b)
        self.assertEqual(set(manual), {'reading', 'audit'})
        reading = manual['reading']
        self.assertEqual(reading['tenant_id'], self.tenant_a)
        self.assertEqual(reading['actor'], 'a@example.com')
        self.assertEqual(reading['source'], 'manual')
        self.assertTrue(reading['id'].startswith('rd_'))
        self.assertEqual(reading['runway']['hours_to_reserve'], 32.14)
        self.assertEqual(manual['audit']['actor'], 'a@example.com')
        self.assertEqual(manual['audit']['source'], 'manual')
        self.assertEqual(manual['audit']['reading_id'], reading['id'])

        # CSV import: two sites, all rows valid.
        csv_raw = self.csv_bytes([
            self.csv_row('site-a', measured_at=past_iso(10), level=180000),
            self.csv_row('site-b', measured_at=past_iso(20), level=90000),
        ])
        status, imported, headers = self.request(
            'POST', '/api/pilot/readings/import', raw=csv_raw,
            headers={'Content-Type': 'text/csv'})
        imported = self.assert_json_success(
            (status, imported, headers), 201,
            exact_keys={'imported', 'sites', 'readings', 'row_errors', 'duplicates'})
        self.assertEqual(imported['imported'], 2)
        self.assertEqual(imported['sites'], ['site-a', 'site-b'])
        self.assertEqual(imported['row_errors'], [])
        self.assertEqual(imported['duplicates'], [])
        self.assertEqual(len(imported['readings']), 2)
        for row in imported['readings']:
            self.assertEqual(row['tenant_id'], self.tenant_a)
            self.assertEqual(row['actor'], 'a@example.com')
            self.assertEqual(row['source'], 'csv_import')
        csv_site_a = next(r for r in imported['readings'] if r['site_id'] == 'site-a')

        # Sites list.
        status, sites, headers = self.request('GET', '/api/pilot/sites')
        sites = self.assert_json_success(
            (status, sites, headers), 200, exact_keys={'items', 'count'})
        self.assertEqual(sites['count'], 2)
        self.assertEqual([item['site_id'] for item in sites['items']],
                         ['site-a', 'site-b'])
        for item in sites['items']:
            self.assertEqual(set(item), {'site_id', 'reading_count',
                                         'latest_measured_at', 'latest_imported_at'})
        self.assertEqual(sites['items'][0]['reading_count'], 2)

        # Readings list: filter + limit.
        status, listed, headers = self.request('GET', '/api/pilot/readings')
        listed = self.assert_json_success(
            (status, listed, headers), 200, exact_keys={'items', 'count'})
        self.assertEqual(listed['count'], 3)
        status, filtered, headers = self.request(
            'GET', '/api/pilot/readings?site_id=site-a&limit=1')
        filtered = self.assert_json_success(
            (status, filtered, headers), 200, exact_keys={'items', 'count'})
        self.assertEqual(filtered['count'], 1)
        self.assertEqual(filtered['items'][0]['site_id'], 'site-a')
        self.assertEqual(filtered['items'][0]['fuel_level_l'], 180000.0)

        # Reading by id.
        status, fetched, headers = self.request(
            'GET', '/api/pilot/readings/' + reading['id'])
        fetched = self.assert_json_success((status, fetched, headers), 200)
        self.assertEqual(fetched['id'], reading['id'])
        self.assertEqual(fetched['tenant_id'], self.tenant_a)
        self.assertEqual(fetched['source'], 'manual')

        # Site runway and exports.
        status, runway, headers = self.request(
            'GET', '/api/pilot/sites/site-a/runway')
        runway = self.assert_json_success(
            (status, runway, headers), 200,
            exact_keys={'site_id', 'tenant_id', 'reading_id', 'measured_at',
                        'imported_at', 'measured_by', 'source', 'stale',
                        'future_clock_skew', 'as_of', 'runway',
                        'headline', 'options'})
        self.assertEqual(runway['site_id'], 'site-a')
        self.assertEqual(runway['tenant_id'], self.tenant_a)
        self.assertEqual(runway['reading_id'], csv_site_a['id'])
        self.assertEqual(runway['measured_by'], 'a@example.com')
        self.assertFalse(runway['stale'])
        self.assertTrue(set(('hours_to_reserve', 'hours_to_empty',
                             'already_below_reserve', 'assumptions'))
                        <= set(runway['runway']))

        status, site_csv, headers = self.request(
            'GET', '/api/pilot/sites/site-a/export.csv')
        self.assertEqual(status, 200)
        self.assertIn('text/csv', headers['Content-Type'])
        self.assertIn('attachment', headers['Content-Disposition'])
        self.assertIn('atlasiq-site-a-readings.csv', headers['Content-Disposition'])
        self.assertRegex(headers.get('X-Request-ID', ''), REQUEST_ID)
        parsed, errors = fuel_ingestion.parse_csv(site_csv.decode('utf-8'))
        self.assertEqual(errors, [])
        self.assertEqual({r['site_id'] for r in parsed}, {'site-a'})
        self.assertEqual(len(parsed), 2)

        status, all_csv, headers = self.request('GET', '/api/pilot/export.csv')
        self.assertEqual(status, 200)
        self.assertIn('atlasiq-all-sites-readings.csv', headers['Content-Disposition'])
        parsed, errors = fuel_ingestion.parse_csv(all_csv.decode('utf-8'))
        self.assertEqual(errors, [])
        self.assertEqual({r['site_id'] for r in parsed}, {'site-a', 'site-b'})
        self.assertEqual(len(parsed), 3)

        # Audit trail: scoped, append-only actions, no secret leakage.
        status, audit, headers = self.request('GET', '/api/pilot/audit')
        audit = self.assert_json_success(
            (status, audit, headers), 200, exact_keys={'items', 'auth_entries'})
        actions = [item['action'] for item in audit['items']]
        for expected in ('reading_manual', 'reading_csv_import',
                         'data_export', 'data_export_all'):
            self.assertIn(expected, actions)
        for item in audit['items']:
            self.assertEqual(item['tenant_id'], self.tenant_a)
            self.assertEqual(item['actor'], 'a@example.com')
        self.assertTrue(audit['auth_entries'])
        self.assertTrue(all(entry['tenant_id'] == self.tenant_a
                            for entry in audit['auth_entries']))
        blob = json.dumps(audit)
        self.assertNotIn(PASSWORD_A, blob)
        self.assertNotIn(self.cookie.split('=', 1)[1], blob)
        self.assertNotIn('pbkdf2', blob)

    def test_delete_site_readings_happy_path_and_repeat(self):
        self.login()
        self.add_reading(site_id='site-a')
        self.add_reading(site_id='site-b')
        status, deleted, headers = self.request(
            'DELETE', '/api/pilot/sites/site-a/readings',
            body={'confirm': 'site-a', 'actor': 'spoofed@evil.test',
                  'tenant_id': self.tenant_b})
        deleted = self.assert_json_success(
            (status, deleted, headers), 200,
            exact_keys={'status', 'site_id', 'deleted_count'})
        self.assertEqual(deleted, {'status': 'deleted', 'site_id': 'site-a',
                                   'deleted_count': 1})

        self.assertEqual(
            [item['site_id'] for item in
             self.request('GET', '/api/pilot/sites')[1]['items']], ['site-b'])
        self.assertEqual(
            self.request('GET', '/api/pilot/readings?site_id=site-a')[1]['count'], 0)
        self.assert_error(self.request('GET', '/api/pilot/sites/site-a/runway'),
                          404, error='No ingested readings for this site',
                          keys=JSON_ERROR_KEYS)
        self.assert_error(self.request('GET', '/api/pilot/sites/site-a/export.csv'),
                          404, error='No ingested readings found for export',
                          keys=JSON_ERROR_KEYS)
        rows, errors = fuel_ingestion.parse_csv(
            self.request('GET', '/api/pilot/export.csv')[1].decode('utf-8'))
        self.assertEqual(errors, [])
        self.assertEqual({row['site_id'] for row in rows}, {'site-b'})

        audit = self.request('GET', '/api/pilot/audit')[1]
        deletions = [item for item in audit['items']
                     if item['action'] == 'data_deletion']
        self.assertEqual(len(deletions), 1)
        entry = deletions[0]
        self.assertEqual(entry['tenant_id'], self.tenant_a)
        self.assertEqual(entry['actor'], 'a@example.com')
        self.assertEqual(entry['entity_id'], 'site-a')
        self.assertEqual(entry['detail']['deleted_count'], 1)
        # Prior reading audit rows are retained.
        self.assertIn('reading_manual', [item['action'] for item in audit['items']])

        self.assert_error(
            self.request('DELETE', '/api/pilot/sites/site-a/readings',
                         body={'confirm': 'site-a'}),
            404, error='No ingested readings for this site', keys=JSON_ERROR_KEYS)
        after = self.request('GET', '/api/pilot/audit')[1]['items']
        self.assertEqual(len([item for item in after
                              if item['action'] == 'data_deletion']), 1)

    # ---- authentication and request-origin failures ----
    def test_protected_route_auth_failure_matrix(self):
        self.login()  # seed a reading to prove unauthenticated POSTs do not write
        self.add_reading(site_id='protected-site')
        shared = self.shared_login()
        protected = [
            ('GET', '/api/pilot/session', {}),
            ('GET', '/api/pilot/sites', {}),
            ('GET', '/api/pilot/readings', {}),
            ('GET', '/api/pilot/readings/rd_contract_missing', {}),
            ('GET', '/api/pilot/sites/protected-site/runway', {}),
            ('GET', '/api/pilot/sites/protected-site/export.csv', {}),
            ('GET', '/api/pilot/export.csv', {}),
            ('GET', '/api/pilot/audit', {}),
            ('POST', '/api/pilot/readings', {'body': self.reading_body()}),
            ('POST', '/api/pilot/readings/import',
             {'raw': self.valid_csv(), 'headers': {'Content-Type': 'text/csv'}}),
            ('DELETE', '/api/pilot/sites/protected-site/readings',
             {'body': {'confirm': 'protected-site'}}),
        ]
        self.assertEqual(len(protected), 11)
        for identity, cookie in (('missing', ''),
                                 ('invalid', 'atlasiq_pilot_session=invalid'),
                                 ('shared-token', shared)):
            for method, path, kwargs in protected:
                with self.subTest(identity=identity, method=method, path=path):
                    response = self.request(method, path, cookie=cookie, **kwargs)
                    self.assert_error(
                        response, 401,
                        error='Sign in with a pilot account to continue.',
                        keys=JSON_ERROR_KEYS)
        # Failed unauthenticated writes did not alter the tenant's data.
        self.login()
        self.assertEqual(self.request('GET', '/api/pilot/readings')[1]['count'], 1)

    def test_login_failure_generic_and_lockout(self):
        wrong = self.request('POST', '/api/pilot/login', cookie='',
                             body={'email': 'a@example.com', 'password': 'wrong-password-1'})
        unknown = self.request('POST', '/api/pilot/login', cookie='',
                               body={'email': 'nobody@example.com', 'password': PASSWORD_A})
        for response in (wrong, unknown):
            self.assert_error(response, 401, error='Invalid email or password',
                              keys=JSON_ERROR_KEYS)
        # Four more failures lock the account; the correct password stays generic 401.
        for _ in range(4):
            self.assert_error(
                self.request('POST', '/api/pilot/login', cookie='',
                             body={'email': 'a@example.com',
                                   'password': 'wrong-password-1'}),
                401, error='Invalid email or password', keys=JSON_ERROR_KEYS)
        self.assert_error(
            self.request('POST', '/api/pilot/login', cookie='',
                         body={'email': 'a@example.com', 'password': PASSWORD_A}),
            401, error='Invalid email or password', keys=JSON_ERROR_KEYS)
        events = [entry['event'] for entry in
                  self.service.auth.audit_for_tenant(self.tenant_a)]
        self.assertIn('login_locked', events)

    def test_login_rate_limit_returns_429_contract(self):
        # 20 requests/minute/IP are allowed; the 21st is rate-limited.
        for attempt in range(20):
            self.assert_error(
                self.request('POST', '/api/pilot/login', cookie='',
                             body={'email': 'rate@example.com', 'password': 'wrong-password-1'}),
                401, error='Invalid email or password', keys=JSON_ERROR_KEYS)
        for _ in range(2):
            self.assert_error(
                self.request('POST', '/api/pilot/login', cookie='',
                             body={'email': 'rate@example.com', 'password': 'wrong-password-1'}),
                429, error='Too many sign-in attempts; wait one minute',
                keys=JSON_ERROR_KEYS)

    def test_login_and_logout_input_validation(self):
        for body in ({}, {'email': 'a@example.com'}, {'password': PASSWORD_A},
                     {'email': 123, 'password': PASSWORD_A},
                     {'email': 'a@example.com', 'password': 456},
                     {'email': None, 'password': None},
                     {'email': ['a@example.com'], 'password': PASSWORD_A}):
            with self.subTest(body=body):
                self.assert_error(
                    self.request('POST', '/api/pilot/login', body=body, cookie=''),
                    400, error=PILOT_BAD_JSON, keys=JSON_ERROR_KEYS)
        self.login()
        # A supplied non-JSON body is still rejected.
        response = self.request('POST', '/api/pilot/logout', raw=b'{}',
                                headers={'Content-Type': 'text/plain'})
        self.assert_error(response, 400, error='Send a bounded JSON body',
                          keys=JSON_ERROR_KEYS)
        # Logout is body-optional/idempotent (A28 P1-5): an empty JSON body and
        # a bare POST both sign out and clear the cookie.
        response = self.request('POST', '/api/pilot/logout', raw=b'',
                                headers={'Content-Type': 'application/json'})
        payload = self.assert_json_success(response, 200, exact_keys={'status'})
        self.assertEqual(payload, {'status': 'signed_out'})
        self.assertIn('Max-Age=0', response[2]['Set-Cookie'])
        self.assertEqual(self.request('GET', '/api/pilot/session')[0], 401)
        self.login()
        response = self.request('POST', '/api/pilot/logout')
        payload = self.assert_json_success(response, 200, exact_keys={'status'})
        self.assertEqual(payload, {'status': 'signed_out'})
        self.assertIn('Max-Age=0', response[2]['Set-Cookie'])
        self.assertEqual(self.request('GET', '/api/pilot/session')[0], 401)

    def test_mutating_routes_host_origin_csrf_matrix(self):
        self.login()
        targets = [
            ('login', 'POST', '/api/pilot/login',
             {'body': {'email': 'a@example.com', 'password': PASSWORD_A}, 'cookie': ''}),
            ('logout', 'POST', '/api/pilot/logout', {'body': {}}),
            ('manual-reading', 'POST', '/api/pilot/readings',
             {'body': self.reading_body()}),
            ('csv-import', 'POST', '/api/pilot/readings/import',
             {'raw': self.valid_csv(), 'headers': {'Content-Type': 'text/csv'}}),
            ('delete', 'DELETE', '/api/pilot/sites/site-a/readings',
             {'body': {'confirm': 'site-a'}}),
        ]
        bad_headers = [
            {'Host': 'evil.test'},
            {'Origin': 'https://evil.test'},
            {'Origin': ''},
            {'X-AtlasIQ-Token': ''},
            {'X-AtlasIQ-Token': 'wrong'},
            {'X-AtlasIQ-Token': 'é'},
        ]
        for name, method, path, kwargs in targets:
            deliver = dict(kwargs)
            base_headers = deliver.pop('headers', {})
            for extra in bad_headers:
                with self.subTest(route=name, headers=extra):
                    response = self.request(
                        method, path, headers={**base_headers, **extra}, **deliver)
                    expected_error = (
                        'Host not allowed'
                        if 'Host' in extra and method != 'DELETE'
                        else 'Same-origin authorization required. Reload the page.')
                    self.assert_error(response, 403, error=expected_error,
                                      keys=JSON_ERROR_KEYS)
        # GET routes enforce the same Host allowlist (with a valid session).
        for path in ('/api/pilot/session', '/api/pilot/sites'):
            self.assert_error(self.request('GET', path, headers={'Host': 'evil.test'}),
                              403, error='Host not allowed', keys=JSON_ERROR_KEYS)
        # Nothing was created or deleted by rejected mutations.
        self.login()
        self.assertEqual(self.request('GET', '/api/pilot/readings')[1]['count'], 0)
        audit = self.request('GET', '/api/pilot/audit')[1]
        self.assertNotIn('data_deletion', [item['action'] for item in audit['items']])

    # ---- tenant isolation ----
    def test_cross_tenant_denial_and_tampering_matrix(self):
        self.login('b@example.com', PASSWORD_B)
        b_shared = self.add_reading(site_id='site-shared', fuel_level_l=220000)
        b_only = self.add_reading(site_id='site-b-only', fuel_level_l=210000)
        b_cookie = self.cookie
        b_sites_before = self.request('GET', '/api/pilot/sites',
                                      cookie=b_cookie)[1]
        b_export_before = self.request('GET', '/api/pilot/export.csv',
                                       cookie=b_cookie)[1]
        b_audit_before = self.request('GET', '/api/pilot/audit',
                                      cookie=b_cookie)[1]

        self.login()
        self.add_reading(site_id='site-shared', fuel_level_l=150000)
        self.add_reading(site_id='site-a-only', fuel_level_l=140000)
        a_cookie = self.cookie

        # Tenant A's foreign read/denial attempts do not alter tenant B's audit.
        self.assertEqual(self.request('GET', '/api/pilot/audit',
                                      cookie=b_cookie)[1], b_audit_before)

        # Foreign IDs/sites are indistinguishable from missing ones except request_id.
        pairs = [
            (self.request('GET', '/api/pilot/readings/' + b_only['reading']['id'],
                          cookie=a_cookie),
             self.request('GET', '/api/pilot/readings/rd_' + '0' * 24,
                          cookie=a_cookie),
             404, 'Reading not found'),
            (self.request('GET', '/api/pilot/sites/site-b-only/runway',
                          cookie=a_cookie),
             self.request('GET', '/api/pilot/sites/never-seen/runway',
                          cookie=a_cookie),
             404, 'No ingested readings for this site'),
            (self.request('GET', '/api/pilot/sites/site-b-only/export.csv',
                          cookie=a_cookie),
             self.request('GET', '/api/pilot/sites/never-seen/export.csv',
                          cookie=a_cookie),
             404, 'No ingested readings found for export'),
            (self.request('DELETE', '/api/pilot/sites/site-b-only/readings',
                          body={'confirm': 'site-b-only'}, cookie=a_cookie),
             self.request('DELETE', '/api/pilot/sites/never-seen/readings',
                          body={'confirm': 'never-seen'}, cookie=a_cookie),
             404, 'No ingested readings for this site'),
        ]
        for foreign, missing, status, error in pairs:
            foreign_payload = self.assert_error(foreign, status, error=error,
                                                keys=JSON_ERROR_KEYS)
            missing_payload = self.assert_error(missing, status, error=error,
                                                keys=JSON_ERROR_KEYS)
            self.assertEqual({k: v for k, v in foreign_payload.items()
                              if k != 'request_id'},
                             {k: v for k, v in missing_payload.items()
                              if k != 'request_id'})
            self.assertNotEqual(foreign_payload['request_id'],
                                missing_payload['request_id'])
        self.assertEqual(self.request('GET', '/api/pilot/audit',
                                      cookie=b_cookie)[1], b_audit_before)

        # Tenant A lists/exports/audit never contain tenant B data.
        a_sites = self.request('GET', '/api/pilot/sites')[1]
        self.assertEqual([item['site_id'] for item in a_sites['items']],
                         ['site-a-only', 'site-shared'])
        tampered = self.request(
            'GET', f'/api/pilot/readings?tenant_id={self.tenant_b}')[1]
        self.assertEqual(tampered['count'], 2)
        self.assertTrue(all(item['tenant_id'] == self.tenant_a
                            for item in tampered['items']))
        self.assertEqual(self.request(
            'GET', '/api/pilot/readings?site_id=site-b-only')[1]['count'], 0)
        a_csv = self.request('GET', '/api/pilot/export.csv')[1].decode('utf-8')
        self.assertNotIn('site-b-only', a_csv)
        self.assertNotIn('b@example.com', a_csv)
        a_audit = self.request('GET', '/api/pilot/audit')[1]
        self.assertTrue(all(item['tenant_id'] == self.tenant_a
                            for item in a_audit['items']))
        self.assertTrue(all(entry['tenant_id'] == self.tenant_a
                            for entry in a_audit['auth_entries']))
        audit_blob = json.dumps(a_audit)
        self.assertNotIn(self.tenant_b, audit_blob)
        self.assertNotIn('b@example.com', audit_blob)
        self.assertNotIn(b_only['reading']['id'], audit_blob)

        # Body tenant/actor spoofing is ignored; stored under session tenant.
        spoofed = self.add_reading(site_id='tamper-site', tenant_id=self.tenant_b,
                                   actor='b@example.com')
        self.assertEqual(spoofed['reading']['tenant_id'], self.tenant_a)
        self.assertEqual(spoofed['reading']['actor'], 'a@example.com')
        self.assert_error(
            self.request('GET', '/api/pilot/readings/' + spoofed['reading']['id'],
                         cookie=b_cookie),
            404, error='Reading not found', keys=JSON_ERROR_KEYS)
        # The only B audit change so far is B's own denied lookup above.
        b_audit_reference = self.request('GET', '/api/pilot/audit',
                                         cookie=b_cookie)[1]

        # Same-named site delete by A affects only A's tenant.
        status, deleted, _ = self.request(
            'DELETE', '/api/pilot/sites/site-shared/readings',
            body={'confirm': 'site-shared'}, cookie=a_cookie)
        self.assertEqual(status, 200)
        self.assertEqual(deleted['deleted_count'], 1)
        b_runway = self.request('GET', '/api/pilot/sites/site-shared/runway',
                                cookie=b_cookie)[1]
        self.assertEqual(b_runway['tenant_id'], self.tenant_b)
        self.assertEqual(b_runway['reading_id'], b_shared['reading']['id'])
        self.assertEqual(
            {item['id'] for item in
             self.request('GET', '/api/pilot/readings', cookie=b_cookie)[1]['items']},
            {b_shared['reading']['id'], b_only['reading']['id']})
        self.assertEqual(self.request('GET', '/api/pilot/sites', cookie=b_cookie)[1],
                         b_sites_before)
        # A's actions never touched B's audit or export data.
        self.assertEqual(self.request('GET', '/api/pilot/audit', cookie=b_cookie)[1],
                         b_audit_reference)
        self.assertEqual(self.request('GET', '/api/pilot/export.csv',
                                      cookie=b_cookie)[1],
                         b_export_before)

    # ---- validation, malformed input, size limits ----
    def test_manual_reading_and_read_query_validation(self):
        self.login()
        invalid = [
            {},
            {'site_id': 'site-a'},
            self.reading_body(measured_at='not-a-date'),
            self.reading_body(measured_at='2026-12-18T06:00:00'),  # no timezone
            self.reading_body(fuel_level_l=-5),
            self.reading_body(burn_lph=0),
            self.reading_body(fuel_level_l=600000),
            self.reading_body(reserve_l=600000),
            self.reading_body(next_delivery_at='2026-12-19T00:00:00+00:00'),
            self.reading_body(site_id={}),
            self.reading_body(burn_lph=True),
            self.reading_body(
                measured_at=(datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()),
        ]
        for body in invalid:
            with self.subTest(body=body):
                payload = self.assert_error(
                    self.request('POST', '/api/pilot/readings', body=body),
                    422, error='Reading validation failed',
                    keys={'error', 'errors', 'request_id'})
                self.assertIsInstance(payload['errors'], list)
                self.assertTrue(payload['errors'])
        self.assertEqual(self.request('GET', '/api/pilot/readings')[1]['count'], 0)

        for bad in ('0', '-1', '501', 'abc', '1.5'):
            self.assert_error(
                self.request('GET', f'/api/pilot/readings?limit={bad}'),
                422, error='Invalid limit; use an integer from 1 to 500',
                keys=JSON_ERROR_KEYS)
        for path, error in [
            ('/api/pilot/readings?site_id=' + 's' * 129, 'Site not found'),
            ('/api/pilot/readings?site_id=%01', 'Site not found'),
            ('/api/pilot/readings/' + 'r' * 129, 'Reading not found'),
            ('/api/pilot/readings/rd_x%2Fy', 'Reading not found'),
            ('/api/pilot/readings/rd_doesnotexist', 'Reading not found'),
            ('/api/pilot/sites/' + 's' * 129 + '/runway',
             'No ingested readings for this site'),
            ('/api/pilot/sites/%01/runway',
             'No ingested readings for this site'),
            ('/api/pilot/sites/never-seen/runway',
             'No ingested readings for this site'),
            ('/api/pilot/sites/never-seen/export.csv',
             'No ingested readings found for export'),
            ('/api/pilot/export.csv', 'No ingested readings found for export'),
        ]:
            with self.subTest(path=path):
                self.assert_error(self.request('GET', path), 404,
                                  error=error, keys=JSON_ERROR_KEYS)

    def test_csv_import_validation_malformed_and_atomic(self):
        self.login()
        header_only = ','.join(fuel_ingestion.TEMPLATE_HEADER).encode()
        duplicate_at = past_iso(10)
        cases = [
            # Header errors (row 1).
            b'"unterminated',
            b'site_id,measured_at,tank_capacity_l,fuel_level_l,burn_lph\n'
            b'site-a,' + past_iso().encode() + b',500000,185000,4200\n',
            header_only + b',tenant_id\n',
            header_only + b',site_id\n',
            # Row errors (row 2), reported alongside a valid row.
            header_only + b'\nsite-a\n',
            header_only + b'\nsite-a,' + past_iso().encode() + b',abc,185000,4200,50000,,,\n',
            header_only + b'\nsite-a,' + past_iso().encode() + b',500000,999999,4200,50000,,,\n',
            header_only + b'\nsite-a,' + duplicate_at.encode()
            + b',500000,185000,4200,50000,,,\n'
            + b'site-a,' + duplicate_at.encode() + b',500000,185000,4200,50000,,,\n',
            header_only + b'\nsite-a,'
            + (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat().encode()
            + b',500000,185000,4200,50000,,,\n',
            header_only + b'\nx' * 200000 + b'\n',
            # More than 500 data rows.
            self.csv_bytes([self.csv_row(f'bulk-{i}', measured_at='2026-12-18T'
                                         f'{i // 3600 % 24:02d}:{i // 60 % 60:02d}:{i % 60:02d}+00:00')
                            for i in range(501)]),
        ]
        for raw in cases:
            with self.subTest(prefix=raw[:40]):
                payload = self.assert_error(
                    self.post_csv(raw), 422,
                    error='CSV contains row errors; no rows imported',
                    keys={'error', 'row_errors', 'imported', 'request_id'})
                self.assertEqual(payload['imported'], 0)
                self.assertIsInstance(payload['row_errors'], list)
                self.assertTrue(payload['row_errors'])
                for item in payload['row_errors']:
                    self.assertEqual(set(item), {'row', 'errors'})
                    self.assertIsInstance(item['row'], int)
                    self.assertIsInstance(item['errors'], list)
                    self.assertTrue(item['errors'])
        # Atomic rejection: none of the malformed uploads stored a row.
        self.assertEqual(self.request('GET', '/api/pilot/readings')[1]['count'], 0)

        # Wrong content types and invalid UTF-8 are 400, not 422.
        for headers in ({'Content-Type': 'application/json'},
                        {'Content-Type': 'text/plain'}):
            self.assert_error(
                self.post_csv(self.valid_csv(), headers=headers), 400,
                error='Send a UTF-8 CSV body (Content-Type: text/csv)',
                keys=JSON_ERROR_KEYS)
        self.assert_error(self.post_csv(b'\xff\xfe\x00bad'), 400,
                          error='CSV must be valid UTF-8', keys=JSON_ERROR_KEYS)
        self.assert_error(self.post_csv(b''), 400,
                          error='CSV must be 1–1000000 bytes', keys=JSON_ERROR_KEYS)
        self.assertEqual(self.request('GET', '/api/pilot/readings')[1]['count'], 0)

        # application/csv is also accepted and stores the row once.
        status, payload, _ = self.post_csv(self.valid_csv(),
                                           headers={'Content-Type': 'application/csv'})
        self.assertEqual(status, 201)
        self.assertEqual(payload['imported'], 1)
        self.assertEqual(self.request('GET', '/api/pilot/readings')[1]['count'], 1)

    def test_delete_confirmation_validation(self):
        self.login()
        self.add_reading(site_id='site-a')
        for body in ({}, {'confirm': ''}, {'confirm': 'site-b'},
                     {'confirm': 'site-a '}, {'confirm': 1}, {'confirm': None},
                     {'confirm': ['site-a']}, {'site_id': 'site-a'}):
            with self.subTest(body=body):
                payload = self.assert_error(
                    self.request('DELETE', '/api/pilot/sites/site-a/readings',
                                 body=body),
                    422, error='Deletion confirmation required',
                    keys={'error', 'detail', 'request_id'})
                self.assertIn('confirm', payload['detail'])
        payload = self.assert_error(
            self.request('DELETE', '/api/pilot/sites/site-a/readings', raw=b'',
                         headers={'Content-Type': 'application/json'}),
            422, error='Deletion confirmation required',
            keys={'error', 'detail', 'request_id'})
        self.assertIn('confirm', payload['detail'])
        self.assertEqual(self.request('GET', '/api/pilot/readings')[1]['count'], 1)

    def test_malformed_json_and_content_type_matrix(self):
        self.login()
        self.add_reading(site_id='site-a')
        routes = [
            ('login', 'POST', '/api/pilot/login', {'cookie': ''}),
            ('logout', 'POST', '/api/pilot/logout', {}),
            ('manual-reading', 'POST', '/api/pilot/readings', {}),
            ('delete', 'DELETE', '/api/pilot/sites/site-a/readings', {}),
        ]
        malformed = [b'{', b'[]', b'null', b'"text"', b'{}{}',
                     b'{"a":1,"a":2}', b'{"x":NaN}', b'\xff\xfe']
        for name, method, path, kwargs in routes:
            expected_error = 'Invalid request' if method == 'DELETE' else PILOT_BAD_JSON
            for raw in malformed:
                with self.subTest(route=name, raw=raw):
                    response = self.request(
                        method, path, raw=raw,
                        headers={'Content-Type': 'application/json'}, **kwargs)
                    self.assert_error(response, 400, error=expected_error,
                                      keys=JSON_ERROR_KEYS)
            with self.subTest(route=name, wrong_content_type=True):
                response = self.request(
                    method, path, raw=b'{}',
                    headers={'Content-Type': 'text/plain'}, **kwargs)
                self.assert_error(response, 400,
                                  error='Send a bounded JSON body',
                                  keys=JSON_ERROR_KEYS)
        # Empty bodies stay 400 for login and manual-reading; logout is
        # body-optional (covered above) and DELETE treats an empty body as
        # missing confirmation (422, covered above).
        for name, method, path, kwargs in (routes[0], routes[2]):
            with self.subTest(route=name, empty_body=True):
                response = self.request(
                    method, path, raw=b'',
                    headers={'Content-Type': 'application/json'}, **kwargs)
                self.assert_error(response, 400, error=PILOT_BAD_JSON,
                                  keys=JSON_ERROR_KEYS)
        self.assertEqual(self.request('GET', '/api/pilot/readings')[1]['count'], 1)

    def test_oversized_payloads_rejected(self):
        self.login()
        self.add_reading(site_id='site-a')
        big_json = b'{"pad":"' + b'a' * 32768 + b'"}'
        self.assertGreater(len(big_json), 32768)
        big_delete = b'{"confirm":"site-a","pad":"' + b'a' * 32768 + b'"}'
        for name, method, path, raw, kwargs in [
            ('login', 'POST', '/api/pilot/login', big_json, {'cookie': ''}),
            ('logout', 'POST', '/api/pilot/logout', b'{"pad":"' + b'a' * 32768 + b'"}', {}),
            ('manual-reading', 'POST', '/api/pilot/readings',
             b'{"pad":"' + b'a' * 32768 + b'"}', {}),
            ('delete', 'DELETE', '/api/pilot/sites/site-a/readings',
             big_delete, {}),
        ]:
            with self.subTest(route=name):
                response = self.request(
                    method, path, raw=raw,
                    headers={'Content-Type': 'application/json'}, **kwargs)
                expected_error = 'Invalid request' if method == 'DELETE' else PILOT_BAD_JSON
                self.assert_error(response, 400, error=expected_error,
                                  keys=JSON_ERROR_KEYS)
        # Declared oversized CSV (>1,000,000 bytes) is rejected without importing.
        response = self.post_csv(
            b'x', headers={'Content-Type': 'text/csv', 'Content-Length': '1000001'})
        self.assert_error(response, 400, error='CSV must be 1–1000000 bytes',
                          keys=JSON_ERROR_KEYS)
        # Actual >1,000,000-byte CSV body is drained (bounded) so a standard
        # Python HTTP client reads the 400 envelope instead of a BrokenPipeError
        # (A28 P1-2), and nothing is imported.
        response = self.post_csv(b'a' * 1_000_001)
        self.assert_error(response, 400, error='CSV must be 1–1000000 bytes',
                          keys=JSON_ERROR_KEYS)
        self.assertEqual(self.request('GET', '/api/pilot/readings')[1]['count'], 1)

    # ---- unknown routes and methods ----
    def test_unknown_routes_and_wrong_methods(self):
        self.login()
        for method, path, kwargs, error in [
            ('GET', '/api/pilot/unknown', {}, 'Not found'),
            ('GET', '/api/pilot/sites/anything/unknown', {}, 'Not found'),
            ('GET', '/api/pilot/sites/', {}, 'Not found'),
            ('GET', '/api/pilot/login', {}, 'Not found'),
            ('POST', '/api/pilot/unknown', {'body': {}}, 'Not found'),
            ('POST', '/api/pilot/sites', {'body': {}}, 'Not found'),
            ('DELETE', '/api/pilot/unknown', {}, 'Not found'),
            ('DELETE', '/api/pilot/readings', {}, 'Not found'),
            ('GET', '/api/pilot/readings/', {}, 'Reading not found'),
            ('GET', '/api/pilot/readings/import', {}, 'Reading not found'),
            ('GET', '/api/pilot/readings/x/y', {}, 'Reading not found'),
        ]:
            with self.subTest(method=method, path=path):
                self.assert_error(self.request(method, path, **kwargs), 404,
                                  error=error, keys=JSON_ERROR_KEYS)
        # Unauthenticated callers are rejected before route matching.
        for method, kwargs in [('GET', {}), ('POST', {'body': {}}), ('DELETE', {})]:
            with self.subTest(anonymous=method):
                self.assert_error(self.request(method, '/api/pilot/unknown',
                                               cookie='', **kwargs),
                                  401,
                                  error='Sign in with a pilot account to continue.',
                                  keys=JSON_ERROR_KEYS)

    def test_readiness_probe_contract(self):
        # A14 P1-9 readiness: public, Host-validated, read-only probe distinct
        # from liveness; success has no request_id field, 503 probe body has
        # status/checks + request_id but intentionally no error key.
        response = self.request('GET', '/api/ready', cookie='')
        payload = self.assert_json_success(response, 200,
                                           exact_keys={'service', 'status', 'mode', 'checks'})
        self.assertEqual(payload['service'], 'AtlasIQ')
        self.assertEqual(payload['status'], 'ready')
        self.assertEqual(payload['mode'], 'synthetic')
        self.assertEqual(payload['checks'], {'auth_store': 'ok',
                                            'pilot_store': 'ok', 'ledger': 'ok'})
        self.assertNotIn('Set-Cookie', response[2])
        self.assert_error(self.request('GET', '/api/ready', cookie='',
                                       headers={'Host': 'evil.test'}),
                          403, error='Host not allowed', keys=JSON_ERROR_KEYS)
        self.service.closing.set()
        try:
            status, not_ready, headers = self.request('GET', '/api/ready', cookie='')
        finally:
            self.service.closing.clear()
        self.assertEqual(status, 503)
        self.assertEqual(not_ready['status'], 'not_ready')
        self.assertEqual(not_ready['checks']['auth_store'], 'failed')
        self.assertEqual(not_ready['request_id'], headers['X-Request-ID'])
        self.assertNotIn('error', not_ready)

    def test_pilot_openapi_contract_covers_all_routes(self):
        # A28 P1-4: pilot API is published as its own OpenAPI 3.1 contract
        # beside the legacy typed-API document.
        path = Path(__file__).resolve().parents[1] / 'docs/api/pilot-openapi.json'
        doc = json.loads(path.read_text())
        self.assertTrue(doc['openapi'].startswith('3.1'))
        methods = {'get', 'post', 'put', 'patch', 'delete', 'options', 'head'}
        actual = {(method, route) for route, item in doc['paths'].items()
                  for method in item if method in methods}
        expected = {
            ('get', '/api/health'), ('get', '/api/ready'), ('get', '/api/pilot/csrf'),
            ('post', '/api/pilot/login'), ('post', '/api/pilot/logout'),
            ('get', '/api/pilot/session'), ('get', '/api/pilot/sites'),
            ('get', '/api/pilot/readings'), ('post', '/api/pilot/readings'),
            ('get', '/api/pilot/readings/{reading_id}'),
            ('post', '/api/pilot/readings/import'),
            ('get', '/api/pilot/sites/{site_id}/runway'),
            ('get', '/api/pilot/sites/{site_id}/export.csv'),
            ('get', '/api/pilot/export.csv'), ('get', '/api/pilot/audit'),
            ('delete', '/api/pilot/sites/{site_id}/readings'),
            ('get', '/api/pilot/feedback'), ('post', '/api/pilot/feedback'),
            ('get', '/api/pilot/feedback/summary'),
            ('post', '/api/pilot/feedback/status'),
            ('get', '/api/pilot/agents'),
            ('get', '/api/pilot/operator-summary'),
            ('get', '/api/pilot/corridors'), ('get', '/api/pilot/weather'),
            ('get', '/api/pilot/hazards'),
            ('get', '/api/pilot/invites'), ('post', '/api/pilot/invites'),
            ('post', '/api/pilot/invites/{invite_id}/resend'),
            ('post', '/api/pilot/invites/{invite_id}/revoke'),
            ('post', '/api/pilot/password-resets'),
            ('post', '/api/pilot/password-resets/consume'),
        }
        self.assertEqual(actual, expected)
        self.assertEqual(len([1 for m, _ in actual if m and _.startswith('/api/pilot/')]), 29)
        for route, item in doc['paths'].items():
            for method in methods & set(item):
                operation = item[method]
                self.assertTrue(operation.get('summary'), (method, route))
                self.assertTrue(operation.get('responses'), (method, route))
                for code, response in operation['responses'].items():
                    self.assertRegex(code, r'^[1-5][0-9][0-9]$')
                    self.assertTrue(response.get('description'), (method, route, code))
        # Body-optional logout and readiness-schema exception are documented.
        self.assertFalse(doc['paths']['/api/pilot/logout']['post']['requestBody']['required'])
        self.assertIn('request_id', doc['components']['schemas']['Ready']['properties'])
        self.assertNotIn('error', doc['components']['schemas']['Ready']['properties'])

    def test_unsupported_methods_return_json_405_known_501_unknown(self):
        # A608: known pilot routes return 405 + exact Allow; unknown routes
        # keep the generic 501 with no Allow header.
        self.login()
        cases = (
            ('/api/pilot/session', 405, 'GET'),
            ('/api/pilot/readings', 405, 'GET, POST'),
            ('/api/health', 405, 'GET'),
            ('/api/pilot/unknown', 501, None),
        )
        for method in ('PUT', 'PATCH', 'OPTIONS'):
            for path, expected_status, allow in cases:
                with self.subTest(method=method, path=path):
                    response = self.request(method, path)
                    self.assert_error(response, expected_status,
                                      error='Method not allowed',
                                      keys=JSON_ERROR_KEYS)
                    self.assertEqual(response[2].get('Allow'), allow)


if __name__ == '__main__':
    unittest.main()
