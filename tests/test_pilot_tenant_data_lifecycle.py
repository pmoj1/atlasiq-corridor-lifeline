"""A526 deterministic synthetic tests for pilot tenant data lifecycle.

Temp private SQLite fixtures on SSD only; no real customer/contact/secret/
network/provider/LLM/email/deployment calls. Covers own-tenant deterministic
secret-free export across the five agent stores + audit mirror, cross-tenant
exclusion, transactional idempotent deletion with restored module triggers,
explicit audit-mirror chain tombstone behaviour, missing/corrupt/missing-table/
schema-invalid per-store fail-closed reasons, tombstone tamper verification,
bad inputs/clock/id generator and local-only AST import guard.
"""
import ast
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from corridor_lifeline import pilot_access_agent as access
from corridor_lifeline import pilot_closure_predictor as predictor
from corridor_lifeline import pilot_decision_briefs as decisions
from corridor_lifeline import pilot_signal_watcher as watcher
from corridor_lifeline import pilot_supplier_chaser as chaser
from corridor_lifeline import pilot_tenant_audit_mirror as mirror
from corridor_lifeline import pilot_tenant_data_lifecycle as lifecycle
from corridor_lifeline.pilot_tenant_data_lifecycle import (
    EXPORT_FORMAT,
    EXPORT_VERSION,
    LIFECYCLE_NOTICE,
    MIRROR_LIMIT_NOTICE,
    MIRROR_TABLE,
    PilotTenantDataLifecycle,
    REASON_MIRROR_CHAIN_BROKEN,
    REASON_SCHEMA_INVALID,
    REASON_STORE_CORRUPT,
    REASON_STORE_MISSING,
    REASON_STORE_UNREADABLE,
    REASON_TABLES_MISSING,
    STORE_NAMES,
    STORE_TABLES,
    TOMBSTONE_ID_PATTERN,
    TOMBSTONE_TABLE,
    TenantDataLifecycleError,
    TenantDataLifecycleValidationError,
)

UTC = timezone.utc
T0 = datetime(2026, 12, 23, 2, 45, tzinfo=UTC)
TENANT_A = 'ten_a526_alpha'
TENANT_B = 'ten_a526_beta'
ACTOR = 'synthetic-a526-operator'
SECRET_MARKER = 'SYNTHETIC-A526-SECRET-MARKER'
SECRET_TEXT = 'token=' + SECRET_MARKER
PII_EMAIL = 'sentinel.a526.person@example.invalid'
PII_PHONE = '+61 400 526 526'
PII_URL = 'https://example.invalid/a526-private'
FREE_TEXT = 'SYNTHETIC-A526-FREE-TEXT-MARKER'
TENANT_B_MARKER = 'SYNTHETIC-A526-BETA-PRIVATE'
SENTINELS = (SECRET_MARKER, PII_EMAIL, PII_PHONE, PII_URL, FREE_TEXT)


def iso(value):
    return value.astimezone(UTC).isoformat(timespec='microseconds')


def decision_inputs(prefix):
    measured = T0 - timedelta(hours=2)
    return {
        'signal': {
            'code': 'low_fuel_reserve',
            'label': f'Synthetic {prefix} signal',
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
        'moves': [{
            'code': 'bring_forward',
            'label': 'Synthetic bring forward',
            'modelled_cost': 420.5,
            'modelled_lead_time_hours': 3.0,
            'modelled_hours_gained': 6.5,
            'cost_unit_label': 'synthetic_aud',
        }],
    }


def chase_args(prefix, tenant):
    return {
        'supplier_id': 'sup_' + (('a' if tenant == TENANT_A else 'b') * 24),
        'supplier_label': f'Synthetic Supplier {prefix} {tenant}',
        'docket_reference': f'SYN-DOCKET-{prefix}',
        'subject_label': f'Synthetic Load {prefix}',
        'chase_due_at': T0 + timedelta(hours=2),
        'escalation_due_at': T0 + timedelta(hours=6),
        'eta_at': T0 + timedelta(hours=10),
        'actor': ACTOR,
        'at': T0,
    }


def seed_all(path, *, with_mirror=True):
    """Seed both tenants across five stores (+ optional audit mirror)."""
    watcher_reg = watcher.PilotSignalWatcherRegistry(path, now=lambda: T0)
    access_agent = access.PilotAccessAgent(path, now=lambda: T0)
    decision_store = decisions.PilotDecisionBriefsRegistry(path, now=lambda: T0)
    predictor_store = predictor.PilotClosurePredictorStore(path, now=lambda: T0)
    chase_store = chaser.PilotSupplierChaserStore(path, now=lambda: T0)
    mirror_store = (
        mirror.PilotTenantAuditMirror(path, now=lambda: T0)
        if with_mirror else None)
    try:
        for tenant, prefix in ((TENANT_A, 'a'), (TENANT_B, 'b')):
            marker = TENANT_B_MARKER if tenant == TENANT_B else 'alpha'
            watcher_reg.ingest_deterministic(
                tenant, 'unstructured_notice',
                {'title': f'Synthetic notice {prefix}',
                 'text': f'Escorted-only travel on Brand Highway {prefix}.'},
                corridor_labels=['Brand Highway'],
                source_label=f'Synthetic source {prefix}',
                licence_label='Synthetic licence', actor=ACTOR)
            rule_label = (
                f'Rule {prefix} ' + (PII_EMAIL if tenant == TENANT_A
                                      else marker))
            access_agent.create_rule(
                tenant, rule_label=rule_label,
                vehicle_combination='Synthetic road train',
                route_label='Great Northern Highway', effect='allow',
                conditions={'escort_required': False}, actor=ACTOR, at=T0)
            access_agent.record_route_readiness(
                tenant, site_label=f'Synthetic Site {prefix}',
                corridor_label='Great Northern Highway',
                route_label='Route 1', route_role='alternate',
                status='ready', actor=ACTOR, at=T0)
            access_agent.record_operating_conditions(
                tenant, '2026-12-21',
                {'escort_required': False, 'weather_alert': 'none',
                 'contact_note': (
                     f'{PII_EMAIL} {PII_PHONE} {FREE_TEXT}'
                     if tenant == TENANT_A else marker)},
                site_label=f'Synthetic Site {prefix}',
                corridor_label='Great Northern Highway',
                route_label='Route 1', actor=ACTOR, at=T0)
            access_agent.create_clearance(
                tenant, clearance_label=f'Clearance {prefix}',
                condition_keys=['escort_required'],
                site_label=f'Synthetic Site {prefix}',
                corridor_label='Great Northern Highway',
                route_label='Route 1',
                vehicle_combination='Synthetic road train', actor=ACTOR,
                at=T0)
            access_agent.generate_permit_pack_draft(
                tenant, site_label=f'Synthetic Site {prefix}',
                route_label='Route 1',
                vehicle_combination='Synthetic road train',
                corridor_label='Great Northern Highway',
                conditions={'escort_required': False},
                week_start='2026-12-21',
                required_documents=['Synthetic document'], actor=ACTOR,
                at=T0)
            decision_store.propose_decision(
                tenant, actor=ACTOR, at=T0, **decision_inputs(prefix))
            predictor_store.create_historical_event(
                tenant, corridor_label=f'Corridor {prefix}',
                duration_hours=4, actor=ACTOR, at=T0)
            chase = chase_store.create_chase(
                tenant, **chase_args(prefix, tenant))['chase']
            draft_body = (
                f'Synthetic draft {PII_EMAIL} {PII_PHONE} {FREE_TEXT}'
                if tenant == TENANT_A else f'Synthetic draft {prefix} {marker}')
            chase_store.create_draft(
                tenant, chase['chase_id'], body=draft_body, actor=ACTOR,
                at=T0 + timedelta(minutes=5))
            chase_store.record_response(
                tenant, chase['chase_id'], response_status='delay_notified',
                note=(f'Call {PII_EMAIL} {PII_PHONE} {FREE_TEXT}'
                      if tenant == TENANT_A else f'Synthetic note {marker}'),
                actor=ACTOR, at=T0 + timedelta(minutes=10))
            if mirror_store is not None:
                mirror_store.ingest_event(
                    tenant, {
                        'event_id': 1, 'tenant_id': tenant,
                        'signal_id': 'sig_' + ('1' * 24),
                        'action': 'ingested', 'actor': ACTOR, 'at': iso(T0),
                        'detail': {'safe': f'mirror-{prefix}',
                                   'status': 'detected'},
                    }, source_module='pilot_signal_watcher')
    finally:
        for store in (watcher_reg, access_agent, decision_store,
                      predictor_store, chase_store):
            store.close()
        if mirror_store is not None:
            mirror_store.close()


def table_counts(path, tenant):
    db = sqlite3.connect(str(path))
    counts = {}
    try:
        tables = [
            table for tables in STORE_TABLES.values() for table in tables
        ]
        for table in tables:
            exists = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                (table,)).fetchone()
            if exists:
                counts[table] = int(db.execute(
                    f'SELECT COUNT(*) FROM "{table}" WHERE tenant_id=?',
                    (tenant,)).fetchone()[0])
        if db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                (MIRROR_TABLE,)).fetchone():
            counts[MIRROR_TABLE] = int(db.execute(
                f'SELECT COUNT(*) FROM "{MIRROR_TABLE}" WHERE tenant_id=?',
                (tenant,)).fetchone()[0])
    finally:
        db.close()
    return counts


def all_counts(path):
    results = {}
    for tenant in (TENANT_A, TENANT_B):
        results[tenant] = table_counts(path, tenant)
    return results


class TenantDataLifecycleTests(unittest.TestCase):
    def assert_no_sentinels(self, value):
        text = value if isinstance(value, str) else json.dumps(
            value, sort_keys=True, allow_nan=False, default=str)
        for sentinel in SENTINELS:
            self.assertNotIn(sentinel, text)
        self.assertNotIn(SECRET_TEXT, text)

    def test_export_own_tenant_deterministic_secret_free_and_synthetic(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / 'pilot.sqlite3')
            seed_all(path, with_mirror=True)
            before = all_counts(path)
            lifecycle_store = PilotTenantDataLifecycle(
                path, now=lambda: T0, id_generator=lambda p: p + 'a' * 24)
            first = lifecycle_store.export_tenant(TENANT_A)
            second = lifecycle_store.export_tenant(TENANT_A)
            self.assertEqual(first, second)
            self.assertEqual(json.dumps(first, sort_keys=True),
                             json.dumps(second, sort_keys=True))
            self.assertTrue(first['ok'])
            self.assertEqual(first['errors'], [])
            self.assertEqual(first['format'], EXPORT_FORMAT)
            self.assertEqual(first['version'], EXPORT_VERSION)
            self.assertEqual(first['tenant_id'], TENANT_A)
            self.assertEqual(first['data_basis'],
                             'caller_supplied_synthetic_modelled')
            self.assertTrue(first['modelled_or_synthetic_only'])
            self.assertEqual(first['external_calls'], 0)
            self.assertEqual(first['notice'], LIFECYCLE_NOTICE)
            self.assertRegex(first['bundle_sha256'], r'^[0-9a-f]{64}$')
            self.assertEqual(set(first['stores']), set(STORE_NAMES))
            blob = json.dumps(first, sort_keys=True)
            self.assertIn(TENANT_A, blob)
            self.assertNotIn(TENANT_B, blob)
            self.assertNotIn(TENANT_B_MARKER, blob)
            self.assertNotIn('pilot.sqlite3', blob)
            self.assert_no_sentinels(first)
            # Every exported row belongs to tenant A and counts match stores.
            for store_name in STORE_NAMES:
                section = first['stores'][store_name]
                self.assertEqual(section['status'], 'ok')
                self.assertEqual(
                    set(section['tables']), set(STORE_TABLES[store_name]))
                total = 0
                for table, rows in section['tables'].items():
                    self.assertEqual(len(rows), before[TENANT_A][table])
                    total += len(rows)
                    for row in rows:
                        self.assertEqual(row['tenant_id'], TENANT_A)
                self.assertEqual(section['record_count'], total)
            self.assertIn('[REDACTED]', blob)
            mirror_section = first['audit_mirror']
            self.assertEqual(mirror_section['status'], 'ok')
            self.assertTrue(mirror_section['chain_ok'])
            self.assertEqual(mirror_section['entry_count'],
                             before[TENANT_A][MIRROR_TABLE])
            self.assertEqual(mirror_section['limit_notice'],
                             MIRROR_LIMIT_NOTICE)
            for entry in mirror_section['entries']:
                self.assertIn('mirror_id', entry)
                self.assertIn('detail', entry)
            # Export is read-only: both tenants and chain unchanged.
            self.assertEqual(all_counts(path), before)
            mirror_store = mirror.PilotTenantAuditMirror(path, now=lambda: T0)
            try:
                self.assertTrue(mirror_store.verify_chain(TENANT_A)['ok'])
                self.assertTrue(mirror_store.verify_chain(TENANT_B)['ok'])
            finally:
                mirror_store.close()
            # Tenant B export contains only B records, not A markers.
            export_b = lifecycle_store.export_tenant(TENANT_B)
            self.assertTrue(export_b['ok'])
            self.assertIn(TENANT_B_MARKER, json.dumps(export_b))
            self.assertNotIn(TENANT_A, json.dumps(export_b))
            self.assertNotEqual(first['bundle_sha256'],
                                export_b['bundle_sha256'])

    def test_export_missing_corrupt_partial_and_schema_invalid_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            # Missing database path: fixed per-store reasons, no file created.
            missing = root / 'missing.sqlite3'
            store = PilotTenantDataLifecycle(missing, now=lambda: T0)
            result = store.export_tenant(TENANT_A)
            self.assertFalse(result['ok'])
            self.assertFalse(missing.exists())
            self.assertEqual(result['errors'], [
                {'store': name, 'reason': REASON_STORE_MISSING}
                for name in STORE_NAMES])
            for name in STORE_NAMES:
                self.assertEqual(result['stores'][name]['status'], 'error')
                self.assertEqual(result['stores'][name]['reason'],
                                 REASON_STORE_MISSING)
                self.assertIsNone(result['stores'][name]['record_count'])
            self.assertEqual(result['audit_mirror']['reason'],
                             REASON_STORE_MISSING)
            self.assert_no_sentinels(result)
            self.assertNotIn('missing.sqlite3', json.dumps(result))

            # Corrupt database file: fixed secret-free reason, not raw error.
            corrupt = root / 'corrupt.sqlite3'
            corrupt.write_bytes(b'not a sqlite database at all')
            corrupt_bytes = corrupt.read_bytes()
            store = PilotTenantDataLifecycle(corrupt, now=lambda: T0)
            result = store.export_tenant(TENANT_A)
            self.assertFalse(result['ok'])
            self.assertEqual(result['errors'], [
                {'store': name, 'reason': REASON_STORE_CORRUPT}
                for name in STORE_NAMES])
            for name in STORE_NAMES:
                self.assertEqual(result['stores'][name]['reason'],
                                 REASON_STORE_CORRUPT)
            self.assertNotIn('not a sqlite', json.dumps(result).lower())
            self.assertNotIn('Traceback', json.dumps(result))
            self.assertEqual(corrupt.read_bytes(), corrupt_bytes)

            # Partial DB: watcher-only store works; other four fail closed.
            partial = root / 'partial.sqlite3'
            watcher_reg = watcher.PilotSignalWatcherRegistry(
                str(partial), now=lambda: T0)
            watcher_reg.ingest_deterministic(
                TENANT_A, 'unstructured_notice',
                {'text': 'Escorted-only on Brand Highway.'},
                corridor_labels=['Brand Highway'],
                source_label='Synthetic source',
                licence_label='Synthetic licence', actor=ACTOR)
            watcher_reg.close()
            partial_before = table_counts(partial, TENANT_A)
            store = PilotTenantDataLifecycle(partial, now=lambda: T0)
            result = store.export_tenant(TENANT_A)
            self.assertFalse(result['ok'])
            self.assertEqual(result['stores']['pilot_signal_watcher']['status'],
                             'ok')
            self.assertGreater(
                result['stores']['pilot_signal_watcher']['record_count'], 0)
            for name in STORE_NAMES[1:]:
                self.assertEqual(result['stores'][name]['reason'],
                                 REASON_TABLES_MISSING)
                self.assertIsNone(result['stores'][name]['record_count'])
            self.assertEqual(len(result['errors']), 4)
            self.assertEqual(result['audit_mirror']['status'], 'not_present')
            self.assertEqual(table_counts(partial, TENANT_A), partial_before)

            # Schema-invalid table (missing tenant_id) fails closed per store.
            schema_bad = root / 'schema_bad.sqlite3'
            db = sqlite3.connect(str(schema_bad))
            try:
                for name, tables in STORE_TABLES.items():
                    for table in tables:
                        if table == watcher.SIGNALS_TABLE:
                            db.execute(
                                f'CREATE TABLE "{table}" (not_tenant TEXT)')
                        else:
                            db.execute(
                                f'CREATE TABLE "{table}" (tenant_id TEXT)')
                db.commit()
            finally:
                db.close()
            store = PilotTenantDataLifecycle(schema_bad, now=lambda: T0)
            result = store.export_tenant(TENANT_A)
            self.assertFalse(result['ok'])
            self.assertEqual(result['stores']['pilot_signal_watcher']['reason'],
                             REASON_SCHEMA_INVALID)
            self.assertEqual(result['errors'], [{
                'store': 'pilot_signal_watcher',
                'reason': REASON_SCHEMA_INVALID}])

    def test_delete_removes_only_tenant_tombstones_mirror_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / 'pilot.sqlite3')
            seed_all(path, with_mirror=True)
            before = all_counts(path)
            mirror_store = mirror.PilotTenantAuditMirror(path, now=lambda: T0)
            try:
                a_head = mirror_store.latest_hash(TENANT_A)
                b_head = mirror_store.latest_hash(TENANT_B)
                b_chain_before = mirror_store.verify_chain(TENANT_B)
            finally:
                mirror_store.close()
            db = sqlite3.connect(path)
            trigger_count_before = db.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE type='trigger'"
            ).fetchone()[0]
            db.close()
            ids = iter([
                'tdl_' + '1' * 24, 'tdl_' + '2' * 24,
            ])
            lifecycle_store = PilotTenantDataLifecycle(
                path, now=lambda: T0, id_generator=lambda prefix: next(ids))
            result = lifecycle_store.delete_tenant(TENANT_A)
            self.assertTrue(result['ok'])
            self.assertTrue(result['deleted'])
            self.assertFalse(result['already_deleted'])
            self.assertEqual(result['tenant_id'], TENANT_A)
            self.assertEqual(result['total_deleted'],
                             sum(before[TENANT_A].values()))
            for store_name in STORE_NAMES:
                for table in STORE_TABLES[store_name]:
                    self.assertEqual(
                        result['deleted_counts'][store_name][table],
                        before[TENANT_A][table])
            self.assertEqual(result['audit_mirror']['status'], 'ok')
            self.assertEqual(result['audit_mirror']['mode'],
                             'tombstoned_delete')
            self.assertEqual(
                result['audit_mirror']['deleted_entries'],
                before[TENANT_A][MIRROR_TABLE])
            self.assertEqual(result['audit_mirror']['previous_head_hash'],
                             a_head)
            self.assertEqual(result['audit_mirror']['previous_entry_count'],
                             before[TENANT_A][MIRROR_TABLE])
            self.assertTrue(result['audit_mirror']['chain_verified_before'])
            self.assertEqual(result['audit_mirror']['post_delete_verify'],
                             {'ok': True, 'checked': 0})
            self.assertEqual(result['audit_mirror']['limit_notice'],
                             MIRROR_LIMIT_NOTICE)
            tomb = result['tombstone']
            self.assertIsNotNone(tomb)
            self.assertEqual(tomb['tenant_id'], TENANT_A)
            self.assertRegex(tomb['tombstone_id'], TOMBSTONE_ID_PATTERN)
            self.assertEqual(tomb['revision'], 1)
            self.assertEqual(tomb['total_deleted'],
                             sum(before[TENANT_A].values()))
            self.assertEqual(tomb['mirror_head_hash'], a_head)
            self.assertEqual(tomb['mirror_entry_count'],
                             before[TENANT_A][MIRROR_TABLE])
            self.assertTrue(tomb['tombstone_hash_valid'])
            self.assert_no_sentinels(result)
            self.assertEqual(lifecycle_store.verify_tombstone(TENANT_A), {
                'ok': True, 'present': True, 'reason': None,
                'tombstone_id': tomb['tombstone_id']})
            # Tenant A removed from every five-store table and mirror; B kept.
            after = all_counts(path)
            for table, count in after[TENANT_A].items():
                self.assertEqual(count, 0, table)
            for table, count in after[TENANT_B].items():
                self.assertEqual(count, before[TENANT_B][table], table)
            self.assertGreater(sum(after[TENANT_B].values()), 0)
            self.assertEqual(lifecycle_store.get_tombstone(TENANT_B), None)
            # Triggers restored and module protections still enforced.
            db = sqlite3.connect(path)
            try:
                self.assertEqual(db.execute(
                    "SELECT COUNT(*) FROM sqlite_master "
                    "WHERE type='trigger'").fetchone()[0],
                    trigger_count_before)
                with self.assertRaises(sqlite3.DatabaseError):
                    db.execute(
                        f'DELETE FROM "{chaser.ITEMS_TABLE}" '
                        'WHERE tenant_id=?', (TENANT_B,))
                db.rollback()
                with self.assertRaises(sqlite3.DatabaseError):
                    db.execute(
                        f'UPDATE "{watcher.SIGNALS_TABLE}" SET tenant_id=tenant_id'
                        ' WHERE tenant_id=?', (TENANT_B,))
                db.rollback()
            finally:
                db.close()
            # Mirror chain: A is empty ok (tombstoned), B intact.
            mirror_after = mirror.PilotTenantAuditMirror(path, now=lambda: T0)
            try:
                self.assertEqual(mirror_after.verify_chain(TENANT_A), {
                    'ok': True, 'checked': 0, 'broken_at': None,
                    'reason': None, 'tenant_id': TENANT_A})
                self.assertEqual(mirror_after.latest_hash(TENANT_A), None)
                self.assertEqual(mirror_after.verify_chain(TENANT_B),
                                 b_chain_before)
                self.assertEqual(mirror_after.latest_hash(TENANT_B), b_head)
            finally:
                mirror_after.close()
            # Export after deletion proves A empty + explicit tombstone; B ok.
            export_a = lifecycle_store.export_tenant(TENANT_A)
            self.assertTrue(export_a['ok'])
            for name in STORE_NAMES:
                self.assertEqual(
                    export_a['stores'][name]['record_count'], 0)
            self.assertEqual(export_a['audit_mirror']['entry_count'], 0)
            self.assertTrue(export_a['audit_mirror']['chain_ok'])
            self.assertEqual(export_a['tombstone']['tombstone_id'],
                             tomb['tombstone_id'])
            export_b = lifecycle_store.export_tenant(TENANT_B)
            self.assertTrue(export_b['ok'])
            self.assertGreater(
                sum(s['record_count'] for s in export_b['stores'].values()), 0)
            self.assertEqual(export_b['tombstone'], None)
            # Second deletion is idempotent: no rows/tombstone churn.
            second = lifecycle_store.delete_tenant(TENANT_A)
            self.assertTrue(second['ok'])
            self.assertFalse(second['deleted'])
            self.assertTrue(second['already_deleted'])
            self.assertEqual(second['total_deleted'], 0)
            self.assertEqual(second['tombstone']['tombstone_id'],
                             tomb['tombstone_id'])
            self.assertEqual(second['tombstone']['tombstone_hash'],
                             tomb['tombstone_hash'])
            self.assertEqual(second['tombstone']['revision'], 1)
            self.assertEqual(all_counts(path), after)
            self.assertEqual(lifecycle_store.verify_tombstone(TENANT_A)['ok'],
                             True)

    def test_delete_fails_closed_on_missing_corrupt_partial_and_bad_mirror(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            missing = root / 'missing-del.sqlite3'
            store = PilotTenantDataLifecycle(missing, now=lambda: T0)
            result = store.delete_tenant(TENANT_A)
            self.assertFalse(result['ok'])
            self.assertFalse(result['deleted'])
            self.assertFalse(missing.exists())
            self.assertEqual(result['errors'], [
                {'store': name, 'reason': REASON_STORE_MISSING}
                for name in STORE_NAMES])

            corrupt = root / 'corrupt-del.sqlite3'
            corrupt.write_bytes(b'garbage sqlite bytes')
            original = corrupt.read_bytes()
            result = PilotTenantDataLifecycle(
                corrupt, now=lambda: T0).delete_tenant(TENANT_A)
            self.assertFalse(result['ok'])
            self.assertFalse(result['deleted'])
            self.assertEqual(result['errors'], [
                {'store': name, 'reason': REASON_STORE_CORRUPT}
                for name in STORE_NAMES])
            self.assertEqual(corrupt.read_bytes(), original)
            self.assertNotIn('garbage', json.dumps(result))

            # Missing four stores: refuse deletion, keep watcher rows.
            partial = root / 'partial-del.sqlite3'
            watcher_reg = watcher.PilotSignalWatcherRegistry(
                str(partial), now=lambda: T0)
            watcher_reg.ingest_deterministic(
                TENANT_A, 'unstructured_notice',
                {'text': 'Escorted-only on Brand Highway.'},
                corridor_labels=['Brand Highway'],
                source_label='Synthetic source',
                licence_label='Synthetic licence', actor=ACTOR)
            watcher_reg.close()
            before = table_counts(partial, TENANT_A)
            result = PilotTenantDataLifecycle(
                partial, now=lambda: T0).delete_tenant(TENANT_A)
            self.assertFalse(result['ok'])
            self.assertFalse(result['deleted'])
            self.assertEqual(result['total_deleted'], 0)
            self.assertEqual(len(result['errors']), 4)
            self.assertTrue(all(
                error['reason'] == REASON_TABLES_MISSING
                for error in result['errors']))
            self.assertEqual(table_counts(partial, TENANT_A), before)
            self.assertGreater(sum(before.values()), 0)

            # Tampered audit mirror chain refuses deletion before any change.
            path = str(root / 'tampered.sqlite3')
            seed_all(path, with_mirror=True)
            before_all = all_counts(path)
            db = sqlite3.connect(path)
            db.execute(
                'DROP TRIGGER trg_pilot_tenant_audit_mirror_no_update')
            db.execute(
                f'UPDATE "{MIRROR_TABLE}" SET actor=? '
                'WHERE tenant_id=? AND tenant_seq=1', ('tampered', TENANT_A))
            db.commit()
            db.close()
            result = PilotTenantDataLifecycle(
                path, now=lambda: T0).delete_tenant(TENANT_A)
            self.assertFalse(result['ok'])
            self.assertFalse(result['deleted'])
            self.assertEqual(result['total_deleted'], 0)
            self.assertIn(
                {'store': 'audit_mirror',
                 'reason': REASON_MIRROR_CHAIN_BROKEN},
                result['errors'])
            self.assertIsNone(result['tombstone'])
            self.assertEqual(all_counts(path), before_all)

    def test_tombstone_tamper_validation_clock_and_ast_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / 'pilot.sqlite3')
            seed_all(path, with_mirror=True)
            store = PilotTenantDataLifecycle(
                path, now=lambda: T0,
                id_generator=lambda prefix: prefix + 'c' * 24)
            result = store.delete_tenant(TENANT_A)
            self.assertTrue(result['ok'])
            tomb = store.get_tombstone(TENANT_A)
            self.assertIsNotNone(tomb)
            self.assertTrue(tomb['tombstone_hash_valid'])
            db = sqlite3.connect(path)
            db.execute(
                f'UPDATE "{TOMBSTONE_TABLE}" SET deleted_at=? '
                'WHERE tenant_id=?', (iso(T0 + timedelta(days=1)), TENANT_A))
            db.commit()
            db.close()
            tampered = store.get_tombstone(TENANT_A)
            self.assertFalse(tampered['tombstone_hash_valid'])
            self.assertEqual(store.verify_tombstone(TENANT_A), {
                'ok': False, 'present': True,
                'reason': 'tombstone_hash_mismatch',
                'tombstone_id': tomb['tombstone_id']})
            self.assertFalse(store.verify_tombstone(TENANT_B)['present'])
        for bad in ('', ' bad', 'bad tenant', 'a' * 201,
                    f'tenant {PII_EMAIL}', f'token={SECRET_MARKER}'):
            with self.assertRaises(TenantDataLifecycleValidationError):
                PilotTenantDataLifecycle(':memory:').export_tenant(bad)
        for kwargs in (
                {'now': 'not-callable'},
                {'id_generator': 'not-callable'}):
            with self.assertRaises(ValueError):
                PilotTenantDataLifecycle(':memory:', **kwargs)
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / 'clock.sqlite3')
            seed_all(path, with_mirror=False)
            bad_clock = PilotTenantDataLifecycle(
                path, now=lambda: datetime(2026, 1, 1))
            with self.assertRaises(TenantDataLifecycleValidationError):
                bad_clock.export_tenant(TENANT_A)
            with self.assertRaises(TenantDataLifecycleValidationError):
                bad_clock.delete_tenant(TENANT_A)
            good = PilotTenantDataLifecycle(
                path, now=lambda: T0,
                id_generator=lambda prefix: 'not-a-tombstone-id')
            with self.assertRaises(TenantDataLifecycleValidationError):
                good.delete_tenant(TENANT_A)
            self.assertEqual(good.get_tombstone(TENANT_A), None)
        source = Path(lifecycle.__file__).read_text(encoding='utf-8')
        self.assertNotIn(SECRET_MARKER, source)
        self.assertNotIn('urlopen', source)
        self.assertNotIn('requests', source)
        tree = ast.parse(source)
        imported = set()
        from_imports = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split('.')[0]
                                for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                if node.level == 1:
                    if node.module:
                        from_imports.add(node.module)
                    else:
                        from_imports.update(
                            alias.name for alias in node.names)
                else:
                    imported.add((node.module or '').split('.')[0])
        self.assertEqual(imported, {
            '__future__', 'datetime', 'hashlib', 'json', 'math', 'pathlib',
            're', 'secrets', 'sqlite3', 'threading', 'time'})
        self.assertEqual(from_imports, {
            'pilot_access_agent', 'pilot_closure_predictor',
            'pilot_decision_briefs', 'pilot_signal_watcher',
            'pilot_supplier_chaser', 'pilot_tenant_audit_mirror',
            'tenant_audit', 'tenant_auth'})
        forbidden = {
            'socket', 'ssl', 'http', 'urllib', 'requests', 'httpx',
            'smtplib', 'email', 'ftplib', 'subprocess', 'asyncio', 'aiohttp',
            'openai', 'anthropic', 'mining_server',
        }
        self.assertFalse(imported & forbidden)


if __name__ == '__main__':
    unittest.main()
