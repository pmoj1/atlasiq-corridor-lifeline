"""A484 concurrency and atomic-update pilot-gate proof.

Synthetic temp SQLite files, injected fixed clocks and a local thread pool
only: no real accounts, customers, network, secrets, provider or deployment
calls. Tests-only lane plus the smallest backend fix in the implicated module.

Audit and proven gaps (2026-12-23):
- ``PilotAccessReviewRegistry.decide_subject`` read campaign/item state before
  its ``BEGIN IMMEDIATE`` transaction under only a per-instance RLock. Two
  registry instances sharing the same SQLite file could both observe a
  pending subject, both report ``changed=True`` and both append a subject
  decision event (for example final decision ``revoke`` plus a contradictory
  ``subject_approved`` event). The fix moves campaign/item/count reads and
  final-decision checks inside ``BEGIN IMMEDIATE`` and verifies the
  conditional UPDATE rowcount; campaign completion is appended only when its
  conditional UPDATE actually transitions the campaign.
- ``PilotAccessReviewRegistry.create_campaign`` checked duplicate campaign
  name outside the write transaction. Two concurrent creators of the same
  tenant/name could make the loser raise ``AccessReviewStorageError`` after
  retrying instead of the documented ``AccessReviewConflictError``. The fix
  performs the duplicate-name check inside ``BEGIN IMMEDIATE``.
- Both fixes are confined to ``corridor_lifeline/pilot_access_reviews.py``.
- Feature flags and fuel batches were also audited across separate store
  connections sharing one file: concurrent flag updates keep flag state,
  audit transitions and tenant isolation consistent; concurrent batch
  drawdowns never oversell remaining litres or lose history.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import threading
import unittest

from corridor_lifeline import pilot_access_reviews as reviews
from corridor_lifeline import pilot_feature_flags as flags
from corridor_lifeline import pilot_fuel_batches as batches

BASE_REVIEW = 1_800_000_000.0
REVIEWERS = 'synthetic-reviewer@example.invalid'
ADMIN = 'synthetic-admin@example.invalid'
TENANT_A = 'ten_a484_alpha'
TENANT_B = 'ten_a484_bravo'
FLAG_DEFINITIONS = {
    'document_uploads': False,
    'export_bundle': False,
    'api_keys': False,
}
BASE_BATCH = datetime(2026, 12, 21, 0, 0, 0, tzinfo=timezone.utc)
GRADE = batches.EXAMPLE_FUEL_GRADE_ALLOWLIST[0]


def review_subjects(count=2):
    return [
        {'subject_id': f'usr_gate_{index:02d}', 'role': 'member'}
        for index in range(count)
    ]


def batch_payload(label, litres):
    return {
        'batch_label': label,
        'fuel_grade': GRADE,
        'supplier_label': 'Synthetic A484 Supplier',
        'received_litres': litres,
        'received_date': '2026-12-25',
    }


class ConcurrencyAtomicityGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def open_review(self, path, *, now=BASE_REVIEW):
        store = reviews.PilotAccessReviewRegistry(
            path, now=lambda: now)
        self.addCleanup(store.close)
        return store

    def open_flags(self, path):
        store = flags.FeatureFlagStore(
            path, definitions=FLAG_DEFINITIONS,
            now=lambda: datetime(2026, 12, 21, 12, 0, 0,
                                 tzinfo=timezone.utc))
        self.addCleanup(store.close)
        return store

    def open_batches(self, path):
        store = batches.PilotFuelBatchStore(
            path, now=lambda: BASE_BATCH)
        self.addCleanup(store.close)
        return store

    # ---- access-review atomic decisions and event integrity ----
    def test_access_review_cross_instance_decision_race_is_atomic(self):
        path = self.root / 'access.sqlite3'
        first = self.open_review(path)
        second = self.open_review(path)
        campaign = first.create_campaign(
            TENANT_A, 'race-decisions', reviewer=REVIEWERS,
            subjects=review_subjects(1), due_at=BASE_REVIEW + 3600,
            actor=ADMIN)
        campaign_id = campaign['campaign_id']

        # Opposing decisions on the same subject from two connections:
        # exactly one wins, the loser raises the fixed state error and no
        # contradictory/duplicate event is stored.
        barrier = threading.Barrier(2)

        def decide(store, decision):
            barrier.wait()
            try:
                result = store.decide_subject(
                    TENANT_A, campaign_id, 'usr_gate_00',
                    decision=decision, actor=REVIEWERS)
                return ('ok', decision, result)
            except reviews.AccessReviewStateError as error:
                return ('state', decision, str(error))

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(
                lambda item: decide(*item),
                [(first, 'approve'), (second, 'revoke')]))
        winners = [item for item in outcomes if item[0] == 'ok']
        losers = [item for item in outcomes if item[0] == 'state']
        self.assertEqual(len(winners), 1, outcomes)
        self.assertEqual(len(losers), 1, outcomes)
        self.assertEqual(losers[0][2], 'access review decision is final')
        winning_decision = winners[0][1]
        self.assertTrue(winners[0][2]['changed'])
        final_subject = first.get_subject(
            TENANT_A, campaign_id, 'usr_gate_00')
        self.assertEqual(final_subject['decision'], winning_decision)
        events = first.list_events(TENANT_A, campaign_id=campaign_id)['items']
        decision_events = [
            event for event in events
            if event['subject_id'] == 'usr_gate_00']
        self.assertEqual(len(decision_events), 1)
        self.assertEqual(
            decision_events[0]['action'],
            'subject_approved' if winning_decision == 'approve'
            else 'subject_revoked')
        self.assertEqual(decision_events[0]['detail']['decision'],
                         winning_decision)

        # Same-decision race is idempotent: one changed=True winner and one
        # changed=False reader, still exactly one event.
        same = first.create_campaign(
            TENANT_A, 'same-decisions', reviewer=REVIEWERS,
            subjects=review_subjects(1), due_at=BASE_REVIEW + 3600,
            actor=ADMIN)
        same_id = same['campaign_id']
        barrier = threading.Barrier(2)

        def approve_same(store):
            barrier.wait()
            return store.decide_subject(
                TENANT_A, same_id, 'usr_gate_00',
                decision='approve', actor=REVIEWERS)

        with ThreadPoolExecutor(max_workers=2) as pool:
            same_results = list(pool.map(
                approve_same, [first, second]))
        self.assertEqual(
            sorted(result['changed'] for result in same_results),
            [False, True])
        same_events = first.list_events(
            TENANT_A, campaign_id=same_id)['items']
        self.assertEqual(
            [event['action'] for event in same_events],
            ['campaign_created', 'subject_approved', 'campaign_completed'])

    def test_access_review_duplicate_name_race_returns_conflict_per_tenant(self):
        path = self.root / 'access.sqlite3'
        stores = [self.open_review(path), self.open_review(path)]
        barrier = threading.Barrier(4)

        def create(tenant, store):
            barrier.wait()
            try:
                record = store.create_campaign(
                    tenant, 'shared-name', reviewer=REVIEWERS,
                    subjects=review_subjects(1),
                    due_at=BASE_REVIEW + 3600, actor=ADMIN)
                return ('ok', tenant, record['campaign_id'])
            except reviews.AccessReviewConflictError as error:
                return ('conflict', tenant, str(error))

        tasks = [
            (TENANT_A, stores[0]), (TENANT_A, stores[1]),
            (TENANT_B, stores[0]), (TENANT_B, stores[1]),
        ]
        with ThreadPoolExecutor(max_workers=4) as pool:
            outcomes = list(pool.map(
                lambda item: create(*item), tasks))
        for tenant in (TENANT_A, TENANT_B):
            tenant_outcomes = [item for item in outcomes
                               if item[1] == tenant]
            winners = [item for item in tenant_outcomes if item[0] == 'ok']
            conflicts = [item for item in tenant_outcomes
                         if item[0] == 'conflict']
            self.assertEqual(len(winners), 1, tenant_outcomes)
            self.assertEqual(len(conflicts), 1, tenant_outcomes)
            self.assertEqual(
                conflicts[0][2],
                'access review campaign name already exists for this tenant')
            campaigns = stores[0].list_campaigns(tenant)['items']
            self.assertEqual(len(campaigns), 1)
            self.assertEqual(campaigns[0]['name'], 'shared-name')
            events = stores[0].list_events(tenant)['items']
            self.assertEqual(
                [event['action'] for event in events],
                ['campaign_created'])
            self.assertTrue(all(
                event['tenant_id'] == tenant for event in events))

    def test_access_review_parallel_transitions_complete_once_and_isolate(self):
        path = self.root / 'access.sqlite3'
        stores = [self.open_review(path), self.open_review(path)]
        subject_count = 4
        campaigns = {}
        for tenant in (TENANT_A, TENANT_B):
            created = stores[0].create_campaign(
                tenant, 'shared-campaign', reviewer=REVIEWERS,
                subjects=review_subjects(subject_count),
                due_at=BASE_REVIEW + 3600, actor=ADMIN)
            campaigns[tenant] = created['campaign_id']

        # Every subject has an approve/revoke pair racing across independent
        # connections and tenants. Each pair must yield exactly one winner.
        barriers = {}
        tasks = []
        for tenant in (TENANT_A, TENANT_B):
            for index in range(subject_count):
                subject = f'usr_gate_{index:02d}'
                barrier = threading.Barrier(2)
                barriers[(tenant, subject)] = barrier
                for pair_index, decision in enumerate(('approve', 'revoke')):
                    tasks.append((
                        tenant, subject, decision,
                        stores[pair_index % 2], barrier))

        def decide(task):
            tenant, subject, decision, store, barrier = task
            barrier.wait()
            try:
                result = store.decide_subject(
                    tenant, campaigns[tenant], subject,
                    decision=decision, actor=REVIEWERS)
                return ('ok', tenant, subject, decision, result)
            except reviews.AccessReviewStateError as error:
                return ('state', tenant, subject, decision, str(error))

        with ThreadPoolExecutor(max_workers=8) as pool:
            outcomes = list(pool.map(decide, tasks))
        for tenant in (TENANT_A, TENANT_B):
            for index in range(subject_count):
                subject = f'usr_gate_{index:02d}'
                pair = [item for item in outcomes
                        if item[1] == tenant and item[2] == subject]
                winners = [item for item in pair if item[0] == 'ok']
                losers = [item for item in pair if item[0] == 'state']
                self.assertEqual(len(winners), 1, pair)
                self.assertEqual(len(losers), 1, pair)
                self.assertEqual(
                    losers[0][4], 'access review decision is final')
                final = stores[0].get_subject(
                    tenant, campaigns[tenant], subject)
                self.assertEqual(final['decision'], winners[0][3])
                summary = stores[0].completion_summary(
                    tenant, campaigns[tenant])
                self.assertEqual(summary['total_subjects'], subject_count)
                self.assertEqual(summary['pending_count'], 0)
                self.assertEqual(summary['decided_count'], subject_count)
                self.assertTrue(summary['is_completed'])
                events = stores[0].list_events(
                    tenant, campaign_id=campaigns[tenant])['items']
                self.assertTrue(all(
                    event['tenant_id'] == tenant for event in events))
                actions = [event['action'] for event in events]
                self.assertEqual(actions.count('campaign_created'), 1)
                self.assertEqual(actions.count('campaign_completed'), 1)
                self.assertEqual(
                    len([action for action in actions
                         if action in ('subject_approved',
                                       'subject_revoked')]),
                    subject_count)
                self.assertEqual(len(events), subject_count + 2)
                self.assertEqual(
                    len({event['subject_id'] for event in events
                         if event['action'] in ('subject_approved',
                                                'subject_revoked')}),
                    subject_count)
            # Cross-tenant ids/decisions never leak into the other tenant's
            # list/get/events.
            other = TENANT_B if tenant == TENANT_A else TENANT_A
            self.assertIsNone(stores[0].get_campaign(
                tenant, campaigns[other]))
            self.assertIsNone(stores[0].get_subject(
                tenant, campaigns[other], 'usr_gate_00'))
            other_events = stores[0].list_events(other)['items']
            self.assertTrue(all(
                event['tenant_id'] == other for event in other_events))
            other_campaign_ids = {
                event['campaign_id'] for event in other_events}
            self.assertIn(campaigns[other], other_campaign_ids)
            self.assertNotIn(campaigns[tenant], other_campaign_ids)

    # ---- feature flags: concurrent updates/audit stay consistent ----
    def test_feature_flags_cross_instance_updates_keep_state_and_audit(self):
        path = self.root / 'flags.sqlite3'
        stores = [self.open_flags(path), self.open_flags(path)]
        flag = 'document_uploads'
        # Establish a non-default override for both tenants.
        for tenant in (TENANT_A, TENANT_B):
            result = stores[0].set_flag(
                tenant, flag, True, actor='setup-admin')
            self.assertTrue(result['changed'])

        barrier = threading.Barrier(16)

        def toggle(index):
            tenant = TENANT_A if index % 2 == 0 else TENANT_B
            store = stores[index % 2]
            value = (index // 2) % 2 == 0
            barrier.wait()
            return (tenant, store.set_flag(
                tenant, flag, value, actor=f'worker-{index}'))

        with ThreadPoolExecutor(max_workers=16) as pool:
            outcomes = list(pool.map(toggle, range(16)))
        for tenant in (TENANT_A, TENANT_B):
            tenant_outcomes = [result for owner, result in outcomes
                               if owner == tenant]
            self.assertTrue(all(
                result['tenant_id'] == tenant
                for result in tenant_outcomes))
            audit = stores[0].list_audit(tenant, limit=500)
            self.assertTrue(all(row['tenant_id'] == tenant for row in audit))
            changed = sum(1 for result in tenant_outcomes
                          if result['changed'])
            # One setup audit row plus one row per changed worker result.
            self.assertEqual(len(audit), 1 + changed)
            # Audit rows are newest-first global IDs and each transition's
            # previous_value chains into the next state: no lost updates.
            # The first row is the setup False->True change.
            oldest_first = list(reversed(audit))
            state = False
            for row in oldest_first:
                self.assertEqual(row['previous_value'], state)
                state = row['new_value']
            current = stores[0].evaluate(tenant, flag)['enabled']
            self.assertEqual(current, state)
            self.assertEqual(audit[0]['new_value'], current)
            self.assertEqual(
                len(stores[0].list_overrides(tenant)), 1)
            self.assertEqual(
                stores[0].list_overrides(tenant)[0]['flag'], flag)

    # ---- fuel batches: concurrent drawdowns never lose litres/state ----
    def test_fuel_batch_cross_instance_drawdowns_no_oversell_and_isolated(self):
        path = self.root / 'batches.sqlite3'
        stores = [self.open_batches(path), self.open_batches(path)]
        batch_a = stores[0].create_batch(
            TENANT_A, **batch_payload('Concurrent A', 100))
        batch_b = stores[0].create_batch(
            TENANT_B, **batch_payload('Concurrent B', 50))
        stores[0].pass_batch(TENANT_A, batch_a['batch_id'], actor='qa-a')
        stores[0].pass_batch(TENANT_B, batch_b['batch_id'], actor='qa-b')

        tasks = [
            (TENANT_A, batch_a['batch_id'], f'a-{index}', stores[index % 2])
            for index in range(20)
        ] + [
            (TENANT_B, batch_b['batch_id'], f'b-{index}', stores[index % 2])
            for index in range(6)
        ]

        def draw(task):
            tenant, batch_id, actor, store = task
            try:
                record = store.drawdown_batch(
                    tenant, batch_id, 10, actor=actor)
                return ('ok', tenant, record['remaining_litres'])
            except batches.FuelBatchDrawdownExceededError as error:
                return ('exceeded', tenant, str(error))

        with ThreadPoolExecutor(max_workers=12) as pool:
            outcomes = list(pool.map(draw, tasks))
        for tenant, expected_success, expected_exceeded, received in (
                (TENANT_A, 10, 10, 100),
                (TENANT_B, 5, 1, 50)):
            tenant_outcomes = [item for item in outcomes
                               if item[1] == tenant]
            successes = [item for item in tenant_outcomes
                         if item[0] == 'ok']
            exceeded = [item for item in tenant_outcomes
                        if item[0] == 'exceeded']
            self.assertEqual(len(successes), expected_success)
            self.assertEqual(len(exceeded), expected_exceeded)
            self.assertTrue(all(
                item[2] == 'Drawdown exceeds remaining litres'
                for item in exceeded))
            final = stores[0].get_batch(
                tenant, batch_a['batch_id'] if tenant == TENANT_A
                else batch_b['batch_id'])
            self.assertEqual(final['remaining_litres'], 0)
            self.assertEqual(final['drawn_litres'], received)
            self.assertEqual(final['revision'], 2 + expected_success)
            self.assertTrue(final['is_depleted'])
            history = stores[0].list_history(tenant)
            self.assertEqual(
                [item['action'] for item in history].count('drawn_down'),
                expected_success)
            self.assertEqual(
                len(history), 1 + 1 + expected_success)


if __name__ == '__main__':
    unittest.main()
