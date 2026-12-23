"""HTTP integration tests for P0-8/9 pilot auth, tenant-scoped fuel readings,
CSV ingestion, runway, exports and audit wiring in MiningService."""
import json
import csv
import sqlite3
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

from corridor_lifeline import fuel_ingestion
from corridor_lifeline.mining_server import ASSETS, MiningService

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
    def request(self, path, body=None, extra=None, cookie=None, raw=None, method=None):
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
                      method=method or ('POST' if data is not None else 'GET'))
        try:
            resp = urlopen(req, timeout=5)
        except HTTPError as exc:
            resp = exc
        raw_resp = resp.read()
        ctype = resp.headers.get('Content-Type') or ''
        if 'json' in ctype:
            return resp.status, json.loads(raw_resp), resp.headers
        return resp.status, raw_resp, resp.headers

    def delete_site(self, site_id, body=None, extra=None, cookie=None, raw=None):
        path = '/api/pilot/sites/' + quote(site_id, safe='') + '/readings'
        if body is None and raw is None:
            body = {'confirm': site_id}
        return self.request(path, body=body, extra=extra, cookie=cookie,
                            raw=raw, method='DELETE')

    def pilot_login(self, email, password):
        status, payload, headers = self.request(
            '/api/pilot/login', {'email': email, 'password': password}, cookie='')
        self.assertEqual(status, 200, payload)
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
    def test_shipped_pilot_portal_and_assets_serve_without_demo_bootstrap(self):
        expected = (ASSETS / 'pilot.html').read_text().replace(
            '__MINING_TOKEN__', self.service.csrf).encode()
        for cookie in ('', 'atlasiq_pilot_session=invalid'):
            for route in ('/pilot', '/pilot/'):
                status, body, headers = self.request(route, cookie=cookie)
                self.assertEqual(status, 200)
                self.assertEqual(body, expected)
                self.assertIn(b'/assets/pilot.js', body)
                self.assertIn(b'/assets/pilot.css', body)
                self.assertNotIn(b'/assets/mining.js', body)
                self.assertNotIn(b'/assets/workspace.js', body)
                self.assertIn('no-store', headers['Cache-Control'])
                self.assertIn("default-src 'self'", headers['Content-Security-Policy'])
            for name, mime in (('pilot.js', 'text/javascript'), ('pilot.css', 'text/css')):
                status, body, headers = self.request('/assets/' + name, cookie=cookie)
                self.assertEqual(status, 200)
                self.assertEqual(body, (ASSETS / name).read_bytes())
                self.assertIn(mime, headers['Content-Type'])

    def test_public_pilot_portal_routes_are_explicit_and_substitute_csrf(self):
        # Isolate routing from the parallel UI build; exact shipped-asset checks
        # can additionally compare against ASSETS after the UI handoff.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'pilot.html').write_text('<meta name="csrf" content="__MINING_TOKEN__">')
            (root / 'pilot.js').write_text('/* isolated portal */')
            (root / 'pilot.css').write_text('/* isolated portal style */')
            (root / 'private.txt').write_text('must not be served')
            with patch('corridor_lifeline.mining_server.ASSETS', root):
                for cookie in ('', 'atlasiq_pilot_session=invalid'):
                    for route in ('/pilot', '/pilot/'):
                        status, body, headers = self.request(route, cookie=cookie)
                        self.assertEqual(status, 200)
                        self.assertIn('text/html', headers['Content-Type'])
                        self.assertIn(self.service.csrf.encode(), body)
                        self.assertNotIn(b'__MINING_TOKEN__', body)
                    for file, mime in (('pilot.js', 'text/javascript'),
                                       ('pilot.css', 'text/css')):
                        status, body, headers = self.request('/assets/' + file, cookie=cookie)
                        self.assertEqual(status, 200)
                        self.assertEqual(body, (root / file).read_bytes())
                        self.assertIn(mime, headers['Content-Type'])
                self.assertEqual(self.request('/assets/private.txt', cookie='')[0], 401)
                self.assertEqual(self.request('/pilot', cookie='',
                                              extra={'Host': 'evil.test'})[0], 403)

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
        self.assertEqual(status, 401)
        self.assertEqual(payload['error'], 'Invalid email or password')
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
        self.assertEqual({k: v for k, v in missing.items() if k != 'request_id'}, {'error': 'No ingested readings for this site'})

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
             '2026-12-20T14:00:00+08:00', 120000, 'yes'],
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
        self.assertEqual({k: v for k, v in payload.items() if k != 'request_id'}, {'error': 'Reading not found'})
        status, audit_a, _ = self.request('/api/pilot/audit')
        self.assertEqual(status, 200)
        self.assertIn('tenant_access_denied',
                      [entry['event'] for entry in audit_a['auth_entries']])
        for entry in audit_a['auth_entries']:
            self.assertEqual(entry['tenant_id'], self.tenant_a)
        # A's audit items never include B's reading or actor
        audit_blob = json.dumps(audit_a)
        self.assertNotIn(b_only['reading']['id'], audit_blob)
        self.assertNotIn('b@example.com', audit_blob)
        self.assertNotIn(self.tenant_b, audit_blob)

        # A requesting B-only runway/export -> 404
        status, payload, _ = self.request('/api/pilot/sites/site-b-only/runway')
        self.assertEqual(status, 404)
        self.assertEqual({k: v for k, v in payload.items() if k != 'request_id'}, {'error': 'No ingested readings for this site'})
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
        self.assertEqual({k: v for k, v in payload.items() if k != 'request_id'}, {'error': 'Reading not found'})
        # The HTTP URL/query boundary matches the core's 128-character site cap.
        site = 's' * 128
        self.assertEqual(self.request('/api/pilot/readings',
                                      self.reading_body(site_id=site))[0], 201)
        self.assertEqual(self.request(f'/api/pilot/sites/{site}/runway')[0], 200)
        self.assertEqual(self.request(f'/api/pilot/sites/{site}/export.csv')[0], 200)
        self.assertEqual(self.request(f'/api/pilot/readings?site_id={site}')[1]['count'], 1)

    # ---- shared-token boundaries ----
    def test_missing_and_foreign_ids_have_identical_visible_audit_effects(self):
        self.login_b()
        _, created, _ = self.request('/api/pilot/readings', self.reading_body())
        self.login_a()
        def denials():
            return [entry for entry in self.request('/api/pilot/audit')[1]['auth_entries']
                    if entry['event'] == 'tenant_access_denied']
        before = len(denials())
        foreign = self.request('/api/pilot/readings/' + created['reading']['id'])
        after_foreign = denials()
        missing = self.request('/api/pilot/readings/rd_' + '0' * 24)
        after_missing = denials()
        self.assertEqual(foreign[0], missing[0])
        self.assertEqual({k: v for k, v in foreign[1].items() if k != 'request_id'},
                         {k: v for k, v in missing[1].items() if k != 'request_id'})
        self.assertNotEqual(foreign[1]['request_id'], missing[1]['request_id'])
        self.assertEqual(foreign[0], 404)
        # A27 P2-5: foreign lookup keeps tenant_access_denied; benign missing
        # lookup no longer writes a cross-tenant denial audit row.
        self.assertEqual(len(after_foreign) - before, 1)
        self.assertEqual(len(after_missing), len(after_foreign))
        self.assertEqual(after_foreign[0]['detail'], 'tenant_scope_mismatch')

    def test_offset_seconds_and_microseconds_order_exactly_on_all_routes(self):
        self.login_a()
        for site, newer, older in (
            ('offset-seconds', '2026-12-18T05:00:00+00:00:01',
             '2026-12-18T02:00:00+00:00'),
            ('microseconds', '2026-12-18T05:00:00.000200Z',
             '2026-12-18T05:00:00.000100Z'),
        ):
            ids = []
            for at in (newer, older):
                status, body, _ = self.request('/api/pilot/readings',
                                               self.reading_body(site_id=site, measured_at=at))
                self.assertEqual(status, 201)
                ids.append(body['reading']['id'])
            self.assertEqual(self.request(f'/api/pilot/sites/{site}/runway')[1]['reading_id'],
                             ids[0])
            items = self.request('/api/pilot/readings?site_id=' + site)[1]['items']
            self.assertEqual([item['id'] for item in items], ids)
            sites = self.request('/api/pilot/sites')[1]['items']
            expected_at = datetime.fromisoformat(newer.replace('Z', '+00:00')).isoformat()
            self.assertEqual(next(item for item in sites if item['site_id'] == site)
                             ['latest_measured_at'], expected_at)
            exported = self.request(f'/api/pilot/sites/{site}/export.csv')[1]
            rows, errors = fuel_ingestion.parse_csv(exported.decode())
            self.assertEqual(errors, [])
            self.assertEqual([row['measured_at'] for row in rows],
                             [datetime.fromisoformat(at.replace('Z', '+00:00')).isoformat()
                              for at in (older, newer)])

    def test_future_observations_rejected_atomically_and_old_future_data_not_latest(self):
        self.login_a()
        future = '2099-01-01T00:00:00+00:00'
        status, _, _ = self.request('/api/pilot/readings',
                                    self.reading_body(measured_at=future))
        self.assertEqual(status, 422)
        raw = self.csv_text([
            ['present', now_iso(), 500000, 185000, 4200, 50000, '', '', ''],
            ['future', future, 500000, 185000, 4200, 50000, '', '', '']])
        status, body, _ = self.post_csv(raw)
        self.assertEqual(status, 422)
        self.assertEqual(body['imported'], 0)
        self.assertEqual(body['row_errors'][0]['row'], 3)
        self.assertEqual(self.request('/api/pilot/readings')[1]['count'], 0)
        # Simulate pre-policy persisted data; queries must not select it as latest.
        reading, errors = fuel_ingestion.validate_reading(
            self.service._normalise_manual_reading(self.reading_body(measured_at=future)))
        self.assertEqual(errors, [])
        self.service.pilot_store.insert_readings(self.tenant_a, [reading],
                                                 actor='a@example.com', source='manual')
        self.assertEqual(self.request('/api/pilot/sites/site-a/runway')[0], 404)
        self.assertIsNone(self.request('/api/pilot/sites')[1]['items'][0]['latest_measured_at'])
        status, present, _ = self.request('/api/pilot/readings', self.reading_body())
        self.assertEqual(status, 201)
        self.assertEqual(self.request('/api/pilot/sites/site-a/runway')[1]['reading_id'],
                         present['reading']['id'])
        # Tolerated small clock skew is explicitly non-fresh, not an all-clear.
        near_future = (datetime.now(timezone.utc) + timedelta(minutes=2)).isoformat()
        self.assertEqual(self.request('/api/pilot/readings',
                                      self.reading_body(site_id='clock-skew',
                                                        measured_at=near_future))[0], 201)
        runway = self.request('/api/pilot/sites/clock-skew/runway')[1]
        self.assertTrue(runway['stale'])
        self.assertTrue(runway['future_clock_skew'])

    def test_non_ascii_csrf_returns_controlled_forbidden(self):
        self.assertEqual(self.request('/api/pilot/login',
                                      {'email': 'a@example.com', 'password': PASSWORD_A},
                                      extra={'X-AtlasIQ-Token': 'é'})[0], 403)
        self.assertEqual(self.request('/api/pilot/login', {},
                                      extra={'X-AtlasIQ-Token': 'x' * 1000})[0], 403)

    def test_fail_closed_demo_routes_in_tokenless_and_mixed_cookie_modes(self):
        shared = self.shared_login()
        self.login_a()
        pilot = self.cookie
        paths = ('/office/', '/api/mining/demo', '/api/mining/history',
                 '/api/v1/operations/network', '/api/v1/sources/health',
                 '/api/v1/workflows/executions/fake/stream')
        for token in (TOKEN, ''):
            self.service.access_token = token
            for cookie in (pilot, pilot + '; ' + shared,
                           'atlasiq_pilot_session=invalid', 'atlasiq_pilot_session='):
                for path in paths:
                    self.assertEqual(self.request(path, cookie=cookie)[0], 401,
                                     (token, cookie, path))
                for path in ('/api/mining/calculate', '/api/v1/continuity/scenarios',
                             '/api/mining/jobs', '/api/login'):
                    self.assertEqual(self.request(path, {}, cookie=cookie)[0], 401)
        # Clearing the pilot identity is explicit; anonymous demo is separate.
        self.assertEqual(self.request('/api/mining/history', cookie='')[0], 200)
        self.assertEqual(self.request('/api/pilot/sites', cookie='')[0], 401)
        self.assertEqual(self.request('/api/pilot/sites', cookie=shared)[0], 401)

    def test_all_pilot_data_routes_reject_missing_or_demo_identity(self):
        shared = self.shared_login()
        paths = ('session', 'sites', 'readings', 'readings/rd_other',
                 'sites/foreign/runway', 'sites/foreign/export.csv', 'export.csv', 'audit')
        for cookie in ('', shared, 'atlasiq_pilot_session=invalid'):
            for suffix in paths:
                self.assertEqual(self.request('/api/pilot/' + suffix, cookie=cookie)[0], 401)
            self.assertEqual(self.request('/api/pilot/readings', self.reading_body(),
                                          cookie=cookie)[0], 401)
            self.assertEqual(self.post_csv(b'not,csv', cookie=cookie)[0], 401)

    def test_host_origin_csrf_and_malformed_bodies(self):
        credentials = {'email': 'a@example.com', 'password': PASSWORD_A}
        for extra in ({'Host': 'evil.test'}, {'Origin': 'https://evil.test'},
                      {'Origin': ''}, {'X-AtlasIQ-Token': ''}):
            status, _, headers = self.request('/api/pilot/login', credentials, extra=extra)
            self.assertEqual(status, 403)
            self.assertNotIn('Set-Cookie', headers)
        self.login_a()
        self.assertEqual(self.request('/api/pilot/sites', extra={'Host': 'evil.test'})[0], 403)
        for path in ('/api/pilot/logout', '/api/pilot/readings'):
            for extra in ({'Origin': ''}, {'X-AtlasIQ-Token': ''}):
                self.assertEqual(self.request(path, {}, extra=extra)[0], 403)
        self.assertEqual(self.request('/api/pilot/session')[0], 200)
        for raw in (b'{', b'[]', b'null', b'{"burn_lph":NaN}',
                    b'{"site_id":"a","site_id":"b"}', b'\xff',
                    b'{' + b'x' * 32768):
            self.assertEqual(self.request('/api/pilot/readings', raw=raw,
                                          extra={'Content-Type': 'application/json'})[0], 400)
        for overrides in ({'site_id': {}}, {'burn_lph': True}, {'fuel_level_l': []}):
            self.assertEqual(self.request('/api/pilot/readings',
                                          self.reading_body(**overrides))[0], 422)
        self.assertEqual(self.post_csv(b'x', extra={'Content-Length': '1000001'})[0], 400)
        self.assertEqual(self.request('/api/pilot/readings')[1]['count'], 0)

    def test_csv_parser_failures_are_atomic_and_gateway_catches_csv_error(self):
        self.login_a()
        valid = self.csv_text([
            ['site-a', now_iso(), 500000, 185000, 4200, 50000, '', '', '']])
        for raw in (b'"unterminated', valid + b'"unterminated',
                    valid + valid.split(b'\n', 1)[1],
                    (','.join(fuel_ingestion.TEMPLATE_HEADER) + ',site_id\n').encode(),
                    valid.split(b'\n', 1)[0] + b'\n' + b'x' * 200000):
            self.assertEqual(self.post_csv(raw)[0], 422)
            self.assertEqual(self.request('/api/pilot/readings')[1]['count'], 0)
        with patch('corridor_lifeline.mining_server.fuel_ingestion.parse_csv',
                   side_effect=csv.Error('synthetic malformed parser result')):
            self.assertEqual(self.post_csv(valid)[0], 400)
        self.assertEqual(self.request('/api/pilot/readings')[1]['count'], 0)

    def test_logout_storage_failure_is_not_reported_as_success(self):
        self.login_a()
        with patch.object(self.service.auth, 'revoke_session',
                          side_effect=sqlite3.OperationalError('synthetic unavailable')):
            status, _, headers = self.request('/api/pilot/logout', {})
        self.assertEqual(status, 503)
        self.assertNotIn('Set-Cookie', headers)
        self.assertEqual(self.request('/api/pilot/session')[0], 200)

    def test_csv_storage_failure_rolls_back_all_readings_and_audit(self):
        self.login_a()
        # Force row two to fail after row one and its audit were inserted.
        with self.service.pilot_store._lock:
            self.service.pilot_store._db.executescript(
                "CREATE TRIGGER synthetic_failure BEFORE INSERT ON pilot_readings "
                "WHEN NEW.site_id='fail-storage' BEGIN "
                "SELECT RAISE(ABORT, 'synthetic failure'); END;")
        raw = self.csv_text([
            ['valid-site', now_iso(), 500000, 185000, 4200, 50000, '', '', ''],
            ['fail-storage', now_iso(), 500000, 185000, 4200, 50000, '', '', '']])
        self.assertEqual(self.post_csv(raw)[0], 503)
        self.assertEqual(self.request('/api/pilot/readings')[1]['count'], 0)
        self.assertEqual(self.request('/api/pilot/audit')[1]['items'], [])

    def test_expired_session_rejected_and_concurrent_writes_isolated(self):
        self.login_a()
        cookie_a = self.cookie
        self.login_b()
        cookie_b = self.cookie
        def write(index):
            cookie = cookie_a if index % 2 == 0 else cookie_b
            return self.request('/api/pilot/readings',
                                self.reading_body(site_id=f'concurrent-{index}'),
                                cookie=cookie)[0]
        with ThreadPoolExecutor(max_workers=6) as pool:
            self.assertEqual(list(pool.map(write, range(12))), [201] * 12)
        for cookie, tenant in ((cookie_a, self.tenant_a), (cookie_b, self.tenant_b)):
            items = self.request('/api/pilot/readings', cookie=cookie)[1]['items']
            self.assertEqual(len(items), 6)
            self.assertEqual({item['tenant_id'] for item in items}, {tenant})
        original_now = self.service.auth._now
        with patch.object(self.service.auth, '_now', return_value=original_now() + 43201):
            self.assertEqual(self.request('/api/pilot/session', cookie=cookie_a)[0], 401)
            self.assertEqual(self.request('/api/pilot/readings', self.reading_body(),
                                          cookie=cookie_a)[0], 401)

    def test_latest_reading_uses_absolute_time_not_timezone_text_order(self):
        self.login_a()
        newer = self.reading_body(measured_at='2026-12-18T03:00:00+00:00')
        older = self.reading_body(measured_at='2026-12-18T10:00:00+08:00')
        self.assertEqual(self.request('/api/pilot/readings', newer)[0], 201)
        self.assertEqual(self.request('/api/pilot/readings', older)[0], 201)
        self.assertEqual(self.request('/api/pilot/sites/site-a/runway')[1]['measured_at'],
                         newer['measured_at'])
        self.assertEqual(self.request('/api/pilot/readings')[1]['items'][0]['measured_at'],
                         newer['measured_at'])
        self.assertEqual(self.request('/api/pilot/sites')[1]['items'][0]['latest_measured_at'],
                         newer['measured_at'])
        csv_bytes = self.request('/api/pilot/export.csv')[1]
        rows, errors = fuel_ingestion.parse_csv(csv_bytes.decode())
        self.assertEqual(errors, [])
        self.assertEqual([row['measured_at'] for row in rows],
                         [older['measured_at'], newer['measured_at']])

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

    # ---- tenant-scoped pilot data deletion ----
    def test_delete_site_readings_cascades_lists_runway_export_and_keeps_audit(self):
        self.login_a()
        ids = {}
        for site, at in [('site-a', '2026-12-18T06:00:00+08:00'),
                         ('site-a', '2026-12-18T07:00:00+08:00'),
                         ('site-b', '2026-12-18T08:00:00+08:00')]:
            status, payload, _ = self.request(
                '/api/pilot/readings',
                self.reading_body(site_id=site, measured_at=at))
            self.assertEqual(status, 201)
            ids.setdefault(site, []).append(payload['reading']['id'])
        self.assertEqual(self.request('/api/pilot/sites')[1]['count'], 2)
        # Body actor/tenant tampering is ignored; session identity wins.
        status, payload, _ = self.delete_site('site-a', body={
            'confirm': 'site-a', 'actor': 'spoofed@evil.test',
            'tenant_id': self.tenant_b})
        self.assertEqual(status, 200)
        self.assertEqual(payload, {'status': 'deleted', 'site_id': 'site-a',
                                   'deleted_count': 2})
        # Lists, sites, runway and exports no longer include the deleted site.
        status, readings, _ = self.request('/api/pilot/readings')
        self.assertEqual(status, 200)
        self.assertEqual([r['id'] for r in readings['items']], ids['site-b'])
        self.assertEqual(self.request('/api/pilot/readings?site_id=site-a')[1]['count'], 0)
        self.assertEqual([s['site_id'] for s in self.request('/api/pilot/sites')[1]['items']],
                         ['site-b'])
        self.assertEqual(self.request('/api/pilot/sites/site-a/runway')[0], 404)
        self.assertEqual(self.request('/api/pilot/sites/site-a/export.csv')[0], 404)
        status, csv_raw, _ = self.request('/api/pilot/export.csv')
        self.assertEqual(status, 200)
        exported, errors = fuel_ingestion.parse_csv(csv_raw.decode())
        self.assertEqual(errors, [])
        self.assertEqual([r['site_id'] for r in exported], ['site-b'])
        # Append-only audit keeps prior reading history and adds the deletion.
        status, audit, _ = self.request('/api/pilot/audit')
        self.assertEqual(status, 200)
        items = audit['items']
        self.assertIn(ids['site-a'][0], json.dumps(items))
        deletion = [i for i in items if i['action'] == 'data_deletion']
        self.assertEqual(len(deletion), 1)
        entry = deletion[0]
        self.assertEqual(entry['tenant_id'], self.tenant_a)
        self.assertEqual(entry['actor'], 'a@example.com')
        self.assertEqual(entry['entity_id'], 'site-a')
        self.assertEqual(entry['detail']['site_id'], 'site-a')
        self.assertEqual(entry['detail']['deleted_count'], 2)
        self.assertEqual(datetime.fromisoformat(entry['detail']['deleted_at']),
                         datetime.fromisoformat(entry['at']))
        self.assertEqual(
            len([i for i in items if i['action'] == 'reading_manual'
                 and i['entity_id'] == ids['site-b'][0]]), 1)
        # Second delete returns 404 (no false success) and adds no audit row.
        status, payload, _ = self.delete_site('site-a')
        self.assertEqual(status, 404)
        self.assertEqual({k: v for k, v in payload.items() if k != 'request_id'}, {'error': 'No ingested readings for this site'})
        after = self.request('/api/pilot/audit')[1]['items']
        self.assertEqual(after, items)

    def test_delete_requires_session_confirmation_and_same_origin(self):
        self.login_a()
        status, _, _ = self.request('/api/pilot/readings',
                                    self.reading_body(site_id='site-a'))
        self.assertEqual(status, 201)
        shared = self.shared_login()
        for cookie in ('', 'atlasiq_pilot_session=invalid', shared):
            status, _, _ = self.delete_site('site-a', cookie=cookie)
            self.assertEqual(status, 401, cookie)
        # Missing/mismatched confirmation -> 422 actionable error, no deletion.
        for body in ({}, {'confirm': ''}, {'confirm': 'site-b'},
                     {'confirm': 'site-a '}, {'confirm': 1},
                     {'confirm': ['site-a']}, {'site_id': 'site-a'}):
            status, payload, _ = self.delete_site('site-a', body=body)
            self.assertEqual(status, 422, body)
            self.assertEqual(payload['error'], 'Deletion confirmation required')
            self.assertIn('confirm', payload['detail'])
        status, payload, _ = self.delete_site(
            'site-a', raw=b'', extra={'Content-Type': 'application/json'})
        self.assertEqual(status, 422)
        # Malformed body / wrong content type -> 400, no deletion.
        for extra, raw in (
            ({'Content-Type': 'application/json'}, b'{'),
            ({'Content-Type': 'application/json'},
             b'{"confirm":"site-a","confirm":"site-a"}'),
            ({'Content-Type': 'application/json'}, b'[]'),
            ({'Content-Type': 'text/plain'}, b'{"confirm":"site-a"}'),
        ):
            status, _, _ = self.request('/api/pilot/sites/site-a/readings', raw=raw,
                                        extra=extra, method='DELETE')
            self.assertEqual(status, 400, raw)
        self.assertEqual(self.request('/api/pilot/readings')[1]['count'], 1)
        # Host / Origin / CSRF checks still gate DELETE.
        for extra in ({'Host': 'evil.test'}, {'Origin': 'https://evil.test'},
                      {'Origin': ''}, {'X-AtlasIQ-Token': ''},
                      {'X-AtlasIQ-Token': 'wrong'}):
            status, payload, _ = self.delete_site('site-a', extra=extra)
            self.assertEqual(status, 403, extra)
            self.assertEqual(
                payload['error'],
                'Same-origin authorization required. Reload the page.')
        self.assertEqual(self.request('/api/pilot/readings')[1]['count'], 1)
        actions = [i['action'] for i in self.request('/api/pilot/audit')[1]['items']]
        self.assertNotIn('data_deletion', actions)
        # Exact confirmation still succeeds afterwards.
        status, payload, _ = self.delete_site('site-a')
        self.assertEqual(status, 200)
        self.assertEqual(payload['deleted_count'], 1)

    def test_delete_never_crosses_tenant_and_foreign_missing_are_indistinguishable(self):
        self.login_b()
        status, b_shared, _ = self.request(
            '/api/pilot/readings', self.reading_body(site_id='site-a', fuel_level_l=220000))
        self.assertEqual(status, 201)
        status, b_other, _ = self.request(
            '/api/pilot/readings',
            self.reading_body(site_id='site-b-only', fuel_level_l=210000))
        self.assertEqual(status, 201)
        cookie_b = self.cookie
        b_export_before = self.request('/api/pilot/export.csv', cookie=cookie_b)[1]
        b_audit_before = self.request('/api/pilot/audit', cookie=cookie_b)[1]

        self.login_a()
        status, _, _ = self.request(
            '/api/pilot/readings', self.reading_body(site_id='site-a', fuel_level_l=150000))
        self.assertEqual(status, 201)

        # A cannot delete B's site: identical 404 to a never-existing site.
        audit_before = self.request('/api/pilot/audit')[1]['items']
        status_foreign, payload_foreign, _ = self.delete_site('site-b-only')
        status_missing, payload_missing, _ = self.delete_site('never-seen-site')
        self.assertEqual(status_foreign, 404)
        self.assertEqual(status_missing, 404)
        self.assertEqual({k: v for k, v in payload_foreign.items() if k != 'request_id'},
                         {k: v for k, v in payload_missing.items() if k != 'request_id'})
        self.assertNotEqual(payload_foreign['request_id'], payload_missing['request_id'])
        self.assertEqual(self.request('/api/pilot/audit')[1]['items'], audit_before)
        self.assertEqual(
            {r['id'] for r in self.request('/api/pilot/readings', cookie=cookie_b)[1]['items']},
            {b_shared['reading']['id'], b_other['reading']['id']})
        self.assertEqual(self.request('/api/pilot/audit', cookie=cookie_b)[1],
                         b_audit_before)
        self.assertEqual(self.request('/api/pilot/export.csv', cookie=cookie_b)[1],
                         b_export_before)

        # A deletes only its own same-named site; B's reading is intact.
        status, payload, _ = self.delete_site('site-a')
        self.assertEqual(status, 200)
        self.assertEqual(payload['deleted_count'], 1)
        self.assertEqual(self.request('/api/pilot/readings')[1]['count'], 0)
        status, b_runway, _ = self.request('/api/pilot/sites/site-a/runway',
                                           cookie=cookie_b)
        self.assertEqual(status, 200)
        self.assertEqual(b_runway['reading_id'], b_shared['reading']['id'])
        self.assertEqual(b_runway['tenant_id'], self.tenant_b)
        self.assertEqual(self.request('/api/pilot/export.csv', cookie=cookie_b)[1],
                         b_export_before)
        b_actions = [i['action'] for i in
                     self.request('/api/pilot/audit', cookie=cookie_b)[1]['items']]
        self.assertNotIn('data_deletion', b_actions)
        a_deletions = [i for i in self.request('/api/pilot/audit')[1]['items']
                       if i['action'] == 'data_deletion']
        self.assertEqual(len(a_deletions), 1)
        self.assertEqual(a_deletions[0]['tenant_id'], self.tenant_a)
        self.assertEqual(a_deletions[0]['actor'], 'a@example.com')
        # B can still delete its own same-named site; audit actor is B.
        status, payload, _ = self.delete_site('site-a', cookie=cookie_b)
        self.assertEqual(status, 200)
        self.assertEqual(payload['deleted_count'], 1)
        b_deletion = next(i for i in self.request('/api/pilot/audit', cookie=cookie_b)[1]['items']
                          if i['action'] == 'data_deletion')
        self.assertEqual(b_deletion['tenant_id'], self.tenant_b)
        self.assertEqual(b_deletion['actor'], 'b@example.com')
        self.assertEqual(b_deletion['detail']['deleted_count'], 1)

    def test_delete_transaction_rolls_back_on_audit_failure(self):
        self.login_a()
        status, _, _ = self.request('/api/pilot/readings',
                                    self.reading_body(site_id='site-a'))
        self.assertEqual(status, 201)
        audit_before = self.request('/api/pilot/audit')[1]['items']
        with self.service.pilot_store._lock:
            self.service.pilot_store._db.executescript(
                "CREATE TRIGGER synthetic_delete_audit_failure "
                "BEFORE INSERT ON pilot_audit WHEN NEW.action='data_deletion' "
                "BEGIN SELECT RAISE(ABORT, 'synthetic failure'); END;")
        status, payload, _ = self.delete_site('site-a')
        self.assertEqual(status, 503)
        self.assertEqual({k: v for k, v in payload.items() if k != 'request_id'}, {'error': 'Storage unavailable; deletion was not confirmed'})
        self.assertEqual(self.request('/api/pilot/readings')[1]['count'], 1)
        self.assertEqual(self.request('/api/pilot/sites/site-a/runway')[0], 200)
        self.assertEqual(self.request('/api/pilot/audit')[1]['items'], audit_before)
        self.assertEqual(self.request('/api/pilot/sites/site-a/export.csv')[0], 200)
        with self.service.pilot_store._lock:
            self.service.pilot_store._db.execute(
                'DROP TRIGGER synthetic_delete_audit_failure')
            self.service.pilot_store._db.commit()
        status, payload, _ = self.delete_site('site-a')
        self.assertEqual(status, 200)
        self.assertEqual(payload['deleted_count'], 1)

    # ---- response security hardening ----
    def test_security_headers_hsts_permissions_policy_and_office_replays(self):
        def assert_common(headers):
            self.assertEqual(headers['Cache-Control'], 'no-store')
            self.assertEqual(headers['X-Content-Type-Options'], 'nosniff')
            self.assertEqual(headers['Referrer-Policy'], 'no-referrer')
            self.assertEqual(headers['X-Frame-Options'], 'DENY')
            self.assertIn("default-src 'self'", headers['Content-Security-Policy'])
            self.assertIn("frame-ancestors 'none'", headers['Content-Security-Policy'])
            self.assertIn('camera=()', headers['Permissions-Policy'])
            self.assertIn('microphone=()', headers['Permissions-Policy'])
            self.assertIn('geolocation=()', headers['Permissions-Policy'])
            self.assertNotIn('Strict-Transport-Security', headers)

        for path in ('/pilot', '/api/health'):
            status, _, headers = self.request(path, cookie='')
            self.assertEqual(status, 200)
            assert_common(headers)
        status, _, headers = self.request('/api/pilot/sites', cookie='')
        self.assertEqual(status, 401)
        assert_common(headers)

        shared = self.shared_login()
        self.cookie = shared
        status, body, headers = self.request('/evidence-replays')
        self.assertEqual(status, 200)
        self.assertIn(b'<html', body.lower())
        assert_common(headers)
        status, body, headers = self.request('/office/')
        self.assertEqual(status, 200)
        self.assertEqual(headers['X-Frame-Options'], 'SAMEORIGIN')
        self.assertIn("frame-ancestors 'self'", headers['Content-Security-Policy'])
        self.assertIn("style-src 'self' 'unsafe-inline'",
                      headers['Content-Security-Policy'])
        self.assertIn('camera=()', headers['Permissions-Policy'])
        self.assertIn('geolocation=()', headers['Permissions-Policy'])
        self.assertNotIn('Strict-Transport-Security', headers)

        # HTTPS public origin adds HSTS on HTML and JSON.
        self.service.public_origin = 'https://pilot.example.test'
        for path in ('/pilot', '/api/health', '/api/pilot/sites'):
            status, _, headers = self.request(path, cookie='')
            self.assertIn(status, (200, 401))
            hsts = headers['Strict-Transport-Security']
            parts = [part.strip() for part in hsts.split(';')]
            self.assertIn('includeSubDomains', parts)
            max_age = next(int(part.split('=', 1)[1])
                           for part in parts if part.startswith('max-age='))
            self.assertGreaterEqual(max_age, 15552000)
            self.assertIn('camera=()', headers['Permissions-Policy'])

        # Plain-HTTP configured origin never sends HSTS.
        self.service.public_origin = 'http://pilot.example.test'
        for path in ('/pilot', '/api/health'):
            status, _, headers = self.request(path, cookie='')
            self.assertEqual(status, 200)
            self.assertNotIn('Strict-Transport-Security', headers)

    def test_server_and_python_version_not_leaked(self):
        cases = (('/pilot', '', None), ('/api/health', '', None),
                 ('/api/pilot/sites', '', None), ('/pilot', '', {'Host': 'evil.test'}),
                 ('/pilot', '', {'Origin': 'https://evil.test'}))
        for path, cookie, extra in cases:
            status, _, headers = self.request(path, cookie=cookie, extra=extra)
            self.assertIn(status, (200, 401, 403))
            server = headers.get('Server', '')
            self.assertEqual(server, 'AtlasIQ')
            self.assertNotIn('Python', server)
            self.assertNotIn('BaseHTTP', server)
        self.login_a()
        status, _, headers = self.request('/api/pilot/readings',
                                          self.reading_body(site_id='site-a'))
        self.assertEqual(status, 201)
        self.assertEqual(headers.get('Server'), 'AtlasIQ')
        # BaseHTTPRequestHandler-generated errors use the same version string.
        # A608 contract: unsupported method on a known route is 405 + Allow
        # (was 501 before 2e09a9f); the Server header must still not leak.
        status, _, headers = self.request('/api/health', method='PUT')
        self.assertEqual(status, 405)
        self.assertEqual(headers.get('Allow'), 'GET')
        server = headers.get('Server', '')
        self.assertEqual(server, 'AtlasIQ')
        self.assertNotIn('Python', server)
        self.assertNotIn('BaseHTTP', server)
        handler_cls = self.service.handler()
        self.assertEqual(handler_cls.server_version, 'AtlasIQ')
        self.assertEqual(handler_cls.sys_version, '')


if __name__ == '__main__':
    unittest.main()
