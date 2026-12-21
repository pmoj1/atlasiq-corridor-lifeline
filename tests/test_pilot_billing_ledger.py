"""A355 deterministic synthetic tests for tenant billing ledger backend.

Temp SQLite/in-memory fixtures and injected clocks only; no real customer data,
secrets, network, payment provider, deployment, email or external calls. Proves
caller-supplied integer minor-unit charges, idempotency keys/replay/conflict,
immutable reversal entries (never edits), period totals grouped by allowlisted
currency, composition with A307 period/metric constants, strict tenant
isolation, injected clock determinism, quotas, persistence, append-only triggers
and static secret-free validation without invented prices.
"""
import ast
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from corridor_lifeline import pilot_billing_ledger as bl
from corridor_lifeline import pilot_usage_metering as usage

BASE = datetime(2026, 12, 21, 0, 0, 0, tzinfo=timezone.utc)
TENANT_A = 'ten_synthetic_alpha_a355'
TENANT_B = 'ten_synthetic_beta_a355'
SECRET_MARKER = 'SYNTHETIC-A355-SECRET-MARKER-9f3a'
SECRET_ASSIGNMENT = 'token=' + SECRET_MARKER
ENTRY_KEYS = {
    'entry_id', 'tenant_id', 'entry_type', 'idempotency_key', 'metric',
    'quantity', 'amount_minor', 'currency_code', 'occurred_at', 'recorded_at',
    'reversal_of',
}
MUTATION_FLAGS = {'recorded', 'idempotent_replay'}


class FakeClock:
    def __init__(self, values):
        self.values = list(values)
        self.calls = 0

    def __call__(self):
        value = self.values[min(self.calls, len(self.values) - 1)]
        self.calls += 1
        return value


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat(timespec='microseconds')


def bare(entry):
    return {key: entry[key] for key in ENTRY_KEYS}


def make_ledger(**kwargs):
    kwargs.setdefault('now', FakeClock([BASE]))
    return bl.PilotBillingLedger(':memory:', **kwargs)


class ChargeIdempotencyAndReversalTests(unittest.TestCase):
    def test_charge_idempotency_replay_conflict_and_append_only_ledger(self):
        clock = FakeClock([BASE])
        ledger = make_ledger(now=clock)
        self.addCleanup(ledger.close)
        first = ledger.record_charge(
            TENANT_A, 'key-1', 'api_calls', 25, 1250, 'AUD',
            occurred_at=BASE - timedelta(minutes=10), entry_id='bil-001')
        self.assertEqual(set(first), ENTRY_KEYS | MUTATION_FLAGS)
        self.assertIs(first['recorded'], True)
        self.assertIs(first['idempotent_replay'], False)
        base = {key: first[key] for key in ENTRY_KEYS}
        self.assertEqual(base, {
            'entry_id': 'bil-001', 'tenant_id': TENANT_A,
            'entry_type': 'charge', 'idempotency_key': 'key-1',
            'metric': 'api_calls', 'quantity': 25, 'amount_minor': 1250,
            'currency_code': 'AUD',
            'occurred_at': iso(BASE - timedelta(minutes=10)),
            'recorded_at': iso(BASE), 'reversal_of': None,
        })
        self.assertEqual(ledger.get_entry(TENANT_A, 'bil-001'), base)
        self.assertEqual(ledger.get_by_idempotency_key(TENANT_A, 'key-1'),
                         base)
        self.assertIsNone(ledger.get_entry(TENANT_A, 'missing'))
        self.assertIsNone(ledger.get_by_idempotency_key(TENANT_A, 'missing'))
        coin = ledger.period_totals(
            TENANT_A, period='day', at=BASE - timedelta(minutes=5))
        self.assertEqual(coin['currencies']['AUD']['net_amount_minor'], 1250)
        # Exact idempotent replay with explicit same occurred_at returns
        # original flags/record; clock/row not changed.
        clock.values = [BASE + timedelta(hours=1)]
        replay = ledger.record_charge(
            TENANT_A, 'key-1', 'api_calls', 25, 1250, 'AUD',
            occurred_at=BASE - timedelta(minutes=10), entry_id='bil-other')
        self.assertEqual({key: replay[key] for key in ENTRY_KEYS}, base)
        self.assertIs(replay['recorded'], False)
        self.assertIs(replay['idempotent_replay'], True)
        self.assertEqual(len(ledger.list_entries(TENANT_A)), 1)
        # Replay with omitted occurred_at remains idempotent for same fields.
        clock.values = [BASE + timedelta(hours=2)]
        replay_omitted = ledger.record_charge(
            TENANT_A, 'key-1', 'api_calls', 25, 1250, 'AUD')
        self.assertIs(replay_omitted['recorded'], False)
        self.assertIs(replay_omitted['idempotent_replay'], True)
        self.assertEqual({key: replay_omitted[key] for key in ENTRY_KEYS}, base)
        # Same key with differing payload/explicit time/type conflicts; no write.
        for kwargs in (
                dict(metric='documents', quantity=25, amount_minor=1250,
                     currency_code='AUD'),
                dict(metric='api_calls', quantity=26, amount_minor=1250,
                     currency_code='AUD'),
                dict(metric='api_calls', quantity=25, amount_minor=1251,
                     currency_code='AUD'),
                dict(metric='api_calls', quantity=25, amount_minor=1250,
                     currency_code='USD'),
                dict(metric='api_calls', quantity=25, amount_minor=1250,
                     currency_code='AUD',
                     occurred_at=BASE - timedelta(minutes=9))):
            with self.assertRaises(bl.BillingLedgerConflict):
                ledger.record_charge(TENANT_A, 'key-1', **kwargs)
        with self.assertRaises(bl.BillingLedgerConflict):
            ledger.reverse_charge(
                TENANT_A, 'bil-001', 'key-1', occurred_at=BASE)
        self.assertEqual(len(ledger.list_entries(TENANT_A)), 1)
        # Duplicate explicit entry id conflicts per tenant.
        with self.assertRaises(bl.BillingLedgerConflict):
            ledger.record_charge(
                TENANT_A, 'key-2', 'documents', 1, 100, 'AUD',
                entry_id='bil-001')
        # Auto-generated entry ids use bil_ prefix.
        auto = ledger.record_charge(
            TENANT_A, 'key-auto', 'exports', 3, 600, 'USD')
        self.assertTrue(auto['entry_id'].startswith('bil_'))
        self.assertEqual(auto['quantity'], 3)
        self.assertEqual(auto['amount_minor'], 600)
        # Direct UPDATE/DELETE on append-only ledger abort without mutation.
        with ledger._lock:
            for statement, params in (
                    ('UPDATE pilot_billing_ledger_entries SET amount_minor=?'
                     ' WHERE tenant_id=? AND entry_id=?',
                     (999, TENANT_A, 'bil-001')),
                    ('DELETE FROM pilot_billing_ledger_entries'
                     ' WHERE tenant_id=? AND entry_id=?',
                     (TENANT_A, 'bil-001'))):
                with self.assertRaises(sqlite3.DatabaseError):
                    ledger._db.execute(statement, params)
                ledger._db.rollback()
        self.assertEqual(ledger.get_entry(TENANT_A, 'bil-001'), base)

    def test_reversal_entry_lifecycle_idempotency_restrictions_and_totals(self):
        clock = FakeClock([BASE])
        ledger = make_ledger(now=clock)
        self.addCleanup(ledger.close)
        charge = ledger.record_charge(
            TENANT_A, 'charge-1', 'documents', 10, 2500, 'AUD',
            occurred_at=BASE - timedelta(hours=1), entry_id='bil-charge-1')
        # Reverse charge with explicit occurred_at and idempotency key.
        reversal = ledger.reverse_charge(
            TENANT_A, 'bil-charge-1', 'reversal-key-1',
            occurred_at=BASE + timedelta(minutes=5), entry_id='bil-rev-1')
        self.assertEqual(set(reversal), ENTRY_KEYS | MUTATION_FLAGS)
        self.assertIs(reversal['recorded'], True)
        self.assertIs(reversal['idempotent_replay'], False)
        base = {key: reversal[key] for key in ENTRY_KEYS}
        self.assertEqual(base, {
            'entry_id': 'bil-rev-1', 'tenant_id': TENANT_A,
            'entry_type': 'reversal', 'idempotency_key': 'reversal-key-1',
            'metric': 'documents', 'quantity': -10, 'amount_minor': -2500,
            'currency_code': 'AUD',
            'occurred_at': iso(BASE + timedelta(minutes=5)),
            'recorded_at': iso(BASE), 'reversal_of': 'bil-charge-1',
        })
        self.assertEqual(ledger.get_entry(TENANT_A, 'bil-rev-1'), base)
        self.assertEqual(charge['amount_minor'], 2500)
        self.assertEqual(charge['quantity'], 10)
        self.assertEqual(charge['entry_type'], 'charge')
        # Reversal replay by key returns original flags/entry without mutation.
        replay = ledger.reverse_charge(
            TENANT_A, 'bil-charge-1', 'reversal-key-1',
            occurred_at=BASE + timedelta(minutes=5))
        self.assertIs(replay['recorded'], False)
        self.assertIs(replay['idempotent_replay'], True)
        self.assertEqual({key: replay[key] for key in ENTRY_KEYS}, base)
        # Same key for another target conflicts; different key double reversal
        # conflicts; reversing a reversal refused; occurred before original
        # refused; foreign/missing targets generic not-found.
        other = ledger.record_charge(
            TENANT_A, 'charge-2', 'documents', 2, 200, 'AUD',
            occurred_at=BASE, entry_id='bil-charge-2')
        with self.assertRaises(bl.BillingLedgerConflict):
            ledger.reverse_charge(TENANT_A, 'bil-charge-2', 'reversal-key-1')
        with self.assertRaises(bl.BillingLedgerConflict):
            ledger.reverse_charge(TENANT_A, 'bil-charge-1', 'reversal-key-2')
        with self.assertRaises(bl.BillingLedgerValidationError):
            ledger.reverse_charge(TENANT_A, 'bil-rev-1', 'reversal-key-3')
        with self.assertRaises(bl.BillingLedgerValidationError):
            ledger.reverse_charge(
                TENANT_A, 'bil-charge-2', 'reversal-key-4',
                occurred_at=BASE - timedelta(hours=1))
        with self.assertRaises(bl.BillingLedgerNotFound):
            ledger.reverse_charge(TENANT_A, 'bil-missing', 'reversal-key-5')
        with self.assertRaises(bl.BillingLedgerNotFound):
            ledger.reverse_charge(TENANT_B, 'bil-charge-1', 'reversal-key-6')
        self.assertEqual(ledger.get_entry(TENANT_A, 'bil-charge-2'),
                         bare(other))
        # Auto reversal id/amounts copy target metric/currency and negate.
        second = ledger.reverse_charge(
            TENANT_A, 'bil-charge-2', 'reversal-key-7')
        self.assertTrue(second['entry_id'].startswith('bil_'))
        self.assertEqual(second['metric'], 'documents')
        self.assertEqual(second['currency_code'], 'AUD')
        self.assertEqual(second['quantity'], -2)
        self.assertEqual(second['amount_minor'], -200)
        self.assertEqual(second['occurred_at'], iso(BASE))
        # Period totals across day boundary: charge-1 reversed next day shows
        # net charge day1 and reversal day2; charges/reversals/entries tracked.
        day1 = ledger.period_totals(
            TENANT_A, period='day', at=BASE - timedelta(seconds=1))
        self.assertEqual(day1['period_key'], '2026-12-20')
        self.assertEqual(day1['currencies']['AUD'], {
            'charge_amount_minor': 2500,
            'reversal_amount_minor': 0,
            'net_amount_minor': 2500,
            'charge_quantity': 10,
            'reversal_quantity': 0,
            'net_quantity': 10,
            'charge_entry_count': 1,
            'reversal_entry_count': 0,
            'entry_count': 1,
            'by_metric': {
                'api_calls': {
                    'charge_amount_minor': 0, 'reversal_amount_minor': 0,
                    'net_amount_minor': 0, 'charge_quantity': 0,
                    'reversal_quantity': 0, 'net_quantity': 0,
                    'entry_count': 0,
                },
                'documents': {
                    'charge_amount_minor': 2500, 'reversal_amount_minor': 0,
                    'net_amount_minor': 2500, 'charge_quantity': 10,
                    'reversal_quantity': 0, 'net_quantity': 10,
                    'entry_count': 1,
                },
                'exports': {
                    'charge_amount_minor': 0, 'reversal_amount_minor': 0,
                    'net_amount_minor': 0, 'charge_quantity': 0,
                    'reversal_quantity': 0, 'net_quantity': 0,
                    'entry_count': 0,
                },
            },
        })
        day2 = ledger.period_totals(
            TENANT_A, period='day', at=BASE + timedelta(hours=1))
        self.assertEqual(day2['period_key'], '2026-12-21')
        # day2 includes reversal -2500, charge-2 200, reversal-2 -200.
        self.assertEqual(day2['currencies']['AUD'], {
            'charge_amount_minor': 200,
            'reversal_amount_minor': -2700,
            'net_amount_minor': -2500,
            'charge_quantity': 2,
            'reversal_quantity': -12,
            'net_quantity': -10,
            'charge_entry_count': 1,
            'reversal_entry_count': 2,
            'entry_count': 3,
            'by_metric': {
                'api_calls': {
                    'charge_amount_minor': 0, 'reversal_amount_minor': 0,
                    'net_amount_minor': 0, 'charge_quantity': 0,
                    'reversal_quantity': 0, 'net_quantity': 0,
                    'entry_count': 0,
                },
                'documents': {
                    'charge_amount_minor': 200,
                    'reversal_amount_minor': -2700,
                    'net_amount_minor': -2500,
                    'charge_quantity': 2, 'reversal_quantity': -12,
                    'net_quantity': -10, 'entry_count': 3,
                },
                'exports': {
                    'charge_amount_minor': 0, 'reversal_amount_minor': 0,
                    'net_amount_minor': 0, 'charge_quantity': 0,
                    'reversal_quantity': 0, 'net_quantity': 0,
                    'entry_count': 0,
                },
            },
        })


class PeriodTotalsAndCompositionTests(unittest.TestCase):
    def test_period_totals_group_by_currency_filters_and_usage_bucket_compose(self):
        clock = FakeClock([BASE])
        ledger = make_ledger(now=clock)
        self.addCleanup(ledger.close)
        aud1 = ledger.record_charge(
            TENANT_A, 'aud-1', 'api_calls', 5, 1000, 'AUD',
            occurred_at=BASE + timedelta(hours=1))
        ledger.record_charge(
            TENANT_A, 'usd-1', 'exports', 2, 750, 'USD',
            occurred_at=BASE + timedelta(hours=2))
        ledger.record_charge(
            TENANT_A, 'aud-2', 'documents', 4, 400, 'AUD',
            occurred_at=BASE + timedelta(days=1, hours=1))
        ledger.reverse_charge(
            TENANT_A, aud1['entry_id'], 'rev-1',
            occurred_at=BASE + timedelta(hours=3))
        # Period filter/pagination uses A307 USAGE_METRICS/period_bucket bounds.
        self.assertIn('api_calls', usage.USAGE_METRICS)
        self.assertEqual(bl.SUPPORTED_PERIODS, usage.SUPPORTED_PERIODS)
        self.assertEqual(usage.SUPPORTED_PERIODS, ('day', 'month'))
        entries_period = ledger.list_entries(
            TENANT_A, period='day', at=BASE + timedelta(hours=4))
        self.assertEqual([item['idempotency_key'] for item in entries_period],
                         ['aud-1', 'usd-1', 'rev-1'])
        self.assertEqual(ledger.entries_for_period(
            TENANT_A, period='day', at=BASE + timedelta(days=1, hours=2),
            currency_code='AUD'),
            [item for item in ledger.list_entries(
                TENANT_A, period='month', at=BASE + timedelta(days=1))
             if item['idempotency_key'] == 'aud-2'])
        self.assertEqual([item['idempotency_key'] for item in
                          ledger.list_entries(TENANT_A, metric='exports')],
                         ['usd-1'])
        self.assertEqual([item['idempotency_key'] for item in
                          ledger.list_entries(TENANT_A, limit=2, offset=1)],
                         ['usd-1', 'rev-1'])
        # Month totals group AUD/USD separately; no cross-currency summing.
        totals = ledger.period_totals(TENANT_A, period='month', at=BASE)
        self.assertEqual(totals['format'], bl.BILLING_TOTALS_FORMAT)
        self.assertEqual(totals['version'], bl.BILLING_TOTALS_VERSION)
        self.assertEqual(totals['tenant_id'], TENANT_A)
        self.assertEqual(totals['period'], 'month')
        self.assertEqual(totals['period_key'], '2026-12')
        self.assertEqual(totals['period_start'],
                         '2026-12-01T00:00:00.000000+00:00')
        self.assertEqual(totals['period_end'],
                         '2027-01-01T00:00:00.000000+00:00')
        self.assertEqual(totals['evaluated_at'], iso(BASE))
        self.assertIsNone(totals['currency_filter'])
        self.assertEqual(sorted(totals['currencies']), ['AUD', 'USD'])
        self.assertEqual(totals['currency_count'], 2)
        aud = totals['currencies']['AUD']
        self.assertEqual(aud['charge_amount_minor'], 1400)
        self.assertEqual(aud['reversal_amount_minor'], -1000)
        self.assertEqual(aud['net_amount_minor'], 400)
        self.assertEqual(aud['charge_quantity'], 9)
        self.assertEqual(aud['reversal_quantity'], -5)
        self.assertEqual(aud['net_quantity'], 4)
        self.assertEqual(aud['charge_entry_count'], 2)
        self.assertEqual(aud['reversal_entry_count'], 1)
        self.assertEqual(aud['entry_count'], 3)
        usd = totals['currencies']['USD']
        self.assertEqual(usd['net_amount_minor'], 750)
        self.assertEqual(usd['charge_quantity'], 2)
        self.assertEqual(usd['reversal_entry_count'], 0)
        self.assertEqual(usd['by_metric']['api_calls']['net_amount_minor'], 0)
        self.assertEqual(usd['by_metric']['exports']['net_amount_minor'], 750)
        # Currency filter returns only that currency; missing code yields zero
        # entry rather than invented cross-currency value.
        only_usd = ledger.period_totals(
            TENANT_A, period='month', at=BASE, currency_code='USD')
        self.assertEqual(list(only_usd['currencies']), ['USD'])
        self.assertEqual(only_usd['currencies']['USD'], usd)
        self.assertEqual(only_usd['currency_filter'], 'USD')
        zero_eur = ledger.period_totals(
            TENANT_A, period='month', at=BASE, currency_code='EUR')
        self.assertEqual(zero_eur['currencies']['EUR']['entry_count'], 0)
        self.assertEqual(zero_eur['currencies']['EUR']['net_amount_minor'], 0)
        self.assertEqual(zero_eur['currencies']['EUR']['by_metric']['api_calls']
                         ['net_amount_minor'], 0)
        # Explicit at bypasses clock; omitted at uses clock.
        calls_before = clock.calls
        day_clock = ledger.period_totals(TENANT_A, period='day')
        self.assertEqual(day_clock['period_key'], '2026-12-21')
        self.assertEqual(clock.calls, calls_before + 1)
        clock.values = [BASE + timedelta(hours=5)]
        explicit = ledger.period_totals(
            TENANT_A, period='day', at=BASE + timedelta(days=1))
        self.assertEqual(explicit['period_key'], '2026-12-22')
        self.assertEqual(clock.calls, calls_before + 1)
        # Input currency allowlist exact, uppercase; allowed set constants.
        self.assertEqual(bl.CURRENCY_CODES,
                         ('AUD', 'USD', 'NZD', 'GBP', 'EUR'))
        for bad in ('aud', 'AUD ', 'XYZ', 'AU', 1, True, [1], None):
            with self.assertRaises(bl.BillingLedgerValidationError):
                ledger.record_charge(TENANT_A, 'bad-cur-key', 'api_calls', 1,
                                     100, bad)

    def test_injected_clock_sequences_explicit_occurred_and_period_methods(self):
        plus8 = timezone(timedelta(hours=8))
        clock = FakeClock([
            BASE,
            (BASE + timedelta(seconds=1)).timestamp(),
            (BASE + timedelta(seconds=2)).astimezone(plus8).isoformat(),
        ])
        ledger = make_ledger(now=clock)
        self.addCleanup(ledger.close)
        first = ledger.record_charge(
            TENANT_A, 'k1', 'api_calls', 1, 100, 'AUD')
        self.assertEqual(first['occurred_at'], iso(BASE))
        self.assertEqual(first['recorded_at'], iso(BASE))
        second = ledger.record_charge(
            TENANT_A, 'k2', 'api_calls', 1, 100, 'AUD')
        self.assertEqual(second['occurred_at'], iso(BASE + timedelta(seconds=1)))
        third = ledger.record_charge(
            TENANT_A, 'k3', 'api_calls', 1, 100, 'AUD', occurred_at=BASE)
        self.assertEqual(third['occurred_at'], iso(BASE))
        self.assertEqual(third['recorded_at'], iso(BASE + timedelta(seconds=2)))
        self.assertEqual(clock.calls, 3)
        # list_entries with no period does not need clock; with period explicit
        # at bypasses clock.
        ledger.list_entries(TENANT_A)
        self.assertEqual(clock.calls, 3)
        ledger.list_entries(
            TENANT_A, period='day', at=BASE + timedelta(hours=1))
        self.assertEqual(clock.calls, 3)
        with self.assertRaises(bl.BillingLedgerValidationError):
            ledger.period_totals(
                TENANT_A, period='day', at=datetime(2026, 12, 21, 0, 0))
        with self.assertRaises(bl.BillingLedgerValidationError):
            ledger.period_totals(TENANT_A, period='week', at=BASE)
        for bad_now in (42, 'clock', []):
            with self.assertRaises(bl.BillingLedgerValidationError):
                bl.PilotBillingLedger(':memory:', now=bad_now)
        for bad_clock in (
                lambda: (_ for _ in ()).throw(RuntimeError(SECRET_MARKER)),
                lambda: datetime(2026, 12, 21, 0, 0),
                lambda: float('nan'),
                lambda: SECRET_MARKER):
            bad = bl.PilotBillingLedger(':memory:', now=bad_clock)
            try:
                with self.assertRaises(bl.BillingLedgerError) as caught:
                    bad.record_charge(
                        TENANT_A, 'bad-clock', 'api_calls', 1, 100, 'AUD')
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
            finally:
                bad.close()


class IsolationValidationPersistenceTests(unittest.TestCase):
    def test_strict_tenant_isolation_entry_key_totals_and_reversal(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'billing.sqlite3'
            ledger = bl.PilotBillingLedger(path, now=FakeClock([BASE]))
            try:
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                a = ledger.record_charge(
                    TENANT_A, 'shared-key', 'api_calls', 10, 500, 'AUD',
                    occurred_at=BASE, entry_id='bil-shared')
                b = ledger.record_charge(
                    TENANT_B, 'shared-key', 'api_calls', 20, 900, 'USD',
                    occurred_at=BASE, entry_id='bil-shared')
                self.assertEqual(a['tenant_id'], TENANT_A)
                self.assertEqual(b['tenant_id'], TENANT_B)
                self.assertEqual(a['amount_minor'], 500)
                self.assertEqual(b['amount_minor'], 900)
                a_base = bare(a)
                b_base = bare(b)
                self.assertEqual(ledger.get_entry(TENANT_A, 'bil-shared'),
                                 a_base)
                self.assertEqual(ledger.get_entry(TENANT_B, 'bil-shared'),
                                 b_base)
                self.assertEqual(ledger.get_by_idempotency_key(
                    TENANT_A, 'shared-key'), a_base)
                self.assertEqual(ledger.get_by_idempotency_key(
                    TENANT_B, 'shared-key'), b_base)
                self.assertEqual([item['tenant_id'] for item in
                                  ledger.list_entries(TENANT_A)], [TENANT_A])
                self.assertEqual([item['tenant_id'] for item in
                                  ledger.list_entries(TENANT_B)], [TENANT_B])
                # Same idempotency key replay semantics independent per tenant.
                replay_a = ledger.record_charge(
                    TENANT_A, 'shared-key', 'api_calls', 10, 500, 'AUD',
                    occurred_at=BASE)
                self.assertTrue(replay_a['idempotent_replay'])
                self.assertEqual(ledger.get_entry(TENANT_B, 'bil-shared'),
                                 b_base)
                # Totals and reversals are tenant-scoped; foreign target fails
                # generically and does not alter source tenant.
                rev_a = ledger.reverse_charge(
                    TENANT_A, 'bil-shared', 'rev-shared', occurred_at=BASE)
                self.assertEqual(rev_a['reversal_of'], 'bil-shared')
                self.assertEqual(ledger.get_entry(
                    TENANT_B, 'bil-shared')['entry_type'], 'charge')
                with self.assertRaises(bl.BillingLedgerNotFound):
                    ledger.reverse_charge(
                        TENANT_B, 'bil-missing', 'rev-missing')
                with self.assertRaises(bl.BillingLedgerConflict):
                    ledger.reverse_charge(
                        TENANT_A, 'bil-shared', 'rev-shared',
                        occurred_at=BASE + timedelta(minutes=1))
                # Reversal idempotency key is per tenant too.
                rev_b = ledger.reverse_charge(
                    TENANT_B, 'bil-shared', 'rev-shared', occurred_at=BASE)
                self.assertEqual(rev_b['tenant_id'], TENANT_B)
                self.assertEqual(rev_b['amount_minor'], -900)
                self.assertEqual(ledger.period_totals(
                    TENANT_A, period='day', at=BASE)['currencies']['AUD']
                    ['net_amount_minor'], 0)
                self.assertEqual(ledger.period_totals(
                    TENANT_B, period='day', at=BASE)['currencies']['USD']
                    ['net_amount_minor'], 0)
                self.assertIsNone(ledger.get_entry(TENANT_A, 'bil-missing'))
                # Reopen persistence; private mode and context manager.
            finally:
                ledger.close()
            reopened = bl.PilotBillingLedger(path)
            try:
                self.assertEqual(len(reopened.list_entries(TENANT_A)), 2)
                self.assertEqual(reopened.get_entry(TENANT_A, 'bil-shared'),
                                 a_base)
                self.assertEqual(reopened.get_entry(TENANT_A, 'bil-shared')
                                 ['entry_type'], 'charge')
            finally:
                reopened.close()
        with self.assertRaises(bl.BillingLedgerError):
            reopened.get_entry(TENANT_A, 'bil-shared')
        with bl.PilotBillingLedger(':memory:', now=FakeClock([BASE])) as mem:
            self.assertIsInstance(mem, bl.PilotBillingLedgerStore)
            self.assertIsInstance(mem, bl.BillingLedger)
            created = mem.record_charge(
                TENANT_A, 'mem-key', 'exports', 1, 50, 'AUD')
            self.assertEqual(created['recorded'], True)

    def test_validation_quota_secret_non_echo_aliases_and_imports(self):
        for caps in ({'max_entries_per_tenant': 0},
                     {'max_entries_per_tenant': -1},
                     {'max_entries_per_tenant': True},
                     {'max_entries_per_tenant': 1.5}):
            with self.assertRaises(bl.BillingLedgerValidationError):
                bl.PilotBillingLedger(':memory:', **caps)
        ledger = make_ledger()
        self.addCleanup(ledger.close)
        for tenant in (None, '', ' ten', 'ten ', 'te n', 'te\x00n',
                       't' * 201, 7, True, ['ten']):
            with self.assertRaises(bl.BillingLedgerValidationError):
                ledger.record_charge(tenant, 'k', 'api_calls', 1, 100, 'AUD')
            with self.assertRaises(bl.BillingLedgerValidationError):
                ledger.list_entries(tenant)
            with self.assertRaises(bl.BillingLedgerValidationError):
                ledger.period_totals(tenant, period='day', at=BASE)
        for key in (None, '', ' key', 'key ', 'bad id', 'k' * 201, 3, True,
                    SECRET_ASSIGNMENT):
            with self.assertRaises(bl.BillingLedgerValidationError):
                ledger.record_charge(
                    TENANT_A, key, 'api_calls', 1, 100, 'AUD')
        for metric in (None, '', 'requests', 'API_CALLS', 3, True):
            with self.assertRaises(bl.BillingLedgerValidationError):
                ledger.record_charge(TENANT_A, 'k', metric, 1, 100, 'AUD')
        for quantity in (None, 0, -1, True, 1.5, '1',
                         usage.MAX_QUANTITY + 1):
            with self.assertRaises(bl.BillingLedgerValidationError):
                ledger.record_charge(
                    TENANT_A, 'k', 'api_calls', quantity, 100, 'AUD')
        for amount in (None, -1, True, 1.5, '100', float('nan'),
                       bl.MAX_AMOUNT_MINOR + 1):
            with self.assertRaises(bl.BillingLedgerValidationError):
                ledger.record_charge(
                    TENANT_A, 'k', 'api_calls', 1, amount, 'AUD')
        for currency in (None, '', 'aud', 'XYZ', 'AUD ', 1, True):
            with self.assertRaises(bl.BillingLedgerValidationError):
                ledger.record_charge(
                    TENANT_A, 'k', 'api_calls', 1, 100, currency)
        for bad_at in ('bad', datetime(2026, 12, 21, 0, 0), True, [],
                       float('nan'), SECRET_MARKER):
            with self.assertRaises(bl.BillingLedgerValidationError):
                ledger.record_charge(
                    TENANT_A, 'k', 'api_calls', 1, 100, 'AUD',
                    occurred_at=bad_at)
        for entry_id in ('', ' bad', 'bad id', 'b' * 201, 3, True):
            with self.assertRaises(bl.BillingLedgerValidationError):
                ledger.record_charge(
                    TENANT_A, 'k', 'api_calls', 1, 100, 'AUD',
                    entry_id=entry_id)
        for bad_metric in ({'limit': 0}, {'limit': 501}, {'limit': True},
                           {'limit': 1.5}, {'offset': -1},
                           {'offset': 100001}, {'offset': True}):
            with self.assertRaises(bl.BillingLedgerValidationError):
                ledger.list_entries(TENANT_A, **bad_metric)
        for bad_query in ({'period': 'week'}, {'currency_code': 'XYZ'},
                          {'currency_code': 'aud'}):
            with self.assertRaises(bl.BillingLedgerValidationError):
                ledger.list_entries(TENANT_A, **bad_query)
        for bad_id in (None, '', ' bad', 'bad id', 'b' * 201, 3, True):
            with self.assertRaises(bl.BillingLedgerValidationError):
                ledger.get_entry(TENANT_A, bad_id)
            with self.assertRaises(bl.BillingLedgerValidationError):
                ledger.reverse_charge(TENANT_A, bad_id, 'rev-key')
        self.assertEqual(ledger.list_entries(TENANT_A), [])
        self.assertEqual(ledger.period_totals(
            TENANT_A, period='day', at=BASE)['currency_count'], 0)
        # Quota cap blocks write transactionally with no partial entry.
        capped = bl.PilotBillingLedger(
            ':memory:', now=FakeClock([BASE]), max_entries_per_tenant=1)
        try:
            cap_entry = capped.record_charge(
                TENANT_A, 'cap-1', 'api_calls', 1, 100, 'AUD')
            with self.assertRaises(bl.BillingLedgerQuotaExceeded):
                capped.record_charge(
                    TENANT_A, 'cap-2', 'api_calls', 1, 100, 'AUD')
            with self.assertRaises(bl.BillingLedgerQuotaExceeded):
                capped.reverse_charge(
                    TENANT_A, cap_entry['entry_id'], 'cap-rev')
            self.assertEqual(len(capped.list_entries(TENANT_A)), 1)
        finally:
            capped.close()
        # Secret-like invalid values never echo in error text.
        for call in (
                lambda: ledger.record_charge(
                    ' ' + SECRET_MARKER + ' ', 'k', 'api_calls', 1, 100, 'AUD'),
                lambda: ledger.record_charge(
                    TENANT_A, SECRET_ASSIGNMENT, 'api_calls', 1, 100, 'AUD'),
                lambda: ledger.record_charge(
                    TENANT_A, 'k', 'api_calls', 1, 100, 'AUD',
                    occurred_at=SECRET_MARKER),
                lambda: ledger.record_charge(
                    TENANT_A, 'k', 'api_calls', 1, 100, 'AUD',
                    entry_id='bad id ' + SECRET_MARKER),
                lambda: ledger.reverse_charge(
                    TENANT_A, SECRET_ASSIGNMENT, 'rev'),
                lambda: ledger.get_entry(TENANT_A, 'bad id ' + SECRET_MARKER)):
            with self.assertRaises(bl.BillingLedgerError) as caught:
                call()
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        self.assertIs(bl.PilotBillingLedgerStore, bl.PilotBillingLedger)
        self.assertIs(bl.BillingLedger, bl.PilotBillingLedger)
        self.assertIs(bl.PilotBillingLedger.charge_usage,
                      bl.PilotBillingLedger.record_charge)
        self.assertIs(bl.PilotBillingLedger.entries_for_period,
                      bl.PilotBillingLedger.list_entries)
        self.assertEqual(bl.BILLING_LEDGER_FORMAT,
                         'atlasiq-pilot-billing-ledger')
        self.assertEqual(bl.BILLING_LEDGER_VERSION, 1)
        self.assertEqual(bl.CURRENCY_CODES,
                         ('AUD', 'USD', 'NZD', 'GBP', 'EUR'))
        for name in ('PilotBillingLedger', 'PilotBillingLedgerStore',
                     'BillingLedger', 'BillingLedgerError',
                     'BillingLedgerValidationError', 'BillingLedgerConflict',
                     'BillingLedgerNotFound', 'BillingLedgerQuotaExceeded',
                     'CURRENCY_CODES', 'ENTRY_TYPES'):
            self.assertIn(name, bl.__all__)
        # Module imports only stdlib + existing usage metering/auth helper;
        # no payment/network/email/provider/job execution imports.
        path = Path(bl.__file__)
        tree = ast.parse(path.read_text(encoding='utf-8'))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split('.')[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split('.')[0])
        allowed = {
            '__future__', 'datetime', 'math', 'pathlib', 're', 'secrets',
            'sqlite3', 'threading', 'time', 'pilot_usage_metering',
            'tenant_auth',
        }
        self.assertLessEqual(imported, allowed, imported - allowed)
        # No caller price rate math/multiplication is invented by module: no
        # price/rate/currency conversion fields in entry/totals reports.
        entry = ledger.record_charge(
            TENANT_A, 'report-key', 'api_calls', 3, 123, 'AUD', entry_id='bil-r')
        totals = ledger.period_totals(TENANT_A, period='day', at=BASE)
        forbidden = ('price', 'unit_price', 'rate', 'tax', 'discount',
                     'fx', 'conversion')
        for payload in (entry, totals):
            text = json.dumps(payload, sort_keys=True).lower()
            for word in forbidden:
                self.assertNotIn(f'"{word}"', text)


if __name__ == '__main__':
    unittest.main()
