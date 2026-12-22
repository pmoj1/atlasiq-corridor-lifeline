"""A529 deterministic synthetic backup/restore gate for five agent stores.

PILOT-GATE backend/tests proof, not another registry. Temp SQLite on SSD
TMPDIR only; injected clocks; synthetic tenant/store data; no real customer,
contact, secret, network/provider/LLM/email/deployment call.

Audits/uses the existing ``pilot_backup.backup_pilot_data`` /
``restore_pilot_data`` snapshot mechanism (SQLite online backup + SHA-256
manifest, new target directory only) over a private ``pilot.sqlite3`` holding
the five agent stores (watcher/access/decision/predictor/chaser), the A521
audit mirror and A526 lifecycle export. Proves: row-for-row/byte-for-byte state
survival after backup copy/restore; restored cross-tenant isolation; identical
A526 exports before/after; secret-like/PII/free-text contact values are never
echoed in receipts, manifest or export bundle; deterministic repeat restore/
export. Existing backup is unencrypted DB snapshots by design (``encrypted:
false``), so raw DB files remain operator-controlled snapshots while manifests/
receipts/export bundles stay secret-free. **NOT YET READY FOR PILOTS** retained.
"""
from datetime import datetime, timedelta, timezone
import hashlib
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
from corridor_lifeline.pilot_backup import (
    MANIFEST_FORMAT,
    MANIFEST_NAME,
    backup_pilot_data,
    restore_pilot_data,
)
from corridor_lifeline.sqlite_backup import verify_database

UTC = timezone.utc
T0 = datetime(2026, 12, 23, 3, 5, tzinfo=UTC)
TENANT_A = 'ten_a529_alpha'
TENANT_B = 'ten_a529_beta'
ACTOR = 'synthetic-a529-operator'
SECRET_MARKER = 'SYNTHETIC-A529-SECRET-MARKER'
SECRET_TEXT = 'token=' + SECRET_MARKER
PII_EMAIL = 'sentinel.a529.person@example.invalid'
PII_PHONE = '+61 400 529 529'
PII_URL = 'https://example.invalid/a529-private'
FREE_TEXT = 'SYNTHETIC-A529-FREE-TEXT-MARKER'
B_PRIVATE = 'SYNTHETIC-A529-BETA-PRIVATE'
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


def seed_data_dir(root):
    """Create data_dir with auth fixture + fully seeded pilot.sqlite3."""
    data = Path(root) / 'live-data'
    data.mkdir()
    auth_path = data / 'auth.sqlite3'
    auth_db = sqlite3.connect(str(auth_path))
    try:
        auth_db.execute(
            'CREATE TABLE synthetic_auth_fixture '
            '(marker TEXT NOT NULL, note TEXT NOT NULL)')
        auth_db.execute(
            'INSERT INTO synthetic_auth_fixture(marker, note) VALUES(?,?)',
            (SECRET_TEXT, PII_EMAIL))
        auth_db.commit()
    finally:
        auth_db.close()
    path = str(data / 'pilot.sqlite3')
    watcher_reg = watcher.PilotSignalWatcherRegistry(path, now=lambda: T0)
    access_agent = access.PilotAccessAgent(path, now=lambda: T0)
    decision_store = decisions.PilotDecisionBriefsRegistry(path, now=lambda: T0)
    predictor_store = predictor.PilotClosurePredictorStore(path, now=lambda: T0)
    chase_store = chaser.PilotSupplierChaserStore(path, now=lambda: T0)
    mirror_store = mirror.PilotTenantAuditMirror(path, now=lambda: T0)
    try:
        for tenant, prefix in ((TENANT_A, 'a'), (TENANT_B, 'b')):
            marker = B_PRIVATE if tenant == TENANT_B else 'alpha'
            watcher_reg.ingest_deterministic(
                tenant, 'unstructured_notice',
                {'title': f'Synthetic notice {prefix}',
                 'text': f'Escorted-only travel on Brand Highway {prefix}.'},
                corridor_labels=['Brand Highway'],
                source_label=f'Synthetic source {prefix}',
                licence_label='Synthetic licence', actor=ACTOR)
            access_agent.create_rule(
                tenant,
                rule_label=(f'Rule {prefix} ' + (
                    PII_EMAIL if tenant == TENANT_A else marker)),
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
            chase_store.create_draft(
                tenant, chase['chase_id'],
                body=(f'Synthetic draft {PII_EMAIL} {PII_PHONE} {FREE_TEXT}'
                      if tenant == TENANT_A else f'Synthetic draft {marker}'),
                actor=ACTOR, at=T0 + timedelta(minutes=5))
            chase_store.record_response(
                tenant, chase['chase_id'], response_status='delay_notified',
                note=(f'Call {PII_EMAIL} {PII_PHONE} {FREE_TEXT}'
                      if tenant == TENANT_A else f'Synthetic note {marker}'),
                actor=ACTOR, at=T0 + timedelta(minutes=10))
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
                      predictor_store, chase_store, mirror_store):
            store.close()
    return data


def all_btables():
    return [
        table for tables in lifecycle.STORE_TABLES.values()
        for table in tables
    ] + [mirror.MIRROR_TABLE]


def table_rows(path, table):
    db = sqlite3.connect(str(path))
    db.row_factory = sqlite3.Row
    try:
        return [dict(row) for row in db.execute(
            f'SELECT * FROM "{table}" ORDER BY rowid ASC').fetchall()]
    finally:
        db.close()


def tenant_counts(path, tenant):
    db = sqlite3.connect(str(path))
    try:
        counts = {}
        for table in all_btables():
            counts[table] = int(db.execute(
                f'SELECT COUNT(*) FROM "{table}" WHERE tenant_id=?',
                (tenant,)).fetchone()[0])
        return counts
    finally:
        db.close()


class AgentStoresBackupGateTests(unittest.TestCase):
    def assert_no_sentinels(self, value):
        text = value if isinstance(value, str) else json.dumps(
            value, sort_keys=True, allow_nan=False, default=str)
        for sentinel in SENTINELS:
            self.assertNotIn(sentinel, text)
        self.assertNotIn(SECRET_TEXT, text)

    def test_backup_copy_restore_roundtrip_rows_chain_export_isolation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = seed_data_dir(root)
            live_pilot = data / 'pilot.sqlite3'
            live_exports = {}
            for tenant in (TENANT_A, TENANT_B):
                live_exports[tenant] = lifecycle.PilotTenantDataLifecycle(
                    str(live_pilot), now=lambda: T0).export_tenant(tenant)
                self.assertTrue(live_exports[tenant]['ok'])
            source_rows = {
                table: table_rows(live_pilot, table)
                for table in all_btables()
            }
            before_counts = {
                tenant: tenant_counts(live_pilot, tenant)
                for tenant in (TENANT_A, TENANT_B)
            }
            source_hashes = {
                path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                for path in sorted(data.iterdir()) if path.is_file()
            }
            backup_dir = root / 'snapshot-set'
            receipt = backup_pilot_data(data, backup_dir)
            self.assertFalse(receipt['encrypted'])
            self.assertEqual(receipt['manifest'], MANIFEST_NAME)
            self.assertEqual(set(receipt['files']),
                             {'auth.sqlite3', 'pilot.sqlite3'})
            for name, entry in receipt['files'].items():
                self.assertEqual(entry['integrity'], 'ok')
                self.assertRegex(entry['sha256'], r'^[0-9a-f]{64}$')
                self.assertGreater(entry['table_count'], 0)
                self.assertEqual((backup_dir / name).stat().st_mode & 0o777,
                                 0o600)
                self.assertEqual(
                    hashlib.sha256((backup_dir / name).read_bytes()).hexdigest(),
                    entry['sha256'])
            self.assertEqual(
                (backup_dir / MANIFEST_NAME).stat().st_mode & 0o777, 0o600)
            manifest_text = (backup_dir / MANIFEST_NAME).read_text()
            manifest = json.loads(manifest_text)
            self.assertEqual(manifest['format'], MANIFEST_FORMAT)
            self.assertEqual(manifest['encrypted'], False)
            self.assertEqual(set(manifest['files']),
                             {'auth.sqlite3', 'pilot.sqlite3'})
            self.assert_no_sentinels(manifest_text)
            self.assert_no_sentinels(receipt)
            # Backup read did not mutate source data files.
            self.assertEqual({
                path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                for path in sorted(data.iterdir()) if path.is_file()
            }, source_hashes)

            target = root / 'isolated-restore'
            restored = restore_pilot_data(backup_dir, target)
            self.assertFalse(restored['encrypted'])
            self.assertEqual(restored['files'], receipt['files'])
            self.assert_no_sentinels(restored)
            for name in receipt['files']:
                self.assertEqual((target / name).stat().st_mode & 0o777, 0o600)
                self.assertEqual(
                    hashlib.sha256((target / name).read_bytes()).hexdigest(),
                    receipt['files'][name]['sha256'])
                self.assertEqual(verify_database(target / name)['integrity'],
                                 'ok')
            # Row-for-row + byte-for-byte survival of all agent + mirror rows.
            restored_pilot = target / 'pilot.sqlite3'
            for table in all_btables():
                self.assertEqual(
                    table_rows(restored_pilot, table), source_rows[table],
                    table)
            for tenant in (TENANT_A, TENANT_B):
                self.assertEqual(tenant_counts(restored_pilot, tenant),
                                 before_counts[tenant])
            # A526 export after restore exactly matches before backup.
            lifecycle_restored = lifecycle.PilotTenantDataLifecycle(
                str(restored_pilot), now=lambda: T0)
            for tenant in (TENANT_A, TENANT_B):
                after = lifecycle_restored.export_tenant(tenant)
                self.assertTrue(after['ok'])
                self.assertEqual(after, live_exports[tenant])
                self.assertEqual(after['bundle_sha256'],
                                 live_exports[tenant]['bundle_sha256'])
                self.assert_no_sentinels(after)
                self.assertIn('[REDACTED]', json.dumps(after))
            # Restored cross-tenant isolation across all five stores + mirror.
            a_export = live_exports[TENANT_A]
            b_export = live_exports[TENANT_B]
            self.assertNotIn(TENANT_B, json.dumps(a_export))
            self.assertNotIn(B_PRIVATE, json.dumps(a_export))
            self.assertNotIn(TENANT_A, json.dumps(b_export))
            mirror_restored = mirror.PilotTenantAuditMirror(
                str(restored_pilot), now=lambda: T0)
            try:
                self.assertTrue(mirror_restored.verify_chain(TENANT_A)['ok'])
                self.assertTrue(mirror_restored.verify_chain(TENANT_B)['ok'])
                a_entry = mirror_restored.get_source_event(
                    TENANT_A, 'pilot_signal_watcher', '1')
                self.assertIsNotNone(a_entry)
                self.assertIsNone(mirror_restored.get_entry(
                    TENANT_B, a_entry['mirror_id']))
                self.assertEqual(mirror_restored.list_events(
                    TENANT_B)['total'], 1)
                self.assertEqual(
                    mirror_restored.list_events(TENANT_B)['items'][0]
                    ['tenant_id'], TENANT_B)
            finally:
                mirror_restored.close()
            watcher_reg = watcher.PilotSignalWatcherRegistry(
                str(restored_pilot), now=lambda: T0)
            access_agent = access.PilotAccessAgent(
                str(restored_pilot), now=lambda: T0)
            decision_store = decisions.PilotDecisionBriefsRegistry(
                str(restored_pilot), now=lambda: T0)
            predictor_store = predictor.PilotClosurePredictorStore(
                str(restored_pilot), now=lambda: T0)
            chase_store = chaser.PilotSupplierChaserStore(
                str(restored_pilot), now=lambda: T0)
            try:
                self.assertEqual(watcher_reg.list_signals(TENANT_B)[0]
                                 ['tenant_id'], TENANT_B)
                self.assertEqual(len(watcher_reg.list_signals(TENANT_A)), 1)
                self.assertEqual(len(watcher_reg.list_signals(TENANT_B)), 1)
                a_signal = watcher_reg.list_signals(TENANT_A)[0]
                self.assertIsNone(watcher_reg.get_signal(
                    TENANT_B, a_signal['signal_id']))
                self.assertTrue(all(
                    row['tenant_id'] == TENANT_B
                    for row in access_agent.list_rules(TENANT_B)['items']))
                self.assertTrue(all(
                    row['tenant_id'] == TENANT_B
                    for row in decision_store.list_decisions(TENANT_B)['items']))
                self.assertTrue(all(
                    row['tenant_id'] == TENANT_B
                    for row in predictor_store.list_historical_events(
                        TENANT_B)['items']))
                self.assertTrue(all(
                    row['tenant_id'] == TENANT_B
                    for row in chase_store.list_chases(
                        TENANT_B, at=T0)['items']))
            finally:
                for store in (watcher_reg, access_agent, decision_store,
                              predictor_store, chase_store):
                    store.close()

    def test_restore_and_export_repeat_deterministically(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = seed_data_dir(root)
            before = lifecycle.PilotTenantDataLifecycle(
                str(data / 'pilot.sqlite3'), now=lambda: T0).export_tenant(
                    TENANT_A)
            backup_one = root / 'snapshot-one'
            backup_two = root / 'snapshot-two'
            receipt_one = backup_pilot_data(data, backup_one)
            receipt_two = backup_pilot_data(data, backup_two)
            self.assertEqual(receipt_one['files'], receipt_two['files'])
            for name in receipt_one['files']:
                self.assertEqual(
                    hashlib.sha256((backup_one / name).read_bytes()).hexdigest(),
                    hashlib.sha256((backup_two / name).read_bytes()).hexdigest())
            target_one = root / 'restore-one'
            target_two = root / 'restore-two'
            restore_one = restore_pilot_data(backup_one, target_one)
            restore_two = restore_pilot_data(backup_two, target_two)
            self.assertEqual(restore_one['files'], restore_two['files'])
            self.assertEqual(restore_one['files'], receipt_one['files'])
            export_one = lifecycle.PilotTenantDataLifecycle(
                str(target_one / 'pilot.sqlite3'), now=lambda: T0).export_tenant(
                    TENANT_A)
            export_two = lifecycle.PilotTenantDataLifecycle(
                str(target_two / 'pilot.sqlite3'), now=lambda: T0).export_tenant(
                    TENANT_A)
            self.assertEqual(export_one, export_two)
            self.assertEqual(export_one, before)
            self.assertEqual(export_one['bundle_sha256'],
                             before['bundle_sha256'])
            self.assert_no_sentinels(export_one)
            self.assert_no_sentinels(restore_one)
            # Repeated restore from the same backup is also deterministic.
            target_three = root / 'restore-three'
            restore_three = restore_pilot_data(backup_one, target_three)
            self.assertEqual(restore_three['files'], restore_one['files'])
            export_three = lifecycle.PilotTenantDataLifecycle(
                str(target_three / 'pilot.sqlite3'), now=lambda: T0).export_tenant(
                    TENANT_A)
            self.assertEqual(export_three, before)

    def test_secret_like_values_not_echoed_in_receipts_manifest_or_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = seed_data_dir(root)
            backup = root / 'snapshot'
            receipt = backup_pilot_data(data, backup)
            manifest_text = (backup / MANIFEST_NAME).read_text()
            target = root / 'restore'
            restored = restore_pilot_data(backup, target)
            export = lifecycle.PilotTenantDataLifecycle(
                str(target / 'pilot.sqlite3'), now=lambda: T0).export_tenant(
                    TENANT_A)
            self.assertTrue(export['ok'])
            for artefact in (receipt, manifest_text, restored, export):
                self.assert_no_sentinels(artefact)
            # The unencrypted DB snapshots are byte-identical copies by design
            # (encrypted: false); only receipts/manifests/exports are scanned.
            self.assertEqual(
                hashlib.sha256((target / 'pilot.sqlite3').read_bytes()).hexdigest(),
                receipt['files']['pilot.sqlite3']['sha256'])
            self.assertFalse(receipt['encrypted'])
            # Export carries the redaction placeholder, not contact text.
            self.assertIn('[REDACTED]', json.dumps(export))
            self.assertNotIn(TENANT_B, json.dumps(export))
            self.assertNotIn(B_PRIVATE, json.dumps(export))


if __name__ == '__main__':
    unittest.main()
