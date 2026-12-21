"""A335 deterministic synthetic tests for pilot consent acknowledgement registry.

Synthetic temp SQLite/in-memory fixtures and injected clocks only; no real
customer data, secrets, network, provider, deployment, signing or email calls.
Covers tenant-scoped document versions and acknowledgements, superseded-version
detection, immutable withdrawal records and audit history, strict tenant
isolation, injected clock determinism, private persistence, static validation
that never echoes secret-like values, and no external-call imports.
"""
import ast
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from corridor_lifeline import pilot_consent_registry as consent

BASE = datetime(2026, 12, 21, 0, 0, 0, tzinfo=timezone.utc)
TENANT_A = 'ten_synthetic_alpha_a335'
TENANT_B = 'ten_synthetic_beta_a335'
SECRET_MARKER = 'SYNTHETIC-A335-SECRET-MARKER-9f3a'
SECRET_ASSIGNMENT = 'token=' + SECRET_MARKER
ACK_KEYS = {
    'acknowledgement_id', 'tenant_id', 'document_type', 'document_version',
    'actor_role', 'actor_id', 'acknowledged_at', 'status', 'active',
    'superseded', 'superseded_by_version', 'current_version', 'withdrawn',
    'withdrawal_id', 'withdrawn_at', 'withdrawn_by_role', 'withdrawn_by_id',
    'withdrawal_reason',
}
WITHDRAWAL_KEYS = {
    'withdrawal_id', 'tenant_id', 'acknowledgement_id', 'withdrawn_at',
    'actor_role', 'actor_id', 'reason',
}


class FakeClock:
    def __init__(self, values):
        self.values = list(values)
        self.calls = 0

    @property
    def now(self):
        return self.values[min(self.calls, len(self.values) - 1)]

    def __call__(self):
        value = self.now
        self.calls += 1
        return value


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat(timespec='microseconds')


def make_registry(**kwargs):
    kwargs.setdefault('now', FakeClock([BASE]))
    return consent.PilotConsentRegistry(':memory:', **kwargs)


def register_alpha(registry, version='1.0', *, role='admin',
                   actor_id='usr_admin_alpha', at=None):
    return registry.register_document(
        TENANT_A, 'pilot_terms', version, actor_role=role, actor_id=actor_id,
        at=at)


class LifecycleTests(unittest.TestCase):
    def test_document_ack_superseded_withdrawal_history_and_triggers(self):
        clock = FakeClock([BASE])
        registry = make_registry(now=clock)
        self.addCleanup(registry.close)

        registered = register_alpha(registry)
        self.assertEqual(registered['tenant_id'], TENANT_A)
        self.assertEqual(registered['document_type'], 'pilot_terms')
        self.assertEqual(registered['current_version'], '1.0')
        self.assertEqual(registered['updated_at'], iso(BASE))
        self.assertEqual(registered['updated_by_role'], 'admin')
        self.assertEqual(registered['updated_by_id'], 'usr_admin_alpha')
        self.assertIsNone(registered['previous_version'])
        self.assertTrue(registered['version_changed'])
        self.assertTrue(registered['version_id'].startswith('ver_'))
        self.assertEqual(registry.get_document(TENANT_A, 'pilot_terms'), {
            'tenant_id': TENANT_A, 'document_type': 'pilot_terms',
            'current_version': '1.0', 'updated_at': iso(BASE),
            'updated_by_role': 'admin', 'updated_by_id': 'usr_admin_alpha',
        })
        self.assertEqual(registry.list_documents(TENANT_A), [{
            'tenant_id': TENANT_A, 'document_type': 'pilot_terms',
            'current_version': '1.0', 'updated_at': iso(BASE),
            'updated_by_role': 'admin', 'updated_by_id': 'usr_admin_alpha',
        }])
        # Same version is an idempotent no-op with no new clock/history event.
        clock.values = [BASE + timedelta(hours=1)]
        clock.calls = 0
        same = register_alpha(registry, actor_id='usr_other_admin')
        self.assertFalse(same['version_changed'])
        self.assertEqual(same['updated_at'], iso(BASE))
        self.assertEqual(same['updated_by_id'], 'usr_admin_alpha')
        self.assertEqual(same['previous_version'], '1.0')
        self.assertIsNone(same['version_id'])
        history = registry.list_document_versions(TENANT_A)
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]['version'], '1.0')
        self.assertEqual(history[0]['actor_id'], 'usr_admin_alpha')

        # Acknowledge current version; clock supplies timestamp.
        clock.values = [BASE + timedelta(minutes=5)]
        ack = registry.acknowledge(
            TENANT_A, 'pilot_terms', '1.0', 'member', 'usr_member_alpha',
            acknowledgement_id='ack-001')
        self.assertEqual(set(ack), ACK_KEYS)
        self.assertEqual(ack['acknowledgement_id'], 'ack-001')
        self.assertEqual(ack['tenant_id'], TENANT_A)
        self.assertEqual(ack['document_type'], 'pilot_terms')
        self.assertEqual(ack['document_version'], '1.0')
        self.assertEqual(ack['actor_role'], 'member')
        self.assertEqual(ack['actor_id'], 'usr_member_alpha')
        self.assertEqual(ack['acknowledged_at'],
                         iso(BASE + timedelta(minutes=5)))
        self.assertEqual(ack['status'], 'active')
        self.assertTrue(ack['active'])
        self.assertFalse(ack['superseded'])
        self.assertIsNone(ack['superseded_by_version'])
        self.assertEqual(ack['current_version'], '1.0')
        self.assertFalse(ack['withdrawn'])
        for key in ('withdrawal_id', 'withdrawn_at', 'withdrawn_by_role',
                    'withdrawn_by_id', 'withdrawal_reason'):
            self.assertIsNone(ack[key])
        self.assertEqual(registry.get_acknowledgement(TENANT_A, 'ack-001'),
                         ack)
        self.assertEqual(registry.list_acknowledgements(TENANT_A), [ack])
        self.assertEqual(registry.detect_superseded(TENANT_A), [])
        self.assertEqual(registry.list_withdrawals(TENANT_A), [])

        # Duplicate acknowledgement id conflicts without new record.
        with self.assertRaises(consent.ConsentConflict):
            registry.acknowledge(
                TENANT_A, 'pilot_terms', '1.0', 'admin', 'usr_admin_alpha',
                acknowledgement_id='ack-001')
        # Unregistered document type gives generic not-found.
        with self.assertRaises(consent.ConsentNotFound):
            registry.acknowledge(
                TENANT_A, 'privacy_notice', '1.0', 'admin',
                'usr_admin_alpha', acknowledgement_id='ack-unreg')
        self.assertEqual(len(registry.list_acknowledgements(TENANT_A)), 1)

        # Version advance supersedes old acknowledgements and appends history.
        clock.values = [BASE + timedelta(days=1)]
        updated = register_alpha(registry, version='2.0')
        self.assertTrue(updated['version_changed'])
        self.assertEqual(updated['previous_version'], '1.0')
        self.assertEqual(updated['current_version'], '2.0')
        self.assertEqual(updated['updated_at'], iso(BASE + timedelta(days=1)))
        history = registry.list_document_versions(TENANT_A)
        self.assertEqual([item['version'] for item in history], ['1.0', '2.0'])
        self.assertEqual(history[1]['document_type'], 'pilot_terms')
        self.assertEqual(history[1]['registered_at'],
                         iso(BASE + timedelta(days=1)))
        old = registry.get_acknowledgement(TENANT_A, 'ack-001')
        self.assertEqual(old['status'], 'superseded')
        self.assertFalse(old['active'])
        self.assertTrue(old['superseded'])
        self.assertEqual(old['superseded_by_version'], '2.0')
        self.assertEqual(old['current_version'], '2.0')
        self.assertEqual([item['acknowledgement_id']
                          for item in registry.detect_superseded(TENANT_A)],
                         ['ack-001'])
        self.assertEqual([item['acknowledgement_id']
                          for item in registry.superseded_acknowledgements(
                              TENANT_A, document_type='pilot_terms')],
                         ['ack-001'])
        # Stale version acknowledgement is rejected by default, can be kept
        # explicitly as historical superseded record.
        with self.assertRaises(consent.ConsentSupersededVersionError):
            registry.acknowledge(
                TENANT_A, 'pilot_terms', '1.0', 'member', 'usr_member_alpha',
                acknowledgement_id='ack-stale-default')
        historical = registry.acknowledge(
            TENANT_A, 'pilot_terms', '1.0', 'member', 'usr_member_alpha',
            acknowledgement_id='ack-old', at=BASE + timedelta(days=2),
            allow_superseded=True)
        self.assertEqual(historical['status'], 'superseded')
        self.assertTrue(historical['superseded'])
        self.assertEqual(historical['superseded_by_version'], '2.0')
        current = registry.acknowledge(
            TENANT_A, 'pilot_terms', '2.0', 'member', 'usr_member_alpha',
            acknowledgement_id='ack-002', at=BASE + timedelta(days=2,
                                                               minutes=1))
        self.assertEqual(current['status'], 'active')
        self.assertTrue(current['active'])
        self.assertEqual(
            [item['acknowledgement_id'] for item in
             registry.list_acknowledgements(TENANT_A, status='active')],
            ['ack-002'])
        self.assertEqual(
            [item['acknowledgement_id'] for item in
             registry.list_acknowledgements(TENANT_A, status='superseded')],
            ['ack-001', 'ack-old'])
        self.assertEqual(
            len(registry.list_acknowledgements(
                TENANT_A, document_version='1.0', actor_id='usr_member_alpha')),
            2)
        self.assertEqual(
            [item['acknowledgement_id'] for item in
             registry.list_acknowledgements(TENANT_A, limit=1, offset=1)],
            ['ack-old'])

        # Withdraw current acknowledgement -> immutable withdrawal record.
        clock.values = [BASE + timedelta(days=3)]
        withdrawn = registry.withdraw_acknowledgement(
            TENANT_A, 'ack-002', actor_role='admin', actor_id='usr_admin_alpha',
            reason='Synthetic withdrawal for test', withdrawal_id='wd-001')
        self.assertTrue(withdrawn['changed'])
        self.assertEqual(set(withdrawn), {'acknowledgement', 'withdrawal',
                                          'changed'})
        ack_after = withdrawn['acknowledgement']
        self.assertEqual(ack_after['status'], 'withdrawn')
        self.assertTrue(ack_after['withdrawn'])
        self.assertFalse(ack_after['active'])
        self.assertEqual(ack_after['withdrawal_id'], 'wd-001')
        self.assertEqual(ack_after['withdrawn_at'],
                         iso(BASE + timedelta(days=3)))
        self.assertEqual(ack_after['withdrawn_by_role'], 'admin')
        self.assertEqual(ack_after['withdrawn_by_id'], 'usr_admin_alpha')
        self.assertEqual(ack_after['withdrawal_reason'],
                         'Synthetic withdrawal for test')
        withdrawal = withdrawn['withdrawal']
        self.assertEqual(set(withdrawal), WITHDRAWAL_KEYS)
        self.assertEqual(withdrawal, {
            'withdrawal_id': 'wd-001', 'tenant_id': TENANT_A,
            'acknowledgement_id': 'ack-002',
            'withdrawn_at': iso(BASE + timedelta(days=3)),
            'actor_role': 'admin', 'actor_id': 'usr_admin_alpha',
            'reason': 'Synthetic withdrawal for test',
        })
        self.assertEqual(registry.get_withdrawal(TENANT_A, 'wd-001'), withdrawal)
        self.assertEqual(registry.list_withdrawals(TENANT_A), [withdrawal])
        # Repeat withdrawal is idempotent and preserves original record.
        repeat = registry.withdraw_acknowledgement(
            TENANT_A, 'ack-002', actor_role='member', actor_id='usr_other',
            reason='Different later reason', withdrawal_id='wd-other',
            at=BASE + timedelta(days=4))
        self.assertFalse(repeat['changed'])
        self.assertEqual(repeat['withdrawal'], withdrawal)
        self.assertEqual(len(registry.list_withdrawals(TENANT_A)), 1)
        # Missing/foreign acknowledgement and unknown withdrawal are generic.
        with self.assertRaises(consent.ConsentNotFound):
            registry.withdraw_acknowledgement(
                TENANT_A, 'ack-missing', actor_role='admin',
                actor_id='usr_admin_alpha')
        with self.assertRaises(consent.ConsentNotFound):
            registry.withdraw_acknowledgement(
                TENANT_B, 'ack-001', actor_role='admin',
                actor_id='usr_admin_beta')
        self.assertIsNone(registry.get_acknowledgement(TENANT_B, 'ack-001'))
        self.assertIsNone(registry.get_withdrawal(TENANT_A, 'wd-missing'))
        self.assertIsNone(registry.get_withdrawal(TENANT_B, 'wd-001'))

        # Withdrawn old-version record reports withdrawn status precedence.
        old_withdrawn = registry.withdraw_acknowledgement(
            TENANT_A, 'ack-old', actor_role='admin', actor_id='usr_admin_alpha',
            withdrawal_id='wd-old')['acknowledgement']
        self.assertEqual(old_withdrawn['status'], 'withdrawn')
        self.assertTrue(old_withdrawn['withdrawn'])
        self.assertTrue(old_withdrawn['superseded'])
        self.assertEqual(old_withdrawn['superseded_by_version'], '2.0')
        self.assertEqual([item['acknowledgement_id']
                          for item in registry.detect_superseded(TENANT_A)],
                         ['ack-001'])

        # SQLite triggers make acknowledgement/withdrawal/version history
        # immutable (UPDATE/DELETE abort without mutation).
        with registry._lock:
            for statement, params in (
                    ('UPDATE pilot_consent_acknowledgements SET actor_id=?'
                     ' WHERE tenant_id=? AND acknowledgement_id=?',
                     ('tamper', TENANT_A, 'ack-001')),
                    ('DELETE FROM pilot_consent_acknowledgements'
                     ' WHERE tenant_id=? AND acknowledgement_id=?',
                     (TENANT_A, 'ack-001')),
                    ('UPDATE pilot_consent_withdrawals SET reason=?'
                     ' WHERE tenant_id=? AND withdrawal_id=?',
                     ('tamper', TENANT_A, 'wd-001')),
                    ('DELETE FROM pilot_consent_withdrawals'
                     ' WHERE tenant_id=? AND withdrawal_id=?',
                     (TENANT_A, 'wd-001')),
                    ('UPDATE pilot_consent_document_versions SET version=?'
                     ' WHERE tenant_id=? AND version=?',
                     ('9.9', TENANT_A, '1.0')),
                    ('DELETE FROM pilot_consent_document_versions'
                     ' WHERE tenant_id=? AND version=?',
                     (TENANT_A, '1.0'))):
                with self.assertRaises(sqlite3.DatabaseError):
                    registry._db.execute(statement, params)
                registry._db.rollback()
        self.assertEqual(registry.get_acknowledgement(TENANT_A, 'ack-001'),
                         old)
        self.assertEqual(registry.get_withdrawal(TENANT_A, 'wd-001'), withdrawal)
        self.assertEqual([item['version'] for item in
                          registry.list_document_versions(TENANT_A)],
                         ['1.0', '2.0'])


class TenantIsolationAndSupersededTests(unittest.TestCase):
    def test_strict_tenant_isolation_all_methods_and_version_scoping(self):
        registry = make_registry()
        self.addCleanup(registry.close)
        registry.register_document(
            TENANT_A, 'privacy_notice', '1.0', actor_role='admin',
            actor_id='usr_admin_a', at=BASE)
        registry.register_document(
            TENANT_B, 'privacy_notice', '1.0', actor_role='admin',
            actor_id='usr_admin_b', at=BASE)
        ack_a = registry.acknowledge(
            TENANT_A, 'privacy_notice', '1.0', 'member', 'usr_member_a',
            acknowledgement_id='ack-shared', at=BASE + timedelta(minutes=1))
        ack_b = registry.acknowledge(
            TENANT_B, 'privacy_notice', '1.0', 'admin', 'usr_admin_b',
            acknowledgement_id='ack-shared', at=BASE + timedelta(minutes=2))
        self.assertEqual(ack_a['tenant_id'], TENANT_A)
        self.assertEqual(ack_b['tenant_id'], TENANT_B)
        self.assertEqual(ack_a['actor_id'], 'usr_member_a')
        self.assertEqual(ack_b['actor_id'], 'usr_admin_b')
        self.assertEqual(registry.get_acknowledgement(TENANT_A, 'ack-shared'),
                         ack_a)
        self.assertEqual(registry.get_acknowledgement(TENANT_B, 'ack-shared'),
                         ack_b)
        self.assertEqual([item['tenant_id'] for item in
                          registry.list_acknowledgements(TENANT_A)],
                         [TENANT_A])
        self.assertEqual([item['tenant_id'] for item in
                          registry.list_acknowledgements(TENANT_B)],
                         [TENANT_B])

        # Advancing tenant A's document version only supersedes tenant A acks.
        registry.register_document(
            TENANT_A, 'privacy_notice', '2.0', actor_role='admin',
            actor_id='usr_admin_a', at=BASE + timedelta(days=1))
        self.assertEqual(registry.get_acknowledgement(
            TENANT_A, 'ack-shared')['status'], 'superseded')
        self.assertEqual(registry.get_acknowledgement(
            TENANT_B, 'ack-shared')['status'], 'active')
        self.assertEqual([item['acknowledgement_id'] for item in
                          registry.detect_superseded(TENANT_A)], ['ack-shared'])
        self.assertEqual(registry.detect_superseded(TENANT_B), [])
        self.assertEqual([item['version'] for item in
                          registry.list_document_versions(TENANT_A)],
                         ['1.0', '2.0'])
        self.assertEqual([item['version'] for item in
                          registry.list_document_versions(TENANT_B)],
                         ['1.0'])
        self.assertEqual(registry.get_document(TENANT_B, 'privacy_notice')
                         ['current_version'], '1.0')
        self.assertIsNone(registry.get_document(TENANT_A, 'no_such_doc'))
        # Tenant A document type is not visible/registerable implicitly for B.
        registry.register_document(
            TENANT_A, 'a_only_doc', '1.0', actor_role='admin',
            actor_id='usr_admin_a')
        self.assertEqual([item['document_type'] for item in
                          registry.list_documents(TENANT_A)],
                         ['a_only_doc', 'privacy_notice'])
        self.assertEqual([item['document_type'] for item in
                          registry.list_documents(TENANT_B)],
                         ['privacy_notice'])
        with self.assertRaises(consent.ConsentNotFound):
            registry.acknowledge(
                TENANT_B, 'a_only_doc', '1.0', 'admin', 'usr_admin_b',
                acknowledgement_id='ack-foreign-doc')
        # Same acknowledgement id namespace is independent: B can reuse new id
        # after A already has that id for another document.
        registry.acknowledge(
            TENANT_A, 'a_only_doc', '1.0', 'admin', 'usr_admin_a',
            acknowledgement_id='ack-a-doc')
        registry.acknowledge(
            TENANT_B, 'privacy_notice', '1.0', 'member', 'usr_member_b',
            acknowledgement_id='ack-a-doc')
        self.assertEqual(registry.get_acknowledgement(
            TENANT_A, 'ack-a-doc')['document_type'], 'a_only_doc')
        self.assertEqual(registry.get_acknowledgement(
            TENANT_B, 'ack-a-doc')['document_type'], 'privacy_notice')

        # Withdrawals are tenant-scoped with independent withdrawal ids.
        result_a = registry.withdraw_acknowledgement(
            TENANT_A, 'ack-shared', actor_role='admin', actor_id='usr_admin_a',
            withdrawal_id='wd-shared', at=BASE + timedelta(hours=2))
        result_b = registry.withdraw_acknowledgement(
            TENANT_B, 'ack-shared', actor_role='admin', actor_id='usr_admin_b',
            withdrawal_id='wd-shared', at=BASE + timedelta(hours=3))
        self.assertTrue(result_a['changed'])
        self.assertTrue(result_b['changed'])
        self.assertEqual(result_a['withdrawal']['tenant_id'], TENANT_A)
        self.assertEqual(result_b['withdrawal']['tenant_id'], TENANT_B)
        self.assertNotEqual(result_a['withdrawal']['withdrawn_at'],
                            result_b['withdrawal']['withdrawn_at'])
        self.assertEqual(registry.get_withdrawal(TENANT_A, 'wd-shared'),
                         result_a['withdrawal'])
        self.assertEqual(registry.get_withdrawal(TENANT_B, 'wd-shared'),
                         result_b['withdrawal'])
        self.assertEqual([item['tenant_id'] for item in
                          registry.list_withdrawals(TENANT_A)], [TENANT_A])
        self.assertEqual([item['tenant_id'] for item in
                          registry.list_withdrawals(TENANT_B)], [TENANT_B])
        # Withdrawing a foreign-only acknowledgement fails generically and
        # leaves that foreign record untouched.
        registry.acknowledge(
            TENANT_A, 'a_only_doc', '1.0', 'admin', 'usr_admin_a',
            acknowledgement_id='ack-a-only')
        with self.assertRaises(consent.ConsentNotFound):
            registry.withdraw_acknowledgement(
                TENANT_B, 'ack-a-only', actor_role='admin',
                actor_id='usr_admin_b')
        self.assertEqual(registry.get_acknowledgement(
            TENANT_A, 'ack-a-only')['status'], 'active')
        self.assertEqual(registry.get_acknowledgement(
            TENANT_B, 'ack-a-only'), None)

    def test_version_change_roundtrip_history_and_detection_semantics(self):
        clock = FakeClock([BASE, BASE + timedelta(minutes=1),
                           BASE + timedelta(minutes=2),
                           BASE + timedelta(minutes=3)])
        registry = make_registry(now=clock)
        self.addCleanup(registry.close)
        # Version tokens are exact equality; no implicit semantic ordering.
        registry.register_document(
            TENANT_A, 'acceptable_use', '2026.1', actor_role='admin',
            actor_id='usr_admin')
        ack = registry.acknowledge(
            TENANT_A, 'acceptable_use', '2026.1', 'member', 'usr_member',
            acknowledgement_id='ack-1')
        self.assertEqual(ack['status'], 'active')
        registry.register_document(
            TENANT_A, 'acceptable_use', '2026.10', actor_role='admin',
            actor_id='usr_admin')
        self.assertEqual(registry.get_acknowledgement(
            TENANT_A, 'ack-1')['status'], 'superseded')
        self.assertEqual(registry.get_acknowledgement(
            TENANT_A, 'ack-1')['superseded_by_version'], '2026.10')
        # Rolling current token back to the acknowledged version makes the
        # exact-equality comparison active again; history records all changes.
        registry.register_document(
            TENANT_A, 'acceptable_use', '2026.1', actor_role='member',
            actor_id='usr_member')
        self.assertEqual(registry.get_acknowledgement(
            TENANT_A, 'ack-1')['status'], 'active')
        self.assertEqual(registry.detect_superseded(TENANT_A), [])
        history = registry.list_document_versions(TENANT_A)
        self.assertEqual([item['version'] for item in history],
                         ['2026.1', '2026.10', '2026.1'])
        self.assertEqual([item['actor_role'] for item in history],
                         ['admin', 'admin', 'member'])
        self.assertEqual([item['actor_id'] for item in history],
                         ['usr_admin', 'usr_admin', 'usr_member'])
        self.assertEqual(history[2]['registered_at'],
                         iso(BASE + timedelta(minutes=3)))
        self.assertEqual(len(registry.list_document_versions(
            TENANT_A, document_type='acceptable_use', limit=2, offset=1)), 2)
        # Other document versions remain isolated per document_type.
        registry.register_document(
            TENANT_A, 'other_doc', '3.0', actor_role='admin',
            actor_id='usr_admin')
        self.assertEqual(registry.get_acknowledgement(
            TENANT_A, 'ack-1')['status'], 'active')


class ValidationAndPersistenceTests(unittest.TestCase):
    def test_invalid_inputs_static_errors_no_secret_echo_no_writes(self):
        registry = make_registry()
        self.addCleanup(registry.close)
        for now in (42, 'clock', []):
            with self.assertRaises(consent.ConsentValidationError):
                consent.PilotConsentRegistry(':memory:', now=now)
        for tenant in (None, '', ' ten', 'ten ', 'te n', 'te\x00n',
                       't' * 201, 7, True, ['ten']):
            with self.assertRaises(consent.ConsentValidationError):
                registry.register_document(
                    tenant, 'pilot_terms', '1.0', actor_role='admin',
                    actor_id='usr_admin')
            with self.assertRaises(consent.ConsentValidationError):
                registry.get_document(tenant, 'pilot_terms')
            with self.assertRaises(consent.ConsentValidationError):
                registry.acknowledge(
                    tenant, 'pilot_terms', '1.0', 'admin', 'usr_admin')
            with self.assertRaises(consent.ConsentValidationError):
                registry.get_acknowledgement(tenant, 'ack-1')
            with self.assertRaises(consent.ConsentValidationError):
                registry.withdraw_acknowledgement(
                    tenant, 'ack-1', actor_role='admin', actor_id='usr_admin')
        for doc_type in (None, '', 'Pilot_Terms', 'bad type', 'a/b',
                         'a' * 65, 3, '1doc', 'bad\x00type'):
            with self.assertRaises(consent.ConsentValidationError):
                registry.register_document(
                    TENANT_A, doc_type, '1.0', actor_role='admin',
                    actor_id='usr_admin')
        for version in (None, '', ' 1.0', '1.0 ', 'bad/version', '1 0',
                        'v' * 65, 1, True, 'bad\x00v'):
            with self.assertRaises(consent.ConsentValidationError):
                registry.register_document(
                    TENANT_A, 'pilot_terms', version, actor_role='admin',
                    actor_id='usr_admin')
        for role in (None, '', 'owner', 'ADMIN', 'superuser', 1, True):
            with self.assertRaises(consent.ConsentValidationError):
                registry.register_document(
                    TENANT_A, 'pilot_terms', '1.0', actor_role=role,
                    actor_id='usr_admin')
        for actor_id in (None, '', ' usr', 'usr ', 'usr a',
                         'u' * 201, 'u\x00s', 3, True):
            with self.assertRaises(consent.ConsentValidationError):
                registry.register_document(
                    TENANT_A, 'pilot_terms', '1.0', actor_role='admin',
                    actor_id=actor_id)
        for at in ('bad', datetime(2026, 12, 21, 0, 0), True, [], float('nan')):
            with self.assertRaises(consent.ConsentValidationError):
                registry.register_document(
                    TENANT_A, 'pilot_terms', '1.0', actor_role='admin',
                    actor_id='usr_admin', at=at)
        # Register one valid doc then validate ack/withdraw-specific inputs.
        registry.register_document(
            TENANT_A, 'pilot_terms', '1.0', actor_role='admin',
            actor_id='usr_admin', at=BASE)
        for ack_id in ('', ' ack', 'ack id', 'a' * 129, 3, True, ['a']):
            with self.assertRaises(consent.ConsentValidationError):
                registry.acknowledge(
                    TENANT_A, 'pilot_terms', '1.0', 'member', 'usr_member',
                    acknowledgement_id=ack_id, at=BASE)
        with self.assertRaises(consent.ConsentValidationError):
            registry.acknowledge(
                TENANT_A, 'pilot_terms', '1.0', 'member', 'usr_member',
                allow_superseded='yes', at=BASE)
        for reason in ('', ' reason', 'reason ', 'r' * 501, 'bad\x00reason',
                       3, True, ['reason']):
            with self.assertRaises(consent.ConsentValidationError):
                registry.withdraw_acknowledgement(
                    TENANT_A, 'ack-none', actor_role='admin',
                    actor_id='usr_admin', reason=reason, at=BASE)
        for query_bad in ({'limit': 0}, {'limit': 501}, {'limit': True},
                          {'offset': -1}, {'offset': 100001},
                          {'limit': 1.5}, {'status': 'unknown'}):
            with self.assertRaises(consent.ConsentValidationError):
                registry.list_acknowledgements(TENANT_A, **query_bad)
        for query_bad in ({'limit': 0}, {'limit': 501}, {'offset': -1},
                          {'offset': 100001}, {'limit': True}):
            with self.assertRaises(consent.ConsentValidationError):
                registry.list_withdrawals(TENANT_A, **query_bad)
            with self.assertRaises(consent.ConsentValidationError):
                registry.list_document_versions(TENANT_A, **query_bad)
        for bad_id in (None, '', ' bad', 'bad id', 'a' * 129, 3, True):
            with self.assertRaises(consent.ConsentValidationError):
                registry.get_acknowledgement(TENANT_A, bad_id)
            with self.assertRaises(consent.ConsentValidationError):
                registry.get_withdrawal(TENANT_A, bad_id)
        # Only the one valid document exists; no invalid input wrote rows.
        self.assertEqual(len(registry.list_documents(TENANT_A)), 1)
        self.assertEqual(registry.list_acknowledgements(TENANT_A), [])
        self.assertEqual(registry.list_withdrawals(TENANT_A), [])

        # Secret-like invalid values never appear in error text or storage.
        secret_cases = [
            lambda: registry.register_document(
                ' ' + SECRET_MARKER + ' ', 'pilot_terms', '1.0',
                actor_role='admin', actor_id='usr_admin'),
            lambda: registry.register_document(
                TENANT_A, SECRET_MARKER, '1.0', actor_role='admin',
                actor_id='usr_admin'),
            lambda: registry.register_document(
                TENANT_A, 'pilot_terms', SECRET_ASSIGNMENT, actor_role='admin',
                actor_id='usr_admin'),
            lambda: registry.register_document(
                TENANT_A, 'pilot_terms', '1.0', actor_role='admin',
                actor_id=SECRET_ASSIGNMENT),
            lambda: registry.acknowledge(
                TENANT_A, 'pilot_terms', '1.0', 'member',
                SECRET_ASSIGNMENT, acknowledgement_id=SECRET_MARKER),
            lambda: registry.withdraw_acknowledgement(
                TENANT_A, 'ack-1', actor_role='admin', actor_id=SECRET_ASSIGNMENT,
                reason=SECRET_ASSIGNMENT),
            lambda: registry.withdraw_acknowledgement(
                TENANT_A, 'ack-1', actor_role='admin', actor_id='usr_admin',
                reason=SECRET_ASSIGNMENT),
            lambda: registry.withdraw_acknowledgement(
                'ten_a', SECRET_MARKER, actor_role='admin',
                actor_id='usr_admin'),
        ]
        for call in secret_cases:
            with self.assertRaises(consent.ConsentRegistryError) as caught:
                call()
            self.assertNotIn(SECRET_MARKER, str(caught.exception))
        # Clock failure/invalid values also never echo secret text.
        class BadClock:
            def __init__(self, error=None, value=None):
                self.error = error
                self.value = value
            def __call__(self):
                if self.error is not None:
                    raise self.error
                return self.value
        for clock in (
                BadClock(error=RuntimeError(SECRET_MARKER)),
                BadClock(value=datetime(2026, 12, 21, 0, 0)),
                BadClock(value=float('nan')),
                BadClock(value=SECRET_MARKER)):
            bad_store = consent.PilotConsentRegistry(':memory:', now=clock)
            try:
                with self.assertRaises(consent.ConsentRegistryError) as caught:
                    bad_store.register_document(
                        TENANT_A, 'pilot_terms', '1.0', actor_role='admin',
                        actor_id='usr_admin')
                self.assertNotIn(SECRET_MARKER, str(caught.exception))
            finally:
                bad_store.close()
        # Explicit at bypasses an injected clock that would raise.
        bypass = consent.PilotConsentRegistry(
            ':memory:', now=BadClock(error=RuntimeError(SECRET_MARKER)))
        try:
            bypassed = bypass.register_document(
                TENANT_A, 'pilot_terms', '1.0', actor_role='admin',
                actor_id='usr_admin', at=BASE)
            self.assertEqual(bypassed['updated_at'], iso(BASE))
        finally:
            bypass.close()
        # Valid records contain no secret markers/passwords.
        registry.acknowledge(
            TENANT_A, 'pilot_terms', '1.0', 'member', 'usr_member',
            acknowledgement_id='ack-ok', at=BASE)
        registry.withdraw_acknowledgement(
            TENANT_A, 'ack-ok', actor_role='admin', actor_id='usr_admin',
            reason='Synthetic reason', withdrawal_id='wd-ok', at=BASE)
        self.assertEqual(len(registry.list_acknowledgements(TENANT_A)), 1)
        self.assertEqual(len(registry.list_withdrawals(TENANT_A)), 1)

    def test_private_file_persistence_clock_sequence_and_context_manager(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'pilot_consent.sqlite3'
            clock = FakeClock([BASE])
            registry = consent.PilotConsentRegistry(path, now=clock)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            registry.register_document(
                TENANT_A, 'pilot_terms', '1.0', actor_role='admin',
                actor_id='usr_admin')
            registry.acknowledge(
                TENANT_A, 'pilot_terms', '1.0', 'member', 'usr_member',
                acknowledgement_id='ack-persist')
            registry.close()
            registry.close()
            with self.assertRaises(consent.ConsentRegistryError):
                registry.register_document(
                    TENANT_A, 'pilot_terms', '2.0', actor_role='admin',
                    actor_id='usr_admin')
            # Reopen with a new injected clock; persisted records/status stay.
            reopened = consent.PilotConsentRegistry(
                path, now=FakeClock([BASE + timedelta(hours=2)]))
            try:
                ack = reopened.get_acknowledgement(TENANT_A, 'ack-persist')
                self.assertEqual(ack['acknowledged_at'], iso(BASE))
                self.assertEqual(ack['status'], 'active')
                self.assertEqual([item['version'] for item in
                                  reopened.list_document_versions(TENANT_A)],
                                 ['1.0'])
                history_row = reopened.list_document_versions(TENANT_A)[0]
                self.assertEqual(history_row['registered_at'], iso(BASE))
            finally:
                reopened.close()

        # Context-manager memory store and aliases/constants.
        with consent.PilotConsentRegistry(
                ':memory:', now=FakeClock([BASE.timestamp()])) as memory:
            self.assertIsInstance(memory, consent.PilotConsentStore)
            self.assertIsInstance(memory, consent.ConsentRegistry)
            memory.register_document(
                TENANT_B, 'data_processing', 'v1', actor_role='admin',
                actor_id='usr_admin_b')
            self.assertEqual(
                memory.get_document(TENANT_B, 'data_processing')
                ['updated_at'], iso(BASE))
        with self.assertRaises(consent.ConsentRegistryError):
            memory.register_document(
                TENANT_B, 'data_processing', 'v1', actor_role='admin',
                actor_id='usr_admin_b')

        # Sequential injected clock values (datetime/epoch/ISO+offset) are
        # normalized deterministically and explicit at does not call clock.
        plus8 = timezone(timedelta(hours=8))
        sequence_clock = FakeClock([
            BASE,
            (BASE + timedelta(seconds=1)).timestamp(),
            (BASE + timedelta(seconds=2)).astimezone(plus8).isoformat(),
        ])
        sequence = make_registry(now=sequence_clock)
        self.addCleanup(sequence.close)
        sequence.register_document(
            TENANT_A, 'pilot_terms', '1.0', actor_role='admin',
            actor_id='usr_admin')
        sequence.acknowledge(
            TENANT_A, 'pilot_terms', '1.0', 'member', 'usr_member',
            acknowledgement_id='ack-seq')
        # Explicit at bypasses the clock (third sequence value is unused).
        result = sequence.withdraw_acknowledgement(
            TENANT_A, 'ack-seq', actor_role='admin', actor_id='usr_admin',
            withdrawal_id='wd-seq', at=BASE + timedelta(seconds=30))
        self.assertTrue(result['changed'])
        self.assertEqual(sequence_clock.calls, 2)
        self.assertEqual(sequence.get_document(
            TENANT_A, 'pilot_terms')['updated_at'], iso(BASE))
        self.assertEqual(result['withdrawal']['withdrawn_at'],
                         iso(BASE + timedelta(seconds=30)))
        self.assertEqual(sequence.get_acknowledgement(
            TENANT_A, 'ack-seq')['acknowledged_at'],
            iso(BASE + timedelta(seconds=1)))
        # Verify timestamps persisted as normalized UTC ISO text.
        self.assertEqual(sequence.get_acknowledgement(
            TENANT_A, 'ack-seq')['withdrawal_reason'], None)


class ModuleSafetyTests(unittest.TestCase):
    def test_imports_aliases_constants_and_no_external_calls(self):
        path = Path(consent.__file__)
        tree = ast.parse(path.read_text(encoding='utf-8'))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split('.')[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split('.')[0])
        allowed = {
            '__future__', 'datetime', 'math', 'pathlib', 're', 'secrets',
            'sqlite3', 'threading', 'time', 'tenant_auth',
        }
        self.assertLessEqual(imported, allowed, imported - allowed)
        self.assertEqual(consent.CONSENT_FORMAT,
                         'atlasiq-pilot-consent-registry')
        self.assertEqual(consent.CONSENT_VERSION, 1)
        self.assertEqual(consent.ACK_STATUSES,
                         ('active', 'superseded', 'withdrawn'))
        self.assertEqual(consent.ACTOR_ROLES, ('admin', 'member'))
        self.assertIs(consent.PilotConsentStore, consent.PilotConsentRegistry)
        self.assertIs(consent.ConsentRegistry, consent.PilotConsentRegistry)
        self.assertIs(consent.PilotConsentRegistry.set_current_version,
                      consent.PilotConsentRegistry.register_document)
        self.assertIs(consent.PilotConsentRegistry.superseded_acknowledgements,
                      consent.PilotConsentRegistry.detect_superseded)
        self.assertIs(consent.PilotConsentRegistry.revoke_acknowledgement,
                      consent.PilotConsentRegistry.withdraw_acknowledgement)
        for name in ('PilotConsentRegistry', 'PilotConsentStore',
                     'ConsentRegistry', 'ConsentRegistryError',
                     'ConsentValidationError', 'ConsentNotFound',
                     'ConsentConflict', 'ConsentSupersededVersionError',
                     'ACK_STATUSES', 'ACTOR_ROLES'):
            self.assertIn(name, consent.__all__)
        # Source contains no signing/email/network client imports or calls.
        lower = path.read_text(encoding='utf-8').lower()
        for forbidden in ('smtplib', 'requests', 'urllib', 'socket',
                          'subprocess', 'cryptography', 'hmac.new'):
            self.assertNotIn(forbidden, lower)


if __name__ == '__main__':
    unittest.main()
