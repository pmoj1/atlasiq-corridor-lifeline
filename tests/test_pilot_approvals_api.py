"""HTTP tests for the pilot approval workflow routes (Phase 1 backend).

Synthetic fixtures on loopback HTTP only; no real customers, dispatch,
lodgement, payment, email or provider calls. Covers
``GET /api/pilot/approvals`` (pending by default, card-enriched),
``POST /api/pilot/approvals`` (admin-only synthetic demo case producer,
idempotent while pending) and
``POST /api/pilot/approvals/{approval_id}/decide`` (human decision on one
of the three gates spend/dispatch/lodgement; never auto-approved).

Tenant and actor identity come from the pilot session cookie only; CSRF
(``X-AtlasIQ-Token``) and same-Origin checks mirror the existing pilot
POST routes.
"""
from http.server import ThreadingHTTPServer
import itertools
import json
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline.mining_server import (
    MiningService, pilot_route_allowed_methods, route_for_log)

TOKEN = 'synthetic-approvals-access-token-0123456789'
PASSWORD = 'synthetic-approvals-password-1'
_counter = itertools.count(1)


class PilotApprovalsApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='approvals-api-')
        cls.service = MiningService(cls.tmp.name, TOKEN, auth_iterations=1000)
        cls.server = ThreadingHTTPServer(
            ('127.0.0.1', 0), cls.service.handler())
        cls.thread = threading.Thread(
            target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f'http://127.0.0.1:{cls.server.server_port}'

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=10)
        cls.service.close()
        cls.tmp.cleanup()

    @classmethod
    def request(cls, path, *, cookie='', method='GET', body=None,
                origin=True, csrf=True):
        headers = {}
        if origin is not False:
            headers['Origin'] = cls.base if origin is True else origin
        if csrf is not False:
            headers['X-AtlasIQ-Token'] = (
                cls.service.csrf if csrf is True else csrf)
        if cookie:
            headers['Cookie'] = cookie
        data = None
        if body is not None:
            data = json.dumps(body).encode('utf-8')
            headers['Content-Type'] = 'application/json'
        request = Request(cls.base + path, data=data, headers=headers,
                          method=method)
        try:
            response = urlopen(request, timeout=10)
        except HTTPError as exc:
            response = exc
        raw = response.read()
        payload = (json.loads(raw)
                   if 'json' in (response.headers.get('Content-Type') or '')
                   and raw else raw)
        return response.status, payload, response.headers

    def make_tenant(self):
        """Fresh tenant with an admin and a member; returns their cookies."""
        n = next(_counter)
        tenant_id = self.service.auth.create_tenant(
            f'Synthetic Approvals Tenant {n}')
        cookies = {}
        for role in ('admin', 'member'):
            email = f'synthetic.approvals.{n}.{role}@example.invalid'
            self.service.auth.create_user(tenant_id, email, PASSWORD, role)
            status, payload, headers = self.request(
                '/api/pilot/login', method='POST',
                body={'email': email, 'password': PASSWORD})
            self.assertEqual(status, 200, payload)
            cookies[role] = headers['Set-Cookie'].split(';', 1)[0]
            cookies[role + '_email'] = email
        return tenant_id, cookies

    def seed(self, cookie):
        status, payload, _ = self.request(
            '/api/pilot/approvals', method='POST', body={}, cookie=cookie)
        self.assertIn(status, (200, 201), payload)
        return status, payload

    def pending_by_gate(self, cookie):
        status, payload, _ = self.request(
            '/api/pilot/approvals', cookie=cookie)
        self.assertEqual(status, 200, payload)
        return payload, {item['approval']['gate']: item
                         for item in payload['items']}

    def decide(self, cookie, approval_id, body):
        return self.request(
            f'/api/pilot/approvals/{approval_id}/decide',
            method='POST', body=body, cookie=cookie)

    # -- routing metadata -------------------------------------------------
    def test_route_templates_and_allowed_methods(self):
        self.assertEqual(route_for_log('/api/pilot/approvals'),
                         '/api/pilot/approvals')
        self.assertEqual(
            route_for_log('/api/pilot/approvals/apr_abc/decide'),
            '/api/pilot/approvals/{approval_id}/decide')
        self.assertEqual(pilot_route_allowed_methods('/api/pilot/approvals'),
                         ('GET', 'POST'))
        self.assertEqual(
            pilot_route_allowed_methods(
                '/api/pilot/approvals/apr_abc/decide'), ('POST',))

    # -- auth / CSRF -------------------------------------------------------
    def test_unauthenticated_and_csrf_guards(self):
        _tenant, cookies = self.make_tenant()
        status, _payload, _ = self.request('/api/pilot/approvals')
        self.assertEqual(status, 401)
        status, _payload, _ = self.request(
            '/api/pilot/approvals', method='POST', body={})
        self.assertEqual(status, 401)
        # Missing CSRF token and foreign Origin both fail closed on POST.
        status, _payload, _ = self.request(
            '/api/pilot/approvals', method='POST', body={},
            cookie=cookies['admin'], csrf=False)
        self.assertEqual(status, 403)
        status, _payload, _ = self.request(
            '/api/pilot/approvals', method='POST', body={},
            cookie=cookies['admin'], origin='https://evil.example.invalid')
        self.assertEqual(status, 403)
        # Forged session cookie is not a principal.
        status, _payload, _ = self.request(
            '/api/pilot/approvals',
            cookie='atlasiq_pilot_session=' + 'x' * 43)
        self.assertEqual(status, 401)

    # -- seed producer + list ---------------------------------------------
    def test_seed_creates_three_pending_gates_and_list_returns_cards(self):
        tenant_id, cookies = self.make_tenant()
        # Empty before seeding; pending is the default filter.
        payload, by_gate = self.pending_by_gate(cookies['admin'])
        self.assertEqual(payload['count'], 0)
        self.assertEqual(payload['status'], 'pending')
        self.assertEqual(payload['gates'],
                         ['spend', 'dispatch', 'lodgement'])
        self.assertFalse(payload['auto_approval_enabled'])
        self.assertTrue(payload['human_decision_required'])

        status, seeded = self.seed(cookies['admin'])
        self.assertEqual(status, 201, seeded)
        self.assertTrue(seeded['created'])
        self.assertTrue(seeded['synthetic'])
        self.assertEqual(seeded['count'], 3)
        self.assertEqual(seeded['case']['tenant_id'], tenant_id)
        self.assertEqual(seeded['case']['status'], 'awaiting_approval')

        payload, by_gate = self.pending_by_gate(cookies['admin'])
        self.assertEqual(payload['tenant_id'], tenant_id)
        self.assertEqual(payload['count'], 3)
        self.assertEqual(set(by_gate), {'spend', 'dispatch', 'lodgement'})
        spend = by_gate['spend']
        self.assertEqual(spend['gate_label'], 'SPEND')
        self.assertEqual(spend['approval']['amount_cents'], 1850000)
        self.assertEqual(spend['approval']['currency'], 'AUD')
        self.assertEqual(spend['approval']['status'], 'pending')
        self.assertEqual(spend['approval']['requested_by'], 'decision-agent')
        self.assertEqual(spend['approval']['approver_user_id'],
                         cookies['admin_email'])
        self.assertTrue(spend['approval']['human_decision_required'])
        self.assertFalse(spend['approval']['auto_approved'])
        self.assertEqual(spend['selected_move']['move_id'],
                         'hold-and-reroute')
        self.assertEqual(len(spend['alternatives']), 1)
        self.assertEqual(spend['legality'], 'conditional')
        self.assertFalse(spend['is_stale'])
        self.assertFalse(spend['honesty']['calibrated_probability'])
        self.assertEqual(by_gate['dispatch']['gate_label'], 'DISPATCH')
        self.assertEqual(by_gate['lodgement']['gate_label'], 'LODGE')

        # Gate filter narrows to one card.
        status, payload, _ = self.request(
            '/api/pilot/approvals?gate=dispatch', cookie=cookies['admin'])
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload['count'], 1)
        self.assertEqual(payload['items'][0]['approval']['gate'], 'dispatch')
        # Bad filters are 422, never echoed.
        for query in ('status=bogus', 'gate=bogus', 'limit=0', 'limit=x'):
            status, _payload, _ = self.request(
                f'/api/pilot/approvals?{query}', cookie=cookies['admin'])
            self.assertEqual(status, 422, query)

    def test_seed_is_idempotent_while_pending_and_admin_only(self):
        _tenant, cookies = self.make_tenant()
        # Members cannot seed (which grants gate capabilities).
        status, _payload, _ = self.request(
            '/api/pilot/approvals', method='POST', body={},
            cookie=cookies['member'])
        self.assertEqual(status, 403)
        # Unsupported seed fields are rejected, including tenant confusion.
        status, _payload, _ = self.request(
            '/api/pilot/approvals', method='POST',
            body={'tenant_id': 'ten_other'}, cookie=cookies['admin'])
        self.assertEqual(status, 422)

        _status, first = self.seed(cookies['admin'])
        first_ids = {item['approval']['approval_id']
                     for item in first['items']}
        status, second = self.seed(cookies['admin'])
        self.assertEqual(status, 200, second)
        self.assertFalse(second['created'])
        self.assertEqual({item['approval']['approval_id']
                          for item in second['items']}, first_ids)
        _payload, by_gate = self.pending_by_gate(cookies['admin'])
        self.assertEqual(len(by_gate), 3)

    # -- decide -------------------------------------------------------------
    def test_decide_approve_and_reject_each_gate(self):
        _tenant, cookies = self.make_tenant()
        self.seed(cookies['admin'])
        _payload, by_gate = self.pending_by_gate(cookies['admin'])

        status, payload, _ = self.decide(
            cookies['admin'], by_gate['spend']['approval']['approval_id'],
            {'decision': 'approved', 'reason': 'Within modelled budget'})
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload['approval']['status'], 'approved')
        self.assertEqual(payload['approval']['decided_by'],
                         cookies['admin_email'])
        self.assertFalse(payload['auto_approved'])
        self.assertEqual(payload['external_calls'], 0)

        # Rejection requires a reason (engine rule surfaces as 422).
        dispatch_id = by_gate['dispatch']['approval']['approval_id']
        status, payload, _ = self.decide(
            cookies['admin'], dispatch_id, {'decision': 'rejected'})
        self.assertEqual(status, 422, payload)
        status, payload, _ = self.decide(
            cookies['admin'], dispatch_id,
            {'decision': 'rejected', 'reason': 'Escort unavailable'})
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload['approval']['status'], 'rejected')

        # A decided approval cannot be decided again; nothing auto-approves.
        status, payload, _ = self.decide(
            cookies['admin'], dispatch_id, {'decision': 'approved'})
        self.assertEqual(status, 409, payload)
        self.assertEqual(payload['code'], 'workflow_state_error')

        # Only lodgement remains pending; decided ones list by status.
        _payload, by_gate = self.pending_by_gate(cookies['admin'])
        self.assertEqual(set(by_gate), {'lodgement'})
        status, payload, _ = self.request(
            '/api/pilot/approvals?status=approved', cookie=cookies['admin'])
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload['count'], 1)
        self.assertEqual(payload['items'][0]['approval']['gate'], 'spend')

    def test_decide_validation_and_unknown_fields(self):
        _tenant, cookies = self.make_tenant()
        self.seed(cookies['admin'])
        _payload, by_gate = self.pending_by_gate(cookies['admin'])
        approval_id = by_gate['spend']['approval']['approval_id']
        for body in ({}, {'decision': 'maybe'},
                     {'decision': 'approved', 'tenant_id': 'ten_other'},
                     {'decision': 'approved', 'actor': 'someone-else'}):
            status, _payload, _ = self.decide(
                cookies['admin'], approval_id, body)
            self.assertIn(status, (400, 422), body)
        # Malformed id is a validation error; well-formed unknown id is 404.
        status, _payload, _ = self.decide(
            cookies['admin'], 'not-an-approval', {'decision': 'approved'})
        self.assertEqual(status, 422)
        status, payload, _ = self.decide(
            cookies['admin'], 'apr_' + '0' * 24, {'decision': 'approved'})
        self.assertEqual(status, 404, payload)
        # Still pending after every failed attempt.
        _payload, by_gate = self.pending_by_gate(cookies['admin'])
        self.assertEqual(len(by_gate), 3)

    def test_member_without_grant_cannot_decide(self):
        _tenant, cookies = self.make_tenant()
        self.seed(cookies['admin'])
        _payload, by_gate = self.pending_by_gate(cookies['member'])
        self.assertEqual(len(by_gate), 3)  # tenant members may view
        status, payload, _ = self.decide(
            cookies['member'], by_gate['spend']['approval']['approval_id'],
            {'decision': 'approved'})
        self.assertEqual(status, 403, payload)

    def test_cross_tenant_isolation(self):
        _tenant_a, cookies_a = self.make_tenant()
        _tenant_b, cookies_b = self.make_tenant()
        self.seed(cookies_a['admin'])
        _payload, by_gate_a = self.pending_by_gate(cookies_a['admin'])
        approval_id = by_gate_a['spend']['approval']['approval_id']

        # Tenant B sees none of tenant A's approvals, even naming the tenant.
        payload_b, by_gate_b = self.pending_by_gate(cookies_b['admin'])
        self.assertEqual(payload_b['count'], 0)
        self.assertEqual(by_gate_b, {})
        status, payload, _ = self.request(
            f'/api/pilot/approvals?tenant_id={_tenant_a}',
            cookie=cookies_b['admin'])
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload['count'], 0)
        # And cannot decide tenant A's approval (404, no existence oracle).
        status, _payload, _ = self.decide(
            cookies_b['admin'], approval_id, {'decision': 'approved'})
        self.assertEqual(status, 404)
        # Tenant A's approval is untouched.
        _payload, by_gate_a = self.pending_by_gate(cookies_a['admin'])
        self.assertEqual(len(by_gate_a), 3)


if __name__ == '__main__':
    unittest.main()
