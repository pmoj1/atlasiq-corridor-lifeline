"""A591 pilot tenant offboarding / data-purge completeness gate.

Synthetic temp private SQLite DBs + local in-process loopback only. Proves the
actual behaviour of the available tenant deletion/offboarding tools and pins
the orphaned-data residuals honestly instead of editing backend code:

- ``PilotTenantDataLifecycle.delete_tenant`` (A526) removes ONLY the five agent
  stores' rows and the separate agent audit mirror, writes a tombstone, and
  leaves readings, auth users/sessions, invites, password-reset requests,
  pilot/auth/tenant audit rows and all other stores untouched. The old session
  token still authenticates afterwards.
- ``pilot_tenant_provisioning.disable_tenant`` suspends access and revokes
  sessions (old token/login fail, other tenant unaffected) but deletes nothing;
  re-enable restores login while old sessions stay revoked.
- The only exposed HTTP deletion route is per-site readings DELETE: it removes
  only that tenant/site's readings and appends one ``data_deletion`` audit row;
  users/sessions/invites/resets/prior audit rows and other tenant are retained.
- No HTTP tenant-deletion route exists (DELETE /api/pilot/tenants/<id> -> 404).
- No full tenant purge/account-closure/erasure tool exists; retention windows
  and account-closure process are explicitly NOT decided in
  ``docs/agent-team/pilot-data-lifecycle-offboarding.md``; A526's five-store
  delete scope is documented only in its module docstring/tests, and the
  operator offboarding doc says no tenant/account deletion tool exists.

**NOT YET READY FOR PILOTS** retained.
"""
from datetime import datetime, timezone
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest

from corridor_lifeline import fuel_ingestion
from corridor_lifeline import pilot_closure_predictor as predictor
from corridor_lifeline import pilot_tenant_provisioning as provision
from corridor_lifeline.mining_server import MiningService
from corridor_lifeline.pilot_tenant_data_lifecycle import (
    PilotTenantDataLifecycle,
)
from corridor_lifeline.tenant_auth import AuthError

TOKEN = 'p' * 32
EMAIL_A = 'a591.synthetic.alpha@example.invalid'
EMAIL_B = 'a591.synthetic.bravo@example.invalid'
PASSWORD_A = 'synthetic-a591-alpha-password-1'
PASSWORD_B = 'synthetic-a591-bravo-password-2'
SITE_A = 'a591-site-alpha'
SITE_B = 'a591-site-bravo'
T0 = datetime(2026, 12, 23, 5, 0, tzinfo=timezone.utc)
PILOT_TABLES = (
    'pilot_readings', 'pilot_audit', 'pilot_invites',
    'pilot_invite_events', 'pilot_password_resets',
    'pilot_password_reset_events', 'tenant_audit_log',
    'pilot_closure_events', 'pilot_closure_predictor_events',
)


def _reading(site_id, level=185000):
    reading, errors = fuel_ingestion.validate_reading({
        'site_id': site_id,
        'measured_at': '2024-03-01T06:00:00+00:00',
        'tank_capacity_l': 500000,
        'fuel_level_l': level,
        'burn_lph': 4200,
        'reserve_l': 50000,
    })
    if errors:
        raise AssertionError(errors)
    return reading


class PilotTenantPurgeGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a591-')
        self.addCleanup(self.tmp.cleanup)
        self.data_dir = Path(self.tmp.name) / 'data'
        self.data_dir.mkdir(mode=0o700)
        self.pilot_path = self.data_dir / 'pilot.sqlite3'
        self.auth_path = self.data_dir / 'auth.sqlite3'
        self.service = MiningService(
            str(self.data_dir), TOKEN, pilot_only=True, auth_iterations=1000)
        self.addCleanup(self.service.close)
        self.tenant_a = self.service.auth.create_tenant('A591 Synthetic Alpha')
        self.tenant_b = self.service.auth.create_tenant('A591 Synthetic Bravo')
        self.user_a = self.service.auth.create_user(
            self.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        self.user_b = self.service.auth.create_user(
            self.tenant_b, EMAIL_B, PASSWORD_B, 'member')
        self.token_a, self.principal_a = self.service.pilot_login(
            EMAIL_A, PASSWORD_A)
        self.token_b, self.principal_b = self.service.pilot_login(
            EMAIL_B, PASSWORD_B)
        self.cookie_a = 'atlasiq_pilot_session=' + self.token_a
        self.cookie_b = 'atlasiq_pilot_session=' + self.token_b
        self._seed_tenant(
            self.tenant_a, EMAIL_A, 'a591-account-alpha', SITE_A, 185000)
        self._seed_tenant(
            self.tenant_b, EMAIL_B, 'a591-account-bravo', SITE_B, 175000)
        self.server = ThreadingHTTPServer(
            ('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)
        self.port = self.server.server_port
        self.base = f'http://127.0.0.1:{self.port}'

    def _stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def _seed_tenant(self, tenant_id, email, account_label, site_id, level):
        self.service.pilot_store.insert_readings(
            tenant_id, [_reading(site_id, level)], actor=email,
            source='manual')
        self.service.pilot_invites.create_invite(
            tenant_id, role='member', actor=email, actor_role='admin',
            at=T0)
        self.service.pilot_password_resets.request_reset(
            tenant_id, account_label=account_label, actor=email, at=T0)
        self.service.tenant_audit.append(
            tenant_id, email, 'synthetic_a591_event',
            entity_id='synthetic-entity', detail={'safe': 'synthetic'})
        with predictor.PilotClosurePredictorStore(
                self.pilot_path, now=lambda: T0) as store:
            store.create_historical_event(
                tenant_id, corridor_label='synthetic-corridor',
                duration_hours=4, actor='synthetic-a591', at=T0)

    def _count(self, db_path, table, where='', params=()):
        connection = sqlite3.connect(
            Path(db_path).resolve().as_uri() + '?mode=ro', uri=True)
        try:
            exists = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                (table,)).fetchone()
            if not exists:
                return 0
            query = f'SELECT COUNT(*) FROM "{table}"'
            if where:
                query += ' WHERE ' + where
            return int(connection.execute(query, params).fetchone()[0])
        finally:
            connection.close()

    def _pilot_counts(self, tenant_id):
        return {
            table: self._count(
                self.pilot_path, table, 'tenant_id=?', (tenant_id,))
            for table in PILOT_TABLES
        }

    def _auth_counts(self, tenant_id):
        sessions = self._count(
            self.auth_path,
            'sessions',
            'user_id IN (SELECT id FROM users WHERE tenant_id=?)',
            (tenant_id,))
        return {
            'users': self._count(
                self.auth_path, 'users', 'tenant_id=?', (tenant_id,)),
            'sessions': sessions,
            'auth_audit': self._count(
                self.auth_path, 'auth_audit', 'tenant_id=?', (tenant_id,)),
            'tenant_access_state': self._count(
                self.auth_path, 'tenant_access_state', 'tenant_id=?',
                (tenant_id,)),
        }

    def _counts(self):
        return {
            'pilot_a': self._pilot_counts(self.tenant_a),
            'pilot_b': self._pilot_counts(self.tenant_b),
            'auth_a': self._auth_counts(self.tenant_a),
            'auth_b': self._auth_counts(self.tenant_b),
        }

    def _request(self, method, path, *, cookie=None, body=None,
                 include_origin=True):
        connection = HTTPConnection('127.0.0.1', self.port, timeout=15)
        headers = {'Accept': 'application/json'}
        if cookie is not None:
            headers['Cookie'] = cookie
        if method != 'GET':
            if include_origin:
                headers['Origin'] = self.base
            headers['X-AtlasIQ-Token'] = self.service.csrf
        data = None
        if body is not None:
            data = json.dumps(body).encode('utf-8')
            headers['Content-Type'] = 'application/json'
        try:
            connection.request(method, path, body=data, headers=headers)
            response = connection.getresponse()
            raw = response.read()
            status = response.status
            response_headers = dict(response.getheaders())
        finally:
            connection.close()
        text = raw.decode('utf-8')
        try:
            payload = json.loads(text) if text else None
        except ValueError:
            payload = None
        return status, payload, response_headers, text

    def test_lifecycle_delete_purges_only_five_agent_stores_and_leaves_core_records(self):
        before = self._counts()
        self.assertGreater(before['pilot_a']['pilot_readings'], 0)
        self.assertGreater(before['pilot_a']['pilot_audit'], 0)
        self.assertGreater(before['pilot_a']['pilot_invites'], 0)
        self.assertGreater(before['pilot_a']['pilot_password_resets'], 0)
        self.assertGreater(before['pilot_a']['tenant_audit_log'], 0)
        self.assertGreater(before['pilot_a']['pilot_closure_events'], 0)
        self.assertGreater(before['auth_a']['users'], 0)
        self.assertGreater(before['auth_a']['sessions'], 0)
        self.assertGreater(before['auth_a']['auth_audit'], 0)
        for key in before:
            self.assertGreater(sum(before[key].values()), 0, key)

        # No exposed HTTP tenant-deletion/offboarding route exists: DELETE on
        # /api/pilot/tenants/<id> returns generic 404 and mutates nothing.
        status, payload, headers, _text = self._request(
            'DELETE', f'/api/pilot/tenants/{self.tenant_a}',
            cookie=self.cookie_a, body={'confirm': self.tenant_a})
        self.assertEqual(status, 404)
        self.assertEqual(payload['error'], 'Not found')
        self.assertIn('request_id', payload)
        self.assertNotIn('Set-Cookie', headers)
        self.assertEqual(self._counts(), before)

        # A526 lifecycle delete_tenant removes only the five agent store rows
        # for A (plus its agent audit-mirror rows if present) and writes a
        # tombstone; all core auth/pilot records remain (orphaned-data gap).
        lifecycle = PilotTenantDataLifecycle(str(self.pilot_path))
        result = lifecycle.delete_tenant(self.tenant_a)
        self.assertTrue(result['ok'], result)
        self.assertTrue(result['deleted'], result)
        self.assertGreaterEqual(result['total_deleted'], 1)
        self.assertIsNotNone(result['tombstone'])
        self.assertEqual(result['tombstone']['tenant_id'], self.tenant_a)
        self.assertTrue(lifecycle.verify_tombstone(self.tenant_a)['ok'])
        after_delete = self._counts()
        # Five-agent store rows for A are gone; B's remain.
        self.assertEqual(after_delete['pilot_a']['pilot_closure_events'], 0)
        self.assertEqual(
            after_delete['pilot_a']['pilot_closure_predictor_events'], 0)
        self.assertEqual(
            after_delete['pilot_b']['pilot_closure_events'],
            before['pilot_b']['pilot_closure_events'])
        # Core records named in this gate are untouched for A and B.
        for table in (
                'pilot_readings', 'pilot_audit', 'pilot_invites',
                'pilot_invite_events', 'pilot_password_resets',
                'pilot_password_reset_events', 'tenant_audit_log'):
            with self.subTest(retained_after_lifecycle_delete=table):
                self.assertEqual(
                    after_delete['pilot_a'][table],
                    before['pilot_a'][table])
                self.assertEqual(
                    after_delete['pilot_b'][table],
                    before['pilot_b'][table])
        self.assertEqual(after_delete['auth_a'], before['auth_a'])
        self.assertEqual(after_delete['auth_b'], before['auth_b'])
        self.assertEqual(
            self._count(self.pilot_path,
                        'pilot_tenant_data_lifecycle_tombstones',
                        'tenant_id=?', (self.tenant_a,)), 1)
        self.assertEqual(
            self._count(self.pilot_path,
                        'pilot_tenant_data_lifecycle_tombstones',
                        'tenant_id=?', (self.tenant_b,)), 0)

        # Old A session token still authenticates and reads own retained data;
        # A can still log in. This is the honest orphaned-data residual: the
        # five-store lifecycle delete is not a full tenant offboarding purge.
        status, session_payload, _headers, _text = self._request(
            'GET', '/api/pilot/session', cookie=self.cookie_a)
        self.assertEqual(status, 200)
        self.assertEqual(session_payload['principal']['tenant_id'],
                         self.tenant_a)
        status, readings_payload, _headers, _text = self._request(
            'GET', '/api/pilot/readings?limit=500', cookie=self.cookie_a)
        self.assertEqual(status, 200)
        self.assertGreaterEqual(readings_payload['count'], 1)
        self.assertTrue(all(item['tenant_id'] == self.tenant_a
                            for item in readings_payload['items']))
        status, audit_payload, _headers, _text = self._request(
            'GET', '/api/pilot/audit', cookie=self.cookie_a)
        self.assertEqual(status, 200)
        self.assertTrue(audit_payload['items'])
        status, login_payload, _headers, _text = self._request(
            'POST', '/api/pilot/login',
            body={'email': EMAIL_A, 'password': PASSWORD_A})
        self.assertEqual(status, 200)
        self.assertEqual(login_payload['status'], 'authenticated')
        self.assertEqual(login_payload['principal']['tenant_id'],
                         self.tenant_a)

        # Tenant B remains fully intact and authenticated.
        status, session_b, _headers, _text = self._request(
            'GET', '/api/pilot/session', cookie=self.cookie_b)
        self.assertEqual(status, 200)
        self.assertEqual(session_b['principal']['tenant_id'], self.tenant_b)
        self.assertEqual(self._pilot_counts(self.tenant_b),
                         before['pilot_b'])

    def test_disable_tenant_suspends_access_and_revokes_sessions_without_deleting_data(self):
        before = self._counts()
        result = provision.disable_tenant(
            str(self.data_dir), self.tenant_a, auth_iterations=1000)
        self.assertEqual(result['status'], 'disabled')
        self.assertEqual(result['users_disabled'], 1)
        self.assertGreaterEqual(result['sessions_revoked'], 1)
        with provision.TenantProvisioner(
                str(self.data_dir), auth_iterations=1000) as check:
            self.assertEqual(check.tenant_status(self.tenant_a), 'disabled')
            self.assertEqual(check.tenant_status(self.tenant_b), 'active')

        # Suspension deletes nothing: all A/B records and users/sessions rows
        # remain (session rows are revoked, not deleted; auth audit gains rows).
        after_disable = self._counts()
        self.assertEqual(after_disable['pilot_a'], before['pilot_a'])
        self.assertEqual(after_disable['pilot_b'], before['pilot_b'])
        self.assertEqual(after_disable['auth_a']['users'],
                         before['auth_a']['users'])
        self.assertEqual(after_disable['auth_a']['sessions'],
                         before['auth_a']['sessions'])
        self.assertEqual(after_disable['auth_b'], before['auth_b'])
        self.assertEqual(
            self._count(self.auth_path, 'tenant_access_state',
                        'tenant_id=? AND status=?',
                        (self.tenant_a, 'disabled')), 1)
        self.assertEqual(
            self._count(self.auth_path, 'tenant_access_state',
                        'tenant_id=? AND status=?',
                        (self.tenant_b, 'disabled')), 0)

        # Sessions/tokens for disabled A no longer authenticate, and login is
        # generically denied; B remains fully authenticated and readable.
        with self.assertRaises(AuthError):
            self.service.auth.resolve_session(self.token_a)
        status, payload, headers, _text = self._request(
            'GET', '/api/pilot/session', cookie=self.cookie_a)
        self.assertEqual(status, 401)
        self.assertEqual(payload['error'],
                         'Sign in with a pilot account to continue.')
        self.assertNotIn('Set-Cookie', headers)
        status, payload, headers, _text = self._request(
            'POST', '/api/pilot/login',
            body={'email': EMAIL_A, 'password': PASSWORD_A})
        self.assertEqual(status, 401)
        self.assertEqual(payload['error'], 'Invalid email or password')
        self.assertNotIn('Set-Cookie', headers)
        status, session_b, _headers, _text = self._request(
            'GET', '/api/pilot/session', cookie=self.cookie_b)
        self.assertEqual(status, 200)
        self.assertEqual(session_b['principal']['tenant_id'], self.tenant_b)
        status, readings_b, _headers, _text = self._request(
            'GET', '/api/pilot/readings?limit=500', cookie=self.cookie_b)
        self.assertEqual(status, 200)
        self.assertEqual(readings_b['count'], 1)
        self.assertTrue(all(item['tenant_id'] == self.tenant_b
                            for item in readings_b['items']))

        # Re-enable restores fresh login and access to still-retained rows,
        # while the pre-disable session token stays revoked (no purge, no
        # session revival).
        enabled = provision.enable_tenant(
            str(self.data_dir), self.tenant_a, auth_iterations=1000)
        self.assertEqual(enabled['status'], 'active')
        self.assertEqual(enabled['users_enabled'], 1)
        status, payload, headers, _text = self._request(
            'GET', '/api/pilot/session', cookie=self.cookie_a)
        self.assertEqual(status, 401)
        self.assertEqual(payload['error'],
                         'Sign in with a pilot account to continue.')
        status, login_payload, headers, _text = self._request(
            'POST', '/api/pilot/login',
            body={'email': EMAIL_A, 'password': PASSWORD_A})
        self.assertEqual(status, 200)
        self.assertEqual(login_payload['status'], 'authenticated')
        self.assertEqual(login_payload['principal']['tenant_id'],
                         self.tenant_a)
        fresh_cookie = headers['Set-Cookie'].split(';', 1)[0]
        status, readings_a, _headers, _text = self._request(
            'GET', '/api/pilot/readings?limit=500', cookie=fresh_cookie)
        self.assertEqual(status, 200)
        self.assertEqual(readings_a['count'], 1)
        self.assertEqual(readings_a['items'][0]['tenant_id'], self.tenant_a)
        self.assertEqual(self._pilot_counts(self.tenant_b),
                         before['pilot_b'])

    def test_only_exposed_deletion_route_removes_site_readings_and_retains_other_records(self):
        before = self._counts()
        status, payload, headers, _text = self._request(
            'DELETE', f'/api/pilot/sites/{SITE_A}/readings',
            cookie=self.cookie_a, body={'confirm': SITE_A})
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload['status'], 'deleted')
        self.assertEqual(payload['deleted_count'], 1)
        self.assertNotIn('Set-Cookie', headers)
        after = self._counts()
        self.assertEqual(after['pilot_a']['pilot_readings'], 0)
        self.assertEqual(after['pilot_b']['pilot_readings'],
                         before['pilot_b']['pilot_readings'])
        # Only one data_deletion pilot audit row is appended; prior reading
        # audit rows, auth/users/sessions, invites, resets and tenant audit stay.
        self.assertEqual(after['pilot_a']['pilot_audit'],
                         before['pilot_a']['pilot_audit'] + 1)
        self.assertEqual(
            self.audit_actions(self.tenant_a)[0], 'data_deletion')
        self.assertIn('reading_manual', self.audit_actions(self.tenant_a))
        for table in (
                'pilot_invites', 'pilot_invite_events',
                'pilot_password_resets', 'pilot_password_reset_events'):
            self.assertEqual(after['pilot_a'][table],
                             before['pilot_a'][table], table)
        # The deletion also appends one tenant-scoped security audit event.
        self.assertEqual(after['pilot_a']['tenant_audit_log'],
                         before['pilot_a']['tenant_audit_log'] + 1)
        self.assertEqual(after['auth_a'], before['auth_a'])
        self.assertEqual(after['pilot_b'], before['pilot_b'])
        self.assertEqual(after['auth_b'], before['auth_b'])
        status, session_a, _headers, _text = self._request(
            'GET', '/api/pilot/session', cookie=self.cookie_a)
        self.assertEqual(status, 200)
        self.assertEqual(session_a['principal']['tenant_id'], self.tenant_a)
        status, login_a, _headers, _text = self._request(
            'POST', '/api/pilot/login',
            body={'email': EMAIL_A, 'password': PASSWORD_A})
        self.assertEqual(status, 200)
        self.assertEqual(login_a['status'], 'authenticated')

    def audit_actions(self, tenant_id):
        return [item['action'] for item in self.service.pilot_store.list_audit(
            tenant_id, limit=500)]


if __name__ == '__main__':
    unittest.main()
