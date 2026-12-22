"""A448: synthetic route-wiring proof for tenant-invite + password-reset APIs.

Synthetic loopback server + disposable private SQLite only. Covers the six
admin-only `/api/pilot/*` routes wired over the existing A439 invite registry
and A444 password-reset registry:

- admin-only create/list/resend/revoke invites;
- admin-only password-reset token request/consume;
- existing Host/Origin/CSRF/auth/rate/usage gateway (unauthenticated 401,
  member 403, invalid Host/Origin/CSRF 403, rate/usage policy registration);
- raw invite/reset tokens returned once only, never in list/public metadata,
  audit events, structured logs, or stored plaintext (SHA-256 hash at rest);
- no email/notification delivery on any response (`email_sent=false`,
  `delivery_status=not_sent`, `external_calls=0`, no account lookup);
- cross-tenant denial/indistinguishability, invite resend rotation/revoke,
  invite expiry, reset single-use consume, reset expiry, fixed secret-free
  error envelopes.

No frontend/UI/templates, deployment, network beyond loopback, secrets,
spend, signups, provider calls or package installs.
"""
from contextlib import redirect_stderr
import hashlib
import io
import json
from pathlib import Path
import re
import sqlite3
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline.mining_server import (
    MiningService, build_pilot_rate_limiter, route_for_log,
)
from corridor_lifeline.pilot_invites import TenantInviteTokenError
from corridor_lifeline.pilot_password_resets import PasswordResetTokenError

TOKEN = 't' * 32
ADMIN_A_EMAIL = 'synthetic.invite.admin.a@example.invalid'
MEMBER_A_EMAIL = 'synthetic.invite.member.a@example.invalid'
ADMIN_B_EMAIL = 'synthetic.invite.admin.b@example.invalid'
PASSWORD = 'synthetic-invite-route-password-1'
LEAK_MARKERS = ('Traceback', 'File "', 'sqlite3', 'OperationalError', 'RuntimeError')
RAW_INVITE_RE = re.compile(r'^ati_[0-9a-f]{24}\.[A-Za-z0-9_-]{43}$')
RAW_RESET_RE = re.compile(r'^atpr_[0-9a-f]{24}\.[A-Za-z0-9_-]{43}$')

INVITE_FIELDS = {
    'invite_id', 'tenant_id', 'role', 'status', 'is_active', 'is_expired',
    'is_accepted', 'is_revoked', 'expires_at', 'created_at', 'created_by',
    'updated_at', 'updated_by', 'accepted_at', 'accepted_by', 'revoked_at',
    'revoked_by', 'resend_count', 'last_resent_at', 'evaluated_at',
    'revision', 'token_plaintext_stored', 'token_hash_algorithm',
    'email_sent', 'external_calls',
}
RESET_FIELDS = {
    'reset_id', 'tenant_id', 'account_label', 'status', 'is_active',
    'is_expired', 'is_consumed', 'is_revoked', 'expires_at', 'created_at',
    'created_by', 'updated_at', 'updated_by', 'consumed_at', 'consumed_by',
    'revoked_at', 'revoked_by', 'revision', 'evaluated_at',
    'token_plaintext_stored', 'token_hash_algorithm', 'email_sent',
    'account_lookup_performed', 'external_calls',
}


class PilotInviteResetRouteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.service = MiningService(self.tmp.name, TOKEN, auth_iterations=1000)
        self.addCleanup(self.service.close)
        self.invite_clock = [time.time()]
        self.reset_clock = [time.time()]
        self.service.pilot_invites._now = lambda: self.invite_clock[0]
        self.service.pilot_password_resets._now = lambda: self.reset_clock[0]
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.tenant_a = self.service.auth.create_tenant('Synthetic Invite Tenant A')
        self.tenant_b = self.service.auth.create_tenant('Synthetic Invite Tenant B')
        self.service.auth.create_user(self.tenant_a, ADMIN_A_EMAIL, PASSWORD, 'admin')
        self.service.auth.create_user(self.tenant_a, MEMBER_A_EMAIL, PASSWORD, 'member')
        self.service.auth.create_user(self.tenant_b, ADMIN_B_EMAIL, PASSWORD, 'admin')
        self.cookie_a = self.login(ADMIN_A_EMAIL)
        self.cookie_member_a = self.login(MEMBER_A_EMAIL)
        self.cookie_b = self.login(ADMIN_B_EMAIL)
        self.db_path = Path(self.tmp.name) / 'pilot.sqlite3'

    def _stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def request(self, method, path, *, body=None, raw_body=None,
                cookie='', csrf=True, origin=True, host=None,
                content_type='application/json'):
        headers = {'Host': host or self.base.split('//', 1)[1]}
        if origin:
            headers['Origin'] = self.base
        if csrf:
            headers['X-AtlasIQ-Token'] = self.service.csrf
        if cookie:
            headers['Cookie'] = cookie
        data = None
        if raw_body is not None:
            data = raw_body
            if content_type:
                headers['Content-Type'] = content_type
        elif body is not None:
            data = json.dumps(body).encode('utf-8')
            if content_type:
                headers['Content-Type'] = content_type
        elif method in ('POST', 'DELETE'):
            data = b''
        req = Request(self.base + path, data=data, headers=headers, method=method)
        try:
            resp = urlopen(req, timeout=5)
        except HTTPError as exc:
            resp = exc
        raw = resp.read()
        ctype = resp.headers.get('Content-Type') or ''
        payload = json.loads(raw) if 'json' in ctype else raw
        return resp.status, payload, resp.headers, raw

    def login(self, email):
        status, payload, headers, _raw = self.request(
            'POST', '/api/pilot/login',
            body={'email': email, 'password': PASSWORD}, cookie='')
        self.assertEqual(status, 200, payload)
        return headers['Set-Cookie'].split(';', 1)[0]

    def assert_fixed_error(self, response, status, message, secrets=()):
        code, payload, headers, raw = response
        self.assertEqual(code, status, payload)
        self.assertEqual(set(payload), {'error', 'request_id'})
        self.assertEqual(payload['error'], message)
        self.assertEqual(payload['request_id'], headers.get('X-Request-ID'))
        self.assertRegex(payload['request_id'], r'^[0-9a-f]{32}$')
        self.assertTrue((headers.get('Content-Type') or '').startswith('application/json'))
        blob = json.dumps(payload)
        for marker in LEAK_MARKERS:
            self.assertNotIn(marker, blob)
        self.assertNotIn(TOKEN, blob)
        self.assertNotIn(self.service.csrf, blob)
        for secret in secrets:
            self.assertNotIn(secret, blob)
            self.assertNotIn(secret.encode('utf-8'), raw)
        return payload, headers

    def assert_delivery_flags(self, payload, *, reset=False):
        self.assertIs(payload['email_sent'], False)
        self.assertIs(payload['notification_sent'], False)
        self.assertEqual(payload['delivery_status'], 'not_sent')
        self.assertEqual(payload['external_calls'], 0)
        if reset:
            self.assertIs(payload['account_lookup_performed'], False)

    def test_invite_routes_admin_only_token_once_and_cross_tenant_expiry(self):
        output = io.StringIO()
        raw_tokens = []
        with redirect_stderr(output):
            # Gateway + admin-only gates (all before any registry mutation).
            self.assert_fixed_error(
                self.request('GET', '/api/pilot/invites', cookie=self.cookie_a,
                             host='evil.invalid'),
                403, 'Host not allowed')
            self.assert_fixed_error(
                self.request('POST', '/api/pilot/invites',
                             body={'role': 'member'}, cookie=self.cookie_a,
                             csrf=False),
                403, 'Same-origin authorization required. Reload the page.')
            self.assert_fixed_error(
                self.request('POST', '/api/pilot/invites',
                             body={'role': 'member'}, cookie=self.cookie_a,
                             origin=False),
                403, 'Same-origin authorization required. Reload the page.')
            self.assert_fixed_error(
                self.request('GET', '/api/pilot/invites', cookie=''),
                401, 'Sign in with a pilot account to continue.')
            self.assert_fixed_error(
                self.request('POST', '/api/pilot/invites',
                             body={'role': 'member'}, cookie=''),
                401, 'Sign in with a pilot account to continue.')
            missing_id = 'inv_' + '0' * 24
            for action in ('resend', 'revoke'):
                unauth = self.request(
                    'POST', f'/api/pilot/invites/{missing_id}/{action}',
                    body={}, cookie='')
                self.assert_fixed_error(
                    unauth, 401, 'Sign in with a pilot account to continue.')
            self.assert_fixed_error(
                self.request('GET', '/api/pilot/invites', cookie=self.cookie_member_a),
                403, 'Not authorised')
            self.assert_fixed_error(
                self.request('POST', '/api/pilot/invites',
                             body={'role': 'member'}, cookie=self.cookie_member_a),
                403, 'Not authorised')
            for action in ('resend', 'revoke'):
                denied = self.request(
                    'POST', f'/api/pilot/invites/{missing_id}/{action}',
                    body={}, cookie=self.cookie_member_a)
                self.assert_fixed_error(denied, 403, 'Not authorised')
            with sqlite3.connect(self.db_path) as db:
                self.assertEqual(db.execute(
                    'SELECT COUNT(*) FROM pilot_invites').fetchone()[0], 0)

            # Admin A creates an invite: raw token returned once, no delivery.
            status, created, headers, raw = self.request(
                'POST', '/api/pilot/invites', body={'role': 'member'},
                cookie=self.cookie_a)
            self.assertEqual(status, 201, created)
            self.assertEqual(set(created), {
                'invite_token', 'invite', 'email_sent', 'notification_sent',
                'delivery_status', 'external_calls'})
            raw_invite = created['invite_token']
            raw_tokens.append(raw_invite)
            self.assertRegex(raw_invite, RAW_INVITE_RE)
            self.assert_delivery_flags(created)
            invite = created['invite']
            self.assertEqual(set(invite), INVITE_FIELDS)
            self.assertEqual(invite['tenant_id'], self.tenant_a)
            self.assertEqual(invite['role'], 'member')
            self.assertEqual(invite['status'], 'active')
            self.assertEqual(invite['created_by'], '[REDACTED]')
            self.assertEqual(invite['resend_count'], 0)
            self.assertEqual(invite['revision'], 1)
            self.assertIs(invite['token_plaintext_stored'], False)
            self.assertEqual(invite['token_hash_algorithm'], 'sha256')
            self.assertIs(invite['email_sent'], False)
            self.assertEqual(invite['external_calls'], 0)
            invite_id = invite['invite_id']
            self.assertNotIn(raw_invite, json.dumps(invite))
            self.assertNotIn('token_hash', invite)
            self.assertNotIn('invite_token', invite)
            with sqlite3.connect(self.db_path) as db:
                columns = [row[1] for row in db.execute(
                    'PRAGMA table_info(pilot_invites)')]
                self.assertIn('token_hash', columns)
                self.assertNotIn('token', columns)
                stored_hash = db.execute(
                    'SELECT token_hash FROM pilot_invites WHERE invite_id=?',
                    (invite_id,)).fetchone()[0]
            self.assertEqual(stored_hash,
                             hashlib.sha256(raw_invite.encode('ascii')).hexdigest())
            self.assertNotIn(raw_invite.encode('ascii'), self.db_path.read_bytes())
            events_json = json.dumps(
                self.service.pilot_invites.list_events(
                    self.service._pilot_module_tenant_key(self.tenant_a)))
            self.assertNotIn(raw_invite, events_json)

            # List is admin-only, tenant-scoped, filtered/paginated and never
            # echoes raw tokens; delivery status is explicit.
            status, listing, _headers, raw_list = self.request(
                'GET', '/api/pilot/invites', cookie=self.cookie_a)
            self.assertEqual(status, 200, listing)
            self.assertEqual(set(listing), {
                'items', 'count', 'evaluated_at', 'email_sent',
                'notification_sent', 'delivery_status', 'external_calls'})
            self.assertEqual(listing['count'], 1)
            self.assert_delivery_flags(listing)
            self.assertEqual(set(listing['items'][0]), INVITE_FIELDS)
            self.assertEqual(listing['items'][0]['invite_id'], invite_id)
            self.assertNotIn(raw_invite, json.dumps(listing))
            self.assertNotIn(raw_invite.encode('ascii'), raw_list)
            status, filtered, _headers, _raw = self.request(
                'GET', '/api/pilot/invites?status=active&role=member&limit=1&offset=0',
                cookie=self.cookie_a)
            self.assertEqual(status, 200, filtered)
            self.assertEqual(filtered['count'], 1)
            status, none_expired, _headers, _raw = self.request(
                'GET', '/api/pilot/invites?status=expired', cookie=self.cookie_a)
            self.assertEqual(status, 200, none_expired)
            self.assertEqual(none_expired['count'], 0)
            status, bad_limit, _headers, _raw = self.request(
                'GET', '/api/pilot/invites?limit=0', cookie=self.cookie_a)
            self.assertEqual(status, 422, bad_limit)
            self.assertEqual(bad_limit['error'],
                             'Invalid limit; use an integer from 1 to 500')
            self.assertEqual(set(bad_limit), {'error', 'request_id'})
            status, bad_offset, _headers, _raw = self.request(
                'GET', '/api/pilot/invites?offset=999999', cookie=self.cookie_a)
            self.assertEqual(status, 422, bad_offset)
            self.assertIn('Invalid offset', bad_offset['error'])
            status, bad_status, _headers, _raw = self.request(
                'GET', '/api/pilot/invites?status=SECRET-STATUS-MARKER-7731',
                cookie=self.cookie_a)
            self.assertEqual(status, 422, bad_status)
            self.assertEqual(
                bad_status['error'],
                'Invalid status filter; use active, expired, accepted or revoked')
            self.assertNotIn('SECRET-STATUS-MARKER-7731', json.dumps(bad_status))
            status, bad_role, _headers, _raw = self.request(
                'GET', '/api/pilot/invites?role=SECRET-ROLE-MARKER-7732',
                cookie=self.cookie_a)
            self.assertEqual(status, 422, bad_role)
            self.assertEqual(
                bad_role['error'],
                'Invalid role filter; use admin or member')
            self.assertNotIn('SECRET-ROLE-MARKER-7732', json.dumps(bad_role))

            # Cross-tenant reads/mutations are isolated and indistinguishable.
            status, listing_b, _headers, raw_list_b = self.request(
                'GET', '/api/pilot/invites', cookie=self.cookie_b)
            self.assertEqual(status, 200, listing_b)
            self.assertEqual(listing_b['items'], [])
            self.assertEqual(listing_b['count'], 0)
            self.assertNotIn(raw_invite, raw_list_b.decode('utf-8'))
            for action in ('resend', 'revoke'):
                response = self.request(
                    'POST', f'/api/pilot/invites/{invite_id}/{action}',
                    body={}, cookie=self.cookie_b)
                self.assert_fixed_error(response, 404, 'Invite not found')
            status, listing_after_foreign, _headers, _raw = self.request(
                'GET', '/api/pilot/invites', cookie=self.cookie_a)
            self.assertEqual(status, 200)
            self.assertEqual(listing_after_foreign['count'], 1)
            kept = listing_after_foreign['items'][0]
            self.assertEqual((kept['status'], kept['resend_count'],
                              kept['revision']), ('active', 0, 1))
            self.assertEqual(
                self.service.pilot_invites.verify_invite(raw_invite)['invite_id'],
                invite_id)
            status, created_b, _headers, _raw = self.request(
                'POST', '/api/pilot/invites', body={'role': 'admin'},
                cookie=self.cookie_b)
            self.assertEqual(status, 201, created_b)
            raw_tokens.append(created_b['invite_token'])
            self.assertEqual(created_b['invite']['tenant_id'], self.tenant_b)
            self.assertNotIn(created_b['invite']['invite_id'],
                             [item['invite_id'] for item in
                              self.request('GET', '/api/pilot/invites',
                                           cookie=self.cookie_a)[1]['items']])

            # Resend rotates the raw token/expiry once; old token is invalid.
            status, resent, _headers, _raw = self.request(
                'POST', f'/api/pilot/invites/{invite_id}/resend', body={},
                cookie=self.cookie_a)
            self.assertEqual(status, 200, resent)
            self.assertEqual(set(resent), {
                'invite_token', 'invite', 'email_sent', 'notification_sent',
                'delivery_status', 'external_calls'})
            raw_resent = resent['invite_token']
            raw_tokens.append(raw_resent)
            self.assertRegex(raw_resent, RAW_INVITE_RE)
            self.assertNotEqual(raw_resent, raw_invite)
            self.assert_delivery_flags(resent)
            self.assertEqual(resent['invite']['resend_count'], 1)
            self.assertEqual(resent['invite']['revision'], 2)
            self.assertNotIn(raw_resent, json.dumps(resent['invite']))
            self.assertNotIn(raw_invite, json.dumps(resent))
            with self.assertRaises(TenantInviteTokenError):
                self.service.pilot_invites.verify_invite(raw_invite)
            self.assertEqual(
                self.service.pilot_invites.verify_invite(
                    raw_resent)['invite_id'], invite_id)
            self.assertNotIn(raw_resent.encode('ascii'),
                             self.db_path.read_bytes())
            self.assert_fixed_error(
                self.request('POST', f'/api/pilot/invites/{invite_id}/resend',
                             body={'unexpected': 'field'},
                             cookie=self.cookie_a),
                422, 'Unsupported fields are not accepted')
            bad_id = self.request(
                'POST', '/api/pilot/invites/NOT-A-VALID-ID/resend', body={},
                cookie=self.cookie_a)
            self.assert_fixed_error(bad_id, 422, 'invite_id is invalid')

            # Revoke invalidates the active token; repeat is idempotent.
            status, revoked, _headers, _raw = self.request(
                'POST', f'/api/pilot/invites/{invite_id}/revoke', body={},
                cookie=self.cookie_a)
            self.assertEqual(status, 200, revoked)
            self.assertEqual(set(revoked), {
                'invite', 'email_sent', 'notification_sent',
                'delivery_status', 'external_calls'})
            self.assert_delivery_flags(revoked)
            self.assertEqual(revoked['invite']['status'], 'revoked')
            self.assertEqual(revoked['invite']['revision'], 3)
            self.assertNotIn(raw_resent, json.dumps(revoked))
            with self.assertRaises(TenantInviteTokenError):
                self.service.pilot_invites.verify_invite(raw_resent)
            status, revoked_again, _headers, _raw = self.request(
                'POST', f'/api/pilot/invites/{invite_id}/revoke', body={},
                cookie=self.cookie_a)
            self.assertEqual(status, 200, revoked_again)
            self.assertEqual(revoked_again['invite']['status'], 'revoked')
            self.assertEqual(revoked_again['invite']['revision'], 3)
            self.assert_fixed_error(
                self.request('POST', f'/api/pilot/invites/{invite_id}/resend',
                             body={}, cookie=self.cookie_a),
                409, 'Revoked invite cannot be resent')

            # Expiry proof using the injected deterministic clock: expired
            # list status, expired token rejection, resend issues a fresh one.
            status, expiring, _headers, _raw = self.request(
                'POST', '/api/pilot/invites', body={'role': 'admin'},
                cookie=self.cookie_a)
            self.assertEqual(status, 201, expiring)
            raw_expiring = expiring['invite_token']
            raw_tokens.append(raw_expiring)
            expiring_id = expiring['invite']['invite_id']
            self.invite_clock[0] += 8 * 24 * 60 * 60
            status, expired_list, _headers, _raw = self.request(
                'GET', '/api/pilot/invites?status=expired', cookie=self.cookie_a)
            self.assertEqual(status, 200, expired_list)
            self.assertEqual([item['invite_id'] for item in expired_list['items']],
                             [expiring_id])
            self.assertEqual(expired_list['items'][0]['status'], 'expired')
            with self.assertRaises(TenantInviteTokenError):
                self.service.pilot_invites.verify_invite(raw_expiring)
            status, resend_expired, _headers, _raw = self.request(
                'POST', f'/api/pilot/invites/{expiring_id}/resend', body={},
                cookie=self.cookie_a)
            self.assertEqual(status, 200, resend_expired)
            raw_fresh = resend_expired['invite_token']
            raw_tokens.append(raw_fresh)
            self.assertNotEqual(raw_fresh, raw_expiring)
            self.assertEqual(resend_expired['invite']['status'], 'active')
            self.assertEqual(
                self.service.pilot_invites.verify_invite(
                    raw_fresh)['invite_id'], expiring_id)
            with self.assertRaises(TenantInviteTokenError):
                self.service.pilot_invites.verify_invite(raw_expiring)

        logs = output.getvalue()
        self.assertTrue(logs.strip())
        for token in raw_tokens:
            self.assertNotIn(token, logs)
        self.assertNotIn(PASSWORD, logs)
        self.assertNotIn(self.service.csrf, logs)
        self.assertNotIn('SECRET-STATUS-MARKER-7731', logs)
        self.assertNotIn('SECRET-ROLE-MARKER-7732', logs)
        for marker in LEAK_MARKERS:
            self.assertNotIn(marker, logs)

    def test_password_reset_routes_admin_only_single_use_expiry_and_isolation(self):
        output = io.StringIO()
        raw_tokens = []
        with redirect_stderr(output):
            # Host/Origin/CSRF/auth/admin gates (no reset rows created).
            self.assert_fixed_error(
                self.request('POST', '/api/pilot/password-resets',
                             body={'account_label': 'Synthetic Gate Account'},
                             cookie=self.cookie_a, host='evil.invalid'),
                403, 'Host not allowed')
            self.assert_fixed_error(
                self.request('POST', '/api/pilot/password-resets',
                             body={'account_label': 'Synthetic Gate Account'},
                             cookie=self.cookie_a, csrf=False),
                403, 'Same-origin authorization required. Reload the page.')
            self.assert_fixed_error(
                self.request('POST', '/api/pilot/password-resets/consume',
                             body={'reset_token': 'synthetic-token'},
                             cookie=self.cookie_a, origin=False),
                403, 'Same-origin authorization required. Reload the page.')
            for path, body in (
                    ('/api/pilot/password-resets',
                     {'account_label': 'Synthetic Gate Account'}),
                    ('/api/pilot/password-resets/consume',
                     {'reset_token': 'synthetic-token'})):
                self.assert_fixed_error(
                    self.request('POST', path, body=body, cookie=''),
                    401, 'Sign in with a pilot account to continue.')
                self.assert_fixed_error(
                    self.request('POST', path, body=body,
                                 cookie=self.cookie_member_a),
                    403, 'Not authorised')
            with sqlite3.connect(self.db_path) as db:
                self.assertEqual(db.execute(
                    'SELECT COUNT(*) FROM pilot_password_resets').fetchone()[0], 0)

            # Admin A requests a reset token: returned raw once, no account
            # lookup, no email/notification delivery.
            status, requested, _headers, raw = self.request(
                'POST', '/api/pilot/password-resets',
                body={'account_label': 'Synthetic Account Label'},
                cookie=self.cookie_a)
            self.assertEqual(status, 201, requested)
            self.assertEqual(set(requested), {
                'reset_token', 'reset', 'email_sent', 'notification_sent',
                'delivery_status', 'account_lookup_performed', 'external_calls'})
            raw_reset = requested['reset_token']
            raw_tokens.append(raw_reset)
            self.assertRegex(raw_reset, RAW_RESET_RE)
            self.assert_delivery_flags(requested, reset=True)
            reset = requested['reset']
            self.assertEqual(set(reset), RESET_FIELDS)
            self.assertEqual(reset['tenant_id'], self.tenant_a)
            self.assertEqual(reset['account_label'], 'Synthetic Account Label')
            self.assertEqual(reset['status'], 'active')
            self.assertEqual(reset['created_by'], '[REDACTED]')
            self.assertEqual(reset['revision'], 1)
            self.assertIs(reset['token_plaintext_stored'], False)
            self.assertEqual(reset['token_hash_algorithm'], 'sha256')
            self.assertIs(reset['email_sent'], False)
            self.assertIs(reset['account_lookup_performed'], False)
            self.assertEqual(reset['external_calls'], 0)
            self.assertNotIn(raw_reset, json.dumps(reset))
            self.assertNotIn('token_hash', reset)
            self.assertNotIn('reset_token', reset)
            with sqlite3.connect(self.db_path) as db:
                columns = [row[1] for row in db.execute(
                    'PRAGMA table_info(pilot_password_resets)')]
                self.assertIn('token_hash', columns)
                self.assertNotIn('token', columns)
                stored_hash = db.execute(
                    'SELECT token_hash FROM pilot_password_resets WHERE reset_id=?',
                    (reset['reset_id'],)).fetchone()[0]
            self.assertEqual(stored_hash,
                             hashlib.sha256(raw_reset.encode('ascii')).hexdigest())
            self.assertNotIn(raw_reset.encode('ascii'), self.db_path.read_bytes())
            events_json = json.dumps(
                self.service.pilot_password_resets.list_events(
                    self.service._pilot_module_tenant_key(self.tenant_a)))
            self.assertNotIn(raw_reset, events_json)

            # Per-tenant+label request cooldown -> fixed 429, no new row.
            self.assert_fixed_error(
                self.request('POST', '/api/pilot/password-resets',
                             body={'account_label': 'Synthetic Account Label'},
                             cookie=self.cookie_a),
                429, 'Too many reset requests; try again later')
            with sqlite3.connect(self.db_path) as db:
                self.assertEqual(db.execute(
                    'SELECT COUNT(*) FROM pilot_password_resets').fetchone()[0], 1)

            # Different account label has an independent bucket.
            status, other_requested, _headers, _raw = self.request(
                'POST', '/api/pilot/password-resets',
                body={'account_label': 'Synthetic Other Account'},
                cookie=self.cookie_a)
            self.assertEqual(status, 201, other_requested)
            raw_other = other_requested['reset_token']
            raw_tokens.append(raw_other)

            # After cooldown a new request succeeds and supersedes the prior
            # pending token for the same tenant+label (single active token).
            self.reset_clock[0] += 61
            status, superseding, _headers, _raw = self.request(
                'POST', '/api/pilot/password-resets',
                body={'account_label': 'Synthetic Account Label'},
                cookie=self.cookie_a)
            self.assertEqual(status, 201, superseding)
            raw_reset2 = superseding['reset_token']
            raw_tokens.append(raw_reset2)
            self.assertNotEqual(raw_reset2, raw_reset)
            with self.assertRaises(PasswordResetTokenError):
                self.service.pilot_password_resets.verify_reset(raw_reset)
            self.assertEqual(
                self.service.pilot_password_resets.verify_reset(
                    raw_reset2)['reset_id'], superseding['reset']['reset_id'])
            self.assertEqual(
                self.service.pilot_password_resets.verify_reset(
                    raw_other)['status'], 'active')

            # Cross-tenant consume denial is generic and does not burn the
            # token; tenant B requesting the same label gets its own record.
            self.assert_fixed_error(
                self.request('POST', '/api/pilot/password-resets/consume',
                             body={'reset_token': raw_reset2},
                             cookie=self.cookie_b),
                401, 'Invalid or expired reset token')
            self.assertEqual(
                self.service.pilot_password_resets.verify_reset(
                    raw_reset2)['status'], 'active')
            status, requested_b, _headers, _raw = self.request(
                'POST', '/api/pilot/password-resets',
                body={'account_label': 'Synthetic Account Label'},
                cookie=self.cookie_b)
            self.assertEqual(status, 201, requested_b)
            raw_b = requested_b['reset_token']
            raw_tokens.append(raw_b)
            self.assertEqual(requested_b['reset']['tenant_id'], self.tenant_b)
            self.assert_fixed_error(
                self.request('POST', '/api/pilot/password-resets/consume',
                             body={'reset_token': raw_b}, cookie=self.cookie_a),
                401, 'Invalid or expired reset token')
            self.assertEqual(
                self.service.pilot_password_resets.verify_reset(raw_b)['tenant_id'],
                self.service._pilot_module_tenant_key(self.tenant_b))

            # Consume is single-use: first 200 consumed, replay generic 401.
            status, consumed, _headers, raw = self.request(
                'POST', '/api/pilot/password-resets/consume',
                body={'reset_token': raw_reset2}, cookie=self.cookie_a)
            self.assertEqual(status, 200, consumed)
            self.assertEqual(set(consumed), {
                'reset', 'email_sent', 'notification_sent',
                'delivery_status', 'account_lookup_performed', 'external_calls'})
            self.assert_delivery_flags(consumed, reset=True)
            self.assertEqual(set(consumed['reset']), RESET_FIELDS)
            self.assertEqual(consumed['reset']['status'], 'consumed')
            self.assertEqual(consumed['reset']['consumed_by'], '[REDACTED]')
            self.assertEqual(consumed['reset']['tenant_id'], self.tenant_a)
            self.assertNotIn(raw_reset2, json.dumps(consumed))
            self.assertNotIn(raw_reset2.encode('ascii'), raw)
            self.assert_fixed_error(
                self.request('POST', '/api/pilot/password-resets/consume',
                             body={'reset_token': raw_reset2},
                             cookie=self.cookie_a),
                401, 'Invalid or expired reset token')
            self.assert_fixed_error(
                self.request('POST', '/api/pilot/password-resets/consume',
                             body={'reset_token': 'malformed-synthetic-token'},
                             cookie=self.cookie_a),
                401, 'Invalid or expired reset token')
            self.assert_fixed_error(
                self.request('POST', '/api/pilot/password-resets/consume',
                             body={'reset_token': 12345}, cookie=self.cookie_a),
                401, 'Invalid or expired reset token')

            # Consume token_other still works once, then replay fails.
            status, consumed_other, _headers, _raw = self.request(
                'POST', '/api/pilot/password-resets/consume',
                body={'reset_token': raw_other}, cookie=self.cookie_a)
            self.assertEqual(status, 200, consumed_other)
            self.assertEqual(consumed_other['reset']['status'], 'consumed')
            self.assert_fixed_error(
                self.request('POST', '/api/pilot/password-resets/consume',
                             body={'reset_token': raw_other}, cookie=self.cookie_a),
                401, 'Invalid or expired reset token')

            # Expiry: 15-minute fixed TTL boundary denies consume generically
            # and public status recomputes expired.
            self.reset_clock[0] += 10
            status, expiring, _headers, _raw = self.request(
                'POST', '/api/pilot/password-resets',
                body={'account_label': 'Synthetic Expiring Account'},
                cookie=self.cookie_a)
            self.assertEqual(status, 201, expiring)
            raw_expiring = expiring['reset_token']
            raw_tokens.append(raw_expiring)
            expiring_id = expiring['reset']['reset_id']
            self.reset_clock[0] += 901
            self.assertEqual(
                self.service.pilot_password_resets.get_reset(
                    self.service._pilot_module_tenant_key(self.tenant_a),
                    expiring_id)['status'], 'expired')
            self.assert_fixed_error(
                self.request('POST', '/api/pilot/password-resets/consume',
                             body={'reset_token': raw_expiring},
                             cookie=self.cookie_a),
                401, 'Invalid or expired reset token')
            self.assertEqual(
                self.service.pilot_password_resets.get_reset(
                    self.service._pilot_module_tenant_key(self.tenant_a),
                    expiring_id)['status'], 'expired')

            # Validation and malformed body errors are fixed/secret-free.
            self.assert_fixed_error(
                self.request('POST', '/api/pilot/password-resets',
                             body={'account_label': 'Synthetic Label',
                                   'email': 'secret@example.invalid'},
                             cookie=self.cookie_a),
                422, 'Unsupported fields are not accepted')
            secret_label = 'password=SYNTHETIC-SECRET-LABEL-9341'
            self.assert_fixed_error(
                self.request('POST', '/api/pilot/password-resets',
                             body={'account_label': secret_label},
                             cookie=self.cookie_a),
                422, 'account_label must not contain secret or personal data',
                secrets=(secret_label, 'SYNTHETIC-SECRET-LABEL-9341'))
            self.assert_fixed_error(
                self.request('POST', '/api/pilot/password-resets',
                             body={'account_label': ''}, cookie=self.cookie_a),
                422, 'account_label is required')
            self.assert_fixed_error(
                self.request('POST', '/api/pilot/password-resets/consume',
                             body={'reset_token': raw_b,
                                   'extra': 'field'}, cookie=self.cookie_a),
                422, 'Unsupported fields are not accepted')
            malformed_secret = b'{"reset_token":"SYNTHETIC-RAW-BODY-SECRET-4421"'
            self.assert_fixed_error(
                self.request('POST', '/api/pilot/password-resets/consume',
                             raw_body=malformed_secret, cookie=self.cookie_a),
                400,
                'Invalid request. Check required fields and send one bounded JSON object.',
                secrets=('SYNTHETIC-RAW-BODY-SECRET-4421',))

        logs = output.getvalue()
        self.assertTrue(logs.strip())
        for token in raw_tokens:
            self.assertNotIn(token, logs)
        self.assertNotIn(PASSWORD, logs)
        self.assertNotIn('SYNTHETIC-SECRET-LABEL-9341', logs)
        self.assertNotIn('SYNTHETIC-RAW-BODY-SECRET-4421', logs)
        self.assertNotIn(self.service.csrf, logs)
        for marker in LEAK_MARKERS:
            self.assertNotIn(marker, logs)

    def test_phone_like_auth_tenant_id_maps_to_safe_module_key_and_real_tenant_in_responses(self):
        # Random auth tenant ids (`ten_<16hex>`) can contain a 9+ digit run
        # rejected by A439/A444's phone-like secret filter. The wiring uses a
        # deterministic letters-only module key for those ids only and still
        # returns/checks the real own-tenant id at the HTTP boundary.
        tenant_id = 'ten_1234567890abcdef'
        alias_email = 'synthetic.alias.admin@example.invalid'
        with self.service.auth._db:
            self.service.auth._db.execute(
                'INSERT INTO tenants(id,name,created_at) VALUES(?,?,?)',
                (tenant_id, 'Synthetic Phone Like Tenant', time.time()))
        self.service.auth.create_user(tenant_id, alias_email, PASSWORD, 'admin')
        alias_cookie = self.login(alias_email)
        alias_key = self.service._pilot_module_tenant_key(tenant_id)
        self.assertNotEqual(alias_key, tenant_id)
        self.assertRegex(alias_key, r'^tenalias[bcdfghjklmnpqrst]+$')
        self.assertEqual(self.service._pilot_module_tenant_key(tenant_id), alias_key)
        self.assertEqual(self.service._pilot_module_tenant_key('ten_abc123def456abcd'),
                         'ten_abc123def456abcd')
        status, created, _headers, _raw = self.request(
            'POST', '/api/pilot/invites', body={'role': 'member'},
            cookie=alias_cookie)
        self.assertEqual(status, 201, created)
        self.assertEqual(created['invite']['tenant_id'], tenant_id)
        invite_id = created['invite']['invite_id']
        with sqlite3.connect(self.db_path) as db:
            stored_tenant = db.execute(
                'SELECT tenant_id FROM pilot_invites WHERE invite_id=?',
                (invite_id,)).fetchone()[0]
        self.assertEqual(stored_tenant, alias_key)
        status, listed, _headers, _raw = self.request(
            'GET', '/api/pilot/invites', cookie=alias_cookie)
        self.assertEqual(status, 200, listed)
        self.assertEqual([item['tenant_id'] for item in listed['items']], [tenant_id])
        status, resent, _headers, _raw = self.request(
            'POST', f'/api/pilot/invites/{invite_id}/resend', body={},
            cookie=alias_cookie)
        self.assertEqual(status, 200, resent)
        self.assertEqual(resent['invite']['tenant_id'], tenant_id)
        status, revoked, _headers, _raw = self.request(
            'POST', f'/api/pilot/invites/{invite_id}/revoke', body={},
            cookie=alias_cookie)
        self.assertEqual(status, 200, revoked)
        self.assertEqual(revoked['invite']['tenant_id'], tenant_id)
        status, requested, _headers, _raw = self.request(
            'POST', '/api/pilot/password-resets',
            body={'account_label': 'Synthetic Alias Account'},
            cookie=alias_cookie)
        self.assertEqual(status, 201, requested)
        self.assertEqual(requested['reset']['tenant_id'], tenant_id)
        reset_id = requested['reset']['reset_id']
        with sqlite3.connect(self.db_path) as db:
            stored_reset_tenant = db.execute(
                'SELECT tenant_id FROM pilot_password_resets WHERE reset_id=?',
                (reset_id,)).fetchone()[0]
        self.assertEqual(stored_reset_tenant, alias_key)
        status, consumed, _headers, _raw = self.request(
            'POST', '/api/pilot/password-resets/consume',
            body={'reset_token': requested['reset_token']}, cookie=alias_cookie)
        self.assertEqual(status, 200, consumed)
        self.assertEqual(consumed['reset']['tenant_id'], tenant_id)
        self.assertEqual(consumed['reset']['status'], 'consumed')

    def test_route_log_templates_rate_policy_and_no_secret_in_logs(self):
        invite_id = 'inv_' + 'a' * 24
        secret = 'SECRET-PATH-VALUE-8129'
        self.assertEqual(route_for_log('/api/pilot/invites'),
                         '/api/pilot/invites')
        self.assertEqual(route_for_log(f'/api/pilot/invites/{invite_id}/resend?token={secret}'),
                         '/api/pilot/invites/{invite_id}/resend')
        self.assertEqual(route_for_log(f'/api/pilot/invites/{invite_id}/revoke'),
                         '/api/pilot/invites/{invite_id}/revoke')
        self.assertEqual(route_for_log('/api/pilot/invites/weird/other'),
                         '/api/pilot/invites/{unmatched}')
        self.assertEqual(route_for_log('/api/pilot/password-resets'),
                         '/api/pilot/password-resets')
        self.assertEqual(
            route_for_log(f'/api/pilot/password-resets/consume?token={secret}'),
            '/api/pilot/password-resets/consume')

        limiter = build_pilot_rate_limiter()
        route_names = set(limiter._route_limiters)
        for route in (
                'api/pilot/invites',
                'api/pilot/invites/{invite_id}/resend',
                'api/pilot/invites/{invite_id}/revoke',
                'api/pilot/password-resets',
                'api/pilot/password-resets/consume'):
            self.assertIn(route, route_names)
            outcome = limiter.check(self.tenant_a, route)
            self.assertTrue(outcome.allowed, route)

        output = io.StringIO()
        with redirect_stderr(output):
            # Secret-shaped invalid invite id and secret-like account label.
            self.assert_fixed_error(
                self.request(
                    'POST', f'/api/pilot/invites/{secret}/resend', body={},
                    cookie=self.cookie_a),
                422, 'invite_id is invalid', secrets=(secret,))
            self.assert_fixed_error(
                self.request(
                    'POST', '/api/pilot/password-resets',
                    body={'account_label': f'password={secret}'},
                    cookie=self.cookie_a),
                422, 'account_label must not contain secret or personal data',
                secrets=(secret,))
        lines = [json.loads(line) for line in output.getvalue().splitlines()
                 if line.strip()]
        self.assertEqual(len(lines), 2)
        self.assertEqual({line['route'] for line in lines}, {
            '/api/pilot/invites/{invite_id}/resend',
            '/api/pilot/password-resets'})
        for line in lines:
            self.assertEqual(set(line), {
                'request_id', 'route', 'status', 'error_class'})
            self.assertRegex(line['request_id'], r'^[0-9a-f]{32}$')
        self.assertNotIn(secret, output.getvalue())


if __name__ == '__main__':
    unittest.main()
