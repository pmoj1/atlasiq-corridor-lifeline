"""A366 deterministic synthetic tests for tenant cost-centre budget registry.

Disposable temp SQLite/in-memory fixtures, injected clocks/id generators and
synthetic tenants/sites/actors/caps/postings only. No real customers, payments,
card/bank data, prices, network/provider/email/deployment calls or secrets are
used. Proves caller-supplied integer minor-unit caps/spend, A355 currency
allowlist/A307 monthly bucket composition, idempotent spend postings,
cap-utilisation/over-cap detection, injected-clock periods, strict tenant
isolation, immutable records/postings, append-only audit history, private
persistence and secret-free errors.
"""
import ast
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline import pilot_billing_ledger as bl
from corridor_lifeline import pilot_cost_centres as cc
from corridor_lifeline import pilot_usage_metering as usage

BASE = datetime(2026, 12, 21, 0, 0, 0, tzinfo=timezone.utc)
TENANT_A = 'ten_a366_alpha'
TENANT_B = 'ten_a366_bravo'
TENANT_C = 'ten_a366_charlie'
ACTOR = 'synthetic-admin-a366@example.invalid'
ACTOR_TWO = 'synthetic-poster-a366@example.invalid'
SECRET_SENTINEL = 'SYNTHETIC-A366-SECRET-4f7a'
COST_CENTRE_KEYS = {
    'cost_centre_id', 'tenant_id', 'label', 'site_label', 'currency_code',
    'monthly_cap_minor', 'created_at', 'created_by',
}
POSTING_KEYS = {
    'posting_id', 'tenant_id', 'cost_centre_id', 'idempotency_key',
    'period_key', 'period_start', 'period_end', 'currency_code',
    'amount_minor', 'posted_at', 'posted_by',
}
EVENT_KEYS = {
    'event_id', 'tenant_id', 'cost_centre_id', 'action', 'actor', 'at',
    'detail',
}
STATUS_KEYS = {
    'tenant_id', 'cost_centre_id', 'label', 'site_label', 'currency_code',
    'monthly_cap_minor', 'period', 'period_key', 'period_start', 'period_end',
    'posting_count', 'spent_minor', 'remaining_minor', 'over_cap_minor',
    'is_over_cap', 'is_at_cap', 'within_cap', 'result',
    'utilisation_basis_points', 'utilisation_percent', 'evaluated_at',
}
HELPER_KEYS = {
    'monthly_cap_minor', 'spent_minor', 'remaining_minor', 'over_cap_minor',
    'is_over_cap', 'is_at_cap', 'within_cap', 'result',
    'utilisation_basis_points', 'utilisation_percent',
}
CENTRE_COLUMNS = {
    'tenant_id', 'cost_centre_id', 'label', 'label_key', 'site_label',
    'currency_code', 'monthly_cap_minor', 'created_at', 'created_by',
}
POSTING_COLUMNS = {
    'tenant_id', 'posting_id', 'cost_centre_id', 'idempotency_key',
    'period_key', 'period_start', 'period_end', 'currency_code',
    'amount_minor', 'posted_at', 'posted_by',
}
EVENT_COLUMNS = {
    'event_id', 'tenant_id', 'cost_centre_id', 'action', 'actor', 'at',
    'detail',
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


def all_dict_keys(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from all_dict_keys(item)
    elif isinstance(value, list):
        for item in value:
            yield from all_dict_keys(item)


class CostCentreBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / 'costs.sqlite3'
        self.clock = MutableClock(BASE)
        self._sequence = {'cc_': 0, 'csp_': 0}

        def next_id(prefix):
            self._sequence[prefix] += 1
            return prefix + '%024x' % self._sequence[prefix]

        self.registry = cc.PilotCostCentreRegistry(
            self.path, now=self.clock, id_generator=next_id)
        self.addCleanup(self.registry.close)

    def advance(self, seconds=1):
        self.clock.now += timedelta(seconds=seconds)

    def create(self, tenant=TENANT_A, *, label='ops_alpha',
               site_label='site_alpha', currency_code='AUD',
               monthly_cap_minor=10000, actor=ACTOR, registry=None):
        return (registry or self.registry).create_cost_centre(
            tenant, label=label, site_label=site_label,
            currency_code=currency_code,
            monthly_cap_minor=monthly_cap_minor, actor=actor)

    def post(self, cost_centre_id, *, tenant=TENANT_A,
             idempotency_key='post-1', period_key='2026-12',
             amount_minor=2500, actor=ACTOR, registry=None):
        return (registry or self.registry).post_spend(
            tenant, cost_centre_id, idempotency_key=idempotency_key,
            period_key=period_key, amount_minor=amount_minor, actor=actor)


class CostCentreCreationTests(CostCentreBase):
    def test_create_list_events_duplicates_aliases_and_composition(self):
        first = self.create()
        self.assertEqual(set(first), COST_CENTRE_KEYS)
        self.assertEqual(first, {
            'cost_centre_id': 'cc_' + '0' * 23 + '1',
            'tenant_id': TENANT_A,
            'label': 'ops_alpha',
            'site_label': 'site_alpha',
            'currency_code': 'AUD',
            'monthly_cap_minor': 10000,
            'created_at': iso(BASE),
            'created_by': ACTOR,
        })
        self.assertIsInstance(first['monthly_cap_minor'], int)
        self.assertNotIsInstance(first['monthly_cap_minor'], bool)
        self.assertEqual(self.registry.get_cost_centre(
            TENANT_A, first['cost_centre_id']), first)
        self.assertIsNone(self.registry.get_cost_centre(
            TENANT_A, 'cc_' + 'f' * 24))
        self.assertEqual(self.registry.list_cost_centres(TENANT_A),
                         {'items': [first], 'count': 1})
        events = self.registry.list_events(TENANT_A)
        self.assertEqual(events['count'], 1)
        event = events['items'][0]
        self.assertEqual(set(event), EVENT_KEYS)
        self.assertEqual(event['event_id'], 1)
        self.assertEqual(event['tenant_id'], TENANT_A)
        self.assertEqual(event['cost_centre_id'], first['cost_centre_id'])
        self.assertEqual(event['action'], 'cost_centre_created')
        self.assertEqual(event['actor'], ACTOR)
        self.assertEqual(event['at'], iso(BASE))
        self.assertEqual(event['detail'], {
            'label': 'ops_alpha',
            'site_label': 'site_alpha',
            'currency_code': 'AUD',
            'monthly_cap_minor': 10000,
        })
        self.assertEqual(self.registry.list_events(
            TENANT_A, cost_centre_id=first['cost_centre_id']), events)
        self.assertEqual(self.registry.list_history(
            TENANT_A, cost_centre_id=first['cost_centre_id']), events)
        self.assertEqual(self.registry.list_events(
            TENANT_A, action='cost_centre_created'), events)
        self.assertEqual(self.registry.list_events(
            TENANT_A, action='spend_posted'), {'items': [], 'count': 0})
        # Additional records with deterministic ordering/filter behavior.
        self.advance(seconds=5)
        second = self.create(
            label='Maintenance_West', site_label='site_bravo',
            currency_code='USD', monthly_cap_minor=50000)
        self.assertEqual(second['cost_centre_id'], 'cc_' + '0' * 23 + '2')
        self.assertEqual(second['created_at'], iso(self.clock.now))
        third = self.create(
            label='zeta_ops', site_label='site_alpha',
            currency_code='AUD', monthly_cap_minor=20000)
        self.assertEqual(third['cost_centre_id'], 'cc_' + '0' * 23 + '3')
        listed = self.registry.list_cost_centres(TENANT_A)
        self.assertEqual(listed['count'], 3)
        self.assertEqual([item['cost_centre_id'] for item in listed['items']],
                         [second['cost_centre_id'], first['cost_centre_id'],
                          third['cost_centre_id']])
        self.assertEqual([item['label'] for item in listed['items']],
                         ['Maintenance_West', 'ops_alpha', 'zeta_ops'])
        self.assertEqual(
            [item['cost_centre_id'] for item in self.registry.list_cost_centres(
                TENANT_A, site_label='site_alpha')['items']],
            [first['cost_centre_id'], third['cost_centre_id']])
        self.assertEqual(
            [item['cost_centre_id'] for item in self.registry.list_cost_centres(
                TENANT_A, currency_code='USD')['items']],
            [second['cost_centre_id']])
        self.assertEqual(
            [item['cost_centre_id'] for item in self.registry.list_cost_centres(
                TENANT_A, site_label='site_bravo',
                currency_code='USD')['items']],
            [second['cost_centre_id']])
        self.assertEqual(
            self.registry.list_cost_centres(
                TENANT_A, site_label='site_bravo',
                currency_code='AUD')['count'], 0)
        self.assertEqual(
            [item['cost_centre_id'] for item in self.registry.list_cost_centres(
                TENANT_A, limit=2, offset=0)['items']],
            [second['cost_centre_id'], first['cost_centre_id']])
        self.assertEqual(
            [item['cost_centre_id'] for item in self.registry.list_cost_centres(
                TENANT_A, limit=2, offset=1)['items']],
            [first['cost_centre_id'], third['cost_centre_id']])
        self.assertEqual(
            [item['cost_centre_id'] for item in self.registry.list_cost_centres(
                TENANT_A, limit=1, offset=2)['items']],
            [third['cost_centre_id']])
        # Duplicate label per tenant is casefolded and writes no row/event.
        before_events = self.registry.list_events(TENANT_A)
        for duplicate in ('ops_alpha', 'OPS_ALPHA', 'Maintenance_West'):
            with self.subTest(duplicate=duplicate):
                with self.assertRaises(cc.CostCentreConflictError) as caught:
                    self.create(label=duplicate)
                self.assertEqual(str(caught.exception),
                                 'A cost centre with this label already exists')
        self.assertEqual(self.registry.list_events(TENANT_A), before_events)
        self.assertEqual(self.registry.list_cost_centres(TENANT_A)['count'], 3)
        # Same label/ids are independent in another tenant.
        foreign = self.create(
            TENANT_B, label='ops_alpha', site_label='site_foreign',
            currency_code='NZD', monthly_cap_minor=777)
        self.assertEqual(foreign['cost_centre_id'], 'cc_' + '0' * 23 + '4')
        self.assertEqual(foreign['tenant_id'], TENANT_B)
        self.assertEqual(self.registry.get_cost_centre(
            TENANT_A, foreign['cost_centre_id']), None)
        self.assertEqual(self.registry.list_cost_centres(TENANT_A)['count'], 3)
        self.assertEqual(self.registry.list_cost_centres(TENANT_B)['count'], 1)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 3)
        self.assertEqual(self.registry.list_events(TENANT_B)['count'], 1)
        self.assertEqual(self.registry.list_cost_centres(
            TENANT_C)['count'], 0)
        self.assertEqual(self.registry.list_events(TENANT_C)['count'], 0)
        # Module constants, aliases and composition with A355/A307.
        self.assertEqual(cc.CURRENCY_CODES, bl.CURRENCY_CODES)
        self.assertEqual(cc.CURRENCY_CODES,
                         ('AUD', 'USD', 'NZD', 'GBP', 'EUR'))
        self.assertEqual(cc.MAX_MONTHLY_CAP_MINOR, bl.MAX_AMOUNT_MINOR)
        self.assertEqual(cc.MAX_SPEND_POSTING_MINOR, bl.MAX_AMOUNT_MINOR)
        self.assertEqual(cc.BUDGET_PERIOD, 'month')
        self.assertIn(cc.BUDGET_PERIOD, usage.SUPPORTED_PERIODS)
        self.assertEqual(cc.COST_CENTRE_FORMAT,
                         'atlasiq-pilot-cost-centre')
        self.assertEqual(cc.COST_CENTRE_VERSION, 1)
        self.assertEqual(cc.EVENT_ACTIONS,
                         ('cost_centre_created', 'spend_posted'))
        self.assertEqual(cc.BUDGET_RESULTS,
                         ('within_cap', 'at_cap', 'over_cap'))
        self.assertIs(cc.CostCentreRegistry, cc.PilotCostCentreRegistry)
        self.assertIs(cc.CostCentreStore, cc.PilotCostCentreRegistry)
        self.assertIs(cc.PilotCostCentreRegistry.record_spend,
                      cc.PilotCostCentreRegistry.post_spend)
        self.assertIs(cc.PilotCostCentreRegistry.list_history,
                      cc.PilotCostCentreRegistry.list_events)
        self.assertIn('NOT YET READY FOR PILOTS', cc.__doc__)
        for name in ('PilotCostCentreRegistry', 'CostCentreRegistry',
                     'CostCentreStore', 'CostCentreError',
                     'CostCentreValidationError', 'CostCentreNotFoundError',
                     'CostCentreConflictError', 'CostCentreStorageError',
                     'CURRENCY_CODES', 'EVENT_ACTIONS', 'BUDGET_RESULTS',
                     'evaluate_cap_utilisation'):
            self.assertIn(name, cc.__all__)


class CostCentrePostingTests(CostCentreBase):
    def test_post_spend_idempotency_conflict_periods_events_and_alias(self):
        centre_one = self.create()
        cc_one = centre_one['cost_centre_id']
        posted = self.post(cc_one, idempotency_key='key-1',
                           period_key='2026-12', amount_minor=2500)
        self.assertEqual(set(posted), POSTING_KEYS | {
            'posted', 'idempotent_replay'})
        self.assertIs(posted['posted'], True)
        self.assertIs(posted['idempotent_replay'], False)
        base = {key: posted[key] for key in POSTING_KEYS}
        self.assertEqual(base, {
            'posting_id': 'csp_' + '0' * 23 + '1',
            'tenant_id': TENANT_A,
            'cost_centre_id': cc_one,
            'idempotency_key': 'key-1',
            'period_key': '2026-12',
            'period_start': '2026-12-01T00:00:00.000000+00:00',
            'period_end': '2027-01-01T00:00:00.000000+00:00',
            'currency_code': 'AUD',
            'amount_minor': 2500,
            'posted_at': iso(BASE),
            'posted_by': ACTOR,
        })
        self.assertIsInstance(base['amount_minor'], int)
        self.assertNotIsInstance(base['amount_minor'], bool)
        self.assertEqual(self.registry.get_posting(
            TENANT_A, base['posting_id']), base)
        self.assertIsNone(self.registry.get_posting(
            TENANT_A, 'csp_' + 'f' * 24))
        self.assertEqual(self.registry.list_postings(TENANT_A),
                         {'items': [base], 'count': 1})
        self.assertEqual(self.registry.list_postings(TENANT_A, cc_one),
                         {'items': [base], 'count': 1})
        events = self.registry.list_events(TENANT_A)
        self.assertEqual(events['count'], 2)
        self.assertEqual([item['action'] for item in events['items']],
                         ['cost_centre_created', 'spend_posted'])
        spend_event = events['items'][1]
        self.assertEqual(set(spend_event), EVENT_KEYS)
        self.assertEqual(spend_event['event_id'], 2)
        self.assertEqual(spend_event['tenant_id'], TENANT_A)
        self.assertEqual(spend_event['cost_centre_id'], cc_one)
        self.assertEqual(spend_event['actor'], ACTOR)
        self.assertEqual(spend_event['at'], iso(BASE))
        self.assertEqual(spend_event['detail'], {
            'posting_id': base['posting_id'],
            'idempotency_key': 'key-1',
            'period_key': '2026-12',
            'period_start': '2026-12-01T00:00:00.000000+00:00',
            'period_end': '2027-01-01T00:00:00.000000+00:00',
            'currency_code': 'AUD',
            'amount_minor': 2500,
        })
        # Exact replay preserves original id/timestamps/actor and adds no event.
        self.advance(seconds=30)
        replay = self.post(cc_one, idempotency_key='key-1',
                           period_key='2026-12', amount_minor=2500,
                           actor=ACTOR_TWO)
        self.assertEqual({key: replay[key] for key in POSTING_KEYS}, base)
        self.assertIs(replay['posted'], False)
        self.assertIs(replay['idempotent_replay'], True)
        self.assertEqual(self.registry.list_postings(TENANT_A)['count'], 1)
        self.assertEqual(self.registry.list_events(TENANT_A)['count'], 2)
        # Conflicting payload/period for same key fails without mutation.
        before_events = self.registry.list_events(TENANT_A)
        for kwargs in (
                dict(period_key='2026-12', amount_minor=2600),
                dict(period_key='2027-01', amount_minor=2500)):
            with self.subTest(conflict=kwargs):
                with self.assertRaises(cc.CostCentreConflictError) as caught:
                    self.post(cc_one, idempotency_key='key-1', **kwargs)
                self.assertEqual(
                    str(caught.exception),
                    'Idempotency key conflicts with existing spend posting')
        self.assertEqual(self.registry.list_events(TENANT_A), before_events)
        self.assertEqual(self.registry.list_postings(TENANT_A)['count'], 1)
        # Idempotency keys are scoped per cost centre; time ordering works.
        centre_two = self.create(
            label='maintenance_west', site_label='site_bravo',
            currency_code='USD', monthly_cap_minor=5000)
        cc_two = centre_two['cost_centre_id']
        posted_two = self.post(
            cc_two, idempotency_key='key-1', period_key='2026-12',
            amount_minor=1000)
        self.assertEqual(posted_two['posting_id'], 'csp_' + '0' * 23 + '2')
        self.assertEqual(posted_two['cost_centre_id'], cc_two)
        self.assertEqual(posted_two['currency_code'], 'USD')
        self.assertEqual(posted_two['amount_minor'], 1000)
        self.assertIs(posted_two['posted'], True)
        self.advance(seconds=10)
        posted_three = self.post(
            cc_one, idempotency_key='key-2', period_key='2027-01',
            amount_minor=1000)
        self.assertEqual(posted_three['posting_id'], 'csp_' + '0' * 23 + '3')
        self.assertEqual(posted_three['period_key'], '2027-01')
        self.assertEqual(posted_three['period_start'],
                         '2027-01-01T00:00:00.000000+00:00')
        self.assertEqual(posted_three['period_end'],
                         '2027-02-01T00:00:00.000000+00:00')
        ordered = self.registry.list_postings(TENANT_A)
        self.assertEqual(ordered['count'], 3)
        self.assertEqual([item['posting_id'] for item in ordered['items']],
                         [base['posting_id'], posted_two['posting_id'],
                          posted_three['posting_id']])
        self.assertEqual(
            [item['posting_id'] for item in self.registry.list_postings(
                TENANT_A, cc_one)['items']],
            [base['posting_id'], posted_three['posting_id']])
        self.assertEqual(
            [item['posting_id'] for item in self.registry.list_postings(
                TENANT_A, period_key='2026-12')['items']],
            [base['posting_id'], posted_two['posting_id']])
        self.assertEqual(
            [item['posting_id'] for item in self.registry.list_postings(
                TENANT_A, cc_one, period_key='2026-12')['items']],
            [base['posting_id']])
        self.assertEqual(
            [item['posting_id'] for item in self.registry.list_postings(
                TENANT_A, limit=1, offset=1)['items']],
            [posted_two['posting_id']])
        self.assertEqual(
            [item['posting_id'] for item in self.registry.list_postings(
                TENANT_A, limit=1, offset=2)['items']],
            [posted_three['posting_id']])
        self.assertEqual(self.registry.list_postings(
            TENANT_A, limit=2, offset=10)['count'], 0)
        self.assertEqual(
            self.registry.list_postings(TENANT_A, 'cc_' + 'f' * 24)['count'],
            0)
        # Zero-amount posting through record_spend alias is accepted.
        zero = self.registry.record_spend(
            TENANT_A, cc_two, idempotency_key='key-zero',
            period_key='2026-12', amount_minor=0, actor=ACTOR)
        self.assertIs(zero['posted'], True)
        self.assertEqual(zero['amount_minor'], 0)
        self.assertEqual(zero['posting_id'], 'csp_' + '0' * 23 + '4')
        # Posting above the cap is recorded (over-cap detection happens on read).
        self.advance(seconds=5)
        over = self.post(
            cc_one, idempotency_key='key-over', period_key='2026-12',
            amount_minor=8000)
        self.assertIs(over['posted'], True)
        self.assertEqual(over['amount_minor'], 8000)
        status = self.registry.budget_status(
            TENANT_A, cc_one, period_key='2026-12', at=BASE)
        self.assertEqual(status['spent_minor'], 10500)
        self.assertIs(status['is_over_cap'], True)
        self.assertEqual(status['over_cap_minor'], 500)
        # Missing/foreign cost centres raise generic not-found without writes.
        before_events = self.registry.list_events(TENANT_A)
        before_postings = self.registry.list_postings(TENANT_A)
        for tenant, target in (
                (TENANT_A, 'cc_' + 'f' * 24),
                (TENANT_B, cc_one)):
            with self.assertRaises(cc.CostCentreNotFoundError) as caught:
                self.post(target, tenant=tenant, idempotency_key='missing',
                          period_key='2026-12', amount_minor=100)
            self.assertEqual(str(caught.exception), 'Cost centre not found')
        self.assertEqual(self.registry.list_events(TENANT_A), before_events)
        self.assertEqual(self.registry.list_postings(TENANT_A),
                         before_postings)
        self.assertEqual(self.registry.list_events(TENANT_B)['count'], 0)


class CostCentreBudgetStatusTests(CostCentreBase):
    def test_cap_utilisation_over_cap_periods_clock_and_status_lists(self):
        # Pure deterministic cap utilisation/over-cap evaluations.
        self.assertEqual(cc.evaluate_cap_utilisation(10000, 0), {
            'monthly_cap_minor': 10000, 'spent_minor': 0,
            'remaining_minor': 10000, 'over_cap_minor': 0,
            'is_over_cap': False, 'is_at_cap': False, 'within_cap': True,
            'result': 'within_cap', 'utilisation_basis_points': 0,
            'utilisation_percent': 0.0,
        })
        self.assertEqual(cc.evaluate_cap_utilisation(10000, 2500), {
            'monthly_cap_minor': 10000, 'spent_minor': 2500,
            'remaining_minor': 7500, 'over_cap_minor': 0,
            'is_over_cap': False, 'is_at_cap': False, 'within_cap': True,
            'result': 'within_cap', 'utilisation_basis_points': 2500,
            'utilisation_percent': 25.0,
        })
        at_cap = cc.evaluate_cap_utilisation(10000, 10000)
        self.assertEqual(set(at_cap), HELPER_KEYS)
        self.assertEqual(at_cap['remaining_minor'], 0)
        self.assertEqual(at_cap['over_cap_minor'], 0)
        self.assertIs(at_cap['is_over_cap'], False)
        self.assertIs(at_cap['is_at_cap'], True)
        self.assertIs(at_cap['within_cap'], True)
        self.assertEqual(at_cap['result'], 'at_cap')
        self.assertEqual(at_cap['utilisation_basis_points'], 10000)
        self.assertEqual(at_cap['utilisation_percent'], 100.0)
        over = cc.evaluate_cap_utilisation(10000, 12500)
        self.assertEqual(over['remaining_minor'], 0)
        self.assertEqual(over['over_cap_minor'], 2500)
        self.assertIs(over['is_over_cap'], True)
        self.assertIs(over['is_at_cap'], False)
        self.assertIs(over['within_cap'], False)
        self.assertEqual(over['result'], 'over_cap')
        self.assertEqual(over['utilisation_basis_points'], 12500)
        self.assertEqual(over['utilisation_percent'], 125.0)
        floored = cc.evaluate_cap_utilisation(3, 1)
        self.assertEqual(floored['utilisation_basis_points'], 3333)
        self.assertEqual(floored['utilisation_percent'], 33.33)
        floored_over = cc.evaluate_cap_utilisation(3, 10)
        self.assertEqual(floored_over['result'], 'over_cap')
        self.assertEqual(floored_over['over_cap_minor'], 7)
        self.assertEqual(floored_over['utilisation_basis_points'], 33333)
        self.assertEqual(floored_over['utilisation_percent'], 333.33)
        for bad_cap in (0, -1, True, 1.5, '100', None,
                        cc.MAX_MONTHLY_CAP_MINOR + 1):
            with self.assertRaises(cc.CostCentreValidationError):
                cc.evaluate_cap_utilisation(bad_cap, 0)
        for bad_spent in (-1, True, 1.5, '1', None):
            with self.assertRaises(cc.CostCentreValidationError):
                cc.evaluate_cap_utilisation(1000, bad_spent)
        with self.assertRaises(cc.CostCentreValidationError) as caught:
            cc.evaluate_cap_utilisation(1000, SECRET_SENTINEL)
        self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        # Three cost centres: at-cap AUD, over-cap USD, zero-spend AUD.
        c1 = self.create(label='ops_alpha', site_label='site_alpha',
                         currency_code='AUD', monthly_cap_minor=10000)
        c2 = self.create(label='maintenance_west', site_label='site_bravo',
                         currency_code='USD', monthly_cap_minor=5000)
        c3 = self.create(label='zeta_ops', site_label='site_alpha',
                         currency_code='AUD', monthly_cap_minor=20000)
        id1, id2, id3 = (
            item['cost_centre_id'] for item in (c1, c2, c3))
        self.post(id1, idempotency_key='a1-p1', period_key='2026-12',
                  amount_minor=2500)
        self.advance(seconds=10)
        self.post(id1, idempotency_key='a1-p2', period_key='2026-12',
                  amount_minor=7500)
        self.post(id2, idempotency_key='a2-p1', period_key='2026-12',
                  amount_minor=6000)
        self.post(id1, idempotency_key='a1-next', period_key='2027-01',
                  amount_minor=500)
        status1 = self.registry.budget_status(TENANT_A, id1)
        self.assertEqual(set(status1), STATUS_KEYS)
        month = usage.period_bucket(self.clock.now, 'month')
        self.assertEqual(month['period'], cc.BUDGET_PERIOD)
        self.assertEqual(status1, {
            'tenant_id': TENANT_A,
            'cost_centre_id': id1,
            'label': 'ops_alpha',
            'site_label': 'site_alpha',
            'currency_code': 'AUD',
            'monthly_cap_minor': 10000,
            'period': 'month',
            'period_key': '2026-12',
            'period_start': month['start'],
            'period_end': month['end'],
            'posting_count': 2,
            'spent_minor': 10000,
            'remaining_minor': 0,
            'over_cap_minor': 0,
            'is_over_cap': False,
            'is_at_cap': True,
            'within_cap': True,
            'result': 'at_cap',
            'utilisation_basis_points': 10000,
            'utilisation_percent': 100.0,
            'evaluated_at': iso(self.clock.now),
        })
        status2 = self.registry.budget_status(TENANT_A, id2)
        self.assertEqual(status2['label'], 'maintenance_west')
        self.assertEqual(status2['currency_code'], 'USD')
        self.assertEqual(status2['monthly_cap_minor'], 5000)
        self.assertEqual(status2['posting_count'], 1)
        self.assertEqual(status2['spent_minor'], 6000)
        self.assertEqual(status2['remaining_minor'], 0)
        self.assertEqual(status2['over_cap_minor'], 1000)
        self.assertIs(status2['is_over_cap'], True)
        self.assertIs(status2['is_at_cap'], False)
        self.assertIs(status2['within_cap'], False)
        self.assertEqual(status2['result'], 'over_cap')
        self.assertEqual(status2['utilisation_basis_points'], 12000)
        self.assertEqual(status2['utilisation_percent'], 120.0)
        status3 = self.registry.budget_status(TENANT_A, id3)
        self.assertEqual(status3['posting_count'], 0)
        self.assertEqual(status3['spent_minor'], 0)
        self.assertEqual(status3['remaining_minor'], 20000)
        self.assertEqual(status3['over_cap_minor'], 0)
        self.assertIs(status3['is_over_cap'], False)
        self.assertIs(status3['is_at_cap'], False)
        self.assertIs(status3['within_cap'], True)
        self.assertEqual(status3['result'], 'within_cap')
        self.assertEqual(status3['utilisation_basis_points'], 0)
        self.assertEqual(status3['utilisation_percent'], 0.0)
        # Explicit period, explicit at and timezone normalization.
        next_period = self.registry.budget_status(
            TENANT_A, id1, period_key='2027-01', at=BASE)
        self.assertEqual(next_period['period_key'], '2027-01')
        self.assertEqual(next_period['period_start'],
                         '2027-01-01T00:00:00.000000+00:00')
        self.assertEqual(next_period['period_end'],
                         '2027-02-01T00:00:00.000000+00:00')
        self.assertEqual(next_period['posting_count'], 1)
        self.assertEqual(next_period['spent_minor'], 500)
        self.assertEqual(next_period['remaining_minor'], 9500)
        self.assertEqual(next_period['result'], 'within_cap')
        self.assertEqual(next_period['utilisation_basis_points'], 500)
        self.assertEqual(next_period['utilisation_percent'], 5.0)
        self.assertEqual(next_period['evaluated_at'], iso(BASE))
        explicit_at = datetime(2027, 1, 15, 12, 0, tzinfo=timezone.utc)
        clock_before = self.clock.calls
        from_at = self.registry.budget_status(TENANT_A, id1, at=explicit_at)
        self.assertEqual(from_at['period_key'], '2027-01')
        self.assertEqual(from_at['spent_minor'], 500)
        self.assertEqual(from_at['evaluated_at'], iso(explicit_at))
        self.assertEqual(self.clock.calls, clock_before)
        tz_at = datetime(2026, 12, 31, 16, 30,
                         tzinfo=timezone(timedelta(hours=8)))
        from_tz = self.registry.budget_status(TENANT_A, id1, at=tz_at)
        self.assertEqual(from_tz['period_key'], '2026-12')
        self.assertEqual(from_tz['spent_minor'], 10000)
        self.assertEqual(from_tz['evaluated_at'], iso(tz_at))
        from_iso = self.registry.budget_status(
            TENANT_A, id1, at='2027-01-01T00:00:00+00:00')
        self.assertEqual(from_iso['period_key'], '2027-01')
        self.assertEqual(from_iso['spent_minor'], 500)
        from_epoch = self.registry.budget_status(
            TENANT_A, id1, at=explicit_at.timestamp())
        self.assertEqual(from_epoch['evaluated_at'], iso(explicit_at))
        # Status list ordering/filters/pagination/tenant scope.
        listed = self.registry.list_budget_statuses(TENANT_A)
        self.assertEqual(listed['count'], 3)
        self.assertEqual([item['label'] for item in listed['items']],
                         ['maintenance_west', 'ops_alpha', 'zeta_ops'])
        self.assertEqual([item['cost_centre_id'] for item in listed['items']],
                         [id2, id1, id3])

        def listed_ids(**kwargs):
            return [item['cost_centre_id']
                    for item in self.registry.list_budget_statuses(
                        TENANT_A, **kwargs)['items']]

        self.assertEqual(listed_ids(over_cap=True), [id2])
        self.assertEqual(listed_ids(over_cap=False), [id1, id3])
        self.assertEqual(listed_ids(limit=2, offset=0), [id2, id1])
        self.assertEqual(listed_ids(limit=1, offset=2), [id3])
        self.assertEqual(listed_ids(period_key='2027-01'), [id2, id1, id3])
        self.assertEqual(listed_ids(period_key='2027-01', over_cap=True), [])
        self.assertEqual(listed_ids(at=explicit_at, over_cap=False),
                         [id2, id1, id3])
        self.assertEqual(self.registry.list_budget_statuses(
            TENANT_B)['count'], 0)
        self.assertEqual(self.registry.list_budget_statuses(
            TENANT_C, over_cap=True)['count'], 0)
        # Missing/foreign status raises generic not-found; no data leak.
        for tenant, target in (
                (TENANT_A, 'cc_' + 'f' * 24), (TENANT_B, id1)):
            with self.assertRaises(cc.CostCentreNotFoundError) as caught:
                self.registry.budget_status(tenant, target)
            self.assertEqual(str(caught.exception), 'Cost centre not found')


class CostCentreValidationTests(CostCentreBase):
    def test_validation_secret_free_errors_unknown_kwargs_and_imports(self):
        for bad_now in (42, 'clock', []):
            with self.assertRaises(cc.CostCentreValidationError):
                cc.PilotCostCentreRegistry(':memory:', now=bad_now)
        for bad_gen in (42, 'gen', []):
            with self.assertRaises(cc.CostCentreValidationError):
                cc.PilotCostCentreRegistry(
                    ':memory:', now=lambda: BASE, id_generator=bad_gen)
        with self.assertRaises(cc.CostCentreValidationError):
            cc.PilotCostCentreRegistry(None)
        bad_dir = self.root / 'as_directory'
        bad_dir.mkdir(mode=0o700)
        with self.assertRaises(cc.CostCentreStorageError):
            cc.PilotCostCentreRegistry(bad_dir)
        # Creation validation never writes rows/events or echoes raw secrets.
        invalid_tenants = (
            None, '', ' ten', 'ten ', 'te n', 'te\x00n', 't' * 201, 7, True,
            ['ten'], ' ' + SECRET_SENTINEL + ' ',
            'token=' + SECRET_SENTINEL)
        for tenant in invalid_tenants:
            with self.assertRaises(cc.CostCentreValidationError) as caught:
                self.create(tenant, registry=self.registry)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        invalid_actors = (
            None, '', ' actor', 'actor ', 'a b', 'a\x00b', 'a' * 255, 7,
            True, 'actor ' + SECRET_SENTINEL,
            'token=' + SECRET_SENTINEL)
        for actor in invalid_actors:
            with self.assertRaises(cc.CostCentreValidationError) as caught:
                self.create(TENANT_C, actor=actor)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        invalid_labels = (
            None, '', ' ops', 'ops ', 'a b', 'a' * 129, 'bad/label', 7, True,
            'label ' + SECRET_SENTINEL, 'token:' + SECRET_SENTINEL)
        for label in invalid_labels:
            with self.assertRaises(cc.CostCentreValidationError) as caught:
                self.create(TENANT_C, label=label)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for site_label in invalid_labels:
            with self.assertRaises(cc.CostCentreValidationError) as caught:
                self.create(TENANT_C, site_label=site_label)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        invalid_currencies = (
            None, '', 'aud', 'AUD ', 'XYZ', 'US$', 1, True,
            'token=' + SECRET_SENTINEL)
        for currency in invalid_currencies:
            with self.assertRaises(cc.CostCentreValidationError) as caught:
                self.create(TENANT_C, currency_code=currency)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        invalid_caps = (
            None, 0, -1, True, 1.5, '1000', cc.MAX_MONTHLY_CAP_MINOR + 1,
            10 ** 30)
        for cap in invalid_caps:
            with self.assertRaises(cc.CostCentreValidationError) as caught:
                self.create(TENANT_C, monthly_cap_minor=cap)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.registry.list_cost_centres(
            TENANT_C)['count'], 0)
        self.assertEqual(self.registry.list_events(TENANT_C)['count'], 0)
        # Bad runtime clocks/id generators fail closed with secret-free errors.
        valid_centre_args = dict(
            label='clock_test', site_label='site_clock',
            currency_code='AUD', monthly_cap_minor=1000, actor=ACTOR)
        bad_clocks = (
            lambda: (_ for _ in ()).throw(RuntimeError(SECRET_SENTINEL)),
            lambda: datetime(2026, 12, 21, 0, 0),
            lambda: float('nan'),
            lambda: SECRET_SENTINEL,
            lambda: True,
        )
        for bad_clock in bad_clocks:
            registry = cc.PilotCostCentreRegistry(':memory:', now=bad_clock)
            try:
                with self.assertRaises(cc.CostCentreError) as caught:
                    registry.create_cost_centre(
                        TENANT_A, **valid_centre_args)
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
                self.assertEqual(str(caught.exception),
                                 'Cost centre clock is invalid')
            finally:
                registry.close()
        bad_generators = (
            lambda prefix: (_ for _ in ()).throw(
                RuntimeError(SECRET_SENTINEL)),
            lambda prefix: SECRET_SENTINEL,
            lambda prefix: 'cc_bad',
            lambda prefix: 'csp_' + '0' * 24,
            lambda prefix: 123,
            lambda prefix: None,
        )
        for bad_generator in bad_generators:
            registry = cc.PilotCostCentreRegistry(
                ':memory:', now=lambda: BASE, id_generator=bad_generator)
            try:
                with self.assertRaises(cc.CostCentreError) as caught:
                    registry.create_cost_centre(
                        TENANT_A, **valid_centre_args)
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
                self.assertEqual(str(caught.exception),
                                 'Cost centre id generator is invalid')
            finally:
                registry.close()
        # Boundary values supplied by caller are accepted.
        max_centre = self.create(
            TENANT_C, label='max_budget', site_label='site_max',
            currency_code='EUR',
            monthly_cap_minor=cc.MAX_MONTHLY_CAP_MINOR)
        max_posting = self.post(
            max_centre['cost_centre_id'], tenant=TENANT_C,
            idempotency_key='max-posting', period_key='2026-12',
            amount_minor=cc.MAX_SPEND_POSTING_MINOR)
        self.assertEqual(max_posting['amount_minor'],
                         cc.MAX_SPEND_POSTING_MINOR)
        max_status = self.registry.budget_status(
            TENANT_C, max_centre['cost_centre_id'],
            period_key='2026-12', at=BASE)
        self.assertEqual(max_status['spent_minor'],
                         cc.MAX_MONTHLY_CAP_MINOR)
        self.assertEqual(max_status['result'], 'at_cap')
        self.assertEqual(self.registry.list_events(TENANT_C)['count'], 2)
        # Posting/query validation on a clean tenant-A centre.
        centre = self.create(TENANT_A)
        centre_id = centre['cost_centre_id']
        before_events = self.registry.list_events(TENANT_A)
        invalid_keys = (
            None, '', ' key', 'key ', 'bad key', 'k' * 201, 3, True,
            'key ' + SECRET_SENTINEL, 'token:' + SECRET_SENTINEL)
        for key in invalid_keys:
            with self.assertRaises(cc.CostCentreValidationError) as caught:
                self.post(centre_id, idempotency_key=key)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        invalid_periods = (
            None, '', '2026-1', '2026-13', '2026-00', '0000-01', '9999-12',
            '2026/12', 202612, True, SECRET_SENTINEL)
        for period in invalid_periods:
            with self.assertRaises(cc.CostCentreValidationError) as caught:
                self.post(centre_id, period_key=period)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        invalid_amounts = (
            None, -1, True, 1.5, '100', float('nan'),
            cc.MAX_SPEND_POSTING_MINOR + 1)
        for amount in invalid_amounts:
            with self.assertRaises(cc.CostCentreValidationError):
                self.post(centre_id, amount_minor=amount)
        for tenant in (None, '', ' ten', 'te n', 't' * 201, 7, True,
                       ' ' + SECRET_SENTINEL + ' ', 'token=' + SECRET_SENTINEL):
            with self.assertRaises(cc.CostCentreValidationError) as caught:
                self.post(centre_id, tenant=tenant, idempotency_key='bad-tenant')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_id in (None, '', ' cc_x', 'cc_' + 'g' * 24, 'cc_bad',
                       'csp_' + '0' * 24, 3, True, SECRET_SENTINEL):
            with self.assertRaises(cc.CostCentreValidationError) as caught:
                self.post(bad_id, idempotency_key='bad-id')
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.registry.list_events(TENANT_A), before_events)
        self.assertEqual(self.registry.list_postings(TENANT_A)['count'], 0)
        for bad_id in (None, '', ' cc_x', 'cc_' + 'g' * 24, 'bad id', 3, True,
                       'cc_bad ' + SECRET_SENTINEL):
            calls = [
                lambda i=bad_id: self.registry.get_cost_centre(TENANT_A, i),
                lambda i=bad_id: self.registry.budget_status(TENANT_A, i),
            ]
            if bad_id is not None:
                calls.extend([
                    lambda i=bad_id: self.registry.list_postings(TENANT_A, i),
                    lambda i=bad_id: self.registry.list_events(
                        TENANT_A, cost_centre_id=i),
                ])
            for call in calls:
                with self.assertRaises(
                        cc.CostCentreValidationError) as caught:
                    call()
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        self.assertEqual(self.registry.list_postings(TENANT_A)['count'], 0)
        self.assertEqual(self.registry.list_events(
            TENANT_A, cost_centre_id=None)['count'], 1)
        for bad_posting in (None, '', ' csp_x', 'csp_' + 'g' * 24, 'csp_bad',
                            3, True, 'csp_bad ' + SECRET_SENTINEL):
            with self.assertRaises(cc.CostCentreValidationError) as caught:
                self.registry.get_posting(TENANT_A, bad_posting)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_period in ('2026-13', '2026-00', '2026-1', '9999-12', 'bad',
                           202612, True, SECRET_SENTINEL):
            for call in (
                    lambda p=bad_period: self.registry.budget_status(
                        TENANT_A, centre_id, period_key=p),
                    lambda p=bad_period: self.registry.list_budget_statuses(
                        TENANT_A, period_key=p),
                    lambda p=bad_period: self.registry.list_postings(
                        TENANT_A, period_key=p)):
                with self.assertRaises(
                        cc.CostCentreValidationError) as caught:
                    call()
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_at in (datetime(2026, 12, 21, 0, 0), 'not-a-time', True, [],
                       SECRET_SENTINEL):
            for call in (
                    lambda a=bad_at: self.registry.budget_status(
                        TENANT_A, centre_id, at=a),
                    lambda a=bad_at: self.registry.list_budget_statuses(
                        TENANT_A, at=a)):
                with self.assertRaises(
                        cc.CostCentreValidationError) as caught:
                    call()
                self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for kwargs in (
                {'limit': 0}, {'limit': 501}, {'limit': True},
                {'limit': 1.5}, {'offset': -1}, {'offset': 100001},
                {'offset': True}):
            for call in (
                    lambda kw=kwargs: self.registry.list_cost_centres(
                        TENANT_A, **kw),
                    lambda kw=kwargs: self.registry.list_postings(
                        TENANT_A, **kw),
                    lambda kw=kwargs: self.registry.list_budget_statuses(
                        TENANT_A, **kw),
                    lambda kw=kwargs: self.registry.list_events(
                        TENANT_A, **kw)):
                with self.assertRaises(cc.CostCentreValidationError):
                    call()
        for bad_filter in ({'site_label': ''}, {'site_label': 'bad site'},
                           {'site_label': 'bad site ' + SECRET_SENTINEL},
                           {'currency_code': 'aud'}, {'currency_code': 'XYZ'},
                           {'currency_code': 7}):
            with self.assertRaises(cc.CostCentreValidationError) as caught:
                self.registry.list_cost_centres(TENANT_A, **bad_filter)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        for bad_over in (1, 'true', 0, []):
            with self.assertRaises(cc.CostCentreValidationError):
                self.registry.list_budget_statuses(TENANT_A, over_cap=bad_over)
        for bad_action in ('created', 'posted', '', 3, True,
                           SECRET_SENTINEL):
            with self.assertRaises(cc.CostCentreValidationError) as caught:
                self.registry.list_events(TENANT_A, action=bad_action)
            self.assertNotIn(SECRET_SENTINEL, str(caught.exception))
        # Unknown keyword arguments are rejected by Python signatures.
        for call in (
                lambda: self.registry.create_cost_centre(
                    TENANT_A, label='extra_kw', site_label='site_x',
                    currency_code='AUD', monthly_cap_minor=1000,
                    actor=ACTOR, note='x'),
                lambda: self.registry.post_spend(
                    TENANT_A, centre_id, idempotency_key='extra-kw',
                    period_key='2026-12', amount_minor=100, actor=ACTOR,
                    reason='x'),
                lambda: self.registry.budget_status(
                    TENANT_A, centre_id, price=1)):
            with self.assertRaises(TypeError):
                call()
        self.assertEqual(self.registry.list_events(TENANT_A), before_events)
        self.assertEqual(self.registry.list_postings(TENANT_A)['count'], 0)
        # Import guard, error hierarchy and forbidden commercial-field keys.
        path = Path(cc.__file__)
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
                cc.CostCentreValidationError, cc.CostCentreNotFoundError,
                cc.CostCentreConflictError, cc.CostCentreStorageError):
            self.assertTrue(issubclass(error_type, cc.CostCentreError))
            self.assertTrue(issubclass(error_type, ValueError))
        forbidden = {
            'price', 'unit_price', 'rate', 'tax', 'discount', 'fx',
            'conversion', 'pricing', 'payment_method', 'card_number',
            'bank_account', 'customer', 'licence', 'license',
        }
        events = self.registry.list_events(TENANT_A)
        status = self.registry.budget_status(TENANT_A, centre_id)
        helper = cc.evaluate_cap_utilisation(1000, 500)
        for payload in (centre, events, status, helper):
            lowered_keys = {key.lower() for key in all_dict_keys(payload)}
            self.assertFalse(lowered_keys & forbidden,
                             lowered_keys & forbidden)
        self.assertNotIn(SECRET_SENTINEL, json.dumps(
            [centre, events, status, helper], sort_keys=True))


class CostCentreIsolationTests(CostCentreBase):
    def test_strict_tenant_isolation_same_ids_keys_and_id_collision(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'shared.sqlite3'
            clock = MutableClock(BASE)
            fixed_centre_id = 'cc_' + '1' * 24
            fixed_posting_id = 'csp_' + '1' * 24

            def fixed_id(prefix):
                if prefix == cc.COST_CENTRE_ID_PREFIX:
                    return fixed_centre_id
                return fixed_posting_id

            registry = cc.PilotCostCentreRegistry(
                path, now=clock, id_generator=fixed_id)
            try:
                centre_a = registry.create_cost_centre(
                    TENANT_A, label='ops_alpha', site_label='site_alpha',
                    currency_code='AUD', monthly_cap_minor=10000,
                    actor=ACTOR)
                centre_b = registry.create_cost_centre(
                    TENANT_B, label='ops_alpha', site_label='site_bravo',
                    currency_code='USD', monthly_cap_minor=5000,
                    actor=ACTOR_TWO)
                self.assertEqual(centre_a['cost_centre_id'], fixed_centre_id)
                self.assertEqual(centre_b['cost_centre_id'], fixed_centre_id)
                self.assertEqual(centre_a['tenant_id'], TENANT_A)
                self.assertEqual(centre_b['tenant_id'], TENANT_B)
                self.assertEqual(centre_a['monthly_cap_minor'], 10000)
                self.assertEqual(centre_b['monthly_cap_minor'], 5000)
                self.assertEqual(centre_a['currency_code'], 'AUD')
                self.assertEqual(centre_b['currency_code'], 'USD')
                self.assertEqual(registry.get_cost_centre(
                    TENANT_A, fixed_centre_id), centre_a)
                self.assertEqual(registry.get_cost_centre(
                    TENANT_B, fixed_centre_id), centre_b)
                self.assertEqual([item['tenant_id']
                                  for item in registry.list_cost_centres(
                                      TENANT_A)['items']], [TENANT_A])
                self.assertEqual([item['tenant_id']
                                  for item in registry.list_cost_centres(
                                      TENANT_B)['items']], [TENANT_B])
                posting_a = registry.post_spend(
                    TENANT_A, fixed_centre_id, idempotency_key='shared-key',
                    period_key='2026-12', amount_minor=2500, actor=ACTOR)
                posting_b = registry.post_spend(
                    TENANT_B, fixed_centre_id, idempotency_key='shared-key',
                    period_key='2026-12', amount_minor=1000,
                    actor=ACTOR_TWO)
                self.assertEqual(posting_a['posting_id'], fixed_posting_id)
                self.assertEqual(posting_b['posting_id'], fixed_posting_id)
                self.assertEqual(posting_a['tenant_id'], TENANT_A)
                self.assertEqual(posting_b['tenant_id'], TENANT_B)
                self.assertEqual(posting_a['currency_code'], 'AUD')
                self.assertEqual(posting_b['currency_code'], 'USD')
                self.assertEqual(posting_a['amount_minor'], 2500)
                self.assertEqual(posting_b['amount_minor'], 1000)
                self.assertEqual(registry.get_posting(
                    TENANT_A, fixed_posting_id), {
                        key: posting_a[key] for key in POSTING_KEYS})
                self.assertEqual(registry.get_posting(
                    TENANT_B, fixed_posting_id), {
                        key: posting_b[key] for key in POSTING_KEYS})
                self.assertEqual(registry.list_postings(TENANT_A)['count'], 1)
                self.assertEqual(registry.list_postings(TENANT_B)['count'], 1)
                status_a = registry.budget_status(TENANT_A, fixed_centre_id)
                status_b = registry.budget_status(TENANT_B, fixed_centre_id)
                self.assertEqual(status_a['spent_minor'], 2500)
                self.assertEqual(status_a['remaining_minor'], 7500)
                self.assertEqual(status_a['utilisation_percent'], 25.0)
                self.assertEqual(status_a['result'], 'within_cap')
                self.assertEqual(status_b['spent_minor'], 1000)
                self.assertEqual(status_b['remaining_minor'], 4000)
                self.assertEqual(status_b['utilisation_percent'], 20.0)
                self.assertEqual(status_b['result'], 'within_cap')
                self.assertEqual(registry.list_events(TENANT_A)['count'], 2)
                self.assertEqual(registry.list_events(TENANT_B)['count'], 2)
                self.assertIsNone(registry.get_cost_centre(
                    TENANT_C, fixed_centre_id))
                self.assertIsNone(registry.get_posting(
                    TENANT_C, fixed_posting_id))
                for call in (
                        lambda: registry.budget_status(
                            TENANT_C, fixed_centre_id),
                        lambda: registry.post_spend(
                            TENANT_C, fixed_centre_id,
                            idempotency_key='foreign-post',
                            period_key='2026-12', amount_minor=100,
                            actor=ACTOR)):
                    with self.assertRaises(
                            cc.CostCentreNotFoundError) as caught:
                        call()
                    self.assertEqual(str(caught.exception),
                                     'Cost centre not found')
                self.assertEqual(registry.list_cost_centres(
                    TENANT_C)['count'], 0)
                self.assertEqual(registry.list_postings(
                    TENANT_C)['count'], 0)
                self.assertEqual(registry.list_budget_statuses(
                    TENANT_C)['count'], 0)
                self.assertEqual(registry.list_events(TENANT_C)['count'], 0)
                # Exhausted fixed id generator: no extra rows/events.
                before_a_events = registry.list_events(TENANT_A)
                before_a_postings = registry.list_postings(TENANT_A)
                with self.assertRaises(cc.CostCentreStorageError) as caught:
                    registry.create_cost_centre(
                        TENANT_A, label='ops_beta', site_label='site_alpha',
                        currency_code='AUD', monthly_cap_minor=2000,
                        actor=ACTOR)
                self.assertEqual(str(caught.exception),
                                 'Could not allocate cost centre id')
                self.assertEqual(registry.list_cost_centres(
                    TENANT_A)['count'], 1)
                self.assertEqual(registry.list_events(TENANT_A),
                                 before_a_events)
                with self.assertRaises(cc.CostCentreStorageError) as caught:
                    registry.post_spend(
                        TENANT_A, fixed_centre_id,
                        idempotency_key='second-key', period_key='2026-12',
                        amount_minor=100, actor=ACTOR)
                self.assertEqual(str(caught.exception),
                                 'Could not allocate spend posting id')
                self.assertEqual(registry.list_postings(TENANT_A),
                                 before_a_postings)
                self.assertEqual(registry.list_events(TENANT_A),
                                 before_a_events)
                self.assertEqual(registry.get_cost_centre(
                    TENANT_B, fixed_centre_id), centre_b)
                self.assertEqual(registry.budget_status(
                    TENANT_B, fixed_centre_id)['spent_minor'], 1000)
            finally:
                registry.close()


class CostCentrePersistenceTests(CostCentreBase):
    def test_private_persistence_reopen_triggers_schema_and_memory_context(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'nested' / 'costs.sqlite3'
            clock = MutableClock(BASE)
            seq = {'cc_': 0, 'csp_': 0}

            def next_id(prefix):
                seq[prefix] += 1
                return prefix + '%024x' % seq[prefix]

            registry = cc.PilotCostCentreRegistry(
                path, now=clock, id_generator=next_id)
            try:
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
                self.assertEqual(
                    stat.S_IMODE(path.parent.stat().st_mode), 0o700)
                centre = registry.create_cost_centre(
                    TENANT_A, label='ops_alpha', site_label='site_alpha',
                    currency_code='AUD', monthly_cap_minor=10000,
                    actor=ACTOR)
                posting = registry.post_spend(
                    TENANT_A, centre['cost_centre_id'],
                    idempotency_key='persist-key', period_key='2026-12',
                    amount_minor=2500, actor=ACTOR)
                self.assertEqual(posting['posted'], True)
            finally:
                registry.close()
            # Reopen persistence, context manager and idempotent close.
            with cc.PilotCostCentreRegistry(path, now=lambda: BASE) as reopened:
                self.assertIsInstance(reopened, cc.CostCentreRegistry)
                self.assertIsInstance(reopened, cc.CostCentreStore)
                self.assertEqual(reopened.get_cost_centre(
                    TENANT_A, centre['cost_centre_id']), centre)
                self.assertEqual(reopened.get_posting(
                    TENANT_A, posting['posting_id']),
                    {key: posting[key] for key in POSTING_KEYS})
                self.assertEqual(reopened.list_cost_centres(
                    TENANT_A)['count'], 1)
                self.assertEqual(reopened.list_postings(
                    TENANT_A)['count'], 1)
                self.assertEqual(reopened.list_events(TENANT_A)['count'], 2)
                status = reopened.budget_status(TENANT_A,
                                                centre['cost_centre_id'])
                self.assertEqual(status['spent_minor'], 2500)
                self.assertEqual(status['remaining_minor'], 7500)
                self.assertEqual(status['utilisation_percent'], 25.0)
                reopened.close()
                reopened.close()
                for call in (
                        lambda: reopened.get_cost_centre(
                            TENANT_A, centre['cost_centre_id']),
                        lambda: reopened.list_cost_centres(TENANT_A),
                        lambda: reopened.list_budget_statuses(TENANT_A),
                        lambda: reopened.list_events(TENANT_A),
                        lambda: reopened.get_posting(
                            TENANT_A, posting['posting_id']),
                        lambda: reopened.list_postings(TENANT_A),
                        lambda: reopened.create_cost_centre(
                            TENANT_A, label='after_close',
                            site_label='site_alpha', currency_code='AUD',
                            monthly_cap_minor=1000, actor=ACTOR),
                        lambda: reopened.post_spend(
                            TENANT_A, centre['cost_centre_id'],
                            idempotency_key='after-close', period_key='2026-12',
                            amount_minor=100, actor=ACTOR)):
                    with self.assertRaises(cc.CostCentreStorageError) as caught:
                        call()
                    self.assertEqual(str(caught.exception),
                                     'Cost centre storage unavailable')
            # Schema columns, no extra tables, raw bytes and append-only triggers.
            with sqlite3.connect(path) as db:
                tables = {row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                    " AND name NOT LIKE 'sqlite_%'")}
                self.assertEqual(tables, {
                    cc.COST_CENTRES_TABLE, cc.POSTINGS_TABLE,
                    cc.EVENTS_TABLE,
                })
                columns = {
                    table: {row[1] for row in db.execute(
                        'PRAGMA table_info(' + table + ')')}
                    for table in tables
                }
                self.assertEqual(columns[cc.COST_CENTRES_TABLE],
                                 CENTRE_COLUMNS)
                self.assertEqual(columns[cc.POSTINGS_TABLE],
                                 POSTING_COLUMNS)
                self.assertEqual(columns[cc.EVENTS_TABLE], EVENT_COLUMNS)
                forbidden_columns = (
                    'password', 'secret', 'token', 'cookie', 'email',
                    'contact', 'phone', 'address', 'note', 'reason',
                    'price', 'tax', 'discount', 'rate', 'fx', 'conversion',
                    'card', 'bank', 'payment_method', 'customer',
                    'licence', 'license')
                for table_columns in columns.values():
                    for column in table_columns:
                        lowered = column.lower()
                        for marker in forbidden_columns:
                            self.assertNotIn(marker, lowered)
                centre_id = centre['cost_centre_id']
                posting_id = posting['posting_id']
                for statement, params in (
                        ('DELETE FROM ' + cc.COST_CENTRES_TABLE
                         + ' WHERE tenant_id=? AND cost_centre_id=?',
                         (TENANT_A, centre_id)),
                        ('UPDATE ' + cc.COST_CENTRES_TABLE
                         + ' SET monthly_cap_minor=1'
                         ' WHERE tenant_id=? AND cost_centre_id=?',
                         (TENANT_A, centre_id)),
                        ('DELETE FROM ' + cc.POSTINGS_TABLE
                         + ' WHERE tenant_id=? AND posting_id=?',
                         (TENANT_A, posting_id)),
                        ('UPDATE ' + cc.POSTINGS_TABLE
                         + ' SET amount_minor=0'
                         ' WHERE tenant_id=? AND posting_id=?',
                         (TENANT_A, posting_id)),
                        ('DELETE FROM ' + cc.EVENTS_TABLE
                         + ' WHERE tenant_id=?', (TENANT_A,)),
                        ('UPDATE ' + cc.EVENTS_TABLE
                         + " SET actor='tamper' WHERE tenant_id=?",
                         (TENANT_A,))):
                    with self.assertRaises(sqlite3.DatabaseError):
                        db.execute(statement, params)
                self.assertEqual(db.execute(
                    'SELECT label, monthly_cap_minor FROM '
                    + cc.COST_CENTRES_TABLE
                    + ' WHERE tenant_id=? AND cost_centre_id=?',
                    (TENANT_A, centre_id)).fetchone(),
                    ('ops_alpha', 10000))
                self.assertEqual(db.execute(
                    'SELECT amount_minor, currency_code FROM '
                    + cc.POSTINGS_TABLE + ' WHERE tenant_id=? AND posting_id=?',
                    (TENANT_A, posting_id)).fetchone(), (2500, 'AUD'))
                self.assertEqual(db.execute(
                    'SELECT COUNT(*) FROM ' + cc.EVENTS_TABLE
                    + ' WHERE tenant_id=?', (TENANT_A,)).fetchone()[0], 2)
            raw = path.read_bytes().lower()
            self.assertNotIn(SECRET_SENTINEL.lower().encode(), raw)
            for marker in (b'password', b'secret', b'contact_email',
                           b'payment_method', b'price'):
                self.assertNotIn(marker, raw)
        # In-memory context manager, aliases and closed-store failures.
        with cc.PilotCostCentreRegistry(
                ':memory:', now=MutableClock(BASE)) as memory:
            self.assertIsInstance(memory, cc.CostCentreStore)
            centre = memory.create_cost_centre(
                TENANT_A, label='memory_centre', site_label='site_memory',
                currency_code='GBP', monthly_cap_minor=3000, actor=ACTOR)
            posted = memory.post_spend(
                TENANT_A, centre['cost_centre_id'],
                idempotency_key='memory-key', period_key='2026-12',
                amount_minor=1500, actor=ACTOR)
            self.assertIs(posted['posted'], True)
            self.assertEqual(memory.budget_status(
                TENANT_A, centre['cost_centre_id'],
                period_key='2026-12')['utilisation_percent'], 50.0)
        for call in (
                lambda: memory.get_cost_centre(
                    TENANT_A, centre['cost_centre_id']),
                lambda: memory.list_cost_centres(TENANT_A),
                lambda: memory.budget_status(
                    TENANT_A, centre['cost_centre_id']),
                lambda: memory.list_budget_statuses(TENANT_A),
                lambda: memory.list_events(TENANT_A),
                lambda: memory.list_postings(TENANT_A)):
            with self.assertRaises(cc.CostCentreStorageError) as caught:
                call()
            self.assertEqual(str(caught.exception),
                             'Cost centre storage unavailable')


if __name__ == '__main__':
    unittest.main()
