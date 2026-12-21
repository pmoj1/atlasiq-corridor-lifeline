"""A356 focused synthetic tests: live pilot API wiring round 5.

Loopback HTTP auth + service calls + disposable temp SQLite only; no real
credentials, customer data, network/provider calls, sending or frontend edits.
Proves authenticated own-tenant service wiring for:
- A345 fuel threshold rules/state/history dry-run evaluation and isolation;
- A346 tenant site metadata/lifecycle registry and example-only allowlist;
- A347 expected/confirmed delivery records, variance/timing and idempotency;
- A348 access-review campaigns over own-tenant active users, reviewer-only
  final decisions, automatic completion, overdue computation and isolation;
- A349 tenant SLA target policies, history and stored-policy evaluation
  composing existing synthetic availability/incident inputs;
- shared existing private pilot.sqlite3 storage (0600, no new database files),
  legacy default route contracts unchanged, new HTTP workflow routes blocked
  by the pinned route-inventory/OpenAPI/CLI contract (404 no secret logs).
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

TOKEN = 'a356-token-synthetic-do-not-leak-0001'
PASSWORD_A = 'synthetic-A356-password-alpha-9f3a'
PASSWORD_M = 'synthetic-A356-password-member-5d2e'
PASSWORD_D = 'synthetic-A356-password-disabled-6b1c'
PASSWORD_B = 'synthetic-A356-password-beta-8e2b'
EMAIL_A = 'synthetic-a356-alpha@example.invalid'
EMAIL_M = 'synthetic-a356-member@example.invalid'
EMAIL_D = 'synthetic-a356-disabled@example.invalid'
EMAIL_B = 'synthetic-a356-beta@example.invalid'
SECRET_MARKER = 'SYNTHETIC_A356_SECRET_MARKER_DO_NOT_ECHO'
BASE_UTC = datetime(2026, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
BASE_EPOCH = BASE_UTC.timestamp()
BANDS = {'low': 3600, 'medium': 1800, 'high': 600, 'critical': 300}


def iso(moment):
    return moment.astimezone(timezone.utc).isoformat()


class PilotIntegrationA356Case(unittest.TestCase):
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
        self.tenant_a = self.service.auth.create_tenant('Synthetic A356 Alpha')
        self.tenant_b = self.service.auth.create_tenant('Synthetic A356 Beta')
        self.service.auth.create_user(
            self.tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        self.service.auth.create_user(
            self.tenant_a, EMAIL_M, PASSWORD_M, 'member')
        self.service.auth.create_user(
            self.tenant_a, EMAIL_D, PASSWORD_D, 'member')
        self.service.auth.disable_user(self.tenant_a, EMAIL_D)
        self.service.auth.create_user(
            self.tenant_b, EMAIL_B, PASSWORD_B, 'admin')
        self.secret_markers = [
            TOKEN, PASSWORD_A, PASSWORD_M, PASSWORD_D, PASSWORD_B,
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


class FuelThresholdWiringTests(PilotIntegrationA356Case):
    def test_fuel_threshold_rules_dry_run_history_roles_and_isolation(self):
        admin_a, cookie_a, member_a, cookie_m, admin_b, cookie_b = (
            self.principals())
        self.service.fuel_thresholds._now = lambda: BASE_EPOCH
        with self.assertRaises(AuthError):
            self.service.pilot_set_fuel_threshold_rule(
                member_a, 'site-fuel-a', 8, 2)
        rule, code = self.service.pilot_set_fuel_threshold_rule(
            admin_a, 'site-fuel-a', 8, 2, hysteresis_hours=1,
            cooldown_seconds=300, escalation_tiers=2,
            label='Synthetic A356 fuel rule')
        self.assertEqual(code, 200, rule)
        self.assertEqual(
            (rule['tenant_id'], rule['site_id'], rule['warning_hours'],
             rule['critical_hours'], rule['revision']),
            (self.tenant_a, 'site-fuel-a', 8, 2, 1))
        self.assert_no_secret_text(rule)

        member_rule, code = self.service.pilot_get_fuel_threshold_rule(
            member_a, 'site-fuel-a')
        self.assertEqual((code, member_rule), (200, rule))
        listed, code = self.service.pilot_list_fuel_threshold_rules(member_a)
        self.assertEqual((code, listed['count']), (200, 1))
        self.assert_no_secret_text(listed)

        measured = iso(BASE_UTC)
        warning, code = self.service.pilot_evaluate_fuel_threshold(
            member_a, 'site-fuel-a',
            {'hours_to_reserve': 5.0, 'reading_id': 'syn-rd-1',
             'measured_at': measured},
            at=iso(BASE_UTC + timedelta(minutes=5)))
        self.assertEqual(code, 200, warning)
        self.assertEqual(
            (warning['tenant_id'], warning['active_level'],
             warning['alert_emitted'], warning['escalation_tier'],
             warning['dry_run'], warning['sending_performed'],
             warning['external_calls']),
            (self.tenant_a, 'warning', True, 1, True, False, 0))
        self.assertEqual(len(warning['alerts']), 1)
        self.assert_no_secret_text(warning)

        suppressed, code = self.service.pilot_evaluate_fuel_threshold(
            member_a, 'site-fuel-a',
            {'hours_to_reserve': 4.0, 'reading_id': 'syn-rd-2'},
            at=iso(BASE_UTC + timedelta(minutes=6)))
        self.assertEqual(code, 200, suppressed)
        self.assertEqual(
            (suppressed['active_level'], suppressed['alert_emitted'],
             suppressed['suppressed_reason'], suppressed['escalation_tier']),
            ('warning', False, 'cooldown', 1))
        self.assert_no_secret_text(suppressed)

        critical, code = self.service.pilot_evaluate_fuel_threshold(
            member_a, 'site-fuel-a',
            {'hours_to_reserve': 1.0, 'reading_id': 'syn-rd-3'},
            at=iso(BASE_UTC + timedelta(minutes=10)))
        self.assertEqual(code, 200, critical)
        self.assertEqual(
            (critical['active_level'], critical['alert_emitted'],
             critical['escalation_tier'], critical['tier_capped']),
            ('critical', True, 2, True))
        self.assert_no_secret_text(critical)

        state, code = self.service.pilot_get_fuel_threshold_state(
            member_a, 'site-fuel-a')
        self.assertEqual(
            (code, state['active_level'], state['last_reading_id']),
            (200, 'critical', 'syn-rd-3'))
        self.assert_no_secret_text(state)

        # Reading scope mismatch is refused without mutating own state.
        scoped, code = self.service.pilot_evaluate_fuel_threshold(
            member_a, 'site-fuel-a',
            {'hours_to_reserve': 5, 'tenant_id': self.tenant_b},
            at=iso(BASE_UTC + timedelta(minutes=11)))
        self.assertEqual(code, 403, scoped)
        self.assertEqual(scoped,
                         {'error': 'Reading does not match requested tenant/site'})
        self.assert_no_secret_text(scoped)
        unchanged, code = self.service.pilot_get_fuel_threshold_state(
            member_a, 'site-fuel-a')
        self.assertEqual((code, unchanged), (200, state))

        history, code = self.service.pilot_list_fuel_threshold_history(
            member_a, site_id='site-fuel-a', action='alert_emitted')
        self.assertEqual((code, history['count']), (200, 2))
        self.assert_no_secret_text(history)
        with self.assertRaises(AuthError):
            self.service.pilot_delete_fuel_threshold_rule(
                member_a, 'site-fuel-a')

        invalid, code = self.service.pilot_set_fuel_threshold_rule(
            admin_a, 'site-fuel-b', 2, 2)
        self.assertEqual(code, 422, invalid)
        secret_label, code = self.service.pilot_set_fuel_threshold_rule(
            admin_a, 'site-fuel-c', 8, 2,
            label='token=' + SECRET_MARKER)
        self.assertEqual(code, 422, secret_label)
        self.assert_no_secret_text(secret_label)
        self.assertEqual(
            self.service.pilot_list_fuel_threshold_rules(admin_a)[0]['count'],
            1)

        # Tenant B cannot read/delete A's rule and owns independent state.
        missing, code = self.service.pilot_get_fuel_threshold_rule(
            admin_b, 'site-fuel-a')
        self.assertEqual(code, 404, missing)
        b_missing, code = self.service.pilot_delete_fuel_threshold_rule(
            admin_b, 'site-fuel-a')
        self.assertEqual(code, 404, b_missing)
        self.assertEqual(
            self.service.pilot_list_fuel_threshold_rules(admin_b)[0]['count'],
            0)
        b_rule, code = self.service.pilot_set_fuel_threshold_rule(
            admin_b, 'site-fuel-a', 12, 4)
        self.assertEqual((code, b_rule['tenant_id']), (200, self.tenant_b))
        a_rules = self.service.pilot_list_fuel_threshold_rules(admin_a)[0]
        self.assertEqual(a_rules['count'], 1)
        self.assertEqual(a_rules['items'][0]['warning_hours'], 8)

        deleted, code = self.service.pilot_delete_fuel_threshold_rule(
            admin_a, 'site-fuel-a')
        self.assertEqual((code, deleted['tenant_id'], deleted['site_id']),
                         (200, self.tenant_a, 'site-fuel-a'))
        gone, code = self.service.pilot_get_fuel_threshold_rule(
            admin_a, 'site-fuel-a')
        self.assertEqual(code, 404, gone)
        all_history, code = self.service.pilot_list_fuel_threshold_history(
            admin_a)
        self.assertEqual(code, 200)
        self.assertIn('rule_deleted',
                      [row['action'] for row in all_history['items']])
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_a, action='fuel_threshold_rule_set')), 1)
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_a, action='fuel_threshold_evaluated')), 3)
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_a, action='fuel_threshold_rule_deleted')), 1)


class SiteRegistryWiringTests(PilotIntegrationA356Case):
    def test_site_registry_allowlist_lifecycle_roles_and_isolation(self):
        admin_a, cookie_a, member_a, cookie_m, admin_b, cookie_b = (
            self.principals())
        self.service.site_registry._now = lambda: BASE_EPOCH
        allowlist, code = self.service.pilot_site_registry_allowlist(member_a)
        self.assertEqual(code, 200, allowlist)
        self.assertIn('example-region-alpha', allowlist['allowed_regions'])
        self.assertIs(allowlist['allowlist_example_only'], True)
        self.assertEqual(allowlist['allowlist_label'],
                         'example-only-not-a-customer-commitment')
        self.assertIn('Synthetic example', allowlist['allowlist_notice'])
        self.assert_no_secret_text(allowlist)
        region = allowlist['allowed_regions'][0]

        with self.assertRaises(AuthError):
            self.service.pilot_site_registry_create_site(
                member_a, name='Synthetic Unauthorised Site', region=region,
                timezone='UTC', storage_capacity_litres=500000,
                reserve_floor_litres=50000)
        bad_region, code = self.service.pilot_site_registry_create_site(
            admin_a, name='Synthetic Bad Region Site',
            region='not-allowed-region', timezone='UTC',
            storage_capacity_litres=500000, reserve_floor_litres=50000)
        self.assertEqual(code, 422, bad_region)
        self.assert_no_secret_text(bad_region)

        site, code = self.service.pilot_site_registry_create_site(
            admin_a, name='Synthetic A356 Site', region=region, timezone='UTC',
            storage_capacity_litres=500000, reserve_floor_litres=50000)
        self.assertEqual(code, 201, site)
        self.assertTrue(site['site_id'].startswith('site_'))
        self.assertEqual(
            (site['tenant_id'], site['status'], site['revision'],
             site['is_active'], site['region_allowlist_example_only'],
             site['external_calls']),
            (self.tenant_a, 'active', 1, True, True, 0))
        self.assert_no_secret_text(site)

        duplicate, code = self.service.pilot_site_registry_create_site(
            admin_a, name='  synthetic a356 site  ', region=region,
            timezone='UTC', storage_capacity_litres=500000,
            reserve_floor_litres=50000)
        self.assertEqual(code, 409, duplicate)
        self.assert_no_secret_text(duplicate)

        site_id = site['site_id']
        got, code = self.service.pilot_site_registry_get_site(
            member_a, site_id)
        self.assertEqual((code, got), (200, site))
        listed, code = self.service.pilot_site_registry_list_sites(member_a)
        self.assertEqual((code, listed['count']), (200, 1))
        self.assert_no_secret_text(listed)
        for attempt in (
                lambda: self.service.pilot_site_registry_update_site(
                    member_a, site_id, name='Synthetic Unauthorised Update'),
                lambda: self.service.pilot_site_registry_decommission_site(
                    member_a, site_id),
                lambda: self.service.pilot_site_registry_reactivate_site(
                    member_a, site_id)):
            with self.assertRaises(AuthError):
                attempt()

        updated, code = self.service.pilot_site_registry_update_site(
            admin_a, site_id, name='Synthetic A356 Site Renamed',
            reserve_floor_litres=60000, reason='Synthetic metadata update')
        self.assertEqual(code, 200, updated)
        self.assertEqual(
            (updated['name'], updated['reserve_floor_litres'],
             updated['revision']),
            ('Synthetic A356 Site Renamed', 60000.0, 2))
        events, code = self.service.pilot_site_registry_list_events(
            member_a, site_id=site_id)
        self.assertEqual((code, events['count']), (200, 2))
        self.assertEqual([row['action'] for row in events['items']],
                         ['created', 'updated'])
        self.assert_no_secret_text(events)

        decommissioned, code = self.service.pilot_site_registry_decommission_site(
            admin_a, site_id, reason='Synthetic decommission')
        self.assertEqual(
            (code, decommissioned['status'],
             decommissioned['is_decommissioned'], decommissioned['revision']),
            (200, 'decommissioned', True, 3))
        blocked_update, code = self.service.pilot_site_registry_update_site(
            admin_a, site_id, name='Synthetic Blocked Update')
        self.assertEqual(code, 409, blocked_update)
        self.assert_no_secret_text(blocked_update)
        reactivated, code = self.service.pilot_site_registry_reactivate_site(
            admin_a, site_id, reason='Synthetic reactivate')
        self.assertEqual(
            (code, reactivated['status'], reactivated['is_active'],
             reactivated['revision']),
            (200, 'active', True, 4))
        active_listing, code = self.service.pilot_site_registry_list_sites(
            member_a, status='active', region=region)
        self.assertEqual((code, active_listing['count']), (200, 1))
        events, code = self.service.pilot_site_registry_list_events(
            member_a, site_id=site_id)
        self.assertEqual(
            [row['action'] for row in events['items']],
            ['created', 'updated', 'decommissioned', 'reactivated'])

        # Tenant B isolation and independent own-tenant site.
        b_list, code = self.service.pilot_site_registry_list_sites(admin_b)
        self.assertEqual((code, b_list['count']), (200, 0))
        b_get, code = self.service.pilot_site_registry_get_site(
            admin_b, site_id)
        self.assertEqual(code, 404, b_get)
        b_update, code = self.service.pilot_site_registry_update_site(
            admin_b, site_id, name='Synthetic Cross Tenant Update')
        self.assertEqual(code, 404, b_update)
        b_decommission, code = (
            self.service.pilot_site_registry_decommission_site(admin_b, site_id))
        self.assertEqual(code, 404, b_decommission)
        b_site, code = self.service.pilot_site_registry_create_site(
            admin_b, name='Synthetic A356 Beta Site', region=region,
            timezone='UTC', storage_capacity_litres=300000,
            reserve_floor_litres=25000)
        self.assertEqual(
            (code, b_site['tenant_id'], b_site['status']),
            (201, self.tenant_b, 'active'))
        self.assertNotEqual(b_site['site_id'], site_id)
        self.assertEqual(
            self.service.pilot_site_registry_get_site(admin_a, site_id)[0]
            ['name'], 'Synthetic A356 Site Renamed')
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_a, action='site_registry_site_created')), 1)
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_a, action='site_registry_site_decommissioned')), 1)
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_a, action='site_registry_site_reactivated')), 1)


class DeliveryConfirmationWiringTests(PilotIntegrationA356Case):
    def test_delivery_schedule_confirm_idempotency_timing_and_isolation(self):
        admin_a, cookie_a, member_a, cookie_m, admin_b, cookie_b = (
            self.principals())
        self.service.delivery_confirmations._now = lambda: BASE_EPOCH
        for attempt in (
                lambda: self.service.pilot_schedule_delivery(
                    member_a, site_id='site-del-a',
                    scheduled_window_start=iso(BASE_UTC + timedelta(hours=1)),
                    scheduled_window_end=iso(BASE_UTC + timedelta(hours=2)),
                    expected_litres=10000),
                lambda: self.service.pilot_confirm_delivery(
                    member_a, 'dlv-synthetic-a356',
                    confirmed_litres=10000)):
            with self.assertRaises(AuthError):
                attempt()

        invalid, code = self.service.pilot_schedule_delivery(
            admin_a, site_id='site-del-a',
            scheduled_window_start=iso(BASE_UTC),
            scheduled_window_end=iso(BASE_UTC + timedelta(hours=1)),
            expected_litres=-5)
        self.assertEqual(code, 422, invalid)
        self.assert_no_secret_text(invalid)

        scheduled, code = self.service.pilot_schedule_delivery(
            admin_a, site_id='site-del-a',
            scheduled_window_start=iso(BASE_UTC + timedelta(minutes=30)),
            scheduled_window_end=iso(BASE_UTC + timedelta(hours=2)),
            expected_litres=10000, tolerance_litres=100,
            delivery_id='dlv-synthetic-a356',
            at=iso(BASE_UTC))
        self.assertEqual(code, 201, scheduled)
        delivery = scheduled['delivery']
        self.assertEqual(
            (delivery['tenant_id'], delivery['delivery_id'],
             delivery['status'], delivery['timing_state'],
             delivery['missed_flag'], delivery['late_flag']),
            (self.tenant_a, 'dlv-synthetic-a356', 'pending', 'scheduled',
             False, False))
        self.assertEqual(scheduled['audit']['action'],
                         'expected_delivery_scheduled')
        self.assert_no_secret_text(scheduled)

        before_window, code = self.service.pilot_get_delivery(
            member_a, 'dlv-synthetic-a356',
            at=iso(BASE_UTC + timedelta(minutes=15)))
        self.assertEqual(
            (code, before_window['timing_state']), (200, 'scheduled'))
        in_window, code = self.service.pilot_get_delivery(
            member_a, 'dlv-synthetic-a356',
            at=iso(BASE_UTC + timedelta(hours=1)))
        self.assertEqual(
            (code, in_window['timing_state'], in_window['missed_flag']),
            (200, 'awaiting_confirmation', False))
        pending_list, code = self.service.pilot_list_deliveries(
            member_a, site_id='site-del-a', status='pending',
            at=iso(BASE_UTC + timedelta(hours=1)))
        self.assertEqual((code, pending_list['count']), (200, 1))
        audit_before, code = self.service.pilot_list_delivery_audit(
            member_a, delivery_id='dlv-synthetic-a356')
        self.assertEqual((code, audit_before['count']), (200, 1))
        self.assert_no_secret_text(pending_list)
        self.assert_no_secret_text(audit_before)

        confirmed, code = self.service.pilot_confirm_delivery(
            admin_a, 'dlv-synthetic-a356', confirmed_litres=10050,
            idempotency_key='syn-a356-key-1',
            at=iso(BASE_UTC + timedelta(minutes=90)))
        self.assertEqual(code, 200, confirmed)
        delivered = confirmed['delivery']
        self.assertEqual(
            (confirmed['changed'], delivered['status'],
             delivered['variance_litres'], delivered['variance_flag'],
             delivered['timing_state'], delivered['late_flag'],
             delivered['missed_flag'], delivered['confirmation_key']),
            (True, 'confirmed', 50.0, False, 'on_time', False, False,
             'syn-a356-key-1'))
        self.assertEqual(confirmed['audit']['action'], 'delivery_confirmed')
        self.assert_no_secret_text(confirmed)

        replay, code = self.service.pilot_confirm_delivery(
            admin_a, 'dlv-synthetic-a356', confirmed_litres=10050,
            idempotency_key='syn-a356-key-1',
            at=iso(BASE_UTC + timedelta(hours=2)))
        self.assertEqual(
            (code, replay['changed'], replay['audit'],
             replay['delivery']['confirmed_at']),
            (200, False, None, delivered['confirmed_at']))
        different_litres, code = self.service.pilot_confirm_delivery(
            admin_a, 'dlv-synthetic-a356', confirmed_litres=10051,
            at=iso(BASE_UTC + timedelta(hours=2)))
        self.assertEqual(code, 409, different_litres)
        different_key, code = self.service.pilot_confirm_delivery(
            admin_a, 'dlv-synthetic-a356', confirmed_litres=10050,
            idempotency_key='syn-a356-other-key',
            at=iso(BASE_UTC + timedelta(hours=2)))
        self.assertEqual(code, 409, different_key)
        self.assert_no_secret_text(different_litres)
        self.assert_no_secret_text(different_key)

        pending, code = self.service.pilot_schedule_delivery(
            admin_a, site_id='site-del-b',
            scheduled_window_start=iso(BASE_UTC + timedelta(days=1)),
            scheduled_window_end=iso(BASE_UTC + timedelta(days=1, hours=1)),
            expected_litres=5000, tolerance_litres=0,
            delivery_id='dlv-synthetic-pending',
            at=iso(BASE_UTC + timedelta(hours=12)))
        self.assertEqual(
            (code, pending['delivery']['timing_state'],
             pending['delivery']['missed_flag']),
            (201, 'scheduled', False))
        missed, code = self.service.pilot_get_delivery(
            member_a, 'dlv-synthetic-pending',
            at=iso(BASE_UTC + timedelta(days=1, hours=2)))
        self.assertEqual(
            (code, missed['status'], missed['timing_state'],
             missed['missed_flag'], missed['late_flag']),
            (200, 'pending', 'missed', True, False))
        audit_after, code = self.service.pilot_list_delivery_audit(
            member_a, delivery_id='dlv-synthetic-a356')
        self.assertEqual((code, audit_after['count']), (200, 2))
        self.assertEqual(
            [row['action'] for row in audit_after['items']],
            ['delivery_confirmed', 'expected_delivery_scheduled'])

        # Tenant B isolation and independent same-id delivery.
        b_list, code = self.service.pilot_list_deliveries(admin_b)
        self.assertEqual((code, b_list['count']), (200, 0))
        b_get, code = self.service.pilot_get_delivery(
            admin_b, 'dlv-synthetic-a356')
        self.assertEqual(code, 404, b_get)
        b_confirm, code = self.service.pilot_confirm_delivery(
            admin_b, 'dlv-synthetic-a356', confirmed_litres=10050)
        self.assertEqual(code, 404, b_confirm)
        b_audit, code = self.service.pilot_list_delivery_audit(admin_b)
        self.assertEqual((code, b_audit['count']), (200, 0))
        b_scheduled, code = self.service.pilot_schedule_delivery(
            admin_b, site_id='site-del-a',
            scheduled_window_start=iso(BASE_UTC),
            scheduled_window_end=iso(BASE_UTC + timedelta(hours=1)),
            expected_litres=10000, delivery_id='dlv-synthetic-a356',
            at=iso(BASE_UTC))
        self.assertEqual(
            (code, b_scheduled['delivery']['tenant_id'],
             b_scheduled['delivery']['status']),
            (201, self.tenant_b, 'pending'))
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_a, action='delivery_expected_scheduled')), 2)
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_a, action='delivery_confirmed')), 1)


class AccessReviewWiringTests(PilotIntegrationA356Case):
    def test_access_review_snapshot_decisions_overdue_and_isolation(self):
        admin_a, cookie_a, member_a, cookie_m, admin_b, cookie_b = (
            self.principals())
        # Active own-tenant users only: disabled A356 user is excluded.
        self.assertEqual(
            {row['email'] for row in
             self.service._pilot_tenant_active_users(self.tenant_a)},
            {EMAIL_A, EMAIL_M})
        self.service.access_reviews._now = lambda: BASE_EPOCH
        with self.assertRaises(AuthError):
            self.service.pilot_create_access_review_campaign(
                member_a, 'q1_unauthorised', reviewer=EMAIL_A,
                due_at=BASE_EPOCH + 3600)

        campaign, code = self.service.pilot_create_access_review_campaign(
            admin_a, 'q1_synthetic_review', reviewer=EMAIL_A,
            due_at=BASE_EPOCH + 3600)
        self.assertEqual(code, 201, campaign)
        self.assertEqual(
            (campaign['tenant_id'], campaign['name'], campaign['reviewer'],
             campaign['status'], campaign['subject_count'],
             campaign['is_overdue'], campaign['is_completed']),
            (self.tenant_a, 'q1_synthetic_review', EMAIL_A, 'open', 2,
             False, False))
        self.assert_no_secret_text(campaign)
        campaign_id = campaign['campaign_id']

        bad_reviewer, code = self.service.pilot_create_access_review_campaign(
            admin_a, 'q1_bad_reviewer', reviewer=EMAIL_B,
            due_at=BASE_EPOCH + 3600)
        self.assertEqual(code, 422, bad_reviewer)
        self.assert_no_secret_text(bad_reviewer)
        duplicate, code = self.service.pilot_create_access_review_campaign(
            admin_a, 'q1_synthetic_review', reviewer=EMAIL_A,
            due_at=BASE_EPOCH + 3600)
        self.assertEqual(code, 409, duplicate)
        self.assert_no_secret_text(duplicate)
        invalid_due, code = self.service.pilot_create_access_review_campaign(
            admin_a, 'q1_past_due', reviewer=EMAIL_A, due_at=BASE_EPOCH)
        self.assertEqual(code, 422, invalid_due)

        got, code = self.service.pilot_get_access_review_campaign(
            member_a, campaign_id)
        self.assertEqual((code, got), (200, campaign))
        campaigns, code = self.service.pilot_list_access_review_campaigns(
            member_a)
        self.assertEqual((code, campaigns['count']), (200, 1))
        subjects, code = self.service.pilot_list_access_review_subjects(
            member_a, campaign_id)
        self.assertEqual((code, subjects['count']), (200, 2))
        self.assertEqual(
            {item['subject_id'] for item in subjects['items']},
            {admin_a['user_id'], member_a['user_id']})
        self.assertEqual(
            sorted(item['role'] for item in subjects['items']),
            ['admin', 'member'])
        self.assert_no_secret_text(campaigns)
        self.assert_no_secret_text(subjects)

        member_subject = next(
            item['subject_id'] for item in subjects['items']
            if item['subject_id'] == member_a['user_id'])
        admin_subject = admin_a['user_id']
        subject, code = self.service.pilot_get_access_review_subject(
            member_a, campaign_id, member_subject)
        self.assertEqual(
            (code, subject['role'], subject['decision'], subject['is_decided']),
            (200, 'member', 'pending', False))

        denied, code = self.service.pilot_decide_access_review_subject(
            member_a, campaign_id, member_subject, decision='revoke')
        self.assertEqual(code, 409, denied)
        self.assertIn('only the assigned reviewer', denied['error'])
        self.assert_no_secret_text(denied)
        unchanged, code = self.service.pilot_get_access_review_subject(
            member_a, campaign_id, member_subject)
        self.assertEqual((code, unchanged['decision']), (200, 'pending'))

        decided, code = self.service.pilot_decide_access_review_subject(
            admin_a, campaign_id, member_subject, decision='revoke')
        self.assertEqual(code, 200, decided)
        self.assertEqual(
            (decided['changed'], decided['campaign_completed'],
             decided['subject']['decision'], decided['campaign']['status'],
             decided['campaign']['is_completed']),
            (True, False, 'revoke', 'open', False))
        replay, code = self.service.pilot_decide_access_review_subject(
            admin_a, campaign_id, member_subject, decision='revoke')
        self.assertEqual(
            (code, replay['changed'], replay['campaign_completed']),
            (200, False, False))
        changed_final, code = self.service.pilot_decide_access_review_subject(
            admin_a, campaign_id, member_subject, decision='approve')
        self.assertEqual(code, 409, changed_final)
        self.assertEqual(changed_final['error'],
                         'access review decision is final')

        completed, code = self.service.pilot_decide_access_review_subject(
            admin_a, campaign_id, admin_subject, decision='approve')
        self.assertEqual(code, 200, completed)
        self.assertEqual(
            (completed['changed'], completed['campaign_completed'],
             completed['subject']['decision'],
             completed['campaign']['status'],
             completed['campaign']['is_completed']),
            (True, True, 'approve', 'completed', True))
        summary, code = self.service.pilot_access_review_completion_summary(
            member_a, campaign_id)
        self.assertEqual(
            (code, summary['status'], summary['total_subjects'],
             summary['approved_count'], summary['revoked_count'],
             summary['pending_count'], summary['decided_count'],
             summary['completion_percent'], summary['completed_late']),
            (200, 'completed', 2, 1, 1, 0, 2, 100.0, False))
        self.assert_no_secret_text(summary)

        # Designated member reviewer can decide; overdue is computed on read.
        second, code = self.service.pilot_create_access_review_campaign(
            admin_a, 'q1_member_review', reviewer=EMAIL_M,
            due_at=BASE_EPOCH + 3600)
        self.assertEqual(code, 201, second)
        second_id = second['campaign_id']
        member_decision, code = self.service.pilot_decide_access_review_subject(
            member_a, second_id, admin_subject, decision='approve')
        self.assertEqual(
            (code, member_decision['changed'],
             member_decision['campaign_completed']),
            (200, True, False))
        self.service.access_reviews._now = lambda: BASE_EPOCH + 3601
        overdue, code = self.service.pilot_get_access_review_campaign(
            admin_a, second_id)
        self.assertEqual(
            (code, overdue['status'], overdue['is_overdue'],
             overdue['is_completed']),
            (200, 'overdue', True, False))
        overdue_summary, code = (
            self.service.pilot_access_review_completion_summary(
                admin_a, second_id))
        self.assertEqual(
            (code, overdue_summary['pending_count'],
             overdue_summary['is_overdue'], overdue_summary['completed_late']),
            (200, 1, True, False))
        late_completion, code = self.service.pilot_decide_access_review_subject(
            member_a, second_id, member_subject, decision='revoke')
        self.assertEqual(
            (code, late_completion['changed'],
             late_completion['campaign_completed'],
             late_completion['campaign']['status'],
             late_completion['campaign']['completed_late']),
            (200, True, True, 'completed', True))
        events, code = self.service.pilot_list_access_review_events(
            member_a, campaign_id=campaign_id)
        self.assertEqual(code, 200)
        self.assertEqual(
            [row['action'] for row in events['items']],
            ['campaign_created', 'subject_revoked', 'subject_approved',
             'campaign_completed'])
        self.assert_no_secret_text(events)

        # Tenant B isolation.
        b_campaigns, code = self.service.pilot_list_access_review_campaigns(
            admin_b)
        self.assertEqual((code, b_campaigns['count']), (200, 0))
        b_get, code = self.service.pilot_get_access_review_campaign(
            admin_b, campaign_id)
        self.assertEqual(code, 404, b_get)
        b_subjects, code = self.service.pilot_list_access_review_subjects(
            admin_b, campaign_id)
        self.assertEqual((code, b_subjects['count']), (200, 0))
        b_summary, code = self.service.pilot_access_review_completion_summary(
            admin_b, campaign_id)
        self.assertEqual(code, 404, b_summary)
        b_decide, code = self.service.pilot_decide_access_review_subject(
            admin_b, campaign_id, admin_subject, decision='approve')
        self.assertEqual(code, 404, b_decide)
        b_events, code = self.service.pilot_list_access_review_events(
            admin_b)
        self.assertEqual((code, b_events['count']), (200, 0))
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_a, action='access_review_campaign_created')), 2)
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_a, action='access_review_subject_decided')), 4)


class SlaPolicyWiringTests(PilotIntegrationA356Case):
    def test_sla_policy_targets_history_evaluation_roles_and_isolation(self):
        admin_a, cookie_a, member_a, cookie_m, admin_b, cookie_b = (
            self.principals())
        self.service.sla_policies._now = lambda: BASE_EPOCH
        with self.assertRaises(AuthError):
            self.service.pilot_set_sla_policy(
                member_a, availability_target_percent=90,
                response_time_bands=BANDS)
        with self.assertRaises(AuthError):
            self.service.pilot_delete_sla_policy(member_a)

        policy, code = self.service.pilot_set_sla_policy(
            admin_a, availability_target_percent=90,
            response_time_bands=BANDS, label='Synthetic A356 SLA')
        self.assertEqual(code, 200, policy)
        self.assertEqual(
            (policy['tenant_id'], policy['policy_id'],
             policy['availability_target_percent'],
             policy['response_time_bands'], policy['created_by_role'],
             policy['created_by_id']),
            (self.tenant_a, 'default', 90, BANDS, 'admin',
             admin_a['user_id']))
        self.assert_no_secret_text(policy)

        invalid_target, code = self.service.pilot_set_sla_policy(
            admin_a, availability_target_percent=101,
            response_time_bands=BANDS)
        self.assertEqual(code, 422, invalid_target)
        invalid_bands, code = self.service.pilot_set_sla_policy(
            admin_a, availability_target_percent=90,
            response_time_bands={'low': 10})
        self.assertEqual(code, 422, invalid_bands)
        self.assert_no_secret_text(invalid_target)
        self.assert_no_secret_text(invalid_bands)

        got, code = self.service.pilot_get_sla_policy(member_a)
        self.assertEqual((code, got), (200, policy))
        listed, code = self.service.pilot_list_sla_policies(member_a)
        self.assertEqual((code, listed['count']), (200, 1))
        history, code = self.service.pilot_list_sla_policy_history(member_a)
        self.assertEqual((code, history['count']), (200, 1))
        self.assertEqual(history['items'][0]['action'], 'created')
        history_item, code = self.service.pilot_get_sla_policy_history(
            member_a, history['items'][0]['history_id'])
        self.assertEqual((code, history_item), (200, history['items'][0]))
        self.assert_no_secret_text(listed)
        self.assert_no_secret_text(history)

        period_end = BASE_UTC + timedelta(hours=10)
        ok_report, code = self.service.pilot_evaluate_sla_policy(
            member_a,
            period_start=BASE_UTC, period_end=period_end,
            incident_windows=[
                (BASE_UTC + timedelta(hours=1),
                 BASE_UTC + timedelta(hours=1, minutes=30))],
            incidents=[{
                'incident_id': 'syn-inc-ok', 'severity': 'critical',
                'opened_at': BASE_UTC + timedelta(hours=2),
                'responded_at': BASE_UTC + timedelta(hours=2, seconds=300)}],
            at=period_end)
        self.assertEqual(code, 200, ok_report)
        self.assertEqual(
            (ok_report['tenant_id'], ok_report['policy_id'],
             ok_report['status'], ok_report['breached'],
             ok_report['availability_breached'], ok_report['breach_flags'],
             ok_report['response_time']['incidents_breached']),
            (self.tenant_a, 'default', 'ok', False, False, [], 0))
        self.assert_no_secret_text(ok_report)

        breached_report, code = self.service.pilot_evaluate_sla_policy(
            member_a,
            period_start=BASE_UTC, period_end=period_end,
            incident_windows=[
                (BASE_UTC + timedelta(hours=1),
                 BASE_UTC + timedelta(hours=3))],
            incidents=[{
                'incident_id': 'syn-inc-late', 'severity': 'critical',
                'opened_at': BASE_UTC + timedelta(hours=2),
                'responded_at': BASE_UTC + timedelta(hours=2, seconds=301)}],
            at=period_end)
        self.assertEqual(code, 200, breached_report)
        self.assertEqual(
            (breached_report['status'], breached_report['breached'],
             breached_report['availability_breached'],
             breached_report['breach_flags'],
             breached_report['response_time']['breached_incident_ids']),
            ('breached', True, True,
             ['availability_target_missed', 'response_time_band_exceeded'],
             ['syn-inc-late']))
        self.assert_no_secret_text(breached_report)

        cross_tenant, code = self.service.pilot_evaluate_sla_policy(
            member_a, period_start=BASE_UTC, period_end=period_end,
            incidents=[{'incident_id': 'syn-inc-foreign',
                        'severity': 'low', 'tenant_id': self.tenant_b,
                        'opened_at': BASE_UTC,
                        'responded_at': BASE_UTC + timedelta(seconds=1)}],
            at=period_end)
        self.assertEqual(code, 403, cross_tenant)
        self.assert_no_secret_text(cross_tenant)

        updated, code = self.service.pilot_set_sla_policy(
            admin_a, availability_target_percent=95,
            response_time_bands={**BANDS, 'critical': 600},
            label='Synthetic A356 SLA Updated', policy_id='default')
        self.assertEqual(
            (code, updated['availability_target_percent'],
             updated['response_time_bands']['critical'], updated['label']),
            (200, 95, 600, 'Synthetic A356 SLA Updated'))
        history, code = self.service.pilot_list_sla_policy_history(member_a)
        self.assertEqual(
            [item['action'] for item in history['items']],
            ['created', 'updated'])
        self.assertEqual(
            history['items'][0]['after']['availability_target_percent'], 90)
        self.assertEqual(
            history['items'][1]['after']['availability_target_percent'], 95)
        self.assertEqual(history['items'][1]['before']['label'],
                         'Synthetic A356 SLA')

        # Tenant B isolation and independent policy.
        b_get, code = self.service.pilot_get_sla_policy(admin_b)
        self.assertEqual(code, 404, b_get)
        b_evaluate, code = self.service.pilot_evaluate_sla_policy(
            admin_b, period_start=BASE_UTC, period_end=period_end,
            at=period_end)
        self.assertEqual(code, 404, b_evaluate)
        b_list, code = self.service.pilot_list_sla_policies(admin_b)
        self.assertEqual((code, b_list['count']), (200, 0))
        b_history, code = self.service.pilot_list_sla_policy_history(admin_b)
        self.assertEqual((code, b_history['count']), (200, 0))
        b_policy, code = self.service.pilot_set_sla_policy(
            admin_b, availability_target_percent=80,
            response_time_bands=BANDS, label='Synthetic Beta SLA')
        self.assertEqual(
            (code, b_policy['tenant_id'], b_policy['availability_target_percent']),
            (200, self.tenant_b, 80))
        self.assertEqual(
            self.service.pilot_get_sla_policy(admin_a)[0]
            ['availability_target_percent'], 95)

        deleted, code = self.service.pilot_delete_sla_policy(admin_a)
        self.assertEqual(
            (code, deleted['deleted'], deleted['policy']['policy_id'],
             deleted['history']['action']),
            (200, True, 'default', 'deleted'))
        gone, code = self.service.pilot_get_sla_policy(admin_a)
        self.assertEqual(code, 404, gone)
        history, code = self.service.pilot_list_sla_policy_history(member_a)
        self.assertEqual(
            [item['action'] for item in history['items']],
            ['created', 'updated', 'deleted'])
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_a, action='sla_policy_set')), 2)
        self.assertEqual(
            len(self.service.tenant_audit.query(
                self.tenant_a, action='sla_policy_deleted')), 1)


class SharedStorageAndLegacyContractsTests(PilotIntegrationA356Case):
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
            'pilot_fuel_threshold_rules', 'pilot_fuel_threshold_states',
            'pilot_fuel_threshold_history', 'pilot_site_registry_sites',
            'pilot_site_registry_events', 'pilot_delivery_confirmations',
            'pilot_delivery_confirmation_audit',
            'pilot_access_review_campaigns', 'pilot_access_review_items',
            'pilot_access_review_events', 'pilot_sla_policies',
            'pilot_sla_policy_history', 'pilot_readings', 'pilot_audit',
            'pilot_onboarding_steps', 'pilot_quota_policies',
            'pilot_deletion_requests', 'pilot_export_requests'} <= tables)

        # Forged tenant scope fails closed through the shared auth guard.
        forged = dict(admin_a)
        forged['tenant_id'] = self.tenant_b
        for operation in (
                lambda: self.service.pilot_list_fuel_threshold_rules(forged),
                lambda: self.service.pilot_site_registry_list_sites(forged),
                lambda: self.service.pilot_list_deliveries(forged),
                lambda: self.service.pilot_list_access_review_campaigns(forged),
                lambda: self.service.pilot_list_sla_policies(forged)):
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
        # pinned 18 ops/16 paths; product decisions record blockers in DONE).
        blocked_paths = (
            '/api/pilot/fuel-thresholds', '/api/pilot/site-registry',
            '/api/pilot/deliveries', '/api/pilot/access-reviews',
            '/api/pilot/sla-policies')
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
