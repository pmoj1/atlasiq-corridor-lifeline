"""A532 pilot onboarding end-to-end gate proof.

Synthetic private SQLite fixtures and fixed clocks only; no real customers,
roads, suppliers, contacts, secrets, network, provider/LLM, email or external
calls. **NOT YET READY FOR PILOTS** retained.

Integrates the existing read-only A525 operator summary composer (which itself
composes A504 facade, A520 agent health and A521 central tenant audit mirror
verification) with A529 agent-stores backup/restore via
``pilot_backup.backup_pilot_data`` / ``restore_pilot_data`` on synthetic tenant
onboarding data seeded across the five agent stores and mirror. Proves tenant
isolation, secret-like/PII/free-text values never echoed in summaries, health,
mirror verification/details, backup receipts/manifests or restore receipts,
and deterministic repeat reads before/after backup/restore.
"""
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
from corridor_lifeline import pilot_decision_briefs as decisions
from corridor_lifeline import pilot_operator_summary as operator
from corridor_lifeline import pilot_signal_watcher as signals
from corridor_lifeline import pilot_supplier_chaser as chaser
from corridor_lifeline import pilot_tenant_audit_mirror as mirror
from corridor_lifeline.pilot_backup import (
    MANIFEST_FORMAT,
    MANIFEST_NAME,
    backup_pilot_data,
    restore_pilot_data,
)
from corridor_lifeline.sqlite_backup import verify_database
from corridor_lifeline.tenant_auth import TenantAuthStore

UTC = timezone.utc
T0 = datetime(2026, 12, 23, 3, 45, tzinfo=UTC)
READ_NOW = T0 + timedelta(hours=5)
ACTOR = 'synthetic-a532-operator'
EMAIL_A = 'synthetic-a532-alpha@example.invalid'
EMAIL_B = 'synthetic-a532-bravo@example.invalid'
PASSWORD_A = 'synthetic-a532-alpha-password-1'
PASSWORD_B = 'synthetic-a532-bravo-password-2'
SECRET_MARKER = 'SYNTHETIC-A532-SECRET-MARKER-4d7'
SECRET_TEXT = 'token=' + SECRET_MARKER
PII_EMAIL = 'sentinel.a532.person@example.invalid'
PII_PHONE = '+61 400 532 532'
PII_URL = 'https://example.invalid/a532-private'
FREE_TEXT = 'SYNTHETIC-A532-FREE-TEXT-MARKER'
RAW_ALPHA = (
    'RAW-A532-ALPHA-NOTICE',
    'RAW-A532-ALPHA-CORRIDOR',
    'RAW-A532-ALPHA-RULE',
    'RAW-A532-ALPHA-VEHICLE',
    'RAW-A532-ALPHA-ROUTE',
    'RAW-A532-ALPHA-DOC',
    'RAW-A532-ALPHA-SITE',
    'RAW-A532-ALPHA-SIGNAL',
    'RAW-A532-ALPHA-MOVE',
    'RAW-A532-ALPHA-CLOSURE',
    'RAW-A532-ALPHA-DRAFT-BODY',
    'RAW-A532-ALPHA-RESPONSE-NOTE',
    'RAW-A532-ALPHA-SUPPLIER',
    'RAW-A532-ALPHA-DOCKET',
    'RAW-A532-ALPHA-SUBJECT',
    'RAW-A532-ALPHA-MIRROR-1',
    'RAW-A532-ALPHA-MIRROR-2',
)
RAW_BRAVO = (
    'RAW-A532-BRAVO-NOTICE',
    'RAW-A532-BRAVO-CORRIDOR',
    'RAW-A532-BRAVO-RULE',
    'RAW-A532-BRAVO-VEHICLE',
    'RAW-A532-BRAVO-ROUTE',
    'RAW-A532-BRAVO-SIGNAL',
    'RAW-A532-BRAVO-MOVE',
    'RAW-A532-BRAVO-SUPPLIER',
    'RAW-A532-BRAVO-DOCKET',
    'RAW-A532-BRAVO-SUBJECT',
)
SENTINELS = (
    SECRET_MARKER, SECRET_TEXT, PII_EMAIL, PII_PHONE, PII_URL, FREE_TEXT,
    PASSWORD_A, PASSWORD_B, EMAIL_A, EMAIL_B,
)

_FIXTURE = None


class FakeClock:
    def __init__(self, value):
        self.value = value

    def __call__(self):
        return self.value


def iso(value):
    return value.astimezone(timezone.utc).isoformat(timespec='seconds')


def directory_hash_snapshot(directory):
    directory = Path(directory)
    result = {}
    if not directory.exists():
        return result
    for path in sorted(directory.rglob('*')):
        if path.is_file():
            result[str(path.relative_to(directory))] = hashlib.sha256(
                path.read_bytes()).hexdigest()
    return result


def database_rows(path, tables=None):
    uri = Path(path).resolve().as_uri() + '?mode=ro'
    connection = sqlite3.connect(uri, uri=True)
    try:
        names = tables if tables is not None else [
            row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()]
        return {
            table: [tuple(row) for row in connection.execute(
                f'SELECT * FROM "{table}" ORDER BY 1').fetchall()]
            for table in names
        }
    finally:
        connection.close()


def decision_inputs(tag):
    return {
        'signal': {
            'code': 'synthetic_warning',
            'label': f'{tag}-SIGNAL',
            'site_id': f'{tag.lower()}-site-001',
            'observed_at': T0 - timedelta(minutes=15),
            'severity': 'high',
            'source_label': 'synthetic',
        },
        'forecast': {
            'model_label': 'synthetic_runway_model_v1',
            'p50_hours': 7.0,
            'p80_hours': 10.4,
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


def seed_onboarding_data(root):
    data_dir = Path(root) / 'live-data'
    data_dir.mkdir(mode=0o700)
    auth_path = data_dir / 'auth.sqlite3'
    auth = TenantAuthStore(str(auth_path), iterations=1000)
    try:
        tenant_a = auth.create_tenant('Synthetic A532 Alpha Operator')
        tenant_b = auth.create_tenant('Synthetic A532 Bravo Operator')
        tenant_empty = auth.create_tenant('Synthetic A532 Empty Operator')
        auth.create_user(tenant_a, EMAIL_A, PASSWORD_A, 'admin')
        auth.create_user(tenant_b, EMAIL_B, PASSWORD_B, 'admin')
        token_a, principal_a = auth.authenticate(EMAIL_A, PASSWORD_A)
        token_b, principal_b = auth.authenticate(EMAIL_B, PASSWORD_B)
        assert principal_a['tenant_id'] == tenant_a
        assert principal_b['tenant_id'] == tenant_b
        assert token_a and token_b
    finally:
        auth.close()
    # Synthetic sentinel in an unrelated auth table: backup receipts/manifests
    # and all read outputs must never echo it; raw DB copies are byte backups.
    connection = sqlite3.connect(str(auth_path))
    try:
        connection.execute(
            'CREATE TABLE a532_auth_sentinel ('
            'marker TEXT NOT NULL, contact TEXT NOT NULL)')
        connection.execute(
            'INSERT INTO a532_auth_sentinel(marker, contact) VALUES(?,?)',
            (SECRET_TEXT, PII_EMAIL))
        connection.commit()
    finally:
        connection.close()

    pilot_path = data_dir / 'pilot.sqlite3'
    clock = FakeClock(T0)
    watcher_store = signals.PilotSignalWatcherRegistry(pilot_path, now=clock)
    access_store = access.PilotAccessAgent(pilot_path, now=clock)
    decision_store = decisions.PilotDecisionBriefsRegistry(
        pilot_path, now=clock)
    predictor_store = predictor.PilotClosurePredictorStore(
        pilot_path, now=clock)
    chase_store = chaser.PilotSupplierChaserStore(pilot_path, now=clock)
    mirror_store = mirror.PilotTenantAuditMirror(pilot_path, now=clock)
    try:
        watcher_store.ingest_deterministic(
            tenant_a, 'unstructured_notice', {
                'source_id': 'RAW-A532-ALPHA-NOTICE',
                'title': 'RAW-A532-ALPHA-NOTICE',
                'corridor_label': 'RAW-A532-ALPHA-CORRIDOR',
                'text': (
                    'RAW-A532-ALPHA-NOTICE escorted-only movement and '
                    'shoulder scouring synthetic fixture'),
                'observed_at': iso(T0 - timedelta(hours=1)),
                'severity': 'warning',
            }, source_label='synthetic_fixture',
            licence_label='synthetic_test_only', actor=ACTOR, at=T0)
        for index in (1, 2):
            watcher_store.ingest_deterministic(
                tenant_b, 'unstructured_notice', {
                    'source_id': f'RAW-A532-BRAVO-NOTICE-{index}',
                    'title': f'RAW-A532-BRAVO-NOTICE {index}',
                    'corridor_label': 'RAW-A532-BRAVO-CORRIDOR',
                    'text': (
                        f'RAW-A532-BRAVO-NOTICE {index} synthetic fixture '
                        'notice for tenant B only'),
                    'observed_at': iso(T0 - timedelta(hours=1)),
                    'severity': 'warning',
                }, source_label='synthetic_fixture',
                licence_label='synthetic_test_only', actor=ACTOR,
                at=T0 + timedelta(seconds=index))

        access_store.create_rule(
            tenant_a, rule_label='RAW-A532-ALPHA-RULE',
            vehicle_combination='RAW-A532-ALPHA-VEHICLE',
            route_label='RAW-A532-ALPHA-ROUTE', effect='allow',
            conditions={'escort_required': False},
            required_documents=['RAW-A532-ALPHA-DOC'], actor=ACTOR, at=T0)
        access_store.record_route_readiness(
            tenant_a, site_label='RAW-A532-ALPHA-SITE',
            corridor_label='RAW-A532-ALPHA-CORRIDOR',
            route_label='RAW-A532-ALPHA-ROUTE', route_role='alternate',
            status='ready', actor=ACTOR, at=T0)
        access_store.record_operating_conditions(
            tenant_a, '2026-12-21',
            {'escort_required': False, 'weather_alert': 'none',
             'contact_note': f'{PII_EMAIL} {PII_PHONE} {FREE_TEXT}'},
            site_label='RAW-A532-ALPHA-SITE',
            corridor_label='RAW-A532-ALPHA-CORRIDOR', actor=ACTOR, at=T0)
        access_store.create_rule(
            tenant_b, rule_label='RAW-A532-BRAVO-RULE',
            vehicle_combination='RAW-A532-BRAVO-VEHICLE',
            route_label='RAW-A532-BRAVO-ROUTE', effect='deny',
            conditions={}, actor=ACTOR, at=T0)

        proposed_a = decision_store.propose_decision(
            tenant_a, actor=ACTOR, at=T0,
            **decision_inputs('RAW-A532-ALPHA'))
        decision_id_a = proposed_a['decision_id']
        decision_store.approve_decision(
            tenant_a, decision_id_a, actor='synthetic-approver',
            at=T0 + timedelta(hours=1))
        decision_store.execute_decision(
            tenant_a, decision_id_a, actor='synthetic-executor',
            at=T0 + timedelta(hours=2))
        decision_store.log_outcome(
            tenant_a, decision_id_a,
            predicted={'hours_gained': 2.0, 'cost': 10.0},
            actual={'hours_gained': 3.0, 'cost': 8.0},
            savings={
                'modelled': {
                    'amount': 100.0, 'unit_label': 'synthetic_aud'},
                'measured': {
                    'amount': 80.0, 'unit_label': 'synthetic_aud'},
            },
            actor=ACTOR, at=T0 + timedelta(hours=3))
        decision_store.propose_decision(
            tenant_b, actor=ACTOR, at=T0,
            **decision_inputs('RAW-A532-BRAVO'))

        predictor_store.create_historical_event(
            tenant_a, corridor_label='RAW-A532-ALPHA-CLOSURE',
            duration_hours=4.0, actor=ACTOR, at=T0 - timedelta(days=1))
        prediction_a = predictor_store.create_prediction_snapshot(
            tenant_a, corridor_label='RAW-A532-ALPHA-CLOSURE',
            runway_hours=5.0, actor=ACTOR, at=T0 - timedelta(hours=12))
        predictor_store.record_prediction_outcome(
            tenant_a, prediction_a['prediction_id'], actual_breach=True,
            actual_duration_hours=6.0, actor=ACTOR,
            at=T0 - timedelta(hours=6))
        predictor_store.create_historical_event(
            tenant_b, corridor_label='RAW-A532-BRAVO-CLOSURE',
            duration_hours=8.0, actor=ACTOR, at=T0 - timedelta(days=1))

        chase_a = chase_store.create_chase(
            tenant_a, supplier_id='sup_' + 'a' * 24,
            supplier_label='RAW-A532-ALPHA-SUPPLIER',
            docket_reference='RAW-A532-ALPHA-DOCKET',
            subject_label='RAW-A532-ALPHA-SUBJECT',
            chase_due_at=T0 + timedelta(hours=4),
            escalation_due_at=T0 + timedelta(hours=6),
            eta_at=T0 + timedelta(hours=8), actor=ACTOR, at=T0)['chase']
        draft_a = chase_store.create_draft(
            tenant_a, chase_a['chase_id'],
            body=(
                f'RAW-A532-ALPHA-DRAFT-BODY {PII_EMAIL} {PII_PHONE} '
                f'{FREE_TEXT}'),
            actor=ACTOR, at=T0 + timedelta(minutes=10))['draft']
        chase_store.approve_draft(
            tenant_a, draft_a['draft_id'],
            approved_by='Synthetic Human Approver',
            at=T0 + timedelta(minutes=20))
        chase_store.record_response(
            tenant_a, chase_a['chase_id'], response_status='docket_provided',
            note=(
                f'RAW-A532-ALPHA-RESPONSE-NOTE {PII_EMAIL} {PII_PHONE} '
                f'{FREE_TEXT}'),
            actor=ACTOR, at=T0 + timedelta(minutes=30))
        chase_store.create_chase(
            tenant_b, supplier_id='sup_' + 'b' * 24,
            supplier_label='RAW-A532-BRAVO-SUPPLIER',
            docket_reference='RAW-A532-BRAVO-DOCKET',
            subject_label='RAW-A532-BRAVO-SUBJECT',
            chase_due_at=T0 + timedelta(hours=4),
            escalation_due_at=T0 + timedelta(hours=6),
            actor=ACTOR, at=T0)

        mirror_store.append_event(
            tenant_a, source_module='pilot_signal_watcher',
            source_event_id='1', action='state_changed', actor=ACTOR,
            at=T0, detail={
                'from_state': 'detected',
                'to_state': 'active',
                'token': SECRET_MARKER,
                'contact': PII_EMAIL,
                'phone': PII_PHONE,
                'note': FREE_TEXT,
                'safe_label': 'RAW-A532-ALPHA-MIRROR-1',
            })
        mirror_store.append_event(
            tenant_a, source_module='pilot_decision_briefs',
            source_event_id='2', action='decision_proposed', actor=ACTOR,
            at=T0 + timedelta(seconds=1),
            detail={'status': 'proposed',
                    'safe_label': 'RAW-A532-ALPHA-MIRROR-2'})
        mirror_store.append_event(
            tenant_b, source_module='pilot_signal_watcher',
            source_event_id='1', action='state_changed', actor=ACTOR,
            at=T0 + timedelta(seconds=2),
            detail={'status': 'detected'})
    finally:
        for store in (mirror_store, chase_store, predictor_store,
                      decision_store, access_store, watcher_store):
            store.close()

    # Minimal runtime tables keep A520 runtime explicitly degraded/unscoped.
    connection = sqlite3.connect(str(pilot_path))
    try:
        for table in ('pilot_agent_runs', 'pilot_agent_events',
                      'pilot_agent_approvals'):
            connection.execute(
                f'CREATE TABLE IF NOT EXISTS {table} (id INTEGER)')
        connection.commit()
    finally:
        connection.close()

    return {
        'data_dir': data_dir,
        'auth_path': auth_path,
        'pilot_path': pilot_path,
        'tenant_a': tenant_a,
        'tenant_b': tenant_b,
        'tenant_empty': tenant_empty,
        'principal_a': principal_a,
        'principal_b': principal_b,
    }


def setUpModule():
    global _FIXTURE
    _tmp = tempfile.TemporaryDirectory(prefix='a532-onboarding-e2e-')
    _FIXTURE = seed_onboarding_data(Path(_tmp.name))
    _FIXTURE['tmp'] = _tmp


def tearDownModule():
    _FIXTURE['tmp'].cleanup()


def read_views(pilot_path):
    composer = operator.PilotOperatorSummaryComposer(
        str(pilot_path), now=FakeClock(READ_NOW))
    try:
        summaries = {
            tenant: composer.tenant_summary(
                tenant, principal_tenant=tenant)
            for tenant in (
                _FIXTURE['tenant_a'], _FIXTURE['tenant_b'],
                _FIXTURE['tenant_empty'])
        }
    finally:
        composer.close()
    health_agg = health.PilotAgentHealthAggregator(
        str(pilot_path), now=FakeClock(READ_NOW))
    mirrors = mirror.PilotTenantAuditMirror(
        str(pilot_path), now=FakeClock(READ_NOW))
    try:
        health_views = {
            tenant: health_agg.tenant_health(tenant, at=READ_NOW)
            for tenant in (
                _FIXTURE['tenant_a'], _FIXTURE['tenant_b'],
                _FIXTURE['tenant_empty'])
        }
        verify_views = {
            tenant: mirrors.verify_chain(tenant)
            for tenant in (
                _FIXTURE['tenant_a'], _FIXTURE['tenant_b'],
                _FIXTURE['tenant_empty'])
        }
        detail_a = mirrors.get_source_event(
            _FIXTURE['tenant_a'], 'pilot_signal_watcher', '1')
        detail_b = mirrors.get_source_event(
            _FIXTURE['tenant_b'], 'pilot_signal_watcher', '1')
        events_a = mirrors.list_events(_FIXTURE['tenant_a'])
        events_b = mirrors.list_events(_FIXTURE['tenant_b'])
    finally:
        mirrors.close()
        health_agg.close()
    return {
        'summaries': summaries,
        'health': health_views,
        'verify': verify_views,
        'detail_a': detail_a,
        'detail_b': detail_b,
        'events_a': events_a,
        'events_b': events_b,
    }


class OnboardingOperatorE2EGateTests(unittest.TestCase):
    def assert_no_sentinels(self, value, extra=(), *, raw=True):
        text = value if isinstance(value, str) else json.dumps(
            value, sort_keys=True, allow_nan=False, default=str)
        markers = (*SENTINELS, *extra)
        if raw:
            markers = (*markers, *RAW_ALPHA, *RAW_BRAVO)
        for marker in markers:
            self.assertNotIn(marker, text, marker)
        for marker in (
                'Traceback', 'OperationalError',
                str(_FIXTURE['tmp'].name)):
            self.assertNotIn(marker, text, marker)

    def assert_own_only(self, value, tenant, foreign_tenant, foreign_markers):
        text = value if isinstance(value, str) else json.dumps(
            value, sort_keys=True, default=str)
        self.assertNotIn(foreign_tenant, text)
        for marker in foreign_markers:
            self.assertNotIn(marker, text, marker)

    def test_operator_summary_health_mirror_onboarding_isolation_and_determinism(self):
        fixture = _FIXTURE
        data_dir = fixture['data_dir']
        pilot = fixture['pilot_path']
        before_files = directory_hash_snapshot(data_dir)
        before_pilot_rows = database_rows(pilot)
        views = read_views(pilot)
        summaries = views['summaries']
        tenant_a = fixture['tenant_a']
        tenant_b = fixture['tenant_b']
        tenant_empty = fixture['tenant_empty']
        summary_a = summaries[tenant_a]
        summary_b = summaries[tenant_b]
        summary_empty = summaries[tenant_empty]

        # Structure/flags/labels and embedded health/audit sections.
        for tenant, summary in summaries.items():
            self.assertEqual(summary['format'], operator.SUMMARY_FORMAT)
            self.assertEqual(summary['version'], operator.SUMMARY_VERSION)
            self.assertEqual(summary['tenant_id'], tenant)
            self.assertEqual(summary['evaluated_at'],
                             READ_NOW.isoformat(timespec='microseconds'))
            self.assertEqual(summary['section_order'],
                             list(operator.SECTION_ORDER))
            self.assertEqual(list(summary['sections']),
                             list(operator.SECTION_ORDER))
            self.assertTrue(summary['read_only'])
            self.assertFalse(summary['mutation_performed'])
            self.assertEqual(summary['external_calls'], 0)
            self.assertFalse(summary['network_used'])
            self.assertFalse(summary['llm_used'])
            self.assertTrue(summary['synthetic_only'])
            self.assertTrue(summary['modelled_labels_preserved'])
            self.assertFalse(summary['pilot_ready'])
            self.assertTrue(summary['not_yet_ready_for_pilots'])
            self.assertEqual(
                summary['sections']['health']['summary'],
                views['health'][tenant])
            verify = views['verify'][tenant]
            audit = summary['sections']['audit_integrity']
            self.assertEqual(audit['ok'], verify['ok'])
            self.assertEqual(audit['checked'], verify['checked'])
            self.assertEqual(audit['broken_at'], verify['broken_at'])
            self.assertFalse(audit['tamper_detected'])
            self.assertEqual(audit['status'], 'verified')
            self.assertEqual(summary['sections']['agents']['status'], 'ok')
            self.assertEqual(summary['sections']['agents']['summary'][
                'tenant_id'], tenant)

        self.assertEqual(summary_a['overall_status'], 'degraded')
        self.assertEqual(summary_b['overall_status'], 'degraded')
        self.assertEqual(summary_empty['overall_status'], 'degraded')
        facade_a = summary_a['sections']['agents']['summary']
        facade_b = summary_b['sections']['agents']['summary']
        facade_empty = summary_empty['sections']['agents']['summary']
        self.assertEqual(facade_a['agent_order'], list(facade.AGENT_ORDER))
        self.assertEqual(facade_a['agents']['signal_watcher']['counts'][
            'signals_total'], 1)
        self.assertEqual(facade_a['agents']['access_agent']['counts'], {
            'rules_total': 1,
            'route_readiness_snapshots': 1,
            'operating_condition_snapshots': 1,
            'clearances_total': 0,
            'permit_pack_drafts': 0,
            'audit_events': 3,
        })
        self.assertEqual(facade_a['agents']['decision_briefs']['counts'][
            'by_status']['executed'], 1)
        self.assertEqual(facade_a['agents']['decision_briefs']['savings_summary'][
            'modelled']['by_unit'],
            {'synthetic_aud': {'entry_count': 1, 'total': 100.0}})
        self.assertEqual(facade_a['agents']['decision_briefs']['savings_summary'][
            'measured']['by_unit'],
            {'synthetic_aud': {'entry_count': 1, 'total': 80.0}})
        self.assertFalse(facade_a['agents']['decision_briefs'][
            'savings_summary']['combined_total_returned'])
        self.assertEqual(facade_a['agents']['closure_predictor']['counts'][
            'historical_events'], 1)
        self.assertEqual(facade_a['agents']['supplier_chaser']['counts'][
            'chases_total'], 1)
        self.assertEqual(facade_a['aggregate']['total_tracked_records'], 10)
        self.assertEqual(facade_b['aggregate']['total_tracked_records'], 6)
        self.assertEqual(facade_b['agents']['signal_watcher']['counts'][
            'signals_total'], 2)
        self.assertEqual(facade_empty['aggregate']['total_tracked_records'], 0)
        self.assertFalse(facade_empty['aggregate']['has_any_data'])
        self.assertEqual(summary_a['sections']['health']['counts'], {
            'healthy': 5, 'degraded': 1, 'unavailable': 0})
        self.assertEqual(summary_b['sections']['health']['counts'], {
            'healthy': 2, 'degraded': 4, 'unavailable': 0})
        self.assertEqual(summary_empty['sections']['health']['counts'], {
            'healthy': 0, 'degraded': 6, 'unavailable': 0})
        self.assertEqual(
            summary_a['sections']['health']['summary']['agents'][5]['reason'],
            'runtime_state_not_tenant_scoped')
        self.assertEqual(views['verify'][tenant_a], {
            'ok': True, 'checked': 2, 'broken_at': None, 'reason': None,
            'tenant_id': tenant_a})
        self.assertEqual(views['verify'][tenant_b], {
            'ok': True, 'checked': 1, 'broken_at': None, 'reason': None,
            'tenant_id': tenant_b})
        self.assertEqual(views['verify'][tenant_empty], {
            'ok': True, 'checked': 0, 'broken_at': None, 'reason': None,
            'tenant_id': tenant_empty})

        # Mirror detail redacts secret/PII/free-text values while preserving
        # safe synthetic labels.
        self.assertIsNotNone(views['detail_a'])
        self.assertEqual(views['detail_a']['tenant_id'], tenant_a)
        detail_text = json.dumps(views['detail_a'], sort_keys=True)
        for marker in (SECRET_MARKER, SECRET_TEXT, PII_EMAIL, PII_PHONE,
                       PII_URL, FREE_TEXT):
            self.assertNotIn(marker, detail_text, marker)
        self.assertIn('[REDACTED]', detail_text)
        self.assertIn('RAW-A532-ALPHA-MIRROR-1', detail_text)
        self.assertEqual(views['detail_a']['detail']['safe_label'],
                         'RAW-A532-ALPHA-MIRROR-1')
        self.assertEqual(views['events_a']['total'], 2)
        self.assertEqual(views['events_b']['total'], 1)

        # Tenant isolation across all three read pieces and no echo.
        self.assert_own_only(summary_a, tenant_a, tenant_b, RAW_BRAVO)
        self.assert_own_only(summary_a, tenant_a, tenant_empty, ())
        self.assert_own_only(summary_b, tenant_b, tenant_a, RAW_ALPHA)
        self.assert_own_only(summary_empty, tenant_empty, tenant_a, RAW_ALPHA)
        self.assert_own_only(summary_empty, tenant_empty, tenant_b, RAW_BRAVO)
        self.assert_own_only(views['health'][tenant_a], tenant_a, tenant_b,
                             RAW_BRAVO)
        self.assert_own_only(views['health'][tenant_b], tenant_b, tenant_a,
                             RAW_ALPHA)
        self.assert_own_only(views['verify'][tenant_a], tenant_a, tenant_b, ())
        self.assert_own_only(views['verify'][tenant_b], tenant_b, tenant_a, ())
        self.assert_own_only(views['detail_a'], tenant_a, tenant_b, RAW_BRAVO)
        self.assert_own_only(views['detail_b'], tenant_b, tenant_a, RAW_ALPHA)
        for value in (
                *summaries.values(), *views['health'].values(),
                *views['verify'].values()):
            self.assert_no_sentinels(value)
        for value in (views['detail_a'], views['detail_b'],
                      views['events_a'], views['events_b']):
            self.assert_no_sentinels(value, raw=False)
        # Own raw labels are not exposed by summary/health/mirror-read APIs
        # either (counts/status/labels only; mirror detail keeps only safe_label).
        for value in (*summaries.values(), *views['health'].values(),
                      *views['verify'].values()):
            self.assert_no_sentinels(value, (*RAW_ALPHA, *RAW_BRAVO))

        # Deterministic repeat reads (direct + composer aliases + fresh pair).
        views_repeat = read_views(pilot)
        self.assertEqual(views_repeat['summaries'], summaries)
        self.assertEqual(views_repeat['health'], views['health'])
        self.assertEqual(views_repeat['verify'], views['verify'])
        self.assertEqual(views_repeat['detail_a'], views['detail_a'])
        self.assertEqual(json.dumps(views_repeat, sort_keys=True),
                         json.dumps(views, sort_keys=True))
        composer = operator.PilotOperatorSummaryComposer(
            str(pilot), now=FakeClock(READ_NOW))
        try:
            self.assertEqual(
                composer.summary(tenant_a, principal_tenant=tenant_a),
                summary_a)
            self.assertEqual(
                composer.operator_summary(tenant_b, principal_tenant=tenant_b),
                summary_b)
        finally:
            composer.close()

        # Read views did not mutate stores/files.
        self.assertEqual(directory_hash_snapshot(data_dir), before_files)
        self.assertEqual(database_rows(pilot), before_pilot_rows)

    def test_agent_stores_backup_restore_preserves_summary_health_mirror_and_isolation(self):
        fixture = _FIXTURE
        data_dir = fixture['data_dir']
        pilot = fixture['pilot_path']
        tenant_a = fixture['tenant_a']
        tenant_b = fixture['tenant_b']
        tenant_empty = fixture['tenant_empty']
        live_views = read_views(pilot)
        live_views_repeat = read_views(pilot)
        self.assertEqual(live_views, live_views_repeat)
        live_before = directory_hash_snapshot(data_dir)
        live_rows_before = database_rows(pilot)

        with tempfile.TemporaryDirectory(prefix='a532-backup-') as tmp:
            root = Path(tmp)
            backup_one = root / 'snapshot-one'
            backup_two = root / 'snapshot-two'
            receipt_one = backup_pilot_data(str(data_dir), str(backup_one))
            receipt_two = backup_pilot_data(str(data_dir), str(backup_two))
            self.assertFalse(receipt_one['encrypted'])
            self.assertEqual(receipt_one['manifest'], MANIFEST_NAME)
            self.assertEqual(set(receipt_one['files']),
                             {'auth.sqlite3', 'pilot.sqlite3'})
            for name, entry in receipt_one['files'].items():
                self.assertEqual(entry['integrity'], 'ok')
                self.assertRegex(entry['sha256'], r'^[0-9a-f]{64}$')
                self.assertEqual(
                    (backup_one / name).stat().st_mode & 0o777, 0o600)
                self.assertEqual(
                    hashlib.sha256((backup_one / name).read_bytes()).hexdigest(),
                    entry['sha256'])
            manifest_text = (backup_one / MANIFEST_NAME).read_text()
            manifest = json.loads(manifest_text)
            self.assertEqual(manifest['format'], MANIFEST_FORMAT)
            self.assertFalse(manifest['encrypted'])
            self.assertEqual(set(manifest['files']),
                             {'auth.sqlite3', 'pilot.sqlite3'})
            self.assertEqual(receipt_two['files'], receipt_one['files'])
            for artefact in (receipt_one, receipt_two, manifest_text):
                self.assert_no_sentinels(artefact)
            # Backup did not mutate live data files.
            self.assertEqual(directory_hash_snapshot(data_dir), live_before)

            target_one = root / 'restore-one'
            target_two = root / 'restore-two'
            restored_one = restore_pilot_data(
                str(backup_one), str(target_one))
            restored_two = restore_pilot_data(
                str(backup_two), str(target_two))
            self.assertFalse(restored_one['encrypted'])
            self.assertEqual(restored_one['files'], receipt_one['files'])
            self.assertEqual(restored_two['files'], restored_one['files'])
            self.assert_no_sentinels(restored_one)
            self.assert_no_sentinels(restored_two)
            for target, restored in ((target_one, restored_one),
                                     (target_two, restored_two)):
                for name in ('auth.sqlite3', 'pilot.sqlite3'):
                    dest = target / name
                    self.assertEqual(dest.stat().st_mode & 0o777, 0o600)
                    self.assertEqual(
                        hashlib.sha256(dest.read_bytes()).hexdigest(),
                        restored['files'][name]['sha256'])
                    self.assertEqual(
                        verify_database(dest)['integrity'], 'ok')

            restored_pilot = target_one / 'pilot.sqlite3'
            restored_before = directory_hash_snapshot(target_one)
            restored_views = read_views(restored_pilot)
            restored_views_repeat = read_views(restored_pilot)
            self.assertEqual(restored_views, restored_views_repeat)
            self.assertEqual(restored_views, live_views)
            self.assertEqual(
                json.dumps(restored_views, sort_keys=True),
                json.dumps(live_views, sort_keys=True))
            self.assertEqual(directory_hash_snapshot(target_one),
                             restored_before)
            self.assertEqual(directory_hash_snapshot(data_dir), live_before)
            self.assertEqual(database_rows(pilot), live_rows_before)
            # Restored tenant isolation and no echoes hold identically.
            summary_a = restored_views['summaries'][tenant_a]
            summary_b = restored_views['summaries'][tenant_b]
            summary_empty = restored_views['summaries'][tenant_empty]
            self.assert_own_only(summary_a, tenant_a, tenant_b, RAW_BRAVO)
            self.assert_own_only(summary_b, tenant_b, tenant_a, RAW_ALPHA)
            self.assert_own_only(summary_empty, tenant_empty, tenant_a,
                                 RAW_ALPHA)
            self.assertEqual(summary_a['sections']['audit_integrity'][
                'status'], 'verified')
            self.assertEqual(summary_a['sections']['audit_integrity'][
                'checked'], 2)
            self.assertEqual(summary_b['sections']['audit_integrity'][
                'checked'], 1)
            self.assertEqual(restored_views['detail_b']['tenant_id'], tenant_b)
            for value in (
                    *restored_views['summaries'].values(),
                    *restored_views['health'].values(),
                    *restored_views['verify'].values()):
                self.assert_no_sentinels(value)
            for value in (restored_views['detail_a'],
                          restored_views['detail_b'],
                          restored_views['events_a'],
                          restored_views['events_b']):
                self.assert_no_sentinels(value, raw=False)
            # Backups/restores of unchanged live data are deterministic; no
            # raw backup DB bytes are expected to be secret-free (unencrypted
            # copy by design), but receipts/manifests/read outputs are.
            self.assertFalse(receipt_one['encrypted'])
            self.assertEqual(restored_one['files'], restored_two['files'])
            self.assertEqual(
                directory_hash_snapshot(target_one),
                directory_hash_snapshot(target_two))

    def test_secret_like_tenant_rejections_do_not_echo_values(self):
        fixture = _FIXTURE
        pilot = fixture['pilot_path']
        composer = operator.PilotOperatorSummaryComposer(
            str(pilot), now=FakeClock(READ_NOW))
        health_agg = health.PilotAgentHealthAggregator(
            str(pilot), now=FakeClock(READ_NOW))
        mirrors = mirror.PilotTenantAuditMirror(
            str(pilot), now=FakeClock(READ_NOW))
        try:
            with self.assertRaises(operator.OperatorSummarySecretError) as caught:
                composer.tenant_summary(SECRET_TEXT)
            self.assertEqual(caught.exception.status, 400)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            with self.assertRaises(operator.OperatorSummarySecretError):
                composer.tenant_summary(
                    fixture['tenant_a'], principal_tenant=SECRET_TEXT)
            with self.assertRaises(health.AgentHealthSecretError) as caught:
                health_agg.tenant_health(SECRET_TEXT)
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
            for bad_tenant in (SECRET_TEXT, PII_EMAIL):
                with self.assertRaises(mirror.AuditMirrorValidationError) as caught:
                    mirrors.verify_chain(bad_tenant)
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
                self.assertNotIn(PII_EMAIL, str(caught.exception))
            with self.assertRaises(mirror.AuditMirrorValidationError):
                mirrors.get_source_event(
                    fixture['tenant_a'], 'token=' + SECRET_MARKER, '1')
            # Stored/returned mirror detail is redacted at ingest.
            entry = mirrors.get_source_event(
                fixture['tenant_a'], 'pilot_signal_watcher', '1')
            self.assert_no_sentinels(entry, raw=False)
            self.assertIn('[REDACTED]', json.dumps(entry, sort_keys=True))
            self.assertEqual(entry['detail']['safe_label'],
                             'RAW-A532-ALPHA-MIRROR-1')
        finally:
            mirrors.close()
            health_agg.close()
            composer.close()


if __name__ == '__main__':
    unittest.main()
