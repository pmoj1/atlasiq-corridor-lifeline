"""Synthetic tests for tenant onboarding checklist progress backend (A332).

Temp private SQLite files/in-memory databases and injected deterministic clocks
only; no real tenant data, secrets, network, email, provider or deployment
calls. Proves:
- checklist creation/dependency topological ordering, add-step, deterministic
  perspective view, completion percentage cases (empty, mixed, skipped, all
  done/skipped), secret-free validation and duplicate/dependency errors;
- full step state machine pending/in_progress/blocked/done/skipped with required
  reasons for blocked/skipped, dependency satisfaction on in_progress/done,
  idempotent same-status repeats, terminal done/skipped, blocked escalation
  flag set/clear and append-only audit rows/triggers;
- injected-clock timestamps and read-only blocked-age evaluation across
  explicit/clock overrides, plus own-tenant summary counts;
- strict tenant A/B isolation, persistence over reopen, `:memory:` support,
  closed-store/clock/validation errors, secret-marker non-echo/absence, private
  file permissions and pure stdlib import guard (no external/email/network).
"""
import ast
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline import pilot_onboarding_progress as onboarding
from corridor_lifeline.pilot_onboarding_progress import (
    OnboardingConflict,
    OnboardingDependencyError,
    OnboardingNotFound,
    OnboardingStateError,
    OnboardingStorageError,
    OnboardingValidationError,
    PilotOnboardingProgressStore,
)

T0 = 1_800_000_000.0
UTC = timezone.utc


def _iso(epoch):
    return datetime.fromtimestamp(epoch, UTC).isoformat(timespec='microseconds')


def _dt(epoch):
    return datetime.fromtimestamp(epoch, UTC)


class PilotOnboardingProgressTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.store_path = self.root / 'pilot.sqlite3'
        self.clock = [T0]
        self.store = PilotOnboardingProgressStore(
            self.store_path, now=lambda: self.clock[0])
        self.addCleanup(self.store.close)

    def _steps(self):
        return [
            {'key': 'c', 'label': 'C step', 'depends_on': ['b'], 'position': 0},
            {'key': 'b', 'label': 'B step', 'depends_on': ['a'], 'position': 1},
            {'key': 'a', 'label': 'A step', 'position': 2},
            {'key': 'd', 'label': 'D step', 'position': 1},
        ]

    def _create(self, tenant_id='ten_a', steps=None, **kwargs):
        return self.store.create_checklist(
            tenant_id, steps if steps is not None else self._steps(), **kwargs)

    def _update(self, tenant_id, step_key, status, **kwargs):
        return self.store.update_step(tenant_id, step_key, status, **kwargs)

    def test_create_dependency_order_add_step_audit_validation_and_isolation(self):
        view = self._create('ten_a', actor='op-a@example.invalid')
        self.assertEqual(view['tenant_id'], 'ten_a')
        self.assertEqual(view['generated_at'], _iso(T0))
        self.assertEqual(view['total_steps'], 4)
        self.assertEqual(view['actionable_steps'], 4)
        self.assertEqual(view['counts'], {
            'pending': 4, 'in_progress': 0, 'blocked': 0,
            'done': 0, 'skipped': 0,
        })
        self.assertEqual(view['pending_steps'], 4)
        self.assertEqual(view['in_progress_steps'], 0)
        self.assertEqual(view['blocked_steps'], 0)
        self.assertEqual(view['done_steps'], 0)
        self.assertEqual(view['skipped_steps'], 0)
        self.assertEqual(view['completion_percentage'], 0.0)
        self.assertIs(view['is_complete'], False)
        self.assertIs(view['blocked_escalation_flag'], False)
        self.assertEqual(view['blocked_step_keys'], [])
        # Dependencies precede dependents; ties broken by position then key.
        self.assertEqual(view['order'], ['d', 'a', 'b', 'c'])
        self.assertEqual([step['step_key'] for step in view['steps']],
                         ['d', 'a', 'b', 'c'])
        by_key = {step['step_key']: step for step in view['steps']}
        self.assertEqual(by_key['a']['depends_on'], [])
        self.assertEqual(by_key['b']['depends_on'], ['a'])
        self.assertEqual(by_key['c']['depends_on'], ['b'])
        self.assertEqual(by_key['d']['depends_on'], [])
        self.assertEqual(by_key['b']['position'], 1)
        self.assertEqual(by_key['a']['position'], 2)
        self.assertEqual(by_key['a']['label'], 'A step')
        for step in view['steps']:
            self.assertEqual(step['tenant_id'], 'ten_a')
            self.assertEqual(step['status'], 'pending')
            self.assertEqual(step['reason'], '')
            self.assertIs(step['escalation_flag'], False)
            self.assertIsNone(step['blocked_at'])
            self.assertIsNone(step['blocked_age_hours'])
            self.assertEqual(step['created_at'], _iso(T0))
            self.assertEqual(step['updated_at'], _iso(T0))
            self.assertEqual(step['status_changed_at'], _iso(T0))
            self.assertIsNone(step['completed_at'])
            self.assertEqual(step['created_by'], 'op-a@example.invalid')
            self.assertEqual(step['updated_by'], 'op-a@example.invalid')

        # Registration audit rows newest first; fixed metadata only.
        audit = self.store.list_audit('ten_a')
        self.assertEqual([row['id'] for row in audit], [4, 3, 2, 1])
        self.assertEqual([row['step_key'] for row in audit],
                         ['d', 'c', 'b', 'a'])
        self.assertTrue(all(row['at'] == _iso(T0) and
                            row['tenant_id'] == 'ten_a' and
                            row['actor'] == 'op-a@example.invalid' and
                            row['action'] == 'step_registered' and
                            row['from_status'] is None and
                            row['to_status'] == 'pending' and
                            row['reason'] == '' for row in audit))
        self.assertTrue(all(set(row) == {
            'id', 'at', 'tenant_id', 'step_key', 'actor', 'action',
            'from_status', 'to_status', 'reason'} for row in audit))

        # Duplicate checklist conflict unchanged audit; same steps allowed B.
        with self.assertRaises(OnboardingConflict) as caught:
            self._create('ten_a')
        self.assertEqual(str(caught.exception),
                         'Onboarding checklist already exists for tenant')
        self.assertEqual(len(self.store.list_audit('ten_a')), 4)
        view_b = self._create('ten_b')
        self.assertEqual(view_b['tenant_id'], 'ten_b')
        self.assertEqual([step['step_key'] for step in view_b['steps']],
                         ['d', 'a', 'b', 'c'])
        self.assertEqual([row['tenant_id'] for row in
                          self.store.list_audit('ten_b')], ['ten_b'] * 4)
        self.assertEqual(len(self.store.list_audit('ten_a')), 4)

        # add_step validates existing dependencies/duplicates and appends audit.
        self.clock[0] = T0 + 10
        step_e = self.store.add_step(
            'ten_a', 'e', label='E step', depends_on=['d'], position=5,
            actor='op-2@example.invalid')
        self.assertEqual(step_e['step_key'], 'e')
        self.assertEqual(step_e['depends_on'], ['d'])
        self.assertEqual(step_e['position'], 5)
        self.assertEqual(step_e['status'], 'pending')
        self.assertEqual(step_e['created_at'], _iso(T0 + 10))
        self.assertEqual(step_e['created_by'], 'op-2@example.invalid')
        with self.assertRaises(OnboardingConflict):
            self.store.add_step('ten_a', 'e')
        with self.assertRaises(OnboardingDependencyError) as caught:
            self.store.add_step('ten_a', 'f', depends_on=['missing'])
        self.assertEqual(str(caught.exception), 'Unknown dependency: missing')
        with self.assertRaises(OnboardingDependencyError):
            self.store.add_step('ten_a', 'selfy', depends_on=['selfy'])
        with self.assertRaises(OnboardingDependencyError):
            self.store.add_step('ten_a', 'dupdep', depends_on=['a', 'a'])
        after_add = self.store.get_checklist('ten_a')
        self.assertEqual(after_add['total_steps'], 5)
        self.assertEqual(after_add['order'], ['d', 'a', 'b', 'c', 'e'])
        self.assertEqual(len(self.store.list_audit('ten_a')), 5)
        self.assertEqual(self.store.get_step('ten_a', 'e')['status'], 'pending')
        self.assertIsNone(self.store.get_step('ten_b', 'e'))
        self.assertIsNone(self.store.get_step('ten_a', 'zzz'))
        self.assertEqual(self.store.get_step('ten_a', 'e', at=_dt(T0 + 20))
                         ['status'], 'pending')
        for bad_key in ('', 'BAD', 'has space', 'x' * 65, None):
            with self.assertRaises(OnboardingValidationError):
                self.store.get_step('ten_a', bad_key)

        # Validation of creation inputs/secret rejection without writes/leaks.
        secret_marker = 'SYNTHETIC-A332-SECRET-MARKER-9f3a'
        invalid_step_lists = [
            [], 'steps', None,
            [{'key': 'BAD'}], [{'key': 'a'}, {'key': 'a'}],
            [{'key': 'a', 'depends_on': ['a']}],
            [{'key': 'a', 'depends_on': ['missing']}],
            [{'key': 'a', 'depends_on': ['b']},
             {'key': 'b', 'depends_on': ['a']}],
            [{'key': 'a', 'depends_on': 'b'}],
            [{'key': 'a', 'depends_on': ['b', 'b']}],
            [{'key': 'a', 'position': True}],
            [{'key': 'a', 'position': -1}],
            [{'key': 'a', 'position': '1'}],
            [{'key': 'a', 'position': 100001}],
            [{'key': 'a', 'unknown': secret_marker}],
            [{'key': 'a', 'label': f'password={secret_marker}'}],
            [{'key': 'a', 'label': 'x' * 201}],
            [{'key': 'a', 'label': 'bad\nlabel'}],
            [{'key': 'a'}] * 101,
            ['not-a-dict'],
        ]
        for steps in invalid_step_lists:
            with self.subTest(steps=steps if not isinstance(steps, list)
                              else str(steps)[:80]):
                with self.assertRaises((
                        OnboardingValidationError, OnboardingDependencyError)) as caught:
                    self.store.create_checklist('ten_bad', steps)
                self.assertNotIn(secret_marker, str(caught.exception))
        for kwargs in (
                {'actor': f'token={secret_marker}'},
                {'actor': 'x' * 255}, {'actor': 'bad\nactor'},
                {'actor': 12}):
            with self.assertRaises(OnboardingValidationError) as caught:
                self.store.create_checklist('ten_bad', [{'key': 'a'}], **kwargs)
            self.assertNotIn(secret_marker, str(caught.exception))
        self.assertEqual(self.store.get_checklist('ten_bad')['total_steps'], 0)
        self.assertEqual(self.store.list_audit('ten_bad'), [])
        self.assertNotIn(secret_marker.encode('utf-8'),
                         self.store_path.read_bytes())
        # Missing tenant checklist view is a deterministic empty checklist.
        empty_tenant = self.store.get_checklist('ten_empty')
        self.assertEqual(empty_tenant['total_steps'], 0)
        self.assertEqual(empty_tenant['completion_percentage'], 0.0)
        self.assertIs(empty_tenant['is_complete'], False)
        self.assertEqual(empty_tenant['steps'], [])
        self.assertEqual(empty_tenant['order'], [])

    def test_state_machine_dependencies_reasons_escalation_idempotence_and_audit(self):
        self._create('ten_a', [
            {'key': 'a', 'position': 0},
            {'key': 'b', 'depends_on': ['a'], 'position': 1},
            {'key': 'c', 'depends_on': ['b'], 'position': 2},
            {'key': 'd', 'position': 3},
            {'key': 'e', 'position': 4},
        ])
        initial_audit = len(self.store.list_audit('ten_a'))
        self.assertEqual(initial_audit, 5)

        # Dependency not satisfied prevents in_progress and leaves state/audit.
        with self.assertRaises(OnboardingDependencyError) as caught:
            self._update('ten_a', 'b', 'in_progress', at=_dt(T0 + 1))
        self.assertIn('Step dependencies are not satisfied: a',
                      str(caught.exception))
        self.assertEqual(self.store.get_step('ten_a', 'b')['status'], 'pending')
        self.assertEqual(len(self.store.list_audit('ten_a')), initial_audit)

        # pending -> in_progress -> done; timestamps/audit/actor recorded.
        started = self._update(
            'ten_a', 'a', 'in_progress', at=_dt(T0 + 10), actor='op-1')
        self.assertIs(started['changed'], True)
        self.assertEqual(started['step']['status'], 'in_progress')
        self.assertEqual(started['step']['updated_at'], _iso(T0 + 10))
        self.assertEqual(started['step']['status_changed_at'], _iso(T0 + 10))
        self.assertEqual(started['step']['updated_by'], 'op-1')
        self.assertIsNone(started['step']['completed_at'])
        self.assertEqual(started['audit']['from_status'], 'pending')
        self.assertEqual(started['audit']['to_status'], 'in_progress')
        done_a = self._update(
            'ten_a', 'a', 'done', at=_dt(T0 + 20), actor='op-2')
        self.assertEqual(done_a['step']['status'], 'done')
        self.assertEqual(done_a['step']['completed_at'], _iso(T0 + 20))
        self.assertEqual(done_a['step']['updated_by'], 'op-2')
        self.assertEqual(done_a['audit']['from_status'], 'in_progress')
        self.assertEqual(done_a['audit']['to_status'], 'done')

        # b now can start; blocked/skip require reasons; escalation flag set.
        self._update('ten_a', 'b', 'in_progress', at=_dt(T0 + 30))
        audit_before_missing = len(self.store.list_audit('ten_a'))
        for missing_reason in (None, '', '   '):
            with self.assertRaises(OnboardingValidationError) as caught:
                self._update('ten_a', 'b', 'blocked', reason=missing_reason,
                             at=_dt(T0 + 35))
            self.assertEqual(str(caught.exception),
                             'A reason is required for blocked status')
        self.assertEqual(len(self.store.list_audit('ten_a')),
                         audit_before_missing)
        blocked = self._update(
            'ten_a', 'b', 'blocked', reason='  Waiting for handover  ',
            at=_dt(T0 + 40), actor='op-3')
        self.assertEqual(blocked['step']['status'], 'blocked')
        self.assertEqual(blocked['step']['reason'], 'Waiting for handover')
        self.assertIs(blocked['step']['escalation_flag'], True)
        self.assertEqual(blocked['step']['blocked_at'], _iso(T0 + 40))
        self.assertEqual(blocked['step']['blocked_age_hours'], 0.0)
        self.assertEqual(blocked['checklist']['blocked_escalation_flag'], True)
        self.assertEqual(blocked['checklist']['blocked_step_keys'], ['b'])
        self.assertEqual(blocked['checklist']['completion_percentage'], 20.0)
        self.assertEqual(blocked['audit']['from_status'], 'in_progress')
        self.assertEqual(blocked['audit']['to_status'], 'blocked')
        self.assertEqual(blocked['audit']['reason'], 'Waiting for handover')
        audit_after_block = len(self.store.list_audit('ten_a'))

        # Same-status repeats are idempotent no-ops with no extra audit rows.
        noop = self._update('ten_a', 'b', 'blocked', at=_dt(T0 + 41))
        self.assertIs(noop['changed'], False)
        self.assertIsNone(noop['audit'])
        noop_same = self._update(
            'ten_a', 'b', 'blocked', reason='Waiting for handover',
            at=_dt(T0 + 42))
        self.assertIs(noop_same['changed'], False)
        self.assertEqual(len(self.store.list_audit('ten_a')), audit_after_block)
        # Reason update while staying blocked is allowed/audited; blocked_at kept.
        edited = self._update(
            'ten_a', 'b', 'blocked', reason='Updated blocker',
            at=_dt(T0 + 45), actor='op-4')
        self.assertIs(edited['changed'], True)
        self.assertEqual(edited['step']['reason'], 'Updated blocker')
        self.assertEqual(edited['step']['blocked_at'], _iso(T0 + 40))
        self.assertEqual(edited['audit']['from_status'], 'blocked')
        self.assertEqual(edited['audit']['to_status'], 'blocked')
        self.assertEqual(edited['audit']['reason'], 'Updated blocker')
        self.assertEqual(len(self.store.list_audit('ten_a')), audit_after_block + 1)

        # Leaving blocked clears escalation/blocked_at/reason; skipped terminal.
        unblocked = self._update(
            'ten_a', 'b', 'in_progress', at=_dt(T0 + 50))
        self.assertEqual(unblocked['step']['status'], 'in_progress')
        self.assertEqual(unblocked['step']['reason'], '')
        self.assertIs(unblocked['step']['escalation_flag'], False)
        self.assertIsNone(unblocked['step']['blocked_at'])
        self.assertIsNone(unblocked['step']['completed_at'])
        self.assertIs(unblocked['checklist']['blocked_escalation_flag'], False)
        with self.assertRaises(OnboardingValidationError) as caught:
            self._update('ten_a', 'b', 'skipped', at=_dt(T0 + 55))
        self.assertEqual(str(caught.exception),
                         'A reason is required for skipped status')
        skipped = self._update(
            'ten_a', 'b', 'skipped', reason='Waived for synthetic pilot',
            at=_dt(T0 + 60))
        self.assertEqual(skipped['step']['status'], 'skipped')
        self.assertEqual(skipped['step']['reason'], 'Waived for synthetic pilot')
        self.assertIs(skipped['step']['escalation_flag'], False)
        self.assertIsNone(skipped['step']['blocked_at'])
        self.assertIsNone(skipped['step']['completed_at'])
        audit_before_terminal = len(self.store.list_audit('ten_a'))
        for target in ('pending', 'in_progress', 'blocked', 'done'):
            with self.subTest(target=target):
                with self.assertRaises(OnboardingStateError) as caught:
                    self._update('ten_a', 'b', target, reason='x')
                self.assertIn('Invalid step status transition',
                              str(caught.exception))
        self.assertEqual(len(self.store.list_audit('ten_a')),
                         audit_before_terminal)

        # Skipped prerequisite satisfies dependency for c.
        self._update('ten_a', 'c', 'in_progress', at=_dt(T0 + 70))
        self._update('ten_a', 'c', 'pending', at=_dt(T0 + 75))
        self._update('ten_a', 'c', 'in_progress', at=_dt(T0 + 80))
        done_c = self._update('ten_a', 'c', 'done', at=_dt(T0 + 90))
        self.assertEqual(done_c['step']['completed_at'], _iso(T0 + 90))
        self.assertEqual(done_c['checklist']['completion_percentage'], 50.0)

        # pending -> blocked -> pending; pending -> in_progress -> done.
        blocked_d = self._update(
            'ten_a', 'd', 'blocked', reason='Synthetic hold',
            at=_dt(T0 + 100))
        self.assertEqual(blocked_d['checklist']['blocked_escalation_flag'], True)
        self.assertEqual(blocked_d['checklist']['blocked_step_keys'], ['d'])
        unblocked_d = self._update('ten_a', 'd', 'pending', at=_dt(T0 + 105))
        self.assertEqual(unblocked_d['step']['status'], 'pending')
        self.assertEqual(unblocked_d['step']['reason'], '')
        self.assertIs(unblocked_d['checklist']['blocked_escalation_flag'], False)
        self._update('ten_a', 'd', 'in_progress', at=_dt(T0 + 110))
        done_d = self._update('ten_a', 'd', 'done', at=_dt(T0 + 120))
        self.assertEqual(done_d['step']['completed_at'], _iso(T0 + 120))

        # pending -> skipped with required reason; pending -> done invalid.
        with self.assertRaises(OnboardingValidationError) as caught:
            self._update('ten_a', 'e', 'skipped', at=_dt(T0 + 130))
        self.assertEqual(str(caught.exception),
                         'A reason is required for skipped status')
        skipped_e = self._update(
            'ten_a', 'e', 'skipped', reason='Not applicable synthetic',
            at=_dt(T0 + 135))
        self.assertEqual(skipped_e['step']['status'], 'skipped')
        self.assertEqual(skipped_e['step']['reason'], 'Not applicable synthetic')
        final = self.store.get_checklist('ten_a', at=_dt(T0 + 140))
        self.assertEqual(final['counts'], {
            'pending': 0, 'in_progress': 0, 'blocked': 0,
            'done': 3, 'skipped': 2,
        })
        self.assertEqual(final['total_steps'], 5)
        self.assertEqual(final['actionable_steps'], 3)
        self.assertEqual(final['completion_percentage'], 100.0)
        self.assertIs(final['is_complete'], True)
        self.assertIs(final['blocked_escalation_flag'], False)
        self.assertEqual(final['blocked_step_keys'], [])

        # Direct invalid transitions, missing/foreign, malformed status/reason.
        with self.assertRaises(OnboardingStateError) as caught:
            self._update('ten_a', 'a', 'blocked', reason='x')
        self.assertIn('Invalid step status transition: done -> blocked',
                      str(caught.exception))
        with self.assertRaises(OnboardingStateError) as caught:
            self._update('ten_a', 'a', 'done', reason='changed')
        self.assertEqual(str(caught.exception),
                         'Step reason cannot be changed in status done')
        noop_done = self._update('ten_a', 'a', 'done')
        self.assertIs(noop_done['changed'], False)
        with self.assertRaises(OnboardingValidationError) as caught:
            self._update('ten_a', 'a', 'cancelled')
        self.assertIn('status must be one of: pending, in_progress, blocked, '
                      'done, skipped', str(caught.exception))
        with self.assertRaises(OnboardingNotFound) as caught:
            self._update('ten_a', 'missing', 'in_progress')
        self.assertEqual(str(caught.exception), 'Onboarding step not found')
        with self.assertRaises(OnboardingNotFound):
            self._update('ten_missing', 'a', 'in_progress')
        audit_before_bad = len(self.store.list_audit('ten_a'))
        secret_marker = 'SYNTHETIC-A332-REASON-SECRET-7d1c'
        for bad_reason in (f'password={secret_marker}', 'bad\nreason',
                           'x' * 501, 12):
            with self.subTest(reason=bad_reason):
                with self.assertRaises(OnboardingValidationError) as caught:
                    self._update('ten_a', 'a', 'done', reason=bad_reason)
                self.assertNotIn(secret_marker, str(caught.exception))
        with self.assertRaises(OnboardingValidationError) as caught:
            self._update('ten_a', 'a', 'in_progress',
                         actor=f'Bearer {secret_marker}')
        self.assertNotIn(secret_marker, str(caught.exception))
        for bad_at in (datetime(2026, 1, 1), '2026-01-01T00:00:00',
                       'bad-time', True):
            with self.assertRaises(OnboardingValidationError):
                self._update('ten_a', 'a', 'in_progress', at=bad_at)
        self.assertEqual(self.store.get_step('ten_a', 'a')['status'], 'done')
        self.assertEqual(len(self.store.list_audit('ten_a')), audit_before_bad)

        # Audit is append-only via SQLite triggers; own tenant only/filter.
        connection = sqlite3.connect(self.store_path)
        try:
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    'UPDATE pilot_onboarding_audit SET actor=? WHERE id=1',
                    ('tampered',))
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute('DELETE FROM pilot_onboarding_audit WHERE id=1')
            db_text = json.dumps(
                connection.execute('SELECT * FROM pilot_onboarding_audit').fetchall(),
                default=str)
        finally:
            connection.close()
        self.assertNotIn(secret_marker, db_text)
        self.assertNotIn(secret_marker.encode('utf-8'),
                         self.store_path.read_bytes())
        rows = self.store.list_audit('ten_a', limit=2, offset=1)
        self.assertEqual(len(rows), 2)
        self.assertEqual([row['id'] for row in rows],
                         [rows[0]['id'], rows[0]['id'] - 1])
        self.assertEqual(self.store.list_audit('ten_a', step_key='a')[0]
                         ['step_key'], 'a')
        self.assertEqual(self.store.list_audit('ten_other'), [])

    def test_completion_percentages_blocked_age_clock_and_readonly_checks(self):
        # Empty tenant.
        empty = self.store.get_checklist('ten_empty')
        self.assertEqual(empty['total_steps'], 0)
        self.assertEqual(empty['actionable_steps'], 0)
        self.assertEqual(empty['completion_percentage'], 0.0)
        self.assertIs(empty['is_complete'], False)
        self.assertIs(empty['blocked_escalation_flag'], False)

        # All skipped checklist -> 100% complete, not blocked.
        self._create('ten_skipped', [
            {'key': 'a'}, {'key': 'b'},
        ])
        self._update('ten_skipped', 'a', 'skipped', reason='Not applicable')
        self._update('ten_skipped', 'b', 'skipped', reason='Not applicable')
        all_skipped = self.store.get_checklist('ten_skipped')
        self.assertEqual(all_skipped['total_steps'], 2)
        self.assertEqual(all_skipped['actionable_steps'], 0)
        self.assertEqual(all_skipped['skipped_steps'], 2)
        self.assertEqual(all_skipped['completion_percentage'], 100.0)
        self.assertIs(all_skipped['is_complete'], True)
        self.assertIs(all_skipped['blocked_escalation_flag'], False)

        # Mixed checklist: completion progression and blocked age from clock.
        self._create('ten_mixed', [
            {'key': 'a', 'position': 0},
            {'key': 'b', 'position': 1},
            {'key': 'c', 'position': 2},
            {'key': 'd', 'position': 3},
        ])
        self.clock[0] = T0 + 100
        self._update('ten_mixed', 'a', 'in_progress', at=_dt(T0 + 100))
        self._update('ten_mixed', 'a', 'done', at=_dt(T0 + 110))
        self._update('ten_mixed', 'b', 'skipped', reason='Skipped synthetic',
                     at=_dt(T0 + 120))
        self._update('ten_mixed', 'c', 'in_progress', at=_dt(T0 + 130))
        blocked = self._update(
            'ten_mixed', 'd', 'blocked', reason='Waiting for backup proof',
            at=_dt(T0 + 200))
        self.assertEqual(blocked['step']['blocked_age_hours'], 0.0)
        mixed = blocked['checklist']
        self.assertEqual(mixed['counts'], {
            'pending': 0, 'in_progress': 1, 'blocked': 1,
            'done': 1, 'skipped': 1,
        })
        self.assertEqual(mixed['total_steps'], 4)
        self.assertEqual(mixed['actionable_steps'], 3)
        self.assertEqual(mixed['completion_percentage'], 33.33)
        self.assertIs(mixed['is_complete'], False)
        self.assertIs(mixed['blocked_escalation_flag'], True)
        self.assertEqual(mixed['blocked_step_keys'], ['d'])
        self.assertEqual(mixed['generated_at'], _iso(T0 + 200))
        self.assertEqual(mixed['order'], ['a', 'b', 'c', 'd'])
        d_step = next(step for step in mixed['steps']
                      if step['step_key'] == 'd')
        self.assertIs(d_step['escalation_flag'], True)
        self.assertEqual(d_step['blocked_at'], _iso(T0 + 200))
        self.assertEqual(d_step['blocked_age_hours'], 0.0)

        # Injected clock/explicit `at` re-ages blocked step read-only.
        before_audit = self.store.list_audit('ten_mixed')
        before_steps = self.store.get_checklist('ten_mixed', at=_dt(T0 + 200))
        self.clock[0] = T0 + 200 + 3600
        aged = self.store.get_checklist('ten_mixed')
        self.assertEqual(aged['generated_at'], _iso(T0 + 200 + 3600))
        self.assertEqual(next(step for step in aged['steps']
                              if step['step_key'] == 'd')
                         ['blocked_age_hours'], 1.0)
        self.assertEqual(self.store.get_step('ten_mixed', 'd')
                         ['blocked_age_hours'], 1.0)
        explicit = self.store.get_checklist(
            'ten_mixed', at=_dt(T0 + 200 + 1800))
        self.assertEqual(explicit['generated_at'], _iso(T0 + 200 + 1800))
        self.assertEqual(next(step for step in explicit['steps']
                              if step['step_key'] == 'd')
                         ['blocked_age_hours'], 0.5)
        self.assertEqual(self.store.get_checklist('ten_mixed', at=_dt(T0 + 200)),
                         before_steps)
        self.assertEqual(self.store.list_audit('ten_mixed'), before_audit)
        for bad_at in (datetime(2026, 1, 1), '2026-01-01T00:00:00',
                       'bad-time', object()):
            with self.assertRaises(OnboardingValidationError):
                self.store.get_checklist('ten_mixed', at=bad_at)

        # Two done of three applicable -> 66.67; all applicable done -> 100%.
        self._update('ten_mixed', 'c', 'done', at=_dt(T0 + 5000))
        middle = self.store.get_checklist('ten_mixed', at=_dt(T0 + 5000))
        self.assertEqual(middle['done_steps'], 2)
        self.assertEqual(middle['completion_percentage'], 66.67)
        self.assertIs(middle['is_complete'], False)
        self.assertIs(middle['blocked_escalation_flag'], True)
        self._update('ten_mixed', 'd', 'in_progress', at=_dt(T0 + 5100))
        self.assertIs(self.store.get_checklist(
            'ten_mixed', at=_dt(T0 + 5100))['blocked_escalation_flag'], False)
        final = self._update('ten_mixed', 'd', 'done', at=_dt(T0 + 5200))
        self.assertEqual(final['checklist']['done_steps'], 3)
        self.assertEqual(final['checklist']['skipped_steps'], 1)
        self.assertEqual(final['checklist']['completion_percentage'], 100.0)
        self.assertIs(final['checklist']['is_complete'], True)
        self.assertIs(final['checklist']['blocked_escalation_flag'], False)
        self.assertEqual(final['checklist']['blocked_step_keys'], [])

    def test_tenant_isolation_persistence_validation_closed_memory_no_external(self):
        # Same step keys in two tenants are independent.
        self._create('ten_a', [{'key': 'a'}, {'key': 'b'}])
        self._create('ten_b', [{'key': 'a'}, {'key': 'z'}])
        self._update('ten_a', 'a', 'in_progress', at=_dt(T0 + 10))
        self._update('ten_a', 'a', 'done', at=_dt(T0 + 20))
        self.assertEqual(self.store.get_step('ten_a', 'a')['status'], 'done')
        self.assertEqual(self.store.get_step('ten_b', 'a')['status'], 'pending')
        self.assertIsNone(self.store.get_step('ten_a', 'z'))
        self.assertIsNone(self.store.get_step('ten_b', 'b'))
        self.assertEqual(
            [step['step_key'] for step in
             self.store.get_checklist('ten_a')['steps']], ['a', 'b'])
        self.assertEqual(
            [step['step_key'] for step in
             self.store.get_checklist('ten_b')['steps']], ['a', 'z'])
        with self.assertRaises(OnboardingNotFound):
            self._update('ten_a', 'z', 'in_progress')
        with self.assertRaises(OnboardingNotFound):
            self._update('ten_b', 'b', 'in_progress')
        self.assertEqual(self.store.get_step('ten_b', 'z')['status'], 'pending')
        self.assertNotIn('ten_b', json.dumps(self.store.list_audit('ten_a')))
        self.assertNotIn('ten_a', json.dumps(self.store.list_audit('ten_b')))

        # File/dir privacy and persistence over reopen including audit/triggers.
        self.assertEqual(stat.S_IMODE(os.stat(self.store_path).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(self.root).st_mode), 0o700)
        self.store.close()
        reopened = PilotOnboardingProgressStore(
            self.store_path, now=lambda: self.clock[0])
        self.addCleanup(reopened.close)
        self.store = reopened
        self.assertEqual(reopened.get_step('ten_a', 'a')['status'], 'done')
        self.assertEqual(reopened.get_step('ten_b', 'a')['status'], 'pending')
        self.assertEqual(
            [row['action'] for row in reopened.list_audit('ten_a')],
            ['step_status_changed', 'step_status_changed',
             'step_registered', 'step_registered'])
        self._update('ten_b', 'a', 'in_progress', at=_dt(T0 + 30))
        self.assertEqual(reopened.get_step('ten_b', 'a')['status'],
                         'in_progress')
        connection = sqlite3.connect(self.store_path)
        try:
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    'UPDATE pilot_onboarding_audit SET reason=? WHERE id=1',
                    ('tampered',))
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute('DELETE FROM pilot_onboarding_audit')
        finally:
            connection.close()

        # :memory: store and injected aware-datetime clock work independently.
        memory = PilotOnboardingProgressStore(
            ':memory:', now=lambda: _dt(T0))
        self.addCleanup(memory.close)
        memory.create_checklist('ten_mem', [{'key': 'a'}])
        memory.update_step('ten_mem', 'a', 'in_progress')
        memory.update_step('ten_mem', 'a', 'done')
        self.assertEqual(memory.get_checklist('ten_mem')
                         ['completion_percentage'], 100.0)
        self.assertIsNone(memory.get_step('other', 'a'))
        self.assertEqual(memory.get_step('ten_mem', 'a')['created_at'],
                         _iso(T0))

        # Validation/secret-free errors and closed-store/bad-clock failures.
        secret_marker = 'SYNTHETIC-A332-VALIDATION-SECRET-5c2d'
        for tenant_id in ('', None, 'bad id', 'bad\nid', 'x' * 201, 4):
            with self.assertRaises(OnboardingValidationError):
                self.store.get_checklist(tenant_id)
        for bad_step in (
                {'key': 'a', 'label': f'secret={secret_marker}'},
                {'key': 'a', 'label': 'bad\nlabel'},
                {'key': 'a', 'position': True},
                {'key': 'a', 'depends_on': ['missing']},
                {'key': 'a', 'extra': secret_marker}):
            with self.assertRaises((OnboardingValidationError,
                                    OnboardingDependencyError)) as caught:
                self.store.create_checklist('ten_new', [bad_step])
            self.assertNotIn(secret_marker, str(caught.exception))
        with self.assertRaises(OnboardingValidationError):
            self.store.list_audit('ten_a', step_key='BAD')
        with self.assertRaises(OnboardingValidationError):
            reopened.update_step('ten_a', 'a', 'in_progress',
                                 actor=f'token={secret_marker}')
        with self.assertRaises(OnboardingValidationError):
            reopened.update_step('ten_a', 'a', 'done', reason='bad\nreason')
        reopened.close()
        for operation in (
                lambda: reopened.get_checklist('ten_a'),
                lambda: reopened.get_step('ten_a', 'a'),
                lambda: reopened.create_checklist('ten_x', [{'key': 'a'}]),
                lambda: reopened.add_step('ten_a', 'q'),
                lambda: reopened.update_step('ten_a', 'a', 'in_progress'),
                lambda: reopened.list_audit('ten_a')):
            with self.assertRaises(OnboardingStorageError):
                operation()
        with self.assertRaises(ValueError):
            PilotOnboardingProgressStore(self.store_path, now='not-callable')
        for bad_clock in (
                lambda: datetime(2026, 1, 1),
                lambda: '2026-01-01T00:00:00',
                lambda: 'bad-time',
                lambda: float('nan'),
                lambda: (_ for _ in ()).throw(RuntimeError('clock boom'))):
            store = PilotOnboardingProgressStore(
                self.store_path, now=bad_clock)
            self.addCleanup(store.close)
            with self.assertRaises(OnboardingValidationError) as caught:
                store.get_checklist('ten_a')
            self.assertEqual(str(caught.exception),
                             'Onboarding clock is invalid')
        self.assertNotIn(secret_marker.encode('utf-8'),
                         self.store_path.read_bytes())

        # Pure stdlib/SQLite-only imports; no network/email/external send hooks.
        source = Path(onboarding.__file__).read_text(encoding='utf-8')
        tree = ast.parse(source)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split('.')[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split('.')[0])
        self.assertTrue(imported.issubset({
            '__future__', 'datetime', 'heapq', 'json', 'math', 'os',
            'pathlib', 're', 'sqlite3', 'threading', 'time', 'tenant_auth',
        }), imported)
        for forbidden in ('send', 'notify', 'deliver', 'smtp', 'webhook',
                          'request'):
            self.assertFalse(hasattr(onboarding, forbidden))
        self.assertEqual(memory.list_audit('ten_mem')[0]['tenant_id'], 'ten_mem')


if __name__ == '__main__':
    unittest.main()
