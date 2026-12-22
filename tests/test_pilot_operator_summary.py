"""A525 synthetic tests for tenant-scoped pilot operator summary composer.

Synthetic private SQLite fixtures and fixed clocks only; no real customers,
roads, suppliers, contacts, secrets, network, provider/LLM, email or external
calls. **NOT YET READY FOR PILOTS** retained.

The composer only reads existing A504 facade, A520 agent health aggregator and
A521 tenant audit mirror verification status. Fixtures seed all three pieces
for two tenants plus an empty tenant; tests prove own-tenant counts/health/
audit-integrity, cross-tenant isolation, missing/corrupt/incomplete component
section isolation with fixed secret-free reasons, honest audit tamper
reporting, deterministic output/ordering, preserved modelled/synthetic labels,
no store mutation and fixed validation errors.
"""
import ast
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile
import unittest

from corridor_lifeline import pilot_access_agent as access
from corridor_lifeline import pilot_closure_predictor as predictor
from corridor_lifeline import pilot_decision_briefs as briefs
from corridor_lifeline import pilot_operator_summary as operator
from corridor_lifeline import pilot_signal_watcher as watcher
from corridor_lifeline import pilot_supplier_chaser as chaser
from corridor_lifeline import pilot_tenant_audit_mirror as mirror
from corridor_lifeline import pilot_agent_facade as facade
from corridor_lifeline import pilot_agent_health as health

T0 = datetime(2026, 12, 23, 2, 0, 0, tzinfo=timezone.utc)
TENANT_A = 'ten_a525_alpha'
TENANT_B = 'ten_a525_bravo'
TENANT_EMPTY = 'ten_a525_empty'
SECRET_MARKER = 'SYNTHETIC-A525-SECRET-MARKER-5b1'
SECRET_TEXT = 'token=' + SECRET_MARKER
RAW_MARKERS = (
    'RAW-A525-ALPHA-NOTICE',
    'RAW-A525-ALPHA-CORRIDOR',
    'RAW-A525-ALPHA-RULE',
    'RAW-A525-ALPHA-VEHICLE',
    'RAW-A525-ALPHA-ROUTE',
    'RAW-A525-ALPHA-DOC',
    'RAW-A525-ALPHA-SITE',
    'RAW-A525-ALPHA-SIGNAL',
    'RAW-A525-ALPHA-MOVE',
    'RAW-A525-ALPHA-CLOSURE',
    'RAW-A525-ALPHA-SUPPLIER',
    'RAW-A525-ALPHA-DOCKET',
    'RAW-A525-ALPHA-SUBJECT',
    'RAW-A525-BRAVO-NOTICE',
    'RAW-A525-BRAVO-CORRIDOR',
    'RAW-A525-BRAVO-RULE',
    'RAW-A525-BRAVO-VEHICLE',
    'RAW-A525-BRAVO-ROUTE',
    'RAW-A525-BRAVO-DOC',
    'RAW-A525-BRAVO-SITE',
    'RAW-A525-BRAVO-SIGNAL',
    'RAW-A525-BRAVO-MOVE',
    'RAW-A525-BRAVO-CLOSURE',
    'RAW-A525-BRAVO-SUPPLIER',
    'RAW-A525-BRAVO-DOCKET',
    'RAW-A525-BRAVO-SUBJECT',
)

_FIXTURE_TMP = None
_ROOT = None
_PILOT_PATH = None
_MIRROR_PATH = None
_TAMPERED_MIRROR_PATH = None
_SECRET_SENTINEL = 'A525-SENTINEL-UNRELATED-ROW'


class FakeClock:
    def __init__(self, value):
        self.value = value

    def __call__(self):
        return self.value


def iso(value):
    return value.astimezone(timezone.utc).isoformat(timespec='seconds')


def deterministic_ids():
    counts = {}

    def generate(prefix):
        counts[prefix] = counts.get(prefix, 0) + 1
        return prefix + format(counts[prefix], '024x')

    return generate


def decision_inputs(tag):
    return {
        'signal': {
            'code': 'low_fuel_reserve',
            'label': f'{tag}-SIGNAL',
            'site_id': f'{tag.lower()}-site-001',
            'observed_at': T0 - timedelta(minutes=15),
            'severity': 'high',
            'source_label': 'synthetic',
        },
        'forecast': {
            'model_label': 'a525_synthetic_model',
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
            'label': f'{tag}-MOVE',
            'modelled_cost': 420.5,
            'modelled_lead_time_hours': 3.0,
            'modelled_hours_gained': 6.5,
            'cost_unit_label': 'synthetic_aud',
        }],
    }


def seed_pilot_database(path):
    path = Path(path)
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    clock = FakeClock(T0)

    watcher_store = watcher.PilotSignalWatcherRegistry(
        path, now=clock, id_generator=deterministic_ids())
    try:
        for tenant, tag in ((TENANT_A, 'alpha'), (TENANT_B, 'bravo')):
            signal = watcher_store.ingest_deterministic(
                tenant, 'unstructured_notice', {
                    'source_id': f'RAW-A525-{tag.upper()}-NOTICE',
                    'title': f'RAW-A525-{tag.upper()}-NOTICE',
                    'corridor_label': f'RAW-A525-{tag.upper()}-CORRIDOR',
                    'text': (
                        f'RAW-A525-{tag.upper()}-NOTICE escorted-only and '
                        'shoulder scouring synthetic fixture'),
                    'observed_at': iso(T0 - timedelta(hours=1)),
                    'severity': 'warning',
                }, source_label='synthetic_fixture',
                licence_label='synthetic_test_only',
                actor='synthetic-a525', at=T0)
            if tenant == TENANT_A:
                watcher_store.set_state(
                    tenant, signal['signal_id'], 'active',
                    actor='synthetic-a525', at=T0 + timedelta(minutes=1))
    finally:
        watcher_store.close()

    access_store = access.PilotAccessAgent(
        path, now=clock, id_generator=deterministic_ids())
    try:
        for tenant, tag in ((TENANT_A, 'alpha'), (TENANT_B, 'bravo')):
            access_store.create_rule(
                tenant, rule_label=f'RAW-A525-{tag.upper()}-RULE',
                vehicle_combination=f'RAW-A525-{tag.upper()}-VEHICLE',
                route_label=f'RAW-A525-{tag.upper()}-ROUTE',
                effect='allow', conditions={'escort_required': False},
                required_documents=[f'RAW-A525-{tag.upper()}-DOC'],
                actor='synthetic-a525', at=T0)
        access_store.record_route_readiness(
            TENANT_A, site_label='RAW-A525-ALPHA-SITE',
            corridor_label='RAW-A525-ALPHA-CORRIDOR',
            route_label='RAW-A525-ALPHA-ROUTE', route_role='alternate',
            status='ready', actor='synthetic-a525', at=T0)
        access_store.record_operating_conditions(
            TENANT_A, '2026-12-21',
            {'escort_required': False, 'weather_alert': False},
            actor='synthetic-a525', at=T0)
    finally:
        access_store.close()

    decision_store = briefs.PilotDecisionBriefsRegistry(
        path, now=clock, id_generator=deterministic_ids())
    try:
        proposed = decision_store.propose_decision(
            TENANT_A, actor='synthetic-a525', at=T0,
            **decision_inputs('RAW-A525-ALPHA'))
        decision_id = proposed['decision_id']
        decision_store.approve_decision(
            TENANT_A, decision_id, actor='synthetic-approver',
            at=T0 + timedelta(hours=1))
        decision_store.execute_decision(
            TENANT_A, decision_id, actor='synthetic-executor',
            at=T0 + timedelta(hours=2))
        decision_store.log_outcome(
            TENANT_A, decision_id,
            predicted={'hours_gained': 6.5, 'cost': 420.5},
            actual={'hours_gained': 8.0, 'cost': 390.0},
            savings={
                'modelled': {
                    'amount': 111.5, 'unit_label': 'synthetic_aud'},
                'measured': {
                    'amount': 99.25, 'unit_label': 'synthetic_aud'},
            },
            actor='synthetic-clerk', at=T0 + timedelta(hours=3))
    finally:
        decision_store.close()

    predictor_store = predictor.PilotClosurePredictorStore(
        path, now=clock, id_generator=deterministic_ids())
    try:
        predictor_store.create_historical_event(
            TENANT_A, corridor_label='RAW-A525-ALPHA-CLOSURE',
            duration_hours=4.0, actor='synthetic-a525',
            at=T0 - timedelta(days=1))
        prediction = predictor_store.create_prediction_snapshot(
            TENANT_A, corridor_label='RAW-A525-ALPHA-CLOSURE',
            runway_hours=5.0, actor='synthetic-a525',
            at=T0 - timedelta(hours=12))
        predictor_store.record_prediction_outcome(
            TENANT_A, prediction['prediction_id'], actual_breach=True,
            actual_duration_hours=6.0, actor='synthetic-a525',
            at=T0 - timedelta(hours=6))
        predictor_store.create_historical_event(
            TENANT_B, corridor_label='RAW-A525-BRAVO-CLOSURE',
            duration_hours=8.0, actor='synthetic-a525',
            at=T0 - timedelta(days=1))
    finally:
        predictor_store.close()

    chaser_store = chaser.PilotSupplierChaserStore(
        path, now=clock, id_generator=deterministic_ids())
    try:
        for tenant, tag, suffix in (
                (TENANT_A, 'ALPHA', 'a'),
                (TENANT_B, 'BRAVO', 'b')):
            chaser_store.create_chase(
                tenant, supplier_id='sup_' + suffix * 24,
                supplier_label=f'RAW-A525-{tag}-SUPPLIER',
                docket_reference=f'RAW-A525-{tag}-DOCKET',
                subject_label=f'RAW-A525-{tag}-SUBJECT',
                chase_due_at=T0 + timedelta(hours=10),
                escalation_due_at=T0 + timedelta(hours=20),
                actor='synthetic-a525', at=T0)
    finally:
        chaser_store.close()

    # Minimal runtime tables make the A520 runtime component explicitly
    # degraded (unscoped) rather than schema-incomplete; plus sentinel row.
    connection = sqlite3.connect(str(path))
    try:
        for table in ('pilot_agent_runs', 'pilot_agent_events',
                      'pilot_agent_approvals'):
            connection.execute(
                f'CREATE TABLE IF NOT EXISTS {table} (id INTEGER)')
        connection.execute(
            'CREATE TABLE IF NOT EXISTS a525_sentinel ('
            'key TEXT PRIMARY KEY, value TEXT NOT NULL)')
        connection.execute(
            'INSERT INTO a525_sentinel(key, value) VALUES(?, ?)',
            ('sentinel', _SECRET_SENTINEL))
        connection.commit()
    finally:
        connection.close()


def seed_mirror_database(path):
    path = Path(path)
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    store = mirror.PilotTenantAuditMirror(path, now=FakeClock(T0))
    try:
        store.append_event(
            TENANT_A, source_module='pilot_signal_watcher',
            source_event_id='1', action='state_changed',
            actor='synthetic-a525', at=T0,
            detail={'from_state': 'detected', 'to_state': 'active'})
        store.append_event(
            TENANT_A, source_module='pilot_decision_briefs',
            source_event_id='2', action='decision_proposed',
            actor='synthetic-a525', at=T0 + timedelta(seconds=1),
            detail={'status': 'proposed'})
        store.append_event(
            TENANT_B, source_module='pilot_signal_watcher',
            source_event_id='1', action='state_changed',
            actor='synthetic-a525', at=T0 + timedelta(seconds=2),
            detail={'from_state': 'detected', 'to_state': 'cancelled'})
    finally:
        store.close()


def tamper_copy(source, destination):
    shutil.copyfile(source, destination)
    connection = sqlite3.connect(str(destination))
    try:
        triggers = connection.execute(
            "SELECT name, sql FROM sqlite_master WHERE type='trigger'"
            " AND tbl_name=?", (mirror.MIRROR_TABLE,)).fetchall()
        for name, sql in triggers:
            connection.execute(f'DROP TRIGGER "{name}"')
        connection.execute(
            f'UPDATE {mirror.MIRROR_TABLE} SET action=?'
            ' WHERE tenant_id=? AND tenant_seq=1',
            ('tampered_action', TENANT_A))
        for _name, sql in triggers:
            connection.execute(sql)
        connection.commit()
    finally:
        connection.close()


def setUpModule():
    global _FIXTURE_TMP, _ROOT, _PILOT_PATH, _MIRROR_PATH
    global _TAMPERED_MIRROR_PATH
    _FIXTURE_TMP = tempfile.TemporaryDirectory(prefix='a525-operator-')
    _ROOT = Path(_FIXTURE_TMP.name) / 'pilot-data'
    _ROOT.mkdir(parents=True, mode=0o700)
    _PILOT_PATH = _ROOT / 'pilot.sqlite3'
    _MIRROR_PATH = _ROOT / 'audit_mirror.sqlite3'
    _TAMPERED_MIRROR_PATH = _ROOT / 'audit_mirror_tampered.sqlite3'
    seed_pilot_database(_PILOT_PATH)
    seed_mirror_database(_MIRROR_PATH)
    tamper_copy(_MIRROR_PATH, _TAMPERED_MIRROR_PATH)


def tearDownModule():
    _FIXTURE_TMP.cleanup()


def directory_hash_snapshot(directory):
    result = {}
    directory = Path(directory)
    if not directory.exists():
        return result
    for path in sorted(directory.rglob('*')):
        if path.is_file():
            result[str(path.relative_to(directory))] = hashlib.sha256(
                path.read_bytes()).hexdigest()
    return result


def database_rows(path):
    uri = Path(path).resolve().as_uri() + '?mode=ro'
    connection = sqlite3.connect(uri, uri=True)
    try:
        tables = [row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()]
        return {
            table: [tuple(row) for row in connection.execute(
                f'SELECT * FROM "{table}" ORDER BY 1').fetchall()]
            for table in tables
        }
    finally:
        connection.close()


class PilotOperatorSummaryTests(unittest.TestCase):
    def _composer(self, **overrides):
        kwargs = {
            'path': _PILOT_PATH,
            'audit_mirror_path': _MIRROR_PATH,
            'now': FakeClock(T0),
        }
        kwargs.update(overrides)
        composer = operator.PilotOperatorSummaryComposer(**kwargs)
        self.addCleanup(composer.close)
        return composer

    def _assert_no_leak(self, value, forbidden=()):
        text = value if isinstance(value, str) else json.dumps(
            value, sort_keys=True, default=str)
        for marker in (
                *RAW_MARKERS, SECRET_MARKER, SECRET_TEXT, _SECRET_SENTINEL,
                'Traceback', 'sqlite3', 'OperationalError', '/Volumes/'):
            self.assertNotIn(marker, text, marker)
        for marker in forbidden:
            self.assertNotIn(str(marker), text, str(marker))
        self.assertIsNone(re.search(
            r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}', text))
        self.assertIsNone(re.search(r'https?://|www\.', text))
        self.assertIsNone(re.search(r'\+\d[\d ().-]{7,}\d', text))
        self.assertIsNone(re.search(r'\b\d{9,}\b', text))

    def _assert_valid_structure(self, summary, tenant_id):
        self.assertEqual(summary['format'], operator.SUMMARY_FORMAT)
        self.assertEqual(summary['version'], operator.SUMMARY_VERSION)
        self.assertEqual(summary['tenant_id'], tenant_id)
        self.assertEqual(summary['evaluated_at'], operator._iso(T0))
        self.assertEqual(summary['scope'], 'tenant')
        self.assertEqual(summary['section_order'],
                         list(operator.SECTION_ORDER))
        self.assertEqual(summary['section_count'], 3)
        self.assertEqual(list(summary['sections']),
                         list(operator.SECTION_ORDER))
        self.assertEqual(summary['labels'],
                         ['synthetic_only', 'modelled', 'read_only'])
        self.assertTrue(summary['read_only'])
        self.assertFalse(summary['mutation_performed'])
        self.assertEqual(summary['external_calls'], 0)
        self.assertFalse(summary['network_used'])
        self.assertFalse(summary['llm_used'])
        self.assertTrue(summary['synthetic_only'])
        self.assertTrue(summary['modelled_labels_preserved'])
        self.assertFalse(summary['pilot_ready'])
        self.assertTrue(summary['not_yet_ready_for_pilots'])
        self.assertIn('NOT YET READY FOR PILOTS', summary['notice'])
        self.assertIn(summary['overall_status'], operator.OVERALL_STATUSES)
        self.assertEqual(summary['counts']['sections_total'], 3)
        self.assertEqual(
            summary['counts']['sections_available']
            + summary['counts']['sections_unavailable'], 3)
        for name in operator.SECTION_ORDER:
            section = summary['sections'][name]
            self.assertEqual(section['section'], name)
            self.assertTrue(section['read_only'])
            self.assertTrue(section['synthetic_only'])
            self.assertEqual(section['external_calls'], 0)
            self.assertEqual(section['labels'],
                             ['synthetic_only', 'modelled', 'read_only'])

    def test_operator_summary_composes_all_sections_deterministically(self):
        before_dir = directory_hash_snapshot(_ROOT)
        before_pilot = database_rows(_PILOT_PATH)
        before_mirror = database_rows(_MIRROR_PATH)
        composer = self._composer()
        summary = composer.tenant_summary(
            TENANT_A, principal_tenant=TENANT_A, at=T0)
        for alias in ('summary', 'operator_summary', 'get_summary', 'compose'):
            again = getattr(composer, alias)(
                TENANT_A, principal_tenant=TENANT_A, at=T0)
            self.assertEqual(summary, again)
        self.assertEqual(
            json.dumps(summary, sort_keys=True),
            json.dumps(composer.summary(TENANT_A, at=T0), sort_keys=True))
        self.assertEqual(directory_hash_snapshot(_ROOT), before_dir)
        self.assertEqual(database_rows(_PILOT_PATH), before_pilot)
        self.assertEqual(database_rows(_MIRROR_PATH), before_mirror)
        self._assert_valid_structure(summary, TENANT_A)
        self._assert_no_leak(summary, (TENANT_B,))

        self.assertEqual(summary['overall_status'], 'degraded')
        self.assertEqual(summary['counts']['sections_available'], 3)
        self.assertEqual(summary['counts']['sections_unavailable'], 0)
        self.assertEqual(summary['counts']['sections_ok'], 2)

        agents = summary['sections']['agents']
        self.assertEqual(agents['status'], 'ok')
        self.assertTrue(agents['available'])
        self.assertIsNone(agents['reason'])
        self.assertEqual(agents['agent_order'], list(facade.AGENT_ORDER))
        self.assertEqual(agents['agent_count'], 5)
        self.assertTrue(agents['modelled_and_measured_labels_preserved'])
        facade_summary = agents['summary']
        self.assertEqual(facade_summary['tenant_id'], TENANT_A)
        self.assertEqual(facade_summary['agent_order'],
                         list(facade.AGENT_ORDER))
        self.assertTrue(facade_summary['read_only'])
        self.assertFalse(facade_summary['mutation_performed'])
        self.assertEqual(
            facade_summary['agents']['signal_watcher']['counts'][
                'signals_total'], 1)
        self.assertEqual(
            facade_summary['agents']['signal_watcher']['counts']['by_state'][
                'active'], 1)
        self.assertEqual(
            facade_summary['agents']['signal_watcher']['counts']['audit_events'],
            2)
        self.assertEqual(facade_summary['agents']['access_agent']['counts'], {
            'rules_total': 1,
            'route_readiness_snapshots': 1,
            'operating_condition_snapshots': 1,
            'clearances_total': 0,
            'permit_pack_drafts': 0,
            'audit_events': 3,
        })
        self.assertEqual(
            facade_summary['agents']['decision_briefs']['counts'][
                'decisions_total'], 1)
        self.assertEqual(
            facade_summary['agents']['decision_briefs']['counts']['by_status'],
            {'proposed': 0, 'approved': 0, 'rejected': 0, 'executed': 1})
        self.assertEqual(
            facade_summary['agents']['decision_briefs']['counts'][
                'outcomes_logged'], 1)
        self.assertEqual(
            facade_summary['agents']['decision_briefs']['savings_summary'][
                'modelled']['by_unit'],
            {'synthetic_aud': {'entry_count': 1, 'total': 111.5}})
        self.assertEqual(
            facade_summary['agents']['decision_briefs']['savings_summary'][
                'measured']['by_unit'],
            {'synthetic_aud': {'entry_count': 1, 'total': 99.25}})
        self.assertFalse(
            facade_summary['agents']['decision_briefs']['savings_summary'][
                'combined_total_returned'])
        closure_counts = facade_summary['agents'][
            'closure_predictor']['counts']
        self.assertEqual(closure_counts['historical_events'], 1)
        self.assertEqual(closure_counts['predictions_total'], 1)
        self.assertEqual(closure_counts['outcomes_matched'], 1)
        self.assertEqual(closure_counts['predictions_considered'], 1)
        self.assertGreaterEqual(closure_counts['audit_events'], 2)
        self.assertEqual(facade_summary['agents']['supplier_chaser']['counts'][
            'chases_total'], 1)
        self.assertEqual(facade_summary['agents']['supplier_chaser']['counts'][
            'by_status']['open'], 1)
        self.assertEqual(facade_summary['agents']['supplier_chaser']['counts'][
            'drafts_total'], 0)
        self.assertEqual(facade_summary['agents']['supplier_chaser']['counts'][
            'responses_total'], 0)
        self.assertEqual(facade_summary['aggregate']['total_tracked_records'], 8)
        self.assertTrue(facade_summary['labels']['preserved'])

        health_section = summary['sections']['health']
        self.assertEqual(health_section['status'], 'degraded')
        self.assertTrue(health_section['available'])
        self.assertIsNone(health_section['reason'])
        self.assertEqual(health_section['agent_order'],
                         list(health.AGENT_NAMES))
        self.assertEqual(health_section['agent_count'], 6)
        self.assertEqual(health_section['counts'], {
            'healthy': 5, 'degraded': 1, 'unavailable': 0})
        self.assertEqual(health_section['labels_preserved'],
                         ['synthetic_only', 'modelled', 'read_only'])
        self.assertFalse(health_section['pilot_ready'])
        health_env = health_section['summary']
        self.assertEqual(health_env['tenant_id'], TENANT_A)
        self.assertEqual(health_env['overall_status'], 'degraded')
        self.assertTrue(health_env['read_only'])
        self.assertFalse(health_env['pilot_ready'])
        self.assertEqual(
            [component['agent'] for component in health_env['agents']],
            list(health.AGENT_NAMES))
        for component in health_env['agents'][:5]:
            self.assertEqual(component['status'], 'healthy')
        runtime = health_env['agents'][5]
        self.assertEqual(runtime['agent'], 'agent_runtime')
        self.assertEqual(runtime['status'], 'degraded')
        self.assertEqual(runtime['reason'],
                         health.REASON_RUNTIME_NOT_TENANT_SCOPED)
        self.assertFalse(runtime['tenant_scoped'])
        self.assertEqual(runtime['scope'], 'shared')

        audit = summary['sections']['audit_integrity']
        self.assertEqual(audit['status'], 'verified')
        self.assertTrue(audit['available'])
        self.assertIsNone(audit['reason'])
        self.assertIs(audit['ok'], True)
        self.assertIs(audit['tamper_detected'], False)
        self.assertEqual(audit['checked'], 2)
        self.assertIsNone(audit['broken_at'])
        self.assertIs(audit['local_hash_chain'], True)
        self.assertIsNone(audit['tamper_reason'])
        self.assertEqual(audit['tenant_id'], TENANT_A)

        components = {
            name: summary['sections'][name]['status']
            for name in operator.SECTION_ORDER}
        self.assertEqual(components, {
            'agents': 'ok', 'health': 'degraded',
            'audit_integrity': 'verified'})
        info = operator.PilotOperatorSummaryComposer.operator_info()
        self.assertTrue(info['read_only'])
        self.assertFalse(info['mutation_performed'])
        self.assertEqual(info['section_order'], list(operator.SECTION_ORDER))
        self.assertEqual(operator.PilotOperatorSummaryComposer.list_sections(),
                         list(operator.SECTION_ORDER))
        self.assertIs(operator.OperatorSummaryComposer,
                      operator.PilotOperatorSummaryComposer)
        self.assertIs(operator.PilotOperatorSummary,
                      operator.PilotOperatorSummaryComposer)

    def test_tenant_b_empty_tenant_isolation_and_principal_boundaries(self):
        before_dir = directory_hash_snapshot(_ROOT)
        composer = self._composer()
        summary_a = composer.tenant_summary(TENANT_A, at=T0)
        summary_b = composer.tenant_summary(TENANT_B, at=T0)
        summary_empty = composer.tenant_summary(TENANT_EMPTY, at=T0)
        for summary, tenant in ((summary_a, TENANT_A),
                                (summary_b, TENANT_B),
                                (summary_empty, TENANT_EMPTY)):
            self._assert_valid_structure(summary, tenant)
        self.assertEqual(summary_a['overall_status'], 'degraded')
        self.assertEqual(summary_b['overall_status'], 'degraded')
        self.assertEqual(summary_empty['overall_status'], 'degraded')

        facade_b = summary_b['sections']['agents']['summary']
        self.assertEqual(facade_b['tenant_id'], TENANT_B)
        self.assertEqual(facade_b['agents']['signal_watcher']['counts'][
            'signals_total'], 1)
        self.assertEqual(facade_b['agents']['access_agent']['counts'], {
            'rules_total': 1,
            'route_readiness_snapshots': 0,
            'operating_condition_snapshots': 0,
            'clearances_total': 0,
            'permit_pack_drafts': 0,
            'audit_events': 1,
        })
        self.assertEqual(facade_b['agents']['decision_briefs']['counts'][
            'decisions_total'], 0)
        self.assertEqual(facade_b['agents']['closure_predictor']['counts'][
            'historical_events'], 1)
        self.assertEqual(facade_b['agents']['closure_predictor']['counts'][
            'predictions_total'], 0)
        self.assertEqual(facade_b['agents']['supplier_chaser']['counts'][
            'chases_total'], 1)
        self.assertEqual(facade_b['aggregate']['total_tracked_records'], 4)
        health_b = summary_b['sections']['health']
        self.assertEqual(health_b['counts'], {
            'healthy': 2, 'degraded': 4, 'unavailable': 0})
        audit_b = summary_b['sections']['audit_integrity']
        self.assertEqual(audit_b['status'], 'verified')
        self.assertEqual(audit_b['checked'], 1)

        facade_empty = summary_empty['sections']['agents']['summary']
        self.assertEqual(facade_empty['aggregate']['total_tracked_records'], 0)
        self.assertFalse(facade_empty['aggregate']['has_any_data'])
        for name in facade.AGENT_ORDER:
            self.assertEqual(
                facade_empty['agents'][name]['data_state'], 'empty')
        health_empty = summary_empty['sections']['health']
        self.assertEqual(health_empty['counts'], {
            'healthy': 0, 'degraded': 6, 'unavailable': 0})
        audit_empty = summary_empty['sections']['audit_integrity']
        self.assertEqual(audit_empty['status'], 'verified')
        self.assertEqual(audit_empty['checked'], 0)

        # Own summaries never contain another tenant id or raw record markers.
        text_a = json.dumps(summary_a, sort_keys=True)
        text_b = json.dumps(summary_b, sort_keys=True)
        text_none = json.dumps(summary_empty, sort_keys=True)
        self.assertIn(TENANT_A, text_a)
        self.assertNotIn(TENANT_B, text_a)
        self.assertNotIn(TENANT_EMPTY, text_a)
        self.assertIn(TENANT_B, text_b)
        self.assertNotIn(TENANT_A, text_b)
        self.assertNotIn(TENANT_EMPTY, text_b)
        self.assertNotIn(TENANT_A, text_none)
        self.assertNotIn(TENANT_B, text_none)
        for summary, foreign in ((summary_a, TENANT_B),
                                 (summary_b, TENANT_A),
                                 (summary_empty, TENANT_A)):
            self._assert_no_leak(summary, (foreign,))

        # Principal boundary mismatch denied generically; valid match accepted.
        self.assertEqual(
            composer.tenant_summary(
                TENANT_A, principal_tenant=TENANT_A, at=T0), summary_a)
        with self.assertRaises(operator.OperatorSummaryNotFoundError) as caught:
            composer.tenant_summary(
                TENANT_A, principal_tenant=TENANT_B, at=T0)
        self.assertEqual(caught.exception.status, 404)
        self.assertEqual(str(caught.exception),
                         'Tenant operator summary not found')
        self.assertNotIn(TENANT_A, str(caught.exception))
        self.assertNotIn(TENANT_B, str(caught.exception))
        self.assertEqual(
            directory_hash_snapshot(_ROOT), before_dir)

    def test_missing_corrupt_incomplete_components_degrade_their_section(self):
        valid_summary = self._composer().tenant_summary(TENANT_A, at=T0)
        baseline_agents = valid_summary['sections']['agents']
        baseline_health = valid_summary['sections']['health']
        baseline_audit = valid_summary['sections']['audit_integrity']
        # Create isolated scratch paths; all missing/corrupt files unchanged.
        with tempfile.TemporaryDirectory(prefix='a525-missing-') as tmp:
            scratch = Path(tmp) / 'scratch'
            scratch.mkdir(mode=0o700)
            missing_pilot = scratch / 'missing-pilot.sqlite3'
            missing_health = scratch / 'missing-health.sqlite3'
            missing_mirror = scratch / 'missing-mirror.sqlite3'
            corrupt_pilot = scratch / 'corrupt-pilot.sqlite3'
            corrupt_health = scratch / 'corrupt-health.sqlite3'
            corrupt_mirror = scratch / 'corrupt-mirror.sqlite3'
            incomplete_pilot = scratch / 'incomplete-pilot.sqlite3'
            incomplete_health = scratch / 'incomplete-health.sqlite3'
            incomplete_mirror = scratch / 'incomplete-mirror.sqlite3'
            for path in (corrupt_pilot, corrupt_health, corrupt_mirror):
                path.write_bytes(b'not a sqlite database ' + SECRET_MARKER.encode())
            for path in (incomplete_pilot, incomplete_health,
                         incomplete_mirror):
                connection = sqlite3.connect(str(path))
                connection.execute('CREATE TABLE unrelated (id INTEGER)')
                connection.commit()
                connection.close()
            before_dir = directory_hash_snapshot(scratch)

            def check_degraded(path_kwargs, section_name, reason):
                composer = self._composer(**path_kwargs)
                summary = composer.tenant_summary(TENANT_A, at=T0)
                self._assert_valid_structure(summary, TENANT_A)
                section = summary['sections'][section_name]
                self.assertEqual(section['status'], 'unavailable')
                self.assertFalse(section['available'])
                self.assertEqual(section['reason'], reason)
                self.assertEqual(directory_hash_snapshot(scratch), before_dir)
                self.assertEqual(directory_hash_snapshot(_ROOT),
                                 before_root)
                self._assert_no_leak(summary)
                return summary

            before_root = directory_hash_snapshot(_ROOT)
            # Mirror component missing/corrupt/incomplete: others still report.
            for mirror_path, reason in (
                    (missing_mirror, 'store_missing'),
                    (corrupt_mirror, 'store_corrupt'),
                    (incomplete_mirror, 'schema_incomplete')):
                summary = check_degraded(
                    {'audit_mirror_path': mirror_path},
                    'audit_integrity', reason)
                self.assertEqual(
                    summary['sections']['agents']['status'], 'ok')
                self.assertEqual(
                    summary['sections']['agents']['summary']['tenant_id'],
                    TENANT_A)
                self.assertEqual(
                    summary['sections']['health']['status'], 'degraded')
                self.assertEqual(summary['overall_status'], 'degraded')
                audit = summary['sections']['audit_integrity']
                self.assertIsNone(audit['ok'])
                self.assertIsNone(audit['tamper_detected'])
                self.assertIsNone(audit['checked'])
                self.assertIsNone(audit['broken_at'])
            self.assertFalse(missing_mirror.exists())

            # Agents component missing/corrupt/incomplete: health + audit report.
            for pilot_path, reason in (
                    (missing_pilot, 'store_missing'),
                    (corrupt_pilot, 'store_corrupt'),
                    (incomplete_pilot, 'schema_incomplete')):
                summary = check_degraded(
                    {'path': pilot_path, 'health_path': _PILOT_PATH,
                     'audit_mirror_path': _MIRROR_PATH},
                    'agents', reason)
                agents = summary['sections']['agents']
                self.assertIsNone(agents['summary'])
                self.assertEqual(agents['agent_order'],
                                 list(facade.AGENT_ORDER))
                self.assertEqual(
                    summary['sections']['health']['counts'],
                    baseline_health['counts'])
                self.assertEqual(
                    summary['sections']['audit_integrity']['status'],
                    'verified')
                self.assertEqual(
                    summary['sections']['audit_integrity']['checked'], 2)
                self.assertEqual(summary['overall_status'], 'degraded')
            self.assertFalse(missing_pilot.exists())

            # Health component missing/corrupt/incomplete: agents + audit report.
            for health_path, reason in (
                    (missing_health, 'store_missing'),
                    (corrupt_health, 'store_corrupt'),
                    (incomplete_health, 'schema_incomplete')):
                summary = check_degraded(
                    {'path': _PILOT_PATH, 'health_path': health_path,
                     'audit_mirror_path': _MIRROR_PATH},
                    'health', reason)
                self.assertEqual(
                    summary['sections']['agents']['summary']['tenant_id'],
                    TENANT_A)
                self.assertEqual(
                    summary['sections']['agents']['summary']['aggregate'][
                        'total_tracked_records'],
                    baseline_agents['summary']['aggregate'][
                        'total_tracked_records'])
                self.assertEqual(
                    summary['sections']['audit_integrity']['status'],
                    'verified')
                self.assertEqual(summary['overall_status'], 'degraded')
            self.assertFalse(missing_health.exists())
            self.assertEqual(
                directory_hash_snapshot(scratch), before_dir)

            # All three unavailable -> overall unavailable, still no mutation.
            composer = self._composer(
                path=missing_pilot, health_path=missing_health,
                audit_mirror_path=missing_mirror)
            summary = composer.tenant_summary(TENANT_A, at=T0)
            self.assertEqual(summary['overall_status'], 'unavailable')
            for name in operator.SECTION_ORDER:
                self.assertEqual(
                    summary['sections'][name]['status'], 'unavailable')
                self.assertEqual(
                    summary['sections'][name]['reason'], 'store_missing')
            self.assertEqual(summary['counts']['sections_unavailable'], 3)
            self.assertFalse(missing_pilot.exists())
            self.assertFalse(missing_health.exists())
            self.assertFalse(missing_mirror.exists())

    def test_audit_tamper_surfaces_honestly_only_for_affected_tenant(self):
        before_dir = directory_hash_snapshot(_ROOT)
        tampered_before = database_rows(_TAMPERED_MIRROR_PATH)
        original_before = database_rows(_MIRROR_PATH)
        composer = self._composer(audit_mirror_path=_TAMPERED_MIRROR_PATH)
        summary_a = composer.tenant_summary(TENANT_A, at=T0)
        summary_b = composer.tenant_summary(TENANT_B, at=T0)
        self.assertEqual(directory_hash_snapshot(_ROOT), before_dir)
        self.assertEqual(database_rows(_TAMPERED_MIRROR_PATH), tampered_before)
        self.assertEqual(database_rows(_MIRROR_PATH), original_before)
        self._assert_valid_structure(summary_a, TENANT_A)
        self._assert_valid_structure(summary_b, TENANT_B)
        audit_a = summary_a['sections']['audit_integrity']
        self.assertEqual(audit_a['status'], 'tampered')
        self.assertTrue(audit_a['available'])
        self.assertEqual(audit_a['reason'], 'hash_mismatch')
        self.assertIs(audit_a['ok'], False)
        self.assertIs(audit_a['tamper_detected'], True)
        self.assertEqual(audit_a['tamper_reason'], 'hash_mismatch')
        self.assertEqual(audit_a['broken_at'], 1)
        self.assertEqual(audit_a['checked'], 0)
        self.assertEqual(audit_a['tenant_id'], TENANT_A)
        self.assertEqual(summary_a['overall_status'], 'tampered')
        self.assertEqual(summary_a['sections']['agents']['status'], 'ok')
        self.assertEqual(summary_a['sections']['health']['status'],
                         'degraded')
        self._assert_no_leak(summary_a, (TENANT_B,))

        audit_b = summary_b['sections']['audit_integrity']
        self.assertEqual(audit_b['status'], 'verified')
        self.assertTrue(audit_b['available'])
        self.assertIsNone(audit_b['reason'])
        self.assertIs(audit_b['ok'], True)
        self.assertIs(audit_b['tamper_detected'], False)
        self.assertEqual(audit_b['checked'], 1)
        self.assertEqual(summary_b['overall_status'], 'degraded')
        self._assert_no_leak(summary_b, (TENANT_A,))

    def test_validation_closed_store_import_guard_and_error_leakage(self):
        for bad_path in (None, '', 123, []):
            with self.assertRaises(operator.OperatorSummaryValidationError):
                operator.PilotOperatorSummaryComposer(bad_path)
        with self.assertRaises(operator.OperatorSummaryValidationError):
            operator.PilotOperatorSummaryComposer(
                _PILOT_PATH, health_path=123)
        with self.assertRaises(operator.OperatorSummaryValidationError):
            operator.PilotOperatorSummaryComposer(
                _PILOT_PATH, audit_mirror_path='')
        with self.assertRaises(operator.OperatorSummaryValidationError):
            operator.PilotOperatorSummaryComposer(
                _PILOT_PATH, now='not-callable')
        with self.assertRaises(operator.OperatorSummaryValidationError):
            operator.PilotOperatorSummaryComposer('x' * 5000)

        before_dir = directory_hash_snapshot(_ROOT)
        composer = self._composer()
        for bad_tenant in (None, '', 123, 'tenant with space', ' tenant'):
            with self.assertRaises(operator.OperatorSummaryValidationError):
                composer.tenant_summary(bad_tenant)
        for secret_value in (SECRET_TEXT, 'password=' + SECRET_MARKER):
            with self.assertRaises(operator.OperatorSummarySecretError) as caught:
                composer.tenant_summary(secret_value)
            self.assertEqual(caught.exception.status, 400)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            with self.assertRaises(operator.OperatorSummarySecretError):
                composer.tenant_summary(
                    TENANT_A, principal_tenant=secret_value)
        with self.assertRaises(operator.OperatorSummaryValidationError) as caught:
            composer.tenant_summary(TENANT_A, at='not-a-date')
        self.assertEqual(str(caught.exception),
                         'at must be a timezone-aware timestamp')
        with self.assertRaises(operator.OperatorSummaryValidationError) as caught:
            composer.tenant_summary(TENANT_A, at='2026-12-23T00:00:00')
        self.assertEqual(str(caught.exception),
                         'at must be a timezone-aware timestamp')
        bad_clock = self._composer(now=lambda: 'bad-clock')
        with self.assertRaises(operator.OperatorSummaryValidationError) as caught:
            bad_clock.tenant_summary(TENANT_A)
        self.assertEqual(str(caught.exception),
                         'Operator summary clock is invalid')
        self.assertEqual(directory_hash_snapshot(_ROOT), before_dir)

        composer.close()
        composer.close()
        with self.assertRaises(operator.OperatorSummaryStorageError) as caught:
            composer.tenant_summary(TENANT_A)
        self.assertEqual(caught.exception.status, 503)
        self.assertEqual(str(caught.exception),
                         'Operator summary composer is closed')
        self.assertEqual(directory_hash_snapshot(_ROOT), before_dir)

        # Secret-like tenant input never echoes the secret.
        with self.assertRaises(operator.OperatorSummarySecretError) as caught:
            self._composer().tenant_summary(SECRET_TEXT)
        self.assertNotIn(SECRET_MARKER, str(caught.exception))

        source = Path(operator.__file__).read_text(encoding='utf-8')
        tree = ast.parse(source)
        imported = set()
        relative = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported.add(alias.name.split('.')[0])
            elif isinstance(node, ast.ImportFrom):
                if node.level == 1:
                    for alias in node.names:
                        relative.add(alias.name)
                else:
                    imported.add((node.module or '').split('.')[0])
        self.assertEqual(imported, {
            '__future__', 'datetime', 'math', 'pathlib', 're', 'sqlite3',
            'time'})
        self.assertEqual(relative, {
            'pilot_access_agent', 'pilot_agent_facade',
            'pilot_agent_health', 'pilot_closure_predictor',
            'pilot_decision_briefs', 'pilot_signal_watcher',
            'pilot_supplier_chaser', 'pilot_tenant_audit_mirror'})
        for forbidden in (
                'socket', 'http', 'urllib', 'requests', 'httpx', 'smtplib',
                'email', 'subprocess', 'openai', 'anthropic', 'asyncio'):
            self.assertNotIn(f'import {forbidden}', source)
            self.assertNotIn(f'from {forbidden}', source)
        self.assertNotIn('eval(', source)
        self.assertNotIn('exec(', source)


if __name__ == '__main__':
    unittest.main()
