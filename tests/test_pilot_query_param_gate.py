"""A619 pilot duplicate/conflicting query-parameter honesty gate.

BACKEND/TESTS/DOCS ONLY, synthetic local loopback HTTP + temp SQLite only.
**NOT YET READY FOR PILOTS** retained.

Audit first (read-only): existing gates already cover pilot list pagination
bounds/order and many single-parameter invalid cases (A45, A83, A158, A483,
A569, A600-series and options tests). This file adds only the query-parameter
honesty proof requested by A619: duplicate same/different values, conflicting
pagination/filter parameters, empty/blank and oversized values, percent-encoded
and unicode values, semicolon-separated attempts, unknown parameters, query
parameters on POST/DELETE mutation routes, unauthenticated/own/foreign-tenant
access, fixed secret-free JSON errors/no HTML, and GET query non-mutation.

Observed actual server behaviour asserted below (not changed by this lane):
- ``pilot_query_int``/``pilot_query_choice``/``parse_options_query`` and
  export-id validation **reject** duplicate/blank/non-ASCII/oversized/invalid
  values with fixed generic 422 errors; duplicates are never first/last-wins.
- Valid percent-encoded ASCII values decode and are accepted as their literal
  value (e.g. ``limit=%31`` is limit 1; ``site_id=%73ite%2Da`` is ``site-a``;
  ``status=%6Eew`` is ``new``; ``integrity=%31`` is integrity 1).
- Unicode digits/names/filters are either rejected (numeric/enum params) or
  treated as a literal filter value (site_id search returns empty 200, existing
  unicode site name matches exact). Invalid UTF-8 in ``site_id`` becomes the
  replacement character and returns empty 200; oversize/control site_id keeps
  fixed 404 ``Site not found``.
- Semicolon is **not** a query separator in Python's ``parse_qs`` default:
  numeric/enum/export/options values containing ``;`` are rejected 422; a
  semicolon in ``site_id`` is treated as a literal value and returns empty 200
  (documented residual, no cross-tenant effect).
- Unknown query parameters (including duplicate ``page``/``page_size``/``foo``)
  are silently ignored on query-capable routes; the 12-character-leading-zero
  integer ``000000000001`` is accepted as 1 while 13 digits is rejected by the
  length bound.
- ``integrity``/``verify`` flags accept ``1``/``true``/``yes`` case-insensitively
  and strip surrounding whitespace; duplicate/conflicting flags are rejected.
- Query parameters on POST/DELETE pilot routes are ignored (request body and
  URL path stay authoritative); a valid body still succeeds/mutates only its
  own tenant and never redirects to query values. This is documented as a
  residual because query parameters on mutation routes are not validated.
- Query-capable GET list/audit/runway/invalid-export paths do not mutate
  readings/feedback/invites/audit rows. A successful ``GET /api/pilot/export.csv``
  appends a ``data_export_all`` audit row and usage events by pre-existing
  design even with unknown query params; that is recorded as a residual, not
  a query-parameter bypass.
"""
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.parse import quote

from corridor_lifeline import feedback_loop
from corridor_lifeline.mining_server import MiningService

ACCESS_TOKEN = 'a' * 32
EMAIL_A = 'a619.synthetic.alpha@example.invalid'
EMAIL_B = 'a619.synthetic.bravo@example.invalid'
PASSWORD_A = 'synthetic-a619-alpha-password-1'
PASSWORD_B = 'synthetic-a619-bravo-password-2'
SENTINEL = 'A619-SYNTHETIC-QUERY-SENTINEL-7c1e'
LIST_ROUTES = (
    '/api/pilot/readings',
    '/api/pilot/audit',
    '/api/pilot/feedback',
    '/api/pilot/invites',
)
LIMIT_ERROR = 'Invalid limit; use an integer from 1 to 500'
OFFSET_ERROR = 'Invalid offset; use an integer from 0 to 100000'
SITE_DUP_ERROR = 'Invalid site_id filter; use one value'
SITE_NOT_FOUND = 'Site not found'
INTEGRITY_ERROR = 'Invalid integrity flag; use integrity=1'
STATUS_FEEDBACK_ERROR = (
    'Invalid status filter; use new, triaged, actioned or closed')
CATEGORY_FEEDBACK_ERROR = (
    'Invalid category filter; use bug, feature, improvement, question or other')
STATUS_INVITE_ERROR = (
    'Invalid status filter; use active, expired, accepted or revoked')
ROLE_INVITE_ERROR = 'Invalid role filter; use admin or member'
EXPORT_ID_ERROR = 'Invalid export request id'
UNAUTH_ERROR = 'Sign in with a pilot account to continue.'
STACK_MARKERS = (
    'Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError',
    'SELECT ', 'INSERT ', '<html', '<!DOCTYPE', '<script',
)


class Response:
    __slots__ = ('status', 'payload', 'headers', 'raw', 'text')

    def __init__(self, status, payload, headers, raw, text):
        self.status = status
        self.payload = payload
        self.headers = headers
        self.raw = raw
        self.text = text


class PilotQueryParamGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a619-')
        self.addCleanup(self.tmp.cleanup)
        self.service = MiningService(
            self.tmp.name, ACCESS_TOKEN, pilot_only=True, auth_iterations=1000)
        self.addCleanup(self.service.close)
        self.server = ThreadingHTTPServer(
            ('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)
        self.port = self.server.server_port
        self.host = f'127.0.0.1:{self.port}'
        self.base = f'http://{self.host}'
        self.now = datetime.now(timezone.utc).replace(microsecond=0)
        self.base_time = self.now - timedelta(hours=2)
        self.tenant_a = self.service.auth.create_tenant('A619 Synthetic Alpha')
        self.tenant_b = self.service.auth.create_tenant('A619 Synthetic Bravo')
        self.service.auth.create_user(
            self.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        self.service.auth.create_user(
            self.tenant_b, EMAIL_B, PASSWORD_B, 'admin')
        self.alias_a = self.service._pilot_module_tenant_key(self.tenant_a)
        self.alias_b = self.service._pilot_module_tenant_key(self.tenant_b)

        self.a_ids = self._seed_readings(
            self.tenant_a, EMAIL_A,
            (('site-a', 0, 185000), ('shared', 1, 190000),
             ('site-unicode-é', 2, 195000)))
        self.b_ids = self._seed_readings(
            self.tenant_b, EMAIL_B,
            (('site-b', 0, 220000), ('shared', 1, 225000)))
        self.a_reading_by_site = {
            'site-a': self.a_ids[0], 'shared': self.a_ids[1],
            'site-unicode-é': self.a_ids[2]}
        self.b_reading_by_site = {
            'site-b': self.b_ids[0], 'shared': self.b_ids[1]}

        with patch.object(
                feedback_loop, '_stamp',
                return_value=(self.base_time + timedelta(minutes=5)).isoformat()):
            record_a = self.service.feedback_store.create_feedback(
                self.tenant_a,
                {'category': 'bug', 'title': 'A619 Synthetic Alpha',
                 'message': 'synthetic a619 alpha feedback'},
                actor=EMAIL_A)
            record_b = self.service.feedback_store.create_feedback(
                self.tenant_b,
                {'category': 'feature', 'title': 'A619 Synthetic Bravo',
                 'message': 'synthetic a619 bravo feedback'},
                actor=EMAIL_B)
        self.feedback_a_id = record_a['id']
        self.feedback_b_id = record_b['id']

        self.invite_a_member_id = self._seed_invite(
            self.alias_a, 'inv_' + 'a' * 24, 'member', EMAIL_A)
        self.invite_a_admin_id = self._seed_invite(
            self.alias_a, 'inv_' + 'c' * 24, 'admin', EMAIL_A)
        self.invite_b_member_id = self._seed_invite(
            self.alias_b, 'inv_' + 'b' * 24, 'member', EMAIL_B)

        self.cookie_a = self._login(EMAIL_A, PASSWORD_A)
        self.cookie_b = self._login(EMAIL_B, PASSWORD_B)

    def _stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def _seed_readings(self, tenant, email, rows):
        readings = [{
            'site_id': site_id,
            'measured_at': (
                self.base_time + timedelta(minutes=index)).isoformat(),
            'tank_capacity_l': 500000, 'fuel_level_l': level,
            'burn_lph': 4200, 'reserve_l': 50000,
        } for site_id, index, level in rows]
        stored = self.service.pilot_store.insert_readings(
            tenant, readings, actor=email, source='manual')
        return [item['reading']['id'] for item in stored]

    def _seed_invite(self, alias, invite_id, role, actor):
        result = self.service.pilot_invites.create_invite(
            alias, role=role, invite_id=invite_id, actor=actor,
            at=self.base_time + timedelta(minutes=6))
        return result['invite']['invite_id']

    def _request(self, method, path, *, cookie='', body=None):
        headers = {
            'Host': self.host,
            'Origin': self.base,
            'X-AtlasIQ-Token': self.service.csrf,
            'Accept': 'application/json',
        }
        if cookie:
            headers['Cookie'] = cookie
        payload = None
        if body is not None:
            payload = json.dumps(body).encode('utf-8')
            headers['Content-Type'] = 'application/json'
        connection = HTTPConnection('127.0.0.1', self.port, timeout=10)
        try:
            connection.request(method, path, body=payload, headers=headers)
            response = connection.getresponse()
            raw = response.read()
            status = response.status
            header_items = response.getheaders()
        finally:
            connection.close()
        response_headers = {
            key.lower(): value for key, value in header_items}
        text = raw.decode('utf-8', 'replace')
        payload_obj = None
        ctype = response_headers.get('content-type', '')
        if 'json' in ctype.split(';', 1)[0]:
            payload_obj = json.loads(text) if text else None
        return Response(status, payload_obj, response_headers, raw, text)

    def _login(self, email, password):
        response = self._request(
            'POST', '/api/pilot/login',
            body={'email': email, 'password': password})
        self.assertEqual(response.status, 200, response.text[:300])
        return response.headers['set-cookie'].split(';', 1)[0]

    def _get(self, path, cookie=None):
        return self._request(
            'GET', path,
            cookie=self.cookie_a if cookie is None else cookie)

    def _secret_markers(self):
        return (
            PASSWORD_A, PASSWORD_B, self.service.csrf,
            self.cookie_a.split('=', 1)[1], self.cookie_b.split('=', 1)[1],
            self.tmp.name, SENTINEL,
        )

    def _assert_no_leak(self, response, extra=()):
        blob = response.text + json.dumps(
            response.payload, sort_keys=True, ensure_ascii=False)
        for marker in (*self._secret_markers(), *STACK_MARKERS, *extra):
            self.assertNotIn(marker, blob)

    def _assert_fixed_error(self, response, status, error, extra=()):
        self.assertEqual(response.status, status, response.text[:400])
        self.assertIsInstance(response.payload, dict, response.text[:400])
        self.assertEqual(set(response.payload), {'error', 'request_id'})
        self.assertEqual(response.payload['error'], error)
        request_id = response.payload['request_id']
        self.assertRegex(request_id, r'^[0-9a-f]{32}$')
        self.assertEqual(response.headers.get('x-request-id'), request_id)
        self.assertEqual(
            response.headers.get('content-type', '').split(';', 1)[0],
            'application/json')
        self.assertNotIn('set-cookie', response.headers)
        self._assert_no_leak(response, extra=(
            EMAIL_A, EMAIL_B, self.tenant_a, self.tenant_b, *extra))

    def _state(self):
        return {
            'readings_a': [
                (item['id'], item['site_id'], item['fuel_level_l'])
                for item in self.service.pilot_store.list_readings(
                    self.tenant_a, limit=500, offset=0)],
            'readings_b': [
                (item['id'], item['site_id'], item['fuel_level_l'])
                for item in self.service.pilot_store.list_readings(
                    self.tenant_b, limit=500, offset=0)],
            'feedback_a': [
                (item['id'], item['category'], item['status'], item['message'])
                for item in self.service.feedback_store.list_feedback(
                    self.tenant_a, limit=500, offset=0)],
            'feedback_b': [
                (item['id'], item['category'], item['status'], item['message'])
                for item in self.service.feedback_store.list_feedback(
                    self.tenant_b, limit=500, offset=0)],
            'invites_a': [
                (item['invite_id'], item.get('role'), item.get('status'))
                for item in self.service.pilot_invites.list_invites(
                    self.alias_a, limit=500, offset=0)['items']],
            'invites_b': [
                (item['invite_id'], item.get('role'), item.get('status'))
                for item in self.service.pilot_invites.list_invites(
                    self.alias_b, limit=500, offset=0)['items']],
            'audit_a': [
                item['id'] for item in self.service.pilot_store.list_audit(
                    self.tenant_a, limit=500, offset=0)],
            'audit_b': [
                item['id'] for item in self.service.pilot_store.list_audit(
                    self.tenant_b, limit=500, offset=0)],
        }

    def test_duplicate_query_params_rejected_with_fixed_secret_free_errors(self):
        # Duplicate pagination values (same or different) are rejected on all
        # four paginated pilot list routes; neither first nor last wins.
        for route in LIST_ROUTES:
            for query, expected in (
                    ('limit=1&limit=1', LIMIT_ERROR),
                    ('limit=1&limit=2', LIMIT_ERROR),
                    ('offset=0&offset=0', OFFSET_ERROR),
                    ('offset=0&offset=1', OFFSET_ERROR)):
                with self.subTest(route=route, query=query):
                    response = self._get(
                        f'{route}?{query}&probe={SENTINEL}')
                    self._assert_fixed_error(response, 422, expected)

        # Duplicate filter values are rejected too, not silently first/last.
        filter_cases = (
            ('/api/pilot/readings',
             'site_id=site-a&site_id=site-a', SITE_DUP_ERROR),
            ('/api/pilot/readings',
             'site_id=shared&site_id=site-a', SITE_DUP_ERROR),
            ('/api/pilot/feedback',
             'status=new&status=new', STATUS_FEEDBACK_ERROR),
            ('/api/pilot/feedback',
             'category=bug&category=bug', CATEGORY_FEEDBACK_ERROR),
            ('/api/pilot/invites',
             'status=active&status=active', STATUS_INVITE_ERROR),
            ('/api/pilot/invites',
             'role=member&role=member', ROLE_INVITE_ERROR),
            ('/api/pilot/audit',
             'integrity=1&integrity=1', INTEGRITY_ERROR),
            ('/api/pilot/audit',
             'integrity=1&verify=1', INTEGRITY_ERROR),
        )
        for route, query, expected in filter_cases:
            with self.subTest(route=route, query=query):
                response = self._get(
                    f'{route}?{query}&probe={SENTINEL}')
                self._assert_fixed_error(response, 422, expected)

    def test_conflicting_pagination_filters_and_unknown_params_actual_behaviour(self):
        # Known page/page_size are ignored; offset is honoured, so the extra
        # unknown keys do not change the response and are never echoed.
        base = self._get('/api/pilot/readings?limit=1&offset=1')
        self.assertEqual(base.status, 200, base.text[:300])
        for query in (
                'limit=1&offset=1&page=9&page_size=2',
                'limit=1&offset=1&foo=bar&foo=baz',
                f'limit=1&offset=1&page=1&page=2&probe={SENTINEL}'):
            with self.subTest(query=query):
                response = self._get(f'/api/pilot/readings?{query}')
                self.assertEqual(response.status, 200, response.text[:300])
                self.assertEqual(response.payload, base.payload)
                self._assert_no_leak(response)

        # Conflicting duplicate pagination + filter: duplicate pagination is
        # rejected before the valid filter can produce a 200 page.
        response = self._get(
            '/api/pilot/readings?limit=1&limit=2&site_id=shared&offset=1')
        self._assert_fixed_error(response, 422, LIMIT_ERROR)

        # Conflicting integrity flags are rejected even with ignored page/limit.
        response = self._get(
            '/api/pilot/audit?integrity=1&verify=1&page=2&limit=1')
        self._assert_fixed_error(response, 422, INTEGRITY_ERROR)

        # Valid combined filters still work; unknown/conflicting unknown keys
        # are ignored without changing the filtered result.
        feedback_new = self._get('/api/pilot/feedback?status=new&limit=500')
        self.assertEqual(feedback_new.status, 200)
        combined = self._get(
            '/api/pilot/feedback?status=new&category=bug&limit=500')
        self.assertEqual(combined.status, 200)
        self.assertEqual(combined.payload, feedback_new.payload)
        unknown = self._get(
            f'/api/pilot/feedback?status=new&bogus=1&bogus=2&probe={SENTINEL}&limit=500')
        self.assertEqual(unknown.status, 200)
        self.assertEqual(unknown.payload, feedback_new.payload)
        self._assert_no_leak(unknown)

        # Invite valid status+role filter works with an ignored page param.
        invites_base = self._get(
            '/api/pilot/invites?status=active&role=member&limit=500')
        invites_page = self._get(
            '/api/pilot/invites?status=active&role=member&page=1&limit=500')
        self.assertEqual(invites_base.status, 200)
        self.assertEqual(invites_page.status, 200)
        self.assertEqual(
            [item['invite_id'] for item in invites_page.payload['items']],
            [item['invite_id'] for item in invites_base.payload['items']])
        self.assertEqual(invites_page.payload['count'], invites_base.payload['count'])
        self.assertIn(self.invite_a_member_id,
                      [item['invite_id'] for item in invites_page.payload['items']])

        # Non-query pilot GET routes silently ignore duplicate/conflicting
        # query keys (actual behaviour documented as residual).
        sites_base = self._get('/api/pilot/sites')
        sites_query = self._get(
            f'/api/pilot/sites?limit=1&limit=2&site_id=site-a&site_id=shared&probe={SENTINEL}')
        self.assertEqual((sites_base.status, sites_query.status), (200, 200))
        self.assertEqual(sites_query.payload, sites_base.payload)
        self._assert_no_leak(sites_query)

        session_base = self._get('/api/pilot/session')
        session_query = self._get(
            f'/api/pilot/session?limit=1&limit=2&foo=bar&probe={SENTINEL}')
        self.assertEqual((session_base.status, session_query.status), (200, 200))
        self.assertEqual(session_query.payload, session_base.payload)
        self._assert_no_leak(session_query)

        summary_base = self._get('/api/pilot/feedback/summary')
        summary_query = self._get(
            f'/api/pilot/feedback/summary?status=new&status=closed&probe={SENTINEL}')
        self.assertEqual((summary_base.status, summary_query.status), (200, 200))
        self.assertEqual(summary_query.payload, summary_base.payload)
        self._assert_no_leak(summary_query)

    def test_list_route_empty_oversized_encoded_unicode_and_semicolon_values(self):
        # Empty/blank and oversized limit/offset rejected consistently.
        for route in LIST_ROUTES:
            for query, expected in (
                    ('limit=', LIMIT_ERROR),
                    ('limit=' + '9' * 13, LIMIT_ERROR),
                    ('offset=', OFFSET_ERROR)):
                with self.subTest(route=route, query=query):
                    response = self._get(f'{route}?{query}&probe={SENTINEL}')
                    self._assert_fixed_error(response, 422, expected)

        # Leading zeros: 12 chars accepted as 1; 13 chars rejected by length.
        leading_ok = self._get('/api/pilot/readings?limit=000000000001')
        limit_one = self._get('/api/pilot/readings?limit=1')
        self.assertEqual(leading_ok.status, 200)
        self.assertEqual(leading_ok.payload, limit_one.payload)
        leading_long = self._get('/api/pilot/readings?limit=0000000000001')
        self._assert_fixed_error(leading_long, 422, LIMIT_ERROR)

        # Percent-encoded ASCII digits decode and are accepted.
        encoded_one = self._get('/api/pilot/readings?limit=%31')
        encoded_three = self._get('/api/pilot/readings?limit=%33')
        self.assertEqual(encoded_one.status, 200)
        self.assertEqual(encoded_one.payload, limit_one.payload)
        self.assertEqual(encoded_three.status, 200)
        self.assertEqual(encoded_three.payload['count'], 3)
        self.assertEqual(
            {item['id'] for item in encoded_three.payload['items']},
            set(self.a_ids))

        # Signed/whitespace/unicode-digit limits are rejected 422 fixed.
        for raw in ('%2B1', '1%20', quote('١'), quote('１')):
            with self.subTest(limit=raw):
                response = self._get(
                    f'/api/pilot/readings?limit={raw}&probe={SENTINEL}')
                self._assert_fixed_error(response, 422, LIMIT_ERROR)

        # site_id blank keeps legacy all-sites behaviour; encoded and unicode
        # exact values work; nonexistent unicode/invalid UTF-8 return empty 200.
        all_readings = self._get('/api/pilot/readings?limit=500')
        self.assertEqual(all_readings.status, 200)
        blank = self._get('/api/pilot/readings?site_id=&limit=500')
        self.assertEqual(blank.status, 200)
        self.assertEqual(blank.payload, all_readings.payload)

        encoded_site = self._get('/api/pilot/readings?site_id=%73ite%2Da')
        self.assertEqual(encoded_site.status, 200)
        self.assertEqual(
            [item['id'] for item in encoded_site.payload['items']],
            [self.a_reading_by_site['site-a']])

        unicode_site = self._get(
            '/api/pilot/readings?site_id=' + quote('site-unicode-é'))
        self.assertEqual(unicode_site.status, 200)
        self.assertEqual(
            [item['id'] for item in unicode_site.payload['items']],
            [self.a_reading_by_site['site-unicode-é']])
        for raw in (quote('不存在'), '%FF'):
            missing = self._get(
                f'/api/pilot/readings?site_id={raw}&probe={SENTINEL}')
            self.assertEqual(missing.status, 200)
            self.assertEqual(missing.payload, {'items': [], 'count': 0})
            self._assert_no_leak(missing)

        # Oversize/control site_id keeps fixed 404 without echoing the input.
        for raw in ('s' * 129, '%01'):
            with self.subTest(site_id=raw):
                response = self._get(
                    f'/api/pilot/readings?site_id={raw}&probe={SENTINEL}')
                self._assert_fixed_error(response, 404, SITE_NOT_FOUND)

        # Semicolon is not a separator: numeric attempts reject 422; site_id
        # semicolon becomes a literal non-matching value -> empty 200 residual.
        for query in ('limit=1;limit=2', 'limit=1;offset=1'):
            with self.subTest(semicolon_limit=query):
                response = self._get(f'/api/pilot/readings?{query}')
                self._assert_fixed_error(response, 422, LIMIT_ERROR)
        semicolon_site = self._get(
            f'/api/pilot/readings?site_id=site-a;site_id=shared&probe={SENTINEL}')
        self.assertEqual(semicolon_site.status, 200)
        self.assertEqual(semicolon_site.payload, {'items': [], 'count': 0})
        self._assert_no_leak(semicolon_site)

        # Audit integrity flag: encoded/uppercase/yes accepted; blank and
        # semicolon combos rejected with fixed 422.
        audit_plain = self._get('/api/pilot/audit?limit=500')
        self.assertEqual(audit_plain.status, 200)
        self.assertNotIn('integrity', audit_plain.payload)
        for query in ('integrity=%31', 'integrity=TRUE', 'verify=yes'):
            with self.subTest(audit_flag=query):
                response = self._get(f'/api/pilot/audit?{query}')
                self.assertEqual(response.status, 200, response.text[:300])
                self.assertIn('integrity', response.payload)
        for query in ('integrity=', 'integrity=1;verify=1'):
            with self.subTest(audit_bad=query):
                response = self._get(f'/api/pilot/audit?{query}&probe={SENTINEL}')
                self._assert_fixed_error(response, 422, INTEGRITY_ERROR)

        # Feedback filters: encoded enum accepted; unicode/blank/semicolon 422.
        feedback_new = self._get('/api/pilot/feedback?status=new&limit=500')
        self.assertEqual(feedback_new.status, 200)
        encoded_status = self._get(
            '/api/pilot/feedback?status=%6Eew&limit=500')
        self.assertEqual(encoded_status.status, 200)
        self.assertEqual(encoded_status.payload, feedback_new.payload)
        for query, expected in (
                ('status=' + quote('néw'), STATUS_FEEDBACK_ERROR),
                ('category=', CATEGORY_FEEDBACK_ERROR),
                ('status=new;category=bug', STATUS_FEEDBACK_ERROR)):
            with self.subTest(feedback_query=query):
                response = self._get(
                    f'/api/pilot/feedback?{query}&probe={SENTINEL}')
                self._assert_fixed_error(response, 422, expected)

        # Invite filters: encoded enum accepted; unicode/blank/semicolon 422.
        invites_member = self._get(
            '/api/pilot/invites?role=member&limit=500')
        self.assertEqual(invites_member.status, 200)
        encoded_role = self._get(
            '/api/pilot/invites?role=%6Dember&limit=500')
        self.assertEqual(encoded_role.status, 200)
        self.assertEqual(
            [item['invite_id'] for item in encoded_role.payload['items']],
            [item['invite_id'] for item in invites_member.payload['items']])
        for query, expected in (
                ('role=' + quote('mémbre'), ROLE_INVITE_ERROR),
                ('role=', ROLE_INVITE_ERROR),
                ('role=member;status=active', ROLE_INVITE_ERROR)):
            with self.subTest(invite_query=query):
                response = self._get(
                    f'/api/pilot/invites?{query}&probe={SENTINEL}')
                self._assert_fixed_error(response, 422, expected)

    def test_export_and_runway_query_edges_actual_behaviour(self):
        # Both CSV export routes validate optional export_request_id strictly.
        for route in (
                '/api/pilot/export.csv',
                '/api/pilot/sites/site-a/export.csv'):
            for query in (
                    'export_request_id=',
                    'export_request_id=x&export_request_id=x',
                    'export_request_id=x&export_request_id=y',
                    'export_request_id=' + 'x' * 81,
                    'export_request_id=a;export_request_id=b'):
                with self.subTest(route=route, query=query):
                    response = self._get(
                        f'{route}?{query}&probe={SENTINEL}')
                    self._assert_fixed_error(response, 422, EXPORT_ID_ERROR)

        # Runway options: every duplicate is rejected with the same static
        # parameter-specific 422; blank/oversized/unicode/semicolon reject too.
        runway_dup_cases = (
            ('delivery_advance_hours=12&delivery_advance_hours=12',
             'Invalid delivery_advance_hours; use a number from 0 to 720'),
            ('safety_buffer_hours=1&safety_buffer_hours=2',
             'Invalid safety_buffer_hours; use a number from 0 to 168'),
            ('target_runway_hours=1&target_runway_hours=2',
             'Invalid target_runway_hours; use a number from 1 to 8760'),
            ('burn_reduction_pct=20&burn_reduction_pct=20',
             'Invalid burn_reduction_pct; use a number from 1 to 90'),
            ('topup_litres=5&topup_litres=5',
             'Invalid topup_litres; use a number from 1 to 10000000'),
        )
        for query, expected in runway_dup_cases:
            with self.subTest(runway_query=query):
                response = self._get(
                    f'/api/pilot/sites/site-a/runway?{query}&probe={SENTINEL}')
                self._assert_fixed_error(response, 422, expected)

        runway = '/api/pilot/sites/site-a/runway'
        for query, expected in (
                ('delivery_advance_hours=',
                 'Invalid delivery_advance_hours; use a number from 0 to 720'),
                ('target_runway_hours=' + '1' * 25,
                 'Invalid target_runway_hours; use a number from 1 to 8760'),
                ('burn_reduction_pct=' + quote('٢٠'),
                 'Invalid burn_reduction_pct; use a number from 1 to 90'),
                ('delivery_advance_hours=12;topup_litres=5',
                 'Invalid delivery_advance_hours; use a number from 0 to 720')):
            with self.subTest(runway_edge=query):
                response = self._get(
                    f'{runway}?{query}&probe={SENTINEL}')
                self._assert_fixed_error(response, 422, expected)

        baseline = self._get(runway)
        self.assertEqual(baseline.status, 200, baseline.text[:300])
        encoded = self._get(runway + '?burn_reduction_pct=%32%30')
        self.assertEqual(encoded.status, 200, encoded.text[:300])
        self.assertEqual(encoded.payload['headline'], baseline.payload['headline'])
        self.assertEqual(encoded.payload['options'], baseline.payload['options'])
        self.assertEqual(encoded.payload['runway'], baseline.payload['runway'])
        unknown = self._get(
            f'{runway}?foo=bar&foo=baz&probe={SENTINEL}')
        self.assertEqual(unknown.status, 200, unknown.text[:300])
        self.assertEqual(unknown.payload['options'], baseline.payload['options'])
        self.assertEqual(unknown.payload['headline'], baseline.payload['headline'])
        self._assert_no_leak(encoded)
        self._assert_no_leak(unknown)

    def test_unauthenticated_and_cross_tenant_query_behaviour_no_leaks(self):
        # Unauthenticated requests get the same fixed 401 before any query
        # validation and never see query echo, tenant data or cookies.
        unauth_paths = (
            f'/api/pilot/readings?limit=1&limit=2&site_id=shared&site_id=site-a&probe={SENTINEL}',
            f'/api/pilot/audit?integrity=1&verify=1&probe={SENTINEL}',
            f'/api/pilot/feedback?status=new&status=closed&probe={SENTINEL}',
            f'/api/pilot/invites?role=member&role=admin&probe={SENTINEL}',
            f'/api/pilot/export.csv?export_request_id=x&export_request_id=y&probe={SENTINEL}',
            f'/api/pilot/sites/site-a/runway?delivery_advance_hours=12&delivery_advance_hours=12&probe={SENTINEL}',
        )
        for path in unauth_paths:
            with self.subTest(unauth=path):
                response = self._get(path, cookie='')
                self._assert_fixed_error(
                    response, 401, UNAUTH_ERROR,
                    extra=(self.a_reading_by_site['shared'],
                           self.b_reading_by_site['shared'],
                           self.feedback_a_id, self.feedback_b_id,
                           self.invite_a_member_id, self.invite_b_member_id))

        a_markers = (
            self.tenant_a, EMAIL_A, self.feedback_a_id,
            self.a_reading_by_site['site-a'],
            self.a_reading_by_site['site-unicode-é'],
            self.invite_a_member_id, self.invite_a_admin_id, 'site-unicode-é',
        )
        b_markers = (
            self.tenant_b, EMAIL_B, self.feedback_b_id,
            self.b_reading_by_site['site-b'], self.invite_b_member_id,
        )

        # Foreign-tenant duplicate filter rejected without leaking A markers.
        for path, status_code, expected_error in (
                (f'/api/pilot/readings?site_id=shared&site_id=site-a&probe={SENTINEL}',
                 422, SITE_DUP_ERROR),
                ('/api/pilot/feedback?status=new&status=closed&probe=' + SENTINEL,
                 422, STATUS_FEEDBACK_ERROR),
                ('/api/pilot/invites?role=member&role=admin&probe=' + SENTINEL,
                 422, ROLE_INVITE_ERROR),
                ('/api/pilot/audit?integrity=1&verify=1&probe=' + SENTINEL,
                 422, INTEGRITY_ERROR)):
            with self.subTest(foreign_error=path):
                response = self._get(path, cookie=self.cookie_b)
                self._assert_fixed_error(
                    response, status_code, expected_error,
                    extra=(*a_markers, *b_markers))

        # B sees only its own rows/site data; A's same-named/extra rows are
        # never returned, even with blank/encoded/unknown tenant_id parameters.
        b_shared = self._get('/api/pilot/readings?site_id=shared&limit=500',
                             cookie=self.cookie_b)
        self.assertEqual(b_shared.status, 200)
        self.assertEqual(
            [item['id'] for item in b_shared.payload['items']],
            [self.b_reading_by_site['shared']])
        self.assertEqual(
            b_shared.payload['items'][0]['fuel_level_l'], 225000.0)
        for marker in a_markers:
            self.assertNotIn(marker, b_shared.text)

        b_blank = self._get('/api/pilot/readings?site_id=&limit=500',
                            cookie=self.cookie_b)
        self.assertEqual(b_blank.status, 200)
        self.assertEqual(
            {item['id'] for item in b_blank.payload['items']},
            set(self.b_ids))
        for marker in a_markers:
            self.assertNotIn(marker, b_blank.text)

        b_site_a = self._get('/api/pilot/readings?site_id=site-a&limit=500',
                             cookie=self.cookie_b)
        self.assertEqual(b_site_a.status, 200)
        self.assertEqual(b_site_a.payload, {'items': [], 'count': 0})

        b_inject = self._get(
            f'/api/pilot/readings?tenant_id={quote(self.tenant_a)}&limit=500',
            cookie=self.cookie_b)
        self.assertEqual(b_inject.status, 200)
        self.assertEqual(
            {item['id'] for item in b_inject.payload['items']},
            set(self.b_ids))
        for marker in a_markers:
            self.assertNotIn(marker, b_inject.text)

        b_feedback = self._get('/api/pilot/feedback?status=new&limit=500',
                               cookie=self.cookie_b)
        self.assertEqual(b_feedback.status, 200)
        self.assertEqual(
            [item['id'] for item in b_feedback.payload['items']],
            [self.feedback_b_id])
        for marker in a_markers:
            self.assertNotIn(marker, b_feedback.text)

        b_invites = self._get('/api/pilot/invites?role=member&limit=500',
                              cookie=self.cookie_b)
        self.assertEqual(b_invites.status, 200)
        self.assertEqual(
            [item['invite_id'] for item in b_invites.payload['items']],
            [self.invite_b_member_id])
        for marker in a_markers:
            self.assertNotIn(marker, b_invites.text)

        b_audit = self._get('/api/pilot/audit?limit=500', cookie=self.cookie_b)
        self.assertEqual(b_audit.status, 200)
        self.assertTrue(all(
            item['tenant_id'] == self.tenant_b
            for item in b_audit.payload['items']))
        for marker in a_markers:
            self.assertNotIn(marker, b_audit.text)

        # A cannot see B's rows/markers with own or injected tenant query.
        a_all = self._get(
            f'/api/pilot/readings?tenant_id={quote(self.tenant_b)}&limit=500')
        self.assertEqual(a_all.status, 200)
        self.assertEqual(
            {item['id'] for item in a_all.payload['items']},
            set(self.a_ids))
        for marker in b_markers:
            self.assertNotIn(marker, a_all.text)
        for response in (a_all, b_shared, b_blank, b_inject,
                         b_feedback, b_invites, b_audit):
            self._assert_no_leak(response)

    def test_get_query_requests_do_not_mutate_tenant_state(self):
        before = self._state()
        paths = (
            '/api/pilot/readings?limit=1&limit=2',
            '/api/pilot/readings?site_id=shared&site_id=site-a',
            '/api/pilot/readings?site_id=%73ite%2Da&limit=1',
            '/api/pilot/readings?site_id=site-a;site_id=shared',
            '/api/pilot/readings?site_id=&limit=500',
            '/api/pilot/audit?integrity=1&verify=1',
            '/api/pilot/audit?integrity=1&limit=500',
            '/api/pilot/feedback?status=new&status=closed',
            '/api/pilot/feedback?status=%6Eew&limit=500',
            '/api/pilot/invites?role=member&role=admin',
            '/api/pilot/invites?limit=1',
            '/api/pilot/sites?limit=1&limit=2',
            '/api/pilot/session?limit=1&limit=2',
            '/api/pilot/feedback/summary?status=new&status=closed',
            '/api/pilot/export.csv?export_request_id=x&export_request_id=y',
            '/api/pilot/sites/site-a/export.csv?export_request_id=',
            '/api/pilot/sites/site-a/runway?delivery_advance_hours=12&delivery_advance_hours=12',
            '/api/pilot/sites/site-a/runway?foo=bar&foo=baz',
        )
        for path in paths:
            with self.subTest(path=path):
                response = self._get(path + '&probe=' + SENTINEL
                                     if '?' in path else path + '?probe=' + SENTINEL)
                self.assertIn(response.status, (200, 422), response.text[:300])
                self._assert_no_leak(response)
        self.assertEqual(self._state(), before)

    def test_query_params_on_post_and_delete_routes_are_ignored(self):
        # POST readings: conflicting duplicate query keys are ignored; body
        # site_id is authoritative and only tenant A gets the new row.
        body = {
            'site_id': 'post-query-site',
            'measured_at': (
                self.base_time + timedelta(minutes=15)).isoformat(),
            'tank_capacity_l': 500000, 'fuel_level_l': 210000,
            'burn_lph': 4200, 'reserve_l': 50000,
        }
        post = self._request(
            'POST',
            f'/api/pilot/readings?limit=0&limit=1&site_id=evil&probe={SENTINEL}',
            cookie=self.cookie_a, body=body)
        self.assertEqual(post.status, 201, post.text[:400])
        self.assertEqual(post.payload['reading']['site_id'], 'post-query-site')
        self.assertEqual(post.payload['reading']['tenant_id'], self.tenant_a)
        self._assert_no_leak(post)
        check = self._get(
            '/api/pilot/readings?site_id=post-query-site&limit=500')
        self.assertEqual(check.status, 200)
        self.assertEqual(check.payload['count'], 1)
        self.assertEqual(
            check.payload['items'][0]['id'], post.payload['reading']['id'])
        a_evil = self._get('/api/pilot/readings?site_id=evil&limit=500')
        self.assertEqual(a_evil.payload, {'items': [], 'count': 0})
        b_all = self._get('/api/pilot/readings?limit=500',
                          cookie=self.cookie_b)
        self.assertEqual(
            {item['id'] for item in b_all.payload['items']},
            set(self.b_ids))

        # POST feedback: bogus duplicate query filters ignored; body creates
        # a new='new' bug and query cannot change status/category.
        fb_post = self._request(
            'POST',
            '/api/pilot/feedback?status=bogus&status=closed&category=feature&limit=0&limit=1',
            cookie=self.cookie_a,
            body={'category': 'bug', 'title': 'A619 post query',
                  'message': 'synthetic a619 post query feedback'})
        self.assertEqual(fb_post.status, 201, fb_post.text[:400])
        self.assertEqual(fb_post.payload['feedback']['status'], 'new')
        self.assertEqual(fb_post.payload['feedback']['category'], 'bug')
        self._assert_no_leak(fb_post)
        fb_list = self._get(
            '/api/pilot/feedback?category=bug&limit=500')
        self.assertIn(fb_post.payload['feedback']['id'],
                      [item['id'] for item in fb_list.payload['items']])
        fb_feature = self._get(
            '/api/pilot/feedback?category=feature&status=new&limit=500')
        self.assertNotIn(fb_post.payload['feedback']['id'],
                         [item['id'] for item in fb_feature.payload['items']])

        # POST invite: duplicate/conflicting role query ignored; body role wins.
        inv_post = self._request(
            'POST',
            '/api/pilot/invites?role=admin&role=member&status=bogus',
            cookie=self.cookie_a, body={'role': 'member'})
        self.assertEqual(inv_post.status, 201, inv_post.text[:400])
        self.assertEqual(inv_post.payload['invite']['role'], 'member')
        self._assert_no_leak(inv_post)
        inv_list = self._get(
            '/api/pilot/invites?role=member&limit=500')
        self.assertIn(inv_post.payload['invite']['invite_id'],
                      [item['invite_id'] for item in inv_list.payload['items']])

        # POST login query is ignored for better or worse: normal 200 session.
        login = self._request(
            'POST',
            f'/api/pilot/login?limit=0&limit=1&next=https://evil.invalid&probe={SENTINEL}',
            body={'email': EMAIL_A, 'password': PASSWORD_A})
        self.assertEqual(login.status, 200, login.text[:400])
        self.assertEqual(login.payload['status'], 'authenticated')
        self.assertEqual(login.payload['principal']['tenant_id'], self.tenant_a)
        self.assertNotIn('evil.invalid', login.text)
        new_cookie = login.headers['set-cookie'].split(';', 1)[0]

        # POST logout query ignored: session is revoked and cookie cleared.
        logout = self._request(
            'POST',
            f'/api/pilot/logout?limit=0&limit=1&probe={SENTINEL}',
            cookie=new_cookie)
        self.assertEqual(logout.status, 200, logout.text[:400])
        self.assertEqual(logout.payload, {'status': 'signed_out'})
        self._assert_no_leak(logout)
        after_logout = self._get('/api/pilot/session?foo=1', cookie=new_cookie)
        self._assert_fixed_error(after_logout, 401, UNAUTH_ERROR)

        # DELETE query params cannot redirect the URL-path target: conflicting
        # site_id/confirm query values are ignored, URL site + body confirm win.
        delete = self._request(
            'DELETE',
            f'/api/pilot/sites/post-query-site/readings?site_id=site-a&site_id=site-a&confirm=site-a&probe={SENTINEL}',
            cookie=self.cookie_a, body={'confirm': 'post-query-site'})
        self.assertEqual(delete.status, 200, delete.text[:400])
        self.assertEqual(delete.payload['site_id'], 'post-query-site')
        self.assertEqual(delete.payload['deleted_count'], 1)
        self._assert_no_leak(delete)
        site_a_after = self._get(
            '/api/pilot/readings?site_id=site-a&limit=500')
        self.assertEqual(site_a_after.status, 200)
        self.assertEqual(
            [item['id'] for item in site_a_after.payload['items']],
            [self.a_reading_by_site['site-a']])
        deleted_check = self._get(
            '/api/pilot/readings?site_id=post-query-site&limit=500')
        self.assertEqual(deleted_check.payload, {'items': [], 'count': 0})

    def test_export_get_unknown_query_is_ignored_and_audit_write_residual(self):
        # Unknown query params are ignored by GET /api/pilot/export.csv; the
        # successful CSV export still appends one data_export_all audit row by
        # pre-existing design (documented residual: not a read-only GET).
        before = self.service.pilot_store.list_audit(
            self.tenant_a, limit=500, offset=0)
        response = self._get(
            f'/api/pilot/export.csv?foo=bar&foo=baz&probe={SENTINEL}')
        self.assertEqual(response.status, 200, response.text[:300])
        self.assertTrue(
            response.headers.get('content-type', '').startswith('text/csv'))
        self.assertIn('site_id', response.text)
        self._assert_no_leak(response)
        after = self.service.pilot_store.list_audit(
            self.tenant_a, limit=500, offset=0)
        self.assertEqual(len(after), len(before) + 1)
        self.assertEqual(after[0]['action'], 'data_export_all')
        self.assertEqual(after[0]['tenant_id'], self.tenant_a)


if __name__ == '__main__':
    unittest.main()
