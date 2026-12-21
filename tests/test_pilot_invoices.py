"""A357 deterministic synthetic tests for tenant invoice draft registry.

Disposable temp SQLite/in-memory fixtures, injected clocks/id generators and
synthetic tenants/actors/ledger totals only. No real customers, payments,
card/bank data, prices, network/provider/email/deployment calls or secrets are
used. Proves composition with the A355 billing ledger, integer minor-unit
snapshots, currency allowlist separation, per-tenant+period idempotent draft
creation, lifecycle transitions and illegal-transition errors, injected-clock
due-date/overdue detection, strict tenant isolation, immutable snapshots,
append-only audit events, secret-free errors and private persistence.
"""
import ast
import copy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline import pilot_billing_ledger as bl
from corridor_lifeline import pilot_invoices as inv
from corridor_lifeline.pilot_billing_ledger import PilotBillingLedger

BASE = datetime(2026, 12, 21, 0, 0, 0, tzinfo=timezone.utc)
DUE_DATE = '2027-01-15'
DUE_BOUNDARY = '2027-01-16T00:00:00.000000+00:00'
DUE_DAY_END = datetime(2027, 1, 15, 23, 59, 59, 999999, tzinfo=timezone.utc)
DUE_END_BOUNDARY = datetime(2027, 1, 16, 0, 0, 0, tzinfo=timezone.utc)
TENANT_A = 'ten_a357_alpha'
TENANT_B = 'ten_a357_bravo'
TENANT_C = 'ten_a357_charlie'
ACTOR = 'synthetic-admin-a357@example.invalid'
ISSUER = 'synthetic-issuer-a357@example.invalid'
PAYER = 'synthetic-payer-a357@example.invalid'
VOIDER = 'synthetic-voider-a357@example.invalid'
SECRET_SENTINEL = 'SYNTHETIC-A357-SECRET-9c4e'
DEFAULT_ENTRIES = (
    ('seed-api', 'api_calls', 10, 1000, 'AUD'),
    ('seed-doc', 'documents', 2, 500, 'AUD'),
)
DEFAULT_REVERSALS = (('seed-doc', 'seed-rev-doc'),)
INVOICE_KEYS = {
    'invoice_id', 'tenant_id', 'status', 'is_overdue', 'period',
    'period_key', 'period_start', 'period_end', 'currency_code',
    'charge_amount_minor', 'reversal_amount_minor', 'net_amount_minor',
    'charge_quantity', 'reversal_quantity', 'net_quantity',
    'charge_entry_count', 'reversal_entry_count', 'entry_count',
    'by_metric', 'ledger_format', 'ledger_version', 'ledger_evaluated_at',
    'due_date', 'due_at', 'created_at', 'created_by', 'issued_at',
    'issued_by', 'paid_at', 'paid_by', 'voided_at', 'voided_by',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'invoice_id', 'action', 'actor', 'at',
    'detail',
}
MUTATION_FLAGS = {'created', 'idempotent_replay'}
DRAFT_COLUMNS = {
    'tenant_id', 'invoice_id', 'raw_state', 'period', 'period_key',
    'period_start', 'period_end', 'currency_code', 'charge_amount_minor',
    'reversal_amount_minor', 'net_amount_minor', 'charge_quantity',
    'reversal_quantity', 'net_quantity', 'charge_entry_count',
    'reversal_entry_count', 'entry_count', 'by_metric', 'ledger_format',
    'ledger_version', 'ledger_evaluated_at', 'due_date', 'due_boundary',
    'created_at', 'created_by', 'issued_at', 'issued_by', 'paid_at',
    'paid_by', 'voided_at', 'voided_by',
}
EXPECTED_BY_METRIC = {
    'api_calls': {
        'charge_amount_minor': 1000, 'reversal_amount_minor': 0,
        'net_amount_minor': 1000, 'charge_quantity': 10,
        'reversal_quantity': 0, 'net_quantity': 10, 'entry_count': 1,
    },
    'documents': {
        'charge_amount_minor': 500, 'reversal_amount_minor': -500,
        'net_amount_minor': 0, 'charge_quantity': 2,
        'reversal_quantity': -2, 'net_quantity': 0, 'entry_count': 2,
    },
    'exports': {
        'charge_amount_minor': 0, 'reversal_amount_minor': 0,
        'net_amount_minor': 0, 'charge_quantity': 0,
        'reversal_quantity': 0, 'net_quantity': 0, 'entry_count': 0,
    },
}


class MutableClock:
    def __init__(self, now):
        self.now = now
        self.calls = 0

    def __call__(self):
        self.calls += 1
        return self.now


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat(timespec='microseconds')


def build_totals(tenant=TENANT_A, *, entries=(), reversals=(), at=BASE,
                  period='month', currency_code=None):
    """Build caller-supplied A355 period_totals from a real synthetic ledger."""
    ledger = PilotBillingLedger(':memory:', now=lambda: at)
    try:
        entry_ids = {}
        for index, item in enumerate(entries):
            key, metric, quantity, amount, currency = item[:5]
            occurred = (item[5] if len(item) > 5
                        else at - timedelta(minutes=15 * (index + 1)))
            entry_ids[key] = ledger.record_charge(
                tenant, key, metric, quantity, amount, currency,
                occurred_at=occurred)['entry_id']
        for index, item in enumerate(reversals):
            target_key, reversal_key = item[:2]
            occurred = (item[2] if len(item) > 2
                        else at - timedelta(seconds=10 + index))
            ledger.reverse_charge(
                tenant, entry_ids[target_key], reversal_key,
                occurred_at=occurred)
        return ledger.period_totals(
            tenant, period=period, at=at, currency_code=currency_code)
    finally:
        ledger.close()


def all_dict_keys(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from all_dict_keys(item)
    elif isinstance(value, list):
        for item in value:
            yield from all_dict_keys(item)


class InvoiceBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / 'invoices.sqlite3'
        self.clock = MutableClock(BASE)
        self._sequence = 0

        def next_id():
            self._sequence += 1
            return 'inv_%024x' % self._sequence

        self.registry = inv.PilotInvoiceRegistry(
            self.path, now=self.clock, id_generator=next_id)
        self.addCleanup(self.registry.close)

    def advance(self, **kwargs):
        self.clock.now += timedelta(**kwargs)

    def month_totals(self, tenant=TENANT_A, *, at=BASE, currency_code=None,
                     entries=DEFAULT_ENTRIES, reversals=DEFAULT_REVERSALS):
        return build_totals(
            tenant, entries=entries, reversals=reversals, at=at,
            period='month', currency_code=currency_code)

    def day_totals(self, tenant=TENANT_A, *, day_offset=0, hour=12,
                   currency_code=None, entries=DEFAULT_ENTRIES,
                   reversals=None):
        at = BASE + timedelta(days=day_offset, hours=hour)
        if reversals is None:
            reversals = (
                (('seed-doc', 'seed-rev-day-%d' % day_offset),)
                if entries == DEFAULT_ENTRIES else ())
        return build_totals(
            tenant, entries=entries, reversals=reversals, at=at,
            period='day', currency_code=currency_code)

    def create(self, tenant=TENANT_A, totals=None, *, due_date=DUE_DATE,
               actor=ACTOR, currency_code=None, registry=None):
        if totals is None:
            totals = self.month_totals(tenant)
        return (registry or self.registry).create_draft(
            tenant, totals, due_date=due_date, actor=actor,
            currency_code=currency_code)

    def draft_base(self, created):
        return {key: created[key] for key in INVOICE_KEYS}


class InvoiceCompositionAndIdempotencyTests(InvoiceBase):
    def test_create_draft_composes_ledger_totals_idempotency_and_events(self):
        totals = self.month_totals(TENANT_A)
        totals_copy = copy.deepcopy(totals)
        self.assertEqual(totals['format'], bl.BILLING_TOTALS_FORMAT)
        self.assertEqual(totals['version'], bl.BILLING_TOTALS_VERSION)
        self.assertEqual(totals['period_key'], '2026-12')
        self.assertEqual(totals['currency_filter'], None)
        created = self.registry.create_draft(
            TENANT_A, totals, due_date=DUE_DATE, actor=ACTOR)
        self.assertEqual(totals, totals_copy)
        self.assertEqual(set(created), INVOICE_KEYS | MUTATION_FLAGS)
        self.assertIs(created['created'], True)
        self.assertIs(created['idempotent_replay'], False)
        base = self.draft_base(created)
        self.assertEqual(base, {
            'invoice_id': 'inv_' + '0' * 23 + '1',
            'tenant_id': TENANT_A,
            'status': 'draft',
            'is_overdue': False,
            'period': 'month',
            'period_key': '2026-12',
            'period_start': '2026-12-01T00:00:00.000000+00:00',
            'period_end': '2027-01-01T00:00:00.000000+00:00',
            'currency_code': 'AUD',
            'charge_amount_minor': 1500,
            'reversal_amount_minor': -500,
            'net_amount_minor': 1000,
            'charge_quantity': 12,
            'reversal_quantity': -2,
            'net_quantity': 10,
            'charge_entry_count': 2,
            'reversal_entry_count': 1,
            'entry_count': 3,
            'by_metric': EXPECTED_BY_METRIC,
            'ledger_format': bl.BILLING_TOTALS_FORMAT,
            'ledger_version': bl.BILLING_TOTALS_VERSION,
            'ledger_evaluated_at': iso(BASE),
            'due_date': DUE_DATE,
            'due_at': DUE_BOUNDARY,
            'created_at': iso(BASE),
            'created_by': ACTOR,
            'issued_at': None,
            'issued_by': None,
            'paid_at': None,
            'paid_by': None,
            'voided_at': None,
            'voided_by': None,
        })
        for field in ('issued_at', 'issued_by', 'paid_at', 'paid_by',
                      'voided_at', 'voided_by'):
            self.assertIsNone(base[field], field)
        self.assertIsInstance(base['net_amount_minor'], int)
        self.assertNotIsInstance(base['net_amount_minor'], bool)
        # Own-tenant deterministic reads.
        self.assertEqual(self.registry.get_invoice(TENANT_A, base['invoice_id']),
                         base)
        self.assertEqual(self.registry.get_draft(TENANT_A, base['invoice_id']),
                         base)
        self.assertEqual(self.registry.list_invoices(TENANT_A),
                         {'items': [base], 'count': 1})
        self.assertEqual(self.registry.list_drafts(TENANT_A),
                         {'items': [base], 'count': 1})
        self.assertIsNone(self.registry.get_invoice(
            TENANT_A, 'inv_' + 'f' * 24))
        # Append-only creation audit event (safe structural detail only).
        events = self.registry.list_events(TENANT_A)
        self.assertEqual(events['count'], 1)
        event = events['items'][0]
        self.assertEqual(set(event), EVENT_KEYS)
        self.assertEqual(event['event_id'], 1)
        self.assertEqual(event['tenant_id'], TENANT_A)
        self.assertEqual(event['invoice_id'], base['invoice_id'])
        self.assertEqual(event['action'], 'invoice_created')
        self.assertEqual(event['actor'], ACTOR)
        self.assertEqual(event['at'], iso(BASE))
        self.assertEqual(event['detail'], {
            'period': 'month',
            'period_key': '2026-12',
            'currency_code': 'AUD',
            'charge_amount_minor': 1500,
            'reversal_amount_minor': -500,
            'net_amount_minor': 1000,
            'entry_count': 3,
            'due_date': DUE_DATE,
            'due_at': DUE_BOUNDARY,
        })
        self.assertEqual(self.registry.list_events(
            TENANT_A, invoice_id=base['invoice_id']), events)
        # Exact replay of the invoice snapshot fields is idempotent even when
        # regenerated ledger provenance has a later evaluated_at / actor.
        self.advance(seconds=120)
        fresh_totals = self.month_totals(
            TENANT_A, at=BASE + timedelta(days=5))
        self.assertNotEqual(fresh_totals['evaluated_at'],
                            totals['evaluated_at'])
        replay = self.registry.create_draft(
            TENANT_A, fresh_totals, due_date=DUE_DATE,
            actor='other-synthetic-admin@example.invalid')
        self.assertEqual(set(replay), INVOICE_KEYS | MUTATION_FLAGS)
        self.assertEqual(self.draft_base(replay), base)
        self.assertIs(replay['created'], False)
        self.assertIs(replay['idempotent_replay'], True)
        self.assertEqual(len(self.registry.list_invoices(TENANT_A)['items']), 1)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 1)
        # Different snapshot or due date for the same tenant+period conflicts
        # without writing rows/events.
        changed_entries = DEFAULT_ENTRIES + (
            ('extra-export', 'exports', 1, 250, 'AUD'),)
        changed = self.month_totals(TENANT_A, entries=changed_entries)
        before_events = self.registry.list_events(TENANT_A)
        with self.assertRaises(inv.InvoiceConflictError) as caught:
            self.registry.create_draft(
                TENANT_A, changed, due_date=DUE_DATE, actor=ACTOR)
        self.assertEqual(str(caught.exception),
                         'An invoice draft already exists for this period')
        self.assertEqual(self.registry.list_events(TENANT_A), before_events)
        self.assertEqual(self.registry.list_invoices(TENANT_A)['count'], 1)
        with self.assertRaises(inv.InvoiceConflictError):
            self.registry.create_draft(
                TENANT_A, fresh_totals, due_date='2027-02-01', actor=ACTOR)
        self.assertEqual(self.registry.list_events(TENANT_A), before_events)
        self.assertEqual(self.registry.get_invoice(
            TENANT_A, base['invoice_id']), base)
        self.assertTrue(self.registry.list_events(TENANT_A)['items'][0][
            'detail']['entry_count'] == 3)


class InvoiceValidationAndCurrencyTests(InvoiceBase):
    def test_ledger_totals_validation_multi_currency_periods_secret_free(self):
        self.assertEqual(inv.CURRENCY_CODES, bl.CURRENCY_CODES)
        self.assertEqual(inv.BILLING_TOTALS_FORMAT, bl.BILLING_TOTALS_FORMAT)
        self.assertEqual(inv.BILLING_TOTALS_VERSION,
                         bl.BILLING_TOTALS_VERSION)
        multi_a = build_totals(
            TENANT_A,
            entries=(('aud-api', 'api_calls', 5, 1000, 'AUD'),
                     ('usd-exp', 'exports', 2, 750, 'USD')),
            at=BASE, period='month')
        with self.assertRaises(inv.InvoiceValidationError):
            self.registry.create_draft(
                TENANT_A, multi_a, due_date=DUE_DATE, actor=ACTOR)
        for bad_code in ('EUR', 'aud', 'XYZ', 7, True):
            with self.assertRaises(inv.InvoiceValidationError):
                self.registry.create_draft(
                    TENANT_A, multi_a, due_date=DUE_DATE, actor=ACTOR,
                    currency_code=bad_code)
        aud = self.registry.create_draft(
            TENANT_A, multi_a, due_date=DUE_DATE, actor=ACTOR,
            currency_code='AUD')
        self.assertEqual(aud['currency_code'], 'AUD')
        self.assertEqual(aud['net_amount_minor'], 1000)
        self.assertEqual(aud['by_metric']['api_calls']['net_amount_minor'],
                         1000)
        self.assertEqual(aud['by_metric']['exports']['net_amount_minor'], 0)
        with self.assertRaises(inv.InvoiceConflictError):
            self.registry.create_draft(
                TENANT_A, multi_a, due_date=DUE_DATE, actor=ACTOR,
                currency_code='USD')
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 1)
        multi_b = build_totals(
            TENANT_B,
            entries=(('aud-api', 'api_calls', 5, 1000, 'AUD'),
                     ('usd-exp', 'exports', 2, 750, 'USD')),
            at=BASE, period='month')
        usd = self.registry.create_draft(
            TENANT_B, multi_b, due_date=DUE_DATE, actor=ACTOR,
            currency_code='USD')
        self.assertEqual(usd['currency_code'], 'USD')
        self.assertEqual(usd['charge_amount_minor'], 750)
        self.assertEqual(usd['reversal_amount_minor'], 0)
        self.assertEqual(usd['net_amount_minor'], 750)
        self.assertEqual(usd['by_metric']['exports']['net_amount_minor'], 750)
        self.assertEqual(usd['by_metric']['api_calls']['net_amount_minor'], 0)
        self.assertEqual(self.registry.list_events(TENANT_B)['items'][0][
            'detail']['currency_code'], 'USD')
        # Day period totals reuse A355/A307 period_bucket bounds.
        day = self.create(totals=self.day_totals(TENANT_A, day_offset=1))
        self.assertEqual(day['period'], 'day')
        self.assertEqual(day['period_key'], '2026-12-22')
        self.assertEqual(day['period_start'],
                         '2026-12-22T00:00:00.000000+00:00')
        self.assertEqual(day['period_end'],
                         '2026-12-23T00:00:00.000000+00:00')
        self.assertEqual(day['net_amount_minor'], 1000)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 2)
        # No ledger entries: no-currency totals are rejected; a currency-
        # filtered zero summary is accepted with every integer at zero.
        zero_at = BASE + timedelta(days=5, hours=12)
        zero_unfiltered = build_totals(
            TENANT_C, entries=(), at=zero_at, period='day')
        self.assertEqual(zero_unfiltered['currencies'], {})
        with self.assertRaises(inv.InvoiceValidationError):
            self.registry.create_draft(
                TENANT_C, zero_unfiltered, due_date=DUE_DATE, actor=ACTOR)
        zero_aud = build_totals(
            TENANT_C, entries=(), at=zero_at, period='day',
            currency_code='AUD')
        zero = self.registry.create_draft(
            TENANT_C, zero_aud, due_date=DUE_DATE, actor=ACTOR)
        self.assertEqual(zero['period_key'], '2026-12-26')
        self.assertEqual(zero['currency_code'], 'AUD')
        self.assertEqual(zero['net_amount_minor'], 0)
        self.assertEqual(zero['charge_amount_minor'], 0)
        self.assertEqual(zero['reversal_amount_minor'], 0)
        self.assertEqual(zero['entry_count'], 0)
        self.assertEqual(zero['by_metric']['exports']['net_amount_minor'], 0)
        # Invalid caller-supplied ledger totals shapes/values fail safely.
        valid = self.month_totals(TENANT_C)

        def mutated(mutator):
            data = copy.deepcopy(valid)
            mutator(data)
            return data

        def summary_mutated(mutator):
            def apply(data):
                mutator(data['currencies']['AUD'])
            return mutated(apply)

        def replace_currency(code, summary):
            def apply(data):
                data['currencies'] = {code: summary}
                data['currency_count'] = 1
                data['currency_filter'] = None
            return mutated(apply)

        bad_payloads = [
            ('none', None), ('list', []), ('str', 'x'),
            ('extra-key', mutated(
                lambda d: d.__setitem__('price', SECRET_SENTINEL))),
            ('missing-key', mutated(lambda d: d.pop('period_start'))),
            ('format', mutated(lambda d: d.__setitem__('format', 'other'))),
            ('version', mutated(lambda d: d.__setitem__('version', 2))),
            ('version-bool', mutated(lambda d: d.__setitem__('version', True))),
            ('tenant', mutated(lambda d: d.__setitem__('tenant_id', TENANT_B))),
            ('tenant-secret', mutated(
                lambda d: d.__setitem__('tenant_id', SECRET_SENTINEL))),
            ('period', mutated(lambda d: d.__setitem__('period', 'week'))),
            ('period-key', mutated(
                lambda d: d.__setitem__('period_key', '2026-11'))),
            ('period-start', mutated(
                lambda d: d.__setitem__(
                    'period_start', '2026-12-01T00:00:00+00:00'))),
            ('period-end', mutated(
                lambda d: d.__setitem__(
                    'period_end', '2027-01-02T00:00:00.000000+00:00'))),
            ('evaluated', mutated(
                lambda d: d.__setitem__('evaluated_at', 'not-a-time'))),
            ('evaluated-secret', mutated(
                lambda d: d.__setitem__('evaluated_at', SECRET_SENTINEL))),
            ('currencies-type', mutated(
                lambda d: d.__setitem__('currencies', []))),
            ('currencies-empty', mutated(
                lambda d: (d.__setitem__('currencies', {}),
                           d.__setitem__('currency_count', 0)))),
            ('currency-count-two', mutated(
                lambda d: d.__setitem__('currency_count', 2))),
            ('currency-count-bool', mutated(
                lambda d: d.__setitem__('currency_count', True))),
            ('currency-code-invalid', replace_currency(
                'XYZ', copy.deepcopy(valid['currencies']['AUD']))),
            ('currency-code-lower', replace_currency(
                'aud', copy.deepcopy(valid['currencies']['AUD']))),
            ('currency-filter-mismatch', mutated(
                lambda d: d.__setitem__('currency_filter', 'USD'))),
            ('currency-filter-invalid', mutated(
                lambda d: d.__setitem__('currency_filter', 'XYZ'))),
            ('currency-filter-secret', mutated(
                lambda d: d.__setitem__('currency_filter', SECRET_SENTINEL))),
            ('currency-filter-type', mutated(
                lambda d: d.__setitem__('currency_filter', 7))),
            ('summary-extra', summary_mutated(
                lambda s: s.__setitem__('price', SECRET_SENTINEL))),
            ('summary-missing', summary_mutated(
                lambda s: s.pop('charge_amount_minor'))),
            ('charge-negative', summary_mutated(
                lambda s: s.__setitem__('charge_amount_minor', -1))),
            ('reversal-positive', summary_mutated(
                lambda s: s.__setitem__('reversal_amount_minor', 1))),
            ('net-mismatch', summary_mutated(
                lambda s: s.__setitem__('net_amount_minor', 1501))),
            ('charge-qty-negative', summary_mutated(
                lambda s: s.__setitem__('charge_quantity', -1))),
            ('reversal-qty-positive', summary_mutated(
                lambda s: s.__setitem__('reversal_quantity', 1))),
            ('net-qty-mismatch', summary_mutated(
                lambda s: s.__setitem__('net_quantity', 11))),
            ('charge-count-negative', summary_mutated(
                lambda s: s.__setitem__('charge_entry_count', -1))),
            ('entry-count-mismatch', summary_mutated(
                lambda s: s.__setitem__('entry_count', 4))),
            ('amount-bool', summary_mutated(
                lambda s: s.__setitem__('net_amount_minor', True))),
            ('amount-float', summary_mutated(
                lambda s: s.__setitem__('net_amount_minor', 1000.0))),
            ('amount-too-large', summary_mutated(
                lambda s: s.__setitem__(
                    'charge_amount_minor', inv.MAX_TOTAL_MINOR + 1))),
            ('by-metric-missing', summary_mutated(
                lambda s: s['by_metric'].pop('documents'))),
            ('by-metric-extra', summary_mutated(
                lambda s: s['by_metric'].__setitem__('unknown', {}))),
            ('by-metric-net', summary_mutated(
                lambda s: s['by_metric']['documents'].__setitem__(
                    'net_amount_minor', 1))),
            ('by-metric-extra-field', summary_mutated(
                lambda s: s['by_metric']['documents'].__setitem__(
                    'price', SECRET_SENTINEL))),
            ('by-metric-shape', summary_mutated(
                lambda s: s.__setitem__('by_metric', []))),
            ('by-metric-count', summary_mutated(
                lambda s: s['by_metric']['exports'].__setitem__(
                    'entry_count', 1))),
        ]
        for label, payload in bad_payloads:
            with self.subTest(case=label):
                with self.assertRaises(inv.InvoiceValidationError) as caught:
                    self.registry.create_draft(
                        TENANT_C, payload, due_date=DUE_DATE, actor=ACTOR)
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.registry.list_invoices(TENANT_C)['count'], 1)
        self.assertEqual(self.registry.list_events(TENANT_C)['count'], 1)
        # Strict due-date / tenant / actor validation (no mutation/echo).
        for bad_due in (None, '', '2027-1-15', '2027-01-32', '2027-02-30',
                        20270115, '9999-12-31', ' 2027-01-15',
                        SECRET_SENTINEL):
            with self.subTest(due=repr(bad_due)):
                with self.assertRaises(inv.InvoiceValidationError) as caught:
                    self.registry.create_draft(
                        TENANT_C, self.month_totals(TENANT_C),
                        due_date=bad_due, actor=ACTOR)
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_tenant in (None, '', ' ten', 'ten ', 'te n', 'te\x00n',
                           't' * 201, 7, True, ['ten'],
                           ' ' + SECRET_SENTINEL + ' '):
            with self.assertRaises(inv.InvoiceValidationError) as caught:
                self.registry.create_draft(
                    bad_tenant, self.month_totals(TENANT_C),
                    due_date=DUE_DATE, actor=ACTOR)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_actor in (None, '', ' actor', 'actor ', 'a b', 'a\x00b',
                          'a' * 255, 7, True,
                          'actor ' + SECRET_SENTINEL):
            with self.assertRaises(inv.InvoiceValidationError) as caught:
                self.registry.create_draft(
                    TENANT_C, self.month_totals(TENANT_C),
                    due_date=DUE_DATE, actor=bad_actor)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.registry.list_invoices(TENANT_C)['count'], 1)
        self.assertEqual(self.registry.list_events(TENANT_C)['count'], 1)
        for call in (
                lambda: self.registry.get_invoice(TENANT_C, SECRET_SENTINEL),
                lambda: self.registry.issue_invoice(
                    TENANT_C, SECRET_SENTINEL, actor=ACTOR),
                lambda: self.registry.pay_invoice(
                    TENANT_C, SECRET_SENTINEL, actor=ACTOR),
                lambda: self.registry.void_invoice(
                    TENANT_C, SECRET_SENTINEL, actor=ACTOR),
                lambda: self.registry.list_invoices(
                    TENANT_C, status=SECRET_SENTINEL),
                lambda: self.registry.list_events(
                    TENANT_C, invoice_id=SECRET_SENTINEL)):
            with self.assertRaises(inv.InvoiceError) as caught:
                call()
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        with self.assertRaises(TypeError):
            self.registry.create_draft(
                TENANT_C, valid, due_date=DUE_DATE, actor=ACTOR,
                reason='not accepted')


class InvoiceLifecycleTests(InvoiceBase):
    def test_lifecycle_due_overdue_boundaries_illegal_states_and_events(self):
        drafts = []
        for offset in range(4):
            created = self.create(totals=self.day_totals(
                TENANT_A, day_offset=offset), due_date=DUE_DATE)
            drafts.append(created)
        inv1, inv2, inv3, inv4 = (
            item['invoice_id'] for item in drafts)

        def state(invoice_id, tenant=TENANT_A):
            return (
                self.registry.get_invoice(tenant, invoice_id),
                self.registry.list_events(
                    tenant, invoice_id=invoice_id)['items'],
            )

        # Draft due date in the past is not overdue; issuance exact boundary
        # controls overdue; payment clears overdue.
        self.clock.now = DUE_DAY_END
        self.assertEqual(self.registry.get_invoice(TENANT_A, inv1)['status'],
                         'draft')
        self.assertIs(self.registry.get_invoice(
            TENANT_A, inv1)['is_overdue'], False)
        issued1 = self.registry.issue_invoice(TENANT_A, inv1, actor=ISSUER)
        self.assertEqual(issued1['status'], 'issued')
        self.assertEqual(issued1['issued_at'], iso(DUE_DAY_END))
        self.assertEqual(issued1['issued_by'], ISSUER)
        self.assertIs(issued1['is_overdue'], False)
        self.assertEqual(issued1['created_at'], iso(BASE))
        events = self.registry.list_events(TENANT_A, invoice_id=inv1)['items']
        self.assertEqual([event['action'] for event in events],
                         ['invoice_created', 'invoice_issued'])
        self.assertEqual(events[1]['actor'], ISSUER)
        self.assertEqual(events[1]['at'], iso(DUE_DAY_END))
        self.assertEqual(events[1]['detail'], {
            'previous_status': 'draft',
            'due_date': DUE_DATE,
            'due_at': DUE_BOUNDARY,
        })
        before = state(inv1)
        with self.assertRaises(inv.InvoiceStateError) as caught:
            self.registry.issue_invoice(TENANT_A, inv1, actor=ISSUER)
        self.assertEqual(str(caught.exception), 'Invoice is already issued')
        self.assertEqual(state(inv1), before)
        self.clock.now = DUE_END_BOUNDARY
        self.assertEqual(self.registry.get_invoice(TENANT_A, inv1)['status'],
                         'issued')
        self.assertIs(self.registry.get_invoice(
            TENANT_A, inv1)['is_overdue'], True)
        paid1 = self.registry.pay_invoice(TENANT_A, inv1, actor=PAYER)
        self.assertEqual(paid1['status'], 'paid')
        self.assertIs(paid1['is_overdue'], False)
        self.assertEqual(paid1['paid_at'], iso(DUE_END_BOUNDARY))
        self.assertEqual(paid1['paid_by'], PAYER)
        self.assertEqual(paid1['issued_at'], iso(DUE_DAY_END))
        self.assertEqual(paid1['issued_by'], ISSUER)
        events = self.registry.list_events(TENANT_A, invoice_id=inv1)['items']
        self.assertEqual([event['action'] for event in events],
                         ['invoice_created', 'invoice_issued', 'invoice_paid'])
        self.assertEqual(events[2]['detail'], {'previous_status': 'issued'})
        before = state(inv1)
        for method, message in (
                (self.registry.issue_invoice, 'Paid invoices cannot be issued'),
                (self.registry.pay_invoice, 'Invoice is already paid'),
                (self.registry.void_invoice, 'Paid invoices cannot be voided')):
            with self.assertRaises(inv.InvoiceStateError) as caught:
                method(TENANT_A, inv1, actor=ACTOR)
            self.assertEqual(str(caught.exception), message)
            self.assertEqual(state(inv1), before)
        # Late issue is immediately overdue; void from issued is terminal.
        issued2 = self.registry.issue_invoice(TENANT_A, inv2, actor=ISSUER)
        self.assertIs(issued2['is_overdue'], True)
        voided2 = self.registry.void_invoice(TENANT_A, inv2, actor=VOIDER)
        self.assertEqual(voided2['status'], 'void')
        self.assertIs(voided2['is_overdue'], False)
        self.assertEqual(voided2['issued_at'], iso(DUE_END_BOUNDARY))
        self.assertEqual(voided2['issued_by'], ISSUER)
        self.assertEqual(voided2['voided_at'], iso(DUE_END_BOUNDARY))
        self.assertEqual(voided2['voided_by'], VOIDER)
        self.assertIsNone(voided2['paid_at'])
        events = self.registry.list_events(TENANT_A, invoice_id=inv2)['items']
        self.assertEqual([event['action'] for event in events],
                         ['invoice_created', 'invoice_issued', 'invoice_voided'])
        self.assertEqual(events[2]['detail'], {'previous_status': 'issued'})
        before = state(inv2)
        for method, message in (
                (self.registry.issue_invoice, 'Void invoices cannot be issued'),
                (self.registry.pay_invoice, 'Void invoices cannot be paid'),
                (self.registry.void_invoice, 'Invoice is already void')):
            with self.assertRaises(inv.InvoiceStateError) as caught:
                method(TENANT_A, inv2, actor=ACTOR)
            self.assertEqual(str(caught.exception), message)
            self.assertEqual(state(inv2), before)
        # Draft cannot be paid; draft can be voided without issued metadata.
        before = state(inv3)
        with self.assertRaises(inv.InvoiceStateError) as caught:
            self.registry.pay_invoice(TENANT_A, inv3, actor=PAYER)
        self.assertEqual(str(caught.exception),
                         'Invoice must be issued before it can be paid')
        self.assertEqual(state(inv3), before)
        voided3 = self.registry.void_invoice(TENANT_A, inv3, actor=VOIDER)
        self.assertEqual(voided3['status'], 'void')
        self.assertIsNone(voided3['issued_at'])
        self.assertIsNone(voided3['issued_by'])
        self.assertIsNone(voided3['paid_at'])
        self.assertEqual(voided3['voided_at'], iso(DUE_END_BOUNDARY))
        self.assertEqual(voided3['voided_by'], VOIDER)
        self.assertIs(voided3['is_overdue'], False)
        events = self.registry.list_events(TENANT_A, invoice_id=inv3)['items']
        self.assertEqual([event['action'] for event in events],
                         ['invoice_created', 'invoice_voided'])
        self.assertEqual(events[1]['detail'], {'previous_status': 'draft'})
        # Issued invoice repeat issue rejected; state/events unchanged.
        self.registry.issue_invoice(TENANT_A, inv4, actor=ISSUER)
        before = state(inv4)
        with self.assertRaises(inv.InvoiceStateError) as caught:
            self.registry.issue_invoice(TENANT_A, inv4, actor=ISSUER)
        self.assertEqual(str(caught.exception), 'Invoice is already issued')
        self.assertEqual(state(inv4), before)
        # Missing and foreign ids are generic not-found without mutation.
        unknown = 'inv_' + 'f' * 24
        self.assertIsNone(self.registry.get_invoice(TENANT_A, unknown))
        for method in (self.registry.issue_invoice, self.registry.pay_invoice,
                       self.registry.void_invoice):
            with self.assertRaises(inv.InvoiceNotFoundError) as caught:
                method(TENANT_A, unknown, actor=ACTOR)
            self.assertEqual(str(caught.exception), 'Invoice not found')
        before_a = state(inv4)
        for method in (self.registry.issue_invoice, self.registry.pay_invoice,
                       self.registry.void_invoice):
            with self.assertRaises(inv.InvoiceNotFoundError) as caught:
                method(TENANT_B, inv4, actor=ACTOR)
            self.assertEqual(str(caught.exception), 'Invoice not found')
        self.assertEqual(state(inv4), before_a)
        self.assertEqual(self.registry.list_invoices(TENANT_B)['count'], 0)
        self.assertEqual(self.registry.list_events(TENANT_B)['count'], 0)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 10)
        self.assertEqual(self.registry.list_events(
            TENANT_A, invoice_id=unknown)['count'], 0)
        self.assertEqual(inv.INVOICE_STATUSES,
                         ('draft', 'issued', 'paid', 'void'))
        self.assertEqual(inv.EVENT_ACTIONS, (
            'invoice_created', 'invoice_issued', 'invoice_paid',
            'invoice_voided'))
        self.assertEqual(inv.ALLOWED_TRANSITIONS, {
            'draft': ('issued', 'void'),
            'issued': ('paid', 'void'),
            'paid': (),
            'void': (),
        })
        for name in ('PilotInvoiceRegistry', 'InvoiceRegistry',
                     'PilotInvoiceStore', 'InvoiceError',
                     'InvoiceValidationError', 'InvoiceNotFoundError',
                     'InvoiceStateError', 'InvoiceConflictError',
                     'InvoiceStorageError', 'INVOICE_STATUSES',
                     'EVENT_ACTIONS', 'ALLOWED_TRANSITIONS'):
            self.assertIn(name, inv.__all__)
        self.assertIs(inv.InvoiceRegistry, inv.PilotInvoiceRegistry)
        self.assertIs(inv.PilotInvoiceStore, inv.PilotInvoiceRegistry)
        self.assertIs(inv.PilotInvoiceRegistry.issue_draft,
                      inv.PilotInvoiceRegistry.issue_invoice)
        self.assertIs(inv.PilotInvoiceRegistry.mark_paid,
                      inv.PilotInvoiceRegistry.pay_invoice)
        self.assertIs(inv.PilotInvoiceRegistry.mark_invoice_paid,
                      inv.PilotInvoiceRegistry.pay_invoice)
        self.assertIs(inv.PilotInvoiceRegistry.void_draft,
                      inv.PilotInvoiceRegistry.void_invoice)
        self.assertIs(inv.PilotInvoiceRegistry.get_draft,
                      inv.PilotInvoiceRegistry.get_invoice)
        self.assertIs(inv.PilotInvoiceRegistry.list_drafts,
                      inv.PilotInvoiceRegistry.list_invoices)


class InvoiceListFilterAndTenantTests(InvoiceBase):
    def test_list_filters_pagination_ordering_currency_and_tenant_scope(self):
        self.clock.now = BASE
        a1 = self.create(
            totals=self.day_totals(TENANT_A, day_offset=0), due_date=DUE_DATE)
        self.registry.issue_invoice(TENANT_A, a1['invoice_id'], actor=ISSUER)
        self.advance(seconds=1)
        usd_entries = (('usd-export', 'exports', 1, 750, 'USD'),)
        usd_totals = build_totals(
            TENANT_A, entries=usd_entries,
            at=BASE + timedelta(days=1, hours=12), period='day')
        a2 = self.create(totals=usd_totals, due_date=DUE_DATE)
        self.advance(seconds=1)
        a3 = self.create(
            totals=self.day_totals(TENANT_A, day_offset=2), due_date=DUE_DATE)
        self.registry.issue_invoice(TENANT_A, a3['invoice_id'], actor=ISSUER)
        self.registry.pay_invoice(TENANT_A, a3['invoice_id'], actor=PAYER)
        self.advance(seconds=1)
        a4 = self.create(
            totals=self.day_totals(TENANT_A, day_offset=3), due_date=DUE_DATE)
        self.registry.issue_invoice(TENANT_A, a4['invoice_id'], actor=ISSUER)
        self.advance(seconds=1)
        a5 = self.create(
            totals=self.day_totals(TENANT_A, day_offset=4), due_date=DUE_DATE)
        self.registry.void_invoice(TENANT_A, a5['invoice_id'], actor=VOIDER)
        self.clock.now = DUE_END_BOUNDARY
        id1, id2, id3, id4, id5 = (
            item['invoice_id'] for item in (a1, a2, a3, a4, a5))

        def listed_ids(**kwargs):
            return [item['invoice_id']
                    for item in self.registry.list_invoices(
                        TENANT_A, **kwargs)['items']]

        all_result = self.registry.list_invoices(TENANT_A)
        self.assertEqual(all_result['count'], 5)
        self.assertEqual([item['invoice_id'] for item in all_result['items']],
                         [id5, id4, id3, id2, id1])
        self.assertEqual(all_result['items'], [
            self.registry.get_invoice(TENANT_A, invoice_id)
            for invoice_id in (id5, id4, id3, id2, id1)])
        a2_item = self.registry.get_invoice(TENANT_A, id2)
        self.assertEqual(a2_item['currency_code'], 'USD')
        self.assertEqual(a2_item['net_amount_minor'], 750)
        self.assertEqual(a2_item['by_metric']['exports']['net_amount_minor'],
                         750)
        self.assertIs(self.registry.get_invoice(
            TENANT_A, id1)['is_overdue'], True)
        self.assertIs(self.registry.get_invoice(
            TENANT_A, id4)['is_overdue'], True)
        self.assertIs(self.registry.get_invoice(
            TENANT_A, id2)['is_overdue'], False)
        self.assertIs(self.registry.get_invoice(
            TENANT_A, id3)['is_overdue'], False)
        self.assertIs(self.registry.get_invoice(
            TENANT_A, id5)['is_overdue'], False)
        self.assertEqual(listed_ids(status='draft'), [id2])
        self.assertEqual(listed_ids(status='issued'), [id4, id1])
        self.assertEqual(listed_ids(status='paid'), [id3])
        self.assertEqual(listed_ids(status='void'), [id5])
        self.assertEqual(listed_ids(overdue=True), [id4, id1])
        self.assertEqual(listed_ids(overdue=False), [id5, id3, id2])
        self.assertEqual(listed_ids(currency_code='USD'), [id2])
        self.assertEqual(listed_ids(currency_code='AUD'),
                         [id5, id4, id3, id1])
        self.assertEqual(listed_ids(currency_code='EUR'), [])
        self.assertEqual(listed_ids(status='issued', overdue=True,
                                    currency_code='AUD'), [id4, id1])
        self.assertEqual(listed_ids(status='issued', overdue=False), [])
        self.assertEqual(listed_ids(limit=2, offset=0), [id5, id4])
        self.assertEqual(listed_ids(limit=2, offset=2), [id3, id2])
        self.assertEqual(listed_ids(limit=2, offset=4), [id1])
        self.assertEqual(listed_ids(limit=2, offset=10), [])
        self.assertEqual(listed_ids(limit=1, offset=1), [id4])
        for kwargs in (
                {'status': 'active'}, {'status': 'DRAFT'}, {'status': 7},
                {'overdue': 1}, {'overdue': 'true'},
                {'currency_code': 'aud'}, {'currency_code': 'XYZ'},
                {'currency_code': 7}, {'limit': 0}, {'limit': 501},
                {'limit': True}, {'limit': 1.5}, {'offset': -1},
                {'offset': 100001}, {'offset': True}):
            with self.subTest(query=kwargs):
                with self.assertRaises(inv.InvoiceValidationError):
                    self.registry.list_invoices(TENANT_A, **kwargs)
        # Same period key is independent per tenant; foreign tenant sees
        # nothing and its lifecycle cannot mutate own-tenant rows.
        totals_b = build_totals(
            TENANT_B, entries=DEFAULT_ENTRIES, reversals=DEFAULT_REVERSALS,
            at=BASE + timedelta(hours=12), period='day')
        created_b = self.registry.create_draft(
            TENANT_B, totals_b, due_date=DUE_DATE, actor=ACTOR)
        self.assertEqual(created_b['period_key'], '2026-12-21')
        self.assertIs(created_b['created'], True)
        self.assertEqual(self.registry.list_invoices(TENANT_A)['count'], 5)
        self.assertEqual(self.registry.list_invoices(TENANT_B)['count'], 1)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 10)
        self.assertEqual(self.registry.list_events(TENANT_B)['count'], 1)
        self.assertEqual(self.registry.list_invoices(TENANT_C)['count'], 0)
        self.assertEqual(self.registry.list_events(TENANT_C)['count'], 0)


class InvoiceIsolationPersistenceTests(InvoiceBase):
    def test_tenant_isolation_same_ids_private_persistence_triggers_queries(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'nested' / 'invoices.sqlite3'
            clock = MutableClock(BASE)
            same_id = 'inv_' + '1' * 24

            def constant_id():
                return same_id

            registry = inv.PilotInvoiceRegistry(
                path, now=clock, id_generator=constant_id)
            try:
                self.assertEqual(
                    stat.S_IMODE(path.stat().st_mode), 0o600)
                self.assertEqual(
                    stat.S_IMODE(path.parent.stat().st_mode), 0o700)
                totals_a = build_totals(
                    TENANT_A, entries=DEFAULT_ENTRIES,
                    reversals=DEFAULT_REVERSALS,
                    at=BASE + timedelta(hours=12), period='day')
                totals_b = build_totals(
                    TENANT_B, entries=DEFAULT_ENTRIES,
                    reversals=DEFAULT_REVERSALS,
                    at=BASE + timedelta(hours=12), period='day')
                created_a = registry.create_draft(
                    TENANT_A, totals_a, due_date=DUE_DATE, actor=ACTOR)
                created_b = registry.create_draft(
                    TENANT_B, totals_b, due_date=DUE_DATE, actor=ACTOR)
                self.assertEqual(created_a['invoice_id'], same_id)
                self.assertEqual(created_b['invoice_id'], same_id)
                self.assertEqual(created_a['period_key'], '2026-12-21')
                self.assertEqual(created_b['period_key'], '2026-12-21')
                # Exhausted deterministic id generator is safe: no extra row
                # or event, existing snapshot unchanged.
                before_a = (
                    registry.get_invoice(TENANT_A, same_id),
                    registry.list_events(TENANT_A)['items'],
                )
                with self.assertRaises(inv.InvoiceStorageError) as caught:
                    registry.create_draft(
                        TENANT_A,
                        build_totals(
                            TENANT_A, entries=DEFAULT_ENTRIES,
                            reversals=DEFAULT_REVERSALS,
                            at=BASE + timedelta(days=1, hours=12),
                            period='day'),
                        due_date=DUE_DATE, actor=ACTOR)
                self.assertEqual(str(caught.exception),
                                 'Could not allocate invoice id')
                self.assertEqual(before_a, (
                    registry.get_invoice(TENANT_A, same_id),
                    registry.list_events(TENANT_A)['items'],
                ))
                self.assertEqual(registry.list_invoices(TENANT_A)['count'], 1)
                self.assertEqual(registry.list_events(TENANT_A)['count'], 1)
                # Tenant lists/events are strictly scoped even with identical
                # invoice_id and period_key.
                self.assertEqual(
                    [item['tenant_id'] for item in registry.list_invoices(
                        TENANT_A)['items']], [TENANT_A])
                self.assertEqual(
                    [item['tenant_id'] for item in registry.list_invoices(
                        TENANT_B)['items']], [TENANT_B])
                issued_a = registry.issue_invoice(
                    TENANT_A, same_id, actor=ISSUER)
                self.assertEqual(issued_a['tenant_id'], TENANT_A)
                self.assertEqual(issued_a['status'], 'issued')
                self.assertEqual(
                    registry.get_invoice(TENANT_B, same_id)['status'],
                    'draft')
                self.assertEqual(registry.list_events(TENANT_B)['count'], 1)
                self.assertIsNone(registry.get_invoice(TENANT_C, same_id))
                for method in (registry.issue_invoice, registry.pay_invoice,
                               registry.void_invoice):
                    with self.assertRaises(inv.InvoiceNotFoundError) as caught:
                        method(TENANT_C, same_id, actor=ACTOR)
                    self.assertEqual(str(caught.exception),
                                     'Invoice not found')
                with self.assertRaises(inv.InvoiceStateError):
                    registry.pay_invoice(TENANT_B, same_id, actor=PAYER)
                self.assertEqual(registry.get_invoice(
                    TENANT_B, same_id)['status'], 'draft')
                self.assertEqual(registry.get_invoice(
                    TENANT_A, same_id)['status'], 'issued')
                events_a = registry.list_events(TENANT_A)['items']
                events_b = registry.list_events(TENANT_B)['items']
                self.assertEqual([item['tenant_id'] for item in events_a],
                                 [TENANT_A, TENANT_A])
                self.assertEqual([item['action'] for item in events_a],
                                 ['invoice_created', 'invoice_issued'])
                self.assertEqual([item['tenant_id'] for item in events_b],
                                 [TENANT_B])
                self.assertEqual(events_b[0]['action'], 'invoice_created')
            finally:
                registry.close()
            # Private persistence across reopen and idempotent close.
            with inv.PilotInvoiceRegistry(path, now=lambda: BASE) as reopened:
                self.assertIsInstance(reopened, inv.InvoiceRegistry)
                self.assertIsInstance(reopened, inv.PilotInvoiceStore)
                self.assertEqual(
                    reopened.get_invoice(TENANT_A, same_id)['status'],
                    'issued')
                self.assertEqual(
                    reopened.get_invoice(TENANT_B, same_id)['status'],
                    'draft')
                self.assertEqual(
                    reopened.list_invoices(TENANT_A)['count'], 1)
                self.assertEqual(
                    reopened.list_events(TENANT_A)['count'], 2)
                self.assertEqual(
                    reopened.list_events(TENANT_B)['count'], 1)
                reopened.close()
                reopened.close()
                for call in (
                        lambda: reopened.get_invoice(TENANT_A, same_id),
                        lambda: reopened.list_invoices(TENANT_A),
                        lambda: reopened.list_events(TENANT_A),
                        lambda: reopened.create_draft(
                            TENANT_A, totals_a, due_date=DUE_DATE,
                            actor=ACTOR),
                        lambda: reopened.issue_invoice(
                            TENANT_A, 'inv_' + 'f' * 24, actor=ACTOR)):
                    with self.assertRaises(inv.InvoiceStorageError) as caught:
                        call()
                    self.assertEqual(str(caught.exception),
                                     'Invoice storage unavailable')
            # Schema safety and append-only/immutable triggers.
            with sqlite3.connect(path) as db:
                columns = {
                    row[1] for row in db.execute(
                        'PRAGMA table_info(pilot_invoice_drafts)')}
                self.assertEqual(columns, DRAFT_COLUMNS)
                event_columns = {
                    row[1] for row in db.execute(
                        'PRAGMA table_info(pilot_invoice_events)')}
                self.assertEqual(event_columns, {
                    'event_id', 'tenant_id', 'invoice_id', 'action',
                    'actor', 'at', 'detail',
                })
                forbidden_columns = (
                    'password', 'secret', 'token', 'cookie', 'email',
                    'contact', 'phone', 'address', 'note', 'reason',
                    'price', 'tax', 'discount', 'rate', 'fx', 'conversion',
                    'card', 'bank', 'payment_method', 'customer',
                    'licence', 'license')
                for column in columns | event_columns:
                    lowered = column.lower()
                    for marker in forbidden_columns:
                        self.assertNotIn(marker, lowered)
                for statement, params in (
                        ('DELETE FROM pilot_invoice_drafts'
                         ' WHERE tenant_id=? AND invoice_id=?',
                         (TENANT_A, same_id)),
                        ('UPDATE pilot_invoice_drafts'
                         ' SET net_amount_minor=0'
                         ' WHERE tenant_id=? AND invoice_id=?',
                         (TENANT_A, same_id)),
                        ("UPDATE pilot_invoice_drafts SET raw_state='void'"
                         ' WHERE tenant_id=? AND invoice_id=?',
                         (TENANT_A, same_id)),
                        ("UPDATE pilot_invoice_drafts SET raw_state='paid'"
                         ' WHERE tenant_id=? AND invoice_id=?',
                         (TENANT_B, same_id)),
                        ("UPDATE pilot_invoice_drafts SET created_by='x'"
                         ' WHERE tenant_id=? AND invoice_id=?',
                         (TENANT_A, same_id)),
                        ('DELETE FROM pilot_invoice_events'
                         ' WHERE tenant_id=?', (TENANT_A,)),
                        ("UPDATE pilot_invoice_events SET actor='x'"
                         ' WHERE tenant_id=?', (TENANT_A,))):
                    with self.assertRaises(sqlite3.DatabaseError):
                        db.execute(statement, params)
                self.assertEqual(db.execute(
                    'SELECT raw_state, net_amount_minor, created_by'
                    ' FROM pilot_invoice_drafts'
                    ' WHERE tenant_id=? AND invoice_id=?',
                    (TENANT_A, same_id)).fetchone(),
                    ('issued', 1000, ACTOR))
                self.assertEqual(db.execute(
                    'SELECT COUNT(*) FROM pilot_invoice_events'
                    ' WHERE tenant_id=?', (TENANT_A,)).fetchone()[0], 2)
            raw = path.read_bytes().lower()
            self.assertNotIn(SECRET_SENTINEL.lower().encode(), raw)
            for marker in (b'password', b'secret', b'contact_email',
                           b'payment_method', b'price'):
                self.assertNotIn(marker, raw)
        # In-memory context manager and closed-store failures.
        with inv.PilotInvoiceRegistry(
                ':memory:', now=MutableClock(BASE)) as mem:
            created = mem.create_draft(
                TENANT_A, self.month_totals(TENANT_A), due_date=DUE_DATE,
                actor=ACTOR)
            self.assertIs(created['created'], True)
            self.assertEqual(mem.list_invoices(TENANT_A)['count'], 1)
        for call in (
                lambda: mem.get_invoice(TENANT_A, created['invoice_id']),
                lambda: mem.list_invoices(TENANT_A),
                lambda: mem.list_events(TENANT_A),
                lambda: mem.create_draft(
                    TENANT_A, self.month_totals(TENANT_A),
                    due_date=DUE_DATE, actor=ACTOR),
                lambda: mem.issue_invoice(
                    TENANT_A, created['invoice_id'], actor=ACTOR)):
            with self.assertRaises(inv.InvoiceStorageError) as caught:
                call()
            self.assertEqual(str(caught.exception),
                             'Invoice storage unavailable')


class InvoiceValidationClockImportTests(InvoiceBase):
    def test_constructor_clock_query_errors_and_import_hygiene(self):
        created = self.create()
        invoice_id = created['invoice_id']

        def state():
            return (
                self.registry.get_invoice(TENANT_A, invoice_id),
                self.registry.list_events(TENANT_A)['items'],
            )

        before = state()
        for bad_now in (42, 'clock', []):
            with self.assertRaises(inv.InvoiceValidationError):
                inv.PilotInvoiceRegistry(':memory:', now=bad_now)
        for bad_gen in (42, 'gen', []):
            with self.assertRaises(inv.InvoiceValidationError):
                inv.PilotInvoiceRegistry(
                    ':memory:', now=lambda: BASE, id_generator=bad_gen)
        with self.assertRaises(inv.InvoiceValidationError):
            inv.PilotInvoiceRegistry(None)
        bad_dir = self.root / 'as_directory'
        bad_dir.mkdir(mode=0o700)
        with self.assertRaises(inv.InvoiceStorageError):
            inv.PilotInvoiceRegistry(bad_dir)
        # Invalid tenant/id/actor/list query inputs fail safely without
        # mutating or echoing raw values.
        for tenant in (None, '', ' ten', 'ten ', 'te n', 'te\x00n',
                       't' * 201, 7, True, ['ten'],
                       ' ' + SECRET_SENTINEL + ' '):
            for call in (
                    lambda t=tenant: self.registry.get_invoice(t, invoice_id),
                    lambda t=tenant: self.registry.list_invoices(t),
                    lambda t=tenant: self.registry.list_events(t),
                    lambda t=tenant: self.registry.issue_invoice(
                        t, invoice_id, actor=ACTOR),
                    lambda t=tenant: self.registry.pay_invoice(
                        t, invoice_id, actor=ACTOR),
                    lambda t=tenant: self.registry.void_invoice(
                        t, invoice_id, actor=ACTOR)):
                with self.assertRaises(inv.InvoiceValidationError) as caught:
                    call()
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(state(), before)
        bad_ids = (None, '', ' inv', 'inv ', 'bad id', 'i' * 201, 3, True,
                   'inv_' + 'g' * 24, 'inv_bad ' + SECRET_SENTINEL)
        for bad_id in bad_ids:
            calls = [
                lambda i=bad_id: self.registry.get_invoice(TENANT_A, i),
                lambda i=bad_id: self.registry.issue_invoice(
                    TENANT_A, i, actor=ACTOR),
                lambda i=bad_id: self.registry.pay_invoice(
                    TENANT_A, i, actor=ACTOR),
                lambda i=bad_id: self.registry.void_invoice(
                    TENANT_A, i, actor=ACTOR),
            ]
            if bad_id is not None:
                calls.append(
                    lambda i=bad_id: self.registry.list_events(
                        TENANT_A, invoice_id=i))
            for call in calls:
                with self.assertRaises(inv.InvoiceValidationError) as caught:
                    call()
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(state(), before)
        self.assertEqual(self.registry.list_events(
            TENANT_A, invoice_id=None)['count'], 1)
        for actor in (None, '', ' actor', 'actor ', 'a b', 'a\x00b',
                      'a' * 255, 7, True,
                      'actor ' + SECRET_SENTINEL):
            for call in (
                    lambda a=actor: self.registry.create_draft(
                        TENANT_B, self.month_totals(TENANT_B),
                        due_date=DUE_DATE, actor=a),
                    lambda a=actor: self.registry.issue_invoice(
                        TENANT_A, invoice_id, actor=a),
                    lambda a=actor: self.registry.pay_invoice(
                        TENANT_A, invoice_id, actor=a),
                    lambda a=actor: self.registry.void_invoice(
                        TENANT_A, invoice_id, actor=a)):
                with self.assertRaises(inv.InvoiceValidationError) as caught:
                    call()
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(state(), before)
        self.assertEqual(self.registry.list_invoices(TENANT_B)['count'], 0)
        self.assertEqual(self.registry.list_events(TENANT_B)['count'], 0)
        for kwargs in (
                {'limit': 0}, {'limit': 501}, {'limit': True},
                {'limit': 1.5}, {'offset': -1}, {'offset': 100001},
                {'offset': True}):
            with self.assertRaises(inv.InvoiceValidationError):
                self.registry.list_events(TENANT_A, **kwargs)
        for call in (
                lambda: self.registry.issue_invoice(
                    TENANT_A, invoice_id, actor=ACTOR, reason='x'),
                lambda: self.registry.list_invoices(TENANT_A, note='x')):
            with self.assertRaises(TypeError):
                call()
        self.assertEqual(state(), before)
        # Bad clocks/id generators always fail closed with secret-free errors.
        valid_totals = self.month_totals(TENANT_A)
        bad_clocks = (
            lambda: (_ for _ in ()).throw(RuntimeError(SECRET_SENTINEL)),
            lambda: datetime(2026, 12, 21, 0, 0),
            lambda: float('nan'),
            lambda: SECRET_SENTINEL,
        )
        for bad_clock in bad_clocks:
            bad = inv.PilotInvoiceRegistry(':memory:', now=bad_clock)
            try:
                with self.assertRaises(inv.InvoiceError) as caught:
                    bad.create_draft(
                        TENANT_A, valid_totals, due_date=DUE_DATE,
                        actor=ACTOR)
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
            finally:
                bad.close()
        bad_generators = (
            lambda: (_ for _ in ()).throw(RuntimeError(SECRET_SENTINEL)),
            lambda: SECRET_SENTINEL,
            lambda: 'inv_bad',
            lambda: 123,
            lambda: None,
        )
        for bad_generator in bad_generators:
            bad = inv.PilotInvoiceRegistry(
                ':memory:', now=lambda: BASE, id_generator=bad_generator)
            try:
                with self.assertRaises(inv.InvoiceError) as caught:
                    bad.create_draft(
                        TENANT_A, valid_totals, due_date=DUE_DATE,
                        actor=ACTOR)
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
            finally:
                bad.close()
        # Import guard, error hierarchy and no invented price/payment fields.
        path = Path(inv.__file__)
        tree = ast.parse(path.read_text(encoding='utf-8'))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(
                    alias.name.split('.')[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split('.')[0])
        allowed = {
            '__future__', 'datetime', 'json', 'math', 'pathlib', 're',
            'secrets', 'sqlite3', 'threading', 'time',
            'pilot_billing_ledger', 'pilot_usage_metering', 'tenant_auth',
        }
        self.assertLessEqual(imported, allowed, imported - allowed)
        for error_type in (
                inv.InvoiceValidationError, inv.InvoiceNotFoundError,
                inv.InvoiceStateError, inv.InvoiceConflictError,
                inv.InvoiceStorageError):
            self.assertTrue(issubclass(error_type, inv.InvoiceError))
            self.assertTrue(issubclass(error_type, ValueError))
        self.assertIs(inv.PilotInvoiceRegistry.issue_draft,
                      inv.PilotInvoiceRegistry.issue_invoice)
        self.assertEqual(inv.INVOICE_FORMAT,
                         'atlasiq-pilot-invoice-draft')
        self.assertEqual(inv.INVOICE_VERSION, 1)
        self.assertIn('NOT YET READY FOR PILOTS', inv.__doc__)
        events = self.registry.list_events(TENANT_A)
        forbidden = {
            'price', 'unit_price', 'rate', 'tax', 'discount', 'fx',
            'conversion', 'pricing', 'payment_method', 'card_number',
            'bank_account', 'customer', 'licence', 'license',
        }
        for payload in (created, self.draft_base(created), events,
                        self.registry.list_invoices(TENANT_A)):
            lowered_keys = {key.lower() for key in all_dict_keys(payload)}
            self.assertFalse(lowered_keys & forbidden,
                             lowered_keys & forbidden)
        self.assertEqual(state(), before)


if __name__ == '__main__':
    unittest.main()
