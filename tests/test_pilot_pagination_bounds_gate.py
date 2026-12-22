"""A569 pilot API pagination bounds gate (synthetic in-process proof).

Audit first (read-only): pilot list routes in ``mining_server.py`` use
``pilot_query_int`` for ``limit``/``offset`` only (no ``page``/``page_size``/
cursor/sort support). HTTP rejects non-ASCII, blank, duplicate, signed,
non-decimal or out-of-range values with fixed static 422 messages and never
clamps; the underlying ``PilotStore``/``FeedbackStore`` list helpers clamp
direct int arguments (limit 1..500, offset 0..100000). ``/api/pilot/readings``
defaults to limit=100 and returns ``{'items','count'}`` where count is the
page length (not total); ``/api/pilot/audit`` defaults to limit=200 and returns
``{'items','auth_entries'}` (no count; auth_entries fixed at 100 and not
paginated); ``/api/pilot/feedback`` defaults to limit=100; ``/api/pilot/invites``
defaults to limit=200; ``/api/pilot/sites`` has no pagination and ignores
limit/offset/page params. Unknown query params such as ``page`` are silently
ignored on these routes. This gate asserts only observed actual behaviour and
documents gaps honestly without editing server code.

Synthetic local temp SQLite/loopback only; no production/frontend/OpenAPI/CLI
edits, no real data or secrets. **NOT YET READY FOR PILOTS** retained.
"""
from collections import namedtuple
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.parse import quote

from corridor_lifeline import fuel_ingestion
from corridor_lifeline.mining_server import MiningService

EMAIL_A = 'a569.synthetic.alpha@example.invalid'
EMAIL_B = 'a569.synthetic.bravo@example.invalid'
PASSWORD_A = 'synthetic-a569-alpha-password-1'
PASSWORD_B = 'synthetic-a569-bravo-password-2'
TOKEN_A = 'a569-alpha-synthetic-session-cookie-marker'
TOKEN_B = 'a569-bravo-synthetic-session-cookie-marker'
SENTINEL = 'A569-SYNTHETIC-QUERY-SENTINEL-7d3e'
STACK_MARKERS = ('Traceback', 'File "', 'sqlite3', 'OperationalError',
                 'RuntimeError', 'SELECT ', 'INSERT ')
LIMIT_ERROR = 'Invalid limit; use an integer from 1 to 500'
OFFSET_ERROR = 'Invalid offset; use an integer from 0 to 100000'
Response = namedtuple('Response', 'status payload headers raw text')


def _reading(site_id, measured_at, level):
    reading, errors = fuel_ingestion.validate_reading({
        'site_id': site_id,
        'measured_at': measured_at,
        'tank_capacity_l': 500000,
        'fuel_level_l': level,
        'burn_lph': 4200,
        'reserve_l': 50000,
    })
    if errors:
        raise AssertionError(errors)
    return reading


class PilotPaginationBoundsGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a569-')
        cls.root = Path(cls.tmp.name)
        data_dir = cls.root / 'data'
        data_dir.mkdir(mode=0o700)
        cls.service = MiningService(
            str(data_dir), 'q' * 32, pilot_only=True, auth_iterations=1000)
        cls.tenant_a = cls.service.auth.create_tenant('A569 Synthetic Alpha')
        cls.tenant_b = cls.service.auth.create_tenant('A569 Synthetic Bravo')
        cls.service.auth.create_user(
            cls.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        cls.service.auth.create_user(
            cls.tenant_b, EMAIL_B, PASSWORD_B, 'member')
        token_a, cls.principal_a = cls.service.pilot_login(EMAIL_A, PASSWORD_A)
        token_b, cls.principal_b = cls.service.pilot_login(EMAIL_B, PASSWORD_B)
        cls.cookie_a = 'atlasiq_pilot_session=' + token_a
        cls.cookie_b = 'atlasiq_pilot_session=' + token_b
        cls.token_a = token_a
        cls.token_b = token_b

        # Tenant A: 505 readings (one per 30 min) with a 10-row same-instant
        # tie group inserted first; newest rows are 2024-01-01.. etc.
        base = datetime(2024, 1, 1, 0, 0, tzinfo=timezone.utc)
        readings_a = []
        for index in range(505):
            site_id = 'a569-site-a' if index % 2 == 0 else 'a569-site-b'
            if index < 10:
                measured = base.isoformat()
            else:
                measured = (base + timedelta(minutes=30 * index)).isoformat()
            readings_a.append(_reading(
                site_id, measured, 100000 + (index % 1000)))
        stored_a = cls.service.pilot_store.insert_readings(
            cls.tenant_a, readings_a, actor=EMAIL_A, source='manual')
        cls.ids_a_insert = [item['reading']['id'] for item in stored_a]
        cls.ids_a_set = set(cls.ids_a_insert)

        # Tenant B: 7 readings using the same site labels and shared instant,
        # with independent row ids/order.
        readings_b = []
        for index in range(7):
            measured = (
                base.isoformat() if index < 3
                else (base + timedelta(hours=index + 1)).isoformat())
            readings_b.append(_reading(
                'a569-site-a' if index % 2 == 0 else 'a569-site-b',
                measured, 200000 + index))
        stored_b = cls.service.pilot_store.insert_readings(
            cls.tenant_b, readings_b, actor=EMAIL_B, source='manual')
        cls.ids_b_insert = [item['reading']['id'] for item in stored_b]
        cls.ids_b_set = set(cls.ids_b_insert)

        cls.server = ThreadingHTTPServer(
            ('127.0.0.1', 0), cls.service.handler())
        cls.thread = threading.Thread(
            target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.port = cls.server.server_port

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)
        cls.service.close()
        cls.tmp.cleanup()

    def get(self, path, cookie):
        connection = HTTPConnection('127.0.0.1', self.port, timeout=15)
        try:
            headers = {'Accept': 'application/json'}
            if cookie:
                headers['Cookie'] = cookie
            connection.request('GET', path, headers=headers)
            response = connection.getresponse()
            raw = response.read()
            response_headers = dict(response.getheaders())
            status = response.status
        finally:
            connection.close()
        text = raw.decode('utf-8')
        try:
            payload = json.loads(text) if text else None
        except ValueError:
            payload = None
        return Response(status, payload, response_headers, raw, text)

    def full_readings(self, tenant_id):
        first = self.service.pilot_store.list_readings(
            tenant_id, limit=500, offset=0)
        second = self.service.pilot_store.list_readings(
            tenant_id, limit=500, offset=500)
        return first + second

    def full_audit(self, tenant_id):
        first = self.service.pilot_store.list_audit(
            tenant_id, limit=500, offset=0)
        second = self.service.pilot_store.list_audit(
            tenant_id, limit=500, offset=500)
        return first + second

    def walk(self, path, cookie, limit, total):
        items = []
        offsets = []
        for offset in range(0, total + limit, limit):
            separator = '&' if '?' in path else '?'
            result = self.get(
                f'{path}{separator}limit={limit}&offset={offset}', cookie)
            self.assertEqual(result.status, 200, result.text[:300])
            self.assertEqual(set(result.payload), {'items', 'count'})
            self.assertEqual(result.payload['count'], len(result.payload['items']))
            if offset < total:
                offsets.append(offset)
            items.extend(result.payload['items'])
            if not result.payload['items']:
                break
        return items, offsets

    def assert_fixed_pagination_error(self, result, expected_error):
        self.assertEqual(result.status, 422, (result.status, result.text[:300]))
        self.assertEqual(set(result.payload), {'error', 'request_id'})
        self.assertEqual(result.payload['error'], expected_error)
        request_id = result.headers.get('X-Request-ID')
        self.assertRegex(request_id or '', r'^[0-9a-f]{32}$')
        self.assertEqual(result.payload['request_id'], request_id)
        self.assertNotIn('Set-Cookie', result.headers)
        blob = result.text
        for marker in (
                SENTINEL, PASSWORD_A, PASSWORD_B, self.token_a, self.token_b,
                TOKEN_A, TOKEN_B, 'session_cookie', 'Traceback', 'File "',
                'sqlite3', 'OperationalError', 'RuntimeError', 'SELECT ',
                '<script>'):
            self.assertNotIn(marker, blob)
        lower = blob.lower()
        for marker in ('password', 'token=', 'secret='):
            self.assertNotIn(marker, lower)

    def test_defaults_page_param_and_unpaginated_sites_actual_behaviour(self):
        # Defaults: readings limit=100, audit limit=200. count is page length,
        # not total; auth_entries is fixed and not affected by limit/offset.
        readings_default = self.get(
            '/api/pilot/readings', self.cookie_a)
        self.assertEqual(readings_default.status, 200)
        self.assertEqual(set(readings_default.payload), {'items', 'count'})
        self.assertEqual(readings_default.payload['count'], 100)
        self.assertEqual(len(readings_default.payload['items']), 100)
        readings_explicit = self.get(
            '/api/pilot/readings?limit=100&offset=0', self.cookie_a)
        self.assertEqual(
            [item['id'] for item in readings_default.payload['items']],
            [item['id'] for item in readings_explicit.payload['items']])
        readings_max_page = self.get(
            '/api/pilot/readings?limit=500&offset=0', self.cookie_a)
        self.assertEqual(readings_max_page.payload['count'], 500)
        self.assertLess(readings_max_page.payload['count'], 505)

        audit_default = self.get('/api/pilot/audit', self.cookie_a)
        self.assertEqual(audit_default.status, 200)
        self.assertEqual(set(audit_default.payload), {'items', 'auth_entries'})
        self.assertEqual(len(audit_default.payload['items']), 200)
        self.assertNotIn('count', audit_default.payload)
        audit_explicit = self.get(
            '/api/pilot/audit?limit=200&offset=0', self.cookie_a)
        self.assertEqual(
            [item['id'] for item in audit_default.payload['items']],
            [item['id'] for item in audit_explicit.payload['items']])
        audit_limit_one = self.get(
            '/api/pilot/audit?limit=1&offset=10', self.cookie_a)
        self.assertEqual(len(audit_limit_one.payload['items']), 1)
        self.assertEqual(
            audit_limit_one.payload['auth_entries'],
            audit_default.payload['auth_entries'])
        audit_limit_500 = self.get(
            '/api/pilot/audit?limit=500&offset=0', self.cookie_a)
        self.assertEqual(len(audit_limit_500.payload['items']), 500)
        self.assertEqual(
            audit_limit_500.payload['auth_entries'],
            audit_default.payload['auth_entries'])

        # Page param is silently ignored: `page` does not offset or error; it
        # returns the same first page as offset=0. page_size is also ignored.
        for path, base_path in (
                ('/api/pilot/readings?page=3&limit=7',
                 '/api/pilot/readings?limit=7&offset=0'),
                ('/api/pilot/readings?page=3&page_size=1&limit=7',
                 '/api/pilot/readings?limit=7&offset=0'),
                ('/api/pilot/audit?page=3&limit=7',
                 '/api/pilot/audit?limit=7&offset=0'),
                ('/api/pilot/feedback?page=3&limit=1',
                 '/api/pilot/feedback?limit=1&offset=0'),
                ('/api/pilot/invites?page=3&limit=1',
                 '/api/pilot/invites?limit=1&offset=0'),
        ):
            with self.subTest(page_ignored=path):
                first = self.get(path, self.cookie_a)
                second = self.get(base_path, self.cookie_a)
                self.assertEqual(first.status, 200, first.text[:200])
                self.assertEqual(second.status, 200, second.text[:200])
                self.assertEqual(
                    [item.get('id') for item in first.payload.get('items', [])],
                    [item.get('id') for item in second.payload.get('items', [])])
                if 'count' in first.payload:
                    self.assertEqual(
                        first.payload.get('count'), second.payload.get('count'))
                if path.startswith('/api/pilot/invites'):
                    # Invites include a current evaluated_at timestamp; compare
                    # paginated items/count only, not that server clock field.
                    continue
                if path.startswith('/api/pilot/audit'):
                    self.assertEqual(
                        first.payload.get('auth_entries'),
                        second.payload.get('auth_entries'))
                else:
                    self.assertEqual(first.payload, second.payload)
        # Unknown page param does not turn into a 422 or end-of-data page.
        page_two = self.get('/api/pilot/readings?page=2', self.cookie_a)
        self.assertEqual(page_two.status, 200)
        self.assertEqual(
            [item['id'] for item in page_two.payload['items']],
            [item['id'] for item in readings_default.payload['items']])

        # /api/pilot/sites has NO pagination: limit/offset/page are ignored and
        # all own-tenant sites are returned sorted by site_id; invalid values
        # are silently ignored rather than rejected.
        sites_plain = self.get('/api/pilot/sites', self.cookie_a)
        sites_query = self.get(
            '/api/pilot/sites?limit=0&offset=-1&page=abc', self.cookie_a)
        self.assertEqual(sites_plain.status, 200)
        self.assertEqual(sites_query.status, 200)
        self.assertEqual(sites_plain.payload, sites_query.payload)
        self.assertEqual(
            [item['site_id'] for item in sites_plain.payload['items']],
            ['a569-site-a', 'a569-site-b'])
        self.assertEqual(sites_plain.payload['count'], 2)
        sites_b = self.get(
            '/api/pilot/sites?limit=1&offset=1&page=2', self.cookie_b)
        self.assertEqual(sites_b.status, 200)
        self.assertEqual(
            [item['site_id'] for item in sites_b.payload['items']],
            ['a569-site-a', 'a569-site-b'])
        self.assertEqual(sites_b.payload['count'], 2)

    def test_limit_offset_bounds_reject_bad_values_with_fixed_secret_free_errors(self):
        limit_bad = (
            '0', '-1', '501', '1000000', 'abc', '1.5', '', '%2B1', '+1',
            '0000000000001', quote('١'),
        )
        offset_bad = (
            '-1', '100001', '1000000', 'abc', '1.5', '', '%2B0', '+0',
            '0000000000000',
        )
        for route in (
                '/api/pilot/readings', '/api/pilot/audit',
                '/api/pilot/feedback', '/api/pilot/invites'):
            for raw in limit_bad:
                path = (
                    f'{route}?limit={raw}&offset=0&token={SENTINEL}')
                with self.subTest(route=route, bad_limit=raw):
                    result = self.get(path, self.cookie_a)
                    self.assert_fixed_pagination_error(result, LIMIT_ERROR)
            for raw in offset_bad:
                path = (
                    f'{route}?limit=1&offset={raw}&token={SENTINEL}')
                with self.subTest(route=route, bad_offset=raw):
                    result = self.get(path, self.cookie_a)
                    self.assert_fixed_pagination_error(result, OFFSET_ERROR)
            with self.subTest(route=route, duplicate_limit=True):
                result = self.get(
                    f'{route}?limit=1&limit=2&token={SENTINEL}',
                    self.cookie_a)
                self.assert_fixed_pagination_error(result, LIMIT_ERROR)
            with self.subTest(route=route, duplicate_offset=True):
                result = self.get(
                    f'{route}?offset=0&offset=1&token={SENTINEL}',
                    self.cookie_a)
                self.assert_fixed_pagination_error(result, OFFSET_ERROR)
            with self.subTest(route=route, script_value=True):
                result = self.get(
                    f'{route}?limit={quote("<script>" + SENTINEL, safe="")}',
                    self.cookie_a)
                self.assert_fixed_pagination_error(result, LIMIT_ERROR)

        # Valid exact boundaries are accepted (no off-by-one):
        # limit 1..500 and offset 0..100000. Out-of-range is rejected above.
        for route in (
                '/api/pilot/readings', '/api/pilot/audit',
                '/api/pilot/feedback', '/api/pilot/invites'):
            for suffix in (
                    'limit=1&offset=0',
                    'limit=500&offset=0',
                    'limit=500&offset=100000'):
                with self.subTest(route=route, boundary=suffix):
                    result = self.get(f'{route}?{suffix}', self.cookie_a)
                    self.assertEqual(result.status, 200, result.text[:300])
                    self.assertIsInstance(result.payload, dict)
                    self.assertIn('items', result.payload)
                    if route != '/api/pilot/audit':
                        self.assertEqual(
                            result.payload['count'],
                            len(result.payload['items']))

        # Exact HTTP precedence: auth (401) runs before query validation, so a
        # malformed query with no cookie gets the generic sign-in error only.
        unauth = self.get(
            f'/api/pilot/readings?limit=abc&token={SENTINEL}', '')
        self.assertEqual(unauth.status, 401)
        self.assertEqual(set(unauth.payload), {'error', 'request_id'})
        self.assertEqual(
            unauth.payload['error'],
            'Sign in with a pilot account to continue.')
        self.assertNotIn(SENTINEL, unauth.text)
        self.assertNotIn('Traceback', unauth.text)

    def test_store_clamping_vs_http_strict_rejection_actual_difference(self):
        full_readings = self.full_readings(self.tenant_a)
        self.assertEqual(len(full_readings), 505)
        full_audit = self.full_audit(self.tenant_a)
        self.assertEqual(len(full_audit), 505)

        # Underlying store clamps direct Python int arguments instead of
        # rejecting them: limit<1 -> 1, limit>500 -> 500, offset<0 -> 0,
        # offset>100000 -> 100000. It does not accept non-numeric strings.
        self.assertEqual(
            [item['id'] for item in self.service.pilot_store.list_readings(
                self.tenant_a, limit=0, offset=-10)],
            [full_readings[0]['id']])
        self.assertEqual(
            [item['id'] for item in self.service.pilot_store.list_readings(
                self.tenant_a, limit=-100, offset=-1)],
            [full_readings[0]['id']])
        self.assertEqual(
            len(self.service.pilot_store.list_readings(
                self.tenant_a, limit=9999)), 500)
        self.assertEqual(
            self.service.pilot_store.list_readings(
                self.tenant_a, limit=500, offset=100000), [])
        self.assertEqual(
            [item['id'] for item in self.service.pilot_store.list_audit(
                self.tenant_a, limit=0, offset=-10)],
            [full_audit[0]['id']])
        self.assertEqual(
            len(self.service.pilot_store.list_audit(
                self.tenant_a, limit=9999)), 500)
        self.assertEqual(
            self.service.pilot_store.list_audit(
                self.tenant_a, limit=500, offset=100000), [])
        with self.assertRaises(ValueError):
            self.service.pilot_store.list_readings(
                self.tenant_a, limit='abc')
        with self.assertRaises(ValueError):
            self.service.pilot_store.list_audit(
                self.tenant_a, offset='abc')

        # HTTP never clamps: the same out-of-range values are fixed 422s.
        for path, expected in (
                ('/api/pilot/readings?limit=0', LIMIT_ERROR),
                ('/api/pilot/readings?limit=501', LIMIT_ERROR),
                ('/api/pilot/readings?limit=9999', LIMIT_ERROR),
                ('/api/pilot/readings?offset=-10', OFFSET_ERROR),
                ('/api/pilot/readings?offset=100001', OFFSET_ERROR),
                ('/api/pilot/audit?limit=0', LIMIT_ERROR),
                ('/api/pilot/audit?offset=-1', OFFSET_ERROR),
        ):
            with self.subTest(http_reject=path):
                self.assert_fixed_pagination_error(
                    self.get(path, self.cookie_a), expected)

    def test_page_walk_stable_ordering_and_tenant_isolation(self):
        full_a = self.full_readings(self.tenant_a)
        full_a_ids = [item['id'] for item in full_a]
        self.assertEqual(len(full_a_ids), 505)
        self.assertEqual(len(set(full_a_ids)), 505)

        # Same-instant tie group (first 10 inserted) appears at the oldest end
        # in deterministic rowid DESC (reverse insertion) order across pages.
        self.assertEqual(
            full_a_ids[-10:], list(reversed(self.ids_a_insert[:10])))

        walked_a, offsets_a = self.walk(
            '/api/pilot/readings', self.cookie_a, 73, 505)
        self.assertEqual(
            [item['id'] for item in walked_a], full_a_ids)
        self.assertEqual(offsets_a, list(range(0, 505, 73)))
        self.assertTrue(all(item['tenant_id'] == self.tenant_a
                            for item in walked_a))
        self.assertFalse(self.ids_b_set & {item['id'] for item in walked_a})
        # Repeated same page is byte-for-byte stable.
        page_repeat_1 = self.get(
            '/api/pilot/readings?limit=37&offset=111', self.cookie_a)
        page_repeat_2 = self.get(
            '/api/pilot/readings?limit=37&offset=111', self.cookie_a)
        self.assertEqual(page_repeat_1.text, page_repeat_2.text)
        self.assertEqual(
            [item['id'] for item in page_repeat_1.payload['items']],
            full_a_ids[111:148])
        # Past-end pages are empty with count=0, not errors.
        past_end = self.get(
            '/api/pilot/readings?limit=500&offset=100000', self.cookie_a)
        self.assertEqual(past_end.status, 200)
        self.assertEqual(past_end.payload, {'items': [], 'count': 0})

        # Tenant B page walk sees only B rows and its own full ordering.
        full_b = self.full_readings(self.tenant_b)
        full_b_ids = [item['id'] for item in full_b]
        self.assertEqual(len(full_b_ids), 7)
        self.assertEqual(
            full_b_ids[-3:], list(reversed(self.ids_b_insert[:3])))
        walked_b, _ = self.walk(
            '/api/pilot/readings', self.cookie_b, 3, 7)
        self.assertEqual([item['id'] for item in walked_b], full_b_ids)
        self.assertTrue(all(item['tenant_id'] == self.tenant_b
                            for item in walked_b))
        self.assertFalse(self.ids_a_set & {item['id'] for item in walked_b})

        # Site-filter pages stay tenant-scoped even with identical site labels.
        site_a_full = self.service.pilot_store.list_readings(
            self.tenant_a, 'a569-site-a', limit=500, offset=0)
        self.assertEqual(len(site_a_full), 253)
        site_a_walked, _ = self.walk(
            '/api/pilot/readings?site_id=a569-site-a',
            self.cookie_a, 100, 253)
        self.assertEqual(
            [item['id'] for item in site_a_walked],
            [item['id'] for item in site_a_full])
        self.assertTrue(all(item['site_id'] == 'a569-site-a'
                            and item['tenant_id'] == self.tenant_a
                            for item in site_a_walked))
        site_b = self.get(
            '/api/pilot/readings?site_id=a569-site-a&limit=500', self.cookie_b)
        self.assertEqual(site_b.status, 200)
        self.assertEqual(site_b.payload['count'], 4)
        self.assertTrue(all(item['tenant_id'] == self.tenant_b
                            for item in site_b.payload['items']))

        # Audit items page walk: id DESC order matches store, stable, isolated.
        audit_a_full = self.full_audit(self.tenant_a)
        audit_a_ids = [item['id'] for item in audit_a_full]
        self.assertEqual(len(audit_a_ids), 505)
        self.assertEqual(audit_a_ids, sorted(audit_a_ids, reverse=True))
        audit_walk = []
        for offset in range(0, 505, 89):
            result = self.get(
                f'/api/pilot/audit?limit=89&offset={offset}', self.cookie_a)
            self.assertEqual(result.status, 200)
            self.assertEqual(set(result.payload), {'items', 'auth_entries'})
            audit_walk.extend(result.payload['items'])
            self.assertTrue(all(item['tenant_id'] == self.tenant_a
                                for item in result.payload['items']))
        self.assertEqual([item['id'] for item in audit_walk], audit_a_ids)
        audit_b_full = self.full_audit(self.tenant_b)
        self.assertEqual(len(audit_b_full), 7)
        audit_b_ids = [item['id'] for item in audit_b_full]
        audit_b_walk = []
        for offset in range(0, 7, 2):
            result = self.get(
                f'/api/pilot/audit?limit=2&offset={offset}', self.cookie_b)
            self.assertEqual(result.status, 200)
            audit_b_walk.extend(result.payload['items'])
        self.assertEqual([item['id'] for item in audit_b_walk], audit_b_ids)
        self.assertFalse(
            {item['id'] for item in audit_walk}
            & {item['id'] for item in audit_b_walk})


if __name__ == '__main__':
    unittest.main()
