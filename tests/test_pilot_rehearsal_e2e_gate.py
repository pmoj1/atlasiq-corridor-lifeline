"""A547 synthetic end-to-end pilot rehearsal against the real in-process server.

One synthetic pilot rehearsal: tenant login, CSV readings ingestion for two
sites, runway + options reads, read-only agent/operator summary reads, audit
trail ordering/isolation, second-tenant isolation, and logout session
invalidation, with synthetic/modelled labels and not-yet-ready honesty retained
through the whole flow.

Synthetic temp private SQLite and loopback HTTP only; no real customers,
suppliers, roads, permits, contacts, secrets, email, network, provider, LLM,
deployment or sending calls. **NOT YET READY FOR PILOTS** retained.

Audit honesty note: existing backend contract (pinned by
``test_pilot_audit_export_isolation.py``/``test_pilot_audit_immutability.py``)
makes GET reads read-only and appends no audit rows. The rehearsal verifies the
ordered ``reading_csv_import`` ingestion rows and ``login_succeeded`` auth event
are present newest-first, then proves the same ordered audit snapshot survives
runway/options/agent-summary/operator-summary reads unchanged rather than
inventing non-existent read audit events. No production module, route,
``mining_server.py``, CLI, OpenAPI, frontend/UI, existing test or sibling lane
file/row is modified.
"""
from datetime import datetime, timedelta, timezone
import json
from http.server import ThreadingHTTPServer
from pathlib import Path
import re
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline import fuel_ingestion
from corridor_lifeline.mining_server import MiningService

TOKEN = 'v' * 32
EMAIL_A = 'synthetic.a547.alpha@example.invalid'
EMAIL_B = 'synthetic.a547.bravo@example.invalid'
PASSWORD_A = 'synthetic-a547-alpha-password-1'
PASSWORD_B = 'synthetic-a547-bravo-password-2'
SITE_A = 'a547-alpha-site'
SITE_B = 'a547-bravo-site'
OPTION_IDS = [
    'do_nothing',
    'bring_delivery_forward',
    'emergency_topup',
    'reduce_burn',
    'combined_delivery_and_burn_reduction',
]
REQUEST_ID_RE = re.compile(r'^[0-9a-f]{32}$')
STACK_MARKERS = (
    'Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError')
AUTH_REQUIRED = 'Sign in with a pilot account to continue.'
NO_RUNWAY = 'No ingested readings for this site'
NOTICE_MARKERS = ('NOT YET READY FOR PILOTS',)


def values_for_key(value, key):
    found = []
    if isinstance(value, dict):
        for name, item in value.items():
            if name == key:
                found.append(item)
            found.extend(values_for_key(item, key))
    elif isinstance(value, list):
        for item in value:
            found.extend(values_for_key(item, key))
    return found


class PilotRehearsalE2EGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='a547-rehearsal-')
        self.addCleanup(self.tmp.cleanup)
        self.service = MiningService(
            self.tmp.name, TOKEN, auth_iterations=1000)
        self.server = ThreadingHTTPServer(
            ('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.addCleanup(self._close_server)
        self.tenant_a = self.service.auth.create_tenant(
            'Synthetic A547 Alpha Operator')
        self.tenant_b = self.service.auth.create_tenant(
            'Synthetic A547 Bravo Operator')
        self.service.auth.create_user(
            self.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        self.service.auth.create_user(
            self.tenant_b, EMAIL_B, PASSWORD_B, 'admin')
        self.token_a = ''
        self.token_b = ''

    def _close_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=10)
        self.service.close()

    def request(self, path, body=None, raw=None, cookie='', method=None,
                extra=None):
        headers = {
            'Origin': self.base,
            'X-AtlasIQ-Token': self.service.csrf,
        }
        if cookie:
            headers['Cookie'] = cookie
        data = None
        if raw is not None:
            data = raw
        elif body is not None:
            data = json.dumps(body).encode('utf-8')
            headers['Content-Type'] = 'application/json'
        headers.update(extra or {})
        request = Request(
            self.base + path, data=data, headers=headers,
            method=method or ('POST' if data is not None else 'GET'))
        try:
            response = urlopen(request, timeout=10)
        except HTTPError as exc:
            response = exc
        raw_response = response.read()
        content_type = response.headers.get('Content-Type') or ''
        if 'json' in content_type and raw_response:
            payload = json.loads(raw_response)
        else:
            payload = raw_response
        return response.status, payload, response.headers

    def login(self, email, password):
        status, payload, headers = self.request(
            '/api/pilot/login',
            body={'email': email, 'password': password}, cookie='')
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload['status'], 'authenticated')
        set_cookie = headers['Set-Cookie']
        self.assertTrue(set_cookie.startswith('atlasiq_pilot_session='))
        self.assertIn('HttpOnly', set_cookie)
        self.assertIn('SameSite=Strict', set_cookie)
        self.assertIn('Path=/', set_cookie)
        self.assertIn('Max-Age=43200', set_cookie)
        cookie = set_cookie.split(';', 1)[0]
        token = cookie.split('=', 1)[1]
        return cookie, token, payload

    def assert_clean(self, value, *foreign):
        text = value if isinstance(value, str) else json.dumps(
            value, sort_keys=True, default=str)
        forbidden = (
            TOKEN, self.service.csrf, PASSWORD_A, PASSWORD_B,
            self.token_a, self.token_b, 'pbkdf2_sha256', 'password_hash',
            'token_hash', *STACK_MARKERS, *foreign,
        )
        for marker in forbidden:
            if marker:
                self.assertNotIn(marker, text, 'secret/foreign marker leaked')

    def assert_auth_error(self, response, *foreign):
        status, payload, headers = response
        self.assertEqual(status, 401, payload)
        self.assertEqual(set(payload), {'error', 'request_id'})
        self.assertEqual(payload['error'], AUTH_REQUIRED)
        self.assertRegex(payload['request_id'], REQUEST_ID_RE)
        self.assertEqual(payload['request_id'], headers.get('X-Request-ID'))
        self.assertNotIn('Set-Cookie', headers)
        self.assertNotIn('summary', payload)
        self.assertNotIn('items', payload)
        self.assertNotIn('auth_entries', payload)
        self.assert_clean(payload, *foreign)

    def assert_summary_labels(self, payload, path, tenant_id):
        if path == '/api/pilot/agents':
            self.assertEqual(
                payload['format'], 'atlasiq-pilot-agent-facade-summary')
            self.assertEqual(payload['tenant_id'], tenant_id)
            self.assertIs(payload['read_only'], True)
            self.assertIs(payload['mutation_performed'], False)
            self.assertIs(payload['network_used'], False)
            self.assertIs(payload['llm_used'], False)
            self.assertEqual(payload['external_calls'], 0)
            self.assertIs(payload['synthetic_only'], True)
            self.assertIs(
                payload['modelled_and_measured_labels_preserved'], True)
            self.assertIs(payload['not_yet_ready_for_pilots'], True)
            self.assertTrue(payload['labels']['preserved'])
            self.assertTrue(
                payload['labels']['modelled_and_measured_separated'])
            self.assertIn('NOT YET READY FOR PILOTS', payload['notice'])
            for value in values_for_key(payload, 'pilot_ready'):
                self.assertIs(value, False)
            for value in values_for_key(
                    payload, 'not_yet_ready_for_pilots'):
                self.assertIs(value, True)
        else:
            self.assertEqual(
                payload['format'], 'atlasiq-pilot-operator-summary')
            self.assertEqual(payload['tenant_id'], tenant_id)
            self.assertEqual(payload['scope'], 'tenant')
            self.assertEqual(
                payload['labels'],
                ['synthetic_only', 'modelled', 'read_only'])
            self.assertIs(payload['read_only'], True)
            self.assertIs(payload['mutation_performed'], False)
            self.assertIs(payload['network_used'], False)
            self.assertIs(payload['llm_used'], False)
            self.assertEqual(payload['external_calls'], 0)
            self.assertIs(payload['synthetic_only'], True)
            self.assertIs(payload['modelled_labels_preserved'], True)
            self.assertIs(payload['pilot_ready'], False)
            self.assertIs(payload['not_yet_ready_for_pilots'], True)
            self.assertIn('NOT YET READY FOR PILOTS', payload['notice'])
            self.assertEqual(
                payload['section_order'],
                ['agents', 'health', 'audit_integrity'])
            for value in values_for_key(payload, 'pilot_ready'):
                self.assertIs(value, False)
            for value in values_for_key(
                    payload, 'not_yet_ready_for_pilots'):
                self.assertIs(value, True)

    def test_synthetic_pilot_rehearsal_end_to_end_flow(self):
        # 1. Tenant login (A and B) through the real route.
        cookie_a, token_a, login_a = self.login(EMAIL_A, PASSWORD_A)
        cookie_b, token_b, login_b = self.login(EMAIL_B, PASSWORD_B)
        self.token_a, self.token_b = token_a, token_b
        self.assertEqual(login_a['principal']['tenant_id'], self.tenant_a)
        self.assertEqual(login_a['principal']['email'], EMAIL_A)
        self.assertEqual(login_a['principal']['role'], 'admin')
        self.assertEqual(login_b['principal']['tenant_id'], self.tenant_b)
        self.assertEqual(login_b['principal']['email'], EMAIL_B)
        self.assertEqual(login_b['principal']['role'], 'admin')
        self.assert_clean(login_a, self.tenant_b, EMAIL_B, PASSWORD_B)
        self.assert_clean(login_b, self.tenant_a, EMAIL_A, PASSWORD_A)
        status, session_a, _ = self.request(
            '/api/pilot/session', cookie=cookie_a)
        self.assertEqual(status, 200, session_a)
        self.assertEqual(session_a['principal']['tenant_id'], self.tenant_a)
        status, session_b, _ = self.request(
            '/api/pilot/session', cookie=cookie_b)
        self.assertEqual(status, 200, session_b)
        self.assertEqual(session_b['principal']['tenant_id'], self.tenant_b)

        # 2. CSV ingestion of two synthetic sites for tenant A.
        now = datetime.now(timezone.utc)
        measured_a = (now - timedelta(minutes=20)).isoformat(
            timespec='seconds')
        measured_b = (now - timedelta(minutes=10)).isoformat(
            timespec='seconds')
        rows = [
            [SITE_A, measured_a, 500000, 185000, 4200, 50000, '', '', ''],
            [SITE_B, measured_b, 600000, 220000, 3000, 40000, '', '', ''],
        ]
        csv_text = (
            ','.join(fuel_ingestion.TEMPLATE_HEADER) + '\n'
            + '\n'.join(','.join(str(value) for value in row)
                        for row in rows) + '\n')
        status, imported, import_headers = self.request(
            '/api/pilot/readings/import', raw=csv_text.encode('utf-8'),
            extra={'Content-Type': 'text/csv'}, cookie=cookie_a)
        self.assertEqual(status, 201, imported)
        self.assertEqual(imported['imported'], 2)
        self.assertEqual(imported['row_errors'], [])
        self.assertEqual(imported['duplicates'], [])
        self.assertEqual(imported['sites'], sorted([SITE_A, SITE_B]))
        self.assertEqual(len(imported['readings']), 2)
        by_site = {item['site_id']: item for item in imported['readings']}
        self.assertEqual(set(by_site), {SITE_A, SITE_B})
        for site_id, expected_level, expected_burn, expected_reserve in (
                (SITE_A, 185000.0, 4200.0, 50000.0),
                (SITE_B, 220000.0, 3000.0, 40000.0)):
            reading = by_site[site_id]
            self.assertEqual(reading['tenant_id'], self.tenant_a)
            self.assertEqual(reading['actor'], EMAIL_A)
            self.assertEqual(reading['source'], 'csv_import')
            self.assertEqual(reading['fuel_level_l'], expected_level)
            self.assertEqual(reading['burn_lph'], expected_burn)
            self.assertEqual(reading['reserve_l'], expected_reserve)
            self.assertRegex(reading['id'], r'^rd_[0-9a-f]{24}$')
        self.assertNotEqual(by_site[SITE_A]['id'], by_site[SITE_B]['id'])
        self.assertNotIn('Set-Cookie', import_headers)
        self.assertEqual(import_headers.get('Cache-Control'), 'no-store')
        self.assert_clean(imported, self.tenant_b, EMAIL_B, PASSWORD_B)

        # 3. Audit trail has ordered ingestion rows and login auth event
        # before the read phase. The API returns newest-first.
        status, audit_after_ingest, audit_headers = self.request(
            '/api/pilot/audit', cookie=cookie_a)
        self.assertEqual(status, 200, audit_after_ingest)
        self.assertNotIn('Set-Cookie', audit_headers)
        self.assertEqual(audit_headers.get('Cache-Control'), 'no-store')
        items = audit_after_ingest['items']
        self.assertEqual(
            [item['action'] for item in items],
            ['reading_csv_import', 'reading_csv_import'])
        self.assertEqual(
            [item['entity_id'] for item in items],
            [by_site[SITE_B]['id'], by_site[SITE_A]['id']])
        self.assertEqual(
            [item['entity_id'] for item in reversed(items)],
            [by_site[SITE_A]['id'], by_site[SITE_B]['id']])
        self.assertEqual(
            [item['id'] for item in items],
            sorted((item['id'] for item in items), reverse=True))
        for item in items:
            self.assertEqual(
                set(item),
                {'id', 'at', 'tenant_id', 'actor', 'action',
                 'entity_id', 'detail'})
            self.assertEqual(item['tenant_id'], self.tenant_a)
            self.assertEqual(item['actor'], EMAIL_A)
            self.assertEqual(
                item['detail']['reading_id'], item['entity_id'])
            self.assertEqual(item['detail']['source'], 'csv')
            self.assertIn(
                item['detail']['site_id'], (SITE_A, SITE_B))
            self.assertEqual(
                item['detail']['reading_id'],
                by_site[item['detail']['site_id']]['id'])
        auth_entries = audit_after_ingest['auth_entries']
        self.assertTrue(auth_entries)
        self.assertEqual(auth_entries[0]['event'], 'login_succeeded')
        self.assertEqual(auth_entries[0]['tenant_id'], self.tenant_a)
        self.assertTrue(all(
            entry['tenant_id'] == self.tenant_a for entry in auth_entries))
        self.assert_clean(
            audit_after_ingest, self.tenant_b, EMAIL_B, PASSWORD_B)

        # 4. Runway + deterministic options reads for both sites.
        expected_runways = {SITE_A: 32.14, SITE_B: 60.0}
        expected_empties = {SITE_A: 44.05, SITE_B: 73.33}
        for site_id in (SITE_A, SITE_B):
            status, runway, headers = self.request(
                f'/api/pilot/sites/{site_id}/runway', cookie=cookie_a)
            self.assertEqual(status, 200, runway)
            self.assertNotIn('Set-Cookie', headers)
            self.assertEqual(runway['site_id'], site_id)
            self.assertEqual(runway['tenant_id'], self.tenant_a)
            self.assertEqual(
                runway['reading_id'], by_site[site_id]['id'])
            self.assertEqual(runway['measured_by'], EMAIL_A)
            self.assertEqual(runway['source'], 'csv_import')
            self.assertIs(runway['stale'], False)
            self.assertIs(runway['future_clock_skew'], False)
            self.assertIn(
                'hours of fuel left before reserve', runway['headline'])
            self.assertIn('Options:', runway['headline'])
            self.assertEqual(
                runway['runway']['hours_to_reserve'],
                expected_runways[site_id])
            self.assertEqual(
                runway['runway']['hours_to_empty'],
                expected_empties[site_id])
            self.assertIs(
                runway['runway']['assumptions'][
                    'confirmed_delivery_counted'], False)
            option_items = runway['options']['items']
            self.assertEqual(
                [item['id'] for item in option_items], OPTION_IDS)
            do_nothing = option_items[0]
            self.assertEqual(do_nothing['id'], 'do_nothing')
            self.assertEqual(do_nothing['status'], 'modelled')
            self.assertEqual(
                do_nothing['hours_to_reserve'], expected_runways[site_id])
            self.assertEqual(do_nothing['hours_gained'], 0.0)
            reduce_burn = next(
                item for item in option_items if item['id'] == 'reduce_burn')
            self.assertEqual(reduce_burn['status'], 'modelled')
            self.assertTrue(reduce_burn['available'])
            self.assertTrue(all(
                item['status'] != 'measured' for item in option_items))
            self.assert_clean(
                runway, self.tenant_b, EMAIL_B, PASSWORD_B)

        # 5. Read-only agent-summary and operator-summary routes keep honesty
        # labels and not-yet-ready/pilot_ready flags through the flow.
        status, agents_a, agents_headers = self.request(
            '/api/pilot/agents', cookie=cookie_a)
        self.assertEqual(status, 200, agents_a)
        self.assertNotIn('Set-Cookie', agents_headers)
        self.assert_summary_labels(
            agents_a, '/api/pilot/agents', self.tenant_a)
        self.assert_clean(
            agents_a, self.tenant_b, EMAIL_B, PASSWORD_B,
            by_site[SITE_A]['id'], by_site[SITE_B]['id'])
        status, operator_a, operator_headers = self.request(
            '/api/pilot/operator-summary', cookie=cookie_a)
        self.assertEqual(status, 200, operator_a)
        self.assertNotIn('Set-Cookie', operator_headers)
        self.assert_summary_labels(
            operator_a, '/api/pilot/operator-summary', self.tenant_a)
        self.assertIs(
            operator_a['sections']['health']['pilot_ready'], False)
        self.assertEqual(
            operator_a['sections']['agents']['summary']['labels'][
                'preserved'], True)
        self.assert_clean(
            operator_a, self.tenant_b, EMAIL_B, PASSWORD_B,
            by_site[SITE_A]['id'], by_site[SITE_B]['id'])

        # 6. Documented read-only audit contract: GET reads append no rows,
        # so the ordered ingestion rows + login auth event remain identical
        # after runway/options and summary reads (no invented read rows).
        status, audit_after_reads, _ = self.request(
            '/api/pilot/audit', cookie=cookie_a)
        self.assertEqual(status, 200, audit_after_reads)
        self.assertEqual(audit_after_reads, audit_after_ingest)
        self.assertEqual(
            [item['action'] for item in audit_after_reads['items']],
            ['reading_csv_import', 'reading_csv_import'])
        self.assertEqual(
            audit_after_reads['auth_entries'][0]['event'],
            'login_succeeded')

        # 7. Second tenant B sees none of A's sites, readings, summaries,
        # audit rows, IDs, actors or audit auth events.
        foreign_a = (
            self.tenant_a, EMAIL_A, PASSWORD_A, token_a, SITE_A, SITE_B,
            by_site[SITE_A]['id'], by_site[SITE_B]['id'])
        status, sites_b, _ = self.request(
            '/api/pilot/sites', cookie=cookie_b)
        self.assertEqual(status, 200, sites_b)
        self.assertEqual(sites_b, {'items': [], 'count': 0})
        self.assert_clean(sites_b, *foreign_a)
        status, readings_b, _ = self.request(
            '/api/pilot/readings', cookie=cookie_b)
        self.assertEqual(status, 200, readings_b)
        self.assertEqual(readings_b, {'items': [], 'count': 0})
        self.assert_clean(readings_b, *foreign_a)
        status, readings_b_query, _ = self.request(
            f'/api/pilot/readings?tenant_id={self.tenant_a}',
            cookie=cookie_b)
        self.assertEqual(status, 200, readings_b_query)
        self.assertEqual(readings_b_query, {'items': [], 'count': 0})
        self.assert_clean(readings_b_query, *foreign_a)
        for site_id in (SITE_A, SITE_B):
            status, foreign_runway, headers = self.request(
                f'/api/pilot/sites/{site_id}/runway', cookie=cookie_b)
            self.assertEqual(status, 404, foreign_runway)
            self.assertEqual(set(foreign_runway), {'error', 'request_id'})
            self.assertEqual(foreign_runway['error'], NO_RUNWAY)
            self.assertNotIn('Set-Cookie', headers)
            self.assert_clean(foreign_runway, *foreign_a)
        status, audit_b, _ = self.request(
            f'/api/pilot/audit?tenant_id={self.tenant_a}', cookie=cookie_b)
        self.assertEqual(status, 200, audit_b)
        self.assertEqual(audit_b['items'], [])
        self.assertTrue(audit_b['auth_entries'])
        self.assertTrue(all(
            entry['tenant_id'] == self.tenant_b
            for entry in audit_b['auth_entries']))
        self.assertEqual(
            audit_b['auth_entries'][0]['event'], 'login_succeeded')
        self.assert_clean(audit_b, *foreign_a)
        status, agents_b, _ = self.request(
            f'/api/pilot/agents?tenant_id={self.tenant_a}',
            cookie=cookie_b)
        self.assertEqual(status, 200, agents_b)
        self.assert_summary_labels(
            agents_b, '/api/pilot/agents', self.tenant_b)
        self.assert_clean(agents_b, *foreign_a)
        status, operator_b, _ = self.request(
            f'/api/pilot/operator-summary?tenant_id={self.tenant_a}',
            cookie=cookie_b)
        self.assertEqual(status, 200, operator_b)
        self.assert_summary_labels(
            operator_b, '/api/pilot/operator-summary', self.tenant_b)
        self.assertIs(operator_b['pilot_ready'], False)
        self.assert_clean(operator_b, *foreign_a)

        # 8. Logout invalidates tenant A's session only; old cookie is
        # rejected fixed secret-free and B's session/data remain intact.
        status, logout, logout_headers = self.request(
            '/api/pilot/logout', body={}, cookie=cookie_a)
        self.assertEqual(status, 200, logout)
        self.assertEqual(logout, {'status': 'signed_out'})
        cleared = logout_headers['Set-Cookie']
        self.assertTrue(cleared.startswith('atlasiq_pilot_session=;'))
        for flag in ('HttpOnly', 'SameSite=Strict', 'Path=/', 'Max-Age=0'):
            self.assertIn(flag, cleared)
        self.assert_clean(logout, *foreign_a)
        for path in (
                '/api/pilot/session',
                '/api/pilot/sites',
                '/api/pilot/readings',
                f'/api/pilot/sites/{SITE_A}/runway',
                '/api/pilot/agents',
                '/api/pilot/operator-summary',
                '/api/pilot/audit'):
            with self.subTest(replay_after_logout=path):
                response = self.request(path, cookie=cookie_a)
                self.assert_auth_error(response, *foreign_a)
                self.assertNotIn(SITE_A, json.dumps(response[1]))
                self.assertNotIn(SITE_B, json.dumps(response[1]))
                self.assertNotIn(
                    by_site[SITE_A]['id'], json.dumps(response[1]))
                self.assertNotIn(
                    by_site[SITE_B]['id'], json.dumps(response[1]))

        status, session_b_after, _ = self.request(
            '/api/pilot/session', cookie=cookie_b)
        self.assertEqual(status, 200, session_b_after)
        self.assertEqual(
            session_b_after['principal']['tenant_id'], self.tenant_b)
        status, audit_b_after, _ = self.request(
            '/api/pilot/audit', cookie=cookie_b)
        self.assertEqual(status, 200, audit_b_after)
        self.assertEqual(audit_b_after['items'], [])
        self.assert_clean(audit_b_after, *foreign_a)
        # Logout revokes the session, not the tenant's retained data.
        self.assertEqual(
            len(self.service.pilot_store.list_readings(self.tenant_a)), 2)
        self.assertEqual(
            len(self.service.pilot_store.list_audit(self.tenant_a)), 2)
        self.assertEqual(
            len(self.service.pilot_store.list_readings(self.tenant_b)), 0)


if __name__ == '__main__':
    unittest.main()
