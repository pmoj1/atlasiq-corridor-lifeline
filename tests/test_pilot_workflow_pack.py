"""Synthetic tests for W2 permit pack + W4 outcome log export.

Temp private SQLite / in-memory only; deterministic injected clock/IDs; no
real customer, authority, permit, fee or savings data and no network,
sending or external calls. Covers: rule-pack table with source/verified
fields seeded unverified, pack creation from an A500-shaped draft, checklist
attach/waive, deterministic text/PDF artefacts with hashes, unverified
flagging, lodgement gate (illegal/unknown/missing-document blocks), receipt
and granted/refused/expired recording, version history, modelled/measured
outcome separation with CSV + timeline export, tenant isolation and
append-only storage.
"""
import csv
from datetime import datetime, timedelta, timezone
import hashlib
import io
import os
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline import pilot_workflow_pack as wp
from corridor_lifeline.pilot_workflow_pack import (
    PilotWorkflowPackStore,
    WorkflowPackConflictError,
    WorkflowPackNotFoundError,
    WorkflowPackStateError,
    WorkflowPackValidationError,
    render_permit_pack_pdf,
    render_permit_pack_text,
)

UTC = timezone.utc
T0 = datetime(2026, 12, 24, 2, 0, tzinfo=UTC)
TENANT_A = 'ten_w2_alpha'
TENANT_B = 'ten_w2_beta'
OPERATOR = 'synthetic-operator'
APPROVER = 'synthetic-approver'
SECRET_MARKER = 'SYNTHETIC-W2-SECRET-MARKER-7f3a'


def next_id_generator():
    counter = [0]

    def generate(prefix):
        counter[0] += 1
        return prefix + format(counter[0], '024x')

    return generate


def make_store(path=':memory:'):
    return PilotWorkflowPackStore(
        path, now=lambda: T0, id_generator=next_id_generator())


def draft(decision='conditional', matched=('R1',)):
    return {
        'pack_id': 'pack_accessdraft1',
        'site_label': 'Synthetic satellite site',
        'corridor_label': 'Synthetic corridor',
        'route_label': 'Synthetic alternate route',
        'vehicle_combination': 'Synthetic road train combination',
        'conditions': {'escort_required': True},
        'legality': {'decision': decision,
                     'matched_rule_ids': list(matched)},
        'documents': [{'label': 'Synthetic cover sheet',
                       'status': 'draft_placeholder'}],
    }


def rule_pack(store, tenant=TENANT_A, **overrides):
    kwargs = {
        'jurisdiction': 'WA synthetic jurisdiction',
        'version_label': 'synthetic-v1',
        'source_label': 'Synthetic caller-supplied source',
        'rules': [{
            'rule_ref': 'R1', 'rule_label': 'Synthetic conditional rule',
            'effect': 'conditional',
            'condition_label': 'Synthetic escort condition',
            'required_documents': ['Synthetic escort plan'],
        }],
        'actor': OPERATOR,
    }
    kwargs.update(overrides)
    return store.create_rule_pack(tenant, **kwargs)


def complete_checklist(store, pack, tenant=TENANT_A):
    for doc in pack['documents']:
        pack = store.update_checklist_document(
            tenant, pack['pack_id'], document_id=doc['document_id'],
            status='attached', document_ref='synthetic-doc-ref',
            actor=OPERATOR)
    return pack


class RulePackTests(unittest.TestCase):
    def test_unverified_by_default_and_flagged(self):
        store = make_store()
        pack = rule_pack(store)
        self.assertEqual(pack['status'], 'draft')
        self.assertFalse(pack['all_rules_verified'])
        self.assertEqual(pack['unverified_rule_refs'], ['R1'])
        self.assertEqual(pack['rules'][0]['unverified_flag'],
                         wp.UNVERIFIED_FLAG)
        self.assertFalse(pack['real_legal_rule_claimed'])

    def test_verified_requires_verifier_and_checked_date(self):
        store = make_store()
        with self.assertRaises(WorkflowPackValidationError):
            rule_pack(store, status='verified')
        verified = rule_pack(
            store, status='verified', verified_by='synthetic-verifier',
            source_checked_at='2026-12-20',
            source_url='https://example.test/synthetic-source')
        self.assertTrue(verified['all_rules_verified'])
        self.assertEqual(verified['unverified_rule_refs'], [])

    def test_duplicate_version_conflicts_and_retire_blocks_seeding(self):
        store = make_store()
        pack = rule_pack(store)
        with self.assertRaises(WorkflowPackConflictError):
            rule_pack(store)
        retired = store.retire_rule_pack(
            TENANT_A, pack['rule_pack_id'], actor=OPERATOR)
        self.assertEqual(retired['status'], 'retired')
        with self.assertRaises(WorkflowPackStateError):
            store.create_permit_pack(
                TENANT_A, draft=draft(),
                rule_pack_id=pack['rule_pack_id'], actor=OPERATOR)

    def test_tenant_isolation(self):
        store = make_store()
        pack = rule_pack(store)
        self.assertIsNone(store.get_rule_pack(TENANT_B, pack['rule_pack_id']))
        # Same jurisdiction/version is independent in another tenant.
        other = rule_pack(store, tenant=TENANT_B)
        self.assertEqual(other['jurisdiction'], pack['jurisdiction'])
        with self.assertRaises(WorkflowPackNotFoundError):
            store.retire_rule_pack(
                TENANT_B, pack['rule_pack_id'], actor=OPERATOR)


class PermitPackTests(unittest.TestCase):
    def setUp(self):
        self.store = make_store()
        self.rules = rule_pack(self.store)
        self.pack = self.store.create_permit_pack(
            TENANT_A, draft=draft(), case_id='case-synthetic-1',
            rule_pack_id=self.rules['rule_pack_id'], actor=OPERATOR)

    def test_pack_from_access_draft_with_checklist_and_flags(self):
        pack = self.pack
        self.assertEqual(pack['version'], 1)
        self.assertEqual(pack['status'], 'draft')
        self.assertEqual(pack['access_draft_id'], 'pack_accessdraft1')
        self.assertEqual(pack['legality_decision'], 'conditional')
        # Draft document + rule-required document both start missing.
        self.assertEqual(
            sorted(pack['missing_required_documents']),
            ['Synthetic cover sheet', 'Synthetic escort plan'])
        self.assertFalse(pack['checklist_complete'])
        self.assertEqual(pack['unverified_rules'], ['R1'])
        self.assertEqual(pack['unverified_flag'], wp.UNVERIFIED_FLAG)
        self.assertFalse(pack['lodged'])
        self.assertTrue(pack['human_lodges'])
        self.assertFalse(pack['auto_lodgement'])

    def test_text_and_pdf_deterministic_with_hashes_and_footer(self):
        pack_id = self.pack['pack_id']
        text_a = self.store.render_pack_text(TENANT_A, pack_id)
        text_b = self.store.render_pack_text(TENANT_A, pack_id)
        self.assertEqual(text_a, text_b)
        self.assertIn(wp.DRAFT_STAMP, text_a)
        self.assertIn(wp.UNVERIFIED_FLAG.upper(), text_a)
        self.assertIn('Rule R1 is unverified.', text_a)
        self.assertIn('DOCUMENT CHECKLIST:', text_a)
        self.assertIn('[missing] (required) Synthetic escort plan', text_a)
        self.assertIn(self.pack['content_sha256'], text_a)

        pdf_a = self.store.render_pack_pdf(TENANT_A, pack_id)
        pdf_b = self.store.render_pack_pdf(TENANT_A, pack_id)
        self.assertEqual(pdf_a, pdf_b)
        self.assertTrue(pdf_a.startswith(b'%PDF-1.4'))
        self.assertTrue(pdf_a.rstrip().endswith(b'%%EOF'))
        self.assertIn(b'UNVERIFIED - CHECK BEFORE LODGEMENT', pdf_a)
        self.assertIn(pack_id.encode(), pdf_a)
        self.assertIn(b'page 1 of', pdf_a)
        artifact = self.store.pack_artifact(TENANT_A, pack_id)
        self.assertEqual(artifact['sha256'],
                         hashlib.sha256(pdf_a).hexdigest())
        self.assertEqual(artifact['sha256'], self.pack['pdf_sha256'])
        self.assertEqual(artifact['filename'],
                         f'{pack_id}-v1.pdf')
        # Pure helpers render the same bytes from the public mapping.
        public = self.store.get_permit_pack(TENANT_A, pack_id)
        self.assertEqual(render_permit_pack_pdf(public), pdf_a)
        self.assertEqual(render_permit_pack_text(public), text_a)

    def test_missing_documents_block_approval_then_gate_binds_hash(self):
        with self.assertRaises(WorkflowPackStateError):
            self.store.approve_for_lodgement(
                TENANT_A, self.pack['pack_id'], actor=APPROVER)
        # Waiver needs a reason and is attributed.
        doc = self.pack['documents'][0]
        with self.assertRaises(WorkflowPackValidationError):
            self.store.update_checklist_document(
                TENANT_A, self.pack['pack_id'],
                document_id=doc['document_id'], status='waived',
                actor=OPERATOR)
        pack = self.store.update_checklist_document(
            TENANT_A, self.pack['pack_id'], label=doc['label'],
            status='waived', waive_reason='Synthetic waiver reason',
            actor=OPERATOR)
        waived = [d for d in pack['documents'] if d['status'] == 'waived'][0]
        self.assertEqual(waived['waived_by'], OPERATOR)
        pack = complete_checklist(self.store, pack)
        self.assertTrue(pack['checklist_complete'])
        approved = self.store.approve_for_lodgement(
            TENANT_A, pack['pack_id'], actor=APPROVER,
            at=T0 + timedelta(hours=1))
        self.assertEqual(approved['status'], 'approved_for_lodgement')
        self.assertEqual(approved['approved_payload_sha256'],
                         approved['content_sha256'])
        text = self.store.render_pack_text(TENANT_A, pack['pack_id'])
        self.assertIn(f'APPROVED FOR LODGEMENT by {APPROVER}', text)
        self.assertNotIn(wp.DRAFT_STAMP, text)
        # Checklist freezes after approval; hash cannot drift.
        with self.assertRaises(WorkflowPackStateError):
            self.store.update_checklist_document(
                TENANT_A, pack['pack_id'],
                document_id=approved['documents'][0]['document_id'],
                status='missing', actor=OPERATOR)

    def test_lodgement_receipt_and_granted_then_expired(self):
        pack = complete_checklist(self.store, self.pack)
        with self.assertRaises(WorkflowPackStateError):
            self.store.record_lodgement(
                TENANT_A, pack['pack_id'],
                authority_label='Synthetic authority',
                receipt_ref='SYN-REC-1', actor=OPERATOR)
        self.store.approve_for_lodgement(
            TENANT_A, pack['pack_id'], actor=APPROVER)
        lodged = self.store.record_lodgement(
            TENANT_A, pack['pack_id'],
            authority_label='Synthetic authority',
            receipt_ref='SYN-REC-1', actor=OPERATOR,
            at=T0 + timedelta(hours=2))
        self.assertEqual(lodged['status'], 'lodged')
        self.assertTrue(lodged['lodged'])
        self.assertEqual(lodged['receipt_ref'], 'SYN-REC-1')
        granted = self.store.record_lodgement_outcome(
            TENANT_A, pack['pack_id'], outcome='granted',
            granted_conditions='Synthetic granted conditions',
            expires_at='2027-01-31', actor=OPERATOR,
            at=T0 + timedelta(hours=3))
        self.assertEqual(granted['status'], 'granted')
        self.assertEqual(granted['expires_at'], '2027-01-31')
        text = self.store.render_pack_text(TENANT_A, pack['pack_id'])
        self.assertIn('Receipt reference: SYN-REC-1', text)
        self.assertIn('Synthetic granted conditions', text)
        expired = self.store.record_lodgement_outcome(
            TENANT_A, pack['pack_id'], outcome='expired', actor=OPERATOR,
            at=T0 + timedelta(days=40))
        self.assertEqual(expired['status'], 'expired')

    def test_illegal_blocks_and_unknown_needs_override(self):
        illegal = self.store.create_permit_pack(
            TENANT_A, draft=draft('illegal'),
            rule_pack_id=self.rules['rule_pack_id'], actor=OPERATOR)
        illegal = complete_checklist(self.store, illegal)
        with self.assertRaises(WorkflowPackStateError):
            self.store.approve_for_lodgement(
                TENANT_A, illegal['pack_id'], actor=APPROVER,
                override_reason='Synthetic override attempt')

        unknown = self.store.create_permit_pack(
            TENANT_A, draft=draft('unknown', matched=('R-UNKNOWN',)),
            actor=OPERATOR)
        # No rule pack linked and unmatched rule: both flagged unverified.
        self.assertTrue(unknown['has_unverified_rules'])
        self.assertEqual(unknown['unverified_rules'], ['R-UNKNOWN'])
        unknown = complete_checklist(self.store, unknown)
        with self.assertRaises(WorkflowPackStateError):
            self.store.approve_for_lodgement(
                TENANT_A, unknown['pack_id'], actor=APPROVER)
        approved = self.store.approve_for_lodgement(
            TENANT_A, unknown['pack_id'], actor=APPROVER,
            override_reason='Synthetic written override')
        self.assertEqual(approved['approval_override_reason'],
                         'Synthetic written override')

    def test_refusal_regenerates_new_version_history_intact(self):
        pack = complete_checklist(self.store, self.pack)
        self.store.approve_for_lodgement(
            TENANT_A, pack['pack_id'], actor=APPROVER)
        with self.assertRaises(WorkflowPackStateError):
            self.store.regenerate_permit_pack(
                TENANT_A, pack['pack_id'], actor=OPERATOR)
        self.store.record_lodgement(
            TENANT_A, pack['pack_id'],
            authority_label='Synthetic authority',
            receipt_ref='SYN-REC-2', actor=OPERATOR)
        with self.assertRaises(WorkflowPackValidationError):
            self.store.record_lodgement_outcome(
                TENANT_A, pack['pack_id'], outcome='refused',
                actor=OPERATOR)
        refused = self.store.record_lodgement_outcome(
            TENANT_A, pack['pack_id'], outcome='refused',
            refusal_reason='Synthetic refusal reason', actor=OPERATOR)
        self.assertEqual(refused['status'], 'refused')
        v2 = self.store.regenerate_permit_pack(
            TENANT_A, pack['pack_id'], actor=OPERATOR,
            at=T0 + timedelta(days=1))
        self.assertEqual(v2['version'], 2)
        self.assertEqual(v2['status'], 'draft')
        self.assertEqual(v2['supersedes_pack_id'], pack['pack_id'])
        self.assertEqual(v2['pack_group_id'], pack['pack_group_id'])
        versions = self.store.list_pack_versions(TENANT_A, v2['pack_id'])
        self.assertEqual([item['version'] for item in versions['items']],
                         [1, 2])
        self.assertEqual(versions['items'][0]['status'], 'refused')
        self.assertEqual(versions['items'][0]['receipt_ref'], 'SYN-REC-2')
        # Only the latest version regenerates.
        with self.assertRaises(WorkflowPackStateError):
            self.store.regenerate_permit_pack(
                TENANT_A, pack['pack_id'], actor=OPERATOR)

    def test_pack_tenant_isolation_and_secret_rejection(self):
        self.assertIsNone(
            self.store.get_permit_pack(TENANT_B, self.pack['pack_id']))
        with self.assertRaises(WorkflowPackNotFoundError):
            self.store.approve_for_lodgement(
                TENANT_B, self.pack['pack_id'], actor=APPROVER)
        with self.assertRaises(WorkflowPackValidationError) as caught:
            self.store.create_permit_pack(
                TENANT_A, draft=draft(),
                site_label=f'password={SECRET_MARKER}', actor=OPERATOR)
        self.assertNotIn(SECRET_MARKER, str(caught.exception))


class OutcomeLogTests(unittest.TestCase):
    def setUp(self):
        self.store = make_store()

    def record(self, decision='dec-synthetic-1', **overrides):
        kwargs = {
            'decision_id': decision, 'case_id': 'case-synthetic-1',
            'predicted': {'hours_gained': 10, 'cost': 5000},
            'actual': {'hours_gained': 8, 'cost': 4200},
            'savings': {
                'modelled': {'amount': 3000, 'unit_label': 'synthetic_aud'},
                'measured': {'amount': 2100, 'unit_label': 'synthetic_aud'},
            },
            'site_label': 'Synthetic satellite site',
            'actor': OPERATOR,
        }
        kwargs.update(overrides)
        return self.store.record_outcome(TENANT_A, **kwargs)

    def test_modelled_measured_separate_and_one_per_decision(self):
        outcome = self.record()
        self.assertEqual(outcome['predicted']['basis'], 'modelled')
        self.assertEqual(outcome['actual']['basis'], 'measured')
        self.assertEqual(outcome['delta'],
                         {'cost': -800.0, 'hours_gained': -2.0})
        self.assertTrue(
            outcome['modelled_and_measured_strictly_separated'])
        self.assertFalse(outcome['measurement_verified'])
        with self.assertRaises(WorkflowPackConflictError):
            self.record()
        summary = self.store.outcome_summary(TENANT_A)
        self.assertEqual(summary['modelled']['totals_by_unit'],
                         [{'unit_label': 'synthetic_aud', 'amount': 3000.0}])
        self.assertEqual(summary['measured']['totals_by_unit'],
                         [{'unit_label': 'synthetic_aud', 'amount': 2100.0}])
        self.assertFalse(summary['combined_total_produced'])
        self.assertNotIn('combined', [
            key for key in summary if key != 'combined_total_produced'])

    def test_do_nothing_and_rejected_closable(self):
        for disposition in ('do_nothing', 'rejected'):
            outcome = self.store.record_outcome(
                TENANT_A, decision_id=f'dec-{disposition}',
                case_id='case-synthetic-2', disposition=disposition,
                actor=OPERATOR)
            self.assertEqual(outcome['disposition'], disposition)
        with self.assertRaises(WorkflowPackValidationError):
            self.store.record_outcome(
                TENANT_A, decision_id='dec-executed-bare', actor=OPERATOR)
        summary = self.store.outcome_summary(TENANT_A)
        self.assertEqual(summary['dispositions'],
                         {'executed': 0, 'do_nothing': 1, 'rejected': 1})

    def test_csv_export_separate_columns_and_total_rows(self):
        self.record()
        self.record('dec-synthetic-2', savings={
            'measured': {'amount': 900, 'unit_label': 'synthetic_aud'}})
        text = self.store.export_outcomes_csv(TENANT_A)
        rows = list(csv.DictReader(io.StringIO(text)))
        outcomes = [r for r in rows if r['row_type'] == 'outcome']
        self.assertEqual(len(outcomes), 2)
        self.assertEqual(outcomes[0]['modelled_saving_amount'], '3000.0')
        self.assertEqual(outcomes[0]['measured_saving_amount'], '2100.0')
        self.assertEqual(outcomes[1]['modelled_saving_amount'], '')
        totals = {r['row_type']: r for r in rows
                  if r['row_type'].startswith('total_')}
        self.assertEqual(set(totals), {'total_modelled', 'total_measured'})
        self.assertEqual(totals['total_modelled']
                         ['modelled_saving_amount'], '3000.0')
        self.assertEqual(totals['total_modelled']
                         ['measured_saving_amount'], '')
        self.assertEqual(totals['total_measured']
                         ['measured_saving_amount'], '3000.0')
        self.assertEqual(totals['total_measured']
                         ['modelled_saving_amount'], '')
        self.assertNotIn('5100', text)
        self.assertNotIn('6000', text)
        # Other tenant exports nothing.
        other = list(csv.DictReader(io.StringIO(
            self.store.export_outcomes_csv(TENANT_B))))
        self.assertEqual(other, [])

    def test_csv_formula_injection_neutralised(self):
        self.record(site_label='=synthetic-formula')
        text = self.store.export_outcomes_csv(TENANT_A)
        self.assertIn("'=synthetic-formula", text)

    def test_import_a501_shaped_outcome(self):
        outcome = self.store.import_outcome(
            TENANT_A,
            {'decision_id': 'dec_a501shape',
             'predicted': {'hours_gained': 6, 'cost': 1000,
                           'basis': 'modelled', 'label': 'modelled'},
             'actual': {'hours_gained': 6, 'cost': 900,
                        'basis': 'measured', 'label': 'measured'}},
            savings_entries=[
                {'basis': 'modelled', 'amount': 500, 'unit_label': 'synthetic_aud'},
                {'basis': 'measured', 'amount': 450, 'unit_label': 'synthetic_aud'}],
            case_id='case-synthetic-9', actor=OPERATOR)
        self.assertEqual(outcome['case_id'], 'case-synthetic-9')
        self.assertEqual(outcome['savings']['measured']['amount'], 450.0)

    def test_timeline_csv_complete_per_case(self):
        rules = rule_pack(self.store)
        pack = self.store.create_permit_pack(
            TENANT_A, draft=draft(), case_id='case-synthetic-1',
            rule_pack_id=rules['rule_pack_id'], actor=OPERATOR)
        pack = complete_checklist(self.store, pack)
        self.store.approve_for_lodgement(
            TENANT_A, pack['pack_id'], actor=APPROVER)
        self.record()
        rows = list(csv.DictReader(io.StringIO(
            self.store.export_timeline_csv(TENANT_A, 'case-synthetic-1'))))
        actions = [row['action'] for row in rows]
        self.assertEqual(actions, [
            'permit_pack_created', 'checklist_document_updated',
            'checklist_document_updated',
            'permit_pack_approved_for_lodgement', 'outcome_recorded'])
        other = list(csv.DictReader(io.StringIO(
            self.store.export_timeline_csv(TENANT_B, 'case-synthetic-1'))))
        self.assertEqual(other, [])


class SiblingIntegrationTests(unittest.TestCase):
    """Real A500 draft + A501 outcome shapes feed W2/W4 unedited."""

    def test_access_draft_and_decision_outcome_flow(self):
        from corridor_lifeline.pilot_access_agent import PilotAccessAgent
        from corridor_lifeline.pilot_decision_briefs import (
            PilotDecisionBriefsRegistry)

        access = PilotAccessAgent(':memory:', now=lambda: T0)
        rule = access.create_rule(
            TENANT_A, rule_label='Synthetic conditional rule',
            vehicle_combination='Synthetic road train combination',
            route_label='Synthetic alternate route', effect='conditional',
            conditions={'escort_required': True},
            required_documents=('Synthetic escort plan',), actor=OPERATOR)
        access_draft = access.generate_permit_pack_draft(
            TENANT_A, site_label='Synthetic satellite site',
            route_label='Synthetic alternate route',
            vehicle_combination='Synthetic road train combination',
            conditions={'escort_required': True}, actor=OPERATOR)
        self.assertEqual(access_draft['legality_decision'], 'conditional')

        store = make_store()
        rules = store.create_rule_pack(
            TENANT_A, jurisdiction='WA synthetic jurisdiction',
            version_label='synthetic-v1',
            source_label='Synthetic caller-supplied source',
            rules=[{'rule_ref': rule['rule_id'],
                    'rule_label': 'Synthetic conditional rule',
                    'effect': 'conditional',
                    'required_documents': ['Synthetic escort plan']}],
            actor=OPERATOR)
        pack = store.create_permit_pack(
            TENANT_A, draft=access_draft, case_id='case-integration-1',
            rule_pack_id=rules['rule_pack_id'], actor=OPERATOR)
        self.assertEqual(pack['access_draft_id'], access_draft['pack_id'])
        self.assertEqual(pack['unverified_rules'], [rule['rule_id']])
        self.assertIn('Synthetic escort plan',
                      pack['missing_required_documents'])

        decisions = PilotDecisionBriefsRegistry(
            ':memory:', now=lambda: T0,
            id_generator=next_id_generator())
        decision = decisions.propose_decision(
            TENANT_A, actor=OPERATOR,
            signal={'code': 'low_fuel_reserve',
                    'label': 'Synthetic low reserve',
                    'site_id': 'synthetic-site-1',
                    'observed_at': T0 - timedelta(minutes=15),
                    'severity': 'high', 'source_label': 'synthetic'},
            forecast={'model_label': 'synthetic_model', 'p50_hours': 8.0,
                      'p80_hours': 12.0},
            runway={'measured_at': T0 - timedelta(hours=2),
                    'hours_to_reserve': 10.0, 'safety_buffer_hours': 2.0},
            moves=[{'code': 'bring_forward',
                    'label': 'Bring delivery forward',
                    'modelled_cost': 420.5,
                    'modelled_lead_time_hours': 3.0,
                    'modelled_hours_gained': 6.5}])
        decision_id = decision['decision_id']
        decisions.approve_decision(TENANT_A, decision_id, actor=APPROVER)
        decisions.execute_decision(TENANT_A, decision_id, actor=OPERATOR)
        a501_outcome = decisions.log_outcome(
            TENANT_A, decision_id,
            predicted={'hours_gained': 6.5, 'cost': 420.5},
            actual={'hours_gained': 6.0, 'cost': 400.0},
            savings={'modelled': {'amount': 1000, 'unit_label': 'synthetic_aud'},
                     'measured': {'amount': 800, 'unit_label': 'synthetic_aud'}},
            actor=OPERATOR)
        ledger = decisions.list_savings_ledger(TENANT_A)
        imported = store.import_outcome(
            TENANT_A, a501_outcome, savings_entries=ledger['items'],
            case_id='case-integration-1', actor=OPERATOR)
        self.assertEqual(imported['decision_id'], decision_id)
        self.assertEqual(imported['savings']['modelled']['amount'], 1000.0)
        self.assertEqual(imported['savings']['measured']['amount'], 800.0)
        csv_text = store.export_outcomes_csv(
            TENANT_A, case_id='case-integration-1')
        self.assertIn('total_modelled', csv_text)
        self.assertIn('total_measured', csv_text)
        self.assertNotIn('1800', csv_text)


class StorageTests(unittest.TestCase):
    def test_private_file_and_append_only_triggers(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'private', 'workflow.sqlite3')
            store = make_store(path)
            outcome = store.record_outcome(
                TENANT_A, decision_id='dec-storage', disposition='rejected',
                actor=OPERATOR)
            store.close()
            self.assertEqual(
                stat.S_IMODE(os.stat(path).st_mode), 0o600)
            conn = sqlite3.connect(path)
            try:
                with self.assertRaises(sqlite3.Error):
                    conn.execute(
                        f"UPDATE {wp.OUTCOMES_TABLE} SET disposition='x'")
                with self.assertRaises(sqlite3.Error):
                    conn.execute(f'DELETE FROM {wp.EVENTS_TABLE}')
                with self.assertRaises(sqlite3.Error):
                    conn.execute(f'DELETE FROM {wp.OUTCOMES_TABLE}')
            finally:
                conn.close()
            self.assertTrue(outcome['outcome_id'].startswith('wout_'))

    def test_closed_store_refuses_work(self):
        store = make_store()
        store.close()
        store.close()
        with self.assertRaises(wp.WorkflowPackStorageError):
            store.list_outcomes(TENANT_A)


if __name__ == '__main__':
    unittest.main()
