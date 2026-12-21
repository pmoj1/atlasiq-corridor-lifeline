"""A375 focused synthetic tests: live pilot API wiring round 7.

Loopback HTTP auth + service calls + disposable temp SQLite only; no real
credentials, customer data, network/provider calls, sending or frontend edits.
Proves authenticated own-tenant service wiring for already-landed registries:
- A371 shift roster registry (admin writes, member reads, overlap rejection,
  touching endpoints, hours/range clipping, filters, history, isolation);
- A367 asset inspection registry (admin create/complete, member reads,
  overdue evaluation, next-due dates, history, state rules, isolation);
- A366 cost-centre budget registry (admin create/spend postings with
  idempotency, member reads, monthly cap/over-cap status, events, isolation);
- A372 fuel price registry (example-only grade allowlist, admin create/
  supersede, member reads/as-at lookup, overlap rules, history, isolation);
- A373 permit label registry (admin create/suspend/activate/revoke, member
  reads, computed expiry, expiry-due listing, label-only honesty, isolation);
- A370 fuel card registry (admin create/update/lifecycle/usage postings,
  member reads, monthly cap utilisation, card-label-only honesty, isolation);
- A374 corridor disruption registry (admin report/confirm/clear/cancel,
  member reads, active-as-of temporal queries, history, caller-label-only
  honesty, isolation);
- shared existing private pilot.sqlite3 storage (0600, no extra database
  files), legacy default route contracts unchanged, new HTTP workflow routes
  remain absent/blocked by the pinned route-inventory/OpenAPI/CLI contract
  (404 no secret logs), and fixed storage errors map to secret-free 503.
"""
from contextlib import redirect_stderr
from datetime import datetime, timedelta, timezone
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

TOKEN = 'a375-token-synthetic-do-not-leak-0001'
PASSWORD_A = 'synthetic-A375-password-alpha-7c1d'
PASSWORD_M = 'synthetic-A375-password-member-2f8b'
PASSWORD_B = 'synthetic-A375-password-beta-9e4a'
EMAIL_A = 'synthetic-a375-alpha@example.invalid'
EMAIL_M = 'synthetic-a375-member@example.invalid'
EMAIL_B = 'synthetic-a375-beta@example.invalid'
SECRET_MARKER = 'SYNTHETIC_A375_SECRET_MARKER_DO_NOT_ECHO'
BASE_UTC = datetime(2026, 1, 15, 0, 0, 0, tzinfo=timezone.utc)
BASE_EPOCH = BASE_UTC.timestamp()
BASE_ISO = BASE_UTC.isoformat()
DAY_SECONDS = 86400.0


class PilotIntegrationA375Case(unittest.TestCase):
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
        self.tenant_a = self.service.auth.create_tenant('Synthetic A375 Alpha')
        self.tenant_b = self.service.auth.create_tenant('Synthetic A375 Beta')
        self.service.auth.create_user(
            self.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        self.service.auth.create_user(
            self.tenant_a, EMAIL_M, PASSWORD_M, 'member')
        self.service.auth.create_user(
            self.tenant_b, EMAIL_B, PASSWORD_B, 'admin')
        self.secret_markers = [
            TOKEN, PASSWORD_A, PASSWORD_M, PASSWORD_B, self.service.csrf,
            self.tmp.name, SECRET_MARKER,
        ]
        self.logins = {}

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.service.close()
        self.tmp.cleanup()

    def pin_clocks(self):
        for store in (
                self.service.shift_roster, self.service.inspections,
                self.service.cost_centres, self.service.fuel_prices,
                self.service.permits, self.service.fuel_cards,
                self.service.corridor_disruptions):
            store._now = lambda: BASE_EPOCH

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

    def principals(self):
        admin_a, cookie_a = self.login(EMAIL_A, PASSWORD_A)
        member_a, cookie_m = self.login(EMAIL_M, PASSWORD_M)
        admin_b, cookie_b = self.login(EMAIL_B, PASSWORD_B)
        return (admin_a, cookie_a, member_a, cookie_m, admin_b, cookie_b)

    def assert_no_secret_text(self, value, *, extras=()):
        text = value if isinstance(value, str) else json.dumps(
            value, sort_keys=True, default=str)
        for secret in self.secret_markers + list(extras):
            if secret:
                self.assertNotIn(str(secret), text)
        for marker in ('Traceback', 'File "', 'OperationalError'):
            self.assertNotIn(marker, text)


class ShiftRosterWiringTests(PilotIntegrationA375Case):
    def test_shift_roster_create_overlap_hours_events_roles_and_isolation(self):
        admin_a, cookie_a, member_a, cookie_m, admin_b, cookie_b = (
            self.principals())
        self.pin_clocks()

        with self.assertRaises(AuthError):
            self.service.pilot_shift_roster_create_shift(
                member_a, 'SyntheticDriverOne', site_label='site-a',
                role_label='driver', shift_start=BASE_EPOCH,
                shift_end=BASE_EPOCH + 8 * 3600)
        with self.assertRaises(AuthError):
            self.service.pilot_shift_roster_create_shift(
                None, 'SyntheticDriverOne', site_label='site-a',
                role_label='driver', shift_start=BASE_EPOCH,
                shift_end=BASE_EPOCH + 8 * 3600)
        bad_time, code = self.service.pilot_shift_roster_create_shift(
            admin_a, 'SyntheticDriverOne', site_label='site-a',
            role_label='driver', shift_start=BASE_EPOCH + 100,
            shift_end=BASE_EPOCH)
        self.assertEqual(code, 422, bad_time)
        self.assert_no_secret_text(bad_time)
        zero_limit, code = self.service.pilot_shift_roster_list_shifts(
            member_a, limit=0)
        self.assertEqual(code, 422, zero_limit)
        one_range, code = self.service.pilot_shift_roster_calculate_hours(
            member_a, range_start=BASE_EPOCH)
        self.assertEqual(code, 422, one_range)

        shift, code = self.service.pilot_shift_roster_create_shift(
            admin_a, 'SyntheticDriverOne', site_label='site-a',
            role_label='driver', shift_start=BASE_EPOCH,
            shift_end=BASE_EPOCH + 8 * 3600)
        self.assertEqual(code, 201, shift)
        self.assertTrue(shift['shift_id'].startswith('shf_'))
        self.assertEqual(
            (shift['tenant_id'], shift['driver_label'], shift['site_label'],
             shift['role_label'], shift['shift_start'], shift['shift_end'],
             shift['hours'], shift['created_at'], shift['created_by']),
            (self.tenant_a, 'SyntheticDriverOne', 'site-a', 'driver',
             BASE_EPOCH, BASE_EPOCH + 8 * 3600, 8.0, BASE_EPOCH, EMAIL_A))
        self.assert_no_secret_text(shift)
        shift_id = shift['shift_id']

        overlap, code = self.service.pilot_shift_roster_create_shift(
            admin_a, 'syntheticdriverone', site_label='site-b',
            role_label='supervisor', shift_start=BASE_EPOCH + 7 * 3600,
            shift_end=BASE_EPOCH + 9 * 3600)
        self.assertEqual(code, 409, overlap)
        self.assertEqual(
            overlap, {'error': 'Shift overlaps an existing shift for this driver'})
        self.assert_no_secret_text(overlap)
        touching, code = self.service.pilot_shift_roster_create_shift(
            admin_a, 'SyntheticDriverOne', site_label='site-a',
            role_label='driver', shift_start=BASE_EPOCH + 8 * 3600,
            shift_end=BASE_EPOCH + 16 * 3600)
        self.assertEqual(code, 201, touching)
        other_driver, code = self.service.pilot_shift_roster_create_shift(
            admin_a, 'SyntheticDriverTwo', site_label='site-a',
            role_label='driver', shift_start=BASE_EPOCH + 3600,
            shift_end=BASE_EPOCH + 4 * 3600)
        self.assertEqual(code, 201, other_driver)

        got, code = self.service.pilot_shift_roster_get_shift(
            member_a, shift_id)
        self.assertEqual((code, got), (200, shift))
        listed, code = self.service.pilot_shift_roster_list_shifts(
            member_a, site_label='site-a')
        self.assertEqual((code, listed['count']), (200, 3))
        self.assertEqual(
            [item['shift_id'] for item in listed['items']],
            [shift_id, other_driver['shift_id'], touching['shift_id']])
        filtered, code = self.service.pilot_shift_roster_list_shifts(
            member_a, driver_label='syntheticdriverone', role_label='driver')
        self.assertEqual((code, filtered['count']), (200, 2))
        overlaps, code = self.service.pilot_shift_roster_overlapping_shifts(
            member_a, 'SyntheticDriverOne', shift_start=BASE_EPOCH + 7 * 3600,
            shift_end=BASE_EPOCH + 9 * 3600)
        self.assertEqual((code, overlaps['count']), (200, 2))
        self.assertEqual(
            [item['shift_id'] for item in overlaps['items']],
            [shift_id, touching['shift_id']])

        hours, code = self.service.pilot_shift_roster_calculate_hours(
            member_a, driver_label='SyntheticDriverOne')
        self.assertEqual(
            (code, hours['shift_count'], hours['total_hours']),
            (200, 2, 16.0))
        clipped, code = self.service.pilot_shift_roster_calculate_hours(
            member_a, driver_label='SyntheticDriverOne',
            range_start=BASE_EPOCH + 6 * 3600,
            range_end=BASE_EPOCH + 10 * 3600)
        self.assertEqual(
            (code, clipped['shift_count'], clipped['total_hours']),
            (200, 2, 4.0))
        self.assertEqual(
            [(item['counted_start'], item['counted_end'],
              item['counted_hours']) for item in clipped['items']],
            [(BASE_EPOCH + 6 * 3600, BASE_EPOCH + 8 * 3600, 2.0),
             (BASE_EPOCH + 8 * 3600, BASE_EPOCH + 10 * 3600, 2.0)])
        events, code = self.service.pilot_shift_roster_list_events(
            member_a, shift_id=shift_id)
        self.assertEqual((code, events['count']), (200, 1))
        self.assertEqual(events['items'][0]['action'], 'shift_created')
        self.assertEqual(events['items'][0]['actor'], EMAIL_A)
        invalid_events, code = self.service.pilot_shift_roster_list_events(
            member_a, limit=0)
        self.assertEqual(code, 422, invalid_events)

        # Tenant B is isolated; same labels/times are independently allowed.
        b_list, code = self.service.pilot_shift_roster_list_shifts(admin_b)
        self.assertEqual((code, b_list['count']), (200, 0))
        b_get, code = self.service.pilot_shift_roster_get_shift(
            admin_b, shift_id)
        self.assertEqual(code, 404, b_get)
        b_overlaps, code = self.service.pilot_shift_roster_overlapping_shifts(
            admin_b, 'SyntheticDriverOne', shift_start=BASE_EPOCH,
            shift_end=BASE_EPOCH + 8 * 3600)
        self.assertEqual((code, b_overlaps['count']), (200, 0))
        b_hours, code = self.service.pilot_shift_roster_calculate_hours(
            admin_b)
        self.assertEqual((code, b_hours['total_hours']), (200, 0.0))
        b_events, code = self.service.pilot_shift_roster_list_events(admin_b)
        self.assertEqual((code, b_events['count']), (200, 0))
        b_shift, code = self.service.pilot_shift_roster_create_shift(
            admin_b, 'SyntheticDriverOne', site_label='site-a',
            role_label='driver', shift_start=BASE_EPOCH,
            shift_end=BASE_EPOCH + 8 * 3600)
        self.assertEqual(
            (code, b_shift['tenant_id'], b_shift['driver_label']),
            (201, self.tenant_b, 'SyntheticDriverOne'))
        self.assertNotEqual(b_shift['shift_id'], shift_id)
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_a, action='shift_roster_shift_created')), 3)
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_b, action='shift_roster_shift_created')), 1)


class InspectionWiringTests(PilotIntegrationA375Case):
    def test_inspection_create_complete_overdue_history_roles_and_isolation(self):
        admin_a, cookie_a, member_a, cookie_m, admin_b, cookie_b = (
            self.principals())
        self.pin_clocks()

        with self.assertRaises(AuthError):
            self.service.pilot_inspections_create_inspection(
                member_a, asset_label='asset-1', asset_kind='tank',
                inspection_type_label='visual', due_date='2026-01-20',
                interval_days=30)
        bad_kind, code = self.service.pilot_inspections_create_inspection(
            admin_a, asset_label='asset-1', asset_kind='customer',
            inspection_type_label='visual', due_date='2026-01-20',
            interval_days=30)
        self.assertEqual(code, 422, bad_kind)
        secret_inspector, code = self.service.pilot_inspections_create_inspection(
            admin_a, asset_label='asset-1', asset_kind='tank',
            inspection_type_label='visual', due_date='2026-01-20',
            interval_days=30, completed_date='2026-01-15', result='pass',
            inspector_label='token=' + SECRET_MARKER)
        self.assertEqual(code, 422, secret_inspector)
        self.assert_no_secret_text(secret_inspector)
        partial, code = self.service.pilot_inspections_create_inspection(
            admin_a, asset_label='asset-1', asset_kind='tank',
            inspection_type_label='visual', due_date='2026-01-20',
            interval_days=30, completed_date='2026-01-15')
        self.assertEqual(code, 422, partial)

        created, code = self.service.pilot_inspections_create_inspection(
            admin_a, asset_label='asset-1', asset_kind='tank',
            inspection_type_label='visual', due_date='2026-01-10',
            interval_days=30)
        self.assertEqual(code, 201, created)
        self.assertTrue(created['inspection_id'].startswith('insp_'))
        self.assertEqual(
            (created['tenant_id'], created['asset_label'], created['asset_kind'],
             created['inspection_type_label'], created['due_date'],
             created['interval_days'], created['status'],
             created['is_completed'], created['is_overdue'],
             created['days_overdue'], created['completed_date'],
             created['result'], created['inspector_label'],
             created['next_due_date'], created['revision'],
             created['created_by'], created['external_calls']),
            (self.tenant_a, 'asset-1', 'tank', 'visual', '2026-01-10', 30,
             'pending', False, True, 5, None, None, None, None, 1, EMAIL_A, 0))
        self.assertTrue(created['created_at'].startswith('2026-01-15T00:00:00'))
        self.assert_no_secret_text(created)
        inspection_id = created['inspection_id']

        got, code = self.service.pilot_inspections_get_inspection(
            member_a, inspection_id)
        self.assertEqual((code, got), (200, created))
        listed, code = self.service.pilot_inspections_list_inspections(
            member_a, overdue=True)
        self.assertEqual((code, listed['count']), (200, 1))
        self.assertEqual(listed['items'][0], created)
        filtered, code = self.service.pilot_inspections_list_inspections(
            member_a, status='pending', asset_kind='tank',
            asset_label='asset-1', inspection_type_label='visual')
        self.assertEqual((code, filtered['count']), (200, 1))
        none_filtered, code = self.service.pilot_inspections_list_inspections(
            member_a, status='completed')
        self.assertEqual((code, none_filtered['count']), (200, 0))
        overdue, code = self.service.pilot_inspections_overdue_inspections(
            member_a)
        self.assertEqual((code, overdue['count']), (200, 1))
        invalid_limit, code = self.service.pilot_inspections_list_inspections(
            member_a, limit=0)
        self.assertEqual(code, 422, invalid_limit)
        invalid_overdue, code = self.service.pilot_inspections_list_inspections(
            member_a, overdue='yes')
        self.assertEqual(code, 422, invalid_overdue)

        completed, code = self.service.pilot_inspections_complete_inspection(
            admin_a, inspection_id, completed_date='2026-01-15',
            result='pass', inspector_label='Synthetic Inspector 1')
        self.assertEqual(code, 200, completed)
        self.assertEqual(
            (completed['status'], completed['is_completed'],
             completed['is_overdue'], completed['days_overdue'],
             completed['completed_date'], completed['result'],
             completed['inspector_label'], completed['next_due_date'],
             completed['revision'], completed['updated_by'],
             completed['completed_by'], completed['external_calls']),
            ('completed', True, False, 0, '2026-01-15', 'pass',
             'Synthetic Inspector 1', '2026-02-14', 2, EMAIL_A, EMAIL_A, 0))
        self.assertTrue(completed['completed_at'].startswith('2026-01-15T00:00:00'))
        self.assert_no_secret_text(completed)
        with self.assertRaises(AuthError):
            self.service.pilot_inspections_complete_inspection(
                member_a, inspection_id, completed_date='2026-01-15',
                result='pass', inspector_label='Synthetic Inspector 1')
        repeat, code = self.service.pilot_inspections_complete_inspection(
            admin_a, inspection_id, completed_date='2026-01-15',
            result='pass', inspector_label='Synthetic Inspector 1')
        self.assertEqual(
            (code, repeat), (409, {'error': 'Inspection is already completed'}))
        bad_result, code = self.service.pilot_inspections_complete_inspection(
            admin_a, 'insp_' + '0' * 24, completed_date='2026-01-15',
            result='maybe', inspector_label='Synthetic Inspector 1')
        self.assertEqual(code, 422, bad_result)
        missing, code = self.service.pilot_inspections_complete_inspection(
            admin_a, 'insp_' + '0' * 24, completed_date='2026-01-15',
            result='pass', inspector_label='Synthetic Inspector 1')
        self.assertEqual(code, 404, missing)
        history, code = self.service.pilot_inspections_list_history(
            member_a)
        self.assertEqual(
            (code, [row['action'] for row in history['items']]),
            (200, ['created', 'completed']))
        completed_history, code = self.service.pilot_inspections_list_history(
            member_a, action='completed')
        self.assertEqual((code, completed_history['count']), (200, 1))
        inspection_history, code = self.service.pilot_inspections_get_history(
            member_a, inspection_id)
        self.assertEqual((code, inspection_history['count']), (200, 2))

        # Tenant B isolation and independent own-tenant inspection.
        b_list, code = self.service.pilot_inspections_list_inspections(admin_b)
        self.assertEqual((code, b_list['count']), (200, 0))
        b_get, code = self.service.pilot_inspections_get_inspection(
            admin_b, inspection_id)
        self.assertEqual(code, 404, b_get)
        b_overdue, code = self.service.pilot_inspections_overdue_inspections(
            admin_b)
        self.assertEqual((code, b_overdue['count']), (200, 0))
        b_history, code = self.service.pilot_inspections_get_history(
            admin_b, inspection_id)
        self.assertEqual((code, b_history['count']), (200, 0))
        b_missing, code = self.service.pilot_inspections_complete_inspection(
            admin_b, inspection_id, completed_date='2026-01-15',
            result='pass', inspector_label='Synthetic Inspector 2')
        self.assertEqual(code, 404, b_missing)
        b_created, code = self.service.pilot_inspections_create_inspection(
            admin_b, asset_label='asset-1', asset_kind='tank',
            inspection_type_label='visual', due_date='2026-01-10',
            interval_days=30)
        self.assertEqual(
            (code, b_created['tenant_id'], b_created['status']),
            (201, self.tenant_b, 'pending'))
        self.assertNotEqual(b_created['inspection_id'], inspection_id)
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_a, action='inspection_created')), 1)
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_a, action='inspection_completed')), 1)
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_b, action='inspection_created')), 1)
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_b, action='inspection_completed')), 0)


class CostCentreWiringTests(PilotIntegrationA375Case):
    def test_cost_centre_create_spend_idempotency_budget_events_roles_isolation(self):
        admin_a, cookie_a, member_a, cookie_m, admin_b, cookie_b = (
            self.principals())
        self.pin_clocks()

        with self.assertRaises(AuthError):
            self.service.pilot_cost_centres_create_cost_centre(
                member_a, label='CC-1', site_label='site-1',
                currency_code='AUD', monthly_cap_minor=100000)
        bad_currency, code = self.service.pilot_cost_centres_create_cost_centre(
            admin_a, label='CC-1', site_label='site-1', currency_code='CAD',
            monthly_cap_minor=100000)
        self.assertEqual(code, 422, bad_currency)
        bad_cap, code = self.service.pilot_cost_centres_create_cost_centre(
            admin_a, label='CC-1', site_label='site-1', currency_code='AUD',
            monthly_cap_minor=0)
        self.assertEqual(code, 422, bad_cap)
        secret_label, code = self.service.pilot_cost_centres_create_cost_centre(
            admin_a, label='token=' + SECRET_MARKER, site_label='site-1',
            currency_code='AUD', monthly_cap_minor=100000)
        self.assertEqual(code, 422, secret_label)
        self.assert_no_secret_text(secret_label)
        self.assert_no_secret_text(bad_currency)

        cost_centre, code = self.service.pilot_cost_centres_create_cost_centre(
            admin_a, label='CC-1', site_label='site-1', currency_code='AUD',
            monthly_cap_minor=100000)
        self.assertEqual(code, 201, cost_centre)
        self.assertTrue(cost_centre['cost_centre_id'].startswith('cc_'))
        self.assertEqual(
            (cost_centre['tenant_id'], cost_centre['label'],
             cost_centre['site_label'], cost_centre['currency_code'],
             cost_centre['monthly_cap_minor'], cost_centre['created_by']),
            (self.tenant_a, 'CC-1', 'site-1', 'AUD', 100000, EMAIL_A))
        self.assertTrue(cost_centre['created_at'].startswith('2026-01-15T00:00:00'))
        self.assert_no_secret_text(cost_centre)
        cost_centre_id = cost_centre['cost_centre_id']
        duplicate, code = self.service.pilot_cost_centres_create_cost_centre(
            admin_a, label='cc-1', site_label='site-2', currency_code='AUD',
            monthly_cap_minor=5000)
        self.assertEqual(code, 409, duplicate)
        self.assert_no_secret_text(duplicate)

        got, code = self.service.pilot_cost_centres_get_cost_centre(
            member_a, cost_centre_id)
        self.assertEqual((code, got), (200, cost_centre))
        listed, code = self.service.pilot_cost_centres_list_cost_centres(
            member_a, site_label='site-1', currency_code='AUD')
        self.assertEqual((code, listed['count']), (200, 1))
        self.assertEqual(listed['items'][0], cost_centre)
        invalid_list, code = self.service.pilot_cost_centres_list_cost_centres(
            member_a, limit=0)
        self.assertEqual(code, 422, invalid_list)

        with self.assertRaises(AuthError):
            self.service.pilot_cost_centres_post_spend(
                member_a, cost_centre_id, idempotency_key='key-1',
                period_key='2026-01', amount_minor=5000)
        posting, code = self.service.pilot_cost_centres_post_spend(
            admin_a, cost_centre_id, idempotency_key='key-1',
            period_key='2026-01', amount_minor=5000)
        self.assertEqual(code, 201, posting)
        self.assertTrue(posting['posting_id'].startswith('csp_'))
        self.assertEqual(
            (posting['tenant_id'], posting['cost_centre_id'],
             posting['idempotency_key'], posting['period_key'],
             posting['currency_code'], posting['amount_minor'],
             posting['posted_by'], posting['posted'],
             posting['idempotent_replay']),
            (self.tenant_a, cost_centre_id, 'key-1', '2026-01', 'AUD', 5000,
             EMAIL_A, True, False))
        self.assert_no_secret_text(posting)
        posting_id = posting['posting_id']
        replay, code = self.service.pilot_cost_centres_post_spend(
            admin_a, cost_centre_id, idempotency_key='key-1',
            period_key='2026-01', amount_minor=5000)
        self.assertEqual(
            (code, replay['posting_id'], replay['posted'],
             replay['idempotent_replay']),
            (200, posting_id, False, True))
        conflict, code = self.service.pilot_cost_centres_post_spend(
            admin_a, cost_centre_id, idempotency_key='key-1',
            period_key='2026-01', amount_minor=5001)
        self.assertEqual(code, 409, conflict)
        self.assert_no_secret_text(conflict)
        second, code = self.service.pilot_cost_centres_post_spend(
            admin_a, cost_centre_id, idempotency_key='key-2',
            period_key='2026-01', amount_minor=96000)
        self.assertEqual(code, 201, second)
        zero_spend, code = self.service.pilot_cost_centres_post_spend(
            admin_a, cost_centre_id, idempotency_key='key-3',
            period_key='2026-02', amount_minor=0)
        self.assertEqual(code, 201, zero_spend)

        stored_posting, code = self.service.pilot_cost_centres_get_posting(
            member_a, posting_id)
        self.assertEqual((code, stored_posting), (200, {
            key: value for key, value in posting.items()
            if key not in ('posted', 'idempotent_replay')}))
        postings, code = self.service.pilot_cost_centres_list_postings(
            member_a, cost_centre_id, period_key='2026-01')
        self.assertEqual((code, postings['count']), (200, 2))
        status, code = self.service.pilot_cost_centres_budget_status(
            member_a, cost_centre_id, period_key='2026-01')
        self.assertEqual(code, 200, status)
        self.assertEqual(
            (status['tenant_id'], status['cost_centre_id'], status['period_key'],
             status['monthly_cap_minor'], status['posting_count'],
             status['spent_minor'], status['remaining_minor'],
             status['over_cap_minor'], status['is_over_cap'],
             status['is_at_cap'], status['within_cap'], status['result'],
             status['utilisation_basis_points'], status['utilisation_percent']),
            (self.tenant_a, cost_centre_id, '2026-01', 100000, 2, 101000, 0,
             1000, True, False, False, 'over_cap', 10100, 101.0))
        statuses, code = self.service.pilot_cost_centres_list_budget_statuses(
            member_a, period_key='2026-01', over_cap=True)
        self.assertEqual((code, statuses['count']), (200, 1))
        within, code = self.service.pilot_cost_centres_list_budget_statuses(
            member_a, period_key='2026-01', over_cap=False)
        self.assertEqual((code, within['count']), (200, 0))
        invalid_over_cap, code = self.service.pilot_cost_centres_list_budget_statuses(
            member_a, over_cap='yes')
        self.assertEqual(code, 422, invalid_over_cap)
        events, code = self.service.pilot_cost_centres_list_events(
            member_a, cost_centre_id=cost_centre_id)
        self.assertEqual(
            (code, events['count'],
             [row['action'] for row in events['items']]),
            (200, 4, ['cost_centre_created', 'spend_posted', 'spend_posted',
                      'spend_posted']))
        filtered_events, code = self.service.pilot_cost_centres_list_events(
            member_a, action='spend_posted')
        self.assertEqual((code, filtered_events['count']), (200, 3))

        # Tenant B isolation and independent own-tenant cost centre/key.
        b_list, code = self.service.pilot_cost_centres_list_cost_centres(
            admin_b)
        self.assertEqual((code, b_list['count']), (200, 0))
        b_get, code = self.service.pilot_cost_centres_get_cost_centre(
            admin_b, cost_centre_id)
        self.assertEqual(code, 404, b_get)
        b_posting, code = self.service.pilot_cost_centres_get_posting(
            admin_b, posting_id)
        self.assertEqual(code, 404, b_posting)
        b_spend, code = self.service.pilot_cost_centres_post_spend(
            admin_b, cost_centre_id, idempotency_key='key-1',
            period_key='2026-01', amount_minor=5000)
        self.assertEqual(code, 404, b_spend)
        b_status, code = self.service.pilot_cost_centres_budget_status(
            admin_b, cost_centre_id, period_key='2026-01')
        self.assertEqual(code, 404, b_status)
        b_events, code = self.service.pilot_cost_centres_list_events(admin_b)
        self.assertEqual((code, b_events['count']), (200, 0))
        b_create, code = self.service.pilot_cost_centres_create_cost_centre(
            admin_b, label='CC-1', site_label='site-1', currency_code='AUD',
            monthly_cap_minor=20000)
        self.assertEqual(
            (code, b_create['tenant_id'], b_create['label']),
            (201, self.tenant_b, 'CC-1'))
        b_own_spend, code = self.service.pilot_cost_centres_post_spend(
            admin_b, b_create['cost_centre_id'], idempotency_key='key-1',
            period_key='2026-01', amount_minor=5000)
        self.assertEqual(
            (code, b_own_spend['tenant_id'], b_own_spend['cost_centre_id']),
            (201, self.tenant_b, b_create['cost_centre_id']))
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_a, action='cost_centre_created')), 1)
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_a, action='cost_centre_spend_posted')), 3)
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_b, action='cost_centre_created')), 1)
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_b, action='cost_centre_spend_posted')), 1)


class FuelPriceWiringTests(PilotIntegrationA375Case):
    def test_fuel_price_allowlist_create_overlap_supersede_as_at_history_isolation(self):
        admin_a, cookie_a, member_a, cookie_m, admin_b, cookie_b = (
            self.principals())
        self.pin_clocks()

        allowlist, code = self.service.pilot_fuel_prices_allowlist(member_a)
        self.assertEqual(code, 200, allowlist)
        self.assertIn('example-grade-alpha', allowlist['allowed_fuel_grades'])
        self.assertIs(allowlist['allowlist_example_only'], True)
        self.assertEqual(allowlist['allowlist_label'],
                         'example-only-not-a-customer-commitment')
        self.assertIn('Synthetic example', allowlist['allowlist_notice'])
        self.assert_no_secret_text(allowlist)

        with self.assertRaises(AuthError):
            self.service.pilot_fuel_prices_create_price(
                member_a, site_label='site-1', supplier_label='sup-1',
                fuel_grade='example-grade-alpha', price_minor_per_litre=150,
                effective_from='2026-01-01T00:00:00+00:00',
                effective_to='2026-02-01T00:00:00+00:00')
        bad_grade, code = self.service.pilot_fuel_prices_create_price(
            admin_a, site_label='site-1', supplier_label='sup-1',
            fuel_grade='diesel', price_minor_per_litre=150,
            effective_from='2026-01-01T00:00:00+00:00',
            effective_to='2026-02-01T00:00:00+00:00')
        self.assertEqual(code, 422, bad_grade)
        float_price, code = self.service.pilot_fuel_prices_create_price(
            admin_a, site_label='site-1', supplier_label='sup-1',
            fuel_grade='example-grade-alpha', price_minor_per_litre=1.5,
            effective_from='2026-01-01T00:00:00+00:00',
            effective_to='2026-02-01T00:00:00+00:00')
        self.assertEqual(code, 422, float_price)
        secret_reason, code = self.service.pilot_fuel_prices_create_price(
            admin_a, site_label='site-1', supplier_label='sup-1',
            fuel_grade='example-grade-alpha', price_minor_per_litre=150,
            effective_from='2026-01-01T00:00:00+00:00',
            effective_to='2026-02-01T00:00:00+00:00',
            reason='token=' + SECRET_MARKER)
        self.assertEqual(code, 422, secret_reason)
        self.assert_no_secret_text(secret_reason)

        price, code = self.service.pilot_fuel_prices_create_price(
            admin_a, site_label='site-1', supplier_label='sup-1',
            fuel_grade='example-grade-alpha', price_minor_per_litre=150,
            effective_from='2026-01-01T00:00:00+00:00',
            effective_to='2026-02-01T00:00:00+00:00',
            reason='Synthetic example rate')
        self.assertEqual(code, 201, price)
        self.assertTrue(price['price_id'].startswith('fpr_'))
        self.assertEqual(
            (price['tenant_id'], price['site_label'], price['supplier_label'],
             price['fuel_grade'], price['price_minor_per_litre'],
             price['status'], price['is_active'], price['is_superseded'],
             price['revision'], price['created_by'],
             price['fuel_grade_allowlist_example_only'],
             price['price_source'], price['market_data_fetched'],
             price['external_calls']),
            (self.tenant_a, 'site-1', 'sup-1', 'example-grade-alpha', 150,
             'active', True, False, 1, EMAIL_A, True,
             'caller_supplied_synthetic', False, 0))
        self.assertTrue(price['effective_from'].startswith('2026-01-01T00:00:00'))
        self.assertTrue(price['effective_to'].startswith('2026-02-01T00:00:00'))
        self.assert_no_secret_text(price)
        price_id = price['price_id']

        overlap, code = self.service.pilot_fuel_prices_create_price(
            admin_a, site_label='site-1', supplier_label='sup-1',
            fuel_grade='example-grade-alpha', price_minor_per_litre=155,
            effective_from='2026-01-15T00:00:00+00:00',
            effective_to='2026-02-15T00:00:00+00:00')
        self.assertEqual(code, 409, overlap)
        self.assert_no_secret_text(overlap)
        overlapping_other, code = self.service.pilot_fuel_prices_create_price(
            admin_a, site_label='site-2', supplier_label='sup-1',
            fuel_grade='example-grade-alpha', price_minor_per_litre=155,
            effective_from='2026-01-15T00:00:00+00:00',
            effective_to='2026-02-15T00:00:00+00:00')
        self.assertEqual(code, 201, overlapping_other)
        touching, code = self.service.pilot_fuel_prices_create_price(
            admin_a, site_label='site-1', supplier_label='sup-1',
            fuel_grade='example-grade-alpha', price_minor_per_litre=140,
            effective_from='2026-02-01T00:00:00+00:00',
            effective_to='2026-03-01T00:00:00+00:00')
        self.assertEqual(code, 201, touching)

        got, code = self.service.pilot_fuel_prices_get_price(
            member_a, price_id)
        self.assertEqual((code, got), (200, price))
        listed, code = self.service.pilot_fuel_prices_list_prices(
            member_a, site_label='site-1', supplier_label='sup-1',
            fuel_grade='example-grade-alpha', status='active')
        self.assertEqual((code, listed['count']), (200, 2))
        invalid_list, code = self.service.pilot_fuel_prices_list_prices(
            member_a, limit=0)
        self.assertEqual(code, 422, invalid_list)
        as_at, code = self.service.pilot_fuel_prices_price_as_at(
            member_a, site_label='site-1', supplier_label='sup-1',
            fuel_grade='example-grade-alpha', at=BASE_ISO)
        self.assertEqual((code, as_at['price']['price_id']), (200, price_id))
        no_match, code = self.service.pilot_fuel_prices_price_as_at(
            member_a, site_label='site-1', supplier_label='sup-1',
            fuel_grade='example-grade-alpha', at='2025-12-31T00:00:00+00:00')
        self.assertEqual((code, no_match), (200, {'price': None}))

        with self.assertRaises(AuthError):
            self.service.pilot_fuel_prices_supersede_price(
                member_a, price_id, price_minor_per_litre=160)
        replacement, code = self.service.pilot_fuel_prices_supersede_price(
            admin_a, price_id, price_minor_per_litre=160,
            effective_from='2026-01-10T00:00:00+00:00',
            effective_to='2026-02-01T00:00:00+00:00',
            reason='Synthetic replacement rate')
        self.assertEqual(code, 201, replacement)
        self.assertEqual(
            (replacement['price_minor_per_litre'], replacement['status'],
             replacement['supersedes'], replacement['revision']),
            (160, 'active', [price_id], 1))
        self.assertTrue(replacement['effective_from'].startswith('2026-01-10T00:00:00'))
        self.assertTrue(replacement['effective_to'].startswith('2026-02-01T00:00:00'))
        old, code = self.service.pilot_fuel_prices_get_price(
            member_a, price_id)
        self.assertEqual(
            (code, old['status'], old['is_superseded'], old['revision'],
             old['superseded_by']),
            (200, 'superseded', True, 2, replacement['price_id']))
        supersede_again, code = self.service.pilot_fuel_prices_supersede_price(
            admin_a, price_id, price_minor_per_litre=170)
        self.assertEqual(code, 409, supersede_again)
        missing, code = self.service.pilot_fuel_prices_supersede_price(
            admin_a, 'fpr_' + '0' * 24, price_minor_per_litre=170)
        self.assertEqual(code, 404, missing)
        after_supersede, code = self.service.pilot_fuel_prices_price_as_at(
            member_a, site_label='site-1', supplier_label='sup-1',
            fuel_grade='example-grade-alpha', at=BASE_ISO)
        self.assertEqual(
            (code, after_supersede['price']['price_id'],
             after_supersede['price']['price_minor_per_litre']),
            (200, replacement['price_id'], 160))
        touching_as_at, code = self.service.pilot_fuel_prices_price_as_at(
            member_a, site_label='site-1', supplier_label='sup-1',
            fuel_grade='example-grade-alpha', at='2026-02-01T00:00:00+00:00')
        self.assertEqual(
            (code, touching_as_at['price']['price_id']),
            (200, touching['price_id']))
        history, code = self.service.pilot_fuel_prices_list_history(member_a)
        self.assertEqual(
            (code, history['count'],
             [row['action'] for row in history['items']]),
            (200, 5, ['created', 'created', 'created', 'superseded',
                      'created']))
        superseded_history, code = self.service.pilot_fuel_prices_list_history(
            member_a, price_id=price_id, action='superseded')
        self.assertEqual((code, superseded_history['count']), (200, 1))
        invalid_history, code = self.service.pilot_fuel_prices_list_history(
            member_a, limit=0)
        self.assertEqual(code, 422, invalid_history)

        # Tenant B isolation and independent own-tenant price scope.
        b_list, code = self.service.pilot_fuel_prices_list_prices(admin_b)
        self.assertEqual((code, b_list['count']), (200, 0))
        b_get, code = self.service.pilot_fuel_prices_get_price(
            admin_b, price_id)
        self.assertEqual(code, 404, b_get)
        b_as_at, code = self.service.pilot_fuel_prices_price_as_at(
            admin_b, site_label='site-1', supplier_label='sup-1',
            fuel_grade='example-grade-alpha', at=BASE_ISO)
        self.assertEqual((code, b_as_at), (200, {'price': None}))
        b_history, code = self.service.pilot_fuel_prices_list_history(admin_b)
        self.assertEqual((code, b_history['count']), (200, 0))
        b_price, code = self.service.pilot_fuel_prices_create_price(
            admin_b, site_label='site-1', supplier_label='sup-1',
            fuel_grade='example-grade-alpha', price_minor_per_litre=150,
            effective_from='2026-01-01T00:00:00+00:00',
            effective_to='2026-02-01T00:00:00+00:00')
        self.assertEqual(
            (code, b_price['tenant_id'], b_price['status']),
            (201, self.tenant_b, 'active'))
        self.assertNotEqual(b_price['price_id'], price_id)
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_a, action='fuel_price_created')), 3)
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_a, action='fuel_price_superseded')), 1)
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_b, action='fuel_price_created')), 1)


class PermitWiringTests(PilotIntegrationA375Case):
    def test_permit_create_lifecycle_expiry_due_history_roles_isolation(self):
        admin_a, cookie_a, member_a, cookie_m, admin_b, cookie_b = (
            self.principals())
        self.pin_clocks()

        with self.assertRaises(AuthError):
            self.service.pilot_permits_create_permit(
                member_a, permit_type_label='example-type', subject_kind='site',
                subject_label='site-1', issued_date='2026-01-01',
                expiry_date='2026-02-01')
        bad_kind, code = self.service.pilot_permits_create_permit(
            admin_a, permit_type_label='example-type', subject_kind='customer',
            subject_label='site-1', issued_date='2026-01-01',
            expiry_date='2026-02-01')
        self.assertEqual(code, 422, bad_kind)
        bad_order, code = self.service.pilot_permits_create_permit(
            admin_a, permit_type_label='example-type', subject_kind='site',
            subject_label='site-1', issued_date='2026-02-01',
            expiry_date='2026-01-01')
        self.assertEqual(code, 422, bad_order)
        secret_label, code = self.service.pilot_permits_create_permit(
            admin_a, permit_type_label='example-type', subject_kind='site',
            subject_label='token=' + SECRET_MARKER,
            issued_date='2026-01-01', expiry_date='2026-02-01')
        self.assertEqual(code, 422, secret_label)
        self.assert_no_secret_text(secret_label)
        invalid_list, code = self.service.pilot_permits_list_permits(
            member_a, limit=0)
        self.assertEqual(code, 422, invalid_list)

        permit, code = self.service.pilot_permits_create_permit(
            admin_a, permit_type_label='example-type', subject_kind='site',
            subject_label='site-1', issued_date='2026-01-01',
            expiry_date='2026-02-01')
        self.assertEqual(code, 201, permit)
        self.assertTrue(permit['permit_id'].startswith('pmt_'))
        self.assertEqual(
            (permit['tenant_id'], permit['permit_type_label'],
             permit['subject_kind'], permit['subject_label'],
             permit['issued_date'], permit['expiry_date'], permit['status'],
             permit['is_active'], permit['is_suspended'],
             permit['is_expired'], permit['is_revoked'],
             permit['days_until_expiry'], permit['revision'],
             permit['created_by'], permit['labels_only'],
             permit['real_permit_verified'], permit['external_calls']),
            (self.tenant_a, 'example-type', 'site', 'site-1', '2026-01-01',
             '2026-02-01', 'active', True, False, False, False, 17, 1,
             EMAIL_A, True, False, 0))
        self.assertIn('not evidence', permit['label_only_notice'])
        self.assertTrue(permit['evaluated_at'].startswith('2026-01-15T00:00:00'))
        self.assert_no_secret_text(permit)
        permit_id = permit['permit_id']

        got, code = self.service.pilot_permits_get_permit(member_a, permit_id)
        self.assertEqual((code, got), (200, permit))
        listed, code = self.service.pilot_permits_list_permits(
            member_a, status='active', subject_kind='site',
            subject_label='site-1', permit_type_label='example-type')
        self.assertEqual((code, listed['count']), (200, 1))
        self.assertEqual(listed['items'][0], permit)

        with self.assertRaises(AuthError):
            self.service.pilot_permits_suspend_permit(member_a, permit_id)
        suspended, code = self.service.pilot_permits_suspend_permit(
            admin_a, permit_id, reason='Synthetic suspension')
        self.assertEqual(
            (code, suspended['status'], suspended['is_suspended'],
             suspended['revision']),
            (200, 'suspended', True, 2))
        suspended_again, code = self.service.pilot_permits_suspend_permit(
            admin_a, permit_id)
        self.assertEqual(
            (code, suspended_again['status'], suspended_again['revision']),
            (200, 'suspended', 2))
        activated, code = self.service.pilot_permits_activate_permit(
            admin_a, permit_id, reason='Synthetic reactivation')
        self.assertEqual(
            (code, activated['status'], activated['is_active'],
             activated['revision']),
            (200, 'active', True, 3))
        revoked, code = self.service.pilot_permits_revoke_permit(
            admin_a, permit_id, reason='Synthetic revocation')
        self.assertEqual(
            (code, revoked['status'], revoked['is_revoked'],
             revoked['revision']),
            (200, 'revoked', True, 4))
        revoked_again, code = self.service.pilot_permits_revoke_permit(
            admin_a, permit_id)
        self.assertEqual(
            (code, revoked_again['status'], revoked_again['revision']),
            (200, 'revoked', 4))
        illegal, code = self.service.pilot_permits_activate_permit(
            admin_a, permit_id)
        self.assertEqual(
            (code, illegal),
            (409, {'error': 'Revoked permit cannot change status'}))
        missing, code = self.service.pilot_permits_suspend_permit(
            admin_a, 'pmt_' + '0' * 24)
        self.assertEqual(code, 404, missing)

        expiring, code = self.service.pilot_permits_create_permit(
            admin_a, permit_type_label='example-type', subject_kind='vehicle',
            subject_label='vehicle-1', issued_date='2026-01-01',
            expiry_date='2026-01-25')
        self.assertEqual(code, 201, expiring)
        far, code = self.service.pilot_permits_create_permit(
            admin_a, permit_type_label='example-type', subject_kind='driver',
            subject_label='driver-1', issued_date='2026-01-01',
            expiry_date='2026-06-01')
        self.assertEqual(code, 201, far)
        expired, code = self.service.pilot_permits_create_permit(
            admin_a, permit_type_label='example-type', subject_kind='site',
            subject_label='site-2', issued_date='2025-12-01',
            expiry_date='2025-12-31')
        self.assertEqual(code, 201, expired)
        self.assertEqual(
            (expired['status'], expired['is_expired'],
             expired['days_until_expiry']),
            ('expired', True, -15))
        expired_change, code = self.service.pilot_permits_suspend_permit(
            admin_a, expired['permit_id'])
        self.assertEqual(
            (code, expired_change),
            (409, {'error': 'Expired permit cannot change status'}))
        due, code = self.service.pilot_permits_expiry_due_permits(
            member_a, warning_days=30)
        self.assertEqual(
            (code, due['warning_days'], due['include_suspended'],
             due['total_due'], due['expired_count'],
             due['expiring_soon_count'], due['count']),
            (200, 30, False, 2, 1, 1, 2))
        self.assertEqual(
            [(item['permit']['permit_id'], item['warning'],
              item['days_until_expiry']) for item in due['items']],
            [(expired['permit_id'], 'expired', -15),
             (expiring['permit_id'], 'expiring_soon', 10)])
        self.assert_no_secret_text(due)
        due_later, code = self.service.pilot_permits_expiry_due_permits(
            member_a, warning_days=200)
        self.assertEqual((code, due_later['total_due']), (200, 3))

        history, code = self.service.pilot_permits_list_history(member_a)
        self.assertEqual(
            (code, history['count'],
             [row['action'] for row in history['items']]),
            (200, 7, ['created', 'status_changed', 'status_changed',
                      'status_changed', 'created', 'created', 'created']))
        permit_history, code = self.service.pilot_permits_list_history(
            member_a, permit_id, action='status_changed')
        self.assertEqual((code, permit_history['count']), (200, 3))

        # Tenant B isolation and independent own-tenant permit.
        b_list, code = self.service.pilot_permits_list_permits(admin_b)
        self.assertEqual((code, b_list['count']), (200, 0))
        b_get, code = self.service.pilot_permits_get_permit(admin_b, permit_id)
        self.assertEqual(code, 404, b_get)
        b_due, code = self.service.pilot_permits_expiry_due_permits(admin_b)
        self.assertEqual((code, b_due['total_due']), (200, 0))
        b_history, code = self.service.pilot_permits_list_history(admin_b)
        self.assertEqual((code, b_history['count']), (200, 0))
        b_mutate, code = self.service.pilot_permits_suspend_permit(
            admin_b, permit_id)
        self.assertEqual(code, 404, b_mutate)
        b_permit, code = self.service.pilot_permits_create_permit(
            admin_b, permit_type_label='example-type', subject_kind='site',
            subject_label='site-1', issued_date='2026-01-01',
            expiry_date='2026-02-01')
        self.assertEqual(
            (code, b_permit['tenant_id'], b_permit['status']),
            (201, self.tenant_b, 'active'))
        self.assertNotEqual(b_permit['permit_id'], permit_id)
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_a, action='permit_created')), 4)
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_a, action='permit_status_changed')), 3)
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_b, action='permit_created')), 1)
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_b, action='permit_status_changed')), 0)


class FuelCardWiringTests(PilotIntegrationA375Case):
    def test_fuel_card_create_update_lifecycle_posting_history_isolation(self):
        admin_a, cookie_a, member_a, cookie_m, admin_b, cookie_b = (
            self.principals())
        self.pin_clocks()

        with self.assertRaises(AuthError):
            self.service.pilot_fuel_cards_create_card(
                member_a, 'Card One', assigned_driver_label='DriverA',
                assigned_vehicle_label='Veh-1', monthly_cap_litres=1000)
        pan_rejected, code = self.service.pilot_fuel_cards_create_card(
            admin_a, '4111111111111111', assigned_driver_label='DriverA',
            assigned_vehicle_label='Veh-1', monthly_cap_litres=1000)
        self.assertEqual(code, 422, pan_rejected)
        self.assert_no_secret_text(pan_rejected)
        secret_driver, code = self.service.pilot_fuel_cards_create_card(
            admin_a, 'Card One', assigned_driver_label='token=' + SECRET_MARKER,
            assigned_vehicle_label='Veh-1', monthly_cap_litres=1000)
        self.assertEqual(code, 422, secret_driver)
        self.assert_no_secret_text(secret_driver)
        bad_cap, code = self.service.pilot_fuel_cards_create_card(
            admin_a, 'Card One', assigned_driver_label='DriverA',
            assigned_vehicle_label='Veh-1', monthly_cap_litres=0)
        self.assertEqual(code, 422, bad_cap)

        card, code = self.service.pilot_fuel_cards_create_card(
            admin_a, 'Card One', assigned_driver_label='DriverA',
            assigned_vehicle_label='Veh-1', monthly_cap_litres=1000)
        self.assertEqual(code, 201, card)
        self.assertTrue(card['card_id'].startswith('fcd_'))
        self.assertEqual(
            (card['tenant_id'], card['card_label'],
             card['assigned_driver_label'], card['assigned_vehicle_label'],
             card['monthly_cap_litres'], card['status'], card['is_active'],
             card['is_blocked'], card['is_cancelled'], card['revision'],
             card['created_by'], card['card_label_only'], card['pan_stored'],
             card['card_number_stored'], card['fuel_movement_performed'],
             card['external_calls'], [event['action'] for event in card['audit_events']]),
            (self.tenant_a, 'Card One', 'DriverA', 'Veh-1', 1000.0, 'active',
             True, False, False, 1, EMAIL_A, True, False, False, False, 0,
             ['created']))
        self.assertEqual(card['created_at'],
                         '2026-01-15T00:00:00+00:00')
        self.assert_no_secret_text(card)
        card_id = card['card_id']
        duplicate, code = self.service.pilot_fuel_cards_create_card(
            admin_a, 'card one', assigned_driver_label='DriverB',
            assigned_vehicle_label='Veh-2', monthly_cap_litres=500)
        self.assertEqual(code, 409, duplicate)
        self.assert_no_secret_text(duplicate)

        got, code = self.service.pilot_fuel_cards_get_card(member_a, card_id)
        self.assertEqual((code, got), (200, card))
        listed, code = self.service.pilot_fuel_cards_list_cards(
            member_a, status='active', assigned_driver_label='DriverA',
            assigned_vehicle_label='Veh-1')
        self.assertEqual((code, listed['count']), (200, 1))
        self.assertEqual(listed['items'][0], card)

        with self.assertRaises(AuthError):
            self.service.pilot_fuel_cards_update_card(
                member_a, card_id, card_label='Unauthorised')
        updated, code = self.service.pilot_fuel_cards_update_card(
            admin_a, card_id, card_label='Card One Updated',
            assigned_driver_label='DriverB', monthly_cap_litres=1200,
            reason='Synthetic update')
        self.assertEqual(code, 200, updated)
        self.assertEqual(
            (updated['card_label'], updated['assigned_driver_label'],
             updated['monthly_cap_litres'], updated['revision']),
            ('Card One Updated', 'DriverB', 1200.0, 2))
        no_change, code = self.service.pilot_fuel_cards_update_card(
            admin_a, card_id)
        self.assertEqual(code, 422, no_change)

        with self.assertRaises(AuthError):
            self.service.pilot_fuel_cards_add_usage_posting(
                member_a, card_id, litres=50)
        bad_litres, code = self.service.pilot_fuel_cards_add_usage_posting(
            admin_a, card_id, litres=-1)
        self.assertEqual(code, 422, bad_litres)
        posting, code = self.service.pilot_fuel_cards_add_usage_posting(
            admin_a, card_id, litres=50)
        self.assertEqual(code, 201, posting)
        self.assertTrue(posting['posting_id'].startswith('fcu_'))
        self.assertEqual(
            (posting['tenant_id'], posting['card_id'], posting['litres'],
             posting['posted_at'], posting['posted_month'],
             posting['recorded_by'], posting['fuel_movement_performed'],
             posting['external_calls']),
            (self.tenant_a, card_id, 50.0, '2026-01-15T00:00:00+00:00',
             '2026-01', EMAIL_A, False, 0))
        self.assert_no_secret_text(posting)
        posting_id = posting['posting_id']
        stored_posting, code = self.service.pilot_fuel_cards_get_usage_posting(
            member_a, posting_id)
        self.assertEqual((code, stored_posting), (200, posting))
        postings, code = self.service.pilot_fuel_cards_list_usage_postings(
            member_a, card_id=card_id, month='2026-01')
        self.assertEqual((code, postings['count']), (200, 1))
        utilisation, code = self.service.pilot_fuel_cards_card_utilisation(
            member_a, card_id, month='2026-01')
        self.assertEqual(
            (code, utilisation['card_id'], utilisation['month'],
             utilisation['monthly_cap_litres'], utilisation['used_litres'],
             utilisation['remaining_litres'], utilisation['over_cap_litres'],
             utilisation['utilisation_percent'], utilisation['within_cap'],
             utilisation['over_cap'], utilisation['posting_count'],
             utilisation['card_label_only'], utilisation['pan_stored'],
             utilisation['card_number_stored'],
             utilisation['fuel_movement_performed'],
             utilisation['external_calls']),
            (200, card_id, '2026-01', 1200.0, 50.0, 1150.0, 0.0, 4.166667,
             True, False, 1, True, False, False, False, 0))
        utilisation_list, code = self.service.pilot_fuel_cards_list_utilisation(
            member_a, month='2026-01', status='active')
        self.assertEqual((code, utilisation_list['count']), (200, 1))

        blocked, code = self.service.pilot_fuel_cards_block_card(
            admin_a, card_id, reason='Synthetic block')
        self.assertEqual(
            (code, blocked['status'], blocked['is_blocked'],
             blocked['revision']),
            (200, 'blocked', True, 3))
        blocked_posting, code = self.service.pilot_fuel_cards_add_usage_posting(
            admin_a, card_id, litres=10)
        self.assertEqual(
            (code, blocked_posting),
            (409, {'error': 'Blocked fuel card cannot accept usage postings'}))
        unblocked, code = self.service.pilot_fuel_cards_unblock_card(
            admin_a, card_id, reason='Synthetic unblock')
        self.assertEqual(
            (code, unblocked['status'], unblocked['is_active'],
             unblocked['revision']),
            (200, 'active', True, 4))
        cancelled, code = self.service.pilot_fuel_cards_cancel_card(
            admin_a, card_id, reason='Synthetic cancel')
        self.assertEqual(
            (code, cancelled['status'], cancelled['is_cancelled'],
             cancelled['revision']),
            (200, 'cancelled', True, 5))
        cancel_again, code = self.service.pilot_fuel_cards_cancel_card(
            admin_a, card_id)
        self.assertEqual(
            (code, cancel_again),
            (409, {'error': 'Fuel card is already cancelled'}))
        cancelled_posting, code = self.service.pilot_fuel_cards_add_usage_posting(
            admin_a, card_id, litres=10)
        self.assertEqual(
            (code, cancelled_posting),
            (409, {'error': 'Cancelled fuel card cannot accept usage postings'}))
        cancelled_update, code = self.service.pilot_fuel_cards_update_card(
            admin_a, card_id, card_label='Card One Again')
        self.assertEqual(code, 409, cancelled_update)

        history, code = self.service.pilot_fuel_cards_list_history(member_a)
        self.assertEqual(
            (code, history['count'],
             [row['action'] for row in history['items']]),
            (200, 6, ['created', 'updated', 'usage_posted', 'blocked',
                      'unblocked', 'cancelled']))
        filtered_history, code = self.service.pilot_fuel_cards_list_history(
            member_a, card_id=card_id, action='usage_posted')
        self.assertEqual((code, filtered_history['count']), (200, 1))
        event, code = self.service.pilot_fuel_cards_get_history(
            member_a, history['items'][0]['event_id'])
        self.assertEqual(
            (code, event['event_id'], event['card_id'], event['action']),
            (200, history['items'][0]['event_id'], card_id, 'created'))
        missing_event, code = self.service.pilot_fuel_cards_get_history(
            member_a, 999999)
        self.assertEqual(code, 404, missing_event)

        # Tenant B isolation and independent own-tenant card.
        b_list, code = self.service.pilot_fuel_cards_list_cards(admin_b)
        self.assertEqual((code, b_list['count']), (200, 0))
        b_get, code = self.service.pilot_fuel_cards_get_card(admin_b, card_id)
        self.assertEqual(code, 404, b_get)
        b_posting, code = self.service.pilot_fuel_cards_get_usage_posting(
            admin_b, posting_id)
        self.assertEqual(code, 404, b_posting)
        b_util, code = self.service.pilot_fuel_cards_card_utilisation(
            admin_b, card_id)
        self.assertEqual(code, 404, b_util)
        b_list_util, code = self.service.pilot_fuel_cards_list_utilisation(
            admin_b)
        self.assertEqual((code, b_list_util['count']), (200, 0))
        b_history, code = self.service.pilot_fuel_cards_list_history(admin_b)
        self.assertEqual((code, b_history['count']), (200, 0))
        b_add, code = self.service.pilot_fuel_cards_add_usage_posting(
            admin_b, card_id, litres=5)
        self.assertEqual(code, 404, b_add)
        b_card, code = self.service.pilot_fuel_cards_create_card(
            admin_b, 'Card One', assigned_driver_label='DriverA',
            assigned_vehicle_label='Veh-1', monthly_cap_litres=1000)
        self.assertEqual(
            (code, b_card['tenant_id'], b_card['status']),
            (201, self.tenant_b, 'active'))
        self.assertNotEqual(b_card['card_id'], card_id)
        b_post, code = self.service.pilot_fuel_cards_add_usage_posting(
            admin_b, b_card['card_id'], litres=50)
        self.assertEqual((code, b_post['tenant_id'], b_post['card_id']),
                         (201, self.tenant_b, b_card['card_id']))
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_a, action='fuel_card_created')), 1)
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_a, action='fuel_card_updated')), 1)
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_a, action='fuel_card_usage_posted')), 1)
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_a, action='fuel_card_blocked')), 1)
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_a, action='fuel_card_unblocked')), 1)
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_a, action='fuel_card_cancelled')), 1)
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_b, action='fuel_card_created')), 1)
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_b, action='fuel_card_usage_posted')), 1)


class CorridorDisruptionWiringTests(PilotIntegrationA375Case):
    def test_corridor_disruption_lifecycle_active_as_of_history_roles_isolation(self):
        admin_a, cookie_a, member_a, cookie_m, admin_b, cookie_b = (
            self.principals())
        self.pin_clocks()

        with self.assertRaises(AuthError):
            self.service.pilot_corridor_disruptions_create_disruption(
                member_a, corridor_route_label='Corridor North',
                disruption_type_label='closure', severity_label='High',
                source_label='Synthetic operator report')
        with self.assertRaises(AuthError):
            self.service.pilot_corridor_disruptions_confirm_disruption(
                member_a, 'disr_' + '0' * 24)
        secret_label, code = (
            self.service.pilot_corridor_disruptions_create_disruption(
                admin_a, corridor_route_label='token=' + SECRET_MARKER,
                disruption_type_label='closure', severity_label='High',
                source_label='Synthetic operator report'))
        self.assertEqual(code, 422, secret_label)
        self.assert_no_secret_text(secret_label)
        future_report, code = (
            self.service.pilot_corridor_disruptions_create_disruption(
                admin_a, corridor_route_label='Corridor North',
                disruption_type_label='closure', severity_label='High',
                source_label='Synthetic operator report',
                reported_at=BASE_UTC + timedelta(hours=1)))
        self.assertEqual(code, 422, future_report)
        self.assert_no_secret_text(future_report)
        invalid_limit, code = (
            self.service.pilot_corridor_disruptions_list_disruptions(
                member_a, limit=0))
        self.assertEqual(code, 422, invalid_limit)
        invalid_active, code = (
            self.service.pilot_corridor_disruptions_list_disruptions(
                member_a, active='yes'))
        self.assertEqual(code, 422, invalid_active)

        reported, code = (
            self.service.pilot_corridor_disruptions_create_disruption(
                admin_a, corridor_route_label='Corridor North',
                disruption_type_label='closure', severity_label='High',
                source_label='Synthetic operator report'))
        self.assertEqual(code, 201, reported)
        self.assertTrue(reported['disruption_id'].startswith('disr_'))
        self.assertEqual(
            (reported['tenant_id'], reported['corridor_route_label'],
             reported['disruption_type_label'], reported['severity_label'],
             reported['source_label'], reported['status'],
             reported['is_reported'], reported['is_active_as_of'],
             reported['reported_by'], reported['effective_at'],
             reported['revision'], reported['updated_by'],
             reported['caller_supplied_labels_only'],
             reported['external_calls']),
            (self.tenant_a, 'Corridor North', 'closure', 'High',
             'Synthetic operator report', 'reported', True, True, EMAIL_A,
             None, 1, EMAIL_A, True, 0))
        self.assertTrue(reported['reported_at'].startswith(
            '2026-01-15T00:00:00'))
        self.assert_no_secret_text(reported)
        disruption_id = reported['disruption_id']

        got, code = (
            self.service.pilot_corridor_disruptions_get_disruption(
                member_a, disruption_id))
        self.assertEqual((code, got), (200, reported))
        listed, code = (
            self.service.pilot_corridor_disruptions_list_disruptions(
                member_a, status='reported', corridor_route_label='corridor north',
                disruption_type_label='closure', active=True))
        self.assertEqual((code, listed['count']), (200, 1))
        self.assertEqual(listed['items'][0], reported)
        active, code = self.service.pilot_corridor_disruptions_active_as_of(
            member_a, BASE_UTC, corridor_route_label='Corridor North')
        self.assertEqual((code, active['count']), (200, 1))

        confirmed, code = (
            self.service.pilot_corridor_disruptions_confirm_disruption(
                admin_a, disruption_id))
        self.assertEqual(code, 200, confirmed)
        self.assertEqual(
            (confirmed['status'], confirmed['is_confirmed'],
             confirmed['confirmed_by'], confirmed['revision']),
            ('confirmed', True, EMAIL_A, 2))
        confirmed_again, code = (
            self.service.pilot_corridor_disruptions_confirm_disruption(
                admin_a, disruption_id))
        self.assertEqual(
            (code, confirmed_again),
            (409, {'error': 'Disruption is already confirmed'}))

        clear_time = BASE_UTC + timedelta(hours=1)
        clear_now = BASE_UTC + timedelta(hours=2)
        self.service.corridor_disruptions._now = lambda: clear_now.timestamp()
        cleared, code = (
            self.service.pilot_corridor_disruptions_clear_disruption(
                admin_a, disruption_id, cleared_at=clear_time, at=clear_now))
        self.assertEqual(code, 200, cleared)
        self.assertEqual(
            (cleared['status'], cleared['is_cleared'],
             cleared['is_active_as_of'], cleared['cleared_by'],
             cleared['revision']),
            ('cleared', True, False, EMAIL_A, 3))
        self.assertTrue(cleared['cleared_at'].startswith(
            '2026-01-15T01:00:00'))
        confirm_cleared, code = (
            self.service.pilot_corridor_disruptions_confirm_disruption(
                admin_a, disruption_id))
        self.assertEqual(
            (code, confirm_cleared),
            (409, {'error': 'Cleared disruption cannot be confirmed'}))
        clear_again, code = (
            self.service.pilot_corridor_disruptions_clear_disruption(
                admin_a, disruption_id))
        self.assertEqual(
            (code, clear_again),
            (409, {'error': 'Disruption is already cleared'}))
        historical, code = (
            self.service.pilot_corridor_disruptions_get_disruption(
                member_a, disruption_id,
                as_of=BASE_UTC + timedelta(minutes=30)))
        self.assertEqual(
            (code, historical['status'], historical['is_active_as_of']),
            (200, 'cleared', True))
        boundary, code = (
            self.service.pilot_corridor_disruptions_get_disruption(
                member_a, disruption_id, as_of=clear_time))
        self.assertEqual(
            (code, boundary['status'], boundary['is_active_as_of']),
            (200, 'cleared', False))

        planned, code = (
            self.service.pilot_corridor_disruptions_create_disruption(
                admin_a, corridor_route_label='Corridor South',
                disruption_type_label='flood', severity_label='Low',
                source_label='Synthetic operator report',
                effective_at=BASE_UTC + timedelta(days=1)))
        self.assertEqual(code, 201, planned)
        self.assertEqual(
            (planned['status'], planned['is_active_as_of'],
             planned['effective_at'], planned['reported_by']),
            ('reported', False, '2026-01-16T00:00:00.000000+00:00', EMAIL_A))
        active_now, code = (
            self.service.pilot_corridor_disruptions_active_as_of(member_a))
        self.assertEqual((code, active_now['count']), (200, 0))
        later_active, code = (
            self.service.pilot_corridor_disruptions_active_as_of(
                member_a, BASE_UTC + timedelta(days=2)))
        self.assertEqual(
            (code, later_active['count'],
             later_active['items'][0]['disruption_id']),
            (200, 1, planned['disruption_id']))
        active_filter, code = (
            self.service.pilot_corridor_disruptions_list_disruptions(
                member_a, active=True,
                as_of=BASE_UTC + timedelta(days=2)))
        self.assertEqual((code, active_filter['count']), (200, 1))
        cleared_filter, code = (
            self.service.pilot_corridor_disruptions_list_disruptions(
                member_a, status='cleared', active=False))
        self.assertEqual(
            (code, cleared_filter['count'],
             cleared_filter['items'][0]['disruption_id']),
            (200, 1, disruption_id))

        cancelled, code = (
            self.service.pilot_corridor_disruptions_cancel_disruption(
                admin_a, planned['disruption_id']))
        self.assertEqual(code, 200, cancelled)
        self.assertEqual(
            (cancelled['status'], cancelled['is_cancelled'],
             cancelled['is_active_as_of'], cancelled['cancelled_by'],
             cancelled['revision']),
            ('cancelled', True, False, EMAIL_A, 2))
        cancel_again, code = (
            self.service.pilot_corridor_disruptions_cancel_disruption(
                admin_a, planned['disruption_id']))
        self.assertEqual(
            (code, cancel_again),
            (409, {'error': 'Disruption is already cancelled'}))
        confirm_cancelled, code = (
            self.service.pilot_corridor_disruptions_confirm_disruption(
                admin_a, planned['disruption_id']))
        self.assertEqual(
            (code, confirm_cancelled),
            (409, {'error': 'Cancelled disruption cannot be confirmed'}))
        clear_cancelled, code = (
            self.service.pilot_corridor_disruptions_clear_disruption(
                admin_a, planned['disruption_id']))
        self.assertEqual(
            (code, clear_cancelled),
            (409, {'error': 'Cancelled disruption cannot be cleared'}))
        active_after_cancel, code = (
            self.service.pilot_corridor_disruptions_active_as_of(
                member_a, BASE_UTC + timedelta(days=2)))
        self.assertEqual((code, active_after_cancel['count']), (200, 0))
        missing, code = (
            self.service.pilot_corridor_disruptions_confirm_disruption(
                admin_a, 'disr_' + '0' * 24))
        self.assertEqual(code, 404, missing)

        history, code = (
            self.service.pilot_corridor_disruptions_list_history(member_a))
        self.assertEqual(
            (code, history['count'],
             [row['action'] for row in history['items']]),
            (200, 5, ['reported', 'confirmed', 'cleared', 'reported',
                      'cancelled']))
        history_one, code = (
            self.service.pilot_corridor_disruptions_get_history(
                member_a, disruption_id))
        self.assertEqual(
            (code, history_one['count'],
             [row['action'] for row in history_one['items']]),
            (200, 3, ['reported', 'confirmed', 'cleared']))
        filtered_history, code = (
            self.service.pilot_corridor_disruptions_list_history(
                member_a, action='confirmed'))
        self.assertEqual((code, filtered_history['count']), (200, 1))
        invalid_history, code = (
            self.service.pilot_corridor_disruptions_list_history(
                member_a, limit=0))
        self.assertEqual(code, 422, invalid_history)

        # Tenant B isolation and independent own-tenant disruption.
        b_list, code = (
            self.service.pilot_corridor_disruptions_list_disruptions(admin_b))
        self.assertEqual((code, b_list['count']), (200, 0))
        b_get, code = (
            self.service.pilot_corridor_disruptions_get_disruption(
                admin_b, disruption_id))
        self.assertEqual(code, 404, b_get)
        b_active, code = (
            self.service.pilot_corridor_disruptions_active_as_of(admin_b))
        self.assertEqual((code, b_active['count']), (200, 0))
        b_history, code = (
            self.service.pilot_corridor_disruptions_list_history(admin_b))
        self.assertEqual((code, b_history['count']), (200, 0))
        b_confirm, code = (
            self.service.pilot_corridor_disruptions_confirm_disruption(
                admin_b, disruption_id))
        self.assertEqual(code, 404, b_confirm)
        b_create, code = (
            self.service.pilot_corridor_disruptions_create_disruption(
                admin_b, corridor_route_label='Corridor North',
                disruption_type_label='closure', severity_label='High',
                source_label='Synthetic operator report'))
        self.assertEqual(
            (code, b_create['tenant_id'], b_create['status']),
            (201, self.tenant_b, 'reported'))
        self.assertNotEqual(b_create['disruption_id'], disruption_id)
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_a, action='corridor_disruption_reported')), 2)
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_a, action='corridor_disruption_confirmed')), 1)
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_a, action='corridor_disruption_cleared')), 1)
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_a, action='corridor_disruption_cancelled')), 1)
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_b, action='corridor_disruption_reported')), 1)
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_b, action='corridor_disruption_confirmed')), 0)

    def test_corridor_disruption_caller_label_honesty(self):
        self.pin_clocks()
        record, code = self.service.pilot_corridor_disruptions_create_disruption(
            self.principals()[0], corridor_route_label='Corridor Example',
            disruption_type_label='fire', severity_label='Low',
            source_label='Synthetic operator report')
        self.assertEqual(code, 201, record)
        self.assertIs(record['caller_supplied_labels_only'], True)
        self.assertEqual(record['external_calls'], 0)
        self.assertNotIn('notice', record)
        self.assert_no_secret_text(record)


class SharedStorageAndLegacyContractsTests(PilotIntegrationA375Case):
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
            'pilot_shift_roster_shifts', 'pilot_shift_roster_events',
            'pilot_inspections', 'pilot_inspection_events',
            'pilot_cost_centres', 'pilot_cost_centre_postings',
            'pilot_cost_centre_events', 'pilot_fuel_prices',
            'pilot_fuel_price_events', 'pilot_permits', 'pilot_permit_events',
            'pilot_fuel_cards', 'pilot_fuel_card_usage_postings',
            'pilot_fuel_card_history', 'pilot_corridor_disruptions',
            'pilot_corridor_disruption_events', 'pilot_readings',
            'pilot_audit', 'pilot_contracts',
            'pilot_billing_ledger_entries'} <= tables)

        forged = dict(admin_a)
        forged['tenant_id'] = self.tenant_b
        for operation in (
                lambda: self.service.pilot_shift_roster_list_shifts(forged),
                lambda: self.service.pilot_inspections_list_inspections(forged),
                lambda: self.service.pilot_cost_centres_list_cost_centres(forged),
                lambda: self.service.pilot_fuel_prices_list_prices(forged),
                lambda: self.service.pilot_permits_list_permits(forged),
                lambda: self.service.pilot_fuel_cards_list_cards(forged),
                lambda: self.service.pilot_corridor_disruptions_list_disruptions(
                    forged),
                lambda: self.service.pilot_shift_roster_create_shift(
                    forged, 'SyntheticForgedDriver', site_label='site-a',
                    role_label='driver', shift_start=BASE_EPOCH,
                    shift_end=BASE_EPOCH + 3600),
                lambda: self.service.pilot_fuel_cards_create_card(
                    forged, 'Forged Card', assigned_driver_label='DriverA',
                    assigned_vehicle_label='Veh-1', monthly_cap_litres=100)):
            with self.assertRaises(AuthError):
                operation()
        for invalid_principal in (None, {}, {'role': 'admin'},
                                  {'tenant_id': self.tenant_a, 'role': 'admin',
                                   'email': EMAIL_A}):
            with self.assertRaises(AuthError):
                self.service.pilot_permits_list_permits(invalid_principal)
            with self.assertRaises(AuthError):
                self.service.pilot_cost_centres_create_cost_centre(
                    invalid_principal, label='CC-X', site_label='site-x',
                    currency_code='AUD', monthly_cap_minor=100)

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
        # pinned contract; service-level wiring only in A375 scope).
        blocked_paths = (
            '/api/pilot/shift-roster', '/api/pilot/inspections',
            '/api/pilot/cost-centres', '/api/pilot/fuel-prices',
            '/api/pilot/permits', '/api/pilot/fuel-cards',
            '/api/pilot/corridor-disruptions')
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
                self.assertEqual(set(payload), {'error', 'request_id'})
                self.assertNotIn('Set-Cookie', headers)
                self.assert_no_secret_text(raw.decode('utf-8'))
        self.assert_no_secret_text(output.getvalue())


class ClosedStorageErrorMappingTests(PilotIntegrationA375Case):
    def test_closed_registry_storage_maps_to_secret_free_503(self):
        admin_a, cookie_a, member_a, cookie_m, admin_b, cookie_b = (
            self.principals())
        self.pin_clocks()
        checks = (
            (self.service.shift_roster,
             lambda: self.service.pilot_shift_roster_list_shifts(member_a)),
            (self.service.inspections,
             lambda: self.service.pilot_inspections_list_inspections(member_a)),
            (self.service.cost_centres,
             lambda: self.service.pilot_cost_centres_list_cost_centres(member_a)),
            (self.service.fuel_prices,
             lambda: self.service.pilot_fuel_prices_list_prices(member_a)),
            (self.service.permits,
             lambda: self.service.pilot_permits_list_permits(member_a)),
            (self.service.fuel_cards,
             lambda: self.service.pilot_fuel_cards_list_cards(member_a)),
            (self.service.corridor_disruptions,
             lambda: self.service.pilot_corridor_disruptions_list_disruptions(
                 member_a)),
        )
        for store, operation in checks:
            store.close()
            payload, code = operation()
            self.assertEqual((code, payload),
                             (503, {'error': 'Storage unavailable'}))
            self.assert_no_secret_text(payload)
        # The service remains closable after individual stores are closed.
        self.service.close()


if __name__ == '__main__':
    unittest.main()
