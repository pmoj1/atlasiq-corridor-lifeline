"""A543 pilot-gate consistency proof: facade + health + audit mirror + operator.

Synthetic private SQLite fixtures only; no real customers, contacts, sites,
secrets, network/provider/LLM/email/deployment calls. **NOT YET READY FOR
PILOTS** retained.

Audit first (read-only; no agent module edits):
- ``pilot_agent_facade.PilotAgentFacade`` (A504) read-only tenant summary over
  the five agent stores: top-level ``read_only=True``, ``synthetic_only=True``,
  ``modelled_and_measured_labels_preserved=True``,
  ``not_yet_ready_for_pilots=True``, ``labels.preserved=True`` and preserved
  modelled/measured/synthetic label collections. It exposes no top-level
  ``pilot_ready`` key; readiness is expressed by ``not_yet_ready_for_pilots``.
- ``pilot_agent_health.PilotAgentHealthAggregator`` (A520) returns
  ``labels=['synthetic_only','modelled','read_only']``, ``pilot_ready=False``
  and per-agent own-tenant event counts; its per-component label list is
  ``['synthetic_only','modelled']`` plus ``read_only=True``. It exposes no
  ``not_yet_ready_for_pilots`` key.
- ``pilot_tenant_audit_mirror.PilotTenantAuditMirror`` (A521) verify/list
  rows carry ``synthetic_only=True``, ``local_hash_chain=True``,
  ``external_calls=0`` and tenant-scoped SHA-256 chain counts; it is a
  write-capable audit mirror, not a summary view, and has no readiness flag.
- ``pilot_operator_summary.PilotOperatorSummaryComposer`` (A525) exposes both
  ``pilot_ready=False`` and ``not_yet_ready_for_pilots=True`` at top level,
  ``labels=['synthetic_only','modelled','read_only']`` on top/sections, nests
  the facade/health envelopes verbatim under agents/health and projects mirror
  verify_chain under audit_integrity.

No view states a contradictory readiness/label/tenant/count value; the keys
above are asserted only where each documented module actually exposes them,
with a recursive check that any ``pilot_ready`` present is False and any
``not_yet_ready_for_pilots`` present is True. Tests-only; 0 production,
server, CLI, OpenAPI, existing-test, frontend/UI or sibling edits.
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
from corridor_lifeline import pilot_agent_facade as facade
from corridor_lifeline import pilot_agent_health as health
from corridor_lifeline import pilot_closure_predictor as predictor
from corridor_lifeline import pilot_decision_briefs as briefs
from corridor_lifeline import pilot_operator_summary as operator
from corridor_lifeline import pilot_signal_watcher as watcher
from corridor_lifeline import pilot_supplier_chaser as chaser
from corridor_lifeline import pilot_tenant_audit_mirror as mirror

T0 = datetime(2026, 12, 23, 2, 0, tzinfo=timezone.utc)
TENANT_A = 'ten_a543_alpha'
TENANT_B = 'ten_a543_bravo'
TENANT_C = 'ten_a543_empty'
SECRET_MARKER = 'SYNTHETIC-A543-SECRET-MARKER'
SECRET_TEXT = 'token=' + SECRET_MARKER
SENTINEL_TABLE = 'consistency_sentinel_a543'
SENTINEL_ROW = 'synthetic-unrelated-sentinel-row'
RAW_MARKERS = (
    'RAW-A543-ALPHA-CORRIDOR', 'RAW-A543-BRAVO-CORRIDOR',
    'RAW-A543-ALPHA-RULE', 'RAW-A543-BRAVO-RULE',
    'RAW-A543-ALPHA-SITE', 'RAW-A543-BRAVO-SITE',
)
AGENT_SOURCES = (
    ('signal_watcher', 'pilot_signal_watcher'),
    ('access_agent', 'pilot_access_agent'),
    ('decision_briefs', 'pilot_decision_briefs'),
    ('closure_predictor', 'pilot_closure_predictor'),
    ('supplier_chaser', 'pilot_supplier_chaser'),
)
OPERATOR_LABELS = ['synthetic_only', 'modelled', 'read_only']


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
            'measured_at': T0 - timedelta(hours=2),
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
        'docket_reference': 'SYN-A543-DOCKET-' + prefix.upper(),
        'subject_label': 'Synthetic Load A543-' + prefix.upper(),
        'chase_due_at': T0 + timedelta(hours=2),
        'escalation_due_at': T0 + timedelta(hours=6),
        'eta_at': T0 + timedelta(hours=10),
        'actor': 'synthetic-planner-' + prefix,
    }


def collect_events(target, module_name, call, tenants):
    for tenant in tenants:
        result = call(tenant)
        items = result if isinstance(result, list) else result['items']
        for item in items:
            copied = dict(item)
            if copied.get('tenant_id') != tenant:
                raise AssertionError('Fixture event tenant mismatch')
            target[tenant].setdefault(module_name, []).append(copied)


def seed_shared_state(pilot_path):
    tenants = (TENANT_A, TENANT_B, TENANT_C)
    events = {tenant: {} for tenant in tenants}
    pilot_path = str(pilot_path)

    reg = watcher.PilotSignalWatcherRegistry(
        pilot_path, now=lambda: T0.timestamp(), id_generator=DeterministicIds())
    try:
        reg.ingest_deterministic(
            TENANT_A, 'main_roads_wa_closure',
            mrwa_payload('MRWA-A543-A', 'RAW-A543-ALPHA-CORRIDOR'),
            source_label='Synthetic A source', licence_label='Synthetic licence A',
            actor='synthetic-a543-a', at=T0)
        reg.ingest_deterministic(
            TENANT_B, 'main_roads_wa_closure',
            mrwa_payload('MRWA-A543-B', 'RAW-A543-BRAVO-CORRIDOR'),
            source_label='Synthetic B source', licence_label='Synthetic licence B',
            actor='synthetic-a543-b', at=T0)
        signal_b = reg.list_signals(TENANT_B)[0]
        reg.cancel_signal(
            TENANT_B, signal_b['signal_id'], actor='synthetic-a543-b',
            at=T0 + timedelta(minutes=1))
        collect_events(events, 'pilot_signal_watcher', reg.list_events, tenants)
    finally:
        reg.close()

    agent = access.PilotAccessAgent(
        pilot_path, now=FakeClock(T0), id_generator=DeterministicIds())
    try:
        agent.create_rule(
            TENANT_A, rule_label='RAW-A543-ALPHA-RULE',
            vehicle_combination='Synthetic A543 combination A',
            route_label='Synthetic A543 route A', effect='allow',
            conditions={'escort_required': False})
        agent.record_route_readiness(
            TENANT_A, site_label='RAW-A543-ALPHA-SITE',
            corridor_label='RAW-A543-ALPHA-CORRIDOR',
            route_label='Synthetic A543 route A', route_role='alternate',
            status='ready')
        agent.record_operating_conditions(
            TENANT_A, '2026-12-21', {'escort_required': False})
        agent.create_rule(
            TENANT_B, rule_label='RAW-A543-BRAVO-RULE',
            vehicle_combination='Synthetic A543 combination B',
            route_label='Synthetic A543 route B', effect='allow',
            conditions={})
        collect_events(events, 'pilot_access_agent', agent.list_audit, tenants)
    finally:
        agent.close()

    store = briefs.PilotDecisionBriefsRegistry(
        pilot_path, now=lambda: T0, id_generator=DeterministicIds())
    try:
        for tenant, prefix in ((TENANT_A, 'a'), (TENANT_B, 'b')):
            rec = store.propose_decision(
                tenant, actor='synthetic-a543-' + prefix, at=T0,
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

    pred = predictor.PilotClosurePredictorStore(pilot_path, now=FakeClock(T0))
    try:
        pred.create_historical_event(
            TENANT_A, corridor_label='RAW-A543-ALPHA-CORRIDOR',
            duration_hours=4)
        pred.create_prediction_snapshot(
            TENANT_A, corridor_label='RAW-A543-ALPHA-CORRIDOR',
            hours_to_reserve=2, hours_to_empty=10, actor='synthetic-a543-a')
        prediction = pred.list_predictions(TENANT_A)['items'][0]
        pred.record_prediction_outcome(
            TENANT_A, prediction['prediction_id'], actual_breach=True,
            actual_duration_hours=4, actor='synthetic-a543-a')
        pred.create_historical_event(
            TENANT_B, corridor_label='RAW-A543-BRAVO-CORRIDOR',
            duration_hours=8)
        collect_events(events, 'pilot_closure_predictor', pred.list_events,
                       tenants)
    finally:
        pred.close()

    chase_store = chaser.PilotSupplierChaserStore(
        pilot_path, now=FakeClock(T0), id_generator=DeterministicIds())
    try:
        chase_store.create_chase(TENANT_A, **chase_args('a'))
        chase_b = chase_store.create_chase(TENANT_B, **chase_args('b'))['chase']
        chase_store.raise_exception(
            TENANT_B, chase_b['chase_id'], exception_code='docket_missing',
            actor='synthetic-a543-b', at=T0 + timedelta(minutes=1))
        collect_events(events, 'pilot_supplier_chaser',
                       chase_store.list_events, tenants)
    finally:
        chase_store.close()

    # Mirror every public event from the five tenant agent stores.
    audit_mirror = mirror.PilotTenantAuditMirror(
        pilot_path, now=FakeClock(T0.timestamp()))
    try:
        for tenant in (TENANT_A, TENANT_B):
            for module_name in (
                    'pilot_signal_watcher', 'pilot_access_agent',
                    'pilot_decision_briefs', 'pilot_closure_predictor',
                    'pilot_supplier_chaser'):
                for event in events[tenant].get(module_name, []):
                    audit_mirror.ingest_event(
                        tenant, event, source_module=module_name)
    finally:
        audit_mirror.close()

    # Minimal runtime tables trigger the documented shared runtime health gap;
    # unrelated sentinel row proves read-only views do not mutate state.
    connection = sqlite3.connect(pilot_path)
    try:
        for table in ('pilot_agent_runs', 'pilot_agent_events',
                      'pilot_agent_approvals'):
            connection.execute(f'CREATE TABLE IF NOT EXISTS {table} (id INTEGER)')
        connection.execute(
            f'CREATE TABLE IF NOT EXISTS {SENTINEL_TABLE} '
            '(key TEXT PRIMARY KEY, value TEXT NOT NULL)')
        connection.execute(
            f'INSERT OR REPLACE INTO {SENTINEL_TABLE} VALUES (?, ?)',
            ('sentinel', SENTINEL_ROW))
        connection.commit()
    finally:
        connection.close()
    return events


def directory_snapshot(directory):
    directory = Path(directory)
    return {
        str(path.relative_to(directory)): hashlib.sha256(
            path.read_bytes()).hexdigest()
        for path in sorted(directory.rglob('*')) if path.is_file()
    }


def database_rows(path):
    uri = Path(path).resolve().as_uri() + '?mode=ro'
    connection = sqlite3.connect(uri, uri=True)
    try:
        tables = [row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        return {
            table: [tuple(row) for row in connection.execute(
                'SELECT * FROM "' + table.replace('"', '""') + '" ORDER BY 1')]
            for table in tables
        }
    finally:
        connection.close()


def readiness_values(node, found=None):
    """Collect every readiness flag actually present in nested output."""
    if found is None:
        found = {'pilot_ready': [], 'not_yet_ready_for_pilots': []}
    if isinstance(node, dict):
        for key, value in node.items():
            if key in found:
                found[key].append(value)
            readiness_values(value, found)
    elif isinstance(node, list):
        for item in node:
            readiness_values(item, found)
    return found


class AgentOperatorConsistencyGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp.name) / 'pilot-data'
        cls.root.mkdir(parents=True, mode=0o700)
        cls.pilot_path = cls.root / 'pilot.sqlite3'
        cls.events = seed_shared_state(cls.pilot_path)
        cls.before_dir = directory_snapshot(cls.root)
        cls.before_rows = database_rows(cls.pilot_path)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def views(self, tenant, at=T0):
        with facade.PilotAgentFacade(
                self.pilot_path, now=FakeClock(T0)) as facade_store:
            facade_summary = facade_store.tenant_summary(
                tenant, principal_tenant=tenant, at=at)
            facade_info = facade_store.facade_info()
        with health.PilotAgentHealthAggregator(
                str(self.pilot_path), now=FakeClock(T0)) as health_store:
            health_summary = health_store.tenant_health(tenant, at=at)
        with mirror.PilotTenantAuditMirror(
                self.pilot_path, now=FakeClock(T0.timestamp())) as mirror_store:
            verified = mirror_store.verify_chain(tenant)
            listed = mirror_store.list_events(tenant, limit=500)
            count = mirror_store.count_entries(tenant)
        composer = operator.PilotOperatorSummaryComposer(
            self.pilot_path, now=FakeClock(T0))
        self.addCleanup(composer.close)
        op = composer.tenant_summary(tenant, principal_tenant=tenant, at=at)
        return {
            'facade': facade_summary, 'facade_info': facade_info,
            'health': health_summary, 'verified': verified, 'listed': listed,
            'mirror_count': count, 'operator': op,
        }

    def test_views_agree_on_readiness_labels_scoping_and_counts(self):
        for tenant in (TENANT_A, TENANT_B, TENANT_C):
            v = self.views(tenant)
            facade_summary = v['facade']
            health_summary = v['health']
            listed = v['listed']
            verified = v['verified']
            op = v['operator']
            self.assertEqual(facade_summary['tenant_id'], tenant)
            self.assertEqual(health_summary['tenant_id'], tenant)
            self.assertEqual(verified['tenant_id'], tenant)
            self.assertEqual(listed['tenant_id'], tenant)
            self.assertEqual(op['tenant_id'], tenant)

            # Readiness flags actually present in each view never contradict:
            # every pilot_ready is False and every not_yet_ready is True.
            combined = {
                'facade': facade_summary, 'facade_info': v['facade_info'],
                'health': health_summary, 'operator': op,
                'verified': verified, 'listed': listed,
            }
            for name, value in combined.items():
                flags = readiness_values(value)
                self.assertTrue(all(flag is False
                                    for flag in flags['pilot_ready']), name)
                self.assertTrue(all(flag is True
                                    for flag in flags['not_yet_ready_for_pilots']),
                                name)
                self.assertNotIn(True, flags['pilot_ready'], name)
                self.assertNotIn(False, flags['not_yet_ready_for_pilots'], name)
            self.assertIs(facade_summary['not_yet_ready_for_pilots'], True)
            self.assertIs(v['facade_info']['not_yet_ready_for_pilots'], True)
            self.assertIs(health_summary['pilot_ready'], False)
            self.assertIs(op['pilot_ready'], False)
            self.assertIs(op['not_yet_ready_for_pilots'], True)
            self.assertIs(op['sections']['health']['pilot_ready'], False)
            self.assertIn('NOT YET READY FOR PILOTS', op['notice'])

            # Label semantics across views: synthetic/modelled/read-only.
            self.assertEqual(op['labels'], OPERATOR_LABELS)
            self.assertIs(op['read_only'], True)
            self.assertIs(op['synthetic_only'], True)
            self.assertIs(op['modelled_labels_preserved'], True)
            self.assertFalse(op['mutation_performed'])
            self.assertEqual(op['external_calls'], 0)
            self.assertFalse(op['network_used'])
            self.assertFalse(op['llm_used'])
            for section_name, section in op['sections'].items():
                self.assertEqual(section['labels'], OPERATOR_LABELS,
                                 section_name)
                self.assertIs(section['read_only'], True)
                self.assertIs(section['synthetic_only'], True)
                self.assertEqual(section['external_calls'], 0)
            self.assertEqual(health_summary['labels'], OPERATOR_LABELS)
            self.assertIs(health_summary['read_only'], True)
            self.assertEqual(health_summary['external_calls'], 0)
            self.assertFalse(health_summary['network_used'])
            self.assertFalse(health_summary['llm_used'])
            for component in health_summary['agents']:
                self.assertEqual(component['labels'],
                                 ['synthetic_only', 'modelled'])
                self.assertIs(component['read_only'], True)
                self.assertEqual(component['external_calls'], 0)
            self.assertIs(facade_summary['read_only'], True)
            self.assertIs(facade_summary['synthetic_only'], True)
            self.assertIs(facade_summary['modelled_and_measured_labels_preserved'],
                          True)
            self.assertIs(facade_summary['labels']['preserved'], True)
            self.assertFalse(facade_summary['mutation_performed'])
            self.assertFalse(facade_summary['network_used'])
            self.assertFalse(facade_summary['llm_used'])
            self.assertEqual(facade_summary['external_calls'], 0)
            self.assertEqual(facade_summary['labels']['external_calls'], 0)
            self.assertFalse(facade_summary['labels']['network_used'])
            self.assertFalse(facade_summary['labels']['llm_used'])
            self.assertIs(listed['append_only'], True)
            self.assertIs(listed['local_hash_chain'], True)
            self.assertIs(listed['synthetic_only'], True)
            self.assertEqual(listed['external_calls'], 0)
            self.assertIs(op['sections']['audit_integrity']['local_hash_chain'],
                          True)
            self.assertIs(op['sections']['agents']
                          ['modelled_and_measured_labels_preserved'], True)
            self.assertEqual(op['sections']['health']['labels_preserved'],
                             health_summary['labels'])

            # Nested operator sections equal underlying direct views.
            agents_section = op['sections']['agents']
            health_section = op['sections']['health']
            audit_section = op['sections']['audit_integrity']
            self.assertEqual(agents_section['status'], 'ok')
            self.assertEqual(agents_section['summary'], facade_summary)
            self.assertEqual(agents_section['agent_order'],
                             facade_summary['agent_order'])
            self.assertEqual(agents_section['agent_count'],
                             facade_summary['agent_count'])
            self.assertEqual(health_section['summary'], health_summary)
            self.assertEqual(health_section['status'],
                             health_summary['overall_status'])
            self.assertEqual(health_section['counts'],
                             health_summary['counts'])
            self.assertEqual(health_section['agent_order'],
                             [c['agent'] for c in health_summary['agents']])
            self.assertEqual(health_section['agent_count'],
                             len(health_summary['agents']))
            self.assertEqual(audit_section['ok'], verified['ok'])
            self.assertEqual(audit_section['checked'], verified['checked'])
            self.assertEqual(audit_section['tamper_detected'],
                             not verified['ok'])
            self.assertEqual(audit_section['status'],
                             'verified' if verified['ok'] else 'tampered')

            # Counts agree per agent, overall, and in operator summary.
            facade_agents = facade_summary['agents']
            health_agents = {c['agent']: c for c in health_summary['agents']}
            for health_name, source_module in AGENT_SOURCES:
                facade_events = facade_agents[health_name]['counts'][
                    'audit_events']
                health_events = health_agents[health_name]['counts']['events']
                mirror_items = self.mirror_events(tenant, source_module)
                self.assertEqual(facade_events, health_events,
                                 (tenant, health_name))
                self.assertEqual(health_events, mirror_items['total'],
                                 (tenant, health_name))
                self.assertEqual(mirror_items['count'], mirror_items['total'])
                self.assertEqual(len(self.events[tenant].get(source_module, [])),
                                 mirror_items['total'])
            total_events = sum(
                facade_agents[name]['counts']['audit_events']
                for name, _source in AGENT_SOURCES)
            self.assertEqual(facade_summary['aggregate']['total_audit_events'],
                             total_events)
            self.assertEqual(sum(
                health_agents[name]['counts']['events']
                for name, _source in AGENT_SOURCES), total_events)
            self.assertEqual(listed['total'], total_events)
            self.assertEqual(v['mirror_count'], total_events)
            self.assertEqual(verified['checked'], total_events)
            self.assertEqual(audit_section['checked'], total_events)

            self.assertEqual(op['counts']['sections_total'], 3)
            self.assertEqual(op['counts']['sections_available'], 3)
            self.assertEqual(op['counts']['sections_unavailable'], 0)
            self.assertEqual(op['counts']['sections_ok'], sum(
                1 for name in operator.SECTION_ORDER
                if op['sections'][name]['status'] in (
                    'ok', 'healthy', 'verified')))
            expected_overall = (
                'degraded' if health_summary['overall_status'] != 'healthy'
                else 'healthy')
            self.assertEqual(op['overall_status'], expected_overall)
            self.assertEqual(op['section_order'], list(operator.SECTION_ORDER))
            self.assertEqual(list(op['sections']), list(operator.SECTION_ORDER))

        # Deterministic repeat composition equals first output exactly.
        op_a = self.views(TENANT_A)['operator']
        op_a_repeat = self.views(TENANT_A)['operator']
        self.assertEqual(op_a, op_a_repeat)

    def mirror_events(self, tenant, source_module):
        with mirror.PilotTenantAuditMirror(
                self.pilot_path, now=FakeClock(T0.timestamp())) as store:
            return store.list_events(
                tenant, source_module=source_module, limit=500)

    def test_cross_tenant_scope_and_principal_boundaries_hold_everywhere(self):
        views_a = self.views(TENANT_A)
        views_b = self.views(TENANT_B)
        views_c = self.views(TENANT_C)
        text_a = json.dumps(views_a, sort_keys=True)
        text_b = json.dumps(views_b, sort_keys=True)
        text_c = json.dumps(views_c, sort_keys=True)
        self.assertNotIn(TENANT_B, text_a)
        self.assertNotIn(TENANT_C, text_a)
        self.assertNotIn(TENANT_A, text_b)
        self.assertNotIn(TENANT_C, text_b)
        self.assertNotIn(TENANT_A, text_c)
        self.assertNotIn(TENANT_B, text_c)
        for marker in RAW_MARKERS:
            if marker.startswith('RAW-A543-ALPHA'):
                self.assertNotIn(marker, text_b)
                self.assertNotIn(marker, text_c)
            else:
                self.assertNotIn(marker, text_a)
                self.assertNotIn(marker, text_c)

        # Empty tenant sees none/empty in all four views.
        facade_empty = views_c['facade']
        health_empty = views_c['health']
        self.assertEqual(facade_empty['aggregate']['total_tracked_records'], 0)
        self.assertFalse(facade_empty['aggregate']['has_any_data'])
        for agent_name in facade.AGENT_ORDER:
            self.assertEqual(
                facade_empty['agents'][agent_name]['data_state'], 'empty')
            self.assertEqual(
                facade_empty['agents'][agent_name]['counts']['audit_events'], 0)
        self.assertEqual(views_c['listed']['total'], 0)
        self.assertEqual(views_c['listed']['items'], [])
        self.assertEqual(views_c['mirror_count'], 0)
        self.assertEqual(views_c['verified']['checked'], 0)
        self.assertTrue(views_c['verified']['ok'])
        op_empty = views_c['operator']
        self.assertEqual(
            op_empty['sections']['agents']['summary'], facade_empty)
        self.assertEqual(op_empty['sections']['audit_integrity']['checked'], 0)
        for health_name, _source in AGENT_SOURCES:
            component = next(c for c in health_empty['agents']
                             if c['agent'] == health_name)
            self.assertEqual(component['counts']['events'], 0)
            self.assertEqual(component['reason'], health.REASON_NO_TENANT_DATA)

        # Own-tenant rows carry only their tenant id.
        for tenant, listed in ((TENANT_A, views_a['listed']),
                               (TENANT_B, views_b['listed'])):
            self.assertTrue(listed['items'])
            for row in listed['items']:
                self.assertEqual(row['tenant_id'], tenant)
        self.assertEqual(views_a['listed']['total'], 12)
        self.assertEqual(views_b['listed']['total'], 9)

        # Principal boundary denials are fixed 404/secret-free, no echo.
        with facade.PilotAgentFacade(
                self.pilot_path, now=FakeClock(T0)) as facade_store:
            with self.assertRaises(facade.AgentFacadeNotFoundError) as ctx:
                facade_store.tenant_summary(
                    TENANT_A, principal_tenant=TENANT_B, at=T0)
            self.assertEqual(str(ctx.exception),
                             'Tenant agent summary not found')
            self.assertEqual(ctx.exception.status, 404)
            self.assertNotIn(TENANT_A, str(ctx.exception))
            self.assertNotIn(TENANT_B, str(ctx.exception))
            with self.assertRaises(facade.AgentFacadeSecretError) as ctx:
                facade_store.tenant_summary(SECRET_TEXT)
            self.assertNotIn(SECRET_MARKER, str(ctx.exception))
        composer = operator.PilotOperatorSummaryComposer(
            self.pilot_path, now=FakeClock(T0))
        self.addCleanup(composer.close)
        with self.assertRaises(operator.OperatorSummaryNotFoundError) as ctx:
            composer.tenant_summary(TENANT_A, principal_tenant=TENANT_B, at=T0)
        self.assertEqual(str(ctx.exception),
                         'Tenant operator summary not found')
        self.assertEqual(ctx.exception.status, 404)
        self.assertNotIn(TENANT_A, str(ctx.exception))
        self.assertNotIn(TENANT_B, str(ctx.exception))
        with self.assertRaises(operator.OperatorSummarySecretError) as ctx:
            composer.tenant_summary(SECRET_TEXT)
        self.assertNotIn(SECRET_MARKER, str(ctx.exception))
        with self.assertRaises(health.AgentHealthSecretError) as ctx:
            health.PilotAgentHealthAggregator(
                str(self.pilot_path), now=FakeClock(T0)).tenant_health(
                    SECRET_TEXT)
        self.assertNotIn(SECRET_MARKER, str(ctx.exception))
        with mirror.PilotTenantAuditMirror(
                self.pilot_path, now=FakeClock(T0.timestamp())) as m:
            with self.assertRaises(mirror.AuditMirrorValidationError) as ctx:
                m.verify_chain(SECRET_TEXT)
            self.assertNotIn(SECRET_MARKER, str(ctx.exception))

    def test_composing_all_views_causes_zero_store_and_file_mutation(self):
        before_dir = directory_snapshot(self.root)
        before_rows = database_rows(self.pilot_path)
        self.assertEqual(before_dir, self.before_dir)
        self.assertEqual(before_rows, self.before_rows)
        for tenant in (TENANT_A, TENANT_B, TENANT_C):
            views1 = self.views(tenant)
            views2 = self.views(tenant)
            self.assertEqual(views1, views2)
        # Alias methods on the composer also read-only and deterministic.
        composer = operator.PilotOperatorSummaryComposer(
            self.pilot_path, now=FakeClock(T0))
        self.addCleanup(composer.close)
        baseline = composer.tenant_summary(TENANT_A, at=T0)
        for alias in ('summary', 'operator_summary', 'get_summary', 'compose'):
            self.assertEqual(getattr(composer, alias)(TENANT_A, at=T0),
                             baseline)
        self.assertEqual(directory_snapshot(self.root), before_dir)
        self.assertEqual(database_rows(self.pilot_path), before_rows)
        rows = database_rows(self.pilot_path)
        self.assertEqual(rows[SENTINEL_TABLE], [('sentinel', SENTINEL_ROW)])
        self.assertEqual(directory_snapshot(self.root), self.before_dir)


if __name__ == '__main__':
    unittest.main()
