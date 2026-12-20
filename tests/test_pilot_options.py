"""A68 tests: runway-first headline + deterministic options from a pilot reading.

Synthetic fixtures only: fixed example numbers below are labelled synthetic
test data (not customer data). Local temp SQLite/loopback only; no network
beyond loopback, no deployment/DNS/secrets/spend/signups/provider calls.
"""
import contextlib
from datetime import datetime, timedelta, timezone
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from corridor_lifeline import pilot_options
from corridor_lifeline.mining_server import MiningService

ROOT = Path(__file__).resolve().parents[1]
MEASURED = '2026-12-20T06:00:00+08:00'          # synthetic fixed timestamp
MEASURED_UTC = datetime(2026, 12, 19, 22, 0, 0, tzinfo=timezone.utc)
DELIVERY_20H = '2026-12-21T02:00:00+08:00'      # measured + 20 h (synthetic)
TOKEN = 'y' * 32
PASSWORD_A = 'correct-horse-A1'
PASSWORD_B = 'correct-horse-B1'


def synthetic_reading(**overrides):
    reading = {
        'site_id': 'site-a',
        'measured_at': MEASURED,
        'tank_capacity_l': 500000.0,
        'fuel_level_l': 185000.0,
        'burn_lph': 4200.0,
        'reserve_l': 50000.0,
        'next_delivery_at': DELIVERY_20H,
        'next_delivery_l': 120000.0,
        'delivery_confirmed': True,
    }
    reading.update(overrides)
    return reading


def item(options_result, option_id):
    for entry in options_result['options']['items']:
        if entry['id'] == option_id:
            return entry
    raise AssertionError(f'option {option_id} missing')


def load_cli():
    loader = importlib.machinery.SourceFileLoader(
        'atlasiq_cli_a68', str(ROOT / 'scripts' / 'atlasiq'))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


class OptionsEngineTests(unittest.TestCase):
    def build(self, **overrides):
        parameters = overrides.pop('parameters', None)
        stale = overrides.pop('stale', False)
        future = overrides.pop('future_clock_skew', False)
        return pilot_options.build_runway_options(
            synthetic_reading(**overrides), stale=stale,
            future_clock_skew=future, parameters=parameters)

    def test_do_nothing_baseline_and_option_order(self):
        result = self.build()
        opts = result['options']
        self.assertEqual(
            [entry['id'] for entry in opts['items']],
            ['do_nothing', 'bring_delivery_forward', 'emergency_topup',
             'reduce_burn', 'combined_delivery_and_burn_reduction'])
        baseline = item(result, 'do_nothing')
        self.assertTrue(baseline['available'])
        self.assertEqual(baseline['hours_to_reserve'], 32.14)
        self.assertEqual(baseline['hours_gained'], 0.0)
        self.assertTrue(baseline['new_reserve_breach_at'].endswith('Z'))
        breach = datetime.fromisoformat(baseline['new_reserve_breach_at'].replace('Z', '+00:00'))
        self.assertAlmostEqual((breach - MEASURED_UTC).total_seconds() / 3600, 32.142857, places=3)
        self.assertEqual(opts['baseline']['hours_to_reserve'], 32.14)
        self.assertEqual(opts['baseline']['already_below_reserve'], False)
        self.assertEqual(opts['parameters'], {
            'delivery_advance_hours': 12.0, 'safety_buffer_hours': 6.0,
            'target_runway_hours': 48.0, 'burn_reduction_pct': 20.0,
            'topup_litres': None})
        self.assertEqual(opts['cost_feasibility_note'], pilot_options.COST_FEASIBILITY_NOTE)
        for entry in opts['items']:
            self.assertEqual(entry['cost_feasibility'], pilot_options.COST_FEASIBILITY_NOTE)
            self.assertIsInstance(entry['assumptions'], list)
            self.assertTrue(entry['assumptions'])
            self.assertIsInstance(entry['data_still_needed'], list)
            self.assertTrue(entry['data_still_needed'])
            self.assertTrue(entry['summary'])

    def test_headline_is_runway_first_normal_variant(self):
        result = self.build()
        headline = result['headline']
        self.assertTrue(headline.startswith(
            '32.1 hours of fuel left before reserve '
            '(from reading at 2026-12-20T06:00:00+08:00). Options: '))
        self.assertIn('do nothing: reserve breach in 32.1 h from measurement', headline)
        self.assertNotIn('score', headline.lower())
        self.assertTrue(headline.endswith('.'))
        self.assertNotIn('NaN', json.dumps(result, allow_nan=False))

    def test_no_invented_cost_supplier_or_currency_claims(self):
        body = json.dumps(self.build(parameters={
            'topup_litres': 50000.0, 'topup_litres_supplied': True}),
            allow_nan=False, ensure_ascii=False)
        self.assertIn(pilot_options.COST_FEASIBILITY_NOTE, body)
        for marker in ('$', '£', '€', 'USD', 'AUD', 'per litre price', 'guaranteed'):
            self.assertNotIn(marker, body)
        self.assertNotIn('Feasible', body)

    def test_bring_delivery_forward_confirmed_and_latest_safe_arrival(self):
        result = self.build(parameters={
            'delivery_advance_hours': 4.0, 'safety_buffer_hours': 6.0})
        option = item(result, 'bring_delivery_forward')
        self.assertTrue(option['available'])
        self.assertEqual(option['status'], 'modelled')
        self.assertEqual(option['hours_to_reserve'], 60.71)
        self.assertEqual(option['hours_gained'], 28.57)
        self.assertEqual(option['modelled_arrival_hours'], 16.0)
        self.assertTrue(option['delivery_effect_applied'])
        self.assertTrue(option['delivery_confirmed'])
        self.assertFalse(option['conditional_on_unconfirmed_delivery'])
        self.assertEqual(option['latest_safe_arrival_hours'], 26.14)
        self.assertFalse(option['latest_safe_arrival_already_passed'])
        latest_safe = datetime.fromisoformat(
            option['latest_safe_arrival_at'].replace('Z', '+00:00'))
        expected = MEASURED_UTC + timedelta(hours=32.142857142857146 - 6.0)
        self.assertAlmostEqual((latest_safe - expected).total_seconds(), 0, delta=2)
        self.assertIn('latest safe arrival 26.1 h', option['summary'])

    def test_bring_delivery_forward_unconfirmed_is_conditional(self):
        result = self.build(delivery_confirmed=False, parameters={
            'delivery_advance_hours': 4.0})
        option = item(result, 'bring_delivery_forward')
        self.assertTrue(option['available'])
        self.assertFalse(option['delivery_confirmed'])
        self.assertTrue(option['conditional_on_unconfirmed_delivery'])
        self.assertIn('unconfirmed', option['summary'].lower())
        self.assertTrue(any('Confirm the unconfirmed delivery' in text
                            for text in option['data_still_needed']))

    def test_delivery_after_breach_gives_no_extension_and_handles_missing_delivery(self):
        late = MEASURED_UTC + timedelta(hours=60)
        result = self.build(
            next_delivery_at=late.isoformat(), parameters={'delivery_advance_hours': 4.0})
        option = item(result, 'bring_delivery_forward')
        self.assertTrue(option['available'])
        self.assertFalse(option['delivery_effect_applied'])
        self.assertEqual(option['hours_to_reserve'], 32.14)
        self.assertEqual(option['hours_gained'], 0.0)
        self.assertIn('reserve breach', option['summary'])

        missing = self.build(next_delivery_at=None, next_delivery_l=None,
                              delivery_confirmed=False)
        option = item(missing, 'bring_delivery_forward')
        self.assertFalse(option['available'])
        self.assertEqual(option['status'], 'unavailable_missing_delivery')
        self.assertIsNone(option['hours_gained'])
        self.assertIsNone(option['new_reserve_breach_at'])
        self.assertTrue(any('Add next_delivery_at' in text
                            for text in option['data_still_needed']))
        combined = item(missing, 'combined_delivery_and_burn_reduction')
        self.assertFalse(combined['available'])
        self.assertEqual(combined['status'], 'unavailable_missing_delivery')

    def test_delivery_flagged_before_measurement_is_unknown(self):
        before = MEASURED_UTC - timedelta(hours=1)
        result = self.build(next_delivery_at=before.isoformat())
        self.assertTrue(result['options']['unknown'])
        self.assertEqual(result['options']['items'], [])
        self.assertIn('confirmed delivery is before measured_at', result['headline'])

    def test_emergency_topup_capacity_checked_and_target_sizing(self):
        result = self.build(parameters={
            'topup_litres': 50000.0, 'topup_litres_supplied': True,
            'target_runway_hours': 48.0})
        option = item(result, 'emergency_topup')
        self.assertTrue(option['available'])
        self.assertTrue(option['fits_capacity'])
        self.assertEqual(option['litres'], 50000.0)
        self.assertEqual(option['hours_to_reserve'], 44.05)
        self.assertEqual(option['hours_gained'], 11.9)
        self.assertEqual(option['capacity_headroom_l'], 315000.0)
        self.assertEqual(option['litres_needed_for_target'], 66600.0)
        self.assertTrue(option['target_fits_capacity'])

        # Omitted topup_litres uses litres needed to reach target hours.
        derived = item(self.build(), 'emergency_topup')
        self.assertEqual(derived['litres'], 66600.0)
        self.assertEqual(derived['litres_source'], 'computed_for_target')
        self.assertEqual(derived['hours_to_reserve'], 48.0)
        self.assertEqual(derived['hours_gained'], 15.86)

        # Target already met -> zero litres needed, no extension invented.
        met = item(self.build(parameters={
            'target_runway_hours': 10.0, 'topup_litres_supplied': False}),
            'emergency_topup')
        self.assertEqual(met['litres'], 0.0)
        self.assertTrue(met['target_already_met'])
        self.assertEqual(met['hours_gained'], 0.0)
        self.assertIn('already met', met['summary'])

    def test_emergency_topup_capacity_overflow_is_not_modelled(self):
        result = self.build(parameters={
            'topup_litres': 400000.0, 'topup_litres_supplied': True})
        option = item(result, 'emergency_topup')
        self.assertFalse(option['available'])
        self.assertEqual(option['status'], 'capacity_exceeded')
        self.assertFalse(option['fits_capacity'])
        self.assertEqual(option['excess_litres'], 85000.0)
        self.assertIsNone(option['hours_gained'])
        self.assertIsNone(option['new_reserve_breach_at'])
        self.assertIn('exceeds tank headroom 315000 L by 85000 L', option['summary'])
        self.assertTrue(any('does not fit tank capacity' in text
                            for text in option['data_still_needed']))
        # Target not reachable in one top-up is reported honestly, not invented.
        tight = self.build(tank_capacity_l=200000.0, fuel_level_l=185000.0,
                           parameters={'target_runway_hours': 48.0,
                                       'topup_litres_supplied': False})
        tight_option = item(tight, 'emergency_topup')
        self.assertFalse(tight_option['available'])
        self.assertEqual(tight_option['status'], 'capacity_exceeded')
        self.assertFalse(tight_option['fits_capacity'])
        self.assertEqual(tight_option['capacity_headroom_l'], 15000.0)
        self.assertTrue(any('split deliveries are not modelled' in text
                            for text in tight_option['data_still_needed']))

    def test_reduce_burn_curtailment_framing_and_parameter(self):
        result = self.build(parameters={'burn_reduction_pct': 20.0})
        option = item(result, 'reduce_burn')
        self.assertTrue(option['available'])
        self.assertEqual(option['modelled_burn_lph'], 3360.0)
        self.assertEqual(option['hours_to_reserve'], 40.18)
        self.assertEqual(option['hours_gained'], 8.04)
        self.assertIn('curtailment', option['summary'].lower())
        self.assertIn('no savings modelled', option['summary'].lower())
        stronger = item(self.build(parameters={'burn_reduction_pct': 50.0}),
                        'reduce_burn')
        self.assertEqual(stronger['modelled_burn_lph'], 2100.0)
        self.assertEqual(stronger['hours_to_reserve'], 64.29)

    def test_combined_delivery_and_burn_reduction_composes(self):
        result = self.build(parameters={
            'delivery_advance_hours': 4.0, 'burn_reduction_pct': 20.0})
        option = item(result, 'combined_delivery_and_burn_reduction')
        self.assertTrue(option['available'])
        self.assertTrue(option['delivery_effect_applied'])
        self.assertEqual(option['hours_to_reserve'], 75.89)
        self.assertEqual(option['hours_gained'], 43.75)
        self.assertIn('combined delivery forward 4 h + burn reduction 20%', option['summary'])

        # Delivery arriving after the reduced-burn breach only adds burn reduction.
        late = MEASURED_UTC + timedelta(hours=100)
        late_result = self.build(next_delivery_at=late.isoformat(),
                                 delivery_confirmed=False,
                                 parameters={'delivery_advance_hours': 0.0,
                                             'burn_reduction_pct': 20.0})
        late_option = item(late_result, 'combined_delivery_and_burn_reduction')
        self.assertTrue(late_option['available'])
        self.assertFalse(late_option['delivery_effect_applied'])
        self.assertEqual(late_option['hours_to_reserve'], 40.18)
        self.assertEqual(late_option['hours_gained'], 8.04)
        self.assertIn('only burn reduction applies', late_option['summary'])

    def test_below_reserve_baseline_topup_and_delivery_policy(self):
        reading = dict(tank_capacity_l=100000.0, fuel_level_l=40000.0,
                       reserve_l=50000.0, burn_lph=1000.0,
                       next_delivery_at=(MEASURED_UTC + timedelta(hours=2)).isoformat(),
                       next_delivery_l=30000.0, delivery_confirmed=True)
        result = self.build(**reading)
        self.assertIn('Fuel is at or below reserve (0.0 hours of fuel left before reserve) '
                      'from reading at 2026-12-20T06:00:00+08:00. Options: ',
                      result['headline'])
        self.assertEqual(result['options']['baseline']['already_below_reserve'], True)
        baseline = item(result, 'do_nothing')
        self.assertEqual(baseline['hours_to_reserve'], 0.0)
        self.assertEqual(baseline['hours_gained'], 0.0)
        self.assertIn('at or below reserve', baseline['summary'])

        # Existing runway policy: a scheduled delivery at/below reserve does not
        # remove the initial breach; bring-forward stays at 0 h.
        bring = item(result, 'bring_delivery_forward')
        self.assertTrue(bring['available'])
        self.assertFalse(bring['delivery_effect_applied'])
        self.assertEqual(bring['hours_gained'], 0.0)
        self.assertIn('already at/below reserve', bring['summary'])

        # Burn reduction cannot help while already below reserve.
        burn = item(result, 'reduce_burn')
        self.assertEqual(burn['hours_gained'], 0.0)
        self.assertIn('already at/below reserve', burn['summary'])

        # Emergency top-up at measurement can restore reserve headroom.
        restored = self.build(**reading, parameters={
            'topup_litres': 20000.0, 'topup_litres_supplied': True})
        topup = item(restored, 'emergency_topup')
        self.assertTrue(topup['available'])
        self.assertEqual(topup['hours_to_reserve'], 10.0)
        self.assertEqual(topup['hours_gained'], 10.0)
        slight = self.build(**reading, parameters={
            'topup_litres': 15000.0, 'topup_litres_supplied': True})
        self.assertEqual(item(slight, 'emergency_topup')['hours_to_reserve'], 5.0)
        still_low = self.build(**reading, parameters={
            'topup_litres': 9000.0, 'topup_litres_supplied': True})
        low_option = item(still_low, 'emergency_topup')
        self.assertTrue(low_option['available'])
        self.assertEqual(low_option['hours_to_reserve'], 0.0)
        self.assertEqual(low_option['hours_gained'], 0.0)

    def test_zero_negative_or_missing_burn_and_invalid_readings_are_unknown(self):
        for overrides in ({'burn_lph': 0.0}, {'burn_lph': -4200.0},
                          {'burn_lph': 'not-a-number'}, {'measured_at': 'bad'},
                          {'fuel_level_l': None}):
            result = self.build(**overrides)
            self.assertTrue(result['options']['unknown'], overrides)
            self.assertEqual(result['options']['items'], [])
            self.assertTrue(result['headline'].startswith('Fuel runway unavailable from reading at '))
            self.assertIn('Options: none can be computed', result['headline'])
        # Validate_reading still rejects zero/negative burn at ingestion.
        from corridor_lifeline import fuel_ingestion
        for burn in (0, -1):
            _, errors = fuel_ingestion.validate_reading(dict(synthetic_reading(burn_lph=burn)))
            self.assertIn('burn_lph must be positive', errors)
        no_capacity = self.build(tank_capacity_l=None)
        self.assertTrue(no_capacity['options']['unknown'])
        self.assertIn('tank_capacity_l', no_capacity['headline'])
        non_dict = pilot_options.build_runway_options('not-a-reading')
        self.assertTrue(non_dict['options']['unknown'])

    def test_stale_and_future_headline_variants_and_notes(self):
        stale = self.build(stale=True)
        self.assertTrue(stale['headline'].startswith(
            '32.1 hours of fuel left before reserve (from reading at '
            '2026-12-20T06:00:00+08:00; stale reading (>24 h old) — verify or add '
            'a newer reading). Options: '))
        self.assertTrue(stale['options']['reading']['stale'])
        self.assertTrue(any('stale' in text.lower()
                            for text in item(stale, 'do_nothing')['data_still_needed']))
        future = self.build(future_clock_skew=True)
        self.assertIn('reading timestamp is in the future — verify the timestamp',
                      future['headline'])
        self.assertNotIn('stale reading (>24 h old)', future['headline'])
        self.assertTrue(future['options']['reading']['future_clock_skew'])
        self.assertIn('Options: ', future['headline'])

    def test_parameter_bounds_and_generic_parse_errors(self):
        defaults = pilot_options.parse_options_query({})
        self.assertEqual(defaults['delivery_advance_hours'], 12.0)
        self.assertEqual(defaults['safety_buffer_hours'], 6.0)
        self.assertEqual(defaults['target_runway_hours'], 48.0)
        self.assertEqual(defaults['burn_reduction_pct'], 20.0)
        self.assertIsNone(defaults['topup_litres'])
        self.assertFalse(defaults['topup_litres_supplied'])
        valid = pilot_options.parse_options_query({
            'delivery_advance_hours': ['0'], 'safety_buffer_hours': ['168'],
            'target_runway_hours': ['1'], 'burn_reduction_pct': ['90'],
            'topup_litres': ['1']})
        self.assertEqual(valid['delivery_advance_hours'], 0.0)
        self.assertEqual(valid['safety_buffer_hours'], 168.0)
        self.assertEqual(valid['target_runway_hours'], 1.0)
        self.assertEqual(valid['burn_reduction_pct'], 90.0)
        self.assertEqual(valid['topup_litres'], 1.0)
        self.assertTrue(valid['topup_litres_supplied'])
        invalid = [
            ('delivery_advance_hours', ['-1']), ('delivery_advance_hours', ['721']),
            ('delivery_advance_hours', ['abc']), ('delivery_advance_hours', ['']),
            ('delivery_advance_hours', ['1', '2']), ('delivery_advance_hours', ['1e2']),
            ('delivery_advance_hours', [' 5']), ('delivery_advance_hours', ['+1']),
            ('delivery_advance_hours', ['\uff11']),
            ('safety_buffer_hours', ['169']), ('target_runway_hours', ['0']),
            ('target_runway_hours', ['8761']), ('burn_reduction_pct', ['0']),
            ('burn_reduction_pct', ['91']), ('topup_litres', ['0']),
            ('topup_litres', ['10000001'])]
        for name, values in invalid:
            with self.subTest(name=name, values=values):
                with self.assertRaises(pilot_options.OptionsParameterError) as caught:
                    pilot_options.parse_options_query({name: values})
                message = str(caught.exception)
                self.assertTrue(message.startswith(f'Invalid {name}; use a number from '))
                if values[0].isalpha():
                    self.assertNotIn(values[0], message)
        for bad in ({'burn_reduction_pct': 0}, {'burn_reduction_pct': 91},
                    {'delivery_advance_hours': float('nan')},
                    {'safety_buffer_hours': float('inf')},
                    {'topup_litres': True}, {'target_runway_hours': -1}):
            with self.assertRaises(pilot_options.OptionsParameterError):
                pilot_options.build_runway_options(synthetic_reading(), parameters=bad)


class PilotOptionsHTTPTests(unittest.TestCase):
    """Real loopback pilot route + CLI tests over synthetic temp SQLite only."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = MiningService(self.tmp.name, TOKEN, auth_iterations=1000)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self.service.handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.cookie = ''
        self.tenant_a = self.service.auth.create_tenant('Operator A')
        self.tenant_b = self.service.auth.create_tenant('Operator B')
        self.service.auth.create_user(self.tenant_a, 'a@example.com', PASSWORD_A, 'admin')
        self.service.auth.create_user(self.tenant_b, 'b@example.com', PASSWORD_B, 'member')

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.service.close()
        self.tmp.cleanup()

    def request(self, path, body=None, cookie=None):
        headers = {'Origin': self.base, 'X-AtlasIQ-Token': self.service.csrf}
        if cookie is None:
            cookie = self.cookie
        if cookie:
            headers['Cookie'] = cookie
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers['Content-Type'] = 'application/json'
        req = Request(self.base + path, data=data, headers=headers,
                      method='POST' if data is not None else 'GET')
        try:
            resp = urlopen(req, timeout=5)
        except HTTPError as exc:
            resp = exc
        raw = resp.read()
        if 'json' in (resp.headers.get('Content-Type') or ''):
            return resp.status, json.loads(raw), resp.headers
        return resp.status, raw, resp.headers

    def login(self, email, password):
        status, payload, headers = self.request(
            '/api/pilot/login', {'email': email, 'password': password}, cookie='')
        self.assertEqual(status, 200, payload)
        return headers['Set-Cookie'].split(';')[0]

    def add_reading(self, cookie, site_id='site-a', measured_at=None, **overrides):
        body = {
            'site_id': site_id,
            'measured_at': measured_at or datetime.now(timezone.utc).isoformat(),
            'tank_capacity_l': 500000, 'fuel_level_l': 185000,
            'burn_lph': 4200, 'reserve_l': 50000,
            'next_delivery_at': (datetime.now(timezone.utc) + timedelta(hours=20)).isoformat(),
            'next_delivery_l': 120000, 'delivery_confirmed': True,
        }
        body.update(overrides)
        status, payload, _ = self.request('/api/pilot/readings', body, cookie=cookie)
        self.assertEqual(status, 201, payload)
        return payload['reading']

    def assert_error_envelope(self, response, status_code, expected_error=None):
        status, payload, headers = response
        self.assertEqual(status, status_code, payload)
        self.assertTrue(headers.get('Content-Type', '').startswith('application/json'))
        self.assertEqual(set(payload), {'error', 'request_id'})
        self.assertEqual(payload['request_id'], headers.get('X-Request-ID'))
        self.assertIsNone(headers.get('Set-Cookie'))
        if expected_error is not None:
            self.assertEqual(payload['error'], expected_error)
        return payload

    def test_runway_options_defaults_parameters_and_error_contract(self):
        # Unauthenticated request gets 401 before any options validation.
        self.assert_error_envelope(
            self.request('/api/pilot/sites/site-a/runway?burn_reduction_pct=999', cookie=''),
            401)
        cookie_a = self.login('a@example.com', PASSWORD_A)
        self.add_reading(cookie_a)
        status, payload, headers = self.request(
            '/api/pilot/sites/site-a/runway', cookie=cookie_a)
        self.assertEqual(status, 200, payload)
        self.assertIn('hours_to_reserve', payload['runway'])
        self.assertEqual(payload['runway']['hours_to_reserve'], 32.14)
        self.assertTrue(payload['headline'].startswith(
            '32.1 hours of fuel left before reserve (from reading at '))
        self.assertIn('Options: ', payload['headline'])
        self.assertEqual(len(payload['options']['items']), 5)
        self.assertEqual(payload['options']['parameters']['topup_litres'], None)
        self.assertEqual(payload['options']['baseline']['hours_to_reserve'], 32.14)

        status, payload, _ = self.request(
            '/api/pilot/sites/site-a/runway?delivery_advance_hours=4'
            '&safety_buffer_hours=8&topup_litres=50000&target_runway_hours=60'
            '&burn_reduction_pct=25', cookie=cookie_a)
        self.assertEqual(status, 200, payload)
        params = payload['options']['parameters']
        self.assertEqual(params, {
            'delivery_advance_hours': 4.0, 'safety_buffer_hours': 8.0,
            'topup_litres': 50000.0, 'target_runway_hours': 60.0,
            'burn_reduction_pct': 25.0})
        self.assertEqual(item(payload, 'bring_delivery_forward')['hours_gained'], 28.57)
        self.assertEqual(item(payload, 'emergency_topup')['litres'], 50000.0)
        self.assertEqual(item(payload, 'reduce_burn')['modelled_burn_lph'], 3150.0)

        invalid_paths = [
            'delivery_advance_hours=-1', 'delivery_advance_hours=721',
            'delivery_advance_hours=secret-marker', 'delivery_advance_hours=',
            'delivery_advance_hours=1&delivery_advance_hours=2',
            'safety_buffer_hours=169', 'topup_litres=0',
            'topup_litres=10000001', 'target_runway_hours=0',
            'burn_reduction_pct=0', 'burn_reduction_pct=91',
            'burn_reduction_pct=1e2']
        for query in invalid_paths:
            with self.subTest(query=query):
                response = self.request(
                    f'/api/pilot/sites/site-a/runway?{query}', cookie=cookie_a)
                error = self.assert_error_envelope(response, 422)
                self.assertTrue(error['error'].startswith('Invalid '))
                self.assertNotIn('secret-marker', error['error'])
                self.assertNotIn('<', error['error'])

    def test_runway_options_tenant_isolation_and_no_foreign_oracle(self):
        cookie_a = self.login('a@example.com', PASSWORD_A)
        cookie_b = self.login('b@example.com', PASSWORD_B)
        self.add_reading(cookie_a, site_id='site-shared', fuel_level_l=100000)
        self.add_reading(cookie_b, site_id='site-shared', fuel_level_l=300000)
        self.add_reading(cookie_b, site_id='site-b-only', fuel_level_l=400000)
        status, a_payload, _ = self.request(
            '/api/pilot/sites/site-shared/runway', cookie=cookie_a)
        self.assertEqual(status, 200)
        self.assertIn('11.9 hours', a_payload['headline'])
        status, b_payload, _ = self.request(
            '/api/pilot/sites/site-shared/runway', cookie=cookie_b)
        self.assertEqual(status, 200)
        self.assertIn('59.5 hours', b_payload['headline'])
        self.assertNotEqual(a_payload['headline'], b_payload['headline'])

        # Tenant A cannot see B-only site through the options route.
        foreign = self.request(
            '/api/pilot/sites/site-b-only/runway?topup_litres=1000', cookie=cookie_a)
        missing = self.request(
            '/api/pilot/sites/never-existed/runway?topup_litres=1000', cookie=cookie_a)
        foreign_error = self.assert_error_envelope(foreign, 404)
        missing_error = self.assert_error_envelope(missing, 404)
        self.assertEqual(foreign_error['error'], missing_error['error'])
        self.assertEqual(foreign_error['error'], 'No ingested readings for this site')
        body = json.dumps(foreign[1])
        for leaked in ('site-b-only', '400000', 'b@example.com', self.tenant_b):
            self.assertNotIn(leaked, body)
        # Invalid params on foreign vs missing sites are indistinguishable too.
        foreign_bad = self.request(
            '/api/pilot/sites/site-b-only/runway?burn_reduction_pct=0', cookie=cookie_a)
        missing_bad = self.request(
            '/api/pilot/sites/never-existed/runway?burn_reduction_pct=0', cookie=cookie_a)
        self.assertEqual(foreign_bad[1]['error'], missing_bad[1]['error'])
        self.assertEqual(foreign_bad[0], 422)
        self.assertEqual(missing_bad[0], 422)
        # Tenant B still gets its own options intact.
        status, own_b, _ = self.request(
            '/api/pilot/sites/site-b-only/runway', cookie=cookie_b)
        self.assertEqual(status, 200)
        self.assertIn('83.3 hours', own_b['headline'])
        self.assertEqual(own_b['site_id'], 'site-b-only')

    def test_runway_options_stale_below_reserve_and_future_variants(self):
        cookie_a = self.login('a@example.com', PASSWORD_A)
        old = (datetime.now(timezone.utc) - timedelta(hours=48)).isoformat()
        self.add_reading(cookie_a, site_id='site-stale', measured_at=old)
        status, stale, _ = self.request(
            '/api/pilot/sites/site-stale/runway', cookie=cookie_a)
        self.assertEqual(status, 200)
        self.assertTrue(stale['stale'])
        self.assertIn('stale reading (>24 h old)', stale['headline'])
        self.assertTrue(stale['options']['reading']['stale'])

        self.add_reading(cookie_a, site_id='site-low', fuel_level_l=40000)
        status, low, _ = self.request(
            '/api/pilot/sites/site-low/runway?topup_litres=20000', cookie=cookie_a)
        self.assertEqual(status, 200)
        self.assertIn('Fuel is at or below reserve (0.0 hours of fuel left before reserve)',
                      low['headline'])
        self.assertEqual(low['options']['baseline']['hours_to_reserve'], 0.0)

        # Within the 5-minute future tolerance: future_clock_skew true + warning.
        soon = (datetime.now(timezone.utc) + timedelta(seconds=60)).isoformat()
        self.add_reading(cookie_a, site_id='site-future', measured_at=soon)
        status, future, _ = self.request(
            '/api/pilot/sites/site-future/runway', cookie=cookie_a)
        self.assertEqual(status, 200)
        self.assertTrue(future['future_clock_skew'])
        self.assertIn('reading timestamp is in the future', future['headline'])

    def test_cli_runway_prints_headline_first_and_forwards_bounded_flags(self):
        cookie_a = self.login('a@example.com', PASSWORD_A)
        self.add_reading(cookie_a)
        cli = load_cli()
        session_path = Path(self.tmp.name) / 'session.json'
        session_path.write_text(json.dumps({
            'base_url': self.base, 'cookie_name': 'atlasiq_pilot_session',
            'session_cookie': cookie_a.split('=', 1)[1],
            'principal': {'tenant_id': self.tenant_a},
        }), encoding='utf-8')
        env = dict(os.environ)
        env.update({
            'ATLASIQ_URL': self.base,
            'ATLASIQ_SESSION_FILE': str(session_path),
            'PYTHONDONTWRITEBYTECODE': '1',
            'OPENAI_API_KEY': '', 'OPENAI_MODEL': '',
            'NO_PROXY': '*', 'no_proxy': '*',
        })
        json_run = subprocess.run(
            [sys.executable, str(ROOT / 'scripts' / 'atlasiq'), 'runway', 'site-a',
             '--delivery-advance-hours', '4', '--safety-buffer-hours', '8',
             '--topup-litres', '50000', '--target-runway-hours', '60',
             '--burn-reduction-pct', '25', '--json'],
            env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(json_run.returncode, 0, json_run.stderr)
        payload = json.loads(json_run.stdout)
        self.assertTrue(payload['headline'].startswith(
            '32.1 hours of fuel left before reserve'))
        self.assertEqual(payload['options']['parameters']['delivery_advance_hours'], 4.0)
        self.assertEqual(payload['options']['parameters']['topup_litres'], 50000.0)
        human = subprocess.run(
            [sys.executable, str(ROOT / 'scripts' / 'atlasiq'), 'runway', 'site-a',
             '--burn-reduction-pct', '25'],
            env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(human.returncode, 0, human.stderr)
        lines = human.stdout.splitlines()
        self.assertTrue(lines[0].startswith('32.1 hours of fuel left before reserve'))
        self.assertIn('Options: ', lines[0])
        self.assertIn('Options detail:', human.stdout)
        self.assertIn('Data still needed:', human.stdout)
        self.assertNotIn('score', human.stdout.lower())
        self.assertLess(human.stdout.index('hours of fuel left before reserve'),
                        human.stdout.index('Site: site-a'))
        # Invalid server-bound flag returns generic non-zero CLI error (exit 5).
        bad = subprocess.run(
            [sys.executable, str(ROOT / 'scripts' / 'atlasiq'), 'runway', 'site-a',
             '--burn-reduction-pct', '0', '--json'],
            env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(bad.returncode, 5)
        error = json.loads(bad.stderr)
        self.assertEqual(error['status'], 422)
        self.assertTrue(error['error'].startswith('Invalid burn_reduction_pct;'))

    def test_cli_print_runway_fallback_still_puts_headline_first(self):
        cli = load_cli()
        payload = {
            'site_id': 'site-a', 'measured_at': MEASURED, 'stale': False,
            'reading_id': 'rd_synthetic', 'source': 'manual',
            'runway': {'hours_to_reserve': 32.14, 'hours_to_empty': 44.05,
                       'already_below_reserve': False, 'assumptions': {}},
        }
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli._print_runway(payload)
        lines = out.getvalue().splitlines()
        self.assertEqual(
            lines[0],
            '32.1 hours of fuel left before reserve '
            '(from reading at 2026-12-20T06:00:00+08:00).')
        self.assertIn('Hours to reserve: 32.14 h', out.getvalue())
        below = dict(payload, runway={**payload['runway'], 'already_below_reserve': True})
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli._print_runway(below)
        self.assertTrue(out.getvalue().splitlines()[0].startswith(
            'Fuel is at or below reserve (0.0 hours of fuel left before reserve)'))
        parsed = cli.build_parser().parse_args([
            'runway', 'site-a', '--delivery-advance-hours', '4',
            '--safety-buffer-hours', '8', '--topup-litres', '50000',
            '--target-runway-hours', '60', '--burn-reduction-pct', '25'])
        self.assertEqual(parsed.delivery_advance_hours, '4')
        self.assertEqual(parsed.safety_buffer_hours, '8')
        self.assertEqual(parsed.topup_litres, '50000')
        self.assertEqual(parsed.target_runway_hours, '60')
        self.assertEqual(parsed.burn_reduction_pct, '25')


if __name__ == '__main__':
    unittest.main()
