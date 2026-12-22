"""A521 deterministic synthetic tests for central tenant audit mirror.

Temp private SQLite/in-memory fixtures and injected clocks only; no real
customers, contacts, secrets, network, provider, LLM, email or deployment
calls. Covers ingestion of the five agent module event shapes (watcher/access/
decision/predictor/chaser), per-tenant SHA-256 hash chain, cross-tenant read
isolation, secret/PII/free-text contact redaction or rejection before storage,
idempotent duplicate ingest, tamper detection, deterministic ordering/
pagination/filters, private storage/persistence/quota/validation and a
stdlib/local-only AST import guard. **NOT YET READY FOR PILOTS** retained.
"""
import ast
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import stat
import tempfile
import unittest

from corridor_lifeline import pilot_tenant_audit_mirror as mirror
from corridor_lifeline.pilot_tenant_audit_mirror import (
    AuditMirrorConflictError,
    AuditMirrorError,
    AuditMirrorLimitError,
    AuditMirrorStorageError,
    AuditMirrorValidationError,
    MIRROR_GENESIS,
    MIRROR_NOTICE,
    MIRROR_TABLE,
    PilotAgentAuditMirror,
    PilotTenantAuditMirror,
    PilotTenantAuditMirrorStore,
    SOURCE_ALIASES,
    SOURCE_MODULES,
    TenantAgentAuditMirror,
    TenantAuditMirror,
    sanitize_mirror_detail,
)

UTC = timezone.utc
T0 = datetime(2026, 12, 23, 2, 30, tzinfo=UTC)
TENANT_A = 'ten_a521_alpha'
TENANT_B = 'ten_a521_beta'
ACTOR = 'synthetic-a521-operator'
SECRET_MARKER = 'SYNTHETIC-A521-SECRET-MARKER'
SECRET_TEXT = 'token=' + SECRET_MARKER
PII_EMAIL = 'sentinel.a521.person@example.invalid'
PII_PHONE = '+61 400 521 521'
PII_URL = 'https://example.invalid/a521-private'
FREE_TEXT = 'SYNTHETIC-A521-FREE-TEXT-MARKER'
SENTINELS = (SECRET_MARKER, PII_EMAIL, PII_PHONE, PII_URL, FREE_TEXT)


def iso(value):
    return value.astimezone(UTC).isoformat(timespec='microseconds')


def make_mirror(path=':memory:', **kwargs):
    kwargs.setdefault('now', lambda: T0.timestamp())
    return PilotTenantAuditMirror(path, **kwargs)


def watcher_event(event_id=1, tenant=TENANT_A, **overrides):
    event = {
        'event_id': event_id,
        'tenant_id': tenant,
        'signal_id': 'sig_' + 'a' * 24,
        'action': 'state_changed',
        'actor': ACTOR,
        'at': iso(T0),
        'detail': {'from_state': 'detected', 'to_state': 'active',
                   'revision': 2},
    }
    event.update(overrides)
    return event


def access_event(event_id=1, tenant=TENANT_A, **overrides):
    event = {
        'event_id': event_id,
        'tenant_id': tenant,
        'entity_type': 'rule',
        'entity_id': 'ravrule_' + 'b' * 24,
        'action': 'rule_created',
        'actor': ACTOR,
        'at': iso(T0 + timedelta(seconds=1)),
        'detail': {'rule_label': 'Synthetic mine access rule',
                   'effect': 'allow', 'condition_count': 1},
    }
    event.update(overrides)
    return event


def decision_event(event_id=1, tenant=TENANT_A, **overrides):
    event = {
        'event_id': event_id,
        'tenant_id': tenant,
        'decision_id': 'dec_' + 'c' * 24,
        'action': 'decision_proposed',
        'actor': ACTOR,
        'at': iso(T0 + timedelta(seconds=2)),
        'detail': {'status': 'proposed', 'site_id': 'a-site-001',
                   'signal_code': 'low_fuel_reserve', 'revision': 1},
    }
    event.update(overrides)
    return event


def predictor_event(event_id=1, tenant=TENANT_A, **overrides):
    event = {
        'event_id': event_id,
        'tenant_id': tenant,
        'subject_id': 'clp_' + 'd' * 24,
        'action': 'prediction_recorded',
        'actor': ACTOR,
        'at': iso(T0 + timedelta(seconds=3)),
        'detail': {'corridor_label': 'Synthetic Corridor Alpha',
                   'sample_count': 2, 'p50_hours': 6.0, 'sparse_data': True},
        'record_source': 'caller_supplied_synthetic',
        'external_calls': 0,
    }
    event.update(overrides)
    return event


def chaser_event(event_id=1, tenant=TENANT_A, **overrides):
    event = {
        'event_id': event_id,
        'tenant_id': tenant,
        'chase_id': 'chs_' + 'e' * 24,
        'action': 'chase_created',
        'actor': ACTOR,
        'at': iso(T0 + timedelta(seconds=4)),
        'detail': {'supplier_id': 'sup_' + 'f' * 24,
                   'docket_reference': 'Synthetic Docket 0001',
                   'status': 'open', 'revision': 1,
                   'sending_enabled': False},
    }
    event.update(overrides)
    return event


class AuditMirrorTests(unittest.TestCase):
    def assert_no_sentinels(self, value):
        text = value if isinstance(value, str) else json.dumps(
            value, sort_keys=True, allow_nan=False, default=str)
        for sentinel in SENTINELS:
            self.assertNotIn(sentinel, text)
        self.assertNotIn(SECRET_TEXT, text)
        self.assertNotIn('Traceback', text)

    def test_five_module_shapes_per_tenant_chain_integrity_and_honesty(self):
        self.assertEqual(SOURCE_MODULES, (
            'pilot_signal_watcher', 'pilot_access_agent',
            'pilot_decision_briefs', 'pilot_closure_predictor',
            'pilot_supplier_chaser'))
        self.assertEqual(SOURCE_ALIASES['watcher'], 'pilot_signal_watcher')
        self.assertEqual(SOURCE_ALIASES['chaser'], 'pilot_supplier_chaser')
        self.assertIs(PilotTenantAuditMirrorStore, PilotTenantAuditMirror)
        self.assertIs(TenantAuditMirror, PilotTenantAuditMirror)
        self.assertIs(PilotAgentAuditMirror, PilotTenantAuditMirror)
        self.assertIs(TenantAgentAuditMirror, PilotTenantAuditMirror)
        store = make_mirror()
        self.addCleanup(store.close)
        fixtures = (
            ('pilot_signal_watcher', watcher_event(1)),
            ('pilot_access_agent', access_event(2)),
            ('pilot_decision_briefs', decision_event(3)),
            ('pilot_closure_predictor', predictor_event(4)),
            ('pilot_supplier_chaser', chaser_event(5)),
        )
        rows = []
        for module, event in fixtures:
            row = store.ingest_event(
                TENANT_A, event, source_module=module)
            rows.append(row)
            self.assertEqual(row['tenant_id'], TENANT_A)
            self.assertEqual(row['source_module'], module)
            self.assertEqual(row['source_event_id'], str(event['event_id']))
            self.assertEqual(row['action'], event['action'])
            self.assertEqual(row['actor'], ACTOR)
            self.assertEqual(row['event_at'], iso(T0 + timedelta(
                seconds=len(rows) - 1)))
            self.assertEqual(row['mirrored_at'], iso(T0))
            self.assertRegex(row['content_hash'], r'^[0-9a-f]{64}$')
            self.assertRegex(row['prev_hash'], r'^[0-9a-f]{64}$')
            self.assertRegex(row['entry_hash'], r'^[0-9a-f]{64}$')
            self.assertTrue(row['local_hash_chain'])
            self.assertTrue(row['synthetic_only'])
            self.assertEqual(row['external_calls'], 0)
            self.assertEqual(row['notice'], MIRROR_NOTICE)
        self.assertEqual([r['tenant_seq'] for r in rows], [1, 2, 3, 4, 5])
        self.assertEqual(rows[0]['prev_hash'], MIRROR_GENESIS)
        for previous, current in zip(rows, rows[1:]):
            self.assertEqual(current['prev_hash'], previous['entry_hash'])
        self.assertNotEqual(rows[0]['entry_hash'], rows[1]['entry_hash'])
        self.assertEqual(
            [r['entity_id'] for r in rows],
            ['sig_' + 'a' * 24, 'ravrule_' + 'b' * 24,
             'dec_' + 'c' * 24, 'clp_' + 'd' * 24, 'chs_' + 'e' * 24])
        self.assertEqual(store.list_events(TENANT_A)['items'], rows)
        self.assertEqual(store.query(TENANT_A)['items'], rows)
        self.assertEqual(store.list_history(TENANT_A)['items'], rows)
        self.assertEqual(store.list_audit(TENANT_A)['items'], rows)
        self.assertEqual(store.count_entries(TENANT_A), 5)
        self.assertEqual(store.latest_hash(TENANT_A), rows[-1]['entry_hash'])
        verified = store.verify_chain(TENANT_A)
        self.assertEqual(verified, {
            'ok': True, 'checked': 5, 'broken_at': None, 'reason': None,
            'tenant_id': TENANT_A})
        self.assertEqual(store.verify_chain(), {
            'ok': True, 'checked': 5, 'broken_at': None, 'reason': None,
            'tenants_checked': 1})
        self.assertEqual(store.verify_chain(TENANT_B), {
            'ok': True, 'checked': 0, 'broken_at': None, 'reason': None,
            'tenant_id': TENANT_B})
        self.assertIsNone(store.latest_hash(TENANT_B))
        self.assertEqual(store.count_entries(TENANT_B), 0)

    def test_idempotent_duplicate_ingest_conflict_and_quota(self):
        store = make_mirror()
        self.addCleanup(store.close)
        first = store.ingest_event(
            TENANT_A, watcher_event(1),
            source_module='pilot_signal_watcher')
        events_before = 1
        duplicate = store.ingest_event(
            TENANT_A, watcher_event(1),
            source_module='pilot_signal_watcher')
        self.assertEqual(duplicate, first)
        self.assertEqual(store.count_entries(TENANT_A), events_before)
        self.assertEqual(store.verify_chain(TENANT_A)['checked'], 1)
        # Same source key but changed normalized content is a fixed conflict.
        with self.assertRaises(AuditMirrorConflictError):
            store.ingest_event(
                TENANT_A, watcher_event(
                    1, detail={'from_state': 'detected',
                               'to_state': 'resolved', 'revision': 3}),
                source_module='pilot_signal_watcher')
        self.assertEqual(store.count_entries(TENANT_A), 1)
        self.assertTrue(store.verify_chain(TENANT_A)['ok'])
        # Same source event in another tenant is independent.
        other = store.ingest_event(
            TENANT_B, watcher_event(1, tenant=TENANT_B),
            source_module='pilot_signal_watcher')
        self.assertEqual(other['tenant_seq'], 1)
        self.assertEqual(other['prev_hash'], MIRROR_GENESIS)
        self.assertNotEqual(other['mirror_id'], first['mirror_id'])
        self.assertEqual(store.count_entries(TENANT_A), 1)
        self.assertEqual(store.count_entries(TENANT_B), 1)
        self.assertTrue(store.verify_chain(TENANT_B)['ok'])
        # Explicit append_event path is idempotent too.
        appended = store.append_event(
            TENANT_A, source_module='chaser',
            source_event_id='direct-1', action='chase_created',
            actor=ACTOR, at=T0, entity_id='chs_' + '1' * 24,
            detail={'status': 'open'})
        self.assertEqual(appended['tenant_seq'], 2)
        self.assertEqual(store.append_event(
            TENANT_A, source_module='pilot_supplier_chaser',
            source_event_id='direct-1', action='chase_created',
            actor=ACTOR, at=T0, entity_id='chs_' + '1' * 24,
            detail={'status': 'open'}), appended)
        self.assertEqual(store.count_entries(TENANT_A), 2)
        # Quota rejects new events, but exact duplicates remain idempotent.
        limited = make_mirror(max_entries_per_tenant=1)
        self.addCleanup(limited.close)
        only = limited.ingest_event(
            TENANT_A, watcher_event(1),
            source_module='pilot_signal_watcher')
        self.assertEqual(limited.ingest_event(
            TENANT_A, watcher_event(1),
            source_module='pilot_signal_watcher'), only)
        with self.assertRaises(AuditMirrorLimitError):
            limited.ingest_event(
                TENANT_A, watcher_event(2),
                source_module='pilot_signal_watcher')
        self.assertEqual(limited.count_entries(TENANT_A), 1)
        self.assertEqual(limited.ingest_event(
            TENANT_B, watcher_event(1, tenant=TENANT_B),
            source_module='pilot_signal_watcher')['tenant_seq'], 1)
        self.assertTrue(limited.verify_chain()['ok'])

    def test_secret_pii_freetext_contact_redaction_and_rejection(self):
        store = make_mirror()
        self.addCleanup(store.close)
        dirty = {
            'status': 'active',
            'revision': 2,
            'note': f'Call {PII_EMAIL} {PII_PHONE} {FREE_TEXT}',
            'body': f'Body {PII_EMAIL} {PII_PHONE}',
            'exception_note': PII_EMAIL,
            'contact_note': PII_PHONE,
            'email': PII_EMAIL,
            'phone': PII_PHONE,
            'contact_url': PII_URL,
            'token': SECRET_TEXT,
            'subject_label': f'Load {PII_PHONE}',
            'docket_reference': f'DOCKET {PII_EMAIL}',
            'has_note': True,
            'safe_label': 'Synthetic structural label',
            'nested': {
                'safe': 'kept-safe-value',
                'description': f'call {PII_PHONE}',
                'email': PII_EMAIL,
            },
            'items': [{'safe': 1, 'note': PII_EMAIL}],
        }
        row = store.ingest_event(
            TENANT_A, chaser_event(
                1, actor=PII_EMAIL, detail=dirty),
            source_module='pilot_supplier_chaser')
        self.assertEqual(row['actor'], '[REDACTED]')
        detail = row['detail']
        self.assertEqual(detail['status'], 'active')
        self.assertEqual(detail['revision'], 2)
        self.assertEqual(detail['safe_label'], 'Synthetic structural label')
        self.assertIs(detail['has_note'], True)
        self.assertEqual(detail['nested']['safe'], 'kept-safe-value')
        self.assertEqual(detail['items'][0]['safe'], 1)
        for key in ('note', 'body', 'exception_note', 'contact_note',
                    'email', 'phone', 'contact_url', 'token',
                    'subject_label', 'docket_reference'):
            self.assertEqual(detail[key], '[REDACTED]')
        self.assertEqual(detail['nested']['description'], '[REDACTED]')
        self.assertEqual(detail['nested']['email'], '[REDACTED]')
        self.assertEqual(detail['items'][0]['note'], '[REDACTED]')
        self.assert_no_sentinels(row)
        self.assert_no_sentinels(store.list_events(TENANT_A))
        with store._lock:
            stored = store._db.execute(
                f'SELECT actor, detail_json FROM {MIRROR_TABLE}'
            ).fetchone()
        self.assert_no_sentinels(stored['actor'])
        self.assert_no_sentinels(stored['detail_json'])
        # Secret actor is redacted in a second row.
        second = store.ingest_event(
            TENANT_A, watcher_event(2, actor=SECRET_TEXT),
            source_module='pilot_signal_watcher')
        self.assertEqual(second['actor'], '[REDACTED]')
        self.assert_no_sentinels(second)
        self.assertTrue(store.verify_chain(TENANT_A)['ok'])
        # Rejections happen before storage and append no row.
        before = store.count_entries(TENANT_A)
        rejected = [
            lambda: store.ingest_event(
                TENANT_A, watcher_event(3, entity_id=PII_EMAIL),
                source_module='pilot_signal_watcher'),
            lambda: store.ingest_event(
                TENANT_A, watcher_event(event_id=SECRET_TEXT),
                source_module='pilot_signal_watcher'),
            lambda: store.ingest_event(
                TENANT_A, watcher_event(3, detail={'x': 'a' * 513}),
                source_module='pilot_signal_watcher'),
            lambda: store.ingest_event(
                TENANT_A, watcher_event(3, detail={'x': float('nan')}),
                source_module='pilot_signal_watcher'),
            lambda: store.ingest_event(
                TENANT_A, watcher_event(3, detail={'x': {'a': {'b': {
                    'c': {'d': {'e': {'f': {'g': 1}}}}}}}}),
                source_module='pilot_signal_watcher'),
            lambda: store.ingest_event(
                TENANT_A, watcher_event(3, detail={'x': list(range(201))}),
                source_module='pilot_signal_watcher'),
            lambda: store.ingest_event(
                TENANT_A, watcher_event(3, detail='not-an-object'),
                source_module='pilot_signal_watcher'),
            lambda: store.ingest_event(
                TENANT_A, watcher_event(3, tenant_id=TENANT_B),
                source_module='pilot_signal_watcher'),
            lambda: store.ingest_event(
                TENANT_A, watcher_event(event_id=''),
                source_module='pilot_signal_watcher'),
            lambda: store.ingest_event(
                TENANT_A, watcher_event(3, action='BAD ACTION'),
                source_module='pilot_signal_watcher'),
            lambda: store.ingest_event(
                TENANT_A, watcher_event(3), source_module='bad-module'),
            lambda: store.append_event(
                TENANT_A, source_module='watcher', source_event_id='x',
                action='a', actor='a' * 255),
            lambda: store.append_event(
                TENANT_A, source_module='watcher', source_event_id='x',
                action='a', entity_id='e' * 201),
            lambda: store.ingest_event(
                TENANT_A, watcher_event(3, detail={'x': 'y' * 4096}),
                source_module='pilot_signal_watcher'),
        ]
        for call in rejected:
            with self.assertRaises(AuditMirrorError):
                call()
        self.assertEqual(store.count_entries(TENANT_A), before)
        self.assertTrue(store.verify_chain(TENANT_A)['ok'])
        cleaned, encoded = sanitize_mirror_detail(dirty)
        self.assert_no_sentinels(cleaned)
        self.assert_no_sentinels(encoded)
        self.assertIn('Synthetic structural label', encoded)

    def test_cross_tenant_isolation_empty_reads_and_replay_blocked(self):
        store = make_mirror()
        self.addCleanup(store.close)
        self.assertEqual(store.list_events(TENANT_A)['total'], 0)
        self.assertEqual(store.list_events(TENANT_B)['items'], [])
        self.assertEqual(store.verify_chain(TENANT_A)['checked'], 0)
        self.assertIsNone(store.latest_hash(TENANT_A))
        a_entry = store.ingest_event(
            TENANT_A, watcher_event(7),
            source_module='pilot_signal_watcher')
        self.assertEqual(store.list_events(TENANT_B)['items'], [])
        self.assertIsNone(store.get_entry(TENANT_B, a_entry['mirror_id']))
        self.assertIsNone(store.get_source_event(
            TENANT_B, 'pilot_signal_watcher', '7'))
        self.assertEqual(store.count_entries(TENANT_B), 0)
        self.assertIsNone(store.latest_hash(TENANT_B))
        self.assertEqual(store.verify_chain(TENANT_B)['checked'], 0)
        self.assertEqual(store.verify_chain(TENANT_A)['checked'], 1)
        # Own-tenant reads work; replay with foreign tenant_id is rejected.
        self.assertEqual(
            store.get_entry(TENANT_A, a_entry['mirror_id']), a_entry)
        self.assertEqual(
            store.get_source_event(
                TENANT_A, 'pilot_signal_watcher', '7'), a_entry)
        with self.assertRaises(AuditMirrorValidationError):
            store.ingest_event(
                TENANT_B, watcher_event(7, tenant=TENANT_A),
                source_module='pilot_signal_watcher')
        self.assertEqual(store.count_entries(TENANT_B), 0)
        # Same source id independently mirrored for tenant B.
        b_entry = store.ingest_event(
            TENANT_B, watcher_event(7, tenant=TENANT_B,
                                    detail={'safe': 'tenant-b'}),
            source_module='pilot_signal_watcher')
        self.assertEqual(b_entry['tenant_seq'], 1)
        self.assertEqual(b_entry['prev_hash'], MIRROR_GENESIS)
        self.assertNotEqual(b_entry['entry_hash'], a_entry['entry_hash'])
        self.assertEqual(store.list_events(TENANT_A)['items'], [a_entry])
        self.assertEqual(store.list_events(TENANT_B)['items'], [b_entry])
        self.assertEqual(
            store.get_source_event(
                TENANT_A, 'pilot_signal_watcher', '7'), a_entry)
        self.assertEqual(
            store.get_source_event(
                TENANT_B, 'pilot_signal_watcher', '7'), b_entry)
        self.assertEqual(store.verify_chain(TENANT_A)['checked'], 1)
        self.assertEqual(store.verify_chain(TENANT_B)['checked'], 1)
        all_check = store.verify_chain()
        self.assertTrue(all_check['ok'])
        self.assertEqual(all_check['checked'], 2)
        self.assertEqual(all_check['tenants_checked'], 2)
        with self.assertRaises(AuditMirrorValidationError):
            store.get_entry(TENANT_A, 0)
        with self.assertRaises(AuditMirrorValidationError):
            store.get_entry(' bad', a_entry['mirror_id'])

    def test_deterministic_ordering_filters_and_pagination(self):
        store = make_mirror()
        self.addCleanup(store.close)
        modules = [
            'pilot_signal_watcher', 'pilot_access_agent',
            'pilot_decision_briefs', 'pilot_closure_predictor',
            'pilot_supplier_chaser', 'pilot_signal_watcher',
        ]
        expected = []
        for index, module in enumerate(modules, start=1):
            event = {
                'event_id': index,
                'tenant_id': TENANT_A,
                'action': ('state_changed' if module != 'pilot_supplier_chaser'
                           else 'chase_created'),
                'actor': ACTOR,
                'at': iso(T0 + timedelta(minutes=index)),
                'detail': {'revision': index, 'safe': f'value-{index}'},
            }
            if module == 'pilot_signal_watcher':
                event['signal_id'] = f'sig_{index:024x}'
            elif module == 'pilot_access_agent':
                event['entity_id'] = f'entity-{index}'
            elif module == 'pilot_decision_briefs':
                event['decision_id'] = f'dec_{index:024x}'
            elif module == 'pilot_closure_predictor':
                event['subject_id'] = f'clp_{index:024x}'
            else:
                event['chase_id'] = f'chs_{index:024x}'
            expected.append(store.ingest_event(
                TENANT_A, event, source_module=module))
            if index == 2:
                store.ingest_event(
                    TENANT_B, watcher_event(1, tenant=TENANT_B),
                    source_module='pilot_signal_watcher')
        listing = store.list_events(TENANT_A)
        self.assertEqual(listing['total'], 6)
        self.assertEqual(listing['count'], 6)
        self.assertEqual(listing['order'], 'tenant_seq_asc')
        self.assertEqual([item['tenant_seq'] for item in listing['items']],
                         [1, 2, 3, 4, 5, 6])
        self.assertEqual(listing['items'], expected)
        self.assertEqual(
            [item['tenant_seq'] for item in store.list_events(
                TENANT_A, limit=2, offset=0)['items']], [1, 2])
        self.assertEqual(
            [item['tenant_seq'] for item in store.list_events(
                TENANT_A, limit=2, offset=2)['items']], [3, 4])
        self.assertEqual(
            [item['tenant_seq'] for item in store.list_events(
                TENANT_A, limit=2, offset=4)['items']], [5, 6])
        self.assertEqual(store.list_events(
            TENANT_A, limit=2, offset=6)['items'], [])
        self.assertEqual(
            [item['tenant_seq'] for item in store.list_events(
                TENANT_A, source_module='pilot_signal_watcher')['items']],
            [1, 6])
        self.assertEqual(
            [item['tenant_seq'] for item in store.list_events(
                TENANT_A, action='chase_created')['items']], [5])
        self.assertEqual(
            [item['tenant_seq'] for item in store.list_events(
                TENANT_A, since=iso(T0 + timedelta(minutes=2)),
                until=iso(T0 + timedelta(minutes=4)))['items']], [2, 3, 4])
        self.assertEqual(
            store.list_events(
                TENANT_A, source_module='watcher',
                action='state_changed')['total'], 2)
        with self.assertRaises(AuditMirrorValidationError):
            store.list_events(TENANT_A, source_module='bad')
        with self.assertRaises(AuditMirrorValidationError):
            store.list_events(TENANT_A, action='BAD')
        with self.assertRaises(AuditMirrorValidationError):
            store.list_events(TENANT_A, limit=0)
        with self.assertRaises(AuditMirrorValidationError):
            store.list_events(TENANT_A, limit=501)
        with self.assertRaises(AuditMirrorValidationError):
            store.list_events(TENANT_A, offset=-1)
        with self.assertRaises(AuditMirrorValidationError):
            store.list_events(
                TENANT_A, since=iso(T0 + timedelta(minutes=5)),
                until=iso(T0))
        self.assertTrue(store.verify_chain(TENANT_A)['ok'])
        self.assertTrue(store.verify_chain(TENANT_B)['ok'])

    def test_tampered_rows_and_links_detected_on_verify(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)

            def create(name):
                path = base / f'{name}.sqlite3'
                store = make_mirror(str(path))
                for index in range(1, 4):
                    store.ingest_event(
                        TENANT_A, watcher_event(index),
                        source_module='pilot_signal_watcher')
                self.assertTrue(store.verify_chain(TENANT_A)['ok'])
                return path, store

            path, store = create('detail')
            store.close()
            db = sqlite3.connect(str(path))
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(f'UPDATE {MIRROR_TABLE} SET actor=?', ('tamper',))
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute(f'DELETE FROM {MIRROR_TABLE}')
            db.rollback()
            db.execute('DROP TRIGGER trg_pilot_tenant_audit_mirror_no_update')
            db.execute('DROP TRIGGER trg_pilot_tenant_audit_mirror_no_delete')
            db.execute(
                f'UPDATE {MIRROR_TABLE} SET detail_json=? '
                'WHERE tenant_id=? AND tenant_seq=2',
                ('{"tampered":true}', TENANT_A))
            db.commit()
            db.close()
            reopened = make_mirror(str(path))
            self.addCleanup(reopened.close)
            broken = reopened.verify_chain(TENANT_A)
            self.assertFalse(broken['ok'])
            self.assertEqual(broken['broken_at'], 2)
            self.assertEqual(broken['reason'], 'hash_mismatch')
            self.assertEqual(broken['checked'], 1)
            self.assertFalse(reopened.verify_chain()['ok'])

            path, store = create('prev')
            store.close()
            db = sqlite3.connect(str(path))
            db.execute('DROP TRIGGER trg_pilot_tenant_audit_mirror_no_update')
            db.execute(
                f'UPDATE {MIRROR_TABLE} SET prev_hash=? '
                'WHERE tenant_id=? AND tenant_seq=2',
                ('f' * 64, TENANT_A))
            db.commit()
            db.close()
            reopened = make_mirror(str(path))
            self.addCleanup(reopened.close)
            broken = reopened.verify_chain(TENANT_A)
            self.assertFalse(broken['ok'])
            self.assertEqual(broken['broken_at'], 2)
            self.assertEqual(broken['reason'], 'prev_hash_mismatch')

            path, store = create('gap')
            store.close()
            db = sqlite3.connect(str(path))
            db.execute('DROP TRIGGER trg_pilot_tenant_audit_mirror_no_delete')
            db.execute(
                f'DELETE FROM {MIRROR_TABLE} '
                'WHERE tenant_id=? AND tenant_seq=2', (TENANT_A,))
            db.commit()
            db.close()
            reopened = make_mirror(str(path))
            self.addCleanup(reopened.close)
            broken = reopened.verify_chain(TENANT_A)
            self.assertFalse(broken['ok'])
            self.assertEqual(broken['broken_at'], 3)
            self.assertEqual(broken['reason'], 'sequence_gap')

            path, store = create('entry')
            store.close()
            db = sqlite3.connect(str(path))
            db.execute('DROP TRIGGER trg_pilot_tenant_audit_mirror_no_update')
            db.execute(
                f'UPDATE {MIRROR_TABLE} SET entry_hash=? '
                'WHERE tenant_id=? AND tenant_seq=3',
                ('0' * 64, TENANT_A))
            db.commit()
            db.close()
            reopened = make_mirror(str(path))
            self.addCleanup(reopened.close)
            broken = reopened.verify_chain(TENANT_A)
            self.assertFalse(broken['ok'])
            self.assertEqual(broken['broken_at'], 3)
            self.assertEqual(broken['reason'], 'hash_mismatch')

    def test_private_storage_persistence_closed_quota_clock_and_ast(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'private'
            path = root / 'mirror.sqlite3'
            store = make_mirror(str(path))
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(root.stat().st_mode), 0o700)
            row = store.ingest_event(
                TENANT_A, watcher_event(1),
                source_module='pilot_signal_watcher')
            store.close()
            store.close()
            with self.assertRaises(AuditMirrorStorageError):
                store.list_events(TENANT_A)
            with self.assertRaises(AuditMirrorStorageError):
                store.ingest_event(
                    TENANT_A, watcher_event(2),
                    source_module='pilot_signal_watcher')
            reopened = make_mirror(str(path))
            self.addCleanup(reopened.close)
            self.assertEqual(
                reopened.list_events(TENANT_A)['items'], [row])
            self.assertTrue(reopened.verify_chain(TENANT_A)['ok'])
            self.assertEqual(
                reopened.ingest_event(
                    TENANT_A, watcher_event(1),
                    source_module='pilot_signal_watcher'), row)
            # Symlink and directory paths fail closed.
            link = Path(tmp) / 'link.sqlite3'
            link.symlink_to(path)
            with self.assertRaises(AuditMirrorStorageError):
                make_mirror(link)
            with self.assertRaises(AuditMirrorStorageError):
                make_mirror(tmp)
        # Constructor validation.
        for kwargs in (
                {'now': 'not-callable'},
                {'max_entries_per_tenant': 0},
                {'max_entries_per_tenant': mirror.HARD_MAX_ENTRIES_PER_TENANT + 1},
                {'max_entries_per_tenant': True},
                {'max_detail_chars': 63},
                {'max_detail_chars': mirror.MAX_DETAIL_CHARS + 1}):
            with self.assertRaises(ValueError):
                PilotTenantAuditMirror(':memory:', **kwargs)
        bad_clock = PilotTenantAuditMirror(
            ':memory:', now=lambda: datetime(2026, 1, 1))
        with self.assertRaises(AuditMirrorValidationError):
            bad_clock.ingest_event(
                TENANT_A, watcher_event(1),
                source_module='pilot_signal_watcher')
        self.assertEqual(bad_clock.count_entries(TENANT_A), 0)
        bad_clock.close()
        store = make_mirror()
        self.addCleanup(store.close)
        with self.assertRaises(AuditMirrorValidationError):
            store.ingest_event(
                TENANT_A, watcher_event(1, at=datetime(2026, 1, 1)),
                source_module='pilot_signal_watcher')
        with self.assertRaises(AuditMirrorValidationError):
            store.ingest_event(
                TENANT_A, watcher_event(1, at='not-a-timestamp'),
                source_module='pilot_signal_watcher')
        self.assertEqual(store.count_entries(TENANT_A), 0)
        # AST import guard: stdlib + local tenant_auth/tenant_audit only.
        source = Path(mirror.__file__).read_text(encoding='utf-8')
        self.assertNotIn('urlopen', source)
        self.assertNotIn('create_connection', source)
        self.assertNotIn(SECRET_MARKER, source)
        tree = ast.parse(source)
        imported = set()
        from_imports = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split('.')[0]
                                for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                if node.level == 1:
                    from_imports.add(node.module)
                else:
                    imported.add((node.module or '').split('.')[0])
        self.assertEqual(imported, {
            '__future__', 'datetime', 'hashlib', 'json', 'math', 'os',
            'pathlib', 're', 'sqlite3', 'threading', 'time'})
        self.assertEqual(from_imports, {'tenant_auth', 'tenant_audit'})
        forbidden = {
            'socket', 'ssl', 'http', 'urllib', 'requests', 'httpx',
            'smtplib', 'email', 'ftplib', 'subprocess', 'asyncio', 'aiohttp',
            'openai', 'anthropic', 'mining_server',
        }
        self.assertFalse(imported & forbidden)


if __name__ == '__main__':
    unittest.main()
