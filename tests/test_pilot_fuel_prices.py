"""A372 deterministic synthetic tests for tenant fuel price registry backend.

Temp SQLite/in-memory fixtures and injected clocks only; no real customer data,
secrets, network, market-price feeds, provider, deployment, email or external
calls. Proves caller-supplied integer-minor unit prices per litre, effective
intervals, overlap/supersede rules, price-as-at lookup, strict tenant isolation,
audit-ready append-only history, private storage/triggers and secret-free errors.
"""
import ast
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import sqlite3
import tempfile
import unittest

from corridor_lifeline import pilot_fuel_prices as prices

T0 = datetime(2026, 12, 21, 0, 0, 0, tzinfo=timezone.utc)
TENANT_A = 'ten_a372_alpha'
TENANT_B = 'ten_a372_beta'
SECRET_MARKER = 'SYNTHETIC-A372-SECRET-MARKER-5e77'
SECRET_ASSIGNMENT = 'token=' + SECRET_MARKER
DEFAULT_GRADE = prices.EXAMPLE_FUEL_GRADE_ALLOWLIST[0]
FIXED_ID_A = 'fpr_' + 'a' * 24
FIXED_ID_B = 'fpr_' + 'b' * 24
PRICE_KEYS = {
    'tenant_id', 'price_id', 'site_label', 'supplier_label', 'fuel_grade',
    'price_minor_per_litre', 'effective_from', 'effective_to', 'status',
    'is_active', 'is_superseded', 'revision', 'supersedes', 'superseded_by',
    'superseded_at', 'superseded_by_actor', 'created_by', 'created_at',
    'fuel_grade_allowlist_example_only', 'fuel_grade_allowlist_label',
    'fuel_grade_allowlist_notice', 'price_source', 'market_data_fetched',
    'external_calls',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'price_id', 'site_label', 'supplier_label',
    'fuel_grade', 'action', 'actor', 'at', 'detail',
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


def valid_args(**overrides):
    value = {
        'site_label': '  Synthetic Site Alpha  ',
        'supplier_label': '  Synthetic Supplier One  ',
        'fuel_grade': DEFAULT_GRADE,
        'price_minor_per_litre': 1234,
        'effective_from': T0,
        'effective_to': T0 + timedelta(hours=1),
        'actor': '  synthetic-planner  ',
    }
    value.update(overrides)
    return value


class FuelPriceBase(unittest.TestCase):
    def make_store(self, **kwargs):
        kwargs.setdefault('now', FakeClock([T0]))
        store = prices.PilotFuelPriceRegistry(':memory:', **kwargs)
        self.addCleanup(store.close)
        return store

    def assert_safe_error(self, operation, error_type=prices.FuelPriceError,
                          *, status=None):
        with self.assertRaises(error_type) as caught:
            operation()
        error = caught.exception
        if status is not None:
            self.assertEqual(error.status, status)
        self.assertNotIn(SECRET_MARKER, str(error))
        self.assertNotIn(SECRET_ASSIGNMENT, str(error))
        return error


class ConstructorStorageAliasesAndCustomAllowlistTests(FuelPriceBase):
    def test_constants_constructor_private_storage_context_aliases_and_allowlist(self):
        self.assertEqual(prices.PRICE_ID_PREFIX, 'fpr_')
        self.assertEqual(prices.PRICE_STATUSES, ('active', 'superseded'))
        self.assertEqual(prices.EVENT_ACTIONS, ('created', 'superseded'))
        self.assertEqual(
            prices.EXAMPLE_FUEL_GRADE_ALLOWLIST,
            ('example-grade-alpha', 'example-grade-beta', 'example-grade-gamma'))
        self.assertEqual(prices.PRICE_SOURCE, 'caller_supplied_synthetic')
        self.assertEqual(prices.DEFAULT_MAX_PRICES_PER_TENANT, 1000)
        self.assertEqual(prices.MAX_PRICE_MINOR_PER_LITRE, 1_000_000_000)
        self.assertIs(prices.PilotFuelPriceStore, prices.PilotFuelPriceRegistry)
        self.assertIs(prices.FuelPriceRegistry, prices.PilotFuelPriceRegistry)
        self.assertIs(prices.FuelPriceStore, prices.PilotFuelPriceRegistry)

        clock = FakeClock([T0])
        ids = DeterministicIds()
        store = self.make_store(now=clock, id_generator=ids)
        self.assertEqual(store.allowed_fuel_grades,
                         tuple(sorted(prices.EXAMPLE_FUEL_GRADE_ALLOWLIST)))
        self.assertIs(store.allowlist_is_example, True)
        self.assertEqual(store.allowlist_label, prices.EXAMPLE_ALLOWLIST_LABEL)
        self.assertEqual(store.allowlist_notice, prices.EXAMPLE_ALLOWLIST_NOTICE)
        self.assertEqual(
            store.validate_fuel_grade('  Example-Grade-Alpha  '),
            'example-grade-alpha')
        self.assert_safe_error(
            lambda: store.validate_fuel_grade('diesel'),
            prices.FuelPriceValidationError, status=422)
        self.assert_safe_error(
            lambda: store.validate_fuel_grade(SECRET_ASSIGNMENT),
            prices.FuelPriceSecretError, status=422)

        memory = prices.PilotFuelPriceRegistry(
            ':memory:', now=FakeClock([T0]), id_generator=DeterministicIds())
        self.addCleanup(memory.close)
        with memory as active_memory:
            price = active_memory.create_price(TENANT_A, **valid_args())
            self.assertEqual(price['price_id'], 'fpr_' + '0' * 23 + '1')
            self.assertEqual(price['price_source'], prices.PRICE_SOURCE)
            self.assertIs(price['market_data_fetched'], False)
            self.assertEqual(price['external_calls'], 0)

        # Private disk storage, context manager, reopen and idempotent close.
        with tempfile.TemporaryDirectory() as tmp:
            private_dir = Path(tmp) / 'private-prices'
            path = private_dir / 'fuel-prices.sqlite3'
            with prices.PilotFuelPriceRegistry(
                    path, now=FakeClock([T0]),
                    id_generator=DeterministicIds()) as disk:
                created = disk.create_price(TENANT_A, **valid_args())
                self.assertEqual(created['price_id'], 'fpr_' + '0' * 23 + '1')
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(private_dir.stat().st_mode & 0o777, 0o700)
            reopened = prices.PilotFuelPriceRegistry(
                path, now=FakeClock([T0]))
            self.assertEqual(reopened.get_price(TENANT_A, created['price_id']),
                             created)
            reopened.close()
            reopened.close()
            self.assert_safe_error(
                lambda: reopened.get_price(TENANT_A, created['price_id']),
                prices.FuelPriceStorageError, status=503)
            with sqlite3.connect(path) as db:
                self.assertEqual(
                    db.execute('SELECT COUNT(*) FROM pilot_fuel_prices').fetchone()[0],
                    1)

        # Invalid paths fail with a fixed storage error without following links.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            symlink = root / 'prices-link'
            target = root / 'target'
            target.write_text('synthetic', encoding='utf-8')
            symlink.symlink_to(target)
            blocker = root / 'not-a-directory'
            blocker.write_text('synthetic', encoding='utf-8')
            for bad_path in ('', root, symlink,
                             blocker / 'prices.sqlite3'):
                self.assert_safe_error(
                    lambda value=bad_path: prices.PilotFuelPriceRegistry(
                        value, now=FakeClock([T0])),
                    prices.FuelPriceStorageError, status=503)
            self.assertFalse((blocker / 'prices.sqlite3').exists())

        # Constructor validation.
        for kwargs in (
                {'now': 'not-callable'},
                {'id_generator': 'not-callable'},
                {'max_prices_per_tenant': 0},
                {'max_prices_per_tenant': True},
                {'max_prices_per_tenant': prices.HARD_MAX_PRICES_PER_TENANT + 1},
                {'allowed_fuel_grades': ()},
                {'allowed_fuel_grades': 'example-grade-alpha'},
                {'allowed_fuel_grades': ['example-grade-alpha', 'example-grade-alpha']},
                {'allowed_fuel_grades': ['Example-Grade-Alpha', 'example-grade-alpha']},
                {'allowed_fuel_grades': [123]},
                {'allowed_fuel_grades': ['bad grade']},
                {'allowed_fuel_grades': ['x'] * (prices.MAX_ALLOWLIST_ENTRIES + 1)},
                {'allowed_fuel_grades': ['custom-grade'],
                 'allowlist_label': 'bad\nlabel'},
                {'allowed_fuel_grades': ['custom-grade'],
                 'allowlist_label': prices.EXAMPLE_ALLOWLIST_LABEL},
                {'allowed_fuel_grades': ['custom-grade'],
                 'allowlist_label': SECRET_ASSIGNMENT}):
            self.assert_safe_error(
                lambda values=kwargs: prices.PilotFuelPriceRegistry(
                    ':memory:', **values),
                prices.FuelPriceError)

        custom = self.make_store(
            allowed_fuel_grades=['Custom-Grade-Only'],
            allowlist_label='Synthetic caller grade list')
        self.assertEqual(custom.allowed_fuel_grades, ('custom-grade-only',))
        self.assertIs(custom.allowlist_is_example, False)
        self.assertEqual(custom.allowlist_label, 'Synthetic caller grade list')
        self.assertEqual(custom.allowlist_notice, prices.CUSTOM_ALLOWLIST_NOTICE)
        custom_record = custom.create_price(
            TENANT_A, **valid_args(fuel_grade='CUSTOM-GRADE-ONLY'))
        self.assertEqual(custom_record['fuel_grade'], 'custom-grade-only')
        self.assertIs(custom_record['fuel_grade_allowlist_example_only'], False)
        self.assertEqual(custom_record['fuel_grade_allowlist_label'],
                         'Synthetic caller grade list')


class CreateValidationAndSecretFreeTests(FuelPriceBase):
    def test_create_fields_exact_keys_validation_secret_non_echo_and_redaction(self):
        store = self.make_store(
            now=FakeClock([T0]), id_generator=DeterministicIds())
        created = store.create_price(TENANT_A, **valid_args())
        self.assertEqual(set(created), PRICE_KEYS)
        self.assertEqual(
            (created['tenant_id'], created['price_id'],
             created['site_label'], created['supplier_label'],
             created['fuel_grade'], created['price_minor_per_litre'],
             created['effective_from'], created['effective_to'],
             created['status'], created['is_active'],
             created['is_superseded'], created['revision'],
             created['supersedes'], created['superseded_by'],
             created['superseded_at'], created['superseded_by_actor'],
             created['created_by'], created['created_at'],
             created['fuel_grade_allowlist_example_only'],
             created['fuel_grade_allowlist_label'],
             created['fuel_grade_allowlist_notice'],
             created['price_source'], created['market_data_fetched'],
             created['external_calls']),
            (TENANT_A, 'fpr_' + '0' * 23 + '1', 'Synthetic Site Alpha',
             'Synthetic Supplier One', DEFAULT_GRADE, 1234, iso(T0),
             iso(T0 + timedelta(hours=1)), 'active', True, False, 1, [],
             None, None, None, 'synthetic-planner', iso(T0), True,
             prices.EXAMPLE_ALLOWLIST_LABEL, prices.EXAMPLE_ALLOWLIST_NOTICE,
             prices.PRICE_SOURCE, False, 0))
        self.assertEqual(store.get_price(TENANT_A, created['price_id']),
                         created)
        self.assertEqual(store.list_prices(TENANT_A), [created])
        history = store.list_history(TENANT_A)
        self.assertEqual(len(history), 1)
        event = history[0]
        self.assertEqual(set(event), EVENT_KEYS)
        self.assertEqual(
            (event['event_id'], event['tenant_id'], event['price_id'],
             event['site_label'], event['supplier_label'],
             event['fuel_grade'], event['action'], event['actor'],
             event['at']),
            (1, TENANT_A, created['price_id'], 'Synthetic Site Alpha',
             'Synthetic Supplier One', DEFAULT_GRADE, 'created',
             'synthetic-planner', iso(T0)))
        self.assertEqual(event['detail'], {
            'price_minor_per_litre': 1234,
            'effective_from': iso(T0),
            'effective_to': iso(T0 + timedelta(hours=1)),
            'status': 'active', 'revision': 1, 'supersedes': [],
            'price_source': prices.PRICE_SOURCE,
            'market_data_fetched': False, 'external_calls': 0,
        })

        # Secret-like actor text is redacted in record/event and safe reason
        # is only structural history detail; raw marker never appears.
        second = store.create_price(
            TENANT_A, **valid_args(
                site_label='Synthetic Site Beta',
                actor=SECRET_ASSIGNMENT,
                reason='Synthetic safe replacement note'))
        self.assertEqual(second['created_by'], prices.REDACTED)
        second_event = store.list_history(
            TENANT_A, price_id=second['price_id'])[0]
        self.assertEqual(second_event['actor'], prices.REDACTED)
        self.assertEqual(
            second_event['detail']['reason'], 'Synthetic safe replacement note')
        dumped = json.dumps([created, second, store.list_history(TENANT_A)],
                            sort_keys=True)
        self.assertNotIn(SECRET_MARKER, dumped)
        self.assertNotIn(SECRET_ASSIGNMENT, dumped)

        before_count = len(store.list_prices(TENANT_A))
        before_events = len(store.list_history(TENANT_A))
        base = valid_args()
        bad_cases = [
            ('tenant_id', ''),
            ('tenant_id', ' ten'),
            ('tenant_id', 'ten a'),
            ('tenant_id', 'ten\nname'),
            ('tenant_id', 123),
            ('tenant_id', None),
            ('tenant_id', 'x' * 201),
            ('tenant_id', SECRET_ASSIGNMENT),
            ('site_label', None),
            ('site_label', 123),
            ('site_label', ''),
            ('site_label', '   '),
            ('site_label', 'bad\nname'),
            ('site_label', 'bad\x00name'),
            ('site_label', 'x' * (prices.MAX_SITE_LABEL_CHARS + 1)),
            ('site_label', SECRET_ASSIGNMENT),
            ('site_label', '\ud800'),
            ('supplier_label', None),
            ('supplier_label', 123),
            ('supplier_label', ''),
            ('supplier_label', '   '),
            ('supplier_label', 'bad\nname'),
            ('supplier_label', 'x' * (prices.MAX_SUPPLIER_LABEL_CHARS + 1)),
            ('supplier_label', SECRET_ASSIGNMENT),
            ('fuel_grade', None),
            ('fuel_grade', 123),
            ('fuel_grade', ''),
            ('fuel_grade', 'bad grade'),
            ('fuel_grade', 'diesel'),
            ('fuel_grade', 'x' * 65),
            ('fuel_grade', SECRET_ASSIGNMENT),
            ('price_minor_per_litre', None),
            ('price_minor_per_litre', True),
            ('price_minor_per_litre', False),
            ('price_minor_per_litre', 100.0),
            ('price_minor_per_litre', '100'),
            ('price_minor_per_litre', -1),
            ('price_minor_per_litre', prices.MAX_PRICE_MINOR_PER_LITRE + 1),
            ('price_minor_per_litre', math.nan),
            ('price_minor_per_litre', math.inf),
            ('effective_from', None),
            ('effective_from', T0.replace(tzinfo=None)),
            ('effective_from', '2026-12-21T00:00:00'),
            ('effective_from', 'not-a-time'),
            ('effective_from', True),
            ('effective_from', math.nan),
            ('effective_to', None),
            ('effective_to', T0.replace(tzinfo=None)),
            ('effective_to', True),
            ('effective_to', T0),
            ('effective_to', T0 - timedelta(seconds=1)),
            ('supersede', 1),
            ('supersede', 'true'),
            ('supersede', None),
            ('actor', 123),
            ('actor', ''),
            ('actor', '   '),
            ('actor', 'bad\nactor'),
            ('actor', 'a' * (prices.MAX_ACTOR_CHARS + 1)),
            ('reason', 123),
            ('reason', 'bad\nreason'),
            ('reason', 'r' * (prices.MAX_REASON_CHARS + 1)),
            ('reason', SECRET_ASSIGNMENT),
        ]
        for key, value in bad_cases:
            args = dict(base)
            if key == 'tenant_id':
                tenant = value
            else:
                tenant = TENANT_A
                args[key] = value
            self.assert_safe_error(
                lambda t=tenant, kwargs=args: store.create_price(t, **kwargs),
                prices.FuelPriceError, status=422)
        for extra in (
                {'currency': 'AUD'}, {'market_price': 999},
                {'customer': 'synthetic-customer'},
                {'price_currency': 'USD'},
                {'contact': SECRET_ASSIGNMENT}):
            self.assert_safe_error(
                lambda values=extra: store.create_price(TENANT_A, **base, **values),
                prices.FuelPriceError, status=422)
        self.assertEqual(len(store.list_prices(TENANT_A)), before_count)
        self.assertEqual(len(store.list_history(TENANT_A)), before_events)

        # Filter/query/list/history/price-as-at/supersede validation.
        for kwargs in (
                {'limit': 0}, {'limit': prices.MAX_LIST_LIMIT + 1},
                {'limit': True}, {'limit': '1'}, {'offset': -1},
                {'offset': prices.MAX_LIST_OFFSET + 1}, {'offset': True},
                {'status': 'deleted'}, {'status': 1},
                {'site_label': SECRET_ASSIGNMENT},
                {'supplier_label': 'bad\nlabel'},
                {'fuel_grade': 'not-allowed'}):
            self.assert_safe_error(
                lambda values=kwargs: store.list_prices(TENANT_A, **values),
                prices.FuelPriceError)
        for kwargs in (
                {'limit': 0}, {'offset': -1}, {'price_id': 'bad-id'},
                {'price_id': SECRET_ASSIGNMENT}, {'action': 'updated'}):
            self.assert_safe_error(
                lambda values=kwargs: store.list_history(TENANT_A, **values),
                prices.FuelPriceError)
        for price_id in ('', 'fpr_123', 'FPR_' + 'a' * 24,
                         'fpr_' + 'g' * 24, None, 123, SECRET_ASSIGNMENT):
            self.assert_safe_error(
                lambda value=price_id: store.get_price(TENANT_A, value),
                prices.FuelPriceError)
        for kwargs in (
                {'site_label': 'Synthetic Site Alpha',
                 'supplier_label': 'Synthetic Supplier One',
                 'fuel_grade': DEFAULT_GRADE, 'at': 'naive-time'},
                {'site_label': SECRET_ASSIGNMENT,
                 'supplier_label': 'Synthetic Supplier One',
                 'fuel_grade': DEFAULT_GRADE},
                {'site_label': 'Synthetic Site Alpha',
                 'supplier_label': 'Synthetic Supplier One',
                 'fuel_grade': 'not-allowed'}):
            self.assert_safe_error(
                lambda values=kwargs: store.price_as_at(TENANT_A, **values),
                prices.FuelPriceError)
        self.assert_safe_error(
            lambda: store.create_price(TENANT_B, **valid_args(price_minor_per_litre=-1)),
            prices.FuelPriceError)

        # Importable sources are stdlib-only and never perform network or
        # market-feed calls (no requests/urllib/socket/http client imports).
        source = Path(prices.__file__).read_text(encoding='utf-8')
        tree = ast.parse(source)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split('.')[0]
                                for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split('.')[0])
        self.assertLessEqual(imported, {
            '__future__', 'datetime', 'json', 'math', 'os', 'pathlib', 're',
            'secrets', 'sqlite3', 'threading', 'time', 'unicodedata',
            'tenant_auth'})
        self.assertNotIn('urllib', source)
        self.assertNotIn('requests', source)
        self.assertNotIn('socket', source)


class OverlapAndSupersedeTests(FuelPriceBase):
    def test_overlap_half_open_touching_multiple_supersede_and_atomic_rollback(self):
        store = self.make_store(
            now=FakeClock([T0]), id_generator=DeterministicIds())
        p1 = store.create_price(TENANT_A, **valid_args())
        p2 = store.create_price(TENANT_A, **valid_args(
            site_label='synthetic site alpha',
            supplier_label='SYNTHETIC SUPPLIER ONE',
            price_minor_per_litre=200,
            effective_from=T0 + timedelta(hours=1),
            effective_to=T0 + timedelta(hours=2)))
        self.assertEqual(p2['status'], 'active')
        p3 = store.create_price(TENANT_A, **valid_args(
            supplier_label='Synthetic Supplier Two', price_minor_per_litre=300))
        p4 = store.create_price(TENANT_A, **valid_args(
            site_label='Synthetic Site Gamma', price_minor_per_litre=400))
        p5 = store.create_price(TENANT_A, **valid_args(
            fuel_grade=prices.EXAMPLE_FUEL_GRADE_ALLOWLIST[1],
            price_minor_per_litre=500))
        self.assertTrue({p1['price_id'], p2['price_id'], p3['price_id'],
                         p4['price_id'], p5['price_id']} <= {
            item['price_id'] for item in store.list_prices(TENANT_A)})
        self.assertEqual(len(store.list_history(TENANT_A)), 5)

        for overlap in (
                (T0 + timedelta(minutes=30), T0 + timedelta(minutes=40)),
                (T0 - timedelta(minutes=30), T0 + timedelta(minutes=1)),
                (T0, T0 + timedelta(hours=1))):
            self.assert_safe_error(
                lambda start=overlap[0], end=overlap[1]: store.create_price(
                    TENANT_A, **valid_args(
                        effective_from=start, effective_to=end,
                        price_minor_per_litre=900)),
                prices.FuelPriceOverlapError, status=409)
        self.assertEqual(len(store.list_prices(TENANT_A)), 5)
        self.assertEqual(len(store.list_history(TENANT_A)), 5)

        # Explicit supersede replaces all active same-scope overlapping records
        # atomically (P1 [00:00,01:00) and P2 [01:00,02:00)).
        replacement = store.create_price(
            TENANT_A, **valid_args(
                price_minor_per_litre=150,
                effective_from=T0 + timedelta(minutes=30),
                effective_to=T0 + timedelta(hours=1, minutes=30),
                supersede=True, reason='Synthetic supersede'))
        self.assertEqual(replacement['status'], 'active')
        self.assertEqual(replacement['supersedes'],
                         sorted([p1['price_id'], p2['price_id']]))
        self.assertEqual(replacement['revision'], 1)
        old1 = store.get_price(TENANT_A, p1['price_id'])
        old2 = store.get_price(TENANT_A, p2['price_id'])
        for old in (old1, old2):
            self.assertEqual(
                (old['status'], old['is_active'], old['is_superseded'],
                 old['revision'], old['superseded_by'],
                 old['superseded_at'], old['superseded_by_actor']),
                ('superseded', False, True, 2, replacement['price_id'],
                 iso(T0), 'synthetic-planner'))
        self.assertEqual(old1['price_minor_per_litre'],
                         p1['price_minor_per_litre'])
        self.assertEqual(old2['effective_to'], p2['effective_to'])
        for unchanged in (p3, p4, p5):
            self.assertEqual(
                store.get_price(TENANT_A, unchanged['price_id']), unchanged)
        superseded_events = store.list_history(
            TENANT_A, action='superseded')
        self.assertEqual(len(superseded_events), 2)
        self.assertEqual(
            [event['price_id'] for event in superseded_events],
            replacement['supersedes'])
        self.assertEqual(
            superseded_events[0]['detail']['superseded_by'],
            replacement['price_id'])
        self.assertEqual(superseded_events[0]['detail']['reason'],
                         'Synthetic supersede')

        # Superseded records do not block a new non-overlapping active price.
        after = store.create_price(
            TENANT_A, **valid_args(
                price_minor_per_litre=175,
                effective_from=T0 + timedelta(minutes=5),
                effective_to=T0 + timedelta(minutes=10)))
        self.assertEqual(after['status'], 'active')
        self.assertEqual(after['supersedes'], [])
        self.assertEqual(
            store.price_as_at(
                TENANT_A, site_label='Synthetic Site Alpha',
                supplier_label='Synthetic Supplier One',
                fuel_grade=DEFAULT_GRADE,
                at=T0 + timedelta(minutes=7))['price_id'], after['price_id'])

        # Atomic rollback for invalid replacement/overlap attempts.
        event_count = len(store.list_history(TENANT_A))
        record_count = len(store.list_prices(TENANT_A))
        self.assert_safe_error(
            lambda: store.supersede_price(
                TENANT_A, after['price_id'],
                price_minor_per_litre=180,
                effective_from=T0 + timedelta(minutes=20),
                effective_to=T0 + timedelta(minutes=10)),
            prices.FuelPriceValidationError, status=422)
        self.assertEqual(len(store.list_prices(TENANT_A)), record_count)
        self.assertEqual(len(store.list_history(TENANT_A)), event_count)
        self.assertEqual(store.get_price(TENANT_A, after['price_id']),
                         after)
        self.assert_safe_error(
            lambda: store.create_price(
                TENANT_A, **valid_args(
                    effective_from=T0 + timedelta(minutes=31),
                    effective_to=T0 + timedelta(minutes=32),
                    supersede=False)),
            prices.FuelPriceOverlapError, status=409)
        self.assertEqual(len(store.list_prices(TENANT_A)), record_count)


class PriceAsAtAndClockTests(FuelPriceBase):
    def test_price_as_at_boundaries_cases_supersede_full_record_and_injected_clock(self):
        clock = FakeClock([T0])
        store = self.make_store(now=clock, id_generator=DeterministicIds())
        p1 = store.create_price(TENANT_A, **valid_args(
            price_minor_per_litre=100,
            effective_from=T0, effective_to=T0 + timedelta(hours=1)))
        p2 = store.create_price(TENANT_A, **valid_args(
            price_minor_per_litre=200,
            effective_from=T0 + timedelta(hours=1),
            effective_to=T0 + timedelta(hours=2)))
        p3 = store.create_price(TENANT_A, **valid_args(
            supplier_label='Synthetic Supplier Two',
            price_minor_per_litre=300,
            effective_from=T0, effective_to=T0 + timedelta(hours=2)))
        p4 = store.create_price(TENANT_A, **valid_args(
            fuel_grade=prices.EXAMPLE_FUEL_GRADE_ALLOWLIST[1],
            price_minor_per_litre=400,
            effective_from=T0, effective_to=T0 + timedelta(hours=2)))

        def lookup(moment, *, tenant=TENANT_A, site='Synthetic Site Alpha',
                   supplier='Synthetic Supplier One', grade=DEFAULT_GRADE):
            return store.price_as_at(
                tenant, site_label=site, supplier_label=supplier,
                fuel_grade=grade, at=moment)

        self.assertIsNone(lookup(T0 - timedelta(seconds=1)))
        self.assertEqual(lookup(T0)['price_id'], p1['price_id'])
        self.assertEqual(lookup(T0 + timedelta(minutes=30))['price_id'],
                         p1['price_id'])
        self.assertEqual(
            lookup(T0 + timedelta(minutes=30),
                   site='  synthetic site alpha  ',
                   supplier='SYNTHETIC SUPPLIER ONE',
                   grade=' EXAMPLE-GRADE-ALPHA ')['price_id'],
            p1['price_id'])
        self.assertEqual(lookup(T0 + timedelta(hours=1))['price_id'],
                         p2['price_id'])
        self.assertEqual(lookup(T0 + timedelta(hours=1, minutes=30))['price_id'],
                         p2['price_id'])
        self.assertIsNone(lookup(T0 + timedelta(hours=2)))
        self.assertEqual(
            lookup(T0 + timedelta(minutes=30),
                   supplier='Synthetic Supplier Two')['price_id'],
            p3['price_id'])
        self.assertEqual(
            lookup(T0 + timedelta(minutes=30),
                   grade=prices.EXAMPLE_FUEL_GRADE_ALLOWLIST[1])['price_id'],
            p4['price_id'])
        self.assertIsNone(lookup(T0 + timedelta(minutes=30),
                                 supplier='Missing Supplier'))
        self.assertIsNone(lookup(T0 + timedelta(minutes=30), tenant=TENANT_B))
        self.assertEqual(store.lookup_price_as_at(
            TENANT_A, site_label='Synthetic Site Alpha',
            supplier_label='Synthetic Supplier One', fuel_grade=DEFAULT_GRADE,
            at=T0 + timedelta(minutes=10))['price_id'], p1['price_id'])
        self.assertEqual(store.get_price_as_at(
            TENANT_A, site_label='Synthetic Site Alpha',
            supplier_label='Synthetic Supplier One', fuel_grade=DEFAULT_GRADE,
            at=T0 + timedelta(minutes=10))['price_id'], p1['price_id'])

        # Default clock drives price_as_at when at is omitted.
        clock.values = [T0 + timedelta(minutes=15)]
        self.assertEqual(
            store.price_as_at(
                TENANT_A, site_label='Synthetic Site Alpha',
                supplier_label='Synthetic Supplier One',
                fuel_grade=DEFAULT_GRADE)['price_id'], p1['price_id'])
        self.assertGreaterEqual(clock.calls, 5)

        # Explicit at bypasses an otherwise failing clock.
        store._now = lambda: (_ for _ in ()).throw(RuntimeError('synthetic'))
        self.assertEqual(
            store.price_as_at(
                TENANT_A, site_label='Synthetic Site Alpha',
                supplier_label='Synthetic Supplier One',
                fuel_grade=DEFAULT_GRADE,
                at=T0 + timedelta(hours=1))['price_id'], p2['price_id'])
        self.assert_safe_error(
            lambda: store.price_as_at(
                TENANT_A, site_label='Synthetic Site Alpha',
                supplier_label='Synthetic Supplier One',
                fuel_grade=DEFAULT_GRADE),
            prices.FuelPriceValidationError, status=422)

        # Supersede marks the entire target record inactive for lookup even
        # outside the replacement interval.
        replacement = store.create_price(
            TENANT_A, **valid_args(
                price_minor_per_litre=150,
                effective_from=T0 + timedelta(minutes=15),
                effective_to=T0 + timedelta(minutes=30),
                supersede=True, at=T0))
        self.assertEqual(replacement['supersedes'], [p1['price_id']])
        self.assertEqual(
            store.get_price(TENANT_A, p1['price_id'])['status'], 'superseded')
        self.assertIsNone(lookup(T0 + timedelta(minutes=5)))
        self.assertEqual(
            lookup(T0 + timedelta(minutes=15))['price_id'],
            replacement['price_id'])
        self.assertIsNone(lookup(T0 + timedelta(minutes=45)))
        self.assertEqual(lookup(T0 + timedelta(hours=1))['price_id'],
                         p2['price_id'])


class SupersedePriceMethodTests(FuelPriceBase):
    def test_supersede_price_defaults_overlap_and_state_errors(self):
        store = self.make_store(
            now=FakeClock([T0]), id_generator=DeterministicIds())
        p1 = store.create_price(TENANT_A, **valid_args(
            price_minor_per_litre=100,
            effective_from=T0, effective_to=T0 + timedelta(hours=1)))
        replacement = store.supersede_price(
            TENANT_A, p1['price_id'], price_minor_per_litre=250,
            effective_from=T0 + timedelta(minutes=10),
            effective_to=T0 + timedelta(minutes=50),
            actor='replacer', at=T0 + timedelta(minutes=5),
            reason='Synthetic replacement')
        self.assertEqual(
            (replacement['status'], replacement['price_minor_per_litre'],
             replacement['effective_from'], replacement['effective_to'],
             replacement['supersedes'], replacement['created_by'],
             replacement['created_at']),
            ('active', 250, iso(T0 + timedelta(minutes=10)),
             iso(T0 + timedelta(minutes=50)), [p1['price_id']], 'replacer',
             iso(T0 + timedelta(minutes=5))))
        old = store.get_price(TENANT_A, p1['price_id'])
        self.assertEqual(
            (old['status'], old['superseded_by'], old['superseded_at'],
             old['superseded_by_actor'], old['revision']),
            ('superseded', replacement['price_id'], iso(T0 + timedelta(minutes=5)),
             'replacer', 2))

        # Defaulted price/interval reuse target fields.
        p2 = store.create_price(TENANT_A, **valid_args(
            price_minor_per_litre=300,
            effective_from=T0 + timedelta(hours=2),
            effective_to=T0 + timedelta(hours=3)))
        replaced2 = store.supersede_price(
            TENANT_A, p2['price_id'], price_minor_per_litre=350)
        self.assertEqual(
            (replaced2['price_minor_per_litre'], replaced2['effective_from'],
             replaced2['effective_to'], replaced2['supersedes']),
            (350, p2['effective_from'], p2['effective_to'], [p2['price_id']]))
        self.assertEqual(store.get_price(TENANT_A, p2['price_id'])['status'],
                         'superseded')

        p3 = store.create_price(TENANT_A, **valid_args(
            price_minor_per_litre=400,
            effective_from=T0 + timedelta(hours=4),
            effective_to=T0 + timedelta(hours=5)))
        replaced3 = store.supersede_price(
            TENANT_A, p3['price_id'], actor='actor-two',
            at=T0 + timedelta(hours=4, minutes=30))
        self.assertEqual(
            (replaced3['price_minor_per_litre'], replaced3['effective_from'],
             replaced3['effective_to'], replaced3['supersedes'],
             replaced3['created_by'], replaced3['created_at']),
            (400, p3['effective_from'], p3['effective_to'], [p3['price_id']],
             'actor-two', iso(T0 + timedelta(hours=4, minutes=30))))

        # Replacement interval overlapping additional active same-scope rows
        # supersedes target plus the overlapping active record atomically.
        p4 = store.create_price(TENANT_A, **valid_args(
            price_minor_per_litre=500,
            effective_from=T0 + timedelta(hours=6),
            effective_to=T0 + timedelta(hours=7)))
        p5 = store.create_price(TENANT_A, **valid_args(
            price_minor_per_litre=600,
            effective_from=T0 + timedelta(hours=7),
            effective_to=T0 + timedelta(hours=8)))
        replaced4 = store.supersede_price(
            TENANT_A, p4['price_id'], price_minor_per_litre=550,
            effective_to=T0 + timedelta(hours=7, minutes=30))
        self.assertEqual(replaced4['supersedes'],
                         sorted([p4['price_id'], p5['price_id']]))
        self.assertEqual(replaced4['effective_from'], p4['effective_from'])
        self.assertEqual(replaced4['effective_to'],
                         iso(T0 + timedelta(hours=7, minutes=30)))
        self.assertEqual(store.get_price(TENANT_A, p5['price_id'])['status'],
                         'superseded')

        p6 = store.create_price(TENANT_A, **valid_args(
            price_minor_per_litre=700,
            effective_from=T0 + timedelta(hours=9),
            effective_to=T0 + timedelta(hours=10)))
        self.assertEqual(p6['status'], 'active')
        # State, not-found, validation and isolation errors write nothing.
        events_before = store.list_history(TENANT_A)
        records_before = store.list_prices(TENANT_A)
        self.assert_safe_error(
            lambda: store.supersede_price(
                TENANT_A, p2['price_id'], price_minor_per_litre=999),
            prices.FuelPriceStateError, status=409)
        self.assert_safe_error(
            lambda: store.supersede_price(
                TENANT_A, 'fpr_' + 'f' * 24, price_minor_per_litre=999),
            prices.FuelPriceNotFoundError, status=404)
        self.assert_safe_error(
            lambda: store.supersede_price(
                TENANT_B, p1['price_id'], price_minor_per_litre=999),
            prices.FuelPriceNotFoundError, status=404)
        self.assert_safe_error(
            lambda: store.supersede_price(
                TENANT_A, p1['price_id'], price_minor_per_litre=999),
            prices.FuelPriceStateError, status=409)
        self.assert_safe_error(
            lambda: store.supersede_price(
                TENANT_A, p6['price_id'], price_minor_per_litre=-1),
            prices.FuelPriceValidationError, status=422)
        self.assert_safe_error(
            lambda: store.supersede_price(
                TENANT_A, p6['price_id'],
                effective_from=T0 + timedelta(hours=10),
                effective_to=T0 + timedelta(hours=9)),
            prices.FuelPriceValidationError, status=422)
        self.assert_safe_error(
            lambda: store.supersede_price(
                TENANT_A, p6['price_id'], currency='AUD'),
            prices.FuelPriceValidationError, status=422)
        self.assert_safe_error(
            lambda: store.supersede_price(
                TENANT_A, 'bad-price-id', price_minor_per_litre=1),
            prices.FuelPriceValidationError, status=422)
        self.assert_safe_error(
            lambda: store.supersede_price(
                TENANT_A, p6['price_id'], reason=SECRET_ASSIGNMENT),
            prices.FuelPriceSecretError, status=422)
        self.assertEqual(store.list_prices(TENANT_A), records_before)
        self.assertEqual(store.list_history(TENANT_A), events_before)
        self.assertEqual(store.get_price(TENANT_A, p6['price_id']), p6)


class TenantIsolationTests(FuelPriceBase):
    def test_strict_tenant_isolation_same_ids_labels_and_foreign_missing(self):
        ids = DeterministicIds([FIXED_ID_A, FIXED_ID_A])
        store = self.make_store(now=FakeClock([T0]), id_generator=ids)
        a_price = store.create_price(TENANT_A, **valid_args(
            price_minor_per_litre=100))
        b_price = store.create_price(TENANT_B, **valid_args(
            price_minor_per_litre=900))
        self.assertEqual(a_price['price_id'], FIXED_ID_A)
        self.assertEqual(b_price['price_id'], FIXED_ID_A)
        self.assertEqual(
            (a_price['tenant_id'], b_price['tenant_id']),
            (TENANT_A, TENANT_B))
        self.assertEqual(store.get_price(TENANT_A, FIXED_ID_A), a_price)
        self.assertEqual(store.get_price(TENANT_B, FIXED_ID_A), b_price)
        self.assertEqual(store.list_prices(TENANT_A), [a_price])
        self.assertEqual(store.list_prices(TENANT_B), [b_price])
        self.assertEqual(
            store.price_as_at(
                TENANT_A, site_label='Synthetic Site Alpha',
                supplier_label='Synthetic Supplier One',
                fuel_grade=DEFAULT_GRADE, at=T0)['price_minor_per_litre'],
            100)
        self.assertEqual(
            store.price_as_at(
                TENANT_B, site_label='Synthetic Site Alpha',
                supplier_label='Synthetic Supplier One',
                fuel_grade=DEFAULT_GRADE, at=T0)['price_minor_per_litre'],
            900)
        self.assertEqual(
            len(store.list_history(TENANT_A)), 1)
        self.assertEqual(
            len(store.list_history(TENANT_B)), 1)

        # Superseding B's same-id record leaves A's record untouched.
        b_replacement = store.supersede_price(
            TENANT_B, FIXED_ID_A, price_minor_per_litre=950)
        self.assertNotEqual(b_replacement['price_id'], FIXED_ID_A)
        self.assertEqual(store.get_price(TENANT_A, FIXED_ID_A), a_price)
        self.assertEqual(store.get_price(TENANT_B, FIXED_ID_A)['status'],
                         'superseded')
        self.assertEqual(
            store.price_as_at(
                TENANT_A, site_label='Synthetic Site Alpha',
                supplier_label='Synthetic Supplier One',
                fuel_grade=DEFAULT_GRADE, at=T0)['price_minor_per_litre'],
            100)
        self.assertEqual(
            store.price_as_at(
                TENANT_B, site_label='Synthetic Site Alpha',
                supplier_label='Synthetic Supplier One',
                fuel_grade=DEFAULT_GRADE, at=T0)['price_minor_per_litre'],
            950)
        a_history = store.list_history(TENANT_A)
        b_history = store.list_history(TENANT_B)
        self.assertEqual(len(a_history), 1)
        self.assertEqual(
            (a_history[0]['tenant_id'], a_history[0]['price_id'],
             a_history[0]['action']),
            (TENANT_A, FIXED_ID_A, 'created'))
        self.assertEqual(len(b_history), 3)
        self.assertEqual([row['action'] for row in b_history],
                         ['created', 'superseded', 'created'])
        self.assertTrue(all(row['tenant_id'] == TENANT_B for row in b_history))
        self.assertNotIn(b_replacement['price_id'],
                         [row['price_id'] for row in a_history])

        # A second A record is invisible/missing to B; foreign mutation refused.
        a_second = store.create_price(TENANT_A, **valid_args(
            site_label='Synthetic Site Two', price_minor_per_litre=200))
        self.assertIsNone(store.get_price(TENANT_B, a_second['price_id']))
        self.assertEqual(
            store.list_prices(TENANT_A),
            [a_second, a_price])
        self.assertTrue(all(row['tenant_id'] == TENANT_A
                            for row in store.list_prices(TENANT_A)))
        self.assertTrue(all(row['tenant_id'] == TENANT_B
                            for row in store.list_prices(TENANT_B)))
        self.assert_safe_error(
            lambda: store.supersede_price(
                TENANT_B, a_second['price_id'], price_minor_per_litre=1),
            prices.FuelPriceNotFoundError, status=404)
        self.assertEqual(
            store.get_price(TENANT_A, a_second['price_id']), a_second)
        self.assertEqual(
            store.get_price(TENANT_A, a_second['price_id'])['status'],
            'active')
        self.assertIsNone(store.price_as_at(
            TENANT_B, site_label='Synthetic Site Two',
            supplier_label='Synthetic Supplier One', fuel_grade=DEFAULT_GRADE,
            at=T0))
        self.assertEqual(store.list_prices('ten_a372_unknown'), [])
        self.assertEqual(store.list_history('ten_a372_unknown'), [])


class PersistenceTriggersSecretsTests(FuelPriceBase):
    def test_persistence_reopen_private_permissions_triggers_and_no_secret_market_storage(self):
        with tempfile.TemporaryDirectory() as tmp:
            private_dir = Path(tmp) / 'nested' / 'prices'
            path = private_dir / 'pilot-fuel-prices.sqlite3'
            with prices.PilotFuelPriceRegistry(
                    path, now=FakeClock([T0]),
                    id_generator=DeterministicIds()) as store:
                active = store.create_price(
                    TENANT_A, **valid_args(actor=SECRET_ASSIGNMENT,
                                           reason='Synthetic safe note'))
                replacement = store.supersede_price(
                    TENANT_A, active['price_id'], price_minor_per_litre=1300,
                    actor='operator')
                self.assertEqual(replacement['price_id'],
                                 'fpr_' + '0' * 23 + '2')
                self.assertEqual(active['created_by'], prices.REDACTED)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(private_dir.stat().st_mode & 0o777, 0o700)
            raw_bytes = path.read_bytes()
            self.assertNotIn(SECRET_MARKER.encode('ascii'), raw_bytes)
            self.assertNotIn(SECRET_ASSIGNMENT.encode('ascii'), raw_bytes)
            with sqlite3.connect(path) as db:
                tables = {row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' "
                    "AND name NOT LIKE 'sqlite_%'")}
                self.assertEqual(tables,
                                 {'pilot_fuel_prices',
                                  'pilot_fuel_price_events'})
                price_columns = {row[1] for row in db.execute(
                    'PRAGMA table_info(pilot_fuel_prices)')}
                event_columns = {row[1] for row in db.execute(
                    'PRAGMA table_info(pilot_fuel_price_events)')}
                self.assertTrue({
                    'tenant_id', 'price_id', 'site_label', 'site_key',
                    'supplier_label', 'supplier_key', 'fuel_grade',
                    'grade_key', 'price_minor_per_litre', 'effective_from',
                    'effective_to', 'status', 'revision', 'supersedes_json',
                    'superseded_by', 'superseded_at', 'superseded_by_actor',
                    'created_by', 'created_at'} <= price_columns)
                self.assertTrue({
                    'event_id', 'tenant_id', 'price_id', 'site_label',
                    'supplier_label', 'fuel_grade', 'action', 'actor', 'at',
                    'detail'} <= event_columns)
                for forbidden in (
                        'email', 'phone', 'customer', 'currency', 'tax',
                        'discount', 'market_feed', 'feed_url', 'price_source',
                        'token', 'password', 'secret', 'contact', 'invoice'):
                    self.assertNotIn(forbidden, price_columns)
                    self.assertNotIn(forbidden, event_columns)

            reopened = prices.PilotFuelPriceRegistry(
                path, now=FakeClock([T0]))
            self.addCleanup(reopened.close)
            old = reopened.get_price(TENANT_A, active['price_id'])
            new = reopened.get_price(TENANT_A, replacement['price_id'])
            self.assertEqual(
                (old['status'], old['superseded_by'], old['created_by']),
                ('superseded', replacement['price_id'], prices.REDACTED))
            self.assertEqual(new, replacement)
            events = reopened.list_history(TENANT_A)
            self.assertEqual([item['action'] for item in events],
                             ['created', 'superseded', 'created'])
            self.assertEqual(events[0]['actor'], prices.REDACTED)
            self.assertEqual(events[0]['detail']['reason'],
                             'Synthetic safe note')
            self.assertEqual(
                reopened.price_as_at(
                    TENANT_A, site_label='Synthetic Site Alpha',
                    supplier_label='Synthetic Supplier One',
                    fuel_grade=DEFAULT_GRADE, at=T0)['price_id'],
                replacement['price_id'])
            self.assertNotIn(SECRET_MARKER, json.dumps(
                [old, new, events], sort_keys=True, default=str))

            # Append-only/immutable SQLite triggers refuse tampering.
            tamper = [
                ('DELETE FROM pilot_fuel_prices WHERE tenant_id=?', (TENANT_A,)),
                ('UPDATE pilot_fuel_prices SET price_minor_per_litre=1 '
                 'WHERE tenant_id=? AND price_id=?',
                 (TENANT_A, replacement['price_id'])),
                ('UPDATE pilot_fuel_prices SET effective_to=? '
                 'WHERE tenant_id=? AND price_id=?',
                 (iso(T0 + timedelta(hours=2)), TENANT_A,
                  replacement['price_id'])),
                ('UPDATE pilot_fuel_prices SET status=? '
                 'WHERE tenant_id=? AND price_id=?',
                 ('active', TENANT_A, active['price_id'])),
                ('UPDATE pilot_fuel_prices SET revision=0 '
                 'WHERE tenant_id=? AND price_id=?',
                 (TENANT_A, replacement['price_id'])),
                ('DELETE FROM pilot_fuel_price_events WHERE tenant_id=?',
                 (TENANT_A,)),
                ('UPDATE pilot_fuel_price_events SET actor=? '
                 'WHERE tenant_id=?', ('tamper', TENANT_A)),
            ]
            with sqlite3.connect(path) as db:
                for sql, params in tamper:
                    with self.assertRaises(sqlite3.DatabaseError):
                        db.execute(sql, params)
                db.rollback()
                self.assertEqual(db.execute(
                    'SELECT COUNT(*) FROM pilot_fuel_prices '
                    'WHERE tenant_id=?', (TENANT_A,)).fetchone()[0], 2)
                self.assertEqual(db.execute(
                    'SELECT COUNT(*) FROM pilot_fuel_price_events '
                    'WHERE tenant_id=?', (TENANT_A,)).fetchone()[0], 3)
                status_row = db.execute(
                    'SELECT status, revision, superseded_by '
                    'FROM pilot_fuel_prices WHERE tenant_id=? AND price_id=?',
                    (TENANT_A, active['price_id'])).fetchone()
                self.assertEqual(
                    tuple(status_row),
                    ('superseded', 2, replacement['price_id']))
            self.assertEqual(reopened.get_price(TENANT_A, replacement['price_id']),
                             replacement)
            self.assertEqual(reopened.list_history(TENANT_A), events)


class ClockLimitsStorageTests(FuelPriceBase):
    def test_clock_forms_explicit_at_quota_and_storage_failures(self):
        # Clock formats: aware datetime, epoch seconds, ISO string.
        for clock_value, label in (
                (T0, 'datetime'),
                (T0.timestamp(), 'epoch'),
                ('2026-12-21T00:00:00Z', 'iso')):
            store = prices.PilotFuelPriceRegistry(
                ':memory:', now=FakeClock([clock_value]),
                id_generator=DeterministicIds())
            self.addCleanup(store.close)
            record = store.create_price(TENANT_A, **valid_args(at=T0))
            self.assertEqual(record['created_at'], iso(T0), label)
            self.assertEqual(store.list_history(TENANT_A)[0]['at'], iso(T0))
            self.assertEqual(store.price_as_at(
                TENANT_A, site_label='Synthetic Site Alpha',
                supplier_label='Synthetic Supplier One',
                fuel_grade=DEFAULT_GRADE)['price_id'], record['price_id'])

        explicit_tz = timezone(timedelta(hours=8))
        explicit = datetime(2026, 12, 21, 8, 0, 0, tzinfo=explicit_tz)
        for at_value in (explicit, explicit.isoformat(), explicit.timestamp()):
            store = self.make_store(now=lambda: (_ for _ in ()).throw(
                RuntimeError('clock must not be used with explicit at')))
            record = store.create_price(TENANT_A, **valid_args(at=at_value))
            self.assertEqual(record['created_at'], iso(T0))
            self.assertEqual(store.price_as_at(
                TENANT_A, site_label='Synthetic Site Alpha',
                supplier_label='Synthetic Supplier One',
                fuel_grade=DEFAULT_GRADE, at=at_value)['price_id'],
                record['price_id'])

        # Bad clocks fail closed without explicit at; explicit at still works.
        bad_clock_values = (None, True, 'not-a-time', math.nan, math.inf,
                            T0.replace(tzinfo=None))
        for bad_value in bad_clock_values:
            store = prices.PilotFuelPriceRegistry(
                ':memory:', now=FakeClock([bad_value]))
            self.addCleanup(store.close)
            self.assert_safe_error(
                lambda s=store: s.create_price(TENANT_A, **valid_args()),
                prices.FuelPriceValidationError, status=422)
            record = store.create_price(TENANT_A, **valid_args(at=T0))
            self.assertEqual(record['created_at'], iso(T0))
            self.assert_safe_error(
                lambda s=store: s.price_as_at(
                    TENANT_A, site_label='Synthetic Site Alpha',
                    supplier_label='Synthetic Supplier One',
                    fuel_grade=DEFAULT_GRADE),
                prices.FuelPriceValidationError, status=422)
            self.assertEqual(store.price_as_at(
                TENANT_A, site_label='Synthetic Site Alpha',
                supplier_label='Synthetic Supplier One',
                fuel_grade=DEFAULT_GRADE, at=T0)['price_id'],
                record['price_id'])
        raising_store = prices.PilotFuelPriceRegistry(
            ':memory:', now=lambda: (_ for _ in ()).throw(RuntimeError('bad')))
        self.addCleanup(raising_store.close)
        self.assert_safe_error(
            lambda: raising_store.create_price(TENANT_A, **valid_args()),
            prices.FuelPriceValidationError, status=422)

        # Per-tenant record cap is transactional for create and supersede.
        limited = self.make_store(
            now=FakeClock([T0]), id_generator=DeterministicIds(),
            max_prices_per_tenant=2)
        first = limited.create_price(TENANT_A, **valid_args(
            site_label='Synthetic Site One', price_minor_per_litre=100))
        second = limited.create_price(TENANT_A, **valid_args(
            site_label='Synthetic Site Two', price_minor_per_litre=200))
        events_before = limited.list_history(TENANT_A)
        self.assert_safe_error(
            lambda: limited.create_price(TENANT_A, **valid_args(
                site_label='Synthetic Site Three', price_minor_per_litre=300)),
            prices.FuelPriceLimitError, status=409)
        self.assertEqual(len(limited.list_prices(TENANT_A)), 2)
        self.assertEqual(limited.list_history(TENANT_A), events_before)
        self.assert_safe_error(
            lambda: limited.supersede_price(
                TENANT_A, first['price_id'], price_minor_per_litre=150),
            prices.FuelPriceLimitError, status=409)
        self.assertEqual(limited.get_price(TENANT_A, first['price_id']), first)
        self.assertEqual(limited.get_price(TENANT_A, second['price_id']), second)
        self.assertEqual(limited.list_history(TENANT_A), events_before)
        b_first = limited.create_price(TENANT_B, **valid_args(
            site_label='Synthetic Site One', price_minor_per_litre=400))
        self.assertEqual((b_first['tenant_id'], b_first['status']),
                         (TENANT_B, 'active'))

        # Generator errors and bounded collision retry.
        bad_gen_store = self.make_store(
            now=FakeClock([T0]),
            id_generator=lambda prefix: (_ for _ in ()).throw(RuntimeError('x')))
        self.assert_safe_error(
            lambda: bad_gen_store.create_price(TENANT_A, **valid_args()),
            prices.FuelPriceValidationError, status=422)
        self.assertEqual(bad_gen_store.list_prices(TENANT_A), [])
        wrong_prefix = self.make_store(
            now=FakeClock([T0]), id_generator=lambda prefix: 'wrong_' + 'b' * 24)
        self.assert_safe_error(
            lambda: wrong_prefix.create_price(TENANT_A, **valid_args()),
            prices.FuelPriceValidationError, status=422)
        collision = self.make_store(
            now=FakeClock([T0]),
            id_generator=DeterministicIds([FIXED_ID_A, FIXED_ID_A, FIXED_ID_B]))
        first_collision = collision.create_price(TENANT_A, **valid_args())
        self.assertEqual(first_collision['price_id'], FIXED_ID_A)
        second_collision = collision.create_price(
            TENANT_A, **valid_args(site_label='Synthetic Site Collision'))
        self.assertEqual(second_collision['price_id'], FIXED_ID_B)
        always_duplicate = self.make_store(
            now=FakeClock([T0]), id_generator=lambda prefix: FIXED_ID_A)
        self.assertEqual(always_duplicate.create_price(
            TENANT_A, **valid_args())['price_id'], FIXED_ID_A)
        self.assert_safe_error(
            lambda: always_duplicate.create_price(
                TENANT_A, **valid_args(site_label='Synthetic Duplicate Site')),
            prices.FuelPriceStorageError, status=503)
        self.assertEqual(len(always_duplicate.list_prices(TENANT_A)), 1)

        # Closed store fails closed for all operations except pure validation.
        closed = self.make_store(now=FakeClock([T0]))
        closed.close()
        closed.close()
        for operation in (
                lambda: closed.create_price(TENANT_A, **valid_args()),
                lambda: closed.get_price(TENANT_A, FIXED_ID_A),
                lambda: closed.list_prices(TENANT_A),
                lambda: closed.price_as_at(
                    TENANT_A, site_label='Synthetic Site Alpha',
                    supplier_label='Synthetic Supplier One',
                    fuel_grade=DEFAULT_GRADE, at=T0),
                lambda: closed.supersede_price(
                    TENANT_A, FIXED_ID_A, price_minor_per_litre=1),
                lambda: closed.list_history(TENANT_A)):
            self.assert_safe_error(operation, prices.FuelPriceStorageError,
                                   status=503)
        self.assertEqual(closed.validate_fuel_grade(DEFAULT_GRADE),
                         DEFAULT_GRADE)
        self.assertEqual(limited.list_history(TENANT_A), events_before)


if __name__ == '__main__':
    unittest.main()
