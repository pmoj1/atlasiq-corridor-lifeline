"""A533 deterministic lifecycle + backup integration gate proof.

Composes A526 tenant export/deletion lifecycle with A529 five-agent-store
backup/restore (existing ``pilot_backup`` SQLite online-backup + SHA-256
manifest/new-target restore). Temp SQLite on SSD TMPDIR, fixed injected clock
and synthetic caller-supplied data only; no real customers, suppliers, roads,
contacts, secrets, provider/LLM/network calls, email/buyer contact, deployment
or external action. Proves export-then-delete leaves the other tenant untouched,
restore from the pre-delete backup reproduces the exported state, deleted-state
backup/restore preserves the explicit tombstone and other tenant, and
secret-like/PII/free-text sentinels never appear in receipts, manifest, export
bundles, delete results, tombstones or fixed errors. **NOT YET READY FOR
PILOTS** retained.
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
    MANIFEST_FORMAT, MANIFEST_NAME, backup_pilot_data, restore_pilot_data,
)
from corridor_lifeline.sqlite_backup import verify_database

UTC = timezone.utc
T0 = datetime(2026, 12, 23, 3, 5, tzinfo=UTC)
TENANT_A = 'ten_a533_alpha'
TENANT_B = 'ten_a533_beta'
ACTOR = 'synthetic-a533-operator'
SECRET_MARKER = 'SYNTHETIC-A533-SECRET-MARKER'
SECRET_TEXT = 'token=' + SECRET_MARKER
PII_EMAIL = 'sentinel.a533.person@example.invalid'
PII_PHONE = '+61 400 533 533'
PII_URL = 'https://example.invalid/a533-private'
FREE_TEXT = 'SYNTHETIC-A533-FREE-TEXT-MARKER'
B_PRIVATE = 'SYNTHETIC-A533-BETA-PRIVATE'
SENTINELS = (SECRET_MARKER, SECRET_TEXT, PII_EMAIL, PII_PHONE, PII_URL,
             FREE_TEXT)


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
        'docket_reference': f'SYN-A533-{prefix}',
        'subject_label': f'Synthetic Load {prefix}',
        'chase_due_at': T0 + timedelta(hours=2),
        'escalation_due_at': T0 + timedelta(hours=6),
        'eta_at': T0 + timedelta(hours=10),
        'actor': ACTOR,
        'at': T0,
    }


def seed_data_dir(root):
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
    decision_store = decisions.PilotDecisionBriefsRegistry(
        path, now=lambda: T0)
    predictor_store = predictor.PilotClosurePredictorStore(
        path, now=lambda: T0)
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
                               'status': 'detected',
                               'note': (f'{SECRET_TEXT} {PII_EMAIL} {FREE_TEXT}'
                                        if tenant == TENANT_A else marker)},
                }, source_module='pilot_signal_watcher')
    finally:
        for store in (watcher_reg, access_agent, decision_store,
                      predictor_store, chase_store, mirror_store):
            store.close()
    return data


def all_tables():
    return [
        table for tables in lifecycle.STORE_TABLES.values()
        for table in tables
    ] + [mirror.MIRROR_TABLE]


def tenant_counts(path, tenant):
    db = sqlite3.connect(str(path))
    try:
        counts = {}
        present = {row[0] for row in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        for table in all_tables():
            if table not in present:
                counts[table] = None
                continue
            counts[table] = int(db.execute(
                f'SELECT COUNT(*) FROM "{table}" WHERE tenant_id=?',
                (tenant,)).fetchone()[0])
        return counts
    finally:
        db.close()


def table_rows(path, table):
    db = sqlite3.connect(str(path))
    db.row_factory = sqlite3.Row
    try:
        return [dict(row) for row in db.execute(
            f'SELECT * FROM "{table}" ORDER BY rowid ASC').fetchall()]
    finally:
        db.close()


def sha256_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class TenantLifecycleBackupCompositionTests(unittest.TestCase):
    def assert_no_sentinels(self, value):
        text = value if isinstance(value, str) else json.dumps(
            value, sort_keys=True, allow_nan=False, default=str)
        for sentinel in SENTINELS:
            self.assertNotIn(sentinel, text)
        for marker in ('Traceback', 'OperationalError', 'sqlite3.DatabaseError'):
            self.assertNotIn(marker, text)

    def export_pair(self, pilot_path):
        store = lifecycle.PilotTenantDataLifecycle(
            str(pilot_path), now=lambda: T0)
        return {
            'a': store.export_tenant(TENANT_A, at=T0),
            'b': store.export_tenant(TENANT_B, at=T0),
            'lifecycle': store,
        }

    def backup_and_check(self, data, backup_dir, root):
        source_hashes = {
            name: sha256_file(data / name)
            for name in ('auth.sqlite3', 'pilot.sqlite3')
        }
        receipt = backup_pilot_data(data, backup_dir)
        self.assertFalse(receipt['encrypted'])
        self.assertEqual(receipt['manifest'], MANIFEST_NAME)
        self.assertEqual(set(receipt['files']),
                         {'auth.sqlite3', 'pilot.sqlite3'})
        manifest_path = backup_dir / MANIFEST_NAME
        manifest_text = manifest_path.read_text(encoding='utf-8')
        manifest = json.loads(manifest_text)
        self.assertEqual(manifest['format'], MANIFEST_FORMAT)
        self.assertFalse(manifest['encrypted'])
        self.assertEqual(set(manifest['files']),
                         {'auth.sqlite3', 'pilot.sqlite3'})
        for name, entry in receipt['files'].items():
            self.assertEqual(entry['integrity'], 'ok')
            self.assertRegex(entry['sha256'], r'^[0-9a-f]{64}$')
            self.assertEqual(sha256_file(backup_dir / name), entry['sha256'])
            self.assertEqual((backup_dir / name).stat().st_mode & 0o777, 0o600)
        self.assertEqual(manifest_path.stat().st_mode & 0o777, 0o600)
        self.assert_no_sentinels(receipt)
        self.assert_no_sentinels(manifest_text)
        self.assertEqual({name: sha256_file(data / name)
                          for name in source_hashes}, source_hashes)
        return receipt

    def restore_and_check(self, backup_dir, target_dir, receipt):
        restored = restore_pilot_data(backup_dir, target_dir)
        self.assertFalse(restored['encrypted'])
        self.assertEqual(restored['files'], receipt['files'])
        self.assert_no_sentinels(restored)
        for name, entry in restored['files'].items():
            path = target_dir / name
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(sha256_file(path), entry['sha256'])
            self.assertEqual(verify_database(path)['integrity'], 'ok')
            self.assertEqual(sha256_file(backup_dir / name), entry['sha256'])
        return restored

    def test_export_then_delete_other_tenant_untouched_and_backup_restores_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = seed_data_dir(root)
            pilot = data / 'pilot.sqlite3'
            before_counts_a = tenant_counts(pilot, TENANT_A)
            before_counts_b = tenant_counts(pilot, TENANT_B)
            self.assertGreater(sum(before_counts_a.values()), 0)
            self.assertGreater(sum(before_counts_b.values()), 0)
            pre = self.export_pair(pilot)
            export_a_before = pre['a']
            export_b_before = pre['b']
            self.assertTrue(export_a_before['ok'])
            self.assertTrue(export_b_before['ok'])
            self.assert_no_sentinels(export_a_before)
            self.assert_no_sentinels(export_b_before)
            self.assertEqual(export_a_before['tombstone'], None)
            self.assertNotIn(TENANT_B, json.dumps(export_a_before))
            self.assertNotIn(TENANT_A, json.dumps(export_b_before))
            self.assertNotIn(B_PRIVATE, json.dumps(export_a_before))

            backup_dir = root / 'backup-pre-delete'
            receipt = self.backup_and_check(data, backup_dir, root)
            restored_target = root / 'restored-pre-delete'
            self.restore_and_check(backup_dir, restored_target, receipt)
            restored_pilot = restored_target / 'pilot.sqlite3'
            for table in all_tables():
                self.assertEqual(table_rows(restored_pilot, table),
                                 table_rows(pilot, table), table)
            restored_pre = self.export_pair(restored_pilot)
            self.assertEqual(restored_pre['a'], export_a_before)
            self.assertEqual(restored_pre['b'], export_b_before)
            self.assertEqual(restored_pre['a']['bundle_sha256'],
                             export_a_before['bundle_sha256'])

            # Export-then-delete on restored copy: only tenant A removed.
            lifecycle_store = lifecycle.PilotTenantDataLifecycle(
                str(restored_pilot), now=lambda: T0,
                id_generator=lambda prefix: prefix + 'a' * 24)
            deleted = lifecycle_store.delete_tenant(TENANT_A, at=T0)
            self.assertTrue(deleted['ok'])
            self.assertTrue(deleted['deleted'])
            self.assertFalse(deleted['already_deleted'])
            self.assert_no_sentinels(deleted)
            self.assertIsNotNone(deleted['tombstone'])
            tomb = deleted['tombstone']
            self.assertTrue(tomb['tombstone_hash_valid'])
            self.assertEqual(tomb['tenant_id'], TENANT_A)
            self.assertEqual(tomb['total_deleted'],
                             sum(before_counts_a.values()))
            after_counts_a = tenant_counts(restored_pilot, TENANT_A)
            after_counts_b = tenant_counts(restored_pilot, TENANT_B)
            for table, count in after_counts_a.items():
                self.assertEqual(count, 0, table)
            self.assertEqual(after_counts_b, before_counts_b)
            # A export is empty with explicit tombstone; B export identical.
            after_delete = self.export_pair(restored_pilot)
            export_a_after = after_delete['a']
            export_b_after = after_delete['b']
            self.assertTrue(export_a_after['ok'])
            self.assertTrue(export_a_after['ok'])
            self.assertEqual(export_a_after['tombstone'], tomb)
            for store_name in lifecycle.STORE_NAMES:
                self.assertEqual(
                    export_a_after['stores'][store_name]['record_count'], 0)
            self.assertEqual(export_a_after['audit_mirror']['entry_count'], 0)
            self.assertEqual(export_b_after, export_b_before)
            self.assert_no_sentinels(export_a_after)
            self.assert_no_sentinels(export_b_after)
            # Trigger protection restored for surviving tenant B.
            db = sqlite3.connect(str(restored_pilot))
            try:
                with self.assertRaises(sqlite3.DatabaseError):
                    db.execute(
                        f'DELETE FROM "{watcher.SIGNALS_TABLE}" '
                        'WHERE tenant_id=?', (TENANT_B,))
                db.rollback()
            finally:
                db.close()

            # Restore from the SAME pre-delete backup into a new target:
            # deleted tenant A and full exported state come back exactly.
            recovered_target = root / 'restored-after-delete'
            self.restore_and_check(backup_dir, recovered_target, receipt)
            recovered_pilot = recovered_target / 'pilot.sqlite3'
            self.assertEqual(tenant_counts(recovered_pilot, TENANT_A),
                             before_counts_a)
            self.assertEqual(tenant_counts(recovered_pilot, TENANT_B),
                             before_counts_b)
            recovered = self.export_pair(recovered_pilot)
            self.assertEqual(recovered['a'], export_a_before)
            self.assertEqual(recovered['b'], export_b_before)
            self.assertIsNone(recovered['a']['tombstone'])
            self.assert_no_sentinels(recovered['a'])
            self.assert_no_sentinels(recovered['b'])
            # Pre-delete backup snapshot was never mutated by delete/restore.
            self.assertEqual(
                {name: sha256_file(backup_dir / name)
                 for name in receipt['files']},
                {name: entry['sha256']
                 for name, entry in receipt['files'].items()})

    def test_post_delete_backup_restore_preserves_tombstone_and_other_tenant(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = seed_data_dir(root)
            pilot = data / 'pilot.sqlite3'
            pre = self.export_pair(pilot)
            before_counts_b = tenant_counts(pilot, TENANT_B)
            # Delete A on the live data dir, then snapshot the deleted state.
            live_lifecycle = lifecycle.PilotTenantDataLifecycle(
                str(pilot), now=lambda: T0,
                id_generator=lambda prefix: prefix + 'b' * 24)
            deleted = live_lifecycle.delete_tenant(TENANT_A, at=T0)
            self.assertTrue(deleted['ok'])
            self.assertTrue(deleted['deleted'])
            self.assert_no_sentinels(deleted)
            tomb = deleted['tombstone']
            post_export = self.export_pair(pilot)
            self.assertEqual(tenant_counts(pilot, TENANT_A),
                             {table: 0 for table in all_tables()})
            self.assertEqual(tenant_counts(pilot, TENANT_B), before_counts_b)
            self.assertEqual(post_export['b'], pre['b'])
            self.assertEqual(post_export['a']['tombstone'], tomb)
            self.assertEqual(
                post_export['a']['audit_mirror']['entry_count'], 0)
            self.assert_no_sentinels(post_export['a'])
            self.assert_no_sentinels(post_export['b'])

            backup_dir = root / 'backup-post-delete'
            receipt = self.backup_and_check(data, backup_dir, root)
            restored_target = root / 'restored-post-delete'
            self.restore_and_check(backup_dir, restored_target, receipt)
            restored_pilot = restored_target / 'pilot.sqlite3'
            for table in all_tables():
                self.assertEqual(table_rows(restored_pilot, table),
                                 table_rows(pilot, table), table)
            restored = self.export_pair(restored_pilot)
            self.assertEqual(restored['a'], post_export['a'])
            self.assertEqual(restored['b'], post_export['b'])
            self.assertEqual(restored['a']['tombstone'], tomb)
            self.assertTrue(
                lifecycle.PilotTenantDataLifecycle(
                    str(restored_pilot), now=lambda: T0
                ).verify_tombstone(TENANT_A)['ok'])
            # Idempotent delete on restored deleted state does not churn.
            second = lifecycle.PilotTenantDataLifecycle(
                str(restored_pilot), now=lambda: T0,
                id_generator=lambda prefix: prefix + 'c' * 24
            ).delete_tenant(TENANT_A, at=T0)
            self.assertTrue(second['ok'])
            self.assertFalse(second['deleted'])
            self.assertTrue(second['already_deleted'])
            self.assertEqual(second['tombstone'], tomb)
            self.assert_no_sentinels(second)

    def test_secret_like_values_never_echoed_in_lifecycle_backup_artifacts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = seed_data_dir(root)
            pilot = data / 'pilot.sqlite3'
            before_counts_a = tenant_counts(pilot, TENANT_A)
            backup_dir = root / 'backup-secret-scan'
            receipt = self.backup_and_check(data, backup_dir, root)
            target = root / 'restore-secret-scan'
            restored = self.restore_and_check(backup_dir, target, receipt)
            restored_pilot = target / 'pilot.sqlite3'
            lifecycle_store = lifecycle.PilotTenantDataLifecycle(
                str(restored_pilot), now=lambda: T0,
                id_generator=lambda prefix: prefix + 'd' * 24)
            export_a = lifecycle_store.export_tenant(TENANT_A, at=T0)
            export_b = lifecycle_store.export_tenant(TENANT_B, at=T0)
            deleted = lifecycle_store.delete_tenant(TENANT_A, at=T0)
            tombstone = deleted['tombstone']
            after_a = lifecycle_store.export_tenant(TENANT_A, at=T0)
            after_b = lifecycle_store.export_tenant(TENANT_B, at=T0)
            for artefact in (receipt, restored, export_a, export_b,
                             deleted, tombstone, after_a, after_b):
                self.assert_no_sentinels(artefact)
            # Raw redacted export retains placeholder not original PII.
            self.assertIn('[REDACTED]', json.dumps(export_a))
            self.assertIn('[REDACTED]', json.dumps(after_b))
            # Secret-like tenant IDs/errors fail fixed secret-free.
            for bad in (SECRET_TEXT, f'tenant-{PII_EMAIL}', f'{PII_PHONE}',
                        'token=' + SECRET_MARKER, PII_URL):
                with self.assertRaises(
                        lifecycle.TenantDataLifecycleValidationError) as ctx:
                    lifecycle_store.export_tenant(bad)
                self.assert_no_sentinels(str(ctx.exception))
                with self.assertRaises(
                        lifecycle.TenantDataLifecycleValidationError) as ctx:
                    lifecycle_store.delete_tenant(bad)
                self.assert_no_sentinels(str(ctx.exception))
            # Corrupt store errors are fixed/secret-free too.
            corrupt = root / 'corrupt-secret.sqlite3'
            corrupt.write_bytes(
                b'SYNTHETIC-A533-CORRUPT ' + SECRET_TEXT.encode())
            corrupt_before = corrupt.read_bytes()
            corrupt_store = lifecycle.PilotTenantDataLifecycle(
                str(corrupt), now=lambda: T0)
            corrupt_export = corrupt_store.export_tenant(TENANT_A, at=T0)
            corrupt_delete = corrupt_store.delete_tenant(TENANT_A, at=T0)
            self.assertFalse(corrupt_export['ok'])
            self.assertFalse(corrupt_delete['ok'])
            self.assert_no_sentinels(corrupt_export)
            self.assert_no_sentinels(corrupt_delete)
            self.assertEqual(corrupt.read_bytes(), corrupt_before)
            self.assertEqual(
                sum(tenant_counts(restored_pilot, TENANT_A).values()), 0)
            self.assertGreater(
                sum(tenant_counts(restored_pilot, TENANT_B).values()), 0)
            self.assertGreater(sum(before_counts_a.values()), 0)


if __name__ == '__main__':
    unittest.main()
