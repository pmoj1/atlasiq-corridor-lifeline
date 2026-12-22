"""A483 pilot-gate proof: list-route pagination, filter and sort contract.

BACKEND/TESTS ONLY, synthetic local SQLite + loopback HTTP only. **NOT YET
READY FOR PILOTS** retained.

Audit first (existing list routes):
- ``GET /api/pilot/readings``: limit default 100 range 1..500; offset default
  0 range 0..100000; optional ``site_id`` exact tenant-scoped filter; order
  ``utc_instant(measured_at) DESC, rowid DESC``; blank ``site_id=`` treated as
  omitted (A45/A158). Found gap: duplicate ``site_id`` query values previously
  silently used the first value instead of rejecting an ambiguous filter; the
  smallest backend fix in ``mining_server.py`` rejects duplicate ``site_id``
  values with fixed 422 ``Invalid site_id filter; use one value`` (single and
  legacy blank values unchanged).
- ``GET /api/pilot/audit``: limit default 200 range 1..500; offset default 0
  range 0..100000 applied to pilot ``items`` newest id first; ``auth_entries``
  fixed latest 100/unpaginated; optional strict ``integrity``/``verify`` flag
  (single value 1/true/yes).
- ``GET /api/pilot/feedback``: limit default 100 range 1..500; offset default
  0 range 0..100000; optional exact ``status``/``category`` allowlisted
  filters; order ``created_at DESC, rowid DESC``; ``count`` is page length.
- ``GET /api/pilot/invites`` (admin-only): limit default 200 range 1..500;
  offset default 0 range 0..100000; optional computed-status and role
  allowlisted filters applied before slicing; order ``created_at DESC,
  invite_id ASC``; ``count`` is page length; tenant/role/status/output
  isolated per tenant.
- ``GET /api/pilot/sites``: complete own-tenant list ordered ``site_id ASC``,
  no pagination/sort/filter parameters.

All paginated handlers reject missing/invalid/duplicate limit/offset and
unknown/blank/duplicate filter values with fixed generic 422 errors and
``request_id`` without echoing raw input. Synthetic data only; no real
people, customers, emails, secrets, network/provider calls, deployment or
package installs.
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

from corridor_lifeline import feedback_loop
from corridor_lifeline.mining_server import MiningService

ACCESS_TOKEN = 'r' * 32
EMAIL_A = 'synthetic.a483.alpha@example.invalid'
EMAIL_B = 'synthetic.a483.bravo@example.invalid'
PASSWORD_A = 'synthetic-a483-alpha-password-1'
PASSWORD_B = 'synthetic-a483-bravo-password-2'
PAGE_ROUTES = (
    '/api/pilot/readings',
    '/api/pilot/audit',
    '/api/pilot/feedback',
    '/api/pilot/invites',
)


def _invite_id(char):
    return 'inv_' + char * 24


class PilotPaginationFilterContractGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.service = MiningService(self.tmp.name, ACCESS_TOKEN,
                                     auth_iterations=1000)
        self.addCleanup(self.service.close)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0),
                                          self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.host = self.base.split('//', 1)[1]
        self.now = datetime.now(timezone.utc).replace(microsecond=0)
        self.tenant_a = self.service.auth.create_tenant(
            'Synthetic A483 Alpha Operator')
        self.tenant_b = self.service.auth.create_tenant(
            'Synthetic A483 Bravo Operator')
        self.service.auth.create_user(self.tenant_a, EMAIL_A, PASSWORD_A,
                                      'admin')
        self.service.auth.create_user(self.tenant_b, EMAIL_B, PASSWORD_B,
                                      'admin')
        self.cookie_a = self._login(EMAIL_A, PASSWORD_A, self.tenant_a)
        self.cookie_b = self._login(EMAIL_B, PASSWORD_B, self.tenant_b)
        self.alias_a = self.service._pilot_module_tenant_key(self.tenant_a)
        self.alias_b = self.service._pilot_module_tenant_key(self.tenant_b)

    def _stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def _request(self, method, path, *, cookie='', body=None):
        headers = {
            'Host': self.host,
            'Origin': self.base,
            'X-AtlasIQ-Token': self.service.csrf,
        }
        if cookie:
            headers['Cookie'] = cookie
        data = None
        if body is not None:
            data = json.dumps(body).encode('utf-8')
            headers['Content-Type'] = 'application/json'
        request = Request(self.base + path, data=data, headers=headers,
                          method=method)
        try:
            response = urlopen(request, timeout=10)
        except HTTPError as exc:
            response = exc
        raw = response.read().decode('utf-8')
        if 'json' in (response.headers.get('Content-Type') or ''):
            payload = json.loads(raw)
        else:
            payload = raw
        return response.status, payload, response.headers, raw

    def _login(self, email, password, expected_tenant):
        status, payload, headers, _raw = self._request(
            'POST', '/api/pilot/login',
            body={'email': email, 'password': password})
        self.assertEqual(status, 200, payload.get('error'))
        self.assertEqual(payload['principal']['tenant_id'], expected_tenant)
        return headers['Set-Cookie'].split(';', 1)[0]

    def _secret_markers(self):
        return (
            PASSWORD_A, PASSWORD_B,
            self.cookie_a.split('=', 1)[1],
            self.cookie_b.split('=', 1)[1],
            self.service.csrf,
        )

    def _assert_secret_free(self, payload, headers, raw, extra=()):
        for marker in (*self._secret_markers(), *extra):
            self.assertNotIn(marker, raw)
            self.assertNotIn(marker, json.dumps(payload, sort_keys=True))
        self.assertNotIn('Set-Cookie', headers)
        self.assertEqual(payload['request_id'], headers['X-Request-ID'])
        self.assertEqual(set(payload), {'error', 'request_id'})

    def _seed_reading(self, tenant, email, site_id, measured_at, level):
        if isinstance(measured_at, datetime):
            measured_at = measured_at.isoformat()
        stored = self.service.pilot_store.insert_readings(
            tenant, [{
                'site_id': site_id, 'measured_at': measured_at,
                'tank_capacity_l': 500000, 'fuel_level_l': level,
                'burn_lph': 4200, 'reserve_l': 50000,
            }], actor=email, source='manual')
        return stored[0]['reading']['id']

    def _seed_feedback(self, tenant, email, category, message, created_at,
                       status=None):
        with patch.object(feedback_loop, '_stamp',
                          return_value=created_at.isoformat()):
            record = self.service.feedback_store.create_feedback(
                tenant,
                {'category': category, 'title': 'Synthetic A483',
                 'message': message},
                actor=email)
        if status is not None:
            self.service.feedback_store.update_feedback_status(
                tenant, record['id'], status, actor=email)
        return record['id']

    def _invite(self, alias, invite_id, role, created_at, actor):
        return self.service.pilot_invites.create_invite(
            alias, role=role, invite_id=invite_id, actor=actor,
            at=created_at)

    def test_limit_offset_bounds_and_invalid_params_fixed_secret_free(self):
        # Seed one row/minimal invite per tenant so boundary pages are real.
        self._seed_reading(self.tenant_a, EMAIL_A, 'site-a',
                           self.now - timedelta(minutes=10), 185000)
        self._seed_reading(self.tenant_b, EMAIL_B, 'site-b',
                           self.now - timedelta(minutes=10), 220000)
        self._seed_feedback(self.tenant_a, EMAIL_A, 'bug',
                            'synthetic a483 feedback',
                            self.now - timedelta(minutes=10))
        self._invite(self.alias_a, _invite_id('1'), 'member',
                     self.now - timedelta(minutes=10) + timedelta(seconds=1), EMAIL_A)
        self._invite(self.alias_b, _invite_id('2'), 'member',
                     self.now - timedelta(minutes=10) + timedelta(seconds=1), EMAIL_B)

        # Exact valid boundaries: limit 1/500 and offset 0/100000.
        for route in PAGE_ROUTES:
            cookie = self.cookie_a
            for query in ('limit=1', 'limit=500', 'offset=0',
                          'limit=500&offset=100000'):
                with self.subTest(route=route, valid=query):
                    status, payload, headers, _raw = self._request(
                        'GET', f'{route}?{query}', cookie=cookie)
                    self.assertEqual(status, 200, payload)
                    self.assertNotIn('Set-Cookie', headers)
                    self.assertIn('items', payload)
        # Missing auth wins before query validation.
        for route in PAGE_ROUTES:
            status, payload, _h, _raw = self._request(
                'GET', f'{route}?limit=0&offset=-1', cookie='')
            self.assertEqual(status, 401, payload)
            self.assertNotIn('items', payload)

        bad_limits = ('0', '-1', '501', '1000000', 'abc', '1.5', '+5', '',
                      '1&limit=2',
                      '%3Cscript%3Ealert(1)%3C/script%3E')
        bad_offsets = ('-1', '100001', 'abc', '1.5', '+1', '',
                       '0&offset=1', '%3Cscript%3Ealert(1)%3C/script%3E')
        for route in PAGE_ROUTES:
            for raw_limit in bad_limits:
                with self.subTest(route=route, bad_limit=raw_limit):
                    status, payload, headers, raw = self._request(
                        'GET', f'{route}?limit={raw_limit}',
                        cookie=self.cookie_a)
                    self.assertEqual(status, 422, (route, raw_limit, payload))
                    self.assertEqual(
                        payload['error'],
                        'Invalid limit; use an integer from 1 to 500')
                    self._assert_secret_free(
                        payload, headers, raw, ('<script', 'alert(1)'))
            for raw_offset in bad_offsets:
                with self.subTest(route=route, bad_offset=raw_offset):
                    status, payload, headers, raw = self._request(
                        'GET', f'{route}?offset={raw_offset}',
                        cookie=self.cookie_a)
                    self.assertEqual(status, 422, (route, raw_offset, payload))
                    self.assertEqual(
                        payload['error'],
                        'Invalid offset; use an integer from 0 to 100000')
                    self._assert_secret_free(
                        payload, headers, raw, ('<script', 'alert(1)'))

        invalid_filters = (
            ('/api/pilot/feedback', 'status=bogus',
             'Invalid status filter; use new, triaged, actioned or closed'),
            ('/api/pilot/feedback', 'status=',
             'Invalid status filter; use new, triaged, actioned or closed'),
            ('/api/pilot/feedback', 'status=new&status=closed',
             'Invalid status filter; use new, triaged, actioned or closed'),
            ('/api/pilot/feedback', 'category=bogus',
             'Invalid category filter; use bug, feature, improvement, question or other'),
            ('/api/pilot/feedback', 'category=',
             'Invalid category filter; use bug, feature, improvement, question or other'),
            ('/api/pilot/feedback', 'category=bug&category=feature',
             'Invalid category filter; use bug, feature, improvement, question or other'),
            ('/api/pilot/invites', 'status=bogus',
             'Invalid status filter; use active, expired, accepted or revoked'),
            ('/api/pilot/invites', 'status=',
             'Invalid status filter; use active, expired, accepted or revoked'),
            ('/api/pilot/invites', 'status=active&status=expired',
             'Invalid status filter; use active, expired, accepted or revoked'),
            ('/api/pilot/invites', 'role=bogus',
             'Invalid role filter; use admin or member'),
            ('/api/pilot/invites', 'role=',
             'Invalid role filter; use admin or member'),
            ('/api/pilot/invites', 'role=admin&role=member',
             'Invalid role filter; use admin or member'),
            ('/api/pilot/audit', 'integrity=2',
             'Invalid integrity flag; use integrity=1'),
            ('/api/pilot/audit', 'integrity=1&verify=1',
             'Invalid integrity flag; use integrity=1'),
            ('/api/pilot/audit', 'verify=0',
             'Invalid integrity flag; use integrity=1'),
        )
        for route, query, expected in invalid_filters:
            with self.subTest(route=route, query=query):
                status, payload, headers, raw = self._request(
                    'GET', f'{route}?{query}', cookie=self.cookie_a)
                self.assertEqual(status, 422, (route, query, payload))
                self.assertEqual(payload['error'], expected)
                self._assert_secret_free(payload, headers, raw,
                                         ('<script', 'bogus'))

    def test_feedback_list_stable_order_filters_pagination_and_isolation(self):
        t1 = self.now - timedelta(hours=4)
        t2 = self.now - timedelta(hours=3)
        t3 = self.now - timedelta(hours=1)
        f1 = self._seed_feedback(self.tenant_a, EMAIL_A, 'bug',
                                 'A483-ALPHA-F1', t1)
        f2 = self._seed_feedback(self.tenant_a, EMAIL_A, 'feature',
                                 'A483-ALPHA-F2', t2, status='triaged')
        f3 = self._seed_feedback(self.tenant_a, EMAIL_A, 'bug',
                                 'A483-ALPHA-F3', t3)
        f4 = self._seed_feedback(self.tenant_a, EMAIL_A, 'bug',
                                 'A483-ALPHA-F4', t3, status='closed')
        f5 = self._seed_feedback(self.tenant_a, EMAIL_A, 'question',
                                 'A483-ALPHA-F5', t3)
        b1 = self._seed_feedback(self.tenant_b, EMAIL_B, 'bug',
                                 'A483-BRAVO-B1', t3)
        b2 = self._seed_feedback(self.tenant_b, EMAIL_B, 'feature',
                                 'A483-BRAVO-B2', t2, status='triaged')
        expected_all = [f5, f4, f3, f2, f1]

        status, payload, headers, raw = self._request(
            'GET', '/api/pilot/feedback?limit=500', cookie=self.cookie_a)
        self.assertEqual(status, 200, payload)
        self.assertEqual(set(payload), {'items', 'count'})
        self.assertEqual([item['id'] for item in payload['items']],
                         expected_all)
        self.assertEqual(payload['count'], len(expected_all))
        self.assertTrue(all(item['tenant_id'] == self.tenant_a
                            for item in payload['items']))
        for marker in (b1, b2, 'A483-BRAVO', self.tenant_b, EMAIL_B):
            self.assertNotIn(marker, raw)
        self.assertNotIn('Set-Cookie', headers)

        # Exact status/category combination filters, stable order preserved.
        cases = (
            ('status=new', [f5, f3, f1]),
            ('status=triaged', [f2]),
            ('status=closed', [f4]),
            ('category=bug', [f4, f3, f1]),
            ('category=feature', [f2]),
            ('category=question', [f5]),
            ('category=bug&status=new', [f3, f1]),
            ('category=bug&status=closed', [f4]),
            ('category=question&status=triaged', []),
        )
        for query, expected in cases:
            with self.subTest(query=query):
                status, payload, _h, _raw = self._request(
                    'GET', f'/api/pilot/feedback?{query}&limit=500',
                    cookie=self.cookie_a)
                self.assertEqual(status, 200, payload)
                self.assertEqual([item['id'] for item in payload['items']],
                                 expected)
                self.assertEqual(payload['count'], len(expected))

        # Offset pages are disjoint, ordered and union to the full list.
        pages = []
        for offset in (0, 2, 4):
            status, page, _h, _raw = self._request(
                'GET', f'/api/pilot/feedback?limit=2&offset={offset}',
                cookie=self.cookie_a)
            self.assertEqual(status, 200, page)
            pages.append([item['id'] for item in page['items']])
            self.assertEqual(page['count'], len(page['items']))
        self.assertEqual(pages, [[f5, f4], [f3, f2], [f1]])
        self.assertEqual(sum(pages, []), expected_all)
        self.assertEqual(len(set(sum(pages, []))), len(expected_all))
        status, empty, _h, _raw = self._request(
            'GET', '/api/pilot/feedback?limit=2&offset=10',
            cookie=self.cookie_a)
        self.assertEqual(status, 200)
        self.assertEqual(empty, {'items': [], 'count': 0})
        status, max_offset, _h, _raw = self._request(
            'GET', '/api/pilot/feedback?limit=500&offset=100000',
            cookie=self.cookie_a)
        self.assertEqual(status, 200)
        self.assertEqual(max_offset['items'], [])

        # Tenant B sees only its own rows and filters independently.
        status, payload_b, _h, raw_b = self._request(
            'GET', '/api/pilot/feedback?limit=500', cookie=self.cookie_b)
        self.assertEqual(status, 200, payload_b)
        self.assertEqual([item['id'] for item in payload_b['items']],
                         [b1, b2])
        self.assertTrue(all(item['tenant_id'] == self.tenant_b
                            for item in payload_b['items']))
        for marker in (*expected_all, 'A483-ALPHA', self.tenant_a, EMAIL_A):
            self.assertNotIn(marker, raw_b)
        status, b_filtered, _h, _raw = self._request(
            'GET', '/api/pilot/feedback?status=new&limit=500',
            cookie=self.cookie_b)
        self.assertEqual([item['id'] for item in b_filtered['items']], [b1])

    def test_invites_list_stable_order_status_role_filters_pagination_isolation(self):
        recent = self.now - timedelta(hours=1)
        middle = self.now - timedelta(hours=2)
        expired_at = self.now - timedelta(days=10)
        a1 = _invite_id('1')
        a2 = _invite_id('2')
        a3 = _invite_id('3')
        a4 = _invite_id('4')
        a5 = _invite_id('5')
        self._invite(self.alias_a, a1, 'member', recent, EMAIL_A)
        self._invite(self.alias_a, a2, 'admin', recent, EMAIL_A)
        self._invite(self.alias_a, a3, 'member', expired_at, EMAIL_A)
        self._invite(self.alias_a, a4, 'admin', middle, EMAIL_A)
        self._invite(self.alias_a, a5, 'member', middle, EMAIL_A)
        self.service.pilot_invites.revoke_invite(
            self.alias_a, a4, actor=EMAIL_A)
        # Accept a dedicated active invite token created at middle time.
        a6 = _invite_id('6')
        accepted_created = self._invite(self.alias_a, a6, 'member', middle,
                                        EMAIL_A)
        self.service.pilot_invites.accept_invite(
            accepted_created['invite_token'], actor=EMAIL_A)
        expected_all = [a1, a2, a4, a5, a6, a3]

        # B has the same explicit a1 id plus a unique b-only invite.
        b_only = _invite_id('b')
        self._invite(self.alias_b, a1, 'member', recent, EMAIL_B)
        self._invite(self.alias_b, b_only, 'admin', middle, EMAIL_B)

        status, payload, headers, raw = self._request(
            'GET', '/api/pilot/invites?limit=500', cookie=self.cookie_a)
        self.assertEqual(status, 200, payload)
        self.assertEqual([item['invite_id'] for item in payload['items']],
                         expected_all)
        self.assertEqual(payload['count'], len(expected_all))
        self.assertEqual(payload['evaluated_at'],
                         payload['items'][0]['evaluated_at'])
        self.assertTrue(all(item['tenant_id'] == self.tenant_a
                            for item in payload['items']))
        self.assertTrue(all(item['email_sent'] is False
                            for item in payload['items']))
        self.assertNotIn('Set-Cookie', headers)
        for marker in (b_only, self.tenant_b, EMAIL_B, 'BRAVO'):
            self.assertNotIn(marker, raw)
        # Same explicit a1 id exists in B independently; A sees only its own.
        self.assertEqual(payload['items'][0]['invite_id'], a1)
        self.assertEqual(payload['items'][0]['tenant_id'], self.tenant_a)

        cases = (
            ('status=active', [a1, a2, a5]),
            ('status=expired', [a3]),
            ('status=revoked', [a4]),
            ('status=accepted', [a6]),
            ('role=admin', [a2, a4]),
            ('role=member', [a1, a5, a6, a3]),
            ('status=active&role=member', [a1, a5]),
            ('status=active&role=admin', [a2]),
            ('status=revoked&role=member', []),
            ('status=accepted&role=admin', []),
        )
        for query, expected in cases:
            with self.subTest(query=query):
                status, filtered, _h, _raw = self._request(
                    'GET', f'/api/pilot/invites?{query}&limit=500',
                    cookie=self.cookie_a)
                self.assertEqual(status, 200, filtered)
                self.assertEqual([item['invite_id']
                                  for item in filtered['items']], expected)
                self.assertEqual(filtered['count'], len(expected))

        pages = []
        for offset in (0, 2, 4, 6):
            status, page, _h, _raw = self._request(
                'GET', f'/api/pilot/invites?limit=2&offset={offset}',
                cookie=self.cookie_a)
            self.assertEqual(status, 200, page)
            pages.append([item['invite_id'] for item in page['items']])
            self.assertEqual(page['count'], len(page['items']))
        self.assertEqual(pages,
                         [[a1, a2], [a4, a5], [a6, a3], []])
        self.assertEqual(sum(pages, []), expected_all)
        status, filtered_page, _h, _raw = self._request(
            'GET', '/api/pilot/invites?status=active&role=member&limit=1&offset=1',
            cookie=self.cookie_a)
        self.assertEqual(status, 200, filtered_page)
        self.assertEqual([item['invite_id']
                          for item in filtered_page['items']], [a5])

        status, b_payload, _h, b_raw = self._request(
            'GET', '/api/pilot/invites?limit=500', cookie=self.cookie_b)
        self.assertEqual(status, 200, b_payload)
        self.assertEqual([item['invite_id'] for item in b_payload['items']],
                         [a1, b_only])
        self.assertTrue(all(item['tenant_id'] == self.tenant_b
                            for item in b_payload['items']))
        for marker in (a2, a3, a4, a5, a6, self.tenant_a, EMAIL_A):
            self.assertNotIn(marker, b_raw)

    def test_readings_duplicate_site_id_rejected_blank_preserved_and_order(self):
        instant = self.now - timedelta(minutes=10)
        ids = []
        # Same UTC instant across two sites/offsets gives deterministic rowid
        # DESC tie-break across pages and filters.
        for site_id, measured_at, level in (
                ('site-a', instant.isoformat(), 185000),
                ('site-b', instant.isoformat(), 190000),
                ('site-a', (instant + timedelta(minutes=1)).isoformat(), 180000),
                ('site-b', instant.isoformat(), 195000)):
            ids.append(self._seed_reading(
                self.tenant_a, EMAIL_A, site_id, measured_at, level))
        b_id = self._seed_reading(
            self.tenant_b, EMAIL_B, 'site-a', instant.isoformat(), 111000)
        expected_all = [ids[2], ids[3], ids[1], ids[0]]
        # Wait: ids[3] site-b same instant as ids[1] but rowid later; ids[2]
        # is one minute newer; so newest order is ids[2], ids[3], ids[1], ids[0].

        status, payload, _h, _raw = self._request(
            'GET', '/api/pilot/readings?limit=500', cookie=self.cookie_a)
        self.assertEqual(status, 200, payload)
        self.assertEqual([item['id'] for item in payload['items']],
                         expected_all)
        self.assertTrue(all(item['tenant_id'] == self.tenant_a
                            for item in payload['items']))
        self.assertNotIn(b_id, json.dumps(payload))
        pages = []
        for offset in (0, 1, 2, 3):
            status, page, _h, _raw = self._request(
                'GET', f'/api/pilot/readings?limit=1&offset={offset}',
                cookie=self.cookie_a)
            self.assertEqual(status, 200, page)
            pages.append([item['id'] for item in page['items']])
        self.assertEqual(pages, [[x] for x in expected_all])
        self.assertEqual(len(set(sum(pages, []))), 4)

        # Single site filter and legacy blank site_id behavior preserved.
        status, site_a, _h, _raw = self._request(
            'GET', '/api/pilot/readings?site_id=site-a&limit=500',
            cookie=self.cookie_a)
        self.assertEqual(status, 200, site_a)
        self.assertEqual([item['id'] for item in site_a['items']],
                         [ids[2], ids[0]])
        self.assertTrue(all(item['site_id'] == 'site-a'
                            for item in site_a['items']))
        status, blank, _h, _raw = self._request(
            'GET', '/api/pilot/readings?site_id=&limit=500',
            cookie=self.cookie_a)
        self.assertEqual(status, 200, blank)
        self.assertEqual(blank, payload)
        status, missing, _h, _raw = self._request(
            'GET', '/api/pilot/readings?site_id=no-such-site',
            cookie=self.cookie_a)
        self.assertEqual(status, 200)
        self.assertEqual(missing, {'items': [], 'count': 0})
        # B's same-named site/instant remains isolated from A filters.
        status, b_filtered, _h, _raw = self._request(
            'GET', '/api/pilot/readings?site_id=site-a&limit=500',
            cookie=self.cookie_b)
        self.assertEqual(status, 200, b_filtered)
        self.assertEqual([item['id'] for item in b_filtered['items']], [b_id])
        self.assertEqual(b_filtered['items'][0]['fuel_level_l'], 111000.0)
        self.assertNotIn(self.tenant_a, json.dumps(b_filtered))

        # Ambiguous duplicate site_id values are rejected with fixed 422;
        # pre-fix behavior silently used the first value (gap proven).
        for query in ('site_id=site-a&site_id=site-b',
                      'site_id=&site_id=site-b',
                      'site_id=site-a&site_id=site-a'):
            with self.subTest(query=query):
                status, rejected, headers, raw = self._request(
                    'GET', f'/api/pilot/readings?{query}',
                    cookie=self.cookie_a)
                self.assertEqual(status, 422, (query, rejected))
                self.assertEqual(rejected['error'],
                                 'Invalid site_id filter; use one value')
                self._assert_secret_free(rejected, headers, raw,
                                         ('site-a', 'site-b'))
        # Overlong/control site ids keep existing fixed 404, no echo.
        for bad in ('s' * 129, '%01'):
            status, rejected, headers, raw = self._request(
                'GET', f'/api/pilot/readings?site_id={bad}',
                cookie=self.cookie_a)
            self.assertEqual(status, 404, rejected)
            self.assertEqual(rejected['error'], 'Site not found')
            self._assert_secret_free(
                rejected, headers, raw,
                (bad,) if bad != '%01' else ())

    def test_audit_and_sites_lists_order_and_cross_tenant_isolation(self):
        a_sites = ['site-c', 'site-a', 'site-b']
        b_sites = ['site-z', 'site-y']
        for site in a_sites:
            self._seed_reading(self.tenant_a, EMAIL_A, site,
                               self.now - timedelta(minutes=10), 185000)
        for site in b_sites:
            self._seed_reading(self.tenant_b, EMAIL_B, site,
                               self.now - timedelta(minutes=10), 220000)
        for index in range(3):
            self.service.pilot_store.add_audit(
                self.tenant_a, EMAIL_A, 'data_export', entity_id=f'A483-A-{index}',
                detail={'index': index})
            self.service.pilot_store.add_audit(
                self.tenant_b, EMAIL_B, 'data_export', entity_id=f'A483-B-{index}',
                detail={'index': index})

        # Sites: complete own-tenant list, fixed site_id ascending order.
        status, sites_a, headers, raw_a = self._request(
            'GET', '/api/pilot/sites', cookie=self.cookie_a)
        self.assertEqual(status, 200, sites_a)
        self.assertEqual([item['site_id'] for item in sites_a['items']],
                         sorted(a_sites))
        self.assertEqual(sites_a['count'], len(a_sites))
        self.assertNotIn('Set-Cookie', headers)
        for marker in (*b_sites, self.tenant_b, EMAIL_B):
            self.assertNotIn(marker, raw_a)
        status, sites_b, _h, raw_b = self._request(
            'GET', '/api/pilot/sites', cookie=self.cookie_b)
        self.assertEqual([item['site_id'] for item in sites_b['items']],
                         sorted(b_sites))
        for marker in (*a_sites, self.tenant_a, EMAIL_A):
            self.assertNotIn(marker, raw_b)

        # Audit: own tenant only; item ids strictly descending across pages;
        # auth_entries own tenant only and unpaginated by limit/offset.
        status, audit_a, _h, raw_audit_a = self._request(
            'GET', '/api/pilot/audit?limit=500', cookie=self.cookie_a)
        self.assertEqual(status, 200, audit_a)
        audit_ids = [item['id'] for item in audit_a['items']]
        self.assertEqual(audit_ids, sorted(audit_ids, reverse=True))
        self.assertEqual(len(audit_ids), len(set(audit_ids)))
        self.assertTrue(all(item['tenant_id'] == self.tenant_a
                            for item in audit_a['items']))
        self.assertTrue(all(item['tenant_id'] == self.tenant_a
                            for item in audit_a['auth_entries']))
        for marker in (self.tenant_b, EMAIL_B, 'A483-B-'):
            self.assertNotIn(marker, raw_audit_a)
        collected = []
        for offset in (0, 2, 4):
            status, page, _h, _raw = self._request(
                'GET', f'/api/pilot/audit?limit=2&offset={offset}',
                cookie=self.cookie_a)
            self.assertEqual(status, 200, page)
            self.assertEqual(page['auth_entries'],
                             audit_a['auth_entries'])
            collected.extend(item['id'] for item in page['items'])
        self.assertEqual(collected, audit_ids)
        self.assertEqual(len(collected), len(set(collected)))
        status, audit_b, _h, raw_audit_b = self._request(
            'GET', '/api/pilot/audit?limit=500', cookie=self.cookie_b)
        self.assertEqual(status, 200, audit_b)
        self.assertTrue(all(item['tenant_id'] == self.tenant_b
                            for item in audit_b['items']))
        for marker in (self.tenant_a, EMAIL_A, 'A483-A-'):
            self.assertNotIn(marker, raw_audit_b)


if __name__ == '__main__':
    unittest.main()
