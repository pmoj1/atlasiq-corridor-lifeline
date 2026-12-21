"""A379 deterministic synthetic tests for tenant currency/exchange-rate backend.

Temp SQLite/in-memory fixtures and injected clocks only; no real customer data,
secrets, FX feeds, live market rates, network, provider, deployment, email or
external calls. Proves caller-supplied 3-letter currency codes, bounded positive
Decimal rates, effective timestamps, latest-as-of lookup, deterministic 6-decimal
ROUND_HALF_UP conversion math, history queries, private storage/triggers and
secret-free errors.
"""
import ast
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import math
from pathlib import Path
import sqlite3
import tempfile
import unittest

from corridor_lifeline import pilot_currency_rates as rates

T0 = datetime(2026, 12, 21, 0, 0, 0, tzinfo=timezone.utc)
TENANT_A = 'ten_a379_alpha'
TENANT_B = 'ten_a379_beta'
SECRET_MARKER = 'SYNTHETIC-A379-SECRET-MARKER-4c9e'
SECRET_ASSIGNMENT = 'token=' + SECRET_MARKER
FIXED_ID_A = 'fxr_' + 'a' * 24
FIXED_ID_B = 'fxr_' + 'b' * 24
RECORD_KEYS = {
    'tenant_id', 'rate_id', 'base_currency', 'quote_currency', 'rate',
    'effective_at', 'source_label', 'recorded_at', 'recorded_by',
    'rate_source', 'live_fx_feed', 'external_calls',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'rate_id', 'base_currency', 'quote_currency',
    'rate', 'effective_at', 'source_label', 'action', 'actor', 'at',
    'rate_source', 'live_fx_feed', 'external_calls',
}
CONVERT_KEYS = {
    'tenant_id', 'from_currency', 'to_currency', 'amount', 'rate',
    'converted_amount', 'rate_id', 'effective_at', 'source_label',
    'evaluated_at', 'decimal_places', 'rounding', 'rate_source',
    'live_fx_feed', 'external_calls',
}


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat(timespec='microseconds')


class FakeClock:
    def __init__(self, values):
        self.values = list(values) if isinstance(values, (list, tuple)) else [values]
        self.calls = 0

    def __call__(self):
        value = self.values[min(self.calls, len(self.values) - 1)]
        self.calls += 1
        return value


class DeterministicIds:
    def __init__(self, values=None):
        self._values = list(values) if values is not None else None
        self._index = 0
        self._fallback = 0

    def __call__(self, prefix):
        if self._values is not None and self._index < len(self._values):
            value = self._values[self._index]
            self._index += 1
            assert value.startswith(prefix)
            return value
        self._fallback += 1
        value = prefix + format(self._fallback, '024x')
        self._index += 1
        return value


class CurrencyRateBase(unittest.TestCase):
    def make_store(self, **kwargs):
        kwargs.setdefault('now', FakeClock([T0]))
        store = rates.PilotCurrencyRateRegistry(':memory:', **kwargs)
        self.addCleanup(store.close)
        return store

    def assert_safe_error(self, operation, error_type=rates.CurrencyRateError,
                          *, status=None):
        with self.assertRaises(error_type) as caught:
            operation()
        error = caught.exception
        if status is not None:
            self.assertEqual(error.status, status)
        self.assertNotIn(SECRET_MARKER, str(error))
        self.assertNotIn(SECRET_ASSIGNMENT, str(error))
        return error


class ConstructorStorageAliasesTests(CurrencyRateBase):
    def test_constants_constructor_private_storage_context_aliases_and_codes(self):
        self.assertEqual(rates.RATE_ID_PREFIX, 'fxr_')
        self.assertEqual(rates.EVENT_ACTIONS, ('rate_recorded',))
        self.assertEqual(rates.DEFAULT_SOURCE_LABEL,
                         'caller-supplied-synthetic')
        self.assertEqual(rates.RATE_SOURCE, 'caller_supplied_synthetic')
        self.assertEqual(rates.MAX_RATE, Decimal('1000000000'))
        self.assertEqual(rates.MAX_AMOUNT, Decimal('1000000000000000'))
        self.assertEqual(rates.MAX_DECIMAL_PLACES, 12)
        self.assertEqual(rates.CONVERSION_DECIMAL_PLACES, 6)
        self.assertEqual(rates.CONVERSION_ROUNDING, 'ROUND_HALF_UP')
        self.assertEqual(rates.DEFAULT_MAX_RATES_PER_TENANT, 5000)
        self.assertIs(rates.PilotCurrencyRateStore,
                      rates.PilotCurrencyRateRegistry)
        self.assertIs(rates.CurrencyRateRegistry,
                      rates.PilotCurrencyRateRegistry)
        self.assertIs(rates.CurrencyRateStore,
                      rates.PilotCurrencyRateRegistry)

        clock = FakeClock([T0])
        messages = FakeClock([T0])
        store = self.make_store(now=clock, id_generator=DeterministicIds())
        self.assertEqual(store.validate_currency_code('USD'), 'USD')
        self.assertEqual(
            store.validate_currency_code('ZZZ'), 'ZZZ')
        for code in (None, 123, '', 'US', 'USDD', 'usd', 'Usd', 'US1',
                     ' USD', 'USD ', SECRET_ASSIGNMENT, 3):
            self.assert_safe_error(
                lambda value=code: store.validate_currency_code(value),
                rates.CurrencyRateValidationError, status=422)

        with tempfile.TemporaryDirectory() as tmp:
            private_dir = Path(tmp) / 'private-currency'
            path = private_dir / 'currency-rates.sqlite3'
            with rates.PilotCurrencyRateRegistry(
                    path, now=messages,
                    id_generator=DeterministicIds()) as disk:
                record = disk.record_rate(
                    TENANT_A, 'USD', 'AUD', '1.25')
                self.assertEqual(record['rate_id'], 'fxr_' + '0' * 23 + '1')
                self.assertEqual(record['recorded_at'], iso(T0))
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(private_dir.stat().st_mode & 0o777, 0o700)
            reopened = rates.PilotCurrencyRateRegistry(
                path, now=messages)
            self.assertEqual(reopened.get_rate(TENANT_A, record['rate_id']),
                             record)
            reopened.close()
            reopened.close()
            self.assert_safe_error(
                lambda: reopened.get_rate(TENANT_A, record['rate_id']),
                rates.CurrencyRateStorageError, status=503)
            with sqlite3.connect(path) as db:
                self.assertEqual(
                    db.execute(
                        'SELECT COUNT(*) FROM pilot_currency_rates'
                    ).fetchone()[0], 1)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            symlink = root / 'rates-link'
            target = root / 'target'
            target.write_text('synthetic', encoding='utf-8')
            symlink.symlink_to(target)
            blocker = root / 'not-a-dir'
            blocker.write_text('synthetic', encoding='utf-8')
            for bad_path in ('', root, symlink,
                             blocker / 'rates.sqlite3'):
                self.assert_safe_error(
                    lambda value=bad_path: rates.PilotCurrencyRateRegistry(
                        value, now=FakeClock([T0])),
                    rates.CurrencyRateStorageError, status=503)
            self.assertFalse((blocker / 'rates.sqlite3').exists())

        for kwargs in (
                {'now': 'not-callable'},
                {'id_generator': 'not-callable'},
                {'max_rates_per_tenant': 0},
                {'max_rates_per_tenant': True},
                {'max_rates_per_tenant':
                 rates.HARD_MAX_RATES_PER_TENANT + 1},
                {'max_rates_per_tenant': 1.5}):
            self.assert_safe_error(
                lambda values=kwargs: rates.PilotCurrencyRateRegistry(
                    ':memory:', **values),
                rates.CurrencyRateError)


class RecordValidationSecretFreeTests(CurrencyRateBase):
    def test_record_fields_exact_keys_validation_secret_non_echo_and_redaction(self):
        store = self.make_store(
            now=FakeClock([T0]), id_generator=DeterministicIds())
        created = store.record_rate(
            TENANT_A, 'USD', 'AUD', '1.25',
            source_label='  Synthetic desk label  ',
            actor='  synthetic-planner  ')
        self.assertEqual(set(created), RECORD_KEYS)
        self.assertEqual(
            (created['tenant_id'], created['rate_id'],
             created['base_currency'], created['quote_currency'],
             created['rate'], created['effective_at'],
             created['source_label'], created['recorded_at'],
             created['recorded_by'], created['rate_source'],
             created['live_fx_feed'], created['external_calls']),
            (TENANT_A, 'fxr_' + '0' * 23 + '1', 'USD', 'AUD', '1.25',
             iso(T0), 'Synthetic desk label', iso(T0), 'synthetic-planner',
             'caller_supplied_synthetic', False, 0))
        self.assertEqual(store.get_rate(TENANT_A, created['rate_id']),
                         created)
        self.assertEqual(store.list_rates(TENANT_A), [created])
        history = store.list_history(TENANT_A)
        self.assertEqual(len(history), 1)
        event = history[0]
        self.assertEqual(set(event), EVENT_KEYS)
        self.assertEqual(
            (event['event_id'], event['tenant_id'], event['rate_id'],
             event['base_currency'], event['quote_currency'], event['rate'],
             event['effective_at'], event['source_label'], event['action'],
             event['actor'], event['at'], event['rate_source'],
             event['live_fx_feed'], event['external_calls']),
            (1, TENANT_A, created['rate_id'], 'USD', 'AUD', '1.25', iso(T0),
             'Synthetic desk label', 'rate_recorded', 'synthetic-planner',
             iso(T0), 'caller_supplied_synthetic', False, 0))

        # Decimal/int/float/string forms canonicalize; secret actor redacts.
        for value, expected in (
                (Decimal('1.2500'), '1.25'),
                (2, '2'),
                (1.5, '1.5'),
                ('0.000000000001', '0.000000000001'),
                (Decimal('1000000000'), '1000000000')):
            record = store.record_rate(
                TENANT_A, 'EUR', 'GBP', value,
                effective_at=T0 + timedelta(hours=1),
                source_label='Synthetic canonical source' if value == 2 else None,
                actor=SECRET_ASSIGNMENT if value == 2 else None,
                at=T0)
            self.assertEqual(record['rate'], expected)
            self.assertEqual(record['effective_at'],
                             iso(T0 + timedelta(hours=1)))
            self.assertEqual(record['recorded_at'], iso(T0))
            if value == 2:
                self.assertEqual(record['recorded_by'], rates.REDACTED)
                last_event = store.list_history(
                    TENANT_A, rate_id=record['rate_id'])[-1]
                self.assertEqual(last_event['actor'], rates.REDACTED)
                self.assertEqual(record['source_label'],
                                 'Synthetic canonical source')
            else:
                self.assertEqual(record['source_label'],
                                 rates.DEFAULT_SOURCE_LABEL)
        dumped = json.dumps(store.list_rates(TENANT_A), sort_keys=True)
        self.assertNotIn(SECRET_MARKER, dumped)
        self.assertNotIn(SECRET_ASSIGNMENT, dumped)

        base_args = ('USD', 'AUD', '1.25')
        before_records = len(store.list_rates(TENANT_A))
        before_events = len(store.list_history(TENANT_A))
        bad_tenant = ('', ' ten', 'ten a', 'ten\nname', 123, None,
                      'x' * 201, SECRET_ASSIGNMENT)
        for tenant in bad_tenant:
            self.assert_safe_error(
                lambda value=tenant: store.record_rate(
                    value, *base_args),
                rates.CurrencyRateValidationError, status=422)
        bad_codes = (None, 123, '', 'us', 'usd', 'US1', 'USDD', ' USD',
                     SECRET_ASSIGNMENT)
        for code in bad_codes:
            self.assert_safe_error(
                lambda value=code: store.record_rate(
                    TENANT_A, value, 'AUD', '1.25'),
                rates.CurrencyRateValidationError, status=422)
            self.assert_safe_error(
                lambda value=code: store.record_rate(
                    TENANT_A, 'USD', value, '1.25'),
                rates.CurrencyRateValidationError, status=422)
        self.assert_safe_error(
            lambda: store.record_rate(TENANT_A, 'USD', 'USD', '1.25'),
            rates.CurrencyRateValidationError, status=422)
        bad_rates = (
            None, True, False, 0, '0', -1, '-1', '1e3', '+1', ' 1', '1 ',
            'NaN', 'Infinity', math.nan, math.inf, -math.inf, 'abc',
            '1000000001', Decimal('1000000000.1'),
            Decimal('0.0000000000001'), '0.0000000000001',
            Decimal('1E+20'), [1], {})
        for value in bad_rates:
            self.assert_safe_error(
                lambda rate_value=value: store.record_rate(
                    TENANT_A, 'USD', 'AUD', rate_value),
                rates.CurrencyRateValidationError, status=422)
        for value in (T0.replace(tzinfo=None), 'not-a-time',
                      '2026-12-21T00:00:00', True, math.nan, math.inf,
                      None):
            if value is None:
                continue
            self.assert_safe_error(
                lambda instant=value: store.record_rate(
                    TENANT_A, 'USD', 'AUD', '1.25',
                    effective_at=instant),
                rates.CurrencyRateValidationError, status=422)
        for value in (123, '', '   ', 'bad\nlabel',
                      's' * (rates.MAX_SOURCE_LABEL_CHARS + 1),
                      SECRET_ASSIGNMENT):
            self.assert_safe_error(
                lambda label=value: store.record_rate(
                    TENANT_A, 'USD', 'AUD', '1.25', source_label=label),
                rates.CurrencyRateError, status=422)
        for value in (123, '', '   ', 'bad\nactor',
                      'a' * (rates.MAX_ACTOR_CHARS + 1)):
            self.assert_safe_error(
                lambda actor=value: store.record_rate(
                    TENANT_A, 'USD', 'AUD', '1.25', actor=actor),
                rates.CurrencyRateValidationError, status=422)
        for extra in (
                {'live_rate': '1.25'}, {'fx_feed': 'live'},
                {'provider': 'synthetic'}, {'api_key': SECRET_ASSIGNMENT},
                {'currency_name': 'Dollar'}, {'customer': 'synthetic'}):
            self.assert_safe_error(
                lambda values=extra: store.record_rate(
                    TENANT_A, 'USD', 'AUD', '1.25', **values),
                rates.CurrencyRateValidationError, status=422)
        self.assertEqual(len(store.list_rates(TENANT_A)), before_records)
        self.assertEqual(len(store.list_history(TENANT_A)), before_events)
        self.assertEqual(len(store.list_rates(TENANT_B)), 0)

        # Read/query validation.
        for rate_id in ('', 'fxr_1', 'FXR_' + 'a' * 24, 'fxr_' + 'g' * 24,
                        None, 123):
            self.assert_safe_error(
                lambda value=rate_id: store.get_rate(TENANT_A, value),
                rates.CurrencyRateValidationError, status=422)
        for kwargs in (
                {'limit': 0}, {'limit': rates.MAX_LIST_LIMIT + 1},
                {'limit': True}, {'limit': '1'}, {'offset': -1},
                {'offset': rates.MAX_LIST_OFFSET + 1}, {'offset': True},
                {'base_currency': 'usd'}, {'quote_currency': None}):
            if kwargs.get('quote_currency', 'x') is None:
                continue
            self.assert_safe_error(
                lambda values=kwargs: store.list_rates(TENANT_A, **values),
                rates.CurrencyRateValidationError)
        for kwargs in (
                {'limit': 0}, {'offset': -1}, {'rate_id': 'bad-id'},
                {'action': 'updated'}, {'base_currency': 'usd'},
                {'quote_currency': 123}):
            self.assert_safe_error(
                lambda values=kwargs: store.list_history(TENANT_A, **values),
                rates.CurrencyRateValidationError)
        self.assert_safe_error(
            lambda: store.latest_rate(
                TENANT_A, base_currency='USD', quote_currency='USD'),
            rates.CurrencyRateValidationError, status=422)
        self.assert_safe_error(
            lambda: store.latest_rate(
                TENANT_A, base_currency='usd', quote_currency='AUD'),
            rates.CurrencyRateValidationError, status=422)
        self.assert_safe_error(
            lambda: store.convert(
                TENANT_A, amount='1', from_currency='usd',
                to_currency='AUD'),
            rates.CurrencyRateValidationError, status=422)


class LatestRateLookupTests(CurrencyRateBase):
    def test_latest_rate_as_of_boundaries_tie_clock_reverse_and_isolation(self):
        clock = FakeClock([T0])
        store = self.make_store(now=clock, id_generator=DeterministicIds())
        r01 = store.record_rate(
            TENANT_A, 'USD', 'AUD', '1.10', effective_at=T0)
        r02 = store.record_rate(
            TENANT_A, 'USD', 'AUD', '1.20',
            effective_at=T0 + timedelta(hours=1))
        r03 = store.record_rate(
            TENANT_A, 'USD', 'AUD', '1.30',
            effective_at=T0 + timedelta(hours=2))
        tie = store.record_rate(
            TENANT_A, 'USD', 'AUD', '1.35',
            effective_at=T0 + timedelta(hours=2))
        reverse = store.record_rate(
            TENANT_A, 'AUD', 'USD', '0.90', effective_at=T0)
        other = store.record_rate(
            TENANT_A, 'USD', 'EUR', '0.85', effective_at=T0)

        def latest(at, *, tenant=TENANT_A, base='USD', quote='AUD'):
            return store.latest_rate(
                tenant, base_currency=base, quote_currency=quote, at=at)

        self.assertIsNone(latest(T0 - timedelta(seconds=1)))
        self.assertEqual(latest(T0)['rate_id'], r01['rate_id'])
        self.assertEqual(latest(T0 + timedelta(minutes=30))['rate_id'],
                         r01['rate_id'])
        self.assertEqual(latest(T0 + timedelta(hours=1))['rate_id'],
                         r02['rate_id'])
        self.assertEqual(latest(T0 + timedelta(hours=1, minutes=30))['rate_id'],
                         r02['rate_id'])
        self.assertEqual(latest(T0 + timedelta(hours=2))['rate_id'],
                         tie['rate_id'])
        self.assertEqual(latest(T0 + timedelta(hours=3))['rate_id'],
                         tie['rate_id'])
        self.assertEqual(latest(T0 + timedelta(hours=3))['rate'], '1.35')
        self.assertEqual(latest(T0, base='AUD', quote='USD')['rate_id'],
                         reverse['rate_id'])
        self.assertEqual(latest(T0, base='USD', quote='EUR')['rate_id'],
                         other['rate_id'])
        self.assertIsNone(latest(T0, base='EUR', quote='USD'))
        self.assertIsNone(latest(T0, tenant=TENANT_B))

        # Injected clock drives as-of when at is omitted.
        clock.values = [T0 + timedelta(hours=1, minutes=30)]
        self.assertEqual(
            store.latest_rate(
                TENANT_A, base_currency='USD', quote_currency='AUD')['rate'],
            '1.2')
        clock.values = [T0 + timedelta(hours=3)]
        self.assertEqual(
            store.latest_rate(
                TENANT_A, base_currency='USD', quote_currency='AUD')['rate'],
            '1.35')

        # Explicit at bypasses a failing clock.
        store._now = lambda: (_ for _ in ()).throw(RuntimeError('bad clock'))
        self.assertEqual(latest(T0)['rate'], '1.1')
        self.assert_safe_error(
            lambda: store.latest_rate(
                TENANT_A, base_currency='USD', quote_currency='AUD'),
            rates.CurrencyRateValidationError, status=422)
        for bad_at in (None, T0.replace(tzinfo=None), 'not-a-time',
                       True, math.nan, math.inf):
            if bad_at is None:
                # None uses the failing clock above and already validated.
                continue
            self.assert_safe_error(
                lambda value=bad_at: latest(value),
                rates.CurrencyRateValidationError, status=422)
        self.assertEqual(
            store.record_rate(
                TENANT_A, 'CAD', 'USD', '0.75', at=T0)['recorded_at'],
            iso(T0))
        self.assertEqual(store.latest_rate(
            TENANT_A, base_currency='CAD', quote_currency='USD', at=T0)['rate'],
            '0.75')


class ConversionMathTests(CurrencyRateBase):
    def test_pure_and_store_conversion_rounding_identity_direct_pair_and_errors(self):
        self.assertEqual(rates.convert_amount('10', '1.234567'),
                         '12.345670')
        self.assertEqual(rates.convert_amount('100.25', '1.5'),
                         '150.375000')
        self.assertEqual(rates.convert_amount('1.23456789', '1'),
                         '1.234568')
        self.assertEqual(rates.convert_amount('1', '0.0000005'),
                         '0.000001')
        self.assertEqual(rates.convert_amount('1', '0.0000004'),
                         '0.000000')
        self.assertEqual(rates.convert_amount('1.0000005', '1'),
                         '1.000001')
        self.assertEqual(rates.convert_amount('0', '100'), '0.000000')
        self.assertEqual(
            rates.convert_amount('999999999999999.999999', '1000000000'),
            '999999999999999999999000.000000')
        for amount, rate in (
                ('-1', '1'), ('1', '0'), ('1', '-1'),
                ('1.0000000000001', '1'), ('1', '1e2'),
                (True, '1'), (None, '1'), ('1', None),
                ('1', math.nan), ('1', math.inf),
                ('1000000000000001', '1'), ('1', '1000000001')):
            self.assert_safe_error(
                lambda a=amount, r=rate: rates.convert_amount(a, r),
                rates.CurrencyRateValidationError, status=422)

        store = self.make_store(
            now=FakeClock([T0]), id_generator=DeterministicIds())
        usd_aud = store.record_rate(
            TENANT_A, 'USD', 'AUD', '1.23456789',
            effective_at=T0, source_label='Synthetic desk label')
        converted = store.convert(
            TENANT_A, amount='100.25', from_currency='USD',
            to_currency='AUD', at=T0)
        self.assertEqual(set(converted), CONVERT_KEYS)
        self.assertEqual(
            (converted['tenant_id'], converted['from_currency'],
             converted['to_currency'], converted['amount'],
             converted['rate'], converted['converted_amount'],
             converted['rate_id'], converted['effective_at'],
             converted['source_label'], converted['evaluated_at'],
             converted['decimal_places'], converted['rounding'],
             converted['rate_source'], converted['live_fx_feed'],
             converted['external_calls']),
            (TENANT_A, 'USD', 'AUD', '100.25', '1.23456789',
             '123.765431', usd_aud['rate_id'], iso(T0),
             'Synthetic desk label', iso(T0), 6, 'ROUND_HALF_UP',
             'caller_supplied_synthetic', False, 0))
        self.assert_safe_error(
            lambda: store.convert(
                TENANT_A, amount='100.25', from_currency='USD',
                to_currency='AUD', at=T0 - timedelta(seconds=1)),
            rates.CurrencyRateNotFoundError, status=404)
        store.record_rate(
            TENANT_A, 'USD', 'AUD', '0.5',
            effective_at=T0 + timedelta(hours=1))
        later = store.convert(
            TENANT_A, amount='100.25', from_currency='USD',
            to_currency='AUD', at=T0 + timedelta(hours=1))
        self.assertEqual(
            (later['rate'], later['converted_amount'], later['rate_id']),
            ('0.5', '50.125000', store.list_rates(TENANT_A)[0]['rate_id']))

        # Identity conversion needs no stored rate and rounds to six decimals.
        identity = store.convert(
            TENANT_A, amount='1.0000005', from_currency='AAA',
            to_currency='AAA', at=T0)
        self.assertEqual(
            (identity['rate'], identity['converted_amount'],
             identity['rate_id'], identity['effective_at'],
             identity['source_label'], identity['decimal_places'],
             identity['rounding']),
            ('1', '1.000001', None, None, None, 6, 'ROUND_HALF_UP'))

        # Direct pair only: no reverse inference/triangulation/foreign lookup.
        self.assert_safe_error(
            lambda: store.convert(
                TENANT_A, amount='10', from_currency='AUD',
                to_currency='USD', at=T0),
            rates.CurrencyRateNotFoundError, status=404)
        self.assert_safe_error(
            lambda: store.convert(
                TENANT_B, amount='10', from_currency='USD',
                to_currency='AUD', at=T0),
            rates.CurrencyRateNotFoundError, status=404)
        for kwargs in (
                {'amount': '-1', 'from_currency': 'USD',
                 'to_currency': 'AUD'},
                {'amount': '1.0000000000001', 'from_currency': 'USD',
                 'to_currency': 'AUD'},
                {'amount': '1000000000000001', 'from_currency': 'USD',
                 'to_currency': 'AUD'},
                {'amount': '1', 'from_currency': 'usd',
                 'to_currency': 'AUD'},
                {'amount': '1', 'from_currency': 'USD',
                 'to_currency': 'USDD'},
                {'amount': '1', 'from_currency': 'USD',
                 'to_currency': 'AUD', 'at': 'not-a-time'}):
            self.assert_safe_error(
                lambda values=kwargs: store.convert(TENANT_A, **values),
                rates.CurrencyRateValidationError, status=422)
        # Default clock drives conversion when at is omitted.
        clock_store = self.make_store(now=FakeClock([T0]))
        clock_store.record_rate(
            TENANT_A, 'USD', 'AUD', '2', effective_at=T0)
        self.assertEqual(
            clock_store.convert(
                TENANT_A, amount='3', from_currency='USD',
                to_currency='AUD')['converted_amount'],
            '6.000000')
        # Explicit at bypasses a failing clock.
        clock_store._now = lambda: (_ for _ in ()).throw(RuntimeError('bad'))
        self.assertEqual(
            clock_store.convert(
                TENANT_A, amount='3', from_currency='USD',
                to_currency='AUD', at=T0)['converted_amount'],
            '6.000000')
        self.assert_safe_error(
            lambda: clock_store.convert(
                TENANT_A, amount='3', from_currency='USD',
                to_currency='AUD'),
            rates.CurrencyRateValidationError, status=422)


class HistoryPersistenceTriggersTests(CurrencyRateBase):
    def test_history_filters_pagination_persistence_triggers_and_schema_hygiene(self):
        with tempfile.TemporaryDirectory() as tmp:
            private_dir = Path(tmp) / 'nested' / 'currency'
            path = private_dir / 'rates.sqlite3'
            with rates.PilotCurrencyRateRegistry(
                    path, now=FakeClock([T0]),
                    id_generator=DeterministicIds()) as store:
                first = store.record_rate(
                    TENANT_A, 'USD', 'AUD', '1.10',
                    effective_at=T0, actor=SECRET_ASSIGNMENT,
                    source_label='Synthetic safe source')
                second = store.record_rate(
                    TENANT_A, 'USD', 'AUD', '1.20',
                    effective_at=T0 + timedelta(hours=1))
                third = store.record_rate(
                    TENANT_A, 'USD', 'EUR', '0.85',
                    effective_at=T0 + timedelta(hours=2))
                self.assertEqual(first['recorded_by'], rates.REDACTED)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(private_dir.stat().st_mode & 0o777, 0o700)
            raw_bytes = path.read_bytes()
            self.assertNotIn(SECRET_MARKER.encode('ascii'), raw_bytes)
            self.assertNotIn(SECRET_ASSIGNMENT.encode('ascii'), raw_bytes)
            with sqlite3.connect(path) as db:
                tables = {row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' "
                    "AND name NOT LIKE 'sqlite_%'")}
                self.assertEqual(tables, {'pilot_currency_rates',
                                           'pilot_currency_rate_events'})
                rate_columns = {row[1] for row in db.execute(
                    'PRAGMA table_info(pilot_currency_rates)')}
                event_columns = {row[1] for row in db.execute(
                    'PRAGMA table_info(pilot_currency_rate_events)')}
                self.assertTrue({
                    'tenant_id', 'rate_id', 'base_currency',
                    'quote_currency', 'rate', 'effective_at',
                    'source_label', 'recorded_at', 'recorded_by'}
                    <= rate_columns)
                self.assertTrue({
                    'event_id', 'tenant_id', 'rate_id', 'base_currency',
                    'quote_currency', 'rate', 'effective_at',
                    'source_label', 'action', 'actor', 'at'}
                    <= event_columns)
                for forbidden in (
                        'customer', 'email', 'phone', 'contact', 'provider',
                        'feed_url', 'api_key', 'token', 'password', 'secret',
                        'live_rate', 'source_url', 'note', 'currency_name',
                        'tax', 'fee', 'markup'):
                    self.assertNotIn(forbidden, rate_columns)
                    self.assertNotIn(forbidden, event_columns)

            reopened = rates.PilotCurrencyRateRegistry(
                path, now=FakeClock([T0]))
            self.addCleanup(reopened.close)
            self.assertEqual(reopened.get_rate(TENANT_A, first['rate_id']),
                             first)
            self.assertEqual(reopened.get_rate(TENANT_A, second['rate_id']),
                             second)
            self.assertEqual(reopened.get_rate(TENANT_A, third['rate_id']),
                             third)
            self.assertEqual(
                reopened.latest_rate(
                    TENANT_A, base_currency='USD', quote_currency='AUD',
                    at=T0 + timedelta(hours=2)),
                second)
            history = reopened.list_history(TENANT_A)
            self.assertEqual(len(history), 3)
            self.assertEqual([item['action'] for item in history],
                             ['rate_recorded'] * 3)
            self.assertEqual([item['event_id'] for item in history],
                             [1, 2, 3])
            self.assertEqual(history[0]['actor'], rates.REDACTED)
            self.assertEqual(history[0]['source_label'],
                             'Synthetic safe source')
            self.assertEqual(reopened.list_history(
                TENANT_A, base_currency='USD', quote_currency='AUD'),
                history[:2])
            self.assertEqual(reopened.list_history(
                TENANT_A, base_currency='USD', quote_currency='EUR'),
                history[2:])
            self.assertEqual(reopened.list_history(
                TENANT_A, rate_id=second['rate_id']), [history[1]])
            self.assertEqual(reopened.list_history(
                TENANT_A, action='rate_recorded'), history)
            self.assertEqual(reopened.list_history(
                TENANT_A, limit=1, offset=1), [history[1]])
            self.assertEqual(reopened.list_history(
                TENANT_A, offset=100), [])
            self.assertEqual(reopened.list_audit(TENANT_A), history)
            self.assertEqual(reopened.rate_history(TENANT_A), history)
            self.assertEqual(reopened.list_rate_history(TENANT_A), history)
            self.assertEqual(reopened.list_rates(
                TENANT_A, base_currency='USD', quote_currency='AUD'),
                [second, first])
            self.assertEqual(reopened.list_rates(
                TENANT_A, base_currency='USD', quote_currency='EUR'),
                [third])
            self.assertEqual(reopened.list_rates(
                TENANT_A, limit=1, offset=2), [first])
            self.assertEqual(reopened.list_rates(
                TENANT_A, offset=100), [])
            self.assertNotIn(SECRET_MARKER, json.dumps(
                [first, second, third, history], sort_keys=True, default=str))

            tamper = [
                ('UPDATE pilot_currency_rates SET rate=? WHERE tenant_id=?',
                 ('9.99', TENANT_A)),
                ('DELETE FROM pilot_currency_rates WHERE tenant_id=?',
                 (TENANT_A,)),
                ('UPDATE pilot_currency_rate_events SET actor=? WHERE tenant_id=?',
                 ('tamper', TENANT_A)),
                ('DELETE FROM pilot_currency_rate_events WHERE tenant_id=?',
                 (TENANT_A,)),
            ]
            with sqlite3.connect(path) as db:
                for sql, params in tamper:
                    with self.assertRaises(sqlite3.DatabaseError):
                        db.execute(sql, params)
                db.rollback()
                self.assertEqual(db.execute(
                    'SELECT COUNT(*) FROM pilot_currency_rates '
                    'WHERE tenant_id=?', (TENANT_A,)).fetchone()[0], 3)
                self.assertEqual(db.execute(
                    'SELECT COUNT(*) FROM pilot_currency_rate_events '
                    'WHERE tenant_id=?', (TENANT_A,)).fetchone()[0], 3)
                self.assertEqual(db.execute(
                    'SELECT rate FROM pilot_currency_rates '
                    'WHERE tenant_id=? AND rate_id=?',
                    (TENANT_A, first['rate_id'])).fetchone()[0], '1.1')
            self.assertEqual(reopened.get_rate(TENANT_A, first['rate_id']),
                             first)
            self.assertEqual(reopened.list_history(TENANT_A), history)


class TenantIsolationTests(CurrencyRateBase):
    def test_strict_tenant_isolation_same_ids_pairs_and_conversions(self):
        ids = DeterministicIds([FIXED_ID_A, FIXED_ID_A])
        store = self.make_store(now=FakeClock([T0]), id_generator=ids)
        a_rate = store.record_rate(
            TENANT_A, 'USD', 'AUD', '1.25', effective_at=T0)
        b_rate = store.record_rate(
            TENANT_B, 'USD', 'AUD', '9.99', effective_at=T0)
        self.assertEqual(a_rate['rate_id'], FIXED_ID_A)
        self.assertEqual(b_rate['rate_id'], FIXED_ID_A)
        self.assertEqual(
            (a_rate['tenant_id'], b_rate['tenant_id']),
            (TENANT_A, TENANT_B))
        self.assertEqual(store.get_rate(TENANT_A, FIXED_ID_A), a_rate)
        self.assertEqual(store.get_rate(TENANT_B, FIXED_ID_A), b_rate)
        self.assertEqual(store.list_rates(TENANT_A), [a_rate])
        self.assertEqual(store.list_rates(TENANT_B), [b_rate])
        self.assertEqual(
            store.latest_rate(
                TENANT_A, base_currency='USD', quote_currency='AUD',
                at=T0)['rate'], '1.25')
        self.assertEqual(
            store.latest_rate(
                TENANT_B, base_currency='USD', quote_currency='AUD',
                at=T0)['rate'], '9.99')
        self.assertEqual(
            store.convert(
                TENANT_A, amount='10', from_currency='USD',
                to_currency='AUD', at=T0)['converted_amount'],
            '12.500000')
        self.assertEqual(
            store.convert(
                TENANT_B, amount='10', from_currency='USD',
                to_currency='AUD', at=T0)['converted_amount'],
            '99.900000')
        self.assertEqual(len(store.list_history(TENANT_A)), 1)
        self.assertEqual(len(store.list_history(TENANT_B)), 1)
        self.assertIsNone(store.get_rate(TENANT_A, FIXED_ID_B))
        self.assertIsNone(store.latest_rate(
            TENANT_A, base_currency='AUD', quote_currency='USD', at=T0))
        self.assert_safe_error(
            lambda: store.convert(
                TENANT_A, amount='1', from_currency='AUD',
                to_currency='USD', at=T0),
            rates.CurrencyRateNotFoundError, status=404)
        self.assertEqual(store.list_rates('ten_a379_unknown'), [])
        self.assertEqual(store.list_history('ten_a379_unknown'), [])
        self.assertIsNone(store.latest_rate(
            'ten_a379_unknown', base_currency='USD', quote_currency='AUD',
            at=T0))

        # Adding another B record never affects A's conversion/lookup.
        b_second = store.record_rate(
            TENANT_B, 'USD', 'AUD', '10.0',
            effective_at=T0 + timedelta(hours=1))
        self.assertNotEqual(b_second['rate_id'], FIXED_ID_A)
        self.assertEqual(
            store.latest_rate(
                TENANT_A, base_currency='USD', quote_currency='AUD',
                at=T0 + timedelta(hours=2)), a_rate)
        self.assertEqual(
            store.convert(
                TENANT_A, amount='10', from_currency='USD',
                to_currency='AUD', at=T0 + timedelta(hours=2))
            ['converted_amount'], '12.500000')
        self.assertEqual(
            store.convert(
                TENANT_B, amount='10', from_currency='USD',
                to_currency='AUD', at=T0 + timedelta(hours=2))
            ['converted_amount'], '100.000000')
        self.assertEqual(len(store.list_history(TENANT_A)), 1)
        self.assertEqual(len(store.list_history(TENANT_B)), 2)


class ClockQuotaGeneratorStorageTests(CurrencyRateBase):
    def test_clock_forms_explicit_at_quota_generator_and_closed_store(self):
        for clock_value, label in (
                (T0, 'datetime'),
                (T0.timestamp(), 'epoch'),
                ('2026-12-21T00:00:00Z', 'iso')):
            store = rates.PilotCurrencyRateRegistry(
                ':memory:', now=FakeClock([clock_value]),
                id_generator=DeterministicIds())
            self.addCleanup(store.close)
            record = store.record_rate(
                TENANT_A, 'USD', 'AUD', '1.25')
            self.assertEqual(record['recorded_at'], iso(T0), label)
            self.assertEqual(record['effective_at'], iso(T0), label)
            self.assertEqual(store.list_history(TENANT_A)[0]['at'], iso(T0))
            self.assertEqual(
                store.latest_rate(
                    TENANT_A, base_currency='USD', quote_currency='AUD')
                ['rate_id'], record['rate_id'])
            self.assertEqual(
                store.convert(
                    TENANT_A, amount='2', from_currency='USD',
                    to_currency='AUD')['converted_amount'], '2.500000')

        explicit_tz = timezone(timedelta(hours=8))
        explicit = datetime(2026, 12, 21, 8, 0, 0, tzinfo=explicit_tz)
        for at_value in (explicit, explicit.isoformat(), explicit.timestamp()):
            store = self.make_store(now=lambda: (_ for _ in ()).throw(
                RuntimeError('clock must not be used with explicit at')))
            record = store.record_rate(
                TENANT_A, 'USD', 'AUD', '1.25', at=at_value)
            self.assertEqual(record['recorded_at'], iso(T0))
            self.assertEqual(record['effective_at'], iso(T0))
            self.assertEqual(
                store.latest_rate(
                    TENANT_A, base_currency='USD', quote_currency='AUD',
                    at=at_value)['rate_id'], record['rate_id'])
            self.assertEqual(
                store.convert(
                    TENANT_A, amount='2', from_currency='USD',
                    to_currency='AUD', at=at_value)['converted_amount'],
                '2.500000')
        # Explicit effective_at with explicit at separates the timestamps.
        explicit_store = self.make_store()
        future = explicit_store.record_rate(
            TENANT_A, 'USD', 'AUD', '1.5',
            effective_at=T0 + timedelta(hours=1), at=T0)
        self.assertEqual(future['recorded_at'], iso(T0))
        self.assertEqual(future['effective_at'], iso(T0 + timedelta(hours=1)))

        bad_clock_values = (None, True, 'not-a-time', math.nan, math.inf,
                            T0.replace(tzinfo=None))
        for bad_value in bad_clock_values:
            store = rates.PilotCurrencyRateRegistry(
                ':memory:', now=FakeClock([bad_value]))
            self.addCleanup(store.close)
            self.assert_safe_error(
                lambda s=store: s.record_rate(
                    TENANT_A, 'USD', 'AUD', '1.25'),
                rates.CurrencyRateValidationError, status=422)
            record = store.record_rate(
                TENANT_A, 'USD', 'AUD', '1.25', at=T0)
            self.assertEqual(record['recorded_at'], iso(T0))
            self.assert_safe_error(
                lambda s=store: s.latest_rate(
                    TENANT_A, base_currency='USD', quote_currency='AUD'),
                rates.CurrencyRateValidationError, status=422)
            self.assert_safe_error(
                lambda s=store: s.convert(
                    TENANT_A, amount='1', from_currency='USD',
                    to_currency='AUD'),
                rates.CurrencyRateValidationError, status=422)
        raising_store = rates.PilotCurrencyRateRegistry(
            ':memory:', now=lambda: (_ for _ in ()).throw(RuntimeError('bad')))
        self.addCleanup(raising_store.close)
        self.assert_safe_error(
            lambda: raising_store.record_rate(
                TENANT_A, 'USD', 'AUD', '1.25'),
            rates.CurrencyRateValidationError, status=422)

        # Per-tenant rate cap is transactional and independent per tenant.
        limited = self.make_store(
            now=FakeClock([T0]), id_generator=DeterministicIds(),
            max_rates_per_tenant=2)
        first = limited.record_rate(
            TENANT_A, 'USD', 'AUD', '1.10', effective_at=T0)
        second = limited.record_rate(
            TENANT_A, 'USD', 'AUD', '1.20',
            effective_at=T0 + timedelta(hours=1))
        events_before = limited.list_history(TENANT_A)
        self.assert_safe_error(
            lambda: limited.record_rate(
                TENANT_A, 'USD', 'AUD', '1.30',
                effective_at=T0 + timedelta(hours=2)),
            rates.CurrencyRateLimitError, status=409)
        self.assertEqual(len(limited.list_rates(TENANT_A)), 2)
        self.assertEqual(limited.list_history(TENANT_A), events_before)
        self.assertEqual(
            (limited.get_rate(TENANT_A, first['rate_id']),
             limited.get_rate(TENANT_A, second['rate_id'])),
            (first, second))
        b_first = limited.record_rate(
            TENANT_B, 'USD', 'AUD', '9.99', effective_at=T0)
        self.assertEqual((b_first['tenant_id'], b_first['rate']),
                         (TENANT_B, '9.99'))

        bad_gen = self.make_store(
            now=FakeClock([T0]),
            id_generator=lambda prefix: (_ for _ in ()).throw(RuntimeError('x')))
        self.assert_safe_error(
            lambda: bad_gen.record_rate(
                TENANT_A, 'USD', 'AUD', '1.25'),
            rates.CurrencyRateValidationError, status=422)
        self.assertEqual(bad_gen.list_rates(TENANT_A), [])
        wrong_prefix = self.make_store(
            now=FakeClock([T0]),
            id_generator=lambda prefix: 'wrong_' + 'b' * 24)
        self.assert_safe_error(
            lambda: wrong_prefix.record_rate(
                TENANT_A, 'USD', 'AUD', '1.25'),
            rates.CurrencyRateValidationError, status=422)
        collision = self.make_store(
            now=FakeClock([T0]),
            id_generator=DeterministicIds([FIXED_ID_A, FIXED_ID_A, FIXED_ID_B]))
        first_collision = collision.record_rate(
            TENANT_A, 'USD', 'AUD', '1.25', effective_at=T0)
        self.assertEqual(first_collision['rate_id'], FIXED_ID_A)
        second_collision = collision.record_rate(
            TENANT_A, 'USD', 'AUD', '1.30',
            effective_at=T0 + timedelta(hours=1))
        self.assertEqual(second_collision['rate_id'], FIXED_ID_B)
        always_duplicate = self.make_store(
            now=FakeClock([T0]), id_generator=lambda prefix: FIXED_ID_A)
        self.assertEqual(always_duplicate.record_rate(
            TENANT_A, 'USD', 'AUD', '1.25')['rate_id'], FIXED_ID_A)
        self.assert_safe_error(
            lambda: always_duplicate.record_rate(
                TENANT_A, 'USD', 'AUD', '1.30'),
            rates.CurrencyRateStorageError, status=503)
        self.assertEqual(len(always_duplicate.list_rates(TENANT_A)), 1)

        closed = self.make_store(now=FakeClock([T0]))
        closed.close()
        closed.close()
        for operation in (
                lambda: closed.record_rate(TENANT_A, 'USD', 'AUD', '1.25'),
                lambda: closed.get_rate(TENANT_A, FIXED_ID_A),
                lambda: closed.list_rates(TENANT_A),
                lambda: closed.latest_rate(
                    TENANT_A, base_currency='USD', quote_currency='AUD',
                    at=T0),
                lambda: closed.convert(
                    TENANT_A, amount='1', from_currency='USD',
                    to_currency='AUD', at=T0),
                lambda: closed.list_history(TENANT_A)):
            self.assert_safe_error(operation,
                                   rates.CurrencyRateStorageError, status=503)
        self.assertEqual(closed.validate_currency_code('USD'), 'USD')
        self.assertEqual(limited.list_history(TENANT_A), events_before)


class AstAndCommercialSafetyTests(CurrencyRateBase):
    def test_stdlib_only_no_network_and_no_live_feed_claims(self):
        source = Path(rates.__file__).read_text(encoding='utf-8')
        tree = ast.parse(source)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split('.')[0]
                                for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split('.')[0])
        self.assertLessEqual(imported, {
            '__future__', 'datetime', 'decimal', 'math', 'os', 'pathlib',
            're', 'secrets', 'sqlite3', 'threading', 'time', 'tenant_auth'})
        for forbidden in ('urllib', 'requests', 'socket', 'httpx', 'aiohttp',
                          'forex', 'yfinance', 'http'):
            self.assertNotIn(forbidden, source)
        self.assertEqual(rates.RATE_SOURCE, 'caller_supplied_synthetic')
        self.assertEqual(rates.DEFAULT_SOURCE_LABEL,
                         'caller-supplied-synthetic')
        self.assertEqual(rates.CONVERSION_DECIMAL_PLACES, 6)
        self.assertEqual(rates.CONVERSION_ROUNDING, 'ROUND_HALF_UP')
        self.assertEqual(rates.convert_amount('10', '1.25'), '12.500000')
        self.assertIs(rates.RATE_SOURCE == 'caller_supplied_synthetic', True)


if __name__ == '__main__':
    unittest.main()
