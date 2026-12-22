"""Synthetic tests for A501 tenant-scoped 2am decision briefs + outcome logging.

Temp private SQLite files and deterministic injected clocks/IDs only; no real
customer data, credentials, secrets, network, email, provider or external
calls. Covers: deterministic brief composition (signal, P50/P80, runway breach,
ranked moves with modelled cost/lead-time, latest safe dispatch, approval
required), decision lifecycle proposed/approved/rejected/executed, outcome
logging predicted vs actual, strictly separated modelled/measured savings
ledger, tenant isolation, append-only audit, private storage/triggers and
fixed secret-free errors.
"""
import ast
import copy
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline import pilot_decision_briefs as db
from corridor_lifeline.pilot_decision_briefs import (
    DecisionBriefsConflictError,
    DecisionBriefsLimitError,
    DecisionBriefsNotFoundError,
    DecisionBriefsStateError,
    DecisionBriefsStorageError,
    DecisionBriefsValidationError,
    PilotDecisionBriefsRegistry,
    compose_decision_brief,
)

UTC = timezone.utc
T0 = datetime(2026, 12, 22, 18, 0, tzinfo=UTC)
TENANT_A = 'ten_a501_alpha'
TENANT_B = 'ten_b501_beta'
ACTOR = 'synthetic-2am-operator'
APPROVER = 'synthetic-duty-manager'
EXECUTOR = 'synthetic-shift-lead'
CLERK = 'synthetic-metrics-clerk'
SECRET_MARKER = 'SYNTHETIC-A501-SECRET-MARKER-91c4'
EMAIL_FIXTURE = 'synthetic.person@example.test'
PHONE_FIXTURE = '+61 400 000 000'
URL_FIXTURE = 'https://example.test/synthetic'


def iso(value):
    return value.astimezone(UTC).isoformat(timespec='microseconds')


def generated_id(prefix, number):
    return prefix + format(number, '024x')


def next_id_generator():
    counter = [0]

    def generate(prefix):
        counter[0] += 1
        return generated_id(prefix, counter[0])

    return generate


def sample_inputs(prefix='a'):
    measured = T0 - timedelta(hours=2)
    return {
        'signal': {
            'code': 'low_fuel_reserve',
            'label': f'{prefix} low fuel reserve signal',
            'site_id': f'{prefix}-site-001',
            'observed_at': T0 - timedelta(minutes=15),
            'severity': 'high',
            'source_label': 'synthetic',
        },
        'forecast': {
            'model_label': 'synthetic_runway_model_v1',
            'p50_hours': 8.0,
            'p80_hours': 12.0,
        },
        'runway': {
            'measured_at': measured,
            'hours_to_reserve': 10.0,
            'safety_buffer_hours': 2.0,
        },
        'moves': [
            {
                'code': 'bring_forward',
                'label': 'Bring delivery forward',
                'modelled_cost': 420.5,
                'modelled_lead_time_hours': 3.0,
                'modelled_hours_gained': 6.5,
                'cost_unit_label': 'synthetic_aud',
            },
            {
                'code': 'reduce_burn',
                'label': 'Reduce burn',
                'modelled_cost': 0.0,
                'modelled_lead_time_hours': 0.5,
                'modelled_hours_gained': 6.5,
            },
            {
                'code': 'emergency_topup',
                'label': 'Emergency top-up',
                'modelled_cost': 900.0,
                'modelled_lead_time_hours': 1.5,
                'modelled_hours_gained': 9.0,
            },
        ],
    }


class PilotDecisionBriefsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / 'private-data'
        self.path = self.root / 'decisions.sqlite3'
        self.clock = [T0]
        self.store = PilotDecisionBriefsRegistry(
            ':memory:', now=lambda: self.clock[0],
            id_generator=next_id_generator())
        self.addCleanup(self.store.close)

    def inputs(self, prefix='a'):
        return sample_inputs(prefix)

    def propose(self, tenant=TENANT_A, store=None, actor=ACTOR, at=T0,
                decision_id=None, **overrides):
        target = self.store if store is None else store
        data = self.inputs()
        data.update(overrides)
        return target.propose_decision(
            tenant, actor=actor, at=at, decision_id=decision_id, **data)

    def executed(self, tenant=TENANT_A, store=None, decision_id=None,
                 prefix='a'):
        target = self.store if store is None else store
        record = self.propose(
            tenant=tenant, store=target, at=T0, decision_id=decision_id,
            **self.inputs(prefix))
        target.approve_decision(
            tenant, record['decision_id'], actor=APPROVER,
            at=T0 + timedelta(hours=1))
        target.execute_decision(
            tenant, record['decision_id'], actor=EXECUTOR,
            at=T0 + timedelta(hours=2))
        return record['decision_id']

    def test_compose_brief_deterministic_ranking_deadline_and_hash(self):
        data = self.inputs()
        original = copy.deepcopy(data)
        brief_id = generated_id('dec_', 7)
        brief = compose_decision_brief(
            TENANT_A, at=T0, brief_id=brief_id, **data)
        self.assertEqual(brief['format'], db.BRIEF_FORMAT)
        self.assertEqual(brief['version'], db.BRIEF_VERSION)
        self.assertEqual(brief['brief_id'], brief_id)
        self.assertEqual(brief['tenant_id'], TENANT_A)
        self.assertEqual(brief['generated_at'], iso(T0))
        self.assertEqual(brief['signal'], {
            'code': 'low_fuel_reserve',
            'label': 'a low fuel reserve signal',
            'site_id': 'a-site-001',
            'observed_at': iso(T0 - timedelta(minutes=15)),
            'severity': 'high',
            'source_label': 'synthetic',
            'caller_supplied': True,
            'externally_verified': False,
        })
        self.assertEqual(brief['forecast'], {
            'model_label': 'synthetic_runway_model_v1',
            'p50_hours': 8.0, 'p80_hours': 12.0,
            'basis_label': 'modelled_caller_supplied',
            'validated_prediction': False,
            'caller_supplied': True,
        })
        measured = T0 - timedelta(hours=2)
        breach = measured + timedelta(hours=10)
        self.assertEqual(brief['runway'], {
            'measured_at': iso(measured),
            'hours_to_reserve': 10.0,
            'runway_breach_at': iso(breach),
            'safety_buffer_hours': 2.0,
            'safety_buffer_supplied': True,
            'breach_at_or_before_p50': False,
            'breach_at_or_before_p80': True,
            'breach_timing_vs_forecast': 'between_p50_and_p80',
            'basis': 'caller_supplied_hours_to_reserve_arithmetic',
        })
        self.assertEqual(brief['latest_safe_dispatch']['at'],
                         iso(breach - timedelta(hours=2)))
        self.assertFalse(brief['latest_safe_dispatch']['passed'])
        self.assertEqual(brief['latest_safe_dispatch']['basis'],
                         'runway_breach_at_minus_safety_buffer_hours')
        self.assertIs(brief['approval_required'], True)
        self.assertEqual(brief['approval']['state'],
                         'pending_human_approval')
        self.assertTrue(brief['approval']['human_approval_required'])
        self.assertFalse(brief['approval']['autonomous_execution_allowed'])
        self.assertFalse(brief['approval']['sending'])
        self.assertIs(brief['no_sending'], True)
        self.assertEqual(brief['external_calls'], 0)
        self.assertIs(brief['validated_prediction'], False)
        self.assertIs(brief['operational_instruction'], False)
        self.assertIs(brief['caller_supplied_inputs_only'], True)
        self.assertIs(brief['modelled_values_labeled'], True)
        self.assertEqual(brief['record_source'], 'caller_supplied_synthetic')
        moves = brief['ranked_moves']
        self.assertEqual([m['rank'] for m in moves], [1, 2, 3])
        self.assertEqual([m['code'] for m in moves],
                         ['emergency_topup', 'reduce_burn', 'bring_forward'])
        for move in moves:
            self.assertEqual(move['cost_basis'], 'modelled')
            self.assertEqual(move['lead_time_basis'], 'modelled')
            self.assertEqual(move['hours_gained_basis'], 'modelled')
            self.assertIs(move['modelled_not_measured'], True)
            self.assertEqual(move['source'], 'caller_supplied_synthetic')
            self.assertFalse(move['latest_safe_dispatch_passed'])
            self.assertTrue(move['lead_time_within_runway'])
        self.assertEqual(moves[0]['modelled_hours_gained'], 9.0)
        self.assertEqual(moves[0]['modelled_cost'], 900.0)
        self.assertEqual(moves[0]['cost_unit_label'], 'synthetic_units')
        self.assertEqual(moves[0]['latest_safe_dispatch_at'],
                         iso(breach - timedelta(hours=3.5)))
        self.assertEqual(moves[1]['cost_unit_label'], 'synthetic_units')
        self.assertEqual(moves[2]['cost_unit_label'], 'synthetic_aud')
        self.assertEqual(moves[2]['latest_safe_dispatch_at'],
                         iso(breach - timedelta(hours=5.0)))
        body = {k: v for k, v in brief.items() if k != 'brief_sha256'}
        expected_hash = hashlib.sha256(
            json.dumps(body, sort_keys=True, separators=(',', ':'),
                       ensure_ascii=True).encode('utf-8')).hexdigest()
        self.assertEqual(brief['brief_sha256'], expected_hash)
        self.assertRegex(brief['brief_sha256'], r'^[0-9a-f]{64}$')
        self.assertEqual(data, original)

        # Deterministic for same inputs regardless of move/timestamp input order.
        reversed_data = self.inputs()
        reversed_data['moves'] = list(reversed(reversed_data['moves']))
        reversed_data['runway']['measured_at'] = (
            T0 - timedelta(hours=2)).isoformat()
        second = compose_decision_brief(
            TENANT_A, at=T0, brief_id=brief_id, **reversed_data)
        self.assertEqual(brief, second)
        self.assertEqual(original, data)

    def test_compose_brief_edges_and_validation_errors(self):
        data = self.inputs()
        data['runway'] = {
            'measured_at': T0 - timedelta(hours=5),
            'hours_to_reserve': 2.0,
            'safety_buffer_hours': 4.0,
        }
        data['forecast'] = {
            'model_label': 'synthetic_edge_model',
            'p50_hours': 2.0, 'p80_hours': 2.0,
        }
        data['moves'] = [{
            'code': 'edge_move', 'label': 'Edge move',
            'modelled_cost': 1.0, 'modelled_lead_time_hours': 1.0,
            'modelled_hours_gained': 0.0,
        }]
        brief = compose_decision_brief(TENANT_A, at=T0, **data)
        self.assertEqual(brief['runway']['breach_timing_vs_forecast'],
                         'within_p50')
        self.assertTrue(brief['runway']['breach_at_or_before_p50'])
        self.assertTrue(brief['runway']['breach_at_or_before_p80'])
        self.assertTrue(brief['latest_safe_dispatch']['passed'])
        move = brief['ranked_moves'][0]
        self.assertTrue(move['latest_safe_dispatch_passed'])
        self.assertFalse(move['lead_time_within_runway'])
        self.assertEqual(move['cost_unit_label'], 'synthetic_units')

        # Omitted safety buffer is explicit, not silently invented.
        no_buffer = self.inputs()
        del no_buffer['runway']['safety_buffer_hours']
        no_buffer['runway']['hours_to_reserve'] = 12.5
        no_buffer['forecast'] = {
            'model_label': 'synthetic_edge_model',
            'p50_hours': 8.0, 'p80_hours': 12.0,
        }
        brief2 = compose_decision_brief(TENANT_A, at=T0, **no_buffer)
        self.assertEqual(brief2['runway']['safety_buffer_hours'], 0.0)
        self.assertFalse(brief2['runway']['safety_buffer_supplied'])
        self.assertEqual(brief2['runway']['breach_timing_vs_forecast'],
                         'after_p80')
        self.assertFalse(brief2['latest_safe_dispatch']['passed'])

        def expect_error(mutator, message_part=None, secret=None):
            bad = self.inputs()
            mutator(bad)
            with self.assertRaises(DecisionBriefsValidationError) as caught:
                compose_decision_brief(TENANT_A, at=T0, **bad)
            text = str(caught.exception)
            if message_part is not None:
                self.assertIn(message_part, text)
            if secret is not None:
                self.assertNotIn(secret, text)
            return caught.exception

        expect_error(lambda b: b['signal'].__setitem__('extra', 1),
                     'Unsupported fields')
        expect_error(lambda b: b['signal'].pop('site_id'),
                     'signal is missing required fields')
        expect_error(lambda b: b['signal'].__setitem__('severity', 'urgent'),
                     'signal.severity')
        expect_error(lambda b: b['signal'].__setitem__(
            'source_label', 'forecast'), 'signal.source_label')
        expect_error(lambda b: b['forecast'].__setitem__(
            'p50_hours', 13.0), 'p50_hours must not exceed')
        expect_error(lambda b: b['forecast'].__setitem__(
            'p80_hours', float('nan')), 'finite number')
        expect_error(lambda b: b['runway'].__setitem__(
            'hours_to_reserve', -1), 'runway.hours_to_reserve')
        expect_error(lambda b: b['runway'].__setitem__(
            'measured_at', '2026-12-22T18:00:00'),
            'timezone-aware timestamp')
        expect_error(lambda b: b['moves'].__setitem__(slice(None), []),
                     'moves must contain')
        expect_error(lambda b: b['moves'][1].__setitem__(
            'code', b['moves'][0]['code']), 'moves.code must be unique')
        expect_error(lambda b: b['moves'][0].__setitem__(
            'modelled_cost', -0.01), 'modelled_cost')
        expect_error(lambda b: b['moves'][0].__setitem__(
            'modelled_cost', float('inf')), 'finite number')
        expect_error(lambda b: b['moves'][0].__setitem__(
            'modelled_lead_time_hours', -1), 'modelled_lead_time_hours')
        expect_error(lambda b: b['moves'][0].__setitem__(
            'cost_unit_label', 'AUD'), 'cost_unit_label')
        expect_error(lambda b: b['moves'][0].__setitem__(
            'label', 'contact ' + EMAIL_FIXTURE), 'moves.label is invalid',
            secret=EMAIL_FIXTURE)
        expect_error(lambda b: b['signal'].__setitem__(
            'label', 'token=' + SECRET_MARKER), 'signal.label is invalid',
            secret=SECRET_MARKER)
        expect_error(lambda b: b['signal'].__setitem__(
            'site_id', 'site with space'), 'signal.site_id is invalid')
        expect_error(lambda b: b.__setitem__('moves', None), 'moves must be a list')
        with self.assertRaises(DecisionBriefsValidationError) as caught:
            compose_decision_brief(
                EMAIL_FIXTURE, at=T0, **self.inputs())
        self.assertNotIn(EMAIL_FIXTURE, str(caught.exception))
        with self.assertRaises(DecisionBriefsValidationError):
            compose_decision_brief(
                TENANT_A, at=T0, brief_id='bad-id', **self.inputs())
        with self.assertRaises(DecisionBriefsValidationError):
            compose_decision_brief(
                TENANT_A, at=T0, extra_field=1, **self.inputs())

    def test_registry_propose_get_list_events_private_storage_and_triggers(self):
        self.store.close()
        self.store = PilotDecisionBriefsRegistry(
            self.path, now=lambda: self.clock[0],
            id_generator=next_id_generator())
        self.assertEqual(stat.S_IMODE(self.root.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        record = self.propose(at=T0)
        self.assertEqual(record['decision_id'], generated_id('dec_', 1))
        self.assertEqual(record['tenant_id'], TENANT_A)
        self.assertEqual(record['status'], 'proposed')
        self.assertEqual(record['site_id'], 'a-site-001')
        self.assertEqual(record['signal_code'], 'low_fuel_reserve')
        self.assertEqual(record['created_at'], iso(T0))
        self.assertEqual(record['created_by'], ACTOR)
        self.assertEqual(record['updated_at'], iso(T0))
        self.assertEqual(record['updated_by'], ACTOR)
        for key in ('approved_at', 'approved_by', 'rejected_at',
                    'rejected_by', 'executed_at', 'executed_by'):
            self.assertIsNone(record[key])
        self.assertFalse(record['outcome_logged'])
        self.assertTrue(record['approval_required'])
        self.assertFalse(record['external_execution_performed'])
        self.assertTrue(record['no_sending'])
        self.assertEqual(record['external_calls'], 0)
        self.assertEqual(record['brief']['brief_id'], record['decision_id'])
        self.assertEqual(record['brief_sha256'],
                         record['brief']['brief_sha256'])
        self.assertEqual(record['brief']['approval_required'], True)
        self.assertEqual(self.store.get_decision(
            TENANT_A, record['decision_id']), record)
        self.assertIsNone(self.store.get_decision(
            TENANT_B, record['decision_id']))
        self.assertIsNone(self.store.get_decision(
            TENANT_A, generated_id('dec_', 99)))

        # Explicit id, duplicate conflict; same id allowed in another tenant.
        explicit = generated_id('dec_', 42)
        second = self.propose(at=T0 + timedelta(minutes=5),
                              decision_id=explicit)
        self.assertEqual(second['decision_id'], explicit)
        with self.assertRaises(DecisionBriefsConflictError) as caught:
            self.propose(at=T0, decision_id=explicit)
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(str(caught.exception), 'Decision already exists')
        other_tenant = self.propose(
            tenant=TENANT_B, at=T0, decision_id=explicit,
            **self.inputs('b'))
        self.assertEqual(other_tenant['tenant_id'], TENANT_B)
        self.assertEqual(other_tenant['site_id'], 'b-site-001')
        self.assertEqual(self.store.get_decision(
            TENANT_A, explicit)['site_id'], 'a-site-001')

        listed = self.store.list_decisions(TENANT_A)
        self.assertEqual(listed['count'], 2)
        self.assertEqual(
            [item['decision_id'] for item in listed['items']],
            [explicit, generated_id('dec_', 1)])
        self.assertEqual(self.store.list_decisions(
            TENANT_A, status='proposed')['count'], 2)
        self.assertEqual(self.store.list_decisions(
            TENANT_A, status='executed')['count'], 0)
        self.assertEqual(self.store.list_decisions(
            TENANT_A, site_id='a-site-001')['count'], 2)
        self.assertEqual(self.store.list_decisions(
            TENANT_A, signal_code='other')['count'], 0)
        self.assertEqual(self.store.list_decisions(
            TENANT_A, limit=1, offset=1)['items'][0]['decision_id'],
            generated_id('dec_', 1))
        self.assertEqual(self.store.list_decisions(TENANT_B)['count'], 1)

        events = self.store.list_events(TENANT_A)
        self.assertEqual(len(events), 2)
        self.assertEqual([e['action'] for e in events],
                         ['decision_proposed', 'decision_proposed'])
        self.assertEqual(events[0]['tenant_id'], TENANT_A)
        self.assertEqual(events[0]['decision_id'], generated_id('dec_', 1))
        self.assertEqual(events[0]['actor'], ACTOR)
        self.assertEqual(events[0]['at'], iso(T0))
        self.assertEqual(events[0]['detail'], {
            'status': 'proposed', 'site_id': 'a-site-001',
            'signal_code': 'low_fuel_reserve',
            'brief_sha256': record['brief_sha256'],
            'approval_required': True,
        })
        self.assertEqual(len(self.store.list_events(
            TENANT_A, decision_id=explicit)), 1)
        self.assertEqual(len(self.store.list_events(
            TENANT_A, action='decision_approved')), 0)
        self.assertEqual(len(self.store.list_events(TENANT_A, limit=1)), 1)
        self.assertEqual(len(self.store.list_events(TENANT_A, limit=1,
                                                    offset=1)), 1)

        # Secret-like actor is redacted and never stored raw.
        redacted = self.propose(
            tenant=TENANT_B, at=T0 + timedelta(minutes=10),
            actor='operator token=' + SECRET_MARKER,
            **self.inputs('b'))
        self.assertEqual(redacted['created_by'], db.REDACTED)
        self.assertEqual(self.store.list_events(
            TENANT_B, decision_id=redacted['decision_id'])[0]['actor'],
            db.REDACTED)
        self.assertNotIn(SECRET_MARKER.encode('utf-8'),
                         self.path.read_bytes())

        # Direct SQLite triggers block delete/update of records and events.
        raw = sqlite3.connect(self.path)
        for sql in (
            f"DELETE FROM {db.DECISIONS_TABLE}",
            f"UPDATE {db.DECISIONS_TABLE} SET payload_json='{{}}'",
            f"UPDATE {db.DECISIONS_TABLE} SET status='executed'",
            f"UPDATE {db.EVENTS_TABLE} SET detail='{{}}'",
            f"DELETE FROM {db.EVENTS_TABLE}",
        ):
            with self.assertRaises(sqlite3.DatabaseError):
                raw.execute(sql)
        raw.rollback()
        raw.close()
        self.store.close()
        self.store.close()
        with self.assertRaises(DecisionBriefsStorageError):
            self.store.list_decisions(TENANT_A)

        # Reopen persists; memory store and invalid paths behave honestly.
        reopened = PilotDecisionBriefsRegistry(self.path)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.get_decision(
            TENANT_A, record['decision_id']), record)
        reopened.approve_decision(
            TENANT_A, record['decision_id'], actor=APPROVER,
            at=T0 + timedelta(hours=1))
        reopened.execute_decision(
            TENANT_A, record['decision_id'], actor=EXECUTOR,
            at=T0 + timedelta(hours=2))
        reopened.log_outcome(
            TENANT_A, record['decision_id'],
            predicted={'hours_gained': 1, 'cost': 2},
            actual={'hours_gained': 2, 'cost': 3},
            savings={
                'modelled': {'amount': 10.0, 'unit_label': 'synthetic_aud'},
                'measured': {'amount': 8.0, 'unit_label': 'synthetic_aud'},
            },
            actor=CLERK, at=T0 + timedelta(hours=3))
        raw = sqlite3.connect(self.path)
        for sql in (
            f"DELETE FROM {db.LEDGER_TABLE}",
            f"UPDATE {db.LEDGER_TABLE} SET amount=1.0",
            f"DELETE FROM {db.OUTCOMES_TABLE}",
            f"UPDATE {db.OUTCOMES_TABLE} SET payload_json='{{}}'",
        ):
            with self.assertRaises(sqlite3.DatabaseError):
                raw.execute(sql)
        raw.rollback()
        raw.close()
        memory = PilotDecisionBriefsRegistry(
            ':memory:', now=lambda: T0)
        self.addCleanup(memory.close)
        self.assertEqual(memory.list_decisions(TENANT_A)['count'], 0)
        with self.assertRaises(DecisionBriefsStorageError):
            PilotDecisionBriefsRegistry(self.tmp.name)
        link = Path(self.tmp.name) / 'link.sqlite3'
        os.symlink(self.path, link)
        with self.assertRaises(DecisionBriefsStorageError):
            PilotDecisionBriefsRegistry(link)

    def test_lifecycle_approve_execute_outcome_and_savings_separation(self):
        decision_id = self.executed()
        record = self.store.get_decision(TENANT_A, decision_id)
        self.assertEqual(record['status'], 'executed')
        self.assertEqual(record['approved_at'], iso(T0 + timedelta(hours=1)))
        self.assertEqual(record['approved_by'], APPROVER)
        self.assertEqual(record['rejected_at'], None)
        self.assertEqual(record['executed_at'], iso(T0 + timedelta(hours=2)))
        self.assertEqual(record['executed_by'], EXECUTOR)
        self.assertEqual(record['updated_at'], iso(T0 + timedelta(hours=2)))
        self.assertEqual(record['updated_by'], EXECUTOR)
        self.assertFalse(record['outcome_logged'])

        outcome = self.store.log_outcome(
            TENANT_A, decision_id,
            predicted={'hours_gained': 6.5, 'cost': 420.5},
            actual={'hours_gained': 8.0, 'cost': 390.0},
            savings={
                'modelled': {
                    'amount': 1200.0, 'unit_label': 'synthetic_aud'},
                'measured': {
                    'amount': 950.5, 'unit_label': 'synthetic_aud'},
            },
            actor=CLERK, at=T0 + timedelta(hours=3))
        self.assertEqual(outcome['outcome_id'], generated_id('out_', 2))
        self.assertEqual(outcome['tenant_id'], TENANT_A)
        self.assertEqual(outcome['decision_id'], decision_id)
        self.assertEqual(outcome['predicted'], {
            'hours_gained': 6.5, 'cost': 420.5,
            'basis': 'modelled', 'label': 'modelled',
        })
        self.assertEqual(outcome['actual'], {
            'hours_gained': 8.0, 'cost': 390.0,
            'basis': 'measured', 'label': 'measured',
        })
        self.assertEqual(outcome['delta'],
                         {'hours_gained': 1.5, 'cost': -30.5})
        self.assertEqual(outcome['predicted_label'], 'modelled')
        self.assertEqual(outcome['actual_label'], 'measured')
        self.assertTrue(outcome['modelled_and_measured_strictly_separated'])
        self.assertFalse(outcome['measurement_verified'])
        self.assertTrue(outcome['caller_supplied_actual'])
        self.assertEqual(outcome['savings_bases_recorded'],
                         ['modelled', 'measured'])
        for basis in db.SAVINGS_BASES:
            self.assertRegex(
                outcome['savings_entry_ids'][basis], r'^sl_[0-9a-f]{24}$')
        self.assertEqual(outcome['recorded_at'], iso(T0 + timedelta(hours=3)))
        self.assertEqual(outcome['recorded_by'], CLERK)
        self.assertEqual(outcome['external_calls'], 0)
        self.assertIs(outcome['no_sending'], True)
        self.assertEqual(self.store.get_outcome(TENANT_A, decision_id),
                         outcome)
        self.assertIsNone(self.store.get_outcome(TENANT_B, decision_id))
        updated = self.store.get_decision(TENANT_A, decision_id)
        self.assertTrue(updated['outcome_logged'])
        self.assertEqual(updated['updated_at'], iso(T0 + timedelta(hours=3)))
        self.assertEqual(updated['updated_by'], CLERK)
        self.assertEqual(updated['brief'], record['brief'])
        self.assertEqual(updated['brief_sha256'], record['brief_sha256'])

        events = self.store.list_events(TENANT_A, decision_id=decision_id)
        self.assertEqual([e['action'] for e in events], [
            'decision_proposed', 'decision_approved',
            'decision_executed', 'outcome_logged',
        ])
        self.assertEqual(events[1]['detail'], {
            'status': 'approved', 'previous_status': 'proposed'})
        self.assertEqual(events[2]['detail'], {
            'status': 'executed', 'previous_status': 'approved',
            'executed_recorded_only': True,
            'external_execution_performed': False,
        })
        self.assertEqual(events[3]['detail']['outcome_id'],
                         outcome['outcome_id'])
        self.assertEqual(events[3]['detail']['savings_entry_ids'],
                         outcome['savings_entry_ids'])
        self.assertEqual(events[3]['detail']['predicted'], {
            'hours_gained': 6.5, 'cost': 420.5, 'basis': 'modelled'})
        self.assertEqual(events[3]['detail']['actual'], {
            'hours_gained': 8.0, 'cost': 390.0, 'basis': 'measured'})
        self.assertTrue(events[3]['detail']['strictly_separated'])

        ledger = self.store.list_savings_ledger(TENANT_A)
        self.assertEqual(ledger['count'], 2)
        by_basis = {item['basis']: item for item in ledger['items']}
        self.assertEqual(by_basis['modelled']['amount'], 1200.0)
        self.assertEqual(by_basis['measured']['amount'], 950.5)
        self.assertEqual(by_basis['modelled']['basis_label'], 'modelled')
        self.assertEqual(by_basis['measured']['basis_label'], 'measured')
        self.assertEqual(by_basis['modelled']['unit_label'], 'synthetic_aud')
        self.assertEqual(by_basis['measured']['outcome_id'],
                         outcome['outcome_id'])
        self.assertTrue(by_basis['modelled']['caller_supplied_amount'])
        self.assertFalse(by_basis['modelled']['independently_verified'])
        self.assertEqual(by_basis['modelled']['external_calls'], 0)
        self.assertEqual(
            self.store.list_savings_ledger(TENANT_A, basis='measured')[
                'items'][0]['basis'], 'measured')
        self.assertEqual(
            self.store.list_savings_ledger(TENANT_B)['count'], 0)
        summary = self.store.savings_summary(TENANT_A)
        self.assertEqual(summary['modelled'], {
            'entry_count': 1,
            'by_unit': {'synthetic_aud': {
                'entry_count': 1, 'total': 1200.0}},
        })
        self.assertEqual(summary['measured'], {
            'entry_count': 1,
            'by_unit': {'synthetic_aud': {
                'entry_count': 1, 'total': 950.5}},
        })
        self.assertTrue(summary['strictly_separated'])
        self.assertFalse(summary['combined_total_returned'])
        self.assertNotIn('combined_total', summary)
        self.assertEqual(self.store.savings_summary(
            TENANT_A, decision_id=decision_id)['modelled']['entry_count'], 1)
        self.assertEqual(self.store.savings_summary(TENANT_B)[
            'modelled']['entry_count'], 0)


    def test_reject_and_illegal_transitions_do_not_mutate(self):
        rejected_id = self.propose(at=T0)['decision_id']
        self.clock[0] = T0 + timedelta(hours=1)
        rejected = self.store.reject_decision(
            TENANT_A, rejected_id, actor=APPROVER)
        self.assertEqual(rejected['status'], 'rejected')
        self.assertEqual(rejected['rejected_at'], iso(T0 + timedelta(hours=1)))
        self.assertEqual(rejected['rejected_by'], APPROVER)
        for method in (self.store.approve_decision,
                       self.store.reject_decision,
                       self.store.execute_decision):
            with self.assertRaises(DecisionBriefsStateError) as caught:
                method(TENANT_A, rejected_id, actor=APPROVER,
                       at=T0 + timedelta(hours=2))
            self.assertEqual(caught.exception.status, 409)
            self.assertEqual(str(caught.exception),
                             'Invalid decision status transition')
        self.assertEqual(self.store.get_decision(TENANT_A, rejected_id),
                         rejected)
        events = self.store.list_events(TENANT_A, decision_id=rejected_id)
        self.assertEqual([e['action'] for e in events],
                         ['decision_proposed', 'decision_rejected'])

        proposed_id = self.propose(
            at=T0 + timedelta(hours=2))['decision_id']
        before = self.store.get_decision(TENANT_A, proposed_id)
        with self.assertRaises(DecisionBriefsStateError):
            self.store.execute_decision(
                TENANT_A, proposed_id, actor=EXECUTOR,
                at=T0 + timedelta(hours=3))
        with self.assertRaises(DecisionBriefsStateError):
            self.store.log_outcome(
                TENANT_A, proposed_id,
                predicted={'hours_gained': 1, 'cost': 1},
                actual={'hours_gained': 1, 'cost': 1},
                actor=CLERK, at=T0 + timedelta(hours=3))
        self.assertEqual(self.store.get_decision(TENANT_A, proposed_id),
                         before)
        self.assertIsNone(self.store.get_outcome(TENANT_A, proposed_id))
        self.assertEqual(self.store.list_savings_ledger(TENANT_A)['count'], 0)

        approved = self.store.approve_decision(
            TENANT_A, proposed_id, actor=APPROVER,
            at=T0 + timedelta(hours=3))
        self.assertEqual(approved['status'], 'approved')
        with self.assertRaises(DecisionBriefsStateError):
            self.store.reject_decision(
                TENANT_A, proposed_id, actor=APPROVER,
                at=T0 + timedelta(hours=4))
        with self.assertRaises(DecisionBriefsValidationError) as caught:
            self.store.execute_decision(
                TENANT_A, proposed_id, actor=EXECUTOR,
                at=T0 + timedelta(hours=2))
        self.assertIn('must not precede', str(caught.exception))
        self.assertEqual(self.store.get_decision(TENANT_A, proposed_id),
                         approved)
        with self.assertRaises(DecisionBriefsValidationError):
            self.store.approve_decision(
                TENANT_A, proposed_id, actor=None,
                at=T0 + timedelta(hours=4))
        with self.assertRaises(DecisionBriefsValidationError):
            self.store.approve_decision(
                TENANT_A, proposed_id, actor=APPROVER,
                at=T0, extra_field=True)
        executed = self.store.execute_decision(
            TENANT_A, proposed_id, actor=EXECUTOR,
            at=T0 + timedelta(hours=4))
        self.assertEqual(executed['status'], 'executed')
        with self.assertRaises(DecisionBriefsStateError):
            self.store.execute_decision(
                TENANT_A, proposed_id, actor=EXECUTOR,
                at=T0 + timedelta(hours=5))
        with self.assertRaises(DecisionBriefsNotFoundError) as caught:
            self.store.approve_decision(
                TENANT_B, proposed_id, actor=APPROVER,
                at=T0 + timedelta(hours=5))
        self.assertEqual(caught.exception.status, 404)
        self.assertEqual(str(caught.exception), 'Decision not found')
        with self.assertRaises(DecisionBriefsNotFoundError):
            self.store.approve_decision(
                TENANT_A, generated_id('dec_', 999), actor=APPROVER,
                at=T0 + timedelta(hours=5))
        self.assertEqual(self.store.get_decision(TENANT_A, proposed_id),
                         executed)

        # Outcome duplicate/time/validation failures leave state untouched.
        with self.assertRaises(DecisionBriefsValidationError) as caught:
            self.store.log_outcome(
                TENANT_A, proposed_id,
                predicted={'hours_gained': 2, 'cost': 10},
                actual={'hours_gained': 3, 'cost': 8},
                actor=CLERK, at=T0 + timedelta(hours=3))
        self.assertIn('must not precede execution time',
                      str(caught.exception))
        self.assertFalse(self.store.get_decision(
            TENANT_A, proposed_id)['outcome_logged'])
        with self.assertRaises(DecisionBriefsValidationError):
            self.store.log_outcome(
                TENANT_A, proposed_id,
                predicted={'hours_gained': 2, 'cost': 10, 'basis': 'measured'},
                actual={'hours_gained': 3, 'cost': 8},
                actor=CLERK, at=T0 + timedelta(hours=5))
        outcome = self.store.log_outcome(
            TENANT_A, proposed_id,
            predicted={'hours_gained': 2, 'cost': 10},
            actual={'hours_gained': 3, 'cost': 8},
            savings=None, actor=CLERK, at=T0 + timedelta(hours=5))
        self.assertEqual(outcome['savings_bases_recorded'], [])
        self.assertEqual(outcome['savings_entry_ids'],
                         {'modelled': None, 'measured': None})
        self.assertEqual(self.store.list_savings_ledger(TENANT_A)['count'], 0)
        before_dup = self.store.get_decision(TENANT_A, proposed_id)
        events_before = len(self.store.list_events(TENANT_A))
        with self.assertRaises(DecisionBriefsConflictError) as caught:
            self.store.log_outcome(
                TENANT_A, proposed_id,
                predicted={'hours_gained': 2, 'cost': 10},
                actual={'hours_gained': 4, 'cost': 9},
                savings={'measured': {
                    'amount': 5, 'unit_label': 'synthetic_aud'}},
                actor=CLERK, at=T0 + timedelta(hours=6))
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(str(caught.exception), 'Outcome already logged')
        self.assertEqual(self.store.get_decision(TENANT_A, proposed_id),
                         before_dup)
        self.assertEqual(len(self.store.list_events(TENANT_A)), events_before)
        self.assertEqual(self.store.list_savings_ledger(TENANT_A)['count'], 0)

    def test_outcome_validation_savings_units_and_ledger_summary(self):
        first = self.executed(decision_id=generated_id('dec_', 100))
        second = self.executed(decision_id=generated_id('dec_', 101),
                               prefix='b')
        third = self.propose(at=T0, decision_id=generated_id('dec_', 102),
                             **self.inputs('c'))['decision_id']
        self.store.approve_decision(
            TENANT_A, third, actor=APPROVER, at=T0 + timedelta(hours=1))
        self.store.execute_decision(
            TENANT_A, third, actor=EXECUTOR, at=T0 + timedelta(hours=2))

        bad_calls = [
            dict(predicted={'hours_gained': 1}, actual={
                'hours_gained': 1, 'cost': 1}),
            dict(predicted={'hours_gained': 1, 'cost': 1, 'extra': 2},
                 actual={'hours_gained': 1, 'cost': 1}),
            dict(predicted={'hours_gained': True, 'cost': 1},
                 actual={'hours_gained': 1, 'cost': 1}),
            dict(predicted={'hours_gained': 1, 'cost': -1},
                 actual={'hours_gained': 1, 'cost': 1}),
            dict(predicted={'hours_gained': 1, 'cost': 1},
                 actual={'hours_gained': float('nan'), 'cost': 1}),
            dict(predicted={'hours_gained': 1, 'cost': 1},
                 actual={'hours_gained': 1, 'cost': 1},
                 savings={}),
            dict(predicted={'hours_gained': 1, 'cost': 1},
                 actual={'hours_gained': 1, 'cost': 1},
                 savings={'modelled': {'amount': 1, 'unit_label': 'AUD'}}),
            dict(predicted={'hours_gained': 1, 'cost': 1},
                 actual={'hours_gained': 1, 'cost': 1},
                 savings={'modelled': {'amount': 1}}),
            dict(predicted={'hours_gained': 1, 'cost': 1},
                 actual={'hours_gained': 1, 'cost': 1},
                 savings={'other': {'amount': 1, 'unit_label': 'x'}}),
            dict(predicted={'hours_gained': 1, 'cost': 1},
                 actual={'hours_gained': 1, 'cost': 1},
                 savings={'measured': {
                     'amount': float('inf'), 'unit_label': 'synthetic_aud'}}),
        ]
        for kwargs in bad_calls:
            with self.assertRaises(DecisionBriefsValidationError):
                self.store.log_outcome(
                    TENANT_A, first, actor=CLERK,
                    at=T0 + timedelta(hours=3), **kwargs)
        self.assertFalse(self.store.get_decision(TENANT_A, first)[
            'outcome_logged'])
        self.assertEqual(self.store.list_savings_ledger(TENANT_A)['count'], 0)

        self.store.log_outcome(
            TENANT_A, first,
            predicted={'hours_gained': 5, 'cost': 100},
            actual={'hours_gained': 6, 'cost': 90},
            savings={
                'modelled': {'amount': 100.0, 'unit_label': 'synthetic_aud'},
                'measured': {'amount': 40.0, 'unit_label': 'synthetic_aud'},
            },
            actor=CLERK, at=T0 + timedelta(hours=3))
        self.store.log_outcome(
            TENANT_A, second,
            predicted={'hours_gained': 4, 'cost': 50},
            actual={'hours_gained': 4, 'cost': 60},
            savings={
                'modelled': {'amount': 50.0, 'unit_label': 'synthetic_aud'},
                'measured': {'amount': 7.0, 'unit_label': 'synthetic_usd'},
            },
            actor=CLERK, at=T0 + timedelta(hours=3))
        self.store.log_outcome(
            TENANT_A, third,
            predicted={'hours_gained': -1, 'cost': 0},
            actual={'hours_gained': -2, 'cost': 0},
            savings=None, actor=CLERK, at=T0 + timedelta(hours=3))
        summary = self.store.savings_summary(TENANT_A)
        self.assertEqual(summary['modelled'], {
            'entry_count': 2,
            'by_unit': {'synthetic_aud': {
                'entry_count': 2, 'total': 150.0}},
        })
        self.assertEqual(summary['measured'], {
            'entry_count': 2,
            'by_unit': {
                'synthetic_aud': {'entry_count': 1, 'total': 40.0},
                'synthetic_usd': {'entry_count': 1, 'total': 7.0},
            },
        })
        self.assertTrue(summary['strictly_separated'])
        self.assertFalse(summary['combined_total_returned'])
        self.assertNotIn('combined_total', summary)
        self.assertEqual(summary['decision_id'], None)
        second_summary = self.store.savings_summary(
            TENANT_A, decision_id=second)
        self.assertEqual(second_summary['modelled']['by_unit'][
            'synthetic_aud']['total'], 50.0)
        self.assertEqual(second_summary['measured']['by_unit'][
            'synthetic_usd']['total'], 7.0)
        self.assertEqual(self.store.savings_summary(
            TENANT_B)['modelled']['entry_count'], 0)
        self.assertEqual(self.store.list_savings_ledger(
            TENANT_A, decision_id=first)['count'], 2)
        self.assertEqual(self.store.list_savings_ledger(
            TENANT_A, limit=1, offset=1)['count'], 1)

    def test_tenant_isolation_events_and_outcomes(self):
        id_a = generated_id('dec_', 200)
        id_b = generated_id('dec_', 201)
        rec_a = self.propose(tenant=TENANT_A, at=T0, decision_id=id_a,
                             **self.inputs('a'))
        rec_b = self.propose(tenant=TENANT_B, at=T0 + timedelta(minutes=1),
                             decision_id=id_b, **self.inputs('b'))
        self.assertEqual(rec_a['tenant_id'], TENANT_A)
        self.assertEqual(rec_b['tenant_id'], TENANT_B)
        self.assertIsNone(self.store.get_decision(TENANT_A, id_b))
        self.assertIsNone(self.store.get_decision(TENANT_B, id_a))
        self.assertEqual(self.store.list_decisions(TENANT_A)['count'], 1)
        self.assertEqual(self.store.list_decisions(TENANT_B)['count'], 1)
        self.assertEqual([e['tenant_id'] for e in
                          self.store.list_events(TENANT_A)], [TENANT_A])

        with self.assertRaises(DecisionBriefsNotFoundError):
            self.store.approve_decision(
                TENANT_A, id_b, actor=APPROVER, at=T0 + timedelta(hours=1))
        with self.assertRaises(DecisionBriefsNotFoundError):
            self.store.log_outcome(
                TENANT_B, id_a,
                predicted={'hours_gained': 1, 'cost': 1},
                actual={'hours_gained': 1, 'cost': 1},
                actor=CLERK, at=T0 + timedelta(hours=3))
        self.assertEqual(self.store.get_decision(TENANT_B, id_b), rec_b)
        self.assertEqual(self.store.list_events(TENANT_A)[-1]['action'],
                         'decision_proposed')
        self.assertEqual(len(self.store.list_events(TENANT_A)), 1)
        self.assertEqual(len(self.store.list_events(TENANT_B)), 1)

        self.store.approve_decision(
            TENANT_A, id_a, actor=APPROVER, at=T0 + timedelta(hours=1))
        self.store.execute_decision(
            TENANT_A, id_a, actor=EXECUTOR, at=T0 + timedelta(hours=2))
        with self.assertRaises(DecisionBriefsStateError):
            self.store.log_outcome(
                TENANT_B, id_b,
                predicted={'hours_gained': 1, 'cost': 1},
                actual={'hours_gained': 1, 'cost': 1},
                actor=CLERK, at=T0 + timedelta(hours=3))
        outcome_a = self.store.log_outcome(
            TENANT_A, id_a,
            predicted={'hours_gained': 3, 'cost': 30},
            actual={'hours_gained': 4, 'cost': 25},
            savings={
                'modelled': {'amount': 10, 'unit_label': 'synthetic_aud'},
                'measured': {'amount': 8, 'unit_label': 'synthetic_aud'},
            },
            actor=CLERK, at=T0 + timedelta(hours=3))
        self.assertEqual(outcome_a['decision_id'], id_a)
        self.assertIsNone(self.store.get_outcome(TENANT_B, id_a))
        self.assertIsNone(self.store.get_outcome(TENANT_B, id_b))
        self.assertEqual(self.store.list_savings_ledger(TENANT_B)['count'], 0)
        self.assertEqual(self.store.savings_summary(TENANT_B)[
            'measured']['entry_count'], 0)
        self.assertEqual([e['action'] for e in self.store.list_events(
            TENANT_B, decision_id=id_b)], ['decision_proposed'])
        self.assertEqual([e['action'] for e in self.store.list_events(
            TENANT_A, decision_id=id_a)], [
                'decision_proposed', 'decision_approved',
                'decision_executed', 'outcome_logged'])
        self.assertEqual(self.store.get_decision(TENANT_B, id_b), rec_b)
        # Same explicit outcome id may exist independently across tenants.
        id_b2 = generated_id('dec_', 202)
        self.store.propose_decision(
            TENANT_B, actor=ACTOR, at=T0, decision_id=id_b2,
            **self.inputs('b'))
        self.store.approve_decision(
            TENANT_B, id_b2, actor=APPROVER, at=T0 + timedelta(hours=1))
        self.store.execute_decision(
            TENANT_B, id_b2, actor=EXECUTOR, at=T0 + timedelta(hours=2))
        outcome_b = self.store.log_outcome(
            TENANT_B, id_b2,
            predicted={'hours_gained': 1, 'cost': 1},
            actual={'hours_gained': 2, 'cost': 2},
            actor=CLERK, at=T0 + timedelta(hours=3),
            outcome_id=outcome_a['outcome_id'])
        self.assertEqual(outcome_b['outcome_id'], outcome_a['outcome_id'])
        self.assertEqual(outcome_b['tenant_id'], TENANT_B)
        self.assertEqual(self.store.list_savings_ledger(TENANT_A)['count'], 2)
        self.assertEqual(self.store.list_savings_ledger(TENANT_B)['count'], 0)

    def test_limits_clock_id_generator_filters_and_import_guard(self):
        small = PilotDecisionBriefsRegistry(
            ':memory:', now=lambda: T0, max_decisions_per_tenant=1)
        self.addCleanup(small.close)
        first = small.propose_decision(
            TENANT_A, actor=ACTOR, at=T0, **self.inputs())
        self.assertEqual(first['status'], 'proposed')
        with self.assertRaises(DecisionBriefsLimitError) as caught:
            small.propose_decision(
                TENANT_A, actor=ACTOR, at=T0, **self.inputs())
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(small.list_decisions(TENANT_A)['count'], 1)
        self.assertEqual(len(small.list_events(TENANT_A)), 1)

        with self.assertRaises(DecisionBriefsValidationError):
            PilotDecisionBriefsRegistry(
                Path(self.tmp.name) / 'bad.sqlite3', now='not-callable')
        with self.assertRaises(DecisionBriefsValidationError):
            PilotDecisionBriefsRegistry(
                Path(self.tmp.name) / 'bad.sqlite3',
                id_generator='not-callable')
        with self.assertRaises(DecisionBriefsValidationError):
            PilotDecisionBriefsRegistry(
                Path(self.tmp.name) / 'bad.sqlite3',
                max_decisions_per_tenant=0)
        with self.assertRaises(DecisionBriefsValidationError):
            PilotDecisionBriefsRegistry(
                Path(self.tmp.name) / 'bad.sqlite3',
                max_decisions_per_tenant=True)

        bad_clock = PilotDecisionBriefsRegistry(
            ':memory:', now=lambda: 'bad-clock')
        self.addCleanup(bad_clock.close)
        with self.assertRaises(DecisionBriefsValidationError) as caught:
            bad_clock.propose_decision(
                TENANT_A, actor=ACTOR, **self.inputs())
        self.assertIn('clock is invalid', str(caught.exception))
        # Explicit at bypasses the broken default clock.
        ok = bad_clock.propose_decision(
            TENANT_A, actor=ACTOR, at=T0, **self.inputs())
        self.assertEqual(ok['created_at'], iso(T0))

        bad_generator_calls = [0]

        def bad_generator(prefix):
            bad_generator_calls[0] += 1
            return 'wrong-prefix'

        bad_gen = PilotDecisionBriefsRegistry(
            ':memory:', now=lambda: T0, id_generator=bad_generator)
        self.addCleanup(bad_gen.close)
        with self.assertRaises(DecisionBriefsValidationError) as caught:
            bad_gen.propose_decision(
                TENANT_A, actor=ACTOR, at=T0, **self.inputs())
        self.assertIn('id generator is invalid', str(caught.exception))
        self.assertEqual(bad_gen.list_decisions(TENANT_A)['count'], 0)

        # Collision retry: generator returns existing id first, then a fresh id.
        collision = generated_id('dec_', 300)
        sequence = [collision, generated_id('dec_', 301)]
        def collision_generator(prefix):
            return sequence.pop(0)

        retry_store = PilotDecisionBriefsRegistry(
            ':memory:', now=lambda: T0, id_generator=collision_generator)
        self.addCleanup(retry_store.close)
        self.assertEqual(retry_store.propose_decision(
            TENANT_A, actor=ACTOR, at=T0, decision_id=collision,
            **self.inputs())['decision_id'], collision)
        self.assertEqual(retry_store.propose_decision(
            TENANT_A, actor=ACTOR, at=T0,
            **self.inputs())['decision_id'], generated_id('dec_', 301))

        for kwargs, exc in [
            ({'limit': 0}, DecisionBriefsValidationError),
            ({'limit': True}, DecisionBriefsValidationError),
            ({'offset': -1}, DecisionBriefsValidationError),
            ({'status': 'unknown'}, DecisionBriefsValidationError),
            ({'site_id': 'bad site'}, DecisionBriefsValidationError),
            ({'signal_code': 'Bad'}, DecisionBriefsValidationError),
        ]:
            with self.assertRaises(exc):
                self.store.list_decisions(TENANT_A, **kwargs)
        for kwargs in (
            {'action': 'unknown'},
            {'decision_id': 'bad'},
            {'limit': 0},
            {'offset': 999999},
        ):
            with self.assertRaises(DecisionBriefsValidationError):
                self.store.list_events(TENANT_A, **kwargs)
        for kwargs in (
            {'basis': 'blended'},
            {'decision_id': 'bad'},
            {'limit': 0},
        ):
            with self.assertRaises(DecisionBriefsValidationError):
                self.store.list_savings_ledger(TENANT_A, **kwargs)
        with self.assertRaises(DecisionBriefsValidationError):
            self.store.savings_summary(TENANT_A, decision_id='bad')
        with self.assertRaises(DecisionBriefsValidationError):
            self.store.get_decision(TENANT_A, 'bad')
        with self.assertRaises(DecisionBriefsValidationError):
            self.store.get_decision(EMAIL_FIXTURE, generated_id('dec_', 1))
        with self.assertRaises(DecisionBriefsValidationError):
            self.store.propose_decision(
                TENANT_A, actor=ACTOR, at=T0,
                decision_id='bad', **self.inputs())

        # AST import guard: stdlib-only plus existing private SQLite helper.
        source = Path(db.__file__).read_text(encoding='utf-8')
        tree = ast.parse(source)
        imported = set()
        from_imports = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported.add(alias.name.split('.')[0])
            elif isinstance(node, ast.ImportFrom):
                if node.level == 1:
                    from_imports.add(node.module)
                else:
                    imported.add((node.module or '').split('.')[0])
        self.assertEqual(imported, {
            '__future__', 'datetime', 'hashlib', 'json', 'math', 'pathlib',
            're', 'secrets', 'sqlite3', 'threading', 'time'})
        self.assertEqual(from_imports, {'tenant_auth'})
        forbidden = {
            'socket', 'http', 'urllib', 'smtplib', 'requests', 'subprocess',
            'email', 'ssl', 'ftplib', 'telnetlib', 'webbrowser', 'asyncio',
            'multiprocessing', 'ctypes', 'importlib',
        }
        self.assertFalse(imported & forbidden)
        self.assertNotIn('eval(', source)
        self.assertNotIn('exec(', source)

    def test_concurrent_propose_returns_unique_ids(self):
        concurrent = PilotDecisionBriefsRegistry(
            ':memory:', now=lambda: T0, max_decisions_per_tenant=20)
        self.addCleanup(concurrent.close)

        def create(index):
            return concurrent.propose_decision(
                TENANT_A, actor=ACTOR, at=T0 + timedelta(seconds=index),
                **self.inputs())

        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(create, range(12)))
        ids = [item['decision_id'] for item in results]
        self.assertEqual(len(set(ids)), 12)
        self.assertTrue(all(re.fullmatch(db.DECISION_ID_PATTERN, i)
                            for i in ids))
        self.assertEqual(concurrent.list_decisions(
            TENANT_A, limit=50)['count'], 12)
        self.assertEqual(len(concurrent.list_events(
            TENANT_A, limit=50)), 12)


if __name__ == '__main__':
    unittest.main()
