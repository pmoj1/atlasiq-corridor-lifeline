"""A344 focused synthetic tests: live pilot API wiring round 4.

Loopback HTTP auth + service calls + disposable temp SQLite only; no real
credentials, customer data, network/provider calls, sending or frontend edits.
Proves authenticated own-tenant service wiring for:
- A332 onboarding progress (admin writes, member reads, dependency/status
  transitions, dry/audit records, tenant isolation, no reminders/email);
- A333 integration health (admin endpoint/check registration, deterministic
  evaluated stale/degraded/down status, escalation summary, tenant isolation,
  credential/secret URL refusal, no external checks);
- A334 data residency (admin policy set/update/history, example-only allowlist
  labels with no invented customer commitment, compliance checks, tenant
  isolation);
- A335 consent registry (admin document registration, member acknowledgement,
  superseded-version detection, withdrawal, immutable records, tenant isolation);
- A337 quota policy (admin set/update/history, read-only check using supplied
  usage counts, allowed/near_limit/exceeded boundaries, zero limit, tenant
  isolation, legacy gate behavior unchanged);
- A338 notification preferences (self-only set/get/evaluate from authenticated
  principal, admin list, deterministic quiet-hours/severity/channel decisions,
  no sending, tenant isolation);
- shared existing private pilot.sqlite3 storage (0600, no new database files),
  legacy default route contracts unchanged, new HTTP workflow routes blocked by
  the pinned route-inventory/OpenAPI/CLI contract (404 no secret logs).
"""
from contextlib import redirect_stderr
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from http.server import ThreadingHTTPServer

from corridor_lifeline.mining_server import MiningService
from corridor_lifeline.tenant_auth import AuthError

TOKEN = 'a344-token-synthetic-do-not-leak-0001'
PASSWORD_A = 'synthetic-A344-password-alpha-9f3a'
PASSWORD_M = 'synthetic-A344-password-member-5d2e'
PASSWORD_B = 'synthetic-A344-password-beta-8e2b'
EMAIL_A = 'synthetic-a344-alpha@example.invalid'
EMAIL_M = 'synthetic-a344-member@example.invalid'
EMAIL_B = 'synthetic-a344-beta@example.invalid'
SECRET_MARKER = 'SYNTHETIC_A344_SECRET_MARKER_DO_NOT_ECHO'
FIXED_HEALTH_NOW = datetime(2026, 1, 1, 0, 5, tzinfo=timezone.utc)
FIXED_HEALTH_CHECK = '2026-01-01T00:00:00+00:00'
QUIET_TIME = datetime(2026, 1, 1, 23, 0, tzinfo=timezone.utc)
DAY_TIME = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)


class PilotIntegrationA344Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = MiningService(self.tmp.name, TOKEN, auth_iterations=1000)
        self.service.pilot_usage_limits = {
            'api_calls': None, 'documents': None, 'exports': None}
        self.server = ThreadingHTTPServer(
            ('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.tenant_a = self.service.auth.create_tenant('Synthetic A344 Alpha')
        self.tenant_b = self.service.auth.create_tenant('Synthetic A344 Beta')
        self.service.auth.create_user(
            self.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        self.service.auth.create_user(
            self.tenant_a, EMAIL_M, PASSWORD_M, 'member')
        self.service.auth.create_user(
            self.tenant_b, EMAIL_B, PASSWORD_B, 'admin')
        self.secret_markers = [
            TOKEN, PASSWORD_A, PASSWORD_M, PASSWORD_B,
            self.service.csrf, self.tmp.name, SECRET_MARKER,
        ]
        self.logins = {}

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.service.close()
        self.tmp.cleanup()

    def request(self, method, path, *, body=None, cookie=None, raw=None):
        headers = {
            'Host': self.base.split('//', 1)[1],
            'Origin': self.base,
            'X-AtlasIQ-Token': self.service.csrf,
        }
        if cookie:
            headers['Cookie'] = cookie
        data = raw
        if raw is not None:
            headers['Content-Type'] = 'application/json'
        elif body is not None:
            data = json.dumps(body).encode('utf-8')
            headers['Content-Type'] = 'application/json'
        elif method in ('POST', 'DELETE'):
            data = b''
        req = Request(self.base + path, data=data, headers=headers,
                      method=method)
        try:
            response = urlopen(req, timeout=10)
        except HTTPError as exc:
            response = exc
        raw_response = response.read()
        ctype = response.headers.get('Content-Type') or ''
        if 'json' in ctype and raw_response:
            payload = json.loads(raw_response.decode('utf-8'))
        else:
            payload = raw_response
        return response.status, payload, response.headers, raw_response

    def login(self, email, password):
        key = (email, password)
        if key in self.logins:
            return self.logins[key]
        status, payload, headers, raw = self.request(
            'POST', '/api/pilot/login',
            body={'email': email, 'password': password}, cookie='')
        self.assertEqual(status, 200, payload)
        cookie = headers['Set-Cookie'].split(';', 1)[0]
        token = cookie.split('=', 1)[1]
        self.secret_markers.extend([cookie, token])
        principal = payload['principal']
        self.logins[key] = (principal, cookie)
        return principal, cookie

    def assert_no_secret_text(self, value, *, extras=()):
        text = value if isinstance(value, str) else json.dumps(
            value, sort_keys=True, default=str)
        for secret in self.secret_markers + list(extras):
            if secret:
                self.assertNotIn(str(secret), text)
        for marker in ('Traceback', 'File "', 'OperationalError'):
            self.assertNotIn(marker, text)

    def principals(self):
        admin_a, cookie_a = self.login(EMAIL_A, PASSWORD_A)
        member_a, cookie_m = self.login(EMAIL_M, PASSWORD_M)
        admin_b, cookie_b = self.login(EMAIL_B, PASSWORD_B)
        return (admin_a, cookie_a, member_a, cookie_m, admin_b, cookie_b)


class OnboardingProgressWiringTests(PilotIntegrationA344Case):
    def test_onboarding_progress_roles_transitions_audit_and_isolation(self):
        admin_a, cookie_a, member_a, cookie_m, admin_b, cookie_b = (
            self.principals())
        steps = [
            {'key': 'kickoff', 'label': 'Synthetic onboarding kickoff',
             'position': 0},
            {'key': 'data_review', 'label': 'Synthetic data review',
             'position': 1, 'depends_on': ['kickoff']},
        ]
        with self.assertRaises(AuthError):
            self.service.pilot_create_onboarding_checklist(member_a, steps)
        checklist, code = self.service.pilot_create_onboarding_checklist(
            admin_a, steps)
        self.assertEqual(code, 201, checklist)
        self.assertEqual(
            (checklist['tenant_id'], checklist['total_steps'],
             checklist['completion_percentage'], checklist['is_complete']),
            (self.tenant_a, 2, 0.0, False))
        self.assertEqual([item['step_key'] for item in checklist['steps']],
                         ['kickoff', 'data_review'])
        self.assert_no_secret_text(checklist)
        mirror = self.service.tenant_audit.query(
            self.tenant_a, action='onboarding_checklist_created')
        self.assertEqual(len(mirror), 1)
        self.assert_no_secret_text(mirror)
        duplicate, code = self.service.pilot_create_onboarding_checklist(
            admin_a, steps)
        self.assertEqual(code, 409, duplicate)
        self.assertEqual(duplicate['error'],
                         'Onboarding checklist already exists for tenant')

        # Member can read own-tenant checklist/step, cannot mutate.
        viewed, code = self.service.pilot_get_onboarding_checklist(member_a)
        self.assertEqual(
            (code, viewed['tenant_id'], viewed['total_steps'],
             viewed['completion_percentage'],
             [item['step_key'] for item in viewed['steps']]),
            (200, checklist['tenant_id'], checklist['total_steps'],
             checklist['completion_percentage'],
             [item['step_key'] for item in checklist['steps']]))
        step, code = self.service.pilot_get_onboarding_step(
            member_a, 'kickoff')
        self.assertEqual((code, step['tenant_id'], step['status']),
                         (200, self.tenant_a, 'pending'))
        with self.assertRaises(AuthError):
            self.service.pilot_update_onboarding_step(
                member_a, 'kickoff', 'in_progress')
        with self.assertRaises(AuthError):
            self.service.pilot_add_onboarding_step(
                member_a, 'extra', label='Synthetic extra')

        # Admin transitions enforce dependencies/terminal states.
        updated, code = self.service.pilot_update_onboarding_step(
            admin_a, 'kickoff', 'in_progress')
        self.assertEqual(code, 200, updated)
        self.assertIs(updated['changed'], True)
        self.assertIsNotNone(updated['audit'])
        self.assertEqual(updated['step']['status'], 'in_progress')
        updated, code = self.service.pilot_update_onboarding_step(
            admin_a, 'kickoff', 'done')
        self.assertEqual(code, 200, updated)
        checklist, code = self.service.pilot_get_onboarding_checklist(admin_a)
        self.assertEqual(
            (code, checklist['completion_percentage'],
             checklist['is_complete']),
            (200, 50.0, False))
        updated, code = self.service.pilot_update_onboarding_step(
            admin_a, 'data_review', 'in_progress')
        self.assertEqual(code, 200, updated)
        updated, code = self.service.pilot_update_onboarding_step(
            admin_a, 'data_review', 'done')
        self.assertEqual(code, 200, updated)
        checklist, code = self.service.pilot_get_onboarding_checklist(
            member_a)
        self.assertEqual(
            (code, checklist['completion_percentage'],
             checklist['is_complete']), (200, 100.0, True))
        terminal, code = self.service.pilot_update_onboarding_step(
            admin_a, 'data_review', 'in_progress')
        self.assertEqual(code, 409, terminal)
        self.assertIn('Invalid step status transition', terminal['error'])
        conflict, code = self.service.pilot_add_onboarding_step(
            admin_a, 'kickoff', label='duplicate')
        self.assertEqual(code, 409, conflict)
        dependency, code = self.service.pilot_add_onboarding_step(
            admin_a, 'dependent', label='Synthetic dependent',
            depends_on=['missing_step'])
        self.assertEqual(code, 409, dependency)
        self.assertIn('Unknown dependency', dependency['error'])
        added, code = self.service.pilot_add_onboarding_step(
            admin_a, 'review', label='Synthetic review step',
            depends_on=['kickoff'])
        self.assertEqual(code, 201, added)
        self.assertEqual((added['tenant_id'], added['step_key']),
                         (self.tenant_a, 'review'))

        # Secret-like labels/reasons are fixed 422 without echoing the marker.
        output = io.StringIO()
        with redirect_stderr(output):
            bad, code = self.service.pilot_add_onboarding_step(
                admin_a, 'badlabel',
                label='password=' + SECRET_MARKER)
            self.assertEqual(code, 422)
            self.assertNotIn(SECRET_MARKER, json.dumps(bad))
            bad, code = self.service.pilot_update_onboarding_step(
                admin_a, 'review', 'blocked',
                reason='Bearer ' + SECRET_MARKER)
            self.assertEqual(code, 422)
            self.assertNotIn(SECRET_MARKER, json.dumps(bad))
        self.assert_no_secret_text(output.getvalue())
        unchanged, code = self.service.pilot_get_onboarding_step(
            admin_a, 'review')
        self.assertEqual((code, unchanged['status']), (200, 'pending'))

        audit, code = self.service.pilot_list_onboarding_audit(admin_a)
        self.assertEqual(code, 200, audit)
        self.assertGreater(audit['count'], 0)
        self.assertTrue(all(item['tenant_id'] == self.tenant_a
                            for item in audit['items']))
        self.assert_no_secret_text(audit)

        # Tenant B has isolated checklist/audit and foreign step gets 404.
        b_checklist, code = self.service.pilot_get_onboarding_checklist(admin_b)
        self.assertEqual((code, b_checklist['tenant_id'],
                          b_checklist['total_steps'], b_checklist['steps']),
                         (200, self.tenant_b, 0, []))
        missing, code = self.service.pilot_get_onboarding_step(
            admin_b, 'kickoff')
        self.assertEqual((code, missing['error']),
                         (404, 'Onboarding step not found'))
        b_update, code = self.service.pilot_update_onboarding_step(
            admin_b, 'kickoff', 'in_progress')
        self.assertEqual((code, b_update['error']),
                         (404, 'Onboarding step not found'))
        b_audit, code = self.service.pilot_list_onboarding_audit(admin_b)
        self.assertEqual((code, b_audit), (200, {'items': [], 'count': 0}))
        b_created, code = self.service.pilot_create_onboarding_checklist(
            admin_b, [{'key': 'kickoff', 'label': 'Synthetic beta launch'}])
        self.assertEqual(code, 201, b_created)
        a_again, code = self.service.pilot_get_onboarding_checklist(admin_a)
        self.assertEqual((code, a_again['total_steps']), (200, 3))
        self.assertTrue(all(item['tenant_id'] == self.tenant_a
                            for item in a_again['steps']))
        self.assertEqual(len(self.service.tenant_audit.query(
            self.tenant_a, action='onboarding_step_updated')), 4)
        self.assertEqual(len(self.service.tenant_audit.query(
            self.tenant_b, action='onboarding_checklist_created')), 1)


class IntegrationHealthWiringTests(PilotIntegrationA344Case):
    def test_integration_health_registration_checks_status_roles_and_isolation(self):
        admin_a, cookie_a, member_a, cookie_m, admin_b, cookie_b = (
            self.principals())
        self.service.integration_health._now = lambda: FIXED_HEALTH_NOW
        with self.assertRaises(AuthError):
            self.service.pilot_register_integration_endpoint(
                member_a, 'nope', 'http_api')
        endpoint, code = self.service.pilot_register_integration_endpoint(
            admin_a, 'fuel-feed', 'http_api',
            endpoint_url='https://feed.example.invalid/health')
        self.assertEqual(code, 201, endpoint)
        self.assertEqual(
            (endpoint['tenant_id'], endpoint['name'],
             endpoint['integration_type'], endpoint['endpoint_url']),
            (self.tenant_a, 'fuel-feed', 'http_api',
             'https://feed.example.invalid/health'))
        self.assert_no_secret_text(endpoint)
        self.assertEqual(len(self.service.tenant_audit.query(
            self.tenant_a, action='integration_endpoint_registered')), 1)
        duplicate, code = self.service.pilot_register_integration_endpoint(
            admin_a, 'fuel-feed', 'webhook')
        self.assertEqual(code, 409, duplicate)
        self.assertEqual(duplicate['error'], 'Endpoint already exists')

        # Invalid type/URL/credential-like query are fixed 422 without echo.
        output = io.StringIO()
        with redirect_stderr(output):
            bad, code = self.service.pilot_register_integration_endpoint(
                admin_a, 'bad-type', 'email')
            self.assertEqual(code, 422)
            bad, code = self.service.pilot_register_integration_endpoint(
                admin_a, 'bad-url', 'http_api',
                endpoint_url='http://feed.example.invalid/health')
            self.assertEqual(code, 422)
            bad, code = self.service.pilot_register_integration_endpoint(
                admin_a, 'secret-url', 'http_api',
                endpoint_url=('https://feed.example.invalid/health?token='
                              + SECRET_MARKER))
            self.assertEqual(code, 422)
            self.assertNotIn(SECRET_MARKER, json.dumps(bad))
        self.assert_no_secret_text(output.getvalue())

        # Admin records synthetic checks; member reads/evaluates only.
        with self.assertRaises(AuthError):
            self.service.pilot_record_integration_health_check(
                member_a, 'fuel-feed', False)
        before, code = self.service.pilot_evaluate_integration_endpoint(
            member_a, 'fuel-feed')
        self.assertEqual((code, before['tenant_id'], before['status'],
                          before['stale'], before['fresh']),
                         (200, self.tenant_a, 'unknown', True, False))
        for index in range(1, 4):
            check, code = self.service.pilot_record_integration_health_check(
                admin_a, 'fuel-feed', False,
                check_id=f'chk_a344_{index}',
                checked_at=FIXED_HEALTH_CHECK, latency_ms=12.5)
            self.assertEqual(code, 201, check)
            self.assertEqual(
                (check['tenant_id'], check['name'], check['check_id'],
                 check['success'], check['latency_ms']),
                (self.tenant_a, 'fuel-feed', f'chk_a344_{index}', False, 12.5))
            self.assert_no_secret_text(check)
        duplicate_check, code = (
            self.service.pilot_record_integration_health_check(
                admin_a, 'fuel-feed', True, check_id='chk_a344_1',
                checked_at=FIXED_HEALTH_CHECK))
        self.assertEqual(code, 409, duplicate_check)
        self.assertEqual(duplicate_check['error'], 'Check already exists')
        evaluated, code = self.service.pilot_evaluate_integration_endpoint(
            member_a, 'fuel-feed')
        self.assertEqual(code, 200, evaluated)
        self.assertEqual(
            (evaluated['tenant_id'], evaluated['status'],
             evaluated['fresh'], evaluated['stale'],
             evaluated['consecutive_failures'],
             evaluated['escalation_flag'], evaluated['healthy']),
            (self.tenant_a, 'down', True, False, 3, True, False))
        self.assertEqual(evaluated['evaluated_at'],
                         '2026-01-01T00:05:00.000000+00:00')
        summary, code = self.service.pilot_evaluate_integration_health(
            member_a)
        self.assertEqual(code, 200, summary)
        self.assertEqual(
            (summary['count'], summary['status_counts']['down'],
             summary['escalations']), (1, 1, ['fuel-feed']))
        self.assert_no_secret_text(evaluated)
        self.assert_no_secret_text(summary)
        checks, code = self.service.pilot_list_integration_health_checks(
            member_a, 'fuel-feed')
        self.assertEqual(code, 200, checks)
        self.assertEqual(checks['count'], 3)
        fetched, code = self.service.pilot_get_integration_health_check(
            member_a, 'chk_a344_2')
        self.assertEqual((code, fetched['check_id']), (200, 'chk_a344_2'))
        listed, code = self.service.pilot_list_integration_endpoints(
            member_a)
        self.assertEqual((code, listed['count']), (200, 1))
        self.assertEqual(listed['items'][0]['tenant_id'], self.tenant_a)
        self.assertEqual(len(self.service.tenant_audit.query(
            self.tenant_a, action='integration_health_check_recorded')), 3)

        # Tenant B same endpoint name is independent; foreign checks/endpoints
        # are not visible and B's own state is unknown.
        b_endpoint, code = self.service.pilot_register_integration_endpoint(
            admin_b, 'fuel-feed', 'webhook')
        self.assertEqual((code, b_endpoint['tenant_id'],
                          b_endpoint['integration_type']),
                         (201, self.tenant_b, 'webhook'))
        b_eval, code = self.service.pilot_evaluate_integration_endpoint(
            admin_b, 'fuel-feed')
        self.assertEqual((code, b_eval['tenant_id'], b_eval['status']),
                         (200, self.tenant_b, 'unknown'))
        b_summary, code = self.service.pilot_evaluate_integration_health(
            admin_b)
        self.assertEqual((code, b_summary['count'], b_summary['escalations']),
                         (200, 1, []))
        missing_check, code = self.service.pilot_get_integration_health_check(
            admin_b, 'chk_a344_1')
        self.assertEqual((code, missing_check['error']),
                         (404, 'Health check not found'))
        b_checks, code = self.service.pilot_list_integration_health_checks(
            admin_b, 'fuel-feed')
        self.assertEqual((code, b_checks), (200, {'items': [], 'count': 0}))
        missing_endpoint, code = self.service.pilot_get_integration_endpoint(
            admin_b, 'alpha-only')
        self.assertEqual((code, missing_endpoint['error']),
                         (404, 'Endpoint not found'))
        b_list, code = self.service.pilot_list_integration_endpoints(admin_b)
        self.assertTrue(all(item['tenant_id'] == self.tenant_b
                            for item in b_list['items']))
        self.assertEqual(len(self.service.tenant_audit.query(
            self.tenant_b, action='integration_health_check_recorded')), 0)


class DataResidencyWiringTests(PilotIntegrationA344Case):
    def test_data_residency_example_allowlist_policy_compliance_and_isolation(self):
        admin_a, cookie_a, member_a, cookie_m, admin_b, cookie_b = (
            self.principals())
        allowlist, code = self.service.pilot_data_residency_allowlist(member_a)
        self.assertEqual(code, 200, allowlist)
        self.assertEqual(allowlist['allowed_regions'], [
            'example-region-alpha', 'example-region-beta',
            'example-region-gamma'])
        self.assertIs(allowlist['allowlist_example_only'], True)
        self.assertIn('example', allowlist['allowlist_label'])
        self.assertIn('Synthetic example', allowlist['allowlist_notice'])
        self.assert_no_secret_text(allowlist)
        with self.assertRaises(AuthError):
            self.service.pilot_set_data_residency_policy(
                member_a, allowed_regions=['example-region-alpha'])
        policy, code = self.service.pilot_set_data_residency_policy(
            admin_a,
            allowed_regions=['example-region-alpha', 'example-region-beta'],
            primary_region='example-region-alpha',
            reason='synthetic residency policy')
        self.assertEqual(code, 200, policy)
        self.assertEqual(
            (policy['tenant_id'], policy['allowed_regions'],
             policy['primary_region'], policy['policy_version'],
             policy['allowlist_example_only']),
            (self.tenant_a,
             ['example-region-alpha', 'example-region-beta'],
             'example-region-alpha', 1, True))
        self.assert_no_secret_text(policy)
        self.assertEqual(len(self.service.tenant_audit.query(
            self.tenant_a, action='data_residency_policy_set')), 1)
        fetched, code = self.service.pilot_get_data_residency_policy(member_a)
        self.assertEqual((code, fetched), (200, policy))
        history, code = self.service.pilot_list_data_residency_history(member_a)
        self.assertEqual((code, history['count']), (200, 1))
        self.assertEqual(history['items'][0]['change_type'], 'created')

        compliant, code = self.service.pilot_check_data_residency(
            member_a, proposed_region='example-region-beta')
        self.assertEqual(code, 200, compliant)
        self.assertEqual(
            (compliant['compliant'], compliant['reason'],
             compliant['policy_version'], compliant['external_calls'],
             compliant['allowlist_example_only']),
            (True, None, 1, 0, True))
        self.assert_no_secret_text(compliant)

        # Update policy; history append-only and compliance changes deterministically.
        updated, code = self.service.pilot_set_data_residency_policy(
            admin_a, allowed_regions=['example-region-beta'],
            primary_region='example-region-beta')
        self.assertEqual((code, updated['policy_version'],
                          updated['allowed_regions']),
                         (200, 2, ['example-region-beta']))
        history, code = self.service.pilot_list_data_residency_history(admin_a)
        self.assertEqual((code, history['count']), (200, 2))
        self.assertEqual([item['change_type'] for item in history['items']],
                         ['created', 'updated'])
        denied, code = self.service.pilot_check_data_residency(
            admin_a, proposed_region='example-region-alpha')
        self.assertEqual(code, 200, denied)
        self.assertEqual(
            (denied['compliant'], denied['reason'], denied['policy_version']),
            (False, 'region_not_allowed_by_tenant_policy', 2))
        outside, code = self.service.pilot_check_data_residency(
            admin_a, proposed_region='not-in-allowlist-region')
        self.assertEqual(code, 200, outside)
        self.assertEqual(
            (outside['compliant'], outside['reason']),
            (False, 'region_not_in_configured_allowlist'))
        allowed, code = self.service.pilot_check_data_residency(
            admin_a, proposed_region='example-region-beta')
        self.assertEqual((code, allowed['compliant'], allowed['reason']),
                         (200, True, None))

        # Invalid region/reason/primary fixed 422 without echo/no mutation.
        output = io.StringIO()
        with redirect_stderr(output):
            bad, code = self.service.pilot_set_data_residency_policy(
                admin_a, allowed_regions=['password=' + SECRET_MARKER])
            self.assertEqual(code, 422)
            self.assertNotIn(SECRET_MARKER, json.dumps(bad))
            bad, code = self.service.pilot_set_data_residency_policy(
                admin_a, allowed_regions=['example-region-beta'],
                primary_region='example-region-alpha')
            self.assertEqual(code, 422)
            bad, code = self.service.pilot_set_data_residency_policy(
                admin_a, allowed_regions=['example-region-beta'],
                reason='token=' + SECRET_MARKER)
            self.assertEqual(code, 422)
            self.assertNotIn(SECRET_MARKER, json.dumps(bad))
            bad, code = self.service.pilot_check_data_residency(
                admin_a, proposed_region='password=' + SECRET_MARKER)
            self.assertEqual(code, 422)
            self.assertNotIn(SECRET_MARKER, json.dumps(bad))
        self.assert_no_secret_text(output.getvalue())
        unchanged, code = self.service.pilot_get_data_residency_policy(admin_a)
        self.assertEqual((code, unchanged['policy_version']), (200, 2))

        # Tenant B has no policy; foreign reads/history return empty/not-found
        # and B's own policy is independent.
        missing, code = self.service.pilot_get_data_residency_policy(admin_b)
        self.assertEqual((code, missing['error']),
                         (404, 'Data residency policy not found'))
        b_history, code = self.service.pilot_list_data_residency_history(admin_b)
        self.assertEqual((code, b_history), (200, {'items': [], 'count': 0}))
        b_check, code = self.service.pilot_check_data_residency(
            admin_b, proposed_region='example-region-alpha')
        self.assertEqual(
            (code, b_check['compliant'], b_check['reason'],
             b_check['policy_configured']),
            (200, False, 'policy_not_configured', False))
        b_policy, code = self.service.pilot_set_data_residency_policy(
            admin_b, allowed_regions=['example-region-gamma'],
            primary_region='example-region-gamma')
        self.assertEqual((code, b_policy['tenant_id'],
                          b_policy['policy_version']),
                         (200, self.tenant_b, 1))
        a_again, code = self.service.pilot_get_data_residency_policy(admin_a)
        self.assertEqual((code, a_again['allowed_regions']),
                         (200, ['example-region-beta']))
        b_ok, code = self.service.pilot_check_data_residency(
            admin_b, proposed_region='example-region-gamma')
        self.assertEqual((code, b_ok['compliant']), (200, True))
        a_gamma, code = self.service.pilot_check_data_residency(
            admin_a, proposed_region='example-region-gamma')
        self.assertEqual((code, a_gamma['compliant'],
                          a_gamma['reason']),
                         (200, False, 'region_not_allowed_by_tenant_policy'))
        self.assertEqual(len(self.service.tenant_audit.query(
            self.tenant_b, action='data_residency_policy_set')), 1)


class ConsentRegistryWiringTests(PilotIntegrationA344Case):
    def test_consent_registry_roles_versions_withdrawal_and_isolation(self):
        admin_a, cookie_a, member_a, cookie_m, admin_b, cookie_b = (
            self.principals())
        with self.assertRaises(AuthError):
            self.service.pilot_register_consent_document(
                member_a, 'privacy_notice', '2026-01')
        document, code = self.service.pilot_register_consent_document(
            admin_a, 'privacy_notice', '2026-01')
        self.assertEqual(code, 200, document)
        self.assertEqual(
            (document['tenant_id'], document['document_type'],
             document['current_version'], document['version_changed'],
             document['updated_by_role'], document['updated_by_id']),
            (self.tenant_a, 'privacy_notice', '2026-01', True, 'admin',
             admin_a['user_id']))
        self.assert_no_secret_text(document)
        self.assertEqual(len(self.service.tenant_audit.query(
            self.tenant_a, action='consent_document_registered')), 1)
        same, code = self.service.pilot_register_consent_document(
            admin_a, 'privacy_notice', '2026-01')
        self.assertEqual((code, same['version_changed']), (200, False))
        fetched_doc, code = self.service.pilot_list_consent_documents(member_a)
        self.assertEqual((code, fetched_doc['count']), (200, 1))
        self.assertEqual(fetched_doc['items'][0]['tenant_id'], self.tenant_a)
        versions, code = self.service.pilot_list_consent_document_versions(
            member_a, document_type='privacy_notice')
        self.assertEqual((code, versions['count']), (200, 1))

        ack1, code = self.service.pilot_acknowledge_consent(
            member_a, 'privacy_notice', '2026-01',
            acknowledgement_id='ack_a344_member_1')
        self.assertEqual(code, 201, ack1)
        self.assertEqual(
            (ack1['tenant_id'], ack1['acknowledgement_id'],
             ack1['document_type'], ack1['document_version'],
             ack1['actor_role'], ack1['actor_id'], ack1['status'],
             ack1['active'], ack1['superseded']),
            (self.tenant_a, 'ack_a344_member_1', 'privacy_notice', '2026-01',
             'member', member_a['user_id'], 'active', True, False))
        self.assert_no_secret_text(ack1)
        self.assertEqual(len(self.service.tenant_audit.query(
            self.tenant_a, action='consent_acknowledged')), 1)
        got_ack, code = self.service.pilot_get_consent_acknowledgement(
            member_a, 'ack_a344_member_1')
        self.assertEqual((code, got_ack), (200, ack1))
        acks, code = self.service.pilot_list_consent_acknowledgements(
            member_a)
        self.assertEqual((code, acks['count']), (200, 1))

        # New version supersedes prior acknowledgement; stale ack rejected.
        doc2, code = self.service.pilot_register_consent_document(
            admin_a, 'privacy_notice', '2026-02')
        self.assertEqual(
            (code, doc2['version_changed'], doc2['previous_version']),
            (200, True, '2026-01'))
        old_rejected, code = self.service.pilot_acknowledge_consent(
            member_a, 'privacy_notice', '2026-01',
            acknowledgement_id='ack_a344_old_fail')
        self.assertEqual(code, 409, old_rejected)
        self.assertEqual(old_rejected['error'],
                         'Document version is not current for this tenant')
        ack2, code = self.service.pilot_acknowledge_consent(
            member_a, 'privacy_notice', '2026-02',
            acknowledgement_id='ack_a344_member_2')
        self.assertEqual((code, ack2['status']), (201, 'active'))
        superseded_ack, code = self.service.pilot_get_consent_acknowledgement(
            member_a, 'ack_a344_member_1')
        self.assertEqual(
            (code, superseded_ack['status'], superseded_ack['superseded'],
             superseded_ack['active']),
            (200, 'superseded', True, False))
        detected, code = self.service.pilot_detect_superseded_consent(member_a)
        self.assertEqual((code, detected['count']), (200, 1))
        self.assertEqual(detected['items'][0]['acknowledgement_id'],
                         'ack_a344_member_1')
        explicit_superseded, code = self.service.pilot_acknowledge_consent(
            admin_a, 'privacy_notice', '2026-01',
            acknowledgement_id='ack_a344_admin_old', allow_superseded=True)
        self.assertEqual((code, explicit_superseded['status']),
                         (201, 'superseded'))

        # Withdrawal is immutable/idempotent, audited, and secret-reason safe.
        withdrawn, code = self.service.pilot_withdraw_consent_acknowledgement(
            member_a, 'ack_a344_member_2',
            reason='synthetic withdrawal', withdrawal_id='wd_a344_member_1')
        self.assertEqual(code, 200, withdrawn)
        self.assertIs(withdrawn['changed'], True)
        self.assertEqual(
            (withdrawn['acknowledgement']['status'],
             withdrawn['acknowledgement']['active'],
             withdrawn['withdrawal']['withdrawal_id'],
             withdrawn['withdrawal']['acknowledgement_id'],
             withdrawn['withdrawal']['actor_role'],
             withdrawn['withdrawal']['actor_id']),
            ('withdrawn', False, 'wd_a344_member_1', 'ack_a344_member_2',
             'member', member_a['user_id']))
        self.assert_no_secret_text(withdrawn)
        replay, code = self.service.pilot_withdraw_consent_acknowledgement(
            admin_a, 'ack_a344_member_2', reason='repeat')
        self.assertEqual((code, replay['changed']), (200, False))
        self.assertEqual(replay['withdrawal']['withdrawal_id'],
                         'wd_a344_member_1')
        got_wd, code = self.service.pilot_get_consent_withdrawal(
            member_a, 'wd_a344_member_1')
        self.assertEqual((code, got_wd['withdrawal_id']), (200, 'wd_a344_member_1'))
        wds, code = self.service.pilot_list_consent_withdrawals(admin_a)
        self.assertEqual((code, wds['count']), (200, 1))
        self.assertEqual(len(self.service.tenant_audit.query(
            self.tenant_a, action='consent_withdrawn')), 1)
        output = io.StringIO()
        with redirect_stderr(output):
            bad, code = self.service.pilot_withdraw_consent_acknowledgement(
                admin_a, 'ack_a344_admin_old',
                reason='password=' + SECRET_MARKER)
            self.assertEqual(code, 422)
            self.assertNotIn(SECRET_MARKER, json.dumps(bad))
            missing, code = self.service.pilot_withdraw_consent_acknowledgement(
                admin_a, 'ack_does_not_exist')
            self.assertEqual((code, missing['error']),
                             (404, 'Acknowledgement not found'))
        self.assert_no_secret_text(output.getvalue())

        # Tenant B is isolated; same document/ack ids are tenant-local.
        b_docs, code = self.service.pilot_list_consent_documents(admin_b)
        self.assertEqual((code, b_docs), (200, {'items': [], 'count': 0}))
        b_missing_ack, code = self.service.pilot_get_consent_acknowledgement(
            admin_b, 'ack_a344_member_1')
        self.assertEqual((code, b_missing_ack['error']),
                         (404, 'Acknowledgement not found'))
        b_cross_withdraw, code = (
            self.service.pilot_withdraw_consent_acknowledgement(
                admin_b, 'ack_a344_member_1'))
        self.assertEqual((code, b_cross_withdraw['error']),
                         (404, 'Acknowledgement not found'))
        b_unregistered_ack, code = self.service.pilot_acknowledge_consent(
            admin_b, 'terms_of_service', 'v1',
            acknowledgement_id='ack_b_terms')
        self.assertEqual((code, b_unregistered_ack['error']),
                         (404, 'Document type is not registered for this tenant'))
        b_doc, code = self.service.pilot_register_consent_document(
            admin_b, 'privacy_notice', 'v1')
        self.assertEqual((code, b_doc['tenant_id'], b_doc['current_version']),
                         (200, self.tenant_b, 'v1'))
        b_ack, code = self.service.pilot_acknowledge_consent(
            admin_b, 'privacy_notice', 'v1', acknowledgement_id='ack_a344_b1')
        self.assertEqual((code, b_ack['tenant_id']), (201, self.tenant_b))
        a_doc_again, code = self.service.pilot_get_consent_document(
            admin_a, 'privacy_notice')
        self.assertEqual((code, a_doc_again['current_version']), (200, '2026-02'))
        b_acks, code = self.service.pilot_list_consent_acknowledgements(admin_b)
        self.assertEqual((code, b_acks['count']), (200, 1))
        self.assertTrue(all(item['tenant_id'] == self.tenant_b
                            for item in b_acks['items']))
        b_wds, code = self.service.pilot_list_consent_withdrawals(admin_b)
        self.assertEqual((code, b_wds), (200, {'items': [], 'count': 0}))
        a_acks, code = self.service.pilot_list_consent_acknowledgements(admin_a)
        self.assertEqual(code, 200)
        self.assertTrue(all(item['tenant_id'] == self.tenant_a
                            for item in a_acks['items']))
        self.assert_no_secret_text(a_acks)


class QuotaPolicyWiringTests(PilotIntegrationA344Case):
    def test_quota_policy_roles_checks_history_legacy_gate_and_isolation(self):
        admin_a, cookie_a, member_a, cookie_m, admin_b, cookie_b = (
            self.principals())
        with self.assertRaises(AuthError):
            self.service.pilot_set_quota_policy(
                member_a, 'api_calls', limit=100, window='day')
        created, code = self.service.pilot_set_quota_policy(
            admin_a, 'api_calls', limit=100, window='day')
        self.assertEqual(code, 200, created)
        self.assertIs(created['changed'], True)
        policy = created['policy']
        self.assertEqual(
            (policy['tenant_id'], policy['resource_name'], policy['limit'],
             policy['window'], policy['revision']),
            (self.tenant_a, 'api_calls', 100, 'day', 1))
        self.assertRegex(policy['policy_id'], r'^qpl_[0-9a-f]{24}$')
        self.assertEqual(created['history']['action'], 'created')
        self.assert_no_secret_text(created)
        self.assertEqual(len(self.service.tenant_audit.query(
            self.tenant_a, action='quota_policy_set')), 1)
        repeat, code = self.service.pilot_set_quota_policy(
            admin_a, 'api_calls', limit=100, window='day')
        self.assertEqual((code, repeat['changed'], repeat['history']),
                         (200, False, None))
        updated, code = self.service.pilot_set_quota_policy(
            admin_a, 'api_calls', limit=50, window='hour')
        self.assertEqual(
            (code, updated['changed'], updated['policy']['limit'],
             updated['policy']['window'], updated['policy']['revision']),
            (200, True, 50, 'hour', 2))
        self.assertEqual(
            (updated['history']['action'], updated['history']['previous_limit'],
             updated['history']['new_limit'], updated['history']['previous_window'],
             updated['history']['new_window']),
            ('updated', 100, 50, 'day', 'hour'))
        fetched, code = self.service.pilot_get_quota_policy(
            member_a, 'api_calls')
        self.assertEqual((code, fetched), (200, updated['policy']))
        policies, code = self.service.pilot_list_quota_policies(member_a)
        self.assertEqual((code, policies['count']), (200, 1))
        history, code = self.service.pilot_list_quota_policy_history(member_a)
        self.assertEqual((code, history['count']), (200, 2))
        self.assertEqual([item['action'] for item in history['items']],
                         ['created', 'updated'])

        # Read-only check boundaries: allowed, near_limit, exceeded, zero limit.
        allowed, code = self.service.pilot_check_quota_usage(
            member_a, 'api_calls', 0)
        self.assertEqual(
            (code, allowed['result'], allowed['within_limit'],
             allowed['is_near_limit'], allowed['is_exceeded'],
             allowed['limit'], allowed['used'], allowed['remaining']),
            (200, 'allowed', True, False, False, 50, 0, 50))
        near, code = self.service.pilot_check_quota_usage(
            member_a, 'api_calls', 40)
        self.assertEqual(
            (code, near['result'], near['within_limit'],
             near['is_near_limit'], near['is_exceeded']),
            (200, 'near_limit', True, True, False))
        exceeded, code = self.service.pilot_check_quota_usage(
            member_a, 'api_calls', 50)
        self.assertEqual(
            (code, exceeded['result'], exceeded['within_limit'],
             exceeded['is_near_limit'], exceeded['is_exceeded'],
             exceeded['remaining']),
            (200, 'exceeded', False, False, True, 0))
        zero, code = self.service.pilot_set_quota_policy(
            admin_a, 'zero_ops', limit=0, window='day')
        self.assertEqual(code, 200, zero)
        zero_check, code = self.service.pilot_check_quota_usage(
            member_a, 'zero_ops', 0)
        self.assertEqual(
            (code, zero_check['result'], zero_check['is_exceeded'],
             zero_check['within_limit']),
            (200, 'exceeded', True, False))
        self.assert_no_secret_text(near)
        self.assert_no_secret_text(exceeded)

        # Invalid/missing inputs are fixed 422/404 without input echo.
        output = io.StringIO()
        with redirect_stderr(output):
            bad, code = self.service.pilot_set_quota_policy(
                admin_a, 'api_calls', limit=-1, window='day')
            self.assertEqual(code, 422)
            bad, code = self.service.pilot_set_quota_policy(
                admin_a, 'api_calls', limit=10, window='year')
            self.assertEqual(code, 422)
            bad, code = self.service.pilot_set_quota_policy(
                admin_a, 'Upper', limit=10, window='day')
            self.assertEqual(code, 422)
            bad, code = self.service.pilot_check_quota_usage(
                member_a, 'api_calls', -5)
            self.assertEqual(code, 422)
            missing, code = self.service.pilot_check_quota_usage(
                member_a, 'missing_ops', 1)
            self.assertEqual((code, missing['error']),
                             (404, 'Quota policy not found'))
            bad, code = self.service.pilot_check_quota_usage(
                member_a, 'api_calls', 1, warning_percent=101)
            self.assertEqual(code, 422)
        self.assert_no_secret_text(output.getvalue())

        # Tenant B isolation and same-resource independence.
        b_get, code = self.service.pilot_get_quota_policy(
            admin_b, 'api_calls')
        self.assertEqual((code, b_get['error']),
                         (404, 'Quota policy not found'))
        b_list, code = self.service.pilot_list_quota_policies(admin_b)
        self.assertEqual((code, b_list), (200, {'items': [], 'count': 0}))
        b_history, code = self.service.pilot_list_quota_policy_history(admin_b)
        self.assertEqual((code, b_history), (200, {'items': [], 'count': 0}))
        b_missing, code = self.service.pilot_check_quota_usage(
            admin_b, 'api_calls', 1)
        self.assertEqual((code, b_missing['error']),
                         (404, 'Quota policy not found'))
        b_created, code = self.service.pilot_set_quota_policy(
            admin_b, 'api_calls', limit=5, window='day')
        self.assertEqual((code, b_created['policy']['tenant_id'],
                          b_created['policy']['revision']),
                         (200, self.tenant_b, 1))
        b_near, code = self.service.pilot_check_quota_usage(
            admin_b, 'api_calls', 4)
        self.assertEqual((code, b_near['result'], b_near['limit']),
                         (200, 'near_limit', 5))
        b_exceeded, code = self.service.pilot_check_quota_usage(
            admin_b, 'api_calls', 5)
        self.assertEqual((code, b_exceeded['result'], b_exceeded['limit']),
                         (200, 'exceeded', 5))
        a_again, code = self.service.pilot_get_quota_policy(
            admin_a, 'api_calls')
        self.assertEqual((code, a_again['limit']), (200, 50))
        self.assertEqual(len(self.service.tenant_audit.query(
            self.tenant_b, action='quota_policy_set')), 1)

        # Policy registry is not auto-enforced yet (blocker recorded); legacy
        # session route and default contracts keep working unchanged.
        zero_api, code = self.service.pilot_set_quota_policy(
            admin_a, 'api_calls', limit=0, window='hour')
        self.assertEqual((code, zero_api['policy']['limit']), (200, 0))
        status, session_payload, _headers, raw = self.request(
            'GET', '/api/pilot/session', cookie=cookie_m)
        self.assertEqual(status, 200, session_payload)
        self.assertEqual(session_payload['principal']['tenant_id'],
                         self.tenant_a)
        self.assert_no_secret_text(raw.decode('utf-8'))


class NotificationPreferenceWiringTests(PilotIntegrationA344Case):
    def test_notification_preferences_self_service_dry_run_and_isolation(self):
        admin_a, cookie_a, member_a, cookie_m, admin_b, cookie_b = (
            self.principals())
        default_decision, code = self.service.pilot_evaluate_notification(
            member_a, channel='email', severity='critical')
        self.assertEqual(code, 200, default_decision)
        self.assertEqual(
            (default_decision['tenant_id'],
             default_decision['user_id'], default_decision['configured'],
             default_decision['channel_enabled'],
             default_decision['eligible'], default_decision['reason'],
             default_decision['sending_performed'],
             default_decision['external_calls']),
            (self.tenant_a, member_a['user_id'], False, False, False,
             'channel_disabled', False, 0))
        self.assert_no_secret_text(default_decision)
        missing_prefs, code = self.service.pilot_get_notification_preferences(
            member_a)
        self.assertEqual((code, missing_prefs['error']),
                         (404, 'Notification preferences not found'))

        prefs, code = self.service.pilot_set_notification_preferences(
            member_a, email_enabled=True, webhook_enabled=False,
            in_app_enabled=True, severity_floor='warning',
            quiet_hours_start='22:00', quiet_hours_end='06:00',
            quiet_hours_timezone='UTC')
        self.assertEqual(code, 200, prefs)
        self.assertEqual(
            (prefs['tenant_id'], prefs['user_id'], prefs['channels'],
             prefs['severity_floor'], prefs['quiet_hours_start'],
             prefs['quiet_hours_end'], prefs['quiet_hours_timezone'],
             prefs['updated_by'], prefs['revision']),
            (self.tenant_a, member_a['user_id'],
             {'email': True, 'webhook': False, 'in_app': True}, 'warning',
             '22:00', '06:00', 'UTC', EMAIL_M, 1))
        self.assert_no_secret_text(prefs)
        self.assertEqual(len(self.service.tenant_audit.query(
            self.tenant_a, action='notification_preferences_updated')), 1)
        got, code = self.service.pilot_get_notification_preferences(member_a)
        self.assertEqual((code, got), (200, prefs))
        # Self-only binding: admin A has no prefs (404), admin list sees
        # member only; member cannot list all tenant prefs.
        admin_own, code = self.service.pilot_get_notification_preferences(
            admin_a)
        self.assertEqual((code, admin_own['error']),
                         (404, 'Notification preferences not found'))
        with self.assertRaises(AuthError):
            self.service.pilot_list_notification_preferences(member_a)
        listed, code = self.service.pilot_list_notification_preferences(admin_a)
        self.assertEqual((code, listed['count']), (200, 1))
        self.assertEqual(listed['items'][0]['user_id'], member_a['user_id'])
        self.assertEqual(listed['items'][0]['tenant_id'], self.tenant_a)
        self.assert_no_secret_text(listed)

        # Deterministic quiet-hours/severity/channel dry-run decisions.
        saved_now = self.service.notification_prefs._now
        try:
            self.service.notification_prefs._now = lambda: QUIET_TIME
            quiet, code = self.service.pilot_evaluate_notification(
                member_a, channel='email', severity='critical')
            self.assertEqual(code, 200, quiet)
            self.assertEqual(
                (quiet['eligible'], quiet['reason'],
                 quiet['quiet_hours_active'],
                 quiet['meets_severity_floor'],
                 quiet['sending_performed'], quiet['external_calls']),
                (False, 'quiet_hours', True, True, False, 0))
            self.assertIsNotNone(quiet['deferred_until'])
            self.service.notification_prefs._now = lambda: DAY_TIME
            ok_email, code = self.service.pilot_evaluate_notification(
                member_a, channel='email', severity='critical')
            self.assertEqual(
                (code, ok_email['eligible'], ok_email['reason'],
                 ok_email['quiet_hours_active'],
                 ok_email['channel_enabled'],
                 ok_email['meets_severity_floor'],
                 ok_email['sending_performed'],
                 ok_email['external_calls']),
                (200, True, None, False, True, True, False, 0))
            below, code = self.service.pilot_evaluate_notification(
                member_a, channel='email', severity='info')
            self.assertEqual((code, below['eligible'], below['reason'],
                              below['meets_severity_floor']),
                             (200, False, 'below_severity_floor', False))
            webhook_off, code = self.service.pilot_evaluate_notification(
                member_a, channel='webhook', severity='critical')
            self.assertEqual((code, webhook_off['eligible'],
                              webhook_off['reason']),
                             (200, False, 'channel_disabled'))
            in_app_ok, code = self.service.pilot_evaluate_notification(
                member_a, channel='in_app', severity='warning')
            self.assertEqual((code, in_app_ok['eligible'], in_app_ok['reason']),
                             (200, True, None))
        finally:
            self.service.notification_prefs._now = saved_now
        self.assertEqual(self.service.pilot_evaluate_notification(
            admin_a, channel='email', severity='critical')[0]['reason'],
            'channel_disabled')

        # Invalid values are fixed 422 without echo and do not mutate prefs.
        output = io.StringIO()
        with redirect_stderr(output):
            bad, code = self.service.pilot_set_notification_preferences(
                member_a, email_enabled=True, webhook_enabled=False,
                in_app_enabled=True, quiet_hours_start='22:00')
            self.assertEqual(code, 422)
            bad, code = self.service.pilot_set_notification_preferences(
                member_a, email_enabled=True, webhook_enabled=False,
                in_app_enabled=True, quiet_hours_start='22:00',
                quiet_hours_end='22:00')
            self.assertEqual(code, 422)
            bad, code = self.service.pilot_set_notification_preferences(
                member_a, email_enabled=True, webhook_enabled=False,
                in_app_enabled=True, severity_floor='urgent')
            self.assertEqual(code, 422)
            bad, code = self.service.pilot_set_notification_preferences(
                member_a, email_enabled=True, webhook_enabled=False,
                in_app_enabled=True,
                quiet_hours_timezone='Bad/Zone_' + SECRET_MARKER)
            self.assertEqual(code, 422)
            self.assertNotIn(SECRET_MARKER, json.dumps(bad))
            bad, code = self.service.pilot_evaluate_notification(
                member_a, channel='sms', severity='critical')
            self.assertEqual(code, 422)
            bad, code = self.service.pilot_evaluate_notification(
                member_a, channel='email', severity='urgent')
            self.assertEqual(code, 422)
        self.assert_no_secret_text(output.getvalue())
        still, code = self.service.pilot_get_notification_preferences(member_a)
        self.assertEqual((code, still['revision']), (200, 1))

        # Tenant B isolation; admin B prefs independent; legacy routes intact.
        b_list, code = self.service.pilot_list_notification_preferences(admin_b)
        self.assertEqual((code, b_list), (200, {'items': [], 'count': 0}))
        b_prefs, code = self.service.pilot_set_notification_preferences(
            admin_b, email_enabled=True, webhook_enabled=True,
            in_app_enabled=False, severity_floor='critical')
        self.assertEqual((code, b_prefs['tenant_id'], b_prefs['user_id'],
                          b_prefs['revision'], b_prefs['updated_by']),
                         (200, self.tenant_b, admin_b['user_id'], 1, EMAIL_B))
        b_list, code = self.service.pilot_list_notification_preferences(admin_b)
        self.assertEqual((code, b_list['count']), (200, 1))
        self.assertTrue(all(item['tenant_id'] == self.tenant_b
                            for item in b_list['items']))
        a_prefs_again, code = self.service.pilot_get_notification_preferences(
            member_a)
        self.assertEqual((code, a_prefs_again), (200, prefs))
        a_list, code = self.service.pilot_list_notification_preferences(admin_a)
        self.assertEqual(code, 200)
        self.assertTrue(all(item['tenant_id'] == self.tenant_a
                            for item in a_list['items']))
        b_decision, code = self.service.pilot_evaluate_notification(
            admin_b, channel='webhook', severity='critical')
        self.assertEqual((code, b_decision['eligible'],
                          b_decision['configured']), (200, True, True))
        self.assertEqual(len(self.service.tenant_audit.query(
            self.tenant_b, action='notification_preferences_updated')), 1)


class SharedStorageAndLegacyContractsTests(PilotIntegrationA344Case):
    def test_shared_pilot_sqlite_tables_legacy_routes_and_route_blockers(self):
        admin_a, cookie_a, member_a, cookie_m, admin_b, cookie_b = (
            self.principals())
        data_dir = Path(self.tmp.name)
        self.assertEqual(sorted(path.name for path in data_dir.iterdir()),
                         ['auth.sqlite3', 'mining.sqlite3', 'pilot.sqlite3'])
        mode = (data_dir / 'pilot.sqlite3').stat().st_mode & 0o777
        self.assertEqual(mode, 0o600)
        with sqlite3.connect(data_dir / 'pilot.sqlite3') as db:
            tables = {row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertTrue({
            'pilot_onboarding_steps', 'pilot_onboarding_audit',
            'pilot_integration_endpoints', 'pilot_integration_health_checks',
            'pilot_data_residency_policies', 'pilot_data_residency_history',
            'pilot_consent_documents', 'pilot_consent_document_versions',
            'pilot_consent_acknowledgements', 'pilot_consent_withdrawals',
            'pilot_quota_policies', 'pilot_quota_policy_history',
            'pilot_notification_preferences',
            'pilot_deletion_requests', 'pilot_export_requests',
            'pilot_readings', 'pilot_audit'} <= tables)

        # Legacy default route contracts remain exact.
        status, session_payload, headers, raw = self.request(
            'GET', '/api/pilot/session', cookie=cookie_m)
        self.assertEqual(status, 200, session_payload)
        self.assertEqual(set(session_payload), {'principal'})
        self.assertEqual(session_payload['principal'], member_a)
        self.assertNotIn('Set-Cookie', headers)
        self.assert_no_secret_text(raw.decode('utf-8'))
        status, audit_payload, _headers, raw = self.request(
            'GET', '/api/pilot/audit', cookie=cookie_m)
        self.assertEqual(status, 200, audit_payload)
        self.assertEqual(set(audit_payload), {'items', 'auth_entries'})
        self.assert_no_secret_text(raw.decode('utf-8'))
        status, audit_integrity, _headers, raw = self.request(
            'GET', '/api/pilot/audit?integrity=1', cookie=cookie_a)
        self.assertEqual(status, 200, audit_integrity)
        self.assertIs(audit_integrity['integrity']['ok'], True)
        self.assert_no_secret_text(raw.decode('utf-8'))

        # New HTTP workflow routes were not added (route-inventory/OpenAPI/CLI
        # pinned 18 ops/16 paths; product decisions record blockers in DONE).
        blocked_paths = (
            '/api/pilot/onboarding', '/api/pilot/onboarding/steps/kickoff',
            '/api/pilot/integration-health', '/api/pilot/data-residency',
            '/api/pilot/consent', '/api/pilot/quota-policies',
            '/api/pilot/notification-preferences')
        output = io.StringIO()
        with redirect_stderr(output):
            for path in blocked_paths:
                status, payload, headers, raw = self.request(
                    'GET', path, cookie=cookie_a)
                self.assertEqual(status, 404, (path, payload))
                self.assertEqual(payload['error'], 'Not found')
                self.assertEqual(set(payload), {'error', 'request_id'})
                self.assertNotIn('Set-Cookie', headers)
                self.assert_no_secret_text(raw.decode('utf-8'))
                status, payload, headers, raw = self.request(
                    'POST', path, cookie=cookie_a, body={'synthetic': True})
                self.assertEqual(status, 404, (path, payload))
                self.assertEqual(payload['error'], 'Not found')
                self.assert_no_secret_text(raw.decode('utf-8'))
        self.assert_no_secret_text(output.getvalue())


if __name__ == '__main__':
    unittest.main()
