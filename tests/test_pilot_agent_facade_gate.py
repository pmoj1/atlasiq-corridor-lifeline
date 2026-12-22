"""A510 pilot-gate proof: agent facade is read-only and tenant-scoped.

Synthetic private SQLite fixtures only; no real customers, permits, roads,
suppliers, email, network, LLM/provider calls, deployment, secrets or sending.
**NOT YET READY FOR PILOTS** retained.

Audit first (read-only; existing A504 ``tests/test_pilot_agent_facade.py``
already covers constructor/guards, summary composition, labels and one
snapshot comparison; this gate adds independent per-call no-mutation proof for
every public facade method/alias and error path, full cross-tenant denial/empty
proof across all five modules, raw-content/PII/secret exclusion checks and
determinism/no-public-pagination checks without editing production files):
- ``pilot_agent_facade.PilotAgentFacade`` opens the five existing agent
  stores against one private SQLite path and exposes ``facade_info``,
  ``agent_names``, ``summarize_agent`` and ``tenant_summary`` (+ aliases).
- Audited read methods called on the five modules: signal watcher
  ``list_signals``/``list_history``; access agent ``list_rules``/
  ``list_route_readiness``/``list_operating_conditions``/``list_clearances``/
  ``list_permit_pack_drafts``/``list_audit``/``assess_alternate_routes``;
  decision briefs ``list_decisions``/``savings_summary``/``list_events``;
  closure predictor ``list_historical_events``/``list_predictions``/
  ``list_events``/``estimate_duration_for_tenant``/``run_calibration``;
  supplier chaser ``status_summary``/``list_drafts``/``list_responses``/
  ``list_events``. All are SELECT/count/label composition paths; no write
  method is called and facade imports no sqlite3/network/email/LLM library.
- Fixture seeds all five agents for tenant A and tenant B with distinct
  caller-supplied synthetic labels, including synthetic PII-like text inside
  supplier draft bodies/response notes and distinct modelled/measured savings
  unit labels per tenant. Facade summaries expose counts/status/labels only;
  raw record content, draft bodies, notes, corridor/site/rule/vendor labels,
  PII and secrets must not appear.

Tests-only; no production module, ``mining_server.py``, OpenAPI, CLI,
frontend/UI, existing test or sibling row is modified. No backend gap was
proven; any failure would be reported/fixed only if a real gap were named.
"""
from datetime import datetime, timedelta, timezone
import hashlib
import inspect
import json
from pathlib import Path
import re
import sqlite3
import tempfile
import unittest

from corridor_lifeline import pilot_access_agent as access
from corridor_lifeline import pilot_agent_facade as facade
from corridor_lifeline import pilot_closure_predictor as closure
from corridor_lifeline import pilot_decision_briefs as decisions
from corridor_lifeline import pilot_signal_watcher as signals
from corridor_lifeline import pilot_supplier_chaser as chaser

BASE = datetime(2026, 12, 23, 0, 0, 0, tzinfo=timezone.utc)
FACADE_NOW = BASE + timedelta(hours=5)
TENANT_A = 'tenant_a510_alpha'
TENANT_B = 'tenant_b510_beta'
TENANT_EMPTY = 'tenant_a510_empty'
SECRET_MARKER = 'SYNTHETIC-A510-SECRET-MARKER-9f3'
SECRET_TEXT = 'password=' + SECRET_MARKER
PII_EMAIL = 'synthetic.a510.person@example.test'
PII_PHONE = '+61 400 510 510'
SENTINEL_TABLE = 'gate_sentinel_a510'
SENTINEL_MARKER = 'SENTINEL-A510-UNRELATED-TABLE-ROW'

RAW_ALPHA = (
    'RAW-ALPHA-SIGNAL-ID',
    'RAW-ALPHA-SIGNAL-ROAD',
    'RAW-ALPHA-SIGNAL-LOCATION',
    'RAW-ALPHA-SIGNAL-TITLE',
    'RAW-ALPHA-SIGNAL-DETAIL',
    'RAW-ALPHA-NOTICE-TEXT',
    'RAW-ALPHA-NOTICE-TITLE',
    'RAW-ALPHA-CORRIDOR',
    'RAW-ALPHA-RULE-LABEL',
    'RAW-ALPHA-VEHICLE',
    'RAW-ALPHA-ROUTE',
    'RAW-ALPHA-DOCUMENT',
    'RAW-ALPHA-SITE-LABEL',
    'RAW-ALPHA-CORRIDOR-LABEL',
    'RAW-ALPHA-CLEARANCE-LABEL',
    'RAW-ALPHA-SIGNAL-LABEL',
    'RAW-ALPHA-CLOSURE-CORRIDOR',
    'RAW-ALPHA-SUPPLIER-LABEL',
    'RAW-ALPHA-SUPPLIER-TWO',
    'RAW-ALPHA-DOCKET-1',
    'RAW-ALPHA-DOCKET-2',
    'RAW-ALPHA-SUBJECT-LABEL',
    'RAW-ALPHA-SUBJECT-TWO',
    'RAW-ALPHA-DRAFT-BODY',
    'RAW-ALPHA-RESPONSE-NOTE',
)
RAW_BRAVO = (
    'RAW-BRAVO-SIGNAL-ID',
    'RAW-BRAVO-SIGNAL-ROAD',
    'RAW-BRAVO-SIGNAL-LOCATION',
    'RAW-BRAVO-SIGNAL-TITLE',
    'RAW-BRAVO-SIGNAL-DETAIL',
    'RAW-BRAVO-NOTICE-TEXT',
    'RAW-BRAVO-NOTICE-TITLE',
    'RAW-BRAVO-CORRIDOR',
    'RAW-BRAVO-RULE-LABEL',
    'RAW-BRAVO-VEHICLE',
    'RAW-BRAVO-ROUTE',
    'RAW-BRAVO-DOCUMENT',
    'RAW-BRAVO-SITE-LABEL',
    'RAW-BRAVO-CORRIDOR-LABEL',
    'RAW-BRAVO-SIGNAL-LABEL',
    'RAW-BRAVO-CLOSURE-CORRIDOR',
    'RAW-BRAVO-SUPPLIER-LABEL',
    'RAW-BRAVO-DOCKET-1',
    'RAW-BRAVO-SUBJECT-LABEL',
)
UNIT_ALPHA = 'synthetic_aud_alpha'
UNIT_BRAVO = 'synthetic_aud_bravo'

_SHARED_TMP = None
_SHARED_PATH = None


class FakeClock:
    def __init__(self, value):
        self.value = value

    def __call__(self):
        return self.value


def iso(value):
    return value.astimezone(timezone.utc).isoformat(timespec='seconds')


def mrwa_fixture(prefix):
    return {
        'id': f'RAW-{prefix.upper()}-SIGNAL-ID',
        'road': f'RAW-{prefix.upper()}-SIGNAL-ROAD',
        'location': f'RAW-{prefix.upper()}-SIGNAL-LOCATION',
        'incident_type': 'Road closure',
        'closure_type': 'Closed in both directions',
        'status': 'Active',
        'title': f'RAW-{prefix.upper()}-SIGNAL-TITLE',
        'detail': f'RAW-{prefix.upper()}-SIGNAL-DETAIL',
        'updated_at': '23/12/2026 00:30:00',
    }


def decision_inputs(prefix, unit_label):
    upper = prefix.upper()
    return {
        'signal': {
            'code': 'low_fuel_reserve',
            'label': f'RAW-{upper}-SIGNAL-LABEL',
            'site_id': f'{prefix}-site-001',
            'observed_at': BASE - timedelta(minutes=15),
            'severity': 'high',
            'source_label': 'synthetic',
        },
        'forecast': {
            'model_label': 'raw_a510_model',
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
                'label': f'RAW-{upper}-MOVE-ONE',
                'modelled_cost': 420.5,
                'modelled_lead_time_hours': 3.0,
                'modelled_hours_gained': 6.5,
                'cost_unit_label': unit_label,
            },
            {
                'code': 'reduce_burn',
                'label': f'RAW-{upper}-MOVE-TWO',
                'modelled_cost': 0.0,
                'modelled_lead_time_hours': 0.5,
                'modelled_hours_gained': 6.5,
            },
        ],
    }


def seed_shared_database(path):
    with signals.PilotSignalWatcherRegistry(
            path, now=FakeClock(BASE)) as store:
        first = store.ingest_deterministic(
            TENANT_A, 'main_roads_wa_closure', mrwa_fixture('alpha'),
            source_label='Synthetic fixture source A',
            licence_label='Synthetic fixture licence not verified',
            actor='synthetic-seed-a', at=BASE)
        store.set_state(
            TENANT_A, first['signal_id'], 'active',
            actor='synthetic-seed-a', at=BASE + timedelta(minutes=1))
        store.ingest_deterministic(
            TENANT_A, 'unstructured_notice', {
                'source_id': 'RAW-ALPHA-NOTICE-ID',
                'title': 'RAW-ALPHA-NOTICE-TITLE',
                'corridor_label': 'RAW-ALPHA-CORRIDOR',
                'text': (
                    'RAW-ALPHA-NOTICE-TEXT escorted-only movement due to '
                    'shoulder scouring on synthetic alpha corridor'),
                'observed_at': iso(BASE - timedelta(hours=1)),
                'severity': 'warning',
            }, source_label='Synthetic fixture source A',
            licence_label='Synthetic fixture licence not verified',
            actor='synthetic-seed-a', at=BASE + timedelta(minutes=2))
        store.ingest_deterministic(
            TENANT_B, 'main_roads_wa_closure', mrwa_fixture('bravo'),
            source_label='Synthetic fixture source B',
            licence_label='Synthetic fixture licence not verified',
            actor='synthetic-seed-b', at=BASE)

    with access.PilotAccessAgent(path, now=FakeClock(BASE)) as store:
        store.create_rule(
            TENANT_A, rule_label='RAW-ALPHA-RULE-LABEL',
            vehicle_combination='RAW-ALPHA-VEHICLE',
            route_label='RAW-ALPHA-ROUTE', effect='allow',
            conditions={'escort_required': False},
            required_documents=['RAW-ALPHA-DOCUMENT'],
            actor='synthetic-seed-a', at=BASE)
        store.record_route_readiness(
            TENANT_A, site_label='RAW-ALPHA-SITE-LABEL',
            corridor_label='RAW-ALPHA-CORRIDOR-LABEL',
            route_label='RAW-ALPHA-ROUTE', route_role='alternate',
            status='ready', actor='synthetic-seed-a', at=BASE)
        store.record_operating_conditions(
            TENANT_A, '2026-12-14',
            {'escort_required': False, 'weather_alert': False},
            actor='synthetic-seed-a', at=BASE)
        store.record_operating_conditions(
            TENANT_A, '2026-12-21',
            {'escort_required': False, 'weather_alert': False},
            actor='synthetic-seed-a', at=BASE)
        store.create_clearance(
            TENANT_A, clearance_label='RAW-ALPHA-CLEARANCE-LABEL',
            condition_keys=['escort_required'], actor='synthetic-seed-a',
            at=BASE)
        store.generate_permit_pack_draft(
            TENANT_A, site_label='RAW-ALPHA-SITE-LABEL',
            corridor_label='RAW-ALPHA-CORRIDOR-LABEL',
            route_label='RAW-ALPHA-ROUTE',
            vehicle_combination='RAW-ALPHA-VEHICLE',
            conditions={'escort_required': False},
            week_start='2026-12-21',
            required_documents=['RAW-ALPHA-DOCUMENT'],
            actor='synthetic-seed-a', at=BASE)
        store.create_rule(
            TENANT_B, rule_label='RAW-BRAVO-RULE-LABEL',
            vehicle_combination='RAW-BRAVO-VEHICLE',
            route_label='RAW-BRAVO-ROUTE', effect='deny',
            conditions={}, actor='synthetic-seed-b', at=BASE)
        store.record_route_readiness(
            TENANT_B, site_label='RAW-BRAVO-SITE-LABEL',
            corridor_label='RAW-BRAVO-CORRIDOR-LABEL',
            route_label='RAW-BRAVO-ROUTE', route_role='alternate',
            status='degraded', actor='synthetic-seed-b', at=BASE)

    with decisions.PilotDecisionBriefsRegistry(
            path, now=FakeClock(BASE)) as store:
        store.propose_decision(
            TENANT_A, actor='synthetic-seed-a', at=BASE,
            **decision_inputs('alpha-proposed', UNIT_ALPHA))
        executed = store.propose_decision(
            TENANT_A, actor='synthetic-seed-a', at=BASE,
            **decision_inputs('alpha-executed', UNIT_ALPHA))
        store.approve_decision(
            TENANT_A, executed['decision_id'], actor='synthetic-approver',
            at=BASE + timedelta(hours=1))
        store.execute_decision(
            TENANT_A, executed['decision_id'], actor='synthetic-executor',
            at=BASE + timedelta(hours=2))
        store.log_outcome(
            TENANT_A, executed['decision_id'],
            predicted={'hours_gained': 2.0, 'cost': 10.0},
            actual={'hours_gained': 3.0, 'cost': 8.0},
            savings={
                'modelled': {'amount': 100.0, 'unit_label': UNIT_ALPHA},
                'measured': {'amount': 80.0, 'unit_label': UNIT_ALPHA},
            },
            actor='synthetic-seed-a', at=BASE + timedelta(hours=3))
        executed_b = store.propose_decision(
            TENANT_B, actor='synthetic-seed-b', at=BASE,
            **decision_inputs('bravo-executed', UNIT_BRAVO))
        store.approve_decision(
            TENANT_B, executed_b['decision_id'], actor='synthetic-approver',
            at=BASE + timedelta(hours=1))
        store.execute_decision(
            TENANT_B, executed_b['decision_id'], actor='synthetic-executor',
            at=BASE + timedelta(hours=2))
        store.log_outcome(
            TENANT_B, executed_b['decision_id'],
            predicted={'hours_gained': 1.0, 'cost': 5.0},
            actual={'hours_gained': 2.0, 'cost': 4.0},
            savings={
                'modelled': {'amount': 50.0, 'unit_label': UNIT_BRAVO},
                'measured': {'amount': 40.0, 'unit_label': UNIT_BRAVO},
            },
            actor='synthetic-seed-b', at=BASE + timedelta(hours=3))

    with closure.PilotClosurePredictorStore(
            path, now=FakeClock(BASE)) as store:
        for hours in (2, 4, 6, 8):
            store.create_historical_event(
                TENANT_A, corridor_label='RAW-ALPHA-CLOSURE-CORRIDOR',
                duration_hours=hours, actor='synthetic-seed-a',
                at=BASE - timedelta(days=1))
        prediction = store.create_prediction_snapshot(
            TENANT_A, corridor_label='RAW-ALPHA-CLOSURE-CORRIDOR',
            runway_hours=5.0, actor='synthetic-seed-a',
            at=BASE - timedelta(hours=12))
        store.record_prediction_outcome(
            TENANT_A, prediction['prediction_id'], actual_breach=True,
            actual_duration_hours=6.0, actor='synthetic-seed-a',
            at=BASE - timedelta(hours=6))
        for hours in (3, 5):
            store.create_historical_event(
                TENANT_B, corridor_label='RAW-BRAVO-CLOSURE-CORRIDOR',
                duration_hours=hours, actor='synthetic-seed-b',
                at=BASE - timedelta(days=1))

    with chaser.PilotSupplierChaserStore(
            path, now=FakeClock(BASE)) as store:
        c1 = store.create_chase(
            TENANT_A, supplier_id='sup_' + 'a' * 24,
            supplier_label='RAW-ALPHA-SUPPLIER-LABEL',
            docket_reference='RAW-ALPHA-DOCKET-1',
            subject_label='RAW-ALPHA-SUBJECT-LABEL',
            chase_due_at=BASE + timedelta(hours=2),
            escalation_due_at=BASE + timedelta(hours=6),
            actor='synthetic-seed-a', at=BASE)['chase']
        draft = store.create_draft(
            TENANT_A, c1['chase_id'],
            body=(
                f'RAW-ALPHA-DRAFT-BODY draft for {PII_EMAIL} '
                f'phone {PII_PHONE} synthetic fixture only.'),
            actor='synthetic-seed-a', at=BASE + timedelta(minutes=10))
        store.approve_draft(
            TENANT_A, draft['draft']['draft_id'],
            approved_by='Synthetic Human Approver',
            at=BASE + timedelta(minutes=20))
        store.record_response(
            TENANT_A, c1['chase_id'], response_status='docket_provided',
            note=(
                f'RAW-ALPHA-RESPONSE-NOTE {PII_EMAIL} {PII_PHONE} '
                'synthetic response fixture.'),
            actor='synthetic-seed-a', at=BASE + timedelta(minutes=30))
        c2 = store.create_chase(
            TENANT_A, supplier_id='sup_' + 'b' * 24,
            supplier_label='RAW-ALPHA-SUPPLIER-TWO',
            docket_reference='RAW-ALPHA-DOCKET-2',
            subject_label='RAW-ALPHA-SUBJECT-TWO',
            chase_due_at=BASE + timedelta(hours=1),
            escalation_due_at=BASE + timedelta(hours=3),
            actor='synthetic-seed-a', at=BASE)['chase']
        store.create_draft(
            TENANT_A, c2['chase_id'],
            body=f'RAW-ALPHA-DRAFT-BODY pending {PII_EMAIL}',
            actor='synthetic-seed-a', at=BASE + timedelta(minutes=10))
        store.create_chase(
            TENANT_B, supplier_id='sup_' + 'c' * 24,
            supplier_label='RAW-BRAVO-SUPPLIER-LABEL',
            docket_reference='RAW-BRAVO-DOCKET-1',
            subject_label='RAW-BRAVO-SUBJECT-LABEL',
            chase_due_at=BASE + timedelta(hours=2),
            escalation_due_at=BASE + timedelta(hours=4),
            actor='synthetic-seed-b', at=BASE)

    # Unrelated sentinel row proves facade reads never touch arbitrary tables.
    connection = sqlite3.connect(str(path))
    try:
        connection.execute(
            f'CREATE TABLE {SENTINEL_TABLE} ('
            'key TEXT PRIMARY KEY, value TEXT NOT NULL)')
        connection.execute(
            f'INSERT INTO {SENTINEL_TABLE}(key, value) VALUES(?, ?)',
            ('sentinel', SENTINEL_MARKER))
        connection.commit()
    finally:
        connection.close()


def setUpModule():
    global _SHARED_TMP, _SHARED_PATH
    _SHARED_TMP = tempfile.TemporaryDirectory(prefix='a510-facade-gate-')
    _SHARED_PATH = Path(_SHARED_TMP.name) / 'pilot.sqlite3'
    seed_shared_database(_SHARED_PATH)


def tearDownModule():
    _SHARED_TMP.cleanup()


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


def directory_names(path):
    return sorted(item.name for item in Path(path).parent.iterdir())


class PilotAgentFacadeGateTests(unittest.TestCase):
    def _open(self):
        subject = facade.PilotAgentFacade(
            _SHARED_PATH, now=FakeClock(FACADE_NOW))
        return subject

    def _assert_state_unchanged(self, before_snap, before_hash, before_names):
        self.assertEqual(database_snapshot(_SHARED_PATH), before_snap)
        self.assertEqual(file_sha256(_SHARED_PATH), before_hash)
        self.assertEqual(directory_names(_SHARED_PATH), before_names)

    def test_no_state_mutation_across_all_facade_calls_and_error_paths(self):
        subject = self._open()
        self.addCleanup(subject.close)
        before_snap = database_snapshot(_SHARED_PATH)
        before_hash = file_sha256(_SHARED_PATH)
        before_names = directory_names(_SHARED_PATH)
        self.assertIn(SENTINEL_TABLE, before_snap)

        calls = [
            ('facade_info', lambda: subject.facade_info()),
            ('agent_names', lambda: subject.agent_names()),
            ('tenant_summary A', lambda: subject.tenant_summary(TENANT_A)),
            ('tenant_summary B', lambda: subject.tenant_summary(TENANT_B)),
            ('tenant_summary empty',
             lambda: subject.tenant_summary(TENANT_EMPTY)),
            ('summary alias', lambda: subject.summary(TENANT_A)),
            ('agent_summary alias',
             lambda: subject.agent_summary(TENANT_A)),
            ('summarize_tenant alias',
             lambda: subject.summarize_tenant(TENANT_A)),
            ('get_summary alias',
             lambda: subject.get_summary(TENANT_A)),
            ('summarize alias', lambda: subject.summarize(TENANT_A)),
            ('tenant_summary matching principal',
             lambda: subject.tenant_summary(
                 TENANT_A, principal_tenant=TENANT_A)),
            ('tenant_summary explicit at',
             lambda: subject.tenant_summary(TENANT_A, at=FACADE_NOW)),
        ]
        for agent_name in facade.AGENT_ORDER:
            calls.append((
                f'summarize_agent {agent_name}',
                lambda agent_name=agent_name: subject.summarize_agent(
                    TENANT_A, agent_name)))
            calls.append((
                f'summarize_agent B {agent_name}',
                lambda agent_name=agent_name: subject.summarize_agent(
                    TENANT_B, agent_name)))

        for label, call in calls:
            with self.subTest(call=label):
                call()
                self._assert_state_unchanged(
                    before_snap, before_hash, before_names)

        # Error paths must not mutate either and must not echo inputs/secrets.
        error_cases = [
            (lambda: subject.tenant_summary(None),
             facade.AgentFacadeValidationError, 400, 'A valid tenant_id is required'),
            (lambda: subject.tenant_summary(123),
             facade.AgentFacadeValidationError, 400, 'A valid tenant_id is required'),
            (lambda: subject.tenant_summary(''),
             facade.AgentFacadeValidationError, 400, 'A valid tenant_id is required'),
            (lambda: subject.tenant_summary('tenant with space'),
             facade.AgentFacadeValidationError, 400, 'A valid tenant_id is required'),
            (lambda: subject.tenant_summary(' tenant'),
             facade.AgentFacadeValidationError, 400, 'A valid tenant_id is required'),
            (lambda: subject.tenant_summary(SECRET_TEXT),
             facade.AgentFacadeSecretError, 400,
             'tenant_id must not contain secret-like values'),
            (lambda: subject.tenant_summary(TENANT_A,
                                           principal_tenant=TENANT_B),
             facade.AgentFacadeNotFoundError, 404,
             'Tenant agent summary not found'),
            (lambda: subject.tenant_summary(TENANT_A,
                                           principal_tenant=SECRET_TEXT),
             facade.AgentFacadeSecretError, 400,
             'principal_tenant must not contain secret-like values'),
            (lambda: subject.summarize_agent(TENANT_A, 'unknown_agent'),
             facade.AgentFacadeValidationError, 400,
             'agent_name is invalid'),
            (lambda: subject.summarize_agent(TENANT_A, None),
             facade.AgentFacadeValidationError, 400,
             'agent_name is invalid'),
            (lambda: subject.tenant_summary(TENANT_A, at='not-a-date'),
             facade.AgentFacadeValidationError, 400,
             'at must be a timezone-aware timestamp'),
            (lambda: subject.tenant_summary(
                TENANT_A, at='2026-12-23T00:00:00'),
             facade.AgentFacadeValidationError, 400,
             'at must be a timezone-aware timestamp'),
        ]
        for agent_name in facade.AGENT_ORDER:
            error_cases.append((
                lambda agent_name=agent_name: subject.summarize_agent(
                    TENANT_A, agent_name, principal_tenant=TENANT_B),
                facade.AgentFacadeNotFoundError, 404,
                'Tenant agent summary not found'))
        for call, error_type, status, message in error_cases:
            with self.subTest(error=message, status=status):
                with self.assertRaises(error_type) as caught:
                    call()
                self.assertEqual(caught.exception.status, status)
                self.assertEqual(str(caught.exception), message)
                text = str(caught.exception)
                self.assertNotIn(SECRET_MARKER, text)
                self.assertNotIn(TENANT_A, text)
                self.assertNotIn(TENANT_B, text)
                self._assert_state_unchanged(
                    before_snap, before_hash, before_names)

        # Bad injected clock fails closed with a fixed error and no mutation.
        bad_clock = facade.PilotAgentFacade(
            _SHARED_PATH, now=lambda: 'not-a-timestamp')
        try:
            with self.assertRaises(facade.AgentFacadeValidationError) as caught:
                bad_clock.tenant_summary(TENANT_A)
            self.assertEqual(
                str(caught.exception), 'Agent facade clock is invalid')
            self._assert_state_unchanged(
                before_snap, before_hash, before_names)
        finally:
            bad_clock.close()

        subject.close()
        subject.close()
        for call in (
            lambda: subject.tenant_summary(TENANT_A),
            lambda: subject.summarize_agent(TENANT_A, 'signal_watcher'),
        ):
            with self.assertRaises(facade.AgentFacadeStorageError) as caught:
                call()
            self.assertEqual(caught.exception.status, 503)
            self.assertEqual(
                str(caught.exception), 'Agent facade storage is closed')
        # Static metadata remains available without reading state.
        info = subject.facade_info()
        self.assertTrue(info['read_only'])
        self.assertFalse(info['mutation_performed'])
        self.assertEqual(subject.agent_names(), list(facade.AGENT_ORDER))
        self._assert_state_unchanged(before_snap, before_hash, before_names)
        # The unrelated sentinel row/file stayed byte-identical throughout.
        self.assertEqual(
            database_snapshot(_SHARED_PATH)[SENTINEL_TABLE],
            [('sentinel', SENTINEL_MARKER)])

    def test_cross_tenant_denial_empty_tenant_and_no_raw_pii_or_secrets(self):
        subject = self._open()
        self.addCleanup(subject.close)
        before_snap = database_snapshot(_SHARED_PATH)
        before_hash = file_sha256(_SHARED_PATH)
        before_names = directory_names(_SHARED_PATH)

        summary_a = subject.tenant_summary(TENANT_A)
        summary_b = subject.tenant_summary(TENANT_B)
        summary_empty = subject.tenant_summary(TENANT_EMPTY)
        self._assert_state_unchanged(before_snap, before_hash, before_names)

        self.assertEqual(summary_a['tenant_id'], TENANT_A)
        self.assertEqual(summary_b['tenant_id'], TENANT_B)
        self.assertEqual(summary_empty['tenant_id'], TENANT_EMPTY)
        signal_counts_a = summary_a['agents']['signal_watcher']['counts']
        self.assertEqual(signal_counts_a['signals_total'], 2)
        self.assertEqual(signal_counts_a['by_state'], {
            'detected': 1, 'active': 1, 'resolved': 0, 'cancelled': 0})
        self.assertEqual(signal_counts_a['by_source_type'], {
            'main_roads_wa_closure': 1, 'bom_warning': 0,
            'unstructured_notice': 1})
        self.assertEqual(signal_counts_a['by_extraction_basis'], {
            'deterministic_parser': 2, 'llm_injected_transport': 0})
        self.assertEqual(set(signal_counts_a['by_severity']),
                         set(signals.SEVERITIES))
        self.assertEqual(sum(signal_counts_a['by_severity'].values()), 2)
        self.assertEqual(signal_counts_a['active_signals'], 1)
        self.assertEqual(signal_counts_a['open_signals'], 2)
        self.assertEqual(signal_counts_a['transport_calls_total'], 0)
        self.assertEqual(signal_counts_a['audit_events'], 3)
        signal_counts_b = summary_b['agents']['signal_watcher']['counts']
        self.assertEqual(signal_counts_b['signals_total'], 1)
        self.assertEqual(signal_counts_b['by_state']['detected'], 1)
        self.assertEqual(signal_counts_b['active_signals'], 0)
        self.assertEqual(signal_counts_b['audit_events'], 1)

        self.assertEqual(summary_a['agents']['access_agent']['counts'], {
            'rules_total': 1,
            'route_readiness_snapshots': 1,
            'operating_condition_snapshots': 2,
            'clearances_total': 1,
            'permit_pack_drafts': 1,
            'audit_events': 6,
        })
        self.assertEqual(summary_b['agents']['access_agent']['counts'], {
            'rules_total': 1,
            'route_readiness_snapshots': 1,
            'operating_condition_snapshots': 0,
            'clearances_total': 0,
            'permit_pack_drafts': 0,
            'audit_events': 2,
        })
        self.assertEqual(
            summary_a['agents']['decision_briefs']['counts']['decisions_total'], 2)
        self.assertEqual(
            summary_a['agents']['decision_briefs']['counts']['by_status'],
            {'proposed': 1, 'approved': 0, 'rejected': 0, 'executed': 1})
        self.assertEqual(
            summary_a['agents']['decision_briefs']['counts']['outcomes_logged'], 1)
        self.assertEqual(
            summary_a['agents']['decision_briefs']['savings_summary']['modelled']
            ['by_unit'], {UNIT_ALPHA: {'entry_count': 1, 'total': 100.0}})
        self.assertEqual(
            summary_a['agents']['decision_briefs']['savings_summary']['measured']
            ['by_unit'], {UNIT_ALPHA: {'entry_count': 1, 'total': 80.0}})
        self.assertTrue(
            summary_a['agents']['decision_briefs']['labels']
            ['modelled_and_measured_strictly_separated'])
        self.assertFalse(
            summary_a['agents']['decision_briefs']['savings_summary']
            ['combined_total_returned'])
        self.assertEqual(
            summary_b['agents']['decision_briefs']['counts']['decisions_total'], 1)
        self.assertEqual(
            summary_b['agents']['decision_briefs']['savings_summary']['modelled']
            ['by_unit'], {UNIT_BRAVO: {'entry_count': 1, 'total': 50.0}})
        self.assertEqual(
            summary_b['agents']['decision_briefs']['savings_summary']['measured']
            ['by_unit'], {UNIT_BRAVO: {'entry_count': 1, 'total': 40.0}})

        closure_a = summary_a['agents']['closure_predictor']
        closure_b = summary_b['agents']['closure_predictor']
        self.assertEqual(closure_a['counts']['historical_events'], 4)
        self.assertEqual(closure_a['counts']['predictions_total'], 1)
        self.assertEqual(closure_a['counts']['outcomes_matched'], 1)
        self.assertEqual(closure_a['counts']['predictions_considered'], 1)
        self.assertEqual(closure_a['duration_estimate']['sample_count'], 4)
        self.assertFalse(closure_a['duration_estimate']['calibrated_probability'])
        self.assertFalse(closure_a['duration_estimate']['accuracy_claimed'])
        self.assertFalse(closure_a['calibration']['calibrated_probability'])
        self.assertFalse(closure_a['calibration']['accuracy_claimed'])
        self.assertEqual(closure_b['counts']['historical_events'], 2)
        self.assertEqual(closure_b['counts']['predictions_total'], 0)
        self.assertEqual(closure_b['counts']['outcomes_matched'], 0)
        self.assertEqual(closure_b['counts']['predictions_considered'], 0)
        self.assertEqual(closure_b['duration_estimate']['sample_count'], 2)

        chaser_a = summary_a['agents']['supplier_chaser']
        chaser_b = summary_b['agents']['supplier_chaser']
        self.assertEqual(chaser_a['counts']['chases_total'], 2)
        self.assertEqual(chaser_a['counts']['by_status']['open'], 1)
        self.assertEqual(chaser_a['counts']['by_status']['responded'], 1)
        self.assertEqual(chaser_a['counts']['drafts_total'], 2)
        self.assertEqual(chaser_a['counts']['drafts_by_status'], {
            'pending_approval': 1, 'approved': 1, 'rejected': 0})
        self.assertEqual(chaser_a['counts']['responses_total'], 1)
        self.assertFalse(chaser_a['labels']['sending_enabled'])
        self.assertEqual(chaser_b['counts']['chases_total'], 1)
        self.assertEqual(chaser_b['counts']['by_status']['open'], 1)
        self.assertEqual(chaser_b['counts']['drafts_total'], 0)
        self.assertEqual(chaser_b['counts']['responses_total'], 0)

        self.assertEqual(summary_a['aggregate']['total_tracked_records'], 20)
        self.assertEqual(summary_b['aggregate']['total_tracked_records'], 7)
        self.assertEqual(summary_a['aggregate']['agents_ok'], 5)
        self.assertEqual(summary_b['aggregate']['agents_ok'], 5)
        self.assertTrue(summary_a['aggregate']['has_any_data'])
        self.assertTrue(summary_b['aggregate']['has_any_data'])
        self.assertEqual(summary_empty['aggregate']['total_tracked_records'], 0)
        self.assertEqual(summary_empty['aggregate']['total_audit_events'], 0)
        self.assertFalse(summary_empty['aggregate']['has_any_data'])
        for name in facade.AGENT_ORDER:
            self.assertEqual(
                summary_empty['agents'][name]['data_state'], 'empty', name)
        self.assertEqual(
            summary_empty['agents']['decision_briefs']['counts']['decisions_total'], 0)
        self.assertEqual(
            summary_empty['agents']['closure_predictor']['counts']
            ['historical_events'], 0)
        self.assertEqual(
            summary_empty['agents']['supplier_chaser']['counts']['chases_total'], 0)

        # Own IDs/labels only; tenant-specific modelled savings units never cross.
        text_a = json.dumps(summary_a, sort_keys=True)
        text_b = json.dumps(summary_b, sort_keys=True)
        text_empty = json.dumps(summary_empty, sort_keys=True)
        self.assertIn(TENANT_A, text_a)
        self.assertNotIn(TENANT_B, text_a)
        self.assertIn(TENANT_B, text_b)
        self.assertNotIn(TENANT_A, text_b)
        self.assertIn(TENANT_EMPTY, text_empty)
        self.assertNotIn(TENANT_A, text_empty)
        self.assertNotIn(TENANT_B, text_empty)
        self.assertIn(UNIT_ALPHA, text_a)
        self.assertNotIn(UNIT_BRAVO, text_a)
        self.assertIn(UNIT_BRAVO, text_b)
        self.assertNotIn(UNIT_ALPHA, text_b)
        self.assertNotIn(UNIT_ALPHA, text_empty)
        self.assertNotIn(UNIT_BRAVO, text_empty)

        # Raw record content and PII/secrets never appear in any facade output.
        combined = '\n'.join((text_a, text_b, text_empty))
        for marker in (*RAW_ALPHA, *RAW_BRAVO, PII_EMAIL, PII_PHONE,
                       SECRET_MARKER, SECRET_TEXT):
            self.assertNotIn(marker, combined, marker)
        self.assertNotIn('synthetic.a510.person', combined)
        self.assertNotIn('400 510 510', combined)
        self.assertNotIn(SENTINEL_MARKER, combined)
        for text in (text_a, text_b, text_empty):
            self.assertIsNone(
                re.search(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}',
                          text))
            self.assertIsNone(re.search(r'https?://|www\.', text))
            self.assertIsNone(re.search(r'\+\d[\d ().-]{7,}\d', text))
            self.assertIsNone(re.search(r'\b\d{9,}\b', text))
            self.assertIsNone(re.search(
                r'(?i)(?:password|passwd|secret|token|cookie|authorization|'
                r'credential|api[_-]?key|private[_-]?key|bearer)\s*[:=]', text))
            self.assertIsNone(re.search(r'pbkdf2_sha256\$', text))

        # Every summarize_agent is tenant-filtered and equals its own section.
        for agent_name in facade.AGENT_ORDER:
            section_a = subject.summarize_agent(
                TENANT_A, agent_name, principal_tenant=TENANT_A)
            section_b = subject.summarize_agent(
                TENANT_B, agent_name, principal_tenant=TENANT_B)
            self.assertEqual(section_a, summary_a['agents'][agent_name])
            self.assertEqual(section_b, summary_b['agents'][agent_name])
            self.assertNotEqual(section_a, section_b)
            for value in (section_a, section_b):
                text = json.dumps(value, sort_keys=True)
                for marker in (*RAW_ALPHA, *RAW_BRAVO, PII_EMAIL, PII_PHONE,
                               SECRET_MARKER, SENTINEL_MARKER):
                    self.assertNotIn(marker, text, marker)
            with self.assertRaises(facade.AgentFacadeNotFoundError) as caught:
                subject.summarize_agent(
                    TENANT_A, agent_name, principal_tenant=TENANT_B)
            self.assertEqual(caught.exception.status, 404)
            self.assertEqual(
                str(caught.exception), 'Tenant agent summary not found')
            self.assertNotIn(TENANT_A, str(caught.exception))
            self.assertNotIn(TENANT_B, str(caught.exception))
        self._assert_state_unchanged(before_snap, before_hash, before_names)

    def test_deterministic_ordering_repeatability_and_no_public_pagination(self):
        with self._open() as subject:
            before_snap = database_snapshot(_SHARED_PATH)
            before_hash = file_sha256(_SHARED_PATH)
            before_names = directory_names(_SHARED_PATH)
            info = subject.facade_info()
            self.assertEqual(info['agent_order'], list(facade.AGENT_ORDER))
            self.assertEqual(info['agent_count'], 5)
            self.assertEqual(subject.agent_names(), list(facade.AGENT_ORDER))
            self.assertEqual(facade.PilotAgentFacade.AGENT_ORDER,
                             facade.AGENT_ORDER)
            self.assertEqual(facade.AGENTS, facade.AGENT_ORDER)

            summary_one = subject.tenant_summary(
                TENANT_A, principal_tenant=TENANT_A, at=FACADE_NOW)
            summary_two = subject.tenant_summary(
                TENANT_A, principal_tenant=TENANT_A, at=FACADE_NOW)
            summary_from_clock = subject.summary(TENANT_A)
            self.assertEqual(summary_one, summary_two)
            self.assertEqual(summary_one, summary_from_clock)
            self.assertEqual(
                json.dumps(summary_one, sort_keys=True),
                json.dumps(summary_two, sort_keys=True))
            self.assertEqual(summary_one['agent_order'],
                             list(facade.AGENT_ORDER))
            self.assertEqual(list(summary_one['agents']),
                             list(facade.AGENT_ORDER))
            self.assertEqual(list(summary_one['per_agent_status']),
                             list(facade.AGENT_ORDER))
            self.assertEqual(list(summary_one['per_agent_data_state']),
                             list(facade.AGENT_ORDER))
            self.assertEqual(
                summary_one['evaluated_at'],
                FACADE_NOW.isoformat(timespec='microseconds'))
            self.assertTrue(summary_one['read_only'])
            self.assertFalse(summary_one['mutation_performed'])
            self.assertFalse(summary_one['network_used'])
            self.assertFalse(summary_one['llm_used'])
            self.assertEqual(summary_one['external_calls'], 0)
            self.assertTrue(summary_one['synthetic_only'])
            self.assertTrue(summary_one['modelled_and_measured_labels_preserved'])
            self.assertTrue(summary_one['not_yet_ready_for_pilots'])

            # Agent sections are order-independent and match the summary.
            forward = {
                name: subject.summarize_agent(TENANT_A, name)
                for name in facade.AGENT_ORDER
            }
            reverse = {
                name: subject.summarize_agent(TENANT_A, name)
                for name in reversed(facade.AGENT_ORDER)
            }
            for name in facade.AGENT_ORDER:
                self.assertEqual(forward[name], summary_one['agents'][name])
                self.assertEqual(reverse[name], forward[name])
                self.assertEqual(
                    json.dumps(forward[name], sort_keys=True),
                    json.dumps(reverse[name], sort_keys=True))

            # No public pagination/ordering knobs are offered; deterministic
            # traversal is via fixed agent_order and repeated identical output.
            summary_params = set(inspect.signature(
                facade.PilotAgentFacade.tenant_summary).parameters)
            agent_params = set(inspect.signature(
                facade.PilotAgentFacade.summarize_agent).parameters)
            self.assertEqual(
                summary_params, {'self', 'tenant_id', 'principal_tenant', 'at'})
            self.assertEqual(
                agent_params,
                {'self', 'tenant_id', 'agent_name', 'principal_tenant', 'at'})
            for params in (summary_params, agent_params):
                for forbidden in ('limit', 'offset', 'page', 'page_size',
                                  'cursor', 'order', 'order_by'):
                    self.assertNotIn(forbidden, params)

            # Static helpers do not touch state; reopening gives identical output.
            before_info = subject.facade_info()
            self.assertEqual(subject.facade_info(), before_info)
            self.assertEqual(subject.agent_names(), list(facade.AGENT_ORDER))
            self._assert_state_unchanged(
                before_snap, before_hash, before_names)

        with self._open() as reopened:
            self.assertEqual(
                reopened.tenant_summary(TENANT_A), summary_one)
            self.assertEqual(
                reopened.tenant_summary(TENANT_A),
                summary_two)
            self._assert_state_unchanged(
                before_snap, before_hash, before_names)
            self.assertTrue(reopened.facade_info()['read_only'])
            self.assertEqual(reopened.facade_info(), before_info)


if __name__ == '__main__':
    unittest.main()
