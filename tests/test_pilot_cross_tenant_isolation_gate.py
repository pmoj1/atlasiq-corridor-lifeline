"""A475: cross-tenant isolation (IDOR) pilot-gate proof tests.

PILOT-GATE backend tests only; no production module, route or OpenAPI edits.
Synthetic loopback + disposable private SQLite only; no real people, customers,
email delivery, provider calls, deployment, secrets or external network.

Audited first: pilot routes derive tenant_id only from the authenticated
``principal`` (cookie session via ``TenantAuthStore.resolve_session``), every
tenant-owned fetch/mutation passes the session tenant id (or re-checks the
object's ``tenant_id`` via ``auth.require_tenant``), and module-backed invite
and password-reset stores use ``MiningService._pilot_module_tenant_key`` while
consume verifies the token tenant against the authenticated admin tenant.
These tests prove that authenticated tenant B cannot read, modify or delete
tenant A's objects by guessing/replaying A's ids, that list/summary/export/audit
endpoints never leak A's rows or markers, that error envelopes stay generic and
secret/foreign-data-free, and that direct store queries remain tenant-scoped.
"""

from datetime import datetime, timedelta, timezone
import json
from http.server import ThreadingHTTPServer
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline import fuel_ingestion
from corridor_lifeline.mining_server import MiningService
from corridor_lifeline.pilot_invites import TenantInviteNotFoundError
from corridor_lifeline.pilot_password_resets import PasswordResetNotFoundError

TOKEN = 'z' * 32
EMAIL_A = 'synthetic.a475.alpha@example.invalid'
EMAIL_B = 'synthetic.a475.bravo@example.invalid'
PASSWORD_A = 'synthetic-a475-alpha-password-1'
PASSWORD_B = 'synthetic-a475-bravo-password-2'
SITE_A = 'synthetic-a475-alpha-site'
SITE_B = 'synthetic-a475-bravo-site'
SITE_SHARED = 'synthetic-a475-shared-site'
SITE_A_SECRET = 'synthetic-a475-alpha-secret-site-9137'
SITE_B_DELETE = 'synthetic-a475-bravo-delete-site'
MSG_FB_A = 'synthetic-a475-alpha-feedback-message'
MSG_FB_B = 'synthetic-a475-bravo-feedback-message'
ACCOUNT_A = 'Synthetic A475 Alpha Account'
ACCOUNT_B = 'Synthetic A475 Bravo Account'
LEAK_MARKERS = (
    'Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError',
)


class PilotCrossTenantIsolationGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.service = MiningService(self.tmp.name, TOKEN, auth_iterations=1000)
        self.addCleanup(self.service.close)
        self.server = ThreadingHTTPServer(
            ('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.host = self.base.split('//', 1)[1]

        self.tenant_a = self.service.auth.create_tenant(
            'Synthetic A475 Alpha Operator')
        self.tenant_b = self.service.auth.create_tenant(
            'Synthetic A475 Bravo Operator')
        self.service.auth.create_user(
            self.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        self.service.auth.create_user(
            self.tenant_b, EMAIL_B, PASSWORD_B, 'admin')
        self.cookie_a = self.login(EMAIL_A, PASSWORD_A, self.tenant_a)
        self.cookie_b = self.login(EMAIL_B, PASSWORD_B, self.tenant_b)

        self.measured_at = (
            datetime.now(timezone.utc) - timedelta(minutes=10)
        ).isoformat()
        stored_a = self.service.pilot_store.insert_readings(
            self.tenant_a,
            [self.reading(SITE_A, 185000),
             self.reading(SITE_SHARED, 181000)],
            actor=EMAIL_A, source='manual')
        stored_b = self.service.pilot_store.insert_readings(
            self.tenant_b,
            [self.reading(SITE_B, 220000),
             self.reading(SITE_SHARED, 219000)],
            actor=EMAIL_B, source='manual')
        self.reading_a = stored_a[0]['reading']['id']
        self.reading_shared_a = stored_a[1]['reading']['id']
        self.reading_b = stored_b[0]['reading']['id']
        self.reading_shared_b = stored_b[1]['reading']['id']

        self.feedback_a = self.service.feedback_store.create_feedback(
            self.tenant_a,
            {'category': 'bug', 'title': 'Synthetic A475 Alpha Feedback',
             'message': MSG_FB_A},
            actor=EMAIL_A)['id']
        self.feedback_b = self.service.feedback_store.create_feedback(
            self.tenant_b,
            {'category': 'feature', 'title': 'Synthetic A475 Bravo Feedback',
             'message': MSG_FB_B},
            actor=EMAIL_B)['id']

        self.alias_a = self.service._pilot_module_tenant_key(self.tenant_a)
        self.alias_b = self.service._pilot_module_tenant_key(self.tenant_b)
        invite_a = self.service.pilot_invites.create_invite(
            self.alias_a, role='member', actor=EMAIL_A, actor_role='admin')
        invite_b = self.service.pilot_invites.create_invite(
            self.alias_b, role='member', actor=EMAIL_B, actor_role='admin')
        self.invite_a_id = invite_a['invite']['invite_id']
        self.invite_a_token = invite_a['invite_token']
        self.invite_b_id = invite_b['invite']['invite_id']
        self.invite_b_token = invite_b['invite_token']

        reset_a = self.service.pilot_password_resets.request_reset(
            self.alias_a, account_label=ACCOUNT_A, actor=EMAIL_A)
        reset_b = self.service.pilot_password_resets.request_reset(
            self.alias_b, account_label=ACCOUNT_B, actor=EMAIL_B)
        self.reset_a_id = reset_a['reset']['reset_id']
        self.reset_a_token = reset_a['reset_token']
        self.reset_b_id = reset_b['reset']['reset_id']
        self.reset_b_token = reset_b['reset_token']

    def _stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def reading(self, site_id, fuel_level_l):
        return {
            'site_id': site_id,
            'measured_at': self.measured_at,
            'tank_capacity_l': 500000,
            'fuel_level_l': fuel_level_l,
            'burn_lph': 4200,
            'reserve_l': 50000,
        }

    def request(self, method, path, *, body=None, cookie='', csrf=True,
                origin=True):
        headers = {'Host': self.host}
        if origin:
            headers['Origin'] = self.base
        if csrf:
            headers['X-AtlasIQ-Token'] = self.service.csrf
        if cookie:
            headers['Cookie'] = cookie
        data = None
        if body is not None:
            data = json.dumps(body).encode('utf-8')
            headers['Content-Type'] = 'application/json'
        elif method in ('POST', 'DELETE'):
            data = b''
        req = Request(self.base + path, data=data, headers=headers,
                      method=method)
        try:
            resp = urlopen(req, timeout=5)
        except HTTPError as exc:
            resp = exc
        raw = resp.read()
        ctype = resp.headers.get('Content-Type') or ''
        payload = json.loads(raw) if 'json' in ctype else raw
        return resp.status, payload, resp.headers, raw

    def login(self, email, password, expected_tenant):
        status, payload, headers, _raw = self.request(
            'POST', '/api/pilot/login',
            body={'email': email, 'password': password}, cookie='')
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload['principal']['tenant_id'], expected_tenant)
        return headers['Set-Cookie'].split(';', 1)[0]

    def markers_a(self):
        return (
            self.tenant_a, self.alias_a, EMAIL_A, PASSWORD_A, SITE_A,
            SITE_A_SECRET, self.reading_a, self.reading_shared_a,
            self.feedback_a, MSG_FB_A, self.invite_a_id, self.invite_a_token,
            self.reset_a_id, self.reset_a_token, ACCOUNT_A,
        )

    def markers_b(self):
        return (
            self.tenant_b, self.alias_b, EMAIL_B, PASSWORD_B, SITE_B,
            SITE_B_DELETE, self.reading_b, self.reading_shared_b,
            self.feedback_b, MSG_FB_B, self.invite_b_id, self.invite_b_token,
            self.reset_b_id, self.reset_b_token, ACCOUNT_B,
        )

    def assert_absent(self, value, markers):
        if isinstance(value, bytes):
            text = value.decode('utf-8', 'replace')
        elif isinstance(value, str):
            text = value
        else:
            text = json.dumps(value, sort_keys=True, default=str)
        for marker in markers:
            self.assertNotIn(str(marker), text)

    def assert_generic_error(self, response, status, message, markers=()):
        code, payload, headers, raw = response
        self.assertEqual(code, status, payload)
        self.assertEqual(set(payload), {'error', 'request_id'})
        self.assertEqual(payload['error'], message)
        self.assertEqual(payload['request_id'], headers.get('X-Request-ID'))
        self.assertRegex(payload['request_id'], r'^[0-9a-f]{32}$')
        self.assertTrue(
            (headers.get('Content-Type') or '').startswith('application/json'))
        self.assert_absent(raw, markers)
        for marker in LEAK_MARKERS + (TOKEN, self.service.csrf):
            self.assertNotIn(marker, raw.decode('utf-8', 'replace'))
        return payload

    def test_reading_site_runway_export_and_delete_id_replay_is_denied(self):
        markers_a = self.markers_a()
        markers_b = self.markers_b()

        # Tenant B cannot fetch tenant A's reading by replaying A's id.
        response = self.request(
            'GET', f'/api/pilot/readings/{self.reading_a}',
            cookie=self.cookie_b)
        self.assert_generic_error(
            response, 404, 'Reading not found', markers_a)
        status, a_reading, _h, raw = self.request(
            'GET', f'/api/pilot/readings/{self.reading_a}',
            cookie=self.cookie_a)
        self.assertEqual(status, 200, a_reading)
        self.assertEqual(a_reading['id'], self.reading_a)
        self.assertEqual(a_reading['tenant_id'], self.tenant_a)
        self.assert_absent(raw, markers_b)

        # List endpoints expose only B's rows; filtering by A's site is empty.
        status, listing_b, _h, raw = self.request(
            'GET', '/api/pilot/readings', cookie=self.cookie_b)
        self.assertEqual(status, 200, listing_b)
        self.assertEqual(
            {item['id'] for item in listing_b['items']},
            {self.reading_b, self.reading_shared_b})
        self.assert_absent(raw, markers_a)
        status, filtered, _h, raw = self.request(
            'GET', f'/api/pilot/readings?site_id={SITE_A}',
            cookie=self.cookie_b)
        self.assertEqual(status, 200, filtered)
        self.assertEqual(filtered, {'items': [], 'count': 0})
        self.assert_absent(raw, markers_a)
        status, shared_b, _h, raw = self.request(
            'GET', f'/api/pilot/readings?site_id={SITE_SHARED}',
            cookie=self.cookie_b)
        self.assertEqual(status, 200, shared_b)
        self.assertEqual([item['id'] for item in shared_b['items']],
                         [self.reading_shared_b])
        self.assert_absent(raw, markers_a)

        status, sites_b, _h, raw = self.request(
            'GET', '/api/pilot/sites', cookie=self.cookie_b)
        self.assertEqual(status, 200, sites_b)
        self.assertEqual(
            {item['site_id']: item['reading_count']
             for item in sites_b['items']},
            {SITE_B: 1, SITE_SHARED: 1})
        self.assert_absent(raw, markers_a)

        # Runway: B guessing A's private site is 404; shared site returns B's
        # own reading metadata/values, never A's reading id or data.
        response = self.request(
            'GET', f'/api/pilot/sites/{SITE_A}/runway', cookie=self.cookie_b)
        self.assert_generic_error(
            response, 404, 'No ingested readings for this site', markers_a)
        status, runway_b, _h, raw = self.request(
            'GET', f'/api/pilot/sites/{SITE_SHARED}/runway',
            cookie=self.cookie_b)
        self.assertEqual(status, 200, runway_b)
        self.assertEqual(runway_b['site_id'], SITE_SHARED)
        self.assertEqual(runway_b['tenant_id'], self.tenant_b)
        self.assertEqual(runway_b['reading_id'], self.reading_shared_b)
        self.assert_absent(raw, markers_a)

        # Export by foreign site id is generic 404; all-site export contains
        # only B's rows and no A site/marker.
        response = self.request(
            'GET', f'/api/pilot/sites/{SITE_A}/export.csv',
            cookie=self.cookie_b)
        self.assert_generic_error(
            response, 404, 'No ingested readings found for export', markers_a)
        status, export_b, headers, raw = self.request(
            'GET', '/api/pilot/export.csv', cookie=self.cookie_b)
        self.assertEqual(status, 200)
        self.assertIn('text/csv', headers.get('Content-Type', ''))
        rows, errors = fuel_ingestion.parse_csv(raw.decode('utf-8'))
        self.assertEqual(errors, [])
        self.assertEqual({row['site_id'] for row in rows},
                         {SITE_B, SITE_SHARED})
        self.assertEqual(len(rows), 2)
        self.assert_absent(raw, markers_a)

        # B cannot delete A's site by guessing the site id and confirmation.
        response = self.request(
            'DELETE', f'/api/pilot/sites/{SITE_A}/readings',
            body={'confirm': SITE_A}, cookie=self.cookie_b)
        self.assert_generic_error(
            response, 404, 'No ingested readings for this site', markers_a)
        status, after_b, _h, raw = self.request(
            'GET', '/api/pilot/readings', cookie=self.cookie_a)
        self.assertEqual(status, 200, after_b)
        self.assertEqual(
            {item['id'] for item in after_b['items']},
            {self.reading_a, self.reading_shared_a})

        # Direct store checks: ID lookup is not tenant-filtered itself (the
        # service route guard enforces tenant ownership), while list/latest/
        # export/delete operations filter by tenant id.
        raw_record = self.service.pilot_store.get_reading(self.reading_a)
        self.assertEqual(raw_record['tenant_id'], self.tenant_a)
        self.assertEqual(
            {item['id'] for item in self.service.pilot_store.list_readings(
                self.tenant_b)},
            {self.reading_b, self.reading_shared_b})
        self.assertEqual(
            {item['site_id'] for item in self.service.pilot_store.list_sites(
                self.tenant_b)},
            {SITE_B, SITE_SHARED})
        self.assertIsNone(
            self.service.pilot_store.latest_reading(self.tenant_b, SITE_A))
        self.assertEqual(
            self.service.pilot_store.export_readings(self.tenant_b, SITE_A),
            [])
        self.assertEqual(
            self.service.pilot_store.delete_site_readings(
                self.tenant_b, SITE_A, actor=EMAIL_B), 0)
        self.assertEqual(
            {item['id'] for item in self.service.pilot_store.list_readings(
                self.tenant_a)},
            {self.reading_a, self.reading_shared_a})

    def test_feedback_id_replay_cannot_read_or_modify_foreign_tenant_record(self):
        markers_a = self.markers_a()
        markers_b = self.markers_b()

        # B cannot change A's feedback status by replaying A's feedback id.
        response = self.request(
            'POST', '/api/pilot/feedback/status',
            body={'feedback_id': self.feedback_a, 'status': 'triaged'},
            cookie=self.cookie_b)
        self.assert_generic_error(response, 404, 'Feedback not found', markers_a)
        self.assertEqual(
            self.service.feedback_store.get_feedback(
                self.tenant_a, self.feedback_a)['status'], 'new')
        self.assertEqual(
            self.service.feedback_store.get_feedback(
                self.tenant_b, self.feedback_b)['status'], 'new')

        # B's own feedback update still works, proving the request shape is
        # valid and the denial was tenant-scoped.
        status, updated_b, _h, raw = self.request(
            'POST', '/api/pilot/feedback/status',
            body={'feedback_id': self.feedback_b, 'status': 'triaged'},
            cookie=self.cookie_b)
        self.assertEqual(status, 200, updated_b)
        self.assertEqual(updated_b['feedback']['id'], self.feedback_b)
        self.assertEqual(updated_b['feedback']['status'], 'triaged')
        self.assert_absent(raw, markers_a)

        # B list/summary contain only B's feedback; A list/summary contain A's.
        status, list_b, _h, raw = self.request(
            'GET', '/api/pilot/feedback', cookie=self.cookie_b)
        self.assertEqual(status, 200, list_b)
        self.assertEqual([item['id'] for item in list_b['items']],
                         [self.feedback_b])
        self.assert_absent(raw, markers_a)
        status, summary_b, _h, raw = self.request(
            'GET', '/api/pilot/feedback/summary', cookie=self.cookie_b)
        self.assertEqual(status, 200, summary_b)
        self.assertEqual(summary_b['total'], 1)
        self.assertEqual(summary_b['by_status']['triaged'], 1)
        self.assert_absent(raw, markers_a)
        status, list_a, _h, raw = self.request(
            'GET', '/api/pilot/feedback', cookie=self.cookie_a)
        self.assertEqual(status, 200, list_a)
        self.assertEqual([item['id'] for item in list_a['items']],
                         [self.feedback_a])
        self.assert_absent(raw, markers_b)

        # Direct store tenant scoping: foreign lookup returns None and foreign
        # update is a no-op; A's status remains new.
        self.assertIsNone(
            self.service.feedback_store.get_feedback(
                self.tenant_b, self.feedback_a))
        self.assertIsNone(
            self.service.feedback_store.update_feedback_status(
                self.tenant_b, self.feedback_a, 'triaged', actor=EMAIL_B))
        self.assertEqual(
            self.service.feedback_store.get_feedback(
                self.tenant_a, self.feedback_a)['status'], 'new')
        self.assertEqual(
            [item['id'] for item in self.service.feedback_store.list_feedback(
                self.tenant_b)], [self.feedback_b])
        self.assertEqual(
            self.service.feedback_store.summary(self.tenant_a)['total'], 1)
        self.assertEqual(
            self.service.feedback_store.summary(self.tenant_b)['total'], 1)

    def test_invite_and_password_reset_id_replay_is_denied_across_tenants(self):
        markers_a = self.markers_a()
        markers_b = self.markers_b()

        # B admin cannot list, resend or revoke A's invite id.
        status, invites_b, _h, raw = self.request(
            'GET', '/api/pilot/invites', cookie=self.cookie_b)
        self.assertEqual(status, 200, invites_b)
        self.assertEqual([item['invite_id'] for item in invites_b['items']],
                         [self.invite_b_id])
        self.assert_absent(raw, markers_a)
        for action in ('resend', 'revoke'):
            response = self.request(
                'POST', f'/api/pilot/invites/{self.invite_a_id}/{action}',
                body={}, cookie=self.cookie_b)
            self.assert_generic_error(response, 404, 'Invite not found',
                                      markers_a)
        invite_a_after = self.service.pilot_invites.get_invite(
            self.alias_a, self.invite_a_id)
        self.assertEqual(invite_a_after['status'], 'active')
        self.assertEqual(invite_a_after['resend_count'], 0)
        self.assertEqual(invite_a_after['revision'], 1)
        self.assertEqual(
            self.service.pilot_invites.verify_invite(
                self.invite_a_token)['invite_id'], self.invite_a_id)

        # Direct invite store calls with B's tenant key cannot see/change A.
        self.assertIsNone(self.service.pilot_invites.get_invite(
            self.alias_b, self.invite_a_id))
        with self.assertRaises(TenantInviteNotFoundError):
            self.service.pilot_invites.resend_invite(
                self.alias_b, self.invite_a_id, actor=EMAIL_B,
                actor_role='admin')
        with self.assertRaises(TenantInviteNotFoundError):
            self.service.pilot_invites.revoke_invite(
                self.alias_b, self.invite_a_id, actor=EMAIL_B,
                actor_role='admin')
        self.assertEqual(
            [item['invite_id'] for item in
             self.service.pilot_invites.list_invites(self.alias_b)['items']],
            [self.invite_b_id])
        self.assert_absent(self.service.pilot_invites.list_events(
            self.alias_b), (self.invite_a_id,))

        # B admin cannot consume A's password-reset token; generic 401 and A's
        # token stays active. B cannot revoke/get A's reset by id in store.
        response = self.request(
            'POST', '/api/pilot/password-resets/consume',
            body={'reset_token': self.reset_a_token}, cookie=self.cookie_b)
        self.assert_generic_error(
            response, 401, 'Invalid or expired reset token', markers_a)
        self.assertEqual(
            self.service.pilot_password_resets.verify_reset(
                self.reset_a_token)['reset_id'], self.reset_a_id)
        self.assertIsNone(self.service.pilot_password_resets.get_reset(
            self.alias_b, self.reset_a_id))
        with self.assertRaises(PasswordResetNotFoundError):
            self.service.pilot_password_resets.revoke_reset(
                self.alias_b, self.reset_a_id, actor=EMAIL_B,
                actor_role='admin')
        self.assertEqual(
            [item['reset_id'] for item in
             self.service.pilot_password_resets.list_resets(
                 self.alias_b)['items']],
            [self.reset_b_id])
        self.assert_absent(self.service.pilot_password_resets.list_events(
            self.alias_b), (self.reset_a_id, ACCOUNT_A))

        # A admin can still consume its own token once; B replay of the
        # now-consumed token remains generic 401.
        status, consumed_a, _h, raw = self.request(
            'POST', '/api/pilot/password-resets/consume',
            body={'reset_token': self.reset_a_token}, cookie=self.cookie_a)
        self.assertEqual(status, 200, consumed_a)
        self.assertEqual(consumed_a['reset']['reset_id'], self.reset_a_id)
        self.assertEqual(consumed_a['reset']['status'], 'consumed')
        self.assertEqual(consumed_a['reset']['tenant_id'], self.tenant_a)
        self.assert_absent(raw, markers_b)
        response = self.request(
            'POST', '/api/pilot/password-resets/consume',
            body={'reset_token': self.reset_a_token}, cookie=self.cookie_b)
        self.assert_generic_error(
            response, 401, 'Invalid or expired reset token', markers_a)

    def test_list_export_audit_and_errors_never_disclose_foreign_tenant_data(self):
        markers_a = self.markers_a()
        markers_b = self.markers_b()

        # B's session/audit/site/readings/feedback/invites lists are own-tenant
        # only and carry no A markers; error envelopes stay fixed/generic.
        for path in (
            '/api/pilot/session', '/api/pilot/sites',
            '/api/pilot/readings', '/api/pilot/feedback',
            '/api/pilot/feedback/summary', '/api/pilot/audit',
            '/api/pilot/invites',
        ):
            with self.subTest(path=path):
                status, payload, _h, raw = self.request(
                    'GET', path, cookie=self.cookie_b)
                self.assertEqual(status, 200, payload)
                self.assert_absent(raw, markers_a)
                if path == '/api/pilot/session':
                    self.assertEqual(payload['principal']['tenant_id'],
                                     self.tenant_b)
                    self.assertEqual(payload['principal']['email'], EMAIL_B)
        status, audit_a, _h, raw = self.request(
            'GET', '/api/pilot/audit', cookie=self.cookie_a)
        self.assertEqual(status, 200, audit_a)
        self.assertTrue(audit_a['items'])
        self.assert_absent(raw, markers_b)
        status, audit_b, _h, raw = self.request(
            'GET', '/api/pilot/audit', cookie=self.cookie_b)
        self.assertEqual(status, 200, audit_b)
        self.assert_absent(raw, markers_a)
        self.assertTrue(all(entry.get('tenant_id') == self.tenant_b
                            for entry in audit_b.get('auth_entries', [])))

        # Representative foreign-id attempts all produce generic JSON errors
        # with request_id, no A values/ids/tokens/emails and no stack/sqlite.
        attacks = (
            ('GET', f'/api/pilot/readings/{self.reading_a}', None, 404,
             'Reading not found'),
            ('POST', '/api/pilot/feedback/status',
             {'feedback_id': self.feedback_a, 'status': 'triaged'}, 404,
             'Feedback not found'),
            ('GET', f'/api/pilot/sites/{SITE_A_SECRET}/runway', None, 404,
             'No ingested readings for this site'),
            ('GET', f'/api/pilot/sites/{SITE_A_SECRET}/export.csv', None, 404,
             'No ingested readings found for export'),
            ('POST', f'/api/pilot/invites/{self.invite_a_id}/resend', {}, 404,
             'Invite not found'),
            ('POST', '/api/pilot/password-resets/consume',
             {'reset_token': self.reset_a_token}, 401,
             'Invalid or expired reset token'),
            ('DELETE', f'/api/pilot/sites/{SITE_A_SECRET}/readings',
             {'confirm': SITE_A_SECRET}, 404,
             'No ingested readings for this site'),
        )
        for method, path, body, expected, message in attacks:
            with self.subTest(method=method, path=path):
                kwargs = {'cookie': self.cookie_b}
                if body is not None:
                    kwargs['body'] = body
                response = self.request(method, path, **kwargs)
                self.assert_generic_error(
                    response, expected, message, markers_a)

        # Raw direct-store list/audit queries for B also exclude A rows/markers.
        self.assert_absent(self.service.pilot_store.list_audit(self.tenant_b),
                           markers_a)
        self.assert_absent(self.service.pilot_store.list_sites(self.tenant_b),
                           markers_a)
        self.assert_absent(self.service.feedback_store.list_feedback(
            self.tenant_b), markers_a)


if __name__ == '__main__':
    unittest.main()
