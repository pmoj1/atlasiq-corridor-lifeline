"""A496 pilot per-tenant quota and usage-limit enforcement gate proof.

PILOT-GATE work, not another registry. Existing coverage audited first
(read-only) and not duplicated:
- ``corridor_lifeline/pilot_usage_metering.py`` (A307) SQLite idempotent
  tenant-scoped usage events/counters and ``evaluate_quota``.
- ``tests/test_pilot_usage_metering.py`` (A307) period buckets, validation,
  idempotent event replay/conflicts, warning/exceeded quota states, tenant
  isolation and file-store persistence/private mode.
- ``corridor_lifeline/pilot_usage_alerts.py`` (A320) and
  ``tests/test_pilot_usage_alerts.py`` are pure in-memory threshold-alert
  planning (no HTTP/persistence/sending); this gate does not duplicate them.
- ``tests/test_pilot_api_integration_a312.py`` (A305/A307/A308 wiring)
  partially covers HTTP api_calls/exports quota denial and usage recording;
  this NEW gate adds the combined quota-enforcement proof: per-tenant quota
  isolation, fixed secret-free denial shape (legacy + structured), exact
  once-per-successful-write counters with zero increments on rejected writes,
  the actual read-only contract at api_calls vs exports quota, and service
  restart persistence/enforcement.

Audited code contract (honest):
- ``MiningService.pilot_request_gate`` checks the A305 rate limiter and then
  the ``api_calls`` metric from ``pilot_quota_status``. Authenticated pilot
  GET (read-only), POST and DELETE routes all pass through that gate, so when
  a tenant's ``api_calls`` quota is reached/exceeded, read-only routes are
  blocked consistently with HTTP 429 fixed generic error (not allowed through).
- ``pilot_export`` separately checks the ``exports`` metric before reading or
  writing audit/CSV; exceeding only ``exports`` blocks export routes while
  other authenticated read/write routes continue when ``api_calls`` is not
  exceeded. No pricing/billing/currency fields exist; operational units only.
- Successful authenticated pilot writes record one usage event per request
  (export records one ``exports`` unit plus one ``api_calls`` unit; login
  records one ``api_calls`` unit); rejected writes record none. Counters are
  stored in the existing private ``pilot.sqlite3`` service store, so they
  survive service restart while the auth/tenant identity persists.

Synthetic loopback HTTP/temp SQLite only; no real email/SMS/network/provider
calls, no deployment/DNS/secrets/spending/signups/package installs, no buyer
contact (outreach PAUSED since Jaydeane 2026-12-21 02:08 AWST), no invented
pricing/customers/licences. **NOT YET READY FOR PILOTS** retained.
"""
from contextlib import redirect_stderr
from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import re
import sqlite3
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline.mining_server import MiningService

TOKEN = 'a496-synthetic-demo-token-not-secret-0001'
ADMIN_A = 'synthetic.a496.alpha@example.invalid'
ADMIN_B = 'synthetic.a496.bravo@example.invalid'
PASSWORD_A = 'Synthetic-A496-Alpha-Password-1'
PASSWORD_B = 'Synthetic-A496-Bravo-Password-2'
TENANT_A_LABEL = 'Synthetic A496 Alpha Operator'
TENANT_B_LABEL = 'Synthetic A496 Bravo Operator'
FIXED_TIME = datetime(2026, 12, 23, 6, 0, tzinfo=timezone.utc)
FIXED_EPOCH = FIXED_TIME.timestamp()
SAFE_ID = 'A496-quota.client:01'
HEX32 = re.compile(r'^[0-9a-f]{32}$')
SAFE_ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$')
LOG_KEYS = {'request_id', 'route', 'status', 'error_class'}
ENVELOPE_KEYS = {'error_code', 'message', 'request_id', 'status'}
QUOTA_GATE_ERROR = 'Pilot usage quota reached; request not processed'
EXPORT_QUOTA_ERROR = 'Pilot export quota reached; no export written'
CSV_HEADER = (
    'site_id,measured_at,tank_capacity_l,fuel_level_l,burn_lph,reserve_l,'
    'next_delivery_at,next_delivery_l,delivery_confirmed')


def reading_body(site_id, **overrides):
    body = {
        'site_id': site_id,
        'measured_at': (
            datetime.now(timezone.utc) - timedelta(hours=1)
        ).replace(microsecond=0).isoformat(),
        'tank_capacity_l': 500000,
        'fuel_level_l': 185000,
        'burn_lph': 4200,
        'reserve_l': 50000,
    }
    body.update(overrides)
    return body


def csv_text(site_id):
    measured = (
        datetime.now(timezone.utc) - timedelta(hours=1)
    ).replace(microsecond=0).isoformat()
    row = ','.join(str(value) for value in (
        site_id, measured, 500000, 185000, 4200, 50000, '', '', ''))
    return (CSV_HEADER + '\n' + row + '\n').encode('utf-8')


class QuotaGateCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.service = MiningService(
            self.tmp.name, TOKEN, auth_iterations=1000)
        self.addCleanup(self.service.close)
        self.service.usage_metering._now = lambda: FIXED_EPOCH
        self.server = ThreadingHTTPServer(
            ('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True)
        self.thread.start()

        def stop():
            self.server.shutdown()
            self.server.server_close()
            self.thread.join(timeout=5)

        self.addCleanup(stop)
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.log_chunks = []
        self.last_log = ''
        self.tenant_a = self.service.auth.create_tenant(TENANT_A_LABEL)
        self.tenant_b = self.service.auth.create_tenant(TENANT_B_LABEL)
        self.service.auth.create_user(
            self.tenant_a, ADMIN_A, PASSWORD_A, 'admin')
        self.service.auth.create_user(
            self.tenant_b, ADMIN_B, PASSWORD_B, 'admin')
        self.cookie_a = None
        self.cookie_b = None

    def request(self, method, path, *, body=None, raw=None, cookie='',
                headers=None, content_type=None):
        request_headers = {
            'Origin': self.base,
            'X-AtlasIQ-Token': self.service.csrf,
        }
        if cookie:
            request_headers['Cookie'] = cookie
        request_headers.update(headers or {})
        data = None
        if raw is not None:
            data = raw
            request_headers['Content-Type'] = content_type or 'text/csv'
        elif body is not None:
            data = json.dumps(body).encode('utf-8')
            request_headers['Content-Type'] = 'application/json'
        elif method in ('POST', 'DELETE'):
            data = b''
        request = Request(self.base + path, data=data,
                          headers=request_headers, method=method)
        log = io.StringIO()
        with redirect_stderr(log):
            try:
                response = urlopen(request, timeout=15)
            except HTTPError as exc:
                response = exc
            raw_body = response.read()
        self.last_log = log.getvalue()
        self.log_chunks.append(self.last_log)
        content = response.headers.get('Content-Type') or ''
        if raw_body and 'json' in content:
            payload = json.loads(raw_body.decode('utf-8'))
        else:
            payload = raw_body
        return response.status, payload, response.headers, raw_body

    def login(self, email, password, *, headers=None):
        status, payload, response_headers, raw = self.request(
            'POST', '/api/pilot/login',
            body={'email': email, 'password': password},
            headers=headers)
        self.assertEqual(status, 200, payload)
        self.assertNotIn(password.encode('utf-8'), raw)
        return response_headers['Set-Cookie'].split(';', 1)[0]

    def usage(self, tenant_id, *, service=None, at=FIXED_TIME):
        store = (service or self.service).usage_metering
        return store.get_usage(tenant_id, at=at)

    def counters(self, tenant_id, *, service=None):
        return self.usage(tenant_id, service=service)['counters']

    def event_counts(self, tenant_id, *, service=None):
        store = (service or self.service).usage_metering
        rows = store._db.execute(
            'SELECT metric, COUNT(*) AS n FROM pilot_usage_events'
            ' WHERE tenant_id=? GROUP BY metric', (tenant_id,)).fetchall()
        counts = {'api_calls': 0, 'documents': 0, 'exports': 0}
        for row in rows:
            counts[row['metric']] = int(row['n'])
        return counts

    def assert_log_safe(self, expected_id, expected_route, *,
                        expected_status=429, forbidden=()):
        lines = [line for line in self.last_log.splitlines()
                 if line.strip().startswith('{')]
        self.assertEqual(len(lines), 1, self.last_log)
        record = json.loads(lines[0])
        self.assertEqual(set(record), LOG_KEYS)
        self.assertEqual(record['request_id'], expected_id)
        self.assertEqual(record['route'], expected_route)
        self.assertEqual(record['status'], expected_status)
        self.assertEqual(record['error_class'], 'RateLimited')
        self.assertNotIn('\r', self.last_log)
        for marker in forbidden:
            self.assertNotIn(marker, self.last_log)

    def assert_fixed_quota_response(self, status, payload, headers, raw,
                                    expected_error, *, expected_route,
                                    structured=False, forbidden=()):
        self.assertEqual(status, 429, payload)
        self.assertIsNone(headers.get('Set-Cookie'))
        self.assertIsNone(headers.get('Retry-After'))
        request_id = headers.get('X-Request-ID')
        self.assertRegex(request_id, HEX32)
        if structured:
            self.assertEqual(set(payload), ENVELOPE_KEYS)
            self.assertEqual(payload['error_code'], 'rate_limited')
            self.assertEqual(payload['message'], 'Too many requests; retry later.')
            self.assertEqual(payload['status'], 429)
            self.assertEqual(payload['request_id'], request_id)
        else:
            self.assertEqual(set(payload), {'error', 'request_id'})
            self.assertEqual(payload['error'], expected_error)
            self.assertEqual(payload['request_id'], request_id)
        self.assertLessEqual(len(raw), 1024)
        text = raw.decode('utf-8', errors='replace')
        for marker in (*forbidden, ADMIN_A, ADMIN_B, PASSWORD_A, PASSWORD_B,
                       self.service.csrf, TOKEN, self.tenant_a, self.tenant_b):
            self.assertNotIn(marker, text)
        self.assertNotIn('Traceback', text)
        self.assert_log_safe(request_id, expected_route, forbidden=forbidden)

    def assert_no_cross_tenant_markers(self, output, *, own_tenant,
                                       other_tenant, other_email,
                                       other_site):
        text = output if isinstance(output, str) else json.dumps(
            output, sort_keys=True)
        for marker in (other_tenant, other_email, other_site):
            self.assertNotIn(marker, text)
        self.assertIn(own_tenant, text)


class PilotTenantQuotaGateTests(QuotaGateCase):
    def test_usage_counters_increment_once_per_successful_write_not_rejected(self):
        self.service.pilot_usage_limits = {
            'api_calls': None, 'documents': None, 'exports': None}
        self.cookie_a = self.login(ADMIN_A, PASSWORD_A)
        self.cookie_b = self.login(ADMIN_B, PASSWORD_B)
        self.assertEqual(self.counters(self.tenant_a),
                         {'api_calls': 1, 'documents': 0, 'exports': 0})
        self.assertEqual(self.counters(self.tenant_b),
                         {'api_calls': 1, 'documents': 0, 'exports': 0})
        self.assertEqual(self.event_counts(self.tenant_a),
                         {'api_calls': 1, 'documents': 0, 'exports': 0})
        self.assertEqual(self.event_counts(self.tenant_b),
                         {'api_calls': 1, 'documents': 0, 'exports': 0})

        # Each successful write increments api_calls exactly once (export
        # increments api_calls once and exports once, no double api count).
        status, created, _h, _r = self.request(
            'POST', '/api/pilot/readings', cookie=self.cookie_a,
            body=reading_body('synthetic-a496-manual'))
        self.assertEqual(status, 201, created)
        self.assertEqual(self.counters(self.tenant_a)['api_calls'], 2)
        self.assertEqual(self.event_counts(self.tenant_a)['api_calls'], 2)

        status, imported, _h, _r = self.request(
            'POST', '/api/pilot/readings/import',
            raw=csv_text('synthetic-a496-csv'), cookie=self.cookie_a)
        self.assertEqual(status, 201, imported)
        self.assertEqual(self.counters(self.tenant_a)['api_calls'], 3)
        self.assertEqual(self.event_counts(self.tenant_a)['api_calls'], 3)

        status, feedback, _h, _r = self.request(
            'POST', '/api/pilot/feedback', cookie=self.cookie_a,
            body={'category': 'bug', 'title': 'Synthetic A496 feedback',
                  'message': 'Synthetic A496 feedback body'})
        self.assertEqual(status, 201, feedback)
        feedback_id = feedback['feedback']['id']
        self.assertEqual(self.counters(self.tenant_a)['api_calls'], 4)

        status, feedback_update, _h, _r = self.request(
            'POST', '/api/pilot/feedback/status', cookie=self.cookie_a,
            body={'feedback_id': feedback_id, 'status': 'triaged'})
        self.assertEqual(status, 200, feedback_update)
        self.assertEqual(self.counters(self.tenant_a)['api_calls'], 5)

        status, exported, headers, raw = self.request(
            'GET', '/api/pilot/export.csv', cookie=self.cookie_a)
        self.assertEqual(status, 200, exported)
        self.assertIn('text/csv', headers.get('Content-Type', ''))
        self.assertIn(b'synthetic-a496-manual', raw)
        self.assertEqual(self.counters(self.tenant_a),
                         {'api_calls': 6, 'documents': 0, 'exports': 1})
        self.assertEqual(self.event_counts(self.tenant_a),
                         {'api_calls': 6, 'documents': 0, 'exports': 1})

        status, deleted, _h, _r = self.request(
            'DELETE', '/api/pilot/sites/synthetic-a496-manual/readings',
            cookie=self.cookie_a, body={'confirm': 'synthetic-a496-manual'})
        self.assertEqual(status, 200, deleted)
        self.assertEqual(self.counters(self.tenant_a),
                         {'api_calls': 7, 'documents': 0, 'exports': 1})

        status, invite, _h, _r = self.request(
            'POST', '/api/pilot/invites', cookie=self.cookie_a,
            body={'role': 'member'})
        self.assertEqual(status, 201, invite)
        self.assertEqual(self.counters(self.tenant_a),
                         {'api_calls': 8, 'documents': 0, 'exports': 1})

        # Rejected writes never increment any counter or event count.
        before_rejected = self.counters(self.tenant_a)
        before_events = self.event_counts(self.tenant_a)
        rejected_cases = (
            ('POST', '/api/pilot/readings',
             reading_body('synthetic-a496-bad', fuel_level_l=-1), None, 422),
            ('POST', '/api/pilot/readings/import', None,
             (CSV_HEADER + '\n' + 'synthetic-a496-badcsv,'
              + (datetime.now(timezone.utc) - timedelta(
                  hours=1)).replace(microsecond=0).isoformat()
              + ',500000,-1,4200,50000,,,\n').encode('utf-8'), 422),
            ('POST', '/api/pilot/feedback',
             {'category': 'not-a-category', 'message': 'x'}, None, 422),
            ('POST', '/api/pilot/feedback/status',
             {'feedback_id': 'missing-feedback-id', 'status': 'triaged'},
             None, 404),
            ('DELETE', '/api/pilot/sites/synthetic-a496-manual/readings',
             {'confirm': 'wrong'}, None, 422),
            ('DELETE', '/api/pilot/sites/synthetic-a496-missing/readings',
             {'confirm': 'synthetic-a496-missing'}, None, 404),
            ('POST', '/api/pilot/invites',
             {'role': 'member', 'extra': 'unsupported'}, None, 422),
        )
        for method, path, body, raw, expected_status in rejected_cases:
            with self.subTest(method=method, path=path,
                              expected_status=expected_status):
                if raw is not None:
                    status, payload, _h, _raw = self.request(
                        method, path, cookie=self.cookie_a, raw=raw)
                elif method == 'DELETE':
                    status, payload, _h, _raw = self.request(
                        method, path, cookie=self.cookie_a, body=body)
                else:
                    status, payload, _h, _raw = self.request(
                        method, path, cookie=self.cookie_a, body=body)
                self.assertEqual(status, expected_status, payload)
                self.assertEqual(self.counters(self.tenant_a), before_rejected)
                self.assertEqual(self.event_counts(self.tenant_a), before_events)

        # Tenant B's usage/events remain exactly its one login, untouched.
        self.assertEqual(self.counters(self.tenant_b),
                         {'api_calls': 1, 'documents': 0, 'exports': 0})
        self.assertEqual(self.event_counts(self.tenant_b),
                         {'api_calls': 1, 'documents': 0, 'exports': 0})
        self.assertEqual(self.service.pilot_store.export_readings(
            self.tenant_a, 'synthetic-a496-bad'), [])
        self.assertEqual(self.service.pilot_store.export_readings(
            self.tenant_b), [])

    def test_api_calls_quota_blocks_only_exceeded_tenant_and_reads_consistently(self):
        self.service.pilot_usage_limits = {
            'api_calls': 2, 'documents': None, 'exports': None}
        self.service.pilot_usage_warning_percent = 80
        self.cookie_a = self.login(ADMIN_A, PASSWORD_A)
        self.cookie_b = self.login(ADMIN_B, PASSWORD_B)
        self.assertEqual(self.counters(self.tenant_a)['api_calls'], 1)
        self.assertEqual(self.counters(self.tenant_b)['api_calls'], 1)
        a_before = self.service.pilot_quota_status(
            self.service.pilot_principal(self.cookie_a), at=FIXED_TIME)
        self.assertEqual(a_before['tenant_id'], self.tenant_a)
        self.assertEqual(a_before['quotas']['api_calls']['state'], 'ok')
        self.assertEqual(a_before['quotas']['api_calls']['remaining'], 1)

        status, created, _h, _r = self.request(
            'POST', '/api/pilot/readings', cookie=self.cookie_a,
            body=reading_body('synthetic-a496-quota-a'))
        self.assertEqual(status, 201, created)
        self.assertEqual(self.counters(self.tenant_a)['api_calls'], 2)
        a_after = self.service.pilot_quota_status(
            self.service.pilot_principal(self.cookie_a), at=FIXED_TIME)
        self.assertEqual(a_after['status'], 'exceeded')
        self.assertEqual(a_after['exceeded_metrics'], ['api_calls'])
        self.assertEqual(a_after['quotas']['api_calls']['used'], 2)
        self.assertEqual(a_after['quotas']['api_calls']['remaining'], 0)
        for forbidden in ('price', 'cost', 'currency', 'billing', 'invoice',
                          'payment', 'revenue'):
            self.assertNotIn(forbidden, json.dumps(a_after).lower())

        # Existing code contract: api_calls quota reached blocks every
        # authenticated pilot read-only GET consistently with fixed 429.
        before_counters = self.counters(self.tenant_a)
        before_events = self.event_counts(self.tenant_a)
        for path in ('/api/pilot/session', '/api/pilot/readings',
                     '/api/pilot/audit', '/api/pilot/sites'):
            with self.subTest(blocked_read=path):
                status, denied, headers, raw = self.request(
                    'GET', path, cookie=self.cookie_a)
                self.assert_fixed_quota_response(
                    status, denied, headers, raw, QUOTA_GATE_ERROR,
                    expected_route=path, forbidden=('synthetic-a496-quota-a',))
        status, denied_write, headers, raw = self.request(
            'POST', '/api/pilot/readings', cookie=self.cookie_a,
            body=reading_body('synthetic-a496-denied-write'))
        self.assert_fixed_quota_response(
            status, denied_write, headers, raw, QUOTA_GATE_ERROR,
            expected_route='/api/pilot/readings',
            forbidden=('synthetic-a496-denied-write',))
        self.assertEqual(self.counters(self.tenant_a), before_counters)
        self.assertEqual(self.event_counts(self.tenant_a), before_events)
        self.assertEqual(self.service.pilot_store.export_readings(
            self.tenant_a, 'synthetic-a496-denied-write'), [])

        # Tenant B is not blocked or affected by A's exhausted quota.
        status, session_b, _h, _r = self.request(
            'GET', '/api/pilot/session', cookie=self.cookie_b)
        self.assertEqual(status, 200, session_b)
        self.assertEqual(session_b['principal']['tenant_id'], self.tenant_b)
        status, created_b, _h, _r = self.request(
            'POST', '/api/pilot/readings', cookie=self.cookie_b,
            body=reading_body('synthetic-a496-quota-b'))
        self.assertEqual(status, 201, created_b)
        self.assertEqual(created_b['reading']['tenant_id'], self.tenant_b)
        self.assertEqual(self.counters(self.tenant_b)['api_calls'], 2)
        self.assertEqual(self.counters(self.tenant_a)['api_calls'], 2)
        b_audit = self.service.pilot_audit(
            self.service.pilot_principal(self.cookie_b))[0]
        self.assert_no_cross_tenant_markers(
            b_audit, own_tenant=self.tenant_b,
            other_tenant=self.tenant_a, other_email=ADMIN_A,
            other_site='synthetic-a496-quota-a')
        self.assertEqual(self.service.pilot_store.export_readings(
            self.tenant_a, 'synthetic-a496-quota-b'), [])
        self.assertEqual(self.service.pilot_store.export_readings(
            self.tenant_b, 'synthetic-a496-quota-a'), [])
        status, health, _h, _r = self.request('GET', '/api/health')
        self.assertEqual(status, 200, health)

    def test_exports_quota_blocks_only_exports_and_reads_other_tenant_work(self):
        self.service.pilot_usage_limits = {
            'api_calls': None, 'documents': None, 'exports': 1}
        self.cookie_a = self.login(ADMIN_A, PASSWORD_A)
        status, created_a, _h, _r = self.request(
            'POST', '/api/pilot/readings', cookie=self.cookie_a,
            body=reading_body('synthetic-a496-export-a'))
        self.assertEqual(status, 201, created_a)
        # Read-only route works at this quota contract (api_calls unlimited).
        status, session_a, _h, _r = self.request(
            'GET', '/api/pilot/session', cookie=self.cookie_a)
        self.assertEqual(status, 200, session_a)
        status, csv_a, headers, raw = self.request(
            'GET', '/api/pilot/export.csv', cookie=self.cookie_a)
        self.assertEqual(status, 200, csv_a)
        self.assertIn(b'synthetic-a496-export-a', raw)
        self.assertEqual(self.counters(self.tenant_a),
                         {'api_calls': 3, 'documents': 0, 'exports': 1})
        audit_before = self.service.pilot_store.list_audit(
            self.tenant_a, limit=500)
        events_before = self.event_counts(self.tenant_a)

        status, denied_export, denied_headers, denied_raw = self.request(
            'GET', '/api/pilot/export.csv?marker=A496_SECRET_QUERY',
            cookie=self.cookie_a)
        self.assert_fixed_quota_response(
            status, denied_export, denied_headers, denied_raw,
            EXPORT_QUOTA_ERROR, expected_route='/api/pilot/export.csv',
            forbidden=('A496_SECRET_QUERY', 'synthetic-a496-export-a'))
        self.assertNotIn('text/csv', denied_headers.get('Content-Type', ''))
        self.assertEqual(self.counters(self.tenant_a),
                         {'api_calls': 3, 'documents': 0, 'exports': 1})
        self.assertEqual(self.event_counts(self.tenant_a), events_before)
        self.assertEqual(self.service.pilot_store.list_audit(
            self.tenant_a, limit=500), audit_before)

        # With exports quota exceeded only, other read/write routes still
        # work because api_calls quota is unlimited (honest code contract).
        status, session_a2, _h, _r = self.request(
            'GET', '/api/pilot/session', cookie=self.cookie_a)
        self.assertEqual(status, 200, session_a2)
        status, readings_a, _h, _r = self.request(
            'GET', '/api/pilot/readings', cookie=self.cookie_a)
        self.assertEqual(status, 200, readings_a)
        status, created_a2, _h, _r = self.request(
            'POST', '/api/pilot/readings', cookie=self.cookie_a,
            body=reading_body('synthetic-a496-export-a2'))
        self.assertEqual(status, 201, created_a2)
        self.assertEqual(self.counters(self.tenant_a),
                         {'api_calls': 4, 'documents': 0, 'exports': 1})

        # Tenant B independent: its login/read/write/one export all work.
        self.cookie_b = self.login(ADMIN_B, PASSWORD_B)
        status, session_b, _h, _r = self.request(
            'GET', '/api/pilot/session', cookie=self.cookie_b)
        self.assertEqual(status, 200, session_b)
        status, created_b, _h, _r = self.request(
            'POST', '/api/pilot/readings', cookie=self.cookie_b,
            body=reading_body('synthetic-a496-export-b'))
        self.assertEqual(status, 201, created_b)
        status, csv_b, headers_b, raw_b = self.request(
            'GET', '/api/pilot/export.csv', cookie=self.cookie_b)
        self.assertEqual(status, 200, csv_b)
        self.assertIn(b'synthetic-a496-export-b', raw_b)
        self.assertNotIn(b'synthetic-a496-export-a', raw_b)
        self.assertEqual(self.counters(self.tenant_b),
                         {'api_calls': 3, 'documents': 0, 'exports': 1})
        status, denied_b, headers_b2, raw_b2 = self.request(
            'GET', '/api/pilot/export.csv', cookie=self.cookie_b)
        self.assert_fixed_quota_response(
            status, denied_b, headers_b2, raw_b2, EXPORT_QUOTA_ERROR,
            expected_route='/api/pilot/export.csv',
            forbidden=('synthetic-a496-export-b',))

    def test_quota_denial_fixed_structured_error_no_secret_or_state_mutation(self):
        self.service.pilot_usage_limits = {
            'api_calls': 2, 'documents': None, 'exports': 0}
        self.cookie_a = self.login(ADMIN_A, PASSWORD_A)
        status, created, _h, _r = self.request(
            'POST', '/api/pilot/readings', cookie=self.cookie_a,
            body=reading_body('synthetic-a496-denial-site'))
        self.assertEqual(status, 201, created)
        self.assertEqual(self.counters(self.tenant_a)['api_calls'], 2)
        before_counters = self.counters(self.tenant_a)
        before_events = self.event_counts(self.tenant_a)
        before_audit = self.service.pilot_store.list_audit(
            self.tenant_a, limit=500)

        # Legacy api_calls quota denial shape is fixed and secret-free.
        status, denied, headers, raw = self.request(
            'GET', '/api/pilot/session?token=A496_SECRET_QUERY',
            cookie=self.cookie_a)
        self.assert_fixed_quota_response(
            status, denied, headers, raw, QUOTA_GATE_ERROR,
            expected_route='/api/pilot/session',
            forbidden=('A496_SECRET_QUERY', ADMIN_A, self.cookie_a))

        # Opt-in structured envelope uses the same fixed 429 contract and
        # preserves a safe client correlation id in header/body/log.
        status, structured, headers, raw = self.request(
            'GET', '/api/pilot/session', cookie=self.cookie_a,
            headers={'X-AtlasIQ-Error-Envelope': 'structured',
                     'X-Request-ID': SAFE_ID})
        self.assertEqual(status, 429, structured)
        self.assertEqual(headers.get('X-Request-ID'), SAFE_ID)
        self.assertIsNone(headers.get('Set-Cookie'))
        self.assertEqual(set(structured), ENVELOPE_KEYS)
        self.assertEqual(structured, {
            'error_code': 'rate_limited',
            'message': 'Too many requests; retry later.',
            'request_id': SAFE_ID,
            'status': 429,
        })
        self.assert_log_safe(SAFE_ID, '/api/pilot/session')

        # Separate exports quota denial shape when api_calls is unlimited.
        self.service.pilot_usage_limits = {
            'api_calls': None, 'documents': None, 'exports': 0}
        status, export_denied, headers, raw = self.request(
            'GET', '/api/pilot/export.csv?marker=A496_SECRET_QUERY',
            cookie=self.cookie_a)
        self.assert_fixed_quota_response(
            status, export_denied, headers, raw, EXPORT_QUOTA_ERROR,
            expected_route='/api/pilot/export.csv',
            forbidden=('A496_SECRET_QUERY', 'synthetic-a496-denial-site'))

        # Structured envelope also wraps export quota denial safely.
        status, structured_export, headers, raw = self.request(
            'GET', '/api/pilot/export.csv', cookie=self.cookie_a,
            headers={'X-AtlasIQ-Error-Envelope': 'structured'})
        self.assertEqual(status, 429, structured_export)
        self.assertEqual(set(structured_export), ENVELOPE_KEYS)
        self.assertEqual(structured_export['error_code'], 'rate_limited')
        self.assertEqual(structured_export['message'],
                         'Too many requests; retry later.')
        self.assertEqual(structured_export['status'], 429)
        self.assert_log_safe(headers['X-Request-ID'], '/api/pilot/export.csv')

        # Denials changed no counters/events/readings/audit rows.
        self.assertEqual(self.counters(self.tenant_a), before_counters)
        self.assertEqual(self.event_counts(self.tenant_a), before_events)
        self.assertEqual(self.service.pilot_store.list_audit(
            self.tenant_a, limit=500), before_audit)
        self.assertEqual(len(self.service.pilot_store.export_readings(
            self.tenant_a, 'synthetic-a496-denial-site')), 1)


class PilotTenantQuotaRestartGateTests(unittest.TestCase):
    def _start(self, data_dir):
        service = MiningService(str(data_dir), TOKEN, auth_iterations=1000)
        service.usage_metering._now = lambda: FIXED_EPOCH
        server = ThreadingHTTPServer(('127.0.0.1', 0), service.handler())
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def stop():
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
            service.close()

        return service, server, thread, f'http://127.0.0.1:{server.server_port}', stop

    def _request(self, base, service, method, path, *, body=None, raw=None,
                 cookie=''):
        headers = {'Origin': base, 'X-AtlasIQ-Token': service.csrf}
        if cookie:
            headers['Cookie'] = cookie
        data = None
        if raw is not None:
            data = raw
            headers['Content-Type'] = 'text/csv'
        elif body is not None:
            data = json.dumps(body).encode('utf-8')
            headers['Content-Type'] = 'application/json'
        elif method in ('POST', 'DELETE'):
            data = b''
        request = Request(base + path, data=data, headers=headers, method=method)
        log = io.StringIO()
        with redirect_stderr(log):
            try:
                response = urlopen(request, timeout=15)
            except HTTPError as exc:
                response = exc
            raw_body = response.read()
        content = response.headers.get('Content-Type') or ''
        payload = (json.loads(raw_body.decode('utf-8'))
                   if raw_body and 'json' in content else raw_body)
        return response.status, payload, response.headers, raw_body, log.getvalue()

    def _login(self, base, service, email, password):
        status, payload, headers, _raw, _log = self._request(
            base, service, 'POST', '/api/pilot/login',
            body={'email': email, 'password': password})
        self.assertEqual(status, 200, payload)
        return headers['Set-Cookie'].split(';', 1)[0]

    def test_counters_and_quota_enforcement_survive_service_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            data_dir = Path(directory)
            service, _server, _thread, base, stop = self._start(data_dir)
            try:
                tenant_a = service.auth.create_tenant('Synthetic A496 Restart A')
                tenant_b = service.auth.create_tenant('Synthetic A496 Restart B')
                service.auth.create_user(tenant_a, ADMIN_A, PASSWORD_A, 'admin')
                service.auth.create_user(tenant_b, ADMIN_B, PASSWORD_B, 'admin')
                service.pilot_usage_limits = {
                    'api_calls': 3, 'documents': None, 'exports': 1}
                cookie_a = self._login(base, service, ADMIN_A, PASSWORD_A)
                cookie_b = self._login(base, service, ADMIN_B, PASSWORD_B)
                status, created, _h, _r, _l = self._request(
                    base, service, 'POST', '/api/pilot/readings',
                    body=reading_body('synthetic-a496-restart-a'),
                    cookie=cookie_a)
                self.assertEqual(status, 201, created)
                status, exported, _h, _r, _l = self._request(
                    base, service, 'GET', '/api/pilot/export.csv',
                    cookie=cookie_a)
                self.assertEqual(status, 200, exported)
                self.assertEqual(service.usage_metering.get_usage(
                    tenant_a, at=FIXED_TIME)['counters'],
                    {'api_calls': 3, 'documents': 0, 'exports': 1})
                self.assertEqual(service.usage_metering.get_usage(
                    tenant_b, at=FIXED_TIME)['counters'],
                    {'api_calls': 1, 'documents': 0, 'exports': 0})
                status, denied, _h, _r, _l = self._request(
                    base, service, 'GET', '/api/pilot/session',
                    cookie=cookie_a)
                self.assertEqual(status, 429, denied)
                self.assertEqual(denied['error'], QUOTA_GATE_ERROR)
            finally:
                stop()

            # Restart a fresh service against the same data directory; no
            # login is replayed, so any usage counted now must be persisted.
            service2, _server2, _thread2, base2, stop2 = self._start(data_dir)
            try:
                self.assertEqual(service2.usage_metering.get_usage(
                    tenant_a, at=FIXED_TIME)['counters'],
                    {'api_calls': 3, 'documents': 0, 'exports': 1})
                self.assertEqual(service2.usage_metering.get_usage(
                    tenant_b, at=FIXED_TIME)['counters'],
                    {'api_calls': 1, 'documents': 0, 'exports': 0})
                # Limits are in-memory service configuration (defaults on a
                # fresh service); re-apply the same operational limits to
                # prove persisted counters enforce quota after restart.
                service2.pilot_usage_limits = {
                    'api_calls': 3, 'documents': None, 'exports': 1}
                self.assertEqual(service2.usage_metering.get_usage(
                    tenant_a, at=FIXED_TIME)['counters'],
                    {'api_calls': 3, 'documents': 0, 'exports': 1})

                # Persisted audit/tables are accessible and quota still blocks
                # A through the existing session cookie; B still works.
                status, denied, _h, _r, _l = self._request(
                    base2, service2, 'GET', '/api/pilot/session',
                    cookie=cookie_a)
                self.assertEqual(status, 429, denied)
                self.assertEqual(denied['error'], QUOTA_GATE_ERROR)
                self.assertRegex(_h.get('X-Request-ID'), HEX32)
                self.assertEqual(denied['request_id'], _h['X-Request-ID'])
                status, session_b, _h, _r, _l = self._request(
                    base2, service2, 'GET', '/api/pilot/session',
                    cookie=cookie_b)
                self.assertEqual(status, 200, session_b)
                self.assertEqual(session_b['principal']['tenant_id'], tenant_b)
                status, created_b, _h, _r, _l = self._request(
                    base2, service2, 'POST', '/api/pilot/readings',
                    body=reading_body('synthetic-a496-restart-b'),
                    cookie=cookie_b)
                self.assertEqual(status, 201, created_b)
                self.assertEqual(service2.usage_metering.get_usage(
                    tenant_b, at=FIXED_TIME)['counters'],
                    {'api_calls': 2, 'documents': 0, 'exports': 0})
                self.assertEqual(service2.usage_metering.get_usage(
                    tenant_a, at=FIXED_TIME)['counters'],
                    {'api_calls': 3, 'documents': 0, 'exports': 1})

                # Lift api_calls quota after restart: persisted exports quota
                # still blocks A's export while read routes work again, and B
                # retains its independent one-export allowance.
                service2.pilot_usage_limits = {
                    'api_calls': None, 'documents': None, 'exports': 1}
                status, session_a, _h, _r, _l = self._request(
                    base2, service2, 'GET', '/api/pilot/session',
                    cookie=cookie_a)
                self.assertEqual(status, 200, session_a)
                status, denied_export, _h, _r, _l = self._request(
                    base2, service2, 'GET', '/api/pilot/export.csv',
                    cookie=cookie_a)
                self.assertEqual(status, 429, denied_export)
                self.assertEqual(denied_export['error'], EXPORT_QUOTA_ERROR)
                status, export_b, _h, _r, _l = self._request(
                    base2, service2, 'GET', '/api/pilot/export.csv',
                    cookie=cookie_b)
                self.assertEqual(status, 200, export_b)
                self.assertIn(b'synthetic-a496-restart-b', _r)
                self.assertNotIn(b'synthetic-a496-restart-a', _r)
                self.assertEqual(service2.usage_metering.get_usage(
                    tenant_b, at=FIXED_TIME)['counters'],
                    {'api_calls': 3, 'documents': 0, 'exports': 1})
                self.assertEqual(service2.usage_metering.get_usage(
                    tenant_a, at=FIXED_TIME)['counters'],
                    {'api_calls': 3, 'documents': 0, 'exports': 1})
            finally:
                stop2()


if __name__ == '__main__':
    unittest.main()
