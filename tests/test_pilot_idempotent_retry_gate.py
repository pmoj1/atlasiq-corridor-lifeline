"""A481 pilot-gate proof: idempotent retry and duplicate submission boundaries.

BACKEND/TESTS ONLY, synthetic local SQLite + loopback HTTP only. No production
module, ``mining_server.py`` route, OpenAPI or existing test was edited.
**NOT YET READY FOR PILOTS** retained.

Audit first (existing idempotency/duplicate handling):
- HTTP write routes (27-operation inventory):
  - ``POST /api/pilot/readings/import`` suppresses exact duplicate rows via
    tenant-scoped duplicate identity (A49/A122), returns skipped row refs,
    appends one bounded summary audit row per duplicate-skipping attempt,
    rejects same-file conflicts atomically (422) and isolates tenants.
  - ``POST /api/pilot/readings`` manual history is intentionally append-only
    and not deduplicated (A49 changed CSV only); repeated manual submissions
    create distinct history rows, while runway/options read one latest reading
    so state is not double-counted. No Idempotency-Key header is supported.
  - ``POST /api/pilot/feedback`` creates a new feedback row per accepted POST
    (no dedupe/key); ``POST /api/pilot/feedback/status`` guards workflow
    transitions, so repeating the same transition fails generically (422) and
    changes state/audit once.
  - ``POST /api/pilot/invites/{id}/revoke`` is idempotent on repeat (same
    revision/revoked_at, no second event); resend rotates a token and increments
    resend_count each call by design (no key).
  - ``POST /api/pilot/password-resets/consume`` is single-use; replay returns
    the fixed generic 401 token error and never re-consumes state.
  - ``POST /api/pilot/logout`` is idempotent; login/session behavior is covered
    by A469.
- Keyed backend write methods (service/module level, not HTTP-exposed):
  - ``MiningService.pilot_confirm_delivery`` -> delivery confirmation store's
    optional ``idempotency_key``; repeated same confirmation is a no-op with
    ``changed=False, audit=None``; conflicting key/litres raise fixed 409s.
  - ``MiningService.pilot_record_billing_charge`` -> billing ledger unique
    ``(tenant_id, idempotency_key)``; replay returns original entry with
    ``recorded=False, idempotent_replay=True``; conflicting payload returns
    fixed 409.
  - ``MiningService.pilot_cost_centres_post_spend`` -> cost-centre postings
    unique ``(tenant_id, cost_centre_id, idempotency_key)``; replay returns
    original posting with ``posted=False, idempotent_replay=True``; conflict
    409 fixed.

Gate limitation recorded honestly in DONE: HTTP pilot write routes do not
accept an ``Idempotency-Key`` and non-keyed create/request routes duplicate or
rotate by documented design; keyed replay/conflict semantics currently exist
only in service/module write methods tested below. No production change was
made because existing behavior matches documented contracts. Synthetic data
only; no real people, customers, emails, secrets, network/provider calls,
deployment or package installs.
"""
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline import fuel_ingestion
from corridor_lifeline.mining_server import MiningService

ROOT = Path(__file__).resolve().parents[1]
ACCESS_TOKEN = 'r' * 32
EMAIL_A = 'synthetic.a481.alpha@example.invalid'
EMAIL_B = 'synthetic.a481.bravo@example.invalid'
PASSWORD_A = 'synthetic-a481-alpha-password-1'
PASSWORD_B = 'synthetic-a481-bravo-password-2'
HEADER = ','.join(fuel_ingestion.TEMPLATE_HEADER)


class PilotIdempotentRetryGateTests(unittest.TestCase):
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
        self.measured = (self.now - timedelta(minutes=10)).isoformat()
        self.tenant_a = self.service.auth.create_tenant(
            'Synthetic A481 Alpha Operator')
        self.tenant_b = self.service.auth.create_tenant(
            'Synthetic A481 Bravo Operator')
        self.service.auth.create_user(self.tenant_a, EMAIL_A, PASSWORD_A,
                                      'admin')
        self.service.auth.create_user(self.tenant_b, EMAIL_B, PASSWORD_B,
                                      'admin')
        self.cookie_a = self._login(EMAIL_A, PASSWORD_A, self.tenant_a)
        self.cookie_b = self._login(EMAIL_B, PASSWORD_B, self.tenant_b)
        self.principal_a = self.service.auth.resolve_session(
            self.cookie_a.split('=', 1)[1])
        self.principal_b = self.service.auth.resolve_session(
            self.cookie_b.split('=', 1)[1])
        self.alias_a = self.service._pilot_module_tenant_key(self.tenant_a)
        self.alias_b = self.service._pilot_module_tenant_key(self.tenant_b)
        self.secret_markers = (
            PASSWORD_A, PASSWORD_B,
            self.cookie_a.split('=', 1)[1],
            self.cookie_b.split('=', 1)[1],
            self.service.csrf,
        )

    def _stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def _request(self, method, path, *, cookie='', body=None, raw=None,
                 content_type='application/json'):
        headers = {
            'Host': self.host,
            'Origin': self.base,
            'X-AtlasIQ-Token': self.service.csrf,
        }
        if cookie:
            headers['Cookie'] = cookie
        data = None
        if raw is not None:
            data = raw
            if content_type:
                headers['Content-Type'] = content_type
        elif body is not None:
            data = json.dumps(body).encode('utf-8')
            if content_type:
                headers['Content-Type'] = content_type
        elif method in ('POST', 'DELETE'):
            data = b''
        request = Request(self.base + path, data=data, headers=headers,
                          method=method)
        try:
            response = urlopen(request, timeout=10)
        except HTTPError as exc:
            response = exc
        raw_response = response.read()
        if 'json' in (response.headers.get('Content-Type') or ''):
            payload = json.loads(raw_response)
        else:
            payload = raw_response.decode('utf-8')
        return payload, response.status, response.headers

    def _login(self, email, password, expected_tenant):
        payload, status, headers = self._request(
            'POST', '/api/pilot/login',
            body={'email': email, 'password': password}, cookie='')
        self.assertEqual(status, 200, payload.get('error'))
        self.assertEqual(payload['principal']['tenant_id'], expected_tenant)
        return headers['Set-Cookie'].split(';', 1)[0]

    def _csv_row(self, site_id, measured_at, level=185000, capacity=500000,
                 burn=4200, reserve=50000):
        return ','.join(str(value) for value in (
            site_id, measured_at, capacity, level, burn, reserve, '', '', ''))

    def _post_csv(self, cookie, rows):
        text = '\n'.join([HEADER, *rows]) + '\n'
        return self._request(
            'POST', '/api/pilot/readings/import', cookie=cookie,
            raw=text.encode('utf-8'), content_type='text/csv')

    def _assert_no_secret_echo(self, value, extra=()):
        text = value if isinstance(value, str) else json.dumps(
            value, sort_keys=True, default=str)
        for marker in (*self.secret_markers, *extra):
            self.assertNotIn(marker, text)

    def _tenant_audit_actions(self, tenant_id):
        return [row['action']
                for row in self.service.tenant_audit.query(tenant_id,
                                                           limit=500)]

    def test_csv_import_retry_skips_duplicates_isolates_tenants_and_rejects_conflict(self):
        row_a = self._csv_row('site-a481-alpha', self.measured, 185000)
        first, status = self._post_csv(self.cookie_a, [row_a])[:2]
        self.assertEqual(status, 201, first)
        self.assertEqual(first['imported'], 1)
        first_id = first['readings'][0]['id']
        self.assertEqual(first['readings'][0]['tenant_id'], self.tenant_a)

        # Identical retry: no duplicate reading or per-reading import audit.
        retry, status = self._post_csv(self.cookie_a, [row_a])[:2]
        self.assertEqual(status, 201, retry)
        self.assertEqual(retry['imported'], 0)
        self.assertEqual(retry['readings'], [])
        self.assertEqual(retry['sites'], [])
        self.assertEqual(retry['duplicates'], [{
            'row': 2, 'site_id': 'site-a481-alpha',
            'measured_at': self.measured,
            'existing_reading_id': first_id,
        }])
        self._assert_no_secret_echo(retry)
        listed = self._request(
            'GET', '/api/pilot/readings?site_id=site-a481-alpha',
            cookie=self.cookie_a)[0]
        self.assertEqual(listed['count'], 1)
        self.assertEqual(listed['items'][0]['id'], first_id)
        audits = self.service.pilot_store.list_audit(self.tenant_a, limit=500)
        self.assertEqual([row['action'] for row in audits].count(
            'reading_csv_import'), 1)
        self.assertEqual([row['action'] for row in audits].count(
            'csv_import_duplicates_skipped'), 1)
        self.assertTrue(self.service.pilot_store.verify_audit_chain()['ok'])

        # Same CSV submitted by another tenant is an independent new row.
        b_first, status = self._post_csv(self.cookie_b, [row_a])[:2]
        self.assertEqual(status, 201, b_first)
        self.assertEqual(b_first['imported'], 1)
        b_id = b_first['readings'][0]['id']
        self.assertNotEqual(b_id, first_id)
        self.assertEqual(b_first['readings'][0]['tenant_id'], self.tenant_b)
        self.assertEqual(b_first['duplicates'], [])
        b_retry, status = self._post_csv(self.cookie_b, [row_a])[:2]
        self.assertEqual(status, 201, b_retry)
        self.assertEqual(b_retry['imported'], 0)
        self.assertEqual(b_retry['duplicates'][0]['existing_reading_id'],
                         b_id)
        b_text = json.dumps(b_retry)
        self.assertNotIn(first_id, b_text)
        self.assertNotIn(self.tenant_a, b_text)
        self.assertEqual(len(self.service.pilot_store.list_readings(
            self.tenant_a)), 1)
        self.assertEqual(len(self.service.pilot_store.list_readings(
            self.tenant_b)), 1)

        # Same-file conflicting duplicate rejected atomically, fixed secret-free.
        conflict_rows = [
            self._csv_row('site-a481-conflict', self.measured, 185000),
            self._csv_row('site-a481-conflict', self.measured, 160000),
        ]
        conflict, status = self._post_csv(self.cookie_a, conflict_rows)[:2]
        self.assertEqual(status, 422, conflict)
        self.assertEqual(set(conflict),
                         {'error', 'row_errors', 'imported', 'request_id'})
        self.assertEqual(conflict['error'],
                         'CSV contains row errors; no rows imported')
        self.assertEqual(conflict['imported'], 0)
        self.assertEqual([row['row'] for row in conflict['row_errors']], [3])
        self.assertIn('duplicate site_id and measured_at in file',
                      conflict['row_errors'][0]['errors'][0])
        self._assert_no_secret_echo(
            conflict, ('site-a481-conflict', '185000', '160000'))
        self.assertEqual(len(self.service.pilot_store.list_readings(
            self.tenant_a)), 1)
        self.assertEqual(self.service.pilot_store.list_readings(
            self.tenant_a, 'site-a481-conflict'), [])

    def test_manual_reading_retry_keeps_honest_history_without_double_state(self):
        body = {
            'site_id': 'site-a481-manual',
            'measured_at': self.measured,
            'tank_capacity_l': 500000,
            'fuel_level_l': 185000,
            'burn_lph': 4200,
            'reserve_l': 50000,
        }
        first, status = self._request(
            'POST', '/api/pilot/readings', body=body, cookie=self.cookie_a)[:2]
        self.assertEqual(status, 201, first)
        second, status = self._request(
            'POST', '/api/pilot/readings', body=body, cookie=self.cookie_a)[:2]
        self.assertEqual(status, 201, second)
        first_id = first['reading']['id']
        second_id = second['reading']['id']
        # Manual history is append-only by design (no HTTP Idempotency-Key):
        # distinct history rows are stored, never two copies of one id.
        self.assertNotEqual(first_id, second_id)
        self.assertEqual({first['reading']['tenant_id'],
                          second['reading']['tenant_id']}, {self.tenant_a})
        self.assertEqual({first['reading']['source'],
                          second['reading']['source']}, {'manual'})
        listing = self._request(
            'GET', '/api/pilot/readings?site_id=site-a481-manual',
            cookie=self.cookie_a)[0]
        self.assertEqual(listing['count'], 2)
        self.assertEqual({item['id'] for item in listing['items']},
                         {first_id, second_id})
        # Runway/options use one latest snapshot, never a summed double state.
        runway = self._request(
            'GET', '/api/pilot/sites/site-a481-manual/runway',
            cookie=self.cookie_a)[0]
        self.assertEqual(runway['tenant_id'], self.tenant_a)
        self.assertEqual(runway['reading_id'], second_id)
        self.assertEqual(runway['runway']['hours_to_reserve'], 32.14)
        self.assertEqual(runway['runway']['hours_to_empty'], 44.05)
        self.assertEqual(
            runway['runway']['assumptions']['fuel_level_l'], 185000.0)
        runway_text = json.dumps(runway)
        self.assertNotIn('370000', runway_text)
        # Same payload in the second tenant creates an isolated own row.
        b_first, status = self._request(
            'POST', '/api/pilot/readings', body=body, cookie=self.cookie_b)[:2]
        self.assertEqual(status, 201, b_first)
        b_id = b_first['reading']['id']
        self.assertNotEqual(b_id, first_id)
        self.assertNotEqual(b_id, second_id)
        self.assertEqual(b_first['reading']['tenant_id'], self.tenant_b)
        b_listing = self._request(
            'GET', '/api/pilot/readings?site_id=site-a481-manual',
            cookie=self.cookie_b)[0]
        self.assertEqual([item['id'] for item in b_listing['items']], [b_id])
        self.assertNotIn(first_id, json.dumps(b_listing))
        self.assertNotIn(second_id, json.dumps(b_listing))
        denied, status, _ = self._request(
            'GET', f'/api/pilot/readings/{b_id}', cookie=self.cookie_a)
        self.assertEqual(status, 404, denied)
        self.assertEqual(denied['error'], 'Reading not found')
        self.assertNotIn(b_id, json.dumps(denied))
        self.assertEqual(len(self.service.pilot_store.list_readings(
            self.tenant_a)), 2)
        self.assertEqual(len(self.service.pilot_store.list_readings(
            self.tenant_b)), 1)

    def test_feedback_status_and_invite_revoke_repeat_do_not_double_apply(self):
        # Feedback transition changes state once; repeat is fixed 422.
        created, status = self._request(
            'POST', '/api/pilot/feedback',
            body={'category': 'bug', 'message': 'synthetic A481 feedback'},
            cookie=self.cookie_a)[:2]
        self.assertEqual(status, 201, created)
        feedback_id = created['feedback']['id']
        first, status = self._request(
            'POST', '/api/pilot/feedback/status',
            body={'feedback_id': feedback_id, 'status': 'triaged'},
            cookie=self.cookie_a)[:2]
        self.assertEqual(status, 200, first)
        updated_at = first['feedback']['updated_at']
        repeat, status = self._request(
            'POST', '/api/pilot/feedback/status',
            body={'feedback_id': feedback_id, 'status': 'triaged'},
            cookie=self.cookie_a)[:2]
        self.assertEqual(status, 422, repeat)
        self.assertEqual(repeat['error'],
                         'Invalid feedback status transition')
        self.assertEqual(repeat['errors'],
                         ['status cannot change from triaged to triaged'])
        self._assert_no_secret_echo(repeat, (feedback_id,))
        stored = self.service.feedback_store.get_feedback(
            self.tenant_a, feedback_id)
        self.assertEqual(stored['status'], 'triaged')
        self.assertEqual(stored['updated_at'], updated_at)
        self.assertEqual(self._tenant_audit_actions(self.tenant_a).count(
            'feedback_status_changed'), 1)
        # Cross-tenant same feedback id/status cannot be reached.
        denied, status = self._request(
            'POST', '/api/pilot/feedback/status',
            body={'feedback_id': feedback_id, 'status': 'actioned'},
            cookie=self.cookie_b)[:2]
        self.assertEqual(status, 404, denied)
        self.assertEqual(denied['error'], 'Feedback not found')
        self.assertNotIn(feedback_id, json.dumps(denied))

        # Same explicit invite id may exist independently in both tenants;
        # revoking twice is idempotent with no revision/event churn.
        invite_id = 'inv_' + 'a' * 24
        for tenant_key, email in ((self.alias_a, EMAIL_A),
                                  (self.alias_b, EMAIL_B)):
            self.service.pilot_invites.create_invite(
                tenant_key, role='member', invite_id=invite_id, actor=email)
        first, status = self._request(
            'POST', f'/api/pilot/invites/{invite_id}/revoke',
            body={}, cookie=self.cookie_a)[:2]
        self.assertEqual(status, 200, first)
        self.assertEqual(first['invite']['status'], 'revoked')
        revision = first['invite']['revision']
        revoked_at = first['invite']['revoked_at']
        repeat, status = self._request(
            'POST', f'/api/pilot/invites/{invite_id}/revoke',
            body={}, cookie=self.cookie_a)[:2]
        self.assertEqual(status, 200, repeat)
        self.assertEqual(repeat['invite']['status'], 'revoked')
        self.assertEqual(repeat['invite']['revision'], revision)
        self.assertEqual(repeat['invite']['revoked_at'], revoked_at)
        a_events = self.service.pilot_invites.list_events(
            self.alias_a, invite_id)
        self.assertEqual([event['action'] for event in a_events],
                         ['created', 'revoked'])
        self._assert_no_secret_echo(repeat)
        # B's same-named invite is untouched; own repeat stays once.
        b_invite = self.service.pilot_invites.get_invite(
            self.alias_b, invite_id)
        self.assertEqual(b_invite['status'], 'active')
        self.assertTrue(b_invite['is_active'])
        b_revoked, status = self._request(
            'POST', f'/api/pilot/invites/{invite_id}/revoke',
            body={}, cookie=self.cookie_b)[:2]
        self.assertEqual(status, 200, b_revoked)
        self.assertEqual(b_revoked['invite']['tenant_id'], self.tenant_b)
        self.assertEqual([event['action'] for event in
                          self.service.pilot_invites.list_events(
                              self.alias_b, invite_id)],
                         ['created', 'revoked'])
        # Foreign-only invite id remains generic 404 from tenant A.
        b_only = 'inv_' + 'b' * 24
        self.service.pilot_invites.create_invite(
            self.alias_b, role='member', invite_id=b_only, actor=EMAIL_B)
        foreign, status = self._request(
            'POST', f'/api/pilot/invites/{b_only}/revoke',
            body={}, cookie=self.cookie_a)[:2]
        self.assertEqual(status, 404, foreign)
        self.assertEqual(foreign['error'], 'Invite not found')
        self.assertNotIn(b_only, json.dumps(foreign))
        self.assertEqual(self.service.pilot_invites.get_invite(
            self.alias_b, b_only)['status'], 'active')

    def test_password_reset_consume_replay_is_single_use_and_secret_free(self):
        requested, status = self._request(
            'POST', '/api/pilot/password-resets',
            body={'account_label': 'Synthetic A481 Reset Account'},
            cookie=self.cookie_a)[:2]
        self.assertEqual(status, 201, requested)
        token = requested['reset_token']
        self.assertTrue(token)
        consumed, status = self._request(
            'POST', '/api/pilot/password-resets/consume',
            body={'reset_token': token}, cookie=self.cookie_a)[:2]
        self.assertEqual(status, 200, consumed)
        self.assertEqual(consumed['reset']['tenant_id'], self.tenant_a)
        # Same token replay is refused generically; no token echo or state move.
        replay, status = self._request(
            'POST', '/api/pilot/password-resets/consume',
            body={'reset_token': token}, cookie=self.cookie_a)[:2]
        self.assertEqual(status, 401, replay)
        self.assertEqual(replay['error'], 'Invalid or expired reset token')
        self._assert_no_secret_echo(replay, (token,))
        # Cross-tenant attempt on a fresh A token fails and leaves it usable.
        requested2, status = self._request(
            'POST', '/api/pilot/password-resets',
            body={'account_label': 'Synthetic A481 Reset Account Two'},
            cookie=self.cookie_a)[:2]
        self.assertEqual(status, 201, requested2)
        token2 = requested2['reset_token']
        denied, status = self._request(
            'POST', '/api/pilot/password-resets/consume',
            body={'reset_token': token2}, cookie=self.cookie_b)[:2]
        self.assertEqual(status, 401, denied)
        self.assertEqual(denied['error'], 'Invalid or expired reset token')
        self._assert_no_secret_echo(denied, (token2,))
        self.assertEqual(
            self.service.pilot_password_resets.verify_reset(
                token2)['tenant_id'], self.alias_a)
        own2, status = self._request(
            'POST', '/api/pilot/password-resets/consume',
            body={'reset_token': token2}, cookie=self.cookie_a)[:2]
        self.assertEqual(status, 200, own2)
        self.assertEqual(own2['reset']['tenant_id'], self.tenant_a)
        replay2, status = self._request(
            'POST', '/api/pilot/password-resets/consume',
            body={'reset_token': token2}, cookie=self.cookie_a)[:2]
        self.assertEqual(status, 401, replay2)

    def test_keyed_delivery_confirmation_replay_conflict_and_tenant_isolation(self):
        window_start = (self.now + timedelta(hours=1)).isoformat()
        window_end = (self.now + timedelta(hours=2)).isoformat()
        delivery_id = 'dlv_a481_alpha'
        scheduled, status = self.service.pilot_schedule_delivery(
            self.principal_a, site_id='site-a481-key',
            scheduled_window_start=window_start,
            scheduled_window_end=window_end, expected_litres=120000,
            tolerance_litres=500, delivery_id=delivery_id)
        self.assertEqual(status, 201, scheduled)
        confirmed, status = self.service.pilot_confirm_delivery(
            self.principal_a, delivery_id, confirmed_litres=120000,
            idempotency_key='delivery-key-a481')
        self.assertEqual(status, 200, confirmed)
        self.assertIs(confirmed['changed'], True)
        self.assertIsNotNone(confirmed['audit'])
        self.assertEqual(confirmed['delivery']['status'], 'confirmed')
        first_audit = self.service.pilot_list_delivery_audit(
            self.principal_a)[0]
        self.assertEqual(first_audit['count'], 2)
        first_delivery = confirmed['delivery']

        # Identical keyed retry: no state, timestamp, audit or tenant-audit churn.
        replay, status = self.service.pilot_confirm_delivery(
            self.principal_a, delivery_id, confirmed_litres=120000,
            idempotency_key='delivery-key-a481')
        self.assertEqual(status, 200, replay)
        self.assertIs(replay['changed'], False)
        self.assertIsNone(replay['audit'])
        self.assertEqual(replay['delivery'], first_delivery)
        self.assertEqual(self.service.pilot_list_delivery_audit(
            self.principal_a)[0], first_audit)
        self.assertEqual(self._tenant_audit_actions(self.tenant_a).count(
            'delivery_confirmed'), 1)
        self._assert_no_secret_echo(replay)

        # Conflicting key/litres on confirmed delivery: fixed 409, no mutation.
        conflict_key, status = self.service.pilot_confirm_delivery(
            self.principal_a, delivery_id, confirmed_litres=120000,
            idempotency_key='delivery-key-other')
        self.assertEqual(status, 409, conflict_key)
        self.assertEqual(conflict_key['error'],
                         'Delivery is already confirmed with a different '
                         'confirmation key')
        conflict_litres, status = self.service.pilot_confirm_delivery(
            self.principal_a, delivery_id, confirmed_litres=119999,
            idempotency_key='delivery-key-a481')
        self.assertEqual(status, 409, conflict_litres)
        self.assertEqual(conflict_litres['error'],
                         'Delivery is already confirmed with different litres')
        self._assert_no_secret_echo(conflict_key)
        self._assert_no_secret_echo(conflict_litres)
        self.assertEqual(self.service.pilot_get_delivery(
            self.principal_a, delivery_id)[0], first_delivery)
        self.assertEqual(self.service.pilot_list_delivery_audit(
            self.principal_a)[0], first_audit)

        # Same key reused on a second A delivery conflicts without mutation.
        second_id = 'dlv_a481_beta'
        scheduled2, status = self.service.pilot_schedule_delivery(
            self.principal_a, site_id='site-a481-key',
            scheduled_window_start=window_start,
            scheduled_window_end=window_end, expected_litres=80000,
            delivery_id=second_id)
        self.assertEqual(status, 201, scheduled2)
        reused, status = self.service.pilot_confirm_delivery(
            self.principal_a, second_id, confirmed_litres=80000,
            idempotency_key='delivery-key-a481')
        self.assertEqual(status, 409, reused)
        self.assertEqual(reused['error'], 'Confirmation key already used')
        self.assertEqual(self.service.pilot_get_delivery(
            self.principal_a, second_id)[0]['status'], 'pending')

        # Cross-tenant same delivery id and key are independently scoped.
        b_scheduled, status = self.service.pilot_schedule_delivery(
            self.principal_b, site_id='site-a481-key',
            scheduled_window_start=window_start,
            scheduled_window_end=window_end, expected_litres=90000,
            tolerance_litres=100, delivery_id=delivery_id)
        self.assertEqual(status, 201, b_scheduled)
        b_confirmed, status = self.service.pilot_confirm_delivery(
            self.principal_b, delivery_id, confirmed_litres=90000,
            idempotency_key='delivery-key-a481')
        self.assertEqual(status, 200, b_confirmed)
        self.assertIs(b_confirmed['changed'], True)
        self.assertEqual(b_confirmed['delivery']['tenant_id'], self.tenant_b)
        self.assertEqual(b_confirmed['delivery']['confirmed_litres'], 90000.0)
        self.assertEqual(self.service.pilot_get_delivery(
            self.principal_a, delivery_id)[0], first_delivery)
        self.assertEqual(self.service.pilot_list_delivery_audit(
            self.principal_b)[0]['count'], 2)
        self.assertTrue(self.service.auth.verify_audit_chain()['ok'])

    def test_keyed_billing_and_cost_centre_replay_conflict_and_tenant_isolation(self):
        occurred = self.measured
        first, status = self.service.pilot_record_billing_charge(
            self.principal_a, 'bill-key-a481', 'api_calls', 10, 1234,
            'AUD', occurred_at=occurred)
        self.assertEqual(status, 201, first)
        self.assertIs(first['recorded'], True)
        self.assertIs(first['idempotent_replay'], False)
        entry_id = first['entry_id']
        replay, status = self.service.pilot_record_billing_charge(
            self.principal_a, 'bill-key-a481', 'api_calls', 10, 1234,
            'AUD', occurred_at=occurred)
        self.assertEqual(status, 200, replay)
        self.assertEqual(replay['entry_id'], entry_id)
        self.assertIs(replay['recorded'], False)
        self.assertIs(replay['idempotent_replay'], True)
        self.assertEqual(len(self.service.billing_ledger.list_entries(
            self.tenant_a)), 1)
        self.assertEqual(self._tenant_audit_actions(self.tenant_a).count(
            'billing_charge_recorded'), 1)
        conflict, status = self.service.pilot_record_billing_charge(
            self.principal_a, 'bill-key-a481', 'api_calls', 10, 1235,
            'AUD', occurred_at=occurred)
        self.assertEqual(status, 409, conflict)
        self.assertEqual(conflict['error'],
                         'Idempotency key conflicts with existing entry')
        self._assert_no_secret_echo(conflict)
        self._assert_no_secret_echo(replay)
        self.assertEqual(self.service.pilot_get_billing_entry(
            self.principal_a, entry_id)[0]['amount_minor'], 1234)
        # Same key/payload in tenant B is independent; A remains one entry.
        b_first, status = self.service.pilot_record_billing_charge(
            self.principal_b, 'bill-key-a481', 'documents', 5, 999,
            'USD', occurred_at=occurred)
        self.assertEqual(status, 201, b_first)
        self.assertIs(b_first['recorded'], True)
        self.assertEqual(b_first['tenant_id'], self.tenant_b)
        self.assertNotEqual(b_first['entry_id'], entry_id)
        self.assertEqual(len(self.service.billing_ledger.list_entries(
            self.tenant_a)), 1)
        self.assertEqual(len(self.service.billing_ledger.list_entries(
            self.tenant_b)), 1)

        # Keyed cost-centre spend: identical replay and fixed conflict.
        centre, status = self.service.pilot_cost_centres_create_cost_centre(
            self.principal_a, label='maintenance_alpha',
            site_label='site-a481-key', currency_code='AUD',
            monthly_cap_minor=100000)
        self.assertEqual(status, 201, centre)
        centre_id = centre['cost_centre_id']
        posted, status = self.service.pilot_cost_centres_post_spend(
            self.principal_a, centre_id, idempotency_key='cc-key-a481',
            period_key='2026-12', amount_minor=2500)
        self.assertEqual(status, 201, posted)
        self.assertIs(posted['posted'], True)
        self.assertIs(posted['idempotent_replay'], False)
        posting_id = posted['posting_id']
        posted_replay, status = self.service.pilot_cost_centres_post_spend(
            self.principal_a, centre_id, idempotency_key='cc-key-a481',
            period_key='2026-12', amount_minor=2500)
        self.assertEqual(status, 200, posted_replay)
        self.assertEqual(posted_replay['posting_id'], posting_id)
        self.assertIs(posted_replay['posted'], False)
        self.assertIs(posted_replay['idempotent_replay'], True)
        self.assertEqual(len(self.service.cost_centres.list_postings(
            self.tenant_a, centre_id)['items']), 1)
        self.assertEqual(self.service.cost_centres.list_events(
            self.tenant_a)['count'], 2)
        cc_conflict, status = self.service.pilot_cost_centres_post_spend(
            self.principal_a, centre_id, idempotency_key='cc-key-a481',
            period_key='2026-12', amount_minor=2600)
        self.assertEqual(status, 409, cc_conflict)
        self.assertEqual(
            cc_conflict['error'],
            'Idempotency key conflicts with existing spend posting')
        self._assert_no_secret_echo(cc_conflict)
        self._assert_no_secret_echo(posted_replay)
        # Same key in tenant B is independently scoped.
        b_centre, status = self.service.pilot_cost_centres_create_cost_centre(
            self.principal_b, label='maintenance_alpha',
            site_label='site-a481-key', currency_code='AUD',
            monthly_cap_minor=100000)
        self.assertEqual(status, 201, b_centre)
        b_posted, status = self.service.pilot_cost_centres_post_spend(
            self.principal_b, b_centre['cost_centre_id'],
            idempotency_key='cc-key-a481', period_key='2026-12',
            amount_minor=2500)
        self.assertEqual(status, 201, b_posted)
        self.assertIs(b_posted['posted'], True)
        self.assertEqual(b_posted['tenant_id'], self.tenant_b)
        self.assertNotEqual(b_posted['posting_id'], posting_id)
        self.assertEqual(len(self.service.cost_centres.list_postings(
            self.tenant_a, centre_id)['items']), 1)
        self.assertEqual(len(self.service.cost_centres.list_postings(
            self.tenant_b, b_centre['cost_centre_id'])['items']), 1)
        self.assertTrue(self.service.auth.verify_audit_chain()['ok'])


if __name__ == '__main__':
    unittest.main()
