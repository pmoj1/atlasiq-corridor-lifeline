"""A637 pilot unified operator status CLI tests (synthetic temp SQLite only).

All fixtures are synthetic local temp SQLite databases under SSD TMPDIR; no
real accounts, customers, suppliers, authorities, licences, prices or secrets
are used, and there is no email, network, provider, LLM, scheduler, polling,
deployment or spending call. **NOT YET READY FOR PILOTS** retained.

Covered: happy-path tenant workflow case counts by status, pending approval
count + oldest age, bridge sync state derived from closure fingerprints,
closure observation/prediction counts and uncalibrated calibration labels,
optional closure store, cross-tenant isolation, unknown tenant, missing/
empty/malformed/wrong-schema workflow and closure DBs, malformed arguments and
secret-like input without echo, malformed pending timestamps, and explicit
read-only proof that DB file hashes/bytes/stat and sidecars never change.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys
import tempfile
import unittest

from corridor_lifeline import closure_ml
from corridor_lifeline import pilot_workflow as workflow
from corridor_lifeline.closure_ml import ClosureLogger

REPO_ROOT = Path(__file__).resolve().parent.parent
TENANT_A = 'ten_a637_alpha'
TENANT_B = 'ten_a637_bravo'
TENANT_EMPTY = 'ten_a637_empty'
OPERATOR_A = 'operator-a637'
APPROVER_A = 'approver-a637'
ADMIN_A = 'admin-a637'
OPERATOR_B = 'operator-b637'
SECRET_MARKER = 'A637SECRETMARKER7c1e'


class PilotOperatorStatusCliTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix='atlasiq-a637-')
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.wf_db = str(self.root / 'workflow.sqlite3')
        self.closure_db = str(self.root / 'closure.sqlite3')
        self.now = datetime.now(timezone.utc).replace(microsecond=0)
        self.t_old = self.now - timedelta(hours=3)
        self.t_mid = self.now - timedelta(hours=1)
        self.t_recent = self.now - timedelta(minutes=5)
        env = os.environ.copy()
        env.update({
            'PYTHONDONTWRITEBYTECODE': '1',
            'TMPDIR': str(self.root),
            'OPENAI_API_KEY': '',
            'OPENAI_MODEL': '',
        })
        self.env = env

    # -- fixtures ------------------------------------------------------
    def iso(self, value):
        return value.isoformat()

    def _open_wf_case(self, store, tenant, site_id, *, at, actor,
                      fingerprint=None, fresh=False):
        observed = self.iso(at) if fresh else None
        reading = self.iso(at) if fresh else None
        return store.open_case(
            tenant, site_id=site_id, site_label=f'Synthetic {site_id}',
            corridor_label='Synthetic A637 corridor', actor=actor,
            signal_fingerprint=fingerprint,
            signal_observed_at=observed, reading_at=reading,
            at=self.iso(at))['case']

    def seed_workflow(self, *, include_b=False):
        with workflow.PilotWorkflowStore(self.wf_db) as store:
            store.grant_approver(
                TENANT_A, user_id=APPROVER_A, gate='dispatch',
                actor=ADMIN_A, limit_cents=5_000_000, at=self.iso(self.t_old))
            # Tenant A: one of every case status plus 2 pending approvals.
            self._open_wf_case(
                store, TENANT_A, 'a-open', at=self.t_recent,
                actor=OPERATOR_A, fingerprint='closure:syn-open:open')
            monitored = self._open_wf_case(
                store, TENANT_A, 'a-monitor', at=self.t_recent,
                actor=OPERATOR_A)
            store.mark_monitoring(
                TENANT_A, monitored['case_id'], actor=OPERATOR_A,
                reason='Synthetic monitor choice', at=self.iso(self.t_recent))

            await_old = self._open_wf_case(
                store, TENANT_A, 'a-await-old', at=self.t_old,
                actor=OPERATOR_A,
                fingerprint='closure:syn-await-old:open')
            store.request_approval(
                TENANT_A, await_old['case_id'], gate='dispatch',
                requested_by=OPERATOR_A, at=self.iso(self.t_old))
            await_mid = self._open_wf_case(
                store, TENANT_A, 'a-await-mid', at=self.t_mid,
                actor=OPERATOR_A,
                fingerprint='closure:syn-await-mid:open')
            store.request_approval(
                TENANT_A, await_mid['case_id'], gate='dispatch',
                requested_by=OPERATOR_A, at=self.iso(self.t_mid))

            executed = self._open_wf_case(
                store, TENANT_A, 'a-exec', at=self.t_recent,
                actor=OPERATOR_A, fingerprint='closure:syn-exec:open',
                fresh=True)
            pending = store.request_approval(
                TENANT_A, executed['case_id'], gate='dispatch',
                requested_by=OPERATOR_A,
                at=self.iso(self.t_recent))['approval']
            approved = store.approve(
                TENANT_A, pending['approval_id'], actor=APPROVER_A,
                reason='Synthetic A637 approval',
                at=self.iso(self.t_recent))
            self.assertEqual(approved['case']['status'], 'in_execution')

            resolved = self._open_wf_case(
                store, TENANT_A, 'a-resolved', at=self.t_recent,
                actor=OPERATOR_A)
            store.resolve_case(
                TENANT_A, resolved['case_id'], actor=OPERATOR_A,
                reason='Synthetic resolved', at=self.iso(self.t_recent))
            rejected = self._open_wf_case(
                store, TENANT_A, 'a-rejected', at=self.t_recent,
                actor=OPERATOR_A)
            store.reject_case(
                TENANT_A, rejected['case_id'], actor=OPERATOR_A,
                reason='Synthetic rejected', at=self.iso(self.t_recent))
            closed = self._open_wf_case(
                store, TENANT_A, 'a-closed', at=self.t_recent,
                actor=OPERATOR_A)
            store.close_case(
                TENANT_A, closed['case_id'], actor=OPERATOR_A,
                reason='Synthetic closed', at=self.iso(self.t_recent))
            reopened_phase = self._open_wf_case(
                store, TENANT_A, 'a-reopen-phase', at=self.t_recent,
                actor=OPERATOR_A,
                fingerprint='closure:syn-reopen:reopened')
            store.resolve_case(
                TENANT_A, reopened_phase['case_id'], actor=OPERATOR_A,
                reason='Synthetic reopened phase resolved',
                at=self.iso(self.t_recent))

            if include_b:
                self._open_wf_case(
                    store, TENANT_B, 'b-open', at=self.t_recent,
                    actor=OPERATOR_B, fingerprint='closure:b-open:open')
                b_await = self._open_wf_case(
                    store, TENANT_B, 'b-await', at=self.t_recent,
                    actor=OPERATOR_B, fingerprint='closure:b-await:open')
                store.request_approval(
                    TENANT_B, b_await['case_id'], gate='dispatch',
                    requested_by=OPERATOR_B, at=self.iso(self.t_recent))

    def seed_closure(self):
        logger = ClosureLogger(self.closure_db)
        try:
            t0 = self.iso(self.t_old)
            t1 = self.iso(self.t_old + timedelta(days=3))
            t2 = self.iso(self.t_mid)
            first = {
                'road': 'Synthetic A637 Highway One',
                'segment': 'Synthetic A637 Segment One',
                'cause': 'Cyclone flooding',
                'restriction_type': 'Closed',
                'source_url': 'https://synthetic.invalid/a637/one',
            }
            second = {
                'road': 'Synthetic A637 Highway Two',
                'segment': 'Synthetic A637 Segment Two',
                'cause': 'Bushfire smoke',
                'restriction_type': 'Closed',
                'source_url': 'https://synthetic.invalid/a637/two',
            }
            logger.ingest_snapshot('syn-a637-feed', t0, [first])
            pred1 = logger.record_prediction(1, issued_at=t0)
            reopened = logger.ingest_snapshot('syn-a637-feed', t1, [])
            self.assertEqual(reopened['reopened'], [1])
            logger.ingest_snapshot('syn-a637-feed', t2, [second])
            logger.record_prediction(2, issued_at=t2)
            return pred1
        finally:
            logger.db.close()

    # -- CLI helpers ---------------------------------------------------
    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, '-m',
             'corridor_lifeline.pilot_operator_status_admin', *args],
            cwd=str(REPO_ROOT), env=self.env, capture_output=True, text=True,
            timeout=30)

    def status_args(self, tenant=TENANT_A, *, workflow_db=None,
                    closure_db='default'):
        args = ['status', '--tenant', tenant, '--workflow-db',
                self.wf_db if workflow_db is None else workflow_db]
        if closure_db == 'default':
            args.extend(['--closure-db', self.closure_db])
        elif closure_db is not None:
            args.extend(['--closure-db', closure_db])
        return args

    def assert_clean_text(self, text):
        self.assertNotIn(SECRET_MARKER, text)
        self.assertNotIn('Traceback', text)
        self.assertNotIn('File "', text)
        self.assertNotIn('sqlite3', text)
        self.assertNotIn('usage:', text)
        self.assertNotIn(self.wf_db, text)
        self.assertNotIn(self.closure_db, text)

    def run_ok(self, *args):
        proc = self.run_cli(*args)
        self.assertEqual(proc.returncode, 0, (proc.stdout, proc.stderr))
        self.assertEqual(proc.stderr, '')
        self.assertTrue(proc.stdout.endswith('\n'))
        self.assertEqual(proc.stdout.count('\n'), 1)
        self.assert_clean_text(proc.stdout)
        payload = json.loads(proc.stdout)
        self.assertIsInstance(payload, dict)
        return payload, proc.stdout

    def run_err(self, *args, expected_code):
        proc = self.run_cli(*args)
        self.assertEqual(proc.returncode, 2, (proc.stdout, proc.stderr))
        self.assertEqual(proc.stdout, '')
        self.assertTrue(proc.stderr.endswith('\n'))
        self.assertEqual(proc.stderr.count('\n'), 1)
        self.assert_clean_text(proc.stderr)
        payload = json.loads(proc.stderr)
        self.assertIsInstance(payload, dict)
        self.assertFalse(payload['ok'])
        self.assertEqual(payload['status'], 'error')
        self.assertEqual(payload['error']['code'], expected_code)
        self.assertIsInstance(payload['error']['message'], str)
        self.assertTrue(payload['error']['message'])
        self.assertTrue(payload['read_only'])
        self.assertFalse(payload['mutation_performed'])
        self.assertFalse(payload['write_attempted'])
        self.assertFalse(payload['network_used'])
        self.assertFalse(payload['sending_performed'])
        self.assertEqual(payload['external_calls'], 0)
        self.assertEqual(payload['llm_calls'], 0)
        self.assertTrue(payload['not_yet_ready_for_pilots'])
        self.assertTrue(payload['synthetic_only'])
        self.assertTrue(payload['founder_gates_open'])
        return payload

    def file_state(self, path):
        p = Path(path)
        info = p.stat()
        return {
            'sha256': hashlib.sha256(p.read_bytes()).hexdigest(),
            'size': info.st_size,
            'mtime_ns': info.st_mtime_ns,
            'mode': stat.S_IMODE(info.st_mode),
        }

    def assert_no_sidecars(self, path):
        for suffix in ('-journal', '-wal', '-shm'):
            self.assertFalse(Path(str(path) + suffix).exists())

    def assert_db_unchanged(self, path, before):
        self.assertEqual(self.file_state(path), before)
        self.assert_no_sidecars(path)

    # -- tests ---------------------------------------------------------
    def test_happy_path_counts_pending_age_bridge_closure_and_labels(self):
        pred1 = self.seed_closure()
        self.seed_workflow(include_b=False)
        wf_before = self.file_state(self.wf_db)
        closure_before = self.file_state(self.closure_db)

        payload, text = self.run_ok(*self.status_args())

        self.assertTrue(payload['ok'])
        self.assertEqual(payload['status'], 'ok')
        self.assertEqual(payload['command'], 'status')
        self.assertTrue(payload['read_only'])
        self.assertTrue(payload['read_only_enforced'])
        self.assertEqual(payload['sqlite_open_mode'], 'ro')
        self.assertFalse(payload['mutation_performed'])
        self.assertFalse(payload['write_attempted'])
        self.assertFalse(payload['network_used'])
        self.assertFalse(payload['sending_performed'])
        self.assertEqual(payload['external_calls'], 0)
        self.assertEqual(payload['llm_calls'], 0)
        self.assertTrue(payload['not_yet_ready_for_pilots'])
        self.assertTrue(payload['synthetic_only'])
        self.assertTrue(payload['founder_gates_open'])
        self.assertEqual(payload['tenant_id'], TENANT_A)

        wf = payload['workflow']
        self.assertTrue(wf['tenant_scoped'])
        self.assertEqual(wf['tenant_id'], TENANT_A)
        self.assertEqual(wf['case_counts'], {
            'open': 1, 'monitoring': 1, 'awaiting_approval': 2,
            'in_execution': 1, 'resolved': 2, 'rejected': 1, 'closed': 1,
        })
        self.assertEqual(wf['total_cases'], 9)
        self.assertEqual(wf['unknown_status_cases'], 0)

        pending = payload['pending_approvals']
        self.assertTrue(pending['tenant_scoped'])
        self.assertEqual(pending['tenant_id'], TENANT_A)
        self.assertEqual(pending['count'], 2)
        oldest = pending['oldest']
        self.assertTrue(oldest['age_available'])
        self.assertEqual(oldest['oldest_created_at'],
                         self.t_old.isoformat())
        self.assertGreaterEqual(oldest['age_seconds'], 10_700)
        self.assertLessEqual(oldest['age_seconds'], 11_200)
        self.assertEqual(oldest['age_hours'],
                         round(oldest['age_seconds'] / 3600.0, 3))
        self.assertIn('no approval', pending['note'])

        bridge = payload['bridge_sync']
        self.assertTrue(bridge['readable'])
        self.assertTrue(bridge['tenant_scoped'])
        self.assertEqual(bridge['synced_case_count'], 5)
        self.assertEqual(bridge['by_phase'],
                         {'open': 4, 'reopened': 1, 'other': 0})
        self.assertEqual(bridge['by_case_status'], {
            'open': 1, 'monitoring': 0, 'awaiting_approval': 2,
            'in_execution': 1, 'resolved': 1, 'rejected': 0, 'closed': 0,
        })
        self.assertEqual(bridge['pending_approvals_on_synced_cases'], 2)
        self.assertTrue(bridge['human_approval_required'])
        self.assertFalse(bridge['auto_approval'])

        closure = payload['closure']
        self.assertTrue(closure['provided'])
        self.assertTrue(closure['readable'])
        self.assertFalse(closure['tenant_scoped'])
        self.assertEqual(
            closure['scope'],
            'local_operator_audit_store_global_not_tenant_attributed')
        self.assertEqual(closure['observation_count'], 3)
        self.assertEqual(closure['event_counts'],
                         {'open': 1, 'reopened': 1})
        self.assertEqual(closure['total_events'], 2)
        self.assertEqual(closure['unknown_status_events'], 0)
        self.assertEqual(closure['prediction_counts'],
                         {'total': 2, 'scored': 1, 'unscored': 1})
        self.assertEqual(closure['predictions_with_early_estimate_label'], 2)
        self.assertEqual(closure['predictions_with_other_label'], 0)
        expected_ape = round(
            abs(3.0 - pred1['p50_total_days']) / 3.0, 4)
        expected_coverage = (
            1.0 if 3.0 <= pred1['p80_total_days'] else 0.0)
        calibration = closure['calibration']
        self.assertEqual(calibration['scored_count'], 1)
        self.assertEqual(calibration['median_abs_pct_error'], expected_ape)
        self.assertEqual(calibration['p80_coverage'], expected_coverage)
        self.assertEqual(calibration['label'],
                         closure_ml.EARLY_ESTIMATE_LABEL)
        self.assertFalse(calibration['calibrated'])
        self.assertEqual(closure['label'],
                         closure_ml.EARLY_ESTIMATE_LABEL)
        self.assertFalse(closure['calibrated'])

        honesty = payload['honesty']
        self.assertTrue(honesty['synthetic_local_operator_tool'])
        self.assertTrue(honesty['not_yet_ready_for_pilots'])
        self.assertTrue(honesty['founder_gates_open'])
        self.assertEqual(honesty['early_estimate_label'],
                         'early_estimate_not_calibrated')
        self.assertFalse(honesty['calibrated_accuracy_claimed'])
        self.assertTrue(honesty['workflow_counts_tenant_scoped'])
        self.assertFalse(honesty['closure_counts_tenant_scoped'])
        self.assertTrue(
            honesty['no_approval_dispatch_grant_send_or_mutation'])
        self.assertIn('NOT YET READY FOR PILOTS', honesty['note'])

        self.assertNotIn(self.wf_db, text)
        self.assertNotIn(self.closure_db, text)
        self.assert_db_unchanged(self.wf_db, wf_before)
        self.assert_db_unchanged(self.closure_db, closure_before)

    def test_closure_store_optional_not_supplied(self):
        self.seed_workflow(include_b=False)
        wf_before = self.file_state(self.wf_db)
        payload, _ = self.run_ok(*self.status_args(closure_db=None))
        self.assertTrue(payload['ok'])
        self.assertEqual(payload['workflow']['total_cases'], 9)
        self.assertEqual(payload['pending_approvals']['count'], 2)
        closure = payload['closure']
        self.assertFalse(closure['provided'])
        self.assertFalse(closure['readable'])
        self.assertFalse(closure['tenant_scoped'])
        self.assertEqual(closure['scope'], 'not_supplied')
        self.assertIsNone(closure['observation_count'])
        self.assertIsNone(closure['event_counts'])
        self.assertIsNone(closure['prediction_counts'])
        self.assertIsNone(closure['calibration']['scored_count'])
        self.assertEqual(closure['label'],
                         closure_ml.EARLY_ESTIMATE_LABEL)
        self.assertFalse(closure['calibrated'])
        self.assert_db_unchanged(self.wf_db, wf_before)
        # Direct option form defaults to the read-only status command.
        shorthand, _ = self.run_ok(
            '--tenant', TENANT_A, '--workflow-db', self.wf_db)
        self.assertEqual(shorthand['command'], 'status')
        self.assertEqual(shorthand['workflow']['total_cases'], 9)
        self.assertFalse(shorthand['closure']['provided'])
        self.assert_db_unchanged(self.wf_db, wf_before)

    def test_cross_tenant_isolation(self):
        self.seed_closure()
        self.seed_workflow(include_b=True)
        wf_before = self.file_state(self.wf_db)
        closure_before = self.file_state(self.closure_db)

        a_payload, a_text = self.run_ok(*self.status_args(tenant=TENANT_A))
        b_payload, b_text = self.run_ok(*self.status_args(tenant=TENANT_B))

        self.assertEqual(a_payload['workflow']['case_counts'], {
            'open': 1, 'monitoring': 1, 'awaiting_approval': 2,
            'in_execution': 1, 'resolved': 2, 'rejected': 1, 'closed': 1,
        })
        self.assertEqual(a_payload['workflow']['total_cases'], 9)
        self.assertEqual(a_payload['pending_approvals']['count'], 2)
        self.assertEqual(a_payload['bridge_sync']['synced_case_count'], 5)
        self.assertEqual(a_payload['bridge_sync']['by_phase'],
                         {'open': 4, 'reopened': 1, 'other': 0})

        self.assertEqual(b_payload['workflow']['case_counts'], {
            'open': 1, 'monitoring': 0, 'awaiting_approval': 1,
            'in_execution': 0, 'resolved': 0, 'rejected': 0, 'closed': 0,
        })
        self.assertEqual(b_payload['workflow']['total_cases'], 2)
        self.assertEqual(b_payload['pending_approvals']['count'], 1)
        self.assertTrue(
            b_payload['pending_approvals']['oldest']['age_available'])
        self.assertEqual(b_payload['bridge_sync']['synced_case_count'], 2)
        self.assertEqual(b_payload['bridge_sync']['by_phase'],
                         {'open': 2, 'reopened': 0, 'other': 0})
        self.assertEqual(b_payload['bridge_sync']['by_case_status'], {
            'open': 1, 'monitoring': 0, 'awaiting_approval': 1,
            'in_execution': 0, 'resolved': 0, 'rejected': 0, 'closed': 0,
        })
        self.assertEqual(
            b_payload['bridge_sync']['pending_approvals_on_synced_cases'], 1)

        # Neither tenant's read contains the other tenant's identity or
        # synthetic fixture labels/fingerprints; only counts are emitted.
        self.assertNotIn(TENANT_B, a_text)
        self.assertNotIn(TENANT_A, b_text)
        for token in ('b-open', 'b-await', 'closure:b-open:open',
                      'closure:b-await:open'):
            self.assertNotIn(token, a_text)
        for token in ('a-open', 'a-await-old', 'closure:syn-open:open',
                      'closure:syn-exec:open'):
            self.assertNotIn(token, b_text)

        # Supplied closure DB is intentionally local/global non-tenant and is
        # labelled as such in both tenant reads.
        self.assertFalse(a_payload['closure']['tenant_scoped'])
        self.assertFalse(b_payload['closure']['tenant_scoped'])
        self.assertEqual(a_payload['closure']['observation_count'], 3)
        self.assertEqual(b_payload['closure']['observation_count'], 3)
        self.assertIn('not tenant-attributed', a_payload['closure']['note'])
        self.assert_db_unchanged(self.wf_db, wf_before)
        self.assert_db_unchanged(self.closure_db, closure_before)

    def test_unknown_tenant_fixed_error_zero_mutation(self):
        self.seed_workflow(include_b=False)
        self.seed_closure()
        wf_before = self.file_state(self.wf_db)
        closure_before = self.file_state(self.closure_db)
        payload = self.run_err(
            *self.status_args(tenant='unknown-a637'),
            expected_code='tenant_not_found')
        self.assertEqual(payload['command'], 'status')
        self.assertEqual(payload['error']['message'],
                         'Tenant has no workflow records in this store.')
        self.assertNotIn('closure', payload)
        self.assertNotIn('workflow', payload)
        self.assert_db_unchanged(self.wf_db, wf_before)
        self.assert_db_unchanged(self.closure_db, closure_before)

    def test_missing_empty_malformed_and_wrong_schema_workflow_db(self):
        missing = str(self.root / 'missing-workflow.sqlite3')
        self.run_err(*self.status_args(workflow_db=missing),
                     expected_code='workflow_db_unavailable')
        self.assertFalse(Path(missing).exists())
        self.assert_no_sidecars(missing)

        empty = self.root / 'empty-workflow.sqlite3'
        empty.write_bytes(b'')
        empty_before = self.file_state(empty)
        self.run_err(*self.status_args(workflow_db=str(empty)),
                     expected_code='workflow_db_empty')
        self.assert_db_unchanged(empty, empty_before)

        garbage = self.root / 'garbage-workflow.sqlite3'
        garbage.write_bytes(b'not a sqlite database at all' * 8)
        garbage_before = self.file_state(garbage)
        self.run_err(*self.status_args(workflow_db=str(garbage)),
                     expected_code='workflow_db_malformed')
        self.assert_db_unchanged(garbage, garbage_before)

        wrong = self.root / 'wrong-schema-workflow.sqlite3'
        conn = sqlite3.connect(str(wrong))
        try:
            conn.execute('CREATE TABLE unrelated (id INTEGER PRIMARY KEY)')
            conn.commit()
        finally:
            conn.close()
        wrong_before = self.file_state(wrong)
        self.run_err(*self.status_args(workflow_db=str(wrong)),
                     expected_code='workflow_schema_invalid')
        self.assert_db_unchanged(wrong, wrong_before)

        # Invalid workflow options must not touch a supplied closure DB either.
        closure_before = self.file_state(self.closure_db) \
            if Path(self.closure_db).exists() else None
        self.assertIsNone(closure_before)

    def test_missing_empty_malformed_and_wrong_schema_closure_db(self):
        self.seed_workflow(include_b=False)
        wf_before = self.file_state(self.wf_db)

        missing = str(self.root / 'missing-closure.sqlite3')
        self.run_err(*self.status_args(closure_db=missing),
                     expected_code='closure_db_unavailable')
        self.assertFalse(Path(missing).exists())
        self.assert_no_sidecars(missing)

        empty = self.root / 'empty-closure.sqlite3'
        empty.write_bytes(b'')
        empty_before = self.file_state(empty)
        self.run_err(*self.status_args(closure_db=str(empty)),
                     expected_code='closure_db_empty')
        self.assert_db_unchanged(empty, empty_before)

        garbage = self.root / 'garbage-closure.sqlite3'
        garbage.write_bytes(b'this is not a closure sqlite database' * 4)
        garbage_before = self.file_state(garbage)
        self.run_err(*self.status_args(closure_db=str(garbage)),
                     expected_code='closure_db_malformed')
        self.assert_db_unchanged(garbage, garbage_before)

        wrong = self.root / 'wrong-schema-closure.sqlite3'
        conn = sqlite3.connect(str(wrong))
        try:
            conn.execute('CREATE TABLE unrelated (id INTEGER PRIMARY KEY)')
            conn.commit()
        finally:
            conn.close()
        wrong_before = self.file_state(wrong)
        self.run_err(*self.status_args(closure_db=str(wrong)),
                     expected_code='closure_schema_invalid')
        self.assert_db_unchanged(wrong, wrong_before)

        self.assert_db_unchanged(self.wf_db, wf_before)

    def test_malformed_arguments_and_secret_like_input_not_echoed(self):
        self.run_err(expected_code='invalid_arguments')
        self.run_err('approve', expected_code='invalid_arguments')
        self.run_err('status', '--tenant', TENANT_A,
                     expected_code='invalid_arguments')
        self.run_err(
            'status', '--tenant', TENANT_A, '--workflow-db', self.wf_db,
            '--unexpected', SECRET_MARKER,
            expected_code='invalid_arguments')
        self.assertFalse(Path(self.wf_db).exists())

        bad_tenant = self.run_err(
            'status', '--tenant', 'bad tenant!', '--workflow-db', self.wf_db,
            expected_code='invalid_tenant')
        self.assertEqual(bad_tenant['command'], 'status')

        secret_tenant = self.run_err(
            'status', '--tenant', 'sk-' + SECRET_MARKER,
            '--workflow-db', self.wf_db,
            expected_code='secret_rejected')
        self.assertEqual(secret_tenant['error']['message'],
                         'Secret-like input was rejected.')
        self.assertFalse(Path(self.wf_db).exists())

        secret_path = str(self.root / f'sk-{SECRET_MARKER}.sqlite3')
        self.run_err(
            'status', '--tenant', TENANT_A, '--workflow-db', secret_path,
            expected_code='secret_rejected')
        self.assertFalse(Path(secret_path).exists())

        # Secret-like input on a real existing set must not mutate either DB.
        self.seed_workflow(include_b=False)
        self.seed_closure()
        wf_before = self.file_state(self.wf_db)
        closure_before = self.file_state(self.closure_db)
        self.run_err(
            'status', '--tenant', 'ghp_' + SECRET_MARKER,
            '--workflow-db', self.wf_db, '--closure-db', self.closure_db,
            expected_code='secret_rejected')
        self.assert_db_unchanged(self.wf_db, wf_before)
        self.assert_db_unchanged(self.closure_db, closure_before)

    def test_pending_age_unavailable_when_timestamp_malformed_and_no_pending(self):
        with workflow.PilotWorkflowStore(self.wf_db) as store:
            store.grant_approver(
                TENANT_EMPTY, user_id=APPROVER_A, gate='dispatch',
                actor=ADMIN_A, limit_cents=1_000_000,
                at=self.iso(self.t_recent))
            case = self._open_wf_case(
                store, TENANT_B, 'b-bad-ts', at=self.t_recent,
                actor=OPERATOR_B)
            store.request_approval(
                TENANT_B, case['case_id'], gate='dispatch',
                requested_by=OPERATOR_B, at=self.iso(self.t_recent))
        conn = sqlite3.connect(self.wf_db)
        try:
            conn.execute(
                'UPDATE pilot_workflow_approvals SET created_at = ?'
                ' WHERE tenant_id = ?', ('not-a-timestamp', TENANT_B))
            conn.commit()
        finally:
            conn.close()
        wf_before = self.file_state(self.wf_db)

        b_payload, _ = self.run_ok(
            *self.status_args(tenant=TENANT_B, closure_db=None))
        self.assertEqual(b_payload['workflow']['total_cases'], 1)
        self.assertEqual(b_payload['pending_approvals']['count'], 1)
        oldest = b_payload['pending_approvals']['oldest']
        self.assertFalse(oldest['age_available'])
        self.assertIsNone(oldest['oldest_created_at'])
        self.assertIsNone(oldest['age_seconds'])
        self.assertIsNone(oldest['age_hours'])
        self.assertIn('malformed', oldest['note'])

        empty_payload, _ = self.run_ok(
            *self.status_args(tenant=TENANT_EMPTY, closure_db=None))
        self.assertEqual(empty_payload['workflow']['case_counts'], {
            'open': 0, 'monitoring': 0, 'awaiting_approval': 0,
            'in_execution': 0, 'resolved': 0, 'rejected': 0, 'closed': 0,
        })
        self.assertEqual(empty_payload['workflow']['total_cases'], 0)
        self.assertEqual(empty_payload['pending_approvals']['count'], 0)
        empty_oldest = empty_payload['pending_approvals']['oldest']
        self.assertFalse(empty_oldest['age_available'])
        self.assertIsNone(empty_oldest['age_seconds'])
        self.assertEqual(empty_oldest['note'],
                         'No pending approvals for this tenant.')
        self.assertEqual(empty_payload['bridge_sync']['synced_case_count'], 0)
        self.assertEqual(empty_payload['bridge_sync']['by_phase'],
                         {'open': 0, 'reopened': 0, 'other': 0})
        self.assert_db_unchanged(self.wf_db, wf_before)

    def test_read_only_proof_hash_bytes_stat_rows_and_sidecars_unchanged(self):
        self.seed_workflow(include_b=True)
        self.seed_closure()
        wf_before = self.file_state(self.wf_db)
        closure_before = self.file_state(self.closure_db)
        wf_bytes = Path(self.wf_db).read_bytes()
        closure_bytes = Path(self.closure_db).read_bytes()
        entries_before = sorted(p.name for p in self.root.iterdir())

        conn = sqlite3.connect(f'file:{self.wf_db}?mode=ro', uri=True)
        try:
            rows_before = {
                table: conn.execute(
                    f'SELECT COUNT(*) FROM {table}').fetchone()[0]
                for table in (
                    'pilot_workflow_cases', 'pilot_workflow_approvals',
                    'pilot_workflow_timeline',
                    'pilot_workflow_approver_grants', 'pilot_workflow_settings')
            }
        finally:
            conn.close()

        for _ in range(2):
            payload, _ = self.run_ok(*self.status_args())
            self.assertTrue(payload['read_only'])
            self.assertTrue(payload['read_only_enforced'])
            self.assertEqual(payload['sqlite_open_mode'], 'ro')
            self.assertFalse(payload['mutation_performed'])
            self.assertFalse(payload['write_attempted'])
            self.assertEqual(payload['pending_approvals']['count'], 2)

        self.assertEqual(Path(self.wf_db).read_bytes(), wf_bytes)
        self.assertEqual(Path(self.closure_db).read_bytes(), closure_bytes)
        self.assert_db_unchanged(self.wf_db, wf_before)
        self.assert_db_unchanged(self.closure_db, closure_before)
        self.assertEqual(sorted(p.name for p in self.root.iterdir()),
                         entries_before)
        conn = sqlite3.connect(f'file:{self.wf_db}?mode=ro', uri=True)
        try:
            rows_after = {
                table: conn.execute(
                    f'SELECT COUNT(*) FROM {table}').fetchone()[0]
                for table in rows_before
            }
        finally:
            conn.close()
        self.assertEqual(rows_after, rows_before)


if __name__ == '__main__':
    unittest.main()
