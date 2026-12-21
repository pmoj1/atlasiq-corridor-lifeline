"""A318 focused synthetic tests: tenant-scoped maintenance job registry.

Disposable temp SQLite + injectable clock only; no network, email, provider,
runner or real maintenance action is performed. Covers job registry isolation,
due-time computation, idempotent claims/leases, failure backoff/dead states,
completion replay safety, persistence, validation and secret-free metadata.
"""
from concurrent.futures import ThreadPoolExecutor
import json
import math
from pathlib import Path
import socket
import stat
import tempfile
import threading
import unittest
from unittest.mock import patch

from corridor_lifeline import pilot_maintenance_jobs as pmj
from corridor_lifeline.pilot_event_outbox import compute_backoff

TENANT_A = 'ten_a318'
TENANT_B = 'ten_b318'
SECRET_MARKER = 'SYNTHETIC-A318-SECRET-MARKER-9f3a'


class MaintenanceRegistryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'maintenance.sqlite3'
        self.clock = [1000.0]
        self.registry = pmj.PilotMaintenanceJobRegistry(
            self.path, now=lambda: self.clock[0])
        self.addCleanup(self.registry.close)

    def register_site_job(self, tenant=TENANT_A, key='nightly-backup',
                          **overrides):
        job_type = overrides.pop('job_type', 'backup_drill')
        options = dict(
            interval_seconds=60,
            start_at=1000.0,
            max_attempts=3,
            base_backoff_seconds=10.0,
            backoff_multiplier=2.0,
            max_backoff_seconds=25.0,
            metadata={'kind': 'local-check'},
            now=1000.0,
        )
        options.update(overrides)
        return self.registry.register_job(
            tenant, key, job_type, **options)

    def test_register_get_list_tenant_scoped_validation_and_pause(self):
        before = self.register_site_job(now=900.0, start_at=None)
        self.assertEqual(before['tenant_id'], TENANT_A)
        self.assertEqual(before['job_key'], 'nightly-backup')
        self.assertEqual(before['job_type'], 'backup_drill')
        self.assertEqual(before['interval_seconds'], 60)
        self.assertTrue(before['enabled'])
        self.assertEqual(before['status'], 'scheduled')
        self.assertEqual(before['next_due_at'], 900.0)
        self.assertEqual(before['total_claims'], 0)
        self.assertEqual(before['consecutive_failures'], 0)
        self.assertEqual(before['max_attempts'], 3)
        self.assertEqual(before['base_backoff_seconds'], 10.0)
        self.assertEqual(before['backoff_multiplier'], 2.0)
        self.assertEqual(before['max_backoff_seconds'], 25.0)
        self.assertEqual(before['metadata'], {'kind': 'local-check'})
        self.assertEqual((before['created_at'], before['updated_at']),
                         (900.0, 900.0))
        self.assertIsNone(before['claim_id'])
        self.assertIsNone(before['claim_expires_at'])

        second = self.register_site_job(
            key='retention-sweep', job_type='retention_sweep',
            interval_seconds=3600, start_at=2000.0, enabled=False,
            metadata={'nested': {'scope': 'synthetic'},
                      'tags': ['local', 1, True, None]}, now=1000.0)
        self.assertEqual(second['job_type'], 'retention_sweep')
        self.assertFalse(second['enabled'])
        self.assertEqual(second['next_due_at'], 2000.0)
        other_tenant = self.registry.register_job(
            TENANT_B, 'nightly-backup', 'readiness_check',
            interval_seconds=120, start_at=1000.0, now=1000.0)
        self.assertEqual(other_tenant['tenant_id'], TENANT_B)
        self.assertEqual(other_tenant['job_type'], 'readiness_check')
        self.assertEqual(other_tenant['interval_seconds'], 120)

        self.assertEqual(self.registry.get_job(TENANT_A, 'nightly-backup'),
                         before)
        self.assertEqual(self.registry.get_job(TENANT_B, 'nightly-backup'),
                         other_tenant)
        self.assertIsNone(self.registry.get_job(TENANT_A, 'missing-job'))
        self.assertEqual([item['job_key'] for item in
                          self.registry.list_jobs(TENANT_A)],
                         ['nightly-backup', 'retention-sweep'])
        self.assertEqual([item['job_key'] for item in
                          self.registry.list_jobs(TENANT_A, enabled=False)],
                         ['retention-sweep'])
        self.assertEqual([item['job_key'] for item in
                          self.registry.list_jobs(TENANT_A, limit=1, offset=1)],
                         ['retention-sweep'])
        self.assertEqual([item['job_key'] for item in
                          self.registry.list_jobs(TENANT_B)],
                         ['nightly-backup'])
        self.assertEqual(self.registry.due_jobs(TENANT_A, now=1000.0), [
            self.registry.get_job(TENANT_A, 'nightly-backup')])
        self.assertEqual([item['job_key'] for item in
                          self.registry.due_jobs(TENANT_B, now=1000.0)],
                         ['nightly-backup'])

        with self.assertRaises(pmj.MaintenanceConflictError):
            self.register_site_job()
        self.assertIsNone(self.registry.set_job_enabled(
            TENANT_B, 'retention-sweep', True, now=1000.0))
        paused = self.registry.set_job_enabled(
            TENANT_A, 'nightly-backup', False, now=1001.0)
        self.assertFalse(paused['enabled'])
        self.assertEqual(paused['updated_at'], 1001.0)
        self.assertIsNone(self.registry.get_job(TENANT_A, 'nightly-backup')['claim_id'])
        self.assertEqual(self.registry.due_jobs(TENANT_A, now=2000.0), [])
        resumed = self.registry.set_job_enabled(
            TENANT_A, 'nightly-backup', True, now=1002.0)
        self.assertTrue(resumed['enabled'])
        self.assertEqual(resumed['updated_at'], 1002.0)
        self.assertEqual(len(self.registry.due_jobs(TENANT_A, now=1002.0)), 1)
        self.assertEqual(self.registry.list_claims(TENANT_A), [])

        # In-memory registry works too and contains no external/network path.
        with pmj.PilotMaintenanceJobRegistry(':memory:', now=lambda: 5.0) as mem:
            job = mem.register_job('ten-mem', 'job', 'cleanup',
                                   interval_seconds=30, metadata={'a': 1})
            self.assertEqual(job['next_due_at'], 5.0)
            self.assertEqual(mem.list_jobs('ten-mem')[0]['metadata'], {'a': 1})
        self.assertTrue(self.path.is_file())
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)

    def test_pure_next_due_time_and_due_ordering_tenant_isolation(self):
        self.assertEqual(pmj.compute_next_due_at(1000, 60, now=1000), 1060.0)
        self.assertEqual(pmj.compute_next_due_at(1000, 60, now=1059), 1060.0)
        self.assertEqual(pmj.compute_next_due_at(1000, 60, now=1060), 1120.0)
        self.assertEqual(pmj.compute_next_due_at(1000, 60, now=1119), 1120.0)
        self.assertEqual(pmj.compute_next_due_at(1000, 60, now=1120), 1180.0)
        self.assertEqual(pmj.compute_next_due_at(1000, 60, now=9999), 10000.0)
        self.assertEqual(pmj.compute_next_due_at(1000, 60, now=10000), 10060.0)
        self.assertEqual(pmj.compute_next_due_at(1000, 60, now=10000.5), 10060.0)
        self.assertEqual(pmj.compute_next_due_at(1000, 60, now=10060), 10120.0)
        self.assertEqual(pmj.compute_next_due_at(1000.5, 3600, now=1000.5),
                         4600.5)
        for args, now in [
            ((1000, 0), 1000), ((1000, -1), 1000), ((1000, True), 1000),
            ((1000, 60), float('nan')), ((float('inf'), 60), 1000),
            (('1000', 60), 1000), ((True, 60), 1000),
            ((1000, pmj.MAX_INTERVAL_SECONDS + 1), 1000),
        ]:
            with self.subTest(args=args, now=now):
                with self.assertRaises(pmj.MaintenanceValidationError):
                    pmj.compute_next_due_at(*args, now=now)

        self.register_site_job(key='b-job', start_at=1000.0)
        self.register_site_job(key='a-job', start_at=800.0, enabled=False)
        self.register_site_job(key='c-job', start_at=900.0)
        self.registry.set_job_enabled(TENANT_A, 'a-job', True, now=1000.0)
        self.registry.register_job(
            TENANT_B, 'b-job', 'cleanup', interval_seconds=10,
            start_at=0.0, now=1000.0)
        # due_jobs ordering and isolation.
        self.assertEqual([item['job_key'] for item in
                          self.registry.due_jobs(TENANT_A, now=799.0)],
                         [])
        self.assertEqual([item['job_key'] for item in
                          self.registry.due_jobs(TENANT_A, now=800.0)],
                         ['a-job'])
        self.assertEqual([item['job_key'] for item in
                          self.registry.due_jobs(TENANT_A, now=1000.0)],
                         ['a-job', 'c-job', 'b-job'])
        self.assertEqual([item['job_key'] for item in
                          self.registry.due_jobs(TENANT_B, now=1000.0)],
                         ['b-job'])
        self.assertEqual([item['job_key'] for item in
                          self.registry.due_jobs(TENANT_A, now=1000.0, limit=2)],
                         ['a-job', 'c-job'])
        for bad_limit in (0, -1, True, 1.5, pmj.MAX_DUE_LIMIT + 1):
            with self.assertRaises(pmj.MaintenanceValidationError):
                self.registry.due_jobs(TENANT_A, now=1000.0, limit=bad_limit)
        self.assertEqual(self.registry.due_jobs(TENANT_A, now=1000.0, limit=1)[0]
                         ['job_key'], 'a-job')
        self.assertEqual(self.registry.list_jobs('ten-missing'), [])
        self.assertEqual(self.registry.due_jobs('ten-missing', now=1000.0), [])

    def test_claim_job_idempotent_replay_non_due_running_and_lease_expiry(self):
        self.register_site_job(start_at=1000.0)
        self.register_site_job(key='disabled-job', start_at=1000.0,
                               enabled=False)
        self.assertIsNone(self.registry.claim_job(
            TENANT_A, 'missing-job', 'c-missing', now=1000.0))
        not_due = self.registry.claim_job(
            TENANT_A, 'nightly-backup', 'c1', now=999.0, lease_seconds=10)
        self.assertEqual(not_due['claimed'], False)
        self.assertEqual(not_due['idempotent_replay'], False)
        self.assertEqual(not_due['reason'], 'not_due')
        self.assertIsNone(not_due['claim'])
        self.assertEqual(not_due['job']['total_claims'], 0)
        disabled = self.registry.claim_job(
            TENANT_A, 'disabled-job', 'c-disabled', now=1000.0)
        self.assertEqual((disabled['claimed'], disabled['reason']),
                         (False, 'disabled'))

        first = self.registry.claim_job(
            TENANT_A, 'nightly-backup', 'c1', now=1000.0, lease_seconds=10)
        self.assertTrue(first['claimed'])
        self.assertFalse(first['idempotent_replay'])
        self.assertIsNone(first['reason'])
        self.assertEqual(first['claim']['claim_id'], 'c1')
        self.assertEqual(first['claim']['attempt'], 1)
        self.assertEqual(first['claim']['scheduled_for'], 1000.0)
        self.assertEqual(first['claim']['claimed_at'], 1000.0)
        self.assertEqual(first['claim']['lease_expires_at'], 1010.0)
        self.assertEqual(first['claim']['status'], 'claimed')
        self.assertEqual(first['job']['status'], 'running')
        self.assertEqual(first['job']['claim_id'], 'c1')
        self.assertEqual(first['job']['claim_expires_at'], 1010.0)
        self.assertEqual(first['job']['total_claims'], 1)

        replay = self.registry.claim_job(
            TENANT_A, 'nightly-backup', 'c1', now=1005.0, lease_seconds=10)
        self.assertFalse(replay['claimed'])
        self.assertTrue(replay['idempotent_replay'])
        self.assertEqual(replay['reason'], 'idempotent_replay')
        self.assertEqual(replay['claim']['claim_id'], 'c1')
        self.assertEqual(replay['job']['total_claims'], 1)
        self.assertEqual(len(self.registry.list_claims(TENANT_A)), 1)
        self.assertEqual(replay['job']['status'], 'running')
        other = self.registry.claim_job(
            TENANT_A, 'nightly-backup', 'c2', now=1005.0, lease_seconds=10)
        self.assertFalse(other['claimed'])
        self.assertEqual(other['reason'], 'already_claimed')
        self.assertEqual(other['job']['total_claims'], 1)
        self.assertEqual(self.registry.due_jobs(TENANT_A, now=1009.0), [])
        self.assertEqual([item['job_key'] for item in
                          self.registry.due_jobs(TENANT_A, now=1010.0)],
                         ['nightly-backup'])
        with self.assertRaises(pmj.MaintenanceConflictError):
            self.registry.claim_job(TENANT_A, 'disabled-job', 'c1', now=1005.0)

        # At the lease boundary a new claim can reclaim; old claim becomes expired
        # and its late completion reports conflict without touching c2.
        reclaimed = self.registry.claim_job(
            TENANT_A, 'nightly-backup', 'c2', now=1010.0, lease_seconds=10)
        self.assertTrue(reclaimed['claimed'])
        self.assertEqual(reclaimed['claim']['attempt'], 2)
        self.assertEqual(reclaimed['job']['total_claims'], 2)
        claims = self.registry.list_claims(TENANT_A)
        self.assertEqual([(c['claim_id'], c['status'], c['attempt'])
                          for c in claims],
                         [('c1', 'expired', 1), ('c2', 'claimed', 2)])
        self.assertEqual(claims[0]['completed_at'], 1010.0)
        with self.assertRaises(pmj.MaintenanceConflictError):
            self.registry.succeed_job(
                TENANT_A, 'nightly-backup', 'c1', now=1011.0)
        with self.assertRaises(pmj.MaintenanceConflictError):
            self.registry.fail_job(
                TENANT_A, 'nightly-backup', 'c1', now=1011.0)
        self.assertEqual(self.registry.get_job(
            TENANT_A, 'nightly-backup')['claim_id'], 'c2')

        # Claim ids are tenant scoped: B may use c1 for its own job.
        self.register_site_job(tenant=TENANT_B, key='b-job', start_at=1000.0)
        b_claim = self.registry.claim_job(
            TENANT_B, 'b-job', 'c1', now=1000.0, lease_seconds=10)
        self.assertTrue(b_claim['claimed'])
        self.assertEqual(b_claim['job']['tenant_id'], TENANT_B)
        self.assertIsNone(self.registry.claim_job(
            TENANT_B, 'nightly-backup', 'c-b', now=1000.0))
        self.assertIsNone(self.registry.succeed_job(
            TENANT_B, 'b-job', 'c1-missing', now=1001.0))
        self.assertIsNone(self.registry.fail_job(
            TENANT_B, 'nightly-backup', 'c1', now=1001.0))

    def test_concurrent_claim_only_one_wins(self):
        self.register_site_job(start_at=1000.0)
        second = pmj.PilotMaintenanceJobRegistry(self.path, now=lambda: 1000.0)
        self.addCleanup(second.close)
        barrier = threading.Barrier(2)

        def attempt(registry, claim_id):
            barrier.wait(timeout=5)
            return registry.claim_job(
                TENANT_A, 'nightly-backup', claim_id, now=1000.0,
                lease_seconds=30)

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(
                lambda pair: attempt(*pair),
                [(self.registry, 'thread-claim-1'), (second, 'thread-claim-2')]))
        claimed = [item for item in results if item['claimed']]
        not_claimed = [item for item in results if not item['claimed']]
        self.assertEqual(len(claimed), 1, results)
        self.assertEqual(len(not_claimed), 1, results)
        self.assertEqual(not_claimed[0]['reason'], 'already_claimed')
        self.assertEqual(self.registry.get_job(
            TENANT_A, 'nightly-backup')['total_claims'], 1)
        self.assertEqual(len(self.registry.list_claims(TENANT_A)), 1)

    def test_success_completion_drift_free_due_and_idempotent_replay(self):
        self.register_site_job(start_at=1000.0, interval_seconds=60)
        self.assertEqual(self.registry.succeed_job(
            TENANT_A, 'nightly-backup', 'missing-claim', now=1001.0), None)
        claim = self.registry.claim_job(
            TENANT_A, 'nightly-backup', 'run-1', now=1000.0, lease_seconds=60)
        self.assertTrue(claim['claimed'])
        self.assertIsNone(self.registry.claim_job(
            TENANT_A, 'missing-job', 'run-x', now=1000.0))
        self.assertIsNone(self.registry.succeed_job(
            TENANT_B, 'nightly-backup', 'run-1', now=1001.0))
        result = self.registry.succeed_job(
            TENANT_A, 'nightly-backup', 'run-1', now=1005.0)
        self.assertTrue(result['completed'])
        self.assertFalse(result['idempotent_replay'])
        self.assertEqual(result['status'], 'succeeded')
        self.assertEqual(result['next_due_at'], 1060.0)
        self.assertIsNone(result['backoff_seconds'])
        self.assertEqual(result['job']['status'], 'scheduled')
        self.assertEqual(result['job']['consecutive_failures'], 0)
        self.assertEqual(result['job']['total_claims'], 1)
        self.assertEqual(result['job']['last_run_at'], 1005.0)
        self.assertEqual(result['job']['last_succeeded_at'], 1005.0)
        self.assertEqual(result['job']['next_due_at'], 1060.0)
        self.assertIsNone(result['job']['claim_id'])
        self.assertIsNone(result['job']['claim_expires_at'])
        self.assertIsNone(result['job']['last_error'])
        self.assertEqual(result['claim']['status'], 'succeeded')
        self.assertEqual(result['claim']['completed_at'], 1005.0)
        self.assertEqual(result['claim']['next_due_at'], 1060.0)

        replay = self.registry.succeed_job(
            TENANT_A, 'nightly-backup', 'run-1', now=1040.0)
        self.assertTrue(replay['completed'])
        self.assertTrue(replay['idempotent_replay'])
        self.assertEqual(replay['next_due_at'], 1060.0)
        self.assertEqual(replay['job']['next_due_at'], 1060.0)
        self.assertEqual(replay['job']['total_claims'], 1)
        self.assertEqual(self.registry.claim_job(
            TENANT_A, 'nightly-backup', 'run-x', now=1059.0)['reason'],
            'not_due')
        with self.assertRaises(pmj.MaintenanceConflictError):
            self.registry.fail_job(
                TENANT_A, 'nightly-backup', 'run-1', now=1040.0)

        # Succeeding at/after the next scheduled slot skips missed occurrences:
        # scheduled_for=1060, now=1120 => next due strictly after 1120 is 1180.
        claim2 = self.registry.claim_job(
            TENANT_A, 'nightly-backup', 'run-2', now=1060.0, lease_seconds=120)
        self.assertTrue(claim2['claimed'])
        done2 = self.registry.succeed_job(
            TENANT_A, 'nightly-backup', 'run-2', now=1120.0)
        self.assertEqual(done2['next_due_at'], 1180.0)
        self.assertEqual(done2['job']['total_claims'], 2)
        self.assertEqual(done2['job']['last_succeeded_at'], 1120.0)
        self.assertEqual([c['claim_id'] for c in
                          self.registry.list_claims(TENANT_A)],
                         ['run-1', 'run-2'])

    def test_failure_backoff_dead_state_idempotency_and_retry_success(self):
        self.register_site_job(
            start_at=1000.0, interval_seconds=60, max_attempts=3,
            base_backoff_seconds=10.0, backoff_multiplier=2.0,
            max_backoff_seconds=25.0)
        self.assertIsNone(self.registry.fail_job(
            TENANT_A, 'nightly-backup', 'missing', now=1001.0))
        claim = self.registry.claim_job(
            TENANT_A, 'nightly-backup', 'fail-1', now=1000.0, lease_seconds=30)
        self.assertTrue(claim['claimed'])
        failed = self.registry.fail_job(
            TENANT_A, 'nightly-backup', 'fail-1', now=1001.0,
            error='  synthetic failure  ')
        self.assertTrue(failed['completed'])
        self.assertFalse(failed['idempotent_replay'])
        self.assertEqual(failed['status'], 'failed')
        self.assertEqual(failed['backoff_seconds'], 10.0)
        self.assertEqual(failed['next_due_at'], 1011.0)
        self.assertEqual(failed['job']['status'], 'failed')
        self.assertEqual(failed['job']['consecutive_failures'], 1)
        self.assertEqual(failed['job']['last_error'], 'synthetic failure')
        self.assertEqual(failed['job']['last_failed_at'], 1001.0)
        self.assertEqual(failed['job']['last_run_at'], 1001.0)
        self.assertEqual(failed['job']['next_due_at'], 1011.0)
        self.assertIsNone(failed['job']['claim_id'])
        self.assertEqual(failed['claim']['status'], 'failed')
        self.assertEqual(failed['claim']['error'], 'synthetic failure')
        self.assertEqual(failed['claim']['backoff_seconds'], 10.0)

        # Replaying the same failed claim is idempotent (no second backoff or
        # mutation), and the job is not due before its backoff timestamp.
        replay = self.registry.fail_job(
            TENANT_A, 'nightly-backup', 'fail-1', now=2000.0,
            error='different ignored error')
        self.assertTrue(replay['completed'])
        self.assertTrue(replay['idempotent_replay'])
        self.assertEqual(replay['status'], 'failed')
        self.assertEqual(replay['backoff_seconds'], 10.0)
        self.assertEqual(replay['next_due_at'], 1011.0)
        self.assertEqual(replay['job']['consecutive_failures'], 1)
        self.assertEqual(replay['job']['last_error'], 'synthetic failure')
        self.assertEqual(self.registry.due_jobs(TENANT_A, now=1010.0), [])
        self.assertEqual([j['job_key'] for j in
                          self.registry.due_jobs(TENANT_A, now=1011.0)],
                         ['nightly-backup'])
        self.assertEqual(self.registry.claim_job(
            TENANT_A, 'nightly-backup', 'too-early', now=1010.0)['reason'],
            'not_due')
        with self.assertRaises(pmj.MaintenanceConflictError):
            self.registry.succeed_job(
                TENANT_A, 'nightly-backup', 'fail-1', now=1011.0)

        # Success on retry resets consecutive failures and resumes schedule.
        retry = self.registry.claim_job(
            TENANT_A, 'nightly-backup', 'retry-1', now=1011.0, lease_seconds=30)
        self.assertTrue(retry['claimed'])
        self.assertEqual(retry['claim']['attempt'], 2)
        self.assertEqual(retry['claim']['scheduled_for'], 1011.0)
        recovered = self.registry.succeed_job(
            TENANT_A, 'nightly-backup', 'retry-1', now=1012.0)
        self.assertEqual(recovered['job']['status'], 'scheduled')
        self.assertEqual(recovered['job']['consecutive_failures'], 0)
        self.assertEqual(recovered['job']['last_error'], None)
        self.assertEqual(recovered['next_due_at'], 1071.0)
        self.assertEqual(recovered['job']['total_claims'], 2)

        # Drive consecutive failures 1, 2 then 3 -> dead with no next due.
        expected = [
            ('fail-a', 1071.0, 1081.0, 10.0, 'failed'),
            ('fail-b', 1081.0, 1101.0, 20.0, 'failed'),
            ('fail-c', 1101.0, None, None, 'dead'),
        ]
        for claim_id, now, expected_next, expected_backoff, expected_status in expected:
            claimed = self.registry.claim_job(
                TENANT_A, 'nightly-backup', claim_id, now=now, lease_seconds=30)
            self.assertTrue(claimed['claimed'], claimed)
            outcome = self.registry.fail_job(
                TENANT_A, 'nightly-backup', claim_id, now=now,
                error=f'synthetic failure {claim_id}')
            self.assertEqual(outcome['status'], expected_status)
            self.assertEqual(outcome['next_due_at'], expected_next)
            self.assertEqual(outcome['backoff_seconds'], expected_backoff)
            self.assertEqual(outcome['job']['status'], expected_status)
        self.assertEqual(outcome['job']['consecutive_failures'], 3)
        self.assertEqual(outcome['job']['total_claims'], 5)
        self.assertEqual(outcome['job']['next_due_at'], None)
        self.assertEqual(self.registry.due_jobs(TENANT_A, now=10 ** 9), [])
        dead_replay = self.registry.fail_job(
            TENANT_A, 'nightly-backup', 'fail-c', now=10 ** 9)
        self.assertTrue(dead_replay['completed'])
        self.assertTrue(dead_replay['idempotent_replay'])
        self.assertEqual(dead_replay['status'], 'dead')
        self.assertIsNone(dead_replay['backoff_seconds'])
        self.assertIsNone(dead_replay['next_due_at'])
        self.assertEqual(self.registry.claim_job(
            TENANT_A, 'nightly-backup', 'after-dead', now=10 ** 9)['reason'],
            'dead')
        with self.assertRaises(pmj.MaintenanceConflictError):
            self.registry.succeed_job(
                TENANT_A, 'nightly-backup', 'fail-c', now=10 ** 9)
        claims = self.registry.list_claims(TENANT_A)
        self.assertEqual([c['attempt'] for c in claims], [1, 2, 3, 4, 5])
        self.assertEqual(claims[-1]['status'], 'failed')
        self.assertEqual(claims[-1]['backoff_seconds'], None)

        # max_attempts=1 reaches dead on the first failure.
        self.register_site_job(key='one-shot', start_at=0.0, max_attempts=1)
        one = self.registry.claim_job(
            TENANT_A, 'one-shot', 'one-claim', now=0.0, lease_seconds=1)
        self.assertTrue(one['claimed'])
        one_fail = self.registry.fail_job(
            TENANT_A, 'one-shot', 'one-claim', now=0.5)
        self.assertEqual(one_fail['status'], 'dead')
        self.assertIsNone(one_fail['next_due_at'])
        self.assertIsNone(one_fail['backoff_seconds'])
        self.assertEqual(one_fail['job']['consecutive_failures'], 1)

    def test_persistence_reopen_tenant_isolation_and_claim_history(self):
        self.register_site_job(key='a-job', start_at=1000.0)
        self.register_site_job(tenant=TENANT_B, key='b-job', start_at=1000.0)
        claim_a = self.registry.claim_job(
            TENANT_A, 'a-job', 'persist-a', now=1000.0, lease_seconds=60)
        self.assertTrue(claim_a['claimed'])
        before = self.registry.get_job(TENANT_A, 'a-job')
        self.registry.close()
        self.registry = pmj.PilotMaintenanceJobRegistry(
            self.path, now=lambda: 1001.0)
        self.addCleanup(self.registry.close)
        reopened = self.registry.get_job(TENANT_A, 'a-job')
        self.assertEqual(reopened, before)
        self.assertEqual(reopened['status'], 'running')
        self.assertTrue(reopened['claim_id'], 'persist-a')
        # Foreign tenant cannot see or complete A's job/claim.
        self.assertIsNone(self.registry.get_job(TENANT_B, 'a-job'))
        self.assertIsNone(self.registry.succeed_job(
            TENANT_B, 'a-job', 'persist-a', now=1002.0))
        self.assertIsNone(self.registry.fail_job(
            TENANT_B, 'a-job', 'persist-a', now=1002.0))
        self.assertEqual(self.registry.list_claims(TENANT_B), [])
        # A can still complete its persisted active claim after reopen.
        done = self.registry.succeed_job(
            TENANT_A, 'a-job', 'persist-a', now=1002.0)
        self.assertTrue(done['completed'])
        self.assertEqual(done['job']['status'], 'scheduled')
        self.assertEqual(done['next_due_at'], 1060.0)
        b_job = self.registry.get_job(TENANT_B, 'b-job')
        self.assertEqual(b_job['status'], 'scheduled')
        self.assertEqual(b_job['total_claims'], 0)
        self.assertEqual(self.registry.list_claims(TENANT_A)[0]['claim_id'],
                         'persist-a')
        self.assertEqual(self.registry.list_claims(TENANT_A, job_key='a-job')[0]
                         ['status'], 'succeeded')

    def test_validation_secret_free_errors_and_no_external_calls(self):
        with self.assertRaises(pmj.MaintenanceValidationError):
            pmj.PilotMaintenanceJobRegistry(self.path, now='not-callable')
        bad_path = Path(self.tmp.name) / 'not-a-database-file'
        bad_path.mkdir()
        with self.assertRaises(pmj.MaintenanceStorageError) as caught:
            pmj.PilotMaintenanceJobRegistry(bad_path).close()
        self.assertNotIn(self.tmp.name, str(caught.exception))
        for bad_tenant in (None, '', ' ten', 'ten ', 'ten a', 'ten\x00',
                           'a' * 201, 123):
            with self.subTest(bad_tenant=bad_tenant):
                with self.assertRaises(pmj.MaintenanceValidationError):
                    self.registry.get_job(bad_tenant, 'job')
        for kwargs, message in [
            ({'job_key': ''}, 'Job key'),
            ({'job_key': 'bad job'}, 'Job key'),
            ({'job_key': 'x' * 65}, 'Job key'),
            ({'job_type': 'UPPER'}, 'Job type'),
            ({'job_type': 'bad type'}, 'Job type'),
            ({'interval_seconds': 0}, 'interval_seconds'),
            ({'interval_seconds': -1}, 'interval_seconds'),
            ({'interval_seconds': True}, 'interval_seconds'),
            ({'interval_seconds': 1.5}, 'interval_seconds'),
            ({'interval_seconds': pmj.MAX_INTERVAL_SECONDS + 1}, 'interval_seconds'),
            ({'enabled': 1}, 'enabled'),
            ({'max_attempts': 0}, 'max_attempts'),
            ({'max_attempts': 21}, 'max_attempts'),
            ({'max_attempts': True}, 'max_attempts'),
            ({'base_backoff_seconds': 0}, 'base_backoff_seconds'),
            ({'base_backoff_seconds': True}, 'base_backoff_seconds'),
            ({'backoff_multiplier': 0.5}, 'backoff_multiplier'),
            ({'max_backoff_seconds': 1, 'base_backoff_seconds': 10},
             'max_backoff_seconds'),
            ({'start_at': float('nan')}, 'start_at'),
            ({'start_at': True}, 'start_at'),
            ({'now': float('inf')}, 'now'),
            ({'metadata': ['not', 'object']}, 'metadata'),
            ({'metadata': {'password': 'x'}}, 'secret'),
            ({'metadata': {'nested': {'api_key': 'x'}}}, 'secret'),
            ({'metadata': {'nested': f'Bearer {SECRET_MARKER}'}}, 'secret'),
            ({'metadata': {'data': 'x' * 1025}}, 'metadata'),
        ]:
            options = dict(
                job_key='validation-job',
                job_type='cleanup',
                interval_seconds=60,
            )
            options.update(kwargs)
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(pmj.MaintenanceValidationError) as error:
                    self.registry.register_job(
                        TENANT_A, options.pop('job_key'),
                        options.pop('job_type'), **options)
                self.assertNotIn(SECRET_MARKER, str(error.exception))
                self.assertNotIn('x' * 100, str(error.exception))
        with self.assertRaises(pmj.MaintenanceValidationError):
            self.registry.list_jobs(TENANT_A, enabled=1)
        with self.assertRaises(pmj.MaintenanceValidationError):
            self.registry.list_jobs(TENANT_A, status='unknown')
        with self.assertRaises(pmj.MaintenanceValidationError):
            self.registry.list_claims(TENANT_A, job_key='bad job')
        with self.assertRaises(pmj.MaintenanceValidationError):
            self.registry.claim_job(
                TENANT_A, 'job', 'bad claim id', now=1000.0)
        with self.assertRaises(pmj.MaintenanceValidationError):
            self.registry.claim_job(
                TENANT_A, 'job', 'claim-id', now=1000.0, lease_seconds=0)
        with self.assertRaises(pmj.MaintenanceValidationError):
            self.registry.claim_job(
                TENANT_A, 'job', 'claim-id', now=1000.0,
                lease_seconds=pmj.MAX_LEASE_SECONDS + 1)
        for bad_now in (float('nan'), float('inf'), True, '1000'):
            with self.assertRaises(pmj.MaintenanceValidationError):
                self.registry.due_jobs(TENANT_A, now=bad_now)
        with self.assertRaises(pmj.MaintenanceValidationError):
            self.registry.fail_job(
                TENANT_A, 'nightly-backup', 'missing', now=1000.0,
                error='password=SHOULD-NOT-LEAK')
        with self.assertRaises(pmj.MaintenanceValidationError):
            self.registry.fail_job(
                TENANT_A, 'nightly-backup', 'missing', now=1000.0,
                error='bad\nline')
        with self.assertRaises(pmj.MaintenanceValidationError):
            self.registry.fail_job(
                TENANT_A, 'nightly-backup', 'missing', now=1000.0,
                error='x' * 241)

        # Full lifecycle succeeds while socket/http network constructors are
        # booby-trapped: the module makes no external calls.
        with patch.object(socket, 'socket',
                          side_effect=AssertionError('no network')), \
             patch('http.client.HTTPConnection',
                   side_effect=AssertionError('no network')):
            job = self.registry.register_job(
                TENANT_A, 'no-network-job', 'usage_rollup',
                interval_seconds=60, start_at=1000.0, now=1000.0)
            claim = self.registry.claim_job(
                TENANT_A, 'no-network-job', 'offline-claim', now=1000.0)
            self.assertTrue(claim['claimed'])
            done = self.registry.succeed_job(
                TENANT_A, 'no-network-job', 'offline-claim', now=1001.0)
            self.assertEqual(done['job']['status'], 'scheduled')
            self.assertEqual(job['job_key'], 'no-network-job')
            failure = self.registry.register_job(
                TENANT_A, 'offline-failure-job', 'cleanup',
                interval_seconds=60, start_at=1000.0, now=1000.0)
            self.assertEqual(failure['status'], 'scheduled')
            self.registry.claim_job(
                TENANT_A, 'offline-failure-job', 'offline-fail',
                now=1000.0)
            failed = self.registry.fail_job(
                TENANT_A, 'offline-failure-job', 'offline-fail',
                now=1001.0, error='synthetic local failure')
            self.assertEqual(failed['status'], 'failed')
            self.assertEqual(failed['backoff_seconds'], compute_backoff(1))
            json.dumps(done, allow_nan=False)
            json.dumps(failed, allow_nan=False)
            self.assertNotIn(self.tmp.name, json.dumps(done) + json.dumps(failed))
        self.assertTrue(math.isfinite(failed['next_due_at']))


if __name__ == '__main__':
    unittest.main()
