"""A362 focused synthetic tests: live pilot API wiring round 6.

Loopback HTTP auth + service calls + disposable temp SQLite only; no real
credentials, customer data, network/provider calls, sending or frontend edits.
Proves authenticated own-tenant service wiring for:
- A351 fuel supplier registry (admin writes, member reads, example-only
  service-area labels, lifecycle, history, contact-details-not-stored and
  tenant isolation);
- A352 recurring delivery windows (admin writes, member reads, overlap/
  timezone rules, blackout-aware next occurrence, history and isolation);
- A353 daily fuel usage and deterministic forecast (admin usage recording,
  member reads/forecast composing own-tenant latest reading and existing
  runway arithmetic without inventing readings, tenant isolation);
- A354 contract registry (admin create/activate/terminate, member reads,
  renewal-due/expiry computation, events and tenant isolation);
- A355 append-only billing ledger (admin charge/reversal with idempotency,
  member reads/period totals, currency/metric allowlists and isolation);
- shared existing private pilot.sqlite3 storage (0600, no extra database
  files), legacy default route contracts unchanged, new HTTP workflow routes
  blocked by the pinned route-inventory/OpenAPI/CLI contract (404 no secret
  logs).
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

TOKEN = 'a362-token-synthetic-do-not-leak-0001'
PASSWORD_A = 'synthetic-A362-password-alpha-9f3a'
PASSWORD_M = 'synthetic-A362-password-member-5d2e'
PASSWORD_B = 'synthetic-A362-password-beta-8e2b'
EMAIL_A = 'synthetic-a362-alpha@example.invalid'
EMAIL_M = 'synthetic-a362-member@example.invalid'
EMAIL_B = 'synthetic-a362-beta@example.invalid'
SECRET_MARKER = 'SYNTHETIC_A362_SECRET_MARKER_DO_NOT_ECHO'
BASE_UTC = datetime(2026, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
BASE_EPOCH = BASE_UTC.timestamp()
DAY_SECONDS = 86400.0


def iso(moment):
    return moment.astimezone(timezone.utc).isoformat()


class PilotIntegrationA362Case(unittest.TestCase):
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
        self.tenant_a = self.service.auth.create_tenant('Synthetic A362 Alpha')
        self.tenant_b = self.service.auth.create_tenant('Synthetic A362 Beta')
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


class SupplierRegistryWiringTests(PilotIntegrationA362Case):
    def test_supplier_registry_allowlist_lifecycle_roles_and_isolation(self):
        admin_a, cookie_a, member_a, cookie_m, admin_b, cookie_b = (
            self.principals())
        self.service.supplier_registry._now = lambda: BASE_EPOCH
        allowlist, code = self.service.pilot_supplier_registry_allowlist(
            member_a)
        self.assertEqual(code, 200, allowlist)
        self.assertIn('example-region-alpha', allowlist['allowed_service_areas'])
        self.assertIn('dispatch', allowlist['contact_role_labels'])
        self.assertIs(allowlist['allowlist_example_only'], True)
        self.assertEqual(allowlist['allowlist_label'],
                         'example-only-not-a-customer-commitment')
        self.assertIn('Synthetic example', allowlist['allowlist_notice'])
        self.assert_no_secret_text(allowlist)
        area = allowlist['allowed_service_areas'][0]

        with self.assertRaises(AuthError):
            self.service.pilot_supplier_registry_create_supplier(
                member_a, name='Synthetic Unauthorised Supplier',
                service_areas=[area], contact_roles=['dispatch'],
                capacity_litres_per_day=1000)
        bad_area, code = self.service.pilot_supplier_registry_create_supplier(
            admin_a, name='Synthetic Bad Area Supplier',
            service_areas=['not-allowed-area'], contact_roles=['dispatch'],
            capacity_litres_per_day=1000)
        self.assertEqual(code, 422, bad_area)
        bad_role, code = self.service.pilot_supplier_registry_create_supplier(
            admin_a, name='Synthetic Bad Role Supplier',
            service_areas=[area], contact_roles=['sales'],
            capacity_litres_per_day=1000)
        self.assertEqual(code, 422, bad_role)
        secret_name, code = self.service.pilot_supplier_registry_create_supplier(
            admin_a, name='token=' + SECRET_MARKER,
            service_areas=[area], contact_roles=['dispatch'],
            capacity_litres_per_day=1000)
        self.assertEqual(code, 422, secret_name)
        self.assert_no_secret_text(bad_area)
        self.assert_no_secret_text(bad_role)
        self.assert_no_secret_text(secret_name)

        supplier, code = self.service.pilot_supplier_registry_create_supplier(
            admin_a, name='Synthetic A362 Fuel Co', service_areas=[area],
            contact_roles=['dispatch'], capacity_litres_per_day=120000)
        self.assertEqual(code, 201, supplier)
        self.assertTrue(supplier['supplier_id'].startswith('sup_'))
        self.assertEqual(
            (supplier['tenant_id'], supplier['name'],
             supplier['service_areas'], supplier['contact_roles'],
             supplier['capacity_litres_per_day'], supplier['status'],
             supplier['is_active'], supplier['is_suspended'],
             supplier['revision'], supplier['contact_details_stored'],
             supplier['external_calls']),
            (self.tenant_a, 'Synthetic A362 Fuel Co', [area], ['dispatch'],
             120000.0, 'active', True, False, 1, False, 0))
        self.assert_no_secret_text(supplier)

        duplicate, code = self.service.pilot_supplier_registry_create_supplier(
            admin_a, name='  synthetic a362 fuel co  ',
            service_areas=[area], contact_roles=['dispatch'],
            capacity_litres_per_day=1000)
        self.assertEqual(code, 409, duplicate)
        self.assert_no_secret_text(duplicate)
        supplier_id = supplier['supplier_id']
        got, code = self.service.pilot_supplier_registry_get_supplier(
            member_a, supplier_id)
        self.assertEqual((code, got), (200, supplier))
        listed, code = self.service.pilot_supplier_registry_list_suppliers(
            member_a)
        self.assertEqual((code, listed['count']), (200, 1))
        history, code = self.service.pilot_supplier_registry_list_history(
            member_a)
        self.assertEqual((code, history['count']), (200, 1))
        self.assertEqual(history['items'][0]['action'], 'created')
        self.assert_no_secret_text(listed)
        self.assert_no_secret_text(history)
        for attempt in (
                lambda: self.service.pilot_supplier_registry_update_supplier(
                    member_a, supplier_id, name='Synthetic Unauthorised'),
                lambda: self.service.pilot_supplier_registry_suspend_supplier(
                    member_a, supplier_id),
                lambda: self.service.pilot_supplier_registry_reactivate_supplier(
                    member_a, supplier_id)):
            with self.assertRaises(AuthError):
                attempt()

        updated, code = self.service.pilot_supplier_registry_update_supplier(
            admin_a, supplier_id, name='Synthetic A362 Fuel Co Renamed',
            capacity_litres_per_day=150000, reason='Synthetic update')
        self.assertEqual(
            (code, updated['name'], updated['capacity_litres_per_day'],
             updated['service_areas'], updated['contact_roles'],
             updated['revision']),
            (200, 'Synthetic A362 Fuel Co Renamed', 150000.0, [area],
             ['dispatch'], 2))
        no_fields, code = self.service.pilot_supplier_registry_update_supplier(
            admin_a, supplier_id)
        self.assertEqual(code, 422, no_fields)
        suspended, code = self.service.pilot_supplier_registry_suspend_supplier(
            admin_a, supplier_id, reason='Synthetic suspend')
        self.assertEqual(
            (code, suspended['status'], suspended['is_suspended'],
             suspended['is_active'], suspended['revision']),
            (200, 'suspended', True, False, 3))
        suspend_again, code = (
            self.service.pilot_supplier_registry_suspend_supplier(
                admin_a, supplier_id))
        self.assertEqual(code, 409, suspend_again)
        reactivated, code = (
            self.service.pilot_supplier_registry_reactivate_supplier(
                admin_a, supplier_id))
        self.assertEqual(
            (code, reactivated['status'], reactivated['is_active'],
             reactivated['revision']),
            (200, 'active', True, 4))
        reactivate_again, code = (
            self.service.pilot_supplier_registry_reactivate_supplier(
                admin_a, supplier_id))
        self.assertEqual(code, 409, reactivate_again)
        active_list, code = self.service.pilot_supplier_registry_list_suppliers(
            member_a, status='active', service_area=area)
        self.assertEqual((code, active_list['count']), (200, 1))
        suspended_list, code = (
            self.service.pilot_supplier_registry_list_suppliers(
                member_a, status='suspended'))
        self.assertEqual((code, suspended_list['count']), (200, 0))
        history, code = self.service.pilot_supplier_registry_list_history(
            member_a, supplier_id=supplier_id)
        self.assertEqual(
            [row['action'] for row in history['items']],
            ['created', 'updated', 'suspended', 'reactivated'])
        self.assert_no_secret_text(history)

        # Tenant B isolation and independent own-tenant supplier.
        b_list, code = self.service.pilot_supplier_registry_list_suppliers(
            admin_b)
        self.assertEqual((code, b_list['count']), (200, 0))
        b_get, code = self.service.pilot_supplier_registry_get_supplier(
            admin_b, supplier_id)
        self.assertEqual(code, 404, b_get)
        b_update, code = self.service.pilot_supplier_registry_update_supplier(
            admin_b, supplier_id, name='Synthetic Cross Tenant Supplier')
        self.assertEqual(code, 404, b_update)
        b_suspend, code = (
            self.service.pilot_supplier_registry_suspend_supplier(
                admin_b, supplier_id))
        self.assertEqual(code, 404, b_suspend)
        b_reactivate, code = (
            self.service.pilot_supplier_registry_reactivate_supplier(
                admin_b, supplier_id))
        self.assertEqual(code, 404, b_reactivate)
        b_supplier, code = self.service.pilot_supplier_registry_create_supplier(
            admin_b, name='Synthetic A362 Fuel Co', service_areas=[area],
            contact_roles=['dispatch'], capacity_litres_per_day=50000)
        self.assertEqual(
            (code, b_supplier['tenant_id'], b_supplier['status']),
            (201, self.tenant_b, 'active'))
        self.assertNotEqual(b_supplier['supplier_id'], supplier_id)
        self.assertEqual(
            self.service.pilot_supplier_registry_get_supplier(
                member_a, supplier_id)[0]['name'],
            'Synthetic A362 Fuel Co Renamed')
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_a, action='supplier_registry_supplier_created')),
            1)
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_a, action='supplier_registry_supplier_updated')),
            1)
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_a, action='supplier_registry_supplier_suspended')),
            1)
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_a,
                action='supplier_registry_supplier_reactivated')), 1)


class DeliveryWindowWiringTests(PilotIntegrationA362Case):
    def test_delivery_windows_lifecycle_overlap_next_window_and_isolation(self):
        admin_a, cookie_a, member_a, cookie_m, admin_b, cookie_b = (
            self.principals())
        self.service.delivery_windows._now = lambda: BASE_EPOCH
        with self.assertRaises(AuthError):
            self.service.pilot_create_delivery_window(
                member_a, site_id='site-window-a', weekdays=(0, 1, 2, 3, 4),
                start_time='09:00', end_time='17:00', timezone='UTC')
        bad_weekday, code = self.service.pilot_create_delivery_window(
            admin_a, site_id='site-window-invalid', weekdays=(7,),
            start_time='09:00', end_time='17:00', timezone='UTC')
        self.assertEqual(code, 422, bad_weekday)
        secret_label, code = self.service.pilot_create_delivery_window(
            admin_a, site_id='site-window-secret', weekdays=(0,),
            start_time='09:00', end_time='17:00', timezone='UTC',
            label='token=' + SECRET_MARKER)
        self.assertEqual(code, 422, secret_label)
        self.assert_no_secret_text(bad_weekday)
        self.assert_no_secret_text(secret_label)

        window, code = self.service.pilot_create_delivery_window(
            admin_a, site_id='site-window-a', weekdays=(0, 1, 2, 3, 4),
            start_time='09:00', end_time='17:00', timezone='UTC',
            blackout_dates=(), label='Synthetic A362 Delivery Window')
        self.assertEqual(code, 201, window)
        self.assertTrue(window['window_id'].startswith('dwin_'))
        self.assertEqual(
            (window['tenant_id'], window['site_id'], window['weekdays'],
             window['start_time'], window['end_time'], window['timezone'],
             window['blackout_dates'], window['label'],
             window['duration_minutes'], window['overnight'],
             window['revision'], window['external_calls']),
            (self.tenant_a, 'site-window-a', [0, 1, 2, 3, 4], '09:00',
             '17:00', 'UTC', [], 'Synthetic A362 Delivery Window', 480,
             False, 1, 0))
        self.assert_no_secret_text(window)
        window_id = window['window_id']
        got, code = self.service.pilot_get_delivery_window(member_a, window_id)
        self.assertEqual((code, got), (200, window))
        listed, code = self.service.pilot_list_delivery_windows(member_a)
        self.assertEqual((code, listed['count']), (200, 1))
        history, code = self.service.pilot_list_delivery_window_history(
            member_a)
        self.assertEqual((code, history['count']), (200, 1))
        first_event, code = self.service.pilot_get_delivery_window_history(
            member_a, history['items'][0]['event_id'])
        self.assertEqual((code, first_event), (200, history['items'][0]))
        occurrence, code = self.service.pilot_next_delivery_window(
            member_a, 'site-window-a', at=iso(BASE_UTC))
        self.assertEqual(code, 200, occurrence)
        self.assertEqual(
            (occurrence['occurrence']['window_id'],
             occurrence['occurrence']['local_date'],
             occurrence['occurrence']['start_at'],
             occurrence['occurrence']['starts_in_seconds']),
            (window_id, '2026-01-01', '2026-01-01T09:00:00+00:00', 32400))
        missing_occurrence, code = self.service.pilot_next_delivery_window(
            member_a, 'site-no-windows', at=iso(BASE_UTC))
        self.assertEqual((code, missing_occurrence), (200, {'occurrence': None}))
        self.assert_no_secret_text(listed)
        self.assert_no_secret_text(history)
        self.assert_no_secret_text(occurrence)
        for attempt in (
                lambda: self.service.pilot_update_delivery_window(
                    member_a, window_id, label='Synthetic Unauthorised'),
                lambda: self.service.pilot_delete_delivery_window(
                    member_a, window_id)):
            with self.assertRaises(AuthError):
                attempt()

        updated, code = self.service.pilot_update_delivery_window(
            admin_a, window_id, label='Synthetic A362 Delivery Window Updated',
            end_time='18:00', blackout_dates=['2026-01-01'])
        self.assertEqual(
            (code, updated['label'], updated['end_time'],
             updated['blackout_dates'], updated['duration_minutes'],
             updated['revision']),
            (200, 'Synthetic A362 Delivery Window Updated', '18:00',
             ['2026-01-01'], 540, 2))
        history, code = self.service.pilot_list_delivery_window_history(
            member_a, window_id=window_id)
        self.assertEqual(
            [row['action'] for row in history['items']], ['created', 'updated'])
        occurrence, code = self.service.pilot_next_delivery_window(
            member_a, 'site-window-a', at=iso(BASE_UTC))
        self.assertEqual(
            (code, occurrence['occurrence']['local_date'],
             occurrence['occurrence']['start_at'],
             occurrence['occurrence']['starts_in_seconds']),
            (200, '2026-01-02', '2026-01-02T09:00:00+00:00', 118800))
        no_fields, code = self.service.pilot_update_delivery_window(
            admin_a, window_id)
        self.assertEqual(code, 422, no_fields)
        overlap, code = self.service.pilot_create_delivery_window(
            admin_a, site_id='site-window-a', weekdays=(0,),
            start_time='10:00', end_time='11:00', timezone='UTC')
        self.assertEqual(code, 409, overlap)
        self.assertIn('overlaps', overlap['error'])
        timezone_conflict, code = self.service.pilot_create_delivery_window(
            admin_a, site_id='site-window-a', weekdays=(5,),
            start_time='09:00', end_time='10:00', timezone='Australia/Perth')
        self.assertEqual(code, 409, timezone_conflict)
        self.assert_no_secret_text(overlap)
        self.assert_no_secret_text(timezone_conflict)

        deleted, code = self.service.pilot_delete_delivery_window(
            admin_a, window_id)
        self.assertEqual((code, deleted['window_id']), (200, window_id))
        gone, code = self.service.pilot_get_delivery_window(member_a, window_id)
        self.assertEqual(code, 404, gone)
        empty, code = self.service.pilot_next_delivery_window(
            member_a, 'site-window-a', at=iso(BASE_UTC))
        self.assertEqual((code, empty), (200, {'occurrence': None}))
        history, code = self.service.pilot_list_delivery_window_history(
            member_a, window_id=window_id)
        self.assertEqual(
            [row['action'] for row in history['items']],
            ['created', 'updated', 'deleted'])
        invalid_event, code = self.service.pilot_get_delivery_window_history(
            member_a, 0)
        self.assertEqual(code, 422, invalid_event)
        missing_event, code = self.service.pilot_get_delivery_window_history(
            member_a, 9999)
        self.assertEqual(code, 404, missing_event)

        # Tenant B isolation and independent own-tenant window.
        b_list, code = self.service.pilot_list_delivery_windows(admin_b)
        self.assertEqual((code, b_list['count']), (200, 0))
        b_get, code = self.service.pilot_get_delivery_window(
            admin_b, window_id)
        self.assertEqual(code, 404, b_get)
        b_update, code = self.service.pilot_update_delivery_window(
            admin_b, window_id, label='Synthetic Cross Tenant Window')
        self.assertEqual(code, 404, b_update)
        b_delete, code = self.service.pilot_delete_delivery_window(
            admin_b, window_id)
        self.assertEqual(code, 404, b_delete)
        b_window, code = self.service.pilot_create_delivery_window(
            admin_b, site_id='site-window-a', weekdays=(0, 1, 2, 3, 4),
            start_time='09:00', end_time='17:00', timezone='UTC')
        self.assertEqual(
            (code, b_window['tenant_id'], b_window['site_id']),
            (201, self.tenant_b, 'site-window-a'))
        self.assertNotEqual(b_window['window_id'], window_id)
        self.assertEqual(
            self.service.pilot_list_delivery_windows(member_a)[0]['count'], 0)
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_a, action='delivery_window_created')), 1)
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_a, action='delivery_window_updated')), 1)
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_a, action='delivery_window_deleted')), 1)


class FuelForecastWiringTests(PilotIntegrationA362Case):
    def test_fuel_usage_recording_forecast_runway_and_isolation(self):
        admin_a, cookie_a, member_a, cookie_m, admin_b, cookie_b = (
            self.principals())
        forecast_now = BASE_UTC + timedelta(hours=12)
        self.service.fuel_forecast._now = lambda: forecast_now.timestamp()
        with self.assertRaises(AuthError):
            self.service.pilot_record_fuel_usage(
                member_a, 'site-a', BASE_UTC.date().isoformat(), 4000)
        invalid_litres, code = self.service.pilot_record_fuel_usage(
            admin_a, 'site-a', BASE_UTC.date().isoformat(), -1)
        self.assertEqual(code, 422, invalid_litres)
        invalid_date, code = self.service.pilot_record_fuel_usage(
            admin_a, 'site-a', 'not-a-date', 4000)
        self.assertEqual(code, 422, invalid_date)
        secret_site, code = self.service.pilot_record_fuel_usage(
            admin_a, 'site-token=' + SECRET_MARKER,
            BASE_UTC.date().isoformat(), 4000)
        self.assertEqual(code, 422, secret_site)
        self.assert_no_secret_text(invalid_litres)
        self.assert_no_secret_text(invalid_date)
        self.assert_no_secret_text(secret_site)

        last_date = BASE_UTC.date()
        last_record = None
        for offset in range(6, -1, -1):
            day = (last_date - timedelta(days=offset)).isoformat()
            record, code = self.service.pilot_record_fuel_usage(
                admin_a, 'site-a', day, 4000)
            self.assertEqual(code, 201, record)
            self.assertEqual(
                (record['tenant_id'], record['site_id'],
                 record['usage_date'], record['litres'],
                 record['recorded_by']),
                (self.tenant_a, 'site-a', day, 4000.0, EMAIL_A))
            self.assert_no_secret_text(record)
            last_record = record
        self.assertEqual(last_record['usage_date'], last_date.isoformat())
        duplicate, code = self.service.pilot_record_fuel_usage(
            admin_a, 'site-a', last_date.isoformat(), 4000)
        self.assertEqual(code, 409, duplicate)
        self.assert_no_secret_text(duplicate)

        got, code = self.service.pilot_get_fuel_usage(
            member_a, 'site-a', last_date.isoformat())
        self.assertEqual((code, got), (200, last_record))
        missing, code = self.service.pilot_get_fuel_usage(
            member_a, 'site-a', (last_date - timedelta(days=30)).isoformat())
        self.assertEqual(code, 404, missing)
        listed, code = self.service.pilot_list_fuel_usage(member_a, 'site-a')
        self.assertEqual((code, listed['count']), (200, 7))
        filtered, code = self.service.pilot_list_fuel_usage(
            member_a, 'site-a',
            start_date=(last_date - timedelta(days=1)).isoformat(),
            end_date=last_date.isoformat())
        self.assertEqual((code, filtered['count']), (200, 2))
        bad_range, code = self.service.pilot_list_fuel_usage(
            member_a, 'site-a', start_date=last_date.isoformat(),
            end_date=(last_date - timedelta(days=1)).isoformat())
        self.assertEqual(code, 422, bad_range)
        self.assert_no_secret_text(listed)
        self.assert_no_secret_text(filtered)

        # Own-tenant stored reading is composed into runway projection without
        # inventing a reading or changing existing readings.
        self.service.pilot_store.insert_readings(
            self.tenant_a,
            [{'site_id': 'site-a', 'measured_at': iso(BASE_UTC),
              'tank_capacity_l': 500000, 'fuel_level_l': 200000,
              'burn_lph': 10000, 'reserve_l': 20000}],
            actor=EMAIL_M, source='manual')
        forecast, code = self.service.pilot_fuel_forecast(
            member_a, 'site-a', trailing_days=7, minimum_days=7,
            horizon_days=7, at=iso(forecast_now))
        self.assertEqual(code, 200, forecast)
        self.assertEqual(
            (forecast['tenant_id'], forecast['site_id'], forecast['status'],
             forecast['forecast_daily_litres_per_day'],
             forecast['confidence_band']['center_litres_per_day'],
             forecast['current_reading_supplied'],
             forecast['runway_days_projection'],
             forecast['runway_hours_projection'],
             forecast['runway_days_lower'], forecast['runway_days_upper'],
             forecast['runway_unknown_reason']),
            (self.tenant_a, 'site-a', 'ok', 4000.0, 4000.0, True, 45.0,
             1080.0, 45.0, 45.0, None))
        self.assert_no_secret_text(forecast)
        no_data, code = self.service.pilot_fuel_forecast(
            member_a, 'site-no-data', trailing_days=7, minimum_days=7,
            horizon_days=7, at=iso(forecast_now))
        self.assertEqual(code, 200, no_data)
        self.assertEqual(
            (no_data['status'], no_data['reason'],
             no_data['current_reading_supplied'],
             no_data['runway_days_projection'],
             no_data['runway_unknown_reason']),
            ('insufficient_data', 'no_usage_records_in_window', False, None,
             'current_reading_required'))
        for kwargs in ({'trailing_days': 6}, {'trailing_days': 7, 'minimum_days': 8},
                       {'minimum_days': 0}, {'horizon_days': 31}):
            bad, code = self.service.pilot_fuel_forecast(
                member_a, 'site-a', at=iso(forecast_now), **kwargs)
            self.assertEqual(code, 422, (kwargs, bad))
            self.assert_no_secret_text(bad)

        # Tenant B isolation: no A usage/readings leak and independent B usage.
        b_list, code = self.service.pilot_list_fuel_usage(admin_b, 'site-a')
        self.assertEqual((code, b_list['count']), (200, 0))
        b_get, code = self.service.pilot_get_fuel_usage(
            admin_b, 'site-a', last_date.isoformat())
        self.assertEqual(code, 404, b_get)
        b_forecast, code = self.service.pilot_fuel_forecast(
            admin_b, 'site-a', trailing_days=7, minimum_days=7,
            horizon_days=7, at=iso(forecast_now))
        self.assertEqual(code, 200, b_forecast)
        self.assertEqual(
            (b_forecast['tenant_id'], b_forecast['status'],
             b_forecast['current_reading_supplied'],
             b_forecast['explicit_usage_records']),
            (self.tenant_b, 'insufficient_data', False, []))
        b_record, code = self.service.pilot_record_fuel_usage(
            admin_b, 'site-a', last_date.isoformat(), 9000)
        self.assertEqual(
            (code, b_record['tenant_id'], b_record['litres']),
            (201, self.tenant_b, 9000.0))
        self.assertEqual(
            self.service.pilot_list_fuel_usage(member_a, 'site-a')[0]['count'],
            7)
        self.assertEqual(
            self.service.pilot_list_fuel_usage(admin_b, 'site-a')[0]['count'],
            1)
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_a, action='fuel_usage_recorded')), 7)
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_b, action='fuel_usage_recorded')), 1)


class ContractWiringTests(PilotIntegrationA362Case):
    def test_contract_create_lifecycle_renewal_expiry_and_isolation(self):
        admin_a, cookie_a, member_a, cookie_m, admin_b, cookie_b = (
            self.principals())
        self.service.contracts._now = lambda: BASE_EPOCH
        with self.assertRaises(AuthError):
            self.service.pilot_create_contract(
                member_a, 'pilot_agreement_unauthorised',
                term_start=BASE_EPOCH, term_end=BASE_EPOCH + 10 * DAY_SECONDS,
                renewal_notice_days=1)
        bad_name, code = self.service.pilot_create_contract(
            admin_a, 'Bad Name', term_start=BASE_EPOCH,
            term_end=BASE_EPOCH + 10 * DAY_SECONDS, renewal_notice_days=1)
        self.assertEqual(code, 422, bad_name)
        bad_terms, code = self.service.pilot_create_contract(
            admin_a, 'pilot_agreement_bad_terms', term_start=BASE_EPOCH,
            term_end=BASE_EPOCH, renewal_notice_days=1)
        self.assertEqual(code, 422, bad_terms)
        duplicate_refs, code = self.service.pilot_create_contract(
            admin_a, 'pilot_agreement_duplicate_refs',
            term_start=BASE_EPOCH, term_end=BASE_EPOCH + 10 * DAY_SECONDS,
            renewal_notice_days=1, document_references=['ref-a', 'ref-a'])
        self.assertEqual(code, 422, duplicate_refs)
        secret_ref, code = self.service.pilot_create_contract(
            admin_a, 'pilot_agreement_secret_ref', term_start=BASE_EPOCH,
            term_end=BASE_EPOCH + 10 * DAY_SECONDS, renewal_notice_days=1,
            document_references=['token=' + SECRET_MARKER])
        self.assertEqual(code, 422, secret_ref)
        for value in (bad_name, bad_terms, duplicate_refs, secret_ref):
            self.assert_no_secret_text(value)

        contract, code = self.service.pilot_create_contract(
            admin_a, 'pilot_agreement_synthetic_a362',
            term_start=BASE_EPOCH, term_end=BASE_EPOCH + 90 * DAY_SECONDS,
            renewal_notice_days=30,
            document_references=['doc-ref-b', 'doc-ref-a'])
        self.assertEqual(code, 201, contract)
        self.assertTrue(contract['contract_id'].startswith('ctr_'))
        self.assertEqual(
            (contract['tenant_id'], contract['name'], contract['status'],
             contract['is_expired'], contract['is_renewal_due'],
             contract['term_start'], contract['term_end'],
             contract['renewal_notice_days'], contract['renewal_due_at'],
             contract['document_references'], contract['created_by'],
             contract['activated_at'], contract['terminated_at']),
            (self.tenant_a, 'pilot_agreement_synthetic_a362', 'draft', False,
             False, float(BASE_EPOCH),
             float(BASE_EPOCH + 90 * DAY_SECONDS), 30,
             float(BASE_EPOCH + 60 * DAY_SECONDS),
             ['doc-ref-a', 'doc-ref-b'], EMAIL_A, None, None))
        self.assert_no_secret_text(contract)
        contract_id = contract['contract_id']
        got, code = self.service.pilot_get_contract(member_a, contract_id)
        self.assertEqual((code, got), (200, contract))
        listed, code = self.service.pilot_list_contracts(member_a)
        self.assertEqual((code, listed['count']), (200, 1))
        events, code = self.service.pilot_list_contract_events(member_a)
        self.assertEqual((code, events['count']), (200, 1))
        self.assertEqual(events['items'][0]['action'], 'contract_created')
        for attempt in (
                lambda: self.service.pilot_activate_contract(
                    member_a, contract_id),
                lambda: self.service.pilot_terminate_contract(
                    member_a, contract_id)):
            with self.assertRaises(AuthError):
                attempt()

        activated, code = self.service.pilot_activate_contract(
            admin_a, contract_id)
        self.assertEqual(
            (code, activated['status'], activated['activated_by'],
             activated['activated_at']),
            (200, 'active', EMAIL_A, float(BASE_EPOCH)))
        activate_again, code = self.service.pilot_activate_contract(
            admin_a, contract_id)
        self.assertEqual(code, 409, activate_again)
        terminated, code = self.service.pilot_terminate_contract(
            admin_a, contract_id)
        self.assertEqual(
            (code, terminated['status'], terminated['terminated_by'],
             terminated['terminated_at']),
            (200, 'terminated', EMAIL_A, float(BASE_EPOCH)))
        repeat_terminate, code = self.service.pilot_terminate_contract(
            admin_a, contract_id)
        self.assertEqual((code, repeat_terminate['status']),
                         (200, 'terminated'))
        events, code = self.service.pilot_list_contract_events(
            member_a, contract_id=contract_id)
        self.assertEqual(
            [row['action'] for row in events['items']],
            ['contract_created', 'contract_activated', 'contract_terminated'])
        self.assertEqual(events['count'], 3)
        self.assert_no_secret_text(events)

        # Renewal-due and expiry are computed read-only from the store clock.
        second, code = self.service.pilot_create_contract(
            admin_a, 'pilot_agreement_expiring_a362',
            term_start=BASE_EPOCH, term_end=BASE_EPOCH + 10 * DAY_SECONDS,
            renewal_notice_days=5)
        self.assertEqual(code, 201, second)
        second_id = second['contract_id']
        second_active, code = self.service.pilot_activate_contract(
            admin_a, second_id)
        self.assertEqual((code, second_active['status']), (200, 'active'))
        due_epoch = BASE_EPOCH + 5 * DAY_SECONDS
        self.service.contracts._now = lambda: due_epoch
        due_contract, code = self.service.pilot_get_contract(
            member_a, second_id)
        self.assertEqual(
            (code, due_contract['status'], due_contract['is_expired'],
             due_contract['is_renewal_due'], due_contract['renewal_due_at']),
            (200, 'active', False, True, float(due_epoch)))
        due_list, code = self.service.pilot_list_contracts(
            member_a, status='active', renewal_due=True)
        self.assertEqual(
            (code, due_list['count'],
             [item['contract_id'] for item in due_list['items']]),
            (200, 1, [second_id]))
        self.service.contracts._now = lambda: BASE_EPOCH + 10 * DAY_SECONDS
        expired, code = self.service.pilot_get_contract(member_a, second_id)
        self.assertEqual(
            (code, expired['status'], expired['is_expired'],
             expired['is_renewal_due']),
            (200, 'expired', True, False))
        expired_list, code = self.service.pilot_list_contracts(
            member_a, status='expired', renewal_due=False)
        self.assertEqual(
            (code, expired_list['count'],
             expired_list['items'][0]['contract_id']),
            (200, 1, second_id))
        activate_expired, code = self.service.pilot_activate_contract(
            admin_a, second_id)
        self.assertEqual(code, 409, activate_expired)
        terminate_expired, code = self.service.pilot_terminate_contract(
            admin_a, second_id)
        self.assertEqual(code, 409, terminate_expired)
        second_events, code = self.service.pilot_list_contract_events(
            member_a, contract_id=second_id)
        self.assertEqual(
            (code, second_events['count'],
             [row['action'] for row in second_events['items']]),
            (200, 2, ['contract_created', 'contract_activated']))
        bad_status, code = self.service.pilot_list_contracts(
            member_a, status='bogus')
        self.assertEqual(code, 422, bad_status)
        bad_renewal_filter, code = self.service.pilot_list_contracts(
            member_a, renewal_due='yes')
        self.assertEqual(code, 422, bad_renewal_filter)
        bad_id, code = self.service.pilot_get_contract(member_a, 'not-a-contract-id')
        self.assertEqual(code, 422, bad_id)

        # Tenant B isolation and independent own-tenant contract.
        b_get, code = self.service.pilot_get_contract(admin_b, contract_id)
        self.assertEqual(code, 404, b_get)
        b_list, code = self.service.pilot_list_contracts(admin_b)
        self.assertEqual((code, b_list['count']), (200, 0))
        b_events, code = self.service.pilot_list_contract_events(admin_b)
        self.assertEqual((code, b_events['count']), (200, 0))
        b_activate, code = self.service.pilot_activate_contract(
            admin_b, contract_id)
        self.assertEqual(code, 404, b_activate)
        b_terminate, code = self.service.pilot_terminate_contract(
            admin_b, contract_id)
        self.assertEqual(code, 404, b_terminate)
        b_contract, code = self.service.pilot_create_contract(
            admin_b, 'pilot_agreement_synthetic_a362',
            term_start=BASE_EPOCH, term_end=BASE_EPOCH + 10 * DAY_SECONDS,
            renewal_notice_days=1)
        self.assertEqual(
            (code, b_contract['tenant_id'], b_contract['status']),
            (201, self.tenant_b, 'draft'))
        self.assertNotEqual(b_contract['contract_id'], contract_id)
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_a, action='contract_created')), 2)
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_a, action='contract_activated')), 2)
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_a, action='contract_terminated')), 1)


class BillingLedgerWiringTests(PilotIntegrationA362Case):
    def test_billing_charge_reversal_totals_idempotency_and_isolation(self):
        admin_a, cookie_a, member_a, cookie_m, admin_b, cookie_b = (
            self.principals())
        self.service.billing_ledger._now = lambda: BASE_EPOCH
        for attempt in (
                lambda: self.service.pilot_record_billing_charge(
                    member_a, 'member-key', 'api_calls', 1, 100, 'AUD'),
                lambda: self.service.pilot_reverse_billing_charge(
                    member_a, 'bil-a362-001', 'member-rev')):
            with self.assertRaises(AuthError):
                attempt()

        charge, code = self.service.pilot_record_billing_charge(
            admin_a, 'key-1', 'api_calls', 25, 1250, 'AUD',
            occurred_at=BASE_UTC, entry_id='bil-a362-001')
        self.assertEqual(code, 201, charge)
        self.assertEqual(
            (charge['tenant_id'], charge['entry_id'],
             charge['entry_type'], charge['idempotency_key'],
             charge['metric'], charge['quantity'], charge['amount_minor'],
             charge['currency_code'], charge['occurred_at'],
             charge['reversal_of'], charge['recorded'],
             charge['idempotent_replay']),
            (self.tenant_a, 'bil-a362-001', 'charge', 'key-1', 'api_calls',
             25, 1250, 'AUD', BASE_UTC.isoformat(timespec='microseconds'),
             None, True, False))
        self.assert_no_secret_text(charge)
        replay, code = self.service.pilot_record_billing_charge(
            admin_a, 'key-1', 'api_calls', 25, 1250, 'AUD',
            occurred_at=BASE_UTC)
        self.assertEqual(
            (code, replay['entry_id'], replay['recorded'],
             replay['idempotent_replay'], replay['amount_minor']),
            (200, 'bil-a362-001', False, True, 1250))
        conflict, code = self.service.pilot_record_billing_charge(
            admin_a, 'key-1', 'api_calls', 25, 1251, 'AUD',
            occurred_at=BASE_UTC)
        self.assertEqual(code, 409, conflict)
        bad_currency, code = self.service.pilot_record_billing_charge(
            admin_a, 'bad-currency', 'api_calls', 1, 100, 'JPY')
        self.assertEqual(code, 422, bad_currency)
        bad_metric, code = self.service.pilot_record_billing_charge(
            admin_a, 'bad-metric', 'pricing', 1, 100, 'AUD')
        self.assertEqual(code, 422, bad_metric)
        bad_amount, code = self.service.pilot_record_billing_charge(
            admin_a, 'bad-amount', 'api_calls', 1, -1, 'AUD')
        self.assertEqual(code, 422, bad_amount)
        secret_key, code = self.service.pilot_record_billing_charge(
            admin_a, 'token=' + SECRET_MARKER, 'api_calls', 1, 100, 'AUD')
        self.assertEqual(code, 422, secret_key)
        for value in (conflict, bad_currency, bad_metric, bad_amount,
                      secret_key):
            self.assert_no_secret_text(value)

        got, code = self.service.pilot_get_billing_entry(
            member_a, 'bil-a362-001')
        expected_entry = {
            key: charge[key] for key in (
                'entry_id', 'tenant_id', 'entry_type', 'idempotency_key',
                'metric', 'quantity', 'amount_minor', 'currency_code',
                'occurred_at', 'recorded_at', 'reversal_of')}
        self.assertEqual((code, got), (200, expected_entry))
        by_key, code = self.service.pilot_get_billing_entry_by_idempotency_key(
            member_a, 'key-1')
        self.assertEqual((code, by_key), (200, expected_entry))
        self.assertEqual(got['entry_id'], 'bil-a362-001')
        missing_entry, code = self.service.pilot_get_billing_entry(
            member_a, 'bil-missing')
        self.assertEqual(code, 404, missing_entry)
        missing_key, code = (
            self.service.pilot_get_billing_entry_by_idempotency_key(
                member_a, 'key-missing'))
        self.assertEqual(code, 404, missing_key)
        listed, code = self.service.pilot_list_billing_entries(member_a)
        self.assertEqual((code, listed['count']), (200, 1))
        period_entries, code = self.service.pilot_billing_entries_for_period(
            member_a, period='day', at=BASE_UTC)
        self.assertEqual((code, period_entries['count']), (200, 1))
        totals, code = self.service.pilot_billing_period_totals(
            member_a, period='month', at=BASE_UTC)
        self.assertEqual(code, 200, totals)
        aud = totals['currencies']['AUD']
        self.assertEqual(
            (aud['charge_amount_minor'], aud['reversal_amount_minor'],
             aud['net_amount_minor'], aud['charge_entry_count'],
             aud['entry_count']),
            (1250, 0, 1250, 1, 1))
        self.assert_no_secret_text(listed)
        self.assert_no_secret_text(totals)
        for kwargs in ({'period': 'year'}, {'currency_code': 'JPY'},
                       {'metric': 'pricing'}):
            bad, code = self.service.pilot_list_billing_entries(
                member_a, **kwargs)
            self.assertEqual(code, 422, (kwargs, bad))
            self.assert_no_secret_text(bad)

        reversal, code = self.service.pilot_reverse_billing_charge(
            admin_a, 'bil-a362-001', 'rev-1', occurred_at=BASE_UTC,
            entry_id='bil-a362-rev-001')
        self.assertEqual(code, 201, reversal)
        self.assertEqual(
            (reversal['tenant_id'], reversal['entry_id'],
             reversal['entry_type'], reversal['idempotency_key'],
             reversal['metric'], reversal['quantity'],
             reversal['amount_minor'], reversal['currency_code'],
             reversal['reversal_of'], reversal['recorded'],
             reversal['idempotent_replay']),
            (self.tenant_a, 'bil-a362-rev-001', 'reversal', 'rev-1',
             'api_calls', -25, -1250, 'AUD', 'bil-a362-001', True, False))
        self.assert_no_secret_text(reversal)
        reverse_replay, code = self.service.pilot_reverse_billing_charge(
            admin_a, 'bil-a362-001', 'rev-1', occurred_at=BASE_UTC)
        self.assertEqual(
            (code, reverse_replay['entry_id'], reverse_replay['recorded'],
             reverse_replay['idempotent_replay']),
            (200, 'bil-a362-rev-001', False, True))
        reverse_again, code = self.service.pilot_reverse_billing_charge(
            admin_a, 'bil-a362-001', 'rev-2', occurred_at=BASE_UTC)
        self.assertEqual(code, 409, reverse_again)
        reverse_missing, code = self.service.pilot_reverse_billing_charge(
            admin_a, 'bil-missing', 'rev-missing', occurred_at=BASE_UTC)
        self.assertEqual(code, 404, reverse_missing)
        self.assert_no_secret_text(reverse_again)
        self.assert_no_secret_text(reverse_missing)

        listed, code = self.service.pilot_list_billing_entries(member_a)
        self.assertEqual((code, listed['count']), (200, 2))
        self.assertEqual(
            [item['entry_type'] for item in listed['items']],
            ['charge', 'reversal'])
        totals, code = self.service.pilot_billing_period_totals(
            member_a, period='month', at=BASE_UTC, currency_code='AUD')
        self.assertEqual(code, 200, totals)
        aud = totals['currencies']['AUD']
        self.assertEqual(
            (aud['charge_amount_minor'], aud['reversal_amount_minor'],
             aud['net_amount_minor'], aud['charge_entry_count'],
             aud['reversal_entry_count'], aud['entry_count']),
            (1250, -1250, 0, 1, 1, 2))

        # Tenant B isolation and independent same-idempotency-key charge.
        b_get, code = self.service.pilot_get_billing_entry(
            admin_b, 'bil-a362-001')
        self.assertEqual(code, 404, b_get)
        b_by_key, code = (
            self.service.pilot_get_billing_entry_by_idempotency_key(
                admin_b, 'key-1'))
        self.assertEqual(code, 404, b_by_key)
        b_list, code = self.service.pilot_list_billing_entries(admin_b)
        self.assertEqual((code, b_list['count']), (200, 0))
        b_totals_empty, code = self.service.pilot_billing_period_totals(
            admin_b, period='month', at=BASE_UTC)
        self.assertEqual(
            (code, b_totals_empty['currency_count'],
             b_totals_empty['currencies']),
            (200, 0, {}))
        b_charge, code = self.service.pilot_record_billing_charge(
            admin_b, 'key-1', 'api_calls', 2, 200, 'USD',
            occurred_at=BASE_UTC, entry_id='bil-b-001')
        self.assertEqual(
            (code, b_charge['tenant_id'], b_charge['entry_id'],
             b_charge['amount_minor'], b_charge['currency_code']),
            (201, self.tenant_b, 'bil-b-001', 200, 'USD'))
        b_lookup, code = (
            self.service.pilot_get_billing_entry_by_idempotency_key(
                admin_b, 'key-1'))
        self.assertEqual((code, b_lookup['entry_id']),
                         (200, 'bil-b-001'))
        a_totals, code = self.service.pilot_billing_period_totals(
            member_a, period='month', at=BASE_UTC, currency_code='AUD')
        self.assertEqual((code, a_totals['currencies']['AUD']
                          ['net_amount_minor']), (200, 0))
        b_totals, code = self.service.pilot_billing_period_totals(
            admin_b, period='month', at=BASE_UTC, currency_code='USD')
        self.assertEqual(
            (code, b_totals['currencies']['USD']['net_amount_minor']),
            (200, 200))
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_a, action='billing_charge_recorded')), 1)
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_a, action='billing_charge_reversed')), 1)


class SharedStorageAndLegacyContractsTests(PilotIntegrationA362Case):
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
            'pilot_supplier_registry_suppliers',
            'pilot_supplier_registry_events', 'pilot_delivery_windows',
            'pilot_delivery_window_history', 'pilot_fuel_usage_daily',
            'pilot_contracts', 'pilot_contract_events',
            'pilot_billing_ledger_entries',
            'pilot_fuel_threshold_rules', 'pilot_site_registry_sites',
            'pilot_access_review_campaigns', 'pilot_sla_policies',
            'pilot_readings', 'pilot_audit', 'pilot_onboarding_steps',
            'pilot_quota_policies', 'pilot_deletion_requests',
            'pilot_export_requests'} <= tables)

        forged = dict(admin_a)
        forged['tenant_id'] = self.tenant_b
        for operation in (
                lambda: self.service.pilot_supplier_registry_list_suppliers(
                    forged),
                lambda: self.service.pilot_list_delivery_windows(forged),
                lambda: self.service.pilot_list_fuel_usage(forged, 'site-a'),
                lambda: self.service.pilot_list_contracts(forged),
                lambda: self.service.pilot_list_billing_entries(forged)):
            with self.assertRaises(AuthError):
                operation()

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
        # pinned 18 ops/16 paths; service-level wiring only in A362 scope).
        blocked_paths = (
            '/api/pilot/suppliers', '/api/pilot/delivery-windows',
            '/api/pilot/fuel-forecast', '/api/pilot/contracts',
            '/api/pilot/billing-ledger')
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
