"""A527 pilot-gate integration proof: agent health + central tenant audit mirror.

Synthetic private SQLite fixtures and injected clocks only; no real customers,
contacts, secrets, network, provider, LLM, email or deployment calls.
**NOT YET READY FOR PILOTS** retained.

Audit first (read-only):
- ``corridor_lifeline/pilot_agent_health.py`` (A520) exposes read-only
  ``PilotAgentHealthAggregator(path, now=...)`` with ``tenant_health`` /
  ``agent_health`` over the five tenant agent event tables plus a shared-ledger
  runtime gap (always degraded ``runtime_state_not_tenant_scoped`` when runtime
  tables exist; never selects runtime rows). It opens SQLite read-only
  (``mode=ro`` + ``PRAGMA query_only=ON``), selects only own-tenant counts, and
  returns fixed secret-free errors.
- ``corridor_lifeline/pilot_tenant_audit_mirror.py`` (A521) exposes
  ``PilotTenantAuditMirror(path, now=...)`` with ``ingest_event`` /
  ``append_event`` / ``list_events`` / ``count_entries`` / ``verify_chain`` /
  ``latest_hash`` over one private table (``pilot_tenant_audit_mirror``) with
  per-tenant SHA-256 hash chain, append-only triggers, tenant-scoped sequence
  and redaction. Public agent event shapes from watcher/access/decision/
  predictor/chaser are accepted by ``ingest_event``.
- Existing A520/A521 unit tests cover standalone statuses, store faults, chain
  tampering, validation and pagination. This gate proves their per-tenant
  agreement when all five agent stores' public events are mirrored, cross-
  tenant isolation, secret/PII non-echo/redaction and deterministic repeat
  reads without editing either module. Tests-only; no production, server,
  OpenAPI, CLI, frontend/UI or sibling files edited.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from corridor_lifeline import pilot_access_agent as access
from corridor_lifeline import pilot_agent_health as health
from corridor_lifeline import pilot_closure_predictor as predictor
from corridor_lifeline import pilot_decision_briefs as briefs
from corridor_lifeline import pilot_signal_watcher as watcher
from corridor_lifeline import pilot_supplier_chaser as chaser
from corridor_lifeline import pilot_tenant_audit_mirror as mirror
from corridor_lifeline.pilot_agent_runtime import PilotAgentRuntime, RunBudget

T0 = datetime(2026, 12, 23, 2, 0, tzinfo=timezone.utc)
T1 = datetime(2026, 12, 23, 2, 30, tzinfo=timezone.utc)
TENANT_A = 'ten_a527_alpha'
TENANT_B = 'ten_a527_bravo'
TENANT_C = 'ten_a527_empty'
SECRET_MARKER = 'SYNTHETIC-A527-SECRET-MARKER-9c2'
SECRET_TEXT = 'token=' + SECRET_MARKER
EMAIL = 'sentinel.a527.person@example.invalid'
PHONE = '+61 400 527 527'
FREE_TEXT = 'SYNTHETIC-A527-FREE-TEXT-MARKER'
URL = 'https://example.invalid/a527-private'
SENTINELS = (SECRET_MARKER, SECRET_TEXT, EMAIL, PHONE, FREE_TEXT, URL)

AGENT_MODULE_MAP = (
    ('signal_watcher', 'pilot_signal_watcher'),
    ('access_agent', 'pilot_access_agent'),
    ('decision_briefs', 'pilot_decision_briefs'),
    ('closure_predictor', 'pilot_closure_predictor'),
    ('supplier_chaser', 'pilot_supplier_chaser'),
)


class FakeClock:
    def __init__(self, value):
        self.value = value

    def __call__(self):
        return self.value


class DeterministicIds:
    def __init__(self):
        self._counts = {}

    def __call__(self, prefix):
        count = self._counts.get(prefix, 0) + 1
        self._counts[prefix] = count
        return prefix + format(count, '024x')


def mrwa_payload(source_id, road):
    return {
        'id': source_id,
        'road': road,
        'location': 'Synthetic locality near Example',
        'incident_type': 'Road closure',
        'closure_type': 'Closed in both directions',
        'status': 'Active',
        'traffic_impact': 'Heavy',
        'updated_at': '23/12/2026 08:30:00',
        'detail': 'Synthetic fixture only; not a real road closure.',
    }


def brief_inputs(prefix):
    measured = T0 - timedelta(hours=2)
    return {
        'signal': {
            'code': 'low_fuel_reserve',
            'label': prefix + ' synthetic reserve signal',
            'site_id': prefix + '-site-001',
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
        'moves': [{
            'code': 'bring_forward',
            'label': prefix + ' bring delivery forward',
            'modelled_cost': 420.5,
            'modelled_lead_time_hours': 3.0,
            'modelled_hours_gained': 6.5,
            'cost_unit_label': 'synthetic_aud',
        }],
    }


def chase_args(prefix):
    return {
        'supplier_id': 'sup_' + ('a' if prefix == 'a' else 'b') * 24,
        'supplier_label': 'Synthetic Supplier ' + prefix.upper(),
        'docket_reference': 'SYN-A527-DOCKET-' + prefix.upper(),
        'subject_label': 'Synthetic Load A527-' + prefix.upper(),
        'chase_due_at': T0 + timedelta(hours=2),
        'escalation_due_at': T0 + timedelta(hours=6),
        'eta_at': T0 + timedelta(hours=10),
        'actor': 'synthetic-planner-' + prefix,
    }


def db_snapshot(path):
    conn = sqlite3.connect(str(path))
    try:
        tables = [row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        snapshot = {}
        for table in tables:
            rows = conn.execute(f'SELECT * FROM "{table}" ORDER BY rowid').fetchall()
            snapshot[table] = [tuple(row) for row in rows]
        return snapshot
    finally:
        conn.close()


def file_sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def collect_events(target, module, call, tenants):
    for tenant in tenants:
        result = call(tenant)
        items = result if isinstance(result, list) else result['items']
        for item in items:
            copied = dict(item)
            if copied.get('tenant_id') != tenant:
                raise AssertionError('Event tenant scope mismatch in fixture')
            target[tenant].setdefault(module, []).append(copied)


def seed_shared_store(pilot_path):
    """Seed all five agent modules for A/B and a synthetic shared runtime run."""
    tenants = (TENANT_A, TENANT_B, TENANT_C)
    events = {tenant: {} for tenant in tenants}
    pilot_path = str(pilot_path)

    reg = watcher.PilotSignalWatcherRegistry(
        pilot_path, now=lambda: T0.timestamp(), id_generator=DeterministicIds())
    try:
        reg.ingest_deterministic(
            TENANT_A, 'main_roads_wa_closure',
            mrwa_payload('MRWA-A527-A', 'Synthetic Corridor A527-A'),
            source_label='Synthetic A source',
            licence_label='Synthetic licence A', actor='synthetic-a527-a', at=T0)
        reg.ingest_deterministic(
            TENANT_B, 'main_roads_wa_closure',
            mrwa_payload('MRWA-A527-B', 'Synthetic Corridor A527-B'),
            source_label='Synthetic B source',
            licence_label='Synthetic licence B', actor='synthetic-a527-b', at=T0)
        signal_b = reg.list_signals(TENANT_B)[0]
        reg.cancel_signal(
            TENANT_B, signal_b['signal_id'], actor='synthetic-a527-b',
            at=T0 + timedelta(minutes=1))
        collect_events(events, 'pilot_signal_watcher', reg.list_events, tenants)
    finally:
        reg.close()

    agent = access.PilotAccessAgent(
        pilot_path, now=FakeClock(T0), id_generator=DeterministicIds())
    try:
        agent.create_rule(
            TENANT_A, rule_label='Synthetic A527 rule A',
            vehicle_combination='Synthetic A527 combination A',
            route_label='Synthetic A527 route A', effect='allow',
            conditions={'escort_required': False})
        agent.record_route_readiness(
            TENANT_A, site_label='Synthetic A527 site A',
            corridor_label='Synthetic A527 corridor A',
            route_label='Synthetic A527 route A', route_role='alternate',
            status='ready')
        agent.record_operating_conditions(
            TENANT_A, '2026-12-21', {'escort_required': False})
        agent.create_rule(
            TENANT_B, rule_label='Synthetic A527 rule B',
            vehicle_combination='Synthetic A527 combination B',
            route_label='Synthetic A527 route B', effect='allow',
            conditions={})
        collect_events(events, 'pilot_access_agent', agent.list_audit, tenants)
    finally:
        agent.close()

    store = briefs.PilotDecisionBriefsRegistry(
        pilot_path, now=lambda: T0, id_generator=DeterministicIds())
    try:
        for tenant, prefix in ((TENANT_A, 'a'), (TENANT_B, 'b')):
            rec = store.propose_decision(
                tenant, actor='synthetic-a527-' + prefix, at=T0,
                **brief_inputs(prefix))
            decision_id = rec['decision_id']
            store.approve_decision(
                tenant, decision_id, actor='synthetic-approver-' + prefix,
                at=T0 + timedelta(hours=1))
            store.execute_decision(
                tenant, decision_id, actor='synthetic-executor-' + prefix,
                at=T0 + timedelta(hours=2))
            if tenant == TENANT_A:
                store.log_outcome(
                    tenant, decision_id,
                    predicted={'hours_gained': 6.5, 'cost': 420.5},
                    actual={'hours_gained': 8.0, 'cost': 390.0},
                    savings={
                        'modelled': {'amount': 111.5,
                                     'unit_label': 'synthetic_aud'},
                        'measured': {'amount': 99.25,
                                     'unit_label': 'synthetic_aud'},
                    },
                    actor='synthetic-clerk-a', at=T0 + timedelta(hours=3))
        collect_events(events, 'pilot_decision_briefs', store.list_events, tenants)
    finally:
        store.close()

    pred = predictor.PilotClosurePredictorStore(
        pilot_path, now=FakeClock(T0))
    try:
        pred.create_historical_event(
            TENANT_A, corridor_label='Synthetic Corridor A527-A',
            duration_hours=4)
        pred.create_prediction_snapshot(
            TENANT_A, corridor_label='Synthetic Corridor A527-A',
            hours_to_reserve=2, hours_to_empty=10, actor='synthetic-a527-a')
        prediction = pred.list_predictions(TENANT_A)['items'][0]
        pred.record_prediction_outcome(
            TENANT_A, prediction['prediction_id'], actual_breach=True,
            actual_duration_hours=4, actor='synthetic-a527-a')
        pred.create_historical_event(
            TENANT_B, corridor_label='Synthetic Corridor A527-B',
            duration_hours=8)
        collect_events(events, 'pilot_closure_predictor', pred.list_events,
                       tenants)
    finally:
        pred.close()

    chase_store = chaser.PilotSupplierChaserStore(
        pilot_path, now=FakeClock(T0), id_generator=DeterministicIds())
    try:
        chase_store.create_chase(TENANT_A, **chase_args('a'))
        chase_b = chase_store.create_chase(TENANT_B, **chase_args('b'))[
            'chase']
        chase_store.raise_exception(
            TENANT_B, chase_b['chase_id'], exception_code='docket_missing',
            actor='synthetic-a527-b', at=T0 + timedelta(minutes=1))
        collect_events(events, 'pilot_supplier_chaser', chase_store.list_events,
                       tenants)
    finally:
        chase_store.close()

    # Shared runtime ledger rows contain no tenant_id and must remain outside
    # health counts and mirror entries (health reports the documented gap).
    runtime = PilotAgentRuntime(
        audit_path=pilot_path, now=FakeClock(T0),
        id_generator=DeterministicIds())
    try:
        runtime.run(
            'Synthetic shared runtime marker A527 not tenant-attributed',
            context={}, budget=RunBudget(max_tool_calls=0),
            tool_names=['watcher.scan'])
    finally:
        runtime.close()
    return events


class HealthAuditMirrorIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.data_dir = Path(cls.temp.name) / 'pilot-data'
        cls.data_dir.mkdir(parents=True, exist_ok=True)
        cls.db_path = cls.data_dir / 'pilot.sqlite3'
        cls.events = seed_shared_store(cls.db_path)
        cls.pre_mirror_snapshot = db_snapshot(cls.db_path)
        cls.pre_mirror_hash = file_sha256(cls.db_path)

        # Health reads alone must not mutate any bytes/tables.
        probe = health.PilotAgentHealthAggregator(
            str(cls.db_path), now=FakeClock(T1))
        probe.tenant_health(TENANT_A, at=T1)
        probe.tenant_health(TENANT_B, at=T1)
        probe.tenant_health(TENANT_C, at=T1)
        probe.close()
        cls.health_readonly_snapshot_ok = (
            db_snapshot(cls.db_path) == cls.pre_mirror_snapshot
            and file_sha256(cls.db_path) == cls.pre_mirror_hash)

        # Mirror every public event from the five tenant agent modules.
        cls.mirror = mirror.PilotTenantAuditMirror(
            str(cls.db_path), now=FakeClock(T1.timestamp()))
        for tenant in (TENANT_A, TENANT_B):
            for module_name in (
                    'pilot_signal_watcher', 'pilot_access_agent',
                    'pilot_decision_briefs', 'pilot_closure_predictor',
                    'pilot_supplier_chaser'):
                for event in cls.events[tenant].get(module_name, []):
                    cls.mirror.ingest_event(
                        tenant, event, source_module=module_name)
        cls.after_ingest_snapshot = db_snapshot(cls.db_path)
        cls.after_ingest_hash = file_sha256(cls.db_path)

    @classmethod
    def tearDownClass(cls):
        cls.mirror.close()
        cls.temp.cleanup()

    def open_health(self):
        agg = health.PilotAgentHealthAggregator(
            str(self.db_path), now=FakeClock(T1))
        self.addCleanup(agg.close)
        return agg

    def test_health_and_central_mirror_agree_per_tenant_and_repeat_reads(self):
        self.assertTrue(self.health_readonly_snapshot_ok)
        # Mirror ingestion adds only its own table, never agent state rows.
        pre_without_mirror = {k: v for k, v in self.pre_mirror_snapshot.items()
                              if k != mirror.MIRROR_TABLE}
        post_without_mirror = {k: v for k, v in self.after_ingest_snapshot.items()
                               if k != mirror.MIRROR_TABLE}
        self.assertEqual(post_without_mirror, pre_without_mirror)
        self.assertIn(mirror.MIRROR_TABLE, self.after_ingest_snapshot)

        agg = self.open_health()
        summaries = {}
        for tenant in (TENANT_A, TENANT_B, TENANT_C):
            first = agg.tenant_health(tenant, at=T1)
            repeat = agg.tenant_health(tenant, at=T1)
            self.assertEqual(first, repeat)
            self.assertEqual(first['format'], health.HEALTH_FORMAT)
            self.assertEqual(first['version'], health.HEALTH_VERSION)
            self.assertEqual(first['tenant_id'], tenant)
            self.assertEqual(first['scope'], 'tenant')
            self.assertIs(first['pilot_ready'], False)
            self.assertIs(first['read_only'], True)
            self.assertEqual(first['external_calls'], 0)
            self.assertIs(first['network_used'], False)
            self.assertIs(first['llm_used'], False)
            self.assertEqual([item['agent'] for item in first['agents']],
                             list(health.AGENT_NAMES))
            by_agent = {item['agent']: item for item in first['agents']}
            summaries[tenant] = first
            total_events = 0
            for health_name, module_name in AGENT_MODULE_MAP:
                component = by_agent[health_name]
                self.assertTrue(component['read_only'])
                self.assertEqual(component['external_calls'], 0)
                self.assertEqual(component['labels'],
                                 ['synthetic_only', 'modelled'])
                expected_events = len(
                    self.events[tenant].get(module_name, []))
                health_events = component['counts']['events']
                self.assertEqual(health_events, expected_events)
                total_events += health_events
                listed = self.mirror.list_events(
                    tenant, source_module=module_name, limit=500)
                listed_repeat = self.mirror.list_events(
                    tenant, source_module=module_name, limit=500)
                self.assertEqual(listed, listed_repeat)
                self.assertEqual(listed['total'], health_events)
                self.assertEqual(listed['count'], health_events)
                self.assertTrue(listed['append_only'])
                self.assertTrue(listed['local_hash_chain'])
                self.assertEqual(listed['external_calls'], 0)
                self.assertEqual(
                    [item['tenant_seq'] for item in listed['items']],
                    sorted(item['tenant_seq'] for item in listed['items']))
                for item in listed['items']:
                    self.assertEqual(item['tenant_id'], tenant)
                    self.assertEqual(item['source_module'], module_name)
            self.assertEqual(self.mirror.count_entries(tenant), total_events)
            self.assertEqual(
                self.mirror.list_events(tenant, limit=500)['total'],
                total_events)
            chain = self.mirror.verify_chain(tenant)
            self.assertEqual(chain, self.mirror.verify_chain(tenant))
            self.assertTrue(chain['ok'])
            self.assertIsNone(chain['broken_at'])
            self.assertEqual(chain['checked'], total_events)
            self.assertEqual(self.mirror.latest_hash(tenant),
                             self.mirror.latest_hash(tenant))
            if total_events:
                self.assertIsNotNone(self.mirror.latest_hash(tenant))
            else:
                self.assertIsNone(self.mirror.latest_hash(tenant))
            # Runtime is shared-ledger state: never counted/read per tenant.
            runtime = by_agent['agent_runtime']
            self.assertEqual(runtime['status'], 'degraded')
            self.assertEqual(runtime['reason'],
                             health.REASON_RUNTIME_NOT_TENANT_SCOPED)
            self.assertIs(runtime['tenant_scoped'], False)
            self.assertEqual(runtime['scope'], 'shared')
            self.assertIsNone(runtime['counts'])

        # A healthy five-agent state plus shared runtime gap; B and C degraded.
        self.assertEqual(summaries[TENANT_A]['counts'],
                         {'healthy': 5, 'degraded': 1, 'unavailable': 0})
        self.assertEqual(summaries[TENANT_B]['counts'],
                         {'healthy': 0, 'degraded': 6, 'unavailable': 0})
        self.assertEqual(summaries[TENANT_C]['counts'],
                         {'healthy': 0, 'degraded': 6, 'unavailable': 0})
        self.assertEqual(summaries[TENANT_A]['overall_status'], 'degraded')
        self.assertEqual(summaries[TENANT_B]['overall_status'], 'degraded')
        self.assertEqual(summaries[TENANT_C]['overall_status'], 'degraded')

        # Deterministic across independent aggregator instances/clock reads.
        agg2 = self.open_health()
        for tenant in (TENANT_A, TENANT_B, TENANT_C):
            self.assertEqual(agg2.tenant_health(tenant, at=T1),
                             summaries[tenant])
        self.assertEqual(self.mirror.verify_chain(),
                         self.mirror.verify_chain())
        self.assertTrue(self.mirror.verify_chain()['ok'])

        # Repeated reads leave tables and file bytes unchanged.
        self.assertEqual(db_snapshot(self.db_path),
                         self.after_ingest_snapshot)
        self.assertEqual(file_sha256(self.db_path), self.after_ingest_hash)

    def test_cross_tenant_isolation_health_and_mirror(self):
        agg = self.open_health()
        summary_a = agg.tenant_health(TENANT_A, at=T1)
        summary_b = agg.tenant_health(TENANT_B, at=T1)
        summary_c = agg.tenant_health(TENANT_C, at=T1)
        self.assertNotIn(TENANT_A, json.dumps(summary_b))
        self.assertNotIn(TENANT_B, json.dumps(summary_a))
        self.assertNotIn(TENANT_A, json.dumps(summary_c))
        self.assertNotIn(TENANT_B, json.dumps(summary_c))
        self.assertNotIn('RAW-A527', json.dumps(summary_a))
        self.assertNotIn('RAW-A527', json.dumps(summary_b))
        for component in summary_c['agents']:
            if component['agent'] == 'agent_runtime':
                self.assertEqual(component['reason'],
                                 health.REASON_RUNTIME_NOT_TENANT_SCOPED)
            else:
                self.assertEqual(component['reason'],
                                 health.REASON_NO_TENANT_DATA)
                self.assertEqual(component['counts']['events'], 0)

        rows_a = self.mirror.list_events(TENANT_A, limit=500)['items']
        rows_b = self.mirror.list_events(TENANT_B, limit=500)['items']
        rows_c = self.mirror.list_events(TENANT_C, limit=500)['items']
        self.assertTrue(rows_a)
        self.assertTrue(rows_b)
        self.assertEqual(rows_c, [])
        self.assertEqual(self.mirror.count_entries(TENANT_C), 0)
        ids_a = [row['mirror_id'] for row in rows_a]
        ids_b = [row['mirror_id'] for row in rows_b]
        self.assertTrue(set(ids_a).isdisjoint(set(ids_b)))
        for row in rows_a:
            self.assertEqual(row['tenant_id'], TENANT_A)
            self.assertEqual(
                self.mirror.get_entry(TENANT_B, row['mirror_id']), None)
            self.assertEqual(
                self.mirror.get_entry(TENANT_A, row['mirror_id'])['tenant_id'],
                TENANT_A)
        for row in rows_b:
            self.assertEqual(row['tenant_id'], TENANT_B)
            self.assertEqual(
                self.mirror.get_entry(TENANT_A, row['mirror_id']), None)
            self.assertEqual(
                self.mirror.get_entry(TENANT_B, row['mirror_id'])['tenant_id'],
                TENANT_B)
        self.assertNotIn(TENANT_B, json.dumps(rows_a))
        self.assertNotIn(TENANT_A, json.dumps(rows_b))
        # Source event lookup is always tenant-scoped: A's event id resolves
        # only for A, B's own event resolves only for B, C sees neither.
        a_watcher = next(row for row in rows_a
                         if row['source_module'] == 'pilot_signal_watcher')
        b_watcher = next(row for row in rows_b
                         if row['source_module'] == 'pilot_signal_watcher')
        got_a = self.mirror.get_source_event(
            TENANT_A, a_watcher['source_module'],
            a_watcher['source_event_id'])
        self.assertEqual(got_a, a_watcher)
        self.assertEqual(got_a['tenant_id'], TENANT_A)
        self.assertIsNone(self.mirror.get_source_event(
            TENANT_B, a_watcher['source_module'],
            a_watcher['source_event_id']))
        got_b_own = self.mirror.get_source_event(
            TENANT_B, b_watcher['source_module'],
            b_watcher['source_event_id'])
        self.assertEqual(got_b_own, b_watcher)
        self.assertEqual(got_b_own['tenant_id'], TENANT_B)
        self.assertIsNone(self.mirror.get_source_event(
            TENANT_A, b_watcher['source_module'],
            b_watcher['source_event_id']))
        self.assertNotEqual(a_watcher['content_hash'],
                            b_watcher['content_hash'])
        for row in (a_watcher, b_watcher):
            self.assertIsNone(self.mirror.get_source_event(
                TENANT_C, row['source_module'], row['source_event_id']))
        # Per-tenant chain counts reflect each tenant's own events only.
        chain_a = self.mirror.verify_chain(TENANT_A)
        chain_b = self.mirror.verify_chain(TENANT_B)
        self.assertTrue(chain_a['ok'])
        self.assertTrue(chain_b['ok'])
        self.assertEqual(chain_a['checked'], len(rows_a))
        self.assertEqual(chain_b['checked'], len(rows_b))
        self.assertEqual(chain_a['tenant_id'], TENANT_A)
        self.assertEqual(chain_b['tenant_id'], TENANT_B)
        self.assertEqual(db_snapshot(self.db_path),
                         self.after_ingest_snapshot)

    def test_secret_like_values_never_echoed_and_mirror_detail_redacted(self):
        agg = self.open_health()
        with self.assertRaises(health.AgentHealthSecretError) as ctx:
            agg.tenant_health(SECRET_TEXT)
        self.assertEqual(str(ctx.exception),
                         'tenant_id must not contain secret-like values')
        self.assertNotIn(SECRET_MARKER, str(ctx.exception))
        with self.assertRaises(health.AgentHealthValidationError) as ctx:
            agg.agent_health(TENANT_A, SECRET_TEXT)
        self.assertNotIn(SECRET_MARKER, str(ctx.exception))
        self.assertEqual(str(ctx.exception),
                         'agent_name must be one of: ' + ', '.join(health.AGENT_NAMES))

        # Main mirror rejects secret-like tenant/action without echoing input.
        with self.assertRaises(mirror.AuditMirrorValidationError) as ctx:
            self.mirror.append_event(
                SECRET_TEXT, source_module='pilot_signal_watcher',
                source_event_id='evt-a527-redact-1', action='state_changed',
                actor='synthetic-operator', at=T1)
        self.assertEqual(str(ctx.exception),
                         'tenant_id must not contain secret or personal data')
        self.assertNotIn(SECRET_MARKER, str(ctx.exception))
        with self.assertRaises(mirror.AuditMirrorValidationError) as ctx:
            self.mirror.append_event(
                TENANT_C, source_module='pilot_signal_watcher',
                source_event_id='evt-a527-redact-2', action=SECRET_TEXT,
                actor='synthetic-operator', at=T1)
        self.assertEqual(str(ctx.exception), 'action is invalid')
        self.assertNotIn(SECRET_MARKER, str(ctx.exception))
        self.assertEqual(self.mirror.count_entries(TENANT_C), 0)
        # Rejected operations never mutated the main mirror/agent store.
        self.assertEqual(db_snapshot(self.db_path),
                         self.after_ingest_snapshot)
        self.assertEqual(file_sha256(self.db_path), self.after_ingest_hash)

        # Detail/actor secret/PII/free-text values are redacted before storage.
        with mirror.PilotTenantAuditMirror(
                ':memory:', now=FakeClock(T1.timestamp())) as m2:
            detail = {
                'note': f'{FREE_TEXT} contact {EMAIL} {PHONE}',
                'email': EMAIL,
                'phone': PHONE,
                'password': SECRET_MARKER,
                'token': SECRET_TEXT,
                'url_note': URL,
                'nested': {'body': f'{FREE_TEXT} {EMAIL}',
                           'safe_count': 2},
            }
            row = m2.append_event(
                TENANT_C, source_module='pilot_access_agent',
                source_event_id='evt-a527-redact', action='rule_created',
                actor=SECRET_TEXT, at=T1, detail=detail)
            row_text = json.dumps(row, sort_keys=True)
            for sentinel in SENTINELS:
                self.assertNotIn(sentinel, row_text)
            self.assertEqual(row['actor'], '[REDACTED]')
            self.assertIn('[REDACTED]', json.dumps(row['detail']))
            self.assertEqual(row['detail']['note'], '[REDACTED]')
            self.assertEqual(row['detail']['email'], '[REDACTED]')
            self.assertEqual(row['detail']['nested']['body'], '[REDACTED]')
            self.assertEqual(row['detail']['nested']['safe_count'], 2)
            listing = m2.list_events(TENANT_C)
            self.assertEqual(listing['total'], 1)
            self.assertEqual(listing['items'][0], row)
            list_text = json.dumps(listing, sort_keys=True)
            for sentinel in SENTINELS:
                self.assertNotIn(sentinel, list_text)
            self.assertTrue(m2.verify_chain(TENANT_C)['ok'])
            self.assertEqual(m2.verify_chain(TENANT_C)['checked'], 1)
            self.assertNotIn(SECRET_MARKER,
                             Path(self.db_path).read_bytes().decode(
                                 'latin-1', errors='ignore'))
        for summary in (
                self.open_health().tenant_health(TENANT_A, at=T1),
                self.open_health().tenant_health(TENANT_B, at=T1)):
            text = json.dumps(summary, sort_keys=True)
            for sentinel in SENTINELS:
                self.assertNotIn(sentinel, text)


if __name__ == '__main__':
    unittest.main()
