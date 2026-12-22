"""A513 pilot-gate proof: five-agent concurrency and tenant isolation under load.

Synthetic private SQLite only; deterministic fixtures/clocks and threading
Barrier/Event coordination; no sleeps or timing-based assertions; no real
customers, permits, roads, suppliers, email, network, LLM/provider calls,
deployment, secrets or sending. **NOT YET READY FOR PILOTS** retained.

Audit first (read-only; no production or existing test edits):
- ``pilot_signal_watcher.py``: one SQLite connection per store
  (``check_same_thread=False``, ``timeout=5``), ``PRAGMA busy_timeout=5000``
  and a ``threading.RLock`` around every operation; writes use
  ``BEGIN IMMEDIATE``; ``(tenant_id, fingerprint)`` is UNIQUE and duplicate
  ingestion returns the existing signal without appending an event.
- ``pilot_access_agent.py``: same connection/RLock/BEGIN IMMEDIATE pattern;
  per-tenant tables with composite primary keys; per-tenant caps; storage
  errors map to fixed ``AccessAgentStorageError``.
- ``pilot_decision_briefs.py``: same pattern; immutable decisions/outcomes/
  ledger rows with composite PK/UNIQUE constraints; legal lifecycle transitions
  under RLock/BEGIN IMMEDIATE; fixed storage/state/conflict errors.
- ``pilot_closure_predictor.py``: same pattern; historical events and
  predictions composite-keyed per tenant; prediction snapshots compute from
  own-tenant event rows inside the lock; fixed storage/conflict errors.
- ``pilot_supplier_chaser.py``: same pattern; chases/drafts/responses
  composite-keyed, response idempotency key unique index per tenant
  (``WHERE idempotency_key IS NOT NULL``) inside RLock/BEGIN IMMEDIATE;
  fixed storage/conflict errors.
- All five stores therefore claim per-instance thread safety via RLock plus
  process/file-level SQLite locking via busy_timeout=5000. This gate proves
  those claims under bounded parallel load across two tenants and a separate
  ``PilotAgentFacade`` (which opens its own second set of connections) reading
  the same file concurrently, plus fail-closed behavior under an exclusive
  SQLite lock. No module is bypassed or monkeypatched; no fix is forced.
"""

from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import threading
import unittest

from corridor_lifeline import pilot_access_agent as access
from corridor_lifeline import pilot_agent_facade as facade
from corridor_lifeline import pilot_closure_predictor as closure
from corridor_lifeline import pilot_decision_briefs as decisions
from corridor_lifeline import pilot_signal_watcher as signals
from corridor_lifeline import pilot_supplier_chaser as chaser

BASE = datetime(2026, 12, 23, 3, 0, 0, tzinfo=timezone.utc)
FACADE_NOW = BASE + timedelta(hours=5)
TENANT_A = 'tenant_a513_alpha'
TENANT_B = 'tenant_b513_beta'
TAG_A = 'A513-A'
TAG_B = 'A513-B'
MARKER_A = TAG_A + '-'
MARKER_B = TAG_B + '-'


_TEMPLATE_TMP = None
_TEMPLATE_PATH = None


def setUpModule():
    global _TEMPLATE_TMP, _TEMPLATE_PATH
    _TEMPLATE_TMP = tempfile.TemporaryDirectory(prefix='a513-schema-')
    template_dir = Path(_TEMPLATE_TMP.name) / 'pilot-data'
    template_dir.mkdir(parents=True, mode=0o700)
    _TEMPLATE_PATH = template_dir / 'pilot.sqlite3'
    stores = [
        signals.PilotSignalWatcherRegistry(_TEMPLATE_PATH),
        access.PilotAccessAgent(_TEMPLATE_PATH),
        decisions.PilotDecisionBriefsRegistry(_TEMPLATE_PATH),
        closure.PilotClosurePredictorStore(_TEMPLATE_PATH),
        chaser.PilotSupplierChaserStore(_TEMPLATE_PATH),
        facade.PilotAgentFacade(_TEMPLATE_PATH),
    ]
    for store in reversed(stores):
        store.close()


def tearDownModule():
    _TEMPLATE_TMP.cleanup()


class FakeClock:
    def __init__(self, value):
        self.value = value

    def __call__(self):
        return self.value


def iso(value):
    return value.astimezone(timezone.utc).isoformat(timespec='seconds')


def text_has(text, markers):
    return any(marker in text for marker in markers)


def database_snapshot(path):
    uri = Path(path).resolve().as_uri() + '?mode=ro'
    connection = sqlite3.connect(uri, uri=True)
    try:
        tables = [
            row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()
        ]
        snapshot = {}
        for table in tables:
            snapshot[table] = [
                tuple(row) for row in connection.execute(
                    f'SELECT * FROM "{table}" ORDER BY 1').fetchall()
            ]
        return snapshot
    finally:
        connection.close()


def file_sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class PilotAgentConcurrencyGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='a513-concurrency-gate-')
        self.addCleanup(self.tmp.cleanup)
        self.data_dir = Path(self.tmp.name) / 'pilot-data'
        self.path = self.data_dir / 'pilot.sqlite3'
        self.data_dir.mkdir(parents=True, mode=0o700)
        shutil.copyfile(_TEMPLATE_PATH, self.path)
        os.chmod(self.path, 0o600)
        self.clock = FakeClock(BASE)
        self.watcher = signals.PilotSignalWatcherRegistry(
            self.path, now=self.clock)
        self.addCleanup(self.watcher.close)
        self.access = access.PilotAccessAgent(self.path, now=self.clock)
        self.addCleanup(self.access.close)
        self.decisions = decisions.PilotDecisionBriefsRegistry(
            self.path, now=self.clock)
        self.addCleanup(self.decisions.close)
        self.predictor = closure.PilotClosurePredictorStore(
            self.path, now=self.clock)
        self.addCleanup(self.predictor.close)
        self.chaser = chaser.PilotSupplierChaserStore(
            self.path, now=self.clock)
        self.addCleanup(self.chaser.close)
        self.facade = facade.PilotAgentFacade(
            self.path, now=FakeClock(FACADE_NOW))
        self.addCleanup(self.facade.close)

    # ------------------------------------------------------------------
    # Synthetic fixture builders (caller-supplied labels only)
    # ------------------------------------------------------------------
    def _notice_payload(self, tag):
        return {
            'source_id': f'{tag}-SOURCE',
            'title': f'{tag}-NOTICE-TITLE',
            'corridor_label': f'{tag}-CORRIDOR',
            'route_label': f'{tag}-ROUTE',
            'text': (
                f'{tag}-NOTICE-TEXT escorted-only movement and shoulder '
                'scouring at synthetic corridor'),
            'observed_at': iso(BASE - timedelta(hours=1)),
            'severity': 'warning',
        }

    def _ingest_notice(self, tenant, tag, at):
        return self.watcher.ingest_deterministic(
            tenant, 'unstructured_notice', self._notice_payload(tag),
            source_label='synthetic_fixture',
            licence_label='synthetic_test_only',
            actor='synthetic-load', at=at)

    def _create_rule(self, tenant, tag, at):
        return self.access.create_rule(
            tenant, rule_label=f'{tag}-RULE',
            vehicle_combination=f'{tag}-VEHICLE',
            route_label=f'{tag}-ROUTE', effect='allow',
            conditions={'escort_required': False},
            required_documents=[f'{tag}-DOCUMENT'],
            actor='synthetic-load', at=at)

    def _record_readiness(self, tenant, tag, at):
        return self.access.record_route_readiness(
            tenant, site_label=f'{tag}-SITE',
            corridor_label=f'{tag}-CORRIDOR',
            route_label=f'{tag}-ROUTE', route_role='alternate',
            status='ready', actor='synthetic-load', at=at)

    def _decision_inputs(self, tag):
        return {
            'signal': {
                'code': 'low_fuel_reserve',
                'label': f'{tag}-SIGNAL',
                'site_id': f'{tag.lower()}-site-001',
                'observed_at': BASE - timedelta(minutes=15),
                'severity': 'high',
                'source_label': 'synthetic',
            },
            'forecast': {
                'model_label': 'a513_synthetic_model',
                'p50_hours': 8.0,
                'p80_hours': 12.0,
            },
            'runway': {
                'measured_at': BASE - timedelta(hours=2),
                'hours_to_reserve': 10.0,
                'safety_buffer_hours': 2.0,
            },
            'moves': [
                {
                    'code': 'bring_forward',
                    'label': f'{tag}-MOVE-ONE',
                    'modelled_cost': 420.5,
                    'modelled_lead_time_hours': 3.0,
                    'modelled_hours_gained': 6.5,
                    'cost_unit_label': 'synthetic_aud',
                },
                {
                    'code': 'reduce_burn',
                    'label': f'{tag}-MOVE-TWO',
                    'modelled_cost': 0.0,
                    'modelled_lead_time_hours': 0.5,
                    'modelled_hours_gained': 6.5,
                },
            ],
        }

    def _propose_decision(self, tenant, tag, at):
        return self.decisions.propose_decision(
            tenant, actor='synthetic-load', at=at,
            **self._decision_inputs(tag))

    def _create_event(self, tenant, tag, duration_hours, at):
        return self.predictor.create_historical_event(
            tenant, corridor_label=f'{tag}-CORRIDOR',
            duration_hours=duration_hours, actor='synthetic-load', at=at)

    def _create_prediction(self, tenant, tag, at):
        return self.predictor.create_prediction_snapshot(
            tenant, corridor_label=f'{tag}-CORRIDOR', runway_hours=5.0,
            actor='synthetic-load', at=at)

    def _create_chase(self, tenant, tag, at_service, *, supplier_suffix='a'):
        return self.chaser.create_chase(
            tenant, supplier_id='sup_' + supplier_suffix * 24,
            supplier_label=f'{tag}-SUPPLIER',
            docket_reference=f'{tag}-DOCKET',
            subject_label=f'{tag}-SUBJECT',
            chase_due_at=BASE + timedelta(hours=10),
            escalation_due_at=BASE + timedelta(hours=20),
            actor='synthetic-load', at=at_service)['chase']

    def _create_draft(self, tenant, chase_id, tag, at):
        return self.chaser.create_draft(
            tenant, chase_id, body=f'{tag}-DRAFT synthetic fixture body',
            actor='synthetic-load', at=at)

    def _summary_invariants(self, summary, tenant):
        self.assertEqual(summary['format'], facade.SUMMARY_FORMAT)
        self.assertEqual(summary['tenant_id'], tenant)
        self.assertEqual(summary['agent_order'], list(facade.AGENT_ORDER))
        self.assertEqual(summary['agent_count'], 5)
        self.assertEqual(list(summary['agents']), list(facade.AGENT_ORDER))
        self.assertTrue(summary['read_only'])
        self.assertFalse(summary['mutation_performed'])
        self.assertFalse(summary['network_used'])
        self.assertFalse(summary['llm_used'])
        self.assertEqual(summary['external_calls'], 0)
        self.assertTrue(summary['synthetic_only'])
        self.assertTrue(summary['modelled_and_measured_labels_preserved'])
        self.assertTrue(summary['not_yet_ready_for_pilots'])
        aggregate = summary['aggregate']
        self.assertEqual(aggregate['agents_ok'], 5)
        self.assertEqual(aggregate['agents_unavailable'], 0)
        agents = summary['agents']
        signal_counts = agents['signal_watcher']['counts']
        access_counts = agents['access_agent']['counts']
        decision_counts = agents['decision_briefs']['counts']
        closure_counts = agents['closure_predictor']['counts']
        chaser_counts = agents['supplier_chaser']['counts']
        for counts in (signal_counts, access_counts, decision_counts,
                       closure_counts, chaser_counts):
            for value in counts.values():
                if isinstance(value, int):
                    self.assertGreaterEqual(value, 0)
                elif isinstance(value, dict):
                    for nested in value.values():
                        if isinstance(nested, int):
                            self.assertGreaterEqual(nested, 0)
        total_records = (
            signal_counts['signals_total']
            + access_counts['rules_total']
            + access_counts['route_readiness_snapshots']
            + access_counts['operating_condition_snapshots']
            + access_counts['clearances_total']
            + access_counts['permit_pack_drafts']
            + decision_counts['decisions_total']
            + closure_counts['historical_events']
            + closure_counts['predictions_total']
            + chaser_counts['chases_total']
            + chaser_counts['drafts_total']
            + chaser_counts['responses_total'])
        self.assertEqual(
            aggregate['total_tracked_records'], total_records)
        audit_total = sum(
            agents[name]['counts']['audit_events']
            for name in facade.AGENT_ORDER)
        self.assertEqual(aggregate['total_audit_events'], audit_total)
        self.assertEqual(
            aggregate['has_any_data'],
            total_records > 0 or audit_total > 0)
        for name in facade.AGENT_ORDER:
            self.assertEqual(agents[name]['status'], 'ok')
            self.assertTrue(agents[name]['read_only'])
            self.assertIn(agents[name]['data_state'], ('empty', 'populated'))
            self.assertEqual(
                agents[name]['data_state'],
                'empty' if (
                    name == 'signal_watcher' and
                    signal_counts['signals_total'] == 0 or
                    name == 'access_agent' and (
                        access_counts['rules_total']
                        + access_counts['route_readiness_snapshots']
                        + access_counts['operating_condition_snapshots']
                        + access_counts['clearances_total']
                        + access_counts['permit_pack_drafts']) == 0 or
                    name == 'decision_briefs' and
                    decision_counts['decisions_total'] == 0 or
                    name == 'closure_predictor' and (
                        closure_counts['historical_events']
                        + closure_counts['predictions_total']) == 0 or
                    name == 'supplier_chaser' and (
                        chaser_counts['chases_total']
                        + chaser_counts['drafts_total']
                        + chaser_counts['responses_total']) == 0
                ) else 'populated')
        text = json.dumps(summary, sort_keys=True)
        foreign = MARKER_B if tenant == TENANT_A else MARKER_A
        self.assertNotIn(foreign, text)
        self.assertNotIn(
            TENANT_B if tenant == TENANT_A else TENANT_A, text)
        for forbidden in (
                'Traceback', 'sqlite3', 'OperationalError', 'database is locked',
                '/Volumes/', 'password=', 'token='):
            self.assertNotIn(forbidden, text)
        # Bounded-load upper bounds; summary may be observed mid-load.
        if tenant == TENANT_A:
            self.assertLessEqual(signal_counts['signals_total'], 3)
        else:
            self.assertLessEqual(signal_counts['signals_total'], 2)
        self.assertLessEqual(access_counts['rules_total'], 1)
        self.assertLessEqual(access_counts['route_readiness_snapshots'], 1)
        self.assertLessEqual(decision_counts['decisions_total'], 2)
        self.assertLessEqual(closure_counts['historical_events'], 1)
        self.assertLessEqual(closure_counts['predictions_total'], 1)
        self.assertLessEqual(chaser_counts['chases_total'], 1)
        self.assertLessEqual(chaser_counts['drafts_total'], 1)
        self.assertLessEqual(chaser_counts['responses_total'], 1)

    # ------------------------------------------------------------------
    # Test 1: bounded parallel writes/reads across all five stores + facade
    # ------------------------------------------------------------------
    def test_parallel_load_two_tenants_counts_isolation_and_facade_consistency(self):
        writer_threads = []
        results = {}
        errors = []
        result_lock = threading.Lock()
        writers_done = threading.Event()
        # 12 writers + 2 observers start together; no sleeps.
        barrier = threading.Barrier(14, timeout=60)

        def record(role, value):
            with result_lock:
                results[role] = value

        def fail(role, exc):
            with result_lock:
                errors.append((role, type(exc).__name__, str(exc)))

        def writer(role, operation):
            try:
                barrier.wait(timeout=60)
                value = operation()
                if value is not None:
                    record(role, value)
            except BaseException as exc:  # noqa: BLE001 - surface in main
                fail(role, exc)

        def watcher_worker(tenant, tags, role, other_tenant):
            created = []
            for index, tag in enumerate(tags):
                signal = self._ingest_notice(
                    tenant, tag, BASE + timedelta(minutes=index))
                signal_id = signal['signal_id']
                created.append(signal_id)
                self.assertIsNotNone(self.watcher.get_signal(
                    tenant, signal_id))
                self.assertIsNone(self.watcher.get_signal(
                    other_tenant, signal_id))
                self.assertNotIn(tag, json.dumps(
                    self.watcher.list_signals(other_tenant, limit=200),
                    sort_keys=True))
            return created

        def access_worker(tenant, tag, other_tenant):
            rule = self._create_rule(
                tenant, tag + '-RULE', BASE + timedelta(minutes=1))
            self.assertIsNotNone(self.access.get_rule(
                tenant, rule['rule_id']))
            self.assertIsNone(self.access.get_rule(
                other_tenant, rule['rule_id']))
            other_rules = json.dumps(
                self.access.list_rules(other_tenant, limit=200),
                sort_keys=True)
            self.assertNotIn(tag + '-RULE', other_rules)
            return {'rule_id': rule['rule_id']}

        def decision_worker(tenant, tag, other_tenant):
            first = self._propose_decision(
                tenant, tag + '-D1', BASE + timedelta(minutes=1))
            self.assertIsNotNone(self.decisions.get_decision(
                tenant, first['decision_id']))
            self.assertIsNone(self.decisions.get_decision(
                other_tenant, first['decision_id']))
            other_items = json.dumps(
                self.decisions.list_decisions(
                    other_tenant, limit=200), sort_keys=True)
            self.assertNotIn(tag + '-D1', other_items)
            return [first['decision_id']]

        def predictor_worker(tenant, tag, other_tenant):
            event1 = self._create_event(
                tenant, tag, 2.0, BASE - timedelta(days=1))
            self.assertIsNotNone(self.predictor.get_historical_event(
                tenant, event1['event_id']))
            self.assertIsNone(self.predictor.get_historical_event(
                other_tenant, event1['event_id']))
            other_events = json.dumps(
                self.predictor.list_historical_events(
                    other_tenant, limit=200), sort_keys=True)
            self.assertNotIn(tag + '-CORRIDOR', other_events)
            return {'event_ids': [event1['event_id']]}

        def chaser_worker(tenant, tag, other_tenant, suffix):
            chase = self._create_chase(
                tenant, tag, BASE + timedelta(minutes=1),
                supplier_suffix=suffix)
            self.assertIsNotNone(self.chaser.get_chase(
                tenant, chase['chase_id']))
            self.assertIsNone(self.chaser.get_chase(
                other_tenant, chase['chase_id']))
            other_chases = json.dumps(
                self.chaser.list_chases(other_tenant, limit=200),
                sort_keys=True)
            self.assertNotIn(tag + '-DOCKET', other_chases)
            return {'chase_id': chase['chase_id']}

        def duplicate_watcher(tenant, tag):
            signal = self._ingest_notice(
                tenant, tag, BASE + timedelta(minutes=3))
            return signal['signal_id']

        def observer(tenant):
            successes = 0
            fixed_errors = 0
            attempts = 0
            foreign = MARKER_B if tenant == TENANT_A else MARKER_A
            for index in range(4):
                attempts += 1
                try:
                    summary = self.facade.tenant_summary(tenant)
                    self._summary_invariants(summary, tenant)
                    agent_name = facade.AGENT_ORDER[index % 5]
                    section = self.facade.summarize_agent(tenant, agent_name)
                    self.assertEqual(section['agent'], agent_name)
                    self.assertEqual(section['status'], 'ok')
                    self.assertTrue(section['read_only'])
                    section_text = json.dumps(section, sort_keys=True)
                    self.assertNotIn(foreign, section_text)
                    self.assertNotIn('Traceback', section_text)
                    self.assertNotIn('sqlite3', section_text)
                    successes += 1
                except facade.AgentFacadeStorageError as exc:
                    self.assertEqual(exc.status, 503)
                    self.assertEqual(
                        str(exc), 'Agent facade storage unavailable')
                    fixed_errors += 1
                if writers_done.is_set() and index >= 1:
                    break
            return {
                'attempts': attempts,
                'successes': successes,
                'fixed_errors': fixed_errors,
            }

        specs = [
            ('watcher_a', lambda: watcher_worker(
                TENANT_A, (TAG_A + '-W1',), 'watcher_a', TENANT_B)),
            ('watcher_b', lambda: watcher_worker(
                TENANT_B, (TAG_B + '-W1',), 'watcher_b', TENANT_A)),
            ('watcher_dup_1', lambda: duplicate_watcher(
                TENANT_A, TAG_A + '-DUP')),
            ('watcher_dup_2', lambda: duplicate_watcher(
                TENANT_A, TAG_A + '-DUP')),
            ('access_a', lambda: access_worker(
                TENANT_A, TAG_A + '-ACC', TENANT_B)),
            ('access_b', lambda: access_worker(
                TENANT_B, TAG_B + '-ACC', TENANT_A)),
            ('decision_a', lambda: decision_worker(
                TENANT_A, TAG_A + '-DEC', TENANT_B)),
            ('decision_b', lambda: decision_worker(
                TENANT_B, TAG_B + '-DEC', TENANT_A)),
            ('predictor_a', lambda: predictor_worker(
                TENANT_A, TAG_A + '-PRED', TENANT_B)),
            ('predictor_b', lambda: predictor_worker(
                TENANT_B, TAG_B + '-PRED', TENANT_A)),
            ('chaser_a', lambda: chaser_worker(
                TENANT_A, TAG_A + '-CHASE', TENANT_B, 'a')),
            ('chaser_b', lambda: chaser_worker(
                TENANT_B, TAG_B + '-CHASE', TENANT_A, 'b')),
        ]
        for role, operation in specs:
            thread = threading.Thread(
                target=writer, args=(role, operation), daemon=True)
            thread.start()
            writer_threads.append((role, thread))

        observer_threads = []
        for role, tenant in (('observer_a', TENANT_A),
                             ('observer_b', TENANT_B)):
            def run_observer(role=role, tenant=tenant):
                try:
                    barrier.wait(timeout=60)
                    record(role, observer(tenant))
                except BaseException as exc:  # noqa: BLE001
                    fail(role, exc)
            thread = threading.Thread(target=run_observer, daemon=True)
            thread.start()
            observer_threads.append((role, thread))

        for role, thread in writer_threads:
            thread.join(timeout=120)
            self.assertFalse(thread.is_alive(), f'writer {role} hung')
        writers_done.set()
        for role, thread in observer_threads:
            thread.join(timeout=120)
            self.assertFalse(thread.is_alive(), f'observer {role} hung')

        self.assertEqual(errors, [])
        observer_a = results['observer_a']
        observer_b = results['observer_b']
        self.assertGreaterEqual(observer_a['successes'], 1)
        self.assertGreaterEqual(observer_b['successes'], 1)
        self.assertGreater(observer_a['attempts'], 0)
        self.assertGreater(observer_b['attempts'], 0)
        for obs in (observer_a, observer_b):
            self.assertEqual(
                obs['successes'] + obs['fixed_errors'], obs['attempts'])

        # Exact durable counts after load; no lost/duplicated records.
        signals_a = self.watcher.list_signals(TENANT_A, limit=200)
        signals_b = self.watcher.list_signals(TENANT_B, limit=200)
        self.assertEqual(len(signals_a), 2)
        self.assertEqual(len(signals_b), 1)
        dup_ids = [results['watcher_dup_1'], results['watcher_dup_2']]
        self.assertEqual(dup_ids[0], dup_ids[1])
        self.assertIn(dup_ids[0], {row['signal_id'] for row in signals_a})
        self.assertEqual(len({row['signal_id'] for row in signals_a}), 2)
        self.assertEqual(len({row['signal_id'] for row in signals_b}), 1)
        self.assertEqual(len(self.watcher.list_events(TENANT_A, limit=200)), 2)
        self.assertEqual(len(self.watcher.list_events(TENANT_B, limit=200)), 1)

        for tenant, tag, other in (
                (TENANT_A, TAG_A, TENANT_B), (TENANT_B, TAG_B, TENANT_A)):
            rules = self.access.list_rules(tenant, limit=200)
            self.assertEqual(rules['count'], 1)
            self.assertEqual(len(rules['items']), 1)
            self.assertEqual(self.access.list_route_readiness(
                tenant, limit=200)['count'], 0)
            self.assertEqual(self.access.list_audit(
                tenant, limit=200)['count'], 1)
            for other_view in (
                self.access.list_rules(other, limit=200),
                self.access.list_route_readiness(other, limit=200),
                self.access.list_audit(other, limit=200),
            ):
                self.assertNotIn(tag, json.dumps(other_view, sort_keys=True))
                self.assertTrue(all(
                    item['tenant_id'] == other
                    for item in other_view['items']))
            self.assertEqual(self.access.list_rules(
                other, limit=200)['count'], 1)
            self.assertEqual(self.access.list_route_readiness(
                other, limit=200)['count'], 0)

        decision_ids_a = results['decision_a']
        decision_ids_b = results['decision_b']
        self.assertEqual(len(set(decision_ids_a)), 1)
        self.assertEqual(len(set(decision_ids_b)), 1)
        self.assertEqual(len(self.decisions.list_decisions(
            TENANT_A, limit=200)['items']), 1)
        self.assertEqual(len(self.decisions.list_decisions(
            TENANT_B, limit=200)['items']), 1)
        self.assertEqual(len(self.decisions.list_events(
            TENANT_A, limit=200)), 1)
        self.assertEqual(len(self.decisions.list_events(
            TENANT_B, limit=200)), 1)
        for tenant, other in ((TENANT_A, TENANT_B),
                              (TENANT_B, TENANT_A)):
            self.assertEqual(self.decisions.list_decisions(
                other, limit=200)['count'], 1)
            self.assertEqual(self.decisions.list_events(
                other, limit=200)[0]['tenant_id'], other)
        self.assertIsNone(self.decisions.get_decision(
            TENANT_B, decision_ids_a[0]))
        self.assertIsNone(self.decisions.get_decision(
            TENANT_A, decision_ids_b[0]))

        predictor_a = results['predictor_a']
        predictor_b = results['predictor_b']
        self.assertEqual(len(predictor_a['event_ids']), 1)
        self.assertEqual(len(predictor_b['event_ids']), 1)
        self.assertEqual(self.predictor.list_historical_events(
            TENANT_A, limit=200)['count'], 1)
        self.assertEqual(self.predictor.list_historical_events(
            TENANT_B, limit=200)['count'], 1)
        self.assertEqual(self.predictor.list_predictions(
            TENANT_A, limit=200)['count'], 0)
        self.assertEqual(self.predictor.list_predictions(
            TENANT_B, limit=200)['count'], 0)
        self.assertEqual(
            self.predictor.estimate_duration_for_tenant(
                TENANT_A)['sample_count'], 1)
        self.assertEqual(
            self.predictor.estimate_duration_for_tenant(
                TENANT_B)['sample_count'], 1)
        self.assertEqual(
            self.predictor.run_calibration(TENANT_A)['predictions_considered'], 0)
        self.assertEqual(
            self.predictor.run_calibration(TENANT_A)['outcomes_matched'], 0)
        self.assertIsNone(self.predictor.get_historical_event(
            TENANT_B, predictor_a['event_ids'][0]))

        chase_a = results['chaser_a']
        chase_b = results['chaser_b']
        self.assertEqual(self.chaser.list_chases(TENANT_A)['count'], 1)
        self.assertEqual(self.chaser.list_chases(TENANT_B)['count'], 1)
        self.assertEqual(
            self.chaser.list_chases(TENANT_A)['items'][0]['chase_id'],
            chase_a['chase_id'])
        self.assertEqual(
            self.chaser.list_chases(TENANT_B)['items'][0]['chase_id'],
            chase_b['chase_id'])
        self.assertEqual(self.chaser.list_drafts(TENANT_A)['count'], 0)
        self.assertEqual(self.chaser.list_drafts(TENANT_B)['count'], 0)
        self.assertEqual(self.chaser.list_events(TENANT_A)['count'], 1)
        self.assertEqual(self.chaser.list_events(TENANT_B)['count'], 1)
        self.assertIsNone(self.chaser.get_chase(
            TENANT_B, chase_a['chase_id']))

        # Final facade summaries match direct counts and stay isolated.
        summary_a = self.facade.tenant_summary(TENANT_A)
        summary_b = self.facade.tenant_summary(TENANT_B)
        self._summary_invariants(summary_a, TENANT_A)
        self._summary_invariants(summary_b, TENANT_B)
        self.assertEqual(summary_a['aggregate']['total_tracked_records'], 6)
        self.assertEqual(summary_b['aggregate']['total_tracked_records'], 5)
        self.assertEqual(summary_a['agents']['signal_watcher']['counts'][
            'signals_total'], 2)
        self.assertEqual(summary_b['agents']['signal_watcher']['counts'][
            'signals_total'], 1)
        for summary in (summary_a, summary_b):
            self.assertEqual(summary['agents']['access_agent']['counts'], {
                'rules_total': 1,
                'route_readiness_snapshots': 0,
                'operating_condition_snapshots': 0,
                'clearances_total': 0,
                'permit_pack_drafts': 0,
                'audit_events': 1,
            })
            dec_counts = summary['agents']['decision_briefs']['counts']
            self.assertEqual(dec_counts['decisions_total'], 1)
            self.assertEqual(dec_counts['by_status'], {
                'proposed': 1, 'approved': 0, 'rejected': 0, 'executed': 0})
            self.assertEqual(dec_counts['audit_events'], 1)
            clo_counts = summary['agents']['closure_predictor']['counts']
            self.assertEqual(clo_counts['historical_events'], 1)
            self.assertEqual(clo_counts['predictions_total'], 0)
            self.assertEqual(clo_counts['outcomes_matched'], 0)
            self.assertEqual(clo_counts['predictions_considered'], 0)
            self.assertEqual(clo_counts['audit_events'], 1)
            ch_counts = summary['agents']['supplier_chaser']['counts']
            self.assertEqual(ch_counts['chases_total'], 1)
            self.assertEqual(ch_counts['by_status']['open'], 1)
            self.assertEqual(ch_counts['drafts_total'], 0)
            self.assertEqual(ch_counts['drafts_by_status'], {
                'pending_approval': 0, 'approved': 0, 'rejected': 0})
            self.assertEqual(ch_counts['responses_total'], 0)
            self.assertEqual(ch_counts['audit_events'], 1)
        # Every facade count equals its direct own-tenant source count.
        self.assertEqual(
            summary_a['agents']['signal_watcher']['counts']['audit_events'],
            len(self.watcher.list_events(TENANT_A, limit=200)))
        self.assertEqual(
            summary_b['agents']['decision_briefs']['counts'][
                'decisions_total'],
            len(self.decisions.list_decisions(TENANT_B, limit=200)['items']))
        self.assertEqual(
            summary_a['agents']['supplier_chaser']['counts']['chases_total'],
            self.chaser.list_chases(TENANT_A)['count'])
        self.assertEqual(
            summary_b['agents']['closure_predictor']['counts'][
                'historical_events'],
            self.predictor.list_historical_events(
                TENANT_B, limit=200)['count'])
        # Raw synthetic labels never leak cross-tenant in final summaries.
        for summary, foreign in ((summary_a, MARKER_B),
                                 (summary_b, MARKER_A)):
            text = json.dumps(summary, sort_keys=True)
            self.assertNotIn(foreign, text)

    # ------------------------------------------------------------------
    # Test 2: contention errors fail closed, fixed/secret-free, no residue
    # ------------------------------------------------------------------
    def test_domain_contention_lock_fail_closed_and_idempotent_recovery(self):
        # Domain race 1: two threads approve the same proposed decision.
        decision = self._propose_decision(
            TENANT_A, TAG_A + '-RACE', BASE)
        decision_id = decision['decision_id']
        barrier = threading.Barrier(2, timeout=30)
        results = []
        errors = []
        result_lock = threading.Lock()

        def approve_thread(actor):
            try:
                barrier.wait(timeout=30)
                record = self.decisions.approve_decision(
                    TENANT_A, decision_id, actor=actor,
                    at=BASE + timedelta(hours=1))
                with result_lock:
                    results.append(record)
            except BaseException as exc:  # noqa: BLE001
                with result_lock:
                    errors.append(exc)

        threads = [
            threading.Thread(target=approve_thread, args=(f'approver-{i}',))
            for i in range(2)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        self.assertTrue(all(not thread.is_alive() for thread in threads))
        self.assertEqual(len(results), 1)
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], decisions.DecisionBriefsStateError)
        self.assertEqual(errors[0].status, 409)
        self.assertEqual(str(errors[0]), 'Invalid decision status transition')
        self.assertEqual(results[0]['status'], 'approved')
        self.assertEqual(
            [event['action'] for event in self.decisions.list_events(
                TENANT_A, decision_id=decision_id)],
            ['decision_proposed', 'decision_approved'])
        self.assertEqual(self.decisions.list_decisions(
            TENANT_A, limit=200)['count'], 1)
        self.assertEqual(
            self.decisions.get_decision(TENANT_A, decision_id)['status'],
            'approved')

        # Domain race 2: two threads record the same idempotency-key response.
        chase = self._create_chase(
            TENANT_A, TAG_A + '-RACE', BASE, supplier_suffix='c')
        chase_id = chase['chase_id']
        barrier = threading.Barrier(2, timeout=30)
        results = []
        errors = []

        def response_thread():
            try:
                barrier.wait(timeout=30)
                response = self.chaser.record_response(
                    TENANT_A, chase_id, response_status='docket_provided',
                    note='A513 synthetic idempotent response note',
                    actor='synthetic-load', at=BASE + timedelta(hours=2),
                    idempotency_key='a513-race-idempotency-key')
                with result_lock:
                    results.append(response)
            except BaseException as exc:  # noqa: BLE001
                with result_lock:
                    errors.append(exc)

        threads = [
            threading.Thread(target=response_thread) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        self.assertTrue(all(not thread.is_alive() for thread in threads))
        self.assertEqual(errors, [])
        self.assertEqual(len(results), 2)
        self.assertEqual(
            sorted(item['changed'] for item in results), [False, True])
        self.assertEqual(
            results[0]['response']['response_id'],
            results[1]['response']['response_id'])
        response_ids = {
            item['response']['response_id'] for item in results}
        self.assertEqual(len(response_ids), 1)
        responses_a = self.chaser.list_responses(TENANT_A)
        self.assertEqual(responses_a['count'], 1)
        self.assertEqual(
            responses_a['items'][0]['response_id'], next(iter(response_ids)))
        chase_events = self.chaser.list_events(TENANT_A, chase_id=chase_id)
        self.assertEqual(chase_events['count'], 2)
        self.assertEqual(
            [event['action'] for event in chase_events['items']],
            ['chase_created', 'response_recorded'])
        self.assertEqual(
            self.chaser.get_chase(TENANT_A, chase_id)['status'], 'responded')

        # Reusing the same idempotency key for different content fails closed.
        with self.assertRaises(chaser.SupplierChaserConflictError) as caught:
            self.chaser.record_response(
                TENANT_A, chase_id, response_status='docket_provided',
                note='A513 different response note',
                actor='synthetic-load', at=BASE + timedelta(hours=3),
                idempotency_key='a513-race-idempotency-key')
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(
            str(caught.exception),
            'Idempotency key already used for a different response')
        self.assertEqual(
            self.chaser.list_responses(TENANT_A)['count'], 1)
        self.assertEqual(
            self.chaser.list_events(
                TENANT_A, chase_id=chase_id)['count'], 2)

        # Exclusive SQLite lock: all five stores + facade fail closed fixed.
        before_snapshot = database_snapshot(self.path)
        before_hash = file_sha256(self.path)
        lock_db = sqlite3.connect(str(self.path), timeout=5)
        lock_db.execute('BEGIN EXCLUSIVE')
        try:
            failures = []
            failure_lock = threading.Lock()
            barrier = threading.Barrier(6, timeout=60)

            def run_locked(role, call):
                try:
                    barrier.wait(timeout=30)
                    call()
                    with failure_lock:
                        failures.append((role, 'NO_ERROR', ''))
                except BaseException as exc:  # noqa: BLE001
                    with failure_lock:
                        failures.append(
                            (role, type(exc), exc, str(exc)))

            locked_calls = [
                ('watcher', lambda: self._ingest_notice(
                    TENANT_A, TAG_A + '-LOCK', BASE + timedelta(minutes=5))),
                ('access', lambda: self._create_rule(
                    TENANT_A, TAG_A + '-LOCK', BASE + timedelta(minutes=5))),
                ('decision', lambda: self._propose_decision(
                    TENANT_A, TAG_A + '-LOCK', BASE + timedelta(minutes=5))),
                ('predictor', lambda: self._create_event(
                    TENANT_A, TAG_A + '-LOCK', 2.0,
                    BASE + timedelta(minutes=5))),
                ('chaser', lambda: self._create_chase(
                    TENANT_A, TAG_A + '-LOCK', BASE + timedelta(minutes=5),
                    supplier_suffix='c')),
                ('facade', lambda: self.facade.tenant_summary(TENANT_A)),
            ]
            threads = []
            for role, call in locked_calls:
                thread = threading.Thread(
                    target=run_locked, args=(role, call), daemon=True)
                thread.start()
                threads.append((role, thread))
            for role, thread in threads:
                thread.join(timeout=60)
                self.assertFalse(thread.is_alive(), f'{role} hung on lock')
            self.assertEqual(len(failures), 6)
        finally:
            lock_db.rollback()
            lock_db.close()

        expected = {
            'watcher': (
                signals.SignalStorageError, 503,
                'signal_storage_unavailable',
                'Signal watcher storage unavailable'),
            'access': (
                access.AccessAgentStorageError, 503,
                'access_agent_storage_unavailable',
                'Access agent storage unavailable'),
            'decision': (
                decisions.DecisionBriefsStorageError, 503,
                'decision_briefs_storage_unavailable',
                'Decision briefs registry storage unavailable'),
            'predictor': (
                closure.ClosurePredictorStorageError, 503,
                'closure_predictor_storage_unavailable',
                'Closure predictor storage unavailable'),
            'chaser': (
                chaser.SupplierChaserStorageError, 503,
                'supplier_chaser_storage_unavailable',
                'Supplier chaser storage unavailable'),
            'facade': (
                facade.AgentFacadeStorageError, 503,
                'agent_facade_storage_unavailable',
                'Agent facade storage unavailable'),
        }
        seen_roles = set()
        for item in failures:
            if len(item) == 3:
                self.assertEqual(item[1], 'NO_ERROR',
                                 f'{item[0]} unexpectedly succeeded under lock')
                continue
            role, exc_type, exc, message = item
            seen_roles.add(role)
            expected_type, status, code, fixed_message = expected[role]
            self.assertIsInstance(exc, expected_type, role)
            self.assertEqual(exc.status, status, role)
            self.assertEqual(exc.code, code, role)
            self.assertEqual(message, fixed_message, role)
            self.assertNotIn(str(self.path), message)
            self.assertNotIn(str(self.data_dir), message)
            self.assertNotIn(TENANT_A, message)
            self.assertNotIn(TENANT_B, message)
            self.assertNotIn(TAG_A, message)
            self.assertNotIn(TAG_B, message)
            for forbidden in (
                    'sqlite', 'locked', 'OperationalError', 'Traceback',
                    'File "', 'database is locked'):
                self.assertNotIn(forbidden, message.lower() if forbidden ==
                                 'sqlite' else message)
        self.assertEqual(seen_roles, set(expected))
        # No partial writes/events/audit residue from the fixed failures.
        self.assertEqual(database_snapshot(self.path), before_snapshot)
        self.assertEqual(file_sha256(self.path), before_hash)

        # Storage recovers after lock release; state remains consistent.
        recovered = self.facade.tenant_summary(TENANT_A)
        self._summary_invariants(recovered, TENANT_A)
        self.assertEqual(recovered['aggregate']['total_tracked_records'], 3)
        self.assertEqual(recovered['agents']['supplier_chaser']['counts'][
            'chases_total'], 1)
        self.assertEqual(recovered['agents']['supplier_chaser']['counts'][
            'responses_total'], 1)
        self.assertEqual(recovered['agents']['decision_briefs']['counts'][
            'by_status']['approved'], 1)
        new_rule = self._create_rule(
            TENANT_A, TAG_A + '-RECOVERED', BASE + timedelta(minutes=10))
        after_rule = self.facade.tenant_summary(TENANT_A)
        self.assertEqual(after_rule['agents']['access_agent']['counts'][
            'rules_total'], 1)
        self.assertIsNotNone(self.access.get_rule(
            TENANT_A, new_rule['rule_id']))
        # Tenant B remains empty and untouched.
        summary_b = self.facade.tenant_summary(TENANT_B)
        self._summary_invariants(summary_b, TENANT_B)
        self.assertEqual(summary_b['aggregate']['total_tracked_records'], 0)
        self.assertEqual(summary_b['aggregate']['total_audit_events'], 0)
        self.assertFalse(summary_b['aggregate']['has_any_data'])
        self.assertEqual(self.watcher.list_signals(TENANT_B), [])
        self.assertEqual(self.access.list_rules(TENANT_B)['items'], [])
        self.assertEqual(self.decisions.list_decisions(TENANT_B)['count'], 0)
        self.assertEqual(self.predictor.list_historical_events(TENANT_B)['items'], [])
        self.assertEqual(self.chaser.list_chases(TENANT_B)['items'], [])


if __name__ == '__main__':
    unittest.main()
