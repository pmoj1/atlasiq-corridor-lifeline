"""A333 deterministic synthetic tests for pilot integration health registry.

Temp SQLite/in-memory fixtures and injected clocks only; no real provider or
network calls, credentials, secrets, email, deployment or package actions.
Covers endpoint name/type/URL allowlists and secret-like rejection, no-credential
schema, synthetic check recording, pure staleness/degraded/down derivation,
consecutive-failure escalation flags, injected-clock/timezone boundaries,
strict tenant isolation, private persistence/reopen, concurrency, and source/
import hygiene.
"""
import ast
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline import pilot_integration_health as integration

BASE = datetime(2026, 12, 21, 0, 0, 0, tzinfo=timezone.utc)
SECOND = timedelta(seconds=1)
MINUTE = timedelta(minutes=1)
SECRET_MARKER = 'SYNTHETIC-A333-SECRET-MARKER-52'


class FakeClock:
    def __init__(self, value):
        self.value = value

    def __call__(self):
        return self.value


def check(checked_at, success, **extra):
    value = {'checked_at': checked_at, 'success': success}
    value.update(extra)
    return value


def make_health(successes, *, step=10, base=BASE):
    return [
        check(base + timedelta(seconds=index * step), bool(success))
        for index, success in enumerate(successes)
    ]


class ValidationAndRegistryTests(unittest.TestCase):
    def test_constants_constructor_endpoint_validation_and_secret_rejection(self):
        self.assertEqual(integration.INTEGRATION_TYPES, (
            'http_api', 'webhook', 'smtp', 'sftp', 'database',
            'message_queue', 'object_storage', 'other'))
        self.assertEqual(integration.HEALTH_STATUSES, (
            'unknown', 'ok', 'degraded', 'stale', 'down'))
        self.assertEqual(integration.DEFAULT_STALE_AFTER_SECONDS, 900)
        self.assertEqual(integration.DEFAULT_DOWN_AFTER_FAILURES, 3)
        self.assertEqual(integration.DEFAULT_ESCALATION_AFTER_FAILURES, 3)
        self.assertIs(integration.PilotIntegrationHealth,
                      integration.IntegrationHealthStore)
        for now in (42, 'clock', []):
            with self.assertRaises(integration.IntegrationHealthValidationError):
                integration.IntegrationHealthStore(':memory:', now=now)

        store = integration.IntegrationHealthStore(':memory:', now=lambda: BASE)
        self.addCleanup(store.close)
        for tenant in (None, '', ' ten_a', 'ten_a ', 'ten a', 'ten\x00a',
                       't' * 201, 7):
            with self.assertRaises(integration.IntegrationHealthValidationError):
                store.register_endpoint(tenant, 'fuel-feed', 'http_api')
        for name in (None, '', 'Upper', 'has space', '1starts', 'a' * 65,
                     'bad/name', 7):
            with self.assertRaises(integration.IntegrationHealthValidationError):
                store.register_endpoint('ten_a', name, 'http_api')
        for kind in (None, '', 'rest', 'HTTP_API', 'provider', 1):
            with self.assertRaises(integration.IntegrationHealthValidationError):
                store.register_endpoint('ten_a', 'fuel-feed', kind)
        for threshold in (None, 0, -1, True, 1.5, '60', 10 ** 12):
            for label in ('stale_after_seconds', 'down_after_failures',
                          'escalation_after_failures'):
                with self.assertRaises(
                        integration.IntegrationHealthValidationError):
                    store.register_endpoint(
                        'ten_a', 'fuel-feed', 'http_api', **{label: threshold})
        bad_urls = [
            'http://api.example.invalid/v1', 'ftp://api.example.invalid/v1',
            'https://api.example.invalid/v1?token=abc',
            'https://api.example.invalid/v1#frag',
            'https://user:pass@api.example.invalid/v1',
            'https://localhost/v1', 'https://api/v1', 'not-a-url',
            'https://api.example.invalid:99999/v1', '',
            'https://api.example.invalid/v1 password=abc',
            'https://api.example.invalid/sk-SYNTHETIC-SECRET-123456',
            'https://api.example.invalid/whsec_SYNTHETIC-SECRET-123456',
            'https://api.example.invalid/v1/eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.sig123456',
            'https://user:' + SECRET_MARKER + '@api.example.invalid/v1',
        ]
        for url in bad_urls:
            with self.subTest(url=url):
                with self.assertRaises(integration.IntegrationHealthValidationError):
                    store.register_endpoint('ten_a', 'fuel-feed', 'http_api',
                                            endpoint_url=url)
        for extra in ({'api_key': SECRET_MARKER}, {'password': SECRET_MARKER},
                      {'credentials': SECRET_MARKER}, {'token': SECRET_MARKER}):
            with self.assertRaises(integration.IntegrationHealthValidationError) as caught:
                store.register_endpoint('ten_a', 'fuel-feed', 'http_api', **extra)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_url in (
                'https://api.example.invalid/v1/password=' + SECRET_MARKER,
                'https://api.example.invalid/sk-' + SECRET_MARKER,
                'https://api.example.invalid/token=' + SECRET_MARKER):
            with self.assertRaises(integration.IntegrationHealthError) as caught:
                store.register_endpoint('ten_a', 'fuel-feed', 'http_api',
                                        endpoint_url=bad_url)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for registered in ('bad', '2026-12-21T00:00:00', datetime(2026, 12, 21),
                           True, []):
            with self.assertRaises(integration.IntegrationHealthValidationError):
                store.register_endpoint('ten_a', 'fuel-feed', 'http_api',
                                        registered_at=registered)

        endpoint = store.register_endpoint(
            'ten_a', 'fuel-feed', 'http_api',
            endpoint_url='https://api.example.invalid/v1/fuel',
            stale_after_seconds=120, down_after_failures=2,
            escalation_after_failures=2)
        self.assertEqual(endpoint, {
            'tenant_id': 'ten_a', 'name': 'fuel-feed',
            'integration_type': 'http_api',
            'endpoint_url': 'https://api.example.invalid/v1/fuel',
            'stale_after_seconds': 120,
            'down_after_failures': 2,
            'escalation_after_failures': 2,
            'registered_at': '2026-12-21T00:00:00.000000+00:00',
        })
        with self.assertRaises(integration.IntegrationHealthConflict):
            store.register_endpoint('ten_a', 'fuel-feed', 'webhook')
        # Same name is independent under another tenant.
        other = store.register_endpoint(
            'ten_b', 'fuel-feed', 'webhook', registered_at=BASE)
        self.assertEqual(other['integration_type'], 'webhook')
        self.assertEqual(store.get_endpoint('ten_a', 'fuel-feed'),
                         endpoint)
        self.assertIsNone(store.get_endpoint('ten_b', 'missing'))
        self.assertIsNone(store.get_endpoint('ten_c', 'fuel-feed'))

    def test_endpoint_listing_filters_and_secret_free_module_schema(self):
        store = integration.IntegrationHealthStore(':memory:', now=lambda: BASE)
        self.addCleanup(store.close)
        store.register_endpoint('ten_a', 'b-feed', 'http_api')
        store.register_endpoint('ten_a', 'a-mail', 'smtp')
        store.register_endpoint('ten_b', 'c-webhook', 'webhook')
        items = store.list_endpoints('ten_a', at=BASE)
        self.assertEqual([item['name'] for item in items], ['a-mail', 'b-feed'])
        self.assertTrue(all(item['tenant_id'] == 'ten_a' for item in items))
        self.assertTrue(all(item['status'] == 'unknown' for item in items))
        self.assertEqual([item['name'] for item in store.list_endpoints(
            'ten_a', integration_type='smtp', at=BASE)], ['a-mail'])
        self.assertEqual(store.list_endpoints(
            'ten_a', integration_type='webhook', at=BASE), [])
        self.assertEqual([item['name'] for item in store.list_endpoints(
            'ten_a', status='unknown', at=BASE)], ['a-mail', 'b-feed'])
        for bad_kind in ('rest', '', None):
            if bad_kind is None:
                continue
            with self.assertRaises(integration.IntegrationHealthValidationError):
                store.list_endpoints('ten_a', integration_type=bad_kind)
        for bad_status in ('ready', 'error', '', 1):
            with self.assertRaises(integration.IntegrationHealthValidationError):
                store.list_endpoints('ten_a', status=bad_status)
        columns = set()
        for table in ('pilot_integration_endpoints',
                      'pilot_integration_health_checks'):
            columns.update(row[1] for row in store._db.execute(
                f'PRAGMA table_info({table})'))
        for forbidden in ('secret', 'credential', 'password', 'token',
                          'api_key', 'cookie', 'authorization'):
            self.assertFalse(any(forbidden in column.lower()
                                 for column in columns), columns)
        self.assertNotIn(SECRET_MARKER, json.dumps(
            store.evaluate_all('ten_a', at=BASE), sort_keys=True))


class PureHealthEvaluationTests(unittest.TestCase):
    def test_no_data_status_staleness_boundaries_and_freshness(self):
        empty = integration.evaluate_health([], at=BASE)
        self.assertEqual(empty, {
            'status': 'unknown',
            'healthy': False,
            'fresh': False,
            'stale': True,
            'age_seconds': None,
            'last_checked_at': None,
            'last_result': None,
            'last_check_id': None,
            'last_latency_ms': None,
            'consecutive_failures': 0,
            'escalation_flag': False,
            'escalation_reason': None,
            'check_count': 0,
        })
        checks = [check(BASE, True, check_id='chk-1', latency_ms=12.5)]
        exact = integration.evaluate_health(
            checks, at=BASE + timedelta(seconds=900),
            stale_after_seconds=900)
        self.assertEqual(exact['status'], 'ok')
        self.assertTrue(exact['healthy'])
        self.assertTrue(exact['fresh'])
        self.assertFalse(exact['stale'])
        self.assertEqual(exact['age_seconds'], 900)
        self.assertEqual(exact['last_checked_at'],
                         '2026-12-21T00:00:00.000000+00:00')
        self.assertEqual(exact['last_result'], 'success')
        self.assertEqual(exact['last_check_id'], 'chk-1')
        self.assertEqual(exact['last_latency_ms'], 12.5)
        self.assertEqual(exact['consecutive_failures'], 0)
        self.assertFalse(exact['escalation_flag'])
        self.assertIsNone(exact['escalation_reason'])
        self.assertEqual(exact['check_count'], 1)
        stale = integration.evaluate_health(
            checks, at=BASE + timedelta(seconds=900, microseconds=1),
            stale_after_seconds=900)
        self.assertEqual(stale['status'], 'stale')
        self.assertFalse(stale['healthy'])
        self.assertFalse(stale['fresh'])
        self.assertTrue(stale['stale'])
        self.assertEqual(stale['age_seconds'], 900.000001)

    def test_degraded_down_escalation_success_reset_and_custom_thresholds(self):
        checks = make_health([True, False, False, False])
        # Latest three are failures; at the last check time it is fresh.
        at = BASE + timedelta(seconds=30)
        one = integration.evaluate_health(
            checks[:2], at=at, stale_after_seconds=900)
        self.assertEqual(one['status'], 'degraded')
        self.assertFalse(one['healthy'])
        self.assertEqual(one['consecutive_failures'], 1)
        self.assertFalse(one['escalation_flag'])
        two = integration.evaluate_health(
            checks[:3], at=at, stale_after_seconds=900)
        self.assertEqual(two['status'], 'degraded')
        self.assertEqual(two['consecutive_failures'], 2)
        self.assertFalse(two['escalation_flag'])
        three = integration.evaluate_health(
            checks, at=at, stale_after_seconds=900)
        self.assertEqual(three['status'], 'down')
        self.assertFalse(three['healthy'])
        self.assertEqual(three['consecutive_failures'], 3)
        self.assertTrue(three['escalation_flag'])
        self.assertEqual(three['escalation_reason'], 'consecutive_failures')
        # Success resets consecutive failures and escalation flag.
        reset = integration.evaluate_health(
            checks + [check(BASE + timedelta(seconds=40), True)], at=at + 10 * SECOND,
            stale_after_seconds=900)
        self.assertEqual(reset['status'], 'ok')
        self.assertEqual(reset['consecutive_failures'], 0)
        self.assertFalse(reset['escalation_flag'])
        # Custom thresholds: escalation before down is possible.
        early_escalation = integration.evaluate_health(
            checks[:3], at=at, stale_after_seconds=900,
            down_after_failures=3, escalation_after_failures=2)
        self.assertEqual(early_escalation['status'], 'degraded')
        self.assertEqual(early_escalation['consecutive_failures'], 2)
        self.assertTrue(early_escalation['escalation_flag'])
        down_two = integration.evaluate_health(
            checks[:3], at=at, stale_after_seconds=900,
            down_after_failures=2, escalation_after_failures=2)
        self.assertEqual(down_two['status'], 'down')
        self.assertTrue(down_two['escalation_flag'])
        # Down remains down even when old/stale; degrade count preserved.
        old_down = integration.evaluate_health(
            checks, at=BASE + timedelta(days=2), stale_after_seconds=60)
        self.assertEqual(old_down['status'], 'down')
        self.assertTrue(old_down['stale'])
        self.assertFalse(old_down['fresh'])
        self.assertTrue(old_down['escalation_flag'])

    def test_future_checks_tie_order_timezone_and_validation_errors(self):
        checks = [
            check(BASE, False, check_id='chk-fail'),
            check(BASE + 30 * SECOND, True, check_id='chk-success'),
            check(BASE + 60 * SECOND, False, check_id='chk-future'),
        ]
        report = integration.evaluate_health(checks, at=BASE + 30 * SECOND)
        self.assertEqual(report['status'], 'ok')
        self.assertEqual(report['last_check_id'], 'chk-success')
        self.assertEqual(report['check_count'], 2)
        self.assertEqual(report['consecutive_failures'], 0)
        # Timezone-offset-equivalent inputs/evaluation are identical.
        plus8 = timezone(timedelta(hours=8))
        equivalent = integration.evaluate_health(
            [check(item['checked_at'].astimezone(plus8).isoformat(),
                   item['success'], check_id=item['check_id'])
             for item in checks],
            at=(BASE + 30 * SECOND).astimezone(plus8))
        self.assertEqual(equivalent, report)
        # Equal timestamps preserve input order as latest-order tie-break.
        tie_failure_last = integration.evaluate_health(
            [check(BASE, True), check(BASE, False)], at=BASE)
        self.assertEqual(tie_failure_last['status'], 'degraded')
        self.assertEqual(tie_failure_last['last_result'], 'failure')
        tie_success_last = integration.evaluate_health(
            [check(BASE, False), check(BASE, True)], at=BASE)
        self.assertEqual(tie_success_last['status'], 'ok')

        for at in (None, 'bad', datetime(2026, 12, 21), True, [],
                   SECRET_MARKER):
            with self.assertRaises(integration.IntegrationHealthValidationError) as caught:
                integration.evaluate_health([], at=at)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for bad_checks in (None, 'checks', b'bytes', 4,
                           {'checked_at': BASE, 'success': True},
                           [None], [{'checked_at': BASE}],
                           [{'success': True}],
                           [check(BASE, 1)], [check(BASE, 'true')],
                           [check('bad', True)],
                           [check(datetime(2026, 12, 21), True)],
                           [check(SECRET_MARKER, True)],
                           [check(BASE, True, check_id='bad id')],
                           [check(BASE, True, latency_ms=-1)],
                           [check(BASE, True, latency_ms=float('nan'))],
                           [check(BASE, True, latency_ms=True)],
                           [check(BASE, True, tenant_id='ten_a')],
                           [check(BASE, True, detail=SECRET_MARKER)]):
            with self.assertRaises(integration.IntegrationHealthValidationError) as caught:
                integration.evaluate_health(bad_checks, at=BASE)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        for threshold in (0, -1, True, 1.5, '60'):
            with self.assertRaises(integration.IntegrationHealthValidationError):
                integration.evaluate_health(
                    [], at=BASE, stale_after_seconds=threshold)
            with self.assertRaises(integration.IntegrationHealthValidationError):
                integration.evaluate_health(
                    [], at=BASE, down_after_failures=threshold)
            with self.assertRaises(integration.IntegrationHealthValidationError):
                integration.evaluate_health(
                    [], at=BASE, escalation_after_failures=threshold)


class StoreEvaluationAndIsolationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / 'private-integrations' / 'pilot.sqlite3'
        self.clock = FakeClock(BASE)
        self.store = integration.IntegrationHealthStore(
            self.path, now=self.clock)
        self.addCleanup(self.store.close)

    def test_store_records_checks_evaluates_clocks_and_summarizes(self):
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.path.parent.stat().st_mode), 0o700)
        endpoint = self.store.register_endpoint(
            'ten_a', 'weather-api', 'http_api',
            endpoint_url='https://api.example.invalid/weather',
            stale_after_seconds=120, down_after_failures=3,
            escalation_after_failures=2)
        self.assertEqual(endpoint['registered_at'],
                         '2026-12-21T00:00:00.000000+00:00')
        self.assertEqual(self.store.evaluate_endpoint(
            'ten_a', 'weather-api')['status'], 'unknown')
        self.assertEqual(self.store.evaluate_all('ten_a')['status_counts'], {
            'unknown': 1, 'ok': 0, 'degraded': 0, 'stale': 0, 'down': 0})

        first = self.store.record_check(
            'ten_a', 'weather-api', True, check_id='chk-1', latency_ms=25)
        self.assertEqual(first['tenant_id'], 'ten_a')
        self.assertEqual(first['name'], 'weather-api')
        self.assertEqual(first['success'], True)
        self.assertEqual(first['checked_at'],
                         '2026-12-21T00:00:00.000000+00:00')
        self.assertEqual(first['recorded_at'],
                         '2026-12-21T00:00:00.000000+00:00')
        self.assertEqual(self.store.evaluate_endpoint(
            'ten_a', 'weather-api')['status'], 'ok')
        self.clock.value = BASE + 10 * SECOND
        fail1 = self.store.record_check('ten_a', 'weather-api', False)
        self.assertTrue(fail1['check_id'].startswith('chk_'))
        state = self.store.evaluate_endpoint('ten_a', 'weather-api')
        self.assertEqual(state['status'], 'degraded')
        self.assertEqual(state['consecutive_failures'], 1)
        self.assertFalse(state['escalation_flag'])
        self.clock.value = BASE + 20 * SECOND
        self.store.record_check('ten_a', 'weather-api', False)
        state = self.store.evaluate_endpoint('ten_a', 'weather-api')
        self.assertEqual(state['status'], 'degraded')
        self.assertEqual(state['consecutive_failures'], 2)
        self.assertTrue(state['escalation_flag'])
        self.assertEqual(state['escalation_reason'], 'consecutive_failures')
        self.clock.value = BASE + 30 * SECOND
        self.store.record_check('ten_a', 'weather-api', False, latency_ms=0)
        state = self.store.evaluate_endpoint('ten_a', 'weather-api')
        self.assertEqual(state['status'], 'down')
        self.assertEqual(state['consecutive_failures'], 3)
        self.assertTrue(state['escalation_flag'])
        self.assertEqual(state['check_count'], 4)
        self.clock.value = BASE + 40 * SECOND
        self.store.record_check('ten_a', 'weather-api', True)
        state = self.store.evaluate_endpoint('ten_a', 'weather-api')
        self.assertEqual(state['status'], 'ok')
        self.assertTrue(state['healthy'])
        self.assertEqual(state['consecutive_failures'], 0)
        self.assertFalse(state['escalation_flag'])
        # Exact stale boundary then one microsecond past boundary.
        self.clock.value = BASE + 40 * SECOND + timedelta(seconds=120)
        self.assertEqual(self.store.evaluate_endpoint(
            'ten_a', 'weather-api')['status'], 'ok')
        self.clock.value = BASE + 40 * SECOND + timedelta(
            seconds=120, microseconds=1)
        stale = self.store.evaluate_endpoint('ten_a', 'weather-api')
        self.assertEqual(stale['status'], 'stale')
        self.assertTrue(stale['stale'])
        self.assertFalse(stale['fresh'])

        self.store.register_endpoint('ten_a', 'mail-relay', 'smtp')
        summary = self.store.evaluate_all('ten_a')
        self.assertEqual(summary['count'], 2)
        self.assertEqual([item['name'] for item in summary['endpoints']],
                         ['mail-relay', 'weather-api'])
        self.assertEqual(summary['status_counts'], {
            'unknown': 1, 'ok': 0, 'degraded': 0, 'stale': 1, 'down': 0})
        self.assertEqual(summary['escalations'], [])
        self.assertEqual(self.store.list_endpoints(
            'ten_a', status='stale')[-1]['name'], 'weather-api')
        self.assertEqual(self.store.evaluate_endpoint(
            'ten_a', 'weather-api',
            at=(BASE + 40 * SECOND).astimezone(
                timezone(timedelta(hours=8))).isoformat())['status'], 'ok')

    def test_store_validation_duplicates_check_isolation_and_extra_fields(self):
        self.store.register_endpoint('ten_a', 'fuel-feed', 'http_api',
                                     stale_after_seconds=60)
        self.store.register_endpoint('ten_b', 'fuel-feed', 'webhook')
        for call in (
                lambda: self.store.record_check('ten_a', 'fuel-feed', 1),
                lambda: self.store.record_check('ten_a', 'fuel-feed', 'true'),
                lambda: self.store.record_check(
                    'ten_a', 'fuel-feed', True, latency_ms=-1),
                lambda: self.store.record_check(
                    'ten_a', 'fuel-feed', True, latency_ms=float('inf')),
                lambda: self.store.record_check(
                    'ten_a', 'fuel-feed', True, latency_ms=True),
                lambda: self.store.record_check(
                    'ten_a', 'fuel-feed', True, check_id='bad id'),
                lambda: self.store.record_check(
                    'ten_a', 'fuel-feed', True,
                    checked_at='2026-12-21T00:00:00'),
                lambda: self.store.record_check(
                    'ten_a', 'fuel-feed', True, checked_at=SECRET_MARKER),
                lambda: self.store.record_check(
                    'ten_a', 'fuel-feed', True, detail=SECRET_MARKER),
                lambda: self.store.record_check(
                    'ten_a', 'fuel-feed', True, secret=SECRET_MARKER)):
            with self.assertRaises(integration.IntegrationHealthError) as caught:
                call()
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertEqual(self.store.list_checks('ten_a', 'fuel-feed'), [])

        recorded = self.store.record_check(
            'ten_a', 'fuel-feed', False, check_id='chk-shared')
        with self.assertRaises(integration.IntegrationHealthConflict):
            self.store.record_check(
                'ten_a', 'fuel-feed', True, check_id='chk-shared')
        # Same check id under another tenant is independent.
        other = self.store.record_check(
            'ten_b', 'fuel-feed', True, check_id='chk-shared')
        self.assertEqual(other['tenant_id'], 'ten_b')
        self.assertEqual(other['success'], True)
        self.assertEqual(self.store.get_check('ten_a', 'chk-shared'),
                         recorded)
        self.assertEqual(self.store.get_check('ten_b', 'chk-shared'), other)
        self.assertIsNone(self.store.get_check('ten_c', 'chk-shared'))
        self.assertIsNone(self.store.get_check('ten_a', 'chk-missing'))
        # Checks do not bleed across same-named endpoints in another tenant.
        self.assertEqual(self.store.evaluate_endpoint(
            'ten_b', 'fuel-feed')['status'], 'ok')
        self.assertEqual(self.store.evaluate_endpoint(
            'ten_b', 'fuel-feed')['check_count'], 1)
        self.assertEqual(self.store.evaluate_endpoint(
            'ten_b', 'fuel-feed')['status'], 'ok')
        self.assertEqual(self.store.evaluate_endpoint(
            'ten_a', 'fuel-feed')['status'], 'degraded')
        # Missing/foreign endpoint mutations are generic and do not create data.
        for call in (
                lambda: self.store.record_check(
                    'ten_a', 'missing-feed', True),
                lambda: self.store.record_check(
                    'ten_c', 'fuel-feed', True),
                lambda: self.store.evaluate_endpoint(
                    'ten_a', 'missing-feed'),
                lambda: self.store.evaluate_endpoint(
                    'ten_c', 'fuel-feed')):
            with self.assertRaises(integration.IntegrationHealthNotFound) as caught:
                call()
            self.assertEqual(str(caught.exception), 'Endpoint not found')
        self.assertEqual(self.store.list_checks('ten_a', 'missing-feed'), [])
        for bad_limit in (0, 501, True, 1.5, '1'):
            with self.assertRaises(integration.IntegrationHealthValidationError):
                self.store.list_checks('ten_a', 'fuel-feed', limit=bad_limit)
        for bad_offset in (-1, 100001, True, 1.5, '0'):
            with self.assertRaises(integration.IntegrationHealthValidationError):
                self.store.list_checks('ten_a', 'fuel-feed', offset=bad_offset)
        for bad_tenant in (None, '', ' ten', 'ten a', 'ten\x00a', 't' * 201):
            with self.assertRaises(integration.IntegrationHealthValidationError):
                self.store.evaluate_all(bad_tenant)
            with self.assertRaises(integration.IntegrationHealthValidationError):
                self.store.get_endpoint(bad_tenant, 'fuel-feed')
            with self.assertRaises(integration.IntegrationHealthValidationError):
                self.store.list_endpoints(bad_tenant)
        self.assertEqual(self.store.evaluate_all('ten_unknown'), {
            'tenant_id': 'ten_unknown',
            'evaluated_at': '2026-12-21T00:00:00.000000+00:00',
            'endpoints': [],
            'count': 0,
            'status_counts': {'unknown': 0, 'ok': 0, 'degraded': 0,
                              'stale': 0, 'down': 0},
            'escalations': [],
        })

    def test_checks_listing_persistence_reopen_and_no_secret_bytes(self):
        self.store.register_endpoint(
            'ten_a', 'fuel-feed', 'http_api',
            endpoint_url='https://api.example.invalid/fuel')
        first = self.store.record_check(
            'ten_a', 'fuel-feed', True, check_id='chk-a',
            checked_at=BASE + 2 * SECOND, latency_ms=5)
        second = self.store.record_check(
            'ten_a', 'fuel-feed', False, check_id='chk-b',
            checked_at=BASE + 1 * SECOND)
        self.assertEqual([item['check_id'] for item in
                          self.store.list_checks('ten_a', 'fuel-feed')],
                         ['chk-b', 'chk-a'])
        self.assertEqual([item['check_id'] for item in
                          self.store.list_checks(
                              'ten_a', 'fuel-feed', limit=1, offset=1)],
                         ['chk-a'])
        self.assertEqual(self.store.list_checks('ten_b', 'fuel-feed'), [])
        state = self.store.evaluate_endpoint(
            'ten_a', 'fuel-feed', at=BASE + 2 * SECOND)
        self.assertEqual(state['last_check_id'], 'chk-a')
        self.assertEqual(state['last_result'], 'success')
        self.assertEqual(state['check_count'], 2)
        self.clock.value = BASE + 5 * SECOND

        # Rejected secret-like registration leaves no secret marker in DB bytes.
        with self.assertRaises(integration.IntegrationHealthError) as caught:
            self.store.register_endpoint(
                'ten_a', 'bad-feed', 'http_api',
                endpoint_url='https://api.example.invalid/v1?token='
                             + SECRET_MARKER)
        self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.store.close()
        self.store.close()
        for call in (
                lambda: self.store.get_endpoint('ten_a', 'fuel-feed'),
                lambda: self.store.list_endpoints('ten_a'),
                lambda: self.store.evaluate_all('ten_a'),
                lambda: self.store.evaluate_endpoint('ten_a', 'fuel-feed'),
                lambda: self.store.record_check('ten_a', 'fuel-feed', True),
                lambda: self.store.get_check('ten_a', 'chk-a'),
                lambda: self.store.list_checks('ten_a', 'fuel-feed'),
                lambda: self.store.register_endpoint(
                    'ten_a', 'new-feed', 'http_api')):
            with self.assertRaises(integration.IntegrationHealthError):
                call()
        raw = self.path.read_bytes()
        self.assertNotIn(SECRET_MARKER.encode('utf-8'), raw)

        reopened = integration.IntegrationHealthStore(
            self.path, now=lambda: BASE + 5 * SECOND)
        try:
            self.assertEqual(reopened.get_endpoint(
                'ten_a', 'fuel-feed')['integration_type'], 'http_api')
            self.assertEqual(reopened.get_check('ten_a', 'chk-a'), first)
            self.assertEqual(reopened.get_check('ten_a', 'chk-b'), second)
            self.assertEqual(reopened.list_checks(
                'ten_a', 'fuel-feed')[0]['check_id'], 'chk-b')
            reopened_state = reopened.evaluate_endpoint(
                'ten_a', 'fuel-feed')
            self.assertEqual(reopened_state['last_check_id'], 'chk-a')
            self.assertEqual(reopened_state['status'], 'ok')
            self.assertEqual(len(reopened.evaluate_all('ten_a')['endpoints']), 1)
        finally:
            reopened.close()

    def test_concurrent_duplicate_registration_and_check_recording_serialize(self):
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = [pool.submit(
                self.store.register_endpoint, 'ten_a', 'race-feed', 'http_api')
                for _ in range(12)]
            successes = 0
            conflicts = 0
            for future in futures:
                try:
                    future.result()
                    successes += 1
                except integration.IntegrationHealthConflict:
                    conflicts += 1
        self.assertEqual((successes, conflicts), (1, 11))
        self.assertEqual(len(self.store.list_endpoints('ten_a')), 1)

        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = [pool.submit(
                self.store.record_check, 'ten_a', 'race-feed', True,
                check_id='chk-race') for _ in range(12)]
            successes = 0
            conflicts = 0
            for future in futures:
                try:
                    future.result()
                    successes += 1
                except integration.IntegrationHealthConflict:
                    conflicts += 1
        self.assertEqual((successes, conflicts), (1, 11))
        self.assertEqual(len(self.store.list_checks(
            'ten_a', 'race-feed')), 1)

        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(
                lambda index: self.store.record_check(
                    'ten_a', 'race-feed', index % 2 == 0,
                    check_id=f'chk-{index}',
                    checked_at=BASE + timedelta(seconds=index)),
                range(12)))
        self.assertEqual(len(results), 12)
        self.assertEqual(len(self.store.list_checks(
            'ten_a', 'race-feed')), 13)


class ExternalActionHygieneTests(unittest.TestCase):
    def test_no_external_call_imports_or_commercial_fields(self):
        path = Path(integration.__file__)
        source = path.read_text(encoding='utf-8')
        tree = ast.parse(source)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module)
        allowed = {
            '__future__', 'collections.abc', 'datetime', 'decimal', 'math',
            'pathlib', 're', 'secrets', 'sqlite3', 'threading', 'time',
            'urllib.parse', 'tenant_auth',
        }
        self.assertLessEqual(imported, allowed, imported - allowed)
        for forbidden in ('urllib.request', 'http.client', 'socket',
                          'smtplib', 'subprocess', 'requests', 'ssl',
                          'ftplib', 'telnetlib'):
            self.assertFalse(any(name == forbidden or name.startswith(
                forbidden + '.') for name in imported), (forbidden, imported))
        store = integration.IntegrationHealthStore(':memory:', now=lambda: BASE)
        self.addCleanup(store.close)
        store.register_endpoint('ten_a', 'synthetic-feed', 'http_api')
        store.record_check('ten_a', 'synthetic-feed', True)
        report = store.evaluate_all('ten_a')
        blob = json.dumps(report, sort_keys=True, allow_nan=False).lower()
        for marker in ('price', 'pricing', 'currency', 'billing', 'invoice',
                       'payment', 'revenue', '$', 'usd'):
            self.assertNotIn(marker, blob)
        self.assertEqual(set(report['status_counts']),
                         set(integration.HEALTH_STATUSES))


if __name__ == '__main__':
    unittest.main()
