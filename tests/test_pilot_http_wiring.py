"""HTTP integration tests for P0-8/9 pilot auth, tenant-scoped fuel readings,
CSV ingestion, runway, exports and audit wiring in MiningService."""
import json
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

from corridor_lifeline import fuel_ingestion
from corridor_lifeline.mining_server import MiningService

TOKEN = 'x' * 32
PASSWORD_A = 'correct-horse-A1'
PASSWORD_B = 'correct-horse-B1'


def now_iso():
    return datetime.now(timezone.utc).isoformat()


class PilotHTTPTests(unittest.TestCase):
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

    # ---- helpers ----
    def request(self, path, body=None, extra=None, cookie=None, raw=None):
        headers = {'Origin': self.base, 'X-AtlasIQ-Token': self.service.csrf}
        if cookie is None:
            cookie = self.cookie
        if cookie:
            headers['Cookie'] = cookie
        data = None
        if raw is not None:
            data = raw
        elif body is not None:
            data = json.dumps(body).encode()
            headers['Content-Type'] = 'application/json'
        headers.update(extra or {})
        req = Request(self.base + path, data=data, headers=headers,
                      method='POST' if data is not None else 'GET')
        try:
            resp = urlopen(req, timeout=5)
        except HTTPError as exc:
            resp = exc
        raw_resp = resp.read()
        ctype = resp.headers.get('Content-Type') or ''
        if 'json' in ctype:
            return resp.status, json.loads(raw_resp), resp.headers
        return resp.status, raw_resp, resp.headers

    def pilot_login(self, email, password):
        status, payload, headers = self.request(
            '/api/pilot/login', {'email': email, 'password': password}, cookie='')
        self.cookie = headers['Set-Cookie'].split(';')[0]
        return status, payload, headers

    def login_a(self):
        status, payload, headers = self.pilot_login('a@example.com', PASSWORD_A)
        self.assertEqual(status, 200)
        return headers

    def login_b(self):
        status, payload, headers = self.pilot_login('b@example.com', PASSWORD_B)
        self.assertEqual(status, 200)
        return headers

    def shared_login(self):
        status, _, headers = self.request('/api/login', {'token': TOKEN}, cookie='')
        self.assertEqual(status, 200)
        return headers['Set-Cookie'].split(';')[0]

    @staticmethod
    def reading_body(site_id='site-a', measured_at=None, fuel_level_l=185000, **overrides):
        body = {
            'site_id': site_id,
            'measured_at': measured_at or now_iso(),
            'tank_capacity_l': 500000,
            'fuel_level_l': fuel_level_l,
            'burn_lph': 4200,
            'reserve_l': 50000,
        }
        body.update(overrides)
        return body

    @staticmethod
    def csv_text(rows):
        lines = [','.join(fuel_ingestion.TEMPLATE_HEADER)]
        lines.extend(','.join(str(v) for v in row) for row in rows)
        return ('\n'.join(lines) + '\n').encode('utf-8')

    def post_csv(self, raw, content_type='text/csv', extra=None, cookie=None):
        headers = {'Content-Type': content_type} if content_type else {}
        headers.update(extra or {})
        return self.request('/api/pilot/readings/import', raw=raw, extra=headers,
                            cookie=cookie)

    # ---- auth contract ----
    def test_storage_files_and_login_cookie_contract(self):
        for name in ('mining.sqlite3', 'auth.sqlite3', 'pilot.sqlite3'):
            self.assertTrue((Path(self.tmp.name) / name).is_file(), name)
        status, payload, headers = self.pilot_login('A@EXAMPLE.COM', PASSWORD_A)
        self.assertEqual(status, 200)
        self.assertEqual(payload['status'], 'authenticated')
        self.assertEqual(payload['principal'], {
            'user_id': self.user_a, 'tenant_id': self.tenant_a,
            'email': 'a@example.com', 'role': 'admin'})
        set_cookie = headers['Set-Cookie']
        self.assertTrue(set_cookie.startswith('atlasiq_pilot_session='))
        self.assertGreater(len(set_cookie.split(';')[0].split('=', 1)[1]), 16)
        self.assertIn('HttpOnly', set_cookie)
        self.assertIn('SameSite=Strict', set_cookie)
        # Root scope lets legacy routes fail closed when a pilot cookie is present.
        self.assertIn('Path=/;', set_cookie)
        self.assertIn('Max-Age=43200', set_cookie)
        self.assertNotIn('Secure', set_cookie)

        # session endpoint with/without/invalid cookie
        status, payload, _ = self.request('/api/pilot/session')
        self.assertEqual(status, 200)
        self.assertEqual(payload['principal']['tenant_id'], self.tenant_a)
        self.assertEqual(self.request('/api/pilot/session', cookie='')[0], 401)
        self.assertEqual(self.request('/api/pilot/session',
                                      cookie='atlasiq_pilot_session=bogus')[0], 401)

        # missing fields -> 400; wrong password / unknown email -> generic 401
        self.assertEqual(self.request('/api/pilot/login', {'email': 'a@example.com'},
                                      cookie='')[0], 400)
        self.assertEqual(self.request('/api/pilot/login', {'password': PASSWORD_A},
                                      cookie='')[0], 400)
        s1, wrong, _ = self.request('/api/pilot/login',
                                    {'email': 'a@example.com', 'password': 'wrong-password-1'},
                                    cookie='')
        s2, unknown, _ = self.request('/api/pilot/login',
                                      {'email': 'nobody@example.com', 'password': PASSWORD_A},
                                      cookie='')
        self.assertEqual(s1, 401)
        self.assertEqual(s2, 401)
        self.assertEqual(wrong['error'], unknown['error'])
        self.assertEqual(set(wrong), {'error', 'request_id'})
        self.assertEqual(set(unknown), {'error', 'request_id'})
        self.assertNotEqual(wrong['request_id'], unknown['request_id'])
        self.assertNotIn('Set-Cookie', _)

    def test_logout_clears_cookie_and_revokes_session(self):
        self.login_a()
        token_cookie = self.cookie
        self.assertEqual(self.request('/api/pilot/session')[0], 200)
        status, payload, headers = self.request('/api/pilot/logout', {})
        self.assertEqual(status, 200)
        self.assertIn('atlasiq_pilot_session=;', headers['Set-Cookie'])
        self.assertIn('Max-Age=0', headers['Set-Cookie'])
        # old cookie no longer resolves
        self.assertEqual(self.request('/api/pilot/session', cookie=token_cookie)[0], 401)
        self.assertEqual(self.request('/api/pilot/sites', cookie=token_cookie)[0], 401)

    def test_route_level_lockout_after_five_wrong_passwords(self):
        for _ in range(5):
            status, payload, _ = self.request(
                '/api/pilot/login',
                {'email': 'a@example.com', 'password': 'wrong-password-1'}, cookie='')
            self.assertEqual(status, 401)
            self.assertEqual(payload['error'], 'Invalid email or password')
        status, payload, _ = self.request(
            '/api/pilot/login', {'email': 'a@example.com', 'password': PASSWORD_A}, cookie='')
        # Generic 401 is retained for locked accounts (no lockout enumeration).
        self.assertEqual(status, 401)
        self.assertEqual({k: v for k, v in payload.items() if k != 'request_id'}, {'error': 'Invalid email or password'})
        self.assertEqual(self.service.auth.audit_for_tenant(self.tenant_a)[0]['event'],
                         'login_locked')

    def test_secure_cookie_flag_only_when_public_origin_is_https(self):
        self.assertNotIn('Secure', self.service.pilot_cookie('tok'))
        self.service.public_origin = 'https://pilot.example.test'
        secure_cookie = self.service.pilot_cookie('tok')
        self.assertIn('Secure', secure_cookie)
        self.assertIn('HttpOnly', secure_cookie)
        self.assertIn('SameSite=Strict', secure_cookie)
        status, payload, headers = self.request(
            '/api/pilot/login', {'email': 'a@example.com', 'password': PASSWORD_A},
            cookie='', extra={'Host': 'pilot.example.test',
                              'Origin': 'https://pilot.example.test'})
        self.assertEqual(status, 200)
        self.assertIn('Secure', headers['Set-Cookie'])

    # ---- manual readings + runway ----
    def test_manual_reading_actor_from_session_and_runway(self):
        self.login_a()
        now = datetime.now(timezone.utc)
        older_at = (now - timedelta(hours=2)).isoformat()
        newer_at = (now - timedelta(hours=1)).isoformat()
        status, payload, _ = self.request('/api/pilot/readings', self.reading_body(
            measured_at=older_at,
            actor='spoofed@evil.test', tenant_id=self.tenant_b))
        self.assertEqual(status, 201)
        reading, audit = payload['reading'], payload['audit']
        self.assertEqual(reading['tenant_id'], self.tenant_a)
        self.assertEqual(reading['actor'], 'a@example.com')
        self.assertEqual(reading['source'], 'manual')
        self.assertEqual(reading['site_id'], 'site-a')
        self.assertEqual(reading['measured_at'], older_at)
        self.assertTrue(reading['id'].startswith('rd_'))
        self.assertIn('imported_at', reading)
        self.assertEqual(reading['runway']['hours_to_reserve'], 32.14)
        self.assertEqual(reading['runway']['hours_to_empty'], 44.05)
        self.assertFalse(reading['runway']['already_below_reserve'])
        for field in ('site_id', 'actor', 'source', 'imported_at', 'measured_at',
                      'fuel_level_l', 'burn_lph', 'reserve_l', 'reading_id'):
            self.assertIn(field, audit)
        self.assertEqual(audit['actor'], 'a@example.com')
        self.assertEqual(audit['source'], 'manual')
        self.assertEqual(audit['reading_id'], reading['id'])
        self.assertEqual(audit['fuel_level_l'], 185000.0)

        # newer reading with optional confirmed delivery
        status, newer, _ = self.request('/api/pilot/readings', self.reading_body(
            measured_at=newer_at, fuel_level_l=160000,
            next_delivery_at=(now + timedelta(hours=20)).isoformat(),
            next_delivery_l=120000, delivery_confirmed=True))
        self.assertEqual(status, 201)
        self.assertEqual(newer['reading']['tenant_id'], self.tenant_a)
        self.assertIn('hours_to_reserve_with_confirmed_delivery',
                      newer['reading']['runway'])
        # older reading posted afterwards must not become the latest
        old = self.reading_body(measured_at='2020-01-01T00:00:00+00:00', fuel_level_l=60000)
        self.assertEqual(self.request('/api/pilot/readings', old)[0], 201)

        status, runway, _ = self.request('/api/pilot/sites/site-a/runway')
        self.assertEqual(status, 200)
        for field in ('site_id', 'tenant_id', 'reading_id', 'measured_at',
                      'imported_at', 'measured_by', 'source', 'stale', 'as_of', 'runway'):
            self.assertIn(field, runway)
        self.assertEqual(runway['site_id'], 'site-a')
        self.assertEqual(runway['tenant_id'], self.tenant_a)
        self.assertEqual(runway['reading_id'], newer['reading']['id'])
        self.assertEqual(runway['measured_at'], newer_at)
        self.assertEqual(runway['measured_by'], 'a@example.com')
        self.assertEqual(runway['source'], 'manual')
        self.assertFalse(runway['stale'])
        for key in ('hours_to_reserve', 'hours_to_empty', 'already_below_reserve',
                    'assumptions', 'hours_to_reserve_with_confirmed_delivery'):
            self.assertIn(key, runway['runway'])

        # fresh reading is not stale
        status, fresh, _ = self.request('/api/pilot/readings',
                                        self.reading_body(site_id='fresh-site'))
        self.assertEqual(status, 201)
        status, runway_fresh, _ = self.request('/api/pilot/sites/fresh-site/runway')
        self.assertEqual(status, 200)
        self.assertFalse(runway_fresh['stale'])
        self.assertEqual(runway_fresh['reading_id'], fresh['reading']['id'])
        # an old latest reading is flagged stale
        status, stale_read, _ = self.request('/api/pilot/readings', self.reading_body(
            site_id='stale-site', measured_at='2020-01-01T00:00:00+00:00'))
        self.assertEqual(status, 201)
        status, runway_stale, _ = self.request('/api/pilot/sites/stale-site/runway')
        self.assertEqual(status, 200)
        self.assertTrue(runway_stale['stale'])
        self.assertEqual(runway_stale['reading_id'], stale_read['reading']['id'])
        # unknown site -> 404
        status, missing, _ = self.request('/api/pilot/sites/never-seen/runway')
        self.assertEqual(status, 404)
        self.assertEqual(missing.get('error'), 'No ingested readings for this site')

    def test_manual_reading_validation_errors(self):
        self.login_a()
        bad_bodies = [
            {},
            {'site_id': 'site-a'},
            self.reading_body(measured_at='not-a-date'),
            self.reading_body(measured_at='2026-12-18T06:00:00'),  # no timezone
            self.reading_body(fuel_level_l=-5),
            self.reading_body(burn_lph=0),
            self.reading_body(fuel_level_l=600000),  # above capacity
            self.reading_body(reserve_l=600000),
            self.reading_body(next_delivery_at='2026-12-19T00:00:00+00:00'),
        ]
        for body in bad_bodies:
            status, payload, _ = self.request('/api/pilot/readings', body)
            self.assertEqual(status, 422, body)
            self.assertEqual(payload['error'], 'Reading validation failed')
            self.assertTrue(payload['errors'])
        status, items, _ = self.request('/api/pilot/readings')
        self.assertEqual(status, 200)
        self.assertEqual(items['count'], 0)
        # non-object JSON -> 400
        self.assertEqual(self.request('/api/pilot/readings', [1, 2])[0], 400)

    # ---- CSV import ----
    def test_csv_import_auth_content_type_and_errors(self):
        csv_valid = self.csv_text([
            ['site-a', '2026-12-18T06:00:00+08:00', 500000, 185000, 4200, 50000,
             '2026-12-19T14:00:00+08:00', 120000, 'yes'],
            ['site-b', '2026-12-18T07:00:00+08:00', 500000, 100000, 3000, 40000, '', '', ''],
        ])
        # unauthenticated -> 401
        self.assertEqual(self.post_csv(csv_valid, cookie='')[0], 401)
        self.login_a()
        # missing CSRF / Origin -> 403
        self.assertEqual(self.post_csv(csv_valid, extra={'X-AtlasIQ-Token': ''})[0], 403)
        self.assertEqual(self.post_csv(csv_valid, extra={'Origin': 'https://evil.test'})[0], 403)
        # wrong content type -> 400
        self.assertEqual(self.post_csv(csv_valid, content_type='application/json')[0], 400)
        self.assertEqual(self.post_csv(csv_valid, content_type='text/plain')[0], 400)
        # invalid utf-8 -> 400
        self.assertEqual(self.post_csv(b'\xff\xfe\x00bad', content_type='text/csv')[0], 400)

        status, payload, _ = self.post_csv(csv_valid)
        self.assertEqual(status, 201)
        self.assertEqual(payload['imported'], 2)
        self.assertEqual(payload['sites'], ['site-a', 'site-b'])
        self.assertEqual(payload['row_errors'], [])
        self.assertEqual(len(payload['readings']), 2)
        for reading in payload['readings']:
            self.assertEqual(reading['tenant_id'], self.tenant_a)
            self.assertEqual(reading['actor'], 'a@example.com')
            self.assertEqual(reading['source'], 'csv_import')

        # one bad row -> 422 and NOTHING stored
        csv_bad = self.csv_text([
            ['site-c', '2026-12-18T06:00:00+08:00', 500000, 185000, 4200, 50000, '', '', ''],
            ['site-c', '2026-12-18T07:00:00+08:00', 500000, 999999, 4200, 50000, '', '', ''],
        ])
        status, payload, _ = self.post_csv(csv_bad)
        self.assertEqual(status, 422)
        self.assertEqual(payload['error'], 'CSV contains row errors; no rows imported')
        self.assertEqual(payload['imported'], 0)
        self.assertEqual(payload['row_errors'][0]['row'], 3)
        self.assertTrue(payload['row_errors'][0]['errors'])
        status, items, _ = self.request('/api/pilot/readings?site_id=site-c')
        self.assertEqual(status, 200)
        self.assertEqual(items['count'], 0)
        status, sites, _ = self.request('/api/pilot/sites')
        self.assertEqual({s['site_id'] for s in sites['items']}, {'site-a', 'site-b'})

    # ---- tenant isolation ----
    def test_cross_tenant_isolation_and_tampering(self):
        # Tenant B first: same site_id "site-a" + unique site
        self.login_b()
        status, b_same, _ = self.request('/api/pilot/readings', self.reading_body(
            site_id='site-a', measured_at='2026-12-18T10:00:00+08:00', fuel_level_l=220000))
        self.assertEqual(status, 201)
        status, b_only, _ = self.request('/api/pilot/readings', self.reading_body(
            site_id='site-b-only', fuel_level_l=210000))
        self.assertEqual(status, 201)
        b_cookie = self.cookie

        # Tenant A: same site "site-a" (different level) + unique site
        self.login_a()
        status, a_same, _ = self.request('/api/pilot/readings', self.reading_body(
            site_id='site-a', measured_at='2026-12-18T10:00:00+08:00', fuel_level_l=150000))
        self.assertEqual(status, 201)
        status, a_only, _ = self.request('/api/pilot/readings', self.reading_body(
            site_id='site-a-only', fuel_level_l=140000,
            tenant_id=self.tenant_b))  # tampered tenant_id ignored
        self.assertEqual(status, 201)
        self.assertEqual(a_only['reading']['tenant_id'], self.tenant_a)
        a_cookie = self.cookie

        # lists and sites are owned-only
        status, a_sites, _ = self.request('/api/pilot/sites')
        self.assertEqual(status, 200)
        self.assertEqual([s['site_id'] for s in a_sites['items']],
                         ['site-a', 'site-a-only'])
        self.assertEqual(a_sites['count'], 2)
        for entry in a_sites['items']:
            self.assertEqual(set(entry), {'site_id', 'reading_count',
                                          'latest_measured_at', 'latest_imported_at'})
        self.assertEqual(a_sites['items'][0]['reading_count'], 1)

        # tampered tenant_id query param does not cross
        status, a_list, _ = self.request(
            f'/api/pilot/readings?tenant_id={self.tenant_b}')
        self.assertEqual(status, 200)
        self.assertEqual({r['id'] for r in a_list['items']},
                         {a_same['reading']['id'], a_only['reading']['id']})
        self.assertEqual(a_list['count'], 2)

        # A requesting B's reading id -> 404 + tenant_access_denied in A auth_audit
        status, payload, _ = self.request(f"/api/pilot/readings/{b_only['reading']['id']}")
        self.assertEqual(status, 404)
        self.assertEqual(payload.get('error'), 'Reading not found')
        status, audit_a, _ = self.request('/api/pilot/audit')
        self.assertEqual(status, 200)
        self.assertIn('tenant_access_denied',
                      [entry['event'] for entry in audit_a['auth_entries']])
        for entry in audit_a['auth_entries']:
            self.assertEqual(entry['tenant_id'], self.tenant_a)
        # A's audit items never include B's reading, actor or foreign tenant id
        audit_blob = json.dumps(audit_a)
        self.assertNotIn(b_only['reading']['id'], audit_blob)
        self.assertNotIn('b@example.com', audit_blob)
        self.assertNotIn(self.tenant_b, audit_blob)
        denied = [e for e in audit_a['auth_entries'] if e['event'] == 'tenant_access_denied']
        self.assertEqual(denied[0]['detail'], 'tenant_scope_mismatch')

        # A requesting B-only runway/export -> 404
        status, payload, _ = self.request('/api/pilot/sites/site-b-only/runway')
        self.assertEqual(status, 404)
        self.assertEqual(payload.get('error'), 'No ingested readings for this site')
        status, payload, _ = self.request('/api/pilot/sites/site-b-only/export.csv')
        self.assertEqual(status, 404)
        # A export all never contains B data
        status, raw_csv, _ = self.request('/api/pilot/export.csv')
        self.assertEqual(status, 200)
        text = raw_csv.decode('utf-8')
        self.assertNotIn('site-b-only', text)
        readings, errors = fuel_ingestion.parse_csv(text)
        self.assertEqual(errors, [])
        self.assertEqual({r['site_id'] for r in readings}, {'site-a', 'site-a-only'})
        self.assertEqual({r['fuel_level_l'] for r in readings}, {150000.0, 140000.0})
        self.assertNotIn(b_only['reading']['id'], text)

        # same site_id returns each tenant's own latest runway
        status, a_runway, _ = self.request('/api/pilot/sites/site-a/runway')
        self.assertEqual(status, 200)
        self.assertEqual(a_runway['tenant_id'], self.tenant_a)
        self.assertEqual(a_runway['reading_id'], a_same['reading']['id'])
        self.assertEqual(a_runway['runway']['hours_to_reserve'],
                         round((150000 - 50000) / 4200, 2))
        status, b_runway, _ = self.request(
            '/api/pilot/sites/site-a/runway', cookie=b_cookie)
        self.assertEqual(status, 200)
        self.assertEqual(b_runway['tenant_id'], self.tenant_b)
        self.assertEqual(b_runway['reading_id'], b_same['reading']['id'])
        self.assertEqual(b_runway['runway']['hours_to_reserve'],
                         round((220000 - 50000) / 4200, 2))

        # B list/sites/export/audit isolated from A
        status, b_list, _ = self.request('/api/pilot/readings', cookie=b_cookie)
        self.assertEqual({r['id'] for r in b_list['items']},
                         {b_same['reading']['id'], b_only['reading']['id']})
        status, b_sites, _ = self.request('/api/pilot/sites', cookie=b_cookie)
        self.assertEqual([s['site_id'] for s in b_sites['items']],
                         ['site-a', 'site-b-only'])
        status, b_csv, _ = self.request('/api/pilot/export.csv', cookie=b_cookie)
        self.assertEqual(status, 200)
        b_text = b_csv.decode('utf-8')
        self.assertNotIn('site-a-only', b_text)
        self.assertNotIn(a_same['reading']['id'], b_text)
        b_readings, b_errors = fuel_ingestion.parse_csv(b_text)
        self.assertEqual(b_errors, [])
        self.assertEqual({r['site_id'] for r in b_readings}, {'site-a', 'site-b-only'})
        self.assertEqual({r['fuel_level_l'] for r in b_readings}, {220000.0, 210000.0})
        status, b_audit, _ = self.request('/api/pilot/audit', cookie=b_cookie)
        self.assertEqual(status, 200)
        b_audit_blob = json.dumps(b_audit)
        self.assertNotIn('a@example.com', b_audit_blob)
        self.assertNotIn(a_same['reading']['id'], b_audit_blob)
        for item in b_audit['items']:
            self.assertEqual(item['tenant_id'], self.tenant_b)

    # ---- exports + audit ----
    def test_exports_csv_roundtrip_and_audit_trail(self):
        self.login_a()
        # no readings yet -> all-tenant export 404
        self.assertEqual(self.request('/api/pilot/export.csv')[0], 404)
        status, manual, _ = self.request('/api/pilot/readings', self.reading_body(
            site_id='site-a', measured_at='2026-12-18T06:00:00+08:00'))
        self.assertEqual(status, 201)
        csv_body = self.csv_text([
            ['site-a', '2026-12-18T07:00:00+08:00', 500000, 180000, 4200, 50000, '', '', ''],
            ['paddock 1!', '2026-12-18T08:00:00+08:00', 500000, 90000, 3600, 40000, '', '', ''],
        ])
        status, imported, _ = self.post_csv(csv_body)
        self.assertEqual(status, 201)
        self.assertEqual(imported['imported'], 2)

        # single-site export
        status, raw_csv, headers = self.request('/api/pilot/sites/site-a/export.csv')
        self.assertEqual(status, 200)
        self.assertIn('text/csv', headers['Content-Type'])
        self.assertIn('attachment', headers['Content-Disposition'])
        self.assertIn('atlasiq-site-a-readings.csv', headers['Content-Disposition'])
        parsed, errors = fuel_ingestion.parse_csv(raw_csv.decode('utf-8'))
        self.assertEqual(errors, [])
        self.assertEqual(len(parsed), 2)
        self.assertEqual([r['measured_at'] for r in parsed],
                         ['2026-12-18T06:00:00+08:00', '2026-12-18T07:00:00+08:00'])
        self.assertEqual([r['fuel_level_l'] for r in parsed], [185000.0, 180000.0])

        # unsafe site name is sanitised in filename, still resolvable via URL quoting
        status, raw_csv, headers = self.request(
            f"/api/pilot/sites/{quote('paddock 1!')}/export.csv")
        self.assertEqual(status, 200)
        self.assertIn('atlasiq-paddock-1-readings.csv', headers['Content-Disposition'])
        parsed, errors = fuel_ingestion.parse_csv(raw_csv.decode('utf-8'))
        self.assertEqual(errors, [])
        self.assertEqual([r['site_id'] for r in parsed], ['paddock 1!'])

        # unknown site export -> 404
        self.assertEqual(self.request('/api/pilot/sites/nope/export.csv')[0], 404)

        # all-tenant export
        status, raw_csv, headers = self.request('/api/pilot/export.csv')
        self.assertEqual(status, 200)
        self.assertIn('atlasiq-all-sites-readings.csv', headers['Content-Disposition'])
        parsed, errors = fuel_ingestion.parse_csv(raw_csv.decode('utf-8'))
        self.assertEqual(errors, [])
        self.assertEqual(len(parsed), 3)

        # audit trail
        status, audit, headers = self.request('/api/pilot/audit')
        self.assertEqual(status, 200)
        items = audit['items']
        actions = [item['action'] for item in items]
        for expected in ('reading_manual', 'reading_csv_import',
                         'data_export', 'data_export_all'):
            self.assertIn(expected, actions)
        for item in items:
            self.assertEqual(set(item), {'id', 'at', 'tenant_id', 'actor',
                                         'action', 'entity_id', 'detail'})
            self.assertEqual(item['tenant_id'], self.tenant_a)
        self.assertEqual([i['id'] for i in items], sorted((i['id'] for i in items), reverse=True))
        export_items = [i for i in items if i['action'] == 'data_export']
        export_by_site = {i['entity_id']: i for i in export_items}
        self.assertEqual(set(export_by_site), {'site-a', 'paddock 1!'})
        self.assertEqual(export_by_site['site-a']['detail']['row_count'], 2)
        self.assertEqual(export_by_site['paddock 1!']['detail']['row_count'], 1)
        export_all = next(i for i in items if i['action'] == 'data_export_all')
        self.assertEqual(export_all['detail']['row_count'], 3)
        self.assertIsInstance(audit['auth_entries'], list)
        self.assertTrue(audit['auth_entries'])
        self.assertEqual(audit['auth_entries'][0]['event'], 'login_succeeded')

        # secrets never appear in audit JSON
        status, login_payload, login_headers = self.pilot_login('a@example.com', PASSWORD_A)
        self.assertEqual(status, 200)
        session_token = login_headers['Set-Cookie'].split(';')[0].split('=', 1)[1]
        status, audit, _ = self.request('/api/pilot/audit')
        blob = json.dumps(audit)
        self.assertNotIn(PASSWORD_A, blob)
        self.assertNotIn(session_token, blob)
        self.assertNotIn('pbkdf2', blob)

    # ---- listings/limits ----
    def test_sites_list_readings_and_limit_validation(self):
        self.login_a()
        for site, at in [('site-a', '2026-12-18T06:00:00+08:00'),
                         ('site-a', '2026-12-18T08:00:00+08:00'),
                         ('site-b', '2026-12-18T07:00:00+08:00')]:
            self.assertEqual(self.request('/api/pilot/readings',
                                          self.reading_body(site_id=site, measured_at=at))[0], 201)
        status, payload, _ = self.request('/api/pilot/readings')
        self.assertEqual(status, 200)
        self.assertEqual(payload['count'], 3)
        self.assertEqual([r['measured_at'] for r in payload['items']],
                         ['2026-12-18T08:00:00+08:00', '2026-12-18T07:00:00+08:00',
                          '2026-12-18T06:00:00+08:00'])
        status, payload, _ = self.request('/api/pilot/readings?site_id=site-a&limit=1')
        self.assertEqual(status, 200)
        self.assertEqual(payload['count'], 1)
        self.assertEqual(payload['items'][0]['measured_at'], '2026-12-18T08:00:00+08:00')
        for bad in ('0', '-1', '501', 'abc', '1.5'):
            status, payload, _ = self.request(f'/api/pilot/readings?limit={bad}')
            self.assertEqual(status, 422, bad)
        # unknown reading id -> 404
        status, payload, _ = self.request('/api/pilot/readings/rd_doesnotexist')
        self.assertEqual(status, 404)
        self.assertEqual(payload.get('error'), 'Reading not found')

    # ---- shared-token boundaries ----
    def test_shared_token_and_pilot_session_boundaries(self):
        self.login_a()
        pilot_cookie = self.cookie
        status, created, _ = self.request('/api/pilot/readings',
                                          self.reading_body(site_id='pilot-secret-site'))
        self.assertEqual(status, 201)
        pilot_reading_id = created['reading']['id']

        # pilot cookie alone cannot access shared-token mining routes
        for path in ('/api/mining/history', '/api/mining/demo', '/api/mining/jobs'):
            self.assertEqual(self.request(path)[0], 401, path)
        self.assertEqual(self.request('/api/pilot/readings', self.reading_body(),
                                      cookie='')[0], 401)
        status, _, _ = self.request('/api/mining/approval', {
            'assessment_id': 'x', 'option_id': 'alternative', 'decision': 'approved',
            'reviewer': 'A', 'reason': 'A'})
        self.assertEqual(status, 401)

        # shared-token session cannot access pilot routes
        shared_cookie = self.shared_login()
        self.assertIn('atlasiq_session=', shared_cookie)
        self.assertEqual(self.request('/api/pilot/session', cookie=shared_cookie)[0], 401)
        self.assertEqual(self.request('/api/pilot/sites', cookie=shared_cookie)[0], 401)
        self.assertEqual(self.request('/api/pilot/audit', cookie=shared_cookie)[0], 401)
        self.assertEqual(self.request('/api/pilot/readings',
                                      self.reading_body(), cookie=shared_cookie)[0], 401)

        # shared-token flow still works
        self.cookie = shared_cookie
        status, demo, _ = self.request('/api/mining/demo')
        self.assertEqual(status, 200)
        status, history, _ = self.request('/api/mining/history')
        self.assertEqual(status, 200)
        history_blob = json.dumps(history)
        self.assertNotIn(pilot_reading_id, history_blob)
        self.assertNotIn('pilot-secret-site', history_blob)
        self.assertEqual(history['approvals'], [])
        status, approval, _ = self.request('/api/mining/approval', {
            'assessment_id': demo['assessment_id'], 'option_id': 'alternative',
            'decision': 'approved', 'reviewer': 'Tester', 'reason': 'Synthetic demo only'})
        self.assertEqual(status, 201)
        self.assertEqual(approval['execution_status'], 'not_executed')
        self.assertEqual(self.request('/api/mining/calculate', {'inputs': []})[0], 400)
        # shared login with wrong token still rejected
        self.assertEqual(self.request('/api/login', {'token': 'wrong'}, cookie='')[0], 401)
        # pilot cookie alone still works on pilot routes while shared cookie does not
        self.assertEqual(self.request('/api/pilot/sites', cookie=pilot_cookie)[0], 200)

    def test_mixed_timezone_readings_order_by_utc_instant(self):
        self.login_a()
        # 05:00 UTC is newer than 10:00+08:00 (= 02:00 UTC) despite sorting lower as text.
        status, newer, _ = self.request('/api/pilot/readings', self.reading_body(
            site_id='tz-site', measured_at='2026-12-18T05:00:00+00:00', fuel_level_l=200000))
        self.assertEqual(status, 201)
        status, older, _ = self.request('/api/pilot/readings', self.reading_body(
            site_id='tz-site', measured_at='2026-12-18T10:00:00+08:00', fuel_level_l=150000))
        self.assertEqual(status, 201)
        status, runway, _ = self.request('/api/pilot/sites/tz-site/runway')
        self.assertEqual(status, 200)
        self.assertEqual(runway['reading_id'], newer['reading']['id'])
        self.assertEqual(runway['runway']['hours_to_reserve'], 35.71)
        status, listed, _ = self.request('/api/pilot/readings?site_id=tz-site')
        self.assertEqual([r['id'] for r in listed['items']],
                         [newer['reading']['id'], older['reading']['id']])
        status, sites, _ = self.request('/api/pilot/sites')
        tz_site = next(s for s in sites['items'] if s['site_id'] == 'tz-site')
        self.assertEqual(tz_site['latest_measured_at'], '2026-12-18T05:00:00+00:00')
        status, raw_csv, _ = self.request('/api/pilot/sites/tz-site/export.csv')
        parsed, errors = fuel_ingestion.parse_csv(raw_csv.decode('utf-8'))
        self.assertEqual(errors, [])
        self.assertEqual([r['measured_at'] for r in parsed],
                         ['2026-12-18T10:00:00+08:00', '2026-12-18T05:00:00+00:00'])

    def test_oversized_csv_field_and_formula_site_ids_are_rejected_atomically(self):
        self.login_a()
        # A single field beyond Python's default csv field limit must return a
        # bounded 422 response, not crash the request handler.
        huge = 'x' * 140000
        csv_huge = (','.join(fuel_ingestion.TEMPLATE_HEADER) + '\n' +
                    f'{huge},2026-12-18T06:00:00+08:00,500000,185000,4200,50000,,,no\n').encode()
        status, payload, _ = self.post_csv(csv_huge)
        self.assertEqual(status, 422)
        self.assertEqual(payload['imported'], 0)
        self.assertEqual(payload['error'], 'CSV contains row errors; no rows imported')
        self.assertTrue(payload['row_errors'])
        self.assertIn('field too large', payload['row_errors'][0]['errors'][0])
        # Spreadsheet-formula-leading site_id is rejected during validation (export safety).
        csv_formula = self.csv_text([
            ['=HYPERLINK("http://evil.invalid")', '2026-12-18T06:00:00+08:00', 500000, 185000, 4200, 50000, '', '', ''],
        ])
        status, payload, _ = self.post_csv(csv_formula)
        self.assertEqual(status, 422)
        self.assertEqual(payload['imported'], 0)
        self.assertTrue(any('site_id' in msg for err in payload['row_errors'] for msg in err['errors']))
        status, listed, _ = self.request('/api/pilot/readings')
        self.assertEqual(listed['count'], 0)

    def test_pilot_cookie_cannot_access_typed_demo_routes(self):
        self.login_a()
        for path in ('/api/v1/sites', '/api/v1/operations/network', '/api/v1/health/ready'):
            self.assertEqual(self.request(path, cookie=self.cookie)[0], 401, path)


if __name__ == '__main__':
    unittest.main()
